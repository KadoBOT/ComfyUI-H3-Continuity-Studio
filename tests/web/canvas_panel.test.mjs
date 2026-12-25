// What opens around a selection in Canvas, the toolbar and the composer: each control changes the film through the
// film core, and a field the film refuses goes back to what the film says.
import test from 'node:test';
import assert from 'node:assert/strict';
import {canvasOn, byClass, byText, menuItems, statusOf} from './canvas_dom.mjs';
import {film, clip} from '../js/film_core_helpers.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';

const three = (extra = {}) => film([clip('a'), clip('b'), clip('c', {cut: true})], extra);
const saved = (writes) => model.parseState(writes.at(-1).text);
const pictures = {connected: () => ({images: [{name: 'image1', title: 'Hero', preview: '/hero.png', studio: true},
  {name: 'image2', title: 'Street', preview: '/street.png', studio: true}], audios: [], videos: [], video_audios: []})};
const tick = () => new Promise((resolve) => setTimeout(resolve, 0));
const set = (input, value, type = 'change') => { input.value = value; input.fire(type); };

test('typing what happens saves it as typing, and leaving the box settles it', () => {
  const {view, writes} = canvasOn(three());
  set(view.panel.prompt, 'A fox crosses the road.', 'input');
  assert.equal(saved(writes).boxes[0].prompt, 'A fox crosses the road.');
  assert.equal(writes.at(-1).typing, true);
  view.panel.prompt.fire('blur');
  assert.equal(writes.at(-1).typing, false);
  assert.equal(view.panel.prompt.value, 'A fox crosses the road.');
});

test('the length is given in seconds and snaps to what the model makes; the seed is a number or nothing', () => {
  const {view, core, writes} = canvasOn(three());
  set(view.panel.length, '6');
  const frames = saved(writes).boxes[0].frames;
  assert.equal(frames, model.snapFrames(144, true, 39));
  assert.equal(view.panel.length.value, model.seconds(frames));
  set(view.panel.seed, '42');
  assert.equal(saved(writes).boxes[0].seed, 42);
  const count = writes.length;
  set(view.panel.seed, 'banana');
  assert.equal(writes.length, count, 'a seed that is not a number is not saved');
  assert.equal(view.panel.seedNote.hidden, false);
  assert.equal(core.seedError !== '', true);
});

test('How it starts is the join: the first clip has none, a later one sets it through the core', () => {
  const {view, writes} = canvasOn(three());
  assert.equal(view.panel.join.hidden, true);
  assert.equal(view.panel.joinNote.textContent, 'The film starts with this clip.');
  byClass(view.root, 'h3cv-clip')[1].click();
  assert.equal(view.panel.join.hidden, false);
  assert.equal(view.panel.join.value, 'continue');
  set(view.panel.join, 'cut');
  assert.equal(model.joinKind(saved(writes).boxes[1]), 'cut');
  assert.deepEqual(byClass(view.root, 'h3cv-join').map((node) => node.textContent), ['Cut', 'Cut']);
});

test('Plug in offers the cards not yet in the clip; plugging writes the mention and Unplug takes it out', async () => {
  const {view, writes} = canvasOn(three(), {services: pictures});
  assert.equal(view.panel.plugNone.hidden, false);
  view.panel.plugButton.click();
  assert.deepEqual(menuItems(view).map((node) => node.children[1].textContent), ['Hero', 'Street']);
  menuItems(view)[0].click();
  await tick();
  assert.equal(saved(writes).boxes[0].prompt, 'Clip a. @image1');
  const rows = byClass(view.panel.plugs, 'h3cv-plug-role');
  assert.deepEqual(rows.map((node) => node.textContent), ['Reference']);
  assert.equal(byClass(view.root, 'h3cv-card').length, 2);
  byText(view.panel.plugs, 'Unplug')[0].click();
  assert.equal(saved(writes).boxes[0].prompt, 'Clip a.');
  assert.equal(view.panel.plugNone.hidden, false);
});

test('a picture starts or ends a clip where the film allows it', () => {
  const {view, writes} = canvasOn(three(), {services: pictures});
  assert.equal(view.panel.first.disabled, false);
  assert.equal(view.panel.last.disabled, true, 'clip 2 carries on from clip 1');
  set(view.panel.first, 'image2');
  assert.equal(saved(writes).boxes[0].first, 'image2');
  byClass(view.root, 'h3cv-clip')[1].click();
  assert.equal(view.panel.first.disabled, true);
  assert.equal(view.panel.firstNote.hidden, false);
});

test('remembering: every way Classic has, chosen from one list', () => {
  const {view, core, writes} = canvasOn(film([clip('a'), clip('b', {memory: 'scene'}), clip('c', {memory: 'cast'})]));
  const mode = view.panel.memoryMode, values = () => [...mode.children].map(item => item.value);
  assert.equal(mode.value, 'off');
  assert.deepEqual(values(), ['off', 'scene', 'scene_tail', 'selected']);
  byClass(view.root, 'h3cv-clip')[1].click();
  assert.equal(mode.value, 'scene');
  assert.equal(view.panel.moments.hidden, true);
  mode.value = 'scene_tail';
  mode.fire('change');
  assert.equal(saved(writes).boxes[1].memory, 'scene_tail');
  assert.match(view.panel.memoryNote.textContent, /end of the clip before/i);
  mode.value = 'off';
  mode.fire('change');
  assert.equal(saved(writes).boxes[1].memory, 'off');
  byClass(view.root, 'h3cv-clip')[2].click();
  assert.deepEqual(values(), ['off', 'scene', 'scene_tail', 'selected', 'cast']);
  assert.equal(mode.value, 'cast');
  assert.equal(core.state.boxes[2].memory, 'cast');
});

test('remembering moments I choose: an earlier clip, a time and what to keep, up to three', () => {
  const {view, core, writes} = canvasOn(film([clip('a'), clip('b'), clip('c', {memory: 'selected'})]));
  core.setStatus(statusOf(core, [['done', 'a.mp4'], ['done', 'b.mp4']]));
  byClass(view.root, 'h3cv-clip')[2].click();
  const panel = view.panel;
  assert.equal(panel.moments.hidden, false);
  assert.deepEqual([...panel.momentSource.children].map(item => [item.value, item.textContent]), [['a', 'Clip 1'], ['b', 'Clip 2']]);
  assert.equal(panel.momentSource.value, 'b');
  assert.match(panel.momentVideo.src, /b\.mp4/);
  assert.equal(panel.momentAdd.disabled, true);
  panel.momentSource.value = 'a';
  panel.momentSource.fire('change');
  assert.match(panel.momentVideo.src, /a\.mp4/);
  panel.momentTime.value = '0.5';
  panel.momentTime.fire('change');
  panel.momentText.value = 'red door';
  panel.momentText.fire('input');
  assert.equal(panel.momentAdd.disabled, false);
  panel.momentAdd.click();
  assert.deepEqual(saved(writes).boxes[2].memories, [{box: 'a', frame: 12, label: 'red door'}]);
  assert.equal(panel.momentText.value, '');
  const rows = () => byClass(panel.momentList, 'h3cv-moment');
  assert.equal(rows().length, 1);
  assert.match(rows()[0].textContent, /Clip 1 · 0\.50 s/);
  const label = byClass(rows()[0], 'h3cv-moment-text')[0];
  label.value = 'green door';
  label.fire('change');
  assert.equal(saved(writes).boxes[2].memories[0].label, 'green door');
  byText(rows()[0], 'Remove')[0].click();
  assert.deepEqual(saved(writes).boxes[2].memories, []);
  assert.match(panel.momentCount.textContent, /0 of 3/);
});

test('Same scene offers the end of the clip before once the scene has moved on', () => {
  const {view, writes} = canvasOn(film([clip('a'), clip('b'), clip('c', {memory: 'scene'})]));
  byClass(view.root, 'h3cv-clip')[2].click();
  assert.equal(view.panel.memoryTail.hidden, false);
  view.panel.memoryTail.click();
  assert.equal(saved(writes).boxes[2].memory, 'scene_tail');
  assert.equal(view.panel.memoryTail.hidden, true);
});

test('Something is not right: the first remedy sets Same scene, the second makes another take', async () => {
  const {view, core, filmHost, writes} = canvasOn(three());
  core.setStatus(statusOf(core, [['done', 'a.mp4']]));
  view.refresh();
  view.panel.fixMemory.click();
  assert.equal(saved(writes).boxes[0].memory, 'scene');
  assert.equal(view.panel.fixMemory.disabled, true);
  const seed = saved(writes).boxes[0].seed;
  view.panel.fixAgain.click();
  await tick();
  assert.notEqual(saved(writes).boxes[0].seed, seed, 'another take has a new seed');
  assert.equal(filmHost.queued.length, 1);
});

test('a take that lands is shown with Keep and Try again; Keep writes nothing', async () => {
  const takes = async () => ({ok: true, box: {in_use: {created: '2026-01-02', seed: 9}, takes: [
    {folder: 't1', created: '2026-01-01', seed: 1, usable: true, video: {filename: 'old.mp4'}}]}});
  const {view, host, core, filmHost, writes} = canvasOn(three(), {services: {takes}});
  byClass(view.root, 'h3cv-clip')[0].click();
  view.panel.generate.click();
  await tick();
  assert.equal(filmHost.queued.length, 1);
  assert.equal(view.panel.decideBox.hidden, true);
  host.state = {running: true, turn: false};
  host.running = 1;
  view.refresh();
  assert.equal(view.nextButton.textContent, 'Generating clip 1…');
  assert.equal(view.nextButton.disabled, true);
  assert.equal(view.stopButton.hidden, false);
  host.state = {running: false, turn: false};
  core.setStatus(statusOf(core, [['done', 'new.mp4']]));
  view.refresh();
  await tick();
  view.refresh();
  assert.equal(view.panel.decideBox.hidden, false);
  const count = writes.length;
  assert.equal(byText(view.panel.decideBox, 'Keep take 2').length, 1);
  byText(view.panel.decideBox, 'Keep take 2')[0].click();
  assert.equal(view.panel.decideBox.hidden, true);
  assert.equal(writes.length, count, 'the take is already in use');
});

test('Try again rolls the seed and queues one more take', async () => {
  const {view, core, filmHost, writes} = canvasOn(three());
  core.setStatus(statusOf(core, [['done', 'a.mp4']]));
  view.refresh();
  assert.equal(view.panel.generate.textContent, 'Try again');
  view.panel.generate.click();
  await tick();
  assert.notEqual(saved(writes).boxes[0].seed, 1);
  assert.equal(filmHost.queued.length, 1);
});

test('an earlier take can be watched and put in use, which posts the take and saves its seed', async () => {
  const asked = [];
  const takes = async (action, body) => {
    asked.push([action, body.take ?? null]);
    return action === 'use' ? {ok: true} : {ok: true, box: {in_use: {created: '2026-01-02', seed: 9}, takes: [
      {folder: 't1', created: '2026-01-01', seed: 77, usable: true, video: {filename: 'old.mp4'}}]}};
  };
  const {view, core, writes} = canvasOn(three(), {services: {takes}});
  byClass(view.root, 'h3cv-clip')[0].click();
  core.setStatus(statusOf(core, [['done', 'a.mp4']]));
  view.refresh();
  await tick();
  assert.equal(view.panel.takesStrip.hidden, false);
  assert.equal(view.panel.takeLabel.textContent, 'Take 2 of 2');
  assert.deepEqual([view.panel.takePrev.disabled, view.panel.takeNext.disabled], [false, true]);
  view.panel.takeLabel.click();
  assert.deepEqual(menuItems(view).map((node) => byClass(node, 'h3cv-menu-word')[0].textContent), ['Take 1', 'Take 2 · in use']);
  view.view.menu.close();
  view.panel.takePrev.click();
  assert.equal(view.panel.takeLabel.textContent, 'Take 1 of 2');
  assert.equal(view.panel.video.src, '/view?filename=old.mp4');
  view.panel.takeNext.click();
  assert.equal(view.panel.video.src, '/view?filename=a.mp4');
  view.panel.takeLabel.click();
  menuItems(view)[0].click();
  assert.equal(view.panel.video.src, '/view?filename=old.mp4');
  byText(view.panel.decideBox, 'Use take 1')[0].click();
  await tick();
  assert.deepEqual(asked.filter(([action]) => action === 'use'), [['use', 't1']]);
  assert.equal(saved(writes).boxes[0].seed, 77);
});

test('Duplicate and Delete go through the core', () => {
  const {view, core, writes} = canvasOn(three());
  view.panel.duplicate.click();
  assert.equal(saved(writes).boxes.length, 4);
  assert.equal(core.selected, 1);
  view.panel.remove.click();
  assert.equal(saved(writes).boxes.length, 3);
  assert.deepEqual(saved(writes).boxes.map((box) => box.id).includes('a'), true);
});

test('Open in Classic opens Classic on the selected clip', () => {
  const {view, host, core} = canvasOn(three());
  byClass(view.root, 'h3cv-clip')[2].click();
  view.panel.classic.click();
  assert.deepEqual(host.calls, [['switch', 'classic', 'box']]);
  assert.equal(core.selected, 2);
});

test('a picture card shows its clips; plugging there writes the mention; an unused picture can be removed', async () => {
  const text = three({pictures: [{slot: 'image1', file: 'a.png'}]});
  const {view, writes} = canvasOn(text, {services: pictures});
  byClass(view.root, 'h3cv-card')[0].click();
  assert.equal(view.panel.title.textContent, 'Hero');
  assert.equal(view.panel.clipBody.hidden, true);
  assert.equal(view.panel.removeCard.hidden, false);
  const chips = () => byClass(view.panel.cardClips, 'h3cv-clipchip');
  assert.deepEqual(chips().map((chip) => [chip.textContent, chip.getAttribute('aria-pressed')]), [['1', 'false'], ['2', 'false'], ['3', 'false']]);
  chips()[1].click();
  await tick();
  assert.equal(saved(writes).boxes[1].prompt, 'Clip b. @image1');
  assert.equal(chips()[1].getAttribute('aria-pressed'), 'true');
  assert.equal(view.panel.removeCard.disabled, true, 'a picture in use stays');
  chips()[1].click();
  assert.equal(saved(writes).boxes[1].prompt, 'Clip b.');
  view.panel.removeCard.click();
  assert.deepEqual(saved(writes).pictures ?? [], []);
});

test('a character is added, named and plugged in through the Cast functions Classic calls', async () => {
  const cast = {calls: [], busy: false, note: ''};
  const {view, core} = canvasOn(three({bible: {entities: [{id: 'e1', kind: 'character', name: 'Mara', pictures: [], description: '', looks: []}], next: 2}}),
    {host: {editor: {cast}}});
  cast.addToClip = async (box, entity) => { cast.calls.push(['assign', box, entity]); return true; };
  cast.applyEntity = async (entity) => { cast.calls.push(['apply', entity.name, entity.description]); return true; };
  cast.saveSchedule = (box, schedule) => { cast.calls.push(['schedule', box, schedule]); };
  cast.addEntity = async (kind) => {
    cast.calls.push(['add', kind]);
    core.state.bible.entities.push({id: 'e2', kind, name: 'Character 2', pictures: [], description: '', looks: []});
    return true;
  };
  byClass(view.root, 'h3cv-card')[0].click();
  assert.equal(view.panel.title.textContent, 'Mara');
  view.panel.name.value = 'Mara Voss';
  view.panel.name.fire('change');
  await tick();
  byClass(view.panel.cardClips, 'h3cv-clipchip')[0].click();
  await tick();
  view.castTool.click();
  assert.deepEqual(menuItems(view).map((node) => byClass(node, 'h3cv-menu-word')[0].textContent), ['Character', 'Place', 'Prop']);
  menuItems(view)[0].click();
  await tick();
  assert.deepEqual(cast.calls, [['apply', 'Mara Voss', ''], ['assign', 'a', 'e1'], ['add', 'character']]);
  assert.equal(view.panel.title.textContent, 'Character 2');
});

test('a character on a clip with a schedule is unplugged by saving the schedule without it', () => {
  const cast = {calls: [], saveSchedule(box, schedule) { this.calls.push([box, schedule]); }};
  const text = film([clip('a', {schedule: {entities: ['e1'], place: null}}), clip('b')],
    {bible: {entities: [{id: 'e1', kind: 'character', name: 'Mara', pictures: [], description: '', looks: []}], next: 2}});
  const {view} = canvasOn(text, {host: {editor: {cast}}});
  assert.deepEqual(byClass(view.panel.plugs, 'h3cv-plug-role').map((node) => node.textContent), ['In this clip']);
  byText(view.panel.plugs, 'Unplug')[0].click();
  assert.deepEqual(cast.calls, [['a', {entities: [], place: null}]]);
});

test('the player plays the file of the take in use, and the joined stack of a clip with several videos', async () => {
  const {view, core} = canvasOn(three(), {services: {takes: async () => ({ok: true, busy: false, box: {in_use: null, takes: []}})}});
  byClass(view.root, 'h3cv-clip')[0].click();
  core.setStatus(statusOf(core, [['done', 'a.mp4'], ['done', 'b.mp4']]));
  view.refresh();
  await tick();
  assert.equal(view.panel.video.src, '/view?filename=a.mp4');
  assert.equal(view.panel.video.hidden, false);
  const made = statusOf(core, [['done', 'a.mp4'], ['done', 'b.mp4']]);
  made.boxes[0].stack = {file: {filename: 'a-stack.mp4', type: 'output', subfolder: ''}};
  core.setStatus(made);
  view.refresh();
  assert.equal(view.panel.video.src, '/view?filename=a-stack.mp4');
});

test('a saved take can be deleted: Canvas says how much goes, asks, then removes it and lists the takes again', async () => {
  const asked = [];
  let left = [{folder: 't1', created: '2026-01-01', seed: 77, usable: true, video: {filename: 'old.mp4'}}];
  const takes = async (action, body) => {
    asked.push([action, body.apply ?? null]);
    if (action === 'delete') {
      if (body.apply) left = [];
      return {ok: true, count: 1, bytes: 3 * 1024 ** 2};
    }
    return {ok: true, box: {in_use: {created: '2026-01-02', seed: 9}, takes: left}};
  };
  const {view, core, writes} = canvasOn(three(), {services: {takes}});
  byClass(view.root, 'h3cv-clip')[0].click();
  core.setStatus(statusOf(core, [['done', 'a.mp4']]));
  view.refresh();
  await tick();
  const before = writes.length;
  view.panel.takePrev.click();
  byText(view.panel.decideBox, 'Delete take 1')[0].click();
  await tick();
  assert.match(view.panel.decideBox.textContent, /Delete take 1 \(3\.0 MB\)\? This can’t be undone\./);
  assert.deepEqual(asked.filter(([action]) => action === 'delete'), [['delete', false]]);
  byText(view.panel.decideBox, 'Delete')[0].click();
  await tick();
  await tick();
  assert.deepEqual(asked.filter(([action]) => action === 'delete'), [['delete', false], ['delete', true]]);
  assert.equal(view.panel.takesStrip.hidden, true);
  assert.equal(view.panel.video.src, '/view?filename=a.mp4');
  assert.equal(writes.length, before, 'deleting a saved take does not change the film');
});

test('Try again can make up to six takes at once', async () => {
  const {view, core, filmHost} = canvasOn(three());
  core.setStatus(statusOf(core, [['done', 'a.mp4']]));
  view.refresh();
  const count = view.panel.takeCount;
  assert.deepEqual([...count.children].map((item) => item.textContent), ['1 take', '2 takes', '3 takes', '4 takes', '5 takes', '6 takes']);
  count.value = '3';
  count.fire('change');
  assert.equal(view.panel.generate.textContent, 'Try again, 3 takes');
  view.panel.generate.click();
  await tick();
  await tick();
  assert.equal(filmHost.queued.length, 3);
  byClass(view.root, 'h3cv-clip')[1].click();
  assert.equal(count.value, '1');
});

const withVideos = (core, rows) => core.setStatus({ok: true, boxes: core.state.boxes.map((box) => {
  const made = rows[box.id];
  return made ? {id: box.id, status: 'done', video: {file: {filename: made.main}, frames: box.frames, fps: 24},
    ...(made.stack ? {stack: {file: {filename: made.stack}}} : {}),
    videos: (box.layers ?? []).map((layer) => (made[layer.id] ? {id: layer.id, status: 'done', video: {file: {filename: made[layer.id]}}} : {id: layer.id, status: 'pending'}))}
    : {id: box.id, status: 'pending'};
})});

test('+ Video makes another video of the clip; picking it edits and generates that video', async () => {
  const {view, core, filmHost, writes} = canvasOn(three());
  byClass(view.root, 'h3cv-clip')[1].click();
  const part = view.panel.videos;
  assert.equal(part.list.hidden, true);
  assert.equal(byClass(view.root, 'h3cv-video').length, 0);
  part.add.click();
  const [layer] = saved(writes).boxes[1].layers;
  assert.equal(layer.prompt, 'Clip b.');
  // The new video is a card under its clip, and it is the one selected.
  const stacked = () => byClass(view.root, 'h3cv-video');
  assert.deepEqual(stacked().map((node) => [byClass(node, 'h3cv-num')[0].textContent, node.getAttribute('aria-current')]), [['2b', 'true']]);
  assert.equal(byClass(view.root, 'h3cv-clip')[1].getAttribute('aria-current'), null);
  assert.equal(byClass(view.root, 'h3cv-swap')[0].textContent, 'Switches at 2.1 s · quick fade');
  assert.deepEqual([view.panel.removeVideo.hidden, view.panel.duplicate.hidden, part.add.hidden], [false, true, true]);
  assert.deepEqual(byClass(part.list, 'h3cv-video-pick').map((node) => [node.textContent, node.getAttribute('aria-pressed')]),
    [['Main video', 'false'], ['Video 2b', 'true']]);
  assert.equal(view.panel.title.textContent, 'Clip 2 · video 2b');
  assert.equal(view.panel.generate.textContent, 'Generate video 2b');
  assert.equal(view.panel.takesStrip.hidden, true);
  assert.equal(view.panel.joinField.hidden, true);
  view.panel.prompt.value = 'A close-up of her hands.';
  view.panel.prompt.fire('input');
  core.flushTyping();
  assert.equal(saved(writes).boxes[1].layers[0].prompt, 'A close-up of her hands.');
  assert.equal(saved(writes).boxes[1].prompt, 'Clip b.');
  view.panel.generate.click();
  await tick();
  await tick();
  assert.equal(filmHost.queued.at(-1)[4], layer.id);
  withVideos(core, {b: {main: 'b.mp4', stack: 'b-stack.mp4', [layer.id]: 'b2.mp4'}});
  view.refresh();
  assert.equal(view.panel.video.src, '/view?filename=b2.mp4');
  assert.equal(view.panel.generate.textContent, 'Try again');
  byClass(view.root, 'h3cv-clip')[1].click();
  assert.equal(view.panel.title.textContent, 'Clip 2');
  assert.equal(view.panel.video.src, '/view?filename=b-stack.mp4');
  assert.equal(view.panel.joinField.hidden, false);
  assert.deepEqual([view.panel.removeVideo.hidden, view.panel.duplicate.hidden], [true, false]);
  // The card under the clip selects its video again, and Remove this video takes it out.
  stacked()[0].click();
  assert.equal(view.panel.title.textContent, 'Clip 2 · video 2b');
  view.panel.removeVideo.click();
  assert.equal(saved(writes).boxes[1].layers, undefined);
  assert.equal(stacked().length, 0);
  assert.equal(view.panel.title.textContent, 'Clip 2');
});

test('the switch between the videos of a clip: when, how soft, and whose sound', () => {
  const {view, core, writes} = canvasOn(three());
  byClass(view.root, 'h3cv-clip')[1].click();
  const part = view.panel.videos;
  part.add.click();
  const id = saved(writes).boxes[1].layers[0].id;
  assert.equal(view.panel.switchBody.hidden, true);
  // The label between the two videos on the board opens the switch.
  byClass(view.root, 'h3cv-swap')[0].click();
  assert.equal(view.panel.title.textContent, 'The switch in clip 2');
  assert.deepEqual([view.panel.switchBody.hidden, view.panel.clipBody.hidden], [false, true]);
  assert.equal(byClass(view.root, 'h3cv-swap')[0].getAttribute('aria-current'), 'true');
  const [swap] = byClass(part.swaps, 'h3cv-input');
  swap.value = '1.25';
  swap.fire('change');
  assert.equal(saved(writes).boxes[1].switch.cuts[0].at, 30);
  assert.equal(byClass(view.root, 'h3cv-swap')[0].textContent, 'Switches at 1.3 s · quick fade');
  assert.deepEqual([...part.fade.children].map((item) => item.value), ['0', '6', '12']);
  part.fade.value = '12';
  part.fade.fire('change');
  assert.equal(saved(writes).boxes[1].switch.fade, 12);
  assert.deepEqual([...part.sound.children].map((item) => item.textContent), ['The video on screen', 'Main video', 'Video 2b']);
  part.sound.value = id;
  part.sound.fire('change');
  assert.equal(saved(writes).boxes[1].switch.sound, id);
  byText(part.list, 'Remove')[0].click();
  assert.equal(saved(writes).boxes[1].layers, undefined);
  assert.deepEqual([view.panel.switchBody.hidden, view.panel.clipBody.hidden, view.panel.title.textContent], [true, false, 'Clip 2']);
  assert.equal(core.pickedLayer(), null);
});

test('a clip that already holds four videos says why it takes no more', () => {
  const {view, core} = canvasOn(three());
  byClass(view.root, 'h3cv-clip')[1].click();
  for (let made = 0; made < 3; made += 1) view.panel.videos.add.click();
  assert.equal(core.state.boxes[1].layers.length, 3);
  assert.equal(view.panel.videos.add.disabled, true);
  assert.match(view.panel.videos.note.textContent, /at most 4 videos/);
});

test('a character card says how they sound and holds a recording of their voice, through the Cast functions Classic calls', async () => {
  const cast = {calls: [], busy: false, note: ''};
  const mara = {id: 'e1', kind: 'character', name: 'Mara', pictures: [], description: '', looks: [], voice: 'low and dry'};
  const yard = {id: 'e2', kind: 'place', name: 'Yard', pictures: [], description: '', looks: []};
  const {view, core} = canvasOn(three({bible: {entities: [mara, yard], next: 3}}), {host: {editor: {cast}}});
  cast.applyEntity = async (entity) => { cast.calls.push(['apply', entity.voice]); return true; };
  cast.uploadClip = async (entity, file) => {
    cast.calls.push(['upload', entity.id, file.name]);
    core.state.bible.entities[0].voice_clip = 'audio1';
    core.state.voice_clips = [{slot: 'audio1', file: {filename: 'mara.wav', type: 'input', subfolder: ''}}];
    return true;
  };
  cast.removeClip = async (entity) => { cast.calls.push(['remove', entity.voice_clip]); return true; };
  const [first, second] = byClass(view.root, 'h3cv-card');
  first.click();
  const voice = view.panel.voice;
  assert.equal(voice.root.hidden, false);
  assert.equal(voice.words.value, 'low and dry');
  assert.equal(voice.file.textContent, 'No recording yet');
  assert.equal(voice.play.hidden, true);
  assert.equal(voice.remove.hidden, true);
  voice.words.value = '  bright, quick  ';
  voice.words.fire('change');
  await tick();
  voice.words.value = '';
  voice.words.fire('change');
  await tick();
  voice.input.files = [{name: 'mara.wav'}];
  voice.input.fire('change');
  await tick();
  view.refresh();
  assert.equal(view.panel.voice.file.textContent, 'mara.wav');
  assert.equal(view.panel.voice.play.hidden, false);
  assert.equal(view.panel.voice.upload.textContent, 'Replace…');
  view.panel.voice.play.click();
  assert.equal(view.panel.voice.audio.src, '/view?filename=mara.wav');
  assert.equal(view.panel.voice.play.textContent, 'Stop');
  view.panel.voice.remove.click();
  await tick();
  assert.deepEqual(cast.calls, [['apply', 'bright, quick'], ['apply', undefined], ['upload', 'e1', 'mara.wav'], ['remove', 'audio1']]);
  second.click();
  assert.equal(view.panel.voice.root.hidden, true, 'a place has no voice');
});

test('a start or end picture is generated in Classic: the link opens that clip on its picture generator', () => {
  const opened = [];
  const {view, host, writes} = canvasOn(three(), {host: {editor: {cast: null, openStillTarget: (box, target) => opened.push([box, target])}}});
  byClass(view.root, 'h3cv-clip')[2].click();
  assert.equal(view.panel.firstMake.hidden, false, 'clip 3 starts new, so it can start on a picture');
  view.panel.lastMake.click();
  assert.deepEqual(host.calls, [['switch', 'classic', 'box']]);
  assert.deepEqual(opened, [['c', {kind: 'last'}]]);
  byClass(view.root, 'h3cv-clip')[1].click();
  assert.equal(view.panel.firstMake.hidden, true, 'clip 2 carries on from clip 1');
  assert.deepEqual(writes, []);
});
