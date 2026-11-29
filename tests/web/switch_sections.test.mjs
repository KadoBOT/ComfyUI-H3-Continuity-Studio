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

function panel(state = doc()) {
  const host = {text: JSON.stringify(state), read() { return this.text; }, write(value) { this.text = value; },
    context: () => 39, connected: () => ({images: [{name: 'image3', kind: 'image', title: 'Kitchen'}], audios: []}),
    viewUrl: (file) => `/view?filename=${file.filename}`, changed() {}, async queue() {}};
  return new TimelineEditor(host);
}
const saved = (editor) => JSON.parse(editor.host.text);
// The switch heading the section titled `title`.
const heading = (editor, title) => findAll(editor.panelEl, (node) => node.getAttribute?.('role') === 'switch'
  && node.children[1]?.textContent === title)[0];
const on = (editor, title) => heading(editor, title).getAttribute('aria-checked') === 'true';

test('switch section CSS does not style plain <details> summaries as DaVinci toggle pills', () => {
  panel();
  const style = document.getElementById('h3sw-style');
  assert.ok(style, '#h3sw-style is injected');
  assert.doesNotMatch(style.textContent, /details\s*>\s*summary::before/);
  assert.match(style.textContent, /--h3m-signal|#2AA9A1/);
});

test('visual memory has no Off choice: the switch is off, and on starts as Same scene without a bible', () => {
  const editor = panel();
  assert.equal(on(editor, 'Visual memory'), true);
  assert.equal(findAll(editor.memoryEl, (node) => node.tagName === 'OPTION' && node.value === 'off').length, 0);
  heading(editor, 'Visual memory').click();
  assert.equal(saved(editor).boxes[0].memory, 'off');
  assert.equal(editor.memoryEl.children.length, 0);
  heading(editor, 'Visual memory').click();
  assert.equal(saved(editor).boxes[0].memory, 'scene');
});

test('Multiple videos is on with other videos, and off keeps only the main video after a confirmation', () => {
  const state = doc();
  Object.assign(state.boxes[0], {frames: 90, layers: [LAYER], switch: {cuts: [{at: 27, to: 'b2v1'}], fade: 6, sound: 'screen'}});
  state.boxes[0].id = 'b2x';
  state.requires = ['video-layers-1'];
  state.boxes[1].cut = true;
  const editor = panel(state);
  assert.equal(on(editor, 'Multiple videos'), true);
  globalThis.confirm = () => false;
  heading(editor, 'Multiple videos').click();
  assert.equal(saved(editor).boxes[0].layers.length, 1, 'a dismissed confirmation keeps the videos');
  globalThis.confirm = () => true;
  heading(editor, 'Multiple videos').click();
  assert.equal(saved(editor).boxes[0].layers, undefined);
  assert.equal(on(editor, 'Multiple videos'), false);
  delete globalThis.confirm;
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

test('FLF2VA + cached RefMods switch toggles flf_refmods', () => {
  const editor = panel();
  assert.equal(on(editor, 'FLF2VA + cached RefMods'), false);
  heading(editor, 'FLF2VA + cached RefMods').click();
  assert.equal(saved(editor).boxes[0].flf_refmods, true);
  assert.equal(on(editor, 'FLF2VA + cached RefMods'), true);
});

test('read-only Timelines keep their switches still', () => {
  const state = doc();
  state.requires = ['future-1'];
  const editor = panel(state);
  const before = editor.host.text;
  heading(editor, 'Visual memory').click();
  assert.equal(editor.host.text, before);
});
