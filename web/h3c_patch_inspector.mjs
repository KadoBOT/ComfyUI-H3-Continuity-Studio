// Contextual Patch Inspector mounted in Studio's right Inspector drawer when inspecting a clip patch
// (`Studio.inspect({ kind: 'patch', boxId, patchId })`).
// Exposes clean extension registries (`registerAudioMode`, `registerKindSection`) so Milestone 2 cleanly plugs in
// audio-only modes (`mute`, `duck`, `ai_audio_only`) and `keyframe_chunk` without rewriting the inspector shell.
import * as model from './h3c_timeline_model.mjs?v=8b58f81142da';
import * as tracks from './h3c_tracks.mjs?v=a59b73d913fe';
import {MAX_TAKES, TakesPanel} from './h3c_takes.mjs?v=3d1b69b87f3a';
import {parseJSON} from './h3c_project.mjs?v=0882b8a6265a';
import {setText} from './h3c_dom.mjs?v=584a9bf55653';

const STYLE_ID = 'h3c-patch-inspector-style';
const CSS = `
.h3cp-root { display: flex; flex-direction: column; gap: 8px; min-width: 0; font-size: 13px; }
.h3cp-root[hidden], .h3cp-root [hidden] { display: none; }
.h3cp-head { display: flex; flex-direction: column; gap: 3px; padding: 6px 8px; background: rgba(0,0,0,.18);
  border: 1px solid #3a4254; border-radius: 4px; }
.h3cp-range { font-weight: 600; font-variant-numeric: tabular-nums; }
.h3cp-snapped { font-size: 12px; color: #aab1bd; font-variant-numeric: tabular-nums; }
.h3cp-stale-banner { display: flex; flex-direction: column; gap: 6px; padding: 8px; border-radius: 4px;
  background: #3b2a17; border: 1px solid #d9a04a; color: #f6e3bf; }
.h3cp-stale-banner p { margin: 0; }
.h3cp-mode-switcher { display: flex; gap: 4px; flex-wrap: wrap; }
.h3cp-mode-switcher button[aria-pressed="true"] { border-color: #7eaef5; background: #263650; }
.h3cp-section { display: flex; flex-direction: column; gap: 6px; padding: 6px 8px; background: rgba(0,0,0,.12);
  border: 1px solid #343a46; border-radius: 4px; min-width: 0; }
.h3cp-row { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; min-width: 0; }
.h3cp-field { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.h3cp-field-inline { display: inline-flex; align-items: center; gap: 5px; }
.h3cp-label { font-size: 12px; color: #aab1bd; }
.h3cp-prompt { width: 100%; min-height: 76px; resize: vertical; }
.h3cp-chips { display: flex; align-items: center; gap: 4px; flex-wrap: wrap; }
.h3cp-chunk-chip { border-color: #5b8fe8; font-weight: 600; }
.h3cp-chunk-chip.loosened { opacity: .55; border-style: dashed; }
.h3cp-ai-assist { display: flex; flex-direction: column; gap: 6px; padding: 6px 8px; background: rgba(30,45,70,.24);
  border: 1px solid #425374; border-radius: 4px; }
.h3cp-ai-head { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.h3cp-ai-title { font-weight: 600; margin-right: auto; }
.h3cp-media-route { margin: 0; font-size: 11px; color: #a7c0e8; }
.h3cp-ai-history { display: flex; flex-direction: column; gap: 4px; max-height: 150px; overflow-y: auto; }
.h3cp-ai-turn { padding: 4px 6px; border-radius: 4px; font-size: 12px; overflow-wrap: anywhere; }
.h3cp-ai-turn.user { background: rgba(91,143,232,.18); border-left: 2px solid #5b8fe8; }
.h3cp-ai-turn.assistant { background: rgba(255,255,255,.06); border-left: 2px solid #7ec699; }
.h3cp-ai-input { flex: 1 1 160px; min-width: 0; }
.h3cp-root .h3cp-num { width: 68px; flex: 0 0 auto; }
.h3cp-root .h3cp-seed { width: 110px; flex: 0 0 auto; }
.h3cp-actions { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.h3cp-bypass-btn[aria-pressed="true"] { border-color: #d9a04a; background: #3b2d18; color: #f6e3bf; }
.h3cp-note { margin: 0; font-size: 12px; color: #aab1bd; overflow-wrap: anywhere; }
.h3cp-note.problem { color: #ff8a80; }
.h3cp-duck-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.h3cp-root .h3cp-duck-slider { width: auto; flex: 1 1 120px; min-width: 80px; padding: 0; }
.h3cp-duck-readout { font-size: 12px; font-weight: 600; font-variant-numeric: tabular-nums; min-width: 56px; }
.h3cp-ticks-readout { margin: 0; font-size: 12px; color: #c9b5f2; font-variant-numeric: tabular-nums; }
.h3cp-kf-head { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.h3cp-kf-label { font-weight: 600; font-variant-numeric: tabular-nums; }
.h3cp-kf-thumb-wrap { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.h3cp-kf-thumb { max-width: 160px; max-height: 96px; border-radius: 4px; border: 1px solid #465066; background: #0e1015; object-fit: contain; }
.h3cp-kf-prompt { width: 100%; min-height: 48px; resize: vertical; }
.h3cp-kf-file { display: none; }
.h3cp-render-hint { color: #f0c674; }
`;

export const CHUNK_MEDIA_MODES = [
  ['auto', 'Auto'],
  ['video_audio', 'Video+Audio'],
  ['video', 'Video'],
  ['keyframes', 'Keyframes'],
];

const MEDIA_MODE_LABELS = {
  auto: 'Auto',
  video_audio: 'Video+Audio',
  video: 'Video',
  keyframes: 'Keyframes',
  none: 'Text only',
};

export function formatMediaRouteCaption(route, selectedMode = 'auto') {
  if (route && typeof route === 'object' && route.mode) {
    const label = MEDIA_MODE_LABELS[route.mode] ?? route.mode;
    const detail = route.reason || route.clip_name || '';
    return detail ? `Media route: ${label} (${route.mode}) — ${detail}` : `Media route: ${label} (${route.mode})`;
  }
  const mode = String(selectedMode || 'auto').toLowerCase();
  const fallbacks = {
    auto: 'Media mode: Auto (Video+Audio for omni models, Video for video VLMs, Keyframes fallback)',
    video_audio: 'Media mode: Video+Audio (sends chunk video + audio track)',
    video: 'Media mode: Video (sends chunk video frames)',
    keyframes: 'Media mode: Keyframes (sends extracted PNG keyframes)',
  };
  return fallbacks[mode] ?? `Media mode: ${mode}`;
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function button(label, title, onClick, className = '') {
  const node = el('button', `h3ct-button ${className}`.trim(), label);
  node.type = 'button';
  if (title) node.title = title;
  node.addEventListener('click', (event) => {
    event.preventDefault();
    onClick(event);
  });
  return node;
}

function option(value, text) {
  const node = el('option', null, text);
  node.value = value;
  return node;
}

function injectStyle() {
  if (typeof document === 'undefined' || document.getElementById(STYLE_ID)) return;
  const style = el('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

const formatTakeStamp = (created) => (typeof created === 'string' && created.length >= 16
  ? `${created.slice(5, 10)} ${created.slice(11, 16)}` : String(created || 'saved take'));

function defaultViewUrl(file) {
  if (!file?.filename) return '';
  const params = new URLSearchParams({
    filename: file.filename,
    subfolder: file.subfolder ?? '',
    type: file.type ?? 'output',
  });
  return `/view?${params.toString()}`;
}

function guideFrameOf(patch) {
  if (!patch) return 0;
  const min = Number.isInteger(patch.in_frame) ? patch.in_frame : 0;
  const max = Number.isInteger(patch.out_frame) ? Math.max(min, patch.out_frame - 1) : min;
  const raw = Number.isInteger(patch.guide_frame) ? patch.guide_frame : min;
  return Math.max(min, Math.min(max, raw));
}

function clipLocalPlayhead(inspector, editor, boxIndex) {
  const box = editor?.state?.boxes?.[boxIndex];
  if (!box) return null;
  const globalFrame = inspector?.studio?.currentPlayheadFrame?.() ?? editor.playheadFrame;
  if (!Number.isFinite(globalFrame)) return null;
  const clipStart = tracks.startFrame(editor.state, box.id, (item, i) => model.visibleFrames(editor.state, i));
  const trimIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
  return trimIn + Math.round(globalFrame - clipStart);
}

function computeSnappedWindow(editor, boxIndex, patch, exitModeOverride = null) {
  if (!editor?.state?.boxes?.[boxIndex] || !patch) return null;
  const kind = patch.kind ?? 'ai_chunk';
  if (kind !== 'ai_chunk' && kind !== 'keyframe_chunk') return null;
  const rendered = model.renderedFrames(editor.state, boxIndex);
  if (!(rendered > 0)) return null;
  const context = model.isFresh(editor.state, boxIndex) ? 0 : (editor.host?.context?.() ?? 39);
  const carryBudget = Math.max(model.GRID_BASE, editor.host?.context?.() ?? 39);
  const exitMode = exitModeOverride ?? patch.exit_mode ?? 'keep_ending';
  try {
    return model.computeSnappedPatchWindow(
      rendered,
      context,
      patch.in_frame,
      patch.out_frame,
      exitMode,
      carryBudget,
      model.maxFrames(editor.state),
    );
  } catch {
    return patch.snapped_start != null && patch.snapped_end != null
      ? {snapped_start: patch.snapped_start, snapped_end: patch.snapped_end}
      : null;
  }
}

const DEFAULT_AUDIO_MODES = [
  ['keep_original', {
    id: 'keep_original',
    label: 'Keep Original Audio',
    kinds: ['ai_chunk', 'keyframe_chunk', 'take'],
    usesGpu: true,
    suppressStale: false,
    hint: 'Keep the base clip’s original soundtrack and only replace visuals.',
  }],
  ['regenerate', {
    id: 'regenerate',
    label: 'Regenerate Video + Audio',
    kinds: ['ai_chunk', 'keyframe_chunk', 'take'],
    usesGpu: true,
    suppressStale: false,
    hint: 'Generate new video and audio inside the chunk (20 ms cosine crossfade at boundaries).',
  }],
];

const DEFAULT_KIND_SECTIONS = [
  ['ai_chunk', {
    kind: 'ai_chunk',
    label: 'Visual (AI)',
    showPrompt: true,
    showExitMode: true,
    showLoosenRef: true,
    showRenderControls: true,
    showPatchTakes: true,
    showStaleBanner: true,
  }],
  ['take', {
    kind: 'take',
    label: 'Promoted Take',
    showPrompt: false,
    showExitMode: false,
    showLoosenRef: false,
    showRenderControls: false,
    showPatchTakes: false,
    showStaleBanner: false,
    render(container, {patch}) {
      container.append(el('p', 'h3cp-note',
        `Comp lane from saved clip take (${formatTakeStamp(patch.source_take)}). Zero GPU render — composited non-destructively over f${patch.in_frame}–f${patch.out_frame}.`));
    },
  }],
];

export class PatchInspector {
  static audioModeOptions = new Map(DEFAULT_AUDIO_MODES);
  static kindControls = new Map(DEFAULT_KIND_SECTIONS);

  static registerAudioMode(id, spec) {
    if (!id || typeof id !== 'string') throw new Error('registerAudioMode requires a string id.');
    PatchInspector.audioModeOptions.set(id, {id, usesGpu: true, ...(spec ?? {})});
  }

  static registerKindSection(kind, spec) {
    if (!kind || typeof kind !== 'string') throw new Error('registerKindSection requires a string kind.');
    PatchInspector.kindControls.set(kind, {kind, ...(spec ?? {})});
  }

  // Accepts a Studio instance (owner.host?.editor), a TimelineEditor instance directly, or `{ editor, studio }`.
  constructor(owner) {
    injectStyle();
    if (owner && typeof owner === 'object' && ('editor' in owner || 'studio' in owner) && !owner.state && !owner.pages) {
      this._studio = owner.studio ?? null;
      this._editor = owner.editor ?? null;
    } else if (owner?.state && typeof owner.commit === 'function') {
      this._editor = owner;
      this._studio = null;
    } else {
      this._studio = owner ?? null;
      this._editor = null;
    }

    this.audioModeOptions = new Map();
    this.kindControls = new Map();
    this.target = null; // { boxId, patchId }
    this.aiBusy = false;
    this._aiTicket = 0;
    this._kfBusy = false;
    this._kfTicket = 0;
    this._kfNotes = new Map();
    this._kfDismissedReceipts = new Map();
    this._stillFixPrompts = new Map();
    this._stillGeneratorState = null;
    this._stillProbeTicket = 0;
    this._stillProbeKey = null;
    this._modeSwitcherKey = null;
    this._modeSwitcherButtons = new Map();
    this._kindSectionSpec = null;
    this._kindSectionKey = null;
    this._audioExtraSpec = null;
    this._audioExtraKey = null;
    this.mediaMode = 'auto';
    this._defaultMediaMode = 'auto';
    this._mediaModeUserSet = false;
    this.defaultMediaRoute = null;
    this.lastMediaRoute = null;
    this._patchMediaRoutes = new Map();
    this.note = null;
    this.takesPanel = null;
    this._takesPanelEditor = null;

    this.root = el('div', 'h3cp-root');
    this.root.setAttribute('aria-label', 'Chunk patch inspector');
    this.emptyEl = el('p', 'h3cx-note', 'Patch no longer exists.');
    this.emptyEl.hidden = true;

    this.contentEl = el('div', 'h3cp-root');
    this._buildDom();
    this.root.append(this.emptyEl, this.contentEl);
  }

  get editor() {
    return this._editor ?? this._studio?.host?.editor ?? null;
  }

  get studio() {
    return this._studio ?? null;
  }

  registerAudioMode(id, spec) {
    if (!id || typeof id !== 'string') throw new Error('registerAudioMode requires a string id.');
    this.audioModeOptions.set(id, {id, usesGpu: true, ...(spec ?? {})});
    if (this.target) this.render();
  }

  registerKindSection(kind, spec) {
    if (!kind || typeof kind !== 'string') throw new Error('registerKindSection requires a string kind.');
    this.kindControls.set(kind, {kind, ...(spec ?? {})});
    if (this.target) this.render();
  }

  getAudioModeSpec(id) {
    return this.audioModeOptions.get(id) ?? PatchInspector.audioModeOptions.get(id) ?? null;
  }

  getKindSpec(kind) {
    return this.kindControls.get(kind) ?? PatchInspector.kindControls.get(kind) ?? null;
  }

  audioModesForKind(kind) {
    const merged = new Map(PatchInspector.audioModeOptions);
    for (const [id, spec] of this.audioModeOptions) merged.set(id, spec);
    return [...merged.values()].filter((spec) => !spec.kinds || spec.kinds.includes(kind));
  }

  editableKinds() {
    const merged = new Map(PatchInspector.kindControls);
    for (const [kind, spec] of this.kindControls) merged.set(kind, spec);
    return [...merged.values()].filter((spec) => spec.kind !== 'take');
  }

  syncDefaultMediaMode(mode, route = null) {
    if (CHUNK_MEDIA_MODES.some(([id]) => id === mode)) {
      this._defaultMediaMode = mode;
      if (!this._mediaModeUserSet) {
        this.mediaMode = mode;
        if (this.mediaModeSelect) this.mediaModeSelect.value = mode;
      }
    }
    this.defaultMediaRoute = route ?? null;
    if (this.mediaRouteEl) setText(this.mediaRouteEl, formatMediaRouteCaption(this._effectiveMediaRoute(), this.mediaMode));
  }

  _effectiveMediaRoute() {
    if (this.lastMediaRoute) return this.lastMediaRoute;
    if (!this._mediaModeUserSet || this.mediaMode === this._defaultMediaMode) return this.defaultMediaRoute;
    return null;
  }

  _targetKey() {
    return this.target ? `${this.target.boxId}:${this.target.patchId}` : null;
  }

  show(boxId, patchId) {
    const prevKey = this._targetKey();
    const nextKey = boxId && patchId ? `${boxId}:${patchId}` : null;
    this.target = nextKey ? {boxId, patchId} : null;
    if (prevKey !== nextKey) {
      this.note = null;
      if (this.aiNoteEl) {
        setText(this.aiNoteEl, '');
        this.aiNoteEl.classList.remove('problem');
        this.aiNoteEl.hidden = true;
      }
      this.lastMediaRoute = nextKey ? (this._patchMediaRoutes.get(nextKey) ?? null) : null;
      this._stillProbeKey = null;
    }
    this.render();
  }

  invalidateStillProbe({rerender = true} = {}) {
    this._stillProbeKey = null;
    this._stillGeneratorState = null;
    this._stillProbeTicket += 1;
    if (rerender && this.target) this.render();
  }

  inspect(boxId, patchId) {
    return this.show(boxId, patchId);
  }

  open(target) {
    return this.show(target?.boxId, target?.patchId);
  }

  _resolveTarget(boxId, patchId) {
    const editor = this.editor;
    if (!editor || !boxId || !patchId) return null;
    const boxIndex = editor.state.boxes.findIndex((b) => b.id === boxId);
    if (boxIndex < 0) return null;
    const box = editor.state.boxes[boxIndex];
    const patch = (box.patches ?? []).find((p) => p.id === patchId) ?? null;
    if (!patch) return null;
    const patchStatus = editor.patchStatusOf?.(box, patch.id) ?? null;
    const isStale = Boolean(editor.isPatchStale?.(box, patch));
    const readOnly = (editor.readOnly?.length ?? 0) > 0;
    return {editor, box, boxIndex, patch, patchStatus, isStale, readOnly};
  }

  _resolve() {
    if (!this.target) return null;
    return this._resolveTarget(this.target.boxId, this.target.patchId);
  }

  _updateSpecific(boxId, patchId, updates, options = {}) {
    const ctx = this._resolveTarget(boxId, patchId);
    if (!ctx || ctx.readOnly) return null;
    const isCurrent = this.target?.boxId === boxId && this.target?.patchId === patchId;
    try {
      const updated = ctx.editor.updatePatch
        ? ctx.editor.updatePatch(ctx.box.id, ctx.patch.id, updates, options)
        : (() => {
            if (!options.typing) ctx.editor.host?.undoStep?.();
            const res = model.updatePatch(ctx.editor.state, ctx.boxIndex, ctx.patch.id, updates, options);
            if (options.typing) ctx.editor.typed?.();
            else ctx.editor.commit();
            if (!options.typing) ctx.editor.host?.undoStep?.();
            return res;
          })();
      if (isCurrent) {
        this.note = null;
        if (!options.typing) this.render();
      }
      return updated;
    } catch (error) {
      if (isCurrent) {
        this.note = {text: error?.message ?? String(error), problem: true};
        this.render();
      }
      return null;
    }
  }

  _update(updates, options = {}) {
    if (!this.target) return null;
    return this._updateSpecific(this.target.boxId, this.target.patchId, updates, options);
  }

  takeCount() {
    const count = Math.round(Number(this.takesSelect?.value));
    return Number.isFinite(count) ? Math.min(MAX_TAKES, Math.max(1, count)) : 1;
  }

  insertReference(text) {
    const ctx = this._resolve();
    if (!ctx || ctx.readOnly || this.promptWrapEl.hidden) return false;
    const area = this.promptEl;
    const current = area.value ?? '';
    const start = Number.isInteger(area.selectionStart) ? area.selectionStart : current.length;
    const end = Number.isInteger(area.selectionEnd) ? area.selectionEnd : current.length;
    const before = current.slice(0, start);
    const after = current.slice(end);
    const padLeft = before && !/\s$/.test(before) ? ' ' : '';
    const padRight = after && !/^\s/.test(after) ? ' ' : '';
    const next = `${before}${padLeft}${text}${padRight}${after}`;
    area.value = next;
    const pos = before.length + padLeft.length + text.length;
    if (typeof area.setSelectionRange === 'function') {
      try { area.setSelectionRange(pos, pos); } catch { /* synthetic */ }
    }
    this._update({prompt: next}, {typing: false});
    area.focus?.();
    return true;
  }

  _renderBlockedState(ctx, renderCtx = null) {
    const {editor, box, boxIndex, patch, patchStatus, isStale, readOnly} = ctx;
    const kindSpec = this.getKindSpec(patch.kind) ?? this.getKindSpec('ai_chunk');
    const audioSpec = this.getAudioModeSpec(patch.audio_mode);
    const usesGpu = audioSpec ? audioSpec.usesGpu !== false : (patch.kind !== 'take');
    const evalFlag = (flag, fallback) => (typeof flag === 'function' ? Boolean(flag(patch, ctx)) : flag ?? fallback);
    const showPrompt = evalFlag(kindSpec?.showPrompt, patch.kind !== 'take') && usesGpu;
    const showRenderControls = evalFlag(kindSpec?.showRenderControls, patch.kind !== 'take') && usesGpu;
    if (!showRenderControls) {
      return {blockedReason: 'This patch does not require GPU rendering.', kindBlockedMsg: ''};
    }
    const effectiveCtx = renderCtx ?? {
      inspector: this,
      editor,
      box,
      boxIndex,
      patch,
      patchStatus,
      isStale,
      readOnly,
      updatePatch: (updates, opts) => this._update(updates, opts),
      commit: () => editor.commit(),
      refresh: () => this.render(),
    };
    const kindCheck = typeof kindSpec?.canRender === 'function'
      ? kindSpec.canRender(patch, effectiveCtx)
      : {ok: true};
    const emptyPrompt = showPrompt && !(patch.prompt ?? '').trim();
    const kindBlockedMsg = kindCheck && kindCheck.ok === false ? (kindCheck.reason || 'Patch is not ready to render') : '';
    const blockedReason = readOnly ? 'Read-only timeline'
      : editor.queuing ? 'Render already queueing…'
      : editor.host?.hasVideo?.() === false ? 'Connect video output to render'
      : kindBlockedMsg ? kindBlockedMsg
      : emptyPrompt ? 'Write a prompt (or use AI Assist) before rendering'
      : '';
    return {blockedReason, kindBlockedMsg};
  }

  async renderChunk() {
    const ctx = this._resolve();
    if (!ctx || ctx.readOnly) return null;
    if (ctx.editor.typingTimer != null) ctx.editor.commit(false);
    const freshCtx = this._resolve();
    if (!freshCtx || freshCtx.readOnly) return null;
    const {blockedReason} = this._renderBlockedState(freshCtx);
    if (blockedReason) {
      this.note = {text: blockedReason, problem: true};
      this.render();
      return null;
    }
    return freshCtx.editor.queueBatchTarget({
      count: this.takeCount(),
      boxIndex: freshCtx.boxIndex,
      layerId: null,
      patchId: freshCtx.patch.id,
      rebuild: false,
    });
  }

  async askAi() {
    const ctx = this._resolve();
    if (!ctx || ctx.readOnly || this.aiBusy) return null;
    const {editor, box, patch} = ctx;
    const reqBoxId = box.id;
    const reqPatchId = patch.id;
    const reqKey = `${reqBoxId}:${reqPatchId}`;
    const instruction = String(this.aiInput.value ?? '').trim();
    if (!instruction) {
      setText(this.aiNoteEl, 'Type what you want to change in this chunk first.');
      this.aiNoteEl.classList.add('problem');
      this.aiNoteEl.hidden = false;
      return null;
    }
    const callChunkEdit = typeof editor.host?.chunkEdit === 'function'
      ? (payload) => editor.host.chunkEdit(payload)
      : typeof editor.host?.storyClient?.chunkEdit === 'function'
        ? (payload) => editor.host.storyClient.chunkEdit(payload)
        : null;
    if (!callChunkEdit) {
      setText(this.aiNoteEl, 'AI Assist is unavailable (no Story client connected).');
      this.aiNoteEl.classList.add('problem');
      this.aiNoteEl.hidden = false;
      return null;
    }

    const ticket = ++this._aiTicket;
    this.aiBusy = true;
    this.aiAskBtn.disabled = true;
    setText(this.aiNoteEl, 'Drafting chunk edit…');
    this.aiNoteEl.classList.remove('problem');
    this.aiNoteEl.hidden = false;
    try {
      const timeline = parseJSON(model.serialize(editor.state));
      const priorHistory = Array.isArray(patch.ai_history) ? structuredClone(patch.ai_history) : [];
      const isAudioOnly = patch.kind === 'audio_patch';
      const res = await callChunkEdit({
        timeline,
        sequence: editor.host.sequenceName?.() ?? '',
        box_id: reqBoxId,
        patch_id: reqPatchId,
        patch_kind: patch.kind,
        instruction,
        history: priorHistory,
        in_frame: patch.in_frame,
        out_frame: patch.out_frame,
        exit_mode: isAudioOnly ? 'keep_ending' : (patch.exit_mode ?? 'keep_ending'),
        audio_mode: isAudioOnly ? 'regenerate' : (patch.audio_mode ?? 'keep_original'),
        loosen_ref: isAudioOnly ? true : (patch.ref_mode ?? 'video_ref') === 'no_video_ref',
        current_prompt: patch.prompt ?? '',
        context_frames: editor.host.context?.() ?? 39,
        chunk_media_mode: this.mediaMode,
      });
      if (!res || res.ok === false) {
        throw new Error(res?.error || 'AI Assist failed.');
      }
      const live = this._resolveTarget(reqBoxId, reqPatchId);
      if (!live) return res;
      const stillSameTarget = this._targetKey() === reqKey;
      const liveIsAudioOnly = live.patch.kind === 'audio_patch';
      const nextExit = model.EXIT_MODES.includes(res.exit_mode) ? res.exit_mode : (live.patch.exit_mode ?? 'keep_ending');
      const nextAudio = liveIsAudioOnly
        ? (live.patch.audio_mode ?? 'ai_audio_only')
        : (model.VISUAL_AUDIO_MODES.includes(res.audio_mode)
          ? res.audio_mode : (live.patch.audio_mode ?? 'keep_original'));
      const nextRefMode = res.loosen_ref === true ? 'no_video_ref' : 'video_ref';
      const nextPrompt = typeof res.prompt === 'string' ? res.prompt : (live.patch.prompt ?? '');
      const snapped = liveIsAudioOnly ? null : computeSnappedWindow(live.editor, live.boxIndex, live.patch, nextExit);
      const baseHistory = Array.isArray(live.patch.ai_history) ? structuredClone(live.patch.ai_history) : priorHistory;
      const nextHistory = [
        ...baseHistory,
        {role: 'user', content: instruction},
        {
          role: 'assistant',
          content: res.note || nextPrompt,
          prompt: nextPrompt,
          ...(liveIsAudioOnly ? {audio_mode: nextAudio} : {
            exit_mode: nextExit,
            audio_mode: nextAudio,
            loosen_ref: Boolean(res.loosen_ref),
          }),
        },
      ];
      if (res.media_route) {
        this._patchMediaRoutes.set(reqKey, res.media_route);
        if (stillSameTarget) this.lastMediaRoute = res.media_route;
      }
      if (stillSameTarget) {
        this.aiInput.value = '';
        this.promptEl.value = nextPrompt;
      }
      // Populate prompt + toggles on the originating patch ONLY; NEVER auto-queue GPU renders.
      const patchUpdates = liveIsAudioOnly
        ? {prompt: nextPrompt, ai_history: nextHistory}
        : {
            prompt: nextPrompt,
            exit_mode: nextExit,
            audio_mode: nextAudio,
            ref_mode: nextRefMode,
            ai_history: nextHistory,
            ...(snapped ? {snapped_start: snapped.snapped_start, snapped_end: snapped.snapped_end} : {}),
          };
      this._updateSpecific(reqBoxId, reqPatchId, patchUpdates);
      if (this._targetKey() === reqKey) {
        const defaultDraftMsg = liveIsAudioOnly
          ? 'Draft updated — review and click Render Audio Patch when ready.'
          : 'Draft updated — review and click Render Chunk when ready.';
        setText(this.aiNoteEl, res.note || defaultDraftMsg);
        this.aiNoteEl.classList.remove('problem');
        this.aiNoteEl.hidden = false;
      }
      return res;
    } catch (error) {
      if (this._targetKey() === reqKey) {
        setText(this.aiNoteEl, error?.message ?? String(error));
        this.aiNoteEl.classList.add('problem');
        this.aiNoteEl.hidden = false;
      }
      return null;
    } finally {
      if (ticket === this._aiTicket) this.aiBusy = false;
      this.render();
    }
  }

  _stillGeneratorStatus(editor, boxId, patchId) {
    const noGenMsg = 'Connect a pixel still image generator (e.g. MiniMax H3 Image Still or still_image workflow) to use Fix Still Frame.';
    const host = editor?.host;
    if (!host) return {available: false, reason: noGenMsg, label: ''};
    const hasGenerate = typeof host.generateStill === 'function' || typeof host.stillClient?.generate === 'function';
    if (typeof host.stillControls !== 'function') {
      return hasGenerate
        ? {available: true, reason: '', label: 'Image generator'}
        : {available: false, reason: noGenMsg, label: ''};
    }
    const probeKey = `${boxId}:${patchId}`;
    if (this._stillProbeKey !== probeKey) {
      this._stillProbeKey = probeKey;
      this._stillGeneratorState = null;
      const ticket = ++this._stillProbeTicket;
      Promise.resolve(host.stillControls()).then((controls) => {
        if (ticket !== this._stillProbeTicket) return;
        const isPixels = Boolean(controls && controls.adapter === 'pixels');
        this._stillGeneratorState = isPixels && hasGenerate
          ? {available: true, reason: '', label: controls.label || 'Image generator'}
          : {
              available: false,
              reason: controls && controls.adapter !== 'pixels'
                ? 'Fix Still Frame requires a pixel image generator (such as MiniMax H3 Image Still or a connected still_image workflow).'
                : noGenMsg,
              label: '',
            };
        if (this.target) this.render();
      }).catch((error) => {
        if (ticket !== this._stillProbeTicket) return;
        this._stillGeneratorState = {
          available: false,
          reason: error?.message || noGenMsg,
          label: '',
        };
        if (this.target) this.render();
      });
    }
    if (this._stillGeneratorState) return this._stillGeneratorState;
    if (!hasGenerate) return {available: false, reason: noGenMsg, label: ''};
    return {available: false, reason: 'Checking connected still image generator…', label: ''};
  }

  _pendingPatchStillReceipt(editor, boxId, patchId) {
    const list = editor?.state?.still_requests;
    if (!Array.isArray(list) || !list.length) return null;
    for (let i = list.length - 1; i >= 0; i -= 1) {
      const item = list[i];
      if (item?.box === boxId && item?.target?.kind === 'patch_frame' && item?.target?.patch === patchId) {
        return item;
      }
    }
    return null;
  }

  _patchStillReceiptById(editor, boxId, patchId, promptId) {
    if (!promptId) return this._pendingPatchStillReceipt(editor, boxId, patchId);
    const list = editor?.state?.still_requests;
    if (!Array.isArray(list) || !list.length) return null;
    for (let i = list.length - 1; i >= 0; i -= 1) {
      const item = list[i];
      if (item?.prompt_id === promptId && item?.box === boxId
          && item?.target?.kind === 'patch_frame' && item?.target?.patch === patchId) {
        return item;
      }
    }
    return null;
  }

  _dismissPatchReceipt(editor, boxId, patchId) {
    const reqKey = `${boxId}:${patchId}`;
    const latest = this._pendingPatchStillReceipt(editor, boxId, patchId);
    if (latest?.prompt_id && ['complete', 'failed', 'cancelled'].includes(latest.state)) {
      this._kfDismissedReceipts.set(reqKey, latest.prompt_id);
    }
  }

  async _extractFrame(editor, boxId, frame) {
    const payload = {
      name: editor.host?.sequenceName?.() ?? '',
      timeline: model.serialize(editor.state),
      box: boxId,
      frame,
    };
    let res;
    if (typeof editor.host?.extractPatchFrame === 'function') {
      res = await editor.host.extractPatchFrame(payload);
    } else if (typeof globalThis.fetch === 'function') {
      const resp = await globalThis.fetch('/h3c/patches/extract-frame', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(payload),
      });
      res = await resp.json();
    } else {
      throw new Error('Frame extraction endpoint is unavailable.');
    }
    if (!res?.ok || !res.file?.filename) {
      throw new Error(res?.error || `Could not extract frame f${frame}.`);
    }
    return res;
  }

  setGuideFrameFromPlayhead() {
    const ctx = this._resolve();
    if (!ctx || ctx.readOnly) return null;
    const local = clipLocalPlayhead(this, ctx.editor, ctx.boxIndex);
    const reqKey = `${ctx.box.id}:${ctx.patch.id}`;
    if (local == null) {
      this._kfNotes.set(reqKey, {text: 'Move the playhead inside this clip first.', problem: true});
      this.render();
      return null;
    }
    const clamped = Math.max(ctx.patch.in_frame, Math.min(ctx.patch.out_frame - 1, local));
    this._kfNotes.delete(reqKey);
    this._dismissPatchReceipt(ctx.editor, ctx.box.id, ctx.patch.id);
    return this._update({guide_frame: clamped});
  }

  async downloadGuideFrame() {
    const ctx = this._resolve();
    if (!ctx || this._kfBusy) return null;
    const reqBoxId = ctx.box.id;
    const reqPatchId = ctx.patch.id;
    const reqKey = `${reqBoxId}:${reqPatchId}`;
    const k = guideFrameOf(ctx.patch);
    const clipNum = ctx.boxIndex + 1;
    const ticket = ++this._kfTicket;
    this._kfBusy = true;
    this._kfNotes.set(reqKey, {text: `Extracting frame f${k}…`, problem: false});
    this.render();
    try {
      const extracted = await this._extractFrame(ctx.editor, reqBoxId, k);
      const url = ctx.editor.host?.viewUrl?.(extracted.file) ?? defaultViewUrl(extracted.file);
      const anchor = el('a');
      anchor.href = url;
      anchor.download = `clip_${clipNum}_f${k}.png`;
      anchor.rel = 'noopener';
      anchor.style.display = 'none';
      document.body?.append?.(anchor);
      anchor.click();
      anchor.remove?.();
      this._kfNotes.set(reqKey, {text: `Downloaded frame f${k}.`, problem: false});
      return extracted.file;
    } catch (error) {
      this._kfNotes.set(reqKey, {text: error?.message ?? String(error), problem: true});
      return null;
    } finally {
      if (ticket === this._kfTicket) this._kfBusy = false;
      this.render();
    }
  }

  async fixStillFrame() {
    const ctx = this._resolve();
    if (!ctx || ctx.readOnly || this._kfBusy) return null;
    const reqBoxId = ctx.box.id;
    const reqPatchId = ctx.patch.id;
    const reqKey = `${reqBoxId}:${reqPatchId}`;
    const k = guideFrameOf(ctx.patch);
    const hasGenerate = typeof ctx.editor.host?.generateStill === 'function'
      || typeof ctx.editor.host?.stillClient?.generate === 'function';
    if (!hasGenerate) {
      this._kfNotes.set(reqKey, {
        text: 'Connect a pixel still image generator (e.g. MiniMax H3 Image Still or still_image workflow) to use Fix Still Frame.',
        problem: true,
      });
      this.render();
      return null;
    }
    const typedPrompt = String(this._stillFixPrompts.get(reqKey) ?? '').trim();
    const prompt = typedPrompt || String(ctx.patch.prompt ?? '').trim() || String(ctx.box.prompt ?? '').trim();
    const ticket = ++this._kfTicket;
    this._kfBusy = true;
    this._kfDismissedReceipts.delete(reqKey);
    this._kfNotes.set(reqKey, {text: `Extracting frame f${k}…`, problem: false});
    this.render();
    try {
      const extracted = await this._extractFrame(ctx.editor, reqBoxId, k);
      const live = this._resolveTarget(reqBoxId, reqPatchId);
      if (!live) return null;
      const target = {
        kind: 'patch_frame',
        patch: reqPatchId,
        frame: k,
        source_file: structuredClone(extracted.file),
      };
      const request = {
        box: reqBoxId,
        target,
        frame: k,
        prompt,
        seed: live.patch.seed ?? model.newSeed(),
        source: null,
      };
      this._kfNotes.set(reqKey, {text: `Generating fixed guide still for f${k}…`, problem: false});
      if (this.target?.boxId === reqBoxId && this.target?.patchId === reqPatchId) this.render();

      const receipt = typeof live.editor.host?.generateStill === 'function'
        ? await live.editor.host.generateStill(request)
        : await live.editor.host.stillClient.generate(request);

      const after = this._resolveTarget(reqBoxId, reqPatchId);
      const liveReceipt = after && receipt?.prompt_id
        ? this._patchStillReceiptById(after.editor, reqBoxId, reqPatchId, receipt.prompt_id)
        : null;
      const effectiveReceipt = liveReceipt ?? receipt;
      if (effectiveReceipt?.state === 'complete') {
        const file = effectiveReceipt.images?.[0]?.file ?? null;
        if (after && file && JSON.stringify(after.patch.keyframe_image) !== JSON.stringify(file)) {
          this._updateSpecific(reqBoxId, reqPatchId, {keyframe_image: structuredClone(file)});
        }
        this._kfNotes.set(reqKey, {text: `Guide still ready for f${k}.`, problem: false});
      } else if (effectiveReceipt?.state === 'failed' || effectiveReceipt?.state === 'cancelled') {
        this._kfNotes.set(reqKey, {
          text: effectiveReceipt.error || `Still generation ${effectiveReceipt.state}.`,
          problem: true,
        });
      } else {
        this._kfNotes.set(reqKey, {
          fromReceipt: true,
          promptId: effectiveReceipt?.prompt_id ?? null,
          frame: k,
          text: `Still generation ${effectiveReceipt?.state || 'queued'} — will attach automatically when complete.`,
          problem: false,
        });
      }
      return receipt;
    } catch (error) {
      this._kfNotes.set(reqKey, {text: error?.message ?? String(error), problem: true});
      return null;
    } finally {
      if (ticket === this._kfTicket) this._kfBusy = false;
      this.render();
    }
  }

  async uploadRetouchedStill(fileObj) {
    if (!fileObj) return null;
    const ctx = this._resolve();
    if (!ctx || ctx.readOnly || this._kfBusy) return null;
    const reqBoxId = ctx.box.id;
    const reqPatchId = ctx.patch.id;
    const reqKey = `${reqBoxId}:${reqPatchId}`;
    const ticket = ++this._kfTicket;
    this._kfBusy = true;
    this._kfNotes.set(reqKey, {text: 'Uploading retouched still…', problem: false});
    this.render();
    try {
      let imported;
      if (typeof ctx.editor.host?.importGuide === 'function') {
        imported = await ctx.editor.host.importGuide(fileObj);
      } else if (typeof globalThis.fetch === 'function') {
        const form = new FormData();
        form.append('image', fileObj);
        const resp = await globalThis.fetch('/h3c/stills/import', {method: 'POST', body: form});
        const data = await resp.json();
        if (!resp.ok || !data?.ok || !data.file?.filename) {
          throw new Error(data?.error || 'Could not import the retouched still.');
        }
        imported = data.file;
      } else {
        throw new Error('Still import endpoint is unavailable.');
      }
      if (!imported?.filename) throw new Error('Imported still descriptor is missing filename.');
      const live = this._resolveTarget(reqBoxId, reqPatchId);
      if (live) {
        this._dismissPatchReceipt(live.editor, reqBoxId, reqPatchId);
        this._updateSpecific(reqBoxId, reqPatchId, {keyframe_image: structuredClone(imported)});
      }
      this._kfNotes.set(reqKey, {text: 'Uploaded retouched guide still.', problem: false});
      return imported;
    } catch (error) {
      this._kfNotes.set(reqKey, {text: error?.message ?? String(error), problem: true});
      return null;
    } finally {
      if (ticket === this._kfTicket) this._kfBusy = false;
      this.render();
    }
  }

  _buildDom() {
    // 1. Stale base_take banner + one-click CTA
    this.staleBannerEl = el('div', 'h3cp-stale-banner');
    this.staleBannerEl.setAttribute('role', 'alert');
    this.staleBannerEl.hidden = true;
    this.staleTextEl = el('p', null,
      'Base clip take changed since this patch was rendered. This patch is auto-bypassed in playback until re-rendered.');
    this.staleRerenderBtn = button(
      'Re-render patch on new take',
      'Queue a new render of this patch against the clip’s current base take',
      () => this.renderChunk(),
      'h3ct-primary',
    );
    this.staleBannerEl.append(this.staleTextEl, this.staleRerenderBtn);

    // 2. Range & snapped 17f window header
    this.headEl = el('div', 'h3cp-head');
    this.rangeEl = el('span', 'h3cp-range');
    this.snappedEl = el('span', 'h3cp-snapped');
    this.headEl.append(this.rangeEl, this.snappedEl);

    // 3. Optional Mode Switcher (auto-shown when >= 2 editable non-take kinds are registered, e.g. Milestone 2)
    this.modeSwitcherEl = el('div', 'h3cp-mode-switcher');
    this.modeSwitcherEl.setAttribute('role', 'group');
    this.modeSwitcherEl.setAttribute('aria-label', 'Patch mode');
    this.modeSwitcherEl.hidden = true;

    // 4. Kind-specific custom section slot (e.g. Promoted Take summary, M2 keyframe_chunk guide controls)
    this.kindSectionEl = el('div', 'h3cp-section h3cp-kind-section');
    this.kindSectionEl.hidden = true;

    // 5. Direct H3 Prompt + @chunk chip + multi-turn AI Assist
    this.promptWrapEl = el('div', 'h3cp-section');
    this.chipsEl = el('div', 'h3cp-chips');
    this.promptEl = el('textarea', 'h3ct-text h3cp-prompt');
    this.promptEl.rows = 4;
    this.promptEl.setAttribute('aria-label', 'Patch prompt');
    this.promptEl.placeholder = 'Describe the edit for this chunk (use @chunk to refer to the original chunk video)…';
    this.promptEl.addEventListener('input', () => {
      this._update({prompt: this.promptEl.value}, {typing: true});
    });
    this.promptEl.addEventListener('change', () => {
      this._update({prompt: this.promptEl.value}, {typing: false});
    });

    this.aiAssistEl = el('div', 'h3cp-ai-assist');
    const aiHead = el('div', 'h3cp-ai-head');
    aiHead.append(el('span', 'h3cp-ai-title', 'AI Assist'));
    this.mediaModeSelect = el('select', 'h3ct-select');
    this.mediaModeSelect.setAttribute('aria-label', 'Chunk media mode');
    for (const [value, label] of CHUNK_MEDIA_MODES) this.mediaModeSelect.append(option(value, label));
    this.mediaModeSelect.value = this.mediaMode;
    this.mediaModeSelect.addEventListener('change', () => {
      this.mediaMode = this.mediaModeSelect.value;
      this._mediaModeUserSet = true;
      this.lastMediaRoute = null;
      if (this.target) this._patchMediaRoutes.delete(`${this.target.boxId}:${this.target.patchId}`);
      setText(this.mediaRouteEl, formatMediaRouteCaption(this._effectiveMediaRoute(), this.mediaMode));
    });
    aiHead.append(this.mediaModeSelect);
    this.mediaRouteEl = el('p', 'h3cp-media-route', formatMediaRouteCaption(null, this.mediaMode));
    this.aiHistoryEl = el('div', 'h3cp-ai-history');
    this.aiHistoryEl.hidden = true;
    const aiRow = el('div', 'h3cp-row');
    this.aiInput = el('input', 'h3ct-input h3cp-ai-input');
    this.aiInput.type = 'text';
    this.aiInput.setAttribute('aria-label', 'AI Assist instruction');
    this.aiInput.placeholder = 'Describe what to change in this chunk…';
    this.aiInput.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' && !event.shiftKey) {
        event.preventDefault();
        this.askAi();
      }
    });
    this.aiAskBtn = button('Ask AI', 'Draft or refine the chunk prompt and mode suggestions (never auto-queues GPU)', () => this.askAi(), 'h3ct-primary');
    this.aiClearBtn = button('Clear chat', 'Clear AI Assist conversation history for this patch', () => {
      this._update({ai_history: []});
      setText(this.aiNoteEl, '');
      this.aiNoteEl.hidden = true;
    });
    aiRow.append(this.aiInput, this.aiAskBtn, this.aiClearBtn);
    this.aiNoteEl = el('p', 'h3cp-note');
    this.aiNoteEl.setAttribute('role', 'status');
    this.aiNoteEl.hidden = true;
    this.aiAssistEl.append(aiHead, this.mediaRouteEl, this.aiHistoryEl, aiRow, this.aiNoteEl);

    const promptField = el('label', 'h3cp-field');
    this.promptLabelEl = el('span', 'h3cp-label', 'Direct H3 Prompt');
    promptField.append(this.promptLabelEl, this.promptEl);
    this.promptWrapEl.append(this.chipsEl, promptField, this.aiAssistEl);

    // 6. Patch settings: Exit Mode, Audio Mode (+ custom slot), Loosen @chunk ref, Fade In/Out
    this.settingsEl = el('div', 'h3cp-section');

    this.exitSelect = el('select', 'h3ct-select');
    this.exitSelect.setAttribute('aria-label', 'Exit mode');
    this.exitSelect.append(
      option('keep_ending', 'Keep Ending'),
      option('continue_to_end', 'Edit & Continue to End'),
    );
    this.exitSelect.addEventListener('change', () => {
      const ctx = this._resolve();
      if (!ctx) return;
      const nextExit = this.exitSelect.value;
      const snapped = computeSnappedWindow(ctx.editor, ctx.boxIndex, ctx.patch, nextExit);
      this._update({
        exit_mode: nextExit,
        ...(snapped ? {snapped_start: snapped.snapped_start, snapped_end: snapped.snapped_end} : {}),
      });
    });
    this.exitFieldEl = el('label', 'h3cp-field');
    this.exitFieldEl.append(el('span', 'h3cp-label', 'Exit Mode'), this.exitSelect);

    this.audioSelect = el('select', 'h3ct-select');
    this.audioSelect.setAttribute('aria-label', 'Audio mode');
    this.audioSelect.addEventListener('change', () => {
      this._update({audio_mode: this.audioSelect.value});
    });
    this.audioFieldEl = el('label', 'h3cp-field');
    this.audioFieldEl.append(el('span', 'h3cp-label', 'Audio Mode'), this.audioSelect);
    this.audioHintEl = el('p', 'h3cp-note');
    this.audioExtraEl = el('div', 'h3cp-audio-mode-extra');
    this.audioExtraEl.hidden = true;

    this.loosenInput = el('input');
    this.loosenInput.type = 'checkbox';
    this.loosenInput.setAttribute('aria-label', 'Loosen / drop @chunk ref');
    this.loosenInput.addEventListener('change', () => {
      this._update({ref_mode: this.loosenInput.checked ? 'no_video_ref' : 'video_ref'});
    });
    this.loosenFieldEl = el('label', 'h3cp-field-inline');
    this.loosenFieldEl.title = 'Omit the original @chunk video reference so H3 can change dialogue lip-sync or major blocking freely';
    this.loosenFieldEl.append(this.loosenInput, el('span', null, 'Loosen / drop @chunk ref'));

    this.fadeInInput = el('input', 'h3ct-number h3cp-num');
    Object.assign(this.fadeInInput, {type: 'number', min: '0', max: String(model.MAX_PATCH_FADE), step: '1'});
    this.fadeInInput.setAttribute('aria-label', 'Fade In');
    this.fadeInInput.addEventListener('change', () => {
      const val = Math.max(0, Math.min(model.MAX_PATCH_FADE, Math.round(Number(this.fadeInInput.value) || 0)));
      this.fadeInInput.value = String(val);
      this._update({fade_in: val});
    });

    this.fadeOutInput = el('input', 'h3ct-number h3cp-num');
    Object.assign(this.fadeOutInput, {type: 'number', min: '0', max: String(model.MAX_PATCH_FADE), step: '1'});
    this.fadeOutInput.setAttribute('aria-label', 'Fade Out');
    this.fadeOutInput.addEventListener('change', () => {
      const val = Math.max(0, Math.min(model.MAX_PATCH_FADE, Math.round(Number(this.fadeOutInput.value) || 0)));
      this.fadeOutInput.value = String(val);
      this._update({fade_out: val});
    });

    this.fadeRowEl = el('div', 'h3cp-row');
    const fadeInField = el('label', 'h3cp-field-inline');
    fadeInField.append(el('span', 'h3cp-label', 'Fade In'), this.fadeInInput, el('span', 'h3cp-label', 'f'));
    const fadeOutField = el('label', 'h3cp-field-inline');
    fadeOutField.append(el('span', 'h3cp-label', 'Fade Out'), this.fadeOutInput, el('span', 'h3cp-label', 'f'));
    this.fadeRowEl.append(fadeInField, fadeOutField);

    this.settingsEl.append(this.exitFieldEl, this.audioFieldEl, this.audioHintEl, this.audioExtraEl, this.loosenFieldEl, this.fadeRowEl);

    // 7. Render controls: Takes (1..6), Seed, Seed mode, Render Chunk button
    this.renderWrapEl = el('div', 'h3cp-section');
    const renderRow = el('div', 'h3cp-row');

    this.takesSelect = el('select', 'h3ct-select h3ctk-count');
    this.takesSelect.setAttribute('aria-label', 'Patch takes');
    for (let n = 1; n <= MAX_TAKES; n += 1) this.takesSelect.append(option(String(n), String(n)));
    this.takesSelect.value = '1';
    const takesField = el('label', 'h3cp-field-inline');
    takesField.append(el('span', 'h3cp-label', 'Takes'), this.takesSelect);

    this.seedInput = el('input', 'h3ct-number h3cp-seed');
    Object.assign(this.seedInput, {type: 'number', min: '0', step: '1'});
    this.seedInput.setAttribute('aria-label', 'Patch seed');
    this.seedInput.addEventListener('change', () => {
      const raw = String(this.seedInput.value ?? '').trim();
      const val = raw === '' ? null : Math.max(0, Math.round(Number(raw)));
      if (val != null && !Number.isSafeInteger(val)) return;
      this._update({seed: val});
    });
    const seedField = el('label', 'h3cp-field-inline');
    seedField.append(el('span', 'h3cp-label', 'Seed'), this.seedInput);

    this.seedModeSelect = el('select', 'h3ct-select');
    this.seedModeSelect.setAttribute('aria-label', 'Patch seed mode');
    this.seedModeSelect.append(option('fixed', 'Fixed'), option('randomize', 'Randomize'));
    this.seedModeSelect.addEventListener('change', () => {
      this._update({seed_mode: this.seedModeSelect.value});
    });

    this.rollSeedBtn = button('🎲', 'Roll a new random seed for this patch', () => {
      this._update({seed: model.newSeed()});
    });
    this.rollSeedBtn.setAttribute('aria-label', 'Roll patch seed');

    this.renderBtn = button('Render Chunk', 'Queue GPU render for this chunk patch', () => this.renderChunk(), 'h3ct-primary h3cp-render-btn');
    this.renderHintEl = el('p', 'h3cp-note h3cp-render-hint');
    this.renderHintEl.hidden = true;
    renderRow.append(takesField, seedField, this.seedModeSelect, this.rollSeedBtn, this.renderBtn);
    this.renderWrapEl.append(renderRow, this.renderHintEl);

    // 8. Actions: Bypass, Promote to Clip, Delete Patch
    this.actionsEl = el('div', 'h3cp-actions');
    this.bypassBtn = button('👁 Bypass', 'Toggle patch bypass for A/B comparison against the base clip', () => {
      const ctx = this._resolve();
      if (!ctx || ctx.readOnly) return;
      if (typeof ctx.editor.togglePatchBypass === 'function') {
        ctx.editor.togglePatchBypass(ctx.box.id, ctx.patch.id);
      } else {
        ctx.editor.host?.undoStep?.();
        model.togglePatchBypass(ctx.editor.state, ctx.boxIndex, ctx.patch.id);
        ctx.editor.commit();
        ctx.editor.host?.undoStep?.();
      }
      this.render();
    }, 'h3cp-bypass-btn');
    this.bypassBtn.setAttribute('aria-pressed', 'false');

    this.promoteBtn = button('Promote to Clip', 'Promote this rendered/take patch into a standalone clip on the timeline', () => {
      const ctx = this._resolve();
      if (!ctx || ctx.readOnly) return;
      try {
        if (typeof ctx.editor.promotePatch === 'function') {
          ctx.editor.promotePatch(ctx.box.id, ctx.patch.id);
        } else {
          const baseCreated = ctx.editor.activeTakeCreatedFor?.(ctx.boxIndex) ?? null;
          const patchMap = ctx.editor.patchCreatedMapFor?.(ctx.boxIndex) ?? null;
          const patchCreated = patchMap?.[ctx.patch.id] ?? ctx.patchStatus?.created ?? null;
          ctx.editor.host?.undoStep?.();
          const res = model.promotePatchToClip(ctx.editor.state, ctx.boxIndex, ctx.patch.id, baseCreated, patchCreated, patchMap);
          ctx.editor.selected = res.promotedIndex;
          ctx.editor.commit();
          ctx.editor.host?.undoStep?.();
          ctx.editor.inspectClip?.();
        }
      } catch (error) {
        this.note = {text: error?.message ?? String(error), problem: true};
        this.render();
      }
    });

    this.deleteBtn = button('Delete Patch', 'Remove this patch from the clip', () => {
      const ctx = this._resolve();
      if (!ctx || ctx.readOnly) return;
      if (typeof ctx.editor.removePatch === 'function') {
        ctx.editor.removePatch(ctx.box.id, ctx.patch.id);
      } else {
        ctx.editor.host?.undoStep?.();
        model.removePatch(ctx.editor.state, ctx.boxIndex, ctx.patch.id);
        ctx.editor.commit();
        ctx.editor.host?.undoStep?.();
        ctx.editor.inspectClip?.();
      }
    });
    this.actionsEl.append(this.bypassBtn, this.promoteBtn, this.deleteBtn);

    // 9. Inspector feedback note & Embedded Patch TakesPanel
    this.noteEl = el('p', 'h3cp-note');
    this.noteEl.setAttribute('role', 'status');
    this.noteEl.hidden = true;
    this.takesSlotEl = el('div', 'h3cp-takes-slot');

    this.contentEl.append(
      this.staleBannerEl,
      this.headEl,
      this.modeSwitcherEl,
      this.kindSectionEl,
      this.promptWrapEl,
      this.settingsEl,
      this.renderWrapEl,
      this.actionsEl,
      this.noteEl,
      this.takesSlotEl,
    );
  }

  _ensureTakesPanel(editor) {
    if (!editor) return null;
    if (this.takesPanel && this._takesPanelEditor === editor) return this.takesPanel;
    this._takesPanelEditor = editor;
    this.takesPanel = new TakesPanel(editor, {target: 'patch'});
    this.takesSlotEl.replaceChildren(this.takesPanel.root);
    return this.takesPanel;
  }

  render() {
    const ctx = this._resolve();
    if (!ctx) {
      this._kindSectionKey = null;
      this._audioExtraKey = null;
      this.emptyEl.hidden = false;
      this.contentEl.hidden = true;
      return;
    }
    this.emptyEl.hidden = true;
    this.contentEl.hidden = false;

    const {editor, box, boxIndex, patch, patchStatus, isStale, readOnly} = ctx;
    const kindSpec = this.getKindSpec(patch.kind) ?? this.getKindSpec('ai_chunk');
    const audioSpec = this.getAudioModeSpec(patch.audio_mode);
    const usesGpu = audioSpec ? audioSpec.usesGpu !== false : (patch.kind !== 'take');
    const evalFlag = (flag, fallback) => (typeof flag === 'function' ? Boolean(flag(patch, ctx)) : flag ?? fallback);

    const showStale = isStale
      && evalFlag(kindSpec?.showStaleBanner, patch.kind !== 'take')
      && !(audioSpec?.suppressStale ?? !usesGpu);
    const showPrompt = evalFlag(kindSpec?.showPrompt, patch.kind !== 'take') && usesGpu;
    const showExitMode = evalFlag(kindSpec?.showExitMode, patch.kind === 'ai_chunk' || patch.kind === 'keyframe_chunk') && usesGpu;
    const showAiAssist = showPrompt && evalFlag(audioSpec?.showAiAssist ?? kindSpec?.showAiAssist, showExitMode);
    const showLoosenRef = evalFlag(kindSpec?.showLoosenRef, patch.kind === 'ai_chunk' || patch.kind === 'keyframe_chunk') && usesGpu;
    const showFades = evalFlag(kindSpec?.showFades, patch.kind !== 'audio_patch');
    const showRenderControls = evalFlag(kindSpec?.showRenderControls, patch.kind !== 'take') && usesGpu;
    const showPatchTakes = evalFlag(kindSpec?.showPatchTakes, patch.kind !== 'take') && usesGpu;

    const renderCtx = {
      inspector: this,
      editor,
      box,
      boxIndex,
      patch,
      patchStatus,
      isStale,
      readOnly,
      updatePatch: (updates, opts) => this._update(updates, opts),
      commit: () => editor.commit(),
      refresh: () => this.render(),
    };
    const {blockedReason, kindBlockedMsg} = this._renderBlockedState(ctx, renderCtx);

    // 1. Stale banner
    this.staleBannerEl.hidden = !showStale;
    this.staleRerenderBtn.disabled = Boolean(blockedReason);
    this.staleRerenderBtn.title = blockedReason || 'Queue a new render of this patch against the clip’s current base take';

    // 2. Range + snapped 17f window
    const frames = Math.max(0, patch.out_frame - patch.in_frame);
    setText(this.rangeEl, `Clip ${boxIndex + 1} · Range f${patch.in_frame}–f${patch.out_frame} (${model.seconds(frames)} s · ${frames}f)`);
    const snapped = computeSnappedWindow(editor, boxIndex, patch);
    if (snapped && snapped.snapped_start != null && snapped.snapped_end != null) {
      const sFrames = Math.max(0, snapped.snapped_end - snapped.snapped_start);
      setText(this.snappedEl, `Snapped 17f window: f${snapped.snapped_start}–f${snapped.snapped_end} (${sFrames}f)`);
      this.snappedEl.hidden = false;
    } else {
      this.snappedEl.hidden = true;
    }

    // 3. Mode switcher (shown only when >= 2 editable non-take kinds are registered)
    const editableKinds = patch.kind === 'take' ? [] : this.editableKinds();
    this.modeSwitcherEl.hidden = editableKinds.length < 2;
    if (!this.modeSwitcherEl.hidden) {
      const switcherKey = editableKinds.map((spec) => `${spec.kind}:${spec.label || spec.kind}`).join('|');
      if (this._modeSwitcherKey !== switcherKey) {
        this._modeSwitcherKey = switcherKey;
        this._modeSwitcherButtons.clear();
        this.modeSwitcherEl.replaceChildren(...editableKinds.map((spec) => {
          const btn = button(spec.label || spec.kind, `Switch patch mode to ${spec.label || spec.kind}`, () => {
            const live = this._resolve();
            if (!live || live.readOnly || live.patch.kind === spec.kind) return;
            if (spec.kind === 'audio_patch') {
              this._update({kind: 'audio_patch', fade_in: 0, fade_out: 0});
            } else {
              const nextExit = live.patch.exit_mode ?? 'keep_ending';
              const nextSnapped = computeSnappedWindow(
                live.editor,
                live.boxIndex,
                {...live.patch, kind: spec.kind, exit_mode: nextExit},
                nextExit,
              );
              const extra = nextSnapped ? {snapped_start: nextSnapped.snapped_start, snapped_end: nextSnapped.snapped_end} : {};
              if (spec.kind === 'keyframe_chunk') {
                const localPlay = clipLocalPlayhead(this, live.editor, live.boxIndex);
                const nextGuide = Number.isInteger(live.patch.guide_frame)
                  ? live.patch.guide_frame
                  : (localPlay != null ? Math.max(live.patch.in_frame, Math.min(live.patch.out_frame - 1, localPlay)) : live.patch.in_frame);
                this._update({kind: 'keyframe_chunk', guide_frame: nextGuide, ...extra});
              } else {
                this._update({kind: spec.kind, ...extra});
              }
            }
            this.studio?.renderNavigation?.();
          });
          this._modeSwitcherButtons.set(spec.kind, btn);
          return btn;
        }));
      }
      for (const spec of editableKinds) {
        const btn = this._modeSwitcherButtons.get(spec.kind);
        if (!btn) continue;
        btn.setAttribute('aria-pressed', String(patch.kind === spec.kind));
        btn.disabled = readOnly;
      }
    }

    // 4. Kind-specific custom section
    const nextKindKey = `${box.id}:${patch.id}:${patch.kind}`;
    const reuseKindDom = Boolean(kindSpec?.preserveDom)
      && this._kindSectionSpec === kindSpec
      && this._kindSectionKey === nextKindKey;
    if (!reuseKindDom) {
      this.kindSectionEl.replaceChildren();
      this.kindSectionEl._h3cpNodes = null;
      this._kindSectionSpec = kindSpec ?? null;
      this._kindSectionKey = nextKindKey;
    }
    if (typeof kindSpec?.render === 'function') {
      kindSpec.render(this.kindSectionEl, renderCtx);
    }
    this.kindSectionEl.hidden = this.kindSectionEl.childNodes.length === 0;

    // 5. Prompt, @chunk chip, AI Assist
    this.promptWrapEl.hidden = !showPrompt;
    this.aiAssistEl.hidden = !showAiAssist;
    if (showPrompt) {
      const isAudioOnly = patch.kind === 'audio_patch';
      setText(this.promptLabelEl, isAudioOnly ? 'Audio Prompt' : 'Direct H3 Prompt');
      this.promptEl.placeholder = isAudioOnly
        ? 'Describe the audio, ambience, sound effects, or dialogue for this range…'
        : 'Describe the edit for this chunk (use @chunk to refer to the original chunk video)…';
      const loosened = (patch.ref_mode ?? 'video_ref') === 'no_video_ref';
      const chips = [];
      if (showLoosenRef) {
        const chunkChip = button(
          '@chunk',
          loosened
            ? '@chunk is loosened (disabled) — uncheck Loosen / drop @chunk ref to include the original chunk video'
            : 'Insert @chunk (maps automatically to <Video 1> and shifts external @videoN refs)',
          () => this.insertReference('@chunk'),
          `h3cp-chunk-chip${loosened ? ' loosened' : ''}`,
        );
        chunkChip.disabled = readOnly || loosened;
        chips.push(chunkChip);
      }
      const allRefOpts = editor.referenceOptions?.() ?? [];
      const refOpts = isAudioOnly
        ? allRefOpts.filter((ref) => /^audio\d+$/i.test(String(ref?.name ?? '')))
        : allRefOpts;
      for (const ref of refOpts) {
        const chip = button(`@${ref.name}`, `Insert @${ref.name}${ref.title ? ` (${ref.title})` : ''}`, () => {
          this.insertReference(`@${ref.name}`);
        });
        chip.disabled = readOnly;
        chips.push(chip);
      }
      this.chipsEl.replaceChildren(...chips);

      if (document.activeElement !== this.promptEl) {
        this.promptEl.value = patch.prompt ?? '';
      }
      this.promptEl.disabled = readOnly;

      this.aiAssistEl.hidden = !showAiAssist;
      if (showAiAssist) {
        this.mediaModeSelect.value = this.mediaMode;
        this.mediaModeSelect.disabled = readOnly || this.aiBusy;
        setText(this.mediaRouteEl, formatMediaRouteCaption(this._effectiveMediaRoute(), this.mediaMode));

        const history = Array.isArray(patch.ai_history) ? patch.ai_history : [];
        this.aiHistoryEl.hidden = !history.length;
        if (history.length) {
          this.aiHistoryEl.replaceChildren(...history.map((turn) => {
            const role = turn.role === 'user' ? 'user' : 'assistant';
            const prefix = role === 'user' ? 'You: ' : 'AI: ';
            return el('div', `h3cp-ai-turn ${role}`, `${prefix}${turn.content ?? turn.prompt ?? ''}`);
          }));
        } else if (this.aiHistoryEl.firstChild) {
          this.aiHistoryEl.replaceChildren();
        }
        this.aiInput.disabled = readOnly || this.aiBusy;
        this.aiAskBtn.disabled = readOnly || this.aiBusy;
        this.aiClearBtn.disabled = readOnly || this.aiBusy || !history.length;
      }
    }

    // 6. Settings: Exit Mode, Audio Mode, Loosen ref, Fade In / Out
    this.exitFieldEl.hidden = !showExitMode;
    this.exitSelect.value = patch.exit_mode ?? 'keep_ending';
    this.exitSelect.disabled = readOnly;

    const availableAudioModes = this.audioModesForKind(patch.kind);
    const currentAudioIds = Array.from(this.audioSelect.options, (opt) => opt.value);
    const nextAudioIds = availableAudioModes.map((spec) => spec.id);
    if (currentAudioIds.length !== nextAudioIds.length || currentAudioIds.some((id, i) => id !== nextAudioIds[i])) {
      this.audioSelect.replaceChildren(...availableAudioModes.map((spec) => option(spec.id, spec.label || spec.id)));
    }
    this.audioFieldEl.hidden = availableAudioModes.length === 0;
    if (availableAudioModes.length > 0) {
      this.audioSelect.value = patch.audio_mode ?? availableAudioModes[0].id;
      this.audioSelect.disabled = readOnly;
    }
    const hintText = audioSpec?.hint || audioSpec?.description || '';
    setText(this.audioHintEl, hintText);
    this.audioHintEl.hidden = !hintText;

    const nextAudioKey = `${box.id}:${patch.id}:${patch.audio_mode ?? ''}`;
    const reuseAudioDom = Boolean(audioSpec?.preserveDom)
      && this._audioExtraSpec === audioSpec
      && this._audioExtraKey === nextAudioKey;
    if (!reuseAudioDom) {
      this.audioExtraEl.replaceChildren();
      this.audioExtraEl._h3cpNodes = null;
      this._audioExtraSpec = audioSpec ?? null;
      this._audioExtraKey = nextAudioKey;
    }
    if (typeof audioSpec?.renderControls === 'function') {
      audioSpec.renderControls(this.audioExtraEl, renderCtx);
    }
    this.audioExtraEl.hidden = this.audioExtraEl.childNodes.length === 0;

    this.loosenFieldEl.hidden = !showLoosenRef;
    this.loosenInput.checked = (patch.ref_mode ?? 'video_ref') === 'no_video_ref';
    this.loosenInput.disabled = readOnly;

    this.fadeRowEl.hidden = !showFades;
    if (document.activeElement !== this.fadeInInput) this.fadeInInput.value = String(patch.fade_in ?? 0);
    if (document.activeElement !== this.fadeOutInput) this.fadeOutInput.value = String(patch.fade_out ?? 0);
    this.fadeInInput.disabled = readOnly;
    this.fadeOutInput.disabled = readOnly;
    this.settingsEl.hidden = this.exitFieldEl.hidden && this.audioFieldEl.hidden && this.audioHintEl.hidden
      && this.audioExtraEl.hidden && this.loosenFieldEl.hidden && this.fadeRowEl.hidden;

    // 7. Render controls
    this.renderWrapEl.hidden = !showRenderControls;
    this.renderBtn.hidden = !showRenderControls;
    if (showRenderControls) {
      if (document.activeElement !== this.seedInput) {
        this.seedInput.value = patch.seed != null ? String(patch.seed) : '';
      }
      this.seedInput.disabled = readOnly;
      this.seedModeSelect.value = patch.seed_mode ?? 'fixed';
      this.seedModeSelect.disabled = readOnly;
      this.rollSeedBtn.disabled = readOnly;
      this.takesSelect.disabled = readOnly;

      const customLabel = typeof audioSpec?.renderButtonLabel === 'function'
        ? audioSpec.renderButtonLabel(patch, renderCtx)
        : audioSpec?.renderButtonLabel;
      setText(this.renderBtn, customLabel || 'Render Chunk');

      this.renderBtn.disabled = Boolean(blockedReason);
      this.renderBtn.title = blockedReason || 'Queue GPU render for this chunk patch';
      setText(this.renderHintEl, kindBlockedMsg);
      this.renderHintEl.hidden = !kindBlockedMsg;
    } else {
      this.renderHintEl.hidden = true;
    }

    // 8. Action buttons
    this.bypassBtn.setAttribute('aria-pressed', String(!!patch.bypass));
    setText(this.bypassBtn, patch.bypass ? '👁 Bypassed' : '👁 Bypass');
    this.bypassBtn.disabled = readOnly;
    const canPromote = Boolean(patch.source_take || patchStatus?.created || editor.patchCreatedMapFor?.(boxIndex)?.[patch.id]);
    this.promoteBtn.disabled = readOnly || !canPromote;
    this.promoteBtn.title = canPromote
      ? 'Promote this patch into a standalone clip on the timeline'
      : 'Render the patch first before promoting it to a standalone clip';
    this.deleteBtn.disabled = readOnly;

    // 9. Inspector status note
    setText(this.noteEl, this.note?.text ?? '');
    this.noteEl.classList.toggle('problem', Boolean(this.note?.problem));
    this.noteEl.hidden = !this.note?.text;

    // 10. Embedded Patch TakesPanel
    this.takesSlotEl.hidden = !showPatchTakes;
    if (showPatchTakes) {
      const panel = this._ensureTakesPanel(editor);
      panel?.renderPatch(box.id, patch.id);
    }
  }
}

// --- Milestone 2.1: Audio-Only Patch Modes (`mute`, `duck`, `ai_audio_only`) ---

PatchInspector.registerAudioMode('mute', {
  label: 'Mute (CPU)',
  kinds: ['audio_patch'],
  usesGpu: false,
  suppressStale: true,
  showAiAssist: false,
  hint: 'Silenced · 20ms cosine ramp · instant',
});

PatchInspector.registerAudioMode('duck', {
  label: 'Duck (CPU)',
  kinds: ['audio_patch'],
  usesGpu: false,
  suppressStale: true,
  showAiAssist: false,
  preserveDom: true,
  hint: 'Gain envelope · 20ms cosine ramp · instant',
  renderControls(container, renderCtx) {
    const {patch, readOnly} = renderCtx;
    const parseGain = (raw) => {
      if (raw == null || typeof raw === 'boolean' || String(raw).trim() === '') return -12;
      const parsed = Number(raw);
      return Number.isFinite(parsed) ? Math.max(-60, Math.min(12, parsed)) : -12;
    };
    const currentGain = parseGain(patch.gain_db);

    let nodes = container._h3cpNodes;
    if (!nodes) {
      const row = el('div', 'h3cp-duck-row');
      const slider = el('input', 'h3cp-duck-slider');
      Object.assign(slider, {type: 'range', min: '-60', max: '12', step: '0.5', value: String(currentGain)});
      slider.setAttribute('aria-label', 'Duck gain slider');

      const num = el('input', 'h3ct-number h3cp-num');
      Object.assign(num, {type: 'number', min: '-60', max: '12', step: '0.5', value: String(currentGain)});
      num.setAttribute('aria-label', 'Duck gain (dB)');

      const readout = el('span', 'h3cp-duck-readout', model.formatGainDb(currentGain));

      nodes = {ctx: renderCtx, slider, num, readout};
      slider.addEventListener('input', () => {
        const val = parseGain(slider.value);
        if (document.activeElement !== num) num.value = String(val);
        setText(readout, model.formatGainDb(val));
        nodes.ctx.updatePatch({gain_db: val}, {typing: true});
      });
      slider.addEventListener('change', () => {
        const val = parseGain(slider.value);
        slider.value = String(val);
        num.value = String(val);
        setText(readout, model.formatGainDb(val));
        nodes.ctx.updatePatch({gain_db: val}, {typing: false});
      });
      num.addEventListener('change', () => {
        const val = parseGain(num.value);
        slider.value = String(val);
        num.value = String(val);
        setText(readout, model.formatGainDb(val));
        nodes.ctx.updatePatch({gain_db: val}, {typing: false});
      });

      row.append(el('span', 'h3cp-label', 'Gain'), slider, num, readout);
      container.replaceChildren(row);
      container._h3cpNodes = nodes;
    }

    nodes.ctx = renderCtx;
    nodes.slider.disabled = readOnly;
    nodes.num.disabled = readOnly;
    if (document.activeElement !== nodes.slider) nodes.slider.value = String(currentGain);
    if (document.activeElement !== nodes.num) nodes.num.value = String(currentGain);
    const displayGain = document.activeElement === nodes.slider ? parseGain(nodes.slider.value) : currentGain;
    setText(nodes.readout, model.formatGainDb(displayGain));
  },
});

PatchInspector.registerAudioMode('ai_audio_only', {
  label: 'AI Audio Only (GPU)',
  kinds: ['audio_patch'],
  usesGpu: true,
  suppressStale: false,
  showAiAssist: true,
  preserveDom: true,
  renderButtonLabel: 'Render Audio Patch',
  hint: 'Regenerates audio only on 40 Hz ticks (video stream-copied bit-identically).',
  renderControls(container, {editor, boxIndex, patch}) {
    const context = model.isFresh(editor.state, boxIndex) ? 0 : (editor.host?.context?.() ?? 39);
    const rendered = model.renderedFrames(editor.state, boxIndex);
    const totalTicks = rendered > 0
      ? Math.round((context + rendered + model.droppedFrames(editor.state, boxIndex)) * model.AUDIO_TICKS_PER_SECOND / model.FPS)
      : null;
    const {inTick, outTick} = model.audioTickRange(context, patch.in_frame, patch.out_frame, totalTicks);
    const spanTicks = Math.max(1, outTick - inTick);
    const text = `40 Hz audio ticks: t${inTick}–t${outTick} (${spanTicks} ticks)`;
    let nodes = container._h3cpNodes;
    if (!nodes) {
      const readout = el('p', 'h3cp-ticks-readout', text);
      nodes = {readout};
      container.replaceChildren(readout);
      container._h3cpNodes = nodes;
    } else {
      setText(nodes.readout, text);
    }
  },
});

PatchInspector.registerKindSection('audio_patch', {
  label: 'Audio Only',
  showPrompt: true,
  showExitMode: false,
  showLoosenRef: false,
  showFades: false,
  showRenderControls: true,
  showPatchTakes: true,
  showStaleBanner: true,
});

// --- Milestone 2.2: Keyframe-First Surgical Still Fix (`keyframe_chunk`) ---

PatchInspector.registerKindSection('keyframe_chunk', {
  label: 'Keyframe Fix',
  showPrompt: true,
  showExitMode: true,
  showLoosenRef: true,
  showFades: true,
  showRenderControls: true,
  showPatchTakes: true,
  showStaleBanner: true,
  preserveDom: true,
  canRender(patch) {
    return patch?.keyframe_image
      ? {ok: true}
      : {ok: false, reason: 'Generate or upload a guide still first'};
  },
  render(container, renderCtx) {
    const {inspector, editor, box, patch, readOnly} = renderCtx;
    const reqKey = `${box.id}:${patch.id}`;
    const k = guideFrameOf(patch);
    const minFrame = patch.in_frame;
    const maxFrame = Math.max(minFrame, patch.out_frame - 1);

    let nodes = container._h3cpNodes;
    if (!nodes) {
      // 1. Guide Frame: f{k} + number input + Use Playhead
      const head = el('div', 'h3cp-kf-head');
      const guideLabel = el('span', 'h3cp-kf-label');
      const guideInput = el('input', 'h3ct-number h3cp-num');
      Object.assign(guideInput, {type: 'number', step: '1'});
      guideInput.setAttribute('aria-label', 'Guide frame');
      const usePlayheadBtn = button('Use Playhead', '', () => nodes.ctx.inspector.setGuideFrameFromPlayhead());
      head.append(guideLabel, guideInput, usePlayheadBtn);

      // 2. Thumbnail preview + Clear + Download Frame k
      const mediaRow = el('div', 'h3cp-kf-thumb-wrap');
      const thumbSlot = el('div', 'h3cp-kf-thumb-wrap');
      const thumbImg = el('img', 'h3cp-kf-thumb');
      const clearBtn = button('Clear', 'Clear the current guide still', () => {
        const cur = nodes.ctx;
        const curKey = `${cur.box.id}:${cur.patch.id}`;
        cur.inspector._kfNotes.delete(curKey);
        cur.inspector._dismissPatchReceipt(cur.editor, cur.box.id, cur.patch.id);
        cur.updatePatch({keyframe_image: null});
      });
      const emptyThumbNote = el('span', 'h3cp-note', 'No guide still yet.');
      const downloadBtn = button('', '', () => nodes.ctx.inspector.downloadGuideFrame());
      mediaRow.append(thumbSlot, downloadBtn);

      // 3. Still Fix Prompt + Fix Still Frame + Upload Retouched Still
      const promptField = el('label', 'h3cp-field');
      const stillPromptEl = el('textarea', 'h3ct-text h3cp-kf-prompt');
      stillPromptEl.rows = 2;
      stillPromptEl.setAttribute('aria-label', 'Still fix prompt');
      stillPromptEl.placeholder = 'Describe the still-frame fix for <Picture 1> (defaults to patch prompt if blank)…';
      promptField.append(el('span', 'h3cp-label', 'Still Fix Prompt'), stillPromptEl);

      const controlsRow = el('div', 'h3cp-row');
      const fixBtn = button('Fix Still Frame', '', () => nodes.ctx.inspector.fixStillFrame(), 'h3ct-primary');

      const fileInput = el('input', 'h3cp-kf-file');
      fileInput.type = 'file';
      fileInput.accept = 'image/*';
      fileInput.hidden = true;
      fileInput.setAttribute('aria-label', 'Upload retouched still');

      const uploadBtn = button(
        'Upload Retouched Still',
        'Upload a manually retouched PNG to use as the guide still for this keyframe patch',
        () => fileInput.click(),
      );
      controlsRow.append(fixBtn, uploadBtn, fileInput);

      const genHintEl = el('p', 'h3cp-note h3cp-kf-gen-hint');
      genHintEl.hidden = true;
      const statusNoteEl = el('p', 'h3cp-note');
      statusNoteEl.setAttribute('role', 'status');
      statusNoteEl.hidden = true;

      nodes = {
        ctx: renderCtx,
        guideLabel,
        guideInput,
        usePlayheadBtn,
        thumbSlot,
        thumbImg,
        clearBtn,
        emptyThumbNote,
        hasImage: null,
        downloadBtn,
        stillPromptEl,
        fixBtn,
        fileInput,
        uploadBtn,
        genHintEl,
        statusNoteEl,
      };

      guideInput.addEventListener('change', () => {
        const cur = nodes.ctx;
        const lo = cur.patch.in_frame;
        const hi = Math.max(lo, cur.patch.out_frame - 1);
        const raw = String(guideInput.value ?? '').trim();
        const parsed = raw === '' ? lo : Math.round(Number(raw));
        const clamped = Number.isFinite(parsed) ? Math.max(lo, Math.min(hi, parsed)) : lo;
        guideInput.value = String(clamped);
        const curKey = `${cur.box.id}:${cur.patch.id}`;
        cur.inspector._kfNotes.delete(curKey);
        cur.inspector._dismissPatchReceipt(cur.editor, cur.box.id, cur.patch.id);
        cur.updatePatch({guide_frame: clamped});
      });

      stillPromptEl.addEventListener('input', () => {
        const cur = nodes.ctx;
        cur.inspector._stillFixPrompts.set(`${cur.box.id}:${cur.patch.id}`, stillPromptEl.value);
      });

      fileInput.addEventListener('change', () => {
        const chosen = fileInput.files?.[0];
        if (chosen) nodes.ctx.inspector.uploadRetouchedStill(chosen);
        fileInput.value = '';
      });

      container.replaceChildren(head, mediaRow, promptField, controlsRow, genHintEl, statusNoteEl);
      container._h3cpNodes = nodes;
    }

    nodes.ctx = renderCtx;

    // 1. Update Guide Frame controls
    setText(nodes.guideLabel, `Guide Frame: f${k}`);
    nodes.guideInput.min = String(minFrame);
    nodes.guideInput.max = String(maxFrame);
    if (document.activeElement !== nodes.guideInput) nodes.guideInput.value = String(k);
    nodes.guideInput.disabled = readOnly;
    nodes.usePlayheadBtn.title = `Set guide frame to the current playhead frame (clamped to f${minFrame}–f${maxFrame})`;
    nodes.usePlayheadBtn.disabled = readOnly;

    // 2. Update thumbnail preview + Clear + Download Frame k
    const hasImage = Boolean(patch.keyframe_image?.filename);
    if (nodes.hasImage !== hasImage) {
      nodes.hasImage = hasImage;
      if (hasImage) nodes.thumbSlot.replaceChildren(nodes.thumbImg, nodes.clearBtn);
      else nodes.thumbSlot.replaceChildren(nodes.emptyThumbNote);
    }
    if (hasImage) {
      const nextSrc = editor.host?.viewUrl?.(patch.keyframe_image) ?? defaultViewUrl(patch.keyframe_image);
      if (nodes.thumbImg.getAttribute('src') !== nextSrc) {
        nodes.thumbImg.src = nextSrc;
        if (nodes.thumbImg.getAttribute('src') !== nextSrc) nodes.thumbImg.setAttribute('src', nextSrc);
      }
      nodes.thumbImg.alt = `Guide frame f${k}`;
      nodes.clearBtn.disabled = readOnly || inspector._kfBusy;
    }
    setText(nodes.downloadBtn, `Download Frame ${k}`);
    nodes.downloadBtn.title = `Extract frame f${k} from the active clip take and download as PNG`;
    nodes.downloadBtn.disabled = inspector._kfBusy;

    // 3. Update Still Fix Prompt + Fix Still Frame + Upload controls
    if (document.activeElement !== nodes.stillPromptEl) {
      nodes.stillPromptEl.value = inspector._stillFixPrompts.get(reqKey) ?? '';
    }
    nodes.stillPromptEl.disabled = readOnly || inspector._kfBusy;

    const genStatus = inspector._stillGeneratorStatus(editor, box.id, patch.id);
    nodes.fixBtn.title = genStatus.available
      ? `Extract frame f${k} and generate a fixed guide still via ${genStatus.label || 'still generator'}`
      : genStatus.reason;
    nodes.fixBtn.disabled = readOnly || inspector._kfBusy || !genStatus.available;
    nodes.fileInput.disabled = readOnly || inspector._kfBusy;
    nodes.uploadBtn.disabled = readOnly || inspector._kfBusy;

    const showGenHint = Boolean(!genStatus.available && genStatus.reason);
    setText(nodes.genHintEl, showGenHint ? genStatus.reason : '');
    nodes.genHintEl.hidden = !showGenHint;

    // 4. Live status note (supersedes queued _kfNotes when async receipt transitions to complete/failed/cancelled)
    let statusText = '';
    let statusProblem = false;
    const kfNote = inspector._kfNotes.get(reqKey);
    if (kfNote?.fromReceipt) {
      const tracked = inspector._patchStillReceiptById(editor, box.id, patch.id, kfNote.promptId);
      if (tracked?.state === 'complete') {
        const readyFrame = tracked.target?.frame ?? kfNote.frame ?? k;
        const readyNote = {text: `Guide still ready for f${readyFrame}.`, problem: false};
        inspector._kfNotes.set(reqKey, readyNote);
        statusText = readyNote.text;
        statusProblem = false;
      } else if (tracked?.state === 'failed' || tracked?.state === 'cancelled') {
        const errNote = {text: tracked.error || `Still generation ${tracked.state}.`, problem: true};
        inspector._kfNotes.set(reqKey, errNote);
        statusText = errNote.text;
        statusProblem = true;
      } else if (tracked) {
        if (tracked.error) {
          statusText = tracked.error;
          statusProblem = true;
        } else {
          statusText = `Still generation ${tracked.state} — will attach automatically when complete.`;
          statusProblem = false;
        }
      } else if (kfNote.text) {
        statusText = kfNote.text;
        statusProblem = Boolean(kfNote.problem);
      }
    } else if (kfNote?.text) {
      statusText = kfNote.text;
      statusProblem = Boolean(kfNote.problem);
    } else {
      const pendingReceipt = inspector._pendingPatchStillReceipt(editor, box.id, patch.id);
      const dismissedId = inspector._kfDismissedReceipts.get(reqKey);
      if (pendingReceipt && pendingReceipt.state !== 'complete'
          && (!pendingReceipt.prompt_id || pendingReceipt.prompt_id !== dismissedId)) {
        const isErr = pendingReceipt.state === 'failed' || pendingReceipt.state === 'cancelled' || Boolean(pendingReceipt.error);
        statusText = isErr
          ? (pendingReceipt.error || `Still generation ${pendingReceipt.state}.`)
          : `Still generation ${pendingReceipt.state} — will attach automatically when complete.`;
        statusProblem = isErr;
      }
    }
    setText(nodes.statusNoteEl, statusText);
    nodes.statusNoteEl.classList.toggle('problem', statusProblem);
    nodes.statusNoteEl.hidden = !statusText;
  },
});
