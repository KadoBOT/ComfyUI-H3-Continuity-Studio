// Canvas on a phone: the same film as a list.
import test from 'node:test';
import assert from 'node:assert/strict';
import {canvasOn, byClass, byText, menuItems} from './canvas_dom.mjs';
import {film, clip} from '../js/film_core_helpers.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';

const pictures = {connected: () => ({images: [{name: 'image1', title: 'Hero', preview: '/hero.png', studio: true}],
  audios: [], videos: [], video_audios: []})};
const three = () => film([clip('a', {prompt: 'She waits. @image1'}), clip('b'), clip('c', {cut: true})]);

test('a narrow window draws rows, not cards, with the plugged-in things as chips', () => {
  const {view, writes} = canvasOn(three(), {phone: true, services: pictures});
  assert.equal(view.view.list.hidden, false);
  assert.equal(view.view.world.hidden, true);
  assert.equal(byClass(view.view.list, 'h3cv-rowcard').length, 3);
  assert.equal(byClass(view.root, 'h3cv-clip').length, 0);
  assert.deepEqual(byClass(view.view.list, 'h3cv-chip').map((node) => node.textContent), ['Hero']);
  assert.deepEqual(writes, []);
});

test('a pill between two rows opens the join menu', () => {
  const {view, writes} = canvasOn(three(), {phone: true});
  const pills = byClass(view.view.list, 'h3cv-join');
  assert.deepEqual(pills.map((node) => node.textContent), ['Extend', 'Cut']);
  pills[0].click();
  menuItems(view)[1].click();
  assert.equal(model.joinKind(model.parseState(writes.at(-1).text).boxes[1]), 'cut');
});

test('a row opens the panel over the list, and Back returns to the list', () => {
  const {view, core} = canvasOn(three(), {phone: true});
  assert.equal(view.panel.root.classList.contains('h3cv-panel-open'), false);
  byClass(view.view.list, 'h3cv-rowcard')[1].click();
  assert.equal(core.selected, 1);
  assert.equal(view.panel.root.classList.contains('h3cv-panel-open'), true);
  assert.equal(view.panel.title.textContent, 'Clip 2');
  view.panel.back.click();
  assert.equal(view.panel.root.classList.contains('h3cv-panel-open'), false);
  assert.equal(core.selected, 1);
});

test('the list ends with a way to add what happens next', () => {
  const {view, writes} = canvasOn(three(), {phone: true});
  byText(view.view.list, 'Add what happens next')[0].click();
  menuItems(view)[2].click();
  const boxes = model.parseState(writes.at(-1).text).boxes;
  assert.equal(boxes.length, 4);
  assert.equal(model.joinKind(boxes[3]), 'new_scene');
  assert.equal(view.panel.root.classList.contains('h3cv-panel-open'), true, 'the new clip opens to be described');
});
