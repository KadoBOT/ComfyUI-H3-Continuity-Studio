import {ReferenceClient,applyReferenceApproval,applyReferenceApprovals,requiredAssets,preparationOf} from './h3c_reference_preparation.mjs?v=854ef7e39255';
// Mounts the H3 Timeline face on H3C_Timeline nodes, edits the Timeline in the Studio, and keeps its status in sync
// with the server. Browsers may cache the .mjs helpers, so their ?v= tags come from node tools/module_versions.mjs --write.
import { freshProject } from './h3c_new_project.mjs?v=7a5ed7a25aa5';
import { app } from '../../scripts/app.js';
import {syncImageOutputs,compileImageOutputs} from './h3c_timeline_images.mjs?v=0d95db29c2d2';
import { api } from '../../scripts/api.js';
import {
  ProjectStoreClient,
  bindPersistenceUnloadGuard,
  formatPersistenceError,
  isProjectNotFoundError,
} from './h3c_project_store.mjs?v=1973821578f8';
import { generateProjectId, bindProjectState, switchTimelineProject, createTimelineProject, shouldSyncProjectEvent, syncExternalProjectUpdate, sameExternalProjectState, canonicalJson, createExternalSyncNotifier, isBlankProjectDraft, isMatchableWorkflowSequence, handleCurrentProjectRemoved, resolveUnboundWorkflowProject, flushActiveEdits, resetEditorForProject, resetHostProjectClients, abortHostStoryJobs } from './h3c_project_switch.mjs?v=8ccc0cb01d7c';
import { StoryClient } from './h3c_story_client.mjs?v=db42e5830af3';
import {setText} from './h3c_dom.mjs?v=59dbfd6fe908';
import { freezeContinuityWeights } from './h3c_continuity_weights.mjs?v=b02ef5521e06';
import { showOwnElement } from './h3c_dom_widget.mjs?v=961e6d7f3bb7';
import { WATCH_EVENTS, captureWatchStepTiming, classifyRenderFailure, estimateRemainingMs, formatDuration, idleWatch, progressText, stageLabel, statusRetryDelay, watchEvent, watchForPrompt, watchStatus } from './h3c_render_watch.mjs?v=d0f0d995ed54';
import { fetchVramEstimate, releaseLocalLlm } from './h3c_vram_meter.mjs?v=dd3436718268';
import {
  batchProgressText,
  createBatch,
  extractRetrySteps,
  getBatch,
  isBatchActive,
  isBatchBlocking,
  isBatchNotice,
  isBatchPaused,
  isBatchPausedOnError,
  isBatchRecoverable,
  listBatches,
  normalizeBatchEvent,
  pauseBatch as pauseServerBatch,
  resumeBatch as resumeServerBatch,
  stopScopedRuns,
} from './h3c_batch_client.mjs?v=4c2258147f68';
import {
  DEFAULT_AHEAD,
  DirectRunMonitor,
  QueueFeed,
  feedNote,
  formatPromptQueueError,
  lookupRunOutcome,
  lookupRunState,
  lookupRunStates,
  queueAhead,
} from './h3c_queue_feed.mjs?v=21397ccc972f';
import { ContinuousExportClient, parsePreflightResponse } from './h3c_continuous_export_client.mjs?v=344fd0974f7d';
import { createAsyncLock } from './h3c_async.mjs?v=0bfe6bac6bbe';
import { studio } from './h3c_studio.mjs?v=c79701ff523c';
import { FACE_HEIGHT, TimelineFace } from './h3c_timeline_face.mjs?v=c1d75e30fd8e';
import { computeStudioCapabilities, optionalSocketsExpanded, resolveTriggerWords, revealOptionalSocket as revealOptionalSocketOnNode, setOptionalSocketsExpanded, syncOptionalSockets } from './h3c_timeline_sockets.mjs?v=ee9372d4ee7a';
import { CACHED_REF_COPY, formatUserError, readJsonResponseSafe, sendLibraryRequest, unwiredSocketError } from './h3c_copy.mjs?v=57ebc74834cd';
import { TimelineEditor, buildRunRequest, prepareBatchStep } from './h3c_timeline_editor.mjs?v=ba8abd06c359';
import { referenceFile, referenceSource, referencePools, referenceType, effectiveRefmods, parseState, serialize, unknownFeatures, readOnlyNote } from './h3c_timeline_model.mjs?v=8d5e03757ae6';
import {referenceImageFile} from './h3c_reference_sources.mjs?v=cfa804fe10b2';
import { pictureRefs } from './h3c_pictures.mjs?v=74dd3e8c0b65';
import { voiceRefs } from './h3c_voices.mjs?v=a4ffce050f88';
import {captureRecipe,captureTimelineId,captureStillBody,stillTimelineBody,recipeControls,StillClient,isolateVideoPrompt,videoOutputs,hasVideoOutput as compiledVideoOutput,graphWiring} from './h3c_stills.mjs?v=484d42e99041';
import {StillBatchClient} from './h3c_still_batch.mjs?v=0f449b65b589';
import {boundarySnapshot} from './h3c_frame_images.mjs?v=54ced38d6034';
import {stillPromptSource,sameStillPromptSource} from './h3c_still_prompt_preparation.mjs?v=70fff7ee1045';
import { TakesClient, reconcileMissingNote } from './h3c_takes.mjs?v=f53a0da81abd';
import {ProjectSession, cloneJSON, forkProject, parseJSON, projectErrorMessage, stringifyJSON} from './h3c_project.mjs?v=13b1a5354f5a';
import {registerProjectAssets} from './h3c_project_assets.mjs?v=8a336de92b55';
import {TimelineHistory, activeTakesDiff, dropReceipts, withLiveReceipts} from './h3c_history.mjs?v=357d9cc23bca';
import {confirmRegeneration} from './h3c_regeneration.mjs?v=66a6c378db9f';
import {openConfirmDialog} from './h3c_confirm_dialog.mjs?v=5497b187c813';
import {findClipLoraRouter, compiledClipLoraRouter, wireClipLoraRouterGraph} from './h3c_lora_router.mjs?v=8ffbbc5ce28e';
import {
  createUnavailablePreflight,
  extractObjectInfoMetadata,
  fallbackOutputNodeDefinitions,
  formatPreflightSummary,
  runModelPreflight,
} from './h3c_model_preflight.mjs?v=f100c297e55d';

const AUTOSAVE_SETTING = 'H3Continuity.Autosave';
const LEGACY_AUTOSAVE_SETTING = 'H3C.Autosave';
const AUTOSAVE_OFF = 'Autosave off';
const AUTOSAVE_IDLE_MS = 1200;
const EXTERNAL_POLL_MS = 4000;
const SYNC_NOTE_MS = 8000;

function autosaveEnabled(comfyApp) {
  const settings = comfyApp?.ui?.settings;
  const current = settings?.getSettingValue?.(AUTOSAVE_SETTING);
  if (current !== undefined) return current !== false;
  const legacy = settings?.getSettingValue?.(LEGACY_AUTOSAVE_SETTING);
  if (legacy !== undefined) return legacy !== false;
  return true;
}

function setAutosaveSetting(comfyApp, enabled) {
  const next = Boolean(enabled);
  const settings = comfyApp?.ui?.settings;
  if (typeof settings?.setSettingValue === 'function') {
    Promise.resolve(settings.setSettingValue(AUTOSAVE_SETTING, next)).catch(() => {});
  }
  return next;
}

function timelineControl(node, name) {
  const local = node.widgets?.find(w => w.name === name);
  const input = node.inputs?.find(i => (i.widget?.name ?? i.name) === name);
  const label = `Timeline ${name}`;
  let owner = node, port = input;
  const seen = new Set();
  while (port?.link != null) {
    if (seen.has(owner.id)) throw Error(`${label} has a cyclic text connection.`);
    seen.add(owner.id);
    const links = owner.graph?.links, wire = links?.get?.(port.link) ?? links?.[port.link];
    owner = owner.graph?.getNodeById(Array.isArray(wire) ? wire[1] : wire?.origin_id);
    if (!owner || !['PrimitiveString', 'PrimitiveStringMultiline'].includes(owner.type)) {
      throw Error(`${label} is computed by ${owner?.type ?? 'a missing node'}. Connect a Text or Text (Multiline) control to edit this field.`);
    }
    port = owner.inputs?.find(i => (i.widget?.name ?? i.name) === 'value');
  }
  const value = owner === node ? local : owner.widgets?.find(w => w.name === 'value');
  if (!value) throw Error(`${label} has no editable text control.`);
  return { local, value, label };
}

function setTimelineControl(control, value) {
  control.value.value = value;
  if (control.local) control.local.value = value;
}

const NODE_TYPE = 'H3C_Timeline';
const STATUS_URL = '/h3c/timeline/status';
const VIDEO_BUILD_URL = '/h3c/timeline/video/build';
const CONTINUOUS_EXPORT_PREFLIGHT_URL = '/h3c/timeline/continuous-export/preflight';
const EXPORT_STEMS_URL = '/h3c/timeline/export/stems';
const EXPORT_INTERCHANGE_URL = '/h3c/timeline/export/interchange';
const EXPORT_SUBTITLES_URL = '/h3c/timeline/export/subtitles';
const IMPORT_VIDEO_URL = '/h3c/timeline/import-video';
const SAMPLE_SEQUENCE_URL = '/h3c/timeline/sample-sequence';
const BIBLE_URL = '/h3c/timeline/bible';
const CONVERT_PROMPT_URL = '/h3c/prompts/convert';
const SETTINGS = ['width', 'height', 'context_frames', 'carry_audio', 'ref_image_size', 'audio_context_frames', 'pin_target_audio'];
const MUTED = 2;
const BYPASSED = 4;
// The still panel serializes the workflow (~100 ms on a large one) and asks the server for each clip it opens; it waits
// until the Timeline has been quiet this long, so an edit or a click through the clips never pays for it.
const STILL_QUIET_MS = 600;
// A workflow's video-output answer is reused while its graph keeps the same version, for at most this long (a node muted or
// bypassed does not change the version).
const VIDEO_ANSWER_MS = 2000;
// A still or reference request the server could not report on is asked about again this often; one it is running, every 3 s.
const UNKNOWN_RECHECK_MS = 30000;
const FOREIGN_RECHECK_MS = 15000;
const FOREIGN_RECOVER_DELAY_MS = 2500;
const QUEUE_AHEAD_SETTING = 'H3C.Timeline.QueueAhead';
const RUN_ENDS = new Set(['execution_success', 'execution_error', 'execution_interrupted']);
const mounted = new Set();
const projectSessions = new Map();
let cachedStillPromptInstructions = null;
let stillPromptInstructionsPromise = null;

// The Studio fills the page, so the graph canvas under it stops drawing while it is open: ComfyUI redraws the whole
// workflow after each edit, behind the Studio, before the edit can show.
let pausedBefore = null;
function coverCanvas(covered) {
  const canvas = app.canvas;
  if (canvas) {
    if (covered) {
      pausedBefore ??= !!canvas.pause_rendering;
      canvas.pause_rendering = true;
    } else if (pausedBefore != null) {
      canvas.pause_rendering = pausedBefore;
      pausedBefore = null;
      canvas.setDirty?.(true, true);
    }
  }
  if (!covered) {
    for (const host of mounted) host.saved?.syncPolling?.();
  }
}

// Resolves once the next frame has painted, or after 100 ms on a page that draws no frames (one in the background).
function afterPaint() {
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, 100);
    requestAnimationFrame(() => { clearTimeout(timer); setTimeout(resolve, 0); });
  });
}
// ComfyUI's render progress for the whole page; every Timeline face and the Studio read it.
let watch = idleWatch();

function findWidget(node, name) {
  return node.widgets?.find((widget) => widget.name === name);
}

function isLinked(node, name) {
  const input = node.inputs?.find((slot) => slot.name === name || slot.widget?.name === name);
  return input?.link != null;
}

function widgetValue(node, name) {
  return isLinked(node, name) ? null : (findWidget(node, name)?.value ?? null);
}

function hide(widget) {
  widget.hidden = true;
  widget.computeSize = () => [0, -4];
  widget.computeLayoutSize = () => ({ minHeight: 0, maxHeight: 0, minWidth: 0 });
  widget.options = widget.options || {};
  widget.options.hidden = true;
}

function linkOf(graph, id) {
  const links = graph?.links;
  return links?.get?.(id) ?? links?.[id];
}

function nodePreview(node) {
  const image = node?.imgs?.[0] ?? node?.img;
  if (typeof image === 'string') return image;
  return image?.src ?? image?.url ?? null;
}

// Whether `link` delivers a value when the prompt runs: muted nodes send nothing, and a bypassed node only
// passes on a linked input of the same type.
function delivers(graph, link, depth = 0) {
  const origin = graph?.getNodeById?.(link.origin_id);
  if (!origin || depth > 16) return Boolean(origin);
  if (origin.mode === MUTED) return false;
  if (origin.mode !== BYPASSED) return true;
  const type = origin.outputs?.[link.origin_slot]?.type;
  const input = origin.inputs?.find((slot) => slot.link != null && slot.type === type);
  const next = input ? linkOf(graph, input.link) : null;
  return next ? delivers(graph, next, depth + 1) : false;
}

function connectedRefs(node) {
  const refs = { images: [], audios: [], videos: [], video_audios: [] };
  for (const input of node.inputs || []) {
    const match = /(?:^|\.)(image|audio|video_audio|video)(\d+)$/.exec(input.name || '');
    if (!match || input.link == null) continue;
    const link = linkOf(node.graph, input.link);
    if (!link || !delivers(node.graph, link)) continue;
    const origin = node.graph?.getNodeById?.(link.origin_id);
    const source = referenceSource(origin, node.graph);
    const image = match[1] === 'image';
    const file = image ? referenceImageFile(origin, node.graph, link.origin_slot) : referenceFile(source);
    refs[{image: 'images', audio: 'audios', video: 'videos', video_audio: 'video_audios'}[match[1]]].push({ name: `${match[1]}${Number(match[2])}`, title: source?.title || origin?.title || '',
      file: file?.path ?? null, mediaFile: file, preview: image ? file ? viewUrl(file) : nodePreview(source) : null });
  }
  const byNumber = (a, b) => Number(a.name.replace(/\D/g, '')) - Number(b.name.replace(/\D/g, ''));
  for (const pool of Object.values(refs)) pool.sort(byNumber);
  return refs;
}

function viewUrl(file) {
  if (file.download_url) return api.apiURL(file.download_url);
  const query = new URLSearchParams({ filename: file.filename, subfolder: file.subfolder, type: file.type, v: file.v ?? '' });
  return api.apiURL(`/view?${query}`);
}

function undoHistory() {
  return app.extensionManager?.workflow?.activeWorkflow?.changeTracker;
}

function recordStep() {
  const tracker = undoHistory();
  (tracker?.captureCanvasState ?? tracker?.checkState)?.call(tracker);
}

function isAbortError(error, signal) {
  return Boolean(signal?.aborted || error?.name === 'AbortError');
}

export async function parseExportResponse(response, fallback = 'Export failed', {signal = null, cancelMessage = ''} = {}) {
  const cancelledText = cancelMessage || `${fallback.replace(/\s+failed$/i, '')} cancelled.`;
  if (signal?.aborted) {
    return {ok: false, aborted: true, error: cancelledText};
  }
  const status = Number(response?.status) || 0;
  const statusText = typeof response?.statusText === 'string' ? response.statusText.trim() : '';
  const {data, rawText} = await readJsonResponseSafe(response, {parseJSON});
  if (signal?.aborted) {
    return {ok: false, aborted: true, error: cancelledText};
  }
  const hasObjectData = Boolean(data && typeof data === 'object' && !Array.isArray(data));
  const detail = hasObjectData && typeof data.error === 'string' ? data.error.trim() : '';
  const httpFailed = response?.ok === false || status >= 400;
  if (httpFailed) {
    if (detail) {
      return {...data, ok: false, status, error: detail};
    }
    const statusLabel = status
      ? `HTTP ${status}${statusText ? ` (${statusText})` : ''}`
      : 'an HTTP error';
    return {
      ...(hasObjectData ? data : {}),
      ok: false,
      status,
      error: `${fallback}: server returned ${statusLabel}.`,
    };
  }
  if (!hasObjectData) {
    const statusSuffix = status ? ` (HTTP ${status})` : '';
    const isEmptyBody = status === 204 || (typeof response?.text === 'function' && (!rawText || !rawText.trim()));
    return {
      ok: false,
      status,
      error: isEmptyBody
        ? `${fallback}: server returned an empty response${statusSuffix}.`
        : `${fallback}: server returned an unexpected non-JSON response${statusSuffix}.`,
    };
  }
  return data;
}

export class TimelineHost {
  constructor(node) {
    this.node = node;
    this.timer = null;
    this.request = 0;
    this.videoBuildRequest = 0;
    this.statusRetries = 0;
    this.serverBatch = null;
    this.directPromptIds = new Set();
    this.sequencePromptIds = new Set();
    this.lastEndedPromptId = null;
    this._batchDismissedAt = 0;
    this._batchSyncToken = 0;
    this.renderBatchLock = createAsyncLock();
    this.directMonitor = new DirectRunMonitor({
      lookup: (id) => this.runOutcome(id),
      listen: (type, handler) => {
        const listener = (event) => handler(event.detail);
        api.addEventListener(type, listener);
        return () => api.removeEventListener(type, listener);
      },
      onResolved: (id, {state, detail} = {}) => this._onDirectRunResolved(id, state, detail),
      onLost: (id, {message} = {}) => this._onDirectRunLost(id, message),
    });
    this.widget = findWidget(node, 'timeline');
    hide(this.widget);
    this.projectIdWidget = findWidget(node, 'project_id');
    if (this.projectIdWidget) hide(this.projectIdWidget);
    this.storyClient = new StoryClient({ fetchImpl: (url, init) => api.fetchApi(url, init) });
    this.projectStore = new ProjectStoreClient({
      fetchImpl: (url, init) => api.fetchApi(url, init),
      onStatus: (status) => { this._projectStatus?.(status); },
    });
    const rawLoadProject = this.projectStore.loadProject.bind(this.projectStore);
    const inFlightProjectLoads = new Map();
    this.projectStore.loadProject = (id = this.projectStore.projectId, opts = {}) => {
      const pid = id || this.projectStore.projectId;
      if (!pid) return rawLoadProject(id, opts);
      const existing = inFlightProjectLoads.get(pid);
      if (existing) {
        const gen = this.projectStore._bindGen;
        return existing.then((data) => {
          if (opts?.bind !== false && data?.project && this.projectStore._bindGen === gen
            && (this.projectStore.projectId === pid || this.projectStore.projectId === null)) {
            this.projectStore.projectId = pid;
            if (typeof data.project.revision === 'number') this.projectStore.revision = data.project.revision;
            if (typeof data.project.disk_sig === 'string' && data.project.disk_sig) this.projectStore.diskSig = data.project.disk_sig;
            this.projectStore.lastLoaded = data.project;
          }
          return data;
        });
      }
      const promise = rawLoadProject(pid, opts).finally(() => {
        if (inFlightProjectLoads.get(pid) === promise) inFlightProjectLoads.delete(pid);
      });
      inFlightProjectLoads.set(pid, promise);
      return promise;
    };
    this.storyJob = null;
    this.checkJob = null;
    this.storyAbort = null;
    this.checkAbort = null;
    this._checkReport = null;
    this._statusInFlightKey = null;
    this.storyProgress = '';
    this.aiHttpReady = false;
    this._aiSettingsChecked = false;
    this._aiSettingsPromise = null;
    this.activeTakes = null;
    this._desiredActiveTakes = null;
    this._desiredVersion = 0;
    this._reconcileLoop = null;
    this._reconcileTicket = 0;
    this._outputNodeDefinitionsPromise = null;
    this._objectInfoMetaPromise = null;
    this._lastObjectInfoMeta = null;
    this.modelPreflight = null;
    this._pendingPreflightAction = null;
    this._preflightResetToken = 0;
    this._lastDirectRender = null;
    this.history = new TimelineHistory({
      read: () => this.historyState(),
      identity: () => `${this.sequenceName()}/${this.node.properties?.h3c_project?.id ?? this.node.properties?.h3c_project_id ?? ''}`,
      apply: value => this.restoreHistory(value),
      notify: () => { const shown = studio(); if (shown.host === this) shown.refreshHistory(); },
      group: () => {
        const field = document.activeElement;
        return field?.matches('textarea, input[type="text"], input:not([type]), [contenteditable="true"]') ? field : null;
      },
      flush: () => { document.activeElement?.blur?.(); this.editor?.flushTyping(); },
      fresh: true,
    });
    this.takesClient = new TakesClient(async (url, body, {signal} = {}) => {
      if (this.project) {
        if (url.endsWith('/rate')) return {ok: false, error: 'Rate takes on the H3 Timeline node’s own sequence.'};
        if (url.endsWith('/clear')) return {ok: false, error: 'Start a new take on the H3 Timeline node’s own sequence.'};
        if (url.endsWith('/reconcile')) return {ok: false, error: 'Reconcile takes on the H3 Timeline node’s own sequence.'};
        const action = url.endsWith('/use') ? 'use' : url.endsWith('/delete') ? 'delete' : 'list';
        const found = await this.project.takes(action, body);
        if (action === 'list') {
          for (const kind of ['box', 'bridge']) for (const take of found[kind]?.takes ?? []) take.folder = take.id;
          return {ok: true, ...found};
        }
        return found;
      }
      const response = await api.fetchApi(url, {method: 'POST', headers: {'Content-Type': 'application/json'},
        signal, body: stringifyJSON({...this.requestBody(), ...body})});
      if (response.status === 404) throw new Error('Restart ComfyUI, then refresh this page.');
      return response.json();
    }, {listKey: (body) => stringifyJSON([this.requestBody(), body])});
    const editor = new TimelineEditor({
      read: () => this.widget.value,
      write: (text, typing = false) => {
        this.writeTimeline(text, typing, false, this.editor?.state);
        if (!typing) node.setDirtyCanvas?.(true, true);
      },
      context: () => Number.parseInt(widgetValue(node, 'context_frames') ?? '39', 10) || 39,
      connected: () => this.connected(),
      referenceSources: () => this.referenceSources(true),
      uploadReference: (file,kind) => this.uploadReference(file,kind),
      describeImage: (action,ref,text) => this.describeImage(action,ref,text),
      refmodChoices: () => this.refmodChoices ?? [],
      refreshRefmods: () => this.loadRefmods(),
      uploadAudio: (file) => this.uploadAudio(file),
      uploadPicture: (file) => this.uploadPicture(file),
      importVideo: (file, opts) => this.importVideo(file, opts),
      createSampleSequence: (opts) => this.createSampleSequence(opts),
      timelineSize: () => this.timelineSize(),
      setSize: (width, height) => this.setSize(width, height),
      importGuide: file => this.importGuide(file),
      extractPatchFrame: body => this.extractPatchFrame(body),
      pinGuide: async file => {const result=await this.stillRequest('/h3c/stills/pin',{file});if(!result.ok)throw Error(result.error??'Cannot verify guide.');return result;},
      referenceState:()=>this.referenceState(),referenceContext:()=>this.referenceContext(),
      referenceCatalog:()=>this.referenceCatalog(),referenceBusy:()=>this.referenceClient?.busy,
      referenceBatch:()=>this.referenceClient?.batch,
      generateReference:(key,options)=>this.generateReference(key,options),
      generateSelectedReferences:(keys,options)=>this.referenceClient.generateSelected(keys,options),
      stopReferencePreparation:()=>this.referenceClient.stopAfterCurrent(),
      approveReference:request=>this.approveReference(request),approveReferences:approvals=>this.approveReferences(approvals),reuseReferenceScene:(key,source)=>this.reuseReferenceScene(key,source),
      referenceReadiness:boxId=>this.referenceReadiness(boxId),
      openReferencePreparation:keys=>this.editor.cast.preparation.open(keys),
      stillSources: (request, options) => this.stillSources(request, options),
      touchStills: () => this.touch(),
      stillsSettled: signal => this.settled(signal),
      prepareStill: request => this.prepareStill(request),
      stillControls: () => this.stillControls(),
      prepareStillPrompts: (instructions,onProgress) => this.prepareStillPrompts(instructions,onProgress),
      stillPromptInstructions: () => this.stillPromptInstructions(),
      stillPromptJob: () => this.stillPromptJob,
      cancelStillPrompts: () => this.cancelStillPrompts(),
      generateStill: request => this.generateStill(request),
      stillBatch: () => this.stillBatch(),
      stillBatchOutcome: () => this.stillBatchOutcome(),
      stillBatchBusy: () => this.stillBatchBusy(),
      stillBatchLock: () => this.stillBatchLock(),
      startStillBatch: (items, options) => this.startStillBatch(items, options),
      stopStillBatch: () => this.stopStillBatch(),
      retryStillBatch: () => this.retryStillBatch(),
      skipStillBatchItem: () => this.skipStillBatchItem(),
      cancelStillBatch: () => this.cancelStillBatch(),
      watch: () => this.watch(),
      titleOf: (id) => this.titleOf(id),
      nodeTypeOf: (id) => this.nodeTypeOf(id),
      openStillGenerator: () => this.openStillGenerator(),
      hasStillImageInput: () => this.hasStillImageInput(),
      revealOptionalSocket: (socketName, options) => this.revealOptionalSocket(socketName, options),
      hasVideo: () => this.hasVideoOutput(),
      hasClipLoraRouter: () => this.hasClipLoraRouter(),
      wireClipLoraRouter: () => this.wireClipLoraRouter(),
      readBoundary: (boxId, options) => this.readBoundary(boxId, options),
      uploadWhisper: (file, hash) => this.uploadWhisper(file, hash),
      audioInfo: (file) => this.audioInfo(file),
      listLoras: () => this.loadLoras(),
      continuityWeights: () => this.continuityWeights ?? null,
      confirmAudioUnlock: () => this.confirmAudioUnlock(),
      isManaged: () => Boolean(this.project),
      extendClip: (clipId, options) => this.project ? this.project.extendClip(clipId, options) : null,
      renderProjectClip: (boxId) => this.project ? this.project.render({count: 1, boxId}) : null,
      feeding: () => this.feeding(),
      batchActive: () => this.batchActive(),
      batchState: () => this.batchState(),
      pauseBatch: (opts) => this.pauseBatch(opts),
      resumeBatch: (opts) => this.resumeBatch(opts),
      retryFailedBatch: () => this.retryFailedBatch(),
      continueRemainingBatch: () => this.continueRemainingBatch(),
      dismissBatchNotice: () => this.dismissBatchNotice(),
      retrySingleClipFailure: () => this.retrySingleClipFailure(),
      dismissSingleClipFailure: () => this.dismissSingleClipFailure(),
      canRetrySingleClipFailure: () => this.canRetrySingleClipFailure(),
      failedSingleClipBox: () => this.failedSingleClipBox(),
      modelPreflightState: () => this.modelPreflight,
      hasPendingPreflightAction: () => this.hasPendingPreflightAction(),
      runPendingPreflightAction: () => this.runPendingPreflightAction(),
      recheckModelPreflight: (opts) => this.recheckModelPreflight(opts),
      proceedWithoutModelPreflight: () => this.proceedWithoutModelPreflight(),
      dismissModelPreflight: () => this.dismissModelPreflight(),
      relinkWorkflowModels: (updates) => this.relinkWorkflowModels(updates),
      focusWorkflowNode: (nodeId) => this.focusWorkflowNode(nodeId),
      batchPreflight: (opts) => this.batchPreflight(opts),
      estimateVram: (opts) => this.estimateVram(opts),
      releaseLocalLlm: () => this.releaseLocalLlm(),
      queueSteps: (steps) => this.queueSteps(steps),
      queue: (count, box, bridge, receipt, layer, patch, options) => this.queue(count, box, bridge, receipt, layer, patch, options),
      preflight: (box, count, rebuild) => this.prepareRegeneration(box, count, rebuild),
      draftBridge: (payload) => this.draftBridge(payload),
      chunkEdit: (payload) => this.chunkEdit(payload),
      compilePatchMaskFromBoxes: (payload) => this.compilePatchMaskFromBoxes(payload),
      flatten: (body) => this.flatten(body),
      storyClient: this.storyClient,
      refresh: () => this.refresh(),
      takes: (action, body, options) => this.takesClient.send(action, body, options),
      setActiveTake: (key, created) => this.setActiveTake(key, created),
      recordTakeHistory: () => this.history.capture(),
      viewUrl,
      changed: () => this.changed(),
      loaded: () => this.history.capture(true),
      story: () => this.story(),
      hasTextGenerator: () => this.hasTextGenerator(),
      triggerWordsInfo: () => this.triggerWordsInfo(),
      hasTextAi: () => this.hasTextAi(),
      refreshTextAiStatus: () => this.refreshTextAiStatus(),
      aiSettingsChecked: () => this._aiSettingsChecked,
      assistPromptField: (payload, opts) => this.assistPromptField(payload, opts),
      assistPromptBlock: (payload, opts) => this.assistPromptBlock(payload, opts),
      convertPrompt: (payload, opts) => this.convertPrompt(payload, opts),
      storyBusy: () => Boolean(this.storyJob || this.checkJob),
      bible: async (body, {signal} = {}) => (await api.fetchApi(BIBLE_URL, {method: 'POST',
        headers: {'Content-Type': 'application/json'}, signal, body: stringifyJSON(body)})).json(),
      storyPlan: () => null,
      // ComfyUI's Undo history records the graph on clicks and keys, and a Cast edit lands after its click. Unless the
      // edit is recorded when it lands, an Undo right after it also undoes the change before, and Redo loses the edit.
      undoStep: recordStep,
      undo: () => this.undo(),
      showUndoToast: (message, options = {}) => {
        const shown = studio();
        if (shown.host === this) shown.showUndoToast(message, {onUndo: () => this.undo(), ...options});
      },
      showStatusToast: (message, options = {}) => {
        const shown = studio();
        if (shown.host === this) {
          const text = String(message ?? '').trim();
          if (text) shown.showStatusToast(text, options);
        }
      },
      hideStatusToast: () => {
        const shown = studio();
        if (shown.host === this) shown.hideStatusToast();
      },
      editStory: (edit, onProgress) => this.editStory(edit, onProgress),
      runStoryCast: (opts) => this.runStoryCast(opts),
      cancelStoryJob: () => this.cancelStoryJob(),
      openStory: () => this.openStudio('story'),
      check: async (boxes) => this.runCheck(boxes),
      runStoryCheck: async (boxes, onProgress) => this.runCheck(boxes, onProgress),
      rendered: () => this.showProgress(),
      switchProject: (projectId) => this.switchProject(projectId),
      createNewProject: (title) => this.createNewProject(title),
      projectId: () => this.projectId,
      sequenceName: () => this.sequenceName(),
    });
    this.editor = editor;
    this.stillClient=new StillClient({context:()=>stringifyJSON([this.node.graph?.id,findWidget(this.node,'name')?.value,this.project?.project?.sequence,!!this.removed]),capture:request=>this.prepareStill(request),read:()=>this.readState(),
      write:(state,options)=>this.writeStillState(state,options),request:(url,body)=>this.stillRequest(url,body),
      owner:()=>this.projectStore?.clientId??''});
    this.stillBatchClient=new StillBatchClient({
      readState:()=>this.readState(),
      context:()=>this.referenceContext(),
      contextFrames:()=>Number.parseInt(widgetValue(node,'context_frames')??'39',10)||39,
      generateStill:request=>this.generateStill(request),
      recoverStills:()=>this.recoverStills(),
      stillControls:()=>this.stillControls(),
      referenceCatalog:()=>this.referenceCatalog(),
      openReferencePreparation:keys=>this.editor.cast.preparation.open(keys),
      readBoundary:(boxId,options)=>this.readBoundary(boxId,options),
      pinGuide:async file=>{const result=await this.stillRequest('/h3c/stills/pin',{file});if(!result.ok)throw Error(result.error??'Cannot verify guide.');return result;},
      writeState:(state,options)=>this.writeStillState(state,options),
      interruptPrompt:async promptId=>{
        if(!promptId)return null;
        try{
          return await stopScopedRuns({
            ownPromptIds:[promptId],
            fetchImpl:this._batchFetch(),
            directOnly:true,
          });
        }catch(error){
          const msg=`Could not interrupt still: ${formatUserError(error, 'Try again.')}`;
          const shown=studio();
          if(shown.host===this&&!shown.root?.hidden&&typeof shown.showErrorNotice==='function'){
            if(this._stillInterruptFeedMessage&&this.feedMessage===this._stillInterruptFeedMessage){
              this.feedMessage=null;
            }
            this._stillInterruptFeedMessage=null;
            shown.showErrorNotice(msg);
          }else{
            this.feedMessage=msg;
            this._stillInterruptFeedMessage=msg;
            this.showProgress();
          }
          throw error;
        }
      },
      undoStep:recordStep,
      ready:async()=>{
        await this.saved.ready;
        if(this.project?.conflict||this.saved?.hasConflict){
          this.saved?.syncConflictBanner?.();
          throw Error('Resolve the story conflict before generating stills.');
        }
      },
      onChange:()=>{
        if(!this.stillBatchClient?.batch&&this._stillInterruptFeedMessage){
          if(this.feedMessage===this._stillInterruptFeedMessage)this.feedMessage=null;
          this._stillInterruptFeedMessage=null;
        }
        this.editor?.stillBatch?.render?.();
        const fi=this.editor?.frameImages;
        if(fi?.boxId&&this.editor?.state?.boxes?.some(box=>box.id===fi.boxId)){
          try{fi.renderGenerateControls?.();}catch{}
        }
        this.showProgress();
      },
    });
    this.referenceHost={referenceState:()=>this.readState(),referenceContext:()=>this.referenceContext(),
      referenceOwner:()=>this.projectStore?.clientId??'',
      writeReferenceState:(state,options)=>this.writeStillState(state,options),referenceCatalog:()=>this.referenceCatalog(),
      prepareReference:request=>this.prepareReference(request),request:async(url,body)=>this.stillRequest(url,url==='/h3c/reference-assets/approve'?{...await this.referenceSnapshot(body.timeline),...body}:body),
      referenceChanged:()=>this.editor.cast.preparation?.refresh(),undoStep:recordStep,
      referenceReady:async()=>{
        await this.saved.ready;
        if(this.project?.conflict||this.saved?.hasConflict){
          this.saved?.syncConflictBanner?.();
          throw Error('Resolve the story conflict before preparing references.');
        }
      }};
    this.referenceClient=new ReferenceClient(this.referenceHost);
    this.continuousExportClient = new ContinuousExportClient({
      getScope: () => ({
        projectId: this.projectId || null,
        sequence: this.sequenceName() || null,
      }),
      getNodeId: () => String(this.node?.id ?? ''),
      fetchImpl: (...args) => api.fetchApi(...args),
      onChange: () => {
        if (this.removed) return;
        this.showProgress();
        const shown = studio();
        if (shown.host === this) shown.refresh();
      },
    });
    const loadRefmods = () => this.loadRefmods().catch(error => { editor.refmodMessage.textContent = error.message; });
    editor.refmodsEl.addEventListener('toggle', () => {
      if (editor.refmodsEl.open && !this.refmodChoices) loadRefmods();
    });
    if (editor.state.refmods?.length) loadRefmods();
    const face = this.face = new TimelineFace({
      editor,
      open: () => this.openStudio(),
      openStory: () => this.openStudio('story'),
      showStory: computeStudioCapabilities(this, editor.state).showStoryTab,
      renderNext: () => editor.queueNext(),
      renderAll: () => editor.queue(),
      pauseBatch: () => this.pauseBatch(),
      resumeBatch: (opts) => this.resumeBatch(opts),
      stopBatch: (opts) => this.stop(opts),
      retryFailedBatch: () => this.retryFailedBatch(),
      continueRemainingBatch: () => this.continueRemainingBatch(),
      dismissBatchNotice: () => this.dismissBatchNotice(),
      batchLock: this.renderBatchLock,
      onBatchError: (prefix, error) => {
        const shown = studio();
        if (shown?.host === this && !shown.root?.hidden && typeof shown._showRecoveryError === 'function') {
          shown._showRecoveryError(prefix, error);
          return true;
        }
        return false;
      },
      optionalSockets: () => optionalSocketsExpanded(node),
      onToggleOptionalSockets: (expanded) => this.setOptionalSockets(expanded),
    });
    this.saved = this.mountProjectPersistence(face.root);
    this.configureProject();
    node.h3cTimeline = this;
    const dom = node.addDOMWidget('h3c_timeline_editor', 'custom', face.root, {
      serialize: false,
      hideOnZoom: false,
      getMinHeight: () => face.height(),
      getMaxHeight: () => face.height(),
    });
    dom.serialize = false;
    if (dom.options) dom.options.serialize = false;
    dom.computeSize = (width) => [width ?? node.size?.[0] ?? 420, face.height()];
    dom.computeLayoutSize = () => ({ minHeight: face.height(), maxHeight: face.height(), minWidth: 0 });
    face.mountWidgets(node, {
      optionalSockets: () => optionalSocketsExpanded(node),
      onToggleOptionalSockets: (expanded) => this.setOptionalSockets(expanded),
    });
    syncOptionalSockets(node);
    face.syncOptionalSockets(optionalSocketsExpanded(node));
    for (const name of ['name', ...SETTINGS]) this.chain(findWidget(node, name), () => this.settingChanged(name));
    this.hook('onConfigure', () => {
      try {
        this.configureProject();
        hide(this.widget);
        this.projectIdWidget = findWidget(node, 'project_id');
        if (this.projectIdWidget) hide(this.projectIdWidget);
        syncOptionalSockets(node);
        face.syncOptionalSockets(optionalSocketsExpanded(node));
        if (!this.project) this.saved.sync?.();
        Promise.resolve(this.saved?.ready).then(() => {
          if (!this.removed) return this.migrateLegacyStoryOnce();
        }).catch(() => {});
        editor.load();
        this.schedule(0);
        this.syncServerBatch().catch(() => {});
        this.fit();
      } finally {
        setTimeout(() => {
          try { showOwnElement(node, face.root, '.h3ct-face', app.canvas?.graph); }
          catch (error) { this.handleComfyError('showOwnElement', error); }
        }, 0);
      }
    });
    this.hook('onConnectionsChange', () => {
      this.controlsRead = null;
      this.connectedCache = null;
      const shown = studio();
      if (shown.host === this) {
        shown.patchInspector?.invalidateStillProbe?.({rerender: false});
        shown.syncStarterCta?.();
      }
      editor.render();
      this.editor.markStale();
      this.schedule();
      this.showProgress();
    });
    this.hook('onExecuted', (message) => {
      const status = message?.h3c_timeline?.[0];
      if (status) {
        if (status.rendering && typeof status.rendering === 'object') {
          this.activeRendering = status.rendering;
          this.showProgress();
        }
        this.executedAt = performance.now();
        this.schedule(0, {force: true});
      }
      const continuous = message?.h3c_continuous_export?.[0];
      if (continuous) {
        this.continuousExportClient.handleExecuted(continuous);
      }
    });
    this.hook('onRemoved', () => {
      mounted.delete(this);
      clearTimeout(this.timer);
      clearTimeout(this.stillTimer);
      clearTimeout(this.referenceTimer);
      if (this.progressFrame != null) {
        (typeof cancelAnimationFrame === 'function' ? cancelAnimationFrame : clearTimeout)(this.progressFrame);
        this.progressFrame = null;
      }
      this.statusAbort?.abort();
      this.statusAbort = null;
      this.statusInFlight = null;
      this.preflightAbort?.abort();
      this.preflightAbort = null;
      this.referenceClient.stopAfterCurrent();
      this.stillBatchClient?.stopAfterCurrent();
      this.continuousExportClient?.dispose?.();
      this.feed?.close?.();
      this.directMonitor?.close?.();
      this.removed = true;
      this.storyAbort?.abort();
      this.checkAbort?.abort();
      this.projectStore.dispose();
      if (studio().host === this) this.handOver();
      this.saved.destroy();
      this.observer?.disconnect();
      editor.destroy();
    });
    if (typeof ResizeObserver === 'function') {
      this.observer = new ResizeObserver(() => {
        try { this.relayout(); }
        catch (error) { this.handleComfyError('relayout', error); }
      });
      this.observer.observe(face.root);
    }
    mounted.add(this);
    this.syncServerBatch().catch(() => {});
    this.showProgress();
  }

  // The Studio's view of this Timeline.

  sequenceName() {
    return widgetValue(this.node, 'name') || this.project?.project?.sequence || this.projectStore?.lastLoaded?.sequence || null;
  }

  get projectId() {
    return String(
      this.projectStore?.projectId
      || this.projectIdWidget?.value
      || this.node.properties?.h3c_project_id
      || '',
    ).trim();
  }

  title() {
    if (this.project?.project) return this.project.project.name;
    const storyObj = this.editor?.state?.story ?? this.readState()?.story;
    const storyTitle = String(storyObj?.title || '').trim();
    if (storyTitle) return storyTitle;
    const loadedTitle = String(this.projectStore?.lastLoaded?.title || '').trim();
    if (loadedTitle) return loadedTitle;
    const name = this.sequenceName();
    return name || this.node.title || 'Timeline';
  }

  get savedBar() {
    return this.saved.bar;
  }

  isAutosaveEnabled() {
    return this._autosaveOverride !== undefined ? this._autosaveOverride : autosaveEnabled(app);
  }

  setAutosave(enabled) {
    const next = setAutosaveSetting(app, enabled);
    this._autosaveOverride = next;
    this.onAutosaveChanged(next);
    return next;
  }

  onAutosaveChanged(enabled) {
    this._autosaveOverride = Boolean(enabled);
    this.saved?.onAutosaveChanged?.(this._autosaveOverride);
    const shown = studio();
    if (shown.host === this) shown.syncSaveStatus?.();
  }

  ownedPromptIds() {
    const ids = new Set(this.directPromptIds);
    for (const id of this.sequencePromptIds ?? []) ids.add(id);
    if (this.serverBatch?.current_prompt_id) ids.add(this.serverBatch.current_prompt_id);
    if (this.stillBatchClient?.batch?.currentPromptId) ids.add(this.stillBatchClient.batch.currentPromptId);
    if (this.lastEndedPromptId) ids.add(this.lastEndedPromptId);
    return ids;
  }

  directOnlyPromptIds() {
    const batchPid = this.serverBatch?.current_prompt_id ?? null;
    const ids = new Set(this.directPromptIds);
    for (const id of this.sequencePromptIds ?? []) ids.add(id);
    if (batchPid) ids.delete(batchPid);
    return ids;
  }

  watch() {
    return watchForPrompt(watch, this.ownedPromptIds());
  }

  _batchFetch() {
    return (url, init) => api.fetchApi(url, init);
  }

  promptPresetFetch(url, init) {
    return api.fetchApi(url, init);
  }

  _resetBatchState() {
    this.directMonitor?.clear?.();
    this.directPromptIds?.clear?.();
    this.sequencePromptIds?.clear?.();
    this.lastEndedPromptId = null;
    this._lastDirectRender = null;
    this.modelPreflight = null;
    this._pendingPreflightAction = null;
    this._preflightResetToken = (this._preflightResetToken || 0) + 1;
    this.serverBatch = null;
    this._batchDismissedAt = 0;
  }

  _onDirectRunResolved(id, state, detail = null) {
    if (this.removed) return;
    if (this.directPromptIds?.has?.(id) || this.sequencePromptIds?.has?.(id)) {
      this.directPromptIds?.delete?.(id);
      this.sequencePromptIds?.delete?.(id);
      this.lastEndedPromptId = id;
    }
    this.requested = this.requestedBridge = this.activeRendering = null;
    if (state === 'error') {
      watch = watchEvent(watch, 'execution_error', {
        prompt_id: id,
        node_id: detail?.node_id ?? '',
        node_type: detail?.node_type ?? '',
        exception_message: detail?.exception_message ?? 'The run failed.',
      });
    } else if (watch.promptId === id) {
      watch = watchEvent(watch, 'execution_success', {prompt_id: id});
    }
    this.recoverImageResult(id);
    this.schedule(0, {force: true});
    this.editor?.renderHead?.();
    this.showProgress();
  }

  _onDirectRunLost(id, message) {
    if (this.removed) return;
    this.directPromptIds?.delete?.(id);
    this.sequencePromptIds?.delete?.(id);
    this.requested = this.requestedBridge = this.activeRendering = null;
    if (watch.running && watch.promptId === id) {
      watch = {...idleWatch(), turn: Boolean(watch.turn)};
    }
    this.feedMessage = message || 'Render failed: ComfyUI restarted or stopped responding before the run finished.';
    this.editor?.renderHead?.();
    this.showProgress();
  }

  _dismissBatchNotice() {
    if (this.serverBatch && !isBatchBlocking(this.serverBatch)) {
      const ts = Number(this.serverBatch.finished ?? this.serverBatch.updated ?? 0);
      this._batchDismissedAt = Math.max(this._batchDismissedAt, ts, Date.now() / 1000);
      this.serverBatch = null;
    }
  }

  _refreshBatchUi() {
    if (this.removed) return;
    this.editor?.renderHead?.();
    this.editor?.renderPanelInfo?.();
    this.editor?.bridges?.render?.();
    this.showProgress();
  }

  _applyBatchConflict(error) {
    if (error?.code === 'sequence_batch_active' && error.batch) {
      this.serverBatch = error.batch;
      this._refreshBatchUi();
    }
  }

  async syncServerBatch() {
    const seq = this.sequenceName();
    if (!seq || this.project || this.removed) {
      if (this.serverBatch !== null) {
        this.serverBatch = null;
        this._refreshBatchUi();
      }
      return null;
    }
    const token = ++this._batchSyncToken;
    try {
      const data = await listBatches(this._batchFetch(), {sequence: seq, includeFinished: true});
      if (this.removed || token !== this._batchSyncToken || this.sequenceName() !== seq) return null;
      if (Array.isArray(data?.sequence_prompts)) {
        const nextSequenceIds = new Set();
        for (const id of data.sequence_prompts) {
          if (typeof id === 'string' && id) nextSequenceIds.add(id);
        }
        this.sequencePromptIds = nextSequenceIds;
      } else {
        this.sequencePromptIds.clear();
      }
      const batches = Array.isArray(data?.batches) ? data.batches : [];
      const active = (data?.active_batch_id ? batches.find((b) => b.id === data.active_batch_id) : null)
        ?? batches.find((b) => isBatchBlocking(b))
        ?? null;
      if (active) {
        this.serverBatch = active;
      } else {
        const latest = batches[0] ?? null;
        const ts = Number(latest?.finished ?? latest?.updated ?? 0);
        this.serverBatch = (latest && isBatchNotice(latest) && ts > this._batchDismissedAt) ? latest : null;
      }
      this._refreshBatchUi();
      return this.serverBatch;
    } catch {
      return null;
    }
  }

  async pauseBatch({immediate = false} = {}) {
    const batch = this.serverBatch;
    if (!isBatchActive(batch) || !batch?.id) return null;
    try {
      const updated = await pauseServerBatch(this._batchFetch(), batch.id, {immediate});
      this.feedMessage = null;
      this.serverBatch = updated;
      this._refreshBatchUi();
      return updated;
    } catch (error) {
      this.feedMessage = `Could not pause batch: ${formatUserError(error, 'Try again.')}`;
      this.showProgress();
      this.syncServerBatch().catch(() => {});
      throw error;
    }
  }

  async resumeBatch({skipFailed = false} = {}) {
    const batch = this.serverBatch;
    if (!isBatchPaused(batch) || !batch?.id) return null;
    try {
      await this.saved?.flush?.({ifDirty: true});
      const updated = await resumeServerBatch(this._batchFetch(), batch.id, {skipFailed});
      this.feedMessage = null;
      this.serverBatch = updated;
      this._refreshBatchUi();
      return updated;
    } catch (error) {
      this.feedMessage = `Could not ${skipFailed ? 'skip failed step' : 'resume batch'}: ${formatUserError(error, 'Try again.')}`;
      this.showProgress();
      this.syncServerBatch().catch(() => {});
      throw error;
    }
  }

  dismissBatchNotice() {
    this._dismissBatchNotice();
    this.feedMessage = null;
    this.face?.clearActionError?.();
    this._refreshBatchUi();
  }

  canRetrySingleClipFailure() {
    if (this.project || this.batchActive() || isBatchPaused(this.serverBatch) || isBatchRecoverable(this.serverBatch)) {
      return false;
    }
    return Boolean(this.watch()?.failure && this._lastDirectRender);
  }

  failedSingleClipBox() {
    const saved = this._lastDirectRender;
    if (!saved) return null;
    const boxes = Array.isArray(this.editor?.state?.boxes) ? this.editor.state.boxes : [];
    if (saved.kind === 'steps') {
      const step = Array.isArray(saved.steps) ? saved.steps[0] : null;
      if (!step) return null;
      if (step.kind === 'box' || step.kind === 'bridge') {
        return typeof step.id === 'string' && step.id.trim() ? step.id.trim() : null;
      }
      if (step.kind === 'layer') {
        return typeof step.box_id === 'string' && step.box_id.trim() ? step.box_id.trim() : null;
      }
      return null;
    }
    if (saved.kind === 'queue' && Array.isArray(saved.args)) {
      const [, box, bridge, , layer, patch, options] = saved.args;
      if (typeof box === 'number' && Number.isInteger(box) && box >= 1) {
        return boxes[box - 1]?.id ?? null;
      }
      if (typeof box === 'string' && box.trim()) {
        const trimmed = box.trim();
        const directMatch = boxes.find((item) => item?.id === trimmed);
        if (directMatch) return directMatch.id;
        const parsed = Number(trimmed);
        if (Number.isInteger(parsed) && parsed >= 1 && boxes[parsed - 1]?.id) {
          return boxes[parsed - 1].id;
        }
        return trimmed;
      }
      if (typeof bridge === 'string' && bridge.trim()) {
        return bridge.trim();
      }
      if (typeof layer === 'string' && layer.trim()) {
        const owner = boxes.find((item) => item?.layers?.some?.((entry) => entry?.id === layer));
        return owner?.id ?? null;
      }
      if (patch != null) {
        if (typeof patch?.boxId === 'string' && patch.boxId.trim()) return patch.boxId.trim();
        const patchId = typeof patch === 'string' ? patch : patch?.id;
        if (patchId) {
          const owner = boxes.find((item) => item?.patches?.some?.((entry) => entry?.id === patchId));
          return owner?.id ?? null;
        }
      }
      if (typeof options?.flatten === 'string' && options.flatten.trim()) {
        return options.flatten.trim();
      }
    }
    return null;
  }

  dismissSingleClipFailure() {
    if (this.lastEndedPromptId) this.lastEndedPromptId = null;
    this.feedMessage = null;
    this.showProgress();
  }

  async retrySingleClipFailure() {
    if (!this.canRetrySingleClipFailure()) return null;
    const saved = this._lastDirectRender;
    const prevEndedPromptId = this.lastEndedPromptId;
    this.feedMessage = null;
    this.showProgress();
    try {
      let result;
      if (saved.kind === 'steps') {
        result = await this.queueSteps(cloneJSON(saved.steps));
      } else {
        const [count, box, bridge, receipt, layer, patch, options] = saved.args;
        result = await this.queue(count, box, bridge, receipt, layer, patch, options ? { ...options } : {});
      }
      if (this.lastEndedPromptId === prevEndedPromptId) {
        this.lastEndedPromptId = null;
      }
      this.showProgress();
      return result;
    } catch (error) {
      if (this.lastEndedPromptId == null) {
        this.lastEndedPromptId = prevEndedPromptId;
      }
      this.feedMessage = `Could not retry render: ${formatUserError(error, 'Try again.')}`;
      this.showProgress();
      throw error;
    }
  }

  modelPreflightState() {
    return this.modelPreflight;
  }

  hasPendingPreflightAction() {
    return typeof this._pendingPreflightAction === 'function';
  }

  _setModelPreflight(report, pendingAction = null, { reason = null, resolvedReport = null } = {}) {
    this.modelPreflight = report;
    this._pendingPreflightAction = report ? pendingAction : null;
    const shown = studio();
    if (shown.host === this) {
      shown.syncModelPreflight?.(undefined, { reason, resolvedReport });
    }
    if (report && !report.ok && (shown.host !== this || shown.root?.hidden)) {
      this.feedMessage = formatPreflightSummary(report);
    }
    this.showProgress();
  }

  dismissModelPreflight() {
    this._preflightResetToken = (this._preflightResetToken || 0) + 1;
    this.feedMessage = null;
    this._setModelPreflight(null, null, { reason: 'dismissed' });
  }

  _resolvePendingPreflightAction() {
    let pendingAction = this._pendingPreflightAction;
    if (typeof pendingAction !== 'function' && this.canRetrySingleClipFailure()) {
      const saved = this._lastDirectRender;
      if (saved?.kind === 'steps') {
        const steps = cloneJSON(saved.steps);
        pendingAction = (override = {}) => this.queueSteps(cloneJSON(steps), {
          skipPreflight: Boolean(override.skipPreflight),
          skipIfUnavailable: Boolean(override.skipIfUnavailable),
        });
      } else if (saved?.kind === 'queue' && Array.isArray(saved.args)) {
        const [count, box, bridge, receipt, layer, patch, options] = saved.args;
        pendingAction = (override = {}) => this.queue(count, box, bridge, receipt, layer, patch, {
          ...(options || {}),
          _skipPreflight: Boolean(override.skipPreflight),
          _skipIfUnavailable: Boolean(override.skipIfUnavailable),
        });
      }
    }
    return typeof pendingAction === 'function' ? pendingAction : null;
  }

  _isMissingModelFailure() {
    const failure = this.watch()?.failure;
    if (!failure) return false;
    return classifyRenderFailure(failure)?.category === 'missing_model';
  }

  async runPendingPreflightAction() {
    if (this.removed) return null;
    const token = this._preflightResetToken;
    const pendingAction = this._pendingPreflightAction;
    this.feedMessage = null;
    this._setModelPreflight(null, null);
    if (typeof pendingAction === 'function') {
      try {
        return await pendingAction({ skipPreflight: true });
      } catch (error) {
        if (this.removed || token !== this._preflightResetToken) return null;
        this.feedMessage = `Could not queue render: ${formatUserError(error, 'Try again.')}`;
        this.showProgress();
        throw error;
      }
    }
    return null;
  }

  async recheckModelPreflight({ retry = false } = {}) {
    const token = this._preflightResetToken;
    const pendingAction = this._resolvePendingPreflightAction();
    let report;
    try {
      const meta = await this.loadObjectInfoMetadata({ force: true });
      if (this.removed || token !== this._preflightResetToken) return null;
      const snapshot = await app.graphToPrompt();
      if (this.removed || token !== this._preflightResetToken) return null;
      const id = captureTimelineId(snapshot, this.node.id, {root: this.node.graph === (app.rootGraph ?? app.graph)});
      const outputs = videoOutputs(snapshot, id, meta.outputNodes);
      const prompt = isolateVideoPrompt(snapshot, id, outputs);
      report = runModelPreflight({
        promptOutput: prompt.output,
        workflow: prompt.workflow,
        objectInfoMeta: meta,
        titleOf: (nodeId) => this.titleOf(nodeId),
      });
    } catch (error) {
      if (this.removed || token !== this._preflightResetToken) return null;
      const unavailable = createUnavailablePreflight(formatUserError(error, 'Could not run model preflight check.'));
      this._setModelPreflight(unavailable, pendingAction);
      return unavailable;
    }
    if (this.removed || token !== this._preflightResetToken) return null;
    if (!report.ok) {
      this._setModelPreflight(report, pendingAction);
      return report;
    }
    this.feedMessage = null;
    if (this._isMissingModelFailure()) {
      this.lastEndedPromptId = null;
    }
    const checkedCount = Number(report?.checkedCount ?? 0);
    const resolvedReason = checkedCount > 0 ? 'resolved' : 'empty';
    if (retry && typeof pendingAction === 'function') {
      this._setModelPreflight(null, null, { reason: resolvedReason, resolvedReport: report });
      try {
        await pendingAction({ skipPreflight: true });
      } catch (error) {
        if (this.removed || token !== this._preflightResetToken) return null;
        this.feedMessage = `Could not queue render: ${formatUserError(error, 'Try again.')}`;
        this.showProgress();
        throw error;
      }
    } else if (typeof pendingAction === 'function') {
      this._setModelPreflight({ ...report, resolved: true }, pendingAction, { reason: resolvedReason, resolvedReport: report });
    } else {
      this._setModelPreflight(null, null, { reason: resolvedReason, resolvedReport: report });
    }
    return report;
  }

  async proceedWithoutModelPreflight() {
    const pendingAction = this._pendingPreflightAction;
    this.feedMessage = null;
    this._setModelPreflight(null, null);
    if (typeof pendingAction === 'function') {
      try {
        return await pendingAction({ skipIfUnavailable: true });
      } catch (error) {
        this.feedMessage = `Could not queue render: ${formatUserError(error, 'Try again.')}`;
        this.showProgress();
        throw error;
      }
    }
    return null;
  }

  _resolveWorkflowNode(nodeId) {
    const root = app.rootGraph ?? app.graph;
    const parts = String(nodeId ?? '').split(':').filter(Boolean);
    if (!root || !parts.length) return { node: null, graph: root ?? null };
    let graph = root;
    const visited = new Set([root]);
    for (let i = 0; i < parts.length; i += 1) {
      const part = parts[i];
      const numericId = Number(part);
      const found = (Number.isFinite(numericId) ? graph.getNodeById?.(numericId) : null)
        ?? graph.getNodeById?.(part)
        ?? null;
      if (!found) return { node: null, graph };
      if (i === parts.length - 1) return { node: found, graph };
      const nextGraph = found.subgraph ?? found.innerGraph ?? null;
      if (!nextGraph || typeof nextGraph.getNodeById !== 'function' || visited.has(nextGraph)) {
        return { node: null, graph };
      }
      visited.add(nextGraph);
      graph = nextGraph;
    }
    return { node: null, graph };
  }

  async relinkWorkflowModels(updates) {
    if (this.removed) return null;
    const token = this._preflightResetToken;
    const list = Array.isArray(updates) ? updates : (updates ? [updates] : []);
    const pendingAction = this._resolvePendingPreflightAction();
    const root = app.rootGraph ?? app.graph;
    const dirtyGraphs = new Set();
    const failures = [];
    let updatedCount = 0;

    for (const item of list) {
      const nodeId = String(item?.nodeId ?? '').trim();
      const inputName = String(item?.inputName ?? '').trim();
      const value = item?.value;
      if (!nodeId || !inputName || typeof value !== 'string' || !value.trim()) {
        failures.push(`Invalid model relink update for node ${nodeId || 'unknown'}.`);
        continue;
      }
      const { node, graph } = this._resolveWorkflowNode(nodeId);
      if (!node) {
        failures.push(`Could not find node ${nodeId} in the current workflow. Use "Jump to node" to update it on the ComfyUI canvas.`);
        continue;
      }
      const widgets = Array.isArray(node.widgets) ? node.widgets : [];
      const widget = widgets.find((w) => w?.name === inputName);
      if (!widget) {
        const label = node.title || node.type || `Node ${nodeId}`;
        failures.push(`Could not find widget "${inputName}" on ${label}. Use "Jump to node" to update it on the ComfyUI canvas.`);
        continue;
      }
      const prevValue = widget.value;
      widget.value = value;
      if (typeof widget.callback === 'function') {
        try {
          widget.callback(value, app.canvas, node, [0, 0], null);
        } catch (error) {
          widget.value = prevValue;
          const label = node.title || node.type || `Node ${nodeId}`;
          failures.push(`Could not apply "${value}" to ${label} (${inputName}): ${formatUserError(error, 'Widget callback failed.')}`);
          continue;
        }
      }
      node.setDirtyCanvas?.(true, true);
      if (graph) dirtyGraphs.add(graph);
      updatedCount += 1;
    }

    if (updatedCount > 0) {
      for (const g of dirtyGraphs) {
        g.setDirtyCanvas?.(true, true);
      }
      if (root && !dirtyGraphs.has(root)) {
        root.setDirtyCanvas?.(true, true);
      }
      app.canvas?.setDirty?.(true, true);
    }

    let report = null;
    if (updatedCount > 0) {
      try {
        const meta = this._lastObjectInfoMeta ?? await this.loadObjectInfoMetadata();
        if (this.removed || token !== this._preflightResetToken) return null;
        const snapshot = await app.graphToPrompt();
        if (this.removed || token !== this._preflightResetToken) return null;
        const id = captureTimelineId(snapshot, this.node.id, {root: this.node.graph === (app.rootGraph ?? app.graph)});
        const outputs = videoOutputs(snapshot, id, meta.outputNodes);
        const prompt = isolateVideoPrompt(snapshot, id, outputs);
        report = runModelPreflight({
          promptOutput: prompt.output,
          workflow: prompt.workflow,
          objectInfoMeta: meta,
          titleOf: (nodeId) => this.titleOf(nodeId),
        });
      } catch (error) {
        if (this.removed || token !== this._preflightResetToken) return null;
        const unavailable = createUnavailablePreflight(formatUserError(error, 'Could not run model preflight check.'));
        this._setModelPreflight(unavailable, pendingAction);
        if (failures.length > 0) {
          throw new Error(failures[0]);
        }
        return { updatedCount, report: unavailable };
      }
      if (this.removed || token !== this._preflightResetToken) return null;
      if (!report.ok) {
        this._setModelPreflight(report, pendingAction);
      } else {
        this.feedMessage = null;
        if (this._isMissingModelFailure()) {
          this.lastEndedPromptId = null;
        }
        if (typeof pendingAction === 'function') {
          this._setModelPreflight({ ...report, resolved: true }, pendingAction, { reason: 'resolved' });
        } else {
          this._setModelPreflight(null, null, { reason: 'resolved' });
        }
      }
    }

    if (failures.length > 0) {
      throw new Error(failures[0]);
    }
    return { updatedCount, report };
  }

  focusWorkflowNode(nodeId) {
    const root = app.rootGraph ?? app.graph;
    const rawId = String(nodeId ?? '').trim();
    const parts = rawId.split(':').filter(Boolean);
    if (!root || !parts.length) return false;
    const rootPart = parts[0];
    const rootNumericId = Number(rootPart);
    const outerNode = (Number.isFinite(rootNumericId) ? root.getNodeById?.(rootNumericId) : null)
      ?? root.getNodeById?.(rootPart)
      ?? null;
    const { node: resolvedNode, graph: resolvedGraph } = this._resolveWorkflowNode(rawId);
    const isNested = parts.length > 1;
    let target = resolvedNode;
    let targetGraph = resolvedGraph ?? root;
    let fellBackToOuter = false;

    if (!target) {
      if (!outerNode) return false;
      target = outerNode;
      targetGraph = root;
      fellBackToOuter = isNested;
    }

    const canvas = app.canvas;
    const shown = studio();
    if (isNested && targetGraph && targetGraph !== root) {
      let switched = false;
      if (canvas?.graph === targetGraph) {
        switched = true;
      } else if (typeof canvas?.setGraph === 'function') {
        try {
          const result = canvas.setGraph(targetGraph);
          switched = result !== false && canvas.graph === targetGraph;
        } catch {
          switched = false;
        }
      }
      if (!switched) {
        if (!outerNode) return false;
        target = outerNode;
        targetGraph = root;
        fellBackToOuter = true;
        if (canvas && canvas.graph !== root) {
          try { canvas.setGraph?.(root); } catch { /* ignore */ }
        }
      }
    } else if (canvas && targetGraph && canvas.graph !== targetGraph) {
      try {
        canvas.setGraph?.(targetGraph);
      } catch {
        /* ignore */
      }
    }

    shown.close();
    canvas?.deselectAllNodes?.();
    canvas?.selectNode?.(target);
    canvas?.centerOnNode?.(target);

    if (fellBackToOuter) {
      const label = target.title || target.type || `Node ${rootPart}`;
      const message = `Selected outer subgraph node "${label}". Open it to edit nested node ${rawId}.`;
      this.feedMessage = message;
      this.showProgress();
      app.extensionManager?.toast?.add?.({
        severity: 'info',
        summary: 'H3 Continuity Studio',
        detail: message,
        life: 5000,
      });
    }
    return true;
  }

  async retryFailedBatch() {
    if (this.project || this.feeding()) return null;
    const batch = this.serverBatch;
    if (!isBatchRecoverable(batch)) return null;
    try {
      let full = batch;
      if ((!Array.isArray(full.steps) || !full.steps.length) && typeof full.id === 'string' && full.id.trim()) {
        const loaded = await getBatch(this._batchFetch(), full.id);
        if (loaded) full = loaded;
      }
      const {mode, steps, remainingCount} = extractRetrySteps(full);
      this.feedMessage = null;
      if (mode === 'steps' && steps.length > 0) {
        await this.editor.submitSteps(steps);
        return this.serverBatch;
      }
      if (mode === 'unrendered' && remainingCount > 0) {
        await this.editor.submit(remainingCount);
        return this.serverBatch;
      }
      await this.editor.queue();
      return this.serverBatch;
    } catch (error) {
      this.feedMessage = `Could not retry batch: ${formatUserError(error, 'Try again.')}`;
      this.showProgress();
      throw error;
    }
  }

  async continueRemainingBatch() {
    if (this.project || this.feeding()) return null;
    try {
      this.feedMessage = null;
      await this.editor.queue();
      return this.serverBatch;
    } catch (error) {
      this.feedMessage = `Could not continue batch: ${formatUserError(error, 'Try again.')}`;
      this.showProgress();
      throw error;
    }
  }

  runningBridge() {
    if (this.requestedBridge != null) return this.requestedBridge;
    if (this.activeRendering?.kind === 'bridge' && this.activeRendering.id) {
      return this.activeRendering.id;
    }
    if (isBatchActive(this.serverBatch) && this.serverBatch?.current_step?.kind === 'bridge' && this.serverBatch.current_step.id) {
      return this.serverBatch.current_step.id;
    }
    return null;
  }

  runningLayer() {
    if (this.activeRendering?.kind === 'layer' && this.activeRendering.id) {
      return this.activeRendering.id;
    }
    if (isBatchActive(this.serverBatch) && this.serverBatch?.current_step?.kind === 'layer' && this.serverBatch.current_step.id) {
      return this.serverBatch.current_step.id;
    }
    return null;
  }

  runningBox() {
    if (this.runningBridge() != null) return null;
    if (this.requested != null) return this.requested;
    if (this.activeRendering && this.activeRendering.kind !== 'bridge'
      && Number.isInteger(this.activeRendering.index) && this.activeRendering.index > 0) {
      return this.activeRendering.index;
    }
    if (isBatchActive(this.serverBatch) && this.serverBatch?.current_step) {
      const step = this.serverBatch.current_step;
      if (step.kind === 'box' && Number.isInteger(step.number) && step.number > 0) return step.number;
      if (step.kind === 'layer' && Number.isInteger(step.box_number) && step.box_number > 0) return step.box_number;
    }
    return this.editor.nextBox();
  }

  titleOf(id) {
    return (app.rootGraph ?? app.graph)?.getNodeById?.(id)?.title ?? '';
  }

  nodeTypeOf(id) {
    const node = (app.rootGraph ?? app.graph)?.getNodeById?.(id);
    return node?.type ?? node?.comfyClass ?? '';
  }

  existingProjectId() {
    const widget = this.projectIdWidget ?? findWidget(this.node, 'project_id');
    return String(widget?.value ?? this.node.properties?.h3c_project_id ?? '').trim();
  }

  ensureProjectId() {
    const widget = this.projectIdWidget ?? findWidget(this.node, 'project_id');
    let id = this.existingProjectId();
    if (!id) {
      id = generateProjectId();
      if (widget) widget.value = id;
      this.node.properties ??= {};
      this.node.properties.h3c_project_id = id;
    } else if (widget && widget.value !== id) {
      widget.value = id;
    }
    return id;
  }

  projectPayload() {
    const state = this.readState();
    const title = String(state?.story?.title || '').trim()
      || String(this.projectStore?.lastLoaded?.title || '').trim()
      || String(this.sequenceName() || '').trim()
      || String(this.node.title || '').trim()
      || 'Untitled project';
    const sequence = String(this.sequenceName() || 'timeline').trim() || 'timeline';
    let timeline = {};
    try { timeline = parseJSON(this.widget.value || '{}'); } catch { timeline = {}; }
    const payload = { title, sequence, timeline };
    if (this._pendingFolder) payload.folder = this._pendingFolder;
    return payload;
  }

  mountProjectPersistence(container) {
    const bar = document.createElement('div');
    bar.style.cssText = 'font-size:11px;padding:4px 0;display:flex;gap:6px;align-items:center;flex-wrap:wrap';
    const label = document.createElement('span');
    const retryBtn = document.createElement('button');
    retryBtn.type = 'button';
    retryBtn.className = 'h3ct-button h3ct-persistence-retry';
    retryBtn.textContent = 'Retry save';
    retryBtn.hidden = true;
    const choices = document.createElement('span');
    choices.className = 'h3ct-conflict-actions';
    choices.hidden = true;
    bar.append(label, retryBtn, choices);
    container.append(bar);
    const updateLabel = (status) => {
      setText(label, status);
      const shown = studio();
      if (shown.host === this) shown.syncSaveStatus?.(status);
    };

    let mismatchProject = null;
    let conflictMode = 'workflow';
    let persistenceError = null;
    let loadToken = 0;
    let dirty = false;
    let pollTimer = null;
    let syncInFlight = null;
    let syncQueued = false;
    let syncQueuedForce = false;
    let syncQueuedTargetId = null;

    const conflictCopy = (mode = conflictMode) => (mode === 'external'
      ? {
          message: 'Story changed externally',
          keepLabel: 'Keep external changes',
          loadLabel: 'Keep my local edits',
        }
      : {
          message: 'Saved draft differs from workflow',
          keepLabel: 'Keep saved draft',
          loadLabel: 'Load from workflow',
        });

    const isMidSave = () => Boolean(
      this.projectStore._pendingPayload
      || this.projectStore._inFlightSave
      || this.projectStore._queuedPayload,
    );

    const isLocallyDirty = () => Boolean(
      dirty
      || this.editor?.hasPendingTyping
      || this.editor?.typingTimer != null
      || this.editor?.cast?.drafts?.size > 0
      || isMidSave(),
    );

    const hasPersistedProject = () => Boolean(
      this.projectStore.lastLoaded
      || (typeof this.projectStore.revision === 'number' && this.projectStore.revision > 0)
      || this.projectStore.diskSig,
    );

    const showStudioSyncNotice = (detail) => {
      const shown = studio();
      if (shown.host === this && !shown.root.hidden && detail) {
        shown.showSyncNotice?.(detail, {onDismiss: () => syncNotifier.dismiss()});
      }
    };

    const hideStudioSyncNotice = () => {
      const shown = studio();
      if (shown.host === this) shown.hideSyncNotice?.();
    };

    const syncNotifier = createExternalSyncNotifier({
      durationMs: SYNC_NOTE_MS,
      onShow: (detail) => {
        updateLabel('Synced external update');
        showStudioSyncNotice(detail);
      },
      onToast: (payload) => {
        app.extensionManager?.toast?.add?.(payload);
      },
      onExpire: () => {
        hideStudioSyncNotice();
        if (this.removed || mismatchProject || isLocallyDirty()) return;
        if (label.textContent === 'Synced external update') {
          updateLabel(this.isAutosaveEnabled() ? 'Saved' : AUTOSAVE_OFF);
        }
      },
      onClear: () => {
        hideStudioSyncNotice();
      },
    });

    const setStatusLabel = (status) => {
      syncNotifier.clear();
      updateLabel(status);
    };
    this._projectStatus = (status) => { setStatusLabel(status); };

    const showSyncedNote = (project = null) => {
      syncNotifier.notify(project);
    };

    const notifyStudioError = () => {
      const shown = studio();
      if (shown.host !== this || shown.root.hidden) return;
      if (persistenceError) {
        shown.showPersistenceErrorBanner?.({
          kind: persistenceError.kind,
          message: persistenceError.message,
          retryLabel: persistenceError.kind === 'load' ? 'Retry load' : 'Retry save',
          onRetry: () => (persistenceError?.kind === 'load' ? retryLoad() : retrySave()),
        });
      } else {
        shown.hidePersistenceErrorBanner?.();
      }
    };

    const clearPersistenceError = () => {
      persistenceError = null;
      retryBtn.hidden = true;
      retryBtn.disabled = false;
      const shown = studio();
      if (shown.host === this) shown.hidePersistenceErrorBanner?.();
    };

    const setPersistenceError = (kind, error) => {
      const rawReason = formatPersistenceError(error);
      const reason = formatUserError(error, formatUserError(rawReason)).replace(/\.+$/, '');
      const isLoad = kind === 'load';
      const message = isLoad
        ? `Failed to load project: ${reason}.`
        : `Autosave failed: ${reason}. Your unsaved changes are still in memory.`;
      const barStatus = isLoad ? `Load failed: ${reason}` : `Save failed: ${reason}`;
      persistenceError = {kind: isLoad ? 'load' : 'save', message, reason, error};
      setText(retryBtn, isLoad ? 'Retry load' : 'Retry save');
      retryBtn.hidden = false;
      retryBtn.disabled = false;
      setStatusLabel(barStatus);
      notifyStudioError();
    };

    const retrySave = async () => {
      if (this.removed) return;
      this.editor?.flushTyping?.();
      retryBtn.disabled = true;
      try {
        await saveNow();
      } catch (err) {
        if (!this.removed) setPersistenceError('save', err);
      } finally {
        if (persistenceError) retryBtn.disabled = false;
      }
    };

    const retryLoad = async () => {
      if (this.removed) return;
      retryBtn.disabled = true;
      try {
        await handle.sync();
      } finally {
        if (persistenceError) retryBtn.disabled = false;
      }
    };

    retryBtn.onclick = () => {
      if (persistenceError?.kind === 'load') retryLoad().catch(() => {});
      else retrySave().catch(() => {});
    };

    const keepBtn = document.createElement('button');
    keepBtn.type = 'button';
    keepBtn.className = 'h3ct-button h3ct-primary';
    keepBtn.textContent = 'Keep saved draft';
    keepBtn.onclick = () => {
      if (!mismatchProject) return;
      const accepted = mismatchProject;
      this.editor?.cancelPendingTyping?.();
      this.projectStore.cancelPendingSaves?.();
      mismatchProject = null;
      dirty = false;
      choices.hidden = true;
      clearPersistenceError();
      this.applyLoadedProject(accepted, {preserveSelection: true, resetHistory: true});
      const shown = studio();
      if (shown.host === this) shown.hideConflictBanner();
      setStatusLabel(this.isAutosaveEnabled() ? 'Saved' : AUTOSAVE_OFF);
    };
    const loadBtn = document.createElement('button');
    loadBtn.type = 'button';
    loadBtn.className = 'h3ct-button';
    loadBtn.textContent = 'Load from workflow';
    loadBtn.onclick = () => {
      this.editor?.flushTyping?.();
      mismatchProject = null;
      choices.hidden = true;
      const shown = studio();
      if (shown.host === this) shown.hideConflictBanner();
      this.projectStore.saveNow({ ...this.projectPayload(), force: true }).then((res) => {
        if (isTrackLockedSaveResult(res)) {
          showTrackLockedSaveNotice(res);
          return;
        }
        if (typeof res?.revision === 'number') {
          this.node.properties ??= {};
          this.node.properties.h3c_project_revision = res.revision;
          if (res.revision >= 1 && this._pendingFolder) {
            this._currentFolder = this._pendingFolder;
            this._pendingFolder = null;
          }
        }
        if (!this.projectStore._pendingPayload && !this.projectStore._queuedPayload) dirty = false;
        clearPersistenceError();
      }).catch((err) => {
        if (!this.removed) setPersistenceError('save', err);
      });
    };
    choices.append(keepBtn, loadBtn);

    const isTrackLockedSaveResult = (res) => Boolean(
      res && (res.trackLocked || res.error_code === 'track_locked' || res.code === 'track_locked'),
    );

    const showTrackLockedSaveNotice = (res) => {
      const trackName = res?.track_name
        || res?.details?.track_name
        || res?.track_id
        || res?.details?.track_id
        || 'a locked track';
      const detail = `Save blocked: "${trackName}" is locked. Unlock the track or reload the project to continue.`;
      setStatusLabel('Track locked');
      if (typeof this.showStatusToast === 'function') {
        this.showStatusToast(detail, { error: true });
      } else {
        this.showToast?.(detail);
      }
      const shown = studio();
      if (shown.host === this && typeof shown.showStatusToast === 'function') {
        shown.showStatusToast(detail, { error: true });
      }
      return detail;
    };

    const notifyStudioConflict = () => {
      const shown = studio();
      if (shown.host === this && !shown.root.hidden && mismatchProject) {
        const copy = conflictCopy();
        shown.showConflictBanner({
          message: copy.message,
          keepLabel: copy.keepLabel,
          loadLabel: copy.loadLabel,
          onKeepSaved: () => keepBtn.onclick(),
          onLoadWorkflow: () => loadBtn.onclick(),
        });
      }
    };

    const showConflict = (project, mode = 'workflow') => {
      clearPersistenceError();
      mismatchProject = project;
      conflictMode = mode;
      const copy = conflictCopy(mode);
      keepBtn.textContent = copy.keepLabel;
      loadBtn.textContent = copy.loadLabel;
      setStatusLabel(copy.message);
      choices.hidden = false;
      notifyStudioConflict();
    };

    let resolvingUnbound = false;

    const applyInitialLoadedProject = (loaded, token) => {
      if (this.removed || token !== loadToken) return;
      const revNow = this.node.properties?.h3c_project_revision ?? null;
      const check = this.projectStore.checkMismatch(this.widget.value, revNow, loaded?.project);
      if (check.mismatch && loaded?.project) {
        const diskStrictlyNewer = typeof revNow === 'number'
          && typeof loaded.project.revision === 'number'
          && loaded.project.revision > revNow;
        if (diskStrictlyNewer && !isLocallyDirty()) {
          this.applyLoadedProject(loaded.project, {preserveSelection: true, note: 'Synced external update', resetHistory: true});
          showSyncedNote(loaded.project);
        } else {
          showConflict(loaded.project, 'workflow');
        }
      } else {
        if (typeof loaded?.project?.revision === 'number') {
          this.node.properties ??= {};
          this.node.properties.h3c_project_revision = loaded.project.revision;
        }
        setStatusLabel(this.isAutosaveEnabled() ? 'Saved' : AUTOSAVE_OFF);
      }
    };

    const loadCurrent = () => {
      const token = ++loadToken;
      const existingId = this.existingProjectId();
      const canvasRev = this.node.properties?.h3c_project_revision ?? null;
      mismatchProject = null;
      conflictMode = 'workflow';
      dirty = false;
      choices.hidden = true;
      if (!existingId) {
        const seq = String(this.sequenceName() || '').trim();
        if (isMatchableWorkflowSequence(seq)) {
          resolvingUnbound = true;
          return resolveUnboundWorkflowProject(this, seq, {
            isCurrent: () => !this.removed && token === loadToken,
            findWidget,
            onResolved: (loaded) => applyInitialLoadedProject(loaded, token),
            onUnmatched: (pid) => {
              this.projectStore.bind(pid, typeof canvasRev === 'number' ? canvasRev : undefined);
              setStatusLabel(this.isAutosaveEnabled() ? '' : AUTOSAVE_OFF);
            },
          }).finally(() => {
            if (token === loadToken) resolvingUnbound = false;
          });
        }
        const pid = this.ensureProjectId();
        this.projectStore.bind(pid, typeof canvasRev === 'number' ? canvasRev : undefined);
        // Freshly generated random project_id cannot exist on disk yet — skip the guaranteed 404 fetch.
        setStatusLabel(this.isAutosaveEnabled() ? '' : AUTOSAVE_OFF);
        return Promise.resolve();
      }
      const pid = this.ensureProjectId();
      this.projectStore.bind(pid, typeof canvasRev === 'number' ? canvasRev : undefined);
      return (async () => {
        try {
          const loaded = await this.projectStore.loadProject(pid);
          if (this.removed || token !== loadToken) return;
          clearPersistenceError();
          applyInitialLoadedProject(loaded, token);
        } catch (err) {
          if (this.removed || token !== loadToken) return;
          if (isProjectNotFoundError(err)) {
            // First time this project_id is opened: not yet persisted on disk.
            clearPersistenceError();
            setStatusLabel(this.isAutosaveEnabled() ? '' : AUTOSAVE_OFF);
          } else {
            setPersistenceError('load', err);
          }
        }
      })();
    };

    const runExternalSync = async ({forceLoad = false, targetProjectId = null} = {}) => {
      if (this.removed || this.project || this.projectLoading || this.projectStore._inFlightSave) return {status: 'skipped'};
      await ready;
      if (this.removed || this.project || this.projectLoading || this.projectStore._inFlightSave) return {status: 'skipped'};
      return syncExternalProjectUpdate(this, {
        forceLoad,
        targetProjectId,
        isDirty: () => isLocallyDirty(),
        hasConflict: () => Boolean(mismatchProject),
        conflictProject: () => mismatchProject,
        onApplied: (project) => {
          dirty = false;
          mismatchProject = null;
          choices.hidden = true;
          showSyncedNote(project);
        },
        onUnchanged: () => {
          if (mismatchProject) {
            mismatchProject = null;
            choices.hidden = true;
            const shown = studio();
            if (shown.host === this) shown.hideConflictBanner();
            setStatusLabel(this.isAutosaveEnabled() ? 'Saved' : AUTOSAVE_OFF);
          }
        },
        onConflict: (project) => {
          showConflict(project, 'external');
        },
      });
    };

    const syncExternalUpdate = ({forceLoad = false, targetProjectId = null} = {}) => {
      if (this.removed || this.project) return Promise.resolve({status: 'skipped'});
      if (syncInFlight) {
        syncQueued = true;
        syncQueuedForce = syncQueuedForce || forceLoad;
        if (targetProjectId) syncQueuedTargetId = targetProjectId;
        return syncInFlight;
      }
      const run = (async () => {
        try {
          return await runExternalSync({forceLoad, targetProjectId});
        } finally {
          syncInFlight = null;
          if (syncQueued && !this.removed && !this.project) {
            const nextForce = syncQueuedForce;
            const nextTargetId = syncQueuedTargetId;
            syncQueued = false;
            syncQueuedForce = false;
            syncQueuedTargetId = null;
            syncExternalUpdate({forceLoad: nextForce, targetProjectId: nextTargetId}).catch(() => {});
          }
        }
      })();
      syncInFlight = run;
      return run;
    };

    const isStudioOpenForHost = () => {
      const shown = studio();
      return shown.host === this && !shown.root.hidden;
    };

    const clearPoll = () => {
      if (pollTimer !== null) {
        clearTimeout(pollTimer);
        pollTimer = null;
      }
    };

    const schedulePoll = () => {
      clearPoll();
      if (this.removed || this.project || document.hidden || !isStudioOpenForHost()) return;
      pollTimer = setTimeout(async () => {
        pollTimer = null;
        if (this.removed || this.project || document.hidden || !isStudioOpenForHost()) return;
        if (!isMidSave() && !this.projectLoading && hasPersistedProject()) {
          await syncExternalUpdate({forceLoad: false}).catch(() => {});
        }
        schedulePoll();
      }, EXTERNAL_POLL_MS);
    };

    let initialLoadTriggered = false;
    let resolveInitialReady;
    let ready = new Promise((resolve) => { resolveInitialReady = resolve; });
    queueMicrotask(() => {
      if (initialLoadTriggered || this.removed) {
        resolveInitialReady?.();
        return;
      }
      initialLoadTriggered = true;
      loadCurrent().finally(() => resolveInitialReady?.());
    });

    const saveNow = async ({throwOnConflict = false} = {}) => {
      if (this.removed) return;
      if (mismatchProject) {
        notifyStudioConflict();
        if (throwOnConflict) throw new Error('Resolve the saved draft conflict before switching stories.');
        return;
      }
      const pidNow = this.ensureProjectId();
      if (this.projectStore.projectId !== pidNow) {
        const revNow = this.node.properties?.h3c_project_revision ?? null;
        this.projectStore.bind(pidNow, typeof revNow === 'number' ? revNow : undefined);
      }
      let res;
      try {
        res = await this.projectStore.saveNow(this.projectPayload());
      } catch (err) {
        if (!this.removed) setPersistenceError('save', err);
        throw err;
      }
      if (isTrackLockedSaveResult(res)) {
        const msg = showTrackLockedSaveNotice(res);
        if (throwOnConflict) throw new Error(msg);
      } else if (res?.conflict && res.project && sameExternalProjectState(this, res.project)) {
        const appliedId = res.project.id || pidNow;
        this.projectStore.bind(appliedId, res.project.revision, res.project.disk_sig);
        this.projectStore.lastLoaded = res.project;
        if (typeof res.project.revision === 'number') {
          this.node.properties ??= {};
          this.node.properties.h3c_project_revision = res.project.revision;
          if (res.project.revision >= 1 && this._pendingFolder) {
            this._currentFolder = this._pendingFolder;
            this._pendingFolder = null;
          }
        }
        if (!this.projectStore._pendingPayload && !this.projectStore._queuedPayload) dirty = false;
        clearPersistenceError();
        setStatusLabel(this.isAutosaveEnabled() ? 'Saved' : AUTOSAVE_OFF);
      } else if (res?.conflict && res.project) {
        showConflict(res.project, 'external');
        if (throwOnConflict) throw new Error('Resolve the saved draft conflict before switching stories.');
      } else if (typeof res?.revision === 'number') {
        this.node.properties ??= {};
        this.node.properties.h3c_project_revision = res.revision;
        if (res.revision >= 1 && this._pendingFolder) {
          this._currentFolder = this._pendingFolder;
          this._pendingFolder = null;
        }
        if (!this.projectStore._pendingPayload && !this.projectStore._queuedPayload) dirty = false;
        clearPersistenceError();
      }
    };

    const onBlur = () => {
      if (!this.isAutosaveEnabled() || this.removed || mismatchProject) return;
      if (this.projectStore._pendingPayload) {
        saveNow().catch((err) => {
          if (!this.removed) setPersistenceError('save', err);
        });
      }
    };
    const onProjectUpdated = (event) => {
      if (this.removed || this.project) return;
      if (!shouldSyncProjectEvent(event?.detail, this.projectStore, this.sequenceName())) return;
      syncExternalUpdate({
        forceLoad: true,
        targetProjectId: event?.detail?.project_id || null,
      }).catch(() => {});
    };
    const onWindowFocus = () => {
      if (this.removed || this.project || document.hidden) return;
      syncNotifier.flushDeferred();
      if (!isMidSave() && !this.projectLoading && hasPersistedProject()) {
        syncExternalUpdate({forceLoad: false}).catch(() => {});
      }
      schedulePoll();
    };
    const onVisibilityChange = () => {
      if (this.removed || this.project) return;
      if (document.hidden) {
        clearPoll();
      } else {
        syncNotifier.flushDeferred();
        if (!isMidSave() && !this.projectLoading && hasPersistedProject()) {
          syncExternalUpdate({forceLoad: false}).catch(() => {});
        }
        if (!this.stillTimer) this.recoverStills();
        if (!this.referenceTimer) this.recoverReferences();
        this.syncServerBatch().catch(() => {});
        this.continuousExportClient?.reconcile?.().catch(() => {});
        schedulePoll();
      }
    };
    const unloadGuard = bindPersistenceUnloadGuard({
      target: window,
      isDirty: () => !this.removed && isLocallyDirty(),
      hasSaveError: () => !this.removed && persistenceError?.kind === 'save',
      canFlushKeepalive: () => !this.removed && !mismatchProject && this.isAutosaveEnabled(),
      onKeepaliveFlush: () => {
        this.editor?.flushTyping?.();
        const pidNow = this.ensureProjectId();
        if (this.projectStore.projectId !== pidNow) {
          const revNow = this.node.properties?.h3c_project_revision ?? null;
          this.projectStore.bind(pidNow, typeof revNow === 'number' ? revNow : undefined);
        }
        this.projectStore.flushKeepalive?.(this.projectPayload());
      },
    });
    document.addEventListener('focusout', onBlur, true);
    api.addEventListener('h3c-project-updated', onProjectUpdated);
    window.addEventListener('focus', onWindowFocus);
    document.addEventListener('visibilitychange', onVisibilityChange);

    const handle = {
      bar,
      get ready() { return ready; },
      get hasConflict() { return Boolean(mismatchProject); },
      get hasError() { return Boolean(persistenceError); },
      get persistenceError() { return persistenceError; },
      get isDirty() { return isLocallyDirty(); },
      hasUnsavedChanges: () => isLocallyDirty(),
      hasPersistedProject,
      syncPolling: () => {
        if (isStudioOpenForHost()) schedulePoll();
        else clearPoll();
      },
      statusText: () => label.textContent,
      syncConflictBanner: () => notifyStudioConflict(),
      syncErrorBanner: () => notifyStudioError(),
      clearError: () => clearPersistenceError(),
      syncNoticeBanner: () => {
        if (syncNotifier.activeMessage) showStudioSyncNotice(syncNotifier.activeMessage);
      },
      syncExternalUpdate: (opts) => syncExternalUpdate(opts),
      onAutosaveChanged: (enabled) => {
        if (mismatchProject) return;
        if (!enabled) {
          setStatusLabel(AUTOSAVE_OFF);
        } else if (handle.isDirty) {
          handle.changed();
        } else {
          setStatusLabel('Saved');
        }
      },
      cancelPending: () => {
        this.editor?.cancelPendingTyping?.();
        this.projectStore.cancelPending?.();
        mismatchProject = null;
        dirty = false;
        choices.hidden = true;
        clearPersistenceError();
        const shown = studio();
        if (shown.host === this) shown.hideConflictBanner();
      },
      clearConflict: () => {
        mismatchProject = null;
        dirty = false;
        choices.hidden = true;
        clearPersistenceError();
        setStatusLabel(this.isAutosaveEnabled() ? 'Saved' : AUTOSAVE_OFF);
        const shown = studio();
        if (shown.host === this) shown.hideConflictBanner();
      },
      sync: () => {
        initialLoadTriggered = true;
        const next = loadCurrent();
        ready = next;
        next.finally(() => resolveInitialReady?.());
        return next;
      },
      changed: () => {
        if (this.removed) return;
        if (resolvingUnbound) {
          dirty = true;
          ready.then(() => { if (!this.removed && dirty) handle.changed(); }).catch(() => {});
          return;
        }
        const payload = this.projectPayload();
        if (!hasPersistedProject() && isBlankProjectDraft(payload)) {
          dirty = false;
          setStatusLabel(this.isAutosaveEnabled() ? '' : AUTOSAVE_OFF);
          return;
        }
        const pidNow = this.ensureProjectId();
        const last = this.projectStore.lastLoaded;
        if (
          last
          && !isMidSave()
          && this.projectStore.projectId === pidNow
          && String(last.title ?? '') === String(payload.title ?? '')
          && String(last.sequence ?? '') === String(payload.sequence ?? '')
          && canonicalJson(last.timeline ?? {}) === canonicalJson(payload.timeline ?? {})
        ) {
          return;
        }
        dirty = true;
        if (!this.isAutosaveEnabled()) { setStatusLabel(AUTOSAVE_OFF); return; }
        if (mismatchProject) return;
        if (this.projectStore.projectId !== pidNow) {
          const revNow = this.node.properties?.h3c_project_revision ?? null;
          this.projectStore.bind(pidNow, typeof revNow === 'number' ? revNow : undefined);
        }
        this.projectStore.scheduleSave(payload).then((res) => {
          if (isTrackLockedSaveResult(res)) {
            showTrackLockedSaveNotice(res);
          } else if (res?.conflict && res.project && sameExternalProjectState(this, res.project)) {
            const appliedId = res.project.id || pidNow;
            this.projectStore.bind(appliedId, res.project.revision, res.project.disk_sig);
            this.projectStore.lastLoaded = res.project;
            if (typeof res.project.revision === 'number') {
              this.node.properties ??= {};
              this.node.properties.h3c_project_revision = res.project.revision;
              if (res.project.revision >= 1 && this._pendingFolder) {
                this._currentFolder = this._pendingFolder;
                this._pendingFolder = null;
              }
            }
            if (!this.projectStore._pendingPayload && !this.projectStore._queuedPayload) dirty = false;
            clearPersistenceError();
            setStatusLabel(this.isAutosaveEnabled() ? 'Saved' : AUTOSAVE_OFF);
          } else if (res?.conflict && res.project) {
            showConflict(res.project, 'external');
          } else if (typeof res?.revision === 'number') {
            this.node.properties ??= {};
            this.node.properties.h3c_project_revision = res.revision;
            if (res.revision >= 1 && this._pendingFolder) {
              this._currentFolder = this._pendingFolder;
              this._pendingFolder = null;
            }
            if (!this.projectStore._pendingPayload && !this.projectStore._queuedPayload) dirty = false;
            clearPersistenceError();
          }
        }).catch((err) => {
          if (this.removed) return;
          setPersistenceError('save', err);
        });
      },
      flush: async ({ifDirty = false, throwOnConflict = true} = {}) => {
        await ready;
        if (this.removed) return;
        if (mismatchProject) {
          notifyStudioConflict();
          if (throwOnConflict) throw new Error('Resolve the saved draft conflict before switching stories.');
          return;
        }
        if (ifDirty && !isLocallyDirty()) {
          return;
        }
        await saveNow({throwOnConflict});
      },
      destroy: () => {
        loadToken += 1;
        clearPoll();
        syncNotifier.destroy();
        hideStudioSyncNotice();
        clearPersistenceError();
        unloadGuard.destroy();
        syncQueued = false;
        syncQueuedForce = false;
        syncQueuedTargetId = null;
        document.removeEventListener('focusout', onBlur, true);
        api.removeEventListener('h3c-project-updated', onProjectUpdated);
        window.removeEventListener('focus', onWindowFocus);
        document.removeEventListener('visibilitychange', onVisibilityChange);
        bar.remove();
      },
    };
    return handle;
  }

  _projectSwitchOptions() {
    return {
      findWidget,
      stringifyJSON,
      parseJSON,
      onSwitched: () => {
        this._resetBatchState();
        this.syncServerBatch().catch(() => {});
        const shown = studio();
        if (shown.host === this) shown.onProjectSwitched?.();
      },
    };
  }

  _bindProjectState(state) {
    bindProjectState(this, state, this._projectSwitchOptions());
  }

  async libraryRequest(path, body) {
    return sendLibraryRequest(api.fetchApi.bind(api), path, body, {parseJSON, stringifyJSON});
  }

  async handleCurrentProjectRemoved(ids, action) {
    return handleCurrentProjectRemoved(this, ids, action, this._projectSwitchOptions());
  }

  async switchProject(projectId) {
    return switchTimelineProject(this, projectId, this._projectSwitchOptions());
  }

  async createNewProject(title = '', opts = {}) {
    return createTimelineProject(this, title, {...this._projectSwitchOptions(), ...(opts && typeof opts === 'object' ? opts : {})});
  }

  applyLoadedProject(project, {preserveSelection = false, note = null, checkpoints = null, resetHistory = false} = {}) {
    if (!project || typeof project !== 'object') return;
    const prevSelectedId = preserveSelection ? (this.editor?.box?.()?.id ?? null) : null;
    const prevProjectId = this.projectStore?.projectId ?? null;
    const switchedProject = Boolean(project.id && project.id !== prevProjectId);
    if (switchedProject) {
      this._videoBuildWasBuilding = false;
      resetHostProjectClients(this);
      abortHostStoryJobs(this);
      this._resetBatchState?.();
    } else if ((project.timeline && typeof project.timeline === 'object') || typeof project.revision === 'number') {
      this.modelPreflight = null;
      this._pendingPreflightAction = null;
      this._preflightResetToken = (this._preflightResetToken || 0) + 1;
    }
    if (project.id) {
      if (project.id !== prevProjectId && !(typeof project.folder === 'string' && project.folder.trim())) {
        this._currentFolder = null;
      }
      if (this.projectIdWidget) this.projectIdWidget.value = project.id;
      this.node.properties ??= {};
      this.node.properties.h3c_project_id = project.id;
      this.projectStore.bind(project.id, project.revision, project.disk_sig, {cancelPending: true});
      this.projectStore.lastLoaded = project;
    }
    if (typeof project.revision === 'number') {
      this.node.properties ??= {};
      this.node.properties.h3c_project_revision = project.revision;
      if (project.revision >= 1) this._pendingFolder = null;
    }
    if (typeof project.folder === 'string' && project.folder.trim()) {
      this._currentFolder = project.folder.trim();
    }
    if (project.sequence && findWidget(this.node, 'name')) {
      findWidget(this.node, 'name').value = project.sequence;
    }
    if (project.timeline && typeof project.timeline === 'object') {
      this.writeTimeline(stringifyJSON(project.timeline), resetHistory, true);
    }
    if (switchedProject) {
      resetEditorForProject(this.editor);
    } else if (this.editor?.takes) {
      this.editor.takes.ticket = (this.editor.takes.ticket ?? 0) + 1;
      this.editor.takes.list = null;
      this.editor.takes.asked = null;
    }
    if (!switchedProject && prevSelectedId && this.editor) {
      const boxes = Array.isArray(project.timeline?.boxes) ? project.timeline.boxes : [];
      const nextIdx = boxes.findIndex((b) => b?.id === prevSelectedId);
      if (nextIdx >= 0) this.editor.selected = nextIdx;
    }
    try {
      this.editor.load();
    } catch (error) {
      this.handleComfyError('applyLoadedProject', error);
    }
    if (resetHistory && this.history) {
      this.activeTakes = null;
      this._desiredActiveTakes = null;
      this.history.projectIdentity = this.history.identity();
      this.history.reset(this.historyState());
      this.history.notify();
    }
    this.schedule(0);
    if (switchedProject) {
      this.syncServerBatch?.().catch?.(() => {});
    }
    this.node.setDirtyCanvas?.(true, true);
    const shown = studio();
    if (shown.host === this) {
      if (!switchedProject && preserveSelection && typeof shown.onExternalProjectSynced === 'function') {
        shown.onExternalProjectSynced(note, checkpoints);
        shown.syncModelPreflight?.();
      } else {
        shown.onProjectSwitched?.();
      }
    }
  }

  async migrateLegacyStoryOnce() {
    if (this.removed) return false;
    let readyPromise = this.saved?.ready;
    while (readyPromise) {
      try { await readyPromise; } catch { return false; }
      if (this.removed) return false;
      if (this.saved?.ready === readyPromise) break;
      readyPromise = this.saved?.ready;
    }
    if (this.saved?.hasConflict) return false;
    const legacy = this.story();
    if (!legacy?.extractLegacy || legacy.node?.properties?.h3c_story_migrated) return false;
    const hasStoryValues = (story) => Boolean(
      story && typeof story === 'object' && (
        ['title', 'premise', 'rules', 'template', 'continuity_notes'].some((k) => String(story[k] || '').trim())
        || (Array.isArray(story.idea_images) && story.idea_images.length > 0)
      ),
    );
    if (hasStoryValues(this.projectStore?.lastLoaded?.timeline?.story)) {
      if (legacy.configured) {
        legacy.node.properties ??= {};
        legacy.node.properties.h3c_story_migrated = true;
      }
      return false;
    }
    const extracted = legacy.extractLegacy();
    if (!extracted) return false;
    let doc;
    try { doc = parseJSON(this.widget.value || '{}'); } catch { return false; }
    if (!doc || typeof doc !== 'object') return false;
    let changed = false;
    const srcStory = extracted.story || {};
    const hasStoryContent = ['title', 'premise', 'rules', 'template', 'continuity_notes'].some((k) => srcStory[k])
      || (srcStory.idea_images?.length > 0);
    if (hasStoryContent) {
      doc.story ??= {};
      for (const key of ['title', 'premise', 'rules', 'template', 'continuity_notes']) {
        if (srcStory[key] && !doc.story[key]) { doc.story[key] = srcStory[key]; changed = true; }
      }
      if (srcStory.idea_images?.length && !doc.story.idea_images?.length) {
        doc.story.idea_images = structuredClone(srcStory.idea_images);
        changed = true;
      }
    }
    if (extracted.reference_descriptions && Object.keys(extracted.reference_descriptions).length) {
      doc.reference_descriptions ??= {};
      for (const [slot, entry] of Object.entries(extracted.reference_descriptions)) {
        if (!doc.reference_descriptions[slot] && entry?.text) {
          doc.reference_descriptions[slot] = structuredClone(entry);
          changed = true;
        }
      }
    }
    if (extracted.beats && Array.isArray(doc.boxes)) {
      for (const box of doc.boxes) {
        if (box?.id && extracted.beats[box.id] && !box.beat) {
          box.beat = extracted.beats[box.id];
          changed = true;
        }
      }
    }
    const rawAi = extracted.ai_settings && typeof extracted.ai_settings === 'object' ? { ...extracted.ai_settings } : null;
    if (rawAi && rawAi.base_url && !/^https?:\/\//i.test(String(rawAi.base_url).trim())) {
      const invalidLabel = String(rawAi.base_url).trim();
      delete rawAi.base_url;
      if (!rawAi.model || String(rawAi.model).trim() === invalidLabel) {
        delete rawAi.model;
      }
    }
    const hasAi = Boolean(rawAi && (rawAi.base_url || rawAi.model));
    const hasRefs = Boolean(extracted.reference_descriptions && Object.keys(extracted.reference_descriptions).length);
    const hasBeats = Boolean(extracted.beats && Object.keys(extracted.beats).length);
    if (changed || hasAi || legacy.configured) {
      legacy.node.properties ??= {};
      legacy.node.properties.h3c_story_migrated = true;
    }
    if (changed) {
      this.writeTimeline(stringifyJSON(doc), false, true);
      this.editor.load();
      this.saved.changed();
      this.schedule(0);
    }
    if (hasAi) {
      this.storyClient.loadSettings().then((res) => {
        const cur = res?.settings || {};
        if (!cur.base_url && !cur.model) {
          return this.storyClient.saveSettings(rawAi);
        }
      }).catch(() => {});
    }
    return changed || hasStoryContent || hasRefs || hasBeats || hasAi;
  }

  newProjectBusy(action = 'create') {
    const graph = app.rootGraph ?? app.graph;
    const status = this.editor?.status;
    const videoBuilding = Boolean(
      status?.video_export?.building
      || status?.delivery_video?.building
      || status?.full_video_building
      || status?.partial_video_building
      || status?.preview_video_building,
    );
    const busy = this.project?.busy || this.project?.project?.active_job || this.project?.project?.active_operation
      || Boolean(this.storyJob) || Boolean(this.checkJob) || Boolean(this.editor?.queuing)
      || Boolean(this.editor?.queueBatch) || Boolean(this.editor?.batchBusy)
      || Boolean(this.editor?.flattening) || Boolean(this.editor?.importingVideos)
      || Boolean(this.submitting) || Boolean(this.feeding?.()) || Boolean(this.feed)
      || (this.directPromptIds?.size ?? 0) > 0
      || videoBuilding
      || Boolean(this.continuousExportClient?.busy)
      || Boolean(this.referenceClient?.busy) || Boolean(this.stillBatchClient?.busy)
      || Boolean(this.stillClient?.active?.size) || Boolean(this.stillClient?.recovering)
      || Boolean(this.editor?.frameImages?.generating)
      || Boolean(this.editor?.pictures?.busy) || Boolean(this.editor?.cast?.busy)
      || (graph?._nodes ?? []).some((node) => node.h3cTimeline?.storyJob || node.h3cTimeline?.checkJob);
    if (!busy) return null;
    const verb = action === 'switch'
      ? 'switching projects'
      : action === 'delete'
        ? 'deleting a project'
        : 'creating a project';
    return `Finish or cancel Story writing/checking, or stop this workflow’s active render, video export, or Continuous Export, before ${verb}.`;
  }

  async newProject(options = {}) {
    if (this.projectLoading) throw new Error('A project is already being reset.');
    const graph = app.rootGraph ?? app.graph;
    if (this.node.graph !== graph) throw new Error('Open a root H3 workflow to start a project.');
    const cleanTitle = (typeof options === 'string' ? options : String(options?.title ?? '')).trim().slice(0, 120);
    const cleanFolder = (typeof options === 'object' && options ? String(options.folder ?? '') : '').trim() || 'General';
    const createFolder = Boolean(typeof options === 'object' && options && options.createFolder);
    const starterTemplateId = (typeof options === 'object' && options ? String(options.starterTemplateId ?? '') : '').trim();
    const check = () => {
      const reason = this.newProjectBusy('create');
      if (reason) throw new Error(reason);
      if ((app.rootGraph ?? app.graph) !== graph || this.removed) throw new Error('The open workflow changed. Open its Studio and try again.');
    };
    check();
    freshProject(this.widget.value, cleanTitle, {starterTemplateId});
    if (this.saved?.hasConflict) {
      this.saved?.syncConflictBanner?.();
      throw new Error('Resolve the saved draft conflict before creating a new project.');
    }
    this.projectLoading = true;
    try {
      flushActiveEdits(this);
      await this.saved.flush({ifDirty: true, throwOnConflict: true});
      if (this.saved?.hasConflict) {
        this.saved?.syncConflictBanner?.();
        throw new Error('Resolve the saved draft conflict before creating a new project.');
      }
      check();
      if (createFolder && cleanFolder && typeof this.libraryRequest === 'function') {
        await this.libraryRequest('/h3c/library/folders', {action: 'create', name: cleanFolder});
      }
      const fresh = freshProject(this.widget.value, cleanTitle, {starterTemplateId});
      recordStep();
      for (const [index, input] of (this.node?.inputs ?? []).entries()) {
        if (['name', 'timeline'].includes(input.widget?.name ?? input.name) && input.link != null) this.node.disconnectInput(index);
      }
      const properties = this.node.properties ??= {};
      if (this.project || properties.h3c_fork_sequence) properties.h3c_fork_sequence = fresh.name;
      delete properties.h3c_project;
      delete properties.h3c_asset_bindings;
      this.saved?.cancelPending?.();
      const newPid = generateProjectId();
      if (this.projectIdWidget) this.projectIdWidget.value = newPid;
      properties.h3c_project_id = newPid;
      delete properties.h3c_project_revision;
      this.projectStore.bind(newPid, 0);
      this._pendingFolder = cleanFolder;
      this._currentFolder = cleanFolder;
      findWidget(this.node, 'name').value = fresh.name;
      this.widget.value = fresh.timeline;
      this.configureProject();
      resetEditorForProject(this.editor);
      this.editor.load();
      this.history.reset(this.historyState());
      this.editor.markStale();
      resetHostProjectClients(this);
      this._videoBuildWasBuilding = false;
      this._resetBatchState();
      this.syncServerBatch().catch(() => {});
      this.schedule(0);
      this.showProgress();
      const shown = studio();
      shown.close();
      shown.remembered = null;
      this.openStudio('box', {link: false});
      this.node.setDirtyCanvas?.(true, true);
      recordStep();
      if (cleanTitle || starterTemplateId) {
        this.saved.changed();
        try { await this.saved.flush({ifDirty: true}); }
        catch (error) {
          const detail = formatUserError(error, 'Could not save the new project yet.');
          const postResetError = new Error(`The Timeline was reset, but is not saved yet: ${detail}`);
          postResetError.postResetSaveFailure = true;
          postResetError.cause = error;
          throw postResetError;
        }
      } else {
        this._projectStatus?.(this.isAutosaveEnabled() ? '' : AUTOSAVE_OFF);
      }
    } finally { this.projectLoading = false; }
  }

  async captureSnapshotForStory() {
    const snapshot = await app.graphToPrompt();
    const timelineId = captureTimelineId(snapshot, this.node.id, {root: this.node.graph === (app.rootGraph ?? app.graph)});
    return { snapshot: snapshot.output, workflowUi: snapshot.workflow, timelineId };
  }

  async _runStoryJob(startPromise, onProgress) {
    if (this.storyJob) throw new Error('A story job is already running.');
    const abort = new AbortController();
    this.storyAbort = abort;
    this.storyJob = { id: null, starting: true };
    this.editor?.renderHead?.();
    try {
      const started = await startPromise;
      const jobId = started?.job ?? started?.job_id ?? null;
      if (abort.signal.aborted || this.storyAbort !== abort) {
        if (jobId) this.storyClient?.cancel?.(jobId).catch?.(() => {});
        throw new Error('Story job cancelled.');
      }
      if (!jobId) throw new Error(started?.error ?? 'Story request failed to start.');
      this.storyJob = { id: jobId };
      const view = await this.storyClient.pollJob(jobId, (progressView) => {
        if (this.storyAbort !== abort) return;
        this.storyProgress = progressView?.progress ?? progressView?.message ?? '';
        onProgress?.(progressView);
      }, { signal: abort.signal });
      if (abort.signal.aborted || this.storyAbort !== abort) {
        throw new Error('Story job cancelled.');
      }
      if ((view?.state !== 'done' && view?.state !== 'partial') || !view.result) {
        throw new Error(view?.error || view?.progress || view?.message || 'Story job did not complete.');
      }
      if (view.result.timeline) {
        this.replaceTimeline(stringifyJSON(view.result.timeline));
      }
      return view.result;
    } finally {
      if (this.storyAbort === abort) {
        this.storyJob = null;
        this.storyAbort = null;
        this.storyProgress = '';
        this.editor?.renderHead?.();
      }
    }
  }

  async editStory(edit = {}, onProgress) {
    const visualBoxes = Array.isArray(edit?.visualBoxes) && edit.visualBoxes.length ? edit.visualBoxes : null;
    const hasBoxNote = Boolean(visualBoxes?.some((b) => String(b?.note ?? '').trim()));
    const text = String(edit?.text ?? '').trim();
    if (!text && !hasBoxNote) throw new Error('Type feedback describing how to revise this clip.');
    const boxId = edit?.box || this.editor?.box?.()?.id;
    if (!boxId) throw new Error('Select a clip to revise first.');
    return this.runStoryExpand(boxId, {
      force: true,
      instruction: text,
      updateCast: edit?.updateCast !== false,
      advanced: Boolean(edit?.advanced),
      ...(visualBoxes ? { visualBoxes } : {}),
      ...(edit?.chunkMediaMode ? { chunkMediaMode: edit.chunkMediaMode } : {}),
      onProgress,
    });
  }

  async runStoryOutline({
    totalSeconds = 0,
    pacing,
    clipCount,
    replaceExisting,
    updateCast = true,
    onProgress,
  } = {}) {
    await this.saved.flush();
    const { snapshot, timelineId } = await this.captureSnapshotForStory();
    const timeline = parseJSON(this.widget.value || '{}');
    const body = {
      timeline,
      total_seconds: totalSeconds,
      update_cast: updateCast !== false,
      context_frames: this.editor.host.context(),
      snapshot,
      timeline_id: timelineId,
      sequence: this.sequenceName(),
      ...(this.projectId ? { project_id: this.projectId } : {}),
    };
    if (pacing !== undefined) body.pacing = pacing;
    if (clipCount !== undefined) body.clip_count = clipCount;
    if (replaceExisting !== undefined && replaceExisting !== null) body.replace_existing = Boolean(replaceExisting);
    return this._runStoryJob(
      this.storyClient.outline(body),
      onProgress,
    );
  }

  async runStoryWrite({
    totalSeconds = 0,
    pacing,
    clipCount,
    scope = 'full',
    replaceExisting,
    advanced = false,
    updateCast = true,
    onProgress,
  } = {}) {
    await this.saved.flush();
    const { snapshot, timelineId } = await this.captureSnapshotForStory();
    const timeline = parseJSON(this.widget.value || '{}');
    const body = {
      timeline,
      total_seconds: totalSeconds,
      scope,
      update_cast: updateCast !== false,
      context_frames: this.editor.host.context(),
      snapshot,
      timeline_id: timelineId,
      sequence: this.sequenceName(),
      ...(this.projectId ? { project_id: this.projectId } : {}),
    };
    if (pacing !== undefined) body.pacing = pacing;
    if (clipCount !== undefined) body.clip_count = clipCount;
    if (replaceExisting !== undefined && replaceExisting !== null) body.replace_existing = Boolean(replaceExisting);
    if (advanced) body.advanced = true;
    return this._runStoryJob(
      this.storyClient.writeStory(body),
      onProgress,
    );
  }

  async runStoryCast({
    instruction = '',
    mode = 'sync',
    bindClips = true,
    onProgress,
  } = {}) {
    await this.saved.flush();
    const { snapshot, timelineId } = await this.captureSnapshotForStory();
    const timeline = parseJSON(this.widget.value || '{}');
    const cleanInstruction = String(instruction || '').trim();
    const body = {
      timeline,
      mode,
      bind_clips: bindClips !== false,
      snapshot,
      timeline_id: timelineId,
      sequence: this.sequenceName(),
      ...(this.projectId ? { project_id: this.projectId } : {}),
    };
    if (cleanInstruction) body.instruction = cleanInstruction;
    return this._runStoryJob(
      this.storyClient.generateCast(body),
      onProgress,
    );
  }

  async runStoryExpand(boxId, {
    force = false,
    instruction = '',
    updatePremise = false,
    updateCast = true,
    advanced = false,
    visualBoxes = null,
    chunkMediaMode = null,
    onProgress,
  } = {}) {
    await this.saved.flush();
    const { snapshot, timelineId } = await this.captureSnapshotForStory();
    const timeline = parseJSON(this.widget.value || '{}');
    const cleanInstruction = String(instruction || '').trim();
    const hasBoxes = Array.isArray(visualBoxes) && visualBoxes.length > 0;
    const body = {
      timeline,
      box_id: boxId,
      force: Boolean(force || cleanInstruction || hasBoxes),
      update_cast: updateCast !== false,
      context_frames: this.editor.host.context(),
      snapshot,
      timeline_id: timelineId,
      sequence: this.sequenceName(),
      ...(this.projectId ? { project_id: this.projectId } : {}),
    };
    if (cleanInstruction) body.instruction = cleanInstruction;
    if (updatePremise) body.update_premise = true;
    if (advanced) body.advanced = true;
    if (hasBoxes) body.visual_boxes = visualBoxes;
    if (chunkMediaMode) body.chunk_media_mode = chunkMediaMode;
    return this._runStoryJob(
      this.storyClient.expandClip(body),
      onProgress,
    );
  }

  async runStoryRipple(fromBoxId, {
    includeProtected = false,
    allLater = false,
    advanced = false,
    updateCast = true,
    allUnexpanded = false,
    onProgress,
  } = {}) {
    await this.saved.flush();
    const { snapshot, timelineId } = await this.captureSnapshotForStory();
    const timeline = parseJSON(this.widget.value || '{}');
    return this._runStoryJob(
      this.storyClient.rippleDownstream({
        timeline,
        from_box_id: fromBoxId,
        include_protected: includeProtected,
        all_later: allLater,
        update_cast: updateCast !== false,
        ...(advanced ? { advanced: true } : {}),
        ...(allUnexpanded ? { all_unexpanded: true } : {}),
        context_frames: this.editor.host.context(),
        snapshot,
        timeline_id: timelineId,
        sequence: this.sequenceName(),
        ...(this.projectId ? { project_id: this.projectId } : {}),
      }),
      onProgress,
    );
  }

  async draftBridge({
    beforeBoxId,
    afterBoxId,
    bridgeFrames,
    bridgeMode = null,
    leftFrames = null,
    rightFrames = null,
    camera = null,
    seamMode = null,
    audioMode = null,
    instruction = '',
  } = {}) {
    await this.saved.flush();
    const { snapshot, timelineId } = await this.captureSnapshotForStory();
    const timeline = parseJSON(this.widget.value || '{}');
    const cleanInstruction = String(instruction || '').trim();
    return this.storyClient.draftBridge({
      timeline,
      sequence: this.sequenceName(),
      before_box_id: beforeBoxId,
      after_box_id: afterBoxId,
      ...(bridgeMode ? { bridge_mode: bridgeMode } : {}),
      ...(Number.isInteger(bridgeFrames) && bridgeFrames > 0 ? { bridge_frames: bridgeFrames } : {}),
      ...(Number.isInteger(leftFrames) && leftFrames > 0 ? { left_frames: leftFrames } : {}),
      ...(Number.isInteger(rightFrames) && rightFrames > 0 ? { right_frames: rightFrames } : {}),
      ...(camera && typeof camera === 'object' ? { camera } : {}),
      ...(seamMode ? { seam_mode: seamMode } : {}),
      ...(audioMode ? { audio_mode: audioMode } : {}),
      ...(cleanInstruction ? { instruction: cleanInstruction } : {}),
      snapshot,
      timeline_id: timelineId,
      ...(this.projectId ? { project_id: this.projectId } : {}),
    });
  }

  async chunkEdit(payload = {}) {
    await this.saved.flush();
    const { snapshot, timelineId } = await this.captureSnapshotForStory();
    const timeline = parseJSON(this.widget.value || '{}');
    return this.storyClient.chunkEdit({
      timeline,
      sequence: this.sequenceName(),
      context_frames: this.editor.host.context(),
      snapshot,
      timeline_id: timelineId,
      ...(this.projectId ? { project_id: this.projectId } : {}),
      ...payload,
    });
  }

  async compilePatchMaskFromBoxes(payload = {}) {
    const response = await api.fetchApi('/h3c/patches/mask-from-boxes', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: stringifyJSON(payload),
    });
    let data = null;
    try {
      data = await response.json();
    } catch {
      data = null;
    }
    if (!response.ok || !data?.ok || !data.spatial_mask) {
      throw new Error(data?.error || `HTTP ${response.status}: Could not compile spatial mask from visual regions.`);
    }
    return data.spatial_mask;
  }

  async assistPromptField(payload = {}, { signal } = {}) {
    const abortErr = () => {
      if (signal?.reason instanceof Error || signal?.reason?.name === 'AbortError') return signal.reason;
      const err = new Error('Field assist request aborted.');
      err.name = 'AbortError';
      return err;
    };
    if (signal?.aborted) throw abortErr();
    const { snapshot, timelineId } = await this.captureSnapshotForStory();
    if (signal?.aborted) throw abortErr();
    return this.storyClient.assistPromptField({
      ...payload,
      snapshot,
      timeline_id: timelineId,
      ...(this.projectId ? { project_id: this.projectId } : {}),
    }, { signal });
  }

  async assistPromptBlock(payload = {}, { signal } = {}) {
    const abortErr = () => {
      if (signal?.reason instanceof Error || signal?.reason?.name === 'AbortError') return signal.reason;
      const err = new Error('Block assist request aborted.');
      err.name = 'AbortError';
      return err;
    };
    if (signal?.aborted) throw abortErr();
    const { snapshot, timelineId } = await this.captureSnapshotForStory();
    if (signal?.aborted) throw abortErr();
    return this.storyClient.assistPromptBlock({
      ...payload,
      snapshot,
      timeline_id: timelineId,
      ...(this.projectId ? { project_id: this.projectId } : {}),
    }, { signal });
  }

  async convertPrompt(payload = {}, { signal } = {}) {
    const body = { ...payload };
    if (body.mode === 'ai') {
      const { snapshot, timelineId } = await this.captureSnapshotForStory();
      body.snapshot = snapshot;
      body.timeline_id = timelineId;
      if (this.projectId) body.project_id = this.projectId;
    }
    const response = await api.fetchApi(CONVERT_PROMPT_URL, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      signal,
      body: stringifyJSON(body),
    });
    const data = await response.json().catch(() => ({ ok: false, error: `HTTP ${response.status}` }));
    if (!response.ok || data?.ok === false) {
      throw new Error(data?.error || `Prompt conversion failed (HTTP ${response.status}).`);
    }
    return data;
  }

  async flatten(body = {}) {
    await this.saved.flush();
    const response = await api.fetchApi('/h3c/timeline/flatten', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: stringifyJSON({ ...this.requestBody(), ...body }),
    });
    if (response.status === 404) throw new Error('Restart ComfyUI, then refresh this page.');
    return response.json();
  }

  async cancelStoryJob() {
    const ids = [this.storyJob?.id, this.checkJob?.id].filter(Boolean);
    this.storyAbort?.abort();
    this.checkAbort?.abort();
    await Promise.all(ids.map((id) => this.storyClient.cancel(id).catch(() => {})));
  }

  onCheckJobUpdated(jobId) {
    if (this.removed || !jobId || this.checkJob?.id !== jobId) return;
    api.fetchApi(`/h3c/story/job?id=${encodeURIComponent(jobId)}`)
      .then((res) => (res.ok ? res.json() : null))
      .then((view) => {
        if (!view || this.removed || this.checkJob?.id !== jobId) return;
        this._checkReport?.(view);
        if (view.state === 'running') this.schedule(0);
      })
      .catch(() => {});
  }

  async runCheck(boxes = null, onProgress = null) {
    if (this.checkJob) throw new Error('A continuity check is already running.');
    await this.saved.flush();
    const { snapshot, timelineId } = await this.captureSnapshotForStory();
    snapshot[timelineId].inputs.timeline = serialize(parseState(this.widget.value));
    const abort = new AbortController();
    this.checkAbort = abort;
    this.checkJob = { id: null, starting: true };
    const onStop = () => this.cancelStoryJob();
    const report = (view) => {
      if (typeof onProgress === 'function') {
        onProgress(view);
      } else {
        const shown = studio();
        if (shown.host === this && !shown.root.hidden) {
          shown.showActivity({text: view?.progress || 'Checking clip continuity…', onStop});
        }
      }
    };
    this._checkReport = report;
    try {
      let view;
      try {
        const started = await this.stillRequest('/h3c/story/check', {
          prompt: snapshot,
          timeline_id: timelineId,
          boxes,
          sequence: this.sequenceName(),
          client: api.clientId,
          ...(this.projectId ? { project_id: this.projectId } : {}),
        }, { signal: abort.signal });
        const jobId = started?.ok ? started.job : null;
        if (abort.signal.aborted || this.checkAbort !== abort) {
          if (jobId) this.storyClient?.cancel?.(jobId).catch?.(() => {});
          throw new Error('Continuity check cancelled.');
        }
        if (!started?.ok || !started.job) throw new Error(started?.error ?? 'Could not start continuity check.');
        this.checkJob = { id: started.job };
        report({ state: 'running', progress: 'Checking clip continuity…' });
        view = await this.storyClient.pollJob(started.job, report, { signal: abort.signal });
      } catch (err) {
        if (abort.signal.aborted) {
          if (this.checkAbort === abort) await this.refresh().catch(() => {});
          throw new Error('Continuity check cancelled.');
        }
        throw err;
      }
      if (abort.signal.aborted || this.checkAbort !== abort) {
        throw new Error('Continuity check cancelled.');
      }
      await this.refresh();
      if (view?.state !== 'done') throw new Error(view?.error || view?.progress || 'Continuity check failed.');
      return view.result;
    } finally {
      if (this.checkAbort === abort) {
        if (typeof onProgress !== 'function') {
          const shown = studio();
          if (shown.host === this && !shown.root.hidden) shown.hideActivity();
        }
        this.checkJob = null;
        this.checkAbort = null;
        this._checkReport = null;
        this.editor?.checks?.render();
        this.showProgress();
      }
    }
  }

  runStoryCheck(boxes = null, onProgress = null) {
    return this.runCheck(boxes, onProgress);
  }

  // Scoped stop: cancels only this sequence's server batch or direct/non-batch prompt IDs.
  // Pass {directOnly: true} to stop an active single-clip run without cancelling a paused server batch.
  async stop({directOnly = false} = {}) {
    if (this.project) throw new Error('API jobs retain their queue receipts. Follow this job in the project status.');
    if (!directOnly) this.feed?.stop();
    this.stillBatchClient?.stopAfterCurrent();
    const cancellingBatch = !directOnly && isBatchBlocking(this.serverBatch);
    const prevBatchPromptId = this.serverBatch?.current_prompt_id ?? null;
    let result;
    try {
      result = await stopScopedRuns({
        batch: directOnly ? null : this.serverBatch,
        ownPromptIds: this.directOnlyPromptIds(),
        fetchImpl: this._batchFetch(),
        directOnly,
      });
    } catch (error) {
      const detail = formatUserError(error, 'Try again.');
      this.feedMessage = cancellingBatch
        ? `Could not cancel batch: ${detail}`
        : `Could not stop render: ${detail}`;
      this.showProgress();
      if (cancellingBatch) this.syncServerBatch().catch(() => {});
      throw error;
    }
    this.feedMessage = null;
    if (result.mode === 'batch') {
      if (prevBatchPromptId) {
        this.sequencePromptIds?.delete?.(prevBatchPromptId);
        this.directPromptIds?.delete?.(prevBatchPromptId);
      }
      if (result.batch?.current_prompt_id) {
        this.sequencePromptIds?.delete?.(result.batch.current_prompt_id);
        this.directPromptIds?.delete?.(result.batch.current_prompt_id);
      }
      this.serverBatch = (result.batch && isBatchNotice(result.batch)) ? result.batch : null;
      this._refreshBatchUi();
    } else if (result.mode === 'direct') {
      for (const id of result.promptIds) {
        this.directMonitor?.untrack?.(id);
        if (watch.running && watch.promptId === id) continue;
        this.directPromptIds?.delete?.(id);
        this.sequencePromptIds?.delete?.(id);
      }
      this.showProgress();
    }
    return result;
  }

  viewUrl(file) {
    return viewUrl(file);
  }

  openStudio(page, options) {
    this.migrateLegacyStoryOnce();
    this.syncServerBatch().catch(() => {});
    this.controlsRead = null;
    const shown = studio();
    shown.cover ??= coverCanvas;
    shown.open(this, page, options);
    this.saved?.syncConflictBanner?.();
    this.saved?.syncErrorBanner?.();
    this.saved?.syncNoticeBanner?.();
    this.saved?.syncPolling?.();
    const ensureFreshStatus = () => {
      if (this.removed) return;
      if (!this.editor.status?.ok || this.editor.stale) {
        if (!this._isStatusInFlightForCurrent() && !this.timer) this.schedule(0);
      } else {
        const current = studio();
        if (current.host === this && !current.root.hidden) current.refresh();
      }
    };
    if (!this.project && !this.projectStore._inFlightSave && this.saved?.hasPersistedProject?.()) {
      this.saved?.syncExternalUpdate?.({forceLoad: false})?.then?.(ensureFreshStatus, ensureFreshStatus);
    } else {
      Promise.resolve(this.saved?.ready).then(ensureFreshStatus, ensureFreshStatus);
    }
    this.editor.frameImages.refreshControls();
  }

  // Normalized snapshot of active takes for all boxes, layers, bridges, and non-take patches in `state`, or null before initial status.
  activeTakesSnapshot(state = this.readState()) {
    const base = this._desiredActiveTakes ?? this.activeTakes;
    if (!base || typeof base !== 'object') return null;
    const lookup = (key) => {
      const val = Object.hasOwn(base, key) ? base[key] : this.activeTakes?.[key];
      return typeof val === 'string' && val ? val : null;
    };
    const snap = {};
    for (const box of state?.boxes ?? []) {
      if (!box?.id) continue;
      snap[box.id] = lookup(box.id);
      for (const layer of box.layers ?? []) {
        if (!layer?.id) continue;
        snap[`layer:${layer.id}`] = lookup(`layer:${layer.id}`);
      }
      for (const patch of box.patches ?? []) {
        if (!patch?.id || patch.kind === 'take') continue;
        snap[`patch:${patch.id}`] = lookup(`patch:${patch.id}`);
      }
    }
    for (const bridge of state?.bridges ?? []) {
      if (!bridge?.before || bridge.mode === 'replace') continue;
      snap[`bridge:${bridge.before}`] = lookup(`bridge:${bridge.before}`);
    }
    return snap;
  }

  setActiveTake(key, created) {
    if (typeof key !== 'string' || !key) return;
    const normalized = typeof created === 'string' && created ? created : null;
    if (!this.activeTakes || typeof this.activeTakes !== 'object') this.activeTakes = {};
    this.activeTakes[key] = normalized;
    if (this._desiredActiveTakes && typeof this._desiredActiveTakes === 'object') {
      this._desiredActiveTakes[key] = normalized;
    }
  }

  syncActiveTakesFromStatus(status) {
    if (!status?.ok || status.unavailable || this.history?.restoring || (this.takesClient?.pending ?? 0) > 0 || this._reconcileLoop) return;
    const raw = status.active_takes;
    if (!raw || typeof raw !== 'object') return;
    const next = {};
    for (const [key, val] of Object.entries(raw)) {
      next[key] = typeof val === 'string' && val ? val : null;
    }
    this.activeTakes = next;
    const snap = this.activeTakesSnapshot();
    if (!snap || !this.history?.patchCurrent) return;
    this.history.patchCurrent((entry) => {
      if (!entry || typeof entry !== 'object') return null;
      if (entry.active_takes == null) return {...entry, active_takes: snap};
      let updated = false;
      const merged = {...entry.active_takes};
      for (const [key, val] of Object.entries(snap)) {
        if (!Object.hasOwn(merged, key) || (merged[key] ?? null) !== val) {
          merged[key] = val;
          updated = true;
        }
      }
      return updated ? {...entry, active_takes: merged} : null;
    });
  }

  showUndoTakeNotice(text, {problem = false} = {}) {
    if (!text) return;
    if (this.editor) {
      this.editor.followNote = text;
      this.editor.renderHint?.();
    }
    const shown = studio();
    if (shown?.host === this && typeof shown.showSyncNotice === 'function') {
      shown.showSyncNotice({text});
    }
    if (problem && typeof app?.extensionManager?.toast?.add === 'function') {
      app.extensionManager.toast.add({
        severity: 'warn',
        summary: 'Undo takes',
        detail: text,
        life: 6000,
      });
    }
  }

  _normalizeTakesMap(raw) {
    if (!raw || typeof raw !== 'object') return null;
    const out = {};
    for (const [key, val] of Object.entries(raw)) {
      out[key] = typeof val === 'string' && val ? val : null;
    }
    return out;
  }

  reconcileActiveTakes(target) {
    if (!target || typeof target !== 'object' || !this.takesClient || this.project) return Promise.resolve(null);
    this._desiredActiveTakes = this._normalizeTakesMap(target);
    this._desiredVersion = (this._desiredVersion ?? 0) + 1;
    if (this._reconcileLoop) return this._reconcileLoop;
    const run = async () => {
      const targetNode = this.editor?.root;
      targetNode?.dispatchEvent?.(new CustomEvent('h3c-takes-changing', {bubbles: true}));
      let lastResult = null;
      let sentAny = false;
      try {
        while (!this.removed) {
          const passVersion = this._desiredVersion;
          const diff = activeTakesDiff(this._desiredActiveTakes, this.activeTakes);
          if (!diff) break;
          sentAny = true;
          this._reconcileTicket = (this._reconcileTicket ?? 0) + 1;
          const result = await this.takesClient.send('reconcile', {active_takes: diff});
          lastResult = result;
          if (this.removed) break;
          if (result?.ok) {
            const confirmed = (result.active_takes && typeof result.active_takes === 'object') ? result.active_takes : diff;
            const next = {...(this.activeTakes ?? {})};
            for (const [key, val] of Object.entries(confirmed)) {
              next[key] = typeof val === 'string' && val ? val : null;
            }
            this.activeTakes = next;
            if (passVersion === this._desiredVersion) {
              if (result.missing?.length) {
                const msg = reconcileMissingNote(this.editor?.state, result.missing);
                if (msg) this.showUndoTakeNotice(msg, {problem: true});
              }
              break;
            }
          } else {
            if (passVersion === this._desiredVersion) {
              if (!result?.aborted) {
                const reason = result?.error || 'Could not reconcile takes on disk.';
                this.showUndoTakeNotice(
                  result?.busy ? `Restored timeline, but takes on disk were left untouched: ${reason}` : `Restored timeline, but could not reconcile takes on disk: ${reason}`,
                  {problem: true},
                );
              }
              break;
            }
          }
        }
      } finally {
        this._reconcileLoop = null;
        this._desiredActiveTakes = null;
        targetNode?.dispatchEvent?.(new CustomEvent('h3c-takes-changed', {bubbles: true}));
      }
      if (!this.removed && sentAny) await this.refresh?.({force: true});
      return lastResult;
    };
    this._reconcileLoop = run();
    return this._reconcileLoop;
  }

  // A Timeline from a newer Studio is kept as written, or undoing back to it would drop what this one doesn't know.
  historyState() {
    const state = this.readState(), text = unknownFeatures(state).length ? this.widget.value : serialize(state);
    let parsed;
    try { parsed = parseJSON(text); } catch { parsed = parseJSON(serialize(state)); }
    return {timeline: dropReceipts(parsed),
      settings: Object.fromEntries(SETTINGS.map(name => [name, widgetValue(this.node, name)])),
      active_takes: this.activeTakesSnapshot(state)};
  }

  restoreHistory(value) {
    timelineControl(this.node, 'timeline');
    recordStep();
    const box = this.editor.box()?.id;
    for (const [name, setting] of Object.entries(value.settings)) {
      const widget = findWidget(this.node, name);
      if (widget && !isLinked(this.node, name) && setting != null) widget.value = setting;
    }
    this.writeTimeline(stringifyJSON(withLiveReceipts(value.timeline, parseState(this.widget.value))), false, true);
    this.editor.selected = Math.max(0, (value.timeline.boxes ?? []).findIndex(item => item.id === box));
    this.editor.selectedShot = 1;
    this.editor.load();
    this.node.setDirtyCanvas?.(true, true);
    if (!this.project && value.active_takes && typeof value.active_takes === 'object') {
      if (this._reconcileLoop || activeTakesDiff(value.active_takes, this.activeTakes)) {
        this.reconcileActiveTakes(value.active_takes);
      }
    }
    this.changed();
    recordStep();
  }

  jumpHistory(index) { this.history.restore(index); }
  undo() {
    const shown = studio();
    if (shown.host === this) shown.hideUndoToast?.();
    this.history.undo();
  }
  redo() { this.history.redo(); }

  // Whether a batch is queued, running, or paused (or a legacy Render is still posting runs).
  feeding() { return isBatchBlocking(this.serverBatch) || Boolean(this.feed); }

  // Whether a batch is actively queued or running (false while paused, allowing single-clip renders).
  batchActive() { return isBatchActive(this.serverBatch) || Boolean(this.feed); }

  batchState() { return this.serverBatch; }

  get feedNote() { return this.feedMessage ?? null; }

  _directProgressText(scopedWatch, {held = 0, note = null} = {}) {
    const bridgeId = scopedWatch?.running && !scopedWatch?.turn ? this.runningBridge() : null;
    if (bridgeId) {
      const boxes = this.editor?.state?.boxes ?? [];
      const idx = boxes.findIndex((b) => b.id === bridgeId);
      const num = idx >= 0 ? idx + 1 : null;
      const stage = scopedWatch.nodeId ? stageLabel(this.titleOf(scopedWatch.nodeId), this.nodeTypeOf(scopedWatch.nodeId)) : '';
      const step = scopedWatch.total > 0 ? ` · step ${scopedWatch.step} of ${scopedWatch.total}` : '';
      const now = typeof performance !== 'undefined' && typeof performance.now === 'function' ? performance.now() : Date.now();
      const elapsedMs = Number.isFinite(scopedWatch.startedAt) ? (now - scopedWatch.startedAt) : 0;
      const elapsed = elapsedMs >= 1000 ? ` · ${formatDuration(elapsedMs)}` : '';
      const etaMs = estimateRemainingMs(scopedWatch);
      const eta = etaMs != null && etaMs >= 500 ? ` · ~${formatDuration(etaMs)} left` : '';
      const waiting = Math.max(0, (scopedWatch.remaining ?? 0) - 1);
      const heldText = held > 0 ? ` · ${held} more to queue` : '';
      const noteText = note ? ` · ${note}` : '';
      return `Rendering bridge${num ? ` before clip ${num}` : ''}${stage ? ` · ${stage}` : ''}${step}${elapsed}${eta}${waiting ? ` · ${waiting} more queued` : ''}${heldText}${noteText}`;
    }
    return progressText(scopedWatch, this.runningBox(), (id) => this.titleOf(id), {held, note}, {
      nodeTypeOf: (id) => this.nodeTypeOf(id),
    });
  }

  // What Render shows beside the buttons: server batch status or prompt-scoped ComfyUI progress.
  progress() {
    const scopedWatch = this.watch();
    const note = this.feedMessage;
    if (scopedWatch.turn) {
      return progressText(scopedWatch, this.runningBox(), (id) => this.titleOf(id),
        {held: this.feed?.held ?? 0, note}, {nodeTypeOf: (id) => this.nodeTypeOf(id)});
    }
    const batchText = batchProgressText(this.serverBatch, scopedWatch, {
      titleOf: (id) => this.titleOf(id),
      nodeTypeOf: (id) => this.nodeTypeOf(id),
    });
    if (batchText) {
      if (isBatchPaused(this.serverBatch) && (scopedWatch.running || scopedWatch.failure || scopedWatch.stopped)) {
        const directText = this._directProgressText(scopedWatch, {held: this.feed?.held ?? 0, note});
        return `${directText} · ${batchText}`;
      }
      return note ? `${batchText} · ${note}` : batchText;
    }
    return this._directProgressText(scopedWatch, {held: this.feed?.held ?? 0, note});
  }

  showProgress({progressOnly = false} = {}) {
    if (this.progressFrame != null) {
      (typeof cancelAnimationFrame === 'function' ? cancelAnimationFrame : clearTimeout)(this.progressFrame);
      this.progressFrame = null;
      this._progressOnlyPending = false;
    }
    if (!progressOnly) {
      syncImageOutputs(this.node, this.editor?.state, this.editor ? this.widget.value : undefined);
    }
    if (!this.face) return;
    const editor = this.editor;
    const scopedWatch = this.watch();
    this.face.update({
      summary: editor.summaryEl.textContent,
      progress: this.progress(),
      allLabel: editor.renderButton.textContent,
      canRender: !editor.renderButton.disabled,
      canRenderNext: !editor.renderNextButton.disabled,
      canRenderAll: !editor.renderButton.disabled,
      showStory: computeStudioCapabilities(this, editor.state).showStoryTab,
      batchState: this.serverBatch,
      directRunning: Boolean(scopedWatch.running && !scopedWatch.turn),
      warn: Boolean(this.feedMessage || scopedWatch.failure) || isBatchNotice(this.serverBatch) || watchStatus(scopedWatch).warn,
      managed: Boolean(this.project),
    });
    if (this.stillBatchClient?.batch) {
      this.editor?.stillBatch?.render?.();
    }
    const shown = studio();
    if (shown.host === this) {
      if (progressOnly && typeof shown.refreshProgress === 'function') shown.refreshProgress();
      else shown.refresh();
    }
  }

  scheduleProgress({progressOnly = true} = {}) {
    if (this.removed) return;
    if (this.progressFrame != null) {
      if (!progressOnly) this._progressOnlyPending = false;
      return;
    }
    this._progressOnlyPending = Boolean(progressOnly);
    const run = () => {
      const only = Boolean(this._progressOnlyPending);
      this.progressFrame = null;
      this._progressOnlyPending = false;
      if (!this.removed) this.showProgress({progressOnly: only});
    };
    this.progressFrame = typeof requestAnimationFrame === 'function'
      ? requestAnimationFrame(run) : setTimeout(run, 16);
  }

  // An undo or redo replaces this node with a new one of the same id. The Studio closes, then moves to the new node
  // if it appears within a second, keeping the page, the selected box and its tab. It doesn't link boxes without a
  // cast, or Undo could never get past a link.
  handOver() {
    const shown = studio();
    const snapshot = shown.snapshot();
    const id = this.node.id;
    shown.close();
    const revision = shown.openRevision;
    const started = Date.now();
    const look = () => {
      if (!shown.root.hidden || shown.openRevision !== revision || Date.now() - started >= 1000) return;
      const next = (app.rootGraph ?? app.graph)?.getNodeById?.(id)?.h3cTimeline;
      if (next && next !== this && !next.removed) {
        next.openStudio('box', {link:false});
        shown.restoreSnapshot(snapshot, {link:false});
      } else if (Date.now() - started < 1000) setTimeout(look, 50);
    };
    setTimeout(look, 50);
  }

  story() {
    const input = this.node.inputs?.find(input => input.name === 'story');
    const link = linkOf(this.node.graph, input?.link);
    if (!link || !delivers(this.node.graph, link)) return null;
    return this.node.graph?.getNodeById?.(link.origin_id)?.h3cStory ?? null;
  }

  hasTextGenerator() {
    const input = this.node.inputs?.find(input => input.name === 'text_generator');
    if (input?.link == null) return false;
    const link = linkOf(this.node.graph, input.link);
    return Boolean(link && delivers(this.node.graph, link));
  }

  hasStillImageInput() {
    for (const name of ['still_image', 'still_recipe']) {
      const input = this.node.inputs?.find(slot => slot.name === name);
      if (input?.link == null) continue;
      const link = linkOf(this.node.graph, input.link);
      if (link && delivers(this.node.graph, link)) return true;
    }
    return false;
  }

  setOptionalSockets(expanded) {
    const next = Boolean(expanded);
    const result = setOptionalSocketsExpanded(this.node, next);
    this.face?.syncOptionalSockets?.(optionalSocketsExpanded(this.node));
    this.fit();
    this.node.setDirtyCanvas?.(true, true);
    return result;
  }

  revealOptionalSocket(socketName, { showAll = false } = {}) {
    if (!this.node) return false;
    if (showAll) {
      this.setOptionalSockets(true);
    } else {
      const result = revealOptionalSocketOnNode(this.node, socketName);
      if (!result?.revealed && !result?.alreadyVisible) return false;
      this.face?.syncOptionalSockets?.(optionalSocketsExpanded(this.node));
      this.fit();
      this.node.setDirtyCanvas?.(true, true);
    }
    studio().close();
    const graph = this.node.graph ?? app.rootGraph ?? app.graph;
    if (graph && app.canvas?.graph !== graph) app.canvas?.setGraph?.(graph);
    app.canvas?.deselectAllNodes?.();
    app.canvas?.selectNode?.(this.node);
    app.canvas?.centerOnNode?.(this.node);
    return true;
  }

  triggerWordsInfo() {
    return resolveTriggerWords(this.node, {
      status: this.editor?.status ?? null,
      boxId: this.editor?.box?.()?.id ?? null,
    });
  }

  hasTextAi() {
    return Boolean(this.hasTextGenerator() || this.aiHttpReady);
  }

  aiSettingsChecked() {
    return Boolean(this._aiSettingsChecked);
  }

  setAiHttpReady(ready) {
    const next = Boolean(ready);
    this._aiSettingsChecked = true;
    if (this.aiHttpReady === next) return;
    this.aiHttpReady = next;
    if (!this.removed) {
      this.face?.syncStory?.(computeStudioCapabilities(this, this.editor?.state).showStoryTab);
      this.editor?.promptForm?.render?.();
      if (typeof studio === 'function') {
        const shown = studio();
        if (shown?.host === this) {
          shown.renderNavigation?.();
        }
      }
    }
  }

  refreshTextAiStatus() {
    if (this._aiSettingsPromise) return this._aiSettingsPromise;
    const promise = Promise.resolve()
      .then(() => this.storyClient.loadSettings({
        project_id: this.projectId || undefined,
        timeline_id: this.node?.id != null ? String(this.node.id) : undefined,
      }))
      .then((res) => {
        const s = res?.settings || {};
        this.setAiHttpReady(Boolean(s.base_url?.trim() && s.model?.trim()));
        return this.aiHttpReady;
      })
      .catch(() => {
        this._aiSettingsChecked = true;
        return this.aiHttpReady;
      })
      .finally(() => {
        if (this._aiSettingsPromise === promise) this._aiSettingsPromise = null;
      });
    this._aiSettingsPromise = promise;
    return promise;
  }

  connected() {
    const graphVersion = this.node.graph?._version;
    const state = this.editor?.state;
    const text = this.widget.value;
    const rev = this.editor?.editRevision;
    const refmods = this.refmodChoices;
    const cached = this.connectedCache;
    if (cached && cached.graphVersion === graphVersion && cached.state === state
      && cached.text === text && cached.rev === rev && cached.refmods === refmods) {
      return cached.value;
    }
    const resolvedState = state ?? parseState(text);
    const value = referencePools(resolvedState, this.referenceSources(), viewUrl);
    this.connectedCache = {graphVersion, state, text, rev, refmods, value};
    if (!this.connectedFlushQueued) {
      this.connectedFlushQueued = true;
      queueMicrotask(() => {
        this.connectedFlushQueued = false;
        this.connectedCache = null;
      });
    }
    return value;
  }

  referenceSources(includeInactive = false, stateOverride) {
    const connected = connectedRefs(this.node);
    let state = stateOverride ?? this.editor?.state;
    if (!state || typeof state !== 'object') state = parseState(this.widget.value);
    for (const clip of state.audio_clips ?? []) {
      if (!clip.file) continue;
      connected.audios.push({name: clip.slot, title: clip.title || clip.file.filename,
        file: clip.file.filename, mediaFile: clip.file, audioClip: true,
        conflict: connected.audios.some(ref => ref.name === clip.slot)
          ? `@${clip.slot} has both a connected audio input and an uploaded audio clip.` : false});
    }
    for (const voice of voiceRefs(state)) {
      const existing = connected.audios.find(ref => ref.name === voice.name);
      connected.audios.push({...voice, voiceClip: true,
        conflict: existing
          ? (existing.audioClip
            ? `@${voice.name} has both an audio clip and a voice clip.`
            : `@${voice.name} has both a connected audio input and a voice clip.`)
          : false});
    }
    connected.images.push(...pictureRefs(state, viewUrl));
    for (const ref of state.refmods ?? []) {
      if (!includeInactive && (ref.strength ?? 1) <= 0) continue;
      const choice = this.refmodChoices?.find(item => item.name === ref.name && item.member === (ref.member ?? -1));
      const pool = ref.kind === 'audio' ? connected.audios : connected.images;
      const existing = pool.find(item => item.name === ref.slot);
      const conflict = existing
        ? (ref.kind === 'audio'
          ? (existing.audioClip
            ? CACHED_REF_COPY.timelineAudioConflict(ref.slot)
            : existing.voiceClip
              ? CACHED_REF_COPY.voiceClipConflict(ref.slot)
              : CACHED_REF_COPY.audioInputConflict(ref.slot))
          : (existing.studio
            ? CACHED_REF_COPY.studioPictureConflict(ref.slot)
            : CACHED_REF_COPY.imageInputConflict(ref.slot)))
        : false;
      pool.push({name: ref.slot, title: choice?.title || ref.name, refmod: true, conflict,
        preview: choice?.thumbnail ? api.apiURL(`/h3c/refmods/thumbnail?${new URLSearchParams({name: ref.name})}`) : null});
    }
    return connected;
  }

  async audioInfo(file) {
    const response = await api.fetchApi('/h3c/audio/info', {method: 'POST',
      headers: {'Content-Type': 'application/json'}, body: JSON.stringify({file})});
    if (response.status === 404) throw new Error('Restart ComfyUI to enable Timeline audio, then refresh this page.');
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || 'Could not read this audio file.');
    return result;
  }

  readOnlyError() {
    return new Error(readOnlyNote(unknownFeatures(this.readState())));
  }

  async uploadAudio(file) {
    if (this.hasUnknownFeatures()) throw this.readOnlyError();
    if (this.project) return this.uploadProjectAsset(file, 'audio');
    const body = new FormData();
    body.append('image', file);
    body.append('type', 'input');
    body.append('subfolder', 'h3_audio');
    const response = await api.fetchApi('/upload/image', {method: 'POST', body});
    if (!response.ok) throw new Error(`Could not upload audio (HTTP ${response.status}).`);
    const result = await response.json();
    const mediaFile = {filename: result.name, subfolder: result.subfolder, type: result.type};
    return {file: mediaFile, title: file.name, ...await this.audioInfo(mediaFile)};
  }

  async uploadWhisper(file, hash) {
    if (this.hasUnknownFeatures()) throw this.readOnlyError();
    return this.project ? this.uploadProjectAsset(file, 'whisper', hash) : undefined;
  }

  async importVideo(file, { boxId, seed, activateTake = true } = {}) {
    if (this.project) throw new Error('Video import is available on the H3 Timeline node’s own sequence.');
    const sequence = this.sequenceName();
    if (!sequence) throw new Error('Set a Timeline sequence name before importing videos.');
    const body = new FormData();
    body.append('sequence', sequence);
    body.append('box_id', String(boxId ?? ''));
    body.append('filename', file?.name || 'video.mp4');
    body.append('seed', String(seed ?? 0));
    body.append('video', file, file?.name || 'video.mp4');
    const response = await api.fetchApi(IMPORT_VIDEO_URL, { method: 'POST', body });
    if (response.status === 404) throw new Error('Restart ComfyUI to enable video import, then refresh this page.');
    let result = null;
    try { result = await response.json(); } catch { result = null; }
    if (!response.ok || !result?.ok) {
      throw new Error(result?.error || `Could not import ${file?.name || 'video'} (HTTP ${response.status}).`);
    }
    if (activateTake !== false && typeof result.entry?.created === 'string' && result.entry.created) {
      this.setActiveTake(result.box_id || boxId, result.entry.created);
    }
    return result;
  }

  async createSampleSequence({ boxes = null } = {}) {
    if (this.project) throw new Error('Sample sequence demo is available on the H3 Timeline node’s own sequence.');
    const sequence = this.sequenceName();
    if (!sequence) throw new Error('Set a Timeline sequence name before loading the sample sequence.');
    const response = await api.fetchApi(SAMPLE_SEQUENCE_URL, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: stringifyJSON({ name: sequence, ...(Array.isArray(boxes) ? { boxes } : {}) }),
    });
    if (response.status === 404) throw new Error('Restart ComfyUI to enable the sample sequence demo, then refresh this page.');
    let result = null;
    try { result = await response.json(); } catch { result = null; }
    if (!response.ok || !result?.ok) {
      throw new Error(result?.error || `Could not create sample sequence (HTTP ${response.status}).`);
    }
    return result;
  }

  timelineSize() {
    const width = Number(widgetValue(this.node, 'width'));
    const height = Number(widgetValue(this.node, 'height'));
    if (Number.isFinite(width) && width > 0 && Number.isFinite(height) && height > 0) {
      return [Math.round(width), Math.round(height)];
    }
    return null;
  }

  setSize(width, height) {
    const snap = (value) => Math.max(32, Math.min(16384, Math.round(Number(value) / 32) * 32));
    const w = snap(width), h = snap(height);
    if (!Number.isFinite(w) || !Number.isFinite(h)) return false;
    const widthWidget = findWidget(this.node, 'width');
    const heightWidget = findWidget(this.node, 'height');
    if (!widthWidget || !heightWidget || isLinked(this.node, 'width') || isLinked(this.node, 'height')) return false;
    widthWidget.value = w;
    heightWidget.value = h;
    this.node.setDirtyCanvas?.(true, true);
    this.settingChanged('width');
    return true;
  }

  async stillRequest(url,body,{signal}={}) {
    const response=await api.fetchApi(url,{method:'POST',headers:{'Content-Type':'application/json'},signal,
      body:stringifyJSON(url==='/prompt'?{...body,client_id:api.clientId}:body)});
    const raw=await response.text();
    try {
      return parseJSON(raw);
    } catch {
      const preview=String(raw??'').replace(/\s+/g,' ').trim().slice(0,160);
      throw Object.assign(
        new Error(`ComfyUI ${url} failed (HTTP ${response.status})${preview?`: ${preview}`:''}`),
        {status:response.status},
      );
    }
  }

  hasUnknownFeatures() {
    const text = this.widget.value;
    if (this.unknownCheck?.text === text) return this.unknownCheck.unknown;
    const unknown = unknownFeatures(this.readState()).length > 0;
    this.unknownCheck = {text, unknown};
    return unknown;
  }

  // A Timeline from a newer Studio is replaced only whole, by undo and redo: every other write is made from
  // parseState, which drops what this Studio doesn't know. Whether the text was written.
  writeTimeline(text,typing=false,whole=false,parsedState=null) {
    if(!whole&&text!==this.widget.value&&this.hasUnknownFeatures())return false;
    this.unsavedDraft=false;
    setTimelineControl(timelineControl(this.node,'timeline'),text);
    this.widget.value=text;
    if(!whole) {
      this.unknownCheck={text,unknown:false};
      this.parsed=parsedState?{text,state:parsedState}:null;
    } else {
      this.unknownCheck=null;
      this.parsed=null;
    }
    if(!typing)this.history.capture();
    return true;
  }

  // A request's result read back from the server (`recovered`) is saved as every other edit is, by Autosave; one the user
  // asked for is saved now.
  async writeStillState(state,{recovered=false}={}) {
    if(!recovered&&(this.project?.conflict||this.saved?.hasConflict)) {
      this.saved?.syncConflictBanner?.();
      throw Error('Resolve the story conflict before saving.');
    }
    if(!this.writeTimeline(serialize(state)))throw Error(readOnlyNote(unknownFeatures(this.readState())));
    this.node.setDirtyCanvas?.(true,true);
    this.editor.load();this.saved.changed();
    if(!recovered)await this.saved.flush();
  }

  // Asked by each Render button on every redraw; reading the graph's wiring takes ~15 ms on a large workflow. The answer
  // stands while the graph's version (bumped by every node or link added, removed or connected) is the same, and for at
  // most VIDEO_ANSWER_MS; a graph without a version is asked again after each redraw.
  hasVideoOutput() {
    const versions=[app.rootGraph??app.graph,this.node.graph].map(graph=>graph?._version),versioned=versions.every(Number.isFinite),
      key=versions.join('/'),now=performance.now();
    if(this.videoAnswer!==undefined&&versioned&&key===this.videoKey&&now-this.videoAt<VIDEO_ANSWER_MS)return this.videoAnswer;
    this.videoAnswer=this.findVideoOutput();this.videoKey=key;this.videoAt=now;
    if(!versioned)queueMicrotask(()=>{this.videoAnswer=undefined;});
    return this.videoAnswer;
  }

  findVideoOutput() {
    const pending=[this.node],seen=new Set();let direct=false;
    while(pending.length) {
      const node=pending.pop();if(!node||seen.has(node)||node.mode===2)continue;seen.add(node);
      if(['H3C_SaveSegment','SaveVideo','VHS_VideoCombine'].includes(node.type)){direct=true;break;}
      for(const port of node.outputs??[])for(const id of port.links??[]) {
        const link=node.graph?.links?.get?.(id)??node.graph?.links?.[id];
        if(link)pending.push(node.graph.getNodeById(link.target_id));
      }
    }
    const graph=app.rootGraph??app.graph,{nested,signature}=graphWiring(graph);
    if(!nested)return direct;
    if(signature!==this.videoCapabilityKey&&!this.videoCapabilityPreparing) {
      this.videoCapabilityKey=signature;this.videoCapabilityPreparing=true;
      app.graphToPrompt().then(snapshot=>{
        if(this.removed)return;
        const id=captureTimelineId(snapshot,this.node.id,{root:this.node.graph===graph});
        this.videoCapability=compiledVideoOutput(snapshot,id);this.videoAnswer=undefined;
      }).catch(()=>{this.videoCapability=false;this.videoAnswer=undefined;}).finally(()=>{this.videoCapabilityPreparing=false;if(!this.removed)this.editor.render();});
    }
    return signature===this.videoCapabilityKey&&this.videoCapability!=null?this.videoCapability:direct;
  }

  hasClipLoraRouter() {
    const versions=[app.rootGraph??app.graph,this.node.graph].map(graph=>graph?._version),versioned=versions.every(Number.isFinite),
      key=versions.join('/'),now=performance.now();
    if(this.routerAnswer!==undefined&&versioned&&key===this.routerKey&&now-this.routerAt<VIDEO_ANSWER_MS)return this.routerAnswer;
    this.routerAnswer=this.findClipLoraRouterStatus();this.routerKey=key;this.routerAt=now;
    if(!versioned)queueMicrotask(()=>{this.routerAnswer=undefined;});
    return this.routerAnswer;
  }

  findClipLoraRouterStatus() {
    const direct=findClipLoraRouter(this.node);
    const graph=app.rootGraph??app.graph,{nested,signature}=graphWiring(graph);
    if(!nested)return direct;
    if(signature!==this.routerCapabilityKey&&!this.routerCapabilityPreparing) {
      this.routerCapabilityKey=signature;this.routerCapabilityPreparing=true;
      app.graphToPrompt().then(snapshot=>{
        if(this.removed)return;
        const id=captureTimelineId(snapshot,this.node.id,{root:this.node.graph===graph});
        this.routerCapability=compiledClipLoraRouter(snapshot,id);this.routerAnswer=undefined;
      }).catch(()=>{this.routerCapability=false;this.routerAnswer=undefined;}).finally(()=>{this.routerCapabilityPreparing=false;if(!this.removed)this.editor.render();});
    }
    return signature===this.routerCapabilityKey&&this.routerCapability!=null?this.routerCapability:direct;
  }

  wireClipLoraRouter() {
    const rootGraph=app.rootGraph??app.graph;
    const result=wireClipLoraRouterGraph(this.node,{
      graph:this.node.graph,
      rootGraph,
      undoStep:()=>this.editor?.host?.undoStep?.(),
      notify:(payload)=>{app.extensionManager?.toast?.add?.(payload);},
    });
    this.routerAnswer=undefined;
    this.routerCapabilityKey=undefined;
    if(!this.removed)this.editor?.render?.();
    return result;
  }

  referenceContext() {return stringifyJSON([this.node.graph?.id,findWidget(this.node,'name')?.value,this.project?.project?.sequence,!!this.removed]);}
  referenceState() {return parseState(this.widget.value);}
  // The Timeline parsed once per text, shared by readers that never change it (they copy before editing).
  readState() {
    const text=this.widget.value;
    if(this.parsed?.text!==text)this.parsed={text,state:parseState(text)};
    return this.parsed.state;
  }
  async referenceSnapshot(timeline=this.widget.value) {
    const snapshot=await app.graphToPrompt();
    const id=captureTimelineId(snapshot,this.node.id,{root:this.node.graph===(app.rootGraph??app.graph)});
    const body=captureStillBody(snapshot,id,{});body.timeline=timeline;body.workflow.api[id].inputs.timeline=timeline;return body;
  }
  async referenceCatalog() {
    const result=await this.stillRequest('/h3c/reference-assets/catalog',await this.referenceSnapshot());
    if(!result.ok)throw Error(result.error??'Could not read reference assets.');return result.assets;
  }
  async referenceReadiness(boxId) {return requiredAssets(this.referenceState(),boxId,await this.referenceCatalog());}
  async prepareReference(request) {
    const snapshot=await app.graphToPrompt();
    const id=captureTimelineId(snapshot,this.node.id,{root:this.node.graph===(app.rootGraph??app.graph)});
    const recipe=captureRecipe(snapshot,id);if(!recipe)throw unwiredSocketError('still_image','referenceGeneration');
    const body=captureStillBody(snapshot,id,{...request,request_id:request.request_id??crypto.randomUUID(),recipe});
    if(this.project?.project){body.name=this.project.project.sequence;body.workflow.api[id].inputs.name=body.name;}
    const result=await this.stillRequest('/h3c/reference-assets/prepare',body);
    if(!result.ok)throw Error(result.error??'Could not prepare the reference.');return {...result,request:body};
  }

  async stillPromptInstructions() {
    if (cachedStillPromptInstructions !== null) return cachedStillPromptInstructions;
    if (stillPromptInstructionsPromise) return stillPromptInstructionsPromise;
    const pending = stillPromptInstructionsPromise = (async () => {
      const answer = await this.stillRequest('/h3c/still-prompts/instructions', {});
      if (!answer.ok) throw Error(answer.error ?? 'Could not read still prompt instructions.');
      cachedStillPromptInstructions = answer.instructions;
      return answer.instructions;
    })().finally(() => {
      if (stillPromptInstructionsPromise === pending) stillPromptInstructionsPromise = null;
    });
    return pending;
  }

  async prepareStillPrompts(instructions,onProgress) {
    if(this.stillPromptPolling||this.stillPromptJob?.starting)throw Error('Still prompt preparation is already running.');
    await this.saved.ready;await this.saved.flush();
    if(this.project?.conflict)throw Error('Resolve project edits before preparing prompts.');
    const context=this.referenceContext(),line=this.widget.value;
    const frames=this.editor.host.context(),references=this.connected().images;
    const captured=stillPromptSource(parseState(line),instructions,frames,references);
    const check=()=>{
      if(this.removed||context!==this.referenceContext()||!sameStillPromptSource(captured,stillPromptSource(parseState(this.widget.value),instructions,this.editor.host.context(),this.connected().images)))
        throw Error('The Timeline changed during prompt preparation; current edits were preserved.');
    };
    const snapshot=await app.graphToPrompt();check();
    const id=captureTimelineId(snapshot,this.node.id,{root:this.node.graph===(app.rootGraph??app.graph)});
    snapshot.output[id].inputs.timeline=serialize(parseState(line));
    this.stillPromptPolling=true;let terminal=false;
    try {
      if(!this.stillPromptJob?.id) {
        check();this.stillPromptJob={starting:true};
        const started=await this.stillRequest('/h3c/still-prompts/prepare',{prompt:snapshot.output,timeline_id:id,
          instructions,context_frames:frames,references,source:captured});
        if(!started.ok){this.stillPromptJob=null;throw Error(started.error??'Could not start still prompt preparation.');}
        this.stillPromptJob={id:started.job};
      }
      let missed=0;
      while(true) {
        const query=new URLSearchParams({id:this.stillPromptJob.id});let view;
        try {
          const response=await api.fetchApi('/h3c/story/job?'+query);view=await response.json();missed=0;
        } catch(error) {
          if(++missed>=3)throw Error('ComfyUI is not answering. Resume this preparation to recover its result; no new batch was submitted.');
          onProgress?.('Reconnecting to the existing preparation…');await new Promise(resolve=>setTimeout(resolve,900));continue;
        }
        if(view.source&&!sameStillPromptSource(view.source,captured)) {
          terminal=view.state!=='running';
          if(!terminal)await this.cancelStillPrompts();
          throw Error('The earlier preparation used a different Timeline. Its result was preserved; prepare the current prompts again.');
        }
        if(view.state==='running') {
          if(!this.removed&&context===this.referenceContext())onProgress?.(view.progress??'Preparing still prompts…');
          await new Promise(resolve=>setTimeout(resolve,900));continue;
        }
        terminal=['done','failed','cancelled','interrupted','partial','unknown'].includes(view.state);
        if(view.state!=='done'||!view.result)throw Error(view.error??view.progress??'Still prompt preparation was interrupted.');
        check();
        if(!sameStillPromptSource(view.result.source,captured))throw Error('Prepared prompts do not match the captured Timeline.');
        return view.result;
      }
    } finally {
      const job=this.stillPromptJob?.id;this.stillPromptPolling=false;
      if(terminal){this.stillPromptJob=null;}
      else if(this.stillPromptJob?.starting)this.stillPromptJob=null;
    }
  }

  async cancelStillPrompts() {
    const job=this.stillPromptJob?.id;
    if(job)await this.stillRequest('/h3c/story/cancel',{job});
  }
  async generateReference(key,options) {
    const result=await this.referenceClient.generateAsset(key,options);this.recoverReferences();return result;
  }
  async approveReference(request) {return applyReferenceApproval(this.referenceHost,request);}
  async approveReferences(approvals) {return applyReferenceApprovals(this.referenceHost,approvals);}
  recoverImageResult(promptId) {
    if(this.removed||!promptId)return;
    const state=this.readState();
    const pending=receipt=>receipt.prompt_id===promptId&&!receipt.historical&&!['complete','failed','cancelled'].includes(receipt.state);
    const myId=this.projectStore?.clientId??'';
    const scheduleKind=(receipts,run)=>{
      const hits=receipts.filter(pending);
      if(!hits.length)return;
      const allForeign=Boolean(myId)&&hits.every(r=>r.owner_client_id&&r.owner_client_id!==myId);
      if(allForeign) {
        if(document.hidden)return;
        setTimeout(()=>{if(!this.removed&&!document.hidden)run();},FOREIGN_RECOVER_DELAY_MS);
        return;
      }
      run();
    };
    scheduleKind(preparationOf(state).requests,()=>this.recoverReferences());
    scheduleKind(state.still_requests??[],()=>{this.recoverStills();this.stillBatchClient?.notifySettled(promptId);});
  }
  async recoverReferences() {
    clearTimeout(this.referenceTimer);this.referenceTimer=null;
    try{await this.referenceClient.recover();}catch(error){const panel=this.editor.cast.preparation;if(panel){panel.message=error.message;panel.render();}}
    const waiting=preparationOf(this.readState()).requests.filter(r=>!r.historical&&!['complete','failed','cancelled'].includes(r.state));
    if(!this.removed&&waiting.length) {
      const myId=this.projectStore?.clientId??'';
      const allForeign=Boolean(myId)&&waiting.every(r=>r.owner_client_id&&r.owner_client_id!==myId);
      if(allForeign&&document.hidden)return;
      const delay=allForeign?FOREIGN_RECHECK_MS:(waiting.some(r=>r.state!=='unknown')?3000:UNKNOWN_RECHECK_MS);
      this.referenceTimer=setTimeout(()=>this.recoverReferences(),delay);
    }
  }
  async reuseReferenceScene(key,source) {
    const before=this.widget.value,context=this.referenceContext(),rows=await this.referenceCatalog();
    if(before!==this.widget.value||context!==this.referenceContext())throw Error('The scene changed before reference reuse.');
    const target=rows.find(r=>r.key===key),origin=rows.find(r=>r.key===source);
    const candidate=origin?.candidates.find(c=>c.id===origin.approved?.candidate_id);
    if(!target||target.role!=='scene_layout'||origin?.status!=='approved'||!candidate)throw Error('Select an approved composed scene.');
    const state=this.referenceState(),preparation=state.reference_preparation??=preparationOf(state);
    let row=preparation.assets.find(r=>r.key===key);if(!row)preparation.assets.push(row=structuredClone(target));
    const copy={...structuredClone(candidate),id:'reuse:'+crypto.randomUUID(),input_fingerprint:target.input_fingerprint,
      provenance:{...candidate.provenance,reused_asset:source,reused_revision:origin.approved.revision}};
    row.candidates.push(copy);await this.writeStillState(state);
    return this.approveReference({asset_key:key,candidate_id:copy.id,expected_revision:row.approved?.revision??0});
  }

  async openStillGenerator() {
    const snapshot=await app.graphToPrompt();
    const id=captureTimelineId(snapshot,this.node.id,{root:this.node.graph===(app.rootGraph??app.graph)});
    const recipe=captureRecipe(snapshot,id);if(!recipe)throw unwiredSocketError('still_image','stillGeneratorSettings');
    const root=app.rootGraph??app.graph,rootId=recipe.output[0].split(':')[0];
    const node=root.getNodeById(rootId);if(!node)throw Error('The connected generator is missing.');
    studio().close();if(app.canvas.graph!==root)app.canvas.setGraph(root);
    app.canvas.deselectAllNodes();app.canvas.selectNode(node);app.canvas.centerOnNode(node);
  }

  // stillControls and stillSources are asked as the Studio draws a clip; the workflow is serialized after that draw shows.
  // A sources load the panel replaced in the meantime (a graph load redraws it once per link) stops there.
  // The still panel asks as it opens a clip (see STILL_QUIET_MS). Asks made while one waits share its reading.
  touch() {this.touchedAt=performance.now();}

  // Resolves once nothing has opened a clip in the panel for STILL_QUIET_MS; rejects when `signal` aborts or the node goes.
  settled(signal) {
    return new Promise((resolve,reject)=>{
      const check=()=>{
        if(signal?.aborted)return reject(signal.reason);
        if(this.removed)return reject(new DOMException('The Timeline was removed.','AbortError'));
        const wait=(this.touchedAt??-Infinity)+STILL_QUIET_MS-performance.now();
        if(wait>0)setTimeout(check,wait);else resolve();
      };
      check();
    });
  }

  // What stillTimelineBody finds in the compiled workflow, read from the node when its name, text and context frames are its own
  // widgets on an active node of the root graph, which the compiled workflow could only copy. Null when it has to be compiled
  // (a linked input, a muted or bypassed node, a subgraph).
  literalTimelineBody(request) {
    const node=this.node,graph=app.rootGraph??app.graph;
    if(node.graph!==graph||node.mode===MUTED||node.mode===BYPASSED||isLinked(node,'timeline'))return null;
    const {name,timeline,settings}=this.requestBody(),frames=settings.context_frames;
    if(name==null||frames==null||typeof name==='object'||typeof frames==='object'||typeof timeline!=='string')return null;
    return {...structuredClone(request),name,timeline,settings:{context_frames:frames}};
  }

  stillControls() {
    if(this.controlsRead)return this.controlsRead;
    const read=this.controlsRead=(async()=>{
      await this.settled();await afterPaint();
      this.controlsRead=null;
      // Without a connected still recipe or still_image workflow there is nothing to read; compiling the workflow would only say so.
      if(this.node.graph===(app.rootGraph??app.graph)&&this.node.mode!==MUTED&&this.node.mode!==BYPASSED&&!isLinked(this.node,'still_recipe')&&!isLinked(this.node,'still_image'))return null;
      const snapshot=await app.graphToPrompt();
      const id=captureTimelineId(snapshot,this.node.id,{root:this.node.graph===(app.rootGraph??app.graph)});
      const recipe=captureRecipe(snapshot,id);
      return recipe?{...recipeControls(snapshot,recipe),seedScope:recipe.adapter==='pixels'&&!compiledVideoOutput(snapshot,id)?'box':'native'}:null;
    })();
    read.catch(()=>{if(this.controlsRead===read)this.controlsRead=null;});
    return read;
  }

  stillBatch() { return this.stillBatchClient?.batch ?? null; }
  stillBatchOutcome() { return this.stillBatchClient?.lastOutcome ?? null; }
  stillBatchBusy() { return Boolean(this.stillBatchClient?.busy); }
  stillBatchLock() { return this.stillBatchClient?.recoveryLock ?? null; }
  startStillBatch(items, options) { return this.stillBatchClient.run(items, options); }
  stopStillBatch() { this.stillBatchClient?.stopAfterCurrent(); }
  retryStillBatch() { return this.stillBatchClient?.retry(); }
  skipStillBatchItem() { return this.stillBatchClient?.skip(); }
  cancelStillBatch() { return this.stillBatchClient?.cancel(); }

  async generateStill(request) {
    if(this.editor?.promptDraftsReady?.()===false)throw new Error('Finish or discard the unsaved prompt fields before generating.');
    const receipt=await this.stillClient.generate(request);
    this.recoverStills();return receipt;
  }

  async recoverStills() {
    clearTimeout(this.stillTimer);this.stillTimer=null;
    try {await this.stillClient.recover();} catch(error) {this.editor.frameImages.note(error.message);}
    const waiting=this.readState().still_requests?.filter(item=>!['complete','failed','cancelled'].includes(item.state));
    if(!this.removed && waiting?.length) {
      const myId=this.projectStore?.clientId??'';
      const allForeign=Boolean(myId)&&waiting.every(r=>r.owner_client_id&&r.owner_client_id!==myId);
      if(allForeign&&document.hidden)return;
      const delay=allForeign?FOREIGN_RECHECK_MS:(waiting.some(item=>item.state!=='unknown')?3000:UNKNOWN_RECHECK_MS);
      this.stillTimer=setTimeout(()=>this.recoverStills(),delay);
    }
  }

  async stillSources(request,{signal}={}) {
    await this.settled(signal);
    await afterPaint();
    signal?.throwIfAborted();
    let body=this.literalTimelineBody(request);
    if(!body) {
      const snapshot=await app.graphToPrompt();
      signal?.throwIfAborted();
      const id=captureTimelineId(snapshot,this.node.id,{root:this.node.graph===(app.rootGraph??app.graph)});
      body=stillTimelineBody(snapshot,id,request);
    }
    if(this.project?.project) body.name=this.project.project.sequence;
    return this.stillRequest('/h3c/stills/sources',body,{signal});
  }

  async prepareStill(request) {
    const snapshot=await app.graphToPrompt();
    const id=captureTimelineId(snapshot,this.node.id,{root:this.node.graph===(app.rootGraph??app.graph)});
    const recipe=captureRecipe(snapshot,id);
    if (!recipe) throw unwiredSocketError('still_image', 'stillPreparation');
    const body=captureStillBody(snapshot,id,{...request,request_id:request.request_id ?? crypto.randomUUID(),recipe});
    if(this.project?.project) {
      body.name=this.project.project.sequence;
      body.workflow.api[id].inputs.name=body.name;
    }
    const result=await this.stillRequest('/h3c/stills/prepare',body);
    if (!result.ok) throw new Error(result.error ?? 'Could not prepare the still recipe.');
    return {...result,request:body};
  }

  async extractPatchFrame(body) {
    const req = this.requestBody();
    const result = await this.stillRequest('/h3c/patches/extract-frame', {
      name: body?.name || req.name,
      timeline: body?.timeline || req.timeline,
      box: body?.box,
      frame: body?.frame,
    });
    if (!result?.ok) throw new Error(result?.error ?? 'Could not extract clip frame.');
    return result;
  }

  async importGuide(file) {
    const body = new FormData();body.append('image',file);
    const response = await api.fetchApi('/h3c/stills/import',{method:'POST',body});
    const result = await response.json();
    if (!response.ok || !result.ok) throw new Error(result.error ?? 'Could not import the guide.');
    this.node.properties??={};
    const guides=this.node.properties.h3c_manual_guides??=[];
    if(!guides.some(guide=>JSON.stringify(guide)===JSON.stringify(result.file)))guides.push(structuredClone(result.file));
    return result.file;
  }

  awaitWithSignal(promise, signal) {
    if (!signal) return promise;
    if (signal.aborted) return Promise.reject(signal.reason ?? new DOMException('Aborted', 'AbortError'));
    return new Promise((resolve, reject) => {
      const onAbort = () => reject(signal.reason ?? new DOMException('Aborted', 'AbortError'));
      signal.addEventListener('abort', onAbort, {once: true});
      promise.then(
        (value) => { signal.removeEventListener('abort', onAbort); resolve(value); },
        (error) => { signal.removeEventListener('abort', onAbort); reject(error); },
      );
    });
  }

  async readBoundary(boxId, {signal} = {}) {
    for (let attempt=0;attempt<3;attempt++) {
      signal?.throwIfAborted();
      const body=this.requestBody(), snapshot=stringifyJSON(body), revision=this.project?.project?.revision;
      const state=parseJSON(body.timeline), index=state.boxes?.findIndex(box=>box.id===boxId);
      if (index==null || index<0) throw new Error('The target clip was removed.');
      const ids=[state.boxes[index-1]?.id,boxId].filter(Boolean);
      let status;
      if (this.project) {
        const current=await this.project.refresh();
        signal?.throwIfAborted();
        if (this.project.conflict) throw new Error('The attached project changed. Resolve its edits before accepting a guide.');
        status=current.status;
      } else if (!this.editor.stale && this.editor.status?.ok && !this.editor.status.unavailable && this.statusSnapshot===snapshot) {
        status=this.editor.status;
      } else if (this.statusInFlight?.snapshot===snapshot) {
        status=await this.awaitWithSignal(this.statusInFlight.promise, signal);
        signal?.throwIfAborted();
      } else {
        const response=await api.fetchApi(STATUS_URL,{method:'POST',headers:{'Content-Type':'application/json'},
          signal, body:stringifyJSON({...body,follow:false})});
        signal?.throwIfAborted();
        status=await response.json();
      }
      if (!status?.ok) throw new Error(status?.error ?? 'Could not read saved boundary takes.');
      const found=await Promise.all(ids.map(async id=>[id,await this.takesClient.send('list',{box:id},{signal})]));
      signal?.throwIfAborted();
      if (found.some(([,list])=>list?.aborted)) throw signal?.reason ?? new DOMException('Aborted', 'AbortError');
      if (snapshot!==stringifyJSON(this.requestBody()) || revision!==this.project?.project?.revision) continue;
      const failed=found.find(([,list])=>!list.ok);
      if (failed) throw new Error(failed[1].error ?? 'Could not read archived boundary takes.');
      return boundarySnapshot(state,boxId,status,Object.fromEntries(found.map(([id,list])=>[id,list.box])));
    }
    throw new Error('The Timeline changed while reading saved takes. Try accepting the guide again.');
  }

  async uploadPicture(file) {
    if (this.project) return this.uploadProjectAsset(file, 'picture');
    const body = new FormData();
    body.append('image', file);
    body.append('type', 'input');
    body.append('subfolder', 'h3_pictures');
    const response = await api.fetchApi('/upload/image', {method: 'POST', body});
    if (!response.ok) throw new Error(`Could not upload the picture (HTTP ${response.status}).`);
    const result = await response.json();
    return {file: {filename: result.name, subfolder: result.subfolder, type: result.type}};
  }

  async uploadReference(file,kind) {
    if(kind==='image')return this.uploadPicture(file);
    if(kind==='audio'||kind==='video_audio')return this.uploadAudio(file);
    if(kind!=='video')throw new Error('Choose an image, video or audio reference.');
    if(this.project)return this.uploadProjectAsset(file,'video');
    const body=new FormData();body.append('image',file);body.append('type','input');body.append('subfolder','h3_references');
    const response=await api.fetchApi('/upload/image',{method:'POST',body});
    if(!response.ok)throw new Error(`Could not upload the video (HTTP ${response.status}).`);
    const result=await response.json();
    return {file:{filename:result.name,subfolder:result.subfolder,type:result.type}};
  }

  async describeImage(action,ref,text) {
    const body={action,text};
    const source=ref=> {
      if(ref?.mediaFile) {
        const file=ref.mediaFile;
        return {file:{filename:file.filename,subfolder:file.subfolder??'',type:file.type??'input'}};
      }
      if(ref?.refmod) {
        const mod=effectiveRefmods(this.editor.state,{includeDisabled:true}).find(item=>item.slot===ref.name);
        if(mod)return {refmod:{name:mod.name,member:mod.member??-1,description:mod.description}};
      }
      return {};
    };
    Object.assign(body,source(ref));
    if(action==='clear_all')body.images=this.editor.referenceOptions().filter(ref=>ref.name.startsWith('image'))
      .map(ref=>({slot:ref.name,...source(ref)}));
    if(['resolve','regenerate'].includes(action)) {
      const snapshot=await app.graphToPrompt().catch(()=>null);
      if(snapshot?.output) {
        const id=captureTimelineId(snapshot,this.node.id,{root:this.node.graph===(app.rootGraph??app.graph)});
        body.prompt=snapshot.output;body.timeline_id=String(id);
      }
    }
    const response=await api.fetchApi('/h3c/images/description',{method:'POST',
      headers:{'Content-Type':'application/json'},body:stringifyJSON(body)});
    if(response.status===404)throw new Error('Restart ComfyUI, then refresh this page to enable image descriptions.');
    const result=await response.json();
    if(!response.ok||!result.ok)throw new Error(result.error??'Could not update the image description.');
    return result;
  }

  async loadRefmods() {
    const response = await api.fetchApi('/h3c/refmods');
    if (response.status === 404) throw new Error(CACHED_REF_COPY.routeUnavailableError);
    const result = await response.json().catch(() => null);
    if (!response.ok) throw new Error(result?.error || CACHED_REF_COPY.loadLibraryError(response.status));
    if (!Array.isArray(result?.entries)) throw new Error(CACHED_REF_COPY.invalidLibraryError);
    this.refmodChoices = result.entries;
    this.connectedCache = null;
    this.editor.renderRefmods();
    this.editor.render();
  }

  async loadLoras() {
    const response = await api.fetchApi('/h3c/loras');
    if (response.status === 404) throw new Error('The LoRA library route is unavailable. Restart ComfyUI, then refresh.');
    const result = await response.json().catch(() => null);
    if (!response.ok) throw new Error(result?.error || `Could not read installed LoRAs (HTTP ${response.status}).`);
    const list = Array.isArray(result?.loras)
      ? result.loras.filter((item) => typeof item === 'string' && item)
      : Array.isArray(result?.entries)
        ? result.entries.map((item) => item?.name).filter((item) => typeof item === 'string' && item)
        : [];
    this.loraChoices = list;
    this.continuityWeights = freezeContinuityWeights(result?.continuity_weights);
    if (!this.editor?._loraLoadPromise) {
      if (typeof this.editor?._refreshLoraInspectors === 'function') {
        this.editor._refreshLoraInspectors();
      } else if (!this.editor?._destroyed) {
        this.editor?.chain?.render?.();
        this.editor?.renderClipLorasSection?.();
        if (this.editor?.selectedIds?.size > 1) this.editor?.bulkInspector?.render?.();
      }
    }
    return list;
  }

  handleComfyError(phase, error) {
    const detail = error?.message ? String(error.message) : String(error ?? 'Unknown Timeline error');
    console.error(`[H3C Timeline] Error during ${phase} (isolated from ComfyUI):`, error);
    try {
      this.face?.showError?.(`${phase}: ${detail}`);
    } catch { /* never let fallback UI reporting throw back into ComfyUI */ }
  }

  chain(widget, extra) {
    if (!widget) return;
    const previous = widget.callback;
    const host = this;
    widget.callback = function (...args) {
      const result = previous?.apply(this, args);
      try {
        extra();
      } catch (error) {
        host.handleComfyError(`widget:${widget.name ?? 'unknown'}`, error);
      }
      return result;
    };
  }

  hook(name, extra) {
    const previous = this.node[name];
    const host = this;
    this.node[name] = function (...args) {
      const result = previous?.apply(this, args);
      try {
        extra(...args);
      } catch (error) {
        host.handleComfyError(name, error);
      }
      return result;
    };
  }

  relayout() {
    const node = this.node;
    if (!node.size || typeof node.computeSize !== 'function') return;
    const needed = Number(node.computeSize()?.[1]) || 0;
    if (needed > node.size[1] + 1) node.setSize?.([node.size[0], needed]);
    node.setDirtyCanvas?.(true, true);
  }

  // Nodes saved with the full editor on them shrink to the face; the width stays.
  fit() {
    const node = this.node;
    if (!node.size || typeof node.computeSize !== 'function') return;
    const needed = Number(node.computeSize()?.[1]) || 0;
    if (needed && node.size[1] > needed) node.setSize?.([node.size[0], needed]);
  }

  replaceTimeline(text) {
    if (!this.writeTimeline(text)) throw Error(readOnlyNote(unknownFeatures(this.readState())));
    this.editor.load();
    this.saved.changed();
    this.schedule(0);
    this.node.setDirtyCanvas?.(true, true);
  }

  _confirmDialogContainer() {
    const shown = studio();
    return shown?.host === this && shown?.root?.isConnected ? shown.root : document.body;
  }

  async confirmAudioUnlock() {
    if (this.hasUnknownFeatures()) return false;
    const options={title:'Return to continuous audio?',message:'Clip-specific gaps and audio ordering will be removed.'};
    return app.extensionManager?.dialog?.confirm?.(options) ?? openConfirmDialog({
      title: options.title,
      message: options.message,
      confirmLabel: 'Return to continuous audio',
      cancelLabel: 'Cancel',
      danger: true,
      container: this._confirmDialogContainer(),
    });
  }

  async prepareRegeneration(box, count, rebuild) {
    if (this.preflightPromise) return this.preflightPromise;
    const controller = this.preflightAbort = new AbortController();
    const run = (async () => {
      if(this.project) await this.project.save();
      else await this.saved.flush({ifDirty: true});
      controller.signal.throwIfAborted();
      const id=this.editor.state.boxes[box-1]?.id;
      const body=this.project?{name:this.project.project.sequence,
        timeline:stringifyJSON(this.project.project.inspection.timeline),settings:this.project.project.inspection.settings}:this.requestBody();
      if(!this.project) {
        body.editor={project_id:this.ensureProjectId(),node:String(this.node.id)};
        if(Object.values(body.settings).some(value=>value==null)) {
          const snapshot=await app.graphToPrompt();
          controller.signal.throwIfAborted();
          body.workflow=snapshot.output;
          body.timeline_node=captureTimelineId(snapshot,this.node.id,{root:this.node.graph===(app.rootGraph??app.graph)});
        }
      }
      return confirmRegeneration({body,box:id,count,rebuild,signal:controller.signal,
        snapshot:()=>stringifyJSON([this.requestBody(),this.project?.project?.revision]),
        request:(url,payload,options)=>this.stillRequest(url,payload,options),
        confirm:options=>app.extensionManager?.dialog?.confirm?.(options)??openConfirmDialog({
          title: options.title,
          message: options.message,
          confirmLabel: options.confirmLabel ?? 'Regenerate',
          cancelLabel: options.denyLabel ?? 'Cancel',
          danger: true,
          container: this._confirmDialogContainer(),
        })});
    })();
    this.preflightPromise = run;
    try { return await run; } finally {
      if (this.preflightPromise === run) this.preflightPromise = null;
      if (this.preflightAbort === controller) this.preflightAbort = null;
    }
  }

  async batchPreflight({includeAll = false} = {}) {
    if (this.project) await this.project.save();
    else await this.saved.flush({ifDirty: true});
    const body = this.project
      ? {
          name: this.project.project.sequence,
          timeline: stringifyJSON(this.project.project.inspection.timeline),
          settings: this.project.project.inspection.settings,
        }
      : this.requestBody();
    if (includeAll) body.include_all = true;
    const captureSnapshot = () => stringifyJSON([this.requestBody(), this.project?.project?.revision]);
    let snapshot = captureSnapshot();
    if (Object.values(body.settings).some((value) => value == null)) {
      const graphSnapshot = await app.graphToPrompt();
      body.workflow = graphSnapshot.output;
      body.timeline_node = captureTimelineId(graphSnapshot, this.node.id, {root: this.node.graph === (app.rootGraph ?? app.graph)});
    }
    const plan = await this.stillRequest('/h3c/timeline/batch-plan', body);
    return {
      plan,
      get snapshot() { return snapshot; },
      isUnchanged: () => captureSnapshot() === snapshot,
      refreshSnapshot: () => { snapshot = captureSnapshot(); },
    };
  }

  async estimateVram({prompt = null, partialExecutionTargets = null, workload = null, timing = null} = {}) {
    let activePrompt = prompt;
    if (!activePrompt) {
      try {
        const graphSnapshot = await app.graphToPrompt();
        activePrompt = graphSnapshot?.output ?? null;
      } catch {
        activePrompt = null;
      }
    }
    return fetchVramEstimate({
      prompt: activePrompt,
      partialExecutionTargets,
      workload,
      timing,
      fetchImpl: (url, init) => api.fetchApi(url, init),
    });
  }

  async releaseLocalLlm() {
    return releaseLocalLlm({
      fetchImpl: (url, init) => api.fetchApi(url, init),
    });
  }

  loadObjectInfoMetadata({ force = false } = {}) {
    if (force) {
      this._objectInfoMetaPromise = null;
      this._outputNodeDefinitionsPromise = null;
    }
    if (!this._objectInfoMetaPromise) {
      const promise = (async () => {
        const response = await api.fetchApi('/object_info');
        if (!response || response.ok === false) {
          throw new Error(`Failed to load /object_info (${response?.status ?? 'error'}).`);
        }
        const raw = await response.json();
        if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
          throw new Error('Invalid /object_info response.');
        }
        const meta = extractObjectInfoMetadata(raw);
        this._lastObjectInfoMeta = meta;
        return meta;
      })().catch((error) => {
        if (this._objectInfoMetaPromise === promise) {
          this._objectInfoMetaPromise = null;
        }
        this._outputNodeDefinitionsPromise = null;
        throw error;
      });
      this._objectInfoMetaPromise = promise;
    }
    return this._objectInfoMetaPromise;
  }

  loadOutputNodeDefinitions({ force = false } = {}) {
    if (force) {
      this._outputNodeDefinitionsPromise = null;
    }
    if (!this._outputNodeDefinitionsPromise) {
      const promise = this.loadObjectInfoMetadata({ force }).then((meta) => meta.outputNodes).catch((error) => {
        if (this._outputNodeDefinitionsPromise === promise) {
          this._outputNodeDefinitionsPromise = null;
        }
        throw error;
      });
      this._outputNodeDefinitionsPromise = promise;
    }
    return this._outputNodeDefinitionsPromise;
  }

  async _prepareValidatedVideoGraph({ pendingAction = null, skipPreflight = false, skipIfUnavailable = false } = {}) {
    let meta = null;
    let objectInfoError = null;
    try {
      meta = await this.loadObjectInfoMetadata();
    } catch (error) {
      objectInfoError = error;
    }
    if (objectInfoError && !skipPreflight && !skipIfUnavailable) {
      this._setModelPreflight(createUnavailablePreflight(objectInfoError?.message ?? String(objectInfoError)), pendingAction);
      throw Object.assign(
        objectInfoError instanceof Error ? objectInfoError : new Error(String(objectInfoError)),
        { preflightBlocked: true },
      );
    }
    const snapshot = await app.graphToPrompt();
    const id = captureTimelineId(snapshot, this.node.id, {root: this.node.graph === (app.rootGraph ?? app.graph)});
    const definitions = meta?.outputNodes
      ?? this._lastObjectInfoMeta?.outputNodes
      ?? fallbackOutputNodeDefinitions(snapshot);
    if (!this.project && this.projectStore.projectId) {
      this.projectStore.saveWorkflowSnapshot(snapshot.workflow, snapshot.output).catch(() => {});
    }
    const outputs = videoOutputs(snapshot, id, definitions);
    const prompt = isolateVideoPrompt(snapshot, id, outputs);
    if (meta && !skipPreflight) {
      const report = runModelPreflight({
        promptOutput: prompt.output,
        workflow: prompt.workflow,
        objectInfoMeta: meta,
        titleOf: (nodeId) => this.titleOf(nodeId),
      });
      if (!report.ok) {
        this._setModelPreflight(report, pendingAction);
        return { blocked: true };
      }
      const shownForPreflight = studio();
      if (shownForPreflight.host === this) {
        shownForPreflight.onModelPreflightResult?.(report, { reason: 'ok' });
      }
    }
    if (this.modelPreflight) {
      this._setModelPreflight(null, null, { reason: meta && !skipPreflight ? 'resolved' : null });
    }
    return { blocked: false, snapshot, id, definitions, outputs, prompt };
  }

  async captureBatchGraph({ pendingAction = null, skipPreflight = false, skipIfUnavailable = false } = {}) {
    const prepared = await this._prepareValidatedVideoGraph({ pendingAction, skipPreflight, skipIfUnavailable });
    if (prepared.blocked) return { preflightBlocked: true };
    const { id, outputs, prompt } = prepared;
    const target = prompt.output[id];
    if (typeof target?.inputs?.timeline !== 'string') {
      throw new Error('The Timeline clips must be editable here to run a server batch.');
    }
    const rawCtx = target.inputs.context_frames;
    let contextFrames = null;
    if (!Array.isArray(rawCtx)) {
      const literalCtx = rawCtx === undefined ? widgetValue(this.node, 'context_frames') : rawCtx;
      if (typeof literalCtx === 'number' && Number.isInteger(literalCtx) && literalCtx >= 0) {
        contextFrames = literalCtx;
      } else if (typeof literalCtx === 'string' && /^\s*\d+\s*$/.test(literalCtx)) {
        contextFrames = Number.parseInt(literalCtx, 10);
      }
    }
    return {
      prompt: prompt.output,
      outputs,
      workflow: prompt.workflow,
      timeline_node: id,
      base_timeline: target.inputs.timeline,
      context_frames: contextFrames,
    };
  }

  // `layer` / `patch` render one of a clip's other videos or patches; `options` carries `{ flatten, seedOverride, deferFullVideo }`.
  async queue(count, box, bridge, receipt, layer = null, patch = null, options = {}) {
    if(this.editor?.promptDraftsReady?.()===false)throw new Error('Finish or discard the unsaved prompt fields before generating.');
    const opts = options ?? {};
    const skipPreflight = Boolean(opts._skipPreflight);
    const skipIfUnavailable = Boolean(opts._skipIfUnavailable);
    const cleanOpts = { ...opts };
    delete cleanOpts._skipPreflight;
    delete cleanOpts._skipIfUnavailable;
    const isServerBatch = !this.project
      && count >= 2
      && box == null
      && bridge == null
      && layer == null
      && patch == null
      && cleanOpts.flatten == null;
    if (isServerBatch) {
      if (this.feeding()) throw new Error('A batch is already queued, running, or paused. Resume or cancel it first.');
    } else if (this.batchActive()) {
      throw new Error('A server batch is running. Pause it first, or wait for it to finish.');
    }
    if (this.project && (layer != null || patch != null || cleanOpts.flatten != null)) throw new Error("Managed jobs can't render clip videos, patches, or GPU flattens yet. "
      + 'Render this Timeline from its node in ComfyUI.');
    this.submitting = true;
    this.requested = box ?? null;
    this.requestedBridge = bridge ?? null;
    this.feedMessage = null;
    this.lastEndedPromptId = null;
    const retryPending = (override = {}) => this.queue(count, box, bridge, receipt, layer, patch, {
      ...cleanOpts,
      _skipPreflight: Boolean(override.skipPreflight),
      _skipIfUnavailable: Boolean(override.skipIfUnavailable),
    });
    const one = cleanOpts.flatten != null ? 'one flattened clip' : patch != null ? 'one patch' : layer != null ? 'one video' : bridge != null ? 'one bridge' : 'one clip';
    try {
      if (this.project) return await this.project.render({count: box == null && bridge == null ? 1 : count,
        boxId: box != null ? this.editor.state.boxes[box - 1]?.id : undefined, bridgeId: bridge, receipt});
      if (isServerBatch) {
        const seq = this.sequenceName();
        if (!seq) throw new Error('Give this Timeline a sequence name before running a batch.');
        this._dismissBatchNotice();
        await this.saved.flush?.({ifDirty: true});
        const graph = await this.captureBatchGraph({
          pendingAction: retryPending,
          skipPreflight,
          skipIfUnavailable,
        });
        if (graph?.preflightBlocked) return { preflightBlocked: true };
        const steps = Array.from({length: count}, (_, i) => ({
          kind: 'next',
          label: `Run ${i + 1}`,
          defer_full_video: i < count - 1,
        }));
        const batch = await createBatch(this._batchFetch(), {
          sequence: seq,
          project_id: this.projectId || '',
          title: this.title(),
          mode: 'unrendered',
          steps,
          ...graph,
        });
        this.serverBatch = batch;
        this._refreshBatchUi();
        return batch;
      }
      this._lastDirectRender = {
        kind: 'queue',
        args: [count, box, bridge, receipt, layer, patch, cleanOpts],
      };
      const prepared = await this._prepareValidatedVideoGraph({
        pendingAction: retryPending,
        skipPreflight,
        skipIfUnavailable,
      });
      if (prepared.blocked) {
        this.requested = null;
        this.requestedBridge = null;
        return { preflightBlocked: true };
      }
      const definitions = prepared.definitions;
      let initialGraph = prepared;
      const post = () => {
        const prebuilt = initialGraph;
        initialGraph = null;
        return this.postRun(definitions, box, bridge, one, receipt, layer, {
          patch,
          flatten: cleanOpts.flatten ?? null,
          seedOverride: cleanOpts.seedOverride ?? null,
          deferFullVideo: Boolean(cleanOpts.deferFullVideo),
          prebuiltGraph: prebuilt,
        });
      };
      const ahead = queueAhead(app.ui?.settings?.getSettingValue?.(QUEUE_AHEAD_SETTING));
      if (!ahead || count <= ahead) {
        for (let run = 0; run < count; run++) {
          const assignedId = await post();
          this.directMonitor?.track?.(assignedId);
        }
        return;
      }
      // Each run renders the next box that needs it, so a failure repeats down a long queue. Keep a few in ComfyUI.
      this.feed = new QueueFeed({total: count, ahead, post,
        cancel: ids => api.fetchApi('/queue', {method: 'POST', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({delete: ids})}),
        lookup: id => this.runOutcome(id),
        lookupBatch: ids => this.runStates(ids),
        listen: (type, handler) => {
          const listener = event => handler(event.detail);
          api.addEventListener(type, listener);
          return () => api.removeEventListener(type, listener);
        },
        onChange: () => this.showProgress(),
        onEnd: outcome => {
          this.feed = null;
          this.feedMessage = feedNote(outcome);
          if (!this.removed) this.editor.renderHead();
          this.showProgress();
        }});
      await this.feed.start();
    } catch (error) {
      this._applyBatchConflict(error);
      if (error?.code !== 'sequence_batch_active') {
        this.feedMessage = `Could not queue render: ${error?.message ?? error}`;
      }
      this.requested = null;
      this.requestedBridge = null;
      this.feed = null;
      throw error;
    } finally { this.submitting = false; this.showProgress(); }
  }

  // Runs an explicit ordered batch on the server (or fast direct /prompt for a single step).
  async queueSteps(steps, options = {}) {
    if (this.editor?.promptDraftsReady?.() === false) throw new Error('Finish or discard the unsaved prompt fields before generating.');
    if (this.feeding()) throw new Error('A batch is already queued, running, or paused. Resume or cancel it first.');
    if (!Array.isArray(steps) || !steps.length) return;
    if (this.project) throw new Error('Managed jobs use queue() directly.');
    const skipPreflight = Boolean(options?.skipPreflight);
    const skipIfUnavailable = Boolean(options?.skipIfUnavailable);
    this.submitting = true;
    this.requested = null;
    this.requestedBridge = null;
    this.feedMessage = null;
    this.lastEndedPromptId = null;
    this._dismissBatchNotice();
    const retryPending = (override = {}) => this.queueSteps(cloneJSON(steps), {
      skipPreflight: Boolean(override.skipPreflight),
      skipIfUnavailable: Boolean(override.skipIfUnavailable),
    });
    try {
      if (steps.length >= 2) {
        const seq = this.sequenceName();
        if (!seq) throw new Error('Give this Timeline a sequence name before running a batch.');
        await this.saved.flush?.({ifDirty: true});
        const graph = await this.captureBatchGraph({
          pendingAction: retryPending,
          skipPreflight,
          skipIfUnavailable,
        });
        if (graph?.preflightBlocked) return { preflightBlocked: true };
        const batch = await createBatch(this._batchFetch(), {
          sequence: seq,
          project_id: this.projectId || '',
          title: this.title(),
          mode: 'steps',
          steps,
          ...graph,
        });
        this.serverBatch = batch;
        this._refreshBatchUi();
        return batch;
      }
      this._lastDirectRender = {
        kind: 'steps',
        steps: cloneJSON(steps),
      };
      const preflight = await this._prepareValidatedVideoGraph({
        pendingAction: retryPending,
        skipPreflight,
        skipIfUnavailable,
      });
      if (preflight.blocked) return { preflightBlocked: true };
      const definitions = preflight.definitions;
      const postStep = async (stepIndex) => {
        const step = steps[stepIndex];
        if (!step) throw Object.assign(new Error(`Batch step ${stepIndex + 1} is missing.`), {status: 400});
        const prepared = prepareBatchStep({
          state: this.editor.state,
          step,
          context: this.editor.host.context?.() ?? 39,
          undoStep: () => this.editor.host.undoStep?.(),
          commit: () => this.editor.commit(),
        });
        this.requested = prepared.displayBox ?? prepared.boxNum ?? null;
        this.requestedBridge = prepared.bridgeId ?? null;
        this.showProgress();
        try {
          if (prepared.changed) await this.saved.flush({ifDirty: true});
          return await this.postRun(
            definitions,
            prepared.boxNum,
            prepared.bridgeId,
            prepared.label,
            null,
            prepared.layerId,
            {
              unfreezeEnding: step.kind === 'box' && Boolean(step.unfreeze_ending),
              deferFullVideo: stepIndex < steps.length - 1,
            },
          );
        } catch (error) {
          prepared.restore();
          if (prepared.changed) await this.saved.flush({ifDirty: true}).catch(() => {});
          throw error;
        }
      };
      const assignedId = await postStep(0);
      this.directMonitor?.track?.(assignedId);
    } catch (error) {
      this._applyBatchConflict(error);
      if (error?.code !== 'sequence_batch_active') {
        this.feedMessage = `Could not queue render: ${error?.message ?? error}`;
      }
      this.requested = null;
      this.requestedBridge = null;
      this.feed = null;
      throw error;
    } finally {
      this.submitting = false;
      this.showProgress();
    }
  }

  // Posts one run of the Timeline's video outputs to ComfyUI and returns its prompt id.
  async postRun(definitions, box, bridge, one, receipt, layer = null, { patch = null, flatten = null, continuousExport = null, seedOverride = null, deferFullVideo = false, unfreezeEnding = false, prebuiltGraph = null, promptId: requestedPromptId = null } = {}) {
    if(receipt?.editor) await this.saved.flush();
    let id, outputs, prompt;
    if (prebuiltGraph && !receipt?.editor) {
      ({ id, outputs, prompt } = prebuiltGraph);
    } else {
      const snapshot=await app.graphToPrompt();
      id=captureTimelineId(snapshot,this.node.id,{root:this.node.graph===(app.rootGraph??app.graph)});
      if(!this.project&&this.projectStore.projectId) {
        this.projectStore.saveWorkflowSnapshot(snapshot.workflow,snapshot.output).catch(()=>{});
      }
      outputs=videoOutputs(snapshot,id,definitions);
      prompt=isolateVideoPrompt(snapshot,id,outputs);
    }
    const target=prompt.output[id];
    const request=buildRunRequest({box,bridge,receipt,layer,patch,flatten,continuousExport,seedOverride,deferFullVideo,unfreezeEnding});
    if(Object.keys(request).length) {
      if(typeof target.inputs.timeline!=='string') throw new Error(`The Timeline clips must be editable here to render ${one}.`);
      target.inputs.timeline=stringifyJSON({...parseJSON(target.inputs.timeline),...request});
    }
    const promptId=requestedPromptId || crypto.randomUUID();
    this.lastEndedPromptId = null;
    this.directPromptIds.add(promptId);
    let queued;
    try {
      queued=await this.stillRequest('/prompt',{prompt_id:promptId,prompt:prompt.output,
        partial_execution_targets:outputs,extra_data:{extra_pnginfo:{workflow:prompt.workflow}}});
      if(queued.error || (queued.node_errors && Object.keys(queued.node_errors).length > 0)) {
        throw Object.assign(new Error(formatPromptQueueError(queued, (nid) => this.titleOf(nid))), {status: 400});
      }
    } catch (error) {
      this.directPromptIds.delete(promptId);
      throw error;
    }
    const assignedId = queued.prompt_id ?? promptId;
    if (assignedId !== promptId) {
      this.directPromptIds.delete(promptId);
      this.directPromptIds.add(assignedId);
    }
    return assignedId;
  }

  // Where ComfyUI has a run: still in its queue, or finished in its history.
  async runState(id) {
    return lookupRunState(id, (...args) => api.fetchApi(...args));
  }

  async runOutcome(id) {
    return lookupRunOutcome(id, (...args) => api.fetchApi(...args));
  }

  async runStates(ids) {
    return lookupRunStates(ids, (...args) => api.fetchApi(...args));
  }

  settingChanged(name) {
    if (name === 'context_frames') this.editor.contextChanged();
    this.history.capture();
    this.changed();
  }

  changed() {
    this.editor.markStale();
    this.saved.changed();
    this.schedule();
    this.showProgress();
  }

  schedule(delay = 300, {retry = false, force = false} = {}) {
    if (!retry) this.statusRetries = 0;
    ++this.request;
    clearTimeout(this.timer);
    if (force) this.pendingForceRefresh = true;
    this.timer = setTimeout(() => {
      const forced = !!this.pendingForceRefresh;
      this.pendingForceRefresh = false;
      this.refresh({force: forced});
    }, delay);
  }

  // The Timeline's name, text and render settings, as every status and takes request sends them.
  requestBody() {
    return { name: this.project?.project?.sequence ?? widgetValue(this.node, 'name'), timeline: this.widget.value ?? '',
      settings: Object.fromEntries(SETTINGS.map((key) => {
        const value = widgetValue(this.node, key);
        return [key, key === 'pin_target_audio' && value == null && !isLinked(this.node, key) ? false : value];
      })) };
  }

  _isStatusInFlightForCurrent() {
    if (!this.statusInFlight || this.statusAbort?.signal.aborted) return false;
    return this.statusInFlight.snapshot === stringifyJSON(this.requestBody());
  }

  async refresh({force = false} = {}) {
    clearTimeout(this.timer);
    this.timer = null;
    let readyPromise = this.saved?.ready;
    while (readyPromise) {
      await readyPromise;
      if (this.removed) { this.pendingRenderStatus = null; return; }
      if (this.saved?.ready === readyPromise) break;
      readyPromise = this.saved?.ready;
    }
    // Requests still waiting are checked by their own timers; an edit does not need to ask again.
    if(!this.stillTimer)this.recoverStills();
    if(!this.referenceTimer)this.recoverReferences();
    if (this.project) {
      try {
        await this.saved.ready;
        if (!this.project.busy) await this.project.refresh();
        this.pendingRenderStatus = null;
        const status = this.project.project?.status;
        if (status && !this.project.conflict) this.editor.setStatus(status);
      } catch (error) {
        this.pendingRenderStatus = null;
        this.editor.setStatus({ok: false, error: error.message});
      }
      return;
    }
    const name = widgetValue(this.node, 'name');
    if (!name) {
      this._statusInFlightKey = null;
      this.statusAbort?.abort();
      this.statusAbort = null;
      this.statusInFlight = null;
      this.statusSnapshot = null;
      this.pendingRenderStatus = null;
      ++this.request;
      this.editor.setStatus(null);
      return;
    }
    const body = this.requestBody();
    const snapshot = stringifyJSON(body);
    const payload = this.takesClient.statusBody(body);
    if (!force && this.statusInFlight && this.statusInFlight.payload === payload && !this.statusAbort?.signal.aborted) {
      this.statusInFlight.request = ++this.request;
      return this.statusInFlight.promise;
    }
    const request = ++this.request;
    this.statusAbort?.abort();
    const controller = this.statusAbort = new AbortController();
    const entry = {payload, snapshot, request, promise: null};
    // The Timeline text is compared as it is; serializing it again copies the whole Timeline.
    const unchanged = () => {
      const now = this.requestBody();
      return now.timeline === body.timeline && stringifyJSON([now.name, now.settings]) === stringifyJSON([body.name, body.settings]);
    };
    // A status for a Timeline that changed while it was asked for leaves the drawn one, now stale, and schedules a fresh fetch.
    const show = (status) => {
      if (entry.request !== this.request || this.removed) return;
      this.pendingRenderStatus = null;
      if (unchanged()) {
        const isBuildingStatus = (st) => Boolean(
          st?.video_export?.building
          || st?.full_video_building
          || st?.partial_video_building
          || st?.preview_video_building
          || st?.delivery_video?.building,
        );
        const hasExportError = (st) => Boolean(
          st?.ok === false
          || st?.export_error
          || st?.video_export?.error
          || st?.delivery_video?.error,
        );
        const wasBuilding = Boolean(this._videoBuildWasBuilding || isBuildingStatus(this.editor.status));
        if (status?.ok && !status.unavailable) {
          this.statusSnapshot = snapshot;
          this.syncActiveTakesFromStatus(status);
        }
        this.editor.setStatus(status);
        const nowBuilding = isBuildingStatus(status);
        if (nowBuilding) {
          this._videoBuildWasBuilding = true;
        } else if (wasBuilding) {
          this._videoBuildWasBuilding = false;
          if (status?.ok && !status.unavailable && !hasExportError(status)) {
            const shownForExport = studio();
            if (shownForExport.host === this) {
              shownForExport.onVideoBuildSuccess?.(status);
            }
          }
        }
      } else {
        this.editor.markStale();
        this.schedule(0);
      }
    };
    const run = (async () => {
      try {
        const status = await this.takesClient.watch(api.fetchApi(STATUS_URL, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          signal: controller.signal,
          body: payload,
        }).then((response) => response.json()));
        if (controller.signal.aborted) return status;
        if (entry.request === this.request && !this.removed) this.statusRetries = 0;
        show(status);
        // While a requested video build runs in the background, check again now and then in case its event is missed.
        if ((status?.video_export?.building || status?.full_video_building || status?.partial_video_building || status?.preview_video_building || status?.delivery_video?.building) && entry.request === this.request && !this.removed) this.schedule(15000, {force: true});
        return status;
      } catch (error) {
        if (controller.signal.aborted || error?.name === 'AbortError') return null;
        show({ ok: false, error: `Status unavailable: ${formatUserError(error, 'Try again.')}` });
        const retryDelay = entry.request === this.request && !this.removed ? statusRetryDelay(this.statusRetries) : null;
        if (retryDelay != null) {
          this.statusRetries += 1;
          this.schedule(retryDelay, {retry: true});
        }
        return null;
      } finally {
        if (this.statusInFlight === entry) {
          this.statusInFlight = null;
          if (this.pendingRenderStatus && !this.timer) {
            this.pendingRenderStatus = null;
            if (!this.removed) this.showProgress();
          }
        }
        if (this.statusAbort === controller) this.statusAbort = null;
      }
    })();
    entry.promise = run;
    this.statusInFlight = entry;
    return run;
  }

  get continuousExportState() {
    return this.continuousExportClient?.snapshot?.() ?? null;
  }

  set continuousExportState(value) {
    if (!value) this.continuousExportClient?.reset?.();
  }

  async preflightContinuousExport(options = {}, { signal } = {}) {
    if (this.projectAttached || this.project) {
      return { ok: false, error: 'Continuous Export is only available when the Timeline node is open in ComfyUI.' };
    }
    const { name, timeline } = this.requestBody();
    if (!name) return { ok: false, error: 'Give this Timeline a sequence name before exporting.' };
    const fetchOpts = {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: stringifyJSON({ name, timeline, ...options }),
    };
    if (signal) fetchOpts.signal = signal;
    const response = await api.fetchApi(CONTINUOUS_EXPORT_PREFLIGHT_URL, fetchOpts);
    return parsePreflightResponse(response);
  }

  async queueContinuousExport(options = {}, { generation = null } = {}) {
    if (this.projectAttached || this.project) {
      throw new Error('Continuous Export is only available when the Timeline node is open in ComfyUI.');
    }
    if (this.batchActive()) {
      throw new Error('A server batch is running. Pause it first, or wait for it to finish.');
    }
    const clientPromptId = crypto.randomUUID();
    const activeGen = this.continuousExportClient.beginQueuing(clientPromptId, { generation });
    if (activeGen == null) {
      return { ok: false, cancelled: true };
    }
    try {
      const definitions = await this.loadOutputNodeDefinitions();
      if (!this.continuousExportClient.isGenerationCurrent(activeGen)) {
        return { ok: false, cancelled: true };
      }
      const payload = options && Object.keys(options).length ? options : true;
      const promptId = await this.postRun(definitions, null, null, 'continuous latent export', null, null, {
        continuousExport: payload,
        promptId: clientPromptId,
      });
      this.continuousExportClient.markRunning(promptId, activeGen);
      return { ok: true, prompt_id: promptId };
    } catch (error) {
      this.continuousExportClient.fail(error, activeGen);
      throw error;
    }
  }

  async cancelContinuousExport() {
    const activePromptId = this.continuousExportClient?.promptId ?? null;
    const snap = await this.continuousExportClient?.cancel?.();
    if (activePromptId) {
      this.directPromptIds?.delete?.(activePromptId);
    }
    return snap ?? null;
  }

  async buildVideo(quality = 'draft', options = null, {signal} = {}) {
    if (this.projectAttached || this.project) return null;
    const name = widgetValue(this.node, 'name');
    if (!name) return null;
    const body = this.requestBody();
    const buildRequest = (this.videoBuildRequest = (this.videoBuildRequest || 0) + 1);
    const payload = options && typeof options === 'object' ? {...body, ...options, quality} : {...body, quality};
    const unchanged = () => {
      const now = this.requestBody();
      return now.timeline === body.timeline && stringifyJSON([now.name, now.settings]) === stringifyJSON([body.name, body.settings]);
    };
    try {
      const response = await api.fetchApi(VIDEO_BUILD_URL, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        ...(signal ? {signal} : {}),
        body: stringifyJSON(payload),
      });
      if (signal?.aborted) {
        return {ok: false, aborted: true, error: 'Video build cancelled.'};
      }
      const status = await parseExportResponse(response, 'Video build failed', {
        signal,
        cancelMessage: 'Video build cancelled.',
      });
      if (signal?.aborted || status?.aborted) {
        return {ok: false, aborted: true, error: 'Video build cancelled.'};
      }
      if (this.removed) return status;
      const building = Boolean(
        status?.video_export?.building
        || status?.full_video_building
        || status?.partial_video_building
        || status?.preview_video_building
        || status?.delivery_video?.building,
      );
      if (status?.ok) {
        if (buildRequest === this.videoBuildRequest && unchanged()) {
          if (this.statusInFlight || this.statusAbort) {
            this.request = (this.request || 0) + 1;
            this.statusAbort?.abort?.();
            this.statusAbort = null;
            this.statusInFlight = null;
          }
          this.editor.setStatus(status);
          if (building) {
            this._videoBuildWasBuilding = true;
            if (!this.timer) this.schedule(15000, {force: true});
          } else {
            this._videoBuildWasBuilding = false;
            const hasExportErr = Boolean(
              status?.export_error
              || status?.video_export?.error
              || status?.delivery_video?.error,
            );
            if (!hasExportErr) {
              const shownForExport = studio();
              if (shownForExport.host === this) {
                shownForExport.onVideoBuildSuccess?.(status);
              }
            }
          }
        }
      } else if (status && status.ok === false && buildRequest === this.videoBuildRequest && unchanged()) {
        this._videoBuildWasBuilding = false;
        const current = this.editor.status;
        if (current?.ok) {
          const nextExport = current.video_export ? {...current.video_export, building: false, error: status.error} : undefined;
          this.editor.setStatus({...current, export_error: status.error, ...(nextExport ? {video_export: nextExport} : {})});
        }
      }
      return status;
    } catch (error) {
      if (isAbortError(error, signal)) {
        return {ok: false, aborted: true, error: 'Video build cancelled.'};
      }
      const message = `Video build failed: ${formatUserError(error, 'Try again.')}`;
      if (!this.removed && buildRequest === this.videoBuildRequest && unchanged()) {
        const current = this.editor.status;
        if (current?.ok) {
          const nextExport = current.video_export ? {...current.video_export, building: false, error: message} : undefined;
          this.editor.setStatus({...current, export_error: message, ...(nextExport ? {video_export: nextExport} : {})});
        }
      }
      return {ok: false, error: message};
    }
  }

  async exportStems(options = {}, {signal} = {}) {
    if (this.projectAttached || this.project) return {ok: false, error: 'Stem export is unavailable on attached API projects.'};
    const name = widgetValue(this.node, 'name');
    if (!name) return {ok: false, error: 'Sequence name is required.'};
    const body = this.requestBody();
    try {
      const response = await api.fetchApi(EXPORT_STEMS_URL, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        ...(signal ? {signal} : {}),
        body: stringifyJSON({...body, ...(options && typeof options === 'object' ? options : {})}),
      });
      if (signal?.aborted) {
        return {ok: false, aborted: true, error: 'Stem export cancelled.'};
      }
      return await parseExportResponse(response, 'Stem export failed', {
        signal,
        cancelMessage: 'Stem export cancelled.',
      });
    } catch (error) {
      if (isAbortError(error, signal)) {
        return {ok: false, aborted: true, error: 'Stem export cancelled.'};
      }
      return {ok: false, error: `Stem export failed: ${formatUserError(error, 'Try again.')}`};
    }
  }

  async exportInterchange(options = {}, {signal} = {}) {
    if (this.projectAttached || this.project) return {ok: false, error: 'NLE interchange export is unavailable on attached API projects.'};
    const name = widgetValue(this.node, 'name');
    if (!name) return {ok: false, error: 'Sequence name is required.'};
    const body = this.requestBody();
    try {
      const response = await api.fetchApi(EXPORT_INTERCHANGE_URL, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        ...(signal ? {signal} : {}),
        body: stringifyJSON({...body, ...(options && typeof options === 'object' ? options : {})}),
      });
      if (signal?.aborted) {
        return {ok: false, aborted: true, error: 'Interchange export cancelled.'};
      }
      return await parseExportResponse(response, 'Interchange export failed', {
        signal,
        cancelMessage: 'Interchange export cancelled.',
      });
    } catch (error) {
      if (isAbortError(error, signal)) {
        return {ok: false, aborted: true, error: 'Interchange export cancelled.'};
      }
      return {ok: false, error: `Interchange export failed: ${formatUserError(error, 'Try again.')}`};
    }
  }

  async exportSubtitles(options = {}, {signal} = {}) {
    if (this.projectAttached || this.project) return {ok: false, error: 'Subtitle export is unavailable on attached API projects.'};
    const name = widgetValue(this.node, 'name');
    if (!name) return {ok: false, error: 'Sequence name is required.'};
    const body = this.requestBody();
    try {
      const response = await api.fetchApi(EXPORT_SUBTITLES_URL, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        ...(signal ? {signal} : {}),
        body: stringifyJSON({...body, ...(options && typeof options === 'object' ? options : {})}),
      });
      if (signal?.aborted) {
        return {ok: false, aborted: true, error: 'Subtitle export cancelled.'};
      }
      return await parseExportResponse(response, 'Subtitle export failed', {
        signal,
        cancelMessage: 'Subtitle export cancelled.',
      });
    } catch (error) {
      if (isAbortError(error, signal)) {
        return {ok: false, aborted: true, error: 'Subtitle export cancelled.'};
      }
      return {ok: false, error: `Subtitle export failed: ${formatUserError(error, 'Try again.')}`};
    }
  }

  configureProject({preserveLocal=false}={}) {
    const node = this.node;
    forkProject(node);
    const metadata = node.properties?.h3c_project;
    if (metadata?.mode !== 'attached' && !this.project) return;
    if (metadata?.mode === 'attached' && this.project?.metadata === metadata) return;
    const shown = studio(), page = shown.page, reopen = shown.host === this && !shown.root.hidden;
    if (reopen) shown.close();
    if (metadata?.mode !== 'attached') {
      this.saved.destroy(); this.project = null; this.editor.host.projectAttached = false;
      // Detaching the same node must also leave the reserved native sequence.
      if (!node.properties.h3c_fork_sequence) {
        node.properties.h3c_project = {mode: 'fork'}; forkProject(node);
      }
      this.saved = this.mountProjectPersistence(this.face.root);
      if (reopen) this.openStudio(page, {link: false});
      return;
    }
    this.saved?.destroy(); this.project?.destroy();
    const bar = document.createElement('div'), label = document.createElement('span'), choices = document.createElement('span');
    bar.style.cssText = 'font-size:11px;padding:4px 0;display:flex;gap:6px;align-items:center;flex-wrap:wrap';
    choices.className = 'h3ct-conflict-actions';
    bar.append(label, choices); this.face.root.append(bar);
    const key = `${node.graph?.id ?? ''}/${node.id}/${metadata.id}`;
    if (!projectSessions.has(key)) projectSessions.set(key, {});
    let hasConflict = false;
    let conflictMsg = '';
    const resolveManaged = (loadProjectEdits) => project.resolve(loadProjectEdits).catch((error) => {
      updateManagedStatus(error.message, hasConflict);
    });
    const notifyManagedConflict = () => {
      const shown = studio();
      if (shown.host !== this || shown.root.hidden) return;
      if (hasConflict) {
        shown.showConflictBanner({
          message: conflictMsg || 'Attached project changed on the server.',
          keepLabel: 'Load project edits',
          loadLabel: 'Keep my edits',
          onKeepSaved: () => resolveManaged(true),
          onLoadWorkflow: () => resolveManaged(false),
        });
      } else {
        shown.hideConflictBanner();
      }
    };
    const updateManagedStatus = (message, conflict = false) => {
      hasConflict = Boolean(conflict);
      conflictMsg = hasConflict ? (message || 'Attached project changed on the server.') : '';
      setText(label, message);
      choices.hidden = !hasConflict;
      const shown = studio();
      if (shown.host === this) {
        shown.syncSaveStatus?.(message);
        if (!shown.root.hidden) notifyManagedConflict();
      }
    };
    const project = this.project = new ProjectSession({metadata, session: projectSessions.get(key),
      read: () => ({timeline: this.widget.value, settings: this.requestBody().settings,
        assets: node.properties.h3c_asset_bindings ?? []}),
      apply: value => {
        this.widget.value = stringifyJSON(value.timeline);
        for (const name of SETTINGS) if (findWidget(node, name) && value.settings?.[name] != null)
          findWidget(node, name).value = value.settings[name];
        if (value.sequence) findWidget(node, 'name').value = value.sequence;
        node.properties.h3c_asset_bindings = cloneJSON(value.assets ?? []);
        try {
          this.editor.load();
        } catch (error) {
          this.handleComfyError('managedProjectApply', error);
        }
        node.setDirtyCanvas?.(true, true);
      },
      status: (message, conflict = false) => { updateManagedStatus(message, conflict); },
      request: async (path, options = {}) => {
        if (options.method === 'PUT') await this.registerProjectFiles(options.body);
        const response = await api.fetchApi(path, {...options,
          headers: {'Content-Type': 'application/json', ...options.headers},
          ...(options.body ? {body: stringifyJSON(options.body)} : {})});
        const result = parseJSON(await response.text());
        if (!response.ok) {const error = new Error(projectErrorMessage(result, response.status));
          Object.assign(error, {status: response.status, code: result.error?.code}); throw error;}
        return result;
      }});
    this.editor.host.projectAttached = true;
    for (const [text, saved] of [['Load project edits', true], ['Keep my edits', false]]) {
      const button = document.createElement('button'); button.type = 'button'; button.className = saved ? 'h3ct-button h3ct-primary' : 'h3ct-button'; button.textContent = text;
      button.onclick = () => resolveManaged(saved); choices.append(button);
    }
    choices.hidden = true;
    const ready = project.load({preserveLocal}); ready.catch(error => { updateManagedStatus(error.message, hasConflict); });
    let timer, dirty = false;
    // Saves after a pause in editing, or when focus leaves the field the edit was made in.
    const save = () => {
      if (!this.isAutosaveEnabled()) return;
      dirty = false;
      project.save().catch(() => {});
    };
    const later = () => {
      if (!this.isAutosaveEnabled()) return;
      save();
    };
    const leave = () => {
      if (!dirty || !this.isAutosaveEnabled()) return;
      clearTimeout(timer); save();
    };
    document.addEventListener('focusout', leave, true);
    this.saved = {bar, ready,
      get hasConflict() { return hasConflict; },
      get isDirty() { return dirty; },
      statusText: () => label.textContent,
      syncConflictBanner: () => notifyManagedConflict(),
      onAutosaveChanged: (enabled) => {
        if (hasConflict) return;
        if (!enabled) {
          clearTimeout(timer);
          updateManagedStatus(AUTOSAVE_OFF, false);
        } else if (dirty) {
          save();
        } else {
          updateManagedStatus('Saved', false);
        }
      },
      flush: async () => {await ready; await project.save();},
      cancelPending: () => {clearTimeout(timer); dirty = false;},
      changed: () => {
        clearTimeout(timer);
        dirty = true;
        if (!this.isAutosaveEnabled()) { updateManagedStatus(AUTOSAVE_OFF, false); return; }
        timer = setTimeout(later, AUTOSAVE_IDLE_MS);
      },
      destroy: () => {clearTimeout(timer); document.removeEventListener('focusout', leave, true); project.destroy(); bar.remove();}};
    if (reopen) this.openStudio(page, {link: false});
  }

  async _uploadProjectAsset(file, kind, expectedHash, {probeAudio = true} = {}) {
    const body = new FormData(); body.append('kind', kind); body.append('file', file);
    if (expectedHash) body.append('expected_sha256', expectedHash);
    const response = await api.fetchApi('/h3c/api/v1/assets', {method: 'POST', body});
    const asset = parseJSON(await response.text());
    if (!response.ok) throw new Error(asset.error?.message ?? 'Could not upload project source.');
    const uploaded = this.node.properties.h3c_uploaded_assets ??= [];
    const sourceFile = asset.files[kind]; uploaded.push({asset_id: asset.id, file: sourceFile});
    return {asset_id: asset.id, file: sourceFile, title: file.name ?? sourceFile.filename,
      ...(kind === 'audio' && probeAudio ? await this.audioInfo(sourceFile) : {})};
  }

  async uploadProjectAsset(file, kind, expectedHash, {probeAudio = true} = {}) {
    if (this.hasUnknownFeatures()) throw this.readOnlyError();
    return this._uploadProjectAsset(file, kind, expectedHash, {probeAudio});
  }

  async registerProjectFiles(body) {
    let bindings = cloneJSON(body.assets ?? []);
    await registerProjectAssets(body, {
      bindings,
      priorTimeline: this.project.project?.inspection?.timeline ?? this.project.project?.timeline ?? {},
      uploadedAssets: this.node.properties.h3c_uploaded_assets,
      fetchFile: file => api.fetchApi(`/view?${new URLSearchParams(file)}`),
      uploadAsset: (file, role) => this._uploadProjectAsset(file, role, undefined, {probeAudio: false}),
    });
  }
}

app.registerExtension({
  name: 'h3c.timeline',
  settings: [{
    id: QUEUE_AHEAD_SETTING,
    category: ['H3 Continuity', 'Timeline', 'Runs kept in the queue'],
    name: 'Runs kept in ComfyUI’s queue while Render all works',
    tooltip: 'Render all queues the next runs as earlier ones finish and stops at the first failure, so a failing clip is not '
      + 'retried down a long queue. Keep this page open while it works. 0 queues every run at once.',
    type: 'number',
    attrs: {min: 0, max: 100, step: 1},
    defaultValue: DEFAULT_AHEAD,
  }, {
    id: AUTOSAVE_SETTING,
    category: ['H3 Continuity', 'Timeline', 'Autosave'],
    name: 'Autosave Timeline edits',
    tooltip: 'Automatically save Timeline edits to disk (or the attached Managed API project) after a short pause.',
    type: 'boolean',
    defaultValue: true,
    onChange: (value) => {
      for (const host of mounted) {
        try { host.onAutosaveChanged?.(value !== false); }
        catch (error) { host.handleComfyError?.('autosave.onChange', error); }
      }
    },
  }],
  setup() {
    const graphToPrompt = app.graphToPrompt;
    app.graphToPrompt = async function (...args) {
      for (const host of mounted) {
        try {
          syncImageOutputs(host.node, host.editor?.state, host.widget?.value);
          host.node.properties ??= {};
          host.node.properties.h3c_image_output_box = Math.max(1, (host.editor?.selected ?? 0) + 1);
        } catch (error) {
          host.handleComfyError?.('graphToPrompt', error);
        }
      }
      return compileImageOutputs(await graphToPrompt.apply(this, args));
    };
    const STREAM_EVENTS = new Set(['progress', 'progress_state', 'b_preview', 'b_preview_with_metadata']);
    for (const type of WATCH_EVENTS) {
      api.addEventListener(type, (event) => {
        const priorPromptId = watch.promptId;
        try { watch = watchEvent(watch, type, event.detail); }
        catch (error) { console.error(`[H3C Timeline] Watch event error (${type}):`, error); return; }
        const eventPromptId = event.detail?.prompt_id ?? null;
        const activePromptId = eventPromptId ?? watch.promptId ?? null;
        const isTimelinePrompt = Boolean(
          activePromptId && [...mounted].some((host) => host.ownedPromptIds?.().has(activePromptId)),
        );
        if (isTimelinePrompt && (type === 'progress' || type === 'progress_state' || type === 'b_preview_with_metadata')) {
          captureWatchStepTiming(watch);
        }
        const endedPromptId = eventPromptId ?? priorPromptId;
        if (type === 'execution_start') {
          for (const host of mounted) host.pendingRenderStatus = null;
        }
        if (type === 'execution_start' && eventPromptId) {
          const known = [...mounted].some((host) => host.ownedPromptIds().has(eventPromptId));
          if (!known) {
            for (const host of mounted) {
              if (!host.removed && !host.project) host.syncServerBatch().catch(() => {});
            }
          }
        }
        if (type === 'reconnected') {
          for (const host of mounted) {
            if (!host.removed && !host.project) {
              host.syncServerBatch().catch(() => {});
              host.continuousExportClient?.reconcile?.().catch(() => {});
            }
          }
        }
        const stream = STREAM_EVENTS.has(type);
        for (const host of mounted) {
          try {
            if (RUN_ENDS.has(type)) {
              if (endedPromptId) host.directMonitor?.untrack?.(endedPromptId);
              const ownedEnded = Boolean(
                endedPromptId
                && (host.directPromptIds?.has?.(endedPromptId) || host.sequencePromptIds?.has?.(endedPromptId)),
              );
              const finishedBridge = ownedEnded && type === 'execution_success'
                ? (host.runningBridge?.() ?? null)
                : null;
              const finishedBox = ownedEnded && type === 'execution_success' && finishedBridge == null
                ? (host.runningBox?.() ?? null)
                : null;
              if (ownedEnded) {
                host.directPromptIds?.delete?.(endedPromptId);
                host.sequencePromptIds?.delete?.(endedPromptId);
                host.lastEndedPromptId = endedPromptId;
              }
              if (ownedEnded && type === 'execution_success') {
                host.pendingRenderStatus = { box: finishedBox, bridge: finishedBridge };
              } else if (type !== 'execution_success') {
                host.pendingRenderStatus = null;
              }
              host.continuousExportClient?.handleRunEvent?.(type, event.detail, endedPromptId);
              host.requested = host.requestedBridge = host.activeRendering = null;
              host.recoverImageResult(endedPromptId);
              host.schedule(0, {force: true});
            }
            if (stream) host.scheduleProgress({progressOnly: true});
            else host.showProgress();
          } catch (error) {
            host.handleComfyError?.(`event:${type}`, error);
          }
        }
      });
    }
    api.addEventListener('h3c-batch-updated', (event) => {
      const normalized = normalizeBatchEvent(event?.detail);
      if (!normalized?.sequence) return;
      for (const host of mounted) {
        try {
          if (host.removed || host.project) continue;
          if (host.sequenceName() !== normalized.sequence) continue;
          const prev = host.serverBatch;
          const wasBlocking = isBatchBlocking(prev);
          const isTerminal = ['succeeded', 'failed', 'cancelled'].includes(normalized.state);
          if (isBatchBlocking(prev) && prev.id !== normalized.id && !isBatchBlocking(normalized)) continue;
          if (isBatchBlocking(normalized) || isBatchNotice(normalized)) {
            host.serverBatch = normalized;
          } else if (!prev || prev.id === normalized.id) {
            if (prev?.current_prompt_id) {
              host.sequencePromptIds?.delete?.(prev.current_prompt_id);
              host.directPromptIds?.delete?.(prev.current_prompt_id);
            }
            host.serverBatch = null;
          }
          if (normalized.step_completed || (wasBlocking && (isTerminal || isBatchPausedOnError(normalized)))) {
            host.schedule(0, {force: true});
          }
          host._refreshBatchUi();
        } catch (error) {
          host.handleComfyError?.('event:h3c-batch-updated', error);
        }
      }
    });
    api.addEventListener('execution_success', () => {
      const now = performance.now();
      for (const host of mounted) {
        try {
          const recent = host.executedAt != null && now - host.executedAt < 500;
          host.schedule(0, {force: !recent});
        } catch (error) {
          host.handleComfyError?.('event:execution_success', error);
        }
      }
    });
    // A saved manifest or background video is ready (or failed): ask for status again.
    api.addEventListener('h3c-full-video', (event) => {
      for (const host of mounted) {
        try {
          if (host.requestBody().name === event.detail?.name) host.schedule(0, {force: true});
        } catch (error) {
          host.handleComfyError?.('event:h3c-full-video', error);
        }
      }
    });
    api.addEventListener('h3c-story', (event) => {
      const jobId = event.detail?.job;
      if (!jobId) return;
      for (const host of mounted) {
        try {
          if (host.checkJob?.id && host.checkJob.id === jobId) host.onCheckJobUpdated?.(jobId);
        } catch (error) {
          host.handleComfyError?.('event:h3c-story', error);
        }
      }
    });
  },
  beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData?.name !== NODE_TYPE) return;
    const getExtraMenuOptions = nodeType.prototype.getExtraMenuOptions;
    nodeType.prototype.getExtraMenuOptions = function (canvas, options) {
      const result = getExtraMenuOptions?.apply(this, arguments);
      if (Array.isArray(options)) {
        const expanded = optionalSocketsExpanded(this);
        options.push(null, {
          content: expanded ? 'Hide unconnected optional sockets' : 'Show optional sockets',
          callback: () => {
            if (typeof this.h3cTimeline?.setOptionalSockets === 'function') {
              this.h3cTimeline.setOptionalSockets(!expanded);
            } else {
              setOptionalSocketsExpanded(this, !expanded);
              this.h3cTimeline?.face?.syncOptionalSockets?.(!expanded);
              this.h3cTimeline?.fit?.();
              this.setDirtyCanvas?.(true, true);
            }
          },
        });
      }
      return result;
    };
    const onNodeCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function (...args) {
      const result = onNodeCreated?.apply(this, args);
      if (!findWidget(this, 'timeline')) return result;
      try {
        const host = new TimelineHost(this);
        host.editor.startIfEmpty();
        host.history.reset(host.historyState());
        this.setSize?.([Math.max(this.size?.[0] ?? 0, 420), Number(this.computeSize?.()?.[1]) || FACE_HEIGHT]);
        host.schedule(0);
      } catch (error) {
        console.error('[H3C Timeline] Failed to initialize Timeline node (isolated from ComfyUI):', error);
        try {
          if (this.h3cTimeline?.handleComfyError) {
            this.h3cTimeline.handleComfyError('onNodeCreated', error);
          } else if (typeof document !== 'undefined' && typeof this.addDOMWidget === 'function') {
            const box = document.createElement('div');
            box.className = 'h3ct-face';
            box.style.cssText = 'padding:6px 8px;color:#ff8a80;font:12px/1.4 system-ui,sans-serif;';
            box.textContent = `Timeline failed to initialize (workflow loaded safely): ${formatUserError(error)}`;
            const fallback = this.addDOMWidget('h3c_timeline_error', 'custom', box, {serialize: false, hideOnZoom: false});
            if (fallback) {
              fallback.serialize = false;
              if (fallback.options) fallback.options.serialize = false;
            }
          }
        } catch { /* never spill fallback UI errors into ComfyUI */ }
      }
      return result;
    };
  },
});
