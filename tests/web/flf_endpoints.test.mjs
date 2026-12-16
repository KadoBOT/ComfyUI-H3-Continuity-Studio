import test from 'node:test';
import assert from 'node:assert/strict';
import * as model from '../../web/h3c_timeline_model.mjs';
import {applyFrameGuide, endpointGuide, adoptEndpointGuides} from '../../web/h3c_shot_preview.mjs';

const file = name => ({filename: `${name}.png`, subfolder: 'h3_previews', type: 'output'});

function state(previews) {
  return model.parseState(JSON.stringify({version: 1, prompt: '', boxes: [
    {id: 'a', frames: 71, exact: true, prompt: 'A walk.', seed: 1, cut: false, flf_refmods: true, previews},
    {id: 'b', frames: 71, prompt: 'Next.', seed: 1, cut: true}]}));
}

const boundary = {a: 'a', b: 'b', renderedA: true, renderedB: false};

test('a free Frame guide on the last frame counts as the Last still', () => {
  const value = state([{shot: 1000, frame: 70, guide: file('free')}]);
  assert.deepEqual(endpointGuide(value, 0, 39, 'last')?.guide, file('free'));
  assert.equal(endpointGuide(value, 0, 39, 'first'), null);
});

test('a guide saved against the Last marker wins over a free guide on that frame', () => {
  const value = state([{shot: 1000, frame: 70, guide: file('free')},
    {target: {kind: 'last'}, frame: 70, guide: file('last')}]);
  assert.deepEqual(endpointGuide(value, 0, 39, 'last')?.guide, file('last'));
});

test('accepting a Last guide takes the frame over from a free guide instead of doubling it', () => {
  const value = state([{shot: 1000, frame: 70, guide: file('free')}]);
  applyFrameGuide(value, 'a', {kind: 'last'}, file('new'), {context: 39, boundary});
  const guided = value.boxes[0].previews.filter(item => item.guide);
  assert.equal(guided.length, 1);
  assert.deepEqual(guided[0].target, {kind: 'last'});
  assert.deepEqual(guided[0].guide, file('new'));
});

test('a free guide that keeps candidates stays as a saved still without its guide', () => {
  const candidate = {file: file('candidate')};
  const value = state([{shot: 1000, frame: 70, guide: file('free'), images: [candidate]}]);
  applyFrameGuide(value, 'a', {kind: 'last'}, file('new'), {context: 39, boundary});
  const kept = value.boxes[0].previews.find(item => !item.target);
  assert.equal(kept.guide, undefined);
  assert.deepEqual(kept.images, [candidate]);
});

test('a free guide on another frame is left alone', () => {
  const value = state([{shot: 1000, frame: 30, guide: file('free')}]);
  applyFrameGuide(value, 'a', {kind: 'last'}, file('new'), {context: 39, boundary});
  assert.equal(value.boxes[0].previews.filter(item => item.guide).length, 2);
});

test('converting adopts free guides on the first and last frames as First and Last stills', () => {
  const value = state([{shot: 1000, frame: 0, guide: file('start')}, {shot: 1001, frame: 70, guide: file('end')},
    {shot: 1002, frame: 30, guide: file('mid')}]);
  assert.equal(adoptEndpointGuides(value, 0, 39), true);
  const [first, last, mid] = value.boxes[0].previews;
  assert.deepEqual([first.target, first.frame, first.guide], [{kind: 'first'}, 0, file('start')]);
  assert.deepEqual([last.target, last.frame, last.guide], [{kind: 'last'}, 70, file('end')]);
  assert.equal(mid.target, undefined);
});

test('adopting merges into an existing First marker without a guide and skips one that has a guide', () => {
  const candidate = {file: file('candidate')};
  const value = state([{target: {kind: 'first'}, frame: 0, images: [candidate]}, {shot: 1000, frame: 0, guide: file('free')},
    {target: {kind: 'last'}, frame: 70, guide: file('last')}, {shot: 1001, frame: 70, guide: file('other')}]);
  adoptEndpointGuides(value, 0, 39);
  const previews = value.boxes[0].previews;
  assert.equal(previews.length, 3);
  assert.deepEqual(previews[0].guide, file('free'));
  assert.deepEqual(previews[0].images, [candidate]);
  assert.deepEqual(previews.find(p => !p.target).guide, file('other'));
});

test('continuous follower disables clip Last guide, delegates to next clip First, and preserves saved Last data', () => {
  const value = model.parseState(JSON.stringify({version: 1, prompt: '', boxes: [
    {id: 'a', frames: 71, exact: true, prompt: 'A walk.', seed: 1, cut: false, flf_refmods: true, last: 'image1',
      previews: [{target: {kind: 'last'}, frame: 70, guide: file('old_a_last')}]},
    {id: 'b', frames: 71, prompt: 'Next.', seed: 1, cut: false},
  ]}));
  assert.equal(model.continuingFollower(value, 0), 1);
  assert.equal(model.isLastFrameDisabled(value, 0), true);
  assert.equal(model.isLastFrameDisabled(value, 1), false);
  // Clip A's own Last guide is ignored while Clip B has no First guide.
  assert.equal(endpointGuide(value, 0, 39, 'last'), null);
  // Setting Clip A's Last guide is rejected.
  assert.throws(
    () => applyFrameGuide(value, 'a', {kind: 'last'}, file('new'), {context: 39, boundary: {a: 'a', b: 'b', renderedA: false, renderedB: false}}),
    /Last frame is disabled/,
  );
  // Accepting Clip B's First guide updates ONLY Clip B while preserving Clip A's saved Last guide untouched.
  const res = applyFrameGuide(value, 'b', {kind: 'first'}, file('b_first'), {context: 39, boundary: {a: 'a', b: 'b', renderedA: false, renderedB: false}});
  assert.deepEqual(res.changedBoxIds, ['a', 'b']);
  assert.deepEqual(endpointGuide(value, 0, 39, 'last')?.guide, file('b_first'));
  assert.equal(endpointGuide(value, 0, 39, 'last')?.delegatedFrom, 'b');
  assert.deepEqual(value.boxes[0].previews[0].guide, file('old_a_last'));
  assert.equal(value.boxes[0].last, 'image1');
  // Switching Clip B back to Cut restores Clip A's preserved Last guide.
  value.boxes[1].cut = true;
  assert.equal(model.isLastFrameDisabled(value, 0), false);
  assert.deepEqual(endpointGuide(value, 0, 39, 'last')?.guide, file('old_a_last'));
});

test('adoptEndpointGuides skips Last when followed by a continuous clip', () => {
  const value = model.parseState(JSON.stringify({version: 1, prompt: '', boxes: [
    {id: 'a', frames: 71, exact: true, prompt: 'A.', seed: 1, cut: false,
      previews: [{shot: 1000, frame: 0, guide: file('start')}, {shot: 1001, frame: 70, guide: file('end')}]},
    {id: 'b', frames: 71, prompt: 'B.', seed: 1, cut: false},
  ]}));
  assert.equal(adoptEndpointGuides(value, 0, 39), true);
  assert.deepEqual(value.boxes[0].previews[0].target, {kind: 'first'});
  assert.equal(value.boxes[0].previews[1].target, undefined);
});

test('toggleFrames(false) preserves disabled box.last on continuous clip while clearing/restoring first', async () => {
  const {installDom} = await import('./fake_dom.mjs');
  installDom();
  const {TimelineEditor} = await import('../../web/h3c_timeline_editor.mjs');
  const ed = Object.create(TimelineEditor.prototype);
  ed.state = model.parseState(JSON.stringify({version: 1, prompt: '', boxes: [
    {id: 'a', frames: 73, exact: true, prompt: 'A.', first: 'image1', last: 'image2', cut: true},
    {id: 'b', frames: 73, exact: true, prompt: 'B.', cut: false},
  ]}));
  ed.selected = 0;
  ed.picked = null;
  ed.pins = new Map();
  ed.stash = new Map();
  ed.commits = 0;
  ed.commit = () => { ed.commits += 1; };
  ed.renderPanel = () => {};

  ed.toggleFrames(false);
  assert.equal(ed.state.boxes[0].first, '');
  assert.equal(ed.state.boxes[0].last, 'image2', 'disabled continuous box.last must stay preserved');

  ed.toggleFrames(true);
  assert.equal(ed.state.boxes[0].first, 'image1');
  assert.equal(ed.state.boxes[0].last, 'image2');
});

test('FrameImages.renderGenerateControls guards stale/null boxId and picks closing shot End state on multi-shot prompts', async () => {
  const {installDom} = await import('./fake_dom.mjs');
  installDom();
  const {FrameImages} = await import('../../web/h3c_frame_images.mjs');
  const state = model.parseState(JSON.stringify({version: 1, prompt: '', boxes: [
    {
      id: 'a', frames: 96, exact: true, cut: true,
      prompt: '[Shot 1] Wide shot.\nEnd state: Mira crosses the doorway.\n[Shot 2] At 00:02.000, Close-up.\nEnd state: Mira sets the brass key on the marble counter.',
    },
    {id: 'b', frames: 73, prompt: 'Next.', cut: true},
  ]}));
  const editor = {
    state,
    selected: 0,
    host: {context: () => 39, connected: () => ({images: []}), read: () => model.serialize(state), generateStill: async () => ({state: 'complete'})},
    box() { return this.state.boxes[this.selected]; },
    commit() {},
  };
  const frames = new FrameImages(editor);

  // Guard: null boxId or removed/stale boxId must disable Generate without throwing.
  frames.boxId = null;
  assert.doesNotThrow(() => frames.renderGenerateControls());
  assert.equal(frames.generateButton.disabled, true);
  frames.boxId = 'deleted-box';
  assert.doesNotThrow(() => frames.renderGenerateControls());
  assert.equal(frames.generateButton.disabled, true);

  // Multi-shot prompt: blank Last excerpt picks Shot 2's closing End state, not Shot 1's!
  frames.boxId = 'a';
  frames.target = {kind: 'last'};
  frames.renderGenerateControls();
  assert.match(frames.promptExcerpt.textContent, /Using end state \(4s\): Mira sets the brass key on the marble counter\./);
  assert.doesNotMatch(frames.promptExcerpt.textContent, /doorway/);
});
