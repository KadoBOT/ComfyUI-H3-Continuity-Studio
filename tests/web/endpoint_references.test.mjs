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

test('loop_to_start links last clip Last marker/panel to Clip 1 non-destructively and mounts Loop to start UI only on last clip', async () => {
  const element = Object.getPrototypeOf(document.createElement('div'));
  element.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100});
  if (!('validity' in element)) Object.defineProperty(element, 'validity', {get: () => ({valid: true})});
  element.querySelectorAll ??= () => [];
  element.querySelector ??= () => null;
  element.setCustomValidity ??= () => {};
  element.focus ??= () => {};
  const {stillPromptSource} = await import('../../web/h3c_still_prompt_preparation.mjs');
  const doc = {version: 1, prompt: '', boxes: [
    {id: 'a', frames: 73, exact: true, cut: true, prompt: 'Opening shot.', seed: 1, first: 'image17'},
    {id: 'b', frames: 73, exact: true, cut: true, prompt: 'Closing shot.', seed: 2, last: 'image18',
      previews: [{target: {kind: 'last'}, frame: 72, guide: file('saved_b_last.png'), still_prompt: 'Saved B last'}]},
  ]};
  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(next) { this.text = next; },
    context: () => 39,
    connected: () => ({images: refs, audios: []}),
    viewUrl,
    changed() {},
  };
  const ed = new TimelineEditor(host);
  ed.setTab('box');
  try {
    // On Clip 1 (not last), Loop to start section is hidden.
    assert.equal(ed.loopSection.hidden, true);
    // On Clip 2 (last), Loop to start section is visible and OFF.
    ed.select(1);
    assert.equal(ed.loopSection.hidden, false);
    assert.equal(ed.loopSection.open, false);

    // Fingerprint changes when loop_to_start toggles.
    const fpBefore = stillPromptSource(ed.state, '', 39, refs);
    assert.equal(fpBefore.boxes[1].loop_to_start, false);

    const events = [];
    ed.trackEl.addEventListener('h3c-loop-mode-changed', (ev) => events.push(ev.detail));

    // Toggle Loop to start ON via the section method.
    assert.equal(ed.setLoopToStart(true), true);
    assert.equal(ed.state.boxes[1].loop_to_start, true);
    assert.equal(ed.state.boxes[1].last, 'image18', 'saved box.last preserved');
    assert.match(ed.loopSection.root.textContent, /trimmed on full-video export/);
    assert.doesNotMatch(ed.loopSection.root.textContent, /trimmed on flatten/);
    assert.equal(events.length, 1);
    assert.equal(events[0].enabled, true);
    assert.equal(stillPromptSource(ed.state, '', 39, refs).boxes[1].loop_to_start, true);

    // Header summary shows loop badge and Clip 2 tile shows Loop badge.
    assert.match(ed.summaryEl.textContent, /↻ Loop/);
    const badges = findAll(ed.trackEl, (n) => n.classList?.contains('h3ct-loop-badge'));
    assert.equal(badges.length, 1);
    assert.match(badges[0].textContent, /↻ Loop/);

    // Frame Settings mirrors linked last state and disables Last controls.
    assert.equal(ed.lastUploadButton.disabled, true);
    assert.match(ed.lastNote.textContent, /Loop to start: uses Clip 1/);
    assert.match(ed.lastNote.textContent, /Saved @image18 is preserved/);

    // Shots strip Last tile shows Clip 1 First preview and loop-linked class.
    const lastStill = findAll(ed.stillsEl, (n) => n.dataset?.box === 'b' && n.dataset?.target === 'last')[0];
    assert.ok(lastStill);
    assert.equal(lastStill.classList.contains('loop-linked'), true);
    assert.match(lastStill.textContent, /↻ Clip 1 First/);

    // FrameImages Last view renders Clip 1 opening frame, disables controls, and offers jump + turn-off actions.
    ed.frameImages.open('b', {kind: 'last'}, {active: true});
    assert.equal(ed.frameImages.root.classList.contains('h3ct-last-loop'), true);
    assert.equal(ed.frameImages.promptEl.disabled, true);
    assert.equal(ed.frameImages.generateButton.disabled, true);
    assert.equal(ed.frameImages.uploadButton.disabled, true);
    assert.match(ed.frameImages.titleEl.textContent, /loops to Clip 1 First/);
    assert.match(ed.frameImages.boundaryHintEl.textContent, /preserved/);
    const turnOffBtn = findAll(ed.frameImages.acceptedEl, (n) => n.tagName === 'BUTTON' && /Turn off Loop to start/.test(n.textContent))[0];
    const jumpBtn = findAll(ed.frameImages.acceptedEl, (n) => n.tagName === 'BUTTON' && /Edit Clip 1 · First frame/.test(n.textContent))[0];
    assert.ok(turnOffBtn && jumpBtn);

    // Stale loop status updates header state, badge, and seam banner (even when last clip is fresh/cut!).
    ed.setStatus({
      ok: true,
      message: 'Ready',
      loop: {
        enabled: true, box_index: 1, box_id: 'b', source_box_index: 0, source_box_id: 'a',
        source_kind: 'segment', ready: true, stale: true, trim_active: true, reason: '',
        preview: file('c1_frame0.png'),
      },
      boxes: [
        {id: 'a', status: 'done', first_thumb: file('c1_frame0.png'), video: {file: file('a.mp4')}},
        {id: 'b', status: 'outdated', reason: 'Clip 1 frame 0 changed',
          seam_warnings: [{kind: 'stale_loop', box: 'b', message: 'Clip 1 opening frame changed after Clip 2 rendered.'}]},
      ],
    });
    assert.match(ed.loopSection.root.textContent, /Clip 1 opening frame changed/);
    assert.equal(ed.seamBannerEl.hidden, false, 'stale_loop appears in seam banner even for fresh Cut clip');
    assert.match(ed.seamBannerEl.textContent, /Clip 1 opening frame changed/);
    assert.match(ed.seamBannerEl.textContent, /Turn off Loop to start/);
    assert.match(ed.seamBannerEl.textContent, /Re-render clip 2/);

    // Clicking jump switches to Clip 1 First frame.
    jumpBtn.click();
    await Promise.resolve();
    assert.equal(ed.selected, 0);
    assert.equal(ed.frameImages.boxId, 'a');
    assert.deepEqual(ed.frameImages.target, {kind: 'first'});

    // Turning Loop to start OFF restores preserved box.last and saved Last guide.
    ed.select(1);
    ed.setTab('box');
    assert.equal(ed.setLoopToStart(false), true);
    assert.equal(ed.state.boxes[1].loop_to_start, undefined);
    assert.equal(ed.state.boxes[1].last, 'image18');
    assert.equal(ed.lastUploadButton.disabled, false);
    assert.equal(ed.seamBannerEl.hidden, true, 'turning off loop hides stale_loop banner immediately');
    const restoredLast = findAll(ed.stillsEl, (n) => n.dataset?.box === 'b' && n.dataset?.target === 'last')[0];
    assert.equal(restoredLast.classList.contains('loop-linked'), false);
    assert.equal(images(restoredLast)[0]?.dataset.src, viewUrl(file('saved_b_last.png')));

    // Adding a second video layer clears loop_to_start proactively.
    ed.setLoopToStart(true);
    assert.equal(ed.state.boxes[1].loop_to_start, true);
    ed.addVideo();
    assert.equal(ed.state.boxes[1].loop_to_start, undefined);
    assert.equal(ed.loopSection.hidden, true, 'hidden while editing a video layer');
  } finally {
    ed.destroy();
  }
});

test('resolveLoopTargetInfo suppresses first_thumb fallback when Clip 1 has a frame-0 visual edit', async () => {
  const {resolveLoopTargetInfo} = await import('../../web/h3c_shot_preview.mjs');
  const makeStatus = (preview = null) => ({
    ok: true,
    loop: {
      enabled: true, box_index: 1, box_id: 'b', source_box_index: 0, source_box_id: 'a',
      source_kind: 'segment', ready: true, stale: false, trim_active: true, reason: '',
      preview,
    },
    boxes: [
      {id: 'a', status: 'done', first_thumb: file('raw_a_first.png'), video: {file: file('a.mp4')}},
      {id: 'b', status: 'done', video: {file: file('b.mp4')}},
    ],
  });
  const base = (firstPatch = {}) => model.parseState(JSON.stringify({version: 1, prompt: '', boxes: [
    {id: 'a', frames: 73, exact: true, cut: true, prompt: 'Open.', seed: 1, ...firstPatch},
    {id: 'b', frames: 73, exact: true, cut: true, prompt: 'Close.', seed: 2, loop_to_start: true},
  ]}));

  // Unedited Clip 1 allows first_thumb fallback when status.loop.preview is absent.
  assert.deepEqual(resolveLoopTargetInfo(base(), {status: makeStatus(null)}).file, file('raw_a_first.png'));
  // Audio patch or bypassed visual patch at frame 0 still allows first_thumb.
  assert.deepEqual(resolveLoopTargetInfo(base({
    patches: [
      {id: 'p_aud', kind: 'audio_patch', in_frame: 0, out_frame: 24, audio_mode: 'mute'},
      {id: 'p_byp', kind: 'ai_chunk', in_frame: 0, out_frame: 24, bypass: true},
    ],
  }), {status: makeStatus(null)}).file, file('raw_a_first.png'));

  // Frame-0 visual edits suppress first_thumb fallback on both serverLoop and local fallback paths.
  for (const [label, patch] of [
    ['trim_in', {trim_in: 12}],
    ['freeze', {freeze: {source_take: 't1', source_frame: 5, frames: 24}}],
    ['layers', {layers: [{id: 'v2', prompt: 'Alt', seed: 3}], switch: {cuts: [{at: 20, to: 'v2'}], fade: 0, sound: 'screen'}}],
    ['visual patch at frame 0', {patches: [{id: 'p_vis', kind: 'ai_chunk', in_frame: 0, out_frame: 24}]}],
  ]) {
    const s = base(patch);
    assert.equal(resolveLoopTargetInfo(s, {status: makeStatus(null)}).file, null, `${label}: serverLoop path keeps preview null`);
    const localOnly = makeStatus(null);
    delete localOnly.loop;
    assert.equal(resolveLoopTargetInfo(s, {status: localOnly}).file, null, `${label}: local fallback keeps preview null`);
  }
});
