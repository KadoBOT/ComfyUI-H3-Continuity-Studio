import test from 'node:test';
import assert from 'node:assert/strict';
import {findAll, installDom} from './fake_dom.mjs';
import {TimelineEditor} from '../../web/h3c_timeline_editor.mjs';
import {Studio} from '../../web/h3c_studio.mjs';
import {idleWatch} from '../../web/h3c_render_watch.mjs';

installDom();
const baseCreateElement = document.createElement;
document.createElement = tag => {
  const node = baseCreateElement(tag);
  Object.defineProperty(node, 'src', {
    configurable: true,
    get: () => node.getAttribute('src'), set: value => node.setAttribute('src', value),
  });
  node.matches = selector => selector === '.h3cx-message' ? node.className === 'h3cx-message'
    : selector === '.h3cx-live' ? node.className === 'h3cx-live'
    : selector === 'video:not(.h3cx-live)' ? tag === 'video' && node.className !== 'h3cx-live'
    : selector === `${tag}.h3cx-live` ? node.className === 'h3cx-live'
    : selector === 'video' ? tag === 'video'
    : selector === 'audio' ? tag === 'audio'
    : selector.startsWith('.') ? node.classList.contains(selector.slice(1))
    : false;
  node.querySelectorAll = selector => findAll(node, child => child !== node && Boolean(child.matches?.(selector)));
  node.querySelector = selector => node.querySelectorAll(selector)[0] ?? null;
  node.loadCalls = 0;
  node.pauseCalls = 0;
  node.pause = () => { node.paused = true; node.pauseCalls += 1; };
  node.load = () => { node.loadCalls += 1; };
  node.play = () => { node.paused = false; return Promise.resolve(); };
  node.paused = true;
  node.currentTime = 0;
  node.playbackRate = 1;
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

function makeStudio(status, {fullHref = null, projectAttached = false, boxes = null, audioClips = null, timelineSize = null} = {}) {
  const studio = Object.create(Studio.prototype);
  for (const name of ['screen', 'badge', 'hint', 'fullButton', 'exportMasterButton', 'takeButton', 'switchButton',
    'fullLinks', 'takeLinks', 'takeOpen', 'takeDownload', 'pinButton', 'pinMenu', 'pinNote', 'soundtrackNote',
    'exportStatus', 'exportProgress', 'exportMessage']) {
    studio[name] = document.createElement('div');
  }
  studio.mobileMedia = {matches: false};
  studio.root = {hidden: false};
  studio.view = null;
  studio.sequencePlayer = null;
  studio.pendingFullPlay = false;
  studio.pendingRegion = null;
  const buildCalls = [];
  const state = {
    version: 1,
    boxes: boxes ?? [{id: 'a', frames: 22}, {id: 'b', frames: 17}],
    ...(audioClips ? {audio_clips: audioClips} : {}),
  };
  const editor = {
    selected: 0,
    state,
    status,
    playheadFrame: null,
    setPlayhead(frame) { this.playheadFrame = frame; },
    host: {projectAttached},
    box() { return this.state.boxes[this.selected]; },
    statusOf(box) {
      const fromStatus = this.status?.boxes?.find?.((item) => item?.id === box?.id);
      if (fromStatus) return fromStatus;
      return {status: 'done', video: {file: {filename: `${box.id}.mp4`}}};
    },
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
    timelineSize: timelineSize ? () => timelineSize : undefined,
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

test('seamless loop playback: videoClock 1-frame trim, auto-loop on full/1-clip take, session override, and reset on toggle', async () => {
  const {videoClock} = await import('../../web/h3c_partial_video.mjs');
  const {isLoopTrimActive} = await import('../../web/h3c_timeline_model.mjs');

  // 1. videoClock trims 1 frame from final clip when loop trim is active, and skips when tail-trimmed.
  const loopedState = {
    version: 1,
    boxes: [
      {id: 'a', frames: 73, exact: true, cut: true, prompt: 'Start.'},
      {id: 'b', frames: 48, exact: true, cut: true, prompt: 'End.', loop_to_start: true},
    ],
  };
  assert.equal(isLoopTrimActive(loopedState), true);
  assert.deepEqual(videoClock(loopedState), [
    [0, 120, 0, 1],
  ]);

  const tailTrimmed = {
    version: 1,
    boxes: [
      {id: 'a', frames: 73, exact: true, cut: true, prompt: 'Start.'},
      {id: 'b', frames: 48, exact: true, cut: true, trim_out: 40, prompt: 'End.', loop_to_start: true},
    ],
  };
  assert.equal(isLoopTrimActive(tailTrimmed), false);
  assert.deepEqual(videoClock(tailTrimmed), [
    [0, 113, 0, 1],
  ]);

  // Multi-clip with 1-frame last clip: isLoopTrimActive is true, and a 1-frame final span after a bridge is popped cleanly.
  const oneFrameLast = {
    version: 1,
    boxes: [
      {id: 'a', frames: 73, exact: true, cut: true, prompt: 'Start.'},
      {id: 'b', frames: 1, exact: true, cut: true, prompt: 'End.', loop_to_start: true},
    ],
    bridges: [{before: 'b', frames: 12, prompt: 'Bridge.'}],
  };
  assert.equal(isLoopTrimActive(oneFrameLast), true);
  assert.deepEqual(videoClock(oneFrameLast), [
    [0, 73, 0, 1],
    [73, 12, 73, 0],
  ]);

  // 2. Studio auto-enables native video.loop in 'full' view (not multi-clip 'take'), respects override, resets on toggle.
  const status = {
    ok: true,
    full_video: {filename: 'full.mp4', subfolder: '', type: 'output'},
    video_export: {mode: 'full', can_build: true, boxes: 2, total: 2, ready: true, quality: 'master', master_ready: true, needs_master: false, building: false, error: ''},
    boxes: [
      {id: 'a', status: 'done', video: {file: {filename: 'a.mp4', subfolder: '', type: 'output'}}},
      {id: 'b', status: 'done', video: {file: {filename: 'b.mp4', subfolder: '', type: 'output'}}},
    ],
  };
  const {studio} = makeStudio(status, {fullHref: '/view?filename=full.mp4'});
  studio.host.editor.state = structuredClone(loopedState);
  studio.host.editor.activeRange = () => null;
  studio.host.editor.loopRange = false;
  studio.activeVideo = () => studio.screen.querySelector('video:not(.h3cx-live)');

  // Multi-clip 'take' view does NOT auto-loop.
  studio.view = 'take';
  studio.refreshPlayer(idleWatch);
  let video = studio.activeVideo();
  assert.equal(video.loop, false, 'multi-clip take view should not auto-loop');

  // Switching to 'full' view auto-enables native video.loop.
  studio.view = 'full';
  studio.refreshPlayer(idleWatch);
  video = studio.activeVideo();
  assert.equal(video.loop, true, 'full view auto-loops when loop_to_start is enabled');

  // Explicit user toggle OFF overrides auto-loop for the session.
  studio.toggleLoop(false);
  assert.equal(video.loop, false, 'explicit user toggle disables auto-loop');
  studio.refreshPlayer(idleWatch);
  assert.equal(studio.activeVideo().loop, false, 'session override persists across refreshPlayer');

  // Toggling loop_to_start OFF then ON resets the session override.
  studio.host.editor.state.boxes[1].loop_to_start = false;
  studio.refreshPlayer(idleWatch);
  assert.equal(studio.activeVideo().loop, false);
  studio.host.editor.state.boxes[1].loop_to_start = true;
  studio.refreshPlayer(idleWatch);
  assert.equal(studio.activeVideo().loop, true, 're-enabling loop_to_start resets session override');

  // 1-clip looped timeline auto-loops in 'take' view too!
  studio.host.editor.state = {
    version: 1,
    boxes: [{id: 'a', frames: 73, exact: true, cut: true, prompt: 'Solo.', first: 'image1', loop_to_start: true}],
  };
  studio.host.editor.selected = 0;
  studio.view = 'take';
  studio.refreshPlayer(idleWatch);
  assert.equal(studio.activeVideo().loop, true, '1-clip looped timeline auto-loops in take view');
});

test('openFullView mounts SequencePlayer instantaneously with zero buildVideo calls, shows badge and Export master', () => {
  const {studio, buildCalls} = makeStudio({
    ok: true,
    full_video: null,
    boxes: [
      {id: 'a', status: 'done', video: {file: {filename: 'a.mp4'}}},
      {id: 'b', status: 'done', video: {file: {filename: 'b.mp4'}}},
    ],
    video_export: {mode: 'full', can_build: true, boxes: 2, total: 2, ready: false, quality: null, master_ready: false, needs_master: true, building: false, building_quality: null, error: ''},
  }, {boxes: [{id: 'a', frames: 48, exact: true}, {id: 'b', frames: 48, exact: true}], timelineSize: [960, 544]});

  studio.refreshPlayer(idleWatch());
  assert.equal(studio.fullButton.disabled, false);
  assert.equal(studio.fullButton.textContent, 'Full video');
  assert.equal(studio.exportMasterButton.hidden, false);
  assert.equal(studio.exportMasterButton.textContent, 'Export master');

  studio.openFullView();
  assert.deepEqual(buildCalls, [], 'opening Full video with rendered clips must NOT call buildVideo');
  assert.equal(studio.view, 'full');
  assert.ok(studio.sequencePlayer, 'SequencePlayer must be mounted');
  assert.equal(studio.screen.firstElementChild, studio.sequencePlayer.root);
  assert.equal(studio.screen.querySelectorAll('video').length, 2, 'at most 2 <video> slots mounted');
  assert.equal(studio.activePlayer()?.kind, 'sequence');
  assert.equal(studio.activeVideo(), null, 'activeVideo must not return internal SequencePlayer slot');
  assert.equal(studio.sequencePlayer.paused, false, 'instant preview auto-plays on openFullView');
  assert.equal(studio.badge.textContent, 'Instant preview · 2 clips');
  assert.equal(studio.exportMasterButton.hidden, false);
  assert.equal(studio.exportMasterButton.textContent, 'Export master');

  studio.setScreen();
});

test('openFullView on incomplete timeline mounts SequencePlayer with Video so far · 1/2 and Export video calls draft', () => {
  const {studio, editor, buildCalls} = makeStudio({
    ok: true,
    full_video: null,
    boxes: [
      {id: 'a', status: 'done', video: {file: {filename: 'a.mp4'}}},
      {id: 'b', status: 'pending'},
    ],
    video_export: {mode: 'so_far', can_build: true, boxes: 1, total: 2, ready: false, quality: null, master_ready: false, needs_master: false, building: false, building_quality: null, error: ''},
  }, {boxes: [{id: 'a', frames: 48, exact: true}, {id: 'b', frames: 48, exact: true}]});

  studio.openFullView();
  assert.deepEqual(buildCalls, [], 'opening Video so far must NOT call buildVideo');
  assert.equal(studio.fullButton.textContent, 'Video so far · 1/2');
  assert.equal(studio.badge.textContent, 'Video so far · clip 1 of 2 · instant preview');
  assert.equal(studio.exportMasterButton.hidden, false);
  assert.equal(studio.exportMasterButton.textContent, 'Export video');

  const firstPlayer = studio.sequencePlayer;
  assert.ok(firstPlayer);
  firstPlayer.seek(1.0);

  // Clicking Export video invokes buildVideo('draft').
  studio.requestExportMaster();
  assert.deepEqual(buildCalls, ['draft']);

  // While Clip 2 finishes rendering, updatePlaylist grows the existing SequencePlayer without resetting time.
  editor.status = {
    ok: true,
    full_video: null,
    boxes: [
      {id: 'a', status: 'done', video: {file: {filename: 'a.mp4'}}},
      {id: 'b', status: 'done', video: {file: {filename: 'b.mp4'}}},
    ],
    video_export: {mode: 'full', can_build: true, boxes: 2, total: 2, ready: false, quality: null, master_ready: false, needs_master: true, building: false, building_quality: null, error: ''},
  };
  studio.refreshPlayer(idleWatch());
  assert.equal(studio.sequencePlayer, firstPlayer, 'SequencePlayer instance is reused across playlist growth');
  assert.equal(firstPlayer.currentTime, 1.0, 'currentTime preserved when new clip finishes');
  assert.equal(firstPlayer.duration, 4.0);
  assert.equal(studio.fullButton.textContent, 'Full video');
  assert.equal(studio.badge.textContent, 'Instant preview · 2 clips');
  assert.equal(studio.exportMasterButton.textContent, 'Export master');

  studio.setScreen();
});

test('Export master from SequencePlayer builds master and switches cleanly to single MP4 when ready', () => {
  const {studio, editor, buildCalls} = makeStudio({
    ok: true,
    full_video: null,
    boxes: [
      {id: 'a', status: 'done', video: {file: {filename: 'a.mp4'}}},
      {id: 'b', status: 'done', video: {file: {filename: 'b.mp4'}}},
    ],
    video_export: {mode: 'full', can_build: true, boxes: 2, total: 2, ready: false, quality: null, master_ready: false, needs_master: true, building: false, building_quality: null, error: ''},
  }, {boxes: [{id: 'a', frames: 48, exact: true}, {id: 'b', frames: 48, exact: true}]});

  studio.openFullView();
  const seq = studio.sequencePlayer;
  assert.ok(seq);
  let released = 0;
  const origRelease = seq.release.bind(seq);
  seq.release = () => { released += 1; origRelease(); };
  seq.seek(1.5);
  seq.pause();

  studio.requestExportMaster();
  assert.deepEqual(buildCalls, ['master']);

  // Once Master MP4 arrives ready, Studio switches to single <video>, releases SequencePlayer, and hides Export master.
  editor.status = {
    ok: true,
    full_video: {filename: 'seq_full.mp4'},
    boxes: [
      {id: 'a', status: 'done', video: {file: {filename: 'a.mp4'}}},
      {id: 'b', status: 'done', video: {file: {filename: 'b.mp4'}}},
    ],
    video_export: {mode: 'full', can_build: true, boxes: 2, total: 2, ready: true, quality: 'master', master_ready: true, needs_master: false, building: false, building_quality: null, error: ''},
  };
  editor.fullLink.hidden = false;
  editor.fullLink.setAttribute('href', '/view/seq_full.mp4');
  studio.refreshPlayer(idleWatch());

  assert.equal(released, 1, 'SequencePlayer must be released when switching to Master MP4');
  assert.equal(studio.sequencePlayer, null);
  assert.equal(studio.screen.firstElementChild.tagName, 'VIDEO');
  assert.equal(studio.screen.firstElementChild.src, '/view/seq_full.mp4');
  assert.equal(studio.screen.firstElementChild.currentTime, 1.5, 'preserves playback moment across switch');
  assert.equal(studio.exportMasterButton.hidden, true);
  assert.equal(studio.badge.textContent, '');
});

test('playRegion on full view without MP4 plays directly via SequencePlayer with zero buildVideo calls', () => {
  const {studio, buildCalls} = makeStudio({
    ok: true,
    full_video: null,
    boxes: [
      {id: 'a', status: 'done', video: {file: {filename: 'a.mp4'}}},
      {id: 'b', status: 'done', video: {file: {filename: 'b.mp4'}}},
    ],
    video_export: {mode: 'full', can_build: true, boxes: 2, total: 2, ready: false, quality: null, master_ready: false, needs_master: true, building: false, building_quality: null, error: ''},
  }, {boxes: [{id: 'a', frames: 48, exact: true}, {id: 'b', frames: 48, exact: true}]});

  studio.playRegion({start: 1.25, end: 3.25, view: 'full', loop: true});
  assert.deepEqual(buildCalls, [], 'playRegion with rendered clips must NOT call buildVideo');
  assert.equal(studio.view, 'full');
  assert.ok(studio.sequencePlayer);
  assert.equal(studio.sequencePlayer.paused, false);
  assert.equal(studio.sequencePlayer.currentTime, 1.25);
  assert.equal(studio.sequencePlayer.loop, false, 'whole-video loop disabled during region playback');

  studio.setScreen();
});

test('letGo() while SequencePlayer is mounted releases all video and audio handles (Windows file-handle safety)', () => {
  const {studio} = makeStudio({
    ok: true,
    full_video: null,
    boxes: [
      {id: 'a', status: 'done', video: {file: {filename: 'a.mp4'}}},
      {id: 'b', status: 'done', video: {file: {filename: 'b.mp4'}}},
    ],
    soundtrack_files: {
      audio1: {filename: 'score.wav', subfolder: '', type: 'input'},
    },
    video_export: {mode: 'full', can_build: true, boxes: 2, total: 2, ready: false, quality: null, master_ready: false, needs_master: true, building: false, building_quality: null, error: ''},
  }, {
    boxes: [{id: 'a', frames: 48, exact: true}, {id: 'b', frames: 48, exact: true}],
    audioClips: [{slot: 'audio1', in_full_video: true, start: 0, duration: 4}],
  });

  studio.openFullView();
  const seq = studio.sequencePlayer;
  assert.ok(seq);
  const videos = seq.root.querySelectorAll('video');
  const audios = seq.root.querySelectorAll('audio');
  assert.equal(videos.length, 2);
  assert.equal(audios.length, 1);
  assert.ok(videos[0].getAttribute('src'), 'active video slot has src before letGo');
  assert.ok(audios[0].getAttribute('src'), 'soundtrack audio has src before letGo');

  let releaseCalls = 0;
  const origRelease = seq.release.bind(seq);
  seq.release = () => { releaseCalls += 1; origRelease(); };

  studio.letGo();
  assert.equal(releaseCalls, 1, 'letGo() must call sequencePlayer.release()');
  assert.equal(studio.sequencePlayer, null);
  for (const media of [...videos, ...audios]) {
    assert.equal(media.paused, true);
    assert.equal(media.getAttribute('src'), null, 'src attribute stripped for Windows file-handle safety');
    assert.ok(media.loadCalls >= 1, 'load() called to release file handle');
  }
});

test('togglePlayback, stepFrames, shuttle, seekTimeline, timelineFrameOf, and syncTransport work seamlessly on SequencePlayer', () => {
  const {studio, editor} = makeStudio({
    ok: true,
    full_video: null,
    boxes: [
      {id: 'a', status: 'done', video: {file: {filename: 'a.mp4'}}},
      {id: 'b', status: 'done', video: {file: {filename: 'b.mp4'}}},
    ],
    video_export: {mode: 'full', can_build: true, boxes: 2, total: 2, ready: false, quality: null, master_ready: false, needs_master: true, building: false, building_quality: null, error: ''},
  }, {boxes: [{id: 'a', frames: 48, exact: true}, {id: 'b', frames: 48, exact: true}]});

  const transportUpdates = [];
  studio.transport = {update(state) { transportUpdates.push(state); }};
  studio.openFullView();
  const seq = studio.sequencePlayer;
  assert.equal(seq.paused, false);

  // togglePlayback pauses then resumes
  studio.togglePlayback();
  assert.equal(seq.paused, true);
  assert.equal(transportUpdates.at(-1).playing, false);
  assert.equal(transportUpdates.at(-1).hasVideo, true);

  studio.togglePlayback();
  assert.equal(seq.paused, false);
  assert.equal(transportUpdates.at(-1).playing, true);

  // stepFrames pauses and advances exact frames
  seq.seek(0);
  studio.stepFrames(12);
  assert.equal(seq.paused, true);
  assert.ok(Math.abs(seq.currentTime - 0.5) < 1e-6);
  assert.equal(studio.timelineFrameOf(seq), 12);
  assert.equal(editor.playheadFrame, 12);

  // seekTimeline jumps across clip boundary into Clip 2
  studio.seekTimeline(60);
  assert.ok(Math.abs(seq.currentTime - 2.5) < 1e-6);
  assert.equal(editor.playheadFrame, 60);
  assert.equal(transportUpdates.at(-1).frame, 60);

  // shuttle forward 1x -> 2x -> stop
  studio.shuttle(1);
  assert.equal(seq.paused, false);
  assert.equal(seq.playbackRate, 1);
  studio.shuttle(1);
  assert.equal(seq.playbackRate, 2);
  studio.shuttle(0);
  assert.equal(seq.paused, true);
  assert.equal(seq.playbackRate, 1);

  studio.setScreen();
});

test('joinPreviewRegion returns seam region when adjacent clips have rendered videos even without video_export', () => {
  const boxes = [
    {id: 'a', frames: 48, exact: true, prompt: 'First'},
    {id: 'b', frames: 48, exact: true, prompt: 'Second'},
    {id: 'c', frames: 48, exact: true, prompt: 'Third'},
  ];
  const statusNoExport = {
    ok: true,
    boxes: [
      {id: 'a', status: 'done', video: {file: {filename: 'a.mp4'}}},
      {id: 'b', status: 'done', stack: {file: {filename: 'b_stack.mp4'}}},
      {id: 'c', status: 'pending'},
    ],
  };
  const editor = editorWithStatus(boxes, statusNoExport);
  assert.deepEqual(editor.joinPreviewRegion(1), {start: 0.25, end: 3.75});
  assert.equal(editor.joinPreviewRegion(2), null, 'clip 3 has no rendered video');

  // If Clip 1 is missing/pending and only Clips 2 & 3 are rendered with no export, contiguous SequencePlayer cannot reach seam 2.
  const gapAtStart = editorWithStatus(boxes, {
    ok: true,
    boxes: [
      {id: 'a', status: 'pending'},
      {id: 'b', status: 'done', video: {file: {filename: 'b.mp4'}}},
      {id: 'c', status: 'done', video: {file: {filename: 'c.mp4'}}},
    ],
  });
  assert.equal(gapAtStart.joinPreviewRegion(2), null, 'contiguous rendered prefix required for sequential join preview');
});

test('stale MP4 does not seek/stutter active SequencePlayer during status polls, and Export video shows Exporting video… while building', () => {
  const {studio, editor} = makeStudio({
    ok: true,
    preview_video: {file: {filename: 'seq_sofar_1.mp4'}, boxes: 1, total: 3},
    preview_video_building: true,
    boxes: [
      {id: 'a', status: 'done', video: {file: {filename: 'a.mp4'}}},
      {id: 'b', status: 'done', video: {file: {filename: 'b.mp4'}}},
      {id: 'c', status: 'pending'},
    ],
    video_export: {mode: 'so_far', can_build: true, boxes: 2, total: 3, ready: false, quality: 'draft', master_ready: false, needs_master: false, building: true, building_quality: 'draft', error: ''},
  }, {
    fullHref: '/view/seq_sofar_1.mp4',
    boxes: [{id: 'a', frames: 48, exact: true}, {id: 'b', frames: 48, exact: true}, {id: 'c', frames: 48, exact: true}],
  });
  editor.previewVideo = {boxes: 1, total: 3};
  studio.openFullView();
  const seq = studio.sequencePlayer;
  assert.ok(seq, 'mounts SequencePlayer over stale MP4');
  assert.equal(studio.fullButton.textContent, 'Video so far · 2/3');
  assert.equal(studio.exportMasterButton.hidden, false);
  assert.equal(studio.exportMasterButton.disabled, true);
  assert.equal(studio.exportMasterButton.textContent, 'Exporting video…');

  let seekCalls = 0;
  const origSeek = seq.seek.bind(seq);
  seq.seek = (t) => { seekCalls += 1; origSeek(t); };
  studio.refreshPlayer(idleWatch());
  assert.equal(seekCalls, 0, 'polling while stale MP4 link exists must not re-seek active SequencePlayer');

  studio.setScreen();
});

test('Fix #1: joinPreviewRegion ignores stale MP4 clock (ready:false) and uses SequencePlayer seam timing', () => {
  const boxes = [
    {id: 'a', frames: 48, exact: true, prompt: 'First'},
    {id: 'b', frames: 48, exact: true, prompt: 'Second'},
    {id: 'c', frames: 48, exact: true, prompt: 'Third'},
  ];
  // Stale 1-clip preview_video (clock only covers frames 0..48) after Clip 2 has rendered.
  const staleSoFarStatus = {
    ok: true,
    preview_video: {file: {filename: 'seq_sofar_1.mp4'}, boxes: 1, total: 3, frames: 48, clock: [[0, 48, 0, 1]]},
    boxes: [
      {id: 'a', status: 'done', video: {file: {filename: 'a.mp4'}}},
      {id: 'b', status: 'done', video: {file: {filename: 'b.mp4'}}},
      {id: 'c', status: 'pending'},
    ],
    video_export: {mode: 'so_far', can_build: true, boxes: 2, total: 3, ready: false, building: false},
  };
  const editor = editorWithStatus(boxes, staleSoFarStatus);
  assert.deepEqual(
    editor.joinPreviewRegion(1),
    {start: 0.25, end: 3.75},
    'must not be shadowed/hidden by stale 1-clip preview_video clock when Clip 2 is rendered',
  );

  // Stale full_video with outdated clock (e.g., before an insertion bridge rendered) must use updated SequencePlayer clock.
  const bridgeBoxes = [
    {id: 'a', frames: 48, exact: true, prompt: 'First'},
    {id: 'b', frames: 48, exact: true, prompt: 'Second'},
  ];
  const staleBridgeEditor = editorWithStatus(bridgeBoxes, {
    ok: true,
    full_video: {filename: 'seq_old_full.mp4'},
    full_video_clock: [[0, 96, 0, 1]],
    boxes: [
      {id: 'a', status: 'done', video: {file: {filename: 'a.mp4'}}},
      {id: 'b', status: 'done', video: {file: {filename: 'b.mp4'}}},
    ],
    bridges: [{box: 'b', status: 'done', video: {file: {filename: 'br_b.mp4'}, frames: 24}}],
    video_export: {mode: 'full', can_build: true, boxes: 2, total: 2, ready: false, building: false},
  });
  staleBridgeEditor.state.bridges = [{before: 'b', frames: 24, mode: 'insert', prompt: 'Bridge'}];
  // With rendered 24f insertion bridge, Clip 2 starts at output frame 72 (3.0s) -> [1.25, 4.75].
  assert.deepEqual(
    staleBridgeEditor.joinPreviewRegion(1),
    {start: 1.25, end: 4.75},
    'must compute seam time from updated clock rather than stale full_video_clock',
  );
});

test('Fix #2: playActiveRangeLoop uses SequencePlayer playlist.clock when on-disk MP4 is stale (ready:false)', () => {
  const {studio, editor, buildCalls} = makeStudio({
    ok: true,
    preview_video: {file: {filename: 'seq_sofar_1.mp4'}, boxes: 1, total: 2, frames: 48, clock: [[0, 48, 0, 1]]},
    boxes: [
      {id: 'a', status: 'done', video: {file: {filename: 'a.mp4'}}},
      {id: 'b', status: 'done', video: {file: {filename: 'b.mp4'}}},
    ],
    video_export: {mode: 'full', can_build: true, boxes: 2, total: 2, ready: false, quality: 'draft', master_ready: false, needs_master: true, building: false, building_quality: null, error: ''},
  }, {
    fullHref: '/view/seq_sofar_1.mp4',
    boxes: [{id: 'a', frames: 48, exact: true}, {id: 'b', frames: 48, exact: true}],
  });
  // Stale editor.videoClock only covers Clip 1 (0..48), whereas Clip 2 (48..96) is now rendered.
  editor.videoClock = [[0, 48, 0, 1]];
  editor.activeRange = () => ({inFrame: 24, outFrame: 72});
  editor.classifyActiveRange = () => ({kind: 'multi'});
  editor.loopRange = true;

  studio.playActiveRangeLoop();
  assert.deepEqual(buildCalls, [], 'looping across rendered clips must not invoke buildVideo');
  assert.equal(studio.view, 'full');
  assert.ok(studio.sequencePlayer, 'SequencePlayer must be mounted for stale-MP4 range loop');
  assert.equal(studio.sequencePlayer.paused, false);
  assert.ok(Math.abs(studio.sequencePlayer.currentTime - 1.0) < 1e-6, 'range starts at frame 24 (1.0s)');
  assert.equal(studio.sequencePlayer._region?.loop, true);
  assert.ok(Math.abs(studio.sequencePlayer._region.end - 3.0) < 1e-6, 'range ends at frame 72 (3.0s) via playlist.clock');

  studio.setScreen();
});

test('Fix #3: playRegion is a no-op while studio.moving is true after letGo() (Windows file-handle safety)', () => {
  const {studio, buildCalls} = makeStudio({
    ok: true,
    full_video: null,
    boxes: [
      {id: 'a', status: 'done', video: {file: {filename: 'a.mp4'}}},
      {id: 'b', status: 'done', video: {file: {filename: 'b.mp4'}}},
    ],
    video_export: {mode: 'full', can_build: true, boxes: 2, total: 2, ready: false, quality: null, master_ready: false, needs_master: true, building: false, building_quality: null, error: ''},
  }, {boxes: [{id: 'a', frames: 48, exact: true}, {id: 'b', frames: 48, exact: true}]});

  studio.openFullView();
  assert.ok(studio.sequencePlayer);
  studio.letGo();
  assert.equal(studio.moving, true);
  assert.equal(studio.sequencePlayer, null);
  assert.equal(studio.screen.firstElementChild.className, 'h3cx-message');

  // Attempting playRegion while takes are moving must NOT remount SequencePlayer or open media handles.
  studio.playRegion({start: 0.5, end: 2.5, view: 'full', loop: true});
  assert.equal(studio.sequencePlayer, null, 'must not mount SequencePlayer while moving');
  assert.equal(studio.screen.querySelectorAll('video').length, 0, 'must not open any <video> handles while moving');
  assert.equal(studio.screen.firstElementChild.className, 'h3cx-message', 'MOVING message must stay intact');
  assert.deepEqual(buildCalls, []);
});

test('syncTransport short-circuits playlist builds when media or inline playable is active and preserves hasVideo when unmounted', () => {
  const {studio, editor} = makeStudio({
    ok: true,
    full_video: null,
    boxes: [
      {id: 'a', status: 'done', video: {file: {filename: 'a.mp4'}}},
      {id: 'b', status: 'done', video: {file: {filename: 'b.mp4'}}},
    ],
    video_export: {mode: 'full', can_build: true, boxes: 2, total: 2, ready: false, quality: null, master_ready: false, needs_master: true, building: false, building_quality: null, error: ''},
  }, {boxes: [{id: 'a', frames: 48, exact: true}, {id: 'b', frames: 48, exact: true}]});

  const transportUpdates = [];
  studio.transport = {update(state) { transportUpdates.push(state); }};

  let playlistCalls = 0;
  const origPlaylist = studio.currentSequencePlaylist.bind(studio);
  studio.currentSequencePlaylist = () => {
    playlistCalls += 1;
    return origPlaylist();
  };

  let playableChecks = 0;
  const origPlayable = studio.hasSequencePlayable.bind(studio);
  studio.hasSequencePlayable = () => {
    playableChecks += 1;
    return origPlayable();
  };

  // 1. Active media mounted: must NOT call currentSequencePlaylist() or hasSequencePlayable().
  studio.openFullView();
  assert.ok(studio.sequencePlayer);
  playlistCalls = 0;
  playableChecks = 0;
  studio.syncTransport();
  assert.equal(playlistCalls, 0, 'active media must not invoke currentSequencePlaylist()');
  assert.equal(playableChecks, 0, 'active media must short-circuit before hasSequencePlayable()');
  assert.equal(transportUpdates.at(-1).hasVideo, true);

  // Unmount media for unmounted / expanded-timeline checks.
  studio.setScreen();

  // 2. Expanded timeline with inline playable clip: must NOT call currentSequencePlaylist() or hasSequencePlayable().
  studio.isTimelineExpanded = () => true;
  editor.expandedTimeline = {
    isInlinePlaying: () => false,
    hasAnyPlayableClip: () => true,
  };
  playlistCalls = 0;
  playableChecks = 0;
  studio.syncTransport();
  assert.equal(playlistCalls, 0, 'hasInlinePlayable must not invoke currentSequencePlaylist()');
  assert.equal(playableChecks, 0, 'hasInlinePlayable must short-circuit before hasSequencePlayable()');
  assert.equal(transportUpdates.at(-1).hasVideo, true);

  // 3. Unmounted & not expanded, fullLink hidden, playable sequence: uses lightweight check, never currentSequencePlaylist().
  studio.isTimelineExpanded = () => false;
  editor.fullLink.hidden = true;
  playlistCalls = 0;
  playableChecks = 0;
  studio.syncTransport();
  assert.equal(playlistCalls, 0, 'unmounted syncTransport must not invoke currentSequencePlaylist()');
  assert.equal(playableChecks, 1, 'unmounted syncTransport should call lightweight hasSequencePlayable()');
  assert.equal(transportUpdates.at(-1).hasVideo, true);

  // 4. Unmounted & not expanded, fullLink visible: short-circuits before hasSequencePlayable().
  editor.fullLink.hidden = false;
  playlistCalls = 0;
  playableChecks = 0;
  studio.syncTransport();
  assert.equal(playlistCalls, 0);
  assert.equal(playableChecks, 0);
  assert.equal(transportUpdates.at(-1).hasVideo, true);

  // 5. Unmounted & not expanded, fullLink hidden, unplayable sequence (first clip pending): hasVideo === false.
  editor.fullLink.hidden = true;
  editor.status = {
    ok: true,
    full_video: null,
    boxes: [{id: 'a', status: 'pending'}, {id: 'b', status: 'done', video: {file: {filename: 'b.mp4'}}}],
  };
  playlistCalls = 0;
  playableChecks = 0;
  studio.syncTransport();
  assert.equal(playlistCalls, 0);
  assert.equal(playableChecks, 1);
  assert.equal(transportUpdates.at(-1).hasVideo, false);
});

test('compact ruler scrub across multiple clips avoids playlist rebuilds and defers cross-clip video loads until release', () => {
  const boxes = Array.from({length: 6}, (_, i) => ({id: `c${i + 1}`, frames: 48, exact: true, cut: i > 0}));
  const statusBoxes = boxes.map((b) => ({id: b.id, status: 'done', video: {file: {filename: `${b.id}.mp4`}}}));
  const {studio, editor} = makeStudio({
    ok: true,
    full_video: null,
    boxes: statusBoxes,
    video_export: {mode: 'full', can_build: true, boxes: 6, total: 6, ready: false, quality: null, master_ready: false, needs_master: true, building: false, building_quality: null, error: ''},
  }, {boxes});

  const rafQueue = [];
  const timers = new Map();
  let nextTimerId = 1;
  const origRaf = globalThis.requestAnimationFrame;
  const origCancelRaf = globalThis.cancelAnimationFrame;
  const origSetTimeout = globalThis.setTimeout;
  const origClearTimeout = globalThis.clearTimeout;
  globalThis.requestAnimationFrame = (cb) => { rafQueue.push(cb); return rafQueue.length; };
  globalThis.cancelAnimationFrame = (id) => { rafQueue[id - 1] = null; };
  globalThis.setTimeout = (cb, ms) => { const id = nextTimerId++; timers.set(id, {cb, ms}); return id; };
  globalThis.clearTimeout = (id) => { timers.delete(id); };

  try {
    studio.openFullView();
    const seq = studio.sequencePlayer;
    assert.ok(seq, 'SequencePlayer must be mounted');

    // Track playlist rebuilds and <video> src loads during ruler drag.
    let playlistCalls = 0;
    const origPlaylist = studio.currentSequencePlaylist.bind(studio);
    studio.currentSequencePlaylist = () => {
      playlistCalls += 1;
      return origPlaylist();
    };
    let segmentLoads = 0;
    const origLoadSeg = seq._loadSegmentIntoActive.bind(seq);
    seq._loadSegmentIntoActive = (...args) => {
      segmentLoads += 1;
      return origLoadSeg(...args);
    };

    const flushRafs = () => {
      const batch = rafQueue.splice(0, rafQueue.length);
      for (const fn of batch) {
        if (fn) fn();
      }
    };

    // Start at clip 1 (frame 12)
    studio.seekTimeline(12, {scrubbing: true});
    flushRafs();
    assert.equal(playlistCalls, 0, 'mounted SequencePlayer reuses active playlist on drag start');
    assert.equal(segmentLoads, 0, 'same-clip scrub does not reload video');

    // Drag across clips 2..6 (10 moves)
    for (let i = 1; i <= 10; i += 1) {
      studio.seekTimeline(Math.min(280, i * 28), {scrubbing: true});
      flushRafs();
    }
    assert.equal(playlistCalls, 0, 'zero buildSequencePlaylist() calls during active scrubbing');
    assert.equal(segmentLoads, 0, 'zero intermediate <video> segment loads during rapid cross-clip drag');
    assert.equal(timers.size, 1, '120ms settle timer pending');

    // Release pointer at clip 6 (frame 264 -> 11.0s)
    studio.seekTimeline(264, {scrubbing: false});
    assert.equal(timers.size, 0, 'release cancels pending settle timer');
    assert.equal(segmentLoads, 1, 'release loads only the final target segment once');
    assert.equal(seq._activeIndex, 5);
    assert.equal(playlistCalls, 0, 'release reuses mounted playlist without unnecessary rebuild');

    // Verify unmounted scrub-session playlist cache: at most 1 currentSequencePlaylist() call on start, 0 on moves
    studio.setScreen();
    assert.equal(studio.sequencePlayer, null);
    editor.status = {
      ok: true,
      full_video: null,
      boxes: [{id: 'c1', status: 'pending'}],
    };
    playlistCalls = 0;
    studio.seekTimeline(10, {scrubbing: true});
    studio.seekTimeline(20, {scrubbing: true});
    studio.seekTimeline(30, {scrubbing: true});
    assert.equal(playlistCalls, 1, 'unmounted scrub caches playlist on drag start and reuses across moves');
    studio.seekTimeline(30, {scrubbing: false});
    assert.equal(studio._scrubPlaylist, null, 'scrub-session playlist cache cleared on scrubbing: false');
  } finally {
    studio.setScreen();
    globalThis.requestAnimationFrame = origRaf;
    globalThis.cancelAnimationFrame = origCancelRaf;
    globalThis.setTimeout = origSetTimeout;
    globalThis.clearTimeout = origClearTimeout;
  }
});



