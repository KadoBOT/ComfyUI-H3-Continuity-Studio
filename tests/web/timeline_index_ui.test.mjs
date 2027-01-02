import assert from 'node:assert/strict';
import test from 'node:test';
import { installDom, findAll } from './fake_dom.mjs';
import * as model from '../../web/h3c_timeline_model.mjs?v=a857f59032fa';
import { TimelineEditor } from '../../web/h3c_timeline_editor.mjs';
import { Studio, STUDIO_SHORTCUTS } from '../../web/h3c_studio.mjs';
import { buildClipIndexEntries, filterClipEntries, hasActiveFilter } from '../../web/h3c_timeline_index.mjs';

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
  return model.parseState(JSON.stringify({
    version: 1,
    prompt: 'Cinematic night sequence',
    bible: {
      entities: [{ id: 'ent_hero', name: 'Hero', kind: 'character' }],
    },
    boxes: [
      { id: 'b1', frames: 81, prompt: '@hero enters neon diner with @image1', cut: false, cast: { Hero: 'ent_hero' } },
      { id: 'b2', frames: 81, prompt: 'Rain streaks on window glass', cut: true },
      { id: 'b3', frames: 81, prompt: '@hero looks up at rooftop sign', cut: false, join: { kind: 'transition', note: 'Slow pan' }, cast: { Hero: 'ent_hero' } },
      { id: 'b4', frames: 81, prompt: '', cut: true, new_scene: true, imported: true, import_name: 'harbor_sunrise_01.mp4' },
    ],
    markers: [
      { id: 'm2', frame: 180, label: 'Review transition seam', color: '#6ea5ff' },
      { id: 'm1', frame: 36, label: 'Opening beat', color: '#f0b84a' },
    ],
  }));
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

  // Prompt cells are dimmed consistently with clip cards in Expanded Timeline
  const expPromptCells = findAll(editor.expandedTimeline.promptRow, (n) => n.classList?.contains('h3cet-prompt-cell'));
  assert.equal(expPromptCells.length, 4);
  assert.equal(expPromptCells[0].classList.contains('is-dimmed'), true);
  assert.equal(expPromptCells[3].classList.contains('is-dimmed'), false);

  // Mutating state while Expanded Timeline is active updates Edit Index rows and counts
  editor.state.boxes.push({ id: 'b5', frames: 81, prompt: 'New night scene', cut: true, new_scene: true, seed: 5 });
  editor.renderTrack();
  rows = findAll(editor.timelineIndex.listEl, (n) => n.classList?.contains('h3cti-row'));
  assert.deepEqual(rows.map((r) => r.dataset.clipId), ['b4', 'b5']);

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

test('ARIA semantics, unique drawer IDs, bindTablist keyboard nav, and focus preservation on render', () => {
  const { editor: editorA } = makeEditor();
  const { editor: editorB } = makeEditor();

  // Unique per-instance drawer IDs
  assert.notEqual(editorA.timelineIndex.drawerEl.id, editorB.timelineIndex.drawerEl.id);
  const toggleA = findAll(editorA.timelineIndex.compactBar, (n) => n.dataset?.action === 'toggle-index')[0];
  assert.equal(toggleA.getAttribute('aria-controls'), editorA.timelineIndex.drawerEl.id);

  editorA.timelineIndex.setOpen(true);

  // role="listitem" is on wrapper div, NOT directly on <button>
  const rowButtons = findAll(editorA.timelineIndex.listEl, (n) => n.classList?.contains('h3cti-row'));
  assert.equal(rowButtons.length, 4);
  for (const btn of rowButtons) {
    assert.equal(btn.tagName, 'BUTTON');
    assert.equal(btn.getAttribute('role'), null, 'button must not override its role with listitem');
    assert.equal(btn.parentNode.getAttribute('role'), 'listitem', 'button is wrapped in role="listitem"');
  }

  // Focus is preserved on clip row and @mention pill across re-render/click
  const firstRow = rowButtons[0];
  firstRow.focus();
  assert.equal(document.activeElement, firstRow);
  editorA.timelineIndex.render();
  assert.equal(document.activeElement, firstRow, 're-render must preserve focused row element');
  assert.equal(findAll(editorA.timelineIndex.listEl, (n) => n.classList?.contains('h3cti-row'))[0], firstRow);

  const heroPill = findAll(editorA.timelineIndex.mentionRowEl, (n) => n.dataset?.mentionFilter === '@hero')[0];
  assert.ok(heroPill);
  heroPill.focus();
  click(heroPill);
  assert.equal(document.activeElement, heroPill, 'toggling @mention pill preserves focus');
  assert.equal(heroPill.getAttribute('aria-pressed'), 'true');

  // bindTablist wires tabpanel, aria-controls, aria-labelledby, roving tabIndex, and ArrowRight
  const clipsTab = editorA.timelineIndex._tabButtons.clips.btn;
  const markersTab = editorA.timelineIndex._tabButtons.markers.btn;
  assert.equal(editorA.timelineIndex.panelEl.getAttribute('role'), 'tabpanel');
  assert.equal(clipsTab.getAttribute('aria-controls'), editorA.timelineIndex.panelEl.id);
  assert.equal(editorA.timelineIndex.panelEl.getAttribute('aria-labelledby'), clipsTab.id);
  assert.equal(clipsTab.tabIndex, 0);
  assert.equal(markersTab.tabIndex, -1);

  clipsTab.focus();
  keydown(clipsTab, 'ArrowRight');
  assert.equal(editorA.timelineIndex.tab, 'markers');
  assert.equal(markersTab.getAttribute('aria-selected'), 'true');
  assert.equal(markersTab.tabIndex, 0);
  assert.equal(clipsTab.tabIndex, -1);
  assert.equal(editorA.timelineIndex.panelEl.getAttribute('aria-labelledby'), markersTab.id);
});

test('Escape inside debounce window cancels timer and clears input; Cmd/Ctrl+F respects focusPage, mobilePage, and STUDIO_SHORTCUTS', async () => {
  const { editor } = makeEditor();
  editor.timelineIndex.debounceMs = 60;
  editor.timelineIndex.setOpen(true);
  const input = findAll(editor.timelineIndex.compactBar, (n) => n.classList?.contains('h3cti-search'))[0];

  // Type text (pending debounce, query still empty) then press Escape immediately
  input.value = 'rooftop';
  input.dispatchEvent({ type: 'input', bubbles: true });
  assert.equal(editor.timelineIndex.query, '');
  const esc1 = keydown(input, 'Escape');
  assert.equal(esc1.defaultPrevented, true);
  assert.equal(input.value, '');
  assert.equal(editor.timelineIndex.query, '');

  // Wait past debounce window to ensure stale timer was cancelled
  await new Promise((r) => setTimeout(r, 85));
  assert.equal(editor.timelineIndex.query, '', 'cancelled debounce timer must not apply stale query');

  // Standalone Escape when empty bubbles to editor.root and blurs input
  input.focus();
  assert.equal(document.activeElement, input);
  keydown(input, 'Escape');
  assert.notEqual(document.activeElement, input, 'standalone Escape blurs empty search input');

  // Studio Cmd/Ctrl+F guards on focusPage & non-timeline mobile tabs
  const studio = new Studio();
  const savedWrap = document.createElement('div');
  const savedBar = document.createElement('div');
  savedWrap.append(savedBar);
  studio.host = { editor, savedBar, hasVideo: () => true, watch: () => null, sync: () => {} };
  studio.borrow();
  document.body.append(studio.root);

  // In Studio, Escape when empty bubbles to Studio.key() which blurs input and focuses studio.root
  input.focus();
  assert.equal(document.activeElement, input);
  keydown(input, 'Escape');
  assert.equal(document.activeElement, studio.root, 'empty search bubbles Escape to Studio.key() and focuses studio.root');

  const fireCtrlF = () => {
    let prevented = false;
    studio.key({
      type: 'keydown',
      key: 'f',
      ctrlKey: true,
      metaKey: false,
      shiftKey: false,
      altKey: false,
      repeat: false,
      target: studio.root,
      preventDefault() { prevented = true; },
      stopPropagation() {},
    });
    return prevented;
  };

  studio.focusPage = 'story';
  assert.equal(fireCtrlF(), false, 'Cmd/Ctrl+F must not hijack browser find on focusPage');
  studio.focusPage = null;

  studio.mobileMedia = { matches: true };
  studio.mobilePage = 'viewer';
  assert.equal(fireCtrlF(), false, 'Cmd/Ctrl+F must not hijack browser find on hidden mobile tab');
  studio.mobilePage = 'timeline';
  assert.equal(fireCtrlF(), true, 'Cmd/Ctrl+F works on mobile timeline tab');

  // STUDIO_SHORTCUTS documents Ctrl/Cmd+F
  const allShortcuts = STUDIO_SHORTCUTS.flatMap((g) => g.items);
  assert.ok(
    allShortcuts.some((item) => item.keys.includes('Ctrl/Cmd') && item.keys.includes('F')),
    'STUDIO_SHORTCUTS documents Ctrl/Cmd+F',
  );

  studio.giveBack();
});

test('compact timeline dimming updates immediately after prompt commit and status change under active filter', () => {
  setupDom();
  const { editor } = makeEditor();
  editor.timelineIndex.setOpen(true);

  // 1. Prompt edit via commit() under active text filter
  editor.timelineIndex.setQuery('window', { immediate: true });
  const boxNodes = () => [...editor.trackEl.children].filter((n) => n.classList?.contains?.('h3ct-box'));
  assert.deepEqual(
    boxNodes().map((n) => [n.dataset.boxId, n.classList.contains('h3ct-dimmed')]),
    [
      ['b1', true],
      ['b2', false],
      ['b3', true],
      ['b4', true],
    ],
  );

  // Edit b1's prompt to include "window" and commit()
  editor.state.boxes[0].prompt = '@hero looks through the diner window';
  editor.commit();
  assert.deepEqual(
    boxNodes().map((n) => [n.dataset.boxId, n.classList.contains('h3ct-dimmed')]),
    [
      ['b1', false],
      ['b2', false],
      ['b3', true],
      ['b4', true],
    ],
    'compact .h3ct-box dimming must update immediately on commit() without a second render',
  );

  // 2. Status poll update via setStatus() under active status filter
  editor.timelineIndex.clearFilters();
  editor.timelineIndex.toggleStatus('outdated');
  assert.deepEqual(
    boxNodes().map((n) => [n.dataset.boxId, n.classList.contains('h3ct-dimmed')]),
    [
      ['b1', true],
      ['b2', false],
      ['b3', true],
      ['b4', true],
    ],
  );

  // Simulate status poll marking b2 as done and b1 as outdated
  editor.setStatus({
    ok: true,
    boxes: [
      { id: 'b1', status: 'outdated' },
      { id: 'b2', status: 'done' },
      { id: 'b3', status: 'next' },
      { id: 'b4', status: 'done' },
    ],
  });
  assert.deepEqual(
    boxNodes().map((n) => [n.dataset.boxId, n.classList.contains('h3ct-dimmed')]),
    [
      ['b1', false],
      ['b2', true],
      ['b3', true],
      ['b4', true],
    ],
    'compact .h3ct-box dimming must update immediately on status poll under active status filter',
  );

  // 3. ARIA: .h3cti-empty sits outside role="list" and .h3cti-toggle uses aria-expanded without aria-pressed
  editor.timelineIndex.setQuery('definitely-no-match-xyz', { immediate: true });
  assert.equal(editor.timelineIndex.listEl.getAttribute('role'), 'list');
  assert.equal(editor.timelineIndex.listEl.hidden, true);
  assert.equal(editor.timelineIndex.listEl.children.length, 0, 'role="list" must not contain non-listitem empty message');
  assert.equal(editor.timelineIndex.emptyEl.hidden, false);
  assert.equal(editor.timelineIndex.emptyEl.parentNode, editor.timelineIndex.panelEl);
  const compactToggle = findAll(editor.timelineIndex.compactBar, (n) => n.classList?.contains?.('h3cti-toggle'))[0];
  assert.equal(compactToggle.getAttribute('aria-expanded'), 'true');
  assert.equal(compactToggle.getAttribute('aria-pressed'), null, 'disclosure toggle must not set redundant aria-pressed');

  // 4. Batched Expanded Timeline render does not trigger a redundant uncached timelineIndex.render()
  editor.expandedTimeline.setActive(true);
  let indexRenderCalls = 0;
  const origIndexRender = editor.timelineIndex.render.bind(editor.timelineIndex);
  editor.timelineIndex.render = (opts) => {
    indexRenderCalls += 1;
    return origIndexRender(opts);
  };
  editor.commit();
  assert.equal(indexRenderCalls, 1, 'batched Expanded commit() should call timelineIndex.render() exactly once');

  // 5. Contrast tokens: .h3cti-search uses --h3c-border-control and forced-colors active Highlight borders
  const indexStyle = document.getElementById('h3cti-style')?.textContent || '';
  assert.match(
    indexStyle,
    /\.h3cti-search\s*\{[^}]*border:\s*1px\s+solid\s+var\(--h3c-border-control,\s*#6b768c\)/i,
    '.h3cti-search input border must use --h3c-border-control token for WCAG 2.2 SC 1.4.11 contrast',
  );
  assert.match(
    indexStyle,
    /@media\s*\(forced-colors:\s*active\)\s*\{[^}]*\.h3cti-toggle\[aria-expanded="true"\][^}]*\.h3cti-tab\[aria-selected="true"\][^}]*\.h3cti-pill\[aria-pressed="true"\][^}]*border-color:\s*Highlight/i,
    'active toggle/tab/pill borders should use Highlight in forced-colors: active',
  );
});

test('Compact Edit Index floats on Studio root, collapses Filters behind toggle with active count badge, and shortens search placeholder', () => {
  const { editor } = makeEditor();

  // Search placeholder is shortened while aria-label and title preserve full scope
  const compactSearch = findAll(editor.timelineIndex.compactBar, (n) => n.classList?.contains('h3cti-search'))[0];
  const expandedSearch = findAll(editor.timelineIndex.expandedBar, (n) => n.classList?.contains('h3cti-search'))[0];
  for (const input of [compactSearch, expandedSearch]) {
    assert.equal(input.placeholder, 'Search clips…');
    assert.equal(input.getAttribute('aria-label'), 'Search clips, @mentions, markers');
    assert.equal(input.title, 'Search clips, @mentions, markers');
  }

  // Open Edit Index in compact mode: Filters toggle is visible and filter rows are collapsed by default
  editor.timelineIndex.setOpen(true);
  const filtersBtn = editor.timelineIndex.filtersToggleBtn;
  const badge = editor.timelineIndex.filtersBadgeEl;
  assert.ok(filtersBtn, 'Filters toggle button exists');
  assert.equal(filtersBtn.hidden, false);
  assert.equal(filtersBtn.getAttribute('aria-expanded'), 'false');
  assert.equal(filtersBtn.getAttribute('aria-controls'), editor.timelineIndex.filtersEl.id);
  assert.equal(editor.timelineIndex.filtersEl.hidden, true, 'compact filters are collapsed by default');
  assert.equal(badge.hidden, true, 'badge hidden when no filters are active');

  // Clicking Filters button expands pill rows
  click(filtersBtn);
  assert.equal(filtersBtn.getAttribute('aria-expanded'), 'true');
  assert.equal(editor.timelineIndex.filtersEl.hidden, false, 'clicking Filters reveals pill rows');

  // Activating status, cut, and mention filters updates the badge count and preserves it when collapsed
  editor.timelineIndex.toggleStatus('outdated');
  editor.timelineIndex.toggleJoinKind('cut');
  editor.timelineIndex.toggleMention('@hero');
  assert.equal(badge.hidden, false);
  assert.equal(badge.textContent, '3');
  assert.equal(filtersBtn.classList.contains('has-active'), true);

  click(filtersBtn);
  assert.equal(editor.timelineIndex.filtersEl.hidden, true, 'clicking Filters again collapses pill rows');
  assert.equal(badge.hidden, false, 'active count badge remains visible when collapsed');
  assert.equal(badge.textContent, '3');

  // Clearing filters hides the badge
  editor.timelineIndex.clearFilters();
  assert.equal(badge.hidden, true);
  assert.equal(badge.textContent, '');
  assert.equal(filtersBtn.classList.contains('has-active'), false);

  // Switching to Expanded timeline hides the compact Filters toggle and shows filter rows directly
  editor.expandedTimeline.setActive(true);
  assert.equal(filtersBtn.hidden, true, 'expanded right-rail hides compact Filters toggle');
  assert.equal(editor.timelineIndex.filtersEl.hidden, false, 'expanded right-rail keeps filter rows visible');
  editor.expandedTimeline.setActive(false);
  assert.equal(filtersBtn.hidden, false);
  assert.equal(editor.timelineIndex.filtersEl.hidden, true);

  // Studio.borrow() mounts compactDrawerHost directly on studio.root (floating overlay) instead of studio.track
  const studio = new Studio();
  const savedWrap = document.createElement('div');
  const savedBar = document.createElement('div');
  savedWrap.append(savedBar);
  studio.host = { editor, savedBar, hasVideo: () => true, watch: () => null, sync: () => {} };
  studio.borrow();
  assert.equal(editor.timelineIndex.compactDrawerHost.parentNode, studio.root, 'compact Edit Index mounts on studio.root');
  assert.notEqual(editor.timelineIndex.compactDrawerHost.parentNode, studio.track, 'compact Edit Index is not inline inside studio.track');

  studio.giveBack();
  assert.equal(editor.timelineIndex.compactDrawerHost.parentNode, editor.root, 'giveBack restores compactDrawerHost to editor.root');
});

test('positionCompactIndexDrawer clamps below banners/bar, clears inline styles on close/minimize/giveBack, and Escape ignores hidden compact index', () => {
  const { editor } = makeEditor();
  const studio = new Studio();
  const savedWrap = document.createElement('div');
  const savedBar = document.createElement('div');
  savedWrap.append(savedBar);
  studio.host = { editor, savedBar, hasVideo: () => true, watch: () => null, sync: () => {} };
  studio.borrow();
  document.body.append(studio.root);

  const compactHost = editor.timelineIndex.compactDrawerHost;

  // Short desktop viewport (420px tall) with a visible banner pushing studio.main top to 96px and track top to 240px:
  // Available height above track = 240 - 96 - 16 = 128px (must NOT be forced to 160px over bar/banners).
  studio.root.getBoundingClientRect = () => ({ left: 0, top: 0, right: 1024, bottom: 420, width: 1024, height: 420 });
  studio.bar.getBoundingClientRect = () => ({ left: 0, top: 0, right: 1024, bottom: 48, width: 1024, height: 48 });
  studio.main.getBoundingClientRect = () => ({ left: 0, top: 96, right: 1024, bottom: 240, width: 1024, height: 144 });
  studio.track.getBoundingClientRect = () => ({ left: 0, top: 240, right: 1024, bottom: 420, width: 1024, height: 180 });

  editor.timelineIndex.setOpen(true);
  assert.equal(compactHost.style.bottom, '188px');
  assert.equal(compactHost.style['--h3cti-max-h'], '128px', 'clamps below visible banner without 160px floor');
  assert.equal(compactHost.style.left, undefined, 'does not stamp redundant inline left');

  // Closing Edit Index clears inline positioning styles via onDrawerLayoutChange
  editor.timelineIndex.setOpen(false);
  assert.equal(compactHost.style.bottom, undefined, 'setOpen(false) clears inline bottom');
  assert.equal(compactHost.style['--h3cti-max-h'], undefined, 'setOpen(false) clears inline --h3cti-max-h');

  // Re-open, then minimize timeline dock -> clears inline styles and Escape does NOT swallow keypress
  editor.timelineIndex.setOpen(true);
  assert.equal(compactHost.style.bottom, '188px');
  studio.setTimelineMinimized(true);
  assert.equal(compactHost.style.bottom, undefined, 'minimizing timeline clears inline bottom');
  assert.equal(compactHost.style['--h3cti-max-h'], undefined, 'minimizing timeline clears inline --h3cti-max-h');

  studio.focusPage = 'story';
  let prevented = false;
  studio.key({
    type: 'keydown',
    key: 'Escape',
    ctrlKey: false,
    metaKey: false,
    shiftKey: false,
    altKey: false,
    repeat: false,
    target: studio.root,
    preventDefault() { prevented = true; },
    stopPropagation() {},
  });
  assert.equal(prevented, true);
  assert.equal(editor.timelineIndex.isOpen, true, 'hidden compact Edit Index must not swallow Escape when timeline is minimized');
  assert.equal(studio.focusPage, null, 'Escape fell through to exit focusPage');

  // Restore timeline, then hide on mobile non-timeline tab -> Escape does not close hidden compact index
  studio.setTimelineMinimized(false);
  studio.mobileMedia = { matches: true };
  studio.mobilePage = 'clip';
  studio.key({
    type: 'keydown',
    key: 'Escape',
    ctrlKey: false,
    metaKey: false,
    shiftKey: false,
    altKey: false,
    repeat: false,
    target: studio.root,
    preventDefault() {},
    stopPropagation() {},
  });
  assert.equal(editor.timelineIndex.isOpen, true, 'hidden compact Edit Index must not swallow Escape on mobile non-timeline tab');
  assert.equal(studio.mobilePage, 'viewer', 'Escape fell through to return to mobile viewer');

  // Desktop open -> giveBack() clears inline positioning styles before restoring to editor.root
  studio.mobileMedia = { matches: false };
  studio.positionCompactIndexDrawer();
  assert.equal(compactHost.style.bottom, '188px');
  assert.equal(compactHost.style['--h3cti-max-h'], '128px');

  studio.giveBack();
  assert.equal(compactHost.parentNode, editor.root);
  assert.equal(compactHost.style.left, undefined, 'giveBack clears inline left');
  assert.equal(compactHost.style.bottom, undefined, 'giveBack clears inline bottom');
  assert.equal(compactHost.style['--h3cti-max-h'], undefined, 'giveBack clears inline --h3cti-max-h');

  // TimelineIndex.destroy() clears onDrawerLayoutChange
  editor.timelineIndex.onDrawerLayoutChange = () => {};
  editor.timelineIndex.destroy();
  assert.equal(editor.timelineIndex.onDrawerLayoutChange, null, 'destroy() clears onDrawerLayoutChange');
});

test('Filters toggle badge has aria-hidden + dynamic aria-label, and closing drawer or collapsing filters restores focus', () => {
  const { editor } = makeEditor();
  const idx = editor.timelineIndex;
  const compactToggle = findAll(idx.compactBar, (n) => n.dataset?.action === 'toggle-index')[0];

  idx.setOpen(true);
  assert.equal(idx.filtersBadgeEl.getAttribute('aria-hidden'), 'true', 'badge count is aria-hidden to avoid reading Filters3');
  assert.equal(idx.filtersToggleBtn.getAttribute('aria-label'), 'Filters');

  idx.toggleStatus('outdated');
  idx.toggleJoinKind('cut');
  assert.equal(idx.filtersToggleBtn.getAttribute('aria-label'), 'Filters (2 active)');

  idx.clearFilters();
  assert.equal(idx.filtersToggleBtn.getAttribute('aria-label'), 'Filters');

  // Focus inside filtersEl -> collapsing Filters restores focus to filtersToggleBtn
  idx.setFiltersExpanded(true);
  const outdatedPill = findAll(idx.filtersEl, (n) => n.dataset?.statusFilter === 'outdated')[0];
  outdatedPill.focus();
  assert.equal(document.activeElement, outdatedPill);
  idx.setFiltersExpanded(false);
  assert.equal(document.activeElement, idx.filtersToggleBtn, 'collapsing Filters restores focus to Filters toggle button');

  // Focus on closeBtn inside drawerEl -> clicking closeBtn restores focus to active Index toggle button
  idx.closeBtn.focus();
  assert.equal(document.activeElement, idx.closeBtn);
  click(idx.closeBtn);
  assert.equal(idx.isOpen, false);
  assert.equal(document.activeElement, compactToggle, 'closing Edit Index via closeBtn restores focus to Index toggle button');

  // CSS regression: .h3cti-host.is-compact .h3cti-filters must keep flex-shrink: 0 and a definite max-height
  const indexStyle = document.getElementById('h3cti-style')?.textContent || '';
  assert.match(
    indexStyle,
    /\.h3cti-host\.is-compact\s*\{[^}]*--h3cti-drawer-max-h:\s*min\(420px,\s*52vh,\s*var\(--h3cti-max-h,\s*420px\)\)/i,
    '.h3cti-host.is-compact must define --h3cti-drawer-max-h',
  );
  assert.match(
    indexStyle,
    /\.h3cti-host\.is-compact\s+\.h3cti-drawer\s*\{[^}]*max-height:\s*var\(--h3cti-drawer-max-h\)/i,
    '.h3cti-host.is-compact .h3cti-drawer must consume --h3cti-drawer-max-h',
  );
  assert.match(
    indexStyle,
    /\.h3cti-host\.is-compact\s+\.h3cti-filters\s*\{[^}]*max-height:\s*min\(160px,\s*calc\(max\(0px,\s*var\(--h3cti-drawer-max-h\)\s*-\s*52px\)\s*\*\s*0\.45\)\)[^}]*flex-shrink:\s*0/i,
    '.h3cti-host.is-compact .h3cti-filters must keep flex-shrink: 0 and a definite max-height bound',
  );
  assert.doesNotMatch(
    indexStyle,
    /\.h3cti-filters\s*\{[^}]*flex-shrink:\s*1/i,
    '.h3cti-filters must never set flex-shrink: 1 (collapses filters on long timelines)',
  );
  assert.match(
    indexStyle,
    /\.h3cti-pill-row\s*\{[^}]*flex-shrink:\s*0/i,
    '.h3cti-pill-row must keep flex-shrink: 0 so rows stay uncrushed when Filters scrolls',
  );

  // Studio.key() Escape: preserves focus restoration to Index toggle when focus is inside drawerEl,
  // and focuses studio.root when focus is outside drawerEl.
  const studio = new Studio();
  const savedWrap = document.createElement('div');
  const savedBar = document.createElement('div');
  savedWrap.append(savedBar);
  studio.host = { editor, savedBar, hasVideo: () => true, watch: () => null, sync: () => {} };
  studio.borrow();
  document.body.append(studio.root);

  idx.setOpen(true);
  idx.filtersToggleBtn.focus();
  assert.equal(document.activeElement, idx.filtersToggleBtn);
  studio.key({
    type: 'keydown',
    key: 'Escape',
    ctrlKey: false,
    metaKey: false,
    shiftKey: false,
    altKey: false,
    repeat: false,
    target: idx.filtersToggleBtn,
    preventDefault() {},
    stopPropagation() {},
  });
  assert.equal(idx.isOpen, false);
  assert.equal(document.activeElement, compactToggle, 'Escape inside drawerEl preserves focus restoration to Index toggle');

  idx.setOpen(true);
  studio.root.focus();
  studio.key({
    type: 'keydown',
    key: 'Escape',
    ctrlKey: false,
    metaKey: false,
    shiftKey: false,
    altKey: false,
    repeat: false,
    target: studio.root,
    preventDefault() {},
    stopPropagation() {},
  });
  assert.equal(idx.isOpen, false);
  assert.equal(document.activeElement, studio.root, 'Escape outside drawerEl focuses studio.root');

  studio.giveBack();
});

test('Edit Index color filter chips, clip color dots, and unlabeled clip dimming work end-to-end', () => {
  setupDom();
  const doc = {
    version: 1,
    prompt: '',
    boxes: [
      { id: 'c1', frames: 24, prompt: 'Opening shot', seed: 1, cut: false, color: '#4EA1F3' },
      { id: 'c2', frames: 24, prompt: 'Action beat', seed: 2, cut: true, color: '#E0605A' },
      { id: 'c3', frames: 24, prompt: 'Unlabeled shot', seed: 3, cut: true },
    ],
  };

  // Unit assertions on buildClipIndexEntries / filterClipEntries / hasActiveFilter
  const parsed = model.parseState(JSON.stringify(doc));
  const entries = buildClipIndexEntries(parsed);
  assert.equal(entries[0].color, '#4EA1F3');
  assert.equal(entries[0].colorName, 'Blue');
  assert.equal(entries[2].color, '');
  assert.equal(entries[2].colorName, '');
  assert.equal(hasActiveFilter({ colors: new Set(['#4EA1F3']) }), true);
  assert.deepEqual(
    filterClipEntries(entries, { colors: new Set(['#4EA1F3']) }).map((e) => e.id),
    ['c1'],
  );

  // Full Studio + TimelineIndex DOM test
  const { editor } = makeEditor(doc);
  try {
    const idx = editor.timelineIndex;
    idx.setOpen(true);

    // Color filter chip row renders all 8 MARKER_COLORS
    const colorRow = findAll(idx.filtersEl, (n) => n.dataset?.facet === 'color')[0];
    assert.ok(colorRow, 'Color filter row should render in filtersEl');
    const colorBtns = findAll(colorRow, (n) => n.dataset?.colorFilter);
    assert.equal(colorBtns.length, model.MARKER_COLORS.length);

    // Clip rows render color dots only for colored clips
    const rows = findAll(idx.listEl, (n) => n.classList?.contains('h3cti-row'));
    assert.equal(rows.length, 3);
    assert.equal(rows[0].dataset.clipColor, '#4EA1F3');
    const dot0 = findAll(rows[0], (n) => n.classList?.contains('h3cti-clip-color-dot'))[0];
    const dot2 = findAll(rows[2], (n) => n.classList?.contains('h3cti-clip-color-dot'))[0];
    assert.equal(dot0.hidden, false);
    assert.equal(dot0.style['--h3cti-clip-color'] || dot0.style.getPropertyValue?.('--h3cti-clip-color'), '#4EA1F3');
    assert.equal(dot2.hidden, true);

    // Toggle Blue filter chip -> only c1 matches, c2 and unlabeled c3 are dimmed
    const blueBtn = colorBtns.find((b) => b.dataset.colorFilter === '#4EA1F3');
    assert.ok(blueBtn);
    blueBtn.click();
    assert.equal(blueBtn.getAttribute('aria-pressed'), 'true');
    assert.equal(idx.getActiveFilterCount(), 1);
    assert.deepEqual(idx.getMatchingClipIds(), ['c1']);
    const matchSet = idx.getMatchSet();
    assert.equal(matchSet.has('c1'), true);
    assert.equal(matchSet.has('c2'), false);
    assert.equal(matchSet.has('c3'), false);

    // Clear filters -> all 3 clips visible again
    idx.clearFilters();
    assert.equal(idx.getActiveFilterCount(), 0);
    assert.equal(idx.getMatchSet(), null);
    assert.equal(idx.getMatchingClipIds().length, 3);

    // Clearing a clip's color hides its dot on reused row DOM
    editor.setClipsColor(0, '');
    const updatedRows = findAll(idx.listEl, (n) => n.classList?.contains('h3cti-row'));
    const updatedDot0 = findAll(updatedRows[0], (n) => n.classList?.contains('h3cti-clip-color-dot'))[0];
    assert.equal(updatedDot0.hidden, true);
    assert.equal(updatedRows[0].dataset.clipColor, undefined);
  } finally {
    editor.destroy();
  }
});
