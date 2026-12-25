// The side panel for a bridge: a short generated shot that adds time between two clips at a cut. Its take, its
// length, what happens in it, and the way to generate it on its own. Every change goes through the film core. A
// bridge that replaces footage around the cut needs frame-accurate review, so it is shown here and edited in Classic.
import * as model from './h3c_timeline_model.mjs?v=d95892ef8ca1';
import { button, el } from './h3c_canvas_view.mjs?v=14b2b2c9b233';

export class BridgePart {
  // on: onGenerate(index, {again}), onRemove(index), onChanged().
  constructor(on = {}) {
    this.on = on;
    this.host = null;
    this.index = -1;
    const root = this.root = el('div', 'h3cv-panel-part');

    this.player = el('div', 'h3cv-player');
    this.video = el('video');
    Object.assign(this.video, {controls: true, loop: true, playsInline: true, preload: 'metadata', hidden: true});
    this.playerNote = el('span');
    this.player.append(this.video, this.playerNote);

    this.replaceNote = el('p', 'h3cv-help');

    this.generate = button('Generate the bridge', 'h3cv-btn h3cv-primary', () => {
      this.on.onGenerate?.(this.index, {again: this.generate.dataset.again === 'true'});
    });
    this.state = el('p', 'h3cv-help');
    this.state.setAttribute('role', 'status');
    const make = el('div', 'h3cv-field');
    make.append(this.generate, this.state);

    this.prompt = el('textarea');
    this.prompt.spellcheck = true;
    this.prompt.addEventListener('input', () => this.core?.setBridgePrompt(this.index, this.prompt.value));
    const prompt = el('div', 'h3cv-field');
    this.promptLabel = el('label', '', '');
    prompt.append(this.promptLabel, this.prompt,
      el('p', 'h3cv-help', 'Say how the shot gets from one clip to the next. Pictures and sounds are not sent with a bridge, so describe what is seen.'));

    this.length = el('select');
    for (const frames of model.BRIDGE_FRAMES) {
      const choice = el('option', '', `${model.seconds(frames)} s`);
      choice.value = String(frames);
      this.length.append(choice);
    }
    this.length.setAttribute('aria-label', 'How long the bridge is');
    this.length.addEventListener('change', () => this.edit((core) => core.setBridgeFrames(this.index, Number(this.length.value))));
    this.seed = el('input', 'h3cv-input');
    Object.assign(this.seed, {type: 'number', min: '0', step: '1'});
    this.seed.setAttribute('aria-label', 'Seed of the bridge');
    this.seed.addEventListener('change', () => this.edit((core) => core.setBridgeSeed(this.index, this.seed.value === '' ? null : Number(this.seed.value))));
    const pair = el('div', 'h3cv-pair');
    const lengthField = el('div', 'h3cv-field'), seedField = el('div', 'h3cv-field');
    lengthField.append(el('label', '', 'Length'), this.length);
    seedField.append(el('label', '', 'Seed'), this.seed);
    pair.append(lengthField, seedField);
    this.lengthNote = el('p', 'h3cv-help', 'The bridge adds this much time between the two clips.');

    this.fields = el('div', 'h3cv-panel-part');
    this.fields.append(make, prompt, pair, this.lengthNote);

    this.remove = button('Remove the bridge', 'h3cv-btn h3cv-danger', () => this.on.onRemove?.(this.index),
      'Take the bridge out, so the join plays as a plain cut');
    const foot = el('div', 'h3cv-row');
    foot.append(this.remove);
    root.append(this.player, this.replaceNote, this.fields, foot);
  }

  get core() { return this.host?.core ?? null; }

  edit(change) {
    const core = this.core;
    if (core && !core.readOnly.length) change(core);
    this.on.onChanged?.();
  }

  // join: the board's join the bridge crosses. busy: a run is being queued or made.
  draw(host, join, {busy = false} = {}) {
    this.host = host;
    const core = this.core, index = this.index = join.index, bridge = model.bridgeOf(core.state, index);
    if (!bridge) return;
    const locked = core.readOnly.length > 0, replacing = join.bridge.mode === 'replace';
    const url = !replacing && join.bridge.file ? core.host.viewUrl(join.bridge.file) : '';
    if ((this.video.dataset.src ?? '') !== url) {
      this.video.dataset.src = url;
      if (url) this.video.src = url;
      else {
        this.video.removeAttribute('src');
        this.video.load?.();
      }
    }
    this.video.hidden = !url;
    this.playerNote.hidden = !!url;
    this.playerNote.textContent = replacing ? 'This bridge is reviewed and played in Classic.' : 'Generate the bridge to see it here.';
    this.replaceNote.hidden = !replacing;
    this.replaceNote.textContent = 'This bridge replaces footage around the cut instead of adding time, so a locked recording stays in place. '
      + 'Its region and candidates are chosen frame by frame in Classic.';
    this.fields.hidden = replacing;
    this.remove.disabled = locked;
    if (replacing) return;

    const made = join.bridge.state === 'done';
    this.generate.dataset.again = String(made);
    this.generate.textContent = made ? 'Try again' : 'Generate the bridge';
    this.generate.className = `h3cv-btn${made ? '' : ' h3cv-primary'}`;
    this.generate.title = made ? 'Make the bridge again with a new seed' : 'Generates only the bridge. Both clips keep their takes.';
    const noOutput = core.host.hasVideo?.() === false;
    const why = noOutput ? 'Connect this node’s video output in the workflow, then generate.'
      : core.stale ? 'Give it a moment: the film is still being checked.' : '';
    this.generate.disabled = locked || busy || !!why || ['problem', 'waiting'].includes(join.bridge.state);
    this.state.textContent = why || join.bridge.text;
    this.state.className = `h3cv-help${join.bridge.state === 'problem' || noOutput ? ' h3cv-bad' : ''}`;

    this.promptLabel.textContent = `How the shot gets from clip ${index} into clip ${index + 1}`;
    this.prompt.setAttribute('aria-label', this.promptLabel.textContent);
    if (document.activeElement !== this.prompt && this.prompt.value !== (bridge.prompt ?? '')) this.prompt.value = bridge.prompt ?? '';
    this.prompt.disabled = locked;
    this.length.value = String(bridge.frames);
    this.length.disabled = locked;
    if (document.activeElement !== this.seed) this.seed.value = bridge.seed ?? '';
    this.seed.disabled = locked;
  }
}
