import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  buildAudioIndex,
  describeBox,
  joinKind,
  lintContinuationPair,
  lintScreenFx,
  setCut,
} from '../../web/h3c_timeline_model.mjs?v=2ff88f6004a7';

test('lintScreenFx flags unsolicited overlays and honors negations, diegetic crackle and shared context', () => {
  const hits = lintScreenFx('A corridor shot on 35mm with subtle film grain and vignette.');
  assert.deepEqual(hits.map((h) => h.token), ['vignette', 'grain', '35mm']);

  assert.deepEqual(
    lintScreenFx('Clean image without vignette, film grain, or overlays; campfire crackles softly.'),
    [],
  );

  assert.deepEqual(
    lintScreenFx('Warm 35mm grain on the rain.', 'Shot on 35mm with fine film grain.'),
    [],
  );
});

test('lintContinuationPair flags framing jumps, speed flips and same-scene lighting flips across boxes', () => {
  const prev = 'integrated_multimodal_description: [Shot 1] Wide establishing shot moving slowly under warm tungsten glow. <d>Bright morning!</d>\noverall_soundscape: Hum.';
  const next = 'integrated_multimodal_description: [Shot 1] Tight close-up darting fast into sterile cool fluorescent light.';
  const cont = lintContinuationPair(prev, next, {sameScene: true, continuous: true});
  assert.deepEqual(
    cont.map((w) => w.code),
    ['continuation_framing_jump', 'continuation_speed_flip', 'lighting_drift'],
  );

  const cutSameScene = lintContinuationPair(prev, next, {sameScene: true, continuous: false});
  assert.deepEqual(cutSameScene.map((w) => w.code), ['lighting_drift']);

  const cutNewScene = lintContinuationPair(prev, next, {sameScene: false, continuous: false});
  assert.deepEqual(cutNewScene, []);
});

test('describeBox surfaces continuity and FX warnings before render', () => {
  const state = {
    version: 1,
    prompt: 'Clean daylight.',
    boxes: [
      {id: 'a', frames: 39, cut: true, prompt: 'Wide shot slowly tracking through warm sunlight.'},
      {id: 'b', frames: 34, cut: false, prompt: 'Tight close-up sprinting fast with a soft vignette in cool moonlight.'},
    ],
  };
  const info = describeBox(state, 1, {images: new Set(), audios: new Set()}, 22);
  assert.ok(info.warnings.some((w) => w.includes('vignette')));
  assert.ok(info.warnings.some((w) => w.includes('framing jump')));
  assert.ok(info.warnings.some((w) => w.includes('speed flip')));
  assert.ok(info.warnings.some((w) => w.includes('warm to cool')));
});

test('setCut(false) clears stale transition join so Cut does not stay stuck without a bible', () => {
  const state = {
    version: 1,
    prompt: '',
    boxes: [
      {id: 'a', frames: 39, cut: true, prompt: 'One.'},
      {id: 'b', frames: 34, cut: true, new_scene: true, join: {kind: 'transition', note: 'Push'}, prompt: 'Two.'},
    ],
  };
  setCut(state, 1, false, 39);
  assert.equal(state.boxes[1].cut, false);
  assert.equal(state.boxes[1].new_scene, undefined);
  assert.equal(state.boxes[1].join, undefined);
  assert.equal(joinKind(state.boxes[1]), 'continue');
});

test('lintContinuationPair classifies wide environment plate (tier 0), full shot (tier 1), and medium wide shot exit framing (tier 1) cleanly', () => {
  const wideEnv = 'detailed_description:\n[Shot 1] Quiet corridor.\nShot size: Wide environment plate';
  const fullShot = 'detailed_description:\n[Shot 1] Quiet corridor.\nShot size: Full shot';
  const medWide = 'detailed_description:\n[Shot 1] Quiet corridor.\nShot size: Medium wide shot';
  const closeUp = 'detailed_description:\n[Shot 1] Quiet corridor.\nShot size: Close-up';
  const tightMacro = 'detailed_description:\n[Shot 1] Quiet corridor.\nShot size: Macro shot (detail insert)';
  assert.deepEqual(
    lintContinuationPair(wideEnv, tightMacro, {sameScene: true, continuous: true}).map((w) => w.code),
    ['continuation_framing_jump'],
  );
  assert.deepEqual(
    lintContinuationPair(wideEnv, fullShot, {sameScene: true, continuous: true}),
    [],
  );
  assert.deepEqual(
    lintContinuationPair(fullShot, tightMacro, {sameScene: true, continuous: true}),
    [],
  );
  assert.deepEqual(
    lintContinuationPair(medWide, closeUp, {sameScene: true, continuous: true}),
    [],
  );
});

test('describeBox memoization preserves identical warnings across redraws and invalidates on prompt or context edits', () => {
  const connected = {images: new Set(), audios: new Set()};
  const state = {
    version: 1,
    prompt: 'Clean daylight.',
    bible: {style: 'Crisp natural lens.'},
    boxes: [
      {id: 'a', frames: 39, cut: true, prompt: 'Wide shot slowly tracking through warm sunlight.'},
      {id: 'b', frames: 34, cut: false, prompt: 'Tight close-up sprinting fast with a soft vignette in cool moonlight.'},
    ],
  };

  const firstIndex = buildAudioIndex(state);
  const firstPass0 = describeBox(state, 0, connected, 22, firstIndex);
  const firstPass1 = describeBox(state, 1, connected, 22, firstIndex);
  assert.ok(firstIndex.allowedFxHits instanceof Map);

  // Repeated calls with a fresh renderIndex and without renderIndex must match identically.
  const secondIndex = buildAudioIndex(state);
  assert.deepEqual(describeBox(state, 0, connected, 22, secondIndex).warnings, firstPass0.warnings);
  assert.deepEqual(describeBox(state, 1, connected, 22, secondIndex).warnings, firstPass1.warnings);
  assert.deepEqual(describeBox(state, 1, connected, 22).warnings, firstPass1.warnings);

  // Allowing vignette via state.bible.style immediately clears the screen-FX warning.
  state.bible.style = 'Subtle vignette framing.';
  const afterStyleEdit = describeBox(state, 1, connected, 22, buildAudioIndex(state));
  assert.ok(!afterStyleEdit.warnings.some((w) => w.includes('(vignette)')));
  assert.ok(afterStyleEdit.warnings.some((w) => w.includes('framing jump')));

  // Removing vignette from state.bible.style and allowing it via state.prompt keeps it cleared.
  state.bible.style = 'Crisp natural lens.';
  state.prompt = 'Clean daylight with subtle vignette.';
  const afterPromptContextEdit = describeBox(state, 1, connected, 22, buildAudioIndex(state));
  assert.ok(!afterPromptContextEdit.warnings.some((w) => w.includes('(vignette)')));

  // Editing box.prompt immediately reflects new warnings and removes resolved ones.
  state.prompt = 'Clean daylight.';
  state.boxes[1].prompt = 'Wide shot slowly tracking through warm sunlight with 35mm film grain.';
  const afterBoxEdit = describeBox(state, 1, connected, 22, buildAudioIndex(state));
  assert.ok(afterBoxEdit.warnings.some((w) => w.includes('(35mm)')));
  assert.ok(afterBoxEdit.warnings.some((w) => w.includes('(grain)')));
  assert.ok(!afterBoxEdit.warnings.some((w) => w.includes('(vignette)')));
  assert.ok(!afterBoxEdit.warnings.some((w) => w.includes('framing jump')));
  assert.ok(!afterBoxEdit.warnings.some((w) => w.includes('speed flip')));
  assert.ok(!afterBoxEdit.warnings.some((w) => w.includes('warm to cool')));
});

test('lintContinuationPair lazily populates continuous and sameScene features on cached prompts', () => {
  const prev = 'integrated_multimodal_description: [Shot 1] Extreme wide shot drifting slowly in dim candlelit warm amber glow.';
  const next = 'integrated_multimodal_description: [Shot 1] Tight close-up rushing fast in bright midday cool fluorescent light.';

  // Start with both flags false, then enable one at a time, then both.
  assert.deepEqual(lintContinuationPair(prev, next, {sameScene: false, continuous: false}), []);
  assert.deepEqual(
    lintContinuationPair(prev, next, {sameScene: false, continuous: true}).map((w) => w.code),
    ['continuation_framing_jump', 'continuation_speed_flip'],
  );
  assert.deepEqual(
    lintContinuationPair(prev, next, {sameScene: true, continuous: false}).map((w) => w.axis),
    ['brightness', 'temperature'],
  );
  assert.deepEqual(
    lintContinuationPair(prev, next, {sameScene: true, continuous: true}).map((w) => w.code),
    ['continuation_framing_jump', 'continuation_speed_flip', 'lighting_drift', 'lighting_drift'],
  );
  // Repeat to verify cached results remain identical.
  assert.deepEqual(
    lintContinuationPair(prev, next, {sameScene: true, continuous: true}).map((w) => w.code),
    ['continuation_framing_jump', 'continuation_speed_flip', 'lighting_drift', 'lighting_drift'],
  );
});

test('memoized screen-FX and continuation caches handle eviction beyond 512 entries cleanly', () => {
  const firstFxPrompt = 'Shot 0 with unsolicited vignette and 35mm grain.';
  const expectedFirstFx = lintScreenFx(firstFxPrompt).map((w) => w.token);
  assert.deepEqual(expectedFirstFx, ['vignette', 'grain', '35mm']);

  const firstPrev = 'Wide shot moving slowly in warm sunlight #0.';
  const firstNext = 'Tight close-up sprinting fast in cool moonlight #0.';
  const expectedFirstCont = lintContinuationPair(firstPrev, firstNext, {sameScene: true, continuous: true}).map((w) => w.code);
  assert.deepEqual(expectedFirstCont, ['continuation_framing_jump', 'continuation_speed_flip', 'lighting_drift']);

  // Exceed the 512-entry cap for both caches.
  for (let i = 1; i <= 600; i++) {
    const fxWarnings = lintScreenFx(`Clip ${i} with soft vignette overlay.`);
    assert.deepEqual(fxWarnings.map((w) => w.token), ['vignette', 'overlay']);

    const contWarnings = lintContinuationPair(
      `Wide shot drifting slowly in warm glow #${i}.`,
      `Tight close-up rushing fast in cool light #${i}.`,
      {sameScene: true, continuous: true},
    );
    assert.deepEqual(contWarnings.map((w) => w.code), ['continuation_framing_jump', 'continuation_speed_flip', 'lighting_drift']);
  }

  // Re-checking evicted entries must recompute and match identically.
  assert.deepEqual(lintScreenFx(firstFxPrompt).map((w) => w.token), expectedFirstFx);
  assert.deepEqual(
    lintContinuationPair(firstPrev, firstNext, {sameScene: true, continuous: true}).map((w) => w.code),
    expectedFirstCont,
  );
});
