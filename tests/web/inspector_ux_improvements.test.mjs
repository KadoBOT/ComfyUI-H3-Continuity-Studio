import test from 'node:test';
import assert from 'node:assert/strict';
import { buttonNamed, findAll, installDom } from './fake_dom.mjs';

installDom();
const elementProto = Object.getPrototypeOf(document.createElement('div'));
elementProto.getBoundingClientRect ??= () => ({ left: 0, top: 0, right: 346, bottom: 100, width: 346, height: 100 });
if (!('validity' in elementProto)) Object.defineProperty(elementProto, 'validity', { get: () => ({ valid: true }) });
elementProto.querySelectorAll ??= () => [];
elementProto.querySelector ??= () => null;
elementProto.setCustomValidity ??= () => {};
elementProto.focus ??= () => {};
elementProto.scrollIntoView ??= () => {};
elementProto.closest ??= function closest(selector) {
  const classes = selector.split(',').map((part) => part.trim()).filter((part) => part.startsWith('.')).map((part) => part.slice(1));
  for (let node = this; node; node = node.parentNode) {
    if (classes.some((cls) => node.classList?.contains?.(cls))) return node;
  }
  return null;
};

const tracks = await import('../../web/h3c_tracks.mjs');
const model = await import('../../web/h3c_timeline_model.mjs');
const { TimelineEditor, H3_MODE_LABELS, describeH3Mode } = await import('../../web/h3c_timeline_editor.mjs');
const { PromptFormPanel } = await import('../../web/h3c_prompt_form.mjs');
const { createEmptyPromptSpec, compilePromptSpec } = await import('../../web/h3c_prompt_spec.mjs');

function makeEditor(state, { images = [], audios = [], readOnly = false } = {}) {
  const undoSteps = [];
  const docState = readOnly ? { ...state, requires: [...(state.requires ?? []), 'future-feature-99'] } : state;
  const host = {
    text: JSON.stringify(docState),
    read() { return this.text; },
    write(value) { this.text = value; },
    context: () => 39,
    connected: () => ({ images, audios }),
    viewUrl: () => '/view',
    changed() {},
    undoStep() { undoSteps.push(this.text); },
    async queue() {},
  };
  const editor = new TimelineEditor(host);
  return { editor, host, undoSteps };
}

test('plain-language H3 mode labels render for T2VA, REF2VA, FLF2VA, and FLF2VA + RefMods with raw token as secondary tag', () => {
  assert.deepEqual(describeH3Mode('T2VA'), { code: 'T2VA', label: 'Text to video' });
  assert.deepEqual(describeH3Mode('REF2VA'), { code: 'REF2VA', label: 'Reference-guided video' });
  assert.deepEqual(describeH3Mode('FLF2VA'), { code: 'FLF2VA', label: 'First and last frame video' });
  assert.deepEqual(describeH3Mode('FLF2VA + RefMods'), {
    code: 'FLF2VA + RefMods',
    label: 'First and last frame video with cached references',
  });
  assert.equal(Object.keys(H3_MODE_LABELS).length, 4);

  // T2VA
  const t2va = makeEditor({
    version: 1,
    boxes: [{ id: 'a', frames: 56, seed: 1, cut: true, prompt: 'A quiet harbor.' }],
  });
  assert.equal(findAll(t2va.editor.modeEl, (n) => n.classList?.contains('h3ct-mode-label'))[0]?.textContent, 'Text to video');
  const t2vaCode = findAll(t2va.editor.modeEl, (n) => n.classList?.contains('h3ct-mode-code'))[0];
  assert.equal(t2vaCode?.textContent, 'T2VA');
  assert.match(t2va.editor.modeEl.title, /T2VA/);

  // REF2VA
  const ref2va = makeEditor(
    { version: 1, boxes: [{ id: 'a', frames: 56, seed: 1, cut: true, prompt: '@image1 walks across the pier.' }] },
    { images: [{ name: 'image1', title: 'Mara' }] },
  );
  assert.equal(findAll(ref2va.editor.modeEl, (n) => n.classList?.contains('h3ct-mode-label'))[0]?.textContent, 'Reference-guided video');
  assert.equal(findAll(ref2va.editor.modeEl, (n) => n.classList?.contains('h3ct-mode-code'))[0]?.textContent, 'REF2VA');

  // FLF2VA
  const flf2va = makeEditor(
    { version: 1, boxes: [{ id: 'a', frames: 56, seed: 1, cut: true, first: 'image1', prompt: 'She opens the door.' }] },
    { images: [{ name: 'image1', title: 'Opening' }] },
  );
  assert.equal(findAll(flf2va.editor.modeEl, (n) => n.classList?.contains('h3ct-mode-label'))[0]?.textContent, 'First and last frame video');
  assert.equal(findAll(flf2va.editor.modeEl, (n) => n.classList?.contains('h3ct-mode-code'))[0]?.textContent, 'FLF2VA');

  // FLF2VA + RefMods
  const flfRef = makeEditor(
    { version: 1, boxes: [{ id: 'a', frames: 56, seed: 1, cut: true, first: 'image1', flf_refmods: true, prompt: '@image2 walks.' }] },
    { images: [{ name: 'image1', title: 'Opening' }, { name: 'image2', title: 'Mara' }] },
  );
  assert.equal(
    findAll(flfRef.editor.modeEl, (n) => n.classList?.contains('h3ct-mode-label'))[0]?.textContent,
    'First and last frame video with cached references',
  );
  assert.equal(findAll(flfRef.editor.modeEl, (n) => n.classList?.contains('h3ct-mode-code'))[0]?.textContent, 'FLF2VA + RefMods');
});

test('dropConflict blocker renders Switch to cut and Snap to grid buttons that immediately enable Generate clip and record undo', () => {
  const baseState = () => ({
    version: 1,
    boxes: [
      { id: 'b1', frames: 50, exact: true, seed: 1, cut: true, prompt: 'First shot.' },
      { id: 'b2', frames: 51, seed: 2, cut: false, prompt: 'Second shot.' },
    ],
  });

  // Model returns structured dropConflict blocker
  const blocker = model.dropConflictBlocker(baseState(), 1, 39);
  assert.equal(blocker?.code, 'drop_conflict');
  assert.equal(blocker.action.id, 'set_cut');
  assert.deepEqual(blocker.actions.map((a) => a.id), ['set_cut', 'snap_to_grid']);

  // Fix via Switch to cut
  const h1 = makeEditor(baseState());
  h1.editor.select(1);
  assert.equal(h1.editor.boxRenderButton.disabled, true);
  const cutBtn = buttonNamed(h1.editor.promptProblemEl, 'Switch to cut');
  assert.ok(cutBtn, 'Switch to cut fix button must render');
  cutBtn.click();
  assert.equal(h1.editor.boxRenderButton.disabled, false);
  assert.equal(JSON.parse(h1.host.text).boxes[1].cut, true);
  assert.ok(h1.undoSteps.length >= 2, 'Fix must record undo steps');

  // Fix via Snap to grid
  const h2 = makeEditor(baseState());
  h2.editor.select(1);
  assert.equal(h2.editor.boxRenderButton.disabled, true);
  const snapBtn = buttonNamed(h2.editor.promptProblemEl, 'Snap to grid');
  assert.ok(snapBtn, 'Snap to grid fix button must render');
  snapBtn.click();
  assert.equal(h2.editor.boxRenderButton.disabled, false);
  assert.equal(JSON.parse(h2.host.text).boxes[0].frames, 56);
});

test('carryConflict blocker resolves via Switch to cut or Extend frames, and disables mutating fixes in read-only mode', () => {
  const shortState = () => ({
    version: 1,
    boxes: [
      { id: 'b1', frames: 22, exact: true, seed: 1, cut: true, prompt: 'Short opening.' },
      { id: 'b2', frames: 51, seed: 2, cut: false, prompt: 'Continues opening.' },
    ],
  });

  const h1 = makeEditor(shortState());
  h1.editor.select(1);
  assert.equal(h1.editor.boxRenderButton.disabled, true);
  const cutBtn = buttonNamed(h1.editor.promptProblemEl, 'Switch to cut');
  const extendBtn = buttonNamed(h1.editor.promptProblemEl, 'Extend to 39f');
  assert.ok(cutBtn && extendBtn, 'Both Switch to cut and Extend buttons must render');
  extendBtn.click();
  assert.equal(h1.editor.boxRenderButton.disabled, false);
  assert.equal(JSON.parse(h1.host.text).boxes[0].frames, 39);

  // Read-only mode disables mutating fix buttons and refuses mutation
  const ro = makeEditor(shortState(), { readOnly: true });
  ro.editor.select(1);
  const roCutBtn = buttonNamed(ro.editor.promptProblemEl, 'Switch to cut');
  const roExtendBtn = buttonNamed(ro.editor.promptProblemEl, 'Extend to 39f');
  assert.equal(roCutBtn.disabled, true);
  assert.equal(roExtendBtn.disabled, true);
  assert.equal(ro.editor.applyBlockerAction({ id: 'set_cut', params: { index: 1, cut: true } }), false);
  assert.equal(JSON.parse(ro.host.text).boxes[1].cut, false);
});

test('track overlap blocker renders inline Fix overlaps button that separates clips and enables Generate clip', () => {
  const overlapState = {
    version: 1,
    requires: [tracks.FEATURE],
    tracks: [{ id: 'v1', type: 'video', name: 'Video 1' }],
    boxes: [
      { id: 'b1', track: 'v1', start: 0, frames: 56, seed: 1, cut: true, prompt: 'Clip 1.' },
      { id: 'b2', track: 'v1', start: 20, frames: 56, seed: 2, cut: true, prompt: 'Clip 2.' },
    ],
  };
  const h = makeEditor(overlapState);
  h.editor.select(1);
  assert.equal(h.editor.boxRenderButton.disabled, true);
  const fixBtn = buttonNamed(h.editor.promptProblemEl, 'Fix overlaps');
  assert.ok(fixBtn, 'Inline Fix overlaps button must render in promptProblemEl');
  fixBtn.click();
  assert.equal(h.editor.boxRenderButton.disabled, false);
  const saved = JSON.parse(h.host.text);
  assert.equal(saved.boxes[1].start, 56);
});

test('single-clip loop missing First frame renders Choose First frame button that opens Settings and focuses First frame', () => {
  const loopState = {
    version: 1,
    boxes: [
      { id: 'b1', frames: 56, seed: 1, cut: true, loop_to_start: true, prompt: 'Looping shot.' },
    ],
  };
  const h = makeEditor(loopState, { images: [{ name: 'image1', title: 'Opening' }] });
  assert.equal(h.editor.boxRenderButton.disabled, true);
  let scrolled = false;
  let focused = false;
  h.editor.firstField.scrollIntoView = () => { scrolled = true; };
  const origHeadFocus = h.editor.frameSettings.head.focus;
  h.editor.frameSettings.head.focus = () => { focused = true; origHeadFocus?.call(h.editor.frameSettings.head); };

  const chooseBtn = buttonNamed(h.editor.promptProblemEl, 'Choose First frame');
  assert.ok(chooseBtn, 'Choose First frame button must render');
  chooseBtn.click();
  assert.equal(h.editor.activeTab, 'box', 'Must switch to Settings tab');
  assert.equal(h.editor.frameSettings.open, true, 'Must open First & last frame section');
  assert.equal(scrolled, true, 'Must scroll First frame field into view');
  assert.equal(focused, true, 'Must focus First frame control');
});

test('tabPanels.box groups settings into Core clip settings, Continuity and memory, and collapsed Advanced and experimental', () => {
  const { editor } = makeEditor({
    version: 1,
    boxes: [{ id: 'b1', frames: 56, seed: 1, cut: true, prompt: 'A scene.' }],
  });
  const children = editor.tabPanels.box.children;
  assert.equal(children[0], editor.modeEl);
  assert.equal(children[1], editor.coreSettingsGroup);
  assert.equal(children[2], editor.continuitySettingsGroup);
  assert.equal(children[3], editor.advancedSettingsDetails);

  assert.equal(editor.coreSettingsGroup.children[0].textContent, 'Core clip settings');
  assert.equal(editor.continuitySettingsGroup.children[0].textContent, 'Continuity and memory');
  assert.equal(editor.advancedSettingsDetails.tagName, 'DETAILS');
  assert.equal(Boolean(editor.advancedSettingsDetails.open), false, 'Advanced and experimental must start collapsed');
  assert.equal(editor.advancedSettingsDetails.children[0].textContent, 'Advanced and experimental');

  const refmodInsideAdvanced = findAll(editor.advancedSettingsDetails, (n) => n === editor.refmodSection.root);
  assert.equal(refmodInsideAdvanced.length, 1, 'FLF2VA + cached RefMods must live inside Advanced and experimental');
});

test('top-level still tab is labeled Still shots with preserved DOM ID and keyboard navigation, distinct from Prompt Shots subtab', () => {
  const { editor } = makeEditor({
    version: 1,
    boxes: [{ id: 'b1', frames: 56, seed: 1, cut: true, prompt: 'A scene.' }],
  });
  const stillTab = editor.tabButtons.still;
  assert.equal(stillTab.textContent, 'Still shots');
  assert.match(stillTab.id, /^h3ct-tab-still-/);
  assert.equal(stillTab.getAttribute('aria-controls'), editor.tabPanels.still.id);
  assert.equal(editor.tabPanels.still.getAttribute('aria-labelledby'), stillTab.id);

  // Keyboard navigation from prompt -> ArrowRight -> still
  editor.setTab('prompt');
  editor.tabButtons.prompt.dispatchEvent({ type: 'keydown', key: 'ArrowRight', preventDefault() {}, stopPropagation() {} });
  assert.equal(editor.activeTab, 'still');

  // Prompt subtab keeps 'Shots'
  const promptSubtabs = findAll(editor.structureEl, (n) => n.getAttribute?.('role') === 'tab').map((t) => t.getAttribute('title'));
  assert.ok(promptSubtabs.includes('Shots'), 'Prompt form keeps Shots subtab');
});

test('_jumpToWarning enables Advanced, switches to detail_camera, scrolls into view after savedScroll restoration, and focuses target', () => {
  const cases = [
    {
      code: 'camera_height_clash',
      expectedKey: 'Shot 1 Camera position',
      setup(spec) {
        spec.shots[0].composition.framing_id = 'comp-low-3-4';
        spec.shots[0].camera_chain.position = 'Elevated overhead aerial view';
      },
    },
    {
      code: 'dof_focus_clash',
      expectedKey: 'Shot 1 Depth of field',
      setup(spec) {
        spec.shots[0].camera_chain.focus = 'Deep focus across foreground and background';
        spec.shots[0].camera_chain.depth_of_field = 'Shallow depth of field with creamy bokeh';
      },
    },
    {
      code: 'static_camera_motion_clash',
      expectedKey: 'Shot 1 Camera movement',
      setup(spec) {
        spec.shots[0].camera_chain.movement = 'Static Shot';
        spec.shots[0].camera_chain.direction = 'Left to right';
      },
    },
    {
      code: 'camera_axis_clash',
      expectedKey: 'Shot 1 Secondary movement',
      setup(spec) {
        spec.shots[0].camera_chain.movement = 'Orbit';
        spec.shots[0].camera_chain.secondary_movement = 'Side Tracking';
      },
    },
  ];

  for (const tc of cases) {
    const spec = createEmptyPromptSpec({ advanced: false });
    spec.shots[0].action_chain.main_action = 'She steps into the courtyard.';
    tc.setup(spec);
    const box = { id: 'b1', frames: 56, seed: 1, cut: true, prompt: compilePromptSpec(spec), prompt_spec: spec };
    const scrollParent = document.createElement('div');
    scrollParent.scrollTop = 180;
    const editor = {
      state: { version: 1, prompt: '', boxes: [box] },
      selected: 0,
      readOnly: [],
      video: () => box,
      box: () => box,
      connected: () => ({ images: [], audios: [] }),
      commit() {},
      typed() {},
      host: { undoStep() {}, context: () => 39 },
    };
    const panel = new PromptFormPanel(editor);
    scrollParent.append(panel.root);
    panel.render();

    assert.equal(panel.advanced, false, `${tc.code}: Advanced starts off`);
    const pill = findAll(panel.root, (n) => n.classList?.contains('h3pf-warn-pill') && n.dataset?.code === tc.code)[0];
    assert.ok(pill, `Expected warning pill for ${tc.code}`);

    const events = [];
    const origScrollTopDesc = Object.getOwnPropertyDescriptor(scrollParent, 'scrollTop');
    let currentScrollTop = 180;
    Object.defineProperty(scrollParent, 'scrollTop', {
      configurable: true,
      get: () => currentScrollTop,
      set: (v) => { currentScrollTop = v; events.push(`scrollTop:${v}`); },
    });

    // Spy on scrollIntoView and focus for any control rendered during jump
    const origControlsSet = panel.controls.set.bind(panel.controls);
    panel.controls.set = (k, node) => {
      if (k === tc.expectedKey && node) {
        node.scrollIntoView = (opts) => events.push(`scrollIntoView:${opts?.block ?? ''}`);
        node.focus = () => events.push(`focus:${k}`);
      }
      return origControlsSet(k, node);
    };

    pill.click();

    if (origScrollTopDesc) Object.defineProperty(scrollParent, 'scrollTop', origScrollTopDesc);
    assert.equal(panel.advanced, true, `${tc.code}: clicking pill must enable Advanced`);
    assert.equal(box.prompt_spec.advanced, true, `${tc.code}: spec.advanced must be persisted`);
    assert.equal(panel.section, 'detail_camera', `${tc.code}: must switch to detail_camera`);
    const scrollRestoreIdx = events.lastIndexOf('scrollTop:180');
    const scrollIntoViewIdx = events.indexOf('scrollIntoView:center');
    const focusIdx = events.indexOf(`focus:${tc.expectedKey}`);
    assert.ok(scrollIntoViewIdx >= 0, `${tc.code}: must call scrollIntoView on target`);
    assert.ok(focusIdx > scrollIntoViewIdx, `${tc.code}: must focus target after scrollIntoView`);
    assert.ok(scrollIntoViewIdx > scrollRestoreIdx, `${tc.code}: scrollIntoView must run after render() restores savedScroll`);
  }

  // Read-only mode: reveals Advanced via advancedPins without mutating prompt_spec
  const roSpec = createEmptyPromptSpec({ advanced: false });
  roSpec.shots[0].action_chain.main_action = 'She waits.';
  roSpec.shots[0].composition.framing_id = 'comp-low-3-4';
  roSpec.shots[0].camera_chain.position = 'Elevated overhead aerial view';
  const roBox = { id: 'ro1', frames: 56, seed: 1, cut: true, prompt: compilePromptSpec(roSpec), prompt_spec: roSpec };
  const roEditor = {
    state: { version: 1, prompt: '', boxes: [roBox] },
    selected: 0,
    readOnly: ['future-feature'],
    video: () => roBox,
    box: () => roBox,
    connected: () => ({ images: [], audios: [] }),
    commit() { throw new Error('must not commit in read-only mode'); },
    typed() { throw new Error('must not type in read-only mode'); },
    host: { context: () => 39 },
  };
  const roPanel = new PromptFormPanel(roEditor);
  roPanel.render();
  assert.equal(roPanel.advanced, false);
  const roPill = findAll(roPanel.root, (n) => n.classList?.contains('h3pf-warn-pill') && n.dataset?.code === 'camera_height_clash')[0];
  assert.ok(roPill);
  let roScrolled = false;
  let roFocused = false;
  const origSet = roPanel.controls.set.bind(roPanel.controls);
  roPanel.controls.set = (k, node) => {
    if (k === 'Shot 1 Camera position' && node) {
      node.scrollIntoView = () => { roScrolled = true; };
      node.focus = () => { roFocused = true; };
    }
    return origSet(k, node);
  };
  roPill.click();
  assert.equal(roPanel.advanced, true, 'Read-only jump must reveal Advanced via pin');
  assert.equal(roPanel.advancedPins.get('ro1'), true);
  assert.equal(roBox.prompt_spec.advanced, false, 'Read-only jump must not mutate prompt_spec');
  assert.equal(roPanel.section, 'detail_camera');
  assert.equal(roScrolled, true);
  assert.equal(roFocused, true);
});
