// Redraws that touch only what changed. ComfyUI's stylesheets use :has() on the page root, so adding or removing any
// node, even a text node with the same words, restyles the whole page (about 70 ms with a large workflow); changing a
// text node's words or an element's attributes restyles only that element.
const TEXT_NODE = 3;

export function setText(element, text) {
  text = text == null ? '' : String(text);
  const only = element.firstChild;
  if (only && only === element.lastChild && only.nodeType === TEXT_NODE) {
    if (only.data !== text) only.data = text;
  } else if (element.textContent !== text) element.textContent = text;
}

// The same element apart from its tooltip, which then follows the new one.
function sameButTitle(current, next) {
  if (current.nodeType !== 1 || next.nodeType !== 1 || current.title === next.title) return false;
  const title = next.title;
  next.title = current.title;
  const same = current.isEqualNode(next);
  next.title = title;
  if (same) current.title = title;
  return same;
}

// The same elements and text nodes, nested the same way, whatever their attributes and words.
function sameShape(current, next) {
  if (current.nodeType !== next.nodeType || current.nodeName !== next.nodeName) return false;
  const a = current.childNodes, b = next.childNodes;
  return a.length === b.length && [...a].every((child, index) => sameShape(child, b[index]));
}

// An image drawn for replaceChanged names its file in data-src instead of src, and loads it once placed. A src starts
// loading the file even when the redraw throws the new node away, and in Chrome every thrown-away image lengthens the
// next garbage collection's pause: with a long Timeline's track and stills, by seconds.
const deferred = node => node.nodeName === 'IMG' && node.getAttribute('data-src') != null;

function load(image) {
  const source = image.getAttribute('data-src');
  if (image.getAttribute('src') !== source) image.setAttribute('src', source);
}

// Starts loading the deferred images of a node now in the page.
export function showImages(node) {
  if (node.nodeType !== 1) return;
  if (deferred(node)) load(node);
  for (const child of node.childNodes) showImages(child);
}

// Gives `current` the attributes and words of `next`, which has the same shape.
function patch(current, next) {
  if (current.nodeType === TEXT_NODE) {
    if (current.data !== next.data) current.data = next.data;
    return;
  }
  const image = deferred(current);
  for (const name of current.getAttributeNames()) {
    if (next.getAttribute(name) == null && !(image && name === 'src')) current.removeAttribute(name);
  }
  for (const name of next.getAttributeNames()) {
    const value = next.getAttribute(name);
    if (current.getAttribute(name) !== value) current.setAttribute(name, value);
  }
  if (deferred(current)) load(current);
  [...current.childNodes].forEach((child, index) => patch(child, next.childNodes[index]));
}

// Makes `parent`'s children `nodes`, keeping each child that already equals the new node drawn for its place. A kept
// child keeps its listeners, so whatever they use must show in its markup (the clip number in its label, say). A node
// that is already in the page (a playhead) is always the one placed.
// key(node), when given, names what a child's listeners use: a child with the same key and shape as the new node takes
// its attributes and words instead of being replaced, as when a longer clip moves every later clip along the track. A
// child with deferred images never equals its new node (only the kept one has src), so it needs a key to be kept.
export function replaceChanged(parent, nodes, key) {
  nodes.forEach((node, index) => {
    const current = parent.childNodes[index];
    if (current === node) return;
    if (!current) { parent.append(node); showImages(node); }
    else if (node.parentNode) parent.replaceChild(node, current);
    else if (current.isEqualNode(node) || sameButTitle(current, node)) return;
    else if (key && current.nodeType === 1 && key(current) === key(node) && sameShape(current, node)) patch(current, node);
    else { parent.replaceChild(node, current); showImages(node); }
  });
  while (parent.childNodes.length > nodes.length) parent.lastChild.remove();
}

// Whether `parent` already shows exactly `nodes`.
export function drawsSame(parent, nodes) {
  const current = parent.childNodes;
  return nodes.length === current.length && nodes.every((node, index) => node === current[index] || node.isEqualNode(current[index]));
}

// Reconciles `parent`'s child list to exact `nodes` references with 0 childList mutations when already identical.
export function syncChildren(parent, nodes) {
  const current = parent.childNodes;
  if (current.length === nodes.length && nodes.every((node, index) => current[index] === node)) return;
  if (typeof parent.insertBefore !== 'function') {
    parent.replaceChildren(...nodes);
    return;
  }
  for (let i = 0; i < nodes.length; i++) {
    const node = nodes[i];
    const at = parent.childNodes[i] ?? null;
    if (at !== node) parent.insertBefore(node, at);
  }
  while (parent.childNodes.length > nodes.length) parent.lastChild.remove();
}

const FOCUS_STYLE_ID = 'h3c-focus-style';
const FOCUS_CSS = `
:root {
  --h3c-focus-color: #8fbcff;
  --h3c-focus-width: 2px;
  --h3c-focus-offset: 1px;
  --h3c-focus-offset-inset: -2px;
  --h3c-placeholder: #9ca5b5;
  --h3c-action-muted: #939cab;
}
:where([data-h3c-surface], .h3cx-studio, .h3cl-dialog, .h3cd-dialog, .h3csb-dialog, .h3cc-popover, .h3csm, .h3cet-root, .h3ctk-root) :where(a[href], button, input, select, textarea, summary, [tabindex]:not([tabindex="-1"]), [role="separator"]):focus-visible {
  outline: var(--h3c-focus-width) solid var(--h3c-focus-color);
  outline-offset: var(--h3c-focus-offset);
}
:where([data-h3c-surface], .h3cx-studio, .h3cl-dialog, .h3cd-dialog, .h3csb-dialog, .h3cc-popover, .h3csm, .h3cet-root, .h3ctk-root) :where(input, textarea)::placeholder {
  color: var(--h3c-placeholder);
  opacity: 1;
}
@media (forced-colors: active) {
  :root {
    --h3c-focus-color: Highlight;
    --h3c-placeholder: GrayText;
    --h3c-action-muted: ButtonText;
  }
  :where([data-h3c-surface], .h3cx-studio, .h3cl-dialog, .h3cd-dialog, .h3csb-dialog, .h3cc-popover, .h3csm, .h3cet-root, .h3ctk-root) :where(a[href], button, input, select, textarea, summary, [tabindex]:not([tabindex="-1"]), [role="separator"]):focus-visible {
    outline: var(--h3c-focus-width) solid Highlight;
    outline-offset: var(--h3c-focus-offset);
  }
}
`;

// Injects the shared Studio :focus-visible tokens and base stylesheet once into document.head.
export function ensureFocusStyle() {
  if (typeof document === 'undefined' || !document.head || document.getElementById(FOCUS_STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = FOCUS_STYLE_ID;
  style.textContent = FOCUS_CSS;
  document.head.append(style);
}

const SR_ONLY_STYLE_ID = 'h3c-dom-sr-only-style';
const SR_ONLY_CSS = '.h3c-sr-only{position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0,0,0,0);clip-path:inset(50%);white-space:nowrap;border:0}';

export function ensureSrOnlyStyle() {
  if (typeof document === 'undefined' || !document.head || document.getElementById?.(SR_ONLY_STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = SR_ONLY_STYLE_ID;
  style.textContent = SR_ONLY_CSS;
  document.head.append(style);
}

const NATIVE_FORM_CONTROLS = new Set(['INPUT', 'TEXTAREA', 'SELECT']);
const NO_SR_CHILD_ELEMENTS = new Set([
  'INPUT', 'TEXTAREA', 'SELECT', 'OPTION',
  'IMG', 'BR', 'HR', 'AREA', 'BASE', 'COL', 'EMBED', 'LINK', 'META', 'PARAM', 'SOURCE', 'TRACK', 'WBR',
]);

function visibleText(node) {
  if (!node) return '';
  if (node.nodeType === TEXT_NODE) return node.data ?? '';
  if (node.nodeType !== 1) return '';
  if (node.hidden || node.getAttribute?.('aria-hidden') === 'true') return '';
  if (node.classList?.contains('h3c-sr-only') || node.classList?.contains('h3ci-sr')) return '';
  if (NATIVE_FORM_CONTROLS.has(node.nodeName)) return '';
  if (node.nodeName === 'IMG') return node.getAttribute?.('alt') ?? '';
  let out = '';
  for (const child of node.childNodes ?? []) out += visibleText(child);
  return out;
}

function findLabelForId(root, id) {
  if (!root || !id) return null;
  if (root.nodeType === 1 && root.nodeName === 'LABEL' && (root.htmlFor === id || root.getAttribute?.('for') === id)) {
    return root;
  }
  for (const child of root.children ?? root.childNodes ?? []) {
    const found = findLabelForId(child, id);
    if (found) return found;
  }
  return null;
}

function hasAssociatedLabel(element) {
  if (element.labels?.length) {
    for (const label of element.labels) {
      if (visibleText(label).trim()) return true;
    }
  }
  let root = element;
  for (let node = element.parentNode; node; node = node.parentNode) {
    root = node;
    if (node.nodeName === 'LABEL' && visibleText(node).trim()) return true;
  }
  const id = element.id || element.getAttribute?.('id');
  if (id) {
    const searchRoot = root === element ? (typeof document !== 'undefined' ? document : null) : root;
    if (typeof searchRoot?.querySelectorAll === 'function') {
      for (const label of searchRoot.querySelectorAll('label[for]')) {
        if ((label.htmlFor === id || label.getAttribute?.('for') === id) && visibleText(label).trim()) return true;
      }
    } else {
      const label = findLabelForId(searchRoot, id);
      if (label && visibleText(label).trim()) return true;
    }
  }
  return false;
}

// Keeps a control's visible text as its accessible name (WCAG 2.2 SC 2.5.3) while exposing supplementary context via
// aria-description, with an optional visually hidden suffix (.h3c-sr-only) when name disambiguation is needed.
export function setAccessibleLabel(element, { description = '', srSuffix = '' } = {}) {
  if (!element) return element;
  const isNativeControl = NATIVE_FORM_CONTROLS.has(element.nodeName);
  const hasVisibleLabel = isNativeControl ? hasAssociatedLabel(element) : Boolean(visibleText(element).trim());
  if (hasVisibleLabel && element.getAttribute('aria-label') != null) element.removeAttribute('aria-label');
  const desc = description == null ? '' : String(description).trim();
  if (desc) {
    if (element.getAttribute('aria-description') !== desc) element.setAttribute('aria-description', desc);
  } else if (element.getAttribute('aria-description') != null) {
    element.removeAttribute('aria-description');
  }
  if (NO_SR_CHILD_ELEMENTS.has(element.nodeName)) return element;
  const suffix = srSuffix == null ? '' : String(srSuffix).trim();
  const existing = [...(element.children ?? [])].find((node) => node.classList?.contains('h3c-sr-only'));
  if (suffix) {
    ensureSrOnlyStyle();
    const text = ` ${suffix}`;
    if (existing) setText(existing, text);
    else {
      const span = document.createElement('span');
      span.className = 'h3c-sr-only';
      span.textContent = text;
      element.append(span);
    }
  } else if (existing) {
    existing.remove();
  }
  return element;
}
