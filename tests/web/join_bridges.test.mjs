import test from 'node:test';
import assert from 'node:assert/strict';
import { installDom, findAll, buttonNamed } from './fake_dom.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
import * as tracks from '../../web/h3c_tracks.mjs';
import { BridgePanel } from '../../web/h3c_bridges.mjs';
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
