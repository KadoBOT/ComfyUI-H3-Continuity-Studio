import test from 'node:test';
import assert from 'node:assert/strict';
import { installDom, findAll } from './fake_dom.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
import { TimelineEditor } from '../../web/h3c_timeline_editor.mjs';
import { TimelineFace } from '../../web/h3c_timeline_face.mjs';
import { createEmptyPromptSpec } from '../../web/h3c_prompt_spec.mjs';

installDom();

function makeEditor({ triggerWords = { wired: false, sourceTitle: '', tokens: '', tokensSource: null }, rawPrompt = false } = {}) {
  let currentTriggerWords = triggerWords;
  const spec = createEmptyPromptSpec();
  spec.style = 'Warm hand-painted animation.';
  spec.shots[0].action_chain.primary_action = 'A traveler steps into a rain-slicked alley.';

  const state = model.parseState(JSON.stringify({
    prompt: '',
    requires: ['prompt-spec-1'],
    boxes: [{ id: 'a', frames: 124, exact: true, seed: 1, cut: true, prompt: '', prompt_spec: spec }],
  }));

  const host = {
    context: () => 39,
    connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
    hasTextAi: () => false,
    aiSettingsChecked: () => true,
    refreshTextAiStatus: () => Promise.resolve(false),
    triggerWordsInfo: () => currentTriggerWords,
  };

  const editor = Object.assign(Object.create(TimelineEditor.prototype), {
    state,
    selected: 0,
    picked: null,
    rawPrompt,
    host,
    sectionMarks: [],
    frameImages: { root: document.createElement('div'), target: { kind: 'shot', shot: 1 }, open() {}, destroy() {} },
    replacements: { close() {}, destroy() {} },
    cast: { changed() {}, destroy() {} },
    card: { hide() {} },
    selectedShot: 1,
    activeTab: 'prompt',
    previewsEl: document.createElement('div'),
    structureEl: document.createElement('div'),
    sectionsButton: document.createElement('button'),
    rawButton: document.createElement('button'),
    promptEl: document.createElement('textarea'),
    promptMarks: { root: document.createElement('div'), render() {}, destroy() {} },
    rawPromptEl: document.createElement('div'),
    video() { return this.state.boxes[this.selected]; },
    box() { return this.video(); },
    pickedLayer: () => null,
    pickedInfo: () => ({ tags: [] }),
    referenceOptions: () => [],
    connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
    connectedSets: () => ({ images: new Set(), audios: new Set(), videos: new Set(), video_audios: new Set() }),
    runsFlf: () => false,
    fillStill() {},
    shotSplit: () => document.createElement('div'),
    savedStills: () => document.createElement('div'),
    flushTyping() {},
  });
  Object.defineProperty(editor, 'readOnly', { value: [], configurable: true });
  editor.promptMarks.root.append(editor.promptEl);
  editor.rawPromptEl.append(editor.promptMarks.root);

  return {
    editor,
    setTriggerWords(next) {
      currentTriggerWords = next;
    },
  };
}

test('Studio hides all trigger-word indicators when trigger_words socket is unwired', () => {
  const { editor } = makeEditor({ rawPrompt: true });
  editor.renderPrompt();
  const rawNotice = findAll(editor.rawPromptEl, (el) => el.className === 'h3ct-trigger-notice')[0];
  assert.ok(rawNotice);
  assert.equal(rawNotice.hidden, true);
  assert.equal(findAll(editor.promptMarks.root, (el) => el.className === 'h3ct-trigger-notice').length, 0);

  editor.rawPrompt = false;
  editor.renderPrompt();
  const structuredNotice = findAll(editor.structureEl, (el) => el.className === 'h3pf-trigger-notice')[0];
  assert.ok(structuredNotice);
  assert.equal(structuredNotice.hidden, true);
});

test('Studio shows read-only Trigger words notice in compiled banner and structured header when wired without mutating Timeline JSON', () => {
  const { editor, setTriggerWords } = makeEditor({
    rawPrompt: true,
    triggerWords: {
      wired: true,
      sourceTitle: 'Lora Loader (LoraManager)',
      tokens: 'watercolor_fx, ink_outline',
      tokensSource: 'static',
    },
  });
  const beforeJson = model.serialize(editor.state);

  editor.renderPrompt();
  const rawNotice = findAll(editor.rawPromptEl, (el) => el.className === 'h3ct-trigger-notice')[0];
  assert.ok(rawNotice);
  assert.equal(rawNotice.hidden, false);
  assert.equal(findAll(editor.promptMarks.root, (el) => el.className === 'h3ct-trigger-notice').length, 0);
  assert.match(rawNotice.textContent, /Trigger words/);
  assert.match(rawNotice.textContent, /Lora Loader \(LoraManager\)/);
  assert.match(rawNotice.textContent, /watercolor_fx, ink_outline/);
  assert.match(rawNotice.textContent, /injected at render time without changing saved Timeline JSON/);
  // Compiled textarea itself does not mutate or bake in trigger words
  assert.doesNotMatch(editor.promptEl.value, /watercolor_fx/);
  assert.equal(model.serialize(editor.state), beforeJson);

  // Switch to structured Sections header
  editor.rawPrompt = false;
  editor.renderPrompt();
  assert.equal(rawNotice.hidden, true);
  const structuredNotice = findAll(editor.structureEl, (el) => el.className === 'h3pf-trigger-notice')[0];
  assert.ok(structuredNotice);
  assert.equal(structuredNotice.hidden, false);
  assert.match(structuredNotice.textContent, /Trigger words/);
  assert.match(structuredNotice.textContent, /Lora Loader \(LoraManager\)/);
  assert.match(structuredNotice.textContent, /watercolor_fx, ink_outline/);

  // Last-rendered tokens wording
  setTriggerWords({
    wired: true,
    sourceTitle: 'Lora Loader (LoraManager)',
    tokens: 'oil_paint',
    tokensSource: 'last_rendered',
  });
  editor._syncTriggerWordsNotice();
  assert.match(structuredNotice.textContent, /last rendered: oil_paint/);

  // Runtime-only (no static or last-rendered tokens yet)
  setTriggerWords({
    wired: true,
    sourceTitle: 'Lora Loader (LoraManager)',
    tokens: '',
    tokensSource: 'runtime',
  });
  editor._syncTriggerWordsNotice();
  assert.equal(structuredNotice.hidden, false);
  assert.match(structuredNotice.textContent, /Wired from Lora Loader \(LoraManager\) — injected at render time/);

  // Disconnecting trigger_words removes both indicators immediately
  setTriggerWords({ wired: false, sourceTitle: '', tokens: '', tokensSource: null });
  editor.renderPrompt();
  assert.equal(structuredNotice.hidden, true);
  editor.rawPrompt = true;
  editor.renderPrompt();
  assert.equal(rawNotice.hidden, true);
});

test('TimelineFace optional sockets widget tooltip mentions trigger-word sockets', () => {
  const widgets = [];
  const fakeNode = {
    addWidget(type, name, value, callback, options) {
      const widget = { type, name, value, callback, options: { ...options } };
      widgets.push(widget);
      return widget;
    },
  };
  const fakeEditor = {
    state: { boxes: [] },
    selected: 0,
    box: () => null,
    boxRenderButton: { disabled: false },
    seedInput: { validationMessage: '' },
    framesInput: { max: 362 },
    refmodFramesField: { title: '' },
    host: {},
  };
  const face = new TimelineFace({ editor: fakeEditor });
  face.mountWidgets(fakeNode, {
    optionalSockets: () => false,
    onToggleOptionalSockets: () => {},
  });
  const optWidget = widgets.find((w) => w.name === 'h3c_optional_sockets');
  assert.ok(optWidget);
  assert.match(optWidget.options.tooltip, /trigger-word/i);
});
