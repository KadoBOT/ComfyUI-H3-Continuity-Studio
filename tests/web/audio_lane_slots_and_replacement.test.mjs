import test from 'node:test';
import assert from 'node:assert/strict';
import {installDom} from './fake_dom.mjs';
import {AudioLanes} from '../../web/h3c_audio_lanes.mjs';
import * as voices from '../../web/h3c_voices.mjs';
import * as dialogue from '../../web/h3c_dialogue.mjs';
import {validateTimedText} from '../../web/h3c_timed_text.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';

installDom();
const create = document.createElement;
document.createElement = (tag) => {
  const node = create(tag);
  if (tag === 'audio') node.pause = () => { node.paused = true; };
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
