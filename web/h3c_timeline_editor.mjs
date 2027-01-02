import {decorateIcon,icon,setIconLabel} from './h3c_icons.mjs?v=9c4c93a4ede6';
import {ensureThemeStyle} from './h3c_theme.mjs?v=51de5e61ad5a';
import {TrackEditor} from './h3c_track_editor.mjs?v=7e8d28b07138';
import {Pins, SwitchSection} from './h3c_switch_section.mjs?v=3555e2f9c2d9';
import {SceneMapSection} from './h3c_scene_map_panel.mjs?v=6805d153ba12';
import * as tracks from './h3c_tracks.mjs?v=9ff01949afc2';
// The H3 Timeline editor: a track of boxes, the selected box and the shared prompt.
// Plain DOM without ComfyUI imports; the host object connects it to the node.
import { MentionCard, MentionLayer } from './h3c_mentions.mjs?v=954706624a2b';
import { promptSections, promptShots, writePromptSections } from './h3c_prompt_sections.mjs?v=1f35473e5668';
import {PromptFormPanel, hasAdvancedCues} from './h3c_prompt_form.mjs?v=1bdf6a289e0f';
import {PromptPresetsBar} from './h3c_prompt_presets_bar.mjs?v=bc6814e3be85';
import {ColorInspector} from './h3c_color_inspector.mjs?v=38cd3768f2d5';
import {compilePromptSpec, normalizePromptSpec, rawToPromptSpec} from './h3c_prompt_spec.mjs?v=14ec68931b6a';
import * as model from './h3c_timeline_model.mjs?v=8d5e03757ae6';
import * as videoLayers from './h3c_layers.mjs?v=8d5e03757ae6';
import { AudioLanes } from './h3c_audio_lanes.mjs?v=9f67666dd58a';
import { shotFrames, frameTargets, syncTargets, acceptedGuideFrames, endpointGuide, endpointReference, adoptEndpointGuides, resolveLoopTargetInfo } from './h3c_shot_preview.mjs?v=8d5e03757ae6';
import {FrameImages, targetLabel, imageDrop} from './h3c_frame_images.mjs?v=3108a4dd6303';
import {StillBatchControl} from './h3c_still_batch.mjs?v=0f449b65b589';
import { splitBox, splitTiming } from './h3c_shot_split.mjs?v=a959653b1cf2';
import { fillReferenceSwitches } from './h3c_reference_switches.mjs?v=30be713334be';
import { ReferenceReplacements } from './h3c_reference_replacements.mjs?v=6f629798d5c1';
import { fillPicturePicker, mentionedReferences, referenceChip } from './h3c_reference_pictures.mjs?v=93fc0b97992c';
import { CastPage } from './h3c_cast.mjs?v=b427c7147e47';
import { PicturesPanel, highestSlot } from './h3c_pictures.mjs?v=74dd3e8c0b65';
import { CheckPanel, hasCheckIssue } from './h3c_check.mjs?v=86c6e8fb4153';
import { BridgePanel, CutTransitionPanel, bridgeLine } from './h3c_bridges.mjs?v=80a562c00e50';
import { canInspectSeam } from './h3c_seam_inspector.mjs?v=f4c2901b69b7';
import { DialoguePanel } from './h3c_dialogue.mjs?v=01d477e32669';
import { ChainSettings } from './h3c_chain_settings.mjs?v=dc1c9c280aac';
import { exportedVideo, joinRegion, videoClock, videoSeconds } from './h3c_partial_video.mjs?v=518cf47e3c98';
import { MAX_TAKES, TakesPanel, followNote, renderLabel } from './h3c_takes.mjs?v=7faba510e157';
import { drawsSame, replaceChanged, setAccessibleLabel, setText, showImages, syncChildren } from './h3c_dom.mjs?v=59dbfd6fe908';
import { bindLabeledControl, bindSelectableGroup } from './h3c_a11y.mjs?v=07682f0adb7b';
import { focusSurface } from './h3c_focus.mjs?v=6ff91d818c20';
import { attachAccessibleSlider, formatFrameTime, formatTimecode, preserveHandleFocus, syncAccessibleSlider } from './h3c_accessible_handle.mjs?v=623d7a13445c';
import { formatCastChanges } from './h3c_story_client.mjs?v=db42e5830af3';
import { createContinuityBadge, evaluateTimelineContinuity, openClipContinuityPanel } from './h3c_continuity_badges.mjs?v=d8a758463356';
import { VIDEO_ACCEPT, isVideoFile, sortImportFiles, hasVideoDragFiles, importVideoBatch } from './h3c_video_import.mjs?v=b6c337ab4125';
import { hasMediaPoolDrag, parseMediaPoolDrag, insertMediaPoolAsset } from './h3c_media_pool.mjs?v=1ac978ec32fb';
import { openBatchRenderDialog } from './h3c_batch_render.mjs?v=be4dcbf7db55';
import { openContinuityPreflightDialog, runContinuityPreflight } from './h3c_continuity_preflight.mjs?v=364833cbd368';
import { loadRenderStepTiming } from './h3c_render_watch.mjs?v=d0f0d995ed54';
import { ExpandedTimeline } from './h3c_expanded_timeline.mjs?v=fa4a4cf5bf43';
import { applyCutawayRecipe, cutawayBlockedReason, openCutawayAssistantDialog } from './h3c_cutaway_assistant.mjs?v=82394d7a2c76';
import { openRoughCutAdvisorModal } from './h3c_rough_cut_advisor.mjs?v=106e07ec7488';
import { TimelineIndex } from './h3c_timeline_index.mjs?v=69f9f1aab01b';
import { bindPointerDrag, isSnapBypass, resolveSnap, resolveSnapFrame } from './h3c_timeline_interactions.mjs?v=6be30b690d43';
import { normalizeVisualBoxes } from './h3c_stage_annotations.mjs?v=84af68d3bbc0';
import { applyExtendClipToTimeline, canGenerativeExtend } from './h3c_generative_extend.mjs?v=e098faf23532';
import { closeExtendDialog, formatExtendButtonTooltip, formatPendingExtendBadge, openExtendDialog } from './h3c_extend_dialog.mjs?v=e4b35d674039';
import { formatTriggerWordsNotice, hasActiveStillJob, hasStillData, hasStillImageCapability, unwiredReferenceGroups } from './h3c_timeline_sockets.mjs?v=ee9372d4ee7a';
import { describeContinuityLoraBadge, findContinuityWeight } from './h3c_continuity_weights.mjs?v=b02ef5521e06';
import {
  formatLabelWithShortcut,
  formatShortcutHint,
  normalizeShortcutMode,
  resolvePrefsInput,
} from './h3c_shortcuts.mjs?v=2b57540a84a1';
import {
  buildLoraChoiceSet,
  createContinuityWeightCatalog,
  createLoraRouterBanner,
  findMatchingLoraChoice,
  formatMissingLorasMessage,
  hasLoraOverride,
  pickNextLoraName,
  resolveLoraOptions,
  syncLoraSelectOptions,
} from './h3c_lora_controls.mjs?v=3fd20867034e';

const REVISE_MEDIA_MODES = [
  ['auto', 'Auto'],
  ['video_audio', 'Video+Audio'],
  ['video', 'Video'],
  ['keyframes', 'Keyframes'],
];

const REVISE_MEDIA_LABELS = {
  auto: 'Auto',
  video_audio: 'Video+Audio',
  video: 'Video',
  keyframes: 'Keyframes',
  none: 'Text only',
};

function formatReviseMediaRoute(route, selectedMode = 'auto') {
  if (route && typeof route === 'object' && route.mode) {
    const label = REVISE_MEDIA_LABELS[route.mode] ?? route.mode;
    const detail = route.reason || route.clip_name || '';
    return detail ? `Using ${label} (${detail})` : `Using ${label}`;
  }
  const mode = String(selectedMode || 'auto').toLowerCase();
  if (mode === 'keyframes') return 'Using Keyframes';
  if (mode === 'video') return 'Using Video';
  if (mode === 'video_audio') return 'Using Video+Audio';
  return 'Auto (best available vision input)';
}

function clipRenderStamp(entry) {
  const stackFile = entry?.stack?.file ?? null;
  const videoFile = entry?.video?.file ?? (entry?.video?.filename ? entry.video : null);
  const active = stackFile ?? videoFile;
  if (!active || (!active.filename && !active.download_url)) return '';
  return `${stackFile ? 'stack' : 'base'}:${active.download_url ?? active.filename ?? ''}:${active.subfolder ?? ''}:${active.v ?? ''}:${entry?.created ?? ''}:${entry?.take ?? ''}`;
}
import { commitWithUndoToast, markCommittedNumberInput } from './h3c_history.mjs?v=357d9cc23bca';
import {
  BRIDGE_COPY,
  CACHED_REF_COPY,
  CLIP_RETIME_COPY,
  FLATTEN_COPY,
  FLF_REFMODS_COPY,
  H3_MODE_LABELS,
  OPTIONAL_SOCKET_COPY,
  PROMPT_MODE_LABELS,
  RANGE_EDIT_COPY,
  describeBridgeMode,
  describeH3Mode,
  formatUserError,
} from './h3c_copy.mjs?v=57ebc74834cd';
import {
  BulkInspector,
  applyPasteAttributes,
  extractClipAttributes,
  openPasteAttributesDialog,
  selectedBoxIndices,
} from './h3c_bulk_inspector.mjs?v=38152052e228';
import {
  applyClipRetimeEdit,
  commitCustomSpeedInput,
  syncCommittedSpeedInput,
} from './h3c_retime_controls.mjs?v=1e0fc1b8e7a4';

export { MAX_TAKES, H3_MODE_LABELS, describeH3Mode };

function scheduleScrubRaf(cb) {
  if (typeof globalThis.requestAnimationFrame === 'function') {
    return { kind: 'raf', id: globalThis.requestAnimationFrame(cb) };
  }
  const timer = setTimeout(cb, 16);
  timer.unref?.();
  return { kind: 'timeout', id: timer };
}

function cancelScrubRaf(handle) {
  if (!handle) return;
  if (handle.kind === 'raf' && typeof globalThis.cancelAnimationFrame === 'function') {
    globalThis.cancelAnimationFrame(handle.id);
  } else {
    clearTimeout(handle.id);
  }
}

// Pre-allocates `count` (clamped 1..MAX_TAKES) strictly unique seeds for a batch run.
// Run 0 honors `savedSeed` when `seedMode !== 'randomize'` without mutating caller state; runs 1..count-1 always get distinct random seeds.
export function allocateBatchSeeds(count, savedSeed, seedMode = 'fixed', nextSeed = model.newSeed) {
  const total = Number.isFinite(Number(count))
    ? Math.min(MAX_TAKES, Math.max(1, Math.round(Number(count))))
    : 1;
  const hasSaved = Number.isSafeInteger(savedSeed) && savedSeed >= 0;
  const randomize = seedMode === 'randomize';
  const used = new Set();
  const seeds = [];
  const rollUnique = (avoid = null) => {
    let candidate;
    do {
      candidate = nextSeed();
    } while (used.has(candidate) || (avoid !== null && candidate === avoid));
    used.add(candidate);
    return candidate;
  };
  if (!randomize && hasSaved) {
    used.add(savedSeed);
    seeds.push(savedSeed);
  } else {
    seeds.push(rollUnique(hasSaved ? savedSeed : null));
  }
  for (let run = 1; run < total; run += 1) {
    seeds.push(rollUnique(randomize && hasSaved ? savedSeed : null));
  }
  return seeds;
}

// Transient per-run render keys merged into the submitted timeline JSON (all stripped by UNSAVED in nodes.py).
export function buildRunRequest({
  box = null,
  bridge = null,
  receipt = null,
  layer = null,
  patch = null,
  flatten = null,
  continuousExport = null,
  seedOverride = null,
  deferFullVideo = false,
  unfreezeEnding = false,
} = {}) {
  const request = {};
  if (continuousExport != null) request.render_continuous_export = continuousExport;
  else if (flatten != null) request.render_flatten = flatten;
  else if (patch != null) request.render_patch = patch;
  else if (layer != null) request.render_layer = layer;
  else if (bridge != null) request.render_bridge = bridge;
  else if (box != null) request.render_box = box;
  if (receipt) request.rebuild_continuity = receipt;
  if (seedOverride != null) request.render_seed = seedOverride;
  if (deferFullVideo) request.defer_full_video = true;
  if (unfreezeEnding) request.unfreeze_ending = true;
  return request;
}

function batchStepError(message) {
  return Object.assign(new Error(message), {status: 400});
}

// Lazily prepares a single batch step right before posting so later clips stay untouched if an earlier step fails.
// Returns target parameters for postRun plus a one-shot restore() handle for pre-/prompt rollback.
export function prepareBatchStep({state, step, context = 39, undoStep = null, commit = null, nextSeed = model.newSeed} = {}) {
  if (!step || !Array.isArray(state?.boxes)) {
    throw batchStepError('Batch step is missing.');
  }
  const keepSeed = Boolean(step.keep_seed);
  if (step.kind === 'box') {
    const idx = state.boxes.findIndex((item) => item.id === step.id);
    if (idx < 0) {
      const clipLabel = step.number != null ? `Clip ${step.number}` : 'This clip';
      throw batchStepError(`${clipLabel} was removed before it could be rendered.`);
    }
    const box = state.boxes[idx];
    if (!isBatchEligible(box)) {
      throw batchStepError(`Clip ${step.number ?? idx + 1} is no longer eligible for batch rendering.`);
    }
    const hasEdits = model.hasRenderableClipEdits(state, idx);
    const editBackup = hasEdits ? structuredClone(box) : null;
    const hadSeedProp = Object.hasOwn(box, 'seed');
    const previousSeed = box.seed;
    let changed = false;
    let seedChanged = false;
    if (hasEdits) {
      undoStep?.();
      model.commitClipEditsForRender(state, idx, context);
      changed = true;
    }
    if ((!keepSeed && box.seed_mode === 'randomize') || box.seed == null) {
      const prev = box.seed;
      do { box.seed = nextSeed(); } while (box.seed === prev);
      changed = true;
      seedChanged = true;
    }
    if (changed) commit?.();
    let restored = false;
    const restore = () => {
      if (restored) return;
      restored = true;
      const curIdx = state.boxes.findIndex((item) => item.id === step.id);
      if (curIdx < 0) return;
      if (editBackup) {
        state.boxes[curIdx] = editBackup;
        commit?.();
      } else if (seedChanged) {
        if (hadSeedProp) state.boxes[curIdx].seed = previousSeed;
        else delete state.boxes[curIdx].seed;
        commit?.();
      }
    };
    return {boxNum: idx + 1, displayBox: idx + 1, bridgeId: null, layerId: null, label: 'one clip', changed, editBackup, restore};
  }
  if (step.kind === 'layer') {
    const idx = state.boxes.findIndex((item) => item.id === step.box_id);
    if (idx < 0) {
      const clipLabel = step.box_number != null ? `Clip ${step.box_number}` : 'This clip';
      throw batchStepError(`${clipLabel} was removed before video ${step.label ?? step.id} could be rendered.`);
    }
    const box = state.boxes[idx];
    if (!isBatchEligible(box)) {
      throw batchStepError(`Clip ${step.box_number ?? idx + 1} is no longer eligible for batch rendering video ${step.label ?? step.id}.`);
    }
    const layer = (box.layers ?? []).find((item) => item.id === step.id);
    if (!layer) {
      throw batchStepError(`Video ${step.label ?? 'layer'} was removed from Clip ${idx + 1} before it could be rendered.`);
    }
    const seedMode = layer.seed_mode ?? box.seed_mode ?? 'fixed';
    const hadSeedProp = Object.hasOwn(layer, 'seed');
    const previousSeed = layer.seed;
    let seedChanged = false;
    if ((!keepSeed && seedMode === 'randomize') || layer.seed == null) {
      do { layer.seed = nextSeed(); } while (layer.seed === previousSeed);
      seedChanged = true;
      commit?.();
    }
    let restored = false;
    const restore = () => {
      if (restored || !seedChanged) return;
      restored = true;
      const curBox = state.boxes.find((item) => item.id === step.box_id);
      const curLayer = (curBox?.layers ?? []).find((item) => item.id === step.id);
      if (!curLayer) return;
      if (hadSeedProp) curLayer.seed = previousSeed;
      else delete curLayer.seed;
      commit?.();
    };
    return {boxNum: null, displayBox: idx + 1, bridgeId: null, layerId: layer.id, label: 'one video', changed: seedChanged, editBackup: null, restore};
  }
  if (step.kind === 'bridge') {
    const bridge = model.keptBridges(state).find((item) => item.before === step.id && item.bypass !== true);
    if (!bridge) {
      const bridgeLabel = step.number != null ? `Bridge before Clip ${step.number}` : 'This bridge';
      throw batchStepError(`${bridgeLabel} was removed or bypassed before it could be rendered.`);
    }
    return {boxNum: null, displayBox: null, bridgeId: step.id, layerId: null, label: 'one bridge', changed: false, editBackup: null, restore: () => {}};
  }
  throw batchStepError(`Unsupported batch step kind: ${step.kind}`);
}

const STYLE_ID = 'h3ct-style';
const PANEL_HEIGHT = 470;
const JOIN_LABELS = {continue: 'Continue', transition: 'Transition', cut: 'Cut', new_scene: 'New scene'};
// Untargeted guides need unique shot numbers; numbers from here on are free frame guides, never prompt shots.
const FREE_GUIDE = 1000;
// How long typing pauses before the whole Timeline redraws; drawing a long Timeline on every key lags the keyboard.
export const TYPING_PAUSE = 200;
const CSS = `
.h3ct-root { display: flex; flex-direction: column; gap: 6px; width: 100%; height: ${PANEL_HEIGHT}px; overflow-y: auto; box-sizing: border-box; padding: 4px 2px;
  color: var(--input-text, #ddd); font: 14px/1.45 system-ui, sans-serif; }
.h3ct-root * { box-sizing: border-box; }
.h3ct-head, .h3ct-panelhead, .h3ct-row, .h3ct-chips { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; min-width: 0; }
.h3ct-grow { flex: 1 1 auto; }
.h3ct-summary { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.h3ct-button { padding: 2px 8px; font: inherit; color: inherit; white-space: nowrap; cursor: pointer;
  background: var(--comfy-input-bg, #222); border: 1px solid var(--border-color, #444); border-radius: 4px; }
.h3ct-button:hover:not(:disabled) { filter: brightness(1.3); }
.h3ct-button:disabled { opacity: .45; cursor: default; }
.h3ci-button[hidden], .h3ct-button[hidden] { display: none; }
.h3ct-primary { border-color: #5b8fe8; }
.h3ct-link { color: #8fbcff; white-space: nowrap; }
.h3ct-link[hidden] { display: none; }
.h3ct-lane { position: relative; overflow-x: auto; flex-shrink: 0; background: #101218; border: 1px solid var(--border-color, #333); border-radius: 6px; --h3ct-playhead-offset: 0px; }
.h3ct-lane > .h3ct-stills, .h3ct-lane > .h3ct-ruler, .h3ct-lane > .h3ct-track, .h3ct-lane > .h3ct-stack, .h3ct-lane > .h3ct-audio { width: calc(100% * var(--h3ct-zoom, 1)); }
.h3ct-lane.h3ct-has-audio-head { --h3ct-track-head: 116px; }
.h3ct-lane.h3ct-has-audio-head > .h3ct-track,
.h3ct-lane.h3ct-has-audio-head > .h3ct-stack:not(.h3ct-stack-tray) { margin-left: var(--h3ct-track-head, 68px); width: calc(100% * var(--h3ct-zoom, 1) - var(--h3ct-track-head, 68px)); }
.h3ct-lane.h3ct-has-audio-head > .h3ct-track::before { content: ''; position: sticky; display: block; left: 0; margin-left: calc(-1 * var(--h3ct-track-head, 68px)); width: var(--h3ct-track-head, 68px); height: 100%; background: #1c2227; border-right: 1px solid #2c313c; z-index: 7; pointer-events: none; box-sizing: border-box; }
.h3ct-stack { position: relative; z-index: 6; padding: 6px 0; background: #161920; border-top: 1px solid #262a33; }
.h3ct-stack[hidden] { display: none; }
.h3ct-stack.h3ct-stack-tray { position: sticky; left: 0; margin-left: 0; width: 100%; box-sizing: border-box; padding: 8px 10px; background: #161920; border-top: 1px solid #2e3440; }
.h3ct-stack-header { display: flex; align-items: center; justify-content: space-between; gap: 8px 12px; flex-wrap: wrap;
  margin-bottom: 8px; padding-bottom: 6px; border-bottom: 1px solid #262b36; }
.h3ct-stack.collapsed .h3ct-stack-header { margin-bottom: 0; padding-bottom: 0; border-bottom: 0; }
.h3ct-stack-header-info { display: inline-flex; align-items: center; gap: 8px; flex-wrap: wrap; min-width: 0; }
.h3ct-stack-header-info svg { width: 15px; height: 15px; flex: 0 0 15px; color: #8fbcff; }
.h3ct-stack-heading-title { font-size: 12px; font-weight: 600; color: #e6ecf5; }
.h3ct-stack-duration { font: 500 11px/1.2 ui-monospace, SFMono-Regular, Menlo, monospace; font-variant-numeric: tabular-nums;
  padding: 1px 6px; border-radius: 4px; background: #212631; color: #b8c2d1; }
.h3ct-stack-scope { font-size: 11px; color: #8c95a4; }
.h3ct-stack-header-actions { display: inline-flex; align-items: center; gap: 6px; flex-wrap: wrap; margin-left: auto; }
.h3ct-stack-header-actions .h3ct-button { min-height: 24px; padding: 2px 8px; font-size: 11px; }
.h3ct-stack-collapse { min-width: 24px !important; padding: 2px 4px !important; }
.h3ct-stack-title { position: sticky; left: 6px; display: block; width: fit-content; padding: 0 6px 4px; font-size: 10px; letter-spacing: .04em; text-transform: uppercase;
  color: #aab1bd; pointer-events: none; }
.h3ct-stack-rows { display: flex; flex-direction: column; gap: 6px; min-width: 150px; }
.h3ct-stack.h3ct-stack-tray .h3ct-stack-rows { width: 100%; min-width: 0; gap: 5px; }
.h3ct-stack-rows[hidden] { display: none; }
.h3ct-stack-row { position: relative; border: 1px solid #3a4254; border-radius: 5px; background: #1b202a; font-size: 11px; }
.h3ct-stack-row.main { min-height: 16px; padding: 1px 6px 3px; border-style: dashed; color: #aab1bd; white-space: nowrap; overflow: hidden; }
.h3ct-stack-row.main b { color: #e6e6e6; }
.h3ct-stack-row.main.base-take { min-height: 30px; padding: 4px 8px; border-style: solid; border-left: 3px solid #5b9cf0;
  background: #1e2430; display: flex; align-items: center; gap: 6px; color: #b7c0ce; }
.h3ct-stack-row.main.base-take b { color: #edf2fa; font-weight: 600; }
.h3ct-stack-row.layer { height: 50px; overflow: hidden; }
.h3ct-edge { top: 2px; width: 54px; height: 38px; }
.h3ct-edge.first { left: 2px; } .h3ct-edge.last { right: 2px; }
.h3ct-edge img, .h3ct-edge .h3ct-still-empty { height: 22px; }
.h3ct-stack-heading { position: absolute; left: 62px; right: 62px; top: 4px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.h3ct-onscreen { position: absolute; bottom: 0; height: 4px; pointer-events: none; }
.h3ct-shot-tick { position: absolute; bottom: 0; width: 2px; height: 10px; margin-left: -1px; background: #66bc90; pointer-events: none; }
.h3ct-swap { position: absolute; top: 0; bottom: -6px; width: 12px; margin-left: -6px; cursor: ew-resize; touch-action: none; z-index: 2; }
.h3ct-swap::before { content: ''; position: absolute; left: 5px; top: 0; bottom: 6px; width: 2px; background: #e6e6e6aa; }
.h3ct-swap::after { content: ''; position: absolute; left: 1px; bottom: 0; width: 9px; height: 9px; transform: rotate(45deg);
  background: #e6e6e6; border: 1px solid #101218; }
.h3ct-swap-chip { position: absolute; left: 10px; top: 22px; max-width: calc(100% - 16px); overflow: hidden; text-overflow: ellipsis; padding: 0 4px; border: 1px solid #6b7488; border-radius: 3px;
  background: #101218; font-size: 10px; white-space: nowrap; }
.h3ct-stack-add { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; font-size: 11px; color: #aab1bd; }
.h3ct-stack-row { cursor: pointer; }
.h3ct-stack-row.picked { border-color: #8fbcff; box-shadow: 0 0 0 1px #8fbcff; }
.h3ct-stack-row.patch { min-height: 32px; padding: 3px 8px; display: flex; align-items: center; overflow: hidden; border-left-width: 3px; }
.h3ct-stack-row.patch-ai_chunk { border-left-color: #5b9cf0; }
.h3ct-stack-row.patch-take { border-left-color: #e0a94f; }
.h3ct-stack-row.patch-audio_patch { border-left-color: #b07ce8; }
.h3ct-stack-row.patch-keyframe_chunk { border-left-color: #5cc98f; }
.h3ct-stack-row.patch.bypassed { opacity: .52; border-style: dashed; }
.h3ct-stack-row.patch.stale { border-color: #d9a04a; }
.h3ct-patch-bar { position: absolute; top: 2px; bottom: 2px; border-radius: 3px; background: rgba(78,161,243,.24); border: 1px solid rgba(78,161,243,.65); pointer-events: none; }
.h3ct-stack-row.patch-take .h3ct-patch-bar { background: rgba(224,169,79,.24); border-color: rgba(224,169,79,.7); }
.h3ct-stack-row.patch-audio_patch .h3ct-patch-bar { background: rgba(176,124,232,.24); border-color: rgba(176,124,232,.7); }
.h3ct-stack-row.patch-keyframe_chunk .h3ct-patch-bar { background: rgba(92,201,143,.24); border-color: rgba(92,201,143,.7); }
.h3ct-fade-handle { position: absolute; top: 0; bottom: 0; min-width: min(var(--h3c-target-min, 24px), 35%); cursor: ew-resize; z-index: 4; pointer-events: auto; }
.h3ct-fade-handle.in { left: 0; background: linear-gradient(90deg, rgba(255,255,255,.32), transparent); border-right: 1px dotted rgba(255,255,255,.45); }
.h3ct-fade-handle.out { right: 0; background: linear-gradient(270deg, rgba(255,255,255,.32), transparent); border-left: 1px dotted rgba(255,255,255,.45); }
.h3ct-patch-meta { position: relative; z-index: 3; display: flex; align-items: center; gap: 7px; width: 100%; min-width: 0; pointer-events: none; }
.h3ct-patch-badge { display: inline-flex; align-items: center; gap: 4px; padding: 2px 6px; border-radius: 4px; font-size: 11px; font-weight: 600; background: #243652; color: #dbe9ff; white-space: nowrap; }
.h3ct-patch-badge svg { width: 12px; height: 12px; flex: 0 0 12px; }
.h3ct-stack-row.patch-take .h3ct-patch-badge { background: #4a391e; color: #f6e3bf; }
.h3ct-stack-row.patch-audio_patch .h3ct-patch-badge { background: #3b2852; color: #ebd9ff; }
.h3ct-stack-row.patch-keyframe_chunk .h3ct-patch-badge { background: #1e4231; color: #ccf2dd; }
.h3ct-patch-range { font-variant-numeric: tabular-nums; font-size: 11px; color: #d5dce6; white-space: nowrap; }
.h3ct-stale-badge { padding: 1px 5px; border-radius: 3px; font-size: 10px; font-weight: 600; background: #4a3216; border: 1px solid #d9a04a; color: #f6e3bf; white-space: nowrap; }
.h3ct-patch-bypass { margin-left: auto; min-width: 24px !important; min-height: 24px !important; padding: 3px !important; font-size: 11px; pointer-events: auto; }
.h3ct-patch-bypass svg { width: 14px; height: 14px; }
.h3ct-patch-bypass[aria-pressed="true"] { border-color: #d9a04a !important; background: #3b2d18 !important; color: #f6e3bf !important; }
.h3ct-stripe .on.bypassed { opacity: .35; }
.h3ct-video-picker { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin: 6px 0; }
.h3ct-video-picker[hidden] { display: none; }
.h3ct-video-pick { border-left-width: 4px; }
.h3ct-video-pick[aria-pressed="true"] { background: #2a3550; color: #fff; }
.h3ct-video-row { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; padding: 4px 8px; margin: 4px 0;
  border: 1px solid #343a46; border-left-width: 4px; border-radius: 4px; }
.h3ct-video-label { min-width: 54px; font-weight: 600; }
.h3ct-moment-player { width: 100%; max-height: 220px; background: #000; border-radius: 4px; }
.h3ct-moment-player[hidden] { display: none; }
.h3ct-field > input.h3ct-moment-time.h3ct-number { width: 72px; flex: 0 0 72px; }
.h3ct-field > .h3ct-moment-time + .h3ct-hint { white-space: nowrap; }
.h3ct-moment-text { flex: 1 1 180px; min-width: 0; }
.h3ct-moment-at { white-space: nowrap; font-variant-numeric: tabular-nums; }
.h3ct-video-settings > [hidden] { display: none; }
.h3ct-switch .h3ct-field { flex-wrap: wrap; }
.h3ct-stills { position: relative; display: flex; height: 74px; }
.h3ct-stills-head { position: sticky; left: 0; z-index: 7; flex: 0 0 var(--h3ct-track-head, 68px); width: var(--h3ct-track-head, 68px); display: flex; align-items: center; padding: 0 8px; background: #20242d; border-right: 1px solid #2c313c; color: #9ea7b5; overflow: hidden; }
.h3ct-stills-head[hidden] { display: none !important; }
.h3ct-stills-head svg { width: 15px; height: 15px; flex: 0 0 15px; }
.h3ct-stills-body { position: relative; flex: 1 1 auto; min-width: 0; height: 100%; overflow: hidden; }
.h3ct-still { position: absolute; padding: 0; text-align: left; overflow: hidden; white-space: normal; }
.h3ct-still img, .h3ct-still-empty { width: 100%; height: 42px; object-fit: contain; display: block; background: #181c25; }
.h3ct-still .h3ct-still-empty { display: grid; place-items: center; font-size: 20px; color: #aab1bd; }
.h3ct-still-caption { display: flex; justify-content: space-between; gap: 3px; font-size: 11px; padding: 1px 4px; white-space: nowrap; }
.h3ct-still-caption > * { overflow: hidden; text-overflow: ellipsis; font-weight: normal; }
.h3ct-still-caption small { color: #aab1bd; font-size: inherit; }
.h3ct-still.interior img, .h3ct-still.interior .h3ct-still-empty { height: 32px; }
.h3ct-still.interior .h3ct-still-caption, .h3ct-targets.interior .h3ct-still-caption { display: grid; gap: 0; }
.h3ct-still.accepted { border-color: #66bc90; }
.h3ct-still.continuous-linked, .h3ct-target.continuous-linked { border-style: dashed; opacity: 0.78; }
.h3ct-still.continuous-linked .h3ct-still-caption small, .h3ct-target.continuous-linked .h3ct-still-caption small { color: #8ab4f8; }
.h3ct-still.loop-linked, .h3ct-target.loop-linked { border-style: dashed; border-color: #5292b8; }
.h3ct-still.loop-linked .h3ct-still-caption small, .h3ct-target.loop-linked .h3ct-still-caption small { color: #8fd3f4; }
.h3ct-still.loop-warning, .h3ct-target.loop-warning { border-color: #d9a04a; }
.h3ct-still.loop-warning .h3ct-still-caption small, .h3ct-target.loop-warning .h3ct-still-caption small { color: #f0c47a; }
.h3ct-last-disabled-field { opacity: 0.72; }
.h3ct-still.selected { outline: 2px solid #7aa2f7; outline-offset: -2px; }
.h3ct-still:hover, .h3ct-still:focus-visible { z-index: 2; }
.h3ct-guide-mark { position: absolute; bottom: 0; height: 10px; border-left: 2px solid #66bc90; }
.h3ct-plates { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(240px, 100%), 1fr)); gap: 6px; }
.h3ct-plates > .h3ct-row { grid-column: 1 / -1; }
.h3ct-plate { border: 1px solid #465066; padding: 6px; min-width: 0; border-radius: 4px; }
.h3ct-plate-images { display: flex; gap: 6px; }
.h3ct-plate-images figure { margin: 0; flex: 1; min-width: 0; }
.h3ct-plate img { width: 100%; height: 112px; object-fit: contain; background: #171a21; }
.h3ct-advanced { padding: 6px; border: 1px solid #465066; border-radius: 4px; }
.h3ct-advanced .h3ct-row { margin-top: 6px; }
.h3ct-advanced .h3ct-field { min-width: 0; max-width: 100%; }
.h3ct-advanced .h3ct-select { min-width: 0; flex: 1; }
.h3ct-ruler { position: relative; display: flex; height: 24px; overflow: visible; background: #171a21; border-bottom: 1px solid #2c313c; cursor: col-resize; touch-action: none; user-select: none; }
.h3ct-ruler-head { position: sticky; left: 0; z-index: 7; flex: 0 0 var(--h3ct-track-head, 68px); width: var(--h3ct-track-head, 68px); display: flex; align-items: center; padding: 0 8px; background: #1c2029; border-right: 1px solid #2c313c; font-size: 10px; font-weight: 600; font-variant-numeric: tabular-nums; color: #8c95a6; white-space: nowrap; overflow: hidden; cursor: default; }
.h3ct-ruler-head[hidden] { display: none !important; }
.h3ct-ruler-body { position: relative; flex: 1 1 auto; min-width: 0; height: 100%; overflow: hidden; }
.h3ct-playhead-overlay { position: absolute; top: 0; bottom: 0; left: 0; width: calc(100% * var(--h3ct-zoom, 1)); overflow: hidden; pointer-events: none; z-index: 5; }
.h3ct-playhead-overlay[hidden] { display: none; }
.h3ct-playhead { position: absolute; top: 0; bottom: 0; width: 2px; margin-left: -1px; background: #ff6b6b; box-shadow: 0 0 4px rgba(255,107,107,.35);
  pointer-events: none; z-index: 5; }
.h3ct-playhead[hidden] { display: none; }
.h3ct-playhead-handle { position: absolute; top: 0; left: 50%; transform: translateX(-50%); width: var(--h3c-target-min, 24px); height: var(--h3c-target-min, 24px);
  background: transparent; border: 0; pointer-events: auto; cursor: grab; touch-action: none; }
.h3ct-playhead-handle::after { content: ''; position: absolute; top: 0; left: 50%; transform: translateX(-50%); width: 12px; height: 15px;
  background: #ff6b6b; border: 1px solid #101218; clip-path: polygon(0 0, 100% 0, 100% 62%, 50% 100%, 0 62%);
  pointer-events: none; transition: background-color .12s; }
.h3ct-playhead-handle:hover::after { background: #ff8585; }
.h3ct-playhead-handle:active, .h3ct-playhead-handle.scrubbing { cursor: grabbing; }
.h3ct-playhead-handle:active::after, .h3ct-playhead-handle.scrubbing::after { background: #ff9898; }
.h3ct-playhead-handle:focus-visible { outline: 2px solid #8fbcff; outline-offset: -2px; }
.h3ct-tick { position: absolute; top: 0; height: 24px; padding-left: 4px; border-left: 1px solid #3a414d;
  font-size: 11px; line-height: 22px; font-variant-numeric: tabular-nums; color: #9ea7b5; pointer-events: none; }
.h3ct-subtick { position: absolute; bottom: 0; height: 6px; border-left: 1px solid #2b313d; pointer-events: none; }
.h3ct-track { position: relative; height: 54px; cursor: crosshair; touch-action: none; user-select: none; }
.h3ct-audio { display: flex; flex-direction: column; gap: 4px; }
.h3ct-audio-lanes { position: relative; }
.h3ct-audio-lane { position: relative; height: 48px; overflow: hidden; background: #171e21; border-bottom: 1px solid #344548; }
.h3ct-audio-lanes > .h3ct-audio-lane:not(.h3ct-row) { margin-left: var(--h3ct-track-head, 68px); width: calc(100% - var(--h3ct-track-head, 68px)); overflow: visible; }
.h3ct-audio-lane-head { position: sticky; left: 0; margin-left: calc(-1 * var(--h3ct-track-head, 68px)); width: var(--h3ct-track-head, 68px); height: 100%; z-index: 7; box-sizing: border-box;
  display: flex; flex-direction: column; justify-content: space-between; gap: 0; padding: 0 3px; background: #1c2227; border-right: 1px solid #2c313c; overflow: hidden; }
.h3ct-audio-lane-head-top { display: flex; align-items: center; justify-content: space-between; gap: 2px; min-width: 0; min-height: 16px; height: auto; box-sizing: border-box; }
.h3ct-audio-lane-slot { font-size: 9.5px; font-weight: 600; color: #9eb3b6; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; line-height: 1.2; }
.h3ct-audio-lane-head .h3ct-lane-header.in-audio-head { position: static; margin-left: 0; width: 100%; min-height: var(--h3c-target-min, 24px); height: auto; padding: 0; border-right: 0; background: transparent; z-index: auto; overflow: visible; }
.h3ct-independent .h3ct-audio-lane { height: 56px; }
.h3ct-independent .h3ct-audio-clip { height: 52px; }
.h3ct-independent .h3ct-audio-lane-head { padding: 2px 3px; gap: 2px; }
.h3ct-independent .h3ct-audio-lane-head-top { min-height: var(--h3c-target-min, 24px); }
.h3ct-audio-video { position: absolute; inset: 0 auto 0 0; border-right: 1px dashed #aaa; background: #283339; }
.h3ct-audio-clip { position: absolute; height: 44px; top: 2px; min-width: 4px; border: 1px solid #72b8ad;
  background: #205d54; border-radius: 3px; cursor: grab; touch-action: none; user-select: none; overflow: hidden; isolation: isolate; }
.h3ct-audio-clip.missing { border-color: #d9a04a; background: #3b2a17; }
.h3ct-audio-missing-bar { position: absolute; left: 9px; bottom: 2px; z-index: 4; display: inline-flex; align-items: center; gap: 4px; max-width: calc(100% - 18px); }
.h3ct-audio-missing-bar .h3ct-missing-badge { margin-left: 0; white-space: nowrap; }
.h3ct-audio-clip .h3ct-tile-relink { position: relative; margin: 0; padding: 1px 6px; min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); z-index: 4; white-space: nowrap; }
.h3ct-audio-clip.disabled,
.h3ct-audio-lane.is-muted .h3ct-audio-clip,
.h3ct-audio-lane.is-dimmed .h3ct-audio-clip { background: #1f272b; border-color: #5c7078; border-style: dashed; }
.h3ct-audio-clip.disabled canvas,
.h3ct-audio-clip.disabled svg,
.h3ct-audio-clip.disabled .h3ct-audio-mix-overlay,
.h3ct-audio-lane.is-muted .h3ct-audio-clip canvas,
.h3ct-audio-lane.is-muted .h3ct-audio-clip svg,
.h3ct-audio-lane.is-muted .h3ct-audio-clip .h3ct-audio-mix-overlay,
.h3ct-audio-lane.is-dimmed .h3ct-audio-clip canvas,
.h3ct-audio-lane.is-dimmed .h3ct-audio-clip svg,
.h3ct-audio-lane.is-dimmed .h3ct-audio-clip .h3ct-audio-mix-overlay { opacity: .32; filter: grayscale(.85); }
.h3ct-audio-clip.disabled .h3ct-audio-label,
.h3ct-audio-lane.is-muted .h3ct-audio-label,
.h3ct-audio-lane.is-dimmed .h3ct-audio-label { color: #d7e2e6; }
.h3ct-audio-select { position: absolute; inset: 0; width: 100%; height: 100%; margin: 0; padding: 0;
  border: 0; border-radius: inherit; background: transparent; cursor: inherit; z-index: 2; }
.h3ct-audio-select:focus-visible { outline: 2px solid #8fbcff; outline-offset: -2px; }
.h3ct-audio-clip.box-bound { cursor:pointer; touch-action:pan-x pan-y; }
.h3ct-audio-gap { position:absolute; top:3px; height:42px; min-width:0; padding:2px 6px; overflow:hidden; white-space:nowrap; text-overflow:ellipsis; color:#c2d4d1; background:transparent; border:1px dashed #526563; border-radius:4px; cursor:pointer; }
.h3ct-audio-gap:focus-visible { outline:2px solid #b7d2ff; outline-offset:-2px; }
.h3ct-audio-clip svg, .h3ct-audio-clip canvas { position: absolute; inset: 0; width: 100%; height: 100%; fill: #80d3c2; opacity: .65; pointer-events: none; }
.h3ct-audio-label { position: absolute; inset: 2px 9px auto; overflow: hidden; white-space: nowrap; text-overflow: ellipsis;
  font-size: 11px; text-shadow: 0 1px 3px #000; pointer-events: none; z-index: 3; }
.h3ct-audio-handle { position: absolute; top: 0; bottom: 0; width: min(var(--h3c-target-min, 24px), 35%); background: transparent; cursor: ew-resize; z-index: 4; }
.h3ct-audio-handle::after { content: ''; position: absolute; top: 0; bottom: 0; width: 8px; background: #72b8ad55; pointer-events: none; transition: background-color .12s ease; }
.h3ct-audio-handle.left { left: 0; } .h3ct-audio-handle.left::after { left: 0; }
.h3ct-audio-handle.right { right: 0; } .h3ct-audio-handle.right::after { right: 0; }
.h3ct-audio-handle:hover::after { background: #72b8adaa; }
.h3ct-audio-lane-controls { display: inline-flex; align-items: center; gap: var(--h3c-target-gap, 4px); }
.h3ct-audio-lane-btn { width: var(--h3c-target-min, 24px); height: var(--h3c-target-min, 24px); min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); padding: 0; border-radius: 3px; border: 1px solid #486064; background: rgba(18, 24, 28, 0.88);
  color: #cfe0e2; font: 700 10px/1 system-ui, sans-serif; cursor: pointer; display: inline-flex; align-items: center; justify-content: center; flex-shrink: 0; }
.h3ct-audio-lane-btn:hover:not(:disabled) { border-color: #7ec8bc; color: #fff; }
.h3ct-audio-lane-btn:focus-visible { outline: 2px solid #ffd166; outline-offset: 1px; }
.h3ct-audio-lane-btn.h3ct-audio-mute.is-active { background: #b83b3b; border-color: #f08a8a; color: #fff; }
.h3ct-audio-lane-btn.h3ct-audio-solo.is-active { background: #c28e1c; border-color: #ffd166; color: #111; }
.h3ct-audio-lane-btn.h3ct-audio-kf-add { background: rgba(245, 158, 11, 0.18); border-color: #f59e0b; color: #ffd166; font-size: 9.5px; letter-spacing: -0.04em; }
.h3ct-audio-lane-btn.h3ct-audio-kf-add:hover:not(:disabled) { background: rgba(245, 158, 11, 0.32); border-color: #ffd166; color: #fff3c4; }
.h3ct-audio-lane-btn:disabled { opacity: 0.42; cursor: default; }
.h3ct-audio-mix-overlay { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; z-index: 2; }
.h3ct-audio-fade-mask { fill: rgba(11, 16, 20, 0.58); }
.h3ct-audio-gain-curve { fill: none; stroke: #ffd166; stroke-width: 1.8; vector-effect: non-scaling-stroke; opacity: .92; }
.h3ct-audio-gain-bar { position: absolute; left: min(var(--h3c-target-min, 24px), 35%); right: min(var(--h3c-target-min, 24px), 35%); height: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); transform: translateY(-50%); cursor: ns-resize; z-index: 3; touch-action: none; background: transparent; }
.h3ct-audio-gain-bar::after { content: ''; position: absolute; left: 0; right: 0; top: 50%; height: 2px; transform: translateY(-50%);
  background: rgba(255, 209, 102, 0.82); border-radius: 1px; pointer-events: none; transition: background-color .12s ease, height .12s ease; }
.h3ct-audio-gain-bar:hover::after, .h3ct-audio-gain-bar:active::after { height: 3px; background: #ffe08a; }
.h3ct-audio-gain-bar[data-has-keyframes="1"] { display: none; pointer-events: none; }
.h3ct-audio-kf-layer { position: absolute; inset: 0; pointer-events: none; z-index: 4; }
.h3ct-audio-kf-node { position: absolute; width: var(--h3c-target-min, 24px); height: var(--h3c-target-min, 24px); min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); transform: translate(-50%, -50%); cursor: move; pointer-events: auto; touch-action: none; background: transparent; z-index: 6; }
.h3ct-audio-kf-node::after { content: ''; position: absolute; left: 50%; top: 50%; width: 9px; height: 9px; border-radius: 50%; transform: translate(-50%, -50%); background: #ffd166; border: 2px solid #101218; box-shadow: 0 0 0 1px rgba(255, 209, 102, 0.5); pointer-events: none; transition: transform .12s ease, background-color .12s ease; }
.h3ct-audio-kf-node:hover::after, .h3ct-audio-kf-node:active::after { background: #fff3c4; transform: translate(-50%, -50%) scale(1.22); }
.h3ct-audio-kf-node.is-highlight::after { background: #fff3c4; box-shadow: 0 0 0 3px rgba(255, 209, 102, 0.55); transform: translate(-50%, -50%) scale(1.28); }
.h3ct-audio-fade-handle { position: absolute; top: 0; width: var(--h3c-target-min, 24px); height: var(--h3c-target-min, 24px); min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); cursor: ew-resize; z-index: 5; touch-action: none; background: transparent; }
.h3ct-audio-fade-handle::after { content: ''; position: absolute; top: 2px; width: 8px; height: 8px; border-radius: 2px;
  background: #ffd166; border: 1px solid #101218; pointer-events: none; transition: transform .12s ease, background-color .12s ease; }
.h3ct-audio-fade-handle.fade-in::after { left: 2px; }
.h3ct-audio-fade-handle.fade-out::after { right: 2px; }
.h3ct-audio-fade-handle[data-fade-active="1"]::after { left: 50%; right: auto; transform: translateX(-50%); }
.h3ct-audio-fade-handle:hover::after, .h3ct-audio-fade-handle:active::after { background: #fff0b3; transform: scale(1.15); }
.h3ct-audio-fade-handle[data-fade-active="1"]:hover::after, .h3ct-audio-fade-handle[data-fade-active="1"]:active::after { background: #fff0b3; transform: translateX(-50%) scale(1.15); }
.h3ct-audio-mix-badge { font-size: 10px; opacity: .9; color: #ffe08a; }
.h3ct-audio-mix-row { align-items: center; flex-wrap: wrap; gap: 6px; }
.h3ct-audio-mix-kf-actions { display: inline-flex; align-items: center; flex-wrap: wrap; gap: 6px; margin-left: auto; }
.h3ct-audio-mix-hint { font-size: 11px; color: var(--h3c-text-muted, #9ca5b5); white-space: nowrap; }
.h3ct-audio-kf-add-btn { min-height: var(--h3c-target-min, 24px); font-weight: 600; }
.h3ct-audio-settings { padding: 3px; } .h3ct-audio-settings > * { margin-bottom: 4px; }
.h3ct-audio-fieldset { border: 0; padding: 0; margin: 0; min-width: 0; }
.h3ct-audio-fieldset > * { margin-bottom: 4px; }
.h3ct-audio-fieldset > :last-child { margin-bottom: 0; }
.h3ct-audio-fieldset.h3ct-audio-actions { display: inline-flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.h3ct-audio-fieldset.h3ct-audio-actions > * { margin-bottom: 0; }
.h3ct-audio-settings audio { width: min(100%, 340px); height: 30px; }
.h3ct-box { position: absolute; top: 6px; bottom: 6px; overflow: hidden; cursor: pointer;
  background: #232a38; border: 1px solid #3c465a; border-radius: 5px;
  transition: border-color .14s ease, filter .14s ease; }
.h3ct-box:hover { border-color: #5b6b88; }
.h3ct-box:focus-visible { outline: 2px solid #7aa2f7; outline-offset: 2px; }
.h3ct-box-select { position: absolute; inset: 0; width: 100%; height: 100%; margin: 0; padding: 0;
  border: 0; border-radius: inherit; background: transparent; cursor: pointer; z-index: 1; }
.h3ct-box-select:focus-visible { outline: 2px solid #8fbcff; outline-offset: -2px; }
.h3ct-box.done { background: #1e382e; border-color: #3a6e54; }
.h3ct-box.next { background: #463a1b; border-color: #b89135; }
.h3ct-box.pending { background: #242a37; border-color: #3f485c; }
.h3ct-box.outdated { background: #333124; border-color: #8a7a3a; border-style: dashed; }
.h3ct-box.missing { background: #36271a; border-color: #d9a04a; border-style: dashed; }
.h3ct-box.cut { border-left: 3px solid #e6e6e6; }
.h3ct-box.new-scene { border-left: 3px double #f0c674; }
.h3ct-box.problem { border-color: #e0605a; box-shadow: inset 0 0 0 1px #e0605a; }
.h3ct-box[data-clip-color] { box-shadow: inset 0 3px 0 0 var(--h3c-clip-color); }
.h3ct-box.problem[data-clip-color] { box-shadow: inset 0 3px 0 0 var(--h3c-clip-color), inset 0 0 0 1px #e0605a; }
.h3ct-box.warning:not(.problem) { border-color: #d9a04a; }
.h3ct-box.selected { z-index: 2; outline: 2px solid #7aa2f7; outline-offset: 1px; }
.h3ct-box.h3ct-dimmed { opacity: 0.28; filter: saturate(0.45); }
.h3ct-box.is-disabled { background: var(--h3c-surface-low, #181c23); border-style: dashed; border-color: var(--h3c-border-control, #6b768c); }
.h3ct-box.is-disabled img { filter: grayscale(0.85) brightness(0.48); }
.h3ct-box.is-disabled .h3ct-boxlabel { color: var(--h3c-text-muted, #9ca5b5); }
.h3ct-disabled-badge { position: absolute; left: 5px; bottom: 3px; z-index: 2; pointer-events: none;
  display: inline-flex; align-items: center; padding: 0 5px; border-radius: 999px;
  background: var(--h3c-surface-elevated, #222630); border: 1px dashed var(--h3c-border-control, #6b768c); color: var(--h3c-text-strong, #f0f3f8); font-size: 10px; font-weight: 600; line-height: 14px; }
.h3ct-clip-enable-row { display: flex; align-items: center; justify-content: space-between; gap: 8px;
  padding: 6px 10px; border: 1px solid var(--h3c-border, #2c313c); border-radius: var(--h3c-control-radius, 6px); background: var(--h3c-surface-recessed, #12151b); }
.h3ct-clip-enable-label { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; font-weight: 600; color: var(--h3c-text, #dfe3ea); cursor: pointer; }
.h3ct-clip-enable-hint { font-size: 11px; color: var(--h3c-text-muted, #9ca5b5); }
.h3ct-box.multi-selected { z-index: 2; outline: 2px dashed #9dbef1; outline-offset: 1px; }
.h3ct-box.trimmed-left { border-left: 2px dotted #9dbef1; }
.h3ct-box.trimmed-right { border-right: 2px dotted #9dbef1; }
.h3ct-box img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; opacity: .75; z-index: 0;
  pointer-events: none; }
.h3ct-box.has-thumb::before { content: ''; position: absolute; inset: 0; z-index: 1; pointer-events: none;
  background: linear-gradient(90deg, rgba(14,16,22,.88) 0%, rgba(14,16,22,.56) 48%, rgba(14,16,22,.18) 100%); }
.h3ct-boxlabel { position: relative; z-index: 2; display: flex; align-items: center; gap: 4px; padding: 4px 10px 0 6px; overflow: hidden;
  font-size: 11px; font-weight: 500; font-variant-numeric: tabular-nums; color: #eef2f8;
  white-space: nowrap; text-overflow: ellipsis; text-shadow: 0 1px 2px rgba(0,0,0,.85); pointer-events: none; }
.h3ct-box:is(.done,.next,.outdated,.missing,.pending,.problem) .h3ct-boxlabel::before { content: ''; width: 6px; height: 6px;
  border-radius: 50%; flex: 0 0 6px; background: #7a8599; box-shadow: 0 0 0 1px rgba(0,0,0,.45); }
.h3ct-box.done .h3ct-boxlabel::before { background: #52c48c; }
.h3ct-box.next .h3ct-boxlabel::before { background: #e8bc54; }
.h3ct-box.outdated .h3ct-boxlabel::before { background: #d9a04a; }
.h3ct-box.missing .h3ct-boxlabel::before, .h3ct-box.problem .h3ct-boxlabel::before { background: #ef6c66; }
.h3ct-imported-badge { display: inline-flex; align-items: center; margin-left: 3px; padding: 0 5px; border-radius: 999px;
  background: rgba(24,44,62,.88); border: 1px solid #4d7ea8; color: #cfe8ff; font-size: 10px; font-weight: 600; line-height: 14px; }
.h3ct-missing-badge { display: inline-flex; align-items: center; margin-left: 3px; padding: 0 5px; border-radius: 999px;
  background: rgba(68,42,18,.9); border: 1px solid #d9a04a; color: #f9dfb4; font-size: 10px; font-weight: 600; line-height: 14px; }
.h3ct-loop-badge { display: inline-flex; align-items: center; margin-left: 3px; padding: 0 5px; border-radius: 999px;
  background: rgba(24,52,70,.88); border: 1px solid #5292b8; color: #cdeeff; font-size: 10px; font-weight: 600; line-height: 14px; }
.h3ct-loop-badge.warn, .h3ct-loop-badge.stale { background: #4a3216; border-color: #d9a04a; color: #f6e3bf; }
.h3ct-retime-badge { display: inline-flex; align-items: center; margin-left: 3px; padding: 0 5px; border-radius: 999px;
  background: rgba(54,36,78,.92); border: 1px solid #9b74e8; color: #e5d8ff; font-size: 10px; font-weight: 600; line-height: 14px; }
.h3ct-extend-badge { display: inline-flex; align-items: center; margin-left: 3px; padding: 1px 6px; border-radius: 4px;
  background: rgba(196,146,52,.22); border: 1px solid rgba(240,185,95,.48); color: #ffd089;
  font: 600 10px/14px system-ui, sans-serif; font-variant-numeric: tabular-nums; white-space: nowrap; flex: 0 0 auto; pointer-events: auto; }
button.h3ct-extend-badge { cursor: pointer; min-height: 18px; }
button.h3ct-extend-badge:hover { background: rgba(196,146,52,.36); border-color: #ffb95f; color: #ffebd0; }
button.h3ct-extend-badge:focus-visible { outline: 2px solid #8fbcff; outline-offset: 1px; }
.h3ct-extend-card { display: flex; flex-direction: column; gap: 8px; margin-top: 8px; padding: 9px 10px;
  border: 1px solid var(--h3c-border, #343a46); border-radius: 8px; background: var(--h3c-surface-low, #14171d); }
.h3ct-extend-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.h3ct-extend-title { font-size: 12px; font-weight: 600; color: var(--h3c-text-strong, #dfe3ea); }
.h3ct-extend-status { display: inline-flex; align-items: center; padding: 1px 7px; border-radius: 999px;
  background: rgba(196,146,52,.2); border: 1px solid rgba(240,185,95,.45); color: #ffd089;
  font: 600 10.5px/1.35 system-ui, sans-serif; font-variant-numeric: tabular-nums; white-space: nowrap; cursor: pointer; }
.h3ct-extend-status:hover:not(:disabled) { background: rgba(196,146,52,.34); border-color: #ffb95f; }
.h3ct-extend-status:disabled { cursor: default; opacity: .8; }
.h3ct-extend-actions { display: grid; grid-template-columns: 1fr 1fr; gap: 6px; }
.h3ct-extend-btn { min-height: max(28px, var(--h3c-target-min, 24px)); padding: 4px 10px; border-radius: 999px;
  border: 1px solid var(--h3c-border-control, #3c4454); background: var(--h3c-surface-recessed, #10131a);
  color: var(--h3c-text-strong, #dfe3ea); font: 600 11.5px/1.2 system-ui, sans-serif; cursor: pointer; }
.h3ct-extend-btn:hover:not(:disabled) { background: var(--h3c-surface-hover, #242a36); border-color: var(--h3c-border-strong, #556078); }
.h3ct-extend-btn.is-primary { background: var(--h3b-pressed, rgba(37,99,235,.22)); border-color: var(--h3c-accent, #5a8ef7); color: var(--h3c-accent-text, #c2d7ff); }
.h3ct-extend-btn.is-primary:hover:not(:disabled) { background: rgba(37,99,235,.34); }
.h3ct-extend-btn:disabled { opacity: .45; cursor: default; }
.h3ct-extend-btn:focus-visible, .h3ct-extend-status:focus-visible { outline: 2px solid #8fbcff; outline-offset: 2px; }
.h3ct-retime-body { display: flex; flex-direction: column; gap: 6px; }
.h3ct-retime-speed-row { display: flex; align-items: center; gap: 6px; min-width: 0; }
.h3ct-retime-speed-row select { flex: 1 1 auto; min-width: 0; }
.h3ct-retime-speed-row input.h3ct-number { width: 72px; flex: 0 0 72px; }
.h3ct-retime-checks { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.h3ct-retime-check { display: inline-flex; align-items: center; gap: 5px; font-size: 12px; color: #cfd6e3; cursor: pointer; }
.h3ct-loop-body { display: flex; flex-direction: column; gap: 8px; }
.h3ct-loop-card { display: grid; grid-template-columns: 88px minmax(0, 1fr); gap: 8px; align-items: center; padding: 6px;
  border: 1px solid #343a46; border-radius: 6px; background: #14171d; }
.h3ct-loop-card.warn, .h3ct-loop-card.stale { border-color: #8a6d3b; background: #241e16; }
.h3ct-loop-thumb { display: block; width: 88px; height: 50px; padding: 0; border: 1px solid #3c4658; border-radius: 4px;
  overflow: hidden; background: #101218; cursor: pointer; line-height: 0; }
.h3ct-loop-thumb:hover { border-color: #7aa2f7; }
.h3ct-loop-thumb:focus-visible { outline: 2px solid #8fbcff; outline-offset: 1px; }
.h3ct-loop-thumb img { display: block; width: 100%; height: 100%; object-fit: cover; }
.h3ct-loop-thumb-empty { display: grid; place-items: center; width: 88px; height: 50px; border: 1px dashed #3a414d;
  border-radius: 4px; background: #101218; color: #7a8394; }
.h3ct-loop-thumb-empty svg { width: 18px; height: 18px; }
.h3ct-loop-meta { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.h3ct-loop-status { font-size: 12px; font-weight: 600; color: #dfe3ea; overflow-wrap: anywhere; }
.h3ct-loop-status.ready { color: #7cd4a7; }
.h3ct-loop-status.warn, .h3ct-loop-status.stale, .h3ct-loop-text-stale { color: #f0c47a; }
.h3ct-loop-actions { display: flex; flex-wrap: wrap; gap: 6px; }
.h3ct-lora-section { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.h3ct-lora-body { display: flex; flex-direction: column; gap: 8px; min-width: 0; }
.h3ct-lora-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; padding: 6px 8px;
  border: 1px solid #343a46; border-radius: 6px; background: #14171d; min-width: 0; }
.h3ct-lora-row.is-missing { border-color: #8a6d3b; }
.h3ct-lora-select { flex: 1 1 160px; min-width: 120px; max-width: 100%; height: 28px; padding: 2px 6px;
  font: inherit; color: #e3e7ee; background: var(--comfy-input-bg, #101218);
  border: 1px solid var(--border-color, #3a414d); border-radius: 4px; }
.h3ct-lora-select.is-missing { border-color: #c78d3c; color: #f6ddb0; }
.h3ct-lora-field { display: inline-flex; align-items: center; gap: 5px; flex: 0 0 auto; font-size: 11px; color: #aab1bd; }
.h3ct-lora-field-label { font-size: 11px; font-weight: 500; color: #aab1bd; white-space: nowrap; }
.h3ct-lora-strength { width: 78px; height: 28px; padding: 2px 5px; font: inherit; font-variant-numeric: tabular-nums;
  text-align: right; color: #e3e7ee; background: var(--comfy-input-bg, #101218);
  border: 1px solid var(--border-color, #3a414d); border-radius: 4px; }
.h3ct-lora-select:focus-visible, .h3ct-lora-strength:focus-visible { outline: 2px solid #8fbcff; outline-offset: 1px; border-color: #4d8eff; }
.h3ct-lora-actions { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.h3ct-lora-warning { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
  padding: 8px 10px; border: 1px solid #8a6d3b; border-radius: 6px; background: #241e16; color: #f6ddb0; font-size: 12px; }
.h3ct-lora-warning.connected { border-color: #2f6f52; background: #13231c; color: #cfeede; }
.h3ct-lora-warning-copy { display: flex; flex-direction: column; gap: 2px; flex: 1 1 200px; min-width: 0; }
.h3ct-lora-warning-title { font-size: 12px; font-weight: 600; color: #f3e5c8; }
.h3ct-lora-warning.connected .h3ct-lora-warning-title { color: #7cd4a7; }
.h3ct-lora-warning-detail { font-size: 11px; color: #d6c3a1; line-height: 1.4; overflow-wrap: anywhere; }
.h3ct-lora-warning.connected .h3ct-lora-warning-detail { color: #b7d7c7; }
.h3ct-lora-warning-actions { display: inline-flex; align-items: center; gap: 6px; flex-wrap: wrap; flex: 0 0 auto; }
.h3ct-lora-warning-actions[hidden] { display: none !important; }
.h3ct-lora-wire-btn { min-height: 28px; padding: 4px 10px; border-radius: 5px; border: 1px solid #5b8fe8;
  background: #3d6bb8; color: #ffffff; font-size: 11px; font-weight: 600; cursor: pointer; }
.h3ct-lora-wire-btn:hover:not(:disabled) { background: #4d8eff; border-color: #8fbcff; filter: none; }
.h3ct-lora-undo-badge { display: inline-flex; align-items: center; padding: 2px 6px; border-radius: 4px;
  border: 1px solid rgba(255,255,255,.14); background: rgba(20,23,29,.65); color: #c2c6d6; font-size: 10px; font-weight: 500; }
.h3ct-weight-badge, .h3ct-lora-weight-badge { display: inline-flex; align-items: center; padding: 2px 7px; border-radius: 4px;
  border: 1px solid #495264; background: #1a1f29; color: #cfd8e4; font-size: 11px; font-weight: 500; line-height: 1.3; white-space: nowrap; }
.h3ct-weight-badge[hidden], .h3ct-lora-weight-badge[hidden] { display: none !important; }
.h3ct-weight-badge.is-verified, .h3ct-lora-weight-badge.is-verified { border-color: #2f6f52; background: #13231c; color: #7cd4a7; }
.h3ct-weight-badge.is-local, .h3ct-lora-weight-badge.is-local { border-color: #3d6bb8; background: #152238; color: #a8cbff; }
.h3ct-weight-badge.is-warn, .h3ct-lora-weight-badge.is-warn { border-color: #8a6d3b; background: #241e16; color: #f6ddb0; }
.h3ct-weight-badge.is-missing, .h3ct-lora-weight-badge.is-missing { border-color: #9e4747; background: #2a1618; color: #f5b8b8; }
.h3ct-lora-catalog { display: flex; flex-direction: column; gap: 6px; padding: 7px 8px;
  border: 1px solid #2e3440; border-radius: 6px; background: #12161e; font-size: 11px; color: #b7c0cf; }
.h3ct-lora-catalog[hidden] { display: none !important; }
.h3ct-lora-catalog-head { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; min-width: 0; }
.h3ct-lora-catalog-label { font-weight: 600; color: #cfd8e4; white-space: nowrap; }
.h3ct-lora-catalog-items { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; max-width: 100%; min-width: 0; }
.h3ct-lora-weight-chip { max-width: 100%; min-height: var(--h3c-target-min, 24px); padding: 3px 8px; font: inherit; font-size: 11px; font-weight: 500;
  white-space: normal; text-align: left; overflow-wrap: anywhere;
  cursor: pointer; transition: border-color .12s ease, background-color .12s ease, box-shadow .12s ease; }
.h3ct-lora-weight-chip:hover { filter: brightness(1.1); }
.h3ct-lora-weight-chip:focus-visible { outline: 2px solid #8fbcff; outline-offset: 1px; }
.h3ct-lora-weight-chip.is-open { box-shadow: 0 0 0 1px currentColor; }
.h3ct-lora-weight-chip.is-warn.is-open { border-color: #d6a24c; background: #2f2619; }
.h3ct-lora-weight-chip.is-verified.is-open { border-color: #49b380; background: #173025; }
.h3ct-lora-weight-chip.is-local.is-open { border-color: #6ea3f0; background: #1b2d4a; }
.h3ct-lora-weight-chip.is-missing.is-open { border-color: #cf6363; background: #361b1e; }
.h3ct-lora-weight-popover { display: flex; flex-direction: column; gap: 7px; padding: 9px 10px;
  border: 1px solid #3a414d; border-radius: 6px; background: #1b1f29; color: #dfe3ea;
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.45); font-size: 11px; }
.h3ct-lora-weight-popover[hidden] { display: none !important; }
.h3ct-lora-weight-popover-head { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.h3ct-lora-weight-popover-title { font-size: 12px; font-weight: 600; color: #f0f3f8; }
.h3ct-lora-weight-popover-meta { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10px; color: #aab1bd; }
.h3ct-lora-weight-popover-filename { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 11px;
  color: #8cb7ff; overflow-wrap: anywhere; }
.h3ct-lora-weight-popover-notice { padding: 6px 8px; border-radius: 5px; border: 1px solid #495264;
  background: #151922; color: #cfd8e4; line-height: 1.4; }
.h3ct-lora-weight-popover-notice.is-warn { border-color: #8a6d3b; background: #241e16; color: #f6ddb0; }
.h3ct-lora-weight-popover-notice.is-verified { border-color: #2f6f52; background: #13231c; color: #cfeede; }
.h3ct-lora-weight-popover-notice.is-local { border-color: #3d6bb8; background: #152238; color: #cfe1ff; }
.h3ct-lora-weight-popover-notice.is-missing { border-color: #9e4747; background: #2a1618; color: #f5b8b8; }
.h3ct-lora-weight-popover-nodes { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 6px; line-height: 1.4; }
.h3ct-lora-weight-popover-nodes-label { color: #aab1bd; font-weight: 500; }
.h3ct-lora-weight-popover-nodes-value { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 10.5px; color: #dfe3ea; overflow-wrap: anywhere; }
.h3ct-lora-weight-popover-actions { display: flex; align-items: center; gap: 6px; flex-wrap: wrap;
  padding-top: 6px; border-top: 1px solid #2e3440; }
.h3ct-lora-weight-action { min-height: var(--h3c-target-min, 24px); padding: 3px 8px; font-size: 11px; }
.h3ct-lora-weight-action[hidden] { display: none !important; }
.h3ct-lora-weight-add { margin-left: auto; }
.h3ct-lora-weight-add:not(:disabled) { border-color: #5b8fe8; background: #3d6bb8; color: #ffffff; font-weight: 600; }
.h3ct-lora-weight-add:not(:disabled):hover { background: #4d8eff; border-color: #8fbcff; }
.h3ct-lora-weight-popover-feedback { font-size: 10.5px; color: #7cd4a7; overflow-wrap: anywhere; }
.h3ct-lora-weight-popover-feedback[hidden] { display: none !important; }
.h3cx-studio .h3ct-box .h3ct-tile-relink, .h3ct-tile-relink { position: relative; z-index: 3; margin: 2px 0 0 6px; padding: 2px 6px;
  min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); font-size: 10px; line-height: 14px; }
.h3ct-clip-import-bar { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; padding: 6px 8px; margin-bottom: 6px;
  border-radius: 5px; border: 1px solid #3c4d63; background: #1d2530; font-size: 12px; color: #cfd8e4; }
.h3ct-clip-import-bar.missing { border-color: #8a6d3b; background: #2c2318; color: #f6ddb0; }
.h3ct-clip-import-bar[hidden] { display: none !important; }
.h3ct-clip-import-text { flex: 1 1 160px; min-width: 0; overflow-wrap: anywhere; }
.h3ct-track.h3ct-drop-over { outline: 2px dashed #729cdd; outline-offset: -2px; background: rgba(114,156,221,.1); }
.h3ct-video-drop-slot, .h3cx-studio .h3ct-video-drop-slot {
  position: absolute; top: 6px; bottom: 6px; min-height: 0; padding: 0 10px;
  border: 1.5px dashed #4a5568; border-radius: 6px;
  background: rgba(93, 155, 255, 0.04); color: #9aa7bd;
  font: 500 11px/1 system-ui, sans-serif;
  display: inline-flex; align-items: center; justify-content: center; gap: 5px;
  cursor: pointer; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  transition: border-color .15s, background-color .15s, color .15s;
}
.h3ct-video-drop-slot svg { width: 13px; height: 13px; flex: 0 0 13px; pointer-events: none; }
.h3ct-video-drop-slot:hover:not(:disabled), .h3cx-studio .h3ct-video-drop-slot:hover:not(:disabled) {
  border-color: #6ea8ff; background: rgba(93, 155, 255, 0.12); color: #dce8ff;
}
.h3ct-video-drop-slot.h3ct-drop-over, .h3ct-track.h3ct-drop-over .h3ct-video-drop-slot,
.h3ct-track-body.h3ct-drop-over .h3ct-video-drop-slot {
  border-color: #7cc0ff; background: rgba(93, 155, 255, 0.22); color: #ffffff;
}
.h3ct-video-drop-slot:focus-visible { outline: 2px solid #8fbcff; outline-offset: 1px; }
.h3ct-video-drop-slot:disabled, .h3cx-studio .h3ct-video-drop-slot:disabled { opacity: .45; cursor: default; }
.h3ct-handle { position: absolute; top: 0; right: 0; bottom: 0; width: min(var(--h3c-target-min, 24px), 35%); cursor: ew-resize; background: transparent; z-index: 3; }
.h3ct-handle::after { content: ''; position: absolute; top: 0; bottom: 0; right: 0; width: 8px; background: rgba(255,255,255,.08); pointer-events: none; transition: background-color .12s ease; }
.h3ct-handle.left { left: 0; right: auto; }
.h3ct-handle.left::after { left: 0; right: auto; }
.h3ct-handle.right { right: 0; left: auto; }
.h3ct-handle.right::after { right: 0; left: auto; }
.h3ct-seam-handle { position: absolute; top: 4px; bottom: 4px; width: var(--h3c-target-min, 24px); margin-left: calc(var(--h3c-target-min, 24px) / -2); cursor: ew-resize; z-index: 4; background: transparent; }
.h3ct-seam-handle::after { content: ''; position: absolute; top: 0; bottom: 0; left: 50%; width: 10px; transform: translateX(-50%); background: transparent; pointer-events: none; transition: background-color .12s ease; }
.h3ct-seam-handle:hover::after { background: rgba(143,188,255,.28); }
.h3ct-range-bracket { position: absolute; top: 2px; bottom: 2px; z-index: 3; pointer-events: none;
  border: 1px solid #8fbcff; border-top-width: 2px; border-bottom-width: 2px; background: rgba(122,162,247,.22); border-radius: 3px; }
.h3ct-range-bracket.seam { border-color: #f0c674; background: rgba(240,198,116,.22); }
.h3ct-snapped-tick { position: absolute; top: 0; bottom: 0; width: 2px; margin-left: -1px; z-index: 3; pointer-events: none;
  background: rgba(173,214,255,.85); }
.h3ct-snapped-tick::before, .h3ct-snapped-tick::after { content: ''; position: absolute; left: 0; width: 5px; height: 2px; background: rgba(173,214,255,.85); }
.h3ct-snapped-tick.end::before, .h3ct-snapped-tick.end::after { left: auto; right: 0; }
.h3ct-snapped-tick::before { top: 0; }
.h3ct-snapped-tick::after { bottom: 0; }
.h3ct-ruler-range { position: absolute; top: 0; bottom: 0; background: rgba(122,162,247,.28);
  border-left: 2px solid #8fbcff; border-right: 2px solid #8fbcff; pointer-events: none; z-index: 2; }
.h3ct-ruler-edge { position: absolute; top: 0; bottom: 0; width: 2px; margin-left: -1px; background: #8fbcff; pointer-events: none; z-index: 2; }
.h3ct-marker { position: absolute; top: 0; width: var(--h3c-target-min, 24px); height: var(--h3c-target-min, 24px);
  margin-left: calc(var(--h3c-target-min, 24px) / -2); padding: 0; border: 0; background: transparent; cursor: pointer; z-index: 4; }
.h3ct-marker::after { content: ''; position: absolute; left: 50%; top: 50%; width: 11px; height: 11px;
  transform: translate(-50%, -50%) rotate(45deg); background: var(--h3ct-marker-color, #f0c674);
  border: 1px solid #101218; border-radius: 2px; pointer-events: none; }
.h3ct-marker:hover { z-index: 5; }
.h3ct-marker:hover::after { outline: 2px solid #fff; outline-offset: 1px; }
.h3ct-marker:focus-visible { outline: 2px solid #fff; outline-offset: -2px; z-index: 5; }
.h3ct-marker-pop { position: absolute; z-index: 80; width: 264px; max-width: calc(100% - 16px); box-sizing: border-box;
  background: #1d212a; color: #e8ecf4; border: 1px solid #4b5363; border-radius: 10px; padding: 10px;
  box-shadow: 0 16px 36px -8px rgba(0,0,0,.78); display: flex; flex-direction: column; gap: 8px; color-scheme: dark; }
.h3ct-marker-pop-head { display: flex; align-items: center; justify-content: space-between; gap: 6px; font-size: 12px; font-weight: 600; color: #c7d2e4; }
.h3ct-marker-pop-close { width: 24px; height: 24px; padding: 0; border: 1px solid transparent; border-radius: 5px;
  background: transparent; color: #b7c2d4; cursor: pointer; display: inline-flex; align-items: center; justify-content: center; font-size: 14px; line-height: 1; }
.h3ct-marker-pop-close:hover, .h3ct-marker-pop-close:focus-visible { background: #2c3342; border-color: #5b6578; color: #fff; }
.h3ct-marker-pop-field { display: flex; flex-direction: column; gap: 4px; font-size: 11px; color: #b7c2d4; }
.h3ct-marker-pop-label, .h3ct-marker-pop-notes { width: 100%; box-sizing: border-box; padding: 6px 8px; border: 1px solid #3c4454;
  border-radius: 6px; background: #141821; color: #eef2f9; font: inherit; font-size: 12px; }
.h3ct-marker-pop-label:focus, .h3ct-marker-pop-notes:focus { outline: 2px solid #7aa2f7; outline-offset: 0; border-color: #7aa2f7; }
.h3ct-marker-pop-notes { resize: vertical; min-height: 48px; }
.h3ct-marker-pop-colors { display: flex; align-items: center; gap: 4px; flex-wrap: wrap; }
.h3ct-marker-pop-swatch { width: 24px; height: 24px; padding: 0; border: 2px solid transparent; border-radius: 999px;
  background: transparent; cursor: pointer; display: inline-flex; align-items: center; justify-content: center; }
.h3ct-marker-pop-swatch::before { content: ''; width: 14px; height: 14px; border-radius: 999px; background: var(--swatch-color, #4EA1F3);
  border: 1px solid rgba(0,0,0,.45); forced-color-adjust: none; }
.h3ct-marker-pop-swatch[aria-pressed="true"] { border-color: #ffffff; background: rgba(255,255,255,.12); }
.h3ct-marker-pop-swatch:focus-visible { outline: 2px solid #7aa2f7; outline-offset: 1px; }
.h3ct-marker-pop-swatch:disabled { opacity: .45; cursor: default; }
.h3ct-clip-color-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap;
  padding: 5px 8px; border: 1px solid var(--h3c-border-subtle, #2d3340); border-radius: 6px;
  background: var(--h3c-surface-low, #171a21); }
.h3ct-clip-color-label { font-size: 11px; font-weight: 600; color: var(--h3c-text-muted, #aeb7c6); white-space: nowrap; }
.h3ct-clip-color-controls { display: inline-flex; align-items: center; gap: 4px; flex-wrap: wrap; }
.h3ct-clip-color-clear { min-height: var(--h3c-target-min, 24px); padding: 2px 7px; border-radius: 5px;
  border: 1px solid var(--h3c-border-control, #3c4454); background: transparent; color: var(--h3c-text-muted, #b8c2d2);
  font-size: 11px; cursor: pointer; }
.h3ct-clip-color-clear:hover:not(:disabled) { background: rgba(255,255,255,.08); color: #eef2f9; }
.h3ct-clip-color-clear:disabled { opacity: .42; cursor: default; }
.h3ct-marker-pop-actions { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding-top: 2px; }
.h3ct-marker-pop-save, .h3ct-marker-pop-delete { padding: 5px 10px; border-radius: 6px; font-size: 12px; font-weight: 600; cursor: pointer; }
.h3ct-marker-pop-save { border: 1px solid #5c8df6; background: #2c52a0; color: #f5f8ff; }
.h3ct-marker-pop-save:hover, .h3ct-marker-pop-save:focus-visible { background: #3662bc; }
.h3ct-marker-pop-delete { border: 1px solid #7f3939; background: #381e22; color: #f7b7b4; }
.h3ct-marker-pop-delete:hover, .h3ct-marker-pop-delete:focus-visible { background: #4c252b; border-color: #c75a56; }
.h3ct-marquee { position: absolute; top: 2px; bottom: 2px; z-index: 6; pointer-events: none;
  background: rgba(122,162,247,.18); border: 1px dashed #8fbcff; border-radius: 2px; }
.h3ct-seam-banner { display: flex; flex-direction: column; gap: 6px; padding: 7px 10px; border: 1px solid #8a6d3b;
  border-radius: 5px; background: #2c2519; color: #f6ddb0; font-size: 12px; }
.h3ct-seam-banner[hidden] { display: none !important; }
.h3ct-seam-banner-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.h3ct-seam-banner-text { flex: 1 1 240px; min-width: 0; }
.h3ct-seam-banner-actions { display: inline-flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.h3ct-stack-badge { display: inline-block; margin-left: 5px; padding: 0 4px; border: 1px solid #8fbcff; border-radius: 3px;
  background: #0009; font-size: 10px; line-height: 13px; }
.h3ct-stripes { position: absolute; left: 0; right: 0; bottom: 1px; z-index: 2; pointer-events: none; }
.h3ct-stripe { position: relative; height: 5px; margin-top: 1px; }
.h3ct-stripe > .on { position: absolute; top: 0; bottom: 0; }
.h3ct-still-caption small.under { color: #f0b45a; }
.h3ct-handle:hover::after { background: rgba(255,255,255,.3); }
.h3ct-bridge-mark { position: absolute; top: calc(50% - 7px); z-index: 5; width: 14px; height: 14px; margin-left: -7px; padding: 0;
  transform: rotate(45deg); cursor: pointer; background: #7aa2f7; border: 1px solid #c9d6f5; border-radius: 2px; }
.h3ct-bridge-mark:hover, .h3ct-bridge-mark:focus-visible { z-index: 6; }
.h3ct-bridge-mark.insert { background: #5aa9b8; border-color: #b7e6ef; }
.h3ct-bridge-mark.flf2va { background: #9d7cf3; border-color: #d6c8ff; }
.h3ct-bridge-mark.edit { background: #4db89c; border-color: #b4eedd; }
.h3ct-bridge-mark.done { background: #66bc90; border-color: #b9e5cc; }
.h3ct-bridge-mark.next { background: #c49a3a; border-color: #f0d79a; }
.h3ct-bridge-mark.pending, .h3ct-bridge-mark.waiting { background: #2c3342; border: 1px dashed #aab1bd; }
.h3ct-bridge-mark.stale { background: #c49a3a; border-color: #f6d586; }
.h3ct-bridge-mark.problem { background: #e0605a; border: 1px solid #ffb3ad; }
.h3ct-bridge-mark.review { background: #2c3342; border: 1px dashed #f0d79a; }
.h3ct-bridge-mark.bypassed { opacity: .48; background: #1d212b; border: 1px dashed #9aa6b8; }
.h3ct-cut-badge { position: absolute; top: 4px; z-index: 6; transform: translateX(-50%); padding: 1px 6px;
  border-radius: 999px; border: 1px solid #5998d6; background: rgba(24, 42, 68, .92); color: #dcecff;
  font-size: 10px; font-weight: 600; line-height: 1.3; white-space: nowrap; cursor: pointer; }
.h3ct-cut-badge:hover, .h3ct-cut-badge:focus-visible { border-color: #93c4ff; background: rgba(34, 62, 102, .96); z-index: 7; }
.h3ct-cut-badge.bypassed { opacity: .5; border-style: dashed; border-color: #8290a6; background: rgba(26, 30, 40, .86); color: #b7c2d4; }
.h3ct-cut-badge.problem { border-color: #e0605a; background: rgba(74, 24, 26, .92); color: #ffc6c2; }
.h3ct-replace-region { position: absolute; top: 4px; bottom: 4px; z-index: 2; pointer-events: none; border-radius: 3px;
  border: 1px dashed rgba(122,162,247,.7);
  background: repeating-linear-gradient(135deg, rgba(122,162,247,.22) 0 4px, transparent 4px 8px); }
.h3ct-replace-region.plays { border: 1px solid #66bc90; background: rgba(102,188,144,.22); }
.h3ct-replace-region.stale { border: 1px dashed #d9a04a; background: rgba(217,160,74,.2); }
.h3ct-replace-region.bypassed { opacity: .42; border: 1px dashed #8a95a8; background: repeating-linear-gradient(135deg, rgba(138,149,168,.16) 0 4px, transparent 4px 8px); }
.h3ct-bridge-mark:focus-visible { outline: 2px solid #8fbcff; outline-offset: 2px; }
.h3ct-draft { position: absolute; top: 6px; bottom: 6px; padding: 3px 6px; font-size: 11px; pointer-events: none;
  background: rgba(122,162,247,.14); border: 1px dashed #7aa2f7; border-radius: 4px; }
.h3ct-empty { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center;
  font-size: 11px; color: #aab1bd; pointer-events: none; }
.h3ct-hint { margin: 0; font-size: 12px; color: #aab1bd; }
.h3ct-hint.problem, .h3ct-mode.problem { color: #ff8a80; }
.h3ct-blockers { display: flex; flex-direction: column; gap: 6px; padding: 6px 8px; border-radius: 5px;
  border: 1px solid rgba(255, 138, 128, .32); background: rgba(255, 138, 128, .08); }
.h3ct-blockers:not(.problem) { border-color: rgba(240, 180, 90, .35); background: rgba(240, 180, 90, .08); color: #f6cc86; }
.h3ct-blocker-row { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; min-width: 0; }
.h3ct-blocker-text { flex: 1 1 170px; min-width: 0; overflow-wrap: anywhere; }
.h3ct-blocker-actions { display: inline-flex; flex-wrap: wrap; align-items: center; gap: 5px; flex: 0 1 auto; }
.h3ct-blocker-fix { font-size: 11px; padding: 2px 8px; min-height: 24px; border-color: #5b8fe8; background: rgba(61, 107, 184, .22); color: #dbe9ff; }
.h3ct-blocker-fix:hover:not(:disabled) { background: #3d6bb8; color: #fff; filter: none; }
.h3ct-mode-label { font-weight: 600; color: #e6ecf5; }
.h3ct-mode.problem .h3ct-mode-label { color: #ff9e96; }
.h3ct-mode-code { display: inline-block; margin-left: 4px; padding: 0 5px; border-radius: 4px; font: 500 10px/15px ui-monospace, SFMono-Regular, Menlo, monospace;
  color: #9aa7bd; background: rgba(255, 255, 255, .06); border: 1px solid rgba(255, 255, 255, .12); vertical-align: middle; }
.h3ct-settings-group { display: flex; flex-direction: column; gap: 2px; min-width: 0; margin-top: 6px; }
.h3ct-settings-group > .h3ct-section-heading { margin: 0 0 2px; }
.h3ct-settings-advanced { margin-top: 8px; padding-top: 6px; border-top: 1px solid #343a46; }
.h3ct-settings-advanced > summary { font-size: 12px; font-weight: 600; color: #b7c0ce; padding: 4px 0; }
.h3ct-core-strip { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 12px; padding: 6px 8px;
  border: 1px solid #2e3440; border-radius: 6px; background: #171a21; min-width: 0; }
.h3ct-core-strip > .h3sw-section { border-top: 0; display: inline-flex; flex-wrap: wrap; align-items: center; gap: 6px; min-width: 0; }
.h3ct-core-strip > .h3sw-section[hidden] { display: none; }
.h3ct-core-strip > .h3sw-section > .h3sw-head { width: auto; min-height: 28px; padding: 2px 4px; gap: 6px; font-size: 12px; }
.h3ct-core-strip > .h3sw-section > .h3sw-head .h3sw-state { flex: 0 1 auto; text-align: left; }
.h3ct-core-strip > .h3sw-section > .h3sw-body { display: inline-flex; flex-direction: row; flex-wrap: wrap; align-items: center; gap: 6px; padding: 0; }
.h3ct-core-strip > .h3sw-section:not(.on) > .h3sw-body { display: none; }
.h3ct-core-strip .h3ct-number { width: 76px; font-variant-numeric: tabular-nums; }
.h3ct-core-strip .h3ct-note { width: 120px; }
.h3ct-grid-badge { font-size: 11px; color: #8c95a6; font-variant-numeric: tabular-nums; white-space: nowrap; }
.h3ct-cast-section[hidden], .h3ct-more-tools[hidden], .h3ct-structure-btn[hidden], .h3ct-prompt-mode[hidden], .h3ct-stills[hidden] { display: none !important; }
.h3ct-structure-btn { font-size: 12px; min-height: 26px; padding: 2px 9px; border-color: #3a4458; background: #1b202b; color: #c7d1e0; }
.h3ct-structure-btn:hover:not(:disabled) { border-color: #5b8fe8; color: #eef3fb; }
.h3ct-more-tools { margin-top: 2px; border-top: 1px solid #262b36; padding-top: 4px; }
.h3ct-more-tools > summary { font-size: 12px; font-weight: 500; color: #9aa3b2; cursor: pointer; padding: 3px 0; }
.h3ct-more-tools-body { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; padding: 4px 0 2px; }
.h3ct-stills-toggle[aria-pressed="true"] { border-color: #5b8fe8; background: #22324d; color: #e3edff; }
.h3ct-ripple-markers-toggle[aria-pressed="true"] { border-color: #5b8fe8; background: #22324d; color: #e3edff; }
.h3ct-refmod-problem { margin: 0 0 8px 34px; }
.h3ct-refmod-problem[hidden] { display: none; }
.h3ct-panel { display: flex; flex-direction: column; gap: 6px; padding: 6px; background: rgba(0,0,0,.18);
  border: 1px solid var(--border-color, #333); border-radius: 6px; }
.h3ct-panel[hidden], .h3ct-field[hidden] { display: none; }
.h3ct-clip-actions > summary, .h3ct-settings-section > summary, .h3ct-source > summary { cursor: pointer; overflow-wrap: anywhere; }
.h3ct-clip-actions > summary:focus-visible, .h3ct-settings-section > summary:focus-visible,
.h3ct-source > summary:focus-visible { outline: 2px solid #8fbcff; outline-offset: 2px; }
.h3ct-panel-tabs { display: flex; flex-wrap: wrap; gap: 4px; border-bottom: 1px solid #343a46; }
.h3ct-panel-tabs [aria-selected="true"] { background: #293e60; border-color: #729cdd; }
.h3ct-tabpanel { display: flex; flex-direction: column; gap: 7px; min-width: 0; }
.h3ct-tabpanel[hidden] { display: none; }
.h3ct-title { font-weight: 600; }
.h3ct-lock-badge { display: inline-flex; align-items: center; gap: 4px; padding: 2px 7px; border-radius: 999px;
  font-size: 11px; font-weight: 600; color: #f6c453; background: rgba(246, 196, 83, 0.14);
  border: 1px solid rgba(246, 196, 83, 0.35); white-space: nowrap; }
.h3ct-text { width: 100%; padding: 4px 6px; font: inherit; color: inherit; resize: vertical;
  background: var(--comfy-input-bg, #14161a); border: 1px solid var(--h3c-border-control, #6b768c); border-radius: 4px; }
.h3ct-select, .h3ct-number, .h3ct-note { padding: 1px 4px; font: inherit; color: inherit;
  background: var(--comfy-input-bg, #14161a); border: 1px solid var(--h3c-border-control, #6b768c); border-radius: 4px; max-width: 100%; }
.h3ct-number { width: 120px; }
.h3ct-note { width: 180px; }
.h3ct-field { display: flex; align-items: center; gap: 4px; }
.h3ct-wide { flex: 1 1 100%; flex-wrap: wrap; }
.h3ct-label { font-size: 11px; text-transform: uppercase; letter-spacing: .04em; color: #aab1bd; }
.h3ct-chip { padding: 0 7px; font-size: 11px; border-radius: 10px; }
.h3ct-mode { font-size: 12px; }
.h3ct-shared { display: flex; flex-direction: column; gap: 3px; }
.h3ct-prompt-tabs { display: flex; align-items: center; gap: 6px; }
.h3ct-prompt-tabs .h3ct-label { margin-right: auto; }
.h3ct-prompt-mode { display: inline-flex; align-items: center; gap: 2px; padding: 2px; border-radius: 6px;
  background: #14161b; border: 1px solid #2e3440; flex-shrink: 0; }
.h3ct-prompt-tabs .h3ct-prompt-mode .h3ci-button,
.h3cx-studio .h3ct-prompt-tabs .h3ct-prompt-mode .h3ci-button:not([role=tab]):has(>.h3ci-sr) {
  width: 24px; height: 24px; min-width: 24px; min-height: 24px; padding: 0 !important;
  border: 1px solid transparent; border-radius: 4px; background: transparent; color: #9aa3b2;
  transition: background-color .12s ease, border-color .12s ease, color .12s ease; }
.h3ct-prompt-tabs .h3ct-prompt-mode .h3ci-button svg,
.h3cx-studio .h3ct-prompt-tabs .h3ct-prompt-mode .h3ci-button svg { width: 15px; height: 15px; flex: 0 0 15px; }
.h3ct-prompt-tabs .h3ct-prompt-mode .h3ci-button:not([aria-pressed="true"]):hover:not(:disabled),
.h3cx-studio .h3ct-prompt-tabs .h3ct-prompt-mode .h3ci-button:not([role=tab]):has(>.h3ci-sr):not([aria-pressed="true"]):hover:not(:disabled) {
  color: #e8ecf2; background: #ffffff12; border-color: transparent; filter: none; }
.h3ct-prompt-tabs .h3ct-prompt-mode .h3ci-button[aria-pressed="true"],
.h3cx-studio .h3ct-prompt-tabs .h3ct-prompt-mode .h3ci-button:not([role=tab]):has(>.h3ci-sr)[aria-pressed="true"] {
  color: #9dbef1; background: #9dbef124; border-color: var(--h3c-state-active-border, #5b84c9); }
.h3ct-prompt-tabs .h3ct-prompt-mode .h3ci-button:focus-visible { outline: 2px solid #8fbcff; outline-offset: -2px; }
.h3cx-studio .h3cx-inspector .h3ct-panelhead > .h3ct-title { color: #9aa3b2; font-variant-numeric: tabular-nums; }
.h3ctk-render.h3ct-generate-pill { display: inline-flex; align-items: stretch; gap: 0; border-radius: 6px; background: #14171d;
  border: 1px solid #354155; overflow: hidden; transition: border-color .14s ease; }
.h3ct-generate-pill:hover, .h3ct-generate-pill:focus-within { border-color: #4f6f9f; }
.h3ct-generate-pill .h3ctk-takes,
.h3cx-inspector .h3ct-generate-pill .h3ct-field.h3ctk-takes { gap: 0; margin: 0; }
.h3ct-generate-pill .h3ct-select.h3ctk-count,
.h3cx-inspector .h3ct-generate-pill select.h3ctk-count {
  width: auto; min-width: 44px; min-height: 26px; height: 26px; padding: 0 5px 0 7px; border: 0; border-right: 1px solid #2b3444;
  border-radius: 0; background: transparent; color: #c7d1e0; font-size: 12px; font-weight: 500;
  font-variant-numeric: tabular-nums; cursor: pointer; }
.h3ct-generate-pill .h3ct-select.h3ctk-count:hover:not(:disabled),
.h3cx-inspector .h3ct-generate-pill select.h3ctk-count:hover:not(:disabled) { background: #ffffff0a; color: #eef3fb; }
.h3ct-generate-pill .h3ct-select.h3ctk-count:focus-visible,
.h3cx-inspector .h3ct-generate-pill select.h3ctk-count:focus-visible { outline: 2px solid #8fbcff; outline-offset: -2px; }
.h3ct-generate-pill .h3ct-select.h3ctk-count option { background: #1a1d24; color: #dfe3ea; }
.h3ct-generate-pill .h3ct-primary.h3ci-button,
.h3cx-studio .h3ct-generate-pill .h3ci-button.h3ct-primary:not([role=tab]):has(>.h3ci-sr) {
  min-width: 30px; min-height: 26px; height: 26px; padding: 0 8px !important; border: 0; border-radius: 0;
  background: rgba(61,107,184,.28); color: #b9d4ff; transition: background-color .14s ease, color .14s ease; }
.h3ct-generate-pill .h3ct-primary.h3ci-button:hover:not(:disabled),
.h3cx-studio .h3ct-generate-pill .h3ci-button.h3ct-primary:not([role=tab]):has(>.h3ci-sr):hover:not(:disabled) {
  background: #3d6bb8; color: #ffffff; filter: none; }
.h3ct-generate-pill .h3ct-primary.h3ci-button:active:not(:disabled) { background: #335c9f; color: #ffffff; }
.h3ct-generate-pill .h3ct-primary.h3ci-button:disabled,
.h3cx-studio .h3ct-generate-pill .h3ci-button.h3ct-primary:not([role=tab]):has(>.h3ci-sr):disabled {
  background: transparent; color: #7e8999; opacity: .38; }
.h3ct-generate-pill .h3ct-primary.h3ci-button:focus-visible,
.h3ct-generate-pill .h3ct-rebuild.h3ci-button:focus-visible { outline: 2px solid #8fbcff; outline-offset: -2px; }
.h3ct-generate-pill .h3ct-rebuild.h3ci-button,
.h3cx-studio .h3ct-generate-pill .h3ci-button.h3ct-rebuild:not([role=tab]):has(>.h3ci-sr) {
  min-width: 28px; min-height: 26px; height: 26px; padding: 0 7px !important; border: 0; border-left: 1px solid #2b3444;
  border-radius: 0; background: transparent; color: #9fb0c7; transition: background-color .14s ease, color .14s ease; }
.h3ct-generate-pill .h3ct-rebuild.h3ci-button:hover:not(:disabled),
.h3cx-studio .h3ct-generate-pill .h3ci-button.h3ct-rebuild:not([role=tab]):has(>.h3ci-sr):hover:not(:disabled) {
  background: #ffffff12; color: #eef3fb; border-color: transparent; border-left-color: #2b3444; filter: none; }
@media (pointer: coarse) {
  .h3ct-prompt-tabs .h3ct-prompt-mode .h3ci-button,
  .h3cx-studio .h3ct-prompt-tabs .h3ct-prompt-mode .h3ci-button:not([role=tab]):has(>.h3ci-sr) {
    width: 36px; height: 36px; min-width: 36px; min-height: 36px; }
  .h3ct-generate-pill .h3ct-select.h3ctk-count,
  .h3cx-inspector .h3ct-generate-pill select.h3ctk-count,
  .h3ct-generate-pill .h3ct-primary.h3ci-button,
  .h3cx-studio .h3ct-generate-pill .h3ci-button.h3ct-primary:not([role=tab]):has(>.h3ci-sr),
  .h3ct-generate-pill .h3ct-rebuild.h3ci-button,
  .h3cx-studio .h3ct-generate-pill .h3ci-button.h3ct-rebuild:not([role=tab]):has(>.h3ci-sr) {
    min-height: 36px; height: 36px; }
}
.h3ct-structure { display: flex; flex-direction: column; gap: 6px; }
.h3ct-raw-prompt { display: flex; flex-direction: column; min-width: 0; }
.h3ct-structure[hidden], .h3ct-raw-prompt[hidden], .h3ct-panel .h3cm-wrap[hidden] { display: none; }
.h3ct-raw-banner[hidden], .h3ct-trigger-notice[hidden] { display: none !important; }
.h3ct-trigger-notice { position: relative; z-index: 1; display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-bottom: 6px; padding: 6px 9px; border: 1px solid #354155; border-left: 2px solid #4fdbc8; border-radius: 6px; background: #1a1b21; font-size: 11px; line-height: 1.4; color: #bbcac6; }
.h3ct-trigger-badge { display: inline-flex; align-items: center; padding: 1px 6px; border-radius: 4px; background: rgba(79,219,200,0.14); border: 1px solid rgba(79,219,200,0.35); color: #4fdbc8; font-size: 10px; font-weight: 600; letter-spacing: 0.03em; white-space: nowrap; flex: none; }
.h3ct-trigger-source { color: #e2e2e9; font-weight: 500; }
.h3ct-trigger-tokens { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; color: #4fdbc8; }
.h3ct-trigger-notice[data-state="unwired"] { flex-wrap: nowrap; padding: 4px 8px; border-left-color: #5b84c9; }
.h3ct-trigger-notice[data-state="unwired"] .h3ct-trigger-text { flex: 1 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: #9aa5b6; }
.h3ct-trigger-reveal { flex: none; margin-left: auto; padding: 2px 8px; min-height: var(--h3c-target-min, 24px); font-size: 11px; line-height: 1.25; white-space: nowrap; }
.h3ct-chip-reveal-actions { display: inline-flex; flex-wrap: wrap; align-items: center; gap: 5px; }
.h3ct-chip-reveal { padding: 2px 8px; min-height: var(--h3c-target-min, 24px); font-size: 11px; line-height: 1.25; white-space: nowrap; }
.h3ct-structure > .h3sw-section { border-top: 0; }
.h3ct-structure > .h3sw-section > .h3sw-head { min-height: 30px; padding: 2px 0; font-size: 12px; color: #aab1bd; }
.h3ct-structure > .h3sw-section > .h3sw-body { padding-left: 0; }
.h3ct-section-tabs { display: flex; flex-wrap: wrap; gap: 4px; }
.h3ct-section-tab.empty > span:first-child { opacity: .6; }
.h3ct-tab-count { min-width: 16px; padding: 0 4px; border-radius: 8px; background: #ffffff14; font-size: 11px; line-height: 16px; text-align: center; }
.h3ct-tab-count:empty { display: none; }
.h3ct-count { margin-left: 8px; font-size: 11px; font-weight: 400; color: #aab1bd; }
.h3ct-section-fields { display: grid; gap: 8px; }
.h3ct-section.subject_definitions .h3ct-section-fields { grid-template-columns: repeat(auto-fit, minmax(min(230px, 100%), 1fr)); }
.h3ct-prompt-field { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.h3ct-entry-label { font-size: 11px; font-weight: 600; color: #a9bcdb; }
.h3ct-entry-label.numbered { font-family: ui-monospace, monospace; }
.h3ct-prompt-field .h3ct-text { padding: 7px 8px; line-height: 1.55; }
.h3ct-prompt-field .h3cm-wrap { min-width: 0; }
.h3ct-button:focus-visible, .h3ct-section > summary:focus-visible { outline: 2px solid #8fbcff; outline-offset: 2px; }
.h3ct-previews { display: grid; gap: 8px; }
.h3ct-targets { display: grid; grid-template-columns: repeat(2,minmax(0,1fr)); gap: 6px; }
.h3ct-target { padding: 0; text-align: left; overflow: hidden; white-space: normal; }
.h3ct-target img, .h3ct-target .h3ct-still-empty { display: block; width: 100%; height: 54px; object-fit: contain; background: #181c25; }
.h3ct-target .h3ct-still-empty { display: grid; place-items: center; color: #aab1bd; font-size: 20px; }
.h3ct-target[aria-pressed="true"] { border-color: #7aa2f7; outline: 1px solid #7aa2f7; }
.h3ct-target.accepted { border-bottom: 3px solid #66bc90; }
.h3ct-targets.h3ct-filmstrip { display: flex; gap: 6px; overflow-x: auto; padding: 2px 2px 4px; scrollbar-width: thin; }
.h3ct-filmstrip .h3ct-target { flex: 0 0 96px; border-radius: 5px; }
.h3ct-filmstrip .h3ct-target img, .h3ct-filmstrip .h3ct-target .h3ct-still-empty { height: 54px; }
.h3ct-filmstrip .h3ct-target .h3ct-still-caption { padding: 2px 6px; }
.h3ct-filmstrip .h3ct-target.accepted { border-bottom-width: 1px; box-shadow: inset 0 -2px 0 #66bc90; }
.h3cx-studio .h3ct-target, .h3cx-studio .h3ct-image-thumbnail, .h3cx-studio .h3ct-still { padding: 0; }
.h3ct-frame-images { display: grid; grid-template-columns: minmax(0, 1fr); gap: 10px; min-width: 0; }
.h3ct-image-hero { grid-template-columns: minmax(0, 1fr); }
.h3ct-frame-images .h3ct-label { text-transform: none; letter-spacing: normal; font-size: 12px; }
.h3ct-frame-images .h3ct-note { width: 100%; }
.h3ct-image-thumbnail { display: block; padding: 0; line-height: 0; overflow: hidden; }
.h3ct-image-thumbnail img { display: block; width: 96px; height: 54px; object-fit: contain; background: #101218; }
.h3ct-image-hero { display: grid; gap: 6px; }
.h3ct-image-hero .h3ct-image-thumbnail, .h3ct-candidate .h3ct-image-thumbnail { width: 100%; }
.h3ct-image-hero .h3ct-image-thumbnail { border-radius: 6px; }
.h3ct-image-hero .h3ct-image-thumbnail img { width: 100%; height: auto; aspect-ratio: 16 / 9; max-height: 240px; }
.h3ct-image-head { justify-content: space-between; }
.h3ct-image-head > strong { font-size: 13px; font-weight: 600; }
.h3ct-image-hero .h3ct-row { justify-content: space-between; }
.h3ct-guide-status { color: #66bc90; font-size: 12px; }
.h3ct-image-empty { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 4px; aspect-ratio: 16 / 9; max-height: 240px; margin: 0; padding: 16px;
  background: #14171d; color: #c9d1dd; border: 1px dashed #3a414d; border-radius: 6px; text-align: center; font-size: 13px; }
.h3ct-image-empty small { color: #8b93a1; font-size: 12px; max-width: 28ch; }
.h3ct-image-empty-icon { color: #6b7381; line-height: 0; }
.h3ct-image-empty-icon svg { width: 28px; height: 28px; }
.h3ct-drop-over.h3ct-image-hero .h3ct-image-empty, .h3ct-guide-add.h3ct-drop-over { border-color: #8fbcff; background: #8fbcff14; }
.h3ct-image-actions { gap: 6px; }
.h3ct-image-actions { flex-wrap: nowrap; }
.h3ct-image-actions > .h3ci-button:has(> .h3ci-sr) { flex: none; }
.h3ct-image-actions > .h3ci-button:has(> .h3ci-sr):not([hidden]) { margin-left: auto; }
.h3ct-image-actions > .h3ci-button:has(> .h3ci-sr):not([hidden]) ~ .h3ci-button { margin-left: 0; }
.h3cx-inspector .h3ct-saved-controls .h3ct-number { width: 80px; flex: 0 0 80px; }
.h3ct-prompt-summary { display: flex; flex-direction: column; gap: 2px; padding: 8px 10px; border-radius: 6px; background: #ffffff06; border: 1px solid #2c313c; }
.h3ct-prompt-excerpt[hidden] { display: none; }
.h3ct-candidate-title { font-size: 12px; font-weight: 600; }
.h3ct-empty-state { display: flex; flex-direction: column; align-items: center; gap: 4px; padding: 24px 12px; margin-bottom: 8px; color: #8b93a1; font-size: 12px; text-align: center; }
.h3ct-empty-state[hidden] { display: none; }
.h3ct-empty-state svg { width: 28px; height: 28px; color: #6b7381; }
.h3ct-empty-state strong { color: #c9d1dd; font-size: 13px; font-weight: 600; }
.h3ct-empty-state span { max-width: 32ch; }
.h3ct-prompt-excerpt { display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; margin: 0; color: #c6ccd7; font-size: 12px; white-space: pre-wrap; overflow-wrap: anywhere; }
.h3ct-image-details { min-width: 0; border-top: 1px solid #343a46; }
.h3ct-image-details > summary { cursor: pointer; padding: 7px 0; font-size: 12px; }
.h3ct-image-details > summary:focus-visible { outline: 2px solid #8fbcff; }
.h3ct-image-details > .h3ct-field, .h3ct-image-details > .h3ct-row { margin: 6px 0; }
.h3ct-image-details p { white-space: pre-wrap; overflow-wrap: anywhere; }
/* Candidates sit directly under the image, so keep the image modest while there are some to choose from. */
.h3ct-has-candidates .h3ct-image-hero .h3ct-image-thumbnail img { max-height: 170px; }
.h3ct-candidate-picker { display: flex; flex-direction: column; gap: 6px; }
.h3ct-candidate-picker[hidden] { display: none; }
.h3ct-candidates { display: grid; grid-template-columns: repeat(2,minmax(0,1fr)); gap: 8px; }
.h3ct-candidate { display: flex; flex-direction: column; gap: 6px; min-width: 0; padding: 6px; border: 1px solid #465066; border-radius: 4px; }
.h3ct-candidate > strong { font-size: 12px; }
.h3ct-candidate .h3ct-image-thumbnail img { width: 100%; height: 84px; }
.h3ct-candidate > .h3ct-hint { overflow-wrap: anywhere; }
.h3ct-candidate > .h3ct-button { white-space: normal; }
.h3ct-candidate > details { margin-top: auto; }
@media(max-width:600px) { .h3ct-image-hero .h3ct-image-thumbnail img { max-height: 160px; } }
.h3ct-saved-guides { display: flex; flex-direction: column; gap: 6px; }
.h3ct-saved-still { display: grid; grid-template-columns: 64px minmax(0, 1fr); gap: 8px; align-items: center; padding: 4px;
  border: 1px solid #2c313c; border-radius: 5px; }
.h3ct-saved-thumb { width: 64px; height: 64px; overflow: hidden; border-radius: 3px; background: #171a21; }
.h3ct-saved-thumb img { display: block; width: 100%; height: 100%; object-fit: cover; border-radius: 3px; }
.h3ct-saved-body { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.h3ct-saved-body > strong { font-size: 12px; font-weight: 600; overflow-wrap: anywhere; }
.h3ct-saved-controls { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.h3ct-saved-controls .h3ct-number { width: 72px; }
.h3ct-saved-still .h3ct-saved-controls > .h3ct-button:last-child { margin-left: auto; }
.h3ct-guide-add { display: flex; flex-direction: column; gap: 6px; padding: 10px; border: 1px dashed #3a414d; border-radius: 6px; }
.h3ct-guide-add .h3ct-saved-controls > .h3ct-hint { margin: 0; }
.h3ct-guide-add > strong { font-size: 12px; font-weight: 600; }
.h3ct-subject-grid, .h3ct-linked-images { display: grid; grid-template-columns: repeat(auto-fill, minmax(112px, 1fr)); gap: 6px; }
.h3ct-subject-card, .h3ct-linked-card { min-width: 0; padding: 5px; border: 1px solid #465066; border-radius: 5px; background: rgba(0,0,0,.12); }
.h3ct-subject-card img, .h3ct-linked-card img { display: block; width: 100%; height: 72px; object-fit: contain; background: #171a21; border-radius: 3px; }
.h3ct-subject-card strong, .h3ct-linked-card strong { display: block; margin-top: 3px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 11px; }
.h3ct-subject-card p, .h3ct-linked-card span { display: block; margin: 2px 0 0; font-size: 11px; color: #aab1bd; overflow-wrap: anywhere; }
.h3ct-subject-card p { max-height: 4.2em; overflow: auto; line-height: 1.4; }
.h3ct-subject-card { display: grid; grid-template-columns: 78px minmax(0, 1fr); gap: 6px; align-items: start; }
.h3ct-subject-thumbs { display: grid; gap: 3px; }
.h3ct-subject-thumbs img { height: 44px; }
.h3ct-subject-card:has(.h3ct-subject-thumbs:empty) { grid-template-columns: minmax(0, 1fr); }
.h3ct-subject-thumbs:empty { display: none; }
.h3ct-revise-details { border: 1px solid #353b48; border-radius: 5px; background: rgba(0,0,0,.14); padding: 4px 8px; }
.h3ct-revise-details > summary { cursor: pointer; font-size: 12px; color: #c7cdd8; user-select: none; }
.h3ct-revise-body { display: flex; flex-direction: column; gap: 6px; margin-top: 6px; }
.h3ct-revise-input { width: 100%; padding: 5px 8px; background: #14171d; color: #e2e6ee; border: 1px solid #3a414d; border-radius: 4px; font: inherit; }
.h3ct-revise-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.h3ct-revise-checks { display: flex; align-items: center; gap: 6px 12px; flex-wrap: wrap; }
.h3ct-revise-check { display: inline-flex; align-items: center; gap: 5px; font-size: 12px; color: #aab1bd; cursor: pointer; }
.h3ct-revise-check input[type="checkbox"] { margin: 0; }
.h3ct-revise-boxes-bar { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.h3ct-revise-boxes-badge { padding: 1px 6px; border-radius: 9px; font-size: 11px; font-weight: 600; background: rgba(255,59,48,.16); color: #ffb3ae; border: 1px solid rgba(255,59,48,.42); font-variant-numeric: tabular-nums; }
.h3ct-revise-boxes-badge[hidden] { display: none; }
.h3ct-revise-vision { display: inline-flex; align-items: center; gap: 5px; margin-left: auto; font-size: 11px; color: #aab1bd; }
.h3ct-revise-vision select { width: auto; min-width: 0; min-height: 24px; padding: 2px 6px; font-size: 11px; }
.h3ct-revise-route { margin: 0; font-size: 11px; color: #8c95a6; line-height: 1.35; }
.h3ct-revise-route[hidden] { display: none; }
.h3ct-revise-box-chips { display: flex; align-items: center; gap: 4px; flex-wrap: wrap; }
.h3ct-revise-box-chips[hidden] { display: none; }
.h3ct-revise-box-chip { display: inline-flex; align-items: center; gap: 4px; max-width: 100%; border-radius: 4px; border: 1px solid #444d5e; background: #1a1f29; padding: 1px 4px 1px 6px; font-size: 11px; color: #dfe3ea; }
.h3ct-revise-box-chip.is-change { border-color: rgba(255,59,48,.55); }
.h3ct-revise-box-chip.is-keep { border-color: rgba(34,197,94,.55); }
.h3ct-revise-box-chip-btn { background: transparent; border: 0; color: inherit; font: inherit; padding: 2px 0; cursor: pointer; text-align: left; max-width: 220px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.h3ct-revise-box-remove { background: transparent; border: 0; color: #9aa4b4; cursor: pointer; padding: 0 3px; font-size: 12px; line-height: 1; }
.h3ct-revise-box-remove:hover:not(:disabled) { color: #ff8a80; }
.h3ct-beat-box { display: flex; flex-direction: column; gap: 4px; padding: 6px 8px; border: 1px solid #2e3440; border-radius: 5px; background: rgba(0,0,0,.14); }
.h3ct-beat-box[hidden] { display: none; }
.h3ct-beat-head { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.h3ct-beat-head .h3ct-label { margin-right: auto; }
.h3ct-beat-outdated { padding: 1px 6px; border-radius: 9px; font-size: 10px; font-weight: 600; line-height: 1.25; background: rgba(240,180,90,.16); color: #f0c674; border: 1px solid rgba(240,180,90,.42); }
.h3ct-beat-outdated[hidden] { display: none; }
.h3ct-beat-input { min-height: 42px; }
.h3ct-refmod { margin-top: 6px; padding: 6px; border: 1px solid #465066; border-radius: 4px; }
.h3ct-refmod img { max-width: 120px; max-height: 90px; object-fit: contain; }
.h3ct-refmod-controls { display: grid; grid-template-columns: minmax(140px,1fr); gap: 6px; margin: 6px 0; }
.h3ct-refmod-controls > select { width: 100%; }
.h3ct-refmod-controls .h3ct-field { justify-content: space-between; }
.h3ct-drop-over { outline: 2px dashed #729cdd; outline-offset: -2px; }
.h3ct-section-heading { margin: 2px 0 0; font-size: 11px; text-transform: uppercase; letter-spacing: .04em; color: #aab1bd; }
@media (forced-colors: active) {
  .h3ct-marker-pop-swatch { border-color: transparent; }
  .h3ct-marker-pop-swatch::before { forced-color-adjust: none; border-color: var(--h3c-forced-graphic, CanvasText); }
  .h3ct-marker-pop-swatch[aria-pressed="true"] {
    border: 2px solid var(--h3c-state-active-border, Highlight);
    outline: 1px solid var(--h3c-forced-graphic, CanvasText);
    outline-offset: 2px;
  }
  .h3ct-marker-pop-swatch:focus-visible {
    outline: 2px solid var(--h3c-state-active-border, Highlight);
    outline-offset: 2px;
  }
}
`;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function button(label, title, onClick, className = '') {
  const node = el('button', `h3ct-button ${className}`.trim(), label);
  node.type = 'button';
  node.title = title;
  node.addEventListener('click', (event) => {
    event.preventDefault();
    onClick(event);
  });
  return node;
}

function option(value, label) {
  const node = el('option', null, label);
  node.value = value;
  return node;
}

function field(label, ...controls) {
  const node = el('label', 'h3ct-field');
  node.append(el('span', 'h3ct-label', label), ...controls);
  return node;
}

// Pickers are not wrapped in a <label>: a click on its text would press the first choice.
function group(label, ...controls) {
  const node = el('div', 'h3ct-field h3ct-wide');
  node.append(el('span', 'h3ct-label', label), ...controls);
  return node;
}

// A box Render skips: it has a saved take, current or outdated.
function hasTake(status) {
  return status?.status === 'done' || status?.status === 'outdated';
}

// Whether Render next / Render remaining should auto-queue `box`: imported clips and missing imported media are skipped.
function needsAutoRender(box, status) {
  if (box?.imported === true) return false;
  if (status?.status === 'missing') return false;
  return !hasTake(status);
}

// Whether batch outdated detection may include `box` (mirrors h3_continuity/batch_plan.py:_is_excluded).
function isBatchEligible(box) {
  if (!box || box.imported === true) return false;
  if (typeof box.source_take === 'string' ? box.source_take.trim() : Boolean(box.source_take)) return false;
  if (box.freeze) return false;
  return true;
}

// The other videos of `box` without a take, by the status item of its clip (all of them before a status).
function videosToRender(box, status) {
  return (box.layers ?? []).filter((layer) => !hasTake(status?.videos?.find((video) => video.id === layer.id)));
}

const VIDEO_COLORS = ['143,188,255', '240,180,90', '199,146,234', '127,209,199'];
const MAX_MOMENTS = 3;

function percent(fraction) {
  return `${(fraction * 100).toFixed(3)}%`;
}

export function playheadFraction(frame, span) {
  if (!Number.isFinite(frame)) return null;
  const total = Number.isFinite(span) && span > 0 ? span : 1;
  return Math.max(0, Math.min(frame, total)) / total;
}

export function playheadLeftCss(frame, span) {
  const ratio = playheadFraction(frame, span);
  if (ratio === null) return null;
  return `calc(var(--h3ct-playhead-offset, 0px) + ${ratio.toFixed(6)} * (100% - var(--h3ct-playhead-offset, 0px)))`;
}

export function playheadPixelX(frame, span, laneWidth, trackHeadPx = 0) {
  const ratio = playheadFraction(frame, span);
  if (ratio === null) return null;
  const width = Number.isFinite(laneWidth) && laneWidth > 0 ? laneWidth : 0;
  const offset = Number.isFinite(trackHeadPx) && trackHeadPx > 0 ? Math.min(trackHeadPx, width) : 0;
  return offset + ratio * Math.max(0, width - offset);
}

function injectStyle() {
  ensureThemeStyle();
  if (document.getElementById(STYLE_ID)) return;
  const style = el('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

export class TimelineEditor {
  // host: read() -> JSON text, write(text), context() -> carried frames, connected() -> {images, audios}
  // lists of {name, title, file, preview}, queue(count, box?, bridge?), viewUrl(file) -> URL, changed() after every edit.
  constructor(host) {
    injectStyle();
    this.host = host;
    this.card = new MentionCard();
    this.state = model.parseState(host.read());
    this.rippleMarkers = true;
    model.setMarkerRipple(this.state, this.rippleMarkers);
    this.editRevision = 0;
    this.replacements = new ReferenceReplacements(this);
    this.selected = 0;
    this.selectionAnchor = 0;
    this.selectedIds = new Set(this.state.boxes[0] ? [this.state.boxes[0].id] : []);
    this.rangeIn = null;
    this.rangeOut = null;
    this.loopRange = false;
    this.selectedShot = 1;
    this.picked = null;
    this.instanceId = Math.random().toString(36).slice(2, 8);
    this.status = null;
    this.statusById = new Map();
    this.bridgeById = new Map();
    this.pendingGpuFlattens = new Map();
    this.stale = true;
    this.queuing = false;
    this.flattening = false;
    this._pendingSafetyDeleteToken = null;
    this.batchBusy = false;
    this.importingVideos = false;
    this.importNote = '';
    this.importError = '';
    this.lastImportMismatch = null;
    this._importPending = null;
    this.followNote = '';
    this.span = null;
    this.draft = null;
    this.sectionMarks = [];
    this.rawPrompt = true;
    this._structuredOptIn = new Set();
    this._beatOptIn = new Set();
    this._lastPromptVideoId = null;
    this.stillsManual = null;
    this.activeTab = 'prompt';
    this._tabDirty = { prompt: true, box: true, color: true, takes: true, still: true, references: true };
    this._rawPromptDirty = false;
    this.root = el('div', 'h3ct-root');
    this.root.addEventListener('pointerdown', (event) => event.stopPropagation());
    this.root.addEventListener('keydown', (event) => {
      const mod = Boolean(event.ctrlKey || event.metaKey);
      if (mod && !event.shiftKey && !event.altKey && String(event.key ?? '').toLowerCase() === 'f') {
        if (this.timelineIndex) {
          event.preventDefault();
          event.stopPropagation();
          this.timelineIndex.focusSearch({ openDrawer: true });
          return;
        }
      }
      if (mod && event.shiftKey && !event.altKey) {
        const key = String(event.key ?? '').toLowerCase();
        const tag = String(event.target?.tagName ?? '').toUpperCase();
        const editable = tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || Boolean(event.target?.isContentEditable);
        if (!editable && (key === 'c' || key === 'v')) {
          event.preventDefault();
          event.stopPropagation();
          if (key === 'c') this.copyAttributes();
          else this.pasteAttributes();
          return;
        }
      }
      if (event.key === 'Escape' && event.target?.classList?.contains?.('h3cti-search')) {
        event.preventDefault();
        event.stopPropagation();
        event.target.blur?.();
        return;
      }
      if (!event.ctrlKey && !event.metaKey && !event.altKey) event.stopPropagation();
    });
    this.attributeClipboard = null;
    this.frameImages = new FrameImages(this, {isStillBatchBusy: () => Boolean(this.host?.stillBatchBusy?.())});
    this.stillBatch = new StillBatchControl(this);
    this.build();
    this.render();
  }

  build() {
    const head = el('div', 'h3ct-head');
    this.summaryEl = el('span', 'h3ct-summary');
    this.fullLink = el('a', 'h3ct-link', 'Open in new tab');
    this.fullLink.title = 'Open the full video in a new tab';
    this.fullLink.target = '_blank';
    this.fullLink.rel = 'noopener';
    this.fullDownloadLink = el('a', 'h3ct-link', 'Download');
    this.fullDownloadLink.title = 'Download the full video';
    this.addButton = button('+ Clip', 'Add a clip at the end', () => this.addBox());
    this.importVideoInput = el('input');
    this.importVideoInput.type = 'file';
    this.importVideoInput.multiple = true;
    this.importVideoInput.accept = VIDEO_ACCEPT;
    this.importVideoInput.hidden = true;
    this.importVideoInput.addEventListener('change', () => {
      const files = [...(this.importVideoInput.files ?? [])];
      const pending = this._importPending ?? {};
      this.importVideoInput.value = '';
      this._importPending = null;
      if (files.length) this.importVideoFiles(files, pending);
    });
    this.renderNextButton = button('Render next', '', () => this.queueNext());
    this.renderButton = button('▶ Render', '', () => this.queue(), 'h3ct-primary');
    this.stillsToggleButton = button('Stills', 'Show or hide the stills strip above the timeline', () => {
      const visible = !this.stillsEl.hidden;
      this.stillsManual = !visible;
      this.renderStills();
    }, 'h3ct-stills-toggle');
    this.stillsToggleButton.setAttribute('aria-pressed', 'false');
    this.rippleMarkersButton = button(
      'Ripple markers',
      'Keep timeline markers aligned with clips during edits (turn off to lock markers to absolute time)',
      () => this.setRippleMarkers(!this.rippleMarkers),
      'h3ct-ripple-markers-toggle',
    );
    this.rippleMarkersButton.dataset.action = 'toggle-ripple-markers';
    this.rippleMarkersButton.setAttribute('aria-pressed', String(this.rippleMarkers !== false));
    this.timelineIndex = new TimelineIndex(this);
    head.append(this.summaryEl, el('span', 'h3ct-grow'), this.timelineIndex.compactBar, this.fullLink, this.fullDownloadLink, this.addButton,
      this.renderNextButton, this.renderButton, this.stillsToggleButton, this.rippleMarkersButton);
    this.pins = new Pins();
    // What a switch turned off cleared, by pin key, so turning it back on brings it back.
    this.stash = new Map();
    this.feedbackSection = new SwitchSection('Story feedback', {onToggle: (on) => {
      this.pins.set('feedback', on);
      if (!on) this.feedbackInput.value = '';
      this.renderFeedback();
      if (on) this.feedbackInput.focus();
    }});
    this.feedbackEl = this.feedbackSection.root;
    this.feedbackInput = el('textarea', 'h3ct-text');
    this.feedbackInput.rows = 2;
    this.feedbackInput.placeholder = 'Make subject 1 kneel after stubbing his toe…';
    this.feedbackInput.setAttribute('aria-label', 'Story feedback');
    this.feedbackInput.addEventListener('input', () => this.renderFeedback());
    this.editMessage = el('div', 'h3ct-hint');
    this.feedbackButton = button('Apply feedback', 'Keep the existing story while incorporating this suggestion',
      () => this.editStory({kind: 'feedback', text: this.feedbackInput.value, box: this.box()?.id, updateCast: true, advanced: this.isPromptAdvanced()}));
    this.feedbackSection.body.append(this.feedbackInput, this.feedbackButton, this.editMessage);

    const lane = this.laneEl = el('div', 'h3ct-lane');
    this.rulerEl = el('div', 'h3ct-ruler');
    this.rulerEl.title = 'Click or drag to move the playhead: the video so far, or the full video, plays from there';
    this.rulerHead = el('div', 'h3ct-ruler-head', '24 fps');
    this.rulerHead.hidden = true;
    this.rulerBody = el('div', 'h3ct-ruler-body');
    this.rulerEl.append(this.rulerHead, this.rulerBody);
    this.rulerEl.addEventListener('pointerdown', (event) => this.scrubStart(event));
    this.trackEl = el('div', 'h3ct-track');
    // Unified playhead overlay attached to laneEl, spanning ruler, track/trackEditor, stack, and audio lanes.
    this.playheadFrame = null;
    this.playheadOverlay = el('div', 'h3ct-playhead-overlay');
    this.playheadOverlay.hidden = true;
    this.playheadEl = el('div', 'h3ct-playhead');
    this.playheadEl.hidden = true;
    this.playheadHandleEl = el('div', 'h3ct-playhead-handle');
    this.playheadHandleEl.title = 'Drag or use Arrow keys to scrub playhead';
    this.playheadHandleEl.addEventListener('pointerdown', (event) => this.scrubStart(event));
    attachAccessibleSlider(this.playheadHandleEl, {
      handleKey: 'timeline-playhead',
      label: 'Timeline playhead',
      hintKind: 'playhead',
      getMin: () => 0,
      getMax: () => Math.max(0, Math.round(this.span ?? this.defaultSpan())),
      getValue: () => Math.max(0, Math.round(this.playheadFrame ?? 0)),
      step: 1,
      coarseStep: model.FPS,
      formatValue: (v, _min, max) => formatTimecode(v, max, model.FPS),
      onChange: (next) => this.seekPlayheadTo(next),
    });
    this.playheadEl.append(this.playheadHandleEl);
    this.playheadOverlay.append(this.playheadEl);
    this.playheads = [this.playheadEl];
    this.trackEl.addEventListener('pointerdown', (event) => this.drawStart(event));
    this.trackEl.addEventListener('dragover', (event) => {
      if (this.readOnly.length || this.importingVideos) return;
      const isPoolDrag = hasMediaPoolDrag(event.dataTransfer);
      if (!isPoolDrag && (typeof this.host.importVideo !== 'function' || !hasVideoDragFiles(event.dataTransfer))) return;
      event.preventDefault();
      if (event.dataTransfer) event.dataTransfer.dropEffect = 'copy';
      this.trackEl.classList.add('h3ct-drop-over');
    });
    this.trackEl.addEventListener('dragleave', (event) => {
      if (event.target === this.trackEl || !this.trackEl.contains(event.relatedTarget)) {
        this.trackEl.classList.remove('h3ct-drop-over');
      }
    });
    this.trackEl.addEventListener('drop', (event) => {
      this.trackEl.classList.remove('h3ct-drop-over');
      if (event._h3cVideoDropHandled) return;
      if (this.readOnly.length || this.importingVideos) return;
      const poolAsset = parseMediaPoolDrag(event.dataTransfer);
      if (poolAsset) {
        event._h3cVideoDropHandled = true;
        event.preventDefault();
        event.stopPropagation();
        const res = insertMediaPoolAsset(poolAsset, {
          editor: this,
          state: this.state,
          host: this.host,
          playheadFrame: this.playheadFrame,
        });
        if (!res.ok && res.error) {
          this.host?.showToast?.(res.error);
        } else if (res.mismatch) {
          this.host?.showToast?.(`${res.mismatch.name} (${res.mismatch.clipW}×${res.mismatch.clipH}) differs from timeline ${res.mismatch.tlW}×${res.mismatch.tlH}.`);
        }
        return;
      }
      if (typeof this.host.importVideo !== 'function') return;
      const videoFiles = Array.from(event.dataTransfer?.files ?? []).filter(isVideoFile);
      if (!videoFiles.length) return;
      event._h3cVideoDropHandled = true;
      event.preventDefault();
      event.stopPropagation();
      this.importVideoFiles(videoFiles);
    });
    this.stillsEl = el('div', 'h3ct-stills');
    this.stillsHead = el('div', 'h3ct-stills-head');
    this.stillsHead.title = 'Stills & shots';
    this.stillsHead.append(icon('stills'), el('span', 'h3ci-sr', 'Stills'));
    this.stillsHead.hidden = true;
    this.stillsBody = el('div', 'h3ct-stills-body');
    this.stillsEl.append(this.stillsHead, this.stillsBody);
    // The selected clip's videos, one row each, when it has several.
    this.stackEl = el('div', 'h3ct-stack');
    this.stackEl.hidden = true;
    this.stackCollapsed = false;
    this.audioLanes = new AudioLanes(this);
    this.trackEditor = new TrackEditor(this);
    this.dialogue = new DialoguePanel(this);
    this.chain = new ChainSettings(this);
    lane.append(this.stillsEl, this.rulerEl, this.trackEl, this.trackEditor.root, this.stackEl, this.audioLanes.root, this.audioLanes.settings,
      this.dialogue.root, this.playheadOverlay);
    this.hintEl = el('p', 'h3ct-hint');
    this.readOnlyEl = el('p', 'h3ct-hint problem');
    this.readOnlyEl.hidden = true;
    this.seamBannerEl = el('div', 'h3ct-seam-banner');
    this.seamBannerEl.setAttribute('role', 'status');
    this.seamBannerEl.hidden = true;
    this.touchPan = false;

    this.panelEl = el('div', 'h3ct-panel');
    const panelHead = this._panelHeadEl = el('div', 'h3ct-panelhead');
    this.titleEl = el('span', 'h3ct-title');
    this.trackLockBadge = el('span', 'h3ct-lock-badge');
    this.trackLockBadge.dataset.trackLockBadge = '1';
    this.trackLockBadge.hidden = true;
    this.leftButton = button('◀', 'Move the clip earlier', () => this.move(-1));
    this.rightButton = button('▶', 'Move the clip later', () => this.move(1));
    this.duplicateButton = button('Duplicate', 'Copy the clip after itself, with a new seed', () => this.duplicate());
    this.deleteButton = button('Delete', 'Delete the clip', () => this.remove());
    this.countInput = el('select', 'h3ct-select h3ctk-count');
    for (let n = 1; n <= MAX_TAKES; n += 1) {
      const choice = el('option', null, `${n}×`);
      choice.value = String(n);
      this.countInput.append(choice);
    }
    this.countInput.value = '1';
    this.countInput.setAttribute('aria-label', 'Takes');
    this.countInput.title = `Takes — How many takes to render (1–${MAX_TAKES}); fixed seed stays on take 1 and extra takes get unique random seeds`;
    const onCountChange = () => {
      setIconLabel(this.boxRenderButton, this.generateLabel());
    };
    this.countInput.addEventListener('change', onCountChange);
    this.countInput.addEventListener('input', onCountChange);
    this.takesField = el('label', 'h3ct-field h3ctk-takes');
    this.takesField.title = 'Takes';
    this.takesField.append(el('span', 'h3ct-label h3ci-sr', 'Takes'), this.countInput);
    const runGenerate = async (rebuild) => {
      const outcome = await this.queueBox(this.takeCount(), {rebuild});
      if (outcome.queued === outcome.requested) this.countInput.value = '1';
      else if (outcome.queued > 0 && outcome.retryable) this.countInput.value = String(outcome.remaining);
      this.renderPanelInfo();
    };
    // Ctrl or ⌘ with Generate gives the clip a new ending, even when the next clip continues the one it has.
    this.boxRenderButton = button('Generate clip', '', (event) => runGenerate(!!(event.ctrlKey || event.metaKey)), 'h3ct-primary');
    this.boxRebuildButton = button('Rebuild ending', '', () => runGenerate(true), 'h3ct-rebuild');
    this.boxRebuildButton.hidden = true;
    const render = el('span', 'h3ctk-render h3ct-generate-pill');
    render.append(this.takesField, this.boxRenderButton, this.boxRebuildButton);
    this.playJoinButton = button('Play join', 'Play across the join into this clip in the Studio viewer', () => {
      const region = this.joinPreviewRegion();
      if (!region) return;
      (this.clipActions.isConnected ? this.clipActions : this.trackEl).dispatchEvent(
        new CustomEvent('h3c-play-region', {bubbles: true, detail: region}));
    });
    decorateIcon(this.playJoinButton, 'play', 'Play join', {text: true});
    this.playJoinButton.hidden = true;
    this.clipActions = el('div', 'h3ct-clip-actions');
    const actions = el('div', 'h3ct-row');
    actions.append(this.playJoinButton, this.leftButton, this.rightButton, this.duplicateButton, this.deleteButton);
    this.clipActions.append(actions);
    panelHead.append(this.titleEl, this.trackLockBadge, el('span', 'h3ct-grow'), this.clipActions, render);
    this.panelTabsEl = el('div', 'h3ct-panel-tabs');
    this.panelTabsEl.setAttribute('role', 'tablist');
    this.tabButtons = {};
    this.tabPanels = {};
    for (const [key, label] of [['prompt', 'Clip'], ['box', 'Continuity'], ['color', 'Color'], ['takes', 'Takes'], ['still', 'Still shots']]) {
      const tab = button(label, `${label} settings`, () => {
        this.setTab(key);
      });
      tab.setAttribute('role', 'tab');
      tab.id = `h3ct-tab-${key}-${this.instanceId}`;
      this.tabButtons[key] = tab;
      decorateIcon(tab,{prompt:'prompt',box:'settings',color:'color',takes:'takes',still:'shots'}[key],label,{text:true});
      tab.addEventListener('keydown',event=>{
        if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;
        const keys=['prompt','box','color','takes','still'].filter((k)=>this.tabButtons[k]&&!this.tabButtons[k].hidden&&!this.tabButtons[k].disabled);
        if(!keys.length)return;
        event.preventDefault();
        const at=keys.indexOf(key),base=at>=0?at:0;
        const next=event.key==='Home'?0:event.key==='End'?keys.length-1:(base+(event.key==='ArrowRight'?1:-1)+keys.length)%keys.length;
        this.tabButtons[keys[next]].click();this.tabButtons[keys[next]].focus();
      });
      this.panelTabsEl.append(tab);
      const panel = el('div', 'h3ct-tabpanel');
      panel.setAttribute('role', 'tabpanel');
      panel.setAttribute('aria-labelledby', tab.id);
      panel.id = `h3ct-panel-${key}-${this.instanceId}`;
      tab.setAttribute('aria-controls', panel.id);
      this.tabPanels[key] = panel;
    }
    // Keep legacy reference DOM IDs and a programmatic button for old navigation.
    this.tabPanels.references = el('div', 'h3ct-tabpanel');
    this.tabPanels.references.id = `h3ct-panel-references-${this.instanceId}`;
    this.tabButtons.references = button('References', 'References used by this clip', () => this.setTab('references'));
    this.tabButtons.references.id = `h3ct-tab-references-${this.instanceId}`;
    this.tabButtons.references.hidden = true;
    this.tabPanels.references.setAttribute('aria-labelledby', this.tabButtons.references.id);
    this.promptEl = el('textarea', 'h3ct-text');
    this.promptEl.rows = 4;
    this.promptEl.setAttribute('aria-label', 'Clip prompt (raw text)');
    this.promptEl.placeholder = 'What happens in this clip. Mention references as @image1 or @audio1.';
    this.promptEl.addEventListener('input', () => {
      if (this.video()?.prompt_spec) return;
      if (!this.guardTrackLock(this.selected)) {
        this.promptEl.value = this.video()?.prompt ?? '';
        return;
      }
      this.video().prompt = this.promptEl.value;
      this.sectionsButton.disabled = false;
      this.typed();
    });
    this.promptEl.addEventListener('focus', () => { this.activePromptEl = this.promptEl; });
    const promptTabs = el('div', 'h3ct-prompt-tabs');
    this.sectionsButton = button('Sections', 'Sections — Edit optional subjects, shots and sound fields', () => {
      if(this.promptDraftsReady?.()===false)return;
      const vid = this.video()?.id;
      if (vid) this._structuredOptIn.add(vid);
      this.rawPrompt = false;
      this.renderPrompt();
    });
    this.rawButton = button('Raw text', 'Raw text — Edit the complete H3 prompt', () => {
      if(this.promptDraftsReady?.()===false)return;
      const vid = this.video()?.id;
      if (vid) this._structuredOptIn.delete(vid);
      this.rawPrompt = true;
      this.renderPrompt();
    });
    this.structurePromptButton = button('Structure prompt', 'Switch to structured Sections mode with subjects, shots, camera, and sound fields', () => {
      if (this.promptDraftsReady?.() === false) return;
      const vid = this.video()?.id;
      if (vid) this._structuredOptIn.add(vid);
      this.rawPrompt = false;
      this.renderPrompt();
    }, 'h3ct-structure-btn');
    decorateIcon(this.sectionsButton, 'sections', 'Sections');
    decorateIcon(this.rawButton, 'rawText', 'Raw text');
    this.sectionsButton.title = 'Sections — Edit optional subjects, shots and sound fields';
    this.rawButton.title = 'Raw text — Edit the complete H3 prompt';
    const promptMode = this.promptModeEl = el('div', 'h3ct-prompt-mode');
    promptMode.setAttribute('role', 'group');
    promptMode.setAttribute('aria-label', 'Clip prompt view');
    promptMode.append(this.sectionsButton, this.rawButton);
    promptTabs.append(el('span', 'h3ct-label', 'Clip prompt'), this.structurePromptButton, promptMode);
    this.promptPresetsBar = new PromptPresetsBar(this);
    this.promptRefsEl = el('div', 'h3cp-strip');
    this.promptRefsEl.setAttribute('aria-label', 'References in this prompt');
    this.structureEl = el('div', 'h3ct-structure');
    this.previewsEl = el('div', 'h3ct-previews');
    this.platesEl = el('div', 'h3ct-plates');
    this.referenceOverviewEl = el('div');
    this.platesDetails = el('details');
    this.platesDetails.append(el('summary', null, 'Appearance plates (accepted)'), this.platesEl);
    this.structureEl.addEventListener('scroll', () => this.card.hide());
    this.chipsEl = el('div', 'h3ct-chips');
    this.modeEl = el('div', 'h3ct-mode');
    this.promptProblemEl = el('div', 'h3ct-hint problem');
    this.dialogueSelect = el('select', 'h3ct-select');
    this.dialogueSelect.append(option('cues', 'From the cues'), option('manual', 'Typed in the prompt'));
    this.dialogueSelect.addEventListener('change', () => {
      if (this.readOnly.length || !this.guardTrackLock(this.selected)) {
        this.renderPanel();
        return;
      }
      const layer = this.pickedLayer();
      if (layer) layer.dialogue = this.dialogueSelect.value === 'manual' ? 'manual' : 'cues';
      else model.setBoxDialogue(this.state, this.selected, this.dialogueSelect.value);
      this.commit();
    });
    this.dialogueField = field('Dialogue', this.dialogueSelect);
    this.dialogueField.title = "From the cues: the recording's cues in this clip's window become its <d> lines, at their "
      + 'own times. Typed in the prompt: the clip keeps your own <d> lines and leaves the cues out';
    this.firstPicker = el('div', 'h3cp-picker');
    this.lastPicker = el('div', 'h3cp-picker');
    this.cutInput = el('input');
    this.cutInput.type = 'checkbox';
    this.cutInput.addEventListener('change', () => {
      if (this.readOnly.length || !this.guardTrackLock(this.selected)) {
        this.renderPanel();
        return;
      }
      model.setCut(this.state, this.selected, this.cutInput.checked, this.host.context());
      this.commit();
    });
    this.sceneInput = el('input');
    this.sceneInput.type = 'checkbox';
    this.sceneInput.addEventListener('change', () => {
      if (this.readOnly.length || !this.guardTrackLock(this.selected)) {
        this.renderPanel();
        return;
      }
      if (this.sceneInput.checked) this.box().new_scene = true;
      else delete this.box().new_scene;
      this.commit();
    });
    this.refmodFramesInput = el('input');
    this.refmodFramesInput.type = 'checkbox';
    this.refmodFramesInput.setAttribute('aria-label', FLF_REFMODS_COPY.label);
    this.refmodFramesInput.addEventListener('change', () => {
      if (this.readOnly.length || !this.guardTrackLock(this.selected)) {
        this.renderPanel();
        return;
      }
      this.setFlfRefmods(this.refmodFramesInput.checked);
    });
    this.refmodFramesField = field(FLF_REFMODS_COPY.label, this.refmodFramesInput);
    this.refmodFramesField.title = FLF_REFMODS_COPY.fieldTooltip;
    this.exactInput = el('input');
    this.exactInput.type = 'checkbox';
    this.exactInput.addEventListener('change', () => {
      if (this.readOnly.length || !this.guardTrackLock(this.selected)) {
        this.renderPanel();
        return;
      }
      const controls = model.clipControlState(this.state, this.selected, {
        readOnly: this.readOnly,
        context: this.host.context(),
      });
      if (controls.exact.disabled) return;
      model.setExact(this.state, this.selected, this.exactInput.checked, this.host.context());
      this.commit();
    });
    this.framesInput = el('input', 'h3ct-number');
    this.framesInput.type = 'number';
    this.framesInput.min = '1';
    this.framesInput.step = '1';
    this.framesInput.dataset.h3cUndoWhenCommitted = '1';
    this.framesInput.addEventListener('change', () => {
      if (this.readOnly.length || !this.guardTrackLock(this.selected)) {
        this.renderPanel();
        return;
      }
      const controls = model.clipControlState(this.state, this.selected, {
        readOnly: this.readOnly,
        context: this.host.context(),
      });
      if (controls.frames.disabled) return;
      model.setFrames(this.state, this.selected, this.framesInput.value, this.host.context());
      this.commit();
      this.framesInput.dataset.h3cCommittedValue = this.framesInput.value;
    });
    this.seedInput = el('input', 'h3ct-number');
    this.seedInput.type = 'text';
    this.seedInput.inputMode = 'numeric';
    this.seedInput.setAttribute('aria-label', 'Clip seed');
    this.seedInput.placeholder = 'auto';
    this.seedInput.addEventListener('change', () => {
      if (this.readOnly.length || !this.guardTrackLock(this.selected)) {
        this.renderPanel();
        return;
      }
      const parsed = model.parseState(`{"boxes":[{"seed":${JSON.stringify(this.seedInput.value)}}]}`).boxes[0].seed;
      if (this.seedInput.value && parsed === undefined) {
        this.seedInput.setCustomValidity('Use an unsigned 64-bit integer.');
        this.renderPanelInfo();
        this.renderHead();
        if (this.seedInput.isConnected) this.seedInput.reportValidity();
        return;
      }
      this.seedInput.setCustomValidity('');
      this.video().seed = parsed;
      this.commit();
    });
    this.seedMode = el('select', 'h3ct-select');
    this.seedMode.setAttribute('aria-label', 'Clip seed mode');
    this.seedMode.append(option('fixed', 'Fixed'), option('randomize', 'Randomize'));
    this.seedMode.addEventListener('change', () => {
      if (this.readOnly.length || !this.guardTrackLock(this.selected)) {
        this.renderPanel();
        return;
      }
      if (this.seedMode.value === 'randomize') this.box().seed_mode = 'randomize';
      else delete this.box().seed_mode;
      this.commit();
    });
    const roll = this.rollSeedButton = decorateIcon(button('', '', () => {
      if (this.readOnly.length || !this.guardTrackLock(this.selected)) return;
      this.video().seed = model.newSeed();
      this.commit();
    }), 'shuffle', 'Choose a new seed for the next render');
    const upload = (end) => button('Upload…', `Upload a picture into the Timeline and make it this clip’s ${end} frame`,
      () => this.uploadFrame(end));
    this.uploadNote = el('p', 'h3ct-hint h3cq-note');
    this.uploadNote.setAttribute('role', 'status');
    this.uploadNote.hidden = true;
    this.firstNote = el('p', 'h3ct-hint'); this.lastNote = el('p', 'h3ct-hint');
    this.firstNote.hidden = this.lastNote.hidden = true;
    this.firstField = group('First frame', this.firstPicker, this.firstNote, upload('first'));
    this.cutField = field('Cut', this.cutInput);
    this.cutField.title = 'Start a new shot. Visual memory supplies the preceding video as context while the new shot starts immediately';
    this.sceneField = field('New scene', this.sceneInput);
    this.sceneField.title = 'This cut moves to another place or time. The preceding video supplies history; the new prompt defines the setting';
    this.joinSelect = el('select', 'h3ct-select');
    this.joinSelect.setAttribute('aria-label', 'How this clip joins the clip before');
    this.joinSelect.append(...model.JOINS.map((kind) => option(kind, JOIN_LABELS[kind])));
    // The Join switch is the Continue choice: on, the select offers only the joins that change something.
    this.joinSelect.options[0].hidden = true;
    this.joinNote = el('input', 'h3ct-note');
    this.joinNote.type = 'text';
    this.joinNote.placeholder = 'Note (optional)';
    this.joinNote.setAttribute('aria-label', 'Join note');
    const join = () => {
      if (this.readOnly.length || !this.guardTrackLock(this.selected)) {
        this.renderPanel();
        return;
      }
      model.setJoin(this.state, this.selected, this.joinSelect.value, this.joinNote.value, this.host.context());
      this.commit();
    };
    this.joinSelect.addEventListener('change', join);
    this.joinNote.addEventListener('change', join);
    this.joinField = el('div', 'h3ct-field');
    this.joinField.title = 'How this clip follows the one before: Continue and Transition carry its last frames, and a '
      + 'transition stages a move; Cut starts a new shot of the same scene; New scene moves to another place or time';
    this.joinField.append(el('span', 'h3ct-label', 'Join'), this.joinSelect, this.joinNote);
    this.exactField = field('Exact length', this.exactInput);
    this.exactField.title = 'Play exactly the frames you set. H3 generates the next length on its frame grid, '
      + 'and the frames after yours are dropped';
    this.framesField = field('Frames', this.framesInput);
    this.framesField.title = 'The frames this clip plays';
    this.bridges = new BridgePanel(this);
    this.cutTransitions = new CutTransitionPanel(this);
    this.takes = new TakesPanel(this);
    const disclosure = (title, ...roots) => {
      const details = el('details', 'h3ct-settings-section');
      details.append(el('summary', null, title), ...roots);
      return details;
    };
    const section = (title, onToggle, ...roots) => {
      const block = new SwitchSection(title, {
        onToggle: (on) => {
          if (this.readOnly.length || !this.guardTrackLock(this.selected)) {
            this.renderPanel();
            return;
          }
          onToggle(on);
        },
      });
      block.body.append(...roots);
      return block;
    };
    const frames = el('div', 'h3ct-row');
    this.lastUploadButton = upload('last');
    this.lastField = group('Last frame', this.lastPicker, this.lastNote, this.lastUploadButton);
    imageDrop(this.firstField, file => this.dropGuide(file, 'first'));
    imageDrop(this.lastField, file => {
      const blocked = !this.pickedLayer() ? this.disabledLastMessage(this.selected) : '';
      if (blocked) {
        this.frameImages.note(blocked);
        return;
      }
      this.dropGuide(file, 'last');
    });
    frames.append(this.firstField, this.lastField);
    const joins = el('div', 'h3ct-row'); joins.append(this.sceneField, this.joinField);
    this.frameSettings = section('First & last frame', (on) => this.toggleFrames(on), frames);
    this.joinSettings = section('Cut', (on) => {
      if (this.state.bible) model.setJoin(this.state, this.selected, on ? 'cut' : 'continue', '', this.host.context());
      else model.setCut(this.state, this.selected, on, this.host.context());
      this.commit();
    }, joins);
    this.lengthGridBadge = el('span', 'h3ct-grid-badge');
    this.extendCard = el('div', 'h3ct-extend-card');
    this.extendCard.hidden = true;
    const extendHeadRow = el('div', 'h3ct-extend-head');
    extendHeadRow.append(el('span', 'h3ct-extend-title', 'Generative Extend'));
    this.extendStatusBtn = el('button', 'h3ct-extend-status');
    this.extendStatusBtn.type = 'button';
    this.extendStatusBtn.hidden = true;
    this.extendStatusBtn.addEventListener('click', (event) => {
      event.stopPropagation();
      const box = this.state?.boxes?.[this.selected];
      const ge = box?.generative_extend;
      const dir = ge?.direction === 'head' ? 'head' : 'tail';
      this.openExtendDialog(this.selected, { direction: dir, anchorEl: this.extendStatusBtn });
    });
    extendHeadRow.append(this.extendStatusBtn);
    const extendActions = el('div', 'h3ct-extend-actions');
    this.extendHeadBtn = el('button', 'h3ct-extend-btn', '+Head');
    this.extendHeadBtn.type = 'button';
    this.extendHeadBtn.setAttribute('aria-haspopup', 'dialog');
    this.extendHeadBtn.addEventListener('click', (event) => {
      event.stopPropagation();
      this.openExtendDialog(this.selected, { direction: 'head', anchorEl: this.extendHeadBtn });
    });
    this.extendTailBtn = el('button', 'h3ct-extend-btn is-primary', '+Tail');
    this.extendTailBtn.type = 'button';
    this.extendTailBtn.setAttribute('aria-haspopup', 'dialog');
    this.extendTailBtn.addEventListener('click', (event) => {
      event.stopPropagation();
      this.openExtendDialog(this.selected, { direction: 'tail', anchorEl: this.extendTailBtn });
    });
    extendActions.append(this.extendHeadBtn, this.extendTailBtn);
    this.extendCard.append(extendHeadRow, extendActions);
    this.lengthSettings = section('Exact length', (on) => {
      const controls = model.clipControlState(this.state, this.selected, {
        readOnly: this.readOnly,
        context: this.host.context(),
      });
      if (controls.exact.disabled) return;
      model.setExact(this.state, this.selected, on, this.host.context());
      this.commit();
    }, this.framesField, this.lengthGridBadge);

    this.retimeSpeedSelect = el('select', 'h3ct-select');
    this.retimeSpeedSelect.setAttribute('aria-label', 'Clip speed preset');
    for (const preset of model.CLIP_SPEED_PRESETS) {
      const opt = el('option', null, `${preset}×`);
      opt.value = String(preset);
      this.retimeSpeedSelect.append(opt);
    }
    const customOpt = el('option', null, 'Custom');
    customOpt.value = 'custom';
    this.retimeSpeedSelect.append(customOpt);
    this.retimeSpeedInput = el('input', 'h3ct-number');
    this.retimeSpeedInput.type = 'number';
    this.retimeSpeedInput.min = String(model.MIN_CLIP_SPEED);
    this.retimeSpeedInput.max = String(model.MAX_CLIP_SPEED);
    this.retimeSpeedInput.step = '0.05';
    this.retimeSpeedInput.setAttribute('aria-label', 'Clip speed multiplier');
    this.retimeSpeedInput.title = 'Constant clip speed (0.25× to 4×). Separate from preview transport shuttling.';
    this.retimeReverseInput = el('input');
    this.retimeReverseInput.type = 'checkbox';
    this.retimeReverseInput.setAttribute('aria-label', 'Reverse clip playback');
    const retimeReverseLabel = el('label', 'h3ct-retime-check');
    retimeReverseLabel.title = CLIP_RETIME_COPY.reverseTooltip;
    retimeReverseLabel.append(this.retimeReverseInput, el('span', null, 'Reverse'));
    this.retimePitchInput = el('input');
    this.retimePitchInput.type = 'checkbox';
    this.retimePitchInput.checked = true;
    const retimePitchLabel = el('label', 'h3ct-retime-check');
    retimePitchLabel.title = CLIP_RETIME_COPY.preservePitchTooltip;
    retimePitchLabel.append(this.retimePitchInput, el('span', null, 'Preserve pitch'));
    bindLabeledControl({
      label: retimePitchLabel,
      control: this.retimePitchInput,
      description: retimePitchLabel.title,
    });
    const applyClipRetime = (patch) => applyClipRetimeEdit({ editor: this, patch });
    const commitCompactCustomSpeed = () => commitCustomSpeedInput({
      input: this.retimeSpeedInput,
      resolveClip: () => ({ curState: this.state, curIdx: this.selected, curBox: this.box() }),
      applyRetime: applyClipRetime,
    });
    this.retimeSpeedSelect.addEventListener('change', () => {
      if (this.retimeSpeedSelect.value === 'custom') {
        this.retimeSpeedInput.focus?.();
        return;
      }
      applyClipRetime({ speed: Number(this.retimeSpeedSelect.value) });
    });
    this.retimeSpeedInput.addEventListener('change', commitCompactCustomSpeed);
    this.retimeSpeedInput.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') {
        event.preventDefault();
        event.stopPropagation();
        commitCompactCustomSpeed();
      }
    });
    this.retimeReverseInput.addEventListener('change', () => {
      applyClipRetime({ reverse: this.retimeReverseInput.checked });
    });
    this.retimePitchInput.addEventListener('change', () => {
      applyClipRetime({ audio_pitch_preserve: this.retimePitchInput.checked });
    });
    const retimeSpeedRow = el('div', 'h3ct-retime-speed-row');
    retimeSpeedRow.append(this.retimeSpeedSelect, this.retimeSpeedInput);
    const retimeChecksRow = el('div', 'h3ct-retime-checks');
    retimeChecksRow.append(retimeReverseLabel, retimePitchLabel);
    const retimeBody = el('div', 'h3ct-retime-body');
    retimeBody.append(field('Speed', retimeSpeedRow), retimeChecksRow);
    this._retimeOptIn = new Set();
    this.retimeSettings = section('Speed & reverse', (on) => {
      const box = this.box();
      if (!box) return;
      if (!on) {
        if (this.readOnly.length || box.freeze || this.promptDraftsReady?.() === false) {
          this.renderPanel();
          return;
        }
        this._retimeOptIn.delete(box.id);
        applyClipRetime({ reset: true });
      } else {
        this._retimeOptIn.add(box.id);
        this.retimeSettings.set(true, {
          disabled: false,
          state: model.isClipRetimed(box) ? model.formatRetimeBadge(box) : '1×',
        });
        this.retimeSpeedSelect.focus?.();
      }
    }, retimeBody);
    this.retimeSettings.root.dataset.retimeSection = '1';
    this.retimeSettings.titleEl.title = 'Non-destructive constant speed (0.25×–4×) and reverse on CPU without re-running H3.';
    this.seedSettings = section('Fixed seed', (on) => {
      if (on) { delete this.box().seed_mode; this.video().seed = 42; }
      else this.box().seed_mode = 'randomize';
      this.commit();
    }, field('Seed', this.seedInput, roll));
    this.bridgeDetails = section('Bridge', (on) => this.toggleBridge(on), this.bridges.root);
    this.bridgeDetails.titleEl.title = 'New frames across the cut';
    this.cutTransitionDetails = section('Cut transition', (on) => this.toggleCutTransition(on), this.cutTransitions.root);
    this.cutTransitionDetails.titleEl.title = 'Deterministic CPU visual transitions and J/L audio split edits';
    this.videoPickerEl = el('div', 'h3ct-video-picker');
    this.videoPickerEl.setAttribute('role', 'group');
    this.videoPickerEl.setAttribute('aria-label', 'Video to edit');
    this.videoPickerEl.hidden = true;
    this.videosBody = el('div', 'h3ct-videos');
    this.switchBody = el('div', 'h3ct-switch');
    this.switchGroup = el('div');
    this.switchGroup.append(el('p', 'h3sw-subhead', 'Switch'), this.switchBody);
    this.videosGroup = section('Multiple videos', (on) => this.toggleVideos(on), this.videosBody, this.switchGroup);
    this.videoSettings = el('div', 'h3ct-video-settings');
    this.videoSettings.append(this.videosGroup.root);
    this.layerShotsNote = el('p', 'h3ct-hint');
    this.layerTakesNote = el('p', 'h3ct-hint');
    this.promptMarks = new MentionLayer(this.promptEl, this.mentionHooks());
    this.rawPromptEl = el('div', 'h3ct-raw-prompt');
    this.rawPromptEl.append(this.promptMarks.root);

    const shared = this.sharedRoot = el('div', 'h3ct-shared');
    this.sharedEl = el('textarea', 'h3ct-text');
    this.sharedEl.rows = 2;
    this.sharedEl.placeholder = 'Added before every clip’s prompt: style, place, who @image1 is…';
    this.sharedEl.setAttribute('aria-label', 'Shared prompt');
    this.sharedEl.addEventListener('input', () => {
      this.state.prompt = this.sharedEl.value;
      this.typed();
    });
    this.sharedMarks = new MentionLayer(this.sharedEl, this.mentionHooks());
    shared.append(el('span', 'h3ct-label', 'Shared prompt'), this.sharedMarks.root);

    this._reviseBoxesByClip = new Map();
    this._reviseOverlayClipId = null;
    this._reviseMediaMode = 'auto';
    this._reviseDefaultMediaMode = 'auto';
    this._reviseMediaModeUserSet = false;
    this._reviseDefaultMediaRoute = null;
    this._reviseLastMediaRoute = null;

    this.reviseDetails = el('details', 'h3ct-revise-details');
    this.reviseSummary = el('summary', null, 'Revise clip with AI');
    this.reviseBoxesBarEl = el('div', 'h3ct-revise-boxes-bar');
    this.reviseDrawBoxesBtn = button(
      'Draw boxes on Stage',
      'Draw numbered Change/Keep bounding boxes over the rendered clip on Stage',
      () => this.toggleReviseBoxesOverlay(),
    );
    this.reviseDrawBoxesBtn.setAttribute('aria-pressed', 'false');
    this.reviseBoxesBadgeEl = el('span', 'h3ct-revise-boxes-badge', '');
    this.reviseBoxesBadgeEl.hidden = true;
    this.reviseClearBoxesBtn = button('Clear', 'Clear drawn visual boxes for this clip', () => {
      const box = this.box();
      if (box) this.clearReviseBoxes(box.id);
    });
    this.reviseClearBoxesBtn.hidden = true;
    const reviseVisionWrap = el('label', 'h3ct-revise-vision');
    this.reviseMediaModeSelect = el('select', 'h3ct-select');
    this.reviseMediaModeSelect.setAttribute('aria-label', 'Vision input');
    for (const [value, label] of REVISE_MEDIA_MODES) {
      const opt = el('option', null, label);
      opt.value = value;
      this.reviseMediaModeSelect.append(opt);
    }
    this.reviseMediaModeSelect.value = this._reviseMediaMode;
    this.reviseMediaModeSelect.addEventListener('change', () => {
      this._reviseMediaMode = this.reviseMediaModeSelect.value;
      this._reviseMediaModeUserSet = true;
      this._reviseLastMediaRoute = null;
      this.renderReviseBoxes();
    });
    reviseVisionWrap.append(el('span', null, 'Vision input'), this.reviseMediaModeSelect);
    this.reviseBoxesBarEl.append(
      this.reviseDrawBoxesBtn,
      this.reviseBoxesBadgeEl,
      this.reviseClearBoxesBtn,
      reviseVisionWrap,
    );
    this.reviseMediaRouteEl = el('p', 'h3ct-revise-route', '');
    this.reviseMediaRouteEl.hidden = true;
    this.reviseBoxChipsEl = el('div', 'h3ct-revise-box-chips');
    this.reviseBoxChipsEl.hidden = true;

    this.reviseInput = el('input', 'h3ct-revise-input');
    this.reviseInput.type = 'text';
    this.reviseInput.placeholder = 'e.g. make her angry, switch to night rain';
    this.reviseInput.setAttribute('aria-label', 'Revision instruction');
    this.reviseCastCheckbox = el('input');
    this.reviseCastCheckbox.type = 'checkbox';
    this.reviseCastCheckbox.checked = true;
    const reviseCastLabel = el('label', 'h3ct-revise-check');
    reviseCastLabel.append(this.reviseCastCheckbox, el('span', null, 'Allow AI to create/update Cast'));
    this.revisePremiseCheckbox = el('input');
    this.revisePremiseCheckbox.type = 'checkbox';
    const revisePremiseLabel = el('label', 'h3ct-revise-check');
    revisePremiseLabel.append(this.revisePremiseCheckbox, el('span', null, 'Also update story premise'));
    const applyRevision = () => {
      const box = this.box();
      if (!box || this.readOnly.length) return;
      const instruction = this.reviseInput.value.trim();
      const visualBoxes = this.getReviseBoxes(box.id);
      const hasBoxNote = visualBoxes.some((b) => String(b?.note ?? '').trim().length > 0);
      if (!instruction && !hasBoxNote) {
        this.reviseInput.focus?.();
        return;
      }
      this.panelEl.dispatchEvent(new CustomEvent('h3c-story-action', {
        bubbles: true,
        detail: {
          action: 'revise',
          boxId: box.id,
          index: this.selected,
          instruction,
          ...(visualBoxes.length ? { visualBoxes: structuredClone(visualBoxes), chunkMediaMode: this._reviseMediaMode } : {}),
          updatePremise: !!this.revisePremiseCheckbox.checked,
          updateCast: !!this.reviseCastCheckbox.checked,
          advanced: this.isPromptAdvanced(box),
          onDone: (res) => {
            this.reviseInput.value = '';
            if (res?.media_route) {
              this._reviseLastMediaRoute = res.media_route;
              this.renderReviseBoxes();
            }
          },
        },
      }));
    };
    this.reviseInput.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') {
        event.preventDefault();
        event.stopPropagation();
        applyRevision();
      }
    });
    this.reviseApplyBtn = button('Apply change', 'Rewrite this clip in place using your instruction (full Undo)', applyRevision, 'h3ct-primary');
    const reviseChecks = el('div', 'h3ct-revise-checks');
    reviseChecks.append(reviseCastLabel, revisePremiseLabel);
    const reviseRow = el('div', 'h3ct-revise-row');
    reviseRow.append(reviseChecks, this.reviseApplyBtn);
    const reviseBody = el('div', 'h3ct-revise-body');
    reviseBody.append(
      this.reviseBoxesBarEl,
      this.reviseMediaRouteEl,
      this.reviseBoxChipsEl,
      this.reviseInput,
      reviseRow,
    );
    this.reviseDetails.append(this.reviseSummary, reviseBody);

    this.beatWrap = el('div', 'h3ct-beat-box');
    const beatHead = el('div', 'h3ct-beat-head');
    this.beatOutdatedBadge = el('span', 'h3ct-beat-outdated', 'Story changed');
    this.beatOutdatedBadge.hidden = true;
    this.beatExpandBtn = button('', 'Expand beat with AI', () => {
      const box = this.box();
      if (!box || this.readOnly.length) return;
      this.panelEl.dispatchEvent(new CustomEvent('h3c-story-action', {
        bubbles: true,
        detail: {
          action: 'expand',
          boxId: box.id,
          index: this.selected,
          updateCast: !!this.reviseCastCheckbox.checked,
          advanced: this.isPromptAdvanced(box),
        },
      }));
    }, 'h3fa-trigger h3ct-beat-expand');
    decorateIcon(this.beatExpandBtn, 'wand', 'Expand beat with AI');
    beatHead.append(el('span', 'h3ct-label', 'Story beat'), this.beatOutdatedBadge, this.beatExpandBtn);
    this.beatInput = el('textarea', 'h3ct-text h3ct-beat-input');
    this.beatInput.rows = 2;
    this.beatInput.setAttribute('aria-label', 'Clip story beat');
    this.beatInput.placeholder = 'Short beat describing what happens in this clip (editing marks downstream clips)…';
    this.beatInput.addEventListener('input', () => {
      const box = this.box();
      if (!box || this.readOnly.length || !this.guardTrackLock(box)) {
        if (box) this.beatInput.value = box.beat ?? '';
        return;
      }
      box.beat = this.beatInput.value;
      model.markDownstreamOutdated(this.state, box.id);
      this.typed();
    });
    this.beatInput.addEventListener('change', () => {
      const box = this.box();
      if (!box || this.readOnly.length || !this.guardTrackLock(box)) {
        if (box) this.beatInput.value = box.beat ?? '';
        return;
      }
      if (box.beat !== this.beatInput.value) {
        box.beat = this.beatInput.value;
        model.markDownstreamOutdated(this.state, box.id);
      }
      this.commit(false);
    });
    this.beatWrap.append(beatHead, this.beatInput);

    this.clipShotsEl = el('div');
    this.clipShotsEl.append(this.previewsEl, this.platesDetails);
    this.tabPanels.still.append(this.layerShotsNote, this.clipShotsEl);
    this.clipEnabledInput = el('input');
    this.clipEnabledInput.type = 'checkbox';
    this.clipEnabledInput.checked = true;
    this.clipEnabledInput.addEventListener('change', () => {
      if (this.readOnly.length || !this.setClipsDisabled([this.selected], !this.clipEnabledInput.checked)) {
        this.clipEnabledInput.checked = !model.clipDisabled(this.state?.boxes?.[this.selected]);
      }
    });
    const clipEnabledLabel = el('label', 'h3ct-clip-enable-label');
    clipEnabledLabel.append(this.clipEnabledInput, el('span', null, 'Clip enabled'));
    this.clipEnabledHint = el('span', 'h3ct-clip-enable-hint');
    this.clipEnabledRow = el('div', 'h3ct-clip-enable-row');
    this._clipEnabledBinding = bindLabeledControl({
      label: clipEnabledLabel,
      control: this.clipEnabledInput,
      description: '',
    });
    this._syncClipEnabledCopy(false);
    this.clipEnabledRow.append(clipEnabledLabel, this.clipEnabledHint);
    this.clipColorRow = el('div', 'h3ct-clip-color-row');
    this.clipColorRow.dataset.clipColorRow = '1';
    const clipColorLabel = el('span', 'h3ct-clip-color-label', 'Color label');
    const clipColorControls = el('div', 'h3ct-clip-color-controls');
    this.clipColorSwatchesEl = el('div', 'h3ct-marker-pop-colors');
    this.clipColorSwatchesEl.setAttribute('role', 'group');
    this.clipColorSwatchesEl.setAttribute('aria-label', 'Clip color label');
    this.clipColorSwatches = [];
    for (const preset of model.MARKER_COLORS) {
      const swatch = el('button', 'h3ct-marker-pop-swatch');
      swatch.type = 'button';
      swatch.dataset.clipColor = preset.color;
      swatch.title = preset.name;
      swatch.setAttribute('aria-label', preset.name);
      swatch.setAttribute('aria-pressed', 'false');
      if (typeof swatch.style?.setProperty === 'function') swatch.style.setProperty('--swatch-color', preset.color);
      else swatch.style['--swatch-color'] = preset.color;
      swatch.addEventListener('click', () => {
        if (this.readOnly.length) return;
        this.setClipsColor(this.selected, preset.color);
      });
      this.clipColorSwatches.push(swatch);
      this.clipColorSwatchesEl.append(swatch);
    }
    this.clipColorClearBtn = el('button', 'h3ct-clip-color-clear', 'Clear');
    this.clipColorClearBtn.type = 'button';
    this.clipColorClearBtn.dataset.action = 'clear-clip-color';
    this.clipColorClearBtn.title = 'Clear clip color label';
    this.clipColorClearBtn.setAttribute('aria-label', 'Clear clip color');
    this.clipColorClearBtn.addEventListener('click', () => {
      if (this.readOnly.length) return;
      this.setClipsColor(this.selected, '');
    });
    clipColorControls.append(this.clipColorSwatchesEl, this.clipColorClearBtn);
    this.clipColorRow.append(clipColorLabel, clipColorControls);
    this.coreStrip = el('section', 'h3ct-core-strip');
    this.coreStrip.dataset.settingsGroup = 'core';
    this.coreStrip.setAttribute('aria-label', 'Core clip settings');
    this.coreStrip.append(
      this.clipEnabledRow,
      this.clipColorRow,
      this.joinSettings.root,
      this.lengthSettings.root,
      this.extendCard,
      this.retimeSettings.root,
      this.seedSettings.root,
    );
    this.coreSettingsGroup = this.coreStrip;
    this.moreToolsDetails = el('details', 'h3ct-more-tools');
    this.addBeatButton = button('Story beat', 'Add a story beat note for this clip', () => {
      const box = this.box();
      if (!box || this.readOnly.length) return;
      this._beatOptIn.add(box.id);
      this.moreToolsDetails.open = false;
      this.syncStoryBeat();
      this.beatInput.focus?.();
    });
    const moreToolsBody = el('div', 'h3ct-more-tools-body');
    moreToolsBody.append(this.addBeatButton);
    this.moreToolsDetails.append(el('summary', null, '+ More tools'), moreToolsBody);
    this.tabPanels.prompt.append(this.coreStrip, this.beatWrap, promptTabs, this.promptPresetsBar.root, this.promptRefsEl, this.structureEl, this.rawPromptEl, this.reviseDetails, shared, this.moreToolsDetails);
    this.effectivePromptEl = el('details');
    this.promptReferencesDetails = disclosure('References mentioned in this clip', this.tabPanels.references);
    const flushRefsDisclosure = (forceOpen = false) => {
      if ((forceOpen || this.promptReferencesDetails.open) && this._tabDirtyState().references && this.box() && !this.expandedTimeline?.active) {
        this.renderReferenceOverview(null, { forceOpen: true });
      }
    };
    this.promptReferencesDetails.firstElementChild?.addEventListener('click', () => {
      if (!this.promptReferencesDetails.open) flushRefsDisclosure(true);
    });
    this.promptReferencesDetails.addEventListener('toggle', () => flushRefsDisclosure(false));
    this.tabPanels.references.append(this.referenceOverviewEl, this.chipsEl,
      button('Accepted appearance plates', 'Open Shots to inspect accepted plates', () => this.setTab('still')));
    this.tabPanels.prompt.append(this.promptReferencesDetails, this.effectivePromptEl);
    this.loopBody = el('div', 'h3ct-loop-body');
    this.loopSection = section('Loop to start', (on) => this.setLoopToStart(on), this.loopBody);
    this.loopSection.root.classList.add('h3ct-loop-section');
    this.loopSection.titleEl.title = 'Turn the last clip’s final frame into Clip 1’s opening frame for a seamless infinite loop.';
    this.loraChoices = null;
    this.loraLoading = false;
    this._loraLoadFailed = false;
    this._loraLoadPromise = null;
    this.loraError = '';
    this.loraRouterNotice = '';
    this._loraRowPool = [];
    this._loraErrorEl = el('p', 'h3ct-hint problem');
    this._loraErrorEl.setAttribute('role', 'alert');
    this._loraMissingEl = el('p', 'h3ct-hint problem h3ct-lora-missing-warning');
    this._loraMissingEl.setAttribute('aria-live', 'polite');
    this._loraCatalog = createContinuityWeightCatalog({
      addButtonLabel: 'Add to clip',
      onQuickAdd: (summary) => this.addClipLoraOverride(summary.installedName || summary.filename),
    });
    this._loraCatalogEl = this._loraCatalog.root;
    this._loraAddWrap = el('div', 'h3ct-lora-actions');
    this._loraAddBtn = button('+ Add LoRA', 'Add a LoRA override to this clip', () => this.addClipLoraOverride());
    this._loraAddWrap.append(this._loraAddBtn);
    this._loraRouterBanner = createLoraRouterBanner({
      onWire: () => this.wireClipLoraRouterFromUi(),
    });
    this._loraWarningEl = this._loraRouterBanner.warningEl;
    this._loraWarningCopy = this._loraRouterBanner.warningCopy;
    this._loraWarningTitle = this._loraRouterBanner.warningTitle;
    this._loraWarningDetail = this._loraRouterBanner.warningDetail;
    this._loraWireBtn = this._loraRouterBanner.wireBtn;
    this._loraUndoBadge = this._loraRouterBanner.undoBadge;
    this._loraWarningActions = this._loraRouterBanner.warningActions;
    this._loraNoticeEl = this._loraRouterBanner.noticeEl;
    this._loraStaticHint = this._loraRouterBanner.staticHintEl;
    this.loraBody = el('div', 'h3ct-lora-body');
    this.loraSection = section('Clip LoRAs', (on) => this.setClipLorasEnabled(on), this.loraBody);
    this.loraSection.root.classList.add('h3ct-lora-section');
    this.loraSection.titleEl.title = 'Apply per-clip LoRA overrides from models/loras via H3 Clip LoRA Router without affecting other clips.';
    this.refmodHint = el('p', 'h3ct-hint', FLF_REFMODS_COPY.hint);
    this.refmodProblemEl = el('p', 'h3ct-hint problem h3ct-refmod-problem');
    this.refmodProblemEl.hidden = true;
    this.refmodSection = section(FLF_REFMODS_COPY.label, (on) => this.setFlfRefmods(on), this.refmodHint);
    this.refmodSection.titleEl.title = this.refmodFramesField.title;
    this.refmodSection.root.append(this.refmodProblemEl);
    this.memoryEl = el('div');
    this.memoryDetails = section('Visual memory', (on) => {
      this.video().memory = on ? (this.state.bible ? 'cast' : 'scene') : 'off';
      this.commit();
    }, this.memoryEl);
    this.sceneMap = new SceneMapSection(this);
    this.continuitySettingsGroup = el('section', 'h3ct-settings-group');
    this.continuitySettingsGroup.dataset.settingsGroup = 'continuity';
    this.continuitySettingsGroup.append(
      el('div', 'h3ct-section-heading', 'Continuity and memory'),
      this.frameSettings.root,
      this.uploadNote,
      this.memoryDetails.root,
      this.cutTransitionDetails.root,
      this.bridgeDetails.root,
      this.loopSection.root,
    );
    this.advancedSettingsDetails = disclosure('Advanced and experimental', this.videoSettings, this.loraSection.root, this.refmodSection.root, this.sceneMap.root);
    this.advancedSettingsDetails.classList.add('h3ct-settings-advanced');
    this.advancedSettingsDetails.dataset.settingsGroup = 'advanced';
    this.tabPanels.box.append(
      this.modeEl,
      this.continuitySettingsGroup,
      this.advancedSettingsDetails,
    );
    this.castChipsEl = el('div', 'h3cc-chips');
    this.castChipsEl.setAttribute('aria-label', 'Characters, places and props in this clip');
    this.castSection = el('section', 'h3ct-cast-section');
    this.castSection.hidden = true;
    this.castSection.append(el('div', 'h3ct-section-heading', 'In this clip'), this.castChipsEl);
    this.tabPanels.prompt.prepend(this.promptProblemEl, this.castSection, this.dialogueField);
    this.checks = new CheckPanel(this);
    this.continuityDetails = new SwitchSection('Continuity check', {auto: true});
    this.continuityDetails.body.append(this.checks.root);
    this.checks.onRender = (available) => this.continuityDetails.set(available, {
      title: available ? 'Available: this clip has a rendered take' : 'Turns on when this clip has a rendered take',
      state: available ? '' : 'Render first'});
    this.clipTakesEl = el('div');
    this.takesEmpty = el('div', 'h3ct-empty-state');
    this.takesEmptyTitle = el('strong', null, 'No takes yet');
    this.takesEmptyBody = el('span', null, 'Generate this clip to make its first take. Every render is kept here so you can compare and switch.');
    this.takesEmpty.append(icon('takes'), this.takesEmptyTitle, this.takesEmptyBody);
    this.clipTakesEl.append(this.takesEmpty, this.takes.root, this.takes.bridgeRoot, this.continuityDetails.root);
    this.clipTakesEl.addEventListener('h3c-takes-listed', () => this.syncTakesEmpty());
    this.tabPanels.takes.append(this.layerTakesNote, this.clipTakesEl);
    this.colorInspector = new ColorInspector(this, { instanceId: this.instanceId });
    this.tabPanels.color.append(this.colorInspector.root);
    for(const [control,name,label] of [[this.addButton,'plus','Add clip'],[this.renderNextButton,'next','Render next'],[this.renderButton,'all','Render remaining'],[this.boxRenderButton,'play','Generate clip'],[this.boxRebuildButton,'rewrite','Rebuild ending'],[this.leftButton,'left','Move clip earlier'],[this.rightButton,'right','Move clip later'],[this.duplicateButton,'duplicate','Duplicate'],[this.deleteButton,'trash','Delete']])decorateIcon(control,name,label);
    this.importMetaEl = el('div', 'h3ct-clip-import-bar');
    this.importMetaEl.hidden = true;
    this.bulkInspector = new BulkInspector(this);
    this.bulkInspector.compactHost = this.panelEl;
    this.bulkInspector._hostEl = this.panelEl;
    this.panelEl.append(this.bulkInspector.root, panelHead, this.importMetaEl, this.videoPickerEl, this.panelTabsEl, this.tabButtons.references,
      ...['prompt', 'box', 'color', 'takes', 'still'].map(key => this.tabPanels[key]));
    this.setTab(this.activeTab, { flush: false, optIn: false });

    this.refmodsEl = el('details', 'h3ct-advanced');
    this.referencesEl = el('details', 'h3ct-advanced');
    this.pictures = new PicturesPanel(this);
    this.cast = new CastPage(this);
    this.castEl = this.cast.root;
    this.expandedTimeline = new ExpandedTimeline(this);
    this.markerPopover = null;
    this.root.append(head, this.importVideoInput, this.readOnlyEl, this.seamBannerEl, this.feedbackEl, this.referencesEl, ...(this.cast?.preparation?.root ? [this.cast.preparation.root] : []), this.pictures.root, this.refmodsEl, this.chain.root, this.castEl, this.frameImages.preparation.root, this.stillBatch.root, this.timelineIndex.compactDrawerHost, lane, this.trackEditor.footer, this.hintEl,
      this.panelEl);
    this.renderRefmods();
  }

  _tabDirtyState() {
    return this._tabDirty ?? (this._tabDirty = { prompt: true, box: true, color: true, takes: true, still: true, references: true });
  }

  _markAllTabsDirty() {
    const dirty = this._tabDirtyState();
    dirty.prompt = true;
    dirty.box = true;
    dirty.color = true;
    dirty.takes = true;
    dirty.still = true;
    dirty.references = true;
    return dirty;
  }

  _panelCache() {
    const renderIndex = model.buildAudioIndex(this.state);
    const connected = this.host.connected();
    const connectedSets = this.connectedSets(connected);
    return { connected, connectedSets, renderIndex };
  }

  flushActiveTab(cache = null) {
    const box = this.box();
    if (!box || this.expandedTimeline?.active) return false;
    const dirty = this._tabDirtyState();
    const key = this.activeTab;
    const needsTab = Boolean(dirty[key]);
    const needsRefs = key === 'prompt' && Boolean(this.promptReferencesDetails?.open) && Boolean(dirty.references);
    if (!needsTab && !needsRefs) return false;
    const panelCache = cache ?? this._panelCache();
    if (needsTab) {
      if (key === 'prompt') this.renderPromptTab(panelCache);
      else if (key === 'box') this.renderBoxTab(panelCache);
      else if (key === 'color') this.renderColorTab();
      else if (key === 'still') this.renderStillTab(panelCache);
      this.renderPanelInfo(panelCache, { dirtyOthers: false });
    } else if (needsRefs) {
      this.renderReferenceOverview(panelCache);
    }
    return needsTab;
  }

  syncInspectorTabCapabilities() {
    if (!this.tabButtons?.still) return;
    const showStill = hasStillImageCapability(this.host)
      || hasActiveStillJob(this.host)
      || hasStillData(this.state)
      || Boolean(this._stillTabOptIn);
    this.tabButtons.still.hidden = !showStill;
    if (!showStill && this.activeTab === 'still') {
      this.setTab('prompt', { activate: false, flush: false, optIn: false });
    }
  }

  setTab(key, {activate = true, flush = true, optIn = true} = {}) {
    if (key === 'references') { key = 'prompt'; this.promptReferencesDetails.open = true; }
    if (!this.tabButtons[key]) return;
    const wasStill = this.activeTab === 'still';
    if (key === 'still') {
      if (optIn) {
        this._stillTabOptIn = true;
        if (this.tabButtons.still) this.tabButtons.still.hidden = false;
      }
    } else if (this._stillTabOptIn) {
      this._stillTabOptIn = false;
    }
    this.activeTab = key;
    for (const name of ['prompt', 'box', 'color', 'takes', 'still']) {
      const selected = name === key, tab = this.tabButtons[name];
      tab.setAttribute('aria-selected', String(selected));
      tab.tabIndex = selected?0:-1;
      this.tabPanels[name].hidden = !selected;
    }
    if (key !== 'still' && wasStill) this.syncInspectorTabCapabilities();
    if (key !== 'prompt') this.promptPresetsBar?.close?.();
    let flushedTab = false;
    if (flush && this.box() && !this.expandedTimeline?.active) {
      flushedTab = this.flushActiveTab();
    }
    if (activate && key === 'color') this.colorInspector?.onTabActivated?.();
    if (activate && key === 'still' && !wasStill && !flushedTab) this.frameImages?.onTabActivated?.();
    if (key !== 'takes' && key !== 'box' && this.takes?.listAbort) {
      this.takes.render();
    }
  }

  syncTakesEmpty() {
    if (!this.takesEmpty) return;
    const boxId = this.box()?.id ?? null;
    const loading = Boolean(this.takes?.loadingBox && boxId && this.takes.loadingBox === boxId && this.takes.list?.box !== boxId);
    if (loading) {
      setText(this.takesEmptyTitle, 'Loading takes…');
      setText(this.takesEmptyBody, 'Checking saved takes for this clip…');
      this.takesEmpty.hidden = false;
      return;
    }
    const statusErr = !this.stale
      ? (this.status?.ok === false ? this.status.error : this.status?.unavailable || '')
      : '';
    if (statusErr) {
      setText(this.takesEmptyTitle, 'Timeline status error');
      setText(this.takesEmptyBody, statusErr);
      this.takesEmpty.hidden = !this.takes || !this.takes.root.hidden || !this.takes.bridgeRoot.hidden;
      return;
    }
    setText(this.takesEmptyTitle, 'No takes yet');
    setText(this.takesEmptyBody, 'Generate this clip to make its first take. Every render is kept here so you can compare and switch.');
    this.takesEmpty.hidden = !this.takes || !this.takes.root.hidden || !this.takes.bridgeRoot.hidden;
  }

  _isUsablePromptArea(area) {
    if (!area || area.readOnly) return false;
    if ('isConnected' in area && !area.isConnected) return false;
    if (typeof area.closest === 'function') {
      if (area.closest('[hidden], .h3sw-section:not(.on)')) return false;
    } else {
      for (let node = area; node; node = node.parentNode) {
        if (node.hidden) return false;
        if (node.classList?.contains?.('h3sw-section') && !node.classList.contains('on')) return false;
      }
    }
    return true;
  }

  focusClipPrompt() {
    if (!this.box()) return null;
    this.setTab('prompt');
    let area = this._isUsablePromptArea(this.activePromptEl) ? this.activePromptEl : null;
    if (!area && !this.structureEl.hidden) {
      const firstSectionArea = this.structureEl.querySelector('.h3sw-section:not([hidden]) textarea');
      const firstAnyArea = this.structureEl.querySelector('textarea');
      area = (this._isUsablePromptArea(firstSectionArea) ? firstSectionArea : null)
        ?? (this._isUsablePromptArea(firstAnyArea) ? firstAnyArea : null)
        ?? [...(this.promptForm?.controls?.values() ?? [])].find((ctrl) => ctrl.tagName === 'TEXTAREA' && this._isUsablePromptArea(ctrl))
        ?? firstSectionArea
        ?? firstAnyArea
        ?? null;
    }
    if (!area) area = this.promptEl;
    const section = area.closest?.('.h3sw-section')?.h3swSection;
    if (section && !section.open) { this.pins.set(section.pin, true); section.set(true); }
    this.activePromptEl = area;
    area.focus();
    return area;
  }

  inspect(target) {
    this.inspectedPatchId = target?.kind === 'patch' ? target.patchId : null;
    // Track stays in the borrowed Timeline region; editor.root stays on the graph node.
    this.trackEl.dispatchEvent(new CustomEvent('h3c-inspect', {bubbles: true, detail: target}));
  }

  inspectClip({reveal = false} = {}) {
    this.inspect({kind: 'clip', box: this.box()?.id ?? null, ...(reveal ? {reveal: true} : {})});
  }

  box() {
    return this.state.boxes[this.selected];
  }

  // The video of the selected clip the panel edits: the clip itself, or one of its other videos.
  video() {
    const box = this.box();
    return box?.layers?.find((layer) => layer.id === this.picked) ?? box;
  }

  pickedLayer() {
    const video = this.video();
    return video && video !== this.box() ? video : null;
  }

  pickedLabel() {
    const layer = this.pickedLayer();
    return layer ? videoLayers.videosOf(this.state, this.selected).find((video) => video.id === layer.id).label : '';
  }

  _runExpandedBatch(fn, renderOpts = undefined) {
    if (!this.expandedTimeline?.active || this._batchExpandedRender) return fn();
    this._batchExpandedRender = true;
    try {
      return fn();
    } finally {
      this._batchExpandedRender = false;
      if (this.expandedTimeline?.active) this.expandedTimeline.render(renderOpts);
    }
  }

  flushHiddenViews() {
    const trackDirty = Boolean(this._compactTrackDirty);
    const panelDirty = Boolean(this._panelDirty);
    const castDirty = Boolean(this._castDirty);
    const castChangedDirty = Boolean(this._castChangedDirty);
    const refmodsDirty = Boolean(this._refmodsDirty);
    this._compactTrackDirty = false;
    this._panelDirty = false;
    this._castDirty = false;
    this._castChangedDirty = false;
    this._refmodsDirty = false;
    if (this.expandedTimeline?.active) return;
    if (refmodsDirty) this.renderRefmods();
    if (trackDirty) this.renderTrack();
    if (panelDirty) this.renderPanel();
    else this.flushActiveTab();
    if (trackDirty || panelDirty) this.renderHead();
    if (castChangedDirty) this.cast?.changed?.();
    else if (castDirty) this.cast?.render?.();
  }

  pick(id) {
    if(this.promptDraftsReady?.()===false)return;
    this.picked = id === this.box()?.id ? null : id;
    this._runExpandedBatch(() => {
      this.renderTrack();
      this.renderPanel();
    }, { selectionOnly: true });
    this.inspectClip();
  }

  // Clip `index` as describeBox sees it, with the problems of its other videos named by their labels.
  describe(index, connected = this.connectedSets(), context = this.host.context(), renderIndex = null) {
    const info = model.describeBox(this.state, index, connected, context, renderIndex);
    for (const video of videoLayers.videosOf(this.state, index).slice(1)) {
      const view = videoLayers.layerView(this.state, index, video.id);
      for (const problem of model.describeBox(view, index, connected, context).problems) {
        if (!info.problems.includes(problem)) info.problems.push(`${video.label}: ${problem}`);
      }
    }
    return info;
  }

  // The picked video as describeBox sees it: what it renders as and what stops Generate.
  // Region (~3.5 s) around the start of clip `index` on the active or buildable movie clock, or null.
  joinPreviewRegion(index = this.selected) {
    if (this.pickedLayer() || this.queuing) return null;
    return joinRegion(this.state, this.status, index, {
      statusOf: (this.statusById || this.statusOf !== TimelineEditor.prototype.statusOf)
        ? (item) => this.statusOf(item) : null,
      bridgeStatusOf: (this.bridgeById || this.bridgeStatusOf !== TimelineEditor.prototype.bridgeStatusOf)
        ? (id) => this.bridgeStatusOf(id) : null,
    });
  }

  pickedInfo(connected = this.connectedSets(), context = this.host.context?.() ?? 39, renderIndex = null) {
    const layer = this.pickedLayer();
    if (!layer) return model.describeBox(this.state, this.selected, connected, context, renderIndex);
    const info = model.describeBox(videoLayers.layerView(this.state, this.selected, layer.id), this.selected, connected,
      context);
    if (!videoLayers.switchFits(this.state, this.selected)) info.problems.push(videoLayers.SWAPS_DONT_FIT);
    info.warnings = model.swapWarnings(this.state, this.selected, renderIndex);
    return info;
  }

  // The status of video `id` of `box`: the box's own, or one of its videos'.
  videoStatusOf(box, id) {
    const status = this.statusOf(box);
    return id === box.id ? status : status?.videos?.find((video) => video.id === id) ?? null;
  }

  destroy() {
    this._destroyed = true;
    this.closeMarkerPopover();
    this.cancelPlayheadBoundsSync();
    if (this.promptForm?.dispose) this.promptForm.dispose();
    else this.promptForm?.destroy?.();
    this.promptPresetsBar?.destroy?.();
    clearTimeout(this.typingTimer);
    this.frameImages.destroy();
    this.stillBatch?.destroy?.();
    this.replacements.destroy();
    for (const marks of [...this.sectionMarks, this.promptMarks, this.sharedMarks]) marks.destroy();
    this.card.hide();
    this.cast.destroy();
    this.sceneMap?.destroy?.();
    this.bridges?.destroy?.();
    this._closeRoughCutModal?.();
    this._closeRoughCutModal = null;
    this.timelineIndex?.destroy?.();
    this._loraCatalog?.destroy?.();
    this.bulkInspector?.destroy?.();
    this.trackEditor?._closeClipContextMenu?.();
    this.expandedTimeline?.destroy?.();
  }

  connectedSets(connected = typeof this.host.connected === 'function' ? this.host.connected() : {images: [], audios: []}) {
    return {
      images: new Set(connected.images.filter(ref=>!ref.problem).map((ref) => ref.name)),
      audios: new Set(connected.audios.filter(ref=>!ref.problem).map((ref) => ref.name)),
      videos: new Set((connected.videos ?? []).filter(ref=>!ref.problem).map(ref => ref.name)),
      video_audios: new Set((connected.video_audios ?? []).filter(ref=>!ref.problem).map(ref => ref.name)),
      problems:new Map(Object.values(connected).flat().filter(ref=>ref.problem).map(ref=>[ref.name,ref.problem])),
      conflicts: new Map([...connected.images, ...connected.audios].filter(ref => ref.conflict)
        .map(ref => [ref.name, typeof ref.conflict === 'string' ? ref.conflict : ''])),
    };
  }

  mentionHooks() {
    return {
      live: () => {
        const connected = this.connectedSets();
        return new Set([...connected.images, ...connected.audios, ...connected.videos, ...connected.video_audios]);
      },
      onHover: (part, rect) => this.card.show(this.mentionInfo(part.name), rect),
      onLeave: () => this.card.hide(),
    };
  }

  // The shared prompt goes before every box, so its mentions get the selected box's tags too.
  mentionInfo(name, renderIndex = null) {
    const box = this.box();
    const ri = renderIndex ?? (box ? model.buildAudioIndex(this.state) : null);
    const tags = box ? model.describeBox(this.state, this.selected, this.connectedSets(), this.host.context(), ri).tags : [];
    return model.describeMention(name, this.host.connected(), tags, box ? this.selected + 1 : null);
  }

  statusOf(box) {
    return this.statusById.get(box.id);
  }

  bridgeStatusOf(id) {
    return this.bridgeById.get(id);
  }

  defaultSpan() {
    const audioEnd = Math.max(0, ...model.resolvedAudio(this.state).map(window => (window.start + window.duration) * model.FPS));
    return Math.max(20 * model.FPS, Math.ceil(Math.max(model.totalFrames(this.state), tracks.durationFrames(this.state), audioEnd) * 1.25));
  }

  height() {
    return PANEL_HEIGHT;
  }

  // The runs Render all queues: every box that isn't done and every other video of a clip without a take, then every
  // bridge that isn't done and has no problem, and a candidate for every replacement whose confirmed region has none
  // yet.
  remaining() {
    const nativeCount = this.state.boxes.filter((box) => box.imported !== true).length;
    const bridges = model.keptBridges(this.state).filter((bridge) => bridge.bypass !== true);
    const indexOf = (bridge) => this.state.boxes.findIndex((box) => box.id === bridge.before);
    if (this.stale || !this.status?.ok) {
      return nativeCount + videoLayers.layerIds(this.state).length + bridges.filter((bridge) => (!model.isReplacement(bridge) || bridge.review)
        && !model.bridgeProblem(this.state, indexOf(bridge))).length;
    }
    const queued = (bridge) => {
      const status = this.bridgeStatusOf(bridge.before)?.status;
      return model.isReplacement(bridge) ? ['pending', 'next'].includes(status) : !['done', 'problem'].includes(status);
    };
    const videos = this.state.boxes.reduce((sum, box) => sum + videosToRender(box, this.statusOf(box)).length, 0);
    return this.state.boxes.filter((box) => needsAutoRender(box, this.statusOf(box))).length + videos + bridges.filter(queued).length;
  }

  // Eligible outdated boxes plus outdated video layers belonging to eligible boxes (0 when status is stale or missing).
  outdatedCount() {
    if (this.stale || !this.status?.ok) return 0;
    let total = 0;
    for (const box of this.state.boxes) {
      if (!isBatchEligible(box)) continue;
      const boxStatus = this.statusOf(box);
      if (boxStatus?.status === 'outdated') total += 1;
      for (const layer of box.layers ?? []) {
        const video = boxStatus?.videos?.find((item) => item.id === layer.id);
        if (video?.status === 'outdated') total += 1;
      }
    }
    return total;
  }

  // Eligible rendered boxes, rendered video layers on eligible boxes, and active non-replacement rendered bridges.
  rerenderableCount() {
    if (this.stale || !this.status?.ok) return 0;
    let total = 0;
    for (const box of this.state.boxes) {
      if (!isBatchEligible(box)) continue;
      const boxStatus = this.statusOf(box);
      if (boxStatus?.status === 'done') total += 1;
      for (const layer of box.layers ?? []) {
        const video = boxStatus?.videos?.find((item) => item.id === layer.id);
        if (video?.status === 'done') total += 1;
      }
    }
    for (const bridge of model.keptBridges(this.state)) {
      if (bridge.bypass === true || model.isReplacement(bridge)) continue;
      if (this.bridgeStatusOf(bridge.before)?.status === 'done') total += 1;
    }
    return total;
  }

  // The clip the next run renders: the other videos of the clips before the next box without a take come first.
  nextBox() {
    if (!this.state.boxes.length) return null;
    const boxes = this.state.boxes;
    if (this.stale || !this.status?.ok) {
      const idx = boxes.findIndex((box) => box.imported !== true);
      return idx < 0 ? null : idx + 1;
    }
    const index = boxes.findIndex((box) => needsAutoRender(box, this.statusOf(box)));
    const layer = boxes.slice(0, index < 0 ? boxes.length : index)
      .findIndex((box) => videosToRender(box, this.statusOf(box)).length);
    if (layer >= 0) return layer + 1;
    return index < 0 ? null : index + 1;
  }

  activeLaneEl() {
    return this.expandedTimeline?.active ? this.expandedTimeline.viewportEl : this.laneEl;
  }

  // The parts the Studio places in its own layout.
  regions() {
    return {summary: this.summaryEl, searchBar: this.timelineIndex?.compactBar ?? null, indexDrawer: this.timelineIndex?.compactDrawerHost ?? null, add: this.addButton, next: this.renderNextButton, all: this.renderButton, stillsToggle: this.stillsToggleButton, rippleMarkersToggle: this.rippleMarkersButton,
      open: this.fullLink, download: this.fullDownloadLink, feedback: this.feedbackEl, references: this.referencesEl,
      pictures: this.pictures.root, refmods: this.refmodsEl, referencePreparation: this.cast?.preparation?.root ?? null, lane: this.laneEl, expandedLane: this.expandedTimeline.root, laneFooter:this.trackEditor.footer, hint: this.hintEl, readOnly: this.readOnlyEl, seamBanner: this.seamBannerEl, panel: this.panelEl,
      cast: this.castEl, sharedPrompt: this.sharedRoot, clipTakes: this.takes.root, videoPicker: this.videoPickerEl,
      bridgeTakes: this.takes.bridgeRoot, continuity: this.checks.root, bridgeSettings: this.bridges.root,
      overlapSettings:this.trackEditor.overlap.root, audioSettings: this.audioLanes.settings, dialogueSettings: this.dialogue.root, timedTextSettings: this.audioLanes.textSettings,
      audioHeader: this.audioLanes.header, timedTextHeader: this.audioLanes.textHeader,
      stillPrompts: this.frameImages.preparation.root, stillBatch: this.stillBatch.root, stillInstructions:this.frameImages.preparation.instructionsRoot, chainSettings: this.chain.root};
  }

  disabledLastMessage(index = this.selected) {
    const after = model.continuingFollower(this.state, index);
    if (after !== null) {
      return `Clip ${index + 1}'s Last frame is disabled because Clip ${after + 1} continues it. Edit Clip ${after + 1} · First instead.`;
    }
    if (model.isLoopClosing(this.state, index)) {
      const firstNum = (model.firstClipIndex(this.state) ?? 0) + 1;
      return `Clip ${index + 1}'s Last frame is linked to Clip ${firstNum}'s First frame because Loop to start is enabled. Edit Clip ${firstNum} · First or turn off Loop to start.`;
    }
    return '';
  }

  openStillTarget(boxId, target = {kind: 'first'}) {
    if (this.promptDraftsReady?.() === false) return;
    const index = this.state.boxes.findIndex((b) => b.id === boxId);
    if (index < 0) return;
    this.selected = index;
    this.selectionAnchor = index;
    this.selectedIds = new Set([boxId]);
    this.selectedShot = target?.shot ?? 1;
    this.picked = null;
    this._stillTabOptIn = true;
    if (this.tabButtons) this.setTab('still', {activate: false, flush: false, optIn: true});
    this.frameImages?.open(boxId, target, {active: this.tabButtons ? true : (this.frameImages.isTabActive?.() ?? true)});
    this.renderTrack?.();
    try { this._skipFrameImagesOpen = true; this.renderPanel?.(); } finally { this._skipFrameImagesOpen = false; }
    if (this.summaryEl) this.renderHead?.();
    if (this.trackEl) {
      this.trackEl.dispatchEvent(new CustomEvent('h3c-show-page', {bubbles: true, detail: {page: 'box'}}));
      this.inspect({kind: 'clip', box: boxId, reveal: true});
    }
  }

  // Upload… beside a frame picker: the new picture becomes the `end` frame of the box chosen when it was pressed.
  uploadFrame(end) {
    const box = this.box();
    if (!box || this.readOnly.length || !this.guardTrackLock(box)) return;
    const blocked = end === 'last' && !this.pickedLayer() ? this.disabledLastMessage(this.selected) : '';
    if (blocked) {
      this.frameImages.open(box.id, {kind: 'last'}, {active: this.activeTab === 'still'});
      this.frameImages.note(blocked);
      return;
    }
    this.frameImages.open(box.id, {kind:end}, {active: this.activeTab === 'still'});
    this.frameImages.chooseUpload();
  }

  // A dropped image becomes the selected clip's guide for `target` (a First, Last or Shot marker), like Upload guide….
  dropGuide(file, target) {
    const box = this.box();
    if (!box || this.readOnly.length || !this.guardTrackLock(box)) return;
    target = typeof target === 'string' ? {kind: target} : target;
    const blocked = target?.kind === 'last' && !this.pickedLayer() ? this.disabledLastMessage(this.selected) : '';
    if (blocked) {
      this.frameImages.open(box.id, target, {active: this.activeTab === 'still'});
      this.frameImages.note(blocked);
      return;
    }
    this.frameImages.open(box.id, target, {active: this.activeTab === 'still'});
    this.stillsManual = true;
    this.renderStills();
    this.frameImages.upload(file, box.id, target).catch(error => this.frameImages.note(error.message));
  }

  // Host calls

  load() {
    this._pendingSafetyDeleteToken = null;
    this.editRevision=(this.editRevision??0)+1;
    const nextCtx = this.host?.referenceContext?.() ?? null;
    if (this._loadedContext !== undefined && this._loadedContext !== nextCtx) {
      this._stillTabOptIn = false;
    }
    this._loadedContext = nextCtx;
    if(this.promptForm?.hasDrafts())this.promptForm.discardDrafts('Unsaved fields were discarded because the project or history changed.');
    this.replacements.close();
    this.state = model.parseState(this.host.read());
    model.setMarkerRipple(this.state, this.rippleMarkers !== false);
    syncTargets(this.state,this.host.context());
    // Endpoints adopted and Cast ids made e1-style are written back at once, before any status is read from the text.
    if (!this.readOnly.length && [this.adoptEndpoints(), model.renumberEntities(this.state)].some(Boolean)) this.save(model.serialize(this.state));
    this.selected = Math.min(this.selected, Math.max(0, this.state.boxes.length - 1));
    this.syncSelectedIds();
    this.stale = true;
    this.render();
    this.cast.changed();
    this.host.loaded?.();
  }

  startIfEmpty() {
    if (this.state.boxes.length || this.readOnly.length) return;
    if(tracks.enabled(this.state)){this.trackEditor.addClip();return;}
    model.addBox(this.state, this.host.context());
    this.save(model.serialize(this.state));
    this.render();
  }

  contextChanged() {
    if (this.readOnly.length) return this.render();
    const before = model.serialize(this.state);
    model.normalize(this.state, this.host.context());
    syncTargets(this.state,this.host.context());
    const after = model.serialize(this.state);
    if (after !== before) this.save(after);
    this.render();
  }

  // The features of a newer Studio this Timeline needs; with any, it is read-only.
  get readOnly() {
    return model.unknownFeatures(this.state);
  }

  // Every write of the Timeline text. One from a newer Studio is never written, since parseState drops what this
  // editor doesn't know: the edit is undone from the node's text instead. Whether the text was written.
  save(text, typing = false) {
    if (!this.readOnly.length) {
      this.editRevision=(this.editRevision??0)+1;
      this.host.write(text, typing);
      return true;
    }
    this.editRevision=(this.editRevision??0)+1;
    this.state = model.parseState(this.host.read());
    model.setMarkerRipple(this.state, this.rippleMarkers !== false);
    syncTargets(this.state, this.host.context());
    this.selected = Math.min(this.selected, Math.max(0, this.state.boxes.length - 1));
    this.render();
    return false;
  }

  setStatus(status) {
    // A status request that fails or times out never hides saved takes: the clips the last good status showed are
    // still on disk, so they stay, with a note that status is unavailable.
    if (status && !status.ok && this.lastGoodStatus) {
      status = {...this.lastGoodStatus, unavailable: status.error};
    } else if (status?.ok) this.lastGoodStatus = status;
    this.status = status;
    this.statusById = new Map((status?.ok ? status.boxes : []).map((box) => [box.id, box]));
    this.bridgeById = new Map((status?.ok ? status.bridges ?? [] : []).map((item) => [item.box, item]));
    this._pruneStaleReviseBoxes();
    if (status?.followed?.length) this.followNote = followNote(this.state, status.followed);
    this.stale = false;
    let flattenedReconciled = false;
    if (status?.ok && this.pendingGpuFlattens?.size) {
      for (const [boxId, pending] of [...this.pendingGpuFlattens]) {
        const idx = this.state.boxes.findIndex((b) => b.id === boxId);
        if (idx < 0) {
          this.pendingGpuFlattens.delete(boxId);
          continue;
        }
        const boxStatus = this.statusById.get(boxId);
        const fl = boxStatus?.flattened;
        if (fl?.created && fl.created !== pending.preCreated && fl.created !== pending.preFlattenedCreated) {
          this.pendingGpuFlattens.delete(boxId);
          const frames = Number.isInteger(fl.played) && fl.played > 0
            ? fl.played
            : (Number.isInteger(boxStatus?.video?.frames) && boxStatus.video.frames > 0 ? boxStatus.video.frames : null);
          this.clearFlattenedClipEdits(boxId, {
            frames,
            note: FLATTEN_COPY.completedGpuNote(idx + 1),
          });
          flattenedReconciled = true;
        }
      }
    }
    if (flattenedReconciled) {
      this.host.refresh?.();
      return;
    }
    this._runExpandedBatch(() => {
      this.renderTrack();
      this.renderHead();
      if (!this.expandedTimeline?.active) {
        this.renderPanelInfo();
        this.renderReviseBoxes();
      }
      else this._panelDirty = true;
    }, { fromStatusPoll: true });
  }

  // The status no longer matches the Timeline. It stays drawn, marked stale, until the next one arrives: dropping it
  // would draw every clip without its take and then again with it.
  markStale() {
    if (this.stale) return;
    this.stale = true;
    this.renderHead();
    this.renderPanelInfo();
  }

  // Edits

  // Converted clips keep one image per endpoint: free guides on their first/last frame become First/Last stills.
  adoptEndpoints() {
    let changed = false;
    this.state.boxes.forEach((box, index) => {
      if (tracks.isBoxOnLockedTrack(this.state, box)) return;
      if (box.flf_refmods && adoptEndpointGuides(this.state, index, this.host.context())) changed = true;
    });
    return changed;
  }

  commit(renderPanel = true) {
    clearTimeout(this.typingTimer);
    this.typingTimer = null;
    if (!this.writeState()) return false;
    this.stale = true;
    this.followNote = this._switchReconcileNotice || '';
    this._switchReconcileNotice = '';
    this._runExpandedBatch(() => {
      this.renderTrack();
      this.renderHead();
      if (renderPanel) this.renderPanel();
      else if (this.expandedTimeline?.active) { this._panelDirty = true; }
      else { this.syncStoryBeat(); this.renderReferenceOverview(); this.renderPanelInfo(); }
    }, renderPanel ? undefined : { fromTypingCommit: true });
    this.host.changed();
    if (this.expandedTimeline?.active) this._castChangedDirty = true;
    else this.cast.changed();
    return true;
  }

  runUndoableMutation(mutateFn, options = {}) {
    return commitWithUndoToast(this, mutateFn, options);
  }

  promptCarryMs() {
    const layer = this.pickedLayer?.();
    if (layer) return 0;
    const context = this.host?.context?.() ?? 0;
    if (!context || model.isFresh(this.state, this.selected)) return 0;
    return Math.round(context * 1000 / model.FPS);
  }

  applyPrompt(source,next,{structural=false}={}) {
    const video=this.video?.();
    if(this.readOnly.length||!video||(video.prompt??'')!==source)return false;
    if(!this.guardTrackLock(this.box()))return false;
    if(next===source)return true;
    video.prompt=next;
    if(this.promptEl)this.promptEl.value=next;
    if(structural){this.host.undoStep?.();this.commit();this.host.undoStep?.();}else this.typed();
    return true;
  }

  applyPromptSpec(nextSpec, { structural = false } = {}) {
    const video = this.video?.();
    if (this.readOnly.length || !video) return false;
    if (!this.guardTrackLock(this.box())) return false;
    const norm = normalizePromptSpec(nextSpec);
    const compiled = compilePromptSpec(norm);
    const sameSpec = video.prompt_spec && JSON.stringify(video.prompt_spec) === JSON.stringify(norm);
    if (sameSpec && video.prompt === compiled) return true;
    video.prompt_spec = norm;
    video.prompt = compiled;
    if (this.promptEl) {
      if (this.rawPrompt) {
        this.promptEl.value = compilePromptSpec(norm, { carryMs: this.promptCarryMs() });
        this._rawPromptDirty = false;
      } else {
        this._rawPromptDirty = true;
      }
    }
    if (structural) {
      this.host?.undoStep?.();
      this.commit();
      this.host?.undoStep?.();
    } else {
      this.typed();
    }
    return true;
  }

  detachPromptSpec({ skipConfirm: _skipConfirm = false } = {}) {
    const video = this.video?.();
    if (this.readOnly.length || !video?.prompt_spec) return false;
    if (this.promptDraftsReady?.() === false) return false;
    if (!this.guardTrackLock(this.box())) return false;
    video.prompt = compilePromptSpec(video.prompt_spec, { carryMs: this.promptCarryMs() });
    delete video.prompt_spec;
    this.host?.undoStep?.();
    this.commit();
    this.host?.undoStep?.();
    this.renderPrompt();
    this.host?.showUndoToast?.(`Detached clip from ${PROMPT_MODE_LABELS.structured}`);
    return true;
  }

  async convertPromptToStructured({ useAi = false } = {}) {
    const video = this.video?.();
    if (this.readOnly.length || !video) return null;
    if (this.promptDraftsReady?.() === false) return null;
    if (!this.guardTrackLock(this.box())) return null;
    const videoId = video.id;
    const source = String(video.prompt ?? '');
    const carryMs = this.promptCarryMs();
    const tags = this.pickedInfo?.().tags ?? [];
    let result;
    if (useAi) {
      if (!this.host?.convertPrompt) throw new Error('Text AI prompt decomposition is unavailable.');
      result = await this.host.convertPrompt({
        mode: 'ai',
        prompt: source,
        tags,
        carry_ms: carryMs,
      });
      if (!result || result.ok === false || !result.prompt_spec) {
        throw new Error(result?.error || 'Could not decompose prompt with AI.');
      }
      const live = this.video?.();
      if (!live || live.id !== videoId || String(live.prompt ?? '') !== source) {
        this.promptForm?.draftMessage?.('The prompt changed while converting. Run conversion again.');
        return null;
      }
    } else {
      result = rawToPromptSpec(source, { carryMs, tags });
    }
    this.applyPromptSpec(result.prompt_spec, { structural: true });
    this.promptForm?.setConversionNotice?.(result);
    this.renderPrompt();
    return result;
  }

  _ensureTriggerWordsNotice() {
    if (this._triggerNoticeSlot) return this._triggerNoticeSlot;
    const root = el('div', 'h3ct-trigger-notice');
    root.setAttribute('role', 'note');
    root.setAttribute('aria-label', 'Trigger words');
    const badge = el('span', 'h3ct-trigger-badge', 'Trigger words');
    const text = el('span', 'h3ct-trigger-text');
    const lead = el('span', 'h3ct-trigger-lead');
    const source = el('strong', 'h3ct-trigger-source');
    const tokensPrefix = el('span', 'h3ct-trigger-tokens-prefix');
    const tokens = el('code', 'h3ct-trigger-tokens');
    const tokensSuffix = el('span', 'h3ct-trigger-tokens-suffix');
    const tail = el('span', 'h3ct-trigger-tail');
    text.append(lead, source, tokensPrefix, tokens, tokensSuffix, tail);
    const revealBtn = button(
      OPTIONAL_SOCKET_COPY.trigger_words.revealLabel,
      OPTIONAL_SOCKET_COPY.trigger_words.revealTooltip,
      () => this.host?.revealOptionalSocket?.('trigger_words'),
      'h3ct-trigger-reveal',
    );
    revealBtn.dataset.revealSocket = 'trigger_words';
    revealBtn.hidden = true;
    root.append(badge, text, revealBtn);
    root.hidden = true;
    this._triggerNoticeSlot = { root, lead, source, tokensPrefix, tokens, tokensSuffix, tail, revealBtn, sig: '' };
    return this._triggerNoticeSlot;
  }

  _syncTriggerWordsNotice({ structured = !this.rawPrompt } = {}) {
    if (this.rawPromptEl) {
      const slot = this._ensureTriggerWordsNotice();
      if (slot.root.parentNode !== this.rawPromptEl) {
        if (this._rawBannerEl && this._rawBannerEl.parentNode === this.rawPromptEl) {
          this._rawBannerEl.after(slot.root);
        } else {
          this.rawPromptEl.prepend(slot.root);
        }
      }
      const info = structured ? null : this.host?.triggerWordsInfo?.();
      const formatted = formatTriggerWordsNotice(info);
      const canReveal = !structured && typeof this.host?.revealOptionalSocket === 'function';
      if (!formatted.visible) {
        if (!canReveal) {
          slot.root.hidden = true;
          slot.root.dataset.state = 'hidden';
          slot.revealBtn.hidden = true;
          slot.sig = 'hidden';
        } else {
          slot.root.hidden = false;
          slot.root.dataset.state = 'unwired';
          slot.revealBtn.hidden = false;
          if (slot.sig !== 'unwired-reveal') {
            slot.sig = 'unwired-reveal';
            setText(slot.lead, OPTIONAL_SOCKET_COPY.trigger_words.unwiredHint);
            setText(slot.source, '');
            slot.source.hidden = true;
            setText(slot.tokensPrefix, '');
            setText(slot.tokens, '');
            slot.tokens.hidden = true;
            setText(slot.tokensSuffix, '');
            setText(slot.tail, '');
          }
        }
      } else {
        slot.root.hidden = false;
        slot.root.dataset.state = 'wired';
        slot.revealBtn.hidden = true;
        if (slot.sig !== formatted.signature) {
          slot.sig = formatted.signature;
          setText(slot.lead, formatted.lead);
          setText(slot.source, formatted.sourceTitle);
          slot.source.hidden = !formatted.sourceTitle;
          setText(slot.tokensPrefix, formatted.tokensPrefix);
          setText(slot.tokens, formatted.tokens);
          slot.tokens.hidden = !formatted.tokens;
          setText(slot.tokensSuffix, formatted.tokensSuffix);
          setText(slot.tail, formatted.tail);
        }
      }
    }
    this.promptForm?.syncTriggerWords?.();
  }

  _syncRawBanner(box, structured) {
    if (!this.rawPromptEl) return;
    if (!this._rawBannerEl) {
      this._rawBannerEl = el('div', 'h3ct-raw-banner');
      this._rawBannerEl.style.cssText = 'position:relative;z-index:1;display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin-bottom:6px;padding:6px 8px;border:1px solid #354155;border-radius:6px;background:#19202b;font-size:12px;color:#cdd6e5';
      this.rawPromptEl.prepend(this._rawBannerEl);
    }
    const banner = this._rawBannerEl;
    if (structured) {
      banner.hidden = true;
      this._syncTriggerWordsNotice({ structured: true });
      return;
    }
    const hasSpec = Boolean(box?.prompt_spec && typeof box.prompt_spec === 'object');
    if (!hasSpec) {
      banner.hidden = true;
      banner.replaceChildren();
      this._syncTriggerWordsNotice({ structured: false });
      return;
    }
    banner.hidden = false;
    banner.replaceChildren();
    const ro = Boolean(this.readOnly?.length);
    const carryMs = this.promptCarryMs();
    const labelText = carryMs > 0
      ? `Compiled MiniMax-H3 Prompt (Read-Only · Generated from JSON · +${(carryMs / 1000).toFixed(3)} s replay clock)`
      : 'Compiled MiniMax-H3 Prompt (Read-Only · Generated from JSON)';
    const title = el('span', 'h3ct-raw-banner-title', labelText);
    title.style.marginRight = 'auto';
    const copyBtn = button('Copy', 'Copy compiled MiniMax-H3 prompt', () => {
      const liveBox = this.video?.() ?? box;
      const text = liveBox?.prompt_spec && typeof liveBox.prompt_spec === 'object'
        ? compilePromptSpec(liveBox.prompt_spec, { carryMs: this.promptCarryMs() })
        : (this.promptEl?.value ?? '');
      globalThis.navigator?.clipboard?.writeText?.(text)?.catch?.(() => {});
    });
    const editBtn = button('Edit in Sections', 'Switch back to structured Sections editor', () => {
      const vid = box?.id;
      if (vid) this._structuredOptIn?.add(vid);
      this.rawPrompt = false;
      this.renderPrompt();
    });
    const detachBtn = button(PROMPT_MODE_LABELS.detachToRaw, PROMPT_MODE_LABELS.detachTooltip, () => {
      this.detachPromptSpec();
    });
    detachBtn.disabled = ro;
    banner.append(title, copyBtn, editBtn, detachBtn);
    this._syncTriggerWordsNotice({ structured: false });
  }

  // A key typed into a text field: the Timeline text follows every key, and the rest of commit(), with the edit's
  // place in the undo history, waits for a pause.
  typed() {
    if (!this.writeState(true)) return;
    if (this.expandedTimeline?.active) this.expandedTimeline.syncLiveFromEditor();
    clearTimeout(this.typingTimer);
    this.typingTimer = setTimeout(() => this.commit(false), TYPING_PAUSE);
  }

  // Undo and Redo first take typing that hasn't paused yet, or they would step past it.
  flushTyping() {
    if (this.typingTimer != null) this.commit(false);
  }

  get hasPendingTyping() {
    return this.typingTimer != null
      || Boolean(this.promptForm?.hasDrafts?.())
      || Boolean(this.cast?.drafts?.size > 0);
  }

  cancelPendingTyping() {
    if (this.typingTimer != null) {
      clearTimeout(this.typingTimer);
      this.typingTimer = null;
    }
  }

  writeState(typing = false) {
    this.adoptEndpoints();
    model.normalize(this.state, this.host.context());
    syncTargets(this.state,this.host.context());
    if (!this.readOnly.length && typeof this.host?.read === 'function') {
      const rawPrev = this.host.read();
      if (typeof rawPrev === 'string' && rawPrev.includes('"locked"')) {
        const prevState = model.parseState(rawPrev);
        model.normalize(prevState, this.host.context());
        syncTargets(prevState, this.host.context());
        const violation = tracks.findLockedTrackViolation(prevState, this.state);
        if (violation) {
          this.state = prevState;
          model.setMarkerRipple(this.state, this.rippleMarkers !== false);
          this.selected = Math.min(this.selected, Math.max(0, this.state.boxes.length - 1));
          this.syncSelectedIds?.();
          this.editRevision = (this.editRevision ?? 0) + 1;
          this._switchReconcileNotice = '';
          this.render?.();
          this.notifyTrackLocked(violation.message);
          return false;
        }
      }
    }
    if (!this.readOnly.length && tracks.enabled(this.state)) {
      try {
        tracks.validate(this.state, (_, i) => model.visibleFrames(this.state, i));
      } catch (error) {
        this.editRevision = (this.editRevision ?? 0) + 1;
        this._switchReconcileNotice = '';
        this.followNote = error?.message ?? String(error);
        this.renderHint();
        return false;
      }
    }
    this._switchReconcileNotice = tracks.formatSwitchReconcileNotice(tracks.consumeReconcileSummary(this.state));
    return this.save(model.serialize(this.state), typing);
  }

  isClipRendered(index) {
    const box = this.state?.boxes?.[index];
    if (!box) return false;
    const status = this.statusOf(box);
    if (status?.status === 'missing') return false;
    return hasTake(status) || Boolean(box.source_take) || Boolean(box.freeze);
  }

  chooseImportVideos({ trackId = null, relinkIndex = null } = {}) {
    if (this.readOnly.length || this.importingVideos || typeof this.host.importVideo !== 'function') return;
    this._importPending = { trackId, relinkIndex };
    this.importVideoInput.multiple = relinkIndex == null;
    this.importVideoInput.click();
  }

  async importVideoFiles(files, { trackId = null, relinkIndex = null } = {}) {
    if (this.readOnly.length || this.importingVideos || typeof this.host.importVideo !== 'function') return null;
    if (this.promptDraftsReady?.() === false) return null;
    const videoFiles = sortImportFiles(Array.from(files ?? []).filter(isVideoFile));
    if (!videoFiles.length) return null;
    const isRelink = Number.isInteger(relinkIndex) && relinkIndex >= 0 && this.state.boxes[relinkIndex] != null;
    const targetTrack = trackId
      ?? (tracks.enabled(this.state)
        ? (this.trackEditor?.selectedTrack
          ?? this.state.tracks?.find((t) => t.type === 'video')?.id
          ?? null)
        : null);
    if (isRelink && tracks.isBoxOnLockedTrack(this.state, this.state.boxes[relinkIndex])) {
      this.notifyTrackLocked(this.state.boxes[relinkIndex].track);
      return null;
    }
    if (!isRelink && targetTrack && tracks.isTrackLocked(this.state, targetTrack)) {
      this.notifyTrackLocked(targetTrack);
      return null;
    }
    this.importingVideos = true;
    this.importError = '';
    this.importNote = isRelink
      ? `Relinking ${videoFiles[0].name}…`
      : videoFiles.length > 1
        ? `Importing 1 of ${videoFiles.length}: ${videoFiles[0].name}…`
        : `Importing ${videoFiles[0].name}…`;
    this.renderHead();
    this.host.undoStep?.();
    let result = null;
    try {
      result = await importVideoBatch(videoFiles, {
        state: this.state,
        host: this.host,
        trackId: targetTrack,
        relinkIndex: isRelink ? relinkIndex : null,
        timelineSize: this.host.timelineSize?.() ?? null,
        onProgress: ({ message }) => {
          this.importNote = message;
          this.renderHint();
        },
      });
    } finally {
      this.importingVideos = false;
      this.importNote = '';
    }
    if (result?.imported?.length) {
      const targetIdx = isRelink ? relinkIndex : result.imported[result.imported.length - 1];
      this.selected = targetIdx;
      this.selectionAnchor = targetIdx;
      const box = this.state.boxes[targetIdx];
      this.selectedIds = box ? new Set([box.id]) : new Set();
      this.picked = null;
      if (result.wasEmpty && result.firstMismatch?.orientationDiffers) {
        this.lastImportMismatch = result.firstMismatch;
      }
      this.commit();
      this.host.undoStep?.();
      this.host.refresh?.();
      this.inspectClip();
    }
    if (result?.failed?.length) {
      const failedText = result.failed.map((f) => `${f.name}: ${f.error}`).join('; ');
      this.importError = result.imported.length
        ? `Imported ${result.imported.length} video${result.imported.length === 1 ? '' : 's'}; failed: ${failedText}`
        : `Could not import video: ${failedText}`;
    } else if (isRelink && result?.imported?.length) {
      this.followNote = `Relinked clip ${relinkIndex + 1} video.`;
    }
    this.renderHead();
    const targetNode = this.laneEl?.isConnected ? this.laneEl : this.root;
    targetNode?.dispatchEvent(new CustomEvent('h3c-video-imported', {
      bubbles: true,
      detail: { ...(result ?? {}), relinkIndex: isRelink ? relinkIndex : null },
    }));
    return result;
  }

  activeTakeCreatedFor(index) {
    const box = this.state?.boxes?.[index];
    if (!box) return null;
    if (typeof box.source_take === 'string' && box.source_take.trim()) return box.source_take;
    if (typeof box.freeze?.source_take === 'string' && box.freeze.source_take.trim()) return box.freeze.source_take;
    const status = this.statusOf(box);
    if (typeof status?.created === 'string' && status.created.trim()) return status.created;
    if (typeof status?.video?.file?.v === 'string' && status.video.file.v.trim()) return status.video.file.v;
    if (this.takes?.list?.box === box.id) {
      const inUse = this.takes.list.found?.box?.in_use?.created;
      if (typeof inUse === 'string' && inUse.trim()) return inUse;
    }
    return null;
  }

  patchCreatedMapFor(index) {
    const box = this.state?.boxes?.[index];
    if (!box) return null;
    const status = this.statusOf(box);
    const list = status?.patches ?? this.status?.patches;
    if (!list) return null;
    const map = {};
    if (Array.isArray(list)) {
      for (const item of list) {
        if (!item?.id) continue;
        const created = item.created || item.video?.file?.v;
        if (typeof created === 'string' && created.trim()) map[item.id] = created;
      }
    } else if (typeof list === 'object') {
      for (const [id, entry] of Object.entries(list)) {
        const created = typeof entry === 'string' ? entry : (entry?.created || entry?.video?.file?.v);
        if (typeof created === 'string' && created.trim()) map[id] = created;
      }
    }
    return Object.keys(map).length ? map : null;
  }

  syncSelectedIds() {
    this.selectedIds ??= new Set();
    const valid = new Set(this.state.boxes.map((box) => box.id));
    for (const id of [...this.selectedIds]) {
      if (!valid.has(id)) this.selectedIds.delete(id);
    }
    if (this.state.boxes.length) {
      this.selected = Math.max(0, Math.min(this.selected, this.state.boxes.length - 1));
      const cur = this.state.boxes[this.selected];
      if (cur && !this.selectedIds.size) this.selectedIds.add(cur.id);
    } else {
      this.selected = 0;
      this.selectedIds.clear();
    }
  }

  select(index) {
    if(index!==this.selected&&this.promptDraftsReady?.()===false)return;
    if (this.selected !== index) {
      if (this._reviseOverlayClipId && this._reviseOverlayClipId !== this.state.boxes[index]?.id) {
        this.closeReviseBoxesOverlay();
      }
      this.selectedShot = 1;
      this.picked = null;
    }
    this.selected = index;
    this.selectionAnchor = index;
    const box = this.state.boxes[index];
    this.selectedIds = box ? new Set([box.id]) : new Set();
    if (this._loraOpenForBox && box?.id !== this._loraOpenForBox) this._loraOpenForBox = null;
    this._runExpandedBatch(() => {
      if (!this.syncCompactTrackSelection()) this.renderTrack();
      this.renderPanel();
      if (!this.expandedTimeline?.active) this.renderHead();
      if (this.expandedTimeline?.active) this._castDirty = true;
      else this.cast.render();
      this.timelineIndex?.render?.({ skipRecompute: true });
    }, { selectionOnly: true });
    this.inspectClip();
  }

  selectClip(index, { shiftKey = false, ctrlKey = false, metaKey = false } = {}) {
    const box = this.state.boxes[index];
    if (!box) return;
    if (!shiftKey && !ctrlKey && !metaKey) return this.select(index);
    if (index !== this.selected && this.promptDraftsReady?.() === false) return;
    this.syncSelectedIds();
    if (shiftKey) {
      const anchor = Math.max(0, Math.min(this.selectionAnchor ?? this.selected, this.state.boxes.length - 1));
      let ordered;
      if (tracks.enabled(this.state) && this.state.boxes[anchor]?.track === box.track) {
        ordered = tracks.trackIndices(this.state, index);
      } else {
        ordered = this.state.boxes.map((_, i) => i);
      }
      const posA = ordered.indexOf(anchor);
      const posB = ordered.indexOf(index);
      const lo = Math.min(posA, posB);
      const hi = Math.max(posA, posB);
      const next = new Set(ctrlKey || metaKey ? this.selectedIds : []);
      if (lo >= 0 && hi >= 0) {
        for (let p = lo; p <= hi; p += 1) next.add(this.state.boxes[ordered[p]].id);
      } else {
        next.add(box.id);
      }
      this.selectedIds = next;
      this.selected = index;
      this.selectedShot = 1;
      this.picked = null;
    } else {
      if (this.selectedIds.has(box.id)) {
        if (this.selectedIds.size > 1) {
          this.selectedIds.delete(box.id);
          if (this.selected === index) {
            const fallback = this.state.boxes.findIndex((b) => this.selectedIds.has(b.id));
            if (fallback >= 0) this.selected = fallback;
          }
        }
      } else {
        this.selectedIds.add(box.id);
        this.selected = index;
        this.selectionAnchor = index;
        this.selectedShot = 1;
        this.picked = null;
      }
    }
    if (this._loraOpenForBox && (this.selectedIds.size > 1 || this.state.boxes[this.selected]?.id !== this._loraOpenForBox)) {
      this._loraOpenForBox = null;
    }
    this._runExpandedBatch(() => {
      this.renderTrack();
      this.renderPanel();
      if (!this.expandedTimeline?.active) this.renderHead();
      if (this.expandedTimeline?.active) this._castDirty = true;
      else this.cast.render();
      this.timelineIndex?.render?.({ skipRecompute: true });
    }, { selectionOnly: true });
    this.inspectClip();
  }

  setSelectedIds(ids, primaryIndex = null) {
    const valid = new Set(this.state.boxes.map((b) => b.id));
    const filtered = [...ids].filter((id) => valid.has(id));
    if (!filtered.length) return;
    this.selectedIds = new Set(filtered);
    const nextPrimary = primaryIndex != null && primaryIndex >= 0 && primaryIndex < this.state.boxes.length
      ? primaryIndex
      : this.state.boxes.findIndex((b) => this.selectedIds.has(b.id));
    if (nextPrimary >= 0) {
      if (this.selected !== nextPrimary) {
        this.selectedShot = 1;
        this.picked = null;
      }
      this.selected = nextPrimary;
      this.selectionAnchor = nextPrimary;
    }
    if (this._loraOpenForBox && (this.selectedIds.size > 1 || this.state.boxes[this.selected]?.id !== this._loraOpenForBox)) {
      this._loraOpenForBox = null;
    }
    this._runExpandedBatch(() => {
      this.renderTrack();
      this.renderPanel();
      if (!this.expandedTimeline?.active) this.renderHead();
      if (this.expandedTimeline?.active) this._castDirty = true;
      else this.cast.render();
      this.timelineIndex?.render?.({ skipRecompute: true });
    }, { selectionOnly: true });
    this.inspectClip();
  }

  applyFilterDimming() {
    const matchSet = this.timelineIndex?.getMatchSet?.() ?? null;
    for (const item of this.trackEl?.children ?? []) {
      if (!item.classList?.contains?.('h3ct-box')) continue;
      const boxId = item.dataset?.boxId ?? '';
      const dimmed = Boolean(matchSet && boxId && !matchSet.has(boxId));
      item.classList.toggle('h3ct-dimmed', dimmed);
      item.dataset.filterMatch = !matchSet ? '' : (dimmed ? '0' : '1');
    }
    for (const row of this.trackEditor?.rows?.children ?? []) {
      for (const child of row.children ?? []) {
        if (!child.classList?.contains?.('h3ct-track-body')) continue;
        for (const item of child.children ?? []) {
          if (!item.classList?.contains?.('h3ct-track-clip')) continue;
          const boxId = item.dataset?.boxId ?? '';
          const dimmed = Boolean(matchSet && boxId && !matchSet.has(boxId));
          item.classList.toggle('h3ct-dimmed', dimmed);
          item.dataset.filterMatch = !matchSet ? '' : (dimmed ? '0' : '1');
        }
      }
    }
    this.expandedTimeline?.applyFilterDimming?.();
  }

  scrollCompactToFrame(frame) {
    const lane = this.laneEl;
    if (!lane) return;
    const span = Math.max(1, this.span ?? this.defaultSpan());
    const frac = Math.max(0, Math.min(1, (Number(frame) || 0) / span));
    const scrollW = lane.scrollWidth || 0;
    const clientW = lane.clientWidth || 0;
    if (scrollW > clientW && clientW > 0) {
      lane.scrollLeft = Math.max(0, Math.round(frac * scrollW - clientW * 0.5));
    }
  }

  jumpToClip(index) {
    const box = this.state?.boxes?.[index];
    if (!box) return;
    this.select(index);
    const renderIndex = model.buildAudioIndex(this.state);
    const startFrame = renderIndex.trackIndex?.startById?.get(box.id) ?? 0;
    this.seekPlayheadTo(startFrame);
    if (this.expandedTimeline?.active) {
      this.expandedTimeline.scrollToClip?.(box.id);
    } else {
      this.scrollCompactToFrame(startFrame);
      let item = [...(this.trackEl?.children ?? [])].find((n) => n.classList?.contains?.('h3ct-box') && n.dataset?.boxId === box.id) ?? null;
      if (!item) {
        for (const row of this.trackEditor?.rows?.children ?? []) {
          for (const child of row.children ?? []) {
            if (!child.classList?.contains?.('h3ct-track-body')) continue;
            const found = [...(child.children ?? [])].find((n) => n.classList?.contains?.('h3ct-track-clip') && n.dataset?.boxId === box.id);
            if (found) { item = found; break; }
          }
          if (item) break;
        }
      }
      item?.scrollIntoView?.({ inline: 'center', block: 'nearest' });
    }
  }

  setRippleMarkers(enabled) {
    this.rippleMarkers = Boolean(enabled);
    model.setMarkerRipple(this.state, this.rippleMarkers);
    this._syncRippleMarkersButtons();
    return this.rippleMarkers;
  }

  _syncRippleMarkersButtons() {
    const pressed = String(this.rippleMarkers !== false);
    this.rippleMarkersButton?.setAttribute?.('aria-pressed', pressed);
  }

  jumpToMarker(frame) {
    const maxFrame = Math.max(0, model.totalFrames(this.state) - 1);
    const target = Math.max(0, Math.min(maxFrame, Math.round(Number(frame) || 0)));
    this.seekPlayheadTo(target);
    if (this.expandedTimeline?.active) {
      this.expandedTimeline.scrollToFrame?.(target);
    } else {
      this.scrollCompactToFrame(target);
    }
  }

  addBox() {
    if(this.promptDraftsReady?.()===false)return;
    if(tracks.enabled(this.state))return this.trackEditor.addClip();
    this.selected = model.addBox(this.state, this.host.context());
    this.selectionAnchor = this.selected;
    this.selectedIds = this.box() ? new Set([this.box().id]) : new Set();
    this.commit();
    this.inspectClip({reveal: !this.expandedTimeline?.active});
  }

  // Moves the selected clip (or multi-selected group). A Continue clip that lands after a clip with several videos must become a Cut, so that
  // is asked first.
  move(delta) {
    if(this.promptDraftsReady?.()===false)return;
    if(this.readOnly.length)return;
    if(tracks.enabled(this.state))return this.trackEditor.move(delta);
    this.syncSelectedIds();
    const context = this.host.context();
    const indices = this.state.boxes.map((b, i) => (this.selectedIds.has(b.id) ? i : -1)).filter((i) => i >= 0);
    if (indices.length > 1) {
      const step = delta < 0 ? -1 : 1;
      if ((step < 0 && indices[0] === 0) || (step > 0 && indices.at(-1) >= this.state.boxes.length - 1)) return;
      const trial = model.parseState(model.serialize(this.state));
      const order = step < 0 ? indices : [...indices].reverse();
      for (const idx of order) model.moveBox(trial, idx, step, context);
      const stacked = trial.boxes.findIndex((box, index) => videoLayers.continueAfterStack(trial, index));
      const ripple = this.rippleMarkers !== false;
      const beforeMarkers = ripple && this.state.markers?.length ? model.snapshotClipPlacements(this.state) : null;
      this.host.undoStep?.();
      model.withSuppressedMarkerReconcile(this.state, () => {
        for (const idx of order) model.moveBox(this.state, idx, step, context);
        if (stacked >= 0) this.state.boxes[stacked + 1].cut = true;
      });
      if (beforeMarkers) model.reconcileMarkers(this.state, beforeMarkers, { ripple });
      else if (this.state.markers?.length) model.clampMarkers(this.state);
      this.selected = Math.max(0, Math.min(this.state.boxes.length - 1, this.selected + step));
      this.selectionAnchor = this.selected;
      this.commit();
      this.host.undoStep?.();
      this.inspectClip();
      if (stacked >= 0) this.host.showUndoToast?.(`Switched clip ${stacked + 2} to Cut after reorder`);
      return;
    }
    const target = this.selected + delta;
    if (target < 0 || target >= this.state.boxes.length) return;
    const trial = model.parseState(model.serialize(this.state));
    model.moveBox(trial, this.selected, delta, context);
    const stacked = trial.boxes.findIndex((box, index) => videoLayers.continueAfterStack(trial, index));
    this.host.undoStep?.();
    this.selected = model.moveBox(this.state, this.selected, delta, context);
    this.selectionAnchor = this.selected;
    if (stacked >= 0) this.state.boxes[stacked + 1].cut = true;
    this.commit();
    this.host.undoStep?.();
    this.inspectClip();
    if (stacked >= 0) this.host.showUndoToast?.(`Switched clip ${stacked + 2} to Cut after reorder`);
  }

  clearSelection() {
    this.syncSelectedIds();
    if (!this.state.boxes.length) return;
    this.select(this.selected);
  }

  inspectTrackLocks(target = this.selected) {
    const boxes = this.state?.boxes ?? [];
    const resolveIndex = (item) => {
      if (Number.isInteger(item)) return item >= 0 && item < boxes.length ? item : -1;
      if (typeof item === 'string') return boxes.findIndex((b) => b?.id === item);
      if (item && typeof item === 'object') {
        if (Number.isInteger(item.index) && item.index >= 0 && item.index < boxes.length) return item.index;
        if (item.box) return resolveIndex(item.box);
        if (item.id) return boxes.findIndex((b) => b?.id === item.id);
      }
      return -1;
    };

    if (target && typeof target === 'object' && !Array.isArray(target) && target.trackId && !target.box && !target.id) {
      const locked = tracks.isTrackLocked(this.state, target.trackId);
      const track = tracks.findTrack(this.state, target.trackId);
      const name = track?.name || target.trackId;
      const message = locked ? tracks.trackLockedMessage(this.state, target.trackId) : '';
      return {
        locked,
        allLocked: locked,
        lockedIndices: [],
        unlockedIndices: [],
        lockedTrackIds: locked ? [target.trackId] : [],
        lockedTrackNames: locked ? [name] : [],
        message,
        skippedMessage: '',
      };
    }

    const rawList = Array.isArray(target) ? target : (target == null ? [] : [target]);
    const seen = new Set();
    const lockedIndices = [];
    const unlockedIndices = [];
    const lockedTrackIdSet = new Set();
    const lockedTrackNameSet = new Set();

    for (const item of rawList) {
      const idx = resolveIndex(item);
      if (idx < 0 || seen.has(idx)) continue;
      seen.add(idx);
      const box = boxes[idx];
      if (tracks.isBoxOnLockedTrack(this.state, box)) {
        lockedIndices.push(idx);
        const track = tracks.trackForBox(this.state, box);
        if (track?.id) lockedTrackIdSet.add(track.id);
        lockedTrackNameSet.add(track?.name || box?.track || 'Locked track');
      } else {
        unlockedIndices.push(idx);
      }
    }

    const lockedTrackIds = [...lockedTrackIdSet];
    const lockedTrackNames = [...lockedTrackNameSet];
    const locked = lockedIndices.length > 0;
    const allLocked = lockedIndices.length > 0 && unlockedIndices.length === 0;
    let message = '';
    if (locked) {
      if (lockedTrackIds.length === 1) {
        message = tracks.trackLockedMessage(this.state, lockedTrackIds[0]);
      } else {
        message = `Tracks (${lockedTrackNames.join(', ')}) are locked. Unlock them to edit.`;
      }
    }
    let skippedMessage = '';
    if (lockedIndices.length > 0 && unlockedIndices.length > 0) {
      const clipLabel = `${lockedIndices.length} clip${lockedIndices.length === 1 ? '' : 's'}`;
      const trackLabel = lockedTrackNames.length === 1
        ? `locked track (${lockedTrackNames[0]})`
        : `locked tracks (${lockedTrackNames.join(', ')})`;
      skippedMessage = `Skipped ${clipLabel} on ${trackLabel}.`;
    }
    return {
      locked,
      allLocked,
      lockedIndices,
      unlockedIndices,
      lockedTrackIds,
      lockedTrackNames,
      message,
      skippedMessage,
    };
  }

  isSelectedClipOnLockedTrack() {
    const box = this.box?.();
    return Boolean(box && tracks.isBoxOnLockedTrack(this.state, box));
  }

  selectedClipLockMessage() {
    const box = this.box?.();
    if (!box || !tracks.isBoxOnLockedTrack(this.state, box)) return '';
    return tracks.trackLockedMessage(this.state, box.track);
  }

  notifyTrackLocked(trackIdOrMessage, { statusToast = false } = {}) {
    const raw = String(trackIdOrMessage ?? '').trim();
    const isTrackId = raw && tracks.findTrack(this.state, raw) != null;
    const msg = isTrackId
      ? tracks.trackLockedMessage(this.state, raw)
      : (raw || tracks.trackLockedMessage(this.state, null));
    this.followNote = msg;
    this.renderHint?.();
    if (statusToast) {
      this.host?.showStatusToast?.(msg, { error: true });
    } else if (typeof this.host?.showToast === 'function') {
      this.host.showToast(msg);
    } else {
      this.host?.showStatusToast?.(msg, { error: true });
    }
    return msg;
  }

  guardTrackLock(target = this.selected, { notify = true } = {}) {
    const info = this.inspectTrackLocks(target);
    if (!info.locked) return true;
    if (notify) this.notifyTrackLocked(info.message);
    return false;
  }

  applyBulkMutation(mutator) {
    if (this.readOnly.length || this.promptDraftsReady?.() === false) return false;
    this.flushTyping?.();
    this.syncSelectedIds();
    const indices = selectedBoxIndices(this.state, this.selectedIds);
    if (!indices.length) return false;
    const lockInfo = this.inspectTrackLocks(indices);
    if (lockInfo.allLocked) {
      this.notifyTrackLocked(lockInfo.message);
      this.bulkInspector?.setNotice?.(lockInfo.message, true);
      return false;
    }
    const targetIndices = lockInfo.unlockedIndices;
    if (!targetIndices.length) return false;
    const before = model.serialize(this.state);
    try {
      mutator(targetIndices, lockInfo);
    } catch {
      this.state = model.parseState(before);
      this.syncSelectedIds();
      this.renderPanel();
      return false;
    }
    const after = model.serialize(this.state);
    const changed = after !== before;
    if (changed) {
      this.host.undoStep?.();
      if (this.commit() === false) {
        this.state = model.parseState(before);
        this.syncSelectedIds();
        this.renderPanel();
        return false;
      }
      this.host.undoStep?.();
    } else {
      this.renderPanel();
    }
    if (lockInfo.skippedMessage) {
      const existingNotice = String(this.bulkInspector?.noticeText ?? '').trim();
      const combined = existingNotice && !existingNotice.includes(lockInfo.skippedMessage)
        ? `${existingNotice} ${lockInfo.skippedMessage}`
        : lockInfo.skippedMessage;
      this.bulkInspector?.setNotice?.(combined, true);
      this.host?.showStatusToast?.(lockInfo.skippedMessage, { error: true });
    }
    return changed;
  }

  copyAttributes() {
    this.syncSelectedIds();
    const attrs = extractClipAttributes(this.state, this.selected);
    if (!attrs) return null;
    this.attributeClipboard = attrs;
    const message = `Copied attributes from Clip ${this.selected + 1}.`;
    this.bulkInspector?.setNotice(message, false);
    this.host?.showStatusToast?.(message);
    if (this.selectedIds.size > 1) this.bulkInspector?.render();
    if (this.expandedTimeline?.active) this.expandedTimeline.render();
    return attrs;
  }

  async pasteAttributes({ groups = null, skipDialog = false, opener = null } = {}) {
    if (this.readOnly.length || this.promptDraftsReady?.() === false) return false;
    if (!this.attributeClipboard) {
      const emptyMsg = 'Copy attributes from a clip first (Ctrl/Cmd+Shift+C).';
      this.bulkInspector?.setNotice(emptyMsg, false);
      this.host?.showStatusToast?.(emptyMsg);
      return false;
    }
    this.syncSelectedIds();
    const indices = selectedBoxIndices(this.state, this.selectedIds);
    if (!indices.length) return false;
    const initialLock = this.inspectTrackLocks(indices);
    if (initialLock.allLocked) {
      this.notifyTrackLocked(initialLock.message);
      this.bulkInspector?.setNotice?.(initialLock.message, true);
      return false;
    }
    let chosenGroups = groups;
    if (!skipDialog && !chosenGroups) {
      const result = await openPasteAttributesDialog({
        clipboard: this.attributeClipboard,
        targetCount: initialLock.unlockedIndices.length,
        opener: opener ?? (typeof document !== 'undefined' && document.activeElement?.tagName === 'BUTTON' ? document.activeElement : null),
      });
      if (!result || result.action !== 'paste' || !result.groups?.length) return false;
      chosenGroups = result.groups;
      if (this.readOnly.length || this.promptDraftsReady?.() === false) return false;
    }
    if (!chosenGroups?.length) return false;
    const liveIndices = selectedBoxIndices(this.state, this.selectedIds);
    const liveLock = this.inspectTrackLocks(liveIndices);
    if (liveLock.allLocked) {
      this.notifyTrackLocked(liveLock.message);
      this.bulkInspector?.setNotice?.(liveLock.message, true);
      return false;
    }
    let notes = [];
    let appliedCount = 0;
    const changed = this.applyBulkMutation((targetIndices) => {
      appliedCount = targetIndices.length;
      const res = applyPasteAttributes(this.state, targetIndices, this.attributeClipboard, chosenGroups, this.host.context());
      notes = res.notes ?? [];
      return res.changed;
    });
    if (liveLock.skippedMessage && !notes.includes(liveLock.skippedMessage)) {
      notes = [...notes, liveLock.skippedMessage];
    }
    const count = appliedCount || liveLock.unlockedIndices.length;
    const summary = `Pasted attributes onto ${count} clip${count === 1 ? '' : 's'}.`;
    if (changed) {
      const hadNotes = notes.length > 0;
      this.host?.showUndoToast?.(summary, {
        onUndo: () => {
          if (hadNotes) this.host?.hideStatusToast?.();
          this.bulkInspector?.clearNotice?.();
          this.host?.undo?.();
        },
      });
    }
    if (notes.length) {
      const noteText = notes.join(' ');
      this.bulkInspector?.setNotice(noteText, true);
      this.host?.showStatusToast?.(noteText, { error: true });
    } else if (changed) {
      this.bulkInspector?.setNotice(summary, false);
    } else {
      const noopMsg = 'No attributes changed.';
      this.bulkInspector?.setNotice(noopMsg, false);
      this.host?.showStatusToast?.(noopMsg);
    }
    if (this.selectedIds.size > 1) this.bulkInspector?.render();
    return changed;
  }

  duplicate() {
    if (this.readOnly.length || this.promptDraftsReady?.() === false) return;
    if (tracks.enabled(this.state)) return this.trackEditor.duplicate();
    this.syncSelectedIds();
    const indices = selectedBoxIndices(this.state, this.selectedIds);
    if (indices.length > 1) {
      const context = this.host.context();
      const ripple = this.rippleMarkers !== false;
      const beforeMarkers = ripple && this.state.markers?.length ? model.snapshotClipPlacements(this.state) : null;
      const snapshots = indices.map((idx) => structuredClone(this.state.boxes[idx]));
      const insertAt = indices[indices.length - 1] + 1;
      const newIds = [];
      this.host.undoStep?.();
      for (let i = 0; i < snapshots.length; i += 1) {
        const copy = { ...snapshots[i], id: model.newId(this.state), seed: model.newSeed(), cut: false };
        delete copy.new_scene;
        delete copy.loop_to_start;
        if (copy.layers?.length) {
          copy.cut = true;
          const ids = new Map();
          for (const layer of copy.layers) {
            const id = model.newId(this.state);
            ids.set(layer.id, id);
            Object.assign(layer, { id, seed: model.newSeed() });
          }
          const sw = copy.switch;
          sw.cuts = sw.cuts.map((cut) => ({ ...cut, to: ids.get(cut.to) ?? copy.id }));
          if (ids.has(sw.sound)) sw.sound = ids.get(sw.sound);
          if (sw.align) {
            sw.align = Object.fromEntries(Object.entries(sw.align).map(([video, shift]) => [ids.get(video) ?? copy.id, shift]));
          }
        }
        if (copy.patches?.length) {
          for (const patch of copy.patches) {
            patch.id = model.newPatchId(this.state);
            delete patch.active_take;
          }
        }
        this.state.boxes.splice(insertAt + i, 0, copy);
        newIds.push(copy.id);
      }
      model.normalize(this.state, context);
      if (beforeMarkers) model.reconcileMarkers(this.state, beforeMarkers, { ripple });
      else if (this.state.markers?.length) model.clampMarkers(this.state);
      this.selected = insertAt;
      this.selectionAnchor = insertAt;
      this.selectedIds = new Set(newIds);
      this.picked = null;
      this.commit();
      this.host.undoStep?.();
      this.inspectClip();
      return;
    }
    this.selected = model.duplicateBox(this.state, this.selected, this.host.context());
    this.selectionAnchor = this.selected;
    this.selectedIds = this.box() ? new Set([this.box().id]) : new Set();
    this.commit();
    this.inspectClip();
  }

  remove() {
    return this.deleteSelected({ lift: false });
  }

  _shouldSavePreDestructiveSnapshot() {
    const projectStore = this.host?.projectStore;
    if (!projectStore?.projectId) return false;
    if (typeof projectStore.isPreDestructiveEnabled === 'function' && !projectStore.isPreDestructiveEnabled()) {
      return false;
    }
    return typeof projectStore.saveSafetyCheckpoint === 'function'
      || typeof projectStore.saveCheckpoint === 'function';
  }

  _triggerPreDestructiveSnapshot(name, timelineSnapshot = null, { throwOnError = false, sequence = null } = {}) {
    const projectStore = this.host?.projectStore;
    if (!projectStore?.projectId) return Promise.resolve(null);
    if (typeof projectStore.isPreDestructiveEnabled === 'function' && !projectStore.isPreDestructiveEnabled()) {
      return Promise.resolve(null);
    }
    const seq = sequence ?? (this.host?.sequenceName?.() ?? '');
    const timeline = timelineSnapshot ?? model.serialize(this.state);
    const payload = { timeline, sequence: seq, kind: 'pre_destructive' };
    try {
      const promise = typeof projectStore.saveSafetyCheckpoint === 'function'
        ? projectStore.saveSafetyCheckpoint(name, { timeline, sequence: seq }, { throwOnError })
        : (typeof projectStore.saveCheckpoint === 'function'
          ? projectStore.saveCheckpoint(name, payload)
          : null);
      if (!promise || typeof promise.then !== 'function') {
        if (throwOnError) return Promise.reject(new Error('Safety checkpoint could not be started.'));
        return Promise.resolve(null);
      }
      return promise.then((res) => {
        if (throwOnError && (!res || res.ok === false)) {
          throw new Error(res?.error || 'Safety checkpoint was not saved.');
        }
        return res;
      }, (err) => {
        if (throwOnError) throw err;
        console.warn('[h3c] Pre-destructive safety snapshot failed:', err);
        return null;
      });
    } catch (err) {
      if (throwOnError) return Promise.reject(err);
      console.warn('[h3c] Pre-destructive safety snapshot failed:', err);
      return Promise.resolve(null);
    }
  }

  _commitDeleteSelected({ lift = false, targetIds = [] } = {}) {
    if (!targetIds.length) return false;
    const targets = targetIds.map((id) => this.state.boxes.findIndex((b) => b.id === id)).filter((i) => i >= 0);
    if (!targets.length) return false;
    const multiVideo = targets.filter((idx) => (this.state.boxes[idx]?.layers?.length ?? 0) > 0);
    const undoMsg = multiVideo.length
      ? (targets.length === 1
        ? `Deleted clip ${targets[0] + 1} and its ${1 + this.state.boxes[targets[0]].layers.length} videos`
        : `Deleted ${targets.length} clips (${multiVideo.length} with multiple videos)`)
      : '';
    if (tracks.enabled(this.state)) {
      const ok = this.trackEditor.deleteSelected({ lift, ids: targetIds });
      if (ok && undoMsg) this.host.showUndoToast?.(undoMsg);
      return ok;
    }
    this.picked = null;
    this.host.undoStep?.();
    const descending = [...targets].sort((a, b) => b - a);
    let nextSel = Math.min(...targets);
    for (const idx of descending) {
      nextSel = Math.max(0, model.removeBox(this.state, idx, this.host.context()));
    }
    this.selected = Math.max(0, Math.min(nextSel, this.state.boxes.length - 1));
    this.selectionAnchor = this.selected;
    this.selectedIds = this.box() ? new Set([this.box().id]) : new Set();
    this.commit();
    this.host.undoStep?.();
    this.inspectClip();
    if (undoMsg) this.host.showUndoToast?.(undoMsg);
    return true;
  }

  deleteSelected({ lift = false } = {}) {
    if (this.promptDraftsReady?.() === false) return false;
    if (this.readOnly.length) return false;
    if (this._pendingSafetyDeleteToken) return false;
    this.syncSelectedIds();
    const targetIds = this.selectedIds.size
      ? [...this.selectedIds]
      : (this.box() ? [this.box().id] : []);
    if (!targetIds.length) return false;
    const targets = targetIds.map((id) => this.state.boxes.findIndex((b) => b.id === id)).filter((i) => i >= 0);
    if (!targets.length) return false;
    const multiVideo = targets.filter((idx) => (this.state.boxes[idx]?.layers?.length ?? 0) > 0);
    if ((targets.length >= 2 || multiVideo.length > 0) && this._shouldSavePreDestructiveSnapshot()) {
      const projectStore = this.host.projectStore;
      const capturedProjectId = projectStore.projectId;
      const capturedBindGen = typeof projectStore._bindGen === 'number' ? projectStore._bindGen : null;
      const capturedState = this.state;
      const capturedEditRevision = this.editRevision ?? 0;
      const capturedTargetIds = [...targetIds];
      const capturedSequence = this.host?.sequenceName?.() ?? '';
      const preDeleteTimeline = model.serialize(this.state);
      const label = targets.length >= 2
        ? `Before delete ${targets.length} clips`
        : `Before delete Clip ${targets[0] + 1}`;
      const token = Symbol('safety-delete');
      this._pendingSafetyDeleteToken = token;
      const isStillBound = () => (
        this._pendingSafetyDeleteToken === token
        && this.state === capturedState
        && this.host?.projectStore === projectStore
        && projectStore.projectId === capturedProjectId
        && (capturedBindGen === null || typeof projectStore._bindGen !== 'number' || projectStore._bindGen === capturedBindGen)
      );
      return (async () => {
        try {
          await this._triggerPreDestructiveSnapshot(label, preDeleteTimeline, {
            throwOnError: true,
            sequence: capturedSequence,
          });
          if (!isStillBound()) return false;
          if (this.readOnly.length || this.promptDraftsReady?.() === false) return false;
          if ((this.editRevision ?? 0) !== capturedEditRevision || model.serialize(this.state) !== preDeleteTimeline) {
            this.followNote = 'Timeline changed while saving safety checkpoint — delete canceled.';
            this.renderHint();
            return false;
          }
          return this._commitDeleteSelected({ lift, targetIds: capturedTargetIds });
        } catch (err) {
          console.warn('[h3c] Pre-destructive safety snapshot failed:', err);
          if (isStillBound()) {
            const detail = formatUserError(err, 'Could not save safety checkpoint before deleting.');
            const message = `Safety checkpoint failed — clips were not deleted (${detail}).`;
            this.followNote = message;
            this.renderHint();
            if (typeof this.host?.showErrorNotice === 'function') {
              this.host.showErrorNotice(message);
            } else {
              this.host?.studio?.showErrorNotice?.(message);
            }
          }
          return false;
        } finally {
          if (this._pendingSafetyDeleteToken === token) {
            this._pendingSafetyDeleteToken = null;
          }
        }
      })();
    }
    return this._commitDeleteSelected({ lift, targetIds });
  }

  // Range [In, Out], Snapped 17f Patch Window, Split / Branch / Freeze & Edit Chunk Routing

  activeRange() {
    if (!Number.isFinite(this.rangeIn) || !Number.isFinite(this.rangeOut)) return null;
    const a = Math.max(0, Math.round(Math.min(this.rangeIn, this.rangeOut)));
    const b = Math.max(0, Math.round(Math.max(this.rangeIn, this.rangeOut)));
    return b > a ? { inFrame: a, outFrame: b } : null;
  }

  notifyRangeChanged() {
    this.renderTrack();
    const detail = { range: this.activeRange(), rangeIn: this.rangeIn, rangeOut: this.rangeOut, loop: this.loopRange };
    (this.trackEl.isConnected ? this.trackEl : this.root).dispatchEvent(
      new CustomEvent('h3c-range-changed', { bubbles: true, detail }));
  }

  setRangeIn(frame = this.playheadFrame ?? 0) {
    const total = Math.max(0, model.totalFrames(this.state));
    const f = Math.max(0, Math.min(total, Math.round(Number(frame) || 0)));
    this.rangeIn = f;
    if (Number.isFinite(this.rangeOut) && this.rangeOut <= f) this.rangeOut = null;
    this.notifyRangeChanged();
    return this.activeRange();
  }

  setRangeOut(frame = this.playheadFrame ?? 0) {
    const total = Math.max(0, model.totalFrames(this.state));
    const f = Math.max(0, Math.min(total, Math.round(Number(frame) || 0)));
    this.rangeOut = f;
    if (Number.isFinite(this.rangeIn) && this.rangeIn >= f) this.rangeIn = null;
    this.notifyRangeChanged();
    return this.activeRange();
  }

  setRange(inFrame, outFrame) {
    const total = Math.max(0, model.totalFrames(this.state));
    const a = Math.max(0, Math.min(total, Math.round(Number(inFrame) || 0)));
    const b = Math.max(0, Math.min(total, Math.round(Number(outFrame) || 0)));
    this.rangeIn = Math.min(a, b);
    this.rangeOut = Math.max(a, b);
    if (this.rangeOut <= this.rangeIn) this.rangeOut = null;
    this.notifyRangeChanged();
    return this.activeRange();
  }

  clearRange() {
    this.rangeIn = null;
    this.rangeOut = null;
    this.notifyRangeChanged();
  }

  classifyActiveRange(range = this.activeRange(), { trackId: overrideTrackId = null } = {}) {
    if (!range) return null;
    const trackId = overrideTrackId ?? (tracks.enabled(this.state) ? this.trackEditor?.selectedTrack : null);
    let res = model.classifyRangeSelection(this.state, range.inFrame, range.outFrame, { trackId });
    if (trackId && res.kind === 'multi' && !res.indices.length) {
      res = model.classifyRangeSelection(this.state, range.inFrame, range.outFrame);
    }
    return res;
  }

  snappedWindowForRange(classification) {
    if (classification?.kind !== 'clip') return null;
    const idx = classification.boxIndex;
    const box = this.state.boxes[idx];
    if (!box) return null;
    const rendered = model.renderedFrames(this.state, idx);
    const context = model.isFresh(this.state, idx) ? 0 : (this.host.context?.() ?? 39);
    const carryBudget = Math.max(model.GRID_BASE, this.host.context?.() ?? 39);
    try {
      return model.computeSnappedPatchWindow(
        rendered,
        context,
        classification.localIn,
        classification.localOut,
        'keep_ending',
        carryBudget,
        model.maxFrames(this.state),
      );
    } catch {
      return null;
    }
  }

  locateClipAtFrame(globalFrame = this.playheadFrame, { preferSplitInterior = false, boxIndex = null } = {}) {
    if (!this.state.boxes.length || !Number.isFinite(globalFrame)) return null;
    const f = Math.round(globalFrame);
    const duration = (item, i) => model.visibleFrames(this.state, i);
    const spans = tracks.placements(this.state, duration).map((p, index) => ({ ...p, index }));
    const isEnabled = (p) => Boolean(p && this.state.boxes[p.index]?.disabled !== true);
    const inInterior = (p) => isEnabled(p) && p.start < f && f < p.end;
    const inClosed = (p) => isEnabled(p) && p.start <= f && f <= p.end;
    let hit = null;
    if (boxIndex != null) {
      const explicitSpan = Number.isInteger(boxIndex) && boxIndex >= 0 && boxIndex < spans.length ? spans[boxIndex] : null;
      if (explicitSpan && (preferSplitInterior ? inInterior(explicitSpan) : inClosed(explicitSpan))) {
        hit = explicitSpan;
      } else {
        return null;
      }
    }
    if (!hit) {
      const selSpan = spans[this.selected];
      if (selSpan && (preferSplitInterior ? inInterior(selSpan) : inClosed(selSpan))) {
        hit = selSpan;
      }
    }
    if (!hit && tracks.enabled(this.state)) {
      const visible = tracks.visibleSpans(this.state, duration);
      const visHit = visible.find((s) => s.id && (preferSplitInterior ? (s.start < f && f < s.end) : (s.start <= f && f <= s.end)));
      if (visHit) {
        const candidate = spans.find((p) => p.id === visHit.id) ?? null;
        if (candidate && isEnabled(candidate)) hit = candidate;
      }
    }
    if (!hit) {
      hit = spans.find(preferSplitInterior ? inInterior : inClosed) ?? spans.find(inClosed) ?? null;
    }
    if (!hit) return null;
    const box = this.state.boxes[hit.index];
    const localFrame = model.timelineOffsetToSourceFrame(this.state, hit.index, f - hit.start);
    return { index: hit.index, box, start: hit.start, end: hit.end, localFrame };
  }

  splitAtPlayhead(globalFrame = this.playheadFrame, { boxIndex = null } = {}) {
    if (this.readOnly.length || this.promptDraftsReady?.() === false) return null;
    const target = this.locateClipAtFrame(globalFrame, { preferSplitInterior: true, boxIndex });
    if (!target) {
      this.followNote = 'Move the playhead inside a clip to split it.';
      this.renderHint();
      return null;
    }
    if (typeof this.guardTrackLock === 'function') {
      if (!this.guardTrackLock(target.box)) return null;
    } else if (tracks.isBoxOnLockedTrack(this.state, target.box)) {
      return null;
    }
    try {
      const activeTake = this.activeTakeCreatedFor(target.index);
      const patchMap = this.patchCreatedMapFor(target.index);
      this.host.undoStep?.();
      const res = model.splitClipAt(this.state, target.index, target.localFrame, activeTake, patchMap);
      this.selected = res.rightIndex;
      this.selectionAnchor = res.rightIndex;
      this.selectedIds = new Set([res.rightId]);
      this.commit();
      this.host.undoStep?.();
      this.inspectClip();
      return res;
    } catch (error) {
      this.followNote = error?.message ?? String(error);
      this.renderHint();
      return null;
    }
  }

  branchAtPlayhead(globalFrame = this.playheadFrame, options = {}) {
    if (this.readOnly.length || this.promptDraftsReady?.() === false) return null;
    const target = this.locateClipAtFrame(globalFrame, { preferSplitInterior: false });
    if (!target) {
      this.followNote = 'Move the playhead inside a clip to branch from it.';
      this.renderHint();
      return null;
    }
    if (!this.guardTrackLock(target.box)) return null;
    try {
      const activeTake = this.activeTakeCreatedFor(target.index);
      const patchMap = this.patchCreatedMapFor(target.index);
      this.host.undoStep?.();
      const res = model.branchFromFrame(this.state, target.index, target.localFrame, this.host.context?.() ?? 39, {
        activeTakeCreated: activeTake,
        patchCreatedById: patchMap,
        ...options,
      });
      this.selected = res.branchIndex;
      this.selectionAnchor = res.branchIndex;
      this.selectedIds = new Set([res.branchId]);
      this.commit();
      this.host.undoStep?.();
      this.inspectClip();
      return res;
    } catch (error) {
      this.followNote = error?.message ?? String(error);
      this.renderHint();
      return null;
    }
  }

  insertFreezeAtPlayhead(globalFrame = this.playheadFrame, frames = model.FPS) {
    if (this.readOnly.length || this.promptDraftsReady?.() === false) return null;
    const target = this.locateClipAtFrame(globalFrame, { preferSplitInterior: false });
    if (!target) {
      this.followNote = 'Move the playhead inside a rendered clip to insert a freeze frame.';
      this.renderHint();
      return null;
    }
    if (!this.guardTrackLock(target.box)) return null;
    try {
      const activeTake = this.activeTakeCreatedFor(target.index);
      const patchMap = this.patchCreatedMapFor(target.index);
      this.host.undoStep?.();
      const res = model.insertFreezeFrame(this.state, target.index, target.localFrame, activeTake, frames, {
        patchCreatedById: patchMap,
        context: this.host.context?.(),
      });
      this.selected = res.freezeIndex;
      this.selectionAnchor = res.freezeIndex;
      this.selectedIds = new Set([res.freezeId]);
      this.commit();
      this.host.undoStep?.();
      this.inspectClip();
      return res;
    } catch (error) {
      this.followNote = error?.message ?? String(error);
      this.renderHint();
      return null;
    }
  }

  // Opens Bridge settings on cross-cut [In, Out] seams, or creates/opens an ai_chunk patch on single-clip ranges.
  // NEVER auto-queues GPU renders.
  editChunkFromRange({ inFrame = null, outFrame = null, overlapChoice = 'bypass' } = {}) {
    if (this.promptDraftsReady?.() === false) return { routed: 'none', reason: 'drafts' };
    let range = (Number.isFinite(inFrame) && Number.isFinite(outFrame) && outFrame > inFrame)
      ? { inFrame: Math.round(inFrame), outFrame: Math.round(outFrame) }
      : this.activeRange();
    let fallbackTrackId = null;
    if (!range) {
      const box = this.box();
      if (!box) return { routed: 'none', reason: 'empty' };
      const start = tracks.startFrame(this.state, box.id, (item, i) => model.visibleFrames(this.state, i));
      const vis = model.visibleFrames(this.state, this.selected);
      if (!(vis > 0)) return { routed: 'none', reason: 'empty' };
      range = { inFrame: start, outFrame: start + vis };
      fallbackTrackId = tracks.enabled(this.state) ? (box.track ?? null) : null;
    }
    const cls = this.classifyActiveRange(range, { trackId: fallbackTrackId });
    if (!cls) return { routed: 'none', reason: 'invalid' };

    if (cls.kind === 'seam') {
      const afterBox = this.state.boxes[cls.afterIndex];
      this.select(cls.afterIndex);
      this.setTab('box');
      if (afterBox?.cut) {
        if (!this.readOnly.length) {
          const beforeVis = model.visibleFrames(this.state, cls.beforeIndex);
          const afterVis = model.visibleFrames(this.state, cls.afterIndex);
          const minAfterSurvive = model.isLoopClosing(this.state, cls.afterIndex) ? 2 : 1;
          const selfId = afterBox.id;
          const beforeMargins = model.adjacentEditMargins(this.state, cls.beforeIndex, selfId);
          const afterMargins = model.adjacentEditMargins(this.state, cls.afterIndex, selfId);
          const prevBridge = model.bridgeOf(this.state, cls.beforeIndex);
          const prevActiveInsert = prevBridge && prevBridge.bypass !== true && prevBridge.before !== selfId && model.bridgeMode(prevBridge) === 'insert';
          const followingIdx = tracks.followingIndex(this.state, cls.afterIndex);
          const nextBridge = followingIdx !== null ? model.bridgeOf(this.state, followingIdx) : null;
          const nextActiveInsert = nextBridge && nextBridge.bypass !== true && nextBridge.before !== selfId && model.bridgeMode(nextBridge) === 'insert';
          const maxLeft = Math.min(
            beforeVis - 1 - beforeMargins.leftTaken,
            prevActiveInsert ? beforeVis - 5 : Infinity,
          );
          const maxRight = Math.min(
            afterVis - minAfterSurvive - afterMargins.rightTaken,
            nextActiveInsert ? afterVis - 5 : Infinity,
          );
          const existing = model.bridgeOf(this.state, cls.afterIndex);
          const canFitEdit = maxLeft >= 1 && maxRight >= 1 && (maxLeft + maxRight) >= model.BRIDGE_MIN_FRAMES;
          if (canFitEdit) {
            let left = Math.min(maxLeft, Math.max(1, cls.seamFrame - range.inFrame));
            let right = Math.min(maxRight, Math.max(1, range.outFrame - cls.seamFrame));
            let total = left + right;
            if (total < model.BRIDGE_MIN_FRAMES) {
              const target = Math.min(maxLeft + maxRight, model.EDIT_BRIDGE_PRESETS[0] ?? model.BRIDGE_MIN_FRAMES);
              const need = Math.max(0, target - total);
              const addLeft = Math.min(maxLeft - left, Math.floor(need / 2));
              left += addLeft;
              const addRight = Math.min(maxRight - right, need - addLeft);
              right += addRight;
              const rem = target - (left + right);
              if (rem > 0) left = Math.min(maxLeft, left + rem);
              const rem2 = target - (left + right);
              if (rem2 > 0) right = Math.min(maxRight, right + rem2);
              total = left + right;
            } else if (total > model.BRIDGE_MAX_FRAMES) {
              const scale = model.BRIDGE_MAX_FRAMES / total;
              left = Math.min(maxLeft, Math.max(1, Math.round(left * scale)));
              right = Math.min(maxRight, Math.max(1, model.BRIDGE_MAX_FRAMES - left));
              if (left + right > model.BRIDGE_MAX_FRAMES) left = Math.max(1, model.BRIDGE_MAX_FRAMES - right);
              total = left + right;
            }
            if (!existing) {
              this.host.undoStep?.();
              model.insertBridge(this.state, cls.afterIndex, 'edit', { left, right });
              this.commit();
              this.host.undoStep?.();
            } else if (model.isEditBridge(existing)) {
              this.host.undoStep?.();
              model.setEditCoverage(existing, total, left);
              this.commit();
              this.host.undoStep?.();
            }
          } else if (!existing && !model.bridgeProblem(this.state, cls.afterIndex, 'flf2va')) {
            this.host.undoStep?.();
            model.insertBridge(this.state, cls.afterIndex, 'flf2va');
            this.commit();
            this.host.undoStep?.();
          } else if (!existing && !model.bridgeProblem(this.state, cls.afterIndex, 'insert')) {
            this.host.undoStep?.();
            model.insertBridge(this.state, cls.afterIndex, 'insert');
            this.commit();
            this.host.undoStep?.();
          }
        }
        this.bridgeDetails.open = true;
      } else {
        this.followNote = `Range crosses seam between Clip ${cls.beforeIndex + 1} and continuing Clip ${cls.afterIndex + 1}. Switch Join to Cut to add a Bridge.`;
        this.renderHint();
      }
      this.inspect({ kind: 'clip', box: afterBox?.id ?? null, reveal: true });
      return { routed: 'bridge', beforeIndex: cls.beforeIndex, afterIndex: cls.afterIndex, seamFrame: cls.seamFrame };
    }

    if (cls.kind === 'clip') {
      if (this.readOnly.length) return { routed: 'none', reason: 'readonly' };
      const box = this.state.boxes[cls.boxIndex];
      const existing = (box.patches ?? []).find(
        (p) => !p.bypass && p.kind !== 'audio_patch' && p.in_frame === cls.localIn && p.out_frame === cls.localOut,
      );
      if (existing) {
        this.selected = cls.boxIndex;
        this.selectionAnchor = cls.boxIndex;
        this.selectedIds = new Set([box.id]);
        this.renderTrack();
        this.inspect({ kind: 'patch', boxId: box.id, patchId: existing.id });
        return { routed: 'patch', boxIndex: cls.boxIndex, boxId: box.id, patchId: existing.id, existing: true };
      }
      const win = this.snappedWindowForRange(cls);
      try {
        this.host.undoStep?.();
        const patchId = model.addPatch(this.state, cls.boxIndex, {
          kind: 'ai_chunk',
          in_frame: cls.localIn,
          out_frame: cls.localOut,
          snapped_start: win?.snapped_start ?? null,
          snapped_end: win?.snapped_end ?? null,
          exit_mode: 'keep_ending',
          audio_mode: 'keep_original',
        }, { bypassOverlapping: overlapChoice === 'bypass' });
        this.selected = cls.boxIndex;
        this.selectionAnchor = cls.boxIndex;
        this.selectedIds = new Set([box.id]);
        this.commit();
        this.host.undoStep?.();
        this.inspect({ kind: 'patch', boxId: box.id, patchId });
        return { routed: 'patch', boxIndex: cls.boxIndex, boxId: box.id, patchId };
      } catch (error) {
        this.followNote = error?.message ?? String(error);
        this.renderHint();
        return { routed: 'none', reason: 'error', error: error?.message ?? String(error) };
      }
    }

    this.followNote = 'Select an [In, Out] range inside one clip to edit a chunk, or across one cut seam to configure a Bridge.';
    this.renderHint();
    return { routed: 'none', reason: 'multi' };
  }

  // Quick-create an M2.1 audio_patch (Mute / Duck / AI Audio) on the active single-clip [In, Out] range.
  // NEVER auto-queues GPU renders.
  createAudioPatchFromRange({ inFrame = null, outFrame = null, audioMode = 'mute', gainDb = null, overlapChoice = 'bypass' } = {}) {
    if (this.readOnly.length || this.promptDraftsReady?.() === false) return { routed: 'none', reason: 'readonly' };
    const range = (Number.isFinite(inFrame) && Number.isFinite(outFrame) && outFrame > inFrame)
      ? { inFrame: Math.round(inFrame), outFrame: Math.round(outFrame) }
      : this.activeRange();
    if (!range) {
      this.followNote = 'Mark an [In, Out] range inside a rendered clip first to add an Audio Patch.';
      this.renderHint();
      return { routed: 'none', reason: 'empty' };
    }
    const cls = this.classifyActiveRange(range);
    if (!cls || cls.kind !== 'clip') {
      this.followNote = 'Select an [In, Out] range inside a single clip to create an Audio Patch.';
      this.renderHint();
      return { routed: 'none', reason: cls?.kind ?? 'invalid' };
    }
    if (!this.isClipRendered(cls.boxIndex)) {
      this.followNote = 'Render this clip first before adding an Audio Patch.';
      this.renderHint();
      return { routed: 'none', reason: 'unrendered' };
    }
    const box = this.state.boxes[cls.boxIndex];
    const existing = (box.patches ?? []).find(
      (p) => !p.bypass && p.kind === 'audio_patch' && p.in_frame === cls.localIn && p.out_frame === cls.localOut,
    );
    if (existing) {
      this.selected = cls.boxIndex;
      this.selectionAnchor = cls.boxIndex;
      this.selectedIds = new Set([box.id]);
      this.renderTrack();
      this.inspect({ kind: 'patch', boxId: box.id, patchId: existing.id });
      return { routed: 'patch', boxIndex: cls.boxIndex, boxId: box.id, patchId: existing.id, existing: true };
    }
    try {
      this.host.undoStep?.();
      const patchId = model.addPatch(this.state, cls.boxIndex, {
        kind: 'audio_patch',
        in_frame: cls.localIn,
        out_frame: cls.localOut,
        audio_mode: audioMode,
        fade_in: 0,
        fade_out: 0,
        ...(audioMode === 'duck' ? { gain_db: gainDb ?? -12 } : {}),
      }, { bypassOverlapping: overlapChoice === 'bypass' });
      this.selected = cls.boxIndex;
      this.selectionAnchor = cls.boxIndex;
      this.selectedIds = new Set([box.id]);
      this.commit();
      this.host.undoStep?.();
      this.inspect({ kind: 'patch', boxId: box.id, patchId });
      return { routed: 'patch', boxIndex: cls.boxIndex, boxId: box.id, patchId };
    } catch (error) {
      this.followNote = error?.message ?? String(error);
      this.renderHint();
      return { routed: 'none', reason: 'error', error: error?.message ?? String(error) };
    }
  }

  // Quick-create an M2.2 keyframe_chunk patch anchored at the playhead frame inside [In, Out].
  // NEVER auto-queues GPU renders.
  createKeyframePatchFromRange({ inFrame = null, outFrame = null, playheadFrame = this.playheadFrame, overlapChoice = 'bypass' } = {}) {
    if (this.readOnly.length || this.promptDraftsReady?.() === false) return { routed: 'none', reason: 'readonly' };
    const range = (Number.isFinite(inFrame) && Number.isFinite(outFrame) && outFrame > inFrame)
      ? { inFrame: Math.round(inFrame), outFrame: Math.round(outFrame) }
      : this.activeRange();
    if (!range) {
      this.followNote = 'Mark an [In, Out] range inside a rendered clip first to add a Keyframe Fix.';
      this.renderHint();
      return { routed: 'none', reason: 'empty' };
    }
    const cls = this.classifyActiveRange(range);
    if (!cls || cls.kind !== 'clip') {
      this.followNote = 'Select an [In, Out] range inside a single clip to create a Keyframe Fix.';
      this.renderHint();
      return { routed: 'none', reason: cls?.kind ?? 'invalid' };
    }
    if (!this.isClipRendered(cls.boxIndex)) {
      this.followNote = 'Render this clip first before adding a Keyframe Fix.';
      this.renderHint();
      return { routed: 'none', reason: 'unrendered' };
    }
    const box = this.state.boxes[cls.boxIndex];
    const existing = (box.patches ?? []).find(
      (p) => !p.bypass && p.kind === 'keyframe_chunk' && p.in_frame === cls.localIn && p.out_frame === cls.localOut,
    );
    if (existing) {
      this.selected = cls.boxIndex;
      this.selectionAnchor = cls.boxIndex;
      this.selectedIds = new Set([box.id]);
      this.renderTrack();
      this.inspect({ kind: 'patch', boxId: box.id, patchId: existing.id });
      return { routed: 'patch', boxIndex: cls.boxIndex, boxId: box.id, patchId: existing.id, existing: true };
    }
    const clipStart = tracks.startFrame(this.state, box.id, (item, i) => model.visibleFrames(this.state, i));
    const localPlayhead = Number.isFinite(playheadFrame)
      ? model.timelineOffsetToSourceFrame(this.state, cls.boxIndex, Math.round(playheadFrame - clipStart))
      : cls.localIn;
    const guideFrame = Math.max(cls.localIn, Math.min(cls.localOut - 1, localPlayhead));
    const win = this.snappedWindowForRange(cls);
    try {
      this.host.undoStep?.();
      const patchId = model.addPatch(this.state, cls.boxIndex, {
        kind: 'keyframe_chunk',
        in_frame: cls.localIn,
        out_frame: cls.localOut,
        guide_frame: guideFrame,
        snapped_start: win?.snapped_start ?? null,
        snapped_end: win?.snapped_end ?? null,
        exit_mode: 'keep_ending',
        audio_mode: 'keep_original',
      }, { bypassOverlapping: overlapChoice === 'bypass' });
      this.selected = cls.boxIndex;
      this.selectionAnchor = cls.boxIndex;
      this.selectedIds = new Set([box.id]);
      this.commit();
      this.host.undoStep?.();
      this.inspect({ kind: 'patch', boxId: box.id, patchId });
      return { routed: 'patch', boxIndex: cls.boxIndex, boxId: box.id, patchId };
    } catch (error) {
      this.followNote = error?.message ?? String(error);
      this.renderHint();
      return { routed: 'none', reason: 'error', error: error?.message ?? String(error) };
    }
  }

  patchStatusOf(box, patchId) {
    if (!box || !patchId) return null;
    const status = this.statusOf(box);
    const list = status?.patches ?? this.status?.patches;
    if (!list) return null;
    if (Array.isArray(list)) return list.find((item) => item?.id === patchId) ?? null;
    if (typeof list === 'object') return list[patchId] ?? null;
    return null;
  }

  isPatchStale(box, patch) {
    if (!box || !patch) return false;
    if (!model.isAiPatch(patch)) return false;
    const pStatus = this.patchStatusOf(box, patch.id);
    if (!pStatus) return false;
    if (pStatus.stale === true || pStatus.status === 'stale') return true;
    const boxIndex = this.state.boxes.findIndex((b) => b.id === box.id);
    const activeBase = pStatus.active_base_take || (boxIndex >= 0 ? this.activeTakeCreatedFor(boxIndex) : null);
    if (pStatus.base_take && activeBase && pStatus.base_take !== activeBase) return true;
    return false;
  }

  updatePatch(boxId, patchId, updates, options = {}) {
    if (this.readOnly.length || (!options.typing && this.promptDraftsReady?.() === false)) return null;
    const idx = this.state.boxes.findIndex((b) => b.id === boxId);
    if (idx < 0) return null;
    if (!options.typing) this.host.undoStep?.();
    const updated = model.updatePatch(this.state, idx, patchId, updates, options);
    if (options.typing) this.typed();
    else {
      this.commit();
      this.host.undoStep?.();
    }
    return updated;
  }

  togglePatchBypass(boxId, patchId, forceBypass) {
    if (this.readOnly.length || this.promptDraftsReady?.() === false) return null;
    const idx = this.state.boxes.findIndex((b) => b.id === boxId);
    if (idx < 0) return null;
    this.host.undoStep?.();
    const result = model.togglePatchBypass(this.state, idx, patchId, forceBypass);
    this.commit();
    this.host.undoStep?.();
    return result;
  }

  shortcutMode() {
    if (this._shortcutPrefs?.mode != null) return normalizeShortcutMode(this._shortcutPrefs.mode);
    if (this._shortcutMode != null) return this._shortcutMode;
    const hostMode = typeof this.host?.shortcutMode === 'function'
      ? this.host.shortcutMode()
      : this.host?.shortcutMode;
    return normalizeShortcutMode(hostMode ?? 'single');
  }

  shortcutPrefs() {
    if (this._shortcutPrefs) return this._shortcutPrefs;
    const hostPrefs = typeof this.host?.getShortcutPrefs === 'function'
      ? this.host.getShortcutPrefs()
      : this.host?.shortcutPrefs;
    return resolvePrefsInput(hostPrefs ?? this.shortcutMode());
  }

  setShortcutPrefs(prefs) {
    const next = resolvePrefsInput(prefs);
    this._shortcutPrefs = next;
    this._shortcutMode = next.mode;
    const box = this.state?.boxes?.[this.selected];
    this._syncClipEnabledCopy(Boolean(box && model.clipDisabled(box)));
    if (typeof this.expandedTimeline?.setShortcutPrefs === 'function') {
      this.expandedTimeline.setShortcutPrefs(next);
    } else {
      this.expandedTimeline?.syncShortcutMode?.();
    }
    return next;
  }

  setShortcutMode(mode) {
    const next = normalizeShortcutMode(mode);
    const basePrefs = this._shortcutPrefs ?? this.shortcutPrefs();
    this.setShortcutPrefs({ ...basePrefs, mode: next });
    return next;
  }

  _syncClipEnabledCopy(isClipDisabled = false) {
    const prefs = this.shortcutPrefs();
    const hint = formatShortcutHint('toggleDisable', prefs);
    const title = formatLabelWithShortcut(
      'Disable this clip non-destructively to skip it in playback and delivery while keeping its prompt and takes',
      'toggleDisable',
      prefs,
    );
    if (this.clipEnabledRow) this.clipEnabledRow.title = title;
    this._clipEnabledBinding?.sync?.({ description: title });
    if (this.clipEnabledHint) {
      const text = isClipDisabled
        ? (hint ? `Disabled · press ${hint} to enable` : 'Disabled')
        : (hint ? `Shortcut: ${hint}` : '');
      setText(this.clipEnabledHint, text);
      this.clipEnabledHint.hidden = !text;
    }
  }

  setClipsDisabled(indices, disabled) {
    if (this.readOnly.length || this.promptDraftsReady?.() === false) return false;
    const valid = (Array.isArray(indices) ? indices : [indices])
      .filter((idx) => Number.isInteger(idx) && idx >= 0 && idx < (this.state?.boxes?.length ?? 0));
    if (!valid.length) return false;
    const lockInfo = this.inspectTrackLocks(valid);
    if (lockInfo.allLocked) {
      this.notifyTrackLocked(lockInfo.message);
      this.bulkInspector?.setNotice?.(lockInfo.message, true);
      return false;
    }
    const unlocked = lockInfo.unlockedIndices;
    this.host.undoStep?.();
    const res = model.setClipDisabled(this.state, unlocked, disabled);
    if (lockInfo.skippedMessage) {
      this.bulkInspector?.setNotice?.(lockInfo.skippedMessage, true);
      this.host?.showStatusToast?.(lockInfo.skippedMessage, { error: true });
    }
    if (!res.changed) return false;
    this.commit();
    this.host.undoStep?.();
    return true;
  }

  setClipsColor(indices, color) {
    if (this.readOnly.length || this.promptDraftsReady?.() === false) return false;
    const valid = (Array.isArray(indices) ? indices : [indices])
      .filter((idx) => Number.isInteger(idx) && idx >= 0 && idx < (this.state?.boxes?.length ?? 0));
    if (!valid.length) return false;
    const lockInfo = this.inspectTrackLocks(valid);
    if (lockInfo.allLocked) {
      this.notifyTrackLocked(lockInfo.message);
      this.bulkInspector?.setNotice?.(lockInfo.message, true);
      return false;
    }
    const unlocked = lockInfo.unlockedIndices;
    this.host.undoStep?.();
    const res = model.setClipColor(this.state, unlocked, color);
    if (lockInfo.skippedMessage) {
      this.bulkInspector?.setNotice?.(lockInfo.skippedMessage, true);
      this.host?.showStatusToast?.(lockInfo.skippedMessage, { error: true });
    }
    if (!res.changed) return false;
    this.commit();
    this.host.undoStep?.();
    return true;
  }

  toggleSelectedClipsDisabled() {
    if (this.readOnly.length || this.promptDraftsReady?.() === false) return false;
    const boxes = this.state?.boxes ?? [];
    if (!boxes.length) return false;
    const indices = this.selectedIds?.size > 1
      ? boxes.map((_, i) => i).filter((i) => this.selectedIds.has(boxes[i].id))
      : (this.selected >= 0 && this.selected < boxes.length ? [this.selected] : []);
    if (!indices.length) return false;
    const lockInfo = this.inspectTrackLocks(indices);
    if (lockInfo.allLocked) {
      this.notifyTrackLocked(lockInfo.message);
      this.bulkInspector?.setNotice?.(lockInfo.message, true);
      return false;
    }
    const allDisabled = lockInfo.unlockedIndices.every((i) => model.clipDisabled(boxes[i]));
    return this.setClipsDisabled(indices, !allDisabled);
  }

  promotePatch(boxId, patchId) {
    if (this.readOnly.length || this.promptDraftsReady?.() === false) return null;
    const idx = this.state.boxes.findIndex((b) => b.id === boxId);
    if (idx < 0) return null;
    const box = this.state.boxes[idx];
    const baseCreated = this.activeTakeCreatedFor(idx);
    const patchMap = this.patchCreatedMapFor(idx);
    const patchCreated = patchMap?.[patchId] ?? this.patchStatusOf(box, patchId)?.created ?? null;
    this.host.undoStep?.();
    const res = model.promotePatchToClip(this.state, idx, patchId, baseCreated, patchCreated, patchMap);
    this.selected = res.promotedIndex;
    this.selectionAnchor = res.promotedIndex;
    this.selectedIds = new Set([res.promotedId]);
    this.commit();
    this.host.undoStep?.();
    this.inspectClip();
    return res;
  }

  removePatch(boxId, patchId) {
    if (this.readOnly.length || this.promptDraftsReady?.() === false) return false;
    const idx = this.state.boxes.findIndex((b) => b.id === boxId);
    if (idx < 0) return false;
    this.host.undoStep?.();
    const ok = model.removePatch(this.state, idx, patchId);
    if (ok) {
      this.commit();
      this.host.undoStep?.();
      this.inspectClip();
    }
    return ok;
  }

  // Mirrors h3_continuity/patches.py:check_flatten_eligibility (preferring fresh backend status when present).
  flattenEligibilityOf(index = this.selected) {
    const box = this.state?.boxes?.[index];
    if (!box) return { mode: 'gpu', reason: FLATTEN_COPY.selectClipFirst, needs_audio_vae: true };
    const status = this.stale ? null : this.statusOf(box);
    if (status?.flatten && (status.flatten.mode === 'instant' || status.flatten.mode === 'gpu')) {
      return status.flatten;
    }
    const rendered = model.renderedFrames(this.state, index);
    const ctx = model.isFresh(this.state, index) ? 0 : (this.host?.context?.() ?? 39);
    const savedTotalL = ctx + rendered + model.droppedFrames(this.state, index);
    const trimIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
    const trimOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
    const hasTrim = trimIn > 0 || trimOut < rendered;

    const evaluateCore = () => {
      const active = (box.patches ?? []).filter((p) => !p.bypass && !this.isPatchStale(box, p));
      const unrendered = active.filter((p) => {
        if (!model.isAiPatch(p)) return false;
        const pStatus = this.patchStatusOf(box, p.id);
        if (pStatus) return pStatus.status === 'pending';
        return Boolean(status && !p.source_take);
      });
      if (unrendered.length) {
        return {
          mode: 'gpu',
          blocked: true,
          reason: FLATTEN_COPY.unrenderedPatches(unrendered.length),
          needs_audio_vae: true,
        };
      }
      if (box.layers?.length) {
        return { mode: 'gpu', reason: FLATTEN_COPY.legacyLayers, needs_audio_vae: true };
      }
      if (box.freeze) {
        return { mode: 'gpu', reason: FLATTEN_COPY.freezeFrame, needs_audio_vae: true };
      }
      if (model.isClipRetimed(box)) {
        return { mode: 'gpu', reason: 'Retimed or reversed clips need a full flatten render.', needs_audio_vae: true };
      }
      if (active.some((p) => model.isCpuAudioPatch(p) || p.gain_db != null)) {
        return { mode: 'gpu', reason: FLATTEN_COPY.audioEnvelope, needs_audio_vae: true };
      }
      if (box.imported === true) {
        return { mode: 'gpu', reason: 'Imported clip requires a full GPU flatten.', needs_audio_vae: true };
      }
      const clipStartL = trimIn > 0 ? (ctx + trimIn) : 0;
      const clipEndL = ctx + trimOut;
      if (hasTrim) {
        const spanL = clipEndL - clipStartL;
        if (clipStartL % model.GRID !== 0 || spanL < model.GRID_BASE || (spanL - model.GRID_BASE) % model.GRID !== 0) {
          return { mode: 'gpu', reason: FLATTEN_COPY.offGridTrim, needs_audio_vae: true };
        }
      }
      if (active.some((p) => (p.fade_in ?? 0) > 0 || (p.fade_out ?? 0) > 0)) {
        const needsAudio = hasTrim || active.some((p) => p.audio_mode === 'regenerate' || p.audio_mode === 'ai_audio_only');
        return { mode: 'gpu', reason: FLATTEN_COPY.patchFade, needs_audio_vae: needsAudio };
      }
      if (active.some((p) => (p.kind === 'ai_chunk' || p.kind === 'keyframe_chunk') && p.spatial_mask != null)) {
        const needsAudio = hasTrim || active.some((p) => p.audio_mode === 'regenerate' || p.audio_mode === 'ai_audio_only');
        return { mode: 'gpu', reason: FLATTEN_COPY.spatialMask, needs_audio_vae: needsAudio };
      }
      const isFullClipAiPatch = (p) => {
        if (!model.isAiPatch(p)) return false;
        const pStatus = this.patchStatusOf(box, p.id);
        const winMeta = pStatus?.patch_window ?? pStatus?.audio_window ?? pStatus?.window;
        return (winMeta && typeof winMeta === 'object' && 'is_full_clip' in winMeta)
          ? Boolean(winMeta.is_full_clip)
          : Number.isInteger(pStatus?.frames) ? pStatus.frames >= savedTotalL
          : savedTotalL <= model.MAX_FRAMES;
      };
      let fullVideoPatchId = null;
      let fullAudioPatchId = null;
      if (!hasTrim) {
        const videoActive = active.filter((p) => model.patchChannels(p).video);
        const audioActive = active.filter((p) => model.patchChannels(p).audio);
        if (videoActive.length === 1 && (videoActive[0].kind === 'ai_chunk' || videoActive[0].kind === 'keyframe_chunk') && isFullClipAiPatch(videoActive[0])) {
          fullVideoPatchId = videoActive[0].id;
        }
        if (audioActive.length === 1 && isFullClipAiPatch(audioActive[0])) {
          fullAudioPatchId = audioActive[0].id;
        }
        if (active.length && active.every((p) => {
          const ch = model.patchChannels(p);
          return (!ch.video || p.id === fullVideoPatchId) && (!ch.audio || p.id === fullAudioPatchId);
        })) {
          return { mode: 'instant', reason: FLATTEN_COPY.fullClipInstant, needs_audio_vae: false };
        }
      }
      const clipEndOnGrid = (clipEndL - clipStartL) >= model.GRID_BASE
        && (clipEndL - clipStartL - model.GRID_BASE) % model.GRID === 0;
      for (let patchIdx = 0; patchIdx < active.length; patchIdx += 1) {
        const p = active[patchIdx];
        const ch = model.patchChannels(p);
        if ((!ch.video || p.id === fullVideoPatchId) && (!ch.audio || p.id === fullAudioPatchId)) continue;
        const startL = ctx + p.in_frame;
        const endL = ctx + p.out_frame;
        const endOk = endL % model.GRID === 0 || endL === savedTotalL || (endL === clipEndL && clipEndOnGrid);
        if (startL % model.GRID !== 0 || !endOk) {
          const needsAudio = hasTrim || p.audio_mode === 'regenerate' || p.audio_mode === 'ai_audio_only';
          return { mode: 'gpu', reason: FLATTEN_COPY.offGridPatch(patchIdx + 1), needs_audio_vae: needsAudio };
        }
      }
      return { mode: 'instant', reason: FLATTEN_COPY.allOnGridInstant, needs_audio_vae: false };
    };

    const res = evaluateCore();
    if (res.mode !== 'gpu' || res.blocked) return res;
    const visible = Math.max(1, model.visibleFrames(this.state, index));
    const outCtx = (box.imported === true || box.freeze || trimIn > 0 || model.isClipRetimed(box) || model.isFresh(this.state, index)) ? 0 : ctx;
    const span = outCtx + visible;
    const gridFrames = span <= model.GRID_BASE
      ? model.GRID_BASE
      : model.GRID_BASE + model.GRID * Math.ceil((span - model.GRID_BASE) / model.GRID);
    if (gridFrames > 991) {
      const spanDesc = outCtx > 0
        ? `${visible} visible + ${outCtx} context frames (${gridFrames} grid frames)`
        : `${visible} visible frames (${gridFrames} grid frames)`;
      return {
        mode: 'gpu',
        blocked: true,
        reason: `Clip ${index + 1} is ${spanDesc}, exceeding the full GPU flatten maximum of 991 frames. Trim or split the clip before flattening.`,
        needs_audio_vae: Boolean(res.needs_audio_vae),
      };
    }
    return res;
  }

  async queueFlatten(boxId) {
    return this.submit(1, null, null, null, null, null, { flatten: boxId });
  }

  clearFlattenedClipEdits(boxId, { frames = null, note = '' } = {}) {
    const index = this.state.boxes.findIndex((b) => b.id === boxId);
    if (index < 0) return false;
    const box = this.state.boxes[index];
    const prevVisible = tracks.enabled(this.state) ? model.visibleFrames(this.state, index) : 0;
    const wasImported = box.imported === true;
    this.host.undoStep?.();
    delete box.patches;
    delete box.trim_in;
    delete box.trim_out;
    delete box.source_take;
    delete box.audio_source_take;
    delete box.source_box;
    delete box.freeze;
    delete box.speed;
    delete box.reverse;
    delete box.audio_pitch_preserve;
    delete box.layers;
    delete box.switch;
    delete box.imported;
    delete box.import_name;
    if (wasImported && !box.cut) {
      box.cut = true;
    }
    if (Number.isInteger(frames) && frames > 0) {
      box.frames = frames;
      const fresh = model.isFresh(this.state, index);
      if (frames !== model.playedFrames(frames, false, fresh)) box.exact = true;
      else delete box.exact;
    }
    const curFrames = Number.isInteger(box.frames) && box.frames > 0 ? box.frames : 0;
    if (curFrames > 0) {
      const gridFrames = curFrames <= model.GRID_BASE
        ? model.GRID_BASE
        : model.GRID_BASE + model.GRID * Math.ceil((curFrames - model.GRID_BASE) / model.GRID);
      const curMax = model.maxFrames(this.state);
      if (gridFrames > curMax) {
        this.state.max_frames = Math.min(991, Math.max(curMax, gridFrames));
      }
    }
    if (tracks.enabled(this.state) && model.visibleFrames(this.state, index) > prevVisible) {
      tracks.resolveOverlaps(this.state, { trackId: box.track, duration: (_, i) => model.visibleFrames(this.state, i) });
    }
    if (index === this.selected) this.picked = null;
    this.commit();
    this.followNote = note || FLATTEN_COPY.completedNote(index + 1);
    this.renderHint();
    this.host.undoStep?.();
    if (index === this.selected) this.inspectClip();
    return true;
  }

  _liveFlattenButton() {
    const stack = this.stackEl;
    if (!stack) return null;
    if (typeof stack.querySelector === 'function') {
      const found = stack.querySelector('.h3ct-flatten-btn');
      if (found) return found;
    }
    const walk = (node) => {
      for (const child of node?.childNodes ?? []) {
        if (child?.classList?.contains?.('h3ct-flatten-btn')) return child;
        const nested = walk(child);
        if (nested) return nested;
      }
      return null;
    };
    return walk(stack);
  }

  _syncFlattenButtons() {
    const flattening = Boolean(this.flattening);
    const btn = this._liveFlattenButton();
    if (btn) {
      const elig = this.flattenEligibilityOf?.(this.selected);
      btn.disabled = this.readOnly.length > 0 || this.queuing || flattening || Boolean(elig?.blocked);
      if (flattening) {
        btn.setAttribute('aria-busy', 'true');
        btn.textContent = FLATTEN_COPY.busyButtonLabel;
      } else {
        btn.removeAttribute('aria-busy');
        if (elig) btn.textContent = FLATTEN_COPY.buttonLabelFor(elig.mode);
      }
    }
    this.expandedTimeline?.syncQueuingState?.();
  }

  async flattenClip(index = this.selected) {
    if (this.readOnly.length || this.promptDraftsReady?.() === false || this.queuing || this.flattening) return null;
    const box = this.state?.boxes?.[index];
    if (!box) return null;
    const boxId = box.id;
    const boxStatusBefore = this.statusOf(box);
    const preCreated = this.activeTakeCreatedFor(index);
    const preFlattenedCreated = boxStatusBefore?.flattened?.created
      ?? boxStatusBefore?.created
      ?? boxStatusBefore?.video?.file?.v
      ?? null;
    this.flattening = true;
    const busyNote = FLATTEN_COPY.busyNote(index + 1);
    this.followNote = busyNote;
    this.renderHint();
    this._syncFlattenButtons();
    try {
      await this._triggerPreDestructiveSnapshot(`Before flatten Clip ${index + 1}`, model.serialize(this.state));
      let res;
      if (typeof this.host.flatten === 'function') {
        res = await this.host.flatten({ box: boxId });
      } else if (typeof globalThis.fetch === 'function') {
        const resp = await globalThis.fetch('/h3c/timeline/flatten', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ name: this.host.sequenceName?.() ?? '', timeline: model.serialize(this.state), box: boxId }),
        });
        res = await resp.json();
      } else {
        throw new Error(FLATTEN_COPY.unavailableError);
      }
      if (!res?.ok) {
        this.followNote = res?.error || FLATTEN_COPY.defaultError;
        this.renderHint();
        return res;
      }
      if (res.mode === 'instant') {
        this.pendingGpuFlattens?.delete(boxId);
        const liveIdx = this.state.boxes.findIndex((b) => b.id === boxId);
        this.clearFlattenedClipEdits(boxId, {
          frames: res.frames,
          note: FLATTEN_COPY.completedInstantNote((liveIdx >= 0 ? liveIdx : index) + 1),
        });
        this.host.refresh?.();
        return res;
      }
      if (res.mode === 'gpu') {
        // Keep edits intact in timeline JSON so ComfyUI H3C_Timeline.flatten can composite stack@<id>.mp4.
        const queued = await this.queueFlatten(boxId);
        if (queued) {
          this.pendingGpuFlattens.set(boxId, { preCreated, preFlattenedCreated });
          const liveIdx = this.state.boxes.findIndex((b) => b.id === boxId);
          this.followNote = FLATTEN_COPY.queuedGpuFlatten((liveIdx >= 0 ? liveIdx : index) + 1);
          this.renderHint();
        }
        return res;
      }
      return res;
    } catch (error) {
      const msg = formatUserError(error, FLATTEN_COPY.retryError);
      this.followNote = msg;
      this.renderHint();
      return { ok: false, error: msg };
    } finally {
      this.flattening = false;
      if (this.followNote === busyNote) {
        this.followNote = '';
        this.renderHint();
      }
      this._syncFlattenButtons();
    }
  }

  // Ruler Markers (M shortcut, click seek, drag move, snap target)

  nearestMarker(frame, reach) {
    let best = null;
    for (const marker of this.state.markers ?? []) {
      const dist = Math.abs(marker.frame - frame);
      if (dist <= reach && (best == null || dist < Math.abs(best - frame))) best = marker.frame;
    }
    return best;
  }

  nearestSnapPoint(frame, reach, options = {}) {
    const res = resolveSnapFrame(this.state, frame, {
      tolerance: reach,
      playhead: this.playheadFrame,
      audioLanes: this.audioLanes,
      includeClipEdges: false,
      ...options,
    });
    return res.guide !== null ? res.frame : null;
  }

  closeMarkerPopover({ restoreFocus = false } = {}) {
    const active = this.markerPopover;
    if (!active) return false;
    const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
    const hadFocus = Boolean(
      activeEl && (
        activeEl === active.el
        || activeEl === active.labelInput
        || activeEl === active.notesInput
        || active.el?.contains?.(activeEl)
      )
    );
    if (active.onOutsidePointerDown && typeof document?.removeEventListener === 'function') {
      document.removeEventListener('pointerdown', active.onOutsidePointerDown, true);
    }
    active.el?.remove?.();
    this.markerPopover = null;
    if (restoreFocus) {
      const isFocusable = (node) => {
        if (!node || node.isConnected === false || typeof node.focus !== 'function') return false;
        if (node.disabled || node.hidden) return false;
        const tag = String(node.tagName || '').toUpperCase();
        if (tag === 'BUTTON' || tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA' || tag === 'A' || tag === 'SUMMARY') {
          return true;
        }
        const tabAttr = typeof node.getAttribute === 'function' ? node.getAttribute('tabindex') : null;
        if (tabAttr != null && tabAttr !== '') return true;
        if (typeof node.tabIndex === 'number' && node.tabIndex >= 0) return true;
        const isRealDom = typeof globalThis.HTMLElement === 'function' && node instanceof globalThis.HTMLElement;
        return !isRealDom && typeof node.tabIndex === 'number' && node.tabIndex === -1;
      };
      const markerLayer = (active.inExpanded && this.expandedTimeline?.active)
        ? this.expandedTimeline?.rulerMarkerLayer
        : (this.rulerBody ?? this.rulerEl);
      let livePin = null;
      for (const child of markerLayer?.children ?? []) {
        if (child?.dataset?.markerId === active.markerId) {
          livePin = child;
          break;
        }
      }
      const prevEl = active.previousActiveEl && active.previousActiveEl !== (typeof document !== 'undefined' ? document.body : null)
        ? active.previousActiveEl
        : null;
      const candidates = [
        livePin,
        active.restoreFocusEl,
        prevEl,
        active.container,
        this.laneEl?.closest?.('.h3cx-studio, .h3cs'),
        this.root,
      ];
      let restored = false;
      for (const target of candidates) {
        if (isFocusable(target)) {
          target.focus();
          restored = true;
          break;
        }
      }
      if (!restored && hadFocus) activeEl?.blur?.();
    } else if (hadFocus) {
      activeEl?.blur?.();
    }
    return true;
  }

  openMarkerPopover(markerId, { anchorEl = null } = {}) {
    if (this.readOnly.length) return null;
    const marker = (this.state.markers ?? []).find((m) => m.id === markerId);
    if (!marker) return null;
    const rawActive = typeof document !== 'undefined' ? document.activeElement : null;
    const previousActiveEl = (this.markerPopover?.el?.contains?.(rawActive) || rawActive === this.markerPopover?.el)
      ? (this.markerPopover.previousActiveEl ?? null)
      : rawActive;
    this.closeMarkerPopover();

    const inExpanded = Boolean(this.expandedTimeline?.active && this.expandedTimeline?.root);
    const container = inExpanded
      ? this.expandedTimeline.root
      : (this.laneEl?.closest?.('.h3cx-studio, .h3cs') || this.root);
    if (!container) return null;
    if (!container.style?.position && container === this.root) container.style.position = 'relative';

    let resolvedAnchor = anchorEl;
    if (!resolvedAnchor) {
      const markerLayer = inExpanded ? this.expandedTimeline?.rulerMarkerLayer : (this.rulerBody ?? this.rulerEl);
      for (const child of markerLayer?.children ?? []) {
        if (child?.dataset?.markerId === markerId) {
          resolvedAnchor = child;
          break;
        }
      }
      if (!resolvedAnchor) {
        resolvedAnchor = inExpanded ? this.expandedTimeline?.rulerEl : (this.playheadOverlay && !this.playheadOverlay.hidden ? this.playheadOverlay : this.rulerEl);
      }
    }

    const pop = el('div', 'h3ct-marker-pop');
    pop.setAttribute('role', 'dialog');
    pop.setAttribute('aria-label', `Edit marker at frame ${marker.frame}`);
    pop.dataset.markerId = marker.id;

    const head = el('div', 'h3ct-marker-pop-head');
    head.append(el('span', '', `Marker · f${marker.frame} (${model.seconds(marker.frame)} s)`));
    const closeBtn = el('button', 'h3ct-marker-pop-close', '×');
    closeBtn.type = 'button';
    closeBtn.setAttribute('aria-label', 'Close marker editor');
    closeBtn.addEventListener('click', () => this.closeMarkerPopover({ restoreFocus: true }));
    head.append(closeBtn);

    const labelField = el('label', 'h3ct-marker-pop-field');
    labelField.append(el('span', '', 'Label'));
    const labelInput = el('input', 'h3ct-marker-pop-label');
    labelInput.type = 'text';
    labelInput.value = marker.label || '';
    labelInput.placeholder = 'Marker label';
    labelInput.setAttribute('aria-label', 'Marker label');
    labelField.append(labelInput);

    const colorField = el('div', 'h3ct-marker-pop-field');
    colorField.append(el('span', '', 'Color'));
    const colorsRow = el('div', 'h3ct-marker-pop-colors');
    colorsRow.setAttribute('role', 'group');
    colorsRow.setAttribute('aria-label', 'Marker color');
    let selectedColor = marker.color || model.DEFAULT_MARKER_COLOR;
    const presets = model.MARKER_COLORS?.length
      ? model.MARKER_COLORS
      : [{ color: model.DEFAULT_MARKER_COLOR, name: 'Blue' }];
    const swatches = [];
    const syncSwatches = () => {
      for (const btn of swatches) {
        const active = btn.dataset.color?.toLowerCase() === selectedColor.toLowerCase();
        btn.setAttribute('aria-pressed', String(active));
      }
    };
    for (const preset of presets) {
      const swatch = el('button', 'h3ct-marker-pop-swatch');
      swatch.type = 'button';
      swatch.dataset.color = preset.color;
      swatch.title = preset.name;
      swatch.setAttribute('aria-label', preset.name);
      if (typeof swatch.style?.setProperty === 'function') swatch.style.setProperty('--swatch-color', preset.color);
      else swatch.style['--swatch-color'] = preset.color;
      swatch.addEventListener('click', () => {
        selectedColor = preset.color;
        syncSwatches();
      });
      swatches.push(swatch);
      colorsRow.append(swatch);
    }
    syncSwatches();
    colorField.append(colorsRow);

    const notesField = el('label', 'h3ct-marker-pop-field');
    notesField.append(el('span', '', 'Notes'));
    const notesInput = el('textarea', 'h3ct-marker-pop-notes');
    notesInput.rows = 2;
    notesInput.value = marker.notes || '';
    notesInput.placeholder = 'Optional notes…';
    notesInput.setAttribute('aria-label', 'Marker notes');
    notesField.append(notesInput);

    const actions = el('div', 'h3ct-marker-pop-actions');
    const deleteBtn = el('button', 'h3ct-marker-pop-delete', 'Delete');
    deleteBtn.type = 'button';
    const saveBtn = el('button', 'h3ct-marker-pop-save', 'Save');
    saveBtn.type = 'button';
    actions.append(deleteBtn, saveBtn);

    const save = () => {
      const current = (this.state.markers ?? []).find((m) => m.id === marker.id);
      if (!current) {
        this.closeMarkerPopover();
        return;
      }
      this.host.undoStep?.();
      model.updateMarker(this.state, marker.id, {
        label: labelInput.value,
        color: selectedColor || model.DEFAULT_MARKER_COLOR,
        notes: notesInput.value,
      });
      this.commit();
      this.host.undoStep?.();
      this.closeMarkerPopover({ restoreFocus: true });
    };

    const remove = () => {
      this.removeMarkerById(marker.id);
      this.closeMarkerPopover({ restoreFocus: true });
    };

    saveBtn.addEventListener('click', save);
    deleteBtn.addEventListener('click', remove);
    labelInput.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') {
        event.preventDefault();
        event.stopPropagation();
        save();
      }
    });
    notesInput.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
        event.preventDefault();
        event.stopPropagation();
        save();
      }
    });
    pop.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        this.closeMarkerPopover({ restoreFocus: true });
      }
    });

    pop.append(head, labelField, colorField, notesField, actions);
    container.append(pop);

    // Position anchored near the marker pin or playhead, flipping above if near container bottom
    const cRect = container.getBoundingClientRect?.();
    const aRect = resolvedAnchor?.getBoundingClientRect?.();
    if (cRect && aRect && cRect.width > 0) {
      const scrollLeft = Number(container.scrollLeft) || 0;
      const scrollTop = Number(container.scrollTop) || 0;
      const popWidth = 264;
      const popRect = pop.getBoundingClientRect?.();
      const popHeight = (popRect && popRect.height > 0) ? popRect.height : 240;
      const rawLeft = (aRect.left - cRect.left) + scrollLeft + (aRect.width / 2) - (popWidth / 2);
      const minLeft = scrollLeft + 8;
      const maxLeft = Math.max(minLeft, scrollLeft + cRect.width - popWidth - 8);
      const left = Math.max(minLeft, Math.min(maxLeft, rawLeft));
      const belowTop = (aRect.bottom - cRect.top) + scrollTop + 6;
      const aboveTop = (aRect.top - cRect.top) + scrollTop - popHeight - 6;
      const minTop = scrollTop + 8;
      const maxBottom = scrollTop + cRect.height - 8;
      const top = (cRect.height > 0 && belowTop + popHeight > maxBottom && aboveTop >= minTop)
        ? aboveTop
        : Math.max(minTop, belowTop);
      pop.style.left = `${Math.round(left)}px`;
      pop.style.top = `${Math.round(top)}px`;
    } else {
      pop.style.left = '12px';
      pop.style.top = '36px';
    }

    const onOutsidePointerDown = (event) => {
      const target = event?.target;
      if (!target) return;
      if (typeof pop.contains === 'function' && pop.contains(target)) return;
      this.closeMarkerPopover();
    };
    if (typeof document?.addEventListener === 'function') {
      document.addEventListener('pointerdown', onOutsidePointerDown, true);
    }

    this.markerPopover = {
      el: pop,
      markerId: marker.id,
      inExpanded,
      container,
      labelInput,
      notesInput,
      swatches,
      saveBtn,
      deleteBtn,
      closeBtn,
      onOutsidePointerDown,
      restoreFocusEl: resolvedAnchor,
      previousActiveEl,
    };
    labelInput.focus?.();
    labelInput.select?.();
    return this.markerPopover;
  }

  addOrEditMarkerAt(frame = this.playheadFrame ?? 0, { label, color, notes, promptFn, anchorEl } = {}) {
    if (this.readOnly.length) return null;
    const f = Math.max(0, Math.round(Number(frame) || 0));
    const existing = (this.state.markers ?? []).find((m) => Math.abs(m.frame - f) <= 2);
    const hasProgrammaticPatch = label !== undefined || color !== undefined || notes !== undefined;
    if (existing) {
      if (typeof promptFn === 'function' && !hasProgrammaticPatch) {
        const answer = promptFn(`Marker at frame ${existing.frame} (leave empty to delete):`, existing.label || '');
        if (answer == null) return existing;
        if (answer === '') {
          this.host.undoStep?.();
          model.removeMarker(this.state, existing.id);
          this.commit();
          this.host.undoStep?.();
          return null;
        }
        this.host.undoStep?.();
        model.updateMarker(this.state, existing.id, { label: answer });
        this.commit();
        this.host.undoStep?.();
        return existing;
      }
      if (hasProgrammaticPatch) {
        if (label === '') {
          this.host.undoStep?.();
          model.removeMarker(this.state, existing.id);
          this.commit();
          this.host.undoStep?.();
          return null;
        }
        this.host.undoStep?.();
        model.updateMarker(this.state, existing.id, {
          ...(label !== undefined ? { label } : {}),
          ...(color ? { color } : {}),
          ...(notes !== undefined ? { notes } : {}),
        });
        this.commit();
        this.host.undoStep?.();
        return existing;
      }
      this.openMarkerPopover(existing.id, { anchorEl });
      return existing;
    }
    this.host.undoStep?.();
    const created = model.addMarker(
      this.state,
      f,
      label ?? `Marker ${(this.state.markers?.length ?? 0) + 1}`,
      color ?? model.DEFAULT_MARKER_COLOR,
      notes ?? '',
    );
    this.commit();
    this.host.undoStep?.();
    return created;
  }

  renameMarker(id, label) {
    if (this.readOnly.length) return null;
    this.host.undoStep?.();
    const updated = model.updateMarker(this.state, id, { label });
    if (updated) {
      this.commit();
      this.host.undoStep?.();
    }
    return updated;
  }

  removeMarkerById(id) {
    if (this.readOnly.length) return false;
    this.host.undoStep?.();
    const ok = model.removeMarker(this.state, id);
    if (ok) {
      this.commit();
      this.host.undoStep?.();
    }
    return ok;
  }

  // Reversible soft seam_warnings banner CTAs

  keepSeamAsCut(clipIndex) {
    if (this.readOnly.length || this.promptDraftsReady?.() === false) return false;
    const box = this.state.boxes[clipIndex];
    if (!box) return false;
    this.host.undoStep?.();
    model.setCut(this.state, clipIndex, true, this.host.context?.() ?? 39);
    this.commit();
    this.host.undoStep?.();
    return true;
  }

  insertBridgeAtSeam(clipIndex, mode = null) {
    if (this.readOnly.length || this.promptDraftsReady?.() === false) return false;
    const box = this.state.boxes[clipIndex];
    if (!box) return false;
    this.host.undoStep?.();
    if (!box.cut) model.setCut(this.state, clipIndex, true, this.host.context?.() ?? 39);
    const chosenMode = mode ?? (model.lockedClips(this.state).length ? 'edit' : 'flf2va');
    const existing = model.bridgeOf(this.state, clipIndex);
    if (!existing && !model.bridgeProblem(this.state, clipIndex, chosenMode)) {
      model.insertBridge(this.state, clipIndex, chosenMode);
    } else if (existing && mode && model.bridgeMode(existing) !== mode) {
      model.setBridgeMode(this.state, clipIndex, mode);
    }
    this.selected = clipIndex;
    this.selectionAnchor = clipIndex;
    this.selectedIds = new Set([box.id]);
    this.commit();
    this.host.undoStep?.();
    this.setTab('box');
    this.bridgeDetails.open = true;
    this.inspect({ kind: 'clip', box: box.id, reveal: true });
    return true;
  }

  async rerenderFromClip(clipIndex) {
    if (this.promptDraftsReady?.() === false) return null;
    const box = this.state.boxes[clipIndex];
    if (!box) return null;
    this.select(clipIndex);
    const following = tracks.followingIndex(this.state, clipIndex);
    const rebuild = following != null && !model.isFresh(this.state, following)
      && hasTake(this.statusOf(this.state.boxes[following]));
    return this.queueBatchTarget({ count: 1, boxIndex: clipIndex, rebuild });
  }

  applyBlockerAction(action) {
    if (!action?.id) return false;
    const params = action.params ?? {};
    if (action.id === 'choose_first_frame') {
      const idx = Number.isInteger(params.index) ? params.index : this.selected;
      if (idx !== this.selected && this.state.boxes[idx]) this.select(idx);
      this.setTab('box');
      const video = this.video?.();
      if (video && !this.readOnly.length) {
        this.pins.set(`frames:${video.id}`, true);
        this.renderPanel();
      } else {
        this.frameSettings?.set?.(true);
      }
      this.firstField?.scrollIntoView?.({ block: 'center' });
      const focusable = this.firstPicker?.querySelector?.('button, input, select, [tabindex]')
        ?? this.firstField?.querySelector?.('button, input, select')
        ?? this.frameSettings?.head;
      focusable?.focus?.();
      return true;
    }
    if (this.readOnly.length || this.promptDraftsReady?.() === false) return false;
    if (action.id === 'fix_overlaps') {
      return this.fixTrackOverlaps();
    }
    const idx = Number.isInteger(params.index) ? params.index : this.selected;
    if (!this.state.boxes[idx]) return false;
    if (action.id === 'set_cut') {
      this.host.undoStep?.();
      if (this.state.bible) model.setJoin(this.state, idx, 'cut', '', this.host.context());
      else model.setCut(this.state, idx, params.cut !== false, this.host.context());
      this.commit();
      this.host.undoStep?.();
      return true;
    }
    if (action.id === 'snap_to_grid' || action.id === 'set_frames') {
      if (!Number.isFinite(Number(params.frames))) return false;
      this.host.undoStep?.();
      model.setFrames(this.state, idx, Number(params.frames), this.host.context());
      this.commit();
      this.host.undoStep?.();
      return true;
    }
    return false;
  }

  fixTrackOverlaps() {
    if (this.readOnly.length || this.promptDraftsReady?.() === false) return false;
    if (!tracks.enabled(this.state)) return false;
    const overlaps = tracks.findOverlaps(this.state, (_, i) => model.visibleFrames(this.state, i));
    if (!overlaps.length) return false;
    this.host.undoStep?.();
    const moved = tracks.resolveOverlaps(this.state, { duration: (_, i) => model.visibleFrames(this.state, i) });
    model.clearNonLastLoop(this.state);
    this.commit();
    this.host.undoStep?.();
    const trackNames = [...new Set(moved.map((m) => m.trackName))];
    this.followNote = moved.length
      ? `Fixed clip overlaps: shifted ${moved.length} ${moved.length === 1 ? 'clip' : 'clips'} right on ${trackNames.join(', ')}.`
      : '';
    this.renderHint();
    return true;
  }

  renderSeamBanner() {
    if (!this.seamBannerEl) return;
    const ok = this.status?.ok === true;
    const overlaps = tracks.enabled(this.state)
      ? tracks.findOverlaps(this.state, (_, i) => model.visibleFrames(this.state, i))
      : [];
    const warnings = [];
    if (ok) {
      const seen = new Set();
      const accept = (idx, w) => {
        if (idx < 0 || idx >= this.state.boxes.length) return;
        const isLoopWarning = w.kind === 'stale_loop' || w.kind === 'loop_tail_trimmed';
        if (!isLoopWarning && !w.actions?.length && w.kind !== 'tail_changed' && w.kind !== 'stale_continuation') return;
        if (isLoopWarning) {
          if (!model.isLoopClosing(this.state, idx)) return;
        } else {
          // Hide immediately once the user explicitly flips the clip to a Cut / Bridge, without waiting for status.
          if (model.isFresh(this.state, idx)) return;
        }
        const key = `${idx}:${w.kind}:${w.message}`;
        if (seen.has(key)) return;
        seen.add(key);
        warnings.push({ idx, warning: w });
      };
      const topList = Array.isArray(this.status.seam_warnings) ? this.status.seam_warnings : [];
      for (const w of topList) {
        const idx = w.box
          ? this.state.boxes.findIndex((b) => b.id === w.box)
          : (Number.isInteger(w.index) ? w.index - 1 : -1);
        accept(idx, w);
      }
      this.state.boxes.forEach((box, idx) => {
        for (const w of this.statusOf(box)?.seam_warnings ?? []) accept(idx, w);
      });
    }
    this.seamBannerEl.hidden = !overlaps.length && !warnings.length;
    if (!overlaps.length && !warnings.length) {
      if (this.seamBannerEl.firstChild) this.seamBannerEl.replaceChildren();
      return;
    }
    const locked = this.readOnly.length > 0;
    const rows = [];
    if (overlaps.length) {
      const row = el('div', 'h3ct-seam-banner-row');
      row.dataset.overlapRepair = '1';
      let msg;
      if (overlaps.length === 1) {
        const o = overlaps[0];
        const unit = o.overlap === 1 ? 'frame' : 'frames';
        msg = `⚠ Clip ${o.leftIndex + 1} and Clip ${o.rightIndex + 1} overlap by ${o.overlap} ${unit} on ${o.trackName}. Status and rendering are paused until fixed.`;
      } else {
        const preview = overlaps.slice(0, 3)
          .map((o) => `Clip ${o.leftIndex + 1} & Clip ${o.rightIndex + 1} (${o.overlap}f on ${o.trackName})`)
          .join(', ');
        const more = overlaps.length > 3 ? `, and ${overlaps.length - 3} more` : '';
        msg = `⚠ ${overlaps.length} clip overlaps found: ${preview}${more}. Status and rendering are paused until fixed.`;
      }
      const actions = el('span', 'h3ct-seam-banner-actions');
      const fixBtn = button(
        'Fix overlaps',
        'Shift overlapping clips right on their video track without deleting any clips (undoable)',
        () => this.fixTrackOverlaps(),
        'h3ct-primary',
      );
      fixBtn.disabled = locked;
      actions.append(fixBtn);
      row.append(el('span', 'h3ct-seam-banner-text', msg), actions);
      rows.push(row);
    }
    for (const { idx, warning } of warnings) {
      const clipNum = idx + 1;
      const row = el('div', 'h3ct-seam-banner-row');
      row.dataset.box = this.state.boxes[idx]?.id ?? '';
      const text = el('span', 'h3ct-seam-banner-text',
        `⚠ ${warning.message || (warning.kind === 'stale_loop'
          ? `Clip ${clipNum} loop closing frame is outdated.`
          : warning.kind === 'loop_tail_trimmed'
            ? `Clip ${clipNum} has a right trim, pausing the 1-frame loop seam trim.`
            : `Clip ${clipNum} continuation seam changed.`)}`);
      const actions = el('span', 'h3ct-seam-banner-actions');
      if (warning.kind === 'stale_loop') {
        const offBtn = button('Turn off Loop to start', `Turn off Loop to start on clip ${clipNum} (undoable)`, () => this.setLoopToStart(false, idx));
        offBtn.disabled = locked;
        const rerenderBtn = button(`Re-render clip ${clipNum}`, `Re-render clip ${clipNum} to match the updated opening frame`, () => this.rerenderFromClip(idx), 'h3ct-primary');
        rerenderBtn.disabled = locked || this.queuing || this.host.hasVideo?.() === false;
        actions.append(offBtn, rerenderBtn);
      } else if (warning.kind === 'loop_tail_trimmed') {
        const clearTrimBtn = button('Clear tail trim', `Restore full ending of clip ${clipNum} so the seamless loop trim is active`, () => {
          if (this.readOnly.length) return;
          this.host.undoStep?.();
          model.trimClip(this.state, idx, { trim_out: null });
          this.commit();
          this.host.undoStep?.();
        }, 'h3ct-primary');
        clearTrimBtn.disabled = locked;
        const offBtn = button('Turn off Loop to start', `Turn off Loop to start on clip ${clipNum} (undoable)`, () => this.setLoopToStart(false, idx));
        offBtn.disabled = locked;
        actions.append(clearTrimBtn, offBtn);
      } else {
        const keepBtn = button('Keep as Cut', `Flip clip ${clipNum} to a Cut (undoable)`, () => this.keepSeamAsCut(idx));
        keepBtn.disabled = locked;
        const editBridgeBtn = button('In-Place Replace (0s)', `Convert seam before clip ${clipNum} to a Cut and add a zero-time in-place Join Bridge`, () => this.insertBridgeAtSeam(idx, 'edit'));
        editBridgeBtn.disabled = locked;
        const bridgeBtn = button('Insert Bridge', `Convert seam before clip ${clipNum} to a Cut and draft an insertion Bridge`, () => this.insertBridgeAtSeam(idx, model.lockedClips(this.state).length ? 'edit' : 'flf2va'));
        bridgeBtn.disabled = locked;
        const rerenderBtn = button(`Re-render from clip ${clipNum}`, `Re-render clip ${clipNum} carrying from the updated preceding tail`, () => this.rerenderFromClip(idx), 'h3ct-primary');
        rerenderBtn.disabled = locked || this.queuing || this.host.hasVideo?.() === false;
        actions.append(keepBtn, editBridgeBtn, bridgeBtn, rerenderBtn);
      }
      row.append(text, actions);
      rows.push(row);
    }
    this.seamBannerEl.replaceChildren(...rows);
  }

  runSingleOrFreshPreflightGate({
    steps = [],
    title = 'Continuity Preflight',
    opener = null,
    manageBatchBusy = false,
    allowUpstreamPromotion = true,
  } = {}) {
    const normalizedSteps = Array.isArray(steps) ? steps.map((s) => ({ ...s })) : [];
    if (this.readOnly?.length || !normalizedSteps.length || !this.state?.boxes?.length) {
      return { action: 'proceed', steps: normalizedSteps };
    }
    const boxStatuses = new Map();
    if (this.statusById) {
      for (const box of this.state.boxes) {
        const rawStatus = this.statusOf(box)?.status;
        if (typeof rawStatus === 'string' && rawStatus) {
          const normalizedStatus = (rawStatus === 'next' || rawStatus === 'waiting') ? 'pending' : rawStatus;
          boxStatuses.set(box.id, normalizedStatus);
        }
      }
    }
    const contextFrames = this.host?.context?.() ?? null;
    const report = runContinuityPreflight(this.state, {
      steps: normalizedSteps,
      contextFrames,
      boxStatuses,
    });
    const estimateVramFn = typeof this.host?.estimateVram === 'function'
      ? (payload) => this.host.estimateVram(payload)
      : null;
    const releaseLocalLlmFn = typeof this.host?.releaseLocalLlm === 'function'
      ? () => this.host.releaseLocalLlm()
      : null;
    const openPreflight = (initialVramEstimate = null, ownsBatchBusy = manageBatchBusy) => (async () => {
      if (ownsBatchBusy) {
        this.batchBusy = true;
        this.expandedTimeline?.syncQueuingState?.();
        this.renderHead();
      }
      try {
        const result = await openContinuityPreflightDialog({
          timeline: this.state,
          steps: normalizedSteps,
          boxStatuses,
          contextFrames,
          title,
          opener,
          editor: this,
          canMutateTimeline: !this.readOnly?.length,
          allowUpstreamPromotion: Boolean(allowUpstreamPromotion),
          estimateVram: estimateVramFn,
          initialVramEstimate,
          releaseLocalLlm: releaseLocalLlmFn,
        });
        return result ?? { action: 'cancel', steps: normalizedSteps };
      } finally {
        if (ownsBatchBusy) {
          this.batchBusy = false;
          this.expandedTimeline?.syncQueuingState?.();
          this.renderHead();
        }
      }
    })();
    if (!report?.warnings?.length) {
      if (!estimateVramFn) {
        return { action: 'proceed', steps: normalizedSteps, report };
      }
      return (async () => {
        if (manageBatchBusy) {
          this.batchBusy = true;
          this.expandedTimeline?.syncQueuingState?.();
          this.renderHead();
        }
        try {
          const queuedIds = new Set(
            normalizedSteps.filter((s) => s && s.kind === 'box' && typeof s.id === 'string').map((s) => s.id),
          );
          let totalFrames = 0;
          let maxClipFrames = 0;
          for (const clip of this.state.boxes) {
            if (!clip || clip.imported === true || clip.disabled === true) continue;
            if (queuedIds.size > 0 && !queuedIds.has(clip.id)) continue;
            const frames = Number(clip.frames);
            if (Number.isFinite(frames) && frames > 0) {
              totalFrames += frames;
              if (frames > maxClipFrames) maxClipFrames = frames;
            }
          }
          let vramEst = null;
          try {
            vramEst = await estimateVramFn({
              workload: {
                step_count: normalizedSteps.length,
                total_frames: totalFrames,
                max_clip_frames: maxClipFrames,
                is_video: true,
                vae_chunking: false,
              },
              timing: loadRenderStepTiming(),
            });
          } catch {
            vramEst = null;
          }
          if (vramEst && (vramEst.risk === 'tight' || vramEst.risk === 'high_risk')) {
            return await openPreflight(vramEst, false);
          }
          return { action: 'proceed', steps: normalizedSteps, report };
        } finally {
          if (manageBatchBusy) {
            this.batchBusy = false;
            this.expandedTimeline?.syncQueuingState?.();
            this.renderHead();
          }
        }
      })();
    }
    return openPreflight(null);
  }

  async queue() {
    if (this.promptDraftsReady?.() === false) return;
    if (this.readOnly?.length || this.batchBusy || this.queuing || this.host.feeding?.()) return;
    if (this.stale || !this.status?.ok || this.status.unavailable) await this.host.refresh?.();
    if (this.promptDraftsReady?.() === false || this.readOnly?.length || this.batchBusy || this.queuing || this.host.feeding?.()) return;
    const remaining = this.remaining();
    const outdated = this.outdatedCount();
    const rerenderable = (!remaining && !outdated && !this.host.isManaged?.()) ? this.rerenderableCount() : 0;
    if (!remaining && !outdated && !rerenderable) return;
    if (this.host.isManaged?.()) {
      await this.submit(Math.max(1, remaining + outdated));
      return;
    }
    if (!outdated && !rerenderable) {
      const unrenderedSteps = [];
      const staleOrMissing = this.stale || !this.status?.ok;
      for (let i = 0; i < (this.state.boxes?.length ?? 0); i += 1) {
        const box = this.state.boxes[i];
        const boxStatus = this.statusOf(box);
        const include = staleOrMissing
          ? box.imported !== true
          : needsAutoRender(box, boxStatus);
        if (include) {
          unrenderedSteps.push({
            kind: 'box',
            id: box.id,
            number: i + 1,
            role: boxStatus?.status === 'outdated' ? 'outdated' : 'unrendered',
          });
        }
      }
      if (unrenderedSteps.length > 0) {
        const opener = (typeof document !== 'undefined' && document.activeElement?.tagName === 'BUTTON')
          ? document.activeElement
          : this.renderButton;
        const canPromote = !this.host?.isManaged?.() && typeof this.host.queueSteps === 'function';
        const gate = await this.runSingleOrFreshPreflightGate({
          steps: unrenderedSteps,
          title: unrenderedSteps.length === 1
            ? `Continuity Preflight · Clip ${unrenderedSteps[0].number}`
            : 'Continuity Preflight · Sequence',
          opener,
          manageBatchBusy: true,
          allowUpstreamPromotion: canPromote,
        });
        if (gate.action === 'cancel') return;
        if (canPromote && gate.action === 'promote_steps' && gate.steps?.length) {
          await this.submitSteps(gate.steps);
          return;
        }
      }
      const nextRemaining = this.remaining();
      if (nextRemaining > 0) await this.submit(nextRemaining);
      return;
    }
    if (typeof this.host.batchPreflight !== 'function') {
      if (remaining > 0) await this.submit(remaining);
      return;
    }
    const rerenderAll = !remaining && !outdated && rerenderable > 0;
    const opener = (typeof document !== 'undefined' && document.activeElement?.tagName === 'BUTTON')
      ? document.activeElement
      : this.renderButton;
    this.batchBusy = true;
    this.expandedTimeline?.syncQueuingState?.();
    this.renderHead();
    let result = null;
    let fallbackRemaining = 0;
    try {
      const preflight = await this.host.batchPreflight(rerenderAll ? {includeAll: true} : undefined);
      if (!preflight?.plan?.ok) {
        this.setStatus({
          ok: false,
          error: preflight?.plan?.error ?? (
            rerenderAll
              ? 'Could not inspect clips for batch re-render.'
              : 'Could not inspect outdated clips for batch render.'
          ),
        });
        return;
      }
      if (rerenderAll) {
        if (!preflight.plan.rendered_items?.length && !preflight.plan.steps?.length) return;
        result = await openBatchRenderDialog({
          plan: preflight.plan,
          mode: 'rerender_all',
          opener,
          timeline: this.state,
          editor: this,
          onTimelineMutated: () => { preflight.refreshSnapshot?.(); },
          estimateVram: typeof this.host?.estimateVram === 'function'
            ? (payload) => this.host.estimateVram(payload)
            : null,
          releaseLocalLlm: typeof this.host?.releaseLocalLlm === 'function'
            ? () => this.host.releaseLocalLlm()
            : null,
        });
        if (!result || result.action === 'cancel') return;
        if (typeof preflight.isUnchanged === 'function' && !preflight.isUnchanged()) {
          this.setStatus({ok: false, error: 'The Timeline changed while reviewing the batch; press Render again.'});
          return;
        }
      } else if (!preflight.plan.outdated_items?.length) {
        fallbackRemaining = this.remaining();
        if (!fallbackRemaining) return;
      } else {
        result = await openBatchRenderDialog({
          plan: preflight.plan,
          opener,
          timeline: this.state,
          editor: this,
          onTimelineMutated: () => { preflight.refreshSnapshot?.(); },
          estimateVram: typeof this.host?.estimateVram === 'function'
            ? (payload) => this.host.estimateVram(payload)
            : null,
          releaseLocalLlm: typeof this.host?.releaseLocalLlm === 'function'
            ? () => this.host.releaseLocalLlm()
            : null,
        });
        if (!result || result.action === 'cancel') return;
        if (typeof preflight.isUnchanged === 'function' && !preflight.isUnchanged()) {
          this.setStatus({ok: false, error: 'The Timeline changed while reviewing the batch; press Render again.'});
          return;
        }
      }
    } catch (error) {
      this.setStatus({ok: false, error: `Could not prepare batch render: ${formatUserError(error, 'Check the ComfyUI console and try again.')}`});
      return;
    } finally {
      this.batchBusy = false;
      this.expandedTimeline?.syncQueuingState?.();
      this.renderHead();
    }
    if (fallbackRemaining > 0) {
      await this.submit(fallbackRemaining);
      return;
    }
    if (result.action === 'skip_outdated') {
      const nextRemaining = this.remaining();
      if (nextRemaining > 0) await this.submit(nextRemaining);
      return;
    }
    if (result.action === 'render') {
      const steps = result.steps ?? [];
      if (!steps.length) return;
      if (!rerenderAll && !result.keepSeeds && !steps.some((step) => step.role !== 'unrendered' || step.keep_seed)) {
        const nextRemaining = this.remaining();
        if (nextRemaining > 0) await this.submit(nextRemaining);
        return;
      }
      await this.submitSteps(steps);
    }
  }

  async queueSelected() {
    if (this.promptDraftsReady?.() === false) return;
    if (this.readOnly?.length || this.batchBusy || this.queuing || this.host.feeding?.()) return;
    if (this.host.hasVideo?.() === false) return;
    this.syncSelectedIds();
    const ids = [...this.selectedIds];
    if (!ids.length) return;
    if (this.stale || !this.status?.ok || this.status.unavailable) await this.host.refresh?.();
    if (this.promptDraftsReady?.() === false || this.readOnly?.length || this.batchBusy || this.queuing || this.host.feeding?.()) return;
    if (typeof this.host.batchPreflight !== 'function') return;
    const opener = (typeof document !== 'undefined' && document.activeElement?.tagName === 'BUTTON')
      ? document.activeElement
      : (this.bulkInspector?.renderBtn ?? this.renderButton);
    this.batchBusy = true;
    this.expandedTimeline?.syncQueuingState?.();
    this.renderHead();
    if (this.selectedIds.size > 1) this.bulkInspector?.render();
    let result = null;
    try {
      const preflight = await this.host.batchPreflight({ includeAll: true });
      if (!preflight?.plan?.ok) {
        this.setStatus({
          ok: false,
          error: preflight?.plan?.error ?? 'Could not inspect selected clips for batch render.',
        });
        return;
      }
      result = await openBatchRenderDialog({
        plan: preflight.plan,
        mode: 'selected',
        initialSelectedIds: ids,
        opener,
        timeline: this.state,
        editor: this,
        onTimelineMutated: () => { preflight.refreshSnapshot?.(); },
        estimateVram: typeof this.host?.estimateVram === 'function'
          ? (payload) => this.host.estimateVram(payload)
          : null,
        releaseLocalLlm: typeof this.host?.releaseLocalLlm === 'function'
          ? () => this.host.releaseLocalLlm()
          : null,
      });
      if (!result || result.action === 'cancel') return;
      if (typeof preflight.isUnchanged === 'function' && !preflight.isUnchanged()) {
        this.setStatus({ ok: false, error: 'The Timeline changed while reviewing the batch; press Render Selected again.' });
        return;
      }
    } catch (error) {
      this.setStatus({ ok: false, error: `Could not prepare batch render: ${formatUserError(error, 'Try again.')}` });
      return;
    } finally {
      this.batchBusy = false;
      this.expandedTimeline?.syncQueuingState?.();
      this.renderHead();
      if (this.selectedIds.size > 1) this.bulkInspector?.render();
    }
    if (result.action === 'skip_outdated') {
      const nextRemaining = this.remaining();
      if (nextRemaining > 0) await this.submit(nextRemaining);
      return;
    }
    if (result.action === 'render') {
      const steps = result.steps ?? [];
      if (!steps.length) return;
      await this.submitSteps(steps);
    }
  }

  closeExtendDialog(options = {}) {
    return closeExtendDialog(options);
  }

  openExtendDialog(indexOrId, { direction = 'tail', anchorEl = null, initialDeltaFrames = null, mount = null, onClose = null } = {}) {
    if (this.promptDraftsReady?.() === false) return null;
    if (this.readOnly?.length) return null;
    const boxes = this.state?.boxes ?? [];
    const idx = typeof indexOrId === 'number'
      ? indexOrId
      : boxes.findIndex((b) => b?.id === indexOrId);
    if (idx < 0 || idx >= boxes.length) return null;
    if (!this.guardTrackLock(boxes[idx])) return null;
    if (!this.isClipRendered(idx)) return null;
    if (this.selected !== idx) this.select(idx);
    return openExtendDialog({
      editor: this,
      idx,
      direction,
      anchorEl,
      initialDeltaFrames,
      mount,
      onClose,
    });
  }

  async extendClip(indexOrId, options = {}) {
    if (this.promptDraftsReady?.() === false) return null;
    if (this.readOnly?.length) return null;
    const boxes = this.state?.boxes ?? [];
    const idx = typeof indexOrId === 'number'
      ? indexOrId
      : boxes.findIndex((b) => b?.id === indexOrId);
    if (idx < 0 || idx >= boxes.length) throw new Error('Clip not found.');
    const box = boxes[idx];
    if (!this.guardTrackLock(box)) {
      throw new Error(tracks.trackLockedMessage(this.state, box.track));
    }
    const direction = options.direction;
    const deltaFrames = Number(options.deltaFrames ?? options.delta_frames);
    const snapMode = options.snapMode ?? options.snap_mode ?? 'grid';
    const contextFrames = options.contextFrames ?? options.context_frames ?? this.host?.context?.();
    const ripple = options.ripple !== undefined ? Boolean(options.ripple) : true;
    const carryAudio = options.carryAudio ?? options.carry_audio ?? true;
    const audioContinuation = options.audioContinuation ?? options.audio_continuation ?? 'freeze';
    const audioFeather = options.audioFeather ?? options.audio_feather;
    const haloTicks = options.haloTicks ?? options.halo_ticks;
    const extendPrompt = options.extendPrompt ?? options.extend_prompt ?? options.prompt ?? '';
    const seed = options.seed;
    const andRender = Boolean(options.andRender);

    const attached = Boolean(this.host?.isManaged?.() && typeof this.host?.extendClip === 'function');
    if (attached) {
      const payload = {
        direction,
        delta_frames: deltaFrames,
        snap_mode: snapMode,
        ripple,
        carry_audio: Boolean(carryAudio),
        audio_continuation: audioContinuation,
        extend_prompt: extendPrompt,
      };
      if (contextFrames !== undefined && contextFrames !== null) payload.context_frames = contextFrames;
      if (audioFeather !== undefined && audioFeather !== null) payload.audio_feather = audioFeather;
      if (haloTicks !== undefined && haloTicks !== null) payload.halo_ticks = haloTicks;
      if (seed !== undefined && seed !== null) payload.seed = seed;
      const res = await this.host.extendClip(box.id, payload);
      const plan = res?.extend_plan ?? null;
      const liveIdx = (this.state?.boxes ?? []).findIndex((b) => b?.id === box.id);
      if (liveIdx >= 0) this.select(liveIdx);
      if (andRender && plan?.needs_generation !== false) {
        if (typeof this.host?.renderProjectClip === 'function') {
          await this.host.renderProjectClip(box.id);
        } else {
          await this.queueSelected();
        }
      }
      return { ok: true, attached: true, plan, result: res };
    }

    this.host?.undoStep?.();
    const { plan, spec } = applyExtendClipToTimeline(this.state, {
      boxId: box.id,
      direction,
      deltaFrames,
      snapMode,
      contextFrames,
      timelineContextFrames: this.host?.context?.() ?? 39,
      ripple,
      carryAudio: Boolean(carryAudio),
      audioContinuation,
      audioFeather,
      haloTicks,
      extendPrompt,
      seed,
      renderedExtendDone: this.statusOf(box)?.generative_extend_done ?? null,
    });
    this.commit();
    this.host?.undoStep?.();
    const liveIdx = (this.state?.boxes ?? []).findIndex((b) => b?.id === box.id);
    if (liveIdx >= 0) this.select(liveIdx);
    if (andRender && plan.needs_generation) {
      await this.queueSelected();
    }
    return { ok: true, attached: false, plan, spec };
  }

  async submitSteps(steps) {
    if (this.promptDraftsReady?.() === false) return false;
    if (this.readOnly?.length || this.queuing || !steps?.length) return false;
    const needsSeedCheck = steps.some((step) => step.kind !== 'bridge');
    if (needsSeedCheck && this.seedInput?.validity?.valid === false) return false;
    this.queuing = true;
    this.expandedTimeline?.syncQueuingState?.();
    this.renderHead();
    this.renderPanelInfo();
    try {
      const result = await this.host.queueSteps(steps);
      return !result?.preflightBlocked;
    } catch (error) {
      if (error?.preflightBlocked) return false;
      this.setStatus({ok: false, error: `Could not queue: ${formatUserError(error, 'Check the ComfyUI console and try again.')}`});
      return false;
    } finally {
      this.queuing = false;
      this.expandedTimeline?.syncQueuingState?.();
      this.renderHead();
      this.renderPanelInfo();
    }
  }

  async queueNext() {
    if (this.promptDraftsReady?.() === false) return;
    if (this.readOnly?.length || this.batchBusy || this.queuing || this.host.feeding?.()) return;
    if (this.stale || !this.status?.ok || this.status.unavailable) await this.host.refresh?.();
    if (this.promptDraftsReady?.() === false || this.readOnly?.length || this.batchBusy || this.queuing || this.host.feeding?.()) return;
    if (this.remaining() <= 0) return;
    const nextNum = this.nextBox();
    const nextBoxObj = nextNum != null ? this.state.boxes[nextNum - 1] : null;
    if (nextBoxObj) {
      const opener = (typeof document !== 'undefined' && document.activeElement?.tagName === 'BUTTON')
        ? document.activeElement
        : this.renderNextButton;
      const staleOrMissing = this.stale || !this.status?.ok;
      const nextBoxStatus = this.statusOf(nextBoxObj);
      const targetStatus = nextBoxStatus?.status;
      const isLayerOnlyTarget = !staleOrMissing
        && !needsAutoRender(nextBoxObj, nextBoxStatus)
        && videosToRender(nextBoxObj, nextBoxStatus).length > 0;
      const canPromote = !this.host?.isManaged?.()
        && typeof this.host.queueSteps === 'function'
        && !isLayerOnlyTarget;
      const gate = await this.runSingleOrFreshPreflightGate({
        steps: [{
          kind: 'box',
          id: nextBoxObj.id,
          number: nextNum,
          role: targetStatus === 'outdated' ? 'outdated' : 'unrendered',
        }],
        title: `Continuity Preflight · Clip ${nextNum}`,
        opener,
        manageBatchBusy: true,
        allowUpstreamPromotion: canPromote,
      });
      if (gate.action === 'cancel') return;
      if (canPromote && gate.action === 'promote_steps' && gate.steps?.length) {
        await this.submitSteps(gate.steps);
        return;
      }
    }
    if (this.remaining() > 0) await this.submit(1);
  }

  // Unified 1..6 multi-take batching for box, layer, and patch targets:
  // 1) Pre-allocates distinct seeds (preserving fixed seed on run 0 without mutating it; commits once before loop),
  // 2) Unifies box / layer / patch targets cleanly,
  // 3) Passes rebuild continuity approval.receipt ONLY on run === 0,
  // 4) Sets deferFullVideo = (run < count - 1) so full_video rebuilds once after the final take.
  async queueBatchTarget({ count = 1, boxIndex = this.selected, layerId = null, patchId = null, rebuild = false } = {}) {
    const clamped = Number.isFinite(Number(count))
      ? Math.min(MAX_TAKES, Math.max(1, Math.round(Number(count))))
      : 1;
    const outcome = { requested: clamped, queued: 0, remaining: clamped, retryable: false, seeds: [] };
    if (this.promptDraftsReady?.() === false) return outcome;
    const box = this.state?.boxes?.[boxIndex];
    if (!box || (typeof this.host.hasVideo === 'function' && !this.host.hasVideo())
        || this.readOnly?.length || this.queuing || this.queueBatch || this.host.batchActive?.()
        || this.seedInput?.validity?.valid === false) {
      return outcome;
    }
    const id = box.id;
    let layerObj = null;
    let patchObj = null;
    if (layerId != null) {
      layerObj = (box.layers ?? []).find((item) => item.id === layerId) ?? null;
      if (!layerObj) return outcome;
    } else if (patchId != null) {
      patchObj = (box.patches ?? []).find((item) => item.id === patchId) ?? null;
      if (!patchObj) return outcome;
    }
    const startedSelected = this.selected;
    const isBoxTarget = layerId == null && patchId == null;
    const same = () => {
      const currentBox = this.state.boxes[boxIndex];
      if (!currentBox || currentBox.id !== id) return false;
      if (layerId != null) return (currentBox.layers ?? []).some((item) => item.id === layerId);
      if (patchId != null) return (currentBox.patches ?? []).some((item) => item.id === patchId);
      return boxIndex !== startedSelected
        || (this.box?.()?.id === id && (this.pickedLayer?.()?.id ?? null) === null);
    };
    this.queueBatch = true;
    if (this.boxRenderButton) this.boxRenderButton.disabled = true;
    if (this.boxRebuildButton) this.boxRebuildButton.disabled = true;
    let editBackup = null;
    const restoreEditBackup = () => {
      if (!editBackup) return;
      const cur = this.state.boxes[boxIndex];
      if (cur && cur.id === id) {
        this.state.boxes[boxIndex] = editBackup;
        this.commit();
      }
    };
    try {
      if (patchId == null) {
        const opener = (typeof document !== 'undefined' && document.activeElement?.tagName === 'BUTTON')
          ? document.activeElement
          : (rebuild ? this.boxRebuildButton : this.boxRenderButton);
        const targetStatus = this.statusById ? this.statusOf(box)?.status : null;
        const canPromote = isBoxTarget
          && clamped === 1
          && !rebuild
          && !this.host?.isManaged?.()
          && typeof this.host.queueSteps === 'function';
        const gateOrPromise = this.runSingleOrFreshPreflightGate({
          steps: [{
            kind: 'box',
            id: box.id,
            number: boxIndex + 1,
            role: targetStatus === 'outdated' ? 'outdated' : 'unrendered',
          }],
          title: `Continuity Preflight · Clip ${boxIndex + 1}`,
          opener,
          allowUpstreamPromotion: canPromote,
        });
        const gate = typeof gateOrPromise?.then === 'function' ? await gateOrPromise : gateOrPromise;
        if (gate.action === 'cancel') {
          return outcome;
        }
        if (!same()) {
          this.setStatus({ ok: false, error: `Queued 0 of ${clamped} takes. The selected clip changed; ${clamped} takes were not queued.` });
          return outcome;
        }
        if (canPromote && gate.action === 'promote_steps' && gate.steps?.length) {
          const ok = await this.submitSteps(gate.steps);
          if (ok) {
            outcome.queued = clamped;
            outcome.remaining = 0;
          }
          return outcome;
        }
      }
      const liveBox = this.state.boxes[boxIndex];
      if (!liveBox || liveBox.id !== id) {
        this.setStatus({ ok: false, error: `Queued 0 of ${clamped} takes. The selected clip changed; ${clamped} takes were not queued.` });
        return outcome;
      }
      editBackup = (isBoxTarget && model.hasRenderableClipEdits(this.state, boxIndex))
        ? structuredClone(liveBox)
        : null;
      if (editBackup) {
        this.host.undoStep?.();
        model.commitClipEditsForRender(this.state, boxIndex, this.host.context());
        this.commit();
      }
      // Only whole-clip box renders can replace a continuation; layers always pass rebuild=false, and patches skip box preflight.
      const approval = patchId == null
        ? await this.host.preflight?.(boxIndex + 1, (rebuild && isBoxTarget) ? 1 : clamped, Boolean(rebuild && isBoxTarget))
        : null;
      if (approval?.cancelled) {
        restoreEditBackup();
        return outcome;
      }
      if (!same()) {
        restoreEditBackup();
        this.setStatus({ ok: false, error: `Queued 0 of ${clamped} takes. The selected clip changed; ${clamped} takes were not queued.` });
        return outcome;
      }
      const activeBox = this.state.boxes[boxIndex];
      const activeLayer = layerId != null ? (activeBox.layers ?? []).find((item) => item.id === layerId) ?? layerObj : null;
      const activePatch = patchId != null ? (activeBox.patches ?? []).find((item) => item.id === patchId) ?? patchObj : null;
      const seedTarget = activePatch ?? activeLayer ?? activeBox;
      const savedSeed = seedTarget.seed ?? (activePatch ? activeBox.seed : undefined);
      const seedMode = seedTarget.seed_mode ?? activeBox.seed_mode ?? 'fixed';
      const seeds = allocateBatchSeeds(clamped, savedSeed, seedMode);
      outcome.seeds = seeds;
      // Commit ONCE before the loop; never overwrite a fixed saved seed.
      if (seedMode === 'randomize' || (savedSeed == null && !patchObj)) {
        seedTarget.seed = seeds[0];
        this.commit();
      }
      for (let run = 0; run < clamped; run += 1) {
        if (!same()) {
          this.setStatus({ ok: false, error: `Queued ${outcome.queued} of ${clamped} takes. The selected clip changed; ${outcome.remaining} takes were not queued.` });
          return outcome;
        }
        const singleDirect = clamped === 1 && patchId == null;
        const runReceipt = run === 0
          ? (isBoxTarget ? (approval?.receipt ?? (singleDirect ? undefined : null)) : (singleDirect ? approval?.receipt : null))
          : null;
        const deferFullVideo = run < clamped - 1;
        const options = singleDirect ? null : { seedOverride: seeds[run], deferFullVideo };
        if (!await this.submit(1, isBoxTarget ? boxIndex + 1 : null, null, runReceipt, layerId, patchId, options)) {
          outcome.retryable = same();
          const detail = this.status?.error ?? 'Could not queue this take.';
          if (outcome.queued > 0) {
            this.setStatus({
              ok: false,
              error: `Queued ${outcome.queued} of ${clamped} takes. ${outcome.retryable
                ? `${outcome.remaining} takes remain; Generate retries the remaining takes.`
                : `The selected clip changed; ${outcome.remaining} takes were not queued.`} ${detail}`,
            });
          }
          return outcome;
        }
        outcome.queued += 1;
        outcome.remaining -= 1;
      }
      return outcome;
    } catch (error) {
      if (outcome.queued === 0) restoreEditBackup();
      this.setStatus({ ok: false, error: formatUserError(error, 'Could not complete the request. Try again.') });
      return outcome;
    } finally {
      this.queueBatch = false;
      this.renderHead();
      this.renderPanelInfo();
    }
  }

  // Queues takes using the selected clip's seed mode; stop if its identity or position changes.
  async queueBox(count = 1, { rebuild = false } = {}) {
    const layerId = this.pickedLayer?.()?.id ?? null;
    return this.queueBatchTarget({ count, boxIndex: this.selected, layerId, patchId: null, rebuild });
  }

  async queuePatch(patchId, count = 1, { boxIndex = this.selected } = {}) {
    return this.queueBatchTarget({ count, boxIndex, layerId: null, patchId, rebuild: false });
  }

  generateLabel() {
    const count = this.takeCount(), label = this.pickedLabel();
    if (!label) {
      if (model.isImported(this.state, this.selected)) {
        return count > 1 ? `Regenerate ${count} takes with H3` : 'Regenerate with H3';
      }
      return renderLabel(this.selected + 1, count);
    }
    return count > 1 ? `Generate ${count} takes of ${label}` : `Generate video ${label}`;
  }

  // The takes Render box queues: the count beside it, from 1 to MAX_TAKES.
  takeCount() {
    const count = Math.round(Number(this.countInput.value));
    return Number.isFinite(count) ? Math.min(MAX_TAKES, Math.max(1, count)) : 1;
  }

  async queueBridge() {
    const bridge = model.bridgeOf(this.state, this.selected);
    if (!bridge || this.queuing || this.host.batchActive?.()) return;
    await this.submit(1, null, bridge.before);
  }

  // Whether the run was queued: false while another is being queued, or when queueing failed.
  // `layer` / `patch` target one of a clip's other videos or patches; `options` carries `{ seedOverride, deferFullVideo }`.
  async submit(count, box, bridge, receipt, layer = null, patch = null, options = null) {
    if (this.promptDraftsReady?.() === false) return false;
    if (this.readOnly?.length || this.queuing || (bridge == null && this.seedInput?.validity?.valid === false)) return false;
    this.queuing = true;
    this.expandedTimeline?.syncQueuingState?.();
    this.renderHead();
    this.renderPanelInfo();
    try {
      const hasPreallocated = options != null && options.seedOverride != null;
      // Multi-step non-managed whole-sequence batches run on the server, which prepares trims/seeds lazily per step.
      const isServerBatch = !this.host.isManaged?.()
        && count >= 2
        && box == null
        && bridge == null
        && layer == null
        && patch == null
        && options?.flatten == null;
      if (!hasPreallocated && !this.queueBatch && !isServerBatch) {
        const targets = bridge != null || layer != null || patch != null || options?.flatten != null ? [] : box != null ? [this.state.boxes[box - 1]]
          : this.state.boxes.filter(item => needsAutoRender(item, this.statusOf(item))).slice(0, count);
        let changed = false;
        const context = this.host.context?.() ?? 39;
        for (const target of targets) {
          if (!target) continue;
          const idx = this.state.boxes.indexOf(target);
          if (idx >= 0 && model.hasRenderableClipEdits(this.state, idx)) {
            this.host.undoStep?.();
            model.commitClipEditsForRender(this.state, idx, context);
            changed = true;
          }
          if (target.seed_mode !== 'randomize' && target.seed != null) continue;
          const previous = target.seed;
          do { target.seed = model.newSeed(); } while (target.seed === previous);
          changed = true;
        }
        if (changed) this.commit();
      }
      const extra = options != null
        ? [layer, patch, options]
        : patch != null
          ? [layer, patch]
          : layer != null
            ? [layer]
            : [];
      const result = await this.host.queue(count, box, bridge, receipt, ...extra);
      return !result?.preflightBlocked;
    } catch (error) {
      if (error?.preflightBlocked) return false;
      this.setStatus({ ok: false, error: `Could not queue: ${formatUserError(error, 'Check the ComfyUI console and try again.')}` });
      return false;
    } finally {
      this.queuing = false;
      this.expandedTimeline?.syncQueuingState?.();
      this.renderHead();
      this.renderPanelInfo();
    }
  }

  promptDraftsReady() {return this.promptForm?.canLeave()??true;}

  insert(text) {
    const area = this._isUsablePromptArea(this.activePromptEl)
      ? this.activePromptEl
      : this.focusClipPrompt();
    if (!this._isUsablePromptArea(area)) return;
    const start = area.selectionStart ?? area.value.length;
    const end = area.selectionEnd ?? start;
    const before = area.value.slice(0, start);
    const after = area.value.slice(end);
    const lead = before && !/\s$/.test(before) ? ' ' : '';
    const tail = /^\s/.test(after) ? '' : ' ';
    area.focus();
    area.setSelectionRange?.(start, end);
    // Native text insertion keeps reference chips in the textarea's Undo/Redo history.
    if (!document.execCommand?.('insertText', false, `${lead}${text}${tail}`)) {
      if (typeof area.setRangeText === 'function') {
        area.setRangeText(`${lead}${text}${tail}`, start, end, 'end');
      } else {
        area.value = `${before}${lead}${text}${tail}${after}`;
      }
      area.dispatchEvent(new Event('input', { bubbles: true }));
    }
  }

  // Dragging

  capture(event, onMove, onEnd, track = this.trackEl, onCancel = null, options = {}) {
    return bindPointerDrag({
      target: track,
      listenerTarget: track,
      event,
      dragThresholdPx: options.dragThresholdPx ?? 0,
      onStart: options.onStart ?? null,
      onMove: (e, metrics) => onMove?.(e, metrics),
      onEnd: (e, meta) => onEnd?.(e, meta),
      onCancel: (e) => {
        if (typeof onCancel === 'function') onCancel(e);
        else onEnd?.(e, { dragged: false, canceled: true });
      },
    });
  }

  _compactGeometryController(span) {
    const state = this.state;
    const children = [...(this.trackEl?.children ?? [])];
    const boxEls = children.filter((n) => n.classList?.contains?.('h3ct-box'));
    const seamEls = children.filter((n) => n.classList?.contains?.('h3ct-seam-handle'));
    const origBoxes = boxEls.map((node) => ({ node, left: node.style.left, width: node.style.width }));
    const origSeams = seamEls.map((node) => ({ node, left: node.style.left }));
    const safeSpan = Math.max(1, Number(span) || 1);
    const independent = tracks.enabled(state);
    return {
      apply(lengths) {
        const ends = new Array(lengths.length);
        let cursor = 0;
        for (let i = 0; i < lengths.length; i += 1) {
          const box = state.boxes[i];
          const start = independent && box ? tracks.startFrame(state, box.id) : cursor;
          const visible = Math.max(0, Number(lengths[i]) || 0);
          const node = boxEls[i];
          if (node?.style) {
            node.style.left = percent(start / safeSpan);
            node.style.width = percent(visible / safeSpan);
          }
          ends[i] = start + visible;
          cursor = ends[i];
        }
        for (const seam of seamEls) {
          const leftIdx = Number(seam.dataset?.seamLeft);
          if (Number.isInteger(leftIdx) && ends[leftIdx] != null && seam.style) {
            seam.style.left = percent(ends[leftIdx] / safeSpan);
          }
        }
      },
      restore() {
        for (const entry of origBoxes) {
          entry.node.style.left = entry.left;
          entry.node.style.width = entry.width;
        }
        for (const entry of origSeams) {
          entry.node.style.left = entry.left;
        }
      },
    };
  }

  resizeStart(event, index) {
    if(this.promptDraftsReady?.()===false)return;
    if (event.button !== 0 || this.readOnly.length) return;
    event.preventDefault();
    event.stopPropagation();
    this.selected = index;
    this.renderPanel();
    this.inspectClip();
    const box = this.state.boxes[index];
    const fresh = model.isFresh(this.state, index);
    const context = this.host.context();
    const startX = event.clientX;
    const startFrames = box.frames;
    const snapIn = box.trim_in;
    const snapOut = box.trim_out;
    const startVisible = model.visibleFrames(this.state, index);
    const span = this.defaultSpan();
    this.span = span;
    const perPixel = span / (this.trackEl.getBoundingClientRect().width || 1);
    this.renderTrack();
    const geom = this._compactGeometryController(span);
    const baseLengths = this.state.boxes.map((_, i) => model.visibleFrames(this.state, i));
    const maxF = model.maxFrames(this.state);
    const start = tracks.startFrame(this.state, box.id);
    const initEnd = start + startVisible;
    let playheadCleared = !Number.isFinite(this.playheadFrame) || Math.round(this.playheadFrame) !== Math.round(initEnd);
    let pendingFrames = startFrames;
    let pendingTrimCleared = false;
    let mutatedStyle = false;
    this.capture(event, (move) => {
      const wanted = startVisible + (move.clientX - startX) * perPixel;
      const tol = 12 * perPixel;
      if (!playheadCleared && Math.abs(start + wanted - initEnd) > tol) playheadCleared = true;
      // Snap to playhead, beats, and markers: the edge lands on the nearest snap target within 12 pixels (Alt drags freely).
      const snapped = resolveSnap(this.state, {
        id: box.id,
        start,
        end: Math.max(start + 1, start + wanted),
        tolerance: tol,
        bypass: isSnapBypass(move),
        playhead: this.playheadFrame,
        audioLanes: this.audioLanes,
        edge: 'end',
        includeClipEdges: false,
        includePlayhead: playheadCleared,
        grid: { exact: Boolean(box.exact), fresh, context, maxFrames: maxF },
      });
      const frames = snapped.end - snapped.start;
      if (frames === pendingFrames && (pendingTrimCleared || (box.trim_in == null && box.trim_out == null))) return;
      pendingFrames = frames;
      pendingTrimCleared = true;
      const nextLengths = [...baseLengths];
      nextLengths[index] = frames;
      geom.apply(nextLengths);
      mutatedStyle = true;
    }, () => {
      this.span = null;
      const changed = pendingFrames !== startFrames || (pendingTrimCleared && (snapIn != null || snapOut != null));
      if (changed) {
        this.host.undoStep?.();
        box.frames = pendingFrames;
        delete box.trim_in;
        delete box.trim_out;
        if (tracks.enabled(this.state) && model.visibleFrames(this.state, index) > startVisible) {
          tracks.resolveOverlaps(this.state, { trackId: box.track, duration: (_, i) => model.visibleFrames(this.state, i) });
        }
        this.commit();
        this.host.undoStep?.();
      } else {
        if (mutatedStyle) geom.restore();
        this.renderTrack();
      }
    }, this.trackEl, () => {
      this.span = null;
      if (mutatedStyle) geom.restore();
    });
  }

  // Non-destructive left/right trim drag on rendered clips in legacy mode (never mutates box.frames).
  trimStart(event, index, edge = 'right') {
    if (this.promptDraftsReady?.() === false) return;
    if (event.button !== 0 || this.readOnly.length) return;
    // Shift+Drag on an abutting edge slides the shared cut seam in lockstep.
    if (event.shiftKey) {
      const neighbor = edge === 'right' ? index + 1 : index - 1;
      if (neighbor >= 0 && neighbor < this.state.boxes.length && this.isClipRendered(neighbor)) {
        return this.slideStart(event, edge === 'right' ? index : neighbor, edge === 'right' ? neighbor : index);
      }
    }
    event.preventDefault();
    event.stopPropagation();
    this.selected = index;
    this.selectionAnchor = index;
    const box = this.state.boxes[index];
    this.selectedIds = box ? new Set([box.id]) : new Set();
    this.renderPanel();
    this.inspectClip();
    const rendered = model.renderedFrames(this.state, index);
    const initIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
    const initOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
    const initStart = tracks.startFrame(this.state, box.id);
    const startX = event.clientX;
    const span = this.defaultSpan();
    this.span = span;
    const perPixel = span / (this.trackEl.getBoundingClientRect().width || 1);
    const geom = this._compactGeometryController(span);
    const baseLengths = this.state.boxes.map((_, i) => model.visibleFrames(this.state, i));
    const initVis = model.visibleFrames(this.state, index);
    const initEdge = edge === 'left' ? initStart : initStart + initVis;
    let playheadCleared = !Number.isFinite(this.playheadFrame) || Math.round(this.playheadFrame) !== Math.round(initEdge);
    let pendingTrim = null;
    let mutatedStyle = false;
    this.capture(event, (move) => {
      let delta = Math.round((move.clientX - startX) * perPixel);
      const tol = 10 * perPixel;
      if (!playheadCleared && Math.abs(delta) > tol) playheadCleared = true;
      if (!isSnapBypass(move)) {
        const edgeGlobal = initEdge + delta;
        const snap = resolveSnapFrame(this.state, edgeGlobal, {
          id: box.id,
          tolerance: tol,
          bypass: false,
          playhead: this.playheadFrame,
          audioLanes: this.audioLanes,
          includeClipEdges: false,
          includePlayhead: playheadCleared,
        });
        if (snap.guide !== null) delta += Math.round(snap.frame - edgeGlobal);
      }
      const trial = structuredClone(this.state);
      const res = model.trimClipByTimelineDelta(trial, index, edge, delta);
      pendingTrim = res.trimArgs;
      const nextLengths = [...baseLengths];
      nextLengths[index] = res.visible;
      geom.apply(nextLengths);
      mutatedStyle = true;
    }, () => {
      this.span = null;
      const changed = pendingTrim && (
        (pendingTrim.trim_in !== undefined && pendingTrim.trim_in !== initIn)
        || (pendingTrim.trim_out !== undefined && pendingTrim.trim_out !== initOut)
      );
      if (changed) {
        this.host.undoStep?.();
        model.trimClip(this.state, index, pendingTrim);
        this.commit();
        this.host.undoStep?.();
      } else {
        if (mutatedStyle) geom.restore();
        this.renderTrack();
      }
    }, this.trackEl, () => {
      this.span = null;
      if (mutatedStyle) geom.restore();
    });
  }

  // Shift+Drag on a trimmed rendered clip body slips [trim_in, trim_out) without changing duration.
  slipStart(event, index) {
    if (this.promptDraftsReady?.() === false) return;
    if (event.button !== 0 || this.readOnly.length) return;
    const box = this.state.boxes[index];
    if (!box) return;
    const rendered = model.renderedFrames(this.state, index);
    const initIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
    const initOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
    if (initIn === 0 && initOut === rendered) return;
    event.preventDefault();
    event.stopPropagation();
    const startX = event.clientX;
    const span = this.defaultSpan();
    this.span = span;
    const perPixel = span / (this.trackEl.getBoundingClientRect().width || 1);
    const boxEls = [...(this.trackEl?.children ?? [])].filter((n) => n.classList?.contains?.('h3ct-box'));
    const boxEl = boxEls[index] ?? null;
    let pendingDelta = 0;
    this.capture(event, (move) => {
      const timelineDelta = Math.round((move.clientX - startX) * perPixel);
      const trial = structuredClone(this.state);
      const res = model.slipClipByTimelineDelta(trial, index, timelineDelta);
      pendingDelta = res.delta;
      boxEl?.classList?.add('is-slipping');
    }, () => {
      this.span = null;
      boxEl?.classList?.remove('is-slipping');
      if (pendingDelta !== 0) {
        this.host.undoStep?.();
        model.slipClip(this.state, index, pendingDelta);
        this.commit();
        this.host.undoStep?.();
      } else {
        this.renderTrack();
      }
    }, this.trackEl, () => {
      this.span = null;
      boxEl?.classList?.remove('is-slipping');
    });
  }

  // Shift+Drag on a shared seam slides left.trim_out & right.trim_in in lockstep without flipping cut.
  slideStart(event, leftIndex, rightIndex) {
    if (this.promptDraftsReady?.() === false) return;
    if (event.button !== 0 || this.readOnly.length) return;
    const left = this.state.boxes[leftIndex];
    const right = this.state.boxes[rightIndex];
    if (!left || !right) return;
    event.preventDefault();
    event.stopPropagation();
    const startX = event.clientX;
    const span = this.defaultSpan();
    this.span = span;
    const perPixel = span / (this.trackEl.getBoundingClientRect().width || 1);
    const geom = this._compactGeometryController(span);
    const baseLengths = this.state.boxes.map((_, i) => model.visibleFrames(this.state, i));
    const initSeamFrame = tracks.endFrame(this.state, left.id, (_, i) => model.visibleFrames(this.state, i));
    let playheadCleared = !Number.isFinite(this.playheadFrame) || Math.round(this.playheadFrame) !== Math.round(initSeamFrame);
    let pendingDelta = 0;
    let mutatedStyle = false;
    this.capture(event, (move) => {
      let delta = Math.round((move.clientX - startX) * perPixel);
      const tol = 10 * perPixel;
      if (!playheadCleared && Math.abs(delta) > tol) playheadCleared = true;
      if (!isSnapBypass(move)) {
        const snap = resolveSnapFrame(this.state, initSeamFrame + delta, {
          excludeIds: [left.id, right.id],
          tolerance: tol,
          bypass: false,
          playhead: this.playheadFrame,
          audioLanes: this.audioLanes,
          includeClipEdges: false,
          includePlayhead: playheadCleared,
        });
        if (snap.guide !== null) delta = Math.round(snap.frame - initSeamFrame);
      }
      const trial = structuredClone(this.state);
      try {
        const res = model.slideSeam(trial, leftIndex, rightIndex, delta);
        pendingDelta = res.delta;
        const nextLengths = [...baseLengths];
        nextLengths[leftIndex] = model.visibleFrames(trial, leftIndex);
        nextLengths[rightIndex] = model.visibleFrames(trial, rightIndex);
        geom.apply(nextLengths);
        mutatedStyle = true;
      } catch {
        // restore on invalid boundary
      }
    }, () => {
      this.span = null;
      if (pendingDelta !== 0) {
        this.host.undoStep?.();
        model.slideSeam(this.state, leftIndex, rightIndex, pendingDelta);
        this.commit();
        this.host.undoStep?.();
      } else {
        if (mutatedStyle) geom.restore();
        this.renderTrack();
      }
    }, this.trackEl, () => {
      this.span = null;
      if (mutatedStyle) geom.restore();
    });
  }

  markerDragStart(event, markerEl) {
    if (event.button !== 0 || event.altKey) return;
    event.preventDefault();
    event.stopPropagation();
    const markerId = markerEl.dataset.markerId;
    const marker = (this.state.markers ?? []).find((m) => m.id === markerId);
    if (!marker) return;
    const startX = event.clientX;
    const span = this.span ?? this.defaultSpan();
    const ruler = this.rulerEl;
    let dragged = false;
    let pendingFrame = marker.frame;
    const id = event.pointerId;
    try { markerEl.setPointerCapture(id); } catch { /* synthetic */ }
    const move = (e) => {
      if (e.pointerId !== id || this.readOnly.length) return;
      if (!dragged && Math.abs(e.clientX - startX) < 3) return;
      dragged = true;
      const bodyRect = this.rulerBody?.getBoundingClientRect?.();
      const rect = bodyRect && bodyRect.width > 0 ? bodyRect : ruler.getBoundingClientRect();
      pendingFrame = Math.max(0, Math.round((e.clientX - rect.left) / (rect.width || 1) * span));
      markerEl.style.left = percent(pendingFrame / span);
      markerEl.dataset.frame = String(pendingFrame);
    };
    const cleanup = () => {
      markerEl.removeEventListener('pointermove', move);
      markerEl.removeEventListener('pointerup', end);
      markerEl.removeEventListener('pointercancel', cancel);
    };
    const cancel = (e) => {
      if (e.pointerId !== id) return;
      cleanup();
      markerEl.style.left = percent(marker.frame / span);
      markerEl.dataset.frame = String(marker.frame);
    };
    const end = (e) => {
      if (e.pointerId !== id) return;
      cleanup();
      if (dragged) {
        markerEl._suppressClick = true;
        this.host.undoStep?.();
        model.updateMarker(this.state, markerId, { frame: pendingFrame });
        this.commit();
        this.host.undoStep?.();
      }
    };
    markerEl.addEventListener('pointermove', move);
    markerEl.addEventListener('pointerup', end);
    markerEl.addEventListener('pointercancel', cancel);
  }

  marqueeStart(event, container = this.trackEl, { trackId = null } = {}) {
    if (event.button !== 0 || this.promptDraftsReady?.() === false) return;
    event.preventDefault();
    event.stopPropagation();
    const rect = container.getBoundingClientRect();
    const span = this.span ?? this.defaultSpan();
    const perPixel = span / (rect.width || 1);
    const startX = event.clientX;
    const boxEl = el('div', 'h3ct-marquee');
    boxEl.hidden = true;
    container.append(boxEl);
    let active = false;
    let lastIds = [];
    this.capture(event, (move) => {
      if (!active && Math.abs(move.clientX - startX) < 4) return;
      active = true;
      const x1 = Math.max(0, Math.min(rect.width, Math.min(startX, move.clientX) - rect.left));
      const x2 = Math.max(0, Math.min(rect.width, Math.max(startX, move.clientX) - rect.left));
      boxEl.hidden = false;
      boxEl.style.left = `${x1}px`;
      boxEl.style.width = `${Math.max(1, x2 - x1)}px`;
      const f1 = x1 * perPixel;
      const f2 = x2 * perPixel;
      const spans = tracks.placements(this.state);
      lastIds = spans
        .filter((p) => (!trackId || p.track === trackId) && p.start < f2 && f1 < p.end)
        .map((p) => p.id);
    }, () => {
      boxEl.remove();
      if (active && lastIds.length) {
        this.setSelectedIds(lastIds);
      }
    }, container, () => {
      boxEl.remove();
    });
  }

  // Moves the playhead to the pointer: the Studio seeks its video there (`h3c-seek`, a Timeline frame).
  scrubStart(event) {
    if (event.button !== 0) return;
    if (event.target?.closest?.('.h3ct-ruler-head')) return;
    event.preventDefault();
    event.stopPropagation();
    this._endScrub?.({ commit: false });
    const ruler = this.rulerEl;
    const source = event.currentTarget && event.currentTarget !== ruler ? event.currentTarget : null;
    this.playheadHandleEl?.classList?.add('scrubbing');
    const bodyRect = this.rulerBody?.getBoundingClientRect?.();
    const cachedRect = bodyRect && bodyRect.width > 0 ? bodyRect : ruler.getBoundingClientRect();
    let rafHandle = null;
    let pendingFrame = null;
    let lastFrame = null;
    let ended = false;
    const frameFromEvent = (e) => {
      const span = this.span ?? this.defaultSpan();
      return Math.max(0, Math.min(span, Math.round((e.clientX - cachedRect.left) / (cachedRect.width || 1) * span)));
    };
    const dispatchSeek = (frame, scrubbing) => {
      ruler.dispatchEvent(new CustomEvent('h3c-seek', { bubbles: true, detail: { frame, scrubbing } }));
    };
    const initialFrame = frameFromEvent(event);
    lastFrame = initialFrame;
    this.setPlayhead(initialFrame);
    dispatchSeek(initialFrame, true);
    const id = event.pointerId;
    try { (source ?? ruler).setPointerCapture(id); } catch { /* synthetic events have no active pointer */ }
    const move = (e) => {
      if (ended || e.pointerId !== id) return;
      const frame = frameFromEvent(e);
      lastFrame = frame;
      pendingFrame = frame;
      this.setPlayhead(frame);
      if (!rafHandle) {
        rafHandle = scheduleScrubRaf(() => {
          rafHandle = null;
          if (ended || pendingFrame == null) return;
          const frameToEmit = pendingFrame;
          pendingFrame = null;
          dispatchSeek(frameToEmit, true);
        });
      }
    };
    const finish = (e, { commit = true } = {}) => {
      if (ended) return;
      ended = true;
      if (rafHandle) {
        cancelScrubRaf(rafHandle);
        rafHandle = null;
      }
      pendingFrame = null;
      this._endScrub = null;
      this.playheadHandleEl?.classList?.remove('scrubbing');
      for (const target of source ? [ruler, source] : [ruler]) {
        target.removeEventListener('pointermove', move);
        target.removeEventListener('pointerup', end);
        target.removeEventListener('pointercancel', end);
      }
      if (commit) {
        const finalFrame = Number.isFinite(e?.clientX) ? frameFromEvent(e) : lastFrame;
        if (finalFrame != null) {
          this.setPlayhead(finalFrame);
          dispatchSeek(finalFrame, false);
        }
      }
    };
    const end = (e) => {
      if (e.pointerId !== id) return;
      finish(e, { commit: true });
    };
    this._endScrub = (opts) => finish(null, opts ?? { commit: false });
    for (const target of source ? [ruler, source] : [ruler]) {
      target.addEventListener('pointermove', move);
      target.addEventListener('pointerup', end);
      target.addEventListener('pointercancel', end);
    }
  }

  // Seeks playhead programmatically (keyboard or single-pointer stepper) and notifies Studio via `h3c-seek`.
  seekPlayheadTo(frame) {
    const span = Math.max(0, Math.round(this.span ?? this.defaultSpan()));
    const clamped = Math.max(0, Math.min(span, Math.round(Number(frame) || 0)));
    this.setPlayhead(clamped);
    const evt = typeof CustomEvent === 'function'
      ? new CustomEvent('h3c-seek', { bubbles: true, detail: { frame: clamped } })
      : { type: 'h3c-seek', bubbles: true, detail: { frame: clamped } };
    this.rulerEl?.dispatchEvent?.(evt);
  }

  // Keyboard / single-pointer trim commit for Classic Timeline rendered clip handles.
  nudgeClipTrim(boxId, edge, nextVal) {
    if (this.readOnly.length || this.promptDraftsReady?.() === false) return;
    const idx = this.state.boxes.findIndex((b) => b.id === boxId);
    if (idx < 0 || !this.isClipRendered(idx)) return;
    const mapped = model.visualEdgeValueToTrimArgs(this.state, idx, edge, nextVal);
    if (!mapped.changed) return;
    const box = this.state.boxes[idx];
    const rendered = model.renderedFrames(this.state, idx);
    const prevIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
    const prevOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
    this.host.undoStep?.();
    const res = model.trimClip(this.state, idx, mapped.trimArgs);
    if (res.trim_in !== prevIn || res.trim_out !== prevOut) {
      this.commit();
      this.host.undoStep?.();
    }
  }

  // Keyboard / single-pointer seam slide commit for Classic Timeline seam and abutting trim handles.
  nudgeSeamSlide(leftBoxId, rightBoxId, delta) {
    if (this.readOnly.length || this.promptDraftsReady?.() === false || !delta) return;
    const leftIdx = this.state.boxes.findIndex((b) => b.id === leftBoxId);
    const rightIdx = this.state.boxes.findIndex((b) => b.id === rightBoxId);
    if (leftIdx < 0 || rightIdx < 0 || !this.isClipRendered(leftIdx) || !this.isClipRendered(rightIdx)) return;
    this.host.undoStep?.();
    try {
      const res = model.slideSeam(this.state, leftIdx, rightIdx, delta);
      if (res.delta !== 0) {
        this.commit();
        this.host.undoStep?.();
      }
    } catch { /* ignore invalid boundary */ }
  }

  // Keyboard / single-pointer resize commit for Classic Timeline unrendered clip handles.
  nudgeClipResize(boxId, targetFrames) {
    if (this.readOnly.length || this.promptDraftsReady?.() === false) return;
    const idx = this.state.boxes.findIndex((b) => b.id === boxId);
    if (idx < 0 || this.isClipRendered(idx)) return;
    const box = this.state.boxes[idx];
    const fresh = model.isFresh(this.state, idx);
    const context = this.host.context();
    const fit = box.exact ? model.fitExact : model.snapFrames;
    const startVisible = model.visibleFrames(this.state, idx);
    const frames = fit(targetFrames, fresh, context, model.maxFrames(this.state));
    if (frames === box.frames && box.trim_in == null && box.trim_out == null) return;
    this.host.undoStep?.();
    box.frames = frames;
    delete box.trim_in;
    delete box.trim_out;
    if (tracks.enabled(this.state) && model.visibleFrames(this.state, idx) > startVisible) {
      tracks.resolveOverlaps(this.state, { trackId: box.track, duration: (_, i) => model.visibleFrames(this.state, i) });
    }
    this.commit();
    this.host.undoStep?.();
  }

  // Shows the playhead at Timeline `frame` (24 fps), or hides it for null.
  setPlayhead(frame) {
    const wasHidden = this.playheadFrame == null;
    this.playheadFrame = Number.isFinite(frame) ? frame : null;
    this.placePlayhead(undefined, {syncBounds: wasHidden && this.playheadFrame != null});
    this.onPlayheadChange?.(this.playheadFrame);
  }

  placePlayhead(span = this.span ?? this.defaultSpan(), {syncBounds = true} = {}) {
    const frame = this.playheadFrame;
    const independent = this.laneEl?.classList?.contains?.('h3ct-independent')
      ?? Boolean(this.state && tracks.enabled(this.state));
    const hasAudioHead = this.laneEl?.classList?.contains?.('h3ct-has-audio-head')
      ?? Boolean(this.state?.audio_clips?.length);
    const offsetVar = (independent || hasAudioHead) ? 'var(--h3ct-track-head, 68px)' : '0px';
    if (this._playheadOffsetVar !== offsetVar) {
      this._playheadOffsetVar = offsetVar;
      if (typeof this.laneEl?.style?.setProperty === 'function') {
        this.laneEl.style.setProperty('--h3ct-playhead-offset', offsetVar);
      } else if (this.laneEl?.style) {
        this.laneEl.style['--h3ct-playhead-offset'] = offsetVar;
      }
    }
    const left = playheadLeftCss(frame, span);
    const hidden = left == null;
    if (this.playheadOverlay) {
      if (this.playheadOverlay.hidden !== hidden) this.playheadOverlay.hidden = hidden;
      if (hidden) this.cancelPlayheadBoundsSync();
      else if (syncBounds) {
        this.cancelPlayheadBoundsSync();
        this.syncPlayheadOverlayBounds();
      }
    }
    for (const line of this.playheads) {
      if (line.hidden !== hidden) line.hidden = hidden;
      if (!hidden && line.style.left !== left) line.style.left = left;
    }
    if (this.playheadHandleEl) {
      const maxFrame = Math.max(0, Math.round(span ?? 0));
      const curFrame = Math.max(0, Math.round(frame ?? 0));
      syncAccessibleSlider(this.playheadHandleEl, {
        label: 'Timeline playhead',
        min: 0,
        max: maxFrame,
        value: curFrame,
        valueText: formatTimecode(curFrame, maxFrame, model.FPS),
        handleKey: 'timeline-playhead',
      });
    }
    if (this.expandedTimeline?.active) this.expandedTimeline.placePlayhead(frame);
    this.audioLanes?.syncPlayheadState?.();
  }

  syncPlayheadOverlayBounds() {
    const lane = this.laneEl, overlay = this.playheadOverlay;
    if (!lane || !overlay) return;
    const verticalRange = (node) => {
      if (!node || node.hidden || !(node.offsetHeight > 0)) return null;
      let y = 0, cur = node;
      while (cur && cur !== lane) {
        y += cur.offsetTop || 0;
        cur = cur.offsetParent;
      }
      return cur === lane ? {top: y, bottom: y + node.offsetHeight} : null;
    };
    const rulerBox = verticalRange(this.rulerEl);
    if (!rulerBox) {
      if (overlay.style.top) overlay.style.top = '';
      if (overlay.style.height) overlay.style.height = '';
      return;
    }
    const boxes = [
      rulerBox,
      verticalRange(this.trackEl),
      verticalRange(this.trackEditor?.root),
      verticalRange(this.stackEl),
      verticalRange(this.audioLanes?.lanes),
    ].filter(Boolean);
    const top = rulerBox.top;
    const bottom = Math.max(...boxes.map((box) => box.bottom));
    const nextTop = `${top}px`;
    const nextHeight = `${Math.max(0, bottom - top)}px`;
    if (overlay.style.top !== nextTop) overlay.style.top = nextTop;
    if (overlay.style.height !== nextHeight) overlay.style.height = nextHeight;
  }

  schedulePlayheadBoundsSync() {
    if (this._destroyed || !this.playheadOverlay || this.playheadOverlay.hidden) return;
    if (this._playheadBoundsRaf != null) return;
    if (typeof requestAnimationFrame !== 'function') return;
    this._playheadBoundsRaf = requestAnimationFrame(() => {
      this._playheadBoundsRaf = null;
      if (this._destroyed || !this.playheadOverlay || this.playheadOverlay.hidden) return;
      this.syncPlayheadOverlayBounds();
    });
  }

  cancelPlayheadBoundsSync() {
    if (this._playheadBoundsRaf == null) return;
    if (typeof cancelAnimationFrame === 'function') cancelAnimationFrame(this._playheadBoundsRaf);
    this._playheadBoundsRaf = null;
  }

  // The Timeline frame nearest `frame` on a detected beat of an audio clip, within `reach` frames, or null.
  nearestBeat(frame, reach) {
    const audioLanes = this.audioLanes;
    const beats = typeof audioLanes?.snapBeatFrames === 'function'
      ? audioLanes.snapBeatFrames()
      : (audioLanes?.snapping && typeof audioLanes.beatFrames === 'function' ? audioLanes.beatFrames() : null);
    let best = null;
    for (const at of beats ?? []) {
      if (Math.abs(at - frame) <= reach && (best == null || Math.abs(at - frame) < Math.abs(best - frame))) best = at;
    }
    return best;
  }

  drawStart(event) {
    if (event.button !== 0 || (event.pointerType === 'touch' && getComputedStyle(this.trackEl).touchAction.includes('pan-x'))) return;
    if (event.target?.closest?.('.h3ct-video-drop-slot')) return;
    const rect = this.trackEl.getBoundingClientRect();
    const span = this.defaultSpan();
    const perPixel = span / (rect.width || 1);
    const end = model.totalFrames(this.state);
    if ((event.clientX - rect.left) * perPixel < end || event.shiftKey) {
      if (this.state.boxes.length) this.marqueeStart(event, this.trackEl);
      return;
    }
    event.preventDefault();
    const fresh = this.state.boxes.length === 0;
    const context = this.host.context();
    const startX = event.clientX;
    this.span = span;
    this.capture(event, (move) => {
      if (this.draft == null && Math.abs(move.clientX - startX) < 4) return;
      this.draft = model.snapFrames((move.clientX - rect.left) * perPixel - end, fresh, context);
      this.renderTrack();
    }, () => {
      const frames = this.draft;
      this.draft = null;
      this.span = null;
      if (frames == null) {
        this.renderTrack();
        return;
      }
      this.selected = model.addBox(this.state, context, frames);
      this.commit();
      this.inspectClip();
    }, this.trackEl, () => {
      this.draft = null;
      this.span = null;
      this.renderTrack();
    });
  }

  // Rendering

  render() {
    this._runExpandedBatch(() => {
      if (this.expandedTimeline?.active) this._refmodsDirty = true;
      else this.renderRefmods();
      this.renderTrack();
      this.renderPanel();
      this.renderHead();
    });
  }

  thumbnail(container, url, label) {
    if (!url) return;
    const link = el('a'); link.href = url; link.target = '_blank'; link.rel = 'noopener';
    const image = el('img'); image.alt = label;
    image.addEventListener('load', () => { link.append(image); container.prepend(link); }, {once: true});
    image.src = url;
  }

  renderRefmods() {
    this.pictures?.render();
    const root = this.refmodsEl;
    if (!root) return;
    const opened = root.open;
    const refs = this.state.refmods ?? [];
    const choices = this.host.refmodChoices?.() ?? [];
    root.replaceChildren(el('summary', null, CACHED_REF_COPY.sectionTitle(refs.length)));
    root.open = opened;
    const connected = this.host.connected();
    const canRevealSocket = typeof this.host.revealOptionalSocket === 'function';
    fillReferenceSwitches(this.referencesEl, this.referenceOptions(), this.state.disabled_refs ?? [],
      (names, enabled) => this.setReferencesEnabled(names, enabled), {
        replace:ref=>this.replacements.open(ref.name),restore:ref=>this.replacements.restore(ref.name),preview:ref=>this.replacements.preview(ref),
        clearDescriptions:this.host.describeImage?()=>this.replacements.clearAll():undefined,
        revealSocket:canRevealSocket?(group)=>this.host.revealOptionalSocket(group):undefined,
        unwiredGroups:unwiredReferenceGroups(connected),
      });
    const occupied = new Set([...connected.images, ...connected.audios].filter(ref => !ref.refmod).map(ref => ref.name));
    const images = Math.max(99, highestSlot(this.state) + 1);
    const availableSlots = kind => Array.from({length: kind === 'audio' ? 3 : images}, (_, i) => `${kind === 'audio' ? 'audio' : 'image'}${i + 1}`);
    const freeSlot = kind => availableSlots(kind).find(slot => !occupied.has(slot) && !refs.some(ref => ref.slot === slot));
    const changed = () => { this.commit(); this.renderRefmods(); };
    const actions = el('div', 'h3ct-row');
    const add = button(CACHED_REF_COPY.addButtonLabel, CACHED_REF_COPY.addButtonTooltip, () => {
      const choice = choices.find(item => freeSlot(item.kind));
      if (!choice) return;
      this.state.refmods ??= [];
      this.state.refmods.push({slot: freeSlot(choice.kind), name: choice.name, member: choice.member,
        kind: choice.kind, strength: 1});
      changed();
    });
    add.disabled = !choices.some(item => freeSlot(item.kind));
    decorateIcon(add, 'plus', CACHED_REF_COPY.addButtonActionLabel, {text: true}).title = CACHED_REF_COPY.addButtonTooltip;
    const refresh = decorateIcon(button('', '', async () => {
      try { await this.host.refreshRefmods?.(); }
      catch (error) { this.refmodMessage.textContent = formatUserError(error, 'Could not load saved references.'); }
    }), 'history', 'Refresh library', {text: true});
    refresh.title = CACHED_REF_COPY.refreshTooltip;
    actions.append(add, refresh);
    this.refmodMessage = el('p', 'h3ct-hint', CACHED_REF_COPY.sectionHint);
    root.append(actions, this.refmodMessage);
    for (const ref of refs) {
      const card = el('div', 'h3ct-refmod');
      const row = el('div', 'h3ct-refmod-controls');
      const slot = el('select', 'h3ct-select'); slot.setAttribute('aria-label', CACHED_REF_COPY.slotAriaLabel);
      for (const name of availableSlots(ref.kind)) {
        const item = option(name, `@${name}`);
        item.disabled = name !== ref.slot && (occupied.has(name) || refs.some(other => other.slot === name));
        slot.append(item);
      }
      slot.value = ref.slot;
      slot.addEventListener('change', () => { ref.slot = slot.value; changed(); });
      const select = el('select', 'h3ct-select'); select.setAttribute('aria-label', CACHED_REF_COPY.selectAriaLabel(ref.slot));
      const key = item => JSON.stringify([item.name, item.member ?? -1]);
      let choice = choices.find(item => key(item) === key(ref));
      for (const item of choices) select.append(option(key(item), `${item.name}${item.member >= 0 ? ` · ${item.title}` : ''} (${item.kind})`));
      if (!choice) select.append(option(key(ref), `${ref.name} (not in library)`));
      select.value = key(ref);
      select.addEventListener('change', () => {
        const item = choices.find(item => key(item) === select.value);
        const nextSlot = (item.kind === 'audio') === ref.slot.startsWith('audio') ? ref.slot : freeSlot(item.kind);
        if (!nextSlot) { select.value = key(ref); this.refmodMessage.textContent = 'No matching reference slot is free.'; return; }
        Object.assign(ref, {name: item.name, member: item.member, kind: item.kind, slot: nextSlot});
        delete ref.description;
        changed();
      });
      const strength = el('input', 'h3ct-number');
      strength.type = 'number'; strength.min = '0'; strength.max = '1'; strength.step = '0.05'; strength.value = ref.strength ?? 1;
      strength.setAttribute('aria-label', `Strength for @${ref.slot}`);
      markCommittedNumberInput(strength);
      strength.addEventListener('change', () => {
        if (!strength.checkValidity() || strength.value === '') return;
        ref.strength = Number(strength.value); changed();
        markCommittedNumberInput(strength);
      });
      row.append(slot, select, field('Strength', strength), button('Remove', CACHED_REF_COPY.removeTooltip(ref.slot), () => {
        this.state.refmods = refs.filter(item => item !== ref); changed();
      }));
      const description = el('textarea', 'h3ct-text'); description.rows = 2;
      description.setAttribute('aria-label', `Story description for @${ref.slot}`);
      description.placeholder = choice?.description || 'Optional description for Story';
      description.value = ref.description ?? '';
      description.addEventListener('change', () => { ref.description = description.value; this.commit(false); });
      card.append(row, description);
      const source = [...connected.images, ...connected.audios].find(item => item.name === ref.slot && item.refmod);
      this.thumbnail(card, source?.preview, CACHED_REF_COPY.thumbnailAlt(ref.slot));
      if (occupied.has(ref.slot)) card.append(el('p', 'h3ct-hint problem', `@${ref.slot} also has an input. Disconnect it or choose another slot.`));
      root.append(card);
    }
  }

  renderHead() {
    this.frameImages.preparation.render();
    this.stillBatch?.render?.();
    this.feedbackEl.hidden = !(this.host.hasTextGenerator?.() || this.host.story?.()) || !this.state.boxes.some(box => box.prompt.trim());
    this.feedbackButton.disabled = !!this.host.story?.()?.job || !!this.host.storyBusy?.() || !this.box();
    const count = this.state.boxes.length;
    const ok = this.status?.ok === true;
    const remaining = this.remaining();
    const outdated = this.outdatedCount();
    const rerenderable = (!remaining && !outdated && !this.host.isManaged?.()) ? this.rerenderableCount() : 0;
    const bridges = model.keptBridges(this.state);
    const activeBridges = bridges.filter((bridge) => bridge.bypass !== true);
    const what = activeBridges.length ? 'clip or bridge' : 'clip';
    const onScreen = model.seconds(model.totalFrames(this.state));
    let summary = `${count} ${count === 1 ? 'clip' : 'clips'} · ` + (videoLayers.hasLayers(this.state)
      ? `on screen ${onScreen} s · renders ${model.seconds(videoLayers.renderFrames(this.state))} s` : `${onScreen} s`);
    const legacyReplaced = activeBridges.filter(model.isReplacement).length;
    const inPlaceEdits = activeBridges.filter(model.isEditBridge).length;
    const inserted = activeBridges.length - legacyReplaced - inPlaceEdits;
    if (inserted) {
      summary += ` · ${inserted} ${inserted === 1 ? 'bridge' : 'bridges'}, +${model.seconds(model.insertedFrames(this.state))} s`;
    }
    if (inPlaceEdits) {
      summary += ` · ${inPlaceEdits} ${inPlaceEdits === 1 ? 'in-place join' : 'in-place joins'} (0s)`;
    }
    if (legacyReplaced) summary += ` · ${legacyReplaced} ${legacyReplaced === 1 ? 'replacement' : 'replacements'}`;
    if (model.isLoopEnabled(this.state)) summary += ' · ↻ Loop';
    if (ok && !this.stale) summary += ` · ${this.status.message}`;
    const seamCount = ok && !this.stale ? (this.status.seam_warnings?.length ?? 0) : 0;
    if (seamCount) summary += ` · ${seamCount} seam ${seamCount === 1 ? 'warning' : 'warnings'}`;
    if (ok && !this.stale && this.status.full_video_building) summary += ' · Building the full video in the background…';
    else if (ok && !this.stale && this.status.partial_video_building) summary += ' · Building the partial video…';
    else if (ok && !this.stale && this.status.preview_video_building) summary += ' · Building the video so far…';
    else if (ok && !this.stale && this.status.preview_error && !this.status.preview_video) summary += ` · ${this.status.preview_error}`;
    setText(this.summaryEl, summary);
    const renderLabelText = count && !remaining && !outdated
      ? (rerenderable > 0 ? 'Re-render all' : 'All rendered')
      : remaining > 0 && outdated > 0
        ? `Render ${remaining} remaining (+${outdated} outdated)`
        : !remaining && outdated > 0
          ? `Re-render ${outdated} outdated`
          : `Render ${remaining} remaining`;
    setIconLabel(this.renderButton, renderLabelText);
    const feeding = Boolean(this.host.feeding?.());
    const batchPaused = feeding && this.host.batchState?.()?.state === 'paused';
    const feedingHint = batchPaused
      ? 'Resume or cancel the paused server batch first'
      : 'A batch is already queued or running';
    const blocked = this.host.hasVideo?.() === false || this.queuing || this.batchBusy || feeding
      || !this.seedInput.validity.valid || this.readOnly.length > 0;
    this.renderButton.disabled = blocked || (!remaining && !outdated && !rerenderable);
    this.addButton.disabled = this.readOnly.length > 0;
    const importDisabled = this.readOnly.length > 0 || this.importingVideos || typeof this.host.importVideo !== 'function';
    this.laneEl?.querySelectorAll?.('.h3ct-video-drop-slot').forEach((slot) => { slot.disabled = importDisabled; });
    const outdatedWord = outdated === 1 ? 'item' : 'items';
    this.renderButton.title = feeding
      ? feedingHint
      : remaining > 0 && outdated > 0
      ? `Review ${outdated} outdated ${outdatedWord} and queue ${remaining} unrendered ${what}${remaining === 1 ? '' : 's'}`
      : !remaining && outdated > 0
        ? `Review and re-render ${outdated} outdated ${outdatedWord}`
        : remaining
          ? `Queue ${remaining} run${remaining === 1 ? '' : 's'}, one per ${what} that has no take yet`
          : rerenderable > 0
            ? `Review and re-render all rendered ${what}s in order (keeps current seeds by default for 2nd-pass caching)`
            : `Every ${what} is rendered`;
    this.renderNextButton.disabled = blocked || !remaining;
    this.renderNextButton.title = feeding
      ? feedingHint
      : remaining
      ? `Queue one run, for the next ${what} that is not rendered yet`
      : outdated > 0
        ? `Every ${what} has a take; use Re-render ${outdated} outdated to rebuild outdated items`
        : rerenderable > 0
          ? `Every ${what} is rendered; use Re-render all to run another pass`
          : `Every ${what} is rendered`;
    // A stale status keeps its video too, or every pause in typing would take the full video off the player and back.
    const shown = ok && !this.queuing ? exportedVideo(this.status) : null;
    const full = shown?.file ?? null;
    this.partialVideo = shown?.partial ?? null;
    this.previewVideo = shown?.preview ?? null;
    this.videoClock = shown?.clock ?? null;
    const fullUrl = full ? this.host.viewUrl(full) : null;
    const isDraftFull = !this.partialVideo && !this.previewVideo && this.status?.video_export?.quality === 'draft';
    const which = this.partialVideo ? 'partial video' : this.previewVideo ? 'video so far' : isDraftFull ? 'draft full video' : 'full video';
    this.fullLink.title = `Open the ${which} in a new tab`;
    this.fullDownloadLink.title = `Download the ${which}`;
    for (const link of [this.fullLink, this.fullDownloadLink]) {
      link.hidden = !full;
      if (full) link.href = fullUrl;
      else {
        link.removeAttribute('href');
        link.removeAttribute('download');
      }
    }
    if (full) this.fullDownloadLink.download = full.filename;
    this.renderSeamBanner();
    this.renderHint();
    this.checks.render();
    this.host.rendered?.();
  }

  renderHint() {
    const note = this.readOnly.length ? model.readOnlyNote(this.readOnly) : '';
    setText(this.readOnlyEl, note);
    if (this.readOnlyEl.hidden !== !note) this.readOnlyEl.hidden = !note;
    const conflicts = this.status?.ok && !this.stale ? this.status.timing_conflicts ?? [] : [];
    const rawUnavailable = this.status?.unavailable || '';
    const unavailable = rawUnavailable
      ? (/^Status unavailable:\s*/.test(rawUnavailable)
        ? `Status is unavailable right now (${rawUnavailable.replace(/^Status unavailable:\s*/, '')}); the clips shown are the last known ones and are still saved.`
        : rawUnavailable)
      : '';
    const error = this.importError || (this.status && !this.status.ok ? this.status.error
      : [unavailable, this.status?.export_error, ...conflicts].filter(Boolean).join(' '));
    // Set by the Studio, whose mobile layout lets touches pan the track: reading styles after an edit restyles the
    // whole ComfyUI page, and so does replacing text that hasn't changed.
    const text = this.importNote || error || this.followNote || (this.touchPan
      ? 'Swipe to pan · drag edges to trim · tap a clip to edit · use + Clip to add'
      : 'Drag a clip’s right edge to resize it · drag after the last clip to draw one · drop videos here to import');
    if (this.hintEl.textContent !== text) this.hintEl.textContent = text;
    const hasProblem = !this.importNote && !!error;
    this.hintEl.classList.toggle('problem', hasProblem);
    if (this.expandedTimeline?.active) {
      const shouldHide = !hasProblem;
      if (this.hintEl.hidden !== shouldHide) this.hintEl.hidden = shouldHide;
    }
  }

  referenceOptions(refs = null) {
    refs ??= this.host.connected();
    const connected = [...refs.images, ...refs.audios, ...(refs.videos ?? []), ...(refs.video_audios ?? [])];
    return [...connected, ...(this.state.refmods ?? []).filter(ref => !connected.some(source => source.name === ref.slot))
      .map(ref => ({name: ref.slot, title: ref.name, refmod: true}))];
  }

  setReferencesEnabled(names, enabled) {
    const disabled = new Set(this.state.disabled_refs ?? []);
    for (const name of names) { if (enabled) disabled.delete(name); else disabled.add(name); }
    this.state.disabled_refs = [...disabled];
    this.commit();
    this.renderRefmods();
  }

  openBridgeFor(index) {
    const box = this.state.boxes[index];
    if (!box) return;
    if (index !== this.selected && this.promptDraftsReady?.() === false) return;
    this.setTab('box', { flush: false });
    this.bridgeDetails.open = true;
    const hostEl = this.laneEl?.isConnected ? this.laneEl : (this.trackEl?.isConnected ? this.trackEl : this.root);
    hostEl.dispatchEvent(new CustomEvent('h3c-show-page', { bubbles: true, detail: { page: 'box' } }));
    this.select(index);
    this.inspect({ kind: 'clip', box: box.id });
    const scrollToBridge = () => this.bridgeDetails?.root?.scrollIntoView?.({ block: 'start', behavior: 'smooth' });
    if (typeof requestAnimationFrame === 'function') requestAnimationFrame(scrollToBridge);
    else scrollToBridge();
  }

  openCutTransitionFor(index) {
    const box = this.state.boxes[index];
    if (!box) return;
    if (index !== this.selected && this.promptDraftsReady?.() === false) return;
    this.setTab('box', { flush: false });
    if (this.cutTransitionDetails) this.cutTransitionDetails.open = true;
    const hostEl = this.laneEl?.isConnected ? this.laneEl : (this.trackEl?.isConnected ? this.trackEl : this.root);
    hostEl.dispatchEvent(new CustomEvent('h3c-show-page', { bubbles: true, detail: { page: 'box' } }));
    this.select(index);
    this.inspect({ kind: 'clip', box: box.id });
    const scrollToCutTransition = () => this.cutTransitionDetails?.root?.scrollIntoView?.({ block: 'start', behavior: 'smooth' });
    if (typeof requestAnimationFrame === 'function') requestAnimationFrame(scrollToCutTransition);
    else scrollToCutTransition();
  }

  buildBridgeOverlayNodes(span, { trackId = null, trackIndex = null } = {}) {
    if (!(span > 0)) return [];
    const ti = trackIndex ?? tracks.buildIndex(this.state);
    const out = [];
    for (const bridge of model.keptBridges(this.state)) {
      const index = ti.indexById.get(bridge.before) ?? -1;
      if (index < 0) continue;
      const box = this.state.boxes[index];
      if (trackId && box?.track !== trackId) continue;
      const cutFrame = ti.startById.get(bridge.before) ?? 0;
      const status = this.bridgeStatusOf(bridge.before);
      const mode = model.bridgeMode(bridge);
      const zeroTime = model.isZeroTimeBridge(bridge);
      const bypassed = bridge.bypass === true;
      const stale = Boolean(status?.edge_stale) || (status?.status !== 'done' && /edge changed/i.test(status?.note ?? ''));
      const line = bridgeLine(status, model.bridgeProblem(this.state, index), bridge);

      if (zeroTime) {
        const region = el('div', `h3ct-replace-region ${mode}`);
        const plays = !bypassed && (mode === 'edit' ? status?.status === 'done' : Boolean(status?.plays));
        region.classList.toggle('plays', plays);
        region.classList.toggle('bypassed', bypassed);
        region.classList.toggle('stale', stale && !bypassed);
        region.dataset.bridgeBox = bridge.before;
        region.dataset.bridgeMode = mode;
        region.dataset.bypass = bypassed ? '1' : '0';
        region.style.left = percent(Math.max(0, cutFrame - (Number(bridge.left) || 0)) / span);
        region.style.width = percent(((Number(bridge.left) || 0) + (Number(bridge.right) || 0)) / span);
        region.addEventListener('click', (event) => {
          event.preventDefault();
          event.stopPropagation();
          this.openBridgeFor(index);
        });
        out.push(region);
      }

      const mark = el('button', `h3ct-bridge-mark ${mode}`);
      mark.type = 'button';
      if (status?.status) mark.classList.add(status.status);
      mark.classList.toggle('problem', line.problem);
      mark.classList.toggle('bypassed', bypassed);
      mark.classList.toggle('stale', stale && !bypassed);
      mark.dataset.bridgeBox = bridge.before;
      mark.dataset.bridgeMode = mode;
      mark.dataset.bypass = bypassed ? '1' : '0';
      mark.setAttribute('aria-label', `Bridge before clip ${index + 1}`);
      const what = mode === 'edit'
        ? `replaces ${bridge.left}f + ${bridge.right}f in place across the cut (0s duration change)`
        : mode === 'flf2va'
          ? BRIDGE_COPY.flfInsertedSummary(bridge.frames)
          : mode === 'replace'
            ? `replaces ${bridge.left + bridge.right} frames across the cut, keeping the Timeline's time`
            : `${bridge.frames} frames, outside the Timeline's time`;
      mark.title = `Bridge before clip ${index + 1} (${describeBridgeMode(mode)}${bypassed ? ' · bypassed' : ''}): ${what}\n${line.text}`;
      mark.style.left = percent(cutFrame / span);
      mark.addEventListener('pointerdown', (event) => event.stopPropagation());
      mark.addEventListener('click', (event) => {
        event.preventDefault();
        event.stopPropagation();
        this.openBridgeFor(index);
      });
      out.push(mark);
    }
    for (const tr of model.keptCutTransitions(this.state)) {
      const index = ti.indexById.get(tr.before) ?? -1;
      if (index < 0) continue;
      if (trackId && this.state.boxes[index]?.track !== trackId) continue;
      const label = model.cutTransitionBadgeLabel(tr);
      if (!label) continue;
      const cutFrame = ti.startById.get(tr.before) ?? 0;
      const bypassed = tr.bypass === true;
      const prob = model.cutTransitionProblem(this.state, index);
      const badge = el('button', 'h3ct-cut-badge', label);
      badge.type = 'button';
      badge.classList.toggle('bypassed', bypassed);
      badge.classList.toggle('problem', Boolean(prob));
      badge.dataset.cutTransitionBox = tr.before;
      badge.dataset.bypass = bypassed ? '1' : '0';
      badge.setAttribute('aria-label', `Cut transition before clip ${index + 1}: ${label}`);
      badge.title = prob
        ? `Cut transition before clip ${index + 1}: ${label}\n${prob}`
        : `Cut transition before clip ${index + 1}: ${label} (CPU, 0s)`;
      badge.style.left = percent(cutFrame / span);
      badge.addEventListener('pointerdown', (event) => event.stopPropagation());
      badge.addEventListener('click', (event) => {
        event.preventDefault();
        event.stopPropagation();
        this.openCutTransitionFor(index);
      });
      out.push(badge);
    }
    return out;
  }

  buildRangeOverlayNodes(span, { trackId = null } = {}) {
    const range = this.activeRange();
    if (!range || !(span > 0)) return [];
    const cls = this.classifyActiveRange(range);
    if (!cls) return [];
    if (trackId && cls.kind === 'clip' && this.state.boxes[cls.boxIndex]?.track !== trackId) return [];
    if (trackId && cls.kind === 'seam' && this.state.boxes[cls.beforeIndex]?.track !== trackId) return [];
    const out = [];
    const bracket = el('div', `h3ct-range-bracket${cls.kind === 'seam' ? ' seam' : ''}`);
    bracket.dataset.rangeIn = String(range.inFrame);
    bracket.dataset.rangeOut = String(range.outFrame);
    bracket.setAttribute('aria-label', `Range ${range.inFrame}-${range.outFrame}`);
    bracket.style.left = percent(range.inFrame / span);
    bracket.style.width = percent((range.outFrame - range.inFrame) / span);
    if (cls.kind === 'seam') {
      bracket.title = RANGE_EDIT_COPY.crossCutBracketTooltip(cls.beforeIndex + 1, cls.afterIndex + 1);
    } else if (cls.kind === 'clip') {
      bracket.title = `Clip ${cls.boxIndex + 1} chunk [f${cls.localIn}–f${cls.localOut}]`;
    }
    out.push(bracket);

    if (cls.kind === 'clip') {
      const win = this.snappedWindowForRange(cls);
      const box = this.state.boxes[cls.boxIndex];
      if (win && box) {
        const clipStart = tracks.startFrame(this.state, box.id);
        const tIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
        const rendered = model.renderedFrames(this.state, cls.boxIndex);
        const tOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
        const snapGlobalStart = clipStart + Math.max(0, Math.min(tOut - tIn, win.snapped_start - tIn));
        const snapGlobalEnd = clipStart + Math.max(0, Math.min(tOut - tIn, win.snapped_end - tIn));
        const label = `Snapped H3 17f window: f${win.snapped_start}–f${win.snapped_end} (${win.snapped_end - win.snapped_start}f)`;
        for (const [edge, globalPos, localPos] of [
          ['start', snapGlobalStart, win.snapped_start],
          ['end', snapGlobalEnd, win.snapped_end],
        ]) {
          const tick = el('div', `h3ct-snapped-tick ${edge}`);
          tick.dataset.frame = String(localPos);
          tick.setAttribute('aria-label', `Snapped ${edge} ${localPos}`);
          tick.style.left = percent(globalPos / span);
          tick.title = label;
          out.push(tick);
        }
      }
    }
    return out;
  }

  syncCompactTrackSelection() {
    this.syncSelectedIds();
    if (this.expandedTimeline?.active) {
      this._compactTrackDirty = true;
      return false;
    }
    if (this._compactTrackDirty) return false;
    const boxes = this.state.boxes;
    if (boxes.some((box) => (box.layers?.length ?? 0) > 0)) return false;
    const items = [...this.trackEl.childNodes].filter((node) => node.classList?.contains?.('h3ct-box'));
    if (items.length !== boxes.length) return false;
    for (let index = 0; index < boxes.length; index += 1) {
      const item = items[index];
      const inSelection = this.selectedIds.has(boxes[index].id);
      const isSelected = index === this.selected || inSelection;
      item.classList.toggle('selected', isSelected);
      item.classList.toggle('multi-selected', this.selectedIds.size > 1 && inSelection);
      item._selectGroup?.sync(isSelected);
    }
    return true;
  }

  renderTrack() {
    this.syncSelectedIds();
    if (this.expandedTimeline?.active) {
      this._compactTrackDirty = true;
      if (!this._batchExpandedRender) this.expandedTimeline.render();
      return;
    }
    this._compactTrackDirty = false;
    const context = this.host.context();
    const renderIndex = model.buildAudioIndex(this.state);
    const trackIndex = renderIndex.trackIndex;
    const connectedObj = this.host.connected();
    const connected = this.connectedSets(connectedObj);
    const span = this.span ?? this.defaultSpan();
    const independent = tracks.enabled(this.state);
    const hasAudioHead = !independent && (this.state.audio_clips?.length ?? 0) > 0;
    const hasTrackHead = independent || hasAudioHead;
    if (this.laneEl.classList.contains('h3ct-independent') !== independent) {
      this.laneEl.classList.toggle('h3ct-independent', independent);
    }
    if (this.laneEl.classList.contains('h3ct-has-audio-head') !== hasAudioHead) {
      this.laneEl.classList.toggle('h3ct-has-audio-head', hasAudioHead);
    }
    if (this.stillsHead && this.stillsHead.hidden !== !hasTrackHead) {
      this.stillsHead.hidden = !hasTrackHead;
    }
    if (this.rulerHead && this.rulerHead.hidden !== !hasTrackHead) {
      this.rulerHead.hidden = !hasTrackHead;
    }
    // Measured before drawing: in steady state classList is untouched so zero forced reflow occurs,
    // while mode transitions update h3ct-independent/stillsHead first so stillsWidth() and audioLanes.width() reflect the new mode.
    const stillsWidth = this.stillsWidth(), laneWidth = this.audioLanes.width();
    const nodes = [];
    let start = 0;
    const starts = [];
    const ends = [];
    const described = new Array(this.state.boxes.length);
    const continuityReports = this._continuityReports = evaluateTimelineContinuity(this.state, this.status, {
      stale: Boolean(this.stale), trackIndex, isClipRendered: (i) => this.isClipRendered(i),
    });
    const matchSet = this.timelineIndex?.getMatchSet?.() ?? null;
    this.state.boxes.forEach((box, index) => {
      start = trackIndex.startById.get(box.id) ?? 0;
      const visible = tracks.visibleLength(box);
      const renderedTotal = model.renderedFrames(this.state, index);
      const isRendered = this.isClipRendered(index);
      const isTrimmedLeft = Number.isInteger(box.trim_in) && box.trim_in > 0;
      const isTrimmedRight = Number.isInteger(box.trim_out) && box.trim_out < renderedTotal;
      starts.push(start);
      ends.push(start + visible);
      const info = described[index] = this.describe(index, connected, context, renderIndex);
      const status = this.statusOf(box);
      const seamWarnings = (this.stale ? null : status?.seam_warnings) ?? [];
      const checkIssue = !this.stale && hasCheckIssue(status?.check);
      const item = el('div', 'h3ct-box');
      const isImported = model.isImported(this.state, index);
      const isDisabled = model.clipDisabled(box);
      const isMissing = status?.status === 'missing';
      const isLoopClosing = model.isLoopClosing(this.state, index, trackIndex);
      const loopInfo = isLoopClosing ? resolveLoopTargetInfo(this.state, {
        status: this.status,
        images: connectedObj.images,
        context,
        trackIndex,
        boxIndex: index,
      }) : null;
      const inSelection = this.selectedIds.has(box.id);
      const isSelected = index === this.selected || inSelection;
      const selectBtn = el('button', 'h3ct-box-select');
      selectBtn.type = 'button';
      item._selectGroup = bindSelectableGroup({
        container: item,
        selectButton: selectBtn,
        label: isDisabled ? `Clip ${index + 1} (disabled)` : `Clip ${index + 1}`,
        buttonLabel: isDisabled ? `Select Clip ${index + 1} (disabled)` : `Select Clip ${index + 1}`,
        selected: isSelected,
      });
      item.dataset.boxId = box.id;
      item.dataset.rendered = isRendered ? '1' : '0';
      item.dataset.imported = isImported ? '1' : '0';
      item.dataset.disabled = isDisabled ? '1' : '0';
      const clipColor = model.clipColor(box);
      if (clipColor) {
        item.dataset.clipColor = clipColor;
        if (typeof item.style?.setProperty === 'function') item.style.setProperty('--h3c-clip-color', clipColor);
        else item.style['--h3c-clip-color'] = clipColor;
      }
      item.addEventListener('contextmenu', (event) => {
        event.preventDefault();
        event.stopPropagation();
        this.trackEditor?._openClipContextMenu?.(index, item, event);
      });
      item.dataset.status = status?.status ?? '';
      item.dataset.loop = !isLoopClosing ? '' : loopInfo?.stale ? 'stale' : (loopInfo && !loopInfo.ready) ? 'warn' : 'on';
      const isDimmed = Boolean(matchSet && !matchSet.has(box.id));
      item.dataset.filterMatch = !matchSet ? '' : (isDimmed ? '0' : '1');
      if (status) item.classList.add(status.status);
      item.classList.toggle('h3ct-dimmed', isDimmed);
      item.classList.toggle('is-disabled', isDisabled);
      item.classList.toggle('imported', isImported);
      item.classList.toggle('loop-closing', isLoopClosing);
      item.classList.toggle('selected', isSelected);
      item.classList.toggle('multi-selected', this.selectedIds.size > 1 && inSelection);
      item.classList.toggle('trimmed-left', isTrimmedLeft);
      item.classList.toggle('trimmed-right', isTrimmedRight);
      item.classList.toggle('problem', info.problems.length > 0);
      item.classList.toggle('warning', info.warnings.length > 0 || seamWarnings.length > 0 || checkIssue);
      item.classList.toggle('cut', index > 0 && !!box.cut);
      item.classList.toggle('new-scene', index > 0 && !!box.cut && !!box.new_scene);
      item.style.left = percent(start / span);
      item.style.width = percent(visible / span);
      item.classList.toggle('has-thumb', Boolean(status?.thumb));
      if (status?.thumb) {
        const image = el('img');
        image.dataset.src = this.host.viewUrl(status.thumb);
        image.alt = '';
        image.draggable = false;
        item.append(image);
      }
      item.append(selectBtn);
      const mark = { done: ' ✓', next: ' ●', outdated: ' ⟳', missing: ' ⚠' }[status?.status] ?? '';
      const warn = !info.problems.length && (seamWarnings.length > 0 || checkIssue) ? ' ⚠' : '';
      const label = el('span', 'h3ct-boxlabel',
        `${index > 0 && box.cut ? '✂ ' : ''}#${index + 1} · ${model.seconds(visible)} s${mark}${warn}`);
      if (isDisabled) {
        const disabledBadge = el('span', 'h3ct-disabled-badge', 'Disabled');
        disabledBadge.title = 'Clip is disabled (skipped in playback and delivery; press D to re-enable)';
        item.append(disabledBadge);
      }
      if (isMissing) {
        label.append(el('span', 'h3ct-missing-badge', 'Missing video'));
      } else if (isImported) {
        label.append(el('span', 'h3ct-imported-badge', 'Imported'));
      }
      if (isLoopClosing) {
        const badgeState = loopInfo?.stale ? ' stale' : (loopInfo && !loopInfo.ready) ? ' warn' : '';
        const badgeText = loopInfo?.stale ? '⟳ Loop' : (loopInfo && !loopInfo.ready) ? '⚠ Loop' : '↻ Loop';
        const badge = el('span', `h3ct-loop-badge${badgeState}`, badgeText);
        badge.title = loopInfo?.stale
          ? `Loop to start: Clip ${loopInfo.clipNumber} changed — re-render Clip ${index + 1}`
          : (loopInfo && !loopInfo.ready)
            ? `Loop to start: ${loopInfo.reason || `needs Clip ${loopInfo.clipNumber} opening frame`}`
            : `Loop to start: closes seamlessly into ${loopInfo?.sourceLabel ?? 'Clip 1 frame 0'}`;
        label.append(badge);
      }
      this.drawContinuityBadge(label, index, visible, span, stillsWidth, continuityReports);
      const retimeBadgeText = model.formatRetimeBadge(box);
      if (retimeBadgeText) {
        const retimeBadge = el('span', 'h3ct-retime-badge', retimeBadgeText);
        const spd = model.clipSpeed(box);
        const rev = model.clipReverse(box);
        const pitch = model.clipAudioPitchPreserve(box);
        retimeBadge.title = [
          spd !== 1 ? `Speed ${Number(spd.toFixed(2))}×` : '',
          rev ? 'Reversed' : '',
          spd !== 1 ? (pitch ? 'Pitch preserved' : 'Varispeed pitch') : '',
        ].filter(Boolean).join(' · ');
        label.append(retimeBadge);
      }
      const pendingExtend = formatPendingExtendBadge(box, status?.status);
      if (pendingExtend) {
        const trackLocked = tracks.isBoxOnLockedTrack(this.state, box);
        const trackLockedMessage = trackLocked ? tracks.trackLockedMessage(this.state, box.track) : '';
        if (!this.readOnly.length && !trackLocked) {
          const extBadge = el('button', 'h3ct-extend-badge', pendingExtend.label);
          extBadge.type = 'button';
          extBadge.dataset.extendBadge = box.id;
          extBadge.setAttribute('aria-label', pendingExtend.ariaLabel(index + 1));
          extBadge.title = pendingExtend.title({ readOnly: false, trackLocked: false });
          extBadge.addEventListener('pointerdown', (event) => event.stopPropagation());
          extBadge.addEventListener('click', (event) => {
            event.stopPropagation();
            this.openExtendDialog(index, { direction: pendingExtend.direction, anchorEl: extBadge });
          });
          label.append(extBadge);
        } else {
          const extBadge = el('span', 'h3ct-extend-badge', pendingExtend.label);
          extBadge.dataset.extendBadge = box.id;
          extBadge.title = pendingExtend.title({ readOnly: this.readOnly.length > 0, trackLocked, trackLockedMessage });
          label.append(extBadge);
        }
      }
      item.append(label);
      if (isMissing && !this.readOnly.length && typeof this.host.importVideo === 'function') {
        const relink = button('Relink video', 'Upload a replacement video for this missing imported clip', () => {
          this.select(index);
          this.chooseImportVideos({ relinkIndex: index });
        }, 'h3ct-tile-relink');
        relink.addEventListener('pointerdown', (event) => event.stopPropagation());
        relink.addEventListener('click', (event) => event.stopPropagation());
        item.append(relink);
      }
      if (box.layers?.length || box.patches?.length) this.drawStack(item, label, index);
      item.title = [`Clip ${index + 1}: ${model.lengthLabel(this.state, index, context)}`,
        isImported ? `Imported${box.import_name ? ` · ${box.import_name}` : ''}${status?.video?.width && status?.video?.height ? ` · ${status.video.width}×${status.video.height}` : ''}` : info.mode,
        isLoopClosing ? `Loop to start: ${loopInfo?.stale ? `outdated (Clip ${loopInfo.clipNumber} changed)` : loopInfo?.ready ? loopInfo.sourceLabel : (loopInfo?.reason || 'needs Clip 1 opening frame')}` : '',
        status?.status === 'outdated' ? `Outdated take, still playing: ${status.reason ?? 'the box changed since it was rendered'} Regenerate it to update it.` : status?.reason,
        box.prompt.trim().slice(0, 160), ...info.problems, ...seamWarnings.map((w) => w.message),
        checkIssue ? 'Continuity check found issues (open Takes → Continuity check).' : '',
        ...info.warnings].filter(Boolean).join('\n');
      if (isRendered) {
        const boxId = box.id;
        const leftHandle = el('div', 'h3ct-handle left');
        leftHandle.dataset.trimEdge = 'left';
        leftHandle.title = 'Drag or use Arrow keys to trim In (Shift+Arrow slides shared seam)';
        leftHandle.addEventListener('pointerdown', (event) => this.trimStart(event, index, 'left'));
        attachAccessibleSlider(leftHandle, {
          handleKey: `classic-trim-in-${boxId}`,
          label: () => {
            const curIdx = this.state.boxes.findIndex((b) => b.id === boxId);
            return `Clip ${(curIdx >= 0 ? curIdx : index) + 1} trim In`;
          },
          hintKind: 'trim',
          isDisabled: () => this.readOnly.length > 0,
          getMin: () => {
            const curIdx = this.state.boxes.findIndex((b) => b.id === boxId);
            return curIdx >= 0 ? model.visualEdgeTrimBounds(this.state, curIdx).left.min : 0;
          },
          getMax: () => {
            const curIdx = this.state.boxes.findIndex((b) => b.id === boxId);
            return curIdx >= 0 ? model.visualEdgeTrimBounds(this.state, curIdx).left.max : 0;
          },
          getValue: () => {
            const curIdx = this.state.boxes.findIndex((b) => b.id === boxId);
            return curIdx >= 0 ? model.visualEdgeTrimBounds(this.state, curIdx).left.value : 0;
          },
          step: 1,
          coarseStep: 10,
          formatValue: (v) => `In ${formatFrameTime(v, model.FPS)}`,
          onChange: (next) => this.nudgeClipTrim(boxId, 'left', next),
          onShiftStep: (delta) => {
            const curIdx = this.state.boxes.findIndex((b) => b.id === boxId);
            if (curIdx > 0 && this.isClipRendered(curIdx - 1)) {
              this.nudgeSeamSlide(this.state.boxes[curIdx - 1].id, boxId, delta);
            } else if (curIdx >= 0) {
              const cur = model.visualEdgeTrimBounds(this.state, curIdx).left.value;
              this.nudgeClipTrim(boxId, 'left', cur + delta * 10);
            }
          },
        });
        const rightHandle = el('div', 'h3ct-handle right');
        rightHandle.dataset.trimEdge = 'right';
        rightHandle.title = 'Drag or use Arrow keys to trim Out (Shift+Arrow slides shared seam)';
        rightHandle.addEventListener('pointerdown', (event) => this.trimStart(event, index, 'right'));
        attachAccessibleSlider(rightHandle, {
          handleKey: `classic-trim-out-${boxId}`,
          label: () => {
            const curIdx = this.state.boxes.findIndex((b) => b.id === boxId);
            return `Clip ${(curIdx >= 0 ? curIdx : index) + 1} trim Out`;
          },
          hintKind: 'trim',
          isDisabled: () => this.readOnly.length > 0,
          getMin: () => {
            const curIdx = this.state.boxes.findIndex((b) => b.id === boxId);
            return curIdx >= 0 ? model.visualEdgeTrimBounds(this.state, curIdx).right.min : 1;
          },
          getMax: () => {
            const curIdx = this.state.boxes.findIndex((b) => b.id === boxId);
            return curIdx >= 0 ? model.visualEdgeTrimBounds(this.state, curIdx).right.max : 1;
          },
          getValue: () => {
            const curIdx = this.state.boxes.findIndex((b) => b.id === boxId);
            return curIdx >= 0 ? model.visualEdgeTrimBounds(this.state, curIdx).right.value : 0;
          },
          step: 1,
          coarseStep: 10,
          formatValue: (v) => `Out ${formatFrameTime(v, model.FPS)}`,
          onChange: (next) => this.nudgeClipTrim(boxId, 'right', next),
          onShiftStep: (delta) => {
            const curIdx = this.state.boxes.findIndex((b) => b.id === boxId);
            if (curIdx >= 0 && curIdx + 1 < this.state.boxes.length && this.isClipRendered(curIdx + 1)) {
              this.nudgeSeamSlide(boxId, this.state.boxes[curIdx + 1].id, delta);
            } else if (curIdx >= 0) {
              const cur = model.visualEdgeTrimBounds(this.state, curIdx).right.value;
              this.nudgeClipTrim(boxId, 'right', cur + delta * 10);
            }
          },
        });
        item.append(leftHandle, rightHandle);
      } else {
        const boxId = box.id;
        const handle = el('div', 'h3ct-handle');
        handle.title = 'Drag or use Arrow keys to change the length';
        handle.addEventListener('pointerdown', (event) => this.resizeStart(event, index));
        attachAccessibleSlider(handle, {
          handleKey: `classic-resize-${boxId}`,
          label: () => {
            const curIdx = this.state.boxes.findIndex((b) => b.id === boxId);
            return `Clip ${(curIdx >= 0 ? curIdx : index) + 1} duration`;
          },
          hintKind: 'resize',
          isDisabled: () => this.readOnly.length > 0,
          getMin: () => {
            const curIdx = this.state.boxes.findIndex((b) => b.id === boxId);
            if (curIdx < 0) return 1;
            const curBox = this.state.boxes[curIdx];
            const fresh = model.isFresh(this.state, curIdx);
            return curBox.exact ? 1 : model.limits(fresh, this.host.context(), model.maxFrames(this.state)).min;
          },
          getMax: () => {
            const curIdx = this.state.boxes.findIndex((b) => b.id === boxId);
            if (curIdx < 0) return model.MAX_FRAMES;
            const fresh = model.isFresh(this.state, curIdx);
            return model.limits(fresh, this.host.context(), model.maxFrames(this.state)).max;
          },
          getValue: () => {
            const curIdx = this.state.boxes.findIndex((b) => b.id === boxId);
            return curIdx >= 0 ? model.visibleFrames(this.state, curIdx) : 0;
          },
          getStep: () => {
            const curBox = this.state.boxes.find((b) => b.id === boxId);
            return curBox?.exact ? 1 : model.GRID;
          },
          getCoarseStep: () => {
            const curBox = this.state.boxes.find((b) => b.id === boxId);
            return curBox?.exact ? model.FPS : model.GRID * 2;
          },
          formatValue: (v) => formatFrameTime(v, model.FPS),
          onChange: (next) => this.nudgeClipResize(boxId, next),
        });
        item.append(handle);
      }
      selectBtn.addEventListener('click', (event) => {
        if (event.button != null && event.button !== 0) return;
        event.stopPropagation();
        this.selectClip(index, event);
      });
      item.addEventListener('pointerdown', (event) => {
        if (event.button !== 0) return;
        if (event.target?.closest?.('.h3ct-handle, .h3ct-tile-relink')) return;
        event.stopPropagation();
        if (event.shiftKey && this.isClipRendered(index)) {
          this.slipStart(event, index);
        }
      });
      item.addEventListener('click', (event) => {
        if (event.button != null && event.button !== 0) return;
        if (event.target?.closest?.('button, .h3ct-handle')) return;
        event.stopPropagation();
        this.selectClip(index, event);
      });
      nodes.push(item);
      start += visible;
    });
    // Shared seam slide handles between adjacent rendered clips in legacy sequential mode.
    for (let i = 0; i < this.state.boxes.length - 1; i += 1) {
      if (!this.isClipRendered(i) || !this.isClipRendered(i + 1)) continue;
      const leftBoxId = this.state.boxes[i].id;
      const rightBoxId = this.state.boxes[i + 1].id;
      const seam = el('div', 'h3ct-seam-handle');
      seam.dataset.seamLeft = String(i);
      seam.dataset.seamRight = String(i + 1);
      seam.title = `Drag side or use Arrow keys to trim Clip ${i + 1} / Clip ${i + 2}; Shift+Drag or Shift+Arrow to slide seam`;
      seam.style.left = percent(ends[i] / span);
      seam.addEventListener('pointerdown', (event) => {
        if (event.button !== 0) return;
        if (event.shiftKey) {
          this.slideStart(event, i, i + 1);
          return;
        }
        const sRect = seam.getBoundingClientRect();
        let center;
        if (sRect.width > 0) {
          center = sRect.left + sRect.width / 2;
        } else {
          const tRect = this.trackEl.getBoundingClientRect();
          const seamFrame = tracks.endFrame(this.state, this.state.boxes[i]?.id, (item, idx) => model.visibleFrames(this.state, idx));
          center = tRect.left + (seamFrame / (this.span ?? this.defaultSpan())) * tRect.width;
        }
        const onLeft = event.clientX < center;
        this.trimStart(event, onLeft ? i : i + 1, onLeft ? 'right' : 'left');
      });
      attachAccessibleSlider(seam, {
        handleKey: `classic-seam-${leftBoxId}-${rightBoxId}`,
        label: () => {
          const lIdx = this.state.boxes.findIndex((b) => b.id === leftBoxId);
          const rIdx = this.state.boxes.findIndex((b) => b.id === rightBoxId);
          return `Seam ${(lIdx >= 0 ? lIdx : i) + 1}-${(rIdx >= 0 ? rIdx : i + 1) + 1}`;
        },
        hintKind: 'seam',
        isDisabled: () => this.readOnly.length > 0,
        getMin: () => {
          const lIdx = this.state.boxes.findIndex((b) => b.id === leftBoxId);
          return lIdx >= 0 ? model.visualEdgeTrimBounds(this.state, lIdx).right.min : 0;
        },
        getMax: () => {
          const lIdx = this.state.boxes.findIndex((b) => b.id === leftBoxId);
          return lIdx >= 0 ? model.visualEdgeTrimBounds(this.state, lIdx).right.max : 1;
        },
        getValue: () => {
          const lIdx = this.state.boxes.findIndex((b) => b.id === leftBoxId);
          return lIdx >= 0 ? model.visualEdgeTrimBounds(this.state, lIdx).right.value : 0;
        },
        step: 1,
        coarseStep: 10,
        formatValue: (v) => `Seam ${formatFrameTime(v, model.FPS)}`,
        onChange: (next) => this.nudgeClipTrim(leftBoxId, 'right', next),
        onShiftStep: (delta) => this.nudgeSeamSlide(leftBoxId, rightBoxId, delta),
      });
      nodes.push(seam);
    }
    nodes.push(...this.buildBridgeOverlayNodes(span, { trackIndex }));
    nodes.push(...this.buildRangeOverlayNodes(span));
    const canImport = !this.readOnly.length && typeof this.host.importVideo === 'function';
    if (this.draft != null) {
      const ghost = el('div', 'h3ct-draft', `${model.seconds(this.draft)} s`);
      ghost.style.left = percent(start / span);
      ghost.style.width = percent(this.draft / span);
      nodes.push(ghost);
    } else if (canImport) {
      const tailStart = ends.length ? Math.max(...ends) : 0;
      const isEmpty = this.state.boxes.length === 0;
      const slot = el('button', 'h3ct-video-drop-slot');
      slot.type = 'button';
      slot.dataset.dropSlot = 'sequential';
      slot.dataset.tailStart = String(tailStart);
      slot.disabled = this.importingVideos;
      slot.setAttribute('aria-label', isEmpty ? 'Drop or click to add video' : 'Add video');
      slot.title = 'Click or drop video files here to add to the Timeline';
      slot.append(icon('plus'), el('span', null, isEmpty ? 'Drop or click to add video' : 'Add video'));
      const remainingPct = percent(Math.max(0, span - tailStart) / span);
      if (isEmpty) {
        slot.style.left = '6px';
        slot.style.width = 'clamp(172px, calc(100% - 12px), 260px)';
        slot.style.maxWidth = 'calc(100% - 12px)';
      } else {
        slot.style.left = `calc(${percent(tailStart / span)} + 6px)`;
        slot.style.width = `clamp(104px, calc(${remainingPct} - 12px), 240px)`;
        slot.style.maxWidth = `calc(${remainingPct} - 12px)`;
      }
      slot.addEventListener('pointerdown', (event) => event.stopPropagation());
      slot.addEventListener('click', (event) => {
        event.preventDefault();
        event.stopPropagation();
        this.chooseImportVideos();
      });
      slot.addEventListener('dragover', (event) => {
        if (this.readOnly.length || this.importingVideos || typeof this.host.importVideo !== 'function') return;
        if (!hasVideoDragFiles(event.dataTransfer)) return;
        event.preventDefault();
        if (event.dataTransfer) event.dataTransfer.dropEffect = 'copy';
        slot.classList.add('h3ct-drop-over');
      });
      slot.addEventListener('dragleave', (event) => {
        if (event.target === slot || !slot.contains(event.relatedTarget)) slot.classList.remove('h3ct-drop-over');
      });
      slot.addEventListener('drop', (event) => {
        slot.classList.remove('h3ct-drop-over');
        this.trackEl.classList.remove('h3ct-drop-over');
        if (event._h3cVideoDropHandled) return;
        if (this.readOnly.length || this.importingVideos || typeof this.host.importVideo !== 'function') return;
        const videoFiles = Array.from(event.dataTransfer?.files ?? []).filter(isVideoFile);
        if (!videoFiles.length) return;
        event._h3cVideoDropHandled = true;
        event.preventDefault();
        event.stopPropagation();
        this.importVideoFiles(videoFiles);
      });
      nodes.push(slot);
    } else if (!this.state.boxes.length) {
      nodes.push(el('span', 'h3ct-empty', 'Start with + Clip or drag on the track to add a clip. Use Story in Studio to write prompts.'));
    }
    // Clips' and bridges' listeners use only their place and rendered state, which their key names.
    preserveHandleFocus(this.trackEl, () => {
      replaceChanged(this.trackEl, nodes, (node) => [
        node.getAttribute('aria-label') ?? '',
        node.dataset?.handleKey ?? '',
        node.dataset?.rendered ?? '',
        node.dataset?.imported ?? '',
        node.dataset?.status ?? '',
        node.dataset?.loop ?? '',
        node.dataset?.seamLeft ?? '',
        node.dataset?.seamRight ?? '',
        node.dataset?.bridgeBox ?? '',
        node.dataset?.bridgeMode ?? '',
        node.dataset?.bypass ?? '',
        node.dataset?.dropSlot ?? '',
        node.dataset?.tailStart ?? '',
        node.dataset?.filterMatch ?? '',
      ].join('|'));
    });
    const cache = {connected: connectedObj, connectedSets: connected, renderIndex, described, continuityReports};
    this.renderStack(span, cache);
    this.renderRuler(span);
    this.renderStills(span, stillsWidth, cache);
    // AudioLanes guards typing by state/clip identity, including after its settings root is borrowed.
    this.audioLanes.render(span, laneWidth);
    this.trackEditor.render(span, cache);
    this.trackEditor.decorateAudio();
    if (this.playheadOverlay.parentNode !== this.laneEl) this.laneEl.append(this.playheadOverlay);
    this.placePlayhead(span, {syncBounds: false});
    if (this.playheadFrame != null) this.schedulePlayheadBoundsSync();
    this.dialogue.render();
    this.chain.render();
    this.timelineIndex?.render?.({ renderIndex, described });
    this.applyFilterDimming();
    if (this.expandedTimeline?.active) this.expandedTimeline.render();
  }

  drawContinuityBadge(label, index, visible, span, stillsWidth = 0, reports = null) {
    const active = reports ?? this._continuityReports ?? evaluateTimelineContinuity(this.state, this.status, {stale: Boolean(this.stale), isClipRendered: (i) => this.isClipRendered(i)});
    const pill = createContinuityBadge(active[index], {
      variant: 'compact', compact: (visible / Math.max(1, span)) * Math.max(320, stillsWidth || 640) < 136,
      onNavigate: (clipIdx) => openClipContinuityPanel(this, clipIdx),
    });
    if (pill) label.append(pill);
  }

  // A clip with several videos and/or non-destructive patches: count badge + colored stripes on both trackEl & TrackEditor.clip.
  drawStack(item, label, index) {
    const box = this.state.boxes[index];
    const hasLayers = !!box?.layers?.length;
    const patches = box?.patches ?? [];
    const hasPatches = patches.length > 0;
    if (!hasLayers && !hasPatches) return;

    const videos = hasLayers ? videoLayers.videosOf(this.state, index) : [];
    const totalCount = hasLayers && hasPatches
      ? videos.length + patches.length
      : hasLayers ? videos.length : patches.length;
    const badge = el('span', 'h3ct-stack-badge', `▤ ${totalCount}`);
    badge.title = hasLayers && hasPatches
      ? `Clip ${index + 1} holds ${videos.length} videos and ${patches.length} ${patches.length === 1 ? 'patch' : 'patches'}`
      : hasLayers
        ? `Clip ${index + 1} holds ${videos.length} videos`
        : `Clip ${index + 1} holds ${patches.length} ${patches.length === 1 ? 'patch' : 'patches'}`;
    label.append(badge);

    const stripes = el('div', 'h3ct-stripes');
    if (hasLayers) {
      const rendered = model.renderedFrames(this.state, index);
      const tIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
      const tOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
      const visible = Math.max(1, tOut - tIn);
      const bars = videoLayers.onScreenBars(box, this.played(index));
      videos.forEach((video, number) => {
        const stripe = el('div', 'h3ct-stripe');
        stripe.title = `${video.label}${bars.some((bar) => bar.id === video.id) ? '' : ' (not on screen)'}`;
        for (const bar of bars.filter((bar) => bar.id === video.id)) {
          const sIn = Math.max(tIn, bar.start);
          const sOut = Math.min(tOut, bar.end);
          if (sOut <= sIn) continue;
          const on = el('span', 'on');
          on.style.left = percent((sIn - tIn) / visible);
          on.style.width = percent((sOut - sIn) / visible);
          on.style.background = `rgb(${VIDEO_COLORS[number]})`;
          stripe.append(on);
        }
        stripes.append(stripe);
      });
    }
    if (hasPatches) {
      const rendered = model.renderedFrames(this.state, index);
      const tIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
      const tOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
      const visible = Math.max(1, tOut - tIn);
      const patchColor = {
        ai_chunk: '#4ea1f3',
        take: '#e0a94f',
        audio_patch: '#b07ce8',
        keyframe_chunk: '#5cc98f',
      };
      for (const patch of patches) {
        const stripe = el('div', 'h3ct-stripe');
        stripe.title = `${this.patchLaneLabel(patch)} f${patch.in_frame}–f${patch.out_frame}${patch.bypass ? ' (bypassed)' : ''}`;
        const sIn = Math.max(tIn, patch.in_frame);
        const sOut = Math.min(tOut, patch.out_frame);
        if (sOut > sIn) {
          const on = el('span', `on${patch.bypass ? ' bypassed' : ''}`);
          on.style.left = percent((sIn - tIn) / visible);
          on.style.width = percent((sOut - sIn) / visible);
          on.style.background = patchColor[patch.kind] ?? '#4ea1f3';
          stripe.append(on);
        }
        stripes.append(stripe);
      }
    }
    item.append(stripes);
  }

  patchIconName(patch) {
    if (!patch) return 'sparkles';
    if (patch.kind === 'take') return 'takes';
    if (patch.kind === 'audio_patch') return 'sound';
    if (patch.kind === 'keyframe_chunk') return 'image';
    return 'sparkles';
  }

  patchLaneLabel(patch) {
    if (!patch) return 'Visual AI';
    if (patch.kind === 'take') return 'Alt take';
    if (patch.kind === 'audio_patch') {
      if (patch.audio_mode === 'mute') return 'Mute';
      if (patch.audio_mode === 'duck') return `Duck ${model.formatGainDb(patch.gain_db)}`;
      return 'AI Audio';
    }
    if (patch.kind === 'keyframe_chunk') {
      const guides = Array.isArray(patch.keyframe_guides) && patch.keyframe_guides.length
        ? patch.keyframe_guides
        : [{ frame: patch.guide_frame ?? patch.in_frame }];
      if (guides.length === 1) return `Keyframe f${guides[0].frame}`;
      if (guides.length <= 3) return `Keyframe ${guides.map((g) => `f${g.frame}`).join(', ')}`;
      return `Keyframe f${guides[0].frame} +${guides.length - 1}`;
    }
    return 'Visual AI';
  }

  played(index) {
    const box = this.state.boxes[index];
    return model.playedFrames(box.frames, box.exact, model.isFresh(this.state, index));
  }

  // The selected clip's comp lanes (Base Take, Legacy Layers, Promoted Takes & AI Patches).
  // Expands whenever box.patches.length > 0 || box.layers.length > 0.
  renderStack(span, cache = null) {
    const index = this.selected, box = this.state.boxes[index];
    const hasLayers = !!box?.layers?.length;
    const patches = box?.patches ?? [];
    const hasPatches = patches.length > 0;
    const show = hasLayers || hasPatches;
    if (this.stackEl.hidden !== !show) this.stackEl.hidden = !show;
    if (!show) {
      this.stackEl.classList.remove('h3ct-stack-tray', 'collapsed');
      if (this.stackEl.firstChild) this.stackEl.replaceChildren();
      return;
    }
    const start = cache?.renderIndex?.trackIndex?.startById?.get(box.id) ?? tracks.startFrame(this.state, box.id, (item, i) => model.visibleFrames(this.state, i));
    const rendered = model.renderedFrames(this.state, index);
    const tIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
    const tOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
    const visible = Math.max(1, model.visibleFrames(this.state, index));
    const isRetimed = model.isClipRetimed(box);
    const widthFrames = (hasLayers && !isRetimed && tIn === 0 && tOut === rendered) ? box.frames : visible;
    const status = this.statusOf(box);
    const images = cache?.connected?.images ?? this.host.connected().images;
    const isTray = hasPatches;
    const collapsed = isTray && Boolean(this.stackCollapsed);
    this.stackEl.classList.toggle('h3ct-stack-tray', isTray);
    this.stackEl.classList.toggle('collapsed', collapsed);

    const rows = el('div', 'h3ct-stack-rows');
    if (!isTray) {
      rows.style.marginLeft = percent(start / span);
      rows.style.width = percent(widthFrames / span);
    }
    rows.hidden = collapsed;
    rows.dataset.stackKey = `${box.id}|T:${isTray ? 1 : 0}|L:${(box.layers ?? []).map((l) => l.id).join(',')}|P:${patches.map((p) => p.id).join(',')}`;

    if (hasLayers) {
      const bars = videoLayers.onScreenBars(box, this.played(index));
      videoLayers.videosOf(this.state, index).forEach((video, number) => {
        const row = el('div', `h3ct-stack-row ${video.main ? 'main' : 'layer'}`);
        row.dataset.video = video.id;
        row.setAttribute('aria-label', video.main ? `Clip ${index + 1}, main video` : `Clip ${index + 1}, video ${video.label}`);
        row.classList.toggle('picked', !this.inspectedPatchId && video.id === this.video().id);
        row.addEventListener('click', () => {
          this.pick(row.dataset.video);
          if (hasPatches) this.inspectClip();
        });
        if (video.main) row.append(el('b', null, video.label), hasPatches ? ' · Original clip · First and Last: marker row ↑' : ' First and Last: marker row ↑');
        else {
          const layer = box.layers[number - 1];
          const take = status?.videos?.find((item) => item.id === video.id);
          row.append(this.edgeTile(layer, video, 'first', images), this.edgeTile(layer, video, 'last', images), el('span',
            'h3ct-stack-heading', hasTake(take) ? `${video.label} ✓ seed ${layer.seed}` : `${video.label} not rendered`));
          for (const preview of layer.previews ?? []) {
            if (preview.target?.kind !== 'shot' || !preview.guide || !Number.isFinite(preview.frame)) continue;
            if (preview.frame < tIn || preview.frame > tOut) continue;
            const tick = el('span', 'h3ct-shot-tick');
            const tickOffset = isRetimed
              ? model.sourceFrameToTimelineOffset(this.state, index, preview.frame)
              : (preview.frame - tIn);
            tick.style.left = percent(tickOffset / widthFrames);
            tick.title = `${video.label} Shot ${preview.target.shot} guide at frame ${preview.frame}`;
            row.append(tick);
          }
        }
        for (const bar of bars.filter((item) => item.id === video.id)) {
          const sIn = Math.max(tIn, bar.start);
          const sOut = Math.min(tOut, bar.end);
          if (sOut <= sIn) continue;
          const on = el('span', 'h3ct-onscreen');
          if (isRetimed) {
            const onRange = model.sourceSpanToTimelineRange(this.state, index, sIn, sOut);
            if (!onRange) continue;
            on.style.left = percent(onRange.startOffset / widthFrames);
            on.style.width = percent((onRange.endOffset - onRange.startOffset) / widthFrames);
          } else {
            on.style.left = percent((sIn - tIn) / widthFrames);
            on.style.width = percent((sOut - sIn) / widthFrames);
          }
          on.style.background = `rgb(${VIDEO_COLORS[number]})`;
          row.append(on);
        }
        box.switch.cuts.forEach((cut, n) => {
          if (cut.to === video.id && cut.at >= tIn && cut.at <= tOut) {
            const swapOffset = isRetimed
              ? model.sourceFrameToTimelineOffset(this.state, index, cut.at)
              : (cut.at - tIn);
            row.append(this.swapHandle(box, cut, n, tIn, widthFrames, swapOffset));
          }
        });
        rows.append(row);
      });
    } else if (hasPatches) {
      const baseRow = el('div', 'h3ct-stack-row main base-take');
      baseRow.dataset.video = box.id;
      baseRow.dataset.role = 'base';
      baseRow.setAttribute('aria-label', `Clip ${index + 1}, Original clip`);
      baseRow.title = `Base render of Clip ${index + 1} before layered edits are applied. Click to inspect Clip ${index + 1}.`;
      baseRow.classList.toggle('picked', !this.inspectedPatchId);
      baseRow.addEventListener('click', () => this.inspectClip());
      const baseDetail = box.source_take ? ` · pinned ${box.source_take.slice(5, 16).replace('T', ' ')}` : ` · seed ${box.seed ?? 'auto'}`;
      baseRow.append(el('b', null, 'Original clip'), `Clip ${index + 1}${baseDetail}`);
      const baseBar = el('span', 'h3ct-onscreen');
      baseBar.style.left = '0.000%';
      baseBar.style.width = '100.000%';
      baseBar.style.background = `rgb(${VIDEO_COLORS[0]})`;
      baseRow.append(baseBar);
      rows.append(baseRow);
    }

    if (hasPatches) {
      for (const patch of patches) {
        const pStatus = this.patchStatusOf(box, patch.id);
        const isStale = this.isPatchStale(box, patch);
        const row = el('div', `h3ct-stack-row patch patch-${patch.kind}`);
        row.dataset.box = box.id;
        row.dataset.patch = patch.id;
        row.dataset.patchKind = patch.kind;
        row.dataset.audioMode = patch.audio_mode ?? '';
        row.setAttribute('aria-label', `Clip ${index + 1}, ${this.patchLaneLabel(patch)} f${patch.in_frame}–f${patch.out_frame}`);
        row.classList.toggle('bypassed', !!patch.bypass);
        row.classList.toggle('stale', isStale);
        row.classList.toggle('picked', this.inspectedPatchId === patch.id);
        row.addEventListener('click', () => {
          this.inspect({ kind: 'patch', boxId: row.dataset.box, patchId: row.dataset.patch });
        });

        const sIn = Math.max(tIn, patch.in_frame);
        const sOut = Math.min(tOut, patch.out_frame);
        const range = model.sourceSpanToTimelineRange(this.state, index, patch.in_frame, patch.out_frame);
        if (range && sOut > sIn) {
          const spanFrames = sOut - sIn;
          const bar = el('div', 'h3ct-patch-bar');
          bar.style.left = percent(range.startOffset / visible);
          bar.style.width = percent((range.endOffset - range.startOffset) / visible);
          if (patch.kind !== 'audio_patch') {
            const fadeIn = patch.fade_in ?? 0;
            const fadeOut = patch.fade_out ?? 0;
            for (const [edge, value] of [['in', fadeIn], ['out', fadeOut]]) {
              const boxId = box.id;
              const patchId = patch.id;
              const handle = el('div', `h3ct-fade-handle ${edge}`);
              handle.dataset.fadeEdge = edge;
              handle.dataset.box = boxId;
              handle.dataset.patch = patchId;
              handle.dataset.fadeFrames = String(value);
              handle.title = `Fade ${edge === 'in' ? 'In' : 'Out'}: ${value}f — drag or use Arrow keys to adjust (0–${model.MAX_PATCH_FADE}f)`;
              if (value > 0) handle.style.width = percent(Math.min(0.45, value / spanFrames));
              handle.addEventListener('pointerdown', (event) => this.patchFadeStart(event, handle, bar));
              attachAccessibleSlider(handle, {
                handleKey: `patch-fade-${boxId}-${patchId}-${edge}`,
                label: `Patch ${patchId} fade ${edge}`,
                hintKind: 'fade',
                isDisabled: () => this.readOnly.length > 0,
                getMin: () => 0,
                getMax: () => model.MAX_PATCH_FADE,
                getValue: () => {
                  const curBox = this.state.boxes.find((b) => b.id === boxId);
                  const curPatch = (curBox?.patches ?? []).find((p) => p.id === patchId);
                  return edge === 'in' ? (curPatch?.fade_in ?? 0) : (curPatch?.fade_out ?? 0);
                },
                step: 1,
                coarseStep: 4,
                formatValue: (v) => `Fade ${edge} ${formatFrameTime(v, model.FPS)}`,
                onChange: (next) => this.updatePatch(boxId, patchId, edge === 'in' ? { fade_in: next } : { fade_out: next }),
              });
              bar.append(handle);
            }
          }
          row.append(bar);
        }

        const meta = el('div', 'h3ct-patch-meta');
        const badge = el('span', 'h3ct-patch-badge');
        badge.append(icon(this.patchIconName(patch)), this.patchLaneLabel(patch));
        const doneMark = pStatus?.status === 'done' ? ' ✓' : '';
        const secStart = (patch.in_frame / model.FPS).toFixed(1);
        const secEnd = (patch.out_frame / model.FPS).toFixed(1);
        const rangeText = el('span', 'h3ct-patch-range', `${secStart}s–${secEnd}s · f${patch.in_frame}–f${patch.out_frame}${doneMark}`);
        meta.append(badge, rangeText);
        if (isStale) {
          const staleBadge = el('span', 'h3ct-stale-badge', 'Stale');
          staleBadge.title = 'Base take changed since this edit was rendered; auto-bypassed until re-rendered';
          meta.append(staleBadge);
        }
        const bypassBtn = button(
          '',
          '',
          () => this.togglePatchBypass(row.dataset.box, row.dataset.patch),
          'h3ct-patch-bypass',
        );
        decorateIcon(bypassBtn, patch.bypass ? 'eyeOff' : 'eye', patch.bypass ? 'Re-enable edit' : 'Bypass edit');
        bypassBtn.title = patch.bypass ? 'Re-enable edit (A/B compare)' : 'Bypass edit (A/B compare)';
        bypassBtn.setAttribute('aria-label', `Bypass patch ${patch.id}`);
        bypassBtn.setAttribute('aria-pressed', String(!!patch.bypass));
        bypassBtn.disabled = this.readOnly.length > 0;
        bypassBtn.addEventListener('click', (event) => event.stopPropagation());
        meta.append(bypassBtn);
        row.append(meta);
        rows.append(row);
      }
    }

    const addTakeBtn = button(
      '',
      '',
      () => {
        this.setTab('takes');
        this.inspectClip();
      },
      'h3ct-add-take',
    );
    decorateIcon(addTakeBtn, 'takes', '+ Layer take', { text: true });
    addTakeBtn.title = 'Open Clip Takes to layer a saved take over this clip without re-rendering';
    addTakeBtn.disabled = this.readOnly.length > 0;

    const elig = this.flattenEligibilityOf(index);
    const flattenTitle = elig.blocked
      ? elig.reason
      : elig.mode === 'instant'
        ? FLATTEN_COPY.instantTooltip(index + 1, elig.reason)
        : FLATTEN_COPY.gpuTooltip(index + 1, elig.reason);
    const flattening = Boolean(this.flattening);
    const flattenBtn = button(
      FLATTEN_COPY.buttonLabelFor(elig.mode, { flattening }),
      flattenTitle,
      () => this.flattenClip(this.selected),
      'h3ct-flatten-btn',
    );
    flattenBtn.dataset.flattenMode = elig.mode;
    if (elig.blocked) flattenBtn.dataset.flattenBlocked = 'true';
    flattenBtn.disabled = this.readOnly.length > 0 || this.queuing || flattening || Boolean(elig.blocked);
    if (flattening) flattenBtn.setAttribute('aria-busy', 'true');

    if (isTray) {
      if (hasLayers) {
        const layerFoot = el('div', 'h3ct-stack-add');
        const blocked = this.addVideoBlocked(index);
        const add = button('+ Video', blocked || `Add a video to clip ${index + 1}`, () => this.addVideo(), 'h3ct-add-video');
        add.disabled = !!blocked || this.readOnly.length > 0;
        layerFoot.append(add, el('small', null, `copies clip ${index + 1}'s prompt and seed`));
        rows.append(layerFoot);
      }
      const header = el('div', 'h3ct-stack-header');
      const info = el('div', 'h3ct-stack-header-info');
      info.append(
        icon('layers'),
        el('strong', 'h3ct-stack-heading-title', `Edits on Clip ${index + 1}`),
        el('span', 'h3ct-stack-duration', `${model.seconds(visible)} s · ${visible}f`),
        el('span', 'h3ct-stack-scope', `Layered edits for Clip ${index + 1} only`),
      );
      const collapseBtn = button(
        '',
        '',
        () => {
          this.stackCollapsed = !this.stackCollapsed;
          this.renderStack(this.span ?? this.defaultSpan());
          this.placePlayhead();
        },
        'h3ct-stack-collapse',
      );
      decorateIcon(collapseBtn, collapsed ? 'expand' : 'collapse', collapsed ? 'Expand clip edits' : 'Collapse clip edits');
      collapseBtn.setAttribute('aria-expanded', String(!collapsed));
      const actions = el('div', 'h3ct-stack-header-actions');
      actions.append(addTakeBtn, flattenBtn, collapseBtn);
      header.append(info, actions);
      preserveHandleFocus(this.stackEl, () => {
        replaceChanged(this.stackEl, [header, rows], (node) => node.dataset?.stackKey ?? node.className);
      });
      this.stackRows = this.stackEl.lastChild;
      return;
    }

    const foot = el('div', 'h3ct-stack-add');
    if (hasLayers) {
      const blocked = this.addVideoBlocked(index);
      const add = button('+ Video', blocked || `Add a video to clip ${index + 1}`, () => this.addVideo(), 'h3ct-add-video');
      add.disabled = !!blocked || this.readOnly.length > 0;
      foot.append(add, el('small', null, `copies clip ${index + 1}'s prompt and seed`));
    }
    foot.append(addTakeBtn, flattenBtn);
    rows.append(foot);

    const title = `Clip ${index + 1} videos`;
    preserveHandleFocus(this.stackEl, () => {
      replaceChanged(this.stackEl, [el('div', 'h3ct-stack-title', title), rows],
        (node) => node.dataset?.stackKey ?? node.className);
    });
    this.stackRows = this.stackEl.lastChild;
  }

  patchFadeStart(event, handle, bar) {
    if (event.button !== 0 || this.readOnly.length) return;
    event.preventDefault();
    event.stopPropagation();
    const liveHandle = event.currentTarget || handle;
    const liveBar = liveHandle?.parentElement || bar;
    const boxId = liveHandle.dataset.box;
    const patchId = liveHandle.dataset.patch;
    const edge = liveHandle.dataset.fadeEdge;
    const idx = this.state.boxes.findIndex((b) => b.id === boxId);
    const box = idx >= 0 ? this.state.boxes[idx] : null;
    const patch = box ? (box.patches ?? []).find((p) => p.id === patchId) : null;
    if (!patch) return;
    const rendered = model.renderedFrames(this.state, idx);
    const tIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
    const tOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
    const sIn = Math.max(tIn, patch.in_frame);
    const sOut = Math.min(tOut, patch.out_frame);
    const spanFrames = Math.max(1, sOut - sIn);
    const initVal = edge === 'in' ? (patch.fade_in ?? 0) : (patch.fade_out ?? 0);
    const rect = liveBar.getBoundingClientRect();
    const pxPerFrame = (rect.width || 1) / spanFrames;
    const originX = event.clientX;
    let nextVal = initVal;
    this.capture(event, (move) => {
      const deltaPx = edge === 'in' ? (move.clientX - originX) : (originX - move.clientX);
      const deltaFrames = Math.round(deltaPx / Math.max(0.01, pxPerFrame));
      nextVal = Math.max(0, Math.min(model.MAX_PATCH_FADE, initVal + deltaFrames));
      liveHandle.dataset.fadeFrames = String(nextVal);
      if (nextVal > 0) liveHandle.style.width = percent(Math.min(0.45, nextVal / spanFrames));
      else liveHandle.style.width = '';
    }, () => {
      if (nextVal !== initVal) {
        this.updatePatch(boxId, patchId, edge === 'in' ? { fade_in: nextVal } : { fade_out: nextVal });
      }
    }, this.stackEl, () => {
      liveHandle.dataset.fadeFrames = String(initVal);
      if (initVal > 0) liveHandle.style.width = percent(Math.min(0.45, initVal / spanFrames));
      else liveHandle.style.width = '';
    });
  }

  edgeTile(layer, video, kind, images = this.host.connected().images) {
    const name = kind === 'first' ? 'First' : 'Last';
    const tile = button('', `${video.label} ${name}`, () => {}, `h3ct-still h3ct-edge ${kind}`);
    this.fillStill(tile, layer, {kind}, `${video.label} · ${name}`, images);
    return tile;
  }

  swapHandle(box, cut, number, tIn = 0, widthFrames = box.frames, offsetFrames = null) {
    const handle = el('div', 'h3ct-swap');
    handle.dataset.cut = String(number);
    const offset = Number.isFinite(offsetFrames) ? offsetFrames : (cut.at - tIn);
    handle.style.left = percent(offset / Math.max(1, widthFrames));
    handle.title = 'Drag to move the swap; it snaps to beats like clip edges (Shift drags freely)';
    handle.append(el('span', 'h3ct-swap-chip', `${cut.at} · fade ${box.switch.fade}`));
    handle.addEventListener('pointerdown', (event) => this.swapStart(event, number));
    return handle;
  }

  // Drags swap `cut` of the selected clip; it snaps to a beat within the reach clip edges use.
  swapStart(event, cut) {
    if (event.button !== 0 || this.readOnly.length) return;
    event.preventDefault();
    event.stopPropagation();
    const index = this.selected, box = this.state.boxes[index];
    const rendered = model.renderedFrames(this.state, index);
    const tIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
    const tOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
    const isRetimed = model.isClipRetimed(box);
    const widthFrames = isRetimed
      ? Math.max(1, model.visibleFrames(this.state, index))
      : ((tIn === 0 && tOut === rendered) ? box.frames : Math.max(1, tOut - tIn));
    const rect = this.stackRows.getBoundingClientRect();
    const perPixel = widthFrames / (rect.width || 1);
    const start = tracks.startFrame(this.state, box.id, (item, i) => model.visibleFrames(this.state, i));
    this.capture(event, (move) => {
      let frame;
      if (isRetimed) {
        let visOffset = (move.clientX - rect.left) * perPixel;
        const beat = !isSnapBypass(move) ? this.nearestBeat(start + visOffset, 12 * perPixel) : null;
        if (beat != null) visOffset = beat - start;
        frame = model.timelineOffsetToSourceFrame(this.state, index, visOffset);
      } else {
        frame = tIn + (move.clientX - rect.left) * perPixel;
        const beat = !isSnapBypass(move) ? this.nearestBeat(start + (frame - tIn), 12 * perPixel) : null;
        if (beat != null) frame = tIn + (beat - start);
      }
      const before = box.switch.cuts[cut].at;
      videoLayers.setSwap(this.state, index, cut, frame);
      if (box.switch.cuts[cut].at !== before) this.renderTrack();
    }, () => this.commit(), this.stackEl);
  }

  // Why clip `index` can't take another video, or ''.
  addVideoBlocked(index) {
    const box = this.state.boxes[index];
    if (!box) return 'Select a clip first.';
    if ((box.layers?.length ?? 0) >= videoLayers.MAX_VIDEOS - 1) return `A clip holds at most ${videoLayers.MAX_VIDEOS} videos.`;
    const boxes = [...this.state.boxes];
    boxes[index] = {
      ...box,
      layers: box.layers ? box.layers.map((layer) => ({...layer})) : undefined,
      switch: box.switch ? structuredClone(box.switch) : undefined,
    };
    const trial = {...this.state, boxes};
    videoLayers.addVideo(trial, index);
    return videoLayers.clampSwitch(trial, index) ? '' : 'This clip is too short for another swap with this fade.';
  }

  // Adds a video to the selected clip. A Continue clip after it becomes a Cut and can be undone in one step.
  addVideo() {
    const index = this.selected;
    if (this.addVideoBlocked(index) || this.readOnly.length) return;
    const follower = tracks.followingIndex(this.state, index, (_, i) => model.visibleFrames(this.state, i));
    const switchedContinue = follower !== null && Boolean(videoLayers.continueAfterStack(this.state, index, true));
    this.host.undoStep?.();
    if (switchedContinue) this.state.boxes[follower].cut = true;
    delete this.state.boxes[index].loop_to_start;
    this.picked = videoLayers.addVideo(this.state, index);
    this.commit();
    this.host.undoStep?.();
    if (switchedContinue) {
      this.host.showUndoToast?.(`Added video to clip ${index + 1} and switched clip ${follower + 1} to Cut`);
    }
  }

  // Off keeps only the main video; the removed videos' prompts come back with Undo.
  toggleVideos(on) {
    if (on) return this.addVideo();
    if (this.readOnly.length) return;
    const box = this.box(), others = box?.layers ?? [];
    if (!others.length) return;
    const count = others.length;
    const clipNum = this.selected + 1;
    this.host.undoStep?.();
    for (const layer of [...others]) videoLayers.removeVideo(this.state, this.selected, layer.id);
    this.picked = null;
    this.commit();
    this.host.undoStep?.();
    this.host.showUndoToast?.(`Removed ${count === 1 ? '1 other video' : `${count} other videos`} from clip ${clipNum}`);
  }

  // Off clears both frames, kept until the switch comes back on; on with nothing kept shows the empty pickers.
  // When Last is disabled by a continuous follower, never clear or overwrite preserved video.last.
  toggleFrames(on) {
    const video = this.video(), key = `frames:${video.id}`;
    const lastDisabled = !this.pickedLayer() && model.isLastFrameDisabled(this.state, this.selected);
    this.pins.set(key, on);
    if (on) {
      const kept = this.stash.get(key);
      this.stash.delete(key);
      if (!kept) return this.renderPanel();
      if (lastDisabled) {
        if (Object.hasOwn(kept, 'first')) video.first = kept.first;
      } else {
        Object.assign(video, kept);
      }
    } else {
      const entry = lastDisabled
        ? (video.first ? {first: video.first} : null)
        : ((video.first || video.last) ? {first: video.first ?? '', last: video.last ?? ''} : null);
      if (entry) this.stash.set(key, entry);
      video.first = '';
      if (!lastDisabled) video.last = '';
    }
    this.commit();
  }

  setLoopToStart(on, index = this.selected) {
    if (this.readOnly.length) return false;
    const next = !!on;
    let targetIndex = index;
    let box = this.state.boxes[targetIndex];
    if (!next && !box?.loop_to_start) {
      const last = model.lastClipIndex(this.state);
      if (last !== null && this.state.boxes[last]?.loop_to_start) {
        targetIndex = last;
        box = this.state.boxes[last];
      }
    }
    if (!box) return false;
    if (!this.guardTrackLock(box)) return false;
    if (next) {
      if (!model.isLastClip(this.state, targetIndex)) return false;
      if (model.loopDisallowedReason(this.state, targetIndex)) return false;
      if (box.loop_to_start === true) return false;
      this.host.undoStep?.();
      box.loop_to_start = true;
      model.clearNonLastLoop(this.state);
      this.commit();
      this.host.undoStep?.();
    } else {
      if (!box.loop_to_start) return false;
      this.host.undoStep?.();
      delete box.loop_to_start;
      this.commit();
      this.host.undoStep?.();
    }
    const targetNode = this.trackEl ?? this.root;
    targetNode?.dispatchEvent(new CustomEvent('h3c-loop-mode-changed', {
      bubbles: true,
      detail: { enabled: model.isLoopEnabled(this.state), boxId: box.id },
    }));
    return true;
  }

  continuityWeights() {
    return typeof this.host?.continuityWeights === 'function' ? this.host.continuityWeights() : null;
  }

  _refreshLoraInspectors() {
    if (this._destroyed) return;
    this.renderClipLorasSection();
    this.chain?.render?.();
    if (this.selectedIds?.size > 1) this.bulkInspector?.render();
  }

  ensureLorasLoaded({ force = false } = {}) {
    if (this._destroyed) return Promise.resolve(null);
    if (this.loraChoices !== null) return Promise.resolve(this.loraChoices);
    if (this._loraLoadPromise) return this._loraLoadPromise;
    if (!force && this._loraLoadFailed) return Promise.resolve(null);
    if (typeof this.host?.listLoras !== 'function') return Promise.resolve([]);
    this.loraLoading = true;
    this._loraLoadFailed = false;
    this.loraError = '';
    const loadPromise = new Promise((resolve) => {
      resolve(this.host.listLoras());
    })
      .then((list) => {
        if (this._destroyed) {
          this.loraLoading = false;
          this._loraLoadPromise = null;
          return null;
        }
        this.loraChoices = Array.isArray(list) ? list.filter((item) => typeof item === 'string' && item) : [];
        this.loraLoading = false;
        this._loraLoadFailed = false;
        this._loraLoadPromise = null;
        let seeded = false;
        if (
          this._loraOpenForBox
          && this.loraChoices.length
          && !this.readOnly.length
          && !(this.selectedIds?.size > 1)
          && this.state.boxes[this.selected]?.id === this._loraOpenForBox
        ) {
          const openBox = this.state.boxes[this.selected];
          if (openBox && (!Array.isArray(openBox.lora_overrides) || !openBox.lora_overrides.length)) {
            openBox.lora_overrides = [{ name: this.loraChoices[0], strength_model: 1.0, enabled: true }];
            seeded = true;
          }
          this._loraOpenForBox = null;
        }
        if (seeded) this.commit();
        else this._refreshLoraInspectors();
        return this.loraChoices;
      })
      .catch((error) => {
        if (this._destroyed) {
          this.loraLoading = false;
          this._loraLoadPromise = null;
          return null;
        }
        this.loraLoading = false;
        this._loraLoadFailed = true;
        this._loraLoadPromise = null;
        this.loraError = error?.message || 'Could not load installed LoRAs.';
        this._refreshLoraInspectors();
        return null;
      });
    this._loraLoadPromise = loadPromise;
    return loadPromise;
  }

  setClipLorasEnabled(on, index = this.selected) {
    if (this.readOnly.length) return false;
    const box = this.state.boxes[index];
    if (!box) return false;
    if (!this.guardTrackLock(box)) return false;
    if (on) {
      this.ensureLorasLoaded({ force: true });
      if (!Array.isArray(box.lora_overrides) || !box.lora_overrides.length) {
        const firstChoice = this.loraChoices?.[0] ?? '';
        box.lora_overrides = firstChoice ? [{ name: firstChoice, strength_model: 1.0, enabled: true }] : [];
        this._loraOpenForBox = firstChoice ? null : box.id;
      }
    } else {
      if (this._loraOpenForBox === box.id) this._loraOpenForBox = null;
      delete box.lora_overrides;
    }
    this.commit();
    return true;
  }

  async addClipLoraOverride(preferredName = null) {
    if (this._destroyed || this.readOnly.length) return;
    let box = this.state.boxes[this.selected];
    if (!box) return;
    if (!this.guardTrackLock(box)) return;
    if (this.loraChoices === null && typeof this.host?.listLoras === 'function') {
      const targetBoxId = box.id;
      const hadOverrides = Array.isArray(box.lora_overrides) && box.lora_overrides.length > 0;
      const loadPromise = this.ensureLorasLoaded({ force: true });
      this.renderClipLorasSection();
      await loadPromise;
      if (this._destroyed || this.readOnly.length || (this.selectedIds?.size > 1)) return;
      box = this.state.boxes[this.selected];
      if (!box || box.id !== targetBoxId) return;
      if (!this.guardTrackLock(box)) return;
      if (this.loraChoices === null) return;
      if (!hadOverrides && Array.isArray(box.lora_overrides) && box.lora_overrides.length > 0) return;
    }
    const choices = this.loraChoices ?? [];
    const overrides = Array.isArray(box.lora_overrides) ? box.lora_overrides : [];
    const picked = preferredName
      ? findMatchingLoraChoice(choices, preferredName)
      : pickNextLoraName(choices, overrides);
    if (!picked) {
      this.loraError = preferredName
        ? `LoRA not found in models/loras: ${preferredName}.`
        : 'No installed LoRAs found in models/loras.';
      this.renderClipLorasSection();
      return;
    }
    if (preferredName && hasLoraOverride(overrides, picked)) {
      this.loraError = '';
      this.renderClipLorasSection();
      return;
    }
    this.loraError = '';
    if (!Array.isArray(box.lora_overrides)) box.lora_overrides = [];
    box.lora_overrides.push({ name: picked, strength_model: 1.0, enabled: true });
    if (this._loraOpenForBox === box.id) this._loraOpenForBox = null;
    this.commit();
  }

  wireClipLoraRouterFromUi() {
    if (this.readOnly.length || typeof this.host?.wireClipLoraRouter !== 'function') return;
    const result = this.host.wireClipLoraRouter();
    if (result?.fallback && result?.message) {
      this.loraRouterNotice = result.message;
    } else if (result && result.ok === false && result.message) {
      this.loraError = result.message;
    } else {
      this.loraRouterNotice = '';
      this.loraError = '';
    }
    this._refreshLoraInspectors();
  }

  _acquireLoraRow(index) {
    while (this._loraRowPool.length <= index) {
      const item = {
        box: null,
        entry: null,
        index: -1,
        optSig: null,
        row: el('div', 'h3ct-lora-row'),
        toggle: el('input', 'h3ct-lora-toggle'),
        select: el('select', 'h3ct-lora-select'),
        smWrap: el('label', 'h3ct-lora-field'),
        smLabel: el('span', 'h3ct-lora-field-label', 'Model'),
        smInput: el('input', 'h3ct-lora-strength'),
        scWrap: el('label', 'h3ct-lora-field'),
        scLabel: el('span', 'h3ct-lora-field-label', 'CLIP'),
        scInput: el('input', 'h3ct-lora-strength'),
        weightBadge: el('span', 'h3ct-lora-weight-badge'),
        removeBtn: null,
      };
      item.weightBadge.hidden = true;
      item.toggle.type = 'checkbox';
      item.toggle.title = 'Enable or disable this LoRA override for this clip';
      item.toggle.addEventListener('change', () => {
        if (this.readOnly.length || !item.entry || !this.guardTrackLock(item.box)) return;
        item.entry.enabled = item.toggle.checked;
        this.commit();
      });

      item.select.addEventListener('change', () => {
        if (this.readOnly.length || !item.entry || !this.guardTrackLock(item.box)) return;
        item.entry.name = item.select.value;
        this.commit();
      });

      item.smInput.type = 'number';
      item.smInput.step = '0.05';
      item.smInput.min = '-5';
      item.smInput.max = '5';
      item.smInput.title = 'Model strength';
      item.smInput.addEventListener('change', () => {
        if (this.readOnly.length || !item.entry || !this.guardTrackLock(item.box)) return;
        const val = Number(item.smInput.value);
        if (!Number.isFinite(val)) return;
        item.entry.strength_model = val;
        this.commit();
      });
      item.smWrap.append(item.smLabel, item.smInput);

      item.scInput.type = 'number';
      item.scInput.step = '0.05';
      item.scInput.min = '-5';
      item.scInput.max = '5';
      item.scInput.placeholder = 'Optional';
      item.scInput.title = 'Optional CLIP strength — patches H3C_Timeline positive prompt encoding (leave blank for model-only; upstream negative conditioning is unaffected)';
      item.scWrap.title = item.scInput.title;
      item.scInput.addEventListener('change', () => {
        if (this.readOnly.length || !item.entry || !this.guardTrackLock(item.box)) return;
        if (item.scInput.value.trim() === '') {
          delete item.entry.strength_clip;
        } else {
          const val = Number(item.scInput.value);
          if (!Number.isFinite(val)) return;
          item.entry.strength_clip = val;
        }
        this.commit();
      });
      item.scWrap.append(item.scLabel, item.scInput);

      item.removeBtn = button('Remove', 'Remove LoRA', () => {
        if (this.readOnly.length || !item.box || !Array.isArray(item.box.lora_overrides) || !this.guardTrackLock(item.box)) return;
        item.box.lora_overrides.splice(item.index, 1);
        if (!item.box.lora_overrides.length) {
          delete item.box.lora_overrides;
          if (this._loraOpenForBox === item.box.id) this._loraOpenForBox = null;
        }
        this.commit();
      });

      item.row.append(item.toggle, item.select, item.weightBadge, item.smWrap, item.scWrap, item.removeBtn);
      this._loraRowPool.push(item);
    }
    return this._loraRowPool[index];
  }

  renderClipLorasSection(layer = null) {
    if (!this.loraSection) return;
    const box = this.state.boxes[this.selected];
    const show = Boolean(box) && !layer && box.imported !== true && !box.freeze;
    this.loraSection.hidden = !show;
    if (!show) {
      this._loraCatalog?.close?.();
      return;
    }
    const trackLocked = tracks.isBoxOnLockedTrack(this.state, box);
    const locked = this.readOnly.length > 0 || trackLocked;
    const overrides = Array.isArray(box.lora_overrides) ? box.lora_overrides : [];
    const on = overrides.length > 0 || this._loraOpenForBox === box.id;
    const activeCount = overrides.filter((item) => item?.enabled !== false && item?.name).length;
    this.loraSection.set(on, {
      disabled: locked,
      state: activeCount ? `${activeCount} active` : (on ? 'None' : ''),
      title: trackLocked ? tracks.trackLockedMessage(this.state, box.track) : 'Apply per-clip LoRA overrides from models/loras.',
    });
    if (!on) {
      this._loraCatalog?.close?.();
      syncChildren(this.loraBody, []);
      return;
    }
    this.ensureLorasLoaded();

    const bodyChildren = [];
    if (this.loraError) {
      setText(this._loraErrorEl, this.loraError);
      bodyChildren.push(this._loraErrorEl);
    }

    const choices = this.loraChoices ?? [];
    const choicesLoaded = Array.isArray(this.loraChoices) && !this.loraLoading;
    const weights = this.continuityWeights();
    const normalizedChoices = buildLoraChoiceSet(choices);
    const missingNames = [];
    const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
    for (let i = 0; i < overrides.length; i++) {
      const entry = overrides[i];
      const item = this._acquireLoraRow(i);
      item.box = box;
      item.entry = entry;
      item.index = i;

      item.toggle.checked = entry.enabled !== false;
      item.toggle.disabled = locked;
      item.toggle.setAttribute('aria-label', `Enable LoRA ${i + 1}`);

      item.select.disabled = locked;
      item.select.setAttribute('aria-label', `LoRA ${i + 1}`);
      const resolved = resolveLoraOptions(entry.name, choices, {
        loading: this.loraLoading,
        loaded: choicesLoaded,
        normalizedChoices,
      });
      if (resolved.isMissing && !missingNames.includes(entry.name)) missingNames.push(entry.name);
      item.row.classList.toggle('is-missing', resolved.isMissing);
      item.select.classList.toggle('is-missing', resolved.isMissing);
      item.optSig = syncLoraSelectOptions(item.select, item.optSig, resolved);

      const matchedWeight = findContinuityWeight(weights, entry.name, { kind: 'dit_lora' });
      const badgeInfo = describeContinuityLoraBadge(matchedWeight, { isMissingFromLoras: resolved.isMissing });
      if (badgeInfo) {
        item.weightBadge.hidden = false;
        const badgeClass = `h3ct-lora-weight-badge is-${badgeInfo.tone}`;
        if (item.weightBadge.className !== badgeClass) item.weightBadge.className = badgeClass;
        setText(item.weightBadge, badgeInfo.label);
        if (item.weightBadge.title !== badgeInfo.title) item.weightBadge.title = badgeInfo.title;
      } else {
        item.weightBadge.hidden = true;
      }

      const desiredSm = String(entry.strength_model ?? 1.0);
      item.smInput.disabled = locked;
      item.smInput.setAttribute('aria-label', `Model strength ${i + 1}`);
      if (activeEl !== item.smInput && item.smInput.value !== desiredSm) item.smInput.value = desiredSm;

      const desiredSc = entry.strength_clip != null ? String(entry.strength_clip) : '';
      item.scInput.disabled = locked;
      item.scInput.setAttribute('aria-label', `CLIP strength ${i + 1}`);
      if (activeEl !== item.scInput && item.scInput.value !== desiredSc) item.scInput.value = desiredSc;

      item.removeBtn.disabled = locked;
      item.removeBtn.title = `Remove LoRA ${i + 1}`;

      bodyChildren.push(item.row);
    }

    if (missingNames.length) {
      setText(this._loraMissingEl, formatMissingLorasMessage(missingNames));
      bodyChildren.push(this._loraMissingEl);
    }

    this._loraAddBtn.disabled = locked || this.loraLoading;
    if (this.loraLoading) this._loraAddBtn.setAttribute('aria-busy', 'true');
    else this._loraAddBtn.removeAttribute('aria-busy');
    bodyChildren.push(this._loraAddWrap);

    const hasCatalog = this._loraCatalog.update({
      weights,
      installedLoras: normalizedChoices,
      choicesLoaded,
      disabled: locked,
    });
    if (hasCatalog) {
      bodyChildren.push(this._loraCatalogEl);
    }

    const hasRouter = typeof this.host?.hasClipLoraRouter === 'function' ? Boolean(this.host.hasClipLoraRouter()) : null;
    if (hasRouter === true) this.loraRouterNotice = '';
    const routerNodes = this._loraRouterBanner.update({
      hasRouter,
      canWire: typeof this.host?.wireClipLoraRouter === 'function',
      disabled: locked,
      routerNotice: this.loraRouterNotice,
    });
    bodyChildren.push(...routerNodes);

    syncChildren(this.loraBody, bodyChildren);
  }

  renderLoopSection(cache = null) {
    if (!this.loopSection) return;
    const box = this.box();
    const layer = this.pickedLayer();
    const renderIndex = cache?.renderIndex ?? null;
    const trackIndex = renderIndex?.trackIndex ?? null;
    const show = Boolean(box && !layer && model.isLastClip(this.state, this.selected, trackIndex));
    this.loopSection.hidden = !show;
    if (!show) {
      if (this.loopBody.firstChild) this.loopBody.replaceChildren();
      return;
    }
    const images = cache?.connected?.images ?? this.host.connected?.().images ?? [];
    const info = resolveLoopTargetInfo(this.state, {
      status: this.status,
      images,
      context: this.host.context(),
      trackIndex,
      boxIndex: this.selected,
    });
    const trackLocked = tracks.isBoxOnLockedTrack(this.state, box);
    const locked = this.readOnly.length > 0 || trackLocked;
    const on = box.loop_to_start === true;
    const disallowed = info?.disallowed || '';
    const disabled = locked || (!on && Boolean(disallowed));
    const title = trackLocked
      ? tracks.trackLockedMessage(this.state, box.track)
      : (disallowed
        || (on
          ? 'Turn off Loop to start (your saved Last frame is restored).'
          : `Link Clip ${this.selected + 1}’s final frame to Clip ${info?.clipNumber ?? 1}’s opening frame for a seamless loop.`));
    this.loopSection.set(on, {
      disabled,
      state: info?.headerState ?? (on ? 'On' : 'Off'),
      title,
    });
    this.loopBody.replaceChildren();
    if (disallowed) {
      this.loopBody.append(el('p', 'h3ct-hint problem', disallowed));
      if (on && !locked) {
        this.loopBody.append(button('Turn off Loop to start', 'Clear Loop to start on this clip', () => this.setLoopToStart(false)));
      }
      return;
    }
    if (!on) {
      this.loopBody.append(el('p', 'h3ct-hint',
        `Turns Clip ${this.selected + 1}’s final frame into Clip ${info.clipNumber}’s opening frame and trims the duplicate closing frame on full-video export for a seamless loop.`));
      if (info.singleClip) {
        this.loopBody.append(el('p', 'h3ct-hint', 'Single-clip loop requires an authored First frame and at least 2 frames.'));
      }
      return;
    }
    const card = el('div', `h3ct-loop-card${info.stale ? ' stale' : (!info.ready || info.tailTrimmed) ? ' warn' : ''}`);
    const thumbUrl = info.previewUrl || (info.file ? this.host.viewUrl(info.file) : '');
    if (thumbUrl) {
      const thumbBtn = el('button', 'h3ct-loop-thumb');
      thumbBtn.type = 'button';
      thumbBtn.setAttribute('aria-label', `Preview Clip ${info.clipNumber} First frame`);
      thumbBtn.title = `Preview ${info.sourceLabel}`;
      const img = el('img');
      img.src = thumbUrl;
      img.alt = `Clip ${info.clipNumber} · First frame`;
      img.draggable = false;
      thumbBtn.append(img);
      thumbBtn.addEventListener('click', (event) => {
        event.preventDefault();
        this.frameImages.previewImage(info.file, `Clip ${info.clipNumber} · First frame`, thumbBtn, info.previewUrl);
      });
      card.append(thumbBtn);
    } else {
      const empty = el('div', 'h3ct-loop-thumb-empty');
      empty.append(icon('loop'));
      card.append(empty);
    }
    const meta = el('div', 'h3ct-loop-meta');
    const statusCls = info.stale ? 'stale' : !info.ready ? 'warn' : 'ready';
    const statusHeadline = info.stale
      ? `Clip ${info.clipNumber} opening frame changed`
      : !info.ready
        ? `Needs Clip ${info.clipNumber} opening frame`
        : info.sourceLabel;
    meta.append(el('span', `h3ct-loop-status ${statusCls}`, statusHeadline));
    const subtext = info.stale
      ? `Re-render Clip ${this.selected + 1} so its closing motion matches Clip ${info.clipNumber}’s updated frame 0.`
      : !info.ready
        ? (info.reason || `Render Clip ${info.clipNumber} or set its First frame.`)
        : info.singleClip
          ? `Single-clip loop: closes back into Clip ${info.clipNumber}’s authored First frame. Duplicate closing frame is trimmed on full-video export.`
          : `Clip ${this.selected + 1} closes into Clip ${info.clipNumber}’s opening frame. Duplicate closing frame is trimmed on full-video export.`;
    meta.append(el('span', 'h3ct-hint', subtext));
    card.append(meta);
    this.loopBody.append(card);
    if (info.tailTrimmed) {
      this.loopBody.append(el('p', 'h3ct-hint problem',
        `Right trim is active on Clip ${this.selected + 1}, so the 1-frame loop seam trim is paused until the tail trim is cleared.`));
    }
    if (info.hasPreservedLast) {
      this.loopBody.append(el('p', 'h3ct-hint',
        `Your saved Last frame for Clip ${this.selected + 1} is preserved and will reactivate if Loop to start is turned off.`));
    }
    const actions = el('div', 'h3ct-row h3ct-loop-actions');
    actions.append(button(`Edit Clip ${info.clipNumber} · First frame →`, `Open Clip ${info.clipNumber} First frame in Shots`, () => {
      this.openStillTarget(info.firstBoxId, {kind: 'first'});
    }));
    if (info.stale) {
      const regen = button(`Regenerate clip ${this.selected + 1}`, `Re-render clip ${this.selected + 1} with the updated opening frame`, () => {
        this.rerenderFromClip(this.selected);
      }, 'h3ct-primary');
      regen.disabled = locked || this.queuing || this.host.hasVideo?.() === false;
      actions.append(regen);
    }
    this.loopBody.append(actions);
  }

  setFlfRefmods(on) {
    const box = this.box();
    if (!box || this.readOnly.length || !this.guardTrackLock(box)) return;
    const next = !!on;
    if (!!box.flf_refmods === next) return;
    this.host.undoStep?.();
    if (next) {
      box.flf_refmods = true;
      adoptEndpointGuides(this.state, this.selected, this.host.context());
    } else {
      delete box.flf_refmods;
    }
    this.commit();
    this.host.undoStep?.();
  }

  // On adds an In-Place Replace (0s), FLF2VA Insert, or Latent Insert bridge when available; off removes it.
  toggleBridge(on) {
    if (!this.guardTrackLock(this.box())) return;
    if (!on) model.removeBridge(this.state, this.selected);
    else {
      const mode = !this.bridges.blocked('edit') ? 'edit'
        : !this.bridges.blocked('flf2va') ? 'flf2va'
        : !this.bridges.blocked('insert') ? 'insert'
        : !this.bridges.unavailable() && !this.bridges.blocked('replace') ? 'replace' : null;
      if (!mode) return;
      model.insertBridge(this.state, this.selected, mode);
    }
    this.commit();
  }

  renderBridgeSwitch() {
    const box = this.box(), index = this.selected, fresh = index > 0 && !!box?.cut;
    this.bridgeDetails.hidden = !fresh;
    if (!fresh) return;
    const bridge = model.bridgeOf(this.state, index);
    const edit = this.bridges.blocked('edit');
    const flf = this.bridges.blocked('flf2va');
    const insert = this.bridges.blocked('insert');
    const replace = this.bridges.unavailable() || this.bridges.blocked('replace');
    const why = bridge ? '' : (edit && flf && insert && replace ? edit : '');
    const trackLocked = tracks.isBoxOnLockedTrack(this.state, box);
    const lockWhy = trackLocked ? tracks.trackLockedMessage(this.state, box.track) : '';
    let stateText = why;
    if (bridge) {
      if (bridge.bypass === true) stateText = 'Bypassed';
      else if (model.isEditBridge(bridge)) stateText = `${bridge.left + bridge.right}f replaced (0s)`;
      else if (model.isFlf2vaBridge(bridge)) stateText = BRIDGE_COPY.flfInsertedState(bridge.frames);
      else if (model.isReplacement(bridge)) stateText = 'Replacing around the cut';
      else stateText = `${bridge.frames} frames inserted`;
    }
    this.bridgeDetails.set(!!bridge, {disabled: this.readOnly.length > 0 || trackLocked || !!why, title: lockWhy || why, state: stateText});
    this.renderCutTransitionSwitch();
  }

  toggleCutTransition(on) {
    if (!this.guardTrackLock(this.box())) return;
    if (!on) model.removeCutTransition(this.state, this.selected);
    else model.setCutTransition(this.state, this.selected, { type: 'cross_dissolve', frames: 12 });
    this.commit();
  }

  renderCutTransitionSwitch() {
    if (!this.cutTransitionDetails) return;
    const box = this.box(), index = this.selected, fresh = index > 0 && !!box?.cut;
    this.cutTransitionDetails.hidden = !fresh;
    if (!fresh) return;
    const tr = model.cutTransitionOf(this.state, index);
    const label = model.cutTransitionBadgeLabel(tr);
    const trackLocked = tracks.isBoxOnLockedTrack(this.state, box);
    this.cutTransitionDetails.set(!!tr, {
      disabled: this.readOnly.length > 0 || trackLocked,
      title: trackLocked ? tracks.trackLockedMessage(this.state, box.track) : 'Deterministic CPU visual transitions and J/L audio split edits',
      state: label || 'Hard cut',
    });
  }

  renderFeedback() {
    const text = this.feedbackInput.value.trim();
    this.feedbackSection.set(!!text || this.pins.has('feedback'));
  }

  // The Studio sets how wide the lane draws (zoom, 1 = fit the panel).
  setLaneView({zoom = 1} = {}) {
    if (zoom === this.zoom) return;
    this.zoom = zoom;
    this.laneEl.style.setProperty('--h3ct-zoom', String(zoom));
    if (this.expandedTimeline?.active) {
      this._compactTrackDirty = true;
      this.expandedTimeline.setZoom(zoom);
      return;
    }
    this.expandedTimeline?.setZoom?.(zoom, {render: false});
    this.renderTrack();
  }

  renderRuler(span) {
    const items = [];
    const total = span / model.FPS;
    const step = [1, 2, 5, 10, 15, 30, 60, 120].find((s) => total / (this.zoom ?? 1) / s <= 10) ?? 300;
    const subStep = step >= 2 ? step / 2 : 0.5;
    for (let t = 0; t < total; t += step) {
      const tick = el('span', 'h3ct-tick', `${t}s`);
      tick.style.left = percent((t * model.FPS) / span);
      items.push(tick);
      const mid = t + subStep;
      if (mid < total) {
        const sub = el('span', 'h3ct-subtick');
        sub.style.left = percent((mid * model.FPS) / span);
        items.push(sub);
      }
    }
    const range = this.activeRange();
    if (range) {
      const band = el('span', 'h3ct-ruler-range');
      band.style.left = percent(range.inFrame / span);
      band.style.width = percent((range.outFrame - range.inFrame) / span);
      band.title = `Range f${range.inFrame}–f${range.outFrame}`;
      items.push(band);
    } else if (Number.isFinite(this.rangeIn)) {
      const edge = el('span', 'h3ct-ruler-edge');
      edge.style.left = percent(this.rangeIn / span);
      edge.title = `In f${this.rangeIn}`;
      items.push(edge);
    } else if (Number.isFinite(this.rangeOut)) {
      const edge = el('span', 'h3ct-ruler-edge');
      edge.style.left = percent(this.rangeOut / span);
      edge.title = `Out f${this.rangeOut}`;
      items.push(edge);
    }
    const maxMarkerFrame = Math.max(0, model.totalFrames(this.state) - 1);
    for (const marker of this.state.markers ?? []) {
      const clampedFrame = Math.max(0, Math.min(maxMarkerFrame, Math.round(Number(marker.frame) || 0)));
      const pin = el('button', 'h3ct-marker');
      pin.type = 'button';
      pin.dataset.markerId = marker.id;
      pin.dataset.frame = String(clampedFrame);
      pin.setAttribute('aria-label', `Marker ${marker.label || marker.id} at frame ${clampedFrame}`);
      const notesSuffix = marker.notes ? `\n${marker.notes}` : '';
      pin.title = `${marker.label || 'Marker'} · f${clampedFrame} (${model.seconds(clampedFrame)} s) — click to seek, drag to move, double-click to edit, Alt+click to delete${notesSuffix}`;
      pin.style.left = percent(clampedFrame / span);
      const markerColor = marker.color || model.DEFAULT_MARKER_COLOR;
      if (typeof pin.style?.setProperty === 'function') pin.style.setProperty('--h3ct-marker-color', markerColor);
      else pin.style['--h3ct-marker-color'] = markerColor;
      pin.addEventListener('pointerdown', (event) => this.markerDragStart(event, pin));
      pin.addEventListener('click', (event) => {
        event.preventDefault();
        event.stopPropagation();
        if (pin._suppressClick) {
          pin._suppressClick = false;
          return;
        }
        const id = pin.dataset.markerId;
        const current = (this.state.markers ?? []).find((m) => m.id === id);
        if (!current) return;
        if (event.altKey) {
          this.removeMarkerById(id);
          return;
        }
        const limit = Math.max(0, model.totalFrames(this.state) - 1);
        const targetFrame = Math.max(0, Math.min(limit, Math.round(Number(current.frame) || 0)));
        this.rulerEl.dispatchEvent(new CustomEvent('h3c-seek', { bubbles: true, detail: { frame: targetFrame } }));
      });
      pin.addEventListener('dblclick', (event) => {
        event.preventDefault();
        event.stopPropagation();
        const id = pin.dataset.markerId;
        const current = (this.state.markers ?? []).find((m) => m.id === id);
        if (current) this.openMarkerPopover(current.id, { anchorEl: pin });
      });
      items.push(pin);
    }
    if (this.rulerHead) this.rulerHead.hidden = !(tracks.enabled(this.state) || (this.state.audio_clips?.length ?? 0) > 0);
    replaceChanged(this.rulerBody ?? this.rulerEl, items, (node) => (node.dataset?.markerId ? `marker:${node.dataset.markerId}` : node.className));
  }

  renderPanel() {
    const box = this.box();
    if (this.expandedTimeline?.active) {
      this.promptPresetsBar?.close?.();
      this._panelDirty = true;
      if (this.sharedEl && this.sharedEl.value !== this.state.prompt) {
        this.sharedEl.value = this.state.prompt;
        this.sharedMarks?.render();
      }
      if (this.promptEl && box) {
        const video = this.video();
        const nextPrompt = video?.prompt ?? '';
        if (document.activeElement !== this.promptEl && this.promptEl.value !== nextPrompt) this.promptEl.value = nextPrompt;
      }
      if (this.beatInput && box && !this.pickedLayer() && document.activeElement !== this.beatInput) {
        const beatVal = box.beat ?? '';
        if (this.beatInput.value !== beatVal) this.beatInput.value = beatVal;
      }
      if (this.seedInput && box && document.activeElement !== this.seedInput) {
        const video = this.video();
        const seedVal = video?.seed == null ? '' : String(video.seed);
        if (this.seedInput.value !== seedVal) this.seedInput.value = seedVal;
        this.seedInput.setCustomValidity?.('');
      }
      if (!this._batchExpandedRender) this.expandedTimeline.render();
      return;
    }
    this._panelDirty = false;
    this.syncSelectedIds();
    this.card.hide();
    this.panelEl.hidden = !box;
    this.frameImages.renderRecovery();
    const sharedBorrowed = this.sharedRoot?.parentNode !== this.tabPanels?.prompt;
    const sharedChanged = this.sharedEl.value !== this.state.prompt;
    if (sharedChanged) this.sharedEl.value = this.state.prompt;
    if (sharedChanged || sharedBorrowed) this.sharedMarks.render();
    const isBulk = Boolean(box) && this.selectedIds.size > 1;
    const bulkRoot = this.bulkInspector?.root ?? null;
    const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
    const restoreFocusFromBulk = Boolean(
      !isBulk && box && bulkRoot && !bulkRoot.hidden && activeEl && bulkRoot.contains?.(activeEl),
    );
    if (this.bulkInspector) {
      this.bulkInspector.root.hidden = !isBulk;
      if (!isBulk) this.bulkInspector.moodboardBar?.close?.();
    }
    if (this._panelHeadEl) this._panelHeadEl.hidden = isBulk;
    if (this.panelTabsEl) this.panelTabsEl.hidden = isBulk;
    const trackLocked = Boolean(box && !isBulk && tracks.isBoxOnLockedTrack(this.state, box));
    const lockMsg = trackLocked ? tracks.trackLockedMessage(this.state, box.track) : '';
    const locked = this.readOnly.length > 0 || trackLocked;
    if (this.trackLockBadge) {
      this.trackLockBadge.hidden = !trackLocked;
      if (trackLocked) {
        const trackName = tracks.trackForBox(this.state, box)?.name || box.track || 'Track';
        setText(this.trackLockBadge, `Locked · ${trackName}`);
        this.trackLockBadge.title = lockMsg;
      } else {
        setText(this.trackLockBadge, '');
        this.trackLockBadge.title = '';
      }
    }
    const selIndices = box
      ? this.state.boxes.map((b, i) => (this.selectedIds.has(b.id) ? i : -1)).filter((i) => i >= 0)
      : [];
    const moveIndices = selIndices.length ? selIndices : (box ? [this.selected] : []);
    const moveBounds = box ? tracks.moveBounds(this.state, moveIndices) : { canMoveEarlier: false, canMoveLater: false };
    this.leftButton.disabled = locked || !moveBounds.canMoveEarlier;
    this.rightButton.disabled = locked || !moveBounds.canMoveLater;
    this.duplicateButton.disabled = locked || !box;
    this.deleteButton.disabled = locked || !box;
    if (trackLocked) {
      this.leftButton.title = lockMsg;
      this.rightButton.title = lockMsg;
      this.duplicateButton.title = lockMsg;
      this.deleteButton.title = lockMsg;
    } else {
      this.leftButton.title = 'Move the clip earlier';
      this.rightButton.title = 'Move the clip later';
      this.duplicateButton.title = 'Copy the clip after itself, with a new seed';
      this.deleteButton.title = 'Delete the clip';
    }
    if (isBulk) {
      this.promptPresetsBar?.close?.();
      this.importMetaEl.hidden = true;
      this.videoPickerEl.hidden = true;
      for (const key of ['prompt', 'still', 'takes', 'box', 'color']) {
        if (this.tabPanels[key]) this.tabPanels[key].hidden = true;
      }
      this.bulkInspector.render();
      if (this.expandedTimeline?.active) this.expandedTimeline.render();
      return;
    }
    this.syncInspectorTabCapabilities();
    this.setTab(this.activeTab, { flush: false, optIn: false });
    this._markAllTabsDirty();
    if (restoreFocusFromBulk) {
      focusSurface(this.panelEl, {preferred: this.tabButtons?.[this.activeTab] ?? null});
    }
    this.renderVideoPicker();
    if (!box) {
      this.promptPresetsBar?.close?.();
      if (this.expandedTimeline?.active) this.expandedTimeline.render();
      return;
    }
    this.seedInput?.setCustomValidity?.('');
    this.renderFeedback();
    const cache = this._panelCache();
    if (this.activeTab === 'prompt') this.renderPromptTab(cache, { sharedSynced: sharedChanged || sharedBorrowed });
    else if (this.activeTab === 'box') this.renderBoxTab(cache);
    else if (this.activeTab === 'color') this.renderColorTab();
    else if (this.activeTab === 'still') this.renderStillTab(cache);
    this.renderPanelInfo(cache);
    if (this.expandedTimeline?.active) this.expandedTimeline.render();
  }

  renderColorTab() {
    const box = this.box();
    const trackLocked = Boolean(box && tracks.isBoxOnLockedTrack(this.state, box));
    const locked = this.readOnly.length > 0 || trackLocked;
    this.colorInspector?.render({ locked });
    this._tabDirtyState().color = false;
  }

  renderPromptTab(cache = null, { sharedSynced = false } = {}) {
    const box = this.box();
    if (!box) return;
    const panelCache = cache ?? this._panelCache();
    const { renderIndex } = panelCache;
    const trackIndex = renderIndex.trackIndex;
    const video = this.video();
    const trackLocked = tracks.isBoxOnLockedTrack(this.state, box);
    const controls = model.clipControlState(this.state, this.selected, {
      readOnly: this.readOnly.length > 0 || trackLocked,
      context: this.host.context(),
      trackIndex,
    });
    const bible = !!this.state.bible, locked = controls.locked, kind = controls.join.value;
    if (this.dialogueSelect) {
      this.dialogueSelect.disabled = locked;
      if (trackLocked) this.dialogueSelect.title = tracks.trackLockedMessage(this.state, box.track);
    }
    const sharedChanged = this.sharedEl.value !== this.state.prompt;
    if (sharedChanged) this.sharedEl.value = this.state.prompt;
    if (sharedChanged || (!sharedSynced && this.sharedRoot?.parentNode === this.tabPanels?.prompt)) {
      this.sharedMarks.render();
    }
    this.renderCastChips();
    this.renderPrompt(panelCache);
    this.renderReferenceOverview(panelCache);
    this.cutField.hidden = true;
    this.cutInput.checked = !!box.cut;
    this.cutInput.disabled = locked;
    if (this.clipEnabledInput) {
      const isClipDisabled = model.clipDisabled(box);
      this.clipEnabledInput.checked = !isClipDisabled;
      this.clipEnabledInput.disabled = locked;
      this._syncClipEnabledCopy(isClipDisabled);
    }
    this.sceneField.hidden = !box.cut || bible;
    this.sceneInput.checked = !!box.new_scene;
    this.sceneInput.disabled = locked;
    this.joinField.hidden = !bible;
    this.joinSelect.value = controls.join.value;
    this.joinSelect.disabled = controls.join.disabled;
    this.joinNote.value = box.join?.note ?? '';
    this.joinNote.disabled = locked;
    this.joinSettings.hidden = this.selected === 0;
    setText(this.joinSettings.titleEl, bible ? 'Transition or cut' : 'Cut');
    this.joinSettings.set(kind !== 'continue', {disabled: locked,
      state: kind === 'continue' ? `Continues clip ${this.selected}` : bible ? JOIN_LABELS[kind] : ''});
    const isImportedBox = controls.isImported;
    const isFreshBox = controls.isFresh;
    const gridLabel = isFreshBox ? '17k+5' : '17k';
    const renderedLen = controls.renderedFrames;
    const visibleLen = controls.visibleFrames;
    const isTrimmedLen = !controls.isFreeze && visibleLen < renderedLen;
    this.exactInput.checked = controls.exact.value;
    this.exactInput.disabled = controls.exact.disabled;
    this.framesField.hidden = false;
    if (this.lengthGridBadge) {
      setText(this.lengthGridBadge, isImportedBox ? 'imported' : controls.isFreeze ? 'freeze' : `24 fps · ${gridLabel}`);
    }
    const isFreezeBox = controls.isFreeze;
    const curSpeed = model.clipSpeed(box);
    const curReverse = model.clipReverse(box);
    const curPitch = model.clipAudioPitchPreserve(box);
    const retimed = controls.isRetimed;
    this.lengthSettings.set(!!box.exact || isImportedBox, {disabled: controls.frames.disabled,
      state: isImportedBox
        ? (isTrimmedLen ? `${visibleLen} frames (trimmed from ${renderedLen}) · imported` : `${visibleLen} frames · imported`)
        : isFreezeBox
          ? `${visibleLen} frames · freeze`
          : retimed
            ? `${visibleLen}f (${model.formatRetimeBadge(box)} of ${renderedLen}f)`
            : isTrimmedLen
              ? `${visibleLen} frames (trimmed from ${renderedLen})`
              : box.exact ? `${box.frames} frames` : `${box.frames}f · ${model.seconds(box.frames)} s · ${gridLabel}`});
    this.framesInput.max = String(controls.frames.max);
    this.framesInput.readOnly = controls.frames.readOnly;
    this.framesInput.disabled = controls.frames.disabled;
    this.framesInput.title = isImportedBox
      ? 'Imported video duration is fixed; drag the clip edges on the Timeline to trim non-destructively.'
      : isFreezeBox
        ? 'Freeze-frame duration is locked here; drag the clip edges on the Timeline to adjust.'
        : retimed
          ? `Source clip length (${renderedLen}f rendered; plays as ${visibleLen}f at ${model.formatRetimeBadge(box)}). Reset speed/reverse to change source length.`
          : '';
    this.framesInput.value = String(controls.frames.value);
    this.framesInput.dataset.h3cCommittedValue = this.framesInput.value;
    this.renderExtendPanel();
    const retimeDisabled = locked || isFreezeBox;
    const matchedPreset = model.CLIP_SPEED_PRESETS.find((p) => Math.abs(p - curSpeed) < 1e-6);
    this.retimeSpeedSelect.value = matchedPreset !== undefined ? String(matchedPreset) : 'custom';
    this.retimeSpeedSelect.disabled = retimeDisabled;
    syncCommittedSpeedInput(this.retimeSpeedInput, box, { preserveUncommitted: true });
    this.retimeSpeedInput.disabled = retimeDisabled;
    this.retimeReverseInput.checked = curReverse;
    this.retimeReverseInput.disabled = retimeDisabled;
    this.retimePitchInput.checked = curPitch;
    this.retimePitchInput.disabled = retimeDisabled || curSpeed === model.DEFAULT_CLIP_SPEED;
    const retimeOpen = !isFreezeBox && (retimed || this._retimeOptIn?.has(box.id));
    this.retimeSettings.set(retimeOpen, {
      disabled: retimeDisabled,
      state: isFreezeBox
        ? 'Unavailable on freeze clips'
        : retimed
          ? `${model.formatRetimeBadge(box)}${curSpeed !== 1 && !curPitch ? ' · varispeed' : ''}`
          : '1×',
    });
    const activeClipColor = model.clipColor(box);
    for (const swatch of this.clipColorSwatches ?? []) {
      const active = Boolean(activeClipColor) && swatch.dataset.clipColor?.toUpperCase() === activeClipColor;
      swatch.setAttribute('aria-pressed', String(active));
      swatch.disabled = locked;
    }
    if (this.clipColorClearBtn) {
      this.clipColorClearBtn.disabled = locked || !activeClipColor;
    }
    this.seedInput.setCustomValidity('');
    this.seedInput.value = this.pickedLayer() ? (video.seed ?? '') : controls.seed.value;
    this.seedInput.disabled = controls.seed.disabled;
    this.seedMode.value = controls.seedMode.value;
    this.seedMode.disabled = controls.seedMode.disabled;
    const randomSeed = controls.seedMode.value === 'randomize';
    this.seedSettings.set(!randomSeed, {disabled: controls.seed.disabled, state: randomSeed ? 'Random each render' : String(video.seed ?? 'auto')});
    this.rollSeedButton.disabled = locked || controls.newSeed.disabled;
    this.reviseInput.disabled = locked;
    this.reviseCastCheckbox.disabled = locked;
    this.revisePremiseCheckbox.disabled = locked;
    this.reviseApplyBtn.disabled = locked;
    this.renderReviseBoxes();
    this.syncStoryBeat();
    this._tabDirtyState().prompt = false;
  }

  _clipReviseFrameBounds(box) {
    if (!box) return { minFrame: 0, maxFrame: 1 };
    const idx = this.state?.boxes?.findIndex((b) => b.id === box.id) ?? -1;
    const rendered = idx >= 0 ? model.renderedFrames(this.state, idx) : Math.max(1, Number(box.frames) || 1);
    const trimIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
    const trimOut = Number.isInteger(box.trim_out) && box.trim_out > trimIn ? box.trim_out : rendered;
    return { minFrame: trimIn, maxFrame: Math.max(trimIn + 1, trimOut) };
  }

  clipRenderStampOf(box) {
    if (!box) return '';
    return clipRenderStamp(this.statusOf(box));
  }

  _pruneStaleReviseBoxes() {
    if (!this._reviseBoxesByClip?.size) return;
    const statusLoaded = Boolean(this.status?.ok);
    const boxesById = new Map((this.state?.boxes ?? []).map((b) => [b.id, b]));
    for (const [boxId, rec] of [...this._reviseBoxesByClip]) {
      const box = boxesById.get(boxId);
      if (!box) {
        this._reviseBoxesByClip.delete(boxId);
        if (this._reviseOverlayClipId === boxId) this.closeReviseBoxesOverlay();
        continue;
      }
      if (!statusLoaded) continue;
      const currentStamp = this.clipRenderStampOf(box);
      if (!currentStamp || (rec.renderStamp && currentStamp !== rec.renderStamp)) {
        this._reviseBoxesByClip.delete(boxId);
        if (this._reviseOverlayClipId === boxId) this.closeReviseBoxesOverlay();
      }
    }
  }

  getReviseBoxes(boxId = this.box()?.id) {
    this._pruneStaleReviseBoxes();
    if (!boxId) return [];
    const rec = this._reviseBoxesByClip?.get(boxId);
    return Array.isArray(rec?.boxes) ? structuredClone(rec.boxes) : [];
  }

  setReviseBoxes(boxId, boxes) {
    if (!boxId) return [];
    const box = this.state?.boxes?.find((b) => b.id === boxId) ?? null;
    const bounds = this._clipReviseFrameBounds(box);
    const normalized = normalizeVisualBoxes(boxes, {
      minFrame: bounds.minFrame,
      maxFrame: bounds.maxFrame,
      strict: false,
    });
    if (normalized.length) {
      this._reviseBoxesByClip.set(boxId, {
        boxes: normalized,
        renderStamp: this.clipRenderStampOf(box),
      });
    } else {
      this._reviseBoxesByClip.delete(boxId);
    }
    this.renderReviseBoxes();
    return normalized;
  }

  clearReviseBoxes(boxId = null) {
    if (boxId) {
      this._reviseBoxesByClip.delete(boxId);
      if (this._reviseOverlayClipId === boxId) {
        this.panelEl?.dispatchEvent?.(new CustomEvent('h3c-stage-boxes-sync', {
          bubbles: true,
          detail: { owner: { kind: 'revise', boxId }, boxes: [] },
        }));
      }
    } else {
      this._reviseBoxesByClip.clear();
      if (this._reviseOverlayClipId) this.closeReviseBoxesOverlay();
    }
    this.renderReviseBoxes();
  }

  syncReviseMediaMode(mode, route = null) {
    if (REVISE_MEDIA_MODES.some(([id]) => id === mode)) {
      this._reviseDefaultMediaMode = mode;
      if (!this._reviseMediaModeUserSet) {
        this._reviseMediaMode = mode;
        if (this.reviseMediaModeSelect) this.reviseMediaModeSelect.value = mode;
      }
    }
    this._reviseDefaultMediaRoute = route ?? null;
    this.renderReviseBoxes();
  }

  _reviseOverlayConfig(box) {
    const bounds = this._clipReviseFrameBounds(box);
    const boxId = box.id;
    return {
      owner: { kind: 'revise', boxId },
      boxId,
      boxes: this.getReviseBoxes(boxId),
      minFrame: bounds.minFrame,
      maxFrame: bounds.maxFrame,
      readOnly: this.readOnly.length > 0,
      forceBaseTake: false,
      onChange: (nextBoxes) => {
        this.setReviseBoxes(boxId, nextBoxes);
      },
      onClose: () => {
        if (this._reviseOverlayClipId === boxId) this._reviseOverlayClipId = null;
        this.renderReviseBoxes();
      },
    };
  }

  openReviseBoxesOverlay() {
    const box = this.box();
    if (!box || this.readOnly.length > 0 || !this.clipRenderStampOf(box)) return false;
    this._reviseOverlayClipId = box.id;
    this.panelEl?.dispatchEvent?.(new CustomEvent('h3c-stage-boxes-open', {
      bubbles: true,
      detail: this._reviseOverlayConfig(box),
    }));
    this.renderReviseBoxes();
    return true;
  }

  closeReviseBoxesOverlay() {
    if (!this._reviseOverlayClipId) return false;
    this._reviseOverlayClipId = null;
    this.panelEl?.dispatchEvent?.(new CustomEvent('h3c-stage-boxes-close', {
      bubbles: true,
      detail: { owner: { kind: 'revise' } },
    }));
    this.renderReviseBoxes();
    return true;
  }

  toggleReviseBoxesOverlay() {
    const box = this.box();
    if (!box) return false;
    if (this._reviseOverlayClipId === box.id) return this.closeReviseBoxesOverlay();
    return this.openReviseBoxesOverlay();
  }

  renderReviseBoxes() {
    if (!this.reviseDrawBoxesBtn) return;
    this._pruneStaleReviseBoxes();
    const box = this.box();
    const locked = this.readOnly.length > 0;
    const hasRendered = Boolean(box && this.clipRenderStampOf(box));
    const boxes = box ? this.getReviseBoxes(box.id) : [];
    const isOpen = Boolean(box && this._reviseOverlayClipId === box.id);

    this.reviseDrawBoxesBtn.disabled = locked || !hasRendered;
    this.reviseDrawBoxesBtn.setAttribute('aria-pressed', String(isOpen));
    this.reviseDrawBoxesBtn.title = !hasRendered
      ? 'Render this clip first to draw visual boxes on Stage'
      : (isOpen ? 'Close Stage visual boxes overlay' : 'Draw numbered Change/Keep bounding boxes over the rendered clip on Stage');

    if (this.reviseBoxesBadgeEl) {
      this.reviseBoxesBadgeEl.hidden = boxes.length === 0;
      setText(this.reviseBoxesBadgeEl, boxes.length ? `Boxes (${boxes.length})` : '');
    }
    if (this.reviseClearBoxesBtn) {
      this.reviseClearBoxesBtn.hidden = boxes.length === 0;
      this.reviseClearBoxesBtn.disabled = locked || boxes.length === 0;
    }
    if (this.reviseMediaModeSelect) {
      this.reviseMediaModeSelect.value = this._reviseMediaMode;
      this.reviseMediaModeSelect.disabled = locked || !hasRendered || !boxes.length;
      this.reviseMediaModeSelect.title = !hasRendered
        ? 'Render this clip first to attach clip media to AI revision'
        : (!boxes.length
          ? 'Clip media attaches once at least one visual box is drawn on Stage'
          : 'Choose how rendered clip media is attached to Vision AI');
    }
    if (this.reviseMediaRouteEl) {
      const effectiveRoute = this._reviseLastMediaRoute
        ?? ((!this._reviseMediaModeUserSet || this._reviseMediaMode === this._reviseDefaultMediaMode)
          ? this._reviseDefaultMediaRoute : null);
      const showRoute = Boolean(boxes.length > 0 || this._reviseLastMediaRoute);
      this.reviseMediaRouteEl.hidden = !showRoute;
      setText(this.reviseMediaRouteEl, showRoute ? formatReviseMediaRoute(effectiveRoute, this._reviseMediaMode) : '');
    }
    if (this.reviseBoxChipsEl) {
      this.reviseBoxChipsEl.hidden = boxes.length === 0;
      if (!boxes.length) {
        this.reviseBoxChipsEl.replaceChildren();
      } else {
        this.reviseBoxChipsEl.replaceChildren(...boxes.map((b) => {
          const firstFrame = b.keyframes?.[0]?.frame ?? 0;
          const intentLabel = b.intent === 'keep' ? 'Keep' : 'Change';
          const notePreview = b.note
            ? ` · "${b.note.length > 28 ? `${b.note.slice(0, 27)}…` : b.note}"`
            : '';
          const chip = el('span', `h3ct-revise-box-chip is-${b.intent === 'keep' ? 'keep' : 'change'}`);
          const focusBtn = el('button', 'h3ct-revise-box-chip-btn');
          focusBtn.type = 'button';
          setText(focusBtn, `#${b.id} ${intentLabel} · f${firstFrame}${notePreview}`);
          focusBtn.title = `Jump to f${firstFrame} and select box #${b.id}`;
          focusBtn.disabled = locked || !hasRendered;
          focusBtn.addEventListener('click', () => {
            if (!box) return;
            this._reviseOverlayClipId = box.id;
            this.panelEl?.dispatchEvent?.(new CustomEvent('h3c-stage-boxes-focus', {
              bubbles: true,
              detail: {
                boxId: box.id,
                visualBoxId: b.id,
                frame: firstFrame,
                openConfig: this._reviseOverlayConfig(box),
              },
            }));
            this.renderReviseBoxes();
          });
          const removeBtn = el('button', 'h3ct-revise-box-remove', '×');
          removeBtn.type = 'button';
          removeBtn.setAttribute('aria-label', `Remove box #${b.id}`);
          removeBtn.title = `Remove box #${b.id}`;
          removeBtn.disabled = locked;
          removeBtn.addEventListener('click', () => {
            if (!box) return;
            const remaining = this.getReviseBoxes(box.id).filter((item) => item.id !== b.id);
            this.setReviseBoxes(box.id, remaining);
            if (this._reviseOverlayClipId === box.id) {
              this.panelEl?.dispatchEvent?.(new CustomEvent('h3c-stage-boxes-sync', {
                bubbles: true,
                detail: { owner: { kind: 'revise', boxId: box.id }, boxes: remaining },
              }));
            }
          });
          chip.append(focusBtn, removeBtn);
          return chip;
        }));
      }
    }
  }

  renderBoxTab(cache = null) {
    const box = this.box();
    if (!box) return;
    const panelCache = cache ?? this._panelCache();
    const { connected, renderIndex } = panelCache;
    const trackIndex = renderIndex.trackIndex;
    const video = this.video(), layer = this.pickedLayer();
    const trackLocked = tracks.isBoxOnLockedTrack(this.state, box);
    const locked = this.readOnly.length > 0 || trackLocked;
    this.renderMemory();
    const frames = connected.images.filter(ref => !ref.refmod);
    fillPicturePicker(this.firstPicker, {value: video.first, refs: frames, label: 'First frame'}, (value) => {
      if (this.readOnly.length || !this.guardTrackLock(this.box())) return;
      this.video().first = value;
      this.commit();
    });
    for (const btn of this.firstPicker.querySelectorAll('button')) btn.disabled = locked;
    const continuousNext = !layer ? model.continuingFollower(this.state, this.selected, trackIndex) : null;
    const loopClosing = !layer && continuousNext === null && model.isLoopClosing(this.state, this.selected, trackIndex);
    const loopFirstNum = loopClosing ? (model.firstClipIndex(this.state, trackIndex) ?? 0) + 1 : null;
    const lastDisabled = continuousNext !== null || loopClosing;
    fillPicturePicker(this.lastPicker, {value: video.last, refs: frames, label: 'Last frame'}, (value) => {
      if (this.readOnly.length || !this.guardTrackLock(this.box())) return;
      if (!this.pickedLayer() && model.isLastFrameDisabled(this.state, this.selected)) return;
      this.video().last = value;
      this.commit();
    });
    this.lastField.classList.toggle('h3ct-last-disabled-field', lastDisabled);
    this.lastUploadButton.disabled = locked || lastDisabled;
    for (const btn of this.lastPicker.querySelectorAll('button')) btn.disabled = locked || lastDisabled;
    this.firstField.hidden = !layer && !model.isFresh(this.state, this.selected, trackIndex);
    if (layer) this.firstNote.hidden = this.lastNote.hidden = true;
    else {
      this.fillEndpointNote(this.firstNote, this.selected, 'first', panelCache);
      this.fillEndpointNote(this.lastNote, this.selected, 'last', panelCache);
    }
    const framesKey = `frames:${video.id}`;
    this.frameSettings.set(!!(video.first || (!lastDisabled && video.last)) || this.pins.has(framesKey), {disabled: locked,
      state: [
        !this.firstField.hidden && video.first && `@${video.first}`,
        !lastDisabled && video.last && `@${video.last}`,
        continuousNext !== null && `→ Clip ${continuousNext + 1} First`,
        loopClosing && `↻ Clip ${loopFirstNum} First`,
      ].filter(Boolean).join(' · ')});
    const controls = model.clipControlState(this.state, this.selected, {
      readOnly: this.readOnly.length > 0 || trackLocked,
      context: this.host.context(),
      trackIndex,
    });
    this.refmodFramesInput.checked = controls.refmods.value;
    this.refmodFramesInput.disabled = controls.refmods.disabled;
    const memory = layer ? (video.memory ?? 'off') : controls.memory.value;
    this.memoryDetails.set(memory !== 'off', {disabled: controls.memory.disabled,
      state: {off: 'Off', scene: 'Same scene', scene_tail: 'Scene tail (latest)', selected: 'Selected moments', cast: 'Cast'}[memory] ?? memory});
    this.syncSceneMapPlacement();
    this.sceneMap.render();
    this.renderVideoSettings();
    this._tabDirtyState().box = false;
  }

  hasSceneMapData() {
    return (this.state?.boxes ?? []).some((b) => {
      const m = b?.scene_map;
      if (!m || typeof m !== 'object') return false;
      return Boolean(m.on || m.markers?.length || m.camera || m.picture);
    });
  }

  syncSceneMapPlacement() {
    if (!this.sceneMap?.root || !this.continuitySettingsGroup || !this.advancedSettingsDetails) return;
    const target = this.hasSceneMapData() ? this.continuitySettingsGroup : this.advancedSettingsDetails;
    if (this.sceneMap.root.parentNode !== target) target.append(this.sceneMap.root);
  }

  syncStoryBeat() {
    if (!this.beatWrap || !this.beatInput || !this.beatOutdatedBadge) return;
    const box = this.box(), layer = this.pickedLayer();
    const locked = this.readOnly.length > 0 || tracks.isBoxOnLockedTrack(this.state, box);
    if (this.beatInput) this.beatInput.disabled = locked;
    const hasBeat = Boolean(box && String(box.beat ?? '').trim());
    const hasStory = Boolean(this.state?.story && typeof this.state.story === 'object' && Object.keys(this.state.story).length > 0);
    const hasTextAi = Boolean(this.host?.hasTextAi?.());
    const hasStoryContext = hasBeat || hasStory || hasTextAi;
    const beatOptIn = Boolean(box && this._beatOptIn?.has(box.id));
    const showBeat = Boolean(box) && !layer && (hasStoryContext || beatOptIn);
    const showRevise = Boolean(box) && !layer && hasStoryContext;
    this.beatWrap.hidden = !showBeat;
    if (this.reviseDetails) this.reviseDetails.hidden = !showRevise;
    if (showRevise) this.renderReviseBoxes();
    if (this.moreToolsDetails && this.addBeatButton) {
      const showMoreBeat = Boolean(box) && !layer && !showBeat;
      this.addBeatButton.hidden = !showMoreBeat;
      this.addBeatButton.disabled = locked;
      this.moreToolsDetails.hidden = !showMoreBeat;
    }
    if (!box || layer) return;
    const beatVal = box.beat ?? '';
    if (document.activeElement !== this.beatInput && this.beatInput.value !== beatVal) {
      this.beatInput.value = beatVal;
    }
    this.beatInput.disabled = locked;
    this.beatOutdatedBadge.hidden = !box.story_outdated;
    this.beatExpandBtn.disabled = locked;
  }

  // One button per video of the selected clip, and + Video; a clip with one video shows none.
  renderVideoPicker() {
    const box = this.box(), videos = box ? videoLayers.videosOf(this.state, this.selected) : [];
    this.videoPickerEl.hidden = videos.length < 2;
    if (this.videoPickerEl.hidden) return;
    const current = this.video().id, blocked = this.addVideoBlocked(this.selected);
    if (!this._videoPickPool) {
      this._videoPickPool = [];
      this._videoPickAddBtn = button('+ Video', '', () => this.addVideo(), 'h3ct-add-video');
      this._videoPickCutawayBtn = button('+ Cutaway / B-Roll…', '', () => this.openCutawayAssistant(this.selected), 'h3ct-add-cutaway');
    }
    while (this._videoPickPool.length < videos.length) {
      const pick = button('', '', () => { if (pick._videoId != null) this.pick(pick._videoId); }, 'h3ct-video-pick');
      this._videoPickPool.push(pick);
    }
    syncChildren(this.videoPickerEl, [...this._videoPickPool, this._videoPickAddBtn, this._videoPickCutawayBtn]);
    for (let i = 0; i < this._videoPickPool.length; i++) {
      const pick = this._videoPickPool[i];
      const video = videos[i];
      if (!video) {
        pick.hidden = true;
        pick._videoId = null;
        continue;
      }
      pick.hidden = false;
      pick._videoId = video.id;
      setText(pick, video.label);
      pick.title = video.main ? 'Edit the main video' : `Edit video ${video.label}`;
      pick.setAttribute('aria-pressed', String(video.id === current));
      pick.style.borderColor = `rgb(${VIDEO_COLORS[i]})`;
    }
    this._videoPickAddBtn.title = blocked || 'Add another video of this clip’s time';
    this._videoPickAddBtn.disabled = !!blocked || this.readOnly.length > 0;
    const ctxFrames = this.host.context?.() ?? 39;
    const cutawayBlocked = cutawayBlockedReason(this.state, this.selected, ctxFrames);
    this._videoPickCutawayBtn.title = cutawayBlocked || 'Add a motivated reaction, prop insert or seam-cover cutaway layer';
    this._videoPickCutawayBtn.disabled = !!cutawayBlocked || this.readOnly.length > 0;
  }

  roughCutAdvisorDisabledReason() {
    if (!(this.state?.boxes?.length > 0)) return 'Add at least one clip to analyze rough-cut pacing.';
    return '';
  }

  openRoughCutAdvisor({ opener = null, dispatcher = null } = {}) {
    if (this.roughCutAdvisorDisabledReason()) return null;
    this._closeRoughCutModal?.();
    this.expandedTimeline?._stopInlineVideo?.();
    this.expandedTimeline?._closeSubPopover?.();
    const resolvedDispatcher = dispatcher
      ?? (this.expandedTimeline?.active ? this.expandedTimeline.root : null)
      ?? this.root;
    const promise = openRoughCutAdvisorModal({
      editor: this,
      dispatcher: resolvedDispatcher,
      opener,
      onOpen: (closeFn) => { this._closeRoughCutModal = closeFn; },
    });
    promise?.finally?.(() => {
      this._closeRoughCutModal = null;
    });
    return promise;
  }

  cutawayAssistantDisabledReason(index = this.selected) {
    if (!(this.state?.boxes?.length > 0)) return 'Add at least one clip to insert a cutaway layer.';
    if (this.readOnly?.length) return 'Read-only timeline: cutaway layers cannot be added.';
    const ctxFrames = this.host?.context?.() ?? 39;
    return cutawayBlockedReason(this.state, index, ctxFrames) || '';
  }

  openCutawayAssistant(index = this.selected) {
    const ctxFrames = this.host.context?.() ?? 39;
    if (this.cutawayAssistantDisabledReason(index)) return null;
    const mount = this.panelEl?.closest?.('.h3cx-studio')
      ?? (this.panelEl?.isConnected ? (document.body ?? this.panelEl) : (document.body ?? this.root));
    return openCutawayAssistantDialog({
      state: this.state,
      clipIndex: index,
      contextFrames: ctxFrames,
      container: mount,
      onCommit: (choice) => {
        const outcome = this.runUndoableMutation((state) => {
          const applied = applyCutawayRecipe(state, index, {...choice, context_frames: ctxFrames, mutate: true});
          this.picked = choice.select_layer !== false ? applied.layer_id : null;
          return applied;
        }, {
          toast: (applied) => `Added cutaway layer${applied?.layer_label ? ` (${applied.layer_label})` : ''} to Clip ${index + 1}`,
        });
        return outcome.committed ? outcome.result : null;
      },
    });
  }

  continuitySheetDisabledReason() {
    if (!(this.state?.boxes?.length > 0)) return 'Add at least one clip to open the continuity sheet.';
    return '';
  }

  openContinuitySheet(opener = null) {
    if (this.continuitySheetDisabledReason()) return null;
    return this.checks?.continuitySheet?.open?.(opener ?? this.checks?.sheetButton ?? null) ?? null;
  }

  joinRepairDisabledReason() {
    const boxes = this.state?.boxes ?? [];
    if (boxes.length < 2) return 'Requires at least two clips with an incoming join.';
    if (this.readOnly?.length) return 'Read-only timeline: join repairs are disabled.';
    return '';
  }

  openJoinRepair() {
    if (this.joinRepairDisabledReason()) return false;
    const boxes = this.state?.boxes ?? [];
    let targetIdx = this.selected;
    if (!(targetIdx > 0 && targetIdx < boxes.length)) {
      targetIdx = 1;
      this.select(targetIdx);
    }
    const targetBox = boxes[targetIdx] ?? this.box();
    if (this.picked != null) {
      this.picked = null;
      this.renderPanel();
    }
    this.inspect({ kind: 'clip', box: targetBox?.id ?? null, reveal: true });
    this.setTab('takes');
    if (this.continuityDetails) this.continuityDetails.open = true;
    if (this.checks?.repairAssistant) {
      this.checks.repairAssistant.setOpen(true, { force: true });
      this.checks.render();
      const focusEl = this.checks.repairAssistant.root?.querySelector?.('button:not(:disabled)')
        ?? this.checks.fixJoinButton
        ?? this.checks.repairAssistant.root;
      focusEl?.focus?.({ preventScroll: true });
    }
    return true;
  }

  seamInspectorDisabledReason() {
    const boxes = this.state?.boxes ?? [];
    const overlaps = this.state?.overlaps ?? [];
    if (boxes.length < 2 && overlaps.length === 0) {
      return 'Requires at least two clips to inspect a seam.';
    }
    return '';
  }

  openSeamInspector({ index = null, overlap = null } = {}) {
    if (this.seamInspectorDisabledReason()) return null;
    const boxes = this.state?.boxes ?? [];
    const resolvedIndex = Number.isInteger(index)
      ? index
      : (this.selected > 0 && this.selected < boxes.length ? this.selected : (boxes.length > 1 ? 1 : 0));
    return this.bridges?.openSeamInspector?.({ index: resolvedIndex, overlap }) ?? null;
  }

  transcriptPanelDisabledReason() {
    if (!this.audioLanes?.text) {
      return 'Import timed text (SRT, WebVTT, or Whisper JSON) to use the Transcript Panel.';
    }
    return '';
  }

  openTranscriptPanel() {
    if (this.transcriptPanelDisabledReason()) return false;
    this.audioLanes.renderText();
    this.audioLanes.selectText({ reveal: true });
    const focusEl = this.audioLanes.transcriptPanel?.searchInput
      ?? this.audioLanes.transcriptPanel?.root;
    focusEl?.focus?.({ preventScroll: true });
    return true;
  }

  beatEditDisabledReason() {
    const clips = this.audioLanes?.clips?.length ? this.audioLanes.clips : (this.state?.audio_clips ?? []);
    if (!clips.length) return 'Add an audio track to use Beat-Edit Controls.';
    return '';
  }

  openBeatEditControls() {
    if (this.beatEditDisabledReason()) return false;
    const clips = this.audioLanes?.clips?.length ? this.audioLanes.clips : (this.state?.audio_clips ?? []);
    const activeSlot = clips.find((c) => c.slot === this.audioLanes.selected)?.slot ?? clips[0]?.slot;
    if (activeSlot != null) {
      this.audioLanes.selectAudio(activeSlot, null, { reveal: true });
    }
    this.audioLanes.renderBeatControls();
    const stampBtn = this.audioLanes.beatEdit?.stampButton;
    const beatBtn = this.audioLanes.beatButton;
    const focusEl = (stampBtn && !stampBtn.disabled ? stampBtn : null)
      ?? (beatBtn && !beatBtn.disabled ? beatBtn : null)
      ?? this.audioLanes.beatEdit?.root;
    focusEl?.focus?.({ preventScroll: true });
    return true;
  }

  // Settings for the clip's videos: each video with Remove, and the switch's swap frames, fade and sound.
  renderVideoSettings() {
    const box = this.box(), index = this.selected, videos = videoLayers.videosOf(this.state, index);
    if (!this._videoSettingsShell) {
      const rowsEl = el('div', 'h3ct-video-rows');
      const add = button('+ Video', '', () => this.addVideo(), 'h3ct-add-video');
      const cutaway = button('+ Cutaway / B-Roll…', '', () => this.openCutawayAssistant(this.selected), 'h3ct-add-cutaway');
      const addActions = el('div', 'h3ct-row');
      addActions.append(add, cutaway);
      const notesEl = el('div', 'h3ct-video-notes');
      this.videosBody.replaceChildren(rowsEl, addActions, notesEl);
      this._videoSettingsShell = {rowsEl, rows: [], add, cutaway, addActions, notesEl, notes: []};
    }
    const shell = this._videoSettingsShell;
    while (shell.rows.length < videos.length) {
      const row = el('div', 'h3ct-video-row');
      const labelEl = el('span', 'h3ct-video-label');
      const firstEl = el('span', 'h3ct-hint');
      const seedEl = el('span', 'h3ct-hint');
      const statusEl = el('span', 'h3ct-hint');
      const removeBtn = button('', 'Remove this video and its swap', () => {
        if (removeBtn._videoId == null) return;
        videoLayers.removeVideo(this.state, this.selected, removeBtn._videoId);
        if (this.picked === removeBtn._videoId) this.picked = null;
        this.commit();
      });
      row.append(labelEl, firstEl, seedEl, statusEl, removeBtn);
      shell.rowsEl.append(row);
      shell.rows.push({row, labelEl, firstEl, seedEl, statusEl, removeBtn});
    }
    for (let order = 0; order < shell.rows.length; order++) {
      const entry = shell.rows[order];
      const video = videos[order];
      if (!video) {
        entry.row.hidden = true;
        entry.removeBtn._videoId = null;
        continue;
      }
      entry.row.hidden = false;
      const item = video.main ? box : box.layers.find((layer) => layer.id === video.id);
      const state = this.videoStatusOf(box, video.id)?.status;
      entry.row.style.borderLeftColor = `rgb(${VIDEO_COLORS[order]})`;
      setText(entry.labelEl, video.label);
      setText(entry.firstEl, `First ${item.first ? `@${item.first}` : '—'}`);
      setText(entry.seedEl, `seed ${item.seed ?? 'auto'}`);
      setText(entry.statusEl, this.stale ? '' : {done: '✓ rendered', outdated: '⟳ outdated'}[state] ?? 'not rendered');
      entry.removeBtn.hidden = !!video.main;
      entry.removeBtn._videoId = video.main ? null : video.id;
      if (!video.main) setText(entry.removeBtn, `Remove ${video.label}`);
    }
    const blocked = this.addVideoBlocked(index);
    shell.add.title = blocked || 'Add another video of this clip’s time';
    shell.add.disabled = !!blocked || this.readOnly.length > 0;
    const ctxFrames = this.host.context?.() ?? 39;
    const cutawayBlocked = cutawayBlockedReason(this.state, index, ctxFrames);
    shell.cutaway.title = cutawayBlocked || 'Add a motivated reaction, prop insert or seam-cover cutaway layer';
    shell.cutaway.disabled = !!cutawayBlocked || this.readOnly.length > 0;
    const several = videos.length > 1;
    this.videosGroup.set(several, {disabled: this.readOnly.length > 0 || (!several && !!blocked),
      title: several ? 'Turn off to keep only the main video' : blocked || 'Render other videos of this clip’s time and swap between them',
      state: several ? `${videos.length} videos` : ''});
    const notes = [];
    if (videos.length > 1) {
      notes.push('Each video renders the clip’s whole time from its own prompt and seed; the switch picks which one is '
        + 'on screen. Dialogue cues reach every video unless its Dialogue is typed in the prompt.');
      const following = tracks.followingIndex(this.state, index, (_, i) => model.visibleFrames(this.state, i));
      if (following !== null) {
        const closesMain = videoLayers.closingVideo(box, this.played(index)) === box.id;
        notes.push(closesMain && !model.isFresh(this.state, following)
          ? `Returns to ${videos[0].label} before the end, preserving Clip ${following + 1}’s continuation.`
          : `Clip ${following + 1} starts with a Cut: the clip after several videos can’t continue unless this clip returns to ${videos[0].label}.`);
      }
    } else notes.push('Add another video of this clip’s time; the switch then swaps between them.');
    while (shell.notes.length < notes.length) {
      const p = el('p', 'h3ct-hint');
      shell.notesEl.append(p);
      shell.notes.push(p);
    }
    for (let i = 0; i < shell.notes.length; i++) {
      const p = shell.notes[i];
      p.hidden = i >= notes.length;
      if (i < notes.length) setText(p, notes[i]);
    }
    this.switchGroup.hidden = videos.length < 2;
    if (this.switchGroup.hidden) return;
    if (!this._switchShell) {
      const swapsEl = el('div');
      const fadeInput = el('input', 'h3ct-number');
      Object.assign(fadeInput, {type: 'number', step: '1', min: '0', max: String(videoLayers.MAX_FADE)});
      fadeInput.setAttribute('aria-label', 'Fade frames');
      markCommittedNumberInput(fadeInput);
      fadeInput.addEventListener('change', () => { videoLayers.setFade(this.state, this.selected, fadeInput.value); this.commit(); markCommittedNumberInput(fadeInput); });
      const fadeHint = el('span', 'h3ct-hint');
      const fadeField = field('Fade', fadeInput, fadeHint);
      const sound = el('select', 'h3ct-select');
      sound.setAttribute('aria-label', 'Sound');
      sound.addEventListener('change', () => { videoLayers.setSound(this.state, this.selected, sound.value); this.commit(); });
      const soundField = field('Sound', sound);
      const warningsEl = el('div');
      this.switchBody.replaceChildren(swapsEl, fadeField, soundField, warningsEl);
      this._switchShell = {swapsEl, swaps: [], fadeInput, fadeHint, sound, soundSig: '', warningsEl, warnings: []};
    }
    const swShell = this._switchShell;
    const sw = box.switch, label = (id) => videos.find((video) => video.id === id)?.label ?? id;
    const played = model.playedFrames(box.frames, box.exact, model.isFresh(this.state, index));
    while (swShell.swaps.length < sw.cuts.length) {
      const order = swShell.swaps.length;
      const input = el('input', 'h3ct-number');
      Object.assign(input, {type: 'number', step: '1', min: '1'});
      input.setAttribute('aria-label', `Swap ${order + 1} frame`);
      markCommittedNumberInput(input);
      input.addEventListener('change', () => { videoLayers.setSwap(this.state, this.selected, order, input.value); this.commit(); markCommittedNumberInput(input); });
      const hint = el('span', 'h3ct-hint');
      const wrap = field('', input, hint);
      const labelEl = wrap.querySelector('.h3ct-label');
      swShell.swapsEl.append(wrap);
      swShell.swaps.push({wrap, labelEl, input, hint});
    }
    let screen = box.id;
    for (let order = 0; order < swShell.swaps.length; order++) {
      const entry = swShell.swaps[order];
      const cut = sw.cuts[order];
      if (!cut) {
        entry.wrap.hidden = true;
        continue;
      }
      entry.wrap.hidden = false;
      const from = label(screen);
      screen = cut.to;
      if (entry.labelEl) setText(entry.labelEl, `${from} → ${label(cut.to)} at frame`);
      entry.input.max = String(played - 1);
      if (entry.input.value !== String(cut.at)) entry.input.value = String(cut.at);
      markCommittedNumberInput(entry.input, String(cut.at));
      setText(entry.hint, `${model.seconds(cut.at)} s · or drag its handle on the Timeline`);
    }
    swShell.fadeInput.max = String(videoLayers.MAX_FADE);
    if (swShell.fadeInput.value !== String(sw.fade)) swShell.fadeInput.value = String(sw.fade);
    markCommittedNumberInput(swShell.fadeInput, String(sw.fade));
    setText(swShell.fadeHint, `${model.seconds(sw.fade)} s, centred on the swap; 0 is a hard cut`);
    const soundSig = videos.map((v) => `${v.id}:${v.label}`).join('|');
    if (swShell.soundSig !== soundSig) {
      swShell.soundSig = soundSig;
      swShell.sound.replaceChildren(option('screen', 'The video on screen'), ...videos.map((video) => option(video.id, video.label)));
    }
    swShell.sound.value = sw.sound ?? 'screen';
    const problems = [...videoLayers.switchFits(this.state, index) ? [] : [videoLayers.SWAPS_DONT_FIT],
      ...model.swapWarnings(this.state, index)];
    while (swShell.warnings.length < problems.length) {
      const p = el('p', 'h3ct-hint problem h3ct-switch-warning');
      swShell.warningsEl.append(p);
      swShell.warnings.push(p);
    }
    for (let i = 0; i < swShell.warnings.length; i++) {
      const p = swShell.warnings[i];
      p.hidden = i >= problems.length;
      if (i < problems.length) setText(p, problems[i]);
    }
  }

  renderMemory() {
    const root = this.memoryEl;
    const box = this.video(), layer = this.pickedLayer();
    if (!this._memoryShell) {
      const wrap = el('div');
      const mode = el('select', 'h3ct-select');
      mode.setAttribute('aria-label', 'Visual memory mode');
      const castOpt = option('cast', 'Cast');
      mode.append(option('scene', 'Same scene'), option('scene_tail', 'Scene tail (latest)'), option('selected', 'Selected moments'), castOpt);
      mode.addEventListener('change', () => {
        const current = this.video();
        if (!current) return;
        if (!this.guardTrackLock(this.box())) {
          mode.value = current.memory || 'off';
          return;
        }
        current.memory = mode.value;
        this.commit();
      });
      const modeField = field('Mode', mode);
      const modeHint = el('p', 'h3ct-hint');
      const sourcesEl = el('p', 'h3ct-hint h3ct-memory-sources');
      const postureWarn = el('div', 'h3ct-row h3ct-memory-posture-warning');
      const useSceneTailBtn = button('Use Scene tail', 'Anchor memory to the previous clip ending instead of scene-start frame 0', () => {
        const current = this.video();
        if (!current || !this.guardTrackLock(this.box())) return;
        current.memory = 'scene_tail';
        this.commit();
      });
      postureWarn.append(
        el('span', 'h3ct-hint problem', 'Same scene pulls frame 0 of the scene start (before earlier continuations). If a character changed pose or blocking since then, switch to Scene tail.'),
        useSceneTailBtn,
      );
      const selectedWrap = el('div');
      const noEarlierHint = el('p', 'h3ct-hint', 'The first clip has no earlier clip to remember.');
      const selectedBody = el('div');
      const picker = el('select', 'h3ct-select');
      picker.setAttribute('aria-label', 'Earlier clip to remember');
      picker.addEventListener('change', () => {
        if (!this.memoryDraft) return;
        Object.assign(this.memoryDraft, {source: picker.value, frame: 0});
        this.renderMemory();
      });
      const pickerField = field('Earlier clip', picker);
      const player = this.memoryPlayer ??= this.createMemoryPlayer();
      const unrenderedHint = el('p', 'h3ct-hint');
      const time = this.memoryTimeEl = el('input', 'h3ct-number h3ct-moment-time');
      Object.assign(time, {type: 'number', min: '0', step: String(1 / model.FPS)});
      time.setAttribute('aria-label', 'Time in the earlier clip, seconds');
      markCommittedNumberInput(time);
      time.addEventListener('change', () => {
        const draft = this.memoryDraft;
        if (!draft) return;
        const frame = Math.round(Number(time.value) * model.FPS);
        if (!Number.isFinite(frame)) return;
        draft.frame = Math.min(draft.last, Math.max(0, frame));
        time.value = (draft.frame / model.FPS).toFixed(2);
        markCommittedNumberInput(time);
        if (player.dataset.url) player.currentTime = draft.frame / model.FPS;
      });
      const timeHint = el('span', 'h3ct-hint');
      const timeField = field('At', time, timeHint);
      const text = el('input', 'h3ct-select h3ct-moment-text');
      text.placeholder = 'What to remember here';
      text.title = 'For example: red brick house, blue door';
      text.setAttribute('aria-label', 'What to remember at this moment');
      const remember = button('Remember', '', () => {
        const current = this.video(), draft = this.memoryDraft;
        if (!current || !draft || !this.guardTrackLock(this.box())) return;
        current.memories ??= [];
        current.memories.push({box: draft.source, frame: draft.frame, label: draft.label.trim()});
        draft.label = '';
        this.commit();
      });
      const syncReady = () => {
        const current = this.video(), draft = this.memoryDraft;
        const hostBox = this.box();
        const isTrackLocked = Boolean(hostBox && tracks.isBoxOnLockedTrack(this.state, hostBox));
        const isLocked = this.readOnly.length > 0 || isTrackLocked;
        const full = (current?.memories?.length ?? 0) >= MAX_MOMENTS;
        const trimmed = draft?.label?.trim() ?? '';
        remember.disabled = isLocked || full || !trimmed;
        remember.title = isTrackLocked ? tracks.trackLockedMessage(this.state, hostBox.track)
          : full ? `Remove a moment to remember another (maximum ${MAX_MOMENTS})`
          : trimmed ? 'Remember this moment of the earlier clip with what you typed'
            : 'Type what to remember first';
      };
      text.addEventListener('input', () => { if (this.memoryDraft) this.memoryDraft.label = text.value; syncReady(); });
      text.addEventListener('keydown', (event) => { if (event.key === 'Enter') remember.click(); });
      const capture = el('div', 'h3ct-row');
      capture.append(text, remember);
      const snapHint = el('p', 'h3ct-hint', 'H3 snaps each moment to a 17-frame boundary and reads 5 frames, so it '
        + 'can start slightly before the time you picked.');
      const countLabel = el('span', 'h3ct-label');
      const emptyMomentsHint = el('p', 'h3ct-hint', 'Nothing yet. Play an earlier clip, stop where it shows '
        + 'what to keep, describe it and press Remember.');
      const momentsEl = el('div');
      const automaticHint = el('p', 'h3ct-hint');
      selectedBody.append(pickerField, player, unrenderedHint, timeField, capture, snapHint, countLabel, emptyMomentsHint, momentsEl, automaticHint);
      selectedWrap.append(noEarlierHint, selectedBody);
      wrap.append(modeField, modeHint, sourcesEl, postureWarn, selectedWrap);
      root.replaceChildren(wrap);
      this._memoryShell = {
        wrap, mode, castOpt, modeHint, sourcesEl, postureWarn, useSceneTailBtn,
        selectedWrap, noEarlierHint, selectedBody, picker, pickerSig: '', player, unrenderedHint,
        time, timeHint, text, remember, syncReady, countLabel, emptyMomentsHint, momentsEl, momentRows: [], automaticHint,
      };
    }
    const sh = this._memoryShell;
    if (!box || !box.memory || box.memory === 'off') {
      if (root.childNodes.length) root.replaceChildren();
      return;
    }
    if (root.firstChild !== sh.wrap || root.childNodes.length !== 1) root.replaceChildren(sh.wrap);
    sh.wrap.hidden = false;
    const hostBox = this.box();
    const trackLocked = Boolean(hostBox && tracks.isBoxOnLockedTrack(this.state, hostBox));
    const locked = this.readOnly.length > 0 || trackLocked;
    const lockMsg = trackLocked ? tracks.trackLockedMessage(this.state, hostBox.track) : '';
    const showCast = Boolean(this.state.bible || box.memory === 'cast');
    sh.castOpt.hidden = !showCast;
    sh.castOpt.disabled = !showCast;
    sh.mode.value = box.memory;
    sh.mode.disabled = locked;
    sh.mode.title = lockMsg || '';
    if (sh.useSceneTailBtn) {
      sh.useSceneTailBtn.disabled = locked;
      sh.useSceneTailBtn.title = lockMsg || 'Anchor memory to the previous clip ending instead of scene-start frame 0';
    }
    sh.text.disabled = locked;
    setText(sh.modeHint, box.memory === 'selected'
      ? 'Up to three moments you pick from earlier clips. On a same-scene cut without speech the clip also sees a '
        + 'trailing replay (up to 22 frames) of the previous shot, or its last 5 frames when someone speaks; a new '
        + 'scene keeps only your selected moments.'
      : box.memory === 'scene_tail'
      ? 'Remembers only the latest 5-frame moment of the preceding clip in this scene (instead of frame 0 at scene start), avoiding outdated posture/blocking from earlier continuations. Never replays the preceding clip.'
      : box.memory === 'cast'
      ? "Same-scene cuts without speech also receive a trailing replay (up to 22 frames) of the preceding shot for layout and movement, even when character pictures are supplied. When someone speaks on either side of the cut, they remember the last 5 frames instead, because H3 would copy the earlier lip movement. Cast adds earlier character, prop, and place views from the same track. A new scene skips the previous scene's replay and follows its new setting prompt; a clip without a schedule uses Same scene."
      : 'Same-scene cuts without speech receive a trailing replay (up to 22 frames) of the preceding shot for layout, object appearance and movement. When someone speaks on either side of the cut, they remember the last 5 frames instead, because H3 would copy the earlier lip movement. Same scene also remembers its establishing view; a new scene starts fresh and follows its new setting prompt. Selected moments add chosen earlier views.');
    const viewState = layer ? videoLayers.layerView(this.state, this.selected, layer.id) : this.state;
    const sources = model.memorySources(viewState, this.selected);
    const listed = sources.map(source =>
      `Clip ${this.state.boxes.findIndex(item => item.id === source.box) + 1} (${source.box}@${source.frame}${source.whole ? ' · Trailing replay' : ` · ${model.seconds(source.frame)} s`}) · ${source.label}`).join(' / ');
    const isSimpleMode = box.memory === 'scene' || box.memory === 'scene_tail' || box.memory === 'cast';
    sh.sourcesEl.hidden = !isSimpleMode;
    if (isSimpleMode) {
      setText(sh.sourcesEl, listed || (box.memory === 'cast' ? 'Nothing to remember yet.'
        : 'The scene starts here. Its later clips can remember this view.'));
      sh.postureWarn.hidden = !(box.memory === 'scene' && !layer && model.sceneHasPriorContinuation(this.state, this.selected));
      sh.selectedWrap.hidden = true;
      return;
    }
    sh.postureWarn.hidden = true;
    sh.selectedWrap.hidden = box.memory !== 'selected';
    if (box.memory !== 'selected') return;
    const earlier = this.state.boxes.slice(0, this.selected), memories = box.memories ?? [];
    sh.noEarlierHint.hidden = earlier.length > 0;
    sh.selectedBody.hidden = !earlier.length;
    if (!earlier.length) return;
    const clipOf = (id) => this.state.boxes.findIndex(item => item.id === id) + 1;
    const at = (frame) => `${(frame / model.FPS).toFixed(2)} s`;

    let seek = false;
    if (this.memoryDraft?.clip !== box.id || !earlier.some(item => item.id === this.memoryDraft.source)) {
      this.memoryDraft = {clip: box.id, source: earlier.at(-1).id, frame: 0, label: ''};
      seek = true;
    }
    const draft = this.memoryDraft, source = earlier.find(item => item.id === draft.source);
    draft.last = Math.max(0, source.frames - 1);
    draft.frame = Math.min(draft.frame, draft.last);

    const pickerSig = earlier.map((item, i) => `${item.id}:${i}`).join('|');
    if (sh.pickerSig !== pickerSig) {
      sh.pickerSig = pickerSig;
      sh.picker.replaceChildren(...earlier.map((item, i) => option(item.id, `Clip ${i + 1}`)));
    }
    sh.picker.value = draft.source;

    const player = sh.player;
    const file = this.statusById.get(draft.source)?.video?.file, url = file ? this.host.viewUrl(file) : '';
    if (player.dataset.url !== url) {
      player.dataset.url = url;
      if (url) player.src = url;
      else { player.removeAttribute('src'); player.load(); }
      seek = true;
    }
    if (seek && url) player.currentTime = draft.frame / model.FPS;
    player.hidden = !url;
    sh.unrenderedHint.hidden = !!url;
    if (!url) setText(sh.unrenderedHint, `Render Clip ${clipOf(draft.source)} to watch it here; until then, type the time.`);

    sh.time.max = String(draft.last / model.FPS);
    const timeStr = (draft.frame / model.FPS).toFixed(2);
    if (document.activeElement !== sh.time && sh.time.value !== timeStr) sh.time.value = timeStr;
    markCommittedNumberInput(sh.time, timeStr);
    sh.time.title = url ? 'Follows the video’s playhead; type a time to jump there' : 'Time in the earlier clip';
    setText(sh.timeHint, url ? 's · follows the video' : 's');
    if (document.activeElement !== sh.text && sh.text.value !== draft.label) sh.text.value = draft.label;
    sh.syncReady();

    setText(sh.countLabel, `Remembered (${memories.length} of ${MAX_MOMENTS})`);
    sh.emptyMomentsHint.hidden = memories.length > 0;
    while (sh.momentRows.length < memories.length) {
      const idx = sh.momentRows.length;
      const row = el('div', 'h3ct-row h3ct-moment');
      const atEl = el('span', 'h3ct-moment-at');
      const label = el('input', 'h3ct-select h3ct-moment-text');
      label.placeholder = 'What to remember';
      label.addEventListener('change', () => {
        const mem = this.video()?.memories?.[idx];
        if (!mem) return;
        if (!this.guardTrackLock(this.box())) {
          label.value = mem.label ?? '';
          return;
        }
        mem.label = label.value;
        this.commit();
      });
      const showBtn = button('Show', 'Play the earlier clip from this moment', () => {
        const mem = this.video()?.memories?.[idx];
        if (!mem || !this.memoryDraft) return;
        Object.assign(this.memoryDraft, {source: mem.box, frame: mem.frame});
        this.renderMemory();
        if (player.dataset.url) player.currentTime = mem.frame / model.FPS;
      });
      const removeBtn = button('Remove', 'Forget this moment', () => {
        const current = this.video();
        if (!current?.memories || !this.guardTrackLock(this.box())) return;
        current.memories.splice(idx, 1);
        this.commit();
      });
      row.append(atEl, label, showBtn, removeBtn);
      sh.momentsEl.append(row);
      sh.momentRows.push({row, atEl, label, removeBtn});
    }
    for (let i = 0; i < sh.momentRows.length; i++) {
      const entry = sh.momentRows[i];
      const memory = memories[i];
      if (!memory) {
        entry.row.hidden = true;
        continue;
      }
      entry.row.hidden = false;
      setText(entry.atEl, `Clip ${clipOf(memory.box) || '?'} · ${at(memory.frame)}`);
      if (document.activeElement !== entry.label && entry.label.value !== (memory.label ?? '')) entry.label.value = memory.label ?? '';
      entry.label.disabled = locked;
      entry.label.setAttribute('aria-label', `What remembered moment ${i + 1} keeps`);
      if (entry.removeBtn) entry.removeBtn.disabled = locked;
    }
    const automatic = sources.filter(item => !memories.includes(item));
    sh.automaticHint.hidden = !automatic.length;
    if (automatic.length) {
      setText(sh.automaticHint, `Also remembered at the cut: ${automatic.map(item =>
        `Clip ${clipOf(item.box)} · ${item.whole ? 'Trailing replay' : at(item.frame)} · ${item.label}`).join(' / ')}`);
    }
  }

  // One player for picking moments, kept across redraws so pressing Remember doesn't reset it. Its playhead drives the
  // draft moment's time.
  createMemoryPlayer() {
    const player = el('video', 'h3ct-moment-player');
    Object.assign(player, {controls: true, muted: true, preload: 'metadata', playsInline: true});
    const follow = () => {
      const draft = this.memoryDraft;
      if (!draft || !player.dataset.url) return;
      draft.frame = Math.min(draft.last, Math.max(0, Math.round(player.currentTime * model.FPS)));
      if (this.memoryTimeEl && document.activeElement !== this.memoryTimeEl) {
        this.memoryTimeEl.value = (draft.frame / model.FPS).toFixed(2);
      }
    };
    for (const event of ['timeupdate', 'seeked']) player.addEventListener(event, follow);
    return player;
  }

  renderPromptReferences(connected = null) {
    const box = this.box();
    const names = box ? [box.prompt, this.state.prompt].flatMap(text => model.mentions(text ?? '').map(ref => ref.name)) : [];
    const refs = mentionedReferences(names, this.referenceOptions(connected));
    const viewUrl = typeof this.host?.viewUrl === 'function' ? (file) => this.host.viewUrl(file) : undefined;
    replaceChanged(this.promptRefsEl, refs.map(ref => referenceChip(ref, {viewUrl})));
    this.promptRefsEl.hidden = !refs.length;
  }

  renderReferenceOverview(cache = null, { forceOpen = false } = {}) {
    const connectedAll = cache?.connected ?? this.host.connected();
    this.renderPromptReferences(connectedAll);
    if (!forceOpen && this.promptReferencesDetails && !this.promptReferencesDetails.open) {
      this._tabDirtyState().references = true;
      return;
    }
    this._tabDirtyState().references = false;
    this.renderChips(connectedAll);
    const root = this.referenceOverviewEl;
    const box = this.box();
    if (!box) {
      this.overviewKey = null;
      root.replaceChildren();
      return;
    }
    const used = new Set([box.prompt,this.state.prompt].flatMap(text=>model.mentions(text??'').map(ref=>ref.name)));
    const connected = connectedAll.images.filter(ref=>used.has(ref.name));
    const byName = new Map(connected.map(ref => [ref.name, ref]));
    const sections = promptSections(box.prompt) ?? [];
    const definitions = sections.find(section => section.key === 'subject_definitions')?.fields ?? [];
    const renderIndex = cache?.renderIndex ?? null;
    const shot = shotFrames(this.state, this.selected, this.host.context(), renderIndex?.trackIndex).find(item => item.shot === this.selectedShot);
    let plates = {};
    if (shot) {
      try { plates = model.effectivePlates(this.state, this.selected, box.previews?.find(p => p.shot === shot.shot)?.target_frame ?? shot.frame ?? 0, renderIndex); }
      catch { /* show connected originals if an accepted plate is missing */ }
    }
    const previewFor = name => plates[name]?.image ? this.host.viewUrl(plates[name].image) : byName.get(name)?.preview;
    const thumbnail = (container, name, url) => {
      this.thumbnail(container, url, `@${name}`);
    };

    const subjects = definitions.filter(part => part.label.startsWith('<Subject ') || model.mentions(part.value).some(ref => ref.kind === 'image'));
    // Thumbnails join their cards once they load, so a redrawn overview never equals the one shown: draw it again
    // only when what it shows changes.
    const key = JSON.stringify([subjects.map(part => [part.label, part.value,
      model.mentions(part.value).filter(ref => ref.kind === 'image').map(ref => previewFor(ref.name))]),
      connected.map(ref => [ref.name, ref.title, previewFor(ref.name), !!plates[ref.name]])]);
    if (key === this.overviewKey) return;
    this.overviewKey = key;
    root.replaceChildren();
    if (subjects.length) {
      root.append(el('div', 'h3ct-section-heading', 'Subjects and their images'));
      const grid = el('div', 'h3ct-subject-grid');
      for (const part of subjects) {
        const card = el('div', 'h3ct-subject-card');
        const thumbs = el('div', 'h3ct-subject-thumbs');
        const content = el('div');
        const names = model.mentions(part.value).filter(ref => ref.kind === 'image').map(ref => ref.name);
        if (names.length) for (const name of names) thumbnail(thumbs, name, previewFor(name));
        content.append(el('strong', null, part.label), el('p', null, part.value));
        card.append(thumbs, content);
        grid.append(card);
      }
      root.append(grid);
    }

    root.append(el('div', 'h3ct-section-heading', 'Images mentioned in this clip'));
    const grid = el('div', 'h3ct-linked-images');
    if (!connected.length) grid.append(el('span', 'h3ct-hint', 'No connected images are mentioned in this clip or the shared prompt.'));
    for (const ref of connected) {
      const card = el('div', 'h3ct-linked-card');
      thumbnail(card, ref.name, previewFor(ref.name));
      card.append(el('strong', null, `@${ref.name}`), el('span', null, plates[ref.name] ? `${ref.title || ref.name} · active plate` : ref.title || ref.name));
      grid.append(card);
    }
    root.append(grid);
  }

  renderStillTab(cache = null) {
    const boxObj = this.box();
    if (!boxObj) return;
    if (!this.stripEl) {
      this.stripEl = el('div', 'h3ct-targets h3ct-filmstrip');
      this.stripEl.setAttribute('aria-label', 'Frames in this clip');
    }
    if (!this._shotSplitSlot) {
      this._shotSplitSlot = el('div', 'h3ct-row');
      this._shotSplitSlot.hidden = true;
    }
    if (!this._savedStillsSlot) {
      this._savedStillsSlot = el('div', 'h3ct-saved-guides');
    }
    // Keep still controls and filmstrip connected so a refresh cannot cancel a mouse click, blur an edit, or GC images.
    if (this.stripEl.parentNode !== this.previewsEl) this.previewsEl.prepend(this.stripEl);
    if (this.frameImages.root.parentNode !== this.previewsEl) this.previewsEl.append(this.frameImages.root);
    if (this._shotSplitSlot.parentNode !== this.previewsEl) this.previewsEl.append(this._shotSplitSlot);
    if (this._savedStillsSlot.parentNode !== this.previewsEl) this.previewsEl.append(this._savedStillsSlot);
    const context = this.host.context();
    const renderIndex = cache?.renderIndex ?? null;
    const trackIndex = renderIndex?.trackIndex ?? null;
    const shots = shotFrames(this.state, this.selected, context, trackIndex);
    const selected = shots.find(s => s.shot === this.selectedShot) ?? shots[0];
    this.selectedShot = selected.shot;
    if (!this._skipFrameImagesOpen) {
      this.frameImages.open(boxObj.id, this.frameImages.boxId === boxObj.id
        ? this.frameImages.target : {kind:'shot',shot:selected.shot}, {active: this.activeTab === 'still'});
    }
    const images = cache?.connected?.images ?? this.host.connected().images;
    const connectedSets = cache?.connectedSets ?? (cache?.connected ? this.connectedSets(cache.connected) : null);
    const flfMode = this.runsFlf(this.selected, connectedSets, renderIndex);
    const order=({target,frame})=>target.kind==='first'?-1:target.kind==='last'?Infinity:frame;
    const picks = [];
    for(const {target,frame} of frameTargets(this.state,this.selected,context,trackIndex).sort((a,b)=>order(a)-order(b))) {
      const pick=button('',`${targetLabel(target)}, frame ${frame}`,()=>{
        this.selectedShot=target.shot??1;
        this.frameImages.open(this.box().id,target,{active:this.activeTab==='still'});
        this.renderTrack();
        try { this._skipFrameImagesOpen = true; this.renderPanel(); } finally { this._skipFrameImagesOpen = false; }
      },'h3ct-target');
      pick.dataset.box=boxObj.id;
      pick.dataset.target=target.kind==='shot'?`shot:${target.shot}`:target.kind;
      pick.setAttribute('aria-pressed',String(this.frameImages.target.kind===target.kind&&this.frameImages.target.shot===target.shot));
      this.fillStill(pick,boxObj,target,targetLabel(target),images,{index:this.selected,trackIndex,flfMode});
      setAccessibleLabel(pick,{description:`${targetLabel(target)} image, frame ${frame}`});
      imageDrop(pick,file=>{
        pick.click();
        if(target.kind==='last'&&model.isLastFrameDisabled(this.state,this.selected)) return;
        this.dropGuide(file,target);
      });
      picks.push(pick);
    }
    replaceChanged(this.stripEl, picks, node => node.dataset.target);
    const showSplit = selected.shot !== shots[0].shot;
    this._shotSplitSlot.hidden = !showSplit;
    if (showSplit) {
      const nextSplit = this.shotSplit(selected);
      this._shotSplitSlot.replaceChildren(...nextSplit.childNodes);
    } else if (this._shotSplitSlot.firstChild) {
      this._shotSplitSlot.replaceChildren();
    }
    const previewsList = boxObj.previews ?? [];
    if (!previewsList.length) {
      if (this._savedStillsSlot.firstChild) this._savedStillsSlot.replaceChildren();
      this._savedStillsKey = '';
    } else {
      const nextSavedKey = JSON.stringify([boxObj.id, previewsList]);
      if (this._savedStillsKey !== nextSavedKey) {
        this._savedStillsKey = nextSavedKey;
        const nextSaved = this.savedStills(shots);
        this._savedStillsSlot.replaceChildren(...nextSaved.childNodes);
      }
    }
    this.renderPlates(cache);
    this._tabDirtyState().still = false;
  }

  renderPrompt(cache = null) {
    this.card.hide();
    for (const marks of this.sectionMarks) marks.destroy();
    this.sectionMarks = [];
    if (!this.promptForm && this.structureEl.firstChild) this.structureEl.replaceChildren();
    const box = this.video();
    const hasSpec = Boolean(box?.prompt_spec && typeof box.prompt_spec === 'object');
    if (this._structuredOptIn && box?.id !== this._lastPromptVideoId) {
      this._lastPromptVideoId = box?.id ?? null;
      this.rawPrompt = !hasSpec && !this._structuredOptIn.has(box?.id);
    }
    const structured = !this.rawPrompt;
    this.sectionsButton.disabled = false;
    this.sectionsButton.title = 'Sections — Edit optional subjects, shots and sound fields';
    this.sectionsButton.setAttribute('aria-pressed', String(structured));
    this.rawButton.setAttribute('aria-pressed', String(!structured));
    if (this.structurePromptButton) this.structurePromptButton.hidden = structured || hasSpec;
    if (this.promptModeEl) this.promptModeEl.hidden = !structured && !hasSpec;
    this.structureEl.hidden = !structured;
    if (this.rawPromptEl) this.rawPromptEl.hidden = structured;
    else this.promptMarks.root.hidden = structured;
    const trackLocked = tracks.isBoxOnLockedTrack(this.state, this.box());
    this.promptEl.readOnly = hasSpec || Boolean(this.readOnly.length) || trackLocked;
    this.promptEl.title = trackLocked ? tracks.trackLockedMessage(this.state, this.box()?.track) : '';
    this._syncRawBanner(box, structured);
    this.promptPresetsBar?.render();
    if (!structured) {
      const source = hasSpec
        ? compilePromptSpec(box.prompt_spec, { carryMs: this.promptCarryMs() })
        : box.prompt;
      if (this.promptEl.value !== source) this.promptEl.value = source;
      this.activePromptEl = this.promptEl;
      this.promptMarks.render();
      this._rawPromptDirty = false;
      return;
    }
    if (this.activePromptEl === this.promptEl) this.activePromptEl = null;
    this._rawPromptDirty = true;

    this.ensurePromptForm().render();
  }

  ensurePromptForm() {
    this.promptForm ??= new PromptFormPanel(this);
    if (this.structureEl && this.promptForm.root.parentNode !== this.structureEl) {
      this.structureEl.append(this.promptForm.root);
    }
    return this.promptForm;
  }

  isPromptAdvanced(box = this.box()) {
    if (!box) return false;
    const pin = this.promptForm?.advancedPins?.get(box.id);
    if (this.readOnly?.length && pin !== undefined) return pin;
    if (box.prompt_spec && typeof box.prompt_spec === 'object') {
      return Boolean(box.prompt_spec.advanced);
    }
    return pin === true || hasAdvancedCues(box.prompt ?? '', {tags: this.pickedInfo?.().tags ?? []});
  }

  async editStory(edit) {
    try {
      if (!this.host.editStory) throw new Error('Connect a Generate Text or H3 Story node.');
      const text = String(edit?.text ?? '').trim();
      if (!text) {
        this.editMessage.textContent = 'Type feedback describing how to revise this clip.';
        return null;
      }
      this.feedbackButton.disabled = true;
      this.editMessage.textContent = 'Revising clip…';
      const result = await this.host.editStory(
        {...edit, text},
        (view) => {
          const msg = view?.progress || view?.message;
          if (msg) this.editMessage.textContent = msg;
        },
      );
      this.feedbackInput.value = '';
      this.renderFeedback();
      const castNote = formatCastChanges(result?.cast_changes);
      const baseNote = result?.note || 'Clip updated.';
      this.editMessage.textContent = castNote ? `${baseNote} (${castNote})` : baseNote;
      return result;
    } catch (error) {
      this.editMessage.textContent = error?.message ?? String(error);
      return null;
    } finally {
      this.renderHead();
    }
  }

  renderCastChips() {
    const box = this.box();
    const focused = this.castChipsEl.contains(document.activeElement) ? document.activeElement.dataset.key : null;
    const chips = box ? this.cast.chips(box.id) : [];
    if (this.castSection) this.castSection.hidden = !chips.length;
    if (!chips.length && !this.castChipsEl.firstChild) return;
    // The chips' listeners hold the clip and Cast view they were drawn from; while those are the same, equal markup keeps them.
    const from = [this.state, this.state.bible, this.cast.view, box];
    if (from.every((item, index) => item === this.castChipsFrom?.[index]) && drawsSame(this.castChipsEl, chips)) return;
    this.castChipsFrom = from;
    this.castChipsEl.replaceChildren(...chips);
    if (focused) this.castChipsEl.querySelector(`[data-key="${focused}"]`)?.focus();
  }

  // A clip converted to FLF2VA + cached RefMods uses its First and Last stills as the real start and end frames of the
  // video, not as guides, so they are named that way.
  runsFlf(index, connectedSets = null, renderIndex = null, info = null) {
    const box=this.state.boxes[index];
    if (!box?.flf_refmods) return false;
    if (info) return info.mode === 'FLF2VA';
    return model.describeBox(this.state,index,connectedSets ?? this.connectedSets(),this.host.context(),renderIndex).mode==='FLF2VA';
  }

  stillName(index,target) {
    return target.kind!=='shot'&&this.runsFlf(index)?`${targetLabel(target)} frame`:targetLabel(target);
  }

  // Under FLF2VA the accepted First/Last still is the Settings frame; say so where the picker reads None.
  // When Last is disabled by a continuous follower, always explain the link to Clip N+1's First frame.
  fillEndpointNote(note,index,kind,cache=null) {
    const renderIndex = cache?.renderIndex ?? null;
    const trackIndex = renderIndex?.trackIndex ?? null;
    if (kind === 'last') {
      const after = model.continuingFollower(this.state, index, trackIndex);
      if (after !== null) {
        const delegated = endpointGuide(this.state, index, this.host.context(), 'last', trackIndex)?.guide;
        const url = delegated ? this.host.viewUrl(delegated) : '';
        const savedSlot = this.state.boxes[index]?.last || '';
        const key = `continuous:${after}:${savedSlot}:${url}`;
        if (note._endpointKey === key) {
          note.hidden = false;
          return;
        }
        note._endpointKey = key;
        if (!note._epShell) {
          const img = el('img'); img.alt = ''; img.draggable = false;
          img.style.cssText = 'height:32px;width:auto;vertical-align:middle;margin-right:6px;border-radius:3px';
          const textEl = el('span');
          if (typeof document.createTextNode === 'function') textEl.append(document.createTextNode(''));
          note.replaceChildren(img, textEl);
          note._epShell = {img, textEl};
        }
        note.hidden = false;
        note._epShell.img.hidden = !url;
        if (url && note._epShell.img.getAttribute('src') !== url) note._epShell.img.src = url;
        setText(note._epShell.textEl,
          `Disabled (continuous): uses Clip ${after + 1}'s First frame.`
          + (savedSlot ? ` Saved @${savedSlot} is preserved if Clip ${after + 1} switches to Cut.` : ''),
        );
        return;
      }
      if (model.isLoopClosing(this.state, index, trackIndex)) {
        const loopInfo = resolveLoopTargetInfo(this.state, {
          status: this.status,
          images: cache?.connected?.images ?? this.host.connected?.().images ?? [],
          context: this.host.context(),
          trackIndex,
          boxIndex: index,
        });
        const url = loopInfo?.previewUrl || (loopInfo?.file ? this.host.viewUrl(loopInfo.file) : '');
        const savedSlot = this.state.boxes[index]?.last || '';
        const key = `loop:${loopInfo?.clipNumber ?? 1}:${loopInfo?.sourceKind ?? ''}:${loopInfo?.stale ? 1 : 0}:${savedSlot}:${url}`;
        if (note._endpointKey === key) {
          note.hidden = false;
          return;
        }
        note._endpointKey = key;
        if (!note._epShell) {
          const img = el('img'); img.alt = ''; img.draggable = false;
          img.style.cssText = 'height:32px;width:auto;vertical-align:middle;margin-right:6px;border-radius:3px';
          const textEl = el('span');
          if (typeof document.createTextNode === 'function') textEl.append(document.createTextNode(''));
          note.replaceChildren(img, textEl);
          note._epShell = {img, textEl};
        }
        note.hidden = false;
        note._epShell.img.hidden = !url;
        if (url && note._epShell.img.getAttribute('src') !== url) note._epShell.img.src = url;
        setText(note._epShell.textEl,
          `Loop to start: uses ${loopInfo?.sourceLabel ?? 'Clip 1 · First frame'}.`
          + (savedSlot ? ` Saved @${savedSlot} is preserved if Loop to start is turned off.` : ''),
        );
        return;
      }
    }
    const guide=this.runsFlf(index, cache?.connectedSets ?? null, renderIndex)?endpointGuide(this.state,index,this.host.context(),kind,trackIndex)?.guide:null;
    const url = guide ? this.host.viewUrl(guide) : '';
    const key = url ? `${kind}:${url}` : '';
    if (note._endpointKey === key) {
      note.hidden = !guide;
      return;
    }
    note._endpointKey = key;
    if (!guide) {
      note.hidden = true;
      if (note._epShell) {
        note._epShell.img.hidden = true;
        setText(note._epShell.textEl, '');
      }
      return;
    }
    if (!note._epShell) {
      const img = el('img'); img.alt = ''; img.draggable = false;
      img.style.cssText = 'height:32px;width:auto;vertical-align:middle;margin-right:6px;border-radius:3px';
      const textEl = el('span');
      if (typeof document.createTextNode === 'function') textEl.append(document.createTextNode(''));
      note.replaceChildren(img, textEl);
      note._epShell = {img, textEl};
    }
    note.hidden = false;
    note._epShell.img.hidden = !url;
    if (url && note._epShell.img.getAttribute('src') !== url) note._epShell.img.src = url;
    setText(note._epShell.textEl, `The accepted ${kind} still is this clip's ${kind} frame. Change it in the Shots tab.`);
  }

  fillStill(mark,box,target,label,images,ctx=null) {
    const emptySymbol=(symbol)=>{const span=el('span','h3ct-still-empty',symbol);span.setAttribute('aria-hidden','true');return span;};
    const index=ctx?.index ?? this.state.boxes.indexOf(box),endpoint=target.kind!=='shot'&&index>=0;
    const trackIndex=ctx?.trackIndex ?? null;
    if (target.kind === 'last' && index >= 0) {
      const continuousNext = model.continuingFollower(this.state, index, trackIndex);
      if (continuousNext !== null) {
        const delegated = endpointGuide(this.state, index, this.host.context(), 'last', trackIndex);
        const nextBox = this.state.boxes[continuousNext];
        const nextSaved = nextBox?.previews?.find(p => p.target
          ? (p.target.kind === 'first' || (p.target.kind === 'shot' && p.target.shot === 1))
          : p.shot === 1);
        const file = delegated?.guide ?? nextSaved?.images?.[0]?.file ?? nextSaved?.image;
        const url = file ? this.host.viewUrl(file) : null;
        if (url) {
          const img = el('img'); img.dataset.src = url; img.alt = ''; img.draggable = false; mark.append(img);
        } else mark.append(emptySymbol('→'));
        const caption = el('span', 'h3ct-still-caption');
        caption.append(el('b', null, label), el('small', null, `→ Clip ${continuousNext + 1} First`));
        mark.append(caption);
        mark.classList.add('continuous-linked');
        mark.classList.remove('loop-linked', 'loop-warning');
        mark.classList.toggle('accepted', !!delegated?.guide);
        mark.title += ` · disabled (continuous): uses Clip ${continuousNext + 1} First`;
        return;
      }
      if (model.isLoopClosing(this.state, index, trackIndex)) {
        const loopInfo = resolveLoopTargetInfo(this.state, {
          status: this.status,
          images: images ?? this.host.connected?.().images ?? [],
          context: this.host.context(),
          trackIndex,
          boxIndex: index,
        });
        const url = loopInfo?.previewUrl || (loopInfo?.file ? this.host.viewUrl(loopInfo.file) : null);
        if (url) {
          const img = el('img'); img.dataset.src = url; img.alt = ''; img.draggable = false; mark.append(img);
        } else mark.append(emptySymbol('↻'));
        const caption = el('span', 'h3ct-still-caption');
        const sub = loopInfo?.stale
          ? '⟳ Clip changed'
          : (loopInfo && !loopInfo.ready)
            ? `⚠ Needs Clip ${loopInfo.clipNumber}`
            : `↻ Clip ${loopInfo?.clipNumber ?? 1} First`;
        caption.append(el('b', null, label), el('small', null, sub));
        mark.append(caption);
        mark.classList.remove('continuous-linked');
        mark.classList.add('loop-linked');
        mark.classList.toggle('loop-warning', Boolean(loopInfo?.stale || (loopInfo && !loopInfo.ready)));
        mark.classList.toggle('accepted', Boolean(loopInfo?.ready && !loopInfo?.stale));
        mark.title += ` · Loop to start: uses ${loopInfo?.sourceLabel ?? 'Clip 1 · First frame'}`;
        return;
      }
    }
    mark.classList.remove('continuous-linked', 'loop-linked', 'loop-warning');
    const saved=box.previews?.find(p=>p.target
      ? (p.target.kind==='shot'&&p.target.shot===1?target.kind==='first':p.target.kind===target.kind&&p.target.shot===target.shot)
      : (p.shot===1?target.kind==='first':target.kind==='shot'&&p.shot===target.shot));
    const inherited=endpoint&&!saved?.guide?endpointGuide(this.state,index,this.host.context(),target.kind,trackIndex):null;
    const guide=saved?.guide??inherited?.guide;
    const reference=!guide&&endpoint?endpointReference(this.state,index,target.kind,images??this.host.connected().images,trackIndex):null;
    const frameMode=endpoint&&(ctx?.flfMode !== undefined ? ctx.flfMode : this.runsFlf(index));
    if(frameMode) label=label.replace(/(First|Last)$/,'$1 frame');
    const file=guide??reference?.mediaFile??saved?.images?.[0]?.file??saved?.image;
    const url=reference?.preview??(file?this.host.viewUrl(file):null);
    if(url) {
      const img=el('img');img.dataset.src=url;img.alt='';img.draggable=false;mark.append(img);
    } else mark.append(emptySymbol('+'));
    const caption=el('span','h3ct-still-caption');
    caption.append(el('b',null,label),el('small',null,reference?'In use':guide?(frameMode?'In use':'Guide'):file?'Candidate':'Add'));
    mark.append(caption);mark.classList.toggle('accepted',!!(guide||reference));
    mark.title+=reference?` · frame @${reference.name}`:guide?(frameMode?' · accepted frame':' · accepted guide'):file?' · candidate':' · add image';
  }

  stillsWidth() {
    return this.stillsBody?.clientWidth||this.stillsEl.clientWidth||this.trackEl.clientWidth||800;
  }

  renderStills(span = this.span ?? this.defaultSpan(), width = this.stillsWidth(), cache = null) {
    const marks=[];
    const context = this.host.context();
    const renderIndex = cache?.renderIndex ?? model.buildAudioIndex(this.state);
    const trackIndex = renderIndex.trackIndex;
    const images = cache?.connected?.images ?? this.host.connected().images;
    const connectedSets = cache?.connectedSets ?? (cache?.connected ? this.connectedSets(cache.connected) : null);
    const described = cache?.described ?? null;
    const clips=this.state.boxes.map((box,index)=>{
      const clipStart=trackIndex.startById.get(box.id) ?? 0;
      const visible=tracks.visibleLength(box);
      const left=clipStart/span*width+2,right=(clipStart+visible)/span*width-2;
      const targets=frameTargets(this.state,index,context,trackIndex);
      const shots=targets.filter(item=>item.target.kind==='shot').sort((a,b)=>a.movieFrame-b.movieFrame);
      const flfMode = this.runsFlf(index, connectedSets, renderIndex, described?.[index]);
      return {box,index,start:clipStart,visible,left,right,targets,shots,flfMode};
    });
    const gap=Math.min(4,...clips.filter(clip=>clip.shots.length>1).map(clip=>(clip.right-clip.left)/(2*clip.shots.length-1)));
    let shotWidth=Infinity;
    for(const {left,right,shots} of clips) {
      if(!shots.length) continue;
      shotWidth=Math.min(shotWidth,(right-left-gap*(shots.length-1))/shots.length);
      for(let i=1;i<shots.length;i++) {
        const spacing=(shots[i].movieFrame-shots[i-1].movieFrame)/span*width;
        if(spacing>gap) shotWidth=Math.min(shotWidth,spacing-gap);
      }
    }
    shotWidth=Math.max(0,shotWidth);
    for(const {box,index,start,visible,left,right,targets,shots,flfMode} of clips) {
      const positions=new Map(),widths=new Map();let next=left;
      // Natural layout: each shot spans from its own start to the next shot (or clip end).
      const natural=new Map(),minNatural=24;
      shots.forEach((shot,i)=>{
        const from=Math.max(left,shot.movieFrame/span*width);
        const to=i+1<shots.length?shots[i+1].movieFrame/span*width-gap:right;
        natural.set(shot.target.shot,{left:from,width:to-from});
      });
      const useNatural=shots.length>0&&[...natural.values()].every(n=>n.width>=minNatural);
      if(useNatural) for(const [k,n] of natural) {positions.set(k,n.left);widths.set(k,n.width);}
      else shots.forEach((shot,i)=>{
        const latest=right-shotWidth-(shots.length-i-1)*(shotWidth+gap);
        const position=Math.min(latest,Math.max(next,shot.movieFrame/span*width));
        positions.set(shot.target.shot,position);widths.set(shot.target.shot,shotWidth);next=position+shotWidth+gap;
      });
      const fillCtx = {index, trackIndex, flfMode};
      for (const {target, movieFrame} of targets) {
        const label = targetLabel(target), name = target.kind === 'shot' ? `shot:${target.shot}` : target.kind;
        const mark = button('', `Clip ${index+1}, ${label}, movie frame ${movieFrame}`, () => {
          if(this.promptDraftsReady?.()===false)return;
          this.selected=index;this.selectedShot=target.shot??1;
          this.setTab('still',{activate:false,flush:false});
          this.frameImages.open(box.id,target,{active:true});
          this.renderTrack();
          try { this._skipFrameImagesOpen = true; this.renderPanel(); } finally { this._skipFrameImagesOpen = false; }
          this.trackEl.dispatchEvent(new CustomEvent('h3c-show-page',{bubbles:true,detail:{page:'box'}}));
          this.inspect({kind:'clip',box:box.id});
        }, 'h3ct-still');
        mark.dataset.box=box.id;mark.dataset.target=name;mark.dataset.frame=String(movieFrame);
        if(target.kind==='shot') {
          // Keep timing gaps where possible; late or coincident shots fit inside their clip.
          mark.classList.add('interior');mark.style.left=percent(positions.get(target.shot)/width);
          mark.style.top='76px';mark.style.width=`${widths.get(target.shot)}px`;mark.style.height='66px';
        } else {
          mark.style.left=`calc(${percent((start+(target.kind==='last'?visible/2:0))/span)} + 2px)`;
          mark.style.top='4px';mark.style.width=`calc(${percent(visible/2/span)} - 4px)`;mark.style.height='66px';
        }
        mark.addEventListener('pointerdown',event=>event.stopPropagation());
        mark.addEventListener('click',event=>event.stopPropagation());
        mark.addEventListener('keydown',event=>{
          if(event.key==='Enter'||event.key===' ') {event.preventDefault();event.stopPropagation();mark.click();}
        });
        mark.classList.toggle('selected',this.frameImages.boxId===box.id
          && this.frameImages.target.kind===target.kind && this.frameImages.target.shot===target.shot);
        this.fillStill(mark,box,target,`${index+1} · ${targetLabel(target)}`,images,fillCtx);
        if(target.kind==='last'&&box.layers?.length) this.markClosing(mark,index);
        setAccessibleLabel(mark,{description:`Clip ${index+1}, ${label} image, movie frame ${movieFrame}`});
        imageDrop(mark,file=>{
          mark.click();
          if(target.kind==='last'&&model.isLastFrameDisabled(this.state,index,trackIndex)) return;
          this.dropGuide(file,target);
        });
        marks.push(mark);
      }
    }
    if (this.stillsHead) this.stillsHead.hidden = !(tracks.enabled(this.state) || (this.state.audio_clips?.length ?? 0) > 0);
    replaceChanged(this.stillsBody ?? this.stillsEl,marks,mark=>[mark.dataset.box,mark.dataset.target].join('|'));
    this.stillsEl.style.height=`${clips.some(clip=>clip.shots.length)?146:74}px`;
    const hasStills = clips.some(({box, shots}) => Boolean(
      shots.length
      || box.previews?.length
      || box.first
      || box.last
      || (box.layers ?? []).some((l) => Boolean(l.previews?.length || l.first || l.last)),
    ));
    this._hasStillsStripData = hasStills;
    this.syncStillsToggle();
    this.syncInspectorTabCapabilities();
  }

  syncStillsToggle() {
    const hasBoxes = Boolean(this.state?.boxes?.length);
    const hasStills = Boolean(this._hasStillsStripData);
    const stillCapable = hasStillImageCapability(this.host)
      || hasActiveStillJob(this.host)
      || hasStills
      || hasStillData(this.state);
    const showStills = hasBoxes && (this.stillsManual !== null ? this.stillsManual : hasStills);
    if (this.stillsEl) this.stillsEl.hidden = !showStills;
    if (this.stillsToggleButton) {
      this.stillsToggleButton.hidden = !hasBoxes || !(stillCapable || showStills);
      this.stillsToggleButton.setAttribute('aria-pressed', String(showStills));
    }
  }

  // The main video's Last still guides its generation, but another video can be on screen when the clip ends.
  markClosing(mark, index) {
    const closing = videoLayers.closingVideo(this.state.boxes[index], this.played(index));
    const video = videoLayers.videosOf(this.state, index).find((item) => item.id === closing);
    if (!video || video.main) return;
    const caption = [...mark.children].find((node) => node.classList?.contains('h3ct-still-caption'));
    const small = mark.querySelector?.('.h3ct-still-caption small')
      ?? [...(caption?.children ?? [])].find((node) => node.tagName === 'SMALL');
    if (!small) return;
    setText(small, `under ${video.label}`);
    small.classList.add('under');
    mark.title += ` · ${video.label} is on screen at the end of the clip`;
  }

  renderPlates(cache = null) {
    const box = this.box();
    const renderIndex = cache?.renderIndex ?? null;
    const shot = shotFrames(this.state, this.selected, this.host.context(), renderIndex?.trackIndex).find(s => s.shot === this.selectedShot);
    const frame = box.previews?.find(p => p.shot === shot?.shot)?.target_frame ?? shot?.frame;
    let active = {};
    let plateErr = null;
    try { if (Number.isInteger(frame)) active = model.effectivePlates(this.state, this.selected, frame, renderIndex); }
    catch (error) { plateErr = error.message; }
    const changes = box.plate_changes ?? [];
    const connectedImages = (cache?.connected ?? this.host.connected()).images;
    const usedRefs = connectedImages.filter((ref) => active[ref.name]);
    if (!changes.length && !plateErr && !usedRefs.length) {
      if (this.platesEl.firstChild) this.platesEl.replaceChildren();
      this._platesKey = '';
      this.platesDetails.hidden = true;
      return;
    }
    const platesKey = JSON.stringify([box.id, changes, plateErr, usedRefs.map((ref) => [ref.name, ref.title, active[ref.name]?.id, active[ref.name]?.image])]);
    if (this._platesKey === platesKey) {
      this.platesDetails.hidden = !this.platesEl.children.length;
      return;
    }
    this._platesKey = platesKey;
    this.platesEl.replaceChildren();
    for (const change of changes) {
      const row = el('div', 'h3ct-row', `@${change.slot} · from frame ${change.frame} · ${change.revision ? 'modified plate' : 'original'}`);
      row.append(button('Remove change', 'Remove this appearance boundary; use the preceding plate', () => {
        box.plate_changes = box.plate_changes.filter(c => c !== change); this.commit();
      }));
      this.platesEl.append(row);
    }
    if (plateErr) this.platesEl.append(el('p', 'h3ct-hint problem', plateErr));
    for (const ref of usedRefs) {
      const used = active[ref.name];
      const card = el('div', 'h3ct-plate'), images = el('div', 'h3ct-plate-images');
      const figure = el('figure'), link = el('a'), img = el('img');
      link.href = img.src = this.host.viewUrl(used.image); link.target = '_blank'; link.rel = 'noopener';
      img.alt = `Plate in use for @${ref.name}`;
      link.append(img); figure.append(link, el('figcaption', null, `In use · ${used.id.slice(0, 12)}`)); images.append(figure);
      card.append(el('strong', null, `${ref.title || ref.name} · @${ref.name}`), images);
      this.platesEl.append(card);
    }
    this.platesDetails.hidden = !this.platesEl.children.length;
  }

  shotSplit(shot) {
    const row = el('div', 'h3ct-row');
    if (shot.shot === shotFrames(this.state, this.selected, this.host.context())[0].shot) return row;
    const split = button(`Split before Shot ${shot.shot}`, '', () => {
      if(this.promptDraftsReady?.()===false)return;
      try {
        const timing = splitBox(this.state, this.selected, shot.shot, this.host.context());
        for (const changed of this.state.boxes.slice(this.selected)) this.statusById.delete(changed.id);
        if (timing.left) this.selected++;
        this.commit();
        this.inspectClip();
      } catch (error) {
        row.append(el('span', 'h3ct-hint problem', error.message));
      }
    });
    try {
      const timing = splitTiming(this.state, this.selected, shot.shot, this.host.context());
      split.title = (timing.left
        ? `Make two clips adding ${(timing.left / model.FPS).toFixed(2)} s and ${(timing.right / model.FPS).toFixed(2)} s. `
        : `Start this clip at Shot ${shot.shot} as a fresh ${(timing.right / model.FPS).toFixed(2)} s clip. The replayed opening is already in the previous clip. `)
        + (timing.added ? `Adds ${(timing.added / model.FPS).toFixed(2)} s for H3 frame alignment, preserving performance time. ` : '')
        + 'Each keeps its required references.';
    } catch (error) {
      split.disabled = true;
      split.title = error.message;
    }
    row.append(split);
    return row;
  }

  savedStills(shots) {
    const box = this.box();
    const list = el('div', 'h3ct-saved-guides');
    for (const saved of box.previews ?? []) {
      const row = el('div', 'h3ct-saved-still'), thumb = el('div', 'h3ct-saved-thumb'), body = el('div', 'h3ct-saved-body');
      const controls = el('div', 'h3ct-saved-controls');
      const image = saved.guide ?? saved.image ?? saved.images?.[0]?.file;
      if (image) {
        const img = el('img');
        img.src = this.host.viewUrl(image);
        img.alt = `Saved still for clip ${this.selected + 1}, ${saved.target ? targetLabel(saved.target) : 'shot '+saved.shot}`;
        thumb.append(img);
      }
      row.append(thumb, body);
      const active = saved.target ? frameTargets(this.state,this.selected,this.host.context())
        .some(item=>item.target.kind===saved.target.kind&&item.target.shot===saved.target.shot) : shots.some(s=>s.shot===saved.shot);
      // An untargeted guide renders at its saved frame whether or not its shot still exists.
      const free = !saved.target && saved.guide && (saved.shot >= FREE_GUIDE || !active);
      const label = free ? 'Frame guide' : saved.target ? targetLabel(saved.target) : `Shot ${saved.shot}`;
      const where = active || free ? label : `Removed ${label}`;
      // A removed marker's guide is not rendered; an untargeted guide keeps its saved frame.
      body.append(el('strong', null, where));
      if (!saved.guide) body.append(el('span', 'h3ct-hint', 'Saved still, not a guide'));
      else if (saved.target && !active) body.append(el('span', 'h3ct-hint', 'Unused: its Shot marker was removed. Set a frame to use it again.'));
      body.append(controls);
      const managed = saved.target && active; // The marker panel has separate guide and candidate controls.
      if (managed && !(saved.guide && saved.target.kind === 'shot')) continue;
      if (saved.guide) {
        const frame = this.guideFrameInput(saved.frame, 'Move this guide to another frame of the clip');
        frame.addEventListener('change', async () => {
          if (!await this.placeGuide(body, Number(frame.value), {saved, managed})) frame.value = String(saved.frame);
          markCommittedNumberInput(frame);
        });
        controls.append(field('Frame', frame));
      }
      if (!managed) controls.append(button('Remove', saved.guide ? 'Stop guiding this frame and remove the saved still' : 'Remove this saved still', () => {
        this.host.undoStep?.();
        box.previews = box.previews.filter((p) => p !== saved);
        this.commit();
        this.host.undoStep?.();
      }));
      list.append(row);
    }
    const add = el('div', 'h3ct-guide-add'), controls = el('div', 'h3ct-saved-controls');
    const frame = this.guideFrameInput(Math.floor(this.lastGuideFrame() / 2), 'The clip frame the new guide steers');
    frame.setAttribute('aria-label', 'Frame to guide');
    const upload = (file) => this.placeGuide(add, Number(frame.value), {file});
    controls.append(el('span', 'h3ct-hint', 'Frame'), frame, decorateIcon(button('', '', () => {
        const input = el('input'); input.type = 'file'; input.accept = 'image/*';
        input.addEventListener('change', () => { if (input.files[0]) upload(input.files[0]); });
        input.click();
      }), 'upload', 'Upload guide…', {text: true}));
    controls.lastChild.title = 'Upload a picture that guides this frame without adding a shot';
    add.append(el('strong', null, 'Guide another frame'), controls,
      el('span', 'h3ct-hint', `Or drop an image here. Frames 0–${this.lastGuideFrame()}; the prompt doesn't change.`));
    imageDrop(add, upload);
    list.append(add);
    return list;
  }

  lastGuideFrame() {
    return this.box().frames - (model.isFresh(this.state, this.selected) ? 1 : 0);
  }

  guideFrameInput(value, title) {
    const input = el('input', 'h3ct-number');
    input.type = 'number'; input.min = '0'; input.max = String(this.lastGuideFrame()); input.step = '1';
    input.value = String(value); input.title = title;
    markCommittedNumberInput(input);
    input.addEventListener('change', () => markCommittedNumberInput(input));
    return input;
  }

  // Saves a guide at `frame` as an untargeted preview, which the renderer reads at its saved frame. `saved` moves an
  // existing guide (a marker's guide leaves the marker, which keeps its candidates); `file` uploads a new one.
  async placeGuide(row, frame, {saved, managed, file}) {
    const boxId = this.box().id;
    // Checked before an upload and again after it, since the Timeline can change while the file uploads.
    const check = () => {
      const index = this.state.boxes.findIndex(item => item.id === boxId);
      if (index < 0) throw new Error('The clip was removed.');
      const box = this.state.boxes[index], last = box.frames - (model.isFresh(this.state, index) ? 1 : 0);
      if (!Number.isInteger(frame) || frame < 0 || frame > last) throw new Error(`Choose a frame from 0 to ${last}.`);
      const others = structuredClone(this.state);
      others.boxes[index].previews = (box.previews ?? []).filter(item => item !== saved);
      if (acceptedGuideFrames(others, index, this.host.context()).includes(frame)) throw new Error(`Frame ${frame} already has a guide.`);
      return box;
    };
    try {
      check();
      const guide = file ? await this.host.importGuide(file) : saved.guide;
      const box = check();
      this.host.undoStep?.();
      const shot = Math.max(FREE_GUIDE - 1, ...(box.previews ?? []).filter(item => !item.target).map(item => item.shot)) + 1;
      box.previews ??= [];
      if (saved && !managed) { delete saved.target; Object.assign(saved, {shot, frame}); }
      else { if (saved) delete saved.guide; box.previews.push({shot, frame, guide}); }
      if (box.flf_refmods) adoptEndpointGuides(this.state, this.state.boxes.indexOf(box), this.host.context());
      this.commit();
      this.host.undoStep?.();
      return true;
    } catch (error) {
      row.append(el('span', 'h3ct-hint problem', error.message));
      return false;
    }
  }

  renderExtendPanel() {
    if (!this.extendCard) return;
    const box = this.box();
    if (!box) {
      this.extendCard.hidden = true;
      return;
    }
    const locked = this.readOnly.length > 0;
    const trackLocked = tracks.isBoxOnLockedTrack(this.state, box);
    const trackLockedMessage = trackLocked ? tracks.trackLockedMessage(this.state, box.track) : '';
    const isRenderedSelected = this.isClipRendered(this.selected);
    const ctxFrames = this.host.context?.() ?? 39;
    this.extendCard.hidden = !isRenderedSelected;
    if (isRenderedSelected) {
      const headElig = canGenerativeExtend(this.state, this.selected, 'head', { contextFrames: ctxFrames });
      const tailElig = canGenerativeExtend(this.state, this.selected, 'tail', { contextFrames: ctxFrames });
      this.extendHeadBtn.dataset.inspectorExtendHead = box.id;
      this.extendHeadBtn.disabled = locked || trackLocked || !headElig.allowed;
      this.extendHeadBtn.title = formatExtendButtonTooltip('head', headElig, { readOnly: locked, trackLocked, trackLockedMessage, isRendered: true });
      this.extendHeadBtn.setAttribute('aria-label', `+Head — extend start of Clip ${this.selected + 1}`);

      this.extendTailBtn.dataset.inspectorExtendTail = box.id;
      this.extendTailBtn.disabled = locked || trackLocked || !tailElig.allowed;
      this.extendTailBtn.title = formatExtendButtonTooltip('tail', tailElig, { readOnly: locked, trackLocked, trackLockedMessage, isRendered: true });
      this.extendTailBtn.setAttribute('aria-label', `+Tail — extend end of Clip ${this.selected + 1}`);

      const selStatus = this.statusOf(box)?.status;
      const pendingExtend = formatPendingExtendBadge(box, selStatus);
      if (pendingExtend) {
        this.extendStatusBtn.hidden = false;
        setText(this.extendStatusBtn, pendingExtend.label);
        this.extendStatusBtn.dataset.extendBadge = box.id;
        this.extendStatusBtn.disabled = locked || trackLocked;
        this.extendStatusBtn.title = pendingExtend.title({ readOnly: locked, trackLocked, trackLockedMessage });
        this.extendStatusBtn.setAttribute('aria-label', pendingExtend.ariaLabel(this.selected + 1));
      } else {
        this.extendStatusBtn.hidden = true;
        delete this.extendStatusBtn.dataset.extendBadge;
      }
    } else {
      this.extendStatusBtn.hidden = true;
      delete this.extendStatusBtn.dataset.extendBadge;
    }
  }

  renderPanelInfo(cache = null, { dirtyOthers = true } = {}) {
    this.syncInspectorTabCapabilities();
    const box = this.box();
    if (!box) return;
    this.renderExtendPanel();
    this._syncTriggerWordsNotice();
    const context = this.host.context();
    const renderIndex = cache?.renderIndex ?? model.buildAudioIndex(this.state);
    const trackIndex = renderIndex.trackIndex;
    const connectedSets = cache?.connectedSets ?? this.connectedSets();
    const lengthMeta = model.lengthLabel(this.state, this.selected, context);
    const inStudioInspector = Boolean(this.titleEl?.closest?.('.h3cx-inspector'));
    setText(this.titleEl, inStudioInspector ? lengthMeta : `Clip ${this.selected + 1} · ${lengthMeta}`);
    this.clipActions.setAttribute('aria-label',`Clip ${this.selected+1} actions`);
    const layer = this.pickedLayer(), label = this.pickedLabel();
    const info = this.pickedInfo(connectedSets, context, renderIndex);
    const joinRegion = this.clipActions.closest?.('.h3cx-studio, .h3cs') ? this.joinPreviewRegion() : null;
    this.playJoinButton.hidden = !joinRegion;
    if (joinRegion) {
      this.playJoinButton.title = `Play ${(joinRegion.end - joinRegion.start).toFixed(1)} s across the join into clip ${this.selected + 1}`;
    }
    const statusForInfo = this.stale || layer ? null : this.statusOf(box);
    const isImported = !layer && model.isImported(this.state, this.selected);
    const isMissing = isImported && statusForInfo?.status === 'missing';
    if (this.importMetaEl) {
      this.importMetaEl.hidden = !isImported;
      this.importMetaEl.classList.toggle('missing', isMissing);
      if (isImported) {
        const srcName = box.import_name || statusForInfo?.source_name || 'External video';
        const dims = statusForInfo?.video?.width && statusForInfo?.video?.height
          ? ` · ${statusForInfo.video.width}×${statusForInfo.video.height}`
          : '';
        const items = [];
        if (isMissing) {
          items.push(el('span', 'h3ct-missing-badge', 'Missing video'));
          items.push(el('span', 'h3ct-clip-import-text',
            statusForInfo?.reason || `${srcName} is missing — relink or re-import video.`));
          const relinkBtn = button('Relink video', 'Upload a replacement video file for this clip', () => {
            this.chooseImportVideos({ relinkIndex: this.selected });
          }, 'h3ct-primary');
          relinkBtn.disabled = this.readOnly.length > 0 || this.importingVideos || typeof this.host.importVideo !== 'function';
          items.push(relinkBtn);
        } else {
          items.push(el('span', 'h3ct-imported-badge', 'Imported'));
          items.push(el('span', 'h3ct-clip-import-text', `${srcName}${dims}`));
        }
        this.importMetaEl.replaceChildren(...items);
      } else if (this.importMetaEl.firstChild) {
        this.importMetaEl.replaceChildren();
      }
    }
    const spoken = statusForInfo?.dialogue_problem;
    const blocking = [...info.problems, ...(spoken ? [`${spoken.charAt(0).toUpperCase()}${spoken.slice(1)}.`] : [])];
    const seamMsgs = (statusForInfo?.seam_warnings ?? []).map((w) => w.message);
    const hints = [...new Set([...blocking, ...seamMsgs, ...info.warnings])];
    const blockersByMessage = new Map();
    for (const blocker of info.blockers ?? []) {
      if (blocker?.message && !blockersByMessage.has(blocker.message)) {
        blockersByMessage.set(blocker.message, blocker);
      }
    }
    const hasActionableBlockers = hints.some((msg) => blockersByMessage.has(msg));
    this.promptProblemEl.classList.toggle('problem', blocking.length > 0);
    this.promptProblemEl.classList.toggle('h3ct-blockers', hasActionableBlockers);
    if (hasActionableBlockers) {
      const locked = this.readOnly.length > 0;
      const pool = this._blockerPool || (this._blockerPool = []);
      while (pool.length < hints.length) {
        const row = el('div', 'h3ct-blocker-row');
        const textEl = el('span', 'h3ct-blocker-text');
        const actionsWrap = el('span', 'h3ct-blocker-actions');
        row.append(textEl, actionsWrap);
        pool.push({ row, textEl, actionsWrap, buttons: [] });
      }
      for (let i = 0; i < pool.length; i++) {
        const item = pool[i];
        if (i >= hints.length) {
          item.row.hidden = true;
          continue;
        }
        const msg = hints[i];
        const blocker = blockersByMessage.get(msg);
        item.row.hidden = false;
        if (blocker?.code) item.row.dataset.blockerCode = blocker.code;
        else delete item.row.dataset.blockerCode;
        setText(item.textEl, msg);
        const actionsList = blocker?.actions?.length ? blocker.actions : (blocker?.action ? [blocker.action] : []);
        item.actionsWrap.hidden = !actionsList.length;
        while (item.buttons.length < actionsList.length) {
          const btnEntry = { action: null, btn: null };
          const btn = button('', '', () => {
            if (btnEntry.action) this.applyBlockerAction(btnEntry.action);
          }, 'h3ct-blocker-fix');
          btnEntry.btn = btn;
          item.buttons.push(btnEntry);
          item.actionsWrap.append(btn);
        }
        for (let j = 0; j < item.buttons.length; j++) {
          const btnEntry = item.buttons[j];
          if (j >= actionsList.length) {
            btnEntry.action = null;
            btnEntry.btn.hidden = true;
            continue;
          }
          const act = actionsList[j];
          btnEntry.action = act;
          btnEntry.btn.hidden = false;
          setText(btnEntry.btn, act.label);
          btnEntry.btn.title = act.label;
          btnEntry.btn.dataset.blockerAction = act.id;
          btnEntry.btn.disabled = locked && act.id !== 'choose_first_frame';
        }
      }
      syncChildren(this.promptProblemEl, pool.map((item) => item.row));
    } else {
      setText(this.promptProblemEl, hints.join(' '));
    }
    this.promptProblemEl.hidden = !hints.length;
    this.dialogueField.hidden = !this.state.dialogue?.cues?.length;
    this.dialogueSelect.value = this.video().dialogue === 'manual' ? 'manual' : 'cues';
    setIconLabel(this.boxRenderButton,this.generateLabel());
    const visibleLen = model.visibleFrames(this.state, this.selected);
    const h3Max = model.limits(model.isFresh(this.state, this.selected, trackIndex), context, model.maxFrames(this.state)).max;
    const tooLongForH3 = isImported && visibleLen > h3Max;
    // The continuity check's Retake shows this too, without the Generate button's modifier hint.
    this.generateTitle = layer ? `Render only video ${label} of this clip, keeping the clip’s other videos`
      : tooLongForH3
        ? `Clip is ${visibleLen} frames, exceeding H3’s ${h3Max}-frame limit; split or trim to ≤ ${h3Max} frames before regenerating with H3`
        : isImported
          ? 'Generates a new H3 clip and archives the imported video in Takes'
          : 'Render only this clip using its seed mode, keeping its saved prompt and neighboring videos';
    const following = layer ? null : tracks.followingIndex(this.state, this.selected, trackIndex);
    const keptEnding = following != null && !model.isFresh(this.state, following, trackIndex)
      && hasTake(this.statusOf(this.state.boxes[following]));
    this.boxRenderButton.title = (!tooLongForH3 && keptEnding) ? `${this.generateTitle}. Clip ${following + 1} continues from this clip, so `
      + 'the ending stays. Ctrl+click (⌘+click on Mac) to make a new ending.' : this.generateTitle;
    setText(this.layerShotsNote, layer ? `Shot images for video ${label} come in a later version; its First and Last `
      + 'frames are in Settings.' : '');
    setText(this.layerTakesNote, layer ? `Takes of video ${label} aren’t listed yet: each Generate keeps the one before `
      + 'in the takes folder.' : '');
    this.layerShotsNote.hidden = this.layerTakesNote.hidden = !layer;
    this.clipShotsEl.hidden = this.clipTakesEl.hidden = !!layer;
    this.boxRenderButton.disabled = this.host.hasVideo?.()===false || this.queuing || this.queueBatch || Boolean(this.host.batchActive?.()) || blocking.length > 0
      || tooLongForH3 || !this.seedInput.validity.valid || this.readOnly.length > 0;
    if (this.boxRebuildButton) {
      this.boxRebuildButton.hidden = !keptEnding || !!layer;
      this.boxRebuildButton.disabled = this.boxRenderButton.disabled;
      if (keptEnding && !layer) {
        setIconLabel(this.boxRebuildButton,
          `Generate clip ${this.selected + 1} with new ending (same as Ctrl+click; rebuilds clip ${following + 1} onward)`);
      }
    }
    if (this.countInput) this.countInput.disabled = this.boxRenderButton.disabled || !!this.queueBatch;
    const dirty = this._tabDirtyState();
    if (this.activeTab === 'box') {
      const tags = info.tags.map((item) => `${item.tag} = ${item.name}`).join(', ');
      const guides = info.guides.map((item) => ` · ${item.name} guides the ${item.frame} frame`).join('');
      const problems = info.problems.length ? ` · ${info.problems.join(' ')}` : '';
      const reason = this.stale ? null : this.videoStatusOf(box, this.video().id)?.reason;
      const rawMode = box.flf_refmods && info.mode === 'FLF2VA' ? 'FLF2VA + RefMods' : info.mode;
      const modeInfo = describeH3Mode(rawMode);
      const carry = !info.fresh ? ` · ${this.host.context()} carried frames` : '';
      const detailText = `${carry}${tags ? `: ${tags}` : ''}${guides}${problems}${reason ? ` · Renders again: ${reason}` : ''}`;
      if (!this._modeShell) {
        const prefixEl = el('span', 'h3ct-mode-prefix');
        const labelEl = el('strong', 'h3ct-mode-label');
        const codeEl = el('span', 'h3ct-mode-code');
        const detailEl = el('span', 'h3ct-mode-detail');
        this._modeShell = { prefixEl, labelEl, codeEl, detailEl };
        this.modeEl.replaceChildren(prefixEl, labelEl, codeEl, detailEl);
      }
      const { prefixEl, labelEl, codeEl, detailEl } = this._modeShell;
      setText(prefixEl, `${layer ? `Video ${label} runs` : 'Runs'} as `);
      setText(labelEl, modeInfo.label);
      labelEl.title = `H3 mode: ${modeInfo.code}`;
      const showCode = Boolean(modeInfo.code && modeInfo.code !== modeInfo.label);
      codeEl.hidden = !showCode;
      if (showCode) {
        setText(codeEl, modeInfo.code);
        codeEl.title = `H3 engine mode token: ${modeInfo.code}`;
      } else {
        setText(codeEl, '');
        codeEl.title = '';
      }
      detailEl.hidden = !detailText;
      setText(detailEl, detailText);
      this.modeEl.title = `H3 mode: ${modeInfo.code}`;
      this.modeEl.classList.toggle('problem', info.problems.length > 0);
      this.renderLoopSection(cache);
      this.renderClipLorasSection(layer);
      if (!layer && model.isLoopClosing(this.state, this.selected, trackIndex)) {
        this.fillEndpointNote(this.lastNote, this.selected, 'last', cache);
      }
      if (this.refmodFramesInput) this.refmodFramesInput.checked = !!box.flf_refmods;
      if (this.refmodSection) {
        this.refmodSection.hidden = !!layer;
        if (!layer) {
          const trackLocked = tracks.isBoxOnLockedTrack(this.state, box);
          const locked = this.readOnly.length > 0 || trackLocked;
          const on = !!box.flf_refmods;
          const conversion = model.flfConversion(this.state, this.selected, connectedSets, context, renderIndex);
          const blocked = !conversion.ok;
          const ref2va = info.mode === 'REF2VA';
          const disabled = locked || (!on && blocked);
          const state = on
            ? (info.mode === 'FLF2VA' ? FLF_REFMODS_COPY.activeState : ref2va ? FLF_REFMODS_COPY.stillReferenceGuidedState : FLF_REFMODS_COPY.waitingForFirstState)
            : blocked
              ? (ref2va ? FLF_REFMODS_COPY.unavailableState : FLF_REFMODS_COPY.needsFirstState)
              : ref2va ? FLF_REFMODS_COPY.convertActionState : '';
          const title = trackLocked
            ? tracks.trackLockedMessage(this.state, box.track)
            : blocked
              ? conversion.reason
              : on
                ? FLF_REFMODS_COPY.turnOffTooltip
                : ref2va
                  ? FLF_REFMODS_COPY.turnOnFromRefTooltip
                  : (this.refmodFramesField?.title ?? '');
          this.refmodSection.set(on, {disabled, title, state});
          const showProblem = blocked && (on || ref2va);
          if (this.refmodProblemEl) {
            this.refmodProblemEl.hidden = !showProblem;
            setText(this.refmodProblemEl, showProblem ? conversion.reason : '');
          }
        }
      }
      this.bridges.render();
      this.cutTransitions?.render();
      this.renderBridgeSwitch();
      this.renderCutTransitionSwitch?.();
    } else if (dirtyOthers) {
      dirty.box = true;
    }
    if (this.activeTab === 'still') {
      if (!layer && model.isLoopClosing(this.state, this.selected, trackIndex) && this.frameImages?.isLoopLinkedLast?.()) {
        this.frameImages.render();
      }
    } else if (dirtyOthers) {
      dirty.still = true;
    }
    if (this.activeTab === 'prompt') {
      this.effectivePromptEl.hidden = !this.state.timed_text || !!layer;
      if (!this.effectivePromptEl.hidden) {
        const status = this.stale ? null : this.statusOf(box);
        const pre = el('pre', 'h3ct-hint'); pre.style.whiteSpace = 'pre-wrap';
        pre.textContent = status?.effective_prompt != null
          ? `${status.effective_prompt}\n\nText window:\n${JSON.stringify(status.text_window, null, 2)}`
          : status?.text_note ?? 'Waiting for current render settings and status.';
        replaceChanged(this.effectivePromptEl, [el('summary', null, 'Effective H3 prompt and text window'), pre]);
      }
    } else if (dirtyOthers) {
      dirty.prompt = true;
    }
    if (this.activeTab === 'takes') {
      this.checks?.render();
      this.takes?.render();
      this.syncTakesEmpty();
      dirty.takes = false;
    } else if (dirtyOthers) {
      dirty.takes = true;
    }
  }

  renderChips(connected) {
    const refs = [...connected.images, ...connected.audios, ...(connected.videos ?? []), ...(connected.video_audios ?? [])];
    const canReveal = typeof this.host?.revealOptionalSocket === 'function';
    const sig = `${canReveal ? '1' : '0'}\n${refs.map((ref) => `${ref.name}|${ref.title ?? ''}|${ref.preview ?? ''}`).join('\n')}`;
    if (this._chipsSig === sig && this.chipsEl.firstChild) return;
    this._chipsSig = sig;
    this.chipsEl.replaceChildren();
    if (!refs.length) {
      this.chipsEl.append(el('span', 'h3ct-hint', 'Connect images, videos, paired video audio or standalone audio. Mention @image1, @video1, @video_audio1 or @audio1.'));
      if (canReveal) {
        const actions = el('div', 'h3ct-chip-reveal-actions');
        actions.setAttribute('role', 'group');
        actions.setAttribute('aria-label', 'Reveal reference sockets');
        for (const group of ['images', 'videos', 'video_audios', 'audios']) {
          const copy = OPTIONAL_SOCKET_COPY[group];
          if (!copy) continue;
          const revealBtn = button(
            copy.revealLabel,
            copy.revealTooltip,
            () => this.host.revealOptionalSocket(group),
            'h3ct-chip-reveal',
          );
          revealBtn.dataset.revealSocket = group;
          actions.append(revealBtn);
        }
        this.chipsEl.append(actions);
      }
      return;
    }
    this.chipsEl.append(el('span', 'h3ct-label', 'References'));
    for (const ref of refs) {
      this.chipsEl.append(referenceChip(ref, {onClick: () => this.insert(`@${ref.name}`),
        title: ref.title ? `${ref.title}: insert at the cursor` : 'Insert at the cursor'}));
    }
  }
}
