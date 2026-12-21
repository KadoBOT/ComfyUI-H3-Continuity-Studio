import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as model from '../../web/h3c_timeline_model.mjs';
import * as videoLayers from '../../web/h3c_layers.mjs';
import { splitBox, splitTiming } from '../../web/h3c_shot_split.mjs';
import { shotTiming, editPromptShot } from '../../web/h3c_prompt_shots.mjs';
import { shotFrames, buildStillPrompt } from '../../web/h3c_shot_preview.mjs';
import {
  FEATURE,
  createEmptyPromptSpec,
  compilePromptSpec,
} from '../../web/h3c_prompt_spec.mjs';

function sampleSpec(overrides = {}) {
  const base = createEmptyPromptSpec({ advanced: true });
  base.subject_definitions = [
    {
      target: '<Subject 1>',
      description: 'Nadia in a weathered navy bomber jacket',
      sources: [{ slot: 'image1', role: 'appearance' }],
    },
    {
      target: '<Subject 2>',
      description: 'Twin matte-black pursuit drones',
      sources: [{ slot: 'image2', role: 'object' }],
    },
  ];
  base.summary = 'Nadia slips away from pursuit drones down a wet alley.';
  base.retention_analysis = [
    {
      target: '<Subject 1>',
      shots: [1],
      scope: '',
      relationship: 'fully_preserved',
      detail: 'Keep jacket and face consistent.',
    },
    {
      target: '<Subject 2>',
      shots: [2, 3],
      scope: '',
      relationship: 'fully_preserved',
      detail: 'Keep twin drone silhouettes consistent.',
    },
  ];
  base.shots = [
    {
      ...base.shots[0],
      number: 1,
      start_ms: 0,
      transition: '',
      composition: { framing_id: 'comp-low-3-4', shot_size: 'Medium wide shot', framing: 'Low three-quarter framing' },
      subject_state: { ...base.shots[0].subject_state, summary: '<Subject 1> crouched behind damp metal dumpster' },
      action_chain: {
        ...base.shots[0].action_chain,
        initial_state: '<Subject 1> holds motionless',
        trigger: 'A red beam clips the rim',
        primary_action: '<Subject 1> lunges across wet asphalt',
        displacement: 'Drives three quick paces down-alley',
        contact_or_reaction: 'Boots slap through a puddle',
        final_state: '<Subject 1> clears the dumpster edge',
      },
      camera_chain: {
        ...base.shots[0].camera_chain,
        movement_id: 'move-side-track',
        variant_id: 'side-track',
        position: 'Low near the asphalt',
        movement: 'Side Tracking',
        direction: 'tracking left to right',
        speed: 'fast',
        amplitude: 'large',
        subject_followed: '<Subject 1>',
      },
      dialogue: [
        {
          speakers: ['S1'],
          identity: '<Subject 1>',
          language: 'English',
          text: 'Move now!',
          delivery: 'urgent whispered',
          voiceover: false,
          singing: false,
          from_previous: false,
          to_next: false,
          cutoff: false,
        },
      ],
      scene_sound: 'Sharp boot splashes.',
    },
    {
      ...createEmptyPromptSpec().shots[0],
      number: 2,
      start_ms: 2500,
      transition: 'cut',
      composition: { framing_id: 'size-ms', shot_size: 'Medium shot', framing: 'Eye-level alley framing' },
      subject_state: { ...createEmptyPromptSpec().shots[0].subject_state, summary: '<Subject 2> sweeps overhead' },
      action_chain: {
        ...createEmptyPromptSpec().shots[0].action_chain,
        primary_action: '<Subject 2> banks tightly between brick walls',
        final_state: '<Subject 2> hovers over the archway',
      },
      camera_chain: {
        ...createEmptyPromptSpec().shots[0].camera_chain,
        movement_id: 'move-static',
        variant_id: 'static',
        movement: 'Static Shot',
        subject_followed: '<Subject 2>',
      },
      dialogue: [
        {
          speakers: ['S2'],
          identity: '<Subject 2>',
          language: 'English',
          text: 'Target lost.',
          delivery: 'metallic radio',
          voiceover: false,
          singing: false,
          from_previous: false,
          to_next: false,
          cutoff: false,
        },
      ],
      scene_sound: 'Twin rotor whine.',
    },
    {
      ...createEmptyPromptSpec().shots[0],
      number: 3,
      start_ms: 4000,
      transition: 'continue',
      action_chain: {
        ...createEmptyPromptSpec().shots[0].action_chain,
        primary_action: '<Subject 2> accelerates past the archway into the fog',
      },
      scene_sound: 'Fading drone hum.',
    },
  ];
  base.overall_soundscape = 'Rain on brick and distant sirens.';
  return { ...base, ...overrides };
}

test('parseState and serialize round-trip box and layer prompt_spec and manage structured-prompts-1', () => {
  const spec = sampleSpec();
  const layerSpec = createEmptyPromptSpec({ advanced: false });
  layerSpec.shots[0].action_chain.primary_action = 'Rain falls on empty concrete.';

  const raw = JSON.stringify({
    requires: [FEATURE, videoLayers.FEATURE],
    boxes: [
      {
        id: 'box1',
        frames: 192,
        exact: true,
        seed: 7,
        prompt: 'STALE HAND EDITED PROMPT THAT MUST BE OVERWRITTEN',
        prompt_spec: spec,
        layers: [
          {
            id: 'box1b',
            seed: 9,
            prompt: 'STALE LAYER PROMPT',
            prompt_spec: layerSpec,
            first: '',
            last: '',
            previews: [],
            memory: 'off',
            memories: [],
            dialogue: 'cues',
          },
        ],
        switch: { cuts: [{ at: 96, to: 'box1b' }], fade: 6, sound: 'screen' },
      },
    ],
  });

  const state = model.parseState(raw);
  assert.equal(model.STRUCTURED_PROMPTS_FEATURE, FEATURE);
  assert.ok(model.OWN_FEATURES.includes(FEATURE));
  assert.ok(videoLayers.LAYER_FIELDS.includes('prompt_spec'));
  assert.equal(state.boxes[0].prompt, compilePromptSpec(spec));
  assert.equal(state.boxes[0].layers[0].prompt, compilePromptSpec(layerSpec));
  assert.ok(model.requiredFeatures(state).includes(FEATURE));

  const view = videoLayers.layerView(state, 0, 'box1b');
  assert.deepEqual(view.boxes[0].prompt_spec, state.boxes[0].layers[0].prompt_spec);

  const addedId = videoLayers.addVideo(state, 0);
  const added = state.boxes[0].layers.find((l) => l.id === addedId);
  assert.deepEqual(added.prompt_spec, state.boxes[0].prompt_spec);

  const roundTripped = model.parseState(model.serialize(state));
  assert.deepEqual(roundTripped.boxes[0].prompt_spec, state.boxes[0].prompt_spec);
  assert.equal(roundTripped.boxes[0].prompt, compilePromptSpec(spec));
  assert.ok(roundTripped.requires.includes(FEATURE));

  // Removing all prompt_specs prunes structured-prompts-1 from requires
  delete roundTripped.boxes[0].prompt_spec;
  for (const l of roundTripped.boxes[0].layers) delete l.prompt_spec;
  const serializedNoSpec = JSON.parse(model.serialize(roundTripped));
  assert.ok(!(serializedNoSpec.requires ?? []).includes(FEATURE));
});

test('test_assemble_prompt_handles_alignment_and_summary_only_structured_prompt', () => {
  // 1. Base-mode with unheadered alignment preamble
  const alignSpec = createEmptyPromptSpec({ advanced: false });
  alignSpec.alignment = ['How the reference pictures align with the target video — @image1 (from [Shot 1]) aligns with the 0.00-second mark.'];
  alignSpec.shots[0].action_chain.primary_action = 'A lamp flickers in the hallway.';

  const stateAlign = model.parseState(JSON.stringify({
    prompt: 'Rainy nocturnal atmosphere.',
    requires: [FEATURE],
    boxes: [{ id: 'a', frames: 96, exact: true, seed: 1, prompt: '', prompt_spec: alignSpec }],
  }));
  const outAlign = model.assemblePrompt(stateAlign, 0);
  assert.ok(outAlign.startsWith('How the reference pictures align'));
  assert.ok(outAlign.includes('[Shot 1] Rainy nocturnal atmosphere. A lamp flickers in the hallway.'));

  // 2. Summary-only full_ref structured clip (no subject_definitions)
  const summarySpec = createEmptyPromptSpec({ advanced: false });
  summarySpec.summary = 'Quiet confrontation in a diner.';
  summarySpec.shots[0].action_chain.primary_action = 'Two hands slide a folded map across the table.';
  const stateSum = model.parseState(JSON.stringify({
    prompt: 'Film noir shadows.',
    requires: [FEATURE],
    boxes: [{ id: 'a', frames: 96, exact: true, seed: 1, prompt: '', prompt_spec: summarySpec }],
  }));
  const outSum = model.assemblePrompt(stateSum, 0);
  assert.ok(outSum.startsWith('summary:\nQuiet confrontation in a diner.'));
  assert.ok(outSum.includes('[Shot 1] Film noir shadows. Two hands slide a folded map across the table.'));

  // 3. detailed_description-only structured clip (mode: 'full_ref', no subject_definitions/summary)
  const detailOnly = createEmptyPromptSpec({ advanced: false });
  detailOnly.mode = 'full_ref';
  detailOnly.shots[0].action_chain.primary_action = 'The train pulls into the station.';
  const stateDet = model.parseState(JSON.stringify({
    prompt: 'Crisp winter daylight.',
    requires: [FEATURE],
    boxes: [{ id: 'a', frames: 96, exact: true, seed: 1, prompt: '', prompt_spec: detailOnly }],
  }));
  const outDet = model.assemblePrompt(stateDet, 0);
  assert.ok(outDet.startsWith('detailed_description:\n[Shot 1] Crisp winter daylight. The train pulls into the station.'));

  // 4. Continuing clip (cut: false) applies live carryMs without mutating clip-local start_ms
  const twoShot = createEmptyPromptSpec({ advanced: false });
  twoShot.shots[0].action_chain.primary_action = 'She opens the door.';
  twoShot.shots.push({
    ...createEmptyPromptSpec().shots[0],
    number: 2,
    start_ms: 2500,
    transition: 'cut',
    action_chain: { ...createEmptyPromptSpec().shots[0].action_chain, primary_action: 'Sunlight floods the corridor.' },
  });
  const stateCont = model.parseState(JSON.stringify({
    prompt: '',
    requires: [FEATURE],
    boxes: [
      { id: 'b1', frames: 96, exact: true, seed: 1, cut: true, prompt: 'Opening clip.' },
      { id: 'b2', frames: 96, exact: true, seed: 2, cut: false, prompt: '', prompt_spec: twoShot },
    ],
  }));
  const assembled = model.assemblePrompt(stateCont, 1, null, null, 12);
  assert.match(assembled, /\[Shot 2\] At 00:03\.000, the camera cuts to a new shot\./);
  assert.equal(stateCont.boxes[1].prompt_spec.shots[1].start_ms, 2500);
});

test('test_shot_split_natively_splits_prompt_spec_and_shifts_start_ms', () => {
  const spec = sampleSpec();
  const state = model.parseState(JSON.stringify({
    requires: [FEATURE],
    boxes: [{ id: 'box1', frames: 144, exact: true, seed: 1, cut: true, prompt: '', prompt_spec: spec }],
  }));

  const timing = splitTiming(state, 0, 2, 0);
  assert.equal(timing.at, 1);
  assert.equal(timing.ms, 2500);

  splitBox(state, 0, 2, 0);
  assert.equal(state.boxes.length, 2);
  const [left, right] = state.boxes;

  assert.ok(left.prompt_spec, 'Left half must keep structured prompt_spec');
  assert.ok(right.prompt_spec, 'Right half must keep structured prompt_spec');
  assert.equal(left.prompt_spec.shots.length, 1);
  assert.equal(right.prompt_spec.shots.length, 2);

  // Right-half timestamps shifted by -2500ms; Shot 1 starts at 0 with no transition
  assert.equal(right.prompt_spec.shots[0].number, 1);
  assert.equal(right.prompt_spec.shots[0].start_ms, 0);
  assert.equal(right.prompt_spec.shots[0].transition, '');
  assert.equal(right.prompt_spec.shots[1].number, 2);
  assert.equal(right.prompt_spec.shots[1].start_ms, 1500);
  assert.equal(right.prompt_spec.shots[1].transition, 'continue');

  // Unused subjects/retention pruned and renumbered cleanly on each half
  assert.deepEqual(left.prompt_spec.subject_definitions.map((d) => d.target), ['<Subject 1>']);
  assert.match(left.prompt_spec.subject_definitions[0].description, /Nadia/);
  assert.deepEqual(right.prompt_spec.subject_definitions.map((d) => d.target), ['<Subject 1>']);
  assert.match(right.prompt_spec.subject_definitions[0].description, /drones/);
  assert.match(right.prompt_spec.shots[0].action_chain.primary_action, /<Subject 1>/);
  assert.doesNotMatch(right.prompt_spec.shots[0].action_chain.primary_action, /<Subject 2>/);
  assert.deepEqual(right.prompt_spec.shots[0].dialogue[0].speakers, ['S1']);
  assert.equal(right.prompt_spec.shots[0].dialogue[0].identity, '<Subject 1>');
  assert.deepEqual(right.prompt_spec.retention_analysis[0].shots, [1, 2]);

  // Both halves compile cleanly and survive parseState(serialize(state))
  assert.equal(left.prompt, compilePromptSpec(left.prompt_spec));
  assert.equal(right.prompt, compilePromptSpec(right.prompt_spec));
  const reloaded = model.parseState(model.serialize(state));
  assert.equal(reloaded.boxes[0].prompt, left.prompt);
  assert.equal(reloaded.boxes[1].prompt, right.prompt);
});

test('test_apply_image_description_updates_prompt_spec_subject_definitions', () => {
  const spec = sampleSpec();
  const state = model.parseState(JSON.stringify({
    requires: [FEATURE],
    boxes: [{ id: 'box1', frames: 120, exact: true, seed: 1, prompt: '', prompt_spec: spec }],
  }));

  model.applyImageDescription(state, 'image1', { text: 'Nadia wearing a rain-soaked canvas trench coat.' });
  assert.equal(state.boxes[0].prompt_spec.subject_definitions[0].description, 'Nadia wearing a rain-soaked canvas trench coat');
  assert.match(state.boxes[0].prompt, /<Subject 1> is Nadia wearing a rain-soaked canvas trench coat; appearance reference: @image1/);

  // Survives authoritative recompile on reload
  const reloaded = model.parseState(model.serialize(state));
  assert.match(reloaded.boxes[0].prompt, /rain-soaked canvas trench coat/);
});

test('test_promote_patch_detaches_prompt_spec', () => {
  // 1. Full-cover patch promotion detaches prompt_spec and prunes structured-prompts-1
  const fullSpec = sampleSpec();
  const fullState = model.parseState(JSON.stringify({
    requires: [FEATURE, model.CLIP_EDITS_FEATURE],
    boxes: [
      {
        id: 'box1',
        frames: 96,
        exact: true,
        seed: 1,
        prompt: '',
        prompt_spec: fullSpec,
        patches: [{ id: 'p1', in_frame: 0, out_frame: 96, prompt: 'Direct raw patch prose.', seed: 55 }],
      },
    ],
  }));
  model.promotePatchToClip(fullState, 0, 'p1', 'BASE_T1', 'PATCH_T1');
  assert.equal(fullState.boxes[0].prompt_spec, undefined);
  assert.equal(fullState.boxes[0].prompt, 'Direct raw patch prose.');
  assert.ok(!model.requiredFeatures(fullState).includes(FEATURE));

  // 2. Interior split patch promotion detaches ONLY promoted middle clip, preserving before/after prompt_spec
  const splitSpec = sampleSpec();
  const splitState = model.parseState(JSON.stringify({
    requires: [FEATURE, model.CLIP_EDITS_FEATURE],
    boxes: [
      {
        id: 'box1',
        frames: 96,
        exact: true,
        seed: 1,
        prompt: '',
        prompt_spec: splitSpec,
        patches: [{ id: 'p1', in_frame: 24, out_frame: 72, prompt: 'Middle raw patch prose.', seed: 77 }],
      },
    ],
  }));
  const res = model.promotePatchToClip(splitState, 0, 'p1', 'BASE_T1', 'PATCH_T1');
  assert.equal(res.indices.length, 3);
  assert.ok(splitState.boxes[0].prompt_spec, 'Before half keeps prompt_spec');
  assert.equal(splitState.boxes[1].prompt_spec, undefined, 'Promoted middle patch detaches prompt_spec');
  assert.equal(splitState.boxes[1].prompt, 'Middle raw patch prose.');
  assert.ok(splitState.boxes[2].prompt_spec, 'After half keeps prompt_spec');
});

test('shotTiming and editPromptShot operate natively on structured prompt_spec', () => {
  const spec = sampleSpec();
  const state = model.parseState(JSON.stringify({
    requires: [FEATURE],
    boxes: [
      { id: 'b1', frames: 96, exact: true, seed: 1, cut: true, prompt: 'Intro.' },
      { id: 'b2', frames: 144, exact: true, seed: 2, cut: false, prompt: '', prompt_spec: spec },
    ],
  }));

  // Continuing clip with context = 12 (carry = 500ms) reports clip-local seconds = 2.5 and nativeMs = 3000
  const timing = shotTiming(state, 1, 12);
  assert.equal(timing.carry, 12);
  assert.equal(timing.shots.length, 3);
  assert.equal(timing.shots[1].seconds, 2.5);
  assert.equal(timing.shots[1].nativeMs, 3000);
  assert.equal(timing.shots[1].cut, true);
  assert.equal(timing.shots[2].cut, false);

  // set-start mutates clip-local start_ms without baking carry
  const moved = editPromptShot(state, 1, { kind: 'set-start', shot: 2, seconds: 2.0 }, 12);
  assert.equal(moved.boxes[1].prompt_spec.shots[1].start_ms, 2000);
  assert.equal(moved.boxes[1].prompt, compilePromptSpec(moved.boxes[1].prompt_spec));

  // set-cut toggles transition cleanly
  const cutChanged = editPromptShot(moved, 1, { kind: 'set-cut', shot: 2, cut: false }, 12);
  assert.equal(cutChanged.boxes[1].prompt_spec.shots[1].transition, 'continue');

  // append adds a structured shot with clip-local start_ms
  const appended = editPromptShot(cutChanged, 1, { kind: 'append', seconds: 5.0, cut: true, text: 'Door slams.' }, 12);
  assert.equal(appended.boxes[1].prompt_spec.shots.length, 4);
  assert.equal(appended.boxes[1].prompt_spec.shots[3].start_ms, 5000);
  assert.equal(appended.boxes[1].prompt_spec.shots[3].action_chain.primary_action, 'Door slams.');

  // remove deletes Shot 2 and renumbers Shot 3 -> Shot 2 plus retention_analysis shots[]
  const removed = editPromptShot(appended, 1, { kind: 'remove', shot: 2 }, 12);
  assert.equal(removed.boxes[1].prompt_spec.shots.length, 3);
  assert.equal(removed.boxes[1].prompt_spec.shots[1].number, 2);
  assert.equal(removed.boxes[1].prompt_spec.shots[1].start_ms, 4000);
  assert.deepEqual(removed.boxes[1].prompt_spec.retention_analysis[1].shots, [2]);
});

test('Review #2: shotFrames uses live carryMs on continuing structured clips and buildStillPrompt isolates visual prompt', () => {
  const spec = sampleSpec();
  const state = model.parseState(JSON.stringify({
    requires: [FEATURE],
    boxes: [
      { id: 'b1', frames: 96, exact: true, seed: 1, cut: true, prompt: 'Opening clip.' },
      { id: 'b2', frames: 144, exact: true, seed: 2, cut: false, prompt: '', prompt_spec: spec },
    ],
  }));

  // Continuing clip with context = 39 (carry = 39 frames, 1625ms):
  // Shot 2 start_ms = 2500ms -> 60 clip-local frames -> generated = 99 -> frame = 99 - (39 - 1) = 61 (NOT shifted down by 38 to 22!)
  const frames = shotFrames(state, 1, 39);
  assert.equal(frames.length, 3);
  assert.deepEqual(frames[0], { shot: 1, frame: 0 });
  assert.deepEqual(frames[1], { shot: 2, frame: 61 });
  assert.deepEqual(frames[2], { shot: 3, frame: 97 });

  // buildStillPrompt (legacyStillPrompt path) isolates Shot 2 visual prompt without leaking Shot 1 dialogue or soundscape/music
  const stillShot2 = buildStillPrompt(state, 1, { kind: 'shot', shot: 2 });
  assert.match(stillShot2, /banks tightly between brick walls/i);
  assert.doesNotMatch(stillShot2, /<d>/);
  assert.doesNotMatch(stillShot2, /overall_soundscape:|non_diegetic_music:/);
  assert.doesNotMatch(stillShot2, /Move now!/);
});
