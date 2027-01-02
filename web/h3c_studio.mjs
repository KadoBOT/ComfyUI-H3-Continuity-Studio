import {decorateIcon, icon, setIconLabel} from './h3c_icons.mjs?v=9c4c93a4ede6';
import {DatasetExportDialog} from './h3c_dataset_export_dialog.mjs?v=f5e913307a62';
import {LibraryManager} from './h3c_library_manager.mjs?v=68f0806d4025';
import {MediaPoolDrawer} from './h3c_media_pool.mjs?v=49334e53127e';
import {GenerationHistoryDrawer} from './h3c_generation_history.mjs?v=b12cb8ee9e28';
import {rememberDisclosures} from './h3c_switch_section.mjs?v=3555e2f9c2d9';
// The Studio: the page's one full-window view of a Timeline. While open it holds the editor's regions, and the linked
// Story's actions, story and files, in its own layout, and it gives each one back to the place it came from when it
// closes, opens another Timeline or the Timeline's Story changes. Its Story page edits the Story node's inputs.
import { classifyRenderFailure, estimateRemainingMs, formatDuration, formatRenderFailureForCopy, liveBadge, normalizeRenderFailure, progressText, watchStatus } from './h3c_render_watch.mjs?v=d0f0d995ed54';
import { isBatchActive, isBatchFailed, isBatchNotice, isBatchPaused, isBatchPausedOnError, isBatchRecoverable } from './h3c_batch_client.mjs?v=4c2258147f68';
import { stillBatchProgressText, stillBatchProgressValue } from './h3c_still_batch.mjs?v=0f449b65b589';
import { templateRow } from './h3c_templates.mjs?v=f06546885f92';
import { ideaImagesRow } from './h3c_idea_images.mjs?v=a105cc5694a8';
import { formatCastChanges } from './h3c_story_client.mjs?v=db42e5830af3';
import { addBox, clampMarkers, clipAudioPitchPreserve, clipCropX, clipReverse, clipSpeed, defaultFrames, defaultStoryMeta, isLoopEnabled, isStarterBlankTimeline, joinKind, markDownstreamOutdated, newId, newSeed, parseStoryMeta, reconcileMarkers, removeBridge, renderedFrames, resolveSpatialMaskAtFrame, serialize, setAudioClipMix, setClipCropX, snapFrames, snapshotClipPlacements, soundtrackLine, soundtrackSlots, sourceFrameToTimelineOffset, timelineOffsetToSourceFrame, totalFrames, visibleFrames } from './h3c_timeline_model.mjs?v=8d5e03757ae6';
import { addPictures } from './h3c_pictures.mjs?v=74dd3e8c0b65';
import * as tracks from './h3c_tracks.mjs?v=9ff01949afc2';

import { applyVideoPitchPreserve, clampPlaybackRate, createReverseVideoStepper, draftBadge, instantPreviewBadge, partialBadge, partialTitle, previewBadge, previewLabel, previewTitle, takeTimelineFrame, takeVideoSeconds, timelineFrame, timelineOffsetToSourceFrame as partialTimelineOffsetToSourceFrame, videoButtonLabel, videoClock, videoExport, videoSeconds } from './h3c_partial_video.mjs?v=518cf47e3c98';
import { buildSequencePlaylist, hasPlayableSequence, normalizePlaybackResolution, SequencePlayer } from './h3c_sequence_player.mjs?v=2738334e2324';
import { normalizeViewerGuide, normalizeViewerZoom, SingleClipStage } from './h3c_stage_viewport.mjs?v=19b6361a6830';
import {
  ComparePlayer,
  describeCandidate,
  pickDefaultPair,
  resolvePrecedingLeadIn,
  resolveSectionCandidates,
} from './h3c_compare_player.mjs?v=65a7ee02e8ab';
import {historyShortcut} from './h3c_history.mjs?v=357d9cc23bca';
import {ensureFocusStyle, setText} from './h3c_dom.mjs?v=59dbfd6fe908';
import {ensureThemeStyle} from './h3c_theme.mjs?v=51de5e61ad5a';
import {captureFocusOrigin, focusSurface, restoreFocus} from './h3c_focus.mjs?v=6ff91d818c20';
import {bindActionButton, bindLabeledControl, bindMenuPopover, bindSplitter, bindTablist, createLiveAnnouncer, wireRadioGroup} from './h3c_a11y.mjs?v=07682f0adb7b';
import {createModalFocusManager, getActiveModalLayers, openAccessibleModalDialog} from './h3c_focus_trap.mjs?v=b350e23a78be';
import {createConfirmDialog, createPromptDialog, openConfirmDialog} from './h3c_confirm_dialog.mjs?v=5497b187c813';
import {createAsyncLock, createAsyncResource, renderAsyncStatus, runAsyncAction} from './h3c_async.mjs?v=0bfe6bac6bbe';
import {parseJSON, stringifyJSON} from './h3c_project.mjs?v=13b1a5354f5a';
import {StageTransport} from './h3c_transport.mjs?v=c8cb174ba936';
import {CHUNK_MEDIA_MODES, PatchInspector, drawMaskWithAffineTransform, formatMediaRouteCaption} from './h3c_patch_inspector.mjs?v=bc7ba44c67d5';
import {StageAnnotationsOverlay} from './h3c_stage_annotations.mjs?v=84af68d3bbc0';
import {StoryboardView} from './h3c_storyboard_view.mjs?v=87fa9075e279';
import {aspectMismatch, recommendedSize} from './h3c_video_import.mjs?v=b6c337ab4125';
import {ShortcutsModal, auditionIncomingSeam, canAuditionIncomingSeam, handleExtraStudioKey, hasOpenOverlayModal} from './h3c_shortcuts_modal.mjs?v=566bc9cda886';
import {NLE_EXPORT_URL, buildNleExportPayload} from './h3c_nle_export.mjs?v=4759ede0c05e';
import {executeMatchFrame, resolveLivePlayheadMatch} from './h3c_frame_capture.mjs?v=ea1c6d9cfd7e';
import {CACHED_REF_COPY, CONTINUOUS_EXPORT_COPY, DATASET_EXPORT_COPY, OPTIONAL_SOCKET_COPY, formatUnwiredSocketGuidance, formatUserError} from './h3c_copy.mjs?v=57ebc74834cd';
import {computeStudioCapabilities} from './h3c_timeline_sockets.mjs?v=ee9372d4ee7a';
import {scopesMatch} from './h3c_continuous_export_client.mjs?v=344fd0974f7d';
import {buildStarterClipSpec, getStarterTemplate, listStarterTemplates} from './h3c_starter_templates.mjs?v=9ca30eb61d61';
import {
  CHECKLIST_STEP_DEFS,
  applyExportSuccessToChecklist,
  applyModelPreflightToChecklist,
  applyTimelineToChecklist,
  buildSampleSequenceClipSpecs,
  countCompletedSteps,
  hasContinuingSecondClip,
  isSampleDemoTimeline,
  loadChecklistState,
  resetClipStepsForNewSequence,
  saveChecklistState,
  setChecklistCollapsed,
  setChecklistDismissed,
} from './h3c_onboarding_checklist.mjs?v=c277322cd656';
import {
  KEYMAP_PRESETS,
  SHORTCUT_MODE_OPTIONS,
  STUDIO_SHORTCUTS,
  findBindingConflicts,
  formatLabelWithShortcut,
  formatShortcutHint,
  formatShortcutItemKeys,
  isEditableTarget,
  isPlaybackScrubber,
  loadShortcutPrefs,
  matchesActionShortcut,
  matchesAltShortcut,
  matchesCharacterShortcut,
  normalizePresetId,
  normalizeShortcutMode,
  normalizeShortcutPrefs,
  resolvePrefsInput,
  saveShortcutPrefs,
  shortcutModeAnnouncement,
  shortcutsButtonLabel,
  shortcutsDialogNote,
  shouldNativeSpacePassThrough,
} from './h3c_shortcuts.mjs?v=3b3385518055';

export { STUDIO_SHORTCUTS, isEditableTarget, isPlaybackScrubber, shouldNativeSpacePassThrough };

function findActiveNestedDialog(studio) {
  const docBody = typeof document !== 'undefined' ? document.body : null;
  for (const layer of getActiveModalLayers()) {
    if (!layer || layer === studio?.focusManager) continue;
    const el = layer.getContainer?.();
    if (!el || el.hidden || el === studio?.root) continue;
    if (String(el.tagName ?? '').toUpperCase() !== 'DIALOG') continue;
    const isOpen = typeof el.open === 'boolean' ? el.open : el.getAttribute?.('open') != null;
    if (!isOpen) continue;
    if (docBody && typeof docBody.contains === 'function' && !docBody.contains(el)) continue;
    if ('isConnected' in el && !el.isConnected) continue;
    return el;
  }
  return null;
}

const LIBRARY = ['references', 'cast', 'story', 'prepare', 'pictures', 'refmods', 'assets'];
const CENTER = ['viewer', 'story', 'cast', 'assets', 'storyboard'];
const FOCUS = ['cast', 'story', 'assets', 'project'];
const CORE_HINT = 'For a moving preview, add KJNodes’ Model Preview Override before the sampler.';
const OLDER_TAKE = 'Outdated take: this clip changed after it rendered. It still plays in the full video; regenerate the clip to update it.';
const MOVING = 'Moving the take…';
const FPS = 24;
function bridgeLiveBadge(watch, boxes, bridgeId) {
  const preview = watch?.preview;
  if (!preview) return '';
  const idx = Array.isArray(boxes) ? boxes.findIndex((b) => b.id === bridgeId) : -1;
  const num = idx >= 0 ? idx + 1 : null;
  const step = preview.total > 0 ? ` · step ${preview.step} of ${preview.total}` : '';
  const etaMs = estimateRemainingMs(watch, preview);
  const time = etaMs != null && etaMs >= 500 ? ` · about ${formatDuration(etaMs)} left` : '';
  return `Live · bridge${num ? ` before clip ${num}` : ''}${step}${time}`;
}
// The Timeline frame where box `index` starts (Track Mode and visibleFrames aware).
const boxStart = (state, index) => {
  const box = state?.boxes?.[index];
  if (!box) return 0;
  return tracks.startFrame(state, box.id, (item, i) => visibleFrames(state, i));
};
const STORY_TABS = [['brief', 'Brief'], ['outline', 'Outline'], ['continuity', 'Continuity'], ['saved', 'Checkpoints']];
const REFERENCES_TABS = [['prepare', 'Prepare'], ['pictures', 'Pictures'], ['refmods', CACHED_REF_COPY.sectionTitle()]];
const STORY_FORMAT_PRESETS = ['Short film', 'Commercial', 'Trailer', 'Sci-Fi loop', 'Music video', 'Anime', 'Documentary', 'Product showcase'];
const DURATION_PRESETS = [[0, 'Auto'], [15, '15s'], [30, '30s'], [60, '60s'], [120, '120s']];
const PACING_OPTIONS = [['auto', 'Auto'], ['fast', 'Fast (2–4s)'], ['balanced', 'Balanced (4–6s)'], ['slow', 'Slow / Cinematic (6–10s)']];
const EXISTING_CLIP_MODES = [['auto', 'Auto (adapt to target, keep rendered)'], ['replace', 'Replace all unrendered'], ['keep', 'Keep clip structure']];
const PROMPT_DETAIL_OPTIONS = [['standard', 'Standard'], ['advanced', 'Advanced / Singularity']];
const DIALOGUE_MODES = [['auto', 'Auto'], ['none', 'Silent / no dialogue'], ['minimal', 'Minimal'], ['dialogue', 'Dialogue-heavy']];
const THINKING_EFFORTS = [['off', 'Off'], ['minimal', 'Minimal'], ['low', 'Low'], ['medium', 'Medium'], ['high', 'High'], ['xhigh', 'XHigh'], ['max', 'Max']];
const JOIN_BADGE_LABELS = {continue: 'Continue', transition: 'Transition', cut: 'Cut', new_scene: 'New scene'};

function normalizeThinkingEffort(value) {
  if (value === true) return 'medium';
  if (value === false || value == null) return 'off';
  const cleaned = String(value).trim().toLowerCase();
  if (!cleaned || cleaned === 'none' || cleaned === 'false' || cleaned === 'off') return 'off';
  if (cleaned === 'on' || cleaned === 'true') return 'medium';
  return THINKING_EFFORTS.some(([id]) => id === cleaned) ? cleaned : 'off';
}

function estimateStoryHint(totalSeconds, pacing, clipCount) {
  const sec = Number(totalSeconds) || 0;
  const count = Number(clipCount) || 0;
  const pacingRanges = {fast: [2, 4, 3], balanced: [4, 6, 5], slow: [6, 10, 8], auto: [3, 6, 4.5]};
  const [lo, hi, avg] = pacingRanges[pacing] ?? pacingRanges.auto;
  if (count > 0 && sec > 0) {
    const per = Math.max(1, sec / count).toFixed(1);
    return `Target ${sec}s across ${count} ${count === 1 ? 'clip' : 'clips'} (~${per}s avg, grid-snapped).`;
  }
  if (count > 0) {
    return `Target ${count} ${count === 1 ? 'clip' : 'clips'} (~${Math.round(count * lo)}–${Math.round(count * hi)}s total).`;
  }
  if (sec > 0) {
    const est = Math.max(1, Math.round(sec / avg));
    const pacingLabel = pacing === 'auto' ? `${lo}–${hi}s clips` : `${pacing} pacing (${lo}–${hi}s/clip)`;
    return `Target ${sec}s · ~${est} ${est === 1 ? 'clip' : 'clips'} at ${pacingLabel}.`;
  }
  return pacing === 'auto'
    ? 'Auto duration (up to 60s) · model picks natural clip count & lengths.'
    : `Auto duration (up to 60s) · ${pacing} pacing (${lo}–${hi}s/clip).`;
}
const STYLE_ID = 'h3cx-style';
const LAYOUT_KEY = 'h3cx-layout';
const AUDIO_SCRUB_KEY = 'h3cx-audio-scrub';
const TRACK_MIN = 168;
const ZOOM_MAX = 16;
const MOBILE_QUERY = '(max-width:600px), (max-width:1100px) and (max-height:500px)';
const CSS = `
.h3cx-inspector .h3ct-panelhead{display:flex;flex-wrap:wrap;align-items:center;gap:6px 8px;margin-bottom:8px}
.h3cx-inspector .h3ct-panelhead>.h3ct-title{flex-basis:100%;font-size:12px;line-height:1.5;color:#c3cad4}
.h3cx-inspector .h3ct-panelhead>.h3ct-grow{display:none}.h3cx-inspector .h3ct-clip-actions{flex:1 0 auto;min-width:0}.h3cx-inspector .h3ct-clip-actions>.h3ct-row{flex-wrap:nowrap;gap:2px}
.h3cx-inspector .h3ct-clip-actions .h3ct-button{padding:3px 7px;font-size:12px}
.h3cx-inspector .h3ct-clip-actions .h3ci-button:has(>.h3ci-caption){padding:3px 7px 3px 6px!important}
.h3cx-studio .h3ct-panel-tabs{flex-wrap:nowrap;overflow-x:auto;gap:0;border-bottom:1px solid #434b58;margin-bottom:10px}
.h3cx-studio .h3ct-panel-tabs [role=tab]{white-space:nowrap;border:0;border-bottom:2px solid transparent;border-radius:0;background:transparent;font-size:12px;min-height:38px;padding:6px!important}
.h3cx-studio .h3ct-panel-tabs [aria-selected=true]{border-bottom-color:#9dbef1;color:#d6e5ff;background:#293342}
.h3cx-library-nav{display:inline-flex;align-items:center;gap:2px!important;margin:0!important;padding:2px;background:#12151c;border:1px solid #2c313c;border-radius:6px;flex-wrap:nowrap!important;overflow-x:auto;scrollbar-width:none;flex:0 1 auto;min-width:0}
.h3cx-library-nav [role=tab]{border:0;border-radius:4px;background:transparent;color:var(--h3b-muted);white-space:nowrap;padding:3px 9px!important;min-height:26px;font-size:12px;font-weight:500}
.h3cx-library-nav [role=tab]:hover{color:#e8ecf2;background:#ffffff0d;filter:none}
.h3cx-library-nav [aria-selected=true]{background:var(--h3b-pressed);color:#e3edff}
.h3cx-library-nav [role=tab]:focus-visible{outline:2px solid #8fbcff;outline-offset:-2px}
.h3cx-inspector .h3ct-panel{border:0;background:transparent;padding:0}
.h3cx-inspector .h3ct-tabpanel>details,.h3cx-inspector .h3ct-audio-settings{border:0;border-top:1px solid #343a46;border-radius:0;padding:8px 0;margin:0}
.h3cx-inspector summary{font-size:13px;font-weight:500;padding:4px 0;cursor:pointer}.h3cx-inspector details[open]>summary{margin-bottom:6px}
.h3cx-inspector input:not([type=checkbox]),.h3cx-inspector select{min-width:0;width:100%;font-size:13px}
.h3cx-inspector textarea{font-size:13px;line-height:1.5}.h3ct-overlap-toggle,.h3ct-overlap-sources{display:flex;align-items:center;gap:8px;margin:12px 0}
.h3ct-overlap-row,.h3ct-overlap-row .h3ct-track-body{min-height:34px}.h3ct-overlap-mark{position:absolute;top:2px;min-height:28px;z-index:2;white-space:nowrap}
.h3cx-project-actions{gap:3px}.h3cx-track-toolbar{gap:8px}.h3cx-studio ::selection{background:#45648d;color:#fff}.h3cx-studio input,.h3cx-studio textarea{caret-color:#c5dcff}
@media(pointer:coarse){.h3cx-studio .h3ct-panel-tabs [role=tab]{min-height:44px}}
.h3cx-studio .h3ct-panel-tabs{flex:0 0 auto}
.h3cx-activity.h3cx-empty{display:none}
:root, .h3cx-studio{--h3c-text-muted:#9ca5b5;--h3c-text-subtle:#8e98ab;--h3c-icon-muted:#8892a4;--h3c-border-control:#6b768c;--h3c-state-active-border:#5b84c9}
@media (forced-colors: active){:root, .h3cx-studio{--h3c-border-control:ButtonBorder;--h3c-state-active-border:Highlight}}
.h3cx-studio{--h3b-bg:#252a33;--h3b-line:#3a414d;--h3b-hover:#2e343f;--h3b-hover-line:#4b5363;--h3b-text:#dfe3ea;--h3b-muted:#aab1bd;--h3b-accent:#3d6bb8;--h3b-accent-line:#5283d6;--h3b-pressed:#2a3a55;--h3b-pressed-line:#5b84c9;--h3c-target-min:24px;--h3c-target-coarse:44px;--h3c-target-gap:4px}
.h3cx-studio :is(.h3ct-button,.h3cs-button):not([role=tab],.h3ct-target,.h3ct-image-thumbnail,.h3ct-still){display:inline-flex;align-items:center;justify-content:center;gap:6px;min-height:28px;padding:3px 10px;
  border:1px solid var(--h3b-line);border-radius:5px;background:var(--h3b-bg);color:var(--h3b-text);font-size:13px;font-weight:500;line-height:1.25;cursor:pointer;filter:none;
  transition:background-color .15s,border-color .15s,color .15s}
.h3cx-studio :is(.h3ct-button,.h3cs-button):not([role=tab],.h3ct-target,.h3ct-image-thumbnail,.h3ct-still):hover:not(:disabled){background:var(--h3b-hover);border-color:var(--h3b-hover-line);filter:none}
.h3cx-studio :is(.h3ct-button,.h3cs-button):active:not(:disabled){background:#21252d}
.h3cx-studio :is(.h3ct-button,.h3cs-button):focus-visible{outline:2px solid #8fbcff;outline-offset:1px}
.h3cx-studio :is(.h3ct-button,.h3cs-button):disabled{opacity:.45;cursor:default}
.h3cx-studio :is(.h3ct-button,.h3cs-button):not([role=tab])[aria-pressed=true]{background:var(--h3b-pressed);border-color:var(--h3b-pressed-line);color:#e3edff}
.h3cx-studio :is(.h3ct-primary,.h3cs-primary):not(:has(>.h3ci-sr)){background:var(--h3b-accent);border-color:var(--h3b-accent-line);color:#fff}
.h3cx-studio :is(.h3ct-primary,.h3cs-primary):not(:has(>.h3ci-sr)):hover:not(:disabled){background:var(--h3b-accent-hover,#335ea6);border-color:var(--h3b-accent-hover-line,#6b97e0)}
.h3cx-studio :is(.h3ct-button,.h3cs-button).h3c-btn-danger{background:var(--h3c-danger);border-color:var(--h3c-danger-border);color:var(--h3c-text-on-accent,#fff);font-weight:600}
.h3cx-studio :is(.h3ct-button,.h3cs-button).h3c-btn-danger:hover:not(:disabled){background:var(--h3c-danger-hover);border-color:var(--h3c-danger-hover-border)}
.h3cx-studio .h3ci-button svg{width:16px;height:16px;flex:0 0 16px}
.h3cx-studio .h3ci-button:has(>.h3ci-caption){padding:3px 10px 3px 8px!important}
.h3cx-studio .h3ci-sr{position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap}
.h3cx-studio .h3ci-button:not([role=tab]):has(>.h3ci-sr){color:var(--h3b-muted);background:transparent;border-color:transparent;border-radius:5px;padding:4px!important}
.h3cx-studio .h3ci-button:not([role=tab]):has(>.h3ci-sr):not([aria-pressed=true]):not([aria-expanded=true]):hover:not(:disabled){color:#e8ecf2;background:#ffffff12;border-color:transparent}
.h3cx-studio .h3ci-button:not([role=tab]):has(>.h3ci-sr):is([aria-pressed=true],[aria-expanded=true]){color:#9dbef1;background:#9dbef11a;border-color:var(--h3c-state-active-border,#5b84c9)}
.h3cx-studio .h3ci-button.h3ct-primary:has(>.h3ci-sr){color:#8fbcff}
.h3cx-studio .h3ci-button.h3ct-primary:has(>.h3ci-sr):hover:not(:disabled){color:#c5dcff;background:#3f6fbf33}
.h3cx-studio .h3ci-button:disabled{opacity:.35}
.h3cx-studio [role=tab].h3ci-button:not([aria-selected=true]){color:#aab1bd}
.h3cx-studio .h3ct-video-pick{border-left-width:4px}
.h3cx-studio :is(.h3cx-history-list,.h3cx-mobile-more) .h3ct-button{justify-content:flex-start;text-align:left}
.h3cx-studio .h3cx-mobile-nav .h3ct-button{min-height:44px;padding:8px 2px;border-color:transparent;background:transparent;font-size:12px;white-space:nowrap;overflow-wrap:normal}
.h3cx-studio .h3cx-mobile-nav .h3ct-button[aria-pressed=true]{background:var(--h3b-pressed);border-color:var(--h3b-pressed-line)}
@media ${MOBILE_QUERY}{.h3cx-studio :is(.h3ct-button,.h3cs-button):not([role=tab],.h3ct-target,.h3ct-image-thumbnail,.h3ct-still,.h3cx-mobile-nav .h3ct-button){min-height:44px;padding:8px 12px}}
@media(pointer:coarse){.h3cx-studio :is(.h3ct-button,.h3cs-button):not([role=tab],.h3ct-target,.h3ct-image-thumbnail,.h3ct-still){min-height:44px}}
.h3cx-studio :is(.h3cx-subtabs,.h3ct-section-tabs){display:flex;flex-wrap:wrap;gap:2px;padding:2px;border-radius:7px;background:#ffffff08;width:fit-content;max-width:100%}
.h3cx-studio :is(.h3cx-subtabs,.h3ct-section-tabs) [role=tab]{display:inline-flex;align-items:center;gap:6px;min-height:28px;padding:3px 10px!important;border:0!important;border-radius:5px;background:transparent;color:var(--h3b-muted);font-size:12px;font-weight:500;white-space:nowrap}
.h3cx-studio :is(.h3cx-subtabs,.h3ct-section-tabs) [role=tab]:hover{color:#e8ecf2;background:#ffffff0d;filter:none}
.h3cx-studio :is(.h3cx-subtabs,.h3ct-section-tabs) [role=tab][aria-selected=true]{background:var(--h3b-pressed);color:#e3edff}
.h3cx-studio :is(.h3cx-subtabs,.h3ct-section-tabs) [role=tab]:focus-visible{outline:2px solid #8fbcff;outline-offset:-2px}
.h3cx-count:empty{display:none}
.h3cx-count{min-width:18px;padding:0 5px;border-radius:9px;background:#ffffff14;color:#c9d1dd;font-size:11px;line-height:16px;text-align:center;font-variant-numeric:tabular-nums}
.h3cx-story{display:flex;flex-direction:column;align-items:stretch;gap:8px;margin-bottom:12px;max-width:820px;min-width:0}
.h3cx-story-actions{display:flex;align-items:center;flex-wrap:wrap;gap:6px}
.h3cx-story-progress-row{display:flex;align-items:center;flex-wrap:wrap;gap:8px;font-size:12px}
.h3cx-story-progress-row>.h3cx-note:empty{display:none}
.h3cx-story-progress-row progress{width:120px;flex:0 0 120px;accent-color:var(--h3b-accent)}
.h3cx-story-cast-summary{display:inline-flex;align-items:center;gap:6px;padding:3px 8px;border-radius:4px;border:1px solid #3f6b56;background:#1a2b23;color:#a8e5c3;font-size:12px}
.h3cx-story-results{display:flex;flex-direction:column;gap:6px;padding:8px 10px;border:1px solid #343a46;border-radius:6px;background:#181b22;font-size:12px}
.h3cx-story-results-title{font-weight:600;color:#c9d1dd;font-size:12px}
.h3cx-story-notes-list,.h3cx-story-suggestions-list{margin:0;padding-left:16px;display:flex;flex-direction:column;gap:3px}
.h3cx-story-notes-list{color:#e6c07b}
.h3cx-story-suggestions-list{color:#c9d1dd}
.h3cx-story-pane{display:flex;flex-direction:column;gap:12px;padding-top:12px;max-width:820px}
.h3cx-story-section{display:flex;flex-direction:column;gap:8px;padding:12px;border:1px solid #2c313c;border-radius:6px;background:#1a1d24}
.h3cx-story-section :is(select,input[type="text"],input[type="password"],input[type="number"]){min-height:30px}
.h3cx-story-section .h3cx-inputs>:is(select,input[type="text"],input[type="password"],input[type="number"]){width:100%;min-width:0;padding:4px 6px;font:inherit;color:inherit;background:var(--comfy-input-bg,#14161a);border:1px solid var(--h3c-border-control,#6b768c);border-radius:4px}
.h3cx-story-section .h3cx-inputs>.h3ct-button,.h3cx-story-pane>.h3ct-button{align-self:flex-start}
.h3cx-story-section-head{margin:0;font-size:13px;font-weight:600;color:#dfe3ea}
.h3cx-story-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:8px;align-items:end}
.h3cx-story-grid .h3cx-field input[type="number"]{width:100%;min-width:0}
.h3cx-story-grid-3{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:8px;align-items:end}
.h3cx-duration-row{display:flex;align-items:center;flex-wrap:wrap;gap:6px}
.h3cx-chip-row{display:flex;align-items:center;flex-wrap:wrap;gap:4px}
.h3cx-studio .h3cx-preset-pill{min-height:24px;padding:2px 8px;font-size:12px;border-radius:4px}
.h3cx-story-estimate{font-size:12px;color:#8fa0b8;font-variant-numeric:tabular-nums}
.h3cx-beat-list{display:flex;flex-direction:column;gap:8px}
.h3cx-beat-card{display:flex;flex-direction:column;gap:6px;padding:10px;border:1px solid #2c313c;border-radius:6px;background:#1a1d24}
.h3cx-beat-card.is-outdated{border-color:#8a6d33}
.h3cx-beat-head{display:flex;align-items:center;flex-wrap:wrap;gap:6px}
.h3cx-beat-num{font-weight:600;font-variant-numeric:tabular-nums;padding:2px 8px;min-height:24px;font-size:12px}
.h3cx-beat-pill{display:inline-flex;align-items:center;padding:1px 7px;border-radius:4px;font-size:11px;font-variant-numeric:tabular-nums;border:1px solid #343a46;background:#222630;color:#c3cad4}
.h3cx-beat-pill.is-ready{border-color:#35664e;background:#192b22;color:#8de0b2}
.h3cx-beat-pill.is-warn{border-color:#9e7830;background:#322814;color:#f0c674}
.h3cx-beat-actions{display:inline-flex;align-items:center;gap:2px;margin-left:auto;flex-wrap:wrap}
.h3cx-studio .h3ci-button.h3cx-beat-delete:not([role=tab]):has(>.h3ci-sr):hover:not(:disabled){color:#ffb3b3;background:rgba(201,84,84,.18)}
.h3cx-beat-card textarea{width:100%;min-height:48px;padding:6px 8px;font:13px/1.45 system-ui,sans-serif;color:inherit;background:#14161a;border:1px solid var(--h3c-border-control,#6b768c);border-radius:4px;resize:vertical}
.h3cx-beat-cast{display:flex;flex-wrap:wrap;gap:var(--h3c-target-gap,4px)}
.h3cx-beat-cast .h3ct-button{min-width:var(--h3c-target-min,24px);min-height:var(--h3c-target-min,24px);padding:2px 7px;font-size:11px}
.h3cx-starter-cta{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:10px;padding:10px 12px;border:1px solid #354764;border-radius:6px;background:#1a2230;color:#d6e5ff;font-size:13px}
.h3cx-starter-cta-text{flex:1 1 220px;min-width:0}
.h3cx-starter-cta-actions{display:inline-flex;align-items:center;gap:6px;flex-wrap:wrap}
.h3cx-starter-templates{display:flex;flex-direction:column;gap:6px;margin-top:2px}
.h3cx-starter-templates-head{font-size:11px;font-weight:600;letter-spacing:.02em;color:#aeb8cc}
.h3cx-starter-templates-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px}
@media (max-width:760px){.h3cx-starter-templates-grid{grid-template-columns:1fr}}
.h3cx-starter-template-card{display:flex;flex-direction:column;justify-content:space-between;align-items:flex-start;gap:4px;padding:10px 11px;border:1px solid #303746;border-radius:6px;background:#171a20;color:#e2e6f0;text-align:left;cursor:pointer;transition:background-color .15s,border-color .15s}
.h3cx-starter-template-card:hover:not(:disabled){background:#1f242e;border-color:#5373a8}
.h3cx-starter-template-card:disabled{opacity:.5;cursor:not-allowed}
.h3cx-starter-template-body{display:flex;flex-direction:column;gap:4px}
.h3cx-starter-template-title{font-size:12px;font-weight:600;color:#e8ecf5}
.h3cx-starter-template-desc{font-size:11px;line-height:1.4;color:#a7b2c6}
.h3cx-starter-template-meta{width:100%;margin-top:6px;padding-top:6px;border-top:1px solid #262c38;font-size:10.5px;line-height:1.35;color:#8e99ad}
.h3cx-checklist{flex:0 0 auto;margin:0;padding:8px 12px;border-bottom:1px solid #2b3446;background:#161c27;color:#dbe6fa;font-size:12px}
.h3cx-checklist[hidden]{display:none}
.h3cx-checklist-head{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap}
.h3cx-checklist-title-wrap{display:inline-flex;align-items:center;gap:8px;min-width:0}
.h3cx-checklist-title{font-size:12px;font-weight:600;color:#eef3ff}
.h3cx-checklist-progress{display:inline-flex;align-items:center;padding:1px 7px;border-radius:999px;background:#22304a;color:#9cc2ff;font-size:11px;font-weight:600}
.h3cx-checklist-progress.is-complete{background:#1b3829;color:#8be2b1}
.h3cx-checklist-controls{display:inline-flex;align-items:center;gap:4px}
.h3cx-checklist-steps{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px;margin-top:8px}
.h3cx-checklist-steps[hidden]{display:none}
.h3cx-checklist-step{display:flex;align-items:flex-start;justify-content:space-between;gap:8px;padding:7px 9px;border:1px solid #2b3446;border-radius:6px;background:#11151d;min-width:0}
.h3cx-checklist-step.is-done{border-color:#2c5640;background:#13211b}
.h3cx-checklist-step-main{display:flex;align-items:flex-start;gap:7px;min-width:0;flex:1 1 auto}
.h3cx-checklist-step-badge{display:inline-flex;align-items:center;justify-content:center;flex:0 0 auto;width:18px;height:18px;margin-top:1px;border-radius:999px;border:1px solid #485874;color:#aebcd6;font-size:10.5px;font-weight:700}
.h3cx-checklist-step.is-done .h3cx-checklist-step-badge{border-color:#3fa36d;background:#22543a;color:#c9f7dc}
.h3cx-checklist-step-copy{display:flex;flex-direction:column;gap:2px;min-width:0}
.h3cx-checklist-step-title{font-size:11.5px;font-weight:600;color:#e6edf9;line-height:1.25}
.h3cx-checklist-step.is-done .h3cx-checklist-step-title{color:#bcefd0}
.h3cx-checklist-step-hint{font-size:10.5px;line-height:1.3;color:#93a2bc}
.h3cx-checklist-step-action{flex:0 0 auto;padding:3px 7px;font-size:11px;white-space:nowrap}
.h3cx-sample-demo-bar{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;padding:6px 10px;border:1px solid #4f4628;border-radius:6px;background:#242014;color:#f4df9d;font-size:12px}
.h3cx-sample-demo-bar[hidden]{display:none}
.h3cx-sample-demo-bar-actions{display:inline-flex;align-items:center;gap:6px;flex-wrap:wrap}
@media (max-width:1024px){.h3cx-checklist-steps{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media (max-width:760px){.h3cx-checklist{padding:6px 8px}.h3cx-checklist-steps{grid-template-columns:1fr;gap:6px}.h3cx-checklist-step{padding:6px 8px}}
.h3cx-empty-inspector{display:flex;flex-direction:column;align-items:flex-start;gap:10px;padding:12px;border:1px solid #2b303b;border-radius:6px;background:#191d28;color:#a7b2c6;font-size:12px;line-height:1.5}
.h3cx-template-desc-hint{margin:4px 0 0;font-size:11px;color:#aeb8cc}
.h3cx-story-pane .h3cs-title{font-size:15px}
#h3cx-story-pane-outline .h3cs-heading{display:none}
.h3cx-story-pane .h3cs-part{gap:4px}
.h3cx-story-pane .h3cs-heading{text-transform:none;letter-spacing:0;font-size:12px;font-weight:600;color:#c9d1dd}
.h3cx-story-pane .h3cs-sheet{padding:10px 12px;border:1px solid #2c313c;border-radius:6px;background:#ffffff05;line-height:1.55}
.h3cx-story-pane .h3cs-suggestions>div{padding:6px 0;border-bottom:1px solid #ffffff0d}
.h3cx-story-pane .h3cs-notes{font-size:12px;gap:4px}
.h3cx-story-pane>.h3cs-library>summary{display:none}
.h3cx-story-pane>.h3cs-library{display:flex;flex-direction:column;gap:8px}
.h3cx-story-pane>.h3cs-library select{margin-top:0;max-width:420px;min-height:30px;border:1px solid var(--h3c-border-control,#6b768c);border-radius:5px}
.h3cx-story-pane>.h3cs-library .h3cs-row{margin-top:0}
.h3cx-story-page .h3cx-idea-add,.h3cx-story-page .h3cx-field>button{align-self:flex-start}
.h3cx-page[data-page=assets] .h3cx-page > details{border:0;padding:0;margin:0 0 16px;background:none}
.h3cx-page[data-page=assets] .h3cx-page > details > summary{display:none}
.h3cx-focus .h3cr-preparation{border:0;padding:0}
.h3cx-focus .h3cr-preparation>summary{display:none}
.h3cx-focus .h3cr-body{padding-top:0}
.h3cx-project-section{display:flex;flex-direction:column;gap:8px;padding:14px 0;border-top:1px solid #2c313c;max-width:760px}
.h3cx-project-section:first-child{border-top:0;padding-top:0}
.h3cx-project-section:has(> :only-child:empty){display:none}
.h3cx-project-prompt>*>.h3ct-label:first-child{display:none}
.h3cx-project-section>.h3cx-note{font-size:12px}
.h3cx-project-section>.h3cx-note:empty{display:none}
.h3cx-project-section-head{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
.h3cx-project-files{display:flex;flex-direction:column;gap:12px}
.h3cx-project-files .h3cs-row{flex-wrap:wrap}
.h3cx-project-routine{display:flex;flex-wrap:wrap;align-items:center;gap:8px}
.h3cx-project-zone{display:flex;flex-direction:column;gap:10px;padding:12px 14px;border:1px solid var(--h3c-border);border-radius:8px;background:var(--h3c-surface)}
.h3cx-project-zone-head{display:flex;flex-direction:column;gap:2px}
.h3cx-project-zone-title{margin:0;font-size:13px;font-weight:600;color:var(--h3c-text-strong)}
.h3cx-project-zone-desc{margin:0;font-size:12px;color:var(--h3c-text-muted);line-height:1.45}
.h3cx-project-zone-actions{display:flex;flex-wrap:wrap;align-items:center;gap:8px}
.h3cx-project-backups .h3cx-project-zone-actions{justify-content:space-between}
.h3cx-project-backups-primary{display:inline-flex;flex-wrap:wrap;align-items:center;gap:10px}
.h3cx-project-backups-secondary{display:inline-flex;flex-wrap:wrap;align-items:center;gap:8px}
.h3cx-project-disclosure{border:1px solid var(--h3c-border);border-radius:8px;background:var(--h3c-surface);overflow:hidden}
.h3cx-project-disclosure-summary{display:flex;align-items:center;justify-content:space-between;gap:8px;min-height:36px;padding:8px 14px;font-size:13px;font-weight:600;color:var(--h3c-text-strong);cursor:pointer;list-style:none}
.h3cx-project-disclosure-summary::-webkit-details-marker{display:none}
.h3cx-project-disclosure-summary::after{content:'▸';font-size:12px;color:var(--h3c-text-muted);transition:transform .15s}
.h3cx-project-disclosure[open]>.h3cx-project-disclosure-summary::after{transform:rotate(90deg)}
.h3cx-project-disclosure-summary:hover{background:var(--h3b-hover)}
.h3cx-project-disclosure-summary:focus-visible{outline:var(--h3c-focus-width,2px) solid var(--h3c-focus-color,#8fbcff);outline-offset:var(--h3c-focus-offset-inset,-2px)}
.h3cx-project-disclosure-body{display:flex;flex-direction:column;gap:8px;padding:10px 14px 12px;border-top:1px solid var(--h3c-border)}
.h3cx-project-danger-zone{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:12px;padding:12px 14px;border:1px solid var(--h3c-danger-surface-border);border-radius:8px;background:var(--h3c-danger-surface)}
.h3cx-project-danger-zone .h3cx-project-zone-title{color:var(--h3c-danger-text)}
.h3cx-project-danger-zone .h3cx-project-zone-desc{color:var(--h3c-text)}
.h3cx-project-danger-zone .h3c-btn-danger{flex-shrink:0}
.h3cx-project-section>button{align-self:flex-start}
.h3cx-project-notes{margin:0;padding-left:18px;color:var(--h3b-muted);font-size:12px;display:flex;flex-direction:column;gap:4px}
.h3cx-studio .h3ct-callout,.h3cx-inspector .h3ct-mode.problem{margin:0;padding:8px 10px;border:1px solid #ff8a8040;border-radius:6px;background:#ff8a8012;color:#ffc2bb;font-size:12px;line-height:1.5}
.h3cx-studio :is(.h3ct-label,.h3ct-section-heading,.h3sw-subhead,.h3ck-heading,.h3cs-heading){text-transform:none;letter-spacing:0;font-size:12px}
.h3cx-studio :is(.h3ct-section-heading,.h3sw-subhead,.h3ck-heading){font-weight:600;color:#c9d1dd}
:is(.h3cx-inspector,.h3cx-project-section) .h3ct-field{display:flex;align-items:center;gap:8px;margin:4px 0;font-size:12px;min-width:0}
:is(.h3cx-inspector,.h3cx-project-section) .h3ct-field>.h3ct-label{flex:0 0 92px;text-transform:none;letter-spacing:0;font-size:12px;color:var(--h3b-muted)}
:is(.h3cx-inspector,.h3cx-project-section) .h3ct-field>:is(input:not([type=checkbox]),select){flex:1 1 auto;width:auto!important;min-width:0}
:is(.h3cx-inspector,.h3cx-project-section) .h3ct-field>.h3ct-number{flex:0 1 120px}
:is(.h3cx-inspector,.h3cx-project-section) .h3ct-field>input[type=checkbox]{margin:0}
.h3cx-inspector .h3ct-field:has(textarea),.h3cx-inspector .h3ct-field:has(.h3ct-picture-picker){flex-direction:column;align-items:stretch}
.h3cx-inspector .h3ct-field:has(textarea)>.h3ct-label{flex:none}
.h3cx-inspector :is(input:not([type=checkbox]),select){min-height:28px;padding:3px 8px;border-radius:5px}

.h3cx-studio { position: fixed; inset: 0; z-index: 1500; display: flex; flex-direction: column; outline: none;
  overflow: hidden; overflow: clip; background: #15171c; color: var(--input-text, #ddd); font: 14px/1.45 system-ui, sans-serif; }
.h3cx-studio * { box-sizing: border-box; }
.h3cx-studio[hidden], .h3cx-studio [hidden] { display: none !important; }
.h3c-dialog.h3cx-new-project[open] { width: min(620px, calc(100vw - 24px)); max-width: min(620px, calc(100vw - 24px)); max-height: calc(100dvh - 24px); }
.h3cx-new-project .h3cx-field { margin: 4px 0; }
.h3cx-new-project .h3c-dialog-body p { margin: 0; }
.h3cx-bar { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; padding: 6px 10px;
  background: #1d2027; border-bottom: 1px solid #2c313c; }
.h3cx-name { font-weight: 600; white-space: nowrap; }
.h3cx-project-trigger { display: inline-flex; align-items: center; gap: 4px; max-width: 240px; min-height: 28px;
  padding: 3px 8px; border: 1px solid transparent; border-radius: 5px; background: transparent;
  color: var(--h3b-text, #dfe3ea); font-weight: 600; cursor: pointer; text-align: left; }
.h3cx-project-trigger:hover:not(:disabled) { background: #252a33; border-color: #2c313c; }
.h3cx-project-trigger:focus-visible { outline: 2px solid #8fbcff; outline-offset: 1px; }
.h3cx-project-trigger.h3cx-name-plain, .h3cx-project-trigger:disabled { cursor: default; opacity: 1;
  padding: 3px 2px; background: transparent; border-color: transparent; }
.h3cx-name-label { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; }
.h3cx-name-chevron { flex: 0 0 auto; display: inline-flex; align-items: center; color: #aab1bd; }
.h3cx-name-chevron svg { width: 14px; height: 14px; }
.h3cx-slot { display: flex; align-items: center; gap: 6px; min-width: 0; }
.h3cx-grow { flex: 1 1 auto; }
.h3cx-progress { color: #aab1bd; white-space: nowrap; }
.h3cx-main { flex: 1 1 auto; min-height: 0; display: grid; grid-template-columns: var(--h3cx-pool) var(--h3cx-lib) minmax(0, 1fr) var(--h3cx-insp); position: relative;
  --h3cx-pool-min: 272px; --h3cx-lib-min: 256px; --h3cx-insp-min: 346px;
  --h3cx-pool: clamp(var(--h3cx-pool-min), var(--h3cx-pool-w, var(--h3cx-pool-min)), 40vw);
  --h3cx-lib: clamp(var(--h3cx-lib-min), var(--h3cx-lib-w, var(--h3cx-lib-min)), 40vw);
  --h3cx-insp: clamp(var(--h3cx-insp-min), var(--h3cx-insp-w, var(--h3cx-insp-min)), 40vw); }
.h3cx-media-pool-hidden .h3cx-main { grid-template-columns:var(--h3cx-lib) minmax(0,1fr) var(--h3cx-insp); }
.h3cx-references-hidden .h3cx-main { grid-template-columns:var(--h3cx-pool) minmax(0,1fr) var(--h3cx-insp); }
.h3cx-inspector-hidden .h3cx-main { grid-template-columns:var(--h3cx-pool) var(--h3cx-lib) minmax(0,1fr); }
.h3cx-media-pool-hidden.h3cx-references-hidden .h3cx-main { grid-template-columns:minmax(0,1fr) var(--h3cx-insp); }
.h3cx-media-pool-hidden.h3cx-inspector-hidden .h3cx-main { grid-template-columns:var(--h3cx-lib) minmax(0,1fr); }
.h3cx-references-hidden.h3cx-inspector-hidden .h3cx-main { grid-template-columns:var(--h3cx-pool) minmax(0,1fr); }
.h3cx-media-pool-hidden.h3cx-references-hidden.h3cx-inspector-hidden .h3cx-main { grid-template-columns:minmax(0,1fr); }
.h3cx-sidebar-head { display:flex; align-items:center; justify-content:space-between; gap:8px; margin-bottom:6px; flex-shrink:0; }
.h3cx-sidebar-head > .h3cx-title { min-width:0; }
.h3cx-studio .h3cx-sidebar-close { flex:0 0 auto; min-width:26px; min-height:26px; padding:3px !important; }
.h3cx-center { display:flex; flex-direction:column; min-width:0; min-height:0; }
.h3cx-center > .h3cx-player, .h3cx-center > .h3cx-focus { flex:1 1 auto; }
.h3cx-player { display: flex; flex-direction: column; gap: 6px; min-width: 0; min-height: 0; overflow-y:auto; padding: 8px 10px; }
.h3cx-player > * { flex-shrink:0; }
.h3cx-inspector { display: flex; flex-direction: column; gap: 6px; min-width:0; min-height: 0; overflow-y: auto; padding: 8px 10px;
  background: #1a1c22; border-left: 1px solid #2c313c; }
.h3cx-switch { display: flex; align-items: center; gap: 4px; flex-wrap: wrap; }
.h3cx-switch-track { display: inline-flex; align-items: center; gap: 2px; padding: 2px; border-radius: 7px;
  background: #101217; border: 1px solid #2c313c; max-width: 100%; }
.h3cx-studio .h3cx-switch-track .h3ct-button { min-height: 24px; padding: 2px 7px; border: 1px solid transparent;
  border-radius: 5px; background: transparent; color: var(--h3b-muted); font-size: 11.5px; font-weight: 500;
  white-space: nowrap; }
.h3cx-studio .h3cx-switch > .h3ct-button { min-height: 26px; padding: 2px 7px; font-size: 11.5px; white-space: nowrap; }
.h3cx-studio .h3cx-switch-track .h3ct-button:not([aria-pressed="true"]):hover:not(:disabled) { color: #e8ecf2; background: #ffffff0d; border-color: transparent; }
.h3cx-studio .h3cx-switch-track .h3ct-button[aria-pressed="true"],
.h3cx-studio .h3cx-switch-track .h3ct-button[aria-pressed="true"]:hover:not(:disabled) { background: var(--h3b-pressed);
  border-color: var(--h3b-pressed-line); color: #e3edff; }
.h3cx-studio .h3cx-switch-track .h3ct-button:focus-visible { outline: 2px solid #8fbcff; outline-offset: -2px; }
.h3cx-studio .h3cx-bridge-view { min-height: 28px; padding: 2px 10px; font-size: 12px; white-space: nowrap; }
.h3cx-export-status { display:flex; align-items:center; flex-wrap:wrap; gap:8px; margin:0; overflow-wrap:anywhere; }
.h3cx-export-status progress { width:80px; flex:0 0 80px; accent-color:var(--h3b-accent); }
.h3cx-export-menu-wrap { position:relative; display:inline-flex; align-items:center; }
.h3cx-studio .h3cx-export-menu-btn { min-height:28px; padding:2px 10px; font-size:12px; white-space:nowrap; }
.h3cx-studio .h3cx-export-menu-btn.is-busy { border-color:#5b84c9; color:#e3edff; }
.h3cx-export-menu { position:absolute; top:calc(100% + 4px); left:0; z-index:45; min-width:210px;
  display:flex; flex-direction:column; gap:2px; padding:4px; border-radius:8px;
  background:#181b22; border:1px solid #303848; box-shadow:0 12px 28px rgba(0,0,0,.55); }
.h3cx-studio .h3cx-export-menu-item { width:100%; justify-content:flex-start; text-align:left;
  min-height:30px; padding:5px 10px; border:1px solid transparent; border-radius:6px;
  background:transparent; color:#e6eaf2; font-size:12px; white-space:nowrap; }
.h3cx-studio .h3cx-export-menu-item:hover:not(:disabled) { background:#272d3a; border-color:#3a4457; }
.h3cx-studio .h3cx-export-menu-item:focus-visible { outline:2px solid #8fbcff; outline-offset:-2px; }
.h3cx-tools-wrap { position:relative; display:inline-flex; align-items:center; flex:0 0 auto; }
.h3cx-tools-wrap[hidden] { display:none !important; }
.h3cx-studio .h3ct-button.h3cx-tools-btn { min-height:28px; padding:3px 10px; font-size:12px; font-weight:500; white-space:nowrap;
  background:#1c212a; border:1px solid var(--h3c-border-control, #6b768c); border-radius:6px; color:#e6eaf2; }
.h3cx-studio .h3ct-button.h3cx-tools-btn:hover:not(:disabled) { background:#272d3a; border-color:var(--h3c-text-subtle, #8e98ab); }
.h3cx-studio .h3ct-button.h3cx-tools-btn[aria-expanded="true"],
.h3cx-studio .h3ct-button.h3cx-tools-btn.is-active { background:#232a36; border-color:var(--h3c-state-active-border, #5b84c9); color:#e3edff; }
.h3cx-tools-menu { position:absolute; top:0; left:0; z-index:55; min-width:212px;
  display:flex; flex-direction:column; gap:2px; padding:6px; border-radius:8px;
  background:#161b22; border:1px solid #303848; box-shadow:0 16px 36px rgba(0,0,0,.62); }
.h3cx-tools-menu[hidden] { display:none !important; }
.h3cx-studio .h3cx-tools-menu .h3cx-tools-item { width:100%; display:flex; align-items:center; justify-content:space-between; gap:10px;
  text-align:left; min-height:40px; padding:6px 10px; border:1px solid transparent; border-radius:6px;
  background:transparent; color:#e6eaf2; box-shadow:none; }
.h3cx-studio .h3cx-tools-menu .h3cx-tools-item[hidden] { display:none !important; }
.h3cx-studio .h3cx-tools-menu .h3cx-tools-item:hover:not(:disabled) { background:#21262d; border-color:#303848; }
.h3cx-studio .h3cx-tools-menu .h3cx-tools-item:focus-visible { outline:2px solid #8fbcff; outline-offset:-2px; }
.h3cx-studio .h3cx-tools-menu .h3cx-tools-item[aria-current="page"] { background:#1f2937; border-color:#3d6bb8; }
.h3cx-tools-item-meta { flex:1 1 auto; display:flex; flex-direction:column; align-items:flex-start; text-align:left; gap:2px; min-width:0; }
.h3cx-tools-item-title { font-size:12px; font-weight:500; color:#e6edf3; line-height:1.25; }
.h3cx-tools-item-hint { font-size:11px; color:#8b949e; line-height:1.2; }
.h3cx-tools-item-badge { flex:none; font-size:10px; color:var(--h3c-text-muted, #9ca5b5); padding:1px 6px; border-radius:4px;
  background:#0d1117; border:1px solid var(--h3c-border-control, #6b768c); }
.h3cx-assistants-wrap { position:relative; display:inline-flex; align-items:center; flex:0 0 auto; }
.h3cx-studio .h3ct-button.h3cx-assistants-btn { min-height:28px; padding:3px 9px; font-size:12px; font-weight:500; white-space:nowrap;
  display:inline-flex; align-items:center; gap:5px;
  background:#1c212a; border:1px solid var(--h3c-border-control, #6b768c); border-radius:6px; color:#e6eaf2; }
.h3cx-studio .h3ct-button.h3cx-assistants-btn svg { width:14px; height:14px; flex:0 0 14px; }
.h3cx-studio .h3ct-button.h3cx-assistants-btn:hover:not(:disabled) { background:#272d3a; border-color:var(--h3c-text-subtle, #8e98ab); }
.h3cx-studio .h3ct-button.h3cx-assistants-btn[aria-expanded="true"] { background:var(--h3b-pressed, #2a3a55);
  border-color:var(--h3c-state-active-border, #5b84c9); color:#e3edff; }
.h3cx-assistants-menu { position:absolute; top:0; left:0; z-index:56;
  min-width:300px; max-width:min(360px, calc(100vw - 16px)); max-height:min(78vh, 620px); overflow-y:auto;
  display:flex; flex-direction:column; gap:2px; padding:6px; border-radius:8px;
  background:#161b22; border:1px solid #303848; box-shadow:0 16px 36px rgba(0,0,0,.62); }
.h3cx-assistants-menu[hidden] { display:none !important; }
.h3cx-assistants-group-label { flex:0 0 auto; font-size:11px; font-weight:600; letter-spacing:.05em; text-transform:uppercase;
  color:var(--h3c-text-muted, #9ca5b5); padding:6px 10px 3px; user-select:none; }
.h3cx-assistants-sep { height:1px; background:#2a3140; margin:4px 8px; flex:0 0 auto; }
.h3cx-studio .h3cx-assistants-menu .h3cx-assistants-item { flex:0 0 auto; width:100%; display:flex; align-items:flex-start; justify-content:flex-start; gap:10px;
  text-align:left; min-height:40px; padding:6px 10px; border:1px solid transparent; border-radius:6px;
  background:transparent; color:#e6eaf2; box-shadow:none; }
.h3cx-studio .h3cx-assistants-menu .h3cx-assistants-item:hover:not(:disabled) { background:#21262d; border-color:#303848; }
.h3cx-studio .h3cx-assistants-menu .h3cx-assistants-item:focus-visible { outline:2px solid #8fbcff; outline-offset:-2px; }
.h3cx-studio .h3cx-assistants-menu .h3cx-assistants-item:disabled { opacity:.62; cursor:not-allowed; }
.h3cx-assistants-item-icon { flex:0 0 18px; width:18px; height:18px; margin-top:1px; color:#8fbcff;
  display:inline-flex; align-items:center; justify-content:center; }
.h3cx-assistants-item-icon svg { width:16px; height:16px; }
.h3cx-assistants-item:disabled .h3cx-assistants-item-icon { color:var(--h3c-text-muted, #9ca5b5); }
.h3cx-assistants-item-meta { flex:1 1 auto; display:flex; flex-direction:column; align-items:flex-start; text-align:left; gap:2px; min-width:0; }
.h3cx-assistants-item-title { font-size:12px; font-weight:500; color:#e6edf3; line-height:1.25; }
.h3cx-assistants-item-desc { font-size:11px; color:var(--h3c-text-muted, #9ca5b5); line-height:1.25; }
.h3cx-assistants-item-reason { font-size:11px; color:var(--h3c-warning-text, #f5cf82); line-height:1.25; }
.h3cx-assistants-footer { flex:0 0 auto; margin-top:4px; padding:6px 10px 4px; border-top:1px solid #2a3140;
  font-size:11px; color:var(--h3c-text-muted, #9ca5b5); line-height:1.3; }
@media (pointer:coarse) { .h3cx-studio .h3cx-assistants-menu .h3cx-assistants-item { min-height:44px; } }
@media (forced-colors: active) {
  .h3cx-assistants-menu { border:1px solid CanvasText; }
  .h3cx-studio .h3cx-assistants-menu .h3cx-assistants-item:focus-visible { outline:2px solid Highlight; }
}
.h3cx-export-dialog { background:var(--h3c-surface,#1d2027); color:var(--h3c-text,#dfe3ea); border:1px solid var(--h3c-border-strong,#414754); border-radius:var(--h3c-dialog-radius,12px);
  padding:0; max-width:640px; width:min(640px, 92vw); box-shadow:var(--h3c-dialog-shadow,0 20px 60px rgba(0,0,0,.6)); overflow:hidden; }
.h3cx-export-dialog.h3cx-export-modal { max-width:660px; width:min(660px, 92vw); }
.h3cx-export-dialog.h3cx-export-modal[open] { display:flex; flex-direction:column; max-height:min(92vh, 660px); }
.h3cx-export-dialog::backdrop { background:var(--h3c-backdrop,rgba(10,14,21,.75)); backdrop-filter:var(--h3c-backdrop-blur,blur(2px)); }
.h3cx-export-header { display:flex; align-items:center; justify-content:space-between; gap:12px; flex:0 0 auto;
  padding:14px 18px; background:var(--h3c-surface,#1d2027); border-bottom:1px solid var(--h3c-border-strong,#414754); }
.h3cx-export-modal .h3cx-export-header { padding:16px 20px 10px; border-bottom:0; }
.h3cx-export-dialog h2, .h3cx-export-dialog h3 { margin:0; font-size:17px; font-weight:600; color:var(--h3c-text-strong,#f0f3f8); }
.h3cx-export-section h3 { font-size:13px; margin-bottom:6px; }
.h3cx-export-tabs { flex:0 0 auto; display:flex; align-items:center; gap:20px; padding:0 20px;
  overflow-x:auto; overscroll-behavior-x:contain; scrollbar-width:none;
  border-bottom:1px solid var(--h3c-border-strong,#2c313c); background:var(--h3c-surface,#1d2027); }
.h3cx-export-tabs::-webkit-scrollbar { display:none; }
.h3cx-export-tab { position:relative; flex:0 0 auto; display:inline-flex; align-items:center; gap:6px; min-height:var(--h3c-target-min,24px); padding:6px 0 10px; border:0;
  border-bottom:2px solid transparent; margin-bottom:-1px; background:transparent;
  color:var(--h3b-muted,#8b95a5); font:500 13px/1.25 system-ui,-apple-system,sans-serif; cursor:pointer; white-space:nowrap; }
.h3cx-export-tab:hover { color:#dfe3ea; }
.h3cx-export-tab[aria-selected="true"] { color:var(--h3c-text-strong,#f0f3f8); border-bottom-color:var(--h3c-state-active-border,#5b84c9); }
.h3cx-export-tab:focus-visible { outline:2px solid var(--h3c-focus-color,#8fbcff); outline-offset:2px; border-radius:4px; }
.h3cx-export-tab-indicator { display:inline-flex; align-items:center; gap:4px; font-size:10px; font-weight:500;
  letter-spacing:.02em; color:var(--h3c-accent,#adc6ff); }
.h3cx-export-tab-indicator[hidden] { display:none !important; }
.h3cx-export-tab-spinner { width:11px; height:11px; border-radius:50%; border:2px solid rgba(173,198,255,.28);
  border-top-color:var(--h3c-accent,#adc6ff); animation:h3cx-export-spin .8s linear infinite; flex:none; }
@keyframes h3cx-export-spin { to { transform:rotate(360deg); } }
@media (prefers-reduced-motion: reduce) {
  .h3cx-export-tab-spinner { animation:none; }
}
@media (max-width: 520px) {
  .h3cx-export-tabs { flex-wrap:wrap; gap:4px 12px; padding:0 12px; }
  .h3cx-export-tab { padding:6px 0 8px; margin-bottom:0; }
}
@media (pointer: coarse) {
  .h3cx-export-tab { min-height:var(--h3c-target-coarse,44px); }
}
.h3cx-export-body { padding:16px 18px; display:flex; flex-direction:column; gap:14px; max-height:calc(92vh - 56px); overflow-y:auto; }
.h3cx-export-modal .h3cx-export-body { flex:1 1 auto; min-height:0; max-height:none; padding:16px 20px; overflow-y:auto; }
.h3cx-export-panel { display:flex; flex-direction:column; gap:14px; }
.h3cx-export-panel[hidden] { display:none !important; }
.h3cx-export-panel .h3cx-autosave-row.is-disabled,
.h3cx-export-section .h3cx-autosave-row.is-disabled { opacity:.55; cursor:not-allowed; }
.h3cx-export-warning { display:flex; align-items:flex-start; gap:8px; padding:9px 12px; border-radius:8px;
  border:1px solid rgba(245,158,11,.35); background:rgba(245,158,11,.10); color:#fde68a; font-size:12px; line-height:1.45; }
.h3cx-export-warning[hidden] { display:none !important; }
.h3cx-export-warning-icon { flex:0 0 auto; color:#fbbf24; font-weight:700; line-height:1.35; }
.h3cx-export-scope-note { margin:0; padding:8px 12px; border-radius:8px;
  border:1px solid var(--h3c-border,#2c313c); background:var(--h3c-surface-recessed,#12151b);
  color:var(--h3b-muted,#aab1bd); font-size:12px; line-height:1.45; }
.h3cx-export-dialog .h3ct-button.h3cx-export-close,
.h3cx-studio .h3cx-export-dialog .h3ct-button.h3cx-export-close,
.h3cx-studio .h3cx-export-close { min-width:30px; min-height:30px; padding:0 6px; border:1px solid transparent;
  background:transparent; color:var(--h3b-muted,#aab1bd); font-size:18px; line-height:1; border-radius:var(--h3c-control-radius,6px); }
.h3cx-export-dialog .h3ct-button.h3cx-export-close:hover:not(:disabled),
.h3cx-studio .h3cx-export-dialog .h3ct-button.h3cx-export-close:hover:not(:disabled),
.h3cx-studio .h3cx-export-close:hover { background:var(--h3b-hover,#2e343f); border-color:transparent; color:var(--h3c-text-strong,#f0f3f8); }
.h3cx-export-grid { display:grid; grid-template-columns:repeat(2, minmax(0, 1fr)); gap:12px; margin:0; }
.h3cx-export-field { display:flex; flex-direction:column; gap:5px; min-width:0; font-size:12px; font-weight:500; color:#c2c6d6; }
.h3cx-export-field-wide { grid-column:1 / -1; }
.h3cx-export-crop-pan { display:flex; align-items:center; gap:8px; width:100%; }
.h3cx-export-crop-pan input[type="range"] { flex:1 1 auto; min-width:0; }
.h3cx-export-field.is-disabled { opacity:.55; }
.h3cx-export-field select, .h3cx-export-field input { width:100%; min-width:0; box-sizing:border-box; height:34px; background:var(--h3c-surface-recessed,#12151b); color:var(--h3c-text,#dfe3ea);
  border:1px solid var(--h3c-border-control,#6b768c); border-radius:var(--h3c-control-radius,6px); padding:0 10px; font-size:13px; color-scheme:dark; }
.h3cx-export-field select:disabled, .h3cx-export-field input:disabled { cursor:not-allowed; color:#8c909f; }
@media (max-width: 520px) {
  .h3cx-export-grid { grid-template-columns:minmax(0, 1fr); }
}
.h3cx-export-section { border-top:1px solid var(--h3c-border-strong,#414754); padding-top:12px; margin-top:2px; display:flex; flex-direction:column; gap:10px; }
.h3cx-export-foot { flex:0 0 auto; display:flex; flex-direction:column; gap:8px; padding:12px 20px;
  border-top:1px solid var(--h3c-border-strong,#414754); background:var(--h3c-surface-low,#151820); }
.h3cx-export-foot-row { display:flex; align-items:center; justify-content:space-between; gap:12px; flex-wrap:wrap; }
.h3cx-export-actions { display:flex; flex-wrap:wrap; justify-content:flex-end; gap:8px; align-items:center; flex:0 0 auto; }
.h3cx-export-actions [hidden] { display:none !important; }
.h3cx-export-footer { border-top:1px solid var(--h3c-border-strong,#414754); padding-top:12px; display:flex; flex-direction:column; gap:10px; }
.h3cx-export-status-line { margin:0; font-size:12px; color:var(--h3b-muted,#aab1bd); flex:1 1 200px; min-width:0; }
.h3cx-export-status-line.is-error { color:#ffb4ab; }
.h3cx-export-progress { width:100%; height:6px; accent-color:var(--h3b-accent); border-radius:999px; }
.h3cx-export-results { display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:8px 14px;
  padding:8px 12px; border-radius:8px; background:var(--h3c-surface-recessed,#12151b); border:1px solid var(--h3c-border-strong,#414754); font-size:12px; }
.h3cx-export-results:empty { display:none; }
.h3cx-export-results a { color:#adc6ff; text-decoration:none; }
.h3cx-export-results a:hover { text-decoration:underline; }
.h3cx-export-queue { border-top:1px solid var(--h3c-border-strong,#414754); padding-top:12px; display:flex; flex-direction:column; gap:10px; }
.h3cx-export-queue-head { display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap; }
.h3cx-export-queue-title-wrap { display:inline-flex; align-items:center; gap:8px; }
.h3cx-export-queue-title { margin:0; font-size:13px; font-weight:600; color:var(--h3c-text-strong,#f0f3f8); }
.h3cx-export-queue-count { font-size:11px; color:var(--h3b-muted,#aab1bd); padding:1px 7px; border-radius:999px;
  border:1px solid var(--h3c-border,#2c313c); background:var(--h3c-surface-recessed,#12151b); }
.h3cx-export-queue-controls { display:inline-flex; align-items:center; gap:8px; flex-wrap:wrap; }
.h3cx-export-queue-controls .h3ct-button { min-height:var(--h3c-target-min,24px); }
.h3cx-export-queue-list { list-style:none; margin:0; padding:0; display:flex; flex-direction:column; gap:6px; max-height:190px; overflow-y:auto; }
.h3cx-export-queue-empty { margin:0; font-size:12px; color:var(--h3b-muted,#aab1bd); padding:8px 10px;
  border-radius:6px; border:1px dashed var(--h3c-border,#2c313c); background:var(--h3c-surface-recessed,#12151b); }
.h3cx-export-queue-empty[hidden] { display:none !important; }
.h3cx-export-queue-loading { margin:0; font-size:12px; color:var(--h3b-muted,#aab1bd); padding:8px 10px;
  border-radius:6px; border:1px solid var(--h3c-border,#2c313c); background:var(--h3c-surface-recessed,#12151b); }
.h3cx-export-queue-loading[hidden] { display:none !important; }
.h3cx-export-queue-error-banner { display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap;
  padding:8px 10px; border-radius:6px; border:1px solid var(--h3c-warning-border); background:var(--h3c-warning-surface);
  color:var(--h3c-warning-text); font-size:12px; line-height:1.4; }
.h3cx-export-queue-error-banner[hidden] { display:none !important; }
.h3cx-export-queue-error-banner-text { flex:1 1 180px; min-width:0; overflow-wrap:anywhere; }
.h3cx-export-queue-error-banner .h3ct-button { flex:0 0 auto; min-height:var(--h3c-target-min,24px); padding:2px 9px; font-size:11px; }
.h3cx-export-queue-item { display:flex; align-items:center; justify-content:space-between; gap:10px; flex-wrap:wrap;
  padding:8px 10px; border-radius:8px; border:1px solid var(--h3c-border,#2c313c); background:var(--h3c-surface-recessed,#12151b); }
.h3cx-export-queue-meta { display:flex; flex-direction:column; gap:3px; min-width:0; flex:1 1 200px; }
.h3cx-export-queue-primary { display:flex; align-items:center; gap:8px; flex-wrap:wrap; font-size:12px; font-weight:500; color:var(--h3c-text-strong,#f0f3f8); }
.h3cx-export-queue-details { font-size:11px; color:var(--h3b-muted,#aab1bd); }
.h3cx-export-queue-error { font-size:11px; color:var(--h3c-danger-text,var(--h3b-error)); overflow-wrap:anywhere; }
.h3cx-export-queue-badge { display:inline-flex; align-items:center; font-size:10px; font-weight:600; text-transform:uppercase;
  letter-spacing:.04em; padding:1px 6px; border-radius:999px; border:1px solid var(--h3c-border-strong,#414754);
  color:var(--h3c-text,#dfe3ea); background:var(--h3c-surface,#1d2027); }
.h3cx-export-queue-badge[data-state="running"] { border-color:var(--h3c-state-active-border,#5b84c9); color:var(--h3c-text-strong,#f0f3f8); }
.h3cx-export-queue-badge[data-state="succeeded"] { border-color:var(--h3c-success-border,var(--h3c-border-strong)); }
.h3cx-export-queue-badge[data-state="failed"] { border-color:var(--h3c-danger-border,var(--h3c-border-strong)); }
.h3cx-export-queue-item-actions { display:inline-flex; align-items:center; gap:6px; flex-wrap:wrap; flex:0 0 auto; }
.h3cx-export-queue-item-actions .h3ct-button { min-height:var(--h3c-target-min,24px); padding:2px 8px; font-size:11px; }
.h3cx-export-queue-item-actions a.h3cx-export-link { font-size:11px; color:var(--h3c-link,var(--h3c-text-strong)); text-decoration:none; padding:2px 6px; }
.h3cx-export-queue-item-actions a.h3cx-export-link:hover { text-decoration:underline; }
@media (pointer: coarse) {
  .h3cx-export-queue-controls .h3ct-button,
  .h3cx-export-queue-item-actions .h3ct-button,
  .h3cx-export-queue-error-banner .h3ct-button { min-height:var(--h3c-target-coarse,44px); }
}
.h3cx-links { display: inline-flex; flex-wrap:wrap; align-items:center; min-width:0; max-width:100%; gap: 2px; margin-left: auto; }
.h3cx-links.h3cx-pin-menu { margin-left: 4px; gap: var(--h3c-target-gap, 4px); padding: 2px 4px; border-radius: 6px; background: #1a1c22; border: 1px solid #2c313c; }
.h3cx-links.h3cx-pin-menu .h3ct-button { min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); padding: 2px 8px; font-size: 12px; }
.h3cx-studio a.h3ci-button, .h3cx-studio a.h3ci-button:visited { position: relative; display: inline-flex; align-items: center;
  justify-content: center; gap: 5px; min-width: 28px; min-height: 28px; border: 1px solid transparent; border-radius: 5px;
  background: transparent; color: var(--h3b-muted); text-decoration: none; cursor: pointer;
  transition: background-color .15s, border-color .15s, color .15s; }
.h3cx-studio a.h3ci-button:hover { color: #e8ecf2; background: #ffffff12; border-color: transparent; text-decoration: none; }
.h3cx-studio a.h3ci-button:active { background: #21252d; }
.h3cx-studio a.h3ci-button:focus-visible { outline: 2px solid #8fbcff; outline-offset: 1px; }
.h3cx-stage { position: relative; flex: 1 1 auto; min-height: 120px; overflow: hidden;
  background: #0c0d10; border: 1px solid #2c313c; border-radius: 6px; }
.h3cx-screen { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center; color: #aab1bd; }
.h3cx-screen video, .h3cx-screen img { width: 100%; height: 100%; object-fit: contain; background: #000; }
.h3cx-stage-mask-preview { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain;
  pointer-events: none; z-index: 4; opacity: 0.45; mix-blend-mode: screen; display: block; }
.h3cx-badge { position: absolute; top: 8px; left: 8px; z-index: 5; padding: 2px 8px; border-radius: 4px; font-size: 12px;
  background: rgba(12, 13, 16, .85); pointer-events: none; }
.h3cx-stage-pip { position: absolute; top: 8px; right: 8px; z-index: 6; }
.h3cx-studio .h3cx-stage-pip { min-height: 26px; padding: 3px 9px; font-size: 11px; line-height: 1.2;
  background: rgba(16, 19, 25, .88); border-color: #3f4859; color: #e2e8f2; backdrop-filter: blur(6px); }
.h3cx-studio .h3cx-stage-pip:hover:not(:disabled) { background: rgba(34, 42, 56, .95); border-color: #678bc9; color: #fff; }
.h3cx-studio .h3cx-stage-pip[aria-pressed="true"] { background: #2a3a55; border-color: #5b84c9; color: #e3edff; }
.h3cx-live-pip { position: absolute; right: 16px; bottom: 20px; z-index: 42; width: min(360px, calc(100vw - 24px));
  display: flex; flex-direction: column; overflow: hidden; border-radius: 10px;
  background: rgba(20, 23, 30, .96); backdrop-filter: blur(12px);
  border: 1px solid #353c4a; box-shadow: 0 14px 36px rgba(0, 0, 0, .56), 0 0 0 1px rgba(255, 255, 255, .04) inset;
  color: #e6ecf5; font-size: 12px; user-select: none; }
.h3cx-live-pip.is-live { border-color: #5b3439; }
.h3cx-live-pip.is-dragging { cursor: grabbing; box-shadow: 0 18px 44px rgba(0, 0, 0, .7); }
.h3cx-live-pip-head { display: flex; align-items: center; gap: 6px; padding: 6px 8px;
  background: #181c24; border-bottom: 1px solid #2b313e; cursor: grab; touch-action: none; }
.h3cx-live-pip.is-dragging .h3cx-live-pip-head { cursor: grabbing; }
.h3cx-live-pip-dot { width: 8px; height: 8px; flex: 0 0 8px; border-radius: 50%; background: #6f7a8d; }
.h3cx-live-pip.is-live .h3cx-live-pip-dot { background: #f25f5c; box-shadow: 0 0 0 0 rgba(242, 95, 92, .65);
  animation: h3cx-pip-pulse 1.6s ease-out infinite; }
@keyframes h3cx-pip-pulse {
  0% { box-shadow: 0 0 0 0 rgba(242, 95, 92, .65); }
  70% { box-shadow: 0 0 0 6px rgba(242, 95, 92, 0); }
  100% { box-shadow: 0 0 0 0 rgba(242, 95, 92, 0); }
}
@media (prefers-reduced-motion: reduce) {
  .h3cx-live-pip.is-live .h3cx-live-pip-dot { animation: none; }
}
.h3cx-live-pip-label { flex: 1 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  font-weight: 500; font-variant-numeric: tabular-nums; color: #e4eaf4; }
.h3cx-live-pip-actions { display: inline-flex; align-items: center; gap: 4px; flex: 0 0 auto; }
.h3cx-studio .h3cx-live-pip .h3ct-button { min-height: 24px; padding: 2px 7px; font-size: 11px; line-height: 1.2; white-space: nowrap; }
.h3cx-studio .h3cx-live-pip .h3cx-live-pip-stop { background: #4d2226; border-color: #a84246; color: #ffd9d7; }
.h3cx-studio .h3cx-live-pip .h3cx-live-pip-stop:hover:not(:disabled) { background: #642b30; border-color: #cf565b; color: #fff; }
.h3cx-studio .h3cx-live-pip .h3cx-live-pip-close { min-width: 24px; padding: 2px 5px;
  background: transparent; border-color: transparent; color: #9ea7b8; }
.h3cx-studio .h3cx-live-pip .h3cx-live-pip-close:hover:not(:disabled) { background: #ffffff14; color: #fff; }
.h3cx-live-pip-progress { position: relative; height: 2px; background: #232834; overflow: hidden; flex: 0 0 2px; }
.h3cx-live-pip-progress-fill { height: 100%; width: 0%; background: #e05858; transition: width .16s linear; }
.h3cx-live-pip:not(.is-live) .h3cx-live-pip-progress-fill { background: #3d6bb8; }
.h3cx-live-pip-stage { position: relative; width: 100%; aspect-ratio: 16 / 9; max-height: 210px;
  background: #0c0d10; display: flex; align-items: center; justify-content: center; overflow: hidden; }
.h3cx-live-pip.is-idle .h3cx-live-pip-stage:not(.has-frame) { aspect-ratio: auto; min-height: 84px; padding: 14px; }
.h3cx-live-pip-media-slot { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center; }
.h3cx-live-pip-stage img, .h3cx-live-pip-stage video { width: 100%; height: 100%; object-fit: contain; display: block; background: #000; }
.h3cx-live-pip.is-idle .h3cx-live-pip-stage img, .h3cx-live-pip.is-idle .h3cx-live-pip-stage video { opacity: .45; }
.h3cx-live-pip-empty { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center;
  padding: 10px 14px; text-align: center; color: #b5bece; font-size: 12px; pointer-events: none; }
.h3cx-live-pip-stage.has-frame .h3cx-live-pip-empty { background: rgba(12, 13, 16, .42); }
.h3cx-live-pip-empty-pill { padding: 4px 10px; border-radius: 999px; background: rgba(20, 23, 30, .88);
  border: 1px solid #353c4a; color: #dce3f0; font-size: 11px; }
.h3cx-hint, .h3cx-soundtrack { margin: 0; font-size: 12px; color: #aab1bd; }
.h3cx-page { display: flex; flex-direction: column; gap: 6px; }
.h3cx-inputs { display: flex; flex-direction: column; gap: 8px; }
.h3cx-story-advanced > summary { cursor: pointer; color: #aab1bd; }
.h3cx-story-advanced > .h3cx-inputs { margin-top: 8px; }
.h3cx-field { display: flex; flex-direction: column; gap: 2px; }
.h3cx-check { flex-direction: row; align-items: center; gap: 6px; }
.h3cx-label, .h3cx-linked, .h3cx-note { color: #aab1bd; }
.h3cx-linked, .h3cx-note { margin: 0; }
.h3cx-field textarea, .h3cx-field select, .h3cx-field input[type="number"], .h3cx-field input[type="text"], .h3cx-field input[type="password"] { padding: 4px 6px; font: inherit; color: inherit;
  background: var(--comfy-input-bg, #14161a); border: 1px solid var(--h3c-border-control, #6b768c); border-radius: 4px; }
.h3cx-field textarea { width: 100%; min-height: 72px; resize: vertical; }
.h3cx-field input[type="number"] { width: 120px; }
.h3cx-template { display: flex; flex-direction: column; gap: 4px; }
.h3cx-template select { width: 100%; }
.h3cx-template-details p, .h3cx-template-folder { margin: 0; font-size: 12px; color: #aab1bd; }
.h3cx-template-folder { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; overflow-wrap: anywhere; }
.h3cx-track { display: flex; flex-direction: column; flex: 0 0 clamp(168px, var(--h3cx-track-h, min(30vh, 252px)), 60vh); min-height: 0; max-height: max(168px, 60vh); overflow-y: auto; padding: 6px 10px 8px;
  background: #1d2027; border-top: 1px solid #2c313c; }
.h3cx-track .h3ct-hint { margin-top: 4px; }
.h3cx-track .h3ct-ruler { height: 24px; }
.h3cx-track .h3ct-tick { height: 100%; }
.h3cx-track > .h3ct-lane > * { order: 7; }
.h3cx-track > .h3ct-lane > .h3ct-ruler { order: 1; }
.h3cx-track > .h3ct-lane > .h3ct-track { order: 2; }
.h3cx-track > .h3ct-lane > .h3ct-track-editor { order: 3; }
.h3cx-track > .h3ct-lane > .h3ct-stack { order: 4; }
.h3cx-track > .h3ct-lane > .h3ct-stills { order: 5; border-top: 1px solid #262b36; }
.h3cx-track > .h3ct-lane > .h3ct-audio { order: 6; }
.h3cx-bar { position:relative; z-index:20; flex: 0 0 auto; min-height: 44px; flex-wrap: nowrap; gap: 6px; padding: 4px 10px; }
.h3cx-bar > * { min-width:0; max-width:100%; }
.h3cx-bar .h3cx-slot { flex-wrap:nowrap; white-space:nowrap; }
.h3cx-name { white-space: nowrap; overflow: hidden; }
.h3cx-toasts { position:absolute; bottom:14px; left:50%; transform:translateX(-50%); z-index:46; display:flex; flex-direction:column-reverse; align-items:center; gap:6px; max-width:min(520px, calc(100vw - 400px)); pointer-events:none; }
.h3cx-studio.h3cx-timeline-expanded > .h3cx-toasts { bottom:42px; }
.h3cx-toasts > * { pointer-events:auto; max-width:100%; border-radius:8px; box-shadow:0 10px 28px rgba(0,0,0,.48); }
.h3cx-activity { flex:0 0 auto; display:flex; align-items:center; flex-wrap:wrap; gap:8px; min-height:32px; padding:6px 10px; background:var(--h3c-surface-overlay); border:1px solid var(--h3c-border-strong); font-size:12px; color:var(--h3c-text); }
.h3cx-activity.is-error { background:var(--h3c-danger-toast-surface); border-color:var(--h3c-danger-toast-border); color:var(--h3c-danger-toast-text); }
.h3cx-failure-actions { display:inline-flex; align-items:center; flex-wrap:wrap; gap:6px; flex:1 1 100%; padding-top:4px; border-top:1px solid rgba(255,255,255,.12); }
.h3cx-failure-actions[hidden] { display:none !important; }
.h3cx-delivery-queue-pill { display:inline-flex; align-items:center; flex-wrap:wrap; gap:6px; min-width:0; max-width:100%;
  padding:0 0 0 8px; border-left:2px solid var(--h3c-state-active-border);
  background:transparent; color:var(--h3c-text); font-size:11px; line-height:1.3; font-variant-numeric:tabular-nums; }
.h3cx-delivery-queue-pill[hidden] { display:none !important; }
.h3cx-delivery-queue-pill.is-ready { border-left-color:var(--h3c-success-border); }
.h3cx-delivery-queue-pill.is-warning { border-left-color:var(--h3c-warning-border); }
.h3cx-delivery-queue-pill.is-error { border-left-color:var(--h3c-danger-text); color:var(--h3c-danger-toast-text); }
.h3cx-delivery-queue-pill-dot { width:6px; height:6px; flex:0 0 6px; border-radius:50%; background:var(--h3c-accent-muted); }
.h3cx-delivery-queue-pill.is-running .h3cx-delivery-queue-pill-dot { animation:h3cx-dq-pulse 1.5s ease-in-out infinite; }
.h3cx-delivery-queue-pill.is-ready .h3cx-delivery-queue-pill-dot { background:var(--h3c-success-text); }
.h3cx-delivery-queue-pill.is-warning .h3cx-delivery-queue-pill-dot { background:var(--h3c-warning-accent); }
.h3cx-delivery-queue-pill.is-error .h3cx-delivery-queue-pill-dot { background:var(--h3c-danger-text); }
@keyframes h3cx-dq-pulse {
  0%, 100% { opacity:1; }
  50% { opacity:.35; }
}
@media (prefers-reduced-motion: reduce) {
  .h3cx-delivery-queue-pill.is-running .h3cx-delivery-queue-pill-dot { animation:none; }
}
.h3cx-delivery-queue-pill-status { display:inline-flex; align-items:center; gap:6px; min-width:0; max-width:100%; }
.h3cx-delivery-queue-pill-summary { font-weight:600; color:var(--h3c-text-strong); white-space:nowrap; }
.h3cx-delivery-queue-pill.is-error .h3cx-delivery-queue-pill-summary { color:inherit; }
.h3cx-delivery-queue-pill-progress { position:relative; width:44px; flex:0 0 44px; height:4px; border-radius:999px;
  background:var(--h3c-surface); border:1px solid var(--h3c-border); overflow:hidden; }
.h3cx-delivery-queue-pill-progress[hidden] { display:none !important; }
.h3cx-delivery-queue-pill-progress-fill { position:absolute; top:0; left:0; height:100%; width:40%; border-radius:999px;
  background:var(--h3b-accent-line); animation:h3cx-progress-slide 1.4s ease-in-out infinite; }
@media (prefers-reduced-motion: reduce) {
  .h3cx-delivery-queue-pill-progress-fill { animation:none; left:30%; }
}
.h3cx-delivery-queue-pill-detail { max-width:150px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; color:var(--h3c-text-muted); }
.h3cx-delivery-queue-pill-detail[hidden] { display:none !important; }
.h3cx-delivery-queue-pill-download { color:var(--h3c-accent-muted); font-weight:600; text-decoration:none; white-space:nowrap; }
.h3cx-delivery-queue-pill-download:hover { text-decoration:underline; }
.h3cx-delivery-queue-pill-download[hidden] { display:none !important; }
.h3cx-studio .h3cx-delivery-queue-pill-open { min-height:var(--h3c-target-min,24px); padding:2px 8px; font-size:11px; line-height:1.2; white-space:nowrap; }
@media (pointer: coarse) {
  .h3cx-studio .h3cx-delivery-queue-pill-open { min-height:var(--h3c-target-coarse,44px); }
}
.h3cx-delivery-queue-pill-dismiss { margin-left:0; }
@media (max-width: 520px) {
  .h3cx-delivery-queue-pill { width:100%; gap:6px; }
  .h3cx-delivery-queue-pill-detail { max-width:100%; }
}
.h3cx-export-status { display:flex; align-items:center; flex-wrap:wrap; gap:8px; margin:0; padding:6px 10px; background:var(--h3c-surface-overlay); border:1px solid var(--h3c-border-strong); font-size:12px; color:var(--h3c-text); overflow-wrap:anywhere; }
.h3cx-export-status-message { flex:1 1 auto; min-width:0; }
.h3cx-export-status[hidden] { display:none !important; }
.h3cx-export-status.is-error { background:var(--h3c-danger-toast-surface); border-color:var(--h3c-danger-toast-border); color:var(--h3c-danger-toast-text); }
.h3cx-studio .h3cx-export-status .h3cx-export-toast-action { flex:0 0 auto; display:inline-flex; align-items:center; justify-content:center; min-height:max(var(--h3c-target-min,24px), 26px); padding:3px 10px; border:1px solid var(--h3c-border-control); border-radius:5px; background:rgba(255,255,255,.04); color:var(--h3c-accent-muted); font-size:12px; font-weight:600; line-height:1.2; text-decoration:none; white-space:nowrap; }
.h3cx-studio .h3cx-export-status .h3cx-export-toast-action:hover:not(:disabled) { background:var(--h3c-surface-hover); color:var(--h3c-accent-text); border-color:var(--h3c-state-active-border); }
.h3cx-studio .h3cx-export-status .h3cx-export-toast-action:focus-visible { outline:var(--h3c-focus-width) solid var(--h3c-focus-color); outline-offset:var(--h3c-focus-offset); }
.h3cx-studio .h3cx-export-status.is-error .h3cx-export-toast-action { border-color:var(--h3c-danger-toast-border); color:var(--h3c-danger-toast-text); background:var(--h3c-danger-toast-action-bg); }
.h3cx-studio .h3cx-export-status.is-error .h3cx-export-toast-action:hover:not(:disabled) { background:var(--h3c-danger-toast-action-hover-bg); border-color:var(--h3c-danger-toast-action-hover-border); color:var(--h3c-danger-toast-action-hover-text); }
.h3cx-toast-dismiss { margin-left:auto; min-height:22px !important; min-width:22px !important; padding:0 6px !important; background:transparent !important; border-color:transparent !important; color:inherit !important; opacity:.82; }
.h3cx-toast-dismiss:hover:not(:disabled) { background:var(--h3c-surface-hover) !important; opacity:1; }
.h3cx-undo-toast { flex:0 0 auto; display:flex; align-items:center; gap:10px; flex-wrap:nowrap; padding:7px 12px; background:var(--h3c-surface-overlay); color:var(--h3c-text); border:1px solid var(--h3c-border-strong); font-size:12px; }
.h3cx-undo-toast[hidden] { display:none !important; }
.h3cx-undo-toast-text { flex:1 1 auto; min-width:0; color:var(--h3c-text); }
.h3cx-studio .h3cx-undo-toast-action { min-height:24px; padding:2px 8px; border:1px solid transparent; border-radius:4px; background:transparent; color:var(--h3c-accent-muted); font-size:12px; font-weight:600; }
.h3cx-studio .h3cx-undo-toast-action:hover:not(:disabled) { background:var(--h3c-surface-hover); color:var(--h3c-accent-text); border-color:var(--h3c-border-strong); }
.h3cx-studio .h3cx-undo-toast-action:focus-visible { outline:var(--h3c-focus-width) solid var(--h3c-focus-color); outline-offset:var(--h3c-focus-offset); }
.h3cx-undo-toast-dismiss { margin-left:0; }
.h3cx-status-toast { flex:0 0 auto; display:flex; align-items:center; gap:10px; flex-wrap:nowrap; padding:7px 12px; background:var(--h3c-surface-overlay); color:var(--h3c-text); border:1px solid var(--h3c-border-strong); font-size:12px; }
.h3cx-status-toast[hidden] { display:none !important; }
.h3cx-status-toast.is-error { background:var(--h3c-danger-toast-surface); border-color:var(--h3c-danger-toast-border); color:var(--h3c-danger-toast-text); }
.h3cx-status-toast-text { flex:1 1 auto; min-width:0; overflow-wrap:anywhere; }
.h3cx-status-toast-dismiss { margin-left:0; }
.h3cx-error-toast { flex:0 0 auto; display:flex; align-items:center; gap:10px; flex-wrap:nowrap; padding:7px 12px; background:var(--h3c-danger-toast-surface); color:var(--h3c-danger-toast-text); border:1px solid var(--h3c-danger-toast-border); font-size:12px; }
.h3cx-error-toast[hidden] { display:none !important; }
.h3cx-error-toast-text { flex:1 1 auto; min-width:0; color:var(--h3c-danger-toast-text); overflow-wrap:anywhere; }
.h3cx-studio .h3cx-error-toast-diagnostics { flex:0 0 auto; min-height:var(--h3c-target-min,24px); padding:2px 8px; border:1px solid var(--h3c-danger-toast-border); border-radius:4px; background:var(--h3c-danger-toast-action-bg); color:var(--h3c-danger-toast-text); font-size:11px; font-weight:600; white-space:nowrap; }
.h3cx-studio .h3cx-error-toast-diagnostics:hover:not(:disabled) { background:var(--h3c-danger-toast-action-hover-bg); border-color:var(--h3c-danger-toast-action-hover-border); color:var(--h3c-danger-toast-action-hover-text); }
.h3cx-studio .h3cx-error-toast-diagnostics:focus-visible { outline:var(--h3c-focus-width) solid var(--h3c-focus-color); outline-offset:var(--h3c-focus-offset); }
.h3cx-error-toast-dismiss { margin-left:0; }
.h3cx-notice { flex:0 0 auto; padding:0 10px; }
.h3cx-notice > .h3ct-hint { margin:6px 0; }
.h3cx-continuous-bar { display:flex; align-items:center; gap:8px; flex-wrap:wrap; padding:4px 10px; font-size:12px; color:#dfe6f2; }
.h3cx-continuous-bar[hidden] { display:none !important; }
.h3cx-continuous-note { flex:1 1 180px; min-width:0; padding:0; overflow-wrap:anywhere; }
.h3cx-continuous-cancel { flex:0 0 auto; min-height:24px; padding:2px 10px; font-size:11px; }
.h3cx-progress { white-space:normal; font-variant-numeric:tabular-nums; }
.h3cx-progress-warn { color: #f0b86c; font-weight: 500; }
.h3cx-progress-bar { position:relative; width:96px; min-width:64px; flex:0 1 96px; height:6px; border-radius:999px; background:#262c38; overflow:hidden; }
.h3cx-progress-bar-fill { height:100%; width:0%; background:#5283d6; border-radius:999px; transition:width .16s linear; }
.h3cx-progress-bar.is-warn .h3cx-progress-bar-fill { background:#e5a94c; }
.h3cx-progress-bar.is-indeterminate .h3cx-progress-bar-fill { position:absolute; top:0; left:0; width:38%; transition:none; animation:h3cx-progress-slide 1.4s ease-in-out infinite; }
@keyframes h3cx-progress-slide {
  0%, 100% { transform:translateX(0%); }
  50% { transform:translateX(163%); }
}
@media (prefers-reduced-motion: reduce) {
  .h3cx-progress-bar.is-indeterminate .h3cx-progress-bar-fill { animation:none; left:31%; width:38%; transform:none; }
}
.h3cx-conn-pill { display:inline-flex; align-items:center; gap:5px; padding:1px 8px; border-radius:999px; font-size:11px; font-weight:600; line-height:1.4; white-space:nowrap; flex:0 0 auto; font-variant-numeric:tabular-nums; }
.h3cx-conn-pill.is-reconnecting { background:#472326; border:1px solid #b84a4f; color:#ffd4d2; }
.h3cx-conn-pill.is-stalled { background:#3b2d15; border:1px solid #b58632; color:#f5cf82; }
.h3cx-title { margin:0; font-size:14px; font-weight:600; overflow-wrap:anywhere; }
.h3cx-library { min-width:0; min-height:0; overflow:auto; padding:12px; border-right:1px solid #2c313c; background:#1a1c22; }
.h3cx-slots-actions { display:flex; align-items:center; gap:6px; margin:0 0 10px; }
.h3cx-slots-manage-refs { width:100%; justify-content:center; font-size:12px !important; }
.h3cx-references-bar { display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:8px; margin-bottom:12px; }
.h3cx-references-slots-btn { flex:0 0 auto; font-size:12px !important; }
.h3cx-references-pane { display:flex; flex-direction:column; gap:10px; min-width:0; }
.h3cx-references-pane[hidden] { display:none !important; }
.h3cx-library-nav { display:flex; flex-wrap:wrap; gap:6px; margin:10px 0; }
.h3cx-library-nav button[aria-selected="true"] { background:#293e60; border-color:#729cdd; }
.h3cx-library .h3ct-row, .h3cx-library .h3cr-actions { flex-wrap:wrap; }
.h3cx-focus { display:flex; flex-direction:column; min-width:0; min-height:0; }
.h3cx-focus-head { flex:0 0 auto; display:flex; flex-wrap:wrap; align-items:center; gap:12px; padding:12px 16px; border-bottom:1px solid #2c313c; }
.h3cx-focus-body { min-height:0; overflow:auto; padding:16px; }
.h3cx-focus .h3cx-page { max-width:100%; }
.h3cx-focus .h3cc-cast { min-width:0; }
.h3cx-focus .h3cc-name { white-space:normal; overflow-wrap:anywhere; }
.h3cx-writer-message { min-width:0; overflow-wrap:anywhere; }
.h3cx-focus textarea { min-width:0; }
.h3cx-track-toolbar, .h3cx-audio-toolbar, .h3cx-text-toolbar { display:flex; flex-shrink:0; flex-wrap:wrap; align-items:center; gap:12px; margin-bottom:6px; }
.h3cx-size-match-banner { display:flex; align-items:center; gap:8px; flex-wrap:wrap; padding:7px 10px; margin-bottom:6px;
  border:1px solid #5283d6; border-radius:5px; background:#1c2c44; color:#dceaff; font-size:12px; }
.h3cx-size-match-banner[hidden], .h3cx-size-match-notice[hidden] { display:none !important; }
.h3cx-size-match-notice { display:flex; align-items:center; gap:8px; flex-wrap:wrap; padding:6px 8px; margin-bottom:8px;
  border:1px solid #486285; border-radius:5px; background:#1b2432; color:#cfdcf0; font-size:12px; }
.h3cx-size-match-text { flex:1 1 180px; min-width:0; overflow-wrap:anywhere; }
.h3cx-size-match-actions { display:inline-flex; align-items:center; gap:6px; flex-wrap:wrap; }
.h3cx-track-toolbar .h3cx-slot { flex-wrap:wrap; }
.h3cx-pane-toggles { display:inline-flex; align-items:center; gap:2px; padding-left:6px; border-left:1px solid #2c313c; flex-shrink:0; }
.h3cx-media-pool-toggle, .h3cx-library-toggle, .h3cx-timeline-toggle, .h3cx-inspector-toggle, .h3cx-gen-history-toggle { display:inline-flex; }
.h3cx-split { position:absolute; z-index:4; background:transparent; touch-action:none; }
.h3cx-split:hover, .h3cx-split:focus-visible, .h3cx-split.h3cx-dragging { background:#729cdd88; }
.h3cx-split:focus-visible { outline:var(--h3c-focus-width) solid var(--h3c-focus-color); outline-offset:var(--h3c-focus-offset-inset); }
.h3cx-split-v { top:0; bottom:0; width:7px; cursor:col-resize; }
.h3cx-split-pool { left:calc(var(--h3cx-pool) - 4px); }
.h3cx-split-lib { left:calc(var(--h3cx-pool) + var(--h3cx-lib) - 4px); }
.h3cx-media-pool-hidden .h3cx-split-lib { left:calc(var(--h3cx-lib) - 4px); }
.h3cx-split-insp { right:calc(var(--h3cx-insp) - 3px); }
.h3cx-media-pool-hidden .h3cx-split-pool { display:none; }
.h3cx-references-hidden .h3cx-split-lib { display:none; }
.h3cx-inspector-hidden .h3cx-split-insp { display:none; }
.h3cx-split-h { flex:0 0 6px; position:relative; margin:-3px 0; z-index:4; cursor:row-resize; }
.h3cx-zoom { display:inline-flex; align-items:center; gap:4px; margin-left:auto; }
.h3cx-zoom output { min-width:4ch; text-align:center; font-size:12px; color:#aab1bd; }
.h3cx-studio .h3cx-track-toolbar .h3ct-button.h3cx-mobile-edit-clip { display:none; }
.h3cx-studio button, .h3cx-studio input, .h3cx-studio select, .h3cx-studio textarea { font-size:14px; }
.h3cx-studio .h3ct-hint, .h3cx-studio .h3ct-label { font-size:12px; }
.h3cx-studio p, .h3cx-studio summary { overflow-wrap:anywhere; }
.h3cx-studio .h3ct-panel-tabs { flex-wrap:wrap; }
.h3cx-studio .h3ct-button { max-width:100%; white-space:normal; overflow-wrap:anywhere; }
.h3cx-inspector .h3ct-panel { min-width:0; }
.h3cx-inspector input, .h3cx-inspector select, .h3cx-inspector textarea { max-width:100%; }
.h3cx-project-actions { display:flex; flex-wrap:nowrap; flex-shrink:0; gap:3px; }
.h3cx-studio .h3cx-shortcuts-trigger { min-width:28px; padding:3px 8px; font:600 13px/1 ui-monospace,SFMono-Regular,Menlo,monospace; color:var(--h3b-muted); flex-shrink:0; }
.h3cx-studio .h3cx-shortcuts-trigger:hover:not(:disabled) { color:#eef3fb; }
.h3c-dialog.h3cx-history[open] { width:min(520px,calc(100vw - 24px)); max-height:80dvh; }
.h3cx-history-list { display:flex; flex-direction:column; gap:4px; margin:0; padding:0; list-style:none; }
.h3cx-history-list button { width:100%; text-align:left; padding:8px; }
.h3cx-history-list [aria-current="step"] { background:var(--h3b-pressed,#2a3a55); border-color:var(--h3b-pressed-line,#5b84c9); }
.h3cx-history-list .h3cx-future { opacity:.65; }
.h3c-dialog.h3cx-shortcuts[open] { width:min(920px,calc(100vw - 24px)); max-height:88dvh; }
.h3c-dialog-head.h3cx-shortcuts-header { display:block; flex:0 0 auto; padding:14px 18px 10px; border-bottom:1px solid var(--h3c-border,#2c313c); background:var(--h3c-surface,#1d2027); }
.h3cx-shortcuts-header .h3cx-note { margin:0; font-size:12px; }
.h3cx-shortcuts-head { display:flex; justify-content:space-between; align-items:center; gap:12px; margin-bottom:2px; }
.h3cx-shortcuts-head-actions { display:inline-flex; align-items:center; gap:8px; flex:0 0 auto; }
.h3cx-studio .h3cx-diagnostics-btn { min-height:var(--h3c-target-min,24px); padding:4px 10px; font-size:12px; font-weight:600; white-space:nowrap; }
.h3cx-shortcuts-diagnostics-status { margin:6px 0 0; padding:6px 10px; border:1px solid var(--h3c-border,#2c313c); border-radius:var(--h3c-control-radius,6px); background:var(--h3c-surface-low,#181c23); color:var(--h3c-text-strong,#f0f3f8); font-size:12px; line-height:1.35; }
.h3cx-shortcuts-diagnostics-status.is-error { border-color:var(--h3c-danger-border,#8c3b46); background:var(--h3c-danger-surface,#2d1b20); color:var(--h3c-danger-text,#ffd6dc); }
.h3cx-shortcuts-mode { display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:6px 12px;
  margin:8px 0 6px; padding:7px 10px; border:1px solid var(--h3c-border,#2c313c); border-radius:var(--h3c-control-radius,6px); background:var(--h3c-surface-low,#181c23); }
.h3cx-shortcuts-mode-label { font-size:12px; font-weight:700; letter-spacing:.03em; text-transform:uppercase; color:var(--h3c-text-muted,#9ca5b5); }
.h3cx-shortcuts-mode-group { display:inline-flex; flex-wrap:wrap; gap:6px; }
.h3cx-studio .h3cx-shortcuts-mode-group .h3ct-button.h3cx-shortcuts-mode-btn { min-height:30px; padding:4px 10px;
  border:1px solid var(--h3b-line,#3a414d); border-radius:5px; background:var(--h3b-bg,#252a33); color:var(--h3c-text,#dfe3ea); font:600 12px/1.2 system-ui,sans-serif; cursor:pointer; }
.h3cx-studio .h3cx-shortcuts-mode-group .h3ct-button.h3cx-shortcuts-mode-btn:hover:not(:disabled) { border-color:var(--h3b-pressed-line,#5b84c9); color:var(--h3c-text-strong,#f0f3f8); }
.h3cx-studio .h3cx-shortcuts-mode-group .h3ct-button.h3cx-shortcuts-mode-btn[aria-checked="true"],
.h3cx-studio .h3cx-shortcuts-mode-group .h3ct-button.h3cx-shortcuts-mode-btn[aria-checked="true"]:hover:not(:disabled) {
  background:var(--h3b-pressed,#2a3a55); border-color:var(--h3b-pressed-line,#5b84c9); color:var(--h3c-text-strong,#f0f3f8); }
.h3c-dialog-body.h3cx-shortcuts-body { display:block; flex:1 1 auto; min-height:0; overflow-y:auto; padding:12px 18px 16px;
  background-color:var(--h3c-surface,#1d2027);
  background-image:
    linear-gradient(var(--h3c-surface,#1d2027) 45%, transparent),
    linear-gradient(transparent, var(--h3c-surface,#1d2027) 55%),
    radial-gradient(farthest-side at 50% 0, rgba(0,0,0,.48), rgba(0,0,0,0)),
    radial-gradient(farthest-side at 50% 100%, rgba(0,0,0,.48), rgba(0,0,0,0));
  background-position:center top, center bottom, center top, center bottom;
  background-repeat:no-repeat;
  background-size:100% 28px, 100% 28px, 100% 12px, 100% 12px;
  background-attachment:local, local, scroll, scroll; }
.h3cx-shortcuts-body:focus-visible { outline:var(--h3c-focus-width,2px) solid var(--h3c-focus-color,#8fbcff); outline-offset:var(--h3c-focus-offset-inset,-2px); }
.h3cx-shortcuts-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(min(360px,100%),1fr)); gap:14px 24px; margin-top:0; }
.h3cx-shortcuts-section { min-width:0; }
.h3cx-shortcuts-cat { margin:0 0 6px; padding-bottom:4px; border-bottom:1px solid var(--h3c-border,#2c313c); font-size:12px; font-weight:700;
  letter-spacing:.04em; text-transform:uppercase; color:var(--h3c-text-muted,#9ca5b5); }
.h3cx-shortcuts-list { margin:0; padding:0; display:grid; grid-template-columns:fit-content(45%) minmax(0,1fr); column-gap:12px; row-gap:6px; }
.h3cx-shortcuts-row { grid-column:1 / -1; display:grid; grid-template-columns:subgrid; align-items:baseline; row-gap:4px; }
.h3cx-shortcuts-row.is-disabled .h3cx-shortcuts-desc { color:var(--h3c-text-muted,#9ca5b5); }
.h3cx-shortcuts-keys { display:flex; flex-wrap:wrap; align-items:center; gap:4px; min-width:0; max-width:100%; margin:0; }
.h3cx-shortcuts-combo { display:inline-flex; align-items:center; gap:4px; white-space:nowrap; }
.h3cx-shortcuts-keys kbd { display:inline-flex; align-items:center; justify-content:center; min-width:22px; padding:2px 6px;
  border:1px solid var(--h3c-border-strong,#414754); border-bottom-width:2px; border-radius:4px; background:var(--h3b-bg,#252a33); color:var(--h3c-text-strong,#f0f3f8);
  font:600 12px/1.2 ui-monospace,SFMono-Regular,Menlo,monospace; white-space:nowrap; }
.h3cx-shortcuts-off { display:inline-flex; align-items:center; padding:2px 7px; border:1px dashed var(--h3c-border-control,#6b768c); border-radius:4px;
  color:var(--h3c-text-muted,#9ca5b5); font-size:11px; font-weight:600; letter-spacing:.02em; }
.h3cx-shortcuts-sep, .h3cx-shortcuts-or { font-size:11px; color:var(--h3c-text-subtle,#8e98ab); }
.h3cx-shortcuts-desc { margin:0; min-width:0; text-align:left; color:var(--h3c-text,#dfe3ea); font-size:13px; overflow-wrap:break-word; }
@media(max-width:480px) {
 .h3c-dialog-head.h3cx-shortcuts-header { padding:12px 12px 8px; }
 .h3c-dialog-body.h3cx-shortcuts-body { padding:10px 12px 14px; }
 .h3cx-shortcuts-desc { text-align:left; }
}
@media(max-height:500px) {
 .h3c-dialog.h3cx-shortcuts[open] { max-height:calc(100dvh - 16px); }
 .h3c-dialog-head.h3cx-shortcuts-header { padding:8px 14px 6px; }
 .h3cx-shortcuts-head { margin-bottom:0; }
 .h3cx-shortcuts-mode { margin:4px 0 4px; padding:4px 8px; gap:4px 8px; }
 .h3c-dialog-body.h3cx-shortcuts-body { padding:8px 14px 12px; }
}
@media(max-height:440px) {
 .h3c-dialog.h3cx-shortcuts[open] { display:block; overflow-y:auto; }
 .h3c-dialog-body.h3cx-shortcuts-body { overflow-y:visible; background-image:none; }
}
.h3cx-mobile-nav, .h3cx-mobile-more { display:none; }
.h3cx-focus-body { flex:1; min-width:0; }
@media(max-width:1320px) {
 .h3cx-toasts { left:12px; right:auto; transform:none; max-width:min(460px, calc(100vw - 396px)); align-items:flex-start; }
}
@media(max-width:1240px) { .h3cx-bar .h3cx-slot { display:none; } }
@media(max-width:1150px) {
 .h3cx-main { --h3cx-lib-min:220px; --h3cx-insp-min:310px; }
 .h3cx-bar .h3cx-slot { font-size:12px; }
 .h3cx-track-toolbar { gap:6px; }
 .h3cx-track-toolbar .h3cx-slot { gap:4px; }
 .h3cx-track-toolbar .h3cx-search-slot { flex:0 1 auto; }
 .h3cx-track-toolbar .h3cti-bar.is-compact .h3cti-search-wrap { min-width:108px; width:116px; flex:1 1 116px; }
}
@media(max-width:899px) {
 .h3cx-main, .h3cx-media-pool-hidden .h3cx-main, .h3cx-references-hidden .h3cx-main, .h3cx-inspector-hidden .h3cx-main, .h3cx-media-pool-hidden.h3cx-references-hidden .h3cx-main, .h3cx-media-pool-hidden.h3cx-inspector-hidden .h3cx-main, .h3cx-references-hidden.h3cx-inspector-hidden .h3cx-main, .h3cx-media-pool-hidden.h3cx-references-hidden.h3cx-inspector-hidden .h3cx-main { grid-template-columns:minmax(0,1fr); }
 .h3cx-split-v { display:none; }
 .h3cx-inspector { display:none; }
 .h3cx-inspector-open .h3cx-inspector { display:flex; position:absolute; inset:0 0 0 auto; width:min(346px,100%); z-index:3; box-shadow:-8px 0 24px #0008; }
 .h3cx-main > .h3cgh-drawer { display:none; }
 .h3cx-gen-history-open .h3cx-main > .h3cgh-drawer { display:flex; position:absolute; inset:0 0 0 auto; width:min(346px,100%); z-index:3; box-shadow:-8px 0 24px #0008; }
 .h3cx-main > .h3cx-media-pool { display:none; }
 .h3cx-media-pool-open .h3cx-main > .h3cx-media-pool { display:flex; position:absolute; inset:0 auto 0 0; width:min(300px,100%); z-index:3; box-shadow:8px 0 24px #0008; }
 .h3cx-library { display:none; }
 .h3cx-library-open .h3cx-library { display:block; position:absolute; inset:0 auto 0 0; width:256px; z-index:2; box-shadow:8px 0 24px #0008; }
 .h3cx-bar { flex-wrap:nowrap; overflow-x:auto; scrollbar-width:none; }
 .h3cx-bar .h3cx-slot { display:none; }
 .h3cx-bar .h3cx-library-nav .h3ci-caption { display:none; }
 .h3cx-studio .h3cx-track-toolbar { flex-wrap:nowrap; overflow-x:auto; overscroll-behavior-x:contain; scrollbar-width:none; gap:6px; margin-bottom:4px; }
 .h3cx-studio .h3cx-track-toolbar > * { flex-shrink:0; }
 .h3cx-studio .h3cx-track-toolbar .h3cx-slot { flex-wrap:nowrap; }
}
@media ${MOBILE_QUERY} {
 .h3cx-studio { height:var(--h3cx-viewport-height,100dvh); top:var(--h3cx-viewport-top,0px); bottom:auto; padding-top:env(safe-area-inset-top); }
 .h3cx-bar { min-height:48px; flex-wrap:nowrap; padding:4px 10px; }
 .h3cx-bar .h3cx-library-nav, .h3cx-bar .h3cx-tools-wrap, .h3cx-tools-menu { display:none; }
 .h3cx-bar .h3cx-pane-toggles, .h3cx-bar .h3cx-library-toggle, .h3cx-bar .h3cx-timeline-toggle, .h3cx-bar .h3cx-inspector-toggle,
 .h3cx-studio .h3cx-bar .h3cx-library-toggle, .h3cx-studio .h3cx-bar .h3cx-timeline-toggle, .h3cx-studio .h3cx-bar .h3cx-inspector-toggle,
 .h3cx-studio .h3cx-references-bar .h3cx-references-slots-btn { display:none; }
 .h3cx-bar .h3cx-name { flex:1; max-width:none; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
 .h3cx-bar .h3cx-grow { display:none; }
 .h3cx-toasts { bottom:64px; left:8px; right:8px; transform:none; max-width:none; align-items:stretch; }
 .h3cx-export-status { gap:6px; }
 .h3cx-activity { min-height:0; max-height:22dvh; overflow:auto; padding:6px 10px; gap:6px; font-size:12px; }
 .h3cx-activity.is-error { max-height:36dvh; }
 .h3cx-activity.h3cx-empty { display:none; }
 .h3cx-progress-bar { width:72px; min-width:48px; flex:0 1 72px; height:5px; }
 .h3cx-conn-pill { padding:1px 6px; font-size:11px; }
 .h3cx-main { display:flex; overflow:hidden; overflow:clip; }
 .h3cx-studio .h3cx-main > .h3cx-center, .h3cx-studio .h3cx-main > .h3cx-library, .h3cx-studio .h3cx-main > .h3cx-inspector, .h3cx-studio .h3cx-main > .h3cx-media-pool, .h3cx-studio .h3cx-main > .h3cgh-drawer { display:none; }
 .h3cx-studio[data-mobile-page="viewer"] .h3cx-main > .h3cx-center, .h3cx-studio[data-mobile-page="focus"] .h3cx-main > .h3cx-center, .h3cx-studio[data-mobile-page="storyboard"] .h3cx-main > .h3cx-center { display:flex; width:100%; }
 .h3cx-studio[data-mobile-page="references"] .h3cx-main > .h3cx-library { display:block; }
 .h3cx-studio[data-mobile-page="clip"] .h3cx-main > .h3cx-inspector { display:flex; }
 .h3cx-studio[data-mobile-page="media-pool"] .h3cx-main > .h3cx-media-pool { display:flex; }
 .h3cx-studio[data-mobile-page="gen-history"] .h3cx-main > .h3cgh-drawer { display:flex; }
 .h3cx-studio .h3cx-main > .h3cx-library, .h3cx-studio .h3cx-main > .h3cx-inspector, .h3cx-studio .h3cx-main > .h3cx-media-pool, .h3cx-studio .h3cx-main > .h3cgh-drawer { position:static; width:100%; flex:1; box-shadow:none; border:0; }
 .h3cx-player { padding:8px 12px; }
 .h3cx-stage { flex:1 0 120px; }
 .h3cx-switch { gap:6px; }
 .h3cx-links { gap:4px; margin-left:0; }
 .h3cx-studio a.h3ci-button { min-width:44px; min-height:44px; }
 .h3cx-focus-head { padding:8px 12px; }
 .h3cx-focus-body { padding:12px; scroll-padding:12px; }
 .h3cx-studio .h3cx-track, .h3cx-track, .h3cx-split-h { display:none; }
 .h3cx-studio:not([data-mobile-page="timeline"]) > .h3cti-host.is-compact { display:none !important; }
 .h3cx-studio[data-mobile-page="timeline"] > .h3cti-host.is-compact { left:8px; right:8px; width:auto; max-width:none; bottom:calc(64px + env(safe-area-inset-bottom)); --h3cti-drawer-max-h:min(420px, calc(var(--h3cx-viewport-height, 100dvh) - 136px), calc(var(--h3cx-viewport-height, 100dvh) * 0.52)); }
 .h3cx-studio[data-mobile-page="timeline"] .h3cx-main { display:none; }
 .h3cx-studio[data-mobile-page="timeline"] .h3cx-track { display:flex; flex-direction:column; flex:1; min-height:0; max-height:none; padding:6px 8px; overflow-y:auto; }
 .h3cx-studio[data-mobile-page="timeline"] .h3cx-track > .h3ct-lane { flex:1 0 auto; min-height:220px; }
 .h3cx-studio .h3cx-track > .h3ct-hint:not(.problem) { display:none; }
 .h3cx-track .h3ct-lane { overscroll-behavior-x:contain; touch-action:pan-x pan-y; }
 .h3cx-track .h3ct-lane > .h3ct-stills, .h3cx-track .h3ct-lane > .h3ct-ruler,
 .h3cx-track .h3ct-lane > .h3ct-track, .h3cx-track .h3ct-lane > .h3ct-track-editor,
 .h3cx-track .h3ct-lane > .h3ct-playhead-overlay,
 .h3cx-track .h3ct-lane > .h3ct-audio { min-width:var(--h3cx-track-width,480px); }
 .h3cx-track .h3ct-lane.h3ct-has-audio-head > .h3ct-track { min-width:calc(var(--h3cx-track-width,480px) - var(--h3ct-track-head,68px)); }
 .h3cx-track .h3ct-lane > .h3ct-stack { position:sticky; left:0; width:100%; min-width:0; padding:6px 8px; box-sizing:border-box; }
 .h3cx-track .h3ct-lane > .h3ct-stack .h3ct-stack-rows { margin-left:0!important; width:100%!important; min-width:0; }
 .h3cx-track .h3ct-track { height:68px; touch-action:pan-x pan-y; }
 .h3cx-track .h3ct-audio { touch-action:pan-x pan-y; }
 .h3cx-track .h3ct-box, .h3cx-track .h3ct-audio-clip { touch-action:pan-x pan-y; }
 .h3cx-track .h3ct-audio-lane { height:56px; }
 .h3cx-track .h3ct-audio-clip { height:48px; }
 .h3cx-track .h3ct-independent .h3ct-audio-lane { height:62px; }
 .h3cx-track .h3ct-independent .h3ct-audio-clip { height:54px; }
 .h3cx-track .h3ct-handle, .h3cx-track .h3ct-audio-handle { width:min(var(--h3c-target-min, 24px), 35%); touch-action:none; }
 .h3cx-studio button:where(:not(.h3ct-bridge-mark):not(.h3ct-marker)), .h3cx-studio select, .h3cx-studio input:not([type="checkbox"]), .h3cx-studio summary, .h3cx-studio a.h3ct-link { min-height:44px; }
 .h3cx-studio button:where(:not(.h3ct-bridge-mark):not(.h3ct-marker)), .h3cx-studio summary { padding:8px 10px; }
 .h3cx-studio .h3ct-audio-lane-btn { min-width:var(--h3c-target-min,24px); min-height:var(--h3c-target-min,24px); width:var(--h3c-target-min,24px); height:var(--h3c-target-min,24px); padding:0; }
 .h3cx-studio .h3ct-still { min-height:0; padding:0; }
 .h3cx-studio .h3ct-lane .h3ci-button.h3ct-lane-action { min-height:32px; min-width:32px; padding:4px !important; }
 .h3cx-studio .h3cx-track-toolbar { position:relative; flex-wrap:nowrap; overflow-x:auto; overscroll-behavior-x:contain; scrollbar-width:none; gap:4px; margin-bottom:4px; padding-bottom:2px; }
 .h3cx-studio .h3cx-track-toolbar > * { flex-shrink:0; }
 .h3cx-studio .h3cx-track-toolbar .h3cx-slot { flex-wrap:nowrap; }
 .h3cx-studio .h3cx-track-toolbar button.h3ct-button,
 .h3cx-studio .h3cx-track-toolbar .h3ct-button { min-height:34px; padding:4px 8px; font-size:12px; }
 .h3cx-studio .h3cx-track-toolbar .h3ci-button:has(>.h3ci-sr) { min-width:34px; min-height:34px; padding:4px !important; }
 .h3cx-studio .h3ct-track-footer button.h3ct-button,
 .h3cx-studio .h3ct-track-footer .h3ct-button,
 .h3cx-studio .h3ct-track-footer .h3ci-button { min-height:34px; min-width:34px; padding:4px 8px; }
 .h3cx-studio .h3cx-track-toolbar .h3ct-button.h3cx-mobile-edit-clip { display:inline-flex; position:sticky; right:0; z-index:2; order:10; margin-left:auto; background:var(--h3b-bg,#252a33); box-shadow:-14px 0 12px -2px #1a1c22; }
 .h3cx-studio .h3cx-toasts .h3ct-button,
 .h3cx-studio .h3cx-toasts .h3cx-export-toast-action { min-height:30px; padding:3px 8px; font-size:12px; }
 .h3cx-live-pip { width:min(340px, calc(100vw - 24px)); right:12px; bottom:66px; }
 .h3cx-studio .h3cx-live-pip .h3ct-button { min-height:30px; padding:3px 8px; font-size:11px; }
 .h3cx-studio .h3cx-live-pip .h3cx-live-pip-close { min-width:30px; padding:3px 6px; }
 .h3cx-studio .h3cx-stage-pip { min-height:32px; padding:4px 10px; }
 .h3cx-studio a.h3ct-link { display:inline-flex; align-items:center; }
 .h3cx-studio input, .h3cx-studio select, .h3cx-studio textarea { font-size:16px; min-width:0; max-width:100%; }
 .h3cx-studio .h3ct-field { flex-wrap:wrap; }
 .h3cx-studio textarea { scroll-margin:12px; }
 .h3cx-new-project button, .h3cx-new-project input, .h3cx-new-project select { min-height:44px; font-size:16px; max-width:100%; }
 .h3cx-mobile-nav { display:grid; grid-template-columns:repeat(5,minmax(0,1fr)); flex:0 0 auto; gap:2px; padding:6px 4px calc(6px + env(safe-area-inset-bottom)); background:#1d2027; border-top:1px solid #343a46; }
 .h3cx-mobile-nav button { padding:10px 2px; font-size:12px; border-color:transparent; background:transparent; }
 .h3cx-mobile-nav button[aria-pressed="true"] { background:#293e60; border-color:#729cdd; }
 .h3cx-mobile-more { display:flex; flex-direction:column; gap:12px; flex:1; min-width:0; overflow:auto; padding:16px; }
 .h3cx-mobile-more-section { display:flex; flex-direction:column; align-items:stretch; gap:8px; min-width:0; }
 .h3cx-mobile-more .h3cx-project-actions { display:flex; flex-direction:column; align-items:stretch; gap:8px; padding-top:12px; border-top:1px solid var(--h3b-line, #3a414d); min-width:0; }
 .h3cx-studio .h3cx-mobile-more .h3ct-button,
 .h3cx-studio .h3cx-mobile-more .h3ci-button:not([role=tab]):has(>.h3ci-sr),
 .h3cx-studio .h3cx-mobile-more .h3ci-button:has(>.h3ci-caption),
 .h3cx-studio .h3cx-mobile-more .h3cx-project-actions .h3ct-button {
  width:100%; min-width:0; min-height:44px; padding:10px 12px !important;
  display:flex; align-items:center; justify-content:flex-start; gap:10px; text-align:left;
  background:var(--h3b-bg, #252a33); border:1px solid var(--h3b-line, #3a414d); border-radius:8px; color:var(--h3b-text, #dfe3ea);
 }
 .h3cx-studio .h3cx-mobile-more .h3ct-button:hover:not(:disabled),
 .h3cx-studio .h3cx-mobile-more .h3ci-button:not([role=tab]):has(>.h3ci-sr):hover:not(:disabled) {
  background:var(--h3b-hover, #2e343f); border-color:var(--h3b-hover-line, #4b5363); color:#e8ecf2;
 }
 .h3cx-studio .h3cx-mobile-more .h3ct-button svg { width:18px; height:18px; flex:0 0 18px; }
 .h3cx-studio .h3cx-mobile-more .h3ci-sr { position:static; width:auto; height:auto; margin:0; padding:0; overflow:visible; clip:auto; clip-path:none; white-space:normal; }
}
@media ${MOBILE_QUERY}, (pointer: coarse) {
 .h3cx-studio a.h3ci-button { min-width:44px; min-height:44px; }
 .h3cx-studio .h3ct-bridge-mark { width:14px; height:14px; min-width:0; min-height:0; padding:0; }
 .h3cx-studio .h3ct-bridge-mark::after { content:""; position:absolute; inset:-15px; }
 .h3cx-studio .h3ct-marker { width:var(--h3c-target-min, 24px); height:var(--h3c-target-min, 24px); min-width:0; min-height:0; padding:0; }
 .h3cx-studio .h3ct-marker::before { content:""; position:absolute; inset:-10px; }
 .h3cx-studio .h3cx-links.h3cx-pin-menu .h3ct-button, .h3cx-studio .h3cx-beat-cast .h3ct-button { min-height:var(--h3c-target-coarse, 44px); }
}
@media (pointer: coarse) {
 .h3cx-studio .h3cx-export-status .h3cx-export-toast-action { min-height:var(--h3c-target-coarse,44px); }
}
.h3cx-conflict-banner, .h3cx-sync-notice { flex:0 0 auto; display:flex; align-items:center; gap:8px; flex-wrap:wrap;
  padding:6px 12px; font-size:12px; border:1px solid #2c313c; }
.h3cx-conflict-banner { border-width:0 0 1px 0; background:#3b2629; color:#ffd7d2; border-bottom-color:#6b3940; }
.h3cx-persistence-banner { flex:0 0 auto; display:flex; align-items:center; justify-content:space-between; gap:10px; flex-wrap:wrap;
  padding:6px 14px; font-size:12px; background:#2c1216; color:#fecdd3; border-bottom:1px solid #6e242d; }
.h3cx-persistence-banner-main { display:flex; align-items:center; gap:8px; min-width:0; flex:1 1 240px; }
.h3cx-persistence-banner-icon { display:inline-flex; align-items:center; flex:0 0 auto; color:#fb7185; }
.h3cx-persistence-banner-icon svg { width:16px; height:16px; }
.h3cx-persistence-banner-text { min-width:0; overflow-wrap:anywhere; line-height:1.4; }
.h3cx-studio .h3cx-persistence-banner .h3ct-button.h3cx-persistence-retry { flex:0 0 auto; min-height:26px; padding:3px 10px; font-size:12px; font-weight:500;
  background:#e11d48; border-color:#e11d48; color:#fff; }
.h3cx-studio .h3cx-persistence-banner .h3ct-button.h3cx-persistence-retry:hover:not(:disabled) { background:#be123c; border-color:#be123c; color:#fff; }
.h3cx-preflight-banner { flex:0 0 auto; display:flex; flex-direction:column; gap:8px; padding:10px 14px; font-size:12px;
  background:#362226; color:#ffd9d4; border-bottom:1px solid #7a3e47; }
.h3cx-preflight-banner.is-warn { background:#352c1d; color:#ffe6bc; border-bottom-color:#7c6234; }
.h3cx-preflight-banner.is-resolved { background:#1d3328; color:#d2f6e1; border-bottom-color:#356f52; }
.h3cx-preflight-head { display:flex; align-items:center; gap:8px; flex-wrap:wrap; }
.h3cx-preflight-title { font-weight:600; flex:1 1 auto; min-width:0; }
.h3cx-preflight-actions { display:flex; align-items:center; gap:6px; flex-wrap:wrap; }
.h3cx-preflight-list { list-style:none; margin:0; padding:0; display:flex; flex-direction:column; gap:6px; max-height:180px; overflow:auto; }
.h3cx-preflight-item { display:flex; align-items:flex-start; justify-content:space-between; gap:10px; padding:6px 8px;
  background:rgba(16,18,24,.45); border:1px solid rgba(255,217,212,.16); border-radius:6px; }
.h3cx-preflight-item-body { display:flex; flex-direction:column; gap:2px; min-width:0; flex:1 1 auto; }
.h3cx-preflight-node { font-weight:600; color:#fff2f0; }
.h3cx-preflight-missing { font-family:ui-monospace,SFMono-Regular,Menlo,monospace; font-size:11px; color:#ffb8b0; word-break:break-all; }
.h3cx-preflight-choices { font-size:11px; color:#d7dfec; word-break:break-word; }
.h3cx-preflight-relink { display:flex; align-items:center; gap:6px; flex-wrap:wrap; margin-top:4px; }
.h3cx-preflight-select { flex:1 1 220px; min-width:0; max-width:100%; min-height:26px; padding:3px 8px;
  font-size:11px; font-family:ui-monospace,SFMono-Regular,Menlo,monospace; color:#eef2f8;
  background:#14171e; border:1px solid #444c5c; border-radius:4px; }
.h3cx-preflight-select:focus-visible { outline:2px solid #7aa2ff; outline-offset:1px; }
.h3cx-preflight-select:disabled { opacity:.6; cursor:not-allowed; }
.h3cx-preflight-apply { flex:0 0 auto; }
.h3cx-preflight-jump { flex:0 0 auto; align-self:center; }
.h3cx-sync-notice { background:rgba(29,43,60,.96); color:#d6e5ff; border-color:#35527a; }
.h3cx-size-match-banner { margin-bottom:0; background:rgba(28,44,68,.96); }
.h3cx-sync-notice-text { flex:1 1 auto; min-width:0; }
.h3cx-sync-notice-dismiss { margin-left:auto; min-width:var(--h3c-target-min, 24px); min-height:var(--h3c-target-min, 24px); padding:2px 6px; }
.h3cx-autosave-row, .h3cx-ai-check { display:inline-flex; align-items:center; gap:6px; font-size:12px; color:var(--h3c-text); cursor:pointer; }
.h3cx-backup-settings { display:flex; align-items:center; gap:8px 12px; flex-wrap:wrap; padding:6px 8px;
  border:1px solid var(--h3c-border); border-radius:6px; background:var(--h3c-surface-low); font-size:12px; color:var(--h3c-text); }
.h3cx-backup-field { display:inline-flex; align-items:center; gap:4px; font-size:12px; color:var(--h3c-text); }
.h3cx-backup-num { width:52px; min-height:24px; padding:2px 6px; border:1px solid var(--h3c-border-control); border-radius:4px;
  background:var(--h3c-surface-recessed); color:var(--h3c-text-strong); font-size:12px; }
.h3cx-backup-num:disabled { opacity:.5; cursor:not-allowed; }
.h3cx-cp-filters { display:flex; align-items:center; gap:6px; flex-wrap:wrap; margin-bottom:6px; }
.h3cx-cp-filter { min-height:24px; padding:2px 8px; border:1px solid var(--h3c-border-control); border-radius:999px;
  background:var(--h3c-surface-low); color:var(--h3c-text); font-size:11px; font-weight:600; cursor:pointer; }
.h3cx-cp-filter[aria-pressed="true"] { background:var(--h3b-pressed); border-color:var(--h3b-pressed-line); color:var(--h3c-accent-text); }
.h3cx-cp-row { align-items:center; flex-wrap:wrap; gap:6px; }
.h3cx-cp-meta { display:inline-flex; align-items:center; gap:6px; min-width:0; flex:1 1 auto; }
.h3cx-cp-badge { display:inline-flex; align-items:center; padding:1px 7px; border-radius:999px;
  font-size:11px; font-weight:600; letter-spacing:.02em; border:1px solid transparent; flex:0 0 auto; }
.h3cx-cp-badge--manual { background:var(--h3c-accent-surface); color:var(--h3c-accent-text); border-color:var(--h3b-pressed-line); }
.h3cx-cp-badge--auto { background:var(--h3c-success-surface); color:var(--h3c-success-text); border-color:var(--h3c-success-border); }
.h3cx-cp-badge--safety { background:var(--h3c-warning-surface); color:var(--h3c-warning-text); border-color:var(--h3c-warning-border); }
.h3cx-cp-time { font-size:11px; color:var(--h3c-text-muted); flex:0 0 auto; }
.h3cx-checkpoint-empty { display:flex; flex-direction:column; gap:8px; align-items:flex-start; padding:8px 0; }
.h3cx-key-meta { display:flex; align-items:center; gap:10px; flex-wrap:wrap; }
.h3cx-ai-options { display:flex; align-items:flex-end; gap:10px 16px; flex-wrap:wrap; }
.h3cx-ai-options > .h3cx-ai-check { min-height:30px; }
@media (max-width:1100px) and (max-height:500px) {
 .h3cx-bar { min-height:42px; padding:4px 10px; }
 .h3cx-mobile-nav { padding:4px 4px calc(4px + env(safe-area-inset-bottom)); }
 .h3cx-toasts { bottom:54px; left:8px; right:auto; transform:none; max-width:min(380px, calc(100vw - 368px)); align-items:flex-start; }
 .h3cx-studio[data-mobile-page="timeline"] .h3cx-track { padding:4px 8px; }
 .h3cx-track .h3ct-track { height:56px; }
 .h3cx-studio[data-mobile-page="timeline"] .h3cx-track > .h3ct-lane { min-height:170px; }
}
.h3cx-studio.h3cx-timeline-hidden > .h3cx-track,
.h3cx-studio.h3cx-timeline-hidden > .h3cx-split-h,
.h3cx-studio.h3cx-timeline-hidden > .h3cti-host.is-compact { display:none !important; }
.h3cx-studio.h3cx-timeline-expanded .h3cx-main,
.h3cx-studio.h3cx-timeline-expanded .h3cx-split-h,
.h3cx-studio.h3cx-timeline-expanded .h3cx-pane-toggles,
.h3cx-studio.h3cx-timeline-expanded .h3cx-bar .h3cx-library-toggle,
.h3cx-studio.h3cx-timeline-expanded .h3cx-bar .h3cx-timeline-toggle,
.h3cx-studio.h3cx-timeline-expanded .h3cx-bar .h3cx-inspector-toggle,
.h3cx-studio.h3cx-timeline-expanded .h3cx-library-toggle,
.h3cx-studio.h3cx-timeline-expanded .h3cx-timeline-toggle,
.h3cx-studio.h3cx-timeline-expanded .h3cx-inspector-toggle,
.h3cx-studio.h3cx-timeline-expanded .h3cx-minimize-track,
.h3cx-studio.h3cx-timeline-expanded .h3cx-track-toolbar .h3ct-button.h3cx-mobile-edit-clip,
.h3cx-studio.h3cx-timeline-expanded .h3cti-bar.is-compact,
.h3cx-studio.h3cx-timeline-expanded .h3cx-story-quick { display:none; }
.h3cx-studio.h3cx-timeline-expanded > .h3cx-track { flex:1 1 auto; min-height:0; max-height:none; width:100%; border-top:0; display:flex; flex-direction:column; overflow:hidden; padding:6px 10px 0; }
.h3cx-studio.h3cx-timeline-expanded > .h3cx-track > :not(.h3cet-root) { flex-shrink:0; }
.h3cx-storyboard-host { flex:1 1 auto; min-width:0; min-height:0; display:flex; flex-direction:column; overflow:hidden; }
.h3cx-storyboard-host[hidden] { display:none !important; }
@media ${MOBILE_QUERY} { .h3cx-expand-track, .h3cx-minimize-track { display:none !important; } }
`;

function ensureStyle() {
  ensureFocusStyle();
  ensureThemeStyle();
  if (document.getElementById(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function button(text, title, onClick, className = '') {
  const node = el('button', `h3ct-button ${className}`.trim(), text);
  node.type = 'button';
  if (title) node.title = title;
  node.addEventListener('click', (event) => {
    event.preventDefault();
    onClick();
  });
  return node;
}

function link(className, text, title) {
  const node = el('a', `h3ct-link ${className}`, text);
  node.title = title;
  return node;
}

function deliveryFileSignature(dv) {
  if (!dv?.file) return '';
  return `${dv.file.subfolder || ''}|${dv.file.filename || ''}|${dv.file.v || ''}`;
}

function deliveryVideoSignature(dv) {
  if (!dv) return '';
  const stems = (dv.stems || []).map((s) => `${s?.role ?? ''}:${s?.file ?? ''}`).join(',');
  const subs = (dv.subtitles || []).map((s) => `${s?.format ?? ''}:${s?.file ?? s?.filename ?? ''}`).join(',');
  const lufs = dv.loudness?.output_lufs ?? '';
  return `${Boolean(dv.building)}|${dv.error || ''}|${deliveryFileSignature(dv)}|${stems}|${subs}|${lufs}`;
}

function resolveBatchFailedStep(batch, failure) {
  if (!batch || typeof batch !== 'object') return null;
  if (batch.current_step && typeof batch.current_step === 'object') {
    return batch.current_step;
  }
  if (Array.isArray(batch.steps)) {
    const stepIndex = failure?.stepIndex;
    if (
      Number.isInteger(stepIndex) &&
      stepIndex >= 0 &&
      batch.steps[stepIndex] &&
      typeof batch.steps[stepIndex] === 'object'
    ) {
      return batch.steps[stepIndex];
    }
    const currentIndex = batch.current_index;
    if (
      Number.isInteger(currentIndex) &&
      currentIndex >= 0 &&
      batch.steps[currentIndex] &&
      typeof batch.steps[currentIndex] === 'object'
    ) {
      return batch.steps[currentIndex];
    }
  }
  return null;
}

function resolveStudioFailureContext(host, overrides = null) {
  const watch = overrides?.watch ?? host?.watch?.() ?? null;
  const batch = overrides && 'batch' in overrides ? overrides.batch : (host?.batchState?.() ?? null);
  const managed = overrides && 'managed' in overrides ? Boolean(overrides.managed) : (host?.editor?.host?.projectAttached === true);
  const batchActive = overrides && 'batchActive' in overrides ? Boolean(overrides.batchActive) : isBatchActive(batch);
  const hostBatchActive = overrides && 'hostBatchActive' in overrides ? Boolean(overrides.hostBatchActive) : Boolean(host?.batchActive?.());
  const batchPaused = overrides && 'batchPaused' in overrides ? Boolean(overrides.batchPaused) : isBatchPaused(batch);
  const batchRecoverable = overrides && 'batchRecoverable' in overrides
    ? Boolean(overrides.batchRecoverable)
    : (!managed && !batchActive && !hostBatchActive && isBatchRecoverable(batch));
  const singleClipFailed = overrides && 'singleClipFailed' in overrides
    ? Boolean(overrides.singleClipFailed)
    : (!managed && !batchActive && !batchPaused && !batchRecoverable && !hostBatchActive && Boolean(watch?.failure));
  const batchFailed = !managed && !batchActive && !hostBatchActive && isBatchFailed(batch);
  const boxes = Array.isArray(host?.editor?.state?.boxes) ? host.editor.state.boxes : [];

  if (batchFailed) {
    const failure = normalizeRenderFailure(batch?.error);
    if (failure) {
      const step = resolveBatchFailedStep(batch, failure);
      const rawBoxId = typeof step?.box_id === 'string' ? step.box_id.trim() : step?.box_id;
      const rawStepId = (step?.kind === 'box' || step?.kind === 'bridge' || !step?.kind)
        ? (typeof step?.id === 'string' ? step.id.trim() : step?.id)
        : null;
      let boxId = (rawBoxId !== '' && rawBoxId != null)
        ? rawBoxId
        : ((rawStepId !== '' && rawStepId != null) ? rawStepId : null);
      let clipNumber = null;
      if (boxId != null) {
        const idx = boxes.findIndex((item) => item?.id === boxId);
        if (idx >= 0) clipNumber = idx + 1;
      }
      if (clipNumber == null) {
        const rawNum = step?.box_number ?? step?.number;
        if (Number.isInteger(rawNum) && rawNum >= 1) {
          clipNumber = rawNum;
          if (boxId == null && boxes[rawNum - 1]?.id != null) {
            boxId = boxes[rawNum - 1].id;
          }
        }
      }
      const stepLabel = String(step?.label || batch?.current_label || '').trim() || null;
      return { source: 'batch', failure, boxId, clipNumber, stepLabel };
    }
  }

  if (singleClipFailed) {
    const failure = normalizeRenderFailure(watch?.failure);
    if (failure) {
      const boxId = host?.failedSingleClipBox?.() ?? null;
      let clipNumber = null;
      if (boxId != null) {
        const idx = boxes.findIndex((item) => item?.id === boxId);
        if (idx >= 0) clipNumber = idx + 1;
      } else {
        clipNumber = host?.runningBox?.() ?? null;
      }
      return { source: 'clip', failure, boxId, clipNumber, stepLabel: null };
    }
  }

  return { source: null, failure: null, boxId: null, clipNumber: null, stepLabel: null };
}

function syncProgressControls(studio, host, watch, {batch, batchActive, batchPaused, batchPausedError = false, batchWarn, managed}) {
  const status = watchStatus(watch);
  const stillBatch = host?.stillBatch?.() ?? host?.editor?.host?.stillBatch?.() ?? null;
  const stillBatchRunning = Boolean(stillBatch && stillBatch.state !== 'paused');
  const isStillPrompt = Boolean(
    stillBatchRunning &&
    stillBatch.currentPromptId &&
    watch?.promptId &&
    watch.promptId === stillBatch.currentPromptId,
  );
  const hideDirectForStill = Boolean(isStillPrompt && !batchActive && !batchPaused);
  const progressCopy = hideDirectForStill
    ? ''
    : (host.progress?.() ?? progressText(watch, host.runningBox(), (id) => host.titleOf(id), null, {
      nodeTypeOf: (id) => host.nodeTypeOf?.(id) ?? '',
    }));
  setText(studio.progressEl, progressCopy);
  studio.progressEl.title = progressCopy || '';
  studio.progressEl.classList.toggle('h3cx-progress-warn', Boolean(host.feedNote || host.feedMessage || batchWarn || watch.failure || status.warn));
  if (studio.connectionPill) {
    studio.connectionPill.hidden = !status.warn;
    setText(studio.connectionPill, status.label);
    studio.connectionPill.title = status.title;
    studio.connectionPill.classList.toggle('is-reconnecting', status.state === 'reconnecting');
    studio.connectionPill.classList.toggle('is-stalled', status.state === 'stalled');
  }
  const directRunning = Boolean(watch.running && !watch.turn && !hideDirectForStill);
  const batchTotal = Math.max(0, Number.isFinite(Number(batch?.total_steps)) ? Math.floor(Number(batch.total_steps)) : 0);
  const batchCompleted = Math.max(0, Math.min(batchTotal, Number.isFinite(Number(batch?.completed_steps)) ? Math.floor(Number(batch.completed_steps)) : 0));
  const batchDeterminateActive = Boolean(batchActive && batchTotal > 0);
  const batchDeterminatePaused = Boolean(batchPaused && !directRunning && batchTotal > 0);
  if (studio.progressBar) {
    const showBar = Boolean(directRunning || batchActive || batchDeterminatePaused || stillBatchRunning);
    studio.progressBar.hidden = !showBar;
    if (showBar) {
      if (hideDirectForStill || (stillBatchRunning && !directRunning && !batchActive)) {
        const total = Math.max(1, Number(stillBatch.total) || 1);
        const val = stillBatchProgressValue(stillBatch, watch);
        const pct = Math.max(0, Math.min(100, Math.round((val / total) * 100)));
        studio.progressBar.classList.remove('is-indeterminate');
        studio.progressBar.classList.toggle('is-warn', status.warn);
        if (studio.progressBarFill) studio.progressBarFill.style.width = `${pct}%`;
        studio.progressBar.setAttribute('aria-valuemin', '0');
        studio.progressBar.setAttribute('aria-valuemax', '100');
        studio.progressBar.setAttribute('aria-valuenow', String(pct));
      } else if (batchDeterminateActive || batchDeterminatePaused) {
        const matchesBatchPrompt = Boolean(
          batchDeterminateActive &&
          batch?.state === 'running' &&
          directRunning &&
          Number(watch.total) > 0 &&
          batch.current_prompt_id &&
          watch.promptId &&
          watch.promptId === batch.current_prompt_id,
        );
        const stepFraction = matchesBatchPrompt
          ? Math.max(0, Math.min(1, Number(watch.step) / Number(watch.total)))
          : 0;
        const pct = Math.max(0, Math.min(100, Math.round(((batchCompleted + stepFraction) / batchTotal) * 100)));
        studio.progressBar.classList.remove('is-indeterminate');
        studio.progressBar.classList.toggle('is-warn', Boolean(status.warn || batchPausedError));
        if (studio.progressBarFill) studio.progressBarFill.style.width = `${pct}%`;
        studio.progressBar.setAttribute('aria-valuemin', '0');
        studio.progressBar.setAttribute('aria-valuemax', '100');
        studio.progressBar.setAttribute('aria-valuenow', String(pct));
      } else {
        const determinate = Boolean(directRunning && watch.total > 0);
        studio.progressBar.classList.toggle('is-indeterminate', !determinate);
        studio.progressBar.classList.toggle('is-warn', status.warn);
        if (determinate) {
          const pct = Math.max(0, Math.min(100, Math.round((watch.step / watch.total) * 100)));
          if (studio.progressBarFill) studio.progressBarFill.style.width = `${pct}%`;
          studio.progressBar.setAttribute('aria-valuemin', '0');
          studio.progressBar.setAttribute('aria-valuemax', '100');
          studio.progressBar.setAttribute('aria-valuenow', String(pct));
        } else {
          if (studio.progressBarFill) studio.progressBarFill.style.width = '';
          studio.progressBar.removeAttribute('aria-valuenow');
          studio.progressBar.removeAttribute('aria-valuemin');
          studio.progressBar.removeAttribute('aria-valuemax');
        }
      }
    } else {
      studio.progressBar.classList.remove('is-indeterminate', 'is-warn');
      if (studio.progressBarFill) studio.progressBarFill.style.width = '0%';
    }
  }
  studio._syncProgressTick?.(Boolean(directRunning || batchActive || stillBatchRunning || status.state === 'reconnecting'));
  const renderBatchBusy = Boolean(
    studio._getRenderBatchLock
      ? studio._getRenderBatchLock().busy
      : (host?.renderBatchLock?.busy ?? studio._renderBatchLock?.busy),
  );
  studio.stopButton.hidden = managed || !(batchActive || directRunning);
  studio.stopButton.disabled = renderBatchBusy;
  studio.stopButton.title = (batchPaused && directRunning)
    ? 'Stop the active single-clip render without cancelling the paused batch'
    : 'Stop this workflow’s active render or batch without affecting other workflows';
  if (studio.livePipButton) {
    const showPipBtn = Boolean(directRunning || batchActive || studio._livePipPinned);
    studio.livePipButton.hidden = !showPipBtn;
    studio.livePipButton.setAttribute('aria-pressed', String(Boolean(studio._livePipPinned)));
    setText(studio.livePipButton, studio._livePipPinned ? 'PiP pinned' : 'Pin PiP');
    studio.livePipButton.title = studio._livePipPinned
      ? 'Unpin the floating live render preview'
      : 'Pin a floating live render preview across all Studio screens';
  }
  if (studio.pauseButton) {
    studio.pauseButton.hidden = managed || !batchActive;
    const pausing = Boolean(batch?.pause_requested);
    if (!renderBatchBusy) {
      setText(studio.pauseButton, pausing ? 'Pausing…' : 'Pause');
    }
    studio.pauseButton.disabled = renderBatchBusy || pausing;
    studio.pauseButton.title = pausing
      ? 'Waiting for the current clip to finish before pausing'
      : 'Pause after the current clip finishes';
  }
  if (studio.resumeButton) {
    studio.resumeButton.hidden = managed || !batchPaused;
    if (!renderBatchBusy) {
      setText(studio.resumeButton, batchPausedError ? 'Retry' : 'Resume');
    }
    studio.resumeButton.disabled = renderBatchBusy;
    studio.resumeButton.title = batchPausedError
      ? 'Retry the failed step and continue the batch'
      : 'Resume the paused server batch from where it stopped';
  }
  if (studio.skipStepButton) {
    studio.skipStepButton.hidden = managed || !batchPausedError;
    studio.skipStepButton.disabled = renderBatchBusy;
  }
  if (studio.cancelBatchButton) {
    studio.cancelBatchButton.hidden = managed || !batchPaused;
    if (!renderBatchBusy) {
      setText(studio.cancelBatchButton, batchPausedError ? 'Cancel' : 'Cancel batch');
    }
    studio.cancelBatchButton.disabled = renderBatchBusy;
  }
  const hostBatchActive = Boolean(host.batchActive?.());
  const batchRecoverable = !managed && !batchActive && !hostBatchActive && isBatchRecoverable(batch);
  if (studio.retryBatchButton) {
    studio.retryBatchButton.hidden = !batchRecoverable;
    studio.retryBatchButton.disabled = renderBatchBusy;
  }
  if (studio.continueBatchButton) {
    studio.continueBatchButton.hidden = !batchRecoverable;
    studio.continueBatchButton.disabled = renderBatchBusy;
  }
  if (studio.dismissBatchButton) studio.dismissBatchButton.hidden = !batchRecoverable;
  const singleClipFailed = !managed && !batchActive && !batchPaused && !batchRecoverable && !hostBatchActive && Boolean(watch.failure);
  const canRetryClip = singleClipFailed && (host.canRetrySingleClipFailure ? Boolean(host.canRetrySingleClipFailure()) : true);
  if (studio.retryClipButton) studio.retryClipButton.hidden = !canRetryClip;
  const { failure: activeFailure } = resolveStudioFailureContext(host, {
    watch,
    batch,
    managed,
    batchActive,
    hostBatchActive,
    batchPaused,
    batchRecoverable,
    singleClipFailed,
  });
  const hasActiveFailure = Boolean(activeFailure);
  const failureActions = hasActiveFailure
    ? new Set((classifyRenderFailure(activeFailure)?.actions ?? []).map((action) => action.id))
    : new Set();
  const hasFailingNode = Boolean(String(activeFailure?.node ?? '').trim()) && typeof host.focusWorkflowNode === 'function';
  const canCheckModels = typeof host.recheckModelPreflight === 'function';
  if (studio.editFailedClipButton) studio.editFailedClipButton.hidden = !(hasActiveFailure && failureActions.has('edit_clip'));
  if (studio.checkFailedModelsButton) studio.checkFailedModelsButton.hidden = !(hasActiveFailure && failureActions.has('check_models') && canCheckModels);
  if (studio.jumpFailedNodeButton) studio.jumpFailedNodeButton.hidden = !(hasActiveFailure && failureActions.has('jump_node') && hasFailingNode);
  if (studio.copyFailureButton) studio.copyFailureButton.hidden = !(hasActiveFailure && failureActions.has('copy_error'));
  if (studio.failureDiagnosticsButton) studio.failureDiagnosticsButton.hidden = !(hasActiveFailure && failureActions.has('diagnostics'));
  if (studio.failureActionsRow) {
    studio.failureActionsRow.hidden = (studio.editFailedClipButton?.hidden ?? true)
      && (studio.checkFailedModelsButton?.hidden ?? true)
      && (studio.jumpFailedNodeButton?.hidden ?? true)
      && (studio.copyFailureButton?.hidden ?? true)
      && (studio.failureDiagnosticsButton?.hidden ?? true);
  }
  if (studio.dismissClipButton) studio.dismissClipButton.hidden = !singleClipFailed;
  studio.progressEl.classList.toggle('h3cx-progress-warn', Boolean(host.feedNote || host.feedMessage || batchWarn || status.warn || hasActiveFailure));
  studio.activity?.classList?.toggle?.('is-error', Boolean(batchPausedError || hasActiveFailure || studio._activityOverride?.error));
  studio._syncStillBatchActivity?.(host, watch);
  studio._syncActivityVisibility?.();
}

const DELIVERY_QUEUE_BASE_POLL_MS = 2000;
const DELIVERY_QUEUE_MAX_POLL_MS = 15000;

function deliveryQueueBackoffMs(consecutiveErrors, {baseMs = DELIVERY_QUEUE_BASE_POLL_MS, maxMs = DELIVERY_QUEUE_MAX_POLL_MS} = {}) {
  const count = Math.max(1, Number(consecutiveErrors) || 1);
  return Math.min(maxMs, baseMs * Math.pow(2, count - 1));
}

function deliveryQueueSequenceName(host) {
  if (!host) return '';
  if (typeof host.sequenceName === 'function') {
    const s = host.sequenceName();
    if (s) return s;
  }
  return host.editor?.status?.name || host.node?.widgets?.find?.((w) => w.name === 'name')?.value || '';
}

function createDeliveryQueueController(studio, options = {}) {
  const basePollMs = Number(options.basePollMs) > 0 ? Number(options.basePollMs) : DELIVERY_QUEUE_BASE_POLL_MS;
  const maxPollMs = Number(options.maxPollMs) >= basePollMs ? Number(options.maxPollMs) : DELIVERY_QUEUE_MAX_POLL_MS;

  let sequence = null;
  let jobs = [];
  let running = false;
  let loading = false;
  let loaded = false;
  let pollError = '';
  let consecutiveErrors = 0;
  let globalActionBusy = false;
  let manualRetrying = false;
  let requestSeq = 0;
  let activeRefreshToken = 0;
  let manualRetryToken = 0;
  let sessionGen = 0;
  let pollTimer = null;
  let dismissedSignature = '';
  let active = true;
  const pendingJobActions = new Map();
  const listeners = new Set();

  const clearPollTimer = () => {
    if (pollTimer != null) {
      clearTimeout(pollTimer);
      pollTimer = null;
    }
  };

  const isQueueRunning = () => running || jobs.some((j) => j?.state === 'running');
  const hasPendingJobs = () => isQueueRunning() || jobs.some((j) => j?.state === 'queued');

  const terminalSignature = () => jobs
    .map((j) => `${j?.id ?? ''}:${j?.state ?? ''}:${j?.output?.file?.filename ?? ''}:${j?.error ?? ''}`)
    .join('|');

  const snapshot = () => ({
    sequence: sequence ?? '',
    jobs,
    running,
    loading,
    loaded,
    pollError,
    consecutiveErrors,
    globalActionBusy,
    manualRetrying,
    pendingJobActions: new Map(pendingJobActions),
    dismissed: Boolean(dismissedSignature) && dismissedSignature === terminalSignature(),
  });

  const notify = () => {
    const state = snapshot();
    for (const fn of [...listeners]) {
      try { fn(state); } catch {}
    }
    try { studio._syncDeliveryQueueUi?.(state); } catch {}
  };

  const ensureSequence = () => {
    const nextSeq = deliveryQueueSequenceName(studio.host);
    if (sequence !== null && sequence !== nextSeq) {
      clearPollTimer();
      sessionGen += 1;
      requestSeq += 1;
      activeRefreshToken = 0;
      manualRetryToken = 0;
      jobs = [];
      running = false;
      loading = false;
      loaded = false;
      pollError = '';
      consecutiveErrors = 0;
      globalActionBusy = false;
      manualRetrying = false;
      pendingJobActions.clear();
      dismissedSignature = '';
    }
    sequence = nextSeq;
    return nextSeq;
  };

  const schedulePoll = (delayMs = null) => {
    clearPollTimer();
    if (!active) return;
    const host = studio.host;
    if (!host || typeof host.listDeliveryQueue !== 'function') return;
    if (studio.root?.hidden) return;
    const shouldPoll = isQueueRunning() || (Boolean(pollError) && Boolean(studio.exportDialog));
    if (!shouldPoll) return;
    const ms = delayMs != null
      ? delayMs
      : (pollError ? deliveryQueueBackoffMs(consecutiveErrors, {baseMs: basePollMs, maxMs: maxPollMs}) : basePollMs);
    const timer = setTimeout(() => {
      pollTimer = null;
      if (!active || studio.root?.hidden) return;
      void refresh();
    }, ms);
    timer?.unref?.();
    pollTimer = timer;
  };

  const refresh = async ({manual = false} = {}) => {
    active = true;
    const seq = ensureSequence();
    const opGen = sessionGen;
    const host = studio.host;
    if (!host || typeof host.listDeliveryQueue !== 'function') {
      activeRefreshToken = 0;
      manualRetryToken = 0;
      loading = false;
      loaded = true;
      pollError = '';
      consecutiveErrors = 0;
      manualRetrying = false;
      notify();
      return {ok: true, jobs, running};
    }
    clearPollTimer();
    const token = ++requestSeq;
    activeRefreshToken = token;
    if (manual) {
      consecutiveErrors = 0;
      manualRetrying = true;
      manualRetryToken = token;
    }
    if (!loaded) {
      loading = true;
      notify();
    } else if (manual) {
      notify();
    }
    try {
      const res = await host.listDeliveryQueue(seq);
      if (!active || opGen !== sessionGen || token !== requestSeq) return null;
      if (res && res.ok !== false && Array.isArray(res.jobs)) {
        jobs = res.jobs;
        running = Boolean(res.running) || jobs.some((j) => j?.state === 'running');
        loading = false;
        loaded = true;
        pollError = '';
        consecutiveErrors = 0;
        manualRetrying = false;
        if (hasPendingJobs()) dismissedSignature = '';
        notify();
        schedulePoll();
        return {ok: true, jobs, running};
      }
      consecutiveErrors += 1;
      loading = false;
      manualRetrying = false;
      pollError = formatUserError(res?.error, 'Could not refresh Render Queue status.');
      notify();
      schedulePoll(deliveryQueueBackoffMs(consecutiveErrors, {baseMs: basePollMs, maxMs: maxPollMs}));
      return {ok: false, error: pollError};
    } catch (error) {
      if (!active || opGen !== sessionGen || token !== requestSeq) return null;
      consecutiveErrors += 1;
      loading = false;
      manualRetrying = false;
      pollError = formatUserError(error, 'Could not refresh Render Queue status.');
      notify();
      schedulePoll(deliveryQueueBackoffMs(consecutiveErrors, {baseMs: basePollMs, maxMs: maxPollMs}));
      return {ok: false, error: pollError};
    } finally {
      if (opGen === sessionGen) {
        let changed = false;
        if (activeRefreshToken === token) {
          activeRefreshToken = 0;
          if (loading) {
            loading = false;
            changed = true;
          }
        }
        if (manualRetryToken === token) {
          manualRetryToken = 0;
          if (manualRetrying) {
            manualRetrying = false;
            changed = true;
          }
        }
        if (changed) notify();
      }
    }
  };

  const enqueue = async (opts) => {
    active = true;
    ensureSequence();
    const host = studio.host;
    if (globalActionBusy || !host || typeof host.enqueueDeliveryJob !== 'function') return null;
    const opGen = sessionGen;
    globalActionBusy = true;
    notify();
    try {
      const res = await host.enqueueDeliveryJob(opts);
      if (!active || opGen !== sessionGen) return null;
      if (!res || res.ok === false) {
        return {ok: false, error: formatUserError(res?.error, 'Could not add delivery job to queue.')};
      }
      requestSeq += 1;
      const added = Array.isArray(res.jobs) ? res.jobs : (res.job ? [res.job] : []);
      if (added.length) {
        const existingIds = new Set(jobs.map((j) => j.id));
        for (const item of added) {
          if (!existingIds.has(item.id)) jobs = [...jobs, item];
        }
      }
      running = Boolean(res.running) || running;
      loaded = true;
      loading = false;
      dismissedSignature = '';
      notify();
      await refresh();
      if (!active || opGen !== sessionGen) return null;
      return {ok: true, added, res};
    } catch (error) {
      if (!active || opGen !== sessionGen) return null;
      return {ok: false, error: formatUserError(error, 'Could not add delivery job to queue.')};
    } finally {
      if (opGen === sessionGen) {
        globalActionBusy = false;
        notify();
      }
    }
  };

  const start = async () => {
    active = true;
    const seq = ensureSequence();
    const host = studio.host;
    if (globalActionBusy || !host || typeof host.startDeliveryQueue !== 'function') return null;
    const opGen = sessionGen;
    globalActionBusy = true;
    notify();
    try {
      const res = await host.startDeliveryQueue({sequence: seq});
      if (!active || opGen !== sessionGen) return null;
      if (!res || res.ok === false) {
        return {ok: false, error: formatUserError(res?.error, 'Could not start Render Queue.')};
      }
      requestSeq += 1;
      activeRefreshToken = 0;
      manualRetryToken = 0;
      if (Array.isArray(res.jobs)) {
        jobs = res.jobs;
      }
      running = Boolean(res.running) || jobs.some((j) => j?.state === 'running');
      loaded = true;
      loading = false;
      pollError = '';
      consecutiveErrors = 0;
      manualRetrying = false;
      dismissedSignature = '';
      notify();
      schedulePoll();
      return {ok: true, res};
    } catch (error) {
      if (!active || opGen !== sessionGen) return null;
      return {ok: false, error: formatUserError(error, 'Could not start Render Queue.')};
    } finally {
      if (opGen === sessionGen) {
        globalActionBusy = false;
        notify();
      }
    }
  };

  const cancelJob = async (jobId) => {
    active = true;
    ensureSequence();
    const host = studio.host;
    const id = String(jobId ?? '');
    if (!id || pendingJobActions.has(id) || !host || typeof host.cancelDeliveryJob !== 'function') return null;
    const opGen = sessionGen;
    pendingJobActions.set(id, 'cancel');
    notify();
    try {
      const res = await host.cancelDeliveryJob(jobId);
      if (!active || opGen !== sessionGen) return null;
      if (!res || res.ok === false) {
        return {ok: false, error: formatUserError(res?.error, 'Could not cancel delivery job.')};
      }
      requestSeq += 1;
      if (res.job && typeof res.job === 'object') {
        const idx = jobs.findIndex((j) => j.id === res.job.id);
        if (idx >= 0) jobs = jobs.map((j, i) => (i === idx ? res.job : j));
      }
      if (typeof res.running === 'boolean') {
        running = res.running || jobs.some((j) => j?.state === 'running');
      }
      notify();
      await refresh();
      if (!active || opGen !== sessionGen) return null;
      return {ok: true, res};
    } catch (error) {
      if (!active || opGen !== sessionGen) return null;
      return {ok: false, error: formatUserError(error, 'Could not cancel delivery job.')};
    } finally {
      if (opGen === sessionGen) {
        pendingJobActions.delete(id);
        notify();
      }
    }
  };

  const retryJob = async (jobId) => {
    active = true;
    ensureSequence();
    const host = studio.host;
    const id = String(jobId ?? '');
    if (!id || pendingJobActions.has(id) || !host || typeof host.retryDeliveryJob !== 'function') return null;
    const opGen = sessionGen;
    pendingJobActions.set(id, 'retry');
    notify();
    try {
      const res = await host.retryDeliveryJob(jobId, {start: true});
      if (!active || opGen !== sessionGen) return null;
      if (!res || res.ok === false) {
        return {ok: false, error: formatUserError(res?.error, 'Could not retry delivery job.')};
      }
      requestSeq += 1;
      if (res.job && typeof res.job === 'object') {
        const idx = jobs.findIndex((j) => j.id === res.job.id);
        if (idx >= 0) jobs = jobs.map((j, i) => (i === idx ? res.job : j));
      }
      if (typeof res.running === 'boolean') {
        running = res.running || jobs.some((j) => j?.state === 'running');
      }
      dismissedSignature = '';
      notify();
      await refresh();
      if (!active || opGen !== sessionGen) return null;
      return {ok: true, res};
    } catch (error) {
      if (!active || opGen !== sessionGen) return null;
      return {ok: false, error: formatUserError(error, 'Could not retry delivery job.')};
    } finally {
      if (opGen === sessionGen) {
        pendingJobActions.delete(id);
        notify();
      }
    }
  };

  const applyDetail = (detail) => {
    if (!studio.host || studio.root?.hidden) return;
    active = true;
    const seq = ensureSequence();
    if (detail && typeof detail === 'object') {
      const detailSeq = detail.job && typeof detail.job === 'object' ? detail.job.sequence : detail.sequence;
      if (detailSeq && seq && detailSeq !== seq) return;
      if (typeof detail.running === 'boolean') {
        running = detail.running;
      }
      if (detail.job && typeof detail.job === 'object') {
        requestSeq += 1;
        activeRefreshToken = 0;
        manualRetryToken = 0;
        const idx = jobs.findIndex((j) => j.id === detail.job.id);
        if (idx >= 0) {
          jobs = jobs.map((j, i) => (i === idx ? detail.job : j));
        } else {
          jobs = [...jobs, detail.job];
        }
        running = running || jobs.some((j) => j?.state === 'running');
        loaded = true;
        loading = false;
        pollError = '';
        consecutiveErrors = 0;
        manualRetrying = false;
        if (hasPendingJobs()) dismissedSignature = '';
        notify();
        schedulePoll();
        return;
      }
    }
    void refresh();
  };

  const dismissPill = () => {
    dismissedSignature = terminalSignature();
    notify();
  };

  const stop = () => {
    active = false;
    clearPollTimer();
    sessionGen += 1;
    requestSeq += 1;
    activeRefreshToken = 0;
    manualRetryToken = 0;
  };

  const reset = () => {
    stop();
    sequence = null;
    jobs = [];
    running = false;
    loading = false;
    loaded = false;
    pollError = '';
    consecutiveErrors = 0;
    globalActionBusy = false;
    manualRetrying = false;
    pendingJobActions.clear();
    dismissedSignature = '';
    notify();
  };

  const subscribe = (fn) => {
    if (typeof fn !== 'function') return () => {};
    listeners.add(fn);
    return () => { listeners.delete(fn); };
  };

  return {
    getState: snapshot,
    subscribe,
    refresh,
    enqueue,
    start,
    cancelJob,
    retryJob,
    applyDetail,
    dismissPill,
    stop,
    reset,
    isJobPending: (jobId) => pendingJobActions.has(String(jobId ?? '')),
    getJobPendingAction: (jobId) => pendingJobActions.get(String(jobId ?? '')) || '',
    isQueueRunning,
    hasPendingJobs,
    hasActiveJobs: hasPendingJobs,
    _hasPollTimer: () => pollTimer != null,
  };
}

export class Studio {
  constructor() {
    ensureStyle();
    this.host = null;
    // cover(covered), when set, hears when the Studio comes to fill the page and when it leaves it.
    this.cover = null;
    this.page = 'box';
    this.libraryPage = 'references';
    this.focusPage = null;
    this.inspectorTarget = {kind: 'clip', box: null};
    this.view = null;
    this.sequencePlayer = null;
    this.comparePlayer = null;
    this._compareLayout = 'wipe';
    this._compareWipe = 50;
    this._compareAudio = 'a';
    this._compareSwapped = false;
    this._compareLeadIn = false;
    this._compareReturnView = null;
    this.bridgeBox = null;
    // The take Play chose on the Box page, {box, bridge, video, label}; Switch flips between it and the take in use.
    this.chosen = null;
    // The take in use of the selected clip when the player last looked, {box, key}: see followNewTake.
    this.inUseSeen = null;
    this.reopened = false;
    // The replacement candidate a bridge panel played, {box, file, label}; it plays while its box is selected.
    this.candidate = null;
    this.resumeAt = null;
    this.moving = false;
    this.borrowed = [];
    // undefined until the Story slot and page are initialized for a Timeline host.
    this.story = undefined;
    this.before = null;
    this.blob = null;
    this.blobSrc = null;
    this._liveBlob = null;
    this._liveBlobSrc = null;
    this._livePipPinned = false;
    this._livePipPos = null;
    this._livePipLastFrame = null;
    this._livePipLastTarget = null;
    this.trackWidth = 0;
    this.mobileMedia = matchMedia(MOBILE_QUERY);
    this.mobileLayout = this.mobileMedia.matches;
    this.narrowMedia = matchMedia('(max-width:899px)');
    this.mobilePage = 'viewer';
    this._conflictCallbacks = null;
    this._syncNoticeOnDismiss = null;
    this._syncNoticeTimer = null;
    this._syncNoticeAutoMs = 0;
    this._activityAutoTimer = null;
    this._activityAutoMs = 0;
    this._dismissedExportError = '';
    this._lastExportError = '';
    this._deliveryWasBuilding = false;
    this._deliveryBuildBaseFileSig = '';
    this._lastDeliveryFileSig = '';
    this._lastDeliverySig = '';
    this._deliveryCompletedSig = '';
    this._dismissedDeliverySig = '';
    this._activeDeliveryToastSig = '';
    this._exportDialogTab = null;
    this._lastPrimaryExportToast = null;
    this._activityOverride = null;
    this._stillBatchActivity = false;
    this._userToggledBackend = null;
    this.libraryManager = null;
    this.shuttleSpeed = 0;
    this.playbackRate = 1;
    this._reverseTimer = null;
    this.layout = this.loadLayout();
    this.shortcutPrefs = loadShortcutPrefs();
    this.build();
    this.mobileMedia.addEventListener('change', () => this.layoutChanged());
    this.narrowMedia.addEventListener('change', () => this.layoutChanged());
    window.visualViewport?.addEventListener('resize', () => this.resizeViewport());
    window.visualViewport?.addEventListener('scroll', () => this.resizeViewport());
    window.addEventListener?.('resize', () => {
      this.syncSplitters();
      this.positionCompactIndexDrawer();
      if (this._livePipPos && this.livePip && !this.livePip.hidden) {
        this._applyLivePipPosition(this._livePipPos.left, this._livePipPos.top);
      }
    });
  }

  build() {
    const root = this.root = el('div', 'h3cx-studio');
    root._shortcutPrefs = this.getShortcutPrefs();
    root.dataset.shortcutMode = this.shortcutMode();
    root.dataset.shortcutPreset = this.shortcutPrefs.presetId;
    root.tabIndex = -1;
    root.hidden = true;
    root.setAttribute('role', 'dialog');
    root.setAttribute('aria-modal', 'true');
    root.setAttribute('aria-label', 'H3 Studio');
    this.focusManager = createModalFocusManager({
      container: () => this.root,
      inertSiblingsOf: () => this.root,
      initialFocus: () => this.root,
    });
    let disclosureStorage = null;
    try { disclosureStorage = typeof localStorage !== 'undefined' ? localStorage : null; } catch { disclosureStorage = null; }
    rememberDisclosures(root, disclosureStorage);
    root.addEventListener('keydown', (event) => this.key(event));
    // A button that its own click replaces, such as a take's Use, takes the focus with it to the page, where neither the
    // Studio nor ComfyUI hears keys, so while the Studio is open the page's keys come to it.
    document.addEventListener('keydown', (event) => {
      const overlayOpts = event.key === 'Escape' ? { ignoreNodes: this._studioOwnedModalNodes() } : undefined;
      if (root.hidden || this.shortcutsModal?.isOpen || this.libraryManager?.isOpen || this.datasetExportDialog?.isOpen
        || this.projectErrorDialog?.open
        || document.querySelector?.('dialog.h3cr-lightbox[open], dialog.h3cb-paste-dialog[open]')
        || findActiveNestedDialog(this)
        || hasOpenOverlayModal(this, event, overlayOpts)
        || (event.target !== document.body && event.target !== document.documentElement)) return;
      root.focus({preventScroll: true});
      this.key(event);
    }, true);
    root.addEventListener('pointerdown', (event) => event.stopPropagation());
    // Selecting an edge also updates the inspector; keep the visible track available to measure and finish the trim.
    root.addEventListener('pointerdown', (event) => {
      if (event.button === 0 && this.mobileMedia.matches && this.mobilePage === 'timeline'
        && event.target.closest('.h3ct-handle, .h3ct-audio-handle, .h3ct-audio-gain-bar, .h3ct-audio-fade-handle, .h3ct-audio-kf-node')) this.trimmingPointer = event.pointerId;
    }, true);
    for (const name of ['pointerup', 'pointercancel']) root.addEventListener(name, (event) => {
      if (event.pointerId === this.trimmingPointer) this.trimmingPointer = null;
    }, true);
    root.addEventListener('focusin', (event) => {
      this.focusedField = event.target.matches('input, textarea, select') ? event.target : null;
    });
    root.addEventListener('focusout', (event) => {
      this.host?.history.endGroup();
      // CSS can hide a field and blur it before the breakpoint's change event arrives.
      if (this.focusedField === event.target && event.target.getClientRects().length) this.focusedField = null;
    });
    root.addEventListener('h3c-minimize-expanded', (event) => {
      const detail = event.detail ?? {};
      this.setTimelineExpanded(false);
      if (detail.stillBoxId && this.host?.editor?.openStillTarget) {
        this.host.editor.openStillTarget(detail.stillBoxId, { kind: detail.stillKind || 'first' });
      } else if (detail.tab && this.host?.editor) {
        this.host.editor.setTab?.(detail.tab);
      }
      if (detail.page) {
        if (['patch', 'audio', 'text', 'overlap'].includes(detail.page)) {
          this.focusPage = null;
          this.setInspectorVisible(true);
          this.refresh();
        } else {
          this.setPage(detail.page);
        }
      }
      if (detail.focus) this.openFocus(detail.focus);
      if (detail.view === 'bridge') {
        this.bridgeBox = detail.before ?? detail.box ?? this.host?.editor?.box?.()?.id ?? null;
        this.setView('bridge', {autoplay: detail.autoplay !== false});
      } else if (detail.view === 'take') {
        this.setView('take', {autoplay: Boolean(detail.autoplay)});
      }
    });
    root.addEventListener('h3c-stop-render', (event) => {
      event.preventDefault();
      this._stopActiveRender();
    });
    root.addEventListener('h3c-color-grade-preview', (event) => {
      const { clipId, grade } = event.detail ?? {};
      if (clipId && this.sequencePlayer?.setSegmentGrade) {
        this.sequencePlayer.setSegmentGrade(clipId, grade);
      }
    });
    root.addEventListener('h3c-look-lut-preview', (event) => {
      const { lookLut } = event.detail ?? {};
      if (this.sequencePlayer?.setLookLut) {
        this.sequencePlayer.setLookLut(lookLut);
      }
    });
    root.addEventListener('h3c-luts-refreshed', () => {
      this.sequencePlayer?.invalidateLutCache?.();
    });
    root.addEventListener('h3c-live-pip', (event) => {
      event.preventDefault?.();
      const action = event.detail?.action ?? 'toggle';
      if (action === 'pin') this.setLivePipPinned(true);
      else if (action === 'unpin') this.setLivePipPinned(false);
      else this.setLivePipPinned(!this._livePipPinned);
    });
    root.addEventListener('h3c-inspect', (event) => this.inspect(event.detail));
    root.addEventListener('h3c-show-page', (event) => this.setPage(event.detail?.page));
    root.addEventListener('h3c-story-action', (event) => this._handleClipStoryAction(event.detail));
    root.addEventListener('h3c-play-bridge', (event) => {
      this.bridgeBox = event.detail?.box ?? null;
      this.setView('bridge', {autoplay: event.detail?.autoplay !== false});
    });
    root.addEventListener('h3c-play-take', (event) => {
      const detail = event.detail ?? null;
      if (detail?.inUse && !detail.patch && !detail.bridge) {
        this.chosen = null;
        this.setView('take', {autoplay: detail.autoplay !== false});
        return;
      }
      this.chosen = detail;
      this.setView('chosen', {autoplay: detail?.autoplay !== false});
    });
    root.addEventListener('h3c-compare-take', (event) => {
      const detail = event.detail ?? null;
      if (!detail?.video) return;
      const cur = this.activePlayer();
      const curMedia = this._mediaOf(cur);
      const sameBox = curMedia && cur?.kind !== 'sequence'
        && (curMedia.dataset?.box === detail.box || this.host?.editor?.box?.()?.id === detail.box);
      this.chosen = {
        ...detail,
        videoA: detail.videoA ?? detail.inUseVideo ?? null,
      };
      this._compareReturnView = this.view === 'compare'
        ? (this._compareReturnView ?? 'chosen')
        : (this.view === 'chosen' ? 'chosen' : detail.bridge ? 'bridge' : 'take');
      if (sameBox && curMedia) {
        this.resumeAt = {time: curMedia.currentTime || 0, playing: this._isMediaPlaying(curMedia)};
      } else {
        this.resumeAt = {time: 0, playing: Boolean(detail.autoplay)};
      }
      this.setView('compare', {autoplay: false});
    });
    root.addEventListener('h3c-play-candidate', (event) => {
      this.candidate = event.detail ?? null;
      this.setView('candidate', {autoplay: event.detail?.autoplay !== false});
    });
    root.addEventListener('h3c-play-region', (event) => this.playRegion(event.detail));
    root.addEventListener('h3c-seek', (event) => this.seekTimeline(event.detail?.frame, {scrubbing: Boolean(event.detail?.scrubbing)}));
    root.addEventListener('h3c-transport-play', () => this.togglePlayback());
    root.addEventListener('h3c-transport-step', (event) => this.stepFrames(event.detail?.frames ?? 1));
    root.addEventListener('h3c-transport-seek', (event) => this.seekTransportFrame(event.detail?.frame));
    root.addEventListener('h3c-transport-shuttle', (event) => this.shuttle(event.detail?.dir ?? 0));
    root.addEventListener('h3c-transport-rate', (event) => this.setPlaybackRate(event.detail?.rate));
    root.addEventListener('h3c-transport-timecode-error', (event) => {
      const message = event.detail?.message;
      if (message) this.announcer?.announce(message, {politeness: 'assertive'});
    });
    root.addEventListener('h3c-range-set', (event) => {
      const editor = this.host?.editor;
      if (!editor) return;
      const kind = event.detail?.kind;
      const frame = Number.isFinite(event.detail?.frame) ? event.detail.frame : this.currentPlayheadFrame();
      if (kind === 'in') editor.setRangeIn(frame);
      else if (kind === 'out') editor.setRangeOut(frame);
      else if (kind === 'clear') editor.clearRange();
      this.syncRangeLoopPlayback();
      if (this.view === 'compare' && this.comparePlayer) {
        this.comparePlayer.setRange?.(this._compareRangeFor(this.chosen));
      }
      this.syncVideoLoop();
      this.syncTransport();
    });
    root.addEventListener('h3c-range-changed', () => {
      this.syncRangeLoopPlayback();
      if (this.view === 'compare' && this.comparePlayer) {
        this.comparePlayer.setRange?.(this._compareRangeFor(this.chosen));
      }
      this.syncVideoLoop();
      this.syncTransport();
    });
    root.addEventListener('h3c-loop-mode-changed', () => {
      this._loopPlaybackOverride = null;
      this.syncLoopDefault();
      this.syncVideoLoop();
      this.syncTransport();
    });
    root.addEventListener('h3c-toggle-loop', (event) => this.toggleLoop(event.detail?.loop));
    root.addEventListener('h3c-toggle-audio-scrub', (event) => this.toggleAudioScrubbing(event.detail?.audioScrubbing));
    root.addEventListener('h3c-split', (event) => this.splitAtPlayhead(event.detail?.frame));
    root.addEventListener('h3c-branch', (event) => this.branchAtPlayhead(event.detail?.frame));
    root.addEventListener('h3c-freeze', (event) => this.insertFreezeAtPlayhead(event.detail?.frame));
    root.addEventListener('h3c-edit-chunk', (event) => this.editChunkFromRange(event.detail));
    root.addEventListener('h3c-takes-listed', () => this.refresh());
    root.addEventListener('h3c-takes-changing', (event) => {
      if (this._takeChangeAffectsPlayer(event.detail)) this.letGo();
    });
    root.addEventListener('h3c-takes-changed', (event) => {
      const affectsChosen = this._takeChangeAffectsChosen(event.detail);
      this.moving = false;
      if (affectsChosen) {
        this.chosen = null;
        if (this.view === 'chosen' || this.view === 'compare') {
          this.view = event.detail?.bridge ? 'bridge' : 'take';
        }
      }
      this.refresh();
    });
    this.emptyImportMismatch = null;
    root.addEventListener('h3c-video-imported', (event) => {
      const detail = event.detail ?? {};
      if (detail.wasEmpty && detail.firstMismatch?.orientationDiffers) {
        this.emptyImportMismatch = detail.firstMismatch;
      }
      this.syncSizeMatchNotice();
      this.refresh();
    });
    root.addEventListener('h3c-stage-boxes-open', (event) => {
      if (event.detail) this.openStageBoxOverlay(event.detail);
    });
    root.addEventListener('h3c-stage-boxes-close', () => {
      this.closeStageBoxOverlay();
    });
    root.addEventListener('h3c-stage-boxes-sync', (event) => {
      const detail = event.detail;
      if (!this._stageAnnotations?.isOpen?.() || !detail) return;
      if (detail.owner && this._stageBoxOwner) {
        if (detail.owner.kind !== this._stageBoxOwner.kind
          || detail.owner.boxId !== this._stageBoxOwner.boxId
          || (detail.owner.patchId ?? null) !== (this._stageBoxOwner.patchId ?? null)) {
          return;
        }
      }
      this._stageAnnotations.setBoxes(Array.isArray(detail.boxes) ? detail.boxes : []);
    });
    root.addEventListener('h3c-stage-boxes-focus', (event) => {
      const detail = event.detail;
      if (!detail) return;
      if (detail.openConfig && (!this._stageAnnotations?.isOpen?.()
        || this._stageBoxOwner?.kind !== detail.openConfig.owner?.kind
        || this._stageBoxOwner?.boxId !== detail.openConfig.owner?.boxId
        || (this._stageBoxOwner?.patchId ?? null) !== (detail.openConfig.owner?.patchId ?? null))) {
        this.openStageBoxOverlay(detail.openConfig);
      }
      if (detail.boxId && Number.isFinite(detail.frame)) {
        this.seekClipLocalFrame(detail.boxId, detail.frame);
      }
      if (Number.isInteger(detail.visualBoxId) && this._stageAnnotations?.isOpen?.()) {
        this._stageAnnotations.selectBox(detail.visualBoxId);
      }
    });

    const close = button('✕', 'Close the Studio (Esc)', () => this.close(), 'h3cx-close');
    close.setAttribute('aria-label', 'Close the Studio');
    this.nameEl = el('button', 'h3cx-name h3cx-project-trigger');
    this.nameEl.type = 'button';
    this.nameLabel = el('span', 'h3cx-name-label');
    this.nameChevron = el('span', 'h3cx-name-chevron');
    this.nameChevron.append(icon('chevron'));
    this.nameEl.append(this.nameLabel, this.nameChevron);
    this.nameEl.addEventListener('click', (event) => {
      event.preventDefault();
      if (!this.nameEl.disabled) this.openLibrary();
    });
    this.summarySlot = el('span', 'h3cx-slot');
    this.savedSlot = el('span', 'h3cx-slot');
    this.connectionPill = el('span', 'h3cx-conn-pill');
    this.connectionPill.setAttribute('role', 'status');
    this.connectionPill.setAttribute('aria-live', 'polite');
    this.connectionPill.hidden = true;
    this.progressEl = el('span', 'h3cx-progress');
    this.progressEl.setAttribute('aria-live', 'polite');
    this.progressBar = el('div', 'h3cx-progress-bar');
    this.progressBar.setAttribute('role', 'progressbar');
    this.progressBar.setAttribute('aria-label', 'Render progress');
    this.progressBar.hidden = true;
    this.progressBarFill = el('div', 'h3cx-progress-bar-fill');
    this.progressBar.append(this.progressBarFill);
    this._renderBatchLock = createAsyncLock();
    this._boundRenderBatchLock = null;
    this._unbindRenderBatchLock = null;
    this._bindRenderBatchLock(this._renderBatchLock);
    this.stopButton = button('Stop', 'Stop this workflow’s active render or batch without affecting other workflows',
      () => this._stopActiveRender({ button: this.stopButton }), 'h3cx-stop');
    this.stopButton.hidden = true;
    this.livePipButton = button('PiP', 'Pin a floating live render preview across all Studio screens',
      () => this.setLivePipPinned(!this._livePipPinned), 'h3cx-live-pip-trigger');
    this.livePipButton.hidden = true;
    this.livePipButton.setAttribute('aria-pressed', 'false');
    this.pauseButton = button('Pause', 'Pause after the current clip finishes', () => (
      this._runRenderBatchAction({
        button: this.pauseButton,
        busyLabel: 'Pausing…',
        errorPrefix: 'Could not pause batch',
        action: () => this.host?.pauseBatch?.(),
      })
    ), 'h3cx-pause');
    this.pauseButton.hidden = true;
    this.resumeButton = button('Resume', 'Resume the paused server batch from where it stopped', () => (
      this._runRenderBatchAction({
        button: this.resumeButton,
        busyLabel: 'Resuming…',
        errorPrefix: 'Could not resume batch',
        action: () => this.host?.resumeBatch?.(),
      })
    ), 'h3ct-primary h3cx-resume');
    this.resumeButton.hidden = true;
    this.skipStepButton = button('Skip step', 'Skip the failed step and continue with the remaining steps', () => (
      this._runRenderBatchAction({
        button: this.skipStepButton,
        busyLabel: 'Skipping…',
        errorPrefix: 'Could not skip failed step',
        action: () => this.host?.resumeBatch?.({skipFailed: true}),
      })
    ), 'h3cx-skip-step');
    this.skipStepButton.hidden = true;
    this.cancelBatchButton = button('Cancel batch', 'Cancel this server batch without affecting other workflows', () => (
      this._runRenderBatchAction({
        button: this.cancelBatchButton,
        busyLabel: 'Cancelling…',
        errorPrefix: 'Could not cancel batch',
        action: () => this.host?.stop?.({directOnly: false}),
      })
    ), 'h3cx-cancel-batch');
    this.cancelBatchButton.hidden = true;
    this.retryBatchButton = button('Retry failed', 'Requeue this batch starting from the failed step', () => (
      this._runRenderBatchAction({
        button: this.retryBatchButton,
        busyLabel: 'Retrying…',
        errorPrefix: 'Could not retry batch',
        action: () => this.host?.retryFailedBatch?.(),
      })
    ), 'h3ct-primary h3cx-retry-batch');
    this.retryBatchButton.hidden = true;
    this.continueBatchButton = button('Continue remaining', 'Run a fresh batch preflight for remaining clips and layers', () => (
      this._runRenderBatchAction({
        button: this.continueBatchButton,
        busyLabel: 'Continuing…',
        errorPrefix: 'Could not continue batch',
        action: () => this.host?.continueRemainingBatch?.(),
      })
    ), 'h3cx-continue-batch');
    this.continueBatchButton.hidden = true;
    this.dismissBatchButton = button('Dismiss', 'Dismiss this batch warning',
      () => this.host?.dismissBatchNotice?.(), 'h3cx-dismiss-batch');
    this.dismissBatchButton.hidden = true;
    this.retryClipButton = button('Retry', 'Retry the failed single-clip render', () => (
      runAsyncAction({ button: this.retryClipButton, busyLabel: 'Retrying…' }, async () => {
        this.hideErrorNotice();
        try {
          await this.host?.retrySingleClipFailure?.();
        } catch (error) {
          this._showRecoveryError('Could not retry render', error);
        }
      })
    ), 'h3ct-primary h3cx-retry-clip');
    this.retryClipButton.hidden = true;
    this.editFailedClipButton = button('Edit clip', 'Open the failed clip in the Inspector to adjust settings before retrying',
      () => this._editFailedClip(), 'h3cx-failure-edit-clip');
    this.editFailedClipButton.hidden = true;
    this.checkFailedModelsButton = button('Check models', 'Refresh installed ComfyUI model metadata and check for missing models',
      () => this._checkFailedModels(), 'h3cx-failure-check-models');
    this.checkFailedModelsButton.hidden = true;
    this.jumpFailedNodeButton = button('Jump to failing node', 'Center the ComfyUI canvas on the failing node',
      () => this._jumpToFailedNode(), 'h3cx-failure-jump-node');
    this.jumpFailedNodeButton.hidden = true;
    this.copyFailureButton = button('Copy error', 'Copy render failure details to the clipboard',
      () => this._copyRenderFailure(), 'h3cx-failure-copy-error');
    this.copyFailureButton.hidden = true;
    this.failureDiagnosticsButton = button('Diagnostics', 'Download a redacted diagnostics bundle for troubleshooting',
      () => this.downloadDiagnostics({ buttonEl: this.failureDiagnosticsButton }), 'h3cx-failure-diagnostics');
    this.failureDiagnosticsButton.hidden = true;
    this.dismissClipButton = button('Dismiss', 'Dismiss this render error',
      () => this.host?.dismissSingleClipFailure?.(), 'h3cx-dismiss-clip');
    this.dismissClipButton.hidden = true;
    this.storyEl = el('div', 'h3cx-story');
    this.actionsSlot = el('span', 'h3cx-slot');
    this.newProjectButton = button('New project', 'Clear the current Timeline for a new project and keep its available sources', () => this.openNewProject());
    this.projectButton = button('Project settings', 'Shared prompt and graph settings', () => this.toggleProjectSettings());
    this.projectButton.setAttribute('aria-pressed', 'false');
    this.undoButton = button('Undo', 'Undo the last Timeline edit (Ctrl/Cmd+Z outside text fields)', () => this.host?.undo());
    this.redoButton = button('Redo', 'Redo the last undone edit (Ctrl/Cmd+Shift+Z or Ctrl+Y outside text fields)', () => this.host?.redo());
    this.historyButton = button('History', 'Jump to an earlier or later Timeline state', () => this.openHistory());
    this.genHistoryToggle = button('Generation History', 'Browse and reuse past prompts, seeds, and renders across projects', () => this.toggleGenerationHistory(), 'h3cx-gen-history-toggle');
    this.genHistoryToggle.setAttribute('aria-controls', 'h3cx-gen-history');
    this.genHistoryToggle.setAttribute('aria-expanded', 'false');
    this.genHistoryToggle.setAttribute('aria-pressed', 'false');
    this.downloadVideo = button('Download video', '', () => {
      const download = this.host?.editor.regions().download;
      if (!this.downloadVideo.disabled) download?.click();
    }, 'h3cx-download-video');
    const shortcutsLabel = shortcutsButtonLabel(this.shortcutPrefs ?? this.shortcutMode());
    this.shortcutsButton = button('Keyboard shortcuts', shortcutsLabel, () => this.toggleShortcutsDialog(), 'h3cx-shortcuts-button');
    this.shortcutsButton.setAttribute('aria-haspopup', 'dialog');
    this.checklistToggleBtn = button('First-Sequence Checklist', 'Show or hide the First-Sequence Checklist', () => this.toggleOnboardingChecklistVisibility(), 'h3cx-checklist-toggle');
    this.checklistToggleBtn.setAttribute('aria-controls', 'h3cx-onboarding-checklist');
    this.mediaPoolVisible = Boolean(this.layout?.mediaPoolOpen) && innerWidth >= 900 && !this.mobileMedia?.matches;
    this.mediaPoolToggle = button('Media Pool', 'Show or hide Media Pool drawer', () => this.setMediaPoolVisible(!this.mediaPoolVisible, { user: true }), 'h3cx-media-pool-toggle');
    this.mediaPoolToggle.setAttribute('aria-controls', 'h3cx-media-pool');
    this.referencesVisible = false;
    this._referencesUserToggled = false;
    this.libraryToggle = button('Slots', 'Show or hide Slots sidebar', () => this.setReferencesVisible(!this.referencesVisible, { user: true }), 'h3cx-library-toggle');
    this.libraryToggle.setAttribute('aria-controls', 'h3cx-references');
    this.timelineToggle = button('Timeline', 'Show or hide Timeline dock', () => this.setTimelineMinimized(!this.isTimelineMinimized()), 'h3cx-timeline-toggle');
    this.timelineToggle.setAttribute('aria-controls', 'h3cx-track');
    this.inspectorVisible = innerWidth >= 900;
    this.genHistoryVisible = false;
    this.inspectorToggle = button('Inspector', 'Show or hide Inspector sidebar', () => this.setInspectorVisible(!this.inspectorVisible), 'h3cx-inspector-toggle');
    this.inspectorToggle.setAttribute('aria-controls', 'h3cx-inspector');
    const bar = el('header', 'h3cx-bar');
    this.workspaceNav = el('nav', 'h3cx-library-nav');
    this.workspaceNav.setAttribute('role', 'tablist');
    this.workspaceNav.setAttribute('aria-label', 'Workspace views');
    this.toolsMenuWrap = el('div', 'h3cx-tools-wrap');
    this.toolsMenuWrap.hidden = true;
    this.toolsMenuButton = button('+ Tools', 'Open optional Story, Cast, and References tools', () => this.toggleToolsMenu(), 'h3cx-tools-btn');
    this.toolsMenuButton.setAttribute('aria-haspopup', 'menu');
    this.toolsMenuButton.setAttribute('aria-expanded', 'false');
    this.toolsMenuButton.setAttribute('aria-controls', 'h3cx-tools-menu');
    this.toolsMenuButton.addEventListener('keydown', (event) => {
      if (event.key === 'ArrowDown') {
        event.preventDefault();
        event.stopPropagation();
        this.openToolsMenu({ initialFocus: 0 });
      } else if (event.key === 'ArrowUp') {
        event.preventDefault();
        event.stopPropagation();
        this.openToolsMenu({ initialFocus: -1 });
      } else if (event.key === 'Escape' && this.toolsMenu && !this.toolsMenu.hidden) {
        event.preventDefault();
        event.stopPropagation();
        this.closeToolsMenu({ restoreFocus: true });
      }
    });
    this.toolsMenu = el('div', 'h3cx-tools-menu');
    this.toolsMenu.id = 'h3cx-tools-menu';
    this.toolsMenu.setAttribute('role', 'menu');
    this.toolsMenu.setAttribute('aria-label', 'Optional Studio tools');
    this.toolsMenu.hidden = true;
    this.toolsMenuItems = {};
    for (const [name, label, hint] of [
      ['story', 'Story', 'Connect socket or AI API'],
      ['cast', 'Cast', 'Connect socket'],
      ['assets', 'References', 'Connect socket'],
    ]) {
      const item = el('button', 'h3ct-button h3cx-tools-item');
      item.type = 'button';
      item.setAttribute('role', 'menuitem');
      item.dataset.tool = name;
      const meta = el('span', 'h3cx-tools-item-meta');
      meta.append(el('span', 'h3cx-tools-item-title', label), el('span', 'h3cx-tools-item-hint', hint));
      const badge = el('span', 'h3cx-tools-item-badge', 'Off');
      item._badgeEl = badge;
      item.append(meta, badge);
      item.addEventListener('click', () => {
        this.closeToolsMenu();
        this.openFocus(name, { returnTo: this.toolsMenuButton });
      });
      this.toolsMenuItems[name] = item;
      this.toolsMenu.append(item);
    }
    this.toolsMenuWrap.append(this.toolsMenuButton);
    this.projectActions = el('div', 'h3cx-project-actions');
    this.paneToggles = el('div', 'h3cx-pane-toggles');
    this.paneToggles.setAttribute('role', 'group');
    this.paneToggles.setAttribute('aria-label', 'Panels');
    for(const [control,name,label] of [[close,'close','Close the Studio'],[this.undoButton,'undo','Undo'],[this.redoButton,'redo','Redo'],[this.historyButton,'history','History'],[this.genHistoryToggle,'takes','Generation History'],[this.newProjectButton,'new','New project'],[this.projectButton,'settings','Project settings'],[this.downloadVideo,'download','Download video'],[this.checklistToggleBtn,'check','First-Sequence Checklist'],[this.shortcutsButton,'help',shortcutsLabel],[this.mediaPoolToggle,'folder','Toggle Media Pool drawer'],[this.libraryToggle,'panelLeft','Toggle Slots sidebar'],[this.timelineToggle,'panelBottom','Toggle timeline dock'],[this.inspectorToggle,'panelRight','Toggle inspector sidebar']])decorateIcon(control,name,label);
    this.projectActions.append(this.undoButton, this.redoButton, this.historyButton,
      this.newProjectButton, this.projectButton, this.shortcutsButton, this.downloadVideo);
    this.paneToggles.append(this.mediaPoolToggle, this.libraryToggle, this.timelineToggle, this.inspectorToggle, this.genHistoryToggle);
    bar.append(close, this.nameEl, this.workspaceNav, this.toolsMenuWrap, this.summarySlot, this.savedSlot,
      el('span', 'h3cx-grow'), this.checklistToggleBtn, this.projectActions, this.paneToggles);
    this.bar = bar;
    this.buildHistory();
    this.buildShortcutsDialog();
    this.conflictBanner = el('div', 'h3cx-conflict-banner');
    this.conflictBanner.setAttribute('role', 'alert');
    this.conflictBanner.hidden = true;
    this.conflictText = el('span', null, '');
    this.keepSavedBtn = button('Keep saved draft', 'Keep the draft stored on disk', () => {
      const cb = this._conflictCallbacks?.onKeepSaved;
      this.hideConflictBanner();
      cb?.();
    }, 'h3ct-primary');
    this.loadWorkflowBtn = button('Load from workflow', 'Use the timeline embedded in this workflow', () => {
      const cb = this._conflictCallbacks?.onLoadWorkflow;
      this.hideConflictBanner();
      cb?.();
    });
    this.conflictBanner.append(this.conflictText, this.keepSavedBtn, this.loadWorkflowBtn);

    this.persistenceErrorBanner = el('div', 'h3cx-persistence-banner');
    this.persistenceErrorBanner.setAttribute('role', 'alert');
    this.persistenceErrorBanner.hidden = true;
    const persistenceErrorMain = el('div', 'h3cx-persistence-banner-main');
    this.persistenceErrorIcon = el('span', 'h3cx-persistence-banner-icon');
    const warnSvg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    for (const [k, v] of Object.entries({viewBox: '0 0 24 24', width: '16', height: '16', fill: 'none', stroke: 'currentColor', 'stroke-width': '2', 'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'aria-hidden': 'true', focusable: 'false'})) {
      warnSvg.setAttribute(k, v);
    }
    const warnPath = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    warnPath.setAttribute('d', 'M12 9v3.5 M12 16h.01 M10.3 4.8L2.9 17.5a2 2 0 0 0 1.7 3h14.8a2 2 0 0 0 1.7-3L13.7 4.8a2 2 0 0 0-3.4 0z');
    warnSvg.append(warnPath);
    this.persistenceErrorIcon.append(warnSvg);
    this.persistenceErrorText = el('span', 'h3cx-persistence-banner-text', '');
    persistenceErrorMain.append(this.persistenceErrorIcon, this.persistenceErrorText);
    this.persistenceRetryBtn = button('Retry save', 'Retry persistence operation', () => {
      const cb = this._persistenceErrorCallback;
      if (!cb || this.persistenceRetryBtn.disabled) return;
      this.persistenceRetryBtn.disabled = true;
      Promise.resolve().then(() => cb()).catch(() => {}).finally(() => {
        if (this.persistenceRetryBtn) this.persistenceRetryBtn.disabled = false;
      });
    }, 'h3cx-persistence-retry');
    this.persistenceErrorBanner.append(persistenceErrorMain, this.persistenceRetryBtn);

    this.preflightBanner = el('div', 'h3cx-preflight-banner');
    this.preflightBanner.setAttribute('role', 'alert');
    this.preflightBanner.hidden = true;
    const preflightHead = el('div', 'h3cx-preflight-head');
    this.preflightTitle = el('span', 'h3cx-preflight-title', '');
    const preflightActions = el('div', 'h3cx-preflight-actions');
    this._preflightLock = createAsyncLock();
    this._preflightRowControls = [];
    this._preflightMissing = [];
    this._preflightHadFocus = false;
    this._pendingPreflightFocusTarget = null;
    const isFocusInPreflight = () => Boolean(
      document.activeElement
      && this.preflightBanner
      && (this.preflightBanner === document.activeElement || this.preflightBanner.contains?.(document.activeElement)),
    );
    this._runPreflightAction = (btn, busyLabel, task) => {
      if (!this._preflightLock.busy && !btn?.disabled && btn?.getAttribute?.('aria-busy') !== 'true' && isFocusInPreflight()) {
        this._preflightHadFocus = true;
      }
      return runAsyncAction({ button: btn, busyLabel, lock: this._preflightLock }, task);
    };
    const syncPreflightBusy = (busy) => {
      if (busy) {
        if (isFocusInPreflight()) this._preflightHadFocus = true;
      }
      for (const ctrl of [
        this.preflightRelinkAllBtn,
        this.preflightRenderNowBtn,
        this.preflightRetryBtn,
        this.preflightRefreshBtn,
        this.preflightProceedBtn,
        this.checkFailedModelsButton,
        ...this._preflightRowControls,
      ]) {
        if (ctrl) ctrl.disabled = busy;
      }
      if (!busy) {
        const target = this._pendingPreflightFocusTarget;
        this._pendingPreflightFocusTarget = null;
        this._preflightHadFocus = false;
        if (target && !target.hidden && !target.disabled) {
          target.focus?.({ preventScroll: true });
        }
      }
    };
    this._preflightLock.subscribe(syncPreflightBusy);
    this.preflightRelinkAllBtn = button('Relink All Suggested', 'Apply the top suggested installed model to every missing loader', () => (
      this._runPreflightAction(this.preflightRelinkAllBtn, 'Relinking…', async () => {
        this.hideErrorNotice();
        const updates = (this._preflightMissing || [])
          .filter((entry) => Array.isArray(entry.suggestions) && entry.suggestions.length > 0)
          .map((entry) => ({
            nodeId: entry.nodeId,
            inputName: entry.inputName,
            value: entry.suggestions[0],
          }));
        if (!updates.length) return;
        try {
          await this.host?.relinkWorkflowModels?.(updates);
        } catch (error) {
          this._showRecoveryError('Could not relink models', error);
        }
      })
    ), 'h3ct-primary h3cx-preflight-relink-all');
    this.preflightRelinkAllBtn.hidden = true;
    this.preflightRenderNowBtn = button('Render now', 'Start the pending render with the relinked models', () => (
      this._runPreflightAction(this.preflightRenderNowBtn, 'Queueing…', async () => {
        this.hideErrorNotice();
        try {
          if (typeof this.host?.runPendingPreflightAction === 'function') {
            await this.host.runPendingPreflightAction();
          } else {
            await this.host?.recheckModelPreflight?.({ retry: true });
          }
        } catch (error) {
          this._showRecoveryError('Could not queue render', error);
        }
      })
    ), 'h3ct-primary h3cx-preflight-render-now');
    this.preflightRenderNowBtn.hidden = true;
    this.preflightRetryBtn = button('Re-check & Render', 'Refresh installed ComfyUI models and retry rendering', () => (
      this._runPreflightAction(this.preflightRetryBtn, 'Checking…', async () => {
        this.hideErrorNotice();
        try {
          await this.host?.recheckModelPreflight?.({ retry: true });
        } catch (error) {
          this._showRecoveryError('Could not queue render', error);
        }
      })
    ), 'h3ct-primary h3cx-preflight-retry');
    this.preflightRefreshBtn = button('Refresh models', 'Refresh installed ComfyUI model metadata', () => (
      this._runPreflightAction(this.preflightRefreshBtn, 'Checking…', async () => {
        this.hideErrorNotice();
        try {
          await this.host?.recheckModelPreflight?.({ retry: false });
        } catch (error) {
          this._showRecoveryError('Could not refresh models', error);
        }
      }).finally(() => {
        if (this.preflightRefreshBtn && this.preflightBanner && !this.preflightBanner.hidden) {
          setText(this.preflightRefreshBtn, this.preflightBanner.classList.contains('is-warn') ? 'Re-check' : 'Refresh models');
        }
      })
    ), 'h3cx-preflight-refresh');
    this.preflightProceedBtn = button('Proceed anyway', 'Queue the render without model preflight validation', () => (
      this._runPreflightAction(this.preflightProceedBtn, 'Queueing…', async () => {
        this.hideErrorNotice();
        try {
          await this.host?.proceedWithoutModelPreflight?.();
        } catch (error) {
          this._showRecoveryError('Could not queue render', error);
        }
      })
    ), 'h3ct-primary h3cx-preflight-proceed');
    this.preflightProceedBtn.hidden = true;
    this.preflightDismissBtn = button('Dismiss', 'Dismiss this model preflight notice', () => {
      this.host?.dismissModelPreflight?.();
    }, 'h3cx-preflight-dismiss');
    preflightActions.append(this.preflightRelinkAllBtn, this.preflightRenderNowBtn, this.preflightRetryBtn, this.preflightRefreshBtn, this.preflightProceedBtn, this.preflightDismissBtn);
    preflightHead.append(this.preflightTitle, preflightActions);
    this.preflightList = el('ul', 'h3cx-preflight-list');
    this.preflightBanner.append(preflightHead, this.preflightList);

    this.syncNoticeBanner = el('div', 'h3cx-sync-notice');
    this.syncNoticeBanner.setAttribute('role', 'status');
    this.syncNoticeBanner.setAttribute('aria-live', 'polite');
    this.syncNoticeBanner.hidden = true;
    this.syncNoticeText = el('span', 'h3cx-sync-notice-text', '');
    this.syncNoticeDismissBtn = button('×', 'Dismiss update notice', () => {
      const cb = this._syncNoticeOnDismiss;
      this.hideSyncNotice();
      cb?.();
    }, 'h3cx-sync-notice-dismiss');
    this.syncNoticeDismissBtn.setAttribute('aria-label', 'Dismiss update notice');
    this.syncNoticeBanner.append(this.syncNoticeText, this.syncNoticeDismissBtn);
    this._syncNoticeHover = false;
    this._syncNoticeFocus = false;
    this.syncNoticeBanner.addEventListener('pointerenter', () => {
      this._syncNoticeHover = true;
      this._pauseSyncNoticeTimer();
    });
    this.syncNoticeBanner.addEventListener('focusin', () => {
      this._syncNoticeFocus = true;
      this._pauseSyncNoticeTimer();
    });
    this.syncNoticeBanner.addEventListener('pointerleave', () => {
      this._syncNoticeHover = false;
      this._resumeSyncNoticeTimer();
    });
    this.syncNoticeBanner.addEventListener('focusout', (event) => {
      if (event?.relatedTarget && this.syncNoticeBanner.contains?.(event.relatedTarget)) return;
      this._syncNoticeFocus = false;
      this._resumeSyncNoticeTimer();
    });

    this.undoToast = el('div', 'h3cx-undo-toast');
    this.undoToast.setAttribute('role', 'status');
    this.undoToast.setAttribute('aria-live', 'polite');
    this.undoToast.hidden = true;
    this.undoToastText = el('span', 'h3cx-undo-toast-text', '');
    this.undoToastActionBtn = button('Undo', 'Undo the last edit', () => {
      const cb = this._undoToastOnUndo;
      this.hideUndoToast();
      if (typeof cb === 'function') cb();
      else this.host?.undo?.();
    }, 'h3cx-undo-toast-action');
    this.undoToastDismissBtn = button('×', 'Dismiss notification', () => {
      const cb = this._undoToastOnDismiss;
      this.hideUndoToast();
      cb?.();
    }, 'h3cx-toast-dismiss h3cx-undo-toast-dismiss');
    this.undoToastDismissBtn.setAttribute('aria-label', 'Dismiss notification');
    this.undoToast.append(this.undoToastText, this.undoToastActionBtn, this.undoToastDismissBtn);
    this._undoToastHover = false;
    this._undoToastFocus = false;
    this._undoToastTimer = null;
    this._undoToastAutoMs = 0;
    this._undoToastOnUndo = null;
    this._undoToastOnDismiss = null;
    this.undoToast.addEventListener('pointerenter', () => {
      this._undoToastHover = true;
      this._pauseUndoToastTimer();
    });
    this.undoToast.addEventListener('focusin', () => {
      this._undoToastFocus = true;
      this._pauseUndoToastTimer();
    });
    this.undoToast.addEventListener('pointerleave', () => {
      this._undoToastHover = false;
      this._resumeUndoToastTimer();
    });
    this.undoToast.addEventListener('focusout', (event) => {
      if (event?.relatedTarget && this.undoToast.contains?.(event.relatedTarget)) return;
      this._undoToastFocus = false;
      this._resumeUndoToastTimer();
    });

    this.statusToast = el('div', 'h3cx-status-toast');
    this.statusToast.setAttribute('role', 'status');
    this.statusToast.setAttribute('aria-live', 'polite');
    this.statusToast.hidden = true;
    this.statusToastText = el('span', 'h3cx-status-toast-text', '');
    this.statusToastDismissBtn = button('×', 'Dismiss status notice', () => {
      this.hideStatusToast();
    }, 'h3cx-toast-dismiss h3cx-status-toast-dismiss');
    this.statusToastDismissBtn.setAttribute('aria-label', 'Dismiss status notice');
    this.statusToast.append(this.statusToastText, this.statusToastDismissBtn);
    this._statusToastHover = false;
    this._statusToastFocus = false;
    this._statusToastTimer = null;
    this._statusToastAutoMs = 0;
    this.statusToast.addEventListener('pointerenter', () => {
      this._statusToastHover = true;
      this._pauseStatusToastTimer();
    });
    this.statusToast.addEventListener('focusin', () => {
      this._statusToastFocus = true;
      this._pauseStatusToastTimer();
    });
    this.statusToast.addEventListener('pointerleave', () => {
      this._statusToastHover = false;
      this._resumeStatusToastTimer();
    });
    this.statusToast.addEventListener('focusout', (event) => {
      if (event?.relatedTarget && this.statusToast.contains?.(event.relatedTarget)) return;
      this._statusToastFocus = false;
      this._resumeStatusToastTimer();
    });

    this._diagnosticsLock = createAsyncLock();
    this.errorToast = el('div', 'h3cx-error-toast');
    this.errorToast.setAttribute('role', 'alert');
    this.errorToast.hidden = true;
    this.errorToastText = el('span', 'h3cx-error-toast-text', '');
    this.errorToastDiagnosticsBtn = button('Download diagnostics', 'Download a redacted diagnostics bundle for troubleshooting', () => (
      this.downloadDiagnostics({ buttonEl: this.errorToastDiagnosticsBtn })
    ), 'h3cx-error-toast-diagnostics');
    this.errorToastDismissBtn = button('×', 'Dismiss error notice', () => {
      this.hideErrorNotice();
    }, 'h3cx-toast-dismiss h3cx-error-toast-dismiss');
    this.errorToastDismissBtn.setAttribute('aria-label', 'Dismiss error notice');
    this.errorToast.append(this.errorToastText, this.errorToastDiagnosticsBtn, this.errorToastDismissBtn);

    const activity = el('div', 'h3cx-activity');
    this.writerCancel = el('span', 'h3cx-slot');
    this.writerMessage = el('span', 'h3cx-writer-message');
    this.activityStopBtn = button('Cancel', 'Cancel current task', () => {
      this._activityOverride?.onStop?.();
    });
    this.activityStopBtn.hidden = true;
    this._stillBatchLock = createAsyncLock();
    this._activeStillBatchLock = null;
    this._unsubStillBatchLock = null;
    this._syncStillBatchBusy = (busy) => {
      for (const btn of [this.stillBatchRetryBtn, this.stillBatchSkipBtn, this.stillBatchCancelBtn]) {
        if (btn) btn.disabled = Boolean(busy);
      }
    };
    this._activeStillBatchLock = this._stillBatchLock;
    this._unsubStillBatchLock = this._stillBatchLock.subscribe(this._syncStillBatchBusy);
    this.stillBatchRetryBtn = button('Retry', 'Retry the failed still and resume batch generation', () => (
      runAsyncAction({ button: this.stillBatchRetryBtn, busyLabel: 'Retrying…', lock: this._resolveStillBatchLock() }, async () => {
        this.hideErrorNotice();
        const target = this.host?.retryStillBatch ? this.host : this.host?.editor?.host;
        try {
          await target?.retryStillBatch?.();
        } catch (error) {
          this._showRecoveryError('Could not retry still', error);
        }
      })
    ), 'h3ct-primary h3cx-still-retry');
    this.stillBatchRetryBtn.hidden = true;
    this.stillBatchSkipBtn = button('Skip', 'Skip the failed still and continue to the next queued still', () => (
      runAsyncAction({ button: this.stillBatchSkipBtn, busyLabel: 'Skipping…', lock: this._resolveStillBatchLock() }, async () => {
        this.hideErrorNotice();
        const target = this.host?.skipStillBatchItem ? this.host : this.host?.editor?.host;
        try {
          await target?.skipStillBatchItem?.();
        } catch (error) {
          this._showRecoveryError('Could not skip still', error);
        }
      })
    ), 'h3cx-still-skip');
    this.stillBatchSkipBtn.hidden = true;
    this.stillBatchCancelBtn = button('Cancel', 'Cancel the paused still batch and keep completed candidates', () => {
      if (this._resolveStillBatchLock()?.busy) return;
      this.hideErrorNotice();
      const target = this.host?.cancelStillBatch ? this.host : this.host?.editor?.host;
      target?.cancelStillBatch?.();
    }, 'h3cx-still-cancel');
    this.stillBatchCancelBtn.hidden = true;
    this.activityActionBtn = button('', '', () => {
      this._activityOverride?.onAction?.();
    });
    this.activityActionBtn.hidden = true;
    this.activityDismissBtn = button('×', 'Dismiss status notice', () => {
      this.hideActivity();
    }, 'h3cx-toast-dismiss h3cx-activity-dismiss');
    this.activityDismissBtn.setAttribute('aria-label', 'Dismiss status notice');
    this.activityDismissBtn.hidden = true;
    this.deliveryQueuePill = el('div', 'h3cx-delivery-queue-pill');
    this.deliveryQueuePill.setAttribute('data-delivery-queue-pill', 'true');
    this.deliveryQueuePill.hidden = true;
    this.deliveryQueuePillDot = el('span', 'h3cx-delivery-queue-pill-dot');
    this.deliveryQueuePillDot.setAttribute('aria-hidden', 'true');
    this.deliveryQueuePillStatus = el('span', 'h3cx-delivery-queue-pill-status');
    this.deliveryQueuePillStatus.setAttribute('role', 'status');
    this.deliveryQueuePillSummary = el('span', 'h3cx-delivery-queue-pill-summary', '');
    this.deliveryQueuePillProgress = el('div', 'h3cx-delivery-queue-pill-progress');
    this.deliveryQueuePillProgress.setAttribute('aria-hidden', 'true');
    this.deliveryQueuePillProgress.hidden = true;
    this.deliveryQueuePillProgress.append(el('div', 'h3cx-delivery-queue-pill-progress-fill'));
    this.deliveryQueuePillDetail = el('span', 'h3cx-delivery-queue-pill-detail', '');
    this.deliveryQueuePillDetail.hidden = true;
    this.deliveryQueuePillStatus.append(this.deliveryQueuePillSummary, this.deliveryQueuePillDetail);
    this.deliveryQueuePillDownload = Object.assign(el('a', 'h3cx-delivery-queue-pill-download', ''), {
      target: '_blank',
      rel: 'noopener',
    });
    this.deliveryQueuePillDownload.setAttribute('data-delivery-queue-pill-download', 'true');
    this.deliveryQueuePillDownload.hidden = true;
    this.deliveryQueuePillOpenBtn = button('Open Queue', 'Open the Delivery Render Queue in the Export dialog', () => {
      this.openExportDialog({tab: 'video'});
    }, 'h3cx-delivery-queue-pill-open');
    this.deliveryQueuePillOpenBtn.setAttribute('data-delivery-queue-open', 'true');
    this.deliveryQueuePillDismissBtn = button('×', 'Dismiss Render Queue status', () => {
      this._getDeliveryQueueController().dismissPill();
    }, 'h3cx-toast-dismiss h3cx-delivery-queue-pill-dismiss');
    this.deliveryQueuePillDismissBtn.setAttribute('aria-label', 'Dismiss Render Queue status');
    this.deliveryQueuePillDismissBtn.setAttribute('data-delivery-queue-dismiss', 'true');
    this.deliveryQueuePillDismissBtn.hidden = true;
    this.deliveryQueuePill.append(
      this.deliveryQueuePillDot,
      this.deliveryQueuePillStatus,
      this.deliveryQueuePillProgress,
      this.deliveryQueuePillDownload,
      this.deliveryQueuePillOpenBtn,
      this.deliveryQueuePillDismissBtn,
    );
    this._deliveryQueueController = null;
    this.failureActionsRow = el('div', 'h3cx-failure-actions');
    this.failureActionsRow.setAttribute('role', 'group');
    this.failureActionsRow.setAttribute('aria-label', 'Failure recovery actions');
    this.failureActionsRow.hidden = true;
    this.failureActionsRow.append(
      this.editFailedClipButton,
      this.checkFailedModelsButton,
      this.jumpFailedNodeButton,
      this.copyFailureButton,
      this.failureDiagnosticsButton,
    );
    activity.append(this.connectionPill, this.progressEl, this.progressBar, this.stopButton, this.livePipButton, this.pauseButton, this.resumeButton, this.skipStepButton, this.cancelBatchButton, this.retryBatchButton, this.continueBatchButton, this.dismissBatchButton, this.retryClipButton, this.dismissClipButton, this.writerCancel, this.writerMessage, this.activityStopBtn, this.stillBatchRetryBtn, this.stillBatchSkipBtn, this.stillBatchCancelBtn, this.activityActionBtn, this.activityDismissBtn, this.deliveryQueuePill, this.failureActionsRow);
    this._activityHover = false;
    this._activityFocus = false;
    activity.addEventListener('pointerenter', () => {
      this._activityHover = true;
      this._pauseActivityTimer();
    });
    activity.addEventListener('focusin', () => {
      this._activityFocus = true;
      this._pauseActivityTimer();
    });
    activity.addEventListener('pointerleave', () => {
      this._activityHover = false;
      this._resumeActivityTimer();
    });
    activity.addEventListener('focusout', (event) => {
      if (event?.relatedTarget && activity.contains?.(event.relatedTarget)) return;
      this._activityFocus = false;
      this._resumeActivityTimer();
    });
    this.activity = activity;
    this.notice = el('div', 'h3cx-notice');

    const views = el('div', 'h3cx-switch');
    const viewTrack = this.viewTrack = el('div', 'h3cx-switch-track');
    viewTrack.setAttribute('role', 'group');
    viewTrack.setAttribute('aria-label', 'Viewer source');
    this.fullButton = button('Full video', 'Play the whole Timeline', () => this.openFullView());
    this.exportMasterButton = button('Export master',
      'Blend continuation seams and write the final full MP4 for download', () => {
        this.closeExportMenu();
        this.requestExportMaster();
      }, 'h3cx-export-menu-item');
    this.exportMasterButton.setAttribute('role', 'menuitem');
    this.exportMasterButton.hidden = true;
    this.continuousExportButton = button('Continuous Export',
      CONTINUOUS_EXPORT_COPY.buttonTooltip,
      () => {
        this.closeExportMenu();
        this.requestContinuousExport();
      }, 'h3cx-export-menu-item');
    this.continuousExportButton.setAttribute('role', 'menuitem');
    this.continuousExportButton.hidden = true;
    this.exportDialogButton = button('Delivery & Audio Stems…',
      'Delivery presets (MP4, ProRes, DNxHR, FFV1) and lossless audio stems (WAV, FLAC)',
      () => {
        this.closeExportMenu();
        this.openExportDialog();
      }, 'h3cx-export-dialog-btn h3cx-export-menu-item');
    this.exportDialogButton.setAttribute('role', 'menuitem');
    this.exportDialogButton.hidden = true;
    this.exportInterchangeButton = button('Export FCPXML / EDL…',
      'Export editable Final Cut Pro XML (FCPXML 1.11) or CMX 3600 EDL timeline',
      () => {
        this.closeExportMenu();
        this.openExportDialog({focusSection: 'interchange'});
      }, 'h3cx-export-interchange-btn h3cx-export-menu-item');
    this.exportInterchangeButton.setAttribute('role', 'menuitem');
    this.exportInterchangeButton.hidden = true;
    this.exportSubtitlesButton = button('Export Subtitles (SRT / VTT)…',
      'Export sequence-aligned SRT or WebVTT sidecar subtitles or burn captions into video',
      () => {
        this.closeExportMenu();
        this.openExportDialog({focusSection: 'subtitles'});
      }, 'h3cx-export-subtitles-btn h3cx-export-menu-item');
    this.exportSubtitlesButton.setAttribute('role', 'menuitem');
    this.exportSubtitlesButton.hidden = true;
    this.exportMenuWrap = el('div', 'h3cx-export-menu-wrap');
    this.exportMenuWrap.hidden = true;
    this.exportMenuButton = button('Export ▾',
      'Export master MP4, Continuous Export, delivery presets, audio stems, FCPXML / EDL, or SRT / WebVTT subtitles',
      () => this.toggleExportMenu(), 'h3cx-export-menu-btn');
    this.exportMenuButton.setAttribute('aria-haspopup', 'menu');
    this.exportMenuButton.setAttribute('aria-expanded', 'false');
    this.exportMenuButton.hidden = true;
    this.exportMenu = el('div', 'h3cx-export-menu');
    this.exportMenu.setAttribute('role', 'menu');
    this.exportMenu.setAttribute('aria-label', 'Export options');
    this.exportMenu.hidden = true;
    this.exportMenu.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        this.closeExportMenu({restoreFocus: true});
        return;
      }
      if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
      const items = [this.exportMasterButton, this.continuousExportButton, this.exportDialogButton, this.exportInterchangeButton, this.exportSubtitlesButton]
        .filter((item) => item && !item.hidden && !item.disabled);
      if (!items.length) return;
      event.preventDefault();
      const idx = items.indexOf(document.activeElement);
      const next = event.key === 'ArrowDown'
        ? items[(idx + 1 + items.length) % items.length]
        : items[(idx - 1 + items.length) % items.length];
      next?.focus?.();
    });
    this.exportMenu.append(this.exportMasterButton, this.continuousExportButton, this.exportDialogButton, this.exportInterchangeButton, this.exportSubtitlesButton);
    this.exportMenuWrap.append(this.exportMenuButton, this.exportMenu);
    this.takeButton = button('Clip take', 'Play the selected clip’s active take', () => this.setView('take'));
    viewTrack.append(this.fullButton, this.takeButton);
    this.bridgeViewButton = button('Bridge', 'Play the join bridge before the selected clip', () => {
      const id = this.host?.editor?.box?.()?.id ?? null;
      if (!id) return;
      this.bridgeBox = id;
      this.setView('bridge', {autoplay: true});
    }, 'h3cx-bridge-view');
    this.bridgeViewButton.hidden = true;
    this.switchButton = button('Compare A/B', '', () => this.switchTake());
    this.fullLinks = el('span', 'h3cx-links');
    this.continuousExportOpen = link('h3cx-continuous-open', 'Open continuous MP4', CONTINUOUS_EXPORT_COPY.openTitle);
    this.continuousExportOpen.target = '_blank';
    this.continuousExportOpen.rel = 'noopener';
    decorateIcon(this.continuousExportOpen, 'promote', 'Open continuous MP4');
    this.continuousExportOpen.title = CONTINUOUS_EXPORT_COPY.openTitle;
    this.continuousExportDownload = link('h3cx-continuous-download', 'Download continuous MP4', CONTINUOUS_EXPORT_COPY.downloadTitle);
    decorateIcon(this.continuousExportDownload, 'download', 'Download continuous MP4');
    this.continuousExportDownload.title = CONTINUOUS_EXPORT_COPY.downloadTitle;
    this.continuousExportLinks = el('span', 'h3cx-links h3cx-continuous-links');
    this.continuousExportLinks.append(this.continuousExportOpen, this.continuousExportDownload);
    this.continuousExportLinks.hidden = true;
    this.takeOpen = link('h3cx-take-open', 'Open in new tab', 'Open this take in a new tab');
    this.takeOpen.target = '_blank';
    this.takeOpen.rel = 'noopener';
    decorateIcon(this.takeOpen, 'promote', 'Open in new tab');
    this.takeOpen.title = 'Open this take in a new tab';
    this.takeDownload = link('h3cx-take-download', 'Download', 'Download this take');
    decorateIcon(this.takeDownload, 'download', 'Download');
    this.takeDownload.title = 'Download this take';
    this.pinButton = button('Pin moment for…', 'Remember the paused moment of this take for a character or place',
      () => this.togglePins(), 'h3cx-pin');
    decorateIcon(this.pinButton, 'pin', 'Pin moment for…');
    this.pinButton.title = 'Remember the paused moment of this take for a character or place';
    this.pinButton.setAttribute('aria-expanded', 'false');
    this.takeLinks = el('span', 'h3cx-links');
    this.takeLinks.append(this.takeOpen, this.takeDownload, this.pinButton);
    this.pinMenu = el('span', 'h3cx-links h3cx-pin-menu');
    this.pinMenu.hidden = true;
    views.append(viewTrack, this.bridgeViewButton, this.exportMenuWrap, this.switchButton, this.fullLinks, this.continuousExportLinks, this.takeLinks, this.pinMenu);
    this.exportStatus = el('div', 'h3cx-export-status');
    this.exportProgress = el('progress');
    this.exportProgress.setAttribute('aria-label', 'Assembling video');
    this.exportMessage = el('span', 'h3cx-export-status-message');
    this.exportDownloadLink = link('h3cx-export-toast-action h3cx-export-download', 'Download', 'Download delivery export');
    this.exportDownloadLink.hidden = true;
    this.exportReopenBtn = button('Reopen', 'Reopen export dialog on Video Delivery tab', () => {
      this.openExportDialog?.({focusSection: 'video'});
    }, 'h3cx-export-toast-action h3cx-export-reopen');
    this.exportReopenBtn.setAttribute('aria-label', 'Reopen export dialog');
    this.exportReopenBtn.hidden = true;
    this.exportDismissBtn = button('×', 'Dismiss export error', () => {
      if (this._activeDeliveryToastSig) {
        this._dismissedDeliverySig = this._activeDeliveryToastSig;
        if (this._deliveryCompletedSig === this._activeDeliveryToastSig) {
          this._deliveryCompletedSig = '';
        }
        this._activeDeliveryToastSig = '';
      } else {
        this._dismissedExportError = this._lastExportError || this.exportMessage.textContent || '';
      }
      this.exportStatus.hidden = true;
      this._lastExportAnnouncement = '';
    }, 'h3cx-toast-dismiss h3cx-export-dismiss');
    this.exportDismissBtn.setAttribute('aria-label', 'Dismiss export error');
    this.exportDismissBtn.hidden = true;
    this.exportStatus.append(
      this.exportProgress,
      this.exportMessage,
      this.exportDownloadLink,
      this.exportReopenBtn,
      this.exportDismissBtn,
    );
    this.exportStatus.hidden = true;
    this.continuousExportBar = el('div', 'h3cx-notice h3cx-continuous-bar');
    this.continuousExportBar.hidden = true;
    this.continuousExportNote = el('div', 'h3cx-continuous-note');
    this.continuousExportNote.setAttribute('role', 'status');
    this.continuousExportNote.hidden = true;
    this.continuousExportCancelButton = button(
      'Cancel',
      'Cancel Continuous Export and reset status',
      () => this.cancelContinuousExport(),
      'h3cx-continuous-cancel',
    );
    this.continuousExportCancelButton.setAttribute('aria-label', 'Cancel Continuous Export');
    this.continuousExportCancelButton.hidden = true;
    this.continuousExportBar.append(this.continuousExportNote, this.continuousExportCancelButton);
    const stage = this.stage = el('div', 'h3cx-stage');
    this._stageAnnotations = new StageAnnotationsOverlay();
    this._stageBoxOwner = null;
    this._forceBaseTake = false;
    this._savedStageForBaseTake = null;
    this._savedStageViewBeforeOverlay = null;
    this.screen = el('div', 'h3cx-screen');
    this.stageMaskPreview = el('canvas', 'h3cx-stage-mask-preview');
    this.stageMaskPreview.hidden = true;
    this.stageMaskPreview.setAttribute('aria-hidden', 'true');
    this._stageMaskImageCache = new Map();
    this._stageMaskInFlight = new Map();
    this._stageMaskPendingRequest = null;
    this._stageMaskCacheEpoch = 0;
    this._stageMaskLoadTicket = 0;
    this._stageMaskLastRenderKey = null;
    this._stageMaskClipSpanCache = null;
    this._stageMaskLayoutDirty = true;
    this._stageMaskLayoutMode = null;
    this._stageMaskLayoutRefEl = null;
    this._stageMaskObservedRefEl = null;
    this._stageMaskMetadataVideos = new WeakSet();
    this.badge = el('span', 'h3cx-badge');
    this.stagePipButton = button('Pin PiP', 'Pin live preview as a floating window while you work elsewhere in Studio',
      () => this.setLivePipPinned(!this._livePipPinned), 'h3cx-stage-pip');
    this.stagePipButton.hidden = true;
    this.stagePipButton.setAttribute('aria-pressed', 'false');
    stage.append(this.screen, this.stageMaskPreview, this.badge, this.stagePipButton);
    this.transport = new StageTransport({ fps: FPS, shortcutMode: this.shortcutMode(), shortcutPrefs: this.shortcutPrefs });
    this.transport.registerAction({
      id: 'audio-patch',
      label: 'Audio',
      icon: 'sound',
      title: 'Create an audio edit (Mute, Duck, or AI Audio) on the marked In/Out range (requires a rendered clip)',
      className: 'h3c-tr-audio-patch',
      event: 'h3c-create-audio-patch',
      onClick: (detail) => this.createAudioPatchFromRange(detail),
      isEnabled: (snap) => this._canQuickCreateRangePatch(snap),
    });
    this.transport.registerAction({
      id: 'fix-still-frame',
      label: 'Fix frame',
      icon: 'image',
      title: 'Create a Keyframe Fix edit anchored at the playhead inside the marked In/Out range (requires a rendered clip)',
      className: 'h3c-tr-fix-still-frame',
      event: 'h3c-create-keyframe-patch',
      onClick: (detail) => this.createKeyframePatchFromRange(detail),
      isEnabled: (snap) => this._canQuickCreateRangePatch(snap),
    });
    this.auditionSeamButton = this.transport.registerAction({
      id: 'audition-seam',
      label: 'Seam loop',
      icon: 'loop',
      title: formatLabelWithShortcut('Audition incoming seam loop (±1.5s around cut without changing In/Out)', 'auditionSeam', this.shortcutPrefs ?? this.shortcutMode()),
      className: 'h3c-tr-audition-seam',
      event: 'h3c-audition-seam',
      onClick: () => auditionIncomingSeam(this),
      isEnabled: () => canAuditionIncomingSeam(this),
      getTitle: () => formatLabelWithShortcut('Audition incoming seam loop (±1.5s around cut without changing In/Out)', 'auditionSeam', this.shortcutPrefs ?? this.shortcutMode()),
    });
    this._grabFrameBusy = false;
    this._grabFrameToken = 0;
    this._grabFrameMenuBinding = null;
    this._onGrabFrameMenuOutside = null;
    this._onGrabFrameMenuDismiss = null;
    this.grabFrameMenu = el('div', 'h3c-tr-menu');
    this.grabFrameMenu.hidden = true;
    this.grabFrameDownloadItem = button(
      'Download PNG',
      'Download the current frame as a PNG file',
      () => {
        this.closeGrabFrameMenu();
        this.grabCurrentFrame({ mode: 'download' });
      },
      'h3c-tr-menu-item',
    );
    this.grabFrameSaveItem = button(
      'Save to Slots',
      'Save the current frame to Slots (@image17+)',
      () => {
        if (this.grabFrameSaveItem?.disabled) return;
        this.closeGrabFrameMenu();
        this.grabCurrentFrame({ mode: 'slots' });
      },
      'h3c-tr-menu-item',
    );
    this.grabFrameMenu.append(this.grabFrameDownloadItem, this.grabFrameSaveItem);
    this.root.append(this.grabFrameMenu);
    this.transport.frameCapture?.configure?.({
      onGrabFrame: ({ mode } = {}) => this.grabCurrentFrame({ mode }),
      onSlotSaved: (editor, slot) => {
        this.syncCapabilities?.();
        this._revealSavedSlotInSidebar(editor, slot);
      },
      canGrabFrame: () => this._canGrabFrame(),
      getShortcutMode: () => this.shortcutMode(),
    });
    this.grabFrameButton = this.transport.frameCaptureButton;
    const captureEntry = this.transport.extraActions.get('frame-capture');
    if (captureEntry) {
      captureEntry.isEnabled = (snap) => Boolean(
        snap.hasVideo
        && !this._grabFrameBusy
        && (!this.isTimelineExpanded?.() || this._canGrabFrame()),
      );
      captureEntry.getTitle = () => this._grabFrameTooltip();
    }
    this._syncGrabFrameMenuItems();
    this.hint = el('p', 'h3cx-hint', CORE_HINT);
    this.pinNote = el('p', 'h3cx-hint h3cx-pin-note');
    this.pinNote.setAttribute('aria-live', 'polite');
    this.pinNoteBox = null;
    this.soundtrackNote = el('p', 'h3cx-soundtrack');
    const player = el('section', 'h3cx-player');
    player.setAttribute('aria-label', 'Viewer');
    player.id = 'h3cx-page-viewer'; player.setAttribute('role', 'tabpanel');
    player.setAttribute('aria-labelledby', 'h3cx-tab-viewer');
    this.starterCta = el('div', 'h3cx-starter-cta');
    this.starterCta.hidden = true;
    const starterText = el('span', 'h3cx-starter-cta-text',
      'Build your first continuing sequence clip by clip — or try a playable 2-clip procedural sample with zero model downloads.');
    const starterActions = el('span', 'h3cx-starter-cta-actions');
    this.starterSampleBtn = button('Try Sample Sequence', 'Generate two lightweight procedural demo clips (24 fps, H3 grid) to test playback, edits, and joins immediately', () => this.loadSampleSequence(), 'h3cx-starter-sample-btn');
    this.starterClipBtn = button('Start writing Clip 1', 'Create or select Clip 1 and focus its prompt', () => this.startWritingClip1(), 'h3ct-primary');
    this.starterSecondClipBtn = button('+ Add second clip', 'Ensure Clip 1 exists and append a continuing Clip 2', () => this.addSecondClip());
    this.starterSecondClipBtn.hidden = true;
    this.starterStoryBtn = button('Write full story with AI', 'Open the AI Story workspace to generate clips, Cast, and prompts', () => this.openFocus('story'));
    this.starterStoryBtn.hidden = true;
    this.starterCastBtn = button('Open Cast', 'Open the Cast workspace to build characters, places, and visual style', () => this.openFocus('cast'));
    this.starterCastBtn.hidden = true;
    starterActions.append(this.starterSampleBtn, this.starterClipBtn, this.starterSecondClipBtn, this.starterStoryBtn, this.starterCastBtn);
    this.starterCta.append(starterText, starterActions);
    this.sampleDemoBanner = el('div', 'h3cx-sample-demo-bar');
    this.sampleDemoBanner.hidden = true;
    this.sampleDemoBanner.setAttribute('role', 'status');
    const sampleDemoText = el('span', 'h3cx-sample-demo-bar-text',
      'Procedural sample demo active (56f + 51f @ 24 fps) — test scrubbing, trims, splits, and joins without MiniMax H3 weights.');
    const sampleDemoActions = el('span', 'h3cx-sample-demo-bar-actions');
    this.sampleDemoReplaceBtn = button('Start real project', 'Replace the procedural sample clips with a blank Clip 1 while keeping model check progress', () => this.replaceSampleWithRealProject(), 'h3cx-sample-replace-btn');
    this.sampleDemoTemplateBtn = button('Use B-roll template', 'Replace the procedural sample clips with the B-roll Sequence starter template', () => this.applyStarterTemplate('broll-sequence'), 'h3cx-sample-template-btn');
    sampleDemoActions.append(this.sampleDemoTemplateBtn, this.sampleDemoReplaceBtn);
    this.sampleDemoBanner.append(sampleDemoText, sampleDemoActions);
    this.starterTemplatesRow = el('div', 'h3cx-starter-templates');
    this.starterTemplatesRow.hidden = true;
    const starterTemplatesHead = el('span', 'h3cx-starter-templates-head', 'Starter templates');
    const starterTemplatesGrid = el('div', 'h3cx-starter-templates-grid');
    this.starterTemplateCards = [];
    for (const tpl of listStarterTemplates()) {
      const card = el('button', 'h3cx-starter-template-card');
      card.type = 'button';
      card.dataset.starterTemplate = tpl.id;
      card.title = tpl.joinSummary
        ? `Start from ${tpl.shortLabel}: ${tpl.description} (${tpl.joinSummary})`
        : `Start from ${tpl.shortLabel}: ${tpl.description}`;
      const bodyEl = el('span', 'h3cx-starter-template-body');
      const titleEl = el('span', 'h3cx-starter-template-title', tpl.shortLabel);
      const descEl = el('span', 'h3cx-starter-template-desc', tpl.description);
      bodyEl.append(titleEl, descEl);
      card.append(bodyEl);
      if (tpl.joinSummary) {
        const metaEl = el('span', 'h3cx-starter-template-meta', tpl.joinSummary);
        card.append(metaEl);
      }
      card.addEventListener('click', () => this.applyStarterTemplate(tpl.id));
      this.starterTemplateCards.push(card);
      starterTemplatesGrid.append(card);
    }
    this.starterTemplatesRow.append(starterTemplatesHead, starterTemplatesGrid);
    this.player = player;
    player.append(views, this.continuousExportBar, this.sampleDemoBanner, stage, this.starterCta, this.starterTemplatesRow, this.hint, this.pinNote, this.soundtrackNote);

    this.library = el('aside', 'h3cx-library');
    this.library.id = 'h3cx-references';
    this.library.setAttribute('aria-label', 'Slots');
    const nav = this.workspaceNav;
    this.pageButtons = {};
    this.pages = {};
    for (const name of ['box', 'patch', 'audio', 'text', 'overlap', 'timeline', 'pictures', 'refmods', ...FOCUS]) {
      this.pages[name] = el('div', 'h3cx-page');
      this.pages[name].dataset.page = name;
    }
    this.storyboardActive = false;
    this.storyboardHost = el('section', 'h3cx-storyboard-host');
    this.storyboardHost.id = 'h3cx-page-storyboard';
    this.storyboardHost.setAttribute('aria-label', 'Storyboard');
    this.storyboardHost.hidden = true;
    this.storyboardView = new StoryboardView({ studio: this });
    this.storyboardHost.append(this.storyboardView.root);
    const workspaceTabEntries = [];
    for (const name of CENTER) {
      const label=name==='assets'?'References':name[0].toUpperCase()+name.slice(1);
      const tab = this.pageButtons[name] = button(label, `Open ${label}`, () => (
        name === 'viewer' ? this.backToViewer()
          : name === 'storyboard' ? this.setStoryboardActive(true)
            : this.openFocus(name)
      ));
      decorateIcon(tab,{viewer:'viewer',story:'story',cast:'cast',assets:'refs',storyboard:'storyboard'}[name],label,{text:true});
      tab.id = `h3cx-tab-${name}`;
      const panel = name === 'viewer' ? this.player : name === 'storyboard' ? this.storyboardHost : this.pages[name];
      if (panel) panel.id = `h3cx-page-${name}`;
      workspaceTabEntries.push({key: name, tab, panel});
      nav.append(tab);
    }
    this.workspaceTabs = bindTablist({
      container: nav,
      tabs: workspaceTabEntries,
      activeKey: 'viewer',
      prefix: 'h3cx',
      label: 'Workspace views',
      onSelect: (name, meta) => {
        if (name === 'viewer') this.backToViewer({restoreFocus: !meta?.viaKeyboard});
        else if (name === 'storyboard') this.setStoryboardActive(true, {moveFocus: !meta?.viaKeyboard});
        else this.openFocus(name, {moveFocus: !meta?.viaKeyboard});
      },
    });
    this.referencesSocketBanner = this._createSocketSetupBanner('still_image', 'referencesBanner');
    this.castSocketBanner = this._createSocketSetupBanner('still_image', 'referencesBanner');
    this.storySocketBanner = this._createSocketSetupBanner('text_generator', 'storyBanner');
    this.referencesBar = el('div', 'h3cx-references-bar');
    this.referencesTabs = el('div', 'h3cx-subtabs');
    this.referencesTabButtons = {};
    this.referencesPanes = {};
    this.referencesTab = 'prepare';
    const referencesTabEntries = [];
    for (const [name, label] of REFERENCES_TABS) {
      const tab = this.referencesTabButtons[name] = button(label, `Show ${label}`, () => this.setReferencesTab(name), 'h3cx-subtab');
      tab.id = `h3cx-references-tab-${name}`;
      const pane = this.referencesPanes[name] = el('div', 'h3cx-references-pane');
      pane.id = `h3cx-references-pane-${name}`;
      referencesTabEntries.push({key: name, tab, panel: pane});
      this.referencesTabs.append(tab);
    }
    this.referencesTablist = bindTablist({
      container: this.referencesTabs,
      tabs: referencesTabEntries,
      activeKey: this.referencesTab,
      prefix: 'h3cx-references',
      label: 'References sections',
      onSelect: (name) => this.setReferencesTab(name),
    });
    this.referencesSlotsBtn = button(
      'Graph Slots',
      'Show or hide Slots sidebar',
      () => (this.mobileMedia.matches
        ? this.setMobilePage(this.mobilePage === 'references' ? (this.focusPage ? 'focus' : 'viewer') : 'references')
        : this.setReferencesVisible(!this.referencesVisible, { user: true })),
      'h3cx-references-slots-btn',
    );
    this.referencesSlotsBtn.setAttribute('aria-controls', 'h3cx-references');
    this.referencesBar.append(this.referencesTabs, this.referencesSlotsBtn);
    this.referencesPrepareEmpty = el('p', 'h3cx-note', 'Reference image preparation is unavailable on this host.');
    this.referencesPanes.prepare.append(this.referencesPrepareEmpty);
    this.referencesPanes.pictures.append(this.pages.pictures);
    this.referencesPanes.refmods.append(this.pages.refmods);
    this.pages.assets.append(this.referencesBar, this.referencesSocketBanner, ...Object.values(this.referencesPanes));
    this.setReferencesTab('prepare');
    this.pages.cast.append(this.castSocketBanner);
    this.libraryHead = el('div', 'h3cx-sidebar-head h3cx-library-head');
    this.libraryCloseBtn = button('', 'Close Slots sidebar', () => this.setReferencesVisible(false, { user: true }), 'h3cx-sidebar-close h3cx-library-close');
    decorateIcon(this.libraryCloseBtn, 'close', 'Close Slots');
    this.libraryHead.append(el('h2', 'h3cx-title', 'Slots'), this.libraryCloseBtn);
    const libraryActions = el('div', 'h3cx-slots-actions');
    this.libraryManageRefsBtn = button('Manage References', 'Open the References workspace', () => this.openFocus('assets'), 'h3cx-slots-manage-refs');
    libraryActions.append(this.libraryManageRefsBtn);
    this.library.append(this.libraryHead, libraryActions, this.pages.timeline);
    this.storyPage = el('div', 'h3cx-story-page');
    this.storyTabs = el('div', 'h3cx-subtabs');
    this.storyTabs.setAttribute('role', 'tablist');
    this.storyTabs.setAttribute('aria-label', 'Story sections');
    this.storyTabButtons = {};
    this.storyPanes = {};
    this.storyTab = 'brief';
    for (const [name, label] of STORY_TABS) {
      const tab = this.storyTabButtons[name] = button('', `Show ${label}`, () => this.setStoryTab(name), 'h3cx-subtab');
      tab.setAttribute('role', 'tab');
      tab.id = `h3cx-story-tab-${name}`;
      tab.setAttribute('aria-controls', `h3cx-story-pane-${name}`);
      tab.append(el('span', null, label), el('span', 'h3cx-count'));
      tab.addEventListener('keydown', event => {
        const names = STORY_TABS.map(([key]) => key).filter(key => !this.storyTabButtons[key].hidden);
        if (!['ArrowLeft','ArrowRight','Home','End'].includes(event.key)) return;
        event.preventDefault();
        const index = names.indexOf(name), next = event.key === 'Home' ? 0 : event.key === 'End' ? names.length - 1
          : (index + (event.key === 'ArrowRight' ? 1 : -1) + names.length) % names.length;
        this.setStoryTab(names[next]); this.storyTabButtons[names[next]].focus();
      });
      const pane = this.storyPanes[name] = el('div', 'h3cx-story-pane');
      pane.id = `h3cx-story-pane-${name}`;
      pane.setAttribute('role', 'tabpanel');
      pane.setAttribute('aria-labelledby', tab.id);
      this.storyTabs.append(tab);
    }
    this.storyPanes.brief.append(this.storyPage);
    this.outlineEmpty = el('p', 'h3cx-note', 'Write the story to get one beat per clip.');
    this.continuityEmpty = el('p', 'h3cx-note', 'Write the story to get the continuity sheet, suggested references and notes.');
    this.storyPanes.outline.append(this.outlineEmpty);
    this.storyPanes.continuity.append(this.continuityEmpty);
    this.pages.story.append(this.storySocketBanner, this.storyEl, this.storyTabs, ...Object.values(this.storyPanes));
    this.setStoryTab('brief');
    this.inspector = el('section', 'h3cx-inspector');
    this.inspector.id = 'h3cx-inspector';
    this.inspector.setAttribute('aria-label', 'Inspector');
    this.inspectorHead = el('div', 'h3cx-sidebar-head h3cx-inspector-head');
    this.inspectorTitle = el('h2', 'h3cx-title h3cx-inspector-title');
    this.inspectorTitle.tabIndex = -1;
    this.inspectorCloseBtn = button('', 'Close inspector sidebar', () => this.setInspectorVisible(false), 'h3cx-sidebar-close h3cx-inspector-close');
    decorateIcon(this.inspectorCloseBtn, 'close', 'Close inspector');
    this.inspectorHead.append(this.inspectorTitle, this.inspectorCloseBtn);
    this.clipPromptButton = button('Clip prompt', 'Inspect the selected clip’s prompt', () => {
      const editor = this.host?.editor;
      this.inspect({kind:'clip', box:editor?.box()?.id ?? null, reveal: true});
      editor?.focusClipPrompt();
    });
    this.clipPromptButton.setAttribute('aria-label', 'Inspect selected clip prompt');
    this.emptyInspector = el('div', 'h3cx-note h3cx-empty-inspector');
    this.emptyInspectorClipBtn = button('+ Add Clip 1', 'Create Clip 1 and open its prompt in the Clip Inspector', () => this.startWritingClip1(), 'h3ct-primary h3cx-empty-inspector-mobile-action');
    this.emptyInspectorClipBtn.hidden = !Boolean(this.mobileMedia?.matches);
    this.emptyInspector.append(
      el('span', null, 'Select a clip on the Timeline or choose a starter sequence in the Viewer to edit prompts, timing, and joins.'),
      this.emptyInspectorClipBtn,
    );
    this.clipSizeMatchEl = el('div', 'h3cx-size-match-notice');
    this.clipSizeMatchEl.hidden = true;
    this.pages.box.append(this.clipSizeMatchEl);
    this.patchSizeMatchEl = el('div', 'h3cx-size-match-notice');
    this.patchSizeMatchEl.hidden = true;
    this.patchInspector = new PatchInspector(this);
    this.pages.patch.append(this.patchSizeMatchEl, this.patchInspector.root);
    this.inspector.append(this.inspectorHead, this.clipPromptButton, this.emptyInspector, this.pages.box, this.pages.patch, this.pages.audio, this.pages.text, this.pages.overlap);
    this.focus = el('section', 'h3cx-focus');
    this.focus.setAttribute('aria-label', 'Project focus');
    this.focusTitle = el('h2', 'h3cx-title');
    this.focusTitle.tabIndex = -1;
    this.focusContext = el('span', 'h3cx-note');
    const focusHead = el('div', 'h3cx-focus-head');
    focusHead.append(this.focusTitle, this.focusContext);
    this.focusBody = el('div', 'h3cx-focus-body');
    this.focusBody.append(...FOCUS.map(name => this.pages[name]));
    const section = (title, ...children) => {
      const node = el('section', 'h3cx-project-section');
      if (title) node.append(el('h3', 'h3cx-title', title));
      node.append(...children);
      return node;
    };
    this.projectPrompt = el('div', 'h3cx-project-prompt');
    this.projectChain = el('div');
    this.projectFiles = el('div', 'h3cx-project-files');
    this.autosaveInput = Object.assign(el('input'), {type: 'checkbox', checked: true});
    this.autosaveInput.setAttribute('aria-label', 'Autosave');
    this.autosaveInput.addEventListener('change', () => {
      this.host?.setAutosave?.(this.autosaveInput.checked);
      this.syncSaveStatus();
    });
    this.autosaveRow = el('label', 'h3cx-autosave-row');
    this.autosaveRow.append(this.autosaveInput, el('span', null, 'Autosave'));
    this.archiveIncludeTakesInput = Object.assign(el('input'), {type: 'checkbox', checked: false});
    this.archiveIncludeTakesInput.setAttribute('aria-label', 'Include archived takes');
    this.archiveIncludeTakesRow = el('label', 'h3cx-autosave-row');
    this.archiveIncludeTakesRow.append(this.archiveIncludeTakesInput, el('span', null, 'Include archived takes'));
    this.backupEnabledInput = Object.assign(el('input'), {type: 'checkbox', checked: true});
    this.backupEnabledInput.setAttribute('aria-label', 'Automatic backups');
    this.backupIntervalInput = Object.assign(el('input', 'h3cx-backup-num'), {
      type: 'number', min: '1', max: '120', step: '1', value: '5',
    });
    this.backupIntervalInput.setAttribute('aria-label', 'Backup interval in minutes');
    this.backupMaxInput = Object.assign(el('input', 'h3cx-backup-num'), {
      type: 'number', min: '1', max: '100', step: '1', value: '10',
    });
    this.backupMaxInput.setAttribute('aria-label', 'Maximum automatic backups');
    this.backupPreDestructiveInput = Object.assign(el('input'), {type: 'checkbox', checked: true});
    this.backupPreDestructiveInput.setAttribute('aria-label', 'Pre-destructive safety snapshots');
    this._backupPrefsSaving = false;
    this._pendingBackupPrefs = null;
    const saveBackupPrefs = async () => {
      if (!this.host?.projectStore) return;
      const enabled = Boolean(this.backupEnabledInput.checked);
      const interval = Math.max(1, Math.min(120, Math.round(Number(this.backupIntervalInput.value) || 5)));
      const maxAuto = Math.max(1, Math.min(100, Math.round(Number(this.backupMaxInput.value) || 10)));
      const preDestructive = Boolean(this.backupPreDestructiveInput.checked);
      this.backupIntervalInput.value = String(interval);
      this.backupMaxInput.value = String(maxAuto);
      this.backupIntervalInput.disabled = !enabled;
      this.backupMaxInput.disabled = !enabled;
      this._pendingBackupPrefs = {
        enabled,
        interval_minutes: interval,
        max_auto_backups: maxAuto,
        pre_destructive_enabled: preDestructive,
      };
      if (this._backupPrefsSaving) return;
      this._backupPrefsSaving = true;
      try {
        while (this._pendingBackupPrefs) {
          const payload = this._pendingBackupPrefs;
          this._pendingBackupPrefs = null;
          const store = this.host?.projectStore;
          if (!store) break;
          try {
            if (typeof store.updateBackupSettings === 'function') {
              const updated = await store.updateBackupSettings(payload);
              if (this.host?.projectStore === store && !this._pendingBackupPrefs) {
                this.syncBackupSettingsUI(updated);
              }
            } else if (typeof store.configureAutoBackup === 'function') {
              store.configureAutoBackup({settings: payload});
            }
          } catch (err) {
            if (this.host?.projectStore === store) {
              if (this.projectActionNote) {
                this.projectActionNote.textContent = formatUserError(err, 'Could not update backup settings.');
              }
              if (!this._pendingBackupPrefs && typeof store.getCachedBackupSettings === 'function') {
                this.syncBackupSettingsUI(store.getCachedBackupSettings());
              }
            }
          }
        }
      } finally {
        this._backupPrefsSaving = false;
      }
    };
    this.backupEnabledInput.addEventListener('change', saveBackupPrefs);
    this.backupIntervalInput.addEventListener('change', saveBackupPrefs);
    this.backupMaxInput.addEventListener('change', saveBackupPrefs);
    this.backupPreDestructiveInput.addEventListener('change', saveBackupPrefs);
    const backupEnabledLabel = el('label', 'h3cx-autosave-row');
    backupEnabledLabel.append(this.backupEnabledInput, el('span', null, 'Auto backups'));
    const backupIntervalLabel = el('label', 'h3cx-backup-field');
    backupIntervalLabel.append(el('span', null, 'Every'), this.backupIntervalInput, el('span', null, 'min'));
    const backupMaxLabel = el('label', 'h3cx-backup-field');
    backupMaxLabel.append(el('span', null, 'Keep'), this.backupMaxInput);
    const backupSafetyLabel = el('label', 'h3cx-autosave-row');
    backupSafetyLabel.append(this.backupPreDestructiveInput, el('span', null, 'Safety snapshots'));
    this.backupSettingsRow = el('div', 'h3cx-backup-settings');
    this.backupSettingsRow.setAttribute('role', 'group');
    this.backupSettingsRow.setAttribute('aria-label', 'Automatic backup settings');
    this.backupSettingsRow.append(backupEnabledLabel, backupIntervalLabel, backupMaxLabel, backupSafetyLabel);
    this._checkpointFilter = 'all';
    this._lastCheckpoints = [];
    this.checkpointFilterBar = el('div', 'h3cx-cp-filters');
    this.checkpointFilterBar.setAttribute('role', 'group');
    this.checkpointFilterBar.setAttribute('aria-label', 'Filter checkpoints by kind');
    this.checkpointFilterBar.hidden = true;
    this.checkpointList = el('div');
    this.projectActionNote = el('p', 'h3cx-note');
    this.projectActionNote.setAttribute('aria-live', 'polite');
    this.projectStill = el('div');
    const projectHead = el('div', 'h3cx-project-section-head');
    projectHead.append(el('h3', 'h3cx-title', 'Project & Checkpoints'), this.autosaveRow);
    this.projectFiles.append(this.checkpointFilterBar, this.checkpointList);
    const notes = el('ul', 'h3cx-project-notes');
    for (const note of ['Each Clip is one generated shot on the timeline.',
      formatUnwiredSocketGuidance('text_generator', 'projectGraphSettings'),
      'Timeline name, width, height, context frames, carry audio and reference image size stay on the H3 Timeline node.']) notes.append(el('li', null, note));
    this.projectTextGeneratorBanner = this._createSocketSetupBanner('text_generator', 'projectGraphSettings');
    const back = decorateIcon(button('', '', () => this.close()), 'left', 'Back to graph', {text:true});
    back.title = 'Close Studio to edit the node settings';
    this.pages.project.append(
      section('Shared prompt', el('p', 'h3cx-note', 'Applies to every clip.'), this.projectPrompt),
      section(null, this.projectChain),
      section(null, projectHead, this.backupSettingsRow, this.projectFiles, this.projectActionNote),
      section(null, this.projectStill),
      section('Graph settings', notes, this.projectTextGeneratorBanner, back));
    this.focus.append(focusHead, this.focusBody);
    const center = this.center = el('section', 'h3cx-center');
    center.append(player, this.focus, this.storyboardHost);
    const main = this.main = el('div', 'h3cx-main');
    this.mediaPoolDrawer = new MediaPoolDrawer(this);
    this.genHistoryDrawer = new GenerationHistoryDrawer(this);
    main.append(this.mediaPoolDrawer.root, this.library, center, this.inspector, this.genHistoryDrawer.root);
    this.mobileMore = el('section', 'h3cx-mobile-more');
    this.mobileMore.setAttribute('aria-label', 'More Studio tools');
    this.mobileMore.append(el('h2', 'h3cx-title', 'Studio tools'));
    const moreWorkspace = el('div', 'h3cx-mobile-more-section');
    for (const [page, iconName, label] of [
      ['story', 'story', 'Story'],
      ['cast', 'cast', 'Cast'],
      ['assets', 'refs', 'References'],
      ['storyboard', 'storyboard', 'Storyboard'],
      ['media-pool', 'folder', 'Media Pool'],
      ['gen-history', 'takes', 'Generation History'],
    ]) {
      const btn = button(label, `Open ${label}`, () => {
        if (page === 'storyboard') this.setStoryboardActive(true, { moveFocus: true });
        else if (page === 'media-pool') this.setMediaPoolVisible(true, { user: true, returnFocusTo: btn, mobileReturnPage: 'more' });
        else if (page === 'gen-history') this.setGenerationHistoryVisible(true, { returnFocusTo: btn, mobileReturnPage: 'more' });
        else this.openFocus(page);
      });
      decorateIcon(btn, iconName, label, {text: true});
      btn.title = `Open ${label}`;
      moreWorkspace.append(btn);
    }
    this.mobileMore.append(moreWorkspace);
    main.append(this.mobileMore);
    this.mobileNav = el('nav', 'h3cx-mobile-nav');
    this.mobileNav.setAttribute('aria-label', 'Mobile Studio views');
    this.mobileButtons = {};
    for (const [page, label] of [['viewer','Viewer'],['clip','Clip'],['references','Slots'],['timeline','Timeline'],['more','More']]) {
      const control = this.mobileButtons[page] = button(label, `Open ${label}`, () => {
        if (page === 'viewer') this.backToViewer();
        else if (page === 'clip') this.setPage('box');
        else if (page === 'references') this.setReferencesVisible(true, { user: true });
        else this.setMobilePage(page);
      });
      this.mobileNav.append(control);
    }
    this.track = el('footer', 'h3cx-track');
    this.track.id = 'h3cx-track';
    this.track.setAttribute('aria-label', 'Timeline');
    const toolbar = el('div', 'h3cx-track-toolbar');
    this.zoomOut = button('−', 'Zoom the timeline out (Ctrl + scroll)', () => this.zoomBy(1 / 1.25), 'h3cx-zoom-out');
    this.zoomIn = button('+', 'Zoom the timeline in (Ctrl + scroll)', () => this.zoomBy(1.25), 'h3cx-zoom-in');
    this.zoomFit = button('Fit', 'Fit the whole timeline in the panel', () => this.setZoom(1), 'h3cx-zoom-fit');
    this.zoomOut.setAttribute('aria-label', 'Zoom timeline out');
    this.zoomIn.setAttribute('aria-label', 'Zoom timeline in');
    this.zoomText = el('output');
    const zoom = el('span', 'h3cx-zoom');
    zoom.setAttribute('role', 'group'); zoom.setAttribute('aria-label', 'Timeline zoom');
    zoom.append(this.zoomOut, this.zoomText, this.zoomIn, this.zoomFit);
    this.markerButton = el('button', 'h3ct-button h3cx-marker-btn');
    this.markerButton.type = 'button';
    const markerLabel = formatLabelWithShortcut('Add marker', 'marker', this.shortcutPrefs ?? this.shortcutMode());
    this.markerButton.title = markerLabel;
    bindActionButton(this.markerButton, () => {
      this.addOrEditMarkerAtPlayhead();
    });
    decorateIcon(this.markerButton, 'marker', markerLabel);
    this.transport.toolsSlot.append(this.markerButton);
    this.sizeMatchBanner = el('div', 'h3cx-size-match-banner');
    this.sizeMatchBanner.setAttribute('role', 'status');
    this.sizeMatchBanner.hidden = true;
    this.storyQuickButton = decorateIcon(
      button('', '', () => this.openFocus('story'), 'h3cx-story-quick'),
      'wand', 'Open AI Story',
    );
    const toolbarActions = el('span', 'h3cx-slot');
    toolbarActions.append(this.storyQuickButton, this.actionsSlot);
    this._buildAssistantsMenu();
    this.mobileEditClipBtn = button('Edit clip', 'Open the Clip inspector for the selected clip',
      () => this.setPage('box'), 'h3cx-mobile-edit-clip');
    this.minimizeTrackBtn = button('', 'Hide timeline', () => this.setTimelineMinimized(true), 'h3cx-minimize-track');
    decorateIcon(this.minimizeTrackBtn, 'expand', 'Hide timeline');
    this.storyboardTrackBtn = button('', 'Storyboard view', () => {
      if (this.mobileMedia?.matches && this.mobilePage !== 'storyboard') {
        this.setStoryboardActive(true, { moveFocus: true });
        return;
      }
      this.setStoryboardActive(!this.isStoryboardActive());
    }, 'h3cx-storyboard-track');
    decorateIcon(this.storyboardTrackBtn, 'storyboard', 'Storyboard view');
    this.storyboardTrackBtn.setAttribute('aria-pressed', 'false');
    this.expandTrackBtn = button('', 'Expand timeline', () => this.setTimelineExpanded(this.focusPage || this.isStoryboardActive() ? true : !this.layout.expanded), 'h3cx-expand-track');
    decorateIcon(this.expandTrackBtn, 'maximize', 'Expand timeline');
    this.expandTrackBtn.dataset.icon = 'maximize';
    this.expandTrackBtn.setAttribute('aria-pressed', 'false');
    this.trackToolbar = toolbar;
    this.searchSlot = el('span', 'h3cx-slot h3cx-search-slot');
    toolbar.append(el('h2', 'h3cx-title', 'Timeline'), toolbarActions, this.assistantsMenuWrap, this.searchSlot, this.mobileEditClipBtn, zoom, this.minimizeTrackBtn, this.storyboardTrackBtn, this.expandTrackBtn);
    this.track.append(toolbar, this.transport.root);
    this._splitters = [];
    main.append(this.splitter('pool', 'v', 'Media Pool width'), this.splitter('lib', 'v', 'Slots width'), this.splitter('insp', 'v', 'Inspector width'));
    this.splitTrack = this.splitter('track', 'h', 'Timeline height');
    this.buildLivePip();
    this.toasts = el('div', 'h3cx-toasts');
    this.toasts.setAttribute('role', 'region');
    this.toasts.setAttribute('aria-label', 'Studio notifications');
    this.toasts.append(this.undoToast, this.statusToast, this.syncNoticeBanner, this.sizeMatchBanner, this.errorToast, activity, this.exportStatus);
    this._buildOnboardingChecklist();
    root.append(bar, this.persistenceErrorBanner, this.conflictBanner, this.preflightBanner, this.notice, this.onboardingChecklistEl, main, this.splitTrack, this.track, this.mobileNav, this.toasts, this.livePip, this.toolsMenu, this.assistantsMenu);
    this.announcer = createLiveAnnouncer({container: root});
    this._lastExportAnnouncement = '';
    this.applyLayout();
    // Ctrl + scroll over the lane zooms about the pointer; plain scroll still pans.
    // Coalesce burst wheel events per animation frame to prevent layout thrashing on fast trackpad/wheel zooms.
    this.track.addEventListener('wheel', (event) => {
      const lane = this.host?.editor.activeLaneEl?.() ?? this.host?.editor.laneEl;
      if (!event.ctrlKey || !lane?.contains(event.target)) return;
      event.preventDefault();
      const step = event.deltaY < 0 ? 1.15 : 1 / 1.15;
      if (this.isTimelineExpanded() && typeof requestAnimationFrame === 'function') {
        this._wheelZoomFactor = (this._wheelZoomFactor ?? 1) * step;
        this._wheelZoomX = event.clientX;
        if (!this._wheelZoomRaf) {
          this._wheelZoomRaf = requestAnimationFrame(() => {
            this._wheelZoomRaf = 0;
            const factor = this._wheelZoomFactor ?? 1;
            const anchorX = this._wheelZoomX;
            this._wheelZoomFactor = 1;
            if (Math.abs(factor - 1) > 1e-6) this.zoomBy(factor, anchorX, {deferSave: true});
          });
        }
        return;
      }
      this.zoomBy(step, event.clientX, {deferSave: true});
    }, {passive: false});
    this.libraryPage = 'references';
    this.focusPage = null;
    this.page = 'box';
    this.setMediaPoolVisible(this.mediaPoolVisible);
    this.setReferencesVisible(this.referencesVisible);
    this.setInspectorVisible(this.inspectorVisible);
    if (typeof ResizeObserver === 'function') {
      const trackObserver = new ResizeObserver(() => this.trackResized());
      trackObserver.observe(this.track);
      if (this.main) trackObserver.observe(this.main);
    }
    this._onStageMaskPreviewResize = () => {
      this._stageMaskLayoutDirty = true;
      if (this.stageMaskPreview && !this.stageMaskPreview.hidden) {
        this._alignStageMaskPreview(this._stageMaskTargetVideo());
      }
    };
    if (typeof ResizeObserver === 'function' && this.stage) {
      this._stageMaskResizeObserver = new ResizeObserver(this._onStageMaskPreviewResize);
      this._stageMaskResizeObserver.observe(this.stage);
    }
    if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
      window.addEventListener('resize', this._onStageMaskPreviewResize);
    }
    this.renderNavigation();
  }

  // Layout: pane sizes and the timeline zoom survive a refresh. Each is a size the user chose, never below the original.

  loadLayout() {
    let saved = {};
    try { saved = JSON.parse(localStorage.getItem(LAYOUT_KEY) ?? '{}') ?? {}; } catch { saved = {}; }
    const number = (value, min, max) => Number.isFinite(value) ? Math.min(max, Math.max(min, value)) : null;
    const expanded = Boolean(saved.expanded);
    const minimized = !expanded && Boolean(saved.minimized);
    return {
      pool: number(saved.pool, 0, 4000),
      mediaPoolOpen: Boolean(saved.mediaPoolOpen),
      lib: number(saved.lib, 0, 4000),
      insp: number(saved.insp, 0, 4000),
      track: number(saved.track, TRACK_MIN, 4000),
      zoom: number(saved.zoom, 1, ZOOM_MAX) ?? 1,
      expandedZoom: number(saved.expandedZoom, 1, ZOOM_MAX),
      expanded,
      minimized,
      playbackResolution: normalizePlaybackResolution(saved.playbackResolution),
      viewerZoom: normalizeViewerZoom(saved.viewerZoom),
      viewerGuide: normalizeViewerGuide(saved.viewerGuide),
    };
  }

  saveLayout() {
    clearTimeout(this._saveLayoutTimer);
    this._saveLayoutTimer = null;
    try { localStorage.setItem(LAYOUT_KEY, JSON.stringify(this.layout)); } catch { /* storage may be unavailable */ }
  }

  _scheduleSaveLayout() {
    clearTimeout(this._saveLayoutTimer);
    this._saveLayoutTimer = setTimeout(() => this.saveLayout(), 200);
    this._saveLayoutTimer?.unref?.();
  }

  isTimelineExpanded() {
    return Boolean(this.root?.classList?.contains('h3cx-timeline-expanded'));
  }

  isTimelineMinimized() {
    return Boolean(this.root?.classList?.contains('h3cx-timeline-hidden'));
  }

  isStoryboardActive() {
    return Boolean(this.storyboardActive && !this.focusPage && !this.isTimelineExpanded());
  }

  setStoryboardActive(on, { moveFocus = false } = {}) {
    const next = Boolean(on);
    if (next) {
      this.closeToolsMenu?.();
      this.closeAssistantsMenu?.();
      this.transport?.closeTimecodeInput?.();
      this.closeStageOverlays?.({ restoreFocus: false });
      this._stopReverseShuttle?.();
      this._clearRegionPlayback?.();
      const active = this.activePlayer?.();
      const media = this._mediaOf?.(active) ?? null;
      media?._h3cReverseStepper?.stop?.();
      if (media && !media.paused) media.pause?.();
      this._hideStageMaskPreview?.();
      this.focusPage = null;
      this.page = 'box';
      if (this.layout?.expanded || this.isTimelineExpanded()) {
        this.layout.expanded = false;
        this.applyTimelineExpanded();
        this.saveLayout();
      }
      this.storyboardActive = true;
      this.root?.classList?.add?.('h3cx-storyboard-active');
      this.storyboardView?.setActive?.(true, { render: true });
      if (this.mobileMedia?.matches) this.setMobilePage('storyboard');
      this.renderNavigation();
      if (moveFocus) focusSurface(this.storyboardHost, { preferred: this.storyboardView?.titleEl });
      return;
    }
    const wasActive = Boolean(this.storyboardActive);
    this.storyboardActive = false;
    this.root?.classList?.remove?.('h3cx-storyboard-active');
    this.storyboardView?.setActive?.(false);
    if (wasActive) {
      if (this.mobileMedia?.matches && this.mobilePage === 'storyboard') this.setMobilePage('viewer');
      this.renderNavigation();
      this.refresh();
    }
  }

  currentZoom() {
    if (this.isTimelineExpanded()) {
      if (this.layout.expandedZoom != null) return this.layout.expandedZoom;
      const auto = this.host?.editor?.expandedTimeline?.computeDefaultZoom?.();
      return Number.isFinite(auto) && auto >= 1 ? Math.min(ZOOM_MAX, auto) : 1;
    }
    return this.layout.zoom;
  }

  syncZoomControls(zoom = this.currentZoom()) {
    const z = Number.isFinite(zoom) && zoom >= 1 ? zoom : 1;
    setText(this.zoomText, `${Math.round(z * 100)}%`);
    this.zoomOut.disabled = z <= 1.001;
    this.zoomFit.disabled = Math.abs(z - 1) <= 0.001;
    this.zoomIn.disabled = z >= ZOOM_MAX - 0.001;
  }

  // The smallest and largest size of a pane right now; the minimums are the sizes it had before it could be resized.
  paneLimits(name) {
    const narrow = typeof matchMedia === 'function' ? matchMedia('(max-width:1150px)').matches : false;
    const h = typeof innerHeight === 'number' && Number.isFinite(innerHeight) ? innerHeight : 900;
    const w = typeof innerWidth === 'number' && Number.isFinite(innerWidth) ? innerWidth : 1440;
    if (name === 'track') return {min: TRACK_MIN, max: Math.max(TRACK_MIN, h * .6)};
    const min = name === 'pool' ? (narrow ? 240 : 272) : name === 'lib' ? (narrow ? 220 : 256) : (narrow ? 310 : 346);
    return {min, max: Math.max(min, w * .4)};
  }

  syncSplitters() {
    for (const handle of this._splitters ?? []) handle.sync();
  }

  applyLayout() {
    this._stageMaskLayoutDirty = true;
    const style = this.root.style;
    for (const [name, prop] of [['pool', '--h3cx-pool-w'], ['lib', '--h3cx-lib-w'], ['insp', '--h3cx-insp-w'], ['track', '--h3cx-track-h']]) {
      if (this.layout[name] == null) style.removeProperty(prop);
      else style.setProperty(prop, `${this.layout[name]}px`);
    }
    this.syncSplitters();
    this.applyTimelineExpanded();
    this.applyTimelineMinimized();
    this.syncZoomControls();
    this.applyLaneView();
    this.positionCompactIndexDrawer();
  }

  setTimelineMinimized(on) {
    const next = Boolean(on);
    if (next) this.closeAssistantsMenu?.();
    if (next && this.layout.expanded) {
      this.layout.expanded = false;
      this.applyTimelineExpanded();
    }
    this.layout.minimized = next;
    this.applyTimelineMinimized();
    this.saveLayout();
    if (!next && this.host?.editor) {
      this.trackWidth = this.track.clientWidth;
      this.applyLaneView();
    }
  }

  applyTimelineMinimized() {
    if (!this.track || !this.root) return;
    const wasEffective = this.root.classList.contains('h3cx-timeline-hidden');
    const effective = Boolean(this.layout?.minimized && !this.isTimelineExpanded() && !this.mobileMedia?.matches);
    if (effective !== wasEffective) {
      this._stageMaskLayoutDirty = true;
    }
    if ((effective || effective !== wasEffective) && this.grabFrameMenu && !this.grabFrameMenu.hidden) {
      this.closeGrabFrameMenu({ restoreFocus: false });
    }
    if (effective) {
      this.transport?.closeTimecodeInput?.();
    }
    this.root.classList.toggle('h3cx-timeline-hidden', effective);
    this.track.hidden = effective;
    if (this.splitTrack) this.splitTrack.hidden = effective;
    if (this.timelineToggle) {
      this.timelineToggle.setAttribute('aria-expanded', String(!effective));
      this.timelineToggle.setAttribute('aria-pressed', String(!effective));
    }
    this.positionCompactIndexDrawer();
  }

  setTimelineExpanded(on) {
    this.closeAssistantsMenu?.();
    const next = Boolean(on);
    this._stageMaskLayoutDirty = true;
    if (next) {
      this.closeStageOverlays({restoreFocus: false});
      this._hideStageMaskPreview?.();
      if (this.storyboardActive) {
        this.storyboardActive = false;
        this.root?.classList?.remove?.('h3cx-storyboard-active');
        this.storyboardView?.setActive?.(false);
      }
    }
    const leavingFocus = next && Boolean(this.focusPage);
    if (next && this.layout.minimized) this.layout.minimized = false;
    if (this.layout.expanded === next && !leavingFocus) {
      this.applyTimelineMinimized();
      this.renderNavigation();
      return;
    }
    this.layout.expanded = next;
    if (leavingFocus) this.backToViewer({keepExpanded: true});
    else this.applyTimelineExpanded();
    this.applyTimelineMinimized();
    this.syncZoomControls();
    this.applyLaneView();
    this.saveLayout();
    if (this.host?.editor) {
      this.trackWidth = this.track.clientWidth;
      if (!this.isTimelineExpanded()) {
        this.host.editor.flushHiddenViews?.();
        if (this._playerDirty || this._inspectorDirty) {
          this._playerDirty = false;
          this._inspectorDirty = false;
          this.refresh();
        } else {
          this.syncStageMaskPreview?.();
        }
      }
    }
  }

  applyTimelineExpanded({forceCompact = false} = {}) {
    if (!this.track || !this.center || !this.root) return;
    if (this._inApplyExpanded) return;
    this._inApplyExpanded = true;
    try {
      const wasEffective = this.root.classList.contains('h3cx-timeline-expanded');
      const effective = !forceCompact && Boolean(this.layout?.expanded && !this.focusPage && !this.mobileMedia?.matches);
      if (effective !== wasEffective && this.grabFrameMenu && !this.grabFrameMenu.hidden) {
        this.closeGrabFrameMenu({ restoreFocus: false });
      }
      if (!effective && this._wheelZoomRaf && typeof cancelAnimationFrame === 'function') {
        cancelAnimationFrame(this._wheelZoomRaf);
        this._wheelZoomRaf = 0;
        this._wheelZoomFactor = 1;
      }
      if (effective && !wasEffective) {
        this._stopReverseShuttle?.();
        this._clearRegionPlayback?.();
        const active = this.activePlayer?.();
        const media = this._mediaOf?.(active) ?? null;
        media?._h3cReverseStepper?.stop?.();
        if (media && !media.paused) media.pause?.();
        if (media) {
          const baseRate = this._effectivePlaybackRate();
          const mediaRate = active?.kind === 'video' ? this._videoPlaybackRate(media, baseRate) : baseRate;
          try {
            if (active?.kind === 'video') media.defaultPlaybackRate = mediaRate;
            media.playbackRate = mediaRate;
          } catch { /* ignore */ }
        }
        this.shuttleSpeed = 0;
        this._hideStageMaskPreview?.();
      }
      this.root.classList.toggle('h3cx-timeline-expanded', effective);
      if (effective !== wasEffective) this._stageMaskLayoutDirty = true;
      if (this.track.parentNode !== this.root) {
        this.root.insertBefore(this.track, this.mobileNav?.parentNode === this.root ? this.mobileNav : null);
      }
      if (this.expandTrackBtn) {
        const iconName = effective ? 'minimize' : 'maximize';
        const label = effective ? 'Minimize timeline' : 'Expand timeline';
        if (this.expandTrackBtn.dataset.icon !== iconName) {
          this.expandTrackBtn.dataset.icon = iconName;
          decorateIcon(this.expandTrackBtn, iconName, label);
        }
        this.expandTrackBtn.setAttribute('aria-pressed', String(effective));
      }
      const editor = this.host?.editor;
      if (editor) {
        const regions = editor.regions?.();
        if (regions?.lane) regions.lane.hidden = effective;
        if (regions?.laneFooter) regions.laneFooter.hidden = effective;
        if (regions?.hint) regions.hint.hidden = effective && !regions.hint.classList?.contains?.('problem');
        if (effective) {
          if (!wasEffective || !editor.expandedTimeline?.active) {
            editor.expandedTimeline?.setPlaybackRate?.(this._effectivePlaybackRate());
            // Unhide expanded root BEFORE computing default zoom so viewportEl.clientWidth is live (not 0).
            editor.expandedTimeline?.setActive?.(true, {render: false});
            const targetZoom = this.currentZoom();
            editor.zoom = targetZoom;
            editor.expandedTimeline?.setZoom?.(targetZoom, {render: false});
            editor.expandedTimeline?.render?.();
            this.syncZoomControls(targetZoom);
          }
          this._syncExpandedLivePreview?.(this.host?.watch?.() ?? null);
        } else {
          if (wasEffective) {
            this._stopReverseShuttle?.();
            this.shuttleSpeed = 0;
            editor.expandedTimeline?.setPlaybackRate?.(this._effectivePlaybackRate());
          }
          editor.expandedTimeline?.setLivePreview?.(null);
          editor.expandedTimeline?.setActive?.(false);
          if (wasEffective) {
            this.syncZoomControls(this.layout.zoom);
            editor.laneEl?.style?.setProperty?.('--h3ct-zoom', String(this.layout.zoom));
            editor.setLaneView({zoom: this.layout.zoom});
            editor.flushHiddenViews?.();
            if (!forceCompact && (this._playerDirty || this._inspectorDirty)) {
              this._playerDirty = false;
              this._inspectorDirty = false;
              this.refresh();
            } else if (!forceCompact) {
              this.syncStageMaskPreview?.();
            }
            this.syncTransport?.();
          }
        }
      }
      if (effective && !wasEffective) this.syncTransport?.();
      if (!forceCompact) this._syncLivePip?.(this.host?.watch?.() ?? null);
    } finally {
      this._inApplyExpanded = false;
    }
  }

  applyLaneView() {
    const zoom = this.currentZoom();
    this.syncZoomControls(zoom);
    this.host?.editor.setLaneView({zoom});
  }

  splitter(name, axis, label) {
    const node = el('div', `h3cx-split h3cx-split-${axis} h3cx-split-${name}`);
    node.title = `${label} — drag, or use the arrow keys · double-click to reset`;
    // Dragging right grows Media Pool / References and shrinks the Inspector; dragging up grows the Timeline.
    const sign = (name === 'lib' || name === 'pool') ? 1 : -1;
    const size = () => {
      const target = name === 'track' ? this.track : name === 'pool' ? this.mediaPoolDrawer?.root : name === 'lib' ? this.library : (this.genHistoryVisible && !this.inspectorVisible ? this.genHistoryDrawer?.root : this.inspector);
      const rect = target?.getBoundingClientRect?.();
      const measured = rect ? (axis === 'v' ? rect.width : rect.height) : 0;
      return Number.isFinite(measured) && measured > 0 ? measured : this.paneLimits(name).min;
    };
    const set = (value) => {
      const {min, max} = this.paneLimits(name);
      this.layout[name] = Math.round(Math.min(max, Math.max(min, value)));
      this.applyLayout();
    };
    const handle = bindSplitter({
      element: node,
      orientation: axis === 'v' ? 'vertical' : 'horizontal',
      label,
      getLimits: () => this.paneLimits(name),
      getValue: () => this.layout[name] ?? size(),
      formatValueText: (value) => `${value} px`,
      step: 24,
      growKey: (name === 'lib' || name === 'pool') ? 'ArrowRight' : name === 'insp' ? 'ArrowLeft' : 'ArrowUp',
      shrinkKey: (name === 'lib' || name === 'pool') ? 'ArrowLeft' : name === 'insp' ? 'ArrowRight' : 'ArrowDown',
      onStep: (next) => set(next),
      onKeyChange: () => this.saveLayout(),
    });
    this._splitters.push(handle);
    node.addEventListener('pointerdown', (event) => {
      if (event.button !== 0) return;
      event.preventDefault();
      node.setPointerCapture?.(event.pointerId);
      node.classList.add('h3cx-dragging');
      const start = axis === 'v' ? event.clientX : event.clientY, base = size();
      const move = (e) => set(base + sign * ((axis === 'v' ? e.clientX : e.clientY) - start));
      const stop = () => {
        node.classList.remove('h3cx-dragging');
        node.removeEventListener('pointermove', move);
        node.removeEventListener('pointerup', stop);
        node.removeEventListener('pointercancel', stop);
        this.saveLayout();
      };
      node.addEventListener('pointermove', move);
      node.addEventListener('pointerup', stop);
      node.addEventListener('pointercancel', stop);
    });
    node.addEventListener('dblclick', () => {
      this.layout[name] = null;
      this.applyLayout();
      this.saveLayout();
    });
    return node;
  }

  setZoom(zoom, anchorX, {deferSave = false} = {}) {
    if (this._wheelZoomRaf && typeof cancelAnimationFrame === 'function') {
      cancelAnimationFrame(this._wheelZoomRaf);
      this._wheelZoomRaf = 0;
      this._wheelZoomFactor = 1;
    }
    const expanded = this.isTimelineExpanded();
    const current = this.currentZoom();
    const editor = this.host?.editor;
    const et = expanded ? editor?.expandedTimeline : null;
    const lane = editor?.activeLaneEl?.() ?? editor?.laneEl;
    const next = Math.min(ZOOM_MAX, Math.max(1, Number(zoom) || 1));
    if (Math.abs(next - current) < 1e-6 && (!expanded || this.layout.expandedZoom != null)) return;
    // Keep the moment under the pointer (or the middle of the view) locked in place without post-write scrollWidth reflow.
    let anchor = null;
    let fraction = 0, offset = 0;
    if (et?.getAnchorPoint) {
      anchor = et.getAnchorPoint(anchorX);
    } else if (lane) {
      const rect = lane.getBoundingClientRect();
      offset = anchorX == null ? rect.width / 2 : anchorX - rect.left;
      fraction = (lane.scrollLeft + offset) / (lane.scrollWidth || 1);
    }
    if (expanded) this.layout.expandedZoom = next;
    else this.layout.zoom = next;
    this.syncZoomControls(next);
    editor?.setLaneView({zoom: next});
    if (et?.applyAnchorPoint && anchor) et.applyAnchorPoint(anchor);
    else if (lane) lane.scrollLeft = Math.max(0, fraction * lane.scrollWidth - offset);
    if (deferSave) this._scheduleSaveLayout();
    else this.saveLayout();
  }

  zoomBy(factor, anchorX, options = {}) {
    this.setZoom(this.currentZoom() * factor, anchorX, options);
  }

  openNewProject(options = {}) {
    if (!this.host || this.newProjectDialog?.open) return;
    ensureThemeStyle();
    const host = this.host;
    const dialog = this.newProjectDialog = el('dialog', 'h3c-dialog h3cx-new-project');
    dialog.setAttribute('data-h3c-surface', '');
    dialog.setAttribute('aria-labelledby', 'h3cx-new-project-title');
    let dialogController = null;
    let submitting = false;
    dialog._submitting = false;
    const closeDialog = (opts) => {
      if (dialogController) dialogController.close(opts);
      else dialog.close?.();
    };
    const head = el('div', 'h3c-dialog-head');
    const titleEl = Object.assign(el('h2', 'h3c-dialog-title', 'New project'), {id: 'h3cx-new-project-title'});
    const closeX = el('button', 'h3c-dialog-close', '×');
    closeX.type = 'button';
    closeX.title = 'Close';
    closeX.setAttribute('aria-label', 'Close');
    closeX.addEventListener('click', () => {
      if (submitting) return;
      closeDialog();
    });
    head.append(titleEl, closeX);
    const titleField = el('label', 'h3cx-field');
    const titleInput = Object.assign(el('input'), {type: 'text', placeholder: 'Optional project title'});
    titleInput.setAttribute('aria-label', 'Project title (optional)');
    titleField.append(el('span', 'h3cx-label', 'Title (optional)'), titleInput);

    let defaultFolder = this.libraryManager?.defaultFolder || 'General';
    const requestedFolder = String(options?.folder ?? '').trim();
    const currentFolder = String(host._pendingFolder || host._currentFolder || host.projectStore?.lastLoaded?.folder || '').trim();
    const initialFolder = requestedFolder || currentFolder || defaultFolder;

    const folderField = el('div', 'h3cx-field');
    const folderSelectId = 'h3cx-new-project-folder';
    const folderLabel = el('label', 'h3cx-label', 'Folder');
    folderLabel.setAttribute('for', folderSelectId);
    const folderSelect = el('select', 'h3cx-new-project-folder');
    folderSelect.id = folderSelectId;
    folderSelect.setAttribute('aria-label', 'Project folder');
    const newFolderInput = Object.assign(el('input', 'h3cx-new-folder-input'), {type: 'text', placeholder: 'New folder name'});
    newFolderInput.setAttribute('aria-label', 'New folder name');
    newFolderInput.hidden = true;

    const populateFolderOptions = (folderList, fallbackDefault, selectedValue, {preserveMissing = false} = {}) => {
      const names = [];
      const seen = new Set();
      const add = (value) => {
        const clean = String(typeof value === 'string' ? value : value?.name ?? '').trim();
        if (!clean || clean === '__new__' || seen.has(clean)) return;
        seen.add(clean);
        names.push(clean);
      };
      for (const item of folderList ?? []) add(item);
      if (!seen.has(fallbackDefault)) {
        seen.add(fallbackDefault);
        names.unshift(fallbackDefault);
      }
      if (preserveMissing && selectedValue && selectedValue !== '__new__') add(selectedValue);

      folderSelect.replaceChildren();
      for (const name of names) {
        const opt = el('option', null, name);
        opt.value = name;
        folderSelect.append(opt);
      }
      const newOpt = el('option', null, '+ New folder…');
      newOpt.value = '__new__';
      folderSelect.append(newOpt);
      folderSelect.value = selectedValue === '__new__' ? '__new__' : (seen.has(selectedValue) ? selectedValue : fallbackDefault);
    };

    const seedFolders = [
      defaultFolder,
      ...(this.libraryManager?.folders ?? []),
      ...(this._knownFolders ?? []),
      initialFolder,
    ];
    populateFolderOptions(seedFolders, defaultFolder, initialFolder, {preserveMissing: true});
    folderField.append(folderLabel, folderSelect, newFolderInput);

    const starterField = el('div', 'h3cx-field');
    const starterSelectId = 'h3cx-new-project-starter';
    const starterLabel = el('label', 'h3cx-label', 'Starter template');
    const starterSelect = el('select', 'h3cx-new-project-starter');
    starterSelect.id = starterSelectId;
    bindLabeledControl({
      label: starterLabel,
      control: starterSelect,
      description: 'Starter sequence template',
    });
    const blankOpt = el('option', null, 'Blank project (0 clips)');
    blankOpt.value = '';
    starterSelect.append(blankOpt);
    for (const tpl of listStarterTemplates()) {
      const optLabel = tpl.joinLabel ? `${tpl.shortLabel} — ${tpl.joinLabel}` : tpl.shortLabel;
      const opt = el('option', null, optLabel);
      opt.value = tpl.id;
      starterSelect.append(opt);
    }
    const starterHint = el('p', 'h3cx-template-desc-hint', 'Start with an empty timeline, or pick an offline multi-clip starter sequence.');
    starterSelect.addEventListener('change', () => {
      const chosen = getStarterTemplate(starterSelect.value);
      const text = chosen
        ? (chosen.joinSummary ? `${chosen.description} ${chosen.joinSummary}.` : chosen.description)
        : 'Start with an empty timeline, or pick an offline multi-clip starter sequence.';
      setText(starterHint, text);
    });
    starterField.append(starterLabel, starterSelect, starterHint);

    const body = el('div', 'h3c-dialog-body');
    const message = el('p', 'h3cx-note');
    message.setAttribute('aria-live', 'polite');
    body.append(
      el('p', null, "Start a new project in this workflow. Timeline clips, Cast, generated Story results and selected references are cleared. Uploaded pictures, cached references, connected images and audio stay available. Generated files are kept."),
      el('p', null, 'Unapplied form drafts for the old Timeline are cleared.'),
      titleField,
      folderField,
      starterField,
      message,
    );
    const cancel = el('button', 'h3c-btn', 'Cancel');
    cancel.type = 'button';
    cancel.title = 'Keep this project open';
    cancel.addEventListener('click', () => {
      if (submitting) return;
      closeDialog();
    });
    const reason = host.newProjectBusy?.();
    const setInlineError = (text) => {
      message.removeAttribute('aria-live');
      message.setAttribute('role', 'alert');
      message.textContent = text;
      this.announcer?.announce(text, {politeness: 'assertive'});
    };
    const clearInlineError = () => {
      if (reason || submitting) return;
      if (message.getAttribute('role') === 'alert') {
        message.textContent = '';
        message.removeAttribute('role');
        message.setAttribute('aria-live', 'polite');
      }
    };
    const setSubmitting = (active) => {
      submitting = Boolean(active);
      dialog._submitting = submitting;
      create.disabled = submitting || !!reason;
      cancel.disabled = submitting;
      closeX.disabled = submitting;
      titleInput.disabled = submitting;
      folderSelect.disabled = submitting;
      newFolderInput.disabled = submitting;
      starterSelect.disabled = submitting;
    };
    dialog.addEventListener('cancel', (event) => {
      if (submitting) event.preventDefault();
    });
    folderSelect.addEventListener('change', () => {
      const isNew = folderSelect.value === '__new__';
      newFolderInput.hidden = !isNew;
      clearInlineError();
      if (isNew) newFolderInput.focus?.();
    });
    titleInput.addEventListener('input', clearInlineError);
    newFolderInput.addEventListener('input', clearInlineError);
    const submit = async () => {
      if (submitting || create.disabled) return;
      const isCreatingFolder = folderSelect.value === '__new__';
      const chosenFolder = isCreatingFolder
        ? newFolderInput.value.trim()
        : (String(folderSelect.value || '').trim() || defaultFolder);
      if (isCreatingFolder && !chosenFolder) {
        setInlineError('Enter a folder name.');
        newFolderInput.focus?.();
        return;
      }
      clearInlineError();
      setSubmitting(true);
      try {
        await host.newProject({
          title: titleInput.value.trim(),
          folder: chosenFolder,
          ...(isCreatingFolder ? {createFolder: true} : {}),
          ...(starterSelect.value ? {starterTemplateId: starterSelect.value} : {}),
        });
        setSubmitting(false);
        if (!dialog.open || this.newProjectDialog !== dialog) return;
        closeDialog();
      } catch (error) {
        setSubmitting(false);
        if (error?.postResetSaveFailure) {
          if (dialog.open) closeDialog();
          host.saved?.syncErrorBanner?.();
          this.showErrorNotice(error);
          return;
        }
        if (!dialog.open || this.newProjectDialog !== dialog) return;
        setInlineError(formatUserError(error, 'Could not create the project. Check your inputs and try again.'));
        create.focus?.();
      }
    };
    const create = el('button', 'h3c-btn h3c-btn-primary', 'Create project');
    create.type = 'button';
    create.title = 'Reset this Timeline inside the current workflow';
    create.addEventListener('click', submit);
    message.textContent = reason ?? '';
    create.disabled = !!reason;
    const submitOnEnter = (event) => {
      if (event.key === 'Enter') {
        event.preventDefault();
        submit();
      }
    };
    titleInput.addEventListener('keydown', submitOnEnter);
    newFolderInput.addEventListener('keydown', submitOnEnter);
    const foot = el('div', 'h3c-dialog-foot');
    foot.append(cancel, create);
    dialog.append(head, body, foot);
    dialogController = this._newProjectController = openAccessibleModalDialog(dialog, {
      mount: this.root,
      initialFocus: titleInput,
      fallbackFocus: () => this.root,
      removeOnClose: true,
      canDismiss: () => !submitting,
      onClose: () => {
        if (this.newProjectDialog === dialog) this.newProjectDialog = null;
        if (this._newProjectController === dialogController) this._newProjectController = null;
      },
    });

    if (typeof host.libraryRequest === 'function') {
      Promise.resolve(host.libraryRequest('/h3c/library/projects?view=active&include_projects=0'))
        .then((data) => {
          if (!dialog.open || this.newProjectDialog !== dialog) return;
          if (!data || data.ok === false || !Array.isArray(data.folders)) return;
          const names = data.folders
            .map((f) => String(typeof f === 'string' ? f : f?.name ?? '').trim())
            .filter(Boolean);
          if (typeof data.default_folder === 'string' && data.default_folder.trim()) {
            defaultFolder = data.default_folder.trim();
          }
          this._knownFolders = names;
          populateFolderOptions(names, defaultFolder, folderSelect.value, {preserveMissing: false});
        })
        .catch(() => {});
    }
  }

  showConflictBanner({
    onKeepSaved,
    onLoadWorkflow,
    message = 'Saved draft differs from workflow.',
    keepLabel = 'Keep saved draft',
    loadLabel = 'Load from workflow',
  } = {}) {
    this.hideSyncNotice();
    this._conflictCallbacks = {onKeepSaved, onLoadWorkflow};
    setText(this.conflictText, message);
    setText(this.keepSavedBtn, keepLabel);
    setText(this.loadWorkflowBtn, loadLabel);
    this.conflictBanner.hidden = false;
  }

  hideConflictBanner() {
    this._conflictCallbacks = null;
    if (this.conflictBanner) this.conflictBanner.hidden = true;
  }

  showPersistenceErrorBanner({
    message = 'Autosave failed. Your unsaved changes are still in memory.',
    retryLabel = 'Retry save',
    onRetry = null,
    kind = 'save',
  } = {}) {
    this._persistenceErrorCallback = typeof onRetry === 'function' ? onRetry : null;
    if (this.persistenceErrorText) setText(this.persistenceErrorText, message);
    if (this.persistenceRetryBtn) {
      setText(this.persistenceRetryBtn, retryLabel);
      this.persistenceRetryBtn.disabled = false;
      this.persistenceRetryBtn.hidden = !this._persistenceErrorCallback;
    }
    if (this.persistenceErrorBanner) {
      this.persistenceErrorBanner.dataset.kind = kind;
      this.persistenceErrorBanner.hidden = false;
    }
  }

  hidePersistenceErrorBanner() {
    this._persistenceErrorCallback = null;
    if (this.persistenceRetryBtn) this.persistenceRetryBtn.disabled = false;
    if (this.persistenceErrorBanner) this.persistenceErrorBanner.hidden = true;
  }

  syncModelPreflight(
    report = this.host?.modelPreflightState?.() ?? this.host?.modelPreflight ?? null,
    { reason = null, resolvedReport = null } = {},
  ) {
    if (!this.preflightBanner) return;
    const hadFocus = Boolean(
      this._preflightHadFocus
      || (document.activeElement
        && (this.preflightBanner === document.activeElement || this.preflightBanner.contains?.(document.activeElement))),
    );
    const movePreflightFocus = (target) => {
      if (!hadFocus || !target) return;
      if (this._preflightLock?.busy) {
        this._pendingPreflightFocusTarget = target;
      } else {
        this._pendingPreflightFocusTarget = null;
        this._preflightHadFocus = false;
        target.focus?.({ preventScroll: true });
      }
    };
    if (!report || report.ok) {
      const hasPendingResolvedAction = typeof this.host?.hasPendingPreflightAction === 'function'
        && Boolean(this.host.hasPendingPreflightAction());
      const showResolvedReady = reason !== 'dismissed'
        && hasPendingResolvedAction
        && (reason === 'resolved' || report?.resolved === true || report?.ok === true);
      if (showResolvedReady) {
        const renderKey = 'resolved:ready';
        if (this._lastPreflightKey === renderKey && !this.preflightBanner.hidden) return;
        this._lastPreflightKey = renderKey;
        this._preflightMissing = [];
        this._preflightRowControls = [];
        this.preflightBanner.classList.remove('is-warn');
        this.preflightBanner.classList.add('is-resolved');
        this.preflightBanner.setAttribute('role', 'status');
        this.preflightBanner.hidden = false;
        const readyMessage = 'All missing workflow models relinked. Ready to render.';
        setText(this.preflightTitle, readyMessage);
        if (this.preflightRelinkAllBtn) this.preflightRelinkAllBtn.hidden = true;
        if (this.preflightRenderNowBtn) this.preflightRenderNowBtn.hidden = false;
        if (this.preflightRetryBtn) this.preflightRetryBtn.hidden = true;
        if (this.preflightRefreshBtn) this.preflightRefreshBtn.hidden = true;
        if (this.preflightProceedBtn) this.preflightProceedBtn.hidden = true;
        if (this.preflightList) {
          this.preflightList.hidden = true;
          this.preflightList.replaceChildren();
        }
        movePreflightFocus(this.preflightRenderNowBtn ?? this.preflightDismissBtn);
        this.announcer?.announce(readyMessage, { politeness: 'polite' });
        this.onModelPreflightResult?.(report ?? resolvedReport, { reason: reason ?? 'resolved' });
        return;
      }
      const wasVisible = !this.preflightBanner.hidden;
      const wasVisibleWithMissing = wasVisible && (this._preflightMissing?.length > 0);
      this.preflightBanner.hidden = true;
      this.preflightBanner.classList.remove('is-warn', 'is-resolved');
      this.preflightBanner.setAttribute('role', 'alert');
      if (this.preflightRelinkAllBtn) this.preflightRelinkAllBtn.hidden = true;
      if (this.preflightRenderNowBtn) this.preflightRenderNowBtn.hidden = true;
      if (this.preflightList) this.preflightList.replaceChildren();
      this._preflightRowControls = [];
      this._preflightMissing = [];
      this._lastPreflightKey = '';
      if (wasVisibleWithMissing && (reason === 'resolved' || report?.ok === true)) {
        const resolvedMessage = 'All missing workflow models relinked.';
        this.showStatusToast?.(resolvedMessage, { announce: false });
        this.announcer?.announce(resolvedMessage, { politeness: 'polite' });
      } else if (wasVisible && reason === 'dismissed') {
        this.announcer?.announce('Model preflight notice dismissed.', { politeness: 'polite' });
      }
      if (reason === 'resolved' || report?.ok === true) {
        this.onModelPreflightResult?.(report ?? resolvedReport, { reason });
      }
      if (hadFocus) {
        const fallback = this.root?.querySelector?.('button:not([hidden]):not([disabled])') ?? this.root;
        movePreflightFocus(fallback);
      }
      return;
    }
    const unavailable = Boolean(report.unavailable);
    const missing = Array.isArray(report.missing) ? report.missing : [];
    const hasPendingAction = typeof this.host?.hasPendingPreflightAction === 'function'
      ? Boolean(this.host.hasPendingPreflightAction())
      : true;
    const renderKey = JSON.stringify({
      unavailable,
      hasPendingAction,
      warning: report.warning || '',
      missing: missing.map((item) => [
        item.nodeId,
        item.nodeTitle,
        item.inputName,
        item.missingFile,
        item.suggestions,
        item.installedModels,
      ]),
    });
    if (this._lastPreflightKey === renderKey && !this.preflightBanner.hidden) return;
    this._lastPreflightKey = renderKey;
    this._preflightMissing = missing;
    this.preflightBanner.classList.remove('is-resolved');
    this.preflightBanner.classList.toggle('is-warn', unavailable);
    this.preflightBanner.setAttribute('role', 'alert');
    this.preflightBanner.hidden = false;
    if (this.preflightRenderNowBtn) this.preflightRenderNowBtn.hidden = true;
    if (unavailable) {
      setText(this.preflightTitle, report.warning || 'Model preflight could not check installed ComfyUI models.');
      if (this.preflightRelinkAllBtn) this.preflightRelinkAllBtn.hidden = true;
      if (this.preflightRetryBtn) this.preflightRetryBtn.hidden = true;
      if (this.preflightRefreshBtn) {
        this.preflightRefreshBtn.hidden = false;
        setText(this.preflightRefreshBtn, 'Re-check');
      }
      if (this.preflightProceedBtn) this.preflightProceedBtn.hidden = !hasPendingAction;
      this._preflightRowControls = [];
      if (this.preflightList) {
        this.preflightList.hidden = true;
        this.preflightList.replaceChildren();
      }
      movePreflightFocus(this.preflightRefreshBtn ?? this.preflightProceedBtn);
      this.announcer?.announce(this.preflightTitle.textContent, { politeness: 'assertive' });
      return;
    }
    const count = missing.length;
    const hasSuggested = missing.some((entry) => Array.isArray(entry.suggestions) && entry.suggestions.length > 0);
    setText(
      this.preflightTitle,
      `Render blocked: ${count} missing model ${count === 1 ? 'file' : 'files'} in workflow loader ${count === 1 ? 'node' : 'nodes'}. Relink installed models below or jump to a node, then re-check.`,
    );
    if (this.preflightRelinkAllBtn) this.preflightRelinkAllBtn.hidden = !hasSuggested;
    if (this.preflightRetryBtn) this.preflightRetryBtn.hidden = !hasPendingAction;
    if (this.preflightRefreshBtn) {
      this.preflightRefreshBtn.hidden = false;
      setText(this.preflightRefreshBtn, 'Refresh models');
    }
    if (this.preflightProceedBtn) this.preflightProceedBtn.hidden = true;
    const rowControls = [];
    if (this.preflightList) {
      this.preflightList.hidden = false;
      const busy = Boolean(this._preflightLock?.busy);
      const items = missing.map((entry) => {
        const li = el('li', 'h3cx-preflight-item');
        const body = el('div', 'h3cx-preflight-item-body');
        const heading = entry.nodeTitle && entry.nodeTitle !== entry.classType
          ? `${entry.nodeTitle} (${entry.classType} · ${entry.inputName})`
          : `${entry.classType || entry.nodeTitle} · ${entry.inputName}`;
        body.append(el('span', 'h3cx-preflight-node', heading));
        body.append(el('span', 'h3cx-preflight-missing', `Missing: ${entry.missingFile}`));
        const installedModels = Array.isArray(entry.installedModels)
          ? entry.installedModels
          : (Array.isArray(entry.suggestions) ? entry.suggestions : []);
        if (installedModels.length > 0) {
          const relinkRow = el('div', 'h3cx-preflight-relink');
          const select = el('select', 'h3cx-preflight-select');
          select.setAttribute('aria-label', `Select installed model for ${entry.nodeTitle || entry.classType} (${entry.inputName})`);
          const defaultModel = entry.suggestions?.[0] ?? installedModels[0];
          for (const model of installedModels) {
            const opt = el('option', null, model);
            opt.value = model;
            if (model === defaultModel) opt.selected = true;
            select.append(opt);
          }
          select.value = defaultModel;
          select.disabled = busy;
          const applyBtn = button('Apply', `Relink ${entry.nodeTitle || entry.classType} to the selected model`, () => (
            this._runPreflightAction(applyBtn, 'Applying…', async () => {
              this.hideErrorNotice();
              try {
                await this.host?.relinkWorkflowModels?.([{
                  nodeId: entry.nodeId,
                  inputName: entry.inputName,
                  value: select.value,
                }]);
              } catch (error) {
                this._showRecoveryError('Could not relink model', error);
              }
            })
          ), 'h3ct-primary h3cx-preflight-apply');
          applyBtn.setAttribute('aria-label', `Apply selected model for ${entry.nodeTitle || entry.classType} (${entry.inputName})`);
          applyBtn.disabled = busy;
          rowControls.push(select, applyBtn);
          relinkRow.append(select, applyBtn);
          body.append(relinkRow);
        } else {
          body.append(el('span', 'h3cx-preflight-choices', 'No compatible models installed in this ComfyUI folder.'));
        }
        const jumpBtn = button('Jump to node', `Select ${entry.nodeTitle || entry.classType} on the ComfyUI canvas`, () => {
          this.host?.focusWorkflowNode?.(entry.nodeId);
        }, 'h3cx-preflight-jump');
        li.append(body, jumpBtn);
        return li;
      });
      this.preflightList.replaceChildren(...items);
    }
    this._preflightRowControls = rowControls;
    const nextSelect = rowControls.find((ctrl) => String(ctrl.tagName || '').toUpperCase() === 'SELECT');
    movePreflightFocus(nextSelect ?? this.preflightRetryBtn ?? this.preflightRefreshBtn);
    this.announcer?.announce(this.preflightTitle.textContent, { politeness: 'assertive' });
  }

  hideModelPreflightBanner() {
    this._lastPreflightKey = '';
    this._preflightRowControls = [];
    this._preflightMissing = [];
    if (this.preflightBanner) {
      this.preflightBanner.hidden = true;
      this.preflightBanner.classList.remove('is-warn', 'is-resolved');
      this.preflightBanner.setAttribute('role', 'alert');
    }
    if (this.preflightRelinkAllBtn) this.preflightRelinkAllBtn.hidden = true;
    if (this.preflightRenderNowBtn) this.preflightRenderNowBtn.hidden = true;
    if (this.preflightList) this.preflightList.replaceChildren();
  }

  _isSyncNoticeHeld() {
    return Boolean(this._syncNoticeHover || this._syncNoticeFocus
      || this.syncNoticeBanner?.matches?.(':hover')
      || (document.activeElement && this.syncNoticeBanner?.contains?.(document.activeElement)));
  }

  _pauseSyncNoticeTimer() {
    if (this._syncNoticeTimer) {
      clearTimeout(this._syncNoticeTimer);
      this._syncNoticeTimer = null;
    }
  }

  _resumeSyncNoticeTimer() {
    if (this.syncNoticeBanner?.hidden || !(this._syncNoticeAutoMs > 0) || this._isSyncNoticeHeld()) return;
    this._pauseSyncNoticeTimer();
    const timer = setTimeout(() => {
      this._syncNoticeTimer = null;
      const cb = this._syncNoticeOnDismiss;
      this.hideSyncNotice();
      cb?.();
    }, this._syncNoticeAutoMs);
    timer?.unref?.();
    this._syncNoticeTimer = timer;
  }

  showSyncNotice(detail, {onDismiss = null, autoHideMs = 6000} = {}) {
    let text = '';
    if (typeof detail === 'string') {
      text = detail.trim();
    } else if (detail && typeof detail === 'object') {
      const title = String(detail.title || '').trim();
      const parts = [];
      if (title) parts.push(`“${title}”`);
      if (Number.isFinite(detail.clipCount)) {
        parts.push(`${detail.clipCount} ${detail.clipCount === 1 ? 'clip' : 'clips'}`);
      }
      const suffix = parts.length ? ` (${parts.join(' · ')})` : '';
      text = `Updated externally${suffix} — synced.`;
    }
    if (!text) {
      this.hideSyncNotice();
      return;
    }
    this._pauseSyncNoticeTimer();
    setText(this.syncNoticeText, text);
    this._syncNoticeOnDismiss = onDismiss;
    this._syncNoticeAutoMs = Number.isFinite(autoHideMs) && autoHideMs > 0 ? autoHideMs : 0;
    this.syncNoticeBanner.hidden = false;
    this._resumeSyncNoticeTimer();
  }

  hideSyncNotice() {
    this._pauseSyncNoticeTimer();
    this._syncNoticeAutoMs = 0;
    this._syncNoticeHover = false;
    this._syncNoticeFocus = false;
    this._syncNoticeOnDismiss = null;
    if (this.syncNoticeText) setText(this.syncNoticeText, '');
    if (this.syncNoticeBanner) this.syncNoticeBanner.hidden = true;
  }

  _isUndoToastHeld() {
    return Boolean(this._undoToastHover || this._undoToastFocus
      || this.undoToast?.matches?.(':hover')
      || (typeof document !== 'undefined' && document.activeElement && this.undoToast?.contains?.(document.activeElement)));
  }

  _pauseUndoToastTimer() {
    if (this._undoToastTimer) {
      clearTimeout(this._undoToastTimer);
      this._undoToastTimer = null;
    }
  }

  _resumeUndoToastTimer() {
    if (this.undoToast?.hidden || !(this._undoToastAutoMs > 0) || this._isUndoToastHeld()) return;
    this._pauseUndoToastTimer();
    const timer = setTimeout(() => {
      this._undoToastTimer = null;
      const cb = this._undoToastOnDismiss;
      this.hideUndoToast();
      cb?.();
    }, this._undoToastAutoMs);
    timer?.unref?.();
    this._undoToastTimer = timer;
  }

  showUndoToast(message, {onUndo = null, onDismiss = null, autoHideMs = 6000} = {}) {
    const text = String(message ?? '').trim();
    if (!text) {
      this.hideUndoToast();
      return;
    }
    this._pauseUndoToastTimer();
    setText(this.undoToastText, text);
    this._undoToastOnUndo = typeof onUndo === 'function' ? onUndo : null;
    this._undoToastOnDismiss = typeof onDismiss === 'function' ? onDismiss : null;
    this._undoToastAutoMs = Number.isFinite(autoHideMs) && autoHideMs > 0 ? autoHideMs : 0;
    if (this.undoToast) this.undoToast.hidden = false;
    this._resumeUndoToastTimer();
    this.announcer?.announce(text, {politeness: 'polite'});
  }

  hideUndoToast() {
    this._pauseUndoToastTimer();
    this._undoToastAutoMs = 0;
    this._undoToastHover = false;
    this._undoToastFocus = false;
    this._undoToastOnUndo = null;
    this._undoToastOnDismiss = null;
    if (this.undoToastText) setText(this.undoToastText, '');
    if (this.undoToast) this.undoToast.hidden = true;
  }

  _isStatusToastHeld() {
    return Boolean(this._statusToastHover || this._statusToastFocus
      || this.statusToast?.matches?.(':hover')
      || (typeof document !== 'undefined' && document.activeElement && this.statusToast?.contains?.(document.activeElement)));
  }

  _pauseStatusToastTimer() {
    if (this._statusToastTimer) {
      clearTimeout(this._statusToastTimer);
      this._statusToastTimer = null;
    }
  }

  _resumeStatusToastTimer() {
    if (this.statusToast?.hidden || !(this._statusToastAutoMs > 0) || this._isStatusToastHeld()) return;
    this._pauseStatusToastTimer();
    const timer = setTimeout(() => {
      this._statusToastTimer = null;
      this.hideStatusToast();
    }, this._statusToastAutoMs);
    timer?.unref?.();
    this._statusToastTimer = timer;
  }

  showStatusToast(message, {error = false, autoHideMs = 5000, announce = true} = {}) {
    const isError = Boolean(error);
    const text = isError
      ? (message == null || (typeof message === 'string' && !message.trim()) ? '' : formatUserError(message))
      : String(message ?? '').trim();
    if (!text) {
      this.hideStatusToast();
      return;
    }
    this._pauseStatusToastTimer();
    if (this.statusToast) {
      this.statusToast.setAttribute('role', isError ? 'alert' : 'status');
      this.statusToast.setAttribute('aria-live', isError ? 'assertive' : 'polite');
      this.statusToast.classList?.toggle?.('is-error', isError);
      this.statusToast.hidden = false;
    }
    if (this.statusToastText) setText(this.statusToastText, text);
    this._statusToastAutoMs = (!isError && Number.isFinite(autoHideMs) && autoHideMs > 0) ? autoHideMs : 0;
    this._resumeStatusToastTimer();
    if (announce !== false) {
      this.announcer?.announce(text, {politeness: isError ? 'assertive' : 'polite'});
    }
  }

  hideStatusToast() {
    this._pauseStatusToastTimer();
    this._statusToastAutoMs = 0;
    this._statusToastHover = false;
    this._statusToastFocus = false;
    if (this.statusToastText) setText(this.statusToastText, '');
    if (this.statusToast) {
      this.statusToast.classList?.remove?.('is-error');
      this.statusToast.hidden = true;
    }
  }

  _isActivityHeld() {
    return Boolean(this._activityHover || this._activityFocus
      || this.activity?.matches?.(':hover')
      || (document.activeElement && this.activity?.contains?.(document.activeElement)));
  }

  _pauseActivityTimer() {
    if (this._activityAutoTimer) {
      clearTimeout(this._activityAutoTimer);
      this._activityAutoTimer = null;
    }
  }

  _resumeActivityTimer() {
    if (!this._activityOverride || !(this._activityAutoMs > 0) || this._isActivityHeld()) return;
    this._pauseActivityTimer();
    const timer = setTimeout(() => {
      this._activityAutoTimer = null;
      this.hideActivity();
    }, this._activityAutoMs);
    timer?.unref?.();
    this._activityAutoTimer = timer;
  }

  showActivity({text = '', onStop = null, actionLabel = '', onAction = null, error = false, autoHideMs = 5000} = {}) {
    this._pauseActivityTimer();
    this._stillBatchActivity = false;
    const isError = Boolean(error);
    const displayText = text ? (isError ? formatUserError(text) : String(text)) : '';
    const hasStop = typeof onStop === 'function';
    const hasAction = Boolean(actionLabel) && typeof onAction === 'function';
    this._activityOverride = {text: displayText, onStop, actionLabel, onAction, error: isError};
    setText(this.writerMessage, displayText);
    this.activityStopBtn.hidden = !hasStop;
    if (this.stillBatchRetryBtn) this.stillBatchRetryBtn.hidden = true;
    if (this.stillBatchSkipBtn) this.stillBatchSkipBtn.hidden = true;
    if (this.stillBatchCancelBtn) this.stillBatchCancelBtn.hidden = true;
    setText(this.activityActionBtn, actionLabel);
    this.activityActionBtn.hidden = !hasAction;
    if (this.activityDismissBtn) this.activityDismissBtn.hidden = !displayText || hasStop;
    this.activity?.classList?.toggle?.('is-error', isError);
    this._activityAutoMs = (!hasStop && !hasAction && !isError && displayText && Number.isFinite(autoHideMs) && autoHideMs > 0)
      ? autoHideMs : 0;
    this._syncActivityVisibility();
    this._resumeActivityTimer();
    if (displayText) {
      this.announcer?.announce(displayText, {politeness: isError ? 'assertive' : 'polite'});
    }
  }

  hideActivity() {
    this._pauseActivityTimer();
    this._activityAutoMs = 0;
    this._activityHover = false;
    this._activityFocus = false;
    this._stillBatchActivity = false;
    this._activityOverride = null;
    if (this.writerMessage) setText(this.writerMessage, '');
    if (this.activityStopBtn) this.activityStopBtn.hidden = true;
    if (this.stillBatchRetryBtn) this.stillBatchRetryBtn.hidden = true;
    if (this.stillBatchSkipBtn) this.stillBatchSkipBtn.hidden = true;
    if (this.stillBatchCancelBtn) this.stillBatchCancelBtn.hidden = true;
    if (this.activityActionBtn) this.activityActionBtn.hidden = true;
    if (this.activityDismissBtn) this.activityDismissBtn.hidden = true;
    this.activity?.classList?.remove?.('is-error');
    this._syncActivityVisibility?.();
  }

  showErrorNotice(message) {
    if (message == null || (typeof message === 'string' && !message.trim())) {
      this.hideErrorNotice();
      return;
    }
    const text = formatUserError(message);
    if (!text) {
      this.hideErrorNotice();
      return;
    }
    if (this.errorToastText) setText(this.errorToastText, text);
    if (this.errorToast) this.errorToast.hidden = false;
    this.announcer?.announce(text, { politeness: 'assertive' });
  }

  hideErrorNotice() {
    if (this.errorToastText) setText(this.errorToastText, '');
    if (this.errorToast) this.errorToast.hidden = true;
  }

  _activeDiagnosticsProjectId() {
    const host = this.host;
    if (!host) return null;
    const rawPid = typeof host.projectId === 'function' ? host.projectId() : host.projectId;
    const pid = rawPid || host.projectStore?.projectId || host.existingProjectId?.() || null;
    return typeof pid === 'string' && pid.trim() ? pid.trim() : null;
  }

  _setShortcutsDiagnosticsStatus(message = '', { isError = false } = {}) {
    const elStatus = this.shortcutsDiagnosticsStatus;
    if (!elStatus) return;
    const text = typeof message === 'string' ? message.trim() : '';
    elStatus.textContent = text;
    elStatus.hidden = !text;
    elStatus.classList?.toggle?.('is-error', Boolean(text && isError));
    elStatus.setAttribute?.('role', isError ? 'alert' : 'status');
  }

  async downloadDiagnostics({ buttonEl = null, reportToProjectNote = false } = {}) {
    this._diagnosticsLock ??= createAsyncLock();
    return runAsyncAction(
      { button: buttonEl, busyLabel: 'Downloading…', lock: this._diagnosticsLock },
      async () => {
        const inShortcutsDialog = Boolean(
          this.shortcutsDialog?.open ||
          (buttonEl && this.shortcutsDiagnosticsBtn && buttonEl === this.shortcutsDiagnosticsBtn),
        );
        const inProjectSettings = Boolean(
          reportToProjectNote ||
          (buttonEl && this.projectDiagnosticsBtn && buttonEl === this.projectDiagnosticsBtn),
        );
        if (inShortcutsDialog) this._setShortcutsDiagnosticsStatus('');
        try {
          const basePath = '/h3c/diagnostics/bundle';
          const projectId = this._activeDiagnosticsProjectId();
          const url = projectId
            ? `${basePath}?project_id=${encodeURIComponent(projectId)}`
            : basePath;
          if (typeof globalThis.fetch !== 'function') {
            throw new Error('Diagnostics download is unavailable right now.');
          }
          const resp = await globalThis.fetch(url, { method: 'GET', cache: 'no-store' });
          if (!resp || !resp.ok) {
            let detail = '';
            try {
              const errData = await resp?.json?.();
              if (errData?.error) detail = String(errData.error);
            } catch {}
            throw new Error(detail || `Diagnostics request failed (HTTP ${resp?.status ?? 'error'}).`);
          }
          const disposition = resp.headers?.get?.('content-disposition') || '';
          const match = /filename\*?=(?:UTF-8''|"?)([^";\r\n]+)"?/i.exec(disposition);
          const filename = (match?.[1] || '').trim() || 'h3c-diagnostics.json';
          let blob = null;
          if (typeof resp.blob === 'function') {
            blob = await resp.blob();
          } else if (typeof resp.text === 'function') {
            const text = await resp.text();
            blob = typeof Blob === 'function' ? new Blob([text], { type: 'application/json' }) : null;
          }
          if (blob && typeof URL?.createObjectURL === 'function') {
            const objectUrl = URL.createObjectURL(blob);
            try {
              this._downloadFileUrl(objectUrl, filename);
            } finally {
              if (typeof URL.revokeObjectURL === 'function') {
                const timer = setTimeout(() => {
                  try { URL.revokeObjectURL(objectUrl); } catch {}
                }, 1000);
                timer?.unref?.();
              }
            }
          } else {
            this._downloadFileUrl(url, filename);
          }
          if (inShortcutsDialog) {
            this._setShortcutsDiagnosticsStatus('Diagnostics bundle downloaded.');
          }
          if (inProjectSettings && this.projectActionNote) {
            this.projectActionNote.textContent = 'Diagnostics bundle downloaded.';
          }
          this.showStatusToast?.('Diagnostics bundle downloaded.');
          return { ok: true, filename };
        } catch (error) {
          const detail = formatUserError(error, 'Something went wrong. Please try again.');
          const prefix = 'Could not download diagnostics';
          const message = !detail.toLowerCase().startsWith(prefix.toLowerCase())
            ? `${prefix}: ${detail}`
            : detail;
          if (inShortcutsDialog) {
            this._setShortcutsDiagnosticsStatus(message, { isError: true });
          }
          if (inProjectSettings && this.projectActionNote) {
            this.projectActionNote.textContent = message;
          }
          this._showRecoveryError('Could not download diagnostics', error);
          return { ok: false, error };
        }
      },
    );
  }

  _showRecoveryError(prefix, error) {
    const detail = formatUserError(error, 'Something went wrong. Please try again.');
    const message = prefix && !detail.toLowerCase().startsWith(prefix.toLowerCase())
      ? `${prefix}: ${detail}`
      : detail;
    if (this.host && typeof this.host.feedMessage === 'string' && this.host.feedMessage) {
      const feed = this.host.feedMessage.trim();
      if (feed === message || feed === detail || feed.endsWith(detail)) {
        try { this.host.feedMessage = null; } catch {}
        this.refreshProgress?.();
      }
    }
    if (this.errorToast && this.errorToastText) {
      this.showErrorNotice(message);
    } else {
      this.showActivity({ text: message, error: true });
    }
  }

  _resolveStillBatchLock(host = this.host) {
    const hostLock = typeof host?.stillBatchLock === 'function'
      ? host.stillBatchLock()
      : (host?.stillBatchLock?.run ? host.stillBatchLock : null);
    const editorHost = host?.editor?.host;
    const editorHostLock = typeof editorHost?.stillBatchLock === 'function'
      ? editorHost.stillBatchLock()
      : (editorHost?.stillBatchLock?.run ? editorHost.stillBatchLock : null);
    const controlLock = host?.editor?.stillBatch?.recoveryLock ?? null;
    const lock = hostLock ?? editorHostLock ?? controlLock ?? this._stillBatchLock ?? null;
    if (lock && lock !== this._activeStillBatchLock) {
      this._unsubStillBatchLock?.();
      this._activeStillBatchLock = lock;
      this._unsubStillBatchLock = typeof lock.subscribe === 'function' && typeof this._syncStillBatchBusy === 'function'
        ? lock.subscribe(this._syncStillBatchBusy)
        : null;
      this._syncStillBatchBusy?.(Boolean(lock.busy));
    }
    return lock;
  }

  _syncStillBatchActivity(host, watch = null) {
    const batch = host?.stillBatch?.() ?? host?.editor?.host?.stillBatch?.() ?? null;
    if (batch) {
      if (this._activityOverride && !this._stillBatchActivity) return;
      const lock = this._resolveStillBatchLock(host);
      const scopedWatch = watch ?? host?.watch?.() ?? host?.editor?.host?.watch?.() ?? null;
      const titleOf = (id) => host?.titleOf?.(id) ?? host?.editor?.host?.titleOf?.(id) ?? '';
      const nodeTypeOf = (id) => host?.nodeTypeOf?.(id) ?? host?.editor?.host?.nodeTypeOf?.(id) ?? '';
      const isPaused = batch.state === 'paused';
      const status = isPaused ? {state: 'ok', warn: false, label: '', title: ''} : watchStatus(scopedWatch);
      if (this.connectionPill) {
        if (status.warn) {
          this.connectionPill.hidden = false;
          setText(this.connectionPill, status.label);
          this.connectionPill.title = status.title;
          this.connectionPill.classList.toggle('is-reconnecting', status.state === 'reconnecting');
          this.connectionPill.classList.toggle('is-stalled', status.state === 'stalled');
          this._stillBatchWarnActive = true;
        } else if (this._stillBatchWarnActive) {
          this.connectionPill.hidden = true;
          setText(this.connectionPill, '');
          this.connectionPill.title = '';
          this.connectionPill.classList.remove('is-reconnecting', 'is-stalled');
          this._stillBatchWarnActive = false;
        }
      }
      if (isPaused) {
        const text = stillBatchProgressText(batch, scopedWatch, {titleOf, nodeTypeOf, includeError: true});
        this.showActivity({text, error: true});
        if (this.stillBatchRetryBtn) this.stillBatchRetryBtn.hidden = false;
        if (this.stillBatchSkipBtn) this.stillBatchSkipBtn.hidden = false;
        if (this.stillBatchCancelBtn) this.stillBatchCancelBtn.hidden = false;
        this._syncStillBatchBusy?.(Boolean(lock?.busy));
        this._stillBatchActivity = true;
        this._syncActivityVisibility?.();
      } else {
        const hasInterruptError = Boolean(batch.interruptError);
        const text = stillBatchProgressText(batch, scopedWatch, {
          titleOf,
          nodeTypeOf,
          includeStatus: !this.connectionPill,
          includeError: hasInterruptError,
        });
        const cancel = host?.cancelStillBatch ? () => host.cancelStillBatch()
          : host?.editor?.host?.cancelStillBatch ? () => host.editor.host.cancelStillBatch()
          : null;
        const stop = host?.stopStillBatch ? () => host.stopStillBatch()
          : host?.editor?.host?.stopStillBatch ? () => host.editor.host.stopStillBatch()
          : null;
        this.showActivity({text, onStop: cancel ?? stop, error: hasInterruptError});
        if (this.stillBatchRetryBtn) this.stillBatchRetryBtn.hidden = true;
        if (this.stillBatchSkipBtn) this.stillBatchSkipBtn.hidden = true;
        if (this.stillBatchCancelBtn) this.stillBatchCancelBtn.hidden = true;
        this._stillBatchActivity = true;
        this._syncActivityVisibility?.();
      }
    } else if (this._stillBatchActivity) {
      this._stillBatchActivity = false;
      this.hideActivity();
    }
  }

  _currentProjectId(host = this.host) {
    if (!host) return null;
    const rawPid = typeof host.projectId === 'function' ? host.projectId() : host.projectId;
    return rawPid || host.projectStore?.projectId || host.existingProjectId?.() || null;
  }

  _isHostContextCurrent(expectedHost, expectedProjectId, expectedSwitchToken) {
    return Boolean(
      expectedHost
      && this.host === expectedHost
      && !this.root?.hidden
      && this._currentProjectId(expectedHost) === expectedProjectId
      && (this._projectSwitchToken ?? 0) === expectedSwitchToken,
    );
  }

  _jumpToFailedNode() {
    const { failure } = resolveStudioFailureContext(this.host);
    const nodeId = String(failure?.node ?? '').trim();
    if (!nodeId || typeof this.host?.focusWorkflowNode !== 'function') return false;
    const focused = this.host.focusWorkflowNode(nodeId);
    if (!focused) {
      this.showStatusToast?.('Could not find the failing node in the current workflow.');
    }
    return focused;
  }

  _copyRenderFailure() {
    return runAsyncAction(
      { button: this.copyFailureButton, busyLabel: 'Copying…' },
      async () => {
        const host = this.host;
        const projectId = this._currentProjectId(host);
        const switchToken = this._projectSwitchToken ?? 0;
        const { failure, clipNumber, stepLabel } = resolveStudioFailureContext(host);
        if (!failure) return false;
        const text = formatRenderFailureForCopy(failure, {
          titleOf: (id) => host?.titleOf?.(id) ?? '',
          box: clipNumber ?? stepLabel ?? null,
        });
        if (!text) return false;
        const clipboard = globalThis.navigator?.clipboard;
        if (!clipboard || typeof clipboard.writeText !== 'function') {
          this._showRecoveryError('Could not copy error', new Error('Clipboard access is unavailable in this browser.'));
          return false;
        }
        try {
          await clipboard.writeText(text);
          if (!this._isHostContextCurrent(host, projectId, switchToken)) return false;
          this.showStatusToast?.('Render error copied to clipboard.');
          return true;
        } catch (error) {
          if (!this._isHostContextCurrent(host, projectId, switchToken)) return false;
          this._showRecoveryError('Could not copy error', error);
          return false;
        }
      },
    );
  }

  _checkFailedModels() {
    this._preflightLock ??= createAsyncLock();
    return runAsyncAction(
      { button: this.checkFailedModelsButton, busyLabel: 'Checking…', lock: this._preflightLock },
      async () => {
        const host = this.host;
        const projectId = this._currentProjectId(host);
        const switchToken = this._projectSwitchToken ?? 0;
        this.hideErrorNotice();
        try {
          const result = await host?.recheckModelPreflight?.({ retry: false });
          if (!this._isHostContextCurrent(host, projectId, switchToken)) return null;
          if (result?.ok === true) {
            const { source } = resolveStudioFailureContext(host);
            const isPausedBatch = source === 'batch' && isBatchPaused(host?.batchState?.());
            this.showStatusToast?.(
              isPausedBatch
                ? 'All workflow models look installed. Retry if you added the original model file, or cancel the batch and re-queue to apply loader edits.'
                : 'All workflow models look installed. You can retry the render.',
            );
          }
          return result;
        } catch (error) {
          if (!this._isHostContextCurrent(host, projectId, switchToken)) return null;
          this._showRecoveryError('Could not check models', error);
          return null;
        }
      },
    );
  }

  _editFailedClip() {
    const { boxId } = resolveStudioFailureContext(this.host);
    const box = boxId ?? this.host?.editor?.box?.()?.id ?? null;
    if (this.focusPage) this.backToViewer?.();
    const editor = this.host?.editor;
    if (box && Array.isArray(editor?.state?.boxes)) {
      const idx = editor.state.boxes.findIndex((item) => item?.id === box);
      if (idx >= 0 && editor.selected !== idx) editor.select?.(idx);
    }
    this.inspect({ kind: 'clip', box, reveal: true });
  }

  _syncActivityVisibility() {
    if (!this.activity) return;
    const hasLiveJob = !(this.stopButton?.hidden ?? true)
      || !(this.pauseButton?.hidden ?? true)
      || !(this.resumeButton?.hidden ?? true)
      || !(this.skipStepButton?.hidden ?? true)
      || !(this.cancelBatchButton?.hidden ?? true)
      || !(this.activityStopBtn?.hidden ?? true)
      || !(this.stillBatchRetryBtn?.hidden ?? true)
      || !(this.stillBatchSkipBtn?.hidden ?? true)
      || !(this.stillBatchCancelBtn?.hidden ?? true);
    if (this.activityDismissBtn) {
      this.activityDismissBtn.hidden = hasLiveJob
        || !this._activityOverride?.text
        || typeof this._activityOverride?.onStop === 'function';
    }
    const empty = !this.progressEl?.textContent
      && (this.connectionPill?.hidden ?? true)
      && (this.progressBar?.hidden ?? true)
      && !this.writerMessage?.textContent
      && !hasLiveJob
      && (this.livePipButton?.hidden ?? true)
      && (this.retryBatchButton?.hidden ?? true)
      && (this.continueBatchButton?.hidden ?? true)
      && (this.dismissBatchButton?.hidden ?? true)
      && (this.retryClipButton?.hidden ?? true)
      && (this.editFailedClipButton?.hidden ?? true)
      && (this.checkFailedModelsButton?.hidden ?? true)
      && (this.jumpFailedNodeButton?.hidden ?? true)
      && (this.copyFailureButton?.hidden ?? true)
      && (this.failureDiagnosticsButton?.hidden ?? true)
      && (this.dismissClipButton?.hidden ?? true)
      && (this.activityActionBtn?.hidden ?? true)
      && (this.deliveryQueuePill?.hidden ?? true)
      && !this.writerCancel?.textContent;
    this.activity.classList.toggle('h3cx-empty', empty);
  }

  _getDeliveryQueueController() {
    if (!this._deliveryQueueController) {
      this._deliveryQueueController = createDeliveryQueueController(this);
    }
    return this._deliveryQueueController;
  }

  _syncDeliveryQueueUi(state = null) {
    const queueState = state || this._deliveryQueueController?.getState?.() || null;
    const jobs = Array.isArray(queueState?.jobs) ? queueState.jobs : [];
    const runningJobs = jobs.filter((j) => j?.state === 'running');
    const queuedJobs = jobs.filter((j) => j?.state === 'queued');
    const succeededJobs = jobs.filter((j) => j?.state === 'succeeded');
    const failedJobs = jobs.filter((j) => j?.state === 'failed');
    const runningCount = runningJobs.length || (queueState?.running ? 1 : 0);
    const queuedCount = queuedJobs.length;
    const succeededCount = succeededJobs.length;
    const failedCount = failedJobs.length;
    const hasActive = Boolean(queueState?.running) || runningCount > 0 || queuedCount > 0;
    const hasTerminalAlert = !hasActive && (succeededCount > 0 || failedCount > 0);
    const hasPollWarning = Boolean(queueState?.pollError) && hasActive;

    if (this.deliveryQueuePill) {
      const showPill = Boolean(hasActive || (hasTerminalAlert && !queueState?.dismissed));
      this.deliveryQueuePill.hidden = !showPill;
      if (showPill) {
        this.deliveryQueuePill.classList?.toggle?.('is-running', hasActive && !hasPollWarning);
        this.deliveryQueuePill.classList?.toggle?.('is-warning', hasPollWarning);
        this.deliveryQueuePill.classList?.toggle?.('is-error', !hasActive && failedCount > 0);
        this.deliveryQueuePill.classList?.toggle?.('is-ready', !hasActive && failedCount === 0 && succeededCount > 0);

        const parts = [];
        if (runningCount > 0) parts.push(`${runningCount} running`);
        if (queuedCount > 0) parts.push(`${queuedCount} queued`);
        if (succeededCount > 0) parts.push(`${succeededCount} ready`);
        if (failedCount > 0) parts.push(`${failedCount} failed`);
        setText(this.deliveryQueuePillSummary, `Render Queue: ${parts.join(' · ') || 'Active'}`);

        if (this.deliveryQueuePillProgress) {
          this.deliveryQueuePillProgress.hidden = runningCount === 0;
        }

        if (this.deliveryQueuePillDetail) {
          let detailText = '';
          if (hasPollWarning) {
            detailText = 'Sync retrying…';
          } else if (runningJobs[0]) {
            const spec = runningJobs[0].delivery_spec || {};
            const label = spec.video_codec || spec.profile || 'Delivery video';
            const range = (spec.in_frame != null && spec.out_frame != null)
              ? `Range f${spec.in_frame}–f${spec.out_frame}`
              : 'Full timeline';
            detailText = `Encoding ${label} (${range})`;
          } else if (!hasActive && failedCount > 0 && failedJobs[0]?.error) {
            detailText = formatUserError(failedJobs[0].error, 'Delivery encode failed.');
          }
          setText(this.deliveryQueuePillDetail, detailText);
          this.deliveryQueuePillDetail.hidden = !detailText;
        }

        if (this.deliveryQueuePillDownload) {
          const downloadableJobs = succeededJobs.filter((j) => j?.output?.file);
          let downloadable = downloadableJobs[0] ?? null;
          if (downloadableJobs.length > 1) {
            let bestTs = Number(downloadable?.finished || downloadable?.updated || downloadable?.created || 0);
            for (let i = 1; i < downloadableJobs.length; i += 1) {
              const candidate = downloadableJobs[i];
              const ts = Number(candidate?.finished || candidate?.updated || candidate?.created || 0);
              if (ts > bestTs) {
                bestTs = ts;
                downloadable = candidate;
              }
            }
          }
          const fileObj = downloadable?.output?.file ?? null;
          const href = fileObj && typeof this.host?.viewUrl === 'function' ? this.host.viewUrl(fileObj) : '';
          if (href) {
            const filename = fileObj.filename || 'delivery_output';
            this.deliveryQueuePillDownload.href = href;
            this.deliveryQueuePillDownload.download = filename;
            this.deliveryQueuePillDownload.title = `Download ${filename}`;
            this.deliveryQueuePillDownload.setAttribute?.('aria-label', `Download ${filename}`);
            setText(
              this.deliveryQueuePillDownload,
              succeededCount > 1 ? `Download latest (${succeededCount} ready)` : 'Download finished (1)',
            );
            this.deliveryQueuePillDownload.hidden = false;
          } else {
            this.deliveryQueuePillDownload.removeAttribute?.('href');
            this.deliveryQueuePillDownload.removeAttribute?.('download');
            this.deliveryQueuePillDownload.removeAttribute?.('title');
            this.deliveryQueuePillDownload.removeAttribute?.('aria-label');
            this.deliveryQueuePillDownload.hidden = true;
          }
        }

        if (this.deliveryQueuePillDismissBtn) {
          this.deliveryQueuePillDismissBtn.hidden = hasActive;
        }
      }
    }

    if (this.exportMenuButton && !this.exportMenuButton.hidden) {
      const editor = this.host?.editor;
      const exportState = editor?.status?.video_export ?? null;
      const masterBusy = Boolean(exportState?.building);
      const contBusy = Boolean(this.host?.continuousExportState?.()?.active || this._continuousExportChecking);
      const deliveryBuilding = Boolean(editor?.status?.delivery_video?.building);
      const otherBusy = masterBusy || contBusy || deliveryBuilding;
      const anyBusy = otherBusy || Boolean(queueState?.running);
      this.exportMenuButton.setAttribute?.('aria-busy', String(anyBusy));
      this.exportMenuButton.classList?.toggle?.('is-busy', anyBusy);
      if (otherBusy) {
        setText(this.exportMenuButton, 'Exporting… ▾');
      } else if (queueState?.running) {
        setText(this.exportMenuButton, `Export · ${Math.max(1, runningCount)} running ▾`);
      } else {
        setText(this.exportMenuButton, 'Export ▾');
      }
    }

    this._syncActivityVisibility?.();
  }

  _clearProgressTick() {
    if (this._progressTickTimer != null) {
      clearInterval(this._progressTickTimer);
      this._progressTickTimer = null;
    }
  }

  _syncProgressTick(active) {
    if (!active || !this.progressBar || this.root?.hidden) {
      this._clearProgressTick();
      return;
    }
    if (this._progressTickTimer != null) return;
    const timer = setInterval(() => {
      if (this.root?.hidden || !this.host) {
        this._clearProgressTick();
        return;
      }
      this.refreshProgress();
    }, 1000);
    if (typeof timer?.unref === 'function') timer.unref();
    this._progressTickTimer = timer;
  }

  syncSaveStatus(status) {
    const host = this.host;
    if (this.autosaveInput && host && typeof host.isAutosaveEnabled === 'function') {
      this.autosaveInput.checked = Boolean(host.isAutosaveEnabled());
    }
    if (status && this.projectActionNote && /Conflict|error|failed/i.test(status)) {
      setText(this.projectActionNote, formatUserError(status, status));
    }
  }

  refreshProjectTrigger() {
    const host = this.host;
    if (!host || !this.nameEl) return;
    const attached = Boolean(host.project || host.editor?.host?.projectAttached === true);
    const titleText = typeof host.title === 'function' ? host.title() : String(host.title ?? '');
    setText(this.nameLabel ?? this.nameEl, titleText);
    this.nameEl.disabled = attached;
    this.nameEl.classList.toggle('h3cx-name-plain', attached);
    if (this.nameChevron) this.nameChevron.hidden = attached;
    if (attached) {
      this.nameEl.removeAttribute('aria-haspopup');
      this.nameEl.removeAttribute('aria-expanded');
      this.nameEl.title = host.sequenceName?.() ?? '';
    } else {
      this.nameEl.setAttribute('aria-haspopup', 'dialog');
      this.nameEl.setAttribute('aria-expanded', String(Boolean(this.libraryManager?.isOpen)));
      this.nameEl.title = 'Open project library (Ctrl/Cmd+K)';
    }
  }

  openLibrary() {
    if (!this.host || this.host.project || this.host.editor?.host?.projectAttached === true) return;
    if (this.libraryManager?.isOpen) {
      this.libraryManager.close();
      this.refreshProjectTrigger();
      return;
    }
    if (!this.libraryManager) {
      this.libraryManager = new LibraryManager({
        mount: this.root,
        onOpenChange: () => this.refreshProjectTrigger(),
        request: (path, body) => this.host?.libraryRequest?.(path, body),
        currentId: () => {
          const host = this.host;
          if (!host) return null;
          const pid = typeof host.projectId === 'function' ? host.projectId() : host.projectId;
          return pid || host.projectStore?.projectId || host.existingProjectId?.() || null;
        },
        currentFolder: () => {
          const host = this.host;
          if (!host) return '';
          return String(host._pendingFolder || host._currentFolder || host.projectStore?.lastLoaded?.folder || '').trim();
        },
        canOpen: () => true,
        supportsDeleteMediaOption: () => true,
        importCastAsset: async (asset) => {
          const castPage = this.host?.editor?.cast ?? this.editor?.cast ?? null;
          if (!castPage || typeof castPage.importSelectedAssets !== 'function') {
            throw new Error('Open a project timeline to import Cast assets.');
          }
          const ok = await castPage.importSelectedAssets([asset.id]);
          if (!ok) throw new Error(castPage.note || 'Could not import Cast asset.');
        },
        openProject: async (proj) => {
          await this.host?.switchProject?.(proj.id);
          if (this.host && typeof proj?.folder === 'string' && proj.folder.trim()) {
            this.host._currentFolder = proj.folder.trim();
          }
        },
        createProject: async (opts) => {
          await this.openNewProject(opts);
          this.libraryManager?.close();
          if (this.newProjectDialog?.open) {
            this.newProjectDialog.querySelector?.('input')?.focus?.();
          }
        },
        onCurrentRemoved: async (ids, action) => { await this.host?.handleCurrentProjectRemoved?.(ids, action); },
        busyReason: (action = 'delete') => this.host?.newProjectBusy?.(action) ?? null,
        exportArchive: async (proj, opts = {}) => {
          const host = this.host;
          if (!host?.projectStore) throw new Error('Project store unavailable.');
          if (proj?.id && proj.id === host.projectStore.projectId) {
            await host.saved?.flush?.();
          }
          const {url, filename} = await host.projectStore.exportArchive(proj.id, opts);
          const link = Object.assign(document.createElement('a'), {href: url, download: filename, rel: 'noopener'});
          document.body.append(link); link.click(); link.remove();
          return {filename};
        },
        clientId: () => this.host?.projectStore?.clientId ?? null,
        onCurrentRenamed: async (title, updatedProject) => {
          const host = this.host;
          if (!host || host.removed || host.project) return;
          const store = host.projectStore;
          const cleanTitle = String(updatedProject?.display_title || updatedProject?.title || title || '').trim();
          if (cleanTitle) {
            try {
              host.editor?.flushTyping?.();
              const raw = host.widget?.value ?? host.editor?.host?.read?.() ?? '{}';
              const doc = parseJSON(raw || '{}');
              if (doc && typeof doc === 'object' && !Array.isArray(doc)) {
                doc.story = {...(doc.story && typeof doc.story === 'object' ? doc.story : {}), title: cleanTitle};
                if (typeof host.writeTimeline === 'function') {
                  host.writeTimeline(stringifyJSON(doc), false, true);
                } else if (host.widget) {
                  host.widget.value = stringifyJSON(doc);
                }
                host.editor?.load?.();
                host.node?.setDirtyCanvas?.(true, true);
              }
            } catch {
              // ignore unparseable timeline JSON
            }
          }
          if (store) {
            let nextRev = typeof updatedProject?.revision === 'number' ? updatedProject.revision : null;
            let nextDiskSig = typeof updatedProject?.disk_sig === 'string' && updatedProject.disk_sig ? updatedProject.disk_sig : null;
            if ((nextRev == null || !nextDiskSig) && store.projectId && typeof store.pollMeta === 'function') {
              try {
                const meta = await store.pollMeta(store.projectId);
                if (typeof meta?.revision === 'number') nextRev = meta.revision;
                if (typeof meta?.disk_sig === 'string' && meta.disk_sig) nextDiskSig = meta.disk_sig;
              } catch {
                // fall back to local revision increment below
              }
            }
            if (nextRev == null && typeof store.revision === 'number') {
              nextRev = store.revision + 1;
            }
            if (nextRev != null) {
              store.revision = nextRev;
              if (host.node) {
                host.node.properties ??= {};
                host.node.properties.h3c_project_revision = nextRev;
              }
            }
            if (nextDiskSig) store.diskSig = nextDiskSig;
            if (store.lastLoaded && typeof store.lastLoaded === 'object') {
              const nextTimeline = store.lastLoaded.timeline && typeof store.lastLoaded.timeline === 'object'
                ? {
                    ...store.lastLoaded.timeline,
                    story: {
                      ...(store.lastLoaded.timeline.story && typeof store.lastLoaded.timeline.story === 'object'
                        ? store.lastLoaded.timeline.story : {}),
                      ...(cleanTitle ? {title: cleanTitle} : {}),
                    },
                  }
                : store.lastLoaded.timeline;
              store.lastLoaded = {
                ...store.lastLoaded,
                ...(cleanTitle ? {title: cleanTitle} : {}),
                ...(nextRev != null ? {revision: nextRev} : {}),
                ...(nextDiskSig ? {disk_sig: nextDiskSig} : {}),
                timeline: nextTimeline,
              };
            }
          }
          this.refreshProjectTrigger();
          this.refresh?.();
        },
        onMutated: () => {
          this.refreshProjectTrigger();
          this.refresh?.();
        },
      });
    }
    return this.libraryManager.open();
  }

  _teardownExportUi() {
    this.closeExportMenu?.();
    this.closeExportDialog?.({restoreFocus: false, resyncToast: false});
    this.closeExportConfirmDialog?.(false);
    this._deliveryQueueController?.reset?.();
    if (this.deliveryQueuePill) this.deliveryQueuePill.hidden = true;
    if (this.deliveryQueuePillDownload) {
      this.deliveryQueuePillDownload.removeAttribute?.('href');
      this.deliveryQueuePillDownload.removeAttribute?.('download');
      this.deliveryQueuePillDownload.removeAttribute?.('title');
      this.deliveryQueuePillDownload.removeAttribute?.('aria-label');
      this.deliveryQueuePillDownload.hidden = true;
    }
    this._continuousExportNotice = null;
    this._continuousExportChecking = false;
    this._dismissedExportError = '';
    this._lastExportError = '';
    this._deliveryWasBuilding = false;
    this._deliveryBuildBaseFileSig = '';
    this._lastDeliveryFileSig = '';
    this._lastDeliverySig = '';
    this._deliveryCompletedSig = '';
    this._dismissedDeliverySig = '';
    this._activeDeliveryToastSig = '';
    this._lastPrimaryExportToast = null;
    this._lastExportAnnouncement = '';
    if (this.exportMessage) setText(this.exportMessage, '');
    if (this.exportProgress) this.exportProgress.hidden = true;
    if (this.exportDownloadLink) {
      this.exportDownloadLink.removeAttribute('href');
      this.exportDownloadLink.removeAttribute('download');
      this.exportDownloadLink.hidden = true;
    }
    if (this.exportReopenBtn) this.exportReopenBtn.hidden = true;
    if (this.exportDismissBtn) this.exportDismissBtn.hidden = true;
    if (this.exportStatus) {
      this.exportStatus.classList?.remove?.('is-error');
      this.exportStatus.hidden = true;
    }
  }

  _teardownTransientUi({discardMaskDirty = false} = {}) {
    this.closeStageOverlays?.({restoreFocus: false, discardMaskDirty});
    this.transport?.frameCapture?.close?.({restoreFocus: false});
    this.closeToolsMenu?.();
    this.closeAssistantsMenu?.();
    this._stopReverseShuttle?.();
    this._clearRegionPlayback?.();
    this.datasetExportDialog?.close?.();
    this._savePromptDialog?.close?.(null);
    this._savePromptDialog = null;
    this.host?.editor?.closeMarkerPopover?.({restoreFocus: false});
    this.host?.editor?.closeExtendDialog?.({restoreFocus: false});
    this.closeHistory?.({restoreFocus: false});
    this.hideConflictBanner?.();
    this.hidePersistenceErrorBanner?.();
    this.hideModelPreflightBanner?.();
    this.hideSyncNotice?.();
    this.hideUndoToast?.();
    this.hideStatusToast?.();
    this.hideErrorNotice?.();
    this.hideActivity?.();
    this._cancelComparePromotion?.();
    this._resetLivePip?.();
    this._clearStageMaskImageCache?.();
    this.invalidateSequencePlaylist?.();
    this.storyboardView?.stopInlineVideo?.();
  }

  onProjectSwitched() {
    const host = this.host;
    if (!host) return;
    this._projectSwitchToken = (this._projectSwitchToken ?? 0) + 1;
    this.patchInspector?.show?.(null, null, {force: true});
    this._teardownTransientUi({discardMaskDirty: true});
    this._teardownExportUi();
    host.editor?.clearReviseBoxes?.();
    this._hideStageMaskPreview?.();
    this.setScreen();
    this.storyboardView?.resetForProject?.();
    this.sequencePlayer?.clearGradeOverrides?.();
    const nextProjectId = this._currentProjectId?.(host) || null;
    this.mediaPoolDrawer?.resetForProject?.(nextProjectId);
    if (this.mediaPoolVisible && this.mediaPoolDrawer && !this.mediaPoolDrawer.root?.hidden) {
      void this.mediaPoolDrawer.load({ projectId: nextProjectId, sync: true });
    }
    this.view = this.chosen = this.candidate = this.bridgeBox = this.resumeAt = this.remembered = this.inUseSeen = null;
    this.historySignature = null;
    this.pinNote.textContent = '';
    this.pinNoteBox = null;
    setText(this.projectActionNote, '');
    this.moving = false;
    this.pinMenu.hidden = true;
    this.pinButton?.setAttribute?.('aria-expanded', 'false');
    this.closeGrabFrameMenu?.({ restoreFocus: false });
    this._lastCheckpoints = [];
    this._grabFrameToken = (this._grabFrameToken ?? 0) + 1;
    this._resetChecklistProjectContext?.(host);
    this._grabFrameBusy = false;
    this._userToggledBackend = null;
    this.inspectorTarget = {kind: 'clip', box: host.editor?.box?.()?.id ?? null};
    this._storyAiControls?.reload?.({force: true});
    this.refreshProjectTrigger();
    this.refreshNativeStory({checkpoints: false});
    this.refreshCheckpoints();
    this.refresh();
  }

  onExternalProjectSynced(note = 'Synced external update', checkpoints = null) {
    const host = this.host;
    if (!host || this.root.hidden) return;
    this.hideConflictBanner();
    this.hidePersistenceErrorBanner();
    const activeBoxId = host.editor?.box?.()?.id ?? null;
    if (this.inspectorTarget?.kind === 'clip') {
      this.inspectorTarget = {kind: 'clip', box: activeBoxId};
    }
    if (note) setText(this.projectActionNote, note);
    this.syncSaveStatus(note || undefined);
    this.refreshProjectTrigger();
    this.refreshNativeStory({checkpoints: false});
    this.refreshCheckpoints(checkpoints);
    this.refresh();
  }

  async _handleClipStoryAction(detail) {
    const host = this.host;
    if (!host || !detail) return;
    const {action, boxId, index} = detail;
    const num = (index ?? 0) + 1;
    const onStop = () => host.cancelStoryJob?.();
    try {
      if (action === 'expand' || action === 'rewrite') {
        const updateCast = detail.updateCast !== false;
        const advanced = Boolean(detail.advanced);
        this.showActivity({text: `${action === 'rewrite' ? 'Rewriting' : 'Expanding'} clip ${num}…`, onStop});
        const res = await host.runStoryExpand?.(boxId, {
          force: action === 'rewrite',
          updateCast,
          advanced,
          onProgress: (v) => this.showActivity({text: v?.progress || v?.message || `Working on clip ${num}…`, onStop}),
        });
        const castNote = formatCastChanges(res?.cast_changes);
        this.showActivity({text: castNote ? `Clip ${num} updated. ${castNote}.` : `Clip ${num} updated.`});
        this._applyStoryResultSummary?.(res);
      } else if (action === 'revise') {
        const instruction = String(detail.instruction ?? '').trim();
        const visualBoxes = Array.isArray(detail.visualBoxes) && detail.visualBoxes.length ? detail.visualBoxes : null;
        const chunkMediaMode = detail.chunkMediaMode || null;
        const hasBoxNote = Boolean(visualBoxes?.some((b) => String(b?.note ?? '').trim()));
        const updatePremise = Boolean(detail.updatePremise);
        const updateCast = detail.updateCast !== false;
        const advanced = Boolean(detail.advanced);
        if (!instruction && !hasBoxNote) return;
        this.showActivity({text: `Revising clip ${num} with AI…`, onStop});
        const res = await host.runStoryExpand?.(boxId, {
          force: true,
          instruction,
          updatePremise,
          updateCast,
          advanced,
          ...(visualBoxes ? {visualBoxes} : {}),
          ...(chunkMediaMode ? {chunkMediaMode} : {}),
          onProgress: (v) => this.showActivity({text: v?.progress || v?.message || `Revising clip ${num}…`, onStop}),
        });
        detail.onDone?.(res);
        const castNote = formatCastChanges(res?.cast_changes);
        const baseMsg = updatePremise ? `Clip ${num} and story premise updated.` : `Clip ${num} revised.`;
        this.showActivity({text: castNote ? `${baseMsg} ${castNote}.` : baseMsg});
        this._applyStoryResultSummary?.(res);
      } else if (action === 'ripple') {
        const includeProtected = Boolean(detail.includeProtected);
        const updateCast = detail.updateCast !== false;
        const advanced = Boolean(detail.advanced);
        this.showActivity({
          text: includeProtected ? 'Updating downstream clips (including protected)…' : 'Updating downstream clips…',
          onStop,
        });
        const result = await host.runStoryRipple?.(boxId, {
          includeProtected,
          updateCast,
          advanced,
          onProgress: (v) => this.showActivity({text: v?.progress || v?.message || 'Updating downstream clips…', onStop}),
        });
        const skipped = Array.isArray(result?.skipped)
          ? result.skipped.length
          : Number(result?.skipped_protected ?? 0);
        const castNote = formatCastChanges(result?.cast_changes);
        const baseMsg = skipped > 0 && !includeProtected
          ? `Downstream updated (${skipped} protected clip${skipped === 1 ? '' : 's'} skipped).`
          : 'Downstream clips updated.';
        this.showActivity({
          text: castNote ? `${baseMsg} ${castNote}.` : baseMsg,
          ...(skipped > 0 && !includeProtected ? {
            actionLabel: 'Include protected',
            onAction: () => this._handleClipStoryAction({action: 'ripple', boxId, index, includeProtected: true, updateCast, advanced}),
          } : {}),
        });
        this._applyStoryResultSummary?.(result);
      } else if (action === 'cast') {
        const instruction = String(detail.instruction ?? '').trim();
        const mode = detail.mode || 'sync';
        const bindClips = detail.bindClips !== false;
        this.showActivity({text: 'Generating / updating Cast with AI…', onStop});
        const res = await host.runStoryCast?.({
          instruction,
          mode,
          bindClips,
          onProgress: (v) => this.showActivity({text: v?.progress || v?.message || 'Updating Cast…', onStop}),
        });
        const castNote = formatCastChanges(res?.cast_changes);
        this.showActivity({text: castNote ? `Cast updated: ${castNote}.` : 'Cast synchronized.'});
        this._applyStoryResultSummary?.(res);
        detail.onDone?.(res);
      }
      this.refreshNativeStory({checkpoints: false});
      this.refresh();
    } catch (err) {
      this.showActivity({text: formatUserError(err), error: true});
    }
  }

  _projectBusyLock() {
    if (!this._projectLock) {
      this._projectLock = createAsyncLock();
      this._projectLock.subscribe(() => this._syncProjectMutationButtons());
    }
    return this._projectLock;
  }

  _syncProjectMutationButtons() {
    const busy = Boolean(this._projectLock?.busy);
    for (const btn of this._projectMutationButtons ?? []) {
      if (btn) btn.disabled = busy;
    }
    for (const btn of this._checkpointMutationButtons ?? []) {
      if (btn) btn.disabled = busy;
    }
  }

  syncBackupSettingsUI(settings) {
    if (!settings || typeof settings !== 'object') return;
    if (this.backupEnabledInput && typeof settings.enabled === 'boolean') {
      this.backupEnabledInput.checked = settings.enabled;
    }
    if (this.backupIntervalInput && Number.isFinite(Number(settings.interval_minutes))) {
      this.backupIntervalInput.value = String(Math.max(1, Math.min(120, Math.round(Number(settings.interval_minutes)))));
    }
    if (this.backupMaxInput && Number.isFinite(Number(settings.max_auto_backups))) {
      this.backupMaxInput.value = String(Math.max(1, Math.min(100, Math.round(Number(settings.max_auto_backups)))));
    }
    if (this.backupPreDestructiveInput && typeof settings.pre_destructive_enabled === 'boolean') {
      this.backupPreDestructiveInput.checked = settings.pre_destructive_enabled;
    }
    const enabled = this.backupEnabledInput ? Boolean(this.backupEnabledInput.checked) : true;
    if (this.backupIntervalInput) this.backupIntervalInput.disabled = !enabled;
    if (this.backupMaxInput) this.backupMaxInput.disabled = !enabled;
  }

  async refreshBackupSettings() {
    const store = this.host?.projectStore;
    if (!store) return null;
    if (typeof store.getCachedBackupSettings === 'function') {
      this.syncBackupSettingsUI(store.getCachedBackupSettings());
    }
    if (typeof store.getBackupSettings !== 'function') return null;
    try {
      const settings = await store.getBackupSettings();
      this.syncBackupSettingsUI(settings);
      return settings;
    } catch {
      return null;
    }
  }

  async refreshProjectActions() {
    this._savePromptDialog?.close?.(null);
    this._savePromptDialog = null;
    const host = this.host;
    if (!host?.projectStore) return;
    this.refreshBackupSettings().catch(() => {});
    const projectLock = this._projectBusyLock();
    this.projectFiles.replaceChildren();
    const attached = Boolean(host.project || host.editor?.host?.projectAttached === true);
    const libraryBtn = button('Manage library…', 'Browse, search, organize, and switch saved projects (Ctrl/Cmd+K)', () => {
      this.openLibrary();
    }, 'h3ct-primary');
    libraryBtn.hidden = attached;
    const saveCp = button('Save checkpoint…', 'Save a lightweight JSON checkpoint of this timeline and its active takes', async () => {
      if (projectLock.busy || this._savePromptDialog) return;
      const expectedPid = host.projectStore?.projectId;
      const dialogHandle = createPromptDialog({
        title: 'Save checkpoint',
        label: 'Checkpoint name',
        defaultValue: host.title?.() || 'Checkpoint',
        placeholder: 'Enter checkpoint name',
        confirmLabel: 'Save checkpoint',
        cancelLabel: 'Cancel',
        emptyError: 'Enter a checkpoint name.',
        container: this.root,
        fallbackFocus: () => saveCp,
      });
      this._savePromptDialog = dialogHandle;
      let name = null;
      try {
        name = await dialogHandle.promise;
      } finally {
        if (this._savePromptDialog === dialogHandle) this._savePromptDialog = null;
      }
      if (!name || !name.trim() || projectLock.busy) return;
      if (host !== this.host || host.projectStore?.projectId !== expectedPid) return;
      const trimmed = name.trim();
      return runAsyncAction({button: saveCp, busyLabel: 'Saving…', lock: projectLock}, async () => {
        try {
          await host.saved.flush();
          await host.projectStore.saveCheckpoint(trimmed, host.projectPayload());
          this.projectActionNote.textContent = `Checkpoint “${trimmed}” saved.`;
          await this.refreshCheckpoints();
        } catch (err) { this.projectActionNote.textContent = formatUserError(err, 'Could not save checkpoint. Try again.'); }
      });
    });
    const dupBtn = button('Duplicate project', 'Create an independent copy with its own sequence folder', () => {
      return runAsyncAction({button: dupBtn, busyLabel: 'Duplicating…', lock: projectLock}, async () => {
        try {
          const busy = host.newProjectBusy?.('switch');
          if (busy) { this.projectActionNote.textContent = busy; return; }
          await host.saved.flush();
          const busyAfterFlush = host.newProjectBusy?.('switch');
          if (busyAfterFlush) { this.projectActionNote.textContent = busyAfterFlush; return; }
          const res = await host.projectStore.duplicate();
          if (res?.project) {
            host.applyLoadedProject(res.project);
            this.projectActionNote.textContent = `Duplicated into “${res.project.title}” (${res.project.sequence}).`;
            this.refreshProjectTrigger();
            await this.refreshCheckpoints();
          }
        } catch (err) { this.projectActionNote.textContent = formatUserError(err, 'Could not duplicate project. Try again.'); }
      });
    });
    const exportArchiveBtn = button('Export archive', 'Download a self-contained .h3c-archive.zip backup with rendered takes, audio, stills, and scene maps', () => {
      return runAsyncAction({button: exportArchiveBtn, busyLabel: 'Exporting…', lock: projectLock}, async () => {
        try {
          await host.saved.flush();
          const includeArchivedTakes = Boolean(this.archiveIncludeTakesInput?.checked);
          const {url, filename} = await host.projectStore.exportArchive(undefined, {includeArchivedTakes});
          const link = Object.assign(document.createElement('a'), {href: url, download: filename, rel: 'noopener'});
          document.body.append(link); link.click(); link.remove();
          this.projectActionNote.textContent = includeArchivedTakes
            ? `Exported project archive (${filename}) with archived takes.`
            : `Exported project archive (${filename}).`;
        } catch (err) { this.projectActionNote.textContent = formatUserError(err, 'Could not export project archive. Try again.'); }
      });
    }, 'h3ct-primary');
    const importArchiveBtn = button('Import archive', 'Restore a self-contained .h3c-archive.zip backup as a new project', () => {
      if (projectLock.busy) return;
      const busy = host.newProjectBusy?.('switch');
      if (busy) { this.projectActionNote.textContent = busy; return; }
      const picker = Object.assign(document.createElement('input'), {type: 'file', accept: '.zip,.h3c-archive.zip,application/zip'});
      picker.onchange = () => {
        const file = picker.files?.[0];
        if (!file) return;
        return runAsyncAction({button: importArchiveBtn, busyLabel: 'Importing…', lock: projectLock}, async () => {
          try {
            const busyAfterPick = host.newProjectBusy?.('switch');
            if (busyAfterPick) { this.projectActionNote.textContent = busyAfterPick; return; }
            const res = await host.projectStore.importArchive(file);
            if (res?.project) {
              host.applyLoadedProject(res.project);
              const seqCount = res?.summary?.sequence_files ?? 0;
              const assetCount = res?.summary?.assets ?? 0;
              this.projectActionNote.textContent = `Restored “${res.project.title}” (${res.project.sequence}; ${seqCount} sequence file(s), ${assetCount} asset(s)).`;
              this.refreshProjectTrigger();
              await this.refreshCheckpoints();
            } else {
              this.projectActionNote.textContent = formatUserError(
                res?.error || null,
                'Could not import project archive. The server returned an incomplete response.',
              );
            }
          } catch (err) { this.projectActionNote.textContent = formatUserError(err, 'Could not import project archive. Try again.'); }
        });
      };
      picker.click();
    });
    const exportBtn = button('Export JSON', 'Download a lightweight JSON archive (metadata, story settings, timeline, Cast)', () => {
      return runAsyncAction({button: exportBtn, busyLabel: 'Exporting…'}, async () => {
        try {
          await host.saved.flush();
          const archive = await host.projectStore.exportJson();
          const blob = new Blob([stringifyJSON(archive)], {type: 'application/json'});
          const url = URL.createObjectURL(blob);
          const link = Object.assign(document.createElement('a'), {href: url, download: `${host.sequenceName?.() || 'project'}.h3c-project.json`});
          document.body.append(link); link.click(); link.remove();
          setTimeout(() => URL.revokeObjectURL(url), 1000);
          this.projectActionNote.textContent = 'Exported lightweight project JSON.';
        } catch (err) { this.projectActionNote.textContent = formatUserError(err, 'Could not export project JSON. Try again.'); }
      });
    });
    const exportDatasetBtn = button('Export dataset', DATASET_EXPORT_COPY.buttonTooltip, () => {
      this.openDatasetExportDialog();
    });
    const importBtn = button('Import JSON', 'Import a project JSON archive as a new project', () => {
      if (projectLock.busy) return;
      const busy = host.newProjectBusy?.('switch');
      if (busy) { this.projectActionNote.textContent = busy; return; }
      const picker = Object.assign(document.createElement('input'), {type: 'file', accept: '.json,application/json'});
      picker.onchange = () => {
        const file = picker.files?.[0];
        if (!file) return;
        return runAsyncAction({button: importBtn, busyLabel: 'Importing…', lock: projectLock}, async () => {
          try {
            const busyAfterPick = host.newProjectBusy?.('switch');
            if (busyAfterPick) { this.projectActionNote.textContent = busyAfterPick; return; }
            const parsed = parseJSON(await file.text());
            const res = await host.projectStore.importJson(parsed);
            if (res?.project) {
              host.applyLoadedProject(res.project);
              this.projectActionNote.textContent = `Imported “${res.project.title}”.`;
              this.refreshProjectTrigger();
              await this.refreshCheckpoints();
            }
          } catch (err) { this.projectActionNote.textContent = formatUserError(err, 'Could not import project JSON. Try again.'); }
        });
      };
      picker.click();
    });
    const migrateBtn = button('Import legacy stories', 'Read-only import of legacy h3c_state entries', () => {
      return runAsyncAction({button: migrateBtn, busyLabel: 'Importing…'}, async () => {
        try {
          const res = await host.projectStore.migrateLegacy();
          const count = res?.imported?.length ?? 0;
          this.projectActionNote.textContent = count ? `Imported ${count} legacy project(s).` : 'No new legacy projects found.';
          this.refreshProjectTrigger();
        } catch (err) { this.projectActionNote.textContent = formatUserError(err, 'Could not import legacy stories. Try again.'); }
      });
    });
    const diagnosticsBtn = this.projectDiagnosticsBtn = button('Download diagnostics', 'Download a redacted diagnostics bundle for troubleshooting', () => (
      this.downloadDiagnostics({ buttonEl: diagnosticsBtn, reportToProjectNote: true })
    ));
    const deleteStoryBtn = button('Delete story', 'Delete the current saved story from Studio (media renders are kept)', async () => {
      if (projectLock.busy) return;
      if (host.project) return;
      const busy = host.newProjectBusy?.('delete');
      if (busy) { this.projectActionNote.textContent = busy; return; }
      const currentId = host.projectStore.projectId;
      if (!currentId) return;
      const title = host.title?.() || currentId;
      const confirmed = await openConfirmDialog({
        title: 'Delete saved story?',
        message: `Delete saved story "${title}"? This removes the story from Studio. Rendered media files on disk are kept.`,
        confirmLabel: 'Delete story',
        cancelLabel: 'Cancel',
        danger: true,
        container: this.root,
        fallbackFocus: () => deleteStoryBtn,
      });
      if (!confirmed || projectLock.busy) return;
      const busyAfterConfirm = host.newProjectBusy?.('delete');
      if (busyAfterConfirm) { this.projectActionNote.textContent = busyAfterConfirm; return; }
      return runAsyncAction({button: deleteStoryBtn, busyLabel: 'Deleting…', lock: projectLock}, async () => {
        try {
          host.saved?.cancelPending?.();
          await host.projectStore.deleteProject(currentId);
          await host.handleCurrentProjectRemoved?.([currentId], 'delete');
          this.projectActionNote.textContent = `Deleted “${title}”.`;
          this.refreshProjectTrigger();
          await this.refreshCheckpoints();
        } catch (err) { this.projectActionNote.textContent = formatUserError(err, 'Could not delete story. Try again.'); }
      });
    }, 'h3c-btn-danger');
    this._projectMutationButtons = [saveCp, dupBtn, exportArchiveBtn, importArchiveBtn, importBtn, deleteStoryBtn];
    this._syncProjectMutationButtons();

    const routineGroup = el('div', 'h3cx-project-routine');
    routineGroup.dataset.projectZone = 'routine';
    routineGroup.append(libraryBtn, saveCp, dupBtn);

    const backupsGroup = el('section', 'h3cx-project-zone h3cx-project-backups');
    backupsGroup.dataset.projectZone = 'backups';
    const backupsHead = el('div', 'h3cx-project-zone-head');
    backupsHead.append(
      el('h4', 'h3cx-project-zone-title', 'Backups & transfers'),
      el('p', 'h3cx-project-zone-desc', 'Create portable .h3c-archive.zip backups with media, or export lightweight JSON project manifests.'),
    );
    const backupsActions = el('div', 'h3cx-project-zone-actions');
    const backupsPrimary = el('div', 'h3cx-project-backups-primary');
    backupsPrimary.append(exportArchiveBtn);
    if (this.archiveIncludeTakesRow) backupsPrimary.append(this.archiveIncludeTakesRow);
    const backupsSecondary = el('div', 'h3cx-project-backups-secondary');
    backupsSecondary.append(importArchiveBtn, exportBtn, importBtn);
    backupsActions.append(backupsPrimary, backupsSecondary);
    backupsGroup.append(backupsHead, backupsActions);

    const advancedDetails = el('details', 'h3cx-project-disclosure');
    advancedDetails.dataset.projectZone = 'advanced';
    advancedDetails.setAttribute('data-managed-disclosure', '');
    const advancedSummary = el('summary', 'h3cx-project-disclosure-summary', 'Advanced & maintenance');
    const advancedBody = el('div', 'h3cx-project-disclosure-body');
    const advancedActions = el('div', 'h3cx-project-zone-actions');
    advancedActions.append(exportDatasetBtn, migrateBtn, diagnosticsBtn);
    const advancedDesc = el('p', 'h3cx-project-zone-desc', 'Diagnostics bundles are automatically redacted to strip local file paths and sensitive environment tokens.');
    advancedBody.append(advancedActions, advancedDesc);
    advancedDetails.append(advancedSummary, advancedBody);

    const dangerZone = el('section', 'h3cx-project-danger-zone');
    dangerZone.dataset.projectZone = 'danger';
    const dangerHead = el('div', 'h3cx-project-zone-head');
    dangerHead.append(
      el('h4', 'h3cx-project-zone-title', 'Danger zone'),
      el('p', 'h3cx-project-zone-desc', 'Removes the saved story from Studio. Rendered media files on disk are kept.'),
    );
    dangerZone.append(dangerHead, deleteStoryBtn);

    const children = [routineGroup];
    if (this.checkpointFilterBar) children.push(this.checkpointFilterBar);
    if (this.checkpointList) children.push(this.checkpointList);
    children.push(backupsGroup, advancedDetails, dangerZone);
    this.projectFiles.append(...children);
    await this.refreshCheckpoints();
  }

  openDatasetExportDialog() {
    const host = this.host;
    const projectId = host?.projectStore?.projectId;
    if (!projectId) {
      if (this.projectActionNote) this.projectActionNote.textContent = 'Save or open a project before exporting a dataset.';
      return null;
    }
    if (!this.datasetExportDialog) this.datasetExportDialog = new DatasetExportDialog();
    const label = host.title?.() || projectId;
    return this.datasetExportDialog.open({
      mode: 'project',
      label,
      onExport: async (payload) => {
        await host.saved?.flush?.();
        return host.projectStore.exportDataset({...payload, projectId});
      },
      onSuccess: (res) => {
        const count = res?.sample_count ?? 0;
        const dest = res?.output_dir ?? '';
        if (this.projectActionNote) {
          this.projectActionNote.textContent = dest
            ? `Exported ${count} ${count === 1 ? 'sample' : 'samples'} to ${dest}.`
            : `Exported ${count} ${count === 1 ? 'sample' : 'samples'}.`;
        }
      },
    });
  }

  _checkpointKindMeta(kind) {
    const normalized = typeof kind === 'string' ? kind.trim().toLowerCase() : 'manual';
    if (normalized === 'auto') {
      return {kind: 'auto', label: 'Auto', cls: 'h3cx-cp-badge--auto', title: 'Automatic timed backup'};
    }
    if (normalized === 'pre_destructive') {
      return {kind: 'pre_destructive', label: 'Safety', cls: 'h3cx-cp-badge--safety', title: 'Pre-destructive safety snapshot'};
    }
    return {kind: 'manual', label: 'Manual', cls: 'h3cx-cp-badge--manual', title: 'Manual checkpoint'};
  }

  _renderCheckpointsLists(list) {
    const host = this.host;
    if (!host) return;
    const expectedPid = host.projectStore?.projectId;
    const projectLock = this._projectBusyLock();
    const activeFilter = this._checkpointFilter || 'all';
    const counts = {all: list.length, manual: 0, auto: 0, pre_destructive: 0};
    for (const cp of list) {
      const meta = this._checkpointKindMeta(cp?.kind);
      counts[meta.kind] = (counts[meta.kind] || 0) + 1;
    }
    const filtered = activeFilter === 'all'
      ? list
      : list.filter((cp) => this._checkpointKindMeta(cp?.kind).kind === activeFilter);
    const cpButtons = [];
    const filterDefs = [
      ['all', `All (${counts.all})`],
      ['manual', `Manual (${counts.manual})`],
      ['auto', `Auto (${counts.auto})`],
      ['pre_destructive', `Safety (${counts.pre_destructive})`],
    ];
    if (this.checkpointFilterBar) {
      this.checkpointFilterBar.replaceChildren();
      this.checkpointFilterBar.hidden = list.length === 0;
      if (list.length > 0) {
        for (const [id, label] of filterDefs) {
          const pill = button(label, `Show ${label} checkpoints`, () => {
            this._checkpointFilter = id;
            this._renderCheckpointsLists(this._lastCheckpoints);
          }, 'h3cx-cp-filter');
          pill.dataset.checkpointFilter = id;
          pill.setAttribute('aria-pressed', activeFilter === id ? 'true' : 'false');
          this.checkpointFilterBar.append(pill);
        }
      }
    }
    const renderInto = (container) => {
      container.replaceChildren();
      if (!list.length) {
        container.append(el('p', 'h3cx-note', 'No checkpoints saved yet.'));
      } else if (!filtered.length) {
        container.append(el('p', 'h3cx-note', 'No checkpoints match the selected filter.'));
      }
      for (const cp of filtered) {
        const meta = this._checkpointKindMeta(cp?.kind);
        const row = el('div', 'h3ct-row h3cx-cp-row');
        row.dataset.checkpointKind = meta.kind;
        const badge = el('span', `h3cx-cp-badge ${meta.cls}`, meta.label);
        badge.dataset.checkpointKind = meta.kind;
        badge.title = meta.title;
        const metaWrap = el('span', 'h3cx-cp-meta');
        metaWrap.append(badge, el('span', null, `${cp.name} (${cp.boxes} clips)`));
        if (typeof cp.created === 'string' && cp.created) {
          const shortTs = cp.created.replace('T', ' ').slice(0, 16);
          const timeEl = el('span', 'h3cx-cp-time', shortTs);
          timeEl.title = cp.created;
          metaWrap.append(timeEl);
        }
        row.append(metaWrap);
        const compareBtn = button('Compare…', 'Inspect differences and cherry-pick clips, prompts, Cast, or Story from this checkpoint', async () => {
          const result = await runAsyncAction({button: compareBtn, busyLabel: 'Loading…', lock: projectLock}, async () => {
            try {
              const [loaded, {openCheckpointDiffModal}] = await Promise.all([
                host.projectStore.loadCheckpoint(cp.id),
                import('./h3c_checkpoint_diff.mjs?v=2a4085aa00ad'),
              ]);
              if (!loaded) throw new Error('Checkpoint not found.');
              return {loaded, openCheckpointDiffModal};
            } catch (err) {
              if (this.projectActionNote) {
                this.projectActionNote.textContent = formatUserError(err, 'Could not load checkpoint to compare. Try again.');
              }
              return null;
            }
          });
          if (!result) return;
          if (host !== this.host || host.projectStore?.projectId !== expectedPid) return;
          const {loaded, openCheckpointDiffModal} = result;
          openCheckpointDiffModal({
            studio: this,
            host,
            snapshotLabel: loaded.name || cp.name || 'Checkpoint',
            snapshotTimeline: loaded.timeline || {},
            snapshotActiveTakes: loaded.active_takes ?? cp.active_takes ?? null,
            snapshotKind: loaded.kind || cp.kind || 'manual',
            checkpointId: cp.id,
          });
        });
        const restoreBtn = button('Restore', 'Restore this checkpoint (auto-saves a safety checkpoint first)', async () => {
          if (projectLock.busy || this._restoreConfirmOpen) return;
          const hasUnsavedEdits = Boolean(
            host.saved?.isDirty
            || host.saved?.hasPending?.()
            || host.editor?.hasPendingTyping
            || host.editor?.typingTimer != null
            || host.projectStore?._pendingPayload
            || host.projectStore?._queuedPayload
            || host.projectStore?._inFlightSave
            || host.projectStore?._timer != null
          );
          const warnings = hasUnsavedEdits
            ? ['You have unsaved timeline edits or pending saves that will be replaced by this checkpoint.']
            : [];
          this._restoreConfirmOpen = true;
          let confirmed = false;
          try {
            confirmed = await openConfirmDialog({
              title: 'Restore checkpoint?',
              message: `Restore checkpoint "${cp.name}"? This replaces your current timeline with the saved checkpoint.`,
              warnings,
              hint: 'A safety checkpoint of the last saved project state is created automatically before restoring.',
              confirmLabel: 'Restore checkpoint',
              cancelLabel: 'Cancel',
              danger: true,
              container: this.root,
              fallbackFocus: () => restoreBtn,
            });
          } finally {
            this._restoreConfirmOpen = false;
          }
          if (!confirmed || projectLock.busy) return;
          if (host !== this.host || host.projectStore?.projectId !== expectedPid) return;
          return runAsyncAction({button: restoreBtn, busyLabel: 'Restoring…', lock: projectLock}, async () => {
            try {
              const res = await host.projectStore.restoreCheckpoint(cp.id);
              if (host !== this.host || host.projectStore?.projectId !== expectedPid) return;
              if (res?.project) {
                host.saved?.cancelPending?.();
                host.applyLoadedProject(res.project);
              }
              this.projectActionNote.textContent = `Restored “${cp.name}” (safety checkpoint saved).`;
              await this.refreshCheckpoints();
            } catch (err) {
              if (host !== this.host || host.projectStore?.projectId !== expectedPid) return;
              this.projectActionNote.textContent = formatUserError(err, 'Could not restore checkpoint. Try again.');
            }
          });
        });
        const deleteBtn = button('Delete', 'Delete this checkpoint', () => {
          return runAsyncAction({button: deleteBtn, busyLabel: 'Deleting…', lock: projectLock}, async () => {
            try {
              await host.projectStore.deleteCheckpoint(cp.id);
              await this.refreshCheckpoints();
            } catch (err) { this.projectActionNote.textContent = formatUserError(err, 'Could not delete checkpoint. Try again.'); }
          });
        });
        compareBtn.disabled = projectLock.busy;
        restoreBtn.disabled = projectLock.busy;
        deleteBtn.disabled = projectLock.busy;
        cpButtons.push(compareBtn, restoreBtn, deleteBtn);
        row.append(compareBtn, restoreBtn, deleteBtn);
        container.append(row);
      }
      const fileRow = el('div', 'h3ct-row');
      const compareFileBtn = button('Compare .h3c file…', 'Compare and cherry-pick from a local .h3c or .json snapshot export', () => {
        if (projectLock.busy) return;
        const picker = Object.assign(document.createElement('input'), {type: 'file', accept: '.h3c,.json,application/json'});
        picker.onchange = async () => {
          const file = picker.files?.[0];
          if (!file) return;
          const loaded = await runAsyncAction({button: compareFileBtn, busyLabel: 'Loading…', lock: projectLock}, async () => {
            try {
              const [{openCheckpointDiffModal, extractTimelinePayload}, rawText] = await Promise.all([
                import('./h3c_checkpoint_diff.mjs?v=2a4085aa00ad'),
                file.text(),
              ]);
              const extracted = extractTimelinePayload(rawText);
              const label = file.name ? `${extracted.label} (${file.name})` : extracted.label;
              return {
                openCheckpointDiffModal,
                label,
                timeline: extracted.timeline,
                activeTakes: extracted.active_takes,
              };
            } catch (err) {
              if (this.projectActionNote) {
                this.projectActionNote.textContent = formatUserError(err, 'Could not read snapshot file. Try again.');
              }
              return null;
            }
          });
          if (!loaded) return;
          if (host !== this.host || host.projectStore?.projectId !== expectedPid) return;
          loaded.openCheckpointDiffModal({
            studio: this,
            host,
            snapshotLabel: loaded.label,
            snapshotTimeline: loaded.timeline,
            snapshotActiveTakes: loaded.activeTakes,
            checkpointId: null,
          });
        };
        picker.click();
      });
      compareFileBtn.disabled = projectLock.busy;
      cpButtons.push(compareFileBtn);
      fileRow.append(compareFileBtn);
      container.append(fileRow);
    };
    renderInto(this.checkpointList);
    if (this.storySavedList) renderInto(this.storySavedList);
    this._checkpointMutationButtons = cpButtons;
  }

  async refreshCheckpoints(prefetched = null) {
    const host = this.host;
    if (!host) return;
    const expectedPid = host?.projectStore?.projectId;
    if (!expectedPid) {
      this._lastCheckpoints = [];
      if (this.checkpointFilterBar) {
        this.checkpointFilterBar.replaceChildren();
        this.checkpointFilterBar.hidden = true;
      }
      const attached = Boolean(host.project || host.editor?.host?.projectAttached === true);
      const projectLock = this._projectBusyLock();
      const cpButtons = [];
      const renderUnboundInto = (container) => {
        if (!container) return;
        container.replaceChildren();
        const box = el('div', 'h3cx-checkpoint-empty');
        if (attached) {
          const msg = el(
            'p',
            'h3cx-note',
            'Story Checkpoints apply to library-managed projects. This timeline is attached to an .h3c project file.',
          );
          box.append(msg);
          container.append(box);
          return;
        }
        const msg = el(
          'p',
          'h3cx-note',
          'Checkpoints require a saved project. Open the project library or save this story to create and restore checkpoints.',
        );
        const actions = el('div', 'h3ct-row');
        const openLibraryBtn = button(
          'Open library…',
          'Open the project library to bind or create a saved project',
          () => this.openLibrary?.(),
          'h3ct-primary',
        );
        actions.append(openLibraryBtn);
        if (typeof host?.saved?.flush === 'function') {
          const saveProjectBtn = button(
            'Save project',
            'Save this story as a project so checkpoints can be created',
            () => runAsyncAction({button: saveProjectBtn, busyLabel: 'Saving…', lock: projectLock}, async () => {
              try {
                await host.saved.flush();
                if (host !== this.host) return;
                this.refreshProjectTrigger?.();
                await this.refreshCheckpoints();
              } catch (err) {
                if (host !== this.host) return;
                if (this.projectActionNote) {
                  this.projectActionNote.textContent = formatUserError(err, 'Could not save project. Try again.');
                }
              }
            }),
          );
          saveProjectBtn.disabled = projectLock.busy;
          cpButtons.push(saveProjectBtn);
          actions.append(saveProjectBtn);
        }
        box.append(msg, actions);
        container.append(box);
      };
      renderUnboundInto(this.checkpointList);
      if (this.storySavedList) renderUnboundInto(this.storySavedList);
      this._checkpointMutationButtons = cpButtons;
      return;
    }
    try {
      const list = Array.isArray(prefetched)
        ? prefetched
        : ((await host.projectStore.loadProject(expectedPid, {bind: false}))?.checkpoints ?? []);
      if (host !== this.host || host.projectStore?.projectId !== expectedPid) return;
      this._lastCheckpoints = list;
      this._renderCheckpointsLists(list);
    } catch (err) {
      if (host !== this.host || host.projectStore?.projectId !== expectedPid) return;
      this._checkpointMutationButtons = [];
      const detail = err ? formatUserError(err, 'Try again.') : '';
      const message = detail ? `Could not load checkpoints: ${detail}` : 'Could not load checkpoints.';
      const renderErrorInto = (container) => {
        container.replaceChildren();
        const row = el('div', 'h3ct-row h3cx-checkpoint-error');
        const alertEl = el('p', 'h3cx-note', message);
        alertEl.setAttribute('role', 'alert');
        const retryBtn = button('Retry', 'Retry loading checkpoints', () => {
          return runAsyncAction({button: retryBtn, busyLabel: 'Retrying…'}, () => this.refreshCheckpoints());
        });
        row.append(alertEl, retryBtn);
        container.append(row);
      };
      renderErrorInto(this.checkpointList);
      if (this.storySavedList) renderErrorInto(this.storySavedList);
    }
  }

  showProjectError(error) {
    ensureFocusStyle();
    ensureThemeStyle();
    const previousFocus = this._projectErrorController?.getPreviousFocus?.() ?? undefined;
    if (this._projectErrorController) {
      const prevController = this._projectErrorController;
      this._projectErrorController = null;
      prevController.close({restoreFocus: false, reason: 'replaced'});
    }
    if (this.projectErrorDialog) {
      const prevDialog = this.projectErrorDialog;
      this.projectErrorDialog = null;
      try { prevDialog.close?.(); } catch {}
      try { prevDialog.remove?.(); } catch {}
    }
    const dialog = this.projectErrorDialog = el('dialog', 'h3c-dialog h3cx-new-project');
    dialog.setAttribute('data-h3c-surface', '');
    dialog.setAttribute('aria-labelledby', 'h3cx-project-error-title');
    let controller = null;
    const head = el('div', 'h3c-dialog-head');
    const titleEl = Object.assign(el('h2', 'h3c-dialog-title', 'New project failed'), {id: 'h3cx-project-error-title'});
    const closeX = el('button', 'h3c-dialog-close', '×');
    closeX.type = 'button';
    closeX.title = 'Close';
    closeX.setAttribute('aria-label', 'Close');
    closeX.addEventListener('click', () => {
      if (controller) controller.close({restoreFocus: true, reason: 'button'});
      else dialog.close();
    });
    head.append(titleEl, closeX);
    const body = el('div', 'h3c-dialog-body');
    const message = el('p', null, formatUserError(error, 'Could not create the project. Check your inputs and try again.'));
    message.setAttribute('role', 'alert');
    body.append(message);
    const foot = el('div', 'h3c-dialog-foot');
    const closeBtn = el('button', 'h3c-btn h3c-btn-primary', 'Close');
    closeBtn.type = 'button';
    closeBtn.title = 'Dismiss this error and stay in Studio';
    closeBtn.addEventListener('click', () => {
      if (controller) controller.close({restoreFocus: true, reason: 'button'});
      else dialog.close();
    });
    foot.append(closeBtn);
    dialog.append(head, body, foot);
    controller = openAccessibleModalDialog(dialog, {
      mount: document.body,
      previousFocus,
      initialFocus: closeBtn,
      fallbackFocus: () => (this.root && !this.root.hidden ? this.root : document.querySelector?.('canvas')),
      removeOnClose: true,
      stopKeydownPropagation: true,
      onClose: () => {
        if (this.projectErrorDialog === dialog) this.projectErrorDialog = null;
        if (this._projectErrorController === controller) this._projectErrorController = null;
      },
    });
    this._projectErrorController = controller;
  }

  // With `link: false` the Cast page leaves boxes without a cast unlinked, as when the Studio follows an Undo.
  open(host, page, {link = true} = {}) {
    this.openRevision = (this.openRevision ?? 0) + 1;
    if (this.host && this.host !== host) this.close();
    const opening = this.root.hidden;
    const remembered = this.remembered?.host === host ? this.remembered.snapshot : null;
    if (this.root.hidden) {
      this.scrollBefore = [document.documentElement, document.body].map(node => ({node, overflow:node.style.overflow}));
      for (const {node} of this.scrollBefore) node.style.overflow = 'hidden';
      this.before = document.activeElement;
      if (!this.root.isConnected) document.body.append(this.root);
      this.root.hidden = false;
      this.cover?.(true);
    }
    if (this.host !== host) {
      this._deliveryQueueController?.reset?.();
      this.patchInspector?.show?.(null, null, {force: true});
      this.giveBack();
      this.invalidateSequencePlaylist();
      this.host = host;
      this._getRenderBatchLock();
      this.historySignature = null;
      this.libraryPage = 'references';
      this.focusPage = null;
      this.storyboardActive = false;
      this.root?.classList?.remove?.('h3cx-storyboard-active');
      this.storyboardView?.setActive?.(false);
      this.mobilePage = 'viewer';
      this.inspectorTarget = {kind:'clip', box:host.editor.box()?.id ?? null};
      this.view = this.chosen = this.candidate = this.bridgeBox = this.resumeAt = this.pendingRegion = this.inUseSeen = null;
      this.pendingFullPlay = false;
      this.reopened = false;
      this.moving = false;
      this.pinMenu.hidden = true;
      this.pinButton?.setAttribute?.('aria-expanded', 'false');
      this.closeToolsMenu?.();
      this.closeAssistantsMenu?.();
      this._lastCheckpoints = [];
      this._referencesUserToggled = false;
      if (host?.editor) host.editor._stillTabOptIn = false;
      this.pinNote.textContent = '';
      this.pinNoteBox = null;
      this._userToggledBackend = null;
      this.hideConflictBanner();
      this.hidePersistenceErrorBanner();
      this.hideSyncNotice();
      this.hideUndoToast();
      this.hideStatusToast();
      this.hideErrorNotice();
      this.hideActivity();
      this.borrow();
      if (remembered) this.restoreSnapshot(remembered, {link:false, refreshCast: page == null});
      else {
        const caps = this.capabilities();
        this.setReferencesVisible(innerWidth >= 900 && caps.showReferencesSidebarDefault, { user: false });
      }
    }
    this._resetChecklistProjectContext(host);
    if (page != null || !remembered) this.setPage(page ?? 'box', {link});
    if (opening && !remembered) this.setInspectorVisible(innerWidth >= 900);
    if (!['box', 'cast'].includes(this.page) && (page != null || !remembered)) {
      this.host.editor.cast?.refresh({link:page == null && remembered ? false : link});
    }
    this.syncSaveStatus();
    this.host?.saved?.syncErrorBanner?.();
    this.refreshProjectTrigger();
    this.patchInspector?.invalidateStillProbe?.({rerender: false});
    if (host?.refreshTextAiStatus && !host.aiSettingsChecked?.()) {
      host.refreshTextAiStatus();
    }
    if (this.mediaPoolVisible) {
      void this.mediaPoolDrawer?.load?.({ projectId: this._currentProjectId(host), sync: true });
    }
    this.refresh();
    if (opening) {
      this.focusManager?.activate({previousFocus: this.before, initialFocus: () => this.root});
    } else {
      this.root.focus();
    }
  }

  snapshot() {
    const editor = this.host?.editor;
    const active = this.activePlayer();
    const activeMedia = this._mediaOf(active);
    const activeTime = activeMedia ? activeMedia.currentTime : null;
    return {
      libraryPage:this.libraryPage, focusPage:this.focusPage, storyboardActive:Boolean(this.storyboardActive), referencesTab:this.referencesTab,
      inspectorTarget:{...this.inspectorTarget},
      referencesVisible:this.referencesVisible,
      referencesUserToggled:Boolean(this._referencesUserToggled),
      inspectorVisible:this.inspectorVisible,
      mobilePage:this.mobilePage,
      tab:editor?.activeTab ?? 'prompt', selectedBoxId:editor?.box()?.id ?? null,
      selectedIndex:editor?.selected ?? 0, view:this.view,
      chosen:this.chosen ? {...this.chosen, video:{...this.chosen.video}} : null,
      candidate:this.candidate ? {...this.candidate, file:{...this.candidate.file}} : null,
      bridgeBox:this.bridgeBox, resumeAt:activeTime ?? this.resumeAt?.time ?? null,
      inUseSeen:this.inUseSeen ? {...this.inUseSeen} : null,
    };
  }

  restoreSnapshot(snapshot, {link = false, refreshCast = true} = {}) {
    if (!this.host || !snapshot) return;
    const editor = this.host.editor, boxes = editor.state.boxes;
    const byId = boxes.findIndex(box => box.id === snapshot.selectedBoxId);
    const index = byId >= 0 ? byId : Math.max(0, Math.min(boxes.length - 1,
      Number.isInteger(snapshot.selectedIndex) ? snapshot.selectedIndex : 0));
    editor.select(index);
    editor.setTab(snapshot.tab ?? 'prompt', { activate: false, flush: false, optIn: false });
    const box = editor.box(), fallback = {kind:'clip',box:box?.id ?? null};
    const target = snapshot.inspectorTarget;
    if (target?.kind === 'audio' && editor.audioLanes.clips.some(clip => clip.slot === target.slot)) {
      editor.audioLanes.selectAudio(target.slot);
      this.inspectorTarget = {...target};
    } else if(target?.kind==='overlap'&&boxes.some(b=>b.id===target.from)&&boxes.some(b=>b.id===target.to)){
      editor.trackEditor.overlap.show(target.from,target.to);this.inspectorTarget={...target};
    } else if (target?.kind === 'patch'
      && boxes.find((b) => b.id === target.boxId)?.patches?.some((p) => p.id === target.patchId)) {
      this.inspectorTarget = {...target};
    } else if (target?.kind === 'text' && (editor.state.timed_text||editor.state.text_lanes?.some(l=>l.track===target.track))) {
      editor.audioLanes.selectedTextTrack=target.track;editor.audioLanes.renderText();
      editor.audioLanes.selectText();
      this.inspectorTarget = {kind:'text'};
    } else this.inspectorTarget = fallback;
    const rawFocus = snapshot.focusPage ?? (FOCUS.includes(snapshot.page) || ['prepare', 'pictures', 'refmods'].includes(snapshot.page) ? snapshot.page : null);
    const focusRefTab = ['prepare', 'pictures', 'refmods'].includes(rawFocus) ? rawFocus : null;
    const focus = focusRefTab ? 'assets' : rawFocus;
    const targetRefTab = focusRefTab ?? (['prepare', 'pictures', 'refmods'].includes(snapshot.referencesTab) ? snapshot.referencesTab : 'prepare');
    this.referencesTab = targetRefTab;
    this.setLibrary(snapshot.libraryPage ?? 'references', {link, refreshCast: false});
    if (FOCUS.includes(focus)) {
      this.openFocus(focus === 'assets' ? targetRefTab : focus, {link, refreshCast: false});
    } else if (snapshot.storyboardActive) {
      this.setStoryboardActive(true);
      this.setReferencesTab(targetRefTab);
    } else {
      this.backToViewer();
      this.setReferencesTab(targetRefTab);
    }
    const referencesUserToggled = Boolean(snapshot.referencesUserToggled);
    this.setReferencesVisible(snapshot.referencesVisible ?? false, { user: referencesUserToggled });
    this._referencesUserToggled = referencesUserToggled;
    this.setInspectorVisible(snapshot.inspectorVisible ?? innerWidth >= 900);
    this.setMobilePage(snapshot.mobilePage ?? (focus ? 'focus' : snapshot.storyboardActive ? 'storyboard' : 'viewer'));
    const bridge = snapshot.bridgeBox;
    this.bridgeBox = box?.id === bridge && editor.state.bridges?.some(item => item.before === bridge)
      && (editor.status == null || editor.bridgeStatusOf(bridge)?.video) ? bridge : null;
    const chosen = snapshot.chosen;
    this.chosen = chosen?.box === box?.id && this.chosenAvailable(chosen) ? chosen : null;
    const candidate = snapshot.candidate;
    this.candidate = candidate?.box === box?.id && this.candidateAvailable(candidate) ? candidate : null;
    this.view = ['full','take','chosen','compare','bridge','candidate'].includes(snapshot.view) ? snapshot.view : null;
    if (((this.view === 'chosen' || this.view === 'compare') && !this.chosen) || (this.view === 'bridge' && !this.bridgeBox)
      || (this.view === 'candidate' && !this.candidate)) this.view = 'take';
    const hasFullPlayable = !editor.fullLink.hidden || this.hasSequencePlayable();
    const mediaValid = this.view === snapshot.view && (this.view === 'full' ? hasFullPlayable
      : (this.view === 'chosen' || this.view === 'compare') ? !!this.chosen
      : this.view === 'bridge' ? !!this.bridgeBox : this.view === 'candidate' ? !!this.candidate
      : box?.id === snapshot.selectedBoxId && !!editor.statusOf(box)?.video);
    this.resumeAt = mediaValid && Number.isFinite(snapshot.resumeAt) && snapshot.resumeAt >= 0
      ? {time:snapshot.resumeAt,playing:false} : null;
    // A clip rendered from the node while the Studio was closed opens on its new take: see followNewTake.
    this.inUseSeen = snapshot.inUseSeen?.box === box?.id ? snapshot.inUseSeen : null;
    this.reopened = true;
    if (refreshCast) editor.cast?.refresh({link});
    this.refresh();
  }

  buildHistory() {
    const dialog = this.historyDialog = el('dialog', 'h3c-dialog h3cx-history');
    dialog.setAttribute('data-h3c-surface', '');
    dialog.setAttribute('aria-label', 'Timeline history');
    const head = el('div', 'h3c-dialog-head h3cx-history-head');
    const closeBtn = this._historyCloseBtn = el('button', 'h3c-dialog-close', '×');
    closeBtn.type = 'button';
    closeBtn.title = 'Close history';
    closeBtn.setAttribute('aria-label', 'Close history');
    closeBtn.addEventListener('click', () => this.closeHistory());
    head.append(el('h2', 'h3c-dialog-title', 'History'), closeBtn);
    const body = el('div', 'h3c-dialog-body');
    this.historyList = el('ol', 'h3cx-history-list');
    body.append(
      el('p', 'h3cx-note',
        'Choose a state to restore it. Editing after a jump replaces the later steps. The latest 100 edits are kept for this session.'),
      this.historyList,
    );
    dialog.append(head, body);
    dialog.addEventListener('keydown', event => {
      event.stopPropagation();
      const action = historyShortcut(event);
      if (action) { event.preventDefault(); this.host?.[action](); }
    });
    this.root.append(dialog);
  }

  get _shortcutMode() {
    return this.shortcutMode();
  }

  set _shortcutMode(mode) {
    this.shortcutPrefs = normalizeShortcutPrefs({
      ...this.getShortcutPrefs(),
      mode: normalizeShortcutMode(mode),
    });
  }

  shortcutMode() {
    return normalizeShortcutMode(this.shortcutPrefs?.mode);
  }

  getShortcutPrefs() {
    if (!this._normalizedShortcutPrefs || this._normalizedShortcutPrefs !== this.shortcutPrefs) {
      this.shortcutPrefs = normalizeShortcutPrefs(this.shortcutPrefs);
      this._normalizedShortcutPrefs = this.shortcutPrefs;
    }
    return this.shortcutPrefs;
  }

  _syncShortcutConsumers() {
    const prefs = this.getShortcutPrefs();
    if (this.root) {
      this.root._shortcutPrefs = prefs;
      if (this.root.dataset) {
        this.root.dataset.shortcutMode = prefs.mode;
        this.root.dataset.shortcutPreset = prefs.presetId;
      }
    }
    this.shortcutsModal?.syncShortcutPrefs?.(prefs);
    if (this.shortcutsButton) {
      setIconLabel(this.shortcutsButton, shortcutsButtonLabel(prefs));
    }
    if (this.markerButton) {
      setIconLabel(this.markerButton, formatLabelWithShortcut('Add marker', 'marker', prefs));
    }
    this.transport?.setShortcutPrefs?.(prefs);
    if (typeof this.host?.editor?.setShortcutPrefs === 'function') {
      this.host.editor.setShortcutPrefs(prefs);
    } else {
      this.host?.editor?.setShortcutMode?.(prefs.mode);
    }
    this.comparePlayer?.setShortcutPrefs?.(prefs);
    this._syncGrabFrameMenuItems?.();
    this.syncTransport?.();
    return prefs;
  }

  setShortcutPrefs(nextPrefs, { announce = false, announcement = '' } = {}) {
    const merged = normalizeShortcutPrefs(nextPrefs);
    this.shortcutPrefs = saveShortcutPrefs(merged);
    this._syncShortcutConsumers();
    if (announce && announcement) {
      this.announcer?.announce?.(announcement);
    }
    return this.shortcutPrefs;
  }

  setShortcutMode(mode, { announce = true } = {}) {
    const prev = this.shortcutMode();
    const next = normalizeShortcutMode(mode);
    const current = this.getShortcutPrefs();
    this.shortcutPrefs = saveShortcutPrefs({ ...current, mode: next });
    this._syncShortcutConsumers();
    if (announce && next !== prev) {
      this.announcer?.announce?.(shortcutModeAnnouncement(next));
    }
    return next;
  }

  setShortcutPreset(presetId, { announce = true, clearOverrides = true } = {}) {
    const nextPreset = normalizePresetId(presetId);
    const current = this.getShortcutPrefs();
    const nextOverrides = clearOverrides ? {} : { ...current.overrides };
    this.shortcutPrefs = saveShortcutPrefs({
      ...current,
      presetId: nextPreset,
      overrides: nextOverrides,
    });
    this._syncShortcutConsumers();
    if (announce) {
      const label = KEYMAP_PRESETS[nextPreset]?.label ?? nextPreset;
      this.announcer?.announce?.(`Keymap preset set to ${label}.`);
    }
    return this.shortcutPrefs;
  }

  setShortcutOverride(actionId, binding, { announce = false, announcement = '' } = {}) {
    const current = this.getShortcutPrefs();
    const nextOverrides = { ...current.overrides };
    if (binding === undefined) delete nextOverrides[actionId];
    else nextOverrides[actionId] = binding;
    return this.setShortcutPrefs({ ...current, overrides: nextOverrides }, { announce, announcement });
  }

  resetShortcutOverride(actionId, { announce = true } = {}) {
    const current = this.getShortcutPrefs();
    const nextOverrides = { ...current.overrides };
    delete nextOverrides[actionId];
    return this.setShortcutPrefs(
      { ...current, overrides: nextOverrides },
      { announce, announcement: 'Shortcut restored to active preset.' },
    );
  }

  resetShortcutsToPreset({ announce = true } = {}) {
    const current = this.getShortcutPrefs();
    const label = KEYMAP_PRESETS[current.presetId]?.label ?? current.presetId;
    return this.setShortcutPrefs(
      { ...current, overrides: {} },
      { announce, announcement: `All shortcuts reset to ${label} preset.` },
    );
  }

  _renderShortcutsDialogContent() {
    this.shortcutsModal?.syncShortcutPrefs?.(this.getShortcutPrefs());
  }

  buildShortcutsDialog() {
    const modal = this.shortcutsModal = new ShortcutsModal(this);
    this.shortcutsDialog = modal.dialog;
    this.shortcutsDiagnosticsBtn = modal.diagnosticsButton ?? null;
    this.shortcutsDiagnosticsStatus = modal.diagnosticsStatus;
    this._shortcutsModeGroup = modal.modeGroup;
    this._shortcutsModeRadio = modal.modeRadio;
    this._shortcutsNote = modal.noteEl;
    this._shortcutsGrid = modal.gridEl;
    this._shortcutsBody = modal.bodyEl;
    this._shortcutsCloseBtn = modal.closeButton;
    if (this.root && modal.dialog.parentNode !== this.root) {
      this.root.append(modal.dialog);
    }
  }

  openShortcutsDialog(options = {}) {
    if (!this.shortcutsModal) this.buildShortcutsDialog();
    ensureThemeStyle();
    this._setShortcutsDiagnosticsStatus('');
    this.shortcutsModal.open(options);
  }

  closeShortcutsDialog({ restoreFocus = true } = {}) {
    this.shortcutsModal?.close?.({ restoreFocus });
  }

  toggleShortcutsDialog() {
    if (this.shortcutsModal?.isOpen || this.shortcutsDialog?.open) this.closeShortcutsDialog();
    else this.openShortcutsDialog();
  }

  openHistory() {
    if (!this.host || this.historyDialog?.open) return;
    ensureThemeStyle();
    const previousFocus = typeof document !== 'undefined' ? document.activeElement ?? null : null;
    document.activeElement?.blur?.();
    this.host.history.endGroup();
    this._historyController = openAccessibleModalDialog(this.historyDialog, {
      mount: this.root,
      previousFocus,
      focus: false,
      fallbackFocus: () => this.historyButton ?? this.root,
      onClose: () => {
        this._historyController = null;
      },
    });
    this.refreshHistory();
    (this.historyList.querySelector('[aria-current="step"]') ?? this._historyCloseBtn)?.focus?.();
  }

  closeHistory({ restoreFocus = true } = {}) {
    const controller = this._historyController;
    this._historyController = null;
    if (controller) {
      controller.close({ restoreFocus });
      return;
    }
    if (this.historyDialog?.open) {
      try { this.historyDialog.close?.(); } catch {}
      this.historyDialog.open = false;
    }
  }

  refreshHistory() {
    const history = this.host?.history;
    this.undoButton.disabled = !history?.canUndo;
    this.redoButton.disabled = !history?.canRedo;
    if (!this.historyDialog.open) return;
    // Status polling must not rebuild the list and steal keyboard focus.
    const signature = JSON.stringify([history.index, history.entries.map(({label, time}) => [label, time])]);
    if (signature === this.historySignature) return;
    this.historySignature = signature;
    const focused = this.historyList.contains(document.activeElement);
    this.historyList.replaceChildren(...history.entries.map((entry, index) => {
      const item = el('li', index > history.index ? 'h3cx-future' : '');
      const current = index === history.index;
      const control = button(`${index}. ${entry.label}${current ? ' · Current' : ''}`,
        new Date(entry.time).toLocaleTimeString(), () => {
          this.host.jumpHistory(index);
          this.historyList.querySelector('[aria-current="step"]')?.focus();
        });
      if (current) control.setAttribute('aria-current', 'step');
      item.append(control);
      return item;
    }));
    if (focused) this.historyList.querySelector('[aria-current="step"]')?.focus();
  }

  openShortcuts(options = {}) {
    this.openShortcutsDialog(options);
  }

  toggleGenerationHistory() {
    if (!this.genHistoryDrawer) return null;
    return this.setGenerationHistoryVisible(!this.genHistoryVisible, {returnFocusTo: this.genHistoryToggle});
  }

  clearHistoryPreview() {
    if (!this.chosen?.historyPreview) return;
    this.chosen = this.resumeAt = null;
    if (this.view === 'chosen' || this.view === 'compare') {
      this.view = 'take';
      this.setScreen();
    }
    if (!this.root?.hidden && this.host) {
      this.refreshPlayer?.(this.host.watch?.() ?? { running: false, preview: null });
    }
  }

  close() {
    this.genHistoryDrawer?.close({ restoreFocus: false });
    if (this.root.hidden) return;
    const closingHost = this.host;
    this.closeShortcutsDialog({ restoreFocus: false });
    this.libraryManager?.close();
    this._newProjectController?.close({ restoreFocus: false });
    this.host?.history.endGroup();
    this._deliveryQueueController?.stop?.();
    this.patchInspector?.show?.(null, null, {force: true});
    this._teardownTransientUi({discardMaskDirty: true});
    if (this._activeStillBatchLock && this._activeStillBatchLock !== this._stillBatchLock) {
      this._unsubStillBatchLock?.();
      this._activeStillBatchLock = this._stillBatchLock ?? null;
      this._unsubStillBatchLock = this._stillBatchLock && typeof this._syncStillBatchBusy === 'function'
        ? this._stillBatchLock.subscribe(this._syncStillBatchBusy)
        : null;
      this._syncStillBatchBusy?.(Boolean(this._stillBatchLock?.busy));
    }
    this.announcer?.clear?.();
    this._lastExportAnnouncement = '';
    this._clearProgressTick?.();
    this.trimmingPointer = null;
    this.focusedField = null;
    this.remembered = {host:this.host, snapshot:this.snapshot()};
    this.giveBack();
    this.root.hidden = true;
    closingHost?.saved?.syncPolling?.();
    this.cover?.(false);
    for (const {node, overflow} of this.scrollBefore ?? []) node.style.overflow = overflow;
    this.scrollBefore = null;
    // The editor's panel goes back to its node, so the Studio won't hear when a take that is moving lands.
    this.moving = false;
    this.pendingFullPlay = false;
    this.pendingRegion = null;
    if (closingHost?.pendingRenderStatus) closingHost.pendingRenderStatus = null;
    this.before = null;
    this.focusManager?.deactivate({restoreFocus: true});
  }

  setLibrary(page, {link = true, refreshCast = true} = {}) {
    this.libraryPage = LIBRARY.includes(page) ? page : 'references';
    if (this.libraryPage !== 'references') this.openFocus(this.libraryPage, {link, refreshCast});
    else this.setReferencesVisible(true);
  }

  _isNarrowDrawerViewport() {
    return Boolean(this.narrowMedia?.matches || this.mobileMedia?.matches || (typeof innerWidth === 'number' && innerWidth < 900));
  }

  _coordinateDrawerOpen(activeDrawer) {
    if (this._coordinatingDrawers) return;
    this._coordinatingDrawers = true;
    try {
      if (this._isNarrowDrawerViewport()) {
        if (activeDrawer !== 'media-pool' && this.mediaPoolVisible) {
          this.setMediaPoolVisible(false, { keepMobilePage: true, restoreFocus: false });
        }
        if (activeDrawer !== 'references' && this.referencesVisible) {
          this.setReferencesVisible(false, { keepMobilePage: true });
        }
        if (activeDrawer !== 'inspector' && this.inspectorVisible) {
          this.setInspectorVisible(false, { keepMobilePage: true, restoreFocus: false });
        }
        if (activeDrawer !== 'gen-history' && this.genHistoryVisible) {
          this.setGenerationHistoryVisible(false, { keepMobilePage: true, restoreFocus: false });
        }
      } else {
        // On desktop (>= 900px), Inspector and Generation History share the right column while Media Pool and Slots stay independent.
        if (activeDrawer === 'gen-history' && this.inspectorVisible) {
          this.setInspectorVisible(false, { restoreFocus: false });
        } else if (activeDrawer === 'inspector' && this.genHistoryVisible) {
          this.setGenerationHistoryVisible(false, { restoreFocus: false });
        }
      }
    } finally {
      this._coordinatingDrawers = false;
    }
  }

  syncPaneVisibility() {
    this._stageMaskLayoutDirty = true;
    const mobile = Boolean(this.mobileMedia?.matches);
    const rightPaneVisible = Boolean(this.inspectorVisible || this.genHistoryVisible);
    if (this.mediaPoolDrawer?.root) this.mediaPoolDrawer.root.hidden = mobile ? this.mobilePage !== 'media-pool' : !this.mediaPoolVisible;
    if (this.library) this.library.hidden = !this.referencesVisible && !mobile;
    if (this.inspector) this.inspector.hidden = !this.inspectorVisible && !mobile;
    if (this.genHistoryDrawer?.root) this.genHistoryDrawer.root.hidden = mobile ? this.mobilePage !== 'gen-history' : !this.genHistoryVisible;
    this.root?.classList.toggle('h3cx-media-pool-hidden', !this.mediaPoolVisible);
    this.root?.classList.toggle('h3cx-references-hidden', !this.referencesVisible);
    this.root?.classList.toggle('h3cx-inspector-hidden', !rightPaneVisible);
  }

  setGenerationHistoryVisible(visible, { returnFocusTo = null, restoreFocus: shouldRestoreFocus = false, keepMobilePage = false, mobileReturnPage = null } = {}) {
    const next = Boolean(visible);
    const wasVisible = Boolean(this.genHistoryVisible);
    const mobile = Boolean(this.mobileMedia?.matches);
    if (next) {
      if (returnFocusTo) {
        this._genHistoryReturnEl = returnFocusTo;
      } else if (!wasVisible && !this.genHistoryDrawer?.root?.contains?.(document.activeElement)) {
        this._genHistoryReturnEl = captureFocusOrigin(document.activeElement);
      }
      if (mobile) {
        this._genHistoryMobileReturnPage = mobileReturnPage ?? (this.mobilePage === 'more' ? 'more' : 'viewer');
      }
      this._coordinateDrawerOpen('gen-history');
    }
    this.genHistoryVisible = next;
    this.root?.classList.toggle('h3cx-gen-history-open', next);
    let fetchPromise = null;
    if (next) {
      if (mobile && !keepMobilePage && this.mobilePage !== 'gen-history') {
        this.setMobilePage('gen-history');
      } else {
        this.syncPaneVisibility();
      }
      fetchPromise = this.genHistoryDrawer?.open?.({
        returnFocusTo: this._genHistoryReturnEl ?? returnFocusTo ?? this.genHistoryToggle,
        _fromStudio: true,
      }) ?? null;
    } else {
      this.genHistoryDrawer?.close?.({ restoreFocus: false, _fromStudio: true });
      this.syncPaneVisibility();
      if (mobile && !keepMobilePage && this.mobilePage === 'gen-history') {
        const targetPage = this._genHistoryMobileReturnPage || 'more';
        this._genHistoryMobileReturnPage = null;
        this.setMobilePage(targetPage);
      }
      if (shouldRestoreFocus && wasVisible) {
        const origin = this._genHistoryReturnEl ?? this.genHistoryDrawer?._returnFocusEl ?? null;
        this._genHistoryReturnEl = null;
        const fallback = mobile
          ? (this.mobileButtons?.[this.mobilePage === 'more' ? 'more' : 'viewer'] ?? this.root)
          : (this.genHistoryToggle ?? this.root);
        restoreFocus(origin, fallback, {stopAt: this.root?.hidden ? this.root : null});
      }
    }
    if (this.genHistoryToggle) {
      this.genHistoryToggle.setAttribute('aria-expanded', String(next));
      this.genHistoryToggle.setAttribute('aria-pressed', String(next));
    }
    return fetchPromise;
  }

  setMediaPoolVisible(visible, { user = false, returnFocusTo = null, restoreFocus: shouldRestoreFocus = false, keepMobilePage = false, mobileReturnPage = null } = {}) {
    const next = Boolean(visible);
    const wasVisible = Boolean(this.mediaPoolVisible);
    const mobile = Boolean(this.mobileMedia?.matches);
    if (next) {
      if (returnFocusTo) {
        this._mediaPoolReturnEl = returnFocusTo;
      } else if (!wasVisible && !this.mediaPoolDrawer?.root?.contains?.(document.activeElement)) {
        this._mediaPoolReturnEl = captureFocusOrigin(document.activeElement);
      }
      if (mobile) {
        this._mediaPoolMobileReturnPage = mobileReturnPage ?? (this.mobilePage === 'more' ? 'more' : 'viewer');
      }
      this._coordinateDrawerOpen('media-pool');
    }
    this.mediaPoolVisible = next;
    if (this.layout && !mobile) {
      this.layout.mediaPoolOpen = next;
      if (user) this.saveLayout();
    }
    this.root?.classList.toggle('h3cx-media-pool-open', next);
    if (this.mediaPoolToggle) {
      this.mediaPoolToggle.setAttribute('aria-expanded', String(next));
      this.mediaPoolToggle.setAttribute('aria-pressed', String(next));
    }
    if (mobile && next && !keepMobilePage && this.mobilePage !== 'media-pool') {
      this.setMobilePage('media-pool');
    } else if (mobile && !next && !keepMobilePage && this.mobilePage === 'media-pool') {
      const targetPage = this._mediaPoolMobileReturnPage || 'more';
      this._mediaPoolMobileReturnPage = null;
      this.setMobilePage(targetPage);
    } else {
      this.syncPaneVisibility();
    }
    if (next && this.host) {
      void this.mediaPoolDrawer?.load?.({ projectId: this._currentProjectId(this.host), sync: true });
    }
    if (next && mobile) {
      focusSurface(this.mediaPoolDrawer?.root, { preferred: this.mediaPoolDrawer?.searchInput });
    } else if (!next && wasVisible && shouldRestoreFocus) {
      const origin = this._mediaPoolReturnEl ?? null;
      this._mediaPoolReturnEl = null;
      const fallback = mobile
        ? (this.mobileButtons?.[this.mobilePage === 'more' ? 'more' : 'viewer'] ?? this.root)
        : (this.mediaPoolToggle ?? this.root);
      restoreFocus(origin, fallback, {stopAt: this.root?.hidden ? this.root : null});
    }
  }

  setReferencesVisible(visible, { user = false, keepMobilePage = false } = {}) {
    if (user) this._referencesUserToggled = true;
    const next = !!visible;
    if (next) this._coordinateDrawerOpen('references');
    this.referencesVisible = next;
    this.syncPaneVisibility();
    this.root.classList.toggle('h3cx-library-open', this.referencesVisible);
    this.libraryToggle.setAttribute('aria-expanded', String(this.referencesVisible));
    this.libraryToggle.setAttribute('aria-pressed', String(this.referencesVisible));
    if (this.referencesSlotsBtn) {
      const slotsOpen = this.mobileMedia.matches ? this.mobilePage === 'references' : this.referencesVisible;
      this.referencesSlotsBtn.setAttribute('aria-expanded', String(slotsOpen));
      this.referencesSlotsBtn.setAttribute('aria-pressed', String(slotsOpen));
    }
    if (this.mobileMedia.matches && next && !keepMobilePage) this.setMobilePage('references');
    else if (!keepMobilePage && this.mobilePage === 'references' && !next) this.setMobilePage(this.focusPage ? 'focus' : this.isStoryboardActive() ? 'storyboard' : 'viewer');
  }

  setInspectorVisible(visible, { keepMobilePage = false, restoreFocus: shouldRestoreFocus = true } = {}) {
    const next = !!visible;
    const wasVisible = this.inspectorVisible;
    if (!next) this.closeStageOverlays({restoreFocus: false});
    if (next && !wasVisible && this.mobileMedia?.matches && !this.inspector?.contains?.(document.activeElement)) {
      this._mobileDrawerReturnEl = captureFocusOrigin(document.activeElement);
    }
    if (next) this._coordinateDrawerOpen('inspector');
    this.inspectorVisible = next;
    this.syncPaneVisibility();
    this.root.classList.toggle('h3cx-inspector-open', this.inspectorVisible);
    this.inspectorToggle.setAttribute('aria-expanded', String(this.inspectorVisible));
    this.inspectorToggle.setAttribute('aria-pressed', String(this.inspectorVisible));
    if (this.mobileMedia.matches && next && !keepMobilePage) this.setMobilePage('clip');
    else if (!keepMobilePage && this.mobilePage === 'clip' && !next) this.setMobilePage(this.isStoryboardActive() ? 'storyboard' : 'viewer');
    else if (!next && wasVisible && shouldRestoreFocus && this.mobileMedia?.matches) {
      const origin = this._mobileDrawerReturnEl;
      this._mobileDrawerReturnEl = null;
      restoreFocus(origin, null, {stopAt: this.root?.hidden ? this.root : null});
    }
  }

  setMobilePage(page) {
    if (!['viewer','clip','references','timeline','more','focus','storyboard','media-pool','gen-history'].includes(page)) return;
    const prevPage = this.mobilePage;
    if (page !== this.mobilePage) {
      this.focusedField = null;
      if (this.grabFrameMenu && !this.grabFrameMenu.hidden) {
        this.closeGrabFrameMenu({ restoreFocus: false });
      }
      if (page !== 'timeline') {
        this.transport?.closeTimecodeInput?.();
      }
      if (prevPage === 'storyboard' && page !== 'storyboard') {
        this.storyboardView?.stopInlineVideo?.();
      }
      if (prevPage === 'gen-history' && page !== 'gen-history' && this.genHistoryVisible) {
        this.setGenerationHistoryVisible(false, { keepMobilePage: true, restoreFocus: false });
      }
      if (prevPage === 'media-pool' && page !== 'media-pool' && this.mediaPoolVisible) {
        this.setMediaPoolVisible(false, { keepMobilePage: true, restoreFocus: false });
      }
    }
    if (this.mobileMedia?.matches && page === 'clip' && prevPage !== 'clip' && !this.inspector?.contains?.(document.activeElement)) {
      this._mobileDrawerReturnEl = captureFocusOrigin(document.activeElement) ?? this._mobileDrawerReturnEl ?? null;
    }
    if (page === 'media-pool' && !this.mediaPoolVisible) {
      this._coordinateDrawerOpen('media-pool');
      this.mediaPoolVisible = true;
      this.root?.classList.toggle('h3cx-media-pool-open', true);
      if (this.mediaPoolToggle) {
        this.mediaPoolToggle.setAttribute('aria-expanded', 'true');
        this.mediaPoolToggle.setAttribute('aria-pressed', 'true');
      }
      if (this.host) {
        void this.mediaPoolDrawer?.load?.({ projectId: this._currentProjectId(this.host), sync: true });
      }
    }
    if (page === 'gen-history' && !this.genHistoryVisible) {
      this._coordinateDrawerOpen('gen-history');
      this.genHistoryVisible = true;
      this.root?.classList.toggle('h3cx-gen-history-open', true);
      if (this.genHistoryToggle) {
        this.genHistoryToggle.setAttribute('aria-expanded', 'true');
        this.genHistoryToggle.setAttribute('aria-pressed', 'true');
      }
    }
    this.mobilePage = page;
    this.renderMobile();
    if (page === 'gen-history' && this.genHistoryDrawer && !this.genHistoryDrawer.isOpen) {
      void this.genHistoryDrawer.open({
        returnFocusTo: this._genHistoryReturnEl ?? this.mobileButtons?.more ?? this.genHistoryToggle,
        _fromStudio: true,
      });
    }
    if (this.mobileMedia?.matches && page === 'clip' && prevPage !== 'clip') {
      focusSurface(this.inspector, {preferred: this.inspectorTitle});
    } else if (this.mobileMedia?.matches && page === 'media-pool' && prevPage !== 'media-pool') {
      focusSurface(this.mediaPoolDrawer?.root, {preferred: this.mediaPoolDrawer?.searchInput});
    } else if (this.mobileMedia?.matches && page === 'viewer' && prevPage === 'clip') {
      const origin = this._mobileDrawerReturnEl;
      this._mobileDrawerReturnEl = null;
      restoreFocus(origin, null, {stopAt: this.root?.hidden ? this.root : null});
    }
    if (page === 'timeline' && this.mobileMedia?.matches) {
      this.trackWidth = 0;
      if (this.track?.clientWidth > 0) {
        this.trackResized();
      } else if (typeof requestAnimationFrame === 'function') {
        requestAnimationFrame(() => this.trackResized());
      }
    }
  }

  layoutChanged() {
    const field = this.focusedField ?? document.activeElement;
    const enteringMobile = this.mobileMedia.matches && !this.mobileLayout;
    this.mobileLayout = this.mobileMedia.matches;
    if (this._isNarrowDrawerViewport()) {
      const activeDrawer = this.genHistoryVisible ? 'gen-history'
        : this.inspectorVisible ? 'inspector'
        : this.referencesVisible ? 'references'
        : this.mediaPoolVisible ? 'media-pool'
        : null;
      if (activeDrawer) this._coordinateDrawerOpen(activeDrawer);
    }
    if (enteringMobile) {
      const editing = field?.matches('input, textarea, select');
      this.mobilePage = editing && this.inspector.contains(field) ? 'clip'
        : editing && this.library.contains(field) ? 'references'
        : editing && this.mediaPoolDrawer?.root?.contains?.(field) ? 'media-pool'
        : editing && this.genHistoryDrawer?.root?.contains?.(field) ? 'gen-history'
        : this.genHistoryVisible ? 'gen-history'
        : this.mediaPoolVisible ? 'media-pool'
        : this.focusPage ? 'focus'
        : this.isStoryboardActive() ? 'storyboard'
        : 'viewer';
    }
    this.syncPaneVisibility();
    this.renderMobile();
    if (this.mobileMedia.matches && field?.isConnected && field.getClientRects().length && this.root.contains(field)
      && field.matches('input, textarea, select')) {
      field.focus({preventScroll:true});
      this.resizeViewport();
    }
    this.trackResized();
    this.syncSplitters();
  }

  renderMobile() {
    this.syncPaneVisibility();
    if (!this.mobileNav) return;
    const mobile = this.mobileMedia.matches;
    if (this.emptyInspectorClipBtn) {
      this.emptyInspectorClipBtn.hidden = !mobile;
    }
    this.root.dataset.mobilePage = this.mobilePage;
    this.mobileMore.hidden = !mobile || this.mobilePage !== 'more';
    this._syncActivityVisibility();
    const actionParent = mobile ? this.mobileMore : this.bar;
    if (this.projectActions.parentNode !== actionParent) {
      if (!mobile && this.paneToggles?.parentNode === this.bar) {
        this.bar.insertBefore(this.projectActions, this.paneToggles);
      } else {
        actionParent.append(this.projectActions);
      }
    }
    const morePages = new Set(['focus', 'storyboard', 'media-pool', 'gen-history']);
    for (const [page, control] of Object.entries(this.mobileButtons))
      control.setAttribute('aria-pressed', String(page === (morePages.has(this.mobilePage) ? 'more' : this.mobilePage)));
    this.storyboardView?.syncMobileHeader?.();
    if (this.referencesSlotsBtn) {
      const slotsOpen = mobile ? this.mobilePage === 'references' : this.referencesVisible;
      this.referencesSlotsBtn.setAttribute('aria-expanded', String(slotsOpen));
      this.referencesSlotsBtn.setAttribute('aria-pressed', String(slotsOpen));
    }
    this.root.style.setProperty('--h3cx-track-width', `${Math.max(480, (this.host?.editor.state.boxes.length ?? 0) * 124)}px`);
    const editor = this.host?.editor;
    if (editor) {
      editor.touchPan = mobile;
      editor.renderHint();
    }
    this.resizeViewport();
    this.applyTimelineExpanded();
    this.applyTimelineMinimized();
    this.positionCompactIndexDrawer();
  }

  resizeViewport() {
    const viewport = window.visualViewport;
    if (!viewport || !this.mobileMedia.matches) return;
    this.root.style.setProperty('--h3cx-viewport-height', `${viewport.height}px`);
    this.root.style.setProperty('--h3cx-viewport-top', `${viewport.offsetTop}px`);
    const field = document.activeElement;
    if (this.root.contains(field) && field.matches('input, textarea, select')) field.scrollIntoView({block:'nearest'});
  }

  toggleProjectSettings() {
    if (this.focusPage === 'project') {
      if (this.layout?.expanded && !this.mobileMedia?.matches) this.setTimelineExpanded(true);
      else this.backToViewer();
      return;
    }
    this.openFocus('project');
  }

  openFocus(page, {link = true, refreshCast = true, moveFocus = true, returnTo = null} = {}) {
    const referenceSection = page === 'prepare' || page === 'pictures' || page === 'refmods' ? page : null;
    if (referenceSection) page = 'assets';
    if (!FOCUS.includes(page)) return;
    this.closeToolsMenu?.();
    this.closeAssistantsMenu?.();
    this.transport?.closeTimecodeInput?.();
    this.closeStageOverlays({restoreFocus: false});
    const active = typeof document !== 'undefined' ? document.activeElement : null;
    if (!this.focusPage || returnTo || (active && !this.focus?.contains?.(active))) {
      this._focusReturnEl = captureFocusOrigin(returnTo, active) ?? this._focusReturnEl ?? null;
    }
    if (page === 'project') this.refreshProjectActions();
    if (page === 'story') this.refreshNativeStory();
    this.focusPage = page;
    if (this.storyboardActive) {
      this.storyboardActive = false;
      this.root?.classList?.remove?.('h3cx-storyboard-active');
      this.storyboardView?.setActive?.(false);
    }
    // Flush deferred hidden views (RefMods/Pictures/Cast/Inspector) BEFORE focus page inspects or refreshes them.
    if (this.isTimelineExpanded()) this.applyTimelineExpanded();
    this.libraryPage = page === 'project' ? 'references' : page;
    this.page = page;
    this.focusTitle.textContent = page === 'assets' ? 'References' : page === 'project' ? 'Project settings'
      : page[0].toUpperCase() + page.slice(1);
    if (page === 'assets') {
      if (this.host?.editor?.pictures?.root) this.host.editor.pictures.root.open = true;
      if (this.host?.editor?.refmodsEl) this.host.editor.refmodsEl.open = true;
      this.setReferencesTab(referenceSection ?? this.referencesTab ?? 'prepare');
    }
    if (page === 'cast' && refreshCast) this.host?.editor.cast?.refresh({link});
    if (this.mobileMedia.matches) this.setMobilePage('focus');
    // Below 900 px the Inspector and Slots float over the centre, where this page opens.
    else if (this.narrowMedia.matches) {
      this.setMediaPoolVisible(false, { restoreFocus: false });
      this.setInspectorVisible(false, { restoreFocus: false });
      this.setReferencesVisible(false);
      this.setGenerationHistoryVisible(false, { restoreFocus: false });
    }
    this.renderNavigation();
    if (moveFocus) focusSurface(this.focus, {preferred: this.focusTitle});
  }

  backToViewer({keepExpanded = false, restoreFocus: shouldRestoreFocus = true} = {}) {
    const wasFocus = this.focusPage;
    const wasStoryboard = Boolean(this.storyboardActive);
    this.closeToolsMenu?.();
    this.closeAssistantsMenu?.();
    this.focusPage = null;
    if (this.storyboardActive) {
      this.storyboardActive = false;
      this.root?.classList?.remove?.('h3cx-storyboard-active');
      this.storyboardView?.setActive?.(false);
    }
    this.page = 'box';
    this.libraryPage = 'references';
    if (!keepExpanded && this.layout?.expanded) {
      this.layout.expanded = false;
      this.saveLayout();
    }
    if (this.mobileMedia.matches) this.setMobilePage('viewer');
    this.renderNavigation();
    if (wasStoryboard || this._playerDirty) this.refresh();
    if (wasFocus) {
      const origin = this._focusReturnEl;
      this._focusReturnEl = null;
      if (shouldRestoreFocus) {
        const stopAt = this.root?.hidden ? this.root : null;
        const promotedBtn = this.pageButtons?.[wasFocus];
        const fromHiddenToolsMenu = origin === this.toolsMenuButton && this.toolsMenuWrap?.hidden;
        const fallback = this.mobileMedia?.matches
          ? (this.mobileButtons?.viewer ?? this.root)
          : ((fromHiddenToolsMenu && promotedBtn && !promotedBtn.hidden ? promotedBtn : null)
            ?? this.pageButtons?.viewer
            ?? (this.toolsMenuWrap && !this.toolsMenuWrap.hidden ? this.toolsMenuButton : null)
            ?? this.libraryToggle
            ?? this.root);
        const usableOrigin = fromHiddenToolsMenu ? null : origin;
        if (!restoreFocus(usableOrigin, fallback, {stopAt})) restoreFocus(this.root, null, {stopAt});
      }
    }
  }

  inspect(target) {
    if (!target || !['clip', 'patch', 'audio', 'text', 'overlap'].includes(target.kind)) return;
    if (this._stageBoxOwner) {
      const sameClip = target.kind === 'clip' && this._stageBoxOwner.kind === 'revise'
        && this._stageBoxOwner.boxId === target.box;
      const samePatch = target.kind === 'patch' && this._stageBoxOwner.kind === 'patch'
        && this._stageBoxOwner.boxId === target.boxId && this._stageBoxOwner.patchId === target.patchId;
      if (!sameClip && !samePatch) {
        this.closeStageBoxOverlay();
      }
    }
    if (this.patchInspector?._maskOpen && this.patchInspector?._maskDirty) {
      const samePatch = target.kind === 'patch'
        && this.patchInspector.target?.boxId === target.boxId
        && this.patchInspector.target?.patchId === target.patchId;
      if (!samePatch) {
        this.patchInspector._requestMaskExit?.({type: 'inspect', target});
        return;
      }
    }
    if (target.kind !== 'patch' && this.patchInspector?._maskOpen) {
      this.patchInspector.closeMaskEditor({restoreFocus: false, force: true});
    }
    this.inspectorTarget = target;
    if (target.kind === 'overlap') {
      this._recordChecklistJoinInspected();
    }
    if (this.host?.editor) {
      this.host.editor.inspectedPatchId = target.kind === 'patch' ? target.patchId : null;
    }
    // Right Inspector is hidden beneath full-screen Expanded View; defer passive selections (so dropping onto
    // Expanded audio/text lanes stays in Expanded), and exit Expanded only for patch creation or explicit reveal.
    if (this.isTimelineExpanded?.()) {
      if (target.kind === 'patch' || target.reveal === true) {
        this.setTimelineExpanded(false);
      } else {
        this._inspectorDirty = true;
        return;
      }
    }
    // On mobile Timeline or Storyboard page, tapping a clip selects it without ejecting to the Clip tab.
    if (this.mobileMedia?.matches && (this.mobilePage === 'timeline' || this.mobilePage === 'storyboard') && target.kind === 'clip' && target.reveal !== true) {
      this.refresh();
      return;
    }
    const shouldReveal = target.reveal === true || target.kind !== 'clip';
    if (this.trimmingPointer == null && (shouldReveal || this.inspectorVisible)) this.setInspectorVisible(true);
    this.refresh();
  }

  setPage(page, {link = true} = {}) {
    if (FOCUS.includes(page) || page === 'prepare' || page === 'pictures' || page === 'refmods') return this.openFocus(page, {link});
    if (page === 'timeline') { this.backToViewer(); this.setLibrary('references'); return; }
    this.backToViewer();
    this.inspect({kind: 'clip', box: this.host?.editor.box()?.id ?? null, reveal: true});
    this.host?.editor.cast?.refresh({link});
  }

  renderNavigation() {
    const focused = !!this.focusPage;
    const storyboard = this.isStoryboardActive();
    this.focus.hidden = !focused;
    if (this.storyboardHost) this.storyboardHost.hidden = !storyboard;
    this.player.hidden = focused || storyboard;
    this.syncPaneVisibility();
    this.pages.timeline.hidden = false;
    this.syncCapabilities();
    this.workspaceTabs?.sync(this.focusPage ?? (storyboard ? 'storyboard' : 'viewer'));
    if (this.storyboardTrackBtn) this.storyboardTrackBtn.setAttribute('aria-pressed', String(storyboard));
    if (this.storyQuickButton) this.storyQuickButton.setAttribute('aria-pressed', String(this.focusPage === 'story'));
    if (this.projectButton) this.projectButton.setAttribute('aria-pressed', String(this.focusPage === 'project'));
    for (const name of FOCUS) this.pages[name].hidden = name !== this.focusPage;
    const target = this.inspectorTarget.kind;
    this.pages.box.hidden = target !== 'clip';
    if (this.pages.patch) this.pages.patch.hidden = target !== 'patch';
    this.pages.audio.hidden = target !== 'audio';
    this.pages.text.hidden = target !== 'text';
    this.pages.overlap.hidden=target!=='overlap';
    const editor = this.host?.editor;
    if (editor) editor.inspectedPatchId = target === 'patch' ? this.inspectorTarget.patchId : null;
    this.clipPromptButton.hidden = target === 'clip' || target === 'patch' || !editor?.box();
    this.inspectorTitle.hidden = false;
    this.emptyInspector.hidden = target !== 'clip' || !!editor?.box();
    this.syncStarterCta();
    const patchBoxIdx = target === 'patch'
      ? (editor?.state?.boxes?.findIndex((b) => b.id === this.inspectorTarget.boxId) ?? -1)
      : -1;
    const patchObj = target === 'patch' && patchBoxIdx >= 0
      ? (editor.state.boxes[patchBoxIdx]?.patches?.find((p) => p.id === this.inspectorTarget.patchId) ?? null)
      : null;
    const patchLabel = patchObj?.kind === 'take' ? 'Comp take'
      : patchObj?.kind === 'audio_patch' ? 'Audio patch'
      : patchObj?.kind === 'keyframe_chunk' ? 'Keyframe patch'
      : 'Chunk patch';
    const isBulkSelection = Boolean(editor?.box()) && (editor.selectedIds?.size ?? 0) > 1;
    const bulkLabel = isBulkSelection ? `${editor.selectedIds.size} clips selected` : '';
    setText(this.inspectorTitle, target === 'audio' ? `Audio @${this.inspectorTarget.slot}`
      : target === 'patch' ? (patchBoxIdx >= 0 ? `Clip ${patchBoxIdx + 1} · ${patchLabel}` : patchLabel)
      : target === 'overlap' ? 'Overlap'
      : target === 'text' ? 'Timed text'
      : isBulkSelection ? bulkLabel
      : editor?.box() ? `Clip ${editor.selected + 1}` : 'No clip selected');
    if (target === 'patch' && this.patchInspector && editor) {
      this.patchInspector.show(this.inspectorTarget.boxId, this.inspectorTarget.patchId);
    }
    this.syncSizeMatchNotice();
    setText(this.focusContext, isBulkSelection && target === 'clip'
      ? bulkLabel
      : editor?.box() ? `Selected clip ${editor.selected + 1}` : 'No clip selected');
    this.renderMobile();
    this._syncLivePip?.(this.host?.watch?.() ?? null);
    this.syncStageMaskPreview?.();
  }

  applyMatchTimelineSize(width, height) {
    const ok = Boolean(this.host?.setSize?.(width, height));
    if (ok) {
      this.emptyImportMismatch = null;
      if (this.host?.editor) this.host.editor.lastImportMismatch = null;
      this.syncSizeMatchNotice();
      this.refresh();
    }
    return ok;
  }

  syncSizeMatchNotice() {
    const editor = this.host?.editor;
    const tlSize = this.host?.timelineSize?.() ?? editor?.host?.timelineSize?.() ?? null;
    const locked = (editor?.readOnly?.length ?? 0) > 0;
    const canSet = !locked && typeof this.host?.setSize === 'function';

    // Prominent banner above the Timeline when dropping mismatched-orientation footage onto a previously empty Timeline.
    let banner = this.emptyImportMismatch ?? editor?.lastImportMismatch ?? null;
    if (banner && tlSize) {
      const check = aspectMismatch(banner.clipW, banner.clipH, tlSize[0], tlSize[1]);
      if (!check.orientationDiffers) {
        banner = null;
        this.emptyImportMismatch = null;
        if (editor) editor.lastImportMismatch = null;
      }
    }
    if (this.sizeMatchBanner) {
      this.sizeMatchBanner.hidden = !banner;
      if (banner) {
        const rec = Array.isArray(banner.recommendedSize) && banner.recommendedSize.length === 2
          ? banner.recommendedSize
          : recommendedSize(banner.clipW, banner.clipH);
        const clipOrient = banner.clipW < banner.clipH ? 'portrait' : 'landscape';
        const tlOrient = (tlSize?.[0] ?? banner.tlW) < (tlSize?.[1] ?? banner.tlH) ? 'portrait' : 'landscape';
        const text = el('span', 'h3cx-size-match-text',
          `Imported ${clipOrient} video (${banner.clipW}×${banner.clipH}) into a ${tlOrient} Timeline (${tlSize?.[0] ?? banner.tlW}×${tlSize?.[1] ?? banner.tlH}). Match Timeline size so AI patches and continuations match orientation.`);
        const actions = el('span', 'h3cx-size-match-actions');
        if (rec) {
          const apply = button(`Match Timeline size (${rec[0]}×${rec[1]})`,
            `Set Timeline width to ${rec[0]} and height to ${rec[1]}`,
            () => this.applyMatchTimelineSize(rec[0], rec[1]), 'h3ct-primary');
          apply.disabled = !canSet;
          actions.append(apply);
        }
        const dismiss = button('Dismiss', 'Keep current Timeline size', () => {
          this.emptyImportMismatch = null;
          if (editor) editor.lastImportMismatch = null;
          this.syncSizeMatchNotice();
        });
        actions.append(dismiss);
        this.sizeMatchBanner.replaceChildren(text, actions);
      } else if (this.sizeMatchBanner.firstChild) {
        this.sizeMatchBanner.replaceChildren();
      }
    }

    const renderNotice = (container, box) => {
      if (!container) return;
      if (!box || box.imported !== true || !tlSize) {
        container.hidden = true;
        if (container.firstChild) container.replaceChildren();
        return;
      }
      const status = editor?.statusOf?.(box);
      const clipW = status?.video?.width;
      const clipH = status?.video?.height;
      const check = aspectMismatch(clipW, clipH, tlSize[0], tlSize[1]);
      if (!check.mismatched) {
        container.hidden = true;
        if (container.firstChild) container.replaceChildren();
        return;
      }
      const rec = Array.isArray(status?.recommended_size) && status.recommended_size.length === 2
        ? status.recommended_size
        : recommendedSize(clipW, clipH);
      container.hidden = false;
      const text = el('span', 'h3cx-size-match-text', check.label);
      const items = [text];
      if (rec) {
        const matchBtn = button(`Match Timeline size (${rec[0]}×${rec[1]})`,
          `Set Timeline width to ${rec[0]} and height to ${rec[1]}`,
          () => this.applyMatchTimelineSize(rec[0], rec[1]));
        matchBtn.disabled = !canSet;
        items.push(matchBtn);
      }
      container.replaceChildren(...items);
    };

    renderNotice(this.clipSizeMatchEl, editor?.box?.() ?? null);
    const patchBox = this.inspectorTarget?.kind === 'patch'
      ? (editor?.state?.boxes?.find((b) => b.id === this.inspectorTarget.boxId) ?? null)
      : null;
    renderNotice(this.patchSizeMatchEl, patchBox);
  }

  insertReference(text) {
    const editor = this.host?.editor;
    if (this.inspectorTarget?.kind === 'patch' && this.patchInspector?.insertReference?.(text)) return;
    this.inspect({kind: 'clip', box: editor?.box()?.id ?? null, reveal: true});
    if (editor?.focusClipPrompt()) editor.insert(text);
  }

  setView(view, {autoplay = false} = {}) {
    if (this.host?.pendingRenderStatus) this.host.pendingRenderStatus = null;
    if (this.view === 'compare' && view !== 'compare') {
      this._cancelComparePromotion?.();
    }
    if (view !== 'full') {
      this.pendingFullPlay = false;
      this.pendingRegion = null;
    }
    if (autoplay) {
      this.resumeAt = {time: 0, playing: true};
    }
    this.view = view;
    this._stageMaskLayoutDirty = true;
    if (this.isTimelineExpanded?.()) this.setTimelineExpanded(false);
    else if (this.focusPage || this.mobileMedia?.matches) this.backToViewer();
    this.refresh();
  }

  invalidateSequencePlaylist() {
    this._sequencePlaylistCache = null;
  }

  getPlaybackResolution() {
    return normalizePlaybackResolution(this.layout?.playbackResolution);
  }

  setPlaybackResolution(resolution) {
    const next = normalizePlaybackResolution(resolution);
    const current = this.getPlaybackResolution();
    if (this.layout) {
      this.layout.playbackResolution = next;
    } else {
      this.layout = { playbackResolution: next };
    }
    if (next === current) {
      if (this.sequencePlayer) this.sequencePlayer.playbackResolution = next;
      return next;
    }
    this.saveLayout();
    this.invalidateSequencePlaylist();
    if (this.sequencePlayer) {
      this.sequencePlayer.playbackResolution = next;
    }
    if (this._isSequenceMounted() && this.sequencePlayer) {
      const playlist = this.currentSequencePlaylist();
      if (playlist && playlist.segments.length > 0) {
        this.showSequence(playlist);
      }
    }
    return next;
  }

  _sequenceViewUrl(file, resolution = this.getPlaybackResolution()) {
    const mode = normalizePlaybackResolution(resolution);
    if (mode !== 'full') {
      const proxyUrl = this._proxyViewUrl(file, mode);
      if (proxyUrl) return proxyUrl;
    }
    return this.host?.viewUrl?.(file) ?? this._defaultViewUrl(file);
  }

  currentSequencePlaylist() {
    const host = this.host ?? null;
    const editor = host?.editor ?? null;
    const state = editor?.state ?? null;
    const status = editor?.status && editor.status.ok !== false ? editor.status : null;
    const canCache = state == null || typeof editor?.editRevision === 'number';
    const stateVersion = typeof editor?.editRevision === 'number' ? editor.editRevision : null;
    const viewUrl = host?.viewUrl ?? null;
    const playbackResolution = this.getPlaybackResolution();
    if (canCache) {
      const cache = this._sequencePlaylistCache;
      if (
        cache
        && cache.host === host
        && cache.editor === editor
        && cache.state === state
        && cache.stateVersion === stateVersion
        && cache.status === status
        && cache.viewUrl === viewUrl
        && cache.playbackResolution === playbackResolution
      ) {
        return cache.playlist;
      }
    }
    const toFullUrl = (file) => this.host?.viewUrl?.(file) ?? this._defaultViewUrl(file);
    const playlist = buildSequencePlaylist(
      state,
      status,
      (file) => this._sequenceViewUrl(file, playbackResolution),
      { fullViewUrl: toFullUrl },
    );
    if (canCache) {
      this._sequencePlaylistCache = {
        host,
        editor,
        state,
        stateVersion,
        status,
        viewUrl,
        playbackResolution,
        playlist,
      };
    } else {
      this._sequencePlaylistCache = null;
    }
    return playlist;
  }

  hasSequencePlayable() {
    const editor = this.host?.editor;
    const status = editor?.status && editor.status.ok !== false ? editor.status : null;
    return hasPlayableSequence(editor?.state ?? null, status);
  }

  _resolveDeliveryToast(status) {
    const dv = status?.delivery_video ?? null;
    if (!dv) {
      this._deliveryWasBuilding = false;
      this._deliveryBuildBaseFileSig = '';
      this._lastDeliveryFileSig = '';
      this._lastDeliverySig = '';
      this._deliveryCompletedSig = '';
      return null;
    }
    const sig = deliveryVideoSignature(dv);
    const fileSig = deliveryFileSignature(dv);
    if (dv.building) {
      if (!this._deliveryWasBuilding) {
        this._deliveryBuildBaseFileSig = fileSig || this._lastDeliveryFileSig || '';
      } else if (!this._deliveryBuildBaseFileSig && fileSig) {
        this._deliveryBuildBaseFileSig = fileSig;
      }
      this._deliveryWasBuilding = true;
      this._lastDeliverySig = sig;
      if (fileSig) this._lastDeliveryFileSig = fileSig;
      this._deliveryCompletedSig = '';
      this._dismissedDeliverySig = '';
      return {
        state: 'building',
        signature: sig,
        message: 'Encoding delivery video…',
        downloadUrl: '',
        downloadName: '',
      };
    }
    if (dv.error) {
      this._deliveryWasBuilding = false;
      this._deliveryBuildBaseFileSig = '';
      this._deliveryCompletedSig = '';
      if (fileSig) this._lastDeliveryFileSig = fileSig;
      if (sig !== this._lastDeliverySig) {
        if (this._dismissedDeliverySig && this._dismissedDeliverySig !== sig) {
          this._dismissedDeliverySig = '';
        }
        this._lastDeliverySig = sig;
      }
      return {
        state: 'error',
        signature: sig,
        message: formatUserError(dv.error, 'Delivery export failed.'),
        downloadUrl: '',
        downloadName: '',
      };
    }
    if (dv.file) {
      if (this._deliveryWasBuilding) {
        if (this._deliveryBuildBaseFileSig && fileSig === this._deliveryBuildBaseFileSig) {
          return null;
        }
        this._deliveryWasBuilding = false;
        this._deliveryBuildBaseFileSig = '';
        this._deliveryCompletedSig = sig;
        if (this._dismissedDeliverySig && this._dismissedDeliverySig !== sig) {
          this._dismissedDeliverySig = '';
        }
      } else if (this._deliveryCompletedSig && this._deliveryCompletedSig !== sig) {
        this._deliveryCompletedSig = '';
      }
      this._lastDeliverySig = sig;
      this._lastDeliveryFileSig = fileSig;
      if (this._deliveryCompletedSig === sig) {
        const downloadUrl = this.host?.viewUrl?.(dv.file) ?? '';
        const downloadName = dv.file.filename || '';
        return {
          state: 'completed',
          signature: sig,
          message: 'Delivery export ready.',
          downloadUrl,
          downloadName,
        };
      }
      return null;
    }
    this._deliveryWasBuilding = false;
    this._deliveryBuildBaseFileSig = '';
    this._lastDeliveryFileSig = '';
    this._lastDeliverySig = sig;
    this._deliveryCompletedSig = '';
    return null;
  }

  _acknowledgeDeliveryToast(delivery) {
    if (!delivery || delivery.state === 'building') return;
    const deliverySig = String(delivery.signature || '');
    if (!deliverySig) return;
    this._dismissedDeliverySig = deliverySig;
    if (this._deliveryCompletedSig === deliverySig) {
      this._deliveryCompletedSig = '';
    }
  }

  _resyncExportToast() {
    if (!this.exportStatus || !this.exportMessage || !this.exportProgress) return;
    const primary = this._lastPrimaryExportToast ?? {building: false, exportError: '', message: ''};
    const delivery = this._resolveDeliveryToast(this.host?.editor?.status ?? null);
    this._syncExportToast({...primary, delivery});
  }

  _syncExportToast({building = false, exportError = '', message = '', delivery = null} = {}) {
    const err = building ? '' : String(exportError || '');
    if (building) {
      this._dismissedExportError = '';
      this._lastExportError = '';
    } else if (err && err !== this._lastExportError) {
      this._dismissedExportError = '';
      this._lastExportError = err;
    } else if (!err) {
      this._lastExportError = '';
    }
    const suppressed = Boolean(!building && err && err === this._dismissedExportError);
    const primaryMessage = suppressed ? '' : message;
    const primaryIsError = Boolean(!building && err && !suppressed);

    let visibleMessage = primaryMessage;
    let showProgress = Boolean(building);
    let isError = primaryIsError;
    let showDismiss = Boolean(!building && err && !suppressed);
    let showReopen = false;
    let downloadUrl = '';
    let downloadName = '';
    let deliveryActive = false;
    this._activeDeliveryToastSig = '';

    if (delivery && this.exportDialog) {
      if (this._exportDialogTab === 'video') {
        this._acknowledgeDeliveryToast(delivery);
      }
    } else if (!primaryMessage && delivery && !this.exportDialog) {
      const deliverySig = String(delivery.signature || '');
      const deliverySuppressed = Boolean(
        delivery.state !== 'building'
        && deliverySig
        && deliverySig === this._dismissedDeliverySig,
      );
      if (!deliverySuppressed) {
        deliveryActive = true;
        this._activeDeliveryToastSig = deliverySig;
        if (delivery.state === 'building') {
          visibleMessage = delivery.message || 'Encoding delivery video…';
          showProgress = true;
          isError = false;
          showReopen = true;
          showDismiss = false;
        } else if (delivery.state === 'completed') {
          visibleMessage = delivery.message || 'Delivery export ready.';
          showProgress = false;
          isError = false;
          showReopen = true;
          showDismiss = true;
          downloadUrl = delivery.downloadUrl || '';
          downloadName = delivery.downloadName || '';
        } else if (delivery.state === 'error') {
          visibleMessage = delivery.message || 'Delivery export failed.';
          showProgress = false;
          isError = true;
          showReopen = true;
          showDismiss = true;
        }
      }
    }

    setText(this.exportMessage, visibleMessage);
    this.exportProgress.hidden = !showProgress;
    this.exportProgress.setAttribute?.('aria-label', deliveryActive && showProgress ? 'Encoding delivery video' : 'Assembling video');
    if (this.exportDownloadLink) {
      if (downloadUrl) {
        this.exportDownloadLink.href = downloadUrl;
        if (downloadName) this.exportDownloadLink.download = downloadName;
        else this.exportDownloadLink.removeAttribute('download');
        this.exportDownloadLink.setAttribute('aria-label', downloadName ? `Download ${downloadName}` : 'Download delivery export');
        this.exportDownloadLink.hidden = false;
      } else {
        this.exportDownloadLink.removeAttribute('href');
        this.exportDownloadLink.removeAttribute('download');
        this.exportDownloadLink.hidden = true;
      }
    }
    if (this.exportReopenBtn) {
      this.exportReopenBtn.hidden = !showReopen;
    }
    if (this.exportDismissBtn) {
      this.exportDismissBtn.hidden = !showDismiss;
      const dismissLabel = isError ? 'Dismiss export error' : 'Dismiss export notice';
      this.exportDismissBtn.title = dismissLabel;
      this.exportDismissBtn.setAttribute('aria-label', dismissLabel);
    }
    this.exportStatus.classList.toggle('is-error', isError);
    this.exportStatus.hidden = !this.exportMessage.textContent;
    if (visibleMessage) {
      const announceKey = `${isError ? 'err' : 'info'}:${visibleMessage}`;
      if (announceKey !== this._lastExportAnnouncement) {
        this._lastExportAnnouncement = announceKey;
        this.announcer?.announce(visibleMessage, {politeness: isError ? 'assertive' : 'polite'});
      }
    } else {
      this._lastExportAnnouncement = '';
    }
    return primaryMessage;
  }

  openFullView() {
    const editor = this.host?.editor;
    if (!editor) return;
    const exportState = videoExport(editor.status);
    const fullUrl = editor.fullLink.hidden ? null : editor.fullLink.getAttribute('href');
    const attached = editor.host?.projectAttached === true;
    if (fullUrl && exportState?.ready !== false) {
      this.setView('full');
      return;
    }
    if (this.hasSequencePlayable()) {
      this.pendingFullPlay = true;
      this.setView('full');
      return;
    }
    if (exportState?.can_build && !attached) {
      this.pendingFullPlay = true;
      this.setView('full');
      this.host.buildVideo?.('draft');
      return;
    }
    if (fullUrl) this.setView('full');
  }

  requestExportMaster() {
    const editor = this.host?.editor;
    if (!editor || editor.host?.projectAttached === true) return;
    const exportState = videoExport(editor.status);
    if (exportState?.mode === 'full') {
      this.host.buildVideo?.('master');
    } else if (exportState?.can_build) {
      this.host.buildVideo?.('draft');
    }
  }

  refreshProgress() {
    if (this.root.hidden || !this.host) return;
    const host = this.host;
    const watch = host.watch();
    const batch = host.batchState?.() ?? null;
    const batchActive = isBatchActive(batch);
    const batchPaused = isBatchPaused(batch);
    const batchPausedError = isBatchPausedOnError(batch);
    const batchWarn = isBatchNotice(batch);
    const managed = host.editor.host.projectAttached === true;
    syncProgressControls(this, host, watch, {batch, batchActive, batchPaused, batchPausedError, batchWarn, managed});
    if (host.stillBatch?.() ?? host.editor?.host?.stillBatch?.()) {
      host.editor?.stillBatch?.render?.();
    }
    if (this.isTimelineExpanded?.()) {
      this._playerDirty = true;
      this._hideStageMaskPreview?.();
      this._syncExpandedLivePreview?.(watch);
      this._syncLivePip?.(watch);
    } else if (this.isStoryboardActive?.()) {
      this._playerDirty = true;
      this._hideStageMaskPreview?.();
      this._syncLivePip?.(watch);
    } else {
      this._playerDirty = false;
      this.refreshPlayer(watch);
      this.syncStageMaskPreview?.();
      this._syncLivePip?.(watch);
    }
  }

  _positionToolsMenu() {
    const menu = this.toolsMenu;
    const trigger = this.toolsMenuButton;
    if (!menu || !trigger || menu.hidden) return;
    const triggerRect = trigger.getBoundingClientRect?.();
    if (!triggerRect) return;
    const rootRect = this.root?.getBoundingClientRect?.() ?? { left: 0, top: 0, width: 0, height: 0 };
    const menuRect = menu.getBoundingClientRect?.();
    const rootW = Number(rootRect.width) || Number(globalThis.window?.innerWidth) || 0;
    const rootH = Number(rootRect.height) || Number(globalThis.window?.innerHeight) || 0;
    const menuW = Math.max(menuRect?.width || 0, menu.offsetWidth || 0, 212);
    const menuH = Math.max(menuRect?.height || 0, menu.offsetHeight || 0, 0);
    const gap = 6;
    const pad = 8;
    let left = triggerRect.left - rootRect.left;
    if (rootW > 0) {
      left = Math.max(pad, Math.min(left, rootW - menuW - pad));
    } else {
      left = Math.max(0, left);
    }
    let top = triggerRect.bottom - rootRect.top + gap;
    if (rootH > 0 && menuH > 0 && top + menuH > rootH - pad) {
      top = Math.max(pad, rootH - menuH - pad);
    } else {
      top = Math.max(0, top);
    }
    menu.style.left = `${Math.round(left)}px`;
    menu.style.top = `${Math.round(top)}px`;
    menu.style.right = 'auto';
  }

  openToolsMenu({ initialFocus = 0 } = {}) {
    if (!this.toolsMenu || !this.toolsMenuButton || this.toolsMenuWrap?.hidden) return;
    this.closeAssistantsMenu?.();
    this._toolsMenuBinding?.destroy?.({ restoreFocus: false });
    this._toolsMenuBinding = null;
    this.toolsMenu.hidden = false;
    this._positionToolsMenu();
    const items = ['story', 'cast', 'assets']
      .map((key) => this.toolsMenuItems?.[key])
      .filter((item) => item && !item.hidden && !item.disabled);
    const resolvedInitial = initialFocus < 0 ? Math.max(0, items.length + initialFocus) : initialFocus;
    this._toolsMenuBinding = bindMenuPopover({
      menu: this.toolsMenu,
      trigger: this.toolsMenuButton,
      items,
      itemRole: 'menuitem',
      label: 'Optional Studio tools',
      initialFocus: resolvedInitial,
      onClose: ({ restoreFocus } = {}) => this.closeToolsMenu({ restoreFocus }),
    });
    if (!this._onToolsMenuOutside) {
      this._onToolsMenuOutside = (event) => {
        const target = event?.target;
        if (target === this.toolsMenuButton || this.toolsMenuWrap?.contains?.(target)
          || target === this.toolsMenu || this.toolsMenu?.contains?.(target)) return;
        this.closeToolsMenu();
      };
      document.addEventListener?.('pointerdown', this._onToolsMenuOutside, true);
    }
    if (!this._onToolsMenuReposition) {
      this._onToolsMenuReposition = () => {
        if (!this.toolsMenu || this.toolsMenu.hidden) return;
        if (this.mobileMedia?.matches || this.toolsMenuWrap?.hidden) {
          this.closeToolsMenu();
          return;
        }
        this._positionToolsMenu();
      };
      this.bar?.addEventListener?.('scroll', this._onToolsMenuReposition, { passive: true });
      globalThis.window?.addEventListener?.('resize', this._onToolsMenuReposition);
    }
  }

  closeToolsMenu({ restoreFocus = false } = {}) {
    if (this._onToolsMenuOutside) {
      document.removeEventListener?.('pointerdown', this._onToolsMenuOutside, true);
      this._onToolsMenuOutside = null;
    }
    if (this._onToolsMenuReposition) {
      this.bar?.removeEventListener?.('scroll', this._onToolsMenuReposition);
      globalThis.window?.removeEventListener?.('resize', this._onToolsMenuReposition);
      this._onToolsMenuReposition = null;
    }
    this._toolsMenuBinding?.destroy?.({ restoreFocus: false });
    this._toolsMenuBinding = null;
    if (this.toolsMenu) this.toolsMenu.hidden = true;
    this.toolsMenuButton?.setAttribute?.('aria-expanded', 'false');
    if (restoreFocus && !this.toolsMenuWrap?.hidden) this.toolsMenuButton?.focus?.();
  }

  toggleToolsMenu() {
    if (this.toolsMenu?.hidden) this.openToolsMenu();
    else this.closeToolsMenu({ restoreFocus: true });
  }

  _buildAssistantsMenu() {
    const ASSISTANT_GROUPS = [
      {
        label: 'Timeline & Cuts',
        items: [
          {
            id: 'rough-cut',
            icon: 'scissors',
            title: 'Rough-Cut Advisor',
            description: 'Analyze pacing, frozen seams & dead air',
            run: () => this.openRoughCutAdvisor({ opener: this.assistantsMenuButton }),
          },
          {
            id: 'cutaway',
            icon: 'layers',
            title: 'Cutaway / B-Roll Assistant',
            description: 'Insert motivated reaction or prop layer',
            run: () => this.openCutawayAssistant(),
          },
        ],
      },
      {
        label: 'Continuity & Seams',
        items: [
          {
            id: 'continuity-sheet',
            icon: 'sections',
            title: 'Continuity Sheet',
            description: 'Contact sheet & storyboard report',
            run: () => this.openContinuitySheet(this.assistantsMenuButton),
          },
          {
            id: 'join-repair',
            icon: 'wand',
            title: 'AI Continuity Doctor',
            description: 'Diagnose & repair clip join',
            run: () => this.openJoinRepair(),
          },
          {
            id: 'seam-inspector',
            icon: 'eye',
            title: 'Seam A/B Frame Inspector',
            description: 'Compare outgoing & incoming seam frames',
            run: () => this.openSeamInspector(),
          },
        ],
      },
      {
        label: 'Audio & Text',
        items: [
          {
            id: 'transcript-panel',
            icon: 'text',
            title: 'Transcript Panel',
            description: 'Timed text & dialogue search',
            run: () => this.openTranscriptPanel(),
          },
          {
            id: 'beat-edit',
            icon: 'audio',
            title: 'Beat-Edit Controls',
            description: 'Snap cuts to detected audio beats',
            run: () => this.openBeatEditControls(),
          },
        ],
      },
      {
        label: 'Snapshots',
        items: [
          {
            id: 'checkpoint-diff',
            icon: 'history',
            title: 'Checkpoint Diff',
            description: 'Compare & cherry-pick saved checkpoints',
            run: () => this.openCheckpointDiff(),
          },
        ],
      },
    ];

    this.assistantsMenuWrap = el('div', 'h3cx-assistants-wrap');
    this.assistantsMenuButton = el('button', 'h3ct-button h3cx-assistants-btn');
    this.assistantsMenuButton.type = 'button';
    this.assistantsMenuButton.title = 'Open workflow assistants menu';
    this.assistantsMenuButton.setAttribute('aria-haspopup', 'menu');
    this.assistantsMenuButton.setAttribute('aria-expanded', 'false');
    this.assistantsMenuButton.setAttribute('aria-controls', 'h3cx-assistants-menu');
    this.assistantsMenuButton.append(icon('sparkles'), el('span', null, 'Assistants'), icon('chevron'));
    this.assistantsMenuButton.addEventListener('click', (event) => {
      event.stopPropagation?.();
      this.toggleAssistantsMenu();
    });
    this.assistantsMenuButton.addEventListener('keydown', (event) => {
      if (event.key === 'ArrowDown') {
        event.preventDefault();
        event.stopPropagation();
        this.openAssistantsMenu({ initialFocus: 0 });
      } else if (event.key === 'ArrowUp') {
        event.preventDefault();
        event.stopPropagation();
        this.openAssistantsMenu({ initialFocus: -1 });
      } else if (event.key === 'Escape' && this.assistantsMenu && !this.assistantsMenu.hidden) {
        event.preventDefault();
        event.stopPropagation();
        this.closeAssistantsMenu({ restoreFocus: true });
      }
    });
    this.assistantsMenuWrap.append(this.assistantsMenuButton);

    this.assistantsMenu = el('div', 'h3cx-assistants-menu');
    this.assistantsMenu.id = 'h3cx-assistants-menu';
    this.assistantsMenu.setAttribute('role', 'menu');
    this.assistantsMenu.setAttribute('aria-label', 'Workflow assistants');
    this.assistantsMenu.hidden = true;
    this.assistantsMenuItems = {};
    this._assistantsMenuDefs = [];

    ASSISTANT_GROUPS.forEach((group, groupIdx) => {
      if (groupIdx > 0) {
        const sep = el('div', 'h3cx-assistants-sep');
        sep.setAttribute('role', 'presentation');
        sep.setAttribute('aria-hidden', 'true');
        this.assistantsMenu.append(sep);
      }
      const heading = el('div', 'h3cx-assistants-group-label', group.label);
      heading.setAttribute('role', 'presentation');
      this.assistantsMenu.append(heading);

      for (const def of group.items) {
        const item = el('button', 'h3ct-button h3cx-assistants-item');
        item.type = 'button';
        item.setAttribute('role', 'menuitem');
        item.dataset.assistant = def.id;
        const iconWrap = el('span', 'h3cx-assistants-item-icon');
        iconWrap.setAttribute('aria-hidden', 'true');
        iconWrap.append(icon(def.icon));
        const meta = el('span', 'h3cx-assistants-item-meta');
        const titleEl = el('span', 'h3cx-assistants-item-title', def.title);
        const descEl = el('span', 'h3cx-assistants-item-desc', def.description);
        const reasonEl = el('span', 'h3cx-assistants-item-reason', '');
        reasonEl.hidden = true;
        meta.append(titleEl, descEl, reasonEl);
        item.append(iconWrap, meta);
        item._descEl = descEl;
        item._reasonEl = reasonEl;
        item._def = def;
        item.addEventListener('click', (event) => {
          event.stopPropagation?.();
          if (item.disabled) return;
          this.closeAssistantsMenu({ restoreFocus: true });
          def.run();
        });
        item.addEventListener('keydown', (event) => {
          if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault?.();
            event.stopPropagation?.();
            if (!item.disabled) item.click();
          }
        });
        this.assistantsMenuItems[def.id] = item;
        this._assistantsMenuDefs.push(def);
        this.assistantsMenu.append(item);
      }
    });

    const footer = el('div', 'h3cx-assistants-footer', 'Also searchable in Command Palette (Ctrl+/)');
    footer.setAttribute('role', 'presentation');
    this.assistantsMenu.append(footer);
  }

  assistantAvailability(id) {
    const editor = this.host?.editor ?? null;
    if (id === 'checkpoint-diff') {
      if (!this.host) return { enabled: false, reason: 'Open a project to compare checkpoints.' };
      return { enabled: true, reason: '' };
    }
    if (!editor) return { enabled: false, reason: 'Open a timeline to use this assistant.' };
    let reason = '';
    if (id === 'rough-cut') reason = editor.roughCutAdvisorDisabledReason?.() ?? (!(editor.state?.boxes?.length > 0) ? 'Add at least one clip to analyze rough-cut pacing.' : '');
    else if (id === 'cutaway') reason = editor.cutawayAssistantDisabledReason?.() ?? '';
    else if (id === 'continuity-sheet') reason = editor.continuitySheetDisabledReason?.() ?? (!(editor.state?.boxes?.length > 0) ? 'Add at least one clip to open the continuity sheet.' : '');
    else if (id === 'join-repair') reason = editor.joinRepairDisabledReason?.() ?? '';
    else if (id === 'seam-inspector') reason = editor.seamInspectorDisabledReason?.() ?? '';
    else if (id === 'transcript-panel') reason = editor.transcriptPanelDisabledReason?.() ?? '';
    else if (id === 'beat-edit') reason = editor.beatEditDisabledReason?.() ?? '';
    return { enabled: !reason, reason };
  }

  openRoughCutAdvisor({ opener = null } = {}) {
    const editor = this.host?.editor;
    if (!editor) return null;
    if (this.focusPage) this.backToViewer({ keepExpanded: Boolean(this.layout?.expanded), restoreFocus: false });
    return editor.openRoughCutAdvisor?.({ opener: opener ?? this.assistantsMenuButton }) ?? null;
  }

  openCutawayAssistant(index) {
    const editor = this.host?.editor;
    if (!editor) return null;
    if (this.focusPage) this.backToViewer({ keepExpanded: Boolean(this.layout?.expanded), restoreFocus: false });
    return editor.openCutawayAssistant?.(index ?? editor.selected) ?? null;
  }

  openContinuitySheet(opener = null) {
    const editor = this.host?.editor;
    if (!editor) return null;
    if (this.focusPage) this.backToViewer({ keepExpanded: Boolean(this.layout?.expanded), restoreFocus: false });
    return editor.openContinuitySheet?.(opener ?? this.assistantsMenuButton) ?? null;
  }

  openJoinRepair() {
    const editor = this.host?.editor;
    if (!editor) return false;
    if (this.focusPage) this.backToViewer({ keepExpanded: false, restoreFocus: false });
    return editor.openJoinRepair?.() ?? false;
  }

  openSeamInspector(opts = {}) {
    const editor = this.host?.editor;
    if (!editor) return null;
    if (this.focusPage) this.backToViewer({ keepExpanded: Boolean(this.layout?.expanded), restoreFocus: false });
    return editor.openSeamInspector?.(opts) ?? null;
  }

  openTranscriptPanel() {
    const editor = this.host?.editor;
    if (!editor) return false;
    if (this.focusPage) this.backToViewer({ keepExpanded: false, restoreFocus: false });
    return editor.openTranscriptPanel?.() ?? false;
  }

  openBeatEditControls() {
    const editor = this.host?.editor;
    if (!editor) return false;
    if (this.focusPage) this.backToViewer({ keepExpanded: false, restoreFocus: false });
    return editor.openBeatEditControls?.() ?? false;
  }

  async openCheckpointDiff({ checkpointId = null } = {}) {
    const host = this.host;
    if (!host) return null;
    const expectedPid = host.projectStore?.projectId ?? null;
    const surfaceError = (err) => {
      const msg = formatUserError(err, 'Could not compare checkpoint. Try again.');
      if (this.projectActionNote) this.projectActionNote.textContent = msg;
      this.showErrorNotice?.(msg);
    };
    try {
      const { openCheckpointDiffModal, pickAndCompareSnapshotFile } = await import('./h3c_checkpoint_diff.mjs?v=2a4085aa00ad');
      if (host !== this.host || (host.projectStore?.projectId ?? null) !== expectedPid) return null;
      let targetId = checkpointId;
      let targetCp = null;
      if (!targetId && expectedPid) {
        let list = Array.isArray(this._lastCheckpoints) ? this._lastCheckpoints : [];
        if (typeof host.projectStore?.loadProject === 'function') {
          list = (await host.projectStore.loadProject(expectedPid, { bind: false }))?.checkpoints ?? [];
          if (host !== this.host || (host.projectStore?.projectId ?? null) !== expectedPid) return null;
          this._lastCheckpoints = list;
        }
        if (list?.length) {
          targetCp = list[0];
          targetId = targetCp.id;
        }
      }
      if (targetId && typeof host.projectStore?.loadCheckpoint === 'function') {
        const loaded = await host.projectStore.loadCheckpoint(targetId);
        if (host !== this.host || (host.projectStore?.projectId ?? null) !== expectedPid) return null;
        if (!loaded) throw new Error('Checkpoint not found.');
        return openCheckpointDiffModal({
          studio: this,
          host,
          snapshotLabel: loaded.name || targetCp?.name || 'Checkpoint',
          snapshotTimeline: loaded.timeline || {},
          snapshotActiveTakes: loaded.active_takes ?? targetCp?.active_takes ?? null,
          snapshotKind: loaded.kind || targetCp?.kind || 'manual',
          checkpointId: targetId,
        });
      }
      pickAndCompareSnapshotFile({
        onLoaded: ({ label, timeline, activeTakes }) => {
          if (host !== this.host || (host.projectStore?.projectId ?? null) !== expectedPid) return;
          openCheckpointDiffModal({
            studio: this,
            host,
            snapshotLabel: label,
            snapshotTimeline: timeline,
            snapshotActiveTakes: activeTakes,
            checkpointId: null,
          });
        },
        onError: (err) => surfaceError(err),
      });
      return true;
    } catch (err) {
      if (host !== this.host || (host.projectStore?.projectId ?? null) !== expectedPid) return null;
      surfaceError(err);
      return null;
    }
  }

  _syncAssistantsMenuItems() {
    for (const def of this._assistantsMenuDefs ?? []) {
      const item = this.assistantsMenuItems?.[def.id];
      if (!item) continue;
      const { enabled, reason } = this.assistantAvailability(def.id);
      item.disabled = !enabled;
      item.setAttribute('aria-disabled', String(!enabled));
      item.title = enabled ? def.description : reason;
      if (item._reasonEl) {
        setText(item._reasonEl, enabled ? '' : reason);
        item._reasonEl.hidden = enabled || !reason;
      }
    }
  }

  _positionAssistantsMenu() {
    const menu = this.assistantsMenu;
    const trigger = this.assistantsMenuButton;
    if (!menu || !trigger || menu.hidden) return;
    const triggerRect = trigger.getBoundingClientRect?.();
    if (!triggerRect) return;
    menu.style.maxHeight = '';
    const rootRect = this.root?.getBoundingClientRect?.() ?? { left: 0, top: 0, width: 0, height: 0 };
    const menuRect = menu.getBoundingClientRect?.();
    const rootW = Number(rootRect.width) || Number(globalThis.window?.innerWidth) || 0;
    const rootH = Number(rootRect.height) || Number(globalThis.window?.innerHeight) || 0;
    const menuW = Math.max(menuRect?.width || 0, menu.offsetWidth || 0, 300);
    const menuH = Math.max(menuRect?.height || 0, menu.offsetHeight || 0, 0);
    const gap = 6;
    const pad = 8;
    let left = triggerRect.left - rootRect.left;
    if (rootW > 0) {
      left = Math.max(pad, Math.min(left, rootW - menuW - pad));
    } else {
      left = Math.max(0, left);
    }
    const belowTop = triggerRect.bottom - rootRect.top + gap;
    const spaceBelow = rootH > 0 ? Math.max(0, rootH - belowTop - pad) : menuH;
    const spaceAbove = Math.max(0, triggerRect.top - rootRect.top - gap - pad);
    let top = belowTop;
    if (rootH > 0 && menuH > 0 && belowTop + menuH > rootH - pad) {
      if (spaceAbove >= spaceBelow && spaceAbove >= 160) {
        const clampedH = Math.min(menuH, Math.floor(spaceAbove));
        if (clampedH < menuH) menu.style.maxHeight = `${clampedH}px`;
        top = Math.max(pad, triggerRect.top - rootRect.top - clampedH - gap);
      } else if (spaceBelow >= 160) {
        menu.style.maxHeight = `${Math.floor(spaceBelow)}px`;
        top = belowTop;
      } else {
        top = Math.max(pad, rootH - menuH - pad);
      }
    } else {
      top = Math.max(0, belowTop);
    }
    menu.style.left = `${Math.round(left)}px`;
    menu.style.top = `${Math.round(top)}px`;
    menu.style.right = 'auto';
  }

  openAssistantsMenu({ initialFocus = 0 } = {}) {
    if (!this.assistantsMenu || !this.assistantsMenuButton) return;
    this.closeToolsMenu?.();
    this._assistantsMenuBinding?.destroy?.({ restoreFocus: false });
    this._assistantsMenuBinding = null;
    this._syncAssistantsMenuItems();
    this.assistantsMenu.hidden = false;
    this._positionAssistantsMenu();
    const items = (this._assistantsMenuDefs ?? [])
      .map((def) => this.assistantsMenuItems?.[def.id])
      .filter((item) => item && !item.hidden);
    const enabledItems = items.filter((item) => !item.disabled);
    const resolvedInitial = initialFocus < 0 ? Math.max(0, enabledItems.length + initialFocus) : initialFocus;
    this._assistantsMenuBinding = bindMenuPopover({
      menu: this.assistantsMenu,
      trigger: this.assistantsMenuButton,
      items,
      itemRole: 'menuitem',
      label: 'Workflow assistants',
      initialFocus: resolvedInitial,
      onClose: ({ restoreFocus } = {}) => this.closeAssistantsMenu({ restoreFocus }),
    });
    if (!this._onAssistantsMenuOutside) {
      this._onAssistantsMenuOutside = (event) => {
        const target = event?.target;
        if (target === this.assistantsMenuButton || this.assistantsMenuWrap?.contains?.(target)
          || target === this.assistantsMenu || this.assistantsMenu?.contains?.(target)) return;
        this.closeAssistantsMenu();
      };
      document.addEventListener?.('pointerdown', this._onAssistantsMenuOutside, true);
    }
    if (!this._onAssistantsMenuReposition) {
      this._onAssistantsMenuReposition = () => {
        if (!this.assistantsMenu || this.assistantsMenu.hidden) return;
        if (this.isTimelineMinimized?.()) {
          this.closeAssistantsMenu();
          return;
        }
        this._positionAssistantsMenu();
      };
      this.trackToolbar?.addEventListener?.('scroll', this._onAssistantsMenuReposition, { passive: true });
      globalThis.window?.addEventListener?.('resize', this._onAssistantsMenuReposition);
    }
  }

  closeAssistantsMenu({ restoreFocus = false } = {}) {
    if (this._onAssistantsMenuOutside) {
      document.removeEventListener?.('pointerdown', this._onAssistantsMenuOutside, true);
      this._onAssistantsMenuOutside = null;
    }
    if (this._onAssistantsMenuReposition) {
      this.trackToolbar?.removeEventListener?.('scroll', this._onAssistantsMenuReposition);
      globalThis.window?.removeEventListener?.('resize', this._onAssistantsMenuReposition);
      this._onAssistantsMenuReposition = null;
    }
    this._assistantsMenuBinding?.destroy?.({ restoreFocus: false });
    this._assistantsMenuBinding = null;
    if (this.assistantsMenu) this.assistantsMenu.hidden = true;
    this.assistantsMenuButton?.setAttribute?.('aria-expanded', 'false');
    if (restoreFocus && this.assistantsMenuButton?.isConnected !== false) this.assistantsMenuButton?.focus?.();
  }

  toggleAssistantsMenu() {
    if (this.assistantsMenu?.hidden) this.openAssistantsMenu();
    else this.closeAssistantsMenu({ restoreFocus: true });
  }

  capabilities() {
    return computeStudioCapabilities(this.host, this.host?.editor?.state ?? null);
  }

  syncCapabilities() {
    if (!this.host) return null;
    const caps = this.capabilities();
    const promoted = {
      story: caps.showStoryTab,
      cast: caps.showCastTab,
      assets: caps.showReferencesTab,
    };
    const toolLabels = {
      story: 'Story',
      cast: 'Cast',
      assets: 'References',
    };
    const menuOpen = Boolean(this.toolsMenu && !this.toolsMenu.hidden);
    let focusedHiddenItem = false;
    let hiddenCount = 0;
    for (const name of ['story', 'cast', 'assets']) {
      const isPromoted = Boolean(promoted[name]);
      if (this.pageButtons?.[name]) this.pageButtons[name].hidden = !isPromoted;
      const item = this.toolsMenuItems?.[name];
      if (item) {
        if (menuOpen && isPromoted && typeof document !== 'undefined' && document.activeElement === item) {
          focusedHiddenItem = true;
        }
        item.hidden = isPromoted;
        const active = this.focusPage === name;
        if (active) item.setAttribute('aria-current', 'page');
        else item.removeAttribute?.('aria-current');
        if (item._badgeEl) setText(item._badgeEl, active ? 'Open' : 'Off');
      }
      if (!isPromoted) hiddenCount += 1;
    }
    const activeUnpromoted = this.focusPage && !promoted[this.focusPage] && toolLabels[this.focusPage]
      ? this.focusPage : null;
    if (this.toolsMenuButton) {
      this.toolsMenuButton.classList?.toggle?.('is-active', Boolean(activeUnpromoted));
      if (activeUnpromoted) this.toolsMenuButton.setAttribute('aria-current', 'page');
      else this.toolsMenuButton.removeAttribute?.('aria-current');
      setText(this.toolsMenuButton, activeUnpromoted ? `+ Tools · ${toolLabels[activeUnpromoted]}` : '+ Tools');
    }
    if (this.toolsMenuWrap) {
      const willHide = hiddenCount === 0;
      const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
      const wasFocusedInside = willHide && Boolean(activeEl) && (
        this.toolsMenuWrap.contains?.(activeEl)
        || activeEl === this.toolsMenu
        || this.toolsMenu?.contains?.(activeEl)
      );
      this.toolsMenuWrap.hidden = willHide;
      if (willHide && this.toolsMenu && !this.toolsMenu.hidden) {
        this.closeToolsMenu();
      }
      if (wasFocusedInside) {
        const promotedActive = this.focusPage && this.pageButtons?.[this.focusPage] && !this.pageButtons[this.focusPage].hidden
          ? this.pageButtons[this.focusPage] : null;
        (promotedActive ?? this.pageButtons?.viewer)?.focus?.();
      } else if (!willHide && focusedHiddenItem) {
        const firstVisibleItem = ['story', 'cast', 'assets']
          .map((key) => this.toolsMenuItems?.[key])
          .find((item) => item && !item.hidden && !item.disabled);
        if (firstVisibleItem) {
          if (!this._toolsMenuBinding?.focusItem?.(firstVisibleItem)) firstVisibleItem.focus?.();
        } else {
          this.toolsMenuButton?.focus?.();
        }
      }
      if (!willHide && this.toolsMenu && !this.toolsMenu.hidden) {
        this._positionToolsMenu();
      }
    }
    if (this.storyQuickButton) {
      this.storyQuickButton.hidden = !caps.showStoryQuickButton;
    }
    if (
      !this._referencesUserToggled
      && !this.mobileMedia?.matches
      && !this.narrowMedia?.matches
      && innerWidth >= 900
      && caps.showReferencesSidebarDefault
      && !this.referencesVisible
    ) {
      this.setReferencesVisible(true, { user: false });
    }
    return caps;
  }

  openExportMenu() {
    if (!this.exportMenu || !this.exportMenuButton || this.exportMenuButton.hidden) return;
    this.exportMenu.hidden = false;
    this.exportMenuButton.setAttribute('aria-expanded', 'true');
    if (!this._onExportMenuOutside) {
      this._onExportMenuOutside = (event) => {
        if (this.exportMenuWrap?.contains?.(event.target)) return;
        this.closeExportMenu();
      };
      document.addEventListener?.('pointerdown', this._onExportMenuOutside, true);
    }
    const firstItem = [this.exportMasterButton, this.continuousExportButton, this.exportDialogButton, this.exportInterchangeButton, this.exportSubtitlesButton]
      .find((item) => item && !item.hidden && !item.disabled);
    firstItem?.focus?.();
  }

  closeExportMenu({restoreFocus = false} = {}) {
    if (this._onExportMenuOutside) {
      document.removeEventListener?.('pointerdown', this._onExportMenuOutside, true);
      this._onExportMenuOutside = null;
    }
    if (this.exportMenu) this.exportMenu.hidden = true;
    this.exportMenuButton?.setAttribute?.('aria-expanded', 'false');
    if (restoreFocus) this.exportMenuButton?.focus?.();
  }

  toggleExportMenu() {
    if (this.exportMenu?.hidden) this.openExportMenu();
    else this.closeExportMenu({restoreFocus: true});
  }

  closeExportConfirmDialog(result = false) {
    const closer = this._closeExportConfirm;
    this._closeExportConfirm = null;
    this.exportConfirmDialog = null;
    if (typeof closer === 'function') closer(Boolean(result));
  }

  openContinuousExportConfirmDialog(msg, preflight = null) {
    this.closeExportConfirmDialog(false);
    const warnings = Array.isArray(preflight?.warnings) ? preflight.warnings : [];
    const leadMessage = warnings.length > 0 || !msg
      ? CONTINUOUS_EXPORT_COPY.warningLead
      : String(msg);
    const handle = createConfirmDialog({
      title: 'Continuous Export Warning',
      message: leadMessage,
      warnings,
      hint: CONTINUOUS_EXPORT_COPY.warningHint,
      confirmLabel: 'Proceed',
      cancelLabel: 'Cancel',
      closeLabel: 'Close modal',
      danger: false,
      container: this.root,
      fallbackFocus: () => this.exportMenuButton ?? this.continuousExportButton ?? this.root,
      onClose: () => {
        if (this.exportConfirmDialog === handle.dialog) {
          this.exportConfirmDialog = null;
          this._closeExportConfirm = null;
        }
      },
    });
    this.exportConfirmDialog = handle.dialog;
    this._closeExportConfirm = handle.close;
    return handle.promise;
  }

  _continuousExportScope() {
    const host = this.host;
    return {
      projectId: host?.projectId ?? host?.projectStore?.projectId ?? null,
      sequence: typeof host?.sequenceName === 'function' ? host.sequenceName() : (host?.sequence ?? null),
    };
  }

  async cancelContinuousExport() {
    const client = this.host?.continuousExportClient ?? null;
    this.closeExportConfirmDialog?.(false);
    if (client) {
      this._continuousExportChecking = false;
      this._continuousExportNotice = null;
      const snap = await (this.host.cancelContinuousExport?.() ?? client.cancel());
      this.refresh();
      return snap;
    }
    this._continuousExportChecking = false;
    this._continuousExportNotice = 'Continuous Export cancelled.';
    if (this.host && 'continuousExportState' in this.host && this.host.continuousExportState?.busy) {
      this.host.continuousExportState = {
        ...this.host.continuousExportState,
        busy: false,
        promptId: null,
        error: null,
      };
    }
    this.refresh();
    return {phase: 'cancelled', busy: false, notice: this._continuousExportNotice};
  }

  async requestContinuousExport() {
    const editor = this.host?.editor;
    if (!editor || editor.host?.projectAttached === true || editor.readOnly?.length) return null;
    const client = this.host?.continuousExportClient ?? null;
    if (client) {
      if (client.busy) return null;
      const started = client.beginChecking(this._continuousExportScope());
      if (!started) return null;
      const {generation, signal} = started;
      this._continuousExportNotice = null;
      try {
        const preflight = await this.host.preflightContinuousExport?.({}, {signal});
        if (!client.isGenerationCurrent(generation)) return {ok: false, cancelled: true};
        if (!preflight?.ok) {
          client.fail(formatUserError(preflight?.error, 'Continuous Export pre-flight check failed.'), generation);
          return preflight ?? null;
        }
        if (!preflight.eligible) {
          client.fail(formatUserError(preflight.reason, 'This sequence is not eligible for Continuous Export.'), generation);
          return preflight;
        }
        let queueOpts = {};
        if (Array.isArray(preflight.warnings) && preflight.warnings.length > 0) {
          const skipped = preflight.warnings.join(', ');
          const msg = CONTINUOUS_EXPORT_COPY.warningConfirm(skipped);
          client.beginConfirming(generation);
          const proceed = typeof this.confirmAction === 'function'
            ? await this.confirmAction(msg, preflight)
            : await this.openContinuousExportConfirmDialog(msg, preflight);
          if (!client.isGenerationCurrent(generation)) return {...preflight, cancelled: true};
          if (!proceed) {
            client.finishCancelled(
              CONTINUOUS_EXPORT_COPY.cancelledNotice(skipped),
              generation,
            );
            return {...preflight, cancelled: true};
          }
          queueOpts = {allow_ignored_edits: true};
        }
        const queued = await this.host.queueContinuousExport?.(queueOpts, {generation});
        if (!client.isGenerationCurrent(generation)) return queued ?? {ok: false, cancelled: true};
        if (queued?.ok === false && !queued.cancelled) {
          client.fail(formatUserError(queued.error, 'Could not queue Continuous Export.'), generation);
        }
        return queued ?? {ok: true, preflight};
      } catch (error) {
        if (error?.name === 'AbortError' || !client.isGenerationCurrent(generation)) {
          return {ok: false, cancelled: true};
        }
        const errMsg = formatUserError(error, CONTINUOUS_EXPORT_COPY.defaultError);
        client.fail(errMsg, generation);
        return {ok: false, error: errMsg};
      }
    }

    if (this._continuousExportChecking || this.host?.continuousExportState?.busy) return null;
    this._continuousExportChecking = true;
    this._continuousExportNotice = 'Checking sequence for Continuous Export…';
    this.refresh();
    try {
      const preflight = await this.host.preflightContinuousExport?.();
      if (!preflight?.ok) {
        this._continuousExportNotice = formatUserError(preflight?.error, 'Continuous Export pre-flight check failed.');
        return preflight ?? null;
      }
      if (!preflight.eligible) {
        this._continuousExportNotice = formatUserError(preflight.reason, 'This sequence is not eligible for Continuous Export.');
        return preflight;
      }
      let queueOpts = {};
      if (Array.isArray(preflight.warnings) && preflight.warnings.length > 0) {
        const skipped = preflight.warnings.join(', ');
        const msg = CONTINUOUS_EXPORT_COPY.warningConfirm(skipped);
        const proceed = typeof this.confirmAction === 'function'
          ? await this.confirmAction(msg, preflight)
          : await this.openContinuousExportConfirmDialog(msg, preflight);
        if (!proceed) {
          this._continuousExportNotice = CONTINUOUS_EXPORT_COPY.cancelledNotice(skipped);
          return { ...preflight, cancelled: true };
        }
        queueOpts = {allow_ignored_edits: true};
      }
      this._continuousExportNotice = CONTINUOUS_EXPORT_COPY.queuedNotice;
      this.refresh();
      const queued = await this.host.queueContinuousExport?.(queueOpts);
      if (queued?.ok === false) {
        this._continuousExportNotice = formatUserError(queued.error, 'Could not queue Continuous Export.');
      }
      return queued ?? { ok: true, preflight };
    } catch (error) {
      this._continuousExportNotice = formatUserError(error, CONTINUOUS_EXPORT_COPY.defaultError);
      return { ok: false, error: this._continuousExportNotice };
    } finally {
      this._continuousExportChecking = false;
      this.refresh();
    }
  }

  closeExportDialog({restoreFocus = true, resyncToast = true} = {}) {
    if (!this.exportDialog) return;
    const dlg = this.exportDialog;
    const focus = this._exportDialogFocus;
    const cleanup = this._exportDialogCleanup;
    if (resyncToast && this._exportDialogTab === 'video') {
      this._acknowledgeDeliveryToast(this._resolveDeliveryToast(this.host?.editor?.status ?? null));
    }
    this.exportDialog = null;
    this._exportDialogTab = null;
    this._exportDialogSync = null;
    this._exportDialogFocus = null;
    this._exportDialogCleanup = null;
    try { cleanup?.(); } catch {}
    try { dlg.close?.(); } catch {}
    dlg.open = false;
    dlg.remove?.();
    if (resyncToast) this._resyncExportToast?.();
    focus?.deactivate?.({restoreFocus: Boolean(restoreFocus)});
  }

  syncExportDialog(status) {
    if (!this.exportDialog || typeof this._exportDialogSync !== 'function') return;
    this._exportDialogSync(status);
  }

  openExportDialog(options = {}) {
    const host = this.host;
    const editor = host?.editor;
    if (!editor || editor.host?.projectAttached === true) return null;
    this.closeExportDialog({resyncToast: false});

    const caps = editor.status?.delivery_capabilities ?? null;
    const defaultProfiles = {
      h264_mp4: {id: 'h264_mp4', label: 'H.264 MP4', container: 'mp4', video_codec: 'H.264', audio_format: 'aac', default_crf: 16, available: true},
      hevc_mp4: {id: 'hevc_mp4', label: 'HEVC MP4', container: 'mp4', video_codec: 'HEVC', audio_format: 'aac', default_crf: 18, available: true},
      prores_422_mov: {id: 'prores_422_mov', label: 'ProRes 422 MOV', container: 'mov', video_codec: 'ProRes 422', audio_format: 'pcm_s24le', default_crf: null, available: true},
      prores_422_hq_mov: {id: 'prores_422_hq_mov', label: 'ProRes 422 HQ MOV', container: 'mov', video_codec: 'ProRes 422 HQ', audio_format: 'pcm_s24le', default_crf: null, available: true},
      dnxhr_mov: {id: 'dnxhr_mov', label: 'DNxHR MOV', container: 'mov', video_codec: 'DNxHR', audio_format: 'pcm_s24le', default_crf: null, available: true},
      ffv1_mkv: {id: 'ffv1_mkv', label: 'FFV1 MKV', container: 'mkv', video_codec: 'FFV1', audio_format: 'flac', default_crf: null, available: true},
    };
    const defaultCodecs = {
      'H.264': {id: 'H.264', label: 'H.264', supports_crf: true, available: true},
      'HEVC': {id: 'HEVC', label: 'HEVC', supports_crf: true, available: true},
      'ProRes 422': {id: 'ProRes 422', label: 'ProRes 422', supports_crf: false, available: true},
      'ProRes 422 HQ': {id: 'ProRes 422 HQ', label: 'ProRes 422 HQ', supports_crf: false, available: true},
      'DNxHR': {id: 'DNxHR', label: 'DNxHR', supports_crf: false, available: true},
      'FFV1': {id: 'FFV1', label: 'FFV1', supports_crf: false, available: true},
    };
    const defaultInterchangeFormats = {
      fcpxml: {id: 'fcpxml', label: 'Final Cut Pro XML (FCPXML 1.11)', extension: '.fcpxml', mime_type: 'application/xml', version: '1.11', available: true},
      edl: {id: 'edl', label: 'CMX 3600 EDL', extension: '.edl', mime_type: 'text/plain', version: 'CMX 3600', available: true},
      otio: {id: 'otio', label: 'OpenTimelineIO (.otio)', extension: '.otio', mime_type: 'application/json', version: 'Timeline.1', available: true, route: 'nle_export'},
      zip: {id: 'zip', label: 'Portable NLE Bundle (.zip)', extension: '.zip', mime_type: 'application/zip', version: 'All-in-One', available: true, route: 'nle_export'},
    };
    const defaultLoudnessPresets = {
      off: {id: 'off', label: 'Off (no normalization)', target_lufs: null},
      streaming_14: {id: 'streaming_14', label: 'Streaming / YouTube (-14 LUFS)', target_lufs: -14},
      podcast_16: {id: 'podcast_16', label: 'Podcast / Mobile (-16 LUFS)', target_lufs: -16},
      broadcast_24: {id: 'broadcast_24', label: 'Broadcast EBU R128 (-24 LUFS)', target_lufs: -24},
    };
    const defaultSubtitleFormats = {
      srt: {id: 'srt', label: 'SubRip (.srt)', extension: '.srt', mime_type: 'application/x-subrip', available: true},
      vtt: {id: 'vtt', label: 'WebVTT (.vtt)', extension: '.vtt', mime_type: 'text/vtt', available: true},
    };
    const defaultAspectPresets = {
      native: {id: 'native', label: 'Native (timeline resolution)', width: null, height: null, aspect_ratio: null},
      vertical_9_16: {id: 'vertical_9_16', label: '9:16 Vertical (1080×1920)', width: 1080, height: 1920, aspect_ratio: '9:16'},
      square_1_1: {id: 'square_1_1', label: '1:1 Square (1080×1080)', width: 1080, height: 1080, aspect_ratio: '1:1'},
      portrait_4_5: {id: 'portrait_4_5', label: '4:5 Portrait (1080×1350)', width: 1080, height: 1350, aspect_ratio: '4:5'},
      landscape_16_9: {id: 'landscape_16_9', label: '16:9 Landscape (1920×1080)', width: 1920, height: 1080, aspect_ratio: '16:9'},
    };
    const defaultFramingModes = {
      center_crop: {id: 'center_crop', label: 'Fill & Crop (uses per-clip pan)'},
      fit_letterbox: {id: 'fit_letterbox', label: 'Fit (Black Letterbox)'},
      fit_blur_bg: {id: 'fit_blur_bg', label: 'Fit (Blurred Background)'},
    };
    const normalizeById = raw => {
      const map = {};
      if (Array.isArray(raw)) {
        for (const item of raw) {
          if (item && typeof item === 'object' && item.id) map[item.id] = item;
        }
      } else if (raw && typeof raw === 'object') {
        for (const [key, item] of Object.entries(raw)) {
          if (item && typeof item === 'object') map[item.id || key] = item;
        }
      }
      return map;
    };
    const parsedProfiles = normalizeById(caps?.profiles);
    const profiles = Object.keys(parsedProfiles).length ? parsedProfiles : defaultProfiles;
    const parsedCodecs = normalizeById(caps?.video_codecs);
    const codecs = Object.keys(parsedCodecs).length ? parsedCodecs : defaultCodecs;
    const parsedInterchangeFormats = normalizeById(caps?.interchange_formats);
    const interchangeFormats = Object.keys(parsedInterchangeFormats).length
      ? {
        ...parsedInterchangeFormats,
        ...(parsedInterchangeFormats.otio ? {} : {otio: defaultInterchangeFormats.otio}),
        ...(parsedInterchangeFormats.zip ? {} : {zip: defaultInterchangeFormats.zip}),
      }
      : defaultInterchangeFormats;
    const parsedLoudnessPresets = normalizeById(caps?.loudness_presets);
    const loudnessPresets = Object.keys(parsedLoudnessPresets).length ? parsedLoudnessPresets : defaultLoudnessPresets;
    const parsedSubtitleFormats = normalizeById(caps?.subtitle_formats);
    const subtitleFormats = Object.keys(parsedSubtitleFormats).length ? parsedSubtitleFormats : defaultSubtitleFormats;
    const parsedAspectPresets = normalizeById(caps?.aspect_presets);
    const aspectPresets = Object.keys(parsedAspectPresets).length ? parsedAspectPresets : defaultAspectPresets;
    const parsedFramingModes = normalizeById(caps?.framing_modes);
    const framingModes = Object.keys(parsedFramingModes).length ? parsedFramingModes : defaultFramingModes;
    const resolveCodecKey = raw => {
      if (!raw) return null;
      if (Object.prototype.hasOwnProperty.call(codecs, raw)) return raw;
      const needle = String(raw).toLowerCase().replace(/[^a-z0-9]/g, '');
      return Object.keys(codecs).find(k => k.toLowerCase().replace(/[^a-z0-9]/g, '') === needle) ?? null;
    };

    const dialog = el('dialog', 'h3cx-export-dialog h3cx-export-modal');
    dialog.setAttribute('data-h3c-surface', '');
    dialog.setAttribute('aria-modal', 'true');
    dialog.setAttribute('aria-labelledby', 'h3cx-export-modal-title');

    const initialTab = options?.focusSection === 'interchange'
      ? 'interchange'
      : options?.focusSection === 'stems'
        ? 'stems'
        : options?.focusSection === 'subtitles'
          ? 'subtitles'
          : 'video';
    const header = el('div', 'h3cx-export-header');
    const heading = el('h2', null, 'Export');
    heading.id = 'h3cx-export-modal-title';
    const closeXBtn = button('×', 'Close export dialog', () => this.closeExportDialog(), 'h3cx-export-close');
    closeXBtn.setAttribute('aria-label', 'Close modal');
    header.append(heading, closeXBtn);

    const tabBar = el('div', 'h3cx-export-tabs');
    const tabMetaByKey = {
      video: {label: 'Video Delivery', activeBadge: 'Encoding', defaultProgress: 'Encoding delivery video'},
      stems: {label: 'Audio Stems', activeBadge: 'Exporting', defaultProgress: 'Exporting lossless audio stems'},
      interchange: {label: 'NLE Interchange', activeBadge: 'Exporting', defaultProgress: 'Exporting NLE timeline interchange'},
      subtitles: {label: 'Subtitles', activeBadge: 'Exporting', defaultProgress: 'Exporting subtitles'},
    };
    const tabButtonsByKey = {};
    const tabIndicatorsByKey = {};
    const makeTabButton = (key, labelText) => {
      const btn = el('button', 'h3cx-export-tab');
      btn.type = 'button';
      btn.dataset.exportTab = key;
      const labelSpan = el('span', 'h3cx-export-tab-label', labelText);
      const indicator = el('span', 'h3cx-export-tab-indicator');
      indicator.setAttribute('data-export-tab-indicator', key);
      indicator.hidden = true;
      const spinner = el('span', 'h3cx-export-tab-spinner');
      spinner.setAttribute('aria-hidden', 'true');
      const indicatorText = el('span', 'h3cx-export-tab-indicator-text', '');
      indicator.append(spinner, indicatorText);
      btn.append(labelSpan, indicator);
      tabButtonsByKey[key] = btn;
      tabIndicatorsByKey[key] = {wrap: indicator, text: indicatorText};
      return btn;
    };
    const videoTabBtn = makeTabButton('video', 'Video Delivery');
    const stemsTabBtn = makeTabButton('stems', 'Audio Stems');
    const interchangeTabBtn = makeTabButton('interchange', 'NLE Interchange');
    const subtitlesTabBtn = makeTabButton('subtitles', 'Subtitles');
    tabBar.append(videoTabBtn, stemsTabBtn, interchangeTabBtn, subtitlesTabBtn);

    const body = el('div', 'h3cx-export-body');

    const makeField = (labelText, control, extraClass = '') => {
      const wrap = el('label', extraClass ? `h3cx-export-field ${extraClass}` : 'h3cx-export-field');
      wrap.append(el('span', null, labelText), control);
      return wrap;
    };
    const addOptions = (select, items) => {
      for (const [val, text, disabled = false] of items) {
        const opt = el('option', null, text);
        opt.value = val;
        if (disabled) opt.disabled = true;
        select.append(opt);
      }
    };

    const resolveTimelineFps = () => {
      for (const candidate of [editor?.fps, editor?.state?.fps, editor?.status?.fps, editor?.status?.delivery_capabilities?.fps]) {
        const n = Number(candidate);
        if (Number.isFinite(n) && n > 0) return n;
      }
      return FPS;
    };
    const timelineFps = resolveTimelineFps();
    const fpsLabel = Number.isInteger(timelineFps) ? String(timelineFps) : timelineFps.toFixed(2).replace(/\.?0+$/, '');

    const resolveMarkedRange = () => {
      const active = editor?.activeRange?.();
      if (active && Number.isFinite(active.inFrame) && Number.isFinite(active.outFrame) && active.outFrame > active.inFrame) {
        return {inFrame: Math.max(0, Math.round(active.inFrame)), outFrame: Math.max(0, Math.round(active.outFrame))};
      }
      const rawIn = editor?.rangeIn;
      const rawOut = editor?.rangeOut;
      if (Number.isFinite(rawIn) && Number.isFinite(rawOut)) {
        const a = Math.max(0, Math.round(Math.min(rawIn, rawOut)));
        const b = Math.max(0, Math.round(Math.max(rawIn, rawOut)));
        if (b > a) return {inFrame: a, outFrame: b};
      }
      return null;
    };
    const markedRange = resolveMarkedRange();
    const resolveBridgeStatus = (id, currentStatus) => {
      if (currentStatus && currentStatus !== editor?.status) {
        if (Array.isArray(currentStatus.bridges)) {
          return currentStatus.bridges.find((entry) => entry && entry.box === id) ?? null;
        }
      }
      const fromEditor = editor?.bridgeStatusOf?.(id);
      if (fromEditor) return fromEditor;
      return Array.isArray(currentStatus?.bridges)
        ? currentStatus.bridges.find((entry) => entry && entry.box === id) ?? null
        : null;
    };
    const isCurrentBridge = (br, entry) => Boolean(
      br && br.bypass !== true && (br.mode ?? 'insert') !== 'replace'
      && entry?.status === 'done' && entry?.edge_stale !== true
      && (entry?.video?.file || entry?.video?.filename),
    );
    const resolveTimelineOutputLayout = (statusOverride = undefined) => {
      const boxes = editor?.state?.boxes;
      if (!Array.isArray(boxes) || !boxes.length) {
        return {trackIndex: null, outSpans: [], totalOutputFrames: 0, effectiveBridges: []};
      }
      const currentStatus = statusOverride !== undefined ? statusOverride : editor?.status;
      const isTrackMode = tracks.enabled(editor.state);
      const rawBridges = Array.isArray(editor.state.bridges) ? editor.state.bridges : [];
      const trackIndex = tracks.buildIndex(editor.state, (_, i) => visibleFrames(editor.state, i));
      const effectiveBridges = rawBridges.filter((br) => {
        if (!isCurrentBridge(br, resolveBridgeStatus(br?.before, currentStatus))) return false;
        if (isTrackMode && (br.mode ?? 'insert') !== 'edit') {
          return !tracks.isBridgeOccluded(editor.state, br.before, trackIndex);
        }
        return true;
      });
      const activeBridgeIds = effectiveBridges.map((br) => br.before);
      const outSpans = tracks.outputSpans(editor.state, trackIndex, activeBridgeIds);
      const totalOutputFrames = outSpans.length
        ? outSpans[outSpans.length - 1].outputEnd
        : Math.max(0, totalFrames(editor.state, trackIndex));
      return {trackIndex, outSpans, totalOutputFrames, effectiveBridges};
    };
    const formatFullOptionLabel = (frames) => (
      frames > 0
        ? `Full timeline (f0–f${frames}, ${frames}f · ${(frames / timelineFps).toFixed(2)}s at ${fpsLabel} fps)`
        : 'Full timeline'
    );
    const initialLayout = resolveTimelineOutputLayout();
    const fullFrames = initialLayout.totalOutputFrames;
    const fullOptionLabel = formatFullOptionLabel(fullFrames);
    const scopeSelect = el('select');
    scopeSelect.setAttribute('data-export-field', 'export_scope');
    if (markedRange) {
      scopeSelect.dataset.rangeIn = String(markedRange.inFrame);
      scopeSelect.dataset.rangeOut = String(markedRange.outFrame);
    }
    const rangeFrames = markedRange ? (markedRange.outFrame - markedRange.inFrame) : 0;
    const rangeOptionLabel = markedRange
      ? `Marked In/Out range (f${markedRange.inFrame}–f${markedRange.outFrame}, ${rangeFrames}f · ${(rangeFrames / timelineFps).toFixed(2)}s at ${fpsLabel} fps)`
      : 'Marked In/Out range (mark I/O first)';
    addOptions(scopeSelect, [
      ['full', fullOptionLabel],
      ['range', rangeOptionLabel, !markedRange],
    ]);
    const fullOptionEl = scopeSelect.children?.[0] ?? null;
    scopeSelect.value = markedRange ? 'range' : 'full';

    const rangeWarning = el('div', 'h3cx-export-warning');
    rangeWarning.setAttribute('role', 'alert');
    rangeWarning.setAttribute('data-export-warning', 'unrendered-range');
    rangeWarning.hidden = true;
    const rangeWarningIcon = el('span', 'h3cx-export-warning-icon', '⚠');
    rangeWarningIcon.setAttribute('aria-hidden', 'true');
    const rangeWarningText = el('span', null, '');
    rangeWarning.append(rangeWarningIcon, rangeWarningText);

    const evaluateExportReadiness = (scope, statusOverride = undefined) => {
      const boxes = editor?.state?.boxes;
      const currentStatus = statusOverride !== undefined ? statusOverride : editor?.status;
      const layout = resolveTimelineOutputLayout(currentStatus);
      if (!currentStatus?.ok) {
        return {
          statusLoaded: false,
          outOfBounds: false,
          totalOutputFrames: layout.totalOutputFrames,
          unrendered: [],
          missing: [],
        };
      }
      if (!Array.isArray(boxes) || !boxes.length) {
        return {
          statusLoaded: true,
          outOfBounds: false,
          totalOutputFrames: 0,
          unrendered: [],
          missing: [],
        };
      }
      const isRangeScope = scope === 'range' && Boolean(markedRange);
      if (isRangeScope && markedRange.outFrame > layout.totalOutputFrames) {
        return {
          statusLoaded: true,
          outOfBounds: true,
          totalOutputFrames: layout.totalOutputFrames,
          unrendered: [],
          missing: [],
        };
      }

      const disabledIds = new Set(boxes.filter((b) => b?.disabled === true).map((b) => b.id));
      let activeIds = null;
      if (isRangeScope) {
        activeIds = new Set();
        const visible = tracks.visibleSpans(editor.state, layout.trackIndex);
        const tlIntervals = [];
        for (const span of layout.outSpans) {
          if (span.bridgeId) continue;
          const lo = Math.max(markedRange.inFrame, span.outputStart);
          const hi = Math.min(markedRange.outFrame, span.outputEnd);
          if (hi <= lo) continue;
          const tlStart = span.start + (lo - span.outputStart);
          const tlEnd = span.start + (hi - span.outputStart);
          tlIntervals.push([tlStart, tlEnd]);
          for (const vs of visible) {
            if (vs.id && !disabledIds.has(vs.id) && vs.start < tlEnd && vs.end > tlStart) {
              activeIds.add(vs.id);
            }
          }
        }
        if (tracks.enabled(editor.state) && Array.isArray(editor.state.overlap_switches) && tlIntervals.length) {
          for (const sw of editor.state.overlap_switches) {
            if (!sw || !Number.isFinite(sw.at)) continue;
            if (disabledIds.has(sw.from) || disabledIds.has(sw.to)) continue;
            const a = layout.trackIndex.placementById.get(sw.from);
            const b = layout.trackIndex.placementById.get(sw.to);
            if (!a || !b) continue;
            const ovStart = Math.max(a.start, b.start);
            const ovEnd = Math.min(a.end, b.end);
            if (ovEnd <= ovStart) continue;
            const fade = Math.max(0, Number(sw.fade) || 0);
            const fadeStart = sw.at - Math.floor(fade / 2);
            const fadeEnd = sw.at + Math.ceil(fade / 2);
            for (const [tlStart, tlEnd] of tlIntervals) {
              if (fade > 0 && fadeStart < tlEnd && fadeEnd > tlStart) {
                if (sw.from && !disabledIds.has(sw.from)) activeIds.add(sw.from);
                if (sw.to && !disabledIds.has(sw.to)) activeIds.add(sw.to);
              }
              if (sw.sound && sw.sound !== 'screen' && !disabledIds.has(sw.sound) && ovStart < tlEnd && ovEnd > tlStart) {
                activeIds.add(sw.sound);
              }
            }
          }
        }
        if (!tracks.enabled(editor.state) && layout.effectiveBridges.length && tlIntervals.length) {
          for (const br of layout.effectiveBridges) {
            if (!br || br.mode !== 'edit' || br.bypass === true) continue;
            const afterIdx = layout.trackIndex.indexById.get(br.before);
            const beforeIdx = afterIdx != null ? tracks.previousIndex(editor.state, afterIdx, true, layout.trackIndex) : null;
            if (afterIdx == null || beforeIdx == null) continue;
            if (boxes[beforeIdx]?.disabled === true || boxes[afterIdx]?.disabled === true) continue;
            const cut = layout.trackIndex.placements[afterIdx]?.start ?? 0;
            const brStatus = resolveBridgeStatus(br.before, currentStatus);
            const leftN = Math.max(0, Number(br.left ?? brStatus?.left) || 0);
            const rightN = Math.max(0, Number(br.right ?? brStatus?.right) || 0);
            for (const [tlStart, tlEnd] of tlIntervals) {
              if (cut - leftN < tlEnd && cut + rightN > tlStart) {
                activeIds.add(boxes[beforeIdx].id);
                activeIds.add(boxes[afterIdx].id);
                break;
              }
            }
          }
        }
      }

      const useOverrideBoxes = Boolean(
        statusOverride && statusOverride !== editor?.status && Array.isArray(statusOverride.boxes),
      );
      const overrideBoxById = useOverrideBoxes
        ? new Map(statusOverride.boxes.filter(Boolean).map((entry) => [entry.id, entry]))
        : null;
      const resolveBoxStatus = (box) => {
        if (useOverrideBoxes) return overrideBoxById.get(box.id) ?? null;
        const fromEditor = editor.statusOf?.(box);
        if (fromEditor !== undefined) return fromEditor;
        return Array.isArray(currentStatus?.boxes)
          ? currentStatus.boxes.find((entry) => entry && entry.id === box.id) ?? null
          : null;
      };

      const hasBoxStatusSource = useOverrideBoxes
        || typeof editor?.statusOf === 'function'
        || Array.isArray(currentStatus?.boxes);
      const unrendered = [];
      const missing = [];
      if (hasBoxStatusSource) {
        for (let i = 0; i < boxes.length; i++) {
          const box = boxes[i];
          if (!box || box.disabled === true) continue;
          if (activeIds && !activeIds.has(box.id)) continue;
          const boxStatus = resolveBoxStatus(box);
          const rendered = boxStatus?.status === 'done'
            || boxStatus?.status === 'outdated'
            || Boolean(boxStatus?.video?.file);
          if (!rendered) {
            if (boxStatus?.status === 'missing') missing.push({index: i + 1, id: box.id});
            else unrendered.push({index: i + 1, id: box.id});
          }
        }
      }
      return {
        statusLoaded: true,
        outOfBounds: false,
        totalOutputFrames: layout.totalOutputFrames,
        unrendered,
        missing,
      };
    };

    const formatClipList = (clips) => {
      if (clips.length === 1) return `Clip ${clips[0].index}`;
      return `Clips ${clips.map(c => c.index).join(', ')}`;
    };

    const profileSelect = el('select');
    profileSelect.setAttribute('data-export-field', 'profile');
    addOptions(profileSelect, Object.entries(profiles).map(([key, p]) => [
      key,
      p.available === false ? `${p.label || key} (unavailable)` : (p.label || key),
      p.available === false,
    ]));

    const containerSelect = el('select');
    containerSelect.setAttribute('data-export-field', 'container');
    addOptions(containerSelect, [['mp4', 'MP4 (.mp4)'], ['mov', 'QuickTime (.mov)'], ['mkv', 'Matroska (.mkv)']]);

    const codecSelect = el('select');
    codecSelect.setAttribute('data-export-field', 'video_codec');
    addOptions(codecSelect, Object.entries(codecs).map(([key, c]) => [
      key,
      c.available === false ? `${c.label || key} (unavailable)` : (c.label || key),
      c.available === false,
    ]));

    const crfInput = Object.assign(el('input'), {type: 'number', min: '0', max: '51', step: '1', value: '16'});
    crfInput.setAttribute('data-export-field', 'crf');
    const crfField = makeField('CRF (lower = higher quality)', crfInput);

    const audioFormatSelect = el('select');
    audioFormatSelect.setAttribute('data-export-field', 'audio_format');
    addOptions(audioFormatSelect, [
      ['aac', 'AAC'],
      ['pcm_s24le', '24-bit PCM (WAV/MOV)'],
      ['pcm_s16le', '16-bit PCM'],
      ['flac', 'FLAC (Lossless)'],
    ]);

    const aspectPresetSelect = el('select');
    aspectPresetSelect.setAttribute('data-export-field', 'aspect_preset');
    addOptions(aspectPresetSelect, Object.entries(aspectPresets).map(([key, item]) => [
      key,
      item.label || key,
      false,
    ]));
    const guideToAspectPreset = {
      '9:16': 'vertical_9_16',
      '1:1': 'square_1_1',
      '4:5': 'portrait_4_5',
    };
    const aspectPresetToGuide = {
      vertical_9_16: '9:16',
      square_1_1: '1:1',
      portrait_4_5: '4:5',
    };
    const currentGuide = this._activeViewportOwner?.()?.viewerGuide ?? this.layout?.viewerGuide ?? 'off';
    const initialAspectPreset = guideToAspectPreset[currentGuide] && Object.prototype.hasOwnProperty.call(aspectPresets, guideToAspectPreset[currentGuide])
      ? guideToAspectPreset[currentGuide]
      : (Object.prototype.hasOwnProperty.call(aspectPresets, 'native') ? 'native' : (Object.keys(aspectPresets)[0] || 'native'));
    aspectPresetSelect.value = initialAspectPreset;

    const framingModeSelect = el('select');
    framingModeSelect.setAttribute('data-export-field', 'framing_mode');
    addOptions(framingModeSelect, Object.entries(framingModes).map(([key, item]) => [
      key,
      item.label || key,
      false,
    ]));
    framingModeSelect.value = Object.prototype.hasOwnProperty.call(framingModes, 'center_crop')
      ? 'center_crop'
      : (Object.keys(framingModes)[0] || 'center_crop');
    const framingModeField = makeField('Framing mode', framingModeSelect);

    const selectedClipIdx = Number.isInteger(editor?.selected) && editor.selected >= 0 && editor.selected < (editor?.state?.boxes?.length ?? 0)
      ? editor.selected
      : (editor?.state?.boxes?.length ? 0 : -1);
    const activeClip = selectedClipIdx >= 0 ? editor.state.boxes[selectedClipIdx] : null;
    const cropPanInput = Object.assign(el('input'), {
      type: 'range',
      min: '-1',
      max: '1',
      step: '0.05',
      value: String(clipCropX(activeClip)),
    });
    cropPanInput.setAttribute('data-export-field', 'clip_crop_x');
    cropPanInput.setAttribute('aria-label', 'Selected clip horizontal pan anchor');
    const cropPanValue = el('span', 'h3cx-note', `${Math.round(clipCropX(activeClip) * 100)}%`);
    const cropPanWrap = el('div', 'h3cx-export-crop-pan');
    cropPanWrap.append(cropPanInput, cropPanValue);
    const cropPanField = makeField(
      selectedClipIdx >= 0 ? `Clip ${selectedClipIdx + 1} horizontal pan` : 'Clip horizontal pan',
      cropPanWrap,
      'h3cx-export-field-wide',
    );
    let cropPanGestureActive = false;
    let cropPanChanged = false;
    const isCropPanBlocked = () => {
      if (selectedClipIdx < 0 || !editor?.state || editor.readOnly?.length) return true;
      const box = editor.state.boxes?.[selectedClipIdx];
      return Boolean(box && tracks.isBoxOnLockedTrack?.(editor.state, box));
    };
    const syncFramingState = () => {
      const isNative = (aspectPresetSelect.value || 'native') === 'native';
      framingModeSelect.disabled = isNative;
      framingModeField.classList.toggle('is-disabled', isNative);
      const cropActive = !isNative && framingModeSelect.value === 'center_crop' && !isCropPanBlocked();
      cropPanInput.disabled = !cropActive;
      cropPanField.classList.toggle('is-disabled', !cropActive);
      cropPanField.hidden = isNative;
    };
    const syncViewerGuideFromAspect = () => {
      const nextGuide = aspectPresetToGuide[aspectPresetSelect.value];
      const owner = this._activeViewportOwner?.();
      if (nextGuide) {
        if (owner?.setViewerGuide) owner.setViewerGuide(nextGuide);
        else if (this.layout) {
          this.layout.viewerGuide = normalizeViewerGuide(nextGuide);
          this._scheduleSaveLayout?.();
        }
      } else {
        const cur = owner?.viewerGuide ?? this.layout?.viewerGuide ?? 'off';
        if (Object.prototype.hasOwnProperty.call(guideToAspectPreset, cur)) {
          if (owner?.setViewerGuide) owner.setViewerGuide('off');
          else if (this.layout) {
            this.layout.viewerGuide = 'off';
            this._scheduleSaveLayout?.();
          }
        }
      }
    };
    aspectPresetSelect.addEventListener('change', () => {
      syncFramingState();
      syncViewerGuideFromAspect();
    });
    framingModeSelect.addEventListener('change', syncFramingState);
    const guardCropPanEdit = () => {
      if (selectedClipIdx < 0 || !editor?.state || editor.readOnly?.length) return false;
      const box = editor.state.boxes?.[selectedClipIdx];
      if (!box) return false;
      const locked = typeof editor.guardTrackLock === 'function'
        ? !editor.guardTrackLock(selectedClipIdx)
        : Boolean(tracks.isBoxOnLockedTrack?.(editor.state, box));
      if (locked) {
        const currentCrop = clipCropX(box);
        cropPanInput.value = String(currentCrop);
        setText(cropPanValue, `${Math.round(currentCrop * 100)}%`);
        return false;
      }
      return true;
    };
    const flushCropPanCommit = ({clearOverride = false} = {}) => {
      const shouldCommit = cropPanGestureActive && cropPanChanged;
      cropPanGestureActive = false;
      cropPanChanged = false;
      if (shouldCommit) {
        editor.commit?.(true);
        this.host?.undoStep?.();
      }
      if (clearOverride) {
        this.sequencePlayer?.setActiveCropX?.(null);
        const owner = this._activeViewportOwner?.();
        if (owner && owner !== this.sequencePlayer) {
          if (owner.setActiveCropX) owner.setActiveCropX(null);
          else owner.syncViewerLayout?.();
        }
      }
    };
    cropPanInput.addEventListener('input', () => {
      if (!guardCropPanEdit()) return;
      if (!cropPanGestureActive) {
        this.host?.undoStep?.();
        cropPanGestureActive = true;
        cropPanChanged = false;
      }
      const val = Number(cropPanInput.value) || 0;
      const {changed, crop_x: nextCropX} = setClipCropX(editor.state, selectedClipIdx, val);
      if (changed) cropPanChanged = true;
      setText(cropPanValue, `${Math.round(nextCropX * 100)}%`);
      const owner = this._activeViewportOwner?.();
      if (owner?.setActiveCropX) owner.setActiveCropX(nextCropX);
      else owner?.syncViewerLayout?.();
    });
    cropPanInput.addEventListener('change', () => {
      if (!guardCropPanEdit()) {
        flushCropPanCommit({clearOverride: true});
        return;
      }
      if (!cropPanGestureActive) {
        this.host?.undoStep?.();
        cropPanGestureActive = true;
        cropPanChanged = false;
      }
      const val = Number(cropPanInput.value) || 0;
      const {changed, crop_x: nextCropX} = setClipCropX(editor.state, selectedClipIdx, val);
      if (changed) cropPanChanged = true;
      setText(cropPanValue, `${Math.round(nextCropX * 100)}%`);
      flushCropPanCommit({clearOverride: true});
    });
    syncFramingState();

    const routingSelect = el('select');
    routingSelect.setAttribute('data-export-field', 'audio_routing');
    addOptions(routingSelect, [
      ['replace', 'Replace (soundtrack replaces clip audio)'],
      ['mix', 'Mix (blend clip audio + soundtrack)'],
      ['generated_only', 'Generated clip audio only'],
    ]);

    const genGainInput = Object.assign(el('input'), {type: 'number', min: '-48', max: '24', step: '0.5', value: '0'});
    genGainInput.setAttribute('data-export-field', 'generated_gain_db');

    const stGainInput = Object.assign(el('input'), {type: 'number', min: '-48', max: '24', step: '0.5', value: '0'});
    stGainInput.setAttribute('data-export-field', 'soundtrack_gain_db');

    const stemsCheckbox = Object.assign(el('input'), {type: 'checkbox', checked: false});
    stemsCheckbox.setAttribute('data-export-field', 'export_stems');

    const stemFormatSelect = el('select');
    stemFormatSelect.setAttribute('data-export-field', 'stem_format');
    addOptions(stemFormatSelect, [['wav', '24-bit WAV (.wav)'], ['flac', 'FLAC (.flac)']]);

    const loudnessSelect = el('select');
    loudnessSelect.setAttribute('data-export-field', 'loudness_preset');
    addOptions(loudnessSelect, Object.entries(loudnessPresets).map(([key, item]) => [
      key,
      item.label || key,
      false,
    ]));
    loudnessSelect.value = Object.prototype.hasOwnProperty.call(loudnessPresets, 'off')
      ? 'off'
      : (Object.keys(loudnessPresets)[0] || 'off');

    const syncCrfState = () => {
      const key = resolveCodecKey(codecSelect.value);
      const c = key ? codecs[key] : null;
      const disabled = c ? !c.supports_crf : false;
      crfInput.disabled = disabled;
      crfField.classList.toggle('is-disabled', disabled);
    };
    const applyProfile = (key) => {
      const p = profiles[key];
      if (!p) return;
      if (p.container) containerSelect.value = p.container;
      if (p.video_codec) codecSelect.value = resolveCodecKey(p.video_codec) ?? p.video_codec;
      if (p.audio_format) audioFormatSelect.value = p.audio_format;
      const crf = p.default_crf ?? p.crf;
      if (crf != null) crfInput.value = String(crf);
      syncCrfState();
    };
    profileSelect.addEventListener('change', () => applyProfile(profileSelect.value));
    codecSelect.addEventListener('change', syncCrfState);
    const initialProfileKey = profileSelect.value || Object.keys(profiles)[0] || 'h264_mp4';
    if (!profileSelect.value) profileSelect.value = initialProfileKey;
    applyProfile(initialProfileKey);

    const videoPanel = el('div', 'h3cx-export-panel');
    videoPanel.dataset.exportPanel = 'video';
    const scopeField = makeField('Export scope', scopeSelect);
    const videoGrid = el('div', 'h3cx-export-grid');
    videoGrid.append(
      makeField('Delivery preset', profileSelect),
      makeField('Container', containerSelect),
      makeField('Video codec', codecSelect),
      crfField,
      makeField('Aspect ratio', aspectPresetSelect),
      framingModeField,
      cropPanField,
      makeField('Audio format', audioFormatSelect, 'h3cx-export-field-wide'),
    );
    const stemsRow = el('label', 'h3cx-autosave-row');
    stemsRow.append(stemsCheckbox, el('span', null, 'Also export lossless audio stems (uses Audio Stems routing, gains, and format)'));

    const deliveryQueueSection = el('div', 'h3cx-export-queue');
    deliveryQueueSection.setAttribute('data-delivery-queue', 'true');
    const deliveryQueueHead = el('div', 'h3cx-export-queue-head');
    const deliveryQueueTitleWrap = el('div', 'h3cx-export-queue-title-wrap');
    const deliveryQueueTitle = el('h3', 'h3cx-export-queue-title', 'Render Queue');
    const deliveryQueueCount = el('span', 'h3cx-export-queue-count', 'Loading…');
    deliveryQueueTitleWrap.append(deliveryQueueTitle, deliveryQueueCount);
    const deliveryQueueControls = el('div', 'h3cx-export-queue-controls');
    const addToQueueBtn = button('Add to Queue', 'Add the current delivery settings to the server render queue', () => {});
    addToQueueBtn.setAttribute('data-delivery-queue-add', 'true');
    const renderAllBtn = button('Render All', 'Encode all queued delivery jobs sequentially on the server', () => {});
    renderAllBtn.setAttribute('data-delivery-queue-start', 'true');
    deliveryQueueControls.append(addToQueueBtn, renderAllBtn);
    deliveryQueueHead.append(deliveryQueueTitleWrap, deliveryQueueControls);
    const deliveryQueueErrorBanner = el('div', 'h3cx-export-queue-error-banner');
    deliveryQueueErrorBanner.setAttribute('role', 'alert');
    deliveryQueueErrorBanner.setAttribute('data-delivery-queue-error', 'true');
    deliveryQueueErrorBanner.hidden = true;
    const deliveryQueueErrorText = el('span', 'h3cx-export-queue-error-banner-text', '');
    const deliveryQueueRetryPollBtn = button('Retry now', 'Retry refreshing the Render Queue status immediately', () => {});
    deliveryQueueRetryPollBtn.setAttribute('data-delivery-queue-retry-poll', 'true');
    deliveryQueueErrorBanner.append(deliveryQueueErrorText, deliveryQueueRetryPollBtn);
    const deliveryQueueLoading = el('p', 'h3cx-export-queue-loading', 'Loading render queue…');
    deliveryQueueLoading.setAttribute('data-delivery-queue-loading', 'true');
    deliveryQueueLoading.hidden = true;
    const deliveryQueueEmpty = el('p', 'h3cx-export-queue-empty', 'Queue multiple formats, loudness targets, or ranges to encode sequentially.');
    deliveryQueueEmpty.hidden = true;
    const deliveryQueueList = el('ul', 'h3cx-export-queue-list');
    deliveryQueueList.setAttribute('aria-label', 'Delivery render queue');
    deliveryQueueSection.append(deliveryQueueHead, deliveryQueueErrorBanner, deliveryQueueLoading, deliveryQueueEmpty, deliveryQueueList);

    videoPanel.append(scopeField, videoGrid, stemsRow, deliveryQueueSection);

    const stemsPanel = el('div', 'h3cx-export-panel');
    stemsPanel.dataset.exportPanel = 'stems';
    const stemsScopeNote = el('p', 'h3cx-export-scope-note');
    stemsScopeNote.setAttribute('data-export-stems-scope-note', '');
    const audioGrid = el('div', 'h3cx-export-grid');
    audioGrid.append(
      makeField('Audio routing', routingSelect),
      makeField('Stem format', stemFormatSelect),
      makeField('Generated gain (dB)', genGainInput),
      makeField('Soundtrack gain (dB)', stGainInput),
      makeField('Loudness normalization', loudnessSelect, 'h3cx-export-field-wide'),
    );
    const loudnessScopeNote = el(
      'p',
      'h3cx-note',
      'Loudness normalization (ITU-R BS.1770-4, -1.0 dBTP 4x true-peak ceiling) applies to the combined mix stem; individual generated and soundtrack stems remain un-normalized for DAW mixing.',
    );
    stemsPanel.append(stemsScopeNote, audioGrid, loudnessScopeNote);

    const interchangeFormatSelect = el('select');
    interchangeFormatSelect.setAttribute('data-export-field', 'format');
    addOptions(interchangeFormatSelect, Object.entries(interchangeFormats).map(([key, f]) => [
      key,
      f.available === false ? `${f.label || key} (unavailable)` : (f.label || key),
      f.available === false,
    ]));
    const firstAvailableInterchangeKey = Object.entries(interchangeFormats)
      .find(([, f]) => f.available !== false)?.[0]
      || Object.keys(interchangeFormats)[0]
      || 'fcpxml';
    interchangeFormatSelect.value = firstAvailableInterchangeKey;

    const mediaPathModeSelect = el('select');
    mediaPathModeSelect.setAttribute('data-export-field', 'media_path_mode');
    addOptions(mediaPathModeSelect, [
      ['absolute', 'Absolute paths (local NLE)'],
      ['relative', 'Relative paths (portable)'],
    ]);
    mediaPathModeSelect.value = 'absolute';

    const startTcFramesInput = Object.assign(el('input'), {type: 'number', min: '0', step: '1', value: '0'});
    startTcFramesInput.setAttribute('data-export-field', 'start_tc_frames');

    const includeStemsCheckbox = Object.assign(el('input'), {type: 'checkbox', checked: false});
    includeStemsCheckbox.setAttribute('data-export-field', 'include_stems');
    const includeStemsRow = el('label', 'h3cx-autosave-row');
    includeStemsRow.append(includeStemsCheckbox, el('span', null, 'Include lossless audio stems (FCPXML only — uses Audio Stems settings)'));

    const includeNleMediaCheckbox = Object.assign(el('input'), {type: 'checkbox', checked: false});
    includeNleMediaCheckbox.setAttribute('data-export-field', 'include_media');
    const includeNleMediaRow = el('label', 'h3cx-autosave-row');
    includeNleMediaRow.hidden = true;
    includeNleMediaRow.append(includeNleMediaCheckbox, el('span', null, 'Bundle active rendered clip & soundtrack media files inside media/ (ZIP only)'));

    const interchangePanel = el('div', 'h3cx-export-panel');
    interchangePanel.dataset.exportPanel = 'interchange';
    const interchangeScopeNote = el('p', 'h3cx-export-scope-note');
    interchangeScopeNote.setAttribute('data-export-interchange-scope-note', '');
    const interchangeGrid = el('div', 'h3cx-export-grid');
    interchangeGrid.append(
      makeField('Interchange format', interchangeFormatSelect, 'h3cx-export-field-wide'),
      makeField('Media path mode', mediaPathModeSelect),
      makeField('Start timecode (frames)', startTcFramesInput),
    );
    interchangePanel.append(interchangeScopeNote, interchangeGrid, includeStemsRow, includeNleMediaRow);

    const subtitleFormatSelect = el('select');
    subtitleFormatSelect.setAttribute('data-export-field', 'subtitle_format');
    addOptions(subtitleFormatSelect, Object.entries(subtitleFormats).map(([key, f]) => [
      key,
      f.available === false ? `${f.label || key} (unavailable)` : (f.label || key),
      f.available === false,
    ]));
    subtitleFormatSelect.value = Object.keys(subtitleFormats)[0] || 'srt';

    const subtitleSourceSelect = el('select');
    subtitleSourceSelect.setAttribute('data-export-field', 'subtitle_source');
    addOptions(subtitleSourceSelect, [
      ['both', 'Dialogue + Timed text'],
      ['dialogue', 'Dialogue cues only'],
      ['timed_text', 'Timed text only'],
    ]);
    subtitleSourceSelect.value = 'both';

    const subtitleSpeakersCheckbox = Object.assign(el('input'), {type: 'checkbox', checked: false});
    subtitleSpeakersCheckbox.setAttribute('data-export-field', 'subtitle_include_speakers');
    const subtitleSpeakersRow = el('label', 'h3cx-autosave-row');
    subtitleSpeakersRow.append(subtitleSpeakersCheckbox, el('span', null, 'Include speaker labels on dialogue cues'));

    const exportSubtitlesCheckbox = Object.assign(el('input'), {type: 'checkbox', checked: false});
    exportSubtitlesCheckbox.setAttribute('data-export-field', 'export_subtitles');
    const exportSubtitlesRow = el('label', 'h3cx-autosave-row');
    exportSubtitlesRow.append(exportSubtitlesCheckbox, el('span', null, 'Also export subtitle sidecar alongside video'));

    const burnInAvailable = caps?.caption_burn_in !== false;
    const burnInCaptionsCheckbox = Object.assign(el('input'), {type: 'checkbox', checked: false, disabled: !burnInAvailable});
    burnInCaptionsCheckbox.setAttribute('data-export-field', 'burn_in_captions');
    const burnInCaptionsRow = el('label', 'h3cx-autosave-row');
    burnInCaptionsRow.append(burnInCaptionsCheckbox, el('span', null, 'Burn in open captions onto exported video frames'));
    if (!burnInAvailable) {
      const tip = 'Caption burn-in requires Pillow (PIL) on the ComfyUI server.';
      burnInCaptionsRow.classList.add('is-disabled');
      burnInCaptionsRow.title = tip;
      burnInCaptionsCheckbox.title = tip;
    }

    const subtitleCueNote = el('p', 'h3cx-note h3cx-export-subtitle-note');
    subtitleCueNote.setAttribute('data-export-subtitle-note', '');

    const subtitlesPanel = el('div', 'h3cx-export-panel');
    subtitlesPanel.dataset.exportPanel = 'subtitles';
    const subtitlesScopeNote = el('p', 'h3cx-export-scope-note');
    subtitlesScopeNote.setAttribute('data-export-subtitle-scope-note', '');
    const syncScopeNotes = () => {
      const scopeSummary = scopeSelect.value === 'range' && markedRange
        ? `Active export scope (set on Video Delivery): Marked In/Out range (f${markedRange.inFrame}–f${markedRange.outFrame}) — switch to Video Delivery to export the full timeline.`
        : 'Active export scope: Full timeline.';
      setText(
        stemsScopeNote,
        `${scopeSummary} Audio routing, gains, and stem format here also apply to Video Delivery and FCPXML stem exports, and loudness normalization applies to Video Delivery and the combined mix stem.`,
      );
      setText(
        interchangeScopeNote,
        `${scopeSummary} NLE interchange exports (FCPXML / EDL) use this scope (including bundled FCPXML audio stems).`,
      );
      setText(
        subtitlesScopeNote,
        `${scopeSummary} Sidecar and caption burn-in options below also apply to Video Delivery exports.`,
      );
    };
    syncScopeNotes();
    const subtitlesGrid = el('div', 'h3cx-export-grid');
    subtitlesGrid.append(
      makeField('Subtitle format', subtitleFormatSelect),
      makeField('Cue source', subtitleSourceSelect),
    );
    subtitlesPanel.append(
      subtitlesScopeNote,
      subtitlesGrid,
      subtitleSpeakersRow,
      exportSubtitlesRow,
      burnInCaptionsRow,
      subtitleCueNote,
    );

    const footer = el('div', 'h3cx-export-foot');
    const progressEl = el('progress', 'h3cx-export-progress');
    progressEl.setAttribute('aria-label', 'Encoding delivery video');
    progressEl.hidden = true;
    const resultsBox = el('div', 'h3cx-export-results');
    const footerRow = el('div', 'h3cx-export-foot-row');
    const statusLine = el('p', 'h3cx-note h3cx-export-status-line');
    statusLine.setAttribute('role', 'status');

    const renderLink = (label, fileObj, fallbackName) => {
      const href = host.viewUrl ? host.viewUrl(fileObj) : null;
      if (!href) return null;
      const a = link('h3cx-export-link', label, `Download ${fallbackName || label}`);
      a.href = href;
      a.download = fileObj?.filename || fallbackName || '';
      return a;
    };

    let activeTab = initialTab;
    const tabState = {
      video: {
        text: '', error: false, links: [], loudness: null,
        busy: false, pending: false, controller: null, progressLabel: tabMetaByKey.video.defaultProgress,
      },
      stems: {
        text: '', error: false, links: [], loudness: null,
        busy: false, pending: false, controller: null, progressLabel: tabMetaByKey.stems.defaultProgress,
      },
      interchange: {
        text: '', error: false, links: [], loudness: null,
        busy: false, pending: false, controller: null, progressLabel: tabMetaByKey.interchange.defaultProgress,
      },
      subtitles: {
        text: '', error: false, links: [], loudness: null,
        busy: false, pending: false, controller: null, progressLabel: tabMetaByKey.subtitles.defaultProgress,
      },
    };
    let detachedDelivery = false;
    let dialogClosed = false;
    const isTabBusy = (key) => Boolean(tabState[key]?.busy || tabState[key]?.pending);
    let readiness = {
      statusLoaded: Boolean(editor?.status?.ok),
      outOfBounds: false,
      totalOutputFrames: fullFrames,
      unrendered: [],
      missing: [],
    };

    const isExportBlocked = () => Boolean(
      readiness.statusLoaded
      && (readiness.outOfBounds || readiness.unrendered.length > 0 || readiness.missing.length > 0),
    );

    const buildReadinessMessages = () => {
      const targetNoun = scopeSelect.value === 'range' && markedRange ? 'this range' : 'the full timeline';
      if (readiness.outOfBounds && markedRange) {
        return {
          warning: `Marked range end (f${markedRange.outFrame}) exceeds timeline length (${readiness.totalOutputFrames} frames). Adjust In/Out markers before exporting this range.`,
          hint: `Adjust In/Out markers within 0–${readiness.totalOutputFrames} frames.`,
          title: `Marked range end (f${markedRange.outFrame}) exceeds timeline length (${readiness.totalOutputFrames} frames)`,
        };
      }
      const hasMissing = readiness.missing.length > 0;
      const hasUnrendered = readiness.unrendered.length > 0;
      if (hasMissing && hasUnrendered) {
        const missLabel = formatClipList(readiness.missing);
        const missVerb = readiness.missing.length === 1 ? 'is' : 'are';
        const unrendLabel = formatClipList(readiness.unrendered);
        const unrendVerb = readiness.unrendered.length === 1 ? 'is' : 'are';
        return {
          warning: `${missLabel} ${missVerb} missing media and ${unrendLabel} ${unrendVerb} not rendered yet. Relink ${missLabel} and render ${unrendLabel} before exporting ${targetNoun}.`,
          hint: `Relink ${missLabel} and render ${unrendLabel} before exporting.`,
          title: `Relink ${missLabel} and render ${unrendLabel} before exporting ${targetNoun}`,
        };
      }
      if (hasMissing) {
        const missLabel = formatClipList(readiness.missing);
        const missVerb = readiness.missing.length === 1 ? 'is' : 'are';
        return {
          warning: `${missLabel} ${missVerb} missing media. Relink or re-import ${missLabel} before exporting ${targetNoun}.`,
          hint: `Relink missing media for ${missLabel} before exporting.`,
          title: `Relink or re-import ${missLabel} before exporting ${targetNoun}`,
        };
      }
      if (hasUnrendered) {
        const unrendLabel = formatClipList(readiness.unrendered);
        const unrendVerb = readiness.unrendered.length === 1 ? 'is' : 'are';
        return {
          warning: `${unrendLabel} ${unrendVerb} not rendered yet. Render ${unrendLabel} before exporting ${targetNoun}.`,
          hint: `Ready after rendering ${unrendLabel}.`,
          title: `Render ${unrendLabel} before exporting ${targetNoun}`,
        };
      }
      return {warning: '', hint: '', title: ''};
    };

    const renderLoudnessSummary = (loudness) => {
      if (!loudness || typeof loudness !== 'object') return;
      const note = el('p', 'h3cx-note h3cx-export-loudness');
      if (loudness.applied && Number.isFinite(Number(loudness.output_lufs))) {
        const outStr = `${Number(loudness.output_lufs).toFixed(1)} LUFS`;
        const inStr = Number.isFinite(Number(loudness.input_lufs))
          ? `${Number(loudness.input_lufs).toFixed(1)} LUFS`
          : 'n/a';
        const gainVal = Number(loudness.gain_db);
        const gainStr = Number.isFinite(gainVal)
          ? `${gainVal >= 0 ? '+' : ''}${gainVal.toFixed(1)} dB`
          : '0.0 dB';
        const peakPart = Number.isFinite(Number(loudness.peak_dbfs))
          ? `, peak ${Number(loudness.peak_dbfs).toFixed(1)} dBFS`
          : '';
        note.textContent = `Loudness: ${outStr} (input ${inStr}, ${gainStr}${peakPart})`;
      } else if (loudness.applied === false) {
        const tgt = Number.isFinite(Number(loudness.target_lufs))
          ? `${Number(loudness.target_lufs).toFixed(1)} LUFS`
          : 'target';
        note.textContent = `Loudness: ${tgt} skipped (silent / below -70 LUFS gate, 0.0 dB)`;
      } else {
        return;
      }
      resultsBox.append(note);
    };

    const backgroundStatusHint = () => {
      const runningTabs = Object.keys(tabState).filter((key) => key !== activeTab && isTabBusy(key));
      if (!runningTabs.length) return '';
      const activeLabel = tabMetaByKey[activeTab]?.label || 'Export';
      if (runningTabs.includes('video')) {
        return `Video Delivery encoding in background. ${activeLabel} ready.`;
      }
      const names = runningTabs.map((key) => tabMetaByKey[key]?.label || key).join(', ');
      return `${names} exporting in background. ${activeLabel} ready.`;
    };

    let lastRenderedResultsKey = null;
    const resultsRenderKey = (tabKey, links, loudness) => {
      const linkSig = (links || []).map((item) => {
        const f = item?.fileObj;
        return `${item?.label ?? ''}|${item?.fallbackName ?? ''}|${f?.filename ?? ''}|${f?.subfolder ?? ''}|${f?.type ?? ''}`;
      }).join('\n');
      const loudSig = loudness && typeof loudness === 'object'
        ? `${loudness.applied}|${loudness.output_lufs ?? ''}|${loudness.input_lufs ?? ''}|${loudness.gain_db ?? ''}|${loudness.peak_dbfs ?? ''}|${loudness.target_lufs ?? ''}`
        : '';
      return `${tabKey}\0${linkSig}\0${loudSig}`;
    };

    const renderFooterForActiveTab = () => {
      const state = tabState[activeTab] || {text: '', error: false, links: [], loudness: null};
      let displayText = state.text;
      let displayError = state.error;
      if ((activeTab === 'video' || activeTab === 'stems' || activeTab === 'interchange') && !displayText) {
        if (!readiness.statusLoaded) {
          displayText = 'Waiting for timeline status…';
          displayError = false;
        } else if (isExportBlocked()) {
          displayText = buildReadinessMessages().hint;
          displayError = false;
        } else if (activeTab === 'video' && queueRunning) {
          displayText = 'Render Queue is encoding. Export video will re-enable when active queue jobs finish.';
          displayError = false;
        }
      }
      if (!displayText) {
        const bgHint = backgroundStatusHint();
        if (bgHint) {
          displayText = bgHint;
          displayError = false;
        }
      }
      setText(statusLine, displayText);
      statusLine.classList.toggle('is-error', Boolean(displayError));
      const nextResultsKey = resultsRenderKey(activeTab, state.links, state.loudness);
      if (nextResultsKey !== lastRenderedResultsKey) {
        lastRenderedResultsKey = nextResultsKey;
        resultsBox.textContent = '';
        for (const item of state.links) {
          const a = renderLink(item.label, item.fileObj, item.fallbackName);
          if (a) resultsBox.append(a);
        }
        renderLoudnessSummary(state.loudness);
      }
    };

    const setTabStatus = (tabKey, text, {error = false, links = undefined, loudness = undefined} = {}) => {
      const state = tabState[tabKey];
      if (!state) return;
      state.text = text;
      state.error = Boolean(error);
      if (links !== undefined) state.links = links;
      if (loudness !== undefined) state.loudness = loudness;
      else if (links !== undefined && links.length === 0) state.loudness = null;
      if (tabKey === activeTab) renderFooterForActiveTab();
    };

    const deliveryLinksFrom = (dv) => {
      const items = [];
      if (dv?.file) {
        items.push({label: `Download ${dv.file.filename}`, fileObj: dv.file, fallbackName: dv.file.filename});
      }
      for (const s of dv?.stems || []) {
        if (s?.view) {
          items.push({label: `Stem (${s.role}): ${s.file}`, fileObj: s.view, fallbackName: s.file});
        }
      }
      for (const sub of dv?.subtitles || []) {
        if (sub?.view) {
          const fmtTag = String(sub.format || 'srt').toUpperCase();
          const name = sub.file || sub.filename;
          items.push({label: `Subtitles (${fmtTag}): ${name}`, fileObj: sub.view, fallbackName: name});
        }
      }
      return items;
    };

    const resolveSubtitleCueCounts = (status) => {
      const fromStatus = status?.subtitle_cues;
      if (fromStatus && typeof fromStatus === 'object') {
        const dialogueCount = Math.max(0, Number(fromStatus.dialogue) || 0);
        const timedTextCount = Math.max(0, Number(fromStatus.timed_text) || 0);
        return {dialogue: dialogueCount, timed_text: timedTextCount, total: dialogueCount + timedTextCount};
      }
      const doc = editor?.state ?? editor?.doc ?? editor?.timeline ?? null;
      if (doc && typeof doc === 'object') {
        const dialogueCount = Array.isArray(doc.dialogue?.cues) ? doc.dialogue.cues.length : 0;
        let timedTextCount = 0;
        if (Array.isArray(doc.text_lanes) && doc.text_lanes.length) {
          for (const lane of doc.text_lanes) {
            if (lane?.attachment?.enabled && Array.isArray(lane.attachment.cues)) {
              timedTextCount += lane.attachment.cues.length;
            }
          }
        } else if (doc.timed_text?.enabled && Array.isArray(doc.timed_text.cues)) {
          timedTextCount = doc.timed_text.cues.length;
        }
        return {dialogue: dialogueCount, timed_text: timedTextCount, total: dialogueCount + timedTextCount};
      }
      return {dialogue: 0, timed_text: 0, total: 0};
    };

    const collectOptions = () => {
      const opts = {
        profile: profileSelect.value,
        container: containerSelect.value,
        video_codec: codecSelect.value,
        audio_format: audioFormatSelect.value,
        audio_routing: routingSelect.value,
        generated_gain_db: Number(genGainInput.value) || 0,
        soundtrack_gain_db: Number(stGainInput.value) || 0,
        loudness_preset: loudnessSelect.value || 'off',
        export_stems: Boolean(stemsCheckbox.checked),
        stem_format: stemFormatSelect.value,
      };
      const aspectVal = aspectPresetSelect.value || 'native';
      if (aspectVal !== 'native') {
        opts.aspect_preset = aspectVal;
        opts.framing_mode = framingModeSelect.value || 'center_crop';
      }
      if (exportSubtitlesCheckbox.checked) {
        opts.export_subtitles = true;
        opts.subtitle_format = subtitleFormatSelect.value;
      }
      if (burnInCaptionsCheckbox.checked) {
        opts.burn_in_captions = true;
      }
      if (exportSubtitlesCheckbox.checked || burnInCaptionsCheckbox.checked) {
        opts.subtitle_source = subtitleSourceSelect.value;
        opts.subtitle_include_speakers = Boolean(subtitleSpeakersCheckbox.checked);
      }
      if (!crfInput.disabled && crfInput.value !== '') {
        opts.crf = Number(crfInput.value);
      }
      if (scopeSelect.value === 'range' && markedRange) {
        opts.in_frame = markedRange.inFrame;
        opts.out_frame = markedRange.outFrame;
      }
      return opts;
    };

    let lastRenderedDeliverySig = '';
    let latestCueCounts = resolveSubtitleCueCounts(editor.status);

    const deliverySignature = deliveryVideoSignature;

    let exportVideoBtn;
    let exportStemsBtn;
    let exportInterchangeBtn;
    let exportSubtitlesBtn;
    let cancelExportBtn;
    let closeBtn;

    const queueController = this._getDeliveryQueueController();
    let queueJobs = [];
    let queueRunning = false;
    let queueLoading = false;
    let queueLoaded = false;
    let queuePollError = '';
    let queueActionBusy = false;
    let queueManualRetrying = false;
    let queuePendingJobActions = new Map();

    const formatQueueProfileLabel = (spec) => {
      if (!spec || typeof spec !== 'object') return 'Video delivery';
      const profId = spec.profile;
      if (profId && profiles[profId]?.label) return profiles[profId].label;
      const codec = spec.video_codec || 'H.264';
      const cont = spec.container ? `.${spec.container}` : '';
      return cont ? `${codec} (${cont})` : codec;
    };

    const formatQueueLoudnessLabel = (spec) => {
      const preset = spec?.loudness_preset || 'off';
      if (preset === 'off' && spec?.loudness_target_lufs == null) return 'Loudness: Off';
      if (loudnessPresets[preset]?.label) return loudnessPresets[preset].label;
      if (spec?.loudness_target_lufs != null) return `Loudness: ${Number(spec.loudness_target_lufs).toFixed(1)} LUFS`;
      return `Loudness: ${preset}`;
    };

    const formatQueueRangeLabel = (spec) => {
      if (spec?.in_frame != null && spec?.out_frame != null) {
        return `Range f${spec.in_frame}–f${spec.out_frame}`;
      }
      return 'Full timeline';
    };

    const formatQueueStateLabel = (state) => ({
      queued: 'Queued',
      running: 'Running',
      succeeded: 'Succeeded',
      failed: 'Failed',
      cancelled: 'Cancelled',
    }[state] || String(state || 'Queued'));

    const updateQueueControlsState = () => {
      const queuedCount = queueJobs.filter((j) => j?.state === 'queued').length;
      const runningCount = queueJobs.filter((j) => j?.state === 'running').length;
      const totalCount = queueJobs.length;
      if (queueLoading && !queueLoaded) {
        setText(deliveryQueueCount, 'Loading…');
      } else if (!queueLoaded && Boolean(queuePollError)) {
        setText(deliveryQueueCount, '—');
      } else {
        setText(
          deliveryQueueCount,
          runningCount > 0
            ? `${runningCount} running · ${queuedCount} queued`
            : (queuedCount > 0 ? `${queuedCount} queued` : String(totalCount)),
        );
      }
      deliveryQueueRetryPollBtn.disabled = queueManualRetrying;
      deliveryQueueRetryPollBtn.setAttribute?.('aria-busy', String(queueManualRetrying));
      setText(deliveryQueueRetryPollBtn, queueManualRetrying ? 'Retrying…' : 'Retry now');
      const exportBlocked = isExportBlocked();
      addToQueueBtn.disabled = queueActionBusy || exportBlocked || typeof host.enqueueDeliveryJob !== 'function';
      renderAllBtn.disabled = (queueLoading && !queueLoaded) || queueActionBusy || queueRunning || queuedCount === 0 || typeof host.startDeliveryQueue !== 'function';
      const cancelButtons = deliveryQueueList.querySelectorAll?.('[data-delivery-queue-cancel]') ?? [];
      for (const btn of cancelButtons) {
        const jid = btn.getAttribute?.('data-delivery-queue-cancel') || '';
        const job = queueJobs.find((j) => String(j?.id ?? '') === jid);
        const pending = queuePendingJobActions.get(jid) === 'cancel';
        btn.disabled = Boolean(job?.cancel_requested || pending);
        btn.setAttribute?.('aria-busy', String(Boolean(pending)));
        setText(btn, (job?.cancel_requested || pending) ? 'Cancelling…' : 'Cancel');
      }
      const retryButtons = deliveryQueueList.querySelectorAll?.('[data-delivery-queue-retry]') ?? [];
      for (const btn of retryButtons) {
        const jid = btn.getAttribute?.('data-delivery-queue-retry') || '';
        const pending = queuePendingJobActions.get(jid) === 'retry';
        btn.disabled = Boolean(pending);
        btn.setAttribute?.('aria-busy', String(Boolean(pending)));
        setText(btn, pending ? 'Retrying…' : 'Retry');
      }
    };

    const renderDeliveryQueue = () => {
      const showInitialLoading = queueLoading && !queueLoaded;
      const showInitialError = !queueLoaded && Boolean(queuePollError);
      deliveryQueueErrorBanner.hidden = !queuePollError;
      setText(deliveryQueueErrorText, queuePollError || '');
      deliveryQueueLoading.hidden = !showInitialLoading;
      deliveryQueueList.textContent = '';
      deliveryQueueEmpty.hidden = showInitialLoading || showInitialError || queueJobs.length > 0;
      if (!showInitialLoading) {
        for (const job of queueJobs) {
          const jobId = String(job.id || '');
          const pendingAction = queuePendingJobActions.get(jobId) || '';
          const li = el('li', 'h3cx-export-queue-item');
          li.setAttribute('data-job-id', jobId);
          li.setAttribute('data-job-state', String(job.state || ''));
          const meta = el('div', 'h3cx-export-queue-meta');
          const primary = el('div', 'h3cx-export-queue-primary');
          const titleSpan = el('span', null, formatQueueProfileLabel(job.delivery_spec));
          const badge = el('span', 'h3cx-export-queue-badge', formatQueueStateLabel(job.state));
          badge.setAttribute('data-state', String(job.state || 'queued'));
          primary.append(titleSpan, badge);
          const detailParts = [];
          const aspectKey = job.delivery_spec?.aspect_preset;
          if (aspectKey && aspectKey !== 'native') {
            const aspectLabel = aspectPresets[aspectKey]?.label || aspectKey;
            const framingKey = job.delivery_spec?.framing_mode;
            const framingSuffix = framingKey && framingKey !== 'center_crop'
              ? ` (${framingModes[framingKey]?.label || framingKey})`
              : '';
            detailParts.push(`${aspectLabel}${framingSuffix}`);
          }
          detailParts.push(
            formatQueueLoudnessLabel(job.delivery_spec),
            formatQueueRangeLabel(job.delivery_spec),
          );
          if (job.delivery_spec?.export_stems) detailParts.push('Stems');
          if (job.delivery_spec?.export_subtitles) detailParts.push('Subtitles');
          const details = el('span', 'h3cx-export-queue-details', detailParts.join(' · '));
          meta.append(primary, details);
          if (job.error) {
            meta.append(el('span', 'h3cx-export-queue-error', formatUserError(job.error, 'Delivery encode failed.')));
          }
          const itemActions = el('div', 'h3cx-export-queue-item-actions');
          if (job.state === 'succeeded' && job.output) {
            const outLinks = deliveryLinksFrom(job.output);
            for (const item of outLinks) {
              const a = renderLink(item.label, item.fileObj, item.fallbackName);
              if (a) {
                a.setAttribute('data-delivery-queue-download', jobId);
                itemActions.append(a);
              }
            }
          }
          if (job.state === 'queued' || job.state === 'running') {
            const isCancelling = Boolean(job.cancel_requested) || pendingAction === 'cancel';
            const cancelJobBtn = button(
              isCancelling ? 'Cancelling…' : 'Cancel',
              job.state === 'running' ? 'Cancel active delivery encode' : 'Remove job from render queue',
              async () => {
                if (cancelJobBtn.disabled || queueController.isJobPending(jobId)) return;
                const res = await queueController.cancelJob(job.id);
                if (dialogClosed || !res) return;
                if (res.ok === false) {
                  setTabStatus('video', res.error, {error: true});
                }
              },
            );
            cancelJobBtn.setAttribute('data-delivery-queue-cancel', jobId);
            cancelJobBtn.setAttribute('aria-busy', String(pendingAction === 'cancel'));
            cancelJobBtn.disabled = isCancelling;
            itemActions.append(cancelJobBtn);
          }
          if (job.state === 'failed' || job.state === 'cancelled') {
            const isRetrying = pendingAction === 'retry';
            const retryJobBtn = button(
              isRetrying ? 'Retrying…' : 'Retry',
              'Re-enqueue and encode this delivery job',
              async () => {
                if (retryJobBtn.disabled || queueController.isJobPending(jobId)) return;
                const res = await queueController.retryJob(job.id);
                if (dialogClosed || !res) return;
                if (res.ok === false) {
                  setTabStatus('video', res.error, {error: true});
                } else {
                  setTabStatus('video', 'Re-queued delivery job.', {error: false});
                }
              },
            );
            retryJobBtn.setAttribute('data-delivery-queue-retry', jobId);
            retryJobBtn.setAttribute('aria-busy', String(isRetrying));
            retryJobBtn.disabled = isRetrying;
            itemActions.append(retryJobBtn);
          }
          li.append(meta, itemActions);
          deliveryQueueList.append(li);
        }
      }
      updateQueueControlsState();
    };

    const applyQueueControllerState = (state) => {
      if (dialogClosed || !state) return;
      const wasRunning = queueRunning;
      queueJobs = Array.isArray(state.jobs) ? state.jobs : [];
      queueRunning = Boolean(state.running);
      queueLoading = Boolean(state.loading);
      queueLoaded = Boolean(state.loaded);
      queuePollError = state.pollError || '';
      queueActionBusy = Boolean(state.globalActionBusy);
      queueManualRetrying = Boolean(state.manualRetrying);
      queuePendingJobActions = state.pendingJobActions instanceof Map ? state.pendingJobActions : new Map();
      if (wasRunning && !queueRunning && tabState.video.text === 'Render Queue started. Encoding queued jobs sequentially…') {
        tabState.video.text = '';
      }
      renderDeliveryQueue();
      if (typeof updateBusyState === 'function') updateBusyState();
    };

    deliveryQueueRetryPollBtn.addEventListener('click', () => {
      if (deliveryQueueRetryPollBtn.disabled) return;
      void queueController.refresh({manual: true});
    });

    addToQueueBtn.addEventListener('click', async () => {
      if (addToQueueBtn.disabled || typeof host.enqueueDeliveryJob !== 'function') return;
      const opts = collectOptions();
      const res = await queueController.enqueue(opts);
      if (dialogClosed || !res) return;
      if (res.ok === false) {
        setTabStatus('video', res.error, {error: true});
        return;
      }
      setTabStatus('video', `Added ${formatQueueProfileLabel(res.added?.[0]?.delivery_spec || opts)} to Render Queue.`, {error: false});
    });

    renderAllBtn.addEventListener('click', async () => {
      if (renderAllBtn.disabled || typeof host.startDeliveryQueue !== 'function') return;
      const res = await queueController.start();
      if (dialogClosed || !res) return;
      if (res.ok === false) {
        setTabStatus('video', res.error, {error: true});
        return;
      }
      setTabStatus('video', 'Render Queue started. Encoding queued jobs sequentially…', {error: false});
    });

    const activePrimaryButton = () => ({
      video: exportVideoBtn,
      stems: exportStemsBtn,
      interchange: exportInterchangeBtn,
      subtitles: exportSubtitlesBtn,
    }[activeTab] ?? null);

    const isSelectedInterchangeAvailable = () => {
      const spec = interchangeFormats[interchangeFormatSelect.value];
      return spec ? spec.available !== false : false;
    };

    const activeSubtitleCueCount = () => {
      const src = subtitleSourceSelect.value;
      if (src === 'dialogue') return latestCueCounts.dialogue;
      if (src === 'timed_text') return latestCueCounts.timed_text;
      return latestCueCounts.total;
    };

    const syncSubtitleState = () => {
      const count = activeSubtitleCueCount();
      const src = subtitleSourceSelect.value;
      if (count <= 0) {
        const msg = src === 'dialogue'
          ? 'No bound dialogue cues available for subtitle export.'
          : src === 'timed_text'
            ? 'No enabled timed text cues available for subtitle export.'
            : 'No dialogue or timed text cues available for subtitle export.';
        setText(subtitleCueNote, msg);
        subtitleCueNote.classList.add('is-warning');
      } else {
        setText(subtitleCueNote, `${count} subtitle cue${count === 1 ? '' : 's'} ready for export.`);
        subtitleCueNote.classList.remove('is-warning');
      }
      updateBusyState();
    };

    const updateBusyState = () => {
      const videoLocked = isTabBusy('video');
      const stemsLocked = isTabBusy('stems');
      const interchangeLocked = isTabBusy('interchange');
      const subtitlesLocked = isTabBusy('subtitles');
      const activeLocked = isTabBusy(activeTab);
      const exportBlocked = isExportBlocked();
      const blockedTitle = exportBlocked ? buildReadinessMessages().title : '';
      const activePrimaryBtn = activePrimaryButton();
      const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
      const cancelWasFocused = Boolean(cancelExportBtn && activeEl === cancelExportBtn);
      const primaryWasFocused = Boolean(activePrimaryBtn && activeEl === activePrimaryBtn);
      if (exportVideoBtn) {
        exportVideoBtn.disabled = videoLocked || exportBlocked || queueRunning;
        exportVideoBtn.setAttribute('aria-busy', String(videoLocked || queueRunning));
        exportVideoBtn.title = exportBlocked
          ? blockedTitle
          : (queueRunning
            ? 'Render Queue is currently encoding. Wait for it to finish or cancel it first.'
            : 'Build and download the selected delivery format');
      }
      updateQueueControlsState();
      if (exportStemsBtn) {
        exportStemsBtn.disabled = stemsLocked || exportBlocked;
        exportStemsBtn.setAttribute('aria-busy', String(stemsLocked));
        exportStemsBtn.title = exportBlocked
          ? blockedTitle
          : 'Export standalone 24-bit WAV or FLAC audio stems';
      }
      if (exportInterchangeBtn) {
        exportInterchangeBtn.disabled = interchangeLocked || exportBlocked || !isSelectedInterchangeAvailable();
        exportInterchangeBtn.setAttribute('aria-busy', String(interchangeLocked));
        exportInterchangeBtn.title = exportBlocked
          ? blockedTitle
          : 'Export editable FCPXML 1.11 or CMX 3600 EDL timeline for NLE round-trip';
      }
      if (exportSubtitlesBtn) {
        exportSubtitlesBtn.disabled = subtitlesLocked || activeSubtitleCueCount() <= 0;
        exportSubtitlesBtn.setAttribute('aria-busy', String(subtitlesLocked));
      }
      if (cancelExportBtn) {
        if (!activeLocked && cancelWasFocused) {
          const fallback = (activePrimaryBtn && !activePrimaryBtn.hidden && !activePrimaryBtn.disabled && activePrimaryBtn)
            || (closeBtn && !closeBtn.hidden && !closeBtn.disabled && closeBtn)
            || dialog;
          fallback?.focus?.();
        }
        cancelExportBtn.hidden = !activeLocked;
        cancelExportBtn.disabled = !activeLocked;
        cancelExportBtn.title = activeTab === 'video' && !tabState.video.busy && tabState.video.pending
          ? 'Stop waiting for background video delivery encode'
          : 'Cancel active export';
        if (activeLocked && primaryWasFocused && !cancelExportBtn.hidden && !cancelExportBtn.disabled) {
          cancelExportBtn.focus?.();
        }
      }
      progressEl.hidden = !activeLocked;
      if (activeLocked) {
        progressEl.setAttribute(
          'aria-label',
          tabState[activeTab]?.progressLabel || tabMetaByKey[activeTab]?.defaultProgress || 'Exporting',
        );
      }
      for (const key of Object.keys(tabState)) {
        const busy = isTabBusy(key);
        const tabBtn = tabButtonsByKey[key];
        const ind = tabIndicatorsByKey[key];
        tabBtn?.classList?.toggle('is-busy', busy);
        if (ind) {
          ind.wrap.hidden = !busy;
          setText(ind.text, busy ? (tabMetaByKey[key]?.activeBadge || 'Exporting') : '');
        }
      }
      renderFooterForActiveTab();
    };

    const syncRangeWarningVisibility = () => {
      const blocked = isExportBlocked();
      const showWarning = blocked && activeTab !== 'subtitles';
      rangeWarning.hidden = !showWarning;
      if (showWarning) {
        setText(rangeWarningText, buildReadinessMessages().warning);
      } else {
        setText(rangeWarningText, '');
      }
    };

    const updateRangeReadiness = (statusOverride = undefined) => {
      readiness = evaluateExportReadiness(scopeSelect.value, statusOverride);
      if (fullOptionEl) {
        setText(fullOptionEl, formatFullOptionLabel(readiness.totalOutputFrames));
      }
      syncScopeNotes();
      syncRangeWarningVisibility();
      updateBusyState();
    };
    scopeSelect.addEventListener('change', () => updateRangeReadiness());
    subtitleSourceSelect.addEventListener('change', syncSubtitleState);

    const syncInterchangeState = () => {
      const fmt = interchangeFormatSelect.value;
      const isBundleOrOtio = fmt === 'otio' || fmt === 'zip';
      const stemsAllowed = fmt === 'fcpxml';
      includeStemsCheckbox.disabled = !stemsAllowed;
      includeStemsRow.classList.toggle('is-disabled', !stemsAllowed);
      includeStemsRow.hidden = isBundleOrOtio;
      includeNleMediaRow.hidden = fmt !== 'zip';
      includeNleMediaCheckbox.disabled = fmt !== 'zip';
      mediaPathModeSelect.disabled = isBundleOrOtio;
      startTcFramesInput.disabled = isBundleOrOtio;
      if (exportInterchangeBtn) {
        const label = fmt === 'otio'
          ? 'Export OpenTimelineIO (.otio)'
          : fmt === 'zip'
            ? 'Export Portable Bundle (.zip)'
            : 'Export FCPXML / EDL';
        setText(exportInterchangeBtn, label);
      }
      updateBusyState();
    };
    interchangeFormatSelect.addEventListener('change', syncInterchangeState);

    const syncFromStatus = (status, {initial = false} = {}) => {
      latestCueCounts = resolveSubtitleCueCounts(status);
      syncSubtitleState();
      if (tabState.video.busy) return;
      updateRangeReadiness(status);
      const dv = status?.delivery_video ?? null;
      const sig = deliverySignature(dv);
      if (dv?.building) {
        lastRenderedDeliverySig = sig;
        if (detachedDelivery) {
          updateBusyState();
          return;
        }
        tabState.video.pending = true;
        tabState.video.progressLabel = 'Encoding delivery video';
        setTabStatus('video', 'Encoding delivery video in background…', {
          error: false,
          links: dv.file ? deliveryLinksFrom(dv) : undefined,
          loudness: dv.file ? (dv.loudness ?? null) : undefined,
        });
        updateBusyState();
        return;
      }
      if (dv?.error) {
        const shouldReport = tabState.video.pending || detachedDelivery || initial || sig !== lastRenderedDeliverySig;
        tabState.video.pending = false;
        detachedDelivery = false;
        if (shouldReport) {
          lastRenderedDeliverySig = sig;
          setTabStatus('video', dv.error, {error: true});
        }
        updateBusyState();
        return;
      }
      if (dv?.file) {
        const shouldRender = tabState.video.pending || detachedDelivery || initial || sig !== lastRenderedDeliverySig;
        tabState.video.pending = false;
        detachedDelivery = false;
        if (shouldRender) {
          lastRenderedDeliverySig = sig;
          setTabStatus('video', 'Delivery export ready.', {
            error: false,
            links: deliveryLinksFrom(dv),
            loudness: dv.loudness ?? null,
          });
        }
        updateBusyState();
        return;
      }
      if (tabState.video.pending || detachedDelivery) {
        if (status?.video_export?.building || status?.full_video_building) {
          updateBusyState();
          return;
        }
        tabState.video.pending = false;
        detachedDelivery = false;
        const err = status?.export_error || status?.video_export?.error || '';
        if (err) {
          setTabStatus('video', err, {error: true});
        } else if (status?.full_video) {
          setTabStatus('video', 'Master MP4 export ready.', {
            error: false,
            links: [{label: `Download ${status.full_video.filename}`, fileObj: status.full_video, fallbackName: status.full_video.filename}],
          });
        }
        updateBusyState();
      }
    };

    let setActiveTab = () => {};

    const startTabRequest = (tabKey, progressLabel) => {
      const state = tabState[tabKey];
      const controller = new AbortController();
      state.controller = controller;
      state.busy = true;
      state.progressLabel = progressLabel;
      return controller;
    };

    exportVideoBtn = button('Export video', 'Build and download the selected delivery format', async () => {
      if (isTabBusy('video') || isExportBlocked() || queueRunning) return;
      if (activeTab !== 'video') setActiveTab('video');
      const opts = collectOptions();
      const state = tabState.video;
      const preBuildFileSig = deliveryFileSignature(editor.status?.delivery_video) || this._lastDeliveryFileSig || '';
      const controller = startTabRequest('video', 'Encoding delivery video');
      setTabStatus('video', 'Starting delivery export…', {error: false, links: []});
      updateBusyState();
      try {
        const res = await host.buildVideo?.('master', opts, {signal: controller.signal});
        if (dialogClosed || state.controller !== controller || controller.signal.aborted) return;
        if (res?.aborted) {
          state.pending = false;
          setTabStatus('video', 'Video delivery request cancelled.', {error: false});
          return;
        }
        if (!res || res.ok === false) {
          state.pending = false;
          setTabStatus('video', formatUserError(res?.error, 'Delivery export failed.'), {error: true});
          return;
        }
        detachedDelivery = false;
        const dv = res.delivery_video;
        if (dv?.building) {
          state.pending = true;
          this._deliveryWasBuilding = true;
          this._deliveryBuildBaseFileSig = deliveryFileSignature(dv) || preBuildFileSig;
          this._deliveryCompletedSig = '';
          this._dismissedDeliverySig = '';
          lastRenderedDeliverySig = deliverySignature(dv);
          setTabStatus('video', 'Encoding delivery video in background…', {
            error: false,
            links: dv.file ? deliveryLinksFrom(dv) : [],
            loudness: dv.file ? (dv.loudness ?? null) : null,
          });
        } else if (dv?.error) {
          state.pending = false;
          const sig = deliverySignature(dv);
          lastRenderedDeliverySig = sig;
          if (activeTab === 'video') {
            this._acknowledgeDeliveryToast({state: 'error', signature: sig});
          }
          setTabStatus('video', formatUserError(dv.error, 'Delivery export failed.'), {error: true});
        } else if (dv?.file) {
          state.pending = false;
          lastRenderedDeliverySig = deliverySignature(dv);
          setTabStatus('video', 'Delivery export ready.', {
            error: false,
            links: deliveryLinksFrom(dv),
            loudness: dv.loudness ?? null,
          });
        } else if (res.full_video) {
          state.pending = false;
          setTabStatus('video', 'Master MP4 export ready.', {
            error: false,
            links: [{label: `Download ${res.full_video.filename}`, fileObj: res.full_video, fallbackName: res.full_video.filename}],
          });
        } else if (res.video_export?.building || res.full_video_building) {
          state.pending = true;
          setTabStatus('video', 'Export started in background.');
        } else {
          state.pending = false;
          setTabStatus('video', 'Export started in background.');
        }
      } catch (error) {
        if (dialogClosed || state.controller !== controller || controller.signal.aborted) return;
        state.pending = false;
        if (error?.name === 'AbortError') {
          setTabStatus('video', 'Video delivery request cancelled.', {error: false});
          return;
        }
        setTabStatus('video', formatUserError(error, 'Delivery export failed.'), {error: true});
      } finally {
        if (!dialogClosed && state.controller === controller) {
          state.controller = null;
          state.busy = false;
          updateBusyState();
        }
      }
    }, 'h3ct-primary');

    exportStemsBtn = button('Export stems only', 'Export standalone 24-bit WAV or FLAC audio stems', async () => {
      if (isTabBusy('stems') || isExportBlocked()) return;
      if (activeTab !== 'stems') setActiveTab('stems');
      const state = tabState.stems;
      const controller = startTabRequest('stems', 'Exporting lossless audio stems');
      setTabStatus('stems', 'Exporting lossless audio stems…', {error: false, links: []});
      updateBusyState();
      try {
        const payload = {
          stem_format: stemFormatSelect.value,
          audio_routing: routingSelect.value,
          generated_gain_db: Number(genGainInput.value) || 0,
          soundtrack_gain_db: Number(stGainInput.value) || 0,
          loudness_preset: loudnessSelect.value || 'off',
        };
        if (scopeSelect.value === 'range' && markedRange) {
          payload.in_frame = markedRange.inFrame;
          payload.out_frame = markedRange.outFrame;
        }
        const res = await host.exportStems?.(payload, {signal: controller.signal});
        if (dialogClosed || state.controller !== controller || controller.signal.aborted) return;
        if (res?.aborted) {
          setTabStatus('stems', 'Audio stem export cancelled.', {error: false});
          return;
        }
        if (!res || res.ok === false) {
          setTabStatus('stems', formatUserError(res?.error, 'Audio stem export failed.'), {error: true});
          return;
        }
        const stems = res.stems || [];
        const links = stems
          .filter(s => s?.view)
          .map(s => ({label: `Stem (${s.role}): ${s.file}`, fileObj: s.view, fallbackName: s.file}));
        setTabStatus(
          'stems',
          stems.length ? `Exported ${stems.length} audio stem${stems.length === 1 ? '' : 's'}.` : 'No audio stems available.',
          {error: false, links, loudness: res?.loudness ?? null},
        );
      } catch (error) {
        if (dialogClosed || state.controller !== controller || controller.signal.aborted) return;
        if (error?.name === 'AbortError') {
          setTabStatus('stems', 'Audio stem export cancelled.', {error: false});
          return;
        }
        setTabStatus('stems', formatUserError(error, 'Audio stem export failed.'), {error: true});
      } finally {
        if (!dialogClosed && state.controller === controller) {
          state.controller = null;
          state.busy = false;
          updateBusyState();
        }
      }
    }, 'h3ct-primary');

    exportInterchangeBtn = button('Export FCPXML / EDL', 'Export editable FCPXML 1.11 or CMX 3600 EDL timeline for NLE round-trip', async () => {
      if (isTabBusy('interchange') || isExportBlocked() || !isSelectedInterchangeAvailable()) return;
      if (activeTab !== 'interchange') setActiveTab('interchange');
      const state = tabState.interchange;
      const controller = startTabRequest('interchange', 'Exporting NLE timeline interchange');
      setTabStatus('interchange', 'Exporting NLE timeline interchange…', {error: false, links: []});
      updateBusyState();
      try {
        const fmt = interchangeFormatSelect.value;
        if (fmt === 'otio' || fmt === 'zip') {
          const includeMedia = fmt === 'zip' && Boolean(includeNleMediaCheckbox.checked);
          const payload = buildNleExportPayload(host, {format: fmt, includeMedia, download: true});
          const fetcher = typeof host.exportNle === 'function'
            ? (url, init) => host.exportNle(url, init)
            : globalThis.fetch;
          if (typeof fetcher !== 'function') {
            throw new Error('NLE export is unavailable right now.');
          }
          const response = await fetcher(NLE_EXPORT_URL, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: stringifyJSON(payload),
            signal: controller.signal,
          });
          if (dialogClosed || state.controller !== controller || controller.signal.aborted) return;
          if (!response?.ok) {
            let errMsg = `NLE export failed (HTTP ${response?.status ?? 'error'})`;
            try {
              const errJson = await response.json();
              const detail = errJson?.error;
              if (typeof detail === 'string' && detail) errMsg = detail;
              else if (typeof detail?.message === 'string' && detail.message) errMsg = detail.message;
            } catch { /* ignore non-JSON body */ }
            setTabStatus('interchange', formatUserError(errMsg, 'Interchange export failed.'), {error: true});
            return;
          }
          const blob = await response.blob();
          if (dialogClosed || state.controller !== controller || controller.signal.aborted) return;
          const directName = response.headers?.get?.('x-h3c-export-filename') || response.headers?.get?.('X-H3C-Export-Filename');
          const disp = response.headers?.get?.('content-disposition') || response.headers?.get?.('Content-Disposition') || '';
          const fallbackName = fmt === 'zip' ? 'timeline_nle_bundle.zip' : `timeline.${fmt}`;
          const filename = (directName && String(directName).trim())
            || /filename="([^"]+)"/i.exec(disp)?.[1]?.trim()
            || fallbackName;
          if (blob && typeof URL?.createObjectURL === 'function') {
            const objectUrl = URL.createObjectURL(blob);
            try {
              this._downloadFileUrl(objectUrl, filename);
            } finally {
              setTimeout(() => URL.revokeObjectURL?.(objectUrl), 1000);
            }
          }
          setTabStatus('interchange', `Downloaded ${filename}.`, {error: false, links: []});
          return;
        }
        const includeStems = Boolean(includeStemsCheckbox.checked && fmt === 'fcpxml');
        const payload = {
          format: fmt,
          media_path_mode: mediaPathModeSelect.value,
          include_stems: includeStems,
          start_tc_frames: Math.max(0, Math.floor(Number(startTcFramesInput.value) || 0)),
        };
        if (includeStems) {
          payload.stem_format = stemFormatSelect.value;
          payload.audio_routing = routingSelect.value;
          payload.generated_gain_db = Number(genGainInput.value) || 0;
          payload.soundtrack_gain_db = Number(stGainInput.value) || 0;
          payload.loudness_preset = loudnessSelect.value || 'off';
        }
        if (scopeSelect.value === 'range' && markedRange) {
          payload.in_frame = markedRange.inFrame;
          payload.out_frame = markedRange.outFrame;
        }
        const res = await host.exportInterchange?.(payload, {signal: controller.signal});
        if (dialogClosed || state.controller !== controller || controller.signal.aborted) return;
        if (res?.aborted) {
          setTabStatus('interchange', 'Interchange export cancelled.', {error: false});
          return;
        }
        if (!res || res.ok === false) {
          setTabStatus('interchange', formatUserError(res?.error, 'Interchange export failed.'), {error: true});
          return;
        }
        const clipCount = Number(res.clips ?? 0);
        const trackCount = Number(res.tracks ?? 0);
        const formatLabel = String(res.format || fmt).toUpperCase();
        const links = [];
        if (res.view) {
          const filename = res.filename || res.view.filename || `timeline.${fmt}`;
          links.push({label: `Download ${filename}`, fileObj: res.view, fallbackName: filename});
        }
        setTabStatus(
          'interchange',
          `Exported ${formatLabel}: ${clipCount} clip${clipCount === 1 ? '' : 's'} across ${trackCount} track${trackCount === 1 ? '' : 's'}.`,
          {error: false, links},
        );
      } catch (error) {
        if (dialogClosed || state.controller !== controller || controller.signal.aborted) return;
        if (error?.name === 'AbortError') {
          setTabStatus('interchange', 'Interchange export cancelled.', {error: false});
          return;
        }
        setTabStatus('interchange', formatUserError(error, 'Interchange export failed.'), {error: true});
      } finally {
        if (!dialogClosed && state.controller === controller) {
          state.controller = null;
          state.busy = false;
          updateBusyState();
        }
      }
    }, 'h3ct-primary');

    exportSubtitlesBtn = button('Export SRT / VTT', 'Export UTF-8 SRT or WebVTT sidecar subtitles without re-encoding video', async () => {
      if (isTabBusy('subtitles') || activeSubtitleCueCount() <= 0) return;
      if (activeTab !== 'subtitles') setActiveTab('subtitles');
      const state = tabState.subtitles;
      const controller = startTabRequest('subtitles', 'Exporting subtitles');
      setTabStatus('subtitles', 'Exporting subtitles…', {error: false, links: []});
      updateBusyState();
      try {
        const fmt = subtitleFormatSelect.value;
        const payload = {
          format: fmt,
          source: subtitleSourceSelect.value,
          include_speakers: Boolean(subtitleSpeakersCheckbox.checked),
        };
        if (scopeSelect.value === 'range' && markedRange) {
          payload.in_frame = markedRange.inFrame;
          payload.out_frame = markedRange.outFrame;
        }
        const res = await host.exportSubtitles?.(payload, {signal: controller.signal});
        if (dialogClosed || state.controller !== controller || controller.signal.aborted) return;
        if (res?.aborted) {
          setTabStatus('subtitles', 'Subtitle export cancelled.', {error: false});
          return;
        }
        if (!res || res.ok === false) {
          setTabStatus('subtitles', formatUserError(res?.error, 'Subtitle export failed.'), {error: true});
          return;
        }
        const cueCount = Number(res.cues ?? 0);
        const formatLabel = String(res.format || fmt).toUpperCase();
        const links = [];
        if (res.view) {
          const filename = res.filename || res.view.filename || `subtitles.${fmt}`;
          links.push({label: `Download ${filename}`, fileObj: res.view, fallbackName: filename});
        }
        setTabStatus(
          'subtitles',
          `Exported ${formatLabel}: ${cueCount} cue${cueCount === 1 ? '' : 's'}.`,
          {error: false, links},
        );
      } catch (error) {
        if (dialogClosed || state.controller !== controller || controller.signal.aborted) return;
        if (error?.name === 'AbortError') {
          setTabStatus('subtitles', 'Subtitle export cancelled.', {error: false});
          return;
        }
        setTabStatus('subtitles', formatUserError(error, 'Subtitle export failed.'), {error: true});
      } finally {
        if (!dialogClosed && state.controller === controller) {
          state.controller = null;
          state.busy = false;
          updateBusyState();
        }
      }
    }, 'h3ct-primary');

    cancelExportBtn = button('Cancel', 'Cancel active export', () => {
      const key = activeTab;
      const state = tabState[key];
      if (!state || !isTabBusy(key)) return;
      if (state.busy) {
        const ctrl = state.controller;
        state.controller = null;
        state.busy = false;
        if (key === 'video') state.pending = false;
        try { ctrl?.abort?.(); } catch {}
        const cancelledMessages = {
          video: 'Video delivery request cancelled.',
          stems: 'Audio stem export cancelled.',
          interchange: 'Interchange export cancelled.',
          subtitles: 'Subtitle export cancelled.',
        };
        setTabStatus(key, cancelledMessages[key] || 'Export cancelled.', {error: false});
        updateBusyState();
        return;
      }
      if (key === 'video' && state.pending) {
        state.pending = false;
        detachedDelivery = true;
        setTabStatus(
          'video',
          'Stopped waiting for video delivery. The server encode may still finish in the background.',
          {error: false},
        );
        updateBusyState();
      }
    });
    cancelExportBtn.setAttribute('data-export-cancel', 'true');
    cancelExportBtn.hidden = true;
    cancelExportBtn.disabled = true;

    const actions = el('div', 'h3cx-export-actions');
    closeBtn = button('Close', 'Close export dialog', () => this.closeExportDialog());
    actions.append(closeBtn, cancelExportBtn, exportVideoBtn, exportStemsBtn, exportInterchangeBtn, exportSubtitlesBtn);
    footerRow.append(statusLine, actions);
    footer.append(progressEl, resultsBox, footerRow);

    body.append(rangeWarning, videoPanel, stemsPanel, interchangePanel, subtitlesPanel);
    dialog.append(header, tabBar, body, footer);

    const panelsByKey = {
      video: videoPanel,
      stems: stemsPanel,
      interchange: interchangePanel,
      subtitles: subtitlesPanel,
    };
    const primaryBtnByKey = {
      video: exportVideoBtn,
      stems: exportStemsBtn,
      interchange: exportInterchangeBtn,
      subtitles: exportSubtitlesBtn,
    };

    let tablistController = null;
    setActiveTab = (nextKey) => {
      if (!panelsByKey[nextKey]) return;
      activeTab = nextKey;
      this._exportDialogTab = activeTab;
      for (const [key, panelEl] of Object.entries(panelsByKey)) {
        panelEl.hidden = key !== activeTab;
      }
      for (const [key, btnEl] of Object.entries(primaryBtnByKey)) {
        btnEl.hidden = key !== activeTab;
      }
      tablistController?.sync(activeTab);
      syncRangeWarningVisibility();
      updateBusyState();
      if (activeTab === 'video' && this.exportDialog === dialog) {
        this._acknowledgeDeliveryToast(this._resolveDeliveryToast(this.host?.editor?.status ?? null));
      }
    };

    tablistController = bindTablist({
      container: tabBar,
      tabs: [
        {key: 'video', tab: videoTabBtn, panel: videoPanel},
        {key: 'stems', tab: stemsTabBtn, panel: stemsPanel},
        {key: 'interchange', tab: interchangeTabBtn, panel: interchangePanel},
        {key: 'subtitles', tab: subtitlesTabBtn, panel: subtitlesPanel},
      ],
      activeKey: initialTab,
      prefix: 'h3cx-export',
      label: 'Export sections',
      onSelect: (key) => setActiveTab(key),
    });
    videoTabBtn.addEventListener('click', () => setActiveTab('video'));
    stemsTabBtn.addEventListener('click', () => setActiveTab('stems'));
    interchangeTabBtn.addEventListener('click', () => setActiveTab('interchange'));
    subtitlesTabBtn.addEventListener('click', () => setActiveTab('subtitles'));
    setActiveTab(initialTab);
    dialog.addEventListener?.('cancel', (event) => {
      event.preventDefault?.();
      this.closeExportDialog();
    });
    dialog.addEventListener?.('keydown', (event) => {
      if (event.key === 'Escape') {
        event.preventDefault?.();
        event.stopPropagation?.();
        this.closeExportDialog();
      }
    });
    dialog.addEventListener?.('close', () => {
      if (this.exportDialog === dialog) this.closeExportDialog();
      else dialog.remove?.();
    });

    const unsubscribeQueue = queueController.subscribe(applyQueueControllerState);
    this.exportDialog = dialog;
    this._exportDialogSync = (status) => syncFromStatus(status);
    this._exportDialogCleanup = () => {
      dialogClosed = true;
      flushCropPanCommit({clearOverride: true});
      unsubscribeQueue();
      for (const state of Object.values(tabState)) {
        const ctrl = state.controller;
        state.controller = null;
        state.busy = false;
        try { ctrl?.abort?.(); } catch {}
      }
      tablistController?.destroy();
    };
    applyQueueControllerState(queueController.getState());
    void queueController.refresh();
    const initialFocusTarget = initialTab === 'interchange'
      ? interchangeFormatSelect
      : initialTab === 'stems'
        ? routingSelect
        : initialTab === 'subtitles'
          ? subtitleFormatSelect
          : (markedRange ? scopeSelect : profileSelect);
    const focusManager = createModalFocusManager({
      container: dialog,
      inertSiblingsOf: dialog,
      initialFocus: initialFocusTarget,
      fallbackFocus: () => this.exportMenuButton ?? this.exportDialogButton ?? this.root,
    });
    this._exportDialogFocus = focusManager;
    const previousFocus = typeof document !== 'undefined' ? document.activeElement ?? null : null;
    this.root?.append?.(dialog);
    if (typeof dialog.showModal === 'function') dialog.showModal();
    else dialog.open = true;
    syncInterchangeState();
    updateRangeReadiness();
    syncFromStatus(editor.status, {initial: true});
    updateBusyState();
    focusManager.activate({previousFocus, initialFocus: initialFocusTarget});
    this._resyncExportToast?.();
    return dialog;
  }

  notifyDeliveryQueueUpdated(detail) {
    if (!this.host || this.root?.hidden) return;
    this._getDeliveryQueueController().applyDetail(detail);
  }

  refresh() {
    if (this.root.hidden || !this.host) return;
    const host = this.host;
    this.refreshHistory();
    if (this.inspectorTarget.kind === 'clip')
      this.inspectorTarget = {kind: 'clip', box: host.editor.box()?.id ?? null};
    const historyCtx = {
      boxId: host.editor.box()?.id ?? null,
      projectId: (typeof host.projectId === 'function' ? host.projectId() : host.projectId)
        ?? (typeof host.editor?.projectId === 'function' ? host.editor.projectId() : host.editor?.projectId)
        ?? null,
      sequence: (typeof host.sequenceName === 'function' ? host.sequenceName() : host.sequenceName)
        ?? (typeof host.name === 'function' ? host.name() : host.name)
        ?? (typeof host.editor?.name === 'function' ? host.editor.name() : host.editor?.name)
        ?? null,
    };
    const prevHistoryCtx = this._lastHistoryContext;
    const historyCtxChanged = prevHistoryCtx != null && (
      prevHistoryCtx.boxId !== historyCtx.boxId
      || prevHistoryCtx.projectId !== historyCtx.projectId
      || prevHistoryCtx.sequence !== historyCtx.sequence
    );
    this._lastHistoryContext = historyCtx;
    if (historyCtxChanged) {
      if (this.chosen?.historyPreview) {
        this.chosen = this.resumeAt = null;
        if (this.view === 'chosen' || this.view === 'compare') {
          this.view = 'take';
          this.setScreen();
        }
      }
      this.genHistoryDrawer?.onSelectionChanged?.();
    }
    const watch = host.watch();
    const batch = host.batchState?.() ?? null;
    const batchActive = isBatchActive(batch);
    const batchPaused = isBatchPaused(batch);
    const batchPausedError = isBatchPausedOnError(batch);
    const batchWarn = isBatchNotice(batch);
    const managed = host.editor.host.projectAttached === true;
    this.showStory(host);
    this.syncSaveStatus();
    this.syncModelPreflight?.();
    this.syncOnboardingChecklist?.();
    this.refreshProjectTrigger();
    syncProgressControls(this, host, watch, {batch, batchActive, batchPaused, batchPausedError, batchWarn, managed});
    this.renderNavigation();
    host.editor?.frameImages?.preparation?.render?.();
    host.editor?.stillBatch?.render?.();
    host.editor?.syncInspectorTabCapabilities?.();
    host.editor?.syncStillsToggle?.();
    if (this.mediaPoolVisible) this.mediaPoolDrawer?.refreshUsage?.();
    const full = host.editor.fullLink.hidden ? null : host.editor.fullLink.getAttribute('href');
    const partial = full ? host.editor.partialVideo : null;
    const soFar = full ? host.editor.previewVideo : null;
    const exportState = videoExport(host.editor.status);
    const isDraftFull = !partial && !soFar && exportState?.quality === 'draft' && exportState?.needs_master;
    this.downloadVideo.disabled = !full;
    this.downloadVideo.title = partial ? `Download the partial video: ${partialTitle(partial)}`
      : soFar ? `Download the ${previewBadge(soFar).toLowerCase()}`
      : isDraftFull ? 'Download the fast draft full video (click Export master for blended seams)'
      : full ? 'Download the assembled full video'
      : exportState?.can_build ? 'Click Export master / Export video to build a downloadable MP4 file.'
      : 'No assembled full video is available yet.';
    this.downloadVideo.dataset.file = full ? host.editor.fullDownloadLink.download : '';
    if (this.isTimelineExpanded?.()) {
      this._playerDirty = true;
      this._syncExpandedLivePreview?.(watch);
      this._syncLivePip?.(watch);
      this.syncTransport?.();
      this._hideStageMaskPreview?.();
    } else if (this.isStoryboardActive?.()) {
      this._playerDirty = true;
      this.storyboardView?.render?.();
      this._syncLivePip?.(watch);
      this._hideStageMaskPreview?.();
    } else {
      this._playerDirty = false;
      this.refreshPlayer(watch);
      this._syncLivePip?.(watch);
      this.syncStageMaskPreview?.();
    }
  }

  _renderBatchButtons() {
    return [
      this.stopButton,
      this.livePipStopBtn,
      this.pauseButton,
      this.resumeButton,
      this.skipStepButton,
      this.cancelBatchButton,
      this.retryBatchButton,
      this.continueBatchButton,
    ];
  }

  _syncRenderBatchBusy(busy = Boolean(this._boundRenderBatchLock?.busy ?? this._renderBatchLock?.busy)) {
    const pausing = !busy && Boolean(this.host?.batchState?.()?.pause_requested);
    for (const btn of this._renderBatchButtons()) {
      if (!btn) continue;
      btn.disabled = busy || (btn === this.pauseButton && pausing);
    }
  }

  _bindRenderBatchLock(lock) {
    if (!lock) return null;
    if (this._boundRenderBatchLock === lock) return lock;
    this._unbindRenderBatchLock?.();
    this._boundRenderBatchLock = lock;
    this._unbindRenderBatchLock = typeof lock.subscribe === 'function'
      ? lock.subscribe((busy) => this._syncRenderBatchBusy(busy))
      : null;
    this._syncRenderBatchBusy(Boolean(lock.busy));
    return lock;
  }

  _getRenderBatchLock() {
    const hostLock = this.host?.renderBatchLock ?? this.host?.editor?.host?.renderBatchLock ?? null;
    if (hostLock) return this._bindRenderBatchLock(hostLock);
    this._renderBatchLock ??= createAsyncLock();
    return this._bindRenderBatchLock(this._renderBatchLock);
  }

  _runRenderBatchAction({ button = null, busyLabel = null, errorPrefix = 'Batch action failed', action } = {}) {
    const lock = this._getRenderBatchLock();
    return runAsyncAction(
      {
        button,
        busyLabel,
        lock,
        onBusyChange: (busy) => {
          if (!busy) this.refreshProgress?.();
        },
      },
      async () => {
        const actionHost = this.host;
        this.hideErrorNotice?.();
        try {
          return await action?.();
        } catch (error) {
          if (!this.root?.hidden && (!actionHost || this.host === actionHost)) {
            this._showRecoveryError(errorPrefix, error);
          } else if (typeof actionHost?.face?._showActionError === 'function') {
            actionHost.face._showActionError(errorPrefix, error);
          }
          return undefined;
        }
      },
    );
  }

  _stopActiveRender({ button = null } = {}) {
    const btn = button ?? (!this.stopButton?.hidden ? this.stopButton : (!this.livePipStopBtn?.hidden ? this.livePipStopBtn : null));
    return this._runRenderBatchAction({
      button: btn,
      busyLabel: 'Stopping…',
      errorPrefix: 'Could not stop render',
      action: () => this.host?.stop?.({directOnly: isBatchPaused(this.host?.batchState?.())}),
    });
  }

  buildLivePip() {
    const pip = this.livePip = el('aside', 'h3cx-live-pip');
    pip.hidden = true;
    pip.setAttribute('aria-label', 'Live render preview');

    const head = this.livePipHead = el('div', 'h3cx-live-pip-head');
    this.livePipDot = el('span', 'h3cx-live-pip-dot');
    this.livePipDot.setAttribute('aria-hidden', 'true');
    this.livePipLabel = el('span', 'h3cx-live-pip-label', 'Live preview');

    const actions = el('div', 'h3cx-live-pip-actions');
    this.livePipViewerBtn = button('Viewer', 'Jump to this render in Viewer',
      () => this._jumpLivePipToViewer(), 'h3cx-live-pip-viewer');
    this.livePipStopBtn = button('Stop', 'Stop this workflow’s active render or batch',
      () => this._stopActiveRender({ button: this.livePipStopBtn }), 'h3cx-live-pip-stop');
    this.livePipCloseBtn = button('×', 'Close live PiP',
      () => this.setLivePipPinned(false), 'h3cx-live-pip-close');
    this.livePipCloseBtn.setAttribute('aria-label', 'Close live PiP');
    actions.append(this.livePipViewerBtn, this.livePipStopBtn, this.livePipCloseBtn);
    head.append(this.livePipDot, this.livePipLabel, actions);

    const progress = this.livePipProgress = el('div', 'h3cx-live-pip-progress');
    this.livePipProgressFill = el('div', 'h3cx-live-pip-progress-fill');
    progress.append(this.livePipProgressFill);

    this.livePipStage = el('div', 'h3cx-live-pip-stage');
    this.livePipMediaSlot = el('div', 'h3cx-live-pip-media-slot');
    this.livePipEmpty = el('div', 'h3cx-live-pip-empty');
    this.livePipEmptyPill = el('span', 'h3cx-live-pip-empty-pill', 'Waiting for preview…');
    this.livePipEmpty.append(this.livePipEmptyPill);
    this.livePipStage.append(this.livePipMediaSlot, this.livePipEmpty);

    pip.append(head, progress, this.livePipStage);

    head.addEventListener('pointerdown', (event) => {
      if (event.button != null && event.button !== 0) return;
      if (event.target?.closest?.('button')) return;
      event.preventDefault?.();
      const rootRect = this.root?.getBoundingClientRect?.() ?? {left: 0, top: 0, width: innerWidth || 1280, height: innerHeight || 800};
      const pipRect = pip.getBoundingClientRect?.() ?? {left: 0, top: 0, width: 360, height: 220};
      const offsetX = (Number(event.clientX) || 0) - pipRect.left;
      const offsetY = (Number(event.clientY) || 0) - pipRect.top;
      const pointerId = event.pointerId;
      let dragging = true;
      pip.classList.add('is-dragging');
      try { head.setPointerCapture?.(pointerId); } catch { /* synthetic events have no active pointer */ }
      const onMove = (moveEvent) => {
        if (!dragging) return;
        if (pointerId != null && moveEvent.pointerId != null && moveEvent.pointerId !== pointerId) return;
        const curRoot = this.root?.getBoundingClientRect?.() ?? rootRect;
        const nextLeft = (Number(moveEvent.clientX) || 0) - curRoot.left - offsetX;
        const nextTop = (Number(moveEvent.clientY) || 0) - curRoot.top - offsetY;
        this._applyLivePipPosition(nextLeft, nextTop);
      };
      const onEnd = (endEvent) => {
        if (!dragging) return;
        if (pointerId != null && endEvent?.pointerId != null && endEvent.pointerId !== pointerId) return;
        dragging = false;
        pip.classList.remove('is-dragging');
        try { head.releasePointerCapture?.(pointerId); } catch { /* ignore */ }
        window.removeEventListener?.('pointermove', onMove);
        window.removeEventListener?.('pointerup', onEnd);
        window.removeEventListener?.('pointercancel', onEnd);
        head.removeEventListener('pointermove', onMove);
        head.removeEventListener('pointerup', onEnd);
        head.removeEventListener('pointercancel', onEnd);
      };
      window.addEventListener?.('pointermove', onMove);
      window.addEventListener?.('pointerup', onEnd);
      window.addEventListener?.('pointercancel', onEnd);
      head.addEventListener('pointermove', onMove);
      head.addEventListener('pointerup', onEnd);
      head.addEventListener('pointercancel', onEnd);
    });
  }

  _applyLivePipPosition(left, top) {
    if (!this.livePip || !this.root) return null;
    const rootRect = this.root.getBoundingClientRect?.() ?? {width: innerWidth || 1280, height: innerHeight || 800};
    const pipRect = this.livePip.getBoundingClientRect?.() ?? {width: 360, height: 220};
    const rootW = rootRect.width > 0 ? rootRect.width : (innerWidth || 1280);
    const rootH = rootRect.height > 0 ? rootRect.height : (innerHeight || 800);
    const pipW = pipRect.width > 0 ? pipRect.width : Math.min(360, Math.max(220, rootW - 24));
    const pipH = pipRect.height > 0 ? pipRect.height : 220;
    const margin = 8;
    const maxLeft = Math.max(margin, rootW - pipW - margin);
    const maxTop = Math.max(margin, rootH - pipH - margin);
    const clampedLeft = Math.round(Math.max(margin, Math.min(maxLeft, left)));
    const clampedTop = Math.round(Math.max(margin, Math.min(maxTop, top)));
    this._livePipPos = {left: clampedLeft, top: clampedTop};
    this.livePip.style.left = `${clampedLeft}px`;
    this.livePip.style.top = `${clampedTop}px`;
    this.livePip.style.right = 'auto';
    this.livePip.style.bottom = 'auto';
    return this._livePipPos;
  }

  setLivePipPinned(pinned) {
    const next = Boolean(pinned);
    this._livePipPinned = next;
    if (!next) {
      this._livePipLastFrame = null;
      this._livePipLastTarget = null;
      this._clearLivePipMedia();
      if (this.livePip) this.livePip.hidden = true;
    }
    const watch = this.host?.watch?.() ?? null;
    this._syncLivePip(watch);
    if (this.isTimelineExpanded?.()) this._syncExpandedLivePreview(watch);
    if (this.livePipButton) {
      const batchActive = isBatchActive(this.host?.batchState?.() ?? null);
      const directRunning = Boolean(watch?.running && !watch?.turn);
      this.livePipButton.hidden = !(directRunning || batchActive || this._livePipPinned);
      this.livePipButton.setAttribute('aria-pressed', String(this._livePipPinned));
      setText(this.livePipButton, this._livePipPinned ? 'PiP pinned' : 'Pin PiP');
      this.livePipButton.title = this._livePipPinned
        ? 'Unpin the floating live render preview'
        : 'Pin a floating live render preview across all Studio screens';
      this._syncActivityVisibility?.();
    }
    if (this.stagePipButton) {
      this.stagePipButton.setAttribute('aria-pressed', String(this._livePipPinned));
      setText(this.stagePipButton, this._livePipPinned ? 'PiP pinned' : 'Pin PiP');
    }
  }

  _clearLivePipMedia() {
    if (!this.livePipMediaSlot) return;
    for (const node of [...this.livePipMediaSlot.children]) {
      if (node.tagName === 'VIDEO') {
        node.pause?.();
        node.removeAttribute?.('src');
        node.load?.();
      }
      node.remove();
    }
    this.livePipStage?.classList.remove('has-frame');
  }

  _resetLivePip() {
    this._livePipPinned = false;
    this._livePipLastFrame = null;
    this._livePipLastTarget = null;
    this._livePipPos = null;
    this._clearLivePipMedia();
    this._dropLiveObjectUrl?.();
    if (this.livePip) {
      this.livePip.hidden = true;
      this.livePip.classList.remove('is-live', 'is-idle', 'is-dragging');
      this.livePip.style.removeProperty?.('left');
      this.livePip.style.removeProperty?.('top');
      this.livePip.style.removeProperty?.('right');
      this.livePip.style.removeProperty?.('bottom');
    }
    if (this.livePipButton) {
      this.livePipButton.hidden = true;
      this.livePipButton.setAttribute('aria-pressed', 'false');
    }
    if (this.stagePipButton) {
      this.stagePipButton.hidden = true;
      this.stagePipButton.setAttribute('aria-pressed', 'false');
    }
  }

  _resolveActiveLive(watch) {
    const editor = this.host?.editor;
    if (!editor) return null;
    const running = Boolean(watch?.running && !watch?.turn);
    if (!running) {
      this._dropLiveObjectUrl?.();
      return null;
    }
    const boxes = editor.state?.boxes ?? [];
    const batch = this.host?.batchState?.() ?? null;
    const batchStep = isBatchActive(batch) ? batch?.current_step ?? null : null;
    const runningBridge = this.host?.runningBridge?.()
      ?? (batchStep?.kind === 'bridge' && batchStep.id ? batchStep.id : null);
    let runningBoxNum = this.host?.runningBox?.() ?? null;
    if (runningBridge == null && runningBoxNum == null && batchStep) {
      if (batchStep.kind === 'box' && Number.isInteger(batchStep.number)) runningBoxNum = batchStep.number;
      else if (batchStep.kind === 'layer' && Number.isInteger(batchStep.box_number)) runningBoxNum = batchStep.box_number;
    }
    const runningLayer = this.host?.runningLayer?.()
      ?? (batchStep?.kind === 'layer' && batchStep.id ? batchStep.id : null);

    let kind = null;
    let id = null;
    let boxIndex = -1;
    let boxNumber = null;
    let layerId = null;
    let label = '';
    if (runningBridge) {
      kind = 'bridge';
      id = runningBridge;
      boxIndex = boxes.findIndex((b) => b.id === runningBridge);
      boxNumber = boxIndex >= 0 ? boxIndex + 1 : (Number.isInteger(batchStep?.number) ? batchStep.number : null);
      label = watch.preview
        ? bridgeLiveBadge(watch, boxes, runningBridge)
        : `Rendering bridge${boxNumber ? ` before clip ${boxNumber}` : ''}${watch.total > 0 ? ` · step ${watch.step} of ${watch.total}` : ''}…`;
    } else if (Number.isInteger(runningBoxNum) && runningBoxNum >= 1 && runningBoxNum <= boxes.length) {
      kind = 'clip';
      boxIndex = runningBoxNum - 1;
      boxNumber = runningBoxNum;
      id = boxes[boxIndex]?.id ?? null;
      layerId = runningLayer;
      label = watch.preview
        ? liveBadge(watch, runningBoxNum)
        : `Rendering clip ${runningBoxNum}${watch.total > 0 ? ` · step ${watch.step} of ${watch.total}` : ''}…`;
    }
    if (!kind || !id) {
      this._dropLiveObjectUrl?.();
      return null;
    }

    const preview = watch.preview ?? null;
    let url = null;
    let mime = null;
    let reusableFrame = false;
    if (preview) {
      mime = preview.mime ?? null;
      if (preview.source === 'kj') {
        this._dropLiveObjectUrl?.();
        url = `data:${preview.mime};base64,${preview.data}`;
        reusableFrame = true;
      } else if (preview.blob) {
        url = this._liveObjectUrl(preview.blob);
      }
    } else {
      this._dropLiveObjectUrl?.();
    }
    const step = preview?.step ?? watch.step ?? 0;
    const total = preview?.total ?? watch.total ?? 0;
    const managed = editor.host?.projectAttached === true;
    const batchActive = isBatchActive(batch);
    const canStop = this.stopButton ? !this.stopButton.hidden : (!managed && (batchActive || running));
    return {
      kind,
      id,
      boxIndex,
      boxNumber,
      layerId,
      url,
      mime,
      label,
      step,
      total,
      canStop,
      hasPreview: Boolean(preview && url),
      reusableFrame,
    };
  }

  _isViewerShowingSameLive(live) {
    if (!live || !live.hasPreview) return false;
    const viewerVisible = !this.root?.hidden
      && !this.isTimelineExpanded?.()
      && !this.isStoryboardActive?.()
      && !this.focusPage
      && (!this.mobileMedia?.matches || this.mobilePage === 'viewer');
    if (!viewerVisible) return false;
    const editor = this.host?.editor;
    const box = editor?.box?.() ?? null;
    if (live.kind === 'bridge') {
      return this.bridgeBox === live.id || box?.id === live.id;
    }
    if (live.kind === 'clip') {
      return Boolean(box && box.id === live.id);
    }
    return false;
  }

  _jumpLivePipToViewer() {
    const target = this._resolveActiveLive(this.host?.watch?.() ?? null) ?? this._livePipLastTarget;
    const editor = this.host?.editor;
    if (this.isTimelineExpanded?.()) this.setTimelineExpanded(false);
    if (this.focusPage || this.isStoryboardActive?.()) this.backToViewer();
    else if (this.mobileMedia?.matches && this.mobilePage !== 'viewer') this.setMobilePage('viewer');
    if (target && editor) {
      const idx = editor.state?.boxes?.findIndex?.((b) => b.id === target.id) ?? -1;
      if (idx >= 0 && editor.selected !== idx) editor.select?.(idx);
      if (target.kind === 'bridge') {
        this.bridgeBox = target.id;
        this.setView('bridge');
        return;
      }
      if (target.kind === 'clip') {
        this.setView('take');
        return;
      }
    }
    this.refresh();
  }

  _renderLivePipMedia(url, mime) {
    if (!this.livePipMediaSlot) return;
    if (!url) {
      this._clearLivePipMedia();
      return;
    }
    const moving = mime === 'video/mp4';
    const wantTag = moving ? 'VIDEO' : 'IMG';
    let media = this.livePipMediaSlot.firstElementChild ?? null;
    if (media && media.tagName !== wantTag) {
      if (media.tagName === 'VIDEO') {
        media.pause?.();
        media.removeAttribute?.('src');
        media.load?.();
      }
      media.remove();
      media = null;
    }
    if (!media) {
      media = el(moving ? 'video' : 'img', 'h3cx-live-pip-media');
      if (moving) Object.assign(media, {autoplay: true, loop: true, muted: true, playsInline: true});
      else media.alt = 'Live render preview';
      this.livePipMediaSlot.replaceChildren(media);
    }
    if (media.getAttribute('src') !== url) media.setAttribute('src', url);
    if (media.src !== url) media.src = url;
    this.livePipStage?.classList.add('has-frame');
  }

  _syncLivePip(watch) {
    if (!this.livePip) return;
    if (!this._livePipPinned || this.root?.hidden || !this.host) {
      this.livePip.hidden = true;
      return;
    }
    const live = this._resolveActiveLive(watch);
    const batch = this.host?.batchState?.() ?? null;
    const batchActive = isBatchActive(batch);
    const managed = this.host?.editor?.host?.projectAttached === true;

    if (live) {
      this._livePipLastTarget = {kind: live.kind, id: live.id, boxNumber: live.boxNumber, layerId: live.layerId};
      if (live.url && live.reusableFrame) {
        this._livePipLastFrame = {url: live.url, mime: live.mime};
      } else if (live.url) {
        // Clear any earlier data frame when actively streaming a live blob URL.
        this._livePipLastFrame = null;
      }
    }

    // Never duplicate over full-size Viewer when Viewer already displays the exact same live render.
    if (live && this._isViewerShowingSameLive(live)) {
      this.livePip.hidden = true;
      return;
    }

    this.livePip.hidden = false;
    const isLive = Boolean(live);
    this.livePip.classList.toggle('is-live', isLive);
    this.livePip.classList.toggle('is-idle', !isLive);

    if (live) {
      const label = live.label || 'Live preview';
      setText(this.livePipLabel, label);
      this.livePipLabel.title = label;
      const pct = live.total > 0 ? Math.max(0, Math.min(100, Math.round((live.step / live.total) * 100))) : 0;
      this.livePipProgressFill.style.width = `${pct}%`;
      this.livePipStopBtn.hidden = !live.canStop;
      this.livePipViewerBtn.hidden = false;
      if (live.url) {
        this._renderLivePipMedia(live.url, live.mime);
        this.livePipEmpty.hidden = true;
      } else {
        this._clearLivePipMedia();
        setText(this.livePipEmptyPill, live.total > 0 ? `Step ${live.step} of ${live.total} · waiting for frame…` : 'Waiting for first preview frame…');
        this.livePipEmpty.hidden = false;
      }
    } else {
      const statusText = batchActive ? 'Waiting for next render…' : 'Idle · waiting for next render';
      setText(this.livePipLabel, statusText);
      this.livePipLabel.title = statusText;
      this.livePipProgressFill.style.width = '0%';
      this.livePipStopBtn.hidden = managed || !batchActive;
      this.livePipViewerBtn.hidden = !this._livePipLastTarget;
      if (this._livePipLastFrame?.url) {
        this._renderLivePipMedia(this._livePipLastFrame.url, this._livePipLastFrame.mime);
        setText(this.livePipEmptyPill, batchActive ? 'Waiting for next render…' : 'Render finished');
        this.livePipEmpty.hidden = false;
      } else {
        this._clearLivePipMedia();
        setText(this.livePipEmptyPill, batchActive ? 'Waiting for next render…' : 'No active render');
        this.livePipEmpty.hidden = false;
      }
    }
    if (this.livePipStopBtn) {
      this.livePipStopBtn.disabled = Boolean(this._getRenderBatchLock?.()?.busy);
    }
    if (this._livePipPos) {
      this._applyLivePipPosition(this._livePipPos.left, this._livePipPos.top);
    }
  }

  _syncExpandedLivePreview(watch) {
    const editor = this.host?.editor;
    const et = editor?.expandedTimeline;
    if (!et?.setLivePreview) return;
    if (!this.isTimelineExpanded?.()) {
      et.setLivePreview(null);
      return;
    }
    const live = this._resolveActiveLive(watch);
    if (!live) {
      et.setLivePreview(null);
      return;
    }
    et.setLivePreview({
      kind: live.kind,
      id: live.id,
      layerId: live.layerId,
      url: live.url,
      mime: live.mime,
      label: live.label,
      step: live.step,
      total: live.total,
      canStop: live.canStop,
      pipPinned: Boolean(this._livePipPinned),
    });
  }

  // Borrowing

  place(node, parent, borrowed = this.borrowed) {
    if (!node) return;
    // Pictures opens as a dedicated page; keep the graph's original disclosure state.
    borrowed.push({node, parent: node.parentNode, next: node.nextSibling, open: node === this.host?.editor.pictures?.root ? node.open : undefined});
    parent.append(node);
  }

  // Each part goes back in the reverse order it left, so every recorded next sibling is in place again.
  restore(borrowed) {
    for (const {node, parent, next, open} of [...borrowed].reverse()) {
      if (open !== undefined) node.open = open;
      if (!parent) node.remove();
      else parent.insertBefore(node, next?.parentNode === parent ? next : null);
    }
  }

  _borrowLinkIcon(node, iconName, fallbackLabel) {
    if (!node || node.classList?.contains('h3ci-button')) return;
    const label = (node.textContent || fallbackLabel).trim() || fallbackLabel;
    const prevTitle = node.title;
    const prevAria = node.getAttribute?.('aria-label');
    this._decoratedLinks ??= [];
    this._decoratedLinks.push({node, label, prevAria});
    decorateIcon(node, iconName, label);
    if (prevTitle) node.title = prevTitle;
  }

  _restoreLinkIcons() {
    for (const item of (this._decoratedLinks ?? [])) {
      item.node.classList?.remove('h3ci-button');
      item.node.textContent = item.label;
      if (item.prevAria != null) item.node.setAttribute?.('aria-label', item.prevAria);
      else item.node.removeAttribute?.('aria-label');
    }
    this._decoratedLinks = [];
  }

  borrow() {
    const regions = this.host.editor.regions();
    this.place(regions.summary, this.summarySlot);
    this.place(this.host.savedBar, this.savedSlot);
    for (const name of ['add', 'next', 'all', 'stillsToggle', 'rippleMarkersToggle']) if (regions[name]) this.place(regions[name], this.actionsSlot);
    this._borrowLinkIcon(regions.open, 'promote', 'Open in new tab');
    this._borrowLinkIcon(regions.download, 'download', 'Download');
    this.place(regions.open, this.fullLinks);
    this.place(regions.download, this.fullLinks);
    this.place(regions.panel, this.pages.box);
    this.place(regions.cast, this.pages.cast);
    this.place(regions.references, this.pages.timeline);
    if (regions.referencePreparation) this.place(regions.referencePreparation, this.referencesPanes.prepare);
    if (this.referencesPrepareEmpty) this.referencesPrepareEmpty.hidden = Boolean(regions.referencePreparation);
    this.place(regions.pictures, this.pages.pictures);
    this.place(regions.refmods, this.pages.refmods);
    this.place(regions.sharedPrompt, this.projectPrompt);
    this.place(regions.chainSettings, this.projectChain);
    this.place(regions.readOnly, this.notice);
    if (regions.seamBanner) this.place(regions.seamBanner, this.notice);
    this.place(regions.stillPrompts, this.actionsSlot);
    if (regions.stillBatch) this.place(regions.stillBatch, this.actionsSlot);
    if(regions.stillInstructions)this.place(regions.stillInstructions,this.projectStill);
    if (regions.searchBar) this.place(regions.searchBar, this.searchSlot);
    if (regions.indexDrawer) this.place(regions.indexDrawer, this.root);
    this.place(regions.lane, this.track);
    if (regions.expandedLane) this.place(regions.expandedLane, this.track);
    this.place(regions.laneFooter, this.track);
    this.place(regions.hint, this.track);
    this.place(regions.audioSettings, this.pages.audio);
    this.place(regions.dialogueSettings, this.pages.audio);
    this.place(regions.timedTextSettings, this.pages.text);
    if(regions.overlapSettings)this.place(regions.overlapSettings,this.pages.overlap);
    regions.references.open = true;
    regions.refmods.open = true;
    regions.chainSettings.open = true;
    this.libraryPage = 'references';
    this.setReferencesVisible(this.referencesVisible);
    this.setInspectorVisible(this.inspectorVisible);
    this.trackWidth = this.track.clientWidth;
    this.applyTimelineExpanded();
    this.applyTimelineMinimized();
    this.applyLaneView();
    if (typeof this.host.editor.setShortcutPrefs === 'function') {
      this.host.editor.setShortcutPrefs(this.getShortcutPrefs());
    } else {
      this.host.editor.setShortcutMode?.(this.shortcutMode());
    }
    if (this.host.editor.expandedTimeline) {
      this.host.editor.expandedTimeline.onAutoZoomCheck = () => {
        if (!this.isTimelineExpanded() || this.layout.expandedZoom != null || !this.host?.editor) return;
        const auto = this.currentZoom();
        if (Math.abs(auto - this.host.editor.zoom) > 1e-4) {
          this.syncZoomControls(auto);
          this.host.editor.setLaneView({zoom: auto});
        }
      };
    }
    this.host.editor.onPlayheadChange = () => {
      this.syncTransport?.();
      this.syncStageMaskPreview?.();
    };
    if (this.host.editor.timelineIndex) {
      this.host.editor.timelineIndex.onDrawerLayoutChange = () => this.positionCompactIndexDrawer();
    }
    this.positionCompactIndexDrawer();
    if (!this.isTimelineExpanded()) this.host.editor.renderTrack();
    if (this.host.editor.playheadFrame == null && this.host.editor.state?.boxes?.length > 0) {
      this.host.editor.setPlayhead(0);
    }
    if (!this.isTimelineExpanded()) this.host.editor.renderPanelInfo?.();
  }

  giveBack() {
    if (this._saveLayoutTimer) this.saveLayout();
    if (this._wheelZoomRaf && typeof cancelAnimationFrame === 'function') {
      cancelAnimationFrame(this._wheelZoomRaf);
      this._wheelZoomRaf = 0;
      this._wheelZoomFactor = 1;
    }
    this._pauseSyncNoticeTimer?.();
    this._pauseActivityTimer?.();
    this._stopReverseShuttle?.();
    this._clearRegionPlayback?.();
    this.closeToolsMenu?.();
    this.closeAssistantsMenu?.();
    this.transport?.closeTimecodeInput?.();
    this._resetLivePip?.();
    this._hideStageMaskPreview?.();
    this._clearStageMaskImageCache?.();
    this.applyTimelineExpanded({forceCompact: true});
    if (this.host?.editor) {
      this.host.editor.closeMarkerPopover?.({ restoreFocus: false });
      const compactIndexHost = this.host.editor.timelineIndex?.compactDrawerHost;
      if (compactIndexHost?.style) {
        compactIndexHost.style.removeProperty('left');
        compactIndexHost.style.removeProperty('bottom');
        compactIndexHost.style.removeProperty('--h3cti-max-h');
      }
      if (this.host.editor.timelineIndex) this.host.editor.timelineIndex.onDrawerLayoutChange = null;
      if (this.host.editor.expandedTimeline) this.host.editor.expandedTimeline.onAutoZoomCheck = null;
      this.host.editor.onPlayheadChange = null;
      this.host.editor.setPlayhead?.(null);
    }
    this.returnStory();
    this._restoreLinkIcons();
    this.restore(this.borrowed);
    this.borrowed = [];
    if (this.referencesPrepareEmpty) this.referencesPrepareEmpty.hidden = false;
    this.endLive();
    this.setScreen();
    const editor = this.host?.editor;
    editor?.setLaneView();
    this.host = null;
    this.setReferencesTab('prepare');
    this.emptyImportMismatch = null;
    this._teardownExportUi();
    this.closeGrabFrameMenu?.();
    this._grabFrameToken = (this._grabFrameToken ?? 0) + 1;
    this._grabFrameBusy = false;
    if (this.sizeMatchBanner) { this.sizeMatchBanner.hidden = true; this.sizeMatchBanner.replaceChildren(); }
    if (this.clipSizeMatchEl) { this.clipSizeMatchEl.hidden = true; this.clipSizeMatchEl.replaceChildren(); }
    if (this.patchSizeMatchEl) { this.patchSizeMatchEl.hidden = true; this.patchSizeMatchEl.replaceChildren(); }
    this.trackWidth = 0;
    if (editor) editor.touchPan = false;
    editor?.renderTrack();
    editor?.renderHint();
    editor?.renderPanelInfo?.();
  }

  positionCompactIndexDrawer() {
    const index = this.host?.editor?.timelineIndex;
    const host = index?.compactDrawerHost;
    if (!host || host.parentNode !== this.root) return;
    if (this.mobileMedia?.matches || this.isTimelineExpanded?.() || this.isTimelineMinimized?.() || !index.isOpen || host.hidden) {
      host.style.removeProperty('left');
      host.style.removeProperty('bottom');
      host.style.removeProperty('--h3cti-max-h');
      return;
    }
    const rootRect = this.root.getBoundingClientRect?.();
    const trackRect = this.track?.getBoundingClientRect?.();
    if (!rootRect || !trackRect || !rootRect.width || !rootRect.height || !trackRect.height) return;
    const gap = 8;
    const barBottom = this.bar?.getBoundingClientRect?.()?.bottom ?? rootRect.top;
    const mainTop = !this.main?.hidden ? this.main?.getBoundingClientRect?.()?.top : null;
    const topBound = Number.isFinite(mainTop) ? Math.max(barBottom, mainTop) : barBottom;
    const bottomOffset = Math.max(gap, Math.round(rootRect.bottom - trackRect.top + gap));
    const availAbove = Math.max(0, Math.floor(trackRect.top - topBound - gap * 2));
    const maxH = Math.min(420, Math.floor(rootRect.height * 0.52), availAbove);
    host.style.removeProperty('left');
    host.style.bottom = `${bottomOffset}px`;
    host.style.setProperty('--h3cti-max-h', `${maxH}px`);
  }

  trackResized() {
    this.positionCompactIndexDrawer();
    const width = this.track.clientWidth;
    if (!this.host || !width || width === this.trackWidth) return;
    this.trackWidth = width;
    if (this.isTimelineExpanded()) {
      if (this.layout.expandedZoom == null) {
        this.applyLaneView();
      } else {
        this.host.editor.expandedTimeline?.onViewportResize?.();
      }
      return;
    }
    this.host.editor.renderTrack();
  }

  // Studio-native Story workspace powered by host.storyClient & host.projectStore

  _updateStoryField(key, value, {typing = false} = {}) {
    const editor = this.host?.editor;
    if (!editor || editor.readOnly?.length) return;
    editor.state.story = parseStoryMeta(editor.state.story ?? defaultStoryMeta());
    if (editor.state.story[key] === value && !typing) {
      if (editor.typingTimer != null) editor.commit(false);
      return;
    }
    editor.state.story[key] = value;
    if (key === 'title') this.refreshProjectTrigger();
    if (typing) editor.typed?.();
    else editor.commit(false);
  }

  _updateBibleStyle(value, {typing = false} = {}) {
    const editor = this.host?.editor;
    if (!editor || editor.readOnly?.length) return;
    const look = String(value ?? '').trim();
    const cur = String(editor.state.bible?.style?.look ?? '').trim();
    if (cur === look && !typing) {
      if (editor.typingTimer != null) editor.commit(false);
      return;
    }
    if (look) {
      editor.state.bible ??= {entities: [], next: 1};
      editor.state.bible.style = {look};
    } else if (editor.state.bible) {
      delete editor.state.bible.style;
    }
    if (typing) editor.typed?.();
    else {
      editor.commit(false);
      editor.cast?.changed?.();
    }
  }

  _applyStoryResultSummary(res) {
    if (!res || typeof res !== 'object') return;
    this._lastStoryResult = {
      cast_changes: res.cast_changes ?? null,
      notes: Array.isArray(res.notes) ? res.notes.filter(Boolean) : [],
      suggestions: Array.isArray(res.suggestions) ? res.suggestions.filter(Boolean) : [],
    };
    this._renderStoryResults();
  }

  _syncStoryProgressRow() {
    if (!this.storyProgressRow) return;
    const hasProgress = Boolean(this.storyProgressBar && !this.storyProgressBar.hidden);
    const hasStatus = Boolean(this.storyStatusEl?.textContent?.trim());
    const hasCast = Boolean(this.storyCastSummaryEl && !this.storyCastSummaryEl.hidden);
    this.storyProgressRow.hidden = !hasProgress && !hasStatus && !hasCast;
  }

  _renderStoryResults() {
    const last = this._lastStoryResult;
    if (this.storyCastSummaryEl) {
      const castText = formatCastChanges(last?.cast_changes);
      setText(this.storyCastSummaryEl, castText ? `Cast: ${castText}` : '');
      this.storyCastSummaryEl.hidden = !castText;
    }
    this._syncStoryProgressRow();
    const renderInto = (box) => {
      if (!box) return;
      const notes = last?.notes ?? [];
      const suggestions = last?.suggestions ?? [];
      box.replaceChildren();
      if (!notes.length && !suggestions.length) {
        box.hidden = true;
        return;
      }
      box.hidden = false;
      if (notes.length) {
        box.append(el('div', 'h3cx-story-results-title', 'Notes'));
        const list = el('ul', 'h3cx-story-notes-list');
        for (const item of notes) list.append(el('li', null, String(item)));
        box.append(list);
      }
      if (suggestions.length) {
        box.append(el('div', 'h3cx-story-results-title', 'Suggested references'));
        const list = el('ul', 'h3cx-story-suggestions-list');
        for (const item of suggestions) {
          if (typeof item === 'string') {
            list.append(el('li', null, item));
            continue;
          }
          const what = String(item?.what || item?.name || 'Reference').trim();
          const detail = [item?.description, item?.why, item?.message].filter(Boolean).join(' — ');
          const clipNums = Array.isArray(item?.boxes) && item.boxes.length ? ` (clips ${item.boxes.join(', ')})` : '';
          list.append(el('li', null, `${detail ? `${what}: ${detail}` : what}${clipNums}`));
        }
        box.append(list);
      }
    };
    renderInto(this.storyResultsEl);
    renderInto(this.storyContinuityResultsEl);
  }

  _hostFromUrl(url) {
    try {
      const parsed = new URL(String(url ?? '').trim());
      return parsed.host || parsed.hostname || '';
    } catch {
      return '';
    }
  }

  showStory(host) {
    if (host === this.story) {
      this.syncStoryTabs();
      return;
    }
    this.returnStory();
    this.story = host;
    if (!host) return;
    const storySession = (this._storySession = (this._storySession ?? 0) + 1);
    const isActiveStory = () => host === this.host && this._storySession === storySession;
    this._lastStoryResult = null;
    this._storyBusy = false;

    const statusEl = this.storyStatusEl = el('p', 'h3cx-note');
    const progressBar = this.storyProgressBar = el('progress');
    progressBar.setAttribute('aria-label', 'Story generation progress');
    progressBar.hidden = true;
    const castSummaryEl = this.storyCastSummaryEl = el('span', 'h3cx-story-cast-summary');
    castSummaryEl.hidden = true;
    const resultsEl = this.storyResultsEl = el('div', 'h3cx-story-results');
    resultsEl.hidden = true;

    const setStatus = (msg, {running = false, current = null, total = null, error = false} = {}) => {
      const displayMsg = msg ? (error ? formatUserError(msg) : String(msg)) : '';
      setText(statusEl, displayMsg);
      setText(this.writerMessage, displayMsg);
      if (running) {
        progressBar.hidden = false;
        if (Number.isFinite(current) && Number.isFinite(total) && total > 0) {
          progressBar.max = total;
          progressBar.value = Math.min(total, Math.max(0, current));
        } else {
          progressBar.removeAttribute('value');
        }
      } else {
        progressBar.hidden = true;
      }
      this._syncStoryProgressRow();
      this._syncActivityVisibility();
      if (displayMsg) {
        this.announcer?.announce(displayMsg, {
          politeness: error ? 'assertive' : 'polite',
          dedupe: !error,
        });
      }
    };

    const readStoryOptions = () => {
      const s = parseStoryMeta(host.editor.state.story ?? defaultStoryMeta());
      const replaceMode = existingModeSelect.value;
      return {
        totalSeconds: s.total_seconds,
        pacing: s.pacing,
        clipCount: s.clip_count,
        replaceExisting: replaceMode === 'replace' ? true : replaceMode === 'keep' ? false : undefined,
        advanced: s.prompt_detail === 'advanced',
        updateCast: !!autoCastInput.checked,
      };
    };

    const runAction = async (busyMsg, runner, doneMsg) => {
      if (this._storyBusy) return;
      this._storyBusy = true;
      syncActionButtons();
      setStatus(busyMsg, {running: true});
      try {
        const res = await runner((v) => {
          const text = v?.progress || v?.message || busyMsg;
          setStatus(text, {running: true, current: v?.current ?? null, total: v?.total ?? null});
        });
        this._applyStoryResultSummary(res);
        const castNote = formatCastChanges(res?.cast_changes);
        const base = typeof doneMsg === 'function' ? doneMsg(res) : doneMsg;
        setStatus(castNote ? `${base} ${castNote}.` : base, {running: false});
        this.refreshNativeStory();
        this.refresh();
      } catch (err) {
        setStatus(formatUserError(err, 'Story request failed. Try again.'), {running: false, error: true});
      } finally {
        this._storyBusy = false;
        syncActionButtons();
      }
    };

    const writeFullBtn = button('Write full story', 'Plan timed clips, create/update Cast, and write every clip prompt in one pass', () => {
      const opts = readStoryOptions();
      return runAction(
        'Planning outline & cast…',
        (onProgress) => (host.runStoryWrite ?? host.runStoryOutline).call(host, {
          ...opts,
          scope: 'full',
          onProgress,
        }),
        (res) => {
          if (Array.isArray(res?.expanded_box_ids)) {
            const count = res.expanded_box_ids.length;
            return count
              ? `Full story written (${count} ${count === 1 ? 'clip' : 'clips'}).`
              : 'Outline updated (no unrendered clips to write).';
          }
          const count = host.editor.state.boxes?.length ?? 0;
          return count ? `Full story written (${count} ${count === 1 ? 'clip' : 'clips'}).` : 'Full story written.';
        },
      );
    }, 'h3ct-primary');

    const outlineBtn = button('Generate outline & cast', 'Plan living per-clip beats and Cast without writing clip prompts yet', () => {
      const opts = readStoryOptions();
      return runAction(
        'Generating outline & cast…',
        (onProgress) => host.runStoryOutline({
          totalSeconds: opts.totalSeconds,
          pacing: opts.pacing,
          clipCount: opts.clipCount,
          replaceExisting: opts.replaceExisting,
          updateCast: opts.updateCast,
          onProgress,
        }),
        'Outline updated.',
      );
    });

    const expandAllBtn = button('Expand all clips', 'Write prompts for every clip whose prompt is still empty', () => {
      const opts = readStoryOptions();
      return runAction(
        'Expanding clips…',
        (onProgress) => {
          if (typeof host.runStoryWrite === 'function') {
            return host.runStoryWrite({
              ...opts,
              scope: 'empty_prompts',
              replaceExisting: false,
              onProgress,
            });
          }
          const box = host.editor.box();
          if (!box) throw new Error('Select a clip first.');
          return host.runStoryExpand(box.id, {advanced: opts.advanced, updateCast: opts.updateCast, onProgress});
        },
        (res) => {
          const count = Array.isArray(res?.expanded_box_ids) ? res.expanded_box_ids.length : 0;
          return count ? `Expanded ${count} ${count === 1 ? 'clip' : 'clips'}.` : 'Clip prompts updated.';
        },
      );
    });

    const rippleBtn = button('Update downstream', 'Rewrite eligible AI-owned unrendered clips marked Story changed', () => {
      const boxes = host.editor.state.boxes ?? [];
      const firstOutdatedIdx = boxes.findIndex((item) => Boolean(item?.story_outdated));
      const anchor = firstOutdatedIdx > 0 ? boxes[firstOutdatedIdx - 1] : (host.editor.box() ?? boxes[0]);
      if (!anchor) { setStatus('Add or generate clips first.'); return; }
      const opts = readStoryOptions();
      return runAction(
        'Updating downstream clips…',
        (onProgress) => host.runStoryRipple(anchor.id, {
          advanced: opts.advanced,
          updateCast: opts.updateCast,
          onProgress,
        }),
        'Downstream clips updated.',
      );
    });

    const cancelBtn = button('Cancel', 'Cancel running story job', () => host.cancelStoryJob?.());
    cancelBtn.hidden = true;

    let checkBtn = null;

    const syncActionButtons = () => {
      const locked = Boolean(host.editor.readOnly?.length);
      const busy = Boolean(this._storyBusy);
      writeFullBtn.disabled = locked || busy;
      outlineBtn.disabled = locked || busy;
      expandAllBtn.disabled = locked || busy;
      rippleBtn.disabled = locked || busy;
      if (checkBtn) checkBtn.disabled = locked || busy;
      cancelBtn.hidden = !busy;
      cancelBtn.disabled = !busy;
    };

    const actionsRow = el('div', 'h3cx-story-actions');
    actionsRow.append(writeFullBtn, outlineBtn, expandAllBtn, rippleBtn, cancelBtn);
    const progressRow = this.storyProgressRow = el('div', 'h3cx-story-progress-row');
    progressRow.hidden = true;
    progressRow.append(progressBar, statusEl, castSummaryEl);
    this.storyEl.replaceChildren(actionsRow, progressRow, resultsEl);

    const form = el('div', 'h3cx-inputs');
    const story = parseStoryMeta(host.editor.state.story ?? defaultStoryMeta());
    const makeField = (label, node) => {
      const wrap = el('label', 'h3cx-field');
      wrap.append(el('span', 'h3cx-label', label), node);
      return wrap;
    };
    const makeSection = (heading, ...children) => {
      const sec = el('section', 'h3cx-story-section');
      sec.append(el('h3', 'h3cx-story-section-head', heading), ...children);
      return sec;
    };

    // Section 1: Premise, Format & Visual Style
    const titleInput = Object.assign(el('input'), {type: 'text', value: story.title, placeholder: 'Untitled story'});
    titleInput.setAttribute('aria-label', 'Story title');
    titleInput.addEventListener('input', () => this._updateStoryField('title', titleInput.value, {typing: true}));
    titleInput.addEventListener('change', () => this._updateStoryField('title', titleInput.value));

    const premiseInput = el('textarea');
    premiseInput.rows = 4;
    premiseInput.placeholder = 'Describe the story, characters, setting, conflict, and visual arc…';
    premiseInput.setAttribute('aria-label', 'Story premise');
    premiseInput.value = story.premise;
    premiseInput.addEventListener('input', () => this._updateStoryField('premise', premiseInput.value, {typing: true}));
    premiseInput.addEventListener('change', () => this._updateStoryField('premise', premiseInput.value));

    const formatInput = Object.assign(el('input'), {
      type: 'text',
      value: story.format,
      placeholder: 'e.g. Short film, Sci-Fi loop, Commercial, Trailer…',
    });
    formatInput.setAttribute('aria-label', 'Story format');
    const formatChips = el('div', 'h3cx-chip-row');
    const formatChipButtons = STORY_FORMAT_PRESETS.map((preset) => {
      const pill = button(preset, `Use “${preset}” format`, () => {
        formatInput.value = preset;
        this._updateStoryField('format', preset);
        syncFormatPills();
      }, 'h3cx-preset-pill');
      formatChips.append(pill);
      return [preset, pill];
    });
    const syncFormatPills = () => {
      const cur = formatInput.value.trim().toLowerCase();
      for (const [preset, pill] of formatChipButtons) {
        pill.setAttribute('aria-pressed', String(cur === preset.toLowerCase()));
      }
    };
    formatInput.addEventListener('input', () => {
      this._updateStoryField('format', formatInput.value, {typing: true});
      syncFormatPills();
    });
    formatInput.addEventListener('change', () => {
      this._updateStoryField('format', formatInput.value);
      syncFormatPills();
    });
    syncFormatPills();
    const formatWrap = el('div', 'h3cx-field');
    formatWrap.append(el('span', 'h3cx-label', 'Format / genre'), formatInput, formatChips);

    const visualStyleInput = el('textarea');
    visualStyleInput.rows = 2;
    visualStyleInput.placeholder = 'Shared look synced with Cast (medium, light, palette — avoid unsolicited film grain/vignette)';
    visualStyleInput.value = host.editor.state.bible?.style?.look ?? '';
    visualStyleInput.addEventListener('input', () => this._updateBibleStyle(visualStyleInput.value, {typing: true}));
    visualStyleInput.addEventListener('change', () => this._updateBibleStyle(visualStyleInput.value));

    const visualStyleField = makeField('Visual style (synced with Cast)', visualStyleInput);
    bindLabeledControl({label: visualStyleField, control: visualStyleInput});

    const premiseSection = makeSection(
      'Premise & creative direction',
      makeField('Title', titleInput),
      makeField('Premise', premiseInput),
      formatWrap,
      visualStyleField,
    );

    // Section 2: Duration, Pacing & Detail
    const durationInput = Object.assign(el('input'), {
      type: 'number',
      min: '0',
      max: '600',
      step: '5',
      value: String(story.total_seconds ?? 0),
    });
    durationInput.setAttribute('aria-label', 'Target duration (s)');
    durationInput.title = 'Target total duration in seconds (0 = Auto up to 60s, max 600s)';

    const durationPills = el('div', 'h3cx-chip-row');
    const durationButtons = DURATION_PRESETS.map(([sec, lbl]) => {
      const pill = button(lbl, sec ? `Set target duration to ${sec} seconds` : 'Let AI choose duration automatically', () => {
        durationInput.value = String(sec);
        this._updateStoryField('total_seconds', sec);
        syncDurationUI();
      }, 'h3cx-preset-pill');
      durationPills.append(pill);
      return [sec, pill];
    });
    const durationEstimateEl = el('p', 'h3cx-note h3cx-story-estimate', '');

    const pacingSelect = el('select');
    pacingSelect.setAttribute('aria-label', 'Pacing');
    for (const [val, lbl] of PACING_OPTIONS) {
      pacingSelect.append(Object.assign(el('option', null, lbl), {value: val}));
    }
    pacingSelect.value = story.pacing;

    const clipCountInput = Object.assign(el('input'), {
      type: 'number',
      min: '0',
      max: '100',
      step: '1',
      value: String(story.clip_count ?? 0),
    });
    clipCountInput.title = 'Optional exact number of clips to plan (0 = Auto)';

    const existingModeSelect = el('select');
    existingModeSelect.setAttribute('aria-label', 'Existing clips');
    existingModeSelect.title = 'Auto adapts unrendered clip structure to target duration/clip count while keeping rendered clips untouched; Replace all unrendered replans all unrendered clips; Keep clip structure keeps existing clip count and lengths.';
    for (const [val, lbl] of EXISTING_CLIP_MODES) {
      existingModeSelect.append(Object.assign(el('option', null, lbl), {value: val}));
    }
    existingModeSelect.value = 'auto';

    const promptDetailSelect = el('select');
    promptDetailSelect.setAttribute('aria-label', 'Prompt detail');
    for (const [val, lbl] of PROMPT_DETAIL_OPTIONS) {
      promptDetailSelect.append(Object.assign(el('option', null, lbl), {value: val}));
    }
    promptDetailSelect.value = story.prompt_detail;

    const autoCastInput = Object.assign(el('input'), {type: 'checkbox', checked: true});
    const autoCastRow = el('label', 'h3cx-ai-check');
    autoCastRow.append(autoCastInput, el('span', null, 'Auto-create & update Cast'));
    bindLabeledControl({
      label: autoCastRow,
      control: autoCastInput,
    });

    const syncDurationUI = () => {
      const sec = Math.min(600, Math.max(0, Math.round(Number(durationInput.value) || 0)));
      const clips = Math.min(100, Math.max(0, Math.round(Number(clipCountInput.value) || 0)));
      for (const [presetSec, pill] of durationButtons) {
        pill.setAttribute('aria-pressed', String(sec === presetSec));
      }
      setText(durationEstimateEl, estimateStoryHint(sec, pacingSelect.value, clips));
    };

    durationInput.addEventListener('input', () => {
      const sec = Math.min(600, Math.max(0, Math.round(Number(durationInput.value) || 0)));
      this._updateStoryField('total_seconds', sec, {typing: true});
      syncDurationUI();
    });
    durationInput.addEventListener('change', () => {
      const sec = Math.min(600, Math.max(0, Math.round(Number(durationInput.value) || 0)));
      durationInput.value = String(sec);
      this._updateStoryField('total_seconds', sec);
      syncDurationUI();
    });
    pacingSelect.addEventListener('change', () => {
      this._updateStoryField('pacing', pacingSelect.value);
      syncDurationUI();
    });
    clipCountInput.addEventListener('input', () => {
      const clips = Math.min(100, Math.max(0, Math.round(Number(clipCountInput.value) || 0)));
      this._updateStoryField('clip_count', clips, {typing: true});
      syncDurationUI();
    });
    clipCountInput.addEventListener('change', () => {
      const clips = Math.min(100, Math.max(0, Math.round(Number(clipCountInput.value) || 0)));
      clipCountInput.value = String(clips);
      this._updateStoryField('clip_count', clips);
      syncDurationUI();
    });
    promptDetailSelect.addEventListener('change', () => {
      this._updateStoryField('prompt_detail', promptDetailSelect.value);
    });
    syncDurationUI();

    const durationWrap = el('div', 'h3cx-field');
    const durationRow = el('div', 'h3cx-duration-row');
    durationRow.append(durationInput, durationPills);
    durationWrap.append(el('span', 'h3cx-label', 'Target duration (s)'), durationRow, durationEstimateEl);

    const clipCountField = makeField('Target clips (0 = Auto)', clipCountInput);
    bindLabeledControl({label: clipCountField, control: clipCountInput, description: clipCountInput.title});
    const pacingGrid = el('div', 'h3cx-story-grid');
    pacingGrid.append(
      makeField('Pacing', pacingSelect),
      clipCountField,
      makeField('Existing clips', existingModeSelect),
      makeField('Prompt detail', promptDetailSelect),
    );
    const pacingSection = makeSection('Duration, pacing & detail', durationWrap, pacingGrid, autoCastRow);

    // Section 3: Dialogue, Audio, Rules, Template & Idea Images
    const dialogueModeSelect = el('select');
    dialogueModeSelect.setAttribute('aria-label', 'Dialogue mode');
    for (const [val, lbl] of DIALOGUE_MODES) {
      dialogueModeSelect.append(Object.assign(el('option', null, lbl), {value: val}));
    }
    dialogueModeSelect.value = story.dialogue_mode;
    dialogueModeSelect.addEventListener('change', () => this._updateStoryField('dialogue_mode', dialogueModeSelect.value));

    const dialogueLangInput = Object.assign(el('input'), {
      type: 'text',
      value: story.dialogue_language,
      placeholder: 'e.g. English',
    });
    dialogueLangInput.setAttribute('aria-label', 'Dialogue language');
    dialogueLangInput.addEventListener('input', () => this._updateStoryField('dialogue_language', dialogueLangInput.value, {typing: true}));
    dialogueLangInput.addEventListener('change', () => this._updateStoryField('dialogue_language', dialogueLangInput.value));

    const audioMoodInput = Object.assign(el('input'), {
      type: 'text',
      value: story.audio_mood,
      placeholder: 'e.g. rain ambience, tense low synth',
    });
    audioMoodInput.addEventListener('input', () => this._updateStoryField('audio_mood', audioMoodInput.value, {typing: true}));
    audioMoodInput.addEventListener('change', () => this._updateStoryField('audio_mood', audioMoodInput.value));

    const audioMoodField = makeField('Audio / music mood', audioMoodInput);
    bindLabeledControl({label: audioMoodField, control: audioMoodInput});
    const audioGrid = el('div', 'h3cx-story-grid-3');
    audioGrid.append(
      makeField('Dialogue', dialogueModeSelect),
      makeField('Language', dialogueLangInput),
      audioMoodField,
    );

    const rulesInput = el('textarea');
    rulesInput.rows = 2;
    rulesInput.placeholder = 'Optional camera rules, tone constraints, or continuity guidelines…';
    rulesInput.setAttribute('aria-label', 'Story rules');
    rulesInput.value = story.rules;
    rulesInput.addEventListener('input', () => this._updateStoryField('rules', rulesInput.value, {typing: true}));
    rulesInput.addEventListener('change', () => this._updateStoryField('rules', rulesInput.value));

    const templateField = el('div', 'h3cx-field');
    const templateEl = templateRow({
      label: 'Saved template',
      value: story.template,
      load: () => host.storyClient?.getTemplates?.() ?? Promise.resolve({folder: '', templates: [], examples: []}),
    }, (val) => this._updateStoryField('template', val));
    templateField.append(el('span', 'h3cx-label', 'Template'), templateEl);

    const ideaListeners = [];
    const ideaInputModel = {
      value: JSON.stringify(story.idea_images ?? []),
      read: () => JSON.stringify(host.editor.state.story?.idea_images ?? []),
      viewUrl: (file) => host.viewUrl?.(file) ?? host.editor?.host?.viewUrl?.(file) ?? '',
      busy: () => Boolean(this._storyBusy || host.editor.readOnly?.length),
      upload: async (files) => {
        const uploader = host.uploadPicture
          ? (file) => host.uploadPicture(file)
          : host.editor?.host?.uploadPicture
            ? (file) => host.editor.host.uploadPicture(file)
            : null;
        if (!uploader) throw new Error('Image upload is unavailable in this host.');
        const uploaded = [];
        for (const file of files) {
          const item = await uploader(file);
          if (item?.file) uploaded.push({label: file.name || item.file.filename, file: item.file});
        }
        return uploaded;
      },
      onChange: (fn) => ideaListeners.push(fn),
    };
    const ideaField = el('div', 'h3cx-field');
    const ideaRow = ideaImagesRow(ideaInputModel, (rawJson) => {
      try {
        const parsed = JSON.parse(rawJson || '[]');
        if (Array.isArray(parsed)) this._updateStoryField('idea_images', parsed);
      } catch { /* ignore invalid JSON */ }
    });
    ideaField.append(el('span', 'h3cx-label', 'Idea / mood images'), ideaRow);

    const directionSection = makeSection(
      'Dialogue, audio, rules & inspiration',
      audioGrid,
      makeField('Story rules', rulesInput),
      templateField,
      ideaField,
    );

    const aiBox = el('details', 'h3cx-story-section');
    aiBox.append(el('summary', null, 'AI Provider & Settings'));
    const aiBody = el('div', 'h3cx-inputs');
    const backendNote = el('p', 'h3cx-note', 'Loading AI settings…');
    const setBackendStatus = (options) => renderAsyncStatus(backendNote, {hiddenWhenEmpty: false, ...options});
    const dirtyAiFields = new Set();
    const aiSettingsLock = createAsyncLock();
    const backendRevealWrap = el('div', 'h3c-socket-callout-actions');
    const backendRevealBtn = button(
      OPTIONAL_SOCKET_COPY.text_generator.revealLabel,
      OPTIONAL_SOCKET_COPY.text_generator.revealTooltip,
      () => host.revealOptionalSocket?.('text_generator'),
      'h3ct-primary h3c-socket-reveal-btn',
    );
    backendRevealWrap.append(backendRevealBtn);
    const syncBackendReveal = () => {
      const canReveal = typeof host.revealOptionalSocket === 'function' && !host.hasTextGenerator?.();
      const wantsLocal = backendSelect.value !== 'http' || !urlInput.value.trim();
      backendRevealWrap.hidden = !(canReveal && wantsLocal);
    };
    backendRevealWrap.hidden = true;
    const backendSelect = el('select');
    backendSelect.setAttribute('aria-label', 'AI provider');
    for (const [val, lbl] of [['auto', 'Auto (ComfyUI node if wired, else external AI)'], ['comfy_node', 'ComfyUI Generate Text node'], ['http', 'External AI service (OpenAI-compatible)']]) {
      backendSelect.append(Object.assign(el('option', null, lbl), {value: val}));
    }
    const urlInput = Object.assign(el('input'), {type: 'text', placeholder: 'http://localhost:1234/v1'});
    urlInput.setAttribute('aria-label', 'API URL');
    const modelInput = Object.assign(el('input'), {type: 'text', placeholder: 'Model ID'});
    modelInput.setAttribute('aria-label', 'Model ID');
    const keyInput = Object.assign(el('input'), {type: 'password', placeholder: 'API key (saved by host)'});
    keyInput.setAttribute('aria-label', 'API key');
    const keyStatus = el('span', 'h3cx-note', 'No API key saved');
    let savedHosts = [];
    let settingsHost = '';
    let settingsHasKey = false;
    const syncKeyStatus = () => {
      const currentHost = this._hostFromUrl(urlInput.value) || settingsHost;
      const hasKey = Boolean(
        (currentHost && savedHosts.includes(currentHost))
        || (settingsHasKey && (!currentHost || currentHost === settingsHost)),
      );
      setText(keyStatus, hasKey ? (currentHost ? `API key saved for ${currentHost}` : 'API key saved') : 'No API key saved');
      forgetKeyBtn.hidden = !hasKey;
    };
    const forgetKeyBtn = button('Forget key', 'Remove the saved API key for this host', () => runAsyncAction({
      button: forgetKeyBtn,
      busyLabel: 'Forgetting…',
      lock: aiSettingsLock,
    }, async () => {
      const baseUrl = urlInput.value.trim() || (settingsHost ? `https://${settingsHost}` : '');
      if (!baseUrl || !host.storyClient?.saveApiKey) return;
      try {
        const res = await host.storyClient.saveApiKey(baseUrl, '');
        if (!isActiveStory()) return;
        aiSettingsResource.invalidate();
        const removedHost = this._hostFromUrl(baseUrl) || settingsHost;
        if (Array.isArray(res?.hosts)) savedHosts = [...res.hosts];
        else if (removedHost) savedHosts = savedHosts.filter((h) => h !== removedHost);
        settingsHasKey = false;
        keyInput.value = '';
        syncKeyStatus();
        setBackendStatus({message: removedHost ? `Forgot API key for ${removedHost}.` : 'API key forgotten.', showRetry: false});
      } catch (err) {
        if (!isActiveStory()) return;
        aiSettingsResource.invalidate();
        setBackendStatus({error: err, fallbackError: 'Could not remove the saved API key.', showRetry: false, role: 'alert'});
      }
    }));
    forgetKeyBtn.hidden = true;
    const keyMeta = el('div', 'h3cx-key-meta');
    keyMeta.append(keyStatus, forgetKeyBtn);

    const picturesInput = Object.assign(el('input'), {type: 'checkbox', checked: true});
    const picCheck = el('label', 'h3cx-ai-check');
    picCheck.append(picturesInput, el('span', null, 'Send pictures'));

    const thinkingSelect = el('select');
    thinkingSelect.setAttribute('aria-label', 'Thinking effort');
    for (const [val, lbl] of THINKING_EFFORTS) {
      thinkingSelect.append(Object.assign(el('option', null, lbl), {value: val}));
    }
    thinkingSelect.value = 'off';
    const thinkingField = makeField('Thinking effort', thinkingSelect);

    const aiOptions = el('div', 'h3cx-ai-options');
    aiOptions.append(picCheck, thinkingField);

    const chunkMediaModeSelect = el('select');
    for (const [val, lbl] of CHUNK_MEDIA_MODES) {
      chunkMediaModeSelect.append(Object.assign(el('option', null, lbl), {value: val}));
    }
    chunkMediaModeSelect.value = 'auto';
    const chunkMediaField = el('label', 'h3cx-field');
    chunkMediaField.append(el('span', 'h3cx-label', 'Chunk AI media mode'), chunkMediaModeSelect);
    bindLabeledControl({label: chunkMediaField, control: chunkMediaModeSelect, description: 'Chunk media mode'});
    const chunkMediaRouteCaption = el('p', 'h3cx-note h3cx-chunk-media-route', formatMediaRouteCaption(null, 'auto'));

    const applyAiResponse = (res) => {
      if (!isActiveStory() || !res?.settings) return;
      const s = res.settings;
      host.setAiHttpReady?.(Boolean(s.base_url?.trim() && s.model?.trim()));
      this.renderNavigation();
      if (!dirtyAiFields.has('preferred_backend')) {
        backendSelect.value = this._userToggledBackend ?? (s.preferred_backend || 'auto');
      }
      if (!dirtyAiFields.has('base_url') && document.activeElement !== urlInput) urlInput.value = s.base_url || '';
      if (!dirtyAiFields.has('model') && document.activeElement !== modelInput) modelInput.value = s.model || '';
      const pictures = s.pictures ?? s.send_pictures;
      if (!dirtyAiFields.has('pictures')) picturesInput.checked = pictures !== false;
      if (!dirtyAiFields.has('thinking') && document.activeElement !== thinkingSelect) thinkingSelect.value = normalizeThinkingEffort(s.thinking);
      const savedMode = CHUNK_MEDIA_MODES.some(([id]) => id === s.chunk_media_mode) ? s.chunk_media_mode : 'auto';
      if (!dirtyAiFields.has('chunk_media_mode') && document.activeElement !== chunkMediaModeSelect) chunkMediaModeSelect.value = savedMode;
      const route = res.chunk_media_route ?? res.media_route ?? null;
      setText(chunkMediaRouteCaption, formatMediaRouteCaption(route, chunkMediaModeSelect.value));
      this.patchInspector?.syncDefaultMediaMode?.(savedMode, route);
      this.host?.editor?.syncReviseMediaMode?.(savedMode, route);
      savedHosts = Array.isArray(res.hosts) ? [...res.hosts] : [];
      settingsHost = typeof res.host === 'string' && res.host ? res.host : this._hostFromUrl(s.base_url);
      settingsHasKey = Boolean(res.has_key);
      syncKeyStatus();
      const chosen = dirtyAiFields.has('preferred_backend')
        ? backendSelect.value
        : (this._userToggledBackend ?? res.active_backend ?? backendSelect.value);
      setBackendStatus({
        message: chosen === 'http' && !urlInput.value.trim()
          ? 'External AI service selected — enter a server URL and model, then click Save AI settings.'
          : `Active AI provider: ${chosen === 'comfy_node' ? 'ComfyUI Generate Text node' : 'External AI service'}`,
        showRetry: false,
      });
      syncBackendReveal();
    };

    urlInput.addEventListener('input', () => { dirtyAiFields.add('base_url'); syncKeyStatus(); syncBackendReveal(); });
    urlInput.addEventListener('change', () => { dirtyAiFields.add('base_url'); syncKeyStatus(); syncBackendReveal(); });
    modelInput.addEventListener('input', () => { dirtyAiFields.add('model'); });
    modelInput.addEventListener('change', () => { dirtyAiFields.add('model'); });
    picturesInput.addEventListener('change', () => { dirtyAiFields.add('pictures'); });
    thinkingSelect.addEventListener('change', () => { dirtyAiFields.add('thinking'); });
    chunkMediaModeSelect.addEventListener('change', () => {
      dirtyAiFields.add('chunk_media_mode');
      setText(chunkMediaRouteCaption, formatMediaRouteCaption(null, chunkMediaModeSelect.value));
    });
    backendSelect.addEventListener('change', () => {
      dirtyAiFields.add('preferred_backend');
      this._userToggledBackend = backendSelect.value;
      setBackendStatus({
        message: backendSelect.value === 'http' && !urlInput.value.trim()
          ? 'External AI service selected — enter a server URL and model, then click Save AI settings.'
          : `Selected AI provider: ${backendSelect.value === 'comfy_node' ? 'ComfyUI Generate Text node' : backendSelect.value === 'http' ? 'External AI service' : 'Auto'}`,
        showRetry: false,
      });
      syncBackendReveal();
    });

    const saveAiBtn = button('Save AI settings', 'Save Studio AI settings', () => runAsyncAction({
      button: saveAiBtn,
      busyLabel: 'Saving…',
      lock: aiSettingsLock,
    }, async () => {
      const payload = {
        preferred_backend: backendSelect.value,
        base_url: urlInput.value.trim(),
        model: modelInput.value.trim(),
        pictures: !!picturesInput.checked,
        thinking: thinkingSelect.value,
        chunk_media_mode: chunkMediaModeSelect.value,
      };
      aiSettingsResource.invalidate();
      let saved;
      try {
        saved = await host.storyClient.saveSettings(payload);
      } catch (err) {
        if (!isActiveStory()) return;
        aiSettingsResource.invalidate();
        setBackendStatus({error: err, fallbackError: 'Could not save AI settings.', showRetry: false, role: 'alert'});
        return;
      }
      if (!isActiveStory()) return;

      if (backendSelect.value === payload.preferred_backend) {
        dirtyAiFields.delete('preferred_backend');
        if (this._userToggledBackend === payload.preferred_backend) this._userToggledBackend = null;
      }
      if (urlInput.value.trim() === payload.base_url) dirtyAiFields.delete('base_url');
      if (modelInput.value.trim() === payload.model) dirtyAiFields.delete('model');
      if (!!picturesInput.checked === payload.pictures) dirtyAiFields.delete('pictures');
      if (thinkingSelect.value === payload.thinking) dirtyAiFields.delete('thinking');
      if (chunkMediaModeSelect.value === payload.chunk_media_mode) dirtyAiFields.delete('chunk_media_mode');

      const reconcileSaved = (response) => {
        if (!isActiveStory()) return;
        if (response?.settings) {
          applyAiResponse(response);
          aiSettingsResource.setData(response);
        } else {
          host.setAiHttpReady?.(Boolean(payload.base_url && payload.model));
          this.renderNavigation();
          syncKeyStatus();
        }
      };

      let fallbackSaved = saved;
      const trimmedKey = keyInput.value.trim();
      if (trimmedKey && payload.base_url) {
        try {
          const keyRes = await host.storyClient.saveApiKey(payload.base_url, trimmedKey);
          if (!isActiveStory()) return;
          keyInput.value = '';
          const savedHost = this._hostFromUrl(payload.base_url);
          const mergedHosts = Array.isArray(keyRes?.hosts)
            ? [...keyRes.hosts]
            : [...new Set([...savedHosts, ...(savedHost ? [savedHost] : [])])];
          savedHosts = mergedHosts;
          settingsHasKey = true;
          if (fallbackSaved && typeof fallbackSaved === 'object') {
            fallbackSaved = {
              ...fallbackSaved,
              hosts: mergedHosts,
              host: fallbackSaved.host || savedHost,
              has_key: true,
            };
          }
        } catch (keyErr) {
          if (!isActiveStory()) return;
          if (host.storyClient?.loadSettings) {
            const fresh = await host.storyClient.loadSettings({
              project_id: host.projectStore?.projectId || undefined,
              timeline_id: host.node?.id != null ? String(host.node.id) : undefined,
            }).catch(() => fallbackSaved);
            if (!isActiveStory()) return;
            reconcileSaved(fresh);
          } else {
            reconcileSaved(fallbackSaved);
          }
          setBackendStatus({
            message: `AI settings saved, but the API key could not be saved: ${formatUserError(keyErr, 'Please try again.')}`,
            showRetry: false,
            role: 'alert',
          });
          return;
        }
      }

      if (host.storyClient?.loadSettings) {
        const fresh = await host.storyClient.loadSettings({
          project_id: host.projectStore?.projectId || undefined,
          timeline_id: host.node?.id != null ? String(host.node.id) : undefined,
        }).catch(() => fallbackSaved);
        if (!isActiveStory()) return;
        reconcileSaved(fresh);
      } else {
        reconcileSaved(fallbackSaved);
      }
      setBackendStatus({message: 'AI settings saved.', showRetry: false});
    }));
    aiBody.append(backendNote, backendRevealWrap, backendSelect, urlInput, modelInput, keyInput, keyMeta, aiOptions, chunkMediaField, chunkMediaRouteCaption, saveAiBtn);
    aiBox.append(aiBody);

    form.append(premiseSection, pacingSection, directionSection, aiBox);
    this.storyPage.replaceChildren(form);

    const aiSettingsResource = createAsyncResource({
      isAvailable: () => typeof host.storyClient?.loadSettings === 'function',
      fallbackError: 'Could not load AI settings.',
      load: async () => host.storyClient?.loadSettings?.({
        project_id: host.projectStore?.projectId || undefined,
        timeline_id: host.node?.id != null ? String(host.node.id) : undefined,
      }),
    });

    const reloadAiSettings = ({force = false} = {}) => {
      if (!isActiveStory()) return Promise.resolve(undefined);
      if (typeof host.storyClient?.loadSettings !== 'function') {
        aiSettingsResource.reset();
        setBackendStatus({
          message: formatUnwiredSocketGuidance('text_generator', 'storyBackendFallback'),
          showRetry: false,
        });
        syncBackendReveal();
        return Promise.resolve(undefined);
      }
      setBackendStatus({message: 'Loading AI settings…', showRetry: false});
      const pending = aiSettingsResource.load(undefined, {force: true});
      const reqGen = aiSettingsResource.generation;
      return pending.then((res) => {
        if (!isActiveStory() || !aiSettingsResource.isCurrent(reqGen)) return undefined;
        if (aiSettingsResource.status === 'error') {
          setBackendStatus({
            prefix: 'Could not load AI settings: ',
            resource: aiSettingsResource,
            showRetry: true,
            onRetry: () => reloadAiSettings({force}),
          });
          syncBackendReveal();
          return undefined;
        }
        if (res) {
          if (force) {
            dirtyAiFields.clear();
            this._userToggledBackend = null;
          }
          applyAiResponse(res);
        }
        return res;
      });
    };
    this._storyAiControls = {
      backendSelect, urlInput, modelInput, keyInput, picturesInput, thinkingSelect,
      chunkMediaModeSelect, chunkMediaRouteCaption, forgetKeyBtn, saveAiBtn, keyStatus, backendNote,
      backendRevealWrap, backendRevealBtn, syncBackendReveal,
      templateEl, visualStyleInput, existingModeSelect, autoCastInput,
      syncDurationUI, syncFormatPills, syncActionButtons,
      refreshIdeaImages: () => ideaListeners.forEach((fn) => fn()),
      readStoryOptions,
      runAction,
      reload: reloadAiSettings,
      aiSettingsResource,
    };
    reloadAiSettings();

    this.storyOutlineList = el('div', 'h3cx-beat-list');
    this.storyPanes.outline.replaceChildren(this.outlineEmpty, this.storyOutlineList);

    const notesInput = el('textarea');
    notesInput.rows = 4;
    notesInput.placeholder = 'Continuity notes carried across clips…';
    notesInput.setAttribute('aria-label', 'Continuity notes');
    notesInput.value = story.continuity_notes;
    notesInput.addEventListener('input', () => this._updateStoryField('continuity_notes', notesInput.value, {typing: true}));
    notesInput.addEventListener('change', () => this._updateStoryField('continuity_notes', notesInput.value));
    checkBtn = button('Check rendered clips', 'Run continuity check on rendered clips', () => {
      if (this._storyBusy) return;
      return runAsyncAction({
        button: checkBtn,
        busyLabel: 'Checking…',
        onBusyChange: (active) => {
          this._storyBusy = active;
          syncActionButtons();
        },
      }, async () => {
        setStatus('Checking rendered clips…', {running: true});
        try {
          await host.runCheck(null, (v) => setStatus(v?.progress || 'Checking clips…', {running: true}));
          setStatus('Continuity check finished.', {running: false});
        } catch (err) {
          setStatus(err?.message ?? String(err), {running: false, error: true});
        }
      });
    });
    this.storyContinuityResultsEl = el('div', 'h3cx-story-results');
    this.storyContinuityResultsEl.hidden = true;
    this.storyPanes.continuity.replaceChildren(
      makeField('Continuity notes', notesInput),
      checkBtn,
      this.storyContinuityResultsEl,
    );

    this._storyInputs = {
      title: titleInput,
      premise: premiseInput,
      format: formatInput,
      rules: rulesInput,
      total_seconds: durationInput,
      pacing: pacingSelect,
      clip_count: clipCountInput,
      dialogue_mode: dialogueModeSelect,
      dialogue_language: dialogueLangInput,
      audio_mood: audioMoodInput,
      prompt_detail: promptDetailSelect,
      continuity_notes: notesInput,
    };

    this.storySavedList = el('div');
    this.storyPanes.saved.replaceChildren(this.storySavedList);
    syncActionButtons();
    this.refreshProjectActions();
    this.refreshNativeStory({ checkpoints: false });
  }

  _insertOutlineClipAfter(index) {
    const editor = this.host?.editor;
    if (!editor || editor.readOnly?.length || editor.promptDraftsReady?.() === false) return;
    const state = editor.state;
    const context = editor.host?.context?.() ?? 39;
    if (tracks.enabled(state) && editor.trackEditor) {
      editor.trackEditor.mutate((st) => {
        const refBox = st.boxes[index];
        const trackId = refBox?.track ?? st.tracks?.find((t) => t.type === 'video')?.id ?? tracks.addTrack(st, 'video');
        const start = refBox ? (refBox.start ?? 0) + tracks.visibleLength(refBox) : tracks.durationFrames(st);
        const continues = !!refBox && !refBox.layers?.length;
        const frames = defaultFrames(!continues, context);
        const nextBox = {
          id: newId(st),
          track: trackId,
          start,
          frames,
          cut: !continues,
          memory: st.bible ? 'cast' : 'scene',
          prompt: '',
          seed: newSeed(),
          first: '',
          last: '',
        };
        for (const other of st.boxes) {
          if (other.track === trackId && other.start >= start) other.start += frames;
        }
        st.boxes.splice(index + 1, 0, nextBox);
        return nextBox.id;
      });
    } else {
      const ripple = editor.rippleMarkers !== false;
      const beforeMarkers = ripple && state.markers?.length ? snapshotClipPlacements(state) : null;
      const addedIdx = addBox(state, context);
      const [added] = state.boxes.splice(addedIdx, 1);
      state.boxes.splice(index + 1, 0, added);
      if (beforeMarkers) reconcileMarkers(state, beforeMarkers, { ripple });
      else if (state.markers?.length) clampMarkers(state);
      editor.select(index + 1);
      editor.commit(true);
    }
    this.refreshNativeStory({checkpoints: false});
  }

  _renderOutlineCards() {
    const host = this.host;
    const editor = host?.editor;
    if (!editor || !this.storyOutlineList) return 0;
    const boxes = editor.state.boxes ?? [];
    const locked = Boolean(editor.readOnly?.length);
    const entities = Array.isArray(editor.state.bible?.entities) ? editor.state.bible.entities : [];
    const entityById = new Map(entities.map((e) => [e.id, e]));
    let count = 0;
    for (const box of boxes) if ((box.beat || '').trim()) count += 1;

    // Avoid tearing down the outline while the user is actively typing inside a beat textarea.
    const active = typeof document !== 'undefined' ? document.activeElement : null;
    if (active && active.tagName === 'TEXTAREA' && this.storyOutlineList.contains(active)) {
      this._syncOutlineBadgesInPlace(boxes);
      return count;
    }

    this.storyOutlineList.replaceChildren();
    boxes.forEach((box, index) => {
      const card = el('article', `h3cx-beat-card${box.story_outdated ? ' is-outdated' : ''}`);
      card.dataset.boxId = box.id;

      const head = el('div', 'h3cx-beat-head');
      const numBtn = button(`Clip ${index + 1}`, `Select Clip ${index + 1} in the Inspector`, () => this.selectStoryBox(box.id), 'h3cx-beat-num');
      const frames = visibleFrames(editor.state, index);
      const secText = `${(frames / FPS).toFixed(1)}s · ${frames}f`;
      const durPill = el('span', 'h3cx-beat-pill', secText);
      const jKind = index === 0 ? 'Opening' : (JOIN_BADGE_LABELS[joinKind(box)] ?? 'Continue');
      const joinPill = el('span', 'h3cx-beat-pill', jKind);
      const hasPrompt = Boolean((box.prompt || '').trim());
      const statePill = el(
        'span',
        `h3cx-beat-pill ${box.story_outdated ? 'is-warn' : hasPrompt ? 'is-ready' : ''}`.trim(),
        box.story_outdated ? 'Story changed' : hasPrompt ? 'Prompt ready' : 'Beat only',
      );
      statePill.dataset.role = 'state-pill';

      const actions = el('span', 'h3cx-beat-actions');
      const expandOne = decorateIcon(button('', '', () => {
        const opts = this._storyAiControls?.readStoryOptions?.() ?? {advanced: false, updateCast: true};
        this._handleClipStoryAction({
          action: 'expand',
          boxId: box.id,
          index,
          advanced: opts.advanced,
          updateCast: opts.updateCast,
        });
      }), 'wand', `Expand Clip ${index + 1} beat with AI`);
      expandOne.disabled = locked || Boolean(this._storyBusy);
      const selectOne = decorateIcon(button('', '', () => this.selectStoryBox(box.id)), 'promote', `Inspect Clip ${index + 1}`);
      const insertAfter = decorateIcon(button('', '', () => this._insertOutlineClipAfter(index)), 'plus', `Insert clip after Clip ${index + 1}`);
      insertAfter.disabled = locked;
      const deleteOne = decorateIcon(button('', '', () => {
        if (locked || editor.promptDraftsReady?.() === false) return;
        editor.select(index);
        editor.remove();
        this.refreshNativeStory({checkpoints: false});
      }, 'h3cx-beat-delete'), 'trash', `Delete Clip ${index + 1}`);
      deleteOne.disabled = locked;
      actions.append(expandOne, selectOne, insertAfter, deleteOne);
      head.append(numBtn, durPill, joinPill, statePill, actions);

      const boxId = box.id;
      const beatInput = el('textarea');
      beatInput.rows = 2;
      beatInput.disabled = locked;
      beatInput.placeholder = `What happens in Clip ${index + 1}…`;
      beatInput.setAttribute('aria-label', `Clip ${index + 1} beat`);
      beatInput.value = box.beat ?? '';
      beatInput.addEventListener('input', () => {
        const liveBox = editor.state.boxes.find((b) => b.id === boxId);
        if (!liveBox || (liveBox.beat ?? '') === beatInput.value) return;
        liveBox.beat = beatInput.value;
        markDownstreamOutdated(editor.state, boxId);
        this._syncOutlineBadgesInPlace(editor.state.boxes);
        editor.syncStoryBeat?.();
        editor.typed?.();
      });
      beatInput.addEventListener('change', () => {
        const liveBox = editor.state.boxes.find((b) => b.id === boxId);
        if (!liveBox) return;
        const changed = (liveBox.beat ?? '') !== beatInput.value;
        if (changed) {
          liveBox.beat = beatInput.value;
          markDownstreamOutdated(editor.state, boxId);
        }
        if (changed || editor.typingTimer != null) {
          editor.commit(false);
          this._syncOutlineBadgesInPlace(editor.state.boxes);
          editor.syncStoryBeat?.();
          this.syncStoryTabs();
        }
      });

      card.append(head, beatInput);

      const boundIds = new Set([
        ...(Array.isArray(box.schedule?.entities) ? box.schedule.entities : []),
        ...(box.schedule?.place ? [box.schedule.place] : []),
        ...Object.values(box.cast ?? {}),
      ]);
      const boundEntities = [...boundIds].map((id) => entityById.get(id)).filter(Boolean);
      if (boundEntities.length) {
        const castRow = el('div', 'h3cx-beat-cast');
        for (const entity of boundEntities) {
          castRow.append(button(entity.name, `Open ${entity.name} on the Cast page`, () => editor.cast?.open?.(entity.id)));
        }
        card.append(castRow);
      }

      this.storyOutlineList.append(card);
    });
    return count;
  }

  _syncOutlineBadgesInPlace(boxes) {
    if (!this.storyOutlineList) return;
    const byId = new Map((boxes ?? []).map((b) => [b.id, b]));
    for (const card of this.storyOutlineList.children) {
      const box = byId.get(card.dataset?.boxId);
      if (!box) continue;
      card.classList?.toggle?.('is-outdated', Boolean(box.story_outdated));
      const pill = card.querySelector?.('[data-role="state-pill"]');
      if (pill) {
        const hasPrompt = Boolean((box.prompt || '').trim());
        pill.className = `h3cx-beat-pill ${box.story_outdated ? 'is-warn' : hasPrompt ? 'is-ready' : ''}`.trim();
        setText(pill, box.story_outdated ? 'Story changed' : hasPrompt ? 'Prompt ready' : 'Beat only');
      }
    }
  }

  refreshNativeStory({ checkpoints = true } = {}) {
    const host = this.host;
    if (!host || !this.storyOutlineList) return;
    const story = parseStoryMeta(host.editor.state.story ?? defaultStoryMeta());
    for (const [key, input] of Object.entries(this._storyInputs ?? {})) {
      if (!input || document.activeElement === input) continue;
      const val = story[key];
      input.value = val == null ? '' : String(val);
    }
    const styleInput = this._storyAiControls?.visualStyleInput;
    if (styleInput && document.activeElement !== styleInput) {
      styleInput.value = host.editor.state.bible?.style?.look ?? '';
    }
    this._storyAiControls?.templateEl?.setValue?.(story.template ?? '');
    this._storyAiControls?.syncDurationUI?.();
    this._storyAiControls?.syncFormatPills?.();
    this._storyAiControls?.syncActionButtons?.();
    this._storyAiControls?.refreshIdeaImages?.();
    this._renderStoryResults();
    const count = this._renderOutlineCards();
    const boxes = host.editor.state.boxes ?? [];
    this.outlineEmpty.hidden = boxes.length > 0;
    this.syncStoryTabs(count);
    if (checkpoints) this.refreshCheckpoints();
  }

  returnStory() {
    this._storySession = (this._storySession ?? 0) + 1;
    this._storyAiControls?.aiSettingsResource?.destroy?.();
    this.storyEl.replaceChildren();
    this.storyPage.replaceChildren();
    this.storyOutlineList = null;
    this.storySavedList = null;
    this.storyResultsEl = null;
    this.storyContinuityResultsEl = null;
    this.storyCastSummaryEl = null;
    this.storyProgressBar = null;
    this.storyProgressRow = null;
    this._storyInputs = null;
    this._storyAiControls = null;
    this._lastStoryResult = null;
    this._storyBusy = false;
    this.story = undefined;
    this.syncStoryTabs();
  }

  destroy() {
    this._deliveryQueueController?.stop?.();
    this.close?.();
    this._clearStageMaskImageCache?.();
    this._stageMaskResizeObserver?.disconnect?.();
    this._stageMaskResizeObserver = null;
    this._stageMaskObservedRefEl = null;
    if (this._onStageMaskPreviewResize && typeof window !== 'undefined' && typeof window.removeEventListener === 'function') {
      window.removeEventListener('resize', this._onStageMaskPreviewResize);
    }
    this._onStageMaskPreviewResize = null;
    this.workspaceTabs?.destroy?.();
    this.referencesTablist?.destroy?.();
    this.announcer?.destroy?.();
  }

  setReferencesTab(name) {
    if (!this.referencesTabButtons?.[name] || this.referencesTabButtons[name].hidden) name = 'prepare';
    this.referencesTab = name;
    this.referencesTablist?.sync(name);
    if (this.referencesPanes) {
      for (const [key, pane] of Object.entries(this.referencesPanes)) {
        pane.hidden = key !== name;
      }
    }
    if (name === 'prepare' && this.focusPage === 'assets') {
      const preparation = this.host?.editor?.cast?.preparation;
      if (preparation) {
        if (!preparation.root.open) preparation.root.open = true;
        else preparation.refresh?.();
      }
    } else if (name === 'pictures' && this.host?.editor?.pictures?.root) {
      this.host.editor.pictures.root.open = true;
    } else if (name === 'refmods' && this.host?.editor?.refmodsEl) {
      this.host.editor.refmodsEl.open = true;
    }
    this.syncSocketSetupBanners?.();
  }

  setStoryTab(name) {
    if (!this.storyTabButtons[name] || this.storyTabButtons[name].hidden) name = 'brief';
    this.storyTab = name;
    for (const [key, tab] of Object.entries(this.storyTabButtons)) {
      const selected = key === name;
      tab.setAttribute('aria-selected', String(selected));
      tab.tabIndex = selected ? 0 : -1;
      this.storyPanes[key].hidden = !selected;
    }
    if (name === 'saved') this.refreshCheckpoints();
  }

  syncStoryTabs(beatCount = null) {
    const boxes = this.host?.editor?.state?.boxes ?? [];
    const beats = beatCount ?? boxes.filter((b) => (b.beat || '').trim()).length;
    const counts = {outline: beats ? String(beats) : '', continuity: '', brief: '', saved: ''};
    for (const [name, tab] of Object.entries(this.storyTabButtons)) setText(tab.lastChild, counts[name]);
    this.storyTabButtons.outline.hidden = false;
    this.storyTabButtons.continuity.hidden = false;
    this.storyTabButtons.saved.hidden = false;
    this.outlineEmpty.hidden = boxes.length > 0;
    if (this.storyTabButtons[this.storyTab].hidden) this.setStoryTab('brief');
  }

  selectStoryBox(id) {
    const editor = this.host?.editor;
    const index = editor?.state.boxes.findIndex(box => box.id === id) ?? -1;
    if (index < 0) return;
    editor.select(index);
    this.inspect({kind: 'clip', box: id, reveal: true});
  }

  // Keys: Esc leaves a field first, then a mention card, then the Studio. Plain keys stay inside the Studio,
  // so ComfyUI's canvas shortcuts (Delete, Backspace and the rest) do not act on the graph behind it.
  _studioOwnedModalNodes() {
    const et = this.host?.editor?.expandedTimeline;
    const nodes = [
      et?._composerEl,
      et?._activePopover?.el,
      et?._memConnectPop?.el,
      this.host?.editor?.cast?.activePopover,
    ].filter(Boolean);
    return nodes.length ? new Set(nodes) : null;
  }

  key(event) {
    const shortcutPrefs = typeof this.getShortcutPrefs === 'function'
      ? this.getShortcutPrefs()
      : resolvePrefsInput(this.shortcutPrefs);
    const shortcutMode = shortcutPrefs.mode;
    if (this.shortcutsDialog?.open || this.shortcutsModal?.isOpen) {
      event.stopPropagation();
      if (this.shortcutsModal?.isCapturing?.()) return;
      if (event.key === 'Escape' || (event.target !== this.shortcutsModal?.searchInput && matchesActionShortcut(event, 'help', shortcutPrefs, 'studio'))) {
        event.preventDefault();
        this.closeShortcutsDialog();
      }
      return;
    }
    if (this.datasetExportDialog?.isOpen) {
      event.stopPropagation();
      return;
    }
    if (this.libraryManager?.isOpen) {
      event.stopPropagation();
      return;
    }
    if (this.exportConfirmDialog?.open) {
      event.stopPropagation();
      if (event.key === 'Escape') { event.preventDefault(); this.closeExportConfirmDialog(false); }
      return;
    }
    if (this.exportDialog?.open) {
      event.stopPropagation();
      if (event.key === 'Escape') { event.preventDefault(); this.closeExportDialog(); }
      return;
    }
    if (this.projectErrorDialog?.open) {
      event.stopPropagation();
      if (event.key === 'Escape') {
        event.preventDefault();
        if (this._projectErrorController) this._projectErrorController.close({restoreFocus: true, reason: 'escape'});
        else this.projectErrorDialog.close();
      }
      return;
    }
    if (this.newProjectDialog?.open) {
      event.stopPropagation();
      if (event.key === 'Escape') {
        event.preventDefault();
        if (!this.newProjectDialog._submitting) {
          if (this._newProjectController) this._newProjectController.close();
          else this.newProjectDialog.close();
        }
      }
      return;
    }
    const nestedDialogEl = findActiveNestedDialog(this);
    const openPasteDialog = typeof document !== 'undefined' ? document.querySelector?.('dialog.h3cb-paste-dialog[open]') : null;
    if (openPasteDialog || nestedDialogEl) {
      event.stopPropagation();
      return;
    }
    const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
    const targetEditable = isEditableTarget(event.target);
    const activeEditable = isEditableTarget(activeEl);
    const targetIsScrubber = isPlaybackScrubber(event.target);
    const activeIsScrubber = isPlaybackScrubber(activeEl);
    const editable = targetEditable || activeEditable;
    const onPlaybackScrubber = (targetIsScrubber || activeIsScrubber)
      && (!targetEditable || targetIsScrubber)
      && (!activeEditable || activeIsScrubber);
    const inModal = Boolean(
      this.shortcutsDialog?.open
      || this.shortcutsModal?.isOpen
      || this.historyDialog?.open
      || this.projectErrorDialog?.open
      || this.exportDialog?.open
      || this.exportConfirmDialog?.open
      || this.host?.editor?.stillBatch?.dialog?.open
      || this.host?.editor?.markerPopover
      || openPasteDialog
      || nestedDialogEl
      || hasOpenOverlayModal(this, event),
    );
    const lower = String(event.key ?? '').toLowerCase();
    if (event.key === 'Escape') {
      const inExternalModal = Boolean(
        this.historyDialog?.open
        || this.projectErrorDialog?.open
        || this.host?.editor?.stillBatch?.dialog?.open
        || hasOpenOverlayModal(this, event, { ignoreNodes: this._studioOwnedModalNodes() })
        || document.querySelector?.('dialog.h3cr-lightbox[open]'),
      );
      if (inExternalModal) return;
      event.preventDefault();
      event.stopPropagation();
      const field = event.target?.closest?.('input, textarea, select, [contenteditable]:not([contenteditable="false"])');
      if (this.transport?.isEditingTimecode?.()) {
        this.transport.closeTimecodeInput({ restoreFocus: true });
        return;
      } else if (this._stageAnnotations?.isOpen?.()) {
        this.closeStageBoxOverlay();
        return;
      } else if (this.host?.editor?.closeMarkerPopover?.({ restoreFocus: true })) {
        return;
      } else if (this.storyboardView?.closeColorPopover?.({ restoreFocus: true })) {
        return;
      } else if (this.host?.editor?.expandedTimeline?.closePopover?.()) {
        return;
      } else if (this.host?.editor?.cast?.activePopover) {
        this.host.editor.cast.closePopover?.({restoreFocus: true});
      } else if (this.assistantsMenu && !this.assistantsMenu.hidden) {
        this.closeAssistantsMenu({ restoreFocus: true });
      } else if (!this.toolsMenu?.hidden) {
        this.closeToolsMenu({ restoreFocus: true });
      } else if (!this.exportMenu?.hidden) {
        this.closeExportMenu({restoreFocus: true});
      } else if (!this.grabFrameMenu?.hidden) {
        this.closeGrabFrameMenu({restoreFocus: true});
      } else if (!this.pinMenu?.hidden) {
        this.pinMenu.hidden = true;
        this.pinButton?.setAttribute?.('aria-expanded', 'false');
      }
      else if (this.host?.editor?.card?.root?.isConnected) this.host.editor.card.hide();
      else if (this.host?.editor?.clipActions?.open) this.host.editor.clipActions.open = false;
      else if (field) {
        if (field.classList?.contains?.('h3cti-search') && (this.host?.editor?.timelineIndex?.query?.trim() || field.value?.trim())) {
          this.host.editor.timelineIndex.setQuery('', { immediate: true });
        } else {
          field.blur();
          this.root.focus();
        }
      } else if (
        this.host?.editor?.expandedTimeline?.active
        && this.host?.editor?.expandedTimeline?.isBulkDrawerOpen?.()
        && !this.isTimelineMinimized?.()
        && (!this.mobileMedia?.matches || this.mobilePage === 'timeline')
      ) {
        const et = this.host.editor.expandedTimeline;
        const active = document.activeElement;
        const focusInDrawer = Boolean(active && et.bulkDrawerHost?.contains?.(active));
        et.closeBulkDrawer({ restoreFocus: true });
        if (!focusInDrawer) this.root.focus();
      } else if (
        this.host?.editor?.timelineIndex?.isOpen
        && !this.isTimelineMinimized?.()
        && (!this.mobileMedia?.matches || this.mobilePage === 'timeline')
      ) {
        const index = this.host.editor.timelineIndex;
        const active = document.activeElement;
        const focusInDrawer = Boolean(active && index.drawerEl?.contains?.(active));
        index.setOpen(false);
        if (!focusInDrawer) this.root.focus();
      } else if (this.focusPage) this.backToViewer();
      else if (
        this.host?.editor?.selectedIds?.size > 1
        && !(this.isTimelineExpanded?.() && this.host?.editor?.expandedTimeline?.isCalmDeselected?.())
      ) this.host.editor.clearSelection?.();
      else if (this.isTimelineExpanded?.()) this.setTimelineExpanded(false);
      else if (this.view === 'compare') this.exitCompare();
      else if (this.mobileMedia?.matches && this.mobilePage !== 'viewer') this.backToViewer();
      else this.close();
      return;
    }
    // Keep Ctrl/Cmd+Z and Ctrl/Cmd+Y inside text-undo fields so native text undo never leaks to ComfyUI canvas undo.
    if (editable && (event.ctrlKey || event.metaKey) && !event.altKey && (lower === 'z' || lower === 'y') && !historyShortcut(event)) {
      event.stopPropagation();
      return;
    }
    // Gate native Space pass-through on an unmodified Space event before dispatching any Space-bound action.
    const isUnmodifiedSpace = !event.ctrlKey && !event.metaKey && !event.altKey && !event.shiftKey
      && (event.key === ' ' || event.code === 'Space');
    if (isUnmodifiedSpace && (shouldNativeSpacePassThrough(event.target) || shouldNativeSpacePassThrough(activeEl))) {
      return;
    }

    if (!editable && !inModal && !event.defaultPrevented && !event.isComposing) {
      if (matchesActionShortcut(event, 'help', shortcutPrefs, 'studio')) {
        event.preventDefault();
        event.stopPropagation();
        this.toggleShortcutsDialog();
        return;
      }
      if (!event.repeat && matchesActionShortcut(event, 'commandPalette', shortcutPrefs, 'studio')) {
        event.preventDefault();
        event.stopPropagation();
        this.openShortcuts?.();
        return;
      }
    }

    // When Take Compare is active, dispatch all 16 takeCompare actions before Studio playback/editing/workspace actions.
    if (this.view === 'compare' && this.comparePlayer && !this.focusPage && !inModal && !event.defaultPrevented && !event.isComposing) {
      const cmp = this.comparePlayer;
      if ((!editable || onPlaybackScrubber) && matchesActionShortcut(event, 'tcTogglePlay', shortcutPrefs, 'takeCompare')) {
        event.preventDefault();
        event.stopPropagation();
        this.togglePlayback();
        return;
      }
      if (!editable) {
        if (matchesActionShortcut(event, 'tcStepPrevGrid', shortcutPrefs, 'takeCompare')) {
          event.preventDefault();
          event.stopPropagation();
          this.stepFrames(-17);
          return;
        }
        if (matchesActionShortcut(event, 'tcStepNextGrid', shortcutPrefs, 'takeCompare')) {
          event.preventDefault();
          event.stopPropagation();
          this.stepFrames(17);
          return;
        }
        if (matchesActionShortcut(event, 'tcStepPrevFrame', shortcutPrefs, 'takeCompare')) {
          event.preventDefault();
          event.stopPropagation();
          this.stepFrames(-1);
          return;
        }
        if (matchesActionShortcut(event, 'tcStepNextFrame', shortcutPrefs, 'takeCompare')) {
          event.preventDefault();
          event.stopPropagation();
          this.stepFrames(1);
          return;
        }
        if (matchesActionShortcut(event, 'tcToggleLoop', shortcutPrefs, 'takeCompare')) {
          event.preventDefault();
          event.stopPropagation();
          if (this.host?.editor) this.toggleLoop();
          else cmp.loop = !cmp.loop;
          return;
        }
        if (matchesActionShortcut(event, 'tcModeSide', shortcutPrefs, 'takeCompare')) {
          event.preventDefault();
          event.stopPropagation();
          cmp.setLayout?.('side-by-side');
          return;
        }
        if (matchesActionShortcut(event, 'tcModeWipe', shortcutPrefs, 'takeCompare')) {
          event.preventDefault();
          event.stopPropagation();
          cmp.setLayout?.('wipe');
          return;
        }
        if (matchesActionShortcut(event, 'tcModeFlip', shortcutPrefs, 'takeCompare')) {
          event.preventDefault();
          event.stopPropagation();
          cmp.setLayout?.('flip');
          return;
        }
        if (matchesActionShortcut(event, 'tcFlipAB', shortcutPrefs, 'takeCompare')) {
          event.preventDefault();
          event.stopPropagation();
          cmp.flipAB?.();
          return;
        }
        if (matchesActionShortcut(event, 'tcSwapAB', shortcutPrefs, 'takeCompare')) {
          event.preventDefault();
          event.stopPropagation();
          cmp.toggleSwap?.();
          return;
        }
        if (matchesActionShortcut(event, 'tcToggleLeadIn', shortcutPrefs, 'takeCompare')) {
          event.preventDefault();
          event.stopPropagation();
          cmp.toggleLeadIn?.();
          return;
        }
        if (matchesActionShortcut(event, 'tcToggleMute', shortcutPrefs, 'takeCompare')) {
          event.preventDefault();
          event.stopPropagation();
          cmp.setAudioSource?.(cmp.audioSource === 'mute' ? 'a' : 'mute');
          return;
        }
        if (matchesActionShortcut(event, 'tcClearRange', shortcutPrefs, 'takeCompare')) {
          event.preventDefault();
          event.stopPropagation();
          this.host?.editor?.clearRange?.();
          this.syncRangeLoopPlayback?.();
          cmp.setRange?.(this._compareRangeFor?.(this.chosen));
          this.syncTransport?.();
          return;
        }
        if (matchesActionShortcut(event, 'tcMarkIn', shortcutPrefs, 'takeCompare')) {
          event.preventDefault();
          event.stopPropagation();
          this.host?.editor?.setRangeIn?.(this.currentPlayheadFrame());
          this.syncRangeLoopPlayback?.();
          cmp.setRange?.(this._compareRangeFor?.(this.chosen));
          this.syncTransport?.();
          return;
        }
        if (matchesActionShortcut(event, 'tcMarkOut', shortcutPrefs, 'takeCompare')) {
          event.preventDefault();
          event.stopPropagation();
          this.host?.editor?.setRangeOut?.(this.currentPlayheadFrame());
          this.syncRangeLoopPlayback?.();
          cmp.setRange?.(this._compareRangeFor?.(this.chosen));
          this.syncTransport?.();
          return;
        }
      }
    }

    if ((!editable || event.ctrlKey || event.metaKey) && matchesActionShortcut(event, 'searchTimeline', shortcutPrefs, 'studio')) {
      const onHiddenMobileTab = Boolean(this.mobileMedia?.matches && this.mobilePage !== 'timeline');
      if (!inModal && !this.focusPage && !onHiddenMobileTab && this.host?.editor?.timelineIndex) {
        event.preventDefault();
        event.stopPropagation();
        if (this.layout?.minimized) this.setTimelineMinimized(false);
        this.host.editor.timelineIndex.focusSearch({ openDrawer: true });
        return;
      }
    }
    if (matchesActionShortcut(event, 'openProjectLibrary', shortcutPrefs, 'studio')) {
      if (!editable && !inModal && this.host && !this.host.project && this.host.editor?.host?.projectAttached !== true) {
        event.preventDefault();
        event.stopPropagation();
        this.openLibrary();
        return;
      }
    }
    const hasCustomUndo = Object.prototype.hasOwnProperty.call(shortcutPrefs.overrides, 'undo');
    const hasCustomRedo = Object.prototype.hasOwnProperty.call(shortcutPrefs.overrides, 'redo');
    let action = null;
    if (!editable && !inModal && !event.defaultPrevented && !event.isComposing) {
      if (hasCustomUndo && matchesActionShortcut(event, 'undo', shortcutPrefs, 'studio')) action = 'undo';
      else if (hasCustomRedo && matchesActionShortcut(event, 'redo', shortcutPrefs, 'studio')) action = 'redo';
    }
    if (!action) {
      const hist = historyShortcut(event);
      if (hist === 'undo' && !hasCustomUndo) {
        const undoClaimed = findBindingConflicts('undo', { key: 'z', code: 'KeyZ', mod: true }, shortcutPrefs, 'studio').length > 0;
        if (!undoClaimed) action = 'undo';
      } else if (hist === 'redo' && !hasCustomRedo) {
        const redoBinding = lower === 'y'
          ? { key: 'y', code: 'KeyY', mod: true }
          : { key: 'z', code: 'KeyZ', mod: true, shift: true };
        const redoClaimed = findBindingConflicts('redo', redoBinding, shortcutPrefs, 'studio').length > 0;
        if (!redoClaimed) action = 'redo';
      }
    }
    if (action) {
      if (this.patchInspector?._maskOpen) {
        event.preventDefault();
        event.stopPropagation();
        return;
      }
      event.preventDefault();
      event.stopPropagation();
      this.host?.[action]();
      return;
    }

    if (!editable && !inModal && this.host?.editor) {
      if (matchesActionShortcut(event, 'copyAttributes', shortcutPrefs, 'studio')) {
        event.preventDefault();
        event.stopPropagation();
        this.host.editor.copyAttributes?.();
        return;
      }
      if (matchesActionShortcut(event, 'pasteAttributes', shortcutPrefs, 'studio')) {
        event.preventDefault();
        event.stopPropagation();
        this.host.editor.pasteAttributes?.();
        return;
      }
    }

    if ((!editable || onPlaybackScrubber) && !inModal && !event.defaultPrevented && !event.isComposing && !this.focusPage) {
      if (matchesActionShortcut(event, 'togglePlayback', shortcutPrefs, 'studio')) {
        event.preventDefault();
        event.stopPropagation();
        this.togglePlayback();
        return;
      }
      if (matchesActionShortcut(event, 'shuttleBack', shortcutPrefs, 'studio')) {
        event.preventDefault();
        event.stopPropagation();
        this.shuttle(-1);
        return;
      }
      if (matchesActionShortcut(event, 'shuttleStop', shortcutPrefs, 'studio')) {
        event.preventDefault();
        event.stopPropagation();
        this.shuttle(0);
        return;
      }
      if (matchesActionShortcut(event, 'shuttleForward', shortcutPrefs, 'studio')) {
        event.preventDefault();
        event.stopPropagation();
        this.shuttle(1);
        return;
      }
      if (matchesActionShortcut(event, 'toggleAudioScrub', shortcutPrefs, 'studio')) {
        event.preventDefault();
        event.stopPropagation();
        this.toggleAudioScrubbing(undefined, { announce: true });
        return;
      }
    }

    if (!editable && !inModal && !event.defaultPrevented && !event.isComposing) {
      if (handleExtraStudioKey(this, event, {editable, inModal})) return;
      if (!this.focusPage) {
        if (matchesActionShortcut(event, 'clearRange', shortcutPrefs, 'studio')) {
          event.preventDefault();
          event.stopPropagation();
          this.host?.editor?.clearRange?.();
          this.syncRangeLoopPlayback?.();
          if (this.view === 'compare' && this.comparePlayer) {
            this.comparePlayer.setRange?.(this._compareRangeFor(this.chosen));
          }
          this.syncTransport?.();
          return;
        }
        if (matchesActionShortcut(event, 'markIn', shortcutPrefs, 'studio')) {
          event.preventDefault();
          event.stopPropagation();
          this.host?.editor?.setRangeIn?.(this.currentPlayheadFrame());
          this.syncRangeLoopPlayback?.();
          if (this.view === 'compare' && this.comparePlayer) {
            this.comparePlayer.setRange?.(this._compareRangeFor(this.chosen));
          }
          this.syncTransport?.();
          return;
        }
        if (matchesActionShortcut(event, 'markOut', shortcutPrefs, 'studio')) {
          event.preventDefault();
          event.stopPropagation();
          this.host?.editor?.setRangeOut?.(this.currentPlayheadFrame());
          this.syncRangeLoopPlayback?.();
          if (this.view === 'compare' && this.comparePlayer) {
            this.comparePlayer.setRange?.(this._compareRangeFor(this.chosen));
          }
          this.syncTransport?.();
          return;
        }
        if (matchesActionShortcut(event, 'split', shortcutPrefs, 'studio')) {
          event.preventDefault();
          event.stopPropagation();
          this.splitAtPlayhead();
          return;
        }
        if (matchesActionShortcut(event, 'toggleTrimMode', shortcutPrefs, 'studio')) {
          const editor = this.host?.editor;
          const et = editor?.expandedTimeline;
          if (et?.active && !editor?.readOnly?.length && typeof et.toggleTrimMode === 'function') {
            event.preventDefault();
            event.stopPropagation();
            et.toggleTrimMode();
            return;
          }
        }
        if (matchesActionShortcut(event, 'toggleDisable', shortcutPrefs, 'studio')) {
          event.preventDefault();
          event.stopPropagation();
          this.toggleSelectedDisabled();
          return;
        }
        if (matchesActionShortcut(event, 'marker', shortcutPrefs, 'studio')) {
          event.preventDefault();
          event.stopPropagation();
          this.addOrEditMarkerAtPlayhead();
          return;
        }
        if (matchesActionShortcut(event, 'prevMarker', shortcutPrefs, 'studio')) {
          event.preventDefault();
          event.stopPropagation();
          this.jumpToMarker(-1);
          return;
        }
        if (matchesActionShortcut(event, 'grabFrame', shortcutPrefs, 'studio')) {
          event.preventDefault();
          event.stopPropagation();
          this.grabCurrentFrame({ mode: 'download' });
          return;
        }
        if (matchesActionShortcut(event, 'matchFrame', shortcutPrefs, 'studio')) {
          if (this.runMatchFrame()) {
            event.preventDefault();
            event.stopPropagation();
            return;
          }
        }
        if (matchesActionShortcut(event, 'frameCapture', shortcutPrefs, 'studio')) {
          const btn = this.transport?.frameCaptureButton;
          if (btn && !btn.disabled) {
            event.preventDefault();
            event.stopPropagation();
            this.transport?.frameCapture?.toggle?.(btn);
            return;
          }
        }
        if (matchesActionShortcut(event, 'jumpTimecode', shortcutPrefs, 'studio')) {
          const onHiddenMobileTab = Boolean(this.mobileMedia?.matches && this.mobilePage !== 'timeline');
          if (!onHiddenMobileTab && this.transport) {
            event.preventDefault();
            event.stopPropagation();
            if (this.layout?.minimized) this.setTimelineMinimized(false);
            this.transport.openTimecodeInput?.();
            return;
          }
        }
        if (matchesActionShortcut(event, 'nextMarker', shortcutPrefs, 'studio')) {
          event.preventDefault();
          event.stopPropagation();
          this.jumpToMarker(1);
          return;
        }
        // Alt+L (all modes) or Alt+Shift+L (single/off modes, matching DaVinci Resolve) toggles selected track lock
        if (matchesActionShortcut(event, 'toggleTrackLock', shortcutPrefs, 'studio')) {
          event.preventDefault();
          event.stopPropagation();
          this.toggleSelectedTrackLock();
          return;
        }
        const isLiftDelete = matchesActionShortcut(event, 'liftDeleteSelected', shortcutPrefs, 'studio');
        const isRippleDelete = !isLiftDelete && matchesActionShortcut(event, 'deleteSelected', shortcutPrefs, 'studio');
        if (isLiftDelete || isRippleDelete) {
          event.preventDefault();
          event.stopPropagation();
          const editor = this.host?.editor;
          if (this.isTimelineExpanded?.()) {
            const et = editor?.expandedTimeline;
            if (et?.isCalmDeselected?.()) return;
            const bridgeBefore = et?.selectedBridgeBefore?.();
            if (bridgeBefore && editor && !editor.readOnly?.length && editor.promptDraftsReady?.() !== false) {
              const idx = editor.state.boxes.findIndex((b) => b.id === bridgeBefore);
              if (idx >= 0 && removeBridge(editor.state, idx)) {
                this.host?.undoStep?.();
                editor.commit();
                this.host?.undoStep?.();
              }
              return;
            }
            editor?.deleteSelected?.({ lift: isLiftDelete });
            return;
          }
          if (!isLiftDelete && this.inspectorTarget?.kind === 'patch' && this.inspectorTarget.boxId && this.inspectorTarget.patchId) {
            editor?.removePatch?.(this.inspectorTarget.boxId, this.inspectorTarget.patchId);
          } else if (this.inspectorTarget?.kind === 'clip' || !this.inspectorTarget?.kind) {
            editor?.deleteSelected?.({ lift: isLiftDelete });
          }
          return;
        }
      }
    }
    if (!event.ctrlKey && !event.metaKey && !event.altKey) event.stopPropagation();
    else if ((event.ctrlKey || event.metaKey) && !event.altKey && (lower === 'z' || lower === 'y')) {
      event.stopPropagation();
    }
  }

  toggleSelectedTrackLock() {
    const editor = this.host?.editor;
    if (!editor || editor.readOnly?.length || editor.promptDraftsReady?.() === false) return false;
    const state = editor.state;
    if (!state) return false;
    const wasEnabled = tracks.enabled(state);
    let trackId = null;
    if (this.isTimelineExpanded?.()) {
      const et = editor.expandedTimeline;
      const audioSlot = et?.selectedAudioSlot?.();
      if (audioSlot) {
        if (!tracks.enabled(state)) tracks.enableTracks(state);
        const clip = (state.audio_clips ?? []).find((c) => c && c.slot === audioSlot);
        trackId = clip?.track ?? null;
      }
    }
    if (!trackId && !tracks.enabled(state)) {
      tracks.enableTracks(state);
    }
    if (!trackId) {
      const selectedTrack = editor.trackEditor?.selectedTrack;
      if (selectedTrack && tracks.findTrack(state, selectedTrack)) {
        trackId = selectedTrack;
      }
    }
    if (!trackId) {
      const selectedBox = editor.box?.();
      if (selectedBox?.track && tracks.findTrack(state, selectedBox.track)) {
        trackId = selectedBox.track;
      }
    }
    if (!trackId) {
      const audioSlot = editor.audioLanes?.selected;
      if (audioSlot) {
        const clip = (state.audio_clips ?? []).find((c) => c && c.slot === audioSlot);
        if (clip?.track && tracks.findTrack(state, clip.track)) trackId = clip.track;
      }
    }
    if (!trackId) {
      trackId = state.tracks?.find((t) => t?.type === 'video')?.id ?? state.tracks?.[0]?.id ?? null;
    }
    if (!trackId) return false;
    if (editor.trackEditor?.toggleTrackLock) {
      if (!wasEnabled) editor.commit?.();
      const ok = editor.trackEditor.toggleTrackLock(trackId);
      if (ok && this.isTimelineExpanded?.()) editor.expandedTimeline?.render?.();
      return ok;
    }
    const track = tracks.findTrack(state, trackId);
    if (!track) return false;
    const nextLocked = !tracks.isTrackLocked(state, trackId);
    this.host?.undoStep?.();
    tracks.setTrackLocked(state, trackId, nextLocked);
    editor.commit?.();
    this.host?.undoStep?.();
    this.host?.showToast?.(nextLocked ? `Locked ${track.name}` : `Unlocked ${track.name}`);
    if (this.isTimelineExpanded?.()) editor.expandedTimeline?.render?.();
    return true;
  }

  toggleSelectedDisabled() {
    const editor = this.host?.editor;
    if (!editor || editor.readOnly?.length || editor.promptDraftsReady?.() === false) return false;
    if (this.isTimelineExpanded?.()) {
      const et = editor.expandedTimeline;
      if (et?.isCalmDeselected?.()) return false;
      const audioSlot = et?.selectedAudioSlot?.();
      if (audioSlot) {
        const clip = (editor.state?.audio_clips ?? []).find((c) => c && c.slot === audioSlot);
        if (!clip) return false;
        this.host?.undoStep?.();
        setAudioClipMix(clip, { muted: clip.muted !== true });
        editor.commit();
        this.host?.undoStep?.();
        return true;
      }
      const bridgeBefore = et?.selectedBridgeBefore?.();
      if (bridgeBefore) {
        const bridge = (editor.state?.bridges ?? []).find((b) => b && b.before === bridgeBefore);
        if (!bridge) return false;
        this.host?.undoStep?.();
        if (bridge.bypass === true) delete bridge.bypass;
        else bridge.bypass = true;
        editor.commit();
        this.host?.undoStep?.();
        return true;
      }
      return Boolean(editor.toggleSelectedClipsDisabled?.());
    }
    if (this.inspectorTarget?.kind === 'patch' && this.inspectorTarget.boxId && this.inspectorTarget.patchId) {
      return Boolean(editor.togglePatchBypass?.(this.inspectorTarget.boxId, this.inspectorTarget.patchId));
    }
    if (this.inspectorTarget?.kind === 'audio' && this.inspectorTarget.slot) {
      const clip = (editor.state?.audio_clips ?? []).find((c) => c && c.slot === this.inspectorTarget.slot);
      if (!clip) return false;
      this.host?.undoStep?.();
      setAudioClipMix(clip, { muted: clip.muted !== true });
      editor.commit();
      this.host?.undoStep?.();
      return true;
    }
    if (this.inspectorTarget?.kind === 'clip' || !this.inspectorTarget?.kind) {
      return Boolean(editor.toggleSelectedClipsDisabled?.());
    }
    return false;
  }

  // Stage Transport & NLE Playback Helpers

  _isSequenceMounted() {
    const root = this.sequencePlayer?.root;
    if (!root || !this.screen) return false;
    if (this.screen.firstElementChild === root) return true;
    if (typeof this.screen.contains === 'function') return this.screen.contains(root);
    return Boolean(root.isConnected);
  }

  _isCompareMounted() {
    const root = this.comparePlayer?.root;
    if (!root || !this.screen) return false;
    if (this.screen.firstElementChild === root) return true;
    if (typeof this.screen.contains === 'function') return this.screen.contains(root);
    return Boolean(root.isConnected);
  }

  _isVideoStageMounted() {
    const root = this.videoStage?.root;
    if (!root || !this.screen) return false;
    if (this.screen.firstElementChild === root) return true;
    if (typeof this.screen.contains === 'function') return this.screen.contains(root);
    return Boolean(root.isConnected);
  }

  _isVideoMounted(video) {
    if (!video || !this.screen) return false;
    if (this.screen.firstElementChild === video) return true;
    if (this.videoStage?.video === video && this._isVideoStageMounted()) return true;
    return typeof this.screen.contains === 'function' ? this.screen.contains(video) : false;
  }

  _activeViewportOwner() {
    if (this._isSequenceMounted?.() && this.sequencePlayer) return this.sequencePlayer;
    if (this._isCompareMounted?.() && this.comparePlayer) return this.comparePlayer;
    if (this._isVideoStageMounted?.() && this.videoStage) return this.videoStage;
    return null;
  }

  _resetActiveViewerZoom({ emit = false } = {}) {
    const owner = this._activeViewportOwner?.();
    if (owner) {
      owner.resetViewerZoom?.({ emit });
    } else {
      this.sequencePlayer?.resetViewerZoom?.({ emit });
      this.comparePlayer?.resetViewerZoom?.({ emit });
      this.videoStage?.resetViewerZoom?.({ emit });
    }
  }

  _viewerViewportOptions() {
    return {
      viewerZoom: this._hasActiveStageOverlay?.() ? 'fit' : (this.layout?.viewerZoom ?? 'fit'),
      viewerGuide: this.layout?.viewerGuide ?? 'off',
      getActiveCropX: () => {
        const ed = this.host?.editor;
        const boxes = ed?.state?.boxes;
        if (!Array.isArray(boxes) || !boxes.length) return 0;
        const idx = Number.isInteger(ed.selected) && ed.selected >= 0 && ed.selected < boxes.length ? ed.selected : 0;
        return clipCropX(boxes[idx]);
      },
      isViewerInteractionBlocked: () => Boolean(this._hasActiveStageOverlay?.()),
      onViewerTransformChange: () => {
        this.syncStageMaskPreview?.();
      },
      onViewerPrefsChange: ({ viewerZoom, viewerGuide }) => {
        if (this.layout) {
          this.layout.viewerZoom = normalizeViewerZoom(viewerZoom);
          this.layout.viewerGuide = normalizeViewerGuide(viewerGuide);
          this._scheduleSaveLayout?.();
        }
      },
    };
  }

  _mediaOf(active) {
    if (!active) return null;
    return active.kind === 'video' ? active.video : active.player;
  }

  activeVideo() {
    if (this._isSequenceMounted() || this._isCompareMounted()) return null;
    if (this._isVideoStageMounted?.() && this.videoStage?.video) return this.videoStage.video;
    const direct = this.screen?.firstElementChild;
    if (direct?.matches?.('video:not(.h3cx-live)')) return direct;
    const found = this.screen?.querySelector?.('video:not(.h3cx-live)') ?? null;
    return found && !found.classList?.contains?.('h3csp-video') && !found.classList?.contains?.('h3ccmp-video') ? found : null;
  }

  activePlayer() {
    if (this._isSequenceMounted()) return {kind: 'sequence', player: this.sequencePlayer};
    if (this._isCompareMounted()) return {kind: 'compare', player: this.comparePlayer};
    const video = this.activeVideo();
    return video ? {kind: 'video', video} : null;
  }

  currentPlayheadFrame() {
    const editorFrame = this.host?.editor?.playheadFrame;
    if (Number.isFinite(editorFrame)) return Math.round(editorFrame);
    const active = this.activePlayer();
    if (active) {
      const f = this.timelineFrameOf(active);
      if (Number.isFinite(f)) return Math.round(f);
    }
    return 0;
  }

  _effectivePlaybackRate() {
    const num = Number(this.playbackRate);
    if (this.playbackRate == null || this.playbackRate === '' || !Number.isFinite(num)) return 1;
    return Math.min(4, Math.max(0.25, num));
  }

  _clipRetimeFor(editor, boxIndex, stacked = false) {
    const box = editor?.state?.boxes?.[boxIndex] ?? null;
    const trimmed = Boolean(stacked);
    const rendered = box ? Math.max(1, renderedFrames(editor.state, boxIndex)) : 1;
    const visible = box ? Math.max(1, visibleFrames(editor.state, boxIndex)) : 1;
    const trimIn = Number.isInteger(box?.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
    const trimOut = Number.isInteger(box?.trim_out) && box.trim_out > 0
      ? Math.min(rendered, box.trim_out)
      : rendered;
    const st = (trimmed && box) ? (editor?.statusOf?.(box) ?? null) : null;
    const headHandle = trimmed ? Math.max(0, Math.trunc(Number(st?.stack?.head_handle_frames) || 0)) : 0;
    const tailHandle = trimmed ? Math.max(0, Math.trunc(Number(st?.stack?.tail_handle_frames) || 0)) : 0;
    const speed = (!trimmed && box) ? clipSpeed(box) : 1;
    const reverse = (!trimmed && box) ? clipReverse(box) : false;
    const pitchPreserve = (!trimmed && box && !box.freeze) ? clipAudioPitchPreserve(box) : true;
    return { box, trimIn, trimOut, visible, headHandle, tailHandle, speed, reverse, pitchPreserve, trimmed };
  }

  _videoRetimeFor(video) {
    const view = video?.dataset?.view;
    const stacked = video?.dataset?.stacked === '1';
    if (!video || !['take', 'chosen'].includes(view)
      || (view === 'chosen' && (this.chosen?.bridge || this.chosen?.patch))) {
      return { box: null, trimIn: 0, trimOut: null, visible: 1, headHandle: 0, tailHandle: 0, speed: 1, reverse: false, pitchPreserve: true, trimmed: stacked };
    }
    const editor = this.host?.editor;
    const index = editor?.state?.boxes?.findIndex((b) => b.id === video.dataset?.box) ?? -1;
    if (index < 0) {
      return { box: null, trimIn: 0, trimOut: null, visible: 1, headHandle: 0, tailHandle: 0, speed: 1, reverse: false, pitchPreserve: true, trimmed: stacked };
    }
    return this._clipRetimeFor(editor, index, stacked);
  }

  _videoPlaybackRate(video, transportRate = this._effectivePlaybackRate()) {
    const speed = this._videoRetimeFor(video).speed;
    return clampPlaybackRate(transportRate * speed);
  }

  _isMediaPlaying(media) {
    return Boolean(media && (!media.paused || media._h3cReverseStepper?.isRunning?.()));
  }

  _startReverseStepper(video, initialTime = null) {
    const stepper = video?._h3cReverseStepper;
    if (!stepper) return;
    const wasPlaying = !video.paused;
    if (wasPlaying) video._h3cIgnoreReversePause = (video._h3cIgnoreReversePause ?? 0) + 1;
    stepper.start(initialTime);
    if (wasPlaying && !video.paused && (video._h3cIgnoreReversePause ?? 0) > 0) {
      video._h3cIgnoreReversePause -= 1;
    }
  }

  setPlaybackRate(rate) {
    const next = (rate == null || rate === '' || !Number.isFinite(Number(rate)))
      ? 1
      : Math.min(4, Math.max(0.25, Number(rate)));
    this.playbackRate = next;
    if ((this.shuttleSpeed ?? 0) < 0) this._stopReverseShuttle();
    const active = this.activePlayer();
    const media = this._mediaOf(active);
    const et = this.host?.editor?.expandedTimeline;
    const inlinePlaying = Boolean(this.isTimelineExpanded?.() && et?.isInlinePlaying?.());
    if ((this.shuttleSpeed ?? 0) > 1) {
      this.shuttleSpeed = (inlinePlaying || this._isMediaPlaying(media)) ? 1 : 0;
    }
    if (media) {
      try {
        if (active.kind === 'video') {
          const eff = this._videoPlaybackRate(media, next);
          media.defaultPlaybackRate = eff;
          media.playbackRate = eff;
          if (media._h3cReverseStepper?.isRunning?.()) media._h3cReverseStepper.reanchor();
        } else {
          media.playbackRate = next;
        }
      } catch { /* ignore */ }
    }
    et?.setPlaybackRate?.(next);
    this.syncTransport?.();
    return next;
  }

  _stopReverseShuttle() {
    if (this._reverseTimer != null) {
      clearInterval(this._reverseTimer);
      this._reverseTimer = null;
    }
    if ((this.shuttleSpeed ?? 0) < 0) this.shuttleSpeed = 0;
  }

  togglePlayback() {
    if (this.isTimelineExpanded?.()) {
      const wasReverse = (this.shuttleSpeed ?? 0) < 0;
      this._stopReverseShuttle();
      if (wasReverse) {
        this.shuttleSpeed = 0;
        this.syncTransport?.();
        return;
      }
      const et = this.host?.editor?.expandedTimeline;
      const wasInlinePlaying = Boolean(et?.isInlinePlaying?.());
      if (et?.toggleSelectedPlayback?.() || et?.togglePlaybackAtPlayhead?.()) {
        if (wasInlinePlaying || !et?.isInlinePlaying?.()) {
          this.shuttleSpeed = 0;
          et?.setPlaybackRate?.(this._effectivePlaybackRate());
        } else {
          this.shuttleSpeed = 1;
        }
        this.syncTransport?.();
        return;
      }
      const editor = this.host?.editor;
      const hasFullPlayable = Boolean(editor && (!editor.fullLink?.hidden || this.hasSequencePlayable()));
      if (!hasFullPlayable) {
        this.syncTransport?.();
        return;
      }
      // Minimize to Viewer instead of playing audio invisibly from the hidden .h3cx-player!
      this.setTimelineExpanded(false);
    }
    const wasReverse = (this.shuttleSpeed ?? 0) < 0;
    this._stopReverseShuttle();
    const editor = this.host?.editor;
    let active = this.activePlayer();
    if (!active && editor && (!editor.fullLink?.hidden || this.hasSequencePlayable())) {
      this.seekTimeline(this.currentPlayheadFrame());
      active = this.activePlayer();
    }
    if (!active) {
      this.syncTransport?.();
      return;
    }
    const media = this._mediaOf(active);
    const baseRate = this._effectivePlaybackRate();
    const mediaRate = active.kind === 'video' ? this._videoPlaybackRate(media, baseRate) : baseRate;
    if (wasReverse) {
      media._h3cReverseStepper?.stop?.();
      media.pause();
      media.playbackRate = mediaRate;
      this.shuttleSpeed = 0;
      this.syncTransport?.();
      return;
    }
    if (active.kind === 'video' && media._h3cReverseStepper?.isRunning?.()) {
      this._clearRegionPlayback?.();
      media._h3cReverseStepper.stop();
      media.pause();
      media.playbackRate = mediaRate;
      this.shuttleSpeed = 0;
      this.syncTransport?.();
      return;
    }
    if (media.paused) {
      media.playbackRate = mediaRate;
      this.shuttleSpeed = 1;
      if (editor?.loopRange && editor.activeRange?.()) {
        this.playActiveRangeLoop();
      } else if (active.kind === 'video' && media._h3cReverseStepper) {
        this._startReverseStepper(media);
      } else {
        media.play?.()?.catch?.(() => {});
      }
    } else {
      this._clearRegionPlayback?.();
      media._h3cReverseStepper?.stop?.();
      media.pause();
      media.playbackRate = mediaRate;
      this.shuttleSpeed = 0;
    }
    this.syncTransport?.();
  }

  stepFrames(deltaFrames) {
    if (!Number.isFinite(deltaFrames) || deltaFrames === 0) return;
    this._stopReverseShuttle();
    this._clearRegionPlayback?.();
    if (this.isTimelineExpanded?.() && this.host?.editor) {
      const editor = this.host.editor;
      const cur = Number.isFinite(editor.playheadFrame) ? editor.playheadFrame : 0;
      const maxF = Math.max(0, totalFrames(editor.state));
      editor.setPlayhead(Math.max(0, Math.min(maxF, Math.round(cur + deltaFrames))));
      this.syncTransport?.();
      return;
    }
    const active = this.activePlayer();
    if (active) {
      const media = this._mediaOf(active);
      media._h3cReverseStepper?.stop?.();
      media.pause();
      media.playbackRate = active.kind === 'video' ? this._videoPlaybackRate(media) : this._effectivePlaybackRate();
      this.shuttleSpeed = 0;
      const durMax = Number.isFinite(media.duration) && media.duration > 0 ? media.duration : Infinity;
      let nextTime;
      if (active.kind === 'video') {
        const retime = this._videoRetimeFor(media);
        if (retime.box && !retime.trimmed) {
          const minTime = retime.trimIn / FPS;
          const maxTime = Number.isFinite(retime.trimOut) ? Math.min(durMax, retime.trimOut / FPS) : durMax;
          const stepSec = (retime.reverse ? -1 : 1) * retime.speed * deltaFrames / FPS;
          nextTime = Math.max(minTime, Math.min(maxTime, (Number(media.currentTime) || 0) + stepSec));
        } else if (retime.box && retime.trimmed && (retime.headHandle > 0 || retime.tailHandle > 0)) {
          const minTime = retime.headHandle / FPS;
          const maxTime = Math.min(durMax, (retime.headHandle + retime.visible) / FPS);
          nextTime = Math.max(minTime, Math.min(maxTime, (Number(media.currentTime) || 0) + deltaFrames / FPS));
        } else {
          nextTime = Math.max(0, Math.min(durMax, (Number(media.currentTime) || 0) + deltaFrames / FPS));
        }
      } else {
        nextTime = Math.max(0, Math.min(durMax, (Number(media.currentTime) || 0) + deltaFrames / FPS));
      }
      if (active.kind === 'sequence') media.seek(nextTime, { audition: true });
      else if (active.kind === 'compare') media.seek(nextTime);
      else media.currentTime = nextTime;
      this.syncPlayhead(media);
    } else if (this.host?.editor) {
      const editor = this.host.editor;
      const cur = Number.isFinite(editor.playheadFrame) ? editor.playheadFrame : 0;
      const maxF = Math.max(0, totalFrames(editor.state));
      editor.setPlayhead(Math.max(0, Math.min(maxF, Math.round(cur + deltaFrames))));
    }
    this.syncTransport?.();
  }

  seekTransportFrame(frame) {
    const editor = this.host?.editor;
    if (!editor || !Number.isFinite(frame)) return;
    this._stopReverseShuttle?.();
    this._clearRegionPlayback?.();
    const maxFrame = Math.max(0, totalFrames(editor.state) - 1);
    const target = Math.max(0, Math.min(maxFrame, Math.round(frame)));
    this.seekTimeline(target, { scrubbing: false });
    if (this.isTimelineExpanded?.()) {
      editor.expandedTimeline?.scrollToFrame?.(target);
    } else {
      editor.scrollCompactToFrame?.(target);
    }
    this.syncTransport?.();
  }

  shuttle(dir) {
    const baseRate = this._effectivePlaybackRate();
    if (this.isTimelineExpanded?.()) {
      const editor = this.host?.editor;
      const et = editor?.expandedTimeline;
      this._clearRegionPlayback?.();
      if (dir === 0) {
        et?.stopInlinePlayback?.();
        this._stopReverseShuttle();
        const active = this.activePlayer();
        const media = this._mediaOf(active);
        if (media) {
          media._h3cReverseStepper?.stop?.();
          media.pause?.();
          const mediaRate = active?.kind === 'video' ? this._videoPlaybackRate(media, baseRate) : baseRate;
          try { media.playbackRate = mediaRate; } catch { /* ignore */ }
        }
        et?.setPlaybackRate?.(baseRate);
        this.shuttleSpeed = 0;
        this.syncTransport?.();
        return;
      }
      if (dir > 0) {
        this._stopReverseShuttle();
        const next = (this.shuttleSpeed ?? 0) >= 1 ? Math.min(4, this.shuttleSpeed * 2) : 1;
        const hasShuttleHelper = typeof et?.shuttleForwardInline === 'function';
        const inlineVid = hasShuttleHelper
          ? (et.shuttleForwardInline(next) ?? null)
          : (et?.startInlinePlayback?.() ?? null);
        if (!inlineVid) {
          this.shuttleSpeed = 0;
          this.syncTransport?.();
          return;
        }
        this.shuttleSpeed = next;
        if (!hasShuttleHelper) {
          const inlineRate = clampPlaybackRate(next * (Number.isFinite(inlineVid._h3cClipSpeed) ? inlineVid._h3cClipSpeed : 1));
          try {
            inlineVid.defaultPlaybackRate = inlineRate;
            inlineVid.playbackRate = inlineRate;
          } catch { /* ignore */ }
          inlineVid.play?.()?.catch?.(() => {});
        }
        this.syncTransport?.();
        return;
      }
      // Reverse shuttle (J) in Expanded Timeline: pause inline playback and step playhead backward at -1x/-2x/-4x.
      if (this._reverseTimer != null) {
        clearInterval(this._reverseTimer);
        this._reverseTimer = null;
      }
      et?.stopInlinePlayback?.();
      et?.setPlaybackRate?.(baseRate);
      if (!editor?.state?.boxes?.length) {
        this.shuttleSpeed = 0;
        this.syncTransport?.();
        return;
      }
      const next = (this.shuttleSpeed ?? 0) <= -1 ? Math.max(-4, this.shuttleSpeed * 2) : -1;
      this.shuttleSpeed = next;
      const speed = Math.abs(next);
      const framesPerTick = speed >= 4 ? 2 : 1;
      const intervalMs = Math.max(16, Math.round((1000 * framesPerTick) / (FPS * speed)));
      const stepReverse = () => {
        if (!this.isTimelineExpanded?.() || this.host?.editor !== editor || !editor?.state?.boxes?.length) {
          this._stopReverseShuttle();
          this.syncTransport?.();
          return;
        }
        const cur = Number.isFinite(editor.playheadFrame) ? editor.playheadFrame : 0;
        const nextFrame = Math.max(0, Math.round(cur - framesPerTick));
        editor.setPlayhead(nextFrame);
        if (nextFrame <= 0) {
          this._stopReverseShuttle();
        }
        this.syncTransport?.();
      };
      stepReverse();
      if (this.shuttleSpeed < 0 && (Number(editor.playheadFrame) || 0) > 0) {
        this._reverseTimer = setInterval(stepReverse, intervalMs);
        this._reverseTimer.unref?.();
      }
      this.syncTransport?.();
      return;
    }
    const active = this.activePlayer();
    const media = this._mediaOf(active);
    this._clearRegionPlayback?.();
    if (dir === 0) {
      this._stopReverseShuttle();
      if (media) {
        media._h3cReverseStepper?.stop?.();
        media.pause();
        media.playbackRate = active?.kind === 'video' ? this._videoPlaybackRate(media, baseRate) : baseRate;
      }
      this.shuttleSpeed = 0;
      this.syncTransport?.();
      return;
    }
    if (dir > 0) {
      this._stopReverseShuttle();
      if (!media) {
        this.shuttleSpeed = 0;
        this.syncTransport?.();
        return;
      }
      const next = (this.shuttleSpeed ?? 0) >= 1 ? Math.min(4, this.shuttleSpeed * 2) : 1;
      this.shuttleSpeed = next;
      media.playbackRate = active?.kind === 'video' ? this._videoPlaybackRate(media, next) : next;
      if (active?.kind === 'video' && media._h3cReverseStepper) {
        if (media._h3cReverseStepper.isRunning()) media._h3cReverseStepper.reanchor();
        else this._startReverseStepper(media);
      } else {
        media.play?.()?.catch?.(() => {});
      }
      this.syncTransport?.();
      return;
    }
    // Reverse shuttle (J): browsers do not play negative playbackRate natively, so step cleanly at 1x/2x/4x.
    if (this._reverseTimer != null) {
      clearInterval(this._reverseTimer);
      this._reverseTimer = null;
    }
    if (!media) {
      this.shuttleSpeed = 0;
      this.syncTransport?.();
      return;
    }
    const next = (this.shuttleSpeed ?? 0) <= -1 ? Math.max(-4, this.shuttleSpeed * 2) : -1;
    this.shuttleSpeed = next;
    const shuttleMag = Math.abs(next);
    const framesPerTick = shuttleMag >= 4 ? 2 : 1;
    const intervalMs = Math.max(16, Math.round((1000 * framesPerTick) / (FPS * shuttleMag)));
    const stepReverse = () => {
      const cur = this.activePlayer();
      const curMedia = this._mediaOf(cur);
      if (!curMedia || curMedia !== media) {
        this._stopReverseShuttle();
        this.syncTransport?.();
        return;
      }
      const durMax = Number.isFinite(curMedia.duration) && curMedia.duration > 0 ? curMedia.duration : Infinity;
      const retime = cur.kind === 'video' ? this._videoRetimeFor(curMedia) : null;
      let nextTime;
      let atBoundary;
      if (retime?.box && !retime.trimmed) {
        const minTime = retime.trimIn / FPS;
        const maxTime = Number.isFinite(retime.trimOut) ? Math.min(durMax, retime.trimOut / FPS) : durMax;
        const stepSec = (retime.reverse ? 1 : -1) * retime.speed * framesPerTick / FPS;
        nextTime = Math.max(minTime, Math.min(maxTime, (Number(curMedia.currentTime) || 0) + stepSec));
        atBoundary = retime.reverse ? (nextTime >= maxTime - 1e-6) : (nextTime <= minTime + 1e-6);
      } else if (retime?.box && retime.trimmed && (retime.headHandle > 0 || retime.tailHandle > 0)) {
        const minTime = retime.headHandle / FPS;
        const maxTime = Math.min(durMax, (retime.headHandle + retime.visible) / FPS);
        nextTime = Math.max(minTime, Math.min(maxTime, (Number(curMedia.currentTime) || 0) - framesPerTick / FPS));
        atBoundary = nextTime <= minTime + 1e-6;
      } else {
        nextTime = Math.max(0, Math.min(durMax, (Number(curMedia.currentTime) || 0) - framesPerTick / FPS));
        atBoundary = nextTime <= 1e-6;
      }
      if (cur.kind === 'sequence' || cur.kind === 'compare') curMedia.seek(nextTime);
      else curMedia.currentTime = nextTime;
      this.syncPlayhead(curMedia);
      if (atBoundary) {
        this._stopReverseShuttle();
        this.syncTransport?.();
      }
    };
    media._h3cReverseStepper?.stop?.();
    media.pause();
    media.playbackRate = active?.kind === 'video' ? this._videoPlaybackRate(media, baseRate) : baseRate;
    stepReverse();
    if (this.shuttleSpeed < 0) {
      this._reverseTimer = setInterval(stepReverse, intervalMs);
      this._reverseTimer.unref?.();
    }
    this.syncTransport?.();
  }

  playActiveRangeLoop() {
    const editor = this.host?.editor;
    const range = editor?.activeRange?.();
    if (!editor || !range) return;
    const cls = editor.classifyActiveRange(range);
    const hasSequence = this.hasSequencePlayable();
    const hasFull = !editor.fullLink?.hidden || hasSequence;
    let active = this.activePlayer();
    const shown = active?.kind === 'video' ? active.video : null;
    const preferTake = (this.view === 'take' || shown?.dataset?.view === 'take' || !hasFull)
      && cls?.kind === 'clip';
    if (preferTake) {
      const box = editor.state.boxes[cls.boxIndex];
      if (box) {
        if (editor.selected !== cls.boxIndex) {
          editor.select(cls.boxIndex);
          this.refreshPlayer?.(this.host.watch?.() ?? { running: false, preview: null });
          active = this.activePlayer();
        }
        const takeVideo = active?.kind === 'video' ? active.video : null;
        const startF = boxStart(editor.state, cls.boxIndex);
        const visible = visibleFrames(editor.state, cls.boxIndex);
        const trimmed = takeVideo?.dataset.box === box.id && takeVideo?.dataset.stacked === '1';
        const retime = this._clipRetimeFor(editor, cls.boxIndex, trimmed);
        const opts = { trimmed: retime.trimmed, fps: FPS, speed: retime.speed, reverse: retime.reverse, trimOut: retime.trimOut, headHandle: retime.headHandle };
        const startSec = takeVideoSeconds(startF, visible, retime.trimIn, range.inFrame, opts);
        const endSec = takeVideoSeconds(startF, visible, retime.trimIn, Math.min(startF + visible - 1, range.outFrame - 1), opts);
        if (startSec != null && endSec != null) {
          const regionStart = retime.reverse
            ? Math.max(retime.trimIn / FPS, endSec - retime.speed / FPS)
            : startSec;
          const regionEnd = retime.reverse
            ? Math.max(regionStart + 1 / FPS, startSec)
            : endSec + retime.speed / FPS;
          this.playRegion({ start: regionStart, end: regionEnd, view: 'take', loop: true });
          this._activeRangeLoopKey = `${range.inFrame}:${range.outFrame}:${box.id}:take`;
          return;
        }
      }
    }
    if (hasFull) {
      const exportState = videoExport(editor.status);
      const hasCurrentMp4 = Boolean(!editor.fullLink?.hidden && exportState?.ready !== false);
      const playlist = (hasCurrentMp4 || !hasSequence) ? null : this.currentSequencePlaylist();
      const clock = hasCurrentMp4 || (!hasSequence && !editor.fullLink?.hidden)
        ? (editor.videoClock ?? (editor.state?.boxes?.length ? videoClock(editor.state, (item, i) => visibleFrames(editor.state, i)) : null))
        : (playlist?.clock?.length ? playlist.clock : (editor.state?.boxes?.length ? videoClock(editor.state, (item, i) => visibleFrames(editor.state, i)) : null));
      const startSec = videoSeconds(clock, range.inFrame);
      const endSec = videoSeconds(clock, Math.max(range.inFrame, range.outFrame - 1));
      if (startSec != null && endSec != null) {
        this.playRegion({ start: startSec, end: endSec + 1 / FPS, view: 'full', loop: true });
        this._activeRangeLoopKey = `${range.inFrame}:${range.outFrame}:full`;
      }
    }
  }

  syncRangeLoopPlayback() {
    if (!this._activeRangeLoopKey) return;
    if (!this._clearRegionPlayback) return;
    const editor = this.host?.editor;
    const range = editor?.activeRange?.();
    if (!editor?.loopRange || !range) {
      this._clearRegionPlayback();
      return;
    }
    const hasFull = !editor.fullLink?.hidden || this.hasSequencePlayable();
    const cls = editor.classifyActiveRange(range);
    const key = cls?.kind === 'clip' && (this.view === 'take' || !hasFull)
      ? `${range.inFrame}:${range.outFrame}:${editor.state.boxes[cls.boxIndex]?.id ?? ''}:take`
      : `${range.inFrame}:${range.outFrame}:full`;
    if (key !== this._activeRangeLoopKey) {
      this.playActiveRangeLoop();
    }
  }

  syncLoopDefault() {
    const editor = this.host?.editor;
    if (!editor) return;
    const projectLoop = isLoopEnabled(editor.state);
    if (this._lastLoopHost !== this.host || this._lastProjectLoopEnabled !== projectLoop) {
      this._lastLoopHost = this.host;
      this._lastProjectLoopEnabled = projectLoop;
      this._loopPlaybackOverride = null;
    }
  }

  isAutoLoopView(view = this.view) {
    const editor = this.host?.editor;
    if (!editor || !isLoopEnabled(editor.state)) return false;
    if (view === 'full') return true;
    return view === 'take' && editor.state.boxes.length === 1 && !editor.pickedLayer?.();
  }

  effectiveLoopPlayback(view = null) {
    const editor = this.host?.editor;
    if (!editor) return false;
    this.syncLoopDefault();
    if (editor.activeRange?.()) return Boolean(editor.loopRange);
    if (this._loopPlaybackOverride !== null && this._loopPlaybackOverride !== undefined) {
      return Boolean(this._loopPlaybackOverride);
    }
    if (editor.loopRange) return true;
    const active = this.activePlayer();
    const activeView = active?.kind === 'sequence' ? 'full' : active?.kind === 'compare' ? 'compare' : active?.video?.dataset?.view;
    const resolvedView = view ?? activeView ?? this.view ?? 'take';
    return this.isAutoLoopView(resolvedView);
  }

  syncVideoLoop(target = undefined) {
    const resolved = target === undefined ? this.activePlayer() : target;
    const media = (resolved?.kind === 'sequence' || resolved?.kind === 'compare') ? resolved.player
      : resolved?.kind === 'video' ? resolved.video
      : resolved;
    if (!media) return;
    if (this._clearRegionPlayback) {
      media.loop = false;
      return;
    }
    const retime = (media !== this.sequencePlayer && !media?.playlist) ? this._videoRetimeFor(media) : null;
    if (retime?.box && retime.trimmed && (retime.headHandle > 0 || retime.tailHandle > 0)) {
      media.loop = false;
      return;
    }
    const view = (media === this.sequencePlayer || media?.playlist) ? 'full' : (media.dataset?.view || this.view || 'take');
    media.loop = this.effectiveLoopPlayback(view);
  }

  toggleLoop(nextLoop) {
    const editor = this.host?.editor;
    if (!editor) return;
    this.syncLoopDefault();
    const hasRange = Boolean(editor.activeRange?.());
    const next = typeof nextLoop === 'boolean' ? nextLoop : !this.effectiveLoopPlayback();
    editor.loopRange = next;
    if (hasRange) {
      if (next) this.playActiveRangeLoop();
      else this._clearRegionPlayback?.();
    } else {
      this._loopPlaybackOverride = next;
      if (!next) this._clearRegionPlayback?.();
    }
    this.syncVideoLoop();
    this.syncTransport?.();
  }

  getAudioScrubbing() {
    if (typeof this._audioScrubbing === 'boolean') return this._audioScrubbing;
    let enabled = false;
    try {
      const raw = typeof localStorage !== 'undefined' ? localStorage.getItem(AUDIO_SCRUB_KEY) : null;
      enabled = raw === '1' || raw === 'true';
    } catch {
      enabled = false;
    }
    this._audioScrubbing = enabled;
    return enabled;
  }

  setAudioScrubbing(enabled, { announce = false } = {}) {
    const next = Boolean(enabled);
    this._audioScrubbing = next;
    try {
      if (typeof localStorage !== 'undefined') {
        localStorage.setItem(AUDIO_SCRUB_KEY, next ? '1' : '0');
      }
    } catch { /* storage may be unavailable */ }
    if (this.sequencePlayer) {
      this.sequencePlayer.audioScrubbing = next;
    }
    this.syncTransport?.();
    if (announce) {
      this.announcer?.announce(next ? 'Audio scrubbing turned on.' : 'Audio scrubbing turned off.');
    }
    return next;
  }

  toggleAudioScrubbing(nextEnabled, options = {}) {
    const next = typeof nextEnabled === 'boolean' ? nextEnabled : !this.getAudioScrubbing();
    return this.setAudioScrubbing(next, options);
  }

  splitAtPlayhead(frame) {
    const editor = this.host?.editor;
    if (!editor) return null;
    const at = Number.isFinite(frame) ? frame : this.currentPlayheadFrame();
    const res = editor.splitAtPlayhead?.(at);
    this.refresh();
    return res;
  }

  branchAtPlayhead(frame) {
    const editor = this.host?.editor;
    if (!editor) return null;
    const at = Number.isFinite(frame) ? frame : this.currentPlayheadFrame();
    const res = editor.branchAtPlayhead?.(at);
    this.refresh();
    return res;
  }

  insertFreezeAtPlayhead(frame) {
    const editor = this.host?.editor;
    if (!editor) return null;
    const at = Number.isFinite(frame) ? frame : this.currentPlayheadFrame();
    const res = editor.insertFreezeAtPlayhead?.(at);
    this.refresh();
    return res;
  }

  editChunkFromRange(detail = {}) {
    const editor = this.host?.editor;
    if (!editor) return null;
    const res = editor.editChunkFromRange?.({
      inFrame: detail?.inFrame ?? null,
      outFrame: detail?.outFrame ?? null,
    });
    if (this.isTimelineExpanded?.() && (res?.routed === 'bridge' || res?.error)) {
      this.setTimelineExpanded(false);
    }
    this.syncTransport?.();
    return res;
  }

  _canQuickCreateRangePatch(snap) {
    if (snap?.readOnly) return false;
    const editor = this.host?.editor;
    if (!editor?.state?.boxes?.length) return false;
    const range = snap?.range ?? editor.activeRange?.();
    if (!range || !(range.outFrame > range.inFrame)) return false;
    const cls = editor.classifyActiveRange?.(range);
    if (!cls || cls.kind !== 'clip') return false;
    return Boolean(editor.isClipRendered?.(cls.boxIndex));
  }

  createAudioPatchFromRange(detail = {}) {
    const editor = this.host?.editor;
    if (!editor) return null;
    const range = detail?.range ?? null;
    const res = editor.createAudioPatchFromRange?.({
      inFrame: detail?.inFrame ?? range?.inFrame ?? null,
      outFrame: detail?.outFrame ?? range?.outFrame ?? null,
    });
    this.syncTransport?.();
    return res;
  }

  createKeyframePatchFromRange(detail = {}) {
    const editor = this.host?.editor;
    if (!editor) return null;
    const range = detail?.range ?? null;
    const frame = Number.isFinite(detail?.frame) ? detail.frame : this.currentPlayheadFrame();
    const res = editor.createKeyframePatchFromRange?.({
      inFrame: detail?.inFrame ?? range?.inFrame ?? null,
      outFrame: detail?.outFrame ?? range?.outFrame ?? null,
      playheadFrame: frame,
    });
    this.syncTransport?.();
    return res;
  }

  addOrEditMarkerAtPlayhead() {
    const editor = this.host?.editor;
    if (!editor) return null;
    return editor.addOrEditMarkerAt?.(this.currentPlayheadFrame());
  }

  jumpToMarker(direction = 1) {
    const editor = this.host?.editor;
    const markers = editor?.state?.markers;
    if (!Array.isArray(markers) || !markers.length) return null;
    const maxFrame = Math.max(0, totalFrames(editor.state) - 1);
    const clampFrame = (frame) => Math.max(0, Math.min(maxFrame, Math.round(Number(frame) || 0)));
    const current = this.currentPlayheadFrame();
    const sorted = markers
      .map((marker) => ({ marker, frame: clampFrame(marker.frame) }))
      .sort((a, b) => a.frame - b.frame);
    let target = null;
    if (direction < 0) {
      for (let i = sorted.length - 1; i >= 0; i -= 1) {
        if (sorted[i].frame < current) {
          target = sorted[i];
          break;
        }
      }
    } else {
      for (let i = 0; i < sorted.length; i += 1) {
        if (sorted[i].frame > current) {
          target = sorted[i];
          break;
        }
      }
    }
    if (!target) return null;
    this.seekTimeline(target.frame);
    return target.marker;
  }

  _setPinNote(message) {
    const editor = this.host?.editor;
    const boxId = editor?.state?.boxes?.[editor.selected]?.id ?? null;
    this.pinNoteBox = message ? boxId : null;
    if (this.pinNote) {
      setText(this.pinNote, message || '');
      this.pinNote.hidden = !message;
    }
  }

  _announceGrabStatus(message, { error = false, autoHideMs = 5000 } = {}) {
    const text = error
      ? (message == null || (typeof message === 'string' && !message.trim()) ? '' : formatUserError(message))
      : String(message || '');
    this._setPinNote(text);
    if (!text) return;
    if (typeof this.showStatusToast === 'function') {
      this.showStatusToast(text, { error, autoHideMs: error ? 0 : autoHideMs });
    } else if (typeof this.showActivity === 'function') {
      this.showActivity({ text, error, autoHideMs: error ? 0 : autoHideMs });
    } else {
      this.announcer?.announce?.(text, { politeness: error ? 'assertive' : 'polite' });
    }
  }

  runMatchFrame() {
    const editor = this.host?.editor;
    if (!editor?.state?.boxes?.length) return false;
    const { match } = resolveLivePlayheadMatch(editor, this.root, { fps: FPS });
    if (!match || match.kind === 'gap') return false;
    executeMatchFrame(editor, match, { eventTarget: this.transport?.root ?? this.root, fps: FPS });
    return true;
  }

  _grabFrameShortcutLabel() {
    return formatShortcutHint('grabFrame', this.shortcutPrefs ?? (this.shortcutMode?.() ?? 'single'));
  }

  _syncGrabFrameMenuItems() {
    const shortcut = this._grabFrameShortcutLabel();
    const captureShortcut = formatShortcutHint('frameCapture', this.shortcutPrefs ?? (this.shortcutMode?.() ?? 'single'));
    if (this.grabFrameDownloadItem) {
      this.grabFrameDownloadItem.title = shortcut
        ? `Download the current frame as a PNG file (${shortcut})`
        : 'Download the current frame as a PNG file';
    }
    const isReadOnly = Boolean(this.host?.editor?.readOnly?.length);
    if (this.grabFrameSaveItem) {
      this.grabFrameSaveItem.disabled = isReadOnly;
      this.grabFrameSaveItem.title = isReadOnly
        ? 'Saving to Slots is disabled on read-only timelines'
        : 'Save the current frame to Slots (@image17+)';
    }
    if (this.grabFrameButton) {
      const canGrab = Boolean(this._canGrabFrame?.()) && !this._grabFrameBusy;
      this.grabFrameButton.disabled = !canGrab;
      if (!canGrab) {
        this.grabFrameButton.title = this._grabFrameBusy
          ? 'Capturing current frame…'
          : 'Capture frame unavailable — render or load a video frame at the playhead';
      } else {
        const hints = [captureShortcut, shortcut ? `${shortcut} to download PNG` : ''].filter(Boolean).join(' · ');
        this.grabFrameButton.title = hints
          ? `Capture frame, Match Frame, or save to Slots (${hints})`
          : 'Capture frame, Match Frame, or save to Slots';
      }
    }
  }

  _positionGrabFrameMenu() {
    const menu = this.grabFrameMenu;
    const trigger = this.grabFrameButton;
    if (!menu || !trigger || menu.hidden) return;
    const rect = trigger.getBoundingClientRect?.();
    if (!rect) return;
    const vw = Number(globalThis.window?.innerWidth) || Number(document?.documentElement?.clientWidth) || 0;
    const vh = Number(globalThis.window?.innerHeight) || Number(document?.documentElement?.clientHeight) || 0;
    const menuRect = menu.getBoundingClientRect?.();
    const menuW = Math.max(menuRect?.width || 0, menu.offsetWidth || 0, 170);
    const menuH = Math.max(menuRect?.height || 0, menu.offsetHeight || 0, 68);
    const gap = 4;
    const pad = 8;
    let left = rect.right - menuW;
    if (vw > 0) {
      left = Math.max(pad, Math.min(left, vw - menuW - pad));
    } else {
      left = Math.max(pad, left);
    }
    let top = rect.bottom + gap;
    let placement = 'bottom';
    if (vh > 0 && top + menuH > vh - pad) {
      const above = rect.top - gap - menuH;
      if (above >= pad || above > (vh - rect.bottom - gap - menuH)) {
        top = Math.max(pad, above);
        placement = 'top';
      } else {
        top = Math.max(pad, vh - menuH - pad);
      }
    } else {
      top = Math.max(pad, top);
    }
    menu.style.position = 'fixed';
    menu.style.left = `${Math.round(left)}px`;
    menu.style.top = `${Math.round(top)}px`;
    menu.style.right = 'auto';
    if (menu.dataset) menu.dataset.placement = placement;
  }

  openGrabFrameMenu() {
    if (!this.grabFrameMenu || !this.grabFrameButton || this.grabFrameButton.disabled) return;
    this._syncGrabFrameMenuItems();
    this._grabFrameMenuBinding?.destroy?.({ restoreFocus: false });
    this._grabFrameMenuBinding = null;
    this.grabFrameMenu.hidden = false;
    this._positionGrabFrameMenu();
    this._grabFrameMenuBinding = bindMenuPopover({
      menu: this.grabFrameMenu,
      trigger: this.grabFrameButton,
      items: [this.grabFrameDownloadItem, this.grabFrameSaveItem],
      itemRole: 'menuitem',
      label: 'Grab frame options',
      onClose: ({ restoreFocus } = {}) => this.closeGrabFrameMenu({ restoreFocus }),
    });
    if (!this._onGrabFrameMenuOutside) {
      this._onGrabFrameMenuOutside = (event) => {
        const target = event?.target;
        if (target === this.grabFrameButton || this.grabFrameButton?.contains?.(target)
          || target === this.grabFrameMenu || this.grabFrameMenu?.contains?.(target)) return;
        this.closeGrabFrameMenu();
      };
      document.addEventListener?.('pointerdown', this._onGrabFrameMenuOutside, true);
    }
    if (!this._onGrabFrameMenuDismiss) {
      this._onGrabFrameMenuDismiss = () => this.closeGrabFrameMenu({ restoreFocus: false });
      this.transport?.root?.addEventListener?.('scroll', this._onGrabFrameMenuDismiss, { passive: true });
      this.track?.addEventListener?.('scroll', this._onGrabFrameMenuDismiss, { passive: true });
      globalThis.window?.addEventListener?.('resize', this._onGrabFrameMenuDismiss);
    }
  }

  closeGrabFrameMenu({ restoreFocus = false } = {}) {
    this.transport?.frameCapture?.close?.({ restoreFocus });
    if (this._onGrabFrameMenuOutside) {
      document.removeEventListener?.('pointerdown', this._onGrabFrameMenuOutside, true);
      this._onGrabFrameMenuOutside = null;
    }
    if (this._onGrabFrameMenuDismiss) {
      this.transport?.root?.removeEventListener?.('scroll', this._onGrabFrameMenuDismiss);
      this.track?.removeEventListener?.('scroll', this._onGrabFrameMenuDismiss);
      globalThis.window?.removeEventListener?.('resize', this._onGrabFrameMenuDismiss);
      this._onGrabFrameMenuDismiss = null;
    }
    const hadBinding = Boolean(this._grabFrameMenuBinding);
    if (this._grabFrameMenuBinding) {
      this._grabFrameMenuBinding.destroy({ restoreFocus });
      this._grabFrameMenuBinding = null;
    }
    if (this.grabFrameMenu) this.grabFrameMenu.hidden = true;
    this.grabFrameButton?.setAttribute?.('aria-expanded', 'false');
    if (!hadBinding && restoreFocus) this.grabFrameButton?.focus?.();
  }

  toggleGrabFrameMenu() {
    if (this.grabFrameMenu?.hidden) this.openGrabFrameMenu();
    else this.closeGrabFrameMenu({ restoreFocus: true });
  }

  _isVideoReadyForCapture(video) {
    if (!video) return false;
    const ready = Number(video.readyState);
    const width = Number(video.videoWidth);
    const height = Number(video.videoHeight);
    return ready >= 2 && width > 0 && height > 0;
  }

  _isSequenceOnGap() {
    if (!this._isSequenceMounted()) return false;
    const player = this.sequencePlayer;
    if (!player) return false;
    if (player._gapOverlay && !player._gapOverlay.hidden) return true;
    const seg = player.playlist?.segments?.[player._activeIndex];
    if (seg?.kind === 'gap') return true;
    return false;
  }

  _activeCaptureVideo() {
    if (this.isTimelineExpanded?.()) return null;
    if (this._isSequenceMounted()) {
      if (this._isSequenceOnGap()) return null;
      const video = this.sequencePlayer?._activeSlot?.() ?? null;
      return this._isVideoReadyForCapture(video) ? video : null;
    }
    if (this._isCompareMounted()) {
      const videoB = this.comparePlayer?.videoB ?? null;
      if (this._isVideoReadyForCapture(videoB)) return videoB;
      const videoA = this.comparePlayer?.videoA ?? null;
      if (this._isVideoReadyForCapture(videoA)) return videoA;
      return null;
    }
    const video = this.activeVideo();
    return this._isVideoReadyForCapture(video) ? video : null;
  }

  _isBakedFullVideoOnBridge(editor, activeVideo, globalFrame, span, duration) {
    const state = editor?.state;
    const boxes = state?.boxes;
    if (!boxes?.length) return false;
    const hasStatusSource = typeof editor.bridgeStatusOf === 'function' || Array.isArray(editor.status?.bridges);
    const bridgeStatusOf = (boxId) => editor.bridgeStatusOf?.(boxId)
      ?? (Array.isArray(editor.status?.bridges)
        ? editor.status.bridges.find((entry) => entry && entry.box === boxId) ?? null
        : null);
    const isBridgeActive = (br) => {
      if (!br || !br.before || br.bypass === true) return false;
      if (!hasStatusSource) return true;
      const st = bridgeStatusOf(br.before);
      const hasVideo = Boolean(st?.video?.file || st?.video?.filename || st?.video);
      return Boolean(st && st.status === 'done' && st.edge_stale !== true && hasVideo);
    };

    if (activeVideo) {
      let clock = Array.isArray(editor.videoClock) && editor.videoClock.length ? editor.videoClock : null;
      if (!clock && state.bridges?.length) {
        const activeBridges = state.bridges.filter(isBridgeActive);
        const effectiveState = activeBridges.length === state.bridges.length
          ? state
          : { ...state, bridges: activeBridges };
        clock = videoClock(effectiveState, duration);
      }
      if (Array.isArray(clock) && clock.length) {
        const videoFrame = Math.max(0, (Number(activeVideo.currentTime) || 0) * FPS);
        let matched = false;
        for (const [videoStart, frames, , moves] of clock) {
          if (videoFrame < videoStart + frames) {
            matched = true;
            if (!moves) return true;
            break;
          }
        }
        if (!matched) {
          const lastRow = clock[clock.length - 1];
          if (lastRow && !lastRow[3]) return true;
        }
      }
    }

    const bridges = Array.isArray(state.bridges) ? state.bridges : [];
    if (!bridges.length) return false;
    const effectiveGlobal = (span && globalFrame === span.end && span.end > span.start)
      ? span.end - 1
      : globalFrame;
    for (const br of bridges) {
      if (!br || br.mode !== 'edit' || !isBridgeActive(br)) continue;
      const targetIdx = boxes.findIndex((b) => b.id === br.before);
      if (targetIdx < 0) continue;
      const prevIdx = tracks.previousIndex(state, targetIdx, true);
      if (prevIdx == null) continue;
      const brStatus = bridgeStatusOf(br.before);
      const left = Math.max(0, Math.round(Number(br.left ?? brStatus?.left) || 0));
      const right = Math.max(0, Math.round(Number(br.right ?? brStatus?.right) || 0));
      if (left + right <= 0) continue;
      const seamFrame = tracks.startFrame(state, br.before, duration);
      if (effectiveGlobal >= seamFrame - left && effectiveGlobal < seamFrame + right) {
        return true;
      }
    }
    return false;
  }

  _resolveClipGrabTarget() {
    const expanded = Boolean(this.isTimelineExpanded?.());
    const view = this.view ?? 'take';
    const editor = this.host?.editor;
    const boxes = editor?.state?.boxes;
    if (!boxes?.length) return null;
    const seqMounted = !expanded && this._isSequenceMounted();
    const activeVideo = (expanded || seqMounted) ? null : this.activeVideo();
    if (!expanded) {
      if (this._isCompareMounted()) return null;
      if (view !== 'full' && view !== 'take') return null;
      if (view === 'full' && this._isSequenceOnGap()) return null;
      if (activeVideo?.dataset?.view && !['full', 'take'].includes(activeVideo.dataset.view)) {
        return null;
      }
      if (activeVideo?.dataset?.stacked === '1') return null;
      if (view === 'take' && editor.pickedLayer?.()) return null;
    }
    const globalFrame = this.currentPlayheadFrame();
    if (!Number.isFinite(globalFrame)) return null;
    const duration = (item, i) => visibleFrames(editor.state, i);
    const visible = tracks.visibleSpans(editor.state, duration);
    if (!visible.length) return null;
    let span = visible.find((s) => s.start <= globalFrame && globalFrame < s.end) ?? null;
    if (!span && globalFrame > 0) {
      const last = visible.at(-1);
      if (last && globalFrame === last.end) span = last;
    }
    if (!span?.id) return null;
    if (!expanded) {
      if (seqMounted) {
        const seg = this.sequencePlayer?.playlist?.segments?.[this.sequencePlayer._activeIndex];
        if (!seg || seg.kind !== 'box' || seg.boxId !== span.id) return null;
      } else if (view === 'full' && this._isBakedFullVideoOnBridge(editor, activeVideo, globalFrame, span, duration)) {
        return null;
      }
      if (view === 'take') {
        const displayedBoxId = activeVideo?.dataset?.box || boxes[editor.selected]?.id || null;
        if (displayedBoxId && span.id !== displayedBoxId) return null;
      }
    }
    const boxIndex = boxes.findIndex((b) => b.id === span.id);
    if (boxIndex < 0 || !editor.isClipRendered?.(boxIndex)) return null;
    const box = boxes[boxIndex];
    if (box.freeze || editor.statusOf?.(box)?.stack?.file) return null;
    const clipStart = tracks.startFrame(editor.state, box.id, duration);
    const trimIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
    const played = Math.max(1, renderedFrames(editor.state, boxIndex));
    const trimOut = Number.isInteger(box.trim_out) && box.trim_out > 0
      ? Math.min(played, box.trim_out)
      : played;
    const frame = partialTimelineOffsetToSourceFrame(globalFrame - clipStart, {
      trimIn,
      trimOut,
      speed: clipSpeed(box),
      reverse: clipReverse(box),
      stacked: false,
      fps: FPS,
    });
    return { boxIndex, box, frame, clipNum: boxIndex + 1 };
  }

  _canGrabFrame() {
    if (this._grabFrameBusy) return false;
    return Boolean(this._resolveClipGrabTarget() || this._activeCaptureVideo());
  }

  _grabFrameTooltip() {
    if (this._grabFrameBusy) return 'Grabbing frame…';
    if (this._canGrabFrame()) {
      const shortcut = this._grabFrameShortcutLabel();
      return shortcut
        ? `Grab current frame as PNG or save to Slots (${shortcut} to download PNG)`
        : 'Grab current frame as PNG or save to Slots';
    }
    return 'Grab frame unavailable: move playhead onto a rendered clip or load a video first';
  }

  _isDesktopViewport() {
    const viewportWidth = Number(
      typeof innerWidth === 'number' && Number.isFinite(innerWidth)
        ? innerWidth
        : (globalThis.window?.innerWidth ?? 0),
    );
    return viewportWidth >= 900 && !this.mobileMedia?.matches && !this.narrowMedia?.matches;
  }

  _findSlotCardInSidebar(slot) {
    if (!slot || !this.library) return null;
    if (typeof this.library.querySelector === 'function' && /^[a-zA-Z0-9_-]+$/.test(slot)) {
      const found = this.library.querySelector(`.h3cr-card[data-name="${slot}"]`);
      if (found) return found;
    }
    const stack = [this.library];
    while (stack.length) {
      const node = stack.pop();
      if (!node) continue;
      if (node.dataset?.name === slot && (node.classList?.contains?.('h3cr-card') || /\bh3cr-card\b/.test(node.className || ''))) {
        return node;
      }
      const children = node.children;
      if (children?.length) {
        for (let i = children.length - 1; i >= 0; i--) stack.push(children[i]);
      }
    }
    return null;
  }

  _revealSavedSlotInSidebar(editor, slot) {
    if (!this._isDesktopViewport()) return;
    this.setReferencesVisible(true, { user: false });
    if (editor?.referencesEl) editor.referencesEl.open = true;
    const card = this._findSlotCardInSidebar(slot);
    card?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
  }

  _saveGrabbedFrameToPictures(editor, file, title) {
    if (!editor?.state || !file?.filename) {
      throw new Error('Could not save grabbed frame to Slots.');
    }
    const [slot] = addPictures(editor.state, [{ file }]);
    const picture = editor.state.pictures?.find((item) => item.slot === slot);
    if (picture && title) picture.title = title;
    editor.commit?.();
    editor.host?.undoStep?.();
    editor.renderRefmods?.();
    this.syncCapabilities?.();
    this._revealSavedSlotInSidebar(editor, slot);
    return slot;
  }

  async _extractClipFrame(editor, boxId, frame) {
    const payload = {
      name: editor.host?.sequenceName?.() ?? '',
      timeline: serialize(editor.state),
      box: boxId,
      frame,
    };
    let res;
    if (typeof editor.host?.extractPatchFrame === 'function') {
      res = await editor.host.extractPatchFrame(payload);
    } else if (typeof globalThis.fetch === 'function') {
      const resp = await globalThis.fetch('/h3c/patches/extract-frame', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      res = await resp.json();
    } else {
      throw new Error('Frame extraction is unavailable right now. Check that ComfyUI is running and try again.');
    }
    if (!res?.ok || !res.file?.filename) {
      throw new Error(res?.error || `Could not extract frame f${frame}.`);
    }
    return res;
  }

  _downloadFileUrl(url, filename) {
    const anchor = el('a');
    anchor.href = url;
    anchor.download = filename;
    anchor.rel = 'noopener';
    anchor.style.display = 'none';
    document.body?.append?.(anchor);
    anchor.click?.();
    anchor.remove?.();
  }

  _proxyViewUrl(file, scale) {
    const mode = normalizePlaybackResolution(scale);
    if (mode === 'full' || !file?.filename) return '';
    const fileType = file.type || 'output';
    if (fileType !== 'output') return '';
    const subfolder = String(file.subfolder || '').replace(/\\/g, '/').replace(/^\/+|\/+$/g, '');
    const parts = subfolder.split('/').filter(Boolean);
    if (parts.length !== 2 || parts[0] !== 'h3_sequences' || parts[1] === '.' || parts[1] === '..') return '';
    const filename = String(file.filename).trim();
    if (!filename || filename.includes('/') || filename.includes('\\') || filename.includes('\0') || filename.startsWith('.')) {
      return '';
    }
    if (!/\.(?:mp4|mov|mkv|webm|m4v|avi)$/i.test(filename)) return '';
    const q = new URLSearchParams({
      subfolder: `${parts[0]}/${parts[1]}`,
      filename,
      scale: mode,
    });
    if (file.v != null && file.v !== '') q.set('v', String(file.v));
    return `/h3c/timeline/proxy?${q.toString()}`;
  }

  _defaultViewUrl(file, { resolution = 'full' } = {}) {
    if (!file?.filename) return '';
    const mode = normalizePlaybackResolution(resolution);
    if (mode !== 'full') {
      const proxyUrl = this._proxyViewUrl(file, mode);
      if (proxyUrl) return proxyUrl;
    }
    const q = new URLSearchParams({
      filename: file.filename,
      type: file.type || 'output',
      subfolder: file.subfolder || '',
    });
    if (file.v != null && file.v !== '') q.set('v', String(file.v));
    return `/view?${q.toString()}`;
  }

  _proxyScaleOfVideo(video) {
    const src = String(video?.getAttribute?.('src') || video?.src || '');
    if (!src.includes('/h3c/timeline/proxy')) return null;
    try {
      const parsed = new URL(src, 'http://localhost');
      if (parsed.pathname !== '/h3c/timeline/proxy') return null;
      const scale = normalizePlaybackResolution(parsed.searchParams.get('scale'));
      return scale === 'full' ? null : scale;
    } catch {
      return null;
    }
  }

  _fullSourceUrlForVideo(video) {
    const seg = this._isSequenceMounted()
      ? this.sequencePlayer?.playlist?.segments?.[this.sequencePlayer._activeIndex]
      : null;
    if (seg?.fullUrl && seg.fullUrl !== seg.url) return seg.fullUrl;
    const src = String(video?.getAttribute?.('src') || video?.src || '');
    if (!src.includes('/h3c/timeline/proxy')) return null;
    try {
      const parsed = new URL(src, 'http://localhost');
      if (parsed.pathname !== '/h3c/timeline/proxy') return null;
      const filename = parsed.searchParams.get('filename') || '';
      const subfolder = parsed.searchParams.get('subfolder') || '';
      const v = parsed.searchParams.get('v') || '';
      if (!filename) return null;
      const file = { filename, subfolder, type: 'output', ...(v ? { v } : {}) };
      return this.host?.viewUrl?.(file) ?? this._defaultViewUrl(file);
    } catch {
      return null;
    }
  }

  async _captureFullSourceFramePng(fullUrl, seekTimeSec, timeoutMs = 4000) {
    if (!fullUrl || typeof document?.createElement !== 'function') return null;
    const probe = document.createElement('video');
    if (!probe || typeof probe.addEventListener !== 'function') return null;
    probe.muted = true;
    probe.playsInline = true;
    probe.preload = 'auto';
    probe.crossOrigin = 'anonymous';
    const targetTime = Number.isFinite(Number(seekTimeSec)) && Number(seekTimeSec) > 0 ? Number(seekTimeSec) : 0;
    try {
      await new Promise((resolve, reject) => {
        let settled = false;
        const timer = setTimeout(() => {
          if (settled) return;
          settled = true;
          reject(new Error('Full-resolution source timed out.'));
        }, timeoutMs);
        timer?.unref?.();
        const finish = (err) => {
          if (settled) return;
          settled = true;
          clearTimeout(timer);
          probe.removeEventListener?.('loadeddata', onLoaded);
          probe.removeEventListener?.('seeked', onSeeked);
          probe.removeEventListener?.('error', onError);
          if (err) reject(err);
          else resolve();
        };
        const onError = () => finish(new Error('Could not load full-resolution source.'));
        const onSeeked = () => finish(null);
        const onLoaded = () => {
          if (targetTime > 0 && Math.abs((Number(probe.currentTime) || 0) - targetTime) > 1e-3) {
            try {
              probe.currentTime = targetTime;
              return;
            } catch {
              /* fall through */
            }
          }
          finish(null);
        };
        probe.addEventListener('loadeddata', onLoaded);
        probe.addEventListener('seeked', onSeeked);
        probe.addEventListener('error', onError);
        probe.src = fullUrl;
        probe.load?.();
      });
      if (!(Number(probe.videoWidth) > 0 && Number(probe.videoHeight) > 0)) return null;
      return await this._captureVideoFramePng(probe);
    } catch {
      return null;
    } finally {
      try {
        probe.pause?.();
        probe.removeAttribute?.('src');
        probe.load?.();
      } catch { /* ignore */ }
    }
  }

  async _captureVideoFramePng(video) {
    const width = Math.max(1, Math.round(Number(video.videoWidth) || Number(video.width) || 0));
    const height = Math.max(1, Math.round(Number(video.videoHeight) || Number(video.height) || 0));
    const canvas = document.createElement('canvas');
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext?.('2d');
    if (!ctx) throw new Error('Canvas 2D context is unavailable.');
    ctx.drawImage(video, 0, 0, width, height);
    if (typeof canvas.toBlob === 'function') {
      const blob = await new Promise((resolve, reject) => {
        try {
          canvas.toBlob((result) => {
            if (result) resolve(result);
            else reject(new Error('Could not encode video frame as PNG.'));
          }, 'image/png');
        } catch (err) {
          reject(err);
        }
      });
      return { blob, dataUrl: null };
    }
    if (typeof canvas.toDataURL === 'function') {
      const dataUrl = canvas.toDataURL('image/png');
      return { blob: null, dataUrl };
    }
    throw new Error('Canvas PNG export is unavailable.');
  }

  async grabCurrentFrame({ mode = 'download' } = {}) {
    if (this._grabFrameBusy) return null;
    const host = this.host;
    if (!host || this.root?.hidden) return null;
    const editor = host.editor;
    const isSlotsMode = mode === 'slots' || mode === 'stills';
    if (isSlotsMode && editor?.readOnly?.length) {
      this._announceGrabStatus('Saving to Slots is unavailable on read-only timelines.', { error: true });
      return null;
    }
    const clipTarget = this._resolveClipGrabTarget();
    const videoEl = clipTarget ? null : this._activeCaptureVideo();
    if (!clipTarget && !videoEl) {
      this._announceGrabStatus('No rendered clip or loaded video frame available to grab.', { error: true });
      return null;
    }
    const token = (this._grabFrameToken = (this._grabFrameToken ?? 0) + 1);
    const isStale = () => this._grabFrameToken !== token || this.host !== host || Boolean(this.root?.hidden);
    this._grabFrameBusy = true;
    this.syncTransport?.();
    this._announceGrabStatus(isSlotsMode ? 'Saving frame to Slots…' : 'Grabbing frame…', { autoHideMs: 0 });
    try {
      if (clipTarget) {
        const extracted = await this._extractClipFrame(editor, clipTarget.box.id, clipTarget.frame);
        if (isStale()) return null;
        if (isSlotsMode) {
          if (editor?.readOnly?.length) {
            this._announceGrabStatus('Saving to Slots is unavailable on read-only timelines.', { error: true });
            return null;
          }
          const slot = this._saveGrabbedFrameToPictures(editor, extracted.file, `Clip ${clipTarget.clipNum} · f${clipTarget.frame}`);
          this._announceGrabStatus(`Saved Clip ${clipTarget.clipNum} frame f${clipTarget.frame} to Slots (@${slot}).`);
          return { ...extracted.file, slot };
        }
        const url = host.viewUrl?.(extracted.file)
          ?? editor.host?.viewUrl?.(extracted.file)
          ?? this._defaultViewUrl(extracted.file);
        this._downloadFileUrl(url, `clip_${clipTarget.clipNum}_f${clipTarget.frame}.png`);
        this._announceGrabStatus(`Downloaded Clip ${clipTarget.clipNum} frame f${clipTarget.frame} as PNG.`);
        return extracted.file;
      }

      const frameNum = Math.max(0, this.currentPlayheadFrame());
      const filename = `frame_f${frameNum}.png`;
      const proxyScale = this._proxyScaleOfVideo(videoEl);
      let capturedFromProxy = false;
      let captureResult = null;
      if (proxyScale) {
        const fullUrl = this._fullSourceUrlForVideo(videoEl);
        if (fullUrl) {
          captureResult = await this._captureFullSourceFramePng(fullUrl, videoEl.currentTime);
          if (isStale()) return null;
        }
        if (!captureResult) {
          const scaleLabel = proxyScale === 'quarter' ? 'Quarter' : 'Half';
          if (isSlotsMode) {
            this._announceGrabStatus(
              `Switch playback resolution to Full before saving a frame to Slots (currently playing ${scaleLabel} proxy).`,
              { error: true },
            );
            return null;
          }
          capturedFromProxy = true;
        }
      }
      const { blob, dataUrl } = captureResult ?? await this._captureVideoFramePng(videoEl);
      if (isStale()) return null;
      if (isSlotsMode) {
        if (editor?.readOnly?.length) {
          this._announceGrabStatus('Saving to Slots is unavailable on read-only timelines.', { error: true });
          return null;
        }
        const uploadFn = typeof editor?.host?.uploadPicture === 'function'
          ? (file) => editor.host.uploadPicture(file)
          : typeof host.uploadPicture === 'function'
            ? (file) => host.uploadPicture(file)
            : typeof editor?.host?.importGuide === 'function'
              ? (file) => editor.host.importGuide(file)
              : typeof host.importGuide === 'function'
                ? (file) => host.importGuide(file)
                : null;
        if (!uploadFn) {
          throw new Error('Saving to Slots is unavailable.');
        }
        let uploadBlob = blob;
        if (!uploadBlob && dataUrl && typeof globalThis.fetch === 'function') {
          uploadBlob = await (await globalThis.fetch(dataUrl)).blob();
          if (isStale()) return null;
        }
        if (!uploadBlob) throw new Error('Could not encode video frame for Slots import.');
        const fileObj = typeof File === 'function'
          ? new File([uploadBlob], filename, { type: 'image/png' })
          : uploadBlob;
        const uploaded = await uploadFn(fileObj);
        if (isStale()) return null;
        if (editor?.readOnly?.length) {
          this._announceGrabStatus('Saving to Slots is unavailable on read-only timelines.', { error: true });
          return null;
        }
        const savedFile = uploaded?.file ?? uploaded;
        const slot = this._saveGrabbedFrameToPictures(editor, savedFile, `Frame f${frameNum}`);
        this._announceGrabStatus(`Saved frame f${frameNum} to Slots (@${slot}).`);
        return { ...savedFile, slot };
      }

      if (blob && typeof URL?.createObjectURL === 'function') {
        const objectUrl = URL.createObjectURL(blob);
        try {
          this._downloadFileUrl(objectUrl, filename);
        } finally {
          const revokeTimer = setTimeout(() => URL.revokeObjectURL?.(objectUrl), 1000);
          revokeTimer?.unref?.();
        }
      } else if (dataUrl) {
        this._downloadFileUrl(dataUrl, filename);
      } else {
        throw new Error('Could not create PNG download URL.');
      }
      if (capturedFromProxy) {
        const scaleLabel = proxyScale === 'quarter' ? 'Quarter' : 'Half';
        this._announceGrabStatus(
          `Downloaded frame f${frameNum} as PNG (${scaleLabel} proxy — switch to Full resolution for full-res capture).`,
        );
        return { filename, source: 'canvas', proxy: proxyScale };
      }
      this._announceGrabStatus(`Downloaded frame f${frameNum} as PNG.`);
      return { filename, source: 'canvas' };
    } catch (error) {
      if (isStale()) return null;
      const msg = error?.name === 'SecurityError'
        ? 'Cannot capture video frame due to cross-origin (CORS) restrictions.'
        : error;
      this._announceGrabStatus(msg, { error: true });
      return null;
    } finally {
      if (this._grabFrameToken === token) {
        this._grabFrameBusy = false;
        if (!isStale()) this.syncTransport?.();
      }
    }
  }

  syncTransport() {
    if (!this.transport) return;
    const editor = this.host?.editor;
    const active = this.activePlayer();
    const media = this._mediaOf(active);
    const editorFrame = editor?.playheadFrame;
    const frame = Number.isFinite(editorFrame) ? editorFrame : (media ? this.timelineFrameOf(media) : 0);
    const inlinePlaying = Boolean(this.isTimelineExpanded?.() && editor?.expandedTimeline?.isInlinePlaying?.());
    if (this.isTimelineExpanded?.()) {
      if (!inlinePlaying && (this.shuttleSpeed ?? 0) > 0) {
        this.shuttleSpeed = 0;
        editor?.expandedTimeline?.setPlaybackRate?.(this._effectivePlaybackRate());
      } else if (inlinePlaying && (this.shuttleSpeed ?? 0) < 0) {
        this._stopReverseShuttle();
      }
    }
    const playing = inlinePlaying || this._isMediaPlaying(media) || (this.shuttleSpeed ?? 0) < 0;
    const hasInlinePlayable = Boolean(this.isTimelineExpanded?.() && editor?.expandedTimeline?.hasAnyPlayableClip?.());
    const hasVideo = Boolean(media)
      || hasInlinePlayable
      || Boolean(editor && (!editor.fullLink?.hidden || this.hasSequencePlayable()));
    this.transport.update({
      frame: Number.isFinite(frame) ? frame : (editor?.playheadFrame ?? 0),
      totalFrames: editor?.state ? totalFrames(editor.state) : 0,
      playing,
      shuttleSpeed: this.shuttleSpeed ?? 0,
      playbackRate: this._effectivePlaybackRate(),
      range: editor?.activeRange?.() ?? null,
      rangeIn: editor?.rangeIn ?? null,
      rangeOut: editor?.rangeOut ?? null,
      loop: this.effectiveLoopPlayback(),
      audioScrubbing: this.getAudioScrubbing(),
      hasVideo,
      hasClip: Boolean(editor?.state?.boxes?.length),
      readOnly: Boolean(editor?.readOnly?.length),
      shortcutMode: this.shortcutMode(),
      shortcutPrefs: this.getShortcutPrefs(),
    });
    this._syncGrabFrameMenuItems();
    if (this.grabFrameButton?.disabled) {
      if (this.grabFrameMenu && !this.grabFrameMenu.hidden) this.closeGrabFrameMenu();
      if (this.transport?.frameCapture?.isOpen) this.transport.frameCapture.close({ restoreFocus: false });
    }
    if (!playing) {
      this.transport.updateAudioLevel?.(null);
    }
    if (this._stageAnnotations?.isOpen?.()) {
      this._stageAnnotations.syncFrame();
    }
  }

  clipLocalFrameFor(boxId) {
    const editor = this.host?.editor;
    if (!editor || !boxId) return 0;
    const video = this.activeVideo();
    if (video && video.dataset?.box === boxId
      && ['take', 'chosen'].includes(video.dataset?.view)
      && video.dataset?.stacked !== '1') {
      return Math.max(0, Math.round((Number(video.currentTime) || 0) * FPS));
    }
    const boxIndex = editor.state?.boxes?.findIndex((b) => b.id === boxId) ?? -1;
    if (boxIndex < 0) return 0;
    const globalFrame = this.currentPlayheadFrame();
    const clipStart = boxStart(editor.state, boxIndex);
    return timelineOffsetToSourceFrame(editor.state, boxIndex, globalFrame - clipStart, { inclusive: true });
  }

  seekClipLocalFrame(boxId, localFrame) {
    const editor = this.host?.editor;
    if (!editor || !boxId || !Number.isFinite(localFrame)) return;
    const targetFrame = Math.max(0, Math.round(localFrame));
    const video = this.activeVideo();
    if (video && video.dataset?.box === boxId
      && ['take', 'chosen'].includes(video.dataset?.view)
      && video.dataset?.stacked !== '1') {
      video.currentTime = targetFrame / FPS;
      this.syncPlayhead(video);
      if (this._stageAnnotations?.isOpen?.()) {
        this._stageAnnotations.syncFrame(targetFrame);
      }
      return;
    }
    const boxIndex = editor.state?.boxes?.findIndex((b) => b.id === boxId) ?? -1;
    if (boxIndex < 0) return;
    const clipStart = boxStart(editor.state, boxIndex);
    const timelineOffset = sourceFrameToTimelineOffset(editor.state, boxIndex, targetFrame, { inclusive: true });
    const timelineFrame = Math.max(0, clipStart + timelineOffset);
    this.seekTimeline(timelineFrame);
    if (this._stageAnnotations?.isOpen?.()) {
      this._stageAnnotations.syncFrame(targetFrame);
    }
  }

  _hasActiveStageOverlay() {
    return Boolean(this.patchInspector?._maskOpen || this._stageAnnotations?.isOpen?.());
  }

  setForceBaseTake(enabled) {
    const next = Boolean(enabled);
    if (next) {
      this._resetActiveViewerZoom?.({ emit: false });
    }
    if (next === this._forceBaseTake) return;
    if (next) {
      if (!this._savedStageForBaseTake) {
        this._savedStageForBaseTake = { view: this.view, chosen: this.chosen };
      }
      this._forceBaseTake = true;
      this.view = 'take';
      this.chosen = null;
    } else {
      this._forceBaseTake = false;
      const saved = this._savedStageForBaseTake;
      this._savedStageForBaseTake = null;
      if (saved) {
        this.view = saved.view;
        this.chosen = saved.chosen;
      }
    }
    if (this.host?.editor) {
      this.refreshPlayer(this.host.watch?.() ?? { running: false, preview: null });
    }
    this.syncStageMaskPreview?.();
  }

  openStageBoxOverlay(config = {}) {
    if (!this.stage) return false;
    this._resetActiveViewerZoom?.({ emit: false });
    if (this.patchInspector?._maskOpen) {
      this.patchInspector.closeMaskEditor({ restoreFocus: false, keepBaseTake: Boolean(config.forceBaseTake), force: true });
    }
    if (this._stageAnnotations?.isOpen?.()) {
      this._stageAnnotations.close();
    }
    const boxId = config.boxId ?? config.owner?.boxId ?? this.host?.editor?.box?.()?.id ?? null;
    const forceBaseTake = Boolean(config.forceBaseTake);
    if (forceBaseTake) {
      this.setForceBaseTake(true);
    } else if (this._forceBaseTake) {
      this.setForceBaseTake(false);
    } else if (this.view && this.view !== 'take') {
      this._savedStageViewBeforeOverlay = { view: this.view, chosen: this.chosen };
      this.view = 'take';
      if (this.host?.editor) {
        this.refreshPlayer(this.host.watch?.() ?? { running: false, preview: null });
      }
    }
    this._stageBoxOwner = config.owner ? { ...config.owner } : (boxId ? { kind: 'clip', boxId } : null);
    const userOnClose = typeof config.onClose === 'function' ? config.onClose : null;
    this._stageAnnotations.open({
      stage: this.stage,
      getVideo: () => this.activeVideo(),
      getFrame: typeof config.getFrame === 'function'
        ? config.getFrame
        : () => this.clipLocalFrameFor(boxId),
      minFrame: config.minFrame ?? 0,
      maxFrame: config.maxFrame ?? null,
      boxes: Array.isArray(config.boxes) ? config.boxes : [],
      readOnly: Boolean(config.readOnly),
      onChange: config.onChange ?? null,
      onClose: () => {
        this._stageBoxOwner = null;
        if (!this.patchInspector?._maskOpen) {
          if (this._forceBaseTake) {
            this.setForceBaseTake(false);
          } else if (this._savedStageViewBeforeOverlay) {
            const saved = this._savedStageViewBeforeOverlay;
            this._savedStageViewBeforeOverlay = null;
            this.view = saved.view;
            this.chosen = saved.chosen;
            if (this.host?.editor) {
              this.refreshPlayer(this.host.watch?.() ?? { running: false, preview: null });
            }
          }
        }
        this.syncStageMaskPreview?.();
        userOnClose?.();
      },
    });
    this.syncStageMaskPreview?.();
    return true;
  }

  closeStageBoxOverlay() {
    if (this._stageAnnotations?.isOpen?.()) {
      this._stageAnnotations.close();
      this.syncStageMaskPreview?.();
      return true;
    }
    return false;
  }

  closeStageOverlays({ restoreFocus = false, discardMaskDirty = false } = {}) {
    let closed = false;
    if (this._stageAnnotations?.isOpen?.()) {
      this._stageAnnotations.close();
      closed = true;
    }
    if (this.patchInspector?._maskOpen || (discardMaskDirty && this.patchInspector?._maskDirty)) {
      this.patchInspector.closeMaskEditor({ restoreFocus, force: true, discardDirty: discardMaskDirty });
      closed = true;
    }
    if (this._forceBaseTake) {
      this.setForceBaseTake(false);
    }
    return closed;
  }

  // Player

  // A take may reopen before its list arrives. Retain that provisional descriptor,
  // then reconcile only a successful, idle list for its owner. Failed/busy or
  // another clip's results do not establish that a file has been deleted.
  chosenAvailable(chosen) {
    const editor = this.host.editor;
    if (chosen?.historyPreview && chosen?.video?.filename) return true;
    if (!chosen?.video?.filename || !editor.state.boxes.some(box => box.id === chosen.box)
      || (chosen.bridge && !editor.state.bridges?.some(bridge => bridge.before === chosen.box))) return false;
    if (chosen.patch) {
      const box = editor.state.boxes.find(item => item.id === chosen.box);
      if (!box?.patches?.some(p => p.id === chosen.patch)) return false;
      const pList = this.patchInspector?.takesPanel?.list;
      if (pList?.patch !== chosen.patch || !pList.found || pList.found.ok === false || pList.found.busy) return true;
      const section = pList.found.patch;
      if (pList.found.ok !== true && !Array.isArray(section?.takes)) return true;
      const matches = (video) => video?.filename === chosen.video.filename
        && video?.subfolder === chosen.video.subfolder && video?.type === chosen.video.type;
      return matches(section?.in_use?.video) || (section?.takes ?? []).some(take => matches(take.video));
    }
    const list = editor.takes.list;
    if (list?.box !== chosen.box || !list.found || list.found.ok === false || list.found.busy) return true;
    const section = list.found[chosen.bridge ? 'bridge' : 'box'];
    if (list.found.ok !== true && !Array.isArray(section?.takes)) return true;
    const matches = (video) => video?.filename === chosen.video.filename
      && video?.subfolder === chosen.video.subfolder && video?.type === chosen.video.type;
    return matches(section?.in_use?.video) || (section?.takes ?? []).some(take => matches(take.video));
  }

  // A candidate stays playable while the status lists one of its files; before the status arrives it is kept.
  candidateAvailable(candidate) {
    const editor = this.host.editor;
    if (!candidate?.file?.filename || !editor.state.bridges?.some(bridge => bridge.before === candidate.box)) return false;
    if (editor.status == null) return true;
    const same = file => file?.filename === candidate.file.filename && file?.subfolder === candidate.file.subfolder;
    return (editor.bridgeStatusOf(candidate.box)?.candidates ?? []).some(item =>
      [item.video, item.preview?.file, item.preview?.original].some(same));
  }

  // Plays `[start, end]` seconds in `'full'` (default) or `'take'`/`'chosen'` view, using SequencePlayer directly when
  // no current MP4 exists, or building on demand only when no sequential segments can play.
  playRegion({start, end, view = 'full', loop = false, inline = false} = {}) {
    if (this.moving) return;
    if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start) return;
    if (inline && this.isTimelineExpanded?.()) return;
    if (!inline && this.isTimelineExpanded?.()) {
      this.setTimelineExpanded?.(false);
    }
    this._stopReverseShuttle?.();
    this._clearRegionPlayback?.();
    if (this.isTimelineExpanded?.()) this.setTimelineExpanded(false);
    const targetView = view === 'take' || view === 'chosen' ? view : 'full';
    const startSequenceRegion = (player) => {
      const cleanup = () => {
        if (this._clearRegionPlayback === cleanup) {
          this._clearRegionPlayback = null;
          this._activeRangeLoopKey = null;
        }
        player.clearRegion();
        if (this._isSequenceMounted() && this.sequencePlayer === player) this.syncVideoLoop(player);
      };
      this._clearRegionPlayback = cleanup;
      player.loop = false;
      player.playRegion({start, end, loop});
      this.syncTransport?.();
    };
    if (targetView === 'full') {
      const editor = this.host?.editor;
      const exportState = videoExport(editor?.status);
      const fullUrl = editor && !editor.fullLink.hidden ? editor.fullLink.getAttribute('href') : null;
      const hasCurrentMp4 = Boolean(fullUrl && exportState?.ready !== false);
      const attached = editor?.host?.projectAttached === true;
      const playlist = hasCurrentMp4 ? null : this.currentSequencePlaylist();
      if (!hasCurrentMp4 && playlist && playlist.segments.length > 0) {
        if (this.view !== 'full') this.setView('full');
        const player = this._isSequenceMounted()
          ? (this.sequencePlayer.updatePlaylist(playlist), this.sequencePlayer)
          : this.showSequence(playlist);
        startSequenceRegion(player);
        return;
      }
      const existingVideo = this.activeVideo();
      if (exportState?.can_build && !attached && (exportState?.ready === false || (!fullUrl && !existingVideo))) {
        this.pendingRegion = loop ? {start, end, view: targetView, loop} : {start, end};
        this.pendingFullPlay = true;
        this.setView('full');
        this.host.buildVideo?.('draft');
        return;
      }
    }
    if (this.view !== targetView) this.setView(targetView);
    const active = this.activePlayer();
    if (active?.kind === 'sequence') {
      startSequenceRegion(active.player);
      return;
    }
    const video = active?.kind === 'video' ? active.video : null;
    if (!video) return;
    const reverseStepper = video._h3cReverseStepper ?? null;
    if (reverseStepper) {
      let cleaned = false;
      const restoreStepperConfig = () => {
        if (video._h3cReverseStepper !== reverseStepper) return;
        const r = this._videoRetimeFor(video);
        reverseStepper.updateConfig({
          startSec: r.trimIn / FPS,
          endSec: Number.isFinite(r.trimOut) ? r.trimOut / FPS : null,
          loop: () => Boolean(video.loop),
          onEnded: () => {
            this.shuttleSpeed = 0;
            this.syncTransport?.();
          },
        });
      };
      const cleanup = () => {
        if (cleaned) return;
        cleaned = true;
        video.removeEventListener('loadedmetadata', begin);
        reverseStepper.stop();
        restoreStepperConfig();
        if (this._clearRegionPlayback === cleanup) {
          this._clearRegionPlayback = null;
          this._activeRangeLoopKey = null;
        }
        if (this._isVideoMounted(video)) this.syncVideoLoop(video);
        this.syncTransport?.();
      };
      const begin = () => {
        if (cleaned) return;
        video.loop = false;
        reverseStepper.updateConfig({
          startSec: start,
          endSec: end,
          loop: Boolean(loop),
          onEnded: () => {
            this.shuttleSpeed = 0;
            cleanup();
          },
        });
        this._startReverseStepper(video, end);
        this.syncTransport?.();
      };
      this._clearRegionPlayback = cleanup;
      if ((video.readyState ?? 0) >= 1 || video.readyState === undefined) begin();
      else video.addEventListener('loadedmetadata', begin, {once: true});
      return;
    }
    let cleaned = false;
    const cleanup = () => {
      if (cleaned) return;
      cleaned = true;
      video.removeEventListener('timeupdate', onTime);
      video.removeEventListener('ended', onEnded);
      video.removeEventListener('seeking', onSeek);
      video.removeEventListener('loadedmetadata', begin);
      if (this._clearRegionPlayback === cleanup) {
        this._clearRegionPlayback = null;
        this._activeRangeLoopKey = null;
      }
      if (this._isVideoMounted(video)) this.syncVideoLoop(video);
    };
    const onTime = () => {
      if (video.currentTime < end) return;
      if (loop) {
        video.currentTime = start;
        video.play?.().catch?.(() => {});
        return;
      }
      video.pause();
      cleanup();
    };
    const onEnded = () => {
      if (loop) {
        video.currentTime = start;
        video.play?.().catch?.(() => {});
      } else {
        cleanup();
      }
    };
    const onSeek = () => {
      if (video.currentTime < start - 0.001 || video.currentTime > end + 0.001) cleanup();
    };
    const begin = () => {
      if (cleaned) return;
      video.loop = false;
      video.currentTime = start;
      video.addEventListener('timeupdate', onTime);
      video.addEventListener('ended', onEnded);
      video.addEventListener('seeking', onSeek);
      video.play?.().catch?.(() => {});
    };
    this._clearRegionPlayback = cleanup;
    if ((video.readyState ?? 0) >= 1 || video.readyState === undefined) begin();
    else video.addEventListener('loadedmetadata', begin, {once: true});
  }

  // The selected clip has another take in use than when the player last looked: it rendered, or an Undo put a take
  // back. The player then shows that take. A take chosen with Play gives way to it, since the take in use has no Play
  // of its own, and so does the full video when the clip rendered while the Studio was closed.
  followNewTake(box) {
    const editor = this.host.editor;
    if (!box || editor.status == null) return;
    const video = editor.statusOf(box)?.video;
    const file = video?.file ?? (video?.filename ? video : null);
    const key = file ? `${file.download_url ?? file.filename ?? ''}\n${file.v ?? ''}` : '';
    const seen = this.inUseSeen, reopened = this.reopened;
    this.inUseSeen = {box: box.id, key};
    this.reopened = false;
    if (seen?.box !== box.id || !file || seen.key === key) return;
    const chosen = this.chosen?.box === box.id && !this.chosen.bridge && !this.chosen.patch;
    if (chosen) this.chosen = null;
    if ((chosen && (this.view === 'chosen' || this.view === 'compare')) || (reopened && this.view === 'full')) {
      this.view = 'take';
      this.resumeAt = null;
    }
  }

  refreshPlayer(watch) {
    const {editor} = this.host;
    const box = editor.box();
    this.followNewTake(box);
    if (this.candidate && (this.candidate.box !== box?.id || !this.candidateAvailable(this.candidate))) {
      this.candidate = null;
      if (this.view === 'candidate') this.view = 'take';
    }
    if (this.chosen && !this.chosenAvailable(this.chosen)) {
      this.chosen = this.resumeAt = null;
      if (this.view === 'chosen' || this.view === 'compare') {
        this.view = 'take';
        this.setScreen();
      }
    }
    const runningBox = this.host.runningBox?.() ?? null;
    const runningBridge = this.host.runningBridge?.() ?? null;
    // The bridge view plays the take of the selected box's bridge; while the status is fetched again or rendering it keeps it.
    if (this.view === 'bridge' && (box?.id !== this.bridgeBox
      || (editor.status != null && !editor.bridgeStatusOf?.(this.bridgeBox)?.video && runningBridge !== this.bridgeBox))) this.view = 'take';
    // A chosen take plays only while its box is selected (unless it is a cross-clip/project history preview).
    const chosen = this.chosen?.historyPreview ? this.chosen : (box && this.chosen?.box === box.id ? this.chosen : null);
    if ((this.view === 'chosen' || this.view === 'compare') && !chosen) this.view = 'take';
    const compareFileA = chosen ? (chosen.videoA ?? this._activeTakeVideoFor(chosen, box)) : null;
    const compareSrcA = compareFileA ? this.host.viewUrl(compareFileA) : null;
    const compareSrcB = chosen?.video ? this.host.viewUrl(chosen.video) : null;
    if (this.view === 'compare' && (!compareSrcA || !compareSrcB)) {
      this.view = compareSrcB ? 'chosen' : (chosen?.bridge ? 'bridge' : 'take');
    }
    const entry = this.view === 'bridge' ? editor.bridgeStatusOf?.(this.bridgeBox) : box ? editor.statusOf(box) : null;
    // A clip with several videos plays its stack; a picked video of it plays its own take.
    const layer = this.view === 'bridge' ? null : editor.pickedLayer?.();
    const layerEntry = layer ? entry?.videos?.find((video) => video.id === layer.id) ?? null : null;
    const useBaseTake = Boolean(this._forceBaseTake && (this.view ?? 'take') === 'take' && !layer);
    const take = this.view === 'chosen' ? chosen.video : this.view === 'candidate' ? this.candidate.file
      : layer ? layerEntry?.video?.file ?? null
      : (this.view === 'bridge' || useBaseTake ? null : entry?.stack?.file) ?? entry?.video?.file ?? (entry?.video?.filename ? entry.video : null);
    const takeUrl = take ? this.host.viewUrl(take) : null;
    const fullUrl = editor.fullLink.hidden ? null : editor.fullLink.getAttribute('href');
    const partial = fullUrl ? editor.partialVideo : null;
    // The video so far plays once asked for; the take of the selected clip stays the default while clips render.
    const soFar = fullUrl ? editor.previewVideo : null;
    const exportState = videoExport(editor.status);
    const hasCurrentFullMp4 = Boolean(fullUrl && exportState?.ready !== false);
    const view = this.view ?? 'take';
    const hasSequence = this.hasSequencePlayable();
    const playlist = (!hasSequence || hasCurrentFullMp4) ? null : this.currentSequencePlaylist();
    const attached = editor.host?.projectAttached === true;
    const building = !!(exportState?.building || editor.status?.preview_video_building || editor.status?.partial_video_building || editor.status?.full_video_building);
    const exportError = exportState?.error || editor.status?.preview_error || editor.status?.export_error || '';
    const previewPending = !!(editor.status?.preview_video_building || editor.status?.preview_error || exportState?.mode === 'so_far');
    const buildingMaster = building && exportState?.building_quality === 'master';
    const exportName = exportState?.mode === 'partial' ? 'partial video'
      : previewPending ? 'video so far'
      : buildingMaster ? 'master full video'
      : exportState?.building_quality === 'draft' ? 'fast preview' : 'full video';
    const contScope = this._continuousExportScope();
    const rawContState = this.host?.continuousExportClient
      ? this.host.continuousExportClient.snapshotForScope(contScope)
      : (this.host?.continuousExportState ?? null);
    const contState = rawContState && scopesMatch(rawContState, contScope) ? rawContState : null;
    const contBusy = Boolean(this._continuousExportChecking || contState?.busy);
    const exportMsg = building ? `${fullUrl && !buildingMaster ? 'Updating' : buildingMaster ? 'Exporting' : 'Building'} the ${exportName}…`
      : contBusy ? CONTINUOUS_EXPORT_COPY.exportingNotice
      : exportError;
    this._lastPrimaryExportToast = {building: building || contBusy, exportError, message: exportMsg};
    const deliveryToast = this._resolveDeliveryToast(editor.status);
    const primaryExportMessage = this._syncExportToast({building: building || contBusy, exportError, message: exportMsg, delivery: deliveryToast});
    this.fullButton.setAttribute('aria-pressed', String(view === 'full'));
    this.takeButton.setAttribute('aria-pressed', String(view === 'take'));
    setText(this.takeButton, layer ? `Video ${editor.pickedLabel()} · take` : box?.layers?.length
      ? `Clip ${editor.selected + 1} · videos together` : box ? `Clip ${editor.selected + 1} · active take` : 'Clip take');
    const canClickFull = !!(fullUrl || hasSequence || (exportState?.can_build && !attached));
    this.fullButton.disabled = !canClickFull;
    this.fullButton.setAttribute('aria-busy', String(building && !buildingMaster && !hasSequence));
    const useMp4Label = hasCurrentFullMp4 || !hasSequence;
    const fullLabel = (useMp4Label && partial) ? `Partial video · ${partial.rendered}/${partial.boxes}`
      : (useMp4Label && soFar) ? previewLabel(soFar)
      : exportState?.mode === 'partial' ? videoButtonLabel(editor.status)
      : playlist?.mode === 'so_far' ? `Video so far · ${playlist.renderedBoxes}/${playlist.totalBoxes}`
      : playlist?.mode === 'full' ? 'Full video'
      : videoButtonLabel(editor.status);
    setText(this.fullButton, fullLabel);
    const seqSpan = playlist && playlist.renderedBoxes === 1 ? 'clip 1' : `clips 1–${playlist?.renderedBoxes ?? 0}`;
    this.fullButton.title = partial ? `Play the partial video: ${partialTitle(partial)}`
      : soFar ? previewTitle(soFar)
      : hasCurrentFullMp4 ? 'Play the whole Timeline'
      : hasSequence && playlist ? (playlist.mode === 'so_far'
        ? `Play ${seqSpan} of ${playlist.totalBoxes} instantaneously in the browser`
        : 'Play all rendered clips instantaneously in the browser')
      : fullUrl ? 'Play the whole Timeline'
      : canClickFull ? 'Build a fast preview and play the Timeline'
      : primaryExportMessage || 'No video yet: render the first clip to watch the video so far.';
    let masterExportBusy = false;
    if (this.exportMasterButton) {
      const isFullExport = exportState?.mode === 'full';
      const showExport = !attached && !!exportState?.can_build
        && (isFullExport ? !exportState.master_ready : !exportState.ready);
      const exportBusy = isFullExport ? buildingMaster : building;
      masterExportBusy = exportBusy;
      this.exportMasterButton.hidden = !showExport;
      this.exportMasterButton.disabled = !showExport || exportBusy;
      this.exportMasterButton.setAttribute('aria-busy', String(exportBusy));
      setText(this.exportMasterButton, isFullExport
        ? (exportBusy ? 'Exporting master…' : 'Export master')
        : (exportBusy ? 'Exporting video…' : 'Export video'));
      this.exportMasterButton.title = isFullExport
        ? 'Blend continuation seams and write the final full MP4 for download'
        : 'Assemble a downloadable MP4 of the video rendered so far';
    }
    if (this.continuousExportButton) {
      const hasRenderedSegments = (playlist ? playlist.renderedBoxes > 0 : hasSequence)
        || Boolean(exportState?.can_build || exportState?.ready || exportState?.master_ready);
      const showContinuous = !attached && hasRenderedSegments;
      this.continuousExportButton.hidden = !showContinuous;
      this.continuousExportButton.disabled = !showContinuous || contBusy;
      this.continuousExportButton.setAttribute('aria-busy', String(contBusy));
      setText(this.continuousExportButton, contBusy ? 'Exporting continuous…' : 'Continuous Export');
      this.continuousExportButton.title = CONTINUOUS_EXPORT_COPY.buttonTooltip;
    }
    if (this.continuousExportLinks) {
      const contFile = contState?.result?.file ?? null;
      const contUrl = contFile ? (this.host.viewUrl?.(contFile) ?? '') : '';
      if (this.continuousExportOpen) {
        if (contUrl) this.continuousExportOpen.href = contUrl;
        else this.continuousExportOpen.removeAttribute('href');
      }
      if (this.continuousExportDownload) {
        if (contUrl) {
          this.continuousExportDownload.href = contUrl;
          this.continuousExportDownload.download = contFile.filename || 'continuous.mp4';
        } else {
          this.continuousExportDownload.removeAttribute('href');
          this.continuousExportDownload.removeAttribute('download');
        }
      }
      this.continuousExportLinks.hidden = !contUrl;
    }
    if (this.continuousExportNote) {
      const contNote = contState?.error
        || contState?.result?.info
        || contState?.notice
        || this._continuousExportNotice
        || '';
      setText(this.continuousExportNote, contNote);
      this.continuousExportNote.hidden = !contNote;
    }
    if (this.continuousExportCancelButton) {
      const wasFocused = typeof document !== 'undefined' && document.activeElement === this.continuousExportCancelButton;
      if (!contBusy && wasFocused) {
        const fallback = (!this.exportMenuButton?.hidden && !this.exportMenuButton?.disabled && this.exportMenuButton)
          || (!this.continuousExportButton?.hidden && !this.continuousExportButton?.disabled && this.continuousExportButton)
          || this.root;
        fallback?.focus?.();
      }
      this.continuousExportCancelButton.hidden = !contBusy;
      this.continuousExportCancelButton.disabled = !contBusy || Boolean(contState?.cancelling);
      setText(this.continuousExportCancelButton, contState?.cancelling ? 'Cancelling…' : 'Cancel');
    }
    if (this.continuousExportBar) {
      const hasNote = Boolean(this.continuousExportNote && !this.continuousExportNote.hidden);
      this.continuousExportBar.hidden = !hasNote && !contBusy;
    }
    if (this.exportDialogButton) {
      const showDialogBtn = !attached && Boolean(exportState?.can_build || editor.status?.ok);
      this.exportDialogButton.hidden = !showDialogBtn;
      this.exportDialogButton.disabled = !showDialogBtn;
    }
    if (this.exportInterchangeButton) {
      const showInterchangeBtn = !attached && Boolean(exportState?.can_build || editor.status?.ok);
      this.exportInterchangeButton.hidden = !showInterchangeBtn;
      this.exportInterchangeButton.disabled = !showInterchangeBtn;
    }
    if (this.exportSubtitlesButton) {
      const showSubtitlesBtn = !attached && Boolean(exportState?.can_build || editor.status?.ok);
      this.exportSubtitlesButton.hidden = !showSubtitlesBtn;
      this.exportSubtitlesButton.disabled = !showSubtitlesBtn;
    }
    const anyExportVisible = Boolean(
      (this.exportMasterButton && !this.exportMasterButton.hidden)
      || (this.continuousExportButton && !this.continuousExportButton.hidden)
      || (this.exportDialogButton && !this.exportDialogButton.hidden)
      || (this.exportInterchangeButton && !this.exportInterchangeButton.hidden)
      || (this.exportSubtitlesButton && !this.exportSubtitlesButton.hidden),
    );
    const deliveryBuilding = Boolean(editor.status?.delivery_video?.building);
    const queueState = this._deliveryQueueController?.getState?.() ?? null;
    const queueRunning = Boolean(queueState?.running);
    const queueRunningCount = (queueState?.jobs || []).filter((j) => j?.state === 'running').length || (queueRunning ? 1 : 0);
    const otherExportBusy = Boolean(masterExportBusy || contBusy || deliveryBuilding);
    const anyExportBusy = Boolean(otherExportBusy || queueRunning);
    if (this.exportMenuWrap) this.exportMenuWrap.hidden = !anyExportVisible;
    if (this.exportMenuButton) {
      this.exportMenuButton.hidden = !anyExportVisible;
      this.exportMenuButton.disabled = !anyExportVisible;
      this.exportMenuButton.setAttribute('aria-busy', String(anyExportBusy));
      this.exportMenuButton.classList?.toggle?.('is-busy', anyExportBusy);
      setText(
        this.exportMenuButton,
        otherExportBusy
          ? 'Exporting… ▾'
          : (queueRunning ? `Export · ${queueRunningCount} running ▾` : 'Export ▾'),
      );
    }
    if (!anyExportVisible && this.exportMenu && !this.exportMenu.hidden) {
      this.closeExportMenu?.();
    }
    this.syncExportDialog?.(editor.status);
    this.takeButton.disabled = !box;
    const boxBridgeEntry = box ? editor.bridgeStatusOf?.(box.id) : null;
    const hasBoxBridgeVideo = Boolean(boxBridgeEntry?.video?.file || boxBridgeEntry?.video?.filename);
    const bridgeRenderingForBox = Boolean(box && watch.running && runningBridge === box.id);
    if (this.bridgeViewButton) {
      const showBridgeBtn = Boolean(box && (hasBoxBridgeVideo || bridgeRenderingForBox || view === 'bridge'));
      this.bridgeViewButton.hidden = !showBridgeBtn;
      this.bridgeViewButton.setAttribute('aria-pressed', String(view === 'bridge'));
      if (showBridgeBtn) setText(this.bridgeViewButton, `Bridge → Clip ${editor.selected + 1}`);
    }
    const defaultComparePair = !chosen && box ? this._defaultComparePairForView(box, view) : null;
    const canCompare = Boolean((chosen && compareSrcA && compareSrcB) || defaultComparePair);
    const compareAllowedViews = chosen
      ? ['chosen', 'compare', chosen.bridge ? 'bridge' : 'take']
      : ['take', 'bridge', 'compare'];
    this.switchButton.hidden = !canCompare || !compareAllowedViews.includes(view);
    this.switchButton.setAttribute?.('aria-pressed', String(view === 'compare'));
    setText(this.switchButton, view === 'compare' ? 'Exit compare' : 'Compare A/B');
    this.switchButton.title = view === 'compare'
      ? 'Exit A/B comparison and return to single-take view from the same moment'
      : 'Compare takes inline in split-wipe, side-by-side, or rapid flip mode from the same moment';
    this.fullLinks.hidden = view !== 'full' || !fullUrl;
    this.takeLinks.hidden = view === 'full' || view === 'compare' || !takeUrl;
    for (const node of [this.takeOpen, this.takeDownload]) {
      if (takeUrl) node.href = takeUrl;
      else node.removeAttribute('href');
    }
    if (takeUrl) this.takeDownload.download = take.filename;
    else this.takeDownload.removeAttribute('download');

    const bridgePreview = Boolean(
      watch.running && watch.preview && runningBridge
      && (this.bridgeBox === runningBridge || box?.id === runningBridge),
    );
    const clipPreview = !bridgePreview && Boolean(watch.running && watch.preview && box && runningBox === editor.selected + 1);
    const preview = (bridgePreview || clipPreview) ? watch.preview : null;
    const pinnable = view === 'take' && !layer && !!takeUrl && entry?.status === 'done' && !preview
      && editor.cast.pinTargets(editor.selected).length > 0;
    this.pinButton.hidden = !pinnable;
    if (!pinnable || this.pinMenu.dataset.box !== box.id) this.pinMenu.hidden = true;
    this.pinButton?.setAttribute?.('aria-expanded', String(!this.pinMenu.hidden));
    if (this.pinNoteBox !== box?.id) [this.pinNoteBox, this.pinNote.textContent] = [null, ''];
    this.pinNote.hidden = !this.pinNote.textContent;
    setText(this.soundtrackNote, view === 'full' ? soundtrackLine(soundtrackSlots(editor.state)) : '');
    this.soundtrackNote.hidden = !this.soundtrackNote.textContent;
    this.hint.hidden = preview?.source !== 'core';
    if (preview) {
      this.showLive(preview);
      setText(this.badge, bridgePreview
        ? bridgeLiveBadge(watch, editor.state?.boxes, runningBridge)
        : liveBadge(watch, runningBox));
    } else if (this.moving) {
      this.endLive();
      this.showMessage(MOVING);
      setText(this.badge, '');
    } else {
      const pendingRender = this.host?.pendingRenderStatus;
      const holdingLive = Boolean(
        pendingRender
        && !watch.running
        && !watch.failure
        && !watch.stopped
        && view !== 'full'
        && view !== 'chosen'
        && view !== 'compare'
        && view !== 'candidate'
        && this.screen.querySelector('.h3cx-live')
        && (
          pendingRender === true
          || (pendingRender.bridge && (this.bridgeBox === pendingRender.bridge || box?.id === pendingRender.bridge))
          || (!pendingRender.bridge && box && pendingRender.box === editor.selected + 1)
        ),
      );
      if (holdingLive) {
        this.syncTransport?.();
        this.syncStageMaskPreview?.();
        return;
      }
      this.endLive();
      // While the status is being fetched again after an edit, the playing video stays as it is.
      if (editor.status == null && this.activePlayer()) {
        this.syncVideoLoop();
        this.syncTransport?.();
        this.syncStageMaskPreview?.();
        return;
      }
      const src = view === 'full' ? fullUrl : takeUrl;
      // Carry playback position across a growing video so far or transitions between SequencePlayer and MP4.
      const currentPlayer = this.activePlayer();
      if (view === 'full' && hasCurrentFullMp4 && !this.resumeAt) {
        if (currentPlayer?.kind === 'sequence') {
          this.resumeAt = {time: currentPlayer.player.currentTime, playing: !currentPlayer.player.paused};
        } else if (currentPlayer?.kind === 'video' && currentPlayer.video.dataset.view === 'full'
          && currentPlayer.video.getAttribute('src') !== src) {
          this.resumeAt = {time: currentPlayer.video.currentTime, playing: !currentPlayer.video.paused};
        }
      } else if (view === 'full' && !hasCurrentFullMp4 && hasSequence && !this.resumeAt
        && currentPlayer?.kind === 'video' && currentPlayer.video.dataset.view === 'full') {
        this.resumeAt = {time: currentPlayer.video.currentTime, playing: !currentPlayer.video.paused};
      }
      const stacked = view === 'take' && !layer && !this._forceBaseTake && !!entry?.stack?.file;
      let usingSequence = false;
      if (view === 'full' && hasCurrentFullMp4) {
        const region = this.pendingRegion;
        const autoPlay = this.pendingFullPlay;
        this.pendingRegion = null;
        this.pendingFullPlay = false;
        if (autoPlay && !region) this.resumeAt = {time: this.resumeAt?.time ?? 0, playing: true};
        this.showVideo(src, {view, box: box?.id ?? '', stacked: ''});
        if (region) this.playRegion(region);
      } else if (view === 'full' && hasSequence) {
        usingSequence = true;
        const region = this.pendingRegion;
        const autoPlay = this.pendingFullPlay;
        this.pendingRegion = null;
        this.pendingFullPlay = false;
        this.showSequence(playlist, {autoPlay, region});
      } else if (view === 'compare' && compareSrcA && compareSrcB) {
        this.showCompare(compareSrcA, compareSrcB, {
          chosen,
          boxId: chosen.bridge ? chosen.box : (box?.id ?? chosen.box ?? ''),
          stacked: !chosen.bridge && !chosen.patch && !layer && !!entry?.stack?.file,
          canUseB: this._canUseComparedTake(chosen),
          useBTitle: this._useComparedTakeTitle(chosen),
        });
      } else if (src) {
        this.showVideo(src, {view, box: view === 'bridge' ? this.bridgeBox : box?.id ?? '', stacked: stacked ? '1' : ''});
      } else {
        if (!building && exportError) {
          this.pendingFullPlay = false;
          this.pendingRegion = null;
        }
        this.showMessage(view === 'full' ? (primaryExportMessage
          || (canClickFull ? 'Timeline changed — click Full video to build a fast preview.'
            : 'No video yet: render the first clip to watch the video so far.')) : 'Not rendered yet');
      }
      const isDraftFull = view === 'full' && !usingSequence && !partial && !soFar && !!src
        && exportState?.quality === 'draft' && !!exportState?.needs_master;
      setText(this.badge, view === 'compare' ? ''
        : view === 'chosen' ? this.chosenLabel(chosen) : view === 'candidate' ? this.candidate.label
        : view === 'bridge'
        ? `Bridge before clip ${editor.selected + 1}${!entry || entry.status === 'done' ? '' : ' · older take'}`
        : view === 'take' && takeUrl && (layer ? layerEntry : entry)?.status !== 'done'
        ? (!layer && entry?.reason ? `Outdated take — ${entry.reason}` : OLDER_TAKE)
        : usingSequence ? instantPreviewBadge(playlist)
        : view === 'full' && partial ? partialBadge(partial)
        : view === 'full' && soFar ? previewBadge(soFar)
        : isDraftFull ? draftBadge() : '');
    }
    this.badge.hidden = !this.badge.textContent;
    if (this.stagePipButton) {
      this.stagePipButton.hidden = !preview;
      this.stagePipButton.setAttribute('aria-pressed', String(Boolean(this._livePipPinned)));
      setText(this.stagePipButton, this._livePipPinned ? 'PiP pinned' : 'Pin PiP');
    }
    if (this.starterCta) {
      const showStarter = !watch?.running && !takeUrl && !fullUrl && !hasSequence
        && isStarterBlankTimeline(editor?.state, (item) => editor?.statusOf?.(item));
      this.starterCta.hidden = !showStarter;
      if (this.starterTemplatesRow) this.starterTemplatesRow.hidden = !showStarter;
    }
    this.syncStarterCta();
    this.syncTransport?.();
    this.syncStageMaskPreview?.();
  }

  _hasStarterAi() {
    if (!this.host) return false;
    return this.capabilities().textAi;
  }

  _hasStarterCastContext() {
    const state = this.host?.editor?.state;
    if (Array.isArray(state?.bible?.entities) && state.bible.entities.length > 0) return true;
    const connected = this.host?.connected?.();
    if (!connected || typeof connected !== 'object') return false;
    return ['images', 'audios', 'videos', 'video_audios'].some(
      (key) => Array.isArray(connected[key]) && connected[key].length > 0
    );
  }

  _createSocketSetupBanner(socketName, context) {
    const copy = OPTIONAL_SOCKET_COPY[socketName] ?? OPTIONAL_SOCKET_COPY.still_image;
    const callout = el('div', 'h3c-socket-callout');
    callout.dataset.socket = socketName;
    callout.hidden = true;
    const body = el('div', 'h3c-socket-callout-body');
    const warn = el('span', 'h3c-socket-callout-icon', '⚠');
    warn.setAttribute('aria-hidden', 'true');
    const text = el('p', 'h3c-socket-callout-text', formatUnwiredSocketGuidance(socketName, context));
    body.append(warn, text);
    const actions = el('div', 'h3c-socket-callout-actions');
    const revealBtn = button(
      copy.revealLabel,
      copy.revealTooltip,
      () => this.host?.revealOptionalSocket?.(socketName),
      'h3ct-primary h3c-socket-reveal-btn',
    );
    const showAllBtn = button(
      OPTIONAL_SOCKET_COPY.showAllOptionalLabel,
      OPTIONAL_SOCKET_COPY.showSocketsTooltip,
      () => this.host?.revealOptionalSocket?.(socketName, {showAll: true}),
      'h3c-socket-show-all-btn',
    );
    actions.append(revealBtn, showAllBtn);
    callout.append(body, actions);
    return callout;
  }

  syncSocketSetupBanners() {
    const host = this.host;
    const canReveal = typeof host?.revealOptionalSocket === 'function';
    const aiReady = this._hasStarterAi();
    const hasTextGen = Boolean(host?.hasTextGenerator?.());
    const hasStillCheck = typeof host?.hasStillImageInput === 'function';
    const stillWired = hasStillCheck ? Boolean(host.hasStillImageInput()) : true;

    if (this.storySocketBanner) {
      this.storySocketBanner.hidden = !(canReveal && !aiReady);
    }
    if (this.projectTextGeneratorBanner) {
      this.projectTextGeneratorBanner.hidden = !(canReveal && !hasTextGen);
    }
    const prepRoot = host?.editor?.cast?.preparation?.root ?? null;
    if (this._boundCastPrepRoot !== prepRoot) {
      if (this._boundCastPrepRoot && this._onCastPrepToggle) {
        this._boundCastPrepRoot.removeEventListener?.('toggle', this._onCastPrepToggle);
      }
      this._boundCastPrepRoot = prepRoot;
      if (prepRoot) {
        this._onCastPrepToggle ??= () => this.syncSocketSetupBanners();
        prepRoot.addEventListener?.('toggle', this._onCastPrepToggle);
      }
    }
    const prepActiveAndOpen = this.referencesTab === 'prepare' && Boolean(prepRoot?.open);
    if (this.castSocketBanner) {
      this.castSocketBanner.hidden = !(canReveal && hasStillCheck && !stillWired);
    }
    if (this.referencesSocketBanner) {
      this.referencesSocketBanner.hidden = !(canReveal && hasStillCheck && !stillWired && !prepActiveAndOpen);
    }
    this._storyAiControls?.syncBackendReveal?.();
  }

  syncStarterCta() {
    const aiReady = this._hasStarterAi();
    const hasCast = this._hasStarterCastContext();
    const readOnly = Boolean(this.host?.editor?.readOnly?.length);
    const attached = this._isProjectAttached();
    const boxCount = this.host?.editor?.state?.boxes?.length ?? 0;
    const mobile = Boolean(this.mobileMedia?.matches);
    const isSample = isSampleDemoTimeline(this.host?.editor?.state);
    if (this.starterSampleBtn) {
      this.starterSampleBtn.disabled = readOnly || attached || Boolean(this._sampleSequenceLoading);
      this.starterSampleBtn.title = attached
        ? 'Sample sequence demo is unavailable while an API project is attached.'
        : 'Load a 2-clip procedural sample sequence to test playback, trims, and joins immediately';
    }
    if (this.starterClipBtn) this.starterClipBtn.disabled = readOnly;
    if (this.sampleDemoBanner) this.sampleDemoBanner.hidden = !isSample;
    if (this.sampleDemoReplaceBtn) this.sampleDemoReplaceBtn.disabled = readOnly;
    if (this.sampleDemoTemplateBtn) this.sampleDemoTemplateBtn.disabled = readOnly;
    if (this.starterSecondClipBtn) {
      this.starterSecondClipBtn.hidden = boxCount === 0;
      this.starterSecondClipBtn.disabled = readOnly;
    }
    if (this.starterStoryBtn) this.starterStoryBtn.hidden = !aiReady;
    if (this.starterCastBtn) this.starterCastBtn.hidden = !hasCast;
    if (this.emptyInspectorClipBtn) {
      this.emptyInspectorClipBtn.hidden = !mobile;
      this.emptyInspectorClipBtn.disabled = readOnly;
    }
    for (const card of this.starterTemplateCards ?? []) card.disabled = readOnly;
    this.syncSocketSetupBanners();
  }

  applyStarterTemplate(templateId) {
    const editor = this.host?.editor;
    if (!editor || editor.readOnly?.length) return false;
    if (editor.promptDraftsReady?.() === false) return false;
    const template = getStarterTemplate(templateId);
    if (!template) return false;
    const context = this.host?.context?.() ?? 0;
    const wasSampleDemo = isSampleDemoTimeline(editor.state);
    this.host?.undoStep?.();
    if (wasSampleDemo) {
      editor.state.boxes = [];
    }
    const reuseBlankFirst = !wasSampleDemo && editor.state.boxes.length === 1
      && isStarterBlankTimeline(editor.state, (item) => editor?.statusOf?.(item));
    const firstIndex = reuseBlankFirst ? 0 : editor.state.boxes.length;
    const affectedTracks = new Set();
    for (let i = 0; i < template.clips.length; i++) {
      const clipDef = template.clips[i];
      const isCut = i > 0 && Boolean(clipDef.cut);
      let box;
      let boxIdx;
      if (i === 0 && reuseBlankFirst) {
        boxIdx = 0;
        box = editor.state.boxes[0];
        box.cut = tracks.enabled(editor.state);
        box.frames = snapFrames(clipDef.frames, true, context);
      } else {
        boxIdx = addBox(editor.state, context, clipDef.frames);
        box = editor.state.boxes[boxIdx];
        if (isCut) box.cut = true;
        box.frames = snapFrames(clipDef.frames, boxIdx === 0 || Boolean(box.cut), context);
      }
      if (box.track) affectedTracks.add(box.track);
      const {prompt_spec, prompt} = buildStarterClipSpec(clipDef);
      box.prompt_spec = prompt_spec;
      box.prompt = prompt;
      if ((clipDef.spec?.shot?.dialogue?.length ?? 0) > 0) box.dialogue = 'manual';
      else delete box.dialogue;
    }
    if (tracks.enabled(editor.state)) {
      if (affectedTracks.size) {
        for (const trackId of affectedTracks) {
          tracks.resolveOverlaps(editor.state, { trackId, duration: (_, j) => visibleFrames(editor.state, j) });
        }
      } else {
        tracks.resolveOverlaps(editor.state, { duration: (_, j) => visibleFrames(editor.state, j) });
      }
    }
    editor.selected = firstIndex;
    editor.selectionAnchor = firstIndex;
    const firstBox = editor.state.boxes[firstIndex];
    editor.selectedIds = firstBox ? new Set([firstBox.id]) : new Set();
    if (firstBox) {
      if ('rawPrompt' in editor) editor.rawPrompt = false;
      if (editor._lastPromptVideoId === firstBox.id) editor._lastPromptVideoId = null;
      if (editor.promptEl && editor.activePromptEl === editor.promptEl) editor.activePromptEl = null;
    }
    editor.commit?.();
    this.host?.undoStep?.();
    if (wasSampleDemo) {
      this._resetChecklistForNewSequence();
    }
    this.inspect({ kind: 'clip', box: firstBox?.id ?? null, reveal: true });
    editor.focusClipPrompt?.();
    return true;
  }

  _buildOnboardingChecklist() {
    this._checklistState = loadChecklistState();
    this._checklistClip1Baseline = null;
    this._checklistProjectKey = null;
    this._checklistWasSampleDemo = false;
    this._sampleSequenceLoading = false;

    const section = el('section', 'h3cx-checklist');
    section.id = 'h3cx-onboarding-checklist';
    section.setAttribute('aria-label', 'First-Sequence Checklist');

    const head = el('div', 'h3cx-checklist-head');
    const titleWrap = el('div', 'h3cx-checklist-title-wrap');
    const title = el('span', 'h3cx-checklist-title', 'First-Sequence Checklist');
    this.checklistProgressEl = el('span', 'h3cx-checklist-progress', '0/4 done');
    titleWrap.append(title, this.checklistProgressEl);

    const stepsEl = el('div', 'h3cx-checklist-steps');
    stepsEl.id = 'h3cx-onboarding-checklist-steps';
    stepsEl.setAttribute('role', 'list');

    const controls = el('div', 'h3cx-checklist-controls');
    this.checklistCollapseBtn = button('Collapse', 'Collapse or expand the First-Sequence Checklist', () => {
      this._setChecklistState(setChecklistCollapsed(this._checklistState, !this._checklistState.collapsed));
    }, 'h3cx-checklist-collapse');
    this.checklistCollapseBtn.setAttribute('aria-controls', stepsEl.id);
    this.checklistDismissBtn = button('Dismiss', 'Hide the First-Sequence Checklist (reopen anytime from the header)', () => {
      this._setChecklistState(setChecklistDismissed(this._checklistState, true));
      this.checklistToggleBtn?.focus?.({ preventScroll: true });
    }, 'h3cx-checklist-dismiss');
    controls.append(this.checklistCollapseBtn, this.checklistDismissBtn);
    head.append(titleWrap, controls);

    this.checklistStepRows = {};
    for (const def of CHECKLIST_STEP_DEFS) {
      const row = el('div', 'h3cx-checklist-step');
      row.setAttribute('role', 'listitem');
      row.dataset.step = def.id;
      const main = el('div', 'h3cx-checklist-step-main');
      const badge = el('span', 'h3cx-checklist-step-badge', String(def.number));
      badge.setAttribute('aria-hidden', 'true');
      const copy = el('div', 'h3cx-checklist-step-copy');
      const stepTitle = el('span', 'h3cx-checklist-step-title', def.title);
      const stepHint = el('span', 'h3cx-checklist-step-hint', def.hint);
      copy.append(stepTitle, stepHint);
      main.append(badge, copy);
      const actionBtn = button(def.actionLabel, def.hint, () => this._runChecklistStepAction(def.id), 'h3cx-checklist-step-action');
      row.append(main, actionBtn);
      stepsEl.append(row);
      this.checklistStepRows[def.id] = { row, badge, actionBtn, def };
    }

    section.append(head, stepsEl);
    this.onboardingChecklistEl = section;
    this.checklistStepsEl = stepsEl;
    this._renderOnboardingChecklist();
  }

  _setChecklistState(nextState, { persist = true } = {}) {
    this._checklistState = nextState;
    if (persist) saveChecklistState(this._checklistState);
    this._renderOnboardingChecklist();
  }

  _renderOnboardingChecklist() {
    if (!this.onboardingChecklistEl) return;
    const state = this._checklistState ?? loadChecklistState();
    const { done, total } = countCompletedSteps(state);
    this.onboardingChecklistEl.hidden = Boolean(state.dismissed);
    if (this.checklistStepsEl) {
      this.checklistStepsEl.hidden = Boolean(state.collapsed);
    }
    if (this.checklistCollapseBtn) {
      setText(this.checklistCollapseBtn, state.collapsed ? 'Expand' : 'Collapse');
      this.checklistCollapseBtn.setAttribute('aria-expanded', String(!state.collapsed));
    }
    if (this.checklistProgressEl) {
      setText(this.checklistProgressEl, done === total ? `${done}/${total} complete` : `${done}/${total} done`);
      this.checklistProgressEl.classList.toggle('is-complete', done === total);
    }
    if (this.checklistToggleBtn) {
      this.checklistToggleBtn.setAttribute('aria-pressed', String(!state.dismissed));
      setIconLabel(
        this.checklistToggleBtn,
        state.dismissed
          ? `Show First-Sequence Checklist (${done}/${total} done)`
          : `Hide First-Sequence Checklist (${done}/${total} done)`,
      );
    }
    const boxes = this.host?.editor?.state?.boxes ?? [];
    const attached = this._isProjectAttached();
    for (const def of CHECKLIST_STEP_DEFS) {
      const entry = this.checklistStepRows?.[def.id];
      if (!entry) continue;
      const isDone = Boolean(state.steps?.[def.id]);
      entry.row.classList.toggle('is-done', isDone);
      entry.row.dataset.done = String(isDone);
      setText(entry.badge, isDone ? '✓' : String(def.number));
      if (def.id === 'clip2' && entry.actionBtn) {
        setText(entry.actionBtn, boxes.length >= 2 ? (def.inspectActionLabel || def.actionLabel) : def.actionLabel);
      }
      if (def.id === 'exportVideo' && entry.actionBtn) {
        entry.actionBtn.disabled = attached;
        entry.actionBtn.title = attached
          ? 'Video export is unavailable while an API project is attached.'
          : def.hint;
      }
    }
  }

  toggleOnboardingChecklistVisibility() {
    const current = this._checklistState ?? loadChecklistState();
    if (current.dismissed) {
      let next = setChecklistDismissed(current, false);
      next = setChecklistCollapsed(next, false);
      this._setChecklistState(next);
    } else {
      this._setChecklistState(setChecklistDismissed(current, true));
    }
  }

  onModelPreflightResult(report, { reason = null } = {}) {
    const next = applyModelPreflightToChecklist(this._checklistState ?? loadChecklistState(), report, { reason });
    if (next !== this._checklistState) this._setChecklistState(next);
  }

  onVideoBuildSuccess(status = null) {
    const next = applyExportSuccessToChecklist(this._checklistState ?? loadChecklistState(), status);
    if (next !== this._checklistState) this._setChecklistState(next);
  }

  _recordChecklistClip1Played() {
    const next = applyTimelineToChecklist(this._checklistState ?? loadChecklistState(), this.host?.editor?.state, {
      clip1Played: true,
    });
    if (next !== this._checklistState) this._setChecklistState(next);
  }

  _recordChecklistJoinInspected() {
    const next = applyTimelineToChecklist(this._checklistState ?? loadChecklistState(), this.host?.editor?.state, {
      joinInspected: true,
    });
    if (next !== this._checklistState) this._setChecklistState(next);
  }

  _isProjectAttached(host = this.host) {
    return Boolean(host?.project || host?.editor?.host?.projectAttached === true);
  }

  _currentChecklistProjectKey(host = this.host) {
    if (!host) return null;
    const projectId = host.projectStore?.projectId ?? host.node?.properties?.h3c_project_id ?? '';
    const seqName = typeof host.sequenceName === 'function' ? String(host.sequenceName() ?? '') : '';
    const nodeId = host.node?.id != null ? String(host.node.id) : '';
    return `${projectId}|${seqName}|${nodeId}`;
  }

  _resetChecklistProjectContext(host = this.host) {
    const prevWasSample = Boolean(this._checklistWasSampleDemo);
    const nextIsSample = isSampleDemoTimeline(host?.editor?.state);
    this._checklistClip1Baseline = null;
    this._checklistProjectKey = this._currentChecklistProjectKey(host);
    this._checklistWasSampleDemo = nextIsSample;
    if (prevWasSample && !nextIsSample) {
      this._resetChecklistForNewSequence();
    }
  }

  _resetChecklistForNewSequence() {
    this._checklistClip1Baseline = null;
    this._checklistWasSampleDemo = false;
    const next = resetClipStepsForNewSequence(this._checklistState ?? loadChecklistState());
    this._setChecklistState(next);
  }

  syncOnboardingChecklist() {
    const editor = this.host?.editor;
    const state = editor?.state;
    const boxes = Array.isArray(state?.boxes) ? state.boxes : [];
    const projectKey = this._currentChecklistProjectKey(this.host);
    const isSample = isSampleDemoTimeline(state);

    if (this._checklistProjectKey !== null && projectKey !== this._checklistProjectKey) {
      this._checklistClip1Baseline = null;
      if (this._checklistWasSampleDemo && !isSample) {
        this._resetChecklistForNewSequence();
      }
    } else if (this._checklistWasSampleDemo && !isSample) {
      this._checklistClip1Baseline = null;
      this._resetChecklistForNewSequence();
    }
    this._checklistProjectKey = projectKey;
    this._checklistWasSampleDemo = isSample;

    const firstBox = boxes[0] ?? null;
    let clip1PromptEdited = false;
    if (firstBox) {
      const promptText = String(firstBox.prompt ?? '').trim();
      if (!this._checklistClip1Baseline || this._checklistClip1Baseline.id !== firstBox.id) {
        this._checklistClip1Baseline = { id: firstBox.id, prompt: promptText };
      } else if (promptText && promptText !== this._checklistClip1Baseline.prompt) {
        clip1PromptEdited = true;
        this._checklistClip1Baseline = { id: firstBox.id, prompt: promptText };
      }
    } else {
      this._checklistClip1Baseline = null;
    }

    let next = applyTimelineToChecklist(this._checklistState ?? loadChecklistState(), state, {
      clip1PromptEdited,
    });
    if (next !== this._checklistState) {
      this._setChecklistState(next);
    } else {
      this._renderOnboardingChecklist();
    }
  }

  async _runChecklistStepAction(stepId) {
    if (stepId === 'checkModels') {
      if (typeof this.host?.recheckModelPreflight === 'function') {
        try {
          const report = await this.host.recheckModelPreflight({ retry: false });
          if (report?.ok && !report?.unavailable) {
            const checkedCount = Number(report.checkedCount ?? 0);
            if (checkedCount > 0) {
              this.onModelPreflightResult(report, { reason: 'resolved' });
              this.showStatusToast?.('All required workflow models are installed.');
            } else {
              this.showStatusToast?.('No model loaders are connected in this workflow yet. Connect MiniMax H3 loaders to verify models.');
            }
          }
        } catch (error) {
          this._showRecoveryError?.('Could not check models', error);
        }
      } else {
        this.showStatusToast?.('Connect MiniMax H3 loaders in ComfyUI to run model preflight.');
      }
      return;
    }
    if (stepId === 'clip1') {
      this.startWritingClip1();
      const firstBox = this.host?.editor?.state?.boxes?.[0] ?? null;
      const firstStatus = firstBox ? this.host?.editor?.statusOf?.(firstBox) : null;
      if (firstStatus?.video) {
        this.view = 'take';
        this.refresh();
        const active = this.activePlayer?.();
        const media = active?.kind === 'video' ? active.video : active?.player;
        media?.play?.()?.catch?.(() => {});
      }
      return;
    }
    if (stepId === 'clip2') {
      const boxes = this.host?.editor?.state?.boxes ?? [];
      if (boxes.length >= 2) {
        this.inspect({ kind: 'overlap', from: boxes[0].id, to: boxes[1].id, reveal: true });
      } else {
        this.addSecondClip();
      }
      return;
    }
    if (stepId === 'exportVideo') {
      if (this._isProjectAttached()) {
        this.showStatusToast?.('Video export is unavailable while an API project is attached.');
        return;
      }
      this.openExportDialog?.({ tab: 'video' });
    }
  }

  async loadSampleSequence() {
    const editor = this.host?.editor;
    if (!editor || editor.readOnly?.length || this._isProjectAttached() || this._sampleSequenceLoading) return false;
    const isBlank = isStarterBlankTimeline(editor.state, (item) => editor?.statusOf?.(item));
    const isAlreadySample = isSampleDemoTimeline(editor.state);
    if (!isBlank && !isAlreadySample) {
      const proceed = await openConfirmDialog({
        mount: this.root,
        title: 'Load sample sequence?',
        message: 'Replace the current timeline clips with the 2-clip procedural sample sequence? You can undo this change at any time.',
        confirmLabel: 'Load sample',
        cancelLabel: 'Cancel',
      });
      if (!proceed) return false;
    }

    this._sampleSequenceLoading = true;
    if (this.starterSampleBtn) {
      this.starterSampleBtn.disabled = true;
      setText(this.starterSampleBtn, 'Preparing sample…');
    }
    try {
      const clipSpecs = buildSampleSequenceClipSpecs();
      const requestedBoxes = clipSpecs.map((spec) => ({
        id: spec.defaultId,
        seed: newSeed(),
      }));

      let result;
      if (typeof this.host?.createSampleSequence === 'function') {
        result = await this.host.createSampleSequence({ boxes: requestedBoxes });
      } else {
        const sequence = this.host?.sequenceName?.() || 'sample_demo';
        const resp = await fetch('/h3c/timeline/sample-sequence', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: stringifyJSON({ name: sequence, boxes: requestedBoxes }),
        });
        result = await resp.json().catch(() => null);
        if (!resp.ok || !result?.ok) {
          throw new Error(result?.error || `Could not create sample sequence (HTTP ${resp.status}).`);
        }
      }

      const returnedClips = Array.isArray(result?.clips) ? result.clips : [];
      this.host?.undoStep?.();
      editor.state.boxes = [];
      const context = this.host?.context?.() ?? 0;

      for (let i = 0; i < clipSpecs.length; i += 1) {
        const spec = clipSpecs[i];
        const serverClip = returnedClips[i] ?? {};
        const boxIdx = addBox(editor.state, context, spec.frames);
        const box = editor.state.boxes[boxIdx];
        box.id = String(serverClip.box_id || requestedBoxes[i].id || box.id);
        box.seed = Number.isFinite(Number(serverClip.seed)) ? Number(serverClip.seed) : requestedBoxes[i].seed;
        box.frames = Number.isFinite(Number(serverClip.frames)) ? Number(serverClip.frames) : spec.frames;
        box.cut = false;
        box.exact = true;
        box.imported = true;
        box.import_name = String(serverClip.source_name || spec.import_name);
        box.prompt_spec = spec.prompt_spec;
        box.prompt = spec.prompt;
        if (typeof serverClip?.entry?.created === 'string' && serverClip.entry.created) {
          this.host?.setActiveTake?.(box.id, serverClip.entry.created);
        }
      }

      editor.selected = 0;
      editor.selectionAnchor = 0;
      const firstBox = editor.state.boxes[0] ?? null;
      editor.selectedIds = firstBox ? new Set([firstBox.id]) : new Set();
      this._checklistClip1Baseline = firstBox
        ? { id: firstBox.id, prompt: String(firstBox.prompt ?? '').trim() }
        : null;
      this._checklistWasSampleDemo = true;
      this._checklistProjectKey = this._currentChecklistProjectKey(this.host);

      editor.commit?.();
      this.host?.undoStep?.();
      if (typeof this.host?.refresh === 'function') {
        await this.host.refresh();
      }
      this.view = 'take';
      this.inspect({ kind: 'clip', box: firstBox?.id ?? null, reveal: true });
      this.refresh();

      const active = this.activePlayer?.();
      const media = active?.kind === 'video' ? active.video : active?.player;
      media?.play?.()?.catch?.(() => {});
      this.showStatusToast?.('Loaded 2-clip procedural sample sequence (56f + 51f @ 24 fps).');
      return true;
    } catch (error) {
      this._showRecoveryError?.('Could not load sample sequence', error);
      return false;
    } finally {
      this._sampleSequenceLoading = false;
      if (this.starterSampleBtn) {
        setText(this.starterSampleBtn, 'Try Sample Sequence');
        this.starterSampleBtn.disabled = Boolean(this.host?.editor?.readOnly?.length) || this._isProjectAttached();
      }
    }
  }

  replaceSampleWithRealProject() {
    const editor = this.host?.editor;
    if (!editor || editor.readOnly?.length) return false;
    this.host?.undoStep?.();
    editor.state.boxes = [];
    const context = this.host?.context?.() ?? 0;
    addBox(editor.state, context, defaultFrames(true, context));
    editor.selected = 0;
    editor.selectionAnchor = 0;
    const firstBox = editor.state.boxes[0] ?? null;
    editor.selectedIds = firstBox ? new Set([firstBox.id]) : new Set();
    editor.commit?.();
    this.host?.undoStep?.();
    this._resetChecklistForNewSequence();
    this.inspect({ kind: 'clip', box: firstBox?.id ?? null, reveal: true });
    editor.focusClipPrompt?.();
    this.refresh();
    return true;
  }

  startWritingClip1() {
    const editor = this.host?.editor;
    if (!editor || editor.readOnly?.length) return;
    if ((editor.state?.boxes?.length ?? 0) === 0) {
      editor.addBox();
    } else if (editor.selected !== 0 && typeof editor.select === 'function') {
      editor.select(0);
    }
    const boxId = editor.box()?.id ?? editor.state?.boxes?.[0]?.id ?? null;
    this.inspect({ kind: 'clip', box: boxId, reveal: true });
    editor.focusClipPrompt?.();
  }

  addSecondClip() {
    const editor = this.host?.editor;
    if (!editor || editor.readOnly?.length) return;
    if ((editor.state?.boxes?.length ?? 0) === 0) {
      editor.addBox();
    }
    if ((editor.state?.boxes?.length ?? 0) === 1) {
      editor.addBox();
    } else if ((editor.state?.boxes?.length ?? 0) >= 2 && editor.selected !== 1 && typeof editor.select === 'function') {
      editor.select(1);
    }
    const boxId = editor.box()?.id ?? editor.state?.boxes?.[1]?.id ?? null;
    this.inspect({ kind: 'clip', box: boxId, reveal: true });
    editor.focusClipPrompt?.();
  }

  chosenLabel(chosen) {
    const editor = this.host.editor;
    const boxIdx = editor.state.boxes.findIndex(box => box.id === chosen.box);
    const clipNum = (boxIdx >= 0 ? boxIdx : editor.selected) + 1;
    const prefix = chosen.patch ? `Clip ${clipNum} · patch ${chosen.patch}`
      : chosen.bridge ? `Bridge before clip ${clipNum}` : `Clip ${clipNum}`;
    const pList = chosen.patch ? this.patchInspector?.takesPanel?.list : null;
    const list = editor.takes.list;
    const section = chosen.patch
      ? (pList?.patch === chosen.patch ? pList.found?.patch : null)
      : (list?.box === chosen.box ? list.found?.[chosen.bridge ? 'bridge' : 'box'] : null);
    const sameFile = file => file?.filename === chosen.video.filename && file?.subfolder === chosen.video.subfolder
      && file?.type === chosen.video.type;
    const number = (section?.takes ?? []).findIndex(take => sameFile(take.video)) + 1;
    // A retained event can outlive a refreshed list; keep its descriptive label without inventing a take number.
    return number ? `${prefix} · take ${number}` : `${prefix} · ${chosen.label.replace(/^.*?take /i, 'take ')}`;
  }

  _activeTakeVideoFor(chosen, box = null) {
    const editor = this.host?.editor;
    if (!chosen || !editor) return null;
    if (chosen.patch) {
      const pList = this.patchInspector?.takesPanel?.list;
      const patchInUse = pList?.patch === chosen.patch ? pList.found?.patch?.in_use?.video : null;
      const raw = patchInUse ?? chosen.inUseVideo ?? null;
      return raw?.file ?? (raw?.filename ? raw : null);
    }
    if (chosen.bridge) {
      const bEntry = editor.bridgeStatusOf?.(chosen.box);
      const raw = bEntry?.video ?? chosen.inUseVideo ?? null;
      return raw?.file ?? (raw?.filename ? raw : null);
    }
    const targetBox = box && box.id === chosen.box ? box
      : editor.state?.boxes?.find((item) => item.id === chosen.box) ?? box;
    const entry = targetBox ? editor.statusOf?.(targetBox) : null;
    const layer = editor.pickedLayer?.();
    const layerEntry = layer ? entry?.videos?.find((video) => video.id === layer.id) ?? null : null;
    const raw = (layer ? layerEntry?.video?.file : null)
      ?? entry?.stack?.file ?? entry?.video?.file ?? (entry?.video?.filename ? entry.video : null)
      ?? chosen.inUseVideo ?? null;
    return raw?.file ?? (raw?.filename ? raw : null);
  }

  _findComparedTakeRecord(chosen = this.chosen) {
    const editor = this.host?.editor;
    if (!chosen || !editor) return null;
    const panel = chosen.patch ? this.patchInspector?.takesPanel : editor.takes;
    if (!panel) return null;
    const section = chosen.patch ? panel.patchSection : (chosen.bridge ? panel.bridgeSection : panel.boxSection);
    const list = panel.list;
    const part = chosen.patch
      ? (list?.box === chosen.box && list?.patch === chosen.patch ? list.found?.patch : null)
      : (list?.box === chosen.box ? list.found?.[chosen.bridge ? 'bridge' : 'box'] : null);
    const takes = part?.takes ?? [];
    const matched = takes.find((item) => (chosen.take && item.folder === chosen.take)
      || (chosen.created && item.created === chosen.created)
      || (item.video && chosen.video
        && item.video.filename === chosen.video.filename
        && item.video.subfolder === chosen.video.subfolder
        && item.video.type === chosen.video.type)) ?? null;
    return matched && section ? {panel, section, take: matched} : null;
  }

  _canUseComparedTake(chosen = this.chosen) {
    const editor = this.host?.editor;
    if (!chosen || !editor) return false;
    if (chosen.isActiveB === true) return false;
    if (editor.readOnly?.length || editor.host?.projectAttached === true) return false;
    if (editor.stale || editor.status?.ok !== true || editor.status?.unavailable) return false;
    const found = this._findComparedTakeRecord(chosen);
    if (found) return Boolean(found.take.usable);
    return chosen.usable !== false;
  }

  _useComparedTakeTitle(chosen = this.chosen) {
    const editor = this.host?.editor;
    if (chosen?.isActiveB === true) return 'Take B is already the active take';
    if (editor?.host?.projectAttached === true) return 'Take activation is disabled while a project is attached';
    if (editor?.readOnly?.length) return 'This Timeline is read-only';
    if (editor?.stale || editor?.status?.ok !== true || editor?.status?.unavailable) {
      return 'Wait for the Timeline’s status to catch up before promoting a take';
    }
    const found = this._findComparedTakeRecord(chosen);
    if (found && !found.take.usable) return `Can’t be used: ${found.take.why ?? 'incompatible take'}`;
    if (chosen?.usable === false) return chosen.unusableReason || 'This take can’t be promoted to active';
    return 'Promote Take B to be the active take';
  }

  _defaultComparePairForView(box, view = 'take') {
    const editor = this.host?.editor;
    if (!box || !editor) return null;
    const isBridge = view === 'bridge';
    const panel = editor.takes;
    const list = panel?.list;
    if (!list || list.box !== box.id || !list.found) return null;
    const part = list.found[isBridge ? 'bridge' : 'box'];
    const section = isBridge ? panel.bridgeSection : panel.boxSection;
    if (!part || !section) return null;
    const candidates = resolveSectionCandidates(section, part);
    if (candidates.length < 2) return null;
    const { indexA, indexB } = pickDefaultPair(candidates);
    return {
      box: box.id,
      bridge: isBridge,
      candidates,
      indexA,
      indexB,
      takeA: candidates[indexA],
      takeB: candidates[indexB],
    };
  }

  _compareCandidatesFor(chosen) {
    const editor = this.host?.editor;
    if (!chosen || !editor) return { candidates: [], indexA: 0, indexB: 1 };
    const panel = chosen.patch ? this.patchInspector?.takesPanel : editor.takes;
    const list = panel?.list;
    const listMatches = chosen.patch
      ? list?.box === chosen.box && list?.patch === chosen.patch
      : list?.box === chosen.box;
    const livePart = listMatches
      ? (chosen.patch ? list?.found?.patch : list?.found?.[chosen.bridge ? 'bridge' : 'box'])
      : null;
    const section = chosen.patch
      ? panel?.patchSection
      : (chosen.bridge ? panel?.bridgeSection : panel?.boxSection);
    let candidates = (livePart && section)
      ? resolveSectionCandidates(section, livePart)
      : [];
    if (candidates.length < 2 && Array.isArray(chosen.candidates) && chosen.candidates.length >= 2) {
      candidates = chosen.candidates.map((item) => ({
        ...item,
        url: item.url || (item.video ? this.host.viewUrl(item.video) : ''),
      })).filter((item) => Boolean(item.url));
    }
    if (candidates.length < 2) return { candidates: [], indexA: 0, indexB: 1 };
    const sameVideo = (a, b) => Boolean(
      a && b && a.filename === b.filename && a.subfolder === b.subfolder && a.type === b.type,
    );
    const fileA = chosen.videoA ?? chosen.inUseVideo ?? null;
    let indexA = fileA ? candidates.findIndex((c) => sameVideo(c.video, fileA)) : -1;
    if (indexA < 0 && Number.isInteger(chosen.indexA) && chosen.indexA >= 0 && chosen.indexA < candidates.length) {
      indexA = chosen.indexA;
    }
    if (indexA < 0) indexA = 0;
    let indexB = chosen.video ? candidates.findIndex((c) => sameVideo(c.video, chosen.video)) : -1;
    if (indexB < 0 && Number.isInteger(chosen.indexB) && chosen.indexB >= 0 && chosen.indexB < candidates.length) {
      indexB = chosen.indexB;
    }
    if (indexB < 0) indexB = indexA === 0 ? 1 : 0;
    return { candidates, indexA, indexB };
  }

  _compareLeadInFor(chosen) {
    if (!chosen || !this.host?.editor) return null;
    return resolvePrecedingLeadIn(this.host.editor, {
      kind: chosen.patch ? 'patch' : chosen.bridge ? 'bridge' : 'box',
      boxId: chosen.box,
      patchId: chosen.patch ?? null,
    });
  }

  _compareRangeFor(chosen) {
    const editor = this.host?.editor;
    const rawRange = editor?.activeRange?.();
    if (!rawRange || !chosen || chosen.bridge || chosen.patch) return null;
    const cls = editor.classifyActiveRange?.(rawRange);
    if (cls?.kind !== 'clip') return null;
    const box = editor.state?.boxes?.[cls.boxIndex];
    if (!box || box.id !== chosen.box) return null;
    const startF = boxStart(editor.state, cls.boxIndex);
    const fps = Number(editor.state?.fps) || 24;
    const inFrame = Math.max(0, Math.round(rawRange.inFrame - startF));
    const outFrame = Math.max(inFrame, Math.round(rawRange.outFrame - startF));
    if (!(outFrame > inFrame)) return null;
    return { inFrame, outFrame, fps };
  }

  _notifyCompare(message) {
    const text = String(message ?? '').trim();
    if (!text) return;
    this._lastCompareNotice = text;
    if (this.syncNoticeBanner) this.showSyncNotice?.(text);
  }

  _syncCompareUseButton(chosen = this.chosen) {
    if (!this.comparePlayer || !chosen) return;
    this.comparePlayer.updateSources({
      canUseB: this._canUseComparedTake(chosen),
      useBTitle: this._useComparedTakeTitle(chosen),
    });
  }

  async useComparedTake() {
    const chosen = this.chosen;
    const editor = this.host?.editor;
    if (!chosen || !editor) return false;
    if (this._activePromoteToken != null && this._activePromoteChosen === chosen) return false;
    if (!this._canUseComparedTake(chosen)) {
      this._syncCompareUseButton(chosen);
      this._notifyCompare(this._useComparedTakeTitle(chosen));
      return false;
    }

    let found = this._findComparedTakeRecord(chosen);
    if (!found) {
      const panel = chosen.patch ? this.patchInspector?.takesPanel : editor.takes;
      const canHydrate = chosen.patch
        ? typeof panel?.askPatch === 'function'
        : typeof panel?.ask === 'function';
      if (!panel || !canHydrate) {
        chosen.usable = false;
        chosen.unusableReason = 'Take list is unavailable for this clip';
        this._syncCompareUseButton(chosen);
        this._notifyCompare('Can’t promote Take B: take list is unavailable.');
        return false;
      }

      const token = (this._promoteCompareToken ?? 0) + 1;
      this._promoteCompareToken = token;
      this._activePromoteToken = token;
      this._activePromoteChosen = chosen;
      this.comparePlayer?.setUseBusy?.(true);
      let fetchError = null;
      try {
        if (chosen.patch) await panel.askPatch(chosen.box, chosen.patch, undefined, undefined, {shield: true});
        else await panel.ask(chosen.box, undefined, undefined, {shield: true});
      } catch (err) {
        fetchError = formatUserError(err, 'Could not load takes.');
      } finally {
        if (this._activePromoteToken === token) {
          this._activePromoteToken = null;
          this._activePromoteChosen = null;
          this.comparePlayer?.setUseBusy?.(false);
        }
      }

      if (this.chosen !== chosen
        || this._promoteCompareToken !== token
        || this.view !== 'compare'
        || this.root?.hidden
        || this.host?.editor !== editor) {
        return false;
      }
      if (fetchError) {
        this._syncCompareUseButton(chosen);
        this._notifyCompare(`Couldn’t load takes to promote Take B: ${fetchError}`);
        return false;
      }
      if (editor.readOnly?.length || editor.host?.projectAttached === true
        || editor.stale || editor.status?.ok !== true || editor.status?.unavailable) {
        this._syncCompareUseButton(chosen);
        this._notifyCompare(this._useComparedTakeTitle(chosen));
        return false;
      }

      found = this._findComparedTakeRecord(chosen);
      if (!found) {
        const list = panel.list;
        const listMatches = chosen.patch
          ? list?.box === chosen.box && list?.patch === chosen.patch
          : list?.box === chosen.box;
        const listFailed = !listMatches || list?.found?.ok === false || Boolean(list?.found?.busy);
        if (listFailed) {
          const reason = list?.found?.error
            ? `Couldn’t load take list: ${list.found.error}`
            : 'Take list is still updating — try Use Take B again in a moment.';
          this._syncCompareUseButton(chosen);
          this._notifyCompare(reason);
          return false;
        }
        chosen.usable = false;
        chosen.unusableReason = 'Take B is no longer available on disk';
        this._syncCompareUseButton(chosen);
        this._notifyCompare('Can’t promote Take B: this take is no longer available on disk.');
        return false;
      }
    }

    if (!found.take.usable) {
      const reason = `Can’t be used: ${found.take.why ?? 'incompatible take'}`;
      chosen.usable = false;
      chosen.unusableReason = reason;
      this._syncCompareUseButton(chosen);
      this._notifyCompare(`Can’t promote Take B: ${found.take.why ?? 'incompatible take'}.`);
      return false;
    }

    const {panel, section, take} = found;
    panel.askUse(section, take);
    if (section.confirm) {
      if (!this.chosen?.patch) {
        this.host?.editor?.setTab?.('takes');
        this.setInspectorVisible?.(true);
      }
    }
    return true;
  }

  // Switch enters or exits A/B comparison while keeping the current timestamp and playing state.
  switchTake() {
    const active = this.activePlayer();
    const media = this._mediaOf(active);
    this.resumeAt = media ? {time: media.currentTime || 0, playing: this._isMediaPlaying(media)} : null;
    if (this.view === 'compare') {
      const back = this._compareReturnView === 'chosen' ? 'chosen'
        : this.chosen?.bridge ? 'bridge' : 'take';
      if (back === 'bridge' && this.chosen?.box) this.bridgeBox = this.chosen.box;
      return this.setView(back);
    }
    if (!this.chosen) {
      const box = this.host?.editor?.box?.();
      const pair = box ? this._defaultComparePairForView(box, this.view ?? 'take') : null;
      if (!pair) return;
      const { takeA, takeB, candidates, indexA, indexB, bridge } = pair;
      this.chosen = {
        box: box.id,
        bridge,
        patch: null,
        videoA: takeA.video,
        inUseVideo: takeA.video,
        inUseLabel: `A · ${describeCandidate(takeA)}`,
        video: takeB.video,
        label: describeCandidate(takeB),
        take: takeB.folder ?? null,
        created: takeB.created ?? null,
        seed: takeB.seed ?? null,
        usable: takeB.isActive ? false : (takeB.usable !== false),
        isActiveB: Boolean(takeB.isActive),
        candidates,
        indexA,
        indexB,
      };
    }
    this._compareReturnView = this.view === 'chosen' ? 'chosen' : this.chosen.bridge ? 'bridge' : 'take';
    this.setView('compare');
  }

  _cancelComparePromotion() {
    this._promoteCompareToken = (this._promoteCompareToken ?? 0) + 1;
    this._activePromoteToken = null;
    this._activePromoteChosen = null;
    this.comparePlayer?.setUseBusy?.(false);
  }

  exitCompare() {
    this._cancelComparePromotion();
    if (this.view !== 'compare') return;
    this.switchTake();
  }

  // Before a take's files move, the player lets go of its video, which Windows would otherwise keep from moving.
  _chosenMatchesTake(takeFolder) {
    if (!this.chosen || !takeFolder) return false;
    if (this.chosen.take) return this.chosen.take === takeFolder;
    const subfolder = this.chosen.video?.subfolder ?? '';
    if (subfolder && (subfolder === takeFolder || subfolder.endsWith(`/${takeFolder}`) || takeFolder.endsWith(`/${subfolder}`))) {
      return true;
    }
    const editor = this.host?.editor;
    const list = this.chosen.patch ? this.patchInspector?.takesPanel?.list : editor?.takes?.list;
    const section = this.chosen.patch
      ? list?.found?.patch
      : list?.found?.[this.chosen.bridge ? 'bridge' : 'box'];
    const matched = (section?.takes ?? []).find((item) => item.folder === takeFolder);
    if (!matched?.video || !this.chosen.video) return false;
    return matched.video.filename === this.chosen.video.filename
      && matched.video.subfolder === this.chosen.video.subfolder
      && matched.video.type === this.chosen.video.type;
  }

  _takeChangeAffectsChosen(detail) {
    if (!detail?.action) return true;
    if (!this.chosen) return false;
    const sameOwner = this.chosen.box === detail.boxId
      && Boolean(this.chosen.bridge) === Boolean(detail.bridge)
      && (this.chosen.patch ?? null) === (detail.patchId ?? null);
    if (detail.action === 'delete') {
      if (detail.scope === 'take') return detail.take ? this._chosenMatchesTake(detail.take) : true;
      if (detail.scope === 'other') return sameOwner;
      if (detail.scope === 'unusable' || detail.scope === 'unused') return true;
      if (detail.scope === 'current') return false;
      return true;
    }
    if (detail.action === 'use') return sameOwner;
    if (detail.action === 'clear') return false;
    return true;
  }

  _takeChangeAffectsPlayer(detail) {
    if (!detail?.action) return true;
    const active = this.activePlayer();
    if (!active) return false;
    const mutatesSavedOnly = detail.action === 'delete'
      && ['take', 'other', 'unusable', 'unused'].includes(detail.scope);
    if (active.kind === 'sequence') return !mutatesSavedOnly;
    if (active.kind === 'compare') {
      if (this._takeChangeAffectsChosen(detail)) return true;
      const sameOwner = this.chosen
        && (!detail.boxId || detail.boxId === this.chosen.box)
        && Boolean(this.chosen.bridge) === Boolean(detail.bridge)
        && (this.chosen.patch ?? null) === (detail.patchId ?? null);
      return Boolean(sameOwner && !mutatesSavedOnly);
    }
    const shownView = active.video.dataset?.view || this.view;
    const shownBox = active.video.dataset?.box || null;
    if (shownView === 'full') return !mutatesSavedOnly;
    if (shownView === 'chosen') return this._takeChangeAffectsChosen(detail);
    if (shownView === 'bridge') {
      if (mutatesSavedOnly) return false;
      const targetBox = shownBox || this.bridgeBox;
      return Boolean(detail.bridge) && (!detail.boxId || detail.boxId === targetBox);
    }
    if (shownView === 'take') {
      if (mutatesSavedOnly) return false;
      return !detail.bridge && (!detail.boxId || detail.boxId === shownBox);
    }
    if (shownView === 'candidate') return detail.action === 'use' && Boolean(detail.bridge);
    return true;
  }

  letGo() {
    this.moving = true;
    this.setScreen();
    this.refresh();
  }

  // A take's video taken off the screen stops loading first, so the server lets go of its file and the take can move.
  setScreen(...nodes) {
    this._stopReverseShuttle?.();
    this._clearRegionPlayback?.();
    this._scrubPlaylist = null;
    const prevPlayer = this.sequencePlayer;
    const keepSequence = Boolean(prevPlayer?.root && nodes.length === 1 && nodes[0] === prevPlayer.root);
    if (prevPlayer && !keepSequence) {
      this.sequencePlayer = null;
      if (typeof prevPlayer.destroy === 'function') prevPlayer.destroy();
      else prevPlayer.release?.();
    }
    const prevCompare = this.comparePlayer;
    const keepCompare = Boolean(prevCompare?.root && nodes.length === 1 && nodes[0] === prevCompare.root);
    if (prevCompare && !keepCompare) {
      this.comparePlayer = null;
      if (typeof prevCompare.destroy === 'function') prevCompare.destroy();
      else prevCompare.release?.();
    }
    const prevVideoStage = this.videoStage;
    const keepVideoStage = Boolean(prevVideoStage?.root && nodes.length === 1 && nodes[0] === prevVideoStage.root);
    if (prevVideoStage && !keepVideoStage) {
      this.videoStage = null;
      if (typeof prevVideoStage.destroy === 'function') prevVideoStage.destroy();
      else prevVideoStage.release?.();
    }
    const keptExisting = (keepSequence && this.screen.firstElementChild === prevPlayer.root)
      || (keepCompare && this.screen.firstElementChild === prevCompare.root)
      || (keepVideoStage && this.screen.firstElementChild === prevVideoStage.root);
    if (!keptExisting) {
      this._stageMaskLayoutDirty = true;
      for (const video of this.screen.querySelectorAll('video:not(.h3cx-live)')) {
        video._h3cReverseStepper?.stop?.();
        video.pause();
        video.removeAttribute('src');
        video.load();
      }
      this.screen.replaceChildren(...nodes);
    }
    this.transport?.setAudioMeterAvailable?.(Boolean(keepSequence));
    if (!this.host?.editor?.state?.boxes?.length) this.host?.editor?.setPlayhead?.(null);
    this.syncTransport?.();
  }

  // The Timeline frame `target` (SequencePlayer or <video>) shows: through the full video's clock, or from the start of
  // the take's clip honoring visibleFrames and raw-take trim_in offset; a bridge holds at the cut it plays across.
  timelineFrameOf(target) {
    const editor = this.host?.editor;
    if (!editor || !target) return null;
    const media = (target?.kind === 'sequence' || target?.kind === 'compare') ? target.player
      : target?.kind === 'video' ? target.video : target;
    if (!media) return null;
    if (media === this.sequencePlayer || media?.playlist) {
      const clock = media.playlist?.clock?.length
        ? media.playlist.clock
        : (editor.videoClock ?? (editor.state?.boxes?.length ? videoClock(editor.state, (item, i) => visibleFrames(editor.state, i)) : null));
      return timelineFrame(clock, media.currentTime || 0);
    }
    const time = media.currentTime || 0, view = media.dataset?.view;
    if (view === 'full') {
      const clock = editor.videoClock ?? (editor.state?.boxes?.length ? videoClock(editor.state, (item, i) => visibleFrames(editor.state, i)) : null);
      return timelineFrame(clock, time);
    }
    const index = editor.state.boxes.findIndex((box) => box.id === media.dataset?.box);
    if (index < 0 || !['take', 'chosen', 'compare', 'bridge'].includes(view)) return null;
    const start = boxStart(editor.state, index);
    if (view === 'bridge' || (view === 'compare' && media.dataset?.bridge === '1')) {
      const bridge = editor.state.bridges?.find((item) => item.before === media.dataset?.box);
      if (bridge?.mode === 'edit' && Number.isFinite(bridge.left)) {
        const span = Math.max(0, (Number(bridge.left) || 0) + (Number(bridge.right) || 0));
        const local = Math.max(0, Math.min(span, time * FPS));
        return Math.max(0, (start - bridge.left) + local);
      }
      return start;
    }
    const visible = visibleFrames(editor.state, index);
    const retime = this._clipRetimeFor(editor, index, media.dataset?.stacked === '1');
    return takeTimelineFrame(start, visible, retime.trimIn, time, {
      trimmed: retime.trimmed,
      fps: FPS,
      speed: retime.speed,
      reverse: retime.reverse,
      trimOut: retime.trimOut,
      headHandle: retime.headHandle,
    });
  }

  syncPlayhead(target) {
    const media = (target?.kind === 'sequence' || target?.kind === 'compare') ? target.player
      : target?.kind === 'video' ? target.video : target;
    const node = (media === this.sequencePlayer || media === this.comparePlayer || media?.root)
      ? media.root
      : (this.videoStage?.video === media ? this.videoStage.root : media);
    if (!node || this.screen.firstElementChild !== node) return;
    this.host?.editor.setPlayhead?.(this.timelineFrameOf(media));
    if (!this.host?.editor?.onPlayheadChange) this.syncTransport?.();
    if (this._stageAnnotations?.isOpen?.()) this._stageAnnotations.syncFrame();
    this.syncStageMaskPreview?.();
  }

  _clearStageMaskImageCache() {
    this._stageMaskImageCache?.clear?.();
    this._stageMaskInFlight?.clear?.();
    this._stageMaskPendingRequest = null;
    this._stageMaskLastRenderKey = null;
    this._stageMaskClipSpanCache = null;
    this._stageMaskLayoutDirty = true;
    this._stageMaskLayoutMode = null;
    this._stageMaskLayoutRefEl = null;
    if (this._stageMaskObservedRefEl && this._stageMaskObservedRefEl !== this.stage) {
      this._stageMaskResizeObserver?.unobserve?.(this._stageMaskObservedRefEl);
    }
    this._stageMaskObservedRefEl = null;
    this._stageMaskCacheEpoch = (this._stageMaskCacheEpoch || 0) + 1;
    this._stageMaskLoadTicket = (this._stageMaskLoadTicket || 0) + 1;
  }

  _setStageMaskCache(fileKey, img) {
    const cache = this._stageMaskImageCache;
    if (!cache || !fileKey || !img) return;
    if (cache.has(fileKey)) cache.delete(fileKey);
    cache.set(fileKey, img);
    const maxEntries = 32;
    while (cache.size > maxEntries) {
      const oldestKey = cache.keys().next().value;
      if (oldestKey === undefined) break;
      cache.delete(oldestKey);
    }
  }

  _stageMaskTargetVideo() {
    if (this._isSequenceMounted?.()) {
      return this.sequencePlayer?._activeSlot?.()
        ?? this.sequencePlayer?.root?.querySelector?.('video.h3csp-active')
        ?? null;
    }
    if (this._isCompareMounted?.()) return null;
    const active = this.activeVideo?.();
    if (active) return active;
    const direct = this.screen?.firstElementChild;
    if (direct && String(direct.tagName || '').toLowerCase() === 'video' && !direct.classList?.contains?.('h3cx-live')) {
      return direct;
    }
    const videos = this.screen?.querySelectorAll?.('video') ?? [];
    for (const v of videos) {
      if (!v.classList?.contains?.('h3cx-live') && !v.classList?.contains?.('h3csp-video') && !v.classList?.contains?.('h3ccmp-video')) {
        return v;
      }
    }
    return null;
  }

  _canShowStageMaskPreview() {
    if (
      this.root?.hidden
      || !this.host?.editor
      || this.patchInspector?._maskOpen
      || this.inspectorTarget?.kind !== 'patch'
      || this.moving
      || this.view === 'compare'
      || this.view === 'bridge'
      || this.view === 'candidate'
      || this.isTimelineExpanded?.()
      || this._isCompareMounted?.()
      || this.screen?.querySelector?.('.h3cx-live')
    ) {
      return false;
    }
    if (this.view === 'chosen' && (this.chosen?.bridge || this.chosen?.patch)) {
      return false;
    }
    const viewportOwner = (this._isSequenceMounted?.() && this.sequencePlayer)
      || (this._isCompareMounted?.() && this.comparePlayer)
      || (this._isVideoStageMounted?.() && this.videoStage)
      || null;
    if (viewportOwner) {
      const z = viewportOwner.viewerZoom;
      const px = Number(viewportOwner.panX) || 0;
      const py = Number(viewportOwner.panY) || 0;
      if ((z != null && z !== 'fit') || px !== 0 || py !== 0) {
        return false;
      }
    }
    return true;
  }

  _clearStageMaskPreviewRect() {
    const canvas = this.stageMaskPreview;
    if (!canvas?.style) return;
    canvas.style.left = '';
    canvas.style.top = '';
    canvas.style.right = '';
    canvas.style.bottom = '';
    canvas.style.width = '';
    canvas.style.height = '';
  }

  _observeStageMaskRefEl(refEl) {
    const obs = this._stageMaskResizeObserver;
    const prev = this._stageMaskObservedRefEl ?? null;
    const next = refEl && refEl !== this.stage ? refEl : null;
    if (prev === next) return;
    if (obs && prev) obs.unobserve?.(prev);
    if (obs && next) obs.observe?.(next);
    this._stageMaskObservedRefEl = next;
  }

  _alignStageMaskPreview(stageVideo = null) {
    const canvas = this.stageMaskPreview;
    if (!canvas?.style) return;
    const seqMounted = Boolean(this._isSequenceMounted?.());
    const videoStageMounted = !seqMounted && Boolean(this._isVideoStageMounted?.());
    if (!seqMounted && !videoStageMounted) {
      this._observeStageMaskRefEl(null);
      if (
        !this._stageMaskLayoutDirty
        && this._stageMaskLayoutMode === 'cleared'
        && this._stageMaskLayoutRefEl === null
      ) {
        return;
      }
      this._clearStageMaskPreviewRect();
      this._stageMaskLayoutMode = 'cleared';
      this._stageMaskLayoutRefEl = null;
      this._stageMaskLayoutDirty = false;
      return;
    }
    const modeKey = seqMounted ? 'sequence' : 'videoStage';
    const refEl = seqMounted
      ? (this.sequencePlayer?._stage ?? this.sequencePlayer?.root?.querySelector?.('.h3csp-stage') ?? stageVideo ?? null)
      : (this.videoStage?._stage ?? this.videoStage?.root?.querySelector?.('.h3csv-stage') ?? stageVideo ?? null);
    this._observeStageMaskRefEl(refEl);
    if (
      this._stageMaskResizeObserver
      && !this._stageMaskLayoutDirty
      && this._stageMaskLayoutMode === modeKey
      && this._stageMaskLayoutRefEl === refEl
    ) {
      return;
    }
    const stageRect = this.stage?.getBoundingClientRect?.();
    const refRect = refEl?.getBoundingClientRect?.();
    if (
      stageRect && refRect
      && stageRect.width > 0 && stageRect.height > 0
      && refRect.width > 0 && refRect.height > 0
    ) {
      const borderLeft = Number(this.stage?.clientLeft) || 0;
      const borderTop = Number(this.stage?.clientTop) || 0;
      canvas.style.left = `${refRect.left - stageRect.left - borderLeft}px`;
      canvas.style.top = `${refRect.top - stageRect.top - borderTop}px`;
      canvas.style.right = 'auto';
      canvas.style.bottom = 'auto';
      canvas.style.width = `${refRect.width}px`;
      canvas.style.height = `${refRect.height}px`;
      this._stageMaskLayoutMode = modeKey;
      this._stageMaskLayoutRefEl = refEl;
      this._stageMaskLayoutDirty = false;
    } else {
      this._clearStageMaskPreviewRect();
      this._stageMaskLayoutMode = 'cleared';
      this._stageMaskLayoutRefEl = null;
      this._stageMaskLayoutDirty = true;
    }
  }

  _hideStageMaskPreview() {
    this._stageMaskLoadTicket = (this._stageMaskLoadTicket || 0) + 1;
    this._stageMaskPendingRequest = null;
    this._stageMaskLastRenderKey = null;
    const canvas = this.stageMaskPreview;
    if (!canvas || canvas.hidden) return;
    canvas.hidden = true;
    const ctx2d = typeof canvas.getContext === 'function' ? canvas.getContext('2d') : null;
    ctx2d?.clearRect?.(0, 0, canvas.width || 0, canvas.height || 0);
  }

  _stageMaskRenderKey(fileKey, resolved, dims) {
    const rkf = resolved?.keyframes?.[0] ?? null;
    const tx = Number.isFinite(Number(rkf?.tx)) ? Number(rkf.tx) : 0;
    const ty = Number.isFinite(Number(rkf?.ty)) ? Number(rkf.ty) : 0;
    const sx = Number.isFinite(Number(rkf?.sx)) && Number(rkf.sx) > 0 ? Number(rkf.sx) : 1;
    const sy = Number.isFinite(Number(rkf?.sy)) && Number(rkf.sy) > 0 ? Number(rkf.sy) : 1;
    const rotDeg = Number.isFinite(Number(rkf?.rot_deg)) ? Number(rkf.rot_deg) : 0;
    const invert = resolved?.invert ? 1 : 0;
    return `${fileKey ?? ''}|${dims?.width ?? 0}x${dims?.height ?? 0}|${invert}|${tx},${ty},${sx},${sy},${rotDeg}`;
  }

  _resolveStageMaskClipSpan(editor, boxId) {
    const state = editor?.state ?? null;
    const boxes = state?.boxes ?? [];
    const hasRevision = typeof editor?.editRevision === 'number';
    const stateVersion = hasRevision ? editor.editRevision : null;
    const cached = this._stageMaskClipSpanCache;
    if (
      hasRevision
      && cached
      && cached.editor === editor
      && cached.state === state
      && cached.stateVersion === stateVersion
      && cached.boxId === boxId
    ) {
      return cached;
    }
    const boxIndex = boxes.findIndex((b) => b.id === boxId);
    if (boxIndex < 0) {
      const miss = {
        editor,
        state,
        stateVersion,
        boxId,
        boxIndex: -1,
        box: null,
        clipStart: 0,
        visible: 0,
      };
      this._stageMaskClipSpanCache = hasRevision ? miss : null;
      return miss;
    }
    const box = boxes[boxIndex];
    const clipStart = tracks.startFrame(state, box.id, (item, i) => visibleFrames(state, i));
    const visible = visibleFrames(state, boxIndex);
    const entry = {
      editor,
      state,
      stateVersion,
      boxId,
      boxIndex,
      box,
      clipStart,
      visible,
    };
    this._stageMaskClipSpanCache = hasRevision ? entry : null;
    return entry;
  }

  _stageMaskPreviewDims(stageVideo) {
    const vw = Number(stageVideo?.videoWidth) || 0;
    const vh = Number(stageVideo?.videoHeight) || 0;
    if (vw >= 16 && vh >= 16) return {width: vw, height: vh};
    if (stageVideo && typeof stageVideo.addEventListener === 'function' && !this._stageMaskMetadataVideos?.has(stageVideo)) {
      this._stageMaskMetadataVideos?.add(stageVideo);
      stageVideo.addEventListener('loadedmetadata', () => this.syncStageMaskPreview?.(), {once: true});
    }
    const editor = this.host?.editor;
    const tlSize = this.host?.timelineSize?.() ?? editor?.host?.timelineSize?.() ?? null;
    const tw = Array.isArray(tlSize) ? Number(tlSize[0]) : Number(tlSize?.width ?? editor?.state?.settings?.width);
    const th = Array.isArray(tlSize) ? Number(tlSize[1]) : Number(tlSize?.height ?? editor?.state?.settings?.height);
    if (tw >= 16 && th >= 16) return {width: tw, height: th};
    return {width: 640, height: 360};
  }

  _drawStageMaskPreview(img, resolved, dims, stageVideo = null, fileKey = null) {
    const canvas = this.stageMaskPreview;
    if (!canvas) return;
    this._alignStageMaskPreview(stageVideo);
    const resolvedFile = resolved?.file;
    const keyFile = fileKey ?? (resolvedFile?.filename
      ? `${resolvedFile.type ?? 'output'}:${resolvedFile.subfolder ?? ''}:${resolvedFile.filename}`
      : (img?.src ?? ''));
    const renderKey = this._stageMaskRenderKey(keyFile, resolved, dims);
    if (
      !canvas.hidden
      && this._stageMaskLastRenderKey === renderKey
      && canvas.width === dims.width
      && canvas.height === dims.height
    ) {
      return;
    }
    if (canvas.width !== dims.width) canvas.width = dims.width;
    if (canvas.height !== dims.height) canvas.height = dims.height;
    const ctx2d = typeof canvas.getContext === 'function' ? canvas.getContext('2d') : null;
    if (ctx2d) {
      ctx2d.clearRect?.(0, 0, dims.width, dims.height);
      ctx2d.fillStyle = '#000000';
      ctx2d.fillRect?.(0, 0, dims.width, dims.height);
      const rkf = resolved?.keyframes?.[0] ?? null;
      drawMaskWithAffineTransform(ctx2d, img, dims.width, dims.height, rkf, {
        invert: Boolean(resolved?.invert),
      });
    }
    canvas.hidden = false;
    this._stageMaskLastRenderKey = renderKey;
  }

  syncStageMaskPreview() {
    if (this._hasActiveStageOverlay()) {
      this._resetActiveViewerZoom?.({ emit: false });
    }
    if (this.patchInspector?._maskOpen) {
      this.patchInspector._alignMaskCanvasWrap?.();
    }
    const canvas = this.stageMaskPreview;
    if (!canvas) return;
    if (!this._canShowStageMaskPreview()) {
      this._hideStageMaskPreview();
      return;
    }
    const editor = this.host.editor;
    const {boxId, patchId} = this.inspectorTarget;
    const span = this._resolveStageMaskClipSpan(editor, boxId);
    if (span.boxIndex < 0 || !span.box) {
      this._hideStageMaskPreview();
      return;
    }
    const box = span.box;
    const patch = (box.patches ?? []).find((p) => p.id === patchId) ?? null;
    if (
      !patch
      || (patch.kind !== 'ai_chunk' && patch.kind !== 'keyframe_chunk')
      || !patch.spatial_mask?.file?.filename
    ) {
      this._hideStageMaskPreview();
      return;
    }
    const stageVideo = this._stageMaskTargetVideo();
    if (!stageVideo) {
      this._hideStageMaskPreview();
      return;
    }
    const seqMounted = Boolean(this._isSequenceMounted?.());
    const videoView = seqMounted ? 'full' : (stageVideo.dataset?.view ?? this.view ?? 'take');
    if (videoView === 'compare' || videoView === 'bridge' || videoView === 'candidate') {
      this._hideStageMaskPreview();
      return;
    }
    if (videoView === 'chosen' && (this.chosen?.bridge || this.chosen?.patch)) {
      this._hideStageMaskPreview();
      return;
    }
    if ((videoView === 'take' || videoView === 'chosen') && stageVideo.dataset?.box !== boxId) {
      this._hideStageMaskPreview();
      return;
    }
    const isUnstackedRawTake = !seqMounted
      && (videoView === 'take' || videoView === 'chosen')
      && stageVideo.dataset?.box === boxId
      && stageVideo.dataset?.stacked !== '1';
    let localFrame;
    if (isUnstackedRawTake) {
      localFrame = this.activeVideo?.()
        ? this.clipLocalFrameFor(boxId)
        : Math.max(0, Math.round((Number(stageVideo.currentTime) || 0) * FPS));
    } else {
      const globalFrame = this.currentPlayheadFrame();
      const {clipStart, visible} = span;
      if (
        !Number.isFinite(globalFrame)
        || globalFrame < clipStart
        || globalFrame >= clipStart + visible
        || (videoView === 'full' && !tracks.isClipVisibleAtFrame(editor.state, boxId, globalFrame, (_item, i) => visibleFrames(editor.state, i)))
      ) {
        this._hideStageMaskPreview();
        return;
      }
      localFrame = timelineOffsetToSourceFrame(editor.state, span.boxIndex, globalFrame - clipStart, { inclusive: true });
    }
    if (!Number.isFinite(localFrame) || localFrame < patch.in_frame || localFrame >= patch.out_frame) {
      this._hideStageMaskPreview();
      return;
    }
    const resolved = resolveSpatialMaskAtFrame(patch.spatial_mask, localFrame);
    const file = resolved?.file;
    if (!file?.filename) {
      this._hideStageMaskPreview();
      return;
    }
    const dims = this._stageMaskPreviewDims(stageVideo);
    const fileKey = `${file.type ?? 'output'}:${file.subfolder ?? ''}:${file.filename}`;
    const cached = this._stageMaskImageCache?.get(fileKey);
    if (cached) {
      if (this._stageMaskPendingRequest) {
        this._stageMaskLoadTicket = (this._stageMaskLoadTicket || 0) + 1;
        this._stageMaskPendingRequest = null;
      }
      this._stageMaskImageCache.delete(fileKey);
      this._stageMaskImageCache.set(fileKey, cached);
      this._drawStageMaskPreview(cached, resolved, dims, stageVideo, fileKey);
      return;
    }
    if (!this._stageMaskInFlight) this._stageMaskInFlight = new Map();
    if (this._stageMaskInFlight.has(fileKey)) {
      const prevPending = this._stageMaskPendingRequest;
      const ticket = prevPending && prevPending.fileKey === fileKey
        ? prevPending.ticket
        : ++this._stageMaskLoadTicket;
      this._stageMaskPendingRequest = {fileKey, ticket, boxId, resolved};
      return;
    }
    const url = editor.host?.viewUrl?.(file)
      ?? this.host?.viewUrl?.(file)
      ?? `/view?filename=${encodeURIComponent(file.filename)}&type=${encodeURIComponent(file.type ?? 'output')}${file.subfolder ? `&subfolder=${encodeURIComponent(file.subfolder)}` : ''}`;
    if (!url || typeof globalThis.Image !== 'function') {
      this._hideStageMaskPreview();
      return;
    }
    const cacheEpoch = this._stageMaskCacheEpoch || 0;
    const ticket = ++this._stageMaskLoadTicket;
    this._stageMaskPendingRequest = {fileKey, ticket, boxId, resolved};
    const img = new globalThis.Image();
    img.crossOrigin = 'anonymous';
    this._stageMaskInFlight.set(fileKey, img);
    img.onload = () => {
      if (this._stageMaskInFlight?.get(fileKey) === img) {
        this._stageMaskInFlight.delete(fileKey);
      }
      if (cacheEpoch !== (this._stageMaskCacheEpoch || 0)) return;
      const pending = this._stageMaskPendingRequest;
      if (!pending || pending.fileKey !== fileKey || pending.ticket !== this._stageMaskLoadTicket) return;
      this._stageMaskPendingRequest = null;
      this._setStageMaskCache(fileKey, img);
      if (!this._canShowStageMaskPreview()) {
        this._hideStageMaskPreview();
        return;
      }
      const liveVideo = this._stageMaskTargetVideo();
      if (!liveVideo) {
        this._hideStageMaskPreview();
        return;
      }
      const liveSeq = Boolean(this._isSequenceMounted?.());
      const liveView = liveSeq ? 'full' : (liveVideo.dataset?.view ?? this.view ?? 'take');
      if (
        liveView === 'compare' || liveView === 'bridge' || liveView === 'candidate'
        || (liveView === 'chosen' && (this.chosen?.bridge || this.chosen?.patch))
        || ((liveView === 'take' || liveView === 'chosen') && liveVideo.dataset?.box !== pending.boxId)
      ) {
        this._hideStageMaskPreview();
        return;
      }
      this._drawStageMaskPreview(img, pending.resolved, this._stageMaskPreviewDims(liveVideo), liveVideo, fileKey);
    };
    const onFail = () => {
      if (this._stageMaskInFlight?.get(fileKey) === img) {
        this._stageMaskInFlight.delete(fileKey);
      }
      if (cacheEpoch !== (this._stageMaskCacheEpoch || 0)) return;
      const pending = this._stageMaskPendingRequest;
      if (!pending || pending.fileKey !== fileKey || pending.ticket !== this._stageMaskLoadTicket) return;
      this._stageMaskPendingRequest = null;
      this._hideStageMaskPreview();
    };
    img.onerror = onFail;
    img.onabort = onFail;
    try {
      img.src = url;
    } catch {
      onFail();
    }
  }

  // The ruler moved the playhead to Timeline `frame`: the selected clip's take seeks there while the moment is inside
  // that clip's visible span; otherwise the video so far (or the full video) plays from there, or from its end.
  seekTimeline(frame, options = {}) {
    const scrubbing = Boolean(options?.scrubbing);
    const cachedScrubPlaylist = !scrubbing ? this._scrubPlaylist : null;
    if (!scrubbing) this._scrubPlaylist = null;
    const editor = this.host?.editor;
    if (!editor || !Number.isFinite(frame)) return;
    if (this.isTimelineExpanded?.()) {
      editor.setPlayhead(Math.max(0, Math.round(frame)));
      this.syncTransport?.();
      return;
    }
    const active = this.activePlayer();
    if (active?.kind === 'compare' && active.player?.dataset?.bridge !== '1') {
      const player = active.player;
      const index = editor.state.boxes.findIndex((box) => box.id === player.dataset?.box);
      if (index >= 0) {
        const start = boxStart(editor.state, index);
        const visible = visibleFrames(editor.state, index);
        const retime = this._clipRetimeFor(editor, index, player.dataset?.stacked === '1');
        const at = takeVideoSeconds(start, visible, retime.trimIn, frame, {
          trimmed: retime.trimmed,
          fps: FPS,
          speed: retime.speed,
          reverse: retime.reverse,
          trimOut: retime.trimOut,
          headHandle: retime.headHandle,
        });
        if (at != null) {
          player.seek(at);
          this.syncPlayhead(player);
          return;
        }
      }
    }
    if (active?.kind === 'video' && ['take', 'chosen'].includes(active.video.dataset.view)) {
      const shown = active.video;
      const index = editor.state.boxes.findIndex((box) => box.id === shown.dataset.box);
      if (index >= 0) {
        const start = boxStart(editor.state, index);
        const visible = visibleFrames(editor.state, index);
        const retime = this._clipRetimeFor(editor, index, shown.dataset.stacked === '1');
        const at = takeVideoSeconds(start, visible, retime.trimIn, frame, {
          trimmed: retime.trimmed,
          fps: FPS,
          speed: retime.speed,
          reverse: retime.reverse,
          trimOut: retime.trimOut,
          headHandle: retime.headHandle,
        });
        if (at != null) {
          shown.currentTime = at;
          if (shown._h3cReverseStepper?.isRunning?.()) shown._h3cReverseStepper.reanchor(at);
          this.syncPlayhead(shown);
          return;
        }
      }
    }
    const fullUrl = editor.fullLink?.hidden ? null : editor.fullLink?.getAttribute?.('href');
    const exportState = videoExport(editor.status);
    const hasCurrentMp4 = Boolean(fullUrl && exportState?.ready !== false);
    let playlist = null;
    if (!hasCurrentMp4) {
      if (active?.kind === 'sequence' && active.player?.playlist) {
        playlist = active.player.playlist;
      } else if (scrubbing) {
        if (!this._scrubPlaylist) this._scrubPlaylist = this.currentSequencePlaylist();
        playlist = this._scrubPlaylist;
      } else if (cachedScrubPlaylist) {
        playlist = cachedScrubPlaylist;
      } else {
        playlist = this.currentSequencePlaylist();
      }
    }
    const hasSequence = Boolean(playlist?.segments?.length);
    if (!fullUrl && !hasSequence) {
      editor.setPlayhead(frame);
      this.syncTransport?.();
      return;
    }
    const clock = hasCurrentMp4 || (!hasSequence && fullUrl)
      ? (editor.videoClock ?? (editor.state?.boxes?.length ? videoClock(editor.state, (item, i) => visibleFrames(editor.state, i)) : null))
      : (playlist.clock?.length ? playlist.clock : (editor.state?.boxes?.length ? videoClock(editor.state, (item, i) => visibleFrames(editor.state, i)) : null));
    let seconds = videoSeconds(clock, frame);
    if (seconds == null) {
      const last = clock?.[clock.length - 1];
      seconds = last ? Math.max(0, last[0] + last[1] - 1) / FPS : 0;
    }
    const alreadyFull = active?.kind === 'sequence' || (active?.kind === 'video' && active.video.dataset.view === 'full');
    if (!alreadyFull) this.setView('full');
    const current = this.activePlayer();
    if (current?.kind === 'sequence') {
      current.player.seek(seconds, {scrubbing, audition: true});
      this.syncPlayhead(current.player);
    } else if (current?.kind === 'video' && current.video.dataset.view === 'full') {
      current.video.currentTime = seconds;
      this.syncPlayhead(current.video);
    }
  }

  togglePins() {
    const {editor} = this.host;
    const box = editor.box();
    this.pinMenu.hidden = !this.pinMenu.hidden;
    this.pinButton?.setAttribute?.('aria-expanded', String(!this.pinMenu.hidden));
    if (this.pinMenu.hidden) return;
    this.pinMenu.dataset.box = box.id;
    this.pinMenu.replaceChildren(...editor.cast.pinTargets(editor.selected).map(({id, name}) =>
      button(name, `Pin this moment for ${name}`, () => this.pinFor(id, box.id))));
  }

  // The pin's frame is the paused time of the take, which holds only the box's own frames.
  async pinFor(entityId, boxId) {
    const {editor} = this.host;
    const video = this.activeVideo();
    this.pinMenu.hidden = true;
    this.pinButton?.setAttribute?.('aria-expanded', 'false');
    await editor.cast.pin(entityId, boxId, video?.currentTime ?? 0);
    [this.pinNoteBox, this.pinNote.textContent] = [boxId, editor.cast.note];
    this.refresh();
  }

  showSequence(playlist, {autoPlay = false, region = null} = {}) {
    const resume = this.resumeAt;
    this.resumeAt = null;
    let player = this._isSequenceMounted() ? this.sequencePlayer : null;
    const mountedFresh = !player;
    if (player) {
      player.playbackResolution = this.getPlaybackResolution();
      player.audioScrubbing = this.getAudioScrubbing();
      player.updatePlaylist(playlist);
      if (this._hasActiveStageOverlay()) player.resetViewerZoom?.({emit: false});
    } else {
      const editor = this.host?.editor;
      const tlSize = this.host?.timelineSize?.() ?? editor?.host?.timelineSize?.() ?? null;
      const width = Array.isArray(tlSize) ? tlSize[0] : tlSize?.width;
      const height = Array.isArray(tlSize) ? tlSize[1] : tlSize?.height;
      player = new SequencePlayer(playlist, {
        width,
        height,
        loop: this.effectiveLoopPlayback('full'),
        audioScrubbing: this.getAudioScrubbing(),
        playbackRate: this._effectivePlaybackRate(),
        playbackResolution: this.getPlaybackResolution(),
        onPlaybackResolutionChange: (resolution) => {
          this.setPlaybackResolution(resolution);
        },
        ...this._viewerViewportOptions(),
        onTimeUpdate: () => {
          if (!player._region && this._clearRegionPlayback) this._clearRegionPlayback();
          this.syncPlayhead(player);
        },
        onAudioLevel: (level) => {
          this.transport?.updateAudioLevel?.(level);
        },
        onPlayStateChange: (playing) => {
          if (!playing) {
            const wasShuttle = (this.shuttleSpeed ?? 0) > 1;
            if ((this.shuttleSpeed ?? 0) > 0) this.shuttleSpeed = 0;
            if (wasShuttle) player.playbackRate = this._effectivePlaybackRate();
            if (!player._region && this._clearRegionPlayback) this._clearRegionPlayback();
          }
          this.syncTransport?.();
        },
        onEnded: () => {
          this._stopReverseShuttle?.();
          this.shuttleSpeed = 0;
          player.playbackRate = this._effectivePlaybackRate();
          this.syncTransport?.();
        },
      });
      if (this.sequencePlayer && this.sequencePlayer !== player) {
        const prev = this.sequencePlayer;
        this.sequencePlayer = null;
        if (typeof prev.destroy === 'function') prev.destroy();
        else prev.release?.();
      }
      this.sequencePlayer = player;
      const syncReady = () => this.syncTransport?.();
      for (const slot of player._slots ?? []) {
        for (const type of ['loadeddata', 'canplay', 'emptied']) slot?.addEventListener?.(type, syncReady);
      }
      this.setScreen(player.root);
    }
    this.syncVideoLoop(player);
    if (region) {
      this.playRegion(region);
    } else if (resume) {
      player.seek(resume.time);
      if (resume.playing || autoPlay) player.play();
    } else if (autoPlay) {
      player.play();
    }
    if (mountedFresh || resume) this.syncPlayhead(player);
    return player;
  }

  showCompare(srcA, srcB, {chosen = null, boxId = '', stacked = false, canUseB = true, useBTitle = ''} = {}) {
    const resume = this.resumeAt;
    this.resumeAt = null;
    const { candidates, indexA, indexB } = this._compareCandidatesFor(chosen);
    const leadIn = this._compareLeadInFor(chosen);
    const range = this._compareRangeFor(chosen);
    const labelA = chosen?.inUseLabel || 'A · Active';
    const labelB = chosen ? `B · ${this.chosenLabel(chosen)}` : 'B · Saved';
    const dataset = {
      view: 'compare',
      box: boxId,
      bridge: chosen?.bridge ? '1' : '',
      patch: chosen?.patch ? String(chosen.patch) : '',
      stacked: stacked ? '1' : '',
    };
    const handleCandidatesChange = ({ indexA: nextA, indexB: nextB, takeA, takeB }) => {
      if (!this.chosen || !takeA || !takeB) return;
      this.chosen = {
        ...this.chosen,
        videoA: takeA.video ?? this.chosen.videoA,
        inUseLabel: `A · ${describeCandidate(takeA)}`,
        video: takeB.video ?? this.chosen.video,
        label: describeCandidate(takeB),
        take: takeB.folder ?? null,
        created: takeB.created ?? null,
        seed: takeB.seed ?? null,
        usable: takeB.isActive ? false : (takeB.usable !== false),
        unusableReason: takeB.why ? `Can’t be used: ${takeB.why}` : '',
        isActiveB: Boolean(takeB.isActive),
        indexA: nextA,
        indexB: nextB,
      };
      this._syncCompareUseButton(this.chosen);
    };
    let player = this.comparePlayer;
    let mountedFresh = false;
    let sameClip = false;
    if (!player || this.screen.firstElementChild !== player.root) {
      player = new ComparePlayer({
        srcA,
        srcB,
        labelA,
        labelB,
        layout: this._compareLayout ?? 'wipe',
        wipe: this._compareWipe ?? 50,
        audioSource: this._compareAudio ?? 'a',
        swapped: Boolean(this._compareSwapped),
        candidates,
        indexA,
        indexB,
        leadIn,
        leadInEnabled: Boolean(this._compareLeadIn),
        range,
        canUseB,
        useBTitle,
        dataset,
        ...this._viewerViewportOptions(),
        shortcutPrefs: this.getShortcutPrefs(),
        onTimeChange: () => this.syncPlayhead(player),
        onStateChange: () => {
          if (!player.paused && (this.shuttleSpeed ?? 0) < 0) {
            this._stopReverseShuttle?.();
          }
          const wasShuttle = (this.shuttleSpeed ?? 0) > 0;
          if (player.paused && wasShuttle) {
            this.shuttleSpeed = 0;
            player.playbackRate = this._effectivePlaybackRate();
          }
          this.syncTransport?.();
        },
        onStep: () => {
          if ((this.shuttleSpeed ?? 0) < 0) {
            this._stopReverseShuttle?.();
            this.syncTransport?.();
          }
        },
        onUseTakeB: () => this.useComparedTake(),
        onExit: () => this.exitCompare(),
        onLayoutChange: (layout) => { this._compareLayout = layout; },
        onAudioChange: (audio) => { this._compareAudio = audio; },
        onSwapChange: (swapped) => { this._compareSwapped = swapped; },
        onWipeChange: (wipe) => { this._compareWipe = wipe; },
        onLeadInChange: (enabled) => { this._compareLeadIn = Boolean(enabled); },
        onCandidatesChange: handleCandidatesChange,
      });
      this.comparePlayer = player;
      const syncReady = () => this.syncTransport?.();
      for (const media of [player.videoA, player.videoB]) {
        for (const type of ['loadeddata', 'canplay', 'emptied']) media?.addEventListener?.(type, syncReady);
      }
      this.setScreen(player.root);
      mountedFresh = true;
    } else {
      player.setShortcutPrefs?.(this.getShortcutPrefs());
      sameClip = (player.dataset?.box ?? '') === (dataset.box ?? '')
        && (player.dataset?.bridge ?? '') === (dataset.bridge ?? '')
        && (player.dataset?.patch ?? '') === (dataset.patch ?? '');
      player.updateSources({
        srcA,
        srcB,
        labelA,
        labelB,
        candidates,
        indexA,
        indexB,
        leadIn,
        range,
        canUseB,
        useBTitle,
        dataset,
        preserveTime: sameClip,
      });
      if (this._hasActiveStageOverlay?.()) player.resetViewerZoom?.({ emit: false });
    }
    if (this.badge) {
      setText(this.badge, '');
      this.badge.hidden = true;
    }
    this.syncVideoLoop(player);
    const preservingForwardShuttle = !mountedFresh && !player.paused && (this.shuttleSpeed ?? 0) >= 1;
    if (!preservingForwardShuttle) {
      const hadShuttle = (this.shuttleSpeed ?? 0) !== 0;
      if (mountedFresh && (this.shuttleSpeed ?? 0) < 0) this._stopReverseShuttle?.();
      const resetShuttle = (mountedFresh && hadShuttle) || (this.shuttleSpeed ?? 0) > 0;
      if (resetShuttle) this.shuttleSpeed = 0;
      player.playbackRate = this._effectivePlaybackRate();
      if (resetShuttle) this.syncTransport?.();
    }
    if (resume) {
      player.seek(Number.isFinite(resume.time) ? resume.time : 0);
      if (resume.playing) player.play();
    }
    if (mountedFresh || resume || !sameClip) this.syncPlayhead(player);
    return player;
  }

  // `shown` is {view, box}: what the video is, for the playhead.
  showVideo(src, shown = {}) {
    const resume = this.resumeAt;
    this.resumeAt = null;
    const applyResume = (target, targetResume) => {
      if (!targetResume) return;
      const rawTime = Number.isFinite(targetResume.time) ? Math.max(0, targetResume.time) : 0;
      const seekAndPlay = () => {
        if (!this._isVideoMounted(target)) return;
        const duration = Number.isFinite(target.duration) && target.duration >= 0 ? target.duration : null;
        target.currentTime = duration != null ? Math.min(rawTime, duration) : rawTime;
        this.syncPlayhead(target);
        if (targetResume.playing) {
          if (target._h3cReverseStepper) {
            this._startReverseStepper(target, target.currentTime);
            this.syncTransport?.();
          } else {
            target.autoplay = true;
            target.play?.()?.catch?.(() => {});
          }
        }
      };
      if ((target.readyState ?? 0) >= 1 || target.readyState === undefined) {
        seekAndPlay();
      } else {
        target.addEventListener('loadedmetadata', seekAndPlay, {once: true});
      }
    };
    const applyVideoRetime = (target) => {
      const retime = this._videoRetimeFor(target);
      const effRate = clampPlaybackRate(this._effectivePlaybackRate() * retime.speed);
      target._h3cClipSpeed = retime.speed;
      target.defaultPlaybackRate = effRate;
      target.playbackRate = effRate;
      applyVideoPitchPreserve(target, retime.pitchPreserve);
      if (retime.reverse) {
        const startSec = retime.trimIn / FPS;
        const endSec = Number.isFinite(retime.trimOut) ? retime.trimOut / FPS : null;
        const stepperCfg = {
          startSec,
          endSec,
          getRate: () => {
            const transport = (this.shuttleSpeed ?? 0) > 1 ? this.shuttleSpeed : this._effectivePlaybackRate();
            return this._videoPlaybackRate(target, transport);
          },
          fps: FPS,
          loop: () => Boolean(target.loop),
          isActive: () => this._isVideoMounted(target)
            && target.isConnected !== false
            && !this.isTimelineExpanded?.(),
          onFrame: () => this.syncPlayhead(target),
          onEnded: () => {
            this.shuttleSpeed = 0;
            this.syncTransport?.();
          },
        };
        if (target._h3cReverseStepper) target._h3cReverseStepper.updateConfig(stepperCfg);
        else target._h3cReverseStepper = createReverseVideoStepper(target, stepperCfg);
      } else if (target._h3cReverseStepper) {
        target._h3cReverseStepper.stop();
        target._h3cReverseStepper = null;
      }
    };
    const existingStage = this._isVideoStageMounted() ? this.videoStage : null;
    const currentVideo = existingStage?.video ?? null;
    if (currentVideo && currentVideo.getAttribute('src') === src) {
      if (currentVideo.dataset.view !== (shown.view ?? '') || currentVideo.dataset.box !== (shown.box ?? '')
        || (currentVideo.dataset.stacked ?? '') !== (shown.stacked ?? '')) {
        Object.assign(currentVideo.dataset, {view: shown.view ?? '', box: shown.box ?? '', stacked: shown.stacked ?? ''});
        Object.assign(existingStage.root.dataset, {view: shown.view ?? '', box: shown.box ?? '', stacked: shown.stacked ?? ''});
        this.syncPlayhead(currentVideo);
      }
      if (this._hasActiveStageOverlay?.()) existingStage.resetViewerZoom?.({emit: false});
      const hadReverseStepper = Boolean(currentVideo._h3cReverseStepper);
      const wasPlayingForward = !currentVideo.paused && !hadReverseStepper;
      applyVideoRetime(currentVideo);
      this.syncVideoLoop(currentVideo);
      if (!resume && wasPlayingForward && currentVideo._h3cReverseStepper) {
        this._startReverseStepper(currentVideo, currentVideo.currentTime);
        this.syncTransport?.();
      }
      applyResume(currentVideo, resume);
      return;
    }
    const video = el('video');
    video.controls = true;
    video.preload = 'metadata';
    video.src = src;
    Object.assign(video.dataset, {view: shown.view ?? '', box: shown.box ?? '', stacked: shown.stacked ?? ''});
    applyVideoRetime(video);
    this.syncVideoLoop(video);
    // The playhead follows the video: on each frame while it plays, and whenever it seeks.
    const clampStackedHandleBounds = (forceStart = false) => {
      if (this._clearRegionPlayback) return;
      const r = this._videoRetimeFor(video);
      if (!r.box || !r.trimmed || (r.headHandle <= 0 && r.tailHandle <= 0)) return;
      const minSec = r.headHandle / FPS;
      const maxSec = (r.headHandle + r.visible) / FPS;
      const cur = Number(video.currentTime) || 0;
      if ((!video.paused || forceStart) && cur < minSec - 1e-3) {
        try { video.currentTime = minSec; } catch { /* ignore */ }
      } else if (!video.paused && cur >= maxSec - 0.01) {
        const shouldLoop = this.effectiveLoopPlayback(video.dataset?.view || this.view || 'take');
        if (shouldLoop) {
          try { video.currentTime = minSec; } catch { /* ignore */ }
          video.play?.()?.catch?.(() => {});
        } else {
          video.pause();
          try { video.currentTime = maxSec; } catch { /* ignore */ }
        }
      }
    };
    const sync = () => {
      clampStackedHandleBounds(false);
      this.syncPlayhead(video);
    };
    video.addEventListener('loadedmetadata', () => {
      if (!resume) clampStackedHandleBounds(true);
      this.syncPlayhead(video);
    });
    for (const type of ['timeupdate', 'seeking', 'seeked']) video.addEventListener(type, sync);
    const syncReady = () => this.syncTransport?.();
    for (const type of ['loadeddata', 'canplay', 'emptied']) video.addEventListener(type, syncReady);
    video.addEventListener('pause', () => {
      if ((video._h3cIgnoreReversePause ?? 0) > 0) {
        video._h3cIgnoreReversePause -= 1;
        return;
      }
      video._h3cReverseStepper?.stop?.();
      const wasShuttle = (this.shuttleSpeed ?? 0) > 1;
      if ((this.shuttleSpeed ?? 0) > 0) this.shuttleSpeed = 0;
      if (wasShuttle) video.playbackRate = this._videoPlaybackRate(video);
      this.syncTransport?.();
    });
    video.addEventListener('ended', () => {
      if (!this._clearRegionPlayback) {
        const r = this._videoRetimeFor(video);
        if (r.box && r.trimmed && (r.headHandle > 0 || r.tailHandle > 0)) {
          const shouldLoop = this.effectiveLoopPlayback(video.dataset?.view || this.view || 'take');
          if (shouldLoop) {
            const minSec = r.headHandle / FPS;
            try { video.currentTime = minSec; } catch { /* ignore */ }
            video.play?.()?.catch?.(() => {});
            this.syncPlayhead(video);
            return;
          }
        }
      }
      video._h3cReverseStepper?.stop?.();
      this._stopReverseShuttle?.();
      this.shuttleSpeed = 0;
      video.playbackRate = this._videoPlaybackRate(video);
      this.syncTransport?.();
    });
    video.addEventListener('ratechange', () => this.syncTransport?.());
    video.addEventListener('play', () => {
      const firstBoxId = this.host?.editor?.state?.boxes?.[0]?.id ?? null;
      if (firstBoxId && (!video.dataset?.box || video.dataset.box === firstBoxId)) {
        this._recordChecklistClip1Played();
      }
      if (video._h3cReverseStepper) {
        this._startReverseStepper(video);
        this.syncTransport?.();
        return;
      }
      if (!this._clearRegionPlayback) {
        const r = this._videoRetimeFor(video);
        if (r.box && r.trimmed && (r.headHandle > 0 || r.tailHandle > 0)) {
          const minSec = r.headHandle / FPS;
          const maxSec = (r.headHandle + r.visible) / FPS;
          const cur = Number(video.currentTime) || 0;
          if (cur < minSec - 1e-3 || cur >= maxSec - 0.01) {
            try { video.currentTime = minSec; } catch { /* ignore */ }
          }
        }
      }
      this.syncTransport?.();
      const tick = () => {
        if (video.paused || !video.isConnected) return;
        sync();
        requestAnimationFrame(tick);
      };
      requestAnimationFrame(tick);
    });
    const editor = this.host?.editor;
    const tlSize = this.host?.timelineSize?.() ?? editor?.host?.timelineSize?.() ?? null;
    const width = Array.isArray(tlSize) ? tlSize[0] : tlSize?.width;
    const height = Array.isArray(tlSize) ? tlSize[1] : tlSize?.height;
    const stage = new SingleClipStage(video, {
      width,
      height,
      ...this._viewerViewportOptions(),
    });
    Object.assign(stage.root.dataset, {view: shown.view ?? '', box: shown.box ?? '', stacked: shown.stacked ?? ''});
    if (this.videoStage && this.videoStage !== stage) {
      const prev = this.videoStage;
      this.videoStage = null;
      prev.destroy?.();
    }
    this.videoStage = stage;
    this.setScreen(stage.root);
    applyResume(video, resume);
    if (!resume && (video.readyState ?? 0) >= 1) clampStackedHandleBounds(true);
    sync();
  }

  showMessage(text) {
    const current = this.screen.firstElementChild;
    if (current?.matches('.h3cx-message') && current.textContent === text) return;
    this.setScreen(el('span', 'h3cx-message', text));
  }

  showLive(preview) {
    const moving = preview.mime === 'video/mp4';
    if (preview.source === 'kj') this.dropObjectUrl();
    const src = preview.source === 'kj' ? `data:${preview.mime};base64,${preview.data}` : this.objectUrl(preview.blob);
    let node = this.screen.firstElementChild;
    if (!node?.matches(moving ? 'video.h3cx-live' : 'img.h3cx-live')) {
      node = el(moving ? 'video' : 'img', 'h3cx-live');
      if (moving) Object.assign(node, {autoplay: true, loop: true, muted: true, playsInline: true});
      else node.alt = 'Live preview';
      this.setScreen(node);
    }
    if (node.getAttribute('src') !== src) node.src = src;
  }

  endLive() {
    if (this.screen.querySelector('.h3cx-live')) this.setScreen();
    this.dropObjectUrl();
  }

  objectUrl(blob) {
    if (this.blob !== blob) {
      this.dropObjectUrl();
      this.blob = blob;
      this.blobSrc = URL.createObjectURL(blob);
    }
    return this.blobSrc;
  }

  dropObjectUrl() {
    if (this.blobSrc) URL.revokeObjectURL(this.blobSrc);
    this.blob = null;
    this.blobSrc = null;
  }

  _liveObjectUrl(blob) {
    if (this._liveBlob !== blob) {
      this._dropLiveObjectUrl();
      this._liveBlob = blob;
      this._liveBlobSrc = URL.createObjectURL(blob);
    }
    return this._liveBlobSrc;
  }

  _dropLiveObjectUrl() {
    if (this._liveBlobSrc) URL.revokeObjectURL(this._liveBlobSrc);
    this._liveBlob = null;
    this._liveBlobSrc = null;
  }
}

let instance = null;

export function studio() {
  instance ??= new Studio();
  return instance;
}
