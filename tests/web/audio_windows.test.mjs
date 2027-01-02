import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {captureWindows, resolveWindows, validateWindows, outputWindows, equivalentWindows, coalesceWindows, indexAudioParts} from '../../web/h3c_audio_windows.mjs';
import {audioBoxSpans, parseState, serialize} from '../../web/h3c_timeline_model.mjs';
const f = JSON.parse(readFileSync(new URL('../fixtures/box_audio_windows.json', import.meta.url)));
const locked = () => ({...f.clip, box_windows: captureWindows(f.clip, f.boxes, f.origin)});

test('output windows preserve ownership with bridge gaps and compare geometry',()=>{
  const clip=locked(), windows=resolveWindows(clip,f.boxes);
  const parts=[{frames:96,coverage:[{box:'a',first:0,frames:96}]},{frames:12,coverage:[]},{frames:96,coverage:[{box:'b',first:0,frames:96}]}];
  const output=outputWindows(clip,windows,parts);
  assert.equal(output[1].start,4.5);assert.equal(output[1].source_start,33.5);
  assert.equal(equivalentWindows(output,structuredClone(output)),true);
  // The same lane left continuous is heard alike: the bridge pushes it too.
  assert.equal(equivalentWindows(output,outputWindows(f.clip,resolveWindows(f.clip,f.boxes),parts)),true);
});

test('an inserted bridge pushes a continuous clip: it stops for the bridge and goes on after it',()=>{
  const box=(id,frames)=>({frames,coverage:[{box:id,first:0,frames}]}),bridge=frames=>({frames,coverage:[]});
  const parts=[box('a',96),bridge(12),box('b',96)];
  const heard=clip=>outputWindows(clip,resolveWindows(clip,f.boxes),parts);
  assert.deepEqual(heard({slot:'audio1',start:0,source_start:0,duration:8}),
    [{box:null,offset:0,start:0,source_start:0,duration:4},{box:null,offset:0,start:4.5,source_start:4,duration:4}]);
  // One window where no bridge plays, the same numbers the clip has on the Timeline.
  assert.deepEqual(outputWindows(f.clip,resolveWindows(f.clip,f.boxes),[box('a',96),box('b',96)]),
    [{box:null,offset:0,start:0.5,source_start:30,duration:6}]);
  // A clip that starts after the bridge starts with its box; one that ends before it is not touched; one past the end is not heard.
  assert.deepEqual(heard({slot:'audio1',start:5,source_start:2,duration:30}),[{box:null,offset:0,start:5.5,source_start:2,duration:3}]);
  assert.deepEqual(heard({slot:'audio1',start:1,source_start:0,duration:2}),[{box:null,offset:0,start:1,source_start:0,duration:2}]);
  assert.deepEqual(heard({slot:'audio1',start:8,source_start:0,duration:2}),[]);
  // Two bridges: every box still starts with the sound it has on the Timeline, and nothing is cut off the end.
  const two=outputWindows({slot:'audio1',start:0,source_start:10,duration:12},[],[box('a',96),bridge(46),box('b',96),bridge(29),box('c',96)]);
  assert.deepEqual(two.map(w=>[w.start,w.source_start,w.duration]),[[0,10,4],[142/24,14,4],[267/24,18,4]]);
  // A stretch of the Timeline with no picture is not a bridge: the clip plays on through it.
  assert.deepEqual(outputWindows({slot:'audio1',start:0,source_start:0,duration:8},[],[{frames:12,coverage:[],inserted:false},box('a',96)]),
    [{box:null,offset:0,start:0,source_start:0,duration:4.5}]);
});

test('shared capture, resize and empty binding semantics', () => {
  const clip = locked();
  assert.deepEqual(clip.box_windows.by_box, f.bindings);
  assert.deepEqual(resolveWindows(clip, f.boxes), f.resolved);
  assert.equal(f.clip.box_windows, undefined);
  const boxes = [{id:'a',start:0,duration:6},{id:'b',start:6,duration:4}];
  assert.equal(resolveWindows(clip, boxes)[1].source_start, 33.5);
  assert.equal(resolveWindows(clip, boxes)[1].start, 6);
  assert.equal(resolveWindows(clip, [{id:'a',start:0,duration:2}])[0].duration, 1.5);
  assert.deepEqual(resolveWindows(clip, f.boxes), f.resolved);
  clip.box_windows.by_box = {};
  assert.deepEqual(resolveWindows(clip, f.boxes), []);
  assert.equal(resolveWindows(f.clip, f.boxes)[0].box, null);
});

test('invalid bindings and source/placement changes fail explicitly; hidden tails are legal', () => {
  for (const value of [NaN, Infinity, true, -1, 0]) {
    const clip = locked(); clip.box_windows.by_box.a.duration = value;
    assert.throws(() => validateWindows(clip, f.boxes, f.origin), /audio|window/i);
  }
  for (const edit of [c => c.box_windows.version=2, c => c.start=1,
    c => c.box_windows.by_box.missing=c.box_windows.by_box.a,
    c => c.box_windows.by_box.a.source_start=100]) {
    const clip=locked(); edit(clip); assert.throws(() => validateWindows(clip,f.boxes,f.origin));
  }
  assert.throws(() => validateWindows(locked(),f.boxes,{source:'audio2'}));
  validateWindows(locked(),[{id:'a',start:0,duration:0.1},{id:'b',start:0.1,duration:1}], f.origin);
});

test('editor serialization negotiates the reader feature and preserves the map', () => {
  const state = parseState(JSON.stringify({boxes:[{id:'a',frames:96,exact:true},{id:'b',frames:96,exact:true,cut:true}],audio_clips:[locked()]}));
  assert.deepEqual(audioBoxSpans(state), f.boxes);
  const saved = JSON.parse(serialize(state));
  assert.ok(saved.requires.includes('box-audio-windows-1'));
  assert.deepEqual(parseState(JSON.stringify(saved)).audio_clips[0].box_windows.by_box,f.bindings);
});

test('imported box identifiers are data, including prototype property names',()=>{
  const boxes=[{id:'__proto__',start:0,duration:4}],clip={...f.clip};
  clip.box_windows=captureWindows(clip,boxes,f.origin);
  assert.equal(Object.hasOwn(clip.box_windows.by_box,'__proto__'),true);
  assert.equal(resolveWindows(clip,boxes)[0].box,'__proto__');
});

test('audioBoxSpans and outputWindows handle slowed, sped-up, reversed, trimmed, and frozen clips without overlap or truncation', () => {
  // Sequence mode: slowed 0.5x (48f -> 96f = 4s), sped-up 2.0x (96f -> 48f = 2s), reversed (48f = 2s), frozen (24f = 1s), trimmed (96f [24..72] = 2s)
  const seqState = parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1'],
    boxes: [
      { id: 'slow', frames: 48, exact: true, speed: 0.5, prompt: 'Slow' },
      { id: 'fast', frames: 96, exact: true, cut: true, speed: 2.0, prompt: 'Fast' },
      { id: 'rev', frames: 48, exact: true, cut: true, reverse: true, prompt: 'Rev' },
      { id: 'frz', frames: 96, exact: true, cut: true, freeze: { source_take: 'T1', source_frame: 0, frames: 24 }, prompt: 'Freeze' },
      { id: 'trm', frames: 96, exact: true, cut: true, trim_in: 24, trim_out: 72, prompt: 'Trim' },
    ],
    bridges: [{ before: 'rev', frames: 24, mode: 'insert', seed: 1, prompt: '' }],
  }));
  const seqSpans = audioBoxSpans(seqState);
  assert.deepEqual(seqSpans, [
    { id: 'slow', start: 0, duration: 4, base_duration: 2 },
    { id: 'fast', start: 4, duration: 2, base_duration: 4 },
    { id: 'rev', start: 6, duration: 2, inserted: 1 },
    { id: 'frz', start: 8, duration: 1, inserted: 1 },
    { id: 'trm', start: 9, duration: 4, inserted: 1 },
  ]);

  // Tracks mode: retimed trimmed clip uses visible start/duration with base_duration preserved, un-retimed trimmed clip preserves base_start
  const trkState = parseState(JSON.stringify({
    version: 1,
    requires: ['timeline-tracks-1', 'clip-edits-1'],
    tracks: [{ id: 'v1', type: 'video', name: 'V1' }],
    boxes: [
      { id: 'slow_t', track: 'v1', start: 24, frames: 96, exact: true, trim_in: 24, trim_out: 72, speed: 0.5, prompt: 'Slow trim' },
      { id: 'fast_t', track: 'v1', start: 120, frames: 96, exact: true, cut: true, speed: 2.0, prompt: 'Fast' },
      { id: 'rev_t', track: 'v1', start: 168, frames: 48, exact: true, cut: true, reverse: true, prompt: 'Rev' },
      { id: 'trm_t', track: 'v1', start: 240, frames: 72, exact: true, cut: true, trim_in: 24, prompt: 'Unretimed trim' },
    ],
    bridges: [{ before: 'rev_t', frames: 24, mode: 'insert', seed: 1, prompt: '' }],
  }));
  const trkSpans = audioBoxSpans(trkState);
  assert.deepEqual(trkSpans, [
    { id: 'slow_t', start: 1, duration: 4 },
    { id: 'fast_t', start: 5, duration: 2, base_duration: 4 },
    { id: 'rev_t', start: 7, duration: 2, inserted: 1 },
    { id: 'trm_t', start: 9, duration: 3, inserted: 1 },
  ]);

  // Locked reversed clip inverts window offsets within visible duration
  const revClip = {
    slot: 'audio1', start: 0, source_start: 0, duration: 4,
    box_windows: {
      version: 1,
      source: { source: 'audio1' },
      placement: { start: 0, source_start: 0, duration: 4 },
      by_box: { rev: { offset: 0.5, source_start: 10.0, duration: 1.0 } },
    },
  };
  const revWindows = resolveWindows(revClip, [{ id: 'rev', start: 0, duration: 4 }]);
  const revParts = [{ frames: 96, coverage: [{ box: 'rev', first: 0, frames: 96, speed: 1.0, reverse: true, source_start: 0, source_end: 96, visible_frames: 96 }] }];
  const revOut = outputWindows(revClip, revWindows, revParts);
  assert.deepEqual(revOut, [{ box: 'rev', offset: 0.5, start: 2.5, source_start: 10.0, duration: 1.0, reverse: true }]);

  // Retimed locked clips project base-frame windows with speed and source_duration (matching audio_windows.py)
  const speedClip = {
    slot: 'audio1', start: 0, source_start: 0, duration: 8,
    box_windows: {
      version: 1,
      source: { source: 'audio1' },
      placement: { start: 0, source_start: 0, duration: 8 },
      by_box: {
        slow: { offset: 0, source_start: 0, duration: 4 },
        fast: { offset: 0, source_start: 4, duration: 4 },
      },
    },
  };
  const speedWindows = resolveWindows(speedClip, [
    { id: 'slow', start: 0, duration: 4 },
    { id: 'fast', start: 4, duration: 2, base_duration: 4 },
  ]);
  // slow: trim_in=24 (1s), trim_out=72 (3s), speed=0.5 -> base [1..3s) (source_duration 2s) stretched to 4s output
  // fast: full 96f (4s), speed=2.0, reverse=true -> base [0..4s) (source_duration 4s) compressed to 2s reversed output
  const speedParts = [
    { frames: 96, coverage: [{ box: 'slow', first: 0, frames: 96, speed: 0.5, reverse: false, source_start: 24, source_end: 72, visible_frames: 96 }] },
    { frames: 48, coverage: [{ box: 'fast', first: 0, frames: 48, speed: 2.0, reverse: true, source_start: 0, source_end: 96, visible_frames: 48 }] },
  ];
  const speedOut = outputWindows(speedClip, speedWindows, speedParts);
  assert.deepEqual(speedOut, [
    { box: 'slow', offset: 1, start: 0, source_start: 1, duration: 4.0, source_duration: 2.0, speed: 0.5 },
    { box: 'fast', offset: 0, start: 4.0, source_start: 4.0, duration: 2.0, source_duration: 4.0, speed: 2.0, reverse: true },
  ]);
  assert.deepEqual(outputWindows(speedClip, speedWindows, speedParts, indexAudioParts(speedParts)), speedOut);

  // Acceptance 1: 96f (4.0s) box with speed: 2.0 and full-length locked audio -> single 2.0s window with source_duration 4.0, speed 2.0
  const fast96State = parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1', 'box-audio-windows-1'],
    boxes: [{ id: 'b96', frames: 96, exact: true, speed: 2.0, prompt: 'Fast 96' }],
  }));
  const fast96Clip = {
    slot: 'audio1', start: 0, source_start: 0, duration: 4,
    box_windows: {
      version: 1, source: { source: 'audio1' }, placement: { start: 0, source_start: 0, duration: 4 },
      by_box: { b96: { offset: 0, source_start: 0, duration: 4 } },
    },
  };
  const fast96Parts = [{ frames: 48, coverage: [{ box: 'b96', first: 0, frames: 48, speed: 2.0, reverse: false, source_start: 0, source_end: 96, visible_frames: 48 }] }];
  const fast96Out = outputWindows(fast96Clip, resolveWindows(fast96Clip, audioBoxSpans(fast96State)), fast96Parts);
  assert.deepEqual(fast96Out, [
    { box: 'b96', offset: 0, start: 0, source_start: 0, duration: 2.0, source_duration: 4.0, speed: 2.0 },
  ]);

  // Acceptance 2: 96f (4.0s) box with trim_in: 24 (1.0s) and reverse: true -> 3.0s reversed window with source_start: 1.0, excluding [0, 1.0)
  const trimRevState = parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1', 'box-audio-windows-1'],
    boxes: [{ id: 'tr', frames: 96, exact: true, trim_in: 24, reverse: true, prompt: 'Trim rev' }],
  }));
  const trimRevClip = {
    slot: 'audio1', start: 0, source_start: 0, duration: 4,
    box_windows: {
      version: 1, source: { source: 'audio1' }, placement: { start: 0, source_start: 0, duration: 4 },
      by_box: { tr: { offset: 0, source_start: 0, duration: 4 } },
    },
  };
  const trimRevParts = [{ frames: 72, coverage: [{ box: 'tr', first: 0, frames: 72, speed: 1.0, reverse: true, source_start: 24, source_end: 96, visible_frames: 72 }] }];
  const trimRevOut = outputWindows(trimRevClip, resolveWindows(trimRevClip, audioBoxSpans(trimRevState)), trimRevParts);
  assert.deepEqual(trimRevOut, [
    { box: 'tr', offset: 1.0, start: 0, source_start: 1.0, duration: 3.0, reverse: true },
  ]);

  // coalesceWindows must not merge windows with different speed or reverse flags, but merges contiguous same-speed forward windows
  assert.equal(coalesceWindows([
    { box: 'a', start: 0, source_start: 0, duration: 2, source_duration: 2 },
    { box: 'b', start: 2, source_start: 2, duration: 1, source_duration: 2, speed: 2.0 },
  ]).length, 2);
  assert.deepEqual(coalesceWindows([
    { box: 'a', start: 0, source_start: 0, duration: 1, source_duration: 2, speed: 2.0 },
    { box: 'a', start: 1, source_start: 2, duration: 1, source_duration: 2, speed: 2.0 },
  ]), [
    { box: 'a', start: 0, source_start: 0, duration: 2, source_duration: 4, speed: 2.0 },
  ]);

  // Callers omitting speed/reverse on coverage items default to speed=1.0, reverse=false
  const plainParts = [
    { frames: 48, coverage: [{ box: 'slow', first: 24, frames: 48 }] },
  ];
  const plainOut = outputWindows(speedClip, speedWindows, plainParts);
  assert.deepEqual(plainOut, [
    { box: 'slow', offset: 1.0, start: 0, source_start: 1.0, duration: 2.0 },
  ]);
});
