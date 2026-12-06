import test from 'node:test';
import assert from 'node:assert/strict';
import {installDom} from './fake_dom.mjs';

installDom();
globalThis.window ??= globalThis;
globalThis.innerWidth ??= 1440;
globalThis.innerHeight ??= 900;
globalThis.matchMedia ??= () => ({matches: false, addEventListener() {}, removeEventListener() {}});
globalThis.MutationObserver ??= class { observe() {} disconnect() {} };
document.head ??= document.createElement('head');
document.body ??= document.createElement('body');
document.getElementById ??= () => null;
document.addEventListener ??= () => {};
document.removeEventListener ??= () => {};
const origCreate = document.createElement;
document.createElement = (tag) => {
  const node = origCreate(tag);
  node.style.setProperty ??= (k, v) => { node.style[k] = v; };
  node.style.removeProperty ??= (k) => { delete node.style[k]; };
  return node;
};
const element = Object.getPrototypeOf(document.createElement('div'));
element.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100});
if (!('validity' in element)) Object.defineProperty(element, 'validity', {get: () => ({valid: true})});
element.querySelectorAll ??= () => [];
element.querySelector ??= () => null;
element.matches ??= () => false;
element.setCustomValidity ??= () => {};
element.focus ??= () => {};
element.blur ??= () => {};

const plugins = await import('../../web/h3c_plugins.mjs');
const {TimelineEditor} = await import('../../web/h3c_timeline_editor.mjs');
const {Studio} = await import('../../web/h3c_studio.mjs');
const multi = await import('../../packages/ComfyUI-H3-MusicVideo/web/h3mv_multiangle.mjs');

test('buildBeatSyncedSwitchJS enforces H3 video-layers-1 invariants across 2-4 angles and 0-6f fades', () => {
  const plan = multi.buildBeatSyncedSwitchJS({
    videoIds: ['b1', 'b1b', 'b1c', 'b1d'],
    playedFrames: 144,
    bpm: 120,
    beatsPerCut: 2,
    fadeFrames: 4,
    pattern: 'round_robin',
  });
  assert.equal(plan.fade, 4);
  assert.equal(plan.sound, 'screen');
  assert.ok(plan.cuts.length >= 3);

  const shown = new Set(['b1']);
  let prevAt = 0;
  let current = 'b1';
  for (const cut of plan.cuts) {
    assert.ok(cut.at > prevAt, 'cuts must be strictly increasing');
    if (prevAt > 0) assert.ok(cut.at - prevAt >= plan.fade, 'cut spacing must respect fade length');
    assert.notEqual(cut.to, current, 'never switch to already-active angle');
    assert.ok(cut.at - 2 >= 1 && cut.at + 2 <= 144, 'fade window must fit inside played frames');
    prevAt = cut.at;
    current = cut.to;
    shown.add(cut.to);
  }
  assert.deepEqual([...shown].sort(), ['b1', 'b1b', 'b1c', 'b1d']);
});

test('registerMultiAngleHooks mounts h3mv_multiangle inspector and applies beat-synced switch onto stacked clip', () => {
  plugins.resetPlugins();
  const cleanup = multi.registerMultiAngleHooks(plugins);

  const state = {
    version: 1,
    workspace_mode: 'music_video',
    requires: ['video-layers-1'],
    prompt: '',
    boxes: [
      {
        id: 'b1',
        frames: 141,
        prompt: 'Chorus wide.',
        seed: 1,
        cut: true,
        first: '',
        last: '',
        memory: 'cast',
        layers: [
          {id: 'b1b', seed: 2, prompt: 'Chorus close-up.'},
          {id: 'b1c', seed: 3, prompt: 'Chorus side angle.'},
        ],
        switch: {cuts: [{at: 48, to: 'b1b'}, {at: 96, to: 'b1c'}], fade: 0, sound: 'screen'},
      },
    ],
  };
  let committed = 0;
  const host = {
    text: JSON.stringify(state),
    read() { return this.text; },
    write(value) { this.text = value; committed += 1; },
    context: () => 39,
    connected: () => ({images: [], audios: [], videos: [], video_audios: []}),
    viewUrl: () => '/view',
    changed() {},
    async queue() {},
  };
  const editor = new TimelineEditor(host);
  const studio = new Studio();
  studio.host = {
    editor,
    watch: () => ({running: false}),
    title: () => 'MV Multi-Angle Studio',
    runningBox: () => null,
    titleOf: () => '',
    history: {endGroup() {}, canUndo: () => false, canRedo: () => false, entries: () => [], cursor: () => 0},
    savedBar: document.createElement('span'),
  };
  studio.root.hidden = false;
  studio.renderNavigation();

  studio.inspect({kind: 'h3mv_multiangle', index: 0, bpm: 120, fadeFrames: 3});
  const insp = studio.pages?.h3mv_multiangle;
  assert.ok(insp, 'h3mv_multiangle inspector must be mounted in Studio');
  assert.equal(insp.hidden, false);
  assert.equal(insp._h3mvMultiApply.disabled, false);

  // Trigger Auto-Cut Angles to Beats button
  insp._h3mvMultiApply.onclick();
  assert.equal(editor.state.boxes[0].switch.fade, 3);
  assert.ok(editor.state.boxes[0].switch.cuts.length >= 2);
  assert.ok(committed >= 1);

  cleanup();
});
