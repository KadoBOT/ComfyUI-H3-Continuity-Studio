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
const poseLane = await import('../../packages/ComfyUI-H3-MusicVideo/web/h3mv_pose_lane.mjs');

function makeEditor(rawState = {}) {
  const state = {
    version: 1,
    workspace_mode: 'music_video',
    prompt: '',
    boxes: [
      {id: 'c1', frames: 73, prompt: 'Native intro.', seed: 1, cut: true, first: '', last: '', memory: 'cast', previews: [{guide: {filename: 'g0.png'}}]},
      {id: 'c2', frames: 74, prompt: '', seed: 2, cut: true, exact: true, imported: true, import_name: 'dance.mp4', first: '', last: '', memory: 'cast'},
    ],
    ...rawState,
  };
  const host = {
    text: JSON.stringify(state),
    read() { return this.text; },
    write(value) { this.text = value; },
    context: () => 39,
    connected: () => ({images: [], audios: [], videos: [], video_audios: []}),
    viewUrl: () => '/view',
    changed() {},
    async queue() {},
  };
  return new TimelineEditor(host);
}

test('selectPoseKeyframeIndices aligns keyframes to H3 17-frame grid including final frame', () => {
  assert.deepEqual(poseLane.selectPoseKeyframeIndices(74, 17), [0, 17, 34, 51, 68, 73]);
  assert.deepEqual(poseLane.selectPoseKeyframeIndices(69, 17), [0, 17, 34, 51, 68]);
  assert.deepEqual(poseLane.selectPoseKeyframeIndices(1, 17), [0]);
});

test('posePlanForBox detects add_guide, imported_video, and native-root continuity advisory', () => {
  const importedAtRoot = [
    {id: 'imp1', frames: 74, cut: true, imported: true},
    {id: 'cont1', frames: 68, cut: false},
  ];
  const rootPlan = poseLane.posePlanForBox(importedAtRoot[0], 0, importedAtRoot);
  assert.equal(rootPlan.mode, 'imported_video');
  assert.equal(rootPlan.hasNativeRoot, false);
  assert.match(rootPlan.advisory, /H3C_ContinuityProtection/);

  const withNativeRoot = [
    {id: 'nat1', frames: 73, cut: true, previews: [{guide: {filename: 'p0.png'}}, {guide: {filename: 'p17.png'}}]},
    {id: 'imp2', frames: 74, cut: true, imported: true},
  ];
  const guidedPlan = poseLane.posePlanForBox(withNativeRoot[0], 0, withNativeRoot);
  assert.equal(guidedPlan.mode, 'add_guide');
  assert.equal(guidedPlan.guideCount, 2);
  assert.equal(guidedPlan.advisory, '');

  const importedChildPlan = poseLane.posePlanForBox(withNativeRoot[1], 1, withNativeRoot);
  assert.equal(importedChildPlan.mode, 'imported_video');
  assert.equal(importedChildPlan.hasNativeRoot, true);
  assert.equal(importedChildPlan.advisory, '');

  const refBox = {id: 'b_pose', frames: 73, prompt: 'Dance chorus.'};
  assert.equal(poseLane.injectPoseVideoReference(refBox, 'video1'), true);
  assert.match(refBox.prompt, /@video1/);
  assert.equal(poseLane.posePlanForBox(refBox, 0, [refBox]).mode, 'video_ref');
});

test('registerPoseHooks mounts h3mv_pose_lane and h3mv_pose inspector in music_video mode and hides them in standard mode', () => {
  plugins.resetPlugins();
  const cleanup = poseLane.registerPoseHooks(plugins);

  const editor = makeEditor({
    workspace_mode: 'music_video',
    boxes: [
      {id: 'imp_root', frames: 74, cut: true, exact: true, imported: true, import_name: 'dance_root.mp4', prompt: '', seed: 1, first: '', last: '', memory: 'cast'},
      {id: 'guided', frames: 73, cut: true, prompt: 'Chorus.', seed: 2, first: '', last: '', memory: 'cast', previews: [{guide: {filename: 'p0.png'}}]},
    ],
  });
  const studio = new Studio();
  studio.host = {
    editor,
    watch: () => ({running: false}),
    title: () => 'MV Pose Studio',
    runningBox: () => null,
    titleOf: () => '',
    history: {endGroup() {}, canUndo: () => false, canRedo: () => false, entries: () => [], cursor: () => 0},
    savedBar: document.createElement('span'),
  };
  studio.root.hidden = false;
  studio.renderNavigation();
  editor.renderPanel();

  const laneMount = editor._pluginLanes?.get('h3mv_pose_lane')?.root;
  assert.ok(laneMount, 'h3mv_pose_lane must be mounted in TimelineEditor');
  assert.equal(laneMount.hidden, false);
  assert.equal(editor.pluginLanesEl.hidden, false);
  assert.match(laneMount._h3mvPoseSummary.textContent, /1 Pose-Guided.*1 Pose-Locked/);
  assert.equal(laneMount._h3mvPoseChips.children.length, 2);

  // Clicking clip 0 chip dispatches h3c-inspect for h3mv_pose; Studio opens the inspector and displays continuity warning.
  let emittedInspect = null;
  editor.trackEl.addEventListener('h3c-inspect', (ev) => {
    emittedInspect = ev.detail;
    studio.inspect(ev.detail);
  });
  laneMount._h3mvPoseChips.children[0].click();
  assert.deepEqual(emittedInspect, {kind: 'h3mv_pose', boxId: 'imp_root', index: 0});
  const inspMount = studio.pages?.h3mv_pose;
  assert.ok(inspMount, 'h3mv_pose inspector must be mounted in Studio');
  assert.equal(inspMount.hidden, false);
  assert.match(inspMount._h3mvPoseDetail.textContent, /imported_video/);
  assert.equal(inspMount._h3mvPoseWarning.hidden, false);
  assert.match(inspMount._h3mvPoseWarning.textContent, /H3C_ContinuityProtection/);

  // Switching to standard mode hides the MV-only pose lane.
  studio.setWorkspaceMode('standard');
  editor.renderPanel();
  assert.equal(laneMount.hidden, true);
  assert.equal(editor.pluginLanesEl.hidden, true);

  cleanup();
});
