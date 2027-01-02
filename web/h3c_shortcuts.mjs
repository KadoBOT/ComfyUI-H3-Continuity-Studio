// Shared keyboard shortcut metadata, unified action-ID keybinding registry, NLE presets,
// v2 preference persistence, key matching, conflict detection, and Space pass-through helpers
// for H3 Continuity Studio (WCAG 2.2 SC 2.1.4 Character Key Shortcuts & SC 2.1.1 Keyboard).

export const SHORTCUTS_PREFS_KEY = 'h3cx-shortcuts-prefs';
export const SHORTCUTS_PREFS_VERSION = 2;

export const SHORTCUT_MODES = Object.freeze(['single', 'modifier', 'off']);
export const SHORTCUT_SCOPES = Object.freeze(['studio', 'takeCompare']);

export const SHORTCUT_MODE_OPTIONS = Object.freeze([
  Object.freeze({
    id: 'single',
    label: 'Single key',
    description: 'Single-character keys (J, K, L, I, O, S, T, D, M, P, F, [, ], ,, ., ?) are active outside text fields.',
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
  toggleAudioScrub: Object.freeze({ key: 's', code: 'KeyS', requireShiftInSingle: true, modifierKey: 'u', modifierCode: 'KeyU' }),
  toggleDisable: Object.freeze({ key: 'd', code: 'KeyD', allowShiftInSingle: false }),
  marker: Object.freeze({ key: 'm', code: 'KeyM', allowShiftInSingle: false }),
  prevMarker: Object.freeze({ key: 'm', code: 'KeyM', requireShiftInSingle: true, modifierKey: 'p', modifierCode: 'KeyP' }),
  grabFrame: Object.freeze({ key: 'g', code: 'KeyG', requireShiftInSingle: true }),
  frameCapture: Object.freeze({ key: 'f', code: 'KeyF', allowShiftInSingle: false }),
  matchFrame: Object.freeze({ key: 'f', code: 'KeyF', requireShiftInSingle: true, modifierKey: 'r', modifierCode: 'KeyR' }),
  toggleTrimMode: Object.freeze({ key: 't', code: 'KeyT', allowShiftInSingle: false, modifierKey: 'y', modifierCode: 'KeyY' }),
  jumpTimecode: Object.freeze({ key: 't', code: 'KeyT', requireShiftInSingle: true }),
  openColorGrading: Object.freeze({ key: 'c', code: 'KeyC', requireShiftInSingle: true, modifierKey: '1', modifierCode: 'Digit1' }),
  toggleColorBypass: Object.freeze({ key: 'b', code: 'KeyB', requireShiftInSingle: true, modifierKey: '2', modifierCode: 'Digit2' }),
  copyColorGrade: Object.freeze({ key: 'y', code: 'KeyY', requireShiftInSingle: true, modifierKey: '3', modifierCode: 'Digit3' }),
  pasteColorGrade: Object.freeze({ key: 'v', code: 'KeyV', requireShiftInSingle: true, modifierKey: '4', modifierCode: 'Digit4' }),
  resetColorGrade: Object.freeze({ key: 'r', code: 'KeyR', requireShiftInSingle: true, modifierKey: '5', modifierCode: 'Digit5' }),
  toggleVideoScopes: Object.freeze({ key: 'w', code: 'KeyW', allowShiftInSingle: false }),
  toggleMediaPool: Object.freeze({ key: 'p', code: 'KeyP', requireShiftInSingle: true, modifierKey: 'q', modifierCode: 'KeyQ' }),
  toggleGenerationHistory: Object.freeze({ key: 'h', code: 'KeyH', requireShiftInSingle: true }),
  toggleChecklist: Object.freeze({ key: 'o', code: 'KeyO', requireShiftInSingle: true, modifierKey: 'z', modifierCode: 'KeyZ' }),
});

const CHARACTER_SHORTCUT_BY_KEY = Object.freeze(
  Object.fromEntries(
    Object.values(CHARACTER_SHORTCUTS)
      .filter((spec) => !spec.requireShiftInSingle)
      .map((spec) => [spec.key, spec]),
  ),
);

const PRINTABLE_ASCII_KEY_RE = /^[\x21-\x7e]$/;

const MODIFIER_ONLY_KEYS = new Set(['Control', 'Shift', 'Alt', 'Meta', 'AltGraph', 'CapsLock', 'NumLock', 'ScrollLock']);
const RESERVED_KEYS = new Set(['Escape', 'Tab']);
const REJECTED_RAW_KEYS = new Set(['Dead', 'Unidentified', 'Process', 'Compose']);

const SHIFTED_ASCII_EQUIVALENTS = Object.freeze({
  '1': '!', '2': '@', '3': '#', '4': '$', '5': '%', '6': '^', '7': '&', '8': '*', '9': '(', '0': ')',
  '-': '_', '=': '+', '[': '{', ']': '}', '\\': '|', ';': ':', "'": '"', ',': '<', '.': '>', '/': '?', '`': '~',
  '!': '1', '@': '2', '#': '3', '$': '4', '%': '5', '^': '6', '&': '7', '*': '8', '(': '9', ')': '0',
  '_': '-', '+': '=', '{': '[', '}': ']', '|': '\\', ':': ';', '"': "'", '<': ',', '>': '.', '?': '/', '~': '`',
});

const UNSHIFTED_ASCII_BASE = Object.freeze({
  '!': '1', '@': '2', '#': '3', '$': '4', '%': '5', '^': '6', '&': '7', '*': '8', '(': '9', ')': '0',
  '_': '-', '+': '=', '{': '[', '}': ']', '|': '\\', ':': ';', '"': "'", '<': ',', '>': '.', '?': '/', '~': '`',
});

const SHIFTED_PUNCTUATION_KEYS = new Set(Object.keys(UNSHIFTED_ASCII_BASE));

function hasOwn(obj, key) {
  return Boolean(obj && typeof key === 'string' && Object.prototype.hasOwnProperty.call(obj, key));
}

function getDefaultAction(actionId) {
  return hasOwn(DEFAULT_KEYMAP, actionId) ? DEFAULT_KEYMAP[actionId] : null;
}

const SPECIAL_KEY_LABELS = Object.freeze({
  ' ': 'Space',
  Space: 'Space',
  ArrowLeft: '←',
  ArrowRight: '→',
  ArrowUp: '↑',
  ArrowDown: '↓',
  Home: 'Home',
  End: 'End',
  PageUp: 'PageUp',
  PageDown: 'PageDown',
  Delete: 'Delete',
  Backspace: 'Backspace',
  Enter: 'Enter',
  Escape: 'Esc',
  Insert: 'Insert',
});

const CANONICAL_SPECIAL_KEYS = Object.freeze({
  ' ': ' ',
  space: ' ',
  spacebar: ' ',
  arrowleft: 'ArrowLeft',
  left: 'ArrowLeft',
  arrowright: 'ArrowRight',
  right: 'ArrowRight',
  arrowup: 'ArrowUp',
  up: 'ArrowUp',
  arrowdown: 'ArrowDown',
  down: 'ArrowDown',
  home: 'Home',
  end: 'End',
  pageup: 'PageUp',
  pagedown: 'PageDown',
  delete: 'Delete',
  del: 'Delete',
  backspace: 'Backspace',
  enter: 'Enter',
  return: 'Enter',
  escape: 'Escape',
  esc: 'Escape',
  insert: 'Insert',
});

function freezeBinding(raw) {
  if (!raw || typeof raw !== 'object') return null;
  return Object.freeze({ ...raw });
}

function freezeAction(spec) {
  const binding = freezeBinding(spec.binding);
  const altBindings = Array.isArray(spec.altBindings)
    ? Object.freeze(spec.altBindings.map((b) => freezeBinding(b)).filter(Boolean))
    : Object.freeze([]);
  return Object.freeze({
    ...spec,
    scope: spec.scope === 'takeCompare' ? 'takeCompare' : 'studio',
    remappable: spec.remappable !== false,
    binding,
    altBindings,
  });
}

// Unified action-ID keybinding registry covering all Studio and Take Compare actions.
export const DEFAULT_KEYMAP = Object.freeze({
  // --- Studio: Playback & Shuttle ---
  togglePlayback: freezeAction({
    id: 'togglePlayback',
    scope: 'studio',
    category: 'Playback & Shuttle',
    label: 'Play / Pause',
    binding: { key: ' ', code: 'Space' },
  }),
  shuttleBack: freezeAction({
    id: 'shuttleBack',
    scope: 'studio',
    category: 'Playback & Shuttle',
    label: 'Shuttle reverse (1× / 2×)',
    binding: { key: 'j', code: 'KeyJ', allowShiftInSingle: true },
  }),
  shuttleStop: freezeAction({
    id: 'shuttleStop',
    scope: 'studio',
    category: 'Playback & Shuttle',
    label: 'Pause / stop shuttle',
    binding: { key: 'k', code: 'KeyK', allowShiftInSingle: true },
  }),
  shuttleForward: freezeAction({
    id: 'shuttleForward',
    scope: 'studio',
    category: 'Playback & Shuttle',
    label: 'Shuttle forward (1× / 2×)',
    binding: { key: 'l', code: 'KeyL', allowShiftInSingle: true },
  }),
  stepPrevFrame: freezeAction({
    id: 'stepPrevFrame',
    scope: 'studio',
    category: 'Playback & Shuttle',
    label: 'Step back 1 frame',
    binding: { key: ',', altKeyChar: '<', code: 'Comma', allowShiftInSingle: false },
    altBindings: [{ key: 'ArrowLeft', code: 'ArrowLeft', allowRepeat: true }],
  }),
  stepNextFrame: freezeAction({
    id: 'stepNextFrame',
    scope: 'studio',
    category: 'Playback & Shuttle',
    label: 'Step forward 1 frame',
    binding: { key: '.', altKeyChar: '>', code: 'Period', allowShiftInSingle: false },
    altBindings: [{ key: 'ArrowRight', code: 'ArrowRight', allowRepeat: true }],
  }),
  stepPrevGrid: freezeAction({
    id: 'stepPrevGrid',
    scope: 'studio',
    category: 'Playback & Shuttle',
    label: 'Step back 17 frames (H3 latent grid)',
    binding: { key: '<', altKeyChar: ',', code: 'Comma', shift: true, requireShiftInSingle: true, allowUnshiftedExactKey: true, singleOnly: true },
    altBindings: [{ key: 'ArrowLeft', code: 'ArrowLeft', shift: true, allowRepeat: true }],
  }),
  stepNextGrid: freezeAction({
    id: 'stepNextGrid',
    scope: 'studio',
    category: 'Playback & Shuttle',
    label: 'Step forward 17 frames (H3 latent grid)',
    binding: { key: '>', altKeyChar: '.', code: 'Period', shift: true, requireShiftInSingle: true, allowUnshiftedExactKey: true, singleOnly: true },
    altBindings: [{ key: 'ArrowRight', code: 'ArrowRight', shift: true, allowRepeat: true }],
  }),
  jumpTimecode: freezeAction({
    id: 'jumpTimecode',
    scope: 'studio',
    category: 'Playback & Shuttle',
    label: 'Jump to timecode or frame',
    binding: { key: 't', code: 'KeyT', shift: true, requireShiftInSingle: true },
    altBindings: [{ key: '=', code: 'Equal', allowShiftInSingle: true, singleOnly: true }],
  }),
  jumpSequenceStart: freezeAction({
    id: 'jumpSequenceStart',
    scope: 'studio',
    category: 'Playback & Shuttle',
    label: 'Jump to sequence start',
    binding: { key: 'Home', code: 'Home' },
  }),
  jumpSequenceEnd: freezeAction({
    id: 'jumpSequenceEnd',
    scope: 'studio',
    category: 'Playback & Shuttle',
    label: 'Jump to sequence end',
    binding: { key: 'End', code: 'End' },
  }),
  toggleAudioScrub: freezeAction({
    id: 'toggleAudioScrub',
    scope: 'studio',
    category: 'Playback & Shuttle',
    label: 'Toggle audio scrubbing',
    binding: { key: 's', code: 'KeyS', shift: true, requireShiftInSingle: true, modifierKey: 'u', modifierCode: 'KeyU' },
  }),

  // --- Studio: Seam & Continuity ---
  auditionSeam: freezeAction({
    id: 'auditionSeam',
    scope: 'studio',
    category: 'Seam & Continuity',
    label: 'Audition incoming seam loop (±1.5s)',
    binding: { key: 'p', code: 'KeyP', allowShiftInSingle: false, modifierKey: 'a', modifierCode: 'KeyA' },
  }),
  prevCut: freezeAction({
    id: 'prevCut',
    scope: 'studio',
    category: 'Seam & Continuity',
    label: 'Jump to previous cut or bridge boundary',
    binding: { key: '[', altKeyChar: '{', code: 'BracketLeft', allowShiftInSingle: false },
    altBindings: [{ key: 'ArrowLeft', code: 'ArrowLeft', alt: true }],
  }),
  nextCut: freezeAction({
    id: 'nextCut',
    scope: 'studio',
    category: 'Seam & Continuity',
    label: 'Jump to next cut or bridge boundary',
    binding: { key: ']', altKeyChar: '}', code: 'BracketRight', allowShiftInSingle: false },
    altBindings: [{ key: 'ArrowRight', code: 'ArrowRight', alt: true }],
  }),
  matchFrame: freezeAction({
    id: 'matchFrame',
    scope: 'studio',
    category: 'Seam & Continuity',
    label: 'Match Frame (jump to source)',
    binding: { key: 'f', code: 'KeyF', shift: true, requireShiftInSingle: true, modifierKey: 'r', modifierCode: 'KeyR' },
  }),
  frameCapture: freezeAction({
    id: 'frameCapture',
    scope: 'studio',
    category: 'Seam & Continuity',
    label: 'Open Match & Capture popover',
    binding: { key: 'f', code: 'KeyF', allowShiftInSingle: false },
  }),
  grabFrame: freezeAction({
    id: 'grabFrame',
    scope: 'studio',
    category: 'Seam & Continuity',
    label: 'Grab current frame as PNG',
    binding: { key: 'g', code: 'KeyG', shift: true, requireShiftInSingle: true },
  }),

  // --- Studio: Editing & Patches ---
  markIn: freezeAction({
    id: 'markIn',
    scope: 'studio',
    category: 'Editing & Patches',
    label: 'Mark In at playhead',
    binding: { key: 'i', code: 'KeyI', allowShiftInSingle: false },
  }),
  markOut: freezeAction({
    id: 'markOut',
    scope: 'studio',
    category: 'Editing & Patches',
    label: 'Mark Out at playhead',
    binding: { key: 'o', code: 'KeyO', allowShiftInSingle: false },
  }),
  clearRange: freezeAction({
    id: 'clearRange',
    scope: 'studio',
    category: 'Editing & Patches',
    label: 'Clear marked In/Out range',
    binding: { key: 'x', code: 'KeyX', alt: true },
  }),
  split: freezeAction({
    id: 'split',
    scope: 'studio',
    category: 'Editing & Patches',
    label: 'Split clip at playhead',
    binding: { key: 's', code: 'KeyS', allowShiftInSingle: false },
  }),
  toggleTrimMode: freezeAction({
    id: 'toggleTrimMode',
    scope: 'studio',
    category: 'Editing & Patches',
    label: 'Toggle Trim Mode (Slip, Roll, Slide)',
    binding: { key: 't', code: 'KeyT', allowShiftInSingle: false, modifierKey: 'y', modifierCode: 'KeyY' },
  }),
  toggleDisable: freezeAction({
    id: 'toggleDisable',
    scope: 'studio',
    category: 'Editing & Patches',
    label: 'Enable or disable selected clip, audio, bridge, or patch',
    binding: { key: 'd', code: 'KeyD', allowShiftInSingle: false },
  }),
  toggleTrackLock: freezeAction({
    id: 'toggleTrackLock',
    scope: 'studio',
    category: 'Editing & Patches',
    label: 'Lock or unlock selected track',
    binding: { key: 'l', code: 'KeyL', alt: true },
    altBindings: [{ key: 'l', code: 'KeyL', alt: true, shift: true, skipInModifierMode: true }],
  }),
  marker: freezeAction({
    id: 'marker',
    scope: 'studio',
    category: 'Editing & Patches',
    label: 'Add or edit marker at playhead',
    binding: { key: 'm', code: 'KeyM', allowShiftInSingle: false },
  }),
  prevMarker: freezeAction({
    id: 'prevMarker',
    scope: 'studio',
    category: 'Editing & Patches',
    label: 'Jump to previous marker',
    binding: { key: 'm', code: 'KeyM', shift: true, requireShiftInSingle: true, modifierKey: 'p', modifierCode: 'KeyP' },
  }),
  nextMarker: freezeAction({
    id: 'nextMarker',
    scope: 'studio',
    category: 'Editing & Patches',
    label: 'Jump to next marker',
    binding: { key: 'm', code: 'KeyM', alt: true },
  }),
  copyAttributes: freezeAction({
    id: 'copyAttributes',
    scope: 'studio',
    category: 'Editing & Patches',
    label: 'Copy attributes from selected clip',
    binding: { key: 'c', code: 'KeyC', mod: true, shift: true },
  }),
  pasteAttributes: freezeAction({
    id: 'pasteAttributes',
    scope: 'studio',
    category: 'Editing & Patches',
    label: 'Paste attributes onto selected clip(s)',
    binding: { key: 'v', code: 'KeyV', mod: true, shift: true },
  }),
  openColorGrading: freezeAction({
    id: 'openColorGrading',
    scope: 'studio',
    category: 'Editing & Patches',
    label: 'Open Color Grading',
    binding: { key: 'c', code: 'KeyC', shift: true, requireShiftInSingle: true, modifierKey: '1', modifierCode: 'Digit1' },
  }),
  toggleColorBypass: freezeAction({
    id: 'toggleColorBypass',
    scope: 'studio',
    category: 'Editing & Patches',
    label: 'Toggle Color Grade bypass',
    binding: { key: 'b', code: 'KeyB', shift: true, requireShiftInSingle: true, modifierKey: '2', modifierCode: 'Digit2' },
  }),
  copyColorGrade: freezeAction({
    id: 'copyColorGrade',
    scope: 'studio',
    category: 'Editing & Patches',
    label: 'Copy Color Grade from selected clip',
    binding: { key: 'y', code: 'KeyY', shift: true, requireShiftInSingle: true, modifierKey: '3', modifierCode: 'Digit3' },
  }),
  pasteColorGrade: freezeAction({
    id: 'pasteColorGrade',
    scope: 'studio',
    category: 'Editing & Patches',
    label: 'Paste Color Grade onto selected clip',
    binding: { key: 'v', code: 'KeyV', shift: true, requireShiftInSingle: true, modifierKey: '4', modifierCode: 'Digit4' },
  }),
  resetColorGrade: freezeAction({
    id: 'resetColorGrade',
    scope: 'studio',
    category: 'Editing & Patches',
    label: 'Reset Color Grade on selected clip',
    binding: { key: 'r', code: 'KeyR', shift: true, requireShiftInSingle: true, modifierKey: '5', modifierCode: 'Digit5' },
  }),
  deleteSelected: freezeAction({
    id: 'deleteSelected',
    scope: 'studio',
    category: 'Editing & Patches',
    label: 'Ripple delete selected clip or patch',
    binding: { key: 'Delete', code: 'Delete' },
    altBindings: [{ key: 'Backspace', code: 'Backspace' }],
  }),
  liftDeleteSelected: freezeAction({
    id: 'liftDeleteSelected',
    scope: 'studio',
    category: 'Editing & Patches',
    label: 'Lift delete selected clip (keep gap)',
    binding: { key: 'Delete', code: 'Delete', shift: true },
    altBindings: [{ key: 'Backspace', code: 'Backspace', shift: true }],
  }),
  undo: freezeAction({
    id: 'undo',
    scope: 'studio',
    category: 'Editing & Patches',
    label: 'Undo timeline edit',
    binding: { key: 'z', code: 'KeyZ', mod: true },
  }),
  redo: freezeAction({
    id: 'redo',
    scope: 'studio',
    category: 'Editing & Patches',
    label: 'Redo timeline edit',
    binding: { key: 'z', code: 'KeyZ', mod: true, shift: true },
    altBindings: [{ key: 'y', code: 'KeyY', mod: true }],
  }),

  // --- Studio: Project & View ---
  toggleVideoScopes: freezeAction({
    id: 'toggleVideoScopes',
    scope: 'studio',
    category: 'Project & View',
    label: 'Toggle Video Scopes',
    binding: { key: 'w', code: 'KeyW', allowShiftInSingle: false },
  }),
  toggleMediaPool: freezeAction({
    id: 'toggleMediaPool',
    scope: 'studio',
    category: 'Project & View',
    label: 'Toggle Media Pool drawer',
    binding: { key: 'p', code: 'KeyP', shift: true, requireShiftInSingle: true, modifierKey: 'q', modifierCode: 'KeyQ' },
  }),
  toggleGenerationHistory: freezeAction({
    id: 'toggleGenerationHistory',
    scope: 'studio',
    category: 'Project & View',
    label: 'Toggle Generation History drawer',
    binding: { key: 'h', code: 'KeyH', shift: true, requireShiftInSingle: true },
  }),
  toggleChecklist: freezeAction({
    id: 'toggleChecklist',
    scope: 'studio',
    category: 'Project & View',
    label: 'Toggle First-Sequence Checklist',
    binding: { key: 'o', code: 'KeyO', shift: true, requireShiftInSingle: true, modifierKey: 'z', modifierCode: 'KeyZ' },
  }),
  openProjectLibrary: freezeAction({
    id: 'openProjectLibrary',
    scope: 'studio',
    category: 'Project & View',
    label: 'Open Project Library',
    binding: { key: 'k', code: 'KeyK', mod: true },
  }),
  searchTimeline: freezeAction({
    id: 'searchTimeline',
    scope: 'studio',
    category: 'Project & View',
    label: 'Search timeline clips & markers / Edit Index',
    binding: { key: 'f', code: 'KeyF', mod: true },
  }),
  help: freezeAction({
    id: 'help',
    scope: 'studio',
    category: 'Project & View',
    label: 'Open or close keyboard shortcuts & command palette',
    binding: { key: '?', altKeyChar: '/', code: 'Slash', allowShiftInSingle: true },
    altBindings: [{ key: '/', code: 'Slash', mod: true }],
  }),
  commandPalette: freezeAction({
    id: 'commandPalette',
    scope: 'studio',
    category: 'Project & View',
    label: 'Open command palette',
    binding: { key: '/', code: 'Slash', mod: true },
    remappable: false,
  }),
  closeStudio: freezeAction({
    id: 'closeStudio',
    scope: 'studio',
    category: 'Project & View',
    label: 'Clear multi-selection / Close Studio',
    binding: { key: 'Escape', code: 'Escape' },
    remappable: false,
  }),

  // --- Take Compare (14 character actions + Space & Alt+X) ---
  tcTogglePlay: freezeAction({
    id: 'tcTogglePlay',
    scope: 'takeCompare',
    category: 'Take Compare Playback',
    label: 'Play / Pause comparison',
    binding: { key: ' ', code: 'Space' },
  }),
  tcStepPrevFrame: freezeAction({
    id: 'tcStepPrevFrame',
    scope: 'takeCompare',
    category: 'Take Compare Playback',
    label: 'Step back 1 frame',
    binding: { key: ',', altKeyChar: '<', code: 'Comma', allowShiftInSingle: false },
    altBindings: [{ key: 'ArrowLeft', code: 'ArrowLeft', allowRepeat: true }],
  }),
  tcStepNextFrame: freezeAction({
    id: 'tcStepNextFrame',
    scope: 'takeCompare',
    category: 'Take Compare Playback',
    label: 'Step forward 1 frame',
    binding: { key: '.', altKeyChar: '>', code: 'Period', allowShiftInSingle: false },
    altBindings: [{ key: 'ArrowRight', code: 'ArrowRight', allowRepeat: true }],
  }),
  tcStepPrevGrid: freezeAction({
    id: 'tcStepPrevGrid',
    scope: 'takeCompare',
    category: 'Take Compare Playback',
    label: 'Step back 17 frames (H3 latent grid)',
    binding: { key: '<', altKeyChar: ',', code: 'Comma', shift: true, requireShiftInSingle: true, allowUnshiftedExactKey: true, singleOnly: true },
    altBindings: [{ key: 'ArrowLeft', code: 'ArrowLeft', shift: true, allowRepeat: true }],
  }),
  tcStepNextGrid: freezeAction({
    id: 'tcStepNextGrid',
    scope: 'takeCompare',
    category: 'Take Compare Playback',
    label: 'Step forward 17 frames (H3 latent grid)',
    binding: { key: '>', altKeyChar: '.', code: 'Period', shift: true, requireShiftInSingle: true, allowUnshiftedExactKey: true, singleOnly: true },
    altBindings: [{ key: 'ArrowRight', code: 'ArrowRight', shift: true, allowRepeat: true }],
  }),
  tcToggleLoop: freezeAction({
    id: 'tcToggleLoop',
    scope: 'takeCompare',
    category: 'Take Compare Playback',
    label: 'Toggle loop playback',
    binding: { key: 'l', code: 'KeyL', allowShiftInSingle: false },
  }),
  tcToggleLeadIn: freezeAction({
    id: 'tcToggleLeadIn',
    scope: 'takeCompare',
    category: 'Take Compare Playback',
    label: 'Toggle lead-in preview',
    binding: { key: 'p', code: 'KeyP', allowShiftInSingle: false, modifierKey: 'a', modifierCode: 'KeyA' },
  }),
  tcToggleMute: freezeAction({
    id: 'tcToggleMute',
    scope: 'takeCompare',
    category: 'Take Compare Playback',
    label: 'Toggle mute / audio A',
    binding: { key: 'm', code: 'KeyM', allowShiftInSingle: false },
  }),
  tcFlipAB: freezeAction({
    id: 'tcFlipAB',
    scope: 'takeCompare',
    category: 'Take Compare View & Marking',
    label: 'Flip A / B',
    binding: { key: 'f', code: 'KeyF', allowShiftInSingle: false },
  }),
  tcSwapAB: freezeAction({
    id: 'tcSwapAB',
    scope: 'takeCompare',
    category: 'Take Compare View & Marking',
    label: 'Swap A and B takes',
    binding: { key: 's', code: 'KeyS', allowShiftInSingle: false },
  }),
  tcModeSide: freezeAction({
    id: 'tcModeSide',
    scope: 'takeCompare',
    category: 'Take Compare View & Marking',
    label: 'Side-by-side compare mode',
    binding: { key: '1', altKeyChar: '!', code: 'Digit1', allowShiftInSingle: false },
  }),
  tcModeWipe: freezeAction({
    id: 'tcModeWipe',
    scope: 'takeCompare',
    category: 'Take Compare View & Marking',
    label: 'Wipe curtain compare mode',
    binding: { key: '2', altKeyChar: '@', code: 'Digit2', allowShiftInSingle: false },
  }),
  tcModeFlip: freezeAction({
    id: 'tcModeFlip',
    scope: 'takeCompare',
    category: 'Take Compare View & Marking',
    label: 'Flip compare mode',
    binding: { key: '3', altKeyChar: '#', code: 'Digit3', allowShiftInSingle: false },
  }),
  tcMarkIn: freezeAction({
    id: 'tcMarkIn',
    scope: 'takeCompare',
    category: 'Take Compare View & Marking',
    label: 'Mark In point',
    binding: { key: 'i', code: 'KeyI', allowShiftInSingle: false },
  }),
  tcMarkOut: freezeAction({
    id: 'tcMarkOut',
    scope: 'takeCompare',
    category: 'Take Compare View & Marking',
    label: 'Mark Out point',
    binding: { key: 'o', code: 'KeyO', allowShiftInSingle: false },
  }),
  tcClearRange: freezeAction({
    id: 'tcClearRange',
    scope: 'takeCompare',
    category: 'Take Compare View & Marking',
    label: 'Clear marked In/Out range',
    binding: { key: 'x', code: 'KeyX', alt: true },
  }),
});

export const DEFAULT_PRESET_ID = 'h3-default';

// Declarative NLE keymap presets overriding only actions whose bindings differ from DEFAULT_KEYMAP.
export const KEYMAP_PRESETS = Object.freeze({
  'h3-default': Object.freeze({
    id: 'h3-default',
    label: 'H3 Default',
    description: 'Default H3 Continuity Studio keymap.',
    overrides: Object.freeze({}),
  }),
  'davinci-resolve': Object.freeze({
    id: 'davinci-resolve',
    label: 'DaVinci Resolve',
    description: 'DaVinci Resolve Edit page conventions (B blade split, Up/Down cuts, F match frame, / play around).',
    overrides: Object.freeze({
      split: freezeBinding({ key: 'b', code: 'KeyB' }),
      prevCut: freezeBinding({ key: 'ArrowUp', code: 'ArrowUp' }),
      nextCut: freezeBinding({ key: 'ArrowDown', code: 'ArrowDown' }),
      prevMarker: freezeBinding({ key: 'ArrowUp', code: 'ArrowUp', shift: true }),
      nextMarker: freezeBinding({ key: 'ArrowDown', code: 'ArrowDown', shift: true }),
      auditionSeam: freezeBinding({ key: '/', altKeyChar: '?', code: 'Slash', modifierKey: 'a', modifierCode: 'KeyA' }),
      matchFrame: freezeBinding({ key: 'f', code: 'KeyF' }),
      frameCapture: freezeBinding({ key: 'f', code: 'KeyF', shift: true, requireShiftInSingle: true, modifierKey: 'r', modifierCode: 'KeyR' }),
      pasteAttributes: freezeBinding({ key: 'v', code: 'KeyV', alt: true }),
    }),
  }),
  'premiere-pro': Object.freeze({
    id: 'premiere-pro',
    label: 'Premiere Pro',
    description: 'Adobe Premiere Pro conventions (C razor split, Up/Down edits, Shift+E disable, F match frame).',
    overrides: Object.freeze({
      split: freezeBinding({ key: 'c', code: 'KeyC' }),
      prevCut: freezeBinding({ key: 'ArrowUp', code: 'ArrowUp' }),
      nextCut: freezeBinding({ key: 'ArrowDown', code: 'ArrowDown' }),
      prevMarker: freezeBinding({ key: 'm', code: 'KeyM', mod: true, shift: true }),
      nextMarker: freezeBinding({ key: 'm', code: 'KeyM', shift: true, requireShiftInSingle: true, modifierKey: 'n', modifierCode: 'KeyN' }),
      toggleDisable: freezeBinding({ key: 'e', code: 'KeyE', shift: true, requireShiftInSingle: true }),
      matchFrame: freezeBinding({ key: 'f', code: 'KeyF' }),
      frameCapture: freezeBinding({ key: 'f', code: 'KeyF', shift: true, requireShiftInSingle: true, modifierKey: 'r', modifierCode: 'KeyR' }),
      clearRange: freezeBinding({ key: 'x', code: 'KeyX', mod: true, shift: true }),
      pasteAttributes: freezeBinding({ key: 'v', code: 'KeyV', mod: true, alt: true }),
    }),
  }),
  'final-cut-pro': Object.freeze({
    id: 'final-cut-pro',
    label: 'Final Cut Pro',
    description: 'Final Cut Pro conventions (B blade split, V enable/disable, ; / \' prev/next edit, Ctrl/Cmd+P timecode).',
    overrides: Object.freeze({
      split: freezeBinding({ key: 'b', code: 'KeyB' }),
      toggleDisable: freezeBinding({ key: 'v', code: 'KeyV' }),
      prevCut: freezeBinding({ key: ';', altKeyChar: ':', code: 'Semicolon' }),
      nextCut: freezeBinding({ key: "'", altKeyChar: '"', code: 'Quote' }),
      prevMarker: freezeBinding({ key: ';', code: 'Semicolon', mod: true }),
      nextMarker: freezeBinding({ key: "'", code: 'Quote', mod: true }),
      jumpTimecode: freezeBinding({ key: 'p', code: 'KeyP', mod: true }),
    }),
  }),
});

export const KEYMAP_PRESET_IDS = Object.freeze(Object.keys(KEYMAP_PRESETS));

export const KEYMAP_PRESET_OPTIONS = Object.freeze(
  KEYMAP_PRESET_IDS.map((id) => Object.freeze({
    id,
    label: KEYMAP_PRESETS[id].label,
    description: KEYMAP_PRESETS[id].description,
  })),
);

// Single source of truth for legacy Studio shortcut summary table.
export const STUDIO_SHORTCUTS = Object.freeze([
  Object.freeze({
    category: 'Playback and Shuttle',
    items: Object.freeze([
      Object.freeze({ keys: Object.freeze(['Space']), action: 'togglePlayback', description: 'Play or pause timeline playback' }),
      Object.freeze({ keys: Object.freeze(['J']), characterKey: true, action: 'shuttleBack', description: 'Shuttle backward (tap repeatedly to speed up)' }),
      Object.freeze({ keys: Object.freeze(['K']), characterKey: true, action: 'shuttleStop', description: 'Stop or pause shuttle playback' }),
      Object.freeze({ keys: Object.freeze(['L']), characterKey: true, action: 'shuttleForward', description: 'Shuttle forward (tap repeatedly to speed up)' }),
      Object.freeze({ keys: Object.freeze(['Shift', 'S']), modifierKeys: Object.freeze(['Alt', 'Shift', 'U']), characterKey: true, action: 'toggleAudioScrub', description: 'Toggle audio scrubbing while paused' }),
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
      Object.freeze({ keys: Object.freeze(['Alt', 'X']), action: 'clearRange', description: 'Clear marked In / Out range' }),
      Object.freeze({ keys: Object.freeze(['S']), characterKey: true, action: 'split', description: 'Split clip at playhead' }),
      Object.freeze({ keys: Object.freeze(['T']), modifierKeys: Object.freeze(['Alt', 'Shift', 'Y']), characterKey: true, action: 'toggleTrimMode', description: 'Toggle Trim Mode (Slip, Roll, Slide) in Expanded Timeline' }),
      Object.freeze({ keys: Object.freeze(['D']), characterKey: true, action: 'toggleDisable', description: 'Enable or disable selected clip, audio clip, bridge, or patch' }),
      Object.freeze({ keys: Object.freeze(['Alt', 'L']), altKeys: Object.freeze(['Alt', 'Shift', 'L']), action: 'toggleTrackLock', description: 'Lock or unlock selected track' }),
      Object.freeze({ keys: Object.freeze(['M']), characterKey: true, action: 'marker', description: 'Add or edit marker at playhead' }),
      Object.freeze({ keys: Object.freeze(['Shift', 'M']), modifierKeys: Object.freeze(['Alt', 'Shift', 'P']), characterKey: true, action: 'prevMarker', description: 'Jump to previous marker' }),
      Object.freeze({ keys: Object.freeze(['Alt', 'M']), action: 'nextMarker', description: 'Jump to next marker' }),
      Object.freeze({ keys: Object.freeze(['F']), characterKey: true, action: 'frameCapture', description: 'Open Match Frame & Capture popover' }),
      Object.freeze({ keys: Object.freeze(['Shift', 'F']), modifierKeys: Object.freeze(['Alt', 'Shift', 'R']), characterKey: true, action: 'matchFrame', description: 'Match Frame (jump to underlying Clip, Bridge, or Patch source)' }),
      Object.freeze({ keys: Object.freeze(['Shift', 'G']), characterKey: true, action: 'grabFrame', description: 'Grab current frame as PNG' }),
      Object.freeze({ keys: Object.freeze(['Ctrl/Cmd', 'Shift', 'C']), action: 'copyAttributes', description: 'Copy attributes from selected clip' }),
      Object.freeze({ keys: Object.freeze(['Ctrl/Cmd', 'Shift', 'V']), action: 'pasteAttributes', description: 'Paste attributes onto selected clip(s)' }),
      Object.freeze({ keys: Object.freeze(['Shift', 'C']), modifierKeys: Object.freeze(['Alt', 'Shift', '1']), characterKey: true, action: 'openColorGrading', description: 'Open Color Grading tab in Inspector' }),
      Object.freeze({ keys: Object.freeze(['Shift', 'B']), modifierKeys: Object.freeze(['Alt', 'Shift', '2']), characterKey: true, action: 'toggleColorBypass', description: 'Toggle Color Grade bypass on selected clip' }),
      Object.freeze({ keys: Object.freeze(['Shift', 'Y']), modifierKeys: Object.freeze(['Alt', 'Shift', '3']), characterKey: true, action: 'copyColorGrade', description: 'Copy Color Grade from selected clip' }),
      Object.freeze({ keys: Object.freeze(['Shift', 'V']), modifierKeys: Object.freeze(['Alt', 'Shift', '4']), characterKey: true, action: 'pasteColorGrade', description: 'Paste copied Color Grade onto selected clip' }),
      Object.freeze({ keys: Object.freeze(['Shift', 'R']), modifierKeys: Object.freeze(['Alt', 'Shift', '5']), characterKey: true, action: 'resetColorGrade', description: 'Reset Color Grade on selected clip' }),
      Object.freeze({ keys: Object.freeze(['Delete']), altKeys: Object.freeze(['Backspace']), action: 'deleteSelected', description: 'Ripple delete selected clip, bridge, or patch' }),
      Object.freeze({ keys: Object.freeze(['Shift', 'Delete']), altKeys: Object.freeze(['Shift', 'Backspace']), action: 'liftDeleteSelected', description: 'Lift delete selected clip (leave gap)' }),
    ]),
  }),
  Object.freeze({
    category: 'History and Workspace',
    items: Object.freeze([
      Object.freeze({ keys: Object.freeze(['Ctrl/Cmd', 'Z']), action: 'undo', description: 'Undo last Timeline edit' }),
      Object.freeze({ keys: Object.freeze(['Ctrl/Cmd', 'Shift', 'Z']), altKeys: Object.freeze(['Ctrl/Cmd', 'Y']), action: 'redo', description: 'Redo undone edit' }),
      Object.freeze({ keys: Object.freeze(['Ctrl/Cmd', 'F']), action: 'searchTimeline', description: 'Search timeline clips & markers / open Edit Index' }),
      Object.freeze({ keys: Object.freeze(['W']), characterKey: true, action: 'toggleVideoScopes', description: 'Toggle live Video Scopes drawer' }),
      Object.freeze({ keys: Object.freeze(['Shift', 'P']), modifierKeys: Object.freeze(['Alt', 'Shift', 'Q']), characterKey: true, action: 'toggleMediaPool', description: 'Toggle Media Pool drawer' }),
      Object.freeze({ keys: Object.freeze(['Shift', 'H']), characterKey: true, action: 'toggleGenerationHistory', description: 'Toggle Generation History drawer' }),
      Object.freeze({ keys: Object.freeze(['Shift', 'O']), modifierKeys: Object.freeze(['Alt', 'Shift', 'Z']), characterKey: true, action: 'toggleChecklist', description: 'Toggle First-Sequence Checklist' }),
      Object.freeze({ keys: Object.freeze(['Ctrl/Cmd', 'K']), action: 'openProjectLibrary', description: 'Open project library' }),
      Object.freeze({ keys: Object.freeze(['Esc']), action: 'closeStudio', description: 'Dismiss modal or popover, leave field, clear multi-selection, exit view, or close Studio' }),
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

export function normalizePresetId(presetId) {
  return typeof presetId === 'string' && Object.prototype.hasOwnProperty.call(KEYMAP_PRESETS, presetId)
    ? presetId
    : DEFAULT_PRESET_ID;
}

function normalizeBindingKey(rawKey) {
  if (typeof rawKey !== 'string' || !rawKey.length) return '';
  if (rawKey === ' ') return ' ';
  const trimmed = rawKey.trim();
  if (!trimmed || REJECTED_RAW_KEYS.has(trimmed)) return '';
  const lower = trimmed.toLowerCase();
  if (Object.prototype.hasOwnProperty.call(CANONICAL_SPECIAL_KEYS, lower)) {
    return CANONICAL_SPECIAL_KEYS[lower];
  }
  if (/^f([1-9]|1[0-2])$/i.test(trimmed)) {
    return trimmed.toUpperCase();
  }
  if (trimmed.length === 1 && !/[\x00-\x1f\x7f]/.test(trimmed)) {
    return trimmed.toLowerCase();
  }
  return '';
}

export function isCharacterBinding(binding) {
  if (!binding || typeof binding !== 'object' || typeof binding.key !== 'string') return false;
  if (binding.mod || binding.alt) return false;
  return binding.key.length === 1 && binding.key !== ' ';
}

export function sanitizeBinding(raw) {
  if (raw === null) return null;
  if (!raw || typeof raw !== 'object') return undefined;
  const key = normalizeBindingKey(raw.key);
  if (!key || MODIFIER_ONLY_KEYS.has(key) || RESERVED_KEYS.has(key)) return undefined;
  const mod = Boolean(raw.mod || raw.ctrl || raw.meta);
  const alt = Boolean(raw.alt);
  const isUnmodifiedShiftedPunct = !mod && !alt && SHIFTED_PUNCTUATION_KEYS.has(key);
  const shift = Boolean(raw.shift || raw.requireShiftInSingle || isUnmodifiedShiftedPunct);
  const code = typeof raw.code === 'string' && raw.code.trim() ? raw.code.trim() : '';
  const out = { key };
  if (code) out.code = code;
  if (mod) out.mod = true;
  if (alt) out.alt = true;
  if (shift) out.shift = true;
  if (raw.allowUnshiftedExactKey || isUnmodifiedShiftedPunct) out.allowUnshiftedExactKey = true;
  return out;
}

export function bindingSignature(binding) {
  if (!binding || typeof binding !== 'object' || !binding.key) return '';
  const key = normalizeBindingKey(binding.key);
  if (!key) return '';
  const mod = Boolean(binding.mod || binding.ctrl || binding.meta);
  const alt = Boolean(binding.alt);
  const shift = Boolean(binding.shift || binding.requireShiftInSingle);
  const parts = [];
  if (mod) parts.push('mod');
  if (alt) parts.push('alt');
  if (shift && !['?', '<', '>'].includes(key)) parts.push('shift');
  parts.push(key === ' ' ? 'space' : key.toLowerCase());
  return parts.join('+');
}

function modifierModeSignature(binding) {
  if (!binding || typeof binding !== 'object' || !binding.key) return '';
  if (binding.skipInModifierMode) return '';
  if (isCharacterBinding(binding)) {
    if (binding.singleOnly) return '';
    const modKey = normalizeBindingKey(binding.modifierKey ?? binding.key);
    if (!modKey) return '';
    const canonical = hasOwn(UNSHIFTED_ASCII_BASE, modKey) ? UNSHIFTED_ASCII_BASE[modKey] : modKey.toLowerCase();
    return `alt+shift+${canonical}`;
  }
  return bindingSignature(binding);
}

export function bindingsEqual(a, b) {
  if (a === null && b === null) return true;
  if (!a || !b) return false;
  return bindingSignature(a) === bindingSignature(b);
}

export function normalizeShortcutPrefs(raw) {
  const mode = normalizeShortcutMode(raw?.mode);
  const presetId = normalizePresetId(raw?.presetId);
  const overrides = {};
  if (raw?.overrides && typeof raw.overrides === 'object' && !Array.isArray(raw.overrides)) {
    for (const [actionId, rawBinding] of Object.entries(raw.overrides)) {
      const action = getDefaultAction(actionId);
      if (!action || action.remappable === false) continue;
      if (rawBinding === null) {
        overrides[actionId] = null;
        continue;
      }
      const clean = sanitizeBinding(rawBinding);
      if (clean) overrides[actionId] = clean;
    }
  }
  return {
    version: SHORTCUTS_PREFS_VERSION,
    mode,
    presetId,
    overrides,
  };
}

export function resolvePrefsInput(prefsOrMode) {
  if (prefsOrMode && typeof prefsOrMode === 'object') {
    return normalizeShortcutPrefs(prefsOrMode);
  }
  return {
    version: SHORTCUTS_PREFS_VERSION,
    mode: normalizeShortcutMode(prefsOrMode),
    presetId: DEFAULT_PRESET_ID,
    overrides: {},
  };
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
  return normalizeShortcutPrefs(saved);
}

export function saveShortcutPrefs(prefs, storage = undefined) {
  const normalized = normalizeShortcutPrefs(prefs);
  try {
    const targetStorage = storage === undefined ? defaultStorage() : storage;
    targetStorage?.setItem?.(SHORTCUTS_PREFS_KEY, JSON.stringify(normalized));
  } catch {
    /* storage may be unavailable */
  }
  return normalized;
}

export function exportKeymapJson(prefs) {
  const normalized = normalizeShortcutPrefs(prefs);
  return JSON.stringify(
    {
      version: SHORTCUTS_PREFS_VERSION,
      presetId: normalized.presetId,
      mode: normalized.mode,
      overrides: normalized.overrides,
    },
    null,
    2,
  );
}

export function parseKeymapJson(rawText, { fallbackMode = 'single' } = {}) {
  let parsed;
  try {
    parsed = typeof rawText === 'string' ? JSON.parse(rawText) : rawText;
  } catch {
    return { ok: false, error: 'Invalid JSON file.' };
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    return { ok: false, error: 'Keymap JSON must be an object.' };
  }
  const hasPreset = typeof parsed.presetId === 'string' && Object.prototype.hasOwnProperty.call(KEYMAP_PRESETS, parsed.presetId);
  const hasOverrides = parsed.overrides && typeof parsed.overrides === 'object' && !Array.isArray(parsed.overrides);
  const hasMode = typeof parsed.mode === 'string' && SHORTCUT_MODES.includes(parsed.mode);
  if (!hasPreset && !hasOverrides && !hasMode) {
    return { ok: false, error: 'Keymap JSON does not contain a valid presetId, overrides, or mode.' };
  }
  const normalized = normalizeShortcutPrefs({
    mode: hasMode ? parsed.mode : fallbackMode,
    presetId: hasPreset ? parsed.presetId : DEFAULT_PRESET_ID,
    overrides: hasOverrides ? parsed.overrides : {},
  });
  return { ok: true, prefs: normalized };
}

export function getPresetBinding(actionId, presetId = DEFAULT_PRESET_ID) {
  const action = getDefaultAction(actionId);
  if (!action) return null;
  const preset = KEYMAP_PRESETS[normalizePresetId(presetId)];
  if (preset?.overrides && Object.prototype.hasOwnProperty.call(preset.overrides, actionId)) {
    return preset.overrides[actionId];
  }
  return action.binding;
}

export function getEffectiveBinding(actionId, prefsOrMode = undefined) {
  const action = getDefaultAction(actionId);
  if (!action) {
    return { action: null, binding: null, altBindings: [], source: 'missing', isCustomized: false };
  }
  const prefs = resolvePrefsInput(prefsOrMode);
  const presetBinding = getPresetBinding(actionId, prefs.presetId);
  const hasOverride = action.remappable !== false
    && Object.prototype.hasOwnProperty.call(prefs.overrides, actionId);
  const binding = hasOverride ? prefs.overrides[actionId] : presetBinding;
  const isCustomized = hasOverride && !bindingsEqual(binding, presetBinding);
  const source = binding === null
    ? 'unbound'
    : (isCustomized ? 'override' : (presetBinding !== action.binding ? 'preset' : 'default'));
  const altBindings = binding === null
    ? []
    : (isCustomized ? action.altBindings.filter((b) => !isCharacterBinding(b)) : action.altBindings);
  return {
    action,
    binding,
    altBindings,
    source,
    isCustomized,
  };
}

export function hasCustomOverrides(prefs) {
  const normalized = resolvePrefsInput(prefs);
  return Object.keys(normalized.overrides).some((actionId) => getEffectiveBinding(actionId, normalized).isCustomized);
}

export function findBindingConflicts(actionId, candidateBinding, prefsOrMode = undefined, scope = undefined) {
  if (!candidateBinding) return [];
  const sig = bindingSignature(candidateBinding);
  if (!sig) return [];
  const prefs = resolvePrefsInput(prefsOrMode);
  const modSig = prefs.mode === 'modifier' ? modifierModeSignature(candidateBinding) : '';
  const targetScope = scope ?? getDefaultAction(actionId)?.scope ?? 'studio';
  const conflicts = [];
  for (const action of Object.values(DEFAULT_KEYMAP)) {
    if (action.id === actionId || action.scope !== targetScope) continue;
    // `commandPalette` (`Ctrl+/`) is an always-active alias of `help`; avoid self-shadowing `help`.
    if ((actionId === 'help' && action.id === 'commandPalette') || (actionId === 'commandPalette' && action.id === 'help')) {
      continue;
    }
    const { binding } = getEffectiveBinding(action.id, prefs);
    if (!binding) continue;
    const samePrimary = bindingSignature(binding) === sig;
    const sameModifier = Boolean(modSig && modifierModeSignature(binding) === modSig);
    if (samePrimary || sameModifier) {
      conflicts.push({
        actionId: action.id,
        label: action.label,
        scope: action.scope,
        remappable: action.remappable !== false,
      });
    }
  }
  return conflicts;
}

export function bindingFromKeyboardEvent(event) {
  if (!event || event.isComposing) return null;
  const rawKey = String(event.key ?? '');
  if (!rawKey || REJECTED_RAW_KEYS.has(rawKey) || MODIFIER_ONLY_KEYS.has(rawKey) || RESERVED_KEYS.has(rawKey)) return null;
  const mod = Boolean(event.ctrlKey || event.metaKey);
  const alt = Boolean(event.altKey);
  const shift = Boolean(event.shiftKey);
  let key = normalizeBindingKey(rawKey);
  const code = typeof event.code === 'string' ? event.code : '';
  // Recover base ASCII key when Alt/Option composes a non-ASCII character (e.g. macOS Option+X -> '≈').
  if ((alt || mod) && key && !PRINTABLE_ASCII_KEY_RE.test(key) && key.length === 1 && /^Key([A-Z])$/.test(code)) {
    key = code.slice(3).toLowerCase();
  } else if ((alt || mod) && key && !PRINTABLE_ASCII_KEY_RE.test(key) && key.length === 1 && /^Digit([0-9])$/.test(code)) {
    key = code.slice(5);
  }
  if (!key || MODIFIER_ONLY_KEYS.has(key) || RESERVED_KEYS.has(key)) return null;
  const out = { key };
  if (code) out.code = code;
  if (mod) out.mod = true;
  if (alt) out.alt = true;
  if (shift) out.shift = true;
  if (!mod && !alt && SHIFTED_PUNCTUATION_KEYS.has(key)) {
    out.shift = true;
    out.allowUnshiftedExactKey = true;
  }
  return out;
}

function keyDisplayLabel(key) {
  if (!key) return '';
  if (Object.prototype.hasOwnProperty.call(SPECIAL_KEY_LABELS, key)) {
    return SPECIAL_KEY_LABELS[key];
  }
  if (key.length === 1 && /^[a-z]$/.test(key)) {
    return key.toUpperCase();
  }
  return key;
}

export function formatBindingKeys(binding, mode = 'single') {
  if (!binding || !binding.key) {
    return { keys: [], disabled: false, unbound: true };
  }
  const normalizedMode = normalizeShortcutMode(mode);
  if (binding.skipInModifierMode && normalizedMode === 'modifier') {
    return { keys: [], disabled: true, unbound: false };
  }
  const isChar = isCharacterBinding(binding);
  if (isChar) {
    if (normalizedMode === 'off' || (normalizedMode === 'modifier' && binding.singleOnly)) {
      return { keys: [], disabled: true, unbound: false };
    }
    if (normalizedMode === 'modifier') {
      const modKey = binding.modifierKey ?? binding.key;
      return {
        keys: ['Alt', 'Shift', keyDisplayLabel(modKey)],
        disabled: false,
        unbound: false,
      };
    }
    const keys = [];
    if ((binding.shift || binding.requireShiftInSingle) && !['?', '<', '>'].includes(binding.key)) {
      keys.push('Shift');
    }
    keys.push(keyDisplayLabel(binding.key));
    return { keys, disabled: false, unbound: false };
  }

  const keys = [];
  if (binding.mod) keys.push('Ctrl');
  if (binding.alt) keys.push('Alt');
  if (binding.shift && !['?', '<', '>'].includes(binding.key)) keys.push('Shift');
  keys.push(keyDisplayLabel(binding.key));
  return { keys, disabled: false, unbound: false };
}

export function formatActionCombos(actionId, prefsOrMode = undefined) {
  const prefs = resolvePrefsInput(prefsOrMode);
  const { binding, altBindings, isCustomized } = getEffectiveBinding(actionId, prefs);
  if (binding === null) {
    return { combos: [], shortcutDisabled: false, unbound: true, isCustomized };
  }
  const primary = formatBindingKeys(binding, prefs.mode);
  const combos = [];
  const seen = new Set();
  if (!primary.disabled && primary.keys.length) {
    combos.push(primary.keys);
    seen.add(primary.keys.join('+'));
  }
  for (const alt of altBindings) {
    const formattedAlt = formatBindingKeys(alt, prefs.mode);
    if (!formattedAlt.disabled && formattedAlt.keys.length) {
      // Avoid listing the '=' alias badge in the modal to keep existing display concise.
      if (actionId === 'jumpTimecode' && alt.key === '=') continue;
      const keyStr = formattedAlt.keys.join('+');
      if (seen.has(keyStr)) continue;
      seen.add(keyStr);
      combos.push(formattedAlt.keys);
    }
  }
  return {
    combos,
    shortcutDisabled: Boolean(primary.disabled && combos.length === 0),
    unbound: false,
    isCustomized,
  };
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

  const lowerActionKey = typeof actionOrKey === 'string' ? actionOrKey.toLowerCase() : '';
  const spec = typeof actionOrKey === 'string'
    ? (hasOwn(CHARACTER_SHORTCUTS, actionOrKey)
      ? CHARACTER_SHORTCUTS[actionOrKey]
      : (hasOwn(CHARACTER_SHORTCUT_BY_KEY, lowerActionKey) ? CHARACTER_SHORTCUT_BY_KEY[lowerActionKey] : null))
    : actionOrKey;
  if (!spec) return false;

  const lower = String(event.key ?? '').toLowerCase();

  if (normalizedMode === 'modifier') {
    if (spec.singleOnly) return false;
    if (!event.altKey || !event.shiftKey) return false;
    const modKey = String(spec.modifierKey ?? spec.key ?? '').toLowerCase();
    const modCode = spec.modifierCode ?? spec.code;
    if (lower === modKey) return true;
    if (!spec.modifierKey && spec.altKeyChar && lower === String(spec.altKeyChar).toLowerCase()) return true;
    if (hasOwn(SHIFTED_ASCII_EQUIVALENTS, modKey) && lower === SHIFTED_ASCII_EQUIVALENTS[modKey]) return true;
    // Restrict event.code fallback to non-ASCII / composed / dead event.key values
    // (e.g. macOS Option+Shift symbols) so non-QWERTY layouts (Dvorak/Colemak/AZERTY/QWERTZ) never misfire.
    if (modCode && event.code === modCode && !PRINTABLE_ASCII_KEY_RE.test(lower)) return true;
    return false;
  }

  // Default 'single' mode
  if (event.altKey) return false;
  if (spec.requireShiftInSingle || spec.shift) {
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

function matchesSingleBinding(event, binding, mode = 'single', { allowRepeat = false } = {}) {
  if (!event || !binding || !binding.key) return false;
  if (event.repeat && !allowRepeat && !binding.allowRepeat) return false;
  if (binding.skipInModifierMode && normalizeShortcutMode(mode) === 'modifier') return false;

  if (isCharacterBinding(binding)) {
    return matchesCharacterShortcut(event, binding, mode);
  }

  const wantMod = Boolean(binding.mod);
  const wantAlt = Boolean(binding.alt);
  const wantShift = Boolean(binding.shift);
  const hasMod = Boolean(event.ctrlKey || event.metaKey);

  if (hasMod !== wantMod) return false;
  if (Boolean(event.altKey) !== wantAlt) return false;
  if (Boolean(event.shiftKey) !== wantShift) return false;

  const rawKey = String(event.key ?? '');
  if (binding.key === ' ') {
    return rawKey === ' ' || event.code === 'Space';
  }
  if (binding.key.length > 1) {
    return rawKey === binding.key || (Boolean(binding.code) && event.code === binding.code);
  }

  const lower = rawKey.toLowerCase();
  const targetKey = binding.key.toLowerCase();
  if (lower === targetKey) return true;
  // Preserve PRINTABLE_ASCII_KEY_RE guard so event.code fallback applies only to composed/dead keys.
  if (binding.code && event.code === binding.code && !PRINTABLE_ASCII_KEY_RE.test(lower)) return true;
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

export function matchesActionShortcut(event, actionId, prefsOrMode = undefined, scope = undefined, options = {}) {
  if (!event || !actionId) return false;
  const action = getDefaultAction(actionId);
  if (!action) return false;
  if (scope && action.scope !== scope) return false;

  const prefs = resolvePrefsInput(prefsOrMode);
  const { binding, altBindings } = getEffectiveBinding(actionId, prefs);
  if (binding && matchesSingleBinding(event, binding, prefs.mode, options)) {
    return true;
  }
  for (const alt of altBindings) {
    if (matchesSingleBinding(event, alt, prefs.mode, options)) {
      // Do not fire an altBinding if another action in the same scope explicitly claims that exact key combo.
      const claimed = findBindingConflicts(actionId, alt, prefs, action.scope).length > 0;
      if (!claimed) return true;
    }
  }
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

export function formatShortcutHint(action, prefsOrMode = 'single') {
  if (typeof action === 'string' && hasOwn(DEFAULT_KEYMAP, action)) {
    const prefs = resolvePrefsInput(prefsOrMode);
    const { binding } = getEffectiveBinding(action, prefs);
    if (!binding) return '';
    const formatted = formatBindingKeys(binding, prefs.mode);
    return formatted.disabled || !formatted.keys?.length ? '' : formatted.keys.join('+');
  }
  const mode = typeof prefsOrMode === 'object' ? normalizeShortcutMode(prefsOrMode?.mode) : prefsOrMode;
  const item = typeof action === 'string'
    ? (hasOwn(STUDIO_SHORTCUT_BY_ACTION, action) ? STUDIO_SHORTCUT_BY_ACTION[action] : null)
    : action;
  if (!item) return '';
  const formatted = formatShortcutItemKeys(item, mode);
  return formatted.disabled || !formatted.keys?.length ? '' : formatted.keys.join('+');
}

export function formatLabelWithShortcut(baseText, action, prefsOrMode = 'single') {
  const base = String(baseText ?? '');
  const hint = formatShortcutHint(action, prefsOrMode);
  return hint ? `${base} (${hint})` : base;
}

export function shortcutsButtonLabel(prefsOrMode = 'single') {
  const prefs = resolvePrefsInput(prefsOrMode);
  const hint = formatShortcutHint('help', prefs);
  if (prefs.mode === 'off' && !hint) return 'Keyboard shortcuts (character shortcuts off)';
  if (!hint) return 'Keyboard shortcuts (Ctrl+/)';
  return `Keyboard shortcuts (${hint})`;
}

export function shortcutsDialogNote(prefsOrMode = 'single') {
  const prefs = resolvePrefsInput(prefsOrMode);
  const helpHint = formatShortcutHint('help', prefs);
  if (prefs.mode === 'modifier') {
    const openKey = helpHint || 'Alt+Shift+?';
    return `Character shortcuts require Alt+Shift outside text inputs and modal dialogs. Open or close with ${openKey}, Ctrl+/, or Esc.`;
  }
  if (prefs.mode === 'off') {
    return 'Single-character shortcuts are off. Space, Arrow keys, Home/End, Delete, Ctrl/Cmd, Alt+X, Alt+M, Alt+L, and Esc stay active. Press Ctrl+/ or Esc to close.';
  }
  const openKey = helpHint || '?';
  return `Shortcuts are active outside text inputs and modal dialogs. Open or close anytime with ${openKey}, Ctrl+/, or Esc.`;
}

export function shortcutModeAnnouncement(mode = 'single') {
  const normalizedMode = normalizeShortcutMode(mode);
  if (normalizedMode === 'modifier') return 'Character shortcuts set to Require Alt+Shift.';
  if (normalizedMode === 'off') return 'Character shortcuts turned off.';
  return 'Character shortcuts set to Single key.';
}
