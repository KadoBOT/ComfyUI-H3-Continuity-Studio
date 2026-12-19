import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {installDom} from './fake_dom.mjs';
import {coreOn, film, clip} from '../js/film_core_helpers.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';

installDom();
const {TimelineFace} = await import('../../web/h3c_timeline_face.mjs');
const source = name => fs.readFileSync(new URL(`../../web/${name}`, import.meta.url), 'utf8');

function faceOn(text) {
  const made = coreOn(text), node = {widgets: [], addWidget(type, name, value, callback, options) {
    const widget = {type, name, value, callback, options: {...options}};
    this.widgets.push(widget);
    return widget;
  }};
  const face = new TimelineFace({core: made.core, open() {}, renderNext() {}, renderAll() {}});
  face.mountWidgets(node);
  return {...made, face, widget: name => node.widgets.find(item => item.name === name)};
}

test('the face edits the film through the core, with no editor', async () => {
  const {core, host, face, widget} = faceOn(film([clip('a'), clip('b', {cut: true})]));
  widget('h3c_clip').callback('Clip 2');
  assert.equal(core.selected, 1);
  widget('h3c_clip_join').callback('New scene');
  assert.equal(model.joinKind(core.state.boxes[1]), 'new_scene');
  widget('h3c_clip_seed').callback('99');
  assert.equal(core.state.boxes[1].seed, 99);
  widget('h3c_clip_seed_mode').callback('Randomize');
  assert.equal(core.state.boxes[1].seed_mode, 'randomize');
  widget('h3c_clip_exact').callback(true);
  assert.equal(core.state.boxes[1].exact, true);
  widget('h3c_clip_memory').callback('Same scene');
  assert.equal(core.state.boxes[1].memory, 'scene');
  face.settings();
  assert.equal(face.generateButton.disabled, false);
  assert.equal(widget('h3c_clip_frames').options.max, core.frameLimit());
  face.generateButton.click();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(host.queued.length, 1);
});

test('text that is not a seed shows on the face and blocks Generate until another clip is chosen', () => {
  const {core, host, face, widget} = faceOn(film([clip('a'), clip('b', {cut: true})]));
  const before = host.text;
  widget('h3c_clip_seed').callback('abc');
  face.settings();
  assert.equal(face.seedError, 'Use an unsigned 64-bit integer.');
  assert.equal(face.generateButton.disabled, true);
  assert.equal(core.canRenderRemaining(), false);
  assert.equal(host.text, before);
  widget('h3c_clip').callback('Clip 2');
  face.settings();
  assert.equal(face.seedError, '');
  assert.equal(face.generateButton.disabled, false);
});

test('the face and the host no longer read Classic\'s fields', () => {
  assert.doesNotMatch(source('h3c_timeline_face.mjs'), /\beditor\b/);
  assert.doesNotMatch(source('h3c_timeline.js'), /editor\.(summaryEl|renderButton|boxRenderButton|seedInput)\b/);
});
