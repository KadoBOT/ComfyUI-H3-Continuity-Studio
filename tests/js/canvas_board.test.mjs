import test from 'node:test';
import assert from 'node:assert/strict';
import * as model from '../../web/h3c_timeline_model.mjs';
import {boardOf, clipState, clipTags, cardKey, CLIP, CARD, BRIDGE, JOIN_WORDS, bridgeBlockText, canvasWords, clock} from '../../web/h3c_canvas_board.mjs';
import {film, clip} from './film_core_helpers.mjs';
import {FILMS} from '../web/film_fixtures.mjs';

const stateOf = text => model.parseState(text);
const fixture = name => stateOf(FILMS.find(item => item.name === name).text);
const NONE = {images: [], audios: [], videos: [], video_audios: []};
const board = (state, extra = {}) => boardOf({state, connected: NONE, viewUrl: file => `/view/${file.filename}`, ...extra});

test('a plain film is a line of clip cards with a join between them', () => {
  const drawn = board(fixture('plain'));
  const lengths = [0, 1].map(index => model.visibleFrames(fixture('plain'), index));
  assert.equal(drawn.notice, null);
  assert.deepEqual(drawn.clips.map(item => [item.id, item.number, item.prompt, item.seconds, item.state]),
    [['a', 1, 'Clip a.', model.seconds(lengths[0]), 'ready'], ['b', 2, 'Clip b.', model.seconds(lengths[1]), 'ready']]);
  assert.equal(drawn.clips[1].x - drawn.clips[0].x, CLIP.w + CLIP.gap);
  assert.equal(drawn.clips[0].y, drawn.clips[1].y);
  assert.deepEqual(drawn.joins.map(item => [item.id, item.kind, item.label, item.editable]), [['b', 'continue', 'Extend', true]]);
  assert.ok(drawn.joins[0].x > drawn.clips[0].x + CLIP.w && drawn.joins[0].x < drawn.clips[1].x);
  assert.deepEqual(drawn.segments.map(item => [item.number, item.start, item.frames]), [[1, 0, lengths[0]], [2, lengths[0], lengths[1]]]);
  assert.equal(drawn.total.frames, model.totalFrames(fixture('plain')));
  assert.equal(drawn.end.x > drawn.clips[1].x + CLIP.w, true);
});

test('the joins carry the board words', () => {
  const drawn = board(fixture('cut and new scene'));
  assert.deepEqual(drawn.joins.map(item => item.label), [JOIN_WORDS.cut, JOIN_WORDS.new_scene]);
  assert.equal(drawn.clips[0].join, null);
});

test('a transition and a bridged join are labelled as what they are', () => {
  const transition = board(fixture('transition')).joins[0];
  assert.deepEqual([transition.kind, transition.label, transition.editable], ['transition', 'Transition', true]);
  const bridged = board(fixture('bridge')).joins[0];
  assert.deepEqual([bridged.kind, bridged.label, bridged.editable, bridged.bridge.mode], ['cut', 'Cut + bridge', true, 'insert']);
});

test('a read-only film has no editable join', () => {
  assert.equal(board(fixture('plain'), {readOnly: true}).joins[0].editable, false);
});

test('a film with extra video lanes is a notice and nothing else', () => {
  const drawn = board(fixture('lanes'));
  assert.equal(drawn.notice.kind, 'lanes');
  assert.match(drawn.notice.text, /Classic/);
  assert.deepEqual([drawn.clips, drawn.joins, drawn.cards, drawn.wires, drawn.rows], [[], [], [], [], []]);
});

test('a clip state follows its prompt, its take and what is generating', () => {
  const box = {prompt: 'A street.'};
  assert.equal(clipState({prompt: '  '}, null), 'empty');
  assert.equal(clipState(box, null), 'ready');
  assert.equal(clipState(box, {status: 'pending'}), 'ready');
  assert.equal(clipState(box, {status: 'missing'}), 'ready');
  assert.equal(clipState(box, {status: 'done'}), 'done');
  assert.equal(clipState(box, {status: 'outdated'}), 'outdated');
  assert.equal(clipState(box, {status: 'done'}, {generating: true}), 'generating');
  assert.equal(clipState({prompt: '', imported: true}, null), 'done');
});

test('the board shows each clip state, its picture and which clip is generating', () => {
  const state = stateOf(film([clip('a'), clip('b'), clip('c', {prompt: ''}), clip('d')]));
  const status = {a: {status: 'done', thumb: {filename: 'a.jpg'}}, b: {status: 'outdated'}};
  const drawn = board(state, {statusOf: box => status[box.id], generating: 4});
  assert.deepEqual(drawn.clips.map(item => item.state), ['done', 'outdated', 'empty', 'generating']);
  assert.deepEqual(drawn.clips.map(item => item.stateLabel), ['Done', 'Out of date', 'Not written yet', 'Generating…']);
  assert.equal(drawn.clips[0].thumb, '/view/a.jpg');
  assert.equal(drawn.clips[1].thumb, null);
  assert.deepEqual(drawn.segments.map(item => item.state), ['done', 'outdated', 'empty', 'generating']);
});

test('a long prompt is cut short on the card', () => {
  const drawn = board(stateOf(film([clip('a', {prompt: `${'word '.repeat(80)}`})])));
  assert.equal(drawn.clips[0].prompt.length, 160);
  assert.equal(drawn.clips[0].prompt.endsWith('…'), true);
});

test('what Classic made that the board cannot draw is named on the clip', () => {
  const tag = (name, index = 0) => clipTags(fixture(name), index)[0];
  assert.deepEqual(clipTags(fixture('plain'), 0), []);
  assert.deepEqual(tag('several videos', 1), {text: '2 videos', what: 'switches between several videos of the same moment', classic: false});
  assert.equal(tag('range fix').what, 'a fix to part of it');
  assert.equal(tag('trim').what, 'a trim');
  assert.equal(tag('imported', 1).what, 'an imported video');
  const mixed = stateOf(film([clip('a', {freeze: {source_take: 't1', source_frame: 3, frames: 24}, scene_map: {on: true}, flf_refmods: true})]));
  assert.equal(clipTags(mixed, 0)[0].what, 'a freeze, a scene map, converted first and last frames');
  assert.equal(board(fixture('imported')).clips[1].stateLabel, 'Imported video');
  assert.equal(board(fixture('several videos')).clips[1].tags.length, 1);
});

const CAST = {next: 3, entities: [
  {id: 'e1', kind: 'character', name: 'Mara', pictures: ['image2'], description: '', looks: []},
  {id: 'e2', kind: 'place', name: 'Morning room', pictures: [], description: '', looks: []}]};
const WIRED = {images: [
  {name: 'image1', title: 'Yard', preview: '/p/1'}, {name: 'image2', title: 'Mara face', preview: '/p/2'},
  {name: 'image17', title: 'Sketch', preview: '/p/17', studio: true}, {name: 'image30', title: 'A RefMod', refmod: true}],
audios: [{name: 'audio1', title: 'Rain on glass'}, {name: 'audio4', title: 'Lane clip'}], videos: [], video_audios: []};

function castFilm() {
  return stateOf(film([
    clip('a', {prompt: 'She waits. @image1 @audio1', schedule: {entities: ['e1'], place: 'e2'}}),
    clip('b', {prompt: 'She turns.', cut: true, first: 'image17', schedule: {entities: ['e1'], place: null}}),
    clip('c', {prompt: 'Later.', cut: true, last: 'image1'})], {bible: CAST}));
}

test('characters, pictures and wired sounds are cards, plugged in as the film says', () => {
  const drawn = board(castFilm(), {connected: WIRED});
  const card = key => drawn.cards.find(item => item.key === key);
  assert.deepEqual(drawn.cards.map(item => item.key).sort(),
    ['entity:e1', 'entity:e2', 'picture:image1', 'picture:image17', 'sound:audio1']);
  assert.deepEqual([card('entity:e1').title, card('entity:e1').subtitle, card('entity:e1').preview], ['Mara', 'Character', '/p/2']);
  assert.equal(card('entity:e2').subtitle, 'Place');
  assert.deepEqual(card('entity:e1').clips, ['a', 'b']);
  assert.deepEqual(card('picture:image1').clips, ['a', 'c']);
  assert.equal(card('picture:image17').removable, true);
  assert.equal(card('picture:image1').removable, false);
  assert.deepEqual(drawn.wires.map(wire => wire.key).sort(), [
    'entity:e1>a:character', 'entity:e1>b:character', 'entity:e2>a:place', 'picture:image17>b:first',
    'picture:image1>a:picture', 'picture:image1>c:last', 'sound:audio1>a:sound']);
  assert.equal(cardKey('picture', 'image1'), 'picture:image1');
});

test('a picture that belongs to a character and plugs into nothing is not a card of its own', () => {
  const drawn = board(castFilm(), {connected: WIRED});
  assert.equal(drawn.cards.some(item => item.key === 'picture:image2'), false);
});

// The Cast writes a character's picture into the prompt of every clip the character is in ("appearance reference:
// @image2"). That mention is the character, not a second thing plugged in.
test('a character picture named in a clip the character is in is the character, not a second card', () => {
  const state = castFilm();
  state.boxes[0].prompt = '<Subject 1> is Mara; appearance reference: @image2. She waits. @image1';
  state.boxes[1].prompt = '<Subject 1> is Mara; appearance reference: @image2. She turns.';
  const drawn = board(state, {connected: WIRED});
  assert.equal(drawn.cards.some(item => item.key === 'picture:image2'), false);
  assert.deepEqual(drawn.cards.find(item => item.key === 'entity:e1').clips, ['a', 'b']);
  assert.deepEqual(drawn.rows[0].chips.map(chip => chip.key), ['entity:e1', 'entity:e2', 'picture:image1']);
});

test('a character picture used in a clip the character is not in, or as a first frame, is still a picture card', () => {
  const state = castFilm();
  state.boxes[2].prompt = 'Later. A portrait on the wall, @image2.';
  state.boxes[1].first = 'image2';
  const drawn = board(state, {connected: WIRED});
  assert.deepEqual(drawn.cards.find(item => item.key === 'picture:image2').links.map(link => [link.box, link.role]),
    [['b', 'first'], ['c', 'picture']]);
});

test('plugged cards sit above the line without overlapping, and the rest below it', () => {
  const state = castFilm();
  state.bible.entities.push({id: 'e3', kind: 'prop', name: 'Lamp', pictures: [], description: '', looks: []});
  const drawn = board(state, {connected: WIRED});
  const above = drawn.cards.filter(item => item.clips.length), below = drawn.cards.filter(item => !item.clips.length);
  assert.deepEqual(below.map(item => item.key), ['entity:e3']);
  for (const item of above) assert.equal(item.y + item.h < drawn.clips[0].y, true, item.key);
  for (const item of below) assert.equal(item.y > drawn.clips[0].y + CLIP.h, true, item.key);
  const sorted = [...above].sort((a, b) => a.x - b.x);
  for (let at = 1; at < sorted.length; at += 1) assert.equal(sorted[at].x >= sorted[at - 1].x + CARD.w, true);
  assert.equal(sorted[0].x, drawn.clips[0].x);
  assert.equal(drawn.size.width >= Math.max(...drawn.cards.map(item => item.x + item.w)), true);
});

test('a card the user placed stays where it was put', () => {
  const drawn = board(castFilm(), {connected: WIRED, positions: {'entity:e1': {x: 700, y: 12}, 'entity:gone': {x: 1, y: 1}}});
  const mara = drawn.cards.find(item => item.key === 'entity:e1');
  assert.deepEqual([mara.x, mara.y, mara.placed], [700, 12, true]);
  assert.equal(drawn.cards.find(item => item.key === 'sound:audio1').placed, false);
  const wire = drawn.wires.find(item => item.key === 'entity:e1>a:character');
  assert.equal(wire.x1, 700 + CARD.w / 2);
});

test('what a clip remembers is a wire from the earlier clip', () => {
  const state = stateOf(film([clip('a'), clip('b', {cut: true}), clip('c', {cut: true, memory: 'scene'})]));
  const drawn = board(state);
  assert.equal(drawn.memory.length > 0, true);
  for (const wire of drawn.memory) {
    assert.equal(wire.to, 'c');
    assert.match(wire.label, /^Remembers clip \d$/);
  }
  assert.deepEqual(board(fixture('plain')).memory, []);
});

test('sound placed in time is flagged for the film bar', () => {
  assert.equal(board(fixture('plain')).soundtrack, false);
  const withMusic = stateOf(film([clip('a')], {audio_clips: [{slot: 'audio4', file: {filename: 'm.wav'}, start: 0, frames: 96}]}));
  assert.equal(board(withMusic).soundtrack, true);
});

test('a phone row is the same clip with its join and what is plugged in as chips', () => {
  const drawn = board(castFilm(), {connected: WIRED});
  assert.deepEqual(drawn.rows.map(row => [row.id, row.number, row.state, row.join?.label ?? null]),
    [['a', 1, 'ready', null], ['b', 2, 'ready', 'Cut'], ['c', 3, 'ready', 'Cut']]);
  assert.deepEqual(drawn.rows[0].chips.map(chip => [chip.title, chip.role]).sort(),
    [['Mara', 'character'], ['Morning room', 'place'], ['Rain on glass', 'sound'], ['Yard', 'picture']]);
  assert.deepEqual(drawn.rows[1].chips.map(chip => chip.role).sort(), ['character', 'first']);
});

test('every film fixture draws, and an empty film draws nothing but the end cap', () => {
  for (const item of FILMS) {
    const state = stateOf(item.text), drawn = board(state);
    assert.equal(item.has(state), true, item.name);
    assert.equal(drawn.notice ? 0 : state.boxes.length, drawn.clips.length, item.name);
    assert.equal(drawn.rows.length, drawn.clips.length, item.name);
  }
  const empty = board(stateOf(film([])));
  assert.deepEqual([empty.clips.length, empty.total.frames, empty.total.seconds], [0, 0, '0.0']);
  assert.equal(boardOf().clips.length, 0);
});

const STRUCTURED = ['subject_definitions:', '<Subject 1> is Mara, in a yellow raincoat; appearance reference: @image2',
  '<Subject 2> is the morning room; environment reference: @image1', '', 'summary:',
  '[reference generation] <Subject 1> crosses <Subject 2> and opens the window.', '', 'detailed_description:',
  '[Shot 1] Wide shot. Action: she walks.'].join('\n');

test('a card says what happens: the story beat, else the summary of a structured prompt with its names, else the prompt', () => {
  const state = castFilm();
  state.boxes[0].prompt = STRUCTURED;
  state.boxes[0].cast = {'<Subject 1>': 'e1', '<Subject 2>': 'e2'};
  state.boxes[1].beat = 'She turns to the door.';
  const drawn = board(state, {connected: WIRED});
  assert.deepEqual(drawn.clips.map(item => item.prompt),
    ['Mara crosses Morning room and opens the window.', 'She turns to the door.', 'Later.']);
  assert.equal(drawn.rows[0].prompt, 'Mara crosses Morning room and opens the window.');
});

test('a clip that is out of date carries the reason the server gave', () => {
  const state = fixture('plain');
  const status = {a: {status: 'outdated', reason: 'The prompt changed.'}, b: {status: 'done', reason: 'ignored'}};
  const drawn = board(state, {statusOf: box => status[box.id]});
  assert.deepEqual(drawn.clips.map(item => item.reason), ['The prompt changed.', '']);
});

test('a wired video is a card, plugged into the clips that name it', () => {
  const state = stateOf(film([clip('a', {prompt: 'Follow @video1.'}), clip('b', {prompt: 'Then @video_audio1.', cut: true})]));
  const drawn = board(state, {connected: {images: [], audios: [], videos: [{name: 'video1', title: 'Dance take'}],
    video_audios: [{name: 'video_audio1', title: 'Interview'}]}});
  assert.deepEqual(drawn.cards.map(item => [item.key, item.kind, item.title, item.subtitle, item.clips, item.removable]), [
    ['video:video1', 'video', 'Dance take', 'Video', ['a'], false],
    ['video:video_audio1', 'video', 'Interview', 'Video with sound', ['b'], false]]);
  assert.deepEqual(drawn.wires.map(wire => wire.key), ['video:video1>a:video', 'video:video_audio1>b:video']);
});

test('a join says which joins it can become, and what its bridge is doing', () => {
  const state = stateOf(film([clip('a'), clip('b'), clip('c', {cut: true}), clip('d', {join: {kind: 'transition', note: ''}})],
    {bible: {version: 1, entities: [], next: 1}, bridges: [{before: 'c', frames: 29, seed: 5, prompt: 'Swing round.'}]}));
  const status = {c: {status: 'done', video: {file: {filename: 'bridge.mp4'}, frames: 29}}};
  const drawn = board(state, {bridgeOf: id => status[id], bridgeBlock: () => 'Generate clip 1 first.'});
  assert.deepEqual(drawn.joins.map(join => [join.kind, join.label, join.choices, join.editable]), [
    ['continue', 'Extend', ['continue', 'cut', 'new_scene', 'transition'], true],
    ['cut', 'Cut + bridge', ['cut', 'new_scene'], true],
    ['transition', 'Transition', ['continue', 'cut', 'new_scene', 'transition'], true]]);
  assert.deepEqual(drawn.joins[1].bridge, {key: 'bridge:c', mode: 'insert', frames: 29, state: 'done',
    text: 'Generated, 29 frames.', file: {filename: 'bridge.mp4'}});
  assert.equal(drawn.joins[0].bridge, null);
  assert.equal(drawn.joins[0].bridgeBlock, 'A bridge goes into a Cut or a New scene.');
  assert.equal(drawn.joins[1].bridgeBlock, '');
  const locked = board(state, {readOnly: true});
  assert.deepEqual(locked.joins.map(join => [join.choices, join.editable]), [[[], false], [[], false], [[], false]]);
  const plain = board(stateOf(film([clip('a'), clip('b')])));
  assert.deepEqual(plain.joins[0].choices, ['continue', 'cut', 'new_scene']);
  const cut = board(stateOf(film([clip('a'), clip('b', {cut: true})])), {bridgeBlock: index => `Generate clip ${index} first.`});
  assert.equal(cut.joins[0].bridgeBlock, 'Generate clip 1 first.');
});

test('a bridge that is not generated yet, waits, or has a problem says so in Canvas words', () => {
  const state = stateOf(film([clip('a'), clip('b', {cut: true})], {bridges: [{before: 'b', frames: 12, seed: 5, prompt: 'Swing.'}]}));
  const say = item => board(state, {bridgeOf: () => item}).joins[0].bridge;
  assert.deepEqual([say({status: 'pending'}).state, say({status: 'pending'}).text], ['ready', 'Not generated yet. Until then the join plays as a cut.']);
  assert.deepEqual([say({status: 'waiting', note: 'render box 1 first'}).state, say({status: 'waiting', note: 'render box 1 first'}).text],
    ['waiting', 'Generate clip 1 first.']);
  assert.equal(say({status: 'problem', note: 'the bridge before box 2 has no prompt'}).state, 'problem');
  assert.equal(say(undefined).state, 'ready');
  const replaced = stateOf(film([clip('a'), clip('b', {cut: true})], {bridges: [{before: 'b', mode: 'replace', left: 14, right: 15, seed: 5, prompt: 'Swing.'}]}));
  assert.equal(board(replaced).joins[0].bridge.mode, 'replace');
});

test('why a bridge cannot be added here, in Canvas words', () => {
  assert.equal(bridgeBlockText({why: ''}), '');
  assert.equal(bridgeBlockText({why: 'join'}), 'A bridge goes into a Cut or a New scene.');
  assert.equal(bridgeBlockText({why: 'clips', clips: [2, 3]}), 'Generate clip 2 and clip 3 first.');
  assert.match(bridgeBlockText({why: 'wait'}), /a moment/);
  assert.match(bridgeBlockText({why: 'locked'}), /Classic/);
  assert.equal(bridgeBlockText({why: 'problem', problem: 'Box 1 plays only 3 visible frames; the bridge before box 2 needs at least 5 frames before the cut.'}),
    'Clip 1 plays only 3 visible frames; the bridge before clip 2 needs at least 5 frames before the cut.');
  assert.equal(canvasWords('render box 1 first'), 'Generate clip 1 first.');
});

// On the board, not in a panel: the things a clip is made of are drawn where they are.

test('a bridge is a small card on the line between its two clips, and the line makes room for it', () => {
  const state = stateOf(film([clip('a'), clip('b', {cut: true}), clip('c', {cut: true})],
    {bridges: [{before: 'b', frames: 29, seed: 5, prompt: 'Swing round.'}]}));
  const status = {b: {status: 'done', video: {file: {filename: 'bridge.mp4'}, frames: 29}}};
  const drawn = board(state, {bridgeOf: id => status[id]});
  assert.deepEqual(drawn.bridges.map(item => [item.key, item.index, item.seconds, item.state, item.stateLabel, item.video]),
    [['bridge:b', 1, '1.2', 'done', 'Done', '/view/bridge.mp4']]);
  const [a, b, c] = drawn.clips, [bridge] = drawn.bridges, [join] = drawn.joins;
  assert.equal(bridge.x > a.x + a.w && bridge.x + BRIDGE.w < b.x, true);
  assert.equal(join.x > a.x + a.w && join.x < bridge.x, true);
  assert.equal(b.x - a.x > c.x - b.x, true);
  assert.equal(c.x - b.x, CLIP.w + CLIP.gap);
  assert.deepEqual([join.label, join.word], ['Cut + bridge', 'Cut']);
  assert.equal(bridge.y > a.y && bridge.y + bridge.h < a.y + a.h, true);
  assert.deepEqual(drawn.segments.map(item => item.kind === 'bridge' ? ['bridge', item.key, item.frames, item.state] : item.number),
    [1, ['bridge', 'bridge:b', 29, 'done'], 2, 3]);
  const waiting = board(state).bridges[0];
  assert.deepEqual([waiting.state, waiting.stateLabel, waiting.video], ['ready', 'Not generated yet', null]);
});

test('a bridge that replaces footage adds no time to the film bar', () => {
  const state = stateOf(film([clip('a'), clip('b', {cut: true})], {bridges: [{before: 'b', mode: 'replace', left: 14, right: 15, seed: 5, prompt: 'Swing.'}]}));
  const drawn = board(state);
  assert.equal(drawn.bridges[0].mode, 'replace');
  assert.deepEqual(drawn.segments.map(item => item.kind ?? 'clip'), ['clip', 'clip']);
});

test('the videos of one clip are cards stacked under it, each with when it is on screen', () => {
  const state = fixture('several videos');
  const status = {b2: {status: 'done', videos: [{id: 'b2v1', status: 'done', video: {file: {filename: 'close.mp4'}}}]}};
  const drawn = board(state, {statusOf: box => status[box.id]});
  const [plain, stacked] = drawn.clips;
  assert.deepEqual([plain.videos, plain.spans, plain.swap], [[], null, null]);
  assert.deepEqual(stacked.spans, [{from: 0, to: 0.3}]);
  assert.deepEqual(stacked.videos.map(item => [item.id, item.label, item.name, item.state, item.stateLabel, item.video, item.spans]),
    [['b2v1', '2b', 'Video 2b', 'done', 'Done', '/view/close.mp4', [{from: 0.3, to: 1}]]]);
  const [video] = stacked.videos;
  assert.deepEqual([video.x, video.w], [stacked.x, stacked.w]);
  assert.equal(video.y > stacked.y + stacked.h, true);
  assert.deepEqual([stacked.swap.key, stacked.swap.text], ['switch:b2', 'Switches at 1.1 s · quick fade']);
  assert.equal(stacked.swap.y > stacked.y + stacked.h && stacked.swap.y < video.y, true);
  assert.equal(stacked.bottom, video.y + video.h);
  assert.equal(plain.bottom, plain.y + plain.h);
  assert.equal(drawn.size.height > stacked.bottom, true);
  const unmade = board(state).clips[1].videos[0];
  assert.deepEqual([unmade.state, unmade.stateLabel, unmade.video], ['ready', 'Not generated yet', null]);
});

test('a switch says each time and how the picture changes', () => {
  const state = fixture('several videos');
  state.boxes[1].layers.push({...state.boxes[1].layers[0], id: 'b2v2'});
  state.boxes[1].switch = {cuts: [{at: 27, to: 'b2v1'}, {at: 60, to: 'b2v2'}], fade: 0, sound: 'screen'};
  const stacked = board(state).clips[1];
  assert.equal(stacked.swap.text, 'Switches at 1.1 s and 2.5 s · hard cut');
  assert.deepEqual(stacked.videos.map(item => item.spans), [[{from: 0.3, to: 0.667}], [{from: 0.667, to: 1}]]);
  assert.equal(stacked.videos[1].y >= stacked.videos[0].y + stacked.videos[0].h, true);
});

const SONG = {slot: 'audio4', file: {filename: 'song.wav'}, title: 'Night tram theme', start: 0, source_start: 7, duration: 12,
  source_duration: 204, layer: 'music', description: 'Slow synth.', peaks: Array.from({length: 204}, (_, at) => (at % 10) / 10)};

test('sound placed in time is one card, and every clip carries the piece it hears', () => {
  const exact = (id, extra = {}) => clip(id, {exact: true, cut: id !== 'a', ...extra});
  const state = stateOf(film([exact('a'), exact('b'), exact('c'), exact('d')], {audio_clips: [SONG]}));
  const drawn = board(state);
  const card = drawn.cards.find(item => item.key === 'track:audio4');
  assert.deepEqual([card.kind, card.title, card.subtitle, card.clips, card.links, card.removable], ['track', 'Night tram theme', 'Music · 3:24', ['a', 'b', 'c'], [], false]);
  assert.deepEqual([card.audio, card.description, card.off], ['/view/song.wav', 'Slow synth.', false]);
  assert.equal(card.y + card.h < drawn.clips[0].y, true);
  assert.deepEqual(drawn.wires, []);
  assert.deepEqual(drawn.clips.map(item => item.sounds.map(sound => [sound.key, sound.text])),
    [[['track:audio4', '0:07–0:11']], [['track:audio4', '0:11–0:15']], [['track:audio4', '0:15–0:19']], []]);
  const [first] = drawn.clips[0].sounds;
  assert.deepEqual([first.x, first.y, first.w], [drawn.clips[0].x, drawn.clips[0].y + CLIP.h, CLIP.w]);
  assert.equal(first.wave.length > 8 && first.wave.every(value => value >= 0 && value <= 1), true);
  assert.equal(drawn.clips[0].bottom, first.y + first.h);
  assert.deepEqual(card.hears.map(item => [item.index, item.text]), [[0, '0:07–0:11'], [1, '0:11–0:15'], [2, '0:15–0:19']]);
  assert.deepEqual(drawn.rows[0].chips.map(chip => [chip.key, chip.role]), [['track:audio4', 'sound']]);
});

test('a recording locked to its clips plays the piece each clip was given', () => {
  const locked = {...SONG, duration: 8, box_windows: {version: 1, source: {file: SONG.file}, placement: {start: 0, source_start: 7, duration: 8},
    by_box: {a: {offset: 0, source_start: 7, duration: 4}, c: {offset: 0, source_start: 11, duration: 4}}}};
  const state = stateOf(film([clip('a', {exact: true}), clip('b', {exact: true, cut: true}), clip('c', {exact: true, cut: true})], {audio_clips: [locked]}));
  const drawn = board(state);
  assert.deepEqual(drawn.clips.map(item => item.sounds.map(sound => sound.text)), [['0:07–0:11'], [], ['0:11–0:15']]);
});

test('a sound switched off is a card that says so, with no piece under any clip', () => {
  const state = stateOf(film([clip('a')], {audio_clips: [SONG], disabled_refs: ['audio4']}));
  const drawn = board(state);
  assert.deepEqual(drawn.clips[0].sounds, []);
  const card = drawn.cards.find(item => item.key === 'track:audio4');
  assert.deepEqual([card.off, card.subtitle], [true, 'Music · switched off']);
});

test('a lane takes its name from what is wired, and two lanes stack under a clip', () => {
  const second = {...SONG, slot: 'audio2', file: undefined, title: undefined, layer: 'shot', source_start: 0, duration: 2, source_duration: 2};
  const state = stateOf(film([clip('a')], {audio_clips: [SONG, second]}));
  const drawn = board(state, {connected: {...NONE, audios: [{name: 'audio2', title: 'Her line', mediaFile: {filename: 'line.wav'}}]}});
  assert.deepEqual(drawn.cards.filter(item => item.kind === 'track').map(item => [item.title, item.subtitle, item.audio]).sort(),
    [['Her line', 'Voice or shot sound · 0:02', '/view/line.wav'], ['Night tram theme', 'Music · 3:24', '/view/song.wav']]);
  assert.equal(drawn.cards.some(item => item.key === 'sound:audio2'), false);
  const [one, two] = drawn.clips[0].sounds;
  assert.equal(two.y, one.y + one.h);
});

test('cards plugged into nothing rest below the tallest clip', () => {
  const state = fixture('several videos');
  state.bible = {next: 2, entities: [{id: 'e1', kind: 'prop', name: 'Lamp', pictures: [], description: '', looks: []}]};
  const drawn = board(state);
  const lamp = drawn.cards.find(item => item.key === 'entity:e1');
  assert.equal(lamp.y > Math.max(...drawn.clips.map(item => item.bottom)), true);
});

test('minutes and seconds', () => {
  assert.deepEqual([clock(0), clock(7.349), clock(204.79), clock(3600)], ['0:00', '0:07', '3:24', '60:00']);
});
