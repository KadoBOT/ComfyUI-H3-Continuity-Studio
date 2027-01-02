import test from 'node:test';
import assert from 'node:assert/strict';
import {findAll, installDom} from './fake_dom.mjs';
import {icon, iconButton, setIconLabel} from '../../web/h3c_icons.mjs';
import {Studio} from '../../web/h3c_studio.mjs';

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
  proto.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100});
  proto.getClientRects ??= () => [proto.getBoundingClientRect()];
  proto.setCustomValidity ??= () => {};
  proto.checkValidity ??= () => true;
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', {get: () => ({valid: true})});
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
  proto.querySelectorAll ??= function querySelectorAll(selector) {
    const parts = selector.split(',').map((p) => p.trim()).filter(Boolean);
    return findAll(this, (node) => node !== this && parts.some((p) => node.matches?.(p)));
  };
  proto.querySelector ??= function querySelector(selector) { return this.querySelectorAll(selector)[0] ?? null; };
  proto.scrollIntoView ??= () => {};
  proto.insertBefore ??= function insertBefore(node, ref) {
    if (!node) return node;
    node.remove?.();
    const idx = ref ? this.childNodes.indexOf(ref) : -1;
    if (idx >= 0) this.childNodes.splice(idx, 0, node);
    else this.childNodes.push(node);
    node.parentNode = this;
    return node;
  };
  if (!('nextSibling' in proto)) {
    Object.defineProperty(proto, 'nextSibling', {
      configurable: true,
      get() {
        const siblings = this.parentNode?.childNodes;
        if (!siblings) return null;
        const idx = siblings.indexOf(this);
        return idx >= 0 && idx + 1 < siblings.length ? siblings[idx + 1] : null;
      },
    });
  }
  proto.setSelectionRange ??= () => {};
  proto.setRangeText ??= function setRangeText(text) { this.value = (this.value ?? '') + text; };
  const origClick = proto.click;
  proto.click = function click() {
    if (!this.disabled) this.dispatchEvent({type: 'click', bubbles: true, button: 0, target: this, currentTarget: this, preventDefault() {}, stopPropagation() {}});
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
  document.addEventListener ??= () => {};
  document.removeEventListener ??= () => {};
  document.execCommand ??= () => false;
  globalThis.window = globalThis;
  globalThis.addEventListener ??= () => {};
  globalThis.removeEventListener ??= () => {};
  globalThis.innerWidth = 1440;
  globalThis.innerHeight = 900;
  globalThis.matchMedia = () => ({matches: false, addEventListener() {}, removeEventListener() {}});
  globalThis.MutationObserver = class { observe() {} disconnect() {} };
  globalThis.localStorage = {getItem: () => null, setItem() {}};
  globalThis.CustomEvent ??= class CustomEvent {
    constructor(type, init = {}) {
      this.type = type;
      this.bubbles = Boolean(init.bubbles);
      this.detail = init.detail;
    }
    preventDefault() {}
    stopPropagation() {}
  };
  globalThis.getComputedStyle = () => ({getPropertyValue: () => '', paddingLeft: '0px', paddingRight: '0px'});
}

test('dynamic action counts update accessible names without destroying the icon', () => {
  installDom();
  const button = iconButton('all', 'Render remaining', () => {});
  const svg = button.children[0];
  setIconLabel(button, 'Render 12 remaining');
  assert.equal(button.getAttribute('aria-label'), 'Render 12 remaining');
  assert.equal(button.title, 'Render 12 remaining');
  assert.equal(button.textContent, 'Render 12 remaining');
  assert.equal(button.children[0], svg);
  setIconLabel(button, 'All rendered');
  assert.equal(button.getAttribute('aria-label'), 'All rendered');
  assert.equal(button.children[0], svg);
});

test('test_mobile_more_page_buttons_have_icons_labels_and_round_trip_to_desktop', () => {
  setupStudioDom();
  const studio = new Studio();
  document.body.append(studio.root);

  // Desktop initial state: projectActions lives in studio.bar with original .h3ci-sr spans.
  assert.equal(studio.projectActions.parentNode, studio.bar);
  const actionButtons = findAll(studio.projectActions, (n) => n.tagName === 'BUTTON');
  assert.equal(actionButtons.length, 7, 'Expected 7 project action buttons');
  const originalSrSpans = actionButtons.map((btn) => findAll(btn, (n) => n.classList?.contains('h3ci-sr'))[0]);
  assert.ok(originalSrSpans.every(Boolean), 'Every projectActions button starts with a .h3ci-sr span');

  // Workspace buttons in .h3cx-mobile-more: Story, Cast, References, Storyboard, Media Pool, Generation History each have <svg> icon + .h3ci-caption label.
  const workspaceButtons = findAll(studio.mobileMore, (n) => n.tagName === 'BUTTON');
  assert.deepEqual(
    workspaceButtons.map((btn) => btn.textContent),
    ['Story', 'Cast', 'References', 'Storyboard', 'Media Pool', 'Generation History'],
  );
  for (const btn of workspaceButtons) {
    const svg = findAll(btn, (n) => n.tagName === 'SVG')[0];
    const caption = findAll(btn, (n) => n.classList?.contains('h3ci-caption'))[0];
    assert.ok(svg, `Expected <svg> icon inside mobile More button "${btn.textContent}"`);
    assert.ok(caption, `Expected .h3ci-caption inside mobile More button "${btn.textContent}"`);
    assert.equal(caption.textContent, btn.textContent);
    assert.equal(btn.classList.contains('h3ci-button'), true);
  }

  // Switch to mobile -> projectActions moves into .h3cx-mobile-more without mutating .h3ci-sr DOM.
  studio.mobileMedia.matches = true;
  studio.renderMobile();
  assert.equal(studio.projectActions.parentNode, studio.mobileMore);
  assert.equal(studio.mobileMore.contains(studio.projectActions), true);
  const allMoreButtons = findAll(studio.mobileMore, (n) => n.tagName === 'BUTTON');
  assert.equal(allMoreButtons.length, 13, 'Mobile More holds 6 Studio tools + 7 project action buttons');

  // Verify injected Studio CSS reveals .h3ci-sr and unifies .h3cx-project-actions .h3ct-button rows.
  const css = document.getElementById('h3cx-style')?.textContent ?? '';
  assert.match(css, /\.h3cx-mobile-more\s+\.h3ci-sr\s*\{[^}]*position:\s*static/i);
  assert.match(css, /\.h3cx-mobile-more\s+\.h3ci-sr\s*\{[^}]*clip-path:\s*none/i);
  assert.match(css, /\.h3cx-mobile-more\s+\.h3cx-project-actions\s+\.h3ct-button\b/);
  assert.match(css, /\.h3cx-mobile-more\s+\.h3ct-button\s+svg\s*\{[^}]*width:\s*18px/i);
  assert.match(css, /\.h3cx-mobile-more\s+\.h3cx-project-actions\s*\{[^}]*border-top:/i);

  // Switch back to desktop -> projectActions returns to studio.bar with original .h3ci-sr spans intact.
  studio.mobileMedia.matches = false;
  studio.renderMobile();
  assert.equal(studio.projectActions.parentNode, studio.bar);
  actionButtons.forEach((btn, idx) => {
    const sr = findAll(btn, (n) => n.classList?.contains('h3ci-sr'))[0];
    assert.equal(sr, originalSrSpans[idx], 'Desktop round-trip keeps original .h3ci-sr span node intact');
  });
});

test('test_mobile_css_exempts_bridge_mark_and_marker_with_touch_hit_targets', () => {
  setupStudioDom();
  new Studio();
  const css = document.getElementById('h3cx-style')?.textContent ?? '';

  // Blanket mobile button rules must wrap :not(...) in zero-specificity :where(...) so .h3cx-mobile-nav keeps 2px horizontal padding.
  assert.match(
    css,
    /\.h3cx-studio\s+button:where\(:not\(\.h3ct-bridge-mark\):not\(\.h3ct-marker\)\)[^{]*\{\s*min-height:\s*44px/,
  );
  assert.match(
    css,
    /\.h3cx-studio\s+button:where\(:not\(\.h3ct-bridge-mark\):not\(\.h3ct-marker\)\)[^{]*\{\s*padding:\s*8px 10px/,
  );
  assert.doesNotMatch(
    css,
    /\.h3cx-studio\s+button:not\(\.h3ct-bridge-mark\)/,
    'Mobile blanket button exemption must use :where(...) so specificity stays (0,1,1) and does not override .h3cx-mobile-nav padding',
  );
  assert.doesNotMatch(
    css,
    /\.h3cx-studio\s+button\s*,\s*\.h3cx-studio\s+(?:select|summary)[^{]*\{\s*(?:min-height:\s*44px|padding:\s*8px 10px)/,
    'Mobile media query must not retain unexempted .h3cx-studio button blanket rule',
  );

  // Coarse/mobile touch hit-target rules keep visual diamonds crisp and expand pseudo-element hit areas.
  assert.match(css, /@media\s+[^{]*\(pointer:\s*coarse\)[^{]*\{[\s\S]*?\.h3ct-bridge-mark\s*\{[^}]*width:\s*14px[^}]*height:\s*14px[^}]*padding:\s*0/i);
  assert.match(css, /\.h3ct-bridge-mark::after\s*\{[^}]*content:\s*["']["'][^}]*position:\s*absolute[^}]*inset:\s*-15px/i);
  assert.match(css, /\.h3ct-marker\s*\{[^}]*width:\s*var\(--h3c-target-min,\s*24px\)[^}]*height:\s*var\(--h3c-target-min,\s*24px\)[^}]*padding:\s*0/i);
  assert.match(css, /\.h3ct-marker::before\s*\{[^}]*content:\s*["']["'][^}]*position:\s*absolute[^}]*inset:\s*-10px/i);
});

test('viewer bar groups Full/Clip switcher into segmented track and iconizes Open/Download/Pin controls with clean borrow restore', () => {
  setupStudioDom();
  const studio = new Studio();
  document.body.append(studio.root);

  // 1. Full video / Clip take buttons live inside recessed segmented track (.h3cx-switch-track).
  assert.equal(studio.viewTrack.className, 'h3cx-switch-track');
  assert.equal(studio.viewTrack.getAttribute('role'), 'group');
  assert.equal(studio.viewTrack.getAttribute('aria-label'), 'Viewer source');
  assert.deepEqual(studio.viewTrack.children, [studio.fullButton, studio.takeButton]);

  // 2. Take bar Open / Download links and Pin button are ghost icon controls preserving textContent, aria-label, and tooltips.
  const takeControls = [
    {node: studio.takeOpen, tag: 'A', label: 'Open in new tab', title: 'Open this take in a new tab'},
    {node: studio.takeDownload, tag: 'A', label: 'Download', title: 'Download this take'},
    {node: studio.pinButton, tag: 'BUTTON', label: 'Pin moment for…', title: 'Remember the paused moment of this take for a character or place'},
  ];
  for (const {node, tag, label, title} of takeControls) {
    assert.equal(node.tagName, tag);
    assert.equal(node.classList.contains('h3ci-button'), true);
    assert.equal(node.textContent, label);
    assert.equal(node.getAttribute('aria-label'), label);
    assert.equal(node.title, title);
    assert.equal(findAll(node, (n) => n.tagName === 'SVG').length, 1);
    assert.equal(findAll(node, (n) => n.classList?.contains('h3ci-sr'))[0]?.textContent, label);
  }
  assert.equal(studio.pinButton.getAttribute('aria-expanded'), 'false');

  // 3. Borrowed full-video Open / Download links are iconized inside Studio and restored cleanly on giveBack.
  const fullOpen = document.createElement('a');
  fullOpen.className = 'h3ct-link';
  fullOpen.textContent = 'Open in new tab';
  fullOpen.title = 'Open the full video in a new tab';
  const fullDl = document.createElement('a');
  fullDl.className = 'h3ct-link';
  fullDl.textContent = 'Download';
  fullDl.title = 'Download the full video';
  studio._borrowLinkIcon(fullOpen, 'promote', 'Open in new tab');
  studio._borrowLinkIcon(fullDl, 'download', 'Download');
  assert.equal(fullOpen.classList.contains('h3ci-button'), true);
  assert.equal(fullOpen.textContent, 'Open in new tab');
  assert.equal(fullOpen.title, 'Open the full video in a new tab');
  assert.equal(findAll(fullOpen, (n) => n.tagName === 'SVG').length, 1);
  assert.equal(fullDl.classList.contains('h3ci-button'), true);
  assert.equal(fullDl.textContent, 'Download');
  assert.equal(fullDl.title, 'Download the full video');
  assert.equal(findAll(fullDl, (n) => n.tagName === 'SVG').length, 1);

  studio._restoreLinkIcons();
  assert.equal(fullOpen.classList.contains('h3ci-button'), false);
  assert.equal(fullOpen.textContent, 'Open in new tab');
  assert.equal(findAll(fullOpen, (n) => n.tagName === 'SVG').length, 0);
  assert.equal(fullDl.classList.contains('h3ci-button'), false);
  assert.equal(fullDl.textContent, 'Download');
  assert.equal(findAll(fullDl, (n) => n.tagName === 'SVG').length, 0);

  // 4. CSS defines segmented track (active button preserves pressed fill on hover), right-aligned .h3cx-links, and clean link styling with no underline.
  const css = document.getElementById('h3cx-style')?.textContent ?? '';
  assert.match(css, /\.h3cx-switch-track\s*\{[^}]*border-radius:\s*7px/i);
  assert.match(css, /\.h3cx-switch-track\s+\.h3ct-button:not\(\[aria-pressed="true"\]\):hover:not\(:disabled\)/);
  assert.match(css, /\.h3cx-switch-track\s+\.h3ct-button\[aria-pressed="true"\]:hover:not\(:disabled\)/);
  assert.match(css, /\.h3cx-links\s*\{[^}]*margin-left:\s*auto/i);
  assert.match(css, /\.h3cx-studio\s+a\.h3ci-button[^{]*\{[^}]*text-decoration:\s*none/i);

  // 5. Escape closes an open Cast popover before closing Studio, and yields when an open image lightbox exists.
  let closedStudio = 0;
  let closedPopover = null;
  studio.close = () => { closedStudio += 1; };
  studio.host = {
    editor: {
      cast: {
        activePopover: {popover: document.createElement('div')},
        closePopover(opts) { closedPopover = opts; this.activePopover = null; },
      },
    },
  };
  const esc = () => ({key: 'Escape', target: studio.root, preventDefault() {}, stopPropagation() {}});
  studio.key(esc());
  assert.deepEqual(closedPopover, {restoreFocus: true});
  assert.equal(closedStudio, 0);

  const prevQS = document.querySelector;
  document.querySelector = (sel) => sel === 'dialog.h3cr-lightbox[open]' ? document.createElement('dialog') : null;
  try {
    studio.key(esc());
    assert.equal(closedStudio, 0, 'Escape must not close Studio while an image lightbox is open');
  } finally {
    document.querySelector = prevQS;
  }
});

test('multi-track clips render readability scrim class, compact duration/status pill, and hover trim-handle CSS', async () => {
  setupStudioDom();
  const {TrackEditor} = await import('../../web/h3c_track_editor.mjs');
  const laneEl = document.createElement('div');
  const editor = {
    laneEl,
    readOnly: [],
    selected: 0,
    selectedIds: new Set(['c1']),
    stale: false,
    state: {
      version: 1,
      requires: ['independent-tracks-1'],
      tracks: [{id: 'v1', type: 'video', name: 'Video 1'}],
      boxes: [
        {id: 'c1', track: 'v1', start: 0, frames: 72, cut: true, prompt: 'Bright desert horizon.'},
        {id: 'c2', track: 'v1', start: 72, frames: 48, cut: false, prompt: 'Unrendered clip.'},
      ],
    },
    host: {context: () => 24, connected: () => ({images: [], audios: []}), viewUrl: (f) => `/view/${f.filename}`},
    connectedSets: () => ({images: new Set(), audios: new Set(), videos: new Set(), video_audios: new Set()}),
    describe: () => ({problems: [], warnings: [], mode: 'T2VA'}),
    statusOf: (box) => box.id === 'c1'
      ? {status: 'done', thumb: {filename: 'c1.jpg'}, takes: 3}
      : {status: 'pending'},
    isClipRendered: (index) => index === 0,
    selectClip() {},
  };
  const te = new TrackEditor(editor);
  te.expanded = true;
  te.render(120);

  const clips = findAll(te.rows, (n) => n.classList?.contains('h3ct-track-clip') && n.parentNode?.parentNode?.dataset?.track === 'v1');
  assert.equal(clips.length, 2);
  assert.equal(clips[0].classList.contains('has-thumb'), true);
  assert.equal(clips[1].classList.contains('has-thumb'), false);

  const title0 = findAll(clips[0], (n) => n.classList?.contains('h3ct-clip-title'))[0];
  const meta0 = findAll(clips[0], (n) => n.classList?.contains('h3ct-clip-meta'))[0];
  assert.equal(title0?.textContent, '#1');
  assert.match(meta0?.textContent ?? '', /3\.0s · 3t ✓/);
  assert.equal(meta0?.classList.contains('is-done'), true);

  const handles = findAll(clips[0], (n) => n.classList?.contains('h3ct-handle'));
  assert.equal(handles.length, 2);

  const css = document.getElementById('h3ct-track-editor-style')?.textContent ?? '';
  assert.match(css, /\.h3ct-track-clip\.has-thumb::before\s*\{[^}]*linear-gradient\(90deg/i);
  assert.match(css, /\.h3ct-track-clip\s+\.h3ct-handle::after\s*\{[^}]*opacity:\s*0/i);
  assert.match(css, /\.h3ct-track-clip:hover\s+\.h3ct-handle::after/);
  assert.match(css, /\.h3ct-track-clip\s+\.h3ct-handle\.left:hover\s*\{[^}]*border-left-color:\s*#9dbef1/i);
});

test('Inspector and References sidebars are toggleable at desktop/tablet with distinct icons, explicit close buttons, and passive clip-tap restraint', () => {
  setupStudioDom();
  const studio = new Studio();
  document.body.append(studio.root);

  // Distinct panel icons exist and do not fall back to `more`
  const morePath = icon('more').firstChild.getAttribute('d');
  const leftPath = icon('panelLeft').firstChild.getAttribute('d');
  const rightPath = icon('panelRight').firstChild.getAttribute('d');
  const bottomPath = icon('panelBottom').firstChild.getAttribute('d');
  assert.notEqual(leftPath, morePath);
  assert.notEqual(rightPath, morePath);
  assert.notEqual(bottomPath, morePath);
  assert.equal(new Set([leftPath, rightPath, bottomPath]).size, 3);

  // Inspector toggle uses panelRight (not settings) and lives in .h3cx-pane-toggles
  assert.equal(studio.inspectorToggle.children[0].firstChild.getAttribute('d'), rightPath);
  assert.ok(studio.paneToggles?.contains(studio.libraryToggle));
  assert.ok(studio.paneToggles?.contains(studio.timelineToggle));
  assert.ok(studio.paneToggles?.contains(studio.inspectorToggle));

  // CSS enables desktop inspector toggle and supports all 4 CSS Grid visibility combinations
  const css = document.getElementById('h3cx-style')?.textContent ?? '';
  assert.doesNotMatch(css, /\.h3cx-inspector-toggle,\s*\.h3cx-studio \.h3cx-bar \.h3cx-inspector-toggle\s*\{\s*display:\s*none;\s*\}/);
  assert.match(css, /\.h3cx-inspector-hidden\s+\.h3cx-main\s*\{[^}]*grid-template-columns:\s*var\(--h3cx-lib\)\s+minmax\(0,\s*1fr\)/);
  assert.match(css, /\.h3cx-references-hidden\.h3cx-inspector-hidden\s+\.h3cx-main\s*\{[^}]*grid-template-columns:\s*minmax\(0,\s*1fr\)/);
  assert.match(css, /\.h3cx-inspector-hidden\s+\.h3cx-split-insp\s*\{[^}]*display:\s*none/);

  // Explicit close buttons in both sidebar headers
  assert.ok(studio.inspectorHead?.contains(studio.inspectorTitle));
  assert.ok(studio.inspectorHead?.contains(studio.inspectorCloseBtn));
  assert.ok(studio.libraryHead?.contains(studio.libraryCloseBtn));

  // Desktop: toggle inspector off via close button, then references off, then restore
  assert.equal(studio.inspectorVisible, true);
  studio.inspectorCloseBtn.click();
  assert.equal(studio.inspectorVisible, false);
  assert.equal(studio.root.classList.contains('h3cx-inspector-hidden'), true);
  assert.equal(studio.inspector.hidden, true);
  assert.equal(studio.inspectorToggle.getAttribute('aria-expanded'), 'false');

  // Passive clip inspect does NOT pop closed inspector back open
  studio.inspect({kind: 'clip', box: 'b1'});
  assert.equal(studio.inspectorVisible, false, 'Passive clip inspect must not reopen a closed inspector');

  // Explicit reveal or non-clip inspect opens inspector
  studio.inspect({kind: 'clip', box: 'b1', reveal: true});
  assert.equal(studio.inspectorVisible, true);
  studio.inspectorCloseBtn.click();
  studio.inspect({kind: 'audio', slot: 'audio1'});
  assert.equal(studio.inspectorVisible, true);

  // References starts collapsed when zero references are connected; toggle opens it and close button hides it
  assert.equal(studio.referencesVisible, false);
  studio.libraryToggle.click();
  assert.equal(studio.referencesVisible, true);
  studio.libraryCloseBtn.click();
  assert.equal(studio.referencesVisible, false);
  assert.equal(studio.root.classList.contains('h3cx-references-hidden'), true);

  // Mobile: Inspector close button returns from clip page to viewer
  studio.mobileMedia.matches = true;
  studio.setMobilePage('clip');
  studio.inspectorCloseBtn.click();
  assert.equal(studio.mobilePage, 'viewer');
});

test('Retracted timeline minimize hides track and splitter completely, persists in layout, is mutually exclusive with expanded, and is hidden in expanded/mobile CSS', () => {
  setupStudioDom();
  const store = new Map();
  globalThis.localStorage = {
    getItem: (k) => store.get(k) ?? null,
    setItem: (k, v) => store.set(k, String(v)),
  };
  const studio = new Studio();
  document.body.append(studio.root);

  assert.ok(studio.minimizeTrackBtn, 'Retracted timeline toolbar exposes minimizeTrackBtn');
  assert.equal(studio.minimizeTrackBtn.classList.contains('h3cx-minimize-track'), true);
  assert.equal(studio.isTimelineMinimized(), false);
  assert.equal(studio.track.hidden, false);
  assert.equal(studio.splitTrack.hidden, false);

  // Minimize retracted timeline -> hides track + splitter, persists layout.minimized = true
  studio.minimizeTrackBtn.click();
  assert.equal(studio.isTimelineMinimized(), true);
  assert.equal(studio.root.classList.contains('h3cx-timeline-hidden'), true);
  assert.equal(studio.track.hidden, true);
  assert.equal(studio.splitTrack.hidden, true);
  assert.equal(studio.timelineToggle.getAttribute('aria-expanded'), 'false');
  assert.equal(JSON.parse(store.get('h3cx-layout')).minimized, true);

  // Reloading Studio from localStorage restores minimized state
  const reloaded = new Studio();
  assert.equal(reloaded.isTimelineMinimized(), true);
  assert.equal(reloaded.track.hidden, true);
  assert.equal(reloaded.splitTrack.hidden, true);

  // Top-bar timelineToggle restores retracted timeline
  reloaded.timelineToggle.click();
  assert.equal(reloaded.isTimelineMinimized(), false);
  assert.equal(reloaded.track.hidden, false);
  assert.equal(reloaded.splitTrack.hidden, false);
  assert.equal(reloaded.timelineToggle.getAttribute('aria-expanded'), 'true');

  // Mutual exclusion between minimized and expanded (and focusPage)
  studio.setTimelineExpanded(true);
  assert.equal(studio.isTimelineExpanded(), true);
  assert.equal(studio.isTimelineMinimized(), false, 'Expanding clears minimized');
  assert.equal(studio.layout.minimized, false);
  assert.equal(studio.track.hidden, false);

  studio.setTimelineMinimized(true);
  assert.equal(studio.isTimelineMinimized(), true);
  assert.equal(studio.isTimelineExpanded(), false, 'Minimizing clears expanded');
  assert.equal(studio.layout.expanded, false);

  // CSS hides .h3cx-minimize-track in Expanded mode and MOBILE_QUERY, and hides timelineToggle in Expanded & mobile
  const css = document.getElementById('h3cx-style')?.textContent ?? '';
  assert.match(css, /\.h3cx-studio\.h3cx-timeline-expanded\s+\.h3cx-minimize-track/);
  assert.match(css, /\.h3cx-studio\.h3cx-timeline-hidden\s+>\s+\.h3cx-track/);
  assert.match(css, /@media[^{]*max-width:600px[^{]*\{[\s\S]*?\.h3cx-minimize-track/);
});

test('Option A top bar merges workspace tabs into header, moves transient notices into bottom floating toasts with error/dismiss rules, and keeps mobile timeline bars single-row', async () => {
  setupStudioDom();
  const {StageTransport} = await import('../../web/h3c_transport.mjs');
  const studio = new Studio();
  document.body.append(studio.root);

  // 1. Workspace nav lives inside header.h3cx-bar (not studio.center) and duplicate expandedNav is gone
  assert.equal(studio.workspaceNav?.parentNode, studio.bar, 'nav.h3cx-library-nav mounts directly inside header.h3cx-bar');
  assert.equal(studio.center.contains(studio.workspaceNav), false);
  assert.equal(studio.expandedNav, undefined, 'Duplicate .h3cx-expanded-nav is removed');
  assert.equal(findAll(studio.root, (n) => n.classList?.contains('h3cx-expanded-nav')).length, 0);

  // 2. Transient notices live in .h3cx-toasts while blocking conflictBanner & notice stay inline in studio.root
  assert.ok(studio.toasts, 'Studio builds .h3cx-toasts overlay stack');
  assert.equal(studio.toasts.parentNode, studio.root);
  assert.equal(studio.syncNoticeBanner.parentNode, studio.toasts);
  assert.equal(studio.sizeMatchBanner.parentNode, studio.toasts);
  assert.equal(studio.activity.parentNode, studio.toasts);
  assert.equal(studio.exportStatus.parentNode, studio.toasts);
  assert.equal(studio.conflictBanner.parentNode, studio.root, 'conflictBanner remains inline');
  assert.equal(studio.notice.parentNode, studio.root, 'notice (readOnly/seamBanner) remains inline');

  // 3. Toast anchor CSS positions bottom-center desktop, bottom-42px expanded, bottom-64px mobile, bottom-left landscape, and single-row mobile toolbar/transport
  const studioCss = document.getElementById('h3cx-style')?.textContent ?? '';
  assert.match(studioCss, /\.h3cx-toasts\s*\{[^}]*position:\s*absolute[^}]*bottom:\s*14px[^}]*left:\s*50%/i);
  assert.match(studioCss, /\.h3cx-studio\.h3cx-timeline-expanded\s*>\s*\.h3cx-toasts\s*\{[^}]*bottom:\s*42px/i);
  assert.match(studioCss, /@media[^{]*max-width:600px[^{]*\{[\s\S]*?\.h3cx-toasts\s*\{[^}]*bottom:\s*64px/i);
  assert.match(studioCss, /@media[^{]*max-width:600px[^{]*\{[\s\S]*?\.h3cx-studio \.h3cx-track-toolbar\s*\{[^}]*flex-wrap:\s*nowrap[^}]*overflow-x:\s*auto/i);
  assert.match(studioCss, /@media[^{]*max-width:600px[^{]*\{[\s\S]*?\.h3cx-studio \.h3cx-track\s*>\s*\.h3ct-hint:not\(\.problem\)\s*\{\s*display:\s*none/i);
  new StageTransport();
  const transportCss = document.getElementById('h3c-transport-style')?.textContent ?? '';
  assert.match(transportCss, /@media\s*\(max-width:\s*600px\)[\s\S]*?\.h3cx-studio \.h3c-transport\s*\{[^}]*flex-wrap:\s*nowrap[^}]*overflow-x:\s*auto/i);

  // 4. Sync notice auto-dismisses after timer and cancels old timers on rapid re-trigger
  const scheduled = [];
  const cleared = new Set();
  let nextId = 1;
  const origSetTimeout = globalThis.setTimeout;
  const origClearTimeout = globalThis.clearTimeout;
  globalThis.setTimeout = (fn, ms) => {
    const id = nextId++;
    scheduled.push({id, fn, ms});
    return id;
  };
  globalThis.clearTimeout = (id) => { cleared.add(id); };
  try {
    let dismissedCount = 0;
    studio.showSyncNotice('First sync', {onDismiss: () => { dismissedCount += 1; }});
    assert.equal(studio.syncNoticeBanner.hidden, false);
    const firstTimer = scheduled.at(-1);
    assert.equal(firstTimer.ms, 6000);

    // Second sync cancels first timer
    studio.showSyncNotice('Second sync', {onDismiss: () => { dismissedCount += 10; }});
    assert.equal(cleared.has(firstTimer.id), true, 'Second showSyncNotice cancels prior timer');
    const secondTimer = scheduled.at(-1);
    secondTimer.fn();
    assert.equal(studio.syncNoticeBanner.hidden, true);
    assert.equal(dismissedCount, 10);

    // 5. Activity toast: plain completion auto-dismisses after 5000ms + shows dismiss button; actionable & error stay sticky with dismiss button; active job hides dismiss button
    studio.showActivity({text: 'Working…', onStop: () => {}});
    assert.equal(studio.activityDismissBtn.hidden, true, 'Active job hides dismiss button');
    assert.equal(studio.activity.classList.contains('is-error'), false);

    const beforePlain = scheduled.length;
    studio.showActivity({text: 'Clip 1 updated.'});
    assert.equal(studio.activityDismissBtn.hidden, false, 'Completion toast exposes dismiss button');
    assert.equal(scheduled.length, beforePlain + 1, 'Plain completion schedules auto-dismiss');
    assert.equal(scheduled.at(-1).ms, 5000);
    scheduled.at(-1).fn();
    assert.equal(studio.activity.classList.contains('h3cx-empty'), true);

    const beforeAction = scheduled.length;
    studio.showActivity({text: 'Skipped 1 clip.', actionLabel: 'Include protected', onAction: () => {}});
    assert.equal(studio.activityDismissBtn.hidden, false);
    assert.equal(scheduled.length, beforeAction, 'Actionable completion must NOT auto-dismiss');
    studio.activityDismissBtn.click();
    assert.equal(studio.activity.classList.contains('h3cx-empty'), true);

    const beforeErr = scheduled.length;
    studio.showActivity({text: 'Model returned invalid JSON', error: true});
    assert.equal(studio.activityDismissBtn.hidden, false);
    assert.equal(studio.activity.classList.contains('is-error'), true);
    assert.equal(scheduled.length, beforeErr, 'Error activity must NOT auto-dismiss');
    studio.activityDismissBtn.click();
    assert.equal(studio.activity.classList.contains('h3cx-empty'), true);
    assert.equal(studio.activity.classList.contains('is-error'), false);

    // 6. Export error toast exposes dismiss button, hides when dismissed, and reappears for a new error
    assert.ok(studio.exportDismissBtn, 'exportStatus includes dismiss button for sticky export errors');
    studio._syncExportToast({building: false, exportError: 'FFmpeg failed', message: 'FFmpeg failed'});
    assert.equal(studio.exportStatus.hidden, false);
    assert.equal(studio.exportStatus.classList.contains('is-error'), true);
    assert.equal(studio.exportDismissBtn.hidden, false);
    studio.exportDismissBtn.click();
    assert.equal(studio.exportStatus.hidden, true);
    // Same error stays dismissed on next refresh
    studio._syncExportToast({building: false, exportError: 'FFmpeg failed', message: 'FFmpeg failed'});
    assert.equal(studio.exportStatus.hidden, true);
    // New error reappears
    studio._syncExportToast({building: false, exportError: 'Disk full', message: 'Disk full'});
    assert.equal(studio.exportStatus.hidden, false);
  } finally {
    globalThis.setTimeout = origSetTimeout;
    globalThis.clearTimeout = origClearTimeout;
  }
});

test('Final review fix #1: sticky activity restores dismiss button after a live render finishes', () => {
  setupStudioDom();
  const studio = new Studio();
  document.body.append(studio.root);

  studio.showActivity({text: 'AI story failed', error: true});
  assert.equal(studio.activityDismissBtn.hidden, false);
  studio.stopButton.hidden = false;
  studio._syncActivityVisibility();
  assert.equal(studio.activityDismissBtn.hidden, true, 'live render hides dismiss button');
  studio.stopButton.hidden = true;
  studio._syncActivityVisibility();
  assert.equal(studio.activityDismissBtn.hidden, false, 'completing live render restores dismiss button on sticky toast');
  studio.hideActivity();
});

test('Final review fix #2: <=1320px shifts .h3cx-toasts bottom-left clear of right-docked .h3cx-live-pip', () => {
  setupStudioDom();
  new Studio();
  const studioCss = document.getElementById('h3cx-style')?.textContent ?? '';
  assert.match(
    studioCss,
    /@media\s*\(max-width:\s*1320px\)\s*\{[\s\S]*?\.h3cx-toasts\s*\{[^}]*left:\s*12px[^}]*transform:\s*none[^}]*calc\(100vw\s*-\s*39\dpx\)/i,
    'toasts align bottom-left clear of Live PiP at <=1320px',
  );
  const narrowIdx = studioCss.indexOf('max-width:1320px');
  const mobileToastIdx = studioCss.indexOf('.h3cx-toasts { bottom:64px');
  assert.ok(narrowIdx > 0 && mobileToastIdx > narrowIdx, '@media(max-width:1320px) precedes MOBILE_QUERY toast override');
});

test('Final review fix #3: explicit Inspector actions (insertReference, selectStoryBox, insertBridgeAtSeam) reopen closed Inspector', async () => {
  setupStudioDom();
  const {TimelineEditor} = await import('../../web/h3c_timeline_editor.mjs');
  const studio = new Studio();
  document.body.append(studio.root);

  let raw = JSON.stringify({
    version: 1,
    boxes: [
      {id: 'b1', frames: 39, exact: true, prompt: 'First', seed: 1, cut: true},
      {id: 'b2', frames: 39, exact: true, prompt: 'Second', seed: 2, cut: true},
    ],
  });
  const editor = new TimelineEditor({
    read: () => raw,
    write: (v) => { raw = v; },
    context: () => 39,
    undoStep: () => {},
    markChanged: () => {},
    changed: () => {},
    viewUrl: () => '',
    references: () => [],
    connected: () => ({images: [], audios: [], videos: [], refmods: []}),
    sequenceName: () => 'demo',
    isReadOnly: () => false,
  });
  editor.load();
  editor.trackEl.addEventListener('h3c-inspect', (e) => studio.inspect(e.detail));
  studio.host = {editor};

  studio.setInspectorVisible(false);
  assert.equal(studio.inspectorVisible, false);
  studio.insertReference('<Subject 1>');
  assert.equal(studio.inspectorVisible, true, 'insertReference reopens closed Inspector');

  studio.setInspectorVisible(false);
  assert.equal(studio.inspectorVisible, false);
  studio.selectStoryBox('b1');
  assert.equal(studio.inspectorVisible, true, 'selectStoryBox reopens closed Inspector');

  studio.setInspectorVisible(false);
  assert.equal(studio.inspectorVisible, false);
  assert.equal(editor.insertBridgeAtSeam(1, 'flf2va'), true);
  assert.equal(studio.inspectorVisible, true, 'insertBridgeAtSeam reopens closed Inspector');
  editor.flushTyping?.();
});

test('Final review fix #4: toast hover and focus hold coordinate both states and ignore internal focus moves', () => {
  setupStudioDom();
  const studio = new Studio();
  document.body.append(studio.root);

  const scheduled = [];
  const cleared = new Set();
  let nextId = 1;
  const origSetTimeout = globalThis.setTimeout;
  const origClearTimeout = globalThis.clearTimeout;
  globalThis.setTimeout = (fn, ms) => {
    const id = nextId++;
    scheduled.push({id, fn, ms});
    return id;
  };
  globalThis.clearTimeout = (id) => { cleared.add(id); };
  try {
    // Sync notice: pointerenter + focusin -> pointerleave keeps timer paused while focused
    studio.showSyncNotice('Synced 1');
    const syncFirst = scheduled.at(-1);
    studio.syncNoticeBanner.dispatchEvent({type: 'pointerenter'});
    assert.equal(cleared.has(syncFirst.id), true);
    studio.syncNoticeBanner.dispatchEvent({type: 'focusin'});
    const countBeforeLeave = scheduled.length;
    studio.syncNoticeBanner.dispatchEvent({type: 'pointerleave'});
    assert.equal(scheduled.length, countBeforeLeave, 'pointerleave must NOT restart sync timer while focus is inside toast');

    // Internal focusout (relatedTarget inside syncNoticeBanner) must NOT restart timer
    studio.syncNoticeBanner.dispatchEvent({type: 'focusout', relatedTarget: studio.syncNoticeDismissBtn});
    assert.equal(scheduled.length, countBeforeLeave, 'internal focus move must NOT restart sync timer');

    // Calling showSyncNotice while still focused must NOT schedule prematurely
    studio.showSyncNotice('Synced 2');
    assert.equal(scheduled.length, countBeforeLeave, 'showSyncNotice while focused stays paused');

    // External focusout when pointer is not hovering resumes timer
    studio.syncNoticeBanner.dispatchEvent({type: 'focusout', relatedTarget: null});
    assert.equal(scheduled.length, countBeforeLeave + 1, 'external focusout resumes sync timer once unheld');

    // Hiding while hovered clears hover hold so next showSyncNotice schedules normally
    studio.syncNoticeBanner.dispatchEvent({type: 'pointerenter'});
    studio.hideSyncNotice();
    const beforeNextSync = scheduled.length;
    studio.showSyncNotice('Synced 3');
    assert.equal(scheduled.length, beforeNextSync + 1, 'hideSyncNotice resets stale hover flag for next toast');
    studio.hideSyncNotice();

    // Activity toast: focusin + pointerenter -> external focusout keeps paused while hovered -> pointerleave resumes
    studio.showActivity({text: 'Saved.'});
    const actFirst = scheduled.at(-1);
    studio.activity.dispatchEvent({type: 'pointerenter'});
    assert.equal(cleared.has(actFirst.id), true);
    studio.activity.dispatchEvent({type: 'focusin'});
    const actBeforeFocusOut = scheduled.length;
    studio.activity.dispatchEvent({type: 'focusout', relatedTarget: null});
    assert.equal(scheduled.length, actBeforeFocusOut, 'focusout must NOT restart activity timer while pointer still hovers');
    studio.showActivity({text: 'Saved again.'});
    assert.equal(scheduled.length, actBeforeFocusOut, 'showActivity while hovered stays paused');
    studio.activity.dispatchEvent({type: 'pointerleave'});
    assert.equal(scheduled.length, actBeforeFocusOut + 1, 'pointerleave resumes activity timer once both hover and focus clear');
    studio.hideActivity();
  } finally {
    globalThis.setTimeout = origSetTimeout;
    globalThis.clearTimeout = origClearTimeout;
  }
});

test('addBox and trackEditor.addClip reveal a closed inspector while select keeps it closed', async () => {
  setupStudioDom();
  const {TimelineEditor} = await import('../../web/h3c_timeline_editor.mjs');
  let stored = JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [{id: 'a1', frames: 48, exact: true, prompt: 'First', seed: 1, cut: true}],
  });
  const host = {
    read: () => stored,
    write: (text) => { stored = text; },
    context: () => 39,
    settings: () => ({width: 512, height: 512, context_frames: 39}),
    connected: () => ({images: [], audios: [], videos: [], video_audios: []}),
    viewUrl: (f) => `/view?filename=${f?.filename ?? ''}`,
    watch: () => ({running: false}),
    runningBox: () => null,
    title: () => 'Test',
    titleOf: (id) => id,
    changed() {},
    story: () => null,
    node: {id: 1, widgets: [], inputs: []},
    hasVideo: () => true,
    sequenceName: () => 'test',
  };
  const editor = new TimelineEditor(host);
  host.editor = editor;
  document.body.append(editor.root);
  const studio = new Studio();
  studio.open(host);

  // Closing the inspector and selecting an existing clip keeps it closed
  studio.setInspectorVisible(false);
  editor.select(0);
  assert.equal(studio.inspectorVisible, false, 'plain select() must not reopen a manually closed inspector');

  // Single-track + Clip reopens the closed inspector
  editor.addBox();
  assert.equal(studio.inspectorVisible, true, 'addBox() must reopen a closed inspector');
  assert.equal(studio.inspectorTarget.kind, 'clip');
  assert.equal(studio.inspectorTarget.box, editor.box().id);

  // Multi-track + Clip also reopens a closed inspector
  editor.trackEditor.addLane('video');
  studio.setInspectorVisible(false);
  editor.addBox();
  assert.equal(studio.inspectorVisible, true, 'trackEditor.addClip() must reopen a closed inspector');
  assert.equal(studio.inspectorTarget.box, editor.box().id);

  // Adding a clip while Expanded Timeline is active keeps Expanded Timeline open
  studio.setTimelineExpanded(true);
  assert.equal(studio.isTimelineExpanded(), true);
  editor.addBox();
  assert.equal(studio.isTimelineExpanded(), true, '+ Clip in Expanded Timeline must not exit Expanded Timeline');

  editor.destroy();
});

test('Escape clears multi-selection before exiting Expanded Timeline or closing Studio, while preserving popover/field precedence and shortcut docs', async () => {
  setupStudioDom();
  const {TimelineEditor} = await import('../../web/h3c_timeline_editor.mjs');
  const {STUDIO_SHORTCUTS} = await import('../../web/h3c_studio.mjs');

  let stored = JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [
      {id: 'b1', frames: 73, cut: true, prompt: 'Clip 1', seed: 1},
      {id: 'b2', frames: 68, cut: false, prompt: 'Clip 2', seed: 2},
      {id: 'b3', frames: 68, cut: false, prompt: 'Clip 3', seed: 3},
    ],
  });
  const host = {
    read: () => stored,
    write: (text) => { stored = text; },
    context: () => 39,
    settings: () => ({width: 512, height: 512, context_frames: 39}),
    connected: () => ({images: [], audios: [], videos: [], video_audios: []}),
    viewUrl: (f) => `/view?filename=${f?.filename ?? ''}`,
    watch: () => ({running: false}),
    runningBox: () => null,
    title: () => 'Test',
    titleOf: (id) => id,
    changed() {},
    story: () => null,
    node: {id: 1, widgets: [], inputs: []},
    hasVideo: () => true,
    sequenceName: () => 'test',
  };
  const editor = new TimelineEditor(host);
  host.editor = editor;
  document.body.append(editor.root);
  const studio = new Studio();
  studio.open(host);

  let closeCount = 0;
  const origClose = studio.close.bind(studio);
  studio.close = () => { closeCount += 1; };
  const esc = (target = studio.root) => ({key: 'Escape', target, preventDefault() {}, stopPropagation() {}});

  // 1. Compact view: Escape with 2+ clips selected clears selection and keeps Studio open; next Escape closes Studio
  editor.setSelectedIds(['b1', 'b2', 'b3']);
  assert.equal(editor.selectedIds.size, 3);
  studio.key(esc());
  assert.equal(editor.selectedIds.size, 1);
  assert.equal(closeCount, 0);

  studio.key(esc());
  assert.equal(closeCount, 1);

  // 2. Expanded Timeline: Escape clears multi-selection first, second Escape exits Expanded Timeline, third closes Studio
  studio.setTimelineExpanded(true);
  editor.setSelectedIds(['b1', 'b2']);
  assert.equal(studio.isTimelineExpanded(), true);
  assert.equal(editor.selectedIds.size, 2);

  studio.key(esc());
  assert.equal(editor.selectedIds.size, 1);
  assert.equal(studio.isTimelineExpanded(), true);
  assert.equal(closeCount, 1);

  studio.key(esc());
  assert.equal(studio.isTimelineExpanded(), false);
  assert.equal(closeCount, 1);

  studio.key(esc());
  assert.equal(closeCount, 2);

  // 2b. Expanded Timeline calm-deselected: Escape exits Expanded Timeline directly without clearing hidden multi-selection
  studio.setTimelineExpanded(true);
  editor.setSelectedIds(['b1', 'b2']);
  editor.expandedTimeline._calmDeselected = true;
  studio.key(esc());
  assert.equal(studio.isTimelineExpanded(), false, 'Escape exits Expanded Timeline when calm-deselected');
  assert.equal(editor.selectedIds.size, 2, 'Hidden multi-selection is not silently cleared while calm-deselected');
  editor.expandedTimeline._calmDeselected = false;

  // 3. Precedence: focused input blurs before clearing multi-selection
  editor.setSelectedIds(['b1', 'b2']);
  const input = document.createElement('input');
  let blurred = false;
  input.blur = () => { blurred = true; };
  studio.key(esc(input));
  assert.equal(blurred, true);
  assert.equal(editor.selectedIds.size, 2, 'Escape inside focused input blurs field without clearing multi-selection');

  // 4. STUDIO_SHORTCUTS includes Ctrl/Cmd+Shift+C, Ctrl/Cmd+Shift+V under Editing and Marking, and updated Esc copy
  const editingGroup = STUDIO_SHORTCUTS.find((g) => g.category === 'Editing and Marking');
  assert.ok(editingGroup);
  assert.ok(
    editingGroup.items.some((item) => item.keys.join('+') === 'Ctrl/Cmd+Shift+C' && /copy attributes/i.test(item.description)),
    'Editing and Marking includes Ctrl/Cmd+Shift+C for Copy Attributes',
  );
  assert.ok(
    editingGroup.items.some((item) => item.keys.join('+') === 'Ctrl/Cmd+Shift+V' && /paste attributes/i.test(item.description)),
    'Editing and Marking includes Ctrl/Cmd+Shift+V for Paste Attributes',
  );
  const workspaceGroup = STUDIO_SHORTCUTS.find((g) => g.category === 'History and Workspace');
  const escItem = workspaceGroup?.items.find((item) => item.keys.includes('Esc'));
  assert.match(escItem?.description ?? '', /clear multi-selection/i);

  // Rendered shortcuts dialog reflects the updated entries
  assert.match(studio.shortcutsDialog.textContent, /Copy attributes/i);
  assert.match(studio.shortcutsDialog.textContent, /Paste attributes/i);
  assert.match(studio.shortcutsDialog.textContent, /clear multi-selection/i);

  // 5. Studio.close() dismisses both undoToast and statusToast
  studio.close = origClose;
  studio.historyDialog.close ??= () => {};
  studio.giveBack = () => {};
  host.history ??= { endGroup() {} };
  studio.showUndoToast('Pasted attributes onto 2 clips.');
  studio.showStatusToast('Skipped 1 imported clip.', {error: true});
  assert.equal(studio.undoToast.hidden, false);
  assert.equal(studio.statusToast.hidden, false);
  studio.close();
  assert.equal(studio.undoToast.hidden, true, 'Studio.close() dismisses undoToast');
  assert.equal(studio.statusToast.hidden, true, 'Studio.close() dismisses statusToast');

  editor.destroy();
});

test('Studio renames left sidebar to Slots, unifies Prepare/Pictures/RefMods in References tab, and links Cast and Slots cleanly', async () => {
  setupStudioDom();
  const studio = new Studio();
  document.body.append(studio.root);

  // 1. Desktop header has only ONE control labeled References (#h3cx-tab-assets) and labels the left sidebar toggle Slots
  const headerButtons = findAll(studio.bar, (n) => n.tagName === 'BUTTON');
  const refsHeaderButtons = headerButtons.filter((btn) => /\bReferences\b/i.test(btn.textContent ?? '') || /\bReferences\b/i.test(btn.getAttribute('aria-label') ?? ''));
  assert.deepEqual(refsHeaderButtons.map((b) => b.id), ['h3cx-tab-assets'], 'Desktop header must contain exactly one References control');
  assert.match(studio.libraryToggle.getAttribute('aria-label') ?? '', /Slots/i);
  assert.doesNotMatch(studio.libraryToggle.getAttribute('aria-label') ?? '', /References/i);

  // 2. Left sidebar is labeled Slots with Manage References bridge
  assert.equal(studio.library.id, 'h3cx-references', 'Preserve #h3cx-references DOM ID');
  assert.equal(studio.library.getAttribute('aria-label'), 'Slots');
  const sidebarTitle = findAll(studio.libraryHead, (n) => n.tagName === 'H2')[0];
  assert.equal(sidebarTitle?.textContent, 'Slots');
  assert.match(studio.libraryCloseBtn.getAttribute('aria-label') ?? '', /Close Slots/i);
  assert.equal(studio.libraryManageRefsBtn?.textContent, 'Manage References');

  // 3. Mobile navigation labels left sidebar Slots and More menu entry References (zero duplicates)
  const mobileNavLabels = findAll(studio.mobileNav, (n) => n.tagName === 'BUTTON').map((b) => b.textContent);
  assert.deepEqual(mobileNavLabels, ['Viewer', 'Clip', 'Slots', 'Timeline', 'More']);
  const mobileMoreWorkspaceLabels = findAll(studio.mobileMore, (n) => n.tagName === 'BUTTON').map((b) => b.textContent);
  assert.deepEqual(mobileMoreWorkspaceLabels, ['Story', 'Cast', 'References', 'Storyboard', 'Media Pool', 'Generation History']);

  // 4. References sub-tab bar has Prepare, Pictures, Cached references with ARIA tablist/tabpanel semantics and keyboard nav
  assert.equal(studio.referencesTabs.getAttribute('role'), 'tablist');
  const tabKeys = ['prepare', 'pictures', 'refmods'];
  const expectedLabels = ['Prepare', 'Pictures', 'Cached references'];
  assert.deepEqual(
    tabKeys.map((k) => studio.referencesTabButtons[k].textContent),
    expectedLabels,
  );
  for (const key of tabKeys) {
    const tab = studio.referencesTabButtons[key];
    const pane = studio.referencesPanes[key];
    assert.equal(tab.getAttribute('role'), 'tab');
    assert.equal(tab.getAttribute('aria-controls'), pane.id);
    assert.equal(pane.getAttribute('role'), 'tabpanel');
    assert.equal(pane.getAttribute('aria-labelledby'), tab.id);
  }
  assert.equal(studio.referencesTab, 'prepare');
  assert.equal(studio.referencesTabButtons.prepare.getAttribute('aria-selected'), 'true');
  assert.equal(studio.referencesPanes.prepare.hidden, false);
  assert.equal(studio.referencesPanes.pictures.hidden, true);
  assert.equal(studio.referencesPanes.refmods.hidden, true);

  // Keyboard navigation: ArrowRight -> Pictures, End -> RefMods, ArrowLeft -> Pictures, Home -> Prepare
  const keyEvent = (key) => ({key, preventDefault() {}, stopPropagation() {}});
  studio.referencesTabButtons.prepare.dispatchEvent({type: 'keydown', ...keyEvent('ArrowRight')});
  assert.equal(studio.referencesTab, 'pictures');
  assert.equal(document.activeElement, studio.referencesTabButtons.pictures);
  studio.referencesTabButtons.pictures.dispatchEvent({type: 'keydown', ...keyEvent('End')});
  assert.equal(studio.referencesTab, 'refmods');
  assert.equal(document.activeElement, studio.referencesTabButtons.refmods);
  studio.referencesTabButtons.refmods.dispatchEvent({type: 'keydown', ...keyEvent('ArrowLeft')});
  assert.equal(studio.referencesTab, 'pictures');
  assert.equal(document.activeElement, studio.referencesTabButtons.pictures);
  studio.referencesTabButtons.pictures.dispatchEvent({type: 'keydown', ...keyEvent('Home')});
  assert.equal(studio.referencesTab, 'prepare');
  assert.equal(document.activeElement, studio.referencesTabButtons.prepare);

  // 5. Deep links openFocus('pictures'), openFocus('refmods'), and openFocus('prepare') select matching sub-tabs and refresh preparation
  let prepRefreshed = 0;
  const prepRoot = document.createElement('details');
  prepRoot.open = false;
  const picturesRoot = document.createElement('details');
  const refmodsEl = document.createElement('details');
  studio.host = {
    editor: {
      state: {boxes: []},
      selected: 0,
      box: () => null,
      renderHint() {},
      pictures: {root: picturesRoot},
      refmodsEl,
      cast: {
        preparation: {
          root: prepRoot,
          refresh() { prepRefreshed += 1; },
        },
        refresh() {},
      },
    },
  };

  studio.openFocus('pictures');
  assert.equal(studio.focusPage, 'assets');
  assert.equal(studio.focusTitle.textContent, 'References');
  assert.equal(studio.referencesTab, 'pictures');
  assert.equal(studio.referencesPanes.pictures.hidden, false);
  assert.equal(picturesRoot.open, true);

  studio.openFocus('refmods');
  assert.equal(studio.focusPage, 'assets');
  assert.equal(studio.referencesTab, 'refmods');
  assert.equal(studio.referencesPanes.refmods.hidden, false);
  assert.equal(refmodsEl.open, true);

  studio.openFocus('prepare');
  assert.equal(studio.focusPage, 'assets');
  assert.equal(studio.referencesTab, 'prepare');
  assert.equal(prepRoot.open, true, 'Opening Prepare sets ReferencePreparationPanel.root.open = true');
  studio.openFocus('prepare');
  assert.equal(prepRefreshed, 1, 'Re-selecting Prepare when already open refreshes ReferencePreparationPanel');

  // Manage References button in Slots sidebar opens References tab
  studio.backToViewer();
  assert.equal(studio.focusPage, null);
  studio.libraryManageRefsBtn.click();
  assert.equal(studio.focusPage, 'assets');

  // Graph Slots button in References bar toggles Slots sidebar
  const beforeSlots = studio.referencesVisible;
  studio.referencesSlotsBtn.click();
  assert.equal(studio.referencesVisible, !beforeSlots);

  // 6. CastPage no longer prepends ReferencePreparationPanel and provides Prepare references button
  const {CastPage} = await import('../../web/h3c_cast.mjs');
  const castEditor = {
    state: {boxes: [], bible: null},
    readOnly: [],
    host: {
      referenceCatalog: async () => [],
      referenceContext: () => 'fixture',
      viewUrl: () => '/view',
    },
    commit() {},
  };
  const castPage = new CastPage(castEditor);
  assert.ok(castPage.preparation, 'CastPage retains preparation instance for host compatibility');
  assert.equal(castPage.root.contains(castPage.preparation.root), false, 'CastPage must not prepend ReferencePreparationPanel into Cast root');
  assert.equal(castPage.prepareReferencesBtn?.textContent, 'Prepare references');

  // Clicking Prepare references inside Studio dispatches h3c-show-page -> opens References on Prepare sub-tab
  studio.pages.cast.append(castPage.root);
  studio.openFocus('cast');
  assert.equal(studio.focusPage, 'cast');
  studio.setReferencesTab('refmods');
  castPage.prepareReferencesBtn.click();
  assert.equal(studio.focusPage, 'assets');
  assert.equal(studio.referencesTab, 'prepare');
  castPage.destroy();
  studio.destroy();
});

test('Studio borrows and restores ReferencePreparationPanel with real TimelineEditor and preserves snapshot/restore hygiene', async () => {
  setupStudioDom();
  const {TimelineEditor} = await import('../../web/h3c_timeline_editor.mjs');
  let stored = JSON.stringify({
    prompt: '',
    boxes: [{id: 'b1', frames: 73, cut: true, prompt: 'Clip 1', seed: 1}],
  });
  let catalogCalls = 0;
  const host = {
    read: () => stored,
    write: (text) => { stored = text; },
    context: () => 39,
    settings: () => ({width: 512, height: 512, context_frames: 39}),
    connected: () => ({images: [], audios: [], videos: [], video_audios: []}),
    viewUrl: (f) => `/view?filename=${f?.filename ?? ''}`,
    watch: () => ({running: false}),
    runningBox: () => null,
    title: () => 'Test',
    titleOf: (id) => id,
    changed() {},
    story: () => null,
    node: {id: 1, widgets: [], inputs: []},
    hasVideo: () => true,
    sequenceName: () => 'test',
    referenceCatalog: async () => { catalogCalls += 1; return []; },
    referenceContext: () => 'fixture',
    history: {endGroup() {}},
  };
  const editor = new TimelineEditor(host);
  host.editor = editor;
  document.body.append(editor.root);

  const prepRoot = editor.regions().referencePreparation;
  assert.ok(prepRoot, 'TimelineEditor.regions() exposes referencePreparation');
  assert.equal(prepRoot, editor.cast.preparation.root);
  assert.equal(prepRoot.parentNode, editor.root, 'Before Studio.open(), referencePreparation lives in editor.root');
  assert.equal(
    editor.root.children.indexOf(prepRoot) < editor.root.children.indexOf(editor.pictures.root),
    true,
    'referencePreparation sits before pictures.root in editor.root',
  );

  const studio = new Studio();
  studio.historyDialog.close ??= () => {};
  studio.open(host);

  assert.equal(prepRoot.parentNode, studio.referencesPanes.prepare, 'Studio.open() borrows referencePreparation into Prepare pane');
  assert.equal(studio.referencesPrepareEmpty.hidden, true, 'Empty fallback note is hidden while referencePreparation is borrowed');

  studio.openFocus('refmods');
  const snap = studio.snapshot();
  assert.equal(snap.focusPage, 'assets');
  assert.equal(snap.referencesTab, 'refmods');
  assert.equal(prepRoot.open, false, 'Opening refmods does not expand preparation.root');
  assert.equal(catalogCalls, 0, 'Opening refmods does not invoke referenceCatalog');

  studio.close();
  assert.equal(prepRoot.parentNode, editor.root, 'Studio.close() restores referencePreparation back to editor.root');
  assert.equal(
    editor.root.children.indexOf(prepRoot) < editor.root.children.indexOf(editor.pictures.root),
    true,
    'Studio.close() restores referencePreparation in its original DOM position before pictures.root',
  );
  assert.equal(prepRoot.open, false, 'Studio.close() from refmods does not expand preparation.root on the restored node');
  assert.equal(catalogCalls, 0, 'Studio.close() from refmods does not trigger a spurious referenceCatalog() fetch');
  assert.equal(studio._boundCastPrepRoot, null, 'Studio.close() detaches _boundCastPrepRoot listener');
  assert.equal(studio.referencesPrepareEmpty.hidden, false, 'Empty fallback note is restored on giveBack()');
  assert.equal(studio.referencesTab, 'prepare', 'referencesTab resets to prepare on giveBack()');

  studio.open(host);
  studio.restoreSnapshot(snap);
  assert.equal(studio.focusPage, 'assets');
  assert.equal(studio.referencesTab, 'refmods');
  assert.equal(prepRoot.open, false, 'Restoring a saved refmods snapshot does not spuriously expand preparation.root');
  assert.equal(catalogCalls, 0, 'Restoring a saved refmods snapshot does not trigger referenceCatalog()');

  studio.restoreSnapshot({libraryPage: 'assets', focusPage: 'assets', referencesTab: 'pictures'});
  assert.equal(studio.focusPage, 'assets');
  assert.equal(studio.referencesTab, 'pictures');
  assert.equal(prepRoot.open, false, 'Restoring a saved pictures snapshot does not spuriously expand preparation.root');
  assert.equal(catalogCalls, 0, 'Restoring a saved pictures snapshot does not trigger referenceCatalog()');

  studio.restoreSnapshot({focusPage: 'prepare'});
  assert.equal(studio.focusPage, 'assets');
  assert.equal(studio.referencesTab, 'prepare');

  studio.restoreSnapshot({page: 'prepare'});
  assert.equal(studio.focusPage, 'assets');
  assert.equal(studio.referencesTab, 'prepare');

  studio.restoreSnapshot({focusPage: 'assets', referencesTab: 'pictures'});
  assert.equal(studio.focusPage, 'assets');
  assert.equal(studio.referencesTab, 'pictures');

  studio.destroy();
  editor.destroy();
});

test('References CSS hides nested details chrome, bindTablist skips disabled tabs & cleans up, and mobile Slots / Manage References focus restore cleanly', () => {
  setupStudioDom();
  const studio = new Studio();
  document.body.append(studio.root);

  // 1. Descendant CSS selector strips <details>/<summary> chrome inside .h3cx-references-pane > .h3cx-page
  const css = document.getElementById('h3cx-style')?.textContent ?? '';
  assert.match(css, /\.h3cx-page\[data-page=assets\]\s+\.h3cx-page\s*>\s*details\s*\{[^}]*border:\s*0/);
  assert.match(css, /\.h3cx-page\[data-page=assets\]\s+\.h3cx-page\s*>\s*details\s*>\s*summary\s*\{\s*display:\s*none\s*\}/);
  assert.doesNotMatch(css, /\.h3cx-page\[data-page=assets\]\s*>\s*\.h3cx-page\s*>\s*details/);

  // 2. Mobile media query hides .h3cx-references-slots-btn with (0,3,0) specificity
  assert.match(css, /@media\s+\(max-width:600px\),\s*\(max-width:1100px\)\s+and\s+\(max-height:500px\)\s*\{[\s\S]*?\.h3cx-studio\s+\.h3cx-references-bar\s+\.h3cx-references-slots-btn\s*\{\s*display:\s*none;\s*\}/);

  // 3. bindTablist keyboard nav stops propagation and skips disabled tabs
  studio.referencesTabButtons.pictures.disabled = true;
  let stopped = false;
  studio.referencesTabButtons.prepare.dispatchEvent({
    type: 'keydown',
    key: 'ArrowRight',
    preventDefault() {},
    stopPropagation() { stopped = true; },
  });
  assert.equal(stopped, true, 'bindTablist calls stopPropagation() on handled keys');
  assert.equal(studio.referencesTab, 'refmods', 'bindTablist skips disabled Pictures tab');
  studio.referencesTabButtons.pictures.disabled = false;

  // 4. Mobile Graph Slots button state & libraryCloseBtn from mobile References
  studio.referencesVisible = true;
  studio.mobileMedia.matches = true;
  studio.openFocus('assets');
  assert.equal(studio.focusPage, 'assets');
  assert.equal(studio.mobilePage, 'focus');
  assert.equal(studio.referencesSlotsBtn.getAttribute('aria-pressed'), 'false', 'Graph Slots reflects mobilePage, not stale desktop referencesVisible');
  assert.equal(studio.referencesSlotsBtn.getAttribute('aria-expanded'), 'false');

  // First tap on Graph Slots under mobile opens Slots immediately (no dead first tap)
  studio.referencesSlotsBtn.click();
  assert.equal(studio.mobilePage, 'references');
  assert.equal(studio.referencesSlotsBtn.getAttribute('aria-pressed'), 'true');

  // Closing Slots via libraryCloseBtn returns cleanly to mobile focus page (References) instead of viewer
  studio.libraryCloseBtn.click();
  assert.equal(studio.mobilePage, 'focus');
  assert.equal(studio.focusPage, 'assets');

  // 5. Focus restoration when closing References after entering via Manage References with hidden Slots sidebar
  studio.mobileMedia.matches = false;
  studio.renderMobile();
  studio.backToViewer({restoreFocus: false});
  studio.setReferencesVisible(true);
  studio.libraryManageRefsBtn.focus();
  assert.equal(document.activeElement, studio.libraryManageRefsBtn);
  studio.libraryManageRefsBtn.click();
  assert.equal(studio.focusPage, 'assets');

  // Hide the Slots sidebar before closing References so libraryManageRefsBtn has a hidden ancestor
  studio.setReferencesVisible(false);
  assert.equal(studio.library.hidden, true);
  studio.backToViewer();
  assert.notEqual(document.activeElement, studio.libraryManageRefsBtn, 'Must not restore focus to hidden Manage References button');
  assert.equal(document.activeElement, studio.pageButtons.viewer, 'Falls back to visible Viewer tab button');

  // 6. Teardown removes referencesTablist keydown listeners
  studio.setReferencesTab('prepare');
  studio.destroy();
  studio.referencesTabButtons.prepare.dispatchEvent({
    type: 'keydown',
    key: 'ArrowRight',
    preventDefault() {},
    stopPropagation() {},
  });
  assert.equal(studio.referencesTab, 'prepare', 'destroy() unbinds referencesTablist keyboard listeners');
});

test('layoutChanged and renderMobile re-sync library.hidden and inspector.hidden across mobile-to-desktop round-trips', () => {
  setupStudioDom();
  const studio = new Studio();
  document.body.append(studio.root);

  // Start on desktop with both panes visible
  studio.mobileMedia.matches = false;
  studio.narrowMedia.matches = false;
  studio.setReferencesVisible(true);
  studio.setInspectorVisible(true);
  assert.equal(studio.library.hidden, false);
  assert.equal(studio.inspector.hidden, false);
  assert.equal(studio.root.classList.contains('h3cx-references-hidden'), false);
  assert.equal(studio.root.classList.contains('h3cx-inspector-hidden'), false);

  // Resize into mobile: narrowMedia hides referencesVisible while mobile keeps DOM panes unhidden for drawer routing
  studio.mobileMedia.matches = true;
  studio.narrowMedia.matches = true;
  studio.layoutChanged();
  assert.equal(studio.referencesVisible, false);
  assert.equal(studio.inspectorVisible, true);
  assert.equal(studio.library.hidden, false, 'Mobile keeps library unhidden in DOM for data-mobile-page routing');
  assert.equal(studio.inspector.hidden, false, 'Mobile keeps inspector unhidden in DOM for data-mobile-page routing');
  assert.equal(studio.root.classList.contains('h3cx-references-hidden'), true);

  // Resize back to desktop: layoutChanged must immediately re-sync .hidden to match root classes
  studio.mobileMedia.matches = false;
  studio.narrowMedia.matches = false;
  studio.layoutChanged();
  assert.equal(studio.library.hidden, !studio.referencesVisible);
  assert.equal(studio.inspector.hidden, !studio.inspectorVisible);
  assert.equal(studio.library.hidden, true, 'Returning to desktop hides .h3cx-library when referencesVisible is false');
  assert.equal(studio.inspector.hidden, false);
  assert.equal(studio.root.classList.contains('h3cx-references-hidden'), true);
  assert.equal(studio.root.classList.contains('h3cx-inspector-hidden'), false);

  // Also verify inspector hidden on mobile re-syncs when returning to desktop via renderMobile()
  studio.mobileMedia.matches = true;
  studio.narrowMedia.matches = true;
  studio.setInspectorVisible(false);
  assert.equal(studio.inspector.hidden, false, 'Mobile keeps inspector unhidden even when inspectorVisible is false');
  studio.mobileMedia.matches = false;
  studio.narrowMedia.matches = false;
  studio.renderMobile();
  assert.equal(studio.inspector.hidden, true, 'renderMobile() re-syncs inspector.hidden on desktop');
  assert.equal(studio.root.classList.contains('h3cx-inspector-hidden'), true);

  studio.destroy();
});

test('Generation History docks in .h3cx-main, shares desktop right column with Inspector, enforces <900px mutual exclusion, and routes through mobile More', () => {
  setupStudioDom();
  const studio = new Studio();
  document.body.append(studio.root);

  // Stub fetchHistory to avoid network calls in offline DOM tests
  studio.genHistoryDrawer.fetchHistory = async () => {};

  // 1. GenerationHistoryDrawer mounts inside .h3cx-main (not studio.root) and CSS omits root fixed overlay rules
  assert.equal(studio.genHistoryDrawer.root.parentNode, studio.main, 'GenerationHistoryDrawer must mount inside .h3cx-main');
  assert.equal(studio.root.children.includes(studio.genHistoryDrawer.root), false, 'GenerationHistoryDrawer must not be a direct child of Studio root');
  const ghStyle = document.getElementById('h3cgh-style')?.textContent ?? '';
  assert.doesNotMatch(ghStyle, /top:\s*44px/, 'GenerationHistoryDrawer CSS must not pin top: 44px');
  assert.doesNotMatch(ghStyle, /z-index:\s*35/, 'GenerationHistoryDrawer CSS must not float with z-index: 35');

  // 2. Desktop (>= 900px): Inspector and Generation History share the right column; Media Pool & Slots stay independent
  globalThis.innerWidth = 1440;
  studio.mobileMedia.matches = false;
  studio.narrowMedia.matches = false;
  studio.setMediaPoolVisible(true);
  studio.setReferencesVisible(true);
  studio.setInspectorVisible(true);
  assert.equal(studio.mediaPoolVisible, true);
  assert.equal(studio.referencesVisible, true);
  assert.equal(studio.inspectorVisible, true);
  assert.equal(studio.genHistoryVisible, false);

  studio.toggleGenerationHistory();
  assert.equal(studio.genHistoryVisible, true, 'Opening Generation History sets genHistoryVisible');
  assert.equal(studio.inspectorVisible, false, 'Opening Generation History closes Inspector on desktop');
  assert.equal(studio.mediaPoolVisible, true, 'Opening Generation History keeps Media Pool open on desktop');
  assert.equal(studio.referencesVisible, true, 'Opening Generation History keeps Slots open on desktop');
  assert.equal(studio.inspector.hidden, true);
  assert.equal(studio.genHistoryDrawer.root.hidden, false);
  assert.equal(studio.root.classList.contains('h3cx-inspector-hidden'), false, 'Right grid column remains active while Generation History is open');
  assert.equal(studio.genHistoryToggle.getAttribute('aria-expanded'), 'true');
  assert.equal(studio.genHistoryToggle.getAttribute('aria-pressed'), 'true');
  assert.equal(studio.inspectorToggle.getAttribute('aria-expanded'), 'false');

  // Opening Inspector closes Generation History
  studio.setInspectorVisible(true);
  assert.equal(studio.inspectorVisible, true);
  assert.equal(studio.genHistoryVisible, false);
  assert.equal(studio.genHistoryDrawer.root.hidden, true);
  assert.equal(studio.genHistoryToggle.getAttribute('aria-expanded'), 'false');

  // Closing both collapses the right column
  studio.setInspectorVisible(false);
  assert.equal(studio.root.classList.contains('h3cx-inspector-hidden'), true);

  // 3. Narrow viewport (< 900px): symmetric mutual exclusion across all 4 drawers
  globalThis.innerWidth = 800;
  studio.narrowMedia.matches = true;
  studio.layoutChanged();
  const openCount = () => [studio.mediaPoolVisible, studio.referencesVisible, studio.inspectorVisible, studio.genHistoryVisible].filter(Boolean).length;
  assert.ok(openCount() <= 1, 'layoutChanged enforces at most one drawer open below 900px');

  studio.setMediaPoolVisible(true);
  assert.deepEqual([studio.mediaPoolVisible, studio.referencesVisible, studio.inspectorVisible, studio.genHistoryVisible], [true, false, false, false]);
  studio.setReferencesVisible(true);
  assert.deepEqual([studio.mediaPoolVisible, studio.referencesVisible, studio.inspectorVisible, studio.genHistoryVisible], [false, true, false, false]);
  studio.setInspectorVisible(true);
  assert.deepEqual([studio.mediaPoolVisible, studio.referencesVisible, studio.inspectorVisible, studio.genHistoryVisible], [false, false, true, false]);
  studio.setGenerationHistoryVisible(true);
  assert.deepEqual([studio.mediaPoolVisible, studio.referencesVisible, studio.inspectorVisible, studio.genHistoryVisible], [false, false, false, true]);
  studio.setMediaPoolVisible(true);
  assert.deepEqual([studio.mediaPoolVisible, studio.referencesVisible, studio.inspectorVisible, studio.genHistoryVisible], [true, false, false, false]);

  // 4. Mobile (390x844): More menu opens Media Pool and Generation History full-width with More active and focus restored on close
  globalThis.innerWidth = 390;
  studio.mobileMedia.matches = true;
  studio.narrowMedia.matches = true;
  studio.setMediaPoolVisible(false);
  studio.setMobilePage('more');
  assert.equal(studio.root.dataset.mobilePage, 'more');
  assert.equal(studio.mobileButtons.more.getAttribute('aria-pressed'), 'true');

  const moreButtons = findAll(studio.mobileMore, (n) => n.tagName === 'BUTTON');
  const mediaPoolBtn = moreButtons.find((b) => b.textContent === 'Media Pool');
  const genHistoryBtn = moreButtons.find((b) => b.textContent === 'Generation History');
  assert.ok(mediaPoolBtn, 'More view includes Media Pool button');
  assert.ok(genHistoryBtn, 'More view includes Generation History button');

  let mediaPoolFocused = false;
  mediaPoolBtn.focus = () => { mediaPoolFocused = true; document.activeElement = mediaPoolBtn; };
  mediaPoolBtn.click();
  assert.equal(studio.mobilePage, 'media-pool');
  assert.equal(studio.root.dataset.mobilePage, 'media-pool');
  assert.equal(studio.mediaPoolDrawer.root.hidden, false);
  assert.equal(studio.genHistoryDrawer.root.hidden, true);
  assert.equal(studio.mobileButtons.more.getAttribute('aria-pressed'), 'true', 'More tab stays active while Media Pool page is open');

  studio.mediaPoolDrawer.closeBtn.click();
  assert.equal(studio.mobilePage, 'more', 'Closing Media Pool from More returns to More');
  assert.equal(studio.mediaPoolVisible, false);
  assert.equal(mediaPoolFocused, true, 'Closing Media Pool restores focus to Media Pool button in More');

  let genHistoryFocused = false;
  genHistoryBtn.focus = () => { genHistoryFocused = true; document.activeElement = genHistoryBtn; };
  genHistoryBtn.click();
  assert.equal(studio.mobilePage, 'gen-history');
  assert.equal(studio.root.dataset.mobilePage, 'gen-history');
  assert.equal(studio.genHistoryDrawer.root.hidden, false);
  assert.equal(studio.mediaPoolDrawer.root.hidden, true);
  assert.equal(studio.mobileButtons.more.getAttribute('aria-pressed'), 'true', 'More tab stays active while Generation History page is open');

  studio.genHistoryDrawer.closeBtn.click();
  assert.equal(studio.mobilePage, 'more', 'Closing Generation History from More returns to More');
  assert.equal(studio.genHistoryVisible, false);
  assert.equal(genHistoryFocused, true, 'Closing Generation History restores focus to Generation History button in More');

  studio.destroy();
});


