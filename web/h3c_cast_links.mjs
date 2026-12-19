// Who is in a clip, as the film says it. No page code, so the Canvas board function can use it.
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
