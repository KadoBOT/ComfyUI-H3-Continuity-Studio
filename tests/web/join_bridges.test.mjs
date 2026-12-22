import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { installDom, findAll, buttonNamed } from './fake_dom.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
import * as tracks from '../../web/h3c_tracks.mjs';
import { BridgePanel, BRIDGE_QUICK_MOVEMENT_IDS, formatBridgeCamera } from '../../web/h3c_bridges.mjs';
import { TimelineEditor } from '../../web/h3c_timeline_editor.mjs';
import { Studio } from '../../web/h3c_studio.mjs';

function setupDom() {
  installDom();
  const proto = Object.getPrototypeOf(document.createElement('div'));
  proto.getBoundingClientRect ??= () => ({ left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100 });
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', { get: () => ({ valid: true }) });
  proto.querySelectorAll ??= () => [];
  proto.querySelector ??= () => null;
  proto.setCustomValidity ??= () => {};
  proto.focus ??= function focus() { document.activeElement = this; };
  proto.closest ??= function closest(selector) {
    const classes = String(selector || '')
      .split(',')
      .map((part) => part.trim())
      .filter((part) => part.startsWith('.'))
      .map((part) => part.slice(1));
    let cur = this;
    while (cur) {
      if (classes.some((name) => cur.classList?.contains?.(name))) return cur;
      cur = cur.parentNode;
    }
    return null;
  };
  if (!('isConnected' in proto)) {
    Object.defineProperty(proto, 'isConnected', {
      configurable: true,
      get() { return Boolean(this.parentNode); },
    });
  }
  globalThis.CustomEvent ??= class CustomEvent {
    constructor(type, init = {}) {
      this.type = type;
      this.bubbles = Boolean(init.bubbles);
      this.detail = init.detail;
    }
  };
  globalThis.getComputedStyle ??= () => ({ touchAction: '', getPropertyValue: () => '' });
  document.body ??= document.createElement('body');
}

const wav = { type: 'input', filename: 'voice.wav', subfolder: '' };
const lockedAudio = () => ({
  slot: 'audio1',
  file: wav,
  title: 'Voice',
  start: 0,
  source_start: 0,
  duration: 20,
  source_duration: 20,
  locked: true,
  in_full_video: true,
});

function makeState(extra = {}) {
  return model.parseState(JSON.stringify({
    version: 1,
    prompt: 'Noir rain street.',
    boxes: [
      { id: 'a', frames: 90, prompt: 'Neon bar.', seed: 1, cut: true },
      { id: 'b', frames: 90, prompt: 'Warm kitchen.', seed: 2, cut: true },
    ],
    ...extra,
  }));
}

function makeMockEditor(state, status, extra = {}) {
  return {
    state,
    selected: 1,
    stale: false,
    status,
    queuing: false,
    readOnly: [],
    commits: 0,
    queued: 0,
    host: {
      projectAttached: false,
      context: () => 39,
      viewUrl: (file) => `/view?filename=${file.filename}`,
      undoStep() {},
    },
    box() { return this.state.boxes[this.selected]; },
    statusOf(b) { return this.status?.boxes?.find((item) => item.id === b?.id); },
    bridgeStatusOf(id) { return this.status?.bridges?.find((item) => item.box === id); },
    joinPreviewRegion() { return { start: 2, end: 5.5 }; },
    commit() { this.commits += 1; },
    typed() {},
    queueBridge() { this.queued += 1; },
    ...extra,
  };
}

const doneBoxes = [{ id: 'a', status: 'done' }, { id: 'b', status: 'done' }];

test('BridgePanel empty state renders 3 mode buttons and allows In-Place Replace (0s) under locked audio', () => {
  setupDom();
  const state = makeState({ audio_clips: [lockedAudio()] });
  const ed = makeMockEditor(state, {
    ok: true,
    boxes: doneBoxes,
    bridges: [],
    replacement_unavailable: 'replacement bridges are switched off',
  });
  const panel = new BridgePanel(ed);
  panel.render();

  const editBtn = buttonNamed(panel.field, 'In-Place Replace (0s)');
  const flfBtn = buttonNamed(panel.field, 'FLF2VA Insert');
  const insertBtn = buttonNamed(panel.field, 'Latent Insert');
  assert.equal(editBtn.disabled, false, 'In-Place Replace (0s) must remain enabled when audio is locked');
  assert.equal(flfBtn.disabled, true, 'FLF2VA Insert must be disabled when audio is locked');
  assert.equal(insertBtn.disabled, true, 'Latent Insert must be disabled when audio is locked');

  editBtn.click();
  assert.equal(state.bridges.length, 1);
  assert.equal(state.bridges[0].mode, 'edit');
  assert.equal(state.bridges[0].left, 18);
  assert.equal(state.bridges[0].right, 19);
  assert.equal(state.bridges[0].audio_mode, 'keep_original');
  assert.equal(state.bridges[0].seam_mode, 'auto');
});

test('BridgePanel shows mode-adaptive controls, movement-only camera picker, seam cues, audio mode, bypass, and legacy replace migration banner', () => {
  setupDom();
  const state = makeState();
  model.insertBridge(state, 1, 'edit');
  const ed = makeMockEditor(state, {
    ok: true,
    boxes: doneBoxes,
    bridges: [{
      box: 'b',
      mode: 'edit',
      status: 'next',
      left: 18,
      right: 19,
      audio_mode: 'keep_original',
      dialogue_warnings: [{ kind: 'dialogue_keep_original', message: 'On-screen dialogue in edit window — original audio is kept' }],
    }],
    replacement_unavailable: 'replacement bridges are switched off',
  });
  const panel = new BridgePanel(ed);
  panel.render();

  // Edit mode shows split slider, camera bar, seam cues, audio mode, bypass, and dialogue warning badge
  assert.equal(panel.splitSlider.hidden, false);
  assert.equal(panel.leftField.hidden, false);
  assert.equal(panel.cameraRow.hidden, false);
  assert.equal(panel.seamRow.hidden, false);
  assert.equal(panel.audioRow.hidden, false);
  assert.equal(panel.bypassButton.hidden, false);
  assert.equal(panel.badgesEl.hidden, false);
  assert.match(panel.badgesEl.textContent, /On-screen dialogue/);

  // Adjust split slider
  panel.splitSlider.value = '22';
  panel.splitSlider.fire('input');
  assert.equal(state.bridges[0].left, 22);
  assert.equal(state.bridges[0].right, 15);

  // Pick camera movement via movement-only modal
  panel.cameraPickButton.click();
  assert.ok(panel.cameraPicker?.isOpen());
  assert.equal(findAll(panel.cameraPicker.root, (n) => n.classList?.contains('h3cam-modes')).length, 0);
  findAll(panel.cameraPicker.root, (n) => n.dataset?.id === 'move-whip-pan')[0].click();
  findAll(panel.cameraPicker.root, (n) => n.classList?.contains('h3cam-vchip') && n.textContent === 'Whip-pan Right')[0].click();
  findAll(panel.cameraPicker.root, (n) => n.getAttribute?.('aria-label') === 'Camera speed Fast')[0].click();
  buttonNamed(panel.cameraPicker.root, 'Apply movement').click();
  assert.equal(state.bridges[0].camera.movement_id, 'move-whip-pan');
  assert.equal(state.bridges[0].camera.variant_id, 'whip-right');
  assert.equal(state.bridges[0].camera.movement, 'Whip-pan');
  assert.equal(state.bridges[0].camera.speed, 'fast');
  panel.render();
  assert.match(panel.cameraSummaryEl.textContent, /Whip-pan/i);

  // Seam mode & audio mode & bypass toggles
  buttonNamed(panel.seamRow, 'Motion blur').click();
  assert.equal(state.bridges[0].seam_mode, 'motion_blur');
  buttonNamed(panel.audioRow, 'Regenerate audio').click();
  assert.equal(state.bridges[0].audio_mode, 'regenerate');
  panel.bypassButton.click();
  assert.equal(state.bridges[0].bypass, true);
  panel.render();
  assert.equal(panel.bypassButton.getAttribute('aria-pressed'), 'true');
  panel.bypassButton.click();
  assert.equal('bypass' in state.bridges[0], false);

  // Switch to flf2va: hides split slider and audio mode, keeps seam cues + camera + bypass
  model.setBridgeMode(state, 1, 'flf2va');
  panel.render();
  assert.equal(panel.splitSlider.hidden, true);
  assert.equal(panel.audioRow.hidden, true);
  assert.equal(panel.seamRow.hidden, false);
  assert.equal(panel.cameraRow.hidden, false);
  assert.equal(panel.bypassButton.hidden, false);

  // Switch to insert: hides split slider, seam cues, and audio mode; keeps camera + bypass
  model.setBridgeMode(state, 1, 'insert');
  panel.render();
  assert.equal(panel.splitSlider.hidden, true);
  assert.equal(panel.audioRow.hidden, true);
  assert.equal(panel.seamRow.hidden, true);
  assert.equal(panel.cameraRow.hidden, false);
  assert.equal(panel.bypassButton.hidden, false);

  // Clear camera
  panel.cameraClearButton.click();
  assert.equal('camera' in state.bridges[0], false);

  // Legacy replace with replacement_unavailable shows migration banner and migrates to edit
  state.bridges = [{ before: 'b', mode: 'replace', left: 14, right: 15, seed: 7, prompt: 'Old.' }];
  ed.status.bridges = [{ box: 'b', mode: 'replace', status: 'unavailable', note: 'replacement bridges are switched off' }];
  panel.render();
  assert.equal(panel.migrationEl.hidden, false);
  assert.match(panel.migrationEl.textContent, /Legacy replacement bridge/);
  buttonNamed(panel.migrationEl, 'Switch to In-Place Replace (0s)').click();
  assert.equal(state.bridges[0].mode, 'edit');
  assert.equal(state.bridges[0].left, 14);
  assert.equal(state.bridges[0].right, 15);
  panel.destroy?.();
});

test('AI Draft Bridge forwards bridge_mode, left_frames, right_frames, camera, seam_mode, and audio_mode without auto-rendering', async () => {
  setupDom();
  const state = makeState();
  model.insertBridge(state, 1, 'edit', {
    left: 18,
    right: 19,
    seam_mode: 'rack_focus',
    audio_mode: 'keep_original',
    camera: { movement_id: 'move-push-pull', variant_id: 'push-in', movement: 'Push In', direction: 'Forward toward subject', speed: 'slow', amplitude: 'normal' },
  });
  const hostCalls = [];
  const ed = makeMockEditor(state, {
    ok: true,
    boxes: doneBoxes,
    bridges: [{ box: 'b', mode: 'edit', status: 'next' }],
  });
  ed.host.draftBridge = async (payload) => {
    hostCalls.push(payload);
    return { ok: true, prompt: 'Slow dolly push with brief soft defocus into the warm kitchen.' };
  };

  const panel = new BridgePanel(ed);
  panel.render();
  assert.equal(panel.draftButton.hidden, false);
  assert.equal(panel.draftButton.disabled, false);
  await panel.draftWithAI();

  assert.equal(hostCalls.length, 1);
  assert.equal(hostCalls[0].beforeBoxId, 'a');
  assert.equal(hostCalls[0].afterBoxId, 'b');
  assert.equal(hostCalls[0].bridgeMode, 'edit');
  assert.equal(hostCalls[0].leftFrames, 18);
  assert.equal(hostCalls[0].rightFrames, 19);
  assert.equal(hostCalls[0].seamMode, 'rack_focus');
  assert.equal(hostCalls[0].audioMode, 'keep_original');
  assert.deepEqual(hostCalls[0].camera, state.bridges[0].camera);
  assert.equal(state.bridges[0].prompt, 'Slow dolly push with brief soft defocus into the warm kitchen.');
  assert.equal(ed.queued, 0, 'AI Draft Bridge must never auto-queue GPU');
});

test('editChunkFromRange creates zero-time edit bridge on cross-cut seam and renderSeamBanner exposes In-Place Replace (0s)', () => {
  setupDom();
  const doc = {
    version: 1,
    prompt: 'Street.',
    boxes: [
      { id: 'a', frames: 90, cut: true, prompt: 'A.', seed: 1 },
      { id: 'b', frames: 90, cut: true, prompt: 'B.', seed: 2 },
    ],
  };
  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(v) { this.text = v; },
    context: () => 39,
    connected: () => ({ images: [], audios: [] }),
    viewUrl: (f) => `/view?filename=${f.filename}`,
    changed() {},
    undoStep() {},
  };
  const editor = new TimelineEditor(host);
  try {
    // Drag [72, 109) across seam at 90 -> left=18, right=19 zero-time edit bridge
    editor.setRange(72, 109);
    const res = editor.editChunkFromRange();
    assert.equal(res.routed, 'bridge');
    assert.equal(editor.state.bridges.length, 1);
    assert.equal(editor.state.bridges[0].mode, 'edit');
    assert.equal(editor.state.bridges[0].left, 18);
    assert.equal(editor.state.bridges[0].right, 19);
    assert.equal(editor.bridgeDetails.open, true);

    // Seam banner exposes In-Place Replace (0s) CTA on continuing clip warning
    editor.state.boxes[1].cut = false;
    editor.state.bridges = [];
    editor.setStatus({
      ok: true,
      boxes: [
        { id: 'a', status: 'done' },
        { id: 'b', status: 'done', seam_warnings: [{ kind: 'tail_changed', message: 'Clip 1 tail changed.' }] },
      ],
      bridges: [],
    });
    const replaceCta = buttonNamed(editor.seamBannerEl, 'In-Place Replace (0s)');
    assert.ok(replaceCta);
    replaceCta.click();
    assert.equal(editor.state.boxes[1].cut, true);
    assert.equal(editor.state.bridges[0].mode, 'edit');
    assert.equal(editor.bridgeDetails.open, true);
  } finally {
    editor.destroy();
  }
});

test('edit bridge renders markers in TrackEditor and scrubs across [start - left, start + right)', () => {
  setupDom();
  const doc = {
    version: 1,
    requires: [tracks.FEATURE, model.JOIN_BRIDGES_FEATURE],
    tracks: [
      { id: 'v1', type: 'video', name: 'Video 1' },
      { id: 'v2', type: 'video', name: 'Video 2' },
    ],
    boxes: [
      { id: 'a', track: 'v1', start: 0, frames: 90, cut: true, prompt: 'A.', seed: 1 },
      { id: 'b', track: 'v1', start: 90, frames: 90, cut: true, prompt: 'B.', seed: 2 },
      { id: 'c', track: 'v2', start: 0, frames: 30, cut: true, prompt: 'Cutaway.', seed: 3 },
    ],
    bridges: [
      { before: 'b', mode: 'edit', left: 18, right: 19, seed: 7, prompt: 'Whip across.', seam_mode: 'motion_blur', audio_mode: 'keep_original' },
    ],
  };
  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(v) { this.text = v; },
    context: () => 39,
    connected: () => ({ images: [], audios: [] }),
    viewUrl: (f) => `/view?filename=${f.filename}`,
    changed() {},
    undoStep() {},
  };
  const editor = new TimelineEditor(host);
  try {
    editor.setStatus({
      ok: true,
      boxes: [{ id: 'a', status: 'done' }, { id: 'b', status: 'done' }, { id: 'c', status: 'done' }],
      bridges: [{ box: 'b', mode: 'edit', status: 'done', plays: true, left: 18, right: 19, video: { filename: 'bridge_b.mp4', frames: 37 } }],
    });
    editor.span = 180;
    editor.trackEditor.expanded = true;
    editor.renderTrack();

    const combinedRow = findAll(editor.trackEditor.rows, (n) => n.dataset?.track === 'combined')[0];
    const v1Row = findAll(editor.trackEditor.rows, (n) => n.dataset?.track === 'v1')[0];
    const v2Row = findAll(editor.trackEditor.rows, (n) => n.dataset?.track === 'v2')[0];

    // Both All video lanes and expanded v1 row render .h3ct-replace-region and .h3ct-bridge-mark; v2 has neither
    for (const row of [combinedRow, v1Row]) {
      const regions = findAll(row, (n) => n.classList?.contains('h3ct-replace-region'));
      const marks = findAll(row, (n) => n.classList?.contains('h3ct-bridge-mark'));
      assert.equal(regions.length, 1);
      assert.equal(marks.length, 1);
      assert.equal(regions[0].classList.contains('plays'), true);
      assert.equal(regions[0].style.left, '40.000%'); // (90 - 18) / 180 = 0.4
      assert.equal(marks[0].style.left, '50.000%'); // 90 / 180 = 0.5
      assert.equal(marks[0].dataset.bridgeMode, 'edit');
    }
    assert.equal(findAll(v2Row, (n) => n.classList?.contains('h3ct-bridge-mark')).length, 0);
    assert.equal(findAll(v2Row, (n) => n.classList?.contains('h3ct-replace-region')).length, 0);

    // Clicking the TrackEditor diamond selects clip b, opens Box tab + bridgeDetails, and emits h3c-show-page
    const pages = [];
    editor.root.addEventListener('h3c-show-page', (e) => pages.push(e.detail?.page));
    editor.selected = 0;
    editor.bridgeDetails.open = false;
    findAll(v1Row, (n) => n.classList?.contains('h3ct-bridge-mark'))[0].click();
    assert.equal(editor.selected, 1);
    assert.equal(editor.activeTab, 'box');
    assert.equal(editor.bridgeDetails.open, true);
    assert.equal(pages.at(-1), 'box');

    // Studio.timelineFrameOf scrubs across [start - left, start + right) for edit bridges
    const fakeStudio = { host: { editor } };
    const bridgeVideo = { currentTime: 0.5, dataset: { view: 'bridge', box: 'b' } };
    assert.equal(Studio.prototype.timelineFrameOf.call(fakeStudio, bridgeVideo), 90 - 18 + 12);

    // Clamps cleanly at end of bridge span
    assert.equal(
      Studio.prototype.timelineFrameOf.call(fakeStudio, { currentTime: 5.0, dataset: { view: 'bridge', box: 'b' } }),
      90 + 19,
    );

    // flf2va and insert still hold stationary at cut start (90)
    editor.state.bridges[0] = { before: 'b', mode: 'flf2va', frames: 37, seed: 7, prompt: 'Whip.' };
    assert.equal(Studio.prototype.timelineFrameOf.call(fakeStudio, bridgeVideo), 90);
    editor.state.bridges[0] = { before: 'b', frames: 29, seed: 7, prompt: 'Blend.' };
    assert.equal(Studio.prototype.timelineFrameOf.call(fakeStudio, bridgeVideo), 90);
  } finally {
    editor.destroy();
  }
});

test('Review fixes #2, #5, #8, #9: SETTINGS includes pin_target_audio, remaining/header ignore bypassed and edit +0s, and editChunkFromRange honors margins and short clips', () => {
  setupDom();

  // #2: web/h3c_timeline.js forwards pin_target_audio in SETTINGS
  const timelineJs = readFileSync(new URL('../../web/h3c_timeline.js', import.meta.url), 'utf8');
  const settingsMatch = timelineJs.match(/const\s+SETTINGS\s*=\s*\[([^\]]+)\]/);
  assert.ok(settingsMatch, 'SETTINGS constant found in web/h3c_timeline.js');
  assert.match(settingsMatch[1], /'pin_target_audio'/, 'SETTINGS must include pin_target_audio');

  const makeEditor = (doc) => new TimelineEditor({
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(v) { this.text = v; },
    context: () => 39,
    connected: () => ({ images: [], audios: [] }),
    viewUrl: (f) => `/view?filename=${f.filename}`,
    changed() {},
    undoStep() {},
  });

  // #5 & #8: remaining() skips bypassed bridges; renderHead() never labels edit bridges as +0.0 s and skips bypassed bridges
  const ed = makeEditor({
    version: 1,
    prompt: 'Street.',
    boxes: [
      { id: 'a', frames: 90, cut: true, prompt: 'A.', seed: 1 },
      { id: 'b', frames: 90, cut: true, prompt: 'B.', seed: 2 },
      { id: 'c', frames: 90, cut: true, prompt: 'C.', seed: 3 },
    ],
    bridges: [
      { before: 'b', mode: 'edit', left: 18, right: 19, seed: 7, prompt: 'Whip.', bypass: true },
    ],
  });
  try {
    // Stale/no-status remaining counts only the 3 boxes, NOT the bypassed bridge
    assert.equal(ed.remaining(), 3, 'stale remaining() must skip bypassed bridge');
    ed.setStatus({
      ok: true,
      message: 'All rendered',
      boxes: [{ id: 'a', status: 'done' }, { id: 'b', status: 'done' }, { id: 'c', status: 'done' }],
      bridges: [{ box: 'b', mode: 'edit', status: 'next', bypass: true }],
    });
    assert.equal(ed.remaining(), 0, 'live remaining() must skip unrendered bypassed bridge');
    assert.equal(ed.renderButton.disabled, true);
    assert.doesNotMatch(ed.summaryEl.textContent, /\+0\.0\s*s|bridge|in-place/i, 'bypassed bridge omitted from header summary');

    // Un-bypass edit bridge -> header reports "1 in-place join (0s)" with NO "+0.0 s"
    delete ed.state.bridges[0].bypass;
    ed.setStatus({
      ok: true,
      message: 'Ready',
      boxes: [{ id: 'a', status: 'done' }, { id: 'b', status: 'done' }, { id: 'c', status: 'done' }],
      bridges: [{ box: 'b', mode: 'edit', status: 'next' }],
    });
    assert.equal(ed.remaining(), 1);
    assert.match(ed.summaryEl.textContent, /1 in-place join \(0s\)/);
    assert.doesNotMatch(ed.summaryEl.textContent, /\+0\.0\s*s/);

    // Add active flf2va (37f) alongside active edit -> reports both cleanly
    model.insertBridge(ed.state, 2, 'flf2va', { frames: 37, prompt: 'Crane.' });
    ed.renderHead();
    assert.match(ed.summaryEl.textContent, /1 bridge, \+1\.5 s/);
    assert.match(ed.summaryEl.textContent, /1 in-place join \(0s\)/);
  } finally {
    ed.destroy();
  }

  // #9a: editChunkFromRange on a 1-frame clip falls back cleanly to flf2va instead of clamping left=1
  const shortEd = makeEditor({
    version: 1,
    prompt: 'Short.',
    boxes: [
      { id: 'a', frames: 1, exact: true, cut: true, prompt: 'One frame.', seed: 1 },
      { id: 'b', frames: 90, cut: true, prompt: 'Second.', seed: 2 },
    ],
  });
  try {
    shortEd.setRange(0, 20);
    const res = shortEd.editChunkFromRange();
    assert.equal(res.routed, 'bridge');
    assert.equal(shortEd.state.bridges.length, 1);
    assert.equal(shortEd.state.bridges[0].mode, 'flf2va', '1-frame clip cannot fit edit -> must fall back to flf2va');
    assert.equal(model.bridgeProblem(shortEd.state, 1), '');
  } finally {
    shortEd.destroy();
  }

  // #9b: editChunkFromRange subtracts adjacentEditMargins so sibling edit bridges never overlap
  const chainEd = makeEditor({
    version: 1,
    prompt: 'Chain.',
    boxes: [
      { id: 'a', frames: 90, cut: true, prompt: 'A.', seed: 1 },
      { id: 'b', frames: 30, exact: true, cut: true, prompt: 'B.', seed: 2 },
      { id: 'c', frames: 90, cut: true, prompt: 'C.', seed: 3 },
    ],
    bridges: [
      { before: 'b', mode: 'edit', left: 12, right: 25, seed: 4, prompt: 'First edit.' },
    ],
  });
  try {
    // Seam B->C is at frame 120. B has 30f with 25f consumed on left by Bridge 1 -> maxLeft = 30 - 1 - 25 = 4.
    chainEd.setRange(105, 138);
    const res = chainEd.editChunkFromRange();
    assert.equal(res.routed, 'bridge');
    const br2 = model.bridgeOf(chainEd.state, 2);
    assert.equal(br2.mode, 'edit');
    assert.ok(br2.left <= 4, `expected left <= 4 after subtracting adjacentEditMargins, got ${br2.left}`);
    assert.equal(model.bridgeProblem(chainEd.state, 2), '');
    assert.equal(model.bridgeProblem(chainEd.state, 1), '');
  } finally {
    chainEd.destroy();
  }
});

test('BridgePanel 2-axis combiner stages recipes, recalls both moves, and forwards to AI Draft', async () => {
  setupDom();

  // 1. BRIDGE_QUICK_MOVEMENT_IDS includes new transition moves; formatBridgeCamera formats 2-axis moves cleanly
  assert.ok(BRIDGE_QUICK_MOVEMENT_IDS.includes('move-push-past'));
  assert.ok(BRIDGE_QUICK_MOVEMENT_IDS.includes('move-lateral-reveal'));
  assert.equal(
    formatBridgeCamera({
      movement: 'Orbit',
      secondary_movement: 'Crane Up',
      speed: 'slow',
      amplitude: 'large',
    }),
    'Orbit + Crane Up · Slow · Large',
  );

  // 2. BridgePanel opens movement-only CameraPickerModal with 2-axis combiner + recipes enabled
  const state = makeState();
  model.insertBridge(state, 1, 'edit', { left: 18, right: 19, seam_mode: 'auto', audio_mode: 'keep_original' });
  const hostCalls = [];
  const ed = makeMockEditor(state, {
    ok: true,
    boxes: doneBoxes,
    bridges: [{ box: 'b', mode: 'edit', status: 'next', left: 18, right: 19 }],
  });
  ed.host.draftBridge = async (payload) => {
    hostCalls.push(payload);
    return { ok: true, prompt: 'Spiraling orbit lifting smoothly on a crane across the cut.' };
  };
  const panel = new BridgePanel(ed);
  panel.render();

  panel.cameraPickButton.click();
  const picker = panel.cameraPicker;
  assert.ok(picker?.isOpen());
  assert.equal(picker.allowCombine, true);
  assert.equal(findAll(picker.root, (n) => n.classList?.contains('h3cam-modes')).length, 0);

  // Click Rising Spiral recipe pill and Apply
  const spiralBtn = findAll(picker.root, (n) => n.dataset?.recipeId === 'combo-rising-spiral')[0];
  assert.ok(spiralBtn, 'Expected Rising Spiral recipe pill inside Join Bridge movement picker');
  spiralBtn.click();
  buttonNamed(picker.root, 'Apply movement').click();

  const cam = state.bridges[0].camera;
  assert.equal(cam.movement_id, 'move-orbit-360');
  assert.equal(cam.variant_id, 'orbit-cw');
  assert.equal(cam.movement, 'Orbit');
  assert.equal(cam.secondary_movement_id, 'move-crane');
  assert.equal(cam.secondary_variant_id, 'crane-up');
  assert.equal(cam.secondary_movement, 'Crane Up');
  assert.match(cam.secondary_direction, /ascent/i);
  assert.equal(cam.speed, 'slow');
  assert.equal(cam.amplitude, 'large');

  panel.render();
  assert.equal(panel.cameraSummaryEl.textContent, 'Orbit + Crane Up · Slow · Large');
  assert.equal(model.bridgeProblem(state, 1), '');

  // 3. Reopen picker -> losslessly recalls both Move 1 & Move 2 + variants + speed/amp
  panel.cameraPickButton.click();
  assert.equal(picker.stagedMovementId, 'move-orbit-360');
  assert.equal(picker.stagedVariantId, 'orbit-cw');
  assert.equal(picker.stagedSecondaryMovementId, 'move-crane');
  assert.equal(picker.stagedSecondaryVariantId, 'crane-up');
  assert.equal(picker.stagedSpeed, 'Slow');
  assert.equal(picker.stagedAmplitude, 'Large');

  // 4. AI Draft Bridge forwards all secondary_* camera fields without auto-rendering
  picker.close();
  await panel.draftWithAI();
  assert.equal(hostCalls.length, 1);
  assert.equal(hostCalls[0].camera.secondary_movement_id, 'move-crane');
  assert.equal(hostCalls[0].camera.secondary_variant_id, 'crane-up');
  assert.equal(hostCalls[0].camera.secondary_movement, 'Crane Up');
  assert.equal(ed.queued, 0);

  // 5. Removing Move 2 and re-applying omits secondary_* cleanly from live.camera
  panel.cameraPickButton.click();
  findAll(picker.root, (n) => n.getAttribute?.('aria-label') === 'Unstage 2nd movement')[0].click();
  buttonNamed(picker.root, 'Apply movement').click();
  assert.equal('secondary_movement_id' in state.bridges[0].camera, false);
  assert.equal('secondary_movement' in state.bridges[0].camera, false);

  // 6. bridgeProblem() flags hand-edited incompatible bridge camera pair and orphan secondary_direction
  state.bridges[0].camera = {
    movement_id: 'move-orbit-360',
    variant_id: 'orbit-cw',
    movement: 'Orbit',
    secondary_movement_id: 'move-side-track',
    secondary_variant_id: 'side-track',
    secondary_movement: 'Side Tracking',
  };
  assert.match(model.bridgeProblem(state, 1), /Both moves slide or orbit laterally/);

  state.bridges[0].camera = {
    movement_id: 'move-orbit-360',
    movement: 'Orbit',
    secondary_direction: 'Orphan direction without movement',
  };
  assert.match(model.bridgeProblem(state, 1), /secondary direction/i);

  panel.destroy();
});
