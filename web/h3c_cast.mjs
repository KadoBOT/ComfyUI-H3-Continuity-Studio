import {ReferencePreparationPanel} from './h3c_reference_preparation.mjs?v=c8ecf583320b';
// The Studio's Cast page: a pure Entity Registry of characters, places and props, their reference pictures,
// looks over time, voice clips, and pinned frames. Cast edits update the registry without rewriting clip prompts.
import * as model from './h3c_timeline_model.mjs?v=2048b9e2e70e';
import { fillPicturePicker, referenceChip } from './h3c_reference_pictures.mjs?v=e21723ce7b06';
import { LONG_CLIP_SECONDS, dropVoiceClip, freeVoiceSlot, setVoiceClip, voiceClipOf } from './h3c_voices.mjs?v=b8dbc1cbcd3b';
import { drawsSame, setText } from './h3c_dom.mjs?v=584a9bf55653';
import { decorateIcon } from './h3c_icons.mjs?v=2123dfc8c97d';
import { formatCastChanges } from './h3c_story_client.mjs?v=3d4cb81d25b3';

const EMPTY_CAST = 'Cast holds characters, places, and props with their reference pictures, looks, voice clips, and pinned frames.';
const STALE = 'The Timeline changed while Cast was updating; try again.';
const STYLE_SAVED = 'Saved. New Story writes use this style; existing clip prompts stay unchanged.';
const VOICE_SAVED = 'Saved. New Story writes use this voice; existing clip prompts stay unchanged.';
const SAVE_TITLE = 'Save in Cast; existing clip prompts stay unchanged';
const LONG_CLIP = 'H3 hears the whole voice recording in every clip it’s sent to, so a shorter sample costs less memory and time.';
const KINDS = ['character', 'place', 'prop'];
const LOOK_COLORS = ['#3d5f8f', '#6b4f8f', '#3f7a5d', '#8f5f3d', '#8f3d62', '#5d7a3f', '#3d7a7a', '#7a3d3d'];
const STYLE_ID = 'h3cc-style';
const CSS = `
.h3cc-cast { display: flex; flex-direction: column; gap: 8px; min-width: 0; }
.h3cc-cast [hidden] { display: none !important; }
.h3cc-fieldset { display: flex; flex-direction: column; gap: 8px; min-width: 0; margin: 0; padding: 0; border: 0; }
.h3cc-note, .h3cc-intro { margin: 0; }
.h3cc-list { display: flex; flex-direction: column; gap: 4px; }
.h3ct-button.h3cc-row { display: grid; grid-template-columns: 36px minmax(0, 1fr); column-gap: 8px; align-items: center;
  width: 100%; padding: 4px 8px 4px 4px; text-align: left; white-space: normal; }
.h3cc-row[aria-pressed="true"] { background: #293e60; border-color: #729cdd; }
.h3cc-thumb, .h3cc-mark { grid-row: 1 / span 2; width: 36px; height: 36px; border-radius: 4px; }
.h3cc-thumb { object-fit: cover; background: #181c25; }
.h3cc-mark { display: inline-flex; align-items: center; justify-content: center; background: #262b36; color: #aab1bd; }
.h3cc-name { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-weight: 600; }
.h3cc-meta { display: flex; flex-wrap: wrap; gap: 0 10px; min-width: 0; font-size: 12px; color: #aab1bd; }
.h3cc-detail { display: flex; flex-direction: column; gap: 8px; padding: 8px; border: 1px solid #343a46; border-radius: 6px;
  background: rgba(0, 0, 0, .15); }
.h3cc-fields, .h3cc-pictures, .h3cc-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; min-width: 0; }
.h3cc-field { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.h3cc-fields .h3cc-field:first-child { flex: 1 1 180px; }
.h3cc-picture { display: inline-flex; align-items: center; gap: 4px; }
.h3cc-strip { display: flex; flex-wrap: wrap; gap: 3px; }
.h3ct-button.h3cc-cell { flex: 1 0 26px; max-width: 64px; height: 26px; padding: 0 2px; font-size: 11px; text-align: center; }
.h3ct-button.h3cc-cell.empty { background: transparent; border-style: dashed; color: #aab1bd; }
.h3cc-cell.selected { outline: 2px solid #8fbcff; outline-offset: 1px; }
.h3cc-look { display: flex; flex-direction: column; gap: 4px; padding: 6px; border: 1px solid #343a46; border-radius: 4px; }
.h3cc-chips { display: flex; flex-wrap: wrap; gap: 4px; min-width: 0; margin-bottom: 6px; }
.h3cc-chips:empty { display: none; }
.h3ct-button.h3cc-chip { max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.h3cc-chip.unlinked { display: inline-flex; align-items: center; gap: 6px; max-width: 100%; padding: 2px 3px 2px 8px;
  border: 1px dashed #5b6270; border-radius: 4px; background: #23272f; color: #c3c8d1; }
.h3cc-chip.scheduled { display: inline-flex; align-items: center; max-width: 100%; }
.h3cc-chip.scheduled .h3ct-button { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.h3cc-chip.scheduled .h3cc-chip-open { border-radius: 4px 0 0 4px; }
.h3cc-chip.scheduled .h3cc-chip-remove { flex: none; padding: 0 6px; border-left: 0; border-radius: 0 4px 4px 0; }
.h3cc-chip-field { display: inline-flex; align-items: center; gap: 4px; }
.h3cc-hint { align-self: center; font-size: 12px; color: #aab1bd; }
.h3cc-clip { min-width: 0; overflow-wrap: anywhere; }
.h3cc-voice-clip .h3cc-hint { align-self: flex-start; }
.h3cc-ai-bar { display: flex; flex-direction: column; gap: 6px; padding: 8px 10px; border: 1px solid #2e3440; border-radius: 6px; background: #1a1d24; }
.h3cc-ai-head { display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; gap: 4px 10px; }
.h3cc-ai-title { font-size: 12px; font-weight: 600; color: #dfe3ea; }
.h3cc-ai-sub { font-size: 11px; color: #9ea6b4; }
.h3cc-ai-controls { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; min-width: 0; }
.h3cc-cast .h3cc-ai-controls :is(input, select) { min-height: 28px; height: 28px; padding: 3px 8px; font-size: 13px; border-radius: 5px; }
.h3cc-ai-input { flex: 1 1 220px; min-width: 140px; }
.h3cc-ai-mode { flex: 0 1 auto; }
.h3cc-ai-status { margin: 0; font-size: 12px; color: #b7c6e0; }
.h3cc-ai-status.problem { color: #ff8a80; }
.h3cc-field-head { display: flex; align-items: center; justify-content: space-between; gap: 6px; min-width: 0; }
.h3cc-cast .h3fa-trigger { padding: 2px 5px; min-height: 22px; line-height: 1; opacity: .85; flex: none; display: inline-flex; align-items: center; justify-content: center; }
.h3cc-cast .h3fa-trigger:hover, .h3cc-cast .h3fa-trigger[aria-expanded="true"] { opacity: 1; border-color: #5b8fe8; }
.h3cc-cast .h3fa-trigger svg { width: 14px; height: 14px; }
.h3cc-cast .h3fa-bar { display: flex; flex-direction: column; gap: 6px; margin-top: 4px; padding: 8px 10px; border: 1px solid #3c485c; border-radius: 6px; background: #1b2029; }
.h3cc-cast .h3fa-row { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.h3cc-cast .h3fa-input { flex: 1 1 180px; min-width: 120px; }
.h3cc-cast .h3fa-style { flex: 0 0 auto; width: auto; }
.h3cc-cast .h3fa-proposal { width: 100%; min-width: 0; resize: vertical; }
.h3cc-cast .h3fa-status { margin: 0; font-size: 12px; color: #aab2bf; }
.h3cc-cast .h3fa-error { margin: 0; font-size: 12px; color: #ff8a80; }
`;

function ensureStyle() {
  if (document.getElementById(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function button(label, title, onClick, className = '') {
  const node = el('button', `h3ct-button ${className}`.trim(), label);
  node.type = 'button';
  node.title = title;
  node.addEventListener('click', (event) => {
    event.preventDefault();
    onClick();
  });
  return node;
}

function option(value, label) {
  const node = el('option', null, label);
  node.value = value;
  return node;
}

function field(label, control) {
  const node = el('label', 'h3cc-field');
  node.append(el('span', 'h3ct-label', label), control);
  return node;
}

const numberOf = (boxes, id) => boxes.findIndex((box) => box.id === id) + 1;
const fileKey = (file) => JSON.stringify([file.type, file.subfolder ?? '', file.filename]);

export function boxRanges(numbers) {
  const sorted = [...new Set(numbers)].sort((a, b) => a - b);
  const parts = [];
  for (let start = 0; start < sorted.length; start += 1) {
    let end = start;
    while (end + 1 < sorted.length && sorted[end + 1] === sorted[end] + 1) end += 1;
    parts.push(end > start ? `${sorted[start]}–${sorted[end]}` : `${sorted[start]}`);
    start = end;
  }
  return parts.join(', ');
}

function scheduledNumbers(boxes, entityId) {
  const numbers = [];
  boxes.forEach((box, index) => {
    if (box.schedule?.entities?.includes(entityId) || box.schedule?.place === entityId) numbers.push(index + 1);
  });
  return numbers;
}

export function castRows(bible, view, boxes) {
  const subjects = view?.subjects ?? [];
  return (bible?.entities ?? []).map((entity) => {
    const mine = subjects.filter((item) => item.entity === entity.id).map((item) => numberOf(boxes, item.box)).filter(Boolean);
    const numbers = [...mine, ...scheduledNumbers(boxes, entity.id)];
    return {id: entity.id, name: entity.name, kind: entity.kind, picture: entity.pictures?.[0] ?? null,
      boxes: boxRanges(numbers), looks: (entity.looks?.length ?? 0) + 1};
  });
}

export function stripCells(entity, view, boxes) {
  const subjects = (view?.subjects ?? []).filter((item) => item.entity === entity.id);
  const activeLooks = view?.in_force?.[entity.id];
  return boxes.map((box, index) => {
    const here = subjects.filter((item) => item.box === box.id);
    const scheduled = box.schedule?.entities?.includes(entity.id) || box.schedule?.place === entity.id;
    const look = here.length ? here[0].look
      : scheduled ? (activeLooks?.[index] ?? model.lookAt(entity, boxes, index)) : null;
    return {box: box.id, number: index + 1, look};
  });
}

export function chipsFor(bible, view, boxes, boxId) {
  const known = new Map((bible?.entities ?? []).map((entity) => [entity.id, entity]));
  return (view?.subjects ?? []).filter((item) => item.box === boxId).map((item) => {
    const entity = known.get(item.entity);
    if (!entity) return {label: item.label, entity: null, text: `${item.label.slice(1, -1)} · not linked`, state: 'unlinked'};
    const look = item.look > 0 ? entity.looks?.[item.look - 1] : null;
    return {label: item.label, entity: entity.id, state: 'linked',
      text: look ? `${entity.name} · from clip ${numberOf(boxes, look.from)}` : entity.name};
  });
}

export function noteFor(result) {
  const updated = Object.keys(result?.prompts ?? {}).length;
  return updated ? `Updated ${updated} ${updated === 1 ? 'clip' : 'clips'}.` : 'Saved.';
}

// `text` with each picture mention that `swaps` ({from: to}) names going to its new picture.
function swapMentions(text, swaps) {
  return text.replace(/@(image\d+)/g, (mention, name) => swaps[name] ? `@${swaps[name]}` : mention);
}

export function replacePicture(entity, from, to) {
  const rename = (names) => [...new Set(names.map((name) => name === from ? to : name))];
  const swap = (text) => swapMentions(text, {[from]: to});
  return {...structuredClone(entity), pictures: rename(entity.pictures), description: swap(entity.description),
    looks: (entity.looks ?? []).map((look) => ({...structuredClone(look), description: swap(look.description),
      ...(look.pictures ? {pictures: rename(look.pictures)} : {})}))};
}

// The entity's pictures at box `index`: those of its latest look starting at or before the box that has pictures,
// else its own. A look whose box is missing has no effect.
export function picturesAt(entity, boxes, index) {
  let chosen = entity.pictures, start = -1;
  for (const look of (entity.looks ?? [])) {
    const at = boxes.findIndex((box) => box.id === look.from);
    if (look.pictures?.length && at >= 0 && start < at && at <= index) [chosen, start] = [look.pictures, at];
  }
  return [...chosen];
}

export function withLook(entity, boxId, description, boxes,
  pictures = (entity.looks ?? []).find((look) => look.from === boxId)?.pictures) {
  const order = (look) => {
    const index = boxes.findIndex((box) => box.id === look.from);
    return index < 0 ? boxes.length : index;
  };
  const look = pictures?.length ? {from: boxId, description, pictures: [...pictures]} : {from: boxId, description};
  const looks = [...(entity.looks ?? []).filter((item) => item.from !== boxId), look];
  return {...structuredClone(entity), looks: looks.sort((a, b) => order(a) - order(b))};
}

// The look from `boxId` showing `picture`, or no picture of its own when it is empty.
export function withLookPicture(entity, boxId, picture, boxes) {
  const looks = (entity.looks ?? []).map((look) => {
    const copy = structuredClone(look);
    if (look.from !== boxId) return copy;
    delete copy.pictures;
    return picture ? {...copy, pictures: [picture]} : copy;
  });
  const next = {...structuredClone(entity), looks};
  next.looks = looks.map((look) => {
    const index = boxes.findIndex((box) => box.id === look.from);
    if (index < 0) return look;
    const [before, after] = [picturesAt(entity, boxes, index), picturesAt(next, boxes, index)];
    const swaps = Object.fromEntries(before.map((name, k) => [name, after[k]]).filter(([name, to]) => to && to !== name));
    return {...look, description: swapMentions(look.description, swaps)};
  });
  return next;
}

export function withoutLook(entity, boxId) {
  return {...structuredClone(entity), looks: (entity.looks ?? []).filter((look) => look.from !== boxId)};
}

// `entity` with the pin {box, frame} last, unless it has that pin.
export function withPin(entity, boxId, frame) {
  const pins = structuredClone(entity.pins ?? []);
  if (!pins.some((pin) => pin.box === boxId && pin.frame === frame)) pins.push({box: boxId, frame});
  return {...structuredClone(entity), pins};
}

// `entity` without the first pin equal to `pin`.
export function withoutPin(entity, pin) {
  const pins = structuredClone(entity.pins ?? []);
  const at = pins.findIndex((item) => item.box === pin.box && item.frame === pin.frame);
  if (at >= 0) pins.splice(at, 1);
  return {...structuredClone(entity), pins};
}

export function mergeLinks(view, from, into) {
  const subjects = view?.subjects ?? [];
  const links = {};
  for (const item of subjects.filter((subject) => subject.entity === from)) {
    const taken = subjects.some((other) => other.box === item.box && other.entity === into);
    (links[item.box] ??= {})[item.label] = taken ? null : into;
  }
  return links;
}

const labelNumber = (label) => Number(/\d+/.exec(label)?.[0] ?? 0);

// The box's schedule, or for a box without one, its linked entities in label order with the first linked place as
// its place.
export function scheduleFor(box, bible) {
  if (box.schedule) {
    const copy = structuredClone(box.schedule);
    copy.entities = Array.isArray(copy.entities) ? copy.entities : [];
    return copy;
  }
  const known = new Map((Array.isArray(bible?.entities) ? bible.entities : []).map((entity) => [entity.id, entity]));
  const linked = Object.entries(box.cast ?? {}).sort(([a], [b]) => labelNumber(a) - labelNumber(b))
    .map(([, id]) => known.get(id)).filter(Boolean);
  return {entities: [...new Set(linked.filter((entity) => entity.kind !== 'place').map((entity) => entity.id))],
    place: linked.find((entity) => entity.kind === 'place')?.id ?? null};
}

// `schedule` without entity `id`, or with `into` in its place; no entity appears twice.
export function scheduleWithout(schedule, id, into = null) {
  const swap = (name) => (name === id ? into : name);
  const entities = Array.isArray(schedule?.entities) ? schedule.entities : [];
  return {entities: [...new Set(entities.map(swap).filter(Boolean))], place: swap(schedule?.place ?? null)};
}

// `bible` with its style's look set to the trimmed `text`, or without `style` when `text` is empty.
export function withStyle(bible, text) {
  const {style, ...rest} = structuredClone(bible);
  const look = text.trim();
  return look ? {...rest, style: {look}} : rest;
}

// `entity` with its voice set to the trimmed `text`, or without `voice` when `text` is empty.
export function withVoice(entity, text) {
  const {voice, ...rest} = structuredClone(entity);
  const value = text.trim();
  return value ? {...rest, voice: value} : rest;
}

function nextEntityNumber(bible) {
  const highest = Math.max(0, ...(bible?.entities ?? []).map((item) => Number(item.id?.slice(1)) || 0));
  return Math.max(bible?.next ?? 1, highest + 1);
}

function nextEntityName(bible, kind) {
  const base = kind === 'place' ? 'Place' : kind === 'prop' ? 'Prop' : 'Character';
  const taken = new Set((Array.isArray(bible?.entities) ? bible.entities : []).map((item) => String(item?.name ?? '').toLowerCase()));
  let n = 1;
  while (taken.has(`${base} ${n}`.toLowerCase())) n += 1;
  return `${base} ${n}`;
}

const CAST_AI_MODES = [
  ['sync', 'Sync with story & clips'],
  ['generate', 'Generate from premise'],
  ['extract', 'Extract from clips'],
];

const CAST_ASSIST_STYLES = [
  ['short', 'Short'],
  ['detailed', 'Detailed'],
  ['elaborate', 'Elaborate'],
];

class CastFieldAssist {
  constructor(page) {
    this.page = page;
    this.session = null;
    this.fields = new Map();
    this._pendingFields = null;
    this.bar = null;
    this.requestSeq = 0;
    this.selectedStyle = 'short';
  }

  canAssist() {
    const editor = this.page.editor;
    return Boolean(editor.host?.hasTextAi?.() && typeof editor.host?.assistPromptField === 'function' && !editor.readOnly?.length);
  }

  beginRender() {
    if (this.session && !this.canAssist()) this.reset();
    this._pendingFields = new Map();
  }

  // Detach live bar before drawsSame comparison so equal markup can reuse existing DOM nodes.
  stashBarForDiff() {
    if (!this.bar || !this.bar.parentNode) return null;
    const parent = this.bar.parentNode;
    this.bar.remove();
    return parent;
  }

  restoreStashedBar(parent) {
    this._pendingFields = null;
    if (parent && this.bar && this.session) parent.append(this.bar);
  }

  commitRender() {
    this.fields = this._pendingFields ?? new Map();
    this._pendingFields = null;
    if (!this.session) return;
    const live = this.fields.get(this.session.fieldId);
    if (!live) {
      this.reset();
      return;
    }
    this._mountBar(live, {focus: false});
  }

  reset() {
    if (this.session?.controller) {
      const ctrl = this.session.controller;
      this.session.controller = null;
      this.requestSeq += 1;
      ctrl.abort();
    }
    this._clearSession({restoreFocus: false});
  }

  dispose() {
    this.reset();
    this.fields.clear();
    this._pendingFields = null;
  }

  attach(wrap, anchor, input, meta) {
    if (!meta || !this.canAssist()) return null;
    const trigger = el('button', 'h3ct-button h3fa-trigger');
    trigger.type = 'button';
    trigger.dataset.key = `cast-assist:${meta.id}`;
    let lastNonEmpty = input.value.trim() !== '';
    const applyIcon = (nonEmpty) => {
      const iconName = nonEmpty ? 'sparkles' : 'wand';
      const aria = `${nonEmpty ? 'Enhance' : 'Generate'} ${meta.label} with AI`;
      decorateIcon(trigger, iconName, aria);
    };
    applyIcon(lastNonEmpty);

    const isActive = this.session?.fieldId === meta.id;
    trigger.setAttribute('aria-expanded', String(isActive));
    if (isActive && this.session.state === 'running') trigger.disabled = true;

    const entry = {
      wrap,
      input,
      button: trigger,
      meta,
      composeSubmit: null,
      composeInput: null,
      syncIcon: () => {
        const nonEmpty = input.value.trim() !== '';
        if (nonEmpty !== lastNonEmpty) {
          lastNonEmpty = nonEmpty;
          applyIcon(nonEmpty);
        }
        if (this.session?.fieldId === meta.id && this.session.state === 'compose') {
          if (entry.composeSubmit) setText(entry.composeSubmit, nonEmpty ? 'Enhance' : 'Generate');
          if (entry.composeInput) {
            entry.composeInput.placeholder = nonEmpty
              ? 'Optional direction (e.g. tighter, more vivid details)…'
              : 'Optional direction (e.g. noir mood, weathered clothes)…';
          }
        }
      },
    };
    (this._pendingFields ?? this.fields).set(meta.id, entry);

    input.addEventListener('input', () => entry.syncIcon());
    trigger.addEventListener('click', (event) => {
      event.preventDefault();
      event.stopPropagation();
      this._onTriggerClick(entry);
    });
    anchor.append(trigger);
    return trigger;
  }

  _styleSelect(label) {
    const select = el('select', 'h3ct-select h3fa-style');
    select.setAttribute('aria-label', `Writing style for ${label}`);
    for (const [value, text] of CAST_ASSIST_STYLES) select.append(option(value, text));
    select.value = this.selectedStyle;
    select.addEventListener('change', () => { this.selectedStyle = select.value; });
    return select;
  }

  _onTriggerClick(entry) {
    if (!this.canAssist()) return;
    if (this.session && this.session.fieldId === entry.meta.id) {
      if (this.session.state === 'running') return;
      this._clearSession({restoreFocus: true});
      return;
    }
    this.reset();
    this.session = {
      fieldId: entry.meta.id,
      fieldKey: entry.meta.fieldKey,
      label: entry.meta.label,
      state: 'compose',
      feedback: '',
      followUp: '',
      proposal: '',
      hasProposal: false,
      originalValue: entry.input.value,
      initialMode: entry.input.value.trim() ? 'enhance' : 'generate',
      initialFeedback: '',
      attempt: 0,
      runningKind: null,
      error: '',
      controller: null,
      requestSeq: 0,
    };
    this._mountBar(entry, {focus: true});
  }

  _removeBar() {
    if (this.bar) {
      this.bar.remove();
      this.bar = null;
    }
  }

  _clearSession({restoreFocus = false} = {}) {
    const prev = this.session;
    this.session = null;
    this._removeBar();
    if (prev) {
      const entry = this.fields.get(prev.fieldId);
      if (entry) {
        entry.button.setAttribute('aria-expanded', 'false');
        entry.button.disabled = false;
        entry.composeSubmit = null;
        entry.composeInput = null;
        if (restoreFocus) entry.input.focus?.();
      }
    }
  }

  _buildContext(meta) {
    const state = this.page.editor.state ?? {};
    const bible = state.bible ?? null;
    const entities = Array.isArray(bible?.entities) ? bible.entities : [];
    const boxes = Array.isArray(state.boxes) ? state.boxes : [];
    const selectedBox = this.page.editor.box?.() ?? boxes[0] ?? null;
    const lookIdx = meta.look ? boxes.findIndex((box) => box.id === meta.look.from) : -1;
    const lookBox = lookIdx >= 0 ? boxes[lookIdx] : null;
    const contextBox = lookBox ?? selectedBox;
    const styleLook = bible?.style?.look ?? '';
    const ctx = {
      story: {
        ...(state.story && typeof state.story === 'object' ? state.story : {}),
        style: styleLook,
      },
      shared_prompt: state.prompt ?? '',
      style: styleLook,
      prompt: contextBox?.prompt ?? '',
      clip_beat: contextBox?.beat ?? '',
      cast: entities.map((item) => ({
        id: item.id,
        name: item.name,
        kind: item.kind,
        description: item.description ?? '',
        ...(item.voice ? {voice: item.voice} : {}),
      })),
    };
    if (meta.entity) {
      ctx.entity = {
        id: meta.entity.id,
        name: meta.entity.name,
        kind: meta.entity.kind,
        description: meta.entity.description ?? '',
        voice: meta.entity.voice ?? '',
        pictures: Array.isArray(meta.entity.pictures) ? [...meta.entity.pictures] : [],
        ...(meta.look ? {look: meta.look.description ?? ''} : {}),
      };
    }
    if (meta.look) {
      ctx.look_from_box_id = meta.look.from;
      ctx.look_from_clip = lookIdx >= 0 ? lookIdx + 1 : null;
    }
    return ctx;
  }

  _mountBar(entry, {focus = false} = {}) {
    this._removeBar();
    const session = this.session;
    if (!session || session.fieldId !== entry.meta.id) return;

    entry.composeSubmit = null;
    entry.composeInput = null;
    entry.button.setAttribute('aria-expanded', 'true');
    entry.button.disabled = session.state === 'running';

    const bar = el('div', 'h3fa-bar');
    bar.setAttribute('role', 'region');
    bar.setAttribute('aria-label', `AI assist for ${entry.meta.label}`);
    bar.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape') return;
      event.preventDefault();
      event.stopPropagation();
      if (session.state === 'running') this._cancelRunning(entry);
      else this._clearSession({restoreFocus: true});
    });

    let focusTarget = null;
    if (session.state === 'compose') {
      const nonEmpty = entry.input.value.trim() !== '';
      const steer = el('input', 'h3ct-text h3fa-input');
      steer.type = 'text';
      steer.value = session.feedback;
      steer.placeholder = nonEmpty
        ? 'Optional direction (e.g. tighter, more vivid details)…'
        : 'Optional direction (e.g. noir mood, weathered clothes)…';
      steer.setAttribute('aria-label', `Steering feedback for ${entry.meta.label}`);
      steer.addEventListener('input', () => { session.feedback = steer.value; });
      steer.addEventListener('keydown', (event) => {
        if (event.key === 'Enter') {
          event.preventDefault();
          event.stopPropagation();
          this._submitCompose(entry);
        }
      });
      const submitBtn = button(nonEmpty ? 'Enhance' : 'Generate', `Run AI assist for ${entry.meta.label}`,
        () => this._submitCompose(entry), 'h3ct-primary');
      const cancelBtn = button('Cancel', 'Close AI assist', () => this._clearSession({restoreFocus: true}));
      entry.composeSubmit = submitBtn;
      entry.composeInput = steer;
      const row = el('div', 'h3fa-row');
      row.append(steer, this._styleSelect(entry.meta.label), submitBtn, cancelBtn);
      bar.append(row);
      focusTarget = steer;
    } else if (session.state === 'running') {
      const verb = session.runningKind === 'refine' ? 'Refining'
        : session.runningKind === 'enhance' ? 'Enhancing' : 'Generating';
      const status = el('p', 'h3fa-status', `${verb} ${entry.meta.label}…`);
      status.setAttribute('role', 'status');
      status.setAttribute('aria-live', 'polite');
      const cancelBtn = button('Cancel', 'Cancel AI request', () => this._cancelRunning(entry));
      const row = el('div', 'h3fa-row');
      row.append(status, cancelBtn);
      bar.append(row);
      focusTarget = cancelBtn;
    } else if (session.state === 'preview') {
      if (session.error) {
        const err = el('p', 'h3fa-error', session.error);
        err.setAttribute('role', 'status');
        bar.append(err);
      }
      const area = el('textarea', 'h3ct-text h3fa-proposal');
      area.rows = 3;
      area.value = session.proposal;
      area.setAttribute('aria-label', `Proposed ${entry.meta.label}`);
      const followUp = el('input', 'h3ct-text h3fa-input');
      followUp.type = 'text';
      followUp.value = session.followUp;
      followUp.placeholder = 'Optional refinement (e.g. shorter, emphasize silhouette)…';
      followUp.setAttribute('aria-label', `Follow-up feedback for ${entry.meta.label}`);
      const acceptBtn = button('Accept', `Apply proposal to ${entry.meta.label}`, () => this._accept(entry), 'h3ct-primary');
      acceptBtn.disabled = Boolean(this.page.editor.readOnly?.length);
      const refineBtn = button('Refine', 'Refine this proposal with follow-up feedback', () => this._submitRefine(entry));
      const syncRefine = () => { refineBtn.disabled = !session.followUp.trim() || !session.proposal.trim(); };
      syncRefine();
      area.addEventListener('input', () => { session.proposal = area.value; syncRefine(); });
      followUp.addEventListener('input', () => { session.followUp = followUp.value; syncRefine(); });
      followUp.addEventListener('keydown', (event) => {
        if (event.key === 'Enter' && !refineBtn.disabled) {
          event.preventDefault();
          event.stopPropagation();
          this._submitRefine(entry);
        }
      });
      const tryAgainBtn = button('Try again', 'Generate another option', () => this._submitTryAgain(entry));
      const discardBtn = button('Discard', 'Discard proposal', () => this._clearSession({restoreFocus: true}));
      const followRow = el('div', 'h3fa-row');
      followRow.append(followUp, this._styleSelect(entry.meta.label));
      const actions = el('div', 'h3fa-row');
      actions.append(acceptBtn, refineBtn, tryAgainBtn, discardBtn);
      bar.append(area, followRow, actions);
      focusTarget = area;
    } else if (session.state === 'error') {
      const err = el('p', 'h3fa-error', session.error);
      err.setAttribute('role', 'status');
      const retryBtn = button('Retry', 'Retry AI request', () => this._submitRetry(entry), 'h3ct-primary');
      const cancelBtn = button('Cancel', 'Close AI assist', () => this._clearSession({restoreFocus: true}));
      const actions = el('div', 'h3fa-row');
      actions.append(retryBtn, cancelBtn);
      bar.append(err, actions);
      focusTarget = retryBtn;
    }

    entry.wrap.append(bar);
    this.bar = bar;
    if (focus) focusTarget?.focus?.();
  }

  _submitCompose(entry) {
    const session = this.session;
    if (!session || session.fieldId !== entry.meta.id || session.state !== 'compose' || !this.canAssist()) return;
    session.originalValue = entry.input.value;
    session.initialMode = session.originalValue.trim() ? 'enhance' : 'generate';
    session.initialFeedback = session.feedback.trim();
    session.attempt = 0;
    session.error = '';
    this._runRequest(entry, {
      mode: session.initialMode,
      currentValue: session.originalValue,
      feedback: session.initialFeedback,
      attempt: 0,
      runningKind: session.initialMode,
    });
  }

  _submitRefine(entry) {
    const session = this.session;
    if (!session || session.fieldId !== entry.meta.id || session.state !== 'preview' || !this.canAssist()) return;
    const followUp = session.followUp.trim();
    if (!followUp || !session.proposal.trim()) return;
    session.error = '';
    this._runRequest(entry, {
      mode: 'enhance',
      currentValue: session.proposal,
      feedback: followUp,
      attempt: 0,
      runningKind: 'refine',
    });
  }

  _submitTryAgain(entry) {
    const session = this.session;
    if (!session || session.fieldId !== entry.meta.id || session.state !== 'preview' || !this.canAssist()) return;
    session.error = '';
    session.attempt += 1;
    this._runRequest(entry, {
      mode: session.initialMode,
      currentValue: session.originalValue,
      feedback: session.initialFeedback,
      attempt: session.attempt,
      runningKind: session.initialMode,
    });
  }

  _submitRetry(entry) {
    const session = this.session;
    if (!session || session.fieldId !== entry.meta.id || session.state !== 'error' || !this.canAssist()) return;
    session.error = '';
    this._runRequest(entry, {
      mode: session.initialMode,
      currentValue: session.originalValue,
      feedback: session.initialFeedback,
      attempt: session.attempt,
      runningKind: session.initialMode,
    });
  }

  _cancelRunning(entry) {
    const session = this.session;
    if (!session || session.state !== 'running') return;
    const ctrl = session.controller;
    session.controller = null;
    session.requestSeq = ++this.requestSeq;
    session.runningKind = null;
    session.state = session.hasProposal ? 'preview' : 'compose';
    ctrl?.abort();
    const live = this.fields.get(session.fieldId) ?? entry;
    if (live) this._mountBar(live, {focus: true});
  }

  async _runRequest(entry, {mode, currentValue, feedback, attempt, runningKind}) {
    const session = this.session;
    if (!session) return;
    const seq = ++this.requestSeq;
    const controller = new AbortController();
    session.requestSeq = seq;
    session.controller = controller;
    session.state = 'running';
    session.runningKind = runningKind;
    session.error = '';
    this._mountBar(entry, {focus: false});

    const payload = {
      field_key: entry.meta.fieldKey,
      mode,
      style: this.selectedStyle,
      current_value: mode === 'enhance' ? currentValue : '',
      feedback,
      attempt,
      item_label: entry.meta.itemLabel ?? '',
      context: this._buildContext(entry.meta),
    };

    try {
      const res = await this.page.editor.host.assistPromptField(payload, {signal: controller.signal});
      if (this.session !== session || session.requestSeq !== seq || controller.signal.aborted) return;
      const text = typeof res?.text === 'string' ? res.text : '';
      if (!text.trim()) throw new Error('The AI returned an empty suggestion. Try again.');
      session.controller = null;
      session.runningKind = null;
      session.proposal = text;
      session.hasProposal = true;
      session.followUp = '';
      session.error = '';
      session.state = 'preview';
      const live = this.fields.get(session.fieldId) ?? entry;
      if (live) this._mountBar(live, {focus: true});
    } catch (err) {
      if (this.session !== session || session.requestSeq !== seq) return;
      session.controller = null;
      session.runningKind = null;
      if (controller.signal.aborted || err?.name === 'AbortError') {
        session.state = session.hasProposal ? 'preview' : 'compose';
      } else {
        session.error = String(err?.message || err || 'Could not generate suggestion.');
        session.state = session.hasProposal ? 'preview' : 'error';
      }
      const live = this.fields.get(session.fieldId) ?? entry;
      if (live) this._mountBar(live, {focus: true});
    }
  }

  _accept(entry) {
    const session = this.session;
    if (!session || session.fieldId !== entry.meta.id || session.state !== 'preview') return;
    const accepted = session.proposal;
    const live = this.fields.get(session.fieldId) ?? entry;
    this._clearSession({restoreFocus: false});
    if (!live) return;
    live.input.value = accepted;
    live.input.dispatchEvent(new Event('input', {bubbles: true}));
    live.input.focus?.();
  }
}

export class CastPage {
  constructor(editor) {
    ensureStyle();
    this.editor = editor;
    this.view = null;
    this.selectedId = null;
    this.note = '';
    this.drafts = new Map();
    this.replacing = null;
    this.addingPicture = false;
    this.choosingLook = null;
    this.lengths = new Map();
    this.playing = null;
    this.busy = false;
    this.aiBusy = false;
    this.aiStatus = '';
    this.aiError = false;
    this.refreshing = false;
    this.timer = null;
    this.asked = 0;
    this.castAssist = new CastFieldAssist(this);
    this.root = el('div', 'h3cc-cast');
    this.aiBar = this._createAiBar();
    this.noteEl = el('p', 'h3cc-note');
    this.noteEl.setAttribute('aria-live', 'polite');
    this.fieldset = el('fieldset', 'h3cc-fieldset');
    this.root.append(this.aiBar, this.noteEl, this.fieldset);
    this.preparation = editor.host.referenceCatalog ? new ReferencePreparationPanel(editor) : null;
    if (this.preparation) this.root.prepend(this.preparation.root);
  }

  _createAiBar() {
    const section = el('section', 'h3cc-ai-bar');
    section.setAttribute('aria-label', 'AI Cast Director');
    const head = el('div', 'h3cc-ai-head');
    head.append(
      el('span', 'h3cc-ai-title', 'AI Cast Director'),
      el('span', 'h3cc-ai-sub', 'Create, update, and bind characters, places, and props with AI'),
    );
    const controls = el('div', 'h3cc-ai-controls');
    this.aiInput = el('input', 'h3ct-text h3cc-ai-input');
    this.aiInput.type = 'text';
    this.aiInput.setAttribute('aria-label', 'Cast AI instruction');
    this.aiInput.placeholder = 'Describe characters/places to create or update, or leave blank to extract from story & clips';
    this.aiInput.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') {
        event.preventDefault();
        event.stopPropagation();
        this.runCastAi();
      }
    });
    this.aiModeSelect = el('select', 'h3ct-select h3cc-ai-mode');
    this.aiModeSelect.setAttribute('aria-label', 'Cast AI mode');
    for (const [value, label] of CAST_AI_MODES) this.aiModeSelect.append(option(value, label));
    this.aiRunBtn = button('Generate / Update Cast', 'Run AI Cast Director to create, update, and bind Cast entities',
      () => this.runCastAi(), 'h3ct-primary h3cc-ai-run');
    this.aiCancelBtn = button('Cancel', 'Cancel the running AI Cast job', () => this.cancelCastAi(), 'h3cc-ai-cancel');
    this.aiCancelBtn.hidden = true;
    controls.append(this.aiInput, this.aiModeSelect, this.aiRunBtn, this.aiCancelBtn);
    this.aiStatusEl = el('p', 'h3cc-ai-status');
    this.aiStatusEl.setAttribute('role', 'status');
    this.aiStatusEl.setAttribute('aria-live', 'polite');
    this.aiStatusEl.hidden = true;
    section.append(head, controls, this.aiStatusEl);
    return section;
  }

  _syncAiBar() {
    if (!this.aiBar) return;
    const locked = Boolean(this.editor.readOnly?.length);
    const disabled = locked || this.busy || this.aiBusy;
    if (this.aiInput) this.aiInput.disabled = disabled;
    if (this.aiModeSelect) this.aiModeSelect.disabled = disabled;
    if (this.aiRunBtn) this.aiRunBtn.disabled = disabled;
    if (this.aiCancelBtn) this.aiCancelBtn.hidden = !this.aiBusy;
    if (this.aiStatusEl) {
      setText(this.aiStatusEl, this.aiStatus || '');
      this.aiStatusEl.hidden = !this.aiStatus;
      this.aiStatusEl.classList.toggle('problem', Boolean(this.aiError));
    }
  }

  async runCastAi() {
    if (this.aiBusy || this.busy || this.editor.readOnly?.length) return null;
    const instruction = String(this.aiInput?.value ?? '').trim();
    const mode = this.aiModeSelect?.value || 'sync';
    if (typeof this.editor.host?.runStoryCast !== 'function') {
      this.aiError = true;
      this.aiStatus = 'AI Cast generation is unavailable on this host.';
      this._syncAiBar();
      return null;
    }
    this.aiBusy = true;
    this.aiError = false;
    this.aiStatus = 'Updating Cast with AI…';
    this._syncAiBar();
    this.render();
    try {
      const res = await this.editor.host.runStoryCast({
        instruction,
        mode,
        bindClips: true,
        onProgress: (view) => {
          const msg = view?.progress || view?.message;
          if (msg) {
            this.aiStatus = String(msg);
            this._syncAiBar();
          }
        },
      });
      if (instruction && this.aiInput) this.aiInput.value = '';
      const summaryParts = [];
      const changes = formatCastChanges(res?.cast_changes);
      if (changes) summaryParts.push(changes);
      const bound = Array.isArray(res?.bound_box_ids) ? res.bound_box_ids.length : 0;
      if (bound > 0) summaryParts.push(`bound ${bound} ${bound === 1 ? 'clip' : 'clips'}`);
      const notes = Array.isArray(res?.notes) ? res.notes.filter(Boolean) : [];
      this.aiStatus = summaryParts.length
        ? `${summaryParts.join('; ')}.`
        : (notes[0] || 'Cast is up to date.');
      this.aiError = false;
      this.viewSignature = null;
      if (this.editor.state.bible) await this.refresh({force: true});
      else this.render();
      return res;
    } catch (error) {
      this.aiError = true;
      this.aiStatus = error?.message || String(error);
      return null;
    } finally {
      this.aiBusy = false;
      this._syncAiBar();
      this.render();
    }
  }

  cancelCastAi() {
    this.editor.host?.cancelStoryJob?.();
  }

  destroy() {
    this.castAssist?.dispose();
    this.preparation?.destroy();
    this.refreshAbort?.abort();
    this.refreshAbort = null;
    this.inFlight = null;
    clearTimeout(this.timer);
    this.timer = null;
    this.stopPlaying();
  }

  bibleSignature(state = this.editor.state) {
    return JSON.stringify([
      state.bible ?? null,
      state.prompt ?? '',
      (state.boxes ?? []).map((box) => [box.id, box.prompt ?? '', box.cast ?? null, box.schedule ?? null,
        box.source ?? null, !!box.cut, !!box.new_scene, box.join ?? null]),
    ], (_k, v) => (typeof v === 'bigint' ? `${v}n` : v));
  }

  // The Cast registry status of the current Timeline, unless it changes before the answer comes.
  async refresh({force = false} = {}) {
    clearTimeout(this.timer);
    this.timer = null;
    if (!this.editor.state.bible) {
      this.refreshAbort?.abort();
      this.refreshAbort = null;
      this.inFlight = null;
      this.view = null;
      this.viewSignature = null;
      this.render();
      return;
    }
    const sig = this.bibleSignature(this.editor.state);
    if (!force && this.view && this.viewSignature === sig) {
      return;
    }
    if (!force && this.inFlight && this.inFlight.sig === sig) {
      return this.inFlight.promise;
    }
    this.refreshAbort?.abort();
    const controller = this.refreshAbort = new AbortController();
    const asked = ++this.asked;
    this.refreshing = true;
    const run = (async () => {
      let answer;
      try {
        answer = await this.editor.host.bible({action: 'status', timeline: this.editor.state}, {signal: controller.signal});
      } catch (error) {
        if (controller.signal.aborted || error?.name === 'AbortError') return;
        answer = {ok: false, error: error.message};
      }
      if (asked !== this.asked || controller.signal.aborted) return;
      this.refreshing = false;
      if (!answer?.ok) this.note = answer?.error ?? 'Cast status could not be read.';
      else if (this.bibleSignature(this.editor.state) === sig) {
        this.view = answer;
        this.viewSignature = sig;
      }
      this.render();
    })();
    const entry = {sig, promise: run};
    this.inFlight = entry;
    try { await run; } finally {
      if (this.inFlight === entry) this.inFlight = null;
      if (this.refreshAbort === controller) this.refreshAbort = null;
      if (asked === this.asked) this.refreshing = false;
    }
  }

  changed() {
    this.preparation?.refresh();
    this.render();
    clearTimeout(this.timer);
    this.timer = null;
    if (!this.editor.state.bible) {
      this.refreshAbort?.abort();
      this.refreshAbort = null;
      this.inFlight = null;
      this.view = null;
      this.viewSignature = null;
      return;
    }
    if (this.view && this.viewSignature === this.bibleSignature(this.editor.state)) return;
    this.timer = setTimeout(() => this.refresh(), 300);
  }

  open(entityId) {
    this.selectedId = entityId;
    this.render();
    this.root.dispatchEvent(new CustomEvent('h3c-show-page', {bubbles: true, detail: {page: 'cast'}}));
  }

  // Changes

  // Sends `body` with the current Timeline; the answer lands as one edit unless a box it changes, or the bible,
  // changed while it was computed. Returns whether it landed.
  async change(body, {clear = [], without = null, note = null} = {}) {
    if (this.busy || this.editor.readOnly?.length) return false;
    this.refreshAbort?.abort();
    this.refreshAbort = null;
    this.inFlight = null;
    const state = this.editor.state;
    const sentPrompts = new Map(state.boxes.map((box) => [box.id, box.prompt]));
    const sentPromptSpecs = new Map(state.boxes.map((box) => [box.id, JSON.stringify(box.prompt_spec ?? null)]));
    const sentBible = JSON.stringify(state.bible ?? null);
    const timeline = JSON.parse(model.serialize(state));
    const sentText = model.serialize(state), revision = this.editor.editRevision ?? 0;
    this.busy = true;
    this.render();
    let answer;
    try {
      answer = await this.editor.host.bible({...body, timeline});
    } catch (error) {
      answer = {ok: false, error: error.message};
    }
    this.busy = false;
    const now = this.editor.state;
    const find = (id) => now.boxes.find((box) => box.id === id);
    const touched = [...new Set([
      ...Object.keys(answer?.prompts ?? {}),
      ...Object.keys(answer?.prompt_specs ?? {}),
      ...Object.keys(answer?.casts ?? {}),
    ])];
    if (!answer?.ok) this.note = answer?.error ?? 'Cast could not be updated.';
    else if ((body.action === 'assign' && (this.editor.editRevision !== undefined && this.editor.editRevision !== revision
        || this.editor.promptForm?.hasDrafts() || model.serialize(now) !== sentText))
        || JSON.stringify(now.bible ?? null) !== sentBible
        || touched.some((id) => find(id)?.prompt !== sentPrompts.get(id)
          || JSON.stringify(find(id)?.prompt_spec ?? null) !== sentPromptSpecs.get(id))) {
      this.note = STALE;
    } else {
      if (body.action === 'assign') {
        if (answer.changed === false) { this.editor.promptForm?.focusSubject(answer.subject); return true; }
        const index = now.boxes.findIndex((b) => b.id === body.box), entity = now.bible.entities.find((e) => e.id === body.entity);
        const pictures = picturesAt(entity, now.boxes, index);
        const refs = this.editor.referenceOptions?.();
        const problem = refs && pictures.find((name) => !model.referenceEnabled(now, name)
          || !refs.some((ref) => ref.name === name && !ref.problem && !ref.conflict));
        if (problem) { this.note = `${problem} is missing, disabled or conflicting. Fix it before adding Cast.`; this.render(); return false; }
        if (this.editor.connectedSets) {
          const trial = structuredClone(now);
          if (answer.prompt_specs?.[body.box]) trial.boxes[index].prompt_spec = structuredClone(answer.prompt_specs[body.box]);
          trial.boxes[index].prompt = answer.prompts[body.box];
          const before = model.describeBox(now, index, this.editor.connectedSets(), this.editor.host.context()).problems;
          const problems = model.describeBox(trial, index, this.editor.connectedSets(), this.editor.host.context()).problems
            .filter((p) => !before.includes(p));
          if (problems.length) { this.note = problems.join(' '); this.render(); return false; }
        }
      }
      for (const key of clear) this.drafts.delete(key);
      this.note = note && !Object.keys(answer.prompts ?? {}).length ? note : noteFor(answer);
      if ('bible' in answer) now.bible = answer.bible;
      for (const [id, cast] of Object.entries(answer.casts ?? {})) find(id).cast = cast;
      for (const [id, spec] of Object.entries(answer.prompt_specs ?? {})) {
        const box = find(id);
        if (box) box.prompt_spec = structuredClone(spec);
      }
      for (const [id, prompt] of Object.entries(answer.prompts ?? {})) find(id).prompt = prompt;
      for (const [id, schedule] of Object.entries(answer.schedules ?? {})) find(id).schedule = schedule;
      if (without) {
        for (const box of now.boxes) if (box.schedule) box.schedule = scheduleWithout(box.schedule, ...without);
      }
      this.viewSignature = null;
      this.editor.commit();
      // A voice clip's card follows its character; the editor's commit() leaves the reference cards as they were.
      this.editor.renderRefmods();
      this.editor.host.undoStep?.();
      if (body.action === 'assign') this.editor.promptForm?.focusSubject(answer.subject);
      return true;
    }
    this.render();
    return false;
  }

  async addEntity(kind = 'character') {
    const current = this.editor.state.bible ? structuredClone(this.editor.state.bible) : {entities: [], next: 1};
    const number = nextEntityNumber(current);
    const made = {id: `e${number}`, kind, name: nextEntityName(current, kind), pictures: [], description: '', looks: []};
    current.entities.push(made);
    current.next = number + 1;
    if (await this.change({action: 'apply', bible: current}, {note: `Added ${made.name} to Cast.`})) {
      this.selectedId = made.id;
      this.replacing = null;
      this.addingPicture = false;
      this.choosingLook = null;
      this.render();
      return true;
    }
    return false;
  }

  applyEntity(next, options) {
    const bible = this.editor.state.bible;
    const entities = Array.isArray(bible?.entities) ? bible.entities : [];
    return this.change({action: 'apply', bible: {...structuredClone(bible),
      entities: entities.map((item) => item.id === next.id ? next : structuredClone(item))}}, options);
  }

  // What box `index` can pin: its scheduled characters, then its place. Nothing remembers props.
  pinTargets(index) {
    const {bible, boxes} = this.editor.state;
    if (!bible || !boxes[index]) return [];
    const schedule = scheduleFor(boxes[index], bible);
    const known = new Map((Array.isArray(bible.entities) ? bible.entities : []).map((entity) => [entity.id, entity]));
    const characters = (Array.isArray(schedule.entities) ? schedule.entities : []).map((id) => known.get(id)).filter((entity) => entity?.kind === 'character');
    const place = known.get(schedule.place);
    return [...characters, ...(place ? [place] : [])].map(({id, name}) => ({id, name}));
  }

  // Pins `seconds` into box `boxId`'s take for entity `entityId`, as one Cast edit. Returns whether it landed.
  async pin(entityId, boxId, seconds) {
    const {bible, boxes} = this.editor.state;
    const at = boxes.findIndex((box) => box.id === boxId);
    const entity = bible?.entities?.find((item) => item.id === entityId);
    if (at < 0 || !entity) return false;
    const frame = Math.min(Math.max(Math.round(seconds * model.FPS), 0), boxes[at].frames - 1);
    return this.applyEntity(withPin(entity, boxId, frame),
      {note: `Pinned clip ${at + 1} at ${model.seconds(frame)} s for ${entity.name}.`});
  }

  // The kept entity keeps its own voice clip, or takes the merged one's when it is a character without one; any other
  // clip leaves the Timeline.
  async merge(entity, into) {
    const bible = this.editor.state.bible;
    const rest = {...structuredClone(bible), entities: structuredClone(bible.entities.filter((item) => item.id !== entity.id))};
    const kept = rest.entities.find((item) => item.id === into);
    const passed = entity.voice_clip && kept?.kind === 'character' && !kept.voice_clip;
    if (passed) kept.voice_clip = entity.voice_clip;
    const edit = () => this.change({action: 'apply', bible: rest, links: mergeLinks(this.view, entity.id, into)},
      {without: [entity.id, into]});
    if (await (entity.voice_clip && !passed ? this.voiceEdit((state) => dropVoiceClip(state, entity.voice_clip), edit)
      : edit())) {
      this.selectedId = into;
      this.render();
    }
  }

  remove(entity) {
    const bible = this.editor.state.bible;
    const links = {};
    for (const item of this.view?.subjects ?? []) {
      if (item.entity === entity.id) (links[item.box] ??= {})[item.label] = null;
    }
    const edit = () => this.change({action: 'apply', bible: {...structuredClone(bible),
      entities: structuredClone(bible.entities.filter((item) => item.id !== entity.id))}, links}, {without: [entity.id]});
    return entity.voice_clip ? this.voiceEdit((state) => dropVoiceClip(state, entity.voice_clip), edit) : edit();
  }

  // A character that becomes a place or a prop leaves its voice clip.
  setKind(entity, kind) {
    const next = {...structuredClone(entity), kind};
    if (kind === 'character' || !entity.voice_clip) return this.applyEntity(next);
    delete next.voice_clip;
    return this.voiceEdit((state) => dropVoiceClip(state, entity.voice_clip), () => this.applyEntity(next));
  }

  // A Cast edit that also changes the Timeline's voice clips: `prepare(state)` changes them before `edit()` sends the
  // Timeline, so they land in its one Timeline edit; when it doesn't land, they and the reference switches go back.
  async voiceEdit(prepare, edit) {
    this.stopPlaying();
    const state = this.editor.state;
    const saved = {voice_clips: structuredClone(state.voice_clips), disabled_refs: structuredClone(state.disabled_refs)};
    prepare(state);
    let landed = false;
    try {
      landed = await edit();
    } finally {
      if (!landed) {
        for (const [key, value] of Object.entries(saved)) {
          if (value === undefined) delete state[key];
          else state[key] = value;
        }
        this.render();
      }
    }
    return landed;
  }

  // Upload… or a file dropped on a character's Voice clip row. The file is uploaded and read first, and a failure
  // shows its reason with nothing changed; then the character's slot, or the first free one, takes the file.
  async uploadClip(entity, file) {
    if (this.busy) return false;
    this.busy = true;
    this.note = 'Uploading the voice clip…';
    this.render();
    let upload = null;
    try {
      upload = await this.editor.host.uploadAudio(file);
    } catch (error) {
      this.note = error.message;
    }
    this.busy = false;
    const now = upload && this.entityNow(entity.id);
    if (!now) {
      if (upload) this.note = `${entity.name} was deleted while the clip was uploading.`;
      this.render();
      return false;
    }
    this.lengths.set(fileKey(upload.file), upload.duration);
    const slot = now.voice_clip ?? freeVoiceSlot(this.editor.state);
    return this.voiceEdit((state) => setVoiceClip(state, slot, upload.file),
      () => this.applyEntity({...structuredClone(now), voice_clip: slot}));
  }

  removeClip(entity) {
    const {voice_clip: slot, ...rest} = structuredClone(entity);
    return this.voiceEdit((state) => dropVoiceClip(state, slot), () => this.applyEntity(rest));
  }

  // Saves box `boxId`'s schedule as one Timeline edit.
  saveSchedule(boxId, schedule) {
    const box = this.editor.state.boxes.find((item) => item.id === boxId);
    if (!box || this.busy) return;
    box.schedule = schedule;
    this.editor.commit();
  }

  async addToClip(boxId, entityId) {
    if (this.editor.promptDraftsReady?.() === false) return false;
    if (this.editor.pickedLayer?.()) this.editor.pick(boxId);
    return this.change({action: 'assign', box: boxId, entity: entityId});
  }

  // Rendering

  pictures() {
    return this.editor.referenceOptions().filter((ref) => ref.name.startsWith('image'));
  }

  // The wording in force at box `index`, as the last status gave it.
  wordingAt(entity, index) {
    const look = this.view?.in_force?.[entity.id]?.[index] ?? 0;
    return look ? (entity.looks ?? [])[look - 1]?.description ?? entity.description : entity.description;
  }

  // Box `boxId`'s subjects as chips for the Box page: a linked chip opens its entity, an unlinked one offers Link….
  // With a schedule, the chips show its entities instead, each with ×, then Add from Cast and Place.
  chips(boxId) {
    const bible = this.editor.state.bible;
    const box = this.editor.state.boxes.find((item) => item.id === boxId);
    if (!bible || !box) return [];
    const entities = Array.isArray(bible.entities) ? bible.entities : [];
    const names = new Map(entities.map((entity) => [entity.id, entity.name]));
    const found = chipsFor(bible, this.view, this.editor.state.boxes, boxId);
    const unlinked = (chip) => this.unlinkedChip(chip, bible, boxId);
    if (!box.schedule) {
      return [...found.map((chip) => (chip.entity ? this.linkedChip(chip, names) : unlinked(chip))),
        this.scheduleAdd(box)];
    }
    const linked = new Map(found.filter((chip) => chip.entity).map((chip) => [chip.entity, chip]));
    const scheduled = Array.isArray(box.schedule.entities) ? box.schedule.entities : [];
    return [...scheduled.filter((id) => names.has(id))
      .map((id) => this.scheduledChip(box, id, linked.get(id), names)),
    this.scheduleAdd(box), this.schedulePlace(box), ...found.filter((chip) => !chip.entity).map(unlinked)];
  }

  linkedChip(chip, names) {
    const node = button('', `Open ${names.get(chip.entity)} on the Cast page`, () => this.open(chip.entity), 'h3cc-chip');
    node.append(el('span', 'h3cc-chip-text', chip.text));
    return node;
  }

  unlinkedChip(chip, bible, boxId) {
    const node = el('span', 'h3cc-chip unlinked');
    const link = el('select', 'h3ct-select');
    link.setAttribute('aria-label', `Link ${chip.label} to an entity`);
    const entities = Array.isArray(bible?.entities) ? bible.entities : [];
    link.append(option('', 'Link…'), ...entities.map((entity) => option(entity.id, entity.name)),
      option('new', 'New entity from this line'));
    link.disabled = this.busy;
    link.addEventListener('change', () => {
      if (link.value) this.change({action: 'apply', bible, links: {[boxId]: {[chip.label]: link.value}}});
    });
    node.append(el('span', 'h3cc-chip-text', chip.text), link);
    return node;
  }

  scheduledChip(box, id, chip, names) {
    const name = names.get(id);
    const node = el('span', 'h3cc-chip scheduled');
    const open = button('', `Open ${name} on the Cast page`, () => this.open(id), 'h3cc-chip-open');
    open.append(el('span', 'h3cc-chip-text', chip?.text ?? name));
    const remove = button('×', `Remove ${name} from schedule; prompt text stays in place`, () => this.saveSchedule(box.id,
      scheduleWithout(box.schedule, id)), 'h3cc-chip-remove');
    remove.setAttribute('aria-label', `Remove ${name} from this clip`);
    remove.dataset.key = `schedule-remove-${id}`;
    remove.disabled = this.busy;
    node.append(open, remove);
    return node;
  }

  // Add from Cast lists the characters and props not yet in the box's schedule/cast.
  scheduleAdd(box) {
    const bible = this.editor.state.bible;
    const entities = Array.isArray(bible?.entities) ? bible.entities : [];
    const schedule = scheduleFor(box, bible);
    const choices = entities.filter((entity) => entity.kind !== 'place'
      && (!schedule.entities.includes(entity.id) || !Object.values(box.cast ?? {}).includes(entity.id)));
    const add = el('select', 'h3ct-select');
    add.dataset.key = 'schedule-add';
    add.title = 'Add a character or prop to who is in this clip';
    add.setAttribute('aria-label', 'Add from Cast');
    add.append(option('', 'Add from Cast'), ...choices.map((entity) => option(entity.id, entity.name)));
    add.disabled = this.busy || !choices.length;
    add.addEventListener('change', () => {
      if (add.value) this.addToClip(box.id, add.value);
    });
    return add;
  }

  schedulePlace(box) {
    const place = el('select', 'h3ct-select');
    const entities = Array.isArray(this.editor.state.bible?.entities) ? this.editor.state.bible.entities : [];
    place.dataset.key = 'schedule-place';
    place.setAttribute('aria-label', 'Where this clip takes place');
    place.append(option('', 'No place'), ...entities.filter((entity) => entity.kind === 'place')
      .map((entity) => option(entity.id, entity.name)));
    place.value = box.schedule.place ?? '';
    place.disabled = this.busy;
    place.addEventListener('change', () => place.value ? this.addToClip(box.id, place.value)
      : this.saveSchedule(box.id, {...box.schedule, place: null}));
    const node = el('label', 'h3cc-chip-field');
    node.append(el('span', 'h3ct-label', 'Place'), place);
    return node;
  }

  render() {
    this._syncAiBar();
    const active = this.root.contains(document.activeElement) ? document.activeElement : null;
    const focused = active?.dataset.key ?? null;
    const range = active && typeof active.selectionStart === 'number' ? [active.selectionStart, active.selectionEnd] : null;
    const bible = this.editor.state.bible ?? null;
    setText(this.noteEl, this.note);
    this.noteEl.hidden = !this.note;
    this.fieldset.disabled = this.busy || this.aiBusy;
    this.castAssist?.beginRender();
    const parts = [];
    const addActions = el('div', 'h3cc-actions');
    addActions.append(button('+ Add entity', 'Add a character, place, or prop to Cast', () => this.addEntity(), 'h3ct-primary'));
    if (!bible || !(bible.entities ?? []).length) {
      parts.push(el('p', 'h3cc-intro', EMPTY_CAST));
      parts.push(this.styleRow(bible ?? {entities: [], next: 1}));
      parts.push(addActions);
    } else {
      const entities = bible.entities ?? [];
      if (!entities.some((item) => item.id === this.selectedId)) this.selectedId = entities[0]?.id ?? null;
      const selected = entities.find((item) => item.id === this.selectedId);
      parts.push(this.styleRow(bible), addActions, this.list(bible));
      if (selected) parts.push(this.detail(selected, bible));
    }
    // The controls' listeners hold the state they were drawn from; while it is the same, equal markup keeps them.
    const stashedBarParent = this.castAssist?.stashBarForDiff() ?? null;
    const drawn = parts.filter(Boolean), from = [this.editor.state, bible, this.view];
    if (from.every((item, index) => item === this.drawnFrom?.[index]) && drawsSame(this.fieldset, drawn)) {
      this.castAssist?.restoreStashedBar(stashedBarParent);
      this.editor.renderCastChips();
      return;
    }
    this.drawnFrom = from;
    this.fieldset.replaceChildren(...drawn);
    this.castAssist?.commitRender();
    const again = focused && [...this.fieldset.querySelectorAll('[data-key]')].find((node) => node.dataset.key === focused);
    if (again && !this.busy && !this.aiBusy) {
      again.focus();
      if (range && typeof again.setSelectionRange === 'function') again.setSelectionRange(...range);
    }
    this.editor.renderCastChips();
  }

  thumbnail(picture) {
    const ref = this.pictures().find((item) => item.name === picture);
    if (!ref?.preview) return el('span', 'h3cc-mark', '◇');
    const image = el('img', 'h3cc-thumb');
    image.alt = '';
    image.src = ref.preview;
    return image;
  }

  list(bible) {
    const list = el('div', 'h3cc-list');
    for (const row of castRows(bible, this.view, this.editor.state.boxes)) {
      const item = button('', `Show ${row.name}`, () => {
        this.selectedId = row.id;
        this.replacing = null;
        this.addingPicture = false;
        this.choosingLook = null;
        this.render();
      }, 'h3cc-row');
      item.dataset.entity = row.id;
      item.setAttribute('aria-pressed', String(row.id === this.selectedId));
      const meta = el('span', 'h3cc-meta');
      meta.append(el('span', 'h3cc-kind', row.kind));
      if (row.boxes) meta.append(el('span', 'h3cc-where', `${/[,–]/.test(row.boxes) ? 'clips' : 'clip'} ${row.boxes}`));
      if (row.looks > 1) meta.append(el('span', 'h3cc-looks', `${row.looks} looks`));
      item.append(this.thumbnail(row.picture), el('span', 'h3cc-name', row.name), meta);
      list.append(item);
    }
    return list;
  }

  styleRow(bible) {
    const [text, apply] = this.draft('bible|style', bible?.style?.look ?? '', 2, 'Style of every clip',
      (value) => this.change({action: 'apply', bible: withStyle(this.editor.state.bible ?? {entities: [], next: 1}, value)},
        {clear: ['bible|style'], note: STYLE_SAVED}), 'style-apply', SAVE_TITLE);
    text.placeholder = 'The look every clip shares, such as the medium, light and colour';
    const row = el('div', 'h3cc-field h3cc-bible-style');
    const head = el('div', 'h3cc-field-head');
    head.append(el('span', 'h3ct-label', 'Visual style'));
    this.castAssist?.attach(row, head, text, {
      id: 'cast_style',
      fieldKey: 'cast_style',
      label: 'visual style',
      itemLabel: 'Visual style',
    });
    row.append(head, text, apply);
    return row;
  }

  // A text control that keeps its draft across renders; Esc puts the saved text back.
  draft(key, saved, rows, label, onApply, applyKey, title = SAVE_TITLE) {
    const area = el('textarea', 'h3ct-text');
    area.rows = rows;
    area.dataset.key = key.split('|')[1];
    area.setAttribute('aria-label', label);
    area.value = this.drafts.get(key) ?? saved;
    const apply = button('Save', title, () => onApply(area.value), 'h3ct-primary');
    apply.dataset.key = applyKey;
    apply.hidden = area.value === saved;
    area.addEventListener('input', () => {
      if (area.value === saved) this.drafts.delete(key);
      else this.drafts.set(key, area.value);
      apply.hidden = area.value === saved;
    });
    area.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape') return;
      this.drafts.delete(key);
      area.value = saved;
      apply.hidden = true;
    });
    return [area, apply];
  }

  // The picture of the look from box `at`, or the hint when its boxes keep another one, and the picker to choose it.
  lookPicture(entity, look, at, images) {
    const boxes = this.editor.state.boxes;
    const shown = look.pictures?.[0] ?? '';
    const part = el('div', 'h3cc-pictures h3cc-look-picture');
    if (shown) part.append(referenceChip(images.find((ref) => ref.name === shown) ?? {name: shown, missing: true}));
    else if (picturesAt(entity, boxes, at - 1).length) {
      part.append(el('span', 'h3cc-hint', `No picture: these clips keep ${entity.name}'s picture and say the change in words.`));
    }
    const choose = button('Picture…', 'Choose the picture that shows this look', () => {
      this.choosingLook = this.choosingLook === look.from ? null : look.from;
      this.render();
    });
    choose.dataset.key = `look-picture:${look.from}`;
    part.append(choose);
    if (this.choosingLook !== look.from) return [part];
    const picker = el('div', 'h3cc-picker');
    fillPicturePicker(picker, {value: shown, refs: images, none: true, label: `Picture for the look from clip ${at}`},
      (value) => {
        this.choosingLook = null;
        if (value !== shown) this.applyEntity(withLookPicture(entity, look.from, value, boxes));
        else this.render();
      });
    const upload = this.uploadInto('Upload a picture into the Timeline and make it the picture of this look', (slot) => {
      this.choosingLook = null;
      const now = this.entityNow(entity.id);
      return now?.looks.some((item) => item.from === look.from)
        ? this.applyEntity(withLookPicture(now, look.from, slot, this.editor.state.boxes)) : false;
    });
    return [part, picker, upload];
  }

  entityNow(id) {
    return this.editor.state.bible?.entities?.find((item) => item.id === id);
  }

  // Upload… after a picture picker: the uploaded picture rides in the bible edit `edit(slot)` makes, and leaves again
  // when that edit doesn't land.
  uploadInto(title, edit) {
    const row = el('div', 'h3cc-actions h3cc-upload');
    row.append(button('Upload…', title, () => this.editor.pictures.addTo(edit, (text) => {
      if (!text) return;
      this.note = text;
      this.render();
    })));
    return row;
  }

  // The entity's pins, newest first; a pin whose box is gone, or that is past its box's end, has no effect.
  pinList(entity) {
    const boxes = this.editor.state.boxes;
    const list = el('div', 'h3cc-field h3cc-pins');
    list.append(el('span', 'h3ct-label', 'Pinned moments'));
    for (const pin of [...entity.pins ?? []].reverse()) {
      const at = numberOf(boxes, pin.box);
      const lost = !at || pin.frame >= boxes[at - 1].frames;
      const remove = button('Remove', 'Remove this pinned moment', () => this.applyEntity(withoutPin(entity, pin)));
      remove.dataset.key = `pin-remove:${pin.box}:${pin.frame}`;
      const row = el('div', 'h3cc-actions h3cc-pin');
      row.append(el('span', null, `Clip ${at || 'missing'} · ${model.seconds(pin.frame)} s${lost ? ' · has no effect' : ''}`),
        remove);
      list.append(row);
    }
    if (!entity.pins?.length) {
      list.append(el('span', 'h3cc-hint', 'None yet. Pause a clip’s take in the Studio and use Pin for… to remember '
        + `how ${entity.name} looks there.`));
    }
    return list;
  }

  // The clip's length in seconds, from its upload or asked once per file; null until it is known.
  clipLength(file) {
    const key = fileKey(file);
    if (!this.lengths.has(key)) {
      this.lengths.set(key, null);
      this.editor.host.audioInfo?.(file)?.then((info) => {
        if (!Number.isFinite(info?.duration)) return;
        this.lengths.set(key, info.duration);
        this.render();
      }, () => {});
    }
    return this.lengths.get(key);
  }

  togglePlay(clip) {
    const same = this.playing?.slot === clip.slot;
    this.stopPlaying();
    if (!same) {
      const audio = new Audio(this.editor.host.viewUrl(clip.file));
      const playing = {slot: clip.slot, audio};
      const done = () => {
        if (this.playing !== playing) return;
        this.playing = null;
        this.render();
      };
      this.playing = playing;
      audio.addEventListener('ended', done);
      audio.play().catch(() => {
        if (this.playing === playing) this.note = `Could not play ${clip.file.filename}.`;
        done();
      });
    }
    this.render();
  }

  stopPlaying() {
    this.playing?.audio.pause();
    this.playing = null;
  }

  // A character's voice clip: Upload…, or a file dropped on the row; with a clip, its file name and length, Play,
  // Upload… to replace the file and Remove.
  voiceClipRow(entity) {
    const clip = voiceClipOf(this.editor.state, entity);
    const row = el('div', 'h3cc-field h3cc-voice-clip');
    const input = el('input');
    input.type = 'file';
    input.accept = 'audio/*';
    input.hidden = true;
    input.addEventListener('change', () => {
      const [file] = input.files ?? [];
      input.value = '';
      if (file) this.uploadClip(entity, file);
    });
    // ComfyUI loads a file dropped anywhere on the page, so the row keeps its drops to itself.
    row.addEventListener('dragover', (event) => {
      if (!event.dataTransfer?.types.includes('Files')) return;
      event.preventDefault();
      event.stopPropagation();
    });
    row.addEventListener('drop', (event) => {
      const [file] = event.dataTransfer?.files ?? [];
      if (!file) return;
      event.preventDefault();
      event.stopPropagation();
      this.uploadClip(entity, file);
    });
    const actions = el('div', 'h3cc-actions');
    const length = clip ? this.clipLength(clip.file) : null;
    if (clip) {
      const playing = this.playing?.slot === clip.slot;
      const play = button(playing ? 'Stop' : 'Play', playing ? 'Stop the voice clip' : `Play ${entity.name}’s voice clip`,
        () => this.togglePlay(clip));
      play.dataset.key = 'voice-clip-play';
      actions.append(el('span', 'h3cc-clip', length == null ? clip.file.filename
        : `${clip.file.filename} · ${length.toFixed(1)} s`), play);
    }
    const title = clip ? `Upload another file for ${entity.name}’s voice; the clips keep @${clip.slot}`
      : `Upload a recording of ${entity.name}’s voice, or drop one here; the clips where ${entity.name} speaks send it to H3`;
    const upload = button('Upload…', title, () => input.click());
    upload.dataset.key = 'voice-clip-upload';
    actions.append(upload);
    if (clip) {
      const remove = button('Remove', `Take ${entity.name}’s voice clip out of the Timeline`, () => this.removeClip(entity));
      remove.dataset.key = 'voice-clip-remove';
      actions.append(remove);
    }
    row.append(el('span', 'h3ct-label', 'Voice clip'), actions, input);
    if (length > LONG_CLIP_SECONDS) row.append(el('span', 'h3cc-hint', LONG_CLIP));
    return row;
  }

  detail(entity, bible) {
    const boxes = this.editor.state.boxes;
    const others = bible.entities.filter((item) => item.id !== entity.id);
    const section = el('section', 'h3cc-detail');
    section.setAttribute('aria-label', entity.name);

    const name = el('input', 'h3ct-text');
    name.type = 'text';
    name.dataset.key = 'name';
    name.value = this.drafts.get(`${entity.id}|name`) ?? entity.name;
    name.addEventListener('input', () => this.drafts.set(`${entity.id}|name`, name.value));
    name.addEventListener('change', () => {
      if (name.value.trim() === entity.name) return;
      this.applyEntity({...structuredClone(entity), name: name.value.trim()}, {clear: [`${entity.id}|name`]});
    });
    name.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape') return;
      this.drafts.delete(`${entity.id}|name`);
      name.value = entity.name;
    });
    const kind = el('select', 'h3ct-select');
    kind.dataset.key = 'kind';
    kind.append(...KINDS.map((value) => option(value, value)));
    kind.value = entity.kind;
    kind.addEventListener('change', () => this.setKind(entity, kind.value));
    const fields = el('div', 'h3cc-fields');
    fields.append(field('Name', name), field('Kind', kind));

    const images = this.pictures();
    const entityPictures = Array.isArray(entity.pictures) ? entity.pictures : [];
    const pictures = el('div', 'h3cc-pictures');
    for (const picture of entityPictures) {
      const chip = el('span', 'h3cc-picture');
      chip.dataset.picture = picture;
      chip.append(referenceChip(images.find((ref) => ref.name === picture) ?? {name: picture, missing: true}),
        button('Replace…', `Replace @${picture} with another picture`, () => {
          this.addingPicture = false;
          this.replacing = this.replacing === picture ? null : picture;
          this.render();
        }),
        button('×', `Remove @${picture} from ${entity.name}`, () => {
          this.replacing = null;
          this.applyEntity({...structuredClone(entity), pictures: entityPictures.filter((slot) => slot !== picture)});
        }));
      pictures.append(chip);
    }
    pictures.append(button('+ Picture…', `Assign a reference picture to ${entity.name}`, () => {
      this.replacing = null;
      this.addingPicture = !this.addingPicture;
      this.render();
    }));
    const parts = [fields, field('Pictures', pictures)];
    if (entityPictures.includes(this.replacing)) {
      const from = this.replacing;
      const picker = el('div', 'h3cc-picker');
      fillPicturePicker(picker, {value: from, refs: images, none: false, label: `Replace @${from}`}, (value) => {
        this.replacing = null;
        if (value && value !== from) this.applyEntity(replacePicture(entity, from, value));
        else this.render();
      });
      parts.push(picker, this.uploadInto(`Upload a picture into the Timeline and use it instead of @${from}`,
        (slot) => {
          this.replacing = null;
          const now = this.entityNow(entity.id);
          return now?.pictures?.includes(from) ? this.applyEntity(replacePicture(now, from, slot)) : false;
        }));
    } else if (this.addingPicture) {
      const picker = el('div', 'h3cc-picker');
      fillPicturePicker(picker, {value: '', refs: images, none: false, label: `Add picture for ${entity.name}`}, (value) => {
        this.addingPicture = false;
        if (value && !entityPictures.includes(value)) {
          this.applyEntity({...structuredClone(entity), pictures: [...entityPictures, value]});
        } else {
          this.render();
        }
      });
      parts.push(picker, this.uploadInto(`Upload a picture into the Timeline and assign it to ${entity.name}`,
        (slot) => {
          this.addingPicture = false;
          const now = this.entityNow(entity.id);
          return now ? this.applyEntity({...structuredClone(now), pictures: [...new Set([...(now.pictures ?? []), slot])]}) : false;
        }));
    }

    const strip = el('div', 'h3cc-strip');
    strip.setAttribute('aria-label', `Where ${entity.name} appears`);
    for (const cell of stripCells(entity, this.view, boxes)) {
      const look = cell.look ? `look from clip ${numberOf(boxes, (entity.looks ?? [])[cell.look - 1]?.from)}` : 'description';
      const title = cell.look == null ? `Clip ${cell.number} · not scheduled` : `Clip ${cell.number} · ${look}`;
      const node = button(String(cell.number), title, () => this.editor.select(cell.number - 1), 'h3cc-cell');
      node.dataset.box = cell.box;
      node.dataset.look = cell.look == null ? '' : String(cell.look);
      node.classList.toggle('empty', cell.look == null);
      node.classList.toggle('selected', cell.number - 1 === this.editor.selected);
      if (cell.look != null) node.style.background = LOOK_COLORS[cell.look % LOOK_COLORS.length];
      strip.append(node);
    }
    parts.push(field('Clips', strip));

    const [description, applyDescription] = this.draft(`${entity.id}|description`, entity.description, 3,
      `${entity.name} description`, (text) => this.applyEntity({...structuredClone(entity), description: text},
        {clear: [`${entity.id}|description`]}), 'description-apply');
    const describe = el('div', 'h3cc-field');
    const describeHead = el('div', 'h3cc-field-head');
    describeHead.append(el('span', 'h3ct-label', 'Description'));
    this.castAssist?.attach(describe, describeHead, description, {
      id: `${entity.id}:cast_description`,
      fieldKey: 'cast_description',
      label: `${entity.name} description`,
      itemLabel: entity.name,
      entity,
    });
    describe.append(describeHead, description, applyDescription);
    const [voice, applyVoice] = this.draft(`${entity.id}|voice`, entity.voice ?? '', 1, `${entity.name} voice`,
      (text) => this.applyEntity(withVoice(entity, text), {clear: [`${entity.id}|voice`], note: VOICE_SAVED}),
      'voice-apply', SAVE_TITLE);
    voice.placeholder = 'How they sound when they speak';
    const speaks = el('div', 'h3cc-field');
    const speaksHead = el('div', 'h3cc-field-head');
    speaksHead.append(el('span', 'h3ct-label', 'Voice'));
    this.castAssist?.attach(speaks, speaksHead, voice, {
      id: `${entity.id}:cast_voice`,
      fieldKey: 'cast_voice',
      label: `${entity.name} voice`,
      itemLabel: entity.name,
      entity,
    });
    speaks.append(speaksHead, voice, applyVoice);
    parts.push(describe, speaks);
    if (entity.kind === 'character') parts.push(this.voiceClipRow(entity));

    for (const look of (entity.looks ?? [])) {
      const row = el('div', 'h3cc-look');
      row.dataset.lookBox = look.from;
      const where = el('select', 'h3ct-select');
      where.dataset.key = `look-box:${look.from}`;
      where.setAttribute('aria-label', 'Look starts at');
      const at = numberOf(boxes, look.from);
      if (!at) where.append(option('', 'clip missing'));
      boxes.forEach((box, index) => {
        const choice = option(box.id, `From clip ${index + 1}`);
        choice.disabled = box.id !== look.from && (entity.looks ?? []).some((other) => other.from === box.id);
        where.append(choice);
      });
      where.value = at ? look.from : '';
      where.addEventListener('change', () => {
        if (where.value && where.value !== look.from) {
          this.applyEntity(withLook(withoutLook(entity, look.from), where.value, look.description, boxes, look.pictures));
        }
      });
      const key = `${entity.id}|look:${look.from}`;
      const [text, apply] = this.draft(key, look.description, 2, `Look from clip ${at || 'missing'}`,
        (value) => this.applyEntity(withLook(entity, look.from, value, boxes), {clear: [key]}), `look-apply:${look.from}`);
      const actions = el('div', 'h3cc-actions');
      actions.append(where, apply);
      this.castAssist?.attach(row, actions, text, {
        id: `${entity.id}:cast_look:${look.from}`,
        fieldKey: 'cast_look',
        label: `${entity.name} look from clip ${at || 'missing'}`,
        itemLabel: entity.name,
        entity,
        look,
      });
      actions.append(button('Delete', 'Delete this look; existing clip prompts stay unchanged',
        () => this.applyEntity(withoutLook(entity, look.from))));
      row.append(actions, text);
      if (at) row.append(...this.lookPicture(entity, look, at, images));
      parts.push(row);
    }
    const index = this.editor.selected;
    const box = boxes[index];
    const addLook = button(`+ Look from clip ${index + 1}`, 'Start a look at the selected clip, from the wording in force there',
      () => this.applyEntity(withLook(entity, box.id, this.wordingAt(entity, index), boxes)));
    addLook.disabled = !box || (entity.looks ?? []).some((look) => look.from === box.id);
    parts.push(addLook);
    if (entity.kind !== 'prop' || entity.pins?.length) parts.push(this.pinList(entity));

    const merge = el('select', 'h3ct-select');
    merge.dataset.key = 'merge';
    merge.setAttribute('aria-label', `Merge ${entity.name} into another entity`);
    merge.append(option('', 'Merge into…'), ...others.map((other) => option(other.id, other.name)));
    merge.disabled = !others.length;
    merge.addEventListener('change', () => { if (merge.value) this.merge(entity, merge.value); });
    const actions = el('div', 'h3cc-actions');
    actions.append(merge, button('Delete entity', `Delete ${entity.name}; its subjects become unlinked and no prompt changes`,
      () => this.remove(entity)));
    parts.push(actions);
    section.append(...parts);
    return section;
  }
}
