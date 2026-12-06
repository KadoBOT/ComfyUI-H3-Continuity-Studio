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
element.getContext ??= () => ({
  fillStyle: '', strokeStyle: '', lineWidth: 1, lineCap: 'round',
  fillRect() {}, beginPath() {}, moveTo() {}, lineTo() {}, stroke() {}, fill() {},
  arc() {}, ellipse() {}, quadraticCurveTo() {}, save() {}, restore() {}, translate() {}, rotate() {},
});

const model = await import('../../web/h3c_timeline_model.mjs');
const timedText = await import('../../web/h3c_timed_text.mjs');
const plugins = await import('../../web/h3c_plugins.mjs');
const bvh = await import('../../packages/ComfyUI-H3-MusicVideo/web/h3mv_bvh.mjs');
const stage3d = await import('../../packages/ComfyUI-H3-MusicVideo/web/h3mv_stage3d.mjs');
const poseLane = await import('../../packages/ComfyUI-H3-MusicVideo/web/h3mv_pose_lane.mjs');
const faceLane = await import('../../packages/ComfyUI-H3-MusicVideo/web/h3mv_face_lane.mjs');

test('h3mv_bvh parses Mixamo hierarchy, solves FK, and resamples 30fps to 24fps CFR', () => {
  const sample = [
    'HIERARCHY',
    'ROOT mixamorig:Hips',
    '{',
    '  OFFSET 0 95 0',
    '  CHANNELS 6 Xposition Yposition Zposition Zrotation Xrotation Yrotation',
    '  JOINT mixamorig:Spine2',
    '  {',
    '    OFFSET 0 38 0',
    '    CHANNELS 3 Zrotation Xrotation Yrotation',
    '    JOINT mixamorig:LeftArm',
    '    {',
    '      OFFSET 18 8 0',
    '      CHANNELS 3 Zrotation Xrotation Yrotation',
    '      End Site { OFFSET 24 0 0 }',
    '    }',
    '  }',
    '}',
    'MOTION',
    'Frames: 10',
    'Frame Time: 0.0333333',
    ...Array.from({length: 10}, (_, i) => `${i * 2} 95 0 0 0 0 0 0 0 0 0 0`),
  ].join('\n');

  const res = bvh.bvhToJointFrames(sample, {targetFps: 24});
  assert.equal(res.frames, 8);
  assert.ok(res.mappedJoints.includes('pelvis'));
  assert.ok(res.mappedJoints.includes('chest'));
  assert.ok(res.mappedJoints.includes('l_shoulder'));
  assert.ok(Math.abs(res.jointFrames[7][0][0] - res.jointFrames[0][0][0]) > 0.05);
});

test('timeline model round-trips reference_lanes and timed_text supports clip-local synced lyrics', () => {
  const raw = {
    version: 1,
    workspace_mode: 'music_video',
    prompt: '',
    boxes: Array.from({length: 11}, (_, i) => ({id: `b${i + 1}`, frames: 96, prompt: '', seed: i + 1, cut: true})),
    audio_clips: [{slot: 'audio1', start: 0, source_start: 0, duration: 60, source_duration: 60}],
    reference_lanes: [
      {
        id: 'rl_pose_1',
        slot: 'video1',
        kind: 'pose',
        start: 0,
        frames: 96,
        source_start: 0,
        render_mode: 'mannequin',
        performers: [{slot: 'image1', color: 'cyan'}],
        auto_prompt: true,
        enabled: true,
      },
    ],
  };

  const state = model.parseState(JSON.stringify(raw));
  assert.equal(state.reference_lanes.length, 1);
  assert.equal(state.reference_lanes[0].render_mode, 'mannequin');
  const out = JSON.parse(model.serialize(state));
  assert.equal(out.reference_lanes.length, 1);

  // Import Whisper JSON synced to audio1 by default in lyrics mode.
  const whisper = timedText.importWhisper(
    {
      segments: [{start: 43.0, end: 45.2, text: 'Midnight neon glow'}],
      words: [
        {start: 43.0, end: 43.7, word: 'Midnight'},
        {start: 43.7, end: 44.4, word: 'neon'},
      ],
    },
    'song.json',
    'a'.repeat(64),
    {syncAudio: true, audioSlot: 'audio1', mode: 'lyrics', granularity: 'phrase'},
  );
  assert.equal(whisper.sync_audio, true);
  assert.equal(whisper.mode, 'lyrics');

  // Clip 11 starts at 40.0s with 144f (6.0s) -> clip-local start is 3000ms (3s) to 5200ms (5.2s), NOT 43000ms!
  const clip11Cues = timedText.sliceTimedLyricsForBox(whisper, state.audio_clips, 40.0, 144);
  assert.equal(clip11Cues.length, 1);
  assert.equal(clip11Cues[0].clip_start_ms, 3000);
  assert.equal(clip11Cues[0].clip_end_ms, 5200);
  assert.match(timedText.formatClipLocalLyricsPrompt(clip11Cues), /\[3s-5\.2s\] <\|lyrics_start\|>Midnight neon glow<\|lyrics_end\|>/);

  // Shorter 96f (4.0s) clip cleanly clips the lyric at 4000ms (clip end).
  const clipped96 = timedText.sliceTimedLyricsForBox(whisper, state.audio_clips, 40.0, 96);
  assert.equal(clipped96[0].clip_end_ms, 4000);

  // Trimming audio1 source_start by +2s shifts the synced clip-local lyrics to 1000ms (1s)!
  state.audio_clips[0].source_start = 2.0;
  const trimmedCues = timedText.sliceTimedLyricsForBox(whisper, state.audio_clips, 40.0, 144);
  assert.equal(trimmedCues[0].clip_start_ms, 1000);

  // Unlinking via setTextSync preserves current clock and disconnects future audio edits!
  state.timed_text = whisper;
  timedText.setTextSync(state, false);
  assert.equal(state.timed_text.sync_audio, false);
  assert.equal(state.timed_text.source_start, 2.0);
  state.audio_clips[0].source_start = 5.0;
  const unlinkedCues = timedText.sliceTimedLyricsForBox(state.timed_text, state.audio_clips, 40.0, 144);
  assert.equal(unlinkedCues[0].clip_start_ms, 1000);
});

test('3D Stage tab, Pose lane Mannequin<->Skeleton toggle, and Face Expression authoring hooks work end-to-end', async () => {
  plugins.resetPlugins();
  const unregStage = stage3d.registerStage3DHooks(plugins);
  const unregPose = poseLane.registerPoseHooks(plugins);
  const unregFace = faceLane.registerFaceHooks(plugins);

  const tabs = plugins.listCenterTabs('music_video');
  assert.ok(tabs.some((t) => t.id === 'h3mv_stage3d'));

  // Render 3D Stage tab into fake DOM container & toggle render mode mannequin -> skeleton.
  const tab = tabs.find((t) => t.id === 'h3mv_stage3d');
  const stageContainer = document.createElement('div');
  tab.render(stageContainer, {});
  assert.equal(stageContainer._h3mvStage.spec.render_mode, 'mannequin');
  assert.match(stage3d.buildStageDirective(stageContainer._h3mvStage.spec), /cyan mannequin = @image1/);

  stageContainer._h3mvStage.spec.render_mode = 'skeleton';
  assert.match(stage3d.buildStageDirective(stageContainer._h3mvStage.spec), /cyan skeleton = @image1/);

  // Test Pose lane auto-overlap detection on an EMPTY clip & rebake Mannequin <-> Skeleton.
  const state = {
    workspace_mode: 'music_video',
    boxes: [{id: 'b1', frames: 73, prompt: ''}],
    audio_clips: [{slot: 'audio1', start: 0, source_start: 0, duration: 10}],
    timed_text: {
      version: 1, enabled: true, sync_audio: true, audio_slot: 'audio1', mode: 'lyrics',
      start: 0, source_start: 0, duration: 10, direction: '',
      source_name: 'a.lrc', source_sha256: 'b'.repeat(64),
      cues: [{id: 'c1', start: 0.5, end: 2.0, text: 'Sing along'}],
    },
    reference_lanes: [
      {
        id: 'rl_pose_b1', slot: 'video1', kind: 'pose', start: 0, frames: 73, source_start: 0,
        render_mode: 'mannequin', performers: [{slot: 'image1', color: 'cyan'}],
      },
    ],
  };

  const plan = poseLane.posePlanForBox(state.boxes[0], 0, state.boxes, state);
  assert.equal(plan.mode, 'video_ref');
  assert.equal(plan.renderMode, 'mannequin');

  // Extract clip-local lyric cues for Face Authoring coupling.
  const faceLyrics = faceLane.extractClipLocalLyricCues(state, 0);
  assert.equal(faceLyrics.length, 1);
  assert.equal(faceLyrics[0].start_ms, 500);
  assert.equal(faceLyrics[0].end_ms, 2000);

  // Mock fetch to verify 1-click Mannequin -> Skeleton re-bake updates reference_lane in place.
  const origFetch = globalThis.fetch;
  let committed = 0;
  globalThis.fetch = async (url, opts) => {
    const body = JSON.parse(opts.body);
    return {
      async json() {
        return {
          ok: true,
          file: {type: 'output', subfolder: 'h3_sequences/default/mv_cache/previz', filename: 'stage_skeleton.mp4'},
          frames: body.spec.frames,
          render_mode: body.spec.render_mode,
          performers: [{slot: 'image1', color: 'cyan'}],
        };
      },
    };
  };
  try {
    const editor = {state, selected: 0, host: {sequenceName: () => 'default'}, commit: () => { committed += 1; }};
    await poseLane.rebakePoseLaneMode(editor, state.reference_lanes[0], 'skeleton');
    assert.equal(state.reference_lanes[0].render_mode, 'skeleton');
    assert.equal(committed, 1);
  } finally {
    globalThis.fetch = origFetch;
    unregStage();
    unregPose();
    unregFace();
  }
});

test('Studio describeBox, assemblePrompt, and speaks recognize reference_lanes on empty clips without blocking Generate', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    workspace_mode: 'music_video',
    prompt: '',
    disabled_refs: ['image2'],
    boxes: [
      {id: 'b1', frames: 73, prompt: '', seed: 1, cut: true},
      {id: 'b2', frames: 73, prompt: 'Wide shot @image1.', seed: 2, cut: true},
    ],
    audio_clips: [{slot: 'audio1', start: 0, source_start: 0, duration: 10, source_duration: 10}],
    timed_text: {
      version: 1, source_name: 's.lrc', source_sha256: 'a'.repeat(64),
      enabled: true, audio_slot: 'audio1', sync_audio: true, mode: 'lyrics',
      start: 0, source_start: 0, duration: 10, direction: '',
      cues: [{id: 'c1', start: 0.5, end: 2.0, text: 'Sing now'}],
    },
    reference_lanes: [
      {
        id: 'rl_pose_1', slot: 'video1', kind: 'pose', start: 0, frames: 73, source_start: 0,
        render_mode: 'mannequin',
        file: {type: 'output', subfolder: 'h3_sequences/test/mv_cache/previz', filename: 'p.mp4'},
        performers: [{slot: 'image1', color: 'cyan'}, {slot: 'image2', color: 'magenta'}],
        auto_prompt: true, enabled: true,
      },
      {
        id: 'rl_face_1', slot: 'video2', kind: 'face', start: 0, frames: 73, source_start: 0,
        render_mode: 'face_mesh',
        file: {type: 'output', subfolder: 'h3_sequences/test/mv_cache/face', filename: 'f.mp4'},
        auto_prompt: true, enabled: true,
      },
    ],
  }));

  // Empty Clip 1 auto-synthesizes @video1 + @video2 directives and omits disabled @image2.
  const prompt1 = model.assemblePrompt(state, 0);
  assert.match(prompt1, /@video1/);
  assert.match(prompt1, /@video2/);
  assert.match(prompt1, /cyan mannequin = @image1/);
  assert.doesNotMatch(prompt1, /@image2/);

  // describeBox sees reference_lanes files as providing @video1 & @video2, so problems is EMPTY and mode is REF2VA!
  const connected = {
    images: new Set(['image1']),
    audios: new Set(['audio1']),
    videos: new Set(),
    video_audios: new Set(),
  };
  const info1 = model.describeBox(state, 0, connected, 39);
  assert.equal(info1.mode, 'REF2VA');
  assert.deepEqual(info1.problems, []);
  assert.ok(info1.tags.some((t) => t.name === 'video1'));
  assert.ok(info1.tags.some((t) => t.name === 'video2'));

  // speaks() detects active synced lyric lane on Clip 1 and returns false on silent Clip 2.
  assert.equal(model.speaks(state, 0), true);
  assert.equal(model.speaks(state, 1), false);
});

test('sliceLyricsForBox clips to trimmed audio bounds and BVH maps LeftArm over LeftShoulder clavicle with inline braces', () => {
  const tt = {
    version: 1, enabled: true, sync_audio: true, audio_slot: 'audio1', mode: 'lyrics',
    start: 0, source_start: 0, duration: 30, direction: '',
    source_name: 'a.lrc', source_sha256: 'b'.repeat(64),
    cues: [
      {id: 'c1', start: 11.0, end: 13.0, text: 'Inside trim'},
      {id: 'c2', start: 18.0, end: 20.0, text: 'Cut past audio end'},
    ],
  };
  // Audio trimmed to source_start=10, duration=5 -> covers song 10..15s (movie 0..5s). Cue at 18..20s is excluded!
  const trimmedAudio = [{slot: 'audio1', start: 0, source_start: 10, duration: 5}];
  assert.deepEqual(timedText.sliceLyricsForBox(tt, trimmedAudio, 0, 12), ['Inside trim']);

  // Unresolved sync_audio (missing audio9) returns [] in faceLane.extractClipLocalLyricCues.
  const unresolvedState = {
    boxes: [{id: 'b1', frames: 73, prompt: ''}],
    audio_clips: [],
    timed_text: {...tt, audio_slot: 'audio9', sync_audio: true},
  };
  assert.deepEqual(faceLane.extractClipLocalLyricCues(unresolvedState, 0), []);

  // BVH inline braces + clavicle vs shoulder priority + sibling joint parenting.
  const mixamo = [
    'HIERARCHY',
    'ROOT char1:mixamorig:Hips {',
    '  OFFSET 0 95 0',
    '  CHANNELS 6 Xposition Yposition Zposition Zrotation Xrotation Yrotation',
    '  JOINT char1:mixamorig:Spine2 {',
    '    OFFSET 0 38 0',
    '    CHANNELS 3 Zrotation Xrotation Yrotation',
    '    JOINT char1:mixamorig:LeftShoulder {',
    '      OFFSET 6 10 0',
    '      CHANNELS 3 Zrotation Xrotation Yrotation',
    '      JOINT char1:mixamorig:LeftArm {',
    '        OFFSET 14 0 0',
    '        CHANNELS 3 Zrotation Xrotation Yrotation',
    '        End Site { OFFSET 24 0 0 }',
    '      }',
    '    }',
    '    JOINT char1:mixamorig:RightArm {',
    '      OFFSET -20 10 0',
    '      CHANNELS 3 Zrotation Xrotation Yrotation',
    '      End Site { OFFSET -24 0 0 }',
    '    }',
    '    JOINT char1:mixamorig:Head {',
    '      OFFSET 0 32 0',
    '      CHANNELS 3 Zrotation Xrotation Yrotation',
    '      End Site { OFFSET 0 16 0 }',
    '    }',
    '  }',
    '  JOINT char1:mixamorig:LeftFoot {',
    '    OFFSET 11 -95 0',
    '    CHANNELS 3 Zrotation Xrotation Yrotation',
    '  }',
    '}',
    'MOTION',
    'Frames: 3',
    'Frame Time: 0.0416667',
    '0 95 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0',
    '0 200 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0',
    '0 95 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0',
  ].join('\n');
  const parsed = bvh.parseBvh(mixamo);
  assert.equal(parsed.channelCount, 24);
  const spine2Idx = parsed.nodes.findIndex((n) => n.name.endsWith('Spine2'));
  const rArm = parsed.nodes.find((n) => n.name.endsWith('RightArm'));
  assert.equal(rArm.parent, spine2Idx);

  const jf = bvh.bvhToJointFrames(mixamo, {targetFps: 24});
  // l_shoulder must map to LeftArm (x=+20 raw -> >0.14m), NOT LeftShoulder clavicle (x=+6 raw).
  assert.ok(jf.jointFrames[0][bvh.JOINT_INDEX.l_shoulder][0] > 0.14);
  assert.ok(jf.jointFrames[0][bvh.JOINT_INDEX.r_shoulder][0] < -0.14);
  // Frame 0 standing height (head - foot) remains realistic despite the +105 unit jump on frame 1.
  const headY = jf.jointFrames[0][bvh.JOINT_INDEX.head][1];
  const ankleY = jf.jointFrames[0][bvh.JOINT_INDEX.l_ankle][1];
  assert.ok(headY - ankleY > 1.35);
});

test('3D Stage preserves BVH on Director JSON apply, avoids duplicate performer IDs, and Face mode dropdown persists', () => {
  plugins.resetPlugins();
  const unregStage = stage3d.registerStage3DHooks(plugins);
  const unregFace = faceLane.registerFaceHooks(plugins);
  try {
    const stageTab = plugins.listCenterTabs('music_video').find((t) => t.id === 'h3mv_stage3d');
    const stageEl = document.createElement('div');
    stageTab.render(stageEl, {});

    // Attach long bvh_text (> 240 chars), refresh Director JSON (truncated preview), then click Apply Director JSON.
    const longBvh = `HIERARCHY\nROOT Hips\n{\n  OFFSET 0 95 0\n  CHANNELS 6 Xposition Yposition Zposition Zrotation Xrotation Yrotation\n  End Site { OFFSET 0 10 0 }\n}\nMOTION\nFrames: 2\nFrame Time: 0.0416667\n`
      + '0 95 0 0 0 0\n'.repeat(30);
    stageEl._h3mvStage.spec.performers[0].bvh_text = longBvh;
    stageEl._h3mvStage.syncJson();

    const walk = (root, pred) => {
      const out = [];
      const visit = (n) => {
        if (!n) return;
        if (pred(n)) out.push(n);
        for (const ch of n.children || []) visit(ch);
      };
      visit(root);
      return out;
    };
    const applyBtn = walk(stageEl, (n) => n.tagName === 'BUTTON' && n.textContent === 'Apply Director JSON')[0];
    applyBtn.dispatchEvent(new Event('click'));
    assert.equal(stageEl._h3mvStage.spec.performers[0].bvh_text, longBvh);

    // Add performer, remove performer 0, add another -> IDs, slots, and colors must remain unique!
    const addBtn = walk(stageEl, (n) => n.tagName === 'BUTTON' && n.textContent === '+ Performer')[0];
    const remBtn = walk(stageEl, (n) => n.tagName === 'BUTTON' && n.textContent === 'Remove')[0];
    const perfSel = walk(stageEl, (n) => n.tagName === 'SELECT' && n.getAttribute('aria-label') === 'Active performer')[0];
    addBtn.dispatchEvent(new Event('click')); // now [p1, p2]
    perfSel.value = '0';
    perfSel.dispatchEvent(new Event('change'));
    remBtn.dispatchEvent(new Event('click')); // now [p2]
    addBtn.dispatchEvent(new Event('click')); // must NOT duplicate p2!
    const ids = stageEl._h3mvStage.spec.performers.map((p) => p.id);
    const slots = stageEl._h3mvStage.spec.performers.map((p) => p.image_slot);
    assert.equal(new Set(ids).size, 2);
    assert.equal(new Set(slots).size, 2);

    // Face inspector mode dropdown persists box.face_driving_mode and calls editor.commit().
    const faceInsp = plugins.listInspectorModes('music_video').find((m) => m.kind === 'h3mv_face');
    const faceEl = document.createElement('div');
    faceInsp.render(faceEl, {});
    const state = {
      workspace_mode: 'music_video',
      boxes: [{id: 'b1', frames: 73, prompt: 'Singing', vocals_on_screen: true}],
    };
    let commits = 0;
    const editor = {state, selected: 0, commit: () => { commits += 1; }, renderPanel: () => {}};
    faceInsp.onInspect({kind: 'h3mv_face', index: 0}, {editor, container: faceEl});
    faceEl._h3mvFaceSelect.value = 'audio_lipsync';
    faceEl._h3mvFaceSelect.onchange();
    assert.equal(state.boxes[0].face_driving_mode, 'audio_lipsync');
    assert.equal(commits, 1);

    // Verify face_driving_mode round-trips through timeline model parseState/serialize.
    const serialized = model.serialize(model.parseState(JSON.stringify({version: 1, prompt: '', boxes: state.boxes})));
    const reparsed = model.parseState(serialized);
    assert.equal(reparsed.boxes[0].face_driving_mode, 'audio_lipsync');
  } finally {
    unregStage();
    unregFace();
  }
});
