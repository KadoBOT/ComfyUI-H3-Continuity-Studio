import test from 'node:test';
import assert from 'node:assert/strict';
import {buttonNamed, findAll, installDom} from './fake_dom.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
import * as tracks from '../../web/h3c_tracks.mjs';
import {captureWindows} from '../../web/h3c_audio_windows.mjs';
import {
  conformTimedText,
  formatSrt,
  formatSrtTime,
  formatVtt,
  formatVttTime,
  importWhisper,
} from '../../web/h3c_timed_text.mjs';
import {AudioLanes} from '../../web/h3c_audio_lanes.mjs';
import {TranscriptPanel, findMatchingWordIndices} from '../../web/h3c_transcript_panel.mjs';

installDom();

const SHA = 'a'.repeat(64);
const AUDIO_FILE = {type: 'input', filename: 'dialogue.wav', subfolder: ''};

function makeTimedText({
  cues = [],
  words = undefined,
  sync_audio = false,
  audio_slot = 'audio1',
  enabled = true,
  start = 0,
  source_start = 0,
  duration = 12,
  direction = '',
  source_name = 'scene_take.json',
} = {}) {
  return {
    version: 1,
    source_name,
    source_sha256: SHA,
    enabled,
    audio_slot,
    sync_audio,
    start,
    source_start,
    duration,
    direction,
    cues,
    ...(words !== undefined ? {words} : {}),
  };
}

function makeEditor(rawState, {rendered = true, sequenceName = 'hero_cut'} = {}) {
  const state = model.parseState(JSON.stringify({version: 1, prompt: '', ...rawState}));
  let undoSteps = 0;
  let commits = 0;
  const inspected = [];
  const editor = {
    state,
    selected: 0,
    selectionAnchor: 0,
    selectedIds: new Set(state.boxes[0] ? [state.boxes[0].id] : []),
    readOnly: [],
    playheadFrame: null,
    rangeIn: null,
    rangeOut: null,
    get undoSteps() { return undoSteps; },
    get commits() { return commits; },
    inspected,
    host: {
      connected: () => ({audios: [], images: [], videos: [], video_audios: []}),
      context: () => 39,
      viewUrl: (f) => `/${f?.filename ?? ''}`,
      sequenceName: () => sequenceName,
      undoStep: () => { undoSteps += 1; },
    },
    isClipRendered: () => rendered,
    activeRange() {
      if (!Number.isFinite(this.rangeIn) || !Number.isFinite(this.rangeOut)) return null;
      return this.rangeOut > this.rangeIn ? {inFrame: this.rangeIn, outFrame: this.rangeOut} : null;
    },
    setRange(a, b) {
      const total = model.totalFrames(this.state);
      const lo = Math.max(0, Math.min(total, Math.round(Math.min(a, b))));
      const hi = Math.max(0, Math.min(total, Math.round(Math.max(a, b))));
      this.rangeIn = lo;
      this.rangeOut = hi > lo ? hi : null;
      return this.activeRange();
    },
    clearRange() {
      this.rangeIn = null;
      this.rangeOut = null;
    },
    setPlayhead(frame) {
      this.playheadFrame = Number.isFinite(frame) ? frame : null;
      this.onPlayheadChange?.(this.playheadFrame);
    },
    commit() {
      commits += 1;
    },
    inspect(target) {
      inspected.push(target);
    },
    inspectClip() {
      const box = this.state.boxes[this.selected];
      inspected.push({kind: 'clip', box: box?.id ?? null});
    },
  };
  return editor;
}

test('formatSrtTime, formatVttTime, formatSrt, and formatVtt obey exact SubRip and WebVTT specs', () => {
  assert.equal(formatSrtTime(0), '00:00:00,000');
  assert.equal(formatVttTime(0), '00:00:00.000');
  assert.equal(formatSrtTime(1.5), '00:00:01,500');
  assert.equal(formatVttTime(1.5), '00:00:01.500');
  // Boundary rollover (59.9999s -> 00:01:00,000, never :60,000)
  assert.equal(formatSrtTime(59.9999), '00:01:00,000');
  assert.equal(formatVttTime(3661.045), '01:01:01.045');

  assert.equal(formatSrt([]), '');
  assert.equal(formatVtt([]), 'WEBVTT\n');

  const cues = [
    {outputStartSec: 0.25, outputEndSec: 1.75, text: '  We move at dawn.  '},
    {outputStartSec: 2.0, outputEndSec: 4.125, text: 'Stay low\n\n  and watch the ridge --> east '},
  ];
  assert.equal(
    formatSrt(cues),
    '1\n00:00:00,250 --> 00:00:01,750\nWe move at dawn.\n\n'
    + '2\n00:00:02,000 --> 00:00:04,125\nStay low\nand watch the ridge --> east\n',
  );
  assert.equal(
    formatVtt(cues),
    'WEBVTT\n\n'
    + '1\n00:00:00.250 --> 00:00:01.750\nWe move at dawn.\n\n'
    + '2\n00:00:02.000 --> 00:00:04.125\nStay low\nand watch the ridge -> east\n',
  );
});

test('conformTimedText accounts for non-destructive trim_in/trim_out, inserted bridges, and zero-time/bypassed bridges', () => {
  const tt = makeTimedText({
    duration: 8,
    cues: [
      {id: 'c1', start: 0.2, end: 0.8, text: 'Trimmed head'},
      {id: 'c2', start: 1.5, end: 2.5, text: 'Kept in clip one'},
      {id: 'c3', start: 3.2, end: 3.8, text: 'Trimmed tail'},
      {id: 'c4', start: 4.1, end: 4.4, text: 'Trimmed clip two head'},
      {id: 'c5', start: 5.0, end: 6.0, text: 'Shifted after bridge'},
    ],
    words: [
      {id: 'w1', start: 0.2, end: 0.8, text: 'Trimmed'},
      {id: 'w2', start: 1.5, end: 2.0, text: 'Kept'},
      {id: 'w3', start: 2.0, end: 2.5, text: 'one'},
      {id: 'w4', start: 5.0, end: 5.5, text: 'Shifted'},
      {id: 'w5', start: 5.5, end: 6.0, text: 'after'},
    ],
  });

  // Clip 1: 96f (4s) trimmed to [24..72) -> visible 48f (2.0s), playing base 1.0..3.0s at output 0.0..2.0s.
  // Bridge before Clip 2: flf2va 24f (1.0s) -> occupies output 2.0..3.0s.
  // Clip 2: 96f (4s) trimmed to [12..96) -> visible 84f (3.5s), playing base 4.5..8.0s at output 3.0..6.5s (timeline f48..f132).
  const state = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    requires: ['clip-edits-1', 'join-bridges-1'],
    boxes: [
      {id: 'a', frames: 96, exact: true, cut: true, trim_in: 24, trim_out: 72, prompt: 'One.'},
      {id: 'b', frames: 96, exact: true, cut: true, trim_in: 12, trim_out: 96, prompt: 'Two.'},
    ],
    bridges: [
      {before: 'b', mode: 'flf2va', frames: 24, prompt: 'Smooth bridge'},
    ],
    timed_text: tt,
  }));

  const conformed = conformTimedText(state);
  assert.equal(conformed.totalTimelineFrames, 48 + 84);
  assert.equal(conformed.totalOutputSec, 2.0 + 1.0 + 3.5);
  assert.deepEqual(
    conformed.cues.map((c) => [c.id, Number(c.outputStartSec.toFixed(3)), Number(c.outputEndSec.toFixed(3))]),
    [
      ['c2', 0.5, 1.5],
      ['c5', 3.5, 4.5],
    ],
  );
  // Word frame mapping accounts for trim_in & clip offsets (NOT bridge frames, since timeline playhead uses timeline frames):
  assert.deepEqual(
    conformed.words.map((w) => [w.text, w.inFrame, w.outFrame, w.localInFrame, w.localOutFrame, w.outputStartSec]),
    [
      ['Kept', 12, 24, 36, 48, 0.5],
      ['one', 24, 36, 48, 60, 1.0],
      ['Shifted', 60, 72, 24, 36, 3.5],
      ['after', 72, 84, 36, 48, 4.0],
    ],
  );

  // Bypassing the bridge or changing it to zero-time `edit` removes the +1.0s output offset
  state.bridges[0].bypass = true;
  assert.deepEqual(
    conformTimedText(state).cues.map((c) => [c.id, c.outputStartSec, c.outputEndSec]),
    [['c2', 0.5, 1.5], ['c5', 2.5, 3.5]],
  );

  state.bridges = [{before: 'b', mode: 'edit', left: 12, right: 17, prompt: 'Zero-time edit'}];
  assert.deepEqual(
    conformTimedText(state).cues.map((c) => [c.id, c.outputStartSec, c.outputEndSec]),
    [['c2', 0.5, 1.5], ['c5', 2.5, 3.5]],
  );
});

test('conformTimedText handles razor-split source_box trims, box_windows, and through_bridges audio sync', () => {
  // 1. Razor-split clip sharing source_box with interior pause trimmed out ([0..72) + [120..192))
  const splitState = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    requires: ['clip-edits-1'],
    boxes: [
      {id: 'a', frames: 192, exact: true, cut: true, trim_in: 0, trim_out: 72, source_take: 'T1', prompt: 'Part 1'},
      {id: 'b', frames: 192, exact: true, cut: true, trim_in: 120, trim_out: 192, source_take: 'T1', source_box: 'a', prompt: 'Part 2'},
    ],
    timed_text: makeTimedText({
      duration: 8,
      cues: [
        {id: 'c1', start: 1.0, end: 2.0, text: 'First half'},
        {id: 'c2', start: 3.3, end: 4.7, text: 'Deleted filler pause'},
        {id: 'c3', start: 6.0, end: 7.0, text: 'Second half'},
      ],
    }),
  }));
  assert.deepEqual(
    conformTimedText(splitState).cues.map((c) => [c.text, c.outputStartSec, c.outputEndSec]),
    [
      ['First half', 1.0, 2.0],
      ['Second half', 4.0, 5.0],
    ],
  );

  // 2. Synced audio with box_windows + insert bridge vs through_bridges
  const baseSpans = [{id: 'a', start: 0, duration: 4}, {id: 'b', start: 4, duration: 4}];
  const audioClip = {slot: 'audio1', file: AUDIO_FILE, start: 0, source_start: 0, duration: 8, in_full_video: true};
  audioClip.box_windows = captureWindows(audioClip, baseSpans, {file: AUDIO_FILE});

  const syncedDoc = {
    version: 1,
    prompt: '',
    requires: ['box-audio-windows-1', 'clip-edits-1'],
    boxes: [
      {id: 'a', frames: 96, exact: true, cut: true, trim_in: 24, trim_out: 96, prompt: 'A'},
      {id: 'b', frames: 96, exact: true, cut: true, prompt: 'B'},
    ],
    bridges: [{before: 'b', mode: 'insert', frames: 12, prompt: ''}], // +0.5s bridge at 3.0s output
    audio_clips: [audioClip],
    timed_text: makeTimedText({
      sync_audio: true,
      audio_slot: 'audio1',
      duration: 8,
      cues: [
        {id: 'c0', start: 0.2, end: 0.8, text: 'Cut head'},
        {id: 'c1', start: 1.0, end: 2.0, text: 'In box A'},
        {id: 'c2', start: 3.1, end: 3.4, text: 'Bridge lyric'},
        {id: 'c3', start: 5.0, end: 6.0, text: 'In box B'},
      ],
    }),
  };
  const pausedState = model.parseState(JSON.stringify(syncedDoc));
  assert.deepEqual(
    conformTimedText(pausedState).cues.map((c) => [c.id, c.outputStartSec, c.outputEndSec]),
    [
      ['c1', 0.0, 1.0],
      ['c2', 2.1, 2.4],
      ['c3', 4.5, 5.5],
    ],
  );

  // With through_bridges: true, recording plays continuously across the 0.5s bridge
  const throughDoc = structuredClone(syncedDoc);
  throughDoc.requires.push('audio-through-bridges-1');
  throughDoc.audio_clips[0].through_bridges = true;
  throughDoc.timed_text.cues = [
    {id: 'b_lyric', start: 4.1, end: 4.4, text: 'Sung under bridge'},
    {id: 'after_b', start: 5.0, end: 6.0, text: 'Sung in box B'},
  ];
  const throughState = model.parseState(JSON.stringify(throughDoc));
  assert.deepEqual(
    conformTimedText(throughState).cues.map((c) => [c.id, Number(c.outputStartSec.toFixed(3)), Number(c.outputEndSec.toFixed(3))]),
    [
      ['b_lyric', 3.1, 3.4],
      ['after_b', 4.0, 5.0],
    ],
  );
});

test('conformTimedText ignores V2-occluded V1 inserting bridges in multi-track mode', () => {
  const doc = {
    version: 1,
    prompt: '',
    requires: ['tracks-1', 'join-bridges-1'],
    tracks: [
      {id: 'v1', type: 'video', name: 'Video 1'},
      {id: 'v2', type: 'video', name: 'Video 2'},
    ],
    boxes: [
      {id: 'a1', frames: 24, exact: true, cut: true, track: 'v1', start: 0, prompt: 'A1'},
      {id: 'a2', frames: 24, exact: true, cut: true, track: 'v1', start: 24, prompt: 'A2'},
      {id: 'c1', frames: 24, exact: true, cut: true, track: 'v2', start: 12, prompt: 'Cutaway'},
    ],
    bridges: [
      {before: 'a2', mode: 'insert', frames: 12, prompt: 'V1 bridge'},
    ],
    timed_text: makeTimedText({
      duration: 2.0,
      cues: [
        {id: 'after_cut', start: 1.5, end: 2.0, text: 'After occluded cut'},
      ],
    }),
  };
  const occludedState = model.parseState(JSON.stringify(doc));
  const occluded = conformTimedText(occludedState);
  assert.equal(occluded.totalOutputSec, 2.0);
  assert.deepEqual(
    occluded.cues.map((c) => [c.id, Number(c.outputStartSec.toFixed(3)), Number(c.outputEndSec.toFixed(3))]),
    [['after_cut', 1.5, 2.0]],
  );

  // Disabling the V2 cutaway exposes the V1 seam, so the +0.5s bridge shifts the cue
  const unoccludedDoc = structuredClone(doc);
  unoccludedDoc.boxes[2].disabled = true;
  const unoccludedState = model.parseState(JSON.stringify(unoccludedDoc));
  const unoccluded = conformTimedText(unoccludedState);
  assert.equal(unoccluded.totalOutputSec, 2.5);
  assert.deepEqual(
    unoccluded.cues.map((c) => [c.id, Number(c.outputStartSec.toFixed(3)), Number(c.outputEndSec.toFixed(3))]),
    [['after_cut', 2.0, 2.5]],
  );
});

test('AudioLanes.renderText mounts interactive TranscriptPanel, preserves error display, and supports search & karaoke sync', () => {
  const whisper = importWhisper({
    segments: [
      {
        start: 0.0,
        end: 2.0,
        text: ' We move at dawn.',
        words: [
          {word: ' We', start: 0.0, end: 0.5},
          {word: ' move', start: 0.5, end: 1.0},
          {word: ' at', start: 1.0, end: 1.5},
          {word: ' dawn.', start: 1.5, end: 2.0},
        ],
      },
      {
        start: 4.5,
        end: 6.5,
        text: ' Hold the northern gate.',
        words: [
          {word: ' Hold', start: 4.5, end: 5.0},
          {word: ' the', start: 5.0, end: 5.5},
          {word: ' northern', start: 5.5, end: 6.0},
          {word: ' gate.', start: 6.0, end: 6.5},
        ],
      },
    ],
  }, 'script.json', SHA);

  const editor = makeEditor({
    boxes: [
      {id: 'a', frames: 96, exact: true, cut: true, prompt: 'Clip 1'},
      {id: 'b', frames: 96, exact: true, cut: true, prompt: 'Clip 2'},
    ],
    timed_text: whisper,
  });

  const lanes = new AudioLanes(editor);
  lanes.renderText();
  assert.equal(lanes.transcriptPanel?.constructor?.name, 'TranscriptPanel');
  assert.equal(lanes.textSummary, lanes.transcriptPanel.root);

  const wordEls = findAll(lanes.textSummary, (n) => n.classList?.contains('h3ctp-word'));
  assert.equal(wordEls.length, 8);
  assert.deepEqual(wordEls.map((n) => n.textContent), ['We', 'move', 'at', 'dawn.', 'Hold', 'the', 'northern', 'gate.']);

  // Live Karaoke Playhead Sync across integer and fractional frames
  editor.setPlayhead(15); // 15 / 24 = 0.625s -> 'move' (f12..f24)
  assert.ok(wordEls[1].classList.contains('is-karaoke-active'), 'move is karaoke-active at f15');
  assert.ok(wordEls[0].classList.contains('is-karaoke-past'), 'We is marked past at f15');
  assert.ok(!wordEls[2].classList.contains('is-karaoke-active'));

  editor.setPlayhead(135.4); // 135.4 / 24 = 5.641s -> 'northern' (5.5..6.0s) in Clip 2
  assert.ok(wordEls[6].classList.contains('is-karaoke-active'), 'northern is karaoke-active at fractional f135.4');
  const clipEls = findAll(lanes.textSummary, (n) => n.classList?.contains('h3ctp-clip'));
  assert.equal(clipEls.length, 2);
  assert.ok(!clipEls[0].classList.contains('is-active-clip'));
  assert.ok(clipEls[1].classList.contains('is-active-clip'));

  // Instant Filter / Search (multi-word phrase & single word)
  assert.deepEqual([...findMatchingWordIndices(lanes.transcriptPanel.conformed().words, 'move at dawn')], [1, 2, 3]);
  const searchInput = findAll(lanes.textSummary, (n) => n.getAttribute?.('aria-label') === 'Search transcript')[0];
  searchInput.value = 'northern gate';
  searchInput.fire('input');
  assert.equal(clipEls[0].hidden, true, 'Clip 1 without matches hides during search');
  assert.equal(clipEls[1].hidden, false, 'Clip 2 with matches stays visible');
  assert.ok(wordEls[6].classList.contains('is-match'));
  assert.ok(wordEls[7].classList.contains('is-match'));
  assert.ok(!wordEls[4].classList.contains('is-match'));

  // Clear search button restores all clips
  const clearSearchBtn = findAll(lanes.textSummary, (n) => n.getAttribute?.('aria-label') === 'Clear transcript search')[0];
  clearSearchBtn.click();
  assert.equal(searchInput.value, '');
  assert.equal(clipEls[0].hidden, false);
  assert.equal(clipEls[1].hidden, false);

  // Sync detach error surfaces inside lanes.textSummary (matching Playwright box_audio_windows contract)
  const spans = [{id: 'a', start: 0, duration: 4}, {id: 'b', start: 4, duration: 4}];
  const boundLane = {slot: 'audio1', file: AUDIO_FILE, start: 0, source_start: 0, duration: 8};
  boundLane.box_windows = captureWindows(boundLane, spans, {file: AUDIO_FILE});
  const boundEditor = makeEditor({
    requires: ['box-audio-windows-1'],
    boxes: [
      {id: 'a', frames: 144, exact: true, cut: true, prompt: 'Clip 1'},
      {id: 'b', frames: 96, exact: true, cut: true, prompt: 'Clip 2'},
    ],
    audio_clips: [boundLane],
    timed_text: makeTimedText({
      sync_audio: true,
      audio_slot: 'audio1',
      duration: 8,
      cues: [{id: 'c1', start: 5.0, end: 6.0, text: 'Hello'}],
    }),
  });
  const boundLanes = new AudioLanes(boundEditor);
  boundLanes.renderText();
  const syncToggle = findAll(boundLanes.textSettings, (n) => n.getAttribute?.('aria-label') === 'Sync text to audio')[0];
  assert.equal(syncToggle.checked, true);
  syncToggle.checked = false;
  syncToggle.fire('change');
  assert.equal(syncToggle.checked, true);
  assert.ok(boundLanes.textSummary.textContent.includes('Unlock audio'));
});

test('Click-word seek, drag/Shift-click [In, Out] selection, Paper-Edit actions, and .srt/.vtt download work end-to-end', () => {
  const downloads = [];
  const seekEvents = [];

  const editor = makeEditor({
    requires: ['clip-edits-1', 'join-bridges-1'],
    boxes: [
      // Clip 1: 96f trimmed by trim_in=12 (0.5s) -> visible 84f (f0..f84, base 0.5..4.0s)
      {id: 'a', frames: 96, exact: true, cut: true, trim_in: 12, source_take: '2026-01-01T00-00-00', prompt: 'Clip 1'},
      // Clip 2: 96f -> visible 96f (f84..f180, base 4.0..8.0s), preceded by 24f (1.0s) insert bridge
      {id: 'b', frames: 96, exact: true, cut: true, source_take: '2026-01-01T00-01-00', prompt: 'Clip 2'},
    ],
    bridges: [{before: 'b', mode: 'insert', frames: 24, prompt: 'Bridge'}],
    timed_text: makeTimedText({
      duration: 8,
      cues: [
        {id: 'c1', start: 1.0, end: 3.0, text: ' Alpha bravo charlie delta'},
        {id: 'c2', start: 4.5, end: 6.5, text: ' Echo foxtrot'},
      ],
      words: [
        {id: 'w1', start: 1.0, end: 1.5, text: ' Alpha'},
        {id: 'w2', start: 1.5, end: 2.0, text: ' bravo'},
        {id: 'w3', start: 2.0, end: 2.5, text: ' charlie'},
        {id: 'w4', start: 2.5, end: 3.0, text: ' delta'},
        {id: 'w5', start: 4.5, end: 5.5, text: ' Echo'},
        {id: 'w6', start: 5.5, end: 6.5, text: ' foxtrot'},
      ],
    }),
  });

  const panel = new TranscriptPanel(editor, {
    onDownload: (payload) => downloads.push(payload),
  });
  panel.root.addEventListener('h3c-seek', (ev) => seekEvents.push(ev.detail.frame));
  panel.render(editor.state.timed_text);

  const wordEls = () => findAll(panel.root, (n) => n.classList?.contains('h3ctp-word'));

  // 1. Click-word seek: 'bravo' is base 1.5..2.0s; with trim_in=12 (0.5s), timeline start is 1.0s = frame 24!
  wordEls()[1].click();
  assert.equal(editor.playheadFrame, 24);
  assert.equal(seekEvents.at(-1), 24);
  assert.equal(panel.actionBarEl.hidden, true, 'Plain click seeks without opening range action bar');

  // 2. Shift-click 'charlie' (base 2.0..2.5s -> timeline f36..f48) selects span ['bravo', 'charlie'] -> timeline [24, 48]
  wordEls()[2].dispatchEvent({
    type: 'click',
    bubbles: true,
    button: 0,
    shiftKey: true,
    preventDefault() {},
    stopPropagation() {},
  });
  assert.deepEqual(editor.activeRange(), {inFrame: 24, outFrame: 48});
  assert.equal(panel.actionBarEl.hidden, false, 'Shift-click reveals Paper-Edit Action Bar');
  assert.ok(panel.selQuoteEl.textContent.includes('bravo charlie'));

  // 3. Action 1: Edit range (`ai_chunk`) -> local frames must include trim_in=12 -> local [36, 60], audio_mode: 'regenerate'
  const editRangeBtn = buttonNamed(panel.root, 'Edit range');
  assert.equal(editRangeBtn.getAttribute('aria-label'), 'Edit range');
  assert.match(editRangeBtn.title, /selected words/i);
  editRangeBtn.click();
  assert.equal(editor.state.boxes[0].patches?.length, 1);
  const aiPatch = editor.state.boxes[0].patches[0];
  assert.equal(aiPatch.kind, 'ai_chunk');
  assert.equal(aiPatch.in_frame, 36);
  assert.equal(aiPatch.out_frame, 60);
  assert.equal(aiPatch.audio_mode, 'regenerate');
  assert.deepEqual(editor.inspected.at(-1), {kind: 'patch', boxId: 'a', patchId: aiPatch.id});

  // 4. Drag-select across Clip 2 words 'Echo' -> 'foxtrot' (timeline f96..f144, local f12..f60)
  wordEls()[4].dispatchEvent({type: 'pointerdown', bubbles: true, button: 0});
  wordEls()[5].dispatchEvent({type: 'pointerenter', bubbles: true});
  wordEls()[5].dispatchEvent({type: 'pointerup', bubbles: true});
  assert.deepEqual(editor.activeRange(), {inFrame: 96, outFrame: 144});

  // Action 2: Mute Words & Duck Words (`audio_patch`)
  buttonNamed(panel.root, 'Mute Words').click();
  assert.equal(editor.state.boxes[1].patches?.length, 1);
  const audPatch = editor.state.boxes[1].patches[0];
  assert.equal(audPatch.kind, 'audio_patch');
  assert.equal(audPatch.audio_mode, 'mute');
  assert.equal(audPatch.in_frame, 12);
  assert.equal(audPatch.out_frame, 60);

  // Clicking Duck Words on the same selected span upgrades the audio_patch to duck (-12 dB) in place
  buttonNamed(panel.root, 'Duck Words').click();
  assert.equal(editor.state.boxes[1].patches.length, 1);
  assert.equal(editor.state.boxes[1].patches[0].audio_mode, 'duck');
  assert.equal(editor.state.boxes[1].patches[0].gain_db, -12);

  // 5. Export .srt and .vtt before split (accounting for Clip 1 trim_in=0.5s AND +1.0s bridge before Clip 2!)
  buttonNamed(panel.root, 'Export .srt').click();
  buttonNamed(panel.root, 'Export .vtt').click();
  assert.equal(downloads.length, 2);
  assert.equal(downloads[0].filename, 'hero_cut.srt');
  assert.equal(
    downloads[0].content,
    '1\n00:00:00,500 --> 00:00:02,500\nAlpha bravo charlie delta\n\n'
    + '2\n00:00:05,000 --> 00:00:07,000\nEcho foxtrot\n',
  );
  assert.equal(downloads[1].filename, 'hero_cut.vtt');
  assert.equal(
    downloads[1].content,
    'WEBVTT\n\n'
    + '1\n00:00:00.500 --> 00:00:02.500\nAlpha bravo charlie delta\n\n'
    + '2\n00:00:05.000 --> 00:00:07.000\nEcho foxtrot\n',
  );

  // 6. Action 3: Split Clip at Word Boundary — select 'charlie' (timeline f36..f48, local f48) and click Split at Word
  panel.selectWordRange(2, 2);
  buttonNamed(panel.root, 'Split at Word').click();
  assert.equal(editor.state.boxes.length, 3, 'Clip 1 splits cleanly at word boundary into 2 clips');
  assert.equal(editor.state.boxes[0].trim_in, 12);
  assert.equal(editor.state.boxes[0].trim_out, 48);
  assert.equal(editor.state.boxes[1].trim_in, 48);
  assert.equal(editor.state.boxes[1].trim_out, undefined);
  assert.equal(editor.playheadFrame, 36);
});

test('segment-only transcripts, multi-track text_lanes, first-word split fallback, and unrendered audio_patch guard', () => {
  const editor = makeEditor({
    boxes: [{id: 'a', frames: 96, exact: true, cut: true, prompt: 'Solo'}],
    timed_text: makeTimedText({
      duration: 4,
      cues: [{id: 'c1', start: 0.0, end: 4.0, text: 'Run fast now'}],
    }),
  }, {rendered: false});

  // Enable tracks (automatically migrates timed_text onto text_lanes[0])
  tracks.enableTracks(editor.state);
  const textTrack = editor.state.text_lanes[0].track;
  const lanes = new AudioLanes(editor);
  lanes.selectedTextTrack = textTrack;
  lanes.renderText();

  const wordEls = findAll(lanes.textSummary, (n) => n.classList?.contains('h3ctp-word'));
  assert.deepEqual(wordEls.map((n) => n.textContent), ['Run', 'fast', 'now']);
  assert.equal(wordEls[0].dataset.inFrame, '0');
  assert.equal(wordEls[2].dataset.outFrame, '96');

  // Double-clicking a word selects its single-word [In, Out] span
  wordEls[0].dispatchEvent({type: 'dblclick', bubbles: true, preventDefault() {}});
  assert.equal(lanes.transcriptPanel.actionBarEl.hidden, false);

  // Unrendered clip guard on Mute Words surfaces clear feedback without adding an unplayable patch
  buttonNamed(lanes.textSummary, 'Mute Words').click();
  assert.ok(lanes.textSummary.textContent.includes('Render this clip first'));
  assert.equal(editor.state.boxes[0].patches, undefined);

  // Splitting when the very first word (inFrame === 0) is selected smartly splits at its trailing boundary (outFrame > 0)
  const splitRes = lanes.transcriptPanel.splitAtSelection('auto');
  assert.ok(splitRes && splitRes.rightId);
  assert.equal(editor.state.boxes.length, 2);

  // Exporting SRT still exports the phrase cue across the split clips
  assert.equal(formatSrt(editor.state), '1\n00:00:00,000 --> 00:00:04,000\nRun fast now\n');
});

test('loop_to_start 1f trim, native Blob <a download>, clip header jump, full-clip boundary split, and disabled/missing states', () => {
  const exportedEvents = [];
  const clickedAnchors = [];
  const origCreate = document.createElement.bind(document);
  document.createElement = (tag) => {
    const node = origCreate(tag);
    if (String(tag).toLowerCase() === 'a') {
      const origClick = node.click.bind(node);
      node.click = () => {
        clickedAnchors.push({download: node.download, href: node.href});
        origClick();
      };
    }
    return node;
  };

  try {
    const editor = makeEditor({
      boxes: [
        {id: 'a', frames: 96, exact: true, cut: true, prompt: 'One'},
        {id: 'b', frames: 96, exact: true, cut: true, loop_to_start: true, prompt: 'Two'},
      ],
      timed_text: makeTimedText({
        duration: 8,
        direction: 'Clean lower-third bold sans',
        cues: [
          {id: 'c1', start: 0.0, end: 4.0, text: 'Full first clip'},
          {id: 'c2', start: 4.0, end: 8.0, text: 'Closing looped clip'},
        ],
      }),
    });

    const panel = new TranscriptPanel(editor);
    panel.root.addEventListener('h3c-transcript-exported', (ev) => exportedEvents.push(ev.detail));
    panel.render(editor.state.timed_text);

    // loop_to_start trims 1 frame off the final clip (192 - 1 = 191f = 7.958333s -> 00:00:07,958)
    assert.equal(panel.conformed().totalOutputSec, 191 / 24);
    buttonNamed(panel.root, 'Export .srt').click();
    assert.equal(clickedAnchors.length, 1);
    assert.equal(clickedAnchors[0].download, 'hero_cut.srt');
    assert.match(String(clickedAnchors[0].href), /^blob:/);
    assert.equal(exportedEvents.length, 1);
    assert.ok(exportedEvents[0].content.includes('00:00:04,000 --> 00:00:07,958'));

    // Clip header jump button seeks playhead to Clip 2 start (frame 96)
    const clip2Jump = findAll(panel.root, (n) => n.getAttribute?.('aria-label') === 'Seek to Clip 2')[0];
    clip2Jump.click();
    assert.equal(editor.playheadFrame, 96);

    // Selecting all words of Clip 1 (f0..f96, exact clip bounds) and splitting positions playhead cleanly without throwing
    panel.selectWordRange(0, 2);
    assert.deepEqual(editor.activeRange(), {inFrame: 0, outFrame: 96});
    const boundaryRes = panel.splitAtSelection('start');
    assert.deepEqual(boundaryRes, {split: false, positionedFrame: 0});
    assert.equal(editor.playheadFrame, 0);

    // Disabled and unresolved lane states disable export buttons cleanly
    editor.state.timed_text.enabled = false;
    panel.render(editor.state.timed_text);
    assert.equal(panel.exportSrtBtn.disabled, true);
    assert.equal(panel.exportVttBtn.disabled, true);
    assert.ok(panel.metaEl.textContent.includes('Timed text is disabled.'));

    editor.state.timed_text.enabled = true;
    editor.state.timed_text.sync_audio = true;
    editor.state.timed_text.audio_slot = 'audio3';
    panel.render(editor.state.timed_text);
    assert.equal(panel.exportSrtBtn.disabled, true);
    assert.ok(panel.metaEl.textContent.includes('@audio3 lane is missing'));
  } finally {
    document.createElement = origCreate;
  }
});
