// Studio pictures as the film holds them: which slots are free, what a picture is to a picture list, and adding or
// removing one. No page code, so the film core and the Canvas board function can use it.
import * as model from './h3c_timeline_model.mjs?v=125a5ad4cf64';

const FIRST_SLOT = 17;

// A slot something still names is not free, so a new picture never takes over a removed one's mentions.
function namedSlots(state) {
  const names = new Set();
  for (const text of [state.prompt, ...state.boxes.map((box) => box.prompt)]) {
    for (const {name} of model.mentions(text)) names.add(name);
  }
  for (const box of state.boxes) for (const name of [box.first, box.last]) if (name) names.add(name);
  for (const entity of Array.isArray(state.bible?.entities) ? state.bible.entities : []) {
    if (!entity || typeof entity !== 'object') continue;
    for (const name of Array.isArray(entity.pictures) ? entity.pictures : []) names.add(name);
    for (const look of Array.isArray(entity.looks) ? entity.looks : []) for (const name of Array.isArray(look?.pictures) ? look.pictures : []) names.add(name);
  }
  return names;
}

const heldSlots = (state) => [...(state.pictures ?? []), ...(state.refmods ?? [])].map((item) => item?.slot).filter(Boolean);

// The first `count` slots from image17 up that no picture or RefMod holds and nothing in the Timeline names.
export function freeSlots(state, count = 1) {
  const used = new Set([...heldSlots(state), ...namedSlots(state)]);
  const free = [];
  for (let number = FIRST_SLOT; free.length < count; number++) {
    if (!used.has(`image${number}`)) free.push(`image${number}`);
  }
  return free;
}

// The number of the highest image slot the Timeline holds or names, or 0.
export function highestSlot(state) {
  let highest = 0;
  for (const name of [...heldSlots(state), ...namedSlots(state)]) {
    const number = /^image([1-9]\d*)$/.exec(name)?.[1];
    if (number) highest = Math.max(highest, Number(number));
  }
  return highest;
}

export function pictureRefs(state, viewUrl) {
  return (state.pictures ?? []).map((picture) => ({name: picture.slot, title: picture.title || picture.file.filename,
    file: picture.file.filename, mediaFile: picture.file, preview: viewUrl(picture.file), studio: true}));
}

export function usedBy(state, slot) {
  const numbers = state.boxes.flatMap((box, index) => box.first === slot || box.last === slot
    || model.mentions(box.prompt).some((item) => item.name === slot) ? [index + 1] : []);
  if (!numbers.length) return '';
  const last = numbers.at(-1);
  const boxes = numbers.length === 1 ? `Box ${last}` : numbers.length === 2 ? `Box ${numbers[0]} and box ${last}`
    : `Boxes ${numbers.slice(0, -1).join(', ')} and ${last}`;
  return `${boxes} used @${slot}.`;
}

export function addPictures(state, uploads) {
  const free = freeSlots(state, uploads.length);
  state.pictures ??= [];
  return uploads.map((upload, index) => {
    state.pictures.push({slot: free[index], file: upload.file});
    return free[index];
  });
}

export function removePicture(state, slot) {
  state.pictures = (state.pictures ?? []).filter((picture) => picture.slot !== slot);
  if (state.disabled_refs) state.disabled_refs = state.disabled_refs.filter((name) => name !== slot);
  if (state.reference_descriptions) delete state.reference_descriptions[slot];
}
