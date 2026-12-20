// Canvas, the board view of a film: what opening it draws, and that the board's controls change the film through
// the film core and nothing else.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {fileURLToPath} from 'node:url';
import {canvasOn, byClass, byText, menuItems, statusOf} from './canvas_dom.mjs';
import {film, clip} from '../js/film_core_helpers.mjs';
import {FILMS} from './film_fixtures.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';

const three = () => film([clip('a'), clip('b'), clip('c', {cut: true})]);
const saved = (writes) => model.parseState(writes.at(-1).text);

test('opening a film draws a card for each clip, a label for each join, and writes nothing', () => {
  const {view, writes} = canvasOn(three());
  assert.equal(view.root.hidden, false);
  assert.equal(byClass(view.root, 'h3cv-clip').length, 3);
  assert.deepEqual(byClass(view.root, 'h3cv-join').map((node) => node.textContent), ['Extend', 'Cut']);
  assert.equal(view.counts.textContent, '3 clips · 0 generated · 12.0 s');
  assert.equal(view.nextButton.textContent, 'Generate clip 1');
  assert.deepEqual(writes, []);
});

test('a join label opens the three joins and the chosen one is set through the core', () => {
  const {view, core, writes} = canvasOn(three());
  byClass(view.root, 'h3cv-join')[0].click();
  assert.deepEqual(menuItems(view).map((node) => node.children[1].textContent), ['Extend', 'Cut', 'New scene']);
  assert.equal(menuItems(view)[0].getAttribute('aria-checked'), 'true');
  menuItems(view)[2].click();
  assert.equal(model.joinKind(saved(writes).boxes[1]), 'new_scene');
  assert.equal(writes.length, 1);
  assert.equal(core.selected, 1);
  assert.deepEqual(byClass(view.root, 'h3cv-join').map((node) => node.textContent), ['New scene', 'Cut']);
  assert.equal(view.view.menu.isOpen, false);
});

test('the end cap asks what happens next and adds a clip with the chosen join, selected', () => {
  const {view, core, writes} = canvasOn(three());
  byClass(view.root, 'h3cv-end')[0].click();
  assert.equal(byClass(view.view.menu.root, 'h3cv-menu-title')[0].textContent, 'What happens next?');
  menuItems(view)[1].click();
  assert.equal(writes.length, 1);
  assert.equal(saved(writes).boxes.length, 4);
  assert.equal(model.joinKind(saved(writes).boxes[3]), 'cut');
  assert.equal(core.selected, 3);
  assert.equal(byClass(view.root, 'h3cv-clip').length, 4);
  assert.equal(view.panel.title.textContent, 'Clip 4');
});

test('a Transition label offers no joins, only the way to Classic', () => {
  const text = FILMS.find((item) => item.name === 'transition').text;
  const {view, host, writes} = canvasOn(text);
  const [label] = byClass(view.root, 'h3cv-join');
  assert.equal(label.textContent, 'Transition');
  label.click();
  assert.deepEqual(menuItems(view).map((node) => node.children[1].textContent), ['Open in Classic']);
  menuItems(view)[0].click();
  assert.deepEqual(host.calls, [['switch', 'classic', 'box']]);
  assert.deepEqual(writes, []);
});

test('a film with extra video lanes shows one notice and a button that asks the host for Classic', () => {
  const lanes = FILMS.find((item) => /lane/.test(item.name));
  assert.ok(lanes, 'the fixtures hold a film with lanes');
  const {view, host, writes} = canvasOn(lanes.text);
  assert.equal(view.view.lanes.hidden, false);
  assert.equal(byClass(view.root, 'h3cv-clip').length, 0);
  assert.equal(view.panel.root.hidden, true);
  assert.equal(view.nextButton.textContent, 'Open in Classic');
  byText(view.view.lanes, 'Open in Classic')[0].click();
  assert.deepEqual(host.calls, [['switch', 'classic', null]]);
  assert.deepEqual(writes, []);
});

test('a blank film asks what happens first; Write the first clip opens clip 1 without writing', () => {
  const {view, host, writes} = canvasOn(film([{id: 'a', frames: 96, prompt: ''}]));
  assert.equal(view.view.empty.hidden, false);
  assert.equal(view.nextButton.textContent, 'Write the first clip');
  byText(view.root, 'Write the film for me')[0].click();
  assert.deepEqual(host.calls, [['switch', 'classic', 'story']]);
  byText(view.root, 'Write the first clip')[0].click();
  assert.equal(view.view.empty.hidden, true);
  assert.equal(byClass(view.root, 'h3cv-clip').length, 1);
  assert.equal(view.panel.title.textContent, 'Clip 1');
  assert.equal(document.activeElement, view.panel.prompt);
  assert.deepEqual(writes, []);
});

test('selecting a clip shows it in the panel and writes nothing', () => {
  const {view, core, writes} = canvasOn(three());
  byClass(view.root, 'h3cv-clip')[2].click();
  assert.equal(core.selected, 2);
  assert.equal(view.panel.title.textContent, 'Clip 3');
  assert.equal(byClass(view.root, 'h3cv-clip')[2].getAttribute('aria-current'), 'true');
  assert.deepEqual(writes, []);
});

test('arrow keys move between clips, Alt+arrow moves the clip, Delete asks the core', () => {
  const {view, core, writes} = canvasOn(three());
  const key = (node, init) => node.dispatchEvent({type: 'keydown', bubbles: false, preventDefault() {}, stopPropagation() {}, ...init});
  key(byClass(view.root, 'h3cv-clip')[0], {key: 'ArrowRight'});
  assert.equal(core.selected, 1);
  assert.deepEqual(writes, []);
  core.ask = () => true;
  key(byClass(view.root, 'h3cv-clip')[1], {key: 'ArrowRight', altKey: true});
  assert.deepEqual(saved(writes).boxes.map((box) => box.id), ['a', 'c', 'b']);
  key(byClass(view.root, 'h3cv-clip')[0], {key: 'Delete'});
  assert.deepEqual(saved(writes).boxes.map((box) => box.id), ['c', 'b']);
});

test('each card carries its own Generate, which queues one take of that clip', async () => {
  const {view, core, filmHost} = canvasOn(three());
  const cards = byClass(view.root, 'h3cv-clip');
  const generate = byText(cards[1], 'Generate')[0];
  generate.click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(core.selected, 1);
  assert.equal(filmHost.queued.length, 1);
  assert.equal(filmHost.queued[0][1], 2, 'the run names clip 2');
});

test('refresh() redraws after the film changes underneath, as after an Undo', () => {
  const {view, core, filmHost} = canvasOn(three());
  filmHost.text = film([clip('a'), clip('b')]);
  core.load();
  view.refresh();
  assert.equal(byClass(view.root, 'h3cv-clip').length, 2);
});

test('a status redraws the cards: a clip with a take is Done and Next moves on', () => {
  const {view, core} = canvasOn(three());
  core.setStatus(statusOf(core, [['done', 'a.mp4'], ['outdated', 'b.mp4']]));
  view.refresh();
  assert.deepEqual(byClass(view.root, 'h3cv-state').map((node) => node.textContent), ['Done', 'Out of date', 'Not generated yet']);
  assert.equal(view.nextButton.textContent, 'Generate clip 3');
  assert.equal(view.counts.textContent, '3 clips · 1 generated · 12.0 s');
});

test('Leave closes the view, gives the save status back, and remembers the selection for next time', () => {
  const {view, host, core} = canvasOn(three());
  const home = document.createElement('div');
  view.close();
  home.append(host.savedBar);
  view.open(host);
  assert.equal(host.savedBar.parentNode, view.savedSlot);
  byClass(view.root, 'h3cv-clip')[1].click();
  byText(view.root, 'Leave')[0].click();
  assert.equal(view.root.hidden, true);
  assert.equal(view.host, null);
  assert.equal(host.savedBar.parentNode, home);
  core.focus(0);
  view.open(host);
  assert.equal(core.selected, 1, 'the clip that was selected is selected again');
});

test('the switch asks the host for Classic; Undo and Redo ask the host', () => {
  const {view, host} = canvasOn(three());
  host.history.canUndo = true;
  view.refresh();
  assert.equal(view.undoButton.disabled, false);
  assert.equal(view.redoButton.disabled, true);
  view.undoButton.click();
  byText(view.switchEl, 'Classic')[0].click();
  byText(view.switchEl, 'Canvas')[0].click();
  assert.deepEqual(host.calls, [['undo'], ['switch', 'classic', null]]);
});

test('a read-only film says so and offers no edits', () => {
  const {view, writes} = canvasOn(film([clip('a'), clip('b')], {requires: ['a-feature-from-the-future']}));
  assert.equal(view.readOnlyNotice.hidden, false);
  assert.equal(view.nextButton.disabled, true);
  assert.equal(byClass(view.root, 'h3cv-end')[0].disabled, true);
  byClass(view.root, 'h3cv-join')[0].click();
  assert.equal(view.view.menu.isOpen, false);
  assert.deepEqual(writes, []);
});

test('no Canvas module imports the Classic Studio', () => {
  const web = fileURLToPath(new URL('../../web/', import.meta.url));
  const seen = new Set(), queue = ['h3c_canvas.mjs'];
  while (queue.length) {
    const name = queue.pop();
    if (seen.has(name)) continue;
    seen.add(name);
    for (const match of fs.readFileSync(web + name, 'utf8').matchAll(/(?:from|import\()\s*['"]\.\/(h3c_\w+\.m?js)/g)) queue.push(match[1]);
  }
  assert.equal(seen.has('h3c_studio.mjs'), false);
  assert.equal(seen.has('h3c_timeline_editor.mjs'), false);
});

test('Generate all queues every run that is left, through the core', async () => {
  const {view, core, filmHost} = canvasOn(film([clip('a'), clip('b'), clip('c', {cut: true})]));
  core.setStatus(statusOf(core, [['done', 'a.mp4']]));
  view.refresh();
  assert.equal(view.allButton.hidden, false);
  assert.equal(view.allButton.textContent, 'Generate all 2');
  await view.generateAll();
  assert.equal(filmHost.queued.length, 1);
  assert.equal(filmHost.queued[0][0], 2);
  core.setStatus(statusOf(core, [['done', 'a.mp4'], ['done', 'b.mp4']]));
  view.refresh();
  assert.equal(view.allButton.hidden, true);
});

test('the Cast tool adds a character, a place or a prop through the Cast', async () => {
  const added = [];
  const cast = {note: '', async addEntity(kind) { added.push(kind); return false; }};
  const {view} = canvasOn(film([clip('a')]), {host: {editor: {cast}}});
  view.castTool.click();
  menuItems(view)[1].click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  view.castTool.click();
  menuItems(view)[2].click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.deepEqual(added, ['place', 'prop']);
});

test('Film settings: the size, what each clip carries over, and what is said before every clip', () => {
  const {view, host, core, writes} = canvasOn(film([clip('a'), clip('b')]));
  const settings = view.settings;
  assert.equal(settings.dialog.open, false);
  view.settingsButton.click();
  assert.equal(settings.dialog.open, true);
  assert.deepEqual([settings.width.value, settings.height.value], ['768', '448']);
  assert.deepEqual([...settings.carry.children].map((item) => item.value), ['22', '39', '90', '141']);
  assert.equal(settings.carry.value, '39');
  assert.equal(settings.sound.checked, true);
  settings.width.value = '1000';
  settings.width.fire('change');
  assert.deepEqual(host.calls.at(-1), ['size', 1000, 448]);
  assert.equal(settings.width.value, '992');
  settings.carry.value = '90';
  settings.carry.fire('change');
  assert.deepEqual(host.calls.at(-1), ['setting', 'context_frames', '90']);
  settings.sound.checked = false;
  settings.sound.fire('change');
  assert.deepEqual(host.calls.at(-1), ['setting', 'carry_audio', false]);
  const before = writes.length;
  settings.shared.value = 'Film noir, rain.';
  settings.shared.fire('input');
  assert.equal(JSON.parse(writes.at(-1).text).prompt, 'Film noir, rain.');
  assert.equal(writes.length, before + 1);
  assert.equal(core.state.prompt, 'Film noir, rain.');
  settings.dialog.close();
  assert.equal(settings.dialog.open, false);
});

test('Film settings: a setting wired from another node, or a read-only film, cannot be changed here', () => {
  const {view, host} = canvasOn(film([clip('a')]));
  host.locked.add('width').add('context_frames');
  view.settingsButton.click();
  const settings = view.settings;
  assert.equal(settings.width.disabled, true);
  assert.equal(settings.carry.disabled, true);
  assert.equal(settings.sound.disabled, false);
  assert.match(settings.sizeNote.textContent, /wired/);
  assert.match(settings.carryNote.textContent, /wired/);
});
