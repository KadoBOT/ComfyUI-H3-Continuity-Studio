import test from 'node:test';
import assert from 'node:assert/strict';

import {
  buildStarterClipSpec,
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

const FORBIDDEN_PLACEHOLDERS = ['[Describe', '[Speaker', 'Replace this line'];

test('starter template catalog exposes 3 offline multi-clip templates with concrete prompts and continuing 17k joins', () => {
  const templates = listStarterTemplates();
  assert.equal(templates.length, 3);
  const ids = templates.map(t => t.id);
  assert.deepEqual(ids, ['broll-sequence', 'product-showcase', 'two-shot-dialogue']);

  for (const tpl of templates) {
    assert.equal(getStarterTemplate(tpl.id)?.id, tpl.id);
    assert.ok(typeof tpl.joinLabel === 'string' && tpl.joinLabel.length > 0, `${tpl.id} has joinLabel`);
    assert.ok(typeof tpl.joinSummary === 'string' && tpl.joinSummary.length > 0, `${tpl.id} has joinSummary`);

    const built = buildStarterTimelineBoxes(tpl.id);
    assert.ok(built);
    assert.deepEqual(built.requires, [STRUCTURED_PROMPTS_FEATURE]);
    assert.equal(built.boxes.length, tpl.clipCount);

    let continuingFollowUps = 0;
    for (let i = 0; i < built.boxes.length; i++) {
      const box = built.boxes[i];
      const clipDef = tpl.clips[i];
      const {prompt} = buildStarterClipSpec(clipDef);
      assert.ok(box.id);
      assert.ok(box.frames > 0);
      assert.equal(box.prompt_spec.version, 1);
      assert.deepEqual(lintPromptSpec(box.prompt_spec), []);
      assert.ok(box.prompt.trim().length > 0);
      for (const token of FORBIDDEN_PLACEHOLDERS) {
        assert.equal(prompt.includes(token), false, `${tpl.id} clip ${i + 1} prompt must not include ${token}`);
        assert.equal(box.prompt.includes(token), false, `${tpl.id} clip ${i + 1} box.prompt must not include ${token}`);
      }
      if (i === 0 || box.cut === true) {
        assert.equal(box.frames % 17, 5, `${tpl.id} clip ${i + 1} must be on 17k+5 grid`);
      } else {
        assert.equal(box.cut, false, `${tpl.id} clip ${i + 1} continuing clip must set cut: false`);
        assert.equal(box.frames % 17, 0, `${tpl.id} clip ${i + 1} continuing clip must be on 17k grid`);
        continuingFollowUps++;
      }
      if ((clipDef.spec?.shot?.dialogue?.length ?? 0) > 0) {
        assert.equal(box.dialogue, 'manual');
      }
    }
    assert.ok(continuingFollowUps >= 1, `${tpl.id} must include at least one continuing follow-up clip`);
  }
});

test('freshProject creates blank timeline by default and populates concrete continuing starter sequence when starterTemplateId is provided', () => {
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

  // Starter template project (Product Showcase: 90 fresh, 85 continue, 85 continue)
  const fromTpl = freshProject(existing, 'Product Launch', {starterTemplateId: 'product-showcase'});
  const tplDoc = parseJSON(fromTpl.timeline);
  assert.equal(tplDoc.boxes.length, 3);
  assert.deepEqual(tplDoc.requires, [STRUCTURED_PROMPTS_FEATURE]);
  assert.deepEqual(tplDoc.pictures, [{id: 'img1'}]);
  assert.equal(tplDoc.story.title, 'Product Launch');
  assert.equal(tplDoc.boxes[0].prompt_spec.version, 1);
  assert.deepEqual(tplDoc.boxes.map(b => b.frames), [90, 85, 85]);
  assert.deepEqual(tplDoc.boxes.map(b => b.cut), [false, false, false]);
  assert.ok(tplDoc.boxes[0].prompt.includes('ceramic pour-over coffee kettle'));
  for (const box of tplDoc.boxes) {
    for (const token of FORBIDDEN_PLACEHOLDERS) {
      assert.equal(box.prompt.includes(token), false);
    }
  }

  // Dialogue template includes concrete dialogue entries with dialogue='manual' and continuing Clip 2
  const dialogue = freshProject(existing, '', {starterTemplateId: 'two-shot-dialogue'});
  const dialogueDoc = parseJSON(dialogue.timeline);
  assert.equal(dialogueDoc.boxes.length, 2);
  assert.deepEqual(dialogueDoc.boxes.map(b => b.frames), [107, 102]);
  assert.deepEqual(dialogueDoc.boxes.map(b => b.cut), [false, false]);
  assert.equal(dialogueDoc.boxes[0].prompt_spec.shots[0].dialogue.length, 1);
  assert.equal(dialogueDoc.boxes[1].prompt_spec.shots[0].dialogue.length, 1);
  assert.equal(dialogueDoc.boxes[0].dialogue, 'manual');
  assert.equal(dialogueDoc.boxes[1].dialogue, 'manual');
  assert.equal(dialogueDoc.boxes[0].prompt_spec.shots[0].dialogue[0].text.includes('Replace this line'), false);
  assert.equal(dialogueDoc.boxes[1].prompt_spec.shots[0].dialogue[0].text.includes('Replace this line'), false);
});

test('Studio.applyStarterTemplate preserves 17k continuing joins and 17k+5 cuts without overlaps in linear and tracks modes', () => {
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

  // Linear mode: broll-sequence (90 fresh, 85 continue, 73 cut)
  const linear = makeHarness({prompt: '', boxes: []});
  assert.equal(linear.apply('broll-sequence'), true);
  assert.equal(linear.editor.state.boxes.length, 3);
  assert.deepEqual(linear.editor.state.boxes.map(b => b.frames), [90, 85, 73]);
  assert.deepEqual(linear.editor.state.boxes.map(b => Boolean(b.cut)), [false, false, true]);
  assert.equal(linear.committed, 1);

  // Tracks mode: broll-sequence (no overlaps, exact 17k+5 / 17k / 17k+5 lengths)
  const multiTrack = makeHarness({
    prompt: '',
    tracks: [{id: 'v1', type: 'video', name: 'V1'}],
    boxes: [],
  });
  assert.equal(multiTrack.apply('broll-sequence'), true);
  const tBoxes = multiTrack.editor.state.boxes;
  assert.equal(tBoxes.length, 3);
  assert.deepEqual(tBoxes.map(b => b.frames), [90, 85, 73]);
  assert.deepEqual(tBoxes.map(b => Boolean(b.cut)), [true, false, true]);
  for (let i = 0; i < tBoxes.length - 1; i++) {
    const end = (tBoxes[i].start ?? 0) + visibleFrames(multiTrack.editor.state, i);
    assert.ok((tBoxes[i + 1].start ?? 0) >= end, `Clip ${i + 1} overlapped clip ${i}`);
  }

  // Tracks mode: two-shot-dialogue sets dialogue='manual' and preserves 107/102 continuing frames
  const dialogueTracks = makeHarness({
    prompt: '',
    tracks: [{id: 'v1', type: 'video', name: 'V1'}],
    boxes: [],
  });
  assert.equal(dialogueTracks.apply('two-shot-dialogue'), true);
  const dBoxes = dialogueTracks.editor.state.boxes;
  assert.equal(dBoxes.length, 2);
  assert.deepEqual(dBoxes.map(b => b.frames), [107, 102]);
  assert.deepEqual(dBoxes.map(b => Boolean(b.cut)), [true, false]);
  assert.equal(dBoxes[0].dialogue, 'manual');
  assert.equal(dBoxes[1].dialogue, 'manual');
  assert.ok((dBoxes[1].start ?? 0) >= (dBoxes[0].start ?? 0) + visibleFrames(dialogueTracks.editor.state, 0));
});
