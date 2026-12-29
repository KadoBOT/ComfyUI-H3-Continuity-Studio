import test from 'node:test';
import assert from 'node:assert/strict';

import {
  buildStarterTimelineBoxes,
  getStarterTemplate,
  listStarterTemplates,
} from '../../web/h3c_starter_templates.mjs';
import {freshProject} from '../../web/h3c_new_project.mjs';
import {parseJSON} from '../../web/h3c_project.mjs';
import {FEATURE as STRUCTURED_PROMPTS_FEATURE} from '../../web/h3c_prompt_spec.mjs';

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
      assert.ok(box.prompt.trim().length > 0);
      if (i > 0) assert.equal(box.cut, true);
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

  // Dialogue template includes editable dialogue entries
  const dialogue = freshProject(existing, '', {starterTemplateId: 'two-shot-dialogue'});
  const dialogueDoc = parseJSON(dialogue.timeline);
  assert.equal(dialogueDoc.boxes.length, 2);
  assert.equal(dialogueDoc.boxes[0].prompt_spec.shots[0].dialogue.length, 1);
  assert.equal(dialogueDoc.boxes[1].prompt_spec.shots[0].dialogue.length, 1);
});
