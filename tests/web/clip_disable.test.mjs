import test from 'node:test';
import assert from 'node:assert/strict';
import { installDom, findAll } from './fake_dom.mjs';

const model = await import('../../web/h3c_timeline_model.mjs');
const tracks = await import('../../web/h3c_tracks.mjs');
const { buildSequencePlaylist, hasPlayableSequence, isAudioTrackAudible } = await import('../../web/h3c_sequence_player.mjs');
const { CHARACTER_SHORTCUTS, STUDIO_SHORTCUTS, matchesCharacterShortcut } = await import('../../web/h3c_shortcuts.mjs');
const { applyBulkDisabled, summarizeBulkSelection } = await import('../../web/h3c_bulk_inspector.mjs');

test('clipDisabled, setClipDisabled, parseState, serialize, and clip-edits-1 requires', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    prompt: 'Test',
    boxes: [
      { id: 'c1', frames: 39, prompt: 'One', seed: 1 },
      { id: 'c2', frames: 22, prompt: 'Two', seed: 2, disabled: true },
    ],
  }));
  assert.equal(model.clipDisabled(state.boxes[0]), false);
  assert.equal(model.clipDisabled(state.boxes[1]), true);
  assert.equal(model.hasClipEdits(state), true);
  assert.ok(model.requiredFeatures(state).includes('clip-edits-1'));

  const out = JSON.parse(model.serialize(state));
  assert.equal('disabled' in out.boxes[0], false);
  assert.equal(out.boxes[1].disabled, true);
  assert.ok(out.requires.includes('clip-edits-1'));

  const res = model.setClipDisabled(state, [1], false);
  assert.equal(res.changed, true);
  assert.equal(model.clipDisabled(state.boxes[1]), false);
  const out2 = JSON.parse(model.serialize(state));
  assert.equal('disabled' in out2.boxes[1], false);
  assert.equal((out2.requires ?? []).includes('clip-edits-1'), false);
});

test('tracks.visibleSpans skips disabled clips while keeping placements intact', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    requires: ['timeline-tracks-1', 'clip-edits-1'],
    tracks: [{ id: 't1', name: 'V1' }, { id: 't2', name: 'V2' }],
    boxes: [
      { id: 'v1', track: 't1', start: 0, frames: 73, prompt: 'Main', seed: 1 },
      { id: 'v2', track: 't2', start: 20, frames: 22, prompt: 'B-roll', seed: 2, disabled: true },
    ],
  }));
  const pl = tracks.placements(state);
  assert.equal(pl.length, 2);
  assert.equal(pl.find((p) => p.id === 'v2').start, 20);
  assert.equal(pl.find((p) => p.id === 'v2').end, 42);

  const vis = tracks.visibleSpans(state);
  assert.deepEqual(vis, [{ start: 0, end: 73, id: 'v1' }]);
});

test('buildSequencePlaylist skips disabled clips and continues past unrendered disabled clips', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1'],
    boxes: [
      { id: 'c1', frames: 39, prompt: 'Shot 1', seed: 1 },
      { id: 'c2', frames: 22, cut: true, prompt: 'Unrendered disabled', seed: 2, disabled: true },
      { id: 'c3', frames: 22, cut: true, prompt: 'Shot 3', seed: 3 },
    ],
  }));
  const status = {
    boxes: [
      { id: 'c1', status: 'done', video: { file: 'c1.mp4', frames: 39 } },
      { id: 'c2', status: 'pending' },
      { id: 'c3', status: 'done', video: { file: 'c3.mp4', frames: 22 } },
    ],
  };
  const playlist = buildSequencePlaylist(state, status, (f) => `/view/${f.file}`);
  assert.notEqual(playlist.mode, 'none');
  assert.equal(playlist.totalFrames, 83);
  assert.deepEqual(
    playlist.segments.map((s) => ({ kind: s.kind, boxId: s.boxId ?? null, frames: s.timelineFrames })),
    [
      { kind: 'box', boxId: 'c1', frames: 39 },
      { kind: 'gap', boxId: null, frames: 22 },
      { kind: 'box', boxId: 'c3', frames: 22 },
    ],
  );
});

test('CHARACTER_SHORTCUTS and STUDIO_SHORTCUTS register D toggleDisable obeying SHORTCUT_MODES', () => {
  assert.equal(CHARACTER_SHORTCUTS.toggleDisable.key, 'd');
  assert.equal(CHARACTER_SHORTCUTS.toggleDisable.code, 'KeyD');
  const editingGroup = STUDIO_SHORTCUTS.find((g) => g.category === 'Editing and Marking');
  assert.ok(editingGroup.items.some((it) => it.action === 'toggleDisable' && it.keys.join('+') === 'D'));

  const plainD = { key: 'd', code: 'KeyD', altKey: false, shiftKey: false, ctrlKey: false, metaKey: false };
  const altShiftD = { key: 'D', code: 'KeyD', altKey: true, shiftKey: true, ctrlKey: false, metaKey: false };

  assert.equal(matchesCharacterShortcut(plainD, 'toggleDisable', 'single'), true);
  assert.equal(matchesCharacterShortcut(plainD, 'toggleDisable', 'modifier'), false);
  assert.equal(matchesCharacterShortcut(altShiftD, 'toggleDisable', 'modifier'), true);
  assert.equal(matchesCharacterShortcut(plainD, 'toggleDisable', 'off'), false);
  assert.equal(matchesCharacterShortcut(altShiftD, 'toggleDisable', 'off'), false);
});

test('bulk inspector summarizeBulkSelection and applyBulkDisabled handle mixed and uniform states', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    boxes: [
      { id: 'c1', frames: 39, prompt: 'A', seed: 1 },
      { id: 'c2', frames: 22, prompt: 'B', seed: 2, disabled: true },
    ],
  }));
  const mixed = summarizeBulkSelection(state, [0, 1]);
  assert.equal(mixed.disabled.mixed, true);

  applyBulkDisabled(state, [0, 1], true);
  const allOff = summarizeBulkSelection(state, [0, 1]);
  assert.equal(allOff.disabled.mixed, false);
  assert.equal(allOff.disabled.value, true);

  applyBulkDisabled(state, [0, 1], false);
  const allOn = summarizeBulkSelection(state, [0, 1]);
  assert.equal(allOn.disabled.mixed, false);
  assert.equal(allOn.disabled.value, false);
});

test('Studio.key D toggles disabled on video clips, muted on audio clips, bypass on bridges/patches, with undo and UI state', async () => {
  installDom();
  const baseCreateElement = document.createElement;
  document.createElement = (tag) => {
    const node = baseCreateElement(tag);
    node.querySelectorAll = (sel) => findAll(node, (n) => n !== node && (
      sel.startsWith('.') ? n.classList?.contains(sel.slice(1)) : n.tagName === sel.toUpperCase()
    ));
    node.querySelector = (sel) => node.querySelectorAll(sel)[0] ?? null;
    node.setCustomValidity = () => {};
    node.validity = { valid: true };
    return node;
  };
  const { TimelineEditor } = await import('../../web/h3c_timeline_editor.mjs');
  const { Studio } = await import('../../web/h3c_studio.mjs');

  const history = [];
  let currentJson = JSON.stringify({
    version: 1,
    requires: ['clip-edits-1', 'audio-mix-1', 'join-bridges-1'],
    prompt: 'Studio D test',
    boxes: [
      {
        id: 'c1', frames: 39, prompt: 'Clip 1', seed: 1,
        patches: [{ id: 'p1', kind: 'audio_patch', audio_mode: 'mute', in_frame: 0, out_frame: 17 }],
      },
      { id: 'c2', frames: 22, cut: true, prompt: 'Clip 2', seed: 2 },
    ],
    bridges: [{ before: 'c2', mode: 'insert', frames: 12, seed: 9, prompt: 'Bridge' }],
    audio_clips: [{ slot: 'audio1', start: 0, duration: 2 }],
  });

  const host = {
    read: () => currentJson,
    write: (text) => { currentJson = text; },
    changed: () => {},
    context: () => 39,
    connected: () => ({ images: [], audios: ['audio1'], videos: [] }),
    viewUrl: (f) => `/view/${f}`,
    status: () => null,
    undoStep: () => { history.push(currentJson); },
    undo: () => {
      if (history.length > 1) {
        history.pop();
        currentJson = history[history.length - 1];
        host.editor.load(currentJson);
      }
    },
    size: () => ({ width: 1280, height: 720 }),
    hasVideo: () => true,
    feeding: () => false,
    watch: () => null,
  };

  const editor = new TimelineEditor(host);
  host.editor = editor;
  editor.load(currentJson);
  history.push(currentJson);

  const studio = Object.create(Studio.prototype);
  studio.host = host;
  studio.inspectorTarget = { kind: 'clip', box: 'c1' };
  studio.isTimelineExpanded = () => false;

  // 1. Video clip single toggle via D + undo
  assert.equal(studio.toggleSelectedDisabled(), true);
  assert.equal(editor.state.boxes[0].disabled, true);
  assert.equal(editor.clipEnabledInput.checked, false);

  // Compact timeline DOM reflects disabled class, badge, and aria-label
  const boxEls = findAll(editor.root, (n) => n.classList?.contains('h3ct-box'));
  assert.equal(boxEls[0].classList.contains('is-disabled'), true);
  assert.equal(boxEls[0].dataset.disabled, '1');
  assert.ok(findAll(boxEls[0], (n) => n.classList?.contains('h3ct-disabled-badge')).length > 0);
  assert.match(boxEls[0].getAttribute('aria-label') ?? '', /disabled/i);

  // Undo restores enabled state
  host.undo();
  assert.equal(editor.state.boxes[0].disabled, undefined);
  assert.equal(editor.clipEnabledInput.checked, true);

  // 2. Multi-selected video clips toggle all off, then all back on
  editor.selectedIds = new Set(['c1', 'c2']);
  assert.equal(studio.toggleSelectedDisabled(), true);
  assert.equal(editor.state.boxes[0].disabled, true);
  assert.equal(editor.state.boxes[1].disabled, true);
  assert.equal(studio.toggleSelectedDisabled(), true);
  assert.equal(editor.state.boxes[0].disabled, undefined);
  assert.equal(editor.state.boxes[1].disabled, undefined);

  // 3. Audio clip selected -> D toggles muted
  studio.inspectorTarget = { kind: 'audio', slot: 'audio1' };
  assert.equal(studio.toggleSelectedDisabled(), true);
  assert.equal(editor.state.audio_clips[0].muted, true);
  assert.equal(studio.toggleSelectedDisabled(), true);
  assert.equal(editor.state.audio_clips[0].muted, undefined);

  // 4. Patch selected -> D toggles bypass
  studio.inspectorTarget = { kind: 'patch', boxId: 'c1', patchId: 'p1' };
  assert.equal(studio.toggleSelectedDisabled(), true);
  assert.equal(editor.state.boxes[0].patches[0].bypass, true);
  assert.equal(studio.toggleSelectedDisabled(), true);
  assert.equal(editor.state.boxes[0].patches[0].bypass, false);

  // 5. Bridge selected in expanded timeline -> D toggles bypass
  studio.isTimelineExpanded = () => true;
  editor.expandedTimeline = {
    isCalmDeselected: () => false,
    selectedBridgeBefore: () => 'c2',
    selectedAudioSlot: () => null,
  };
  assert.equal(studio.toggleSelectedDisabled(), true);
  assert.equal(editor.state.bridges[0].bypass, true);
  assert.equal(studio.toggleSelectedDisabled(), true);
  assert.equal(editor.state.bridges[0].bypass, undefined);

  // 6. Audio popover/focus active in expanded timeline while inspectorTarget is still 'clip' -> D mutes audio clip
  studio.inspectorTarget = { kind: 'clip', box: 'c1' };
  editor.expandedTimeline = {
    isCalmDeselected: () => false,
    selectedBridgeBefore: () => null,
    selectedAudioSlot: () => 'audio1',
  };
  assert.equal(studio.toggleSelectedDisabled(), true);
  assert.equal(editor.state.audio_clips[0].muted, true);
  assert.equal(editor.state.boxes[0].disabled, undefined);
  assert.equal(studio.toggleSelectedDisabled(), true);
  assert.equal(editor.state.audio_clips[0].muted, undefined);

  // 7. clipEnabledInput rolls back checked state when setClipsDisabled returns false
  const origSetClipsDisabled = editor.setClipsDisabled.bind(editor);
  editor.setClipsDisabled = () => false;
  editor.clipEnabledInput.checked = false;
  editor.clipEnabledInput.dispatchEvent(new Event('change'));
  assert.equal(editor.clipEnabledInput.checked, true);
  editor.setClipsDisabled = origSetClipsDisabled;
});

test('hasPlayableSequence, buildSequencePlaylist full mode, insert bridges, and isAudioTrackAudible handle disabled clips', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1', 'join-bridges-1'],
    boxes: [
      { id: 'c1', frames: 39, prompt: 'Disabled first', seed: 1, disabled: true },
      { id: 'c2', frames: 22, cut: true, prompt: 'Rendered second', seed: 2 },
    ],
    bridges: [
      { before: 'c2', mode: 'insert', frames: 12, seed: 9, prompt: 'Insert after disabled' },
    ],
  }));
  const status = {
    boxes: [
      { id: 'c1', status: 'pending' },
      { id: 'c2', status: 'done', video: { file: 'c2.mp4', frames: 22 } },
    ],
    bridges: [
      { box: 'c2', video: { file: 'br.mp4', frames: 12 } },
    ],
  };

  // Clip 1 disabled & unrendered, Clip 2 rendered -> still playable
  assert.equal(hasPlayableSequence(state, status), true);

  const playlist = buildSequencePlaylist(state, status, (f) => `/view/${f.file}`);
  // Mode must reach 'full' when all enabled boxes are rendered, and insert bridge after disabled Clip 1 must be skipped
  assert.equal(playlist.mode, 'full');
  assert.equal(playlist.totalBoxes, 1);
  assert.equal(playlist.renderedBoxes, 1);
  assert.deepEqual(
    playlist.segments.map((s) => ({ kind: s.kind, boxId: s.boxId ?? null, frames: s.timelineFrames })),
    [
      { kind: 'gap', boxId: null, frames: 39 },
      { kind: 'box', boxId: 'c2', frames: 22 },
    ],
  );

  // All clips disabled -> hasPlayableSequence returns false even if files exist
  const allDisabled = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1'],
    boxes: [
      { id: 'c1', frames: 39, prompt: 'A', seed: 1, disabled: true },
      { id: 'c2', frames: 22, cut: true, prompt: 'B', seed: 2, disabled: true },
    ],
  }));
  const allRendered = {
    boxes: [
      { id: 'c1', status: 'done', video: { file: 'c1.mp4', frames: 39 } },
      { id: 'c2', status: 'done', video: { file: 'c2.mp4', frames: 22 } },
    ],
  };
  assert.equal(hasPlayableSequence(allDisabled, allRendered), false);

  // Audio audibility aligns with delivery.is_audio_clip_audible on disabled
  assert.equal(isAudioTrackAudible({ slot: 'audio1', disabled: true }, []), false);
  assert.equal(isAudioTrackAudible({ slot: 'audio1', muted: false }, []), true);
});

test('TrackEditor.clip renders disabled styling, badge, and aria-label on compact multi-track clips', async () => {
  installDom();
  const baseCreateElement = document.createElement;
  document.createElement = (tag) => {
    const node = baseCreateElement(tag);
    node.querySelectorAll = (sel) => findAll(node, (n) => n !== node && (
      sel.startsWith('.') ? n.classList?.contains(sel.slice(1)) : n.tagName === sel.toUpperCase()
    ));
    node.querySelector = (sel) => node.querySelectorAll(sel)[0] ?? null;
    node.setCustomValidity = () => {};
    node.validity = { valid: true };
    return node;
  };
  const { TimelineEditor } = await import('../../web/h3c_timeline_editor.mjs');
  const docJson = JSON.stringify({
    version: 1,
    requires: ['timeline-tracks-1', 'clip-edits-1'],
    tracks: [{ id: 't1', type: 'video', name: 'V1' }, { id: 't2', type: 'video', name: 'V2' }],
    boxes: [
      { id: 'v1', track: 't1', start: 0, frames: 39, prompt: 'Main', seed: 1 },
      { id: 'v2', track: 't2', start: 10, frames: 22, prompt: 'Cutaway', seed: 2, disabled: true },
    ],
  });
  let current = docJson;
  const host = {
    read: () => current,
    write: (text) => { current = text; },
    changed: () => {},
    context: () => 39,
    connected: () => ({ images: [], audios: [], videos: [] }),
    viewUrl: (f) => `/view/${f}`,
    status: () => null,
    undoStep: () => {},
    size: () => ({ width: 1280, height: 720 }),
    hasVideo: () => true,
    feeding: () => false,
    watch: () => null,
  };
  const editor = new TimelineEditor(host);
  editor.load(docJson);
  const trackClips = findAll(editor.root, (n) => n.classList?.contains('h3ct-track-clip'));
  const disabledClip = trackClips.find((n) => n.dataset?.boxId === 'v2');
  assert.ok(disabledClip, 'expected compact multi-track clip for v2');
  assert.equal(disabledClip.classList.contains('is-disabled'), true);
  assert.equal(disabledClip.dataset.disabled, '1');
  assert.match(disabledClip.getAttribute('aria-label') ?? '', /disabled/i);
  assert.ok(findAll(disabledClip, (n) => n.classList?.contains('h3ct-disabled-badge')).length > 0);
});
