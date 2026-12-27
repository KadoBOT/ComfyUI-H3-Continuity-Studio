import test from 'node:test';
import assert from 'node:assert/strict';
import {findAll, installDom} from './fake_dom.mjs';

installDom();
const element = Object.getPrototypeOf(document.createElement('div'));
element.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100});
if (!('validity' in element)) Object.defineProperty(element, 'validity', {get: () => ({valid: true})});
element.querySelectorAll ??= () => [];
element.querySelector ??= () => null;
element.setCustomValidity ??= () => {};
element.pause ??= () => {};
element.load ??= () => {};
element.play ??= () => Promise.resolve();

const model = await import('../../web/h3c_timeline_model.mjs');
const {generationText} = await import('../../web/h3c_takes.mjs');
const {TimelineEditor} = await import('../../web/h3c_timeline_editor.mjs');

test('timeline model omits clip-loras-1 when no box has lora_overrides', () => {
  const doc = {version: 1, boxes: [{id: 'b1', frames: 48, seed: 1, prompt: 'Wide.'}]};
  const state = model.parseState(JSON.stringify(doc));
  assert.equal(model.hasClipLoras(state), false);
  const out = JSON.parse(model.serialize(state));
  assert.equal(out.requires, undefined);
  assert.equal(out.boxes[0].lora_overrides, undefined);
});

test('timeline model round-trips lora_overrides and emits clip-loras-1', () => {
  const doc = {
    version: 1,
    requires: ['clip-loras-1'],
    boxes: [{
      id: 'b1',
      frames: 48,
      seed: 1,
      prompt: 'Wide.',
      lora_overrides: [
        {name: 'style.safetensors', strength_model: 0.75, strength_clip: 0.5, enabled: true},
        {name: 'motion.safetensors', strength_model: 0.4, enabled: false},
      ],
    }],
  };
  const state = model.parseState(JSON.stringify(doc));
  assert.equal(model.hasClipLoras(state), true);
  assert.ok(model.requiredFeatures(state).includes('clip-loras-1'));
  const out = JSON.parse(model.serialize(state));
  assert.ok(out.requires.includes('clip-loras-1'));
  assert.deepEqual(out.boxes[0].lora_overrides, [
    {name: 'style.safetensors', strength_model: 0.75, strength_clip: 0.5, enabled: true},
    {name: 'motion.safetensors', strength_model: 0.4, enabled: false},
  ]);
});

test('generationText formats LoRAs with optional CLIP strength', () => {
  const text = generationText({
    models: ['ltx_base.safetensors'],
    loras: [
      {name: 'stack.safetensors', strength: 0.9},
      {name: 'clip_style.safetensors', strength: 0.75, strength_clip: 0.4},
    ],
  });
  assert.match(text, /stack \(0\.9\)/);
  assert.match(text, /clip_style \(0\.75 \/ 0\.4\)/);
});

test('Studio inspector toggles Clip LoRAs on, edits overrides, and toggles off cleanly', async () => {
  const doc = {version: 1, boxes: [{id: 'b1', frames: 48, seed: 1, prompt: 'Wide.'}]};
  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(value) { this.text = value; },
    context: () => 15,
    connected: () => ({images: [], audios: []}),
    viewUrl: (file) => `/view?filename=${file.filename}`,
    listLoras: async () => ['style.safetensors', 'motion.safetensors'],
    changed() {},
  };
  const editor = new TimelineEditor(host);
  assert.equal(editor.loraSection.hidden, false);

  // Toggle Clip LoRAs on -> triggers listLoras and opens section.
  editor.setClipLorasEnabled(true);
  await new Promise((r) => setTimeout(r, 0));
  assert.deepEqual(editor.loraChoices, ['style.safetensors', 'motion.safetensors']);

  // Add a LoRA override and verify serialized JSON includes clip-loras-1.
  const addBtn = findAll(editor.loraBody, (n) => n.tagName === 'BUTTON' && n.textContent.includes('Add LoRA'))[0];
  assert.ok(addBtn, 'Add LoRA button should be rendered');
  addBtn.dispatchEvent({type: 'click', preventDefault() {}, stopPropagation() {}});
  const saved = JSON.parse(host.text);
  assert.ok(saved.requires.includes('clip-loras-1'));
  assert.equal(saved.boxes[0].lora_overrides.length, 1);
  assert.equal(saved.boxes[0].lora_overrides[0].name, 'style.safetensors');

  // Toggle Clip LoRAs off -> clears overrides and drops clip-loras-1.
  editor.setClipLorasEnabled(false);
  const cleared = JSON.parse(host.text);
  assert.equal(cleared.boxes[0].lora_overrides, undefined);
  assert.equal(cleared.requires, undefined);
});
