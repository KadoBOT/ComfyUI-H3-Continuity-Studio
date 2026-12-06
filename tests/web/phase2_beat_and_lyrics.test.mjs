import test from 'node:test';
import assert from 'node:assert/strict';
import {installDom} from './fake_dom.mjs';

installDom();
const element = Object.getPrototypeOf(document.createElement('div'));
element.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100});
if (!('validity' in element)) Object.defineProperty(element, 'validity', {get: () => ({valid: true})});
element.querySelectorAll ??= () => [];
element.querySelector ??= () => null;
element.setCustomValidity ??= () => {};
element.focus ??= () => {};

const waveform = await import('../../web/h3c_waveform.mjs');
const model = await import('../../web/h3c_timeline_model.mjs');
const timedText = await import('../../web/h3c_timed_text.mjs');
const {TimelineEditor} = await import('../../web/h3c_timeline_editor.mjs');

test('barGrid generates accurate BPM beat and bar downbeat timestamps', () => {
  const grid = waveform.barGrid({bpm: 120, duration: 8, offset: 0, beatsPerBar: 4});
  assert.equal(grid.beats.length, 17); // 0.0, 0.5, ..., 8.0
  assert.equal(grid.bars.length, 5);   // 0, 2, 4, 6, 8
  assert.deepEqual(grid.downbeats, [0, 2, 4, 6, 8]);
  assert.equal(grid.beats[0].isDownbeat, true);
  assert.equal(grid.beats[1].isDownbeat, false);
  assert.equal(grid.beats[4].bar, 2);
});

test('quantizeBoxesToBeats avoids _drop_conflict by keeping continuing boxes on 17k+5/17k and reserving exact for pre-cut boxes', () => {
  // 100 BPM @ 24 fps = 14.4 frames/beat (non-integer beat grid!)
  const beats = waveform.barGrid({bpm: 100, duration: 16, beatsPerBar: 4}).beatTimes;
  const state = model.parseState(JSON.stringify({
    version: 1,
    workspace_mode: 'music_video',
    prompt: '',
    boxes: [
      {id: 'b1', frames: 73, prompt: 'Intro', seed: 1, cut: true},      // followed by cut:false -> MUST stay 17k+5 (not exact!)
      {id: 'b2', frames: 68, prompt: 'Push in', seed: 2, cut: false},   // followed by cut:true -> may use exact on beat
      {id: 'b3', frames: 73, prompt: 'Chorus', seed: 3, cut: true},     // last clip -> may use exact on beat
    ],
  }));

  const res = model.quantizeBoxesToBeats(state, beats, {context: 39});
  assert.equal(res.adjustments.length, 3);
  // Box 1 has a cut:false follower (b2): MUST NOT be exact and MUST sit strictly on 17k+5!
  assert.equal(state.boxes[0].exact, undefined);
  assert.equal((state.boxes[0].frames - 5) % 17, 0);
  // Box 2 precedes a cut:true (b3): safe to be exact or on grid, and total b1+b2 lands on a beat frame.
  const b2End = state.boxes[0].frames + state.boxes[1].frames;
  const beatFrames = beats.map((s) => Math.round(s * 24));
  const minDist = Math.min(...beatFrames.map((f) => Math.abs(f - b2End)));
  assert.ok(minDist <= 2, `expected pre-cut boundary ${b2End} within 2 frames of a beat, got ${minDist}`);
});

test('LRC and SRT lyric import parses timestamps and slices <|lyrics_start|> tags into vocal boxes cleanly', () => {
  const lrc = [
    '[ti:Test Song]',
    '[00:00.50]First line in verse',
    '[00:03.20][00:07.50]Chorus hook line',
  ].join('\n');
  const parsedLrc = timedText.importLyrics(lrc, 'song.lrc', 'a'.repeat(64));
  assert.equal(parsedLrc.cues.length, 3);
  assert.deepEqual(parsedLrc.cues.map((c) => c.text), ['First line in verse', 'Chorus hook line', 'Chorus hook line']);
  assert.equal(parsedLrc.cues[0].start, 0.5);
  assert.equal(parsedLrc.cues[0].end, 3.2);

  const srt = [
    '1',
    '00:00:01,000 --> 00:00:02,500',
    'Hello neon rain',
    '',
    '2',
    '00:00:04,000 --> 00:00:05,500',
    'Second chorus line',
  ].join('\n');
  const parsedSrt = timedText.importLyrics(srt, 'song.srt', 'b'.repeat(64));
  assert.equal(parsedSrt.cues.length, 2);
  assert.equal(parsedSrt.cues[0].start, 1.0);
  assert.equal(parsedSrt.cues[0].end, 2.5);

  const linesBox1 = timedText.sliceLyricsForBox(parsedSrt, [], 0, 73 / 24);
  assert.deepEqual(linesBox1, ['Hello neon rain']);

  const box = {id: 'b1', prompt: '[Shot 1] Close-up of artist.'};
  timedText.applyLyricsToBox(box, linesBox1, {vocalsOnScreen: true});
  assert.equal(box.vocals_on_screen, true);
  assert.equal(box.prompt, '[Shot 1] Close-up of artist. <|lyrics_start|>Hello neon rain<|lyrics_end|>');

  // Re-applying replaces existing <|lyrics_start|> span without duplication.
  timedText.applyLyricsToBox(box, ['Updated line'], {vocalsOnScreen: true});
  assert.equal(box.prompt, '[Shot 1] Close-up of artist. <|lyrics_start|>Updated line<|lyrics_end|>');

  // Switching to closed-lip strips the tag and clears vocals_on_screen.
  timedText.applyLyricsToBox(box, [], {vocalsOnScreen: false});
  assert.equal(box.vocals_on_screen, undefined);
  assert.equal(box.prompt, '[Shot 1] Close-up of artist.');
});

test('TimelineEditor shows Singing vs Rear / Closed-Lip vocal toggle in music_video mode', () => {
  const raw = {
    version: 1,
    workspace_mode: 'music_video',
    prompt: '',
    boxes: [{id: 'b1', frames: 73, prompt: '[Shot 1] Silhouette.', seed: 1, cut: true}],
  };
  const host = {
    text: JSON.stringify(raw),
    read() { return this.text; },
    write(v) { this.text = v; },
    context: () => 39,
    connected: () => ({images: [], audios: [], videos: [], video_audios: []}),
    viewUrl: () => '/view',
    changed() {},
    async queue() {},
  };
  const editor = new TimelineEditor(host);
  assert.equal(editor.vocalsField.hidden, false);
  assert.equal(editor.vocalsInput.checked, false);
  assert.match(editor.vocalsBadge.textContent, /Closed-Lip/);

  editor.vocalsInput.checked = true;
  editor.vocalsInput.dispatchEvent({type: 'change'});
  assert.equal(editor.box().vocals_on_screen, true);
  assert.match(editor.vocalsBadge.textContent, /Singing/);
});
