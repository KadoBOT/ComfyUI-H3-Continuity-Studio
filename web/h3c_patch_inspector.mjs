// Contextual Patch Inspector mounted in Studio's right Inspector drawer when inspecting a clip patch
// (`Studio.inspect({ kind: 'patch', boxId, patchId })`).
// Exposes clean extension registries (`registerAudioMode`, `registerKindSection`) so Milestone 2 cleanly plugs in
// audio-only modes (`mute`, `duck`, `ai_audio_only`) and `keyframe_chunk` without rewriting the inspector shell.
import * as model from './h3c_timeline_model.mjs?v=a00385fdb2ee';
import {MAX_TAKES, TakesPanel} from './h3c_takes.mjs?v=431f01d0bb36';
import {parseJSON} from './h3c_project.mjs?v=0882b8a6265a';
import {setText} from './h3c_dom.mjs?v=584a9bf55653';

const STYLE_ID = 'h3cp-style';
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
.h3cp-num { width: 62px; }
.h3cp-seed { width: 110px; }
.h3cp-actions { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.h3cp-bypass-btn[aria-pressed="true"] { border-color: #d9a04a; background: #3b2d18; color: #f6e3bf; }
.h3cp-note { margin: 0; font-size: 12px; color: #aab1bd; overflow-wrap: anywhere; }
.h3cp-note.problem { color: #ff8a80; }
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

  show(boxId, patchId) {
    const prevKey = this.target ? `${this.target.boxId}:${this.target.patchId}` : null;
    const nextKey = boxId && patchId ? `${boxId}:${patchId}` : null;
    this.target = nextKey ? {boxId, patchId} : null;
    if (prevKey !== nextKey) {
      this.note = null;
      this.lastMediaRoute = nextKey ? (this._patchMediaRoutes.get(nextKey) ?? null) : null;
    }
    this.render();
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

  async renderChunk() {
    const ctx = this._resolve();
    if (!ctx || ctx.readOnly) return null;
    const {editor, boxIndex, patch} = ctx;
    if (editor.typingTimer != null) editor.commit(false);
    return editor.queueBatchTarget({
      count: this.takeCount(),
      boxIndex,
      layerId: null,
      patchId: patch.id,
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
      const res = await callChunkEdit({
        timeline,
        sequence: editor.host.sequenceName?.() ?? '',
        box_id: reqBoxId,
        patch_id: reqPatchId,
        instruction,
        history: priorHistory,
        in_frame: patch.in_frame,
        out_frame: patch.out_frame,
        exit_mode: patch.exit_mode ?? 'keep_ending',
        audio_mode: patch.audio_mode ?? 'keep_original',
        loosen_ref: (patch.ref_mode ?? 'video_ref') === 'no_video_ref',
        current_prompt: patch.prompt ?? '',
        context_frames: editor.host.context?.() ?? 39,
        chunk_media_mode: this.mediaMode,
      });
      if (!res || res.ok === false) {
        throw new Error(res?.error || 'AI Assist failed.');
      }
      const live = this._resolveTarget(reqBoxId, reqPatchId);
      if (!live) return res;
      const stillSameTarget = this.target?.boxId === reqBoxId && this.target?.patchId === reqPatchId;
      const nextExit = model.EXIT_MODES.includes(res.exit_mode) ? res.exit_mode : (live.patch.exit_mode ?? 'keep_ending');
      const nextAudio = model.VISUAL_AUDIO_MODES.includes(res.audio_mode)
        ? res.audio_mode : (live.patch.audio_mode ?? 'keep_original');
      const nextRefMode = res.loosen_ref === true ? 'no_video_ref' : 'video_ref';
      const nextPrompt = typeof res.prompt === 'string' ? res.prompt : (live.patch.prompt ?? '');
      const snapped = computeSnappedWindow(live.editor, live.boxIndex, live.patch, nextExit);
      const baseHistory = Array.isArray(live.patch.ai_history) ? structuredClone(live.patch.ai_history) : priorHistory;
      const nextHistory = [
        ...baseHistory,
        {role: 'user', content: instruction},
        {
          role: 'assistant',
          content: res.note || nextPrompt,
          prompt: nextPrompt,
          exit_mode: nextExit,
          audio_mode: nextAudio,
          loosen_ref: Boolean(res.loosen_ref),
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
      this._updateSpecific(reqBoxId, reqPatchId, {
        prompt: nextPrompt,
        exit_mode: nextExit,
        audio_mode: nextAudio,
        ref_mode: nextRefMode,
        ai_history: nextHistory,
        ...(snapped ? {snapped_start: snapped.snapped_start, snapped_end: snapped.snapped_end} : {}),
      });
      if (stillSameTarget) {
        setText(this.aiNoteEl, res.note || 'Draft updated — review and click Render Chunk when ready.');
        this.aiNoteEl.classList.remove('problem');
        this.aiNoteEl.hidden = false;
      }
      return res;
    } catch (error) {
      if (this.target?.boxId === reqBoxId && this.target?.patchId === reqPatchId) {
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
    promptField.append(el('span', 'h3cp-label', 'Direct H3 Prompt'), this.promptEl);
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
    renderRow.append(takesField, seedField, this.seedModeSelect, this.rollSeedBtn, this.renderBtn);
    this.renderWrapEl.append(renderRow);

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
    const showRenderControls = evalFlag(kindSpec?.showRenderControls, patch.kind !== 'take') && usesGpu;
    const showPatchTakes = evalFlag(kindSpec?.showPatchTakes, patch.kind !== 'take') && usesGpu;

    // 1. Stale banner
    this.staleBannerEl.hidden = !showStale;
    this.staleRerenderBtn.disabled = readOnly || editor.queuing || editor.host?.hasVideo?.() === false;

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
      this.modeSwitcherEl.replaceChildren(...editableKinds.map((spec) => {
        const btn = button(spec.label || spec.kind, `Switch patch mode to ${spec.label || spec.kind}`, () => {
          if (patch.kind !== spec.kind) this._update({kind: spec.kind});
        });
        btn.setAttribute('aria-pressed', String(patch.kind === spec.kind));
        btn.disabled = readOnly;
        return btn;
      }));
    }

    // 4. Kind-specific custom section
    this.kindSectionEl.replaceChildren();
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
    if (typeof kindSpec?.render === 'function') {
      kindSpec.render(this.kindSectionEl, renderCtx);
    }
    this.kindSectionEl.hidden = this.kindSectionEl.childNodes.length === 0;

    // 5. Prompt, @chunk chip, AI Assist
    this.promptWrapEl.hidden = !showPrompt;
    if (showPrompt) {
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
      const refOpts = editor.referenceOptions?.() ?? [];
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

    this.audioExtraEl.replaceChildren();
    if (typeof audioSpec?.renderControls === 'function') {
      audioSpec.renderControls(this.audioExtraEl, renderCtx);
    }
    this.audioExtraEl.hidden = this.audioExtraEl.childNodes.length === 0;

    this.loosenFieldEl.hidden = !showLoosenRef;
    this.loosenInput.checked = (patch.ref_mode ?? 'video_ref') === 'no_video_ref';
    this.loosenInput.disabled = readOnly;

    if (document.activeElement !== this.fadeInInput) this.fadeInInput.value = String(patch.fade_in ?? 0);
    if (document.activeElement !== this.fadeOutInput) this.fadeOutInput.value = String(patch.fade_out ?? 0);
    this.fadeInInput.disabled = readOnly;
    this.fadeOutInput.disabled = readOnly;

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

      const kindCheck = typeof kindSpec?.canRender === 'function' ? kindSpec.canRender(patch, renderCtx) : {ok: true};
      const emptyPrompt = showPrompt && !(patch.prompt ?? '').trim();
      const blockedReason = readOnly ? 'Read-only timeline'
        : editor.queuing ? 'Render already queueing…'
        : editor.host?.hasVideo?.() === false ? 'Connect video output to render'
        : kindCheck && kindCheck.ok === false ? (kindCheck.reason || 'Patch is not ready to render')
        : emptyPrompt ? 'Write a prompt (or use AI Assist) before rendering'
        : '';
      this.renderBtn.disabled = Boolean(blockedReason);
      this.renderBtn.title = blockedReason || 'Queue GPU render for this chunk patch';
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
