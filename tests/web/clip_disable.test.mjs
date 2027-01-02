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

test('tracks.outputSpans skips insert/flf2va bridges adjacent to disabled clips (Python parity)', () => {
  const single = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1', 'join-bridges-1'],
    boxes: [
      { id: 'c1', frames: 24, prompt: 'A', seed: 1 },
      { id: 'c2', frames: 24, cut: true, prompt: 'B', seed: 2, disabled: true },
      { id: 'c3', frames: 24, cut: true, prompt: 'C', seed: 3 },
      { id: 'c4', frames: 24, cut: true, prompt: 'D', seed: 4 },
    ],
    bridges: [
      { before: 'c2', mode: 'insert', frames: 15, prompt: 'ToDisabled', seed: 7 },
      { before: 'c3', mode: 'flf2va', frames: 15, prompt: 'FromDisabled', seed: 8 },
      { before: 'c4', mode: 'insert', frames: 15, prompt: 'EnabledPair', seed: 9 },
    ],
  }));
  const spans = tracks.outputSpans(single);
  const bridgeIds = spans.filter((s) => s.bridgeId).map((s) => s.bridgeId);
  assert.deepEqual(bridgeIds, ['c4']);
  assert.equal(spans.at(-1).outputEnd, 24 * 4 + 15);
});

test('model.isLoopTrimActive returns false when trailing looped clip is disabled (Python parity)', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1'],
    boxes: [
      { id: 'c1', frames: 24, prompt: 'A', seed: 1 },
      { id: 'c2', frames: 24, cut: true, prompt: 'B', seed: 2, loop_to_start: true },
    ],
  }));
  assert.equal(model.isLoopTrimActive(state), true);
  model.setClipDisabled(state, 1, true);
  assert.equal(model.isLoopTrimActive(state), false);
});

test('Studio Export Dialog does not block export on disabled unrendered or missing clips (full and range scope)', async () => {
  installDom();
  globalThis.matchMedia ??= () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  globalThis.MutationObserver ??= class { observe() {} disconnect() {} };
  globalThis.innerWidth ??= 1280;
  globalThis.innerHeight ??= 800;
  globalThis.window ??= {
    addEventListener() {},
    removeEventListener() {},
    matchMedia: globalThis.matchMedia,
    innerWidth: 1280,
    innerHeight: 800,
  };
  document.addEventListener ??= () => {};
  document.removeEventListener ??= () => {};
  const baseCreateElement = document.createElement;
  document.createElement = (tag) => {
    const node = baseCreateElement(tag);
    node.style.setProperty ??= (k, v) => { node.style[k] = v; };
    node.style.removeProperty ??= (k) => { delete node.style[k]; };
    node.focus ??= () => { document.activeElement = node; };
    node.matches = (sel) => sel.startsWith('.') ? node.classList.contains(sel.slice(1)) : tag === sel;
    node.querySelectorAll = (sel) => findAll(node, (child) => child !== node && Boolean(child.matches?.(sel)));
    node.querySelector = (sel) => node.querySelectorAll(sel)[0] ?? null;
    return node;
  };
  const { Studio } = await import('../../web/h3c_studio.mjs');

  const makeStudio = (state, statusMap, markedRange = null) => {
    const studio = Object.create(Studio.prototype);
    for (const name of [
      'screen', 'badge', 'hint', 'fullButton', 'exportMasterButton', 'exportDialogButton', 'exportInterchangeButton',
      'takeButton', 'switchButton', 'fullLinks', 'takeLinks', 'takeOpen', 'takeDownload',
      'pinButton', 'pinMenu', 'pinNote', 'soundtrackNote', 'exportStatus', 'exportProgress', 'exportMessage',
    ]) {
      studio[name] = document.createElement('div');
    }
    studio.root = document.createElement('div');
    studio.root.hidden = false;
    studio.mobileMedia = { matches: false };
    studio.view = null;
    studio.sequencePlayer = null;
    const editor = {
      selected: 0,
      state,
      status: {
        ok: true,
        boxes: state.boxes.map((b) => ({ id: b.id, ...(statusMap[b.id] ?? { status: 'waiting' }) })),
        interchange: { fcpxml: true, edl: true },
      },
      statusOf(box) { return statusMap[box.id] ?? { status: 'waiting' }; },
      host: { projectAttached: false },
      box() { return this.state.boxes[this.selected]; },
      cast: { pinTargets: () => [] },
    };
    studio.host = {
      editor,
      runningBox: () => null,
      viewUrl: (f) => `/view/${f?.filename ?? f}`,
      buildVideo: () => Promise.resolve({ ok: true }),
      exportStems: () => Promise.resolve({ ok: true }),
      exportInterchange: () => Promise.resolve({ ok: true }),
    };
    if (markedRange) {
      studio.markedRange = () => markedRange;
    }
    return studio;
  };

  // Full scope: c2 is unrendered & disabled, c3 is missing & disabled -> export must remain unblocked
  const fullState = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1'],
    boxes: [
      { id: 'c1', frames: 24, prompt: 'A', seed: 1 },
      { id: 'c2', frames: 24, cut: true, prompt: 'B', seed: 2, disabled: true },
      { id: 'c3', frames: 24, cut: true, prompt: 'C', seed: 3, disabled: true },
    ],
  }));
  const fullStudio = makeStudio(fullState, {
    c1: { status: 'done', video: { file: { filename: 'c1.mp4' } } },
    c2: { status: 'waiting' },
    c3: { status: 'missing' },
  });
  const fullDialog = fullStudio.openExportDialog();
  const fullVideoBtn = findAll(fullDialog, (n) => n.tagName === 'BUTTON' && n.textContent === 'Export video')[0];
  const fullStemsBtn = findAll(fullDialog, (n) => n.tagName === 'BUTTON' && n.textContent === 'Export stems only')[0];
  const fullInterchangeBtn = findAll(fullDialog, (n) => n.tagName === 'BUTTON' && n.textContent === 'Export FCPXML / EDL')[0];
  assert.equal(fullVideoBtn.disabled, false);
  assert.equal(fullStemsBtn.disabled, false);
  assert.equal(fullInterchangeBtn.disabled, false);

  // Range scope with edit bridge touching disabled unrendered c2 -> export must remain unblocked
  const rangeState = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1', 'join-bridges-1'],
    boxes: [
      { id: 'c1', frames: 24, prompt: 'A', seed: 1 },
      { id: 'c2', frames: 24, cut: true, prompt: 'B', seed: 2, disabled: true },
    ],
    bridges: [
      { before: 'c2', mode: 'edit', left: 6, right: 6, prompt: 'EditBr', seed: 5 },
    ],
  }));
  const rangeStudio = makeStudio(
    rangeState,
    {
      c1: { status: 'done', video: { file: { filename: 'c1.mp4' } } },
      c2: { status: 'waiting' },
    },
    { inFrame: 0, outFrame: 30 },
  );
  const rangeDialog = rangeStudio.openExportDialog();
  const rangeVideoBtn = findAll(rangeDialog, (n) => n.tagName === 'BUTTON' && n.textContent === 'Export video')[0];
  assert.equal(rangeVideoBtn.disabled, false);
});

test('Expanded Timeline disable toggle, More overflow menu, interactive Disabled badge, scoped D, and shortcutMode copy', async () => {
  installDom();
  const body = document.createElement('body');
  document.body = body;
  const proto = Object.getPrototypeOf(document.createElement('div'));
  proto.getBoundingClientRect ??= () => ({ left: 0, top: 0, right: 1440, bottom: 900, width: 1440, height: 900 });
  proto.getClientRects ??= () => [proto.getBoundingClientRect()];
  proto.focus ??= function focus() { document.activeElement = this; };
  proto.blur ??= function blur() { if (document.activeElement === this) document.activeElement = null; };
  proto.scrollIntoView ??= () => {};
  proto.setCustomValidity ??= () => {};
  proto.validity ??= { valid: true };
  proto.click = function click() {
    if (!this.disabled) {
      this.dispatchEvent({ type: 'click', target: this, bubbles: true, button: 0, preventDefault() {}, stopPropagation() {} });
    }
  };
  proto.matches ??= function matches(sel) {
    const s = sel.trim();
    const parts = s.split('.');
    const tagPart = parts[0];
    const classes = parts.slice(1);
    if (tagPart && this.tagName !== tagPart.toUpperCase()) return false;
    return classes.every((c) => this.classList?.contains(c));
  };
  proto.querySelectorAll ??= function querySelectorAll(sel) {
    return findAll(this, (n) => n !== this && sel.split(',').some((p) => n.matches?.(p)));
  };
  proto.querySelector ??= function querySelector(sel) { return this.querySelectorAll(sel)[0] ?? null; };
  const baseCreateElement = document.createElement;
  document.createElement = (tag) => {
    const node = baseCreateElement(tag);
    node.style.setProperty ??= (k, v) => { node.style[k] = v; };
    node.style.removeProperty ??= (k) => { delete node.style[k]; };
    return node;
  };
  globalThis.window ??= globalThis;
  globalThis.innerWidth = 1440;
  globalThis.innerHeight = 900;
  globalThis.matchMedia ??= () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  globalThis.MutationObserver ??= class { observe() {} disconnect() {} };
  document.addEventListener ??= () => {};
  document.removeEventListener ??= () => {};

  const { TimelineEditor } = await import('../../web/h3c_timeline_editor.mjs');
  const { Studio } = await import('../../web/h3c_studio.mjs');

  const history = [];
  let currentJson = JSON.stringify({
    version: 1,
    requires: ['clip-edits-1', 'audio-mix-1', 'join-bridges-1'],
    prompt: 'Expanded disable test',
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

  const et = editor.expandedTimeline;
  assert.ok(et, 'expected ExpandedTimeline instance');
  et.controlBar.clientWidth = 1440;
  et.controlBar.scrollWidth = 1200;
  et.setActive(true);

  // 1. Wide context bar Disable/Enable toggle button (single clip + undo)
  const disableBtn = et._ctxDisableBtn;
  assert.ok(disableBtn, 'expected _ctxDisableBtn in persistent ctxBar');
  assert.equal(disableBtn.dataset.action, 'toggle-disable');
  assert.equal(disableBtn.hidden, false);
  assert.equal(disableBtn.textContent, 'Disable');
  assert.equal(disableBtn.getAttribute('aria-pressed'), 'false');
  assert.equal(disableBtn.classList.contains('is-active'), false);
  assert.match(disableBtn.title, /\(D\)$/);

  const beforeUndoLen = history.length;
  disableBtn.click();
  assert.equal(editor.state.boxes[0].disabled, true);
  assert.ok(history.length > beforeUndoLen, 'disabling via context bar records an undo step');
  assert.equal(disableBtn.textContent, 'Enable');
  assert.equal(disableBtn.getAttribute('aria-pressed'), 'true');
  assert.equal(disableBtn.classList.contains('is-active'), true);

  // 2. Interactive Disabled badge button re-enables clip immediately
  const badgeBtn = findAll(et.root, (n) => n.tagName === 'BUTTON' && n.dataset?.disabledBadge === 'c1')[0];
  assert.ok(badgeBtn, 'expected interactive Disabled <button> badge on editable clip card');
  assert.equal(badgeBtn.textContent, 'Disabled');
  assert.equal(badgeBtn.getAttribute('aria-label'), 'Re-enable Clip 1');
  assert.match(badgeBtn.title, /Click to re-enable \(D\)/);

  badgeBtn.click();
  assert.equal(editor.state.boxes[0].disabled, undefined);
  assert.equal(disableBtn.textContent, 'Disable');
  assert.equal(disableBtn.getAttribute('aria-pressed'), 'false');
  assert.equal(findAll(et.root, (n) => n.dataset?.disabledBadge === 'c1').length, 0);

  // 3. Multi-select: mixed state -> Disable (2) with aria-pressed="mixed" -> Enable (2) with aria-pressed="true"
  editor.setClipsDisabled([1], true);
  editor.selectedIds = new Set(['c1', 'c2']);
  et.render();
  assert.equal(disableBtn.textContent, 'Disable (2)');
  assert.equal(disableBtn.getAttribute('aria-pressed'), 'mixed');
  disableBtn.click();
  assert.equal(editor.state.boxes[0].disabled, true);
  assert.equal(editor.state.boxes[1].disabled, true);
  assert.equal(disableBtn.textContent, 'Enable (2)');
  assert.equal(disableBtn.getAttribute('aria-pressed'), 'true');
  disableBtn.click();
  assert.equal(editor.state.boxes[0].disabled, undefined);
  assert.equal(editor.state.boxes[1].disabled, undefined);
  editor.selectedIds = new Set(['c1']);
  et.render();

  // 4. Compact overflow More menu mirrors toggle-disable and executes toggle
  et.controlBar.clientWidth = 1024;
  et.render();
  assert.equal(disableBtn.hidden, true);
  assert.equal(et._ctxMoreBtn.hidden, false);
  et._ctxMoreBtn.click();
  const moreToggle = findAll(et.root, (n) => n.getAttribute?.('role') === 'menuitem' && n.dataset?.action === 'toggle-disable')[0];
  assert.ok(moreToggle, 'expected toggle-disable menuitem in compact More popover');
  assert.equal(moreToggle.textContent, 'Disable');
  moreToggle.click();
  assert.equal(editor.state.boxes[0].disabled, true);
  et.controlBar.clientWidth = 1440;
  et.render();

  // 5. shortcutMode formatting in both Expanded Timeline and Compact view
  editor.setShortcutMode('modifier');
  assert.match(disableBtn.title, /\(Alt\+Shift\+D\)$/);
  const modBadge = findAll(et.root, (n) => n.tagName === 'BUTTON' && n.dataset?.disabledBadge === 'c1')[0];
  assert.match(modBadge.title, /Click to re-enable \(Alt\+Shift\+D\)/);
  assert.match(editor.clipEnabledRow.title, /\(Alt\+Shift\+D\)$/);
  assert.match(editor.clipEnabledInput.getAttribute('aria-description') ?? '', /\(Alt\+Shift\+D\)$/);
  assert.equal(editor.clipEnabledHint.textContent, 'Disabled · press Alt+Shift+D to enable');

  editor.setShortcutMode('off');
  assert.doesNotMatch(disableBtn.title, /\bD\b|press D/i);
  assert.doesNotMatch(modBadge.title, /\bD\b|press D/i);
  assert.doesNotMatch(editor.clipEnabledRow.title, /\(D\)|press D/i);
  assert.doesNotMatch(editor.clipEnabledInput.getAttribute('aria-description') ?? '', /\(D\)|press D/i);
  assert.equal(editor.clipEnabledHint.textContent, 'Disabled');
  assert.equal(editor.clipEnabledHint.hidden, false);

  // Re-enable clip in 'off' mode and inspect Compact view -> Compact hint hides completely
  et.setActive(false);
  editor.setClipsDisabled([0], false);
  assert.equal(editor.clipEnabledHint.textContent, '');
  assert.equal(editor.clipEnabledHint.hidden, true);
  editor.setShortcutMode('single');
  assert.equal(editor.clipEnabledHint.textContent, 'Shortcut: D');
  assert.equal(editor.clipEnabledHint.hidden, false);
  et.setActive(true);

  // 6. Read-only mode: disables context bar button and renders Disabled badge as static <span>
  editor.setClipsDisabled([0], true);
  const savedEditableJson = currentJson;
  const roDoc = JSON.parse(currentJson);
  roDoc.requires = [...new Set([...(roDoc.requires ?? []), 'future-feature-9'])];
  currentJson = JSON.stringify(roDoc);
  editor.load();
  et.render();
  assert.ok(editor.readOnly.length > 0, 'expected readOnly timeline from unknown requires feature');
  assert.equal(disableBtn.disabled, true);
  const roBadge = findAll(et.root, (n) => n.dataset?.disabledBadge === 'c1')[0];
  assert.ok(roBadge, 'expected Disabled badge in read-only mode');
  assert.equal(roBadge.tagName, 'SPAN', 'read-only Disabled badge must be a static <span>');
  assert.doesNotMatch(roBadge.title, /press D/i);
  currentJson = savedEditableJson;
  editor.load();
  et.render();

  // 7. Prompt drafts blocked: disables context bar button and badge button
  const origPromptForm = editor.promptForm;
  editor.promptForm = { hasDrafts: () => true, canLeave: () => false };
  et.render();
  assert.equal(disableBtn.disabled, true);
  const draftBadge = findAll(et.root, (n) => n.tagName === 'BUTTON' && n.dataset?.disabledBadge === 'c1')[0];
  assert.ok(draftBadge);
  assert.equal(draftBadge.disabled, true);
  editor.promptForm = origPromptForm;
  et.render();

  // 8. Scoped D in Studio.toggleSelectedDisabled() ignores stale Compact inspectorTarget when expanded
  editor.setClipsDisabled([0], false);
  const studio = Object.create(Studio.prototype);
  studio.host = host;
  studio.isTimelineExpanded = () => true;

  // Stale Compact patch target must NOT toggle patch bypass when expanded
  studio.inspectorTarget = { kind: 'patch', boxId: 'c1', patchId: 'p1' };
  assert.equal(studio.toggleSelectedDisabled(), true);
  assert.equal(editor.state.boxes[0].disabled, true, 'expanded D should toggle selected clip');
  assert.equal(Boolean(editor.state.boxes[0].patches[0].bypass), false, 'stale Compact patch must not be mutated');

  // Stale Compact audio target must NOT mute audio clip when expanded audio slot is not selected
  studio.inspectorTarget = { kind: 'audio', slot: 'audio1' };
  assert.equal(studio.toggleSelectedDisabled(), true);
  assert.equal(editor.state.boxes[0].disabled, undefined, 'expanded D should re-enable selected clip');
  assert.equal(editor.state.audio_clips[0].muted, undefined, 'stale Compact audio target must not be mutated');

  // Stale Compact overlap/text target must still toggle expanded clip selection
  studio.inspectorTarget = { kind: 'overlap', box: 'c1' };
  assert.equal(studio.toggleSelectedDisabled(), true);
  assert.equal(editor.state.boxes[0].disabled, true);
  studio.inspectorTarget = { kind: 'text', slot: 't1' };
  assert.equal(studio.toggleSelectedDisabled(), true);
  assert.equal(editor.state.boxes[0].disabled, undefined);

  // Calm deselected in expanded mode still blocks D
  et._calmDeselected = true;
  studio.inspectorTarget = { kind: 'patch', boxId: 'c1', patchId: 'p1' };
  assert.equal(studio.toggleSelectedDisabled(), false);
  assert.equal(editor.state.boxes[0].disabled, undefined);
  assert.equal(Boolean(editor.state.boxes[0].patches[0].bypass), false);
});


