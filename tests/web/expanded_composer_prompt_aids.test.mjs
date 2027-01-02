import test from 'node:test';
import assert from 'node:assert/strict';
import { findAll, installDom } from './fake_dom.mjs';
import { createEmptyPromptSpec } from '../../web/h3c_prompt_spec.mjs';
import { Studio } from '../../web/h3c_studio.mjs';
import { TimelineEditor } from '../../web/h3c_timeline_editor.mjs';

function setupDomWithObserverTracking() {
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
  proto.getBoundingClientRect ??= () => ({ left: 120, top: 100, right: 680, bottom: 140, width: 560, height: 40 });
  proto.getClientRects ??= () => [proto.getBoundingClientRect()];
  proto.setCustomValidity ??= () => {};
  proto.checkValidity ??= () => true;
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', { get: () => ({ valid: true }) });
  proto.focus = function focus() {
    document.activeElement = this;
    this.dispatchEvent({ type: 'focus', target: this, bubbles: false });
  };
  proto.blur = function blur() {
    if (document.activeElement === this) document.activeElement = null;
    this.dispatchEvent({ type: 'blur', target: this, bubbles: false });
  };
  proto.setSelectionRange = function setSelectionRange(start, end) {
    this.selectionStart = start;
    this.selectionEnd = end;
  };
  proto.setRangeText = function setRangeText(replacement, start = this.selectionStart ?? 0, end = this.selectionEnd ?? start) {
    const val = String(this.value ?? '');
    this.value = val.slice(0, start) + replacement + val.slice(end);
    this.selectionStart = start + replacement.length;
    this.selectionEnd = this.selectionStart;
  };
  proto.insertBefore ??= function insertBefore(node, ref) {
    node.remove();
    const at = ref ? this.childNodes.indexOf(ref) : -1;
    if (at >= 0) this.childNodes.splice(at, 0, node);
    else this.childNodes.push(node);
    node.parentNode = this;
    return node;
  };
  proto.click = function click() {
    if (!this.disabled) {
      this.dispatchEvent({ type: 'click', target: this, bubbles: true, button: 0, preventDefault() {}, stopPropagation() {} });
    }
  };
  proto.matches ??= function matches(selector) {
    const tag = this.tagName?.toLowerCase() ?? '';
    return selector.split(',').some((raw) => {
      const s = raw.trim();
      if (!s) return false;
      let rest = s;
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
      for (const cls of classes) {
        if (!this.classList?.contains(cls)) return false;
      }
      for (const [name, expected] of attrs) {
        const actual = this.getAttribute?.(name);
        if (actual == null) return false;
        if (expected !== null && actual !== expected) return false;
      }
      return Boolean(wantTag || classes.length || attrs.length);
    });
  };
  proto.closest ??= function closest(selector) {
    for (let cur = this; cur; cur = cur.parentNode) {
      if (cur.matches?.(selector)) return cur;
    }
    return null;
  };
  proto.querySelectorAll ??= function querySelectorAll(selector) {
    const parts = selector.split(',').map((p) => p.trim()).filter(Boolean);
    return findAll(this, (node) => node !== this && parts.some((p) => node.matches?.(p)));
  };
  proto.querySelector ??= function querySelector(selector) { return this.querySelectorAll(selector)[0] ?? null; };
  proto.scrollIntoView ??= () => {};
  proto.pause ??= () => {};
  proto.play ??= () => Promise.resolve();
  proto.load ??= () => {};

  const patchStyle = (node) => {
    node.style.setProperty = function setProperty(k, v) { this[k] = v; };
    node.style.removeProperty = function removeProperty(k) { delete this[k]; };
    return node;
  };
  patchStyle(body);
  patchStyle(docEl);
  const origCreate = document.createElement.bind(document);
  document.createElement = (tag) => patchStyle(origCreate(tag));
  document.addEventListener ??= () => {};
  document.removeEventListener ??= () => {};
  globalThis.window = globalThis;
  globalThis.addEventListener ??= () => {};
  globalThis.removeEventListener ??= () => {};
  globalThis.innerWidth = 1440;
  globalThis.innerHeight = 900;
  globalThis.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });

  const resizeObservers = new Set();
  globalThis.ResizeObserver = class FakeResizeObserver {
    constructor(cb) { this.cb = cb; this.connected = false; }
    observe() { this.connected = true; resizeObservers.add(this); }
    disconnect() { this.connected = false; resizeObservers.delete(this); }
  };
  globalThis.MutationObserver = class { observe() {} disconnect() {} };
  const store = new Map();
  globalThis.localStorage = {
    getItem: (k) => store.get(k) ?? null,
    setItem: (k, v) => store.set(k, String(v)),
  };
  globalThis.CustomEvent ??= class CustomEvent {
    constructor(type, init = {}) {
      this.type = type;
      this.bubbles = Boolean(init.bubbles);
      this.detail = init.detail;
    }
  };
  return { resizeObservers };
}

function makeHost({ triggerInfo = { wired: false, sourceTitle: '', tokens: '', tokensSource: null } } = {}) {
  const s1 = createEmptyPromptSpec();
  s1.summary = 'Nadia @image17 walks past @image9 while @audio1 plays.';
  s1.shots[0].action_chain.primary_action = 'Nadia @image17 walks past broken @image9 in neon rain @audio1.';
  s1.shots[0].dialogue = [{ speakers: ['S1'], identity: '<Subject 1>', language: 'English', text: 'Check @image17 and @image9.' }];

  let currentTriggerInfo = triggerInfo;
  const connectedState = {
    images: [
      { name: 'image17', title: 'Nadia', preview: '/thumbs/nadia.png' },
      { name: 'image4', title: 'Rain Alley', preview: '/thumbs/alley.png' },
    ],
    audios: [
      { name: 'audio1', title: 'Alley Ambience', preview: '' },
    ],
    videos: [],
    video_audios: [],
  };
  let savedText = JSON.stringify({
    version: 1,
    shared: 'Cinematic neo-noir lighting',
    boxes: [
      {
        id: 'c1',
        frames: 81,
        prompt: 'Nadia @image17 walks past broken @image9 in neon rain @audio1.',
        prompt_spec: s1,
      },
    ],
    disabled_refs: [],
  });

  const host = {
    read: () => savedText,
    write: (text) => { savedText = text; return true; },
    changed: () => {},
    context: () => 25,
    connected: () => ({
      images: connectedState.images.map((r) => ({ ...r })),
      audios: connectedState.audios.map((r) => ({ ...r })),
      videos: [],
      video_audios: [],
    }),
    triggerWordsInfo: () => currentTriggerInfo,
    setTriggerWordsInfo(next) { currentTriggerInfo = next; },
    undoStep: () => {},
    hasVideo: () => true,
    isManaged: () => false,
    promptPresetFetch: null,
  };
  const editor = new TimelineEditor(host);
  host.editor = editor;
  return { host, editor };
}

test('Floating Composer mounts MentionLayer in One-box and Sections, highlights valid/missing tokens, refreshes on mute, and cleans up observers & MentionCard', () => {
  const { resizeObservers } = setupDomWithObserverTracking();
  const studio = new Studio();
  document.body.append(studio.root);
  const { host, editor } = makeHost();
  studio.host = host;
  studio.borrow();
  studio.setTimelineExpanded(true);

  const et = editor.expandedTimeline;
  let cardHideCalls = 0;
  const origHide = editor.card.hide.bind(editor.card);
  editor.card.hide = () => { cardHideCalls += 1; return origHide(); };

  // 1. Open One-box composer
  const baselineObservers = resizeObservers.size;
  et.openClipComposer(0);
  assert.ok(et._composerEl, 'Floating Composer opens');
  assert.equal(et._composerMentionLayers.length, 1, 'One-box mounts 1 MentionLayer');
  assert.equal(resizeObservers.size, baselineObservers + 1, 'One active ResizeObserver for One-box MentionLayer');

  const marks = findAll(et._composerEl, (n) => n.classList?.contains('h3cm-mark'));
  assert.equal(marks.length, 3, 'Highlights @image17, @image9, and @audio1');
  const byText = new Map(marks.map((m) => [m.textContent, m.className]));
  assert.equal(byText.get('@image17'), 'h3cm-mark', 'Valid @image17 highlighted blue');
  assert.equal(byText.get('@audio1'), 'h3cm-mark', 'Valid @audio1 highlighted blue');
  assert.equal(byText.get('@image9'), 'h3cm-mark missing', 'Missing @image9 highlighted red');

  // 2. Mute @image17 -> highlight turns red immediately; re-enable -> turns blue again
  editor.setReferencesEnabled(['image17'], false);
  et._refreshComposerMentionLayers();
  const mutedMarks = new Map(findAll(et._composerEl, (n) => n.classList?.contains('h3cm-mark')).map((m) => [m.textContent, m.className]));
  assert.equal(mutedMarks.get('@image17'), 'h3cm-mark missing', 'Muted @image17 switches to missing/red highlight');

  editor.setReferencesEnabled(['image17'], true);
  et._refreshComposerMentionLayers();
  const enabledMarks = new Map(findAll(et._composerEl, (n) => n.classList?.contains('h3cm-mark')).map((m) => [m.textContent, m.className]));
  assert.equal(enabledMarks.get('@image17'), 'h3cm-mark', 'Re-enabled @image17 returns to valid/blue highlight');

  // 3. Scrolling composer body hides MentionCard
  const bodyEl = et._composerEl.querySelector('.h3cet-comp-body');
  const hidesBeforeScroll = cardHideCalls;
  bodyEl.dispatchEvent({ type: 'scroll', target: bodyEl });
  assert.ok(cardHideCalls > hidesBeforeScroll, 'Scrolling composer hides MentionCard');

  // 4. Switch to Sections mode (summary, shots, dialogue) -> each mounts MentionLayer and destroys prior observers
  const secToggle = et._composerEl.querySelector('[data-action="toggle-sections"]');
  const hidesBeforeMode = cardHideCalls;
  secToggle.click();
  assert.ok(cardHideCalls > hidesBeforeMode, 'Switching mode hides MentionCard');
  assert.equal(et._composerSections, true);
  assert.equal(et._composerMentionLayers.length, 1, 'Summary section mounts 1 MentionLayer');
  assert.equal(resizeObservers.size, baselineObservers + 1, 'Prior One-box ResizeObserver destroyed on mode switch');

  et._composerSection = 'shots';
  et._renderComposer();
  assert.equal(et._composerMentionLayers.length, 1, 'Shots section mounts MentionLayer for shot action textarea');
  assert.equal(resizeObservers.size, baselineObservers + 1, 'Zero leaked ResizeObservers after switching to shots');

  et._composerSection = 'dialogue';
  et._renderComposer();
  assert.equal(et._composerMentionLayers.length, 1, 'Dialogue section mounts MentionLayer for dialogue textarea');
  assert.equal(resizeObservers.size, baselineObservers + 1, 'Zero leaked ResizeObservers after switching to dialogue');

  // 5. Closing composer destroys all MentionLayers, disconnects all ResizeObservers, and hides MentionCard
  const hidesBeforeClose = cardHideCalls;
  et.closeComposer();
  assert.equal(et._composerMentionLayers.length, 0, 'All MentionLayers cleared on close');
  assert.equal(resizeObservers.size, baselineObservers, 'Zero orphaned ResizeObservers remain after close');
  assert.ok(cardHideCalls > hidesBeforeClose, 'Closing composer hides MentionCard');

  editor.destroy();
});

test('Ref thumbnail popover puts Insert @slot at cursor first, inserts with execCommand and setRangeText fallback, and respects readOnly/promptDraftsReady', () => {
  setupDomWithObserverTracking();
  const studio = new Studio();
  document.body.append(studio.root);
  const { host, editor } = makeHost();
  studio.host = host;
  studio.borrow();
  studio.setTimelineExpanded(true);

  const et = editor.expandedTimeline;
  et.openClipComposer(0);

  const ta = et._composerEl.querySelector('.h3cet-prompt-ta');
  assert.ok(ta);
  ta.value = 'Nadia walks';
  ta.focus();
  ta.setSelectionRange(5, 5); // right after "Nadia"

  // Open ref popover for @image17
  const findImage17Btn = () => findAll(et._composerEl, (n) => String(n.dataset?.refThumbKey ?? '').includes('image17'))[0];
  const refBtn = findImage17Btn();
  assert.ok(refBtn, 'Plugged @image17 thumbnail button exists');
  refBtn.click();

  const popItems = findAll(et._activePopover?.el, (n) => n.classList?.contains('h3cet-pop-item'));
  assert.ok(popItems.length >= 3, 'Popover has insert, mute, and unplug actions');
  assert.equal(popItems[0].dataset.action, 'ref-insert', 'Insert action is first in popover');
  assert.equal(popItems[0].textContent, 'Insert @image17 at cursor');
  assert.equal(popItems[1].dataset.action, 'ref-mute');
  assert.equal(popItems[2].dataset.action, 'ref-unplug');

  // 1. Test execCommand('insertText') path
  const execCalls = [];
  document.execCommand = (cmd, showUi, val) => {
    execCalls.push({ cmd, showUi, val });
    ta.setRangeText(val, ta.selectionStart, ta.selectionEnd);
    ta.dispatchEvent({ type: 'input', target: ta, bubbles: true });
    return true;
  };
  popItems[0].click();
  assert.equal(execCalls.length, 1, 'Uses document.execCommand(insertText) when supported');
  assert.equal(execCalls[0].cmd, 'insertText');
  assert.equal(execCalls[0].val, ' @image17');
  assert.equal(ta.value, 'Nadia @image17 walks');

  // 2. Test setRangeText fallback when execCommand returns false
  ta.value = 'Rain falls';
  ta.focus();
  ta.setSelectionRange(4, 4);
  document.execCommand = () => false;
  findImage17Btn().click();
  const insertBtn2 = et._activePopover.el.querySelector('[data-action="ref-insert"]');
  insertBtn2.click();
  assert.equal(ta.value, 'Rain @image17 falls', 'Falls back to setRangeText when execCommand returns false');

  // 3. Disabled when editor.promptDraftsReady() returns false
  editor.promptDraftsReady = () => false;
  findImage17Btn().click();
  assert.equal(et._activePopover.el.querySelector('[data-action="ref-insert"]').disabled, true, 'Disabled when promptDraftsReady() is false');
  et._closeSubPopover();

  // 4. Disabled when editor.readOnly is active
  editor.promptDraftsReady = () => true;
  editor.state.requires = ['unsupported-feature'];
  findImage17Btn().click();
  assert.equal(et._activePopover.el.querySelector('[data-action="ref-insert"]').disabled, true, 'Disabled when editor.readOnly is active');

  editor.destroy();
});

test('Floating Composer displays wired LoRA trigger-words notice and hides it when unwired', () => {
  setupDomWithObserverTracking();
  const studio = new Studio();
  document.body.append(studio.root);
  const { host, editor } = makeHost({
    triggerInfo: { wired: false, sourceTitle: '', tokens: '', tokensSource: null },
  });
  studio.host = host;
  studio.borrow();
  studio.setTimelineExpanded(true);

  const et = editor.expandedTimeline;
  et.openClipComposer(0);

  const noticeHidden = et._composerEl.querySelector('[data-trigger-notice="1"]');
  assert.ok(noticeHidden, 'Trigger notice node exists');
  assert.equal(noticeHidden.hidden, true, 'Hidden when no LoRA trigger words are wired');
  assert.equal(noticeHidden.dataset.state, 'hidden');

  // Wire trigger words -> notice appears with formatted source and tokens
  host.setTriggerWordsInfo({
    wired: true,
    sourceTitle: 'Nadia LoRA',
    tokens: 'nadia_noir, wet_neon',
    tokensSource: 'static',
  });
  et._syncComposerChrome();
  assert.equal(noticeHidden.hidden, false, 'Visible when LoRA trigger words are wired');
  assert.equal(noticeHidden.dataset.state, 'wired');
  assert.ok(noticeHidden.textContent.includes('Nadia LoRA'), 'Shows wired source title');
  assert.ok(noticeHidden.textContent.includes('nadia_noir, wet_neon'), 'Shows wired trigger tokens');

  // Unwire -> hides automatically
  host.setTriggerWordsInfo({ wired: false, sourceTitle: '', tokens: '', tokensSource: null });
  et._syncComposerChrome();
  assert.equal(noticeHidden.hidden, true, 'Hides automatically when unwired');

  editor.destroy();
});

test('Floating Composer mounts PromptPresetsBar, applies preset to active clip, updates prompt text, and guards readOnly/promptDraftsReady', () => {
  setupDomWithObserverTracking();
  const studio = new Studio();
  document.body.append(studio.root);
  const { host, editor } = makeHost();
  studio.host = host;
  studio.borrow();
  studio.setTimelineExpanded(true);

  const et = editor.expandedTimeline;
  et.openClipComposer(0);

  const presetsTrigger = et._composerEl.querySelector('.h3pf-presets-trigger');
  const presetsSave = et._composerEl.querySelector('.h3pf-presets-save-btn');
  assert.ok(presetsTrigger, 'PromptPresetsBar trigger renders inside Floating Composer');
  assert.ok(presetsSave, 'PromptPresetsBar save button renders inside Floating Composer');

  // Open preset browser popover
  presetsTrigger.click();
  const popover = et._composerEl.querySelector('.h3pf-presets-popover');
  assert.ok(popover && !popover.hidden, 'Preset browser popover opens');
  assert.equal(popover.style.position, 'fixed', 'Floating popover positions cleanly within viewport bounds');

  // Apply first built-in preset
  const applyBtns = findAll(popover, (n) => n.tagName === 'BUTTON' && n.textContent === 'Apply');
  assert.ok(applyBtns.length > 0, 'Built-in preset Apply buttons render');
  const beforePrompt = editor.state.boxes[0].prompt;
  applyBtns[0].click();
  assert.notEqual(editor.state.boxes[0].prompt, beforePrompt, 'Applying preset updates clip prompt immediately');

  // Disabled when promptDraftsReady() is false
  editor.promptDraftsReady = () => false;
  et._composerPresetsBar.sync();
  assert.equal(presetsSave.disabled, true, 'Save button disabled when promptDraftsReady() is false');
  presetsTrigger.click();
  const blockedApplyBtns = findAll(et._composerEl.querySelector('.h3pf-presets-popover'), (n) => n.tagName === 'BUTTON' && n.textContent === 'Apply');
  assert.ok(blockedApplyBtns.length > 0 && blockedApplyBtns.every((b) => b.disabled), 'Apply buttons disabled when promptDraftsReady() is false');

  // Disabled when readOnly is active
  editor.promptDraftsReady = () => true;
  editor.state.requires = ['unsupported-feature'];
  et._composerPresetsBar.sync();
  assert.equal(presetsSave.disabled, true, 'Save button disabled when readOnly is active');
  const roApplyBtns = findAll(et._composerEl.querySelector('.h3pf-presets-popover'), (n) => n.tagName === 'BUTTON' && n.textContent === 'Apply');
  assert.ok(roApplyBtns.length > 0 && roApplyBtns.every((b) => b.disabled), 'Apply buttons disabled when readOnly is active');

  editor.destroy();
});
