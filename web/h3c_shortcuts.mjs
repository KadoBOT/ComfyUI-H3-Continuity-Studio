// Shared keyboard shortcut metadata, mode persistence, key matching, and Space pass-through helpers
// for H3 Continuity Studio (WCAG 2.2 SC 2.1.4 Character Key Shortcuts & SC 2.1.1 Keyboard).

export const SHORTCUTS_PREFS_KEY = 'h3cx-shortcuts-prefs';

export const SHORTCUT_MODES = Object.freeze(['single', 'modifier', 'off']);

export const SHORTCUT_MODE_OPTIONS = Object.freeze([
  Object.freeze({
    id: 'single',
    label: 'Single key',
    description: 'Single-character keys (J, K, L, I, O, S, D, M, P, F, [, ], ,, ., ?) are active outside text fields.',
  }),
  Object.freeze({
    id: 'modifier',
    label: 'Require Alt+Shift',
    description: 'Require Alt+Shift with character shortcuts to prevent accidental edits.',
  }),
  Object.freeze({
    id: 'off',
    label: 'Off',
    description: 'Disable single-character shortcuts; Space, Arrows, Home/End, Delete, Ctrl/Cmd, Alt+X, Alt+M, Alt+L, and Esc stay active.',
  }),
]);

export const CHARACTER_SHORTCUTS = Object.freeze({
  help: Object.freeze({ key: '?', altKeyChar: '/', code: 'Slash', allowShiftInSingle: true }),
  shuttleBack: Object.freeze({ key: 'j', code: 'KeyJ', allowShiftInSingle: true }),
  shuttleStop: Object.freeze({ key: 'k', code: 'KeyK', allowShiftInSingle: true }),
  shuttleForward: Object.freeze({ key: 'l', code: 'KeyL', allowShiftInSingle: true }),
  stepPrevFrame: Object.freeze({ key: ',', altKeyChar: '<', code: 'Comma', allowShiftInSingle: false }),
  stepNextFrame: Object.freeze({ key: '.', altKeyChar: '>', code: 'Period', allowShiftInSingle: false }),
  stepPrevGrid: Object.freeze({ key: '<', altKeyChar: ',', code: 'Comma', requireShiftInSingle: true, allowUnshiftedExactKey: true, singleOnly: true }),
  stepNextGrid: Object.freeze({ key: '>', altKeyChar: '.', code: 'Period', requireShiftInSingle: true, allowUnshiftedExactKey: true, singleOnly: true }),
  prevCut: Object.freeze({ key: '[', altKeyChar: '{', code: 'BracketLeft', allowShiftInSingle: false }),
  nextCut: Object.freeze({ key: ']', altKeyChar: '}', code: 'BracketRight', allowShiftInSingle: false }),
  auditionSeam: Object.freeze({ key: 'p', code: 'KeyP', allowShiftInSingle: false, modifierKey: 'a', modifierCode: 'KeyA' }),
  markIn: Object.freeze({ key: 'i', code: 'KeyI', allowShiftInSingle: false }),
  markOut: Object.freeze({ key: 'o', code: 'KeyO', allowShiftInSingle: false }),
  split: Object.freeze({ key: 's', code: 'KeyS', allowShiftInSingle: false }),
  toggleDisable: Object.freeze({ key: 'd', code: 'KeyD', allowShiftInSingle: false }),
  marker: Object.freeze({ key: 'm', code: 'KeyM', allowShiftInSingle: false }),
  prevMarker: Object.freeze({ key: 'm', code: 'KeyM', requireShiftInSingle: true, modifierKey: 'p', modifierCode: 'KeyP' }),
  grabFrame: Object.freeze({ key: 'g', code: 'KeyG', requireShiftInSingle: true }),
  frameCapture: Object.freeze({ key: 'f', code: 'KeyF', allowShiftInSingle: false }),
  matchFrame: Object.freeze({ key: 'f', code: 'KeyF', requireShiftInSingle: true, modifierKey: 'r', modifierCode: 'KeyR' }),
  jumpTimecode: Object.freeze({ key: 't', code: 'KeyT', requireShiftInSingle: true }),
});

const CHARACTER_SHORTCUT_BY_KEY = Object.freeze(
  Object.fromEntries(
    Object.values(CHARACTER_SHORTCUTS)
      .filter((spec) => !spec.requireShiftInSingle)
      .map((spec) => [spec.key, spec]),
  ),
);

const PRINTABLE_ASCII_KEY_RE = /^[\x21-\x7e]$/;

// Single source of truth for keyboard shortcuts handled by Studio.key().
export const STUDIO_SHORTCUTS = Object.freeze([
  Object.freeze({
    category: 'Playback and Shuttle',
    items: Object.freeze([
      Object.freeze({ keys: Object.freeze(['Space']), description: 'Play or pause timeline playback' }),
      Object.freeze({ keys: Object.freeze(['J']), characterKey: true, action: 'shuttleBack', description: 'Shuttle backward (tap repeatedly to speed up)' }),
      Object.freeze({ keys: Object.freeze(['K']), characterKey: true, action: 'shuttleStop', description: 'Stop or pause shuttle playback' }),
      Object.freeze({ keys: Object.freeze(['L']), characterKey: true, action: 'shuttleForward', description: 'Shuttle forward (tap repeatedly to speed up)' }),
    ]),
  }),
  Object.freeze({
    category: 'Navigation and 17-Frame Stepping',
    items: Object.freeze([
      Object.freeze({ keys: Object.freeze(['←']), description: 'Step backward 1 frame' }),
      Object.freeze({ keys: Object.freeze(['→']), description: 'Step forward 1 frame' }),
      Object.freeze({ keys: Object.freeze(['Shift', '←']), description: 'Jump backward 17 frames (H3 frame grid)' }),
      Object.freeze({ keys: Object.freeze(['Shift', '→']), description: 'Jump forward 17 frames (H3 frame grid)' }),
      Object.freeze({ keys: Object.freeze([',']), characterKey: true, action: 'stepPrevFrame', description: 'Step backward 1 frame (character key)' }),
      Object.freeze({ keys: Object.freeze(['.']), characterKey: true, action: 'stepNextFrame', description: 'Step forward 1 frame (character key)' }),
      Object.freeze({ keys: Object.freeze(['<']), characterKey: true, singleOnly: true, action: 'stepPrevGrid', description: 'Jump backward 17 frames (character key)' }),
      Object.freeze({ keys: Object.freeze(['>']), characterKey: true, singleOnly: true, action: 'stepNextGrid', description: 'Jump forward 17 frames (character key)' }),
      Object.freeze({ keys: Object.freeze(['[']), altKeys: Object.freeze(['Alt', '←']), characterKey: true, action: 'prevCut', description: 'Jump to previous cut or bridge boundary' }),
      Object.freeze({ keys: Object.freeze([']']), altKeys: Object.freeze(['Alt', '→']), characterKey: true, action: 'nextCut', description: 'Jump to next cut or bridge boundary' }),
      Object.freeze({ keys: Object.freeze(['P']), modifierKeys: Object.freeze(['Alt', 'Shift', 'A']), characterKey: true, action: 'auditionSeam', description: 'Audition incoming seam loop (±1.5s)' }),
      Object.freeze({ keys: Object.freeze(['Shift', 'T']), characterKey: true, action: 'jumpTimecode', description: 'Jump to timecode or frame' }),
    ]),
  }),
  Object.freeze({
    category: 'Editing and Marking',
    items: Object.freeze([
      Object.freeze({ keys: Object.freeze(['I']), characterKey: true, action: 'markIn', description: 'Mark In point at playhead' }),
      Object.freeze({ keys: Object.freeze(['O']), characterKey: true, action: 'markOut', description: 'Mark Out point at playhead' }),
      Object.freeze({ keys: Object.freeze(['Alt', 'X']), description: 'Clear marked In / Out range' }),
      Object.freeze({ keys: Object.freeze(['S']), characterKey: true, action: 'split', description: 'Split clip at playhead' }),
      Object.freeze({ keys: Object.freeze(['D']), characterKey: true, action: 'toggleDisable', description: 'Enable or disable selected clip, audio clip, bridge, or patch' }),
      Object.freeze({ keys: Object.freeze(['Alt', 'L']), altKeys: Object.freeze(['Alt', 'Shift', 'L']), description: 'Lock or unlock selected track' }),
      Object.freeze({ keys: Object.freeze(['M']), characterKey: true, action: 'marker', description: 'Add or edit marker at playhead' }),
      Object.freeze({ keys: Object.freeze(['Shift', 'M']), modifierKeys: Object.freeze(['Alt', 'Shift', 'P']), characterKey: true, action: 'prevMarker', description: 'Jump to previous marker' }),
      Object.freeze({ keys: Object.freeze(['Alt', 'M']), description: 'Jump to next marker' }),
      Object.freeze({ keys: Object.freeze(['F']), characterKey: true, action: 'frameCapture', description: 'Open Match Frame & Capture popover' }),
      Object.freeze({ keys: Object.freeze(['Shift', 'F']), modifierKeys: Object.freeze(['Alt', 'Shift', 'R']), characterKey: true, action: 'matchFrame', description: 'Match Frame (jump to underlying Clip, Bridge, or Patch source)' }),
      Object.freeze({ keys: Object.freeze(['Shift', 'G']), characterKey: true, action: 'grabFrame', description: 'Grab current frame as PNG' }),
      Object.freeze({ keys: Object.freeze(['Ctrl/Cmd', 'Shift', 'C']), description: 'Copy attributes from selected clip' }),
      Object.freeze({ keys: Object.freeze(['Ctrl/Cmd', 'Shift', 'V']), description: 'Paste attributes onto selected clip(s)' }),
      Object.freeze({ keys: Object.freeze(['Delete']), altKeys: Object.freeze(['Backspace']), description: 'Ripple delete selected clip, bridge, or patch' }),
      Object.freeze({ keys: Object.freeze(['Shift', 'Delete']), altKeys: Object.freeze(['Shift', 'Backspace']), description: 'Lift delete selected clip (leave gap)' }),
    ]),
  }),
  Object.freeze({
    category: 'History and Workspace',
    items: Object.freeze([
      Object.freeze({ keys: Object.freeze(['Ctrl/Cmd', 'Z']), description: 'Undo last Timeline edit' }),
      Object.freeze({ keys: Object.freeze(['Ctrl/Cmd', 'Shift', 'Z']), altKeys: Object.freeze(['Ctrl/Cmd', 'Y']), description: 'Redo undone edit' }),
      Object.freeze({ keys: Object.freeze(['Ctrl/Cmd', 'F']), description: 'Search timeline clips & markers / open Edit Index' }),
      Object.freeze({ keys: Object.freeze(['Ctrl/Cmd', 'K']), description: 'Open project library' }),
      Object.freeze({ keys: Object.freeze(['Esc']), description: 'Dismiss modal or popover, leave field, clear multi-selection, exit view, or close Studio' }),
    ]),
  }),
  Object.freeze({
    category: 'Help',
    items: Object.freeze([
      Object.freeze({ keys: Object.freeze(['?']), characterKey: true, action: 'help', description: 'Open or close keyboard shortcuts' }),
    ]),
  }),
]);

const STUDIO_SHORTCUT_BY_ACTION = Object.freeze(
  Object.fromEntries(
    STUDIO_SHORTCUTS.flatMap((group) => group.items)
      .filter((item) => item.action)
      .map((item) => [item.action, item]),
  ),
);

const NATIVE_SPACE_ROLES = new Set([
  'button',
  'tab',
  'menuitem',
  'menuitemcheckbox',
  'menuitemradio',
  'option',
  'checkbox',
  'radio',
  'switch',
  'link',
]);

function defaultStorage() {
  try {
    return typeof localStorage !== 'undefined' ? localStorage : null;
  } catch {
    return null;
  }
}

function hasClass(node, className) {
  if (!node || typeof node !== 'object') return false;
  const cl = node.classList;
  if (cl && typeof cl.contains === 'function' && cl.contains(className)) return true;
  const raw = typeof node.className === 'string' ? node.className : '';
  return raw ? new RegExp(`(?:^|\\s)${className}(?:\\s|$)`).test(raw) : false;
}

export function normalizeShortcutMode(mode) {
  return SHORTCUT_MODES.includes(mode) ? mode : 'single';
}

export function loadShortcutPrefs(storage = undefined) {
  let saved = null;
  try {
    const targetStorage = storage === undefined ? defaultStorage() : storage;
    const raw = targetStorage?.getItem?.(SHORTCUTS_PREFS_KEY);
    saved = raw ? JSON.parse(raw) : null;
  } catch {
    saved = null;
  }
  return {
    mode: normalizeShortcutMode(saved?.mode),
  };
}

export function saveShortcutPrefs(prefs, storage = undefined) {
  const normalized = { mode: normalizeShortcutMode(prefs?.mode) };
  try {
    const targetStorage = storage === undefined ? defaultStorage() : storage;
    targetStorage?.setItem?.(SHORTCUTS_PREFS_KEY, JSON.stringify(normalized));
  } catch {
    /* storage may be unavailable */
  }
  return normalized;
}

// Strict input-focus guard for NLE keyboard shortcuts (INPUT|TEXTAREA|SELECT or contenteditable).
export function isEditableTarget(node) {
  let cur = node;
  while (cur && typeof cur === 'object') {
    const tag = String(cur.tagName || '').toUpperCase();
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true;
    if (cur.isContentEditable === true) return true;
    const ce = typeof cur.getAttribute === 'function' ? cur.getAttribute('contenteditable') : null;
    if (ce != null && String(ce).toLowerCase() !== 'false') return true;
    cur = cur.parentNode;
  }
  return false;
}

// Targeted playback-scrubber guard: matches ONLY playback range scrubbers
// (.h3csp-scrubber, .h3ccmp-scrubber, [data-playback-scrubber]) so Space and J/K/L
// stay responsive after scrubbing while non-scrubber range sliders remain strictly protected.
export function isPlaybackScrubber(node) {
  if (!node || typeof node !== 'object') return false;
  const tag = String(node.tagName || '').toUpperCase();
  if (tag !== 'INPUT') return false;
  const type = String(node.type ?? node.getAttribute?.('type') ?? '').toLowerCase();
  if (type !== 'range') return false;
  if (hasClass(node, 'h3csp-scrubber') || hasClass(node, 'h3ccmp-scrubber')) return true;
  const attr = typeof node.getAttribute === 'function' ? node.getAttribute('data-playback-scrubber') : null;
  if (attr != null) return String(attr).toLowerCase() !== 'false';
  if (node.dataset && Object.prototype.hasOwnProperty.call(node.dataset, 'playbackScrubber')) {
    return String(node.dataset.playbackScrubber ?? '').toLowerCase() !== 'false';
  }
  return false;
}

function isTimelineClipFocusTarget(node) {
  if (!node || typeof node !== 'object') return false;
  const tag = String(node.tagName || '').toUpperCase();
  if (tag === 'DIV') {
    return hasClass(node, 'h3ct-track-clip') || hasClass(node, 'h3ct-box');
  }
  if (tag === 'BUTTON') {
    return hasClass(node, 'h3ct-box-select') || hasClass(node, 'h3cet-clip-select');
  }
  return false;
}

// Native <Space> passes through on buttons, links, inputs, selects, summaries, and interactive ARIA widgets,
// while timeline clip focus targets (.h3ct-track-clip, .h3ct-box, .h3ct-box-select, .h3cet-clip-select)
// and playback range scrubbers keep Space-to-play behavior.
export function shouldNativeSpacePassThrough(node) {
  if (!node || typeof node !== 'object') return false;
  if (isTimelineClipFocusTarget(node) || isPlaybackScrubber(node)) return false;
  const tag = String(node.tagName || '').toUpperCase();
  if (tag === 'BUTTON' || tag === 'A' || tag === 'SELECT' || tag === 'SUMMARY' || tag === 'INPUT') return true;
  const role = typeof node.getAttribute === 'function' ? String(node.getAttribute('role') || '').trim().toLowerCase() : '';
  if (role && NATIVE_SPACE_ROLES.has(role)) return true;
  return false;
}

export function matchesCharacterShortcut(event, actionOrKey, mode = 'single') {
  if (!event || event.repeat) return false;
  const normalizedMode = normalizeShortcutMode(mode);
  if (normalizedMode === 'off') return false;
  if (event.ctrlKey || event.metaKey) return false;

  const spec = typeof actionOrKey === 'string'
    ? (CHARACTER_SHORTCUTS[actionOrKey] ?? CHARACTER_SHORTCUT_BY_KEY[actionOrKey.toLowerCase()] ?? null)
    : actionOrKey;
  if (!spec) return false;

  const lower = String(event.key ?? '').toLowerCase();

  if (normalizedMode === 'modifier') {
    if (spec.singleOnly) return false;
    if (!event.altKey || !event.shiftKey) return false;
    const modKey = spec.modifierKey ?? spec.key;
    const modCode = spec.modifierCode ?? spec.code;
    if (lower === modKey) return true;
    if (!spec.modifierKey && spec.altKeyChar && lower === spec.altKeyChar) return true;
    // Restrict event.code fallback to non-ASCII / composed / dead event.key values
    // (e.g. macOS Option+Shift symbols) so non-QWERTY layouts (Dvorak/Colemak/AZERTY/QWERTZ) never misfire.
    if (modCode && event.code === modCode && !PRINTABLE_ASCII_KEY_RE.test(lower)) return true;
    return false;
  }

  // Default 'single' mode
  if (event.altKey) return false;
  if (spec.requireShiftInSingle) {
    if (!event.shiftKey) {
      return Boolean(spec.allowUnshiftedExactKey && lower === spec.key);
    }
    if (lower === spec.key) return true;
    if (spec.altKeyChar && lower === spec.altKeyChar) return true;
    if (spec.code && event.code === spec.code && !PRINTABLE_ASCII_KEY_RE.test(lower)) return true;
    return false;
  }
  if (!spec.allowShiftInSingle && event.shiftKey) return false;
  return lower === spec.key;
}

export function matchesAltShortcut(event, key, code = '') {
  if (!event || event.repeat) return false;
  if (!event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return false;
  const targetKey = String(key ?? '').toLowerCase();
  if (!targetKey) return false;
  const lower = String(event.key ?? '').toLowerCase();
  if (lower === targetKey) return true;
  if (code && event.code === code && !PRINTABLE_ASCII_KEY_RE.test(lower)) return true;
  return false;
}

export function matchesTrackLockShortcut(event, mode = 'single') {
  if (!event || event.repeat) return false;
  if (!event.altKey || event.ctrlKey || event.metaKey) return false;
  if (!event.shiftKey) return matchesAltShortcut(event, 'l', 'KeyL');
  // In 'modifier' mode, Alt+Shift+L is reserved for shuttleForward (L).
  if (normalizeShortcutMode(mode) === 'modifier') return false;
  const lower = String(event.key ?? '').toLowerCase();
  if (lower === 'l') return true;
  if (event.code === 'KeyL' && !PRINTABLE_ASCII_KEY_RE.test(lower)) return true;
  return false;
}

export function formatShortcutItemKeys(item, mode = 'single') {
  const normalizedMode = normalizeShortcutMode(mode);
  if (!item?.characterKey) {
    return {
      keys: item?.keys ?? [],
      altKeys: item?.altKeys ?? null,
      disabled: false,
    };
  }
  if (normalizedMode === 'off' || (normalizedMode === 'modifier' && item.singleOnly)) {
    return {
      keys: [],
      altKeys: null,
      disabled: true,
    };
  }
  if (normalizedMode === 'modifier') {
    if (Array.isArray(item.modifierKeys) && item.modifierKeys.length) {
      return {
        keys: item.modifierKeys,
        altKeys: null,
        disabled: false,
      };
    }
    const baseKeys = item.keys.filter((k) => k !== 'Shift');
    return {
      keys: ['Alt', 'Shift', ...baseKeys],
      altKeys: null,
      disabled: false,
    };
  }
  return {
    keys: item.keys,
    altKeys: null,
    disabled: false,
  };
}

export function formatShortcutHint(action, mode = 'single') {
  const item = typeof action === 'string' ? (STUDIO_SHORTCUT_BY_ACTION[action] ?? null) : action;
  if (!item) return '';
  const formatted = formatShortcutItemKeys(item, mode);
  return formatted.disabled || !formatted.keys?.length ? '' : formatted.keys.join('+');
}

export function formatLabelWithShortcut(baseText, action, mode = 'single') {
  const base = String(baseText ?? '');
  const hint = formatShortcutHint(action, mode);
  return hint ? `${base} (${hint})` : base;
}

export function shortcutsButtonLabel(mode = 'single') {
  const normalizedMode = normalizeShortcutMode(mode);
  if (normalizedMode === 'modifier') return 'Keyboard shortcuts (Alt+Shift+?)';
  if (normalizedMode === 'off') return 'Keyboard shortcuts (character shortcuts off)';
  return 'Keyboard shortcuts (?)';
}

export function shortcutsDialogNote(mode = 'single') {
  const normalizedMode = normalizeShortcutMode(mode);
  if (normalizedMode === 'modifier') {
    return 'Character shortcuts require Alt+Shift outside text inputs and modal dialogs. Open or close with Alt+Shift+?, Ctrl+/, or Esc.';
  }
  if (normalizedMode === 'off') {
    return 'Single-character shortcuts are off. Space, Arrow keys, Home/End, Delete, Ctrl/Cmd, Alt+X, Alt+M, Alt+L, and Esc stay active. Press Ctrl+/ or Esc to close.';
  }
  return 'Shortcuts are active outside text inputs and modal dialogs. Open or close anytime with ?, Ctrl+/, or Esc.';
}

export function shortcutModeAnnouncement(mode = 'single') {
  const normalizedMode = normalizeShortcutMode(mode);
  if (normalizedMode === 'modifier') return 'Character shortcuts set to Require Alt+Shift.';
  if (normalizedMode === 'off') return 'Character shortcuts turned off.';
  return 'Character shortcuts set to Single key.';
}
