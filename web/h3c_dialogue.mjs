// Dialogue cues: a recording's exact words at its own source times, mirroring h3_continuity/dialogue.py. Boxes speak
// them as <d> lines, and replacement bridges keep the footage where someone speaks on screen. The pure helpers seed
// cues from a transcript or a Story and compute the check key; DialoguePanel edits them on the Audio page.
import * as model from './h3c_timeline_model.mjs?v=8c63eb7e0297';
import {visibleLength} from './h3c_tracks.mjs?v=b260649e5924';
import {resolveWindows,coalesceWindows} from './h3c_audio_windows.mjs?v=33fd225a7b54';
import {setText, syncChildren} from './h3c_dom.mjs?v=59dbfd6fe908';
import {ensureThemeStyle} from './h3c_theme.mjs?v=51de5e61ad5a';
import {DIALOGUE_CUE_COPY, formatUserError} from './h3c_copy.mjs?v=57ebc74834cd';
import {createAsyncLock, runAsyncAction} from './h3c_async.mjs?v=0bfe6bac6bbe';
import {MAX_SUBTITLE_BYTES, MAX_SUBTITLE_CUES, detectSubtitleFormat, isSubtitleFile, parseSubtitles} from './h3c_timed_text.mjs?v=650c8b71efd2';

export const PORTRAYALS = [['on_screen', 'On screen'], ['voiceover', 'Voiceover'], ['unknown', 'Unknown']];
const AUDIO_SLOT = /^audio[1-9]\d*$/;
const CONTROL = /<\/?d>|<\|[^>]*\|>|<\/?(?:scenetrans|cutoff)>/;
// Clip and cue times are decimal seconds; an edge within this of a window edge is on it, as dialogue.EPSILON.
const EPSILON = 1e-6;

// json.dumps(value, separators=(",", ":")) for the strings and numbers a key holds: ASCII only, as Python escapes.
function pythonJSON(value) {
  return JSON.stringify(value).replace(/[\u007f-\uffff]/g, (char) => `\\u${char.charCodeAt(0).toString(16).padStart(4, '0')}`);
}

// dialogue.alignment_key: what a user checks against the recording, its words, source interval and file.
export async function alignmentKey(cue) {
  const file = cue.recording?.file ?? {};
  const value = [cue.recording?.slot, ['type', 'subfolder', 'filename'].map((key) => file[key] ?? ''), cue.start, cue.end, cue.text];
  return sha1Hex(new TextEncoder().encode(pythonJSON(value)));
}

// crypto.subtle exists only in secure contexts (HTTPS or localhost); ComfyUI is often opened over plain http on a LAN
// address, where checking a cue would throw. The key is not a secret, so fall back to a plain SHA-1.
async function sha1Hex(bytes) {
  const subtle = globalThis.crypto?.subtle;
  if (subtle) {
    const digest = await subtle.digest('SHA-1', bytes);
    return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, '0')).join('');
  }
  return sha1Plain(bytes);
}

export function sha1Plain(bytes) {
  const words = [];
  const total = bytes.length * 8;
  const padded = new Uint8Array(((bytes.length + 8) >> 6 << 6) + 64);
  padded.set(bytes);
  padded[bytes.length] = 0x80;
  const view = new DataView(padded.buffer);
  view.setUint32(padded.length - 8, Math.floor(total / 2 ** 32));
  view.setUint32(padded.length - 4, total >>> 0);
  let h0 = 0x67452301, h1 = 0xefcdab89, h2 = 0x98badcfe, h3 = 0x10325476, h4 = 0xc3d2e1f0;
  const rotl = (x, n) => (x << n) | (x >>> (32 - n));
  for (let offset = 0; offset < padded.length; offset += 64) {
    for (let i = 0; i < 16; i += 1) words[i] = view.getUint32(offset + i * 4);
    for (let i = 16; i < 80; i += 1) words[i] = rotl(words[i - 3] ^ words[i - 8] ^ words[i - 14] ^ words[i - 16], 1);
    let a = h0, b = h1, c = h2, d = h3, e = h4;
    for (let i = 0; i < 80; i += 1) {
      let f, k;
      if (i < 20) { f = (b & c) | (~b & d); k = 0x5a827999; }
      else if (i < 40) { f = b ^ c ^ d; k = 0x6ed9eba1; }
      else if (i < 60) { f = (b & c) | (b & d) | (c & d); k = 0x8f1bbcdc; }
      else { f = b ^ c ^ d; k = 0xca62c1d6; }
      const next = (rotl(a, 5) + f + e + k + words[i]) >>> 0;
      e = d; d = c; c = rotl(b, 30) >>> 0; b = a; a = next;
    }
    h0 = (h0 + a) >>> 0; h1 = (h1 + b) >>> 0; h2 = (h2 + c) >>> 0; h3 = (h3 + d) >>> 0; h4 = (h4 + e) >>> 0;
  }
  return [h0, h1, h2, h3, h4].map((n) => n.toString(16).padStart(8, '0')).join('');
}

export async function isChecked(cue) {
  return !!cue.aligned && cue.aligned === await alignmentKey(cue);
}

export const recordingFile = model.recordingFile;

// Checking says the words and times match the recording as `state` plays it now, so the cue binds to that file.
export async function setChecked(cue, checked, state) {
  const file = checked && state ? recordingFile(state, cue.recording.slot) : null;
  if (file) cue.recording = {...cue.recording, file: structuredClone(file)};
  if (checked) cue.aligned = await alignmentKey(cue);
  else delete cue.aligned;
}

// Why the server would refuse `cue`, or ''.
export function cueProblem(cue) {
  if (!AUDIO_SLOT.test(cue.recording?.slot ?? '') || !cue.recording?.file) return 'Choose a recording uploaded on an audio slot.';
  for (const key of ['start', 'end']) {
    if (typeof cue[key] !== 'number' || !Number.isFinite(cue[key]) || cue[key] < 0) return 'Start and end are seconds of the recording, from 0.';
  }
  if (cue.end <= cue.start) return 'The cue must end after its start.';
  if (typeof cue.text !== 'string' || !cue.text.trim()) return 'Write the exact words spoken.';
  const token = CONTROL.exec(cue.text)?.[0];
  if (token) return `Write only the spoken words: remove ${token}.`;
  if (!PORTRAYALS.some(([value]) => value === cue.portrayal)) return 'Choose an on screen, voiceover or unknown portrayal.';
  return '';
}

function freeIds(existing) {
  const used = new Set(existing.map((cue) => cue.id));
  let n = 0;
  return () => {
    do n += 1; while (used.has(`c${n}`));
    used.add(`c${n}`);
    return `c${n}`;
  };
}

const recording = (clip) => ({slot: clip.slot, file: structuredClone(clip.file)});

// A draft cue on `clip`: the first second of its placed window, words still to be written.
export function newCue(existing, clip) {
  return {id: freeIds(existing)(), recording: recording(clip), start: clip.source_start,
    end: Math.min(clip.source_start + 1, clip.source_start + clip.duration), text: '', speaker: '', portrayal: 'unknown',
    origin: 'manual'};
}

// {cues, skipped}: a supplied timed transcript (SRT, WebVTT, or Whisper JSON) of `clip`'s recording as unchecked
// cues. Times are the recording's own; portrayal is unknown until someone looks at the footage. Segments keep their
// speaker; empty ones are skipped.
export function cuesFromTranscript(data, clip, existing, {filename = ''} = {}) {
  let source = data;
  if (typeof data === 'string') {
    const fmt = detectSubtitleFormat(data, filename);
    if (fmt === 'json') {
      const cleanJson = data.startsWith('\uFEFF') ? data.slice(1) : data;
      source = JSON.parse(cleanJson);
    } else {
      source = parseSubtitles(data, {format: fmt, filename, extractSpeakers: true});
    }
  }
  const segments = Array.isArray(source) ? source : Array.isArray(source?.segments) ? source.segments
    : Array.isArray(source?.chunks) ? source.chunks : null;
  if (!segments) throw new Error("A transcript needs SRT, WebVTT, or Whisper JSON segments, chunks, or a timing array of lines; words alone don't mark lines.");
  if (segments.length > MAX_SUBTITLE_CUES) {
    throw new Error(`H3 Subtitles: subtitle content exceeds maximum of ${MAX_SUBTITLE_CUES} cues.`);
  }
  const next = freeIds(existing), cues = [];
  let skipped = 0;
  segments.forEach((segment, index) => {
    let start = segment?.start, end = segment?.end;
    if (Array.isArray(segment?.timestamp)) [start, end] = segment.timestamp;
    const text = String(segment?.text ?? segment?.value ?? '').trim();
    const token = CONTROL.exec(text)?.[0];
    if (token) throw new Error(`Transcript segment ${index + 1} contains ${token}; cues hold only the spoken words.`);
    if (!text || !Number.isFinite(start) || !Number.isFinite(end) || start < 0 || end <= start) { skipped += 1; return; }
    cues.push({id: next(), recording: recording(clip), start, end, text,
      speaker: typeof segment.speaker === 'string' ? segment.speaker : '', portrayal: 'unknown', origin: 'transcript'});
  });
  return {cues, skipped};
}

const DIALOGUE_TAG = /<d>([\s\S]*?)<\/d>/gi;
const LANG_PREFIX = /^\[([^\]\r\n]+)\]\s*/;
const SPEAKER_BEFORE = /([^\n.:;!?]{1,48}?)(?:\s*\(S\d+[^)]*\))?(?:,\s*[^:,]{1,40},)?\s+(?:says(?:\s+in\s+an\s+off-screen\s+voiceover)?|sings|whispers|shouts|asks|replies|calls)\s*:\s*$/i;

// Extract spoken <d>[Lang] ...</d> and <d>...</d> lines directly from a box prompt.
export function promptDialogueLines(prompt) {
  if (typeof prompt !== 'string' || !/<d>/i.test(prompt)) return [];
  const lines = [];
  for (const match of prompt.matchAll(DIALOGUE_TAG)) {
    let raw = String(match[1] ?? '').trim();
    let language = '';
    const langMatch = LANG_PREFIX.exec(raw);
    if (langMatch) {
      language = langMatch[1].trim();
      raw = raw.slice(langMatch[0].length).trim();
    }
    if (!raw || CONTROL.test(raw)) continue;
    const before = prompt.slice(Math.max(0, match.index - 160), match.index);
    const clause = before.split(/\r?\n/).at(-1) ?? '';
    const voiceover = /\b(?:voiceover|off[- ]screen)\b/i.test(clause);
    const sp = SPEAKER_BEFORE.exec(clause);
    let speaker = sp ? sp[1].replace(/^\[Shot\s+\d+\]\s*/i, '').trim() : '';
    if (speaker.length > 40 || /^(?:he|she|they|someone|a voice|the voice)$/i.test(speaker)) speaker = '';
    lines.push({text: raw, language, speaker, portrayal: voiceover ? 'voiceover' : 'on_screen'});
  }
  return lines;
}

export function hasStoryDialogue(state) {
  return (state?.boxes ?? []).some((box) =>
    box.source?.reply?.shots?.some((shot) => shot.dialogue?.length)
    || promptDialogueLines(box.prompt).length > 0,
  );
}

// {cues, skipped}: the dialogue Story planned for each box (legacy source.reply.shots or <d> tags in box.prompt),
// mapped onto the recording through `clip`'s placement. Planned timing still needs checking; lines that don't lie
// wholly inside the placed window are skipped.
export function cuesFromStory(state, clip, existing, context) {
  const next = freeIds(existing), cues = [];
  const windows=coalesceWindows(resolveWindows(clip,model.audioBoxSpans(state)));
  const names = new Map((state.bible?.entities ?? []).map((entity) => [entity.id, entity.name]));
  let skipped = 0, start = 0;
  state.boxes.forEach((box, index) => {
    const visible = visibleLength(box);
    const legacyShots = box.source?.reply?.shots ?? [];
    const hasLegacy = legacyShots.some((shot) => shot.dialogue?.length);
    if (hasLegacy) {
      const planned = box.source?.frame?.carried;
      const carried = Number.isFinite(planned) ? planned : model.isFresh(state, index) ? 0 : context;
      const origin = (start - carried) / model.FPS;
      for (const shot of legacyShots) {
        for (const line of shot.dialogue ?? []) {
          const first = origin + line.start_ms / 1000, last = origin + line.end_ms / 1000;
          const text = String(line.text ?? '').trim();
          const window=windows.find(w=>first>=w.start-EPSILON && last<=w.start+w.duration+EPSILON);
          if (!text || !(last > first) || !window
            || CONTROL.test(text)) { skipped += 1; continue; }
          const offset = window.source_start-window.start;
          cues.push({id: next(), recording: recording(clip), start: Math.max(0, first + offset), end: last + offset, text,
            speaker: String(line.speaker ?? '').trim() || names.get(line.subject) || line.subject || '',
            ...(typeof line.language === 'string' && line.language ? {language: line.language} : {}),
            portrayal: line.voiceover ? 'voiceover' : 'on_screen', origin: 'story'});
        }
      }
    } else {
      const promptLines = promptDialogueLines(box.prompt);
      if (promptLines.length) {
        const boxStart = start / model.FPS;
        const boxDur = visible / model.FPS;
        const slice = boxDur / promptLines.length;
        promptLines.forEach((line, i) => {
          const first = boxStart + i * slice;
          const last = boxStart + (i + 1) * slice;
          const window = windows.find((w) => first >= w.start - EPSILON && last <= w.start + w.duration + EPSILON);
          if (!(last > first) || !window) { skipped += 1; return; }
          const offset = window.source_start - window.start;
          cues.push({
            id: next(),
            recording: recording(clip),
            start: Math.max(0, first + offset),
            end: last + offset,
            text: line.text,
            speaker: line.speaker,
            ...(line.language ? {language: line.language} : {}),
            portrayal: line.portrayal,
            origin: 'story',
          });
        });
      }
    }
    start += visible;
  });
  return {cues, skipped};
}

const span = (sequence) => `${sequence[0].toFixed(2)}–${sequence[1].toFixed(2)} s`;

// The server's view of a cue (an item of status.dialogue.cues), in a sentence.
export function cueStatusLine(item) {
  if (!item) return DIALOGUE_CUE_COPY.waitingForStatus;
  if (item.state === 'changed') return DIALOGUE_CUE_COPY.changed(item.slot);
  if (item.state === 'missing') return DIALOGUE_CUE_COPY.missing(item.slot);
  const checked = item.aligned ? 'Checked' : 'Not checked';
  if (!item.placed) return DIALOGUE_CUE_COPY.outsideWindow(checked);
  return DIALOGUE_CUE_COPY.playsInVideo(checked, span(item.sequence), Boolean(item.cut));
}

const STYLE_ID = 'h3cd-style';
const CSS = `
.h3cd-list { display: flex; flex-direction: column; gap: 6px; }
.h3cd-cue { display: flex; flex-direction: column; gap: 3px; padding: 5px 6px; border: 1px solid #465066; border-radius: 4px; }
.h3cd-cue.problem { border-color: #e0605a; }
.h3cd-cue .h3ct-number { width: 6.5em; }
.h3cd-state.problem { color: #ff8a80; }
`;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function button(label, title, onClick) {
  const node = el('button', 'h3ct-button', label);
  node.type = 'button';
  node.title = title;
  node.addEventListener('click', (event) => { event.preventDefault(); onClick(); });
  return node;
}

function labelled(label, control) {
  const node = el('label', 'h3ct-field');
  node.append(el('span', 'h3ct-label', label), control);
  return node;
}

function injectStyle() {
  ensureThemeStyle();
  if (document.getElementById(STYLE_ID)) return;
  const style = el('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

export class DialoguePanel {
  // editor: the Timeline editor; its state holds `dialogue`, its status `dialogue.cues`.
  constructor(editor) {
    injectStyle();
    this.editor = editor;
    this._importLock = createAsyncLock();
    this._cueRows = new Map();
    this._draftControls = null;
    this._wasReadOnly = false;
    this.root = el('details', 'h3ct-audio-settings h3cd');
    this.summary = el('summary', null, 'Dialogue cues');
    this.slotSelect = el('select', 'h3ct-select');
    this.slotSelect.setAttribute('aria-label', 'Recording the cues belong to');
    this.slotSelect.addEventListener('change', () => this.render(true));
    this.upload = el('input');
    this.upload.type = 'file'; this.upload.accept = '.json,.srt,.vtt,application/json,text/vtt,application/x-subrip,text/plain'; this.upload.hidden = true;
    this.upload.addEventListener('change', () => {
      const file = this.upload.files?.[0]; this.upload.value = '';
      if (file) this.importTranscript(file);
    });
    this.importButton = button('Import transcript…', 'Add cues from a timed transcript or subtitle file of this recording '
      + '(SRT, WebVTT, or Whisper JSON); segments and speaker prefixes keep their speaker', () => {
      if (!this.isReadOnly() && !this._importLock.busy) this.upload.click();
    });
    this.storyButton = button('From Story', "Add cues from the dialogue Story planned for each clip, placed through this recording's clip",
      () => this.fromStory());
    this.lockButton = button('Lock recording', 'Keep this recording on the sequence clock: no bridge may then add time '
      + 'inside it', () => this.lock());
    this.message = el('span', 'h3ct-hint');
    this.message.setAttribute('role', 'status');
    const head = el('div', 'h3ct-row');
    head.append(labelled('Recording', this.slotSelect), this.importButton, this.storyButton, this.lockButton, this.upload, this.message);
    this.list = el('div', 'h3cd-list');
    this.draftEl = el('div', 'h3cd-cue');
    this.player = el('audio');
    this.player.preload = 'none';
    this.player.addEventListener('timeupdate', () => {
      if (this.stopAt != null && this.player.currentTime >= this.stopAt) { this.player.pause(); this.stopAt = null; }
    });
    this.root.append(this.summary, el('p', 'h3ct-hint', "Each cue holds a recording's exact words at its own times. Clips "
      + 'speak them as <d> lines on their own clock, and replacement bridges keep the footage where someone speaks on '
      + 'screen. Check a cue once its words and times match the recording.'), head, this.list, this.draftEl);
    this.root.addEventListener('dragover', (event) => {
      if (this.isReadOnly()) return;
      if (event.dataTransfer?.types?.includes('Files')) { event.preventDefault(); event.stopPropagation(); }
    });
    this.root.addEventListener('drop', (event) => {
      if (this.isReadOnly()) return;
      const file = event.dataTransfer?.files?.[0];
      if (file && isSubtitleFile(file)) {
        event.preventDefault(); event.stopPropagation();
        this.importTranscript(file);
      }
    });
  }

  get cues() { return Array.isArray(this.editor.state.dialogue?.cues) ? this.editor.state.dialogue.cues : []; }

  clips() { return (this.editor.state.audio_clips ?? []).filter((clip) => clip.file); }

  clip() {
    const clips = this.clips();
    return clips.find((clip) => clip.slot === this.slotSelect.value) ?? clips[0];
  }

  serverCue(id) {
    return this.editor.stale ? undefined : this.editor.status?.dialogue?.cues?.find((item) => item.id === id);
  }

  isReadOnly() {
    return (this.editor?.readOnly?.length ?? 0) > 0 || this.editor?.promptDraftsReady?.() === false;
  }

  _isReadOnlyForRender() {
    if ((this.editor?.readOnly?.length ?? 0) > 0) return true;
    if (this.editor?.promptForm?.hasDrafts?.()) return true;
    if (typeof this.editor?.promptForm?.hasDrafts === 'function') return false;
    if (typeof this.editor?.promptDraftsReady === 'function' && Object.hasOwn(this.editor, 'promptDraftsReady')) {
      return this.editor.promptDraftsReady() === false;
    }
    return false;
  }

  commitDialogueChange(mutate, {renderPanel = true, successMessage = null, rollback = null} = {}) {
    if (this.isReadOnly()) return false;
    const state = this.editor.state;
    const hadDialogue = Object.hasOwn(state, 'dialogue');
    const prevDialogue = hadDialogue ? structuredClone(state.dialogue) : undefined;
    this.editor.host?.undoStep?.();
    if (mutate() === false) return false;
    const committed = this.editor.commit(renderPanel) !== false;
    if (!committed) {
      if (rollback) rollback();
      if (hadDialogue) state.dialogue = prevDialogue;
      else delete state.dialogue;
      this.render(true, {forceValues: true});
      return false;
    }
    this.editor.host?.undoStep?.();
    if (successMessage !== null) setText(this.message, successMessage);
    return true;
  }

  add(found, what) {
    const successMessage = `Added ${found.cues.length} cue${found.cues.length === 1 ? '' : 's'} from ${what}`
      + `${found.skipped ? `; skipped ${found.skipped}` : ''}. Check each against the recording.`;
    return this.commitDialogueChange(() => {
      const state = this.editor.state;
      state.dialogue ??= {version: 1, cues: []};
      state.dialogue.cues = [...(state.dialogue.cues ?? []), ...found.cues];
    }, {renderPanel: true, successMessage});
  }

  async importTranscript(file) {
    if (this.isReadOnly()) return;
    if (!this.clip()) return;
    const result = await runAsyncAction({
      button: this.importButton,
      busyLabel: 'Importing…',
      lock: this._importLock,
      onBusyChange: () => {
        this.importButton.disabled = this._isReadOnlyForRender() || !this.clip() || this._importLock.busy;
      },
    }, async () => {
      const originalState = this.editor.state;
      const clip = this.clip();
      if (!clip) return null;
      const targetSlot = clip.slot;
      try {
        if (typeof file?.size === 'number' && file.size > MAX_SUBTITLE_BYTES) {
          throw new Error(`H3 Subtitles: subtitle file exceeds maximum size of ${MAX_SUBTITLE_BYTES / (1024 * 1024)} MiB.`);
        }
        const text = await file.text();
        if (originalState !== this.editor.state || this.isReadOnly()) {
          throw new Error('The project changed; import the file again.');
        }
        const activeClip = this.clips().find((item) => item.slot === targetSlot);
        if (!activeClip) throw new Error('The recording changed; import the file again.');
        return {found: cuesFromTranscript(text, activeClip, this.cues, {filename: file.name}), filename: file.name};
      } catch (error) {
        setText(this.message, formatUserError(error, 'Could not import subtitle file. Try again.'));
        return null;
      }
    });
    if (result) this.add(result.found, result.filename);
  }

  fromStory() {
    if (this.isReadOnly()) return;
    const clip = this.clip();
    if (clip) this.add(cuesFromStory(this.editor.state, clip, this.cues, this.editor.host.context()), 'the Story');
  }

  lock() {
    if (this.isReadOnly()) return false;
    const clip = this.clip();
    if (!clip) return false;
    const hadLocked = Object.hasOwn(clip, 'locked');
    const prevLocked = clip.locked;
    return this.commitDialogueChange(() => {
      clip.locked = true;
    }, {
      rollback: () => {
        if (hadLocked) clip.locked = prevLocked;
        else delete clip.locked;
      },
    });
  }

  // `change(copy)` edits a copy of cue `index`; the cue takes it only when the server would accept it.
  edit(index, change) {
    if (this.isReadOnly()) return false;
    const cue = this.cues[index];
    if (!cue) return false;
    const copy = structuredClone(cue);
    change(copy);
    const problem = cueProblem(copy);
    if (problem) { setText(this.message, problem); this.render(true, {forceValues: true}); return false; }
    const committed = this.commitDialogueChange(() => {
      this.editor.state.dialogue.cues[index] = copy;
    }, {renderPanel: false, successMessage: ''});
    if (committed) this.render(true);
    return committed;
  }

  audition(cue) {
    const clip = (this.editor.state.audio_clips ?? []).find((item) => item.slot === cue.recording.slot);
    const file = clip?.file ?? cue.recording.file;
    const src = this.editor.host.viewUrl(file);
    if (this.player.dataset.source !== src) { this.player.src = src; this.player.dataset.source = src; }
    this.player.currentTime = cue.start;
    this.stopAt = cue.end;
    this.player.play().catch(() => { setText(this.message, 'The recording could not play here.'); });
  }

  timeInput(label, value, onChange) {
    const input = el('input', 'h3ct-number');
    input.type = 'number'; input.min = '0'; input.step = '0.01'; input.value = String(Number(value.toFixed(3)));
    input.setAttribute('aria-label', label);
    input.addEventListener('change', () => onChange(Number(input.value)));
    return input;
  }

  cueRow(cue, {readOnly = this._isReadOnlyForRender(), forceValues = false} = {}) {
    const cueId = cue.id;
    let entry = this._cueRows.get(cueId);
    if (!entry) {
      const row = el('div', 'h3cd-cue');
      const top = el('div', 'h3ct-row');
      const playButton = button('▶', 'Play this cue from the recording', () => {
        const current = this.cues.find((item) => item.id === cueId);
        if (current) this.audition(current);
      });
      const editCurrent = (change) => {
        const liveIndex = this.cues.findIndex((item) => item.id === cueId);
        if (liveIndex >= 0) this.edit(liveIndex, change);
      };
      const startInput = this.timeInput(`Cue ${cueId} start`, cue.start, (value) => editCurrent((copy) => { copy.start = value; }));
      const endInput = this.timeInput(`Cue ${cueId} end`, cue.end, (value) => editCurrent((copy) => { copy.end = value; }));
      const slotHint = el('span', 'h3ct-hint', `s of @${cue.recording.slot}`);
      const speaker = el('input', 'h3ct-input');
      speaker.placeholder = 'Speaker'; speaker.setAttribute('aria-label', `Cue ${cueId} speaker`);
      speaker.addEventListener('change', () => editCurrent((copy) => { copy.speaker = speaker.value; }));
      const portrayal = el('select', 'h3ct-select');
      portrayal.setAttribute('aria-label', `Cue ${cueId} portrayal`);
      portrayal.title = 'On screen: the speaker is visible and their lips move. Voiceover: no visible lips move with it. '
        + 'Unknown keeps the footage protected like on-screen speech';
      for (const [value, label] of PORTRAYALS) {
        const option = el('option', null, label); option.value = value; portrayal.append(option);
      }
      portrayal.addEventListener('change', () => editCurrent((copy) => { copy.portrayal = portrayal.value; }));
      const checked = el('input');
      checked.type = 'checkbox';
      checked.setAttribute('aria-label', `Cue ${cueId} checked against the recording`);
      checked.addEventListener('change', async () => {
        if (this.isReadOnly()) {
          this.render(true, {forceValues: true});
          return;
        }
        const liveIndex = this.cues.findIndex((item) => item.id === cueId);
        if (liveIndex < 0) {
          this.render(true, {forceValues: true});
          return;
        }
        const current = this.cues[liveIndex];
        const copy = structuredClone(current);
        await setChecked(copy, checked.checked, this.editor.state);
        if (this.isReadOnly()) {
          this.render(true, {forceValues: true});
          return;
        }
        const afterIndex = this.cues.findIndex((item) => item.id === cueId);
        if (afterIndex < 0 || this.cues[afterIndex] !== current) {
          this.render(true, {forceValues: true});
          return;
        }
        const committed = this.commitDialogueChange(() => {
          this.editor.state.dialogue.cues[afterIndex] = copy;
        }, {renderPanel: false});
        if (committed) this.render(true);
      });
      const checkField = labelled('Checked', checked);
      checkField.title = 'The words and times match the recording this slot plays now; editing them clears the check';
      const removeButton = button('Remove', 'Remove this cue', () => {
        if (this.isReadOnly()) return;
        const liveIndex = this.cues.findIndex((item) => item.id === cueId);
        if (liveIndex < 0) return;
        this.commitDialogueChange(() => {
          this.editor.state.dialogue.cues = this.cues.filter((_, i) => i !== liveIndex);
        });
      });
      top.append(playButton, startInput, el('span', 'h3ct-hint', '–'), endInput, slotHint, speaker, portrayal, checkField, removeButton);
      const text = el('textarea', 'h3ct-text');
      text.rows = 1; text.setAttribute('aria-label', `Cue ${cueId} words`);
      text.addEventListener('change', () => editCurrent((copy) => { copy.text = text.value; }));
      const state = el('div', 'h3cd-state h3ct-hint', '');
      row.append(top, text, state);
      entry = {row, playButton, startInput, endInput, slotHint, speaker, portrayal, checked, removeButton, text, state};
      this._cueRows.set(cueId, entry);
    }
    const item = this.serverCue(cueId);
    const active = document.activeElement;
    const nextStart = String(Number(cue.start.toFixed(3)));
    if ((forceValues || active !== entry.startInput) && entry.startInput.value !== nextStart) entry.startInput.value = nextStart;
    const nextEnd = String(Number(cue.end.toFixed(3)));
    if ((forceValues || active !== entry.endInput) && entry.endInput.value !== nextEnd) entry.endInput.value = nextEnd;
    setText(entry.slotHint, `s of @${cue.recording.slot}`);
    const nextSpeaker = cue.speaker ?? '';
    if ((forceValues || active !== entry.speaker) && entry.speaker.value !== nextSpeaker) entry.speaker.value = nextSpeaker;
    const nextPortrayal = cue.portrayal;
    if (entry.portrayal.value !== nextPortrayal) entry.portrayal.value = nextPortrayal;
    const nextChecked = item ? Boolean(item.aligned && item.state !== 'changed') : !!cue.aligned;
    if (entry.checked.checked !== nextChecked) entry.checked.checked = nextChecked;
    const nextText = cue.text;
    if ((forceValues || active !== entry.text) && entry.text.value !== nextText) entry.text.value = nextText;

    entry.playButton.disabled = false;
    entry.startInput.disabled = readOnly;
    entry.endInput.disabled = readOnly;
    entry.speaker.disabled = readOnly;
    entry.portrayal.disabled = readOnly;
    entry.checked.disabled = readOnly;
    entry.removeButton.disabled = readOnly;
    entry.text.disabled = readOnly;

    const line = cueStatusLine(item);
    const problem = !!item && (item.state !== 'bound' || item.cut);
    setText(entry.state, line);
    entry.state.classList.toggle('problem', problem);
    entry.row.classList.toggle('problem', problem);
    return entry.row;
  }

  renderDraft(clip, readOnly = this._isReadOnlyForRender()) {
    if (!clip) {
      if (this.draftEl.childNodes.length) this.draftEl.replaceChildren();
      this._draftControls = null;
      return;
    }
    const resetDraft = this.draft?.recording?.slot !== clip.slot;
    if (resetDraft) this.draft = newCue(this.cues, clip);
    const draft = this.draft;
    let controls = this._draftControls;
    if (!controls) {
      const text = el('textarea', 'h3ct-text');
      text.rows = 1; text.placeholder = 'The exact words spoken';
      text.setAttribute('aria-label', 'New cue words');
      text.addEventListener('input', () => { if (this.draft) this.draft.text = text.value; });
      const speaker = el('input', 'h3ct-input');
      speaker.placeholder = 'Speaker'; speaker.setAttribute('aria-label', 'New cue speaker');
      speaker.addEventListener('input', () => { if (this.draft) this.draft.speaker = speaker.value; });
      const portrayal = el('select', 'h3ct-select');
      portrayal.setAttribute('aria-label', 'New cue portrayal');
      for (const [value, label] of PORTRAYALS) {
        const option = el('option', null, label); option.value = value; portrayal.append(option);
      }
      portrayal.addEventListener('change', () => { if (this.draft) this.draft.portrayal = portrayal.value; });
      const startInput = this.timeInput('New cue start', draft.start, (value) => { if (this.draft) this.draft.start = value; });
      const endInput = this.timeInput('New cue end', draft.end, (value) => { if (this.draft) this.draft.end = value; });
      const slotHint = el('span', 'h3ct-hint', `s of @${clip.slot}`);
      const addButton = button('Add cue', 'Add this cue to the recording', () => {
        if (this.isReadOnly()) return;
        const currentDraft = this.draft;
        if (!currentDraft) return;
        currentDraft.id = freeIds(this.cues)();
        const problem = cueProblem(currentDraft);
        if (problem) { setText(this.message, problem); return; }
        const cueCopy = structuredClone(currentDraft);
        if (this.add({cues: [cueCopy], skipped: 0}, 'the form')) {
          this.draft = null;
          this.renderDraft(this.clip());
        }
      });
      const row = el('div', 'h3ct-row');
      row.append(el('span', 'h3ct-label', 'New cue'), startInput, el('span', 'h3ct-hint', '–'), endInput, slotHint, speaker, portrayal, addButton);
      controls = {row, startInput, endInput, slotHint, speaker, portrayal, addButton, text};
      this._draftControls = controls;
    }
    const active = document.activeElement;
    const nextStart = String(Number(draft.start.toFixed(3)));
    if ((resetDraft || active !== controls.startInput) && controls.startInput.value !== nextStart) controls.startInput.value = nextStart;
    const nextEnd = String(Number(draft.end.toFixed(3)));
    if ((resetDraft || active !== controls.endInput) && controls.endInput.value !== nextEnd) controls.endInput.value = nextEnd;
    setText(controls.slotHint, `s of @${clip.slot}`);
    if ((resetDraft || active !== controls.speaker) && controls.speaker.value !== draft.speaker) controls.speaker.value = draft.speaker;
    if (controls.portrayal.value !== draft.portrayal) controls.portrayal.value = draft.portrayal;
    if ((resetDraft || active !== controls.text) && controls.text.value !== draft.text) controls.text.value = draft.text;

    controls.startInput.disabled = readOnly;
    controls.endInput.disabled = readOnly;
    controls.speaker.disabled = readOnly;
    controls.portrayal.disabled = readOnly;
    controls.addButton.disabled = readOnly;
    controls.text.disabled = readOnly;

    syncChildren(this.draftEl, [controls.row, controls.text]);
  }

  // Reconciles cue rows in place; `force` updates even while typing, and `forceValues` reverts rejected inputs.
  render(force = false, {forceValues = false} = {}) {
    const state = this.editor.state, clips = this.clips();
    const cues = this.cues;
    const readOnly = this._isReadOnlyForRender();
    const checked = cues.filter((cue) => this.serverCue(cue.id)?.aligned).length;
    setText(this.summary, `Dialogue cues${cues.length ? ` · ${cues.length}${this.editor.stale ? '' : `, ${checked} checked`}` : ''}`);
    this.root.hidden = !clips.length && !cues.length;
    const signature = JSON.stringify([readOnly, state.dialogue, clips.map((clip) => [clip.slot, clip.file, clip.locked, clip.box_windows]),
      (state.boxes ?? []).map((box) => [box.id, box.frames, promptDialogueLines(box.prompt).length]),
      this.editor.stale ? null : this.editor.status?.dialogue]);
    const activeEl = document.activeElement;
    const typing = Boolean(activeEl && this.root.contains(activeEl) && (
      activeEl.tagName === 'TEXTAREA'
      || (activeEl.tagName === 'INPUT' && String(activeEl.type || 'text').toLowerCase() !== 'checkbox')
    ));
    if (!force && (this.signature === signature || (typing && readOnly === this._wasReadOnly))) return;
    this.signature = signature;
    const optionSpecs = clips.map((clip) => [clip.slot, `@${clip.slot} · ${clip.title ?? 'Audio'}${clip.locked ? ' · locked' : ''}`]);
    const sameOptions = this.slotSelect.options.length === optionSpecs.length
      && optionSpecs.every(([value, label], index) => {
        const opt = this.slotSelect.options[index];
        return opt.value === value && opt.textContent === label;
      });
    if (!sameOptions) {
      const chosen = this.slotSelect.value;
      this.slotSelect.replaceChildren(...optionSpecs.map(([value, label]) => {
        const option = el('option', null, label);
        option.value = value;
        return option;
      }));
      if (clips.some((clip) => clip.slot === chosen)) this.slotSelect.value = chosen;
    }
    this.slotSelect.disabled = false;
    const clip = this.clip();
    this.importButton.disabled = readOnly || !clip || this._importLock.busy;
    this.storyButton.disabled = readOnly || !clip;
    this.storyButton.hidden = !hasStoryDialogue(state);
    this.lockButton.disabled = readOnly || !clip || clip.locked === true;
    this.lockButton.hidden = !clip || clip.locked === true;
    if (readOnly) {
      setText(this.message, (this.editor?.readOnly?.length ?? 0) > 0
        ? 'Read-only timeline: dialogue cues cannot be edited here.'
        : 'Apply or discard pending prompt edits before editing dialogue cues.');
    } else if (!clip) setText(this.message, 'Upload a recording to an audio lane to add its cues.');
    else if (this._wasReadOnly) setText(this.message, '');
    this._wasReadOnly = readOnly;

    const activeIds = new Set(cues.map((cue) => cue.id));
    for (const id of this._cueRows.keys()) {
      if (!activeIds.has(id)) this._cueRows.delete(id);
    }
    const rows = cues.map((cue) => this.cueRow(cue, {readOnly, forceValues}));
    syncChildren(this.list, rows);
    this.renderDraft(clip, readOnly);
  }
}
