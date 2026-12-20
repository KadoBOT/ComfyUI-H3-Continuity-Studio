// What Canvas shows for a sound placed in time: a way to hear the recording, what it is, and the piece of it each
// clip hears. Where it lies in time, its trim and its description are set on Classic's timeline; nothing here
// changes the film.
import { button, el } from './h3c_canvas_view.mjs?v=5146385fe8b9';

export class SoundPart {
  // on: onClip(index): show clip `index`.
  constructor(on = {}) {
    this.on = on;
    this.root = el('div', 'h3cv-panel-part');
    this.audio = el('audio', 'h3cv-audio');
    Object.assign(this.audio, {controls: true, preload: 'none'});
    this.missing = el('p', 'h3cv-help', 'This recording has no file to play here.');
    this.words = el('p', 'h3cv-sound-words');
    this.hears = el('div', 'h3cv-clipchips');
    this.hears.setAttribute('role', 'group');
    this.hears.setAttribute('aria-label', 'The clips that hear it');
    this.none = el('p', 'h3cv-help');
    this.note = el('p', 'h3cv-help', 'Where it lies in time, its trim and its description are set on Classic’s timeline.');
    const heard = el('div', 'h3cv-field');
    heard.append(el('span', 'h3cv-label', 'Heard under'), this.hears, this.none);
    this.root.append(this.audio, this.missing, this.words, heard, this.note);
  }

  // card: the board's card of the recording.
  draw(card) {
    const url = card.audio ?? '';
    if ((this.audio.dataset.src ?? '') !== url) {
      this.audio.dataset.src = url;
      if (url) this.audio.src = url;
      else {
        this.audio.removeAttribute('src');
        this.audio.load?.();
      }
    }
    this.audio.hidden = !url;
    this.missing.hidden = !!url;
    this.words.textContent = card.description;
    this.words.hidden = !card.description;
    this.none.textContent = card.off ? 'It is switched off, so no clip hears it.' : 'No clip lies under it.';
    this.none.hidden = card.hears.length > 0;
    const signature = JSON.stringify([card.key, card.hears.map((heard) => [heard.index, heard.text])]);
    if (this.hears.dataset.signature === signature) return;
    this.hears.dataset.signature = signature;
    this.hears.replaceChildren(...card.hears.map((heard) => button(`Clip ${heard.index + 1} · ${heard.text}`, 'h3cv-clipchip',
      () => this.on.onClip?.(heard.index), `Clip ${heard.index + 1} hears ${heard.text} of the recording. Select to show the clip.`)));
  }
}
