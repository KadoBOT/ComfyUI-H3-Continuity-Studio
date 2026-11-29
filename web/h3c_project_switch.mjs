// Shared project-switching and creation logic for TimelineHost.
// Pure DOM/store coordinator (zero ComfyUI imports) so unit tests exercise the real production path.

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
  editor.selectedSeamIndex = null;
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
  stringifyJSON = JSON.stringify,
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
  host.projectStore.bind(id, revision);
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
    const prevLastLoaded = host.projectStore.lastLoaded;
    const prevStatusText = host.saved?.statusText?.() ?? (prevLastLoaded ? 'Saved' : '');
    host.projectStore.bind(newPid, 0);
    let res;
    try {
      res = await host.projectStore.saveNow({title: projectTitle, sequence, timeline});
      if (res?.conflict) throw new Error('Could not create story due to a revision conflict.');
    } catch (error) {
      host.projectStore.bind(prevPid, prevRev);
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
      timeline,
      story_settings: {},
    };
    bindProjectState(host, {id: newPid, sequence, revision: rev, timeline, record}, opts);
    return record;
  } finally {
    host.projectLoading = false;
  }
}
