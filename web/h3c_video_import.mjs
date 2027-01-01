// Pure helpers for multi-video import, drag-and-drop filtering, resolution/aspect matching,
// relinking missing imported clips, and applying Takes box_patch updates.
import * as model from './h3c_timeline_model.mjs?v=6a18d55389ec';
import * as tracks from './h3c_tracks.mjs?v=cb9837041661';

export const VIDEO_EXTENSIONS = new Set(['.mp4', '.mov', '.webm', '.mkv', '.m4v', '.avi']);
export const VIDEO_ACCEPT = 'video/*,.mp4,.mov,.webm,.mkv,.m4v,.avi';

export function isVideoFile(file) {
  if (!file || typeof file !== 'object') return false;
  const type = typeof file.type === 'string' ? file.type.trim().toLowerCase() : '';
  if (type.startsWith('video/')) return true;
  const name = typeof file.name === 'string' ? file.name.trim().toLowerCase() : '';
  const dot = name.lastIndexOf('.');
  if (dot < 0) return false;
  return VIDEO_EXTENSIONS.has(name.slice(dot));
}

export function sortImportFiles(files) {
  return Array.from(files ?? []).sort((a, b) => {
    const an = String(a?.name ?? '');
    const bn = String(b?.name ?? '');
    return an.localeCompare(bn, undefined, { numeric: true, sensitivity: 'base' })
      || an.localeCompare(bn);
  });
}

// Whether a dragover/dragenter DataTransfer looks like it may contain video files (without
// hijacking explicit image/*, audio/*, or JSON drops handled by other lanes/targets).
export function hasVideoDragFiles(dataTransfer) {
  if (!dataTransfer) return false;
  const types = Array.from(dataTransfer.types ?? []);
  if (!types.includes('Files')) return false;
  const items = Array.from(dataTransfer.items ?? []).filter((item) => item?.kind === 'file');
  if (!items.length) return true;
  return items.some((item) => {
    const type = typeof item.type === 'string' ? item.type.trim().toLowerCase() : '';
    return !type || type.startsWith('video/');
  });
}

// Closest H3-friendly multiple-of-32 [width, height] preserving aspect ratio within maxLongEdge.
export function recommendedSize(width, height, maxLongEdge = 1344) {
  const w = Number(width), h = Number(height);
  if (!Number.isFinite(w) || !Number.isFinite(h) || w <= 0 || h <= 0) return null;
  const longEdge = Math.max(w, h);
  const scale = longEdge > maxLongEdge ? maxLongEdge / longEdge : 1;
  const snap = (value) => Math.max(32, Math.min(16384, Math.round((value * scale) / 32) * 32));
  return [snap(w), snap(h)];
}

export function aspectMismatch(clipW, clipH, tlW, tlH) {
  const cw = Math.round(Number(clipW));
  const ch = Math.round(Number(clipH));
  const tw = Math.round(Number(tlW));
  const th = Math.round(Number(tlH));
  if (!(cw > 0) || !(ch > 0) || !(tw > 0) || !(th > 0)) {
    return { mismatched: false, orientationDiffers: false, label: '' };
  }
  const sizeDiffers = cw !== tw || ch !== th;
  const clipRatio = cw / ch;
  const tlRatio = tw / th;
  const aspectDiffers = Math.abs(clipRatio - tlRatio) / Math.max(clipRatio, tlRatio) > 0.05;
  const orientationDiffers = (cw > ch && tw < th) || (cw < ch && tw > th);
  const mismatched = sizeDiffers || aspectDiffers || orientationDiffers;
  if (!mismatched) return { mismatched: false, orientationDiffers: false, label: '' };
  const orientNote = orientationDiffers
    ? ` (${cw < ch ? 'portrait' : 'landscape'} vs ${tw < th ? 'portrait' : 'landscape'})`
    : '';
  return {
    mismatched: true,
    orientationDiffers,
    label: `Clip is ${cw}×${ch}${orientNote}; Timeline is ${tw}×${th}. AI patches render at Timeline size.`,
  };
}

export async function importVideoBatch(
  files,
  {
    state,
    host,
    trackId = null,
    relinkIndex = null,
    onProgress = null,
    timelineSize = null,
  } = {},
) {
  const valid = sortImportFiles(Array.from(files ?? []).filter(isVideoFile));
  const isRelink = Number.isInteger(relinkIndex) && relinkIndex >= 0 && state?.boxes?.[relinkIndex] != null;
  const queue = isRelink ? valid.slice(0, 1) : valid;
  const wasEmpty = (state?.boxes?.length ?? 0) === 0;
  const imported = [];
  const failed = [];
  let firstMismatch = null;
  const tlSize = Array.isArray(timelineSize) && timelineSize.length === 2
    ? timelineSize
    : (typeof host?.timelineSize === 'function' ? host.timelineSize() : null);

  for (let i = 0; i < queue.length; i += 1) {
    const file = queue[i];
    const displayName = file?.name || `video_${i + 1}.mp4`;
    const message = isRelink
      ? `Relinking ${displayName}…`
      : queue.length > 1
        ? `Importing ${i + 1} of ${queue.length}: ${displayName}…`
        : `Importing ${displayName}…`;
    onProgress?.({ index: i, total: queue.length, name: displayName, message });

    const existing = isRelink ? state.boxes[relinkIndex] : null;
    const boxId = existing ? existing.id : model.newId(state);
    const seed = existing?.seed ?? model.newSeed();
    try {
      const result = await host.importVideo(file, { boxId, seed });
      if (!result || result.ok === false) {
        failed.push({ name: displayName, error: result?.error || 'Import failed.' });
        continue;
      }
      const importedBoxId = result.box_id || boxId;
      if (typeof result.entry?.created === 'string' && result.entry.created) {
        host.setActiveTake?.(importedBoxId, result.entry.created);
      }
      const frames = Math.max(1, Math.round(Number(result.frames) || existing?.frames || 1));
      const importName = String(result.entry?.source_name || displayName).trim();
      if (existing) {
        const canReconcileMarkers = Boolean(state.markers?.length && !model.isMarkerReconcileSuppressed(state));
        const beforeMarkers = canReconcileMarkers && model.getMarkerRipple(state)
          ? model.snapshotClipPlacements(state)
          : null;
        const prevVisible = tracks.enabled(state) ? model.visibleFrames(state, relinkIndex) : 0;
        existing.frames = frames;
        existing.exact = true;
        existing.imported = true;
        if (importName) existing.import_name = importName;
        else delete existing.import_name;
        if (Number.isInteger(existing.trim_in) && existing.trim_in >= frames) delete existing.trim_in;
        if (Number.isInteger(existing.trim_out) && existing.trim_out > frames) delete existing.trim_out;
        if (Number.isInteger(existing.trim_in) && Number.isInteger(existing.trim_out) && existing.trim_out <= existing.trim_in) {
          delete existing.trim_in;
          delete existing.trim_out;
        }
        if (tracks.enabled(state) && model.visibleFrames(state, relinkIndex) > prevVisible) {
          tracks.resolveOverlaps(state, { trackId: existing.track, duration: (_, idx) => model.visibleFrames(state, idx) });
        }
        if (canReconcileMarkers) {
          if (beforeMarkers) model.reconcileMarkers(state, beforeMarkers);
          else model.clampMarkers(state);
        }
        imported.push(relinkIndex);
      } else {
        const idx = model.addImportedBox(state, {
          id: result.box_id || boxId,
          frames,
          importName,
          track: trackId,
          seed,
        });
        imported.push(idx);
      }
      if (!firstMismatch && tlSize && result.width && result.height) {
        const check = aspectMismatch(result.width, result.height, tlSize[0], tlSize[1]);
        if (check.mismatched) {
          const rec = Array.isArray(result.recommended_size) && result.recommended_size.length === 2
            ? result.recommended_size
            : recommendedSize(result.width, result.height);
          firstMismatch = {
            ...check,
            clipW: result.width,
            clipH: result.height,
            tlW: tlSize[0],
            tlH: tlSize[1],
            recommendedSize: rec,
            boxId: result.box_id || boxId,
            name: importName,
          };
        }
      }
    } catch (error) {
      failed.push({ name: displayName, error: error?.message ?? String(error) });
    }
  }

  return { imported, failed, firstMismatch, wasEmpty };
}

export function applyTakeBoxPatch(box, boxPatch, state = null) {
  if (!box || !boxPatch || typeof boxPatch !== 'object') return false;
  const boxIdx = state && tracks.enabled(state) ? state.boxes.indexOf(box) : -1;
  const prevVisible = boxIdx >= 0 ? model.visibleFrames(state, boxIdx) : 0;
  if (Object.hasOwn(boxPatch, 'imported')) {
    if (boxPatch.imported === true) box.imported = true;
    else delete box.imported;
  }
  if (Object.hasOwn(boxPatch, 'import_name')) {
    const name = typeof boxPatch.import_name === 'string' ? boxPatch.import_name.trim() : '';
    if (name) box.import_name = name;
    else delete box.import_name;
  }
  if (Object.hasOwn(boxPatch, 'frames') && Number.isFinite(Number(boxPatch.frames)) && Number(boxPatch.frames) >= 1) {
    box.frames = Math.round(Number(boxPatch.frames));
  }
  if (Object.hasOwn(boxPatch, 'exact')) {
    if (boxPatch.exact === true) box.exact = true;
    else if (boxPatch.exact === false || boxPatch.exact === null) delete box.exact;
  }
  if (boxIdx >= 0 && model.visibleFrames(state, boxIdx) > prevVisible) {
    tracks.resolveOverlaps(state, { trackId: box.track, duration: (_, idx) => model.visibleFrames(state, idx) });
  }
  if (state) {
    const req = model.requiredFeatures(state);
    if (req.length) state.requires = req;
    else delete state.requires;
  }
  return true;
}
