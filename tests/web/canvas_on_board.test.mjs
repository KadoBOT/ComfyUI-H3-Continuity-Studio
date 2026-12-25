// Canvas keeps things on the board and shows nothing until it is asked: nothing is selected when a film opens, a
// selection opens a toolbar and a composer around its card, and a bridge, a clip's other videos and the sound under
// a clip are things on the board that can be selected like a clip.
import test from 'node:test';
import assert from 'node:assert/strict';
import {canvasOn, byClass, byText, menuItems, statusOf, findAll} from './canvas_dom.mjs';
import {film, clip} from '../js/film_core_helpers.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';

const three = (extra = {}) => film([clip('a'), clip('b'), clip('c', {cut: true})], extra);
const saved = (writes) => model.parseState(writes.at(-1).text);
const words = (view) => menuItems(view).map((node) => byClass(node, 'h3cv-menu-word')[0].textContent);
const escape = (view) => view.key({key: 'Escape', target: view.root, preventDefault() {}, stopPropagation() {}});
const current = (nodes) => nodes.map((node) => node.getAttribute('aria-current'));
const wires = (view) => findAll(view.view.wires, (node) => (node.getAttribute('class') ?? '').includes('h3cv-wire-plug'))
  .map((node) => node.getAttribute('class'));
const pictures = {connected: () => ({images: [{name: 'image1', title: 'Hero', preview: '/hero.png', studio: true}],
  audios: [], videos: [], video_audios: []})};
const SONG = {slot: 'audio4', file: {filename: 'song.wav'}, title: 'Night tram theme', start: 0, source_start: 7, duration: 12,
  source_duration: 204, layer: 'music', description: 'Slow synth.', peaks: Array.from({length: 204}, (_, at) => (at % 10) / 10)};
const exact = (id, extra = {}) => clip(id, {exact: true, cut: id !== 'a', ...extra});

test('a film opens with nothing selected: no card is marked and nothing is open around one', () => {
  const {view, core, writes} = canvasOn(three());
  assert.equal(view.panel.root.hidden, true);
  assert.deepEqual(current(byClass(view.root, 'h3cv-clip')), [null, null, null]);
  assert.deepEqual(current(byClass(view.segments, 'h3cv-segment')), [null, null, null]);
  assert.equal(view.view.slot.hidden, true);
  assert.equal(view.view.hint.hidden, false);
  byClass(view.root, 'h3cv-clip')[1].click();
  assert.equal(view.panel.root.hidden, false);
  assert.equal(view.panel.title.textContent, 'Clip 2');
  assert.deepEqual(current(byClass(view.root, 'h3cv-clip')), [null, 'true', null]);
  assert.equal(view.view.hint.hidden, true);
  assert.equal(core.selected, 1);
  escape(view);
  assert.equal(view.panel.root.hidden, true);
  assert.deepEqual(current(byClass(view.root, 'h3cv-clip')), [null, null, null]);
  assert.equal(view.root.hidden, false, 'the first Escape lets go of the selection');
  byClass(view.root, 'h3cv-clip')[0].click();
  view.view.on.onBackground();
  assert.equal(view.panel.root.hidden, true);
  escape(view);
  assert.equal(view.root.hidden, true, 'with nothing selected Escape leaves Canvas');
  assert.deepEqual(writes, []);
});

test('the toolbar sits above the selected card and the composer below it, and both follow the board', () => {
  const {view} = canvasOn(three());
  byClass(view.root, 'h3cv-clip')[1].click();
  const rect = view.view.rectOf({kind: 'clip', id: 'b'});
  const top = (node) => Number.parseFloat(node.style.top), left = (node) => Number.parseFloat(node.style.left);
  assert.equal(top(view.panel.tools) < rect.top, true);
  assert.equal(top(view.panel.composer) >= rect.bottom, true);
  assert.equal(Math.abs(left(view.panel.composer) - rect.left) <= 1, true);
  const before = left(view.panel.composer);
  view.view.view = {...view.view.view, x: view.view.view.x - 40};
  view.view.apply();
  assert.equal(before - left(view.panel.composer), 40);
});

test('wires are faint until a clip or a card is selected; then its own are lit', () => {
  const text = film([clip('a', {prompt: 'She waits. @image1'}), clip('b', {prompt: 'She turns. @image1', cut: true})]);
  const {view} = canvasOn(text, {services: pictures});
  assert.deepEqual(wires(view), ['h3cv-wire-plug', 'h3cv-wire-plug']);
  byClass(view.root, 'h3cv-clip')[0].click();
  assert.deepEqual(wires(view), ['h3cv-wire-plug h3cv-wire-lit', 'h3cv-wire-plug h3cv-wire-dim']);
  byClass(view.root, 'h3cv-card')[0].click();
  assert.deepEqual(wires(view), ['h3cv-wire-plug h3cv-wire-lit', 'h3cv-wire-plug h3cv-wire-lit']);
});

test('the clips a clip remembers are marked only while that clip is selected', () => {
  const {view} = canvasOn(film([clip('a'), clip('b', {cut: true}), clip('c', {cut: true, memory: 'scene'})]));
  assert.equal(byClass(view.root, 'h3cv-remembered').length, 0);
  byClass(view.root, 'h3cv-clip')[2].click();
  const marked = byClass(view.root, 'h3cv-remembered');
  assert.equal(marked.length > 0, true);
  assert.equal(byClass(marked[0], 'h3cv-remembered-mark')[0].textContent, 'Remembered');
  byClass(view.root, 'h3cv-clip')[0].click();
  assert.equal(byClass(view.root, 'h3cv-remembered').length, 0);
});

test('the composer shows the words and three chips; the rest waits behind More', () => {
  const {view, writes} = canvasOn(three());
  byClass(view.root, 'h3cv-clip')[1].click();
  const panel = view.panel;
  assert.equal(panel.moreBox.hidden, true);
  assert.equal(panel.moreButton.getAttribute('aria-expanded'), 'false');
  assert.deepEqual(panel.memoryMode.options.map((item) => item.textContent).slice(0, 2), ['nothing', 'the scene']);
  panel.memoryMode.value = 'scene';
  panel.memoryMode.fire('change');
  assert.equal(saved(writes).boxes[1].memory, 'scene');
  panel.moreButton.click();
  assert.equal(panel.moreBox.hidden, false);
  assert.equal(panel.moreButton.getAttribute('aria-expanded'), 'true');
  for (const inside of [panel.seed, panel.join, panel.first, panel.fix, panel.plugs]) assert.equal(panel.moreBox.contains(inside), true);
  for (const outside of [panel.prompt, panel.length, panel.memoryMode, panel.takeCount, panel.generate]) assert.equal(panel.moreBox.contains(outside), false);
  byClass(view.root, 'h3cv-clip')[2].click();
  assert.equal(panel.moreBox.hidden, true, 'another selection starts closed');
});

test('what is plugged into a clip shows as small pictures in the composer; one offers its card or to unplug', () => {
  const text = film([clip('a', {prompt: 'She waits. @image1'}), clip('b')], {pictures: [{slot: 'image1', file: 'a.png'}]});
  const {view, writes} = canvasOn(text, {services: pictures});
  byClass(view.root, 'h3cv-clip')[0].click();
  const [ref] = byClass(view.panel.refs, 'h3cv-ref');
  assert.equal(ref.getAttribute('aria-label'), 'Hero · Reference');
  ref.click();
  assert.deepEqual(words(view), ['Show Hero', 'Unplug']);
  menuItems(view)[1].click();
  assert.equal(saved(writes).boxes[0].prompt, 'She waits.');
  assert.equal(byClass(view.panel.refs, 'h3cv-ref').length, 0);
  view.panel.plugButton.click();
  assert.deepEqual(words(view), ['Hero']);
  menuItems(view)[0].click();
  assert.equal(saved(writes).boxes[0].prompt, 'She waits. @image1');
  byClass(view.panel.refs, 'h3cv-ref')[0].click();
  menuItems(view)[0].click();
  assert.equal(view.panel.title.textContent, 'Hero');
});

test('the take plays in the selected clip’s card, and Watch big plays it large', () => {
  const {view, core} = canvasOn(three());
  core.setStatus(statusOf(core, [['done', 'a.mp4']]));
  view.refresh();
  assert.equal(view.view.slot.hidden, true);
  byClass(view.root, 'h3cv-clip')[0].click();
  assert.equal(view.view.slot.hidden, false);
  assert.equal(view.view.slot.contains(view.panel.video), true);
  assert.equal(view.panel.video.src, '/view?filename=a.mp4');
  assert.equal(view.panel.watch.hidden, false);
  view.panel.watch.click();
  assert.equal(view.filmPlayer.open, true);
  assert.deepEqual([view.filmVideo.src, view.filmVideo.loop, view.filmNote.textContent], ['/view?filename=a.mp4', true, 'Clip 1']);
  view.filmPlayer.close();
  byClass(view.root, 'h3cv-clip')[1].click();
  assert.equal(view.view.slot.hidden, true, 'a clip with no take keeps its own picture');
  assert.equal(view.panel.watch.hidden, true);
  escape(view);
  assert.equal(view.view.slot.hidden, true);
  assert.equal(view.panel.playerHome.contains(view.panel.video), true);
});

test('a bridge is a card on the line: selecting it opens its words, and the film bar shows it between its clips', () => {
  const text = film([clip('a'), clip('b', {cut: true})], {bridges: [{before: 'b', frames: 29, seed: 7, prompt: 'Swing round.'}]});
  const {view, core, writes} = canvasOn(text);
  core.setStatus({...statusOf(core, [['done', 'a.mp4'], ['done', 'b.mp4']]),
    bridges: [{box: 'b', status: 'done', video: {file: {filename: 'bridge.mp4'}, frames: 29}}]});
  view.refresh();
  const [card] = byClass(view.root, 'h3cv-bridge');
  assert.match(card.getAttribute('aria-label'), /^Bridge from clip 1 into clip 2, 1\.2 seconds, Done$/);
  assert.deepEqual(byClass(view.root, 'h3cv-join').map((node) => node.textContent), ['Cut']);
  assert.deepEqual(byClass(view.segments, 'h3cv-segment').map((node) => node.classList.contains('h3cv-segment-bridge')), [false, true, false]);
  card.click();
  assert.equal(view.panel.title.textContent, 'Bridge into clip 2');
  assert.deepEqual(current(byClass(view.root, 'h3cv-bridge')), ['true']);
  assert.deepEqual(current(byClass(view.root, 'h3cv-clip')), [null, null]);
  assert.equal(view.panel.bridge.prompt.value, 'Swing round.');
  assert.equal(view.view.slot.contains(view.panel.bridge.video), true);
  assert.equal(view.panel.bridge.remove.hidden, false);
  view.panel.watch.click();
  assert.equal(view.filmVideo.src, '/view?filename=bridge.mp4');
  view.filmPlayer.close();
  byClass(view.segments, 'h3cv-segment')[0].click();
  assert.equal(view.panel.title.textContent, 'Clip 1');
  byClass(view.segments, 'h3cv-segment')[1].click();
  assert.equal(view.panel.title.textContent, 'Bridge into clip 2');
  view.panel.bridge.remove.click();
  assert.deepEqual(saved(writes).bridges ?? [], []);
  assert.equal(byClass(view.root, 'h3cv-bridge').length, 0);
  assert.equal(view.panel.root.hidden, true);
});

test('each clip carries the piece of the song it hears; selecting a piece shows the recording', () => {
  const {view, host, writes} = canvasOn(film([exact('a'), exact('b'), exact('c')], {audio_clips: [SONG]}));
  const chunks = () => byClass(view.root, 'h3cv-chunk');
  assert.deepEqual(chunks().map((node) => node.getAttribute('aria-label')), [
    'Night tram theme: clip 1 hears 0:07–0:11', 'Night tram theme: clip 2 hears 0:11–0:15', 'Night tram theme: clip 3 hears 0:15–0:19']);
  assert.deepEqual(byClass(view.root, 'h3cv-card').map((node) => node.getAttribute('aria-label')), ['Night tram theme, Music · 3:24, heard under 3 clips']);
  chunks()[1].click();
  assert.equal(view.panel.title.textContent, 'Night tram theme');
  assert.equal(view.panel.cardKind.textContent, 'Music · 3:24 · a piece under every clip');
  assert.deepEqual([view.panel.sound.root.hidden, view.panel.cardBody.hidden, view.panel.clipBody.hidden], [false, true, true]);
  assert.deepEqual(current(chunks()), ['true', 'true', 'true']);
  assert.equal(view.panel.sound.audio.src, '/view?filename=song.wav');
  assert.equal(view.panel.sound.words.textContent, 'Slow synth.');
  const heard = byClass(view.panel.sound.hears, 'h3cv-clipchip');
  assert.deepEqual(heard.map((node) => node.textContent), ['Clip 1 · 0:07–0:11', 'Clip 2 · 0:11–0:15', 'Clip 3 · 0:15–0:19']);
  heard[2].click();
  assert.equal(view.panel.title.textContent, 'Clip 3');
  const [piece] = byClass(view.panel.refs, 'h3cv-ref-sound');
  assert.equal(piece.textContent, '0:15–0:19');
  piece.click();
  assert.equal(view.panel.title.textContent, 'Night tram theme');
  view.panel.classic.click();
  assert.deepEqual(host.calls, [['switch', 'classic', 'timeline']]);
  assert.deepEqual(writes, [], 'looking at a sound changes nothing');
});

test('a sound in time is not offered as something to plug in, and dropping its card on a clip does nothing', async () => {
  const {view, writes} = canvasOn(film([exact('a'), exact('b')], {audio_clips: [SONG]}));
  byClass(view.root, 'h3cv-clip')[0].click();
  view.panel.plugButton.click();
  assert.deepEqual(words(view), []);
  view.view.menu.close();
  assert.equal(await view.panel.plug(1, view.board.cards[0]), false);
  assert.deepEqual(writes, []);
});

test('a clip with videos under it opens its composer beside it, so the videos stay in view', () => {
  const {view, core} = canvasOn(three());
  byClass(view.root, 'h3cv-clip')[1].click();
  view.panel.videos.add.click();
  byClass(view.root, 'h3cv-clip')[1].click();
  assert.equal(core.pickedLayer(), null);
  const rect = view.view.rectOf({kind: 'clip', id: 'b'}), composer = view.panel.composer;
  assert.equal(Number.parseFloat(composer.style.left) >= rect.right, true);
  assert.equal(byText(view.root, 'Switches at 2.1 s · quick fade').length, 1);
});

test('the board makes room for what opens and goes back when the selection is let go; a board the user moved stays', () => {
  const {view} = canvasOn(three());
  const board = view.view, before = {...board.view}, stage = board.stageSize();
  byClass(view.root, 'h3cv-clip')[1].click();
  const rect = board.rectOf({kind: 'clip', id: 'b'});
  assert.notDeepEqual(board.view, before, 'the fake stage is too low for a clip and its composer where the film opens');
  assert.equal(rect.top >= 56 && (rect.bottom + view.panel.fullHeight() + 18 <= stage.height || rect.top === 56), true);
  byClass(view.root, 'h3cv-clip')[2].click();
  escape(view);
  assert.deepEqual(board.view, before);
  byClass(view.root, 'h3cv-clip')[1].click();
  board.view = {...board.view, x: board.view.x - 120};
  board.apply();
  const moved = {...board.view};
  escape(view);
  assert.deepEqual(board.view, moved);
});

test('a bridge keeps showing what was made while the film is checked again after an edit', () => {
  const text = film([clip('a'), clip('b', {cut: true})], {bridges: [{before: 'b', frames: 29, seed: 7, prompt: 'Swing round.'}]});
  const {view, core} = canvasOn(text);
  core.setStatus({...statusOf(core, [['done', 'a.mp4'], ['done', 'b.mp4']]),
    bridges: [{box: 'b', status: 'done', video: {file: {filename: 'bridge.mp4'}, frames: 29}}]});
  view.refresh();
  byClass(view.root, 'h3cv-bridge')[0].click();
  // An edit leaves the status stale until the host checks the film again.
  core.stale = true;
  view.refresh();
  assert.equal(view.board.bridges[0].state, 'done');
  assert.equal(view.view.slot.contains(view.panel.bridge.video), true);
  assert.equal(view.panel.bridge.generate.disabled, true, 'it is generated again only once the film is checked');
});

test('a phone row names the piece of the song its clip hears', () => {
  const {view} = canvasOn(film([exact('a'), exact('b')], {audio_clips: [SONG]}), {phone: true});
  assert.deepEqual(byClass(view.view.list, 'h3cv-chip').map((node) => node.textContent), ['Night tram theme · 0:07–0:11', 'Night tram theme · 0:11–0:15']);
});

test('with nothing selected Canvas asks for no takes and fetches no video; a take that lands then asks nothing', async () => {
  const asked = [];
  const takes = async (action, body) => { asked.push(body.box); return {ok: true, box: {in_use: {created: '2026-01-02', seed: 9}, takes: []}}; };
  const {view, core, filmHost} = canvasOn(three(), {services: {takes}});
  core.setStatus(statusOf(core, [['done', 'a.mp4']]));
  view.refresh();
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.deepEqual(asked, []);
  assert.equal(view.panel.video.src ?? '', '');
  view.nextButton.click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(filmHost.queued.length, 1);
  core.setStatus(statusOf(core, [['done', 'a.mp4'], ['done', 'b.mp4']]));
  view.refresh();
  assert.equal(view.panel.root.hidden, true);
  byClass(view.root, 'h3cv-clip')[1].click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.deepEqual(asked, ['b']);
  assert.equal(view.panel.video.src, '/view?filename=b.mp4');
  assert.equal(view.panel.decideBox.hidden, true, 'the take landed while nothing was selected');
  escape(view);
  assert.equal(view.panel.video.dataset.src, '');
});

test('the outline under a clip is the recording as the browser decoded it, when the host has it', async () => {
  const {boardOf} = await import('../../web/h3c_canvas_board.mjs');
  const state = model.parseState(film([exact('a'), exact('b')], {audio_clips: [{...SONG, peaks: undefined}]}));
  const quiet = boardOf({state, viewUrl: (file) => `/view?filename=${file.filename}`});
  assert.deepEqual(quiet.clips[0].sounds[0].wave, []);
  const peaks = Float32Array.from({length: 20400}, (_, at) => (at < 900 ? 0.5 : 1));
  const asked = [];
  const board = boardOf({state, viewUrl: (file) => `/view?filename=${file.filename}`, soundOf: (url) => { asked.push(url); return {peaks, duration: 204}; }});
  assert.deepEqual(asked, ['/view?filename=song.wav']);
  const wave = board.clips[0].sounds[0].wave;
  assert.equal(wave.length > 8, true);
  assert.deepEqual([wave[0], wave.at(-1)], [0.5, 1], 'the piece from 0:07 starts quiet and ends loud');
});

test('the section picker names the section, counts what is written and lists every section by group', () => {
  const {view} = canvasOn(three());
  const chosen = [];
  const sections = [
    {key: 'summary', title: 'Summary', group: 'clip', written: true, selected: false},
    {key: 'integrated_multimodal_description', title: 'Shots', group: 'shots', written: true, selected: false},
    {key: 'detail_acting', title: 'Acting', group: 'shots', written: false, selected: true},
    {key: 'overall_soundscape', title: 'Soundscape', group: 'sound', written: false, selected: false}];
  const node = view.panel.sectionPicker(sections, (key) => chosen.push(key));
  const pick = byClass(node, 'h3cv-section-pick')[0];
  assert.match(pick.textContent, /Section\s*Acting/);
  assert.equal(pick.getAttribute('aria-haspopup'), 'menu');
  assert.equal(byClass(node, 'h3cv-section-count')[0].textContent, '2 of 4 written');
  pick.click();
  assert.deepEqual(byClass(view.view.menu.root, 'h3cv-menu-title').map((title) => title.textContent), ['The clip', 'Its shots', 'Its sound']);
  assert.deepEqual(words(view), ['Summary', 'Shots', 'Acting', 'Soundscape']);
  assert.deepEqual(menuItems(view).map((item) => item.getAttribute('aria-checked')), ['false', 'false', 'true', 'false']);
  assert.deepEqual(menuItems(view).map((item) => item.getAttribute('aria-label')), ['Summary, written', 'Shots, written', 'Acting, empty', 'Soundscape, empty']);
  assert.deepEqual(menuItems(view).map((item) => /h3cv-menu-written/.test(item.className)), [true, true, false, false]);
  menuItems(view)[0].click();
  assert.deepEqual(chosen, ['summary']);
});
