import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {captureWindows, resolveWindows, validateWindows, outputWindows, equivalentWindows} from '../../web/h3c_audio_windows.mjs';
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
