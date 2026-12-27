// Progressive disclosure for optional canvas sockets on H3C_Timeline nodes.
// Unconnected optional sockets are collapsed by default so new creators see core
// model and continuity sockets first; connected sockets always stay visible.

const SINGLE_OPTIONAL_SOCKETS = new Set([
  'still_recipe',
  'still_image',
  'story',
  'text_generator',
]);

const AUTOGROW_OPTIONAL_GROUPS = [
  { group: 'images', prefix: 'images.', slotPattern: /^images\.image\d+$/ },
  { group: 'audios', prefix: 'audios.', slotPattern: /^audios\.audio\d+$/ },
  { group: 'videos', prefix: 'videos.', slotPattern: /^videos\.video\d+$/ },
  { group: 'video_audios', prefix: 'video_audios.', slotPattern: /^video_audios\.video_audio\d+$/ },
];

const OPTIONAL_ORDER = [
  'images',
  'audios',
  'videos',
  'video_audios',
  'still_recipe',
  'still_image',
  'story',
  'text_generator',
];

export function optionalSocketGroup(input) {
  const name = typeof input === 'string' ? input : input?.name;
  if (!name) return null;
  if (SINGLE_OPTIONAL_SOCKETS.has(name)) return name;
  for (const entry of AUTOGROW_OPTIONAL_GROUPS) {
    if (name === entry.group || entry.slotPattern.test(name)) return entry.group;
  }
  return null;
}

export function isOptionalCanvasSocket(input) {
  if (!input || input.widget != null) return false;
  return optionalSocketGroup(input) !== null;
}

function optionalSortKey(slot) {
  const group = optionalSocketGroup(slot);
  const groupIndex = OPTIONAL_ORDER.indexOf(group);
  const numMatch = /(\d+)$/.exec(slot?.name ?? '');
  return [groupIndex === -1 ? 999 : groupIndex, numMatch ? Number(numMatch[1]) : 0, slot?.name ?? ''];
}

function compareSlots(a, b) {
  const ka = optionalSortKey(a);
  const kb = optionalSortKey(b);
  if (ka[0] !== kb[0]) return ka[0] - kb[0];
  if (ka[1] !== kb[1]) return ka[1] - kb[1];
  return ka[2].localeCompare(kb[2]);
}

function cloneSlotDescriptor(slot) {
  const copy = {
    name: slot.name,
    type: slot.type,
  };
  if (slot.shape !== undefined) copy.shape = slot.shape;
  if (slot.localized_name !== undefined) copy.localized_name = slot.localized_name;
  if (slot.label !== undefined) copy.label = slot.label;
  if (slot.dir !== undefined) copy.dir = slot.dir;
  if (slot.group !== undefined) copy.group = slot.group;
  return copy;
}

export function hasCollapsedOptionalSockets(node) {
  return Array.isArray(node?._h3cCollapsedOptionalInputs) && node._h3cCollapsedOptionalInputs.length > 0;
}

export function optionalSocketsExpanded(node) {
  return Boolean(node?.properties?.h3c_show_optional_sockets);
}

export function syncOptionalSockets(node, { expanded = optionalSocketsExpanded(node) } = {}) {
  if (!node || !Array.isArray(node.inputs)) return { collapsed: 0, restored: 0 };
  node._h3cCollapsedOptionalInputs ??= [];

  if (expanded) {
    if (!node._h3cCollapsedOptionalInputs.length) return { collapsed: 0, restored: 0 };
    const existing = new Set(node.inputs.map((input) => input.name));
    const toRestore = [...node._h3cCollapsedOptionalInputs]
      .filter((slot) => !existing.has(slot.name))
      .sort(compareSlots);
    node._h3cCollapsedOptionalInputs = [];
    let restored = 0;
    for (const slot of toRestore) {
      const extra = {};
      if (slot.shape !== undefined) extra.shape = slot.shape;
      if (slot.localized_name !== undefined) extra.localized_name = slot.localized_name;
      if (slot.label !== undefined) extra.label = slot.label;
      if (slot.dir !== undefined) extra.dir = slot.dir;
      if (slot.group !== undefined) extra.group = slot.group;
      if (typeof node.addInput === 'function') {
        node.addInput(slot.name, slot.type, extra);
      } else {
        node.inputs.push({ ...slot, link: null });
      }
      restored += 1;
    }
    return { collapsed: 0, restored };
  }

  // Keep any Autogrow group visible when at least one slot in that group is connected.
  const connectedGroups = new Set();
  for (const input of node.inputs) {
    if (input.link != null) {
      const group = optionalSocketGroup(input);
      if (group) connectedGroups.add(group);
    }
  }

  const removable = [];
  for (let index = 0; index < node.inputs.length; index += 1) {
    const input = node.inputs[index];
    if (!isOptionalCanvasSocket(input)) continue;
    if (input.link != null) continue;
    const group = optionalSocketGroup(input);
    if (group && connectedGroups.has(group)) continue;
    removable.push({ index, descriptor: cloneSlotDescriptor(input) });
  }

  if (!removable.length) return { collapsed: 0, restored: 0 };

  const stashedByName = new Map(node._h3cCollapsedOptionalInputs.map((slot) => [slot.name, slot]));
  for (const { descriptor } of removable) {
    stashedByName.set(descriptor.name, descriptor);
  }
  node._h3cCollapsedOptionalInputs = [...stashedByName.values()].sort(compareSlots);

  for (let i = removable.length - 1; i >= 0; i -= 1) {
    const { index } = removable[i];
    if (typeof node.removeInput === 'function') {
      node.removeInput(index);
    } else {
      node.inputs.splice(index, 1);
    }
  }

  return { collapsed: removable.length, restored: 0 };
}

export function setOptionalSocketsExpanded(node, expanded) {
  if (!node) return { collapsed: 0, restored: 0 };
  node.properties ??= {};
  node.properties.h3c_show_optional_sockets = Boolean(expanded);
  return syncOptionalSockets(node, { expanded: Boolean(expanded) });
}
