import test from 'node:test';
import assert from 'node:assert/strict';
import {registerHooks} from 'node:module';
import {installDom} from '../web/fake_dom.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
import {
  bindProjectState,
  resetToBlankDraft,
  switchTimelineProject,
  handleCurrentProjectRemoved,
} from '../../web/h3c_project_switch.mjs';
import {StillBatchClient, StillBatchControl} from '../../web/h3c_still_batch.mjs';
import {ContinuousExportClient} from '../../web/h3c_continuous_export_client.mjs';
import {Studio} from '../../web/h3c_studio.mjs';

installDom();
document.body ??= document.createElement('body');
document.addEventListener ??= () => {};
document.removeEventListener ??= () => {};
globalThis.matchMedia ??= () => ({matches: false, addEventListener() {}, removeEventListener() {}});
globalThis.innerWidth ??= 1280;
globalThis.innerHeight ??= 800;
globalThis.window ??= {
  addEventListener() {},
  removeEventListener() {},
  matchMedia: globalThis.matchMedia,
  innerWidth: 1280,
  innerHeight: 800,
};
globalThis.MutationObserver ??= class { observe() {} disconnect() {} };
globalThis.ResizeObserver ??= class { observe() {} disconnect() {} };
globalThis.localStorage ??= {getItem: () => null, setItem() {}, removeItem() {}};
const baseCreateElement = document.createElement;
document.createElement = (tag) => {
  const node = baseCreateElement(tag);
  if (node.style && typeof node.style.removeProperty !== 'function') {
    node.style.removeProperty = (k) => { delete node.style[k]; };
    node.style.setProperty ??= (k, v) => { node.style[k] = v; };
  }
  return node;
};

function makeSwitchHost(overrides = {}) {
  const nameWidget = {name: 'name', value: 'seq_a'};
  const pidWidget = {name: 'project_id', value: 'proj-A'};
  const timelineWidget = {name: 'timeline', value: '{"version":1,"prompt":"","boxes":[]}'};
  const host = {
    project: null,
    projectLoading: false,
    removed: false,
    node: {
      properties: {h3c_project_id: 'proj-A', h3c_project_revision: 1},
      widgets: [nameWidget, pidWidget, timelineWidget],
      setDirtyCanvas() {},
    },
    projectIdWidget: pidWidget,
    widget: timelineWidget,
    projectStore: {
      projectId: 'proj-A',
      revision: 1,
      diskSig: null,
      lastLoaded: null,
      bind(id, rev, sig) {
        this.projectId = id;
        this.revision = rev;
        this.diskSig = sig ?? null;
      },
      cancelPending() {},
      loadProject: async (id) => ({
        project: {
          id,
          sequence: `seq_${id}`,
          revision: 2,
          timeline: {version: 1, prompt: '', boxes: []},
        },
      }),
    },
    editor: {
      setStatus() {},
      load() {},
      flushTyping() {},
      cancelPendingTyping() {},
      clearReviseBoxes() {},
      box: () => null,
    },
    saved: {
      hasConflict: false,
      clearConflict() {},
      cancelPending() {},
      flush: async () => {},
    },
    writeTimeline(text) { timelineWidget.value = text; },
    historyState: () => ({}),
    history: {reset() {}},
    schedule() {},
    _projectStatus() {},
    ...overrides,
  };
  const findWidget = (node, name) => node.widgets.find((w) => w.name === name);
  return {host, findWidget, nameWidget, pidWidget, timelineWidget};
}

function makeStudioFixture() {
  const studio = Object.create(Studio.prototype);
  const events = [];
  studio.host = {
    history: {endGroup() {}},
    editor: {
      clearReviseBoxes() {},
      box: () => ({id: 'b1'}),
      setLaneView() {},
      renderTrack() {},
      renderHint() {},
      renderPanelInfo() {},
    },
  };
  studio.root = {hidden: false};
  studio.exportMenu = Object.assign(document.createElement('div'), {hidden: false});
  studio.exportMenuButton = document.createElement('button');
  studio.exportMenuButton.setAttribute('aria-expanded', 'true');
  studio.pinMenu = Object.assign(document.createElement('div'), {hidden: false});
  studio.pinButton = document.createElement('button');
  studio.pinNote = document.createElement('div');
  studio.projectActionNote = document.createElement('div');
  studio.borrowed = [];

  // Simulate open export dialog
  const exportDialog = Object.assign(document.createElement('dialog'), {
    open: true,
    close() { this.open = false; events.push('exportDialog.close'); },
    remove() { events.push('exportDialog.remove'); },
  });
  studio.exportDialog = exportDialog;
  studio._exportDialogSync = () => {};
  studio._exportDialogCleanup = () => { events.push('exportDialog.cleanup'); };
  studio._exportDialogFocus = {deactivate: (opts) => { events.push(`exportDialog.focus:${Boolean(opts?.restoreFocus)}`); }};

  // Simulate open export confirm dialog
  let confirmResult = null;
  studio.exportConfirmDialog = document.createElement('dialog');
  studio._closeExportConfirm = (res) => {
    confirmResult = res;
    events.push(`exportConfirm:${res}`);
  };

  studio._continuousExportNotice = 'Exporting Project A…';
  studio._continuousExportChecking = true;

  // Stub unrelated Studio methods called by onProjectSwitched / close
  for (const method of [
    'closeStageOverlays', 'hideConflictBanner', 'hidePersistenceErrorBanner',
    'hideModelPreflightBanner', 'hideSyncNotice', 'hideUndoToast', 'hideErrorNotice',
    'hideStatusToast', 'hideActivity', '_resetLivePip', '_hideStageMaskPreview',
    '_clearStageMaskImageCache', 'setScreen', 'closeGrabFrameMenu',
    'closeShortcutsDialog', 'closeHistory', 'applyTimelineExpanded',
    'invalidateSequencePlaylist', 'snapshot', 'refreshProjectTrigger',
    'refreshNativeStory', 'refreshCheckpoints', 'refresh',
    'returnStory', '_restoreLinkIcons', 'restore', 'endLive', 'setReferencesTab',
  ]) {
    studio[method] = () => {};
  }

  return {studio, exportDialog, events, getConfirmResult: () => confirmResult};
}

test('Studio.onProjectSwitched closes export menu, export dialog, export confirm dialog, and resets continuous export notices', () => {
  const {studio, exportDialog, events, getConfirmResult} = makeStudioFixture();

  studio.onProjectSwitched();

  assert.equal(studio.exportMenu.hidden, true);
  assert.equal(studio.exportMenuButton.getAttribute('aria-expanded'), 'false');
  assert.equal(studio.exportDialog, null);
  assert.equal(exportDialog.open, false);
  assert.equal(studio.exportConfirmDialog, null);
  assert.equal(studio._closeExportConfirm, null);
  assert.equal(getConfirmResult(), false);
  assert.equal(studio._continuousExportNotice, null);
  assert.equal(studio._continuousExportChecking, false);
  assert.ok(events.includes('exportDialog.close'));
  assert.ok(events.includes('exportDialog.cleanup'));
  assert.ok(events.includes('exportConfirm:false'));
});

test('Studio.close uses the same export and continuous export notice teardown contract', () => {
  const {studio, exportDialog, events, getConfirmResult} = makeStudioFixture();
  studio.closeToolsMenu = () => {};
  studio.libraryManager = null;

  studio.close();

  assert.equal(studio.exportMenu.hidden, true);
  assert.equal(studio.exportDialog, null);
  assert.equal(exportDialog.open, false);
  assert.equal(studio.exportConfirmDialog, null);
  assert.equal(getConfirmResult(), false);
  assert.equal(studio._continuousExportNotice, null);
  assert.equal(studio._continuousExportChecking, false);
  assert.ok(events.includes('exportDialog.close'));
  assert.ok(events.includes('exportConfirm:false'));
});

test('StillBatchClient.clearOutcome and reset clear lastOutcome and notify StillBatchControl to drop Project A errors and warnings', () => {
  let changeCalls = 0;
  const state = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [{id: 'b1', frames: 73, cut: true, prompt: 'Project B shot'}],
  }));

  const client = new StillBatchClient({
    readState: () => state,
    context: () => 'proj-A',
    contextFrames: () => 39,
    onChange: () => { changeCalls += 1; },
  });
  client.lastOutcome = {
    state: 'failed',
    completed: 1,
    total: 3,
    accepted: 0,
    skipped: 0,
    warnings: ['Project A warning: clip 1 skipped'],
    error: 'Project A still batch failed: model missing',
    failedLabel: 'Clip 1 First',
  };

  const control = new StillBatchControl({
    editor: {
      state,
      selected: 0,
      readOnly: [],
      contextFrames: () => 39,
      hasUnsavedPromptFields: () => false,
    },
    host: {
      stillBatch: () => client.batch,
      stillBatchOutcome: () => client.lastOutcome,
      startStillBatch: () => {},
      watch: () => null,
    },
  });

  // Before switch: Project A's error and warnings render in StillBatchControl
  control.renderDialog();
  assert.equal(control.dialogStatusEl.hidden, false);
  assert.match(control.dialogStatusEl.textContent, /Project A still batch failed/);
  assert.equal(control.warningsEl.hidden, false);
  assert.equal(control.warningsEl.children.length, 1);

  // Switching project via bindProjectState resets stillBatchClient and triggers onChange
  const {host, findWidget} = makeSwitchHost({stillBatchClient: client});
  bindProjectState(
    host,
    {id: 'proj-B', sequence: 'seq_b', revision: 1, timeline: {version: 1, prompt: '', boxes: []}},
    {findWidget},
  );

  assert.equal(client.lastOutcome, null);
  assert.equal(changeCalls, 1);

  // After switch: StillBatchControl renders no errors or warnings from Project A
  control.renderDialog();
  assert.equal(control.dialogStatusEl.hidden, true);
  assert.equal(control.dialogStatusEl.textContent, '');
  assert.equal(control.warningsEl.hidden, true);
  assert.equal(control.warningsEl.children.length, 0);

  // Direct clearOutcome() also clears lastOutcome and notifies listeners once
  client.lastOutcome = {state: 'done', completed: 1, total: 1, accepted: 1, skipped: 0, warnings: ['Warn'], error: ''};
  client.clearOutcome();
  assert.equal(client.lastOutcome, null);
  assert.equal(changeCalls, 2);
  // Calling again when already null is a no-op
  client.clearOutcome();
  assert.equal(changeCalls, 2);
});

test('Unguarded switch paths (resetToBlankDraft and handleCurrentProjectRemoved) abort and clear lingering storyJob and checkJob handles', async () => {
  // 1) resetToBlankDraft calls cancelStoryJob and clears handles
  const cancelledCalls = [];
  const storyAbort1 = new AbortController();
  const checkAbort1 = new AbortController();
  const {host: host1, findWidget: findWidget1} = makeSwitchHost({
    storyJob: {id: 'story-1'},
    checkJob: {id: 'check-1'},
    storyAbort: storyAbort1,
    checkAbort: checkAbort1,
    cancelStoryJob: async () => {
      cancelledCalls.push({story: host1.storyJob?.id, check: host1.checkJob?.id});
      host1.storyAbort?.abort();
      host1.checkAbort?.abort();
    },
  });

  resetToBlankDraft(host1, {title: 'Fresh Blank', findWidget: findWidget1});
  assert.deepEqual(cancelledCalls, [{story: 'story-1', check: 'check-1'}]);
  assert.equal(storyAbort1.signal.aborted, true);
  assert.equal(checkAbort1.signal.aborted, true);
  assert.equal(host1.storyJob, null);
  assert.equal(host1.checkJob, null);
  assert.equal(host1.storyAbort, null);
  assert.equal(host1.checkAbort, null);

  // 2) handleCurrentProjectRemoved aborts lingering jobs even when newProjectBusy would otherwise block switchTimelineProject
  const cancelledCalls2 = [];
  const storyAbort2 = new AbortController();
  const checkAbort2 = new AbortController();
  const {host: host2, findWidget: findWidget2} = makeSwitchHost({
    storyJob: {id: 'story-2'},
    checkJob: {id: 'check-2'},
    storyAbort: storyAbort2,
    checkAbort: checkAbort2,
    newProjectBusy: () => (host2.storyJob || host2.checkJob ? 'Busy running story/check job' : null),
    cancelStoryJob: async () => {
      cancelledCalls2.push({story: host2.storyJob?.id, check: host2.checkJob?.id});
      host2.storyAbort?.abort();
      host2.checkAbort?.abort();
    },
  });

  const removedRes = await handleCurrentProjectRemoved(host2, ['proj-A'], 'delete', {
    findWidget: findWidget2,
    listActiveProjects: async () => ({projects: [{id: 'proj-A'}, {id: 'proj-B'}]}),
  });
  assert.equal(removedRes.action, 'switched');
  assert.equal(removedRes.projectId, 'proj-B');
  assert.deepEqual(cancelledCalls2, [{story: 'story-2', check: 'check-2'}]);
  assert.equal(storyAbort2.signal.aborted, true);
  assert.equal(checkAbort2.signal.aborted, true);
  assert.equal(host2.storyJob, null);
  assert.equal(host2.checkJob, null);

  // 3) Guarded switchTimelineProject still blocks on newProjectBusy and Managed API projects
  const {host: guardedHost, findWidget: findWidget3} = makeSwitchHost({
    storyJob: {id: 'story-active'},
    newProjectBusy: () => 'Finish or cancel Story writing/checking first.',
  });
  await assert.rejects(
    switchTimelineProject(guardedHost, 'proj-B', {findWidget: findWidget3}),
    /Finish or cancel Story/,
  );
  assert.deepEqual(guardedHost.storyJob, {id: 'story-active'}, 'guarded switch must not cancel active job when blocked');

  const {host: managedHost, findWidget: findWidget4} = makeSwitchHost({
    project: {id: 'managed-1'},
  });
  await assert.rejects(
    switchTimelineProject(managedHost, 'proj-B', {findWidget: findWidget4}),
    /Managed API project/,
  );
});

test('TimelineHost._projectSwitchOptions().onSwitched resets stillBatchClient, cancels story/check jobs, and invokes continuousExportClient.reconcile alongside syncServerBatch', async () => {
  globalThis.__h3cTeardownMock = {
    rootGraph: {_nodes: [], links: new Map(), getNodeById: () => null},
    fetchImpl: async () => ({ok: true, status: 200, json: async () => ({}), text: async () => '{}'}),
    graphToPrompt: async () => ({output: {}, workflow: {nodes: []}}),
    extensions: [],
  };
  registerHooks({
    resolve(specifier, context, nextResolve) {
      if (specifier.endsWith('/scripts/app.js')) return {shortCircuit: true, url: 'h3c-teardown-mock://app.js'};
      if (specifier.endsWith('/scripts/api.js')) return {shortCircuit: true, url: 'h3c-teardown-mock://api.js'};
      return nextResolve(specifier, context);
    },
    load(url, context, nextLoad) {
      if (url === 'h3c-teardown-mock://app.js') {
        return {
          shortCircuit: true,
          format: 'module',
          source: `
            const m = globalThis.__h3cTeardownMock;
            export const app = {
              get rootGraph() { return m.rootGraph; },
              get graph() { return m.rootGraph; },
              canvas: { pause_rendering: false, setDirty() {} },
              ui: { settings: { getSettingValue() { return false; }, setSettingValue() {} } },
              registerExtension(ext) { m.extensions.push(ext); },
              graphToPrompt: (...args) => m.graphToPrompt(...args),
            };
          `,
        };
      }
      if (url === 'h3c-teardown-mock://api.js') {
        return {
          shortCircuit: true,
          format: 'module',
          source: `
            const m = globalThis.__h3cTeardownMock;
            export const api = {
              clientId: 'test-client',
              apiURL: (path) => path,
              fetchApi: (...args) => m.fetchImpl(...args),
              addEventListener() {},
              removeEventListener() {},
            };
          `,
        };
      }
      return nextLoad(url, context);
    },
  });

  const {TimelineHost} = await import('../../web/h3c_timeline.js');

  let activeScope = {projectId: 'proj-A', sequence: 'seq_a'};
  let syncServerBatchCalls = 0;
  let resetBatchCalls = 0;
  let cancelStoryCalls = 0;
  let stillResetCalls = 0;
  let reconcileCalls = 0;

  const contClient = new ContinuousExportClient({
    getScope: () => activeScope,
    fetchImpl: async () => ({ok: true, status: 200, json: async () => ({queue_running: [], queue_pending: []})}),
    onChange: () => {},
  });
  const origReconcile = contClient.reconcile.bind(contClient);
  contClient.reconcile = () => {
    reconcileCalls += 1;
    return origReconcile();
  };

  // Start a Project A continuous export run before switching to Project B
  const genA = contClient.beginQueuing('prompt-A', {scope: {projectId: 'proj-A', sequence: 'seq_a'}});
  contClient.markRunning('prompt-A', genA);

  const fakeHost = Object.create(TimelineHost.prototype);
  fakeHost.stillBatchClient = {reset: () => { stillResetCalls += 1; }};
  fakeHost.continuousExportClient = contClient;
  fakeHost.storyJob = {id: 'story-lingering'};
  fakeHost.checkJob = {id: 'check-lingering'};
  fakeHost.storyAbort = new AbortController();
  fakeHost.checkAbort = new AbortController();
  fakeHost._resetBatchState = () => { resetBatchCalls += 1; };
  fakeHost.syncServerBatch = async () => { syncServerBatchCalls += 1; };
  fakeHost.cancelStoryJob = async () => {
    cancelStoryCalls += 1;
    fakeHost.storyAbort?.abort();
    fakeHost.checkAbort?.abort();
  };

  // Switch active scope to Project B and invoke onSwitched()
  activeScope = {projectId: 'proj-B', sequence: 'seq_b'};
  const opts = fakeHost._projectSwitchOptions();
  opts.onSwitched();

  // Wait a microtask for reconcile() promise to settle
  await new Promise((r) => setTimeout(r, 0));

  assert.equal(resetBatchCalls, 1);
  assert.equal(stillResetCalls, 1);
  assert.equal(cancelStoryCalls, 1);
  assert.equal(fakeHost.storyJob, null);
  assert.equal(fakeHost.checkJob, null);
  assert.equal(syncServerBatchCalls, 1);
  assert.equal(reconcileCalls, 1);
  // Scope mismatch resets Project A's running export instead of leaking it into Project B
  assert.equal(contClient.phase, 'idle');
  assert.equal(contClient.snapshot().projectId, null);
  contClient.dispose();
});
