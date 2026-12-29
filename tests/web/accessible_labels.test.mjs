import test from 'node:test';
import assert from 'node:assert/strict';
import {findAll, installDom} from './fake_dom.mjs';

installDom();
const proto = Object.getPrototypeOf(document.createElement('div'));
proto.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100});
if (!('validity' in proto)) Object.defineProperty(proto, 'validity', {get: () => ({valid: true})});
proto.querySelectorAll ??= () => [];
proto.querySelector ??= () => null;
proto.setCustomValidity ??= () => {};
proto.pause ??= () => {};
proto.load ??= () => {};
proto.play ??= () => Promise.resolve();

const {TimelineEditor} = await import('../../web/h3c_timeline_editor.mjs');
const {CastPage} = await import('../../web/h3c_cast.mjs');
const {ReferencePreparationPanel} = await import('../../web/h3c_reference_preparation.mjs');
const {formHarness} = await import('./prompt_form_fixture.mjs');

function openTab(h, name) {
  const tab = findAll(h.panel.root, (n) => n.tagName === 'BUTTON' && n.getAttribute('role') === 'tab' && n.textContent.startsWith(name))[0];
  assert.ok(tab, `expected ${name} tab`);
  tab.click();
}

// Computes visible text excluding aria-hidden="true" and hidden nodes (mirroring AccName visible-label content).
function visibleLabel(node) {
  if (!node) return '';
  if (node.nodeType === 3) return node.data ?? '';
  if (node.hidden || node.getAttribute?.('aria-hidden') === 'true') return '';
  return (node.childNodes ?? []).map(visibleLabel).join(' ').replace(/\s+/g, ' ').trim();
}

function assertLabelInName(button, expectedVisible, expectedDescription) {
  assert.equal(button.getAttribute('aria-label'), null, 'visible-text button must not override accessible name with aria-label');
  const visible = visibleLabel(button);
  assert.equal(visible, expectedVisible);
  assert.equal(button.getAttribute('aria-description'), expectedDescription);
}

test('TimelineEditor Shots target buttons and stills strip satisfy SC 2.5.3 and hide decorative symbols', () => {
  const doc = {
    version: 1,
    prompt: '',
    boxes: [
      {
        id: 'b1',
        frames: 90,
        exact: true,
        prompt: 'Wide shot.',
        seed: 1,
        cut: true,
        layers: [{id: 'b1v1', seed: 2, prompt: 'Close.', first: '', last: '', previews: [], memory: 'off', memories: [], dialogue: 'cues'}],
        switch: {cuts: [{at: 27, to: 'b1v1'}], fade: 6, sound: 'screen'},
      },
      {id: 'b2', frames: 48, exact: true, prompt: 'Continue.', seed: 3, cut: false},
    ],
  };
  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(value) { this.text = value; },
    context: () => 39,
    connected: () => ({images: [], audios: []}),
    viewUrl: (file) => `/view?filename=${file.filename}`,
    changed() {},
  };
  const editor = new TimelineEditor(host);

  // Shots tab target buttons
  editor.setTab('still');
  const targets = findAll(editor.stripEl, (n) => n.classList?.contains('h3ct-target'));
  assert.ok(targets.length >= 2);
  const firstTarget = targets.find((n) => n.dataset.target === 'first');
  const lastTarget = targets.find((n) => n.dataset.target === 'last');
  assertLabelInName(firstTarget, 'First Add', 'First image, frame 0');
  assertLabelInName(lastTarget, 'Last → Clip 2 First', 'Last image, frame 89');

  for (const symbol of findAll(editor.stripEl, (n) => n.classList?.contains('h3ct-still-empty'))) {
    assert.equal(symbol.getAttribute('aria-hidden'), 'true');
  }

  // Timeline stills strip buttons (including markClosing on Clip 1 Last when not continuous)
  const docClosing = structuredClone(doc);
  docClosing.boxes.pop();
  const closingHost = {
    text: JSON.stringify(docClosing),
    read() { return this.text; },
    write(value) { this.text = value; },
    context: () => 39,
    connected: () => ({images: [], audios: []}),
    viewUrl: (file) => `/view?filename=${file.filename}`,
    changed() {},
  };
  const closingEditor = new TimelineEditor(closingHost);
  closingEditor.renderStills();
  const stills = findAll(closingEditor.stillsEl, (n) => n.classList?.contains('h3ct-still'));
  const firstStill = stills.find((n) => n.dataset.target === 'first');
  const lastStill = stills.find((n) => n.dataset.target === 'last');
  assertLabelInName(firstStill, '1 · First Add', 'Clip 1, First image, movie frame 0');
  assertLabelInName(lastStill, '1 · Last under 1b', 'Clip 1, Last image, movie frame 89');

  for (const symbol of findAll(closingEditor.stillsEl, (n) => n.classList?.contains('h3ct-still-empty'))) {
    assert.equal(symbol.getAttribute('aria-hidden'), 'true');
  }

  // Re-rendering stills patches in place using [dataset.box, dataset.target] key without replacing nodes
  closingEditor.stillsEl.replaced = 0;
  closingEditor.renderStills();
  assert.equal(closingEditor.stillsEl.replaced, 0);
  assert.equal(findAll(closingEditor.stillsEl, (n) => n.dataset?.target === 'first')[0], firstStill);
});

test('PromptFormPanel camera cue pills expose visible text as accessible name and tooltip as aria-description', () => {
  const empty = formHarness({prompt: ''});
  openTab(empty, 'Shots');
  const emptyPill = findAll(empty.panel.root, (n) => n.classList?.contains('h3pf-cam-pill'))[0];
  assertLabelInName(emptyPill, 'No camera cues set', 'Open Camera Picker for Shot 1');

  const populated = formHarness({
    prompt: 'integrated_multimodal_description:\n[Shot 1] Mara walks.\nShot size: Wide shot\nCamera movement: Pan',
  });
  openTab(populated, 'Shots');
  const pills = findAll(populated.panel.root, (n) => n.classList?.contains('h3pf-cam-pill'));
  assertLabelInName(pills[0], 'Framing: Wide shot', 'Edit framing for Shot 1 in Camera Picker (Wide shot)');
  assertLabelInName(pills[1], 'Move: Pan', 'Edit camera movement for Shot 1 in Camera Picker (Pan)');
});

test('CastPage schedulePlace button exposes visible place name and moves context to aria-description', () => {
  const editor = {
    state: {
      bible: {entities: [{id: 'p1', kind: 'place', name: 'The field', pictures: [], looks: []}]},
      boxes: [{id: 'b1', schedule: {entities: [], place: null}}],
    },
    host: {connected: () => ({images: []})},
  };
  const cast = Object.assign(Object.create(CastPage.prototype), {
    editor,
    busy: false,
    activePopover: null,
    entityPreview: () => ({src: null}),
  });

  const unsetWrap = cast.schedulePlace(editor.state.boxes[0]);
  const unsetBtn = findAll(unsetWrap, (n) => n.classList?.contains('h3cc-place-btn'))[0];
  assertLabelInName(unsetBtn, 'Set place…', 'Where this clip takes place');

  editor.state.boxes[0].schedule.place = 'p1';
  const setWrap = cast.schedulePlace(editor.state.boxes[0]);
  const setBtn = findAll(setWrap, (n) => n.classList?.contains('h3cc-place-btn'))[0];
  assertLabelInName(setBtn, 'The field', 'Where this clip takes place');
});

test('ReferencePreparationPanel item buttons expose name and status as accessible name with aria-description', async () => {
  const rows = [
    {key: 'mara', name: 'Mara', category: 'cast', role: 'character', status: 'missing', input_fingerprint: 'm1', included: true, clips: ['A'], prompt: 'Mara', candidates: [], existing_images: []},
    {key: 'field', name: 'The field', category: 'locations', role: 'place', status: 'approved', input_fingerprint: 'f1', included: true, clips: ['A'], prompt: 'Field', candidates: [], existing_images: [{file: {type: 'input', filename: 'field.png'}}]},
  ];
  const editor = {
    state: {boxes: [{id: 'A', frames: 48, cut: true}], reference_preparation: {version: 1, generate: {cast: true, locations: true, props: false}, assets: [], requests: []}},
    readOnly: [],
    selected: 0,
    commit() {},
    inspectClip() {},
    host: {referenceContext: () => 'fixture', referenceCatalog: async () => structuredClone(rows), stillControls: async () => ({adapter: 'pixels'}), viewUrl: () => '/image'},
  };
  const panel = new ReferencePreparationPanel(editor);
  panel.root.open = true;
  await panel.refresh();

  const items = findAll(panel.body, (n) => n.classList?.contains('h3cr-item'));
  assert.equal(items.length, 2);
  assertLabelInName(items[0], 'Mara Missing', 'Edit reference');
  assertLabelInName(items[1], 'The field Approved', 'Edit reference');
});
