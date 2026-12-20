// Voice clips: sound files uploaded into the Timeline for a character's voice, in slots numbered after the node's
// three wired audio inputs. The Cast page gives each to a character, the Studio lists them among the audio
// references, and the node sends a clip whole to H3 in each box where its character speaks.
import * as model from './h3c_timeline_model.mjs?v=082b3a29efab';

export const LONG_CLIP_SECONDS = 30;
const FIRST_SLOT = 4;

// The first slot from audio4 up that no audio lane, voice clip, or Timeline reference names (prompts, replacements,
// character voice clips, timed text, dialogue, or RefMods), so uploaded lanes and voices never collide with wired
// audio1..3 or each other.
export function freeAudioSlot(state) {
  const used = new Set([
    ...(state.audio_clips ?? []).map((clip) => clip.slot),
    ...(state.voice_clips ?? []).map((clip) => clip.slot),
    ...(state.disabled_refs ?? []),
    ...Object.keys(state.reference_replacements ?? {}),
    ...Object.values(state.reference_replacements ?? {}).map((item) => item?.source).filter(Boolean),
    ...(state.refmods ?? []).map((ref) => ref.slot),
  ]);
  for (const text of [state.prompt, ...(state.boxes ?? []).map((box) => box.prompt), ...(state.bridges ?? []).map((bridge) => bridge.prompt)]) {
    if (typeof text === 'string') for (const {name} of model.mentions(text)) used.add(name);
  }
  for (const entity of state.bible?.entities ?? []) if (entity.voice_clip) used.add(entity.voice_clip);
  if (state.timed_text?.audio_slot) used.add(state.timed_text.audio_slot);
  for (const lane of state.text_lanes ?? []) if (lane.attachment?.audio_slot) used.add(lane.attachment.audio_slot);
  for (const cue of state.dialogue?.cues ?? []) if (cue.recording?.slot) used.add(cue.recording.slot);
  let number = FIRST_SLOT;
  while (used.has(`audio${number}`)) number += 1;
  return `audio${number}`;
}

export function freeVoiceSlot(state) {
  return freeAudioSlot(state);
}

// `entity` with its voice set to the trimmed `text`, or without `voice` when `text` is empty.
export function withVoice(entity, text) {
  const {voice, ...rest} = structuredClone(entity);
  const value = text.trim();
  return value ? {...rest, voice: value} : rest;
}

export function voiceClipOf(state, entity) {
  return (entity?.voice_clip && state.voice_clips?.find((clip) => clip.slot === entity.voice_clip)) || null;
}

export function setVoiceClip(state, slot, file) {
  state.voice_clips ??= [];
  const clip = state.voice_clips.find((item) => item.slot === slot);
  if (clip) clip.file = structuredClone(file);
  else state.voice_clips.push({slot, file: structuredClone(file)});
}

export function dropVoiceClip(state, slot) {
  state.voice_clips = (state.voice_clips ?? []).filter((clip) => clip.slot !== slot);
  if (state.disabled_refs) state.disabled_refs = state.disabled_refs.filter((name) => name !== slot);
}

// The clips as audio references, each titled by the character whose voice it is, or by its file name.
export function voiceRefs(state) {
  const owners = new Map((state.bible?.entities ?? []).filter((entity) => entity.voice_clip)
    .map((entity) => [entity.voice_clip, entity.name]));
  return (state.voice_clips ?? []).map((clip) => ({name: clip.slot,
    title: owners.has(clip.slot) ? `${owners.get(clip.slot)}’s voice` : clip.file.filename,
    file: clip.file.filename, mediaFile: clip.file}));
}
