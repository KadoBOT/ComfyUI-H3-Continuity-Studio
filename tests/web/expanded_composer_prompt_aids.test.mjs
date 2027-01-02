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

function makeHost({ triggerInfo = { wired: false, sourceTitle: '', tokens: '', tokensSource: null }, layers = null } = {}) {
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
        ...(Array.isArray(layers) ? { layers } : {}),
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

test('MentionCard.show hover payloads distinguish valid, missing, muted, and muted+disconnected mentions', () => {
  setupDomWithObserverTracking();
  const studio = new Studio();
  document.body.append(studio.root);
  const { host, editor } = makeHost();
  studio.host = host;
  studio.borrow();
  studio.setTimelineExpanded(true);

  const et = editor.expandedTimeline;
  const shownCards = [];
  const origShow = editor.card.show.bind(editor.card);
  editor.card.show = (payload, rect) => {
    shownCards.push({ payload, rect });
    return origShow(payload, rect);
  };

  et.openClipComposer(0);
  const hooks = et._composerMentionHooks();
  const rect = { left: 100, top: 100, right: 160, bottom: 120, width: 60, height: 20 };

  // 1. Valid plugged mention (@image17)
  hooks.onHover({ name: 'image17', text: '@image17' }, rect);
  assert.equal(shownCards.length, 1);
  assert.equal(Boolean(shownCards[0].payload.problem), false, 'Valid mention card is not a problem');
  assert.ok(String(shownCards[0].payload.title).includes('Nadia'), 'Valid mention card shows connected reference title');

  // 2. Disconnected/missing mention (@image9)
  hooks.onHover({ name: 'image9', text: '@image9' }, rect);
  assert.equal(shownCards.length, 2);
  assert.equal(shownCards[1].payload.problem, true, 'Missing mention card is a problem');
  assert.match(shownCards[1].payload.title, /isn.?t connected|not connected/i, 'Missing mention reports not connected');

  // 3. Connected + muted mention (@image17 muted)
  editor.setReferencesEnabled(['image17'], false);
  hooks.onHover({ name: 'image17', text: '@image17' }, rect);
  assert.equal(shownCards.length, 3);
  assert.equal(shownCards[2].payload.problem, true, 'Muted mention card is a problem');
  assert.equal(shownCards[2].payload.title, '@image17 is muted for renders');

  // 4. Disconnected + muted mention (@image9 also listed in disabled_refs) -> must report disconnected, NOT muted
  editor.state.disabled_refs = [...new Set([...(editor.state.disabled_refs ?? []), 'image9'])];
  hooks.onHover({ name: 'image9', text: '@image9' }, rect);
  assert.equal(shownCards.length, 4);
  assert.equal(shownCards[3].payload.problem, true);
  assert.match(shownCards[3].payload.title, /isn.?t connected|not connected/i, 'Muted + disconnected mention reports not connected instead of muted');

  editor.destroy();
});

test('Insert @slot supports selection replacement and disables with tooltip on non-textarea Sections', () => {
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
  ta.value = 'Nadia greets stranger warmly';
  ta.focus();
  // Select "stranger" (indices 13..21)
  ta.setSelectionRange(13, 21);
  document.execCommand = () => false;

  const findImage17Btn = () => findAll(et._composerEl, (n) => String(n.dataset?.refThumbKey ?? '').includes('image17'))[0];
  findImage17Btn().click();
  et._activePopover.el.querySelector('[data-action="ref-insert"]').click();
  assert.equal(ta.value, 'Nadia greets @image17 warmly', 'Replaces selected range with @slot without double spaces');

  // Switch to Sections -> non-textarea section (camera / subjects / sound)
  et._composerSections = true;
  for (const secKey of ['subjects', 'camera', 'sound']) {
    et._composerSection = secKey;
    et._renderComposer();
    assert.equal(et._findComposerInsertTarget(), null, `${secKey} section has no prompt textarea target`);
    const refBtn = findImage17Btn();
    refBtn.click();
    const insertBtn = et._activePopover.el.querySelector('[data-action="ref-insert"]');
    assert.equal(insertBtn.disabled, true, `Insert button disabled on non-textarea section "${secKey}"`);
    assert.ok(insertBtn.title && insertBtn.title.length > 0, `Disabled insert button on "${secKey}" explains why`);
    et._closeSubPopover({ restoreFocus: true });
  }

  editor.destroy();
});

test('Keyboard Moodboard actions target non-base layers, guard draftsBlocked edit/save paths, and clamp to .h3cet-root', async () => {
  setupDomWithObserverTracking();
  const studio = new Studio();
  document.body.append(studio.root);
  const layerSpec = createEmptyPromptSpec();
  layerSpec.summary = 'Layer 2 initial summary';
  layerSpec.shots[0].action_chain.primary_action = 'Layer 2 initial action';
  const { host, editor } = makeHost({
    layers: [
      {
        id: 'layer_2',
        label: 'Overlay B',
        frames: 81,
        prompt: 'Layer 2 initial action',
        prompt_spec: layerSpec,
      },
    ],
  });
  studio.host = host;
  studio.borrow();
  studio.setTimelineExpanded(true);

  const et = editor.expandedTimeline;
  et.openClipComposer(0, 'layer_2');
  assert.equal(editor.picked, 'layer_2', 'Opening composer on a non-base layer syncs editor.picked');

  // Simulate editor.picked drifting back to base clip, then keyboard focusin (no pointerdown) on Moodboard bar
  editor.picked = null;
  const presetsRoot = et._composerPresetsBar.root;
  presetsRoot.dispatchEvent({ type: 'focusin', target: presetsRoot, bubbles: true });
  assert.equal(editor.picked, 'layer_2', 'Keyboard focusin re-syncs editor target to the open non-base layer');

  const basePromptBefore = editor.state.boxes[0].prompt;
  const layerPromptBefore = editor.state.boxes[0].layers[0].prompt;
  et._composerEl.querySelector('.h3pf-presets-trigger').click();
  const popover = et._composerEl.querySelector('.h3pf-presets-popover');
  const applyBtns = findAll(popover, (n) => n.tagName === 'BUTTON' && n.textContent === 'Apply');
  assert.ok(applyBtns.length > 0);
  applyBtns[0].click();

  assert.equal(editor.state.boxes[0].prompt, basePromptBefore, 'Base clip prompt remains untouched');
  assert.notEqual(editor.state.boxes[0].layers[0].prompt, layerPromptBefore, 'Preset applies to the open non-base layer');

  // Test containing-block clamping near top of .h3cet-root when placing above
  const bar = et._composerPresetsBar;
  const etRoot = et.root;
  etRoot.getBoundingClientRect = () => ({ left: 40, top: 80, right: 1040, bottom: 580, width: 1000, height: 500 });
  bar.els.root.getBoundingClientRect = () => ({ left: 60, top: 440, right: 420, bottom: 472, width: 360, height: 32 });
  bar.els.popover.getBoundingClientRect = () => ({ left: 40, top: 80, right: 400, bottom: 380, width: 360, height: 300 });
  bar.open('browse');
  bar.reposition();
  const topPx = parseInt(bar.els.popover.style.top, 10);
  assert.ok(topPx >= 8, `Popover top (${topPx}px) stays within .h3cet-root top margin without clipping`);
  bar.close({ restoreFocus: false });

  // Test draftsBlocked guards on editBtn, editPreset(), open('save'|'edit'), and savePreset()
  const customPreset = {
    id: 'user_mb_1',
    title: 'Custom Look',
    category: 'look',
    description: 'User moodboard',
    builtin: false,
    fields: { style: '35mm film grain' },
  };
  bar._presets = [customPreset, ...bar._presets];
  editor.promptDraftsReady = () => false;
  bar.open('browse');
  const editBtn = findAll(bar.els.popover, (n) => n.tagName === 'BUTTON' && n.textContent === 'Edit')[0];
  assert.ok(editBtn, 'Custom preset Edit button renders');
  assert.equal(editBtn.disabled, true, 'Edit button is disabled when draftsBlocked is true');
  bar.close({ restoreFocus: false });

  bar.editPreset(customPreset);
  assert.equal(bar._open, false, 'editPreset() is blocked when draftsBlocked is true');
  bar.open('save');
  assert.equal(bar._open, false, 'open("save") is blocked when draftsBlocked is true');
  bar.open('edit', { preset: customPreset });
  assert.equal(bar._open, false, 'open("edit") is blocked when draftsBlocked is true');
  assert.equal(await bar.savePreset(), false, 'savePreset() returns false when draftsBlocked is true');

  editor.destroy();
});

test('closePopover() follows Escape hierarchy: sub-popover -> presets popover -> floating composer', () => {
  setupDomWithObserverTracking();
  const studio = new Studio();
  document.body.append(studio.root);
  const { host, editor } = makeHost();
  studio.host = host;
  studio.borrow();
  studio.setTimelineExpanded(true);

  const et = editor.expandedTimeline;
  et.openClipComposer(0);

  // Open presets popover AND a ref sub-popover
  et._composerEl.querySelector('.h3pf-presets-trigger').click();
  assert.equal(et._composerPresetsBar._open, true, 'Presets popover is open');
  const refBtn = findAll(et._composerEl, (n) => String(n.dataset?.refThumbKey ?? '').includes('image17'))[0];
  refBtn.click();
  assert.ok(et._activePopover, 'Sub-popover is open');

  // 1st Escape: closes sub-popover only
  assert.equal(et.closePopover(), true);
  assert.equal(et._activePopover, null, '1st Escape closes sub-popover');
  assert.equal(et._composerPresetsBar._open, true, 'Presets popover stays open after 1st Escape');
  assert.ok(et._composerEl, 'Floating composer stays open after 1st Escape');

  // 2nd Escape: closes presets popover only
  assert.equal(et.closePopover(), true);
  assert.equal(et._composerPresetsBar._open, false, '2nd Escape closes presets popover');
  assert.ok(et._composerEl, 'Floating composer stays open after 2nd Escape');

  // 3rd Escape: closes floating composer
  assert.equal(et.closePopover(), true);
  assert.equal(et._composerEl, null, '3rd Escape closes floating composer');

  // 4th Escape: nothing left to close -> returns false
  assert.equal(et.closePopover(), false, 'Returns false when nothing is open');

  editor.destroy();
});
