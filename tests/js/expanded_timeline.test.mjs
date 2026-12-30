import test from 'node:test';
import assert from 'node:assert/strict';
import * as model from '../../web/h3c_timeline_model.mjs';
import * as tracks from '../../web/h3c_tracks.mjs';
import { captureWindows, sourceOrigin } from '../../web/h3c_audio_windows.mjs';
import { createEmptyPromptSpec } from '../../web/h3c_prompt_spec.mjs';
import {
  availablePlugItems,
  cardWidthTier,
  clipReferenceSlots,
  computeDefaultExpandedZoom,
  computeExpandedSpans,
  computeMemoryBuses,
  countPromptSections,
  gridFrameSteps,
  heardAudioSlices,
  layoutNestedBridges,
  memoryBusSide,
  promptCellSummary,
} from '../../web/h3c_expanded_timeline.mjs';

function makeStructuredSpec(overrides = {}) {
  const base = createEmptyPromptSpec();
  return { ...base, ...overrides };
}

function makeState(extra = {}) {
  return model.parseState(JSON.stringify({
    version: 1,
    prompt: 'Neo-noir night cinematography.',
    bible: {
      version: 1,
      next: 5,
      entities: [
        { id: 'e1', name: 'Nadia', kind: 'character', description: 'Young woman', pictures: ['image17'] },
        { id: 'e2', name: 'Drone', kind: 'prop', description: 'Black drone', pictures: ['image18'] },
        { id: 'e3', name: 'Alley', kind: 'place', description: 'Wet alley', pictures: ['image19'] },
        { id: 'e4', name: 'Subway', kind: 'place', description: 'Subway hall', pictures: ['image20'] },
      ],
    },
    pictures: [
      { slot: 'image17', file: { type: 'input', subfolder: '', filename: 'nadia.png' } },
      { slot: 'image18', file: { type: 'input', subfolder: '', filename: 'drone.png' } },
      { slot: 'image19', file: { type: 'input', subfolder: '', filename: 'alley.png' } },
      { slot: 'image20', file: { type: 'input', subfolder: '', filename: 'subway.png' } },
    ],
    boxes: [
      {
        id: 'c1', frames: 107, cut: true, new_scene: true, seed: 101, memory: 'scene',
        schedule: { entities: ['e1', 'e2'], place: 'e3' },
        cast: { '<Subject 1>': 'e1', '<Subject 2>': 'e2' },
        beat: 'Nadia hides behind the dumpster.',
        prompt_spec: makeStructuredSpec({
          summary: 'Nadia hides behind a dumpster.',
          subject_definitions: [{ target: '<Subject 1>', description: 'Nadia', sources: [{ slot: 'image17', role: 'character' }] }],
          shots: [{
            number: 1, start_ms: 0, transition: '',
            composition: { shot_size: 'Medium wide', framing: 'Low 3/4' },
            camera_chain: { movement: 'push in' },
            action_chain: { primary_action: '<Subject 1> crouches in the rain while @audio1 patters.' },
            scene_sound: 'Rain on steel.',
          }],
          overall_soundscape: 'Steady night rain.',
        }),
      },
      {
        id: 'c2', frames: 85, cut: false, seed: 102, memory: 'scene',
        schedule: { entities: ['e1', 'e2'], place: 'e3' },
        beat: 'She sprints down the alley.',
        prompt_spec: makeStructuredSpec({
          summary: 'Sprint and archway whisper.',
          shots: [
            {
              number: 1, start_ms: 0, transition: '',
              composition: { shot_size: 'Medium wide', framing: '' },
              camera_chain: { movement: 'side tracking' },
              action_chain: { primary_action: '<Subject 1> sprints across wet asphalt.' },
              scene_sound: 'Splashing boots.',
            },
            {
              number: 2, start_ms: 1900, transition: 'cut',
              composition: { shot_size: 'Close-up', framing: 'Tight' },
              camera_chain: { movement: 'handheld' },
              action_chain: { primary_action: '<Subject 1> skids behind an archway.' },
              dialogue: [{ speakers: ['S1'], identity: '<Subject 1>', language: 'English', text: 'Move—now!' }],
              scene_sound: 'Sharp breath.',
            },
          ],
          overall_soundscape: 'Driving rain.',
        }),
      },
      {
        id: 'c3', frames: 107, cut: true, seed: 103, memory: 'cast',
        schedule: { entities: ['e1'], place: 'e3' },
        cast: { '<Subject 1>': 'e1' },
        beat: 'Nadia pulls the brass keycard.',
        prompt_spec: makeStructuredSpec({
          summary: 'Keycard at steel door.',
          shots: [{
            number: 1, start_ms: 0, transition: '',
            composition: { shot_size: 'Medium shot', framing: '' },
            camera_chain: { movement: 'dolly in', secondary_movement: 'handheld' },
            action_chain: { primary_action: '<Subject 1> reaches into her jacket pocket.' },
          }],
        }),
      },
      {
        id: 'c4', frames: 124, cut: true, new_scene: true, seed: 104, memory: 'selected',
        memories: [
          { box: 'c1', frame: 34, label: 'navy bomber & wet hair' },
          { box: 'c3', frame: 68, label: 'scratched brass keycard' },
        ],
        schedule: { entities: ['e1'], place: 'e4' },
        beat: 'Nadia vaults the subway turnstile.',
        prompt_spec: makeStructuredSpec({
          summary: 'Subway turnstile vault.',
          shots: [{
            number: 1, start_ms: 0, transition: '',
            composition: { shot_size: 'Wide', framing: '' },
            camera_chain: { movement: 'follow tracking' },
            action_chain: { primary_action: '<Subject 1> vaults the turnstile.' },
          }],
        }),
      },
    ],
    ...extra,
  }));
}

test('gridFrameSteps generates exact H3 grid lengths from model.limits & GRID without hardcoding', () => {
  const fresh = gridFrameSteps(true, 39, 362);
  assert.equal(fresh[0], 22);
  assert.equal(fresh.at(-1), 362);
  assert.equal(fresh.length, 21);
  for (const f of fresh) {
    assert.equal((f - model.GRID_BASE) % model.GRID, 0);
    assert.equal(model.snapFrames(f, true, 39, 362), f);
  }

  const cont = gridFrameSteps(false, 39, 362);
  assert.equal(cont[0], 17);
  assert.equal(cont.at(-1), 323);
  assert.equal(cont.length, 19);
  for (const f of cont) {
    assert.equal(f % model.GRID, 0);
    assert.equal(model.snapFrames(f, false, 39, 362), f);
  }

  // Long timeline limit and impossible context
  const longFresh = gridFrameSteps(true, 39, 702);
  assert.equal(longFresh.at(-1), 702);
  assert.deepEqual(gridFrameSteps(false, 400, 362), []);
});

test('computeExpandedSpans handles linear timelines, trims, FLF2VA/insert/edit/bypassed bridges, and track mode', () => {
  // Empty state
  assert.deepEqual(computeExpandedSpans({ boxes: [] }), {
    items: [], boxSpans: {}, bridgeSpans: {}, totalFrames: 0, baseFrames: 0, insertedFrames: 0, trackMode: false,
  });

  // Linear with FLF2VA inserted bridge before c4, zero-time edit bridge before c3, and trim on c1
  const state = makeState();
  state.boxes[0].trim_in = 7; // 107 -> 100 visible frames
  model.insertBridge(state, 2, 'edit', { frames: 37 });
  model.insertBridge(state, 3, 'flf2va', { frames: 37, camera: { movement: 'Whip-pan', speed: 'fast' } });

  const spans = computeExpandedSpans(state);
  assert.equal(spans.trackMode, false);
  assert.equal(spans.baseFrames, 100 + 85 + 107 + 124);
  assert.equal(spans.insertedFrames, 37);
  assert.equal(spans.totalFrames, 416 + 37);
  assert.deepEqual(spans.items.map((it) => `${it.kind}:${it.id}`), [
    'clip:c1', 'clip:c2', 'clip:c3', 'bridge:bridge:c4', 'clip:c4',
  ]);
  // Zero-time edit bridge stays attached to c3 without inserting frames
  assert.equal(spans.boxSpans.c3.bridge?.mode, 'edit');
  assert.equal(spans.bridgeSpans.c4.frames, 37);
  assert.equal(spans.bridgeSpans.c4.cameraLabel, 'Whip-pan · Fast');
  assert.equal(spans.boxSpans.c4.startFrame, 100 + 85 + 107 + 37);
  assert.equal(spans.boxSpans.c1.joinKind, null);
  assert.equal(spans.boxSpans.c2.joinKind, 'continue');
  assert.equal(spans.boxSpans.c3.joinKind, 'cut');
  assert.equal(spans.boxSpans.c4.joinKind, 'new_scene');

  const totalPct = spans.items.reduce((sum, it) => sum + it.widthPct, 0);
  assert.ok(Math.abs(totalPct - 100) < 1e-9);
  for (let i = 1; i < spans.items.length; i += 1) {
    const prev = spans.items[i - 1];
    assert.ok(Math.abs((prev.leftPct + prev.widthPct) - spans.items[i].leftPct) < 1e-9);
  }

  // Bypassed FLF2VA bridge adds 0 frames and does not emit a bridge span item
  state.bridges.find((b) => b.before === 'c4').bypass = true;
  const bypassed = computeExpandedSpans(state);
  assert.equal(bypassed.insertedFrames, 0);
  assert.equal(bypassed.items.filter((it) => it.kind === 'bridge').length, 0);
  assert.equal(bypassed.boxSpans.c4.bridge?.bypass, true);

  // 0-frame trimmed clip right before an inserting bridge stays before the bridge (not shifted past it)
  const zeroState = makeState();
  zeroState.boxes[0].trim_out = 0; // 0 visible frames at baseStart=0
  zeroState.boxes[1].cut = true;
  model.insertBridge(zeroState, 1, 'flf2va', { frames: 37 });
  const zSpans = computeExpandedSpans(zeroState);
  assert.equal(zSpans.boxSpans.c1.startFrame, 0);
  assert.equal(zSpans.bridgeSpans.c2.startFrame, 0);
  assert.equal(zSpans.boxSpans.c2.startFrame, 37);

  // Multi-track mode with gap and overlapping cutaway on V2 — never drops any clip
  const trackState = makeState();
  tracks.enableTracks(trackState);
  const v2 = tracks.addTrack(trackState, 'video');
  trackState.boxes[2].start += 30; // gap on V1
  trackState.boxes.push({
    id: 'cutaway', track: v2, start: 40, frames: 56, cut: true, seed: 999, prompt: 'Cutaway', first: '', last: '', memory: 'off',
  });
  const tSpans = computeExpandedSpans(trackState);
  assert.equal(tSpans.trackMode, true);
  assert.equal(tSpans.items.filter((it) => it.kind === 'clip').length, 5);
  assert.equal(tSpans.boxSpans.cutaway.startFrame, 40);
  assert.equal(tSpans.boxSpans.cutaway.endFrame, 96);
  // Time-ordered: c1 (0), cutaway (40), c2 (107), ...
  assert.equal(tSpans.items[0].id, 'c1');
  assert.equal(tSpans.items[1].id, 'cutaway');
  assert.equal(tSpans.items[2].id, 'c2');
});

test('computeMemoryBuses classifies scene, scene_tail, cast, and selected with plain-language labels and non-overlapping tiers', () => {
  const state = makeState();

  // Clip 1: no backward links
  assert.deepEqual(computeMemoryBuses(state, 0), []);

  // Clip 2 (extends Clip 1, memory='scene'): deduplicated single Scene memory link
  const c2Buses = computeMemoryBuses(state, 1);
  assert.equal(c2Buses.length, 1);
  assert.equal(c2Buses[0].memKind, 'scene');
  assert.equal(c2Buses[0].label, 'Scene memory · Clip 1');
  assert.equal(c2Buses[0].badge, 'Scene');
  assert.equal(c2Buses[0].tier, 0);

  // Clip 3 (cut from Clip 2 which speaks, memory='cast', Nadia in Clip 1 + Alley in Clip 2)
  const c3Buses = computeMemoryBuses(state, 2);
  assert.equal(c3Buses.length, 2);
  // Shorter span (Clip 3 -> Clip 2, span 1) gets tier 0; longer jump (Clip 3 -> Clip 1, span 2) gets tier 1
  assert.equal(c3Buses[0].toIndex, 1);
  assert.equal(c3Buses[0].memKind, 'cast');
  assert.equal(c3Buses[0].label, 'Cast memory · Clip 2 (Alley)');
  assert.equal(c3Buses[0].badge, 'Cast · Alley');
  assert.equal(c3Buses[0].tier, 0);

  assert.equal(c3Buses[1].toIndex, 0);
  assert.equal(c3Buses[1].memKind, 'cast');
  assert.equal(c3Buses[1].label, 'Cast memory · Clip 1 (Nadia)');
  assert.equal(c3Buses[1].badge, 'Cast · Nadia');
  assert.equal(c3Buses[1].tier, 1);

  // Clip 3 with memory='scene' on same-scene cut: automatic cut carry-over -> Cut prev shot (tier 0) + scene start (tier 1)
  const sceneCutState = makeState();
  sceneCutState.boxes[2].memory = 'scene';
  const scBuses = computeMemoryBuses(sceneCutState, 2);
  assert.equal(scBuses.length, 2);
  assert.equal(scBuses[0].memKind, 'scene_tail');
  assert.equal(scBuses[0].label, 'Cut prev shot · Clip 2');
  assert.equal(scBuses[0].badge, 'Cut prev');
  assert.equal(scBuses[0].note, 'Automatic previous shot carried across same-scene cut');
  assert.equal(scBuses[0].tier, 0);
  assert.equal(scBuses[1].memKind, 'scene');
  assert.equal(scBuses[1].label, 'Scene memory · Clip 1');
  assert.equal(scBuses[1].badge, 'Scene');
  assert.equal(scBuses[1].tier, 1);

  // Clip 3 with memory='cast' on a silent same-scene cut where prev clip doesn't carry the cast entity:
  // automatic cut carry-over is labeled 'Cut prev shot' (never 'End of prev'!) alongside Cast memory
  const castCutState = makeState();
  castCutState.boxes[1].prompt_spec.shots[1].dialogue = [];
  castCutState.boxes[1].prompt = '';
  castCutState.boxes[1].schedule = { entities: [], place: 'e3' };
  const ccBuses = computeMemoryBuses(castCutState, 2);
  assert.ok(ccBuses.some((b) => b.memKind === 'scene_tail' && b.label === 'Cut prev shot · Clip 2' && b.badge === 'Cut prev'),
    `Cast + same-scene cut carries automatic 'Cut prev shot', got ${JSON.stringify(ccBuses)}`);
  assert.ok(ccBuses.some((b) => b.memKind === 'cast' && b.label === 'Cast memory · Clip 1 (Nadia)'),
    `Cast + same-scene cut keeps Cast memory wire, got ${JSON.stringify(ccBuses)}`);
  assert.equal(ccBuses.some((b) => b.label.includes('End of prev') || b.badge === 'End of prev'), false,
    'memory="cast" must never be mislabeled End of prev');

  // Clip 4 (new_scene, memory='selected' with 2 pinned moments: c3 @ 68f and c1 @ 34f)
  const c4Buses = computeMemoryBuses(state, 3);
  assert.equal(c4Buses.length, 2);
  // Closer pin (Clip 3, span 1) -> tier 0; farther pin (Clip 1, span 3) -> tier 1
  assert.equal(c4Buses[0].toIndex, 2);
  assert.equal(c4Buses[0].memKind, 'selected');
  assert.equal(c4Buses[0].label, 'Pinned moment · Clip 3 (2.8 s)');
  assert.equal(c4Buses[0].badge, 'Pinned · 2.8 s');
  assert.equal(c4Buses[0].note, 'scratched brass keycard');
  assert.equal(c4Buses[0].tier, 0);

  assert.equal(c4Buses[1].toIndex, 0);
  assert.equal(c4Buses[1].memKind, 'selected');
  assert.equal(c4Buses[1].label, 'Pinned moment · Clip 1 (1.4 s)');
  assert.equal(c4Buses[1].badge, 'Pinned · 1.4 s');
  assert.equal(c4Buses[1].note, 'navy bomber & wet hair');
  assert.equal(c4Buses[1].tier, 1);

  // Global 'all' mode (index = null): verify zero overlapping intervals per (side, tier) and zero internal cN/fNN codes
  const allBuses = computeMemoryBuses(state, null);
  assert.ok(allBuses.length >= 5);
  const bySideTier = new Map();
  for (const b of allBuses) {
    assert.ok(b.toIndex < b.fromIndex);
    assert.equal(b.side, memoryBusSide(b.memKind));
    assert.doesNotMatch(b.label, /\bc\d+\b|\bf\d+\b/i);
    assert.doesNotMatch(b.badge, /\bc\d+\b|\bf\d+\b/i);
    const key = `${b.side}:${b.tier}`;
    const list = bySideTier.get(key) ?? [];
    for (const prev of list) {
      assert.equal(b.toIndex < prev.fromIndex && prev.toIndex < b.fromIndex, false,
        `${key} overlap between [${b.toIndex},${b.fromIndex}] and [${prev.toIndex},${prev.fromIndex}]`);
    }
    list.push(b);
    bySideTier.set(key, list);
  }

  // Unified top-lane tier packing: local scene_tail takes inner tier 0; overlapping pinned moments stack on outer tiers 1 & 2!
  const mixed = makeState();
  mixed.boxes[3].new_scene = false; // same-scene cut -> automatic scene_tail to c3 + pinned moments to c3 and c1
  const mixedBuses = computeMemoryBuses(mixed, 3);
  assert.equal(mixedBuses.length, 3);
  assert.equal(mixedBuses.every((b) => b.side === 'above'), true, 'All memory modes unify above Video');
  assert.equal(mixedBuses[0].memKind, 'scene_tail');
  assert.equal(mixedBuses[0].tier, 0);
  assert.equal(mixedBuses[1].memKind, 'selected');
  assert.equal(mixedBuses[1].tier, 1);
  assert.equal(mixedBuses[2].memKind, 'selected');
  assert.equal(mixedBuses[2].tier, 2);

  // Explicit scene_tail mode reserves 'End of prev' strictly for memory='scene_tail' + memory='off'
  state.boxes[1].memory = 'scene_tail';
  const tail = computeMemoryBuses(state, 1);
  assert.equal(tail.length, 1);
  assert.equal(tail[0].memKind, 'scene_tail');
  assert.equal(tail[0].label, 'End of prev · Clip 1');
  assert.equal(tail[0].badge, 'End of prev');

  state.boxes[1].memory = 'off';
  assert.deepEqual(computeMemoryBuses(state, 1), []);
  assert.deepEqual(computeMemoryBuses(state, 99), []);

  // Track mode with out-of-order boxes array (chronologically earlier clip stored at higher index)
  const ooo = makeState();
  tracks.enableTracks(ooo);
  // Swap array order of c1 (start 0) and c2 (start 107) while preserving timeline starts
  [ooo.boxes[0], ooo.boxes[1]] = [ooo.boxes[1], ooo.boxes[0]];
  // Now index 0 is c2 (start 107, cut:false, memory:'scene'), index 1 is c1 (start 0)
  const oooBuses = computeMemoryBuses(ooo, 0);
  assert.equal(oooBuses.length, 1);
  assert.equal(oooBuses[0].fromId, 'c2');
  assert.equal(oooBuses[0].toId, 'c1');
  assert.equal(oooBuses[0].toIndex, 1);
  assert.equal(oooBuses[0].memKind, 'scene');
  assert.equal(oooBuses[0].tier, 0);
});

test('clipReferenceSlots & availablePlugItems deduplicate Cast portraits, handle looks, unowned/video/audio refs & disabled state', () => {
  const state = makeState();
  // Give Nadia a look change starting at c3 using image21
  state.bible.entities[0].looks = [{ from: 'c3', description: 'Nadia soaked', pictures: ['image21'] }];
  state.boxes[0].first = 'image17'; // owned by Nadia -> must NOT double-count
  state.boxes[0].last = 'image22';  // c2 continues c1 -> box.last disabled on c1 (must NOT appear!)
  state.boxes[2].last = 'image22';  // c4 is cut -> box.last IS active on c3 (must appear!)
  state.boxes[3].prompt_spec.shots[0].action_chain.primary_action = '<Subject 1> watches @video1 with @video_audio1 and @image22.';
  state.disabled_refs = ['image18', 'video1'];

  const connected = {
    images: [
      { name: 'image17', title: 'nadia.png', preview: '/img/nadia.png' },
      { name: 'image18', title: 'drone.png', preview: '/img/drone.png' },
      { name: 'image19', title: 'alley.png', preview: '/img/alley.png' },
      { name: 'image20', title: 'subway.png', preview: '/img/subway.png' },
      { name: 'image21', title: 'nadia_wet.png', preview: '/img/nadia_wet.png' },
      { name: 'image22', title: 'keycard_still.png', preview: '/img/keycard.png' },
    ],
    videos: [{ name: 'video1', title: 'ref_motion.mp4', preview: '/vid/ref.png' }],
    audios: [{ name: 'audio1', title: 'rain_foley.wav' }],
    video_audios: [],
  };

  // Clip 1: Nadia (image17), Drone (image18, disabled), Alley (image19), audio1 — disabled box.last (image22) omitted!
  const c1Refs = clipReferenceSlots(state, 0, connected);
  assert.deepEqual(c1Refs.map((r) => r.key), ['entity:e1', 'entity:e2', 'entity:e3', 'audio1']);
  assert.deepEqual(c1Refs.map((r) => r.slot), ['image17', 'image18', 'image19', 'audio1']);
  assert.equal(c1Refs.filter((r) => r.slot === 'image17').length, 1); // deduplicated portrait!
  assert.equal(c1Refs.find((r) => r.entityId === 'e1').preview, '/img/nadia.png');
  assert.equal(c1Refs.find((r) => r.entityId === 'e2').disabled, true);
  assert.equal(c1Refs.find((r) => r.slot === 'audio1').kind, 'audio');

  // Clip 3: Nadia resolves to her look picture image21 via picturesAt; active box.last (image22) IS included
  const c3Refs = clipReferenceSlots(state, 2, connected);
  const nadiaAtC3 = c3Refs.find((r) => r.entityId === 'e1');
  assert.equal(nadiaAtC3.slot, 'image21');
  assert.equal(nadiaAtC3.preview, '/img/nadia_wet.png');
  assert.ok(c3Refs.some((r) => r.slot === 'image22'));

  // Clip 4: video1 (disabled), video_audio1 (inherits video1 disabled), and unowned image22 appear
  const c4Refs = clipReferenceSlots(state, 3, connected);
  assert.equal(c4Refs.find((r) => r.slot === 'video1').disabled, true);
  assert.equal(c4Refs.find((r) => r.slot === 'video_audio1').disabled, true);
  assert.equal(c4Refs.find((r) => r.slot === 'image22').kind, 'image');

  // availablePlugItems deduplicates entity-owned slots (including look slots) and resolves looks per clip index
  const plugC1 = availablePlugItems(state, 0, connected);
  assert.equal(plugC1.filter((it) => it.entityId === 'e1').length, 1);
  assert.equal(plugC1.find((it) => it.entityId === 'e1').slot, 'image17');
  assert.equal(plugC1.some((it) => !it.entityId && (it.slot === 'image17' || it.slot === 'image21')), false);
  assert.ok(plugC1.some((it) => it.slot === 'image22' && it.kind === 'image'));
  assert.ok(plugC1.some((it) => it.slot === 'video1' && it.kind === 'video' && it.disabled === true));
  assert.ok(plugC1.some((it) => it.slot === 'audio1' && it.kind === 'audio'));

  const plugC3 = availablePlugItems(state, 2, connected);
  assert.equal(plugC3.find((it) => it.entityId === 'e1').slot, 'image21');
  assert.equal(plugC3.find((it) => it.entityId === 'e1').preview, '/img/nadia_wet.png');
});

test('countPromptSections & promptCellSummary handle structured, multi-shot, layer, legacy raw, and blank clips', () => {
  const state = makeState();

  // Structured Clip 1: 5 of 6 sections (no dialogue)
  const c1Count = countPromptSections(state.boxes[0]);
  assert.equal(c1Count.structured, true);
  assert.equal(c1Count.count, 5);
  assert.equal(c1Count.total, 6);
  assert.equal(c1Count.sections.dialogue, false);

  // Structured Multi-shot Clip 2 with dialogue
  const c2Summary = promptCellSummary(state, state.boxes[1]);
  assert.equal(c2Summary.structured, true);
  assert.equal(c2Summary.isMultiShot, true);
  assert.equal(c2Summary.shots.length, 2);
  assert.equal(c2Summary.shots[1].startMs, 1900);
  assert.equal(c2Summary.hasDialogue, true);
  assert.equal(c2Summary.dialogueText, 'Move—now!');
  assert.equal(c2Summary.cameraLabel, 'side tracking');
  assert.equal(c2Summary.soundText, 'Driving rain.');

  // Structured Clip 3 with combined 2-axis camera + alternate video layer
  state.boxes[2].layers = [{
    id: 'c3v2', seed: 5102, first: '', last: '', memory: 'off', memories: [], dialogue: 'cues',
    prompt: 'Extreme close-up on keycard.',
    prompt_spec: makeStructuredSpec({
      summary: 'Keycard insert.',
      shots: [{
        number: 1, start_ms: 0, transition: '',
        composition: { shot_size: 'Extreme close-up', framing: '' },
        camera_chain: { movement: 'static' },
        action_chain: { primary_action: 'Fingers tap brass keycard.' },
      }],
    }),
  }];
  state.boxes[2].switch = { cuts: [{ at: 54, to: 'c3v2' }], fade: 6, sound: 'screen' };

  const c3Main = promptCellSummary(state, state.boxes[2]);
  assert.equal(c3Main.cameraLabel, 'dolly in + handheld');
  assert.equal(c3Main.hasLayers, true);
  assert.equal(c3Main.layerCount, 2);
  assert.equal(c3Main.switchSummary.bars.length, 2);

  const c3Layer = promptCellSummary(state, state.boxes[2], 'c3v2');
  assert.equal(c3Layer.isLayer, true);
  assert.equal(c3Layer.layerLabel, '3b');
  assert.equal(c3Layer.beat, '');
  assert.equal(c3Layer.primaryText, 'Fingers tap brass keycard.');
  assert.equal(c3Layer.seed, 5102);

  // Secondary-only movement never formats as ' + handheld'; speed-only camera counts as written camera section
  const secOnlyBox = {
    id: 'sec', frames: 90, seed: 8, cut: true, first: '', last: '', memory: 'off', prompt: '',
    prompt_spec: makeStructuredSpec({
      shots: [{ number: 1, camera_chain: { movement: '', secondary_movement: 'handheld', speed: 'fast' } }],
    }),
  };
  assert.equal(promptCellSummary({ boxes: [secOnlyBox] }, secOnlyBox).cameraLabel, 'handheld');
  const speedOnlySpec = makeStructuredSpec({ shots: [{ number: 1, camera_chain: { speed: 'fast' } }] });
  assert.equal(countPromptSections(null, speedOnlySpec).sections.camera, true);

  // Legacy raw multi-shot prompt (no prompt_spec) preserves shotTiming startMs & transition
  const legacyBox = {
    id: 'legacy', frames: 90, seed: 77, cut: true, first: '', last: '', memory: 'off',
    prompt: [
      'summary:',
      'Rainy rooftop standoff.',
      '',
      'detailed_description:',
      '[Shot 1] Rooftop tension.',
      'Shot size: Wide shot',
      'Camera movement: slow pan right',
      'Dialogue: <Subject 1> (S1) says: <d>[English] Hold it.</d>',
      'Scene sound: Wind gusting.',
      '[Shot 2] At 00:01.900, the camera cuts to a new shot. Close reaction.',
    ].join('\n'),
  };
  const legacyCount = countPromptSections(legacyBox);
  assert.equal(legacyCount.structured, false);
  assert.equal(legacyCount.count, 5);
  assert.deepEqual(legacyCount.sections, {
    subjects: false, summary: true, shots: true, camera: true, dialogue: true, sound: true,
  });
  const legacySummary = promptCellSummary({ boxes: [legacyBox] }, legacyBox);
  assert.equal(legacySummary.isLegacyRaw, true);
  assert.equal(legacySummary.isBlank, false);
  assert.equal(legacySummary.isMultiShot, true);
  assert.equal(legacySummary.shots[1].startMs, 1900);
  assert.equal(legacySummary.shots[1].transition, 'cut');
  assert.equal(legacySummary.summary, 'Rainy rooftop standoff.');
  assert.equal(legacySummary.cameraLabel, 'slow pan right');
  assert.equal(legacySummary.dialogueText, 'Hold it.');
  assert.equal(legacySummary.soundText, 'Wind gusting.');

  // Blank / draft clip (and outline clip with beat but empty prompt — must NOT be flagged legacy raw)
  const blankBox = { id: 'draft', frames: 90, seed: 1, cut: true, first: '', last: '', memory: 'off', prompt: '' };
  const blankCount = countPromptSections(blankBox);
  assert.equal(blankCount.count, 0);
  const blankSummary = promptCellSummary({ boxes: [blankBox] }, blankBox);
  assert.equal(blankSummary.isBlank, true);
  assert.equal(blankSummary.isLegacyRaw, false);

  const beatOnlyBox = { id: 'beatOnly', frames: 90, seed: 2, cut: true, first: '', last: '', memory: 'off', beat: 'Opening beat.', prompt: '' };
  const beatOnlySummary = promptCellSummary({ boxes: [beatOnlyBox] }, beatOnlyBox);
  assert.equal(beatOnlySummary.isBlank, false);
  assert.equal(beatOnlySummary.isLegacyRaw, false);
  assert.equal(beatOnlySummary.beat, 'Opening beat.');
});

test('heardAudioSlices handles continuous audio across inserted bridges, box_windows, and disabled refs', () => {
  const state = makeState({
    audio_clips: [{
      slot: 'audio4',
      title: 'rain_chase_score.wav',
      file: { type: 'input', subfolder: '', filename: 'rain_chase_score.wav' },
      start: 0,
      source_start: 0,
      duration: 30,
      source_duration: 30,
      in_full_video: true,
    }],
  });
  // Insert a 37-frame FLF2VA bridge before c4 (index 3)
  model.insertBridge(state, 3, 'flf2va', { frames: 37 });

  // Continuous audio: c1 is unshifted, c4 is shifted forward by 37/24 s and advances sourceStart continuously
  const c1Slices = heardAudioSlices(state, 0);
  assert.equal(c1Slices.length, 1);
  assert.equal(c1Slices[0].slot, 'audio4');
  assert.equal(c1Slices[0].locked, false);
  assert.equal(c1Slices[0].shifted, false);
  assert.ok(Math.abs(c1Slices[0].start - 0) < 1e-6);
  assert.ok(Math.abs(c1Slices[0].end - 107 / 24) < 1e-6);

  const c4BaseStart = (107 + 85 + 107) / 24;
  const c4OutStart = (107 + 85 + 107 + 37) / 24;
  // Default (without through_bridges): audio pauses across inserted bridges (sourceStart === c4BaseStart)
  const pausedC4 = heardAudioSlices(state, 3);
  assert.equal(pausedC4.length, 1);
  assert.equal(pausedC4[0].locked, false);
  assert.equal(pausedC4[0].shifted, true);
  assert.ok(Math.abs(pausedC4[0].start - c4OutStart) < 1e-6);
  assert.ok(Math.abs(pausedC4[0].sourceStart - c4BaseStart) < 1e-6);
  assert.ok(Math.abs(pausedC4[0].baseStart - c4BaseStart) < 1e-6);

  // Continuous audio with through_bridges: true advances sourceStart continuously across inserted bridges
  state.audio_clips[0].through_bridges = true;
  const c4Slices = heardAudioSlices(state, 3);
  assert.equal(c4Slices.length, 1);
  assert.equal(c4Slices[0].locked, false);
  assert.equal(c4Slices[0].shifted, true);
  assert.ok(Math.abs(c4Slices[0].start - c4OutStart) < 1e-6);
  assert.ok(Math.abs(c4Slices[0].sourceStart - c4OutStart) < 1e-6);
  assert.ok(Math.abs(c4Slices[0].baseStart - c4BaseStart) < 1e-6);
  delete state.audio_clips[0].through_bridges;

  // Box-locked audio (`box_windows`): sourceStart stays pinned to c4's base start while output start shifts across bridge
  const clip = state.audio_clips[0];
  clip.box_windows = captureWindows(clip, model.audioBoxSpans(state), sourceOrigin(state, clip));
  const lockedC4 = heardAudioSlices(state, 3);
  assert.equal(lockedC4.length, 1);
  assert.equal(lockedC4[0].locked, true);
  assert.equal(lockedC4[0].shifted, true);
  assert.ok(Math.abs(lockedC4[0].start - c4OutStart) < 1e-6);
  assert.ok(Math.abs(lockedC4[0].sourceStart - c4BaseStart) < 1e-6);

  // Disabled audio ref returns empty slices
  state.disabled_refs = ['audio4'];
  assert.deepEqual(heardAudioSlices(state, 3), []);

  // Track mode with inserted bridge AND a stale bridge on non-cut c2: ignores stale bridge consistently
  delete state.disabled_refs;
  delete state.audio_clips[0].box_windows;
  state.bridges.push({ before: 'c2', mode: 'flf2va', frames: 37, seed: 99, prompt: 'stale' }); // c2 has cut:false!
  state.audio_clips[0].start = 150 / 24; // starts after c2 (107) and before c4 (299)
  tracks.enableTracks(state);
  const trackC4 = heardAudioSlices(state, 3);
  assert.equal(trackC4.length, 1);
  assert.ok(Math.abs(trackC4[0].start - c4OutStart) < 1e-6);
  // Stale bridge at c2 (107 <= 150) must NOT shift clip start; without through_bridges audio pauses across c4 bridge (sourceStart = c4BaseStart - 150/24)
  assert.ok(Math.abs(trackC4[0].sourceStart - (c4BaseStart - 150 / 24)) < 1e-6);
  assert.equal(trackC4[0].shifted, true);

  // With through_bridges: true in track mode, audio advances across c4's bridge (sourceStart = c4OutStart - 150/24)
  state.audio_clips[0].through_bridges = true;
  const trackC4Through = heardAudioSlices(state, 3);
  assert.equal(trackC4Through.length, 1);
  assert.ok(Math.abs(trackC4Through[0].start - c4OutStart) < 1e-6);
  assert.ok(Math.abs(trackC4Through[0].sourceStart - (c4OutStart - 150 / 24)) < 1e-6);
  assert.equal(trackC4Through[0].shifted, true);
});

test('heardAudioSlices includes slowed-clip extended tail audio and inverts tracks-mode reversed box_windows', () => {
  // 1. Slowed clip (frames=48 -> 2.0s rendered, speed=0.5 -> 96 visible frames = 4.0s)
  // Audio clip starts at 2.5s..3.5s (entirely inside the extended tail [2.0, 4.0))
  const slowState = model.normalize({
    version: 1,
    boxes: [
      { id: 'b1', frames: 48, exact: true, speed: 0.5, prompt: 'Slow shot' },
    ],
    audio_clips: [
      {
        slot: 'audio1',
        file: { filename: 'tail.wav', subfolder: '', type: 'input' },
        start: 2.5,
        source_start: 0,
        duration: 1.0,
        in_full_video: true,
      },
    ],
  });
  const slowSlices = heardAudioSlices(slowState, 0);
  assert.equal(slowSlices.length, 1);
  assert.ok(Math.abs(slowSlices[0].start - 2.5) < 1e-6);
  assert.ok(Math.abs(slowSlices[0].end - 3.5) < 1e-6);
  assert.ok(Math.abs(slowSlices[0].sourceStart - 0.0) < 1e-6);

  // 2. Tracks-mode reversed clip (frames=96 -> 4.0s, reverse=true) with box_windows at offset=0.5, duration=1.0
  // Reversed placement must invert offset: 4.0 - 0.5 - 1.0 = 2.5s..3.5s
  const revState = model.normalize({
    version: 1,
    boxes: [
      { id: 'b1', frames: 96, exact: true, reverse: true, prompt: 'Reversed shot' },
    ],
    audio_clips: [
      {
        slot: 'audio1',
        file: { filename: 'rev.wav', subfolder: '', type: 'input' },
        start: 0.5,
        source_start: 0,
        duration: 1.0,
        in_full_video: true,
        box_windows: {
          version: 1,
          source: { file: { filename: 'rev.wav', subfolder: '', type: 'input' } },
          placement: { start: 0.5, source_start: 0, duration: 1.0 },
          by_box: { b1: { offset: 0.5, source_start: 0, duration: 1.0 } },
        },
      },
    ],
  });
  tracks.enableTracks(revState);
  const revSlices = heardAudioSlices(revState, 0);
  assert.equal(revSlices.length, 1);
  assert.equal(revSlices[0].locked, true);
  assert.ok(Math.abs(revSlices[0].start - 2.5) < 1e-6);
  assert.ok(Math.abs(revSlices[0].end - 3.5) < 1e-6);

  // 3. Tracks-mode reversed clip with unlocked through_bridges: true audio must NOT invert offset
  const revUnlockedState = model.normalize({
    version: 1,
    boxes: [
      { id: 'b1', frames: 96, exact: true, reverse: true, prompt: 'Reversed shot' },
    ],
    audio_clips: [
      {
        slot: 'audio1',
        file: { filename: 'continuous.wav', subfolder: '', type: 'input' },
        start: 0.5,
        source_start: 0,
        duration: 1.0,
        in_full_video: true,
        through_bridges: true,
      },
    ],
  });
  tracks.enableTracks(revUnlockedState);
  const revUnlockedSlices = heardAudioSlices(revUnlockedState, 0);
  assert.equal(revUnlockedSlices.length, 1);
  assert.equal(revUnlockedSlices[0].locked, false);
  assert.ok(Math.abs(revUnlockedSlices[0].start - 0.5) < 1e-6);
  assert.ok(Math.abs(revUnlockedSlices[0].end - 1.5) < 1e-6);
});

test('cardWidthTier classifies normal (>=196), tight (168..195), and compact (<168)', () => {
  assert.equal(cardWidthTier(260), 'normal');
  assert.equal(cardWidthTier(196), 'normal');
  assert.equal(cardWidthTier(195), 'tight');
  assert.equal(cardWidthTier(168), 'tight');
  assert.equal(cardWidthTier(167), 'compact');
  assert.equal(cardWidthTier(104), 'compact');
  assert.equal(cardWidthTier(0), 'compact');
  assert.equal(cardWidthTier(Number.NaN), 'compact');
});

test('computeDefaultExpandedZoom fits small timelines at 1.0 and auto-scales larger timelines for readable visible cards', () => {
  assert.equal(computeDefaultExpandedZoom({ items: [] }, 1440), 1);

  const small = computeExpandedSpans(makeState()); // 4 clips -> fits comfortably at 1.0 on 1440px
  assert.equal(computeDefaultExpandedZoom(small, 1440), 1);

  const manyBoxes = Array.from({ length: 14 }, (_, i) => ({
    id: `b${i}`, frames: 90, cut: i > 0, seed: i + 1, first: '', last: '', memory: 'off', prompt: '',
  }));
  const large = computeExpandedSpans({ version: 1, boxes: manyBoxes });
  const z1440 = computeDefaultExpandedZoom(large, 1440);
  const z1280 = computeDefaultExpandedZoom(large, 1280);
  assert.ok(z1440 > 1.5 && z1440 <= 2.5, `14 clips at 1440px should default to comfortable zoom (~1.85), got ${z1440}`);
  assert.ok(z1280 > z1440, 'Narrower viewport needs slightly higher default zoom to keep cards readable');

  // Extreme clip count clamps at maxZoom
  const hugeBoxes = Array.from({ length: 200 }, (_, i) => ({
    id: `h${i}`, frames: 90, cut: true, seed: i + 1, first: '', last: '', memory: 'off', prompt: '',
  }));
  const huge = computeExpandedSpans({ version: 1, boxes: hugeBoxes });
  assert.equal(computeDefaultExpandedZoom(huge, 1280, { maxZoom: 16 }), 16);

  assert.equal(memoryBusSide('scene'), 'above');
  assert.equal(memoryBusSide('scene_tail'), 'above');
  assert.equal(memoryBusSide('cast'), 'above');
  assert.equal(memoryBusSide('selected'), 'above');
});

test('layoutNestedBridges positions insert/flf2va, straddling edit, and bypassed bridges with collision-free sub-row packing', () => {
  const state = makeState();
  // Put 3 adjacent bridges on a narrow layout so adjacent cards MUST pack onto non-overlapping sub-rows
  state.boxes[1].cut = true;
  state.boxes[2].cut = true;
  state.boxes[3].cut = true;
  state.bridges = [
    { before: 'c2', mode: 'flf2va', frames: 36, prompt: 'Bridge 1' },
    { before: 'c3', mode: 'edit', frames: 29, left: 14, right: 15, prompt: 'Edit cut' },
    { before: 'c4', mode: 'insert', frames: 36, bypass: true, prompt: 'Bypassed' },
  ];
  const spans = computeExpandedSpans(state);
  // Simulate a tight zoomed-out layout (narrow widths) where 120-136px bridge cards overlap horizontally
  const geom = {
    c1: { x: 0, w: 60 },
    'bridge:c2': { x: 76, w: 48 },
    c2: { x: 140, w: 60 },
    c3: { x: 216, w: 60 },
    c4: { x: 292, w: 60 },
  };
  const layout = { geom, contentW: 352, totalW: 394, seamW: 16 };
  const packed = layoutNestedBridges(state, spans, layout);

  assert.equal(packed.items.length, 3);
  assert.ok(packed.rowCount >= 2, `Tight adjacent bridges should pack onto >= 2 sub-rows, got ${packed.rowCount}`);

  const byBefore = Object.fromEntries(packed.items.map((p) => [p.before, p]));
  assert.equal(byBefore.c2.mode, 'flf2va');
  assert.equal(byBefore.c2.isBypassed, false);
  assert.equal(byBefore.c2.spanStartX, 76);
  assert.equal(byBefore.c2.spanEndX, 124);
  assert.ok(byBefore.c2.w >= 120, 'Narrow inserting bridge expands to readable min card width');

  assert.equal(byBefore.c3.isEdit, true);
  assert.equal(byBefore.c3.leftFrames, 14);
  assert.equal(byBefore.c3.rightFrames, 15);
  assert.ok(byBefore.c3.seamX > 200 && byBefore.c3.seamX < 220, 'Edit bridge seamX anchors cleanly on cut seam');
  assert.ok(byBefore.c3.w >= 128);

  assert.equal(byBefore.c4.isBypassed, true);

  // Verify ZERO horizontal overlap within any sub-row
  for (let r = 0; r < packed.rowCount; r += 1) {
    const rowItems = packed.items.filter((p) => p.row === r).sort((a, b) => a.x - b.x);
    for (let i = 1; i < rowItems.length; i += 1) {
      assert.ok(rowItems[i].x >= rowItems[i - 1].x + rowItems[i - 1].w,
        `Sub-row ${r} must have zero overlap: ${JSON.stringify(rowItems)}`);
    }
  }
});
