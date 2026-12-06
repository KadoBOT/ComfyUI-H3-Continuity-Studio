// Lightweight plugin hook registry for H3 Studio extensions (e.g. ComfyUI-H3-MusicVideo).
// Pure ES module with zero ComfyUI globals; also publishes `globalThis.H3CStudioPlugins` for external web packs.

const _registry = (typeof globalThis !== 'undefined' && globalThis.__h3cPluginRegistry) || {
  centerTabs: new Map(),
  inspectorModes: new Map(),
  timelineLanes: new Map(),
  promptTemplates: new Map(),
  listeners: new Set(),
};
if (typeof globalThis !== 'undefined' && !globalThis.__h3cPluginRegistry) {
  globalThis.__h3cPluginRegistry = _registry;
}
const {centerTabs, inspectorModes, timelineLanes, promptTemplates, listeners} = _registry;

function notify() {
  for (const listener of [...listeners]) {
    try {
      listener();
    } catch {
      // Never allow one extension listener failure to break Studio rendering.
    }
  }
}

function normalizeModes(modes) {
  if (!Array.isArray(modes) || !modes.length) return null;
  const clean = [...new Set(modes.map((m) => String(m || '').trim()).filter(Boolean))];
  return clean.length ? clean : null;
}

export function matchesMode(spec, mode = 'standard') {
  if (!spec?.modes) return true;
  return spec.modes.includes(mode || 'standard');
}

export function registerCenterTab(spec) {
  if (!spec || typeof spec.id !== 'string' || !spec.id.trim()) {
    throw new Error('registerCenterTab requires a nonempty string id');
  }
  const id = spec.id.trim();
  const entry = {
    id,
    label: String(spec.label || id),
    title: String(spec.title || `Open ${spec.label || id}`),
    icon: spec.icon || null,
    modes: normalizeModes(spec.modes),
    render: typeof spec.render === 'function' ? spec.render : null,
    onShow: typeof spec.onShow === 'function' ? spec.onShow : null,
    onHide: typeof spec.onHide === 'function' ? spec.onHide : null,
  };
  centerTabs.set(id, entry);
  notify();
  return () => {
    if (centerTabs.get(id) === entry) {
      centerTabs.delete(id);
      notify();
    }
  };
}

export function registerInspectorMode(spec) {
  if (!spec || typeof spec.kind !== 'string' || !spec.kind.trim()) {
    throw new Error('registerInspectorMode requires a nonempty string kind');
  }
  const kind = spec.kind.trim();
  const entry = {
    kind,
    title: typeof spec.title === 'function' ? spec.title : String(spec.title || kind),
    modes: normalizeModes(spec.modes),
    render: typeof spec.render === 'function' ? spec.render : null,
    onInspect: typeof spec.onInspect === 'function' ? spec.onInspect : null,
  };
  inspectorModes.set(kind, entry);
  notify();
  return () => {
    if (inspectorModes.get(kind) === entry) {
      inspectorModes.delete(kind);
      notify();
    }
  };
}

export function registerTimelineLane(spec) {
  if (!spec || typeof spec.id !== 'string' || !spec.id.trim()) {
    throw new Error('registerTimelineLane requires a nonempty string id');
  }
  const id = spec.id.trim();
  const entry = {
    id,
    label: String(spec.label || id),
    modes: normalizeModes(spec.modes),
    render: typeof spec.render === 'function' ? spec.render : null,
    update: typeof spec.update === 'function' ? spec.update : null,
  };
  timelineLanes.set(id, entry);
  notify();
  return () => {
    if (timelineLanes.get(id) === entry) {
      timelineLanes.delete(id);
      notify();
    }
  };
}

export function registerPromptTemplate(spec) {
  if (!spec || typeof spec.id !== 'string' || !spec.id.trim()) {
    throw new Error('registerPromptTemplate requires a nonempty string id');
  }
  if (typeof spec.apply !== 'function') {
    throw new Error('registerPromptTemplate requires an apply(box, state) function');
  }
  const id = spec.id.trim();
  const entry = {
    id,
    label: String(spec.label || id),
    description: String(spec.description || ''),
    modes: normalizeModes(spec.modes),
    apply: spec.apply,
  };
  promptTemplates.set(id, entry);
  notify();
  return () => {
    if (promptTemplates.get(id) === entry) {
      promptTemplates.delete(id);
      notify();
    }
  };
}

export function listCenterTabs(mode = null) {
  const items = [...centerTabs.values()];
  return mode == null ? items : items.filter((item) => matchesMode(item, mode));
}

export function listInspectorModes(mode = null) {
  const items = [...inspectorModes.values()];
  return mode == null ? items : items.filter((item) => matchesMode(item, mode));
}

export function listTimelineLanes(mode = null) {
  const items = [...timelineLanes.values()];
  return mode == null ? items : items.filter((item) => matchesMode(item, mode));
}

export function listPromptTemplates(mode = null) {
  const items = [...promptTemplates.values()];
  return mode == null ? items : items.filter((item) => matchesMode(item, mode));
}

export function onPluginsChanged(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function resetPlugins() {
  centerTabs.clear();
  inspectorModes.clear();
  timelineLanes.clear();
  promptTemplates.clear();
  notify();
}

export function wrapGraphToPrompt(app, {mounted, onBeforePrompt, compile}) {
  if (!app || typeof app.graphToPrompt !== 'function') return null;
  if (app.graphToPrompt.__h3cWrapped) return app.graphToPrompt;
  const original = app.graphToPrompt;
  const wrapped = async function (...args) {
    const hasMounted = mounted && typeof mounted[Symbol.iterator] === 'function'
      ? (typeof mounted.size === 'number' ? mounted.size > 0 : [...mounted].length > 0)
      : false;
    if (hasMounted && typeof onBeforePrompt === 'function') {
      for (const host of mounted) onBeforePrompt(host);
    }
    const result = await original.apply(this, args);
    if (!hasMounted || typeof compile !== 'function') return result;
    return compile(result);
  };
  wrapped.__h3cWrapped = true;
  app.graphToPrompt = wrapped;
  return wrapped;
}

export const H3CStudioPlugins = {
  registerCenterTab,
  registerInspectorMode,
  registerTimelineLane,
  registerPromptTemplate,
  listCenterTabs,
  listInspectorModes,
  listTimelineLanes,
  listPromptTemplates,
  onPluginsChanged,
};

if (typeof globalThis !== 'undefined' && !globalThis.H3CStudioPlugins) {
  globalThis.H3CStudioPlugins = H3CStudioPlugins;
}
