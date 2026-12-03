// Shared project-switching and creation logic for TimelineHost.
// Pure DOM/store coordinator (zero ComfyUI imports) so unit tests exercise the real production path.
import {stringifyJSON as defaultStringifyJSON} from './h3c_project.mjs?v=e208a8947e2d';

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
  return clean ? `${clean}_${shortId}` : `story_${shortId}`;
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
  editor.selectedShot = 1;
  editor.picked = null;
  editor.lastGoodStatus = null;
  editor.followNote = '';
  if (editor.takes) {
    editor.takes.ticket = (editor.takes.ticket ?? 0) + 1;
    editor.takes.list = null;
    editor.takes.asked = null;
    editor.takes.shownBox = null;
    for (const section of [editor.takes.boxSection, editor.takes.bridgeSection]) {
      if (section) section.confirm = section.note = null;
    }
  }
  editor.setStatus(null);
}

export function bindProjectState(host, {id, sequence, revision = 0, timeline, record = null}, {
  findWidget,
  stringifyJSON = defaultStringifyJSON,
  onSwitched = null,
} = {}) {
  host.saved?.clearConflict?.();
  const pidWidget = host.projectIdWidget ?? findWidget?.(host.node, 'project_id');
  if (pidWidget) pidWidget.value = id;
  host.node.properties ??= {};
  host.node.properties.h3c_project_id = id;
  host.node.properties.h3c_project_revision = revision;
  const nameWidget = findWidget?.(host.node, 'name');
  if (sequence && nameWidget) nameWidget.value = sequence;
  host.projectStore.bind(id, revision, record?.disk_sig);
  if (record) host.projectStore.lastLoaded = record;
  const text = typeof timeline === 'string'
    ? timeline
    : stringifyJSON(timeline && typeof timeline === 'object' ? timeline : {version: 1, prompt: '', boxes: []});
  host.writeTimeline(text, true, true);
  resetEditorForProject(host.editor);
  host.editor?.load?.();
  host.history?.reset?.(host.historyState());
  host.node.setDirtyCanvas?.(true, true);
  host.schedule?.(0);
  host._projectStatus?.('Saved');
  onSwitched?.();
}

export async function switchTimelineProject(host, projectId, opts = {}) {
  if (host.project) throw new Error('Project switching is unavailable while attached to a Managed API project.');
  if (host.projectLoading) throw new Error('Another project operation is already in progress.');
  const reason = host.newProjectBusy?.();
  if (reason) throw new Error(reason);
  const targetId = String(projectId ?? '').trim();
  if (!targetId) throw new Error('Choose a story to open.');
  if (host.saved?.hasConflict) {
    host.saved?.syncConflictBanner?.();
    throw new Error('Resolve the saved draft conflict before switching stories.');
  }
  host.projectLoading = true;
  try {
    flushActiveEdits(host);
    await host.saved?.flush?.({ifDirty: true, throwOnConflict: true});
    if (host.removed) return null;
    if (host.saved?.hasConflict) {
      host.saved?.syncConflictBanner?.();
      throw new Error('Resolve the saved draft conflict before switching stories.');
    }
    const data = await host.projectStore.loadProject(targetId);
    if (host.removed) return null;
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
  const reason = host.newProjectBusy?.();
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
    const cleanTitle = String(title ?? '').trim().slice(0, 120);
    const newPid = generateProjectId();
    const sequence = makeSequenceSlug(cleanTitle, newPid);
    const projectTitle = cleanTitle || 'Untitled story';
    const timeline = {
      version: 1,
      prompt: '',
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
      res = await host.projectStore.saveNow({title: projectTitle, sequence, timeline});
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

export function canonicalJson(value) {
  if (typeof value === 'bigint') return value.toString();
  if (value === null || typeof value !== 'object') return JSON.stringify(value);
  if (Array.isArray(value)) return `[${value.map(canonicalJson).join(',')}]`;
  const keys = Object.keys(value).sort();
  return `{${keys.map((k) => `${JSON.stringify(k)}:${canonicalJson(value[k])}`).join(',')}}`;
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
    curTimeline = typeof raw === 'string' ? JSON.parse(raw || '{}') : raw;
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
  if (eventPid && eventSeq && localSeq && eventSeq === localSeq) return true;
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
  const gen = store._bindGen;
  const stillBound = () => !host.removed && !host.project && store.projectId === initialPid && store._bindGen === gen && !store._inFlightSave;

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
