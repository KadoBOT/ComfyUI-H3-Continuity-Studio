// What Canvas draws for a film: clip cards on a line, the joins and bridges between them, the videos stacked under a
// clip that has several, the piece of each sound a clip hears, the cards plugged into clips, the wires, and the same
// film as rows for a phone. Nothing here touches the page, and nothing here is saved: all of it is read from what the
// film already says.
import * as model from './h3c_timeline_model.mjs?v=1d09bac72502';
import { promptSections } from './h3c_prompt_sections.mjs?v=1f35473e5668';
import * as tracks from './h3c_tracks.mjs?v=b9e1a5596ac8';
import { scheduleFor } from './h3c_cast_links.mjs?v=b16c22762122';
import { onScreenBars } from './h3c_layers.mjs?v=1d09bac72502';
import { captureWindows, resolveWindows } from './h3c_audio_windows.mjs?v=4d2abe5f802e';

// Canvas's words for the joins. The guide names Classic's words beside them.
export const JOIN_WORDS = {continue: 'Extend', cut: 'Cut', new_scene: 'New scene', transition: 'Transition'};
export const JOIN_HELP = {
  continue: 'Carries straight on from the clip before, as one unbroken shot.',
  cut: 'The same moment and place, seen from a new camera position.',
  new_scene: 'A different time or place. Nothing carries over.',
  transition: 'Carries on like Extend, and asks the story writer to stage a move into a new shot.',
};
// The joins a new clip can start with.
export const BOARD_JOINS = ['continue', 'cut', 'new_scene'];

// A note written in Classic's words, in Canvas's: clips are generated, not boxes rendered.
export function canvasWords(note) {
  const text = String(note ?? '').trim()
    .replace(/\bbox(es)?\b/gi, (word, many) => `${word[0] === 'B' ? 'Clip' : 'clip'}${many ? 's' : ''}`)
    .replace(/\brender(s|ed|ing)?\b/gi, (word, end) => `${word[0] === 'R' ? 'G' : 'g'}enerat${end === 'ing' ? 'ing' : end === 'ed' ? 'ed' : end === 's' ? 'es' : 'e'}`);
  if (!text) return '';
  return `${text[0].toUpperCase()}${text.slice(1)}${/[.!?]$/.test(text) ? '' : '.'}`;
}

// Why a bridge cannot be added into a clip, from the film core's bridgeCheck, or ''.
export function bridgeBlockText(check) {
  if (!check?.why) return '';
  if (check.why === 'join') return 'A bridge goes into a Cut or a New scene.';
  if (check.why === 'wait') return 'Give it a moment: the film is still being checked.';
  if (check.why === 'locked') return 'A locked recording keeps its place, so a bridge here replaces footage instead of adding time. That is set up in Classic.';
  if (check.why === 'clips') return `Generate ${check.clips.map((number) => `clip ${number}`).join(' and ')} first.`;
  return canvasWords(check.problem);
}

// What the bridge into a clip is doing, from its status item: {state: 'ready' | 'waiting' | 'problem' | 'done', text}.
function bridgeState(item) {
  if (item?.status === 'done') return {state: 'done', text: `Generated, ${item.video?.frames ?? '?'} frames.`};
  if (item?.status === 'problem') return {state: 'problem', text: canvasWords(item.note)};
  if (item?.status === 'waiting') return {state: 'waiting', text: canvasWords(item.note)};
  return {state: 'ready', text: item?.note ? `Needs generating: ${canvasWords(item.note)}` : 'Not generated yet. Until then the join plays as a cut.'};
}

export const CLIP = {w: 208, h: 236, gap: 104};
export const CARD = {w: 176, h: 56, gap: 16};
// A bridge's card on the line, and the room the line makes for it: the join's label, the card, a short run of line.
export const BRIDGE = {w: 148, h: 136, before: 72, after: 40};
// One of a clip's other videos, stacked under it; `rise` is the room above the first for the switch's label.
export const STACK = {h: 176, gap: 14, rise: 44};
// The piece of a sound a clip hears, docked under the clip.
export const CHUNK = {h: 26};
const PAD = 32;
const LINE_Y = CARD.h + 72;
const SHELF_GAP = 48;
const END_CAP = 44;
const WAVE_BARS = 40;
// How far below a clip card's top the line of joins runs: through the middle of its picture.
export const JOIN_RISE = 88;
const JOIN_Y = LINE_Y + JOIN_RISE;

const STATE_LABELS = {empty: 'Not written yet', ready: 'Not generated yet', generating: 'Generating…', done: 'Done',
  outdated: 'Out of date', waiting: 'Waiting', problem: 'Needs a look'};
const SOUND_WORDS = {music: 'Music', soundscape: 'Soundscape', shot: 'Voice or shot sound'};
const FADE_WORDS = {0: 'hard cut', 6: 'quick fade', 12: 'soft fade'};

// Seconds as m:ss.
export function clock(seconds) {
  const whole = Math.max(0, Math.floor(Number(seconds) || 0));
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, '0')}`;
}

const share = (value) => Math.round(value * 1000) / 1000;
const listed = (words) => (words.length > 1 ? `${words.slice(0, -1).join(', ')} and ${words.at(-1)}` : words[0] ?? '');
const KIND_WORDS = {character: 'Character', place: 'Place', prop: 'Prop'};

export function cardKey(kind, name) {
  return `${kind}:${name}`;
}

// 'generating' while its take is being made, 'done' with a take that matches the film, 'outdated' with a take the
// film has moved on from, 'empty' with nothing written, else 'ready' to generate.
export function clipState(box, status, {generating = false} = {}) {
  if (generating) return 'generating';
  if (box.imported === true || box.source_take || box.freeze) return 'done';
  if (status?.status === 'done') return 'done';
  if (status?.status === 'outdated') return 'outdated';
  return String(box.prompt ?? '').trim() ? 'ready' : 'empty';
}

// The file a clip's player plays, from its status entry: the joined stack of a clip with several videos, else its
// take. The status wraps a take as {file, frames, fps}; older hosts sent the file itself. Null when nothing is made.
export function takeFile(status) {
  return status?.stack?.file ?? status?.video?.file ?? (status?.video?.filename ? status.video : null);
}

// What Classic made of clip `index` that the board has no way to draw: one tag naming each, or none.
export function clipTags(state, index) {
  const box = state.boxes[index];
  if (!box) return [];
  const what = [];
  if (box.patches?.length) what.push('a fix to part of it');
  if ((Number.isInteger(box.trim_in) && box.trim_in > 0) || box.trim_out != null) what.push('a trim');
  if (typeof box.source_take === 'string' && box.source_take.trim()) what.push('a split');
  if (box.freeze != null) what.push('a freeze');
  if (box.scene_map?.on) what.push('a scene map');
  if (box.imported === true) what.push('an imported video');
  if (box.flf_refmods) what.push('converted first and last frames');
  const videos = 1 + (box.layers?.length ?? 0);
  return [...(what.length ? [{text: 'Edited in Classic', what: what.join(', ')}] : []),
    ...(videos > 1 ? [{text: `${videos} videos`, what: 'switches between several videos of the same moment', classic: false}] : [])];
}

// What a clip's card says happens in it: the story beat; else, for a prompt written in sections, its summary with
// the subjects called by their Cast names and the leading [mode] note dropped; else the prompt as typed.
export function cardText(state, box) {
  const beat = String(box?.beat ?? '').trim();
  if (beat) return beat;
  const prompt = String(box?.prompt ?? '');
  const summary = promptSections(prompt)?.find((section) => section.key === 'summary')?.fields?.[0]?.value ?? '';
  if (!summary.trim()) return prompt;
  const names = new Map((Array.isArray(state?.bible?.entities) ? state.bible.entities : []).map((entity) => [entity?.id, entity?.name]));
  const cast = box.cast && typeof box.cast === 'object' ? box.cast : {};
  return summary.replace(/^\s*\[[^\]\n]*\]\s*/, '')
    .replace(/<(?:Subject|Picture|Audio|Video) [1-9]\d*>/g, (label) => names.get(cast[label]) || label);
}

function preview(text) {
  const flat = String(text ?? '').replace(/\s+/g, ' ').trim();
  return flat.length > 160 ? `${flat.slice(0, 159).trimEnd()}…` : flat;
}

// Whether the film has sound placed in time, which only Classic's sound page shows.
export function hasSoundtrack(state) {
  return (state.audio_clips?.length ?? 0) > 0 || !!state.timed_text || (state.text_lanes?.length ?? 0) > 0
    || (state.dialogue?.cues?.length ?? 0) > 0;
}

function joinOf(state, index, {readOnly, bridgeOf, bridgeBlock, playBlock}) {
  if (index === 0) return null;
  const box = state.boxes[index], kind = model.joinKind(box), kept = model.bridgeOf(state, index);
  const item = kept ? bridgeOf(box.id) : null;
  const bridge = kept ? {key: `bridge:${box.id}`, mode: model.isReplacement(kept) ? 'replace' : 'insert',
    frames: model.isReplacement(kept) ? kept.left + kept.right : kept.frames, ...bridgeState(item), file: item?.video?.file ?? null} : null;
  const choices = readOnly ? [] : bridge ? ['cut', 'new_scene']
    : ['continue', 'cut', 'new_scene', ...(state.bible || kind === 'transition' ? ['transition'] : [])];
  return {id: box.id, index, kind, bridge, choices, word: JOIN_WORDS[kind] ?? kind, label: `${JOIN_WORDS[kind] ?? kind}${bridge ? ' + bridge' : ''}`,
    help: JOIN_HELP[kind] ?? '', editable: choices.length > 0,
    playBlock: playBlock(index),
    bridgeBlock: bridge || readOnly ? '' : box.cut ? bridgeBlock(index) : bridgeBlockText({why: 'join'})};
}

// The pictures a character, place or prop holds, which show on its card and not as cards of their own.
function entityPictures(bible) {
  const owners = new Map();
  const own = (name, id) => owners.set(name, [...(owners.get(name) ?? []), id]);
  for (const entity of Array.isArray(bible?.entities) ? bible.entities : []) {
    if (!entity || typeof entity !== 'object') continue;
    for (const name of Array.isArray(entity.pictures) ? entity.pictures : []) own(name, entity.id);
    for (const look of Array.isArray(entity.looks) ? entity.looks : []) {
      for (const name of Array.isArray(look?.pictures) ? look.pictures : []) own(name, entity.id);
    }
  }
  return owners;
}

// Every card that can plug into a clip, with the clips it is plugged into as [{box, role}].
function pluggable(state, connected, viewUrl, soundOf) {
  const boxes = state.boxes, bible = state.bible, found = [];
  const images = (connected?.images ?? []).filter((ref) => !ref.refmod);
  const byName = new Map(images.map((ref) => [ref.name, ref]));
  const mentioned = boxes.map((box) => new Set(model.mentions(box.prompt).map((item) => item.name)));
  const schedules = bible ? boxes.map((box) => scheduleFor(box, bible)) : [];
  for (const entity of Array.isArray(bible?.entities) ? bible.entities : []) {
    if (!entity || typeof entity !== 'object' || !entity.id) continue;
    const links = boxes.flatMap((box, index) => schedules[index].entities.includes(entity.id) ? [{box: box.id, index, role: 'character'}]
      : schedules[index].place === entity.id ? [{box: box.id, index, role: 'place'}] : []);
    found.push({key: cardKey('entity', entity.id), kind: entity.kind ?? 'character', name: entity.id,
      title: entity.name || 'Unnamed', subtitle: KIND_WORDS[entity.kind] ?? 'Character',
      preview: byName.get(entity.pictures?.[0])?.preview ?? null, removable: false, problem: '', links});
  }
  // The Cast names a character's picture in the prompt of every clip the character is in. There the mention is the
  // character's own wire; it is a picture plugged in only where none of its owners is in the clip.
  const owned = entityPictures(bible);
  const inClip = (index, id) => schedules[index]?.entities.includes(id) || schedules[index]?.place === id;
  for (const ref of images) {
    const owners = owned.get(ref.name) ?? [];
    const links = boxes.flatMap((box, index) => [
      ...(mentioned[index].has(ref.name) && !owners.some((id) => inClip(index, id)) ? [{box: box.id, index, role: 'picture'}] : []),
      ...(box.first === ref.name ? [{box: box.id, index, role: 'first'}] : []),
      ...(box.last === ref.name ? [{box: box.id, index, role: 'last'}] : [])]);
    if (!links.length && owned.has(ref.name)) continue;
    found.push({key: cardKey('picture', ref.name), kind: 'picture', name: ref.name, title: ref.title || `@${ref.name}`,
      subtitle: 'Picture', preview: ref.preview ?? null, removable: ref.studio === true,
      problem: typeof ref.problem === 'string' ? ref.problem : '', links});
  }
  const lanes = new Set((state.audio_clips ?? []).map((clip) => clip.slot));
  found.push(...tracksOf(state, connected, viewUrl, soundOf));
  for (const ref of connected?.audios ?? []) {
    if (!/^audio[1-3]$/.test(ref.name) || lanes.has(ref.name) || ref.refmod) continue;
    const links = boxes.flatMap((box, index) => mentioned[index].has(ref.name) ? [{box: box.id, index, role: 'sound'}] : []);
    found.push({key: cardKey('sound', ref.name), kind: 'sound', name: ref.name, title: ref.title || `@${ref.name}`,
      subtitle: 'Sound', preview: null, removable: false, problem: typeof ref.problem === 'string' ? ref.problem : '', links});
  }
  for (const [refs, subtitle] of [[connected?.videos, 'Video'], [connected?.video_audios, 'Video with sound']]) {
    for (const ref of refs ?? []) {
      if (!ref?.name || ref.refmod) continue;
      const links = boxes.flatMap((box, index) => mentioned[index].has(ref.name) ? [{box: box.id, index, role: 'video'}] : []);
      found.push({key: cardKey('video', ref.name), kind: 'video', name: ref.name, title: ref.title || `@${ref.name}`,
        subtitle, preview: null, removable: false, problem: typeof ref.problem === 'string' ? ref.problem : '', links});
    }
  }
  return found;
}

// The part of a recording's saved outline a clip hears, as bar heights from 0 to 1. Empty when no outline was saved.
const loudestOf = new WeakMap();

// The outline of a recording from second `from` to second `to`, as bars from 0 to 1 against its loudest moment.
// peaks: how loud the recording is, evenly spaced over its `length` seconds. No peaks, no bars.
export function waveOf(peaks, length, from, to) {
  const count = peaks?.length ?? 0;
  if (!count || !(Number(length) > 0) || !(to > from)) return [];
  let loudest = loudestOf.get(peaks);
  if (loudest == null) {
    loudest = 0.001;
    for (let at = 0; at < count; at += 1) loudest = Math.max(loudest, Number(peaks[at]) || 0);
    loudestOf.set(peaks, loudest);
  }
  const binOf = (time) => Math.min(count - 1, Math.max(0, Math.floor(time / length * count)));
  return Array.from({length: WAVE_BARS}, (_, bar) => {
    const first = binOf(from + bar / WAVE_BARS * (to - from)), last = Math.max(first, binOf(from + (bar + 1) / WAVE_BARS * (to - from)));
    let peak = 0;
    for (let at = first; at <= last; at += 1) peak = Math.max(peak, Number(peaks[at]) || 0);
    return share(Math.min(1, peak / loudest));
  });
}

// The sound placed in time, one card per recording, with the piece of it each clip hears as `hears`: the clip, and
// from which second of the recording to which. A recording locked to its clips plays what each clip was given; any
// other plays where it lies in time. A card of this kind has no wire: the piece under a clip is its plug.
// soundOf(url): the recording decoded, {peaks, duration}, when the host has it; else its saved outline is drawn.
function tracksOf(state, connected, viewUrl, soundOf) {
  const spans = model.audioBoxSpans(state);
  const indexOf = new Map(state.boxes.map((box, index) => [box.id, index]));
  return (state.audio_clips ?? []).filter((clip) => clip && typeof clip.slot === 'string').map((clip) => {
    const ref = (connected?.audios ?? []).find((item) => item.name === clip.slot) ?? null;
    const file = ref?.problem || (ref?.replaced && !ref.mediaFile) ? null : ref?.mediaFile ?? clip.file ?? null;
    const off = !model.referenceEnabled(state, clip.slot);
    let windows = [];
    try {
      windows = off ? [] : Object.hasOwn(clip, 'box_windows') ? resolveWindows(clip, spans)
        : Object.entries(captureWindows(clip, spans, null).by_box).map(([box, window]) => ({box, ...window}));
    } catch {
      windows = [];
    }
    const audio = file ? viewUrl(file) : null;
    const heard = windows.filter((window) => indexOf.has(window.box) && window.duration > 0);
    const detail = audio && heard.length ? soundOf(audio) : null;
    const [peaks, seconds] = detail?.peaks?.length ? [detail.peaks, detail.duration] : [Array.isArray(clip.peaks) ? clip.peaks : null, clip.source_duration];
    const hears = heard.map((window) => {
      const from = window.source_start, to = window.source_start + window.duration;
      return {box: window.box, index: indexOf.get(window.box), from: share(from), to: share(to), text: `${clock(from)}–${clock(to)}`,
        wave: waveOf(peaks, seconds, from, to)};
    }).sort((a, b) => a.index - b.index);
    const length = Number(clip.source_duration) > 0 ? clip.source_duration : clip.duration;
    const title = ref?.title || clip.title || file?.filename || `@${clip.slot}`;
    return {key: cardKey('track', clip.slot), kind: 'track', name: clip.slot, title,
      subtitle: `${SOUND_WORDS[clip.layer ?? 'music'] ?? 'Sound'} · ${off ? 'switched off' : clock(length)}`, preview: null, removable: false,
      problem: typeof ref?.problem === 'string' ? ref.problem : '', links: [], hears, off,
      audio, description: String(clip.description ?? '')};
  });
}

const KIND_ORDER = ['character', 'prop', 'place', 'picture', 'video', 'sound', 'track'];
const order = (kind) => { const at = KIND_ORDER.indexOf(kind); return at < 0 ? KIND_ORDER.length : at; };

// A card the user placed keeps its place. Otherwise a card that goes with clips sits above the line at its first
// clip, pushed right past the card before it, and a card that goes with none rests in a row below the film.
function place(found, clipX, positions, shelfY) {
  const first = (item) => item.links[0]?.index ?? item.hears?.[0]?.index ?? Infinity;
  const sorted = [...found].sort((a, b) => first(a) - first(b)
    || order(a.kind) - order(b.kind) || a.key.localeCompare(b.key, undefined, {numeric: true}));
  let above = -Infinity, below = PAD;
  return sorted.map((item) => {
    const saved = positions?.[item.key];
    const base = {...item, w: CARD.w, h: CARD.h, clips: [...new Set((item.hears ?? item.links).map((link) => link.box))]};
    if (saved && Number.isFinite(saved.x) && Number.isFinite(saved.y)) return {...base, x: saved.x, y: saved.y, placed: true};
    if (base.clips.length) {
      const x = Math.max(clipX(first(item)), above);
      above = x + CARD.w + CARD.gap;
      return {...base, x, y: 0, placed: false};
    }
    const x = below;
    below += CARD.w + CARD.gap;
    return {...base, x, y: shelfY, placed: false};
  });
}

// The other videos of a clip, stacked under it, with when each is on screen as shares of the clip's time, and the
// label of the switch between them. A clip with one video has none of this.
function stackOf(state, index, clip, status, viewUrl, top) {
  const box = state.boxes[index], layers = box.layers ?? [];
  if (!layers.length) return {videos: [], spans: null, swap: null};
  const played = model.playedFrames(box.frames, box.exact, model.isFresh(state, index)) || 1;
  const bars = onScreenBars(box, played);
  const spansOf = (id) => bars.filter((bar) => bar.id === id && bar.end > bar.start)
    .map((bar) => ({from: share(bar.start / played), to: share(Math.min(played, bar.end) / played)}));
  const videos = layers.map((layer, at) => {
    const item = status?.videos?.find((video) => video.id === layer.id) ?? null;
    const made = item?.status === 'done' || item?.status === 'outdated' ? item.status : String(layer.prompt ?? '').trim() ? 'ready' : 'empty';
    const label = `${index + 1}${'bcd'[at] ?? at + 2}`;
    return {id: layer.id, label, name: `Video ${label}`, state: made, stateLabel: STATE_LABELS[made],
      video: item?.video?.file ? viewUrl(item.video.file) : null, spans: spansOf(layer.id),
      x: clip.x, y: top + STACK.rise + at * (STACK.h + STACK.gap), w: clip.w, h: STACK.h};
  });
  const cuts = box.switch?.cuts ?? [], fade = box.switch?.fade ?? 0;
  const text = cuts.length ? `Switches at ${listed(cuts.map((item) => `${model.seconds(item.at)} s`))} · ${FADE_WORDS[fade] ?? `${model.seconds(fade)} s fade`}`
    : 'No switch yet';
  return {videos, spans: spansOf(box.id), swap: {key: `switch:${box.id}`, text, x: clip.x + 18, y: top + STACK.rise / 2}};
}

// state: the film. statusOf(box): its status item, or nothing. connected: the host's connected(). positions: where
// the user dragged cards, by card key. generating: the number of the clip being generated. viewUrl(file): its address.
// soundOf(url): a recording decoded, {peaks, duration}, or nothing.
export function boardOf({state, statusOf = () => null, connected = null, positions = null, generating = null,
  viewUrl = () => '', readOnly = false, bridgeOf = () => null, bridgeBlock = () => '', playBlock = () => '', soundOf = () => null} = {}) {
  const boxes = state?.boxes ?? [];
  const total = {frames: boxes.length ? model.totalFrames(state) : 0};
  total.seconds = model.seconds(total.frames);
  const soundtrack = !!state && hasSoundtrack(state);
  const nothing = {notice: null, clips: [], joins: [], bridges: [], cards: [], wires: [], memory: [], segments: [], rows: [],
    total, soundtrack, end: {x: PAD, y: LINE_Y, w: END_CAP, h: CLIP.h}, size: {width: 0, height: 0}};
  if (!state) return nothing;
  if (tracks.enabled(state)) {
    return {...nothing, notice: {kind: 'lanes',
      text: 'This film has extra video lanes. Canvas cannot show lanes yet, so it is not drawn here. Open it in Classic to keep working on it.'}};
  }
  const joined = boxes.map((box, index) => joinOf(state, index, {readOnly, bridgeOf, bridgeBlock, playBlock}));
  const xs = [];
  boxes.forEach((box, index) => xs.push(index === 0 ? PAD
    : xs[index - 1] + CLIP.w + (joined[index].bridge ? BRIDGE.before + BRIDGE.w + BRIDGE.after : CLIP.gap)));
  const clipX = (index) => xs[index] ?? PAD;
  const found = pluggable(state, connected, viewUrl, soundOf);
  let start = 0;
  const clips = boxes.map((box, index) => {
    const status = statusOf(box) ?? null, frames = model.visibleFrames(state, index);
    const made = clipState(box, status, {generating: generating === index + 1});
    const clip = {id: box.id, index, number: index + 1, x: clipX(index), y: LINE_Y, w: CLIP.w, h: CLIP.h,
      prompt: preview(cardText(state, box)), reason: made === 'outdated' ? String(status?.reason ?? '') : '', frames, seconds: model.seconds(frames), start, state: made,
      stateLabel: box.imported === true && made === 'done' ? 'Imported video' : STATE_LABELS[made],
      thumb: status?.thumb ? viewUrl(status.thumb) : null, tags: clipTags(state, index), join: joined[index]};
    clip.sounds = found.filter((item) => item.kind === 'track').flatMap((item) => item.hears.filter((heard) => heard.box === box.id)
      .map((heard) => ({key: item.key, title: item.title, from: heard.from, to: heard.to, text: heard.text, wave: heard.wave})))
      .map((sound, at) => ({...sound, x: clip.x, y: clip.y + CLIP.h + at * CHUNK.h, w: CLIP.w, h: CHUNK.h}));
    const under = clip.y + CLIP.h + clip.sounds.length * CHUNK.h;
    Object.assign(clip, stackOf(state, index, clip, status, viewUrl, under));
    clip.bottom = clip.videos.length ? clip.videos.at(-1).y + STACK.h : under;
    start += frames;
    return clip;
  });
  const joins = clips.filter((clip) => clip.join).map((clip) => {
    const before = clips[clip.index - 1];
    return {...clip.join, x: before.x + before.w + (clip.join.bridge ? BRIDGE.before : clip.x - before.x - before.w) / 2, y: JOIN_Y};
  });
  // A bridge's picture sits on the line of joins, as a clip's does.
  const bridges = joins.filter((join) => join.bridge).map((join) => {
    const before = clips[join.index - 1];
    return {key: join.bridge.key, id: join.id, index: join.index, mode: join.bridge.mode, frames: join.bridge.frames,
      seconds: model.seconds(join.bridge.frames), state: join.bridge.state, stateLabel: STATE_LABELS[join.bridge.state], text: join.bridge.text,
      video: join.bridge.file ? viewUrl(join.bridge.file) : null,
      x: before.x + before.w + BRIDGE.before, y: JOIN_Y - 68, w: BRIDGE.w, h: BRIDGE.h};
  });
  const shelf = Math.max(LINE_Y + CLIP.h, ...clips.map((clip) => clip.bottom)) + SHELF_GAP;
  const cards = place(found, clipX, positions, shelf);
  const byId = new Map(clips.map((clip) => [clip.id, clip]));
  const wires = cards.flatMap((card) => card.links.map((link, at) => {
    const clip = byId.get(link.box), above = card.y + card.h / 2 < clip.y + clip.h / 2;
    const spread = ((at % 5) - 2) * 14;
    return {key: `${card.key}>${link.box}:${link.role}`, from: card.key, to: link.box, role: link.role,
      x1: card.x + card.w / 2, y1: above ? card.y + card.h : card.y,
      x2: Math.min(clip.x + clip.w - 16, Math.max(clip.x + 16, clip.x + clip.w / 2 + spread + (card.x + card.w / 2 - clip.x - clip.w / 2) * 0.25)),
      y2: above ? clip.y : clip.bottom};
  }));
  // What each clip remembers: the earlier clips it looks back at. The board marks them when the clip is selected.
  const memory = boxes.flatMap((box, index) => {
    const seen = new Set();
    return model.memorySources(state, index).flatMap((source) => {
      const from = byId.get(source.box);
      if (!from || from.id === box.id || seen.has(from.id)) return [];
      seen.add(from.id);
      return [{key: `${from.id}~${box.id}`, from: from.id, to: box.id, label: `Remembers clip ${from.number}`}];
    });
  });
  // The film bar: every clip in order, with a bridge that adds time between the two clips it joins.
  const segments = clips.flatMap(({id, number, start: at, frames, state: made, join}) => [
    ...(join?.bridge?.mode === 'insert' ? [{kind: 'bridge', key: join.bridge.key, id, frames: join.bridge.frames, state: join.bridge.state}] : []),
    {id, number, start: at, frames, state: made}]);
  const rows = clips.map((clip) => ({id: clip.id, index: clip.index, number: clip.number, prompt: clip.prompt,
    seconds: clip.seconds, state: clip.state, stateLabel: clip.stateLabel, thumb: clip.thumb, tags: clip.tags,
    join: clip.join, chips: [...cards.flatMap((card) => card.links.filter((link) => link.box === clip.id)
      .map((link) => ({key: card.key, title: card.title, role: link.role}))),
    ...clip.sounds.map((sound) => ({key: sound.key, title: `${sound.title} · ${sound.text}`, role: 'sound'}))]}));
  const end = {x: clips.length ? clips.at(-1).x + CLIP.w + 36 : PAD, y: LINE_Y, w: END_CAP, h: CLIP.h};
  const right = Math.max(end.x + END_CAP, ...cards.map((card) => card.x + card.w));
  const bottom = Math.max(LINE_Y + CLIP.h, ...clips.map((clip) => clip.bottom), ...cards.map((card) => card.y + card.h));
  return {notice: null, clips, joins, bridges, cards, wires, memory, segments, rows, total, soundtrack, end,
    size: {width: right + PAD, height: bottom + PAD}};
}
