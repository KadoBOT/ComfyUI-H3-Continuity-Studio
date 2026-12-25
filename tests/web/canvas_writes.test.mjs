// Canvas changes a film only the way Classic does. Opening a film and looking around writes nothing Classic's
// editor does not write on opening it, and each control on the board saves exactly what the film core's operation
// saves, which tests/web/film_core_parity.test.mjs holds equal to Classic's own control.
import test from 'node:test';
import assert from 'node:assert/strict';
import {editorOn} from './film_core_dom.mjs';
import {Canvas, canvasOn, shellHost, byClass, byText, menuItems} from './canvas_dom.mjs';
import {coreOn, film, clip} from '../js/film_core_helpers.mjs';
import {FILMS} from './film_fixtures.mjs';

const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

for (const {name, text} of FILMS) {
  test(`${name}: opening it in Canvas, selecting every clip and leaving writes nothing more than Classic opening it`, () => {
    globalThis.matchMedia = () => ({matches: false, addEventListener() {}});
    const {editor, host: filmHost} = editorOn(text);
    const opened = filmHost.writes.length, before = filmHost.text;
    const host = shellHost(editor.core, {editor}), view = new Canvas();
    view.open(host);
    for (const card of byClass(view.root, 'h3cv-clip')) card.click();
    for (const segment of byClass(view.segments, 'h3cv-segment')) segment.click();
    for (const card of byClass(view.root, 'h3cv-card')) card.click();
    view.refresh();
    view.close();
    view.open(host);
    view.close();
    assert.equal(filmHost.writes.length, opened);
    assert.equal(filmHost.text, before);
  });
}

const three = () => film([clip('a'), clip('b', {memory: 'scene'}), clip('c', {cut: true})], {bible: {version: 1, entities: [], next: 1}});
const made = (core) => core.setStatus({ok: true, boxes: core.state.boxes.map((box) => ({id: box.id, status: 'done',
  video: {file: {filename: `${box.id}.mp4`}, frames: box.frames, fps: 24}}))});
const pictures = {connected: () => ({images: [{name: 'image1', title: 'Hero', preview: '/hero.png', studio: true}],
  audios: [], videos: [], video_audios: []})};
const card = (view, at) => byClass(view.root, 'h3cv-clip')[at];
const key = (node, init) => node.dispatchEvent({type: 'keydown', bubbles: false, preventDefault() {}, stopPropagation() {}, ...init});
const set = (input, value) => { input.value = value; input.fire('change'); };

// [what, the control in Canvas, the same thing asked of the core]
const ROWS = [
  ['a join from its label', (view) => { byClass(view.root, 'h3cv-join')[0].click(); menuItems(view)[1].click(); },
    (core) => core.setJoinOf(1, 'cut')],
  ['a join from the panel', (view) => { card(view, 2).click(); set(view.panel.join, 'new_scene'); },
    (core) => core.setJoinOf(2, 'new_scene')],
  ['a clip added at the end cap', (view) => { byClass(view.root, 'h3cv-end')[0].click(); menuItems(view)[2].click(); },
    (core) => core.addClip('new_scene')],
  ['a clip moved from the keyboard', (view) => key(card(view, 0), {key: 'ArrowRight', altKey: true}),
    (core) => core.moveTo(0, 1)],
  ['a clip duplicated', (view) => { card(view, 1).click(); view.panel.duplicate.click(); }, (core) => core.duplicateClip(1)],
  ['a clip deleted', (view) => { card(view, 1).click(); view.panel.remove.click(); }, (core) => core.deleteClip(1)],
  ['remembering turned off', (view) => { card(view, 1).click(); set(view.panel.memoryMode, 'off'); }, (core) => core.setMemoryOf(1, 'off')],
  ['remembering the end of the clip before', (view) => { card(view, 1).click(); set(view.panel.memoryMode, 'scene_tail'); },
    (core) => core.setMemoryOf(1, 'scene_tail')],
  ['a remembered moment', (view) => { card(view, 1).click(); set(view.panel.memoryMode, 'selected'); view.panel.momentText.value = 'red door';
    view.panel.momentText.fire('input'); view.panel.momentAdd.click(); },
    (core) => { core.setMemoryOf(1, 'selected'); core.addMoment(1, {box: 'a', frame: 0, label: 'red door'}); }],
  ['a Transition from the join label', (view) => { byClass(view.root, 'h3cv-join')[0].click(); menuItems(view)[3].click(); },
    (core) => core.setJoinOf(1, 'transition')],
  ['a bridge from the join it crosses', (view) => { byClass(view.root, 'h3cv-join')[1].click(); menuItems(view)[4].click(); },
    (core) => core.addBridge(2)],
  ['another video of a clip', (view) => { card(view, 1).click(); view.panel.videos.add.click(); }, (core) => core.addVideoOf(1)],
  ['a picture plugged in', async (view) => { card(view, 2).click(); view.panel.plugButton.click(); menuItems(view)[0].click(); await tick(); },
    (core) => core.plug(2, 'image1')],
  ['a first frame', (view) => set(view.panel.first, 'image1'), (core) => core.setGuide(0, 'first', 'image1')],
  ['a length', (view) => set(view.panel.length, '3'), (core) => { core.focus(0); core.setFrames(72); }],
  ['a seed', (view) => set(view.panel.seed, '1234'), (core) => { core.focus(0); core.setSeed('1234'); }],
];

for (const [what, inCanvas, inCore] of ROWS) {
  test(`${what}: the Canvas control saves what the core's operation saves`, async () => {
    const shown = canvasOn(three(), {services: pictures});
    shown.core.ask = () => true;
    made(shown.core);
    shown.view.refresh();
    await inCanvas(shown.view);
    const plain = coreOn(three(), pictures);
    plain.core.ask = () => true;
    made(plain.core);
    await inCore(plain.core);
    assert.ok(plain.host.writes.length > 0, 'the operation writes');
    const ids = (text) => text.replace(/"(id|to)":"[^"]+"/g, '"$1":"*"').replace(/"seed":\d+/g, '"seed":0');
    const same = ['a clip duplicated', 'a clip added at the end cap', 'a bridge from the join it crosses', 'another video of a clip'].includes(what) ? ids : (text) => text;
    assert.equal(same(shown.filmHost.text), same(plain.host.text));
    assert.equal(shown.writes.length, plain.host.writes.length, 'in as many writes');
  });
}
