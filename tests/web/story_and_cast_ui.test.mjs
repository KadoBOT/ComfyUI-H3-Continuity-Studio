import test from 'node:test';
import assert from 'node:assert/strict';
import { buttonNamed, findAll, installDom } from './fake_dom.mjs';

function setupStudioDom() {
  installDom();
  const body = document.createElement('body');
  const docEl = document.createElement('html');
  document.body = body;
  document.documentElement = docEl;
  const proto = Object.getPrototypeOf(document.createElement('div'));
  Object.defineProperty(proto, 'isConnected', {
    configurable: true,
    get() {
      let cur = this;
      while (cur) {
        if (cur === document.body || cur === document.head) return true;
        cur = cur.parentNode;
      }
      return false;
    },
  });
  Object.defineProperty(proto, 'nextSibling', {
    configurable: true,
    get() {
      const list = this.parentNode?.childNodes;
      if (!list) return null;
      const i = list.indexOf(this);
      return i >= 0 && i + 1 < list.length ? list[i + 1] : null;
    },
  });
  proto.insertBefore ??= function insertBefore(node, ref) {
    node.parentNode?.removeChild(node);
    const idx = ref ? this.childNodes.indexOf(ref) : -1;
    if (idx < 0) this.childNodes.push(node);
    else this.childNodes.splice(idx, 0, node);
    node.parentNode = this;
    return node;
  };
  proto.getBoundingClientRect ??= () => ({ left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100 });
  proto.getClientRects ??= () => [proto.getBoundingClientRect()];
  proto.setCustomValidity ??= () => {};
  proto.checkValidity ??= () => true;
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', { get: () => ({ valid: true }) });
  proto.focus ??= function focus() { document.activeElement = this; };
  proto.blur ??= function blur() { if (document.activeElement === this) document.activeElement = null; };
  proto.matches ??= function matches(selector) {
    const tag = this.tagName?.toLowerCase() ?? '';
    return selector.split(',').some((raw) => {
      const s = raw.trim();
      if (!s) return false;
      if (s === tag) return true;
      if (s.startsWith('.') && this.classList?.contains(s.slice(1))) return true;
      return false;
    });
  };
  proto.closest ??= function closest(selector) {
    for (let cur = this; cur; cur = cur.parentNode) {
      if (cur.matches?.(selector)) return cur;
    }
    return null;
  };
  proto.querySelector ??= function querySelector(selector) {
    return this.querySelectorAll(selector)[0] ?? null;
  };
  proto.querySelectorAll ??= function querySelectorAll(selector) {
    const matchOne = (node, s) => {
      if (s === 'video:not(.h3cx-live)') return node.tagName === 'VIDEO' && !node.classList?.contains('h3cx-live');
      if (s.startsWith('.')) return Boolean(node.classList?.contains(s.slice(1)));
      if (s.startsWith('[') && s.endsWith(']')) {
        const inner = s.slice(1, -1);
        const eq = inner.indexOf('=');
        if (eq < 0) return node.getAttribute?.(inner) != null;
        const k = inner.slice(0, eq).trim();
        const v = inner.slice(eq + 1).trim().replace(/^["']|["']$/g, '');
        return node.getAttribute?.(k) === v;
      }
      return node.tagName?.toLowerCase() === s.toLowerCase();
    };
    const parts = selector.split(',').map((p) => p.trim()).filter(Boolean);
    return findAll(this, (node) => node !== this && parts.some((p) => matchOne(node, p)));
  };
  proto.pause ??= function pause() { this.paused = true; };
  proto.play ??= function play() { this.paused = false; return Promise.resolve(); };
  proto.load ??= () => {};
  proto.showModal ??= function showModal() { this.open = true; };
  proto.close ??= function close() { this.open = false; };
  proto.scrollIntoView ??= () => {};
  proto.setPointerCapture ??= () => {};
  proto.releasePointerCapture ??= () => {};
  proto.click = function click() {
    if (!this.disabled) {
      this.dispatchEvent({ type: 'click', target: this, bubbles: true, button: 0, preventDefault() {}, stopPropagation() {} });
    }
  };
  const patchStyle = (node) => {
    node.style.setProperty = function setProperty(k, v) { this[k] = v; };
    node.style.removeProperty = function removeProperty(k) { delete this[k]; };
    return node;
  };
  patchStyle(body);
  patchStyle(docEl);
  const origCreate = document.createElement.bind(document);
  document.createElement = (tag) => {
    const node = patchStyle(origCreate(tag));
    if (String(tag).toLowerCase() === 'video') {
      node.paused = true;
      node.currentTime = 0;
      node.duration = 10;
      node.readyState = 2;
      node.playbackRate = 1;
    }
    return node;
  };
  document.addEventListener ??= () => {};
  document.removeEventListener ??= () => {};
  globalThis.window = globalThis;
  globalThis.addEventListener ??= () => {};
  globalThis.removeEventListener ??= () => {};
  globalThis.innerWidth = 1440;
  globalThis.innerHeight = 900;
  globalThis.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  globalThis.MutationObserver = class { observe() {} disconnect() {} };
  globalThis.localStorage = { getItem: () => null, setItem() {} };
  globalThis.Event ??= class Event {
    constructor(type, init = {}) {
      this.type = type;
      this.bubbles = Boolean(init.bubbles);
    }
    preventDefault() {}
    stopPropagation() {}
  };
  globalThis.CustomEvent ??= class CustomEvent {
    constructor(type, init = {}) {
      this.type = type;
      this.bubbles = Boolean(init.bubbles);
      this.detail = init.detail;
    }
    preventDefault() {}
    stopPropagation() {}
  };
  globalThis.getComputedStyle = () => ({ getPropertyValue: () => '', paddingLeft: '0px', paddingRight: '0px' });
  globalThis.requestAnimationFrame = () => 1;
  globalThis.cancelAnimationFrame = () => {};
}

const byAria = (root, label) => findAll(root, (node) => node.getAttribute?.('aria-label') === label)[0];
const byClass = (root, name) => findAll(root, (node) => node.classList?.contains(name));
const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

async function makeHarness(doc, {
  status = null,
  hasTextAi = true,
  hasTextGenerator = false,
  story = null,
  connected = { images: [{ name: 'image1', kind: 'image', title: 'Hero' }], audios: [], videos: [], video_audios: [] },
  storySettings = { preferred_backend: 'http', base_url: 'https://api.example.com/v1', model: 'gpt-4.1', thinking: 'on', chunk_media_mode: 'auto' },
} = {}) {
  setupStudioDom();
  const [{ Studio }, { TimelineEditor }, { TimelineFace }, model] = await Promise.all([
    import('../../web/h3c_studio.mjs'),
    import('../../web/h3c_timeline_editor.mjs'),
    import('../../web/h3c_timeline_face.mjs'),
    import('../../web/h3c_timeline_model.mjs'),
  ]);

  const calls = {
    write: [],
    outline: [],
    expand: [],
    ripple: [],
    cast: [],
    editStory: [],
    assist: [],
    savedSettings: [],
    cancelled: 0,
  };

  let currentSettings = { ...storySettings };
  const storyClient = {
    getTemplates: async () => ({ ok: true, templates: [{ id: 'custom:noir.md', name: 'Noir' }], examples: [] }),
    loadSettings: async () => ({
      ok: true,
      active_backend: currentSettings.preferred_backend || 'http',
      settings: { ...currentSettings },
      hosts: [],
      has_key: true,
    }),
    saveSettings: async (payload) => {
      calls.savedSettings.push(payload);
      currentSettings = { ...currentSettings, ...payload };
      return { ok: true, active_backend: 'http', settings: { ...currentSettings } };
    },
  };

  let aiHttpReady = Boolean(hasTextAi);
  let textGenConnected = Boolean(hasTextGenerator);
  let storyNode = story;
  let connectedRefs = connected;
  let studioRef = null;
  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(value) { this.text = value; },
    context: () => 39,
    connected: () => connectedRefs,
    setConnected(next) { connectedRefs = next; },
    viewUrl: (file) => `/view?filename=${file.filename}`,
    changed() {},
    undoStep() {},
    refresh() {},
    sequenceName: () => 'story-seq',
    hasVideo: () => true,
    hasTextGenerator: () => textGenConnected,
    setTextGenerator(next) { textGenConnected = Boolean(next); },
    hasTextAi: () => Boolean(textGenConnected || aiHttpReady),
    setAiHttpReady(ready) {
      aiHttpReady = Boolean(ready);
      studioRef?.syncStarterCta?.();
    },
    history: { canUndo: false, canRedo: false, entries: [], index: 0, endGroup() {} },
    watch: () => ({ running: false, preview: null }),
    runningBox: () => null,
    title: () => 'Story Sequence',
    titleOf: (id) => id,
    savedBar: document.createElement('span'),
    storyClient,
    story: () => storyNode,
    setStory(next) { storyNode = next; },
    bible: async (body) => ({ ok: true, subjects: [], in_force: {}, bible: body.bible ?? host.editor.state.bible }),
    runStoryWrite: async (opts) => {
      calls.write.push(opts);
      opts?.onProgress?.({ state: 'running', progress: 'Writing clip 1 of 2…' });
      return {
        notes: ['Planned 2 clips (~30s).'],
        suggestions: [{ what: 'Mara portrait', description: 'Upload a reference portrait for Mara.', why: 'Keeps face consistent', boxes: [1, 2] }],
        cast_changes: { created: ['Mara', 'Harbor'], updated: [], removed: [], style_updated: true },
        expanded_box_ids: ['b1', 'b2'],
      };
    },
    runStoryOutline: async (opts) => {
      calls.outline.push(opts);
      return {
        notes: ['Outline ready.'],
        suggestions: [],
        cast_changes: { created: ['Mara'], updated: [], removed: [], style_updated: false },
      };
    },
    runStoryExpand: async (boxId, opts) => {
      calls.expand.push({ boxId, ...opts });
      return {
        notes: ['Clip expanded.'],
        cast_changes: { created: ['Lantern'], updated: [], removed: [], style_updated: false },
      };
    },
    runStoryRipple: async (fromBoxId, opts) => {
      calls.ripple.push({ fromBoxId, ...opts });
      return {
        notes: ['Updated 1 downstream clip.'],
        cast_changes: { created: [], updated: ['Mara'], removed: [], style_updated: false },
        expanded_box_ids: ['b2'],
      };
    },
    runStoryCast: async (opts) => {
      calls.cast.push(opts);
      opts?.onProgress?.({ state: 'running', message: 'Syncing Cast…' });
      return {
        notes: ['Cast synced.'],
        cast_changes: { created: ['Detective Nox'], updated: ['Mara'], removed: [], style_updated: true },
        bound_box_ids: ['b1', 'b2'],
      };
    },
    editStory: async (edit, onProgress) => {
      calls.editStory.push(edit);
      onProgress?.({ state: 'running', message: 'Revising clip…' });
      return {
        note: 'Clip revised.',
        cast_changes: { created: ['Raincoat'], updated: [], removed: [], style_updated: false },
      };
    },
    assistPromptField: async (payload) => {
      calls.assist.push(payload);
      return { ok: true, text: `AI proposal for ${payload.field_key}`, backend: 'http' };
    },
    cancelStoryJob: () => { calls.cancelled += 1; },
  };

  const editor = new TimelineEditor(host);
  host.editor = editor;
  if (status) editor.setStatus(status);
  const studio = new Studio();
  studioRef = studio;
  studio.host = host;
  studio.root.hidden = false;
  document.body.append(studio.root);
  studio.borrow();
  studio.refresh();
  return { studio, editor, host, calls, TimelineFace, model };
}

test('Blank Studio starter CTA and empty Inspector default to core clip writing and gate AI Story & Cast on live readiness', async () => {
  // 1. 0-clip blank timeline with NO AI backend and NO references/Cast
  const { studio, editor, host, TimelineFace } = await makeHarness(
    { version: 1, prompt: '', boxes: [] },
    {
      hasTextAi: false,
      hasTextGenerator: false,
      story: null,
      connected: { images: [], audios: [], videos: [], video_audios: [] },
      storySettings: { preferred_backend: 'http', base_url: '', model: '', thinking: 'on', chunk_media_mode: 'auto' },
    },
  );

  // TimelineFace optional Story button
  let storyOpened = 0;
  const faceWithStory = new TimelineFace({ open: () => {}, openStory: () => { storyOpened += 1; } });
  const faceStoryBtn = buttonNamed(faceWithStory.root, 'Story');
  assert.ok(faceStoryBtn, 'TimelineFace renders Story quick-open button when openStory is provided');
  faceStoryBtn.click();
  assert.equal(storyOpened, 1);

  const faceWithoutStory = new TimelineFace({ open: () => {} });
  const absentStoryBtn = findAll(faceWithoutStory.root, (n) => n.tagName === 'BUTTON' && n.textContent.trim() === 'Story');
  assert.equal(absentStoryBtn.length, 0, 'TimelineFace omits Story button when openStory is absent');

  // Starter CTA shows core clip button first, hides + Add second clip at 0 clips, and hides unwired AI Story & Cast
  assert.equal(studio.starterCta.hidden, false, 'starter CTA is visible on 0-clip blank timeline');
  const startClipBtn = buttonNamed(studio.starterCta, 'Start writing Clip 1');
  const addSecondBtn = buttonNamed(studio.starterCta, '+ Add second clip');
  const starterWriteBtn = buttonNamed(studio.starterCta, 'Write full story with AI');
  const starterCastBtn = buttonNamed(studio.starterCta, 'Open Cast');
  assert.ok(startClipBtn && startClipBtn.classList.contains('h3ct-primary'), 'Start writing Clip 1 is the primary starter CTA');
  assert.equal(startClipBtn.hidden, false);
  assert.ok(addSecondBtn && !addSecondBtn.classList.contains('h3ct-primary'), '+ Add second clip is a secondary starter CTA');
  assert.equal(addSecondBtn.hidden, true, '+ Add second clip is hidden when timeline has 0 clips');
  assert.ok(starterWriteBtn && !starterWriteBtn.classList.contains('h3ct-primary'), 'Write full story with AI is a secondary button');
  assert.equal(starterWriteBtn.hidden, true, 'Write full story with AI is hidden when no AI backend is ready');
  assert.ok(starterCastBtn);
  assert.equal(starterCastBtn.hidden, true, 'Open Cast is hidden when no references or Cast entities exist');

  // Stage starter template cards appear once with concise join metadata
  assert.equal(studio.starterTemplatesRow.hidden, false, 'starter templates row is visible on 0-clip timeline');
  assert.equal(studio.starterTemplateCards.length, 3);
  for (const card of studio.starterTemplateCards) {
    assert.ok(card.textContent.includes('continue'), 'stage template card shows continuing join metadata');
  }

  // Unwired Story & Cast workspace tabs move into the compact + Tools menu until wired or populated
  assert.equal(studio.pageButtons.story.hidden, true);
  assert.equal(studio.pageButtons.cast.hidden, true);
  assert.equal(studio.toolsMenuWrap.hidden, false);
  assert.equal(studio.toolsMenuItems.story.hidden, false);
  assert.equal(studio.toolsMenuItems.cast.hidden, false);
  assert.equal(studio.storyQuickButton.hidden, true);

  // Empty Inspector on desktop is calm guidance only (no duplicate starter template buttons, + Add Clip 1 hidden on desktop)
  assert.equal(studio.emptyInspector.hidden, false, 'emptyInspector is visible on 0-clip timeline');
  assert.ok(studio.emptyInspector.textContent.includes('Select a clip on the Timeline'), 'emptyInspector shows calm desktop guidance');
  const emptyTemplateBtns = findAll(studio.emptyInspector, (n) => n.tagName === 'BUTTON' && Boolean(n.dataset?.starterTemplate));
  assert.equal(emptyTemplateBtns.length, 0, 'emptyInspector does not duplicate starter template buttons');
  const emptyAddClipBtn = buttonNamed(studio.emptyInspector, '+ Add Clip 1');
  assert.ok(emptyAddClipBtn && emptyAddClipBtn.classList.contains('h3ct-primary'), '+ Add Clip 1 exists for mobile viewports');
  assert.equal(emptyAddClipBtn.hidden, true, '+ Add Clip 1 is hidden in emptyInspector on desktop viewports');

  // Mobile viewport reveals the single + Add Clip 1 button inside emptyInspector
  studio.mobileMedia.matches = true;
  studio.renderMobile();
  assert.equal(emptyAddClipBtn.hidden, false, '+ Add Clip 1 is visible in emptyInspector on mobile viewports');
  studio.mobileMedia.matches = false;
  studio.renderMobile();
  assert.equal(emptyAddClipBtn.hidden, true, '+ Add Clip 1 hides again when returning to desktop viewport');

  // Connecting HTTP AI via setAiHttpReady(true) immediately reveals Write full story with AI as secondary in starterCta
  host.setAiHttpReady(true);
  assert.equal(starterWriteBtn.hidden, false, 'setAiHttpReady(true) reveals Write full story with AI in starterCta');
  host.setAiHttpReady(false);
  assert.equal(starterWriteBtn.hidden, true, 'setAiHttpReady(false) hides Write full story with AI again');

  // Connecting text_generator or story reveals Write full story with AI on refresh()
  host.setTextGenerator(true);
  studio.refresh();
  assert.equal(starterWriteBtn.hidden, false, 'connected text_generator reveals Write full story with AI');
  host.setTextGenerator(false);
  host.setStory({});
  studio.refresh();
  assert.equal(starterWriteBtn.hidden, false, 'connected story node reveals Write full story with AI');
  host.setStory(null);
  studio.refresh();
  assert.equal(starterWriteBtn.hidden, true);

  // Connected references or Cast entities reveal Open Cast in starterCta
  host.setConnected({ images: [{ name: 'image1', kind: 'image', title: 'Hero' }], audios: [], videos: [], video_audios: [] });
  studio.refresh();
  assert.equal(starterCastBtn.hidden, false, 'connected reference inputs reveal Open Cast in starterCta');
  host.setConnected({ images: [], audios: [], videos: [], video_audios: [] });
  studio.refresh();
  assert.equal(starterCastBtn.hidden, true);

  // Clicking Start writing Clip 1 creates and selects Clip 1 without opening Story, and reveals + Add second clip
  startClipBtn.click();
  assert.equal(editor.state.boxes.length, 1, 'Start writing Clip 1 creates Clip 1');
  assert.equal(editor.selected, 0);
  assert.equal(studio.page, 'box', 'Start writing Clip 1 stays in Viewer/Clip Inspector instead of opening Story');
  assert.equal(studio.focusPage, null);
  assert.equal(studio.emptyInspector.hidden, true);
  assert.equal(studio.starterCta.hidden, false, 'starter CTA stays visible while Clip 1 is blank');
  assert.equal(addSecondBtn.hidden, false, '+ Add second clip appears once blank Clip 1 exists');
  assert.equal(document.activeElement?.tagName, 'TEXTAREA', 'Start writing Clip 1 focuses clip prompt textarea');

  // Clicking Start writing Clip 1 on a blank 1-clip timeline keeps Clip 1 selected and focuses prompt
  document.activeElement?.blur?.();
  startClipBtn.click();
  assert.equal(editor.state.boxes.length, 1, 'Start writing Clip 1 does not duplicate existing Clip 1');
  assert.equal(editor.selected, 0);
  assert.equal(document.activeElement?.tagName, 'TEXTAREA', 'Start writing Clip 1 focuses clip prompt textarea');

  // Clicking + Add second clip appends a continuing Clip 2 and selects Clip 2 in Inspector
  addSecondBtn.click();
  assert.equal(editor.state.boxes.length, 2, '+ Add second clip appends Clip 2');
  assert.equal(editor.state.boxes[1].cut, false, 'Clip 2 continues from Clip 1');
  assert.equal(editor.selected, 1, '+ Add second clip selects Clip 2');
  assert.equal(studio.starterCta.hidden, true, 'starter CTA hides once timeline has 2 clips');

  // Bottom toolbar icon-only AI Story button still opens Story workspace
  studio.openFocus('cast');
  assert.equal(studio.page, 'cast');
  assert.equal(studio.storyQuickButton.getAttribute('aria-pressed'), 'false');
  assert.equal(studio.storyQuickButton.getAttribute('aria-label'), 'Open AI Story');
  assert.equal(studio.storyQuickButton.title, 'Open AI Story');
  assert.ok(studio.storyQuickButton.querySelector('.h3ci-sr'), 'bottom toolbar AI Story button uses icon-only sr caption');
  assert.equal(studio.storyQuickButton.querySelector('.h3ci-caption'), null, 'bottom toolbar AI Story button has no visible text caption');
  studio.storyQuickButton.click();
  assert.equal(studio.page, 'story', 'bottom toolbar AI Story button opens Story workspace');
});

test('Mobile emptyInspector + Add Clip 1 creates Clip 1 and reveals + Add second clip', async () => {
  const { studio, editor } = await makeHarness(
    { version: 1, prompt: '', boxes: [] },
    {
      hasTextAi: false,
      connected: { images: [], audios: [], videos: [], video_audios: [] },
      storySettings: { preferred_backend: 'http', base_url: '', model: '', thinking: 'on', chunk_media_mode: 'auto' },
    },
  );
  const addSecondBtn = buttonNamed(studio.starterCta, '+ Add second clip');
  const emptyAddClipBtn = buttonNamed(studio.emptyInspector, '+ Add Clip 1');
  assert.equal(addSecondBtn.hidden, true, '+ Add second clip starts hidden at 0 clips');
  studio.mobileMedia.matches = true;
  studio.renderMobile();
  assert.equal(emptyAddClipBtn.hidden, false);
  emptyAddClipBtn.click();
  assert.equal(editor.state.boxes.length, 1);
  assert.equal(addSecondBtn.hidden, false, '+ Add second clip appears after blank Clip 1 is added');
  document.activeElement?.blur?.();
  addSecondBtn.click();
  assert.equal(editor.state.boxes.length, 2);
  assert.equal(editor.state.boxes[1].cut, false);
  assert.equal(editor.selected, 1);
  assert.equal(studio.page, 'box');
  assert.equal(studio.focusPage, null);
  assert.equal(studio.starterCta.hidden, true, 'starter CTA hides after Clip 2 is added');
  assert.equal(document.activeElement?.tagName, 'TEXTAREA', '+ Add second clip restores focus onto Clip 2 prompt textarea');
});

test('Applying a starter template over a blank Clip 1 exits raw prompt mode into editable structured fields', async () => {
  const { studio, editor } = await makeHarness(
    { version: 1, prompt: '', boxes: [] },
    {
      hasTextAi: false,
      connected: { images: [], audios: [], videos: [], video_audios: [] },
      storySettings: { preferred_backend: 'http', base_url: '', model: '', thinking: 'on', chunk_media_mode: 'auto' },
    },
  );
  const startClipBtn = buttonNamed(studio.starterCta, 'Start writing Clip 1');
  startClipBtn.click();
  assert.equal(editor.state.boxes.length, 1);
  const reusedId = editor.state.boxes[0].id;
  assert.equal(editor.rawPrompt, true, 'blank Clip 1 starts in raw prompt mode');
  assert.equal(editor.structureEl.hidden, true);

  const brollCard = studio.starterTemplateCards.find((card) => card.dataset.starterTemplate === 'broll-sequence');
  assert.ok(brollCard, 'B-roll Sequence starter template card exists');
  brollCard.click();

  assert.equal(editor.state.boxes.length, 3, 'starter template populates 3 clips reusing blank Clip 1');
  assert.equal(editor.state.boxes[0].id, reusedId, 'blank Clip 1 is reused in place');
  assert.equal(editor.rawPrompt, false, 'applying starter template exits raw prompt mode');
  assert.equal(editor.structureEl.hidden, false, 'structured prompt form is visible');
  assert.equal(editor.rawPromptEl.hidden, true, 'raw prompt container is hidden');
  assert.equal(document.activeElement?.tagName, 'TEXTAREA', 'focus lands on a prompt textarea');
  assert.notEqual(document.activeElement, editor.promptEl, 'focus does not stay trapped in read-only raw textarea');
  assert.equal(Boolean(document.activeElement?.readOnly), false, 'focused structured prompt textarea is editable');
});

test('Read-only timelines disable starterClipBtn and starterSecondClipBtn and block mutations', async () => {
  const { studio, editor } = await makeHarness(
    { version: 1, requires: ['future-feature-v99'], prompt: '', boxes: [] },
    {
      hasTextAi: false,
      connected: { images: [], audios: [], videos: [], video_audios: [] },
      storySettings: { preferred_backend: 'http', base_url: '', model: '', thinking: 'on', chunk_media_mode: 'auto' },
    },
  );
  assert.deepEqual(editor.readOnly, ['future-feature-v99']);
  studio.syncStarterCta();

  assert.equal(studio.starterClipBtn.disabled, true, 'starterClipBtn is disabled when timeline is read-only');
  assert.equal(studio.starterSecondClipBtn.disabled, true, 'starterSecondClipBtn is disabled when timeline is read-only');
  assert.equal(studio.emptyInspectorClipBtn.disabled, true, 'emptyInspectorClipBtn is disabled when timeline is read-only');
  for (const card of studio.starterTemplateCards) {
    assert.equal(card.disabled, true, 'starter template cards are disabled when timeline is read-only');
  }

  studio.startWritingClip1();
  assert.equal(editor.state.boxes.length, 0, 'startWritingClip1 is a no-op when timeline is read-only');
  studio.addSecondClip();
  assert.equal(editor.state.boxes.length, 0, 'addSecondClip is a no-op when timeline is read-only');
});

test('Expanded Story workspace persists duration/pacing/format/audio/detail, two-way syncs Visual Style, runs Write/Outline/Expand, renders Cast/Notes/Suggestions, and saves Thinking effort', async () => {
  const { studio, editor, calls } = await makeHarness({
    version: 1,
    prompt: '',
    story: { title: 'Harbor Run', premise: 'A courier escapes across a rainy pier.' },
    bible: { entities: [], next: 1, style: { look: '35mm neon noir' } },
    boxes: [{ id: 'b1', frames: 96, prompt: '', beat: '', seed: 1, cut: true, first: '', last: '' }],
  });

  studio.openFocus('story');
  await tick();

  const byLabel = (root, text) => {
    const lbl = findAll(root, (n) => n.tagName === 'LABEL' && n.textContent.replace(/\s+/g, ' ').trim().includes(text))[0];
    return lbl ? findAll(lbl, (n) => ['INPUT', 'TEXTAREA', 'SELECT'].includes(n.tagName))[0] : undefined;
  };

  // Visual style two-way sync: loads from bible.style.look and writes back to bible.style.look
  const styleInput = byLabel(studio.storyPage, 'Visual style (synced with Cast)');
  assert.equal(styleInput.value, '35mm neon noir');
  styleInput.value = 'Warm 16mm Kodak film grain';
  styleInput.dispatchEvent(new Event('input', { bubbles: true }));
  assert.equal(editor.state.bible.style.look, 'Warm 16mm Kodak film grain');

  // Duration preset pill 30s + pacing + clip count + format preset chip + dialogue + audio + detail
  const preset30 = buttonNamed(studio.storyPage, '30s');
  assert.ok(preset30);
  preset30.click();
  assert.equal(editor.state.story.total_seconds, 30);

  const pacingSelect = byAria(studio.storyPage, 'Pacing');
  pacingSelect.value = 'fast';
  pacingSelect.dispatchEvent(new Event('change', { bubbles: true }));
  assert.equal(editor.state.story.pacing, 'fast');

  const clipCountInput = byLabel(studio.storyPage, 'Target clips (0 = Auto)');
  clipCountInput.value = '6';
  clipCountInput.dispatchEvent(new Event('change', { bubbles: true }));
  assert.equal(editor.state.story.clip_count, 6);

  const trailerChip = buttonNamed(studio.storyPage, 'Trailer');
  trailerChip.click();
  assert.equal(editor.state.story.format, 'Trailer');

  const dialogueSelect = byAria(studio.storyPage, 'Dialogue mode');
  dialogueSelect.value = 'minimal';
  dialogueSelect.dispatchEvent(new Event('change', { bubbles: true }));
  assert.equal(editor.state.story.dialogue_mode, 'minimal');

  const langInput = byAria(studio.storyPage, 'Dialogue language');
  langInput.value = 'English';
  langInput.dispatchEvent(new Event('input', { bubbles: true }));
  assert.equal(editor.state.story.dialogue_language, 'English');

  const moodInput = byLabel(studio.storyPage, 'Audio / music mood');
  moodInput.value = 'Tense synth pulse';
  moodInput.dispatchEvent(new Event('input', { bubbles: true }));
  assert.equal(editor.state.story.audio_mood, 'Tense synth pulse');

  const detailSelect = byAria(studio.storyPage, 'Prompt detail');
  detailSelect.value = 'advanced';
  detailSelect.dispatchEvent(new Event('change', { bubbles: true }));
  assert.equal(editor.state.story.prompt_detail, 'advanced');

  // Primary CTA: Write full story (plain text button in Story top command bar, no leading icon)
  const writeBtn = buttonNamed(studio.pages.story, 'Write full story');
  assert.ok(writeBtn);
  assert.equal(writeBtn.querySelector('.h3ci-caption'), null, 'Story command bar buttons use plain text without icon+text captions');
  writeBtn.click();
  await tick();
  await tick();

  assert.equal(calls.write.length, 1);
  assert.equal(calls.write[0].totalSeconds, 30);
  assert.equal(calls.write[0].pacing, 'fast');
  assert.equal(calls.write[0].clipCount, 6);
  assert.equal(calls.write[0].scope, 'full');
  assert.equal(calls.write[0].replaceExisting, undefined, 'auto existing-clips mode defers target adaptation & rendered protection to backend');
  assert.equal(calls.write[0].advanced, true);
  assert.equal(calls.write[0].updateCast, true);

  // Cast changes summary + Notes & Suggestions rendered in Story workspace
  const castBadge = byClass(studio.pages.story, 'h3cx-story-cast-summary')[0];
  assert.equal(castBadge.hidden, false);
  assert.match(castBadge.textContent, /Created 2 cast \(Mara, Harbor\), style updated/);
  const feedbackPanel = byClass(studio.pages.story, 'h3cx-story-results')[0];
  assert.equal(feedbackPanel.hidden, false);
  assert.match(feedbackPanel.textContent, /Planned 2 clips/);
  assert.match(feedbackPanel.textContent, /Upload a reference portrait for Mara/);

  // Secondary CTAs: Generate outline & cast (with Existing clips = replace) + Expand all clips
  const existingSelect = byAria(studio.pages.story, 'Existing clips');
  const autoOpt = findAll(existingSelect, (n) => n.tagName === 'OPTION' && n.value === 'auto')[0];
  assert.equal(autoOpt?.textContent, 'Auto (adapt to target, keep rendered)');
  existingSelect.value = 'replace';
  buttonNamed(studio.pages.story, 'Generate outline & cast').click();
  await tick();
  await tick();
  assert.equal(calls.outline.length, 1);
  assert.equal(calls.outline[0].totalSeconds, 30);
  assert.equal(calls.outline[0].pacing, 'fast');
  assert.equal(calls.outline[0].clipCount, 6);
  assert.equal(calls.outline[0].replaceExisting, true);
  assert.equal(calls.outline[0].updateCast, true);

  existingSelect.value = 'keep';
  buttonNamed(studio.pages.story, 'Generate outline & cast').click();
  await tick();
  await tick();
  assert.equal(calls.outline.length, 2);
  assert.equal(calls.outline[1].replaceExisting, false);

  buttonNamed(studio.pages.story, 'Expand all clips').click();
  await tick();
  await tick();
  assert.equal(calls.write.length, 2);
  assert.equal(calls.write[1].scope, 'empty_prompts');

  // Granular Thinking effort select: normalizes legacy 'on' -> 'medium' and saves 'high'
  const thinkingSelect = byAria(studio.storyPage, 'Thinking effort');
  assert.equal(thinkingSelect.value, 'medium', 'legacy thinking="on" normalizes to "medium"');
  thinkingSelect.value = 'high';
  buttonNamed(studio.storyPage, 'Save AI settings').click();
  await tick();
  assert.equal(calls.savedSettings.length, 1);
  assert.equal(calls.savedSettings[0].thinking, 'high');
});

test('Living editable Outline marks downstream clips outdated on beat edit, runs Update downstream, and inserts clips', async () => {
  const { studio, editor, calls } = await makeHarness({
    version: 1,
    prompt: '',
    story: { title: 'Chase', premise: 'A chase through rain.' },
    bible: { entities: [{ id: 'e1', kind: 'character', name: 'Mara', pictures: [], description: 'Courier', looks: [] }], next: 2 },
    boxes: [
      { id: 'b1', frames: 96, prompt: 'P1', beat: 'Mara enters alley.', seed: 1, cut: true, first: '', last: '', schedule: { entities: ['e1'], place: null } },
      { id: 'b2', frames: 96, prompt: 'P2', beat: 'Mara climbs fire escape.', seed: 2, cut: false, first: '', last: '' },
      { id: 'b3', frames: 96, prompt: 'P3', beat: 'New scene on rooftop.', seed: 3, cut: true, new_scene: true, first: '', last: '' },
    ],
  });

  studio.openFocus('story');
  studio.setStoryTab('outline');
  await tick();

  const beat1 = byAria(studio.pages.story, 'Clip 1 beat');
  assert.ok(beat1, 'Outline renders editable beat textarea for clip 1');
  beat1.value = 'Mara kicks open the rusty gate.';
  beat1.dispatchEvent(new Event('input', { bubbles: true }));

  assert.equal(editor.state.boxes[0].beat, 'Mara kicks open the rusty gate.');
  assert.equal(editor.beatInput.value, 'Mara kicks open the rusty gate.', 'editing beat in Story Outline immediately syncs Clip Inspector beatInput');
  assert.equal(editor.state.boxes[1].story_outdated, true, 'downstream same-scene clip is marked story_outdated');
  assert.equal(editor.state.boxes[2].story_outdated, undefined, 'clip after new_scene is not marked outdated');

  beat1.dispatchEvent(new Event('change', { bubbles: true }));
  assert.equal(editor.beatInput.value, 'Mara kicks open the rusty gate.', 'Clip Inspector beatInput stays synced after change commit');

  const outdatedPills = byClass(studio.pages.story, 'h3cx-beat-pill').filter((n) => n.classList.contains('is-warn'));
  assert.equal(outdatedPills.length, 1);
  assert.equal(outdatedPills[0].textContent, 'Story changed');

  // Update downstream forwards to runStoryRipple with the clip immediately before the first outdated clip (b1)
  buttonNamed(studio.pages.story, 'Update downstream').click();
  await tick();
  await tick();
  assert.equal(calls.ripple.length, 1);
  assert.equal(calls.ripple[0].fromBoxId, 'b1');
  assert.equal(calls.ripple[0].updateCast, true);

  // Outline card actions are icon-only buttons with crisp aria-label & title tooltips
  for (const label of ['Expand Clip 1 beat with AI', 'Inspect Clip 1', 'Insert clip after Clip 1', 'Delete Clip 1']) {
    const actionBtn = byAria(studio.pages.story, label);
    assert.ok(actionBtn, `Outline card renders ${label} button`);
    assert.equal(actionBtn.title, label);
    assert.ok(actionBtn.querySelector('.h3ci-sr'), `${label} uses icon-only sr caption`);
    assert.equal(actionBtn.querySelector('.h3ci-caption'), null, `${label} has no visible text caption`);
  }
  const addAfterBtns = findAll(studio.pages.story, (n) => n.tagName === 'BUTTON' && /^Insert clip after Clip \d+$/.test(n.getAttribute?.('aria-label') ?? ''));
  assert.equal(addAfterBtns.length, 3);
  addAfterBtns[0].click();
  assert.equal(editor.state.boxes.length, 4, 'Insert clip after inserts a new clip into the timeline');
});

test('Cast AI Director runs runStoryCast with instruction & mode, and inline Cast field-assist works for style, description, voice, and look', async () => {
  const { studio, editor, calls } = await makeHarness({
    version: 1,
    prompt: 'Shared Noir',
    story: { title: 'Rain', premise: 'Detective meets informant.' },
    bible: {
      style: { look: '35mm noir' },
      entities: [{
        id: 'e1',
        kind: 'character',
        name: 'Mara',
        pictures: [],
        description: 'Weathered courier',
        voice: 'Low rasp',
        looks: [{ from: 'b1', description: 'Soaked trenchcoat' }],
      }],
      next: 2,
    },
    boxes: [{ id: 'b1', frames: 96, prompt: 'Mara arrives.', beat: 'Mara enters in rain.', seed: 1, cut: true, first: '', last: '' }],
  });

  studio.openFocus('cast');
  await tick();

  // 1. AI Cast Director bar
  const aiInput = byAria(editor.cast.root, 'Cast AI instruction');
  const aiMode = byAria(editor.cast.root, 'Cast AI mode');
  const aiRunBtn = buttonNamed(editor.cast.root, 'Generate / Update Cast');
  assert.ok(aiInput && aiMode && aiRunBtn, 'AI Cast Director controls render on Cast page');
  assert.equal(aiRunBtn.querySelector('.h3ci-caption'), null, 'Generate / Update Cast matches + Add entity as plain text');

  aiInput.value = 'Add Detective Nox in wool coat';
  aiMode.value = 'generate';
  aiRunBtn.click();
  await tick();
  await tick();

  assert.equal(calls.cast.length, 1);
  assert.equal(calls.cast[0].instruction, 'Add Detective Nox in wool coat');
  assert.equal(calls.cast[0].mode, 'generate');
  assert.equal(calls.cast[0].bindClips, true);
  assert.equal(editor.cast.aiStatusEl.hidden, false);
  assert.match(editor.cast.aiStatusEl.textContent, /Created 1 cast \(Detective Nox\), updated 1 \(Mara\), style updated; bound 2 clips\./);

  // 2. Inline AI field-assist on all 4 Cast fields: cast_style, cast_description, cast_voice, cast_look
  const expectedAssistCases = [
    { key: 'cast_style', aria: 'Enhance visual style with AI', targetAria: 'Style of every clip' },
    { key: 'cast_description', aria: 'Enhance Mara description with AI', targetAria: 'Mara description' },
    { key: 'cast_voice', aria: 'Enhance Mara voice with AI', targetAria: 'Mara voice' },
    { key: 'cast_look', aria: 'Enhance Mara look from clip 1 with AI', targetAria: 'Look from clip 1' },
  ];

  for (const item of expectedAssistCases) {
    const trigger = byAria(editor.cast.root, item.aria);
    assert.ok(trigger, `Cast field-assist trigger exists for ${item.key}`);
    trigger.click();
    const enhanceBtn = buttonNamed(editor.cast.root, 'Enhance');
    assert.ok(enhanceBtn, `Compose bar renders Enhance button for ${item.key}`);
    enhanceBtn.click();
    await tick();
    await tick();
    const acceptBtn = buttonNamed(editor.cast.root, 'Accept');
    assert.ok(acceptBtn, `Preview bar renders Accept button for ${item.key}`);
    acceptBtn.click();
    const fieldArea = byAria(editor.cast.root, item.targetAria);
    assert.equal(fieldArea.value, `AI proposal for ${item.key}`, `Accept writes proposal into ${item.key} textarea`);
  }

  assert.deepEqual(
    calls.assist.map((c) => c.field_key),
    ['cast_style', 'cast_description', 'cast_voice', 'cast_look'],
  );
  assert.equal(calls.assist[0].context.story.style, '35mm noir');
  assert.equal(calls.assist[0].context.prompt, 'Mara arrives.');
  assert.equal(Array.isArray(calls.assist[0].context.cast), true);
  assert.equal(calls.assist[0].context.cast[0].name, 'Mara');
  assert.equal(calls.assist[1].context.entity.name, 'Mara');
  assert.equal(calls.assist[3].context.entity.look, 'Soaked trenchcoat');
  assert.equal(calls.assist[3].context.prompt, 'Mara arrives.');
  assert.equal(calls.assist[3].context.look_from_box_id, 'b1');
  assert.equal(calls.assist[3].context.clip_beat, 'Mara enters in rain.');
});

test('Clip Inspector edits Story Beat marking downstream outdated, defaults Revise Cast toggle ON, and forwards updateCast in Revise & Feedback', async () => {
  const { editor, calls } = await makeHarness({
    version: 1,
    prompt: '',
    boxes: [
      { id: 'b1', frames: 96, prompt: 'P1', beat: 'First beat.', seed: 1, cut: true, first: '', last: '' },
      { id: 'b2', frames: 96, prompt: 'P2', beat: 'Second beat.', seed: 2, cut: false, first: '', last: '' },
    ],
  });

  // 1. Compact editable Story Beat in Clip Inspector Prompt tab with icon-only Expand beat trigger
  const beatInput = byAria(editor.panelEl, 'Clip story beat');
  assert.ok(beatInput);
  assert.equal(beatInput.value, 'First beat.');
  assert.equal(editor.beatExpandBtn.getAttribute('aria-label'), 'Expand beat with AI');
  assert.equal(editor.beatExpandBtn.title, 'Expand beat with AI');
  assert.ok(editor.beatExpandBtn.classList.contains('h3fa-trigger'), 'Expand beat reuses h3fa-trigger assist styling');
  assert.ok(editor.beatExpandBtn.querySelector('.h3ci-sr'), 'Expand beat is icon-only');
  assert.equal(editor.beatExpandBtn.querySelector('.h3ci-caption'), null, 'Expand beat has no visible text caption');
  beatInput.value = 'Revised first beat.';
  beatInput.dispatchEvent(new Event('input', { bubbles: true }));
  assert.equal(editor.state.boxes[0].beat, 'Revised first beat.');
  assert.equal(editor.state.boxes[1].story_outdated, true, 'editing Clip Inspector story beat marks downstream outdated');

  // 2. Revise clip with AI has Allow AI to create/update Cast checked by default and forwards updateCast
  assert.equal(editor.reviseCastCheckbox.checked, true, 'Allow AI to create/update Cast defaults ON');
  editor.reviseInput.value = 'Switch to pouring rain with a red lantern';
  editor.reviseApplyBtn.click();
  await tick();
  await tick();
  assert.equal(calls.expand.length, 1);
  assert.equal(calls.expand[0].boxId, 'b1');
  assert.equal(calls.expand[0].updateCast, true);
  assert.equal(calls.expand[0].instruction, 'Switch to pouring rain with a red lantern');

  // Unchecking forwards updateCast: false
  editor.reviseCastCheckbox.checked = false;
  editor.reviseInput.value = 'Tighter close-up';
  editor.reviseApplyBtn.click();
  await tick();
  await tick();
  assert.equal(calls.expand.length, 2);
  assert.equal(calls.expand[1].updateCast, false);

  // 3. Story feedback forwards updateCast: true and displays cast_changes in editMessage
  editor.feedbackInput.value = 'Give her a yellow raincoat';
  editor.feedbackButton.click();
  await tick();
  await tick();
  assert.equal(calls.editStory.length, 1);
  assert.equal(calls.editStory[0].updateCast, true);
  assert.match(editor.editMessage.textContent, /Clip revised\. \(Created 1 cast \(Raincoat\)\)/);
});

test('Write full story reports Outline updated (no unrendered clips to write). when expanded_box_ids is empty', async () => {
  const { studio, host } = await makeHarness({
    version: 1,
    prompt: '',
    story: { title: 'Locked Render', premise: 'Rendered clip already meets target.', total_seconds: 15 },
    boxes: [{ id: 'b1', frames: 192, prompt: 'Rendered prompt', beat: 'Rendered beat', seed: 1, cut: true, first: '', last: '' }],
  });
  host.runStoryWrite = async () => ({
    notes: ['Existing rendered clip already covers the timeline.'],
    suggestions: [],
    cast_changes: { created: [], updated: [], removed: [], style_updated: false },
    expanded_box_ids: [],
  });

  studio.openFocus('story');
  await tick();

  buttonNamed(studio.pages.story, 'Write full story').click();
  await tick();
  await tick();

  assert.equal(studio.storyStatusEl.textContent, 'Outline updated (no unrendered clips to write).');
  assert.equal(studio.writerMessage.textContent, 'Outline updated (no unrendered clips to write).');
});

test('Clip Inspector auto-hides empty In this clip Cast heading, Story beat, and Revise clip with AI until Cast links or AI/Story is wired', async () => {
  const { editor, host } = await makeHarness(
    {
      version: 1,
      prompt: '',
      boxes: [{ id: 'b1', frames: 90, exact: true, prompt: 'Nadia crosses the overpass.', seed: 1, cut: true, first: '', last: '' }],
    },
    {
      hasTextAi: false,
      hasTextGenerator: false,
      story: null,
      connected: { images: [], audios: [], videos: [], video_audios: [] },
    },
  );

  // Unwired plain starter clip hides Cast section, Story beat, and Revise clip with AI
  assert.equal(editor.castSection.hidden, true, 'Empty In this clip Cast section must be hidden');
  assert.equal(editor.beatWrap.hidden, true, 'Story beat must be hidden when unwired');
  assert.equal(editor.reviseDetails.hidden, true, 'Revise clip with AI must be hidden when unwired');
  assert.equal(editor.moreToolsDetails.hidden, false, '+ More tools disclosure offers opt-in Story beat');

  // Connecting text_generator reveals Story beat and Revise clip with AI
  host.setTextGenerator(true);
  editor.renderPanel();
  assert.equal(editor.beatWrap.hidden, false, 'Connecting text_generator reveals Story beat');
  assert.equal(editor.reviseDetails.hidden, false, 'Connecting text_generator reveals Revise clip with AI');

  // Adding a Cast entity linked to this clip reveals In this clip Cast section
  editor.state.bible = {
    entities: [{ id: 'e1', kind: 'character', name: 'Nadia', pictures: [], description: 'Traveler', looks: [] }],
    next: 2,
  };
  editor.state.boxes[0].schedule = { entities: ['e1'], place: null };
  editor.renderCastChips();
  assert.equal(editor.castSection.hidden, false, 'Linking Cast entries to the clip reveals In this clip section');
});
