// Shared, dependency-free WAI-ARIA widget contracts for Studio tablists, pane splitters, menu popovers, and live regions.
// Writes attributes with minimal diffs and never inserts or removes wrapper DOM nodes on updates.
import { ensureSrOnlyStyle } from './h3c_dom.mjs?v=59dbfd6fe908';

let nextUid = 0;

function safeIdPart(value) {
  return String(value ?? '').replace(/[^A-Za-z0-9_-]+/g, '-').replace(/^-+|-+$/g, '') || 'item';
}

function setAttr(el, name, value) {
  if (!el || typeof el.setAttribute !== 'function') return;
  const next = String(value);
  if (el.getAttribute?.(name) !== next) el.setAttribute(name, next);
}

function removeAttr(el, name) {
  if (!el || typeof el.removeAttribute !== 'function') return;
  if (el.getAttribute?.(name) != null) el.removeAttribute(name);
}

function isInteractive(el) {
  return Boolean(el) && !el.hidden && !el.disabled && el.getAttribute?.('aria-disabled') !== 'true';
}

function collectMenuItems(root) {
  const roles = new Set(['menuitem', 'menuitemradio', 'menuitemcheckbox']);
  const found = [];
  const walk = (node) => {
    if (!node) return;
    const children = node.children ?? [];
    for (const child of children) {
      if (roles.has(child.getAttribute?.('role'))) found.push(child);
      walk(child);
    }
  };
  walk(root);
  return found;
}

/**
 * Bind WAI-ARIA tablist roles, unique ID/aria-controls/aria-labelledby links, roving tabIndex,
 * and Arrow/Home/End keyboard navigation (skipping hidden/disabled tabs).
 */
export function bindTablist({
  container,
  tabs = [],
  panel = null,
  activeKey = null,
  prefix = `h3c-tabs-${++nextUid}`,
  label = null,
  onSelect = null,
  canSelect = null,
  orientation = 'horizontal',
} = {}) {
  const entries = [];
  for (const item of tabs) {
    if (!item || !item.tab) continue;
    entries.push({ key: item.key, tab: item.tab, panel: item.panel ?? null });
  }

  if (container) {
    setAttr(container, 'role', 'tablist');
    if (label) setAttr(container, 'aria-label', label);
    if (orientation === 'vertical') setAttr(container, 'aria-orientation', 'vertical');
  }

  const sharedPanelId = panel
    ? (panel.id || `${prefix}-panel`)
    : null;
  if (panel) {
    if (!panel.id) panel.id = sharedPanelId;
    setAttr(panel, 'role', 'tabpanel');
  }

  for (const entry of entries) {
    const { key, tab, panel: itemPanel } = entry;
    setAttr(tab, 'role', 'tab');
    removeAttr(tab, 'aria-pressed');
    if (!tab.id) tab.id = `${prefix}-tab-${safeIdPart(key)}`;

    const targetPanel = itemPanel ?? panel;
    if (targetPanel) {
      setAttr(targetPanel, 'role', 'tabpanel');
      if (!targetPanel.id) {
        targetPanel.id = itemPanel ? `${prefix}-panel-${safeIdPart(key)}` : sharedPanelId;
      }
      setAttr(tab, 'aria-controls', targetPanel.id);
      if (itemPanel) setAttr(itemPanel, 'aria-labelledby', tab.id);
    }
  }

  let currentKey = activeKey;

  const sync = (nextKey = currentKey) => {
    currentKey = nextKey;
    let hasTabStop = false;
    let selectedEntry = null;

    for (const entry of entries) {
      const { key, tab } = entry;
      const selected = key === currentKey;
      removeAttr(tab, 'aria-pressed');
      setAttr(tab, 'aria-selected', String(selected));
      const focusable = selected && isInteractive(tab);
      tab.tabIndex = focusable ? 0 : -1;
      if (focusable) hasTabStop = true;
      if (selected) selectedEntry = entry;
    }

    if (!hasTabStop) {
      const firstVisible = entries.find(({ tab }) => isInteractive(tab));
      if (firstVisible) firstVisible.tab.tabIndex = 0;
    }

    if (panel) {
      const labelSource = selectedEntry ?? entries.find(({ tab }) => isInteractive(tab)) ?? entries[0];
      if (labelSource?.tab?.id) setAttr(panel, 'aria-labelledby', labelSource.tab.id);
    }
  };

  const prevKey = orientation === 'vertical' ? 'ArrowUp' : 'ArrowLeft';
  const nextKey = orientation === 'vertical' ? 'ArrowDown' : 'ArrowRight';
  const handledKeys = new Set([prevKey, nextKey, 'Home', 'End']);

  const listeners = [];
  for (const entry of entries) {
    const onKeyDown = (event) => {
      if (!handledKeys.has(event.key)) return;
      const visible = entries.filter(({ tab }) => isInteractive(tab));
      if (!visible.length) return;
      event.preventDefault?.();
      event.stopPropagation?.();

      const currentIdx = visible.findIndex((item) => item.tab === entry.tab);
      const baseIdx = currentIdx >= 0 ? currentIdx : Math.max(0, visible.findIndex((item) => item.key === currentKey));
      let targetIdx = baseIdx;
      if (event.key === 'Home') targetIdx = 0;
      else if (event.key === 'End') targetIdx = visible.length - 1;
      else if (event.key === nextKey) targetIdx = (baseIdx + 1) % visible.length;
      else if (event.key === prevKey) targetIdx = (baseIdx - 1 + visible.length) % visible.length;

      const target = visible[targetIdx];
      if (!target) return;
      if (typeof canSelect === 'function' && !canSelect(target.key, { viaKeyboard: true, event })) return;

      const prevFocused = typeof document !== 'undefined' ? document.activeElement : null;
      const result = typeof onSelect === 'function'
        ? onSelect(target.key, { viaKeyboard: true, event, tab: target.tab })
        : undefined;

      if (result === false) return;
      const currentFocused = typeof document !== 'undefined' ? document.activeElement : null;
      const focusMovedElsewhere = currentFocused && currentFocused !== prevFocused && currentFocused !== target.tab;
      if (!focusMovedElsewhere && target.tab.isConnected !== false) {
        sync(target.key);
        target.tab.focus?.();
      }
    };
    entry.tab.addEventListener?.('keydown', onKeyDown);
    listeners.push([entry.tab, onKeyDown]);
  }

  const getTab = (key) => entries.find((entry) => entry.key === key)?.tab ?? null;

  const focus = (key = currentKey) => {
    const tab = getTab(key);
    if (tab && isInteractive(tab)) {
      tab.focus?.();
      return true;
    }
    return false;
  };

  const destroy = () => {
    for (const [tab, fn] of listeners) tab.removeEventListener?.('keydown', fn);
    listeners.length = 0;
  };

  sync(currentKey);
  return { sync, focus, getTab, destroy };
}

/**
 * Bind WAI-ARIA window splitter role, orientation, label, focusability, live range values,
 * and keyboard stepping.
 */
export function bindSplitter({
  element,
  orientation = 'vertical',
  label = null,
  getLimits = null,
  getValue = null,
  formatValueText = null,
  step = 24,
  growKey = null,
  shrinkKey = null,
  onStep = null,
  onKeyChange = null,
} = {}) {
  if (!element) {
    return { sync: () => ({ min: 0, max: 0, now: 0 }), destroy: () => {} };
  }

  setAttr(element, 'role', 'separator');
  setAttr(element, 'aria-orientation', orientation);
  if (label) setAttr(element, 'aria-label', label);
  element.tabIndex = 0;

  const resolvedGrow = growKey ?? (orientation === 'horizontal' ? 'ArrowUp' : 'ArrowRight');
  const resolvedShrink = shrinkKey ?? (orientation === 'horizontal' ? 'ArrowDown' : 'ArrowLeft');

  const computeRange = () => {
    const rawLimits = getLimits?.() ?? {};
    const safeMin = Number.isFinite(rawLimits.min) ? Math.round(rawLimits.min) : 0;
    const safeMax = Number.isFinite(rawLimits.max) ? Math.max(safeMin, Math.round(rawLimits.max)) : safeMin;
    const rawValue = getValue?.();
    const numeric = Number.isFinite(rawValue) && rawValue > 0 ? rawValue : safeMin;
    const safeNow = Math.round(Math.min(safeMax, Math.max(safeMin, numeric)));
    return { min: safeMin, max: safeMax, now: safeNow };
  };

  const sync = () => {
    const range = computeRange();
    setAttr(element, 'aria-valuemin', String(range.min));
    setAttr(element, 'aria-valuemax', String(range.max));
    setAttr(element, 'aria-valuenow', String(range.now));
    if (typeof formatValueText === 'function') {
      const text = formatValueText(range.now, range);
      if (text != null && text !== '') setAttr(element, 'aria-valuetext', String(text));
      else removeAttr(element, 'aria-valuetext');
    }
    return range;
  };

  const onKeyDown = (event) => {
    const key = event.key;
    if (key !== resolvedGrow && key !== resolvedShrink && key !== 'Home' && key !== 'End') return;
    if (typeof onStep !== 'function') return;
    event.preventDefault?.();
    event.stopPropagation?.();

    const { min, max, now } = computeRange();
    let next = now;
    if (key === 'Home') next = min;
    else if (key === 'End') next = max;
    else if (key === resolvedGrow) next = Math.min(max, now + step);
    else if (key === resolvedShrink) next = Math.max(min, now - step);

    onStep(next, { event, min, max, previous: now });
    sync();
    onKeyChange?.(next, { event });
  };

  element.addEventListener?.('keydown', onKeyDown);
  sync();

  return {
    sync,
    destroy: () => {
      element.removeEventListener?.('keydown', onKeyDown);
    },
  };
}

/**
 * Bind WAI-ARIA menu popover semantics, trigger aria-haspopup/aria-expanded state,
 * initial focus into the menu, ArrowUp/ArrowDown/Home/End/Escape/Tab handling,
 * and focus restoration to the trigger on close.
 */
export function bindMenuPopover({
  menu,
  trigger = null,
  items = null,
  itemRole = 'menuitem',
  label = null,
  initialFocus = null,
  onClose = null,
} = {}) {
  if (!menu) {
    return { focusItem: () => false, destroy: () => {} };
  }

  setAttr(menu, 'role', 'menu');
  if (label) setAttr(menu, 'aria-label', label);

  if (trigger) {
    setAttr(trigger, 'aria-haspopup', 'menu');
    setAttr(trigger, 'aria-expanded', 'true');
  }

  const itemList = Array.isArray(items) ? items.filter(Boolean) : collectMenuItems(menu);
  for (const item of itemList) {
    if (!item.getAttribute?.('role')) setAttr(item, 'role', itemRole);
    item.tabIndex = -1;
  }

  const enabledItems = () => itemList.filter((item) => isInteractive(item));

  let activeItem = null;
  const focusItem = (target) => {
    const enabled = enabledItems();
    if (!enabled.length) return false;
    const resolved = typeof target === 'number'
      ? enabled[((target % enabled.length) + enabled.length) % enabled.length]
      : enabled.includes(target) ? target : enabled[0];
    for (const item of itemList) item.tabIndex = item === resolved ? 0 : -1;
    activeItem = resolved;
    resolved.focus?.();
    return true;
  };

  const enabled = enabledItems();
  let startItem = null;
  if (initialFocus != null) {
    if (typeof initialFocus === 'number') startItem = enabled[initialFocus] ?? null;
    else if (enabled.includes(initialFocus)) startItem = initialFocus;
  }
  if (!startItem) {
    startItem = enabled.find((item) => item.getAttribute?.('aria-checked') === 'true') ?? enabled[0] ?? null;
  }
  if (startItem) focusItem(startItem);

  let closed = false;

  const cleanup = ({ restoreFocus = false } = {}) => {
    if (closed) return;
    closed = true;
    menu.removeEventListener?.('keydown', onKeyDown);
    if (trigger) setAttr(trigger, 'aria-expanded', 'false');
    if (restoreFocus && trigger && trigger.isConnected !== false) {
      trigger.focus?.();
    }
  };

  const onKeyDown = (event) => {
    const key = event.key;
    if (key === 'Escape') {
      event.preventDefault?.();
      event.stopPropagation?.();
      if (typeof onClose === 'function') onClose({ restoreFocus: true, reason: 'escape', event });
      else cleanup({ restoreFocus: true });
      return;
    }
    if (key === 'Tab') {
      if (typeof onClose === 'function') onClose({ restoreFocus: false, reason: 'tab', event });
      else cleanup({ restoreFocus: false });
      return;
    }
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(key)) return;
    const list = enabledItems();
    if (!list.length) return;
    event.preventDefault?.();
    event.stopPropagation?.();

    const focused = typeof document !== 'undefined' ? document.activeElement : null;
    let index = list.indexOf(focused);
    if (index < 0) index = list.indexOf(activeItem);
    if (index < 0) index = 0;

    if (key === 'Home') focusItem(list[0]);
    else if (key === 'End') focusItem(list[list.length - 1]);
    else if (key === 'ArrowDown') focusItem(list[(index + 1) % list.length]);
    else if (key === 'ArrowUp') focusItem(list[(index - 1 + list.length) % list.length]);
  };

  menu.addEventListener?.('keydown', onKeyDown);

  return {
    focusItem,
    destroy: cleanup,
  };
}

function normalizeRadioEntry(item, index) {
  if (!item) return null;
  if (typeof item.setAttribute === 'function') {
    const key = item.dataset?.value ?? item.dataset?.layout ?? item.value ?? String(index);
    return { key, radio: item };
  }
  const radio = item.radio ?? item.element ?? null;
  if (!radio) return null;
  const key = item.key ?? item.value ?? radio.dataset?.value ?? radio.dataset?.layout ?? String(index);
  return { key, radio };
}

function collectRadioElements(root) {
  const found = [];
  const walk = (node) => {
    if (!node) return;
    for (const child of node.children ?? []) {
      if (child.getAttribute?.('role') === 'radio') found.push(child);
      else walk(child);
    }
  };
  walk(root);
  return found;
}

/**
 * Bind WAI-ARIA radiogroup roles, roving tabIndex, and Arrow/Home/End keyboard selection
 * (with wrap-around and skipping hidden/disabled options). Never inserts or removes wrapper DOM nodes.
 */
export function wireRadioGroup({
  container,
  items = null,
  getItems = null,
  activeKey = undefined,
  label = null,
  onSelect = null,
  canSelect = null,
} = {}) {
  if (!container) {
    return { sync: () => {}, focus: () => false, getRadio: () => null, destroy: () => {} };
  }

  setAttr(container, 'role', 'radiogroup');
  if (label) setAttr(container, 'aria-label', label);

  const resolveEntries = () => {
    const raw = typeof getItems === 'function'
      ? (getItems() ?? [])
      : Array.isArray(items)
        ? items
        : collectRadioElements(container);
    const out = [];
    for (let i = 0; i < raw.length; i++) {
      const entry = normalizeRadioEntry(raw[i], i);
      if (entry) out.push(entry);
    }
    return out;
  };

  let currentKey = activeKey;

  const sync = (nextKey = currentKey) => {
    currentKey = nextKey;
    const entries = resolveEntries();
    let hasTabStop = false;

    for (const { key, radio } of entries) {
      setAttr(radio, 'role', 'radio');
      const checked = currentKey !== undefined
        ? key === currentKey
        : radio.getAttribute?.('aria-checked') === 'true';
      setAttr(radio, 'aria-checked', String(checked));
      const nextTabIndex = checked && isInteractive(radio) ? 0 : -1;
      if (radio.tabIndex !== nextTabIndex) radio.tabIndex = nextTabIndex;
      if (nextTabIndex === 0) hasTabStop = true;
    }

    if (!hasTabStop) {
      const firstVisible = entries.find(({ radio }) => isInteractive(radio));
      if (firstVisible && firstVisible.radio.tabIndex !== 0) {
        firstVisible.radio.tabIndex = 0;
      }
    }
  };

  const handledKeys = new Set(['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End']);

  const onKeyDown = (event) => {
    const key = event.key;
    if (!handledKeys.has(key)) return;
    const entries = resolveEntries();
    const visible = entries.filter(({ radio }) => isInteractive(radio));
    if (!visible.length) return;

    const matchNode = (node) => node
      ? visible.findIndex(({ radio }) => radio === node || radio.contains?.(node))
      : -1;

    let baseIdx = matchNode(event.target);
    if (baseIdx < 0 && typeof document !== 'undefined') baseIdx = matchNode(document.activeElement);
    if (baseIdx < 0) {
      baseIdx = visible.findIndex((item) =>
        currentKey !== undefined ? item.key === currentKey : item.radio.getAttribute?.('aria-checked') === 'true');
    }
    if (baseIdx < 0) baseIdx = 0;

    event.preventDefault?.();
    event.stopPropagation?.();

    let targetIdx = baseIdx;
    if (key === 'Home') targetIdx = 0;
    else if (key === 'End') targetIdx = visible.length - 1;
    else if (key === 'ArrowRight' || key === 'ArrowDown') targetIdx = (baseIdx + 1) % visible.length;
    else if (key === 'ArrowLeft' || key === 'ArrowUp') targetIdx = (baseIdx - 1 + visible.length) % visible.length;

    const target = visible[targetIdx];
    if (!target) return;
    if (typeof canSelect === 'function' && !canSelect(target.key, { viaKeyboard: true, event, radio: target.radio })) return;

    const prevFocused = typeof document !== 'undefined' ? document.activeElement : null;
    const result = typeof onSelect === 'function'
      ? onSelect(target.key, { viaKeyboard: true, event, radio: target.radio })
      : undefined;

    if (result === false) return;
    const currentFocused = typeof document !== 'undefined' ? document.activeElement : null;
    const focusMovedElsewhere = currentFocused && currentFocused !== prevFocused && currentFocused !== target.radio;
    if (!focusMovedElsewhere && target.radio.isConnected !== false) {
      sync(target.key);
      target.radio.focus?.();
    }
  };

  container.addEventListener?.('keydown', onKeyDown);

  const getRadio = (key) => resolveEntries().find((entry) => entry.key === key)?.radio ?? null;

  const focus = (key = currentKey) => {
    const radio = getRadio(key);
    if (radio && isInteractive(radio)) {
      radio.focus?.();
      return true;
    }
    return false;
  };

  const destroy = () => {
    container.removeEventListener?.('keydown', onKeyDown);
  };

  sync(currentKey);
  return { sync, focus, getRadio, destroy };
}

/**
 * Mount two persistent, visually hidden (.h3c-sr-only) WAI-ARIA live regions inside `container`
 * (or `document.body` when omitted):
 * - polite: role="status", aria-live="polite", aria-atomic="true" (WCAG 2.2 Technique ARIA22)
 * - assertive: role="alert", aria-live="assertive", aria-atomic="true" (WCAG 2.2 Technique ARIA19)
 *
 * Keeping both nodes persistently mounted avoids AT failures on newly-inserted or role-mutated elements.
 * Supports deduplication, throttling for polling updates, and forced re-announcement of repeated messages.
 */
export function createLiveAnnouncer(options = {}) {
  const isNode = options && typeof options === 'object' && typeof options.append === 'function';
  const {
    container = null,
    schedule = null,
    cancelSchedule = null,
  } = isNode ? { container: options } : (options ?? {});

  if (typeof document === 'undefined' || typeof document.createElement !== 'function') {
    return {
      politeEl: null,
      assertiveEl: null,
      announce() {},
      clear() {},
      destroy() {},
    };
  }

  ensureSrOnlyStyle();

  const target = container ?? document.body ?? null;

  const makeRegion = (politeness) => {
    const el = document.createElement('div');
    el.className = 'h3c-sr-only';
    setAttr(el, 'role', politeness === 'assertive' ? 'alert' : 'status');
    setAttr(el, 'aria-live', politeness);
    setAttr(el, 'aria-atomic', 'true');
    setAttr(el, 'data-h3c-live', politeness);
    return el;
  };

  const politeEl = makeRegion('polite');
  const assertiveEl = makeRegion('assertive');
  target?.append?.(politeEl, assertiveEl);

  const scheduleFrame = typeof schedule === 'function'
    ? schedule
    : (fn) => {
        if (typeof requestAnimationFrame === 'function') {
          return { kind: 'raf', id: requestAnimationFrame(fn) };
        }
        const id = setTimeout(fn, 0);
        id?.unref?.();
        return { kind: 'timeout', id };
      };

  const cancelFrame = typeof cancelSchedule === 'function'
    ? cancelSchedule
    : (handle) => {
        if (!handle) return;
        if (handle.kind === 'raf' && typeof cancelAnimationFrame === 'function') {
          cancelAnimationFrame(handle.id);
        } else if (handle.kind === 'timeout') {
          clearTimeout(handle.id);
        }
      };

  const channels = {
    polite: { el: politeEl, lastMessage: '', lastAt: 0, frameHandle: null, throttleTimer: null, pending: null },
    assertive: { el: assertiveEl, lastMessage: '', lastAt: 0, frameHandle: null, throttleTimer: null, pending: null },
  };

  let destroyed = false;

  const cancelPending = (ch) => {
    if (ch.frameHandle != null) {
      cancelFrame(ch.frameHandle);
      ch.frameHandle = null;
    }
    if (ch.throttleTimer != null) {
      clearTimeout(ch.throttleTimer);
      ch.throttleTimer = null;
    }
    ch.pending = null;
  };

  const commit = (ch, text, { force = false } = {}) => {
    if (destroyed) return;
    if (ch.frameHandle != null) {
      cancelFrame(ch.frameHandle);
      ch.frameHandle = null;
    }
    const needsClearAndRewrite = ch.el.textContent === text && (force || text === ch.lastMessage);
    ch.lastMessage = text;
    ch.lastAt = Date.now();
    if (needsClearAndRewrite) {
      ch.el.textContent = '';
      ch.frameHandle = scheduleFrame(() => {
        ch.frameHandle = null;
        if (!destroyed) ch.el.textContent = text;
      });
    } else {
      ch.el.textContent = text;
    }
  };

  const announce = (message, {
    politeness = 'polite',
    dedupe = false,
    throttleMs = 0,
    force = false,
  } = {}) => {
    if (destroyed) return;
    const text = message == null ? '' : String(message).trim();
    if (!text) return;
    const ch = politeness === 'assertive' ? channels.assertive : channels.polite;

    if (dedupe && !force && text === ch.lastMessage && !ch.pending) return;

    const waitMs = Number.isFinite(throttleMs) && throttleMs > 0 ? throttleMs : 0;
    if (waitMs > 0 && ch.lastAt > 0) {
      const elapsed = Date.now() - ch.lastAt;
      if (elapsed < waitMs) {
        ch.pending = { text, dedupe, force };
        if (ch.throttleTimer == null) {
          const timer = setTimeout(() => {
            ch.throttleTimer = null;
            const next = ch.pending;
            ch.pending = null;
            if (!next || destroyed) return;
            if (next.dedupe && !next.force && next.text === ch.lastMessage) return;
            commit(ch, next.text, { force: next.force });
          }, Math.max(0, waitMs - elapsed));
          timer?.unref?.();
          ch.throttleTimer = timer;
        }
        return;
      }
    }

    if (ch.throttleTimer != null) {
      clearTimeout(ch.throttleTimer);
      ch.throttleTimer = null;
      ch.pending = null;
    }
    commit(ch, text, { force });
  };

  const clear = () => {
    for (const ch of Object.values(channels)) {
      cancelPending(ch);
      ch.el.textContent = '';
      ch.lastMessage = '';
      ch.lastAt = 0;
    }
  };

  const destroy = () => {
    if (destroyed) return;
    destroyed = true;
    clear();
    politeEl.remove?.();
    assertiveEl.remove?.();
  };

  return {
    politeEl,
    assertiveEl,
    announce,
    clear,
    destroy,
  };
}

/**
 * Bind a keyboard-safe click activation listener on a button.
 * Never calls `blur()` on keyboard-initiated clicks (`event.detail === 0` or omitted).
 * When `blurOnPointer` is true, only blurs on pointer-initiated clicks (`event.detail > 0`).
 */
export function bindActionButton(button, onActivate, { preventDefault = true, blurOnPointer = false } = {}) {
  if (!button || typeof button.addEventListener !== 'function') {
    return { destroy: () => {} };
  }
  const onClick = (event) => {
    if (preventDefault) event?.preventDefault?.();
    const isPointerClick = Number(event?.detail) > 0;
    if (blurOnPointer && isPointerClick) {
      button.blur?.();
    }
    onActivate?.(event, { viaKeyboard: !isPointerClick });
  };
  button.addEventListener('click', onClick);
  return {
    destroy: () => {
      button.removeEventListener?.('click', onClick);
    },
  };
}

/**
 * Synchronize a WAI-ARIA toggle button with a stable `aria-label`, accurate `aria-pressed`,
 * optional tooltip `title` and active CSS class, and minimal-diff SVG icon swapping that
 * preserves any sibling caption or badge elements.
 */
export function syncToggleButton(button, {
  pressed = false,
  label = null,
  title = null,
  iconKey = null,
  createIcon = null,
  activeClass = null,
} = {}) {
  if (!button) return false;
  const isPressed = Boolean(pressed);
  if (label != null && label !== '') {
    setAttr(button, 'aria-label', label);
  }
  setAttr(button, 'aria-pressed', String(isPressed));
  if (title != null) {
    button.title = String(title);
  }
  if (activeClass) {
    button.classList?.toggle?.(activeClass, isPressed);
  }
  if (iconKey != null && typeof createIcon === 'function') {
    const nextKey = String(iconKey);
    if (button.dataset?.toggleIcon !== nextKey) {
      const nextIcon = createIcon(nextKey);
      if (nextIcon) {
        const existingIcon = [...(button.children ?? [])].find(
          (child) => String(child.tagName || '').toLowerCase() === 'svg'
        );
        if (existingIcon && typeof button.replaceChild === 'function') {
          button.replaceChild(nextIcon, existingIcon);
        } else if (typeof button.prepend === 'function') {
          button.prepend(nextIcon);
        } else if (typeof button.replaceChildren === 'function') {
          button.replaceChildren(nextIcon);
        }
        if (button.dataset) button.dataset.toggleIcon = nextKey;
      }
    }
  }
  return isPressed;
}

/**
 * Bind a structural group container paired with a dedicated sibling select <button type="button">,
 * syncing aria-pressed without wrapper DOM churn.
 */
export function bindSelectableGroup({
  container,
  selectButton = null,
  label = null,
  buttonLabel = null,
  selected = false,
  pressed = undefined,
} = {}) {
  if (container) {
    setAttr(container, 'role', 'group');
    removeAttr(container, 'tabindex');
    if (label != null && label !== '') setAttr(container, 'aria-label', label);
  }
  if (selectButton) {
    if (String(selectButton.tagName ?? '').toUpperCase() === 'BUTTON' && !selectButton.getAttribute?.('type')) {
      selectButton.type = 'button';
    }
    const resolvedBtnLabel = buttonLabel ?? (label != null && label !== '' ? `Select ${label}` : null);
    if (resolvedBtnLabel != null && resolvedBtnLabel !== '') {
      setAttr(selectButton, 'aria-label', resolvedBtnLabel);
    }
  }

  const sync = (next = {}) => {
    const opts = typeof next === 'boolean' ? { selected: next } : (next ?? {});
    if (container && opts.label != null && opts.label !== '') {
      setAttr(container, 'aria-label', opts.label);
    }
    if (selectButton) {
      if (opts.buttonLabel != null && opts.buttonLabel !== '') {
        setAttr(selectButton, 'aria-label', opts.buttonLabel);
      }
      const isPressed = opts.pressed !== undefined
        ? Boolean(opts.pressed)
        : (opts.selected !== undefined ? Boolean(opts.selected) : undefined);
      if (isPressed !== undefined) {
        setAttr(selectButton, 'aria-pressed', String(isPressed));
      }
    }
  };

  const initialPressed = pressed !== undefined ? Boolean(pressed) : Boolean(selected);
  if (selectButton) setAttr(selectButton, 'aria-pressed', String(initialPressed));
  return { sync };
}

function findAncestorLabel(node) {
  let current = node?.parentNode ?? null;
  while (current) {
    if (String(current.tagName ?? '').toUpperCase() === 'LABEL') return current;
    current = current.parentNode ?? null;
  }
  return null;
}

function isDescendantOf(node, ancestor) {
  if (!node || !ancestor) return false;
  let current = node.parentNode ?? null;
  while (current) {
    if (current === ancestor) return true;
    current = current.parentNode ?? null;
  }
  return false;
}

const CONTROL_LABEL_SKIP_TAGS = new Set(['INPUT', 'TEXTAREA', 'SELECT', 'BUTTON']);

function extractLabelText(node, skipNode = null) {
  if (!node || node === skipNode) return '';
  if (node.nodeType === 3) return String(node.data ?? node.nodeValue ?? node.textContent ?? '');
  if (node.hidden || node.getAttribute?.('aria-hidden') === 'true') return '';
  const tag = String(node.tagName ?? '').toUpperCase();
  if (CONTROL_LABEL_SKIP_TAGS.has(tag)) return '';
  const children = node.childNodes ?? [];
  if (!children.length) {
    return typeof node.textContent === 'string' ? node.textContent : '';
  }
  return Array.from(children, (child) => extractLabelText(child, skipNode)).join(' ').replace(/\s+/g, ' ').trim();
}

function mergeTokenListAttr(el, attrName, prevOwned, nextIds) {
  const existing = String(el.getAttribute?.(attrName) ?? '').trim().split(/\s+/).filter(Boolean);
  const prevSet = new Set(prevOwned);
  const preserved = existing.filter((id) => !prevSet.has(id));
  const merged = [...preserved];
  const nextOwned = [];
  for (const id of nextIds) {
    if (!id) continue;
    if (!merged.includes(id)) {
      merged.push(id);
      nextOwned.push(id);
    } else if (!preserved.includes(id) && !nextOwned.includes(id)) {
      nextOwned.push(id);
    }
  }
  if (merged.length) setAttr(el, attrName, merged.join(' '));
  else removeAttr(el, attrName);
  return nextOwned;
}

function resolveDescribedByIds(describedBy, idPrefix) {
  const items = Array.isArray(describedBy) ? describedBy : [describedBy];
  const ids = [];
  for (const item of items) {
    if (item == null) continue;
    if (typeof item === 'string') {
      for (const part of item.trim().split(/\s+/)) {
        if (part && !ids.includes(part)) ids.push(part);
      }
    } else if (typeof item === 'object') {
      if (!item.id) item.id = `${safeIdPart(idPrefix)}-desc-${++nextUid}`;
      const id = String(item.id).trim();
      if (id && !ids.includes(id)) ids.push(id);
    }
  }
  return ids;
}

/**
 * Associate a form control with a visible `<label>` (or non-`<label>` text element via `aria-labelledby`)
 * without overriding its accessible name (WCAG 2.2 SC 2.5.3 Label in Name, Techniques H44 & G211).
 *
 * Only strips `aria-label` when the associated label exposes non-empty text (excluding nested form/button
 * subtrees) so empty wrappers never leave controls unnamed (WCAG 4.1.2). Links unwrapped `<label>` pairs
 * via `id`/`for`, merges owned `aria-describedby`/`aria-labelledby` tokens with pre-existing IDs, and
 * attaches optional supplemental context via `aria-description` without mutating wrapper DOM.
 */
export function bindLabeledControl({
  label = undefined,
  control = null,
  description = undefined,
  describedBy = undefined,
  idPrefix = 'h3c-field',
} = {}) {
  if (!control) {
    return { sync: () => {} };
  }

  let currentLabel = label;
  let ownedDescribedBy = [];
  let ownedLabelledBy = [];

  const sync = (next = {}) => {
    const opts = next ?? {};
    if (opts.label !== undefined) {
      currentLabel = opts.label;
    }
    const targetLabel = currentLabel === undefined ? findAncestorLabel(control) : currentLabel;
    const isNativeLabel = Boolean(targetLabel) && String(targetLabel.tagName ?? '').toUpperCase() === 'LABEL';
    const hasLabelText = Boolean(targetLabel) && Boolean(extractLabelText(targetLabel, control).trim());

    if (isNativeLabel && hasLabelText) {
      if (ownedLabelledBy.length) {
        ownedLabelledBy = mergeTokenListAttr(control, 'aria-labelledby', ownedLabelledBy, []);
      }
      removeAttr(control, 'aria-label');
      if (!isDescendantOf(control, targetLabel)) {
        if (!control.id) control.id = `${safeIdPart(idPrefix)}-${++nextUid}`;
        if (targetLabel.htmlFor !== control.id) targetLabel.htmlFor = control.id;
        setAttr(targetLabel, 'for', control.id);
      }
    } else if (targetLabel && !isNativeLabel && hasLabelText) {
      if (!targetLabel.id) targetLabel.id = `${safeIdPart(idPrefix)}-label-${++nextUid}`;
      const labelId = String(targetLabel.id).trim();
      ownedLabelledBy = mergeTokenListAttr(control, 'aria-labelledby', ownedLabelledBy, labelId ? [labelId] : []);
      if (labelId) removeAttr(control, 'aria-label');
    } else if (ownedLabelledBy.length) {
      ownedLabelledBy = mergeTokenListAttr(control, 'aria-labelledby', ownedLabelledBy, []);
    }

    if (opts.description !== undefined) {
      const desc = opts.description == null ? '' : String(opts.description).trim();
      if (desc) setAttr(control, 'aria-description', desc);
      else removeAttr(control, 'aria-description');
    }

    if (opts.describedBy !== undefined) {
      const ids = resolveDescribedByIds(opts.describedBy, idPrefix);
      ownedDescribedBy = mergeTokenListAttr(control, 'aria-describedby', ownedDescribedBy, ids);
    }
  };

  sync({ label, description, describedBy });
  return { sync };
}

