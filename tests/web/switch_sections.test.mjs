import test from 'node:test';
import assert from 'node:assert/strict';
import {findAll, installDom} from './fake_dom.mjs';

installDom();
const element = Object.getPrototypeOf(document.createElement('div'));
element.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100});
if (!('validity' in element)) Object.defineProperty(element, 'validity', {get: () => ({valid: true})});
element.querySelectorAll ??= () => [];
element.querySelector ??= () => null;
element.setCustomValidity ??= () => {};
element.focus ??= () => {};
const {TimelineEditor} = await import('../../web/h3c_timeline_editor.mjs');

const LAYER = {id: 'b2v1', seed: 5101, prompt: 'Close.', first: '', last: '', previews: [], memory: 'off', memories: [],
  dialogue: 'cues'};
const doc = (first = {}) => ({version: 1, prompt: '', boxes: [
  {id: 'a1', frames: 48, exact: true, prompt: 'Street.', seed: 7, cut: false, memory: 'scene', first: 'image3', ...first},
  {id: 'b2', frames: 48, exact: false, prompt: 'Kitchen.', seed: 9, cut: true, memory: 'off'}]});

function panel(state = doc(), images = [{name: 'image3', kind: 'image', title: 'Kitchen'}]) {
  const host = {text: JSON.stringify(state), read() { return this.text; }, write(value) { this.text = value; },
    context: () => 39, connected: () => ({images, audios: []}),
    viewUrl: (file) => `/view?filename=${file.filename}`, changed() {}, async queue() {}};
  return new TimelineEditor(host);
}
const saved = (editor) => JSON.parse(editor.host.text);
// The switch heading the section titled `title`.
const heading = (editor, title) => findAll(editor.panelEl, (node) => node.getAttribute?.('role') === 'switch'
  && node.children[1]?.textContent === title)[0];
const on = (editor, title) => heading(editor, title).getAttribute('aria-checked') === 'true';

test('the seed switch is random off and 42 on', () => {
  const editor = panel();
  assert.equal(on(editor, 'Fixed seed'), true);
  heading(editor, 'Fixed seed').click();
  assert.equal(saved(editor).boxes[0].seed_mode, 'randomize');
  assert.equal(on(editor, 'Fixed seed'), false);
  heading(editor, 'Fixed seed').click();
  assert.equal(saved(editor).boxes[0].seed_mode, undefined);
  assert.equal(saved(editor).boxes[0].seed, 42);
});

test('the length switch is the exact-length boolean', () => {
  const editor = panel();
  assert.equal(on(editor, 'Exact length'), true);
  heading(editor, 'Exact length').click();
  assert.equal(saved(editor).boxes[0].exact ?? false, false);
  assert.equal(on(editor, 'Exact length'), false);
});

test('visual memory has no Off choice: the switch is off, and on starts as Same scene without a bible', () => {
  const editor = panel();
  editor.setTab('box');
  assert.equal(on(editor, 'Visual memory'), true);
  assert.equal(findAll(editor.memoryEl, (node) => node.tagName === 'OPTION' && node.value === 'off').length, 0);
  heading(editor, 'Visual memory').click();
  assert.equal(saved(editor).boxes[0].memory, 'off');
  assert.equal(editor.memoryEl.children.length, 0);
  heading(editor, 'Visual memory').click();
  assert.equal(saved(editor).boxes[0].memory, 'scene');
});

test('turning First & last frame off clears both, and on brings them back', () => {
  const editor = panel();
  editor.setTab('box');
  assert.equal(on(editor, 'First & last frame'), true);
  heading(editor, 'First & last frame').click();
  assert.equal(saved(editor).boxes[0].first, '');
  assert.equal(on(editor, 'First & last frame'), false);
  heading(editor, 'First & last frame').click();
  assert.equal(saved(editor).boxes[0].first, 'image3');
});

test('First & last frame switched on with nothing kept stays on while empty', () => {
  const editor = panel(doc({first: ''}));
  editor.setTab('box');
  assert.equal(on(editor, 'First & last frame'), false);
  heading(editor, 'First & last frame').click();
  assert.equal(on(editor, 'First & last frame'), true);
  editor.render();
  assert.equal(on(editor, 'First & last frame'), true, 'a redraw keeps the section the user turned on');
});

test('the Cut switch is the join: hidden on the first clip, Continue off and Cut on', () => {
  const editor = panel();
  assert.equal(editor.joinSettings.hidden, true);
  editor.select(1);
  assert.equal(editor.joinSettings.hidden, false);
  assert.equal(on(editor, 'Cut'), true);
  heading(editor, 'Cut').click();
  assert.equal(saved(editor).boxes[1].cut, false);
  assert.equal(heading(editor, 'Cut').children[2].textContent, 'Continues clip 1');
});

test('Multiple videos is on with other videos, and off keeps only the main video immediately with an Undo toast', () => {
  const state = doc();
  Object.assign(state.boxes[0], {frames: 90, layers: [LAYER], switch: {cuts: [{at: 27, to: 'b2v1'}], fade: 6, sound: 'screen'}});
  state.boxes[0].id = 'b2x';
  state.requires = ['video-layers-1'];
  state.boxes[1].cut = true;
  const editor = panel(state);
  editor.setTab('box');
  const toasts = [];
  let undoSteps = 0;
  editor.host.undoStep = () => { undoSteps += 1; };
  editor.host.showUndoToast = (msg) => { toasts.push(msg); };
  assert.equal(on(editor, 'Multiple videos'), true);
  let confirmCalled = false;
  globalThis.confirm = () => { confirmCalled = true; return false; };
  try {
    heading(editor, 'Multiple videos').click();
  } finally {
    delete globalThis.confirm;
  }
  assert.equal(confirmCalled, false, 'toggleVideos(false) must not invoke globalThis.confirm');
  assert.equal(saved(editor).boxes[0].layers, undefined);
  assert.equal(on(editor, 'Multiple videos'), false);
  assert.equal(undoSteps, 2, 'toggleVideos(false) must bracket commit with undoStep()');
  assert.equal(toasts.length, 1);
  assert.match(toasts[0], /Removed 1 other video from clip 1/);
});

test('the continuity check switch follows the render and cannot be pressed', () => {
  const editor = panel();
  const sw = editor.continuityDetails;
  assert.equal(sw.open, false);
  assert.equal(sw.head.getAttribute('aria-disabled'), 'true');
  sw.head.click();
  assert.equal(sw.open, false);
  editor.checks.onRender(true);
  assert.equal(sw.open, true);
});

test('Story feedback is on while it has words or after being switched on', () => {
  const editor = panel();
  const sw = editor.feedbackSection;
  assert.equal(sw.open, false);
  editor.feedbackInput.value = 'Make her kneel.';
  editor.feedbackInput.fire('input');
  assert.equal(sw.open, true);
  sw.head.click();
  assert.equal(editor.feedbackInput.value, '');
  assert.equal(sw.open, false);
  sw.head.click();
  assert.equal(sw.open, true);
});

test('read-only Timelines keep their switches still', () => {
  const state = doc();
  state.requires = ['future-1'];
  const editor = panel(state);
  const before = editor.host.text;
  heading(editor, 'Fixed seed').click();
  assert.equal(editor.host.text, before);
});

test('Settings has one unified FLF2VA + cached RefMods switch that converts REF2VA clips and adopts endpoint guides', () => {
  const state = doc({
    first: 'image3',
    prompt: '@image4 walks to the door.',
    previews: [{shot: 1000, frame: 0, guide: {filename: 'g0.png', subfolder: 'h3_previews', type: 'output'}}],
  });
  const editor = panel(state, [
    {name: 'image3', kind: 'image', title: 'Opening'},
    {name: 'image4', kind: 'image', title: 'Character'},
  ]);
  editor.setTab('box');
  const FLF_LABEL = 'First & Last Frame + Cached References';
  const flfButtons = findAll(editor.tabPanels.box, (node) => /First & Last Frame \+ Cached References/i.test(node.textContent ?? '')
    && (node.tagName === 'BUTTON' || node.getAttribute?.('role') === 'switch'));
  assert.equal(flfButtons.length, 1, 'Settings must contain only one First & Last Frame control');
  const sw = heading(editor, FLF_LABEL);
  assert.equal(on(editor, FLF_LABEL), false);
  assert.equal(sw.disabled, false);
  assert.equal(sw.children[2].textContent, 'Switch to First & Last Frame');
  assert.equal(editor.refmodProblemEl.hidden, true);

  sw.click();
  const afterOn = saved(editor);
  assert.equal(afterOn.boxes[0].flf_refmods, true);
  assert.deepEqual(afterOn.boxes[0].previews[0].target, {kind: 'first'}, 'turning on adopts free endpoint guides');
  assert.equal(on(editor, FLF_LABEL), true);
  assert.equal(sw.children[2].textContent, 'Active');
  assert.equal(editor.refmodFramesInput.checked, true);

  sw.click();
  assert.equal(saved(editor).boxes[0].flf_refmods, undefined);
  assert.equal(on(editor, FLF_LABEL), false);
  assert.equal(editor.refmodFramesInput.checked, false);

  // Toggling via the native ComfyUI node widget backing input uses the same path and syncs the switch.
  editor.refmodFramesInput.checked = true;
  editor.refmodFramesInput.fire('change');
  assert.equal(saved(editor).boxes[0].flf_refmods, true);
  assert.equal(on(editor, FLF_LABEL), true);
});

test('FLF2VA + cached RefMods switch disables with inline reason when REF2VA cannot convert, but stays switchable off if already on', () => {
  const FLF_LABEL = 'First & Last Frame + Cached References';
  const editor = panel(doc({first: '', prompt: '@image3 walks.'}));
  editor.setTab('box');
  const sw = heading(editor, FLF_LABEL);
  assert.equal(on(editor, FLF_LABEL), false);
  assert.equal(sw.disabled, true);
  assert.equal(sw.children[2].textContent, 'Unavailable');
  assert.equal(editor.refmodProblemEl.hidden, false);
  assert.match(editor.refmodProblemEl.textContent, /needs a First frame/);

  // If flf_refmods was already enabled before the clip became blocked, the switch stays enabled so it can be turned off.
  editor.state.boxes[0].flf_refmods = true;
  editor.renderPanel();
  assert.equal(on(editor, FLF_LABEL), true);
  assert.equal(sw.disabled, false);
  assert.equal(sw.children[2].textContent, 'Still Reference-guided');
  assert.equal(editor.refmodProblemEl.hidden, false);
  sw.click();
  assert.equal(saved(editor).boxes[0].flf_refmods, undefined);
  assert.equal(on(editor, FLF_LABEL), false);
});

test('FLF2VA + cached RefMods is enabled on continuing clips without First frame and hidden on alternate video layers', () => {
  const FLF_LABEL = 'First & Last Frame + Cached References';
  const state = doc();
  state.boxes[1].cut = false;
  state.boxes[1].prompt = '@image3 looks around.';
  const editor = panel(state);
  editor.setTab('box');
  editor.select(1);
  const sw = heading(editor, FLF_LABEL);
  assert.equal(editor.refmodSection.hidden, false);
  assert.equal(sw.disabled, false);
  assert.equal(sw.children[2].textContent, 'Switch to First & Last Frame');
  sw.click();
  assert.equal(saved(editor).boxes[1].flf_refmods, true);

  // Editing an alternate video layer hides the box-level FLF2VA switch.
  const layered = doc();
  Object.assign(layered.boxes[0], {frames: 90, layers: [LAYER], switch: {cuts: [{at: 27, to: 'b2v1'}], fade: 6, sound: 'screen'}});
  layered.boxes[0].id = 'b2x';
  layered.requires = ['video-layers-1'];
  const layerEd = panel(layered);
  layerEd.setTab('box');
  assert.equal(layerEd.refmodSection.hidden, false);
  layerEd.pick('b2v1');
  assert.equal(layerEd.refmodSection.hidden, true);
});
