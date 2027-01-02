import test from 'node:test';
import assert from 'node:assert/strict';
import {registerHooks} from 'node:module';
import {installDom} from '../web/fake_dom.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
import {
  abortHostStoryJobs,
  bindProjectState,
  createTimelineProject,
  resetEditorForProject,
  resetToBlankDraft,
  switchTimelineProject,
  handleCurrentProjectRemoved,
} from '../../web/h3c_project_switch.mjs';
import {StillBatchClient, StillBatchControl} from '../../web/h3c_still_batch.mjs';
import {ContinuousExportClient} from '../../web/h3c_continuous_export_client.mjs';
import {LibraryManager} from '../../web/h3c_library_manager.mjs';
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

let timelineHostPromise = null;
function loadTimelineHost() {
  if (timelineHostPromise) return timelineHostPromise;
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
  timelineHostPromise = import('../../web/h3c_timeline.js').then((mod) => mod.TimelineHost);
  return timelineHostPromise;
}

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

  // Simulate open dataset export dialog
  studio.datasetExportDialog = {
    isOpen: true,
    close() {
      this.isOpen = false;
      events.push('datasetExportDialog.close');
    },
  };

  studio._continuousExportNotice = 'Exporting Project A…';
  studio._continuousExportChecking = true;
  studio._dismissedExportError = 'Project A export failed';
  studio._lastExportError = 'Project A export failed';
  studio._lastExportAnnouncement = 'error:Project A export failed';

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

test('Studio.onProjectSwitched closes export dialogs including datasetExportDialog without restoring focus, and resets export error/notice state', () => {
  const {studio, exportDialog, events, getConfirmResult} = makeStudioFixture();

  studio.onProjectSwitched();

  assert.equal(studio.exportMenu.hidden, true);
  assert.equal(studio.exportMenuButton.getAttribute('aria-expanded'), 'false');
  assert.equal(studio.exportDialog, null);
  assert.equal(exportDialog.open, false);
  assert.equal(studio.exportConfirmDialog, null);
  assert.equal(studio._closeExportConfirm, null);
  assert.equal(getConfirmResult(), false);
  assert.equal(studio.datasetExportDialog.isOpen, false);
  assert.equal(studio._continuousExportNotice, null);
  assert.equal(studio._continuousExportChecking, false);
  assert.equal(studio._dismissedExportError, '');
  assert.equal(studio._lastExportError, '');
  assert.equal(studio._lastExportAnnouncement, '');
  assert.ok(events.includes('exportDialog.close'));
  assert.ok(events.includes('exportDialog.cleanup'));
  assert.ok(events.includes('exportDialog.focus:false'));
  assert.ok(events.includes('exportConfirm:false'));
  assert.ok(events.includes('datasetExportDialog.close'));
});

test('Studio.close uses the same export and error teardown contract, while direct closeExportDialog restores focus by default', () => {
  const {studio, exportDialog, events, getConfirmResult} = makeStudioFixture();
  studio.closeToolsMenu = () => {};
  studio.libraryManager = null;

  studio.close();

  assert.equal(studio.exportMenu.hidden, true);
  assert.equal(studio.exportDialog, null);
  assert.equal(exportDialog.open, false);
  assert.equal(studio.exportConfirmDialog, null);
  assert.equal(getConfirmResult(), false);
  assert.equal(studio.datasetExportDialog.isOpen, false);
  assert.equal(studio._continuousExportNotice, null);
  assert.equal(studio._continuousExportChecking, false);
  assert.equal(studio._dismissedExportError, '');
  assert.equal(studio._lastExportError, '');
  assert.equal(studio._lastExportAnnouncement, '');
  assert.ok(events.includes('exportDialog.close'));
  assert.ok(events.includes('exportDialog.focus:false'));
  assert.ok(events.includes('exportConfirm:false'));
  assert.ok(events.includes('datasetExportDialog.close'));

  const direct = makeStudioFixture();
  direct.studio.closeExportDialog();
  assert.ok(direct.events.includes('exportDialog.focus:true'));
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

test('StillBatchClient.reset() during an in-flight generateStill() interrupts the newly returned prompt_id and does not record an outcome', async () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [{id: 'b1', frames: 73, cut: true, prompt: 'Project A hero shot'}],
  }));
  let resolveGenerate;
  const interrupted = [];
  const client = new StillBatchClient({
    readState: () => state,
    context: () => 'proj-A',
    contextFrames: () => 39,
    generateStill: () => new Promise((resolve) => { resolveGenerate = resolve; }),
    interruptPrompt: async (promptId) => { interrupted.push(promptId); },
    onChange: () => {},
  });

  const runPromise = client.run([{boxId: 'b1', target: {kind: 'first'}}]);

  // Wait until _drive() reaches await this.generateStill(request)
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(client.busy, true);
  assert.equal(typeof resolveGenerate, 'function');

  // Reset while generateStill is still in-flight (currentPromptId is still null)
  client.reset();
  assert.equal(client.batch, null);
  assert.equal(client.busy, false);

  // Now the server responds with a queued prompt receipt
  resolveGenerate({prompt_id: 'prompt-in-flight-A', state: 'queued'});
  await runPromise;

  assert.deepEqual(interrupted, ['prompt-in-flight-A']);
  assert.equal(client.batch, null);
  assert.equal(client.lastOutcome, null);
});

test('Unguarded switch paths reset stillBatchClient/continuousExportClient and abort/clear lingering storyJob and checkJob handles (including sync-throw resilience)', async () => {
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

  // 2) abortHostStoryJobs handles synchronous throws from cancelStoryJob and still aborts & clears handles
  const syncThrowStoryAbort = new AbortController();
  const syncThrowCheckAbort = new AbortController();
  const syncThrowHost = {
    storyJob: {id: 'story-throw'},
    checkJob: {id: 'check-throw'},
    storyAbort: syncThrowStoryAbort,
    checkAbort: syncThrowCheckAbort,
    cancelStoryJob() { throw new Error('sync failure'); },
  };
  abortHostStoryJobs(syncThrowHost);
  assert.equal(syncThrowStoryAbort.signal.aborted, true);
  assert.equal(syncThrowCheckAbort.signal.aborted, true);
  assert.equal(syncThrowHost.storyJob, null);
  assert.equal(syncThrowHost.checkJob, null);
  assert.equal(syncThrowHost.storyAbort, null);
  assert.equal(syncThrowHost.checkAbort, null);

  // 3) handleCurrentProjectRemoved resets stillBatchClient + continuousExportClient + story/check jobs BEFORE listing active projects
  // so switchTimelineProject does NOT fail newProjectBusy() and fall back to resetToBlankDraft()
  const stateA = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [{id: 'b1', frames: 73, cut: true, prompt: 'Project A'}],
  }));
  const stillClient = new StillBatchClient({
    readState: () => stateA,
    context: () => 'proj-A',
    contextFrames: () => 39,
    onChange: () => {},
  });
  // Simulate paused still batch (stillClient.busy === true)
  stillClient.batch = {state: 'paused', stop: false, currentPromptId: null};

  const contClient = new ContinuousExportClient({
    getScope: () => ({projectId: 'proj-A', sequence: 'seq_a'}),
    fetchImpl: async () => ({ok: true, status: 200, json: async () => ({})}),
    onChange: () => {},
  });
  const genA = contClient.beginQueuing('prompt-A', {scope: {projectId: 'proj-A', sequence: 'seq_a'}});
  contClient.markRunning('prompt-A', genA);
  assert.equal(stillClient.busy, true);
  assert.equal(contClient.busy, true);

  let busyDuringList = null;
  const cancelledCalls2 = [];
  const storyAbort2 = new AbortController();
  const checkAbort2 = new AbortController();
  const {host: host2, findWidget: findWidget2} = makeSwitchHost({
    stillBatchClient: stillClient,
    continuousExportClient: contClient,
    storyJob: {id: 'story-2'},
    checkJob: {id: 'check-2'},
    storyAbort: storyAbort2,
    checkAbort: checkAbort2,
    newProjectBusy: () => (
      host2.storyJob || host2.checkJob || host2.stillBatchClient?.busy || host2.continuousExportClient?.busy
        ? 'Busy running story/still/export job'
        : null
    ),
    cancelStoryJob: async () => {
      cancelledCalls2.push({story: host2.storyJob?.id, check: host2.checkJob?.id});
      host2.storyAbort?.abort();
      host2.checkAbort?.abort();
    },
  });

  const removedRes = await handleCurrentProjectRemoved(host2, ['proj-A'], 'delete', {
    findWidget: findWidget2,
    listActiveProjects: async () => {
      busyDuringList = {
        stillBusy: stillClient.busy,
        contBusy: contClient.busy,
      };
      return {projects: [{id: 'proj-A'}, {id: 'proj-B'}]};
    },
  });
  assert.deepEqual(busyDuringList, {stillBusy: false, contBusy: false});
  assert.equal(removedRes.action, 'switched');
  assert.equal(removedRes.projectId, 'proj-B');
  assert.deepEqual(cancelledCalls2, [{story: 'story-2', check: 'check-2'}]);
  assert.equal(storyAbort2.signal.aborted, true);
  assert.equal(checkAbort2.signal.aborted, true);
  assert.equal(host2.storyJob, null);
  assert.equal(host2.checkJob, null);
  assert.equal(stillClient.busy, false);
  assert.equal(contClient.busy, false);
  contClient.dispose();

  // 4) Guarded switchTimelineProject still blocks on newProjectBusy and Managed API projects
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

test('TimelineHost._runStoryJob and runCheck do not clobber Project B jobs or write Project A results when aborted during start', async () => {
  const TimelineHost = await loadTimelineHost();

  // 1) _runStoryJob race: Project A aborted while startPromise is pending, Project B starts a new job
  let resolveStartA;
  let resolveStartB;
  let resolvePollB;
  const cancelledServerJobs = [];
  const replacedTimelines = [];

  const storyHost = Object.create(TimelineHost.prototype);
  storyHost.storyJob = null;
  storyHost.storyAbort = null;
  storyHost.storyProgress = '';
  storyHost.editor = {renderHead() {}};
  storyHost.replaceTimeline = (text) => { replacedTimelines.push(text); };
  storyHost.storyClient = {
    cancel: async (id) => { cancelledServerJobs.push(id); },
    pollJob: (jobId) => new Promise((resolve) => {
      if (jobId === 'job-B') resolvePollB = resolve;
    }),
  };

  const runA = storyHost._runStoryJob(new Promise((resolve) => { resolveStartA = resolve; }));
  assert.deepEqual(storyHost.storyJob, {id: null, starting: true});

  // Project switch aborts Project A while startPromise is still pending
  abortHostStoryJobs(storyHost);
  assert.equal(storyHost.storyJob, null);
  assert.equal(storyHost.storyAbort, null);

  // Project B starts its own story job
  const runB = storyHost._runStoryJob(new Promise((resolve) => { resolveStartB = resolve; }));
  const abortB = storyHost.storyAbort;
  assert.deepEqual(storyHost.storyJob, {id: null, starting: true});

  // Now Project A's startPromise resolves with a server job id
  resolveStartA({job: 'job-A'});
  await assert.rejects(runA, /Story job cancelled/);

  // Project A must cancel job-A on the server, never call replaceTimeline, and leave Project B's handles intact
  assert.deepEqual(cancelledServerJobs, ['job-A']);
  assert.deepEqual(replacedTimelines, []);
  assert.equal(storyHost.storyAbort, abortB);
  assert.deepEqual(storyHost.storyJob, {id: null, starting: true});

  // Project B completes normally
  resolveStartB({job: 'job-B'});
  await new Promise((r) => setTimeout(r, 0));
  assert.deepEqual(storyHost.storyJob, {id: 'job-B'});
  resolvePollB({state: 'done', result: {timeline: {version: 1, prompt: 'B', boxes: []}}});
  const resB = await runB;
  assert.equal(resB.timeline.prompt, 'B');
  assert.equal(replacedTimelines.length, 1);
  assert.equal(storyHost.storyJob, null);
  assert.equal(storyHost.storyAbort, null);

  // 2) runCheck race: Project A aborted while stillRequest is pending, Project B starts a new check
  let resolveCheckStartA;
  let resolveCheckStartB;
  let resolveCheckPollB;
  let checkCall = 0;
  const cancelledChecks = [];

  const checkHost = Object.create(TimelineHost.prototype);
  checkHost.checkJob = null;
  checkHost.checkAbort = null;
  checkHost._checkReport = null;
  checkHost.projectStore = {projectId: 'proj-A'};
  checkHost.widget = {value: '{"version":1,"prompt":"","boxes":[]}'};
  checkHost.saved = {flush: async () => {}};
  checkHost.captureSnapshotForStory = async () => ({snapshot: {t1: {inputs: {}}}, timelineId: 't1'});
  checkHost.sequenceName = () => 'seq_a';
  checkHost.refresh = async () => {};
  checkHost.showProgress = () => {};
  checkHost.editor = {checks: {render() {}}};
  checkHost.storyClient = {
    cancel: async (id) => { cancelledChecks.push(id); },
    pollJob: (jobId) => new Promise((resolve) => {
      if (jobId === 'check-B') resolveCheckPollB = resolve;
    }),
  };
  checkHost.stillRequest = () => {
    checkCall += 1;
    if (checkCall === 1) return new Promise((resolve) => { resolveCheckStartA = resolve; });
    return new Promise((resolve) => { resolveCheckStartB = resolve; });
  };

  const checkA = checkHost.runCheck(null, () => {});
  await new Promise((r) => setTimeout(r, 0));
  assert.deepEqual(checkHost.checkJob, {id: null, starting: true});

  abortHostStoryJobs(checkHost);
  assert.equal(checkHost.checkJob, null);
  assert.equal(checkHost.checkAbort, null);

  const checkB = checkHost.runCheck(null, () => {});
  await new Promise((r) => setTimeout(r, 0));
  const checkAbortB = checkHost.checkAbort;
  assert.deepEqual(checkHost.checkJob, {id: null, starting: true});

  resolveCheckStartA({ok: true, job: 'check-A'});
  await assert.rejects(checkA, /Continuity check cancelled/);

  assert.deepEqual(cancelledChecks, ['check-A']);
  assert.equal(checkHost.checkAbort, checkAbortB);
  assert.deepEqual(checkHost.checkJob, {id: null, starting: true});

  resolveCheckStartB({ok: true, job: 'check-B'});
  await new Promise((r) => setTimeout(r, 0));
  assert.deepEqual(checkHost.checkJob, {id: 'check-B'});
  resolveCheckPollB({state: 'done', result: {ok: true}});
  const checkResB = await checkB;
  assert.deepEqual(checkResB, {ok: true});
  assert.equal(checkHost.checkJob, null);
  assert.equal(checkHost.checkAbort, null);
});

test('End-to-end switchTimelineProject, cross-project applyLoadedProject, and newProject reset stillBatchClient and continuousExportClient without duplicate calls', async () => {
  const TimelineHost = await loadTimelineHost();

  // 1) Full switchTimelineProject + TimelineHost._projectSwitchOptions() end-to-end
  let syncServerBatchCalls = 0;
  let resetBatchCalls = 0;
  let stillResetCalls = 0;
  let contResetCalls = 0;
  let cancelStoryCalls = 0;

  const {host: baseHost} = makeSwitchHost();
  const fakeHost = Object.assign(Object.create(TimelineHost.prototype), baseHost, {
    stillBatchClient: {reset: () => { stillResetCalls += 1; }},
    continuousExportClient: {reset: () => { contResetCalls += 1; }},
    storyJob: null,
    checkJob: null,
    storyAbort: null,
    checkAbort: null,
    _resetBatchState: () => { resetBatchCalls += 1; },
    syncServerBatch: async () => { syncServerBatchCalls += 1; },
    cancelStoryJob: async () => {
      cancelStoryCalls += 1;
      fakeHost.storyAbort?.abort();
      fakeHost.checkAbort?.abort();
    },
  });

  await switchTimelineProject(fakeHost, 'proj-B', fakeHost._projectSwitchOptions());

  assert.equal(stillResetCalls, 1, 'stillBatchClient.reset should run once via bindProjectState');
  assert.equal(contResetCalls, 1, 'continuousExportClient.reset should run once via bindProjectState');
  assert.equal(cancelStoryCalls, 0);
  assert.equal(resetBatchCalls, 1);
  assert.equal(syncServerBatchCalls, 1);
  assert.equal(fakeHost.projectStore.projectId, 'proj-B');

  // Direct bindProjectState with lingering jobs aborts/cancels them exactly once (not duplicated in onSwitched)
  stillResetCalls = 0;
  contResetCalls = 0;
  resetBatchCalls = 0;
  syncServerBatchCalls = 0;
  fakeHost.storyJob = {id: 'story-lingering'};
  fakeHost.checkJob = {id: 'check-lingering'};
  fakeHost.storyAbort = new AbortController();
  fakeHost.checkAbort = new AbortController();
  bindProjectState(
    fakeHost,
    {id: 'proj-B2', sequence: 'seq_proj-B2', revision: 2, timeline: {version: 1, prompt: '', boxes: []}},
    fakeHost._projectSwitchOptions(),
  );
  assert.equal(stillResetCalls, 1);
  assert.equal(contResetCalls, 1);
  assert.equal(cancelStoryCalls, 1);
  assert.equal(resetBatchCalls, 1);
  assert.equal(syncServerBatchCalls, 1);
  assert.equal(fakeHost.storyJob, null);
  assert.equal(fakeHost.checkJob, null);
  fakeHost.projectStore.projectId = 'proj-B';

  // 2) Cross-project applyLoadedProject (Duplicate / Import JSON) resets clients & jobs; same-project sync does not
  stillResetCalls = 0;
  contResetCalls = 0;
  resetBatchCalls = 0;
  syncServerBatchCalls = 0;
  cancelStoryCalls = 0;
  fakeHost.storyJob = {id: 'story-same'};
  fakeHost.storyAbort = new AbortController();

  // Same-project reload (preserveSelection: true, same id)
  fakeHost.applyLoadedProject({
    id: 'proj-B',
    sequence: 'seq_proj-B',
    revision: 3,
    timeline: {version: 1, prompt: 'updated', boxes: []},
  }, {preserveSelection: true});
  assert.equal(stillResetCalls, 0);
  assert.equal(contResetCalls, 0);
  assert.equal(cancelStoryCalls, 0);
  assert.deepEqual(fakeHost.storyJob, {id: 'story-same'});

  // Cross-project load (different id)
  fakeHost.applyLoadedProject({
    id: 'proj-C',
    sequence: 'seq_proj-C',
    revision: 1,
    timeline: {version: 1, prompt: 'imported', boxes: []},
  });
  assert.equal(stillResetCalls, 1);
  assert.equal(contResetCalls, 1);
  assert.equal(cancelStoryCalls, 1);
  assert.equal(resetBatchCalls, 1);
  assert.equal(syncServerBatchCalls, 1);
  assert.equal(fakeHost.storyJob, null);
  assert.equal(fakeHost.projectStore.projectId, 'proj-C');

  // 3) TimelineHost.newProject resets stillBatchClient and continuousExportClient
  stillResetCalls = 0;
  contResetCalls = 0;
  resetBatchCalls = 0;
  syncServerBatchCalls = 0;
  const newProjHost = Object.assign(Object.create(TimelineHost.prototype), makeSwitchHost().host, {
    node: {
      graph: globalThis.__h3cTeardownMock.rootGraph,
      inputs: [],
      properties: {h3c_project_id: 'proj-A'},
      widgets: [
        {name: 'name', value: 'seq_a'},
        {name: 'project_id', value: 'proj-A'},
        {name: 'timeline', value: '{"version":1,"prompt":"","boxes":[]}'},
      ],
      setDirtyCanvas() {},
    },
    stillBatchClient: {reset: () => { stillResetCalls += 1; }},
    continuousExportClient: {reset: () => { contResetCalls += 1; }},
    newProjectBusy: () => null,
    configureProject() {},
    _resetBatchState: () => { resetBatchCalls += 1; },
    syncServerBatch: async () => { syncServerBatchCalls += 1; },
    showProgress() {},
    openStudio() {},
    isAutosaveEnabled: () => true,
  });
  newProjHost.widget = newProjHost.node.widgets[2];
  newProjHost.projectIdWidget = newProjHost.node.widgets[1];
  newProjHost.editor.markStale = () => {};

  await newProjHost.newProject();
  assert.equal(stillResetCalls, 1);
  assert.equal(contResetCalls, 1);
  assert.equal(resetBatchCalls, 1);
  assert.equal(syncServerBatchCalls, 1);
});

test('TimelineHost.newProjectBusy blocks on queued/running/paused serverBatch and video/delivery builds with action-specific copy', async () => {
  const TimelineHost = await loadTimelineHost();

  const makeGuardedHost = (overrides = {}) => {
    const {host: baseHost, findWidget} = makeSwitchHost();
    let resetBatchCalls = 0;
    const host = Object.assign(Object.create(TimelineHost.prototype), baseHost, {
      serverBatch: null,
      feed: null,
      directPromptIds: new Set(),
      storyJob: null,
      checkJob: null,
      submitting: false,
      _resetBatchState: () => { resetBatchCalls += 1; },
      syncServerBatch: async () => {},
      ...overrides,
    });
    return {host, findWidget, getResetBatchCalls: () => resetBatchCalls};
  };

  // 1) Server batches in queued, running, and paused states block switch and create and leave serverBatch intact.
  for (const state of ['queued', 'running', 'paused']) {
    const batch = {id: `batch-${state}`, sequence: 'seq_a', state};
    const {host, findWidget, getResetBatchCalls} = makeGuardedHost({serverBatch: batch});

    assert.match(host.newProjectBusy('switch') ?? '', /before switching projects\./i);
    assert.match(host.newProjectBusy('create') ?? '', /before creating a project\./i);
    assert.match(host.newProjectBusy() ?? '', /before creating a project\./i);

    await assert.rejects(
      switchTimelineProject(host, 'proj-B', {findWidget}),
      /before switching projects\./i,
    );
    await assert.rejects(
      createTimelineProject(host, 'Story B', {findWidget}),
      /before creating a project\./i,
    );
    assert.deepEqual(host.serverBatch, batch, `serverBatch (${state}) must remain intact when switch/create is blocked`);
    assert.equal(getResetBatchCalls(), 0, 'blocked switch/create must not clear host batch state');
  }

  // Non-blocking terminal batch states do not block.
  for (const state of ['done', 'failed', 'cancelled']) {
    const {host} = makeGuardedHost({serverBatch: {id: `batch-${state}`, sequence: 'seq_a', state}});
    assert.equal(host.newProjectBusy('switch'), null);
    assert.equal(host.newProjectBusy('create'), null);
  }

  // 2) Active background video and delivery builds block switch and create before clearing host state.
  const buildStatusCases = [
    {label: 'video_export.building', status: {video_export: {building: true}}},
    {label: 'delivery_video.building', status: {delivery_video: {building: true}}},
    {label: 'full_video_building', status: {full_video_building: true}},
    {label: 'partial_video_building', status: {partial_video_building: true}},
    {label: 'preview_video_building', status: {preview_video_building: true}},
  ];
  for (const {label, status} of buildStatusCases) {
    let clientResetCalls = 0;
    const {host, findWidget} = makeGuardedHost({
      continuousExportClient: {busy: false, reset: () => { clientResetCalls += 1; }},
    });
    host.editor.status = status;

    assert.match(host.newProjectBusy('switch') ?? '', /video export.*before switching projects\./i, `${label} must block switch`);
    assert.match(host.newProjectBusy('create') ?? '', /video export.*before creating a project\./i, `${label} must block create`);

    await assert.rejects(
      switchTimelineProject(host, 'proj-B', {findWidget}),
      /before switching projects\./i,
    );
    await assert.rejects(
      createTimelineProject(host, 'Story B', {findWidget}),
      /before creating a project\./i,
    );
    assert.equal(clientResetCalls, 0, `${label} rejection must occur before resetting host clients`);
  }

  // 3) Editor busy flags (batchBusy, flattening, importingVideos) also block switch/create/delete.
  for (const flag of ['batchBusy', 'flattening', 'importingVideos']) {
    const {host} = makeGuardedHost();
    host.editor[flag] = true;
    assert.match(host.newProjectBusy('switch') ?? '', /before switching projects\./i, `editor.${flag} must block switch`);
    assert.match(host.newProjectBusy('create') ?? '', /before creating a project\./i, `editor.${flag} must block create`);
    assert.match(host.newProjectBusy('delete') ?? '', /before deleting a project\./i, `editor.${flag} must block delete`);
  }
});

test('resetEditorForProject clears selectedIds, selectionAnchor, _loraOpenForBox, loraError, pendingGpuFlattens, and rangeIn/rangeOut/loopRange before syncSelectedIds runs', () => {
  const editor = {
    typingTimer: null,
    selected: 1,
    selectedIds: new Set(['b1', 'b2']),
    selectionAnchor: 1,
    selectedShot: 3,
    picked: 'take-9',
    lastGoodStatus: {ok: true},
    followNote: 'stale note',
    _loraOpenForBox: 'b2',
    loraError: 'HTTP 503 LoRA service down',
    pendingGpuFlattens: new Map([['b1', {promptId: 'p1'}]]),
    rangeIn: 12,
    rangeOut: 72,
    loopRange: true,
    state: {boxes: [{id: 'b1'}, {id: 'b2'}, {id: 'b3'}]},
    status: {ok: true},
    setStatus(next) { this.status = next; },
    syncSelectedIds() {
      const valid = new Set(this.state.boxes.map((b) => b.id));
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
    },
    load() {
      // Simulate loading Project B which also uses sequential IDs b1, b2
      this.state = {boxes: [{id: 'b1'}, {id: 'b2'}]};
      this.syncSelectedIds();
    },
  };

  resetEditorForProject(editor);
  assert.equal(editor.selected, 0);
  assert.equal(editor.selectedIds.size, 0);
  assert.equal(editor.selectionAnchor, 0);
  assert.equal(editor._loraOpenForBox, null);
  assert.equal(editor.loraError, '');
  assert.equal(editor.pendingGpuFlattens.size, 0);
  assert.equal(editor.rangeIn, null);
  assert.equal(editor.rangeOut, null);
  assert.equal(editor.loopRange, false);
  assert.equal(editor.status, null);

  editor.load();
  assert.deepEqual([...editor.selectedIds], ['b1'], 'only Project B first clip should be selected after load()');
});

test('Studio.onProjectSwitched shares _teardownTransientUi with Studio.close and closes all transient overlays, toasts, and caches', () => {
  const {studio, events} = makeStudioFixture();
  studio.host.editor.closeMarkerPopover = (opts) => { events.push(`closeMarkerPopover:${Boolean(opts?.restoreFocus)}`); };
  studio.closeHistory = (opts) => { events.push(`closeHistory:${Boolean(opts?.restoreFocus)}`); };
  studio.hideUndoToast = () => { events.push('hideUndoToast'); };
  studio._cancelComparePromotion = () => { events.push('_cancelComparePromotion'); };
  studio.invalidateSequencePlaylist = () => { events.push('invalidateSequencePlaylist'); };
  studio.transport = {frameCapture: {close: (opts) => { events.push(`frameCapture.close:${Boolean(opts?.restoreFocus)}`); }}};
  studio.closeToolsMenu = () => { events.push('closeToolsMenu'); };
  studio._stopReverseShuttle = () => { events.push('_stopReverseShuttle'); };
  studio._clearRegionPlayback = () => { events.push('_clearRegionPlayback'); };

  studio.onProjectSwitched();

  assert.ok(events.includes('invalidateSequencePlaylist'));
  assert.ok(events.includes('hideUndoToast'));
  assert.ok(events.includes('_cancelComparePromotion'));
  assert.ok(events.includes('closeMarkerPopover:false'));
  assert.ok(events.includes('closeHistory:false'));
  assert.ok(events.includes('datasetExportDialog.close'));
  assert.equal(events.filter((e) => e === 'datasetExportDialog.close').length, 1, 'datasetExportDialog.close should not be duplicated');
  assert.ok(events.includes('frameCapture.close:false'));
  assert.ok(events.includes('closeToolsMenu'));
  assert.ok(events.includes('_stopReverseShuttle'));
  assert.ok(events.includes('_clearRegionPlayback'));
});

test('Cross-project applyLoadedProject runs resetEditorForProject before load() and clears stale selection and LoRA state', async () => {
  const TimelineHost = await loadTimelineHost();
  const {host: baseHost} = makeSwitchHost();
  const loadOrder = [];
  const editor = {
    ...baseHost.editor,
    selected: 1,
    selectedIds: new Set(['b1', 'b2']),
    selectionAnchor: 1,
    _loraOpenForBox: 'b2',
    loraError: 'Stale Project A LoRA error',
    takes: {ticket: 1, list: ['t1'], asked: 'b1', shownBox: 'b1'},
    box: () => ({id: 'b2'}),
    setStatus(v) { loadOrder.push(`setStatus:${v}`); },
    load() {
      loadOrder.push(`load:selectedIds=${[...this.selectedIds].join(',')}:loraErr=${this.loraError}:loraOpen=${this._loraOpenForBox}`);
    },
  };
  const fakeHost = Object.assign(Object.create(TimelineHost.prototype), baseHost, {
    editor,
    _resetBatchState() {},
    syncServerBatch: async () => {},
  });

  // Cross-project load (different id) even with preserveSelection: true must reset editor state before load()
  fakeHost.applyLoadedProject({
    id: 'proj-B',
    sequence: 'seq_b',
    revision: 1,
    timeline: {version: 1, prompt: 'B', boxes: [{id: 'b1'}, {id: 'b2'}]},
  }, {preserveSelection: true});

  assert.equal(editor.selected, 0);
  assert.equal(editor.selectedIds.size, 0);
  assert.equal(editor.selectionAnchor, 0);
  assert.equal(editor._loraOpenForBox, null);
  assert.equal(editor.loraError, '');
  assert.deepEqual(loadOrder, [
    'setStatus:null',
    'load:selectedIds=:loraErr=:loraOpen=null',
  ]);
});

test('handleCurrentProjectRemoved clears paused serverBatch and video_export.building before switching with real TimelineHost.prototype.newProjectBusy', async () => {
  const TimelineHost = await loadTimelineHost();
  const {host: baseHost, findWidget} = makeSwitchHost();
  const host = Object.assign(Object.create(TimelineHost.prototype), baseHost, {
    serverBatch: {id: 'batch-paused', sequence: 'seq_a', state: 'paused'},
    feed: null,
    directPromptIds: new Set(),
    sequencePromptIds: new Set(),
    storyJob: null,
    checkJob: null,
    submitting: false,
    syncServerBatch: async () => {},
  });
  host.editor.status = {video_export: {building: true}};
  host.editor.setStatus = (next) => { host.editor.status = next; };

  // Confirm real TimelineHost.prototype.newProjectBusy blocks before removal cleanup
  assert.match(host.newProjectBusy('switch') ?? '', /before switching projects\./i);

  const result = await handleCurrentProjectRemoved(host, ['proj-A'], 'delete', {
    findWidget,
    listActiveProjects: async () => ({projects: [{id: 'proj-A'}, {id: 'proj-B'}]}),
  });

  assert.equal(result.action, 'switched');
  assert.equal(result.projectId, 'proj-B');
  assert.equal(host.serverBatch, null);
  assert.equal(host.editor.status, null);
  assert.equal(host.projectStore.projectId, 'proj-B');
});

test('switchTimelineProject and createTimelineProject re-check newProjectBusy after async awaits (TOCTOU protection)', async () => {
  // 1) switchTimelineProject becomes busy during saved.flush()
  {
    let busy = null;
    let loadCalls = 0;
    const {host, findWidget} = makeSwitchHost({
      newProjectBusy: () => busy,
    });
    host.saved.flush = async () => { busy = 'Busy started during flush'; };
    host.projectStore.loadProject = async () => { loadCalls += 1; return {project: {id: 'proj-B'}}; };

    await assert.rejects(
      switchTimelineProject(host, 'proj-B', {findWidget}),
      /Busy started during flush/,
    );
    assert.equal(loadCalls, 0, 'loadProject must not run if host became busy during flush');
    assert.equal(host.projectStore.projectId, 'proj-A');
  }

  // 2) switchTimelineProject becomes busy during projectStore.loadProject()
  {
    let busy = null;
    let writeCalls = 0;
    const {host, findWidget} = makeSwitchHost({
      newProjectBusy: () => busy,
      writeTimeline: () => { writeCalls += 1; },
    });
    host.projectStore.loadProject = async (id) => {
      busy = 'Busy started during loadProject';
      return {project: {id, sequence: 'seq_b', revision: 1, timeline: {version: 1, prompt: '', boxes: []}}};
    };

    await assert.rejects(
      switchTimelineProject(host, 'proj-B', {findWidget}),
      /Busy started during loadProject/,
    );
    assert.equal(writeCalls, 0, 'bindProjectState must not run if host became busy during loadProject');
    assert.equal(host.projectStore.projectId, 'proj-A');
  }

  // 3) createTimelineProject becomes busy during saved.flush()
  {
    let busy = null;
    let saveCalls = 0;
    const {host, findWidget} = makeSwitchHost({
      newProjectBusy: () => busy,
    });
    host.saved.flush = async () => { busy = 'Busy started during create flush'; };
    host.projectStore.saveNow = async () => { saveCalls += 1; return {revision: 1}; };

    await assert.rejects(
      createTimelineProject(host, 'New Story', {findWidget}),
      /Busy started during create flush/,
    );
    assert.equal(saveCalls, 0, 'saveNow must not run if host became busy during flush');
    assert.equal(host.projectStore.projectId, 'proj-A');
  }
});

test('LibraryManager blocks trashing and deleting currentId when adapter.busyReason("delete") is non-null', async () => {
  const posted = [];
  const statuses = [];
  const lm = Object.create(LibraryManager.prototype);
  lm._destroyed = false;
  lm._sessionSeq = 1;
  lm.mutationLock = {busy: false, run: (fn) => fn()};
  lm.menuOpenId = null;
  lm._activeMenuContext = null;
  lm.selected = new Set(['proj-A', 'proj-B']);
  lm._isFocusInActiveMenu = () => false;
  lm._isActiveSession = () => true;
  lm._clearMutationErrorStatus = () => {};
  lm.supportsDeleteMediaOption = () => true;
  lm.showStatus = (msg, isErr) => { statuses.push({msg, isErr}); };
  lm.clearStatus = () => {};
  lm.refresh = async () => {};
  lm.post = async (path, body) => {
    posted.push({path, body});
    return {ok: true, succeeded: body?.ids ?? [], failed: []};
  };
  lm.adapter = {
    currentId: () => 'proj-A',
    busyReason: (action) => (action === 'delete' ? 'Stop active render before deleting a project.' : null),
    onCurrentRemoved: async () => {},
    onMutated: () => {},
  };

  await lm.trashProject('proj-A');
  await lm.deleteSingle('proj-A', false, {useLock: false});
  await lm.runBulk(['proj-A', 'proj-B'], 'trash', {useLock: false});
  await lm.runBulk(['proj-A'], 'delete', {useLock: false});

  assert.equal(posted.length, 0, 'none of the current-project trash/delete requests should be sent while busy');
  assert.equal(statuses.length, 4);
  assert.ok(statuses.every((s) => s.isErr && /before deleting a project\./.test(s.msg)));

  // Non-current project deletion is still allowed
  await lm.deleteSingle('proj-B', false, {useLock: false});
  assert.equal(posted.length, 1);
  assert.match(posted[0].path, /\/proj-B\/delete$/);
});

test('resetEditorForProject resets ContinuitySheetModal and closes SeamInspectorModal instances without restoring focus', () => {
  const calls = [];
  const editor = {
    selected: 3,
    checks: {
      continuitySheet: {
        resetForProject() { calls.push('continuitySheet.resetForProject'); },
      },
    },
    bridges: {
      seamInspector: {
        close(opts) { calls.push(`bridges.seamInspector.close:${Boolean(opts?.restoreFocus)}`); },
      },
    },
    trackEditor: {
      overlap: {
        seamInspector: {
          close(opts) { calls.push(`overlap.seamInspector.close:${Boolean(opts?.restoreFocus)}`); },
        },
      },
    },
    setStatus(v) { calls.push(`setStatus:${v}`); },
  };

  resetEditorForProject(editor);

  assert.deepEqual(calls, [
    'continuitySheet.resetForProject',
    'bridges.seamInspector.close:false',
    'overlap.seamInspector.close:false',
    'setStatus:null',
  ]);
});
