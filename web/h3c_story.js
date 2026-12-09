// Deprecated compatibility shim for legacy H3C_Story nodes.
// Story authoring, provider settings, and project persistence now live in H3C_Timeline / Studio.
// Saved workflows containing an H3C_Story node still load cleanly and migrate their inputs once into Studio.
import { app } from '../../scripts/app.js';
import { migrateStoryDescriptionInputs, migrateSerializedStoryDescriptionInputs } from './h3c_story_inputs.mjs?v=46d6a455ab9a';

const NODE_TYPE = 'H3C_Story';
const HIDDEN_WIDGETS = ['state', 'writing_mode', 'template', 'idea_images', 'scope', 'free_vram',
  'vision_base_url', 'vision_model', 'story_base_url', 'story_model', 'story_thinking'];
const LEGACY_SLOTS = ['audio1', 'audio2', 'audio3', 'video1', 'video2', 'video3', 'video_audio1', 'video_audio2', 'video_audio3'];

function findWidget(node, name) {
  return node.widgets?.find((widget) => widget.name === name);
}

function hide(widget) {
  if (!widget) return;
  widget.hidden = true;
  widget.computeSize = () => [0, -4];
  widget.computeLayoutSize = () => ({ minHeight: 0, maxHeight: 0, minWidth: 0 });
  widget.options = widget.options || {};
  widget.options.hidden = true;
}

function resolveLinkedText(graph, node, inputName, depth = 0) {
  if (!graph || !node || depth > 8) return '';
  const port = node.inputs?.find((inp) => inp.name === inputName || inp.widget?.name === inputName);
  if (port?.link == null) return '';
  const link = graph.links?.get?.(port.link) ?? graph.links?.[port.link];
  const origin = link ? graph.getNodeById?.(link.origin_id) : null;
  if (!origin) return '';
  for (const key of ['value', 'text', 'string']) {
    const widget = findWidget(origin, key);
    if (typeof widget?.value === 'string') return widget.value;
  }
  const first = origin.widgets?.[0];
  return typeof first?.value === 'string' ? first.value : '';
}

function readInput(node, name) {
  const linked = resolveLinkedText(node.graph, node, name);
  if (linked) return linked;
  const widget = findWidget(node, name);
  return widget?.value ?? '';
}

export class StoryShim {
  constructor(node) {
    this.node = node;
    this.configured = false;
    for (const name of HIDDEN_WIDGETS) hide(findWidget(node, name));
    node.h3cStory = this;

    const banner = document.createElement('div');
    banner.className = 'h3cs-deprecated';
    banner.style.cssText = 'padding:8px 10px;border-radius:6px;border:1px solid #d49a3a66;background:#d49a3a18;color:#eaeaea;font-size:12px;line-height:1.45;display:flex;flex-direction:column;gap:6px;';

    const text = document.createElement('p');
    text.style.margin = '0';
    text.textContent = 'Story now lives in Studio; settings migrated automatically. You can remove this deprecated node after saving.';

    const openBtn = document.createElement('button');
    openBtn.type = 'button';
    openBtn.textContent = 'Open Studio Story';
    openBtn.style.cssText = 'align-self:flex-start;padding:4px 10px;border-radius:5px;border:1px solid #5283d6;background:#3d6bb8;color:#fff;font-size:12px;cursor:pointer;';
    openBtn.onclick = () => this.openStudio();

    const statusNote = document.createElement('p');
    statusNote.className = 'h3cs-deprecated-note';
    statusNote.style.cssText = 'margin:0;font-size:11px;color:#f0c674;';
    statusNote.hidden = true;
    statusNote.setAttribute('role', 'status');
    this.statusNote = statusNote;

    banner.append(text, openBtn, statusNote);
    this.banner = banner;

    const dom = node.addDOMWidget('h3c_story_deprecated', 'custom', banner, {
      serialize: false,
      hideOnZoom: false,
      getMinHeight: () => 86,
      getMaxHeight: () => 110,
    });
    dom.serialize = false;
    if (dom.options) dom.options.serialize = false;
    dom.computeSize = (width) => [width ?? node.size?.[0] ?? 320, 92];
    dom.computeLayoutSize = () => ({ minHeight: 86, maxHeight: 110, minWidth: 0 });

    const self = this;
    const prevConfigure = node.onConfigure;
    node.onConfigure = function (...args) {
      const res = prevConfigure?.apply(this, args);
      try {
        self.configured = true;
        for (const name of HIDDEN_WIDGETS) hide(findWidget(node, name));
        for (const tl of self.timelines()) tl.h3cTimeline?.migrateLegacyStoryOnce();
      } catch (error) {
        console.error('[H3C Story] Error during onConfigure (isolated from ComfyUI):', error);
      }
      return res;
    };
  }

  timelines() {
    const graph = this.node.graph;
    return (graph?._nodes ?? []).filter((node) => {
      if (node.type !== 'H3C_Timeline') return false;
      const input = node.inputs?.find((inp) => inp.name === 'story');
      const link = graph.links?.get?.(input?.link) ?? graph.links?.[input?.link];
      return link && String(link.origin_id) === String(this.node.id);
    });
  }

  openStudio() {
    const timelines = this.timelines();
    if (timelines.length === 1) {
      if (this.statusNote) {
        this.statusNote.textContent = '';
        this.statusNote.hidden = true;
      }
      timelines[0].h3cTimeline?.openStudio('story');
      return;
    }
    const detail = timelines.length === 0
      ? 'Not linked to an H3 Timeline node. Open Studio directly from an H3 Timeline node, or link this node’s story output.'
      : `Linked to ${timelines.length} H3 Timeline nodes. Open Studio directly from the H3 Timeline node you want to edit.`;
    if (this.statusNote) {
      this.statusNote.textContent = detail;
      this.statusNote.hidden = false;
    }
    app.extensionManager?.toast?.add?.({
      severity: 'warn',
      summary: 'H3 Story',
      detail,
      life: 5000,
    });
  }

  // One-way best-effort extraction of legacy inputs for automatic Studio migration.
  extractLegacy() {
    let state = {};
    try {
      const parsed = JSON.parse(String(readInput(this.node, 'state') || '{}'));
      if (parsed && typeof parsed === 'object') state = parsed;
    } catch { /* ignore invalid legacy JSON */ }

    let ideaImages = [];
    try {
      const parsed = JSON.parse(String(readInput(this.node, 'idea_images') || '[]'));
      if (Array.isArray(parsed)) ideaImages = parsed.filter((item) => item && typeof item === 'object');
    } catch { /* ignore invalid legacy JSON */ }

    const beats = {};
    for (const row of state.outline ?? []) {
      if (row && typeof row === 'object' && row.box && row.beat) {
        beats[String(row.box)] = String(row.beat).trim();
      }
    }

    const reference_descriptions = {};
    for (const slot of LEGACY_SLOTS) {
      const raw = String(readInput(this.node, `descriptions.${slot}`) || readInput(this.node, slot) || '').trim();
      if (raw) {
        reference_descriptions[slot] = { text: raw, source: 'legacy_h3c_story', format: 'manual' };
      }
    }

    const ai_settings = {};
    const base_url = String(readInput(this.node, 'base_url') || '').trim();
    const model = String(readInput(this.node, 'model') || '').trim();
    const validBaseUrl = /^https?:\/\//i.test(base_url);
    const isDefaultUrl = base_url === 'https://api.openai.com/v1';
    if (validBaseUrl && (model || !isDefaultUrl)) ai_settings.base_url = base_url;
    if (model && (validBaseUrl || !base_url || model !== base_url)) ai_settings.model = model;
    if (ai_settings.base_url || ai_settings.model) {
      const picturesWidget = findWidget(this.node, 'pictures');
      if (typeof picturesWidget?.value === 'boolean') ai_settings.pictures = picturesWidget.value;
      const thinking = String(readInput(this.node, 'thinking') || '').trim().toLowerCase();
      if (thinking) ai_settings.thinking = thinking;
    }

    return {
      story_node_id: String(this.node.id),
      story: {
        title: String(state.title || '').trim(),
        premise: String(readInput(this.node, 'idea') || '').trim(),
        rules: String(readInput(this.node, 'guide') || '').trim(),
        template: String(readInput(this.node, 'template') || '').trim(),
        idea_images: ideaImages,
        continuity_notes: String(state.sheet || '').trim(),
      },
      reference_descriptions,
      beats,
      ai_settings,
    };
  }
}

app.registerExtension({
  name: 'H3C.Story',
  beforeConfigureGraph(graphData) {
    try {
      migrateSerializedStoryDescriptionInputs(graphData);
    } catch (error) {
      console.error('[H3C Story] Error during beforeConfigureGraph (isolated from ComfyUI):', error);
    }
  },
  nodeCreated(node) {
    if (node.comfyClass !== NODE_TYPE && node.type !== NODE_TYPE) return;
    try {
      migrateStoryDescriptionInputs(node);
      if (!node.h3cStory) new StoryShim(node);
    } catch (error) {
      console.error('[H3C Story] Error during nodeCreated (isolated from ComfyUI):', error);
    }
  },
});
