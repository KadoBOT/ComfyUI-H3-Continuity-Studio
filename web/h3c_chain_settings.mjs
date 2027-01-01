// Timeline-wide settings: the video model (engine), and those for long continuing chains: the Timeline keys context_noise, continuation_guide,
// audio_feather, audio_continuation, vae_calibrator_strength and video_slices, as h3_continuity/timeline.py reads them.
// A default is never written.
import {CHAIN_GUIDE_COPY} from './h3c_copy.mjs?v=3663aac9052f';
import {ENGINES, isMagi2} from './h3c_timeline_model.mjs?v=90e3c8186d80';
import {describeVaeCalibratorStatus} from './h3c_continuity_weights.mjs?v=24a5c4cbe455';

const MAX_FEATHER = 16;
const slotNumber = (slot) => Number(slot.slice('video'.length));

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function field(label, title, ...controls) {
  const node = el('label', 'h3ct-field');
  node.title = title;
  node.append(el('span', 'h3ct-label', label), ...controls);
  return node;
}

function checkbox(onChange) {
  const input = el('input');
  input.type = 'checkbox';
  input.addEventListener('change', () => onChange(input.checked));
  return input;
}

function select(options, onChange) {
  const input = el('select', 'h3ct-select');
  for (const [value, label] of options) {
    const option = el('option', null, label);
    option.value = value;
    input.append(option);
  }
  input.addEventListener('change', () => onChange(input.value));
  return input;
}

export class ChainSettings {
  // editor: the Timeline editor; commit() saves its state, host.connected() lists the reference videos.
  constructor(editor) {
    this.editor = editor;
    this.modelRoot = el('div');
    this.modelInput = select(Object.entries(ENGINES), (engine) => this.set('engine', engine === 'h3' ? undefined : engine));
    this.modelNote = el('p', 'h3ct-hint', 'Connect the Magi-2 loaders of ComfyUI-MAGI2-Mamad (examples/default_workflow_magi2_continuity.json). '
      + 'Not with Magi-2 yet: references, visual memory, last frame, clip LoRAs, scene maps, Generative extend, bridges, clip layers, patches, '
      + 'Flatten and Continuous Export. A clip that uses one says so when it renders.');
    this.modelRoot.append(field('Video model', 'The model that renders every clip of this Timeline. Clips rendered with the other '
      + 'model show as changed and keep their takes.', this.modelInput), this.modelNote);
    this.root = el('details', 'h3ct-advanced');
    this.noiseInput = checkbox((on) => this.set('context_noise', on || undefined));
    this.guideInput = select([
      ['on', CHAIN_GUIDE_COPY.onOption],
      ['auto', CHAIN_GUIDE_COPY.autoOption],
      ['off', CHAIN_GUIDE_COPY.offOption],
    ], (mode) => this.set('continuation_guide', mode === 'auto' ? 'auto' : mode === 'off' ? false : undefined));
    this.audioContinuationInput = select([
      ['freeze', 'Freeze carried audio (default)'],
      ['guide', 'Guide via cond_audio (free audio with refs/voice)'],
    ], (mode) => this.set('audio_continuation', mode === 'guide' ? 'guide' : undefined));
    this.featherInput = el('input', 'h3ct-number');
    Object.assign(this.featherInput, {type: 'number', min: '0', max: String(MAX_FEATHER), step: '1'});
    // On change, not input: a redraw while typing would put 0 back into a field just cleared.
    this.featherInput.addEventListener('change', () => {
      const ticks = Math.min(MAX_FEATHER, Math.max(0, Math.round(Number(this.featherInput.value)) || 0));
      this.featherInput.value = String(ticks);
      this.set('audio_feather', ticks || undefined);
    });
    this.vaeCalibratorInput = el('input', 'h3ct-number');
    Object.assign(this.vaeCalibratorInput, {type: 'number', min: '0', max: '1', step: '0.05'});
    this.vaeCalibratorInput.addEventListener('change', () => {
      const raw = Number(this.vaeCalibratorInput.value);
      const strength = Number.isFinite(raw) ? Math.min(1, Math.max(0, Math.round(raw * 1000) / 1000)) : 0;
      this.vaeCalibratorInput.value = String(strength);
      this.set('vae_calibrator_strength', strength > 0 ? strength : undefined);
    });
    this.vaeCalibratorInput.addEventListener('focus', () => this.editor.ensureLorasLoaded?.());
    this.vaeCalibratorStatusEl = el('span', 'h3ct-weight-badge');
    this.vaeCalibratorStatusEl.hidden = true;
    this.root.addEventListener('toggle', () => {
      if (this.root.open) this.editor.ensureLorasLoaded?.();
    });
    this.slicesEl = el('div');
    this.root.append(el('summary', null, 'Long continuing chains'),
      el('p', 'h3ct-hint', 'These apply to every continuing clip; a split video, to every clip that mentions it. '
        + 'Changing noise, guide, audio continuation, feather, or VAE calibrator marks affected clips as changed until they render again. A split changes only '
        + 'the video they receive, which the Studio cannot see: rendered clips still show as rendered, and Run in the '
        + 'graph renders them again.'),
      field('Context noise', 'Adds fading noise to the frames each continuing clip carries, so fine texture builds up '
        + 'less ("burn") over a long chain. About 10% slower per continuing clip.', this.noiseInput),
      field('Guide from the last frame', CHAIN_GUIDE_COPY.fieldTooltip,
      this.guideInput),
      field('Audio continuation', 'Freeze keeps carried audio locked in the latent (default). Guide leaves target '
        + 'audio free and conditions via H3 native cond_audio so external @audio refs or voices do not fight a frozen prefix.',
      this.audioContinuationInput),
      field('Audio feather', 'The last carried audio regenerates over this many ticks of 25 ms, rising from frozen to '
        + 'free. 0 keeps all carried audio frozen (freeze mode only).', this.featherInput, el('span', 'h3ct-hint', 'ticks of 25 ms, 0–16')),
      field('VAE round-trip calibrator', 'Applies the trained inverse round-trip calibrator (0.0–1.0) once at encode time '
        + 'on pixel re-encodes (composited tails, bridges, flatten, imported clips, off-grid windows); decode and export paths stay raw. 0 disables it.',
      this.vaeCalibratorInput, el('span', 'h3ct-hint', '0–1, default 0'), this.vaeCalibratorStatusEl),
      this.slicesEl);
  }

  set(key, value) {
    if (value === undefined) delete this.editor.state[key];
    else this.editor.state[key] = value;
    this.editor.commit();
  }

  toggleSlice(slot, on) {
    const slots = new Set(this.editor.state.video_slices ?? []);
    if (on) slots.add(slot);
    else slots.delete(slot);
    this.set('video_slices', slots.size ? [...slots].sort((a, b) => slotNumber(a) - slotNumber(b)) : undefined);
  }

  render() {
    const state = this.editor.state;
    this.modelInput.value = state.engine ?? 'h3';
    this.modelNote.hidden = !isMagi2(state);
    this.root.hidden = isMagi2(state);   // all of these work on H3's latents
    this.noiseInput.checked = state.context_noise === true;
    this.guideInput.value = state.continuation_guide === 'auto' ? 'auto' : state.continuation_guide === false ? 'off' : 'on';
    this.audioContinuationInput.value = state.audio_continuation === 'guide' ? 'guide' : 'freeze';
    this.featherInput.disabled = state.audio_continuation === 'guide';
    if (document.activeElement !== this.featherInput) this.featherInput.value = String(state.audio_feather ?? 0);
    if (document.activeElement !== this.vaeCalibratorInput) this.vaeCalibratorInput.value = String(state.vae_calibrator_strength ?? 0);
    const weights = typeof this.editor.continuityWeights === 'function'
      ? this.editor.continuityWeights()
      : (typeof this.editor.host?.continuityWeights === 'function' ? this.editor.host.continuityWeights() : null);
    const calibratorStatus = describeVaeCalibratorStatus(weights);
    if (calibratorStatus) {
      this.vaeCalibratorStatusEl.hidden = false;
      const nextClass = `h3ct-weight-badge is-${calibratorStatus.tone}`;
      if (this.vaeCalibratorStatusEl.className !== nextClass) this.vaeCalibratorStatusEl.className = nextClass;
      if (this.vaeCalibratorStatusEl.textContent !== calibratorStatus.label) this.vaeCalibratorStatusEl.textContent = calibratorStatus.label;
      if (this.vaeCalibratorStatusEl.title !== calibratorStatus.title) this.vaeCalibratorStatusEl.title = calibratorStatus.title;
    } else {
      this.vaeCalibratorStatusEl.hidden = true;
      if (this.root.open) this.editor.ensureLorasLoaded?.();
    }
    const listed = state.video_slices ?? [];
    const connected = (this.editor.host.connected().videos ?? []).filter((ref) => !ref.problem).map((ref) => ref.name);
    const slots = [...new Set([...connected, ...listed])].sort((a, b) => slotNumber(a) - slotNumber(b));
    // Rebuilt only when the slots change, so a ticked box keeps keyboard focus through the redraw after its edit.
    if (slots.join() !== this.slots?.join()) {
      this.slots = slots;
      this.sliceInputs = new Map(slots.map((slot) => [slot, checkbox((on) => this.toggleSlice(slot, on))]));
      this.slicesEl.replaceChildren(...(slots.length ? slots.map((slot) => field(`Split @${slot} across clips`,
        `Each clip receives only its own part of @${slot} and of @video_audio${slotNumber(slot)}: from its start in the `
        + `Timeline, minus the frames it carries, through its last frame. Mention @${slot} in each clip's prompt.`,
        this.sliceInputs.get(slot))) : [el('span', 'h3ct-hint', 'Connect a video to split it across clips.')]));
    }
    for (const [slot, input] of this.sliceInputs) input.checked = listed.includes(slot);
  }
}
