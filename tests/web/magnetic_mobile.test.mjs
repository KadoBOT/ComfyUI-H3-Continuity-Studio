import test from 'node:test';
import assert from 'node:assert/strict';
import {buttonNamed, findAll, installDom} from './fake_dom.mjs';

installDom();
const element = Object.getPrototypeOf(document.createElement('div'));
element.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 390, bottom: 844, width: 390, height: 844});
if (!('validity' in element)) Object.defineProperty(element, 'validity', {get: () => ({valid: true})});
if (!('isConnected' in element)) Object.defineProperty(element, 'isConnected', {get() { return !!this.parentNode; }});
element.querySelectorAll ??= function (selector) {
  const match = (node) => {
    if (selector === 'details') return node.tagName === 'DETAILS';
    if (selector === 'video:not(.h3cx-live)') return node.tagName === 'VIDEO' && !node.classList?.contains?.('h3cx-live');
    if (selector === '.h3cx-live') return node.classList?.contains?.('h3cx-live');
    if (selector.startsWith('.')) return node.classList?.contains?.(selector.slice(1));
    if (selector.startsWith('[')) {
      const m = /^\[([^=\]]+)(?:="([^"]*)")?\]$/.exec(selector);
      if (!m) return false;
      const val = node.getAttribute?.(m[1]);
      return m[2] === undefined ? val != null : val === m[2];
    }
    return node.tagName === selector.toUpperCase();
  };
  return findAll(this, (n) => n !== this && match(n));
};
element.querySelector ??= function (selector) { return this.querySelectorAll(selector)[0] ?? null; };
element.matches ??= function (selector) {
  return selector.split(',').some((part) => {
    const s = part.trim();
    if (s.startsWith('.')) return this.classList?.contains?.(s.slice(1));
    return this.tagName === s.toUpperCase();
  });
};
element.closest ??= function (selector) {
  for (let cur = this; cur; cur = cur.parentNode) {
    if (cur.matches?.(selector)) return cur;
  }
  return null;
};
element.setCustomValidity ??= () => {};
element.focus = function () { document.activeElement = this; };
element.blur = function () { if (document.activeElement === this) document.activeElement = null; };
element.pause ??= () => {};
element.load ??= () => {};
element.play ??= () => Promise.resolve();
element.scrollIntoView ??= () => {};
element.insertBefore ??= function (node, ref) {
  node.parentNode?.removeChild(node);
  const idx = ref ? this.childNodes.indexOf(ref) : -1;
  if (idx < 0) this.childNodes.push(node);
  else this.childNodes.splice(idx, 0, node);
  node.parentNode = this;
};
if (!('nextSibling' in element)) {
  Object.defineProperty(element, 'nextSibling', {
    get() {
      const siblings = this.parentNode?.childNodes ?? [];
      const i = siblings.indexOf(this);
      return i >= 0 ? siblings[i + 1] ?? null : null;
    },
  });
}
if (!('previousSibling' in element)) {
  Object.defineProperty(element, 'previousSibling', {
    get() {
      const siblings = this.parentNode?.childNodes ?? [];
      const i = siblings.indexOf(this);
      return i > 0 ? siblings[i - 1] ?? null : null;
    },
  });
}
element.showModal ??= function () { this.open = true; };
element.close ??= function () { this.open = false; };
const origCreate = document.createElement;
document.createElement = (tag) => {
  const node = origCreate(tag);
  Object.defineProperty(node, 'src', {
    get: () => node.getAttribute('src'),
    set: (v) => node.setAttribute('src', v),
  });
  Object.defineProperty(node, 'href', {
    get: () => node.getAttribute('href'),
    set: (v) => node.setAttribute('href', v),
  });
  if (tag === 'video') node.currentTime = 0;
  node.style.setProperty ??= function (k, v) { this[k] = v; };
  node.style.removeProperty ??= function (k) { delete this[k]; };
  return node;
};
document.body = document.createElement('body');
document.documentElement = document.createElement('html');
document.addEventListener ??= () => {};
document.removeEventListener ??= () => {};
globalThis.window ??= globalThis;
globalThis.innerWidth = 390;
globalThis.innerHeight = 844;

const MOBILE_QUERY = '(max-width:600px), (max-width:1100px) and (max-height:500px)';
globalThis.matchMedia = (query) => ({
  matches: query === MOBILE_QUERY || query === '(max-width:899px)',
  media: query,
  addEventListener() {},
  removeEventListener() {},
});
globalThis.getComputedStyle ??= () => new Proxy({}, {get: () => ''});
globalThis.MutationObserver ??= class { observe() {} disconnect() {} };
globalThis.CustomEvent ??= class CustomEvent {
  constructor(type, init = {}) {
    this.type = type;
    this.bubbles = !!init.bubbles;
    this.detail = init.detail;
  }
  preventDefault() {}
  stopPropagation() {}
};

const {injectMagneticTheme} = await import('../../web/h3c_magnetic_theme.mjs');
const {Studio} = await import('../../web/h3c_studio.mjs');
const {TimelineEditor} = await import('../../web/h3c_timeline_editor.mjs');
const {idleWatch} = await import('../../web/h3c_render_watch.mjs');

function makeHost() {
  const doc = {
    version: 1,
    prompt: 'Cinematic 35mm.',
    story: {title: 'Rainy Porch', premise: 'A letter arrives.', rules: '', template: '', idea_images: [], continuity_notes: ''},
    boxes: [
      {id: 'b1', frames: 48, exact: true, prompt: 'Wide porch.', beat: 'Answers door.', seed: 101, cut: true, memory: 'off'},
      {id: 'b2', frames: 48, exact: true, prompt: 'Opens envelope.', beat: 'Reads letter.', seed: 102, cut: false, memory: 'off'},
    ],
  };
  let text = JSON.stringify(doc);
  const editorHost = {
    read: () => text,
    write: (v) => { text = v; },
    context: () => 22,
    connected: () => ({images: [{name: 'image1', title: 'Porch', preview: '/view/p.png'}], audios: [], videos: [], video_audios: []}),
    viewUrl: (file) => `/view?filename=${file.filename}`,
    changed() {},
    async queue() {},
  };
  const editor = new TimelineEditor(editorHost);
  const savedBar = document.createElement('div');
  savedBar.textContent = 'Saved';
  return {
    editor,
    savedBar,
    node: {id: 12},
    title: () => 'Rainy Porch',
    sequenceName: () => 'rainy_porch',
    watch: () => idleWatch(),
    runningBox: () => null,
    titleOf: () => '',
    viewUrl: (file) => `/view?filename=${file.filename}`,
    history: {canUndo: false, canRedo: false, index: 0, entries: [{label: 'Initial', time: Date.now()}], endGroup() {}},
    saved: {flush: async () => {}},
    projectStore: {
      projectId: 'proj-m',
      loadProject: async () => ({project: {id: 'proj-m', revision: 1}, checkpoints: []}),
      saveCheckpoint: async () => ({ok: true}),
    },
    storyClient: {
      loadSettings: async () => ({ok: true, active_backend: 'comfy_node', settings: {preferred_backend: 'auto'}}),
      getTemplates: async () => ({templates: [], folder: ''}),
    },
    undo() {},
    redo() {},
    stop() {},
  };
}

test('mobile 5-tab nav exposes Viewer, Clip, Media, Timeline and More with all Rail drawers reachable', () => {
  injectMagneticTheme();
  const host = makeHost();
  const studio = new Studio();
  studio.open(host);

  // 1. Exactly 5 bottom nav buttons: Viewer, Clip, Media, Timeline, More
  const navButtons = findAll(studio.mobileNav, (n) => n.tagName === 'BUTTON');
  assert.deepEqual(
    navButtons.map((b) => b.textContent.trim()),
    ['Viewer', 'Clip', 'Media', 'Timeline', 'More'],
  );

  // 2. Default mobile view is Viewer
  assert.equal(studio.root.dataset.mobilePage, 'viewer');
  assert.equal(studio.mobileMore.hidden, true);

  // 3. Tapping More exposes Story, Cast, Audio, Text, Stills, and Project settings
  buttonNamed(studio.mobileNav, 'More').click();
  assert.equal(studio.root.dataset.mobilePage, 'more');
  assert.equal(studio.mobileMore.hidden, false);

  for (const label of ['Story', 'Cast', 'Audio', 'Text', 'Stills']) {
    const toolBtn = buttonNamed(studio.mobileMore, label);
    assert.ok(toolBtn, `More exposes ${label}`);
    toolBtn.click();
    assert.equal(studio.activeDrawer, label.toLowerCase(), `clicking ${label} in More opens ${label} drawer`);
    assert.equal(studio.root.dataset.mobilePage, 'media', `${label} drawer displays in mobile drawer slot`);
    // Return to More for next check
    buttonNamed(studio.mobileNav, 'More').click();
  }

  // Project settings is reachable from More
  const settingsBtn = buttonNamed(studio.mobileMore, 'Project settings');
  assert.ok(settingsBtn, 'More exposes Project settings');
  settingsBtn.click();
  assert.equal(studio.projectDialog.open, true, 'Project settings dialog opens from More');
  studio.projectDialog.close();

  // 4. Tapping Media ALWAYS opens the unified Media drawer (even after another Rail drawer was active!)
  buttonNamed(studio.mobileNav, 'More').click();
  buttonNamed(studio.mobileMore, 'Story').click();
  assert.equal(studio.activeDrawer, 'story');
  buttonNamed(studio.mobileNav, 'Media').click();
  assert.equal(studio.activeDrawer, 'media', 'Media tab switches directly to unified Media drawer');
  assert.equal(studio.root.dataset.mobilePage, 'media');
  assert.equal(studio.drawerPanes.media.hidden, false);

  // 5. Closing drawer on mobile returns cleanly to Viewer (no blank screen)
  studio.openDrawer(null);
  assert.equal(studio.root.dataset.mobilePage, 'viewer');

  // 6. Tapping Clip and Timeline switch mobile pages cleanly
  buttonNamed(studio.mobileNav, 'Clip').click();
  assert.equal(studio.root.dataset.mobilePage, 'clip');
  buttonNamed(studio.mobileNav, 'Timeline').click();
  assert.equal(studio.root.dataset.mobilePage, 'timeline');
  buttonNamed(studio.mobileNav, 'Viewer').click();
  assert.equal(studio.root.dataset.mobilePage, 'viewer');

  // 7. Mobile CSS enforces >= 44px touch targets and 5-column bottom nav under MOBILE_QUERY
  const themeCss = document.getElementById('h3m-style')?.textContent ?? '';
  assert.ok(themeCss.includes(MOBILE_QUERY), 'theme defines MOBILE_QUERY media rule');
  assert.ok(themeCss.includes('min-height: 44px'), 'mobile controls enforce >= 44px touch targets');
  assert.ok(themeCss.includes('grid-template-columns: repeat(5, minmax(0, 1fr))'), 'mobile nav uses 5-column grid');

  studio.close();
  host.editor.destroy();
});
