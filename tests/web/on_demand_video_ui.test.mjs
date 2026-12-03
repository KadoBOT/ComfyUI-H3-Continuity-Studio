import test from 'node:test';
import assert from 'node:assert/strict';
import {installDom} from './fake_dom.mjs';
import {TimelineEditor} from '../../web/h3c_timeline_editor.mjs';
import {Studio} from '../../web/h3c_studio.mjs';
import {idleWatch} from '../../web/h3c_render_watch.mjs';

installDom();
const baseCreateElement = document.createElement;
document.createElement = tag => {
  const node = baseCreateElement(tag);
  Object.defineProperty(node, 'src', {
    get: () => node.getAttribute('src'), set: value => node.setAttribute('src', value),
  });
  node.matches = selector => selector === '.h3cx-message' ? node.className === 'h3cx-message'
    : selector === '.h3cx-live' ? node.className === 'h3cx-live'
    : selector === 'video:not(.h3cx-live)' ? tag === 'video' && node.className !== 'h3cx-live'
    : selector === `${tag}.h3cx-live` && node.className === 'h3cx-live';
  node.querySelectorAll = selector => node.children.filter(child => child.matches(selector));
  node.querySelector = selector => node.querySelectorAll(selector)[0] ?? null;
  node.pause = node.load = () => {};
  node.play = () => { node.paused = false; return Promise.resolve(); };
  node.paused = true;
  node.currentTime = 0;
  return node;
};

function editorWithStatus(boxes, status) {
  const editor = Object.create(TimelineEditor.prototype);
  editor.state = {version: 1, boxes};
  editor.selected = 1;
  editor.status = status;
  editor.queuing = false;
  editor.videoClock = status?.full_video_clock ?? status?.preview_video?.clock ?? null;
  editor.pickedLayer = () => null;
  return editor;
}

function makeStudio(status, {fullHref = null, projectAttached = false} = {}) {
  const studio = Object.create(Studio.prototype);
  for (const name of ['screen', 'badge', 'hint', 'fullButton', 'exportMasterButton', 'takeButton', 'switchButton',
    'fullLinks', 'takeLinks', 'takeOpen', 'takeDownload', 'pinButton', 'pinMenu', 'pinNote', 'soundtrackNote',
    'exportStatus', 'exportProgress', 'exportMessage']) {
    studio[name] = document.createElement('div');
  }
  studio.mobileMedia = {matches: false};
  studio.root = {hidden: false};
  studio.view = null;
  studio.pendingFullPlay = false;
  studio.pendingRegion = null;
  const buildCalls = [];
  const editor = {
    selected: 0,
    state: {boxes: [{id: 'a', frames: 22}, {id: 'b', frames: 17}]},
    status,
    host: {projectAttached},
    box() { return this.state.boxes[this.selected]; },
    statusOf(box) { return {status: 'done', video: {file: {filename: `${box.id}.mp4`}}}; },
    fullLink: Object.assign(document.createElement('a'), {hidden: !fullHref}),
    fullDownloadLink: Object.assign(document.createElement('a'), {hidden: !fullHref, download: fullHref ? 'seq_draft.mp4' : ''}),
    partialVideo: null,
    previewVideo: null,
    cast: {pinTargets: () => []},
  };
  if (fullHref) editor.fullLink.setAttribute('href', fullHref);
  studio.host = {
    editor,
    runningBox: () => null,
    viewUrl: file => `/view/${file.filename}`,
    buildVideo: (quality) => { buildCalls.push(quality); return Promise.resolve({ok: true}); },
  };
  studio.refresh = () => studio.refreshPlayer(idleWatch());
  return {studio, editor, buildCalls};
}

test('joinPreviewRegion stays available before a joined video is built when clips around the join are rendered', () => {
  const boxes = [
    {id: 'a', frames: 48, prompt: 'First'},
    {id: 'b', frames: 48, prompt: 'Second'},
    {id: 'c', frames: 48, prompt: 'Third'},
  ];
  const unbuiltSoFar = {
    ok: true,
    full_video: null,
    boxes: [{status: 'done'}, {status: 'done'}, {status: 'pending'}],
    video_export: {mode: 'so_far', can_build: true, boxes: 2, total: 3, ready: false, building: false},
  };
  const editor = editorWithStatus(boxes, unbuiltSoFar);
  const region = editor.joinPreviewRegion(1);
  assert.deepEqual(region, {start: 0.25, end: 3.75});

  // Clip 3 (index 2) is beyond video_export.boxes (2), so Play join must stay hidden.
  assert.equal(editor.joinPreviewRegion(2), null);

  // Full unbuilt timeline covers all joins.
  editor.status = {
    ok: true,
    full_video: null,
    boxes: [{status: 'done'}, {status: 'done'}, {status: 'done'}],
    video_export: {mode: 'full', can_build: true, boxes: 3, total: 3, ready: false, building: false},
  };
  assert.deepEqual(editor.joinPreviewRegion(2), {start: 2.25, end: 5.75});
});

test('Studio defaults to take view even when full video is available, and enables Full video when can_build', () => {
  const {studio} = makeStudio({
    ok: true,
    full_video: null,
    video_export: {mode: 'full', can_build: true, boxes: 2, total: 2, ready: false, quality: null, master_ready: false, needs_master: true, building: false, building_quality: null, error: ''},
  });
  studio.refreshPlayer(idleWatch());
  assert.equal(studio.takeButton.getAttribute('aria-pressed'), 'true');
  assert.equal(studio.fullButton.disabled, false);
  assert.equal(studio.exportMasterButton.hidden, false);

  // Even when a full video IS ready on disk, default view stays take until user clicks Full video.
  const ready = makeStudio({
    ok: true,
    full_video: {filename: 'seq_full.mp4'},
    video_export: {mode: 'full', can_build: true, boxes: 2, total: 2, ready: true, quality: 'master', master_ready: true, needs_master: false, building: false, building_quality: null, error: ''},
  }, {fullHref: '/view/seq_full.mp4'});
  ready.studio.refreshPlayer(idleWatch());
  assert.equal(ready.studio.takeButton.getAttribute('aria-pressed'), 'true');
  assert.equal(ready.studio.exportMasterButton.hidden, true);
});

test('clicking Full video triggers draft build when unbuilt and skips build when already ready', () => {
  const {studio, editor, buildCalls} = makeStudio({
    ok: true,
    full_video: null,
    video_export: {mode: 'full', can_build: true, boxes: 2, total: 2, ready: false, quality: null, master_ready: false, needs_master: true, building: false, building_quality: null, error: ''},
  });
  studio.openFullView();
  assert.deepEqual(buildCalls, ['draft']);
  assert.equal(studio.view, 'full');
  assert.equal(studio.pendingFullPlay, true);

  // When draft finishes and status updates, player loads draft with draft badge and clears pendingFullPlay.
  editor.status = {
    ok: true,
    full_video: {filename: 'seq_draft.mp4'},
    video_export: {mode: 'full', can_build: true, boxes: 2, total: 2, ready: true, quality: 'draft', master_ready: false, needs_master: true, building: false, building_quality: null, error: ''},
  };
  editor.fullLink.hidden = false;
  editor.fullLink.setAttribute('href', '/view/seq_draft.mp4');
  studio.refreshPlayer(idleWatch());
  assert.equal(studio.screen.firstElementChild.src, '/view/seq_draft.mp4');
  assert.equal(studio.badge.textContent, 'Draft preview · seams not blended');
  assert.equal(studio.pendingFullPlay, false);

  // Clicking Full video again while already ready must NOT trigger another build.
  studio.openFullView();
  assert.deepEqual(buildCalls, ['draft']);
});

test('Export master triggers master build and hides once master is ready', () => {
  const {studio, editor, buildCalls} = makeStudio({
    ok: true,
    full_video: {filename: 'seq_draft.mp4'},
    video_export: {mode: 'full', can_build: true, boxes: 2, total: 2, ready: true, quality: 'draft', master_ready: false, needs_master: true, building: false, building_quality: null, error: ''},
  }, {fullHref: '/view/seq_draft.mp4'});
  studio.refreshPlayer(idleWatch());
  assert.equal(studio.exportMasterButton.hidden, false);

  studio.requestExportMaster();
  assert.deepEqual(buildCalls, ['master']);

  // Once master completes, badge clears and Export master hides.
  editor.status = {
    ok: true,
    full_video: {filename: 'seq_full.mp4'},
    video_export: {mode: 'full', can_build: true, boxes: 2, total: 2, ready: true, quality: 'master', master_ready: true, needs_master: false, building: false, building_quality: null, error: ''},
  };
  editor.fullLink.setAttribute('href', '/view/seq_full.mp4');
  studio.view = 'full';
  studio.refreshPlayer(idleWatch());
  assert.equal(studio.exportMasterButton.hidden, true);
  assert.equal(studio.badge.textContent, '');
});

test('playRegion triggers draft build when unbuilt and seeks when ready, and leaving full view cancels pending actions', () => {
  const {studio, editor, buildCalls} = makeStudio({
    ok: true,
    full_video: null,
    video_export: {mode: 'full', can_build: true, boxes: 2, total: 2, ready: false, quality: null, master_ready: false, needs_master: true, building: false, building_quality: null, error: ''},
  });
  studio.playRegion({start: 1.5, end: 4.5});
  assert.deepEqual(buildCalls, ['draft']);
  assert.equal(studio.view, 'full');
  assert.deepEqual(studio.pendingRegion, {start: 1.5, end: 4.5});

  // Review Focus #5: switching back to take while building cancels pending auto-play and pendingRegion!
  studio.setView('take');
  assert.equal(studio.pendingFullPlay, false);
  assert.equal(studio.pendingRegion, null);

  // Even when the full video arrives now, Studio stays on take view.
  editor.status = {
    ok: true,
    full_video: {filename: 'seq_draft.mp4'},
    video_export: {mode: 'full', can_build: true, boxes: 2, total: 2, ready: true, quality: 'draft', master_ready: false, needs_master: true, building: false, building_quality: null, error: ''},
  };
  editor.fullLink.hidden = false;
  editor.fullLink.setAttribute('href', '/view/seq_draft.mp4');
  studio.refreshPlayer(idleWatch());
  assert.equal(studio.view, 'take');
  assert.equal(studio.screen.firstElementChild.src, '/view/a.mp4');

  // Now verify pendingRegion seeks cleanly when user stays in full view!
  const case2 = makeStudio({
    ok: true,
    full_video: null,
    video_export: {mode: 'full', can_build: true, boxes: 2, total: 2, ready: false, quality: null, master_ready: false, needs_master: true, building: false, building_quality: null, error: ''},
  });
  case2.studio.playRegion({start: 2.0, end: 5.0});
  case2.editor.status = {
    ok: true,
    full_video: {filename: 'seq_draft.mp4'},
    video_export: {mode: 'full', can_build: true, boxes: 2, total: 2, ready: true, quality: 'draft', master_ready: false, needs_master: true, building: false, building_quality: null, error: ''},
  };
  case2.editor.fullLink.hidden = false;
  case2.editor.fullLink.setAttribute('href', '/view/seq_draft.mp4');
  case2.studio.refreshPlayer(idleWatch());
  assert.equal(case2.studio.pendingRegion, null);
  assert.equal(case2.studio.screen.firstElementChild.currentTime, 2.0);
});

test('Play join button is visible inside Studio (.h3cx-studio) when clips around join are rendered', () => {
  const boxes = [
    {id: 'a', frames: 48, prompt: 'First'},
    {id: 'b', frames: 48, prompt: 'Second'},
  ];
  const editor = editorWithStatus(boxes, {
    ok: true,
    full_video: null,
    boxes: [{status: 'done'}, {status: 'done'}],
    video_export: {mode: 'full', can_build: true, boxes: 2, total: 2, ready: false, building: false},
  });
  editor.host = {context: () => 5};
  editor.connectedSets = () => ({images: new Set(), audios: new Set(), videos: new Set(), video_audios: new Set()});
  editor.box = () => boxes[1];
  editor.video = () => boxes[1];
  editor.pickedLabel = () => '';
  editor.pickedInfo = () => ({problems: [], warnings: [], tags: [], guides: [], mode: 'T2VA', fresh: false});
  editor.statusOf = () => ({status: 'done'});
  editor.generateLabel = () => 'Generate clip';
  editor.titleEl = document.createElement('span');
  editor.clipActions = document.createElement('div');
  editor.clipActions.closest = (sel) => sel.split(',').some(s => s.trim() === '.h3cx-studio') ? {} : null;
  editor.playJoinButton = document.createElement('button');
  editor.playJoinButton.hidden = true;
  editor.promptProblemEl = document.createElement('p');
  editor.dialogueField = document.createElement('div');
  editor.dialogueSelect = document.createElement('select');
  editor.boxRenderButton = document.createElement('button');
  editor.boxRenderButton.append(document.createElement('span'));
  editor.layerShotsNote = document.createElement('p');
  editor.layerTakesNote = document.createElement('p');
  editor.clipShotsEl = document.createElement('div');
  editor.clipTakesEl = document.createElement('div');
  editor.seedInput = {validity: {valid: true}};
  Object.defineProperty(editor, 'readOnly', {value: [], configurable: true});
  editor.queueBatch = false;
  editor.videoStatusOf = () => null;
  editor.modeEl = document.createElement('p');
  editor.convertRow = document.createElement('div');
  editor.effectivePromptEl = document.createElement('details');
  editor.checks = {render: () => {}};
  editor.bridges = {render: () => {}};
  editor.renderBridgeSwitch = () => {};
  editor.takes = {render: () => {}};
  editor.syncTakesEmpty = () => {};
  editor.stale = false;

  editor.renderPanelInfo();
  assert.equal(editor.playJoinButton.hidden, false, 'Play join must be visible inside .h3cx-studio');
});

test('pendingFullPlay forces autoplay across paused so_far placeholder and clears on Studio close', () => {
  const {studio, editor} = makeStudio({
    ok: true,
    preview_video: {file: {filename: 'seq_sofar_1.mp4'}, boxes: 1, total: 3},
    preview_video_building: true,
    video_export: {mode: 'so_far', can_build: true, boxes: 2, total: 3, ready: false, quality: 'draft', master_ready: false, needs_master: false, building: true, building_quality: 'draft', error: ''},
  }, {fullHref: '/view/seq_sofar_1.mp4'});
  editor.previewVideo = {boxes: 1, total: 3};
  studio.openFullView();
  assert.equal(studio.pendingFullPlay, true);
  // Placeholder video is loaded paused while clip 2 builds.
  const placeholder = studio.screen.firstElementChild;
  assert.equal(placeholder.src, '/view/seq_sofar_1.mp4');
  assert.equal(placeholder.paused, true);

  // Updated so_far arrives: must autoplay instead of staying paused from placeholder.
  editor.status = {
    ok: true,
    preview_video: {file: {filename: 'seq_sofar_2.mp4'}, boxes: 2, total: 3},
    preview_video_building: false,
    video_export: {mode: 'so_far', can_build: true, boxes: 2, total: 3, ready: true, quality: 'draft', master_ready: false, needs_master: false, building: false, building_quality: null, error: ''},
  };
  editor.previewVideo = {boxes: 2, total: 3};
  editor.fullLink.setAttribute('href', '/view/seq_sofar_2.mp4');
  studio.refreshPlayer(idleWatch());
  assert.equal(studio.screen.firstElementChild.src, '/view/seq_sofar_2.mp4');
  assert.equal(studio.screen.firstElementChild.autoplay, true, 'updated so_far must honor pendingFullPlay');

  // Closing Studio must clear pendingFullPlay and pendingRegion so they never leak to another Timeline.
  studio.pendingFullPlay = true;
  studio.pendingRegion = {start: 1, end: 3};
  studio.historyDialog = {close: () => {}};
  studio.giveBack = () => {};
  studio.snapshot = () => ({});
  studio.host.history = {endGroup: () => {}};
  studio.close();
  assert.equal(studio.pendingFullPlay, false);
  assert.equal(studio.pendingRegion, null);
});

