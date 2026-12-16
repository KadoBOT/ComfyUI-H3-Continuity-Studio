import test from 'node:test';
import assert from 'node:assert/strict';
import {installDom, findAll} from './fake_dom.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
import {TimelineEditor} from '../../web/h3c_timeline_editor.mjs';
import {FrameImages} from '../../web/h3c_frame_images.mjs';

installDom();
const createElement = document.createElement;
document.createElement = tag => {
  const node = createElement(tag);
  if (tag === 'dialog') {
    node.showModal = () => { node.open = true; };
    node.close = () => { node.open = false; };
  }
  return node;
};

const file = filename => ({filename, subfolder: 'frames', type: 'input'});
const viewUrl = file => `/view?filename=${file.filename}&subfolder=${file.subfolder}&type=${file.type}`;
const refs = [
  {name: 'image17', title: 'Opening', mediaFile: file('first.png'), preview: viewUrl(file('first.png'))},
  {name: 'image18', title: 'Ending', mediaFile: file('last.png'), preview: viewUrl(file('last.png'))},
];

function editor() {
  const editor = Object.create(TimelineEditor.prototype);
  editor.state = model.parseState(JSON.stringify({version: 1, boxes: [
    {id: 'a', frames: 73, exact: true, prompt: 'A street.', first: 'image17', last: 'image18', flf_refmods: true},
    {id: 'b', frames: 73, exact: true, prompt: 'Next.', first: 'image17', last: 'image18'},
  ]}));
  editor.selected = 0;
  editor.host = {context: () => 39, connected: () => ({images: refs, audios: []}), viewUrl};
  editor.frameImages = new FrameImages(editor);
  return editor;
}

const images = root => findAll(root, node => node.tagName === 'IMG');
function marker(editor, kind) {
  const mark = document.createElement('button');
  editor.fillStill(mark, editor.box(), {kind}, kind === 'last' ? 'Last' : 'First');
  return mark;
}
function hero(editor, kind) {
  const panel = editor.frameImages;
  panel.boxId = editor.box().id; panel.target = {kind};
  panel.render();
  return panel.acceptedEl;
}

for (const [kind, url] of [['first', '/view?filename=first.png&subfolder=frames&type=input'],
  ['last', '/view?filename=last.png&subfolder=frames&type=input']]) {
  test(`${kind} reference fills the shared Timeline/Shot marker and Shots image`, () => {
    const target = editor();
    target.state.boxes[1].cut = true;
    const before = model.serialize(target.state);
    const mark = marker(target, kind), accepted = hero(target, kind);
    assert.equal(images(mark)[0]?.dataset.src, url);
    assert.equal(images(accepted)[0]?.src, url);
    assert.equal(mark.classList.contains('accepted'), true);
    assert.match(accepted.textContent, /Frame in use/);
    assert.equal(model.serialize(target.state), before, 'displaying a reference does not create a guide');
  });
}

test('continuous follower disables clip Last reference non-destructively and delegates to next clip First', async () => {
  const target = editor();
  target.renderTrack = () => {};
  target.renderPanel = () => {};
  // Clip b has cut: false (continuous), while clip a still holds saved last='image18' and a saved last guide.
  target.state.boxes[0].previews = [{target: {kind: 'last'}, frame: 72, guide: file('old_a_last.png'), still_prompt: 'Saved A last'}];
  const before = model.serialize(target.state);
  const mark = marker(target, 'last');
  assert.equal(mark.classList.contains('continuous-linked'), true);
  assert.equal(images(mark).length, 0, 'clip a disabled last slot and guide are not rendered');
  assert.match(mark.textContent, /→ Clip 2 First/);

  const accepted = hero(target, 'last');
  assert.equal(target.frameImages.promptEl.disabled, true);
  assert.equal(target.frameImages.generateButton.disabled, true);
  assert.equal(target.frameImages.uploadButton.disabled, true);
  assert.match(target.frameImages.boundaryHintEl.textContent, /Last frame disabled \(continuous\)/);
  assert.match(target.frameImages.boundaryHintEl.textContent, /preserved/);
  assert.equal(model.serialize(target.state), before, 'rendering disabled Last never deletes saved Last data');

  // Once clip b accepts a First guide, clip a's disabled Last marker and panel preview clip b's First guide.
  target.state.boxes[1].previews = [{target: {kind: 'first'}, frame: 0, guide: file('b_first.png')}];
  const linkedMark = marker(target, 'last');
  assert.equal(images(linkedMark)[0]?.dataset.src, viewUrl(file('b_first.png')));
  assert.equal(linkedMark.classList.contains('accepted'), true);
  const linkedAccepted = hero(target, 'last');
  assert.equal(images(linkedAccepted)[0]?.src, viewUrl(file('b_first.png')));
  const jumpBtn = findAll(linkedAccepted, node => node.tagName === 'BUTTON' && /Edit Clip 2 · First frame/.test(node.textContent))[0];
  assert.ok(jumpBtn, 'jump button points to Clip 2 First frame');
  jumpBtn.click();
  await Promise.resolve();
  assert.equal(target.selected, 1);
  assert.equal(target.frameImages.boxId, 'b');
  assert.deepEqual(target.frameImages.target, {kind: 'first'});

  // Switching clip b to Cut immediately reactivates clip a's preserved Last data.
  target.selected = 0;
  target.state.boxes[1].cut = true;
  const restoredMark = marker(target, 'last');
  assert.equal(restoredMark.classList.contains('continuous-linked'), false);
  assert.equal(images(restoredMark)[0]?.dataset.src, viewUrl(file('old_a_last.png')));
});

test('node previews without a media file appear in both views and the enlarged image', async () => {
  const target = editor();
  target.host.connected = () => ({images: [{name: 'image17', preview: 'blob:opening'}], audios: []});
  assert.equal(images(marker(target, 'first'))[0]?.dataset.src, 'blob:opening');
  const accepted = hero(target, 'first');
  assert.equal(images(accepted)[0]?.src, 'blob:opening');
  document.body = document.createElement('body');
  findAll(accepted, node => node.tagName === 'BUTTON')[0].click();
  await Promise.resolve();
  assert.equal(images(target.frameImages.previewDialog)[0]?.src, 'blob:opening');
  target.frameImages.destroy();
});

test('assigned references win over unaccepted candidates but accepted guides still win', () => {
  const target = editor(), box = target.box();
  box.previews = [{target: {kind: 'first'}, frame: 0, images: [{file: file('candidate.png')}]}];
  assert.equal(images(marker(target, 'first'))[0]?.dataset.src, refs[0].preview);
  assert.equal(images(hero(target, 'first'))[0]?.src, refs[0].preview);
  box.previews[0].guide = file('guide.png');
  assert.equal(images(marker(target, 'first'))[0]?.dataset.src, viewUrl(file('guide.png')));
  assert.equal(images(hero(target, 'first'))[0]?.src, viewUrl(file('guide.png')));
});

test('disabled, missing and RefMod slots do not appear as assigned frames', () => {
  const target = editor();
  for (const unusable of [null, {...refs[0], refmod: true}, {...refs[0], problem: 'Unavailable'}]) {
    target.host.connected = () => ({images: unusable ? [unusable] : [], audios: []});
    assert.equal(images(marker(target, 'first')).length, 0);
    assert.equal(images(hero(target, 'first')).length, 0);
  }
  target.host.connected = () => ({images: refs, audios: []});
  target.state.disabled_refs = ['image17'];
  assert.equal(images(marker(target, 'first')).length, 0);
  assert.equal(images(hero(target, 'first')).length, 0);
});

test('continuations ignore their stored First reference while Last remains visible', () => {
  const target = editor();
  target.selected = 1;
  assert.equal(images(marker(target, 'first')).length, 0);
  assert.equal(images(hero(target, 'first')).length, 0);
  assert.equal(images(marker(target, 'last'))[0]?.dataset.src, refs[1].preview);
  assert.equal(images(hero(target, 'last'))[0]?.src, refs[1].preview);
});

test('a long Timeline resolves connected references once for all its frame markers', () => {
  const target = editor();
  target.state.boxes = Array.from({length: 88}, (_, index) => ({...target.state.boxes[0], id: `clip${index}`, flf_refmods: false}));
  target.stillsEl = document.createElement('div');
  let reads = 0;
  target.host.connected = () => { reads++; return {images: refs, audios: []}; };
  target.renderStills(88 * 73, 1200);
  assert.equal(reads, 1);
  assert.equal(images(target.stillsEl).length, 2, 'First on clip 1 and Last on final clip 88 while clips 1..87 are continuous');

  // With cut boundaries, all 88 Last references are active and connected() is still resolved once.
  target.state.boxes = Array.from({length: 88}, (_, index) => ({
    ...target.state.boxes[0],
    id: `cut${index}`,
    cut: index > 0,
    first: index === 0 ? 'image17' : '',
    flf_refmods: false,
  }));
  reads = 0;
  target.renderStills(88 * 73, 1200);
  assert.equal(reads, 1);
  assert.equal(images(target.stillsEl).length, 89, 'First on clip 1 and Last on all 88 cut clips');
});
