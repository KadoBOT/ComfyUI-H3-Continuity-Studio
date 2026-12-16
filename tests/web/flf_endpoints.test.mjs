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

test('loop_to_start model invariants: last-clip only, serialization, disallowed types, single-clip validation, and picture outputs', async () => {
  const {syncImageOutputs} = await import('../../web/h3c_timeline_images.mjs');
  // 1. Existing timelines without loop_to_start serialize identically and add no requires token.
  const plain = model.parseState(JSON.stringify({version: 1, prompt: '', boxes: [
    {id: 'a', frames: 73, exact: true, cut: true, prompt: 'Opening.', seed: 1, first: 'image1'},
    {id: 'b', frames: 68, cut: false, prompt: 'Closing.', seed: 2, last: 'image2'},
  ]}));
  const plainSaved = JSON.parse(model.serialize(plain));
  assert.equal('loop_to_start' in plainSaved.boxes[0], false);
  assert.equal('loop_to_start' in plainSaved.boxes[1], false);
  assert.equal(plainSaved.requires, undefined);

  // 2. Enabling loop_to_start on last clip round-trips without requires, disables last non-destructively, and guides FLF2VA.
  plain.boxes[1].loop_to_start = true;
  const loopedText = model.serialize(plain);
  const loopedDoc = JSON.parse(loopedText);
  assert.equal(loopedDoc.boxes[1].loop_to_start, true);
  assert.equal(loopedDoc.boxes[1].last, 'image2', 'saved box.last is preserved on disk');
  assert.equal(loopedDoc.requires, undefined, 'loop_to_start adds no mandatory requires token');
  const reloaded = model.parseState(loopedText);
  assert.equal(model.isLoopClosing(reloaded, 1), true);
  assert.equal(model.isLoopClosing(reloaded, 0), false);
  assert.equal(model.isLoopEnabled(reloaded), true);
  assert.equal(model.isLoopTrimActive(reloaded), true);
  assert.equal(model.isLastFrameDisabled(reloaded, 1), true);

  const info = model.describeBox(reloaded, 1, {images: new Set(['image1', 'image2']), audios: new Set()}, 39);
  assert.equal(info.mode, 'FLF2VA');
  assert.deepEqual(info.guides, [{name: 'Clip 1 frame 0', frame: 'last'}]);
  assert.deepEqual(info.problems, []);

  // syncImageOutputs counts the loop-closing Last frame guide so FLF2VA has at least image_1.
  const fakeNode = {
    outputs: [],
    properties: {},
    widgets: [{name: 'context_frames', value: 39}],
    addOutput(name, type) { this.outputs.push({name, type}); },
  };
  syncImageOutputs(fakeNode, reloaded, loopedText);
  assert.ok(fakeNode.outputs.some((o) => o.name === 'image_1'));

  // 3. Last-clip-only invariant enforced on normalize, addBox, moveBox, duplicateBox, removeBox.
  reloaded.boxes[0].loop_to_start = true;
  model.normalize(reloaded, 39);
  assert.equal(reloaded.boxes[0].loop_to_start, undefined, 'normalize strips loop_to_start from non-last clip');
  assert.equal(reloaded.boxes[1].loop_to_start, true);

  model.addBox(reloaded, 39);
  assert.equal(reloaded.boxes[1].loop_to_start, undefined, 'addBox clears loop_to_start from previous last clip');
  reloaded.boxes[2].loop_to_start = true;
  model.moveBox(reloaded, 2, -1, 39);
  assert.equal(reloaded.boxes[1].loop_to_start, undefined, 'moveBox clears loop_to_start when moved off last');
  reloaded.boxes[2].loop_to_start = true;
  model.duplicateBox(reloaded, 2, 39);
  assert.equal(reloaded.boxes[2].loop_to_start, undefined, 'duplicateBox clears loop_to_start from original');
  assert.equal(reloaded.boxes[3].loop_to_start, undefined, 'duplicateBox does not copy loop_to_start to duplicate');

  // 4. Disallowed last-clip types: imported, freeze, stacked layers.
  for (const [label, patch] of [
    ['imported', {imported: true, frames: 48, exact: true}],
    ['freeze', {freeze: {source_take: 't1', source_frame: 0, frames: 24}, frames: 24, exact: true}],
    ['layers', {layers: [{id: 'v2', prompt: 'Alt', seed: 9}], switch: {cuts: [{at: 20, to: 'v2'}], fade: 0, sound: 'screen'}}],
  ]) {
    const s = model.parseState(JSON.stringify({version: 1, prompt: '', boxes: [
      {id: 'a', frames: 48, exact: true, cut: true, prompt: 'First.', seed: 1},
      {id: 'b', frames: 48, exact: true, cut: true, prompt: 'Last.', seed: 2, loop_to_start: true, ...patch},
    ]}));
    assert.equal(model.isLoopClosing(s, 1), false, `${label} cannot be loop closing`);
    const desc = model.describeBox(s, 1, {images: new Set(), audios: new Set()}, 39);
    assert.ok(desc.problems.some((p) => /Loop to start is unavailable/.test(p)), `${label} surfaces problem`);
  }

  // 5. Single-clip loop requires authored First frame and >= 2 frames.
  const singleMissing = model.parseState(JSON.stringify({version: 1, prompt: '', boxes: [
    {id: 'solo', frames: 73, exact: true, cut: true, prompt: 'Orbit.', seed: 1, loop_to_start: true},
  ]}));
  const soloMissingDesc = model.describeBox(singleMissing, 0, {images: new Set(), audios: new Set()}, 39);
  assert.ok(soloMissingDesc.problems.some((p) => /single clip requires a First frame/i.test(p)));

  singleMissing.boxes[0].frames = 1;
  singleMissing.boxes[0].first = 'image1';
  const soloShortDesc = model.describeBox(singleMissing, 0, {images: new Set(['image1']), audios: new Set()}, 39);
  assert.ok(soloShortDesc.problems.some((p) => /at least 2 frames/i.test(p)));

  singleMissing.boxes[0].frames = 73;
  const soloOkDesc = model.describeBox(singleMissing, 0, {images: new Set(['image1']), audios: new Set()}, 39);
  assert.deepEqual(soloOkDesc.problems, []);
  assert.equal(soloOkDesc.mode, 'FLF2VA');

  // 6. endpointGuide delegates looped Last to Clip 1 First, and applyFrameGuide rejects Last on looped last clip.
  const guided = model.parseState(JSON.stringify({version: 1, prompt: '', boxes: [
    {id: 'a', frames: 73, exact: true, cut: true, prompt: 'Start.', seed: 1, previews: [{target: {kind: 'first'}, frame: 0, guide: file('c1_first')}]},
    {id: 'b', frames: 73, exact: true, cut: true, prompt: 'End.', seed: 2, loop_to_start: true, previews: [{target: {kind: 'last'}, frame: 72, guide: file('preserved_last')}]},
  ]}));
  const delegated = endpointGuide(guided, 1, 39, 'last');
  assert.deepEqual(delegated?.guide, file('c1_first'));
  assert.equal(delegated?.loopDelegated, true);
  assert.equal(delegated?.delegatedFrom, 'a');
  assert.throws(
    () => applyFrameGuide(guided, 'b', {kind: 'last'}, file('rejected'), {context: 39}),
    /Loop to start/,
  );
  // Preserved Last guide remains untouched.
  assert.deepEqual(guided.boxes[1].previews[0].guide, file('preserved_last'));
});
