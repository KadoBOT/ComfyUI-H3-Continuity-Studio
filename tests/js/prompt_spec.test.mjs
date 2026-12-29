import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';

import CAMERA_CATALOG from '../../web/h3c_camera_catalog.mjs';
import {
  FEATURE,
  CAMERA_VERB_MAP,
  CAMERA_PARTICIPLE_MAP,
  FEEL_MOVEMENTS,
  MOVEMENT_AXES,
  STATIC_MOVEMENTS,
  LOW_FRAMING_IDS,
  HIGH_FRAMING_IDS,
  SPEED_ENUM,
  AMPLITUDE_ENUM,
  canCombineMovements,
  createEmptyPromptSpec,
  normalizePromptSpec,
  validatePromptSpec,
  compilePromptSpec,
  rawToPromptSpec,
  formatPromptSpecPath,
  lintPromptSpec,
  patchPromptSpec,
} from '../../web/h3c_prompt_spec.mjs';

const GOLDEN = JSON.parse(
  fs.readFileSync(new URL('../fixtures/prompt_spec_golden.json', import.meta.url), 'utf8'),
);
const COMPILE_BY_ID = Object.fromEntries(GOLDEN.compile_cases.map((c) => [c.id, c]));

test('golden compile parity matches byte-for-byte with zero Key: Value leakage', () => {
  for (const item of GOLDEN.compile_cases) {
    const spec = structuredClone(item.spec_ref ? COMPILE_BY_ID[item.spec_ref].spec : item.spec);
    const compiled = compilePromptSpec(spec, { carryMs: item.carry_ms ?? 0 });
    assert.equal(compiled, item.expected, `compile mismatch for ${item.id}`);
    for (const line of compiled.split('\n')) {
      if (line.startsWith('[Shot ')) {
        for (const forbidden of ['Composition:', 'Initial state:', 'Camera movement:', 'Lighting:', 'End state:', 'Dialogue:', 'Scene sound:']) {
          assert.equal(line.includes(forbidden), false, `cue label ${forbidden} leaked in ${item.id}`);
        }
      }
    }
  }
});

test('golden rawToPromptSpec parity matches expected checks and compiles deterministically', () => {
  for (const item of GOLDEN.raw_convert_cases) {
    const result = rawToPromptSpec(item.raw_text, { carryMs: item.carry_ms ?? 0 });
    const spec = result.prompt_spec;
    const checks = item.expected_checks;
    assert.equal(spec.version, 1, item.id);
    if ('advanced' in checks) assert.equal(spec.advanced, checks.advanced, item.id);
    if ('mode' in checks) assert.equal(spec.mode, checks.mode, item.id);
    if ('alignment_len' in checks) assert.equal(spec.alignment.length, checks.alignment_len, item.id);
    if ('sources' in checks) assert.deepEqual(spec.subject_definitions[0].sources, checks.sources, item.id);
    if ('shot_count' in checks) assert.equal(spec.shots.length, checks.shot_count, item.id);
    if ('shot1_action' in checks) {
      for (const [k, v] of Object.entries(checks.shot1_action)) {
        assert.deepEqual(spec.shots[0].action_chain[k], v, `${item.id}.action.${k}`);
      }
    }
    if ('shot1_camera' in checks) {
      for (const [k, v] of Object.entries(checks.shot1_camera)) {
        assert.equal(spec.shots[0].camera_chain[k], v, `${item.id}.camera.${k}`);
      }
    }
    if ('shot1_effect_count' in checks) assert.equal(spec.shots[0].environment_feedback.effects.length, checks.shot1_effect_count, item.id);
    if ('shot1_dialogue_text' in checks) assert.equal(spec.shots[0].dialogue[0].text, checks.shot1_dialogue_text, item.id);
    if ('shot1_primary_action' in checks) assert.equal(spec.shots[0].action_chain.primary_action, checks.shot1_primary_action, item.id);
    if ('shot2_start_ms' in checks) assert.equal(spec.shots[1].start_ms, checks.shot2_start_ms, item.id);
    if ('shot2_transition' in checks) assert.equal(spec.shots[1].transition, checks.shot2_transition, item.id);
    if ('dropped_narratives' in checks) assert.deepEqual(result.dropped_narratives, checks.dropped_narratives, item.id);
    if ('unparsed_prose_shots' in checks) assert.deepEqual(result.unparsed_prose_shots, checks.unparsed_prose_shots, item.id);
    assert.equal(result.compiled_prompt, compilePromptSpec(spec), item.id);
  }
});

test('golden lintPromptSpec parity reports expected warning codes and paths', () => {
  for (const item of GOLDEN.lint_cases) {
    const warnings = lintPromptSpec(item.spec);
    const codes = warnings.map((w) => w.code);
    const paths = warnings.map((w) => w.path);
    for (const code of item.expected_codes) {
      assert.ok(codes.includes(code), `missing code ${code} for ${item.id}`);
    }
    for (const path of item.expected_paths) {
      assert.ok(paths.includes(path), `missing path ${path} for ${item.id}`);
    }
  }
});

test('test_continuing_clip_carry_ms_shifts_shot_clock_without_mutating_spec', () => {
  const spec = structuredClone(COMPILE_BY_ID.base_two_shot_carry_0.spec);
  const out = compilePromptSpec(spec, { carryMs: 500 });
  assert.ok(out.includes('[Shot 2] At 00:03.000,'));
  assert.ok(out.includes('[Shot 3] At 00:04.700,'));
  assert.equal(spec.shots[1].start_ms, 2500);
  assert.equal(spec.shots[2].start_ms, 4200);
});

test('test_alignment_preamble_unheadered_and_preserves_base_mode', () => {
  const spec = structuredClone(COMPILE_BY_ID.base_flf2va_alignment.spec);
  const out = compilePromptSpec(spec);
  assert.ok(out.startsWith('How the reference pictures align'));
  assert.equal(out.includes('alignment:'), false);
  assert.ok(out.includes('\n\nintegrated_multimodal_description:\n'));
  assert.equal(out.includes('detailed_description:'), false);
});

test('test_advanced_toggle_off_compiles_concise_without_mutating_stored_fields', () => {
  const spec = structuredClone(COMPILE_BY_ID.nadia_ref2va_advanced.spec);
  const originalTrigger = spec.shots[0].action_chain.trigger;
  spec.advanced = false;
  const concise = compilePromptSpec(spec);
  assert.equal(concise.includes(originalTrigger), false);
  assert.equal(spec.shots[0].action_chain.trigger, originalTrigger);
  spec.advanced = true;
  assert.equal(compilePromptSpec(spec), COMPILE_BY_ID.nadia_ref2va_advanced.expected);
});

test('all 53 camera catalog movements are covered cleanly by CAMERA_VERB_MAP and CAMERA_PARTICIPLE_MAP', () => {
  const moves = [];
  for (const move of CAMERA_CATALOG.movements) {
    for (const variant of move.variants) {
      const val = variant.cues.camera_movement;
      if (val && !moves.includes(val)) moves.push(val);
    }
  }
  assert.equal(moves.length, 53);
  assert.equal(Object.keys(CAMERA_VERB_MAP).length, 54);
  assert.equal(Object.keys(CAMERA_PARTICIPLE_MAP).length, 54);
  assert.deepEqual(Object.keys(CAMERA_VERB_MAP).sort(), Object.keys(CAMERA_PARTICIPLE_MAP).sort());
  assert.ok(FEEL_MOVEMENTS.has('shake slightly'));
  for (const move of moves) {
    assert.ok(Object.hasOwn(GOLDEN.catalog_movement_cases, move), `missing golden case for ${move}`);
    const spec = createEmptyPromptSpec();
    spec.shots[0].camera_chain.movement = move;
    const compiled = compilePromptSpec(spec);
    assert.ok(compiled.includes(GOLDEN.catalog_movement_cases[move]), `movement mismatch for ${move}: ${compiled}`);
  }
});

test('MOVEMENT_AXES matches CAMERA_CATALOG 1-to-1 and enforces single-move freeze vs compound rules', () => {
  const expected = Object.fromEntries(CAMERA_CATALOG.movements.map((m) => [m.id, m.axes]));
  assert.equal(Object.keys(expected).length, 30);
  assert.deepEqual(MOVEMENT_AXES, expected);
  assert.deepEqual(canCombineMovements('move-orbit-360', 'move-side-track'), {
    ok: false,
    reason: 'Both moves slide or orbit laterally',
    axis: 'x_lateral',
  });
  assert.deepEqual(canCombineMovements('move-orbit-360', 'move-crane'), {
    ok: true,
    reason: '',
    axis: '',
  });
  assert.deepEqual(canCombineMovements('move-static', 'move-pan'), {
    ok: false,
    reason: 'Static lock cannot combine with motion',
    axis: 'lock',
  });

  // Single-move direction freeze
  const single = createEmptyPromptSpec();
  single.shots[0].camera_chain.movement = 'FPV Flythrough';
  single.shots[0].camera_chain.direction = 'Fast banking agile flight weaving through obstacles toward the subject';
  assert.ok(compilePromptSpec(single).includes('The camera weaves in an FPV flythrough, Fast banking agile flight'));

  // Feel-as-Primary canonicalization
  assert.equal(
    compilePromptSpec(structuredClone(COMPILE_BY_ID.compound_gritty_chase_feel_primary.spec)),
    compilePromptSpec(structuredClone(COMPILE_BY_ID.compound_gritty_chase_feel.spec)),
  );

  // Moving + Static suppresses "while adding static shot"
  const movStatic = createEmptyPromptSpec();
  movStatic.shots[0].camera_chain.movement = 'Push In';
  movStatic.shots[0].camera_chain.secondary_movement = 'Static Shot';
  const outStatic = compilePromptSpec(movStatic);
  assert.ok(outStatic.includes('The camera pushes in.'));
  assert.equal(outStatic.toLowerCase().includes('static shot'), false);

  // Orphan secondary_direction ignored cleanly
  const orphan = createEmptyPromptSpec();
  orphan.shots[0].camera_chain.movement = 'Push In';
  orphan.shots[0].camera_chain.secondary_direction = 'Drifting left';
  assert.ok(compilePromptSpec(orphan).includes('The camera pushes in.'));
  assert.equal(compilePromptSpec(orphan).includes('while adding'), false);
});

test('exports, validation, normalization, and patchPromptSpec contracts', () => {
  assert.equal(FEATURE, 'structured-prompts-1');
  assert.ok(STATIC_MOVEMENTS.has('static shot'));
  assert.ok(LOW_FRAMING_IDS.has('lens-fisheye-low-8'));
  assert.ok(HIGH_FRAMING_IDS.has('height-over-head'));
  assert.deepEqual([...SPEED_ENUM], ['', 'slow', 'normal', 'fast']);
  assert.deepEqual([...AMPLITUDE_ENUM], ['', 'small', 'normal', 'large']);
  assert.equal(CAMERA_VERB_MAP['side tracking'], 'tracks sideways');

  assert.throws(() => validatePromptSpec({ version: 2, shots: [{ number: 1 }] }));
  assert.throws(() => validatePromptSpec({ version: 1, shots: [] }));
  assert.throws(() => validatePromptSpec({ version: 1, shots: [{ number: 1, camera_chain: { speed: 'warp' } }] }));
  assert.throws(() => validatePromptSpec({ version: 1, bogus: 1, shots: [{ number: 1 }] }));

  const normalized = normalizePromptSpec({
    version: 1,
    shots: [{ number: 1, camera_chain: { speed: 'Fast', amplitude: 'Large', movement_id: 'custom-rig' } }],
  });
  assert.equal(normalized.shots[0].camera_chain.speed, 'fast');
  assert.equal(normalized.shots[0].camera_chain.amplitude, 'large');
  assert.equal(normalized.shots[0].camera_chain.movement_id, 'custom-rig');

  const base = structuredClone(COMPILE_BY_ID.nadia_ref2va_advanced.spec);
  const patched = patchPromptSpec(base, {
    shots: [{ number: 1, camera_chain: { speed: 'Slow', movement: 'Crane Up' } }],
  });
  assert.equal(patched.shots[0].camera_chain.speed, 'slow');
  assert.equal(patched.shots[0].camera_chain.movement, 'Crane Up');
  assert.equal(patched.shots[0].camera_chain.subject_followed, '<Subject 1>');
});

test('non_camera_field_camera_leak detects all non-camera fields, skips summary/camera/dialogue, avoids false positives, and caps 1 per path', () => {
  const leaky = createEmptyPromptSpec({ advanced: true });
  leaky.style = 'Low-angle wide shot cinematography with 35mm lens and bokeh';
  leaky.summary = 'A low-angle dolly zoom follows <Subject 1>.';
  leaky.subject_definitions = [
    { target: '<Subject 1>', description: 'Nadia in a tight close-up with shallow focus', sources: [{ slot: 'image1', role: 'appearance' }] },
  ];
  leaky.retention_analysis = [
    { target: '<Subject 1>', shots: [1], scope: '', relationship: 'fully_preserved', detail: 'maintain rack focus and background blur' },
  ];
  leaky.overall_soundscape = 'Rain hisses as the camera glides past wet steel.';
  leaky.non_diegetic_music = 'Drums hit on the crash zoom.';
  const s0 = leaky.shots[0];
  s0.style = "Bird's-eye aesthetic with fisheye lens curves";
  s0.composition = { framing_id: 'size-cu', shot_size: 'Close-up', framing: 'Low-angle close-up with 85mm lens' };
  s0.camera_chain = {
    ...s0.camera_chain,
    movement_id: 'move-push-pull',
    movement: 'Push In',
    position: 'Eye-level camera vantage',
    focus: 'Rack focus to her eyes',
    depth_of_field: 'Shallow depth of field with bokeh',
  };
  s0.subject_state.summary = '<Subject 1> waits in an over-the-shoulder angle';
  s0.subject_state.gaze = 'Stares past the telephoto lens';
  s0.action_chain.primary_action = '<Subject 1> dashes forward as the camera dollies in';
  s0.action_chain.additional_actions = ['She ducks under a slow tilt down'];
  s0.environment_feedback.physical_response = 'Mist swirls in the defocused background';
  s0.environment_feedback.effects = [{ trigger: 'Sparks fly', effect: 'foreground blur', motion: 's-curve glide', response: 'out-of-focus halos' }];
  s0.lighting.atmosphere = 'Haze turns streetlights into creamy bokeh';
  s0.continuity.continuity = 'Keep the 360° orbit momentum';
  s0.scene_sound = 'Footsteps echo under an aerial flyover.';
  s0.dialogue = [{ speakers: ['S1'], identity: '<Subject 1>', language: 'English', text: 'Grab the 85mm lens for a close-up low-angle POV dolly zoom with bokeh!', delivery: 'urgent' }];

  const warnings = lintPromptSpec(leaky);
  const leaks = warnings.filter((w) => w.code === 'non_camera_field_camera_leak');
  assert.equal(warnings.filter((w) => w.code === 'summary_camera_leak').length, 1);

  const leakPaths = leaks.map((w) => w.path);
  assert.deepEqual(leakPaths, [
    'style',
    'subject_definitions[0].description',
    'retention_analysis[0].detail',
    'overall_soundscape',
    'non_diegetic_music',
    'shots[0].style',
    'shots[0].subject_state.summary',
    'shots[0].subject_state.gaze',
    'shots[0].action_chain.primary_action',
    'shots[0].action_chain.additional_actions[0]',
    'shots[0].environment_feedback.physical_response',
    'shots[0].environment_feedback.effects[0].effect',
    'shots[0].environment_feedback.effects[0].motion',
    'shots[0].environment_feedback.effects[0].response',
    'shots[0].lighting.atmosphere',
    'shots[0].continuity.continuity',
    'shots[0].scene_sound',
  ]);
  assert.equal(leakPaths.includes('summary'), false);
  for (const w of leaks) {
    assert.equal(w.severity, 'warning');
    assert.ok(w.match);
    assert.ok(w.message.includes(`'${w.match}'`));
    assert.equal(w.shot, w.path.startsWith('shots[0].') ? 1 : null);
  }

  // Zero false positives on normal scene prose
  const clean = createEmptyPromptSpec({ advanced: true });
  clean.style = 'Naturalistic twilight with soft warm glow';
  clean.subject_definitions = [
    { target: '<Subject 1>', description: 'A watchmaker below a security camera on the wall', sources: [{ slot: 'image1', role: 'appearance' }] },
  ];
  clean.non_diegetic_music = 'Low cello drone building slowly.';
  clean.shots[0].subject_state.summary = '<Subject 1> focuses her gaze on the brass mechanism';
  clean.shots[0].subject_state.posture = 'She tilts her head down over the desk';
  clean.shots[0].action_chain.initial_state = 'A small planet orbits the brass sun';
  clean.shots[0].action_chain.primary_action = 'She pulls out a key from her pocket';
  clean.shots[0].lighting.lighting = 'Soft warm glow from a shaded lamp';
  assert.deepEqual(
    lintPromptSpec(clean).filter((w) => w.code === 'non_camera_field_camera_leak'),
    [],
  );
});

test('formatPromptSpecPath maps schema paths to plain UI labels and lintPromptSpec messages omit jargon and dot-paths', () => {
  const spec = createEmptyPromptSpec({ advanced: true });
  spec.subject_definitions = [{ target: '<Subject 1>', description: 'Mara in a wool coat', sources: [] }];
  spec.retention_analysis = [{ target: '<Subject 1>', shots: [1], scope: '', relationship: 'fully_preserved', detail: 'Keep coat' }];

  assert.equal(formatPromptSpecPath('style', spec), 'Clip style');
  assert.equal(formatPromptSpecPath('summary', spec), 'Summary');
  assert.equal(formatPromptSpecPath('overall_soundscape', spec), 'Soundscape');
  assert.equal(formatPromptSpecPath('non_diegetic_music', spec), 'Background music');
  assert.equal(formatPromptSpecPath('subject_definitions[0].description', spec), 'Subjects & references · <Subject 1> description');
  assert.equal(formatPromptSpecPath('retention_analysis[0].detail', spec), 'Reference retention · <Subject 1> details');
  assert.equal(formatPromptSpecPath('shots[0].action_chain.primary_action', spec), 'Shot 1 · Main Action');
  assert.equal(formatPromptSpecPath('shots[0].action_chain.additional_actions[0]', spec), 'Shot 1 · Action 2');
  assert.equal(formatPromptSpecPath('shots[0].lighting.atmosphere', spec), 'Shot 1 · Atmosphere');
  assert.equal(formatPromptSpecPath('shots[0].environment_feedback.effects[0].motion', spec), 'Shot 1 · Effect 1 motion');
  assert.equal(formatPromptSpecPath('shots[0].dialogue[0].text', spec), 'Shot 1 · Dialogue 1 words');

  spec.shots[0].action_chain.primary_action = '<Subject 2> steps forward in 35mm film grain as the camera dollies in';
  const warnings = lintPromptSpec(spec);
  const fx = warnings.find((w) => w.code === 'unsolicited_screen_fx');
  const unbound = warnings.find((w) => w.code === 'unbound_subject_ref');
  const leak = warnings.find((w) => w.code === 'non_camera_field_camera_leak');
  assert.ok(fx && unbound && leak);
  for (const w of [fx, unbound, leak]) {
    assert.equal(w.shot, 1);
    assert.equal(w.path, 'shots[0].action_chain.primary_action');
    assert.match(w.message, /^Shot 1 · Main Action — /);
    assert.doesNotMatch(w.message, /CFG=1|shots\[0\]\.|subject_definitions|camera_chain/);
  }
  assert.match(unbound.message, /Subjects & references/);
  assert.match(leak.message, /\bCamera\b/);
});
