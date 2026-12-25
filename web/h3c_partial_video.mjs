import * as tracks from './h3c_tracks.mjs?v=a8f55509d32d';
import { isLoopTrimActive, totalFrames, FPS } from './h3c_timeline_model.mjs?v=125a5ad4cf64';
// The video the Studio plays and downloads as the full video: the assembled full video; or, while a Timeline that
// splits a video across clips still has clips to render, the partial video (rendered clips, the source for the rest);
// or else the video so far (the clips rendered from the first one on, with the soundtrack), so timing can be checked
// before every clip renders.
export function exportedVideo(status) {
  if (status?.full_video) return {file: status.full_video, partial: null, preview: null, clock: status.full_video_clock ?? null};
  if (status?.partial_video?.file) return {file: status.partial_video.file, partial: status.partial_video, preview: null, clock: status.partial_video.clock ?? null};
  if (status?.preview_video?.file) return {file: status.preview_video.file, partial: null, preview: status.preview_video,
    clock: status.preview_video.clock ?? null};
  return null;
}

// About 3.5 s of the movie around the start of clip `index`, on the video that exists, adjacent rendered takes,
// or the video that can be built; null while no video covers that join.
export function joinRegion(state, status, index, { statusOf = null, bridgeStatusOf = null } = {}) {
  const box = state?.boxes?.[index];
  if (!box || status?.ok !== true) return null;
  const prevIndex = tracks.enabled(state) ? tracks.previousIndex(state, index, false) : index - 1;
  if (prevIndex === null || prevIndex < 0) return null;
  const boxStatus = (item, idx) => {
    if (!item) return null;
    if (statusOf) {
      const found = statusOf(item);
      if (found) return found;
    }
    const list = status?.boxes;
    if (!Array.isArray(list)) return null;
    const byId = list.find((entry) => entry && entry.id === item.id);
    if (byId) return byId;
    const pos = list[idx];
    return pos && (!pos.id || pos.id === item.id) ? pos : null;
  };
  const hasMedia = (entry) => Boolean(
    entry && entry.status !== 'missing'
    && (entry.stack?.file || entry.stack?.filename || entry.video?.file || entry.video?.filename),
  );
  const prevBox = state.boxes[prevIndex];
  let adjacentRendered = hasMedia(boxStatus(box, index)) && hasMedia(boxStatus(prevBox, prevIndex));
  const seam = tracks.startFrame(state, box.id);
  if (adjacentRendered) {
    if (tracks.enabled(state)) {
      for (const span of tracks.visibleSpans(state)) {
        if (span.start >= seam) break;
        if (span.id == null) continue;
        const spanIdx = state.boxes.findIndex((b) => b.id === span.id);
        if (spanIdx < 0 || !hasMedia(boxStatus(state.boxes[spanIdx], spanIdx))) {
          adjacentRendered = false;
          break;
        }
      }
    } else {
      for (let i = 0; i < prevIndex; i++) {
        if (!hasMedia(boxStatus(state.boxes[i], i))) {
          adjacentRendered = false;
          break;
        }
      }
    }
  }
  const shown = exportedVideo(status), info = status.video_export;
  const hasCurrentMp4 = Boolean(shown?.file && info?.ready !== false);
  if (!shown?.file && !info?.can_build && !adjacentRendered) return null;
  if (!(seam > 0)) return null;
  const shownAt = () => {
    if (shown.clock?.length) {
      const covered = shown.clock.reduce((most, [, count, start, moves]) => Math.max(most, moves ? start + count : start), 0);
      if (seam >= covered) return null;
      return videoSeconds(shown.clock, seam);
    }
    if (seam >= (shown.preview?.frames ?? totalFrames(state))) return null;
    return seam / FPS;
  };
  const bridgeStatus = (id) => {
    if (bridgeStatusOf) {
      const found = bridgeStatusOf(id);
      if (found) return found;
    }
    return Array.isArray(status?.bridges)
      ? status.bridges.find((entry) => entry && entry.box === id) ?? null
      : null;
  };
  const isCurrentBridge = (br, entry) => Boolean(
    br && br.bypass !== true && (br.mode ?? 'insert') !== 'replace'
    && entry?.status === 'done' && entry?.edge_stale !== true
    && (entry?.video?.file || entry?.video?.filename),
  );
  let at;
  if (hasCurrentMp4) {
    at = shownAt();
  } else if (adjacentRendered) {
    const total = tracks.enabled(state) ? tracks.durationFrames(state) : totalFrames(state);
    if (seam >= total) return null;
    const renderedBridges = (state.bridges ?? []).filter((br) => isCurrentBridge(br, bridgeStatus(br?.before)));
    const effectiveState = renderedBridges.length === (state.bridges?.length ?? 0)
      ? state
      : {...state, bridges: renderedBridges};
    const clock = videoClock(effectiveState);
    at = videoSeconds(clock, seam) ?? (seam / FPS);
  } else if (info?.can_build) {
    if (info.mode === 'so_far' && !(index < info.boxes)) return null;
    if (info.mode === 'partial' && status.boxes?.[index]?.status !== 'done' && status.boxes?.[index - 1]?.status !== 'done') return null;
    if (seam >= totalFrames(state)) return null;
    at = seam / FPS;
  } else if (shown?.file) {
    at = shownAt();
  }
  if (at == null) return null;
  let startSec = Math.max(0, at - 1.75);
  let endSec = at + 1.75;
  const seamBridge = (state.bridges ?? []).find((br) => br?.before === box.id);
  const seamBridgeStatus = seamBridge ? bridgeStatus(box.id) : null;
  if (isCurrentBridge(seamBridge, seamBridgeStatus)) {
    const bMode = seamBridge.mode ?? 'insert';
    if (bMode === 'edit') {
      const left = Math.max(0, Number(seamBridge.left ?? seamBridgeStatus?.left) || 0);
      const right = Math.max(0, Number(seamBridge.right ?? seamBridgeStatus?.right) || 0);
      startSec = Math.max(0, Math.min(startSec, at - left / FPS - 0.75));
      endSec = Math.max(endSec, at + right / FPS + 0.75);
    } else {
      const frames = Math.max(0, Number(seamBridge.frames ?? seamBridgeStatus?.video?.frames) || 0);
      if (frames > 0) {
        startSec = Math.max(0, Math.min(startSec, at - frames / FPS - 0.75));
      }
    }
  }
  return {start: Number(startSec.toFixed(3)), end: Number(endSec.toFixed(3))};
}

const summary = (partial) => `${partial.rendered} of ${partial.boxes} clips repainted, the rest from the source`;

export const partialBadge = (partial) => `Partial video · ${summary(partial)}`;

export const partialTitle = (partial) => `${summary(partial)}.${partial.note ? ` ${partial.note}` : ''}`;

const clips = (preview) => preview.boxes === 1 ? 'clip 1' : `clips 1–${preview.boxes}`;

export const previewLabel = (preview) => `Video so far · ${preview.boxes}/${preview.total}`;

export const previewBadge = (preview) => `Video so far · ${clips(preview)} of ${preview.total}`;

export const previewTitle = (preview) => `Play ${clips(preview)} of ${preview.total}, rendered so far, joined with the `
  + 'soundtrack: check timing before the rest render. It grows as more clips render.';

// Build a [[videoStart, frames, timelineAt, moves]] clock directly from Timeline state using visibleFrames/visibleLength.
export function videoClock(state, duration) {
  if (!state?.boxes?.length) return [];
  const rows = tracks.outputSpans(state, duration).map((span) => [
    span.outputStart,
    span.outputEnd - span.outputStart,
    span.start,
    span.bridgeId ? 0 : 1,
  ]);
  if (isLoopTrimActive(state) && rows.length) {
    const last = rows[rows.length - 1];
    if (last[3] === 1) {
      if (last[1] > 1) last[1] -= 1;
      else if (rows.length > 1 && last[1] === 1) rows.pop();
    }
  }
  return rows;
}

// Map a clip take's video playback time to its Timeline frame, honoring visibleFrames and raw-take trim_in offset.
export function takeTimelineFrame(startFrame, visibleCount, trimIn, seconds, { trimmed = false, fps = 24 } = {}) {
  const offset = trimmed ? 0 : (Number.isInteger(trimIn) && trimIn > 0 ? trimIn : 0);
  const local = Math.max(0, (Number(seconds) || 0) * fps - offset);
  return startFrame + Math.min(local, Math.max(0, visibleCount));
}

// Map a Timeline frame inside a clip take back to the video's playback seconds, or null if outside [start, start + visible).
export function takeVideoSeconds(startFrame, visibleCount, trimIn, frame, { trimmed = false, fps = 24 } = {}) {
  const count = Math.max(0, visibleCount);
  if (!Number.isFinite(frame) || frame < startFrame || frame >= startFrame + count) return null;
  const offset = trimmed ? 0 : (Number.isInteger(trimIn) && trimIn > 0 ? trimIn : 0);
  return (frame - startFrame + offset) / fps;
}

export const draftBadge = () => 'Draft preview · seams not blended';

export function instantPreviewBadge(playlist) {
  if (!playlist || playlist.mode === 'none' || !(playlist.renderedBoxes > 0)) return '';
  const notes = [];
  if (playlist.hasOverlapApprox) notes.push('overlap cuts approximated');
  if (playlist.hasPendingBridge) notes.push('bridge pending');
  const tail = notes.length ? ` · ${notes.join(' · ')}` : '';
  if (playlist.mode === 'full') {
    const count = playlist.renderedBoxes || playlist.totalBoxes || 0;
    return `Instant preview · ${count === 1 ? '1 clip' : `${count} clips`}${tail}`;
  }
  const rendered = playlist.renderedBoxes;
  const total = playlist.totalBoxes || rendered;
  const range = rendered === 1 ? 'clip 1' : `clips 1–${rendered}`;
  return `Video so far · ${range} of ${total} · instant preview${tail}`;
}

export function videoExport(status) {
  if (!status) return null;
  if (status.video_export) return status.video_export;
  if (status.full_video) {
    return {
      mode: 'full', can_build: true, boxes: status.boxes?.length ?? 0, total: status.boxes?.length ?? 0,
      ready: true, quality: 'master', master_ready: true, needs_master: false,
      building: !!status.full_video_building, building_quality: status.full_video_building ? 'master' : null,
      error: status.export_error || '',
    };
  }
  if (status.partial_video?.file) {
    return {
      mode: 'partial', can_build: true, boxes: status.partial_video.rendered ?? 0, total: status.partial_video.boxes ?? 0,
      ready: true, quality: 'draft', master_ready: false, needs_master: false,
      building: !!status.preview_video_building, building_quality: status.preview_video_building ? 'draft' : null,
      error: status.export_error || '',
    };
  }
  if (status.preview_video?.file) {
    return {
      mode: 'so_far', can_build: true, boxes: status.preview_video.boxes ?? 0, total: status.preview_video.total ?? 0,
      ready: true, quality: 'draft', master_ready: false, needs_master: false,
      building: !!status.preview_video_building, building_quality: status.preview_video_building ? 'draft' : null,
      error: status.preview_error || '',
    };
  }
  const buildingPartial = !!status.partial_video_building;
  const buildingPreview = !!status.preview_video_building;
  const buildingFull = !!status.full_video_building;
  const mode = buildingPartial ? 'partial' : (buildingPreview || status.preview_error) ? 'so_far' : buildingFull ? 'full' : 'none';
  return {
    mode, can_build: false, boxes: 0, total: status.boxes?.length ?? 0,
    ready: false, quality: null, master_ready: false, needs_master: false,
    building: buildingPartial || buildingPreview || buildingFull,
    building_quality: buildingFull ? 'master' : (buildingPartial || buildingPreview) ? 'draft' : null,
    error: status.preview_error || status.export_error || '',
  };
}

export function videoButtonLabel(status) {
  const info = videoExport(status);
  if (!info) return 'Full video';
  if (info.mode === 'partial') {
    if (info.building) return 'Partial video · building…';
    return info.total ? `Partial video · ${info.boxes}/${info.total}` : 'Partial video';
  }
  if (info.mode === 'so_far') {
    if (info.building) return 'Video so far · building…';
    if (!info.can_build && !info.ready && info.error) return 'Video so far · unavailable';
    return info.total ? `Video so far · ${info.boxes}/${info.total}` : 'Video so far';
  }
  if (info.mode === 'full') {
    if (info.building && info.building_quality !== 'master') return 'Full video · building…';
    return 'Full video';
  }
  return 'Full video';
}

// The Timeline frame (24 fps) shown at `seconds` into a video whose `clock` is [[first video frame, frames, first
// Timeline frame, 1 when the Timeline advances with it or 0 while a bridge inserts time]], or the same frame without
// one. Past the last part the Timeline holds at its end.
export function timelineFrame(clock, seconds, fps = 24) {
  const frame = Math.max(0, seconds * fps);
  if (!clock?.length) return frame;
  for (const [video, frames, at, moves] of clock) {
    if (frame < video + frames) return at + (moves ? Math.max(0, frame - video) : 0);
  }
  const [, frames, at, moves] = clock[clock.length - 1];
  return at + (moves ? frames : 0);
}

// The seconds into the video where Timeline `frame` plays, or null when the video doesn't reach it.
export function videoSeconds(clock, frame, fps = 24) {
  if (!clock?.length) return Math.max(0, frame) / fps;
  for (const [video, frames, at, moves] of clock) {
    if (moves && frame >= at && frame < at + frames) return (video + frame - at) / fps;
  }
  return null;
}
