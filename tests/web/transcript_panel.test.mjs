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
import {TimelineEditor} from '../../web/h3c_timeline_editor.mjs';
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

test('TranscriptPanel.render invalidates _renderSig on speed, reverse, and disabled changes', () => {
  const editor = makeEditor({
    requires: ['clip-edits-1'],
    boxes: [
      {id: 'a', frames: 96, exact: true, cut: true, prompt: 'Clip A'},
    ],
    timed_text: makeTimedText({
      duration: 4,
      cues: [
        {id: 'c1', start: 0.0, end: 2.0, text: 'First half'},
        {id: 'c2', start: 2.0, end: 4.0, text: 'Second half'},
      ],
      words: [
        {id: 'w1', start: 0.0, end: 2.0, text: 'First'},
        {id: 'w2', start: 2.0, end: 4.0, text: 'Second'},
      ],
    }),
  });

  const panel = new TranscriptPanel(editor);
  const wordEls = () => findAll(panel.root, (n) => n.classList?.contains('h3ctp-word'));

  panel.render(editor.state.timed_text);
  assert.deepEqual(wordEls().map((n) => [n.textContent, n.dataset.inFrame, n.dataset.outFrame]), [
    ['First', '0', '48'],
    ['Second', '48', '96'],
  ]);

  // Changing speed to 2.0x immediately invalidates _renderSig and halves visible frame durations
  editor.state.boxes[0].speed = 2.0;
  panel.render(editor.state.timed_text);
  assert.deepEqual(wordEls().map((n) => [n.textContent, n.dataset.inFrame, n.dataset.outFrame]), [
    ['First', '0', '24'],
    ['Second', '24', '48'],
  ]);

  // Enabling reverse immediately invalidates _renderSig and inverts word order
  editor.state.boxes[0].reverse = true;
  panel.render(editor.state.timed_text);
  assert.deepEqual(wordEls().map((n) => [n.textContent, n.dataset.inFrame, n.dataset.outFrame]), [
    ['Second', '0', '24'],
    ['First', '24', '48'],
  ]);

  // Disabling the clip immediately invalidates _renderSig and clears displayed words
  editor.state.boxes[0].disabled = true;
  panel.render(editor.state.timed_text);
  assert.equal(wordEls().length, 0);
  assert.equal(panel.exportSrtBtn.disabled, true);
  assert.equal(panel.exportVttBtn.disabled, true);
});

test('Disabled clips in single-track and multi-track modes produce zero words and zero .srt/.vtt cues', () => {
  const tt = makeTimedText({
    duration: 8,
    cues: [
      {id: 'c1', start: 0.5, end: 2.5, text: 'Muted dialogue'},
      {id: 'c2', start: 4.5, end: 6.5, text: 'Active dialogue'},
    ],
    words: [
      {id: 'w1', start: 0.5, end: 1.5, text: 'Muted'},
      {id: 'w2', start: 1.5, end: 2.5, text: 'dialogue'},
      {id: 'w3', start: 4.5, end: 5.5, text: 'Active'},
      {id: 'w4', start: 5.5, end: 6.5, text: 'dialogue'},
    ],
  });

  // Single-track: disabled clip A is excluded completely; clip B remains
  const singleState = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    requires: ['clip-edits-1'],
    boxes: [
      {id: 'a', frames: 96, exact: true, cut: true, disabled: true, prompt: 'Disabled A'},
      {id: 'b', frames: 96, exact: true, cut: true, prompt: 'Enabled B'},
    ],
    timed_text: tt,
  }));
  const singleConf = conformTimedText(singleState);
  assert.deepEqual(singleConf.words.map((w) => w.text), ['Active', 'dialogue']);
  assert.deepEqual(singleConf.cues.map((c) => c.id), ['c2']);
  // Disabled clip A occupies a 4.0s gap, so clip B's cue stays at [4.5, 6.5) rather than shifting early to [0.5, 2.5)
  assert.equal(singleConf.cues[0].outputStartSec, 4.5);
  assert.equal(singleConf.cues[0].outputEndSec, 6.5);
  assert.equal(singleConf.words[0].outputStartSec, 4.5);
  assert.equal(singleConf.words[1].outputEndSec, 6.5);
  assert.ok(!formatSrt(singleState).includes('Muted dialogue'));
  assert.ok(!formatVtt(singleState).includes('Muted dialogue'));

  // Single-track with all clips disabled produces zero words and empty SRT/VTT
  singleState.boxes[1].disabled = true;
  const allDisabledSingle = conformTimedText(singleState);
  assert.equal(allDisabledSingle.words.length, 0);
  assert.equal(allDisabledSingle.cues.length, 0);
  assert.equal(formatSrt(singleState), '');
  assert.equal(formatVtt(singleState), 'WEBVTT\n');

  // Multi-track with disabled clip A followed by active clip B preserves gap timing at [4.5, 6.5)
  const multiState = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    requires: ['tracks-1', 'clip-edits-1'],
    tracks: [{id: 'v1', type: 'video', name: 'V1'}],
    boxes: [
      {id: 'a', frames: 96, exact: true, cut: true, track: 'v1', start: 0, disabled: true, prompt: 'Disabled V1'},
      {id: 'b', frames: 96, exact: true, cut: true, track: 'v1', start: 96, prompt: 'Enabled V1'},
    ],
    timed_text: tt,
  }));
  const multiConf = conformTimedText(multiState);
  assert.deepEqual(multiConf.cues.map((c) => c.id), ['c2']);
  assert.equal(multiConf.cues[0].outputStartSec, 4.5);
  assert.equal(multiConf.cues[0].outputEndSec, 6.5);

  // Multi-track with all clips disabled produces zero words and empty SRT/VTT
  multiState.boxes[1].disabled = true;
  const allDisabledMulti = conformTimedText(multiState);
  assert.equal(allDisabledMulti.words.length, 0);
  assert.equal(allDisabledMulti.cues.length, 0);
  assert.equal(formatSrt(multiState), '');
  assert.equal(formatVtt(multiState), 'WEBVTT\n');
});

test('Unsynced and sync_audio conformance preserve trim_in, scale speed (0.5x/2.0x), invert reverse, and project local frames', () => {
  // 1. Unsynced: Clip A trimmed [24..72) (source 1..3s) at 0.5x -> output [0..4s);
  //    Clip B full [0..96) (source 4..8s) at 2.0x -> output [4..6s);
  //    Clip C full [0..96) (source 8..12s) reversed at 1.0x -> output [6..10s).
  const unsyncedState = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    requires: ['clip-edits-1'],
    boxes: [
      {id: 'a', frames: 96, exact: true, cut: true, trim_in: 24, trim_out: 72, speed: 0.5, prompt: 'Slow trim'},
      {id: 'b', frames: 96, exact: true, cut: true, speed: 2.0, prompt: 'Fast'},
      {id: 'c', frames: 96, exact: true, cut: true, reverse: true, prompt: 'Rev'},
    ],
    timed_text: makeTimedText({
      duration: 12,
      cues: [
        {id: 'c_head', start: 0.2, end: 0.8, text: 'Trimmed head'},
        {id: 'c_slow', start: 1.5, end: 2.5, text: 'Slowed kept'},
        {id: 'c_tail', start: 3.2, end: 3.8, text: 'Trimmed tail'},
        {id: 'c_fast1', start: 4.0, end: 6.0, text: 'Fast one'},
        {id: 'c_fast2', start: 6.0, end: 8.0, text: 'Fast two'},
        {id: 'c_rev1', start: 8.5, end: 9.5, text: 'Rev early'},
        {id: 'c_rev2', start: 10.5, end: 11.5, text: 'Rev late'},
      ],
      words: [
        {id: 'w_slow', start: 1.5, end: 2.5, text: 'Slowed'},
        {id: 'w_fast2', start: 6.0, end: 8.0, text: 'FastTwo'},
        {id: 'w_rev1', start: 8.5, end: 9.5, text: 'RevEarly'},
      ],
    }),
  }));

  const unsynced = conformTimedText(unsyncedState);
  assert.deepEqual(
    unsynced.cues.map((c) => [c.id, Number(c.outputStartSec.toFixed(3)), Number(c.outputEndSec.toFixed(3))]),
    [
      ['c_slow', 1.0, 3.0],   // (1.5-1.0)/0.5 = 1.0, (2.5-1.0)/0.5 = 3.0
      ['c_fast1', 4.0, 5.0],  // 4.0 + 0/2 = 4.0, 4.0 + 2/2 = 5.0
      ['c_fast2', 5.0, 6.0],  // 4.0 + 2/2 = 5.0, 4.0 + 4/2 = 6.0
      ['c_rev2', 6.5, 7.5],   // 6.0 + (12.0-11.5) = 6.5, 6.0 + (12.0-10.5) = 7.5
      ['c_rev1', 8.5, 9.5],   // 6.0 + (12.0-9.5) = 8.5, 6.0 + (12.0-8.5) = 9.5
    ],
  );
  // Local source frames projected via timelineOffsetToSourceFrame
  assert.deepEqual(
    unsynced.words.map((w) => [w.id, w.inFrame, w.outFrame, w.localInFrame, w.localOutFrame]),
    [
      ['w_slow', 24, 72, 36, 60],   // trim_in 24 + [24, 72)*0.5 = [36, 60)
      ['w_fast2', 120, 144, 48, 96], // offset [24, 48)*2.0 = [48, 96)
      ['w_rev1', 204, 228, 12, 36],  // offset [60, 84) reversed from 96 -> [12, 36)
    ],
  );

  // 2. sync_audio: true with locked box_windows projects base-frame coordinates with speed scaling and trim_in reverse
  //    a: 96f trimmed [24..72) ([1..3s)) at 0.5x -> visible 4s [0..4s)
  //    b: 96f [0..4s) at 2.0x -> visible 2s [4..6s) (retains late cues in [2..4s) of b!)
  //    c: 96f trimmed [24..96) ([1..4s)) reversed at 1.0x -> visible 3s [6..9s) (drops trimmed-out [0..1s) head!)
  const baseSpans = [
    {id: 'a', start: 0, duration: 4},
    {id: 'b', start: 4, duration: 4},
    {id: 'c', start: 8, duration: 4},
  ];
  const audioClip = {slot: 'audio1', file: AUDIO_FILE, start: 0, source_start: 0, duration: 12, in_full_video: true};
  audioClip.box_windows = captureWindows(audioClip, baseSpans, {file: AUDIO_FILE});

  const syncedState = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    requires: ['clip-edits-1', 'box-audio-windows-1'],
    boxes: [
      {id: 'a', frames: 96, exact: true, cut: true, trim_in: 24, trim_out: 72, speed: 0.5, prompt: 'Slow trim'},
      {id: 'b', frames: 96, exact: true, cut: true, speed: 2.0, prompt: 'Fast'},
      {id: 'c', frames: 96, exact: true, cut: true, trim_in: 24, reverse: true, prompt: 'Trim rev'},
    ],
    audio_clips: [audioClip],
    timed_text: makeTimedText({
      sync_audio: true,
      audio_slot: 'audio1',
      duration: 12,
      cues: [
        {id: 's_slow_mid', start: 1.5, end: 2.5, text: 'Slow mid'},
        {id: 's_fast_late', start: 6.0, end: 8.0, text: 'Fast late'},
        {id: 's_rev_trimmed_head', start: 8.0, end: 8.8, text: 'Trimmed out head'},
        {id: 's_rev_early', start: 9.0, end: 10.0, text: 'Rev early'},
        {id: 's_rev_late', start: 11.0, end: 12.0, text: 'Rev late'},
      ],
    }),
  }));

  const synced = conformTimedText(syncedState);
  assert.deepEqual(
    synced.cues.map((c) => [c.id, Number(c.outputStartSec.toFixed(3)), Number(c.outputEndSec.toFixed(3))]),
    [
      ['s_slow_mid', 1.0, 3.0],   // (1.5 - 1.0)/0.5 = 1.0 .. (2.5 - 1.0)/0.5 = 3.0
      ['s_fast_late', 5.0, 6.0],  // 4.0 + (6.0 - 4.0)/2.0 = 5.0 .. 4.0 + (8.0 - 4.0)/2.0 = 6.0
      ['s_rev_late', 6.0, 7.0],   // 6.0 + (12.0 - 12.0) = 6.0 .. 6.0 + (12.0 - 11.0) = 7.0
      ['s_rev_early', 8.0, 9.0],  // 6.0 + (12.0 - 10.0) = 8.0 .. 6.0 + (12.0 - 9.0) = 9.0
    ],
  );

  // 3. sync_audio: true + through_bridges: true on 0.5x clip (vis=8s, rendered=4s) retains [4..8s) cues
  const throughState = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    requires: ['clip-edits-1', 'audio-through-bridges-1'],
    boxes: [
      {id: 'slow8', frames: 96, exact: true, cut: true, speed: 0.5, prompt: 'Slow 8s'},
      {id: 'b2', frames: 48, exact: true, cut: true, prompt: 'Next 2s'},
    ],
    bridges: [{before: 'b2', frames: 24, mode: 'insert', status: 'done'}],
    audio_clips: [
      {slot: 'audio1', file: AUDIO_FILE, start: 0, source_start: 0, duration: 11, through_bridges: true, in_full_video: true},
    ],
    timed_text: makeTimedText({
      sync_audio: true,
      audio_slot: 'audio1',
      duration: 11,
      cues: [{id: 'c_tail', start: 5.0, end: 7.0, text: 'Tail on slowed clip'}],
    }),
  }));
  const throughConf = conformTimedText(throughState);
  assert.equal(throughConf.cues.length, 1);
  assert.equal(throughConf.cues[0].outputStartSec, 5.0);
  assert.equal(throughConf.cues[0].outputEndSec, 7.0);

  // 4. computeFrames on slowed (0.25x) clip guarantees localOutFrame > localInFrame even for 1-frame visible words
  const slowMicroState = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    requires: ['clip-edits-1'],
    boxes: [{id: 's025', frames: 96, exact: true, cut: true, speed: 0.25, prompt: 'Quarter speed'}],
    timed_text: makeTimedText({
      duration: 4,
      cues: [{id: 'c_micro', start: 0, end: 4, text: 'Head Tail'}],
      words: [
        {id: 'w_head', start: 0.0, end: 0.01, text: 'Head'},
        {id: 'w_tail', start: 3.99, end: 4.0, text: 'Tail'},
      ],
    }),
  }));
  const slowMicro = conformTimedText(slowMicroState);
  assert.equal(slowMicro.words.length, 2);
  for (const w of slowMicro.words) {
    assert.ok(w.localOutFrame > w.localInFrame, `expected non-zero local frame span for ${w.id}, got [${w.localInFrame}, ${w.localOutFrame})`);
    assert.ok(w.localInFrame >= 0 && w.localOutFrame <= 96);
  }
});

test('splitAtSelection ignores disabled and occluded clips and splits retimed/reversed clips at exact timelineOffsetToSourceFrame', () => {
  // 1. Retimed (2.0x) and reversed clips split at exact source frames
  const retimedEditor = makeEditor({
    requires: ['clip-edits-1'],
    boxes: [
      // Clip 1: 96f trimmed [12..84) (72f source) at 2.0x -> 36f visible (f0..f36)
      {id: 'a', frames: 96, exact: true, cut: true, trim_in: 12, trim_out: 84, speed: 2.0, source_take: 'T1', prompt: 'Fast'},
      // Clip 2: 96f reversed at 1.0x -> 96f visible (f36..f132)
      {id: 'b', frames: 96, exact: true, cut: true, reverse: true, source_take: 'T2', prompt: 'Rev'},
    ],
    timed_text: makeTimedText({
      duration: 8,
      cues: [
        {id: 'c1', start: 0.5, end: 3.5, text: 'Alpha bravo'},
        {id: 'c2', start: 4.0, end: 8.0, text: 'Charlie delta'},
      ],
      words: [
        {id: 'w1', start: 0.5, end: 2.0, text: 'Alpha'},
        {id: 'w2', start: 2.0, end: 3.5, text: 'bravo'},
        {id: 'w3', start: 4.0, end: 6.0, text: 'Charlie'},
        {id: 'w4', start: 6.0, end: 8.0, text: 'delta'},
      ],
    }),
  });
  const panel = new TranscriptPanel(retimedEditor);
  panel.render(retimedEditor.state.timed_text);

  // Select 'bravo' (inFrame = 18 on Clip 1) -> expected source frame = timelineOffsetToSourceFrame(state, 0, 18) = 12 + 36 = 48
  const expectedFastLocal = model.timelineOffsetToSourceFrame(retimedEditor.state, 0, 18);
  assert.equal(expectedFastLocal, 48);
  panel.selectWordRange(1, 1);
  const fastSplit = panel.splitAtSelection('start');
  assert.ok(fastSplit && fastSplit.rightId);
  assert.equal(retimedEditor.state.boxes[0].trim_out, expectedFastLocal);
  assert.equal(retimedEditor.state.boxes[1].trim_in, expectedFastLocal);

  // Re-render after split and split reversed Clip 'b' (now at index 2, placement [36..132))
  panel.render(retimedEditor.state.timed_text);
  const wordsAfter = panel.conformed().words;
  const charlieIdx = wordsAfter.findIndex((w) => w.text === 'Charlie');
  assert.ok(charlieIdx >= 0);
  const charlieWord = wordsAfter[charlieIdx];
  const expectedRevLocal = model.timelineOffsetToSourceFrame(retimedEditor.state, 2, charlieWord.inFrame - 36);
  assert.equal(expectedRevLocal, 48);
  panel.selectWordRange(charlieIdx, charlieIdx);
  const revSplit = panel.splitAtSelection('start');
  assert.ok(revSplit && revSplit.rightId);
  // For reversed clip split at source frame 48: left plays [48..96) (reversed), right plays [0..48) (reversed)
  assert.equal(retimedEditor.state.boxes[2].trim_in, 48);
  assert.equal(retimedEditor.state.boxes[3].trim_out, 48);

  // 2. Multi-track occlusion: V3 disabled clip is ignored, V2 cutaway occludes V1; splitAtSelection targets top visible enabled V2 clip
  const multiEditor = makeEditor({
    requires: ['tracks-1', 'clip-edits-1'],
    tracks: [
      {id: 'v1', type: 'video', name: 'V1'},
      {id: 'v2', type: 'video', name: 'V2'},
      {id: 'v3', type: 'video', name: 'V3'},
    ],
    boxes: [
      {id: 'v1_clip', frames: 96, exact: true, cut: true, track: 'v1', start: 0, source_take: 'T1', prompt: 'V1 base'},
      {id: 'v3_disabled', frames: 48, exact: true, cut: true, track: 'v3', start: 24, disabled: true, source_take: 'T2', prompt: 'V3 disabled'},
      {id: 'v2_cut', frames: 48, exact: true, cut: true, track: 'v2', start: 24, speed: 2.0, source_take: 'T3', prompt: 'V2 active'},
    ],
    timed_text: makeTimedText({
      duration: 4,
      cues: [{id: 'c1', start: 1.0, end: 3.0, text: 'Cutaway line'}],
      words: [
        {id: 'w1', start: 1.0, end: 2.0, text: 'Cutaway'},
        {id: 'w2', start: 2.0, end: 3.0, text: 'line'},
      ],
    }),
  });
  const multiPanel = new TranscriptPanel(multiEditor);
  multiPanel.render(multiEditor.state.timed_text);
  // 'line' starts at f36 inside v2_cut (placement [24..48), speed 2.0x -> local offset 12 * 2 = 24)
  const lineIdx = multiPanel.conformed().words.findIndex((w) => w.text === 'line');
  assert.ok(lineIdx >= 0);
  multiPanel.selectWordRange(lineIdx, lineIdx);
  const multiSplit = multiPanel.splitAtSelection('start');
  assert.ok(multiSplit && multiSplit.rightId);
  assert.equal(multiEditor.state.boxes[0].id, 'v1_clip', 'occluded V1 clip must not be split');
  assert.equal(multiEditor.state.boxes[0].trim_out, undefined);
  assert.equal(multiEditor.state.boxes[1].id, 'v3_disabled', 'disabled V3 clip must not be split');
  assert.equal(multiEditor.state.boxes[2].id, 'v2_cut');
  assert.equal(multiEditor.state.boxes[2].trim_out, 24);
  assert.equal(multiEditor.state.boxes[3].trim_in, 24);

  // 3. Single-track disabled clip cannot be split even if a stale word selection falls inside its placement
  const disabledEditor = makeEditor({
    requires: ['clip-edits-1'],
    boxes: [
      {id: 'd1', frames: 96, exact: true, cut: true, source_take: 'T1', prompt: 'Disabled'},
    ],
    timed_text: makeTimedText({
      duration: 4,
      cues: [{id: 'c1', start: 0.0, end: 4.0, text: 'Silent line'}],
      words: [
        {id: 'w1', start: 0.0, end: 1.0, text: 'Silent'},
        {id: 'w2', start: 1.0, end: 2.0, text: 'line'},
      ],
    }),
  });
  const disabledPanel = new TranscriptPanel(disabledEditor);
  disabledPanel.render(disabledEditor.state.timed_text);
  disabledPanel.selectWordRange(1, 1); // inFrame = 24, outFrame = 48
  disabledEditor.state.boxes[0].disabled = true;
  const noSplit = disabledPanel.splitAtSelection('start');
  assert.deepEqual(noSplit, {split: false, positionedFrame: 24});
  assert.equal(disabledEditor.state.boxes.length, 1);

  // 4. Real TimelineEditor.splitAtPlayhead honors explicit {boxIndex} even when editor.selected points to occluded V1 or disabled clip
  const realSplitEditor = makeEditor({
    requires: ['tracks-1', 'clip-edits-1'],
    tracks: [
      {id: 'v1', type: 'video', name: 'V1'},
      {id: 'v2', type: 'video', name: 'V2'},
      {id: 'v3', type: 'video', name: 'V3'},
    ],
    boxes: [
      {id: 'v1_base', frames: 96, exact: true, cut: true, track: 'v1', start: 0, source_take: 'T1', prompt: 'V1 base'},
      {id: 'v3_dis', frames: 48, exact: true, cut: true, track: 'v3', start: 24, disabled: true, source_take: 'T2', prompt: 'V3 disabled'},
      {id: 'v2_top', frames: 48, exact: true, cut: true, track: 'v2', start: 24, speed: 2.0, source_take: 'T3', prompt: 'V2 active'},
    ],
    timed_text: makeTimedText({
      duration: 4,
      cues: [{id: 'c1', start: 1.0, end: 3.0, text: 'Cutaway line'}],
      words: [
        {id: 'w1', start: 1.0, end: 2.0, text: 'Cutaway'},
        {id: 'w2', start: 2.0, end: 3.0, text: 'line'},
      ],
    }),
  });
  realSplitEditor.selected = 0; // occluded V1 clip is selected!
  realSplitEditor.renderHint = () => {};
  realSplitEditor.inspectClip = () => {};
  realSplitEditor.activeTakeCreatedFor = () => null;
  realSplitEditor.patchCreatedMapFor = () => null;
  realSplitEditor.locateClipAtFrame = TimelineEditor.prototype.locateClipAtFrame.bind(realSplitEditor);
  realSplitEditor.splitAtPlayhead = TimelineEditor.prototype.splitAtPlayhead.bind(realSplitEditor);
  // Direct locateClipAtFrame skips disabled selected clip
  realSplitEditor.selected = 1; // v3_dis (disabled)
  const loc = realSplitEditor.locateClipAtFrame(36, {preferSplitInterior: true});
  assert.equal(loc?.box?.id, 'v2_top', 'locateClipAtFrame must skip disabled selected clip');
  // TranscriptPanel.splitAtSelection passes {boxIndex} so occluded editor.selected=0 (V1) is NOT split
  realSplitEditor.selected = 0;
  const realPanel = new TranscriptPanel(realSplitEditor);
  realPanel.render(realSplitEditor.state.timed_text);
  const realLineIdx = realPanel.conformed().words.findIndex((w) => w.text === 'line');
  assert.ok(realLineIdx >= 0);
  realPanel.selectWordRange(realLineIdx, realLineIdx);
  const realSplit = realPanel.splitAtSelection('start');
  assert.ok(realSplit && realSplit.rightId);
  assert.equal(realSplitEditor.state.boxes[0].id, 'v1_base');
  assert.equal(realSplitEditor.state.boxes[0].trim_out, undefined, 'occluded V1 must not be split when selected');
  assert.equal(realSplitEditor.state.boxes[2].id, 'v2_top');
  assert.equal(realSplitEditor.state.boxes[2].trim_out, 24);

  // 5. Multi-track edge='end' on word ending at V2 cutaway boundary (f48) must NOT split underlying V1 clip
  const endEdgeEditor = makeEditor({
    requires: ['tracks-1', 'clip-edits-1'],
    tracks: [
      {id: 'v1', type: 'video', name: 'V1'},
      {id: 'v2', type: 'video', name: 'V2'},
    ],
    boxes: [
      {id: 'v1_base', frames: 96, exact: true, cut: true, track: 'v1', start: 0, source_take: 'T1', prompt: 'V1'},
      {id: 'v2_cut', frames: 24, exact: true, cut: true, track: 'v2', start: 24, source_take: 'T2', prompt: 'V2'},
    ],
    timed_text: makeTimedText({
      duration: 4,
      cues: [{id: 'c1', start: 1.0, end: 2.0, text: 'Cutaway'}],
      words: [{id: 'w1', start: 1.0, end: 2.0, text: 'Cutaway'}], // inFrame=24, outFrame=48 (exact V2 boundaries)
    }),
  });
  const endEdgePanel = new TranscriptPanel(endEdgeEditor);
  endEdgePanel.render(endEdgeEditor.state.timed_text);
  endEdgePanel.selectWordRange(0, 0);
  const endEdgeRes = endEdgePanel.splitAtSelection('end');
  assert.deepEqual(endEdgeRes, {split: false, positionedFrame: 48});
  assert.equal(endEdgeEditor.state.boxes.length, 2, 'underlying V1 clip must not be split at V2 end boundary');

  // 6. Slowed-clip (0.25x) boundary quantization: candidate at p.start + 1 quantizes to localFrame === tIn (0) and must not throw
  const quantEditor = makeEditor({
    requires: ['clip-edits-1'],
    boxes: [{id: 'slow_q', frames: 96, exact: true, cut: true, speed: 0.25, source_take: 'T1', prompt: 'Quarter speed'}],
    timed_text: makeTimedText({
      duration: 4,
      cues: [{id: 'c1', start: 0.0, end: 0.1, text: 'Tiny'}],
      words: [
        {id: 'w0', start: 0.0, end: 0.01, text: 'A'},
        {id: 'w1', start: 0.01, end: 0.02, text: 'B'}, // inFrame = 1 -> timelineOffsetToSourceFrame(0.25x, 1) === 0 === tIn
      ],
    }),
  });
  const quantPanel = new TranscriptPanel(quantEditor);
  quantPanel.render(quantEditor.state.timed_text);
  quantPanel.selectWordRange(1, 1);
  const quantRes = quantPanel.splitAtSelection('start');
  assert.deepEqual(quantRes, {split: false, positionedFrame: 1});
  assert.equal(quantEditor.state.boxes.length, 1);
});

test('conformTimedText slice index handles unsorted/overlapping cues, reversed clips, duplicated source_box slices, empty inputs, and multi-track continuing clips', () => {
  // 1. Unsorted cues, overlapping cues, reversed clip, and duplicated source_box slices (overlapping in source time)
  const complexState = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    requires: ['clip-edits-1'],
    boxes: [
      {id: 'a', frames: 96, exact: true, cut: true, trim_in: 0, trim_out: 96, source_take: 'T1', prompt: 'Clip A'},
      {id: 'a_dup_rev', frames: 96, exact: true, cut: true, trim_in: 24, trim_out: 72, reverse: true, source_take: 'T1', source_box: 'a', prompt: 'Dup rev'},
      {id: 'b', frames: 96, exact: true, cut: true, prompt: 'Clip B'},
    ],
    timed_text: makeTimedText({
      duration: 8,
      cues: [
        // Deliberately unsorted and overlapping
        {id: 'c_late', start: 5.0, end: 6.5, text: 'Late cue'},
        {id: 'c_long', start: 0.5, end: 3.5, text: 'Spanning cue'},
        {id: 'c_inner', start: 1.5, end: 2.5, text: 'Nested cue'},
      ],
      words: [
        {id: 'w_late', start: 5.0, end: 6.0, text: 'Late'},
        {id: 'w_inner', start: 1.5, end: 2.5, text: 'Nested'},
        {id: 'w_early', start: 0.5, end: 1.5, text: 'Spanning'},
      ],
    }),
  }));

  const complexConf = conformTimedText(complexState);
  // Clip A: source [0..4s) -> output [0..4s)
  // Clip a_dup_rev: source [1..3s) reversed -> output [4..6s)
  // Clip B: source [4..8s) -> output [6..10s)
  assert.deepEqual(
    complexConf.cues.map((c) => [c.id, Number(c.outputStartSec.toFixed(3)), Number(c.outputEndSec.toFixed(3)), c.boxId]),
    [
      ['c_long', 0.5, 3.5, 'a'],
      ['c_inner', 1.5, 2.5, 'a'],
      ['c_long', 4.0, 6.0, 'a_dup_rev'],
      ['c_inner', 4.5, 5.5, 'a_dup_rev'],
      ['c_late', 7.0, 8.5, 'b'],
    ],
  );
  // Word 'Nested' appears in both Clip A (normal) and a_dup_rev (reversed), with parent cueId matching first rawCue in source order
  assert.deepEqual(
    complexConf.words.map((w) => [w.id, w.cueId, Number(w.outputStartSec.toFixed(3)), Number(w.outputEndSec.toFixed(3)), w.boxId]),
    [
      ['w_early', 'c_long', 0.5, 1.5, 'a'],
      ['w_inner', 'c_long', 1.5, 2.5, 'a'],
      ['w_inner', 'c_long', 4.5, 5.5, 'a_dup_rev'],
      ['w_early', 'c_long', 5.5, 6.0, 'a_dup_rev'],
      ['w_late', 'c_late', 7.0, 8.0, 'b'],
    ],
  );

  // 2. Empty cues and empty slices (outside timed_text window) return cleanly without error
  const emptyCuesState = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [{id: 'a', frames: 96, exact: true, cut: true, prompt: 'A'}],
    timed_text: makeTimedText({duration: 4, cues: [], words: []}),
  }));
  const emptyCuesConf = conformTimedText(emptyCuesState);
  assert.equal(emptyCuesConf.cues.length, 0);
  assert.equal(emptyCuesConf.words.length, 0);

  const emptySlicesState = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [{id: 'a', frames: 96, exact: true, cut: true, prompt: 'A'}],
    timed_text: makeTimedText({
      start: 20,
      duration: 4,
      cues: [{id: 'c_out', start: 0, end: 2, text: 'Outside'}],
    }),
  }));
  const emptySlicesConf = conformTimedText(emptySlicesState);
  assert.equal(emptySlicesConf.cues.length, 0);
  assert.equal(emptySlicesConf.words.length, 0);

  // 3. Multi-track continuing clips: timelineOffsetToSourceFrame with {trackIndex} matches omitting trackIndex
  const contState = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    requires: ['tracks-1', 'clip-edits-1'],
    tracks: [
      {id: 'v1', type: 'video', name: 'V1'},
      {id: 'v2', type: 'video', name: 'V2'},
    ],
    boxes: [
      {id: 'v1_a', frames: 96, cut: true, track: 'v1', start: 0, prompt: 'Fresh V1'},
      {id: 'v1_b', frames: 96, cut: false, track: 'v1', start: 96, prompt: 'Continuing V1'},
      {id: 'v2_c', frames: 48, cut: true, track: 'v2', start: 120, prompt: 'Cutaway V2'},
    ],
    timed_text: makeTimedText({
      duration: 10,
      cues: [
        {id: 'c1', start: 1.0, end: 3.0, text: 'First shot'},
        {id: 'c2', start: 4.2, end: 7.5, text: 'Continuing shot'},
      ],
      words: [
        {id: 'w1', start: 1.0, end: 2.0, text: 'First'},
        {id: 'w2', start: 4.2, end: 5.0, text: 'Continuing'},
        {id: 'w3', start: 5.2, end: 6.0, text: 'Cutaway'},
      ],
    }),
  }));
  const ti = tracks.buildIndex(contState, (_box, i) => model.visibleFrames(contState, i));
  for (let i = 0; i < contState.boxes.length; i += 1) {
    for (const off of [0, 12, 24, 48]) {
      assert.equal(
        model.timelineOffsetToSourceFrame(contState, i, off, {trackIndex: ti}),
        model.timelineOffsetToSourceFrame(contState, i, off),
      );
      assert.equal(
        model.timelineOffsetToSourceFrame(contState, i, off, {inclusive: true, trackIndex: ti}),
        model.timelineOffsetToSourceFrame(contState, i, off, {inclusive: true}),
      );
    }
  }
  const contConf = conformTimedText(contState);
  assert.equal(contConf.words.length, 3);
  assert.equal(contConf.words[1].boxId, 'v1_b');
  assert.equal(contConf.words[2].boxId, 'v2_c');
});

test('conformTimedText multi-track 500-clip regression matches linear scan and stays within latency bound', () => {
  const clipCount = 500;
  const framesPerClip = 96; // 4s at 24fps
  const boxes = [];
  const cues = [];
  const words = [];

  for (let i = 0; i < clipCount; i += 1) {
    const id = `b${i + 1}`;
    const startFrame = i * framesPerClip;
    const isCutaway = i > 0 && i % 5 === 0;
    const isRev = i % 11 === 3;
    boxes.push({
      id,
      frames: framesPerClip,
      exact: true,
      cut: i === 0 || isCutaway,
      track: isCutaway ? 'v2' : 'v1',
      start: isCutaway ? startFrame - 24 : startFrame,
      ...(isRev ? {reverse: true} : {}),
      prompt: `Shot ${i + 1}`,
    });
    const cueStart = i * 4.0 + 0.1;
    const cueEnd = i * 4.0 + 3.9;
    const cueId = `c${i + 1}`;
    cues.push({id: cueId, start: cueStart, end: cueEnd, text: `Line ${i + 1} alpha bravo charlie delta`});
    const toks = ['Line', String(i + 1), 'alpha', 'bravo', 'charlie', 'delta'];
    const wd = (cueEnd - cueStart) / toks.length;
    for (let w = 0; w < toks.length; w += 1) {
      words.push({
        id: `${cueId}_w${w + 1}`,
        start: cueStart + w * wd,
        end: cueStart + (w + 1) * wd,
        text: toks[w],
      });
    }
  }

  const state = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    requires: ['tracks-1', 'clip-edits-1'],
    tracks: [
      {id: 'v1', type: 'video', name: 'Video 1'},
      {id: 'v2', type: 'video', name: 'Video 2'},
    ],
    boxes,
    timed_text: makeTimedText({
      duration: clipCount * 4.0,
      cues,
      words,
    }),
  }));

  // Reference linear-scan projection on the same multi-track layout for exact parity verification
  const TIME_EPS = 1e-7;
  const MERGE_EPS = 1e-4;
  const FPS = 24;
  const ti = tracks.buildIndex(state, (_box, i) => model.visibleFrames(state, i));
  const rawPieces = tracks.visibleSpans(state, ti).filter((s) => s.end > s.start);
  const slices = [];
  let cursor = 0;
  for (const piece of rawPieces) {
    const frames = piece.end - piece.start;
    if (piece.id != null) {
      const boxIndex = ti.indexById.get(piece.id);
      const box = state.boxes[boxIndex];
      const placement = ti.placements[boxIndex];
      const rendered = model.renderedFrames(state, boxIndex, ti);
      const spanOffset = piece.start - placement.start;
      const rev = box.reverse === true;
      const srcStartF = rev ? Math.max(0, rendered - (spanOffset + frames)) : Math.min(rendered, spanOffset);
      const srcEndF = rev ? Math.max(0, rendered - spanOffset) : Math.min(rendered, spanOffset + frames);
      const movie0 = (placement.start + srcStartF) / FPS;
      const movie1 = (placement.start + srcEndF) / FPS;
      const ov0 = Math.max(movie0, 0);
      const ov1 = Math.min(movie1, clipCount * 4.0);
      if (ov1 > ov0 + TIME_EPS) {
        const off0 = rev ? (movie1 - ov1) : (ov0 - movie0);
        const off1 = rev ? (movie1 - ov0) : (ov1 - movie0);
        slices.push({
          sourceStartSec: ov0,
          sourceEndSec: ov1,
          outputStartSec: cursor / FPS + off0,
          outputEndSec: cursor / FPS + off1,
          timelineStartSec: piece.start / FPS + off0,
          timelineEndSec: piece.start / FPS + off1,
          boxIndex,
          boxId: box.id,
          reverse: rev,
        });
      }
    }
    cursor += frames;
  }

  const refRawCues = [];
  for (const cue of cues) {
    for (const slice of slices) {
      const s0 = Math.max(cue.start, slice.sourceStartSec);
      const s1 = Math.min(cue.end, slice.sourceEndSec);
      if (s1 <= s0 + TIME_EPS) continue;
      const off0 = slice.reverse ? (slice.sourceEndSec - s1) : (s0 - slice.sourceStartSec);
      const off1 = slice.reverse ? (slice.sourceEndSec - s0) : (s1 - slice.sourceStartSec);
      const p = ti.placements[slice.boxIndex];
      const tl0 = slice.timelineStartSec + off0;
      const tl1 = slice.timelineStartSec + off1;
      const inFrame = Math.max(p.start, Math.min(p.end - 1, Math.round(tl0 * FPS)));
      const outFrame = Math.max(inFrame + 1, Math.min(p.end, Math.round(tl1 * FPS)));
      refRawCues.push({
        id: cue.id,
        outputStartSec: slice.outputStartSec + off0,
        outputEndSec: slice.outputStartSec + off1,
        inFrame,
        outFrame,
        boxIndex: slice.boxIndex,
        boxId: slice.boxId,
      });
    }
  }
  refRawCues.sort((a, b) => a.outputStartSec - b.outputStartSec || a.inFrame - b.inFrame);
  const refCues = [];
  for (const item of refRawCues) {
    const prev = refCues.at(-1);
    if (prev && prev.id === item.id && Math.abs(prev.outputEndSec - item.outputStartSec) < MERGE_EPS) {
      prev.outputEndSec = item.outputEndSec;
      prev.outFrame = Math.max(prev.outFrame, item.outFrame);
    } else {
      refCues.push({...item});
    }
  }

  // Warmup and measure median latency
  let actual = conformTimedText(state);
  conformTimedText(state);
  const samples = [];
  for (let r = 0; r < 7; r += 1) {
    const t0 = performance.now();
    actual = conformTimedText(state);
    samples.push(performance.now() - t0);
  }
  samples.sort((a, b) => a - b);
  const medianMs = samples[Math.floor(samples.length / 2)];

  assert.equal(actual.cues.length, refCues.length);
  assert.deepEqual(
    actual.cues.map((c) => [c.id, Number(c.outputStartSec.toFixed(6)), Number(c.outputEndSec.toFixed(6)), c.inFrame, c.outFrame, c.boxId]),
    refCues.map((c) => [c.id, Number(c.outputStartSec.toFixed(6)), Number(c.outputEndSec.toFixed(6)), c.inFrame, c.outFrame, c.boxId]),
  );
  assert.ok(actual.words.length > 2500, `expected >2500 conformed words, got ${actual.words.length}`);
  assert.ok(medianMs < 40, `expected 500-clip multi-track conformTimedText median < 40ms, got ${medianMs.toFixed(2)}ms`);
});
