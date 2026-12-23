import test from 'node:test';
import assert from 'node:assert/strict';
import {findAll, installDom} from './fake_dom.mjs';
import {iconButton, setIconLabel} from '../../web/h3c_icons.mjs';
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
  assert.equal(actionButtons.length, 6, 'Expected 6 project action buttons');
  const originalSrSpans = actionButtons.map((btn) => findAll(btn, (n) => n.classList?.contains('h3ci-sr'))[0]);
  assert.ok(originalSrSpans.every(Boolean), 'Every projectActions button starts with a .h3ci-sr span');

  // Workspace buttons in .h3cx-mobile-more: Story, Cast, References each have <svg> icon + .h3ci-caption label.
  const workspaceButtons = findAll(studio.mobileMore, (n) => n.tagName === 'BUTTON');
  assert.deepEqual(
    workspaceButtons.map((btn) => btn.textContent),
    ['Story', 'Cast', 'References'],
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
  assert.equal(allMoreButtons.length, 9, 'Mobile More holds 3 workspace + 6 project action buttons');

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

  // Coarse/mobile touch hit-target rules keep visual diamonds crisp and expand ::after hit areas.
  assert.match(css, /@media\s+[^{]*\(pointer:\s*coarse\)[^{]*\{[\s\S]*?\.h3ct-bridge-mark\s*\{[^}]*width:\s*14px[^}]*height:\s*14px[^}]*padding:\s*0/i);
  assert.match(css, /\.h3ct-bridge-mark::after\s*\{[^}]*content:\s*["']["'][^}]*position:\s*absolute[^}]*inset:\s*-15px/i);
  assert.match(css, /\.h3ct-marker\s*\{[^}]*width:\s*11px[^}]*height:\s*11px[^}]*padding:\s*0/i);
  assert.match(css, /\.h3ct-marker::after\s*\{[^}]*content:\s*["']["'][^}]*position:\s*absolute[^}]*inset:\s*-16px/i);
});
