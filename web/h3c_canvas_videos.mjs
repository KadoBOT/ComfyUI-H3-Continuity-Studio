// The videos of one clip: up to four videos that share the clip's time, and the switch between them. A wide shot and
// a close-up of the same moment, say, with a soft fade from one to the other. On the board each video is a card
// under its clip; this part holds the button that adds one, the switch's settings, and the list of videos a phone
// shows where there is no board. Every change goes through the film core.
import * as model from './h3c_timeline_model.mjs?v=1d09bac72502';
import { MAX_FADE, SWAPS_DONT_FIT, switchFits } from './h3c_layers.mjs?v=1d09bac72502';
import { button, el } from './h3c_canvas_view.mjs?v=444372691882';
import { decorateIcon } from './h3c_icons.mjs?v=edbca2e6dbfe';

const STATE_WORDS = {done: 'Done', outdated: 'Out of date', ready: 'Not generated yet'};
const FADES = [[0, 'A hard cut'], [6, 'A quick fade'], [MAX_FADE, 'A soft fade']];

// Canvas's name for a video of a clip, from the core's {label, main}.
export const videoName = (video) => (video.main ? 'Main video' : `Video ${video.label}`);

function option(value, label) {
  const node = el('option', '', label);
  node.value = value;
  return node;
}

export class VideosPart {
  // on: onChanged(), onSwitch(index): show the switch of clip `index`.
  constructor(on = {}) {
    this.on = on;
    this.core = null;
    this.index = -1;
    this.root = el('div', 'h3cv-field');
    this.list = el('ul', 'h3cv-plugs h3cv-videos');
    this.add = button('', 'h3cv-tool', () => this.edit((core) => core.addVideoOf(this.index)));
    decorateIcon(this.add, 'plus', 'Video', {text: true});
    this.note = el('p', 'h3cv-help');
    this.openSwitch = button('Change the switch', 'h3cv-link', () => this.on.onSwitch?.(this.index),
      'When the picture changes from one video to the next, and how');
    this.root.append(el('span', 'h3cv-label', 'Videos in this clip'), this.list, this.note, this.openSwitch);

    this.swaps = el('div', 'h3cv-pair');
    this.fade = el('select');
    this.fade.setAttribute('aria-label', 'How the picture changes at the switch');
    this.fade.addEventListener('change', () => this.edit((core) => core.setFadeOf(this.index, Number(this.fade.value))));
    this.sound = el('select');
    this.sound.setAttribute('aria-label', 'Whose sound plays');
    this.sound.addEventListener('change', () => this.edit((core) => core.setSoundOf(this.index, this.sound.value)));
    const fadeField = el('div', 'h3cv-field'), soundField = el('div', 'h3cv-field');
    fadeField.append(el('label', '', 'With'), this.fade);
    soundField.append(el('label', '', 'Sound from'), this.sound);
    const how = el('div', 'h3cv-pair');
    how.append(fadeField, soundField);
    this.warnings = el('p', 'h3cv-help h3cv-bad');
    // The switch: shown on its own when the switch's label on the board is selected.
    this.switchBox = el('div', 'h3cv-panel-part h3cv-switch');
    this.switchBox.append(this.swaps, how, this.warnings);
  }

  edit(change) {
    const core = this.core;
    if (core && !core.readOnly.length) change(core);
    this.on.onChanged?.();
  }

  draw(core, index) {
    this.core = core;
    this.index = index;
    const state = core.state, box = state.boxes[index], locked = core.readOnly.length > 0;
    const videos = core.videosOf(index), several = videos.length > 1, picked = core.video()?.id ?? box.id;
    const blocked = core.addVideoBlock(index);
    this.add.disabled = locked || !!blocked;
    this.note.textContent = blocked || (several
      ? 'Each video is its own take of the whole clip, with its own words and seed. Pick one to see and change it.'
      : 'Make another video of the same moment, a close-up say, and switch to it part-way through.');
    this.add.title = this.note.textContent;
    this.list.hidden = this.openSwitch.hidden = !several;
    const listSignature = JSON.stringify([box.id, videos, picked, locked]);
    if (this.list.dataset.signature !== listSignature) {
      this.list.dataset.signature = listSignature;
      this.list.replaceChildren(...(several ? videos : []).map((video) => {
        const row = el('li');
        const pick = button(videoName(video), 'h3cv-link h3cv-video-pick', () => {
          core.pickVideo(index, video.main ? null : video.id);
          this.on.onChanged?.();
        }, `See and change ${videoName(video).toLowerCase()}`);
        pick.setAttribute('aria-pressed', String(video.id === picked));
        const name = el('span');
        name.append(pick);
        row.append(name, el('span', 'h3cv-plug-role', STATE_WORDS[video.state]));
        if (!video.main) {
          const out = button('Remove', 'h3cv-btn', () => this.edit((now) => now.removeVideoOf(index, video.id)), `Remove ${videoName(video).toLowerCase()} and its switch`);
          out.disabled = locked;
          row.append(out);
        }
        return row;
      }));
    }

    if (!several) return;
    const sw = box.switch, name = (id) => videoName(videos.find((video) => video.id === id) ?? {label: id});
    const played = model.playedFrames(box.frames, box.exact, model.isFresh(state, index));
    const swapSignature = JSON.stringify([box.id, sw.cuts, played, locked, videos.map((video) => video.label)]);
    if (this.swaps.dataset.signature !== swapSignature) {
      this.swaps.dataset.signature = swapSignature;
      this.swaps.replaceChildren(...sw.cuts.map((cut, order) => {
        const field = el('div', 'h3cv-field'), input = el('input', 'h3cv-input');
        const label = `Switch to ${name(cut.to).toLowerCase()} at (seconds)`;
        Object.assign(input, {type: 'number', min: '0', max: (played / model.FPS).toFixed(2), step: String(1 / model.FPS),
          value: (cut.at / model.FPS).toFixed(2), disabled: locked});
        input.setAttribute('aria-label', label);
        input.addEventListener('change', () => {
          const frame = Math.round(Number(input.value) * model.FPS);
          if (Number.isFinite(frame)) this.edit((now) => now.setSwapOf(index, order, frame));
        });
        field.append(el('label', '', label), input);
        return field;
      }));
    }
    const fades = FADES.some(([frames]) => frames === sw.fade) ? FADES : [...FADES, [sw.fade, `A ${model.seconds(sw.fade)} s fade`]];
    this.fade.replaceChildren(...fades.map(([frames, label]) => option(String(frames), label)));
    this.fade.value = String(sw.fade);
    this.fade.disabled = locked;
    this.sound.replaceChildren(option('screen', 'The video on screen'), ...videos.map((video) => option(video.id, videoName(video))));
    this.sound.value = sw.sound ?? 'screen';
    this.sound.disabled = locked;
    const problems = [...(switchFits(state, index) ? [] : [SWAPS_DONT_FIT]), ...model.swapWarnings(state, index)];
    this.warnings.textContent = problems.join(' ');
    this.warnings.hidden = !problems.length;
  }
}
