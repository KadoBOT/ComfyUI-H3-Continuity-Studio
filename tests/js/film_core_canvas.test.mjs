// The operations a board asks of the film core by clip, with no page present.
import test from 'node:test';
import assert from 'node:assert/strict';
import * as model from '../../web/h3c_timeline_model.mjs';
import {film, clip, coreOn} from './film_core_helpers.mjs';

const three = () => film([clip('a'), clip('b'), clip('c', {cut: true})]);
const saved = host => JSON.parse(host.text);
const joins = host => saved(host).boxes.map(box => model.joinKind(box));

test('a board adds a clip with its join as one edit', () => {
  const {core, host} = coreOn(three());
  assert.equal(core.addClip('new_scene'), 3);
  assert.equal(host.writes.length, 1);
  assert.deepEqual(joins(host), ['continue', 'continue', 'cut', 'new_scene']);
  assert.equal(core.selected, 3);
  assert.deepEqual([...core.selectedIds], [core.box().id]);
  assert.equal(core.addClip('continue'), 4);
  assert.equal(joins(host)[4], 'continue');
  assert.equal(core.addClip('transition'), null);
  assert.equal(host.writes.length, 2);
});

test('the first clip of an empty film takes no join', () => {
  const {core, host} = coreOn(film([]));
  assert.equal(core.addClip('cut'), 0);
  assert.equal(saved(host).boxes.length, 1);
  assert.equal(model.isFresh(core.state, 0), true);
});

test('a clip moves to a place along the line in one edit', () => {
  const {core, host} = coreOn(three());
  assert.equal(core.moveTo(0, 2), true);
  assert.deepEqual(saved(host).boxes.map(box => box.id), ['b', 'c', 'a']);
  assert.equal(core.selected, 2);
  assert.equal(host.writes.length, 1);
  assert.equal(core.moveTo(2, 2), false);
  assert.equal(core.moveTo(0, 9), false);
  assert.equal(host.writes.length, 1);
});

test('delete and duplicate act on the clip named, not the one selected', () => {
  const {core, host} = coreOn(three());
  core.select(2);
  assert.equal(core.duplicateClip(0), 1);
  assert.equal(saved(host).boxes.length, 4);
  assert.equal(saved(host).boxes[1].prompt, 'Clip a.');
  assert.equal(core.deleteClip(1), true);
  assert.deepEqual(saved(host).boxes.map(box => box.id), ['a', 'b', 'c']);
  assert.equal(core.deleteClip(7), false);
});

test('a join is set by clip, and the joins the board cannot make are refused', () => {
  const {core, host} = coreOn(three());
  assert.equal(core.setJoinOf(1, 'cut'), true);
  assert.deepEqual(joins(host), ['continue', 'cut', 'cut']);
  assert.equal(core.setJoinOf(1, 'cut'), false);
  assert.equal(core.setJoinOf(0, 'cut'), false);
  assert.equal(core.setJoinOf(2, 'transition'), false);
  assert.equal(host.writes.length, 1);
});

test('a Transition and a bridged join are left alone', () => {
  const transition = coreOn(film([clip('a'), clip('b', {join: {kind: 'transition', note: ''}})]));
  assert.equal(transition.core.setJoinOf(1, 'cut'), false);
  assert.equal(transition.host.writes.length, 0);
  const bridged = coreOn(film([clip('a'), clip('b', {cut: true})], {bridges: [{before: 'b', frames: 29, seed: 7, prompt: 'Bridge.'}]}));
  assert.equal(bridged.core.setJoinOf(1, 'continue'), false);
  assert.equal(bridged.host.writes.length, 0);
});

test('plugging in writes the mention once', () => {
  const {core, host} = coreOn(three());
  assert.equal(core.plug(1, 'image3'), true);
  assert.equal(saved(host).boxes[1].prompt, 'Clip b. @image3');
  assert.equal(core.plug(1, 'image3'), false);
  assert.equal(core.plug(1, 'nonsense'), false);
  assert.equal(host.writes.length, 1);
  const empty = coreOn(film([clip('a', {prompt: ''})]));
  empty.core.plug(0, 'audio1');
  assert.equal(saved(empty.host).boxes[0].prompt, '@audio1');
});

test('unplugging removes the mention and leaves the rest of the prompt', () => {
  const prompt = text => {
    const {core, host} = coreOn(film([clip('a', {prompt: text})]));
    assert.equal(core.unplug(0, 'image3'), true);
    return saved(host).boxes[0].prompt;
  };
  assert.equal(prompt('She waits @image3.'), 'She waits.');
  assert.equal(prompt('She waits. @image3'), 'She waits.');
  assert.equal(prompt('@image3 She waits  here.'), 'She waits  here.');
  assert.equal(prompt('Like @image3 and @image4, twice @image3'), 'Like and @image4, twice');
  const {core, host} = coreOn(three());
  assert.equal(core.unplug(0, 'image3'), false);
  assert.equal(host.writes.length, 0);
});

test('a first or last frame is set where the clip has one to set', () => {
  const {core, host} = coreOn(three());
  assert.equal(core.setGuide(0, 'first', 'image2'), true);
  assert.equal(saved(host).boxes[0].first, 'image2');
  assert.equal(core.setGuide(0, 'first', 'image2'), false);
  assert.equal(core.setGuide(1, 'first', 'image2'), false, 'clip 2 continues clip 1');
  assert.equal(core.setGuide(0, 'last', 'image2'), false, 'clip 2 continues clip 1');
  assert.equal(core.setGuide(1, 'last', 'image5'), true, 'clip 3 cuts');
  assert.equal(saved(host).boxes[1].last, 'image5');
  assert.equal(core.setGuide(0, 'first', ''), true);
  assert.equal(saved(host).boxes[0].first ?? '', '');
  assert.equal(core.setGuide(0, 'middle', 'image2'), false);
});

test('remembering is switched off and to Same scene by clip', () => {
  const {core, host} = coreOn(film([clip('a'), clip('b', {cut: true, memory: 'scene'})]));
  assert.equal(core.setMemoryOf(1, 'off'), true);
  assert.equal(saved(host).boxes[1].memory, 'off');
  assert.equal(core.setMemoryOf(1, 'off'), false);
  assert.equal(core.setMemoryOf(1, 'scene'), true);
  assert.equal(saved(host).boxes[1].memory, 'scene');
  assert.equal(core.setMemoryOf(1, 'cast'), false);
});

test('pictures are added as one edit and removed only when nothing uses them', () => {
  const steps = [];
  const {core, host} = coreOn(three(), {undoStep: () => steps.push(1)});
  assert.deepEqual(core.addPictures([{file: {filename: 'one.png'}}, {file: {filename: 'two.png'}}]), ['image17', 'image18']);
  assert.equal(host.writes.length, 1);
  assert.equal(steps.length, 1);
  assert.deepEqual(saved(host).pictures.map(item => item.slot), ['image17', 'image18']);
  core.plug(0, 'image17');
  assert.equal(core.removePicture('image17'), false);
  assert.equal(core.removePicture('image18'), true);
  assert.deepEqual(saved(host).pictures.map(item => item.slot), ['image17']);
  assert.equal(core.removePicture('image99'), false);
  assert.deepEqual(core.addPictures([]), []);
});

test('generating queues one take of the clip named', async () => {
  const {core, host} = coreOn(three());
  core.setStatus({ok: true, boxes: [], message: ''});
  const outcome = await core.generate(1);
  assert.equal(outcome.queued, 1);
  assert.equal(host.queued.length, 1);
  assert.equal(host.queued[0][1], 2);
  assert.equal(core.selected, 1);
});

test('trying again rolls the seed first, unless the clip already picks a new one each time', async () => {
  const {core, host} = coreOn(three());
  core.setStatus({ok: true, boxes: [], message: ''});
  await core.generate(0, {again: true});
  assert.notEqual(saved(host).boxes[0].seed, 1);
  assert.equal(host.queued.length, 1);
  const random = coreOn(film([clip('a', {seed_mode: 'randomize'})]));
  random.core.setStatus({ok: true, boxes: [], message: ''});
  await random.core.generate(0, {again: true});
  assert.equal(random.host.queued.length, 1);
});

test('a film from a newer Studio refuses every board operation', async () => {
  const text = film([clip('a'), clip('b')], {requires: ['from-the-future-9']});
  const {core, host} = coreOn(text);
  assert.equal(core.addClip('cut'), null);
  assert.equal(core.setJoinOf(1, 'cut'), false);
  assert.equal(core.plug(0, 'image1'), false);
  assert.equal(core.setGuide(0, 'first', 'image1'), false);
  assert.equal(core.setMemoryOf(1, 'off'), false);
  assert.deepEqual(core.addPictures([{file: {filename: 'x.png'}}]), []);
  assert.equal(core.deleteClip(0), false);
  assert.equal(host.writes.length, 0);
  assert.equal(host.text, text);
});

test('a view with unfinished work keeps the board from changing another clip', () => {
  const {core, host} = coreOn(three());
  core.addGuard(() => false);
  assert.equal(core.focus(2), false);
  assert.equal(core.setJoinOf(2, 'continue'), false);
  assert.equal(core.plug(2, 'image1'), false);
  assert.equal(host.writes.length, 0);
  assert.equal(core.focus(0), true, 'the clip already selected');
});

test('useTake posts the film with the take\'s seed, then saves that seed once the take is in place', async () => {
  const posted = [];
  const takes = async (action, body) => { posted.push([action, body]); return {ok: true}; };
  const {core, host} = coreOn(film([clip('a'), clip('b', {seed: 5})]), {takes});
  const found = await core.useTake(1, {folder: 't3', created: '2026-01-01', seed: 99});
  assert.equal(found.ok, true);
  const [[action, body]] = posted;
  assert.equal(action, 'use');
  assert.deepEqual([body.box, body.bridge, body.take, body.created], ['b', false, 't3', '2026-01-01']);
  assert.equal(JSON.parse(body.timeline).boxes[1].seed, 99);
  assert.equal(JSON.parse(host.text).boxes[1].seed, 99);
  assert.equal(host.writes.length, 1);
});

test('useTake writes nothing when the server refuses, the film is read-only, or the take has no folder', async () => {
  const refused = coreOn(film([clip('a')]), {takes: async () => ({ok: false, error: 'No such take.'})});
  assert.deepEqual(await refused.core.useTake(0, {folder: 't1', seed: 3}), {ok: false, error: 'No such take.'});
  assert.deepEqual(refused.host.writes, []);
  const thrown = coreOn(film([clip('a')]), {takes: async () => { throw new Error('offline'); }});
  assert.equal((await thrown.core.useTake(0, {folder: 't1'})).error, 'Takes unavailable: offline');
  const locked = coreOn(film([clip('a')], {requires: ['from-the-future']}), {takes: async () => ({ok: true})});
  assert.equal((await locked.core.useTake(0, {folder: 't1'})).ok, false);
  assert.equal((await refused.core.useTake(0, {folder: null})).ok, false);
  assert.deepEqual(locked.host.writes, []);
});

test('a board sets every way of remembering; Cast only in a film with a Cast', () => {
  const {core, host} = coreOn(three());
  assert.deepEqual(core.memoryModes(1), ['off', 'scene', 'scene_tail', 'selected']);
  for (const mode of ['scene', 'scene_tail', 'selected', 'off']) {
    assert.equal(core.setMemoryOf(1, mode), true);
    assert.equal(saved(host).boxes[1].memory ?? 'off', mode);
  }
  assert.equal(core.setMemoryOf(1, 'off'), false);
  assert.equal(core.setMemoryOf(1, 'cast'), false);
  assert.equal(core.setMemoryOf(1, 'everything'), false);
  const cast = coreOn(film([clip('a'), clip('b')], {bible: {version: 1, entities: []}}));
  assert.deepEqual(cast.core.memoryModes(1), ['off', 'scene', 'scene_tail', 'selected', 'cast']);
  assert.equal(cast.core.setMemoryOf(1, 'cast'), true);
  assert.equal(saved(cast.host).boxes[1].memory, 'cast');
});

test('a board remembers up to three moments of earlier clips, relabels and forgets them', () => {
  const {core, host} = coreOn(three());
  core.setMemoryOf(2, 'selected');
  const writes = host.writes.length;
  assert.equal(core.addMoment(2, {box: 'c', frame: 3, label: 'itself'}), false);
  assert.equal(core.addMoment(2, {box: 'a', frame: 3, label: '  '}), false);
  assert.equal(core.addMoment(0, {box: 'a', frame: 3, label: 'no earlier clip'}), false);
  assert.equal(host.writes.length, writes);
  assert.equal(core.addMoment(2, {box: 'a', frame: 12.4, label: ' red door '}), true);
  assert.equal(core.addMoment(2, {box: 'b', frame: 9999, label: 'blue scarf'}), true);
  assert.equal(core.addMoment(2, {box: 'b', frame: -4, label: 'the lamp'}), true);
  assert.equal(core.addMoment(2, {box: 'a', frame: 1, label: 'a fourth'}), false);
  const last = core.state.boxes[1].frames - 1;
  assert.deepEqual(saved(host).boxes[2].memories, [{box: 'a', frame: 12, label: 'red door'},
    {box: 'b', frame: last, label: 'blue scarf'}, {box: 'b', frame: 0, label: 'the lamp'}]);
  assert.equal(core.setMomentLabel(2, 1, 'green scarf'), true);
  assert.equal(core.setMomentLabel(2, 1, 'green scarf'), false);
  assert.equal(core.removeMoment(2, 0), true);
  assert.equal(core.removeMoment(2, 5), false);
  assert.deepEqual(saved(host).boxes[2].memories.map(item => item.label), ['green scarf', 'the lamp']);
});

test('a board generates several takes of one clip at once, each with its own seed', async () => {
  const {core, host} = coreOn(three());
  const outcome = await core.generate(1, {count: 3});
  assert.equal(outcome.requested, 3);
  assert.equal(outcome.queued, 3);
  assert.equal(new Set(outcome.seeds).size, 3);
  assert.equal(host.queued.length, 3);
  assert.equal((await core.generate(1, {count: 99})).requested, 6);
});

test('a board deletes a saved take: first the count, then the files', async () => {
  const asked = [];
  const {core} = coreOn(three(), {takes: async (action, body) => { asked.push([action, body]); return {ok: true, count: 1, bytes: 2048}; }});
  assert.deepEqual(await core.deleteTake('t1'), {ok: true, count: 1, bytes: 2048});
  assert.deepEqual(await core.deleteTake('t1', {apply: true}), {ok: true, count: 1, bytes: 2048});
  assert.deepEqual(asked, [['delete', {scope: 'take', take: 't1', apply: false}], ['delete', {scope: 'take', take: 't1', apply: true}]]);
  assert.equal((await core.deleteTake('')).ok, false);
  const broken = coreOn(three(), {takes: async () => { throw new Error('offline'); }});
  assert.match((await broken.core.deleteTake('t1')).error, /offline/);
});

test('what is said before every clip is typed into the film', () => {
  const {core, host} = coreOn(three());
  assert.equal(core.setSharedPrompt('Film noir, rain.'), true);
  assert.equal(saved(host).prompt, 'Film noir, rain.');
  core.flushTyping();
  assert.equal(saved(host).boxes.length, 3);
});
