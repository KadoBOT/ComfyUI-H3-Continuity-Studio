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
const faceLane = await import('../../packages/ComfyUI-H3-MusicVideo/web/h3mv_face_lane.mjs');

function makeEditor(rawState = {}) {
  const state = {
    version: 1,
    workspace_mode: 'music_video',
    prompt: '',
    boxes: [
      {id: 'v1', frames: 73, prompt: 'Close-up <|lyrics_start|>Sing the hook<|lyrics_end|>', vocals_on_screen: true, seed: 1, cut: true, first: '', last: '', memory: 'cast'},
      {id: 'r2', frames: 73, prompt: 'Rear silhouette walking down alley.', seed: 2, cut: true, first: '', last: '', memory: 'cast'},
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

test('facePlanForBox classifies singing vs rear/closed-lip clips accurately', () => {
  const vocalPlan = faceLane.facePlanForBox({id: 'b030', frames: 73, vocals_on_screen: true}, 0);
  assert.equal(vocalPlan.vocal, true);
  assert.equal(vocalPlan.backend, 'mediapipe_ref');
  assert.match(vocalPlan.advisory, /H3MV_FaceLandmarkOverlay/);

  const refBox = {id: 'b032', frames: 73, prompt: 'Close-up.'};
  assert.equal(faceLane.injectFaceVideoReference(refBox, 'video2'), true);
  assert.equal(refBox.vocals_on_screen, true);
  assert.match(refBox.prompt, /@video2/);
  assert.equal(faceLane.facePlanForBox(refBox, 2).usesFaceVideoRef, true);

  const rearPlan = faceLane.facePlanForBox({id: 'b031', frames: 73, prompt: 'Wide skyline shot.'}, 1);
  assert.equal(rearPlan.vocal, false);
  assert.equal(rearPlan.mode, 'off');
  assert.equal(rearPlan.backend, 'none');
  assert.match(rearPlan.advisory, /skips rear\/closed-lip/i);
});

test('registerFaceHooks mounts h3mv_face_lane and h3mv_face Artist Face Performance inspector in music_video mode', () => {
  plugins.resetPlugins();
  const cleanup = faceLane.registerFaceHooks(plugins);

  const editor = makeEditor();
  const studio = new Studio();
  studio.host = {
    editor,
    watch: () => ({running: false}),
    title: () => 'MV Face Studio',
    runningBox: () => null,
    titleOf: () => '',
    history: {endGroup() {}, canUndo: () => false, canRedo: () => false, entries: () => [], cursor: () => 0},
    savedBar: document.createElement('span'),
  };
  studio.root.hidden = false;
  studio.renderNavigation();
  editor.renderPanel();

  const laneMount = editor._pluginLanes?.get('h3mv_face_lane')?.root;
  assert.ok(laneMount, 'h3mv_face_lane must mount in TimelineEditor');
  assert.equal(laneMount.hidden, false);
  assert.match(laneMount._h3mvFaceSummary.textContent, /1 Face-Eligible Vocal.*1 Skipped/);

  editor.trackEl.addEventListener('h3c-inspect', (ev) => studio.inspect(ev.detail));
  // Inspect vocal clip 0
  laneMount._h3mvFaceChips.children[0].click();
  const inspMount = studio.pages?.h3mv_face;
  assert.ok(inspMount, 'h3mv_face inspector must mount in Studio');
  assert.equal(inspMount.hidden, false);
  assert.equal(inspMount._h3mvFaceSelect.disabled, false);
  assert.match(inspMount._h3mvFaceStatus.textContent, /Video-Driven Acting/);

  // Inspect non-vocal rear clip 1 -> backend selector disabled, marked untouched
  laneMount._h3mvFaceChips.children[1].click();
  assert.equal(inspMount._h3mvFaceSelect.disabled, true);
  assert.equal(inspMount._h3mvFaceSelect.value, 'off');
  assert.match(inspMount._h3mvFaceStatus.textContent, /Untouched/);

  // Switching back to standard mode hides Face Driving lane
  studio.setWorkspaceMode('standard');
  editor.renderPanel();
  assert.equal(laneMount.hidden, true);

  cleanup();
});
