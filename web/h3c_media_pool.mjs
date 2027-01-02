// Dockable project Media Pool drawer with SQLite bins, unified asset indexing,
// staging uploads, live timeline usage counts, and drag-to-timeline / Insert at Playhead.
import * as model from './h3c_timeline_model.mjs?v=8d5e03757ae6';
import * as tracks from './h3c_tracks.mjs?v=9ff01949afc2';
import { VIDEO_ACCEPT, VIDEO_EXTENSIONS, aspectMismatch, isVideoFile, recommendedSize } from './h3c_video_import.mjs?v=b6c337ab4125';
import { freeAudioSlot } from './h3c_voices.mjs?v=a4ffce050f88';
import { addPictures } from './h3c_pictures.mjs?v=74dd3e8c0b65';
import { icon, decorateIcon } from './h3c_icons.mjs?v=9c4c93a4ede6';
import { setText } from './h3c_dom.mjs?v=59dbfd6fe908';
import { bindTablist, createLiveAnnouncer } from './h3c_a11y.mjs?v=07682f0adb7b';
import { formatUserError, readJsonResponseSafe } from './h3c_copy.mjs?v=57ebc74834cd';
import { openConfirmDialog } from './h3c_confirm_dialog.mjs?v=5497b187c813';

export const MEDIA_POOL_DRAG_MIME = 'application/x-h3c-media-pool-asset';

export const MEDIA_POOL_FILTERS = Object.freeze([
  ['all', 'All'],
  ['video', 'Video'],
  ['audio', 'Audio'],
  ['still', 'Stills'],
  ['cast', 'Cast'],
  ['unused', 'Unused'],
]);

const AUDIO_EXTENSIONS = new Set(['.wav', '.mp3', '.flac', '.ogg', '.m4a', '.aac', '.opus', '.aiff']);
const IMAGE_EXTENSIONS = new Set(['.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp', '.tif', '.tiff']);
const MEDIA_POOL_ACCEPT = `${VIDEO_ACCEPT},audio/*,.wav,.mp3,.flac,.ogg,.m4a,.aac,.opus,.aiff,image/*,.png,.jpg,.jpeg,.webp`;

const STYLE_ID = 'h3cmp-style';

const CSS = `
.h3cx-media-pool {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  background: #171a20;
  border-right: 1px solid #2c313c;
  color: #dfe3ea;
  overflow: hidden;
}
.h3cx-media-pool[hidden] { display: none; }
.h3cmp-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  padding: 8px 10px 6px;
  border-bottom: 1px solid #252a34;
  flex-shrink: 0;
}
.h3cmp-head-actions {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.h3cmp-toolbar {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 8px 10px;
  border-bottom: 1px solid #252a34;
  flex-shrink: 0;
}
.h3cmp-search {
  width: 100%;
  min-height: 30px;
  padding: 4px 8px;
  border-radius: 6px;
  border: 1px solid #353c4a;
  background: #101217;
  color: #dfe3ea;
  font-size: 13px;
}
.h3cmp-search:focus-visible {
  outline: 2px solid #8fbcff;
  outline-offset: 1px;
}
.h3cmp-filters {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}
.h3cmp-pill {
  min-height: 26px;
  padding: 2px 8px;
  border-radius: 999px;
  border: 1px solid #353c4a;
  background: #1d212a;
  color: #c2c9d6;
  font-size: 12px;
  cursor: pointer;
}
.h3cmp-pill[aria-selected="true"] {
  background: #25406b;
  border-color: #6ea8ff;
  color: #f0f5ff;
}
.h3cmp-pill:focus-visible {
  outline: 2px solid #8fbcff;
  outline-offset: 1px;
}
.h3cmp-bins {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 8px 10px;
  border-bottom: 1px solid #252a34;
  max-height: 185px;
  overflow-y: auto;
  flex-shrink: 0;
}
.h3cmp-bins-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}
.h3cmp-section-label {
  font-size: 11px;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: #9aa3b2;
}
.h3cmp-bin-form {
  display: flex;
  align-items: center;
  gap: 4px;
  margin-top: 4px;
}
.h3cmp-bin-form[hidden] { display: none; }
.h3cmp-bin-input {
  flex: 1 1 auto;
  min-width: 0;
  min-height: 28px;
  padding: 3px 7px;
  border-radius: 5px;
  border: 1px solid #3b4454;
  background: #101217;
  color: #dfe3ea;
  font-size: 12px;
}
.h3cmp-bin-tree {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.h3cmp-bin-row {
  display: flex;
  align-items: center;
  gap: 4px;
  min-height: 28px;
  padding: 2px 6px;
  border-radius: 6px;
  border: 1px solid transparent;
  background: transparent;
  color: #dfe3ea;
  cursor: pointer;
  text-align: left;
  width: 100%;
  font-size: 12.5px;
}
.h3cmp-bin-row:hover { background: #232833; }
.h3cmp-bin-row.is-active {
  background: #223452;
  border-color: #5d93e8;
  color: #f3f7ff;
}
.h3cmp-bin-row.is-drop-over {
  background: #274470;
  border-color: #8fbcff;
}
.h3cmp-bin-row:focus-visible {
  outline: 2px solid #8fbcff;
  outline-offset: 1px;
}
.h3cmp-bin-name {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.h3cmp-bin-count {
  font-size: 11px;
  color: #9aa3b2;
  padding: 0 5px;
  border-radius: 999px;
  background: #101217;
}
.h3cmp-bin-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: 4px;
}
.h3cmp-bin-actions[hidden] { display: none; }
.h3cmp-assets {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  padding: 8px 10px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.h3cmp-assets.is-drop-over {
  background: #1c2a40;
  outline: 2px dashed #72a4f5;
  outline-offset: -4px;
}
.h3cmp-card {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding: 7px 8px;
  border-radius: 7px;
  border: 1px solid #2c313c;
  background: #1d2129;
  cursor: grab;
}
.h3cmp-card:hover { border-color: #465064; background: #222731; }
.h3cmp-card:active { cursor: grabbing; }
.h3cmp-card-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}
.h3cmp-card-title {
  font-size: 13px;
  font-weight: 500;
  color: #e9edf4;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  min-width: 0;
  flex: 1 1 auto;
}
.h3cmp-badges {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}
.h3cmp-badge {
  font-size: 11px;
  line-height: 1.2;
  padding: 2px 6px;
  border-radius: 999px;
  border: 1px solid #394150;
  background: #14171e;
  color: #c5ccd8;
}
.h3cmp-badge.is-video { border-color: #4c78c8; color: #b8d3ff; }
.h3cmp-badge.is-audio { border-color: #3f8f72; color: #a7ebd0; }
.h3cmp-badge.is-still { border-color: #8f6ec8; color: #d8c7ff; }
.h3cmp-badge.is-cast { border-color: #b8833e; color: #f7d5a1; }
.h3cmp-badge.is-used { border-color: #3b7c54; background: #162b1f; color: #a6ecc0; }
.h3cmp-badge.is-unused { border-color: #444b59; color: #9ea7b8; }
.h3cmp-card-meta {
  font-size: 11.5px;
  color: #9ea7b8;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.h3cmp-card-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
}
.h3cmp-move-select {
  min-height: 26px;
  max-width: 110px;
  padding: 2px 5px;
  border-radius: 5px;
  border: 1px solid #353c4a;
  background: #101217;
  color: #dfe3ea;
  font-size: 11.5px;
}
.h3cmp-status {
  padding: 6px 10px;
  font-size: 12px;
  color: #a6b0c0;
  border-top: 1px solid #252a34;
  flex-shrink: 0;
}
.h3cmp-status.is-error { color: #ffb4b4; }
.h3cmp-empty {
  padding: 18px 10px;
  text-align: center;
  color: #9aa3b2;
  font-size: 12.5px;
  border: 1px dashed #313846;
  border-radius: 8px;
}
.h3cmp-loading {
  border-style: solid;
  border-color: #2f3848;
  background: #1a1f29;
  color: #c2c9d6;
}
.h3cmp-error {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  padding: 14px 10px;
  text-align: center;
  color: #ffb4b4;
  font-size: 12.5px;
  border: 1px solid #6b3438;
  background: #25171a;
  border-radius: 8px;
}
.h3cmp-error-msg {
  margin: 0;
  line-height: 1.4;
}
.h3cmp-move-select:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.h3cmp-card[draggable="false"] {
  cursor: default;
}
`;

function ensureStyles() {
  if (typeof document === 'undefined' || !document.head) return;
  if (document.getElementById(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text != null) node.textContent = text;
  return node;
}

export function mediaFileKey(file) {
  if (!file || typeof file !== 'object') return '';
  const filename = String(file.filename ?? '').trim();
  if (!filename) return '';
  const type = String(file.type ?? 'input').trim().toLowerCase() || 'input';
  const subfolder = String(file.subfolder ?? '').trim().replace(/^[/\\]+|[/\\]+$/g, '');
  return `${type}/${subfolder}/${filename}`;
}

export function detectUploadMediaKind(file) {
  if (!file || typeof file !== 'object') return null;
  if (isVideoFile(file)) return 'video';
  const type = typeof file.type === 'string' ? file.type.trim().toLowerCase() : '';
  if (type.startsWith('audio/')) return 'audio';
  if (type.startsWith('image/')) return 'still';
  const name = typeof file.name === 'string' ? file.name.trim().toLowerCase() : '';
  const dot = name.lastIndexOf('.');
  if (dot < 0) return null;
  const ext = name.slice(dot);
  if (VIDEO_EXTENSIONS.has(ext)) return 'video';
  if (AUDIO_EXTENSIONS.has(ext)) return 'audio';
  if (IMAGE_EXTENSIONS.has(ext)) return 'still';
  return null;
}

export function collectTimelineMediaUsage(state = {}) {
  const counts = new Map();
  const bump = (key) => {
    if (!key) return;
    counts.set(key, (counts.get(key) ?? 0) + 1);
  };

  for (const clip of state?.boxes ?? []) {
    if (!clip || typeof clip !== 'object') continue;
    const importName = String(clip.import_name ?? '').trim();
    const clipId = String(clip.id ?? '').trim();
    if (clip.imported || importName) {
      if (importName) bump(`video:${importName.toLowerCase()}`);
      if (clipId) bump(`video_id:${clipId}`);
    }
    for (const preview of clip.previews ?? []) {
      const gkey = mediaFileKey(preview?.guide);
      if (gkey) bump(`file:${gkey}`);
    }
  }

  for (const clip of state?.audio_clips ?? []) {
    const fkey = mediaFileKey(clip?.file);
    if (fkey) bump(`file:${fkey}`);
  }

  for (const clip of state?.voice_clips ?? []) {
    const fkey = mediaFileKey(clip?.file);
    if (fkey) bump(`file:${fkey}`);
  }

  for (const pic of state?.pictures ?? []) {
    const fkey = mediaFileKey(pic?.file);
    if (fkey) bump(`file:${fkey}`);
    const cid = String(pic?.cast_asset_id ?? '').trim();
    if (cid) bump(`cast:${cid}`);
  }

  for (const plate of state?.plates ?? []) {
    const fkey = mediaFileKey(plate?.image);
    if (fkey) bump(`file:${fkey}`);
  }

  for (const item of Object.values(state?.reference_replacements ?? {})) {
    const fkey = mediaFileKey(item?.file);
    if (fkey) bump(`file:${fkey}`);
  }

  for (const castEntry of state?.cast ?? []) {
    if (!castEntry || typeof castEntry !== 'object') continue;
    const seen = new Set();
    for (const field of ['cast_asset_id', 'asset_id', 'id']) {
      const cid = String(castEntry[field] ?? '').trim();
      if (cid && !seen.has(cid)) {
        seen.add(cid);
        bump(`cast:${cid}`);
      }
    }
  }

  return counts;
}

export function assetTimelineUsageCount(asset, usageMap) {
  if (!asset || typeof asset !== 'object') return 0;
  if (!(usageMap instanceof Map)) return Number(asset.usage_count) || 0;
  let best = 0;
  const sk = String(asset.source_key ?? '').trim();
  if (sk) best = Math.max(best, usageMap.get(sk) ?? 0);
  const fkey = mediaFileKey(asset.file);
  if (fkey) best = Math.max(best, usageMap.get(`file:${fkey}`) ?? 0);
  const meta = asset.meta && typeof asset.meta === 'object' ? asset.meta : {};
  if (asset.kind === 'video') {
    const clipRef = String(meta.box_id ?? '').trim();
    if (clipRef) best = Math.max(best, usageMap.get(`video_id:${clipRef}`) ?? 0);
    const srcName = String(meta.source_name ?? asset.filename ?? '').trim();
    if (srcName) best = Math.max(best, usageMap.get(`video:${srcName.toLowerCase()}`) ?? 0);
  } else if (asset.kind === 'cast') {
    const cid = String(meta.cast_id ?? '').trim();
    if (cid) best = Math.max(best, usageMap.get(`cast:${cid}`) ?? 0);
  }
  return best;
}

export function buildBinTree(bins = []) {
  const byParent = new Map();
  const byId = new Map();
  for (const bin of bins ?? []) {
    if (!bin?.id) continue;
    byId.set(bin.id, bin);
  }
  for (const bin of bins ?? []) {
    if (!bin?.id) continue;
    const pid = bin.parent_id && byId.has(bin.parent_id) && bin.parent_id !== bin.id ? bin.parent_id : null;
    if (!byParent.has(pid)) byParent.set(pid, []);
    byParent.get(pid).push(bin);
  }
  const ordered = [];
  const visited = new Set();
  const walk = (parentId, depth) => {
    const children = byParent.get(parentId) ?? [];
    children.sort((a, b) => {
      if (Boolean(a.is_master) !== Boolean(b.is_master)) return a.is_master ? -1 : 1;
      const sa = Number(a.sort_order) || 0;
      const sb = Number(b.sort_order) || 0;
      if (sa !== sb) return sa - sb;
      return String(a.name ?? '').localeCompare(String(b.name ?? ''));
    });
    for (const child of children) {
      if (visited.has(child.id)) continue;
      visited.add(child.id);
      ordered.push({ ...child, depth });
      walk(child.id, depth + 1);
    }
  };
  walk(null, 0);
  for (const bin of bins ?? []) {
    if (bin?.id && !visited.has(bin.id)) ordered.push({ ...bin, depth: 0 });
  }
  return ordered;
}

export function collectDescendantBinIds(bins = [], rootBinId = '') {
  if (!rootBinId) return null;
  const childrenByParent = new Map();
  for (const bin of bins ?? []) {
    if (!bin?.id || !bin.parent_id) continue;
    if (!childrenByParent.has(bin.parent_id)) childrenByParent.set(bin.parent_id, []);
    childrenByParent.get(bin.parent_id).push(bin.id);
  }
  const out = new Set([rootBinId]);
  const stack = [rootBinId];
  while (stack.length) {
    const cur = stack.pop();
    for (const childId of childrenByParent.get(cur) ?? []) {
      if (!out.has(childId)) {
        out.add(childId);
        stack.push(childId);
      }
    }
  }
  return out;
}

export function filterMediaPoolAssets(
  assets = [],
  { binId = '', bins = [], masterBinId = '', filter = 'all', query = '', usageMap = null } = {},
) {
  const allowedBins = binId ? collectDescendantBinIds(bins, binId) : null;
  const q = String(query ?? '').trim().toLowerCase();
  const kindFilter = String(filter ?? 'all').trim().toLowerCase();
  const out = [];
  for (const asset of assets ?? []) {
    if (!asset) continue;
    const usage = usageMap instanceof Map
      ? assetTimelineUsageCount(asset, usageMap)
      : (Number(asset.usage_count) || 0);
    const abid = asset.bin_id || masterBinId;
    if (allowedBins && abid && !allowedBins.has(abid)) continue;
    if (kindFilter === 'unused') {
      if (usage > 0) continue;
    } else if (kindFilter !== 'all' && asset.kind !== kindFilter) {
      continue;
    }
    if (q) {
      const hay = `${asset.label ?? ''} ${asset.filename ?? ''}`.toLowerCase();
      if (!hay.includes(q)) continue;
    }
    out.push({ ...asset, usage_count: usage });
  }
  return out;
}

export function hasMediaPoolDrag(dataTransfer) {
  if (!dataTransfer) return false;
  const types = Array.from(dataTransfer.types ?? []);
  return types.includes(MEDIA_POOL_DRAG_MIME);
}

export function serializeMediaPoolDrag(asset) {
  return JSON.stringify({
    id: asset?.id ?? '',
    kind: asset?.kind ?? '',
    label: asset?.label ?? '',
    filename: asset?.filename ?? '',
    source_key: asset?.source_key ?? '',
    file: asset?.file ?? {},
    meta: asset?.meta ?? {},
  });
}

export function parseMediaPoolDrag(dataTransfer) {
  if (!dataTransfer || typeof dataTransfer.getData !== 'function') return null;
  const raw = dataTransfer.getData(MEDIA_POOL_DRAG_MIME);
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== 'object' || !parsed.kind) return null;
    return parsed;
  } catch {
    return null;
  }
}

export function insertMediaPoolAsset(
  asset,
  {
    editor = null,
    state = editor?.state ?? null,
    host = editor?.host ?? null,
    trackId = null,
    playheadFrame = null,
    timelineSize = null,
  } = {},
) {
  if (!asset || typeof asset !== 'object' || !state) {
    return { ok: false, error: 'Select a valid media asset to place on the timeline.' };
  }
  if ((editor?.readOnly?.length ?? 0) > 0 || editor?.promptDraftsReady?.() === false) {
    return { ok: false, error: 'Timeline is currently read-only.' };
  }

  const kind = String(asset.kind ?? '').toLowerCase();
  const meta = asset.meta && typeof asset.meta === 'object' ? asset.meta : {};
  const notifyToast = (msg) => (host?.showToast || host?.showStatusToast)?.call(host, msg);

  if (kind === 'video') {
    if (trackId && tracks.enabled(state)) {
      const targetTrack = (state.tracks ?? []).find((t) => t.id === trackId);
      if (targetTrack && targetTrack.type !== 'video') {
        const msg = 'Video clips can only be placed on video tracks.';
        notifyToast(msg);
        return { ok: false, reason: 'invalid_track_type', error: msg };
      }
    }
    const resolvedTrackId = trackId
      || (tracks.enabled(state) ? (state.tracks ?? []).find((t) => t.type === 'video')?.id ?? null : null);
    if (resolvedTrackId && tracks.isTrackLocked(state, resolvedTrackId)) {
      const msg = tracks.trackLockedMessage(state, resolvedTrackId);
      notifyToast(msg);
      return { ok: false, reason: 'track_locked', error: msg };
    }
    const rawFrames = Number(meta.frames);
    const hasExactFrames = Number.isFinite(rawFrames) && rawFrames >= 1;
    const frames = hasExactFrames
      ? Math.max(1, Math.round(rawFrames))
      : model.snapFrames(model.defaultFrames?.(state) ?? 49);
    const importName = String(meta.source_name || asset.filename || asset.label || 'clip.mp4').trim();
    const stagedBoxId = typeof meta.box_id === 'string' ? meta.box_id.trim() : '';
    const existingIndex = stagedBoxId
      ? (state.boxes ?? []).findIndex((b) => b.id === stagedBoxId)
      : -1;
    if (stagedBoxId && existingIndex >= 0) {
      const msg = `"${importName}" is already placed on the timeline.`;
      notifyToast(msg);
      return { ok: false, reason: 'already_placed', index: existingIndex, id: stagedBoxId, error: msg };
    }
    const clipId = stagedBoxId || model.newId(state);
    const seed = Number.isFinite(Number(meta.seed)) ? Number(meta.seed) : model.newSeed();
    let idx = model.addImportedBox(state, {
      id: clipId,
      frames,
      importName,
      track: resolvedTrackId,
      seed,
    });
    const placed = state.boxes[idx];
    if (placed && Number.isFinite(Number(playheadFrame)) && Number(playheadFrame) >= 0) {
      const targetFrame = Math.max(0, Math.round(Number(playheadFrame)));
      if (tracks.enabled(state)) {
        placed.start = targetFrame;
        tracks.resolveOverlaps(state, {
          trackId: placed.track,
          duration: (_, i) => model.visibleFrames(state, i),
        });
      } else if (idx > 0) {
        let cursor = 0;
        let insertIdx = idx;
        for (let i = 0; i < idx; i += 1) {
          if (targetFrame <= cursor) {
            insertIdx = i;
            break;
          }
          cursor += model.visibleFrames(state, i);
        }
        if (insertIdx < idx) {
          state.boxes.splice(idx, 1);
          state.boxes.splice(insertIdx, 0, placed);
          idx = insertIdx;
        }
      }
    }
    if (stagedBoxId && typeof meta.take_created === 'string' && meta.take_created) {
      host?.setActiveTake?.(clipId, meta.take_created);
    }

    let mismatch = null;
    const tlSize = Array.isArray(timelineSize) && timelineSize.length === 2
      ? timelineSize
      : (typeof host?.timelineSize === 'function' ? host.timelineSize() : null);
    if (tlSize && meta.width && meta.height) {
      const check = aspectMismatch(meta.width, meta.height, tlSize[0], tlSize[1]);
      if (check.mismatched) {
        mismatch = {
          ...check,
          clipW: meta.width,
          clipH: meta.height,
          tlW: tlSize[0],
          tlH: tlSize[1],
          recommendedSize: recommendedSize(meta.width, meta.height),
          name: importName,
        };
      }
    }

    host?.undoStep?.();
    editor?.select?.(idx);
    editor?.commit?.();
    host?.undoStep?.();
    return { ok: true, kind: 'video', index: idx, id: clipId, mismatch };
  }

  if (kind === 'audio') {
    const file = asset.file && typeof asset.file === 'object' && asset.file.filename ? asset.file : null;
    if (!file) {
      return { ok: false, error: 'This audio asset has no file attached. Use Relink first.' };
    }
    if (trackId && tracks.enabled(state)) {
      const targetTrack = (state.tracks ?? []).find((t) => t.id === trackId);
      if (targetTrack && targetTrack.type !== 'audio') {
        const msg = 'Audio assets can only be placed on audio tracks.';
        notifyToast(msg);
        return { ok: false, reason: 'invalid_track_type', error: msg };
      }
    }
    const resolvedAudioTrack = trackId
      || (tracks.enabled(state) ? (state.tracks ?? []).find((t) => t.type === 'audio')?.id ?? null : null);
    if (resolvedAudioTrack && tracks.isTrackLocked(state, resolvedAudioTrack)) {
      const msg = tracks.trackLockedMessage(state, resolvedAudioTrack);
      notifyToast(msg);
      return { ok: false, reason: 'track_locked', error: msg };
    }
    const slot = freeAudioSlot(state);
    state.audio_clips ??= [];
    const fps = Number(state.fps) > 0 ? Number(state.fps) : 24;
    const startSec = Number.isFinite(Number(playheadFrame)) && Number(playheadFrame) > 0
      ? Number((Number(playheadFrame) / fps).toFixed(3))
      : 0;
    const clip = {
      slot,
      file: { ...file },
      ...(asset.label ? { title: asset.label } : {}),
      ...(Number.isFinite(Number(meta.duration)) && Number(meta.duration) > 0
        ? { duration: Number(meta.duration) }
        : {}),
      ...(startSec > 0 ? { start: startSec } : {}),
      ...(resolvedAudioTrack ? { track: resolvedAudioTrack } : {}),
    };
    state.audio_clips.push(clip);
    host?.undoStep?.();
    editor?.commit?.();
    host?.undoStep?.();
    return { ok: true, kind: 'audio', slot, clip };
  }

  if (kind === 'still' || kind === 'cast') {
    const file = asset.file && typeof asset.file === 'object' && asset.file.filename ? asset.file : null;
    if (!file) {
      return { ok: false, error: 'This asset has no image file attached. Use Relink first.' };
    }
    const [slot] = addPictures(state, [{ file: { ...file } }]);
    const added = (state.pictures ?? []).find((p) => p.slot === slot);
    if (added) {
      if (asset.label) added.title = asset.label;
      if (kind === 'cast' && meta.cast_id) added.cast_asset_id = meta.cast_id;
    }
    host?.undoStep?.();
    editor?.commit?.();
    host?.undoStep?.();
    return { ok: true, kind, slot };
  }

  return { ok: false, error: `Unsupported media asset type: ${kind || 'unknown'}.` };
}

export class MediaPoolDrawer {
  constructor(studio, { fetchImpl = null } = {}) {
    ensureStyles();
    this.studio = studio;
    this.fetchImpl = fetchImpl || (typeof fetch === 'function' ? fetch.bind(globalThis) : null);
    this.projectId = null;
    this.masterBinId = '';
    this.bins = [];
    this.assets = [];
    this.selectedBinId = '';
    this.activeFilter = 'all';
    this.searchQuery = '';
    this.loading = false;
    this.error = '';
    this._loadToken = 0;
    this._mutating = false;
    this._confirmingDelete = false;
    this._pendingBinAction = null;
    this._relinkAsset = null;
    this._cardControls = [];

    this.root = el('aside', 'h3cx-media-pool');
    this.root.id = 'h3cx-media-pool';
    this.root.setAttribute('aria-label', 'Media Pool');
    this.root.hidden = true;

    this.announcer = createLiveAnnouncer({ container: this.root });

    // Header
    const head = el('div', 'h3cmp-head');
    const title = el('h2', 'h3cx-title', 'Media Pool');
    const headActions = el('div', 'h3cmp-head-actions');

    this.stageInput = el('input');
    this.stageInput.type = 'file';
    this.stageInput.multiple = true;
    this.stageInput.accept = MEDIA_POOL_ACCEPT;
    this.stageInput.hidden = true;
    this.stageInput.addEventListener('change', () => {
      const files = [...(this.stageInput.files ?? [])];
      this.stageInput.value = '';
      if (files.length) void this.stageFiles(files);
    });

    this.relinkInput = el('input');
    this.relinkInput.type = 'file';
    this.relinkInput.hidden = true;
    this.relinkInput.addEventListener('change', () => {
      const file = this.relinkInput.files?.[0];
      const target = this._relinkAsset;
      this.relinkInput.value = '';
      this._relinkAsset = null;
      if (file && target) void this.relinkAssetWithFile(target, file);
    });

    this.importBtn = el('button', 'h3ct-button', '+ Import');
    this.importBtn.type = 'button';
    this.importBtn.title = 'Stage video, audio, or still files into the selected bin without adding to the timeline';
    this.importBtn.addEventListener('click', () => {
      if (this._isReadOnly()) {
        this._setStatus('Timeline is currently read-only.', { isError: true, announce: true });
        return;
      }
      if (this._mutating) return;
      this.stageInput.click();
    });

    this.syncBtn = el('button', 'h3ct-button');
    this.syncBtn.type = 'button';
    decorateIcon(this.syncBtn, 'rewrite', 'Sync project media');
    this.syncBtn.addEventListener('click', () => void this.load({ sync: true }));

    this.closeBtn = el('button', 'h3ct-button h3cx-sidebar-close');
    this.closeBtn.type = 'button';
    decorateIcon(this.closeBtn, 'close', 'Close Media Pool');
    this.closeBtn.addEventListener('click', () => this.studio?.setMediaPoolVisible?.(false, { user: true }));

    headActions.append(this.importBtn, this.syncBtn, this.closeBtn);
    head.append(title, headActions);

    // Search + filter pills
    const toolbar = el('div', 'h3cmp-toolbar');
    this.searchInput = el('input', 'h3cmp-search');
    this.searchInput.type = 'search';
    this.searchInput.placeholder = 'Search media…';
    this.searchInput.setAttribute('aria-label', 'Search Media Pool');
    this.searchInput.addEventListener('input', () => {
      this.searchQuery = this.searchInput.value;
      this.renderAssets();
    });

    this.filterList = el('div', 'h3cmp-filters');
    this.filterList.setAttribute('role', 'tablist');
    this.filterList.setAttribute('aria-label', 'Filter media by type');
    this.filterButtons = new Map();
    for (const [key, label] of MEDIA_POOL_FILTERS) {
      const btn = el('button', 'h3cmp-pill', label);
      btn.type = 'button';
      btn.dataset.filter = key;
      btn.setAttribute('role', 'tab');
      btn.setAttribute('aria-selected', String(key === this.activeFilter));
      btn.addEventListener('click', () => {
        this.activeFilter = key;
        this.renderFilters();
        this.renderAssets();
        this.announcer.announce(`Showing ${label} media.`);
      });
      this.filterButtons.set(key, btn);
      this.filterList.append(btn);
    }
    bindTablist(this.filterList, {
      getTabs: () => [...this.filterButtons.values()],
      onSelect: (tab) => {
        const key = tab?.dataset?.filter;
        if (key) {
          this.activeFilter = key;
          this.renderFilters();
          this.renderAssets();
        }
      },
    });
    toolbar.append(this.searchInput, this.filterList);

    // Bins section
    const binsWrap = el('div', 'h3cmp-bins');
    const binsHead = el('div', 'h3cmp-bins-head');
    binsHead.append(el('span', 'h3cmp-section-label', 'Bins'));
    this.newBinBtn = el('button', 'h3ct-button', '+ Bin');
    this.newBinBtn.type = 'button';
    this.newBinBtn.title = 'Create a new bin inside the selected bin';
    this.newBinBtn.addEventListener('click', () => this.openBinForm('create'));
    binsHead.append(this.newBinBtn);

    this.binForm = el('form', 'h3cmp-bin-form');
    this.binForm.hidden = true;
    this.binNameInput = el('input', 'h3cmp-bin-input');
    this.binNameInput.type = 'text';
    this.binNameInput.setAttribute('aria-label', 'Bin name');
    this.binNameInput.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        this.closeBinForm({ restoreFocus: true });
      }
    });
    this.binSaveBtn = el('button', 'h3ct-button', 'Save');
    this.binSaveBtn.type = 'submit';
    this.binCancelBtn = el('button', 'h3ct-button', 'Cancel');
    this.binCancelBtn.type = 'button';
    this.binCancelBtn.addEventListener('click', () => this.closeBinForm({ restoreFocus: true }));
    this.binForm.addEventListener('submit', (event) => {
      event.preventDefault();
      void this.submitBinForm();
    });
    this.binForm.append(this.binNameInput, this.binSaveBtn, this.binCancelBtn);

    this.binTreeEl = el('div', 'h3cmp-bin-tree');
    this.binTreeEl.setAttribute('role', 'tree');
    this.binTreeEl.setAttribute('aria-label', 'Project bins');
    this.binTreeEl.addEventListener('keydown', (event) => {
      const key = event.key;
      if (key !== 'ArrowDown' && key !== 'ArrowUp' && key !== 'Home' && key !== 'End') return;
      const items = [...(this.binTreeEl.children ?? [])].filter(
        (node) => node.getAttribute?.('role') === 'treeitem',
      );
      if (!items.length) return;
      const active = document.activeElement;
      let idx = items.indexOf(active);
      if (idx < 0) idx = items.findIndex((node) => node.dataset?.binId === this.selectedBinId);
      if (idx < 0) idx = 0;
      let nextIdx = idx;
      if (key === 'ArrowDown') nextIdx = Math.min(items.length - 1, idx + 1);
      else if (key === 'ArrowUp') nextIdx = Math.max(0, idx - 1);
      else if (key === 'Home') nextIdx = 0;
      else if (key === 'End') nextIdx = items.length - 1;
      event.preventDefault();
      const target = items[nextIdx];
      const nextBinId = target?.dataset?.binId;
      if (!nextBinId) return;
      this.selectedBinId = nextBinId;
      this.renderBins();
      this.renderAssets();
      const refreshed = [...(this.binTreeEl.children ?? [])].find((node) => node.dataset?.binId === nextBinId);
      refreshed?.focus?.();
      const nextBin = this.bins.find((b) => b.id === nextBinId);
      if (nextBin) this.announcer.announce(`Selected bin ${nextBin.name}.`);
    });

    this.binActionsEl = el('div', 'h3cmp-bin-actions');
    this.binActionsEl.hidden = true;
    this.renameBinBtn = el('button', 'h3ct-button', 'Rename');
    this.renameBinBtn.type = 'button';
    this.renameBinBtn.addEventListener('click', () => this.openBinForm('rename'));

    this.nestSelect = el('select', 'h3cmp-move-select');
    this.nestSelect.setAttribute('aria-label', 'Nest bin under parent');
    this.nestSelect.addEventListener('change', () => {
      const targetParent = this.nestSelect.value;
      if (targetParent && this.selectedBinId) {
        void this.nestBin(this.selectedBinId, targetParent);
      }
    });

    this.deleteBinBtn = el('button', 'h3ct-button', 'Delete bin');
    this.deleteBinBtn.type = 'button';
    this.deleteBinBtn.addEventListener('click', () => {
      if (this.selectedBinId) void this.deleteBin(this.selectedBinId);
    });
    this.binActionsEl.append(this.renameBinBtn, this.nestSelect, this.deleteBinBtn);
    binsWrap.append(binsHead, this.binForm, this.binTreeEl, this.binActionsEl);

    // Assets list + external file drop-to-stage
    this.assetsEl = el('div', 'h3cmp-assets');
    this.assetsEl.setAttribute('role', 'list');
    this.assetsEl.setAttribute('aria-label', 'Media Pool assets');
    this.assetsEl.addEventListener('dragover', (event) => {
      if (this._isReadOnly() || this._mutating) return;
      if (!event.dataTransfer?.types?.includes?.('Files')) return;
      event.preventDefault();
      event.stopPropagation();
      event.dataTransfer.dropEffect = 'copy';
      this.assetsEl.classList.add('is-drop-over');
    });
    this.assetsEl.addEventListener('dragleave', (event) => {
      if (event.target === this.assetsEl || !this.assetsEl.contains(event.relatedTarget)) {
        this.assetsEl.classList.remove('is-drop-over');
      }
    });
    this.assetsEl.addEventListener('drop', (event) => {
      this.assetsEl.classList.remove('is-drop-over');
      if (this._isReadOnly() || this._mutating) return;
      const files = [...(event.dataTransfer?.files ?? [])];
      if (!files.length) return;
      event.preventDefault();
      event.stopPropagation();
      void this.stageFiles(files);
    });

    this.statusEl = el('div', 'h3cmp-status', '');
    this.statusEl.setAttribute('role', 'status');

    this.root.append(head, toolbar, binsWrap, this.assetsEl, this.statusEl, this.stageInput, this.relinkInput);
    this._syncControlStates();
  }

  _currentProjectId() {
    return this.studio?._currentProjectId?.() || this.projectId || null;
  }

  _currentState() {
    return this.studio?.host?.editor?.state ?? null;
  }

  _isReadOnly() {
    const editor = this.studio?.host?.editor ?? null;
    return (editor?.readOnly?.length ?? 0) > 0 || editor?.promptDraftsReady?.() === false;
  }

  _syncControlStates() {
    const readOnly = this._isReadOnly();
    const busy = Boolean(this._mutating);
    const disabled = readOnly || busy;
    const roTip = 'Timeline is currently read-only.';
    const busyTip = 'Wait for the current Media Pool action to finish.';

    if (this.importBtn) {
      this.importBtn.disabled = disabled;
      this.importBtn.title = readOnly
        ? roTip
        : busy
          ? busyTip
          : 'Stage video, audio, or still files into the selected bin without adding to the timeline';
    }
    if (this.newBinBtn) {
      this.newBinBtn.disabled = disabled;
      this.newBinBtn.title = readOnly ? roTip : busy ? busyTip : 'Create a new bin inside the selected bin';
    }
    if (this.renameBinBtn) {
      this.renameBinBtn.disabled = disabled;
      this.renameBinBtn.title = readOnly ? roTip : busy ? busyTip : 'Rename the selected bin';
    }
    if (this.nestSelect) {
      this.nestSelect.disabled = disabled;
      this.nestSelect.title = readOnly ? roTip : busy ? busyTip : 'Nest selected bin under another bin';
    }
    if (this.deleteBinBtn) {
      this.deleteBinBtn.disabled = disabled;
      this.deleteBinBtn.title = readOnly ? roTip : busy ? busyTip : 'Delete the selected bin';
    }
    if (this.binSaveBtn) {
      this.binSaveBtn.disabled = disabled;
    }
    if (this.binNameInput) {
      this.binNameInput.disabled = disabled;
    }
    for (const entry of this._cardControls ?? []) {
      if (entry.card) entry.card.draggable = !disabled;
      if (entry.insertBtn) {
        entry.insertBtn.disabled = disabled;
        entry.insertBtn.title = readOnly ? roTip : busy ? busyTip : 'Insert at Playhead';
      }
      if (entry.relinkBtn) {
        entry.relinkBtn.disabled = disabled;
        entry.relinkBtn.title = readOnly ? roTip : busy ? busyTip : 'Replace this asset file';
      }
      if (entry.moveSel) {
        entry.moveSel.disabled = disabled;
        entry.moveSel.title = readOnly ? roTip : busy ? busyTip : 'Move asset to another bin';
      }
    }
  }

  async _withMutation(fn) {
    if (this._mutating) return { skipped: true, value: undefined };
    this._mutating = true;
    this._syncControlStates();
    try {
      return { skipped: false, value: await fn() };
    } finally {
      this._mutating = false;
      this._syncControlStates();
    }
  }

  resetForProject(projectId = null) {
    this._loadToken = (this._loadToken ?? 0) + 1;
    this.projectId = projectId || null;
    this.masterBinId = '';
    this.bins = [];
    this.assets = [];
    this.selectedBinId = '';
    this.activeFilter = 'all';
    this.searchQuery = '';
    if (this.searchInput) this.searchInput.value = '';
    this.loading = false;
    this.error = '';
    this._relinkAsset = null;
    this.closeBinForm({ restoreFocus: false });
    this.render();
    this._setStatus(this.projectId ? '' : 'Save or open a project to use the Media Pool.');
  }

  _setStatus(text, { isError = false, announce = false } = {}) {
    setText(this.statusEl, text || '');
    this.statusEl.classList.toggle('is-error', Boolean(isError));
    if (announce && text) this.announcer.announce(text);
  }

  async _apiJson(path, { method = 'GET', body = null } = {}) {
    if (!this.fetchImpl) throw new Error('Network client is unavailable.');
    const init = { method, headers: {} };
    if (body !== null) {
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(body);
    }
    const res = await this.fetchImpl(path, init);
    const { data } = await readJsonResponseSafe(res);
    if (!res.ok || data?.ok === false) {
      throw new Error(formatUserError(data?.error || `HTTP ${res.status}`, 'Media Pool request failed.'));
    }
    return data ?? {};
  }

  _applyPayload(data) {
    if (!data || typeof data !== 'object') return;
    this.masterBinId = data.master_bin_id || this.masterBinId || '';
    this.bins = Array.isArray(data.bins) ? data.bins : [];
    this.assets = Array.isArray(data.assets) ? data.assets : [];
    if (!this.selectedBinId || !this.bins.some((b) => b.id === this.selectedBinId)) {
      this.selectedBinId = this.masterBinId || this.bins[0]?.id || '';
    }
    this.render();
  }

  async load({ projectId = null, sync = true } = {}) {
    const pid = projectId || this._currentProjectId();
    const token = ++this._loadToken;
    this.projectId = pid;
    if (!pid) {
      this.bins = [];
      this.assets = [];
      this.masterBinId = '';
      this.selectedBinId = '';
      this.loading = false;
      this.error = '';
      this.render();
      this._setStatus('Save or open a project to use the Media Pool.');
      return null;
    }
    this.loading = true;
    this.error = '';
    this._syncControlStates();
    this.renderAssets();
    this._setStatus('Loading Media Pool…');
    try {
      const data = await this._apiJson(`/h3c/projects/${encodeURIComponent(pid)}/media-pool?sync=${sync ? '1' : '0'}`);
      if (token !== this._loadToken || (this._currentProjectId() && this._currentProjectId() !== pid)) {
        return null;
      }
      this.loading = false;
      this.error = '';
      this._applyPayload(data);
      this._setStatus(`${this.assets.length} asset${this.assets.length === 1 ? '' : 's'} in ${this.bins.length} bin${this.bins.length === 1 ? '' : 's'}.`);
      return data;
    } catch (error) {
      if (token !== this._loadToken) return null;
      this.loading = false;
      this.error = formatUserError(error, 'Could not load Media Pool.');
      this._setStatus(this.error, { isError: true });
      this._syncControlStates();
      this.renderAssets();
      return null;
    } finally {
      if (token === this._loadToken && this.loading) {
        this.loading = false;
        this._syncControlStates();
        this.renderAssets();
      }
    }
  }

  refreshUsage() {
    this._syncControlStates();
    if (!this.bins.length && !this.assets.length) return;
    this.renderFilters();
    this.renderAssets();
  }

  openBinForm(mode) {
    if (this._isReadOnly()) {
      this._setStatus('Timeline is currently read-only.', { isError: true, announce: true });
      return;
    }
    if (this._mutating) return;
    this._pendingBinAction = mode;
    this.binForm.hidden = false;
    if (mode === 'rename') {
      const current = this.bins.find((b) => b.id === this.selectedBinId);
      this.binNameInput.value = current?.name ?? '';
      this.binNameInput.placeholder = 'New bin name…';
    } else {
      this.binNameInput.value = '';
      this.binNameInput.placeholder = 'Bin name (e.g. B-Roll, VO)…';
    }
    this.binNameInput.focus?.();
    this.binNameInput.select?.();
  }

  closeBinForm({ restoreFocus = false } = {}) {
    this._pendingBinAction = null;
    this.binForm.hidden = true;
    this.binNameInput.value = '';
    if (restoreFocus) this.newBinBtn.focus?.();
  }

  async submitBinForm() {
    if (this._isReadOnly()) {
      this._setStatus('Timeline is currently read-only.', { isError: true, announce: true });
      return;
    }
    if (this._mutating) return;
    const pid = this._currentProjectId();
    const rawName = this.binNameInput.value.trim();
    if (!pid || !rawName) return;
    const mode = this._pendingBinAction || 'create';
    let savedOk = false;
    await this._withMutation(async () => {
      try {
        if (mode === 'rename' && this.selectedBinId) {
          const data = await this._apiJson(`/h3c/projects/${encodeURIComponent(pid)}/media-pool/bins`, {
            method: 'POST',
            body: { action: 'rename', bin_id: this.selectedBinId, new_name: rawName },
          });
          if (this._currentProjectId() && this._currentProjectId() !== pid) return;
          this._applyPayload(data);
          this._setStatus(`Renamed bin to "${rawName}".`, { announce: true });
        } else {
          const data = await this._apiJson(`/h3c/projects/${encodeURIComponent(pid)}/media-pool/bins`, {
            method: 'POST',
            body: { action: 'create', name: rawName, parent_id: this.selectedBinId || this.masterBinId || null },
          });
          if (this._currentProjectId() && this._currentProjectId() !== pid) return;
          if (data.bin?.id) this.selectedBinId = data.bin.id;
          this._applyPayload(data);
          this._setStatus(`Created bin "${rawName}".`, { announce: true });
        }
        savedOk = true;
      } catch (error) {
        this._setStatus(formatUserError(error, 'Could not update bin.'), { isError: true, announce: true });
      }
    });
    if (savedOk) this.closeBinForm({ restoreFocus: true });
  }

  async nestBin(binId, parentId) {
    if (this._isReadOnly()) {
      this._setStatus('Timeline is currently read-only.', { isError: true, announce: true });
      this.renderBins();
      return;
    }
    if (this._mutating) return;
    const pid = this._currentProjectId();
    if (!pid || !binId) return;
    await this._withMutation(async () => {
      try {
        const data = await this._apiJson(`/h3c/projects/${encodeURIComponent(pid)}/media-pool/bins`, {
          method: 'POST',
          body: { action: 'nest', bin_id: binId, parent_id: parentId },
        });
        if (this._currentProjectId() && this._currentProjectId() !== pid) return;
        this._applyPayload(data);
        this._setStatus('Updated bin hierarchy.', { announce: true });
      } catch (error) {
        this._setStatus(formatUserError(error, 'Could not nest bin.'), { isError: true, announce: true });
        this.renderBins();
      }
    });
  }

  async deleteBin(binId) {
    if (this._isReadOnly()) {
      this._setStatus('Timeline is currently read-only.', { isError: true, announce: true });
      return;
    }
    if (this._mutating || this._confirmingDelete) return;
    const pid = this._currentProjectId();
    if (!pid || !binId) return;
    const targetBin = this.bins.find((b) => b.id === binId);
    if (!targetBin || targetBin.is_master) return;

    const directAssets = this.assets.filter((a) => a && a.bin_id === binId).length;
    const directChildBins = this.bins.filter((b) => b && b.parent_id === binId && b.id !== binId).length;
    const assetSummary = `${directAssets} asset${directAssets === 1 ? '' : 's'} will move to Master`;
    const childSummary = `${directChildBins} child bin${directChildBins === 1 ? '' : 's'} will move up`;

    this._confirmingDelete = true;
    let confirmed = false;
    try {
      confirmed = await openConfirmDialog({
        title: 'Delete bin?',
        message: `Delete bin "${targetBin.name}"? ${assetSummary} and ${childSummary}.`,
        confirmLabel: 'Delete bin',
        cancelLabel: 'Cancel',
        danger: true,
        container: this.studio?.root ?? (typeof document !== 'undefined' ? document.body : null),
        fallbackFocus: () => this.deleteBinBtn,
      });
    } finally {
      this._confirmingDelete = false;
    }
    if (!confirmed) return;
    if (this._isReadOnly()) {
      this._setStatus('Timeline is currently read-only.', { isError: true, announce: true });
      return;
    }
    if (this._mutating || (this._currentProjectId() && this._currentProjectId() !== pid)) return;

    let deletedOk = false;
    await this._withMutation(async () => {
      try {
        const data = await this._apiJson(`/h3c/projects/${encodeURIComponent(pid)}/media-pool/bins`, {
          method: 'POST',
          body: { action: 'delete', bin_id: binId },
        });
        if (this._currentProjectId() && this._currentProjectId() !== pid) return;
        this.selectedBinId = data.master_bin_id || this.masterBinId || '';
        this._applyPayload(data);
        const moved = Number(data.moved_assets) || 0;
        const note = moved > 0
          ? `Deleted bin; moved ${moved} asset${moved === 1 ? '' : 's'} to Master.`
          : 'Deleted bin.';
        this._setStatus(note, { announce: true });
        deletedOk = true;
      } catch (error) {
        this._setStatus(formatUserError(error, 'Could not delete bin.'), { isError: true, announce: true });
      }
    });
    if (deletedOk) this.newBinBtn.focus?.();
  }

  async moveAssets(assetIds, targetBinId) {
    if (this._isReadOnly()) {
      this._setStatus('Timeline is currently read-only.', { isError: true, announce: true });
      this.renderAssets();
      return;
    }
    if (this._mutating) return;
    const pid = this._currentProjectId();
    if (!pid || !assetIds?.length || !targetBinId) return;
    await this._withMutation(async () => {
      try {
        const data = await this._apiJson(`/h3c/projects/${encodeURIComponent(pid)}/media-pool/assets/move`, {
          method: 'POST',
          body: { asset_ids: assetIds, bin_id: targetBinId },
        });
        if (this._currentProjectId() && this._currentProjectId() !== pid) return;
        this._applyPayload(data);
        const binName = this.bins.find((b) => b.id === targetBinId)?.name || 'bin';
        this._setStatus(`Moved ${assetIds.length} asset${assetIds.length === 1 ? '' : 's'} to ${binName}.`, { announce: true });
      } catch (error) {
        this._setStatus(formatUserError(error, 'Could not move asset.'), { isError: true, announce: true });
        this.renderAssets();
      }
    });
  }

  async stageFiles(files, { binId = null } = {}) {
    if (this._isReadOnly()) {
      this._setStatus('Timeline is currently read-only.', { isError: true, announce: true });
      return { ok: false, staged: [], failed: [], error: 'Timeline is currently read-only.' };
    }
    if (this._mutating) {
      return { ok: false, staged: [], failed: [], reason: 'busy', error: 'Wait for the current Media Pool action to finish.' };
    }
    const pid = this._currentProjectId();
    const host = this.studio?.host;
    if (!pid) {
      this._setStatus('Save or open a project before staging media.', { isError: true, announce: true });
      return { ok: false, staged: [], failed: [] };
    }
    const { value } = await this._withMutation(async () => {
      const targetBin = binId || this.selectedBinId || this.masterBinId || null;
      const list = Array.from(files ?? []);
      const staged = [];
      const failed = [];
      const reservedClipIds = [];

      for (let i = 0; i < list.length; i += 1) {
        const file = list[i];
        const kind = detectUploadMediaKind(file);
        const name = file?.name || `media_${i + 1}`;
        if (!kind) {
          failed.push({ name, error: 'Unsupported media file type.' });
          continue;
        }
        this._setStatus(`Staging ${i + 1} of ${list.length}: ${name}…`);
        try {
          if (kind === 'video') {
            if (typeof host?.importVideo !== 'function') {
              throw new Error('Video import is unavailable on this host.');
            }
            const baseState = this._currentState() || { boxes: [] };
            const idPoolState = {
              ...baseState,
              boxes: [...(baseState.boxes ?? []), ...reservedClipIds.map((id) => ({ id }))],
            };
            const stagedClipId = model.newId(idPoolState);
            reservedClipIds.push(stagedClipId);
            const seed = model.newSeed();
            const res = await host.importVideo(file, { boxId: stagedClipId, seed, activateTake: false });
            if (!res || res.ok === false) throw new Error(res?.error || 'Video upload failed.');
            const importName = String(res.entry?.source_name || name).trim();
            const boundBoxId = res.box_id || stagedClipId;
            staged.push({
              kind: 'video',
              label: importName,
              filename: importName,
              source_key: `video:${importName.toLowerCase()}`,
              file: {},
              meta: {
                box_id: boundBoxId,
                seed,
                source_name: importName,
                frames: Math.max(1, Math.round(Number(res.frames) || 1)),
                width: Number(res.width) || 0,
                height: Number(res.height) || 0,
                take_created: res.entry?.created || '',
                imported: true,
              },
            });
          } else if (kind === 'audio') {
            if (typeof host?.uploadAudio !== 'function') {
              throw new Error('Audio upload is unavailable on this host.');
            }
            const uploaded = await host.uploadAudio(file);
            const fileRef = uploaded?.file || uploaded;
            if (!fileRef?.filename) throw new Error('Audio upload did not return a file reference.');
            staged.push({
              kind: 'audio',
              label: name,
              filename: fileRef.filename,
              source_key: `file:${mediaFileKey(fileRef)}`,
              file: {
                filename: fileRef.filename,
                ...(fileRef.subfolder ? { subfolder: fileRef.subfolder } : {}),
                ...(fileRef.type ? { type: fileRef.type } : {}),
              },
              meta: {
                ...(Number.isFinite(Number(uploaded?.duration)) ? { duration: Number(uploaded.duration) } : {}),
              },
            });
          } else if (kind === 'still') {
            const uploadFn = host?.uploadImage || host?.uploadPicture;
            if (typeof uploadFn !== 'function') {
              throw new Error('Image upload is unavailable on this host.');
            }
            const uploaded = await uploadFn.call(host, file);
            const fileRef = uploaded?.file || uploaded;
            if (!fileRef?.filename) throw new Error('Image upload did not return a file reference.');
            staged.push({
              kind: 'still',
              label: name,
              filename: fileRef.filename,
              source_key: `file:${mediaFileKey(fileRef)}`,
              file: {
                filename: fileRef.filename,
                ...(fileRef.subfolder ? { subfolder: fileRef.subfolder } : {}),
                ...(fileRef.type ? { type: fileRef.type } : {}),
              },
              meta: { role: 'picture' },
            });
          }
        } catch (error) {
          failed.push({ name, error: formatUserError(error, 'Upload failed.') });
        }
      }

      if (staged.length) {
        try {
          const data = await this._apiJson(`/h3c/projects/${encodeURIComponent(pid)}/media-pool/assets`, {
            method: 'POST',
            body: { assets: staged, bin_id: targetBin, sync: false },
          });
          if (this._currentProjectId() && this._currentProjectId() !== pid) {
            return { ok: false, staged: [], failed };
          }
          this._applyPayload(data);
          this._setStatus(
            `Staged ${staged.length} file${staged.length === 1 ? '' : 's'} into Media Pool.${failed.length ? ` ${failed.length} failed.` : ''}`,
            { isError: failed.length > 0, announce: true },
          );
        } catch (error) {
          this._setStatus(formatUserError(error, 'Could not index staged media.'), { isError: true, announce: true });
          return { ok: false, staged: [], failed };
        }
      } else if (failed.length) {
        this._setStatus(failed[0].error || 'Could not stage files.', { isError: true, announce: true });
      }
      return { ok: staged.length > 0, staged, failed };
    });
    return value ?? { ok: false, staged: [], failed: [] };
  }

  triggerRelink(asset) {
    if (!asset) return;
    if (this._isReadOnly()) {
      this._setStatus('Timeline is currently read-only.', { isError: true, announce: true });
      return;
    }
    if (this._mutating) return;
    this._relinkAsset = asset;
    if (asset.kind === 'video') this.relinkInput.accept = VIDEO_ACCEPT;
    else if (asset.kind === 'audio') this.relinkInput.accept = 'audio/*,.wav,.mp3,.flac,.ogg,.m4a,.aac,.opus,.aiff';
    else this.relinkInput.accept = 'image/*,.png,.jpg,.jpeg,.webp';
    this.relinkInput.click();
  }

  async relinkAssetWithFile(asset, file) {
    const pid = this._currentProjectId();
    const host = this.studio?.host;
    const editor = host?.editor ?? null;
    const editHost = editor?.host ?? host;
    const notifyToast = (msg) => (editHost?.showToast || editHost?.showStatusToast)?.call(editHost, msg);
    if (!pid || !asset || !file) return { ok: false };
    if (this._isReadOnly()) {
      const msg = 'Timeline is currently read-only.';
      this._setStatus(msg, { isError: true, announce: true });
      return { ok: false, error: msg };
    }
    if (this._mutating) {
      return { ok: false, reason: 'busy', error: 'Wait for the current Media Pool action to finish.' };
    }
    const state = this._currentState();
    if (asset.kind === 'video' && state) {
      const clipId = asset.meta?.box_id || '';
      const existingClip = clipId ? (state.boxes ?? []).find((b) => b.id === clipId) : null;
      if (existingClip?.track && tracks.isTrackLocked(state, existingClip.track)) {
        const msg = tracks.trackLockedMessage(state, existingClip.track);
        notifyToast(msg);
        this._setStatus(msg, { isError: true, announce: true });
        return { ok: false, reason: 'track_locked', error: msg };
      }
    } else if (asset.kind === 'audio' && state) {
      const oldKey = mediaFileKey(asset.file);
      if (oldKey) {
        const lockedClip = (state.audio_clips ?? []).find(
          (clip) => mediaFileKey(clip.file) === oldKey && clip.track && tracks.isTrackLocked(state, clip.track),
        );
        if (lockedClip) {
          const msg = tracks.trackLockedMessage(state, lockedClip.track);
          notifyToast(msg);
          this._setStatus(msg, { isError: true, announce: true });
          return { ok: false, reason: 'track_locked', error: msg };
        }
      }
    }
    const { value } = await this._withMutation(async () => {
      this._setStatus(`Relinking ${asset.label || asset.filename}…`);
      try {
        let updatedAsset = null;
        if (asset.kind === 'video') {
          if (typeof host?.importVideo !== 'function') throw new Error('Video import is unavailable.');
          const clipId = asset.meta?.box_id || model.newId(state || { boxes: [] });
          const existingIndex = (state?.boxes ?? []).findIndex((b) => b.id === clipId);
          const existingClip = existingIndex >= 0 ? state.boxes[existingIndex] : null;
          const seed = existingClip?.seed ?? (Number.isFinite(Number(asset.meta?.seed)) ? Number(asset.meta.seed) : model.newSeed());
          const res = await host.importVideo(file, { boxId: clipId, seed, activateTake: Boolean(existingClip) });
          if (!res || res.ok === false) throw new Error(res?.error || 'Video relink failed.');
          const importName = String(res.entry?.source_name || file.name || asset.filename).trim();
          const frames = Math.max(1, Math.round(Number(res.frames) || existingClip?.frames || 1));
          if (existingClip && state) {
            const canReconcileMarkers = Boolean(state.markers?.length && !model.isMarkerReconcileSuppressed(state));
            const beforeMarkers = canReconcileMarkers && model.getMarkerRipple(state)
              ? model.snapshotClipPlacements(state)
              : null;
            const prevVisible = tracks.enabled(state) ? model.visibleFrames(state, existingIndex) : 0;
            editHost?.undoStep?.();
            existingClip.frames = frames;
            existingClip.exact = true;
            existingClip.imported = true;
            if (importName) existingClip.import_name = importName;
            else delete existingClip.import_name;
            if (Number.isInteger(existingClip.trim_in) && existingClip.trim_in >= frames) delete existingClip.trim_in;
            if (Number.isInteger(existingClip.trim_out) && existingClip.trim_out > frames) delete existingClip.trim_out;
            if (
              Number.isInteger(existingClip.trim_in)
              && Number.isInteger(existingClip.trim_out)
              && existingClip.trim_out <= existingClip.trim_in
            ) {
              delete existingClip.trim_in;
              delete existingClip.trim_out;
            }
            if (tracks.enabled(state) && model.visibleFrames(state, existingIndex) > prevVisible) {
              tracks.resolveOverlaps(state, {
                trackId: existingClip.track,
                duration: (_, idx) => model.visibleFrames(state, idx),
              });
            }
            if (canReconcileMarkers) {
              if (beforeMarkers) model.reconcileMarkers(state, beforeMarkers);
              else model.clampMarkers(state);
            }
            if (typeof res.entry?.created === 'string' && res.entry.created) {
              editHost?.setActiveTake?.(clipId, res.entry.created);
            }
            editor?.commit?.();
            editHost?.undoStep?.();
          }
          updatedAsset = {
            id: asset.id,
            kind: 'video',
            label: importName,
            filename: importName,
            source_key: `video:${importName.toLowerCase()}`,
            file: {},
            meta: {
              ...(asset.meta || {}),
              box_id: res.box_id || clipId,
              seed,
              source_name: importName,
              frames,
              width: Number(res.width) || 0,
              height: Number(res.height) || 0,
              take_created: res.entry?.created || '',
            },
          };
        } else if (asset.kind === 'audio') {
          if (typeof host?.uploadAudio !== 'function') throw new Error('Audio upload is unavailable.');
          const uploaded = await host.uploadAudio(file);
          const fileRef = uploaded?.file || uploaded;
          if (!fileRef?.filename) throw new Error('Audio upload failed.');
          const oldKey = mediaFileKey(asset.file);
          if (oldKey && state) {
            const matching = (state.audio_clips ?? []).filter((clip) => mediaFileKey(clip.file) === oldKey);
            if (matching.length) {
              editHost?.undoStep?.();
              for (const clip of matching) clip.file = { ...fileRef };
              editor?.commit?.();
              editHost?.undoStep?.();
            }
          }
          updatedAsset = {
            id: asset.id,
            kind: 'audio',
            label: file.name || fileRef.filename,
            filename: fileRef.filename,
            source_key: `file:${mediaFileKey(fileRef)}`,
            file: { ...fileRef },
            meta: { ...(asset.meta || {}) },
          };
        } else {
          const uploadFn = host?.uploadImage || host?.uploadPicture;
          if (typeof uploadFn !== 'function') throw new Error('Image upload is unavailable.');
          const uploaded = await uploadFn.call(host, file);
          const fileRef = uploaded?.file || uploaded;
          if (!fileRef?.filename) throw new Error('Image upload failed.');
          const oldKey = mediaFileKey(asset.file);
          if (oldKey && state) {
            const matching = (state.pictures ?? []).filter((pic) => mediaFileKey(pic.file) === oldKey);
            if (matching.length) {
              editHost?.undoStep?.();
              for (const pic of matching) pic.file = { ...fileRef };
              editor?.commit?.();
              editHost?.undoStep?.();
            }
          }
          updatedAsset = {
            id: asset.id,
            kind: asset.kind,
            label: asset.label || file.name || fileRef.filename,
            filename: fileRef.filename,
            source_key: asset.kind === 'cast' ? asset.source_key : `file:${mediaFileKey(fileRef)}`,
            file: { ...fileRef },
            meta: { ...(asset.meta || {}) },
          };
        }

        const data = await this._apiJson(`/h3c/projects/${encodeURIComponent(pid)}/media-pool/assets`, {
          method: 'POST',
          body: { assets: [updatedAsset], bin_id: asset.bin_id || this.masterBinId || null, sync: false },
        });
        if (this._currentProjectId() && this._currentProjectId() !== pid) {
          return { ok: false };
        }
        this._applyPayload(data);
        this._setStatus(`Relinked ${updatedAsset.label}.`, { announce: true });
        return { ok: true, asset: updatedAsset };
      } catch (error) {
        this._setStatus(formatUserError(error, 'Could not relink asset.'), { isError: true, announce: true });
        return { ok: false, error: formatUserError(error, 'Could not relink asset.') };
      }
    });
    return value ?? { ok: false };
  }

  insertAtPlayhead(asset, { trackId = null } = {}) {
    if (this._isReadOnly()) {
      const msg = 'Timeline is currently read-only.';
      this._setStatus(msg, { isError: true, announce: true });
      return { ok: false, error: msg };
    }
    if (this._mutating) {
      return { ok: false, reason: 'busy', error: 'Wait for the current Media Pool action to finish.' };
    }
    const editor = this.studio?.host?.editor ?? null;
    const state = editor?.state ?? null;
    const host = editor?.host ?? this.studio?.host ?? null;
    const playheadFrame = Number.isFinite(Number(editor?.playheadFrame))
      ? Number(editor.playheadFrame)
      : (Number.isFinite(Number(this.studio?.currentFrame?.())) ? Number(this.studio.currentFrame()) : null);
    const res = insertMediaPoolAsset(asset, {
      editor,
      state,
      host,
      trackId,
      playheadFrame,
    });
    if (!res.ok) {
      this._setStatus(res.error || 'Could not insert media.', { isError: true, announce: true });
      return res;
    }
    if (res.mismatch) {
      if (editor) editor.lastImportMismatch = res.mismatch;
      else if (this.studio) this.studio.emptyImportMismatch = res.mismatch;
      this.studio?.syncSizeMatchNotice?.();
    }
    this.refreshUsage();
    this._setStatus(`Inserted "${asset.label || asset.filename}" at playhead.`, { announce: true });
    return res;
  }

  renderFilters() {
    const state = this._currentState();
    const usageMap = state ? collectTimelineMediaUsage(state) : null;
    const counts = { all: 0, video: 0, audio: 0, still: 0, cast: 0, unused: 0 };
    for (const asset of this.assets) {
      const usage = usageMap ? assetTimelineUsageCount(asset, usageMap) : (Number(asset.usage_count) || 0);
      counts.all += 1;
      if (asset.kind in counts) counts[asset.kind] += 1;
      if (usage === 0) counts.unused += 1;
    }
    for (const [key, label] of MEDIA_POOL_FILTERS) {
      const btn = this.filterButtons.get(key);
      if (!btn) continue;
      btn.setAttribute('aria-selected', String(key === this.activeFilter));
      setText(btn, `${label} (${counts[key] ?? 0})`);
    }
  }

  renderBins() {
    const ordered = buildBinTree(this.bins);
    const countByBin = new Map();
    for (const asset of this.assets) {
      const bid = asset.bin_id || this.masterBinId;
      countByBin.set(bid, (countByBin.get(bid) ?? 0) + 1);
    }
    const nodes = [];
    const hasSelected = ordered.some((b) => b.id === this.selectedBinId);
    for (let i = 0; i < ordered.length; i += 1) {
      const bin = ordered[i];
      const isSelected = bin.id === this.selectedBinId;
      const row = el('button', `h3cmp-bin-row${isSelected ? ' is-active' : ''}`);
      row.type = 'button';
      row.setAttribute('role', 'treeitem');
      row.setAttribute('aria-selected', String(isSelected));
      row.setAttribute('aria-level', String((bin.depth ?? 0) + 1));
      row.tabIndex = (isSelected || (!hasSelected && i === 0)) ? 0 : -1;
      row.style.paddingLeft = `${6 + bin.depth * 14}px`;
      row.dataset.binId = bin.id;
      const ic = icon('folder');
      const nameSpan = el('span', 'h3cmp-bin-name', bin.name);
      const countSpan = el('span', 'h3cmp-bin-count', String(countByBin.get(bin.id) ?? 0));
      row.append(ic, nameSpan, countSpan);
      row.addEventListener('click', () => {
        this.selectedBinId = bin.id;
        this.renderBins();
        this.renderAssets();
        this.announcer.announce(`Selected bin ${bin.name}.`);
      });
      row.addEventListener('dragover', (event) => {
        if (this._isReadOnly() || this._mutating) return;
        if (!hasMediaPoolDrag(event.dataTransfer)) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = 'move';
        row.classList.add('is-drop-over');
      });
      row.addEventListener('dragleave', () => row.classList.remove('is-drop-over'));
      row.addEventListener('drop', (event) => {
        row.classList.remove('is-drop-over');
        if (this._isReadOnly() || this._mutating) return;
        const dragged = parseMediaPoolDrag(event.dataTransfer);
        if (!dragged?.id) return;
        event.preventDefault();
        event.stopPropagation();
        void this.moveAssets([dragged.id], bin.id);
      });
      nodes.push(row);
    }
    this.binTreeEl.replaceChildren(...nodes);

    const activeBin = this.bins.find((b) => b.id === this.selectedBinId);
    const isCustom = Boolean(activeBin && !activeBin.is_master);
    this.binActionsEl.hidden = !isCustom;
    if (isCustom) {
      const descendants = collectDescendantBinIds(this.bins, activeBin.id) || new Set([activeBin.id]);
      const opts = [el('option', null, 'Nest under…')];
      opts[0].value = '';
      for (const candidate of ordered) {
        if (descendants.has(candidate.id)) continue;
        const opt = el('option', null, `${'— '.repeat(candidate.depth)}${candidate.name}`);
        opt.value = candidate.id;
        if (candidate.id === activeBin.parent_id) opt.selected = true;
        opts.push(opt);
      }
      this.nestSelect.replaceChildren(...opts);
    }
  }

  renderAssets() {
    this.assetsEl.setAttribute('aria-busy', this.loading ? 'true' : 'false');

    if (this.loading && !this.assets.length) {
      this._cardControls = [];
      const loader = el('div', 'h3cmp-empty h3cmp-loading', 'Loading Media Pool…');
      loader.setAttribute('role', 'status');
      this.assetsEl.replaceChildren(loader);
      return;
    }

    const buildErrorNode = () => {
      const box = el('div', 'h3cmp-error');
      box.setAttribute('role', 'alert');
      box.append(el('p', 'h3cmp-error-msg', this.error));
      const retryBtn = el('button', 'h3ct-button h3cmp-retry-btn', 'Retry');
      retryBtn.type = 'button';
      retryBtn.disabled = Boolean(this.loading);
      retryBtn.addEventListener('click', () => void this.load({ sync: true }));
      box.append(retryBtn);
      return box;
    };

    if (this.error && !this.assets.length) {
      this._cardControls = [];
      this.assetsEl.replaceChildren(buildErrorNode());
      return;
    }

    const state = this._currentState();
    const usageMap = state ? collectTimelineMediaUsage(state) : null;
    const visible = filterMediaPoolAssets(this.assets, {
      binId: this.selectedBinId,
      bins: this.bins,
      masterBinId: this.masterBinId,
      filter: this.activeFilter,
      query: this.searchQuery,
      usageMap,
    });

    if (!visible.length) {
      this._cardControls = [];
      const empty = el(
        'div',
        'h3cmp-empty',
        this.projectId
          ? 'No matching media in this bin. Drop files here or click + Import to stage media.'
          : 'Open or save a project to browse project media bins.',
      );
      if (this.error) this.assetsEl.replaceChildren(buildErrorNode(), empty);
      else this.assetsEl.replaceChildren(empty);
      return;
    }

    const orderedBins = buildBinTree(this.bins);
    const cardControls = [];
    const cards = visible.map((asset) => {
      const card = el('article', 'h3cmp-card');
      card.setAttribute('role', 'listitem');
      card.draggable = true;
      card.dataset.assetId = asset.id;
      card.dataset.kind = asset.kind;
      card.addEventListener('dragstart', (event) => {
        if (this._isReadOnly() || this._mutating) {
          event.preventDefault?.();
          return;
        }
        if (!event.dataTransfer) return;
        event.dataTransfer.setData(MEDIA_POOL_DRAG_MIME, serializeMediaPoolDrag(asset));
        event.dataTransfer.setData('text/plain', asset.label || asset.filename || asset.id);
        event.dataTransfer.effectAllowed = 'copyMove';
      });

      const top = el('div', 'h3cmp-card-top');
      const title = el('span', 'h3cmp-card-title', asset.label || asset.filename || 'Untitled asset');
      title.title = asset.filename || asset.label || '';
      const badges = el('div', 'h3cmp-badges');
      const kindLabel = asset.kind === 'still' ? 'Still' : asset.kind.charAt(0).toUpperCase() + asset.kind.slice(1);
      badges.append(el('span', `h3cmp-badge is-${asset.kind}`, kindLabel));
      const usage = Number(asset.usage_count) || 0;
      const usageText = usage > 0 ? `${usage}×` : 'Unused';
      const usageBadge = el('span', `h3cmp-badge ${usage > 0 ? 'is-used' : 'is-unused'}`, usageText);
      usageBadge.title = usage > 0 ? `Used ${usage} time${usage === 1 ? '' : 's'} on the timeline` : 'Not yet placed on the timeline';
      badges.append(usageBadge);
      top.append(title, badges);

      const metaParts = [];
      if (asset.filename && asset.filename !== asset.label) metaParts.push(asset.filename);
      if (asset.meta?.frames) metaParts.push(`${asset.meta.frames}f`);
      if (asset.meta?.width && asset.meta?.height) metaParts.push(`${asset.meta.width}×${asset.meta.height}`);
      if (Number.isFinite(Number(asset.meta?.duration)) && Number(asset.meta.duration) > 0) {
        metaParts.push(`${Number(asset.meta.duration).toFixed(1)}s`);
      }
      const metaEl = el('div', 'h3cmp-card-meta', metaParts.join(' · ') || 'Project media');

      const actions = el('div', 'h3cmp-card-actions');
      const insertBtn = el('button', 'h3ct-button', 'Insert at Playhead');
      insertBtn.type = 'button';
      insertBtn.addEventListener('click', () => this.insertAtPlayhead(asset));

      const relinkBtn = el('button', 'h3ct-button', 'Relink');
      relinkBtn.type = 'button';
      relinkBtn.addEventListener('click', () => this.triggerRelink(asset));

      const moveSel = el('select', 'h3cmp-move-select');
      moveSel.setAttribute('aria-label', `Move ${asset.label || asset.filename} to bin`);
      for (const b of orderedBins) {
        const opt = el('option', null, `${'— '.repeat(b.depth)}${b.name}`);
        opt.value = b.id;
        if (b.id === (asset.bin_id || this.masterBinId)) opt.selected = true;
        moveSel.append(opt);
      }
      moveSel.addEventListener('change', () => {
        if (moveSel.value && moveSel.value !== asset.bin_id) {
          void this.moveAssets([asset.id], moveSel.value);
        }
      });

      cardControls.push({ card, insertBtn, relinkBtn, moveSel });
      actions.append(insertBtn, relinkBtn, moveSel);
      card.append(top, metaEl, actions);
      return card;
    });

    this._cardControls = cardControls;
    if (this.error) this.assetsEl.replaceChildren(buildErrorNode(), ...cards);
    else this.assetsEl.replaceChildren(...cards);
    this._syncControlStates();
  }

  render() {
    this.renderFilters();
    this.renderBins();
    this.renderAssets();
    this._syncControlStates();
  }
}
