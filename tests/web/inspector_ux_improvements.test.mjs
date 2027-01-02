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
elementProto.getContext ??= () => new Proxy({}, { get: () => () => {} });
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
  t2va.editor.setTab('box');
  assert.equal(findAll(t2va.editor.modeEl, (n) => n.classList?.contains('h3ct-mode-label'))[0]?.textContent, 'Text to video');
  const t2vaCode = findAll(t2va.editor.modeEl, (n) => n.classList?.contains('h3ct-mode-code'))[0];
  assert.equal(t2vaCode?.textContent, 'T2VA');
  assert.match(t2va.editor.modeEl.title, /T2VA/);

  // REF2VA
  const ref2va = makeEditor(
    { version: 1, boxes: [{ id: 'a', frames: 56, seed: 1, cut: true, prompt: '@image1 walks across the pier.' }] },
    { images: [{ name: 'image1', title: 'Mara' }] },
  );
  ref2va.editor.setTab('box');
  assert.equal(findAll(ref2va.editor.modeEl, (n) => n.classList?.contains('h3ct-mode-label'))[0]?.textContent, 'Reference-guided video');
  assert.equal(findAll(ref2va.editor.modeEl, (n) => n.classList?.contains('h3ct-mode-code'))[0]?.textContent, 'REF2VA');

  // FLF2VA
  const flf2va = makeEditor(
    { version: 1, boxes: [{ id: 'a', frames: 56, seed: 1, cut: true, first: 'image1', prompt: 'She opens the door.' }] },
    { images: [{ name: 'image1', title: 'Opening' }] },
  );
  flf2va.editor.setTab('box');
  assert.equal(findAll(flf2va.editor.modeEl, (n) => n.classList?.contains('h3ct-mode-label'))[0]?.textContent, 'First and last frame video');
  assert.equal(findAll(flf2va.editor.modeEl, (n) => n.classList?.contains('h3ct-mode-code'))[0]?.textContent, 'FLF2VA');

  // FLF2VA + RefMods
  const flfRef = makeEditor(
    { version: 1, boxes: [{ id: 'a', frames: 56, seed: 1, cut: true, first: 'image1', flf_refmods: true, prompt: '@image2 walks.' }] },
    { images: [{ name: 'image1', title: 'Opening' }, { name: 'image2', title: 'Mara' }] },
  );
  flfRef.editor.setTab('box');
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

test('tabPanels.prompt renders Core Strip at the top and tabPanels.box groups Continuity and memory + collapsed Advanced and experimental (with SceneMapSection)', () => {
  const { editor } = makeEditor({
    version: 1,
    boxes: [
      { id: 'b1', frames: 56, seed: 1, cut: true, prompt: 'A scene.' },
      { id: 'b2', frames: 51, seed: 2, cut: false, prompt: 'Continuing scene.' },
    ],
  });
  // Core Strip lives on primary Clip tab (tabPanels.prompt)
  assert.equal(editor.coreStrip.parentNode, editor.tabPanels.prompt, 'Core Strip must live on primary Clip tab');
  assert.equal(editor.coreStrip.dataset.settingsGroup, 'core');
  assert.ok(findAll(editor.coreStrip, (n) => n === editor.joinSettings.root).length === 1, 'joinSettings must live in Core Strip');
  assert.ok(findAll(editor.coreStrip, (n) => n === editor.lengthSettings.root).length === 1, 'lengthSettings must live in Core Strip');
  assert.ok(findAll(editor.coreStrip, (n) => n === editor.seedSettings.root).length === 1, 'seedSettings must live in Core Strip');
  assert.match(editor.lengthGridBadge.textContent, /24 fps · 17k\+5/, 'Fresh clip shows 17k+5 grid');

  editor.select(1);
  assert.match(editor.lengthGridBadge.textContent, /24 fps · 17k\b/, 'Continuing clip shows 17k grid');
  assert.match(editor.lengthSettings.stateEl.textContent, /51f/, 'Frame count stays visible when Exact length is off');

  // Continuity tab (tabPanels.box) has modeEl, continuitySettingsGroup (including frameSettings), and collapsed advancedSettingsDetails (including sceneMap)
  const children = editor.tabPanels.box.children;
  assert.equal(children[0], editor.modeEl);
  assert.equal(children[1], editor.continuitySettingsGroup);
  assert.equal(children[2], editor.advancedSettingsDetails);

  assert.equal(editor.continuitySettingsGroup.children[0].textContent, 'Continuity and memory');
  assert.equal(findAll(editor.continuitySettingsGroup, (n) => n === editor.frameSettings.root).length, 1, 'First & last frame lives in Continuity and memory');
  assert.equal(editor.advancedSettingsDetails.tagName, 'DETAILS');
  assert.equal(Boolean(editor.advancedSettingsDetails.open), false, 'Advanced and experimental must start collapsed');
  assert.equal(editor.advancedSettingsDetails.children[0].textContent, 'Advanced and experimental');

  const refmodInsideAdvanced = findAll(editor.advancedSettingsDetails, (n) => n === editor.refmodSection.root);
  assert.equal(refmodInsideAdvanced.length, 1, 'FLF2VA + cached RefMods must live inside Advanced and experimental');
  const sceneMapInsideAdvanced = findAll(editor.advancedSettingsDetails, (n) => n === editor.sceneMap.root);
  assert.equal(sceneMapInsideAdvanced.length, 1, 'SceneMapSection must live inside Advanced and experimental by default');

  // When timeline has scene map data, SceneMapSection moves into Continuity and memory
  const withMap = makeEditor({
    version: 1,
    boxes: [{ id: 'b1', frames: 56, seed: 1, cut: true, prompt: 'A scene.', scene_map: { on: true, width: 12, height: 8, markers: [] } }],
  });
  withMap.editor.setTab('box');
  assert.equal(withMap.editor.sceneMap.root.parentNode, withMap.editor.continuitySettingsGroup, 'SceneMapSection stays in Continuity and memory when scene map data exists');
});

test('inspector tabs order Clip, Continuity, Color, Takes, Still shots with preserved DOM IDs and keyboard navigation', () => {
  const { editor } = makeEditor({
    version: 1,
    boxes: [{ id: 'b1', frames: 56, seed: 1, cut: true, prompt: 'A scene.' }],
  });
  assert.equal(editor.tabButtons.prompt.textContent, 'Clip');
  assert.equal(editor.tabButtons.box.textContent, 'Continuity');
  assert.equal(editor.tabButtons.color.textContent, 'Color');
  assert.equal(editor.tabButtons.takes.textContent, 'Takes');
  const stillTab = editor.tabButtons.still;
  assert.equal(stillTab.textContent, 'Still shots');
  assert.match(editor.tabButtons.prompt.id, /^h3ct-tab-prompt-/);
  assert.match(editor.tabButtons.box.id, /^h3ct-tab-box-/);
  assert.match(editor.tabButtons.color.id, /^h3ct-tab-color-/);
  assert.match(editor.tabButtons.takes.id, /^h3ct-tab-takes-/);
  assert.match(stillTab.id, /^h3ct-tab-still-/);
  assert.equal(stillTab.getAttribute('aria-controls'), editor.tabPanels.still.id);
  assert.equal(editor.tabPanels.still.getAttribute('aria-labelledby'), stillTab.id);

  // Starter workflow (still_image unwired, zero stills): Still shots is hidden and keyboard nav wraps across 4 visible tabs
  assert.equal(stillTab.hidden, true, 'Still shots tab is hidden when still_image is unwired and zero stills exist');
  editor.setTab('prompt');
  editor.tabButtons.prompt.dispatchEvent({ type: 'keydown', key: 'ArrowRight', preventDefault() {}, stopPropagation() {} });
  assert.equal(editor.activeTab, 'box');
  editor.tabButtons.box.dispatchEvent({ type: 'keydown', key: 'ArrowRight', preventDefault() {}, stopPropagation() {} });
  assert.equal(editor.activeTab, 'color');
  editor.tabButtons.color.dispatchEvent({ type: 'keydown', key: 'ArrowRight', preventDefault() {}, stopPropagation() {} });
  assert.equal(editor.activeTab, 'takes');
  editor.tabButtons.takes.dispatchEvent({ type: 'keydown', key: 'ArrowRight', preventDefault() {}, stopPropagation() {} });
  assert.equal(editor.activeTab, 'prompt');

  // When still_image is wired, Still shots tab promotes and participates in keyboard navigation
  editor.host.hasStillImageInput = () => true;
  editor.syncInspectorTabCapabilities();
  assert.equal(stillTab.hidden, false, 'Still shots tab is visible when still_image is wired');
  editor.setTab('takes');
  editor.tabButtons.takes.dispatchEvent({ type: 'keydown', key: 'ArrowRight', preventDefault() {}, stopPropagation() {} });
  assert.equal(editor.activeTab, 'still');

  // Clicking Structure prompt reveals PromptFormPanel with 'Shots' subtab
  editor.setTab('prompt');
  editor.structurePromptButton.click();
  const promptSubtabs = findAll(editor.structureEl, (n) => n.getAttribute?.('role') === 'tab').map((t) => t.getAttribute('title'));
  assert.ok(promptSubtabs.includes('Shots'), 'Prompt form keeps Shots subtab');
});

test('starter plain-text clips default to clean raw prompt without Legacy banner, empty Cast, unwired Story controls, or empty stills strip', () => {
  const spec = createEmptyPromptSpec({ advanced: false });
  spec.shots[0].action_chain.primary_action = 'She enters the hall.';
  const { editor } = makeEditor({
    version: 1,
    boxes: [
      { id: 'plain1', frames: 90, exact: true, seed: 1, cut: true, prompt: 'Nadia climbs the overpass at dusk.' },
      { id: 'spec2', frames: 51, seed: 2, cut: false, prompt: compilePromptSpec(spec), prompt_spec: spec },
    ],
  });

  // 1. Plain-text starter clip opens cleanly in raw text mode
  assert.equal(editor.rawPrompt, true);
  assert.equal(editor.structureEl.hidden, true);
  assert.equal(editor.promptMarks.root.hidden, false);
  assert.equal(editor.structurePromptButton.hidden, false);
  assert.equal(editor.promptModeEl.hidden, true);
  assert.equal(editor._rawBannerEl.hidden, true, 'Legacy raw text prompt banner must be hidden in plain-text mode');
  assert.doesNotMatch(editor.promptMarks.root.textContent, /Legacy raw text prompt/i);

  // 2. Empty In this clip Cast section is auto-hidden
  assert.equal(editor.castSection.hidden, true, 'Empty In this clip Cast section must be hidden');

  // 3. Unwired Story beat and Revise clip with AI are auto-hidden, with + More tools opt-in
  assert.equal(editor.beatWrap.hidden, true, 'Story beat must be hidden when no beat, story, or text AI exists');
  assert.equal(editor.reviseDetails.hidden, true, 'Revise clip with AI must be hidden when unwired');
  assert.equal(editor.moreToolsDetails.hidden, false, '+ More tools disclosure must offer opt-in Story beat');
  editor.addBeatButton.click();
  assert.equal(editor.beatWrap.hidden, false, 'Clicking Story beat in + More tools reveals beatWrap');

  // 4. Stills strip is auto-hidden when zero stills/guides/shots exist, and toggles on demand
  assert.equal(editor.stillsEl.hidden, true, '.h3ct-stills must stay hidden when zero stills exist');
  assert.equal(editor.stillsToggleButton.getAttribute('aria-pressed'), 'false');
  editor.stillsToggleButton.click();
  assert.equal(editor.stillsEl.hidden, false, 'Clicking Stills toolbar toggle reveals .h3ct-stills');
  assert.equal(editor.stillsToggleButton.getAttribute('aria-pressed'), 'true');
  editor.stillsToggleButton.click();
  assert.equal(editor.stillsEl.hidden, true, 'Clicking Stills toolbar toggle again hides .h3ct-stills');

  // 5. Clicking Structure prompt switches to Sections mode with Convert to Structured Prompt
  editor.structurePromptButton.click();
  assert.equal(editor.rawPrompt, false);
  assert.equal(editor.structureEl.hidden, false);
  assert.equal(editor.structurePromptButton.hidden, true);
  assert.equal(editor.promptModeEl.hidden, false);
  assert.ok(buttonNamed(editor.structureEl, 'Convert to Structured Prompt'), 'Sections mode exposes Convert to Structured Prompt');

  // 5b. Clicking Raw text clears _structuredOptIn so switching clips and returning stays in Raw text mode
  editor.rawButton.click();
  assert.equal(editor.rawPrompt, true);
  assert.equal(editor.structurePromptButton.hidden, false);
  assert.equal(editor.promptModeEl.hidden, true);

  // 6. Selecting a clip with prompt_spec opens directly in Sections mode
  editor.select(1);
  assert.equal(editor.rawPrompt, false);
  assert.equal(editor.structureEl.hidden, false);
  assert.equal(editor.structurePromptButton.hidden, true);
  assert.equal(editor.promptModeEl.hidden, false);

  // 7. Returning to clip 0 stays in Raw text mode (did not revert to Sections mode)
  editor.select(0);
  assert.equal(editor.rawPrompt, true);
  assert.equal(editor.structureEl.hidden, true);
  assert.equal(editor.structurePromptButton.hidden, false);
  assert.equal(editor.promptModeEl.hidden, true);
});

test('read-only timelines lock core strip inputs and opt-in Story beat trigger while preserving text byte-for-byte', () => {
  const { editor, host } = makeEditor(
    { version: 1, boxes: [{ id: 'b1', frames: 56, exact: true, seed: 7, cut: true, prompt: 'Locked prompt.' }] },
    { readOnly: true },
  );
  const before = host.text;
  assert.equal(editor.framesInput.disabled, true);
  assert.equal(editor.seedInput.disabled, true);
  assert.equal(editor.rollSeedButton.disabled, true);
  assert.equal(editor.promptEl.readOnly, true);
  assert.equal(editor.addBeatButton.disabled, true);
  editor.addBeatButton.click();
  assert.equal(editor.beatWrap.hidden, true);
  assert.equal(host.text, before);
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
    assert.equal(panel.advanced, true, `${tc.code}: clicking pill must reveal Advanced locally`);
    assert.equal(box.prompt_spec.advanced, false, `${tc.code}: spec.advanced must stay unmutated`);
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
