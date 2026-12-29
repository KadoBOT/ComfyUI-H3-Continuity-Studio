import assert from 'node:assert/strict';
import test from 'node:test';
import { installDom, findAll } from './fake_dom.mjs';
import { TimelineEditor } from '../../web/h3c_timeline_editor.mjs';
import { Studio } from '../../web/h3c_studio.mjs';

function setupDom() {
  installDom();
  globalThis.matchMedia ??= () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  globalThis.localStorage ??= { getItem: () => null, setItem() {}, removeItem() {} };
  globalThis.MutationObserver ??= class { observe() {} disconnect() {} takeRecords() { return []; } };
  globalThis.ResizeObserver ??= class { observe() {} disconnect() {} unobserve() {} };
  document.addEventListener ??= () => {};
  document.removeEventListener ??= () => {};
  document.querySelector ??= () => null;
  document.querySelectorAll ??= () => [];
  globalThis.window ??= globalThis;
  globalThis.innerWidth ??= 1280;
  globalThis.innerHeight ??= 800;
  window.addEventListener ??= () => {};
  window.removeEventListener ??= () => {};
  const body = document.createElement('body');
  document.body = body;
  document.documentElement = document.createElement('html');
  const proto = Object.getPrototypeOf(body);
  proto.showModal ??= function showModal() { this.open = true; };
  proto.close ??= function close() { this.open = false; };
  proto.insertBefore ??= function insertBefore(node, ref) {
    if (node.parentNode) node.remove();
    node.parentNode = this;
    const idx = ref ? this.children.indexOf(ref) : -1;
    if (idx >= 0) this.children.splice(idx, 0, node);
    else this.children.push(node);
    return node;
  };
  proto.focus ??= function focus() { document.activeElement = this; };
  proto.blur ??= function blur() { if (document.activeElement === this) document.activeElement = document.body; };
  proto.select ??= function select() {};
  proto.scrollIntoView ??= function scrollIntoView(opts) { this._lastScrollIntoView = opts; };
  proto.getBoundingClientRect ??= () => ({ left: 0, top: 0, right: 1200, bottom: 120, width: 1200, height: 120 });
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', { get: () => ({ valid: true }) });
  proto.querySelectorAll ??= function querySelectorAll(selector) {
    if (selector === 'button') return findAll(this, (n) => n.tagName === 'BUTTON');
    return [];
  };
  proto.querySelector ??= () => null;
  proto.matches = function matches(selector) {
    const tag = this.tagName?.toLowerCase() ?? '';
    return selector.split(',').some((raw) => {
      const s = raw.trim();
      if (!s) return false;
      if (s === tag) return true;
      if (s.startsWith('.') && this.classList?.contains(s.slice(1))) return true;
      return false;
    });
  };
  proto.closest = function closest(selector) {
    for (let cur = this; cur; cur = cur.parentNode) {
      if (cur.matches?.(selector)) return cur;
    }
    return null;
  };
  proto.setCustomValidity ??= () => {};
  proto.pause ??= () => {};
  proto.load ??= () => {};
  proto.play ??= () => Promise.resolve();
  const origCreate = document.createElement.bind(document);
  document.createElement = function (...args) {
    const node = origCreate(...args);
    if (node.style && typeof node.style.removeProperty !== 'function') {
      node.style.removeProperty = (k) => { delete node.style[k]; };
      node.style.setProperty ??= (k, v) => { node.style[k] = v; };
    }
    return node;
  };
  return body;
}

function makeDoc() {
  return {
    version: 1,
    prompt: 'Cinematic night sequence',
    bible: {
      characters: [{ id: 'ch_hero', name: 'Hero' }],
    },
    boxes: [
      { id: 'b1', frames: 81, prompt: '@hero enters neon diner with @image1', cut: false, cast: { Hero: 'ch_hero' } },
      { id: 'b2', frames: 81, prompt: 'Rain streaks on window glass', cut: true },
      { id: 'b3', frames: 81, prompt: '@hero looks up at rooftop sign', cut: false, join: { kind: 'transition', note: 'Slow pan' }, cast: { Hero: 'ch_hero' } },
      { id: 'b4', frames: 81, prompt: 'Harbor sunrise establishing shot', cut: true, new_scene: true },
    ],
    markers: [
      { id: 'm2', frame: 180, label: 'Review transition seam', color: '#6ea5ff' },
      { id: 'm1', frame: 36, label: 'Opening beat', color: '#f0b84a' },
    ],
  };
}

function makeStatus() {
  return {
    boxes: [
      { id: 'b1', status: 'done' },
      { id: 'b2', status: 'outdated', seam_warnings: [{ message: 'Color shift at seam' }] },
      { id: 'b3', status: 'next' },
      { id: 'b4', status: 'pending' },
    ],
  };
}

function makeEditor(doc = makeDoc()) {
  setupDom();
  let text = JSON.stringify(doc);
  const host = {
    get text() { return text; },
    read: () => text,
    write(next) { text = next; },
    changed() {},
    feeding: () => false,
    refresh: async () => {},
    context: () => 9,
    connected: () => ({ images: [{ name: 'image1' }], audios: [], videos: [], video_audios: [] }),
    status: async () => makeStatus(),
    statusNow: () => makeStatus(),
    takes: async () => ({ takes: [] }),
    takesFor: async () => ({ takes: [] }),
    viewUrl: (f) => `/view?filename=${f?.filename ?? ''}`,
    queue: async () => {},
    hasVideo: () => true,
    onChange: () => {},
  };
  const editor = new TimelineEditor(host);
  editor.timelineIndex.debounceMs = 0;
  editor.status = makeStatus();
  editor.stale = false;
  editor.statusById = new Map(editor.status.boxes.map((b) => [b.id, b]));
  editor.renderTrack();
  document.body.append(editor.root);
  return { editor, host, getText: () => text };
}

function click(el) {
  el.dispatchEvent({ type: 'click', button: 0, bubbles: true, preventDefault() {}, stopPropagation() {} });
}

function keydown(target, key, opts = {}) {
  let defaultPrevented = false;
  let propagationStopped = false;
  const event = {
    type: 'keydown',
    key,
    ctrlKey: Boolean(opts.ctrlKey),
    metaKey: Boolean(opts.metaKey),
    shiftKey: Boolean(opts.shiftKey),
    altKey: Boolean(opts.altKey),
    repeat: false,
    target,
    bubbles: true,
    preventDefault() { defaultPrevented = true; },
    stopPropagation() { propagationStopped = true; },
  };
  target.dispatchEvent(event);
  return { event, defaultPrevented, propagationStopped };
}

test('Compact and Expanded timelines both render search input, match counter, and Index toggle', () => {
  const { editor } = makeEditor();
  const compactSearch = findAll(editor.timelineIndex.compactBar, (n) => n.classList?.contains('h3cti-search'))[0];
  const compactCount = findAll(editor.timelineIndex.compactBar, (n) => n.classList?.contains('h3cti-count'))[0];
  const compactToggle = findAll(editor.timelineIndex.compactBar, (n) => n.dataset?.action === 'toggle-index')[0];
  assert.ok(compactSearch, 'compact search input exists');
  assert.ok(compactCount, 'compact match counter exists');
  assert.ok(compactToggle, 'compact Index toggle exists');
  assert.equal(compactCount.textContent, '4 clips');

  const expSearch = findAll(editor.expandedTimeline.controlBar, (n) => n.classList?.contains('h3cti-search'))[0];
  const expCount = findAll(editor.expandedTimeline.controlBar, (n) => n.classList?.contains('h3cti-count'))[0];
  const expToggle = findAll(editor.expandedTimeline.controlBar, (n) => n.dataset?.action === 'toggle-index')[0];
  assert.ok(expSearch, 'expanded search input exists');
  assert.ok(expCount, 'expanded match counter exists');
  assert.ok(expToggle, 'expanded Index toggle exists');
  assert.equal(expCount.textContent, '4 clips');
});

test('Typing @mention filters Edit Index, dims non-matching clips without mutating state, and Select matching activates BulkInspector', () => {
  const { editor } = makeEditor();
  const beforeBoxes = JSON.stringify(editor.state.boxes);

  // Open Edit Index drawer
  const toggleBtn = findAll(editor.timelineIndex.compactBar, (n) => n.dataset?.action === 'toggle-index')[0];
  click(toggleBtn);
  assert.equal(editor.timelineIndex.isOpen, true);
  assert.equal(editor.timelineIndex.drawerEl.hidden, false);

  // Type @hero
  const searchInput = findAll(editor.timelineIndex.compactBar, (n) => n.classList?.contains('h3cti-search'))[0];
  searchInput.value = '@hero';
  searchInput.dispatchEvent({ type: 'input', bubbles: true });

  // Rows filtered to b1 and b3
  const rows = findAll(editor.timelineIndex.listEl, (n) => n.classList?.contains('h3cti-row'));
  assert.deepEqual(rows.map((r) => r.dataset.clipId), ['b1', 'b3']);

  // Match counter updated in both bars
  const compactCount = findAll(editor.timelineIndex.compactBar, (n) => n.classList?.contains('h3cti-count'))[0];
  const expCount = findAll(editor.timelineIndex.expandedBar, (n) => n.classList?.contains('h3cti-count'))[0];
  assert.equal(compactCount.textContent, '2 / 4');
  assert.equal(expCount.textContent, '2 / 4');

  // Compact track boxes remain all 4, with non-matching dimmed
  const trackBoxes = findAll(editor.trackEl, (n) => n.classList?.contains('h3ct-box'));
  assert.equal(trackBoxes.length, 4, 'filtering must not remove clips from track');
  assert.equal(trackBoxes[0].classList.contains('h3ct-dimmed'), false);
  assert.equal(trackBoxes[1].classList.contains('h3ct-dimmed'), true);
  assert.equal(trackBoxes[2].classList.contains('h3ct-dimmed'), false);
  assert.equal(trackBoxes[3].classList.contains('h3ct-dimmed'), true);

  // Click Select matching -> calls setSelectedIds and opens BulkInspector
  click(editor.timelineIndex.selectMatchingBtn);
  assert.deepEqual([...editor.selectedIds], ['b1', 'b3']);
  assert.equal(editor.bulkInspector.root.hidden, false, 'BulkInspector activates when 2+ clips match');

  // State boxes remain untouched
  assert.equal(JSON.stringify(editor.state.boxes), beforeBoxes);
});

test('Status pills, cut-mode pills, and Markers tab jump/seek work in both Compact and Expanded timelines', () => {
  const { editor } = makeEditor();
  editor.timelineIndex.setOpen(true);

  // Toggle Outdated status pill
  const outdatedPill = findAll(editor.timelineIndex.drawerEl, (n) => n.dataset?.statusFilter === 'outdated')[0];
  click(outdatedPill);
  let rows = findAll(editor.timelineIndex.listEl, (n) => n.classList?.contains('h3cti-row'));
  assert.deepEqual(rows.map((r) => r.dataset.clipId), ['b2']);

  // Clear and toggle New scene cut pill
  click(editor.timelineIndex.clearBtn);
  const newScenePill = findAll(editor.timelineIndex.drawerEl, (n) => n.dataset?.joinFilter === 'new_scene')[0];
  click(newScenePill);
  rows = findAll(editor.timelineIndex.listEl, (n) => n.classList?.contains('h3cti-row'));
  assert.deepEqual(rows.map((r) => r.dataset.clipId), ['b4']);

  // Click clip row #4 in Compact mode -> selects clip, moves playhead, scrolls into view
  let seekFrames = [];
  editor.rulerEl.addEventListener('h3c-seek', (e) => seekFrames.push(e.detail?.frame));
  click(rows[0]);
  assert.equal(editor.selected, 3);
  assert.equal(editor.playheadFrame, 243);
  assert.equal(seekFrames.at(-1), 243);

  // Switch to Expanded Timeline -> filter, open state, and dimming stay synchronized
  editor.expandedTimeline.setActive(true);
  assert.equal(editor.timelineIndex.isOpen, true);
  assert.equal(editor.timelineIndex.drawerEl.parentNode, editor.expandedTimeline.indexDrawerHost);
  assert.equal(editor.expandedTimeline.indexDrawerHost.hidden, false);

  const expCards = findAll(editor.expandedTimeline.videoGrid, (n) => n.classList?.contains('h3cet-clip-card'));
  assert.equal(expCards.length, 4);
  assert.equal(expCards[0].classList.contains('is-dimmed'), true);
  assert.equal(expCards[3].classList.contains('is-dimmed'), false);

  // Switch to Markers tab -> sorted by frame, clicking seeks to marker.frame
  const markersTab = findAll(editor.timelineIndex.drawerEl, (n) => n.dataset?.tab === 'markers')[0];
  click(markersTab);
  const markerRows = findAll(editor.timelineIndex.listEl, (n) => n.classList?.contains('h3cti-row'));
  assert.deepEqual(markerRows.map((r) => Number(r.dataset.frame)), [36, 180]);

  click(markerRows[1]);
  assert.equal(editor.playheadFrame, 180);
  assert.equal(seekFrames.at(-1), 180);

  // Collapse drawer -> preserves full horizontal track width (indexDrawerHost hidden)
  click(editor.timelineIndex.closeBtn);
  assert.equal(editor.timelineIndex.isOpen, false);
  assert.equal(editor.expandedTimeline.indexDrawerHost.hidden, true);
});

test('Studio binds Cmd/Ctrl+F to focus search + open drawer and Escape dismisses search/drawer before exiting Expanded Timeline or Studio', () => {
  const { editor, host } = makeEditor();
  const studio = new Studio();
  const savedWrap = document.createElement('div');
  const savedBar = document.createElement('div');
  savedWrap.append(savedBar);
  studio.host = {
    editor,
    savedBar,
    hasVideo: () => true,
    watch: () => null,
    sync: () => {},
  };
  studio.borrow();
  document.body.append(studio.root);
  studio.setTimelineExpanded(true);
  assert.equal(studio.isTimelineExpanded(), true);

  // Cmd/Ctrl+F focuses expanded search input and opens drawer
  const makeKeyEvent = (target, key, opts = {}) => {
    let defaultPrevented = false;
    let propagationStopped = false;
    const event = {
      type: 'keydown',
      key,
      ctrlKey: Boolean(opts.ctrlKey),
      metaKey: Boolean(opts.metaKey),
      shiftKey: Boolean(opts.shiftKey),
      altKey: Boolean(opts.altKey),
      repeat: false,
      target,
      bubbles: true,
      preventDefault() { defaultPrevented = true; },
      stopPropagation() { propagationStopped = true; },
    };
    return { event, get defaultPrevented() { return defaultPrevented; }, get propagationStopped() { return propagationStopped; } };
  };

  const resF = makeKeyEvent(studio.root, 'f', { ctrlKey: true });
  studio.key(resF.event);
  assert.equal(resF.defaultPrevented, true, 'Cmd/Ctrl+F prevents browser find');
  assert.equal(editor.timelineIndex.isOpen, true);
  const expInput = findAll(editor.timelineIndex.expandedBar, (n) => n.classList?.contains('h3cti-search'))[0];
  assert.equal(document.activeElement, expInput);

  // Type query and press Escape -> clears query first without closing drawer or Expanded Timeline
  editor.timelineIndex.setQuery('harbor', { immediate: true });
  studio.key(makeKeyEvent(expInput, 'Escape').event);
  assert.equal(editor.timelineIndex.query, '');
  assert.equal(editor.timelineIndex.isOpen, true);
  assert.equal(studio.isTimelineExpanded(), true);

  // Press Escape again while search input is focused and empty -> blurs input
  studio.key(makeKeyEvent(expInput, 'Escape').event);
  assert.notEqual(document.activeElement, expInput);
  assert.equal(editor.timelineIndex.isOpen, true);
  assert.equal(studio.isTimelineExpanded(), true);

  // Press Escape again -> closes Edit Index drawer BEFORE exiting Expanded Timeline
  studio.key(makeKeyEvent(studio.root, 'Escape').event);
  assert.equal(editor.timelineIndex.isOpen, false);
  assert.equal(studio.isTimelineExpanded(), true, 'Expanded Timeline stays open when closing Edit Index');

  // Press Escape again -> now exits Expanded Timeline (without closing Studio)
  studio.key(makeKeyEvent(studio.root, 'Escape').event);
  assert.equal(studio.isTimelineExpanded(), false);

  studio.giveBack();
  assert.ok(editor.timelineIndex.compactBar.parentNode, 'giveBack restores searchBar');
});
