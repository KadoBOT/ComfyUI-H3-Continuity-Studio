import * as tracks from './h3c_tracks.mjs?v=4b50c85b60ed';
import * as model from './h3c_timeline_model.mjs?v=9130e14dff74';
import { importWhisper, validateTimedText, setTextSync, textClock, projectTimedText } from './h3c_timed_text.mjs?v=57529983e42f';
import { loadAudio, loaded, beatTimes, drawWave } from './h3c_waveform.mjs?v=162256e10b5b';
import {captureWindows,resolveWindows,unlockWindows,lockEligibility,sourceOrigin,outputWindows,equivalentWindows,timelineAudioParts} from './h3c_audio_windows.mjs?v=767f832d1666';
import {replaceChanged, setText} from './h3c_dom.mjs?v=59dbfd6fe908';
import {bindSelectableGroup} from './h3c_a11y.mjs?v=86429c164546';
import {attachAccessibleSlider, formatFrameTime, preserveHandleFocus} from './h3c_accessible_handle.mjs?v=ec4a56eec0b8';
import {freeAudioSlot} from './h3c_voices.mjs?v=91f458aa5d19';
import {markCommittedNumberInput} from './h3c_history.mjs?v=b15ea56fe9b4';
import {resolveSnap, isSnapBypass, createPercentTrackAdapter, bindPointerDrag} from './h3c_timeline_interactions.mjs?v=cf039971c218';

const node = (tag, cls, text) => {
  const item = document.createElement(tag);
  if (cls) item.className = cls;
  if (text != null) item.textContent = text;
  return item;
};
const button = (text, action) => {
  const item = node('button', 'h3ct-button', text);
  item.type = 'button'; item.addEventListener('click', action);
  return item;
};
// Wired node audio inputs; uploaded audio lanes allocate from @audio4+ via freeAudioSlot so they never collide.
const CONNECTED_SLOTS = Array.from({length: model.MAX_REF_AUDIOS}, (_, i) => `audio${i + 1}`);
const SNAP_KEY = 'h3c-snap-to-beats';
const MAX_CANVAS = 8192;
const DEFAULT_TRACK_HEAD = 68;
const SVG_NS = 'http://www.w3.org/2000/svg';

export function gainDbToPercent(gainDb) {
  const num = Number.isFinite(Number(gainDb)) ? Number(gainDb) : 0;
  const clamped = Math.max(model.AUDIO_GAIN_MIN_DB, Math.min(model.AUDIO_GAIN_MAX_DB, num));
  return ((model.AUDIO_GAIN_MAX_DB - clamped) / (model.AUDIO_GAIN_MAX_DB - model.AUDIO_GAIN_MIN_DB)) * 100;
}

export function percentToGainDb(pct) {
  const num = Number.isFinite(Number(pct)) ? Number(pct) : gainDbToPercent(0);
  const clamped = Math.max(0, Math.min(100, num));
  return model.AUDIO_GAIN_MAX_DB - (clamped / 100) * (model.AUDIO_GAIN_MAX_DB - model.AUDIO_GAIN_MIN_DB);
}

function updateMixOverlay(clipEl, clipDuration, gainDb, fadeInSec, fadeOutSec) {
  if (!clipEl) return;
  const dur = Number.isFinite(Number(clipDuration)) && Number(clipDuration) > 0 ? Number(clipDuration) : 0;
  const { fade_in_sec: fin, fade_out_sec: fout } = model.clampAudioFades(fadeInSec, fadeOutSec, dur);
  const yPct = gainDbToPercent(gainDb);
  const inPct = dur > 0 ? Math.max(0, Math.min(100, (fin / dur) * 100)) : 0;
  const outPct = dur > 0 ? Math.max(0, Math.min(100, (fout / dur) * 100)) : 0;
  const outX = Math.max(inPct, 100 - outPct);

  const refs = clipEl._mixOverlay;
  if (refs) {
    if (refs.fadeInPoly) {
      refs.fadeInPoly.setAttribute('points', inPct > 0 ? `0,0 ${inPct.toFixed(2)},0 0,100` : '0,0 0,0 0,0');
    }
    if (refs.fadeOutPoly) {
      refs.fadeOutPoly.setAttribute('points', outPct > 0 ? `${outX.toFixed(2)},0 100,0 100,100` : '100,0 100,0 100,0');
    }
    if (refs.gainCurve) {
      const startY = inPct > 0 ? 100 : yPct;
      const endY = outPct > 0 ? 100 : yPct;
      refs.gainCurve.setAttribute(
        'points',
        `0,${startY.toFixed(2)} ${inPct.toFixed(2)},${yPct.toFixed(2)} ${outX.toFixed(2)},${yPct.toFixed(2)} 100,${endY.toFixed(2)}`,
      );
    }
    if (refs.gainBar?.style) {
      refs.gainBar.style.top = `${yPct.toFixed(2)}%`;
    }
    if (refs.fadeInHandle?.style) {
      refs.fadeInHandle.style.left = `calc(${inPct.toFixed(2)}% - ${inPct > 0 ? 12 : 0}px)`;
    }
    if (refs.fadeOutHandle?.style) {
      refs.fadeOutHandle.style.right = `calc(${outPct.toFixed(2)}% - ${outPct > 0 ? 12 : 0}px)`;
    }
  }
}

export function parseTrackHeadOffset(value, fallback = DEFAULT_TRACK_HEAD) {
  if (typeof value === 'number') return Number.isFinite(value) && value >= 0 ? value : fallback;
  const parsed = Number.parseFloat(String(value ?? '').trim());
  return Number.isFinite(parsed) && parsed >= 0 ? parsed : fallback;
}

export function computeLaneTrackWidth({
  lanesWidth = 0,
  laneWidth = 0,
  independent = false,
  trackHeadOffset = DEFAULT_TRACK_HEAD,
} = {}) {
  const total = Number.isFinite(lanesWidth) && lanesWidth > 0 ? lanesWidth : 0;
  const measuredLane = Number.isFinite(laneWidth) && laneWidth > 0 ? laneWidth : 0;
  if (!independent) return measuredLane > 0 ? measuredLane : total;
  const offset = parseTrackHeadOffset(trackHeadOffset, DEFAULT_TRACK_HEAD);
  if (measuredLane > 0 && (total <= 0 || measuredLane < total)) return measuredLane;
  return Math.max(0, total - offset);
}

export function removeAudioClip(editor, slot, audioLanes = editor?.audioLanes ?? null) {
  if (!editor || (editor.readOnly?.length ?? 0) > 0 || editor.promptDraftsReady?.() === false) return false;
  const clips = Array.isArray(editor.state?.audio_clips) ? editor.state.audio_clips : [];
  const clip = clips.find((c) => c.slot === slot);
  if (!clip) return false;
  editor.state.audio_clips = clips.filter((c) => c !== clip);
  if (clip.file) {
    editor.state.disabled_refs = [...new Set([...(editor.state.disabled_refs ?? []), clip.slot])];
  }
  if (editor.state.reference_replacements?.[clip.slot]) {
    delete editor.state.reference_replacements[clip.slot];
    if (!Object.keys(editor.state.reference_replacements).length) delete editor.state.reference_replacements;
  }
  const nextSlot = editor.state.audio_clips[0]?.slot;
  if (audioLanes) audioLanes.selected = nextSlot;
  if (typeof audioLanes?.commitUndoStep === 'function') {
    audioLanes.commitUndoStep();
  } else {
    editor.host?.undoStep?.();
    const result = editor.commit?.();
    if (result && typeof result.then === 'function') {
      result.finally(() => editor.host?.undoStep?.());
    } else {
      editor.host?.undoStep?.();
    }
  }
  if (audioLanes) {
    if (audioLanes.selected) audioLanes.selectAudio(audioLanes.selected);
    else editor.inspectClip?.();
  }
  return true;
}

export class AudioLanes {
  constructor(editor) {
    this.editor = editor;
    this.root = node('div', 'h3ct-audio');
    this.header = node('div', 'h3ct-row h3ct-audio-lane');
    this.header.style.height = 'auto'; this.header.style.minHeight = '40px';
    this.header.setAttribute('aria-label', 'Audio lane');
    this.upload = node('input');
    this.upload.type = 'file'; this.upload.accept = 'audio/*,.wav,.mp3,.flac,.ogg,.m4a,.aac,.opus,.aiff'; this.upload.hidden = true;
    this.upload.addEventListener('change', () => {
      const file = this.upload.files?.[0]; this.upload.value = '';
      if (file) this.addFile(file);
    });
    this.addButton = button('+ Audio', () => this.upload.click());
    this.addButton.title = 'Upload an audio file, or choose a connected source beside this button';
    this.connectedSelect = node('select', 'h3ct-select');
    this.connectedSelect.setAttribute('aria-label', 'Add connected audio to a lane');
    this.connectedSelect.addEventListener('change', () => {
      const ref = editor.host.connected().audios.find(ref => ref.name === this.connectedSelect.value);
      if (ref) this.addConnected(ref);
    });
    this.message = node('span', 'h3ct-hint');
    this.message.setAttribute('role','status');
    // Beats are found on request, kept for the session by audio file, and drawn as ticks under each waveform.
    this.beats = new Map();
    this.beatMessages = new Map();
    this.drawings = [];
    this.beatButton = button('Detect beats', () => this.detectBeats());
    this.beatButton.title = 'Find beats only in the selected audio lane’s file, drawn as ticks under its waveform';
    this.beatMessage = node('span', 'h3ct-hint');
    this.beatMessage.setAttribute('role', 'status');
    this.snapField = node('label', 'h3ct-field', 'Snap to beats');
    this.snapField.title = 'Dragging a clip’s edge lands it on the nearest beat (hold Alt to drag freely). A clip '
      + 'without an exact length still keeps a length on the frame grid.';
    this.snapInput = node('input'); this.snapInput.type = 'checkbox';
    this.snapInput.setAttribute('aria-label', 'Snap clip edges to beats');
    try { this.snapInput.checked = localStorage.getItem(SNAP_KEY) === '1'; } catch { /* storage may be unavailable */ }
    this.snapInput.addEventListener('change', () => {
      try { localStorage.setItem(SNAP_KEY, this.snapInput.checked ? '1' : '0'); } catch { /* storage may be unavailable */ }
    });
    this.snapField.append(this.snapInput);
    this.textUpload = node('input'); this.textUpload.type = 'file'; this.textUpload.accept = '.json,application/json'; this.textUpload.hidden = true;
    this.textUpload.addEventListener('change', () => {
      const file = this.textUpload.files?.[0]; this.textUpload.value = '';
      if (file) this.importText(file);
    });
    this.textButton = button('+ Text', () => this.textUpload.click());
    this.textButton.title = 'Import timed text from Whisper JSON';
    this.textMessage = node('span', 'h3ct-hint'); this.textMessage.setAttribute('role', 'status');
    this.header.append(node('span', 'h3ct-label', 'Audio'), this.addButton, this.connectedSelect, this.upload,
      this.message);
    this.textHeader = node('div', 'h3ct-row');
    this.textSelect = button('Timed text', () => this.selectText());
    this.textSelect.setAttribute('aria-label', 'Edit timed text');
    this.textHeader.append(node('span', 'h3ct-label', 'Text'), this.textSelect, this.textButton, this.textUpload, this.textMessage);
    this.lanes = node('div', 'h3ct-audio-lanes');
    this.textLane = node('div', 'h3ct-audio-lane h3ct-text-lane');
    this.textLane.style.height = 'auto'; this.textLane.style.minHeight = '40px';
    this.textLane.setAttribute('aria-label', 'Text lane');
    this.textLane.append(this.textHeader);
    this.settings = node('details', 'h3ct-audio-settings');
    this.textSettings = node('details', 'h3ct-audio-settings');
    this.textSummary = node('pre', 'h3ct-hint'); this.textSummary.style.whiteSpace = 'pre-wrap';
    this.root.append(this.lanes, this.header, this.textLane, this.textSettings);
    this.root.addEventListener('dragover', event => {
      if (event.dataTransfer?.types.includes('Files')) { event.preventDefault(); event.stopPropagation(); }
    });
    this.root.addEventListener('drop', event => {
      const file = event.dataTransfer?.files?.[0];
      if (file) {
        event.preventDefault(); event.stopPropagation();
        if (this.textLane.contains(event.target) && /\.json$/i.test(file.name)) this.importText(file);
        else this.addFile(file);
      }
    });
  }

  get text() {
    const state=this.editor.state;
    if(!tracks.enabled(state))return state.timed_text;
    if(!state.tracks.some(t=>t.id===this.selectedTextTrack&&t.type==='text'))this.selectedTextTrack=state.tracks.find(t=>t.type==='text')?.id;
    return state.text_lanes?.find(l=>l.track===this.selectedTextTrack)?.attachment;
  }
  set text(value) {
    const state=this.editor.state;
    if(!tracks.enabled(state)){if(value)state.timed_text=value;else delete state.timed_text;return;}
    if(!state.tracks.some(t=>t.id===this.selectedTextTrack&&t.type==='text'))throw Error('The selected text lane no longer exists.');
    state.text_lanes??=[];state.text_lanes=state.text_lanes.filter(l=>l.track!==this.selectedTextTrack);
    if(value)state.text_lanes.push({track:this.selectedTextTrack,attachment:value});
  }
  syncText(value,enabled,slot) {
    const proxy={...this.editor.state,timed_text:value};setTextSync(proxy,enabled,slot);
  }

  get clips() { return this.editor.state.audio_clips ?? []; }

  // Whether clip edges snap: the box is ticked and some clip's beats are found.
  get snapping() { return this.snapInput.checked && this.beatFrames().length > 0; }

  // The file a clip plays from: its connected source, or its upload; null while a replacement has none.
  sourceFile(clip) {
    const reference = this.editor.host.connected().audios.find(ref => ref.name === clip?.slot);
    return reference?.problem || (reference?.replaced && !reference.mediaFile) ? null : reference?.mediaFile ?? clip?.file ?? null;
  }

  sourceUrl(clip) {
    const file = this.sourceFile(clip);
    return file ? this.editor.host.viewUrl(file) : null;
  }

  // Each enabled clip's found beats inside its window, as Timeline frames.
  beatFrames() {
    const frames = [];
    for (const clip of this.clips) {
      const beats = this.beats.get(this.sourceUrl(clip));
      if (!beats || !model.referenceEnabled(this.editor.state, clip.slot)) continue;
      for (const beat of beats) {
        for(const window of resolveWindows(clip,model.audioBoxSpans(this.editor.state)))
          if(beat>=window.source_start && beat<window.source_start+window.duration)frames.push((window.start+beat-window.source_start)*model.FPS);
      }
    }
    return frames;
  }

  async detectBeats() {
    if (this.findingBeats) return;
    const clip = this.clips.find(clip => clip.slot === this.selected) ?? this.clips[0];
    if (!clip) return;
    const url = this.sourceUrl(clip);
    const message = text => {
      this.beatMessages.set(clip.slot, {url, text});
      this.renderBeatControls();
    };
    if (!url) { message(`@${clip.slot} has no audio file to read.`); return; }
    this.findingBeats = true;
    message(`Finding beats for @${clip.slot}…`);
    try {
      const analysis = await loadAudio(url);
      this.beats.set(url, beatTimes(analysis));
      message(`@${clip.slot}: ${analysis.beats.length} beats at about ${Math.round(analysis.tempo)} BPM.`
        + (this.snapInput.checked ? '' : ' Tick Snap to beats to use them.'));
      this.redraw(url);
    } catch (error) { message(`Could not find beats for @${clip.slot}: ${error.message}`); }
    finally { this.findingBeats = false; this.renderBeatControls(); }
  }

  renderBeatControls() {
    const clip = this.clips.find(clip => clip.slot === this.selected) ?? this.clips[0];
    setText(this.beatButton, clip ? `Detect beats · @${clip.slot}` : 'Detect beats');
    this.beatButton.disabled = !!this.findingBeats;
    const found = this.beatMessages.get(clip?.slot);
    setText(this.beatMessage, found?.url === this.sourceUrl(clip) ? found?.text ?? '' : '');
  }

  // Draws the waveforms decoded since the lanes were drawn (those of `url`, or every one), with their beats.
  redraw(url = null) {
    for (const drawing of this.drawings) {
      if (url && drawing.url !== url) continue;
      const analysis = loaded(drawing.url);
      if (!analysis || !drawing.canvas.isConnected) continue;
      drawing.fallback?.remove();
      drawing.fallback = null;
      drawWave(drawing.canvas, analysis, drawing.clip.source_start, drawing.clip.source_start + drawing.clip.duration,
        this.beats.get(drawing.url) ?? []);
    }
  }

  commitUndoStep() {
    this.editor.host.undoStep?.();
    const result = this.editor.commit();
    if (result && typeof result.then === 'function') {
      return result.finally(() => this.editor.host.undoStep?.());
    }
    this.editor.host.undoStep?.();
    return result;
  }

  async setBoxLock(enabled) {
    if(this.boxLockBusy)return false;
    const state=this.editor.state,clip=this.clips.find(c=>c.slot===(this.selected??this.clips[0]?.slot));
    if(!clip || !!clip.box_windows===enabled)return false;
    this.boxLockBusy=true;
    const before=structuredClone(clip), signature=()=>model.serialize(this.editor.state), original=signature();
    let applied=null;
    try {
      if(enabled) {
        const eligibility=lockEligibility(state,clip);
        if(!eligibility.ok){this.message.textContent=eligibility.conflicts.join(' ');return false;}
      } else {
        const boxes=model.audioBoxSpans(state),parts=timelineAudioParts(state),continuous={...clip};delete continuous.box_windows;
        const changed=!equivalentWindows(outputWindows(clip,resolveWindows(clip,boxes),parts),outputWindows(continuous,resolveWindows(continuous,boxes),parts));
        if(changed && !await this.editor.host.confirmAudioUnlock?.())return false;
        if(this.editor.state!==state || signature()!==original){this.message.textContent='The Timeline changed. Review its current audio before unlocking.';return false;}
      }
      if(enabled)clip.box_windows=captureWindows(clip,model.audioBoxSpans(state),sourceOrigin(state,clip));
      else unlockWindows(clip);
      applied=signature();
      await this.commitUndoStep();
      this.message.textContent=enabled?'Audio ranges now follow their clips.':'Continuous audio placement restored.';
      return true;
    } catch(error) {
      if(applied && this.editor.state===state && signature()===applied) {
        for(const key of Object.keys(clip))delete clip[key];Object.assign(clip,before);
        this.editor.host.write?.(model.serialize(state));
      }
      this.message.textContent=error.message;return false;
    } finally {this.boxLockBusy=false;this.settingsKey=null;}
  }

  selectAudio(slot, boxId = null) {
    if (!this.clips.some(clip => clip.slot === slot)) return;
    this.selected = slot; this.auditionBox=boxId; this.settings.open = true;
    this.renderSettings();
    this.editor.inspect({kind: 'audio', slot});
  }

  selectText() {
    if (!this.text) return;
    this.textSettings.open = true;
    this.editor.inspect({kind:'text',track:this.selectedTextTrack});
  }

  async importText(file) {
    const originalState=this.editor.state,targetTrack=this.selectedTextTrack;
    this.textButton.disabled = true; this.textMessage.textContent = 'Reading text…';
    try {
      const bytes = await file.arrayBuffer();
      const digest = await crypto.subtle.digest('SHA-256', bytes);
      const hash = Array.from(new Uint8Array(digest), value => value.toString(16).padStart(2, '0')).join('');
      const value = importWhisper(JSON.parse(new TextDecoder('utf-8', {fatal:true}).decode(bytes)), file.name, hash);
      await this.editor.host.uploadWhisper?.(file, hash);
      if(originalState!==this.editor.state||targetTrack!==this.selectedTextTrack)throw Error('The project or text lane changed; import the file again.');
      this.text = value;
      this.textSettings.open = true; this.textMessage.textContent = '';
      this.commitUndoStep();
      this.selectText();
    } catch (error) { this.textMessage.textContent = error.message; if(this.editor.trackEditor)this.editor.trackEditor.message.textContent=error.message; }
    finally { this.textButton.disabled = false; }
  }

  renderText() {
    const state = this.editor.state, value = this.text;
    this.textSettings.hidden = !value;
    this.textSelect.hidden = !value;
    const signature = JSON.stringify([value, this.clips]);
    const sameState = this.textState === state && this.textValue === value;
    const typing = sameState && this.textSettings.contains(document.activeElement) && document.activeElement.tagName === 'TEXTAREA';
    if ((!sameState || this.textKey !== signature) && !typing) {
      this.textKey = signature; this.textState = state; this.textValue = value;
      this.textSettings.replaceChildren(node('summary', null, 'Timed text · Whisper JSON'), button('Remove text', () => {
        this.text = null; this.textMessage.textContent = ''; this.commitUndoStep(); this.editor.inspectClip();
      }));
      if (value) {
        this.textSettings.append(node('div', 'h3ct-hint', `${value.source_name ?? 'Text'} · SHA-256 ${value.source_sha256 ?? 'missing'}`));
        try {
          validateTimedText(value);
          const row = node('div', 'h3ct-row');
          for (const [key, label] of [['enabled', 'Enable timed text'], ['sync_audio', 'Sync text to audio']]) {
            const field = node('label', 'h3ct-field', label), input = node('input'); input.type = 'checkbox'; input.checked = value[key];
            input.setAttribute('aria-label', label);
            input.addEventListener('change', () => {
              try {
                if (key === 'sync_audio') this.syncText(value,input.checked); else value.enabled = input.checked;
                this.commitUndoStep();
              }catch(error){input.checked=value[key];this.textMessage.textContent=error.message;this.textSummary.textContent=error.message;}
            });
            field.append(input); row.append(field);
          }
          const lane = node('select', 'h3ct-select'); lane.setAttribute('aria-label', 'Text audio lane');
          const slots = [...new Set([...this.clips.map(c => c.slot), ...CONNECTED_SLOTS, value.audio_slot].filter(Boolean))]
            .sort((a, b) => Number(a.replace(/\D/g, '')) - Number(b.replace(/\D/g, '')));
          for (const slot of slots) {
            const clip = this.clips.find(clip => clip.slot === slot);
            const option = node('option', null, `@${slot}${clip ? ` · ${clip.title ?? 'Audio'}` : ' (missing lane)'}`); option.value = slot; lane.append(option);
          }
          lane.value = value.audio_slot;
          lane.addEventListener('change', () => { this.syncText(value,value.sync_audio,lane.value); this.commitUndoStep(); });
          row.append(lane); this.textSettings.append(row);
          const timing = node('div', 'h3ct-row'), clock = textClock(value, this.clips);
          for (const [key, label] of [['start','Text video start (s)'],['source_start','Text source in (s)'],['duration','Text length (s)']]) {
            const field = node('label', 'h3ct-field', label), input = node('input', 'h3ct-number');
            input.type = 'number'; input.min = key === 'duration' ? .001 : 0; input.step = 'any'; input.required = true;
            input.value = clock[key]; input.disabled = value.sync_audio; input.setAttribute('aria-label', label);
            markCommittedNumberInput(input);
            input.addEventListener('change', () => {
              const number = Number(input.value);
              if (!input.value || !Number.isFinite(number) || number < 0 || (key === 'duration' && number === 0)) {
                input.value = value[key];
                markCommittedNumberInput(input);
                return;
              }
              value[key] = number;
              this.commitUndoStep();
              markCommittedNumberInput(input);
            });
            field.append(input); timing.append(field);
          }
          const direction = node('textarea', 'h3ct-text'); direction.rows = 2; direction.value = value.direction;
          direction.setAttribute('aria-label', 'Text direction'); direction.placeholder = 'Describe how these exact words appear: placement, typography, motion…';
          direction.addEventListener('input', () => { value.direction = direction.value; this.editor.typed(); });
          direction.addEventListener('change', () => { value.direction = direction.value; this.editor.commit(false); this.editor.host.undoStep?.(); });
          const treatment = node('label', 'h3ct-field', 'Text visual direction'); treatment.append(direction);
          this.textSettings.append(timing, treatment);
        } catch { /* The removable attachment's precise error is displayed below. */ }
      }
      this.textSettings.append(this.textSummary);
    }
    if (!value) { setText(this.textSummary, ''); return; }
    try {
      validateTimedText(value);
      const clock = textClock(value, this.clips);
      if (!clock.resolved) { setText(this.textSummary, `@${value.audio_slot} lane is missing. Select a lane or turn sync off.`); return; }
      if (!value.enabled) { setText(this.textSummary, 'Timed text is disabled.'); return; }
      const index = this.editor.selected, box = state.boxes[index];
      const start = tracks.startFrame(state,state.boxes[index]?.id) / model.FPS;
      const window = projectTimedText(value, this.clips, start, box?.frames ?? model.totalFrames(state),
        box && !model.isFresh(state, index) ? this.editor.host.context() : 0, model.resolvedAudio(state));
      setText(this.textSummary, (clock.box_windows?'Audio follows clips':`Movie ${clock.start} s · source ${clock.source_start}–${clock.source_start + clock.duration} s`)
        + `\nClip ${index + 1} source ${window.source_windows?.map(w=>`${w.source_start}–${w.source_end}`).join(', ') || `${window.source_start ?? '—'}–${window.source_end ?? '—'}`} s · replay ${window.replay_end_ms} ms`
        + `${window.direction ? `\nDirection: ${window.direction}` : ''}`
        + (window.cues.length ? window.cues.map(cue => `\n${cue.start_ms}–${cue.end_ms} ms${cue.continuing ? ' · continuing' : ''}${cue.replay_only ? ' · replay only' : ''}\n${cue.text}`).join('') : '\nNo active phrases in this clip.'));
    } catch (error) { setText(this.textSummary, error.message); }
  }

  async addFile(file) {
    if (this.busy) return;
    const slot = freeAudioSlot(this.editor.state);
    await this.add(slot, () => this.editor.host.uploadAudio(file), true);
  }

  async addConnected(ref) {
    if (this.busy) return;
    if (!ref.mediaFile) { this.message.textContent = 'For a draggable lane, use Load Audio or upload the source file here.'; return; }
    await this.add(ref.name, async () => ({title: ref.title || ref.file,
      ...await this.editor.host.audioInfo(ref.mediaFile)}), false);
  }

  async add(slot, read, uploaded) {
    const targetTrack=this.pendingTrack,originalState=this.editor.state;
    this.busy = true; this.addButton.disabled = true; this.message.textContent = 'Reading audio…';
    try {
      const source = await read();
      if(originalState!==this.editor.state)throw Error('The project changed while reading audio; add the file again.');
      if(tracks.enabled(this.editor.state)&&!this.editor.state.tracks.some(t=>t.id===targetTrack&&t.type==='audio'))throw Error('Select an audio lane before importing a source.');
      if (!Number.isFinite(source.duration) || source.duration <= 0) throw new Error('This file has no playable audio.');
      if (this.clips.some(clip => clip.slot === slot)) throw new Error(`${slot} is already in use.`);
      const video = model.totalFrames(this.editor.state) / model.FPS;
      this.editor.state.audio_clips ??= [];
      this.clips.push({slot, ...(tracks.enabled(this.editor.state)?{track:targetTrack}:{}), ...(uploaded ? {file: source.file} : {}), title: source.title,
        start: 0, source_start: 0, duration: video ? Math.min(video, source.duration) : source.duration,
        source_duration: source.duration, peaks: source.peaks, layer: 'music', description: ''});
      this.editor.state.disabled_refs = (this.editor.state.disabled_refs ?? []).filter(name => name !== slot);
      this.selected = slot; this.settings.open = true; this.message.textContent = '';
      this.commitUndoStep();
      this.selectAudio(slot);
    } catch (error) { this.message.textContent = error.message; if(this.editor.trackEditor)this.editor.trackEditor.message.textContent=error.message; }
    finally { this.busy = false; this.addButton.disabled = false; }
  }

  laneTrackWidth() {
    const laneHost = this.editor?.laneEl;
    const independent = Boolean(
      laneHost?.classList?.contains?.('h3ct-independent')
      || (this.editor?.state && tracks.enabled(this.editor.state)),
    );
    const lanesWidth = this.lanes.getBoundingClientRect?.().width ?? 0;
    const audioLane = [...(this.lanes.children ?? [])].find(
      child => child.classList?.contains?.('h3ct-audio-lane') && !child.classList?.contains?.('h3ct-row'),
    );
    const laneWidth = audioLane?.getBoundingClientRect?.().width ?? 0;
    let trackHeadOffset = DEFAULT_TRACK_HEAD;
    if (independent) {
      const styleTarget = laneHost ?? this.root;
      let raw = '';
      if (typeof globalThis.getComputedStyle === 'function' && styleTarget) {
        try { raw = globalThis.getComputedStyle(styleTarget)?.getPropertyValue?.('--h3ct-track-head') ?? ''; } catch { /* detached/fake node */ }
      }
      if (!raw) {
        raw = styleTarget?.style?.getPropertyValue?.('--h3ct-track-head')
          || styleTarget?.style?.['--h3ct-track-head']
          || '';
      }
      trackHeadOffset = parseTrackHeadOffset(raw, DEFAULT_TRACK_HEAD);
    }
    return computeLaneTrackWidth({lanesWidth, laneWidth, independent, trackHeadOffset});
  }

  width() {
    return this.laneTrackWidth();
  }

  render(span, laneWidth) {
    this.span = span;
    this.renderLanes(laneWidth);
    const connected = this.editor.host.connected().audios.filter(ref => !ref.refmod && CONNECTED_SLOTS.includes(ref.name)
      && !this.clips.some(clip => clip.slot === ref.name));
    const prompt = node('option', null, 'Add connected audio…');
    prompt.value = '';
    replaceChanged(this.connectedSelect, [prompt, ...connected.map(ref => {
      const option = node('option', null, `@${ref.name} · ${ref.title || ref.name}`);
      option.value = ref.name;
      return option;
    })]);
    this.connectedSelect.value = '';
    this.connectedSelect.hidden = !connected.length;
    this.renderSettings();
  }

  renderLanes(laneWidth = this.width()) {
    this.renderText();
    // Drawn again only when what the lanes show changed: every redraw restyles the whole ComfyUI page.
    const refs = this.editor.host.connected().audios;
    const key = JSON.stringify([this.clips, this.clips.map(clip => {
      const reference = refs.find(ref => ref.name === clip.slot);
      return [reference?.replaced, reference?.title, this.sourceUrl(clip)];
    }), model.audioBoxSpans(this.editor.state), this.span, laneWidth, this.editor.state.disabled_refs,
    globalThis.devicePixelRatio]);
    if (this.lanesState === this.editor.state && this.lanesKey === key) return;
    this.lanesState = this.editor.state; this.lanesKey = key;
    if (this.header.parentNode === this.lanes) this.lanes.after(this.header);
    preserveHandleFocus(this.lanes, () => {
    this.lanes.replaceChildren();
    this.drawings = [];
    if (!this.clips.length) {
      this.lanes.append(this.header);
    }
    const anySolo = this.clips.some(c => c.solo === true);
    const isReadOnly = (this.editor.readOnly?.length ?? 0) > 0 || this.editor.promptDraftsReady?.() === false;
    for (const recording of this.clips) {
      const clip=recording;
      const reference = this.editor.host.connected().audios.find(ref => ref.name === clip.slot);
      const title = reference?.replaced ? reference.title || 'Replacement unavailable' : clip.title || 'Audio';
      const lane = node('div', 'h3ct-audio-lane');
      lane.dataset.audioSlot = clip.slot;
      lane.classList.toggle('is-muted', recording.muted === true);
      lane.classList.toggle('is-solo', recording.solo === true);
      lane.classList.toggle('is-dimmed', anySolo && recording.solo !== true);
      lane.setAttribute('aria-label', `Audio lane @${clip.slot}`);
      const laneControls = node('div', 'h3ct-audio-lane-controls');
      const muteBtn = node('button', 'h3ct-audio-lane-btn h3ct-audio-mute', 'M');
      muteBtn.type = 'button';
      muteBtn.disabled = isReadOnly;
      muteBtn.dataset.audioSlot = clip.slot;
      muteBtn.dataset.handleKey = `audio-mute-${clip.slot}`;
      muteBtn.classList.toggle('is-active', recording.muted === true);
      muteBtn.setAttribute('aria-pressed', String(recording.muted === true));
      muteBtn.setAttribute('aria-label', `Mute @${clip.slot} audio lane`);
      muteBtn.title = recording.muted === true ? `Unmute @${clip.slot}` : `Mute @${clip.slot}`;
      muteBtn.addEventListener('pointerdown', event => event.stopPropagation?.());
      muteBtn.addEventListener('click', event => {
        event.stopPropagation?.();
        this.toggleLaneMute(recording.slot);
      });
      const soloBtn = node('button', 'h3ct-audio-lane-btn h3ct-audio-solo', 'S');
      soloBtn.type = 'button';
      soloBtn.disabled = isReadOnly;
      soloBtn.dataset.audioSlot = clip.slot;
      soloBtn.dataset.handleKey = `audio-solo-${clip.slot}`;
      soloBtn.classList.toggle('is-active', recording.solo === true);
      soloBtn.setAttribute('aria-pressed', String(recording.solo === true));
      soloBtn.setAttribute('aria-label', `Solo @${clip.slot} audio lane`);
      soloBtn.title = recording.solo === true ? `Unsolo @${clip.slot}` : `Solo @${clip.slot}`;
      soloBtn.addEventListener('pointerdown', event => event.stopPropagation?.());
      soloBtn.addEventListener('click', event => {
        event.stopPropagation?.();
        this.toggleLaneSolo(recording.slot);
      });
      laneControls.append(muteBtn, soloBtn);
      const video = node('div', 'h3ct-audio-video');
      video.style.width = `${100 * model.totalFrames(this.editor.state) / this.span}%`;
      lane.append(video, laneControls);
      const spans=model.audioBoxSpans(this.editor.state),windows=resolveWindows(recording,spans);
      if(recording.box_windows)for(const [index,span] of spans.entries()) {
        const window=windows.find(w=>w.box===span.id);
        const gaps=window?[[span.start,window.start],[window.start+window.duration,span.start+span.duration]]:[[span.start,span.start+span.duration]];
        for(const [first,last] of gaps)if(last>first) {
          const gap=button(`Silence · Clip ${index+1}`,()=>this.selectAudio(recording.slot,span.id));gap.className='h3ct-audio-gap';
          gap.style.left=`${100*first*model.FPS/this.span}%`;gap.style.width=`${100*(last-first)*model.FPS/this.span}%`;
          gap.title=`Clip ${index+1} · no assigned audio in this region`;gap.setAttribute('aria-label',`@${recording.slot}, clip ${index+1}: no assigned audio`);lane.append(gap);
        }
      }
      for(const clip of recording.box_windows?windows.map(window=>({...recording,...window})):[recording]) {
      const item = node('div', 'h3ct-audio-clip');
      item.dataset.audioSlot = clip.slot;
      const audioHandleKey = clip.box ? `audio-clip-${clip.slot}-${clip.box}` : `audio-clip-${clip.slot}`;
      item.classList.toggle('box-bound',!!recording.box_windows);
      if(clip.box)item.dataset.box=clip.box;
      const clipStart = Number.isFinite(Number(clip.start)) ? Number(clip.start) : 0;
      const clipDuration = Number.isFinite(Number(clip.duration)) ? Number(clip.duration) : 0;
      const clipSourceStart = Number.isFinite(Number(clip.source_start)) ? Number(clip.source_start) : 0;
      item.style.left = `${100 * clipStart * model.FPS / this.span}%`;
      item.style.width = `${100 * clipDuration * model.FPS / this.span}%`;
      item.classList.toggle('disabled', !model.referenceEnabled(this.editor.state, clip.slot));
      const inFullVideo = clip.in_full_video === true && !!clip.file;
      const selectBtn = node('button', 'h3ct-audio-select');
      selectBtn.type = 'button';
      selectBtn.dataset.audioSlot = clip.slot;
      selectBtn.dataset.handleKey = audioHandleKey;
      if (clip.box) selectBtn.dataset.box = clip.box;
      bindSelectableGroup({
        container: item,
        selectButton: selectBtn,
        label: `Audio clip @${clip.slot}${inFullVideo ? ', in the full video' : ''}`,
        buttonLabel: `Edit @${clip.slot} audio clip${inFullVideo ? ', in the full video' : ''}`,
        selected: this.selected === clip.slot,
      });
      item.append(selectBtn);
      item.title = `${title} · ${clipDuration.toFixed(3)} s · original speed\n`+(recording.box_windows?`Clip ${this.editor.state.boxes.findIndex(b=>b.id===clip.box)+1} · source ${clipSourceStart.toFixed(3)}–${(clipSourceStart+clipDuration).toFixed(3)} s · follows clip`:'Drag to move · edges trim · Shift-drag selects a different source window')
        + (inFullVideo ? '\nIn the full video' : '');
      const url = reference?.replaced ? null : this.sourceUrl(clip);
      let pending = null;
      if (url) {
        // The detailed waveform, decoded in the browser; the coarse saved peaks show until it is ready.
        const canvas = node('canvas');
        canvas.setAttribute('aria-hidden', 'true');
        const scale = globalThis.devicePixelRatio || 1;
        const pixels = (laneWidth || 800) * clip.duration * model.FPS / this.span * scale;
        canvas.width = Math.max(1, Math.min(MAX_CANVAS, Math.round(pixels)));
        canvas.height = Math.round(36 * scale);
        item.append(canvas);
        const drawing = {canvas, clip, url, fallback: null};
        this.drawings.push(drawing);
        if (!loaded(url)) {
          loadAudio(url).then(() => this.redraw(url)).catch(() => { /* the saved peaks stay */ });
          pending = drawing;
        }
      }
      if (!reference?.replaced && (!url || pending)) {
        const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
        svg.setAttribute('viewBox', '0 0 256 36'); svg.setAttribute('preserveAspectRatio', 'none');
        svg.setAttribute('aria-hidden', 'true');
        const peaks = model.audioSourceDuration(clip) === null ? [] : clip.peaks ?? [];
        const max = Math.max(.001, ...peaks);
        for (let i = 0; i < 128; i++) {
          const source = clipSourceStart + (i + .5) / 128 * clipDuration;
          const peak = peaks[Math.min(peaks.length - 1, Math.floor(source / clip.source_duration * peaks.length))] ?? 0;
          const rect = document.createElementNS(svg.namespaceURI, 'rect');
          const height = Math.max(1, 32 * peak / max);
          for (const [key, value] of Object.entries({x: i * 2, y: (36 - height) / 2, width: 1, height})) rect.setAttribute(key, value);
          svg.append(rect);
        }
        item.append(svg);
        if (pending) pending.fallback = svg;
      }
      const gainDb = Number.isFinite(Number(recording.gain_db)) ? Number(recording.gain_db) : 0;
      const fadeInSec = Number.isFinite(Number(recording.fade_in_sec)) && Number(recording.fade_in_sec) > 0 ? Number(recording.fade_in_sec) : 0;
      const fadeOutSec = Number.isFinite(Number(recording.fade_out_sec)) && Number(recording.fade_out_sec) > 0 ? Number(recording.fade_out_sec) : 0;
      const mixSvg = document.createElementNS(SVG_NS, 'svg');
      mixSvg.setAttribute('class', 'h3ct-audio-mix-overlay');
      mixSvg.setAttribute('viewBox', '0 0 100 100');
      mixSvg.setAttribute('preserveAspectRatio', 'none');
      mixSvg.setAttribute('aria-hidden', 'true');
      const fadeInPoly = document.createElementNS(SVG_NS, 'polygon');
      fadeInPoly.setAttribute('class', 'h3ct-audio-fade-mask fade-in');
      const fadeOutPoly = document.createElementNS(SVG_NS, 'polygon');
      fadeOutPoly.setAttribute('class', 'h3ct-audio-fade-mask fade-out');
      const gainCurve = document.createElementNS(SVG_NS, 'polyline');
      gainCurve.setAttribute('class', 'h3ct-audio-gain-curve');
      mixSvg.append(fadeInPoly, fadeOutPoly, gainCurve);
      item.append(mixSvg);
      const gainText = gainDb !== 0 ? ` · ${gainDb > 0 ? '+' : ''}${gainDb.toFixed(1)} dB` : '';
      item.append(node('span', 'h3ct-audio-label', `@${clip.slot} · ${title} · ${clipDuration.toFixed(2)} s${gainText}${reference?.replaced ? ' · Replaced source' : ''}${clip.locked === true && clip.file ? ' · locked' : ''}`));
      const slot = clip.slot;
      const gainBar = node('div', 'h3ct-audio-gain-bar');
      gainBar.dataset.audioSlot = slot;
      gainBar.dataset.mixHandle = 'gain';
      gainBar.title = `Drag vertically or use Arrow keys to adjust @${slot} gain (${gainDb >= 0 ? '+' : ''}${gainDb.toFixed(1)} dB)`;
      gainBar.addEventListener('pointerdown', event => this.dragMix(event, recording, 'gain', item, clipDuration));
      attachAccessibleSlider(gainBar, {
        handleKey: `audio-gain-${slot}`,
        label: `Audio @${slot} gain`,
        orientation: 'vertical',
        hintKind: 'audioGain',
        isDisabled: () => (this.editor.readOnly?.length ?? 0) > 0 || this.editor.promptDraftsReady?.() === false,
        getMin: () => model.AUDIO_GAIN_MIN_DB,
        getMax: () => model.AUDIO_GAIN_MAX_DB,
        getValue: () => {
          const live = this.clips.find(c => c.slot === slot);
          return Number.isFinite(Number(live?.gain_db)) ? Number(live.gain_db) : 0;
        },
        step: 1,
        coarseStep: 6,
        formatValue: (v) => `${v >= 0 ? '+' : ''}${Number(v).toFixed(1)} dB`,
        onStep: (deltaDb) => this.nudgeAudioGain(slot, deltaDb),
      });
      const fadeInHandle = node('div', 'h3ct-audio-fade-handle fade-in');
      fadeInHandle.dataset.audioSlot = slot;
      fadeInHandle.dataset.mixHandle = 'fade-in';
      fadeInHandle.title = `Drag or use Arrow keys to adjust @${slot} fade-in (${fadeInSec.toFixed(2)} s)`;
      fadeInHandle.addEventListener('pointerdown', event => this.dragMix(event, recording, 'fade-in', item, clipDuration));
      attachAccessibleSlider(fadeInHandle, {
        handleKey: `audio-fade-in-${slot}`,
        label: `Audio @${slot} fade in`,
        hintKind: 'audioFade',
        isDisabled: () => (this.editor.readOnly?.length ?? 0) > 0 || this.editor.promptDraftsReady?.() === false,
        getMin: () => 0,
        getMax: () => {
          const live = this.clips.find(c => c.slot === slot);
          if (!live) return 0;
          const dur = Number(live.duration) || 0;
          const fout = Number(live.fade_out_sec) || 0;
          return Math.max(0, Math.round(Math.max(0, dur - fout) * 10));
        },
        getValue: () => {
          const live = this.clips.find(c => c.slot === slot);
          return Math.max(0, Math.round((Number(live?.fade_in_sec) || 0) * 10));
        },
        step: 1,
        coarseStep: 10,
        formatValue: (v) => `Fade in ${(Number(v) / 10).toFixed(1)}s`,
        onStep: (deltaTenths) => this.nudgeAudioFade(slot, 'fade_in_sec', deltaTenths / 10),
      });
      const fadeOutHandle = node('div', 'h3ct-audio-fade-handle fade-out');
      fadeOutHandle.dataset.audioSlot = slot;
      fadeOutHandle.dataset.mixHandle = 'fade-out';
      fadeOutHandle.title = `Drag or use Arrow keys to adjust @${slot} fade-out (${fadeOutSec.toFixed(2)} s)`;
      fadeOutHandle.addEventListener('pointerdown', event => this.dragMix(event, recording, 'fade-out', item, clipDuration));
      attachAccessibleSlider(fadeOutHandle, {
        handleKey: `audio-fade-out-${slot}`,
        label: `Audio @${slot} fade out`,
        hintKind: 'audioFade',
        isDisabled: () => (this.editor.readOnly?.length ?? 0) > 0 || this.editor.promptDraftsReady?.() === false,
        getMin: () => 0,
        getMax: () => {
          const live = this.clips.find(c => c.slot === slot);
          if (!live) return 0;
          const dur = Number(live.duration) || 0;
          const fin = Number(live.fade_in_sec) || 0;
          return Math.max(0, Math.round(Math.max(0, dur - fin) * 10));
        },
        getValue: () => {
          const live = this.clips.find(c => c.slot === slot);
          return Math.max(0, Math.round((Number(live?.fade_out_sec) || 0) * 10));
        },
        step: 1,
        coarseStep: 10,
        formatValue: (v) => `Fade out ${(Number(v) / 10).toFixed(1)}s`,
        onStep: (deltaTenths) => this.nudgeAudioFade(slot, 'fade_out_sec', deltaTenths / 10),
      });
      item._mixOverlay = { svg: mixSvg, fadeInPoly, fadeOutPoly, gainCurve, gainBar, fadeInHandle, fadeOutHandle };
      updateMixOverlay(item, clipDuration, gainDb, fadeInSec, fadeOutSec);
      item.append(gainBar, fadeInHandle, fadeOutHandle);
      for (const edge of recording.box_windows || model.audioSourceDuration(clip) === null ? [] : ['left', 'right']) {
        const slot = clip.slot;
        const handle = node('div', `h3ct-audio-handle ${edge}`);
        handle.dataset.audioEdge = edge;
        handle.title = `Drag or use Arrow keys to trim the ${edge} edge`;
        handle.addEventListener('pointerdown', event => this.drag(event, clip, edge, item));
        attachAccessibleSlider(handle, {
          handleKey: `audio-trim-${edge}-${slot}`,
          label: `Audio @${slot} trim ${edge}`,
          hintKind: 'audio',
          isDisabled: () => (this.editor.readOnly?.length ?? 0) > 0 || this.editor.promptDraftsReady?.() === false,
          getMin: () => {
            const live = this.clips.find(c => c.slot === slot);
            if (!live) return 0;
            if (edge === 'left') {
              const maxBack = Math.min(live.start, live.source_start);
              return Math.max(0, Math.round((live.start - maxBack) * model.FPS));
            }
            return Math.round((live.start + Math.min(1 / model.FPS, live.source_duration)) * model.FPS);
          },
          getMax: () => {
            const live = this.clips.find(c => c.slot === slot);
            if (!live) return 0;
            if (edge === 'left') {
              const minDur = Math.min(1 / model.FPS, live.source_duration);
              return Math.max(0, Math.round((live.start + live.duration - minDur) * model.FPS));
            }
            return Math.round((live.start + Math.max(0, live.source_duration - live.source_start)) * model.FPS);
          },
          getValue: () => {
            const live = this.clips.find(c => c.slot === slot);
            if (!live) return 0;
            return Math.round((edge === 'left' ? live.start : live.start + live.duration) * model.FPS);
          },
          step: 1,
          coarseStep: 10,
          formatValue: (v) => `${edge === 'left' ? 'Start' : 'End'} ${formatFrameTime(v, model.FPS)}`,
          onStep: (deltaFrames) => this.nudgeAudioTrim(slot, edge, deltaFrames),
        });
        item.append(handle);
      }
      item.addEventListener('pointerdown', event => {
        if (event.target?.closest?.('.h3ct-audio-handle')) return;
        this.drag(event, clip, event.shiftKey ? 'source' : 'move', item);
      });
      selectBtn.addEventListener('click', (event) => {
        event.stopPropagation();
        this.selectAudio(clip.slot, clip.box ?? null);
      });
      item.addEventListener('click', (event) => {
        if (event.target?.closest?.('button, .h3ct-audio-handle')) return;
        this.selectAudio(clip.slot, clip.box ?? null);
      });
      selectBtn.addEventListener('keydown', event => {
        if (event.defaultPrevented) return;
        if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); this.selectAudio(clip.slot, clip.box ?? null); return; }
        if ((event.key === 'Delete' || event.key === 'Backspace') && !event.ctrlKey && !event.metaKey && !event.altKey && !event.repeat) {
          event.preventDefault();
          event.stopPropagation();
          if ((this.editor.readOnly?.length ?? 0) > 0 || this.editor.promptDraftsReady?.() === false) return;
          const prevBtns = this.lanes.querySelectorAll?.('.h3ct-audio-select') ?? [];
          const prevIndex = Math.max(0, [...prevBtns].indexOf(selectBtn));
          if (!removeAudioClip(this.editor, clip.slot, this)) return;
          const remaining = [...(this.lanes.querySelectorAll?.('.h3ct-audio-select') ?? [])];
          const nextFocus = remaining[Math.min(prevIndex, remaining.length - 1)] ?? null;
          if (nextFocus) {
            nextFocus.focus?.({ preventScroll: true });
          } else {
            if (this.lanes.tabIndex < 0 && this.lanes.getAttribute?.('tabindex') == null) this.lanes.tabIndex = -1;
            this.lanes.focus?.({ preventScroll: true });
          }
          return;
        }
        if (event.altKey && !event.ctrlKey && !event.metaKey && !recording.box_windows
          && !(this.editor.readOnly?.length) && this.editor.promptDraftsReady?.() !== false
          && ['ArrowLeft', 'ArrowRight'].includes(event.key)) {
          event.preventDefault();
          event.stopPropagation();
          const live = this.clips.find(c => c.slot === recording.slot) ?? clip;
          Object.assign(live, model.editAudioClip(live, 'move', (event.key === 'ArrowLeft' ? -1 : 1) / model.FPS));
          this.commitUndoStep();
        }
      });
      item.addEventListener('keydown', event => {
        if (event.target?.getAttribute?.('role') === 'slider') {
          if (event.key === 'Delete' || event.key === 'Backspace') {
            event.preventDefault();
            event.stopPropagation();
          }
        }
      });
      lane.append(item);
      }
      this.lanes.append(lane);
    }
    });
    this.redraw();
  }

  nudgeAudioTrim(slot, edge, deltaFrames) {
    if (this.editor.readOnly?.length || this.editor.promptDraftsReady?.() === false || !deltaFrames) return;
    const live = this.clips.find(c => c.slot === slot);
    if (!live || live.box_windows || model.audioSourceDuration(live) === null) return;
    const next = model.editAudioClip(live, edge, deltaFrames / model.FPS);
    if (next.start === live.start && next.duration === live.duration && next.source_start === live.source_start) return;
    this.editor.host?.undoStep?.();
    Object.assign(live, next);
    if (!Object.hasOwn(next, 'fade_in_sec')) delete live.fade_in_sec;
    if (!Object.hasOwn(next, 'fade_out_sec')) delete live.fade_out_sec;
    this.editor.commit();
    this.editor.host?.undoStep?.();
  }

  toggleLaneMute(slot) {
    if (this.editor.readOnly?.length || this.editor.promptDraftsReady?.() === false) return;
    const live = this.clips.find(c => c.slot === slot);
    if (!live) return;
    model.setAudioClipMix(live, { muted: live.muted !== true });
    this.commitUndoStep();
  }

  toggleLaneSolo(slot) {
    if (this.editor.readOnly?.length || this.editor.promptDraftsReady?.() === false) return;
    const live = this.clips.find(c => c.slot === slot);
    if (!live) return;
    model.setAudioClipMix(live, { solo: live.solo !== true });
    this.commitUndoStep();
  }

  nudgeAudioGain(slot, deltaDb) {
    if (this.editor.readOnly?.length || this.editor.promptDraftsReady?.() === false || !deltaDb) return;
    const live = this.clips.find(c => c.slot === slot);
    if (!live) return;
    const prev = Number.isFinite(Number(live.gain_db)) ? Number(live.gain_db) : 0;
    const next = Math.max(model.AUDIO_GAIN_MIN_DB, Math.min(model.AUDIO_GAIN_MAX_DB, Number((prev + deltaDb).toFixed(3))));
    if (Math.abs(next - prev) < 1e-6) return;
    model.setAudioClipMix(live, { gain_db: next });
    this.commitUndoStep();
  }

  nudgeAudioFade(slot, field, deltaSec) {
    if (this.editor.readOnly?.length || this.editor.promptDraftsReady?.() === false || !deltaSec) return;
    const live = this.clips.find(c => c.slot === slot);
    if (!live) return;
    const prev = Number.isFinite(Number(live[field])) ? Number(live[field]) : 0;
    const dur = Number.isFinite(Number(live.duration)) ? Number(live.duration) : 0;
    const otherField = field === 'fade_in_sec' ? 'fade_out_sec' : 'fade_in_sec';
    const other = Number.isFinite(Number(live[otherField])) ? Number(live[otherField]) : 0;
    const next = Math.max(0, Math.min(Math.max(0, dur - other), Number((prev + deltaSec).toFixed(4))));
    if (Math.abs(next - prev) < 1e-6) return;
    model.setAudioClipMix(live, { [field]: next });
    this.commitUndoStep();
  }

  _syncInspectorMixInput(slot, key, value) {
    if (this.settingsClip?.slot !== slot || !this.settings) return;
    const inputs = this.settings.querySelectorAll?.(`[data-mix-input="${key}"]`) ?? [];
    for (const input of inputs) {
      input.value = String(Number(Number(value).toFixed(4)));
    }
  }

  dragMix(event, clip, kind, clipEl, clipDuration) {
    if (this.editor?.readOnly?.length || this.editor?.promptDraftsReady?.() === false) return;
    if (event.button !== 0) return;
    event.stopPropagation();
    event.preventDefault();
    const dur = Number.isFinite(Number(clipDuration)) && Number(clipDuration) > 0
      ? Number(clipDuration)
      : (Number(clip.duration) || 0);
    const beforeGain = Number.isFinite(Number(clip.gain_db)) ? Number(clip.gain_db) : 0;
    const beforeFadeIn = Number.isFinite(Number(clip.fade_in_sec)) && Number(clip.fade_in_sec) > 0 ? Number(clip.fade_in_sec) : 0;
    const beforeFadeOut = Number.isFinite(Number(clip.fade_out_sec)) && Number(clip.fade_out_sec) > 0 ? Number(clip.fade_out_sec) : 0;
    let nextGain = beforeGain;
    let nextFadeIn = beforeFadeIn;
    let nextFadeOut = beforeFadeOut;

    const rect = clipEl?.getBoundingClientRect?.() ?? {};
    const clipHeight = Number.isFinite(rect.height) && rect.height > 4 ? rect.height : 36;
    const fallbackWidth = ((this.laneTrackWidth() || 800) * dur * model.FPS) / Math.max(1, Number(this.span) || 1);
    const clipWidth = Number.isFinite(rect.width) && rect.width > 4 ? rect.width : Math.max(20, fallbackWidth);

    const restore = () => {
      updateMixOverlay(clipEl, dur, beforeGain, beforeFadeIn, beforeFadeOut);
      this._syncInspectorMixInput(clip.slot, 'gain_db', beforeGain);
      this._syncInspectorMixInput(clip.slot, 'fade_in_sec', beforeFadeIn);
      this._syncInspectorMixInput(clip.slot, 'fade_out_sec', beforeFadeOut);
    };

    bindPointerDrag({
      target: this.root,
      listenerTarget: this.root,
      event,
      dragThresholdPx: 0,
      onStart: (e) => {
        e?.preventDefault?.();
        this.selectAudio(clip.slot);
      },
      onMove: (_e, { dx, dy }) => {
        if (kind === 'gain') {
          const deltaDb = -(dy / clipHeight) * (model.AUDIO_GAIN_MAX_DB - model.AUDIO_GAIN_MIN_DB);
          const raw = Math.max(model.AUDIO_GAIN_MIN_DB, Math.min(model.AUDIO_GAIN_MAX_DB, beforeGain + deltaDb));
          nextGain = Math.round(raw * 2) / 2;
          updateMixOverlay(clipEl, dur, nextGain, beforeFadeIn, beforeFadeOut);
          this._syncInspectorMixInput(clip.slot, 'gain_db', nextGain);
        } else if (kind === 'fade-in') {
          const deltaSec = (dx / clipWidth) * dur;
          const maxIn = Math.max(0, dur - beforeFadeOut);
          nextFadeIn = Math.max(0, Math.min(maxIn, Number((beforeFadeIn + deltaSec).toFixed(3))));
          updateMixOverlay(clipEl, dur, beforeGain, nextFadeIn, beforeFadeOut);
          this._syncInspectorMixInput(clip.slot, 'fade_in_sec', nextFadeIn);
        } else if (kind === 'fade-out') {
          const deltaSec = (-dx / clipWidth) * dur;
          const maxOut = Math.max(0, dur - beforeFadeIn);
          nextFadeOut = Math.max(0, Math.min(maxOut, Number((beforeFadeOut + deltaSec).toFixed(3))));
          updateMixOverlay(clipEl, dur, beforeGain, beforeFadeIn, nextFadeOut);
          this._syncInspectorMixInput(clip.slot, 'fade_out_sec', nextFadeOut);
        }
      },
      onEnd: (_e, { dragged }) => {
        if (!dragged) return;
        const patch = {};
        let changed = false;
        if (kind === 'gain' && Math.abs(nextGain - beforeGain) > 1e-6) {
          patch.gain_db = nextGain;
          changed = true;
        } else if (kind === 'fade-in' && Math.abs(nextFadeIn - beforeFadeIn) > 1e-6) {
          patch.fade_in_sec = nextFadeIn;
          changed = true;
        } else if (kind === 'fade-out' && Math.abs(nextFadeOut - beforeFadeOut) > 1e-6) {
          patch.fade_out_sec = nextFadeOut;
          changed = true;
        }
        if (changed) {
          model.setAudioClipMix(clip, patch);
          this.commitUndoStep();
        } else {
          restore();
        }
      },
      onCancel: () => {
        restore();
      },
    });
  }

  drag(event, clip, mode, itemEl = null) {
    if (this.editor?.readOnly?.length || this.editor?.promptDraftsReady?.() === false) return;
    if (clip.box_windows || (mode !== 'move' && model.audioSourceDuration(clip) === null)) return;
    if (event.button !== 0 || (event.pointerType === 'touch' && !['left', 'right'].includes(mode)
      && getComputedStyle(this.root).touchAction.includes('pan-x'))) return;
    const threshold = (mode === 'move' || mode === 'source') ? 4 : 0;
    event.stopPropagation();
    if (threshold === 0) event.preventDefault();
    const clipEl = itemEl ?? event.currentTarget?.closest?.('.h3ct-audio-clip') ?? null;
    const before = { ...clip };
    const span = Math.max(1, Number(this.span) || 1);
    const adapter = createPercentTrackAdapter({ span, widthPx: this.laneTrackWidth() || 1 });
    const origLeft = clipEl?.style?.left ?? '';
    const origWidth = clipEl?.style?.width ?? '';
    let preview = null;
    let nextSourceStart = before.source_start ?? 0;
    let mutatedStyle = false;
    const restoreDom = () => {
      if (!clipEl?.style) return;
      clipEl.style.left = origLeft;
      clipEl.style.width = origWidth;
    };
    bindPointerDrag({
      target: this.root,
      listenerTarget: this.root,
      event,
      dragThresholdPx: threshold,
      onStart: (e) => {
        e?.preventDefault?.();
        this.selectAudio(clip.slot);
      },
      onMove: (e, { dx }) => {
        const df = adapter.deltaPxToFrames(dx);
        if (mode === 'source') {
          const deltaSec = df / model.FPS;
          const srcDur = model.audioSourceDuration(before) ?? ((before.source_start ?? 0) + (before.duration ?? 0));
          nextSourceStart = Math.max(0, Math.min((before.source_start ?? 0) + deltaSec, srcDur - before.duration));
          return;
        }
        const startF = Math.round((before.start ?? 0) * model.FPS);
        const endF = Math.round(((before.start ?? 0) + (before.duration ?? 0)) * model.FPS);
        const edge = mode === 'left' ? 'start' : mode === 'right' ? 'end' : 'move';
        const snapped = resolveSnap(this.editor.state, {
          start: mode === 'right' ? startF : startF + df,
          end: mode === 'left' ? endF : endF + df,
          tolerance: adapter.toleranceFrames(8),
          bypass: isSnapBypass(e),
          playhead: this.editor.playheadFrame,
          audioLanes: this,
          edge,
        });
        const appliedDf = mode === 'right' ? snapped.end - endF : snapped.start - startF;
        preview = model.editAudioClip(before, mode, appliedDf / model.FPS);
        if (clipEl?.style) {
          clipEl.style.left = `${(100 * preview.start * model.FPS) / span}%`;
          clipEl.style.width = `${(100 * preview.duration * model.FPS) / span}%`;
          mutatedStyle = true;
        }
      },
      onEnd: (_e, { dragged }) => {
        if (!dragged) return;
        if (mode === 'source') {
          if (Math.abs(nextSourceStart - (before.source_start ?? 0)) > 1e-6) {
            this.editor.host?.undoStep?.();
            clip.source_start = nextSourceStart;
            this.editor.commit();
            this.editor.host?.undoStep?.();
          }
          return;
        }
        const changed = preview && (
          Math.abs(preview.start - before.start) > 1e-6
          || Math.abs(preview.duration - before.duration) > 1e-6
          || Math.abs(preview.source_start - before.source_start) > 1e-6
        );
        if (changed) {
          this.editor.host?.undoStep?.();
          Object.assign(clip, preview);
          this.editor.commit();
          this.editor.host?.undoStep?.();
        } else if (mutatedStyle) {
          restoreDom();
        }
      },
      onCancel: () => {
        if (mutatedStyle) restoreDom();
      },
    });
  }

  recoverSourceDuration(clip, file) {
    if (!file || !this.editor.host.audioInfo || model.audioSourceDuration(clip) !== null) return;
    this.durationReads ??= new WeakMap();
    const key = JSON.stringify(file), state = this.editor.state;
    if (this.durationReads.get(clip) === key) return;
    this.durationReads.set(clip, key);
    void (async () => {
      try {
        const source = await this.editor.host.audioInfo(file);
        if (this.editor.state !== state || !this.clips.includes(clip)
          || JSON.stringify(this.sourceFile(clip)) !== key || model.audioSourceDuration(clip) !== null) return;
        if (!Number.isFinite(source.duration) || source.duration <= 0) return;
        clip.source_duration = source.duration;
        await this.editor.commit();
        if (this.editor.state === state) this.renderSettings();
      } catch { /* Keep the placed window editable without inventing source bounds. */ }
      finally { this.durationReads.delete(clip); }
    })();
  }

  renderSettings() {
    this.renderBeatControls();
    const clip = this.clips.find(clip => clip.slot === this.selected) ?? this.clips[0];
    const reference = this.editor.host.connected().audios.find(ref => ref.name === clip?.slot);
    const file = this.sourceFile(clip);
    const signature = JSON.stringify([this.clips, clip?.slot, this.editor.state.boxes.map(b=>[b.id,b.frames]),this.editor.state.bridges,this.auditionBox,file,reference?.replaced]);
    const typing = this.settingsClip === clip && this.settingsState === this.editor.state
      && this.settings.contains(document.activeElement) && document.activeElement.tagName === 'TEXTAREA';
    if (typing) { this.renderPlayer(file, clip); return; }
    if (this.settingsKey === signature && this.settingsClip === clip) return;
    this.settingsState = this.editor.state;
    this.settingsKey = signature; this.settingsClip = clip;
    this.settings.replaceChildren(node('summary', null, clip?.box_windows?'Audio settings · audio ranges follow clips':'Audio settings · move clips and trim their edges above the clips'));
    this.settings.hidden = !this.clips.length;
    if (!clip) return;
    const sourceDuration = model.audioSourceDuration(clip);
    if (!reference?.replaced) this.recoverSourceDuration(clip, file);
    const row = node('div', 'h3ct-row');
    const choose = node('select', 'h3ct-select'); choose.setAttribute('aria-label', 'Selected audio clip');
    for (const c of this.clips) { const option = node('option', null, `@${c.slot} · ${c.title||c.file?.filename||'Audio'}`); option.value = c.slot; choose.append(option); }
    choose.value = clip.slot;
    choose.addEventListener('change', () => this.selectAudio(choose.value));
    const fit=button('Fit to video', () => {
      if(clip.box_windows || sourceDuration === null)return;
      const duration = model.totalFrames(this.editor.state) / model.FPS;
      if (!duration) { this.message.textContent = 'Add video clips first.'; return; }
      clip.start = 0; clip.duration = Math.min(duration, clip.source_duration - clip.source_start);
      this.commitUndoStep();
    });
    fit.disabled=!!clip.box_windows || sourceDuration === null;fit.title=clip.box_windows?'Unlock audio from clips before fitting the recording.':'';
    if (sourceDuration === null && file && !reference?.replaced && this.editor.host.audioInfo)
      row.append(button('Read source duration', () => this.recoverSourceDuration(clip, file)));
    row.append(choose,fit, button('Remove audio', () => {
      removeAudioClip(this.editor, clip.slot, this);
    }));
    if (clip.file) {
      const field = node('label', 'h3ct-field', 'In the full video'), input = node('input');
      input.type = 'checkbox'; input.checked = clip.in_full_video === true;
      input.setAttribute('aria-label', 'In the full video');
      field.title = 'Play this clip in the full video instead of H3’s audio';
      input.addEventListener('change', () => {
        if (input.checked) clip.in_full_video = true; else delete clip.in_full_video;
        this.commitUndoStep();
      });
      field.append(input); row.append(field);
      const lock = node('label', 'h3ct-field', 'Locked to the sequence clock'), locked = node('input');
      locked.type = 'checkbox'; locked.checked = clip.locked === true;
      locked.setAttribute('aria-label', 'Locked to the sequence clock');
      lock.title = 'Keep this recording at its place in the full video: no bridge may add time across a cut inside '
        + 'it, so its dialogue stays in sync';
      locked.addEventListener('change', () => {
        if (locked.checked) clip.locked = true; else delete clip.locked;
        this.commitUndoStep();
      });
      lock.append(locked); row.append(lock);
    } else row.append(node('span', 'h3ct-hint', 'Upload this audio’s file to play it in the full video.'));
    this.settings.append(row);
    const bound=node('label','h3ct-field','Lock audio to clips'),toggle=node('input');
    toggle.type='checkbox';toggle.checked=!!clip.box_windows;toggle.setAttribute('aria-label','Lock audio to clips');
    const eligibility=clip.box_windows?{ok:true,conflicts:[]}:lockEligibility(this.editor.state,clip);
    toggle.disabled=this.boxLockBusy || !eligibility.ok;
    bound.title=eligibility.conflicts.join(' ') || 'Keep each clip’s current source audio through length, order and insertion edits.';
    toggle.addEventListener('change',async()=>{await this.setBoxLock(toggle.checked);this.renderSettings();});
    bound.append(toggle);this.settings.append(bound);
    if(!eligibility.ok)this.settings.append(node('div','h3ct-hint',eligibility.conflicts.join(' ')));
    const through=node('label','h3ct-field','Plays through bridges'),runs=node('input');
    runs.type='checkbox';runs.checked=clip.through_bridges===true;runs.setAttribute('aria-label','Plays through bridges');
    through.title='Keep this recording running while an inserted bridge plays, instead of stopping it for the bridge. '
      + 'Each clip after the bridge then hears the recording later by the bridge’s length, so it is marked outdated '
      + 'until it is generated again in step with it.';
    runs.addEventListener('change',()=>{
      if(runs.checked)clip.through_bridges=true;else delete clip.through_bridges;
      this.commitUndoStep();
    });
    through.append(runs);this.settings.append(through);
    // Playing through bridges reads on past the end of the clip's selection, by as long as the bridges inside it.
    const reads=clip.through_bridges===true?Math.max(0,...resolveWindows(clip,model.audioBoxSpans(this.editor.state)).map(w=>w.source_start+w.duration)):0;
    if(sourceDuration!==null && reads>sourceDuration+1e-6)this.settings.append(node('div','h3ct-hint',
      `Played through its bridges, this recording ends ${(reads-sourceDuration).toFixed(2)} s before its last clip does; the rest is silent.`));
    const beats = node('div', 'h3ct-row');
    beats.append(this.beatButton, this.snapField, this.beatMessage);
    this.settings.append(beats);
    const timing = node('div', 'h3ct-row');
    for (const [key, label] of [['start', 'Video start (s)'], ['source_start', 'Source in (s)'], ['duration', 'Length (s)']]) {
      const field = node('label', 'h3ct-field', label);
      const input = node('input', 'h3ct-number'); input.type = 'number'; input.min = key === 'duration' ? .001 : 0; input.step = '0.001';
      const numVal = Number.isFinite(Number(clip[key])) ? Number(clip[key]) : 0;
      input.value = String(Number(numVal.toFixed(6))); input.setAttribute('aria-label', label);
      input.disabled=!!clip.box_windows || (key !== 'start' && sourceDuration === null);
      markCommittedNumberInput(input);
      input.addEventListener('change', () => {
        if(clip.box_windows || (key !== 'start' && sourceDuration === null))return;
        const value = Number(input.value);
        if (!Number.isFinite(value) || value < 0 || (key === 'duration' && value === 0)) {
          input.value = String(clip[key]);
          markCommittedNumberInput(input);
          return;
        }
        if (key === 'source_start') { clip.source_start = Math.min(value, Math.max(0, clip.source_duration - clip.duration)); }
        else if (key === 'duration') {
          clip.duration = Math.min(value, clip.source_duration - clip.source_start);
          if ((Number(clip.fade_in_sec) || 0) + (Number(clip.fade_out_sec) || 0) > clip.duration + 1e-9) {
            model.setAudioClipMix(clip, { fade_in_sec: clip.fade_in_sec ?? 0, fade_out_sec: clip.fade_out_sec ?? 0 });
          }
        }
        else clip.start = value;
        input.value = String(Number(Number(clip[key]).toFixed(6)));
        this.commitUndoStep();
        markCommittedNumberInput(input);
      });
      field.append(input); timing.append(field);
    }
    const layer = node('select', 'h3ct-select'); layer.setAttribute('aria-label', 'Audio description layer');
    for (const [value, label] of [['music', 'Music'], ['soundscape', 'Overall soundscape'], ['shot', 'Shot audio / voice']]) {
      const option = node('option', null, label); option.value = value; layer.append(option);
    }
    layer.value = clip.layer ?? 'music'; layer.addEventListener('change', () => { clip.layer = layer.value; this.commitUndoStep(); });
    timing.append(layer); this.settings.append(timing);
    const mixRow = node('div', 'h3ct-row h3ct-audio-mix-row');
    const isReadOnly = (this.editor.readOnly?.length ?? 0) > 0 || this.editor.promptDraftsReady?.() === false;
    const clipDur = Number.isFinite(Number(clip.duration)) && Number(clip.duration) > 0 ? Number(clip.duration) : 0;
    const mixSpecs = [
      ['gain_db', 'Gain (dB)', model.AUDIO_GAIN_MIN_DB, model.AUDIO_GAIN_MAX_DB, '0.5', Number.isFinite(Number(clip.gain_db)) ? Number(clip.gain_db) : 0],
      ['fade_in_sec', 'Fade in (s)', 0, Math.max(0, clipDur - (Number(clip.fade_out_sec) || 0)), '0.05', Number.isFinite(Number(clip.fade_in_sec)) && Number(clip.fade_in_sec) > 0 ? Number(clip.fade_in_sec) : 0],
      ['fade_out_sec', 'Fade out (s)', 0, Math.max(0, clipDur - (Number(clip.fade_in_sec) || 0)), '0.05', Number.isFinite(Number(clip.fade_out_sec)) && Number(clip.fade_out_sec) > 0 ? Number(clip.fade_out_sec) : 0],
    ];
    for (const [key, label, min, max, step, currentVal] of mixSpecs) {
      const field = node('label', 'h3ct-field', label);
      const input = node('input', 'h3ct-number');
      input.type = 'number';
      input.min = String(min);
      input.max = String(Number(max.toFixed(4)));
      input.step = step;
      input.value = String(Number(currentVal.toFixed(4)));
      input.dataset.mixInput = key;
      input.setAttribute('aria-label', label);
      input.disabled = isReadOnly;
      markCommittedNumberInput(input);
      input.addEventListener('change', () => {
        if (isReadOnly) return;
        const raw = Number(input.value);
        if (!Number.isFinite(raw)) {
          input.value = String(Number((Number(clip[key]) || 0).toFixed(4)));
          markCommittedNumberInput(input);
          return;
        }
        model.setAudioClipMix(clip, { [key]: raw });
        const applied = Number.isFinite(Number(clip[key])) ? Number(clip[key]) : 0;
        input.value = String(Number(applied.toFixed(4)));
        this.commitUndoStep();
        markCommittedNumberInput(input);
      });
      field.append(input);
      mixRow.append(field);
    }
    const muteField = node('label', 'h3ct-field', 'Mute');
    const muteInput = node('input');
    muteInput.type = 'checkbox';
    muteInput.checked = clip.muted === true;
    muteInput.disabled = isReadOnly;
    muteInput.setAttribute('aria-label', 'Mute clip');
    muteInput.addEventListener('change', () => {
      if (isReadOnly) return;
      model.setAudioClipMix(clip, { muted: muteInput.checked });
      this.commitUndoStep();
    });
    muteField.append(muteInput);
    const soloField = node('label', 'h3ct-field', 'Solo');
    const soloInput = node('input');
    soloInput.type = 'checkbox';
    soloInput.checked = clip.solo === true;
    soloInput.disabled = isReadOnly;
    soloInput.setAttribute('aria-label', 'Solo clip');
    soloInput.addEventListener('change', () => {
      if (isReadOnly) return;
      model.setAudioClipMix(clip, { solo: soloInput.checked });
      this.commitUndoStep();
    });
    soloField.append(soloInput);
    mixRow.append(muteField, soloField);
    this.settings.append(mixRow);
    const description = node('textarea', 'h3ct-text'); description.rows = 2;
    description.setAttribute('aria-label', `Audio description for @${clip.slot}`);
    description.placeholder = `Describe @${clip.slot} for H3 Story: instruments, mood, rhythm, ambience or voice. Story Text descriptions can override this.`;
    description.value = clip.description ?? '';
    description.addEventListener('input', () => { clip.description = description.value; this.editor.typed(); });
    this.settings.append(description);
    this.renderPlayer(file, clip);
    const video = model.totalFrames(this.editor.state) / model.FPS;
    this.settings.append(node('div', 'h3ct-hint', (reference?.replaced ? 'Replaced source · current clip timing preserved. ' : (sourceDuration === null ? 'Source duration unavailable; source trimming is disabled until the audio file can be read. ' : `${sourceDuration.toFixed(3)} s source · original playback speed. `))
      + (clip.box_windows?'Audio ranges follow their clips. Unlock before moving or trimming this recording. ':'Shift-drag the clip to change its source window. ')
      + (clip.start > 0 || clip.start + clip.duration < video ? 'Uncovered time uses silence in this reference.' : '')));
  }

  renderPlayer(file, clip) {
    let player = this.settings.querySelector('audio');
    if (!file) { player?.pause(); player?.remove(); return; }
    if (!player) {
      player = node('audio'); player.controls = true; player.preload = 'none';
      player.addEventListener('play', () => {
        const window=player.audioWindow;
        if(!window){player.pause();return;}
        if (player.currentTime < window.source_start || player.currentTime >= window.source_start + window.duration) player.currentTime = window.source_start;
      });
      player.addEventListener('timeupdate', () => { const window=player.audioWindow;if(!window || player.currentTime >= window.source_start + window.duration)player.pause(); });
      this.settings.append(player);
    }
    const key = JSON.stringify(file);
    const windows=resolveWindows(clip,model.audioBoxSpans(this.editor.state)),id=this.auditionBox??this.editor.state.boxes[this.editor.selected]?.id;
    const window=clip.box_windows?(id?windows.find(w=>w.box===id):windows[0]):clip;
    if(JSON.stringify(player.audioWindow)!==JSON.stringify(window))player.pause();
    player.audioWindow=window;player.hidden=!window;
    if (player.dataset.source !== key) {
      player.pause(); player.src = this.editor.host.viewUrl(file); player.dataset.source = key;
    }
  }
}
