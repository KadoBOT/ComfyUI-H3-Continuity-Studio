import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';

const root = fileURLToPath(new URL('../..', import.meta.url));
const readWeb = (name) => fs.readFileSync(path.join(root, 'web', name), 'utf8');

function installMiniDom() {
  class FakeClassList {
    constructor(el) { this._el = el; this._set = new Set(); }
    _syncFromString(str) {
      this._set = new Set(String(str || '').trim().split(/\s+/).filter(Boolean));
    }
    _toString() { return [...this._set].join(' '); }
    add(...names) { for (const n of names) if (n) this._set.add(n); this._el._className = this._toString(); }
    remove(...names) { for (const n of names) this._set.delete(n); this._el._className = this._toString(); }
    contains(name) { return this._set.has(name); }
    toggle(name, force) {
      const next = force === undefined ? !this._set.has(name) : Boolean(force);
      if (next) this._set.add(name);
      else this._set.delete(name);
      this._el._className = this._toString();
      return next;
    }
  }

  class FakeElement {
    constructor(tagName) {
      this.tagName = String(tagName).toUpperCase();
      this.nodeType = 1;
      this.children = [];
      this.childNodes = this.children;
      this.parentNode = null;
      this.parentElement = null;
      this.attributes = new Map();
      this.dataset = {};
      this.style = {
        setProperty(k, v) { this[k] = v; },
        removeProperty(k) { delete this[k]; },
      };
      this.hidden = false;
      this.disabled = false;
      this.value = '';
      this.checked = false;
      this.open = false;
      this.type = '';
      this.title = '';
      this.tabIndex = 0;
      this.clientWidth = 0;
      this.readyState = 0;
      this.currentTime = 0;
      this.paused = true;
      this._textContent = '';
      this._className = '';
      this._listeners = new Map();
      this.classList = new FakeClassList(this);
    }
    get className() { return this._className; }
    set className(val) { this._className = String(val ?? ''); this.classList._syncFromString(this._className); }
    get textContent() {
      if (this.children.length) return this.children.map((c) => c.textContent ?? '').join('');
      return this._textContent;
    }
    set textContent(val) {
      this.children.length = 0;
      this._textContent = String(val ?? '');
    }
    get firstChild() { return this.children[0] ?? null; }
    get firstElementChild() { return this.children.find((c) => c.nodeType === 1) ?? null; }
    get lastChild() { return this.children[this.children.length - 1] ?? null; }
    get isConnected() {
      let cur = this;
      while (cur) {
        if (cur === doc.body || cur === doc.head || cur === doc.documentElement) return true;
        cur = cur.parentNode;
      }
      return false;
    }
    setAttribute(k, v) {
      const s = String(v);
      this.attributes.set(k, s);
      if (k === 'id') this.id = s;
      if (k === 'class') this.className = s;
    }
    getAttribute(k) { return this.attributes.has(k) ? this.attributes.get(k) : null; }
    removeAttribute(k) { this.attributes.delete(k); }
    hasAttribute(k) { return this.attributes.has(k); }
    append(...nodes) {
      for (const n of nodes) {
        const node = typeof n === 'string' ? {nodeType: 3, data: n, textContent: n, parentNode: this, remove() {}} : n;
        if (!node) continue;
        if (node.parentNode && node.parentNode !== this && node.remove) node.remove();
        node.parentNode = this;
        if (node.nodeType === 1) node.parentElement = this;
        this.children.push(node);
      }
    }
    prepend(...nodes) {
      for (const n of [...nodes].reverse()) {
        const node = typeof n === 'string' ? {nodeType: 3, data: n, textContent: n, parentNode: this, remove() {}} : n;
        if (!node) continue;
        if (node.parentNode && node.parentNode !== this && node.remove) node.remove();
        node.parentNode = this;
        if (node.nodeType === 1) node.parentElement = this;
        this.children.unshift(node);
      }
    }
    replaceChildren(...nodes) {
      for (const c of this.children) { c.parentNode = null; c.parentElement = null; }
      this.children.length = 0;
      this._textContent = '';
      this.append(...nodes);
    }
    insertBefore(node, ref) {
      if (node.parentNode && node.remove) node.remove();
      node.parentNode = this;
      if (node.nodeType === 1) node.parentElement = this;
      const idx = ref ? this.children.indexOf(ref) : -1;
      if (idx < 0) this.children.push(node);
      else this.children.splice(idx, 0, node);
      return node;
    }
    remove() {
      if (!this.parentNode) return;
      const idx = this.parentNode.children.indexOf(this);
      if (idx >= 0) this.parentNode.children.splice(idx, 1);
      this.parentNode = null;
      this.parentElement = null;
    }
    contains(other) {
      let cur = other;
      while (cur) {
        if (cur === this) return true;
        cur = cur.parentNode;
      }
      return false;
    }
    matches(sel) {
      if (!sel) return false;
      return sel.split(',').some((part) => {
        const s = part.trim();
        if (s === 'video:not(.h3cx-live)') return this.tagName === 'VIDEO' && !this.classList.contains('h3cx-live');
        if (s.startsWith('.')) return this.classList.contains(s.slice(1));
        return this.tagName.toLowerCase() === s.toLowerCase();
      });
    }
    closest(sel) {
      let cur = this;
      while (cur && cur.nodeType === 1) {
        if (cur.matches(sel)) return cur;
        cur = cur.parentNode;
      }
      return null;
    }
    querySelector(sel) { return this.querySelectorAll(sel)[0] ?? null; }
    querySelectorAll(sel) {
      const out = [];
      const walk = (node) => {
        for (const child of node.children ?? []) {
          if (child.nodeType !== 1) continue;
          if (child.matches(sel)) out.push(child);
          walk(child);
        }
      };
      walk(this);
      return out;
    }
    addEventListener(type, fn, opts) {
      const list = this._listeners.get(type) ?? [];
      list.push({fn, once: Boolean(opts?.once)});
      this._listeners.set(type, list);
    }
    removeEventListener(type, fn) {
      const list = this._listeners.get(type);
      if (!list) return;
      this._listeners.set(type, list.filter((entry) => entry.fn !== fn));
    }
    dispatchEvent(event) {
      event.target ??= this;
      event.preventDefault ??= () => {};
      event.stopPropagation ??= () => {};
      let cur = this;
      while (cur) {
        const list = [...(cur._listeners?.get(event.type) ?? [])];
        for (const entry of list) {
          if (entry.once) cur.removeEventListener(event.type, entry.fn);
          entry.fn.call(cur, event);
        }
        if (!event.bubbles) break;
        cur = cur.parentNode;
      }
      return true;
    }
    click() {
      if (this.disabled) return;
      this.dispatchEvent({type: 'click', bubbles: true, button: 0, preventDefault() {}, stopPropagation() {}});
    }
    focus() { doc.activeElement = this; }
    blur() { if (doc.activeElement === this) doc.activeElement = doc.body; }
    pause() { this.paused = true; }
    play() { this.paused = false; return Promise.resolve(); }
    load() {}
    getBoundingClientRect() { return {left: 0, top: 0, width: this.clientWidth || 800, height: 48}; }
  }

  const doc = {
    head: new FakeElement('head'),
    body: new FakeElement('body'),
    documentElement: new FakeElement('html'),
    activeElement: null,
    createElement: (tag) => new FakeElement(tag),
    createElementNS: (_ns, tag) => new FakeElement(tag),
    createTextNode: (text) => ({nodeType: 3, data: String(text), textContent: String(text), parentNode: null, remove() {}}),
    getElementById(id) {
      const find = (rootEl) => {
        for (const c of rootEl.children) {
          if (c.nodeType !== 1) continue;
          if (c.id === id) return c;
          const nested = find(c);
          if (nested) return nested;
        }
        return null;
      };
      return find(this.head) || find(this.body);
    },
    addEventListener() {},
    removeEventListener() {},
  };
  doc.activeElement = doc.body;
  globalThis.document = doc;
  globalThis.CustomEvent = class CustomEvent {
    constructor(type, init = {}) {
      this.type = type;
      this.bubbles = Boolean(init.bubbles);
      this.detail = init.detail;
    }
  };
  globalThis.Event = class Event {
    constructor(type, init = {}) {
      this.type = type;
      this.bubbles = Boolean(init.bubbles);
    }
  };
  return {doc, FakeElement};
}

test('CSS regressions: Inspector toggle specificity, 4-tab layout, compact numbers, links, dense seams, track header z-index, and polish', () => {
  const theme = readWeb('h3c_magnetic_theme.mjs');
  const face = readWeb('h3c_timeline_face.mjs');
  const seam = readWeb('h3c_seam_pill.mjs');
  const track = readWeb('h3c_track_editor.mjs');
  const story = readWeb('h3c_story_drawer.mjs');

  // 1. Canvas face hides [hidden] with !important, defines .h3ct-conflict-actions, styles buttons
  assert.match(face, /\.h3ct-face \[hidden\]\s*\{\s*display:\s*none\s*!important;/);
  assert.match(face, /\.h3ct-conflict-actions\[hidden\]\s*\{\s*display:\s*none\s*!important;/);
  assert.match(face, /\.h3ct-face button\s*\{/);

  // 2. Inspector toggle beats .h3cx-studio :is(.h3ct-button, .h3cs-button) on desktop and mobile
  assert.match(theme, /\.h3cx-studio \.h3cx-bar \.h3ct-button\.h3cx-inspector-toggle\s*\{\s*display:\s*none;/);
  assert.match(theme, /@media \(max-width: 899px\)[\s\S]*?\.h3cx-studio \.h3cx-bar \.h3ct-button\.h3cx-inspector-toggle\s*\{\s*display:\s*inline-flex;/);
  assert.match(theme, /@media \$\{MOBILE_QUERY\}[\s\S]*?\.h3cx-studio \.h3cx-bar \.h3ct-button\.h3cx-inspector-toggle\s*\{\s*display:\s*none;/);
  assert.match(theme, /@media \$\{MOBILE_QUERY\}[\s\S]*?\.h3cx-studio \.h3m-drawer-head \.h3ct-button\.h3m-drawer-expand\s*\{\s*display:\s*none;/);

  // 3. 4-tab bar uses flex sizing + compact icon size so Continuity does not clip in 320px
  assert.match(theme, /\.h3cx-inspector \.h3ct-panel-tabs\s*\{[\s\S]*?display:\s*flex;/);
  assert.match(theme, /\.h3cx-studio \.h3cx-inspector \.h3ct-panel-tabs \[role="tab"\] svg\s*\{[\s\S]*?width:\s*13px;/);

  // 4. Compact numeric inputs keep inline widths
  assert.match(theme, /\.h3cx-inspector \.h3ct-compact-row > input\.h3ct-number\s*\{[\s\S]*?width:\s*auto;/);
  assert.match(theme, /\.h3cx-inspector \.h3ct-field > input\.h3ct-moment-time\.h3ct-number\s*\{[\s\S]*?width:\s*76px;/);

  // 5. Links have gap: 8px and dark-theme colors; active take highlight; disabled primary contrast
  assert.match(theme, /\.h3cx-links\s*\{[\s\S]*?gap:\s*8px;/);
  assert.match(theme, /\.h3cx-studio \.h3cx-take-open/);
  assert.match(theme, /\.h3cx-studio \.h3cx-take-download/);
  assert.match(theme, /\.h3cx-studio \.h3cx-switch \.h3ct-button:is\(\[aria-pressed="true"\], \.is-active\)/);
  assert.match(theme, /\.h3cx-studio :is\(\.h3ct-primary, \.h3cs-primary\):not\(:has\(> \.h3ci-sr\)\):disabled/);

  // 6. Track Mode sticky header z-index >= 8 above seam pills, playhead layer present
  assert.match(track, /\.h3ct-track-head\{[^}]*z-index:8/);
  assert.match(track, /\.h3ct-independent \.h3ct-lane-header\{[^}]*z-index:8/);
  assert.match(track, /\.h3ct-track-playhead-layer\{/);

  // 7. Dense seam pills hide unless hovered/selected/adjacent/bridge
  assert.match(seam, /\.h3m-seam-pill\.is-dense:not\(\.is-selected\):not\(\.is-adjacent-selected\):not\(\.is-bridge\):not\(:hover\):not\(:focus-visible\)/);

  // 8. Overflow protection & polish
  assert.match(theme, /\.h3cx-template-folder span\s*\{[^}]*overflow-wrap:\s*anywhere;/);
  assert.match(theme, /\.h3m-drawer \.h3ct-refmod \.h3ct-hint\s*\{[^}]*text-overflow:\s*ellipsis;/);
  assert.match(story, /@media \(max-width: 1079px\)\s*\{\s*\.h3sd-root\.is-expanded\s*\{\s*grid-template-columns:\s*minmax\(0, 1fr\);/);
  assert.match(theme, /\.h3cx-studio \.h3ct-image-empty\s*\{\s*width:\s*100%;\s*\}/);
  assert.match(theme, /\.h3cx-studio \.h3cr-tabs \[role="tab"\]\[aria-selected="true"\]/);
  assert.match(theme, /\.h3cx-studio \.h3sw-section\.auto > \.h3sw-head \.h3sw-track\s*\{\s*display:\s*none;\s*\}/);
  assert.match(theme, /\.h3cx-studio \.h3sw-body > \.h3ck-root \.h3ck-title\s*\{\s*display:\s*none;\s*\}/);
});

test('TimelineFace normalizes legacy boxes copy to clips', async () => {
  installMiniDom();
  const {TimelineFace} = await import('../../web/h3c_timeline_face.mjs');
  const fakeEditor = {
    box: () => ({frames: 85, seed: 1, memory: 'off', cut: false}),
    selected: 0,
    boxRenderButton: {disabled: false},
    queueBatch: false,
    seedInput: {validationMessage: ''},
    state: {boxes: [{frames: 85}]},
  };
  const face = new TimelineFace({open() {}, renderNext() {}, renderAll() {}, editor: fakeEditor});
  face.update({
    summary: '51 clips · 178.5 s · All 51 boxes are rendered',
    progress: '',
    allLabel: 'All rendered',
    canRender: false,
  });
  assert.equal(face.summaryEl.textContent, '51 clips · 178.5 s · All 51 clips are rendered');
  assert.match(face.nextButton.title, /next clip/);
  assert.doesNotMatch(face.nextButton.title, /next box/);
});

test('StoryDrawer: AI source toggle does not snap back, format vs template stay separate, Target (s) has min/max, and Track Mode Insert clip after works', async () => {
  const {doc} = installMiniDom();
  const {StoryDrawer} = await import('../../web/h3c_story_drawer.mjs');
  const drawer = new StoryDrawer();
  doc.body.append(drawer.root);

  const savedCalls = [];
  const state = {
    story: {title: 'Test', premise: '', rules: '', format: 'Music video', template: 'demo.md', idea_images: [], continuity_notes: ''},
    tracks: [{id: 'v1', type: 'video', name: 'Video 1'}],
    boxes: [
      {id: 'b1', track: 'v1', start: 0, frames: 85, cut: true, prompt: 'First'},
      {id: 'b2', track: 'v1', start: 85, frames: 85, cut: true, prompt: 'Second'},
    ],
  };
  let committed = 0;
  let mutated = false;
  const ctx = {
    host: {
      projectStore: {projectId: 'proj_1'},
      storyClient: {
        getTemplates: async () => ({folder: '/templates', templates: [{id: 'demo.md', name: 'Demo', characters: 100}], examples: []}),
        saveSettings: async (payload) => {
          savedCalls.push(payload);
          return {active_backend: 'comfy_node', settings: {...payload}};
        },
        loadSettings: async () => ({active_backend: 'comfy_node', settings: {preferred_backend: 'comfy_node', base_url: '', model: ''}}),
      },
      runCheck: async () => {},
    },
    editor: {
      state,
      readOnly: [],
      promptDraftsReady: () => true,
      host: {context: () => 39},
      typed() {},
      select() {},
      trackEditor: {
        mutate(op) {
          mutated = true;
          op(state);
          return true;
        },
      },
    },
    commit() { committed += 1; },
  };

  drawer.render(state, ctx);

  // Target duration spinbutton has visible label + min/max
  assert.equal(drawer.secondsInput.min, '0');
  assert.equal(drawer.secondsInput.max, '600');
  assert.match(drawer.secondsField.textContent, /Target \(s\)/);

  // formatCombo reads state.story.format, NOT state.story.template
  assert.equal(drawer.formatCombo.value, 'Music video');
  assert.equal(state.story.template, 'demo.md');

  // Template select has non-"undefined" aria-label
  const templateSelect = drawer.templateSlot.querySelector('select');
  assert.ok(templateSelect);
  assert.equal(templateSelect.getAttribute('aria-label'), 'Saved template');

  // Clicking API endpoint keeps API fields visible even when backend reports comfy_node active
  drawer.apiBtn.click();
  assert.equal(drawer._backend, 'http');
  assert.equal(drawer.apiFields.hidden, false);
  drawer.applySettings({active_backend: 'comfy_node', settings: {preferred_backend: 'comfy_node', base_url: '', model: ''}});
  assert.equal(drawer._backend, 'http', 'explicit user API endpoint selection must not snap back');
  assert.equal(drawer.apiFields.hidden, false);

  // Clicking ComfyUI node switches cleanly and hides API fields
  drawer.comfyBtn.click();
  assert.equal(drawer._backend, 'comfy_node');
  assert.equal(drawer.apiFields.hidden, true);
  assert.match(drawer.backendNote.textContent, /ComfyUI Generate Text node/);

  // Track Mode Insert clip after inserts a clip with track & start and shifts later clip
  const plusBtn = drawer.outlineList.querySelectorAll('button').find((b) => b.title === 'Insert clip after');
  assert.ok(plusBtn);
  plusBtn.click();
  assert.equal(mutated, true);
  assert.equal(state.boxes.length, 3);
  assert.equal(state.boxes[1].track, 'v1');
  assert.equal(state.boxes[1].start, 85);
  assert.equal(state.boxes[2].start, 85 + state.boxes[1].frames);

  // Project switch refreshes templateRow with new project's template value
  ctx.host.projectStore.projectId = 'proj_2';
  state.story.template = 'other.md';
  drawer.render(state, ctx);
  assert.equal(drawer._templateProjectKey, 'proj_2');
});

test('ComboField sets role="option" and accurate aria-selected on listbox items', async () => {
  const {doc} = installMiniDom();
  const {createComboField} = await import('../../web/h3c_combo_field.mjs');
  const combo = createComboField({
    label: 'Style',
    value: 'Noir',
    options: [{value: 'Noir', label: 'Noir'}, {value: 'Pastel', label: 'Pastel'}],
  });
  doc.body.append(combo.root);
  combo.open();
  const items = combo.list.children;
  assert.equal(items.length, 2);
  assert.equal(items[0].getAttribute('role'), 'option');
  assert.equal(items[0].getAttribute('aria-selected'), 'true');
  assert.equal(items[1].getAttribute('role'), 'option');
  assert.equal(items[1].getAttribute('aria-selected'), 'false');
});

test('MediaDrawer listens to input, calls editor.typed(), and writes to live state', async () => {
  const {doc} = installMiniDom();
  const {MediaDrawer} = await import('../../web/h3c_media_drawer.mjs');
  const drawer = new MediaDrawer();
  doc.body.append(drawer.root);

  const oldState = {reference_descriptions: {}};
  const liveState = {reference_descriptions: {}};
  let typedCalls = 0;
  let commitCalls = 0;
  const ctx = {
    editor: {state: oldState, typed() { typedCalls += 1; }},
    connected: () => ({audios: [{name: 'audio1', title: 'Voice'}], videos: [], video_audios: []}),
    commit() { commitCalls += 1; },
  };
  drawer.render(oldState, ctx);
  // Swap editor.state to simulate a live state reload while input is open
  ctx.editor.state = liveState;
  const area = drawer.descList.querySelector('textarea');
  assert.ok(area);
  area.value = 'Warm narrator voice';
  area.dispatchEvent({type: 'input', bubbles: true});
  assert.equal(typedCalls, 1);
  assert.deepEqual(liveState.reference_descriptions.audio1, {text: 'Warm narrator voice'});
  assert.equal(oldState.reference_descriptions.audio1, undefined);
  area.dispatchEvent({type: 'change', bubbles: true});
  assert.equal(commitCalls, 1);
});

test('StillPromptPreparation decorates Prepare all still prompts button with visible text', async () => {
  installMiniDom();
  const {StillPromptPreparation} = await import('../../web/h3c_still_prompt_preparation.mjs');
  const editor = {
    state: {boxes: [{id: 'b1', prompt: 'Hello', frames: 85}]},
    host: {
      context: () => 39,
      connected: () => ({images: []}),
      prepareStillPrompts: async () => ({version: 1, prompts: []}),
    },
    commit() {},
  };
  const prep = new StillPromptPreparation(editor);
  assert.ok(prep.button.querySelector('.h3ci-caption'), 'button must render visible .h3ci-caption via {text: true}');
  assert.equal(prep.button.querySelector('.h3ci-sr'), null, 'button must not hide label in .h3ci-sr');
});

test('TakesPanel sets loadingBox while takes fetch is pending and uses clip wording in tooltip', async () => {
  installMiniDom();
  const {TakesPanel} = await import('../../web/h3c_takes.mjs');
  let resolveFetch;
  let syncCalls = 0;
  const editor = {
    selected: 0,
    activeTab: 'takes',
    stale: false,
    status: {ok: true},
    box: () => ({id: 'b1'}),
    syncTakesEmpty() { syncCalls += 1; },
    host: {
      takes: () => new Promise((res) => { resolveFetch = res; }),
    },
  };
  const takes = new TakesPanel(editor);
  takes.render();
  assert.equal(takes.loadingBox, 'b1');
  assert.ok(syncCalls >= 1);
  resolveFetch({ok: true, box: {in_use: null, takes: [{folder: 't1', created: '2026-11-29T10:00:00', seed: 1, usable: true}]}});
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(takes.loadingBox, null);
  assert.match(takes.boxSection.otherButton.title, /this clip/);
  assert.doesNotMatch(takes.boxSection.otherButton.title, /this box/);
});

test('renderSeamPills marks pills dense when clip width < 38px and marks selected clip adjacent seams', async () => {
  const {doc} = installMiniDom();
  const {renderSeamPills} = await import('../../web/h3c_seam_pill.mjs');
  const layer = doc.createElement('div');
  layer.className = 'h3m-seam-layer';
  const track = doc.createElement('div');
  track.className = 'h3ct-track';
  track.append(layer);
  const boxes = Array.from({length: 51}, (_, i) => ({id: `b${i + 1}`, frames: 85, cut: true}));
  renderSeamPills(layer, {boxes}, {totalFrames: 51 * 85, containerWidth: 900, selectedBoxIndex: 2});
  const pills = layer.querySelectorAll('.h3m-seam-pill');
  assert.equal(pills.length, 50);
  assert.equal(layer.classList.contains('is-dense'), true);
  assert.equal(track.classList.contains('is-dense'), true);
  assert.equal(pills[0].classList.contains('is-dense'), true);
  assert.equal(pills[0].classList.contains('is-adjacent-selected'), false);
  // Clip index 2 has adjacent seams at index 2 (pills[1]) and index 3 (pills[2])
  assert.equal(pills[1].classList.contains('is-adjacent-selected'), true);
  assert.equal(pills[2].classList.contains('is-adjacent-selected'), true);
});

test('FrameImages.loadSources does not auto-commit saveSource(null) on read-only selection', async () => {
  installMiniDom();
  const {FrameImages} = await import('../../web/h3c_frame_images.mjs');
  let commits = 0;
  const editor = {
    state: {boxes: [{id: 'b1', prompt: 'Hello', frames: 85, cut: true}]},
    selected: 0,
    box: () => editor.state.boxes[0],
    commit() { commits += 1; },
    host: {
      context: () => 39,
      connected: () => ({images: []}),
      read: () => JSON.stringify(editor.state),
      stillSources: async () => ({ok: true, choices: []}),
    },
  };
  const fi = new FrameImages(editor);
  fi.boxId = 'b1';
  fi.target = {kind: 'first'};
  await fi.loadSources();
  assert.equal(commits, 0, 'read-only loadSources() must never call editor.commit()');
  assert.equal(editor.state.boxes[0].previews[0].still_source, null);
});

test('PromptFormPanel restores + Add action button and deduplicates Effective H3 prompt', async () => {
  const {doc} = installMiniDom();
  const {PromptFormPanel} = await import('../../web/h3c_prompt_form.mjs');
  const box = {id: 'b1', frames: 85, cut: true, prompt: 'integrated_multimodal_description:\n[Shot 1] A woman stands by a window.'};
  const editor = {
    state: {boxes: [box], prompt: ''},
    selected: 0,
    readOnly: [],
    stale: false,
    statusById: new Map([['b1', {effective_prompt: 'FULL EFFECTIVE PROMPT'}]]),
    effectivePromptEl: {hidden: false},
    box: () => box,
    video: () => box,
    statusOf: (b) => editor.statusById.get(b?.id),
    host: {context: () => 39},
    applyPrompt() { return true; },
  };
  const panel = new PromptFormPanel(editor);
  doc.body.append(panel.root);
  panel.render();

  // Deduplicated when editor.effectivePromptEl is visible
  assert.equal(panel.root.querySelector('.h3pf-effective'), null);
  editor.effectivePromptEl.hidden = true;
  panel.render();
  assert.ok(panel.root.querySelector('.h3pf-effective'));

  // + Add action button increments actionSlots and adds Action 2 input
  const addAction = panel.root.querySelectorAll('button').find((b) => b.textContent === '+ Add action');
  assert.ok(addAction, '+ Add action button must exist');
  addAction.click();
  assert.ok(panel.controls.has('Shot 1 Action 2'));
});

test('Studio & TimelineEditor behavioral fixes: playRegion loadedmetadata, shortcuts, popovers, readOnly, and ?v= hygiene', () => {
  const studioSrc = readWeb('h3c_studio.mjs');
  const editorSrc = readWeb('h3c_timeline_editor.mjs');

  // playRegion waits for loadedmetadata when readyState < 1 and cleans up prior listeners
  assert.match(studioSrc, /playRegion\(\{start, end\} = \{\}\)[\s\S]*?readyState \?\? 0\) >= 1[\s\S]*?addEventListener\('loadedmetadata', begin, \{once: true\}\)/);
  assert.match(studioSrc, /this\._clearRegionPlayback\?\.\(\)/);

  // Shortcuts guard Delete/Backspace on inspectorTarget.kind === 'clip' and drawers/modals
  assert.match(studioSrc, /this\.inspectorTarget\?\.kind === 'clip'/);
  assert.match(studioSrc, /lower === 's' && !isInteractiveControl && !inDrawer && !inModal/);

  // Mobile nav highlights More for non-media drawers
  assert.match(studioSrc, /this\.mobilePage === 'media' && this\.activeDrawer && this\.activeDrawer !== 'media'/);

  // Audio drawer passes clip.box to selectAudio and avoids blank inspector on 0 clips
  assert.match(studioSrc, /selectAudio\(clip\.slot, clip\.box \?\? null\)/);
  assert.match(studioSrc, /this\.audioEmptyNote/);

  // Project Settings removes duplicate Still prompt instructions heading
  assert.doesNotMatch(studioSrc, /section\('Still prompt instructions'/);

  // TimelineEditor keeps framePickersSection outside clipShotsEl and disables rebuildButton + readOnly controls
  assert.match(editorSrc, /this\.tabPanels\.guides\.append\(this\.layerShotsNote, this\.clipShotsEl, this\.framePickersSection\)/);
  assert.match(editorSrc, /this\.rebuildButton\.disabled = renderDisabled \|\| !!layer/);
  assert.match(editorSrc, /this\.duplicateButton\.disabled = locked/);
  assert.match(editorSrc, /this\.rollSeedButton\.disabled = locked/);

  // Zero owned web/h3c_*.mjs files have local ./h3c_*.mjs imports missing ?v=
  const webFiles = fs.readdirSync(path.join(root, 'web'))
    .filter((f) => f.startsWith('h3c_') && f.endsWith('.mjs') && f !== 'h3c_partial_video.mjs');
  for (const file of webFiles) {
    const src = readWeb(file);
    assert.doesNotMatch(src, /from ['"]\.\/h3c_[^'"]+\.mjs['"]/, `${file} must include ?v= on local ES imports`);
  }
});

test('Review-round fixes: story.format roundtrip, Takes failure recovery, StoryDrawer templateRow readOnly, timeline refresh/abort, studio sourceIndex guard', async () => {
  const {parseState, serialize} = await import('../../web/h3c_timeline_model.mjs');
  const raw = JSON.stringify({
    version: 1,
    prompt: '',
    story: {
      title: 'Night Courier',
      premise: 'Flooded city run.',
      rules: 'Handheld.',
      format: 'Noir',
      template: 'custom-tpl',
      idea_images: [],
      continuity_notes: 'Keep rain constant.',
    },
    boxes: [{id: 'b1', frames: 85, prompt: 'Rain on canal', seed: 1, cut: true, first: '', last: ''}],
  });
  const parsed = parseState(raw);
  assert.equal(parsed.story.format, 'Noir', 'parseState() must preserve story.format');
  const roundtripped = parseState(serialize(parsed));
  assert.equal(roundtripped.story.format, 'Noir', 'serialize() -> parseState() must preserve story.format');
  assert.equal(parseState(JSON.stringify({version: 1, prompt: '', story: {title: 'T'}, boxes: []})).story.format, '');

  const {doc} = installMiniDom();
  const {TakesPanel} = await import('../../web/h3c_takes.mjs');
  let emptySyncs = 0;
  const takesEditor = {
    status: {ok: true},
    stale: false,
    activeTab: 'takes',
    box: () => ({id: 'b1'}),
    syncTakesEmpty: () => { emptySyncs += 1; },
    host: {
      takes: async () => { throw new Error('Transient network failure'); },
    },
  };
  const takes = new TakesPanel(takesEditor);
  await assert.rejects(() => takes.ask('b1'), /Transient network failure/);
  assert.equal(takes.loadingBox, null, 'loadingBox must clear on fetch failure');
  assert.equal(emptySyncs, 2, 'syncTakesEmpty must run both before fetch and in finally after rejection');

  const {StoryDrawer} = await import('../../web/h3c_story_drawer.mjs');
  const drawer = new StoryDrawer();
  doc.body.append(drawer.root);
  const storyState = parseState(raw);
  const host = {
    node: {id: 1},
    storyClient: {
      getTemplates: async () => ({folder: '/templates', items: []}),
    },
  };
  drawer.render(storyState, {host, editor: {state: storyState, readOnly: ['Rendering']}});
  const select = drawer.templateSlot.querySelector('select');
  assert.ok(select, 'templateRow select must mount');
  assert.equal(select.disabled, true, 'templateRow select must be disabled in read-only mode');
  drawer.render(storyState, {host, editor: {state: storyState, readOnly: []}});
  assert.equal(select.disabled, false, 'templateRow select must re-enable when unlocked');

  const timelineSrc = readWeb('h3c_timeline.js');
  const studioSrc = readWeb('h3c_studio.mjs');
  assert.match(timelineSrc, /async refresh\(\)\s*\{\s*clearTimeout\(this\.timer\);\s*this\.timer = null;/);
  assert.match(timelineSrc, /let view;\s*try\s*\{\s*const started = await this\.stillRequest\('\/h3c\/story\/check'/);
  assert.match(studioSrc, /sourceIndex >= 0\s*\?\s*`Render Clip \$\{sourceIndex \+ 1\} first to pick a frame from Stage\.`\s*:\s*'Render the source clip first\.'/);
});
