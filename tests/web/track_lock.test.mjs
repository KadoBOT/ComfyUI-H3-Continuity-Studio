import test from 'node:test';
import assert from 'node:assert/strict';
import { findAll, installDom } from './fake_dom.mjs';

import * as tracks from '../../web/h3c_tracks.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
import { placeClip, TrackEditor } from '../../web/h3c_track_editor.mjs';
import { createAudioLaneControls, applyAudioLaneMixClasses, toggleAudioTrackLock } from '../../web/h3c_audio_mix_overlay.mjs';
import { removeAudioClip } from '../../web/h3c_audio_lanes.mjs';
import { matchesCharacterShortcut, matchesTrackLockShortcut, STUDIO_SHORTCUTS } from '../../web/h3c_shortcuts.mjs';

function makeMultitrackState() {
  return {
    version: 1,
    requires: ['video-tracks-1'],
    tracks: [
      { id: 'v1', type: 'video', name: 'Video 1' },
      { id: 'v2', type: 'video', name: 'Video 2' },
      { id: 'a1', type: 'audio', name: 'Audio 1' },
      { id: 't1', type: 'text', name: 'Text 1' },
    ],
    prompt: '',
    boxes: [
      { id: 'b1', track: 'v1', start: 0, frames: 48, exact: true, cut: true, prompt: 'clip 1', seed: 1, first: '', last: '' },
      { id: 'b2', track: 'v1', start: 48, frames: 48, exact: true, cut: true, prompt: 'clip 2', seed: 2, first: '', last: '' },
      { id: 'b3', track: 'v2', start: 0, frames: 48, exact: true, cut: true, prompt: 'clip 3', seed: 3, first: '', last: '' },
    ],
    audio_clips: [
      { track: 'a1', slot: 'audio4', file: 'voice.wav', start: 0, source_start: 0, duration: 4, source_duration: 6, locked: true },
    ],
    text_lanes: [
      { track: 't1', attachment: { cues: [{ start: 0, end: 1, text: 'hello' }], source_start: 0, start: 0 } },
    ],
  };
}

test('track.locked schema validation accepts boolean, rejects non-boolean, and omits false on serialize', () => {
  const state = makeMultitrackState();
  assert.doesNotThrow(() => tracks.validate(state));
  assert.equal(tracks.isTrackLocked(state, 'v1'), false);

  tracks.setTrackLocked(state, 'v1', true);
  assert.equal(state.tracks[0].locked, true);
  assert.equal(tracks.isTrackLocked(state, 'v1'), true);
  assert.doesNotThrow(() => tracks.validate(state));

  // Serialization preserves locked: true and omits locked when false
  const serializedLocked = JSON.parse(model.serialize(state));
  assert.equal(serializedLocked.tracks[0].locked, true);
  assert.equal('locked' in serializedLocked.tracks[1], false);

  // Explicit false is omitted on serialize and via setTrackLocked(..., false)
  state.tracks[1].locked = false;
  assert.doesNotThrow(() => tracks.validate(state));
  const serializedWithFalse = JSON.parse(model.serialize(state));
  assert.equal('locked' in serializedWithFalse.tracks[1], false);

  tracks.setTrackLocked(state, 'v1', false);
  assert.equal('locked' in state.tracks[0], false);

  // Reject non-boolean locked values
  for (const bad of ['true', 1, 0, null, {}]) {
    const invalid = structuredClone(state);
    invalid.tracks[0].locked = bad;
    assert.throws(() => tracks.validate(invalid), /track locked must be a boolean/i);
  }
});

test('locked tracks block removeTrack, placeClip, trimClip, slipClip, slideSeam, splitClipAt, setClipRetime, and removeBox', () => {
  const state = makeMultitrackState();
  tracks.setTrackLocked(state, 'v1', true);
  tracks.setTrackLocked(state, 'a1', true);

  assert.throws(() => tracks.removeTrack(state, 'v1'), /Video 1 is locked/i);
  assert.throws(() => tracks.removeTrack(state, 'a1'), /Audio 1 is locked/i);

  // Moving a clip on a locked track or onto a locked track is blocked
  assert.throws(() => placeClip(state, 'b1', 'v1', 10), /Video 1 is locked/i);
  assert.throws(() => placeClip(state, 'b1', 'v2', 96), /Video 1 is locked/i);
  assert.throws(() => placeClip(state, 'b3', 'v1', 120), /Video 1 is locked/i);

  // Moving a clip on an unlocked track still works
  assert.doesNotThrow(() => placeClip(state, 'b3', 'v2', 24));
  assert.equal(state.boxes.find((b) => b.id === 'b3').start, 24);

  // Model mutations on locked track v1 are blocked
  assert.throws(() => model.trimClip(state, 0, { trim_in: 4 }), /Video 1 is locked/i);
  assert.throws(() => model.slipClip(state, 0, 2), /Video 1 is locked/i);
  assert.throws(() => model.slideSeam(state, 0, 1, 2), /Video 1 is locked/i);
  assert.throws(() => model.splitClipAt(state, 0, 24), /Video 1 is locked/i);
  assert.throws(() => model.setClipRetime(state, 0, { speed: 2 }), /Video 1 is locked/i);
  assert.throws(() => model.removeBox(state, 0, 22), /Video 1 is locked/i);

  // Unlocking allows mutations again
  tracks.setTrackLocked(state, 'v1', false);
  assert.doesNotThrow(() => placeClip(state, 'b1', 'v1', 0));
  assert.doesNotThrow(() => model.trimClip(state, 0, { trim_in: 4 }));
});

test('Classic TrackEditor renders lock toggle buttons, updates aria-pressed & is-locked, and blocks locked track edits', () => {
  installDom();
  const toasts = [];
  const state = makeMultitrackState();
  const editor = {
    state,
    selected: 0,
    selectedIds: new Set(['b1']),
    readOnly: [],
    laneEl: document.createElement('div'),
    audioLanes: {
      header: document.createElement('div'),
      textLane: document.createElement('div'),
      lanes: document.createElement('div'),
      clips: state.audio_clips,
      upload: { click() {} },
      textUpload: { click() {} },
      renderText: () => {},
      selectText: () => {},
    },
    host: {
      context: () => 22,
      connected: () => ({ images: [], audios: [], videos: [] }),
      showToast: (m) => toasts.push(m),
      showUndoToast: (m) => toasts.push(m),
      undoStep: () => {},
    },
    box: () => editor.state.boxes[editor.selected],
    statusOf: () => ({}),
    connectedSets: () => ({}),
    describe: () => ({ problems: [], warnings: [], label: 'Clip', mode: 'Cut' }),
    commit: () => {},
    inspectClip: () => {},
  };

  const te = new TrackEditor(editor);
  te.expanded = true;
  te.render(120);

  const v1LockBtn = findAll(te.rows, (n) => n.dataset?.trackLock === 'v1')[0];
  assert.ok(v1LockBtn, 'Video 1 header renders a track lock button');
  assert.equal(v1LockBtn.getAttribute('aria-pressed'), 'false');

  // Click lock button -> locks Video 1
  v1LockBtn.click();
  assert.equal(tracks.isTrackLocked(editor.state, 'v1'), true);
  te.render(120);

  const v1Row = findAll(te.rows, (n) => n.dataset?.track === 'v1')[0];
  assert.equal(v1Row.classList.contains('is-locked'), true, 'Locked video row gets is-locked class');
  const v1LockAfter = findAll(te.rows, (n) => n.dataset?.trackLock === 'v1')[0];
  assert.equal(v1LockAfter.getAttribute('aria-pressed'), 'true');
  assert.equal(v1LockAfter.classList.contains('is-active'), true);

  // Deleting a locked lane is blocked and shows feedback
  te.removeLane('v1');
  assert.ok(editor.state.tracks.some((t) => t.id === 'v1'), 'Locked track cannot be deleted');
  assert.match(toasts.at(-1) ?? '', /Video 1 is locked/i);

  // Deleting selected clip on locked track is blocked
  const delOk = te.deleteSelected({ ids: ['b1'] });
  assert.equal(delOk, false);
  assert.ok(editor.state.boxes.some((b) => b.id === 'b1'));

  // Text track also has a lock toggle
  const t1LockBtn = findAll(te.rows, (n) => n.dataset?.trackLock === 't1')[0];
  assert.ok(t1LockBtn, 'Text 1 header renders a track lock button');
  t1LockBtn.click();
  assert.equal(tracks.isTrackLocked(editor.state, 't1'), true);
});

test('Audio track lock controls keep clip.locked (sequence clock) and Mute/Solo independent', () => {
  installDom();
  const state = makeMultitrackState();
  const toasts = [];
  const editor = {
    state,
    readOnly: [],
    host: { undoStep: () => {}, showToast: (m) => toasts.push(m) },
    commit: () => {},
  };

  // audio_clips[0].locked is true (sequence-clock sync), but track a1 is NOT edit-locked
  assert.equal(state.audio_clips[0].locked, true);
  assert.equal(tracks.isTrackLocked(state, 'a1'), false);

  let toggledSlot = null;
  const { controls, muteBtn, soloBtn, lockBtn } = createAudioLaneControls({
    slot: 'audio4',
    muted: false,
    solo: false,
    locked: false,
    onToggleMute: () => {},
    onToggleSolo: () => {},
    onToggleLock: (slot) => { toggledSlot = slot; },
  });
  assert.ok(controls && muteBtn && soloBtn && lockBtn);
  assert.equal(lockBtn.getAttribute('aria-pressed'), 'false');
  lockBtn.click();
  assert.equal(toggledSlot, 'audio4');

  // Toggle audio track lock via shared helper
  assert.equal(toggleAudioTrackLock(editor, 'audio4'), true);
  assert.equal(tracks.isTrackLocked(state, 'a1'), true);
  assert.equal(state.audio_clips[0].locked, true, 'audio_clips[].locked sequence-clock flag preserved');

  // Lane mix classes include is-locked without disabling Mute/Solo
  const laneEl = document.createElement('div');
  applyAudioLaneMixClasses(laneEl, { muted: true, solo: false, anySolo: false, locked: true });
  assert.equal(laneEl.classList.contains('is-locked'), true);
  assert.equal(laneEl.classList.contains('is-muted'), true);

  // Removing audio clip on locked audio track is blocked
  assert.equal(removeAudioClip(editor, 'audio4'), false);
  assert.equal(state.audio_clips.length, 1);
  assert.match(toasts.at(-1) ?? '', /Audio 1 is locked/i);

  // Unlocking track leaves audio_clips[0].locked untouched and allows removal
  assert.equal(toggleAudioTrackLock(editor, 'audio4'), true);
  assert.equal(tracks.isTrackLocked(state, 'a1'), false);
  assert.equal(state.audio_clips[0].locked, true, 'Unlocking track does not clear clip.locked clock sync');
  assert.equal(removeAudioClip(editor, 'audio4'), true);
  assert.equal(state.audio_clips.length, 0);
});

test('Track lock keyboard shortcut (Alt+L / Alt+Shift+L) does not conflict with single or modifier modes', () => {
  const editingItems = STUDIO_SHORTCUTS.find((g) => g.category === 'Editing and Marking')?.items ?? [];
  assert.ok(editingItems.some((it) => it.keys.join('+') === 'Alt+L'), 'STUDIO_SHORTCUTS documents Alt+L');

  // Alt+L works in all modes and never triggers shuttleForward (L)
  const altL = { key: 'l', code: 'KeyL', altKey: true, shiftKey: false, ctrlKey: false, metaKey: false, repeat: false };
  for (const mode of ['single', 'modifier', 'off']) {
    assert.equal(matchesTrackLockShortcut(altL, mode), true, `Alt+L matches in ${mode} mode`);
    assert.equal(matchesCharacterShortcut(altL, 'shuttleForward', mode), false, `Alt+L does not trigger shuttleForward in ${mode} mode`);
  }

  // Alt+Shift+L works in single and off modes (DaVinci Resolve convention), and yields to shuttleForward in modifier mode
  const altShiftL = { key: 'L', code: 'KeyL', altKey: true, shiftKey: true, ctrlKey: false, metaKey: false, repeat: false };
  assert.equal(matchesTrackLockShortcut(altShiftL, 'single'), true);
  assert.equal(matchesCharacterShortcut(altShiftL, 'shuttleForward', 'single'), false);
  assert.equal(matchesTrackLockShortcut(altShiftL, 'off'), true);
  assert.equal(matchesTrackLockShortcut(altShiftL, 'modifier'), false, 'Alt+Shift+L yields to shuttleForward in modifier mode');
  assert.equal(matchesCharacterShortcut(altShiftL, 'shuttleForward', 'modifier'), true);
});

function setupEditorDom() {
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
  proto.getBoundingClientRect ??= () => ({ left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100 });
  proto.getClientRects ??= () => [proto.getBoundingClientRect()];
  proto.setCustomValidity ??= () => {};
  proto.checkValidity ??= () => true;
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', { get: () => ({ valid: true }) });
  proto.focus = function focus() { document.activeElement = this; };
  proto.blur = function blur() { if (document.activeElement === this) document.activeElement = null; };
  proto.insertBefore ??= function insertBefore(node, ref) {
    if (!node) return node;
    if (node.parentNode) node.remove();
    const idx = ref ? this.children.indexOf(ref) : -1;
    if (idx < 0) this.append(node);
    else {
      node.parentNode = this;
      this.children.splice(idx, 0, node);
    }
    return node;
  };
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
    return findAll(this, (el) => el !== this && el.matches?.(selector));
  };
  proto.querySelector ??= function querySelector(selector) {
    return this.querySelectorAll(selector)[0] ?? null;
  };
  proto.pause ??= () => {};
  proto.load ??= () => {};
  proto.play ??= () => Promise.resolve();
  globalThis.window ??= globalThis;
  window.addEventListener ??= () => {};
  window.removeEventListener ??= () => {};
  window.requestAnimationFrame ??= (fn) => setTimeout(fn, 0);
  window.cancelAnimationFrame ??= (id) => clearTimeout(id);
  globalThis.getComputedStyle ??= () => ({ getPropertyValue: () => '' });
  globalThis.CustomEvent ??= class CustomEvent extends Event {
    constructor(type, init = {}) {
      super(type, init);
      this.detail = init.detail;
    }
  };
}

async function createEditorHarness(initialState = makeMultitrackState()) {
  setupEditorDom();
  const { TimelineEditor } = await import('../../web/h3c_timeline_editor.mjs');
  const normalized = structuredClone(initialState);
  normalized.requires = [tracks.FEATURE];
  let raw = JSON.stringify(normalized);
  const toasts = [];
  const statusToasts = [];
  let undoSteps = 0;
  const host = {
    read: () => raw,
    write: (next) => { raw = next; },
    context: () => 22,
    connected: () => ({ images: [], audios: [], videos: [] }),
    showToast: (msg) => toasts.push(msg),
    showStatusToast: (msg, opts) => statusToasts.push({ msg, opts }),
    showUndoToast: (msg) => toasts.push(msg),
    hideStatusToast: () => {},
    undoStep: () => { undoSteps += 1; },
    undo: () => {},
    sequence: () => 'seq_lock_test',
    fetchStatus: async () => ({ ok: true, boxes: {} }),
    viewUrl: (f) => `/view?filename=${encodeURIComponent(f)}`,
    hasVideo: () => true,
    feeding: () => false,
    isManaged: () => false,
    changed: () => {},
  };
  const editor = new TimelineEditor(host);
  document.body.append(editor.root);
  editor.load();
  return { editor, host, toasts, statusToasts, getRaw: () => raw, getUndoSteps: () => undoSteps };
}

test('TimelineEditor shared track-lock guard blocks Clip Inspector, playhead commands, disable/color, pasteAttributes, and extendClip', async () => {
  const state = makeMultitrackState();
  tracks.setTrackLocked(state, 'v1', true);
  const { editor, toasts, statusToasts } = await createEditorHarness(state);

  // Shared helper inspects single, mixed, and all-locked targets accurately
  const singleLocked = editor.inspectTrackLocks(0);
  assert.equal(singleLocked.locked, true);
  assert.equal(singleLocked.allLocked, true);
  assert.deepEqual(singleLocked.lockedIndices, [0]);
  assert.deepEqual(singleLocked.unlockedIndices, []);
  assert.match(singleLocked.message, /Video 1 is locked/i);

  const mixed = editor.inspectTrackLocks([0, 2]);
  assert.equal(mixed.locked, true);
  assert.equal(mixed.allLocked, false);
  assert.deepEqual(mixed.lockedIndices, [0]);
  assert.deepEqual(mixed.unlockedIndices, [2]);
  assert.match(mixed.skippedMessage, /Skipped 1 clip on locked track \(Video 1\)/i);

  // Select clip on locked track v1 -> Clip Inspector renders lock badge and disables inputs
  editor.select(0);
  editor.renderPanel();
  assert.equal(editor.trackLockBadge.hidden, false);
  assert.match(editor.trackLockBadge.textContent, /Locked.*Video 1/i);
  assert.equal(editor.promptEl.readOnly, true);
  assert.equal(editor.framesInput.disabled, true);
  assert.equal(editor.seedInput.disabled, true);
  assert.equal(editor.seedMode.disabled, true);
  assert.equal(editor.rollSeedButton.disabled, true);
  assert.equal(editor.cutInput.disabled, true);
  assert.equal(editor.sceneInput.disabled, true);
  assert.equal(editor.clipEnabledInput.disabled, true);

  // Read-only inspection, selection, and copyAttributes remain allowed on locked clips
  const copied = editor.copyAttributes();
  assert.ok(copied, 'copyAttributes succeeds on a locked clip');

  // Programmatic Clip Inspector input changes on locked track are rejected with toast
  const origFrames = editor.state.boxes[0].frames;
  const origSeed = editor.state.boxes[0].seed;
  const origPrompt = editor.state.boxes[0].prompt;
  editor.framesInput.value = '99';
  editor.framesInput.dispatchEvent(new Event('change'));
  assert.equal(editor.state.boxes[0].frames, origFrames);
  assert.match(toasts.at(-1) ?? '', /Video 1 is locked/i);

  editor.seedInput.value = '999';
  editor.seedInput.dispatchEvent(new Event('change'));
  assert.equal(editor.state.boxes[0].seed, origSeed);

  editor.rollSeedButton.click();
  assert.equal(editor.state.boxes[0].seed, origSeed);

  assert.equal(editor.applyPrompt(origPrompt, 'mutated prompt'), false);
  assert.equal(editor.state.boxes[0].prompt, origPrompt);

  // Playhead commands (branchAtPlayhead, insertFreezeAtPlayhead, splitAtPlayhead) are blocked on locked track
  editor.playheadFrame = 12;
  const boxCountBefore = editor.state.boxes.length;
  assert.equal(editor.branchAtPlayhead(12), null);
  assert.equal(editor.insertFreezeAtPlayhead(12), null);
  assert.equal(editor.splitAtPlayhead(12), null);
  assert.equal(editor.state.boxes.length, boxCountBefore);
  assert.match(toasts.at(-1) ?? '', /Video 1 is locked/i);

  // Single locked clip disable, color, toggle, pasteAttributes, and extendClip are blocked
  assert.equal(editor.setClipsDisabled([0], true), false);
  assert.equal(Boolean(editor.state.boxes[0].disabled), false);
  assert.equal(editor.setClipsColor([0], '#E5534B'), false);
  assert.equal(editor.state.boxes[0].color, undefined);
  assert.equal(editor.toggleSelectedClipsDisabled(), false);
  assert.equal(await editor.pasteAttributes({ groups: ['seed'], skipDialog: true }), false);
  await assert.rejects(() => editor.extendClip(0, { direction: 'tail', deltaFrames: 34 }), /Video 1 is locked/i);
  assert.equal(editor.openExtendDialog(0, { direction: 'tail' }), null);

  // Mixed selection (locked b1 + unlocked b3): mutates only unlocked b3 and reports warning notice
  editor.selectedIds = new Set(['b1', 'b3']);
  assert.equal(editor.setClipsColor([0, 2], '#E5534B'), true);
  assert.equal(editor.state.boxes[0].color, undefined, 'locked clip color unchanged');
  assert.equal(editor.state.boxes[2].color, '#E5534B', 'unlocked clip color updated');
  assert.match(statusToasts.at(-1)?.msg ?? '', /Skipped 1 clip on locked track \(Video 1\)/i);

  assert.equal(editor.toggleSelectedClipsDisabled(), true);
  assert.equal(Boolean(editor.state.boxes[0].disabled), false, 'locked clip stays enabled');
  assert.equal(Boolean(editor.state.boxes[2].disabled), true, 'unlocked clip toggled disabled');

  editor.destroy();
});

test('StoryboardView renders lock badge and blocks reorder, join-mode, flatten, and inline prompt edits on locked tracks', async () => {
  const state = makeMultitrackState();
  state.boxes[0].prompt_spec = {
    version: 1,
    shots: [{ id: 's1', main_action: 'Hero walks in rain' }],
  };
  tracks.setTrackLocked(state, 'v1', true);
  const { editor, toasts } = await createEditorHarness(state);
  const { StoryboardView, isEditorMutationLocked, reorderShotInEditor, setShotJoinMode } = await import('../../web/h3c_storyboard_view.mjs');

  assert.equal(isEditorMutationLocked(editor), false);
  assert.equal(isEditorMutationLocked(editor, 0), true, 'locked track clip is mutation-locked');
  assert.equal(isEditorMutationLocked(editor, 2), false, 'unlocked track clip is editable');

  const sb = new StoryboardView({ editor, confirmFlatten: async () => true });
  sb.active = true;
  sb.render();

  const cards = findAll(sb.bodyEl, (n) => n.classList?.contains('h3csb-card'));
  assert.equal(cards.length, 3);
  const lockedCard = cards.find((c) => c.dataset?.boxId === 'b1');
  const lockedRawCard = cards.find((c) => c.dataset?.boxId === 'b2');
  const unlockedCard = cards.find((c) => c.dataset?.boxId === 'b3');
  assert.ok(lockedCard && lockedRawCard && unlockedCard);

  // Lock badge, draggable=false, disabled controls on locked cards
  assert.equal(lockedCard.classList.contains('is-track-locked'), true);
  assert.equal(lockedCard.draggable, false);
  assert.ok(findAll(lockedCard, (n) => n.dataset?.trackLockBadge === '1').length === 1);
  const flattenBtn = findAll(lockedCard, (n) => n.classList?.contains('h3csb-flatten-structured'))[0];
  assert.equal(flattenBtn.disabled, true);
  assert.match(flattenBtn.title, /Video 1 is locked/i);

  const lockedTextarea = findAll(lockedRawCard, (n) => n.classList?.contains('h3csb-prompt-input'))[0];
  assert.equal(lockedTextarea.disabled, true);
  assert.match(lockedTextarea.title, /Video 1 is locked/i);

  // Unlocked card remains editable and draggable
  assert.equal(unlockedCard.classList.contains('is-track-locked'), false);
  assert.equal(unlockedCard.draggable, true);
  const unlockedTextarea = findAll(unlockedCard, (n) => n.classList?.contains('h3csb-prompt-input'))[0];
  assert.equal(unlockedTextarea.disabled, false);

  // Blocked programmatic mutations on locked clips
  assert.equal(reorderShotInEditor(editor, 0, 1), false);
  assert.equal(setShotJoinMode(editor, 1, 'new_scene'), false);
  assert.equal(await sb.requestFlattenPromptSpec(0), false);
  assert.ok(editor.state.boxes[0].prompt_spec, 'prompt_spec was not flattened on locked track');
  assert.match(toasts.at(-1) ?? '', /Video 1 is locked/i);

  // Inline textarea input on locked clip is ignored and reverted
  lockedTextarea.value = 'should not persist';
  lockedTextarea.dispatchEvent(new Event('input'));
  assert.equal(editor.state.boxes[1].prompt, 'clip 2');

  sb.destroy();
  editor.destroy();
});

test('BulkInspector and PromptPresetsBar disable all-locked selections and skip locked clips in mixed selections', async () => {
  const state = makeMultitrackState();
  tracks.setTrackLocked(state, 'v1', true);
  const { editor } = await createEditorHarness(state);
  const preset = {
    id: 'mood-noir',
    title: 'Noir Look',
    builtin: true,
    fields: { style: 'neon rim light' },
    clip_loras: [],
    style_images: [],
  };

  // 1. All-locked bulk selection (b1 + b2 on locked v1)
  editor.selected = 0;
  editor.selectedIds = new Set(['b1', 'b2']);
  editor.renderPanel();

  assert.equal(editor.bulkInspector.lockBannerEl.hidden, false);
  assert.match(editor.bulkInspector.lockBannerEl.textContent, /Video 1 is locked/i);
  assert.equal(editor.bulkInspector.framesInput.disabled, true);
  assert.equal(editor.bulkInspector.retimeSpeedSelect.disabled, true);
  assert.equal(editor.bulkInspector.pasteBtn.disabled, true);
  assert.equal(editor.bulkInspector.duplicateBtn.disabled, true);
  assert.equal(editor.bulkInspector.copyBtn.disabled, false, 'copyAttributes stays enabled');
  assert.equal(editor.bulkInspector.renderBtn.disabled, false, 'Render Selected stays enabled for locked clips');
  assert.equal(editor.bulkInspector.clearBtn.disabled, false, 'Clear Selection stays enabled');
  assert.equal(editor.bulkInspector.moodboardBar.els.trigger.disabled, true);

  // Bulk moodboard apply blocked when all selected clips are locked
  assert.equal(editor.bulkInspector.moodboardBar.applyPreset(preset), false);
  assert.equal(editor.state.boxes[0].prompt, 'clip 1');
  assert.equal(editor.state.boxes[1].prompt, 'clip 2');

  // 2. Mixed selection (locked b1 + unlocked b3)
  editor.selectedIds = new Set(['b1', 'b3']);
  editor.renderPanel();
  assert.equal(editor.bulkInspector.lockBannerEl.hidden, false);
  assert.match(editor.bulkInspector.lockBannerEl.textContent, /1 of 2 selected clips is on a locked track \(Video 1\) and will be skipped/i);
  assert.equal(editor.bulkInspector.retimeSpeedSelect.disabled, false);

  // Bulk retime skips locked b1 and updates unlocked b3
  editor.bulkInspector._applyRetime({ speed: 2 });
  assert.equal(editor.state.boxes[0].speed, undefined, 'locked clip speed untouched');
  assert.equal(editor.state.boxes[2].speed, 2, 'unlocked clip speed updated');
  assert.match(editor.bulkInspector.noticeText, /Skipped 1 clip on locked track \(Video 1\)/i);

  // Bulk moodboard apply skips locked b1 and updates unlocked b3
  assert.equal(editor.bulkInspector.moodboardBar.applyPreset(preset), true);
  assert.equal(editor.state.boxes[0].prompt, 'clip 1', 'locked clip prompt untouched by moodboard');
  assert.match(editor.state.boxes[2].prompt, /neon rim light/i, 'unlocked clip received moodboard');
  assert.match(editor.bulkInspector.noticeText, /Skipped 1 clip on locked track \(Video 1\)/i);

  // 3. Single-clip Moodboards bar on locked clip
  editor.select(0);
  editor.renderPanel();
  assert.equal(editor.promptPresetsBar.els.trigger.disabled, true);
  assert.match(editor.promptPresetsBar.els.trigger.title, /Video 1 is locked/i);
  assert.equal(editor.promptPresetsBar.applyPreset(preset), false);
  assert.equal(editor.state.boxes[0].prompt, 'clip 1');

  editor.destroy();
});

test('ExpandedTimeline disables Composer strip controls and +Head/+Tail chips on locked clips and blocks popovers & retry seed-roll', async () => {
  const state = makeMultitrackState();
  state.boxes[1].seed = 12345;
  tracks.setTrackLocked(state, 'v1', true);
  const { editor, toasts } = await createEditorHarness(state);
  const doneB1 = { status: 'done', video: { file: 'b1.mp4', frames: 48 } };
  const doneB2 = { status: 'done', video: { file: 'b2.mp4', frames: 48 } };
  const doneB3 = { status: 'done', video: { file: 'b3.mp4', frames: 48 } };
  editor.status = { ok: true, boxes: { b1: doneB1, b2: doneB2, b3: doneB3 } };
  editor.statusById = new Map([['b1', doneB1], ['b2', doneB2], ['b3', doneB3]]);
  const { ExpandedTimeline } = await import('../../web/h3c_expanded_timeline.mjs');
  const et = new ExpandedTimeline(editor);
  et.active = true;
  document.body.append(et.root);

  // Render inspector strip for locked clip b2 (idx 1 so memBtn is also rendered)
  editor.select(1);
  et.render();
  const promptCard = findAll(et.promptGrid, (n) => n.dataset?.promptClip === 'b2')[0];
  assert.ok(promptCard, 'prompt card for b2 rendered');
  promptCard.click();
  assert.ok(et._composerEl, 'Floating Composer opened for b2');

  const headBtn = findAll(et._composerEl, (n) => n.dataset?.extendHead === 'b2')[0];
  const tailBtn = findAll(et._composerEl, (n) => n.dataset?.extendTail === 'b2')[0];
  assert.ok(headBtn, '+Head chip is rendered for done clip');
  assert.ok(tailBtn, '+Tail chip is rendered for done clip');
  assert.equal(headBtn.disabled, true);
  assert.match(headBtn.title, /Video 1 is locked/i);
  assert.equal(tailBtn.disabled, true);
  assert.match(tailBtn.title, /Video 1 is locked/i);

  const durIn = findAll(et._composerEl, (n) => n.dataset?.durInput === 'b2')[0];
  const speedBtn = findAll(et._composerEl, (n) => n.dataset?.speedClip === 'b2')[0];
  const camBtn = findAll(et._composerEl, (n) => n.dataset?.camClip === 'b2')[0];
  const memBtn = findAll(et._composerEl, (n) => n.dataset?.memClip === 'b2')[0];
  assert.ok(durIn, 'durIn is rendered');
  assert.ok(speedBtn, 'speedBtn is rendered');
  assert.ok(camBtn, 'camBtn is rendered');
  assert.ok(memBtn, 'memBtn is rendered');
  assert.equal(durIn.disabled, true);
  assert.match(durIn.title, /Video 1 is locked/i);
  assert.equal(speedBtn.disabled, true);
  assert.match(speedBtn.title, /Video 1 is locked/i);
  assert.equal(camBtn.disabled, true);
  assert.match(camBtn.title, /Video 1 is locked/i);
  assert.equal(memBtn.disabled, true);
  assert.match(memBtn.title, /Video 1 is locked/i);

  // Calling popovers directly on locked clip returns early and shows toast
  const anchor = document.createElement('button');
  et._openExtendPopover(1, 'tail', anchor);
  assert.equal(et._activePopover, null, 'extend popover does not open for locked clip');
  assert.match(toasts.at(-1) ?? '', /Video 1 is locked/i);

  toasts.length = 0;
  et._openSpeedPopover(1, anchor);
  assert.equal(et._activePopover, null, 'speed popover does not open for locked clip');
  assert.match(toasts.at(-1) ?? '', /Video 1 is locked/i);

  toasts.length = 0;
  et._openCameraPopover(1, null, anchor);
  assert.equal(et._activePopover, null, 'camera popover does not open for locked clip');
  assert.match(toasts.at(-1) ?? '', /Video 1 is locked/i);

  toasts.length = 0;
  et._openMemoryModePopover(1, null, anchor);
  assert.equal(et._activePopover, null, 'memory mode popover does not open for locked clip');
  assert.match(toasts.at(-1) ?? '', /Video 1 is locked/i);

  // Try Again seed-roll on locked clip is blocked before mutating video.seed
  const goBtn = findAll(et._composerEl, (n) => n.dataset?.goClip === 'b2')[0];
  assert.ok(goBtn, 'goBtn is rendered');
  toasts.length = 0;
  goBtn.dispatchEvent(new Event('click'));
  await Promise.resolve();
  assert.equal(editor.state.boxes[1].seed, 12345, 'Try Again does not mutate seed on locked clip');
  assert.match(toasts.at(-1) ?? '', /Video 1 is locked/i);

  et.destroy?.();
  editor.destroy();
});

test('PromptFormPanel disables controls on locked tracks and guards Use typed dialogue', async () => {
  const state = makeMultitrackState();
  state.boxes[0].dialogue = 'auto';
  tracks.setTrackLocked(state, 'v1', true);
  const { editor, toasts } = await createEditorHarness(state);
  editor.select(0);
  editor.renderPanel();
  const form = editor.ensurePromptForm();

  assert.ok(form, 'promptForm is mounted');
  assert.equal(form._isLocked(), true);
  form.render();
  assert.equal(form.root.disabled, true, 'PromptFormPanel fieldset disabled on locked track');

  // Force recording cues present so "Use typed dialogue" button renders
  form._hasRecordingCues = () => true;
  form.section = 'shots';
  form.render();
  const dlgBtn = findAll(form.root, (n) => n.tagName === 'BUTTON' && n.textContent === 'Use typed dialogue')[0];
  assert.ok(dlgBtn, 'Use typed dialogue button rendered');
  assert.equal(dlgBtn.disabled, true, 'Use typed dialogue button disabled on locked track');

  // Direct handler invocation still blocked by track lock
  toasts.length = 0;
  dlgBtn.disabled = false;
  dlgBtn.dispatchEvent(new Event('click'));
  assert.notEqual(editor.state.boxes[0].dialogue, 'manual', 'dialogue not mutated on locked track');
  assert.match(toasts.at(-1) ?? '', /Video 1 is locked/i);

  // Switching to unlocked clip re-enables PromptFormPanel
  editor.select(2);
  editor.renderPanel();
  form.render();
  assert.equal(form._isLocked(), false);
  assert.equal(form.root.disabled, false);

  editor.destroy();
});

test('Clip Inspector subsections (LoRAs, bridge, cut transition, refmod, memory) reflect and guard track lock', async () => {
  const state = makeMultitrackState();
  state.boxes[1].cut = true;
  state.boxes[1].memory = 'scene';
  state.boxes[1].lora_overrides = [{ name: 'style.safetensors', strength_model: 1.0, enabled: true }];
  tracks.setTrackLocked(state, 'v1', true);
  const { editor, toasts } = await createEditorHarness(state);
  editor.select(1);
  editor.activeTab = 'box';
  editor.renderPanel();

  // LoRA section disabled & setClipLorasEnabled / addClipLoraOverride blocked
  assert.equal(editor.loraSection.head.disabled, true, 'LoRA switch disabled on locked clip');
  assert.match(editor.loraSection.head.title, /Video 1 is locked/i);
  toasts.length = 0;
  assert.equal(editor.setClipLorasEnabled(false, 1), false);
  assert.equal(editor.state.boxes[1].lora_overrides.length, 1);
  assert.match(toasts.at(-1) ?? '', /Video 1 is locked/i);

  toasts.length = 0;
  editor.loraChoices = ['other.safetensors'];
  await editor.addClipLoraOverride('other.safetensors');
  assert.equal(editor.state.boxes[1].lora_overrides.length, 1);
  assert.match(toasts.at(-1) ?? '', /Video 1 is locked/i);

  // Bridge & Cut Transition switches disabled & handlers guarded
  assert.equal(editor.bridgeDetails.head.disabled, true, 'Bridge switch disabled on locked clip');
  assert.match(editor.bridgeDetails.head.title, /Video 1 is locked/i);
  assert.equal(editor.cutTransitionDetails.head.disabled, true, 'Cut transition switch disabled on locked clip');
  assert.match(editor.cutTransitionDetails.head.title, /Video 1 is locked/i);
  toasts.length = 0;
  editor.toggleCutTransition(true);
  assert.equal(editor.state.boxes[1].cut_transition, undefined);
  assert.match(toasts.at(-1) ?? '', /Video 1 is locked/i);

  // Refmod section disabled with lock tooltip
  assert.equal(editor.refmodSection.head.disabled, true, 'Refmod section disabled on locked clip');
  assert.match(editor.refmodSection.head.title, /Video 1 is locked/i);

  // Memory subsection disabled & mode change guarded
  editor.renderMemory();
  assert.ok(editor._memoryShell, 'memory shell rendered');
  assert.equal(editor._memoryShell.mode.disabled, true, 'memory mode select disabled on locked clip');
  toasts.length = 0;
  editor._memoryShell.mode.value = 'scene_tail';
  editor._memoryShell.mode.dispatchEvent(new Event('change'));
  assert.equal(editor.state.boxes[1].memory, 'scene', 'memory mode not mutated on locked clip');
  assert.match(toasts.at(-1) ?? '', /Video 1 is locked/i);

  editor.destroy();
});

test('ExpandedTimeline Floating Composer body, Pinned Moments, and More drawer respect and guard track lock', async () => {
  const { ExpandedTimeline } = await import('../../web/h3c_expanded_timeline.mjs');
  const state = makeMultitrackState();
  state.boxes[1].seed = 54321;
  state.boxes[1].beat = 'original beat';
  state.boxes[1].memory = 'selected';
  state.boxes[1].memories = [{ box: 'b1', frame: 0, label: 'keep hat' }];
  tracks.setTrackLocked(state, 'v1', true);
  const { editor, toasts } = await createEditorHarness(state);
  editor.select(1);

  const et = new ExpandedTimeline(editor, { onMinimize: () => {} });
  et.active = true;
  document.body.append(et.root);
  et.render();
  const promptCard = findAll(et.promptGrid, (n) => n.dataset?.promptClip === 'b2')[0];
  assert.ok(promptCard, 'prompt card for b2 rendered');
  promptCard.click();

  // Open More drawer
  et._composerMore = true;
  et._renderComposer();

  // Prompt textarea in One-Box body is disabled and _writeClipField is guarded
  const ta = findAll(et._composerEl, (n) => n.dataset?.laneTa === 'b2')[0];
  assert.ok(ta, 'prompt textarea rendered');
  assert.equal(ta.disabled, true, 'prompt textarea disabled on locked track');
  toasts.length = 0;
  et._writeClipField(1, null, 'beat', 'mutated beat', { structural: true });
  assert.equal(editor.state.boxes[1].beat, 'original beat', '_writeClipField blocked on locked clip');
  assert.match(toasts.at(-1) ?? '', /Video 1 is locked/i);

  // Pinned Moments inputs and buttons are disabled and guarded
  const pinnedWrap = findAll(et._composerEl, (n) => n.dataset?.pinnedMoments === 'b2')[0];
  assert.ok(pinnedWrap, 'Pinned Moments section rendered');
  const pinLabelIn = findAll(pinnedWrap, (n) => n.tagName === 'INPUT' && n.value === 'keep hat')[0];
  const pinRmBtn = findAll(pinnedWrap, (n) => n.tagName === 'BUTTON' && n.textContent === 'Remove')[0];
  const pinAddBtn = findAll(pinnedWrap, (n) => n.dataset?.action === 'add-moment')[0];
  assert.ok(pinLabelIn && pinRmBtn && pinAddBtn, 'Pinned Moments controls rendered');
  assert.equal(pinLabelIn.disabled, true);
  assert.equal(pinRmBtn.disabled, true);
  assert.equal(pinAddBtn.disabled, true);

  // More drawer controls are disabled
  const moreSeed = findAll(et._composerEl, (n) => n.dataset?.moreSeed === 'b2')[0];
  const moreRoll = findAll(et._composerEl, (n) => n.dataset?.moreRollSeed === 'b2')[0];
  const moreFrames = findAll(et._composerEl, (n) => n.dataset?.setFrames === 'b2')[0];
  const moreExact = findAll(et._composerEl, (n) => n.dataset?.moreExact === 'b2')[0];
  assert.ok(moreSeed && moreRoll && moreFrames && moreExact, 'More drawer controls rendered');
  assert.equal(moreSeed.disabled, true);
  assert.equal(moreRoll.disabled, true);
  assert.equal(moreFrames.disabled, true);
  assert.equal(moreExact.disabled, true);

  // Non-retry Generate button remains enabled on locked clip when not readOnly
  const goBtn = findAll(et._composerEl, (n) => n.dataset?.goClip === 'b2')[0];
  assert.ok(goBtn, 'Generate button rendered');
  assert.equal(goBtn.disabled, false, 'non-retry Generate button stays enabled on locked track');

  et.destroy?.();
  editor.destroy();
});

test('BridgePanel, CutTransitionPanel, and Loop to start controls respect and guard track lock', async () => {
  const state = makeMultitrackState();
  state.boxes[1].cut = true;
  model.setCutTransition(state, 1, { type: 'cross_dissolve', frames: 12 });
  state.bridges = [{ before: 'b2', mode: 'edit', left: 14, right: 15, prompt: 'smooth pan' }];
  tracks.setTrackLocked(state, 'v1', true);
  const { editor, toasts } = await createEditorHarness(state);
  editor.select(1);
  editor.activeTab = 'box';
  editor.renderPanel();

  // Expanded BridgePanel controls disabled & edit() guarded
  assert.equal(editor.bridges.modeSelect.disabled, true, 'BridgePanel modeSelect disabled');
  assert.equal(editor.bridges.bypassButton.disabled, true, 'BridgePanel bypassButton disabled');
  assert.equal(editor.bridges.removeButton.disabled, true, 'BridgePanel removeButton disabled');
  assert.equal(editor.bridges.promptEl.disabled, true, 'BridgePanel promptEl disabled');
  assert.equal(editor.bridges.lengthSelect.disabled, true, 'BridgePanel lengthSelect disabled');
  toasts.length = 0;
  editor.bridges.edit((br) => { br.prompt = 'mutated'; });
  assert.equal(editor.state.bridges[0].prompt, 'smooth pan', 'BridgePanel.edit blocked on locked track');
  assert.match(toasts.at(-1) ?? '', /Video 1 is locked/i);

  // Expanded CutTransitionPanel controls disabled & handlers guarded
  assert.equal(editor.cutTransitions.typeSelect.disabled, true, 'CutTransitionPanel typeSelect disabled');
  assert.equal(editor.cutTransitions.framesInput.disabled, true, 'CutTransitionPanel framesInput disabled');
  assert.equal(editor.cutTransitions.bypassButton.disabled, true, 'CutTransitionPanel bypassButton disabled');
  assert.equal(editor.cutTransitions.removeButton.disabled, true, 'CutTransitionPanel removeButton disabled');
  assert.equal(editor.cutTransitions.audioOffsetInput.disabled, true, 'CutTransitionPanel audioOffsetInput disabled');
  toasts.length = 0;
  editor.cutTransitions.typeSelect.value = 'wipe';
  editor.cutTransitions.typeSelect.dispatchEvent(new Event('change'));
  assert.equal(model.cutTransitionOf(editor.state, 1)?.type, 'cross_dissolve', 'CutTransitionPanel change blocked on locked track');
  assert.match(toasts.at(-1) ?? '', /Video 1 is locked/i);

  // Loop to start on locked last clip is disabled & setLoopToStart blocked
  const loopState = makeMultitrackState();
  loopState.boxes = loopState.boxes.slice(0, 2); // b2 (on v1) is now the last clip
  tracks.setTrackLocked(loopState, 'v1', true);
  const { editor: loopEd, toasts: loopToasts } = await createEditorHarness(loopState);
  loopEd.select(1);
  loopEd.activeTab = 'box';
  loopEd.renderPanel();
  assert.equal(loopEd.loopSection.head.disabled, true, 'Loop to start disabled on locked last clip');
  assert.match(loopEd.loopSection.head.title, /Video 1 is locked/i);
  loopToasts.length = 0;
  assert.equal(loopEd.setLoopToStart(true, 1), false, 'setLoopToStart blocked on locked last clip');
  assert.equal(loopEd.state.boxes[1].loop_to_start, undefined);
  assert.match(loopToasts.at(-1) ?? '', /Video 1 is locked/i);

  loopEd.destroy();
  editor.destroy();
});

test('PromptPresetsBar cancels async media apply if target track becomes locked while in-flight', async () => {
  const { PromptPresetsBar } = await import('../../web/h3c_prompt_presets_bar.mjs');
  const state = makeMultitrackState();
  const { editor, toasts } = await createEditorHarness(state);
  editor.select(0); // b1 on v1 (initially unlocked)

  let resolveFetch;
  const fetchImpl = async () => new Promise((resolve) => {
    resolveFetch = () => resolve({
      ok: true,
      json: async () => ({
        fields: { lighting: 'neon rain' },
        pictures: [{ slot: 'pic1', file: 'mood.png' }],
      }),
    });
  });
  editor.host.promptPresetFetch = fetchImpl;

  const bar = new PromptPresetsBar(editor);
  const preset = {
    id: 'mood-1',
    title: 'Neon Rain',
    fields: { lighting: 'neon rain' },
    style_images: [{ filename: 'mood.png', title: 'Mood' }],
  };

  const applyPromise = bar.applyPreset(preset);
  // Lock track v1 while media fetch is in-flight
  tracks.setTrackLocked(editor.state, 'v1', true);
  resolveFetch();
  const applied = await applyPromise;

  assert.equal(applied, false, 'async moodboard apply cancelled after track was locked in-flight');
  assert.equal(editor.state.boxes[0].prompt, 'clip 1', 'clip prompt unchanged');
  assert.match(bar._warning, /Video 1 is locked/i);
  assert.match(toasts.at(-1) ?? '', /Video 1 is locked/i);

  bar.destroy();
  editor.destroy();
});

test('tracks.findLockedTrackViolation guards bridges, cut_transitions, overlap_switches, and reference_replacements', () => {
  const before = makeMultitrackState();
  before.tracks[0].locked = true; // v1
  before.tracks[2].locked = true; // a1
  before.bridges = [{ before: 'b2', mode: 'replace', frames: 17, prompt: 'join' }];
  before.cut_transitions = [{ before: 'b2', type: 'crossfade', frames: 12 }];
  before.overlap_switches = [{ id: 'sw1', from: 'b1', to: 'b3', at: 24, fade: 4, sound: 'screen' }];
  before.reference_replacements = { audio4: { file: 'alt.wav' } };

  // 1. Bridge mutation on locked video track v1 -> blocked
  const afterBridge = structuredClone(before);
  afterBridge.bridges[0].bypass = true;
  const vBridge = tracks.findLockedTrackViolation(before, afterBridge);
  assert.ok(vBridge);
  assert.equal(vBridge.code, 'track_locked');
  assert.equal(vBridge.path, '/timeline/bridges');

  // 2. Cut transition mutation on locked video track v1 -> blocked
  const afterTr = structuredClone(before);
  afterTr.cut_transitions[0].frames = 18;
  const vTr = tracks.findLockedTrackViolation(before, afterTr);
  assert.ok(vTr);
  assert.equal(vTr.path, '/timeline/cut_transitions');

  // 3. Overlap switch touching locked clip b1 -> blocked
  const afterSw = structuredClone(before);
  afterSw.overlap_switches[0].at = 30;
  const vSw = tracks.findLockedTrackViolation(before, afterSw);
  assert.ok(vSw);
  assert.equal(vSw.path, '/timeline/overlap_switches');

  // 4. Audio auditioning (muted/solo) allowed, reference_replacements blocked
  const afterAudition = structuredClone(before);
  afterAudition.audio_clips[0].muted = true;
  afterAudition.audio_clips[0].solo = true;
  assert.equal(tracks.findLockedTrackViolation(before, afterAudition), null);

  const afterRepl = structuredClone(before);
  afterRepl.reference_replacements.audio4 = { file: 'other.wav' };
  const vRepl = tracks.findLockedTrackViolation(before, afterRepl);
  assert.ok(vRepl);
  assert.equal(vRepl.path, '/timeline/reference_replacements');

  // 5. Unlocking v1 in same state allows bridge edit
  const afterUnlock = structuredClone(before);
  delete afterUnlock.tracks[0].locked;
  afterUnlock.bridges[0].bypass = true;
  assert.equal(tracks.findLockedTrackViolation(before, afterUnlock), null);
});

test('TimelineEditor.writeState rejects direct locked-track mutations, rolls back state, and surfaces lock notice', async () => {
  const state = makeMultitrackState();
  tracks.setTrackLocked(state, 'v1', true);
  const { editor, toasts } = await createEditorHarness(state);

  // Bypass panel guards by mutating locked clip directly in memory and calling writeState()
  editor.state.boxes[0].prompt = 'corrupted locked prompt';
  const ok = editor.writeState();
  assert.equal(ok, false, 'writeState must reject direct locked-track mutation');
  assert.equal(editor.state.boxes[0].prompt, 'clip 1', 'writeState restores locked clip from saved state');
  assert.match(toasts.at(-1) ?? '', /Video 1 is locked/i);

  // Direct edit on unlocked track v2 still succeeds
  editor.state.boxes[2].prompt = 'updated unlocked clip';
  assert.equal(editor.writeState(), true);
  assert.equal(editor.state.boxes[2].prompt, 'updated unlocked clip');

  editor.destroy();
});

test('applyClipRetimeEdit safely blocks locked tracks even without editor.guardTrackLock', async () => {
  const { applyClipRetimeEdit } = await import('../../web/h3c_retime_controls.mjs');
  const state = makeMultitrackState();
  tracks.setTrackLocked(state, 'v1', true);
  const toasts = [];
  const minimalEditor = {
    state,
    selected: 0,
    readOnly: [],
    host: { showStatusToast: (msg) => toasts.push(msg) },
    commit: () => { throw new Error('commit should not be called'); },
  };

  let res;
  assert.doesNotThrow(() => {
    res = applyClipRetimeEdit({ editor: minimalEditor, index: 0, patch: { speed: 2.0 } });
  });
  assert.equal(res, null);
  assert.equal(state.boxes[0].speed, undefined);
  assert.match(toasts.at(-1) ?? '', /Video 1 is locked/i);
});

test('applyContinuityAutoFixes skips locked-track clips and fixes unlocked clips', async () => {
  const { applyContinuityAutoFixes } = await import('../../web/h3c_continuity_preflight.mjs');
  const state = {
    version: 1,
    requires: ['video-tracks-1'],
    tracks: [
      { id: 'v1', type: 'video', name: 'Locked Video', locked: true },
      { id: 'v2', type: 'video', name: 'Draft Video' },
    ],
    bible: {
      entities: [{ id: 'p1', kind: 'place', name: 'Studio Room' }],
    },
    boxes: [
      { id: 'b1', track: 'v1', start: 0, frames: 48, cut: true, prompt: 'a', memory: 'scene', schedule: { entities: [], place: 'p1' } },
      { id: 'b2', track: 'v1', start: 48, frames: 48, cut: true, prompt: 'b', memory: 'off', schedule: { entities: [] } },
      { id: 'b3', track: 'v2', start: 0, frames: 48, cut: true, prompt: 'c', memory: 'scene', schedule: { entities: [], place: 'p1' } },
      { id: 'b4', track: 'v2', start: 48, frames: 48, cut: true, prompt: 'd', memory: 'off', schedule: { entities: [] } },
    ],
  };

  const toasts = [];
  const fakeEditor = {
    state,
    host: { context: () => 22, showStatusToast: (msg) => toasts.push(msg) },
    commit: () => true,
  };
  const res = applyContinuityAutoFixes(state, { editor: fakeEditor, contextFrames: 22 });

  // Locked clip b2 must remain untouched
  assert.equal(state.boxes[1].memory, 'off');
  assert.equal(state.boxes[1].schedule?.place, undefined);
  assert.equal(res.skipped_locked_count, 1);
  assert.equal(res.skipped_locked[0].box_id, 'b2');

  // Unlocked clip b4 was auto-fixed
  assert.equal(state.boxes[3].schedule?.place, 'p1');
  assert.notEqual(state.boxes[3].memory, 'off');
  assert.match(toasts.at(-1) ?? '', /Skipped 1 clip on locked track/i);
});

test('PatchInspector treats patches on locked tracks as read-only and blocks updates', async () => {
  const { PatchInspector } = await import('../../web/h3c_patch_inspector.mjs');
  const state = makeMultitrackState();
  const patchId = model.addPatch(state, 0, { kind: 'ai_chunk', in_frame: 0, out_frame: 24, prompt: 'orig patch' });
  tracks.setTrackLocked(state, 'v1', true);
  const { editor } = await createEditorHarness(state);
  const inspector = new PatchInspector(editor);
  inspector.show('b1', patchId);

  const resolved = inspector._resolve();
  assert.ok(resolved);
  assert.equal(resolved.trackLocked, true);
  assert.equal(resolved.readOnly, true);
  assert.match(resolved.lockMessage, /Video 1 is locked/i);

  const updated = inspector._updateSpecific('b1', patchId, { prompt: 'hacked' });
  assert.equal(updated, null);
  assert.equal(editor.state.boxes[0].patches[0].prompt, 'orig patch');

  editor.destroy();
});

test('applyRoughCutTrims skips locked-track clips and trims unlocked clips', async () => {
  const { applyRoughCutTrims } = await import('../../web/h3c_rough_cut_advisor.mjs');
  const state = makeMultitrackState();
  tracks.setTrackLocked(state, 'v1', true);

  const res = applyRoughCutTrims(state, [
    { box_id: 'b1', trim_in: 6 },
    { box_id: 'b3', trim_in: 6 },
  ]);

  assert.equal(res.skipped_locked_count, 1);
  assert.equal(res.skipped_locked[0].box_id, 'b1');
  assert.equal(res.applied_count, 1);
  assert.equal(res.applied[0].box_id, 'b3');
  assert.equal(res.timeline.boxes[0].trim_in, undefined);
  assert.equal(res.timeline.boxes[2].trim_in, 6);
});

test('beat edit helpers skip locked video tracks and reject split-edits on locked clips', async () => {
  const {
    conformClipsToBeats,
    clearSplitEditPatches,
    applyOverlapSplitEdit,
    applyAdjacentSplitEdit,
  } = await import('../../web/h3c_beat_edit.mjs');

  const state = makeMultitrackState();
  state.boxes[0].patches = [{ id: 'p_split_1', kind: 'audio_patch', audio_mode: 'duck', in_frame: 0, out_frame: 6 }];
  state.boxes[2].patches = [{ id: 'p_split_2', kind: 'audio_patch', audio_mode: 'duck', in_frame: 0, out_frame: 6 }];
  tracks.setTrackLocked(state, 'v1', true);

  // clearSplitEditPatches skips locked clip b1, clears unlocked clip b3
  const removed = clearSplitEditPatches(state);
  assert.equal(removed, 1);
  assert.equal(state.boxes[0].patches?.length, 1);
  assert.equal(state.boxes[2].patches, undefined);

  // conformClipsToBeats leaves locked track v1 untouched
  const beats = [0, 12, 24, 36, 48, 60, 72, 84, 96].map((frame, index) => ({ frame, index }));
  conformClipsToBeats(state, beats, { action: 'conform', beatsPerCut: 2, timing: 'exact' });
  assert.equal(state.boxes[0].frames, 48);
  assert.equal(state.boxes[1].frames, 48);

  // applyOverlapSplitEdit & applyAdjacentSplitEdit reject locked clips with lock message
  assert.throws(() => applyOverlapSplitEdit(state, 'b1', 'b3', { kind: 'j', frames: 6 }), /Video 1 is locked/i);
  assert.throws(() => applyAdjacentSplitEdit(state, 0, 1, { kind: 'j', frames: 6 }), /Video 1 is locked/i);
});

test('writeState rollback re-renders DOM controls and adoptEndpoints skips locked clips', async () => {
  const state = makeMultitrackState();
  state.boxes[0].flf_refmods = true;
  state.boxes[0].refmods = [{ target: 'video', slot: 'pic1', frame: 0 }];
  tracks.setTrackLocked(state, 'v1', true);
  const { editor, toasts } = await createEditorHarness(state);
  editor.select(0);
  editor.renderPanel();

  // Editing unlocked clip b3 succeeds even when locked clip b1 has flf_refmods with unadopted endpoint guide
  editor.state.boxes[2].prompt = 'valid unlocked edit';
  assert.equal(editor.writeState(), true, 'adoptEndpoints skips locked clip so unlocked edit succeeds');
  assert.equal(editor.state.boxes[2].prompt, 'valid unlocked edit');

  // Direct mutation on locked clip rolls back AND re-renders DOM controls
  editor.promptEl.value = 'stale rejected text';
  editor.state.boxes[0].prompt = 'stale rejected text';
  toasts.length = 0;
  assert.equal(editor.writeState(), false);
  assert.equal(editor.state.boxes[0].prompt, 'clip 1');
  assert.equal(editor.promptEl.value, 'clip 1', 'DOM prompt input reverted after writeState rollback');
  assert.match(toasts.at(-1) ?? '', /Video 1 is locked/i);

  editor.destroy();
});

test('BridgePanel and CutTransitionPanel enforce lock fallback without guardTrackLock and re-check after draftWithAI await', async () => {
  const { BridgePanel, CutTransitionPanel } = await import('../../web/h3c_bridges.mjs');
  const state = makeMultitrackState();
  state.boxes[1].cut = true;
  state.bridges = [{ before: 'b2', mode: 'edit', left: 14, right: 15, prompt: 'orig bridge' }];
  model.setCutTransition(state, 1, { type: 'cross_dissolve', frames: 12 });
  tracks.setTrackLocked(state, 'v1', true);

  const toasts = [];
  let commits = 0;
  const minimalEditor = {
    state,
    selected: 1,
    readOnly: [],
    stale: false,
    box: () => state.boxes[1],
    bridgeStatusOf: () => undefined,
    statusOf: () => ({ status: 'done' }),
    host: { showStatusToast: (msg) => toasts.push(msg) },
    commit: () => { commits += 1; },
    typed: () => { commits += 1; },
  };

  // BridgePanel prompt input, protect, unprotect blocked without editor.guardTrackLock
  const bp = new BridgePanel(minimalEditor);
  bp.promptEl.value = 'mutated bridge prompt';
  bp.promptEl.dispatchEvent(new Event('input'));
  assert.equal(state.bridges[0].prompt, 'orig bridge');
  assert.equal(commits, 0);
  assert.match(toasts.at(-1) ?? '', /Video 1 is locked/i);

  toasts.length = 0;
  bp.protect();
  bp.unprotect('o1');
  assert.equal(commits, 0);
  assert.match(toasts.at(-1) ?? '', /Video 1 is locked/i);

  // CutTransitionPanel handlers blocked without editor.guardTrackLock
  const cp = new CutTransitionPanel(minimalEditor);
  toasts.length = 0;
  cp.typeSelect.value = 'wipe';
  cp.typeSelect.dispatchEvent(new Event('change'));
  cp.bypassButton.click();
  cp.removeButton.click();
  assert.equal(model.cutTransitionOf(state, 1)?.type, 'cross_dissolve');
  assert.equal(commits, 0);
  assert.match(toasts.at(-1) ?? '', /Video 1 is locked/i);

  // BridgePanel.draftWithAI re-checks track lock after await
  tracks.setTrackLocked(state, 'v1', false);
  let resolveDraft;
  minimalEditor.host.draftBridge = () => new Promise((resolve) => {
    resolveDraft = () => resolve({ prompt: 'late AI prompt' });
  });
  const draftPromise = bp.draftWithAI();
  tracks.setTrackLocked(state, 'v1', true);
  toasts.length = 0;
  resolveDraft();
  await draftPromise;
  assert.equal(state.bridges[0].prompt, 'orig bridge', 'draftWithAI does not mutate bridge if track locked mid-flight');
  assert.equal(commits, 0);
  assert.match(toasts.at(-1) ?? '', /Video 1 is locked/i);

  bp.destroy();
});

test('tracks.findLockedTrackViolation allows unlocked overlap_switch reconciliation and guards track rename/reorder', () => {
  const before = makeMultitrackState();
  before.tracks[0].locked = true; // v1 locked, v2 unlocked
  before.boxes[2].start = 12; // b3 on v2 overlaps b1 on v1
  before.overlap_switches = [{ id: 'sw1', from: 'b1', to: 'b3', at: 24, fade: 0, sound: 'screen' }];

  // Direct edit of overlap_switch while unlocked b3 is unchanged -> rejected
  const directSw = structuredClone(before);
  directSw.overlap_switches[0].at = 30;
  assert.equal(tracks.findLockedTrackViolation(before, directSw)?.path, '/timeline/overlap_switches');

  // Moving unlocked b3 + clamping sw1 -> allowed
  const movedB3 = structuredClone(before);
  movedB3.boxes[2].start = 24;
  movedB3.overlap_switches[0].at = 32;
  assert.equal(tracks.findLockedTrackViolation(before, movedB3), null);

  // Deleting unlocked b3 + removing sw1 -> allowed
  const deletedB3 = structuredClone(before);
  deletedB3.boxes = deletedB3.boxes.filter((b) => b.id !== 'b3');
  deletedB3.overlap_switches = [];
  assert.equal(tracks.findLockedTrackViolation(before, deletedB3), null);

  // Renaming locked track v1 -> rejected
  const renamed = structuredClone(before);
  renamed.tracks[0].name = 'Renamed';
  assert.equal(tracks.findLockedTrackViolation(before, renamed)?.path, '/timeline/tracks');

  // Reordering locked track v1 past v2 -> rejected
  const reordered = structuredClone(before);
  [reordered.tracks[0], reordered.tracks[1]] = [reordered.tracks[1], reordered.tracks[0]];
  assert.equal(tracks.findLockedTrackViolation(before, reordered)?.path, '/timeline/tracks');

  // Adding a new unlocked video track v3 -> allowed
  const addedTrack = structuredClone(before);
  addedTrack.tracks.push({ id: 'v3', type: 'video', name: 'Video 3' });
  assert.equal(tracks.findLockedTrackViolation(before, addedTrack), null);
});




