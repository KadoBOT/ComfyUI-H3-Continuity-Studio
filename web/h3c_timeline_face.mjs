// The Timeline face and the node's native advanced widgets. They edit the film through the film core, which the
// Studio shares, so a change made on the node shows in the Studio and the other way round.
import {joinKind, visibleFrames} from './h3c_timeline_model.mjs?v=c5490aeac5c2';
import {setText} from './h3c_dom.mjs?v=584a9bf55653';
import {FLF_REFMODS_HELP} from './h3c_film_core.mjs?v=40e911d4d5c4';
export const FACE_HEIGHT = 120;
const STYLE_ID = 'h3ct-face-style';
const CSS = `
.h3ct-face { display: flex; flex-direction: column; flex: none; gap: 4px; width: 100%; height: fit-content; min-height: ${FACE_HEIGHT}px; overflow-y: auto;
  box-sizing: border-box; padding: 4px 2px; color: var(--input-text, #ddd); font: 13px/1.45 system-ui, sans-serif; }
.h3ct-face * { box-sizing: border-box; }
.h3ct-face [hidden] { display: none !important; }
.h3ct-face-summary, .h3ct-face-progress { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.h3ct-face-progress { min-height: 1.45em; color: #aab1bd; }
.h3ct-face-progress.h3ct-face-error { color: #ff8a80; white-space: normal; }
.h3ct-face-actions { display: flex; gap: 6px; flex-wrap: wrap; }
.h3ct-conflict-actions { display: inline-flex; gap: 4px; align-items: center; flex-wrap: wrap; }
.h3ct-conflict-actions[hidden] { display: none !important; }
.h3ct-face button { padding: 2px 8px; font: inherit; color: var(--input-text, #ddd); white-space: nowrap; cursor: pointer;
  background: var(--comfy-input-bg, #222); border: 1px solid var(--border-color, #444); border-radius: 4px; }
.h3ct-face button:hover:not(:disabled) { filter: brightness(1.25); }
.h3ct-face button:disabled { opacity: .45; cursor: default; }
.h3ct-face .h3ct-primary { border-color: #2AA9A1; }
`;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function button(text, title, onClick, className = '') {
  const node = el('button', `h3ct-button ${className}`.trim(), text);
  node.type = 'button';
  node.title = title;
  node.addEventListener('click', (event) => {
    event.preventDefault();
    onClick(event);
  });
  return node;
}

export class TimelineFace {
  // core: the film core the node shares with the Studio. The face edits the film and reads its answers through it.
  constructor({open, openStory, renderNext, renderAll, core}) {
    if (!document.getElementById(STYLE_ID)) {
      const style = el('style');
      style.id = STYLE_ID;
      style.textContent = CSS;
      document.head.append(style);
    }
    this.root = el('div', 'h3ct-face');
    this.root.addEventListener('pointerdown', (event) => event.stopPropagation());
    this.root.addEventListener('keydown', (event) => {
      if (!event.ctrlKey && !event.metaKey && !event.altKey) event.stopPropagation();
    });
    this.summaryEl = el('div', 'h3ct-face-summary');
    this.progressEl = el('div', 'h3ct-face-progress');
    this.progressEl.setAttribute('aria-live', 'polite');
    this.nextButton = button('Render next', 'Queue one run, for the next box that is not rendered yet', renderNext);
    this.allButton = button('▶ Render', 'Queue one run per box that is not rendered yet', renderAll, 'h3ct-primary');
    this.generateButton = button('Generate clip', 'Generate the selected clip using its seed mode',
      (event) => core.queueBox(1, {rebuild: !!(event?.ctrlKey || event?.metaKey)}));
    const actions = el('div', 'h3ct-face-actions');
    actions.append(button('Open Studio', 'Edit this Timeline in a full-window Studio', open));
    if (typeof openStory === 'function') {
      this.storyButton = button('Story', 'Open Studio directly on the AI Story workspace', openStory);
      actions.append(this.storyButton);
    }
    actions.append(this.nextButton, this.allButton, this.generateButton);
    this.root.append(this.summaryEl, this.progressEl, actions);
    this.core = core;
  }

  height() { return Math.max(FACE_HEIGHT, this.root.scrollHeight); }

  mountWidgets(node) {
    const core = this.core;
    this.controls = {};
    const add = (type, name, label, value, callback, options = {}) => {
      const widget = node.addWidget(type, name, value, callback, {...options, serialize:false, advanced:true});
      widget.label = label; widget.advanced = true; widget.serialize = false;
      this.controls[name] = widget;
      return widget;
    };
    const keyOf = (labels, value) => Object.keys(labels).find(key => labels[key] === value);
    add('combo','h3c_clip','Selected clip','No clips', value => core.select(this.controls.h3c_clip.options.values.indexOf(value)), {values:['No clips']});
    add('text','h3c_clip_seed','Clip seed','', value => core.setSeed(String(value)), {tooltip:'Unsigned 64-bit integer. Empty initializes a seed once.'});
    add('button','h3c_new_seed','New seed',null, () => core.newSeed());
    add('combo','h3c_clip_seed_mode','Clip seed mode','Fixed', value => core.setSeedMode(value.toLowerCase()), {values:['Fixed','Randomize']});
    add('number','h3c_clip_frames','Clip frames',1, value => core.setFrames(String(value)), {min:1,max:362,step:10,precision:0});
    add('toggle','h3c_clip_exact','Exact clip length',false, value => core.setExact(value));
    this.joins = {continue:'Continue',transition:'Transition',cut:'Cut',new_scene:'New scene'};
    add('combo','h3c_clip_join','Clip join','Continue', value => core.setJoin(keyOf(this.joins, value)), {values:Object.values(this.joins)});
    this.memories = {off:'Off',scene:'Same scene',scene_tail:'Scene tail (latest)',selected:'Selected moments',cast:'Cast'};
    add('combo','h3c_clip_memory','Clip visual memory','Off', value => core.setMemory(keyOf(this.memories, value)), {values:Object.values(this.memories)});
    add('toggle','h3c_clip_refmods','FLF2VA + cached RefMods',false, value => core.setFlfRefmods(value), {tooltip:FLF_REFMODS_HELP});
    this.settings();
  }

  settings() {
    const core = this.core, box = core.box(), widgets = this.controls;
    setText(this.generateButton, box ? `Generate clip ${core.selected + 1}` : 'Generate clip');
    this.generateButton.disabled = !box || !core.generateCheck().ok;
    this.seedError = box ? core.seedError : '';
    if (!widgets) return;
    for (const widget of Object.values(widgets)) { widget.disabled = !box; widget.options.disabled = !box; }
    widgets.h3c_clip.options.values = core.state.boxes.length ? core.state.boxes.map((item,index) => `Clip ${index + 1}`) : ['No clips'];
    widgets.h3c_clip.value = box ? `Clip ${core.selected + 1}` : 'No clips';
    if (!box) return;
    if (!this.seedError) widgets.h3c_clip_seed.value = String(box.seed ?? '');
    widgets.h3c_clip_seed_mode.value = box.seed_mode === 'randomize' ? 'Randomize' : 'Fixed';
    widgets.h3c_clip_frames.value = visibleFrames(core.state, core.selected); widgets.h3c_clip_frames.options.max = core.frameLimit();
    widgets.h3c_clip_exact.value = !!box.exact;
    widgets.h3c_clip_join.value = this.joins[joinKind(box)];
    widgets.h3c_clip_join.disabled = core.selected === 0; widgets.h3c_clip_join.options.disabled = core.selected === 0;
    widgets.h3c_clip_memory.options.values = Object.values(this.memories).filter(value => value !== 'Cast' || core.state.bible || box.memory === 'cast');
    widgets.h3c_clip_memory.value = this.memories[box.memory ?? 'off'];
    widgets.h3c_clip_refmods.value = !!box.flf_refmods;
  }

  update({summary, progress, allLabel, canRender}) {
    this.settings();
    setText(this.summaryEl, summary);
    this.summaryEl.title = summary;
    this.progressEl.classList.remove('h3ct-face-error');
    setText(this.progressEl, this.seedError || progress);
    setText(this.allButton, allLabel);
    this.nextButton.disabled = !canRender;
    this.allButton.disabled = !canRender;
  }

  showError(message) {
    const summary = 'Timeline error — workflow loaded safely';
    const detail = String(message || 'Unexpected Timeline error; check browser console.');
    setText(this.summaryEl, summary);
    this.summaryEl.title = summary;
    this.progressEl.classList.add('h3ct-face-error');
    setText(this.progressEl, detail);
    this.progressEl.title = detail;
    this.nextButton.disabled = true;
    this.allButton.disabled = true;
    this.generateButton.disabled = true;
  }
}
