// Canvas's film settings: the few things that hold for the whole film. Its size, how much each clip carries over
// from the clip before, and what is said before every clip. The first three are kept on the node; the last is in
// the film and goes through the film core.
import { button, el } from './h3c_canvas_view.mjs?v=e9154a576475';

const CARRY_WORDS = {22: 'The last 0.9 s of the clip before', 39: 'The last 1.6 s of the clip before',
  90: 'The last 3.75 s of the clip before', 141: 'The last 5.9 s of the clip before'};
const WIRED = 'This is wired from another node in ComfyUI, so it is set there.';

function labelled(label, control) {
  const wrap = el('div', 'h3cv-field'), caption = el('label', '', label);
  control.setAttribute('aria-label', label);
  wrap.append(caption, control);
  return wrap;
}

export class FilmSettings {
  constructor() {
    this.host = null;
    const dialog = this.dialog = el('dialog', 'h3cv-settings');
    dialog.setAttribute('aria-label', 'Film settings');
    const number = () => {
      const input = el('input', 'h3cv-input');
      Object.assign(input, {type: 'number', min: '32', step: '32'});
      input.addEventListener('change', () => this.setSize());
      return input;
    };
    this.width = number();
    this.height = number();
    const size = el('div', 'h3cv-pair');
    size.append(labelled('Width', this.width), labelled('Height', this.height));
    this.sizeNote = el('p', 'h3cv-help');

    this.carry = el('select');
    this.carry.addEventListener('change', () => this.set('context_frames', this.carry.value));
    this.carryNote = el('p', 'h3cv-help');
    const carry = labelled('A clip that continues starts from', this.carry);
    this.sound = el('input');
    this.sound.type = 'checkbox';
    this.sound.addEventListener('change', () => this.set('carry_audio', this.sound.checked));
    const sound = el('label', 'h3cv-check');
    sound.append(this.sound, el('span', '', 'Carry the sound across as well'));
    carry.append(this.carryNote, sound);

    this.shared = el('textarea');
    this.shared.rows = 3;
    this.shared.placeholder = 'The style, the place, who @image1 is…';
    this.shared.addEventListener('input', () => {
      const core = this.host?.core;
      if (core && !core.readOnly.length) core.setSharedPrompt(this.shared.value);
    });
    const shared = labelled('Said before every clip', this.shared);
    shared.append(el('p', 'h3cv-help', 'Added in front of what happens in each clip, so you write it once.'));

    const foot = el('div', 'h3cv-row');
    foot.append(button('Done', 'h3cv-btn h3cv-primary', () => dialog.close?.()));
    dialog.append(el('h2', 'h3cv-settings-title', 'Film settings'), size, this.sizeNote, carry, shared, foot);
    dialog.addEventListener('close', () => this.host?.core?.flushTyping());
  }

  open(host) {
    this.host = host;
    this.refresh();
    if (!this.dialog.open) this.dialog.showModal?.();
  }

  close() {
    this.dialog.close?.();
    this.host = null;
  }

  setSize() {
    const width = Number(this.width.value), height = Number(this.height.value);
    if (Number.isFinite(width) && Number.isFinite(height) && width > 0 && height > 0) this.host?.setSize?.(width, height);
    this.refresh();
  }

  set(name, value) {
    this.host?.setSetting?.(name, value);
    this.refresh();
  }

  refresh() {
    const host = this.host, core = host?.core;
    if (!host || !core) return;
    const readOnly = core.readOnly.length > 0;
    const size = host.timelineSize?.() ?? null;
    this.width.value = size ? String(size[0]) : '';
    this.height.value = size ? String(size[1]) : '';
    this.width.disabled = this.height.disabled = readOnly || !size || typeof host.setSize !== 'function';
    this.sizeNote.textContent = size ? 'Sizes snap to a multiple of 32. Takes made at another size go out of date.' : WIRED;

    const carry = host.setting?.('context_frames') ?? null;
    const values = (carry?.values ?? []).map((value) => [String(value), CARRY_WORDS[value] ?? `${value} frames`]);
    this.carry.replaceChildren(...values.map(([value, label]) => {
      const node = el('option', '', label);
      node.value = value;
      return node;
    }));
    this.carry.value = carry ? String(carry.value) : '';
    this.carry.disabled = readOnly || !carry || carry.locked;
    this.carryNote.textContent = carry?.locked ? WIRED
      : 'More gives a smoother hand-over and leaves less of the clip to be new. Changing it makes continuing clips out of date.';
    const sound = host.setting?.('carry_audio') ?? null;
    this.sound.checked = !!sound?.value;
    this.sound.disabled = readOnly || !sound || sound.locked;

    if (document.activeElement !== this.shared) this.shared.value = core.state.prompt ?? '';
    this.shared.disabled = readOnly;
  }
}
