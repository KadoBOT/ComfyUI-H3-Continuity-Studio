import test from 'node:test';
import assert from 'node:assert/strict';
import { installDom } from './fake_dom.mjs';

installDom();
{
  const proto = Object.getPrototypeOf(document.createElement('div'));
  proto.setCustomValidity ??= () => {};
  proto.checkValidity ??= () => true;
  proto.querySelectorAll ??= () => [];
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', { get: () => ({ valid: true }) });
  proto.click ??= function click() {
    if (!this.disabled) this.dispatchEvent(new Event('click'));
  };
}
const model = await import('../../web/h3c_timeline_model.mjs');
const { TimelineEditor } = await import('../../web/h3c_timeline_editor.mjs');
const { TimelineFace } = await import('../../web/h3c_timeline_face.mjs');
const { computeStudioCapabilities } = await import('../../web/h3c_timeline_sockets.mjs');

const MUTATING_WIDGETS = [
  'h3c_clip_seed',
  'h3c_new_seed',
  'h3c_clip_seed_mode',
  'h3c_clip_frames',
  'h3c_clip_exact',
  'h3c_clip_join',
  'h3c_clip_memory',
  'h3c_clip_refmods',
];

function makeFakeNode() {
  const widgets = [];
  return {
    widgets,
    addWidget(type, name, value, callback, options = {}) {
      const widget = { type, name, value, callback, options: { ...options } };
      widgets.push(widget);
      return widget;
    },
  };
}

function makeEditorAndFace(doc, { context = 39, hasTextGenerator = false, showStory } = {}) {
  let text = typeof doc === 'string' ? doc : JSON.stringify(doc);
  let textGen = hasTextGenerator;
  const writes = [];
  const host = {
    read: () => text,
    write: (next) => {
      writes.push(next);
      text = next;
    },
    context: () => context,
    connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
    viewUrl: (file) => `/view?filename=${file?.filename ?? ''}`,
    watch: () => ({ running: false }),
    runningBox: () => null,
    title: () => 'Test sequence',
    changed() {},
    rendered() {},
    story: () => null,
    hasTextGenerator: () => textGen,
    hasStillImageInput: () => false,
    stillBatch: () => null,
    stillPromptJob: () => null,
    setTextGenerator(next) { textGen = Boolean(next); },
    writes,
  };
  const editor = new TimelineEditor(host);
  const node = makeFakeNode();
  const face = new TimelineFace({
    editor,
    open() {},
    openStory() {},
    ...(showStory !== undefined ? { showStory } : {}),
    renderNext() {},
    renderAll() {},
  });
  face.mountWidgets(node);
  host.rendered = () => face.settings();
  return { host, editor, face, node, writes };
}

test('clipControlState projects empty, normal, read-only, retimed, freeze, and imported clips', () => {
  const empty = model.clipControlState({ version: 1, boxes: [] }, 0, { readOnly: [], context: 39 });
  assert.equal(empty.hasBox, false);
  assert.equal(empty.clip.disabled, true);
  assert.equal(empty.clip.value, 'No clips');
  assert.equal(empty.frames.disabled, true);
  assert.equal(empty.exact.disabled, true);
  assert.equal(empty.seed.disabled, true);

  const state = {
    version: 1,
    prompt: '',
    boxes: [
      { id: 'c1', frames: 73, cut: true, seed: 11, prompt: 'Normal clip.' },
      { id: 'c2', frames: 68, cut: false, seed: 22, seed_mode: 'randomize', prompt: 'Continuing clip.' },
      { id: 'c3', frames: 90, cut: true, speed: 2, reverse: true, audio_pitch_preserve: false, seed: 33, prompt: 'Retimed.' },
      { id: 'c4', frames: 24, exact: true, cut: true, freeze: { source_take: 't1', source_frame: 5, frames: 24 }, seed: 44, prompt: 'Freeze.' },
      { id: 'c5', frames: 120, exact: true, cut: true, imported: true, trim_in: 10, trim_out: 90, seed: 55, prompt: 'Imported.' },
    ],
  };

  const c1 = model.clipControlState(state, 0, { readOnly: [], context: 39 });
  assert.equal(c1.clip.disabled, false);
  assert.equal(c1.clip.value, 'Clip 1');
  assert.equal(c1.frames.value, 73);
  assert.equal(c1.frames.max, 362);
  assert.equal(c1.frames.disabled, false);
  assert.equal(c1.exact.disabled, false);
  assert.equal(c1.join.disabled, true, 'Clip 1 join is always disabled');
  assert.equal(c1.seed.disabled, false);

  const c2 = model.clipControlState(state, 1, { readOnly: [], context: 39 });
  assert.equal(c2.frames.value, 68);
  assert.equal(c2.frames.max, 362 - 39);
  assert.equal(c2.frames.disabled, false);
  assert.equal(c2.join.disabled, false);
  assert.equal(c2.seedMode.value, 'randomize');
  assert.equal(c2.seedMode.label, 'Randomize');

  const c2ReadOnly = model.clipControlState(state, 1, { readOnly: ['future-feature-99'], context: 39 });
  assert.equal(c2ReadOnly.clip.disabled, false, 'Clip selector stays enabled on read-only timelines');
  assert.equal(c2ReadOnly.frames.disabled, true);
  assert.equal(c2ReadOnly.exact.disabled, true);
  assert.equal(c2ReadOnly.join.disabled, true);
  assert.equal(c2ReadOnly.seed.disabled, true);
  assert.equal(c2ReadOnly.newSeed.disabled, true);
  assert.equal(c2ReadOnly.seedMode.disabled, true);
  assert.equal(c2ReadOnly.memory.disabled, true);
  assert.equal(c2ReadOnly.refmods.disabled, true);

  const c3 = model.clipControlState(state, 2, { readOnly: [], context: 39 });
  assert.equal(c3.isRetimed, true);
  assert.equal(c3.frames.value, 90, 'Retimed clip shows renderedFrames');
  assert.equal(c3.visibleFrames, 45);
  assert.equal(c3.frames.disabled, true);
  assert.equal(c3.exact.disabled, true);
  assert.equal(c3.seed.disabled, false);

  const c4 = model.clipControlState(state, 3, { readOnly: [], context: 39 });
  assert.equal(c4.isFreeze, true);
  assert.equal(c4.frames.value, 24);
  assert.equal(c4.frames.disabled, true);
  assert.equal(c4.exact.disabled, true);

  const c5 = model.clipControlState(state, 4, { readOnly: [], context: 39 });
  assert.equal(c5.isImported, true);
  assert.equal(c5.frames.value, 80);
  assert.equal(c5.frames.max, model.IMPORTED_MAX_FRAMES);
  assert.equal(c5.frames.readOnly, true);
  assert.equal(c5.frames.disabled, true);
  assert.equal(c5.exact.disabled, true);
});

test('TimelineFace keeps h3c_clip enabled on read-only requires timelines while disabling all 8 mutating widgets and guarding callbacks', () => {
  const readOnlyDoc = JSON.stringify({
    version: 1,
    prompt: '',
    requires: ['video-layers-99'],
    boxes: [
      { id: 'a', frames: 73, exact: true, cut: true, seed: 101, prompt: 'First.' },
      { id: 'b', frames: 68, cut: false, seed: 202, seed_mode: 'randomize', memory: 'scene', flf_refmods: true, prompt: 'Second.' },
    ],
  });
  const { host, editor, face, writes } = makeEditorAndFace(readOnlyDoc);
  assert.deepEqual(editor.readOnly, ['video-layers-99']);
  assert.equal(writes.length, 0);

  // h3c_clip stays selectable on read-only timelines
  assert.equal(face.controls.h3c_clip.disabled, false);
  assert.equal(face.controls.h3c_clip.options.disabled, false);
  assert.equal(face.controls.h3c_clip.value, 'Clip 1');

  for (const name of MUTATING_WIDGETS) {
    assert.equal(face.controls[name].disabled, true, `${name}.disabled should be true on read-only timeline`);
    assert.equal(face.controls[name].options.disabled, true, `${name}.options.disabled should be true on read-only timeline`);
  }

  // Switching clip via h3c_clip works and updates read-only values
  face.controls.h3c_clip.callback('Clip 2');
  face.settings();
  assert.equal(editor.selected, 1);
  assert.equal(face.controls.h3c_clip.value, 'Clip 2');
  assert.equal(face.controls.h3c_clip_seed.value, '202');
  assert.equal(face.controls.h3c_clip_seed_mode.value, 'Randomize');
  assert.equal(face.controls.h3c_clip_memory.value, 'Same scene');
  assert.equal(face.controls.h3c_clip_refmods.value, true);

  for (const name of MUTATING_WIDGETS) {
    assert.equal(face.controls[name].disabled, true, `${name} remains disabled after selecting Clip 2`);
  }

  // Invoking every mutating callback directly must no-op and preserve saved text byte-for-byte
  const before = host.read();
  face.controls.h3c_clip_seed.callback('999');
  face.controls.h3c_new_seed.callback();
  face.controls.h3c_clip_seed_mode.callback('Fixed');
  face.controls.h3c_clip_frames.callback(107);
  face.controls.h3c_clip_exact.callback(true);
  face.controls.h3c_clip_join.callback('Cut');
  face.controls.h3c_clip_memory.callback('Off');
  face.controls.h3c_clip_refmods.callback(false);

  assert.equal(writes.length, 0, 'Read-only callbacks must not write');
  assert.equal(host.read(), before);
  assert.equal(editor.state.boxes[1].seed, 202);
  assert.equal(editor.state.boxes[1].seed_mode, 'randomize');
  assert.equal(editor.state.boxes[1].frames, 68);
  assert.equal(editor.state.boxes[1].memory, 'scene');
  assert.equal(editor.state.boxes[1].flf_refmods, true);
});

test('TimelineFace and TimelineEditor agree on disabled states and frame values across retimed, freeze, and imported clips without wiping clip edits', () => {
  const doc = {
    version: 1,
    prompt: '',
    boxes: [
      { id: 'norm', frames: 73, cut: true, seed: 1, prompt: 'Standard.' },
      { id: 'retime', frames: 90, cut: true, seed: 2, speed: 2, reverse: true, audio_pitch_preserve: false, prompt: 'Retimed.' },
      { id: 'freeze', frames: 24, exact: true, cut: true, seed: 3, freeze: { source_take: 'take_1', source_frame: 4, frames: 24 }, prompt: 'Freeze.' },
      { id: 'imp', frames: 120, exact: true, cut: true, seed: 4, imported: true, trim_in: 10, trim_out: 90, prompt: 'Imported.' },
    ],
  };
  const { editor, face, writes } = makeEditorAndFace(doc);
  const writesAfterInit = writes.length;

  const assertParity = (label) => {
    editor.renderPromptTab();
    face.settings();
    assert.equal(face.controls.h3c_clip_frames.disabled, editor.framesInput.disabled, `${label}: frames disabled parity`);
    assert.equal(face.controls.h3c_clip_exact.disabled, editor.exactInput.disabled, `${label}: exact disabled parity`);
    assert.equal(String(face.controls.h3c_clip_frames.value), editor.framesInput.value, `${label}: frames value parity`);
    assert.equal(String(face.controls.h3c_clip_frames.options.max), editor.framesInput.max, `${label}: frames max parity`);
    assert.equal(face.controls.h3c_clip_join.disabled, editor.joinSelect.disabled, `${label}: join disabled parity`);
    assert.equal(face.controls.h3c_clip_seed.disabled, editor.seedInput.disabled, `${label}: seed disabled parity`);
    assert.equal(face.controls.h3c_new_seed.disabled, editor.rollSeedButton.disabled, `${label}: newSeed disabled parity`);
    assert.equal(face.controls.h3c_clip_seed_mode.disabled, editor.seedMode.disabled, `${label}: seedMode disabled parity`);
  };

  // 0: Normal clip
  assertParity('normal');
  assert.equal(face.controls.h3c_clip_frames.disabled, false);
  assert.equal(face.controls.h3c_clip_exact.disabled, false);
  assert.equal(face.controls.h3c_clip_frames.value, 73);

  // 1: Retimed clip
  editor.select(1);
  assertParity('retimed');
  assert.equal(face.controls.h3c_clip_frames.value, 90, 'Retimed clip displays renderedFrames');
  assert.equal(face.controls.h3c_clip_frames.disabled, true);
  assert.equal(face.controls.h3c_clip_exact.disabled, true);
  face.controls.h3c_clip_frames.callback(73);
  face.controls.h3c_clip_exact.callback(true);
  assert.equal(writes.length, writesAfterInit, 'Disabled retimed frame/exact callbacks must no-op');
  assert.equal(editor.state.boxes[1].speed, 2);
  assert.equal(editor.state.boxes[1].reverse, true);
  assert.equal(editor.state.boxes[1].audio_pitch_preserve, false);
  assert.equal(editor.state.boxes[1].frames, 90);

  // 2: Freeze clip
  editor.select(2);
  assertParity('freeze');
  assert.equal(face.controls.h3c_clip_frames.value, 24);
  assert.equal(face.controls.h3c_clip_frames.disabled, true);
  assert.equal(face.controls.h3c_clip_exact.disabled, true);
  face.controls.h3c_clip_frames.callback(56);
  face.controls.h3c_clip_exact.callback(false);
  assert.equal(writes.length, writesAfterInit, 'Disabled freeze frame/exact callbacks must no-op');
  assert.deepEqual(editor.state.boxes[2].freeze, { source_take: 'take_1', source_frame: 4, frames: 24 });

  // 3: Imported clip
  editor.select(3);
  assertParity('imported');
  assert.equal(face.controls.h3c_clip_frames.value, 80);
  assert.equal(face.controls.h3c_clip_frames.options.max, model.IMPORTED_MAX_FRAMES);
  assert.equal(face.controls.h3c_clip_frames.disabled, true);
  assert.equal(face.controls.h3c_clip_exact.disabled, true);
  face.controls.h3c_clip_frames.callback(56);
  face.controls.h3c_clip_exact.callback(false);
  assert.equal(writes.length, writesAfterInit, 'Disabled imported frame/exact callbacks must no-op');
  assert.equal(editor.state.boxes[3].imported, true);
  assert.equal(editor.state.boxes[3].trim_in, 10);
  assert.equal(editor.state.boxes[3].trim_out, 90);
});

test('TimelineFace Story button tracks computeStudioCapabilities().showStoryTab and preserves standalone openStory default', () => {
  // Standalone backward compatibility: openStory without showStory stays visible
  const standalone = new TimelineFace({ open() {}, openStory() {} });
  assert.ok(standalone.storyButton);
  assert.equal(standalone.storyButton.hidden, false);

  // Capability-gated face starts hidden when no text_generator and no story data
  const initialDoc = { version: 1, prompt: '', boxes: [{ id: 'b1', frames: 56, cut: true, prompt: 'Opening.' }] };
  const { host, editor, face } = makeEditorAndFace(initialDoc, {
    hasTextGenerator: false,
    showStory: false,
  });
  const syncFromCapabilities = () => {
    const showStory = computeStudioCapabilities(host, editor.state).showStoryTab;
    face.update({
      summary: '1 clip',
      progress: '',
      allLabel: '▶ Render',
      canRender: true,
      showStory,
    });
  };

  syncFromCapabilities();
  assert.equal(face.storyButton.hidden, true, 'Story button hidden without text_generator or story data');

  // Wiring a text_generator reveals the Story button immediately
  host.setTextGenerator(true);
  syncFromCapabilities();
  assert.equal(face.storyButton.hidden, false, 'Story button appears when text_generator connects');

  // Unwiring hides it again
  host.setTextGenerator(false);
  syncFromCapabilities();
  assert.equal(face.storyButton.hidden, true, 'Story button hides when text_generator disconnects');

  // Loading saved story data reveals the Story button even without a wired text_generator
  editor.state.story = { title: 'The Overpass', premise: 'A quiet night.' };
  syncFromCapabilities();
  assert.equal(face.storyButton.hidden, false, 'Story button appears when saved story data is present');

  // Removing story data hides it again
  delete editor.state.story;
  syncFromCapabilities();
  assert.equal(face.storyButton.hidden, true, 'Story button hides again when story data is absent');
});

test('TimelineFace mutating widgets still commit edits normally on standard editable clips', () => {
  const doc = {
    version: 1,
    prompt: '',
    boxes: [
      { id: 'c1', frames: 73, cut: true, seed: 7, prompt: 'First.' },
      { id: 'c2', frames: 68, cut: false, seed: 8, prompt: 'Second.' },
    ],
  };
  const { editor, face, writes } = makeEditorAndFace(doc);
  const writesBefore = writes.length;

  editor.select(1);
  face.settings();
  assert.equal(face.controls.h3c_clip_frames.disabled, false);
  assert.equal(face.controls.h3c_clip_exact.disabled, false);
  assert.equal(face.controls.h3c_clip_join.disabled, false);
  assert.equal(face.controls.h3c_clip_memory.disabled, false);

  face.controls.h3c_clip_exact.callback(true);
  face.controls.h3c_clip_frames.callback(80);
  face.controls.h3c_clip_memory.callback('Same scene');
  face.controls.h3c_clip_seed_mode.callback('Randomize');

  assert.ok(writes.length > writesBefore, 'Standard editable clip widgets commit changes');
  assert.equal(editor.state.boxes[1].exact, true);
  assert.equal(editor.state.boxes[1].frames, 80);
  assert.equal(editor.state.boxes[1].memory, 'scene');
  assert.equal(editor.state.boxes[1].seed_mode, 'randomize');
});

test('computeStudioCapabilities handles TimelineHost-style data-property stillPromptJob without throwing', () => {
  const emptyState = { version: 1, prompt: '', boxes: [{ id: 'b1', frames: 56, cut: true, prompt: 'Opening.' }] };
  const timelineHostLike = {
    connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
    story: () => null,
    hasTextGenerator: () => false,
    hasTextAi: () => false,
    hasStillImageInput: () => false,
    stillBatch: () => null,
    stillPromptJob: { starting: true },
  };

  const startingCaps = computeStudioCapabilities(timelineHostLike, emptyState);
  assert.equal(startingCaps.activeStillJob, true);
  assert.equal(startingCaps.showStillsControls, true);
  assert.equal(startingCaps.showStoryTab, false);

  timelineHostLike.stillPromptJob = { id: 'prep-job-42' };
  const runningCaps = computeStudioCapabilities(timelineHostLike, emptyState);
  assert.equal(runningCaps.activeStillJob, true);
  assert.equal(runningCaps.showStillShotsTab, true);

  timelineHostLike.stillPromptJob = null;
  const idleCaps = computeStudioCapabilities(timelineHostLike, emptyState);
  assert.equal(idleCaps.activeStillJob, false);
  assert.equal(idleCaps.showStillsControls, false);
});

test('TimelineFace commits node-face edits even when editor.activeTab differs and hidden tab DOM disabled flags are stale', () => {
  const doc = {
    version: 1,
    prompt: '',
    boxes: [
      { id: 'c1', frames: 73, cut: true, seed: 11, speed: 2.0, prompt: 'Retimed clip 0.' },
      { id: 'c2', frames: 68, cut: false, seed: 22, prompt: 'Editable clip 1.' },
    ],
  };
  const { editor, face } = makeEditorAndFace(doc);

  // Clip 0 is selected on the 'prompt' tab: joinSelect, framesInput, exactInput are all disabled.
  editor.activeTab = 'prompt';
  editor.render();
  assert.equal(editor.joinSelect.disabled, true);
  assert.equal(editor.framesInput.disabled, true);
  assert.equal(editor.exactInput.disabled, true);

  // Simulate stale rollSeedButton.disabled and switch to 'box' tab so prompt tab controls are not re-rendered.
  editor.rollSeedButton.disabled = true;
  editor.activeTab = 'box';
  editor.render();

  // Select clip 1 via the node face while activeTab === 'box': prompt tab DOM stays stale.
  face.controls.h3c_clip.callback('Clip 2');
  face.settings();
  assert.equal(editor.selected, 1);
  assert.equal(editor.joinSelect.disabled, true, 'Prompt-tab joinSelect remains stale while on box tab');
  assert.equal(editor.framesInput.disabled, true, 'Prompt-tab framesInput remains stale while on box tab');
  assert.equal(editor.exactInput.disabled, true, 'Prompt-tab exactInput remains stale while on box tab');
  assert.equal(face.controls.h3c_clip_join.disabled, false);
  assert.equal(face.controls.h3c_clip_frames.disabled, false);
  assert.equal(face.controls.h3c_clip_exact.disabled, false);
  assert.equal(face.controls.h3c_new_seed.disabled, false);

  face.controls.h3c_clip_join.callback('Cut');
  face.controls.h3c_clip_exact.callback(true);
  face.controls.h3c_clip_frames.callback(85);
  const seedBeforeRoll = editor.state.boxes[1].seed;
  face.controls.h3c_new_seed.callback();

  assert.equal(editor.state.boxes[1].cut, true, 'h3c_clip_join edit must not be dropped when activeTab is box');
  assert.equal(editor.state.boxes[1].exact, true, 'h3c_clip_exact edit must not be dropped when activeTab is box');
  assert.equal(editor.state.boxes[1].frames, 85, 'h3c_clip_frames edit must not be dropped when activeTab is box');
  assert.notEqual(editor.state.boxes[1].seed, seedBeforeRoll, 'h3c_new_seed must not be dropped when rollSeedButton.disabled is stale');

  // Also test the reverse: activeTab === 'prompt' with stale refmodFramesInput.disabled === true (from box tab).
  editor.refmodFramesInput.disabled = true;
  editor.activeTab = 'prompt';
  editor.render();
  face.settings();
  assert.equal(editor.refmodFramesInput.disabled, true, 'Box-tab refmodFramesInput remains stale while on prompt tab');
  face.controls.h3c_clip_refmods.callback(true);
  assert.equal(editor.state.boxes[1].flf_refmods, true, 'h3c_clip_refmods edit must not be dropped when activeTab is prompt');
});

test('TimelineEditor exactInput, framesInput, and lengthSettings listeners guard retimed, freeze, and imported clips', () => {
  const doc = {
    version: 1,
    prompt: '',
    boxes: [
      { id: 'c1', frames: 124, cut: true, speed: 2.0, reverse: true, audio_pitch_preserve: false, prompt: 'Retimed.' },
      { id: 'c2', frames: 24, exact: true, cut: true, freeze: { source_take: 'take_1', source_frame: 4, frames: 24 }, prompt: 'Freeze.' },
      { id: 'c3', frames: 100, cut: true, imported: true, source_video: 'clip.mp4', trim_in: 10, trim_out: 90, prompt: 'Imported.' },
    ],
  };
  const { editor, writes } = makeEditorAndFace(doc);
  const writesBefore = writes.length;

  // Retimed clip
  editor.select(0);
  editor.exactInput.checked = true;
  editor.exactInput.dispatchEvent(new Event('change'));
  editor.framesInput.value = '56';
  editor.framesInput.dispatchEvent(new Event('change'));
  editor.lengthSettings.onToggle(true);
  assert.equal(writes.length, writesBefore, 'Retimed clip listeners must no-op');
  assert.equal(editor.state.boxes[0].frames, 124);
  assert.equal(editor.state.boxes[0].speed, 2.0);
  assert.equal(editor.state.boxes[0].reverse, true);
  assert.equal(editor.state.boxes[0].audio_pitch_preserve, false);
  assert.equal(Boolean(editor.state.boxes[0].exact), false);

  // Freeze clip
  editor.select(1);
  editor.exactInput.checked = true;
  editor.exactInput.dispatchEvent(new Event('change'));
  editor.framesInput.value = '56';
  editor.framesInput.dispatchEvent(new Event('change'));
  editor.lengthSettings.onToggle(true);
  assert.equal(writes.length, writesBefore, 'Freeze clip listeners must no-op');
  assert.equal(editor.state.boxes[1].frames, 24);
  assert.deepEqual(editor.state.boxes[1].freeze, { source_take: 'take_1', source_frame: 4, frames: 24 });
  assert.equal(Boolean(editor.state.boxes[1].exact), true);

  // Imported clip
  editor.select(2);
  editor.exactInput.checked = true;
  editor.exactInput.dispatchEvent(new Event('change'));
  editor.framesInput.value = '56';
  editor.framesInput.dispatchEvent(new Event('change'));
  editor.lengthSettings.onToggle(true);
  assert.equal(writes.length, writesBefore, 'Imported clip listeners must no-op');
  assert.equal(editor.state.boxes[2].imported, true);
  assert.equal(editor.state.boxes[2].trim_in, 10);
  assert.equal(editor.state.boxes[2].trim_out, 90);
});

