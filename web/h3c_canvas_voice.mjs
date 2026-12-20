// A character's voice on its card in Canvas: a few words on how they sound, and a recording of them speaking.
// Both are saved by the Cast functions Classic's Cast page calls.
import { voiceClipOf, withVoice } from './h3c_voices.mjs?v=0f283fd2008f';
import { button, el } from './h3c_canvas_view.mjs?v=d91d32a3a456';

export class VoicePart {
  // `apply(change)` saves the card's character as `change(entity)` returns it; `cast()` is Classic's Cast, or null;
  // `note(text)` shows why something did not happen; `changed()` redraws the shell.
  constructor({apply, cast, note, changed}) {
    this.apply = apply;
    this.cast = cast;
    this.note = note;
    this.changed = changed;
    this.entity = null;
    this.clip = null;
    this.host = null;
    this.playing = null;

    this.words = el('input', 'h3cv-input');
    this.words.placeholder = 'How they sound when they speak';
    this.words.addEventListener('change', () => this.apply((entity) => withVoice(entity, this.words.value)));
    const wordsField = el('label', 'h3cv-field');
    wordsField.append(el('span', 'h3cv-label', 'Voice'), this.words,
      el('p', 'h3cv-help', 'The story writer uses this when it writes what they say. Clips already written keep their words.'));

    this.file = el('span', 'h3cv-voice-file');
    this.audio = el('audio');
    this.audio.hidden = true;
    this.audio.addEventListener('ended', () => this.stop());
    this.audio.addEventListener('error', () => this.stop());
    this.play = button('Play', 'h3cv-btn', () => this.toggle());
    this.input = el('input');
    this.input.type = 'file';
    this.input.accept = 'audio/*';
    this.input.hidden = true;
    this.input.addEventListener('change', () => {
      const [file] = this.input.files ?? [];
      this.input.value = '';
      if (file) this.send(file);
    });
    this.upload = button('Upload…', 'h3cv-btn', () => this.input.click());
    this.remove = button('Remove', 'h3cv-btn', () => this.drop());
    const row = el('div', 'h3cv-row');
    row.append(this.file, this.play, this.upload, this.remove);
    const recording = el('div', 'h3cv-field');
    recording.append(el('span', 'h3cv-label', 'Voice recording'), row, this.input, this.audio,
      el('p', 'h3cv-help', 'A short recording of them speaking. The clips where they speak send it to H3, so they sound the same in each.'));

    this.root = el('div', 'h3cv-voice');
    this.root.append(wordsField, recording);
  }

  async send(file) {
    const cast = this.cast(), entity = this.entity;
    if (!cast?.uploadClip || !entity) return;
    this.stop();
    const done = await cast.uploadClip(entity, file);
    this.note(done ? '' : cast.note || 'The recording could not be added.');
    this.changed();
  }

  async drop() {
    const cast = this.cast(), entity = this.entity;
    if (!cast?.removeClip || !entity?.voice_clip) return;
    this.stop();
    const done = await cast.removeClip(entity);
    this.note(done ? '' : cast.note || 'The recording could not be removed.');
    this.changed();
  }

  toggle() {
    if (this.playing) return this.stop();
    if (!this.clip || !this.host) return;
    this.playing = this.clip.slot;
    this.audio.src = this.host.viewUrl(this.clip.file);
    this.audio.play?.()?.catch?.(() => this.stop());
    this.play.textContent = 'Stop';
  }

  stop() {
    if (!this.playing) return;
    this.playing = null;
    this.audio.pause?.();
    this.play.textContent = 'Play';
  }

  // Shows `entity`'s voice, or hides the part for a card that is not a character.
  draw(core, entity, {locked = false} = {}) {
    const character = entity?.kind === 'character' ? entity : null;
    if (this.entity?.id !== character?.id) this.stop();
    this.entity = character;
    this.host = core.host;
    this.root.hidden = !character;
    if (!character) return;
    const clip = this.clip = voiceClipOf(core.state, character), cast = this.cast();
    if (this.playing && this.playing !== clip?.slot) this.stop();
    if (document.activeElement !== this.words) this.words.value = character.voice ?? '';
    this.file.textContent = clip ? clip.file.filename : 'No recording yet';
    this.play.hidden = this.remove.hidden = !clip;
    this.upload.textContent = clip ? 'Replace…' : 'Upload…';
    const off = locked || !!cast?.busy;
    this.words.disabled = off;
    this.upload.disabled = off || !cast?.uploadClip;
    this.remove.disabled = off || !cast?.removeClip;
  }
}
