import test from 'node:test';
import assert from 'node:assert/strict';
import {installDom} from './fake_dom.mjs';
import {AudioLanes} from '../../web/h3c_audio_lanes.mjs';
import {ReferenceReplacements} from '../../web/h3c_reference_replacements.mjs';
import {captureWindows, sourceOrigin, lockEligibility} from '../../web/h3c_audio_windows.mjs';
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
