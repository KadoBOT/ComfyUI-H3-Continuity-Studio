// Shared project-switching and creation logic for TimelineHost.
// Pure DOM/store coordinator (zero ComfyUI imports) so unit tests exercise the real production path.
import {parseJSON as defaultParseJSON, stringifyJSON as defaultStringifyJSON} from './h3c_project.mjs?v=13b1a5354f5a';

export function generateProjectId() {
  return (globalThis.crypto?.randomUUID?.() ?? `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 10)}`).replace(/-/g, '').slice(0, 16);
}

export function makeSequenceSlug(title, projectId) {
  const shortId = String(projectId || generateProjectId()).slice(0, 8);
  const clean = String(title ?? '')
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '')
    .slice(0, 40);
  return clean ? `${clean}_${shortId}` : `Project-${shortId}`;
}

export function isMatchableWorkflowSequence(sequence) {
  const seq = String(sequence ?? '').trim();
  return Boolean(seq && seq.toLowerCase() !== 'timeline');
}

export function isBlankProjectDraft(payload) {
  if (!payload || typeof payload !== 'object') return true;
  const timeline = payload.timeline && typeof payload.timeline === 'object' ? payload.timeline : {};
  if (Array.isArray(timeline.boxes) && timeline.boxes.length > 0) return false;
  if (String(timeline.prompt ?? '').trim()) return false;
  const story = timeline.story && typeof timeline.story === 'object' ? timeline.story : {};
  if (
    String(story.title ?? '').trim()
    || String(story.premise ?? '').trim()
    || String(story.rules ?? '').trim()
    || String(story.template ?? '').trim()
    || String(story.continuity_notes ?? '').trim()
    || (Array.isArray(story.idea_images) && story.idea_images.length > 0)
  ) {
    return false;
  }
  if (
    (Array.isArray(timeline.cast) && timeline.cast.length > 0)
    || (Array.isArray(timeline.audio_clips) && timeline.audio_clips.length > 0)
    || (Array.isArray(timeline.voice_clips) && timeline.voice_clips.length > 0)
    || Boolean(timeline.timed_text)
    || (Array.isArray(timeline.plates) && timeline.plates.length > 0)
  ) {
    return false;
  }
  return true;
}

function preservedSourcesFrom(rawTimeline, parseJSON = defaultParseJSON) {
  const preserved = {};
  if (!rawTimeline) return preserved;
  let old = rawTimeline;
  if (typeof rawTimeline === 'string') {
    try { old = parseJSON(rawTimeline); } catch { return preserved; }
  }
  if (!old || typeof old !== 'object' || Array.isArray(old)) return preserved;
  for (const key of ['pictures', 'refmods', 'qwen']) {
    if (old[key] != null) preserved[key] = old[key];
  }
  return preserved;
}

export function flushActiveEdits(host) {
  const active = typeof document !== 'undefined' ? document.activeElement : null;
  if (active && active !== document.body && typeof active.blur === 'function') {
    active.blur();
  }
  host.editor?.flushTyping?.();
}

export function resetEditorForProject(editor) {
  if (!editor) return;
  if (editor.typingTimer != null) {
    clearTimeout(editor.typingTimer);
    editor.typingTimer = null;
  }
  editor.selected = 0;
  editor.selectedIds?.clear?.();
  editor.selectionAnchor = 0;
  editor.selectedShot = 1;
  editor.picked = null;
  editor.lastGoodStatus = null;
  editor.followNote = '';
  editor._pendingSafetyDeleteToken = null;
  editor._loraOpenForBox = null;
  editor.loraError = '';
  editor.pendingGpuFlattens?.clear?.();
  editor.rangeIn = null;
  editor.rangeOut = null;
  editor.loopRange = false;
  if (editor.takes) {
    editor.takes.ticket = (editor.takes.ticket ?? 0) + 1;
    editor.takes.list = null;
    editor.takes.asked = null;
    editor.takes.shownBox = null;
    for (const section of [editor.takes.boxSection, editor.takes.bridgeSection]) {
      if (section) section.confirm = section.note = null;
    }
  }
  const continuitySheet = editor.checks?.continuitySheet ?? editor.check?.continuitySheet;
  if (continuitySheet) {
    if (typeof continuitySheet.resetForProject === 'function') {
      continuitySheet.resetForProject();
    } else {
      continuitySheet.close?.({restoreFocus: false});
      continuitySheet.identityMatrix = null;
      continuitySheet.identityMatrixError = '';
      continuitySheet.identityMatrixLoading = false;
      if ('_identityMatrixProjectKey' in continuitySheet) continuitySheet._identityMatrixProjectKey = null;
    }
  }
  for (const inspector of [
    editor.bridges?.seamInspector,
    editor.bridge?.seamInspector,
    editor.trackEditor?.overlap?.seamInspector,
    editor.trackEditor?.overlapInspector?.seamInspector,
    typeof editor.trackEditor?.overlapInspector?.close === 'function' ? editor.trackEditor.overlapInspector : null,
  ]) {
    inspector?.close?.({restoreFocus: false});
  }
  editor.setStatus?.(null);
}

export function resetHostProjectClients(host) {
  if (!host) return;
  if (typeof host.continuousExportClient?.reset === 'function') {
    host.continuousExportClient.reset();
  } else if ('continuousExportState' in host) {
    host.continuousExportState = null;
  }
  if (typeof host.stillBatchClient?.reset === 'function') {
    host.stillBatchClient.reset();
  } else if (typeof host.stillBatchClient?.clearOutcome === 'function') {
    host.stillBatchClient.clearOutcome();
  }
}

export function abortHostStoryJobs(host) {
  if (!host) return;
  if (!(host.storyJob || host.checkJob || host.storyAbort || host.checkAbort)) return;
  if (typeof host.cancelStoryJob === 'function') {
    try {
      Promise.resolve(host.cancelStoryJob()).catch(() => {});
    } catch {
      host.storyAbort?.abort?.();
      host.checkAbort?.abort?.();
    }
  } else {
    host.storyAbort?.abort?.();
    host.checkAbort?.abort?.();
  }
  host.storyJob = null;
  host.checkJob = null;
  host.storyAbort = null;
  host.checkAbort = null;
}

export function bindProjectState(host, {id, sequence, revision = 0, timeline, record = null, status = 'Saved'}, {
  findWidget,
  stringifyJSON = defaultStringifyJSON,
  onSwitched = null,
} = {}) {
  host.saved?.clearConflict?.();
  resetHostProjectClients(host);
  abortHostStoryJobs(host);
  const pidWidget = host.projectIdWidget ?? findWidget?.(host.node, 'project_id');
  if (pidWidget) pidWidget.value = id;
  host.node.properties ??= {};
  host.node.properties.h3c_project_id = id;
  if (record || revision > 0) host.node.properties.h3c_project_revision = revision;
  else delete host.node.properties.h3c_project_revision;
  const nameWidget = findWidget?.(host.node, 'name');
  if (sequence && nameWidget) nameWidget.value = sequence;
  host.projectStore.bind(id, revision, record?.disk_sig);
  if (record) host.projectStore.lastLoaded = record;
  if (record || revision > 0) {
    host._pendingFolder = null;
    host._currentFolder = typeof record?.folder === 'string' && record.folder.trim()
      ? record.folder.trim()
      : null;
  }
  const text = typeof timeline === 'string'
    ? timeline
    : stringifyJSON(timeline && typeof timeline === 'object' ? timeline : {version: 1, prompt: '', boxes: []});
  host.writeTimeline(text, true, true);
  resetEditorForProject(host.editor);
  host.editor?.load?.();
  host.history?.reset?.(host.historyState());
  host.node.setDirtyCanvas?.(true, true);
  host.schedule?.(0);
  host._projectStatus?.(status);
  onSwitched?.();
}

export function resetToBlankDraft(host, {
  title = '',
  folder = '',
  findWidget,
  stringifyJSON = defaultStringifyJSON,
  parseJSON = defaultParseJSON,
  onSwitched = null,
} = {}) {
  host.editor?.cancelPendingTyping?.();
  host.saved?.cancelPending?.();
  host.projectStore?.cancelPending?.();
  resetHostProjectClients(host);
  const cleanTitle = String(title ?? '').trim().slice(0, 120);
  const cleanFolder = String(folder ?? '').trim();
  const newPid = generateProjectId();
  const sequence = makeSequenceSlug(cleanTitle, newPid);
  const preserved = preservedSourcesFrom(host.widget?.value, parseJSON);
  const timeline = {
    version: 1,
    prompt: '',
    boxes: [],
    ...preserved,
    ...(cleanTitle ? {
      story: {
        title: cleanTitle,
        premise: '',
        rules: '',
        template: '',
        idea_images: [],
        continuity_notes: '',
      },
    } : {}),
  };
  bindProjectState(host, {
    id: newPid,
    sequence,
    revision: 0,
    timeline,
    record: null,
    status: '',
  }, {findWidget, stringifyJSON, onSwitched});
  host._pendingFolder = cleanFolder || null;
  host._currentFolder = cleanFolder || null;
  return {
    id: newPid,
    title: cleanTitle || sequence,
    sequence,
    revision: 0,
    timeline,
    ...(cleanFolder ? {folder: cleanFolder} : {}),
    unsaved: true,
  };
}

export async function switchTimelineProject(host, projectId, opts = {}) {
  if (host.project) throw new Error('Project switching is unavailable while attached to a Managed API project.');
  if (host.projectLoading) throw new Error('Another project operation is already in progress.');
  const reason = host.newProjectBusy?.('switch');
  if (reason) throw new Error(reason);
  const targetId = String(projectId ?? '').trim();
  if (!targetId) throw new Error('Choose a story to open.');
  if (!opts.skipFlush && host.saved?.hasConflict) {
    host.saved?.syncConflictBanner?.();
    throw new Error('Resolve the saved draft conflict before switching stories.');
  }
  host.projectLoading = true;
  try {
    if (!opts.skipFlush) {
      flushActiveEdits(host);
      await host.saved?.flush?.({ifDirty: true, throwOnConflict: true});
      if (host.removed) return null;
      if (host.saved?.hasConflict) {
        host.saved?.syncConflictBanner?.();
        throw new Error('Resolve the saved draft conflict before switching stories.');
      }
      const busyAfterFlush = host.newProjectBusy?.('switch');
      if (busyAfterFlush) throw new Error(busyAfterFlush);
    }
    const data = await host.projectStore.loadProject(targetId);
    if (host.removed) return null;
    const busyAfterLoad = host.newProjectBusy?.('switch');
    if (busyAfterLoad) throw new Error(busyAfterLoad);
    const proj = data?.project ?? data;
    if (!proj || typeof proj !== 'object') throw new Error(`Project ${targetId} could not be loaded.`);
    const pid = String(proj.id ?? proj.project_id ?? targetId).trim();
    const rev = typeof proj.revision === 'number' ? proj.revision : 0;
    const seq = String(proj.sequence ?? '').trim();
    const timeline = proj.timeline && typeof proj.timeline === 'object'
      ? proj.timeline
      : {version: 1, prompt: '', boxes: []};
    bindProjectState(host, {id: pid, sequence: seq, revision: rev, timeline, record: proj}, opts);
    return proj;
  } finally {
    host.projectLoading = false;
  }
}

export async function createTimelineProject(host, title = '', opts = {}) {
  if (host.project) throw new Error('Creating a new local story is unavailable while attached to a Managed API project.');
  if (host.projectLoading) throw new Error('Another project operation is already in progress.');
  const reason = host.newProjectBusy?.('create');
  if (reason) throw new Error(reason);
  if (host.saved?.hasConflict) {
    host.saved?.syncConflictBanner?.();
    throw new Error('Resolve the saved draft conflict before creating a new story.');
  }
  host.projectLoading = true;
  try {
    flushActiveEdits(host);
    await host.saved?.flush?.({ifDirty: true, throwOnConflict: true});
    if (host.removed) return null;
    if (host.saved?.hasConflict) {
      host.saved?.syncConflictBanner?.();
      throw new Error('Resolve the saved draft conflict before creating a new story.');
    }
    const busyAfterFlush = host.newProjectBusy?.('create');
    if (busyAfterFlush) throw new Error(busyAfterFlush);
    const cleanTitle = String(title ?? '').trim().slice(0, 120);
    const cleanFolder = String(opts?.folder ?? '').trim();
    if (opts?.createFolder && cleanFolder && typeof host.libraryRequest === 'function') {
      await host.libraryRequest('/h3c/library/folders', {action: 'create', name: cleanFolder});
      if (host.removed) return null;
      const busyAfterFolder = host.newProjectBusy?.('create');
      if (busyAfterFolder) throw new Error(busyAfterFolder);
    }
    if (!cleanTitle) {
      return resetToBlankDraft(host, {...opts, folder: cleanFolder});
    }
    const newPid = generateProjectId();
    const sequence = makeSequenceSlug(cleanTitle, newPid);
    const projectTitle = cleanTitle;
    const preserved = preservedSourcesFrom(host.widget?.value, opts.parseJSON ?? defaultParseJSON);
    const timeline = {
      version: 1,
      prompt: '',
      ...preserved,
      story: {
        title: cleanTitle,
        premise: '',
        rules: '',
        template: '',
        idea_images: [],
        continuity_notes: '',
      },
      boxes: [],
    };
    const prevPid = host.projectStore.projectId;
    const prevRev = host.projectStore.revision;
    const prevDiskSig = host.projectStore.diskSig;
    const prevLastLoaded = host.projectStore.lastLoaded;
    const prevStatusText = host.saved?.statusText?.() ?? (prevLastLoaded ? 'Saved' : '');
    host.projectStore.bind(newPid, 0);
    let res;
    try {
      const savePayload = {title: projectTitle, sequence, timeline};
      if (cleanFolder) savePayload.folder = cleanFolder;
      res = await host.projectStore.saveNow(savePayload);
      if (res?.conflict) throw new Error('Could not create story due to a revision conflict.');
    } catch (error) {
      host.projectStore.bind(prevPid, prevRev, prevDiskSig);
      host.projectStore.lastLoaded = prevLastLoaded;
      host._projectStatus?.(prevStatusText);
      throw error;
    }
    if (host.removed) return null;
    const rev = typeof res?.revision === 'number' ? res.revision : 1;
    const record = {
      version: 1,
      id: newPid,
      title: projectTitle,
      sequence,
      revision: rev,
      updated: res?.updated ?? Date.now() / 1000,
      ...(cleanFolder ? {folder: cleanFolder} : {}),
      ...(res?.disk_sig ? {disk_sig: res.disk_sig} : {}),
      timeline,
      story_settings: {},
    };
    bindProjectState(host, {id: newPid, sequence, revision: rev, timeline, record}, opts);
    return record;
  } finally {
    host.projectLoading = false;
  }
}

export async function handleCurrentProjectRemoved(host, ids = [], action = 'trash', opts = {}) {
  if (!host || host.removed || host.project) return {action: 'skipped'};
  // Cancel pending typing and debounced save timers FIRST so autosave never resurrects the removed project.
  host.editor?.cancelPendingTyping?.();
  host.saved?.cancelPending?.();
  host.projectStore?.cancelPending?.();
  resetHostProjectClients(host);
  abortHostStoryJobs(host);
  host._resetBatchState?.();
  resetEditorForProject(host.editor);
  host.projectStore?.bind?.(null, null);

  const removedSet = new Set((Array.isArray(ids) ? ids : [ids]).filter(Boolean).map(String));
  let activeProjects = [];
  try {
    const res = opts.listActiveProjects
      ? await opts.listActiveProjects()
      : await host.libraryRequest?.('/h3c/library/projects?view=active');
    if (host.removed) return {action: 'removed'};
    activeProjects = Array.isArray(res?.projects) ? res.projects : [];
  } catch {
    activeProjects = [];
  }

  const next = activeProjects.find((proj) => proj?.id && !removedSet.has(String(proj.id)));
  if (next) {
    try {
      await switchTimelineProject(host, next.id, {...opts, skipFlush: true});
      return {action: 'switched', projectId: next.id, reason: action};
    } catch {
      // Fall through to blank draft if the next project could not be loaded.
    }
  }
  const draft = resetToBlankDraft(host, opts);
  return {action: 'blank_draft', projectId: draft.id, reason: action};
}

export async function resolveUnboundWorkflowProject(host, sequence, {
  isCurrent = () => !host.removed,
  findWidget,
  onResolved = null,
  onUnmatched = null,
} = {}) {
  const seq = String(sequence ?? '').trim();
  let matchedId = null;
  if (isMatchableWorkflowSequence(seq) && typeof host.projectStore?.findProjectBySequence === 'function') {
    try {
      matchedId = await host.projectStore.findProjectBySequence(seq);
    } catch {
      matchedId = null;
    }
  }
  if (!isCurrent()) return null;

  if (matchedId) {
    const pidWidget = host.projectIdWidget ?? findWidget?.(host.node, 'project_id');
    if (pidWidget) pidWidget.value = matchedId;
    host.node.properties ??= {};
    host.node.properties.h3c_project_id = matchedId;
    const canvasRev = host.node.properties?.h3c_project_revision ?? null;
    host.projectStore.bind(matchedId, typeof canvasRev === 'number' ? canvasRev : undefined);
    try {
      const loaded = await host.projectStore.loadProject(matchedId);
      if (!isCurrent()) return null;
      onResolved?.(loaded, matchedId);
      return {matched: true, projectId: matchedId, loaded};
    } catch {
      if (!isCurrent()) return null;
      onUnmatched?.(matchedId);
      return {matched: true, projectId: matchedId, loaded: null};
    }
  }

  const pid = host.ensureProjectId();
  onUnmatched?.(pid);
  return {matched: false, projectId: pid, loaded: null};
}

export function canonicalJson(value) {
  if (typeof value === 'bigint') return value.toString();
  if (value === null || typeof value !== 'object') return JSON.stringify(value);
  if (Array.isArray(value)) {
    return `[${value.map((item) => {
      const encoded = canonicalJson(item);
      return encoded === undefined ? 'null' : encoded;
    }).join(',')}]`;
  }
  const entries = [];
  for (const k of Object.keys(value).sort()) {
    const encoded = canonicalJson(value[k]);
    if (encoded !== undefined) entries.push(`${JSON.stringify(k)}:${encoded}`);
  }
  return `{${entries.join(',')}}`;
}

export const EXTERNAL_SYNC_NOTICE_MS = 8000;

export function formatExternalSyncMessage(project) {
  if (!project || typeof project !== 'object') return 'Synced external update';
  const title = String(project.title || project.timeline?.story?.title || '').trim();
  const hasRev = typeof project.revision === 'number' && Number.isFinite(project.revision);
  if (title && hasRev) return `Synced external update: "${title}" (rev ${project.revision})`;
  if (title) return `Synced external update: "${title}"`;
  if (hasRev) return `Synced external update (rev ${project.revision})`;
  return 'Synced external update';
}

export function createExternalSyncNotifier({
  durationMs = EXTERNAL_SYNC_NOTICE_MS,
  getDocument = () => (typeof document !== 'undefined' ? document : null),
  setTimer = (fn, ms) => setTimeout(fn, ms),
  clearTimer = (id) => clearTimeout(id),
  onShow = () => {},
  onToast = () => {},
  onExpire = () => {},
  onClear = () => {},
} = {}) {
  let timer = null;
  let pendingToastDetail = null;
  let activeMessage = null;

  const stopTimer = () => {
    if (timer !== null) {
      clearTimer(timer);
      timer = null;
    }
  };

  const isDeferred = () => {
    const doc = getDocument();
    if (!doc) return false;
    if (doc.hidden) return true;
    if (typeof doc.hasFocus === 'function' && !doc.hasFocus()) return true;
    return false;
  };

  const startAutoDismiss = () => {
    stopTimer();
    timer = setTimer(() => {
      timer = null;
      activeMessage = null;
      pendingToastDetail = null;
      onExpire();
    }, durationMs);
  };

  const emitToast = (detail) => {
    onToast({
      severity: 'info',
      summary: 'Story updated externally',
      detail,
      life: durationMs,
    });
  };

  return {
    get activeMessage() { return activeMessage; },
    get pendingToastDetail() { return pendingToastDetail; },
    get hasTimer() { return timer !== null; },
    notify(project) {
      const detail = typeof project === 'string' ? project : formatExternalSyncMessage(project);
      stopTimer();
      activeMessage = detail;
      onShow(detail);
      if (isDeferred()) {
        pendingToastDetail = detail;
        return {detail, deferred: true};
      }
      pendingToastDetail = null;
      emitToast(detail);
      startAutoDismiss();
      return {detail, deferred: false};
    },
    flushDeferred() {
      if (!pendingToastDetail) return false;
      const doc = getDocument();
      if (doc?.hidden) return false;
      const detail = pendingToastDetail;
      pendingToastDetail = null;
      emitToast(detail);
      startAutoDismiss();
      return true;
    },
    dismiss() {
      stopTimer();
      pendingToastDetail = null;
      activeMessage = null;
      onExpire();
    },
    clear() {
      stopTimer();
      pendingToastDetail = null;
      activeMessage = null;
      onClear();
    },
    destroy() {
      stopTimer();
      pendingToastDetail = null;
      activeMessage = null;
    },
  };
}

export function sameExternalProjectState(host, project) {
  if (!project || typeof project !== 'object') return false;
  const currentSeq = String(host.sequenceName?.() ?? '').trim();
  const nextSeq = String(project.sequence ?? '').trim();
  if (nextSeq && currentSeq && nextSeq !== currentSeq) return false;
  const lastLoaded = host.projectStore?.lastLoaded;
  if (
    lastLoaded?.title !== undefined
    && lastLoaded?.title !== null
    && lastLoaded?.title !== ''
    && project.title !== undefined
    && String(project.title ?? '') !== String(lastLoaded.title)
  ) {
    return false;
  }
  if (
    lastLoaded?.story_settings
    && typeof lastLoaded.story_settings === 'object'
    && project.story_settings
    && typeof project.story_settings === 'object'
    && canonicalJson(lastLoaded.story_settings) !== canonicalJson(project.story_settings)
  ) {
    return false;
  }
  let curTimeline = null;
  try {
    const raw = host.widget?.value ?? host.editor?.host?.read?.() ?? '{}';
    curTimeline = typeof raw === 'string' ? defaultParseJSON(raw || '{}') : raw;
  } catch {
    return false;
  }
  const nextTimeline = project.timeline && typeof project.timeline === 'object' ? project.timeline : null;
  if (!nextTimeline) return false;
  return canonicalJson(curTimeline) === canonicalJson(nextTimeline);
}

export function shouldSyncProjectEvent(detail, store, hostSequence = '') {
  if (!detail) return false;
  if (detail.client_id && detail.client_id === store?.clientId) return false;
  const eventPid = String(detail.project_id ?? '').trim();
  if (store?.projectId && eventPid && eventPid === store.projectId) return true;
  const eventSeq = String(detail.sequence ?? '').trim();
  const localSeq = String(hostSequence ?? '').trim();
  const hasPersistedProject = Boolean(store?.lastLoaded) || (typeof store?.revision === 'number' && store.revision > 0);
  if (
    eventPid
    && eventSeq
    && localSeq
    && eventSeq === localSeq
    && isMatchableWorkflowSequence(localSeq)
    && !hasPersistedProject
  ) {
    return true;
  }
  return false;
}

export async function syncExternalProjectUpdate(host, {
  forceLoad = false,
  targetProjectId = null,
  isDirty = () => false,
  hasConflict = () => false,
  conflictProject = () => null,
  onApplied = null,
  onConflict = null,
  onUnchanged = null,
} = {}) {
  if (!host || host.removed || host.project || host.projectLoading || host.storyJob) {
    return {status: 'skipped'};
  }
  const store = host.projectStore;
  if (!store || store._inFlightSave) return {status: 'skipped'};
  const initialPid = store.projectId;
  const cleanTargetId = typeof targetProjectId === 'string' ? targetProjectId.trim() : '';
  const pid = cleanTargetId || initialPid;
  if (!pid) return {status: 'skipped'};
  const rebinding = Boolean(cleanTargetId && cleanTargetId !== initialPid);
  const shouldForceLoad = forceLoad || rebinding;
  if (!shouldForceLoad && (store._pendingPayload || store._queuedPayload)) {
    return {status: 'skipped'};
  }
  const gen = store._bindGen;
  const saveGen = store._saveGen ?? 0;
  const stillBound = () => !host.removed
    && !host.project
    && store.projectId === initialPid
    && store._bindGen === gen
    && (store._saveGen ?? 0) === saveGen
    && !store._inFlightSave;

  if (!shouldForceLoad) {
    let check;
    try {
      check = await store.checkExternalUpdate(pid);
    } catch {
      return {status: 'error'};
    }
    if (!stillBound()) return {status: 'stale'};
    if (!check?.changed) return {status: 'current', meta: check?.meta ?? null};
    const activeConflict = hasConflict() ? conflictProject() : null;
    if (
      activeConflict
      && check.meta
      && check.meta.revision === activeConflict.revision
      && (!check.meta.disk_sig || check.meta.disk_sig === activeConflict.disk_sig)
    ) {
      return {status: 'current', meta: check.meta};
    }
  }

  let loaded;
  try {
    loaded = await store.loadProject(pid, {bind: false});
  } catch {
    return {status: 'error'};
  }
  if (!stillBound()) return {status: 'stale'};
  const project = loaded?.project ?? null;
  if (!project || typeof project !== 'object') return {status: 'missing'};

  if (
    !rebinding
    && typeof project.revision === 'number'
    && typeof store.revision === 'number'
    && project.revision <= store.revision
    && (project.revision < store.revision || !project.disk_sig || !store.diskSig || project.disk_sig === store.diskSig)
  ) {
    return {status: 'current', project};
  }

  if (sameExternalProjectState(host, project)) {
    const appliedId = project.id || pid;
    host.node ??= {};
    host.node.properties ??= {};
    if (rebinding) {
      if (host.projectIdWidget) host.projectIdWidget.value = appliedId;
      host.node.properties.h3c_project_id = appliedId;
    }
    if (typeof project.revision === 'number') {
      host.node.properties.h3c_project_revision = project.revision;
    }
    store.bind(appliedId, project.revision, project.disk_sig);
    store.lastLoaded = project;
    onUnchanged?.(project);
    return {status: 'unchanged', project};
  }

  const locallyDirty = Boolean(
    isDirty()
    || host.editor?.hasPendingTyping
    || host.editor?.typingTimer != null
    || host.editor?.cast?.drafts?.size > 0
    || store._pendingPayload
    || store._inFlightSave
    || store._queuedPayload,
  );
  if (locallyDirty || hasConflict()) {
    onConflict?.(project);
    return {status: 'conflict', project};
  }

  const appliedId = project.id || pid;
  store.bind(appliedId, project.revision, project.disk_sig);
  store.lastLoaded = project;
  if (rebinding) {
    if (host.projectIdWidget) host.projectIdWidget.value = appliedId;
    host.node ??= {};
    host.node.properties ??= {};
    host.node.properties.h3c_project_id = appliedId;
  }
  onApplied?.(project);
  host.applyLoadedProject?.(project, {
    preserveSelection: true,
    note: 'Synced external update',
    checkpoints: Array.isArray(loaded?.checkpoints) ? loaded.checkpoints : null,
  });
  return {status: 'applied', project};
}
