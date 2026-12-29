import test from 'node:test';
import assert from 'node:assert/strict';

import {
  buildStarterTimelineBoxes,
  getStarterTemplate,
  listStarterTemplates,
} from '../../web/h3c_starter_templates.mjs';
import {freshProject} from '../../web/h3c_new_project.mjs';
import {parseJSON} from '../../web/h3c_project.mjs';
import {
  FEATURE as STRUCTURED_PROMPTS_FEATURE,
  lintPromptSpec,
} from '../../web/h3c_prompt_spec.mjs';
import {Studio} from '../../web/h3c_studio.mjs';
import {visibleFrames} from '../../web/h3c_timeline_model.mjs';

test('starter template catalog exposes 3 offline multi-clip templates with valid structured prompts', () => {
  const templates = listStarterTemplates();
  assert.equal(templates.length, 3);
  const ids = templates.map(t => t.id);
  assert.deepEqual(ids, ['broll-sequence', 'product-showcase', 'two-shot-dialogue']);

  for (const tpl of templates) {
    assert.equal(getStarterTemplate(tpl.id)?.id, tpl.id);
    const built = buildStarterTimelineBoxes(tpl.id);
    assert.ok(built);
    assert.deepEqual(built.requires, [STRUCTURED_PROMPTS_FEATURE]);
    assert.equal(built.boxes.length, tpl.clipCount);
    for (let i = 0; i < built.boxes.length; i++) {
      const box = built.boxes[i];
      assert.ok(box.id);
      assert.ok(box.frames > 0);
      assert.equal(box.prompt_spec.version, 1);
      assert.deepEqual(lintPromptSpec(box.prompt_spec), []);
      assert.ok(box.prompt.trim().length > 0);
      if (i > 0) assert.equal(box.cut, true);
      if ((tpl.clips[i].spec?.shot?.dialogue?.length ?? 0) > 0) {
        assert.equal(box.dialogue, 'manual');
      }
    }
  }
});

test('freshProject creates blank timeline by default and populates starter sequence when starterTemplateId is provided', () => {
  const existing = JSON.stringify({
    version: 1,
    prompt: 'old',
    boxes: [{id: 'old1', frames: 73, prompt: 'old clip'}],
    pictures: [{id: 'img1'}],
  });

  // Backwards-compatible blank project
  const blank = freshProject(existing, 'Blank Test');
  const blankDoc = parseJSON(blank.timeline);
  assert.equal(blankDoc.boxes.length, 0);
  assert.deepEqual(blankDoc.pictures, [{id: 'img1'}]);
  assert.equal(blankDoc.story.title, 'Blank Test');

  // Starter template project
  const fromTpl = freshProject(existing, 'Product Launch', {starterTemplateId: 'product-showcase'});
  const tplDoc = parseJSON(fromTpl.timeline);
  assert.equal(tplDoc.boxes.length, 3);
  assert.deepEqual(tplDoc.requires, [STRUCTURED_PROMPTS_FEATURE]);
  assert.deepEqual(tplDoc.pictures, [{id: 'img1'}]);
  assert.equal(tplDoc.story.title, 'Product Launch');
  assert.equal(tplDoc.boxes[0].prompt_spec.version, 1);
  assert.ok(tplDoc.boxes[0].prompt.includes('[Describe your product'));

  // Dialogue template includes editable dialogue entries with dialogue='manual'
  const dialogue = freshProject(existing, '', {starterTemplateId: 'two-shot-dialogue'});
  const dialogueDoc = parseJSON(dialogue.timeline);
  assert.equal(dialogueDoc.boxes.length, 2);
  assert.equal(dialogueDoc.boxes[0].prompt_spec.shots[0].dialogue.length, 1);
  assert.equal(dialogueDoc.boxes[1].prompt_spec.shots[0].dialogue.length, 1);
  assert.equal(dialogueDoc.boxes[0].dialogue, 'manual');
  assert.equal(dialogueDoc.boxes[1].dialogue, 'manual');
});

test('Studio.applyStarterTemplate snaps cut clips onto 17k+5 grid and avoids overlaps in linear and tracks modes', () => {
  const makeHarness = (state) => {
    let committed = 0;
    const editor = {
      state,
      selected: 0,
      selectionAnchor: 0,
      selectedIds: new Set(),
      readOnly: [],
      statusOf: () => ({state: 'idle'}),
      commit: () => { committed++; },
      focusClipPrompt: () => {},
    };
    const fakeStudio = {
      host: {editor, context: () => 39, undoStep: () => {}},
      inspect: () => {},
    };
    return {
      editor,
      apply: (id) => Studio.prototype.applyStarterTemplate.call(fakeStudio, id),
      get committed() { return committed; },
    };
  };

  // Linear mode: broll-sequence (90, 73 cut, 90 cut)
  const linear = makeHarness({prompt: '', boxes: []});
  assert.equal(linear.apply('broll-sequence'), true);
  assert.equal(linear.editor.state.boxes.length, 3);
  assert.deepEqual(linear.editor.state.boxes.map(b => b.frames), [90, 73, 90]);
  assert.deepEqual(linear.editor.state.boxes.map(b => Boolean(b.cut)), [false, true, true]);
  assert.equal(linear.committed, 1);

  // Tracks mode: broll-sequence (no overlaps, exact 17k+5 lengths)
  const multiTrack = makeHarness({
    prompt: '',
    tracks: [{id: 'v1', type: 'video', name: 'V1'}],
    boxes: [],
  });
  assert.equal(multiTrack.apply('broll-sequence'), true);
  const tBoxes = multiTrack.editor.state.boxes;
  assert.equal(tBoxes.length, 3);
  assert.deepEqual(tBoxes.map(b => b.frames), [90, 73, 90]);
  assert.deepEqual(tBoxes.map(b => Boolean(b.cut)), [true, true, true]);
  for (let i = 0; i < tBoxes.length - 1; i++) {
    const end = (tBoxes[i].start ?? 0) + visibleFrames(multiTrack.editor.state, i);
    assert.ok((tBoxes[i + 1].start ?? 0) >= end, `Clip ${i + 1} overlapped clip ${i}`);
  }

  // Tracks mode: two-shot-dialogue sets dialogue='manual' and preserves 107/107 frames
  const dialogueTracks = makeHarness({
    prompt: '',
    tracks: [{id: 'v1', type: 'video', name: 'V1'}],
    boxes: [],
  });
  assert.equal(dialogueTracks.apply('two-shot-dialogue'), true);
  const dBoxes = dialogueTracks.editor.state.boxes;
  assert.equal(dBoxes.length, 2);
  assert.deepEqual(dBoxes.map(b => b.frames), [107, 107]);
  assert.equal(dBoxes[0].dialogue, 'manual');
  assert.equal(dBoxes[1].dialogue, 'manual');
  assert.ok((dBoxes[1].start ?? 0) >= (dBoxes[0].start ?? 0) + visibleFrames(dialogueTracks.editor.state, 0));
});
