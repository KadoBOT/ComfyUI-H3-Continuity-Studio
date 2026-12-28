import test from 'node:test';
import assert from 'node:assert/strict';
import * as model from '../../web/h3c_timeline_model.mjs';
import {captureWindows, splitWindows, pruneWindows, unlockWindows, validateWindows, resolveWindows, outputWindows, timelineAudioParts, equivalentWindows} from '../../web/h3c_audio_windows.mjs';
import {splitBox} from '../../web/h3c_shot_split.mjs';
import {EditHistory, TimelineHistory} from '../../web/h3c_history.mjs';

function state(offset=0) {
  const state=model.parseState(JSON.stringify({boxes:[{id:'a',frames:96,exact:true,prompt:'[Shot 1] Walk.\n[Shot 2] At 00:01.000, turn.'}],
    audio_clips:[{slot:'audio1',start:offset,source_start:30,duration:4-offset}]}));
  state.audio_clips[0].box_windows=captureWindows(state.audio_clips[0],model.audioBoxSpans(state),{source:'audio1'});
  return state;
}
test('new boxes are unassigned; moving/deleting preserves other assignments', () => {
  const s=state(); model.duplicateBox(s,0,0); model.addBox(s,0,96);
  assert.deepEqual(Object.keys(s.audio_clips[0].box_windows.by_box),['a']);
  model.moveBox(s,0,1,0);
  assert.equal(s.audio_clips[0].box_windows.by_box.a.source_start,30);
  model.removeBox(s,1,0);
  assert.deepEqual(s.audio_clips[0].box_windows.by_box,{});
});
test('splitting a shortened box partitions the hidden tail once, including leading gaps', () => {
  const s=state(); s.boxes[0].frames=48;
  splitBox(s,0,2,0);
  const [a,b]=s.boxes.map(box=>box.id), windows=s.audio_clips[0].box_windows.by_box;
  assert.deepEqual(windows[a],{offset:0,source_start:30,duration:1});
  assert.deepEqual(windows[b],{offset:0,source_start:31,duration:3});
  const gap=state(2); gap.boxes.push({id:'right',frames:96});
  splitWindows(gap,'a','a','right',1);
  assert.equal(gap.audio_clips[0].box_windows.by_box.a,undefined);
  assert.deepEqual(gap.audio_clips[0].box_windows.by_box.right,{offset:1,source_start:30,duration:2});
});
test('unlock, history round trips and failed restore preserve full nested bindings', () => {
  const s=state(), original=structuredClone(s.audio_clips[0].box_windows), history=new EditHistory({timeline:s});
  s.boxes[0].frames=48; history.record({timeline:s},'Shorten');
  unlockWindows(s.audio_clips[0]); history.record({timeline:s},'Unlock');
  assert.equal(s.audio_clips[0].box_windows,undefined);
  assert.deepEqual(history.jump(1).timeline.audio_clips[0].box_windows,original);
  assert.equal(history.jump(2).timeline.audio_clips[0].box_windows,undefined);
  const live={timeline:state()}, fail=new TimelineHistory({read:()=>live,identity:()=>1,apply:()=>{throw Error('save failed');},notify:()=>{},group:()=>null,flush:()=>{}});
  live.timeline.boxes[0].frames=48;fail.capture();
  assert.throws(()=>fail.undo(),/save failed/); assert.equal(fail.index,1);
  assert.deepEqual(fail.value.timeline.audio_clips[0].box_windows,original);
  live.timeline.boxes=[]; pruneWindows(live.timeline);
  assert.deepEqual(live.timeline.audio_clips[0].box_windows.by_box,{});
});

test('grid padding and omitted replay-only halves never borrow another owner', () => {
  const s=state(); delete s.boxes[0].exact; s.boxes[0].frames=107;
  const timing=splitBox(s,0,2,0), map=s.audio_clips[0].box_windows.by_box;
  assert.ok(timing.added>0); assert.equal(map.a.duration,1);
  assert.equal(map[s.boxes[1].id].source_start,31);
  const replay=state();replay.boxes.unshift({id:'prior',frames:107,prompt:''});
  replay.boxes[1].prompt='[Shot 1] Replay.\n[Shot 2] At 00:01.625, turn.';
  splitBox(replay,1,2,39);
  assert.equal(replay.boxes.length,2);
  assert.deepEqual(replay.audio_clips[0].box_windows.by_box.a,{offset:0,source_start:30,duration:4});
});

test('splitWindows preserveOffset keeps base-take offsets and omits zero-duration halves', () => {
  const s = state();
  s.boxes.push({ id: 'b', frames: 96, exact: true });
  splitWindows(s, 'a', 'a', 'b', 1.5, { preserveOffset: true });
  assert.deepEqual(s.audio_clips[0].box_windows.by_box.a, { offset: 0, source_start: 30, duration: 1.5 });
  assert.deepEqual(s.audio_clips[0].box_windows.by_box.b, { offset: 1.5, source_start: 31.5, duration: 2.5 });
  validateWindows(s.audio_clips[0], s.boxes, { source: 'audio1' });

  // Window starting strictly after cut: left half omitted, right keeps original offset
  const after = state(2);
  after.boxes.push({ id: 'right', frames: 96, exact: true });
  splitWindows(after, 'a', 'a', 'right', 1, { preserveOffset: true });
  assert.equal(after.audio_clips[0].box_windows.by_box.a, undefined);
  assert.deepEqual(after.audio_clips[0].box_windows.by_box.right, { offset: 2, source_start: 30, duration: 2 });
  validateWindows(after.audio_clips[0], after.boxes, { source: 'audio1' });

  // Window ending strictly before cut: right half omitted
  const before = model.parseState(JSON.stringify({
    boxes: [{ id: 'a', frames: 96, exact: true, prompt: 'A' }, { id: 'right', frames: 96, exact: true, prompt: 'B' }],
    audio_clips: [{ slot: 'audio1', start: 0, source_start: 10, duration: 1 }],
  }));
  before.audio_clips[0].box_windows = captureWindows(before.audio_clips[0], model.audioBoxSpans(before), { source: 'audio1' });
  splitWindows(before, 'a', 'a', 'right', 2, { preserveOffset: true });
  assert.deepEqual(before.audio_clips[0].box_windows.by_box.a, { offset: 0, source_start: 10, duration: 1 });
  assert.equal(before.audio_clips[0].box_windows.by_box.right, undefined);
  validateWindows(before.audio_clips[0], before.boxes, { source: 'audio1' });

  // oldId === rightId (leading split where original id stays on right half)
  const swap = state();
  swap.boxes.unshift({ id: 'lead', frames: 96, exact: true });
  splitWindows(swap, 'a', 'lead', 'a', 1, { preserveOffset: true });
  assert.deepEqual(swap.audio_clips[0].box_windows.by_box.lead, { offset: 0, source_start: 30, duration: 1 });
  assert.deepEqual(swap.audio_clips[0].box_windows.by_box.a, { offset: 1, source_start: 31, duration: 3 });
  validateWindows(swap.audio_clips[0], swap.boxes, { source: 'audio1' });
});

test('splitClipAt partitions locked audio across freeze, pinned-take, unrendered, and pre-trimmed clips', () => {
  const makeLocked = (boxDef, clipDef = { slot: 'audio1', start: 0, source_start: 10, duration: 4 }) => {
    const s = model.parseState(JSON.stringify({
      boxes: [boxDef],
      audio_clips: [clipDef],
    }));
    s.audio_clips[0].box_windows = captureWindows(s.audio_clips[0], model.audioBoxSpans(s), { source: clipDef.slot });
    return s;
  };
  const heard = (s) => outputWindows(
    s.audio_clips[0],
    resolveWindows(s.audio_clips[0], model.audioBoxSpans(s)),
    timelineAudioParts(s),
  );

  // 1. Freeze clip split preserves base-take offset on right half
  const sFreeze = makeLocked({
    id: 'a', frames: 96, exact: true, cut: true, prompt: 'Freeze',
    freeze: { source_take: 'T1', source_frame: 5, frames: 96 },
  });
  const beforeFreeze = heard(sFreeze);
  const freezeSplit = model.splitClipAt(sFreeze, 0, 36);
  validateWindows(sFreeze.audio_clips[0], sFreeze.boxes, { source: 'audio1' });
  assert.deepEqual(sFreeze.audio_clips[0].box_windows.by_box.a, { offset: 0, source_start: 10, duration: 1.5 });
  assert.deepEqual(sFreeze.audio_clips[0].box_windows.by_box[freezeSplit.rightId], { offset: 1.5, source_start: 11.5, duration: 2.5 });
  assert.ok(equivalentWindows(beforeFreeze, heard(sFreeze)));

  // 2. Pinned-take split (including pre-trimmed clip) preserves base-take offset
  const sPinned = makeLocked({
    id: 'a', frames: 96, trim_in: 12, trim_out: 84, exact: true, cut: true, prompt: 'Pinned', source_take: 'T1',
  });
  const beforePinned = heard(sPinned);
  const pinnedSplit = model.splitClipAt(sPinned, 0, 48, 'T1');
  validateWindows(sPinned.audio_clips[0], sPinned.boxes, { source: 'audio1' });
  assert.deepEqual(sPinned.audio_clips[0].box_windows.by_box.a, { offset: 0, source_start: 10, duration: 2 });
  assert.deepEqual(sPinned.audio_clips[0].box_windows.by_box[pinnedSplit.rightId], { offset: 2, source_start: 12, duration: 2 });
  assert.ok(equivalentWindows(beforePinned, heard(sPinned)));

  // 3. Unrendered untrimmed split rebases right half offset to 0
  const sUnrend = makeLocked({ id: 'a', frames: 96, exact: true, cut: true, prompt: 'Draft' });
  const beforeUnrend = heard(sUnrend);
  const unrendSplit = model.splitClipAt(sUnrend, 0, 36, null);
  validateWindows(sUnrend.audio_clips[0], sUnrend.boxes, { source: 'audio1' });
  assert.deepEqual(sUnrend.audio_clips[0].box_windows.by_box.a, { offset: 0, source_start: 10, duration: 1.5 });
  assert.deepEqual(sUnrend.audio_clips[0].box_windows.by_box[unrendSplit.rightId], { offset: 0, source_start: 11.5, duration: 2.5 });
  assert.ok(equivalentWindows(beforeUnrend, heard(sUnrend)));

  // 4. Pre-trimmed unrendered split clears trim_in and drops leading offset tIn / FPS from both halves
  const sPreTrim = makeLocked({
    id: 'a', frames: 120, trim_in: 24, trim_out: 96, exact: true, cut: true, prompt: 'Trimmed draft',
  }, { slot: 'audio1', start: 0, source_start: 10, duration: 5 });
  const beforePreTrim = heard(sPreTrim);
  const preTrimSplit = model.splitClipAt(sPreTrim, 0, 60, null);
  validateWindows(sPreTrim.audio_clips[0], sPreTrim.boxes, { source: 'audio1' });
  assert.equal(sPreTrim.boxes[0].trim_in, undefined);
  assert.equal(sPreTrim.boxes[1].trim_in, undefined);
  assert.deepEqual(sPreTrim.audio_clips[0].box_windows.by_box.a, { offset: 0, source_start: 11, duration: 1.5 });
  assert.deepEqual(sPreTrim.audio_clips[0].box_windows.by_box[preTrimSplit.rightId], { offset: 0, source_start: 12.5, duration: 2.5 });
  assert.ok(equivalentWindows(beforePreTrim, heard(sPreTrim)));

  // 5. Unrendered split where locked audio starts after the cut omits left zero-duration entry
  const sLate = makeLocked(
    { id: 'a', frames: 120, trim_in: 24, trim_out: 96, exact: true, cut: true, prompt: 'Late audio' },
    { slot: 'audio1', start: 3, source_start: 20, duration: 1 },
  );
  const beforeLate = heard(sLate);
  const lateSplit = model.splitClipAt(sLate, 0, 60, null);
  validateWindows(sLate.audio_clips[0], sLate.boxes, { source: 'audio1' });
  assert.equal(sLate.audio_clips[0].box_windows.by_box.a, undefined);
  assert.deepEqual(sLate.audio_clips[0].box_windows.by_box[lateSplit.rightId], { offset: 0.5, source_start: 20, duration: 1 });
  assert.ok(equivalentWindows(beforeLate, heard(sLate)));
});

test('branchFromFrame archived-tail and insertFreezeFrame mid-clip partition locked audio windows', () => {
  // 1. branchFromFrame with archiveTail: true partitions box -> (box, tailBox) and leaves branchBox unassigned
  const sBranch = model.parseState(JSON.stringify({
    boxes: [{ id: 'a', frames: 96, exact: true, cut: true, prompt: 'Base', source_take: 'T1' }],
    audio_clips: [{ slot: 'audio1', start: 0, source_start: 10, duration: 4 }],
  }));
  sBranch.audio_clips[0].box_windows = captureWindows(sBranch.audio_clips[0], model.audioBoxSpans(sBranch), { source: 'audio1' });
  const branchRes = model.branchFromFrame(sBranch, 0, 48, 0, {
    archiveTail: true,
    activeTakeCreated: 'T1',
    exact: true,
  });
  validateWindows(sBranch.audio_clips[0], sBranch.boxes, { source: 'audio1' });
  const branchMap = sBranch.audio_clips[0].box_windows.by_box;
  assert.deepEqual(branchMap.a, { offset: 0, source_start: 10, duration: 2 });
  assert.equal(branchMap[branchRes.branchId], undefined);
  assert.deepEqual(branchMap[branchRes.archivedTailId], { offset: 2, source_start: 12, duration: 2 });

  // 2. insertFreezeFrame mid-clip partitions locked audio across left and right halves, leaving freezeBox unassigned
  const sIns = model.parseState(JSON.stringify({
    boxes: [{ id: 'a', frames: 96, exact: true, cut: true, prompt: 'Base', source_take: 'T1' }],
    audio_clips: [{ slot: 'audio1', start: 0, source_start: 10, duration: 4 }],
  }));
  sIns.audio_clips[0].box_windows = captureWindows(sIns.audio_clips[0], model.audioBoxSpans(sIns), { source: 'audio1' });
  const insRes = model.insertFreezeFrame(sIns, 0, 36, 'T1', 24);
  assert.equal(insRes.split, true);
  validateWindows(sIns.audio_clips[0], sIns.boxes, { source: 'audio1' });
  const insMap = sIns.audio_clips[0].box_windows.by_box;
  assert.deepEqual(insMap.a, { offset: 0, source_start: 10, duration: 1.5 });
  assert.equal(insMap[insRes.freezeId], undefined);
  assert.deepEqual(insMap[insRes.rightId], { offset: 1.5, source_start: 11.5, duration: 2.5 });
});
