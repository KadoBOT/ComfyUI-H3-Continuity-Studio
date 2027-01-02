import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import * as tracks from '../../web/h3c_tracks.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
const fixture=JSON.parse(fs.readFileSync(new URL('../fixtures/timeline_tracks.json',import.meta.url)));
const sample=()=>structuredClone(fixture);
test('independent placements use shared time and same-track predecessor',()=>{
 const s=sample(); tracks.validate(s);
 assert.deepEqual(tracks.placements(s),[{id:'A',track:'v1',start:0,end:48},{id:'C',track:'v2',start:24,end:72},{id:'B',track:'v1',start:48,end:120}]);
 assert.equal(tracks.durationFrames(s),120); assert.equal(tracks.predecessor(s,'B'),'A'); assert.equal(tracks.predecessor(s,'C'),null);
});
test('track roundtrip keeps empty lanes and explicit placement',()=>{
 const s=model.parseState(JSON.stringify(sample()));
 const saved=JSON.parse(model.serialize(s)); assert.deepEqual(saved.tracks,fixture.tracks);
 assert.deepEqual(saved.boxes.map(b=>[b.id,b.track,b.start]),[['A','v1',0],['C','v2',24],['B','v1',48]]);
 assert.ok(saved.requires.includes(tracks.FEATURE)); assert.deepEqual(model.unknownFeatures(s),[]);
});
test('legacy conversion preserves IDs and layer settings without mutating on open',()=>{
 const s=model.parseState(JSON.stringify({version:1,boxes:[{id:'A',frames:48,exact:true,cut:true},{id:'B',frames:72,exact:true,cut:true}]}));
 assert.equal(s.tracks,undefined); const before=model.serialize(s); assert.equal(model.serialize(model.parseState(before)),before);
 tracks.enableTracks(s); assert.deepEqual(tracks.placements(s).map(p=>[p.id,p.start,p.end]),[['A',0,48],['B',48,120]]);
 const id=tracks.addTrack(s,'video'); assert.equal(tracks.trackContents(s,id).clips,0); tracks.removeTrack(s,id); assert.equal(s.tracks.length,1);
});
test('invalid placement is rejected without silently repairing the project',()=>{
 for(const value of [-1,1.5,true]) {const s=sample();s.boxes[0].start=value;assert.throws(()=>tracks.validate(s),/start/);}
 for(const change of [s=>s.boxes[0].track='missing',s=>s.boxes[0].track='a1',s=>s.boxes[2].start=20,s=>s.tracks.push({...s.tracks[0]})]) {const s=sample();change(s);assert.throws(()=>tracks.validate(s));}
});
test('removing a populated lane removes owned clips and dangling switches only',()=>{
 const s=sample();s.overlap_switches=[{id:'sw',from:'A',to:'C',at:40,fade:6,sound:'screen'}];
 const snapshot=structuredClone(s); assert.equal(tracks.trackContents(s,'v2').clips,1);
 tracks.removeTrack(s,'v2'); assert.deepEqual(s.boxes.map(b=>b.id),['A','B']);assert.deepEqual(s.overlap_switches,[]);
 Object.assign(s,snapshot);assert.deepEqual(s,snapshot);
});

test('conversion keeps legacy stack and timed text and audio sources',()=>{
 const s=sample(); delete s.tracks; s.boxes=s.boxes.filter(b=>b.id!=='C');for(const b of s.boxes){delete b.track;delete b.start;}
 s.boxes[0].layers=[{id:'layer',prompt:'Alternate.'}];s.boxes[0].switch={cuts:[{at:27,to:'layer'}],fade:6,sound:'screen'};
 s.timed_text={version:1,cues:[{id:'line',start:0,end:1,text:'Hello'}]};s.audio_clips=[{slot:'audio1',start:0,source_start:0,duration:5}];
 const before=structuredClone(s);tracks.enableTracks(s);assert.deepEqual(s.boxes[0].layers,before.boxes[0].layers);assert.deepEqual(s.boxes[0].switch,before.boxes[0].switch);
 assert.deepEqual(s.text_lanes[0].attachment,before.timed_text);assert.equal(s.timed_text,undefined);assert.equal(s.audio_clips[0].slot,'audio1');
 tracks.validate(s);assert.deepEqual(JSON.parse(model.serialize(model.parseState(model.serialize(s)))).text_lanes,s.text_lanes);
});

test('tracks share authoring time while insertion bridges pause the movie clock',()=>{
 // Fixture has v2 C [24, 72) covering v1 A->B cut at frame 48, so B's bridge is occluded.
 const occluded=sample();occluded.bridges=[{before:'B',frames:12}];
 assert.equal(tracks.isBridgeOccluded(occluded,'B'),true);
 assert.equal(tracks.outputFrame(occluded,48),48);
 assert.deepEqual(tracks.timelineFrame(occluded,53),{frame:53,bridgeId:null});
 assert.equal(tracks.outputSpans(occluded).at(-1).outputEnd,120);

 // Move v2 C to [72, 120) so the A->B seam at frame 48 is visible.
 const s=sample();s.boxes[1].start=72;s.bridges=[{before:'B',frames:12}];
 assert.equal(tracks.isBridgeOccluded(s,'B'),false);
 assert.equal(tracks.startFrame(s,'C'),72);assert.equal(tracks.outputFrame(s,48),60);
 assert.deepEqual(tracks.timelineFrame(s,53),{frame:48,bridgeId:'B'});
 assert.deepEqual(tracks.timelineFrame(s,84),{frame:72,bridgeId:null});
 assert.equal(tracks.outputSpans(s).at(-1).outputEnd,132);
 // activeBridges filtering
 assert.equal(tracks.outputSpans(s,null,[]).at(-1).outputEnd,120);
 assert.equal(tracks.outputFrame(s,48,undefined,[]),48);
 assert.deepEqual(tracks.timelineFrame(s,53,undefined,[]),{frame:53,bridgeId:null});
 assert.equal(tracks.outputSpans(s,null,['B']).at(-1).outputEnd,132);
 assert.equal(tracks.outputFrame(s,48,undefined,['B']),60);
 assert.equal(model.totalFrames(s),120);assert.equal(model.audioBoxSpans(s)[1].start,3);
 s.audio_clips=[{slot:'audio1',start:3,source_start:0,duration:1}];assert.equal(model.activeAudioClips(s,1).length,1);

 // Cutaway ending at cut=48 ([0, 48)) occludes v1 A->B bridge at cut-1=47.
 const endAtCut=sample();endAtCut.boxes[1].start=0;endAtCut.bridges=[{before:'B',frames:12}];
 assert.equal(tracks.visibleClipAt(endAtCut,47),'C');
 assert.equal(tracks.visibleClipAt(endAtCut,48),'B');
 assert.equal(tracks.isBridgeOccluded(endAtCut,'B'),true);
 assert.equal(tracks.outputSpans(endAtCut).at(-1).outputEnd,120);

 // Disabled v2 cutaway does NOT occlude v1 bridge.
 const disabledCut=structuredClone(occluded);disabledCut.boxes[1].disabled=true;
 assert.equal(tracks.isBridgeOccluded(disabledCut,'B'),false);
 assert.equal(tracks.outputSpans(disabledCut).at(-1).outputEnd,132);

 // overlap_switch holding v1 B visible across cut=48 prevents v2 C starting at 48 from occluding B's bridge.
 const swHold=sample();swHold.boxes[1].start=48;swHold.bridges=[{before:'B',frames:12}];
 assert.equal(tracks.isBridgeOccluded(swHold,'B'),true);
 swHold.overlap_switches=[{id:'sw1',from:'B',to:'C',at:72,fade:0,sound:'screen'}];
 assert.equal(tracks.visibleClipAt(swHold,47),'A');
 assert.equal(tracks.visibleClipAt(swHold,48),'B');
 assert.equal(tracks.isBridgeOccluded(swHold,'B'),false);
 assert.equal(tracks.outputSpans(swHold).at(-1).outputEnd,132);
});

test('generation validation and scene memory use the selected track',()=>{
 const s=sample();s.boxes[1].memory='scene';assert.deepEqual(model.memorySources(s,1),[]);
 s.boxes[0].frames=56;s.boxes[2].start=56;s.boxes[2].frames=34;s.boxes[2].cut=false;delete s.boxes[0].exact;delete s.boxes[2].exact;
 assert.equal(model.carryConflict(s,2,39),'');s.boxes[2].start=60;
 assert.match(model.carryConflict(s,2,39),/adjacent/);
});

test('tracks mode loop helpers honor track priority and TrackEditor enforces last-clip invariant and loop badge', async () => {
 const {installDom, findAll} = await import('./fake_dom.mjs');
 installDom();
 const element = Object.getPrototypeOf(document.createElement('div'));
 element.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100});
 if (!('validity' in element)) Object.defineProperty(element, 'validity', {get: () => ({valid: true})});
 element.querySelectorAll ??= () => [];
 element.querySelector ??= () => null;
 element.setCustomValidity ??= () => {};
 element.focus ??= () => {};
 const {TrackEditor} = await import('../../web/h3c_track_editor.mjs');
 const {TimelineEditor} = await import('../../web/h3c_timeline_editor.mjs');

 // Fixture has v1: A [0,48), B [48,120) and v2 (higher priority): C [24,72).
 const s = sample();
 assert.equal(model.firstClipIndex(s), 0, 'A covers frame 0');
 assert.equal(model.lastClipIndex(s), 2, 'B ends at max(end)=120');

 // Equal-priority tie-break for firstClipIndex picks higher box index (parity with backend/MCP).
 const equalTie = {
  version: 1,
  tracks: [{id: 'v1', type: 'video', name: 'Video 1'}],
  boxes: [
   {id: 'x', track: 'v1', start: 0, frames: 24, exact: true, cut: true, prompt: 'X', seed: 1},
   {id: 'y', track: 'v1', start: 0, frames: 24, exact: true, cut: true, prompt: 'Y', seed: 2},
  ],
 };
 assert.equal(model.firstClipIndex(equalTie), 1, 'equal-priority firstClipIndex breaks ties by higher index');

 // When every clip ending at max(end) has a continuing follower, lastClipIndex returns null (parity with backend/MCP).
 const nonTerminal = {
  version: 1,
  tracks: [{id: 'v1', type: 'video', name: 'Video 1'}],
  boxes: [
   {id: 'x', track: 'v1', start: 0, frames: 48, exact: true, cut: true, prompt: 'X', seed: 1},
   {id: 'y', track: 'v1', start: 48, frames: 0, exact: true, cut: false, prompt: 'Y', seed: 2},
  ],
 };
 // Override visible length via trim_in === rendered so x ends at 48 with continuing follower y at 48..48;
 // wait: y itself has no continuing follower, so verify with custom trackIndex where atEnd has only non-terminal.
 const fakeTi = {
  placements: [{id: 'x', track: 'v1', start: 0, end: 48}, {id: 'y', track: 'v1', start: 48, end: 47}],
  nextIndex: [1, null],
  prevIndex: [null, 0],
  prevAnyIndex: [null, 0],
  posInTrack: [0, 1],
  byTrack: new Map([['v1', [0, 1]]]),
  durationFrames: 48,
 };
 assert.equal(model.lastClipIndex(nonTerminal, fakeTi), null, 'returns null when no at-end clip is terminal');

 // If a higher-priority track v2 also covers frame 0 and ends at 120, higher-priority track wins!
 s.boxes[1].start = 0; // C covers [0,48) on v2 (higher priority than v1)
 assert.equal(model.firstClipIndex(s), 1, 'higher-priority v2 clip covering frame 0 wins as firstClipIndex');
 const topTail = {id: 'D', track: 'v2', start: 72, frames: 48, exact: true, cut: true, prompt: 'Top tail', seed: 4, loop_to_start: true};
 s.boxes.push(topTail);
 assert.equal(model.lastClipIndex(s), 3, 'higher-priority v2 clip ending at max(end)=120 wins as lastClipIndex');
 assert.equal(model.isLastClip(s, 3), true);
 assert.equal(model.isLastClip(s, 2), false);
 assert.equal(model.isLoopClosing(s, 3), true);
 assert.equal(model.isLoopEnabled(s), true);

 // TrackEditor renders the Loop badge on the looped last clip and clears loop_to_start if another clip moves later.
 const host = {
  text: model.serialize(s),
  read() { return this.text; },
  write(v) { this.text = v; },
  context: () => 39,
  connected: () => ({images: [], audios: []}),
  viewUrl: (f) => `/view?filename=${f.filename}`,
  changed() {},
 };
 const ed = new TimelineEditor(host);
 try {
  // Without an opening frame on Clip C yet, the track badge warns; once Clip C has a First guide it turns ready.
  let badges = findAll(ed.trackEditor.rows, (n) => n.classList?.contains('h3ct-loop-badge'));
  assert.equal(badges.length, 1);
  assert.match(badges[0].textContent, /⚠ Loop/);
  ed.state.boxes[1].previews = [{target: {kind: 'first'}, frame: 0, guide: {filename: 'c_first.png', subfolder: '', type: 'output'}}];
  ed.renderTrack();
  badges = findAll(ed.trackEditor.rows, (n) => n.classList?.contains('h3ct-loop-badge'));
  assert.equal(badges.length, 1);
  assert.match(badges[0].textContent, /↻ Loop/);
  const loopedTile = findAll(ed.trackEditor.rows, (n) => n.dataset?.boxId === 'D')[0];
  assert.equal(loopedTile.classList.contains('loop-closing'), true);

  // Adding a clip at frame 120 makes D non-last; TrackEditor.mutate() clears D.loop_to_start automatically.
  ed.playheadFrame = 120;
  ed.trackEditor.selectedTrack = 'v1';
  ed.trackEditor.addClip();
  const dBox = ed.state.boxes.find((b) => b.id === 'D');
  assert.equal(dBox.loop_to_start, undefined, 'TrackEditor.mutate clears loop_to_start once clip is no longer last');
 } finally {
  ed.destroy();
 }
});

test('visibleSpans includeSound splits spans on overlap switch sound overrides and third-track occlusion', () => {
 // Fixture: v1 A [0,48), B [48,120); v2 C [24,72). Overlap A/C is [24,48).
 const screenState = sample();
 screenState.overlap_switches = [{id: 'sw1', from: 'A', to: 'C', at: 40, fade: 0, sound: 'screen'}];
 // Default visibleSpans omits soundId and stays unchanged.
 assert.deepEqual(tracks.visibleSpans(screenState), [
  {start: 0, end: 40, id: 'A'},
  {start: 40, end: 72, id: 'C'},
  {start: 72, end: 120, id: 'B'},
 ]);
 assert.deepEqual(tracks.visibleSpans(screenState, null, {includeSound: true}), [
  {start: 0, end: 40, id: 'A', soundId: 'A'},
  {start: 40, end: 72, id: 'C', soundId: 'C'},
  {start: 72, end: 120, id: 'B', soundId: 'B'},
 ]);

 // sound: sw.from ('A') holds A's audio over C during [40, 48) and splits C at frame 48.
 const fromState = sample();
 fromState.overlap_switches = [{id: 'sw1', from: 'A', to: 'C', at: 40, fade: 0, sound: 'A'}];
 assert.deepEqual(tracks.visibleSpans(fromState, null, {includeSound: true}), [
  {start: 0, end: 40, id: 'A', soundId: 'A'},
  {start: 40, end: 48, id: 'C', soundId: 'A'},
  {start: 48, end: 72, id: 'C', soundId: 'C'},
  {start: 72, end: 120, id: 'B', soundId: 'B'},
 ]);

 // sound: sw.to ('C') starts C's audio over A during [24, 40) and splits A at frame 24.
 const toState = sample();
 toState.overlap_switches = [{id: 'sw1', from: 'A', to: 'C', at: 40, fade: 0, sound: 'C'}];
 assert.deepEqual(tracks.visibleSpans(toState, null, {includeSound: true}), [
  {start: 0, end: 24, id: 'A', soundId: 'A'},
  {start: 24, end: 40, id: 'A', soundId: 'C'},
  {start: 40, end: 72, id: 'C', soundId: 'C'},
  {start: 72, end: 120, id: 'B', soundId: 'B'},
 ]);

 // Third higher-priority track v3 occludes both A and C during [32, 44): v3 owns both video and sound.
 const occluded = sample();
 occluded.tracks.push({id: 'v3', type: 'video', name: 'Video 3'});
 occluded.boxes.push({id: 'D', track: 'v3', start: 32, frames: 12, exact: true, cut: true, prompt: 'Top', seed: 9});
 occluded.overlap_switches = [{id: 'sw1', from: 'A', to: 'C', at: 40, fade: 0, sound: 'A'}];
 assert.deepEqual(tracks.visibleSpans(occluded, null, {includeSound: true}), [
  {start: 0, end: 32, id: 'A', soundId: 'A'},
  {start: 32, end: 44, id: 'D', soundId: 'D'},
  {start: 44, end: 48, id: 'C', soundId: 'A'},
  {start: 48, end: 72, id: 'C', soundId: 'C'},
  {start: 72, end: 120, id: 'B', soundId: 'B'},
 ]);
});
