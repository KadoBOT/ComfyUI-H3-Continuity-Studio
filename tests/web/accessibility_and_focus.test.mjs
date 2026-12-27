import test from 'node:test';
import assert from 'node:assert/strict';
import {findAll, installDom} from './fake_dom.mjs';
import {captureFocusOrigin, focusSurface, getFocusableElements, restoreFocus, trapFocus} from '../../web/h3c_focus.mjs';
import {Studio} from '../../web/h3c_studio.mjs';
import {TimelineEditor} from '../../web/h3c_timeline_editor.mjs';

function setupDom() {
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
  proto.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100});
  proto.getClientRects ??= () => [proto.getBoundingClientRect()];
  proto.setCustomValidity ??= () => {};
  proto.checkValidity ??= () => true;
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', {get: () => ({valid: true})});
  proto.focus = function focus() { document.activeElement = this; };
  proto.blur = function blur() { if (document.activeElement === this) document.activeElement = document.body; };
  proto.matches = function matches(selector) {
    const tag = this.tagName?.toLowerCase() ?? '';
    return selector.split(',').some((raw) => {
      const s = raw.trim();
      if (!s) return false;
      if (s === 'details:not([open])') return tag === 'details' && !this.open && this.getAttribute('open') == null;
      if (s === '[hidden]') return Boolean(this.hidden);
      if (s === 'a[href]') return tag === 'a' && this.getAttribute('href') != null;
      if (s === 'button:not([disabled])') return tag === 'button' && !this.disabled;
      if (s === 'input:not([disabled]):not([type="hidden"])') return tag === 'input' && !this.disabled && this.type !== 'hidden';
      if (s === 'select:not([disabled])') return tag === 'select' && !this.disabled;
      if (s === 'textarea:not([disabled])') return tag === 'textarea' && !this.disabled;
      if (s === '[tabindex]:not([tabindex="-1"])') {
        const ti = this.getAttribute('tabindex');
        return ti != null && ti !== '-1';
      }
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
  proto.querySelectorAll = function querySelectorAll(selector) {
    const parts = selector.split(',').map((p) => p.trim()).filter(Boolean);
    return findAll(this, (node) => node !== this && parts.some((p) => node.matches?.(p)));
  };
  proto.querySelector = function querySelector(selector) { return this.querySelectorAll(selector)[0] ?? null; };
  proto.scrollIntoView ??= () => {};
  const patchStyle = (node) => {
    node.style.setProperty = function setProperty(k, v) { this[k] = v; };
    node.style.removeProperty = function removeProperty(k) { delete this[k]; };
    return node;
  };
  patchStyle(body);
  patchStyle(docEl);
  const origCreate = document.createElement.bind(document);
  document.createElement = (tag) => patchStyle(origCreate(tag));
  const docListeners = new Map();
  document.addEventListener = (type, fn) => {
    if (!docListeners.has(type)) docListeners.set(type, new Set());
    docListeners.get(type).add(fn);
  };
  document.removeEventListener = (type, fn) => { docListeners.get(type)?.delete(fn); };
  document.dispatchEvent = (evt) => {
    for (const fn of [...(docListeners.get(evt.type) ?? [])]) fn(evt);
  };
  globalThis.window = globalThis;
  globalThis.addEventListener ??= () => {};
  globalThis.removeEventListener ??= () => {};
  globalThis.innerWidth = 1280;
  globalThis.innerHeight = 720;
  globalThis.matchMedia = () => ({matches: false, addEventListener() {}, removeEventListener() {}});
  globalThis.MutationObserver = class { observe() {} disconnect() {} };
  globalThis.localStorage = {getItem: () => null, setItem() {}};
  globalThis.CustomEvent ??= class CustomEvent {
    constructor(type, init = {}) { this.type = type; this.bubbles = Boolean(init.bubbles); this.detail = init.detail; }
    preventDefault() {}
    stopPropagation() {}
  };
  globalThis.getComputedStyle = () => ({display: 'block', visibility: 'visible', getPropertyValue: () => '', paddingLeft: '0px', paddingRight: '0px'});
}

test('h3c_focus helpers trap Tab/Shift+Tab, skip closed details, and restore focus origin', () => {
  setupDom();
  const trigger = document.createElement('button');
  const dialog = document.createElement('div');
  const firstBtn = document.createElement('button');
  const closedDetails = document.createElement('details');
  const summary = document.createElement('summary');
  const hiddenInsideDetails = document.createElement('button');
  closedDetails.append(summary, hiddenInsideDetails);
  dialog.append(firstBtn, closedDetails);
  document.body.append(trigger, dialog);

  trigger.focus();
  const origin = captureFocusOrigin();
  assert.equal(origin, trigger);

  const focusables = getFocusableElements(dialog);
  assert.deepEqual(focusables, [firstBtn, summary], 'Closed <details> children should not be focusable');

  const release = trapFocus(dialog);
  focusSurface(dialog);
  assert.equal(document.activeElement, firstBtn);

  // Shift+Tab from first wraps to last (summary)
  let prevented = false;
  document.dispatchEvent({type: 'keydown', key: 'Tab', shiftKey: true, preventDefault() { prevented = true; }});
  assert.equal(prevented, true);
  assert.equal(document.activeElement, summary);

  // Tab from last wraps to first
  prevented = false;
  document.dispatchEvent({type: 'keydown', key: 'Tab', shiftKey: false, preventDefault() { prevented = true; }});
  assert.equal(prevented, true);
  assert.equal(document.activeElement, firstBtn);

  release();
  assert.equal(restoreFocus(origin), true);
  assert.equal(document.activeElement, trigger);
});

test('Studio track clamp uses viewport-scaled clamp and overlay/mobile drawer transitions manage focus', () => {
  setupDom();
  const studio = new Studio();
  document.body.append(studio.root);

  const css = document.getElementById('h3cx-style')?.textContent ?? '';
  assert.match(css, /\.h3cx-track\s*\{[^}]*clamp\(168px,\s*var\(--h3cx-track-h,\s*min\(28vh,\s*220px\)\),\s*60vh\)/);
  assert.equal(studio.paneLimits('track').min, 168);

  // Focus overlay handoff and restore
  const storyTab = studio.pageButtons.story;
  storyTab.focus();
  studio.openFocus('story');
  assert.equal(studio.focus.contains(document.activeElement), true, 'openFocus should move focus into .h3cx-focus');
  studio.backToViewer();
  assert.equal(document.activeElement, storyTab, 'backToViewer should restore focus to triggering tab');

  // Mobile inspector drawer handoff and restore
  studio.mobileMedia = {matches: true};
  const clipMobileBtn = studio.mobileButtons.clip;
  clipMobileBtn.focus();
  studio.setInspectorVisible(true);
  assert.equal(studio.mobilePage, 'clip');
  assert.equal(studio.inspector.contains(document.activeElement), true, 'Mobile inspector open should move focus into .h3cx-inspector');
  studio.setInspectorVisible(false);
  assert.equal(studio.mobilePage, 'viewer');
  assert.equal(document.activeElement, clipMobileBtn, 'Closing mobile inspector should restore focus to Clip button');
});

test('Expanded Timeline edge handles support keyboard resize/trim, More drawer inputs are labeled, and Composer restores focus on Escape', () => {
  setupDom();
  const state = {
    version: 1,
    boxes: [
      {id: 'c1', frames: 73, prompt: 'First clip', seed: 101},
      {id: 'c2', frames: 68, prompt: 'Second clip', seed: 202},
    ],
  };
  let raw = JSON.stringify(state);
  const host = {
    read: () => raw,
    write: (v) => { raw = v; },
    context: () => 39,
    connected: () => ({images: [], audios: [], videos: [], video_audios: []}),
    status: async () => ({ok: true, boxes: {}}),
    undoStep: () => {},
    changed: () => {},
    timelineSize: () => [1280, 720],
  };
  const editor = new TimelineEditor(host);
  editor.load();
  const et = editor.expandedTimeline;
  document.body.append(et.root);
  et.setActive(true);

  // Edge handle is a focusable button/slider with aria-label and ArrowRight resizes duration
  const resizeHandle = findAll(et.videoGrid, (n) => n.dataset?.resizeEdge === 'right')[0];
  assert.equal(resizeHandle?.tagName, 'BUTTON');
  assert.equal(resizeHandle.getAttribute('role'), 'slider');
  assert.ok(resizeHandle.getAttribute('aria-label')?.includes('Clip 1 duration'));
  const beforeFrames = editor.state.boxes[0].frames;
  resizeHandle.dispatchEvent({type: 'keydown', key: 'ArrowRight', shiftKey: false, preventDefault() {}, stopPropagation() {}});
  assert.ok(editor.state.boxes[0].frames > beforeFrames, 'ArrowRight on resize edge handle should increase clip frames');

  // Floating Composer aria-modal, More drawer labels, and focus restoration to prompt cell
  const promptCell = findAll(et.promptGrid, (n) => n.classList?.contains('h3cet-prompt-cell'))[1];
  promptCell.focus();
  et.openClipComposer(1, null, promptCell, {openMore: true});
  assert.equal(et._composerEl.getAttribute('role'), 'dialog');
  assert.equal(et._composerEl.getAttribute('aria-modal'), 'true');

  const seedIn = findAll(et._composerEl, (n) => n.dataset?.moreSeed === 'c2')[0];
  const noteIn = findAll(et._composerEl, (n) => n.dataset?.moreJoinNote === 'c2')[0];
  const frIn = findAll(et._composerEl, (n) => n.dataset?.setFrames === 'c2')[0];
  assert.equal(seedIn?.getAttribute('aria-label'), 'Seed');
  assert.equal(noteIn?.getAttribute('aria-label'), 'Join note');
  assert.equal(frIn?.getAttribute('aria-label'), 'Frames');
  assert.ok(frIn?.placeholder?.includes('Frames'));

  // Escape hierarchy: sub-popover closes before composer; closing composer restores focus to promptCell
  let subClosed = false;
  et._activePopover = {close() { subClosed = true; }};
  assert.equal(et.closePopover(), true);
  assert.equal(subClosed, true, 'First Escape closes nested sub-popover');
  assert.ok(et._composerEl, 'Composer stays open when sub-popover closes');

  assert.equal(et.closePopover(), true);
  assert.equal(et._composerEl, null, 'Second Escape closes Floating Composer');
  assert.equal(document.activeElement, promptCell, 'Closing composer restores focus to triggering prompt cell');
});
