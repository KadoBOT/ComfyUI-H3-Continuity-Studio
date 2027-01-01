import test from 'node:test';
import assert from 'node:assert/strict';
import {findAll, installDom} from './fake_dom.mjs';

installDom();
globalThis.window ??= globalThis;
globalThis.matchMedia ??= () => ({matches: false, addEventListener() {}, removeEventListener() {}});
globalThis.MutationObserver ??= class { observe() {} disconnect() {} };
document.addEventListener ??= () => {};
document.removeEventListener ??= () => {};
window.addEventListener ??= () => {};
window.removeEventListener ??= () => {};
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
const {ExpandedTimeline} = await import('../../web/h3c_expanded_timeline.mjs');
const {CastPage} = await import('../../web/h3c_cast.mjs');
const {ReferencePreparationPanel} = await import('../../web/h3c_reference_preparation.mjs');
const {fillReferenceSwitches} = await import('../../web/h3c_reference_switches.mjs');
const {PromptPresetsBar} = await import('../../web/h3c_prompt_presets_bar.mjs');
const {PatchInspector} = await import('../../web/h3c_patch_inspector.mjs');
const {BulkInspector} = await import('../../web/h3c_bulk_inspector.mjs');
const {Studio} = await import('../../web/h3c_studio.mjs');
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

// Computes visible text of a wrapping <label>, excluding nested form/button controls and sr-only nodes.
function visibleLabelText(node, skipNode = null) {
  if (!node || node === skipNode) return '';
  if (node.nodeType === 3) return node.data ?? '';
  if (node.hidden || node.getAttribute?.('aria-hidden') === 'true' || node.classList?.contains('h3c-sr-only')) return '';
  if (['INPUT', 'TEXTAREA', 'SELECT', 'BUTTON'].includes(node.tagName)) return '';
  return (node.childNodes ?? []).map((child) => visibleLabelText(child, skipNode)).join(' ').replace(/\s+/g, ' ').trim();
}

function normalizeLabelText(text) {
  return String(text ?? '').replace(/\s+/g, ' ').trim().toLowerCase();
}

function isNodeVisible(node, stopAt = null) {
  let cur = node;
  while (cur) {
    if (cur.hidden || cur.getAttribute?.('aria-hidden') === 'true' || cur.style?.display === 'none') return false;
    if (cur === stopAt) break;
    cur = cur.parentNode;
  }
  return true;
}

// Audits all visible <label>-associated (wrapped and explicit <label for="id">) input, textarea, and select controls
// for WCAG 2.2 SC 2.5.3 Label in Name.
function auditWrappedLabeledControls(root) {
  const violations = [];
  const labels = findAll(root, (n) => n.tagName === 'LABEL');
  const isFormControl = (n) => Boolean(n) && ['INPUT', 'TEXTAREA', 'SELECT'].includes(n.tagName) && n.type !== 'hidden';
  for (const label of labels) {
    if (!isNodeVisible(label, root)) continue;
    const controls = new Set(findAll(label, isFormControl));
    const forId = String(label.getAttribute?.('for') || label.htmlFor || '').trim();
    if (forId) {
      for (const target of findAll(root, (n) => n.id === forId && isFormControl(n))) {
        controls.add(target);
      }
    }
    for (const control of controls) {
      if (!isNodeVisible(control, root)) continue;
      const ariaLabel = control.getAttribute?.('aria-label');
      if (ariaLabel == null) continue;
      const visible = visibleLabelText(label, control);
      const normVisible = normalizeLabelText(visible);
      const normAria = normalizeLabelText(ariaLabel);
      if (normVisible && !normAria.includes(normVisible)) {
        violations.push({
          tag: control.tagName.toLowerCase(),
          type: control.type || null,
          className: control.className || '',
          visibleLabel: visible,
          ariaLabel,
        });
      }
    }
  }
  return violations;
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

test('ExpandedTimeline composer memory chip exposes visible mode phrase as accessible name across mode changes', () => {
  const state = {
    version: 1,
    boxes: [
      {id: 'b1', frames: 73, exact: true, prompt: 'Opening.', seed: 1, cut: true},
      {id: 'b2', frames: 73, exact: true, prompt: 'Next.', seed: 2, cut: true, memory: 'scene'},
    ],
  };
  const summary = {
    shots: [{cameraLabel: ''}],
    cameraLabel: '',
    sections: {count: 0, total: 3},
    layerLabel: '',
  };
  const timeline = Object.assign(Object.create(ExpandedTimeline.prototype), {
    editor: {
      state,
      readOnly: [],
      takeCount: () => 1,
      statusOf: () => ({status: 'none'}),
      host: {hasVideo: () => true, context: () => 39},
    },
    _activeShotIdx: 0,
    _composerTarget: {kind: 'clip', boxId: 'b2', layerId: null},
    _summaryOf: () => summary,
    _generateButtonText: () => 'Generate clip 2',
  });

  const row = timeline._buildChipsRow(state, state.boxes[1], 1, null, null, state.boxes[1], summary, false);
  const memBtn = findAll(row, (n) => n.classList?.contains('h3cet-chip-mem'))[0];
  assert.ok(memBtn, 'expected composer memory chip button');
  assert.equal(memBtn.getAttribute('aria-haspopup'), 'menu');
  assertLabelInName(memBtn, 'Remembers the scene', 'What earlier clips this clip remembers');

  memBtn.querySelector = (sel) => (sel === '.h3cet-chip-v' ? findAll(memBtn, (n) => n.classList?.contains('h3cet-chip-v'))[0] ?? null : null);
  row.querySelector = (sel) => (sel === '[data-mem-clip="b2"]' ? memBtn : null);
  timeline._composerEl = row;

  for (const [mode, expectedPhrase] of [
    ['scene_tail', 'the end of the clip before'],
    ['cast', 'the Cast'],
    ['selected', 'moments I choose'],
    ['off', 'nothing'],
  ]) {
    state.boxes[1].memory = mode;
    timeline._syncComposerChrome();
    assertLabelInName(memBtn, `Remembers ${expectedPhrase}`, 'What earlier clips this clip remembers');
  }
});

test('ReferenceSwitches preview buttons expose visible kind and @slot as accessible name before and after thumbnail load', () => {
  const root = document.createElement('details');
  fillReferenceSwitches(
    root,
    [
      {name: 'image1', title: 'Hero portrait', preview: '/view?filename=hero.png'},
      {name: 'audio1', title: 'Dialogue take'},
      {name: 'video_audio1', title: 'Clip 1 audio'},
    ],
    [],
    () => {},
    {preview: () => {}},
  );

  const previewFor = (name) => {
    const card = findAll(root, (n) => n.classList?.contains('h3cr-card') && n.dataset?.name === name)[0];
    assert.ok(card, `expected card for ${name}`);
    const preview = findAll(card, (n) => n.classList?.contains('h3cr-preview'))[0];
    assert.ok(preview, `expected preview button for ${name}`);
    return preview;
  };

  const imagePreview = previewFor('image1');
  const img = findAll(imagePreview, (n) => n.tagName === 'IMG')[0];
  assert.ok(img, 'expected thumbnail img for image1');
  assert.equal(img.alt, '');
  assertLabelInName(imagePreview, 'Image @image1', 'Preview reference image1');

  img.fire('load');
  assert.equal(findAll(imagePreview, (n) => n.classList?.contains('h3cr-kind')).length, 0);
  assertLabelInName(imagePreview, '@image1', 'Preview reference image1');

  const audioPreview = previewFor('audio1');
  assertLabelInName(audioPreview, 'Audio @audio1', 'Preview reference audio1');

  const videoAudioPreview = previewFor('video_audio1');
  assertLabelInName(videoAudioPreview, 'Video soundtrack @video_audio1', 'Preview reference video_audio1');
});

test('auditWrappedLabeledControls detects SC 2.5.3 regressions and passes on valid G208/G211 controls', () => {
  const container = document.createElement('div');

  const makeWrapped = (tag, labelText, ariaLabel, type = null) => {
    const lbl = document.createElement('label');
    const ctrl = document.createElement(tag);
    if (type) ctrl.type = type;
    if (ariaLabel != null) ctrl.setAttribute('aria-label', ariaLabel);
    lbl.append(ctrl, Object.assign(document.createElement('span'), {textContent: labelText}));
    container.append(lbl);
    return ctrl;
  };

  const makeForLinked = (id, tag, labelText, ariaLabel, type = null) => {
    const lbl = document.createElement('label');
    lbl.setAttribute('for', id);
    lbl.htmlFor = id;
    lbl.textContent = labelText;
    const ctrl = document.createElement(tag);
    ctrl.id = id;
    if (type) ctrl.type = type;
    if (ariaLabel != null) ctrl.setAttribute('aria-label', ariaLabel);
    container.append(lbl, ctrl);
    return ctrl;
  };

  // Passing: no aria-label (G211) and superset aria-label containing visible label (G208), both wrapped and for-linked
  makeWrapped('input', 'Preserve pitch', null, 'checkbox');
  makeWrapped('input', 'Reverse', 'Reverse clip playback', 'checkbox');
  makeWrapped('select', 'Category', 'Preset category');
  makeForLinked('ok-starter', 'select', 'Starter template', null);
  makeForLinked('ok-folder', 'select', 'Folder', 'Project folder');
  assert.deepEqual(auditWrappedLabeledControls(container), []);

  // Failing: word insertion, omission, replacement, punctuation replacement (Failure F96), including explicit <label for>
  makeWrapped('input', 'Preserve pitch', 'Preserve audio pitch', 'checkbox');
  makeWrapped('input', 'Description (optional)', 'Preset description', 'text');
  makeWrapped('textarea', 'Still edit prompt', 'Still fix prompt');
  makeWrapped('input', 'Auto-create & update Cast', 'Auto-create and update Cast', 'checkbox');
  makeForLinked('bad-starter', 'select', 'Starter template', 'Starter sequence template');

  const violations = auditWrappedLabeledControls(container);
  assert.equal(violations.length, 5);
  assert.deepEqual(
    violations.map((v) => [v.visibleLabel, v.ariaLabel]),
    [
      ['Preserve pitch', 'Preserve audio pitch'],
      ['Description (optional)', 'Preset description'],
      ['Still edit prompt', 'Still fix prompt'],
      ['Auto-create & update Cast', 'Auto-create and update Cast'],
      ['Starter template', 'Starter sequence template'],
    ],
  );
});

test('Studio form controls (TimelineEditor, PromptPresetsBar, PatchInspector Edit/Settings/audio_patch, BulkInspector) satisfy SC 2.5.3', () => {
  // 1. TimelineEditor retimePitchInput & clipEnabledInput
  const doc = {
    version: 1,
    prompt: '',
    boxes: [
      {id: 'b1', frames: 73, exact: true, prompt: 'Shot 1.', seed: 1, cut: true},
      {id: 'b2', frames: 73, exact: true, prompt: 'Shot 2.', seed: 2, cut: true},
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
  assert.equal(editor.retimePitchInput.getAttribute('aria-label'), null);
  assert.equal(visibleLabelText(editor.retimePitchInput.parentNode, editor.retimePitchInput), 'Preserve pitch');
  assert.ok(editor.retimePitchInput.getAttribute('aria-description')?.includes('Preserve audio pitch'));
  assert.equal(editor.clipEnabledInput.getAttribute('aria-label'), null);
  assert.equal(visibleLabelText(editor.clipEnabledInput.parentNode, editor.clipEnabledInput), 'Clip enabled');
  assert.ok(editor.clipEnabledInput.getAttribute('aria-description')?.includes('non-destructively'));
  assert.deepEqual(auditWrappedLabeledControls(editor.root), []);

  // 2. BulkInspector enabledInput ("Clips enabled")
  const bulk = new BulkInspector(editor);
  bulk.render([0, 1]);
  assert.equal(bulk.enabledInput.getAttribute('aria-label'), null);
  assert.equal(visibleLabelText(bulk.enabledInput.parentNode, bulk.enabledInput), 'Clips enabled');
  assert.deepEqual(auditWrappedLabeledControls(bulk.root), []);

  // 3. PromptPresetsBar descInput (in save & inline edit forms)
  const presetsEditor = {
    state: doc,
    selected: 0,
    readOnly: [],
    video: () => doc.boxes[0],
    promptDraftsReady: () => true,
    host: {
      listPresets: async () => [],
      savePreset: async () => ({ok: true}),
      deletePreset: async () => ({ok: true}),
    },
  };
  const presetsBar = new PromptPresetsBar(presetsEditor);
  presetsBar.els.popover.hidden = false;
  presetsBar.els.saveForm.hidden = false;
  assert.equal(presetsBar.els.descInput.getAttribute('aria-label'), null);
  assert.equal(visibleLabelText(presetsBar.els.descInput.parentNode, presetsBar.els.descInput), 'Description (optional)');
  assert.equal(presetsBar.els.descInput.getAttribute('aria-description'), 'Moodboard description');
  assert.deepEqual(auditWrappedLabeledControls(presetsBar.root), []);

  presetsBar.editPreset({id: 'ws_1', title: 'Warm Lobby', category: 'look', description: 'Warm key', builtin: false, fields: {style: '35mm'}});
  assert.deepEqual(auditWrappedLabeledControls(presetsBar.root), []);
  presetsBar.els.recaptureCheck.checked = true;
  presetsBar._syncEditRecaptureVisibility();
  assert.deepEqual(auditWrappedLabeledControls(presetsBar.root), []);
  presetsBar.destroy();

  // 4. PatchInspector: Edit tab (keyframe_chunk), Settings tab, and audio_patch view
  const patchState = {
    version: 1,
    prompt: '',
    boxes: [{
      id: 'b1',
      frames: 96,
      exact: true,
      prompt: 'Shot.',
      seed: 1,
      cut: true,
      patches: [
        {
          id: 'p_kf',
          kind: 'keyframe_chunk',
          start: 24,
          end: 72,
          prompt: 'Fix hand.',
          keyframe_guides: [{frame: 48, image: null, retouch_prompt: ''}],
        },
        {
          id: 'p_aud',
          kind: 'audio_patch',
          audio_mode: 'duck',
          start: 12,
          end: 60,
          gain_db: -12,
        },
      ],
    }],
  };
  const patchEditor = {
    state: patchState,
    selected: 0,
    readOnly: [],
    playhead: 48,
    box: () => patchState.boxes[0],
    statusOf: () => ({status: 'done', video: {frames: 96, fps: 24}}),
    commit() {},
    host: {
      connected: () => ({images: [], audios: []}),
      viewUrl: (file) => `/view?filename=${file.filename}`,
      stillControls: async () => ({adapter: 'pixels'}),
    },
  };
  const inspector = new PatchInspector(patchEditor, {
    backToClip() {},
    refresh() {},
  });
  // 4a. Edit tab (keyframe_chunk)
  inspector.show('b1', 'p_kf');
  const stillPromptEl = findAll(inspector.root, (n) => n.classList?.contains('h3cp-kf-prompt'))[0];
  assert.ok(stillPromptEl, 'expected PatchInspector stillPromptEl textarea');
  assert.equal(stillPromptEl.getAttribute('aria-label'), null);
  assert.equal(visibleLabelText(stillPromptEl.parentNode, stillPromptEl), 'Still edit prompt');
  assert.deepEqual(auditWrappedLabeledControls(inspector.root), []);

  // 4b. Settings tab (exitSelect, audioSelect, fadeInInput, fadeOutInput, loosenInput)
  inspector.setTab('settings');
  assert.equal(inspector.exitSelect.getAttribute('aria-label'), null);
  assert.equal(visibleLabelText(inspector.exitSelect.parentNode, inspector.exitSelect), 'After this patch');
  assert.equal(inspector.audioSelect.getAttribute('aria-label'), null);
  assert.equal(visibleLabelText(inspector.audioSelect.parentNode, inspector.audioSelect), 'Soundtrack');
  assert.equal(inspector.fadeInInput.getAttribute('aria-label'), null);
  assert.equal(inspector.fadeOutInput.getAttribute('aria-label'), null);
  assert.equal(inspector.loosenInput.getAttribute('aria-label'), null);
  assert.deepEqual(auditWrappedLabeledControls(inspector.root), []);

  // 4c. audio_patch view (audioSelect label switches to "Audio action")
  inspector.show('b1', 'p_aud');
  assert.equal(inspector.audioSelect.getAttribute('aria-label'), null);
  assert.equal(visibleLabelText(inspector.audioSelect.parentNode, inspector.audioSelect), 'Audio action');
  assert.deepEqual(auditWrappedLabeledControls(inspector.root), []);

  // 5. Story Brief controls (autoCastInput and other Story Brief form controls)
  globalThis.innerWidth ??= 1440;
  globalThis.innerHeight ??= 900;
  document.addEventListener ??= () => {};
  document.removeEventListener ??= () => {};
  document.body ??= document.createElement('body');
  const origCreate = document.createElement.bind(document);
  document.createElement = (tag) => {
    const node = origCreate(tag);
    node.style.setProperty ??= function setProperty(k, v) { this[k] = v; };
    node.style.removeProperty ??= function removeProperty(k) { delete this[k]; };
    return node;
  };
  let studio;
  try {
    studio = new Studio();
    studio.showStory({editor});
  } finally {
    document.createElement = origCreate;
  }
  studio.pages.story.hidden = false;
  const autoCastInput = findAll(studio.pages.story, (n) => n.tagName === 'INPUT' && n.type === 'checkbox' && visibleLabelText(n.parentNode, n) === 'Auto-create & update Cast')[0];
  assert.ok(autoCastInput, 'expected Story Brief autoCastInput checkbox');
  assert.equal(autoCastInput.getAttribute('aria-label'), null);
  assert.deepEqual(auditWrappedLabeledControls(studio.pages.story), []);
});

