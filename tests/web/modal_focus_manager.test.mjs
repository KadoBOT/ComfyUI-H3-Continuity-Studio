import test from 'node:test';
import assert from 'node:assert/strict';
import { findAll, installDom } from './fake_dom.mjs';
import {
  createModalFocusManager,
  getActiveModalLayers,
  getFocusableElements,
} from '../../web/h3c_focus_trap.mjs';
import { Studio } from '../../web/h3c_studio.mjs';
import { ExpandedTimeline } from '../../web/h3c_expanded_timeline.mjs';
import { buildMemoryConnectPopover } from '../../web/h3c_visual_memory_diagrams.mjs';
import { CastPage } from '../../web/h3c_cast.mjs';
import { LibraryManager } from '../../web/h3c_library_manager.mjs';
import { CameraPickerModal } from '../../web/h3c_camera_picker.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';

function setupDom() {
  installDom();
  const body = document.createElement('body');
  const docEl = document.createElement('html');
  document.body = body;
  document.documentElement = docEl;

  const docListeners = new Map();
  document.addEventListener = (type, fn, capture = false) => {
    const key = `${type}:${Boolean(capture)}`;
    if (!docListeners.has(key)) docListeners.set(key, []);
    docListeners.get(key).push(fn);
  };
  document.removeEventListener = (type, fn, capture = false) => {
    const key = `${type}:${Boolean(capture)}`;
    docListeners.set(key, (docListeners.get(key) ?? []).filter((f) => f !== fn));
  };
  document.dispatchDocEvent = (event, capture = true) => {
    const key = `${event.type}:${Boolean(capture)}`;
    for (const fn of [...(docListeners.get(key) ?? [])]) fn(event);
  };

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
  proto.focus = function focus() {
    document.activeElement = this;
    document.dispatchDocEvent({ type: 'focusin', target: this, preventDefault() {}, stopPropagation() {} }, true);
  };
  proto.blur = function blur() {
    if (document.activeElement === this) document.activeElement = null;
  };
  proto.getBoundingClientRect = () => ({ left: 40, top: 40, right: 240, bottom: 80, width: 200, height: 40 });
  proto.getClientRects = () => [proto.getBoundingClientRect()];
  proto.scrollIntoView = () => {};
  proto.setCustomValidity = () => {};
  proto.checkValidity = () => true;
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', { get: () => ({ valid: true }) });
  proto.showModal = function showModal() { this.open = true; };
  proto.close = function close() {
    this.open = false;
    this.dispatchEvent({ type: 'close', bubbles: false });
  };
  proto.insertBefore = function insertBefore(node, ref) {
    node.parentNode?.removeChild(node);
    const idx = ref ? this.childNodes.indexOf(ref) : -1;
    if (idx >= 0) this.childNodes.splice(idx, 0, node);
    else this.childNodes.push(node);
    node.parentNode = this;
    return node;
  };
  proto.matches = function matches(selector) {
    const tag = String(this.tagName ?? '').toLowerCase();
    return selector.split(',').some((raw) => {
      let rest = raw.trim();
      if (!rest) return false;
      const attrs = [];
      rest = rest.replace(/\[([^\]=]+)(?:=(?:"([^"]*)"|'([^']*)'|([^\]]*)))?\]/g, (_, name, v1, v2, v3) => {
        attrs.push([name.trim(), v1 ?? v2 ?? v3 ?? null]);
        return '';
      });
      const classes = [];
      rest = rest.replace(/\.([a-zA-Z0-9_-]+)/g, (_, cls) => {
        classes.push(cls);
        return '';
      });
      const wantTag = rest.trim().toLowerCase();
      if (wantTag && wantTag !== '*' && wantTag !== tag) return false;
      for (const cls of classes) if (!this.classList?.contains(cls)) return false;
      for (const [name, expected] of attrs) {
        const actual = this.getAttribute?.(name);
        if (actual == null) return false;
        if (expected !== null && actual !== expected) return false;
      }
      return Boolean(wantTag || classes.length || attrs.length);
    });
  };
  proto.closest = function closest(selector) {
    for (let cur = this; cur; cur = cur.parentNode) {
      if (cur.matches?.(selector)) return cur;
    }
    return null;
  };
  proto.querySelectorAll = function querySelectorAll(selector) {
    return findAll(this, (node) => node !== this && node.matches?.(selector));
  };
  proto.querySelector = function querySelector(selector) {
    return this.querySelectorAll(selector)[0] ?? null;
  };
  const origDispatch = proto.dispatchEvent;
  proto.dispatchEvent = function dispatchEvent(event) {
    event.target ??= this;
    return origDispatch.call(this, event);
  };

  const patchStyle = (node) => {
    node.style.setProperty = function setProperty(k, v) { this[k] = v; };
    node.style.removeProperty = function removeProperty(k) { delete this[k]; };
    return node;
  };
  patchStyle(body);
  patchStyle(docEl);
  const origCreate = document.createElement.bind(document);
  document.createElement = (tag) => patchStyle(origCreate(tag));

  const winListeners = new Map();
  globalThis.window = globalThis;
  globalThis.addEventListener = (type, fn, capture = false) => {
    const key = `${type}:${Boolean(capture)}`;
    if (!winListeners.has(key)) winListeners.set(key, []);
    winListeners.get(key).push(fn);
  };
  globalThis.removeEventListener = (type, fn, capture = false) => {
    const key = `${type}:${Boolean(capture)}`;
    winListeners.set(key, (winListeners.get(key) ?? []).filter((f) => f !== fn));
  };
  globalThis.innerWidth = 1440;
  globalThis.innerHeight = 900;
  globalThis.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  globalThis.MutationObserver = class { observe() {} disconnect() {} };
  globalThis.localStorage = { getItem: () => null, setItem() {} };
  globalThis.CustomEvent = class CustomEvent {
    constructor(type, init = {}) {
      this.type = type;
      this.bubbles = Boolean(init.bubbles);
      this.detail = init.detail;
    }
    preventDefault() {}
    stopPropagation() {}
  };
  globalThis.getComputedStyle = () => ({ getPropertyValue: () => '', paddingLeft: '0px', paddingRight: '0px' });

  const dispatchKey = (target, key, extra = {}) => {
    let prevented = false;
    let stopped = false;
    const ev = {
      type: 'keydown',
      key,
      target,
      bubbles: true,
      ...extra,
      preventDefault() { prevented = true; },
      stopPropagation() { stopped = true; },
    };
    document.dispatchDocEvent(ev, true);
    if (!stopped && target?.dispatchEvent) target.dispatchEvent(ev);
    if (!stopped) {
      for (const fn of [...(winListeners.get('keydown:true') ?? []), ...(winListeners.get('keydown:false') ?? [])]) {
        fn(ev);
      }
    }
    return { prevented, stopped };
  };

  return { dispatchKey };
}

test('getFocusableElements collects enabled controls, links, and tabindex>=0 while skipping hidden, inert, and collapsed details', () => {
  setupDom();
  const root = document.createElement('div');
  const btn = document.createElement('button');
  const disabledBtn = document.createElement('button');
  disabledBtn.disabled = true;
  const hiddenInput = document.createElement('input');
  hiddenInput.type = 'hidden';
  const textInput = document.createElement('input');
  textInput.type = 'text';
  const select = document.createElement('select');
  const textarea = document.createElement('textarea');
  const link = document.createElement('a');
  link.setAttribute('href', '#clip');
  const deadLink = document.createElement('a');
  const customTab = document.createElement('div');
  customTab.setAttribute('tabindex', '0');
  const negTab = document.createElement('div');
  negTab.setAttribute('tabindex', '-1');

  const hiddenWrap = document.createElement('div');
  hiddenWrap.hidden = true;
  hiddenWrap.append(document.createElement('button'));

  const inertWrap = document.createElement('div');
  inertWrap.setAttribute('inert', '');
  inertWrap.append(document.createElement('button'));

  const closedDetails = document.createElement('details');
  closedDetails.open = false;
  const summary = document.createElement('summary');
  const insideClosed = document.createElement('button');
  closedDetails.append(summary, insideClosed);

  const openDetails = document.createElement('details');
  openDetails.open = true;
  const openSummary = document.createElement('summary');
  const insideOpen = document.createElement('button');
  openDetails.append(openSummary, insideOpen);

  root.append(btn, disabledBtn, hiddenInput, textInput, select, textarea, link, deadLink, customTab, negTab, hiddenWrap, inertWrap, closedDetails, openDetails);
  const found = getFocusableElements(root);
  assert.deepEqual(found, [btn, textInput, select, textarea, link, customTab, summary, openSummary, insideOpen]);
});

test('createModalFocusManager supports nested stacking, Tab/Shift+Tab wrapping, inert exemptions, and fallback restoration', () => {
  const { dispatchKey } = setupDom();
  const comfyCanvas = document.createElement('div');
  const preInert = document.createElement('div');
  preInert.inert = true;
  preInert.setAttribute('inert', '');
  const mentionPortal = document.createElement('div');
  mentionPortal.className = 'h3cm-card';
  const castPortal = document.createElement('div');
  castPortal.className = 'h3cc-popover';
  const openNativeDialog = document.createElement('dialog');
  openNativeDialog.open = true;
  const opener = document.createElement('button');
  comfyCanvas.append(opener);

  const parentModal = document.createElement('div');
  const pFirst = document.createElement('button');
  const pLast = document.createElement('button');
  parentModal.append(pFirst, pLast);

  document.body.append(comfyCanvas, preInert, mentionPortal, castPortal, openNativeDialog, parentModal);
  opener.focus();

  const parentTrap = createModalFocusManager({
    container: parentModal,
    inertSiblingsOf: parentModal,
  });
  parentTrap.activate();

  // Parent trap sets aria-modal, moves focus inside, and marks only non-exempt, non-inert siblings inert.
  assert.equal(parentModal.getAttribute('aria-modal'), 'true');
  assert.equal(document.activeElement, pFirst);
  assert.equal(comfyCanvas.inert, true);
  assert.equal(preInert.inert, true);
  assert.equal(mentionPortal.inert, undefined);
  assert.equal(castPortal.inert, undefined);
  assert.equal(openNativeDialog.inert, undefined);

  // Dynamically appended ComfyUI toast while modal is open must not be cleared on close if marked by host.
  const dynamicToast = document.createElement('div');
  dynamicToast.inert = true;
  dynamicToast.setAttribute('inert', '');
  document.body.append(dynamicToast);

  // Tab wraps inside parent modal.
  pLast.focus();
  assert.equal(dispatchKey(pLast, 'Tab').prevented, true);
  assert.equal(document.activeElement, pFirst);
  assert.equal(dispatchKey(pFirst, 'Tab', { shiftKey: true }).prevented, true);
  assert.equal(document.activeElement, pLast);

  // Nested child modal pauses parent trap and traps focus inside child.
  const childModal = document.createElement('div');
  const cFirst = document.createElement('button');
  const cLast = document.createElement('button');
  childModal.append(cFirst, cLast);
  parentModal.append(childModal);

  const childTrap = createModalFocusManager({
    container: childModal,
    fallbackFocus: () => pFirst,
  });
  childTrap.activate();
  assert.equal(getActiveModalLayers().length, 2);
  assert.equal(document.activeElement, cFirst);

  cLast.focus();
  assert.equal(dispatchKey(cLast, 'Tab').prevented, true);
  assert.equal(document.activeElement, cFirst);
  assert.equal(dispatchKey(cFirst, 'Tab', { shiftKey: true }).prevented, true);
  assert.equal(document.activeElement, cLast);

  // Detach original child opener (pLast) before closing child -> restores to fallback (pFirst).
  pLast.remove();
  childTrap.deactivate({ restoreFocus: true });
  assert.equal(getActiveModalLayers().length, 1);
  assert.equal(document.activeElement, pFirst);

  // Parent trap is active again and re-contains focus if focus escapes outside.
  opener.focus();
  assert.equal(document.activeElement, pFirst);

  // Closing parent restores ComfyUI canvas inert state and opener focus, without clearing pre-existing/dynamic inert.
  parentTrap.deactivate({ restoreFocus: true });
  assert.equal(getActiveModalLayers().length, 0);
  assert.equal(comfyCanvas.inert, false);
  assert.equal(comfyCanvas.getAttribute('inert'), null);
  assert.equal(preInert.inert, true);
  assert.equal(dynamicToast.inert, true);
  assert.equal(document.activeElement, opener);
});

test('Studio marks background siblings inert, traps Tab/Shift+Tab, and restores inert and opener focus on close', () => {
  const { dispatchKey } = setupDom();
  const comfyHost = document.createElement('div');
  const openBtn = document.createElement('button');
  comfyHost.append(openBtn);
  const mentionCard = document.createElement('div');
  mentionCard.className = 'h3cm-card';
  document.body.append(comfyHost, mentionCard);

  const studio = new Studio();
  document.body.append(studio.root);
  openBtn.focus();

  // Stub minimal host + borrow/refresh so Studio.open() and Studio.close() exercise the real focus lifecycle.
  studio.borrow = () => {};
  studio.giveBack = () => {};
  studio.refresh = () => {};
  studio.syncSaveStatus = () => {};
  studio.refreshProjectTrigger = () => {};
  studio.setPage = () => {};
  studio.snapshot = () => ({});
  const host = {
    editor: {
      box: () => ({ id: 'b1' }),
      cast: { refresh() {} },
    },
    history: { endGroup() {} },
  };

  studio.open(host);
  assert.equal(studio.root.hidden, false);
  assert.equal(studio.root.getAttribute('role'), 'dialog');
  assert.equal(studio.root.getAttribute('aria-modal'), 'true');
  assert.equal(comfyHost.inert, true);
  assert.equal(mentionCard.inert, undefined);
  assert.equal(document.activeElement, studio.root);

  const focusables = getFocusableElements(studio.root);
  assert.ok(focusables.length >= 2, 'Studio should have focusable controls');
  const first = focusables[0];
  const last = focusables.at(-1);

  last.focus();
  assert.equal(dispatchKey(last, 'Tab').prevented, true);
  assert.equal(document.activeElement, first);

  first.focus();
  assert.equal(dispatchKey(first, 'Tab', { shiftKey: true }).prevented, true);
  assert.equal(document.activeElement, last);

  studio.close();
  assert.equal(studio.root.hidden, true);
  assert.equal(comfyHost.inert, false);
  assert.equal(document.activeElement, openBtn);
});

test('ExpandedTimeline uses role=region on live hover card and traps/restores focus on composer, join popover, and anchored popovers', () => {
  const { dispatchKey } = setupDom();
  const state = model.parseState(JSON.stringify({
    boxes: [
      { id: 'b1', frames: 73, exact: true, seed: 1, prompt: 'First shot.' },
      { id: 'b2', frames: 73, exact: true, seed: 2, prompt: 'Second shot.', cut: true },
    ],
  }));
  const editor = {
    state,
    selected: 0,
    picked: 'b1',
    readOnly: [],
    status: { ok: true },
    box() { return this.state.boxes[this.selected]; },
    select(i) { this.selected = i; },
    pick(id) { this.picked = id; },
    commit() {},
    statusOf() { return { status: 'done' }; },
    bridgeStatusOf() { return null; },
    joinPreviewRegion() { return null; },
    host: {
      connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
      undoStep() {},
      context: () => ({}),
    },
  };
  const et = new ExpandedTimeline(editor);
  document.body.append(et.root);
  et.active = true;
  et.root.hidden = false;

  // 1. Live denoising preview hover card uses non-modal region semantics.
  const hoverCard = et._ensureLiveHoverEl();
  assert.equal(hoverCard.getAttribute('role'), 'region');
  assert.equal(hoverCard.getAttribute('aria-label'), 'Live denoising preview');

  // 2. Floating composer traps Tab/Shift+Tab and restores focus to opener on close.
  const compTrigger = document.createElement('button');
  et.root.append(compTrigger);
  compTrigger.focus();
  et.openClipComposer(0, null, compTrigger);
  assert.ok(et._composerEl);
  assert.equal(et._composerEl.getAttribute('role'), 'dialog');
  assert.equal(et._composerEl.getAttribute('aria-modal'), 'true');
  assert.ok(et._composerEl.getAttribute('aria-label'));
  assert.equal(et._composerEl.contains(document.activeElement), true);

  const compFocusables = getFocusableElements(et._composerEl);
  assert.ok(compFocusables.length >= 2);
  compFocusables.at(-1).focus();
  assert.equal(dispatchKey(compFocusables.at(-1), 'Tab').prevented, true);
  assert.equal(document.activeElement, compFocusables[0]);
  assert.equal(dispatchKey(compFocusables[0], 'Tab', { shiftKey: true }).prevented, true);
  assert.equal(document.activeElement, compFocusables.at(-1));

  // 3. Anchored popover nested over composer traps focus and restores back inside composer on close.
  const popAnchor = compFocusables[0];
  popAnchor.focus();
  et._openAnchoredPopover('test-pop', popAnchor, (pop) => {
    const title = document.createElement('div');
    title.className = 'h3cet-pop-title';
    title.textContent = 'Test popover';
    const b1 = document.createElement('button');
    b1.textContent = 'One';
    const b2 = document.createElement('button');
    b2.textContent = 'Two';
    pop.append(title, b1, b2);
  });
  const anchoredEl = et._activePopover?.el;
  assert.ok(anchoredEl);
  assert.equal(anchoredEl.getAttribute('role'), 'dialog');
  assert.equal(anchoredEl.getAttribute('aria-modal'), 'true');
  assert.equal(anchoredEl.getAttribute('aria-label'), 'Test popover');
  const anchoredFocusables = getFocusableElements(anchoredEl);
  assert.equal(document.activeElement, anchoredFocusables[0]);
  anchoredFocusables.at(-1).focus();
  assert.equal(dispatchKey(anchoredFocusables.at(-1), 'Tab').prevented, true);
  assert.equal(document.activeElement, anchoredFocusables[0]);
  et._closeSubPopover();
  assert.equal(document.activeElement, popAnchor);

  // Closing composer restores focus to compTrigger.
  et.closeComposer();
  assert.equal(document.activeElement, compTrigger);

  // 4. Join popover traps Tab/Shift+Tab and restores to re-rendered fallback pill when original anchor detaches.
  const joinAnchor = document.createElement('button');
  et.root.append(joinAnchor);
  joinAnchor.focus();
  et._toggleJoinPopover(1, joinAnchor);
  const joinEl = et._activePopover?.el;
  assert.ok(joinEl);
  assert.equal(joinEl.getAttribute('role'), 'dialog');
  assert.equal(joinEl.getAttribute('aria-modal'), 'true');
  assert.equal(joinEl.getAttribute('aria-label'), 'Join into Clip 2');
  const joinFocusables = getFocusableElements(joinEl);
  assert.equal(document.activeElement, joinFocusables[0]);
  joinFocusables.at(-1).focus();
  assert.equal(dispatchKey(joinFocusables.at(-1), 'Tab').prevented, true);
  assert.equal(document.activeElement, joinFocusables[0]);

  const replacementPill = document.createElement('button');
  et.root.append(replacementPill);
  et._seamJoinPills.set('b2', replacementPill);
  joinAnchor.remove();
  et._closeSubPopover();
  assert.equal(document.activeElement, replacementPill);

  et.destroy();
});

test('VisualMemoryDiagrams popover moves initial focus, traps Tab/Shift+Tab, and restores focus on Escape, outside click, and Apply', () => {
  const { dispatchKey } = setupDom();
  const state = {
    boxes: [
      { id: 'b1', frames: 48, prompt: 'First' },
      { id: 'b2', frames: 48, prompt: 'Second', cut: true },
    ],
  };
  const container = document.createElement('div');
  const trigger = document.createElement('button');
  container.append(trigger);
  document.body.append(container);

  // Escape restores focus
  trigger.focus();
  let canceled = 0;
  const h1 = buildMemoryConnectPopover({
    state,
    earlierIdx: 0,
    laterIdx: 1,
    container,
    onCancel: () => { canceled += 1; },
  });
  assert.equal(h1.element.getAttribute('role'), 'dialog');
  assert.equal(h1.element.getAttribute('aria-modal'), 'true');
  assert.equal(h1.element.contains(document.activeElement), true);

  const focusables = getFocusableElements(h1.element);
  assert.ok(focusables.length >= 2);
  focusables.at(-1).focus();
  assert.equal(dispatchKey(focusables.at(-1), 'Tab').prevented, true);
  assert.equal(document.activeElement, focusables[0]);
  assert.equal(dispatchKey(focusables[0], 'Tab', { shiftKey: true }).prevented, true);
  assert.equal(document.activeElement, focusables.at(-1));

  dispatchKey(h1.element, 'Escape');
  assert.equal(canceled, 1);
  assert.equal(document.activeElement, trigger);

  // Apply restores focus
  trigger.focus();
  let applied = 0;
  const h2 = buildMemoryConnectPopover({
    state,
    earlierIdx: 0,
    laterIdx: 1,
    container,
    onApply: () => { applied += 1; },
  });
  const optionBtn = findAll(h2.element, (n) => n.tagName === 'BUTTON' && !n.disabled && /Whole scene/i.test(n.textContent))[0];
  assert.ok(optionBtn);
  optionBtn.click();
  assert.equal(applied, 1);
  assert.equal(document.activeElement, trigger);

  // Close (simulating outside click) restores focus
  trigger.focus();
  const h3 = buildMemoryConnectPopover({ state, earlierIdx: 0, laterIdx: 1, container });
  h3.close();
  assert.equal(document.activeElement, trigger);
});

test('CastPage popover traps Tab/Shift+Tab, stays active above Studio inert, and restores to live re-rendered trigger', () => {
  const { dispatchKey } = setupDom();
  const state = model.parseState(JSON.stringify({
    boxes: [{ id: 'a', frames: 96, exact: true, seed: 1, prompt: 'A room.' }],
    bible: {
      entities: [
        { id: 'e1', kind: 'character', name: 'Mara', pictures: [], looks: [], description: 'Mara' },
        { id: 'e2', kind: 'character', name: 'Liam', pictures: [], looks: [], description: 'Liam' },
      ],
    },
  }));
  const chipsContainer = document.createElement('div');
  const trigger = document.createElement('button');
  trigger.dataset.key = 'add:a';
  chipsContainer.append(trigger);
  document.body.append(chipsContainer);

  const editor = {
    state,
    castChipsEl: chipsContainer,
    readOnly: [],
    host: { connected: () => ({ images: [] }) },
  };
  const page = Object.assign(Object.create(CastPage.prototype), {
    editor,
    root: document.createElement('div'),
    view: null,
    activePopover: null,
    saveSchedule() {},
  });

  trigger.focus();
  const pop = page.toggleEntityPopover({ mode: 'entity', box: state.boxes[0], trigger });
  assert.ok(pop);
  assert.equal(pop.getAttribute('role'), 'dialog');
  assert.equal(pop.getAttribute('aria-modal'), 'true');
  assert.equal(pop.getAttribute('aria-label'), 'Add from Cast');
  assert.equal(pop.contains(document.activeElement), true);

  const focusables = getFocusableElements(pop);
  assert.ok(focusables.length >= 2);
  focusables.at(-1).focus();
  assert.equal(dispatchKey(focusables.at(-1), 'Tab').prevented, true);
  assert.equal(document.activeElement, focusables[0]);
  assert.equal(dispatchKey(focusables[0], 'Tab', { shiftKey: true }).prevented, true);
  assert.equal(document.activeElement, focusables.at(-1));

  // Simulate chip container re-rendering the trigger button with the same data-key
  trigger.remove();
  const replacementTrigger = document.createElement('button');
  replacementTrigger.dataset.key = 'add:a';
  chipsContainer.append(replacementTrigger);

  dispatchKey(pop, 'Escape');
  assert.equal(page.activePopover, null);
  assert.equal(document.activeElement, replacementTrigger);
});

test('LibraryManager confirmBar marks sibling sections inert, traps Tab/Shift+Tab, and restores focus on cancel', async () => {
  const { dispatchKey } = setupDom();
  const manager = new LibraryManager({
    mount: document.body,
    adapter: {
      request: async () => ({ ok: true, projects: [], folders: [{ name: 'General', count: 0, total: 0 }], counts: { active: 0 } }),
    },
  });
  await manager.open();
  const opener = manager.searchInput;
  opener.focus();

  manager.openConfirm({ kind: 'delete', projects: [{ id: 'p1', title: 'Test Project' }] });
  assert.equal(manager.confirmBar.hidden, false);
  assert.equal(manager.confirmBar.getAttribute('role'), 'alertdialog');
  assert.equal(manager.confirmBar.getAttribute('aria-modal'), 'true');
  assert.ok(manager.confirmBar.getAttribute('aria-label'));

  // Sibling sections inside LibraryManager.dialog are inert while confirmBar is active
  assert.equal((manager.panelEl ?? manager.listEl).inert, true);
  assert.equal(manager.confirmBar.inert, undefined);
  assert.equal(manager.confirmBar.contains(document.activeElement), true);

  const focusables = getFocusableElements(manager.confirmBar);
  assert.ok(focusables.length >= 2);
  focusables.at(-1).focus();
  assert.equal(dispatchKey(focusables.at(-1), 'Tab').prevented, true);
  assert.equal(document.activeElement, focusables[0]);
  assert.equal(dispatchKey(focusables[0], 'Tab', { shiftKey: true }).prevented, true);
  assert.equal(document.activeElement, focusables.at(-1));

  // Dismiss via Escape -> restores inert siblings and focus to opener
  dispatchKey(manager.confirmBar, 'Escape');
  assert.equal(manager.confirmBar.hidden, true);
  assert.equal(manager.confirmBar.getAttribute('aria-modal'), null);
  assert.equal((manager.panelEl ?? manager.listEl).inert, false);
  assert.equal(document.activeElement, opener);

  manager.destroy();
});

test('CameraPickerModal delegates focus trap and restoration to shared focus manager', () => {
  const { dispatchKey } = setupDom();
  const opener = document.createElement('button');
  document.body.append(opener);
  opener.focus();

  const modal = new CameraPickerModal({ onApply: () => ({ ok: true }) });
  modal.open({ shotNumber: 1, initialMode: 'framing', currentCues: {} });
  assert.equal(getActiveModalLayers().length, 1);

  const dialog = modal.root.firstElementChild;
  const focusables = getFocusableElements(dialog);
  assert.ok(focusables.length >= 2);
  focusables.at(-1).focus();
  assert.equal(dispatchKey(focusables.at(-1), 'Tab').prevented, true);
  assert.equal(document.activeElement, focusables[0]);
  assert.equal(dispatchKey(focusables[0], 'Tab', { shiftKey: true }).prevented, true);
  assert.equal(document.activeElement, focusables.at(-1));

  modal.close();
  assert.equal(getActiveModalLayers().length, 0);
  assert.equal(document.activeElement, opener);
  modal.destroy();
});
