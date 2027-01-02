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
