import test from 'node:test';
import assert from 'node:assert/strict';
import {installDom} from './fake_dom.mjs';
import {AudioLanes} from '../../web/h3c_audio_lanes.mjs';
import {ReferenceReplacements} from '../../web/h3c_reference_replacements.mjs';
import {captureWindows, sourceOrigin, lockEligibility, validateWindows} from '../../web/h3c_audio_windows.mjs';
import * as tracks from '../../web/h3c_tracks.mjs';
import * as voices from '../../web/h3c_voices.mjs';
import * as dialogue from '../../web/h3c_dialogue.mjs';
import {validateTimedText} from '../../web/h3c_timed_text.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';

installDom();
document.head ??= document.createElement('head');
document.body ??= document.createElement('body');
document.getElementById ??= () => null;
const create = document.createElement;
document.createElement = (tag) => {
  const node = create(tag);
  if (tag === 'audio' || tag === 'video') node.pause = () => { node.paused = true; };
  if (tag === 'dialog') {
    node.showModal ??= () => { node.open = true; };
    node.close ??= () => { node.open = false; };
    node.querySelectorAll ??= () => [];
  }
  node.querySelector ??= (sel) => {
    const target = String(sel).toUpperCase();
    return all(node).slice(1).find((n) => n.tagName === target) ?? null;
  };
  return node;
};
const all = (node) => [node, ...(node.children ?? []).flatMap(all)];

function makeEditor(raw, connectedAudios = []) {
  const state = model.parseState(JSON.stringify(raw));
  const editor = {
    state,
    selected: 0,
    commits: 0,
    host: {
      connected: () => ({images: [], videos: [], video_audios: [], audios: connectedAudios}),
      referenceSources: () => ({images: [], videos: [], video_audios: [], audios: connectedAudios}),
      context: () => 0,
      viewUrl: (file) => `/${file.filename}`,
      uploadAudio: async (file) => ({
        file: {type: 'input', subfolder: 'h3_audio', filename: file.name},
        title: file.name,
        duration: 12,
        peaks: [0.5, 0.8],
      }),
    },
    referenceOptions() { return connectedAudios; },
    commit() { this.commits += 1; },
    inspect() {},
    inspectClip() {},
  };
  return editor;
}

test('uploaded audio lanes allocate from audio4+ and never collide with wired audio1..3 or voice clips', async () => {
  const editor = makeEditor(
    {boxes: [{id: 'a', frames: 96, exact: true}]},
    [{name: 'audio1', title: 'H3StereoStemPacker'}],
  );
  const lanes = new AudioLanes(editor);
  await lanes.addFile({name: 'song.wav'});
  assert.equal(editor.state.audio_clips[0].slot, 'audio4');
  assert.equal(voices.freeVoiceSlot(editor.state), 'audio5');

  // Adding a voice clip on audio5 forces the next uploaded lane to audio6.
  editor.state.voice_clips = [{slot: 'audio5', file: {type: 'input', filename: 'voice.wav'}}];
  await lanes.addFile({name: 'song2.wav'});
  assert.equal(editor.state.audio_clips[1].slot, 'audio6');

  // All audio slot references in state are respected by freeAudioSlot.
  const crowded = model.parseState(JSON.stringify({
    boxes: [{id: 'a', frames: 96, prompt: 'Hear @audio6.'}],
    disabled_refs: ['audio4'],
    reference_replacements: {audio5: {source: 'audio1'}},
    timed_text: {
      version: 1, source_name: 't.json', source_sha256: 'a'.repeat(64),
      enabled: true, audio_slot: 'audio7', sync_audio: true, start: 0, source_start: 0, duration: 5, direction: '',
      cues: [{id: 'c1', start: 0, end: 1, text: 'Hi'}],
    },
    dialogue: {
      version: 1,
      cues: [{id: 'c1', recording: {slot: 'audio8', file: {type: 'input', filename: 'd.wav'}}, start: 0, end: 1, text: 'Hi', portrayal: 'on_screen'}],
      observed: [],
    },
  }));
  assert.equal(voices.freeAudioSlot(crowded), 'audio9');
});

test('dialogue, timed text, timed-text lane picker, and soundtrackSlots handle audio4+ and numeric order', () => {
  const validCue = {
    id: 'c1',
    recording: {slot: 'audio4', file: {type: 'input', filename: 'song.wav'}},
    start: 0,
    end: 2,
    text: 'Hello',
    portrayal: 'on_screen',
  };
  assert.equal(dialogue.cueProblem(validCue), '');
  assert.match(dialogue.cueProblem({...validCue, recording: {...validCue.recording, slot: 'audio0'}}), /audio slot/i);

  const tt = {
    version: 1, source_name: 'lyrics.json', source_sha256: 'b'.repeat(64),
    enabled: true, audio_slot: 'audio4', sync_audio: true, start: 0, source_start: 0, duration: 5, direction: '',
    cues: [{id: 'c1', start: 0, end: 1, text: 'Line'}],
  };
  assert.equal(validateTimedText(tt).audio_slot, 'audio4');
  assert.throws(() => validateTimedText({...tt, audio_slot: 'audio0'}), /audio_slot/);

  const editor = makeEditor({
    boxes: [{id: 'a', frames: 96, exact: true}],
    audio_clips: [
      {slot: 'audio10', title: 'Ten', file: {type: 'input', filename: 'ten.wav'}, start: 0, source_start: 0, duration: 5, source_duration: 5, in_full_video: true},
      {slot: 'audio4', title: 'Four', file: {type: 'input', filename: 'four.wav'}, start: 0, source_start: 0, duration: 5, source_duration: 5, in_full_video: true},
    ],
    timed_text: tt,
  });
  assert.deepEqual(model.soundtrackSlots(editor.state), ['audio4', 'audio10']);

  const lanes = new AudioLanes(editor);
  lanes.renderText();
  const select = all(lanes.textSettings).find((n) => n.getAttribute?.('aria-label') === 'Text audio lane');
  const values = select.children.map((opt) => opt.value);
  assert.ok(values.includes('audio4'), `expected audio4 in ${values}`);
  assert.ok(values.includes('audio10'), `expected audio10 in ${values}`);
  assert.ok(values.indexOf('audio4') < values.indexOf('audio10'));
});

function makeReplacementEditor(raw, pools) {
  const state = model.parseState(JSON.stringify(raw));
  const editor = {
    state,
    selected: 0,
    commits: 0,
    host: {
      connected: () => model.referencePools(state, pools, (file) => `/${file.filename}`),
      referenceSources: () => pools,
      context: () => 0,
      viewUrl: (file) => `/${file.filename}`,
    },
    referenceOptions() {
      const resolved = this.host.connected();
      return [...resolved.images, ...resolved.videos, ...resolved.audios, ...resolved.video_audios];
    },
    commit() { this.commits += 1; },
    renderRefmods() {},
  };
  return editor;
}

test('replacing an audio lane with a wired audio source preserves lane timing, prompts, and box_windows', () => {
  const file = {type: 'input', subfolder: 'h3_audio', filename: 'song.wav'};
  const clip = {slot: 'audio4', title: 'song.wav', file, start: 1, source_start: 5, duration: 8, source_duration: 30};
  const boxes = [{id: 'a', frames: 96, exact: true, prompt: 'Dance to @audio4.'}, {id: 'b', frames: 96, exact: true, cut: true, prompt: 'Hold @audio4.'}];
  clip.box_windows = captureWindows(clip, [{id: 'a', start: 0, duration: 4}, {id: 'b', start: 4, duration: 4}], {file});
  const savedPlacement = structuredClone(clip.box_windows.placement);
  const savedByBox = structuredClone(clip.box_windows.by_box);

  const pools = {
    images: [], videos: [], video_audios: [],
    audios: [
      {name: 'audio1', title: 'H3StereoStemPacker'},
      {name: 'audio4', title: 'song.wav', file: 'song.wav', mediaFile: file},
    ],
  };
  const editor = makeReplacementEditor({boxes, audio_clips: [clip], requires: ['box-audio-windows-1']}, pools);
  const dialog = new ReferenceReplacements(editor);

  dialog.open('audio4');
  assert.match(dialog.message.textContent, /replaces the audio source under @audio4/i);
  const choice = all(dialog.dialog).find((n) => n.tagName === 'BUTTON' && n.dataset?.source === 'audio1');
  assert.ok(choice, 'expected wired @audio1 to appear as a replacement choice for locked @audio4');
  choice.fire('click');

  assert.deepEqual(editor.state.reference_replacements, {audio4: {source: 'audio1'}});
  assert.equal(editor.state.boxes[0].prompt, 'Dance to @audio4.');
  assert.equal(editor.state.boxes[1].prompt, 'Hold @audio4.');
  assert.ok(!(editor.state.disabled_refs ?? []).includes('audio4'));
  const updated = editor.state.audio_clips[0];
  assert.equal(updated.start, 1);
  assert.equal(updated.source_start, 5);
  assert.equal(updated.duration, 8);
  assert.deepEqual(updated.box_windows.placement, savedPlacement);
  assert.deepEqual(updated.box_windows.by_box, savedByBox);
  assert.deepEqual(updated.box_windows.source, {source: 'audio1'});

  dialog.restore('audio4');
  assert.equal(editor.state.reference_replacements, undefined);
  assert.deepEqual(updated.box_windows.placement, savedPlacement);
  assert.deepEqual(updated.box_windows.by_box, savedByBox);
  assert.deepEqual(updated.box_windows.source, {file});
});

test('transitive replacement and restore keep box_windows.source synchronized', () => {
  const file = {type: 'input', subfolder: 'h3_audio', filename: 'song.wav'};
  const clip = {slot: 'audio4', title: 'song.wav', file, start: 0, source_start: 0, duration: 8, source_duration: 30};
  clip.box_windows = captureWindows(clip, [{id: 'a', start: 0, duration: 4}, {id: 'b', start: 4, duration: 4}], {file});
  const pools = {
    images: [], videos: [], video_audios: [],
    audios: [
      {name: 'audio1', title: 'Reactive 1'},
      {name: 'audio2', title: 'Reactive 2'},
      {name: 'audio4', title: 'song.wav', file: 'song.wav', mediaFile: file},
    ],
  };
  const state = model.parseState(JSON.stringify({
    boxes: [{id: 'a', frames: 96, exact: true}, {id: 'b', frames: 96, exact: true, cut: true}],
    audio_clips: [clip],
    requires: ['box-audio-windows-1'],
  }));

  model.setReferenceReplacement(state, 'audio4', {source: 'audio1'}, pools);
  assert.deepEqual(state.audio_clips[0].box_windows.source, sourceOrigin(state, state.audio_clips[0]));
  assert.deepEqual(state.audio_clips[0].box_windows.source, {source: 'audio1'});

  model.setReferenceReplacement(state, 'audio1', {source: 'audio2'}, pools);
  assert.deepEqual(state.audio_clips[0].box_windows.source, {source: 'audio2'});

  model.restoreReferenceReplacement(state, 'audio1');
  assert.deepEqual(state.audio_clips[0].box_windows.source, {source: 'audio1'});

  model.restoreReferenceReplacement(state, 'audio4');
  assert.deepEqual(state.audio_clips[0].box_windows.source, {file});
});

test('box-bound audio lane rejects active audio RefMod replacement', () => {
  const file = {type: 'input', subfolder: 'h3_audio', filename: 'song.wav'};
  const clip = {slot: 'audio4', title: 'song.wav', file, start: 0, source_start: 0, duration: 8, source_duration: 30};
  clip.box_windows = captureWindows(clip, [{id: 'a', start: 0, duration: 4}], {file});
  const pools = {
    images: [], videos: [], video_audios: [],
    audios: [
      {name: 'audio1', title: 'VoiceMod', refmod: true},
      {name: 'audio2', title: 'H3StereoStemPacker'},
      {name: 'audio4', title: 'song.wav', file: 'song.wav', mediaFile: file},
    ],
  };
  const editor = makeReplacementEditor({
    boxes: [{id: 'a', frames: 96, exact: true}],
    audio_clips: [clip],
    refmods: [{slot: 'audio1', name: 'VoiceMod', kind: 'audio', member: -1, strength: 1}],
    requires: ['box-audio-windows-1'],
  }, pools);

  assert.throws(
    () => model.setReferenceReplacement(editor.state, 'audio4', {source: 'audio1'}, pools),
    /cached audio reference/i,
  );

  const dialog = new ReferenceReplacements(editor);
  dialog.open('audio4');
  const sources = all(dialog.dialog)
    .filter((n) => n.tagName === 'BUTTON' && n.dataset?.source)
    .map((n) => n.dataset.source);
  assert.deepEqual(sources, ['audio2']);
});

test('non-lane Replace (images and voice clips) still uses switchReference', () => {
  const imgFile = {type: 'input', filename: 'kira.png'};
  const voiceFile = {type: 'input', filename: 'mara.wav'};
  const pools = {
    images: [
      {name: 'image1', title: 'Load Image'},
      {name: 'image17', title: 'Kira', file: 'kira.png', mediaFile: imgFile},
    ],
    videos: [], video_audios: [],
    audios: [
      {name: 'audio1', title: 'Wired Audio'},
      {name: 'audio5', title: 'Mara voice', file: 'mara.wav', mediaFile: voiceFile},
    ],
  };
  const editor = makeReplacementEditor({
    boxes: [{id: 'a', frames: 96, exact: true, prompt: '@image17 speaks with @audio5.'}],
    pictures: [{slot: 'image17', title: 'Kira', file: imgFile}],
    voice_clips: [{slot: 'audio5', file: voiceFile}],
  }, pools);
  const dialog = new ReferenceReplacements(editor);

  dialog.open('image17');
  all(dialog.dialog).find((n) => n.tagName === 'BUTTON' && n.dataset?.source === 'image1').fire('click');
  assert.equal(editor.state.boxes[0].prompt, '@image1 speaks with @audio5.');
  assert.ok(editor.state.disabled_refs.includes('image17'));
  assert.equal(editor.state.reference_replacements, undefined);

  dialog.open('audio5');
  all(dialog.dialog).find((n) => n.tagName === 'BUTTON' && n.dataset?.source === 'audio1').fire('click');
  assert.equal(editor.state.boxes[0].prompt, '@image1 speaks with @audio1.');
  assert.ok(editor.state.disabled_refs.includes('audio5'));
  assert.equal(editor.state.reference_replacements, undefined);
});

test('sourceOrigin resolves voice_clips replacement to its file (matching backend file_for)', () => {
  const songFile = {type: 'input', subfolder: 'h3_audio', filename: 'song.wav'};
  const voiceFile = {type: 'input', subfolder: 'voices', filename: 'mara.wav'};
  const clip = {slot: 'audio4', title: 'song.wav', file: songFile, start: 0, source_start: 0, duration: 4, source_duration: 10};
  clip.box_windows = captureWindows(clip, [{id: 'a', start: 0, duration: 4}], {file: songFile});
  const pools = {
    images: [], videos: [], video_audios: [],
    audios: [
      {name: 'audio4', title: 'song.wav', file: 'song.wav', mediaFile: songFile},
      {name: 'audio5', title: 'Mara voice', file: 'mara.wav', mediaFile: voiceFile},
    ],
  };
  const state = model.parseState(JSON.stringify({
    boxes: [{id: 'a', frames: 96, exact: true}],
    audio_clips: [clip],
    voice_clips: [{slot: 'audio5', file: voiceFile}],
    requires: ['box-audio-windows-1'],
  }));

  model.setReferenceReplacement(state, 'audio4', {source: 'audio5'}, pools);
  assert.deepEqual(sourceOrigin(state, state.audio_clips[0]), {file: voiceFile});
  assert.deepEqual(state.audio_clips[0].box_windows.source, {file: voiceFile});
});

test('lockEligibility rejects locking an unlocked lane already replaced by an active audio RefMod', () => {
  const songFile = {type: 'input', subfolder: 'h3_audio', filename: 'song.wav'};
  const clip = {slot: 'audio4', title: 'song.wav', file: songFile, start: 0, source_start: 0, duration: 4, source_duration: 10};
  const state = model.parseState(JSON.stringify({
    boxes: [{id: 'a', frames: 96, exact: true}],
    audio_clips: [clip],
    refmods: [{slot: 'audio1', name: 'VoiceMod', kind: 'audio', member: -1, strength: 1}],
    reference_replacements: {audio4: {source: 'audio1'}},
  }));

  const eligibility = lockEligibility(state, state.audio_clips[0]);
  assert.equal(eligibility.ok, false);
  assert.match(eligibility.conflicts.join(' '), /cached audio reference/i);
});

test('deleting a replaced audio lane via Remove audio or removeTrack cleans up reference_replacements', () => {
  const songFile = {type: 'input', subfolder: 'h3_audio', filename: 'song.wav'};
  const editor = makeEditor(
    {
      boxes: [{id: 'a', frames: 96, exact: true}],
      audio_clips: [{slot: 'audio4', title: 'song.wav', file: songFile, start: 0, source_start: 0, duration: 4, source_duration: 10}],
      reference_replacements: {audio4: {source: 'audio1'}},
    },
    [{name: 'audio1', title: 'H3StereoStemPacker'}, {name: 'audio4', title: 'song.wav', file: 'song.wav', mediaFile: songFile}],
  );
  const lanes = new AudioLanes(editor);
  lanes.settings.querySelector = (tag) => all(lanes.settings).find((n) => n.tagName === tag.toUpperCase());
  lanes.renderSettings();
  const removeBtn = all(lanes.settings).find((n) => n.tagName === 'BUTTON' && n.textContent === 'Remove audio');
  removeBtn.fire('click');
  assert.equal(editor.state.audio_clips.length, 0);
  assert.equal(editor.state.reference_replacements, undefined);

  // Track deletion path cleans up reference_replacements and disables the removed uploaded slot.
  const tracked = model.parseState(JSON.stringify({
    boxes: [{id: 'a', frames: 96, exact: true}],
    audio_clips: [{slot: 'audio4', title: 'song.wav', file: songFile, start: 0, source_start: 0, duration: 4, source_duration: 10}],
    reference_replacements: {audio4: {source: 'audio1'}},
  }));
  tracks.enableTracks(tracked);
  const audioTrackId = tracked.audio_clips[0].track;
  tracks.removeTrack(tracked, audioTrackId);
  assert.equal(tracked.audio_clips.length, 0);
  assert.equal(tracked.reference_replacements, undefined);
  assert.ok((tracked.disabled_refs ?? []).includes('audio4'));
});

test('describeBox reports accurate conflict wording for audio clips, audio RefMods, and image RefMods', async () => {
  const songFile = {type: 'input', subfolder: 'h3_audio', filename: 'song.wav'};

  // 1. Uploaded audio clip colliding with a connected audio input (both mentioned and unmentioned active lane).
  const audioConflictState = model.parseState(JSON.stringify({
    boxes: [
      {id: 'a', frames: 96, exact: true, prompt: 'Dance to @audio1.'},
      {id: 'b', frames: 96, exact: true, cut: true, prompt: 'Silent mention with active lane.'},
    ],
    audio_clips: [{slot: 'audio1', title: 'song.wav', file: songFile, start: 0, source_start: 0, duration: 10, source_duration: 10}],
  }));
  const audioConflictMap = {
    images: new Set(),
    audios: new Set(['audio1']),
    videos: new Set(),
    video_audios: new Set(),
    problems: new Map(),
    conflicts: new Map([['audio1', '@audio1 has both a connected audio input and an uploaded audio clip.']]),
  };
  const infoMentioned = model.describeBox(audioConflictState, 0, audioConflictMap, 0);
  assert.deepEqual(infoMentioned.problems, ['@audio1 has both a connected audio input and an uploaded audio clip.']);
  assert.ok(!infoMentioned.problems.some((p) => /image input|RefMod/i.test(p)));

  const infoUnmentioned = model.describeBox(audioConflictState, 1, audioConflictMap, 0);
  assert.deepEqual(infoUnmentioned.problems, ['@audio1 has both a connected audio input and an uploaded audio clip.']);

  // Fallback when caller passes a legacy Set of conflict slot names without detail strings.
  const audioConflictSet = {...audioConflictMap, conflicts: new Set(['audio1'])};
  assert.deepEqual(
    model.describeBox(audioConflictState, 0, audioConflictSet, 0).problems,
    ['@audio1 has both a connected audio input and an uploaded audio clip.'],
  );

  // 2. Audio RefMod colliding with a connected audio input.
  const audioRefmodState = model.parseState(JSON.stringify({
    boxes: [{id: 'a', frames: 96, exact: true, prompt: 'Hear @audio1.'}],
    refmods: [{slot: 'audio1', name: 'VoiceMod', kind: 'audio', member: -1, strength: 1}],
  }));
  assert.deepEqual(
    model.describeBox(audioRefmodState, 0, {...audioConflictMap, conflicts: new Set(['audio1'])}, 0).problems,
    ['@audio1 has both an audio input and a cached reference.'],
  );

  // 3. Visual RefMod colliding with wired image input vs Studio picture.
  const imgRefmodState = model.parseState(JSON.stringify({
    boxes: [{id: 'a', frames: 96, exact: true, prompt: 'Show @image1 and @image17.'}],
    refmods: [
      {slot: 'image1', name: 'Face', kind: 'image', member: -1, strength: 1},
      {slot: 'image17', name: 'Room', kind: 'image', member: -1, strength: 1},
    ],
  }));
  const imgConnected = {
    images: new Set(['image1', 'image17']),
    audios: new Set(),
    videos: new Set(),
    video_audios: new Set(),
    problems: new Map(),
    conflicts: new Set(['image1', 'image17']),
  };
  assert.deepEqual(model.describeBox(imgRefmodState, 0, imgConnected, 0).problems, [
    '@image1 has both an image input and a cached reference.',
    '@image17 has both a Studio picture and a cached reference.',
  ]);

  // 4. TimelineEditor.connectedSets preserves specific conflict strings in a Map.
  const {TimelineEditor} = await import('../../web/h3c_timeline_editor.mjs');
  const sets = TimelineEditor.prototype.connectedSets({
    images: [{name: 'image1', conflict: '@image1 has both an image input and a cached reference.'}],
    audios: [{name: 'audio1', conflict: '@audio1 has both a connected audio input and an uploaded audio clip.'}],
    videos: [],
    video_audios: [],
  });
  assert.ok(sets.conflicts instanceof Map);
  assert.equal(sets.conflicts.get('audio1'), '@audio1 has both a connected audio input and an uploaded audio clip.');
  assert.equal(sets.conflicts.get('image1'), '@image1 has both an image input and a cached reference.');
});

test('missing audio status and loadAudio failure render Missing audio badge and inline Relink audio button while ignoring wired inputs', async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (url) => {
    if (String(url).includes('missing_fetch.wav')) return {ok: false, status: 404};
    return {ok: false, status: 404};
  };
  try {
    const editor = makeEditor(
      {
        boxes: [{id: 'a', frames: 96, exact: true}],
        audio_clips: [
          {
            slot: 'audio4',
            title: 'missing_status.wav',
            file: {type: 'input', subfolder: 'h3_audio', filename: 'missing_status.wav'},
            start: 0,
            source_start: 0,
            duration: 3,
            source_duration: 6,
            peaks: [0.2, 0.5],
          },
          {
            slot: 'audio1',
            title: 'Wired stem',
            start: 0,
            source_start: 0,
            duration: 3,
            source_duration: 6,
          },
          {
            slot: 'audio5',
            title: 'missing_fetch.wav',
            file: {type: 'input', subfolder: 'h3_audio', filename: 'missing_fetch.wav'},
            start: 0,
            source_start: 0,
            duration: 3,
            source_duration: 6,
            peaks: [0.3, 0.6],
          },
        ],
      },
      [{name: 'audio1', title: 'Wired stem'}],
    );
    editor.status = {
      ok: true,
      audio_clips: [
        {slot: 'audio4', status: 'missing', filename: 'missing_status.wav'},
        {slot: 'audio1', status: 'ok'},
        {slot: 'audio5', status: 'ok'},
      ],
    };

    const lanes = new AudioLanes(editor);
    lanes.selected = 'audio4';
    lanes.render(96, 800);

    // Wait for rejected loadAudio(url) microtask on audio5.
    await new Promise((resolve) => setTimeout(resolve, 15));

    const clip4 = all(lanes.lanes).find((n) => n.className?.includes('h3ct-audio-clip') && n.dataset?.audioSlot === 'audio4');
    const clip1 = all(lanes.lanes).find((n) => n.className?.includes('h3ct-audio-clip') && n.dataset?.audioSlot === 'audio1');
    const clip5 = all(lanes.lanes).find((n) => n.className?.includes('h3ct-audio-clip') && n.dataset?.audioSlot === 'audio5');

    assert.ok(clip4, 'expected audio4 lane clip');
    assert.ok(all(clip4).some((n) => n.className === 'h3ct-missing-badge' && n.textContent === 'Missing audio'));
    assert.ok(all(clip4).some((n) => n.className?.includes('h3ct-tile-relink') && n.textContent === 'Relink audio'));

    assert.ok(clip1, 'expected wired audio1 lane clip');
    assert.ok(!all(clip1).some((n) => n.className === 'h3ct-missing-badge'), 'wired audio input must not show missing badge');
    assert.ok(!all(clip1).some((n) => n.className?.includes('h3ct-tile-relink')), 'wired audio input must not show relink button');

    assert.ok(clip5, 'expected audio5 lane clip');
    assert.ok(all(clip5).some((n) => n.className === 'h3ct-missing-badge' && n.textContent === 'Missing audio'));
    assert.ok(all(clip5).some((n) => n.className?.includes('h3ct-tile-relink') && n.textContent === 'Relink audio'));

    // Settings topActions also show Missing audio badge and Relink audio button.
    const settingsBadge = all(lanes.settings).find((n) => n.className === 'h3ct-missing-badge' && n.textContent === 'Missing audio');
    const settingsRelink = all(lanes.settings).find((n) => n.tagName === 'BUTTON' && n.dataset?.audioRelink === 'audio4');
    assert.ok(settingsBadge, 'expected Missing audio badge in renderSettings topActions');
    assert.ok(settingsRelink, 'expected Relink audio button in renderSettings topActions');
    assert.equal(settingsRelink.disabled, false);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test('relinkAudioClip swaps file metadata in place, preserves edits, clears caches, and commits a single undo step', async () => {
  const oldFile = {type: 'input', subfolder: 'h3_audio', filename: 'old_missing.wav'};
  const clip = {
    slot: 'audio4',
    title: 'old_missing.wav',
    file: oldFile,
    start: 1.5,
    source_start: 2.0,
    duration: 4.0,
    source_duration: 10.0,
    peaks: [0.1, 0.2],
    gain_db: -3.5,
    fade_in_sec: 0.4,
    fade_out_sec: 0.6,
    muted: true,
    solo: true,
    volume_keyframes: [{t_sec: 0.5, gain_db: -2}, {t_sec: 3.0, gain_db: 1.5}],
    in_full_video: true,
    locked: true,
    through_bridges: true,
    layer: 'soundscape',
    description: 'Rain on rooftops',
  };
  const boxes = [{id: 'a', frames: 96, exact: true}, {id: 'b', frames: 96, exact: true, cut: true}];
  clip.box_windows = captureWindows(clip, [{id: 'a', start: 0, duration: 4}, {id: 'b', start: 4, duration: 4}], {file: oldFile});

  const editor = makeEditor({
    boxes,
    audio_clips: [clip],
    requires: ['box-audio-windows-1', 'audio-through-bridges-1'],
  });
  let undoSteps = 0;
  const snapshots = [model.serialize(editor.state)];
  editor.host.undoStep = () => { undoSteps += 1; };
  editor.commit = () => {
    editor.commits += 1;
    snapshots.push(model.serialize(editor.state));
  };
  editor.host.uploadAudio = async (file) => ({
    file: {type: 'input', subfolder: 'h3_audio', filename: file.name},
    title: file.name,
    duration: 15.0,
    peaks: [0.9, 0.4, 0.7],
  });
  editor.status = {ok: true, audio_clips: [{slot: 'audio4', status: 'missing', filename: 'old_missing.wav'}]};

  const lanes = new AudioLanes(editor);
  lanes.selected = 'audio4';
  const oldUrl = lanes.sourceUrl(editor.state.audio_clips[0]);
  lanes.beats.set(oldUrl, [0.5, 1.0, 1.5]);
  lanes.failedAudioUrls.add(oldUrl);
  lanes.render(192, 800);

  const ok = await lanes.relinkAudioClip('audio4', {name: 'replacement.wav'});
  assert.equal(ok, true);

  const updated = editor.state.audio_clips[0];
  assert.deepEqual(updated.file, {type: 'input', subfolder: 'h3_audio', filename: 'replacement.wav'});
  assert.equal(updated.title, 'replacement.wav');
  assert.equal(updated.source_duration, 15.0);
  assert.deepEqual(updated.peaks, [0.9, 0.4, 0.7]);

  // All preserved edits remain intact.
  assert.equal(updated.start, 1.5);
  assert.equal(updated.source_start, 2.0);
  assert.equal(updated.duration, 4.0);
  assert.equal(updated.gain_db, -3.5);
  assert.equal(updated.fade_in_sec, 0.4);
  assert.equal(updated.fade_out_sec, 0.6);
  assert.equal(updated.muted, true);
  assert.equal(updated.solo, true);
  assert.deepEqual(updated.volume_keyframes, [{t_sec: 0.5, gain_db: -2}, {t_sec: 3.0, gain_db: 1.5}]);
  assert.equal(updated.in_full_video, true);
  assert.equal(updated.locked, true);
  assert.equal(updated.through_bridges, true);
  assert.equal(updated.layer, 'soundscape');
  assert.equal(updated.description, 'Rain on rooftops');
  assert.deepEqual(updated.box_windows.source, {file: updated.file});
  assert.doesNotThrow(() => validateWindows(updated, [{id: 'a', start: 0, duration: 4}, {id: 'b', start: 4, duration: 4}], sourceOrigin(editor.state, updated)));

  // Old beat cache and missing state cleared.
  assert.equal(lanes.beats.has(oldUrl), false);
  assert.equal(lanes.isClipMissing(updated), false);

  // Single undo step (before + after boundary = 2 undoStep calls, 1 commit).
  assert.equal(editor.commits, 1);
  assert.equal(undoSteps, 2);
  assert.equal(snapshots.length, 2);

  // Simulating one Undo restores the prior clip metadata and re-surfaces missing status.
  editor.state = model.parseState(snapshots[0]);
  assert.equal(editor.state.audio_clips[0].file.filename, 'old_missing.wav');
  assert.equal(lanes.isClipMissing(editor.state.audio_clips[0]), true);
});

test('relinkAudioClip clamps shorter replacement audio and box_windows without deleting lock mapping', async () => {
  const oldFile = {type: 'input', subfolder: 'h3_audio', filename: 'long.wav'};
  const clip = {
    slot: 'audio4',
    title: 'long.wav',
    file: oldFile,
    start: 0,
    source_start: 2.0,
    duration: 8.0,
    source_duration: 20.0,
    fade_in_sec: 2.0,
    fade_out_sec: 2.5,
    volume_keyframes: [{t_sec: 0.5, gain_db: -1}, {t_sec: 2.5, gain_db: 2}, {t_sec: 6.5, gain_db: -4}],
  };
  const boxes = [{id: 'a', frames: 96, exact: true}, {id: 'b', frames: 96, exact: true, cut: true}];
  const spans = [{id: 'a', start: 0, duration: 4}, {id: 'b', start: 4, duration: 4}];
  clip.box_windows = captureWindows(clip, spans, {file: oldFile});

  const editor = makeEditor({
    boxes,
    audio_clips: [clip],
    requires: ['box-audio-windows-1'],
  });
  editor.host.uploadAudio = async (file) => ({
    file: {type: 'input', subfolder: 'h3_audio', filename: file.name},
    title: file.name,
    duration: 5.0, // shorter than source_start (2.0) + duration (8.0) = 10.0
    peaks: [0.5],
  });

  const lanes = new AudioLanes(editor);
  const ok = await lanes.relinkAudioClip('audio4', {name: 'short.wav'});
  assert.equal(ok, true);

  const updated = editor.state.audio_clips[0];
  assert.equal(updated.source_start, 2.0);
  assert.equal(updated.duration, 3.0);
  assert.ok((updated.fade_in_sec ?? 0) + (updated.fade_out_sec ?? 0) <= updated.duration + 1e-6);
  assert.deepEqual(updated.volume_keyframes.map((kf) => kf.t_sec), [0.5, 2.5]);
  assert.ok(updated.box_windows, 'box_windows lock mapping must be preserved');
  assert.deepEqual(updated.box_windows.placement, {start: 0, source_start: 2.0, duration: 3.0});
  assert.equal(updated.box_windows.by_box.a.source_start, 2.0);
  assert.equal(updated.box_windows.by_box.a.duration, 3.0);
  assert.equal(updated.box_windows.by_box.b, undefined);
  assert.doesNotThrow(() => validateWindows(updated, spans, sourceOrigin(editor.state, updated)));
});

test('relinkAudioClip respects locked audio track, read-only mode, and aborts if state or clip changes during upload', async () => {
  const toasts = [];
  let uploadCalls = 0;
  const editor = makeEditor({
    tracks: [
      {id: 'v1', type: 'video', name: 'V1'},
      {id: 'a1', type: 'audio', name: 'A1', locked: true},
    ],
    boxes: [{id: 'b1', frames: 96, exact: true, track: 'v1', start: 0}],
    audio_clips: [{
      slot: 'audio4',
      track: 'a1',
      title: 'missing.wav',
      file: {type: 'input', subfolder: 'h3_audio', filename: 'missing.wav'},
      start: 0,
      source_start: 0,
      duration: 3,
      source_duration: 6,
    }],
  });
  editor.status = {ok: true, audio_clips: [{slot: 'audio4', status: 'missing'}]};
  editor.host.showToast = (msg) => toasts.push(msg);
  editor.host.uploadAudio = async (file) => {
    uploadCalls += 1;
    return {file: {type: 'input', subfolder: 'h3_audio', filename: file.name}, title: file.name, duration: 8, peaks: [0.5]};
  };

  const lanes = new AudioLanes(editor);
  lanes.selected = 'audio4';
  lanes.render(96, 800);

  // Locked track hides inline relink button on bar and disables settings button.
  assert.equal(all(lanes.lanes).some((n) => n.className?.includes('h3ct-tile-relink')), false);
  const lockedBtn = all(lanes.settings).find((n) => n.tagName === 'BUTTON' && n.dataset?.audioRelink === 'audio4');
  assert.ok(lockedBtn);
  assert.equal(lockedBtn.disabled, true);
  assert.equal(await lanes.relinkAudioClip('audio4', {name: 'new.wav'}), false);
  assert.equal(uploadCalls, 0);
  assert.equal(toasts.length, 1);

  // Unlock track, test read-only guard.
  editor.state.tracks[1].locked = false;
  editor.readOnly = ['future-feature-1'];
  assert.equal(await lanes.relinkAudioClip('audio4', {name: 'new.wav'}), false);
  assert.equal(uploadCalls, 0);
  editor.readOnly = [];

  // Project state changes during async uploadAudio -> abort without mutating state.
  let resolveUpload;
  editor.host.uploadAudio = () => new Promise((resolve) => { resolveUpload = resolve; });
  const pendingRelink = lanes.relinkAudioClip('audio4', {name: 'new.wav'});
  const originalState = editor.state;
  editor.state = model.parseState(JSON.stringify({boxes: [{id: 'other', frames: 48, exact: true}]}));
  resolveUpload({file: {type: 'input', subfolder: 'h3_audio', filename: 'new.wav'}, title: 'new.wav', duration: 8, peaks: [0.5]});
  assert.equal(await pendingRelink, false);
  assert.equal(originalState.audio_clips[0].file.filename, 'missing.wav');
  assert.equal(editor.commits, 0);

  // Clip deleted during async uploadAudio -> abort without mutating state.
  editor.state = originalState;
  const pendingDelete = lanes.relinkAudioClip('audio4', {name: 'new2.wav'});
  editor.state.audio_clips = [];
  resolveUpload({file: {type: 'input', subfolder: 'h3_audio', filename: 'new2.wav'}, title: 'new2.wav', duration: 8, peaks: [0.5]});
  assert.equal(await pendingDelete, false);
  assert.equal(editor.state.audio_clips.length, 0);
  assert.equal(editor.commits, 0);
});

test('relinkAudioClip shifts box_windows.by_box when curSourceStart >= newDuration instead of emptying it', async () => {
  const oldFile = {type: 'input', subfolder: 'h3_audio', filename: 'long_offset.wav'};
  const clip = {
    slot: 'audio4',
    title: 'long_offset.wav',
    file: oldFile,
    start: 0,
    source_start: 10.0,
    duration: 8.0,
    source_duration: 24.0,
  };
  const boxes = [{id: 'a', frames: 96, exact: true}, {id: 'b', frames: 96, exact: true, cut: true}];
  const spans = [{id: 'a', start: 0, duration: 4}, {id: 'b', start: 4, duration: 4}];
  clip.box_windows = captureWindows(clip, spans, {file: oldFile});

  const editor = makeEditor({
    boxes,
    audio_clips: [clip],
    requires: ['box-audio-windows-1'],
  });
  editor.host.uploadAudio = async (file) => ({
    file: {type: 'input', subfolder: 'h3_audio', filename: file.name},
    title: file.name,
    duration: 6.0, // shorter than curSourceStart (10.0)
    peaks: [0.4, 0.7],
  });

  const lanes = new AudioLanes(editor);
  const ok = await lanes.relinkAudioClip('audio4', {name: 'shorter.wav'});
  assert.equal(ok, true);

  const updated = editor.state.audio_clips[0];
  assert.equal(updated.source_start, 0);
  assert.equal(updated.duration, 6.0);
  assert.ok(updated.box_windows, 'box_windows must be preserved');
  assert.deepEqual(updated.box_windows.placement, {start: 0, source_start: 0, duration: 6.0});
  assert.equal(updated.box_windows.by_box.a.source_start, 0);
  assert.equal(updated.box_windows.by_box.a.duration, 4.0);
  assert.equal(updated.box_windows.by_box.a.offset, 0);
  assert.equal(updated.box_windows.by_box.b.source_start, 4.0);
  assert.equal(updated.box_windows.by_box.b.duration, 2.0);
  assert.equal(updated.box_windows.by_box.b.offset, 0);
  assert.doesNotThrow(() => validateWindows(updated, spans, sourceOrigin(editor.state, updated)));
});

test('AudioLanes handles disabled_refs, statusEntry.filename mismatch, !isMissing loadAudio gating, handleKey, and invalid upload file shape', async () => {
  const originalFetch = globalThis.fetch;
  const fetchedUrls = [];
  globalThis.fetch = async (url) => {
    fetchedUrls.push(String(url));
    return {ok: false, status: 404};
  };
  try {
    const editor = makeEditor({
      boxes: [{id: 'a', frames: 96, exact: true}],
      disabled_refs: ['audio5'],
      audio_clips: [
        {
          slot: 'audio4',
          title: 'missing_gated.wav',
          file: {type: 'input', subfolder: 'h3_audio', filename: 'missing_gated.wav'},
          start: 0,
          source_start: 0,
          duration: 3,
          source_duration: 6,
        },
        {
          slot: 'audio5',
          title: 'disabled_missing.wav',
          file: {type: 'input', subfolder: 'h3_audio', filename: 'disabled_missing.wav'},
          start: 0,
          source_start: 0,
          duration: 3,
          source_duration: 6,
        },
      ],
    });
    editor.status = {
      ok: true,
      audio_clips: [
        {slot: 'audio4', status: 'missing', filename: 'missing_gated.wav'},
        {slot: 'audio5', status: 'disabled'},
      ],
    };

    const lanes = new AudioLanes(editor);
    lanes.selected = 'audio4';
    lanes.render(96, 800);

    // Disabled audio5 is never reported missing.
    assert.equal(lanes.isClipMissing(editor.state.audio_clips[1]), false);
    // Backend-reported missing audio4 does not trigger a redundant loadAudio(url) fetch.
    assert.equal(fetchedUrls.some((u) => u.includes('missing_gated.wav')), false);

    // Relink buttons carry dataset.handleKey for focus preservation across polls.
    const laneRelink = all(lanes.lanes).find((n) => n.tagName === 'BUTTON' && n.dataset?.audioRelink === 'audio4');
    const settingsRelink = all(lanes.settings).find((n) => n.tagName === 'BUTTON' && n.dataset?.audioRelink === 'audio4');
    assert.equal(laneRelink?.dataset?.handleKey, 'audio-relink-audio4');
    assert.equal(settingsRelink?.dataset?.handleKey, 'audio-settings-relink-audio4');

    // Invalid source.file shape is rejected cleanly without mutating clip.
    editor.host.uploadAudio = async () => ({file: {}, duration: 5.0});
    assert.equal(await lanes.relinkAudioClip('audio4', {name: 'bad.wav'}), false);
    assert.equal(editor.state.audio_clips[0].file.filename, 'missing_gated.wav');

    // Valid relink masks stale backend missing status for old filename,
    // but does NOT mask backend missing status if backend reports the new filename itself as missing.
    editor.host.uploadAudio = async (file) => ({
      file: {type: 'input', subfolder: 'h3_audio', filename: file.name},
      title: file.name,
      duration: 5.0,
      peaks: [0.5],
    });
    assert.equal(await lanes.relinkAudioClip('audio4', {name: 'relinked_missing.wav'}), true);
    assert.equal(lanes.isClipMissing(editor.state.audio_clips[0]), false, 'stale old filename status should be masked');

    editor.status = {
      ok: true,
      audio_clips: [{slot: 'audio4', status: 'missing', filename: 'relinked_missing.wav'}],
    };
    assert.equal(lanes.isClipMissing(editor.state.audio_clips[0]), true, 'new filename reported missing must not be masked');
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test('ExpandedTimeline renders missing-audio badge, inline relink button, and records 404 loadAudio failures', async () => {
  const originalFetch = globalThis.fetch;
  const fetchedUrls = [];
  globalThis.fetch = async (url) => {
    fetchedUrls.push(String(url));
    return {ok: false, status: 404};
  };
  try {
    const editor = makeEditor({
      tracks: [
        {id: 'v1', type: 'video', name: 'V1'},
        {id: 'a1', type: 'audio', name: 'A1'},
        {id: 'a2', type: 'audio', name: 'A2', locked: true},
      ],
      boxes: [{id: 'b1', frames: 96, exact: true, track: 'v1', start: 0}],
      audio_clips: [
        {
          slot: 'audio4',
          track: 'a1',
          title: 'et_missing_status.wav',
          file: {type: 'input', subfolder: 'h3_audio', filename: 'et_missing_status.wav'},
          start: 0,
          source_start: 0,
          duration: 3,
          source_duration: 6,
          peaks: [0.2, 0.4],
        },
        {
          slot: 'audio5',
          track: 'a1',
          title: 'et_missing_fetch.wav',
          file: {type: 'input', subfolder: 'h3_audio', filename: 'et_missing_fetch.wav'},
          start: 0,
          source_start: 0,
          duration: 3,
          source_duration: 6,
          peaks: [0.3, 0.6],
        },
        {
          slot: 'audio6',
          track: 'a2',
          title: 'et_locked_missing.wav',
          file: {type: 'input', subfolder: 'h3_audio', filename: 'et_locked_missing.wav'},
          start: 0,
          source_start: 0,
          duration: 3,
          source_duration: 6,
          peaks: [0.2, 0.3],
        },
      ],
    });
    editor.status = {
      ok: true,
      audio_clips: [
        {slot: 'audio4', status: 'missing', filename: 'et_missing_status.wav'},
        {slot: 'audio5', status: 'ok'},
        {slot: 'audio6', status: 'missing', filename: 'et_locked_missing.wav'},
      ],
    };
    editor.statusById = new Map();
    editor.selected = 0;
    editor.select = () => {};
    editor.audioLanes = new AudioLanes(editor);

    const {ExpandedTimeline} = await import('../../web/h3c_expanded_timeline.mjs');
    const et = new ExpandedTimeline(editor);
    et.active = true;
    et.render();

    // Wait for rejected loadAudio(url) on audio5.
    await new Promise((resolve) => setTimeout(resolve, 15));

    // audio4 was already marked missing by backend, so ExpandedTimeline must not fetch it.
    assert.equal(fetchedUrls.some((u) => u.includes('et_missing_status.wav')), false);
    // audio5 failed 404 fetch and was recorded in audioLanes.failedAudioUrls.
    const url5 = editor.audioLanes.sourceUrl(editor.state.audio_clips[1]);
    assert.equal(editor.audioLanes.failedAudioUrls.has(url5), true);

    const clip4 = all(et.audioTrack).find((n) => n.className?.includes('h3cet-audio-clip') && n.dataset?.audioSlot === 'audio4');
    const clip5 = all(et.audioTrack).find((n) => n.className?.includes('h3cet-audio-clip') && n.dataset?.audioSlot === 'audio5');
    const clip6 = all(et.audioTrack).find((n) => n.className?.includes('h3cet-audio-clip') && n.dataset?.audioSlot === 'audio6');

    assert.ok(clip4?.classList?.contains('missing'), 'audio4 bar must have .missing class');
    assert.ok(all(clip4).some((n) => n.className?.includes('h3cet-thumb-badge') && n.textContent === 'Missing audio'));
    const relink4 = all(clip4).find((n) => n.tagName === 'BUTTON' && n.dataset?.audioRelink === 'audio4');
    assert.ok(relink4, 'audio4 bar must render inline Relink audio button');
    assert.equal(relink4.dataset.handleKey, 'expanded-audio-relink-audio4');

    assert.ok(clip5?.classList?.contains('missing'), 'audio5 bar must have .missing class after 404');
    assert.ok(all(clip5).some((n) => n.tagName === 'BUTTON' && n.dataset?.audioRelink === 'audio5'));

    // Locked audio track a2 shows missing badge but hides inline relink button.
    assert.ok(clip6?.classList?.contains('missing'), 'locked audio6 bar must still have .missing class');
    assert.ok(all(clip6).some((n) => n.className?.includes('h3cet-thumb-badge') && n.textContent === 'Missing audio'));
    assert.equal(all(clip6).some((n) => n.tagName === 'BUTTON' && n.dataset?.audioRelink === 'audio6'), false);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test('relinkAudioClip renders disabled Relinking… state during upload, toasts errors/aborts, and restores buttons in finally', async () => {
  const toasts = [];
  const editor = makeEditor({
    tracks: [
      {id: 'v1', type: 'video', name: 'V1'},
      {id: 'a1', type: 'audio', name: 'A1'},
    ],
    boxes: [{id: 'b1', frames: 96, exact: true, track: 'v1', start: 0}],
    audio_clips: [{
      slot: 'audio4',
      track: 'a1',
      title: 'missing_busy.wav',
      file: {type: 'input', subfolder: 'h3_audio', filename: 'missing_busy.wav'},
      start: 0,
      source_start: 0,
      duration: 3,
      source_duration: 6,
      peaks: [0.2, 0.4],
    }],
  });
  editor.status = {
    ok: true,
    audio_clips: [{slot: 'audio4', status: 'missing', filename: 'missing_busy.wav'}],
  };
  editor.statusById = new Map();
  editor.selected = 0;
  editor.select = () => {};
  editor.trackEditor = {message: {textContent: ''}};
  editor.host.showToast = (msg) => toasts.push(msg);

  const lanes = new AudioLanes(editor);
  editor.audioLanes = lanes;
  lanes.selected = 'audio4';

  const {ExpandedTimeline} = await import('../../web/h3c_expanded_timeline.mjs');
  const et = new ExpandedTimeline(editor);
  editor.expandedTimeline = et;
  et.active = true;

  let resolveUpload;
  let rejectUpload;
  editor.host.uploadAudio = () => new Promise((resolve, reject) => {
    resolveUpload = resolve;
    rejectUpload = reject;
  });

  lanes.render(96, 800);
  et.render();

  const getLaneRelinkBtn = () => all(lanes.lanes).find((n) => n.tagName === 'BUTTON' && n.dataset?.audioRelink === 'audio4');
  const getSettingsRelinkBtn = () => all(lanes.settings).find((n) => n.tagName === 'BUTTON' && n.dataset?.audioRelink === 'audio4');
  const getEtRelinkBtn = () => all(et.audioTrack).find((n) => n.tagName === 'BUTTON' && n.dataset?.audioRelink === 'audio4');

  // Initial state: enabled Relink audio buttons everywhere.
  assert.equal(getLaneRelinkBtn()?.textContent, 'Relink audio');
  assert.equal(getLaneRelinkBtn()?.disabled, false);
  assert.equal(getSettingsRelinkBtn()?.textContent, 'Relink audio');
  assert.equal(getSettingsRelinkBtn()?.disabled, false);
  assert.equal(getEtRelinkBtn()?.textContent, 'Relink audio');
  assert.equal(getEtRelinkBtn()?.disabled, false);

  // 1. Start upload -> all three surfaces immediately render disabled Relinking… button.
  const pendingReject = lanes.relinkAudioClip('audio4', {name: 'broken.wav'});
  assert.equal(lanes.busy, true);
  assert.equal(lanes.relinkingSlot, 'audio4');
  assert.equal(getLaneRelinkBtn()?.textContent, 'Relinking…');
  assert.equal(getLaneRelinkBtn()?.disabled, true);
  assert.equal(getSettingsRelinkBtn()?.textContent, 'Relinking…');
  assert.equal(getSettingsRelinkBtn()?.disabled, true);
  assert.equal(getEtRelinkBtn()?.textContent, 'Relinking…');
  assert.equal(getEtRelinkBtn()?.disabled, true);

  // Reject upload -> error is toasted and written to messages, and finally restores enabled buttons.
  rejectUpload(new Error('Upload timed out'));
  assert.equal(await pendingReject, false);
  assert.equal(lanes.busy, false);
  assert.equal(lanes.relinkingSlot, null);
  assert.equal(lanes.message.textContent, 'Upload timed out');
  assert.equal(editor.trackEditor.message.textContent, 'Upload timed out');
  assert.equal(toasts.at(-1), 'Upload timed out');
  assert.equal(getLaneRelinkBtn()?.textContent, 'Relink audio');
  assert.equal(getLaneRelinkBtn()?.disabled, false);
  assert.equal(getSettingsRelinkBtn()?.textContent, 'Relink audio');
  assert.equal(getSettingsRelinkBtn()?.disabled, false);
  assert.equal(getEtRelinkBtn()?.textContent, 'Relink audio');
  assert.equal(getEtRelinkBtn()?.disabled, false);

  // 2. Invalid upload payload -> toasts validation error and restores buttons.
  const pendingInvalid = lanes.relinkAudioClip('audio4', {name: 'empty.wav'});
  assert.equal(getEtRelinkBtn()?.textContent, 'Relinking…');
  assert.equal(getEtRelinkBtn()?.disabled, true);
  resolveUpload({file: {}, duration: 0});
  assert.equal(await pendingInvalid, false);
  assert.equal(lanes.message.textContent, 'This file has no playable audio.');
  assert.equal(editor.trackEditor.message.textContent, 'This file has no playable audio.');
  assert.equal(toasts.at(-1), 'This file has no playable audio.');
  assert.equal(getLaneRelinkBtn()?.textContent, 'Relink audio');
  assert.equal(getLaneRelinkBtn()?.disabled, false);
  assert.equal(getSettingsRelinkBtn()?.textContent, 'Relink audio');
  assert.equal(getSettingsRelinkBtn()?.disabled, false);
  assert.equal(getEtRelinkBtn()?.textContent, 'Relink audio');
  assert.equal(getEtRelinkBtn()?.disabled, false);

  // 3. Inactive ExpandedTimeline is not redrawn when relinking.
  et.active = false;
  let etRenderCalls = 0;
  const origEtRender = et.render.bind(et);
  et.render = (...args) => {
    etRenderCalls += 1;
    return origEtRender(...args);
  };
  const pendingInactive = lanes.relinkAudioClip('audio4', {name: 'inactive.wav'});
  resolveUpload({file: {}, duration: 0});
  assert.equal(await pendingInactive, false);
  assert.equal(etRenderCalls, 0);

  // 4. Mid-upload project state change -> toasts abort message and redraws active ExpandedTimeline in finally.
  et.active = true;
  etRenderCalls = 0;
  const originalState = editor.state;
  const pendingStateChange = lanes.relinkAudioClip('audio4', {name: 'changed.wav'});
  assert.equal(etRenderCalls, 1, 'active ExpandedTimeline renders busy state before upload');
  editor.state = model.parseState(JSON.stringify({boxes: [{id: 'other', frames: 48, exact: true}]}));
  resolveUpload({file: {type: 'input', subfolder: 'h3_audio', filename: 'changed.wav'}, title: 'changed.wav', duration: 8, peaks: [0.5]});
  assert.equal(await pendingStateChange, false);
  assert.equal(lanes.busy, false);
  assert.equal(lanes.relinkingSlot, null);
  assert.equal(toasts.at(-1), 'The project changed while relinking audio; try again.');
  assert.equal(etRenderCalls, 2, 'active ExpandedTimeline redraws in finally after project change');

  // 5. Mid-upload clip removal -> toasts abort message and redraws active ExpandedTimeline in finally.
  editor.state = originalState;
  etRenderCalls = 0;
  const pendingClipRemoved = lanes.relinkAudioClip('audio4', {name: 'removed.wav'});
  assert.equal(etRenderCalls, 1);
  editor.state.audio_clips = [];
  resolveUpload({file: {type: 'input', subfolder: 'h3_audio', filename: 'removed.wav'}, title: 'removed.wav', duration: 8, peaks: [0.5]});
  assert.equal(await pendingClipRemoved, false);
  assert.equal(lanes.busy, false);
  assert.equal(lanes.relinkingSlot, null);
  assert.equal(toasts.at(-1), 'The audio clip was removed while relinking.');
  assert.equal(etRenderCalls, 2, 'active ExpandedTimeline redraws in finally after clip removal');
});



