import test from 'node:test';
import assert from 'node:assert/strict';
import {findAll, installDom} from './fake_dom.mjs';

installDom();
const proto = Object.getPrototypeOf(document.createElement('div'));
proto.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 900, bottom: 300, width: 900, height: 300});
if (!('validity' in proto)) Object.defineProperty(proto, 'validity', {get: () => ({valid: true})});
proto.querySelectorAll ??= function querySelectorAll(selector) {
  if (selector === '[data-focus]') return findAll(this, (n) => n.dataset?.focus != null);
  return [];
};
proto.querySelector ??= function querySelector(selector) {
  if (selector === '[data-action="section-picker"]') {
    return findAll(this, (n) => n.dataset?.action === 'section-picker')[0] ?? null;
  }
  return null;
};
proto.setCustomValidity ??= () => {};
proto.focus = function focus() { document.activeElement = this; };
proto.blur = function blur() { if (document.activeElement === this) document.activeElement = null; };
proto.closest ??= function closest(selector) {
  const classes = selector.split(',').map((part) => part.trim()).filter((part) => part.startsWith('.')).map((part) => part.slice(1));
  for (let node = this; node; node = node.parentNode) {
    if (classes.some((cls) => node.classList?.contains?.(cls))) return node;
  }
  return null;
};

globalThis.window ??= {
  addEventListener() {},
  removeEventListener() {},
  devicePixelRatio: 1,
};
globalThis.document.body ??= document.createElement('body');
globalThis.document.documentElement ??= document.createElement('html');
globalThis.document.addEventListener ??= () => {};
globalThis.document.removeEventListener ??= () => {};
globalThis.matchMedia ??= () => ({matches: false, addEventListener() {}, removeEventListener() {}});
globalThis.MutationObserver ??= class { observe() {} disconnect() {} };
globalThis.innerWidth ??= 1440;
globalThis.innerHeight ??= 900;

const {bindTablist, bindSplitter, bindMenuPopover, bindActionButton, syncToggleButton, wireRadioGroup, bindSelectableGroup, bindLabeledControl} = await import('../../web/h3c_a11y.mjs');
const {fillPicturePicker} = await import('../../web/h3c_reference_pictures.mjs');
const {ReferenceReplacements} = await import('../../web/h3c_reference_replacements.mjs');
const {Studio} = await import('../../web/h3c_studio.mjs');
const {StageTransport} = await import('../../web/h3c_transport.mjs');
const {icon} = await import('../../web/h3c_icons.mjs');
const {CameraPickerModal} = await import('../../web/h3c_camera_picker.mjs');
const {LibraryManager} = await import('../../web/h3c_library_manager.mjs');
const {SceneMapPage, SceneMapSection} = await import('../../web/h3c_scene_map_panel.mjs');
const {ReferencePreparationPanel} = await import('../../web/h3c_reference_preparation.mjs');
const {formHarness} = await import('./prompt_form_fixture.mjs');
const {ExpandedTimeline} = await import('../../web/h3c_expanded_timeline.mjs');

// prompt_form_fixture.mjs calls installDom(), so ensure document helpers exist after import
const origCreateElement = globalThis.document.createElement;
globalThis.document.createElement = (tag) => {
  const node = origCreateElement(tag);
  node.style.setProperty ??= (k, v) => { node.style[k] = v; };
  node.style.removeProperty ??= (k) => { delete node.style[k]; };
  return node;
};
globalThis.document.body ??= document.createElement('body');
globalThis.document.documentElement ??= document.createElement('html');
globalThis.document.addEventListener ??= () => {};
globalThis.document.removeEventListener ??= () => {};

function keydown(target, key) {
  let prevented = false;
  let stopped = false;
  target.dispatchEvent({
    type: 'keydown',
    key,
    bubbles: true,
    preventDefault() { prevented = true; },
    stopPropagation() { stopped = true; },
  });
  return {prevented, stopped};
}

test('bindTablist enforces ARIA roles, removes aria-pressed, links IDs, skips hidden tabs, and supports keyboard nav', () => {
  const container = document.createElement('div');
  const panel = document.createElement('div');
  const a = document.createElement('button');
  const b = document.createElement('button');
  const c = document.createElement('button');
  a.setAttribute('aria-pressed', 'true');
  b.hidden = true;
  container.append(a, b, c);

  let selected = 'a';
  const tl = bindTablist({
    container,
    tabs: [{key: 'a', tab: a}, {key: 'b', tab: b}, {key: 'c', tab: c}],
    panel,
    activeKey: selected,
    prefix: 'unit-tl',
    label: 'Unit tabs',
    onSelect: (key) => { selected = key; },
  });

  assert.equal(container.getAttribute('role'), 'tablist');
  assert.equal(container.getAttribute('aria-label'), 'Unit tabs');
  assert.equal(panel.getAttribute('role'), 'tabpanel');
  assert.equal(panel.id, 'unit-tl-panel');
  assert.equal(a.getAttribute('role'), 'tab');
  assert.equal(a.getAttribute('aria-pressed'), null);
  assert.equal(a.getAttribute('aria-selected'), 'true');
  assert.equal(a.getAttribute('aria-controls'), 'unit-tl-panel');
  assert.equal(panel.getAttribute('aria-labelledby'), 'unit-tl-tab-a');
  assert.equal(a.tabIndex, 0);
  assert.equal(b.tabIndex, -1);
  assert.equal(c.tabIndex, -1);

  // ArrowRight skips hidden tab b and selects c
  keydown(a, 'ArrowRight');
  assert.equal(selected, 'c');
  assert.equal(c.getAttribute('aria-selected'), 'true');
  assert.equal(a.getAttribute('aria-selected'), 'false');
  assert.equal(c.tabIndex, 0);
  assert.equal(a.tabIndex, -1);
  assert.equal(panel.getAttribute('aria-labelledby'), 'unit-tl-tab-c');
  assert.equal(document.activeElement, c);

  // Home returns to a
  keydown(c, 'Home');
  assert.equal(selected, 'a');
  assert.equal(document.activeElement, a);

  // End jumps to c
  keydown(a, 'End');
  assert.equal(selected, 'c');
  assert.equal(document.activeElement, c);

  tl.destroy();
});

test('bindSplitter enforces separator ARIA range attributes and updates on sync and keyboard steps', () => {
  const el = document.createElement('div');
  let val = 260;
  let saved = 0;
  const handle = bindSplitter({
    element: el,
    orientation: 'vertical',
    label: 'References width',
    getLimits: () => ({min: 256, max: 576}),
    getValue: () => val,
    formatValueText: (v) => `${v} px`,
    step: 24,
    onStep: (next) => { val = next; },
    onKeyChange: () => { saved += 1; },
  });

  assert.equal(el.getAttribute('role'), 'separator');
  assert.equal(el.getAttribute('aria-orientation'), 'vertical');
  assert.equal(el.getAttribute('aria-label'), 'References width');
  assert.equal(el.tabIndex, 0);
  assert.equal(el.getAttribute('aria-valuemin'), '256');
  assert.equal(el.getAttribute('aria-valuemax'), '576');
  assert.equal(el.getAttribute('aria-valuenow'), '260');
  assert.equal(el.getAttribute('aria-valuetext'), '260 px');

  keydown(el, 'ArrowRight');
  assert.equal(val, 284);
  assert.equal(saved, 1);
  assert.equal(el.getAttribute('aria-valuenow'), '284');
  assert.equal(el.getAttribute('aria-valuetext'), '284 px');

  keydown(el, 'Home');
  assert.equal(val, 256);
  assert.equal(el.getAttribute('aria-valuenow'), '256');

  keydown(el, 'End');
  assert.equal(val, 576);
  assert.equal(el.getAttribute('aria-valuenow'), '576');

  val = 400;
  handle.sync();
  assert.equal(el.getAttribute('aria-valuenow'), '400');
  handle.destroy();
});

test('bindMenuPopover wires menu semantics, initial focus, arrow keys, and Escape focus restoration', () => {
  const trigger = document.createElement('button');
  const menu = document.createElement('div');
  const i1 = document.createElement('button');
  const i2 = document.createElement('button');
  const i3 = document.createElement('button');
  i1.setAttribute('role', 'menuitemradio'); i1.setAttribute('aria-checked', 'false');
  i2.setAttribute('role', 'menuitemradio'); i2.setAttribute('aria-checked', 'true');
  i3.setAttribute('role', 'menuitemradio'); i3.setAttribute('aria-checked', 'false');
  menu.append(i1, i2, i3);

  let closeInfo = null;
  const handle = bindMenuPopover({
    menu,
    trigger,
    items: [i1, i2, i3],
    itemRole: 'menuitemradio',
    label: 'Prompt section',
    onClose: (info) => {
      closeInfo = info;
      handle.destroy(info);
    },
  });

  assert.equal(menu.getAttribute('role'), 'menu');
  assert.equal(menu.getAttribute('aria-label'), 'Prompt section');
  assert.equal(trigger.getAttribute('aria-haspopup'), 'menu');
  assert.equal(trigger.getAttribute('aria-expanded'), 'true');
  assert.equal(document.activeElement, i2);

  keydown(i2, 'ArrowDown');
  assert.equal(document.activeElement, i3);
  keydown(i3, 'ArrowDown');
  assert.equal(document.activeElement, i1);
  keydown(i1, 'End');
  assert.equal(document.activeElement, i3);
  keydown(i3, 'Home');
  assert.equal(document.activeElement, i1);

  keydown(i1, 'Escape');
  assert.equal(closeInfo?.reason, 'escape');
  assert.equal(closeInfo?.restoreFocus, true);
  assert.equal(trigger.getAttribute('aria-expanded'), 'false');
  assert.equal(document.activeElement, trigger);
});

test('Studio workspace tabs omit aria-pressed, preserve storyQuickButton aria-pressed, and splitters expose live range values', () => {
  const studio = new Studio();
  studio.renderNavigation();

  for (const name of ['viewer', 'story', 'cast', 'assets']) {
    const tab = studio.pageButtons[name];
    assert.equal(tab.id, `h3cx-tab-${name}`);
    assert.equal(tab.getAttribute('role'), 'tab');
    assert.equal(tab.getAttribute('aria-pressed'), null, `workspace tab ${name} must not have aria-pressed`);
    assert.equal(tab.getAttribute('aria-controls'), `h3cx-page-${name}`);
  }
  assert.equal(studio.pageButtons.viewer.getAttribute('aria-selected'), 'true');
  assert.equal(studio.pageButtons.viewer.tabIndex, 0);
  assert.equal(studio.pageButtons.story.tabIndex, -1);
  assert.equal(studio.storyQuickButton.getAttribute('aria-pressed'), 'false');

  keydown(studio.pageButtons.viewer, 'ArrowRight');
  assert.equal(studio.focusPage, 'story');
  assert.equal(studio.pageButtons.story.getAttribute('aria-selected'), 'true');
  assert.equal(studio.pageButtons.story.getAttribute('aria-pressed'), null);
  assert.equal(studio.storyQuickButton.getAttribute('aria-pressed'), 'true');
  assert.equal(document.activeElement, studio.pageButtons.story);

  // Splitters (library, media pool, story, bottom)
  const splitters = findAll(studio.root, (n) => n.getAttribute?.('role') === 'separator');
  assert.equal(splitters.length, 4);
  for (const sp of splitters) {
    const min = Number(sp.getAttribute('aria-valuemin'));
    const max = Number(sp.getAttribute('aria-valuemax'));
    const now = Number(sp.getAttribute('aria-valuenow'));
    assert.equal(Number.isFinite(min), true);
    assert.equal(Number.isFinite(max), true);
    assert.equal(Number.isFinite(now), true);
    assert.ok(min <= now && now <= max, `expected ${min} <= ${now} <= ${max}`);
    assert.match(sp.getAttribute('aria-valuetext') ?? '', /^\d+ px$/);
  }

  const libSplit = splitters.find((s) => s.classList.contains('h3cx-split-lib'));
  studio.library.getBoundingClientRect = () => ({left: 0, top: 0, right: 280, bottom: 600, width: 280, height: 600});
  studio.syncSplitters();
  assert.equal(Number(libSplit.getAttribute('aria-valuenow')), 280);
  keydown(libSplit, 'ArrowRight');
  assert.equal(Number(libSplit.getAttribute('aria-valuenow')), 304);
  libSplit.dispatchEvent({type: 'dblclick', bubbles: true, preventDefault() {}});
  assert.equal(studio.layout.lib, null);
  assert.equal(Number(libSplit.getAttribute('aria-valuenow')), 280);
});

test('CameraPickerModal mode tabs link tabpanel and preserve keyboard focus across re-renders', () => {
  const modal = new CameraPickerModal({onApply: () => ({ok: true}), onClear: () => ({ok: true})});
  modal.open({shotNumber: 1, initialMode: 'framing', currentCues: {}});

  const framingTab = modal._modeTabs.get('framing');
  const movementTab = modal._modeTabs.get('movement');
  assert.equal(framingTab.getAttribute('role'), 'tab');
  assert.equal(framingTab.getAttribute('aria-selected'), 'true');
  assert.equal(framingTab.tabIndex, 0);
  assert.equal(movementTab.tabIndex, -1);
  assert.equal(modal._bodyEl.getAttribute('role'), 'tabpanel');
  assert.equal(framingTab.getAttribute('aria-controls'), modal._bodyEl.id);
  assert.equal(modal._bodyEl.getAttribute('aria-labelledby'), framingTab.id);

  keydown(framingTab, 'ArrowRight');
  assert.equal(modal.mode, 'movement');
  const newMovementTab = modal._modeTabs.get('movement');
  assert.equal(newMovementTab.getAttribute('aria-selected'), 'true');
  assert.equal(newMovementTab.tabIndex, 0);
  assert.equal(modal._bodyEl.getAttribute('aria-labelledby'), newMovementTab.id);
  assert.equal(document.activeElement, newMovementTab);
});

test('LibraryManager project view tabs link tabpanel without overwriting listbox role and skip hidden conditional tabs', () => {
  const manager = new LibraryManager({
    adapter: {
      list: async () => ({projects: [], counts: {active: 2, pinned: 1, archived: 0, trash: 0, duplicates: 0, empty: 0}, folders: []}),
      currentId: () => null,
    },
  });
  assert.equal(manager.panelEl.getAttribute('role'), 'tabpanel');
  assert.equal(manager.listEl.getAttribute('role'), 'listbox');
  assert.equal(manager.viewButtons.active.getAttribute('aria-controls'), manager.panelEl.id);
  assert.equal(manager.panelEl.getAttribute('aria-labelledby'), manager.viewButtons.active.id);
  assert.equal(manager.viewButtons.duplicates.hidden, true);
  assert.equal(manager.viewButtons.empty.hidden, true);

  keydown(manager.viewButtons.active, 'End');
  assert.equal(manager.view, 'trash');
  assert.equal(document.activeElement, manager.viewButtons.trash);
  assert.equal(manager.panelEl.getAttribute('aria-labelledby'), manager.viewButtons.trash.id);
});

test('SceneMapPage phase tabs link tabpanel and support keyboard navigation', () => {
  const root = document.createElement('div');
  const page = new SceneMapPage(root);
  assert.equal(page.holder.getAttribute('role'), 'tabpanel');
  assert.equal(page.tabs.opening.getAttribute('aria-controls'), page.holder.id);
  assert.equal(page.holder.getAttribute('aria-labelledby'), page.tabs.opening.id);
  assert.equal(page.tabs.opening.tabIndex, 0);
  assert.equal(page.tabs.end.tabIndex, -1);

  keydown(page.tabs.opening, 'ArrowRight');
  assert.equal(page.phase, 'end');
  assert.equal(page.tabs.end.getAttribute('aria-selected'), 'true');
  assert.equal(page.tabs.end.tabIndex, 0);
  assert.equal(page.holder.getAttribute('aria-labelledby'), page.tabs.end.id);
  assert.equal(document.activeElement, page.tabs.end);
});

test('ReferencePreparationPanel category tabs link workspace tabpanel and preserve focus on keyboard switch', async () => {
  const rows = [{key: 'a', name: 'Mara', category: 'cast', role: 'character', status: 'missing', input_fingerprint: 'a1', included: true, clips: ['A'], prompt: 'Mara', candidates: [], existing_images: []}];
  const editor = {
    state: {boxes: [{id: 'A', frames: 48, cut: true}], reference_preparation: {version: 1, generate: {cast: true, locations: true, props: false}, assets: [], requests: []}},
    readOnly: [], selected: 0, commit() {}, inspectClip() {},
    host: {referenceContext: () => 'fixture', referenceCatalog: async () => rows, stillControls: async () => ({adapter: 'pixels'}), viewUrl: () => '/image'},
  };
  const panel = new ReferencePreparationPanel(editor);
  panel.root.open = true;
  await panel.refresh();

  const workspace = findAll(panel.body, (n) => n.classList?.contains('h3cr-workspace'))[0];
  const tabs = findAll(panel.body, (n) => n.getAttribute?.('role') === 'tab');
  assert.equal(workspace.getAttribute('role'), 'tabpanel');
  assert.equal(tabs[0].getAttribute('aria-controls'), workspace.id);
  assert.equal(workspace.getAttribute('aria-labelledby'), tabs[0].id);

  keydown(tabs[0], 'ArrowRight');
  assert.equal(panel.filter, 'cast');
  const nextTabs = findAll(panel.body, (n) => n.getAttribute?.('role') === 'tab');
  assert.equal(nextTabs[1].getAttribute('aria-selected'), 'true');
  assert.equal(document.activeElement, nextTabs[1]);
});

test('PromptForm section tabs link tabpanel, preserve focus across re-renders, and respect canLeave()', () => {
  const h = formHarness({prompt: 'subject_definitions:\n<Subject 1> is Mara.\nsummary:\nA pause.\nintegrated_multimodal_description:\n[Shot 1] A room.\n[Shot 2] At 00:02.000, doorway.'});
  const getTabs = () => findAll(h.panel.root, (n) => n.getAttribute?.('role') === 'tab');
  const getPanel = () => findAll(h.panel.root, (n) => n.getAttribute?.('role') === 'tabpanel')[0];

  const tabs0 = getTabs();
  const panel0 = getPanel();
  assert.equal(tabs0[0].getAttribute('aria-controls'), panel0.id);
  assert.equal(panel0.getAttribute('aria-labelledby'), tabs0[0].id);

  keydown(tabs0[0], 'ArrowRight');
  assert.equal(h.panel.section, 'summary');
  const tabs1 = getTabs();
  const panel1 = getPanel();
  assert.equal(tabs1[1].getAttribute('aria-selected'), 'true');
  assert.equal(panel1.getAttribute('aria-labelledby'), tabs1[1].id);
  assert.equal(document.activeElement, tabs1[1]);

  // Invalid draft blocks keyboard tab navigation via canLeave()
  h.panel.section = 'integrated_multimodal_description';
  h.panel.render();
  h.input('Shot 2 start (seconds)', '-1');
  assert.equal(h.panel.canLeave(), false);
  const shotsTab = getTabs().find((t) => t.getAttribute('aria-selected') === 'true');
  keydown(shotsTab, 'ArrowRight');
  assert.equal(h.panel.section, 'integrated_multimodal_description');
});

test('ExpandedTimeline _openSectionMenu renders role=menu with keyboard navigation and Escape focus restoration', () => {
  const et = new ExpandedTimeline({
    state: {version: 1, boxes: [{id: 'b1', frames: 48, prompt: 'summary:\nHello.', seed: 1, cut: true}]},
    selected: 0,
    readOnly: [],
    box: () => ({id: 'b1', frames: 48, prompt: 'summary:\nHello.', seed: 1, cut: true}),
  });
  et._composerSection = 'summary';
  const anchor = document.createElement('button');
  anchor.setAttribute('aria-haspopup', 'menu');
  anchor.setAttribute('aria-expanded', 'false');
  et.root.append(anchor);

  const summary = {sections: {sections: {summary: true}, count: 1, total: 6}};
  et._openSectionMenu({id: 'b1'}, summary, anchor);

  const pop = et._activePopover?.el;
  assert.ok(pop);
  assert.equal(pop.getAttribute('role'), 'menu');
  assert.equal(anchor.getAttribute('aria-expanded'), 'true');
  const items = findAll(pop, (n) => n.getAttribute?.('role') === 'menuitemradio');
  assert.ok(items.length >= 2);
  const activeItem = items.find((item) => item.getAttribute('aria-checked') === 'true');
  assert.equal(document.activeElement, activeItem);

  keydown(activeItem, 'ArrowDown');
  assert.notEqual(document.activeElement, activeItem);

  keydown(document.activeElement, 'Escape');
  assert.equal(et._activePopover, null);
  assert.equal(anchor.getAttribute('aria-expanded'), 'false');
  assert.equal(document.activeElement, anchor);

  // Non-menu popovers still default to role="dialog"
  et._openAnchoredPopover('other:b1', anchor, (p) => { p.append(document.createElement('div')); });
  assert.equal(et._activePopover?.el?.getAttribute('role'), 'dialog');
  et._closeSubPopover();
});

test('bindSelectableGroup assigns role=group, removes container tabindex, syncs aria-pressed without DOM churn', () => {
  const container = document.createElement('div');
  container.setAttribute('tabindex', '0');
  const selectBtn = document.createElement('button');
  const siblingAction = document.createElement('button');
  siblingAction.type = 'button';
  container.append(selectBtn, siblingAction);

  const initialChildren = [...container.children];
  const group = bindSelectableGroup({
    container,
    selectButton: selectBtn,
    label: 'Clip 1',
    selected: false,
  });

  assert.equal(container.getAttribute('role'), 'group');
  assert.equal(container.getAttribute('aria-label'), 'Clip 1');
  assert.equal(container.getAttribute('tabindex'), null);
  assert.equal(selectBtn.type, 'button');
  assert.equal(selectBtn.getAttribute('aria-label'), 'Select Clip 1');
  assert.equal(selectBtn.getAttribute('aria-pressed'), 'false');

  group.sync(true);
  assert.equal(selectBtn.getAttribute('aria-pressed'), 'true');
  group.sync({selected: false, label: 'Clip 1 updated', buttonLabel: 'Choose Clip 1'});
  assert.equal(selectBtn.getAttribute('aria-pressed'), 'false');
  assert.equal(container.getAttribute('aria-label'), 'Clip 1 updated');
  assert.equal(selectBtn.getAttribute('aria-label'), 'Choose Clip 1');
  assert.deepEqual([...container.children], initialChildren, 'sync must not insert or remove wrapper DOM nodes');
});

test('ReferenceReplacements renders non-interactive referenceChip inside replacement choice buttons', () => {
  const state = {
    version: 1,
    prompt: '',
    boxes: [{id: 'b1', frames: 39, prompt: 'Use @image1 and @audio1', seed: 1, cut: true}],
    audio_clips: [{slot: 'audio1', start: 0, duration: 2, source_start: 0, source_duration: 4}],
  };
  const connected = {
    images: [
      {name: 'image1', title: 'Hero', preview: 'data:image/png;base64,AAA'},
      {name: 'image2', title: 'Alt Hero', preview: 'data:image/png;base64,BBB'},
    ],
    videos: [],
    video_audios: [],
    audios: [
      {name: 'audio1', title: 'Track 1', mediaFile: {filename: 'a1.wav'}},
      {name: 'audio2', title: 'Track 2', mediaFile: {filename: 'a2.wav'}},
    ],
  };
  const editor = {
    state,
    host: {
      connected: () => connected,
      referenceSources: () => connected,
      viewUrl: (file) => `/view?filename=${file.filename}`,
    },
    referenceOptions: () => [...connected.images, ...connected.audios],
    commit() {},
    renderRefmods() {},
  };
  const replacements = new ReferenceReplacements(editor);
  replacements.dialog.showModal = () => { replacements.dialog.open = true; };
  replacements.dialog.close = () => { replacements.dialog.open = false; };

  // Image replacement choice button must not contain nested role="button" or focusable chip
  replacements.open('image1');
  const imgChoice = findAll(replacements.dialog, (n) => n.tagName === 'BUTTON' && n.dataset?.source === 'image2')[0];
  assert.ok(imgChoice, 'image replacement choice button rendered');
  const imgNested = findAll(imgChoice, (n) => n !== imgChoice && (n.tagName === 'BUTTON' || n.getAttribute?.('role') === 'button' || n.tabIndex === 0));
  assert.equal(imgNested.length, 0, 'image choice button must not nest interactive descendants');

  // Audio replacement choice button must not contain nested audio play <button>
  replacements.open('audio1');
  const audioChoice = findAll(replacements.dialog, (n) => n.tagName === 'BUTTON' && n.dataset?.source === 'audio2')[0];
  assert.ok(audioChoice, 'audio replacement choice button rendered');
  const audioNested = findAll(audioChoice, (n) => n !== audioChoice && (n.tagName === 'BUTTON' || n.getAttribute?.('role') === 'button' || n.tabIndex === 0));
  assert.equal(audioNested.length, 0, 'audio choice button must not nest interactive play buttons');
  replacements.destroy();
});

test('wireRadioGroup enforces radiogroup/radio roles, roving tabIndex, arrow/Home/End nav, skips hidden/disabled, and destroys cleanly', () => {
  const container = document.createElement('div');
  const a = document.createElement('button'); a.dataset.value = 'a';
  const b = document.createElement('button'); b.dataset.value = 'b'; b.hidden = true;
  const c = document.createElement('button'); c.dataset.value = 'c'; c.disabled = true;
  const d = document.createElement('button'); d.dataset.value = 'd';
  container.append(a, b, c, d);

  let selected = 'a';
  const group = wireRadioGroup({
    container,
    items: [a, b, c, d],
    activeKey: selected,
    label: 'Test options',
    onSelect: (key) => { selected = key; },
  });

  assert.equal(container.getAttribute('role'), 'radiogroup');
  assert.equal(container.getAttribute('aria-label'), 'Test options');
  assert.deepEqual([a, b, c, d].map((el) => el.getAttribute('role')), ['radio', 'radio', 'radio', 'radio']);
  assert.deepEqual([a, b, c, d].map((el) => el.tabIndex), [0, -1, -1, -1]);
  assert.equal(a.getAttribute('aria-checked'), 'true');
  assert.equal(d.getAttribute('aria-checked'), 'false');

  // ArrowRight skips hidden b and disabled c -> selects d
  a.focus();
  keydown(a, 'ArrowRight');
  assert.equal(selected, 'd');
  assert.equal(document.activeElement, d);
  assert.deepEqual([a, b, c, d].map((el) => el.tabIndex), [-1, -1, -1, 0]);
  assert.equal(d.getAttribute('aria-checked'), 'true');
  assert.equal(a.getAttribute('aria-checked'), 'false');

  // ArrowDown wraps around from d -> a
  keydown(d, 'ArrowDown');
  assert.equal(selected, 'a');
  assert.equal(document.activeElement, a);

  // ArrowLeft wraps around from a -> d
  keydown(a, 'ArrowLeft');
  assert.equal(selected, 'd');
  assert.equal(document.activeElement, d);

  // ArrowUp moves from d -> a
  keydown(d, 'ArrowUp');
  assert.equal(selected, 'a');
  assert.equal(document.activeElement, a);

  // End and Home
  keydown(a, 'End');
  assert.equal(selected, 'd');
  assert.equal(document.activeElement, d);
  keydown(d, 'Home');
  assert.equal(selected, 'a');
  assert.equal(document.activeElement, a);

  // When checked option becomes hidden, sync() falls back to first interactive option
  a.hidden = true;
  group.sync('a');
  assert.equal(a.tabIndex, -1);
  assert.equal(d.tabIndex, 0);

  // destroy() detaches keydown listener
  a.hidden = false;
  group.sync('a');
  group.destroy();
  keydown(a, 'ArrowRight');
  assert.equal(selected, 'a');
});

test('fillPicturePicker manages roving tabIndex, arrow-key selection, and keeps a valid tab stop while filtering', () => {
  const root = document.createElement('div');
  const refs = Array.from({length: 13}, (_, i) => ({
    name: `image${i + 1}`,
    title: i === 5 ? 'Lighthouse' : `Frame ${i + 1}`,
    preview: `/view?filename=img${i + 1}.png`,
  }));

  let picked = 'image2';
  const renderPicker = (value = picked, none = false) => {
    fillPicturePicker(root, {value, refs, none, label: 'Pick picture'}, (next) => {
      picked = next;
      renderPicker(next, none);
    });
  };
  renderPicker('image2', false);

  const list = findAll(root, (n) => n.getAttribute?.('role') === 'radiogroup')[0];
  assert.ok(list);
  const radios = () => findAll(list, (n) => n.getAttribute?.('role') === 'radio');

  assert.equal(radios().length, 13);
  assert.deepEqual(
    radios().filter((r) => r.tabIndex === 0).map((r) => r.dataset.value),
    ['image2'],
  );
  assert.equal(radios().filter((r) => r.tabIndex === -1).length, 12);

  // ArrowRight selects image3 and moves focus
  const r2 = radios().find((r) => r.dataset.value === 'image2');
  r2.focus();
  keydown(r2, 'ArrowRight');
  assert.equal(picked, 'image3');
  assert.deepEqual(
    radios().filter((r) => r.tabIndex === 0).map((r) => r.dataset.value),
    ['image3'],
  );
  assert.equal(document.activeElement?.dataset?.value, 'image3');

  // End and Home navigation
  keydown(document.activeElement, 'End');
  assert.equal(picked, 'image13');
  assert.equal(document.activeElement?.dataset?.value, 'image13');
  keydown(document.activeElement, 'Home');
  assert.equal(picked, 'image1');
  assert.equal(document.activeElement?.dataset?.value, 'image1');

  // Filtering when no option is selected (value='') still keeps exactly one tabIndex === 0 stop
  renderPicker('', false);
  const filter = findAll(root, (n) => n.classList?.contains('h3cp-filter'))[0];
  assert.equal(filter.hidden, false);
  filter.value = 'lighthouse';
  filter.fire('input');
  assert.deepEqual(radios().map((r) => r.dataset.value), ['image6']);
  assert.deepEqual(radios().map((r) => r.tabIndex), [0]);

  // Filtering when previously selected option is hidden still keeps a valid tabIndex === 0 stop
  filter.value = '';
  filter.fire('input');
  renderPicker('image1', false);
  radios()[0].hidden = true;
  root._h3cpRadioGroup.sync('image1');
  const enabledZero = radios().filter((r) => !r.hidden && r.tabIndex === 0);
  assert.equal(enabledZero.length, 1);
  assert.equal(enabledZero[0].dataset.value, 'image2');
});

test('ReferencePreparationPanel sheet layout radiogroup exposes single roving tab stop and arrow-key selection', async () => {
  const row = {
    key: 'char:mara',
    name: 'Mara',
    category: 'cast',
    role: 'character',
    status: 'missing',
    input_fingerprint: 'a1',
    included: true,
    clips: ['A'],
    prompt: 'Mara',
    candidates: [],
    existing_images: [],
    prompt_parts: [{
      id: 'layout',
      label: 'Character sheet layout',
      where: 'before',
      enabled: true,
      edited: false,
      choice: 'human',
      choices: ['human', 'creature', 'custom'],
      default: 'Default layout',
      text: 'Default layout',
    }],
  };
  let committedChoice = null;
  const editor = {
    state: {boxes: [{id: 'A', frames: 48, cut: true}], reference_preparation: {version: 1, generate: {cast: true, locations: true, props: false}, assets: [], requests: []}},
    readOnly: [],
    selected: 0,
    commit() {
      const asset = editor.state.reference_preparation.assets.find((a) => a.key === row.key);
      committedChoice = asset?.part_overrides?.layout?.choice ?? null;
    },
    inspectClip() {},
    host: {
      referenceContext: () => 'fixture',
      referenceCatalog: async () => [row],
      stillControls: async () => ({adapter: 'pixels'}),
      viewUrl: () => '/image',
    },
  };
  const panel = new ReferencePreparationPanel(editor);
  panel.root.open = true;
  await panel.refresh();

  const group = findAll(panel.body, (n) => n.classList?.contains('h3cr-layouts'))[0];
  assert.ok(group);
  assert.equal(group.getAttribute('role'), 'radiogroup');
  const radios = findAll(group, (n) => n.getAttribute?.('role') === 'radio');
  assert.equal(radios.length, 3);
  assert.deepEqual(radios.map((r) => r.tabIndex), [0, -1, -1]);
  assert.deepEqual(radios.map((r) => r.getAttribute('aria-checked')), ['true', 'false', 'false']);

  radios[0].focus();
  keydown(radios[0], 'ArrowRight');
  assert.equal(committedChoice, 'creature');
  assert.deepEqual(radios.map((r) => r.tabIndex), [-1, 0, -1]);
  assert.deepEqual(radios.map((r) => r.getAttribute('aria-checked')), ['false', 'true', 'false']);
  assert.equal(document.activeElement, radios[1]);

  keydown(radios[1], 'End');
  assert.equal(committedChoice, 'custom');
  assert.equal(radios[2].tabIndex, 0);
  assert.equal(document.activeElement, radios[2]);

  keydown(radios[2], 'Home');
  assert.equal(radios[0].tabIndex, 0);
  assert.equal(document.activeElement, radios[0]);
});

test('bindActionButton preserves keyboard focus on detail===0 clicks and only blurs pointers when opted in', () => {
  const btn = document.createElement('button');
  btn.type = 'button';
  const calls = [];
  const handle = bindActionButton(btn, (_event, meta) => calls.push(meta), {blurOnPointer: true});

  btn.focus();
  assert.equal(document.activeElement, btn);
  // Keyboard-initiated click (detail === 0) must never blur
  btn.dispatchEvent({type: 'click', detail: 0, bubbles: true, preventDefault() {}});
  assert.equal(document.activeElement, btn);
  assert.deepEqual(calls, [{viaKeyboard: true}]);

  // Synthetic click without detail must never blur
  btn.click();
  assert.equal(document.activeElement, btn);
  assert.deepEqual(calls, [{viaKeyboard: true}, {viaKeyboard: true}]);

  // Pointer click (detail === 1) blurs only when blurOnPointer: true
  btn.dispatchEvent({type: 'click', detail: 1, bubbles: true, preventDefault() {}});
  assert.equal(document.activeElement, null);
  assert.deepEqual(calls, [{viaKeyboard: true}, {viaKeyboard: true}, {viaKeyboard: false}]);

  handle.destroy();
  btn.dispatchEvent({type: 'click', detail: 0, bubbles: true, preventDefault() {}});
  assert.equal(calls.length, 3);
});

test('syncToggleButton keeps stable aria-label, updates aria-pressed/class/icon with minimal DOM diff, and preserves captions', () => {
  const btn = document.createElement('button');
  btn.type = 'button';
  const caption = document.createElement('span');
  caption.className = 'h3ci-sr';
  caption.textContent = 'Play';
  btn.append(icon('play'), caption);

  let iconCreations = 0;
  const countedIcon = (name) => {
    iconCreations += 1;
    return icon(name);
  };

  syncToggleButton(btn, {
    pressed: false,
    label: 'Play',
    title: 'Play (Space)',
    iconKey: 'play',
    createIcon: countedIcon,
    activeClass: 'is-active',
  });
  assert.equal(btn.getAttribute('aria-label'), 'Play');
  assert.equal(btn.getAttribute('aria-pressed'), 'false');
  assert.equal(btn.title, 'Play (Space)');
  assert.equal(btn.classList.contains('is-active'), false);
  assert.equal(iconCreations, 1);
  assert.equal(btn.children.length, 2);
  assert.equal(btn.children[1], caption);

  // Repeat sync with same iconKey must not recreate SVG
  syncToggleButton(btn, {
    pressed: false,
    label: 'Play',
    title: 'Play (Space)',
    iconKey: 'play',
    createIcon: countedIcon,
    activeClass: 'is-active',
  });
  assert.equal(iconCreations, 1);

  // Pressed state keeps stable aria-label="Play" and swaps icon to pause
  syncToggleButton(btn, {
    pressed: true,
    label: 'Play',
    title: 'Pause (Space)',
    iconKey: 'pause',
    createIcon: countedIcon,
    activeClass: 'is-active',
  });
  assert.equal(btn.getAttribute('aria-label'), 'Play');
  assert.equal(btn.getAttribute('aria-pressed'), 'true');
  assert.equal(btn.title, 'Pause (Space)');
  assert.equal(btn.classList.contains('is-active'), true);
  assert.equal(iconCreations, 2);
  assert.equal(btn.children.length, 2);
  assert.equal(btn.children[1], caption);
});

test('StageTransport and Studio markerButton preserve keyboard focus, keep stable Play toggle semantics, and avoid double Space toggle', () => {
  const transport = new StageTransport({fps: 24});
  let customClicks = 0;
  const extraBtn = transport.registerAction({
    id: 'test-action',
    label: 'Fix',
    onClick: () => { customClicks += 1; },
  });

  // Keyboard activation on transport and registerAction buttons keeps focus on the button
  for (const btn of [transport.playButton, transport.stepFwdButton, extraBtn]) {
    btn.focus();
    assert.equal(document.activeElement, btn);
    btn.dispatchEvent({type: 'click', detail: 0, bubbles: true, currentTarget: btn, preventDefault() {}});
    assert.equal(document.activeElement, btn, 'keyboard activation must preserve focus');
  }
  assert.equal(customClicks, 1);

  // StageTransport.playButton keeps stable aria-label="Play" and flips aria-pressed + icon
  transport.update({playing: false, hasVideo: true});
  assert.equal(transport.playButton.getAttribute('aria-label'), 'Play');
  assert.equal(transport.playButton.getAttribute('aria-pressed'), 'false');
  assert.equal(transport.playButton.dataset.toggleIcon, 'play');

  transport.update({playing: true, hasVideo: true});
  assert.equal(transport.playButton.getAttribute('aria-label'), 'Play');
  assert.equal(transport.playButton.getAttribute('aria-pressed'), 'true');
  assert.equal(transport.playButton.dataset.toggleIcon, 'pause');

  // Studio markerButton preserves keyboard focus, and Space on a focused transport button toggles playback once
  const studio = new Studio();
  studio.root.hidden = false;
  let markerCalls = 0;
  studio.addOrEditMarkerAtPlayhead = () => { markerCalls += 1; };
  studio.markerButton.focus();
  studio.markerButton.dispatchEvent({type: 'click', detail: 0, bubbles: true, target: studio.markerButton, currentTarget: studio.markerButton, preventDefault() {}});
  assert.equal(markerCalls, 1);
  assert.equal(document.activeElement, studio.markerButton);

  let playToggles = 0;
  studio.togglePlayback = () => { playToggles += 1; };
  studio.transport.playButton.focus();
  let spacePrevented = false;
  studio.key({
    key: ' ',
    code: 'Space',
    target: studio.transport.playButton,
    ctrlKey: false,
    metaKey: false,
    altKey: false,
    shiftKey: false,
    repeat: false,
    defaultPrevented: false,
    isComposing: false,
    preventDefault() { spacePrevented = true; },
    stopPropagation() {},
  });
  assert.equal(spacePrevented, false, 'Studio passes Space through on focused <button> so native button activation handles it once');
  assert.equal(playToggles, 0, 'Studio.key must not double-toggle playback alongside native button activation');
  studio.transport.playButton.dispatchEvent({type: 'click', detail: 0, bubbles: true, target: studio.transport.playButton, currentTarget: studio.transport.playButton, preventDefault() {}});
  assert.equal(playToggles, 1, 'Native Space button click toggles playback once');
  assert.equal(document.activeElement, studio.transport.playButton);
});

test('SceneMapSection editButton moves focus into opened SceneMapPage without blurring to body and releases SwitchSection', () => {
  const pageRoot = document.createElement('div');
  const page = new SceneMapPage(pageRoot);

  const state = {
    version: 1,
    boxes: [{id: 'c1', frames: 48, cut: true, prompt: '', seed: 1, scene_map: {on: true, markers: [], opening: {markers: {}, camera: null}, end: {markers: {}, camera: null}, absent: []}}],
  };
  let openCalls = 0;
  const fakeEditor = {
    state,
    selected: 0,
    readOnly: [],
    box: () => state.boxes[0],
    commit() {},
    host: {
      read: () => '',
      openSceneMap: () => {
        openCalls += 1;
        return page;
      },
    },
  };

  const section = new SceneMapSection(fakeEditor);
  section.root.isConnected = true;
  section.block.set(true);
  section.editButton.focus();
  assert.equal(document.activeElement, section.editButton);

  section.editButton.dispatchEvent({type: 'click', detail: 0, bubbles: true, currentTarget: section.editButton, preventDefault() {}});
  assert.equal(openCalls, 1);
  assert.equal(document.activeElement, page.tabs.opening, 'focus moves cleanly into opened SceneMapPage');
  // Because focus moved out of SwitchSection body, switching to a clip with map off closes SwitchSection cleanly
  assert.equal(section.block.set(false), false);

  // Without openSceneMap handler, keyboard click preserves focus on editButton (never drops to null/body)
  fakeEditor.host.openSceneMap = undefined;
  section.block.set(true);
  section.editButton.focus();
  section.editButton.dispatchEvent({type: 'click', detail: 0, bubbles: true, currentTarget: section.editButton, preventDefault() {}});
  assert.equal(document.activeElement, section.editButton);
});

test('bindLabeledControl removes conflicting aria-label, links unwrapped labels via for/id, and syncs aria-description/aria-describedby without wrapper mutations', () => {
  // 1. Wrapped control: strips manual aria-label, preserves wrapper DOM, attaches aria-description
  const wrappedLabel = document.createElement('label');
  const checkbox = document.createElement('input');
  checkbox.type = 'checkbox';
  checkbox.setAttribute('aria-label', 'Preserve audio pitch');
  const span = document.createElement('span');
  span.textContent = 'Preserve pitch';
  wrappedLabel.append(checkbox, span);

  const childCountBefore = wrappedLabel.childNodes.length;
  const wrappedHandle = bindLabeledControl({
    label: wrappedLabel,
    control: checkbox,
    description: 'Keep original audio pitch with FFmpeg atempo',
  });
  assert.equal(checkbox.getAttribute('aria-label'), null);
  assert.equal(checkbox.getAttribute('aria-description'), 'Keep original audio pitch with FFmpeg atempo');
  assert.equal(wrappedLabel.getAttribute('for'), null, 'wrapped control does not need explicit for/id');
  assert.equal(wrappedLabel.childNodes.length, childCountBefore, 'must not mutate wrapper DOM');

  // Re-applying a stray aria-label and calling sync() clears it and updates description
  checkbox.setAttribute('aria-label', 'Mismatched override');
  wrappedHandle.sync({description: 'Updated audio pitch hint'});
  assert.equal(checkbox.getAttribute('aria-label'), null);
  assert.equal(checkbox.getAttribute('aria-description'), 'Updated audio pitch hint');
  wrappedHandle.sync({description: ''});
  assert.equal(checkbox.getAttribute('aria-description'), null);

  // 2. Unwrapped label + control: links via id/for and supports describedBy elements + IDs
  const externalLabel = document.createElement('label');
  externalLabel.textContent = 'Description (optional)';
  const input = document.createElement('input');
  input.type = 'text';
  input.setAttribute('aria-label', 'Preset description');
  const hintNode = document.createElement('span');
  hintNode.textContent = 'Shown in preset menu';

  const extHandle = bindLabeledControl({
    label: externalLabel,
    control: input,
    describedBy: [hintNode, 'extra-hint'],
    idPrefix: 'preset-desc',
  });
  assert.equal(input.getAttribute('aria-label'), null);
  assert.ok(input.id.startsWith('preset-desc-'));
  assert.equal(externalLabel.getAttribute('for'), input.id);
  assert.equal(externalLabel.htmlFor, input.id);
  assert.ok(hintNode.id.startsWith('preset-desc-desc-'));
  assert.equal(input.getAttribute('aria-describedby'), `${hintNode.id} extra-hint`);

  extHandle.sync({describedBy: []});
  assert.equal(input.getAttribute('aria-describedby'), null);

  // 3. Merging ownedDescribedBy preserves pre-existing validation/external hints
  const validatedInput = document.createElement('input');
  validatedInput.type = 'text';
  validatedInput.setAttribute('aria-describedby', 'ext-validation-err');
  const validatedLabel = document.createElement('label');
  validatedLabel.append(Object.assign(document.createElement('span'), {textContent: 'Clip name'}), validatedInput);
  const ownedHint = document.createElement('span');
  ownedHint.textContent = 'Shown on timeline';

  const validatedHandle = bindLabeledControl({
    label: validatedLabel,
    control: validatedInput,
    describedBy: [ownedHint, 'extra-hint'],
    idPrefix: 'clip-name',
  });
  assert.equal(validatedInput.getAttribute('aria-describedby'), `ext-validation-err ${ownedHint.id} extra-hint`);
  validatedHandle.sync({describedBy: ['only-new-hint']});
  assert.equal(validatedInput.getAttribute('aria-describedby'), 'ext-validation-err only-new-hint');
  validatedHandle.sync({describedBy: []});
  assert.equal(
    validatedInput.getAttribute('aria-describedby'),
    'ext-validation-err',
    'clearing owned describedBy must preserve pre-existing external/validation IDs',
  );

  // 4. Empty <label> wrapper (excluding nested control subtrees) must NOT strip aria-label (WCAG 4.1.2)
  const emptyLabel = document.createElement('label');
  const wrappedSelect = document.createElement('select');
  wrappedSelect.setAttribute('aria-label', 'Fallback select name');
  const opt = document.createElement('option');
  opt.textContent = 'Option A';
  wrappedSelect.append(opt);
  emptyLabel.append(wrappedSelect);
  bindLabeledControl({label: emptyLabel, control: wrappedSelect});
  assert.equal(
    wrappedSelect.getAttribute('aria-label'),
    'Fallback select name',
    'empty <label> wrapper must keep aria-label so control is not left unnamed',
  );

  // 5. Non-<label> element with text wires aria-labelledby (merging pre-existing IDs) and never sets htmlFor;
  //    empty non-<label> leaves aria-label intact
  const spanLabel = document.createElement('span');
  spanLabel.textContent = 'Custom heading';
  const spanControl = document.createElement('input');
  spanControl.type = 'text';
  spanControl.setAttribute('aria-label', 'Old override');
  spanControl.setAttribute('aria-labelledby', 'ext-prefix-id');
  const spanHandle = bindLabeledControl({
    label: spanLabel,
    control: spanControl,
    idPrefix: 'span-field',
  });
  assert.ok(spanLabel.id.startsWith('span-field-label-'));
  assert.equal(spanLabel.getAttribute('for'), null, 'non-<label> must not receive htmlFor/for');
  assert.equal(spanControl.getAttribute('aria-labelledby'), `ext-prefix-id ${spanLabel.id}`);
  assert.equal(spanControl.getAttribute('aria-label'), null);

  // Switching to a native <label> cleans up owned aria-labelledby while preserving ext-prefix-id,
  // and persists currentLabel across subsequent sync({description}) calls
  const newNativeLabel = document.createElement('label');
  newNativeLabel.textContent = 'Rebound native label';
  spanHandle.sync({label: newNativeLabel});
  assert.equal(spanControl.getAttribute('aria-labelledby'), 'ext-prefix-id');
  assert.equal(newNativeLabel.getAttribute('for'), spanControl.id);

  // sync(null) must not throw, and sync({description}) retains newNativeLabel
  assert.doesNotThrow(() => spanHandle.sync(null));
  spanControl.setAttribute('aria-label', 'Stray override');
  spanHandle.sync({description: 'Persisted label check'});
  assert.equal(spanControl.getAttribute('aria-label'), null, 'persisted currentLabel must remain active across sync({description})');
  assert.equal(spanControl.getAttribute('aria-description'), 'Persisted label check');
  assert.equal(newNativeLabel.getAttribute('for'), spanControl.id);

  // Empty non-<label> preserves aria-label
  const emptySpan = document.createElement('span');
  const unnamedInput = document.createElement('input');
  unnamedInput.setAttribute('aria-label', 'Keep me');
  bindLabeledControl({label: emptySpan, control: unnamedInput});
  assert.equal(unnamedInput.getAttribute('aria-label'), 'Keep me');
  assert.equal(unnamedInput.getAttribute('aria-labelledby'), null);
});

