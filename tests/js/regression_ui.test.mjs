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
    get options() { return this.children.filter((c) => c.tagName === 'OPTION'); }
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

test('TimelineFace CSS hides [hidden] conflict actions and styles face buttons', () => {
  const face = readWeb('h3c_timeline_face.mjs');
  assert.match(face, /\.h3ct-face \[hidden\]\s*\{\s*display:\s*none\s*!important;/);
  assert.match(face, /\.h3ct-conflict-actions\[hidden\]\s*\{\s*display:\s*none\s*!important;/);
  assert.match(face, /\.h3ct-face button\s*\{/);
});

test('templateRow falls back to Saved template aria-label and supports setValue / setDisabled', async () => {
  installMiniDom();
  const {templateRow} = await import('../../web/h3c_templates.mjs');
  const row = templateRow({
    value: 'a.md',
    disabled: true,
    load: async () => ({folder: '/templates', templates: [{id: 'a.md', name: 'A', characters: 10}], examples: []}),
  }, () => {});
  const select = row.querySelector('select');
  assert.ok(select);
  assert.equal(select.getAttribute('aria-label'), 'Saved template');
  assert.equal(select.disabled, true);
  row.setDisabled(false);
  assert.equal(select.disabled, false);
  row.setValue('b.md');
  assert.equal(select.value, 'b.md');
});

test('TakesPanel sets loadingBox while takes fetch is pending and clears on rejection', async () => {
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

  let emptySyncs = 0;
  const failing = new TakesPanel({
    status: {ok: true},
    stale: false,
    activeTab: 'takes',
    box: () => ({id: 'b1'}),
    syncTakesEmpty: () => { emptySyncs += 1; },
    host: {
      takes: async () => { throw new Error('Transient network failure'); },
    },
  });
  await assert.rejects(() => failing.ask('b1'), /Transient network failure/);
  assert.equal(failing.loadingBox, null, 'loadingBox must clear on fetch failure');
  assert.equal(emptySyncs, 2, 'syncTakesEmpty must run both before fetch and in finally after rejection');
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
  assert.equal(editor.state.boxes[0].previews, undefined, 'read-only loadSources() must not mutate box.previews');
});

test('Classic Studio & TimelineEditor non-UI fixes, story.format roundtrip, and ?v= hygiene', async () => {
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

  const studioSrc = readWeb('h3c_studio.mjs');
  const editorSrc = readWeb('h3c_timeline_editor.mjs');
  const timelineSrc = readWeb('h3c_timeline.js');

  // playRegion waits for loadedmetadata when readyState < 1 and cleans up prior listeners
  assert.match(studioSrc, /playRegion\(\{start, end[^}]*\} = \{\}\)[\s\S]*?readyState \?\? 0\) >= 1[\s\S]*?addEventListener\('loadedmetadata', begin, \{once: true\}\)/);
  assert.match(studioSrc, /this\._clearRegionPlayback\?\.\(\)/);

  // Classic Studio wires sync/conflict banners, activity bar, Story switcher, Autosave, Forget key, pictures/thinking, in-place clip revision
  assert.match(studioSrc, /showConflictBanner\(/);
  assert.match(studioSrc, /showSyncNotice\(/);
  assert.match(studioSrc, /onExternalProjectSynced\(/);
  assert.match(studioSrc, /onProjectSwitched\(/);
  assert.match(studioSrc, /showActivity\(/);
  assert.match(studioSrc, /tracks\.startFrame\(/);
  assert.match(studioSrc, /Forget key/);
  assert.match(studioSrc, /this\.autosaveInput/);

  // TimelineEditor exposes hasPendingTyping/cancelPendingTyping, Revise clip with AI, readOnly lock, and hasVideo guard
  assert.match(editorSrc, /get hasPendingTyping\(\)/);
  assert.match(editorSrc, /cancelPendingTyping\(\)/);
  assert.match(editorSrc, /Revise clip with AI/);
  assert.match(editorSrc, /advanced:\s*this\.isPromptAdvanced\(box\)/);
  assert.match(studioSrc, /const advanced = Boolean\(detail\.advanced\);[\s\S]*?runStoryExpand\?\.\(boxId,\s*\{[\s\S]*?advanced,/);
  assert.match(timelineSrc, /runStoryExpand\(boxId,\s*\{[^}]*advanced = false[\s\S]*?if \(advanced\) body\.advanced = true;/);
  assert.match(editorSrc, /this\.duplicateButton\.disabled = locked/);
  assert.match(editorSrc, /this\.rollSeedButton\.disabled = locked/);

  // TimelineHost refresh & check abort hygiene
  assert.match(timelineSrc, /async refresh\([^)]*\)\s*\{\s*clearTimeout\(this\.timer\);\s*this\.timer = null;/);
  assert.match(timelineSrc, /let view;\s*try\s*\{\s*const started = await this\.stillRequest\('\/h3c\/story\/check'/);

  // Zero web/h3c_*.mjs files have local ./h3c_*.mjs imports missing ?v=
  const webFiles = fs.readdirSync(path.join(root, 'web'))
    .filter((f) => f.startsWith('h3c_') && f.endsWith('.mjs') && f !== 'h3c_partial_video.mjs');
  for (const file of webFiles) {
    const src = readWeb(file);
    assert.doesNotMatch(src, /from\s*['"]\.\/h3c_[^'"]+\.mjs['"]/, `${file} must include ?v= on local ES imports`);
  }
});
