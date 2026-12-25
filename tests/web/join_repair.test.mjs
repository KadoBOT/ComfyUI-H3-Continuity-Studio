import test from 'node:test';
import assert from 'node:assert/strict';
import {buttonNamed, findAll, installDom} from './fake_dom.mjs';

installDom();
const proto = Object.getPrototypeOf(document.createElement('div'));
proto.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100});
if (!('validity' in proto)) Object.defineProperty(proto, 'validity', {get: () => ({valid: true})});
proto.querySelectorAll ??= () => [];
proto.querySelector ??= () => null;
proto.setCustomValidity ??= () => {};
proto.pause ??= () => {};
proto.load ??= () => {};
proto.play ??= () => Promise.resolve();
proto.focus ??= function () { document.activeElement = this; };
proto.scrollIntoView ??= () => {};
proto.closest ??= function (selector) {
  const parts = String(selector || '').split(',').map((s) => s.trim()).filter(Boolean);
  let cur = this;
  while (cur) {
    for (const part of parts) {
      if (part.startsWith('.') && cur.classList?.contains?.(part.slice(1))) return cur;
      if (part.startsWith('[') && part === '[hidden]' && cur.hidden) return cur;
      if (cur.tagName?.toLowerCase() === part.toLowerCase()) return cur;
    }
    cur = cur.parentNode;
  }
  return null;
};

const model = await import('../../web/h3c_timeline_model.mjs');
const tracks = await import('../../web/h3c_tracks.mjs');
const {createEmptyPromptSpec, lintPromptSpec} = await import('../../web/h3c_prompt_spec.mjs');
const {EditHistory} = await import('../../web/h3c_history.mjs');
const {TimelineEditor} = await import('../../web/h3c_timeline_editor.mjs');
const {
  applyAnchorContinuityRecipe,
  applyEditBridgeRecipe,
  applyMarkNewSceneRecipe,
  applyOpeningPatchRecipe,
  diagnoseClipJoin,
  executeJoinRepair,
} = await import('../../web/h3c_join_repair.mjs');

const sampleBible = () => ({
  next: 5,
  style: 'Naturalistic 35mm cinema, warm tungsten practicals.',
  entities: [
    {id: 'e1', name: 'Mara', kind: 'character', description: 'Woman in olive trench coat', aliases: ['Detective Mara'], pictures: ['image1']},
    {id: 'e2', name: 'Kira', kind: 'character', description: 'Musician with silver jacket', aliases: [], pictures: ['image2']},
    {id: 'e3', name: 'Kitchen', kind: 'place', description: 'Dim apartment kitchen with rain on window', pictures: ['image3']},
    {id: 'e4', name: 'Rooftop', kind: 'place', description: 'Windy night rooftop above neon skyline', pictures: ['image4']},
  ],
});

function makeTrackedEditor(doc, {draftReply = 'Smooth kinetic whip-pan bridging Clip 1 into Clip 2.'} = {}) {
  const history = new EditHistory(JSON.parse(JSON.stringify(doc)));
  const queued = [];
  const draftedCalls = [];
  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(value) {
      this.text = value;
      history.record(JSON.parse(value), 'edit', history.group);
    },
    undoStep() { history.endGroup(); },
    context: () => 22,
    connected: () => ({images: [], audios: []}),
    viewUrl: (file) => `/view?filename=${file.filename}`,
    changed() {},
    async preflight() { queued.push('preflight'); return {cancelled: true}; },
    async queue(req) { queued.push(req); },
    async draftBridge(payload) {
      draftedCalls.push(payload);
      return {ok: true, prompt: draftReply, note: 'Drafted test bridge prompt.'};
    },
  };
  const editor = new TimelineEditor(host);
  const undo = () => {
    const prev = history.jump(history.index - 1);
    assert.ok(prev, 'expected an undo snapshot');
    host.text = JSON.stringify(prev);
    editor.state = model.normalize(model.parseState(host.text), host.context());
    editor.renderTrack();
    editor.renderPanel();
  };
  return {editor, host, history, queued, draftedCalls, undo};
}

test('diagnoseClipJoin returns non-applicable for empty timelines, Clip 1, explicit new_scene, and track starts', () => {
  assert.equal(diagnoseClipJoin(null, null, null, 0).applicable, false);
  assert.equal(diagnoseClipJoin({boxes: []}, null, null, 0).applicable, false);

  const state = model.parseState(JSON.stringify({
    version: 1,
    bible: sampleBible(),
    boxes: [
      {id: 'b1', frames: 90, cut: true, new_scene: true, prompt: 'Mara in Kitchen.'},
      {id: 'b2', frames: 90, cut: true, new_scene: true, prompt: 'Kira on Rooftop.'},
    ],
  }));
  const firstDiag = diagnoseClipJoin(state, {video: {filename: 'b1.mp4'}}, null, 0);
  assert.equal(firstDiag.applicable, false);
  assert.equal(firstDiag.hasDisconnection, false);
  assert.deepEqual(firstDiag.recipes, []);

  const newSceneDiag = diagnoseClipJoin(state, {video: {filename: 'b2.mp4'}}, {video: {filename: 'b1.mp4'}}, 1);
  assert.equal(newSceneDiag.applicable, false);
  assert.equal(newSceneDiag.joinKind, 'new_scene');
  assert.equal(newSceneDiag.hasDisconnection, false);
  assert.deepEqual(newSceneDiag.recipes, []);

  // Multi-track: first clip on V2 has no predecessor on V2, while second clip on V1 compares against first clip on V1.
  const multi = model.parseState(JSON.stringify({
    version: 1,
    requires: [tracks.FEATURE],
    tracks: [
      {id: 'v1', type: 'video', name: 'Video 1'},
      {id: 'v2', type: 'video', name: 'Video 2'},
    ],
    bible: sampleBible(),
    boxes: [
      {id: 'v1a', track: 'v1', start: 0, frames: 56, cut: true, schedule: {place: 'e3', entities: ['e1']}, prompt: 'Mara waits.'},
      {id: 'v2a', track: 'v2', start: 20, frames: 39, cut: true, schedule: {place: 'e4', entities: ['e2']}, prompt: 'Cutaway rooftop.'},
      {id: 'v1b', track: 'v1', start: 56, frames: 51, cut: false, memory: 'scene_tail', schedule: {place: 'e3', entities: ['e1']}, prompt: 'Mara exhales.'},
    ],
  }));
  assert.equal(diagnoseClipJoin(multi, {}, {}, 1).applicable, false);
  const v1bClean = diagnoseClipJoin(multi, {status: 'done', video: {filename: 'v1b.mp4'}}, {status: 'done', video: {filename: 'v1a.mp4'}}, 2);
  assert.equal(v1bClean.applicable, true);
  assert.equal(v1bClean.prevBoxId, 'v1a');
  assert.equal(v1bClean.hasDisconnection, false);
});

test('diagnoseClipJoin classifies motion/pose jumps -> motion_blur Seam Bridge #1, and exposure/contrast/vignette -> rack_focus #1', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    bible: sampleBible(),
    boxes: [
      {id: 'b1', frames: 90, cut: true, schedule: {place: 'e3', entities: ['e1']}, ending_summary: 'Mara turns toward the counter', prompt: 'Mara stands by window.'},
      {id: 'b2', frames: 85, cut: false, memory: 'scene_tail', schedule: {place: 'e3', entities: ['e1']}, prompt: 'Mara reaches for the mug.'},
    ],
  }));

  const motionDiag = diagnoseClipJoin(
    state,
    {
      status: 'done',
      video: {filename: 'b2.mp4'},
      seam_warnings: [{kind: 'tail_changed', message: 'Box 1 tail changed.'}],
      check: {
        checked: '2026-12-25T10:00:00',
        model: 'qwen-vl',
        problems: [{about: 'join', shot: 1, what: 'Camera angle and Mara posture jump abruptly across the join.'}],
        continuity: {
          speed_ratio: {v_before: 1.4, v_after: 3.8, ratio: 2.71, flagged: true},
          warnings: [],
        },
      },
    },
    {status: 'done', video: {filename: 'b1.mp4'}},
    1,
  );
  assert.equal(motionDiag.hasDisconnection, true);
  assert.equal(motionDiag.severity, 'critical');
  assert.equal(motionDiag.recommendedSeamMode, 'motion_blur');
  assert.ok(motionDiag.findings.some((f) => f.code === 'tail_changed'));
  assert.ok(motionDiag.findings.some((f) => f.code === 'vision_join_problem'));
  assert.ok(motionDiag.findings.some((f) => f.code === 'motion_speed_jump'));
  assert.equal(motionDiag.recipes[0].id, 'stitch_edit_bridge');
  assert.equal(motionDiag.recipes[0].recommended, true);
  assert.equal(motionDiag.recipes[0].params.seamMode, 'motion_blur');

  const exposureDiag = diagnoseClipJoin(
    state,
    {
      status: 'done',
      video: {filename: 'b2.mp4'},
      seam_warnings: [{kind: 'mixed_protection', message: 'Mixed continuity protection.'}],
      check: {
        checked: '2026-12-25T10:05:00',
        model: 'qwen-vl',
        problems: [],
        drift: {box: 'b1', words: 'warmer and 15% darker'},
        continuity: {
          adjacent_luma_step: -9.4,
          contrast_drop_ratio: 0.65,
          vignette: 0.19,
          vignette_step: 0.11,
          warnings: [],
        },
      },
    },
    {status: 'done', video: {filename: 'b1.mp4'}},
    1,
  );
  assert.equal(exposureDiag.severity, 'critical');
  assert.equal(exposureDiag.recommendedSeamMode, 'rack_focus');
  for (const code of ['mixed_protection', 'exposure_step', 'contrast_flash', 'vignette_shift', 'scene_drift']) {
    assert.ok(exposureDiag.findings.some((f) => f.code === code), `missing finding ${code}`);
  }
  assert.equal(exposureDiag.recipes[0].id, 'stitch_edit_bridge');
  assert.equal(exposureDiag.recipes[0].params.seamMode, 'rack_focus');
});

test('diagnoseClipJoin ranks Surgical Opening 17f Patch #1 for seam_freeze and unannounced character pop-in (respecting entrance cues)', () => {
  const popState = model.parseState(JSON.stringify({
    version: 1,
    bible: sampleBible(),
    boxes: [
      {id: 'b1', frames: 90, cut: true, schedule: {place: 'e3', entities: ['e1']}, prompt: 'Mara stands alone in the kitchen.'},
      {id: 'b2', frames: 85, cut: false, memory: 'scene_tail', schedule: {place: 'e3', entities: ['e1', 'e2']}, prompt: '[Shot 1] Kira sits at the kitchen table beside Mara.'},
    ],
  }));

  const popDiag = diagnoseClipJoin(
    popState,
    {
      status: 'done',
      video: {filename: 'b2.mp4'},
      check: {
        checked: '2026-12-25T10:10:00',
        holds: [{start_ms: 0, frames: 3, join: true}],
        continuity: {seam_freeze: {frozen: true, head_duplicate: true}},
      },
    },
    {status: 'done', video: {filename: 'b1.mp4'}},
    1,
  );
  assert.ok(popDiag.findings.some((f) => f.code === 'unannounced_character_pop_in'));
  assert.ok(popDiag.findings.some((f) => f.code === 'seam_freeze'));
  assert.equal(popDiag.metrics.joinHoldFrames, 3);
  assert.equal(popDiag.recommendedSeamMode, 'foreground_pass');
  assert.equal(popDiag.recipes[0].id, 'opening_chunk_patch');
  assert.equal(popDiag.recipes[0].recommended, true);
  assert.match(popDiag.recipes[0].params.prompt, /@chunk/);
  assert.match(popDiag.recipes[0].params.prompt, /Kira/);

  // Adding an explicit entrance cue in Shot 1 resolves `unannounced_character_pop_in`.
  popState.boxes[1].prompt = '[Shot 1] The kitchen door opens and Kira walks into the room toward Mara.';
  const announcedDiag = diagnoseClipJoin(popState, {status: 'done', video: {filename: 'b2.mp4'}}, {status: 'done', video: {filename: 'b1.mp4'}}, 1);
  assert.equal(announcedDiag.findings.some((f) => f.code === 'unannounced_character_pop_in'), false);
});

test('diagnoseClipJoin ranks Anchor Memory #1 for same-scene cut with memory off & dropped place/cast, and Mark New scene #1 for place change', () => {
  const cutOffState = model.parseState(JSON.stringify({
    version: 1,
    bible: sampleBible(),
    boxes: [
      {id: 'b1', frames: 90, cut: true, new_scene: true, schedule: {place: 'e3', entities: ['e1']}, prompt: 'Mara inspects the stove.'},
      {id: 'b2', frames: 90, cut: true, memory: 'off', prompt: 'Close-up on the stove dial.'},
    ],
  }));
  const cutDiag = diagnoseClipJoin(cutOffState, {status: 'done', video: {filename: 'b2.mp4'}}, {status: 'done', video: {filename: 'b1.mp4'}}, 1);
  for (const code of ['cut_memory_off', 'place_dropped', 'cast_dropped']) {
    assert.ok(cutDiag.findings.some((f) => f.code === code), `expected ${code}`);
  }
  assert.equal(cutDiag.recommendedMemoryMode, 'cast');
  assert.equal(cutDiag.recipes[0].id, 'anchor_memory_place_shot1');
  assert.equal(cutDiag.recipes[0].recommended, true);

  // Explicit place switch without `new_scene` ranks `mark_new_scene` #1.
  const placeChangeState = model.parseState(JSON.stringify({
    version: 1,
    bible: sampleBible(),
    boxes: [
      {id: 'b1', frames: 90, cut: true, new_scene: true, schedule: {place: 'e3', entities: ['e1']}, prompt: 'Mara in Kitchen.'},
      {id: 'b2', frames: 85, cut: false, memory: 'scene_tail', schedule: {place: 'e4', entities: ['e1']}, prompt: 'Mara on Rooftop.'},
    ],
  }));
  const placeDiag = diagnoseClipJoin(placeChangeState, {status: 'done', video: {filename: 'b2.mp4'}}, {status: 'done', video: {filename: 'b1.mp4'}}, 1);
  assert.ok(placeDiag.findings.some((f) => f.code === 'place_changed_without_new_scene'));
  assert.equal(placeDiag.recipes[0].id, 'mark_new_scene');
  assert.equal(placeDiag.recipes[0].recommended, true);
});

test('Recipe 1 (stitch_edit_bridge): schema validity, AI Draft Bridge trigger, zero auto-GPU render, and 1-step Undo', async () => {
  const initialDoc = {
    version: 1,
    bible: sampleBible(),
    boxes: [
      {id: 'b1', frames: 90, cut: true, new_scene: true, schedule: {place: 'e3', entities: ['e1']}, ending_summary: 'Mara lowers the lantern', prompt: 'Mara holds a lantern.'},
      {id: 'b2', frames: 85, cut: false, memory: 'off', schedule: {place: 'e3', entities: ['e1']}, prompt: 'Mara sets the lantern on the table.'},
    ],
  };
  const {editor, host, queued, draftedCalls, undo} = makeTrackedEditor(initialDoc);
  const beforeJson = host.read();

  editor.setStatus({
    ok: true,
    message: 'ready',
    boxes: [
      {id: 'b1', status: 'done', video: {filename: 'b1.mp4'}},
      {
        id: 'b2',
        status: 'done',
        video: {filename: 'b2.mp4'},
        seam_warnings: [{kind: 'stale_continuation', overlap_mad: 0.142, message: 'Stale overlap.'}],
        check: {
          checked: '2026-12-25T10:20:00',
          problems: [],
          continuity: {adjacent_luma_step: -6.1, warnings: ['exposure jumped 6.1 L* darker from box 1']},
        },
      },
    ],
  });
  editor.select(1);

  assert.equal(editor.checks.fixJoinButton.hidden, false);
  assert.match(editor.checks.fixJoinButton.textContent, /Fix join… \(2\)/);
  editor.checks.fixJoinButton.click();
  assert.equal(editor.checks.repairAssistant.root.hidden, false);
  assert.equal(editor.checks.fixJoinButton.getAttribute('aria-expanded'), 'true');

  // Click "Prepare & AI Draft" on Recipe 1 card
  const draftBtn = buttonNamed(editor.checks.repairAssistant.root, 'Prepare & AI Draft');
  draftBtn.click();
  await new Promise((resolve) => setTimeout(resolve, 0));

  assert.equal(queued.length, 0, 'repair recipe must NEVER auto-queue GPU renders');
  assert.equal(editor.state.boxes[1].cut, true);
  assert.equal(Boolean(editor.state.boxes[1].new_scene), false);
  assert.equal(editor.state.boxes[1].memory, 'cast');

  const bridge = model.bridgeOf(editor.state, 1);
  assert.ok(bridge);
  assert.equal(bridge.mode, 'edit');
  assert.equal(bridge.left, 14);
  assert.equal(bridge.right, 15);
  assert.equal(bridge.seam_mode, 'rack_focus');
  assert.equal(bridge.audio_mode, 'keep_original');
  assert.equal(bridge.prompt, 'Smooth kinetic whip-pan bridging Clip 1 into Clip 2.');
  assert.equal(draftedCalls.length, 1);
  assert.equal(draftedCalls[0].seamMode, 'rack_focus');
  assert.equal(editor.activeTab, 'box');
  assert.equal(editor.bridgeDetails.open, true);

  // Verify serialized round-trip schema validity
  const serialized = JSON.parse(host.read());
  assert.ok(serialized.requires.includes(model.JOIN_BRIDGES_FEATURE));
  const reparsed = model.parseState(host.read());
  assert.equal(model.bridgeOf(reparsed, 1)?.seam_mode, 'rack_focus');

  // Undo AI draft step, then undo bridge preparation step -> exact initial state restored!
  undo();
  undo();
  assert.equal(host.read(), beforeJson);
});

test('Recipe 2 (opening_chunk_patch): supports ai_chunk & keyframe_chunk on trimmed clips, focuses PatchInspector, and undoes cleanly', () => {
  const initialDoc = {
    version: 1,
    requires: [model.CLIP_EDITS_FEATURE],
    bible: sampleBible(),
    boxes: [
      {id: 'b1', frames: 90, cut: true, schedule: {place: 'e3', entities: ['e1']}, ending_summary: 'Mara opens the drawer', prompt: 'Mara at counter.'},
      {id: 'b2', frames: 85, trim_in: 6, cut: false, memory: 'scene_tail', schedule: {place: 'e3', entities: ['e1']}, prompt: 'Mara lifts a brass key.'},
    ],
  };
  const {editor, host, queued, undo} = makeTrackedEditor(initialDoc);
  const beforeJson = host.read();
  const inspected = [];
  editor.trackEl.addEventListener('h3c-inspect', (event) => inspected.push(event.detail));

  const res = executeJoinRepair(editor, 'opening_chunk_patch', {boxIndex: 1, patchKind: 'ai_chunk'});
  assert.equal(res.ok, true);
  assert.equal(res.inFrame, 6);
  assert.equal(res.outFrame, 23);
  assert.equal(queued.length, 0);
  assert.equal(inspected.at(-1)?.kind, 'patch');
  assert.equal(inspected.at(-1)?.boxId, 'b2');
  assert.equal(inspected.at(-1)?.patchId, res.patchId);

  const patch = editor.state.boxes[1].patches[0];
  assert.equal(patch.kind, 'ai_chunk');
  assert.equal(patch.in_frame, 6);
  assert.equal(patch.out_frame, 23);
  assert.equal(patch.exit_mode, 'keep_ending');
  assert.match(patch.prompt, /@chunk/);
  assert.match(patch.prompt, /Mara opens the drawer/);

  // Upgrade same opening window in-place to `keyframe_chunk`
  const kfRes = applyOpeningPatchRecipe(editor.state, 1, {patchKind: 'keyframe_chunk'});
  assert.equal(kfRes.patchId, patch.id);
  assert.equal(editor.state.boxes[1].patches[0].kind, 'keyframe_chunk');
  assert.equal(editor.state.boxes[1].patches[0].guide_frame, 6);

  // Round-trip through serialize + parseState
  const roundTripped = model.parseState(model.serialize(editor.state));
  assert.equal(roundTripped.boxes[1].patches[0].kind, 'keyframe_chunk');
  assert.equal(roundTripped.boxes[1].patches[0].guide_frame, 6);

  // 1-step undo restores exact initial timeline JSON
  undo();
  assert.equal(host.read(), beforeJson);
});

test('Recipe 3 (anchor_memory_place_shot1): syncs memory/place/cast, compiles CFG=1-clean prompt_spec & plain prompts idempotently, and undoes', () => {
  const spec = createEmptyPromptSpec({advanced: false});
  spec.shots[0].subject_state.summary = '<Subject 1> stands near the sink.';
  spec.shots[0].action_chain.primary_action = '<Subject 1> turns toward Kira.';

  const initialDoc = {
    version: 1,
    requires: [model.STRUCTURED_PROMPTS_FEATURE],
    bible: sampleBible(),
    boxes: [
      {
        id: 'b1',
        frames: 90,
        cut: true,
        new_scene: true,
        cast: {'<Subject 1>': 'e1'},
        schedule: {place: 'e3', entities: ['e1']},
        ending_summary: 'Warm tungsten kitchen light, Mara standing by the sink',
        prompt: 'Mara stands by the sink.',
      },
      {
        id: 'b2',
        frames: 90,
        cut: true,
        memory: 'off',
        schedule: {entities: ['e2']},
        prompt_spec: spec,
        prompt: '',
      },
    ],
  };

  const {editor, host, queued, undo} = makeTrackedEditor(initialDoc);
  const beforeJson = host.read();

  const res = executeJoinRepair(editor, 'anchor_memory_place_shot1', {boxIndex: 1});
  assert.equal(res.ok, true);
  assert.equal(queued.length, 0);

  const box2 = editor.state.boxes[1];
  assert.equal(box2.memory, 'cast');
  assert.equal(box2.schedule.place, 'e3');
  assert.deepEqual(box2.schedule.entities, ['e2', 'e1']);
  assert.equal(box2.cast['<Subject 1>'], 'e1');
  assert.equal(box2.prompt_spec.advanced, true);
  assert.ok(box2.prompt_spec.shots[0].continuity.continuity.length > 0);
  assert.match(box2.prompt, /Warm tungsten kitchen light/);
  assert.match(box2.prompt, /Kira enters naturally into the frame/);

  // Must pass CFG=1 structured prompt linter with zero Screen-FX or schema warnings!
  const lintWarnings = lintPromptSpec(box2.prompt_spec, {allowedContext: sampleBible().style});
  assert.deepEqual(lintWarnings, []);

  // Idempotency: applying a second time does not duplicate the anchor text
  const promptAfterFirst = box2.prompt;
  applyAnchorContinuityRecipe(editor.state, 1);
  assert.equal(editor.state.boxes[1].prompt, promptAfterFirst);

  // Undo restores exact initial timeline JSON
  undo();
  assert.equal(host.read(), beforeJson);

  // Also test plain-text prompt injection & multi-hop `scene` -> `scene_tail` upgrade
  const plainState = model.parseState(JSON.stringify({
    version: 1,
    bible: sampleBible(),
    boxes: [
      {id: 'c1', frames: 90, cut: true, new_scene: true, schedule: {place: 'e3', entities: ['e1']}, prompt: 'Clip 1.'},
      {id: 'c2', frames: 85, cut: false, memory: 'scene', schedule: {place: 'e3', entities: ['e1']}, prompt: 'Clip 2.'},
      {id: 'c3', frames: 85, cut: false, memory: 'scene', prompt: '[Shot 1] Mara looks out the window.'},
    ],
  }));
  applyAnchorContinuityRecipe(plainState, 2);
  assert.equal(plainState.boxes[2].memory, 'scene_tail');
  assert.equal(plainState.boxes[2].schedule.place, 'e3');
  assert.match(plainState.boxes[2].prompt, /^\[Shot 1\] Continuing in Kitchen/);
});

test('Recipe 4 (mark_new_scene) and read-only safety guard', () => {
  const initialDoc = {
    version: 1,
    bible: sampleBible(),
    boxes: [
      {id: 'b1', frames: 90, cut: true, new_scene: true, schedule: {place: 'e3', entities: ['e1']}, prompt: 'Kitchen.'},
      {id: 'b2', frames: 85, cut: false, memory: 'scene_tail', schedule: {place: 'e4', entities: ['e1']}, prompt: 'Rooftop.'},
    ],
  };
  const {editor, host, undo} = makeTrackedEditor(initialDoc);
  const beforeJson = host.read();

  const res = executeJoinRepair(editor, 'mark_new_scene', {boxIndex: 1});
  assert.equal(res.ok, true);
  assert.equal(editor.state.boxes[1].cut, true);
  assert.equal(editor.state.boxes[1].new_scene, true);
  assert.equal(editor.state.boxes[1].memory, 'off');
  assert.equal(diagnoseClipJoin(editor.state, {}, {}, 1).hasDisconnection, false);

  undo();
  assert.equal(host.read(), beforeJson);

  // Read-only timeline refuses all join repair mutations cleanly
  const roEditor = makeTrackedEditor({...initialDoc, requires: ['future-unknown-feature-99']}).editor;
  const blocked = executeJoinRepair(roEditor, 'mark_new_scene', {boxIndex: 1});
  assert.equal(blocked.ok, false);
  assert.equal(blocked.reason, 'readonly');
  assert.equal(roEditor.state.boxes[1].cut, false);

  // Imported / freeze clips mark opening patch & prompt anchor recipes unavailable without crashing
  const impState = model.parseState(JSON.stringify({
    version: 1,
    requires: [model.IMPORTED_VIDEOS_FEATURE],
    boxes: [
      {id: 'b1', frames: 90, cut: true, prompt: 'A'},
      {id: 'b2', frames: 60, cut: true, imported: true, import_name: 'ext.mp4', memory: 'off', prompt: ''},
    ],
  }));
  const impDiag = diagnoseClipJoin(impState, {video: {filename: 'ext.mp4'}}, {video: {filename: 'b1.mp4'}}, 1);
  const patchRec = impDiag.recipes.find((r) => r.id === 'opening_chunk_patch');
  const anchorRec = impDiag.recipes.find((r) => r.id === 'anchor_memory_place_shot1');
  assert.equal(patchRec.available, false);
  assert.equal(anchorRec.available, false);
  const cards = findAll(editor.checks.repairAssistant.root, () => true);
  assert.ok(Array.isArray(cards));
});

test('Top-level seam_warnings merge, fresh-cut auto-clearance, CheckPanel recipe buttons, and transactional error rollback', () => {
  const initialDoc = {
    version: 1,
    bible: sampleBible(),
    boxes: [
      {id: 'b1', frames: 90, cut: true, new_scene: true, schedule: {place: 'e3', entities: ['e1']}, prompt: 'Clip 1.'},
      {id: 'b2', frames: 85, cut: false, memory: 'scene_tail', schedule: {place: 'e3', entities: ['e1']}, prompt: 'Clip 2.'},
    ],
  };
  const {editor} = makeTrackedEditor(initialDoc);
  // Deliver `stale_continuation` ONLY on top-level `status.seam_warnings` (without duplicating on `status.boxes[1]`)
  editor.setStatus({
    ok: true,
    message: 'ready',
    seam_warnings: [{box: 'b2', kind: 'stale_continuation', overlap_mad: 0.09, message: 'Top-level stale overlap.'}],
    boxes: [
      {id: 'b1', status: 'done', video: {filename: 'b1.mp4'}},
      {id: 'b2', status: 'done', video: {filename: 'b2.mp4'}},
    ],
  });
  editor.select(1);
  assert.equal(editor.checks.fixJoinButton.hidden, false);
  assert.match(editor.checks.fixJoinButton.textContent, /Fix join… \(1\)/);

  // Open assistant and click "Prepare 0s Seam Bridge" -> flips b2 to Cut + edit bridge, immediately clearing stale_continuation!
  editor.checks.fixJoinButton.click();
  buttonNamed(editor.checks.repairAssistant.root, 'Prepare 0s Seam Bridge').click();
  assert.equal(editor.state.boxes[1].cut, true);
  assert.equal(model.bridgeOf(editor.state, 1)?.mode, 'edit');
  const postDiag = editor.checks.repairAssistant.currentDiagnosis();
  assert.equal(postDiag.findings.some((f) => f.code === 'stale_continuation'), false);

  // Close assistant via Close button
  buttonNamed(editor.checks.repairAssistant.root, 'Close').click();
  assert.equal(editor.checks.repairAssistant.open, false);
  assert.equal(editor.checks.repairAssistant.root.hidden, true);

  // Transactional rollback if a clip is trimmed too short for a 10f edit bridge
  const tinyDoc = {
    version: 1,
    requires: [model.CLIP_EDITS_FEATURE],
    boxes: [
      {id: 't1', frames: 22, trim_in: 19, cut: true, prompt: 'Tiny 3f clip.'},
      {id: 't2', frames: 22, trim_in: 19, cut: false, prompt: 'Tiny 3f follower.'},
    ],
  };
  const tinyEditor = makeTrackedEditor(tinyDoc).editor;
  const snapshotBefore = JSON.stringify(tinyEditor.state);
  const failed = executeJoinRepair(tinyEditor, 'stitch_edit_bridge', {boxIndex: 1});
  assert.equal(failed.ok, false);
  assert.equal(failed.reason, 'error');
  assert.equal(JSON.stringify(tinyEditor.state), snapshotBefore);
});

