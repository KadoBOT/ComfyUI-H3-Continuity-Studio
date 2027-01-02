import * as tracks from './h3c_tracks.mjs?v=9ff01949afc2';
import * as model from './h3c_timeline_model.mjs?v=8d5e03757ae6';
import { MAX_SUBTITLE_BYTES, importSubtitles, isSubtitleFile, validateTimedText, setTextSync, textClock, projectTimedText } from './h3c_timed_text.mjs?v=63f656db8fab';
import { TranscriptPanel } from './h3c_transcript_panel.mjs?v=df2ed15be69b';
import { loadAudio, loaded, beatTimes, drawWave } from './h3c_waveform.mjs?v=162256e10b5b';
import {captureWindows,resolveWindows,unlockWindows,lockEligibility,sourceOrigin,outputWindows,equivalentWindows,timelineAudioParts} from './h3c_audio_windows.mjs?v=4a4a6c17f938';
import {replaceChanged, setText} from './h3c_dom.mjs?v=59dbfd6fe908';
import {bindSelectableGroup} from './h3c_a11y.mjs?v=07682f0adb7b';
import {attachAccessibleSlider, formatFrameTime, preserveHandleFocus} from './h3c_accessible_handle.mjs?v=623d7a13445c';
import {freeAudioSlot} from './h3c_voices.mjs?v=a4ffce050f88';
import {BeatEditControls} from './h3c_beat_edit.mjs?v=e03eaf396093';
import {markCommittedNumberInput} from './h3c_history.mjs?v=357d9cc23bca';
import {resolveSnap, isSnapBypass, createPercentTrackAdapter, bindPointerDrag} from './h3c_timeline_interactions.mjs?v=6be30b690d43';
import {createAsyncLock, runAsyncAction} from './h3c_async.mjs?v=0bfe6bac6bbe';
import {formatUserError} from './h3c_copy.mjs?v=57ebc74834cd';
import {hasMediaPoolDrag, parseMediaPoolDrag, insertMediaPoolAsset} from './h3c_media_pool.mjs?v=1ac978ec32fb';
import {
  gainDbToPercent,
  percentToGainDb,
  applyAudioLaneMixClasses,
  createAudioLaneControls,
  attachAudioMixOverlay,
  startAudioMixDrag,
  syncAudioMixInspectorInput,
  toggleAudioClipMute,
  toggleAudioClipSolo,
  toggleAudioTrackLock,
  nudgeAudioClipGain,
  nudgeAudioClipFade,
  addAudioClipKeyframeAtPlayhead,
  clearAudioClipKeyframes,
  commitAudioMixEdit,
  highlightAudioKeyframeNode,
  resolveAudioKeyframeLocalSec,
} from './h3c_audio_mix_overlay.mjs?v=0d01e80ddddb';

export {gainDbToPercent, percentToGainDb};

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

export function setAudioClipSourceStart(clip, rawSourceStart) {
  if (!clip || typeof clip !== 'object') return false;
  const oldSourceStart = Number.isFinite(Number(clip.source_start)) ? Number(clip.source_start) : 0;
  const duration = Number.isFinite(Number(clip.duration)) && Number(clip.duration) > 0 ? Number(clip.duration) : 0;
  const srcDur = model.audioSourceDuration(clip);
  const maxSourceStart = srcDur !== null ? Math.max(0, srcDur - duration) : Math.max(0, Number(rawSourceStart) || 0);
  const clamped = Math.max(0, Math.min(Number(rawSourceStart) || 0, maxSourceStart));
  clip.source_start = clamped;
  const delta = oldSourceStart - clip.source_start;
  if (Math.abs(delta) > 1e-9 && Array.isArray(clip.volume_keyframes) && clip.volume_keyframes.length > 0) {
    const kept = [];
    for (const kf of clip.volume_keyframes) {
      if (!kf || typeof kf !== 'object') continue;
      const t = Number(kf.t_sec) + delta;
      const db = Number(kf.gain_db);
      if (!Number.isFinite(t) || !Number.isFinite(db)) continue;
      if (t < -1e-6 || t > duration + 1e-6) continue;
      const clampedT = Math.max(0, Math.min(duration, t));
      const roundedT = Number(clampedT.toFixed(4));
      kept.push({
        t_sec: Math.max(0, Math.min(duration, roundedT)),
        gain_db: Number(Math.max(model.AUDIO_GAIN_MIN_DB, Math.min(model.AUDIO_GAIN_MAX_DB, db)).toFixed(3)),
      });
    }
    kept.sort((a, b) => a.t_sec - b.t_sec);
    model.setAudioClipMix(clip, { volume_keyframes: kept });
  }
  return Math.abs(delta) > 1e-9;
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
  if (tracks.isAudioClipOnLockedTrack(editor.state, clip)) {
    editor.host?.showToast?.(tracks.trackLockedMessage(editor.state, clip.track));
    return false;
  }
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
    this._textImportLock = createAsyncLock();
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
    this.relinkUpload = node('input');
    this.relinkUpload.type = 'file'; this.relinkUpload.accept = 'audio/*,.wav,.mp3,.flac,.ogg,.m4a,.aac,.opus,.aiff'; this.relinkUpload.hidden = true;
    this._pendingRelinkSlot = null;
    this.relinkUpload.addEventListener('change', () => {
      const slot = this._pendingRelinkSlot;
      this._pendingRelinkSlot = null;
      const file = this.relinkUpload.files?.[0];
      this.relinkUpload.value = '';
      if (slot && file) this.relinkAudioClip(slot, file);
    });
    this.failedAudioUrls = new Set();
    this._pendingAudioLoads = new Set();
    this._missingRenderScheduled = false;
    this.relinkedFiles = new Map();
    this.relinkingSlot = null;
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
    this.textUpload = node('input'); this.textUpload.type = 'file'; this.textUpload.accept = '.json,.srt,.vtt,application/json,text/vtt,application/x-subrip,text/plain'; this.textUpload.hidden = true;
    this.textUpload.addEventListener('change', () => {
      const file = this.textUpload.files?.[0]; this.textUpload.value = '';
      if (file) this.importText(file);
    });
    this.textButton = button('+ Text', () => { if (!this._textImportLock.busy) this.textUpload.click(); });
    this.textButton.title = 'Import timed text from SRT, WebVTT, or Whisper JSON';
    this.textMessage = node('span', 'h3ct-hint'); this.textMessage.setAttribute('role', 'status');
    this.audioImportFieldset = node('fieldset', 'h3ct-audio-fieldset h3ct-audio-actions');
    this.audioImportFieldset.disabled = this._isReadOnlyForRender();
    this.audioImportFieldset.append(this.addButton, this.connectedSelect, this.upload, this.relinkUpload);
    this.header.append(node('span', 'h3ct-label', 'Audio'), this.audioImportFieldset, this.message);
    this.textHeader = node('div', 'h3ct-row');
    this.textSelect = button('Timed text', () => this.selectText());
    this.textSelect.setAttribute('aria-label', 'Edit timed text');
    this.textImportFieldset = node('fieldset', 'h3ct-audio-fieldset h3ct-audio-actions');
    this.textImportFieldset.disabled = this._isReadOnlyForRender();
    this.textImportFieldset.append(this.textButton, this.textUpload);
    this.textHeader.append(node('span', 'h3ct-label', 'Text'), this.textSelect, this.textImportFieldset, this.textMessage);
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
      if (this.isReadOnly()) return;
      if (hasMediaPoolDrag(event.dataTransfer) || event.dataTransfer?.types.includes('Files')) {
        event.preventDefault();
        event.stopPropagation();
        if (event.dataTransfer) event.dataTransfer.dropEffect = 'copy';
      }
    });
    this.root.addEventListener('drop', event => {
      if (this.isReadOnly()) return;
      const poolAsset = parseMediaPoolDrag(event.dataTransfer);
      if (poolAsset && poolAsset.kind === 'audio') {
        event.preventDefault();
        event.stopPropagation();
        const res = insertMediaPoolAsset(poolAsset, {
          editor: this.editor,
          state: this.editor.state,
          host: this.editor.host,
          playheadFrame: this.editor.playheadFrame,
        });
        if (!res.ok && res.error) this.editor.host?.showToast?.(res.error);
        return;
      }
      const file = event.dataTransfer?.files?.[0];
      if (file) {
        event.preventDefault(); event.stopPropagation();
        if (this.textLane.contains(event.target) && isSubtitleFile(file)) this.importText(file);
        else this.addFile(file);
      }
    });
  }

  isReadOnly() {
    return (this.editor?.readOnly?.length ?? 0) > 0 || this.editor?.promptDraftsReady?.() === false;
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

  // Detected beat frames when snapping is enabled, or an empty list without scanning beats when unchecked.
  snapBeatFrames() { return this.snapInput.checked ? this.beatFrames() : []; }

  // The file a clip plays from: its connected source, or its upload; null while a replacement has none.
  sourceFile(clip) {
    const reference = this.editor.host.connected().audios.find(ref => ref.name === clip?.slot);
    return reference?.problem || (reference?.replaced && !reference.mediaFile) ? null : reference?.mediaFile ?? clip?.file ?? null;
  }

  sourceUrl(clip) {
    const file = this.sourceFile(clip);
    return file ? this.editor.host.viewUrl(file) : null;
  }

  isClipMissing(clip) {
    if (!clip?.file) return false;
    if (!model.referenceEnabled(this.editor.state, clip.slot)) return false;
    const reference = this.editor.host.connected().audios.find(ref => ref.name === clip.slot);
    if (reference?.replaced) return false;
    const statusEntry = (this.editor?.status?.audio_clips ?? []).find(item => item?.slot === clip.slot);
    if (statusEntry && statusEntry.status !== 'missing') {
      this.relinkedFiles.delete(clip.slot);
    }
    if (statusEntry?.status === 'missing') {
      const relinked = this.relinkedFiles.get(clip.slot);
      const currentFileKey = JSON.stringify(clip.file);
      const backendReportsCurrentFile = typeof statusEntry.filename === 'string'
        && statusEntry.filename.length > 0
        && statusEntry.filename === clip.file?.filename;
      if (!relinked || relinked !== currentFileKey || backendReportsCurrentFile) {
        return true;
      }
    }
    const url = this.sourceUrl(clip);
    return Boolean(url && this.failedAudioUrls.has(url));
  }

  _scheduleMissingAudioRender() {
    if (this._missingRenderScheduled) return;
    this._missingRenderScheduled = true;
    queueMicrotask(() => {
      this._missingRenderScheduled = false;
      this.lanesKey = null;
      this.settingsKey = null;
      this.renderLanes();
      this.renderSettings();
    });
  }

  // Each enabled clip's found beats inside its window, as Timeline frames.
  beatFrames() {
    const frames = [];
    let spans = null;
    for (const clip of this.clips) {
      const beats = this.beats.get(this.sourceUrl(clip));
      if (!beats?.length || !model.referenceEnabled(this.editor.state, clip.slot)) continue;
      spans ??= model.audioBoxSpans(this.editor.state);
      const windows = resolveWindows(clip, spans);
      if (!windows.length) continue;
      for (const beat of beats) {
        for (const window of windows) {
          if (beat >= window.source_start && beat < window.source_start + window.duration) {
            frames.push((window.start + beat - window.source_start) * model.FPS);
          }
        }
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
    (this.beatEdit ??= new BeatEditControls(this)).render(clip);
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
    if(this.boxLockBusy || this.isReadOnly())return false;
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

  selectAudio(slot, boxId = null, { reveal = false } = {}) {
    if (!this.clips.some(clip => clip.slot === slot)) return;
    this.selected = slot; this.auditionBox=boxId; this.settings.open = true;
    this.renderSettings();
    this.editor.inspect({kind: 'audio', slot, ...(reveal ? {reveal: true} : {})});
  }

  selectText({ reveal = false } = {}) {
    if (!this.text) return;
    this.textSettings.open = true;
    this.editor.inspect({kind:'text',track:this.selectedTextTrack, ...(reveal ? {reveal: true} : {})});
  }

  async importText(file) {
    if (this.isReadOnly()) return;
    return runAsyncAction({button: this.textButton, busyLabel: 'Reading…', lock: this._textImportLock}, async () => {
      const originalState=this.editor.state,targetTrack=this.selectedTextTrack;
      this.textMessage.textContent = 'Reading text…';
      try {
        if (typeof file?.size === 'number' && file.size > MAX_SUBTITLE_BYTES) {
          throw new Error(`H3 Subtitles: subtitle file exceeds maximum size of ${MAX_SUBTITLE_BYTES / (1024 * 1024)} MiB.`);
        }
        const bytes = await file.arrayBuffer();
        if (bytes.byteLength > MAX_SUBTITLE_BYTES) {
          throw new Error(`H3 Subtitles: subtitle file exceeds maximum size of ${MAX_SUBTITLE_BYTES / (1024 * 1024)} MiB.`);
        }
        const digest = await crypto.subtle.digest('SHA-256', bytes);
        const hash = Array.from(new Uint8Array(digest), value => value.toString(16).padStart(2, '0')).join('');
        const value = importSubtitles(new TextDecoder('utf-8', {fatal:true}).decode(bytes), file.name, hash);
        await this.editor.host.uploadWhisper?.(file, hash);
        if(originalState!==this.editor.state||targetTrack!==this.selectedTextTrack)throw Error('The project or text lane changed; import the file again.');
        this.text = value;
        this.textSettings.open = true; this.textMessage.textContent = '';
        this.commitUndoStep();
        this.selectText();
      } catch (error) {
        const message = formatUserError(error, 'Could not import timed text. Try again.');
        this.textMessage.textContent = message;
        if(this.editor.trackEditor)this.editor.trackEditor.message.textContent=message;
      }
    });
  }

  renderText() {
    const state = this.editor.state, value = this.text, isReadOnly = this._isReadOnlyForRender();
    this.textImportFieldset.disabled = isReadOnly;
    if (this.textEditFieldset) this.textEditFieldset.disabled = isReadOnly;
    if (!this.transcriptPanel) {
      this.transcriptPanel = new TranscriptPanel(this.editor, {getClips: () => this.clips});
      this.textSummary = this.transcriptPanel.root;
    }
    this.textSettings.hidden = !value;
    this.textSelect.hidden = !value;
    const signature = JSON.stringify([value, this.clips, isReadOnly]);
    const sameState = this.textState === state && this.textValue === value;
    const activeEl = document.activeElement;
    const typing = sameState && this.textSettings.contains(activeEl)
      && (activeEl.tagName === 'TEXTAREA' || this.transcriptPanel.root.contains(activeEl));
    if ((!sameState || this.textKey !== signature) && !typing) {
      this.textKey = signature; this.textState = state; this.textValue = value;
      const editFields = node('fieldset', 'h3ct-audio-fieldset');
      editFields.disabled = isReadOnly;
      this.textEditFieldset = editFields;
      editFields.append(button('Remove text', () => {
        if (this.isReadOnly()) return;
        this.text = null; this.textMessage.textContent = ''; this.commitUndoStep(); this.editor.inspectClip();
      }));
      if (value) {
        editFields.append(node('div', 'h3ct-hint', `${value.source_name ?? 'Text'} · SHA-256 ${value.source_sha256 ?? 'missing'}`));
        try {
          validateTimedText(value);
          const row = node('div', 'h3ct-row');
          for (const [key, label] of [['enabled', 'Enable timed text'], ['sync_audio', 'Sync text to audio']]) {
            const field = node('label', 'h3ct-field', label), input = node('input'); input.type = 'checkbox'; input.checked = value[key];
            input.setAttribute('aria-label', label);
            input.addEventListener('change', () => {
              if (this.isReadOnly()) return;
              try {
                if (key === 'sync_audio') this.syncText(value,input.checked); else value.enabled = input.checked;
                this.commitUndoStep();
              }catch(error){input.checked=value[key];this.textMessage.textContent=error.message;this.transcriptPanel.showError(error.message);}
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
          lane.addEventListener('change', () => { if (this.isReadOnly()) return; this.syncText(value,value.sync_audio,lane.value); this.commitUndoStep(); });
          row.append(lane); editFields.append(row);
          const timing = node('div', 'h3ct-row'), clock = textClock(value, this.clips);
          for (const [key, label] of [['start','Text video start (s)'],['source_start','Text source in (s)'],['duration','Text length (s)']]) {
            const field = node('label', 'h3ct-field', label), input = node('input', 'h3ct-number');
            input.type = 'number'; input.min = key === 'duration' ? .001 : 0; input.step = 'any'; input.required = true;
            input.value = clock[key]; input.disabled = value.sync_audio; input.setAttribute('aria-label', label);
            markCommittedNumberInput(input);
            input.addEventListener('change', () => {
              if (this.isReadOnly()) return;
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
          direction.addEventListener('input', () => { if (this.isReadOnly()) return; value.direction = direction.value; this.editor.typed(); });
          direction.addEventListener('change', () => { if (this.isReadOnly()) return; value.direction = direction.value; this.editor.commit(false); this.editor.host.undoStep?.(); });
          const treatment = node('label', 'h3ct-field', 'Text visual direction'); treatment.append(direction);
          editFields.append(timing, treatment);
        } catch { /* The removable attachment's precise error is displayed below. */ }
      }
      this.textSettings.replaceChildren(node('summary', null, 'Timed text · SRT / WebVTT / Whisper JSON'), editFields, this.textSummary);
    }
    this.transcriptPanel.render(value, this.clips);
  }

  async addFile(file) {
    if (this.busy || this.isReadOnly()) return;
    const slot = freeAudioSlot(this.editor.state);
    await this.add(slot, () => this.editor.host.uploadAudio(file), true);
  }

  chooseRelinkAudio(slot) {
    if (this.busy || this.isReadOnly()) return false;
    const clip = this.clips.find(c => c.slot === slot);
    if (!clip || !clip.file) return false;
    if (tracks.isAudioClipOnLockedTrack(this.editor.state, clip)) {
      this.editor.host?.showToast?.(tracks.trackLockedMessage(this.editor.state, clip.track));
      return false;
    }
    if (typeof this.editor.host?.uploadAudio !== 'function') return false;
    this._pendingRelinkSlot = slot;
    this.relinkUpload.click();
    return true;
  }

  async relinkAudioClip(slot, file) {
    if (!file || this.busy || this.isReadOnly()) return false;
    const clip = this.clips.find(c => c.slot === slot);
    if (!clip || !clip.file) return false;
    if (tracks.isAudioClipOnLockedTrack(this.editor.state, clip)) {
      this.editor.host?.showToast?.(tracks.trackLockedMessage(this.editor.state, clip.track));
      return false;
    }
    if (typeof this.editor.host?.uploadAudio !== 'function') return false;
    const originalState = this.editor.state;
    const originalClip = clip;
    const oldUrl = this.sourceUrl(clip);
    this.busy = true;
    this.relinkingSlot = slot;
    this.addButton.disabled = true;
    this.message.textContent = `Relinking @${slot}…`;
    this.lanesKey = null;
    this.settingsKey = null;
    try {
      this.renderLanes();
      this.renderSettings();
      if (this.editor?.expandedTimeline?.active) this.editor.expandedTimeline.render?.();
      const source = await this.editor.host.uploadAudio(file);
      if (this.editor.state !== originalState) {
        const message = 'The project changed while relinking audio; try again.';
        this.message.textContent = message;
        this.editor.host?.showToast?.(message);
        return false;
      }
      const liveClip = this.clips.find(c => c === originalClip && c.slot === slot);
      if (!liveClip || !liveClip.file) {
        const message = 'The audio clip was removed while relinking.';
        this.message.textContent = message;
        this.editor.host?.showToast?.(message);
        return false;
      }
      if (this.isReadOnly()) return false;
      if (tracks.isAudioClipOnLockedTrack(this.editor.state, liveClip)) {
        this.editor.host?.showToast?.(tracks.trackLockedMessage(this.editor.state, liveClip.track));
        return false;
      }
      const newDuration = Number(source?.duration);
      const validFile = Boolean(
        source?.file
        && typeof source.file === 'object'
        && typeof source.file.filename === 'string'
        && source.file.filename.length > 0
      );
      if (!validFile || !Number.isFinite(newDuration) || newDuration <= 0) {
        throw new Error('This file has no playable audio.');
      }

      liveClip.file = source.file;
      liveClip.title = source.title ?? file.name ?? liveClip.title;
      liveClip.source_duration = newDuration;
      if (Array.isArray(source.peaks)) liveClip.peaks = source.peaks;
      else delete liveClip.peaks;

      const curSourceStart = Number.isFinite(Number(liveClip.source_start)) ? Number(liveClip.source_start) : 0;
      const curDuration = Number.isFinite(Number(liveClip.duration)) && Number(liveClip.duration) > 0
        ? Number(liveClip.duration)
        : newDuration;
      if (curSourceStart + curDuration > newDuration + 1e-9) {
        if (curSourceStart >= newDuration - 1e-9) {
          liveClip.source_start = 0;
          liveClip.duration = Math.min(curDuration, newDuration);
        } else {
          liveClip.source_start = curSourceStart;
          liveClip.duration = Math.max(0, newDuration - curSourceStart);
        }
        if ((Number(liveClip.fade_in_sec) || 0) + (Number(liveClip.fade_out_sec) || 0) > liveClip.duration + 1e-9) {
          model.setAudioClipMix(liveClip, {
            fade_in_sec: liveClip.fade_in_sec ?? 0,
            fade_out_sec: liveClip.fade_out_sec ?? 0,
          });
        }
        if (Array.isArray(liveClip.volume_keyframes) && liveClip.volume_keyframes.length > 0) {
          const kept = liveClip.volume_keyframes.filter(
            (kf) => Number(kf?.t_sec) >= -1e-6 && Number(kf?.t_sec) <= liveClip.duration + 1e-6,
          );
          model.setAudioClipMix(liveClip, { volume_keyframes: kept });
        }
      }

      if (liveClip.box_windows && typeof liveClip.box_windows === 'object') {
        liveClip.box_windows.source = sourceOrigin(this.editor.state, liveClip);
        liveClip.box_windows.placement = {
          start: liveClip.start,
          source_start: liveClip.source_start,
          duration: liveClip.duration,
        };
        if (liveClip.box_windows.by_box && typeof liveClip.box_windows.by_box === 'object') {
          const minSrc = Number(liveClip.source_start) || 0;
          const maxSrc = minSrc + (Number(liveClip.duration) || 0);
          const sourceStartDelta = minSrc - curSourceStart;
          const nextByBox = {};
          for (const [boxId, win] of Object.entries(liveClip.box_windows.by_box)) {
            if (!win || typeof win !== 'object') continue;
            const winStart = Number(win.source_start);
            const winDur = Number(win.duration);
            if (!Number.isFinite(winStart) || !Number.isFinite(winDur)) continue;
            const shiftedStart = winStart + sourceStartDelta;
            const shiftedEnd = shiftedStart + winDur;
            const clampedStart = Math.max(minSrc, Math.min(shiftedStart, maxSrc));
            const clampedEnd = Math.max(clampedStart, Math.min(shiftedEnd, maxSrc));
            const clampedDur = clampedEnd - clampedStart;
            if (clampedDur <= 1e-9) continue;
            const shift = clampedStart - shiftedStart;
            nextByBox[boxId] = {
              ...win,
              offset: (Number(win.offset) || 0) + (shift > 0 ? shift : 0),
              source_start: clampedStart,
              duration: clampedDur,
            };
          }
          liveClip.box_windows.by_box = nextByBox;
        }
      }

      if (oldUrl) {
        this.beats.delete(oldUrl);
        this.failedAudioUrls.delete(oldUrl);
      }
      this.beatMessages.delete(slot);
      const newUrl = this.sourceUrl(liveClip);
      if (newUrl) this.failedAudioUrls.delete(newUrl);
      this.relinkedFiles.set(slot, JSON.stringify(liveClip.file));
      this.selected = slot;
      this.message.textContent = '';
      this.lanesKey = null;
      this.settingsKey = null;
      await this.commitUndoStep();
      return true;
    } catch (error) {
      const message = formatUserError(error, 'Could not relink audio. Try again.');
      this.message.textContent = message;
      if (this.editor.trackEditor) this.editor.trackEditor.message.textContent = message;
      this.editor.host?.showToast?.(message);
      return false;
    } finally {
      this.busy = false;
      this.relinkingSlot = null;
      this.addButton.disabled = false;
      this.lanesKey = null;
      this.settingsKey = null;
      if (this.editor.state === originalState) {
        this.renderLanes();
        this.renderSettings();
      }
      if (this.editor?.expandedTimeline?.active) this.editor.expandedTimeline.render?.();
    }
  }

  async addConnected(ref) {
    if (this.busy || this.isReadOnly()) return;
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
      || laneHost?.classList?.contains?.('h3ct-has-audio-head')
      || (this.editor?.state && (tracks.enabled(this.editor.state) || (this.editor.state.audio_clips?.length ?? 0) > 0)),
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

  _isReadOnlyForRender() {
    if ((this.editor?.readOnly?.length ?? 0) > 0) return true;
    if (this.editor?.promptForm?.hasDrafts?.()) return true;
    if (typeof this.editor?.promptForm?.hasDrafts === 'function') return false;
    if (typeof this.editor?.promptDraftsReady === 'function' && Object.hasOwn(this.editor, 'promptDraftsReady')) {
      return this.editor.promptDraftsReady() === false;
    }
    return false;
  }

  renderLanes(laneWidth = this.width()) {
    const isReadOnly = this._isReadOnlyForRender();
    this.audioImportFieldset.disabled = isReadOnly;
    this.renderText();
    // Drawn again only when what the lanes show changed: every redraw restyles the whole ComfyUI page.
    const refs = this.editor.host.connected().audios;
    const key = JSON.stringify([this.clips, this.clips.map(clip => {
      const reference = refs.find(ref => ref.name === clip.slot);
      return [reference?.replaced, reference?.title, this.sourceUrl(clip), tracks.isAudioClipOnLockedTrack(this.editor.state, clip), this.isClipMissing(clip), this.relinkingSlot === clip.slot];
    }), model.audioBoxSpans(this.editor.state), (this.editor.state?.boxes ?? []).map((b) => [b.id, model.clipReverse(b)]),
    this.span, laneWidth, this.editor.state.disabled_refs,
    tracks.enabled(this.editor.state), isReadOnly, globalThis.devicePixelRatio]);
    if (this.lanesState === this.editor.state && this.lanesKey === key) {
      this._syncLaneKfButtons();
      return;
    }
    this.lanesState = this.editor.state; this.lanesKey = key;
    this._laneKfBtns = new Map();
    if (this.header.parentNode === this.lanes) this.lanes.after(this.header);
    preserveHandleFocus(this.lanes, () => {
    this.lanes.replaceChildren();
    this.drawings = [];
    if (!this.clips.length) {
      this.lanes.append(this.header);
    }
    const anySolo = this.clips.some(c => c.solo === true);
    for (const recording of this.clips) {
      const clip=recording;
      const reference = this.editor.host.connected().audios.find(ref => ref.name === clip.slot);
      const title = reference?.replaced ? reference.title || 'Replacement unavailable' : clip.title || 'Audio';
      const trackLocked = tracks.isAudioClipOnLockedTrack(this.editor.state, recording);
      const lane = node('div', 'h3ct-audio-lane');
      lane.dataset.audioSlot = clip.slot;
      applyAudioLaneMixClasses(lane, { muted: recording.muted === true, solo: recording.solo === true, anySolo, locked: trackLocked });
      lane.setAttribute('aria-label', `Audio lane @${clip.slot}`);
      const laneHead = node('div', 'h3ct-audio-lane-head');
      laneHead.dataset.audioSlot = clip.slot;
      applyAudioLaneMixClasses(laneHead, { muted: recording.muted === true, solo: recording.solo === true, anySolo, locked: trackLocked });
      const headTop = node('div', 'h3ct-audio-lane-head-top');
      headTop.append(node('span', 'h3ct-audio-lane-slot', `@${clip.slot}`));
      const kfCount = Array.isArray(recording.volume_keyframes) ? recording.volume_keyframes.length : 0;
      const playheadInClip = this._isPlayheadInClip(recording);
      const { controls: laneControls, kfBtn } = createAudioLaneControls({
        slot: clip.slot,
        muted: recording.muted === true,
        solo: recording.solo === true,
        locked: trackLocked,
        disabled: isReadOnly,
        keyframeDisabled: !playheadInClip,
        keyframeDisabledTitle: 'Move the playhead inside this audio clip to add a volume keyframe',
        keyframeCount: kfCount,
        handleKeyPrefix: 'audio',
        onToggleMute: (slot) => this.toggleLaneMute(slot),
        onToggleSolo: (slot) => this.toggleLaneSolo(slot),
        onToggleLock: (slot) => this.toggleLaneLock(slot),
        onAddKeyframe: (slot) => this.addKeyframeAtPlayhead(slot),
      });
      this._laneKfBtns.set(clip.slot, {
        btn: kfBtn,
        isReadOnly,
        locked: trackLocked,
        atMaxKfs: kfCount >= model.AUDIO_VOLUME_KEYFRAMES_MAX,
        playheadInClip,
      });
      laneHead.append(headTop, laneControls);
      lane._audioHead = laneHead;
      lane._audioHeadTop = headTop;
      const video = node('div', 'h3ct-audio-video');
      video.style.width = `${100 * model.totalFrames(this.editor.state) / this.span}%`;
      lane.append(laneHead, video);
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
      const segments = recording.box_windows ? windows.map(window=>({...recording,...window})) : [recording];
      const boxById = recording.box_windows ? new Map((this.editor.state?.boxes ?? []).map((b) => [b.id, b])) : null;
      const segSpanStart = segments.length > 0 ? Math.min(...segments.map((s) => Number(s.start) || 0)) : 0;
      const segSpanEnd = segments.length > 0
        ? Math.max(...segments.map((s) => (Number(s.start) || 0) + (Number(s.duration) || 0)))
        : 0;
      const totalSpanDuration = Math.max(0, segSpanEnd - segSpanStart);
      const recSourceStart = Number.isFinite(Number(recording.source_start)) ? Number(recording.source_start) : 0;
      const recDuration = Number.isFinite(Number(recording.duration)) && Number(recording.duration) > 0
        ? Number(recording.duration)
        : totalSpanDuration;
      for(let segIdx = 0; segIdx < segments.length; segIdx += 1) {
      const clip = segments[segIdx];
      const isMissing = this.isClipMissing(recording);
      const item = node('div', 'h3ct-audio-clip');
      item.dataset.audioSlot = clip.slot;
      const audioHandleKey = clip.box ? `audio-clip-${clip.slot}-${clip.box}` : `audio-clip-${clip.slot}`;
      item.classList.toggle('box-bound',!!recording.box_windows);
      item.classList.toggle('missing', isMissing);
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
        + '\nAlt/Option-click curve to add volume keyframe'
        + (inFullVideo ? '\nIn the full video' : '');
      const url = reference?.replaced ? null : this.sourceUrl(clip);
      let pending = null;
      if (url && !isMissing && !this.failedAudioUrls.has(url)) {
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
          if (!this._pendingAudioLoads.has(url)) {
            this._pendingAudioLoads.add(url);
            loadAudio(url).then(() => {
              this._pendingAudioLoads.delete(url);
              this.redraw(url);
            }).catch(() => {
              this._pendingAudioLoads.delete(url);
              if (recording.file && !this.failedAudioUrls.has(url)) {
                this.failedAudioUrls.add(url);
                this._scheduleMissingAudioRender();
              }
            });
          }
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
      const mixHandlePrefix = clip.box
        ? `audio-${clip.box}`
        : (segments.length > 1 ? `audio-${segIdx}` : 'audio');
      const isRev = Boolean(recording.box_windows && clip.box && model.clipReverse(boxById?.get(clip.box)));
      const prevSeg = segIdx > 0 ? segments[segIdx - 1] : null;
      const prevIsRev = Boolean(recording.box_windows && prevSeg?.box && model.clipReverse(boxById?.get(prevSeg.box)));
      const prevSegEnd = prevSeg ? (Number(prevSeg.start) || 0) + (Number(prevSeg.duration) || 0) : -Infinity;
      const prevSegSrcEnd = prevSeg ? (Number(prevSeg.source_start) || 0) + (Number(prevSeg.duration) || 0) : -Infinity;
      const touchesPrevSegment = segIdx > 0
        && !prevIsRev
        && !isRev
        && prevSegEnd >= clipStart - 1e-6
        && Math.abs(prevSegSrcEnd - clipSourceStart) < 1e-6;
      const mixOverlay = attachAudioMixOverlay({
        clipEl: item,
        recording,
        clipDuration,
        segmentOffsetSec: Math.max(0, clipStart - segSpanStart),
        totalDurationSec: totalSpanDuration > 0 ? totalSpanDuration : clipDuration,
        keyframeOffsetSec: Math.max(0, clipSourceStart - recSourceStart),
        keyframeDurationSec: recDuration > 0 ? recDuration : clipDuration,
        reverse: isRev,
        segmentIndex: segIdx,
        touchesPrevSegment,
        handleKeyPrefix: mixHandlePrefix,
        isDisabled: () => this._isReadOnlyForRender() || tracks.isAudioClipOnLockedTrack(this.editor.state, recording),
        getClip: (s) => this.clips.find(c => c.slot === s),
        getFallbackWidth: (dur) => ((this.laneTrackWidth() || 800) * dur * model.FPS) / Math.max(1, Number(this.span) || 1),
        dragTarget: this.root,
        listenerTarget: this.root,
        onSelect: (s) => this.selectAudio(s),
        onSyncInput: (s, key, value) => this._syncInspectorMixInput(s, key, value),
        onCommit: () => this.commitUndoStep(),
        onNudgeGain: (s, deltaDb) => this.nudgeAudioGain(s, deltaDb),
        onNudgeFade: (s, field, deltaSec, maxDuration) => this.nudgeAudioFade(s, field, deltaSec, maxDuration),
      });
      item.append(mixOverlay.svg);
      const kfCount = mixOverlay.volumeKeyframes?.length ?? 0;
      const gainText = kfCount > 0
        ? ` · ${kfCount} kf`
        : (mixOverlay.gainDb !== 0 ? ` · ${mixOverlay.gainDb > 0 ? '+' : ''}${mixOverlay.gainDb.toFixed(1)} dB` : '');
      const labelEl = node('span', 'h3ct-audio-label', `@${clip.slot} · ${title} · ${clipDuration.toFixed(2)} s${gainText}${reference?.replaced ? ' · Replaced source' : ''}${clip.locked === true && clip.file ? ' · locked' : ''}`);
      item.append(labelEl);
      if (isMissing && segIdx === 0) {
        const missingBar = node('div', 'h3ct-audio-missing-bar');
        missingBar.append(node('span', 'h3ct-missing-badge', 'Missing audio'));
        if (!isReadOnly && !trackLocked && typeof this.editor.host?.uploadAudio === 'function') {
          const relinkBtn = button(this.relinkingSlot === recording.slot ? 'Relinking…' : 'Relink audio', (event) => {
            event.stopPropagation();
            this.selectAudio(recording.slot, clip.box ?? null);
            this.chooseRelinkAudio(recording.slot);
          });
          relinkBtn.className = 'h3ct-button h3ct-tile-relink';
          relinkBtn.dataset.audioSlot = recording.slot;
          relinkBtn.dataset.audioRelink = recording.slot;
          relinkBtn.dataset.handleKey = `audio-relink-${recording.slot}`;
          relinkBtn.disabled = this.busy || this.relinkingSlot === recording.slot;
          relinkBtn.title = `Upload a replacement audio file for @${recording.slot}`;
          relinkBtn.setAttribute('aria-label', `Relink audio for @${recording.slot}`);
          relinkBtn.addEventListener('pointerdown', (event) => event.stopPropagation());
          missingBar.append(relinkBtn);
        }
        item.append(missingBar);
      }
      item.append(mixOverlay.gainBar, mixOverlay.fadeInHandle, mixOverlay.fadeOutHandle, mixOverlay.keyframeLayer);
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
          isDisabled: () => this._isReadOnlyForRender() || tracks.isAudioClipOnLockedTrack(this.editor.state, recording),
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
        if (event.altKey || event.target?.closest?.('.h3ct-audio-handle, .h3ct-audio-gain-bar, .h3ct-audio-fade-handle, .h3ct-audio-kf-node, .h3ct-tile-relink')) return;
        this.drag(event, clip, event.shiftKey ? 'source' : 'move', item);
      });
      selectBtn.addEventListener('click', (event) => {
        event.stopPropagation();
        if (item._suppressNextAudioClick) return;
        this.selectAudio(clip.slot, clip.box ?? null);
      });
      item.addEventListener('click', (event) => {
        if (item._suppressNextAudioClick || event.target?.closest?.('button, .h3ct-audio-handle, .h3ct-audio-gain-bar, .h3ct-audio-fade-handle, .h3ct-audio-kf-node')) return;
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
          if (tracks.isAudioClipOnLockedTrack(this.editor.state, live)) {
            this.editor.host?.showToast?.(tracks.trackLockedMessage(this.editor.state, live.track));
            return;
          }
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
    if (tracks.isAudioClipOnLockedTrack(this.editor.state, live)) {
      this.editor.host?.showToast?.(tracks.trackLockedMessage(this.editor.state, live.track));
      return;
    }
    const next = model.editAudioClip(live, edge, deltaFrames / model.FPS);
    if (next.start === live.start && next.duration === live.duration && next.source_start === live.source_start) return;
    this.editor.host?.undoStep?.();
    model.applyAudioClipEdit(live, next);
    this.editor.commit();
    this.editor.host?.undoStep?.();
  }

  toggleLaneMute(slot) {
    toggleAudioClipMute(this.editor, slot, { onCommit: () => this.commitUndoStep() });
  }

  toggleLaneSolo(slot) {
    toggleAudioClipSolo(this.editor, slot, { onCommit: () => this.commitUndoStep() });
  }

  toggleLaneLock(slot) {
    const ok = toggleAudioTrackLock(this.editor, slot, { onCommit: () => this.commitUndoStep() });
    if (ok) {
      const live = this.clips.find(c => c.slot === slot);
      const track = live?.track ? tracks.findTrack(this.editor.state, live.track) : null;
      if (track) this.editor.host?.showToast?.(track.locked ? `Locked ${track.name}` : `Unlocked ${track.name}`);
    }
  }

  nudgeAudioGain(slot, deltaDb) {
    nudgeAudioClipGain(this.editor, slot, deltaDb, { onCommit: () => this.commitUndoStep() });
  }

  nudgeAudioFade(slot, field, deltaSec, maxDuration) {
    nudgeAudioClipFade(this.editor, slot, field, deltaSec, { onCommit: () => this.commitUndoStep(), maxDuration });
  }

  _resolveClipKeyframeSpan(clip) {
    if (!clip) return { clipStartSec: 0, maxDuration: 0, segments: undefined, clipSourceStartSec: 0 };
    const finiteOrNull = (v) => (v != null && v !== '' && Number.isFinite(Number(v)) ? Number(v) : null);
    const clipSourceStartSec = finiteOrNull(clip.source_start) ?? 0;
    const clipDur = finiteOrNull(clip.duration);
    const state = this.editor?.state;
    const hasInsertedBridges = Boolean(state && model.activeInsertedAudioBridges(state).length > 0);
    if (hasInsertedBridges && !tracks.enabled(state)) {
      const spans = model.audioBoxSpans(state);
      const resolved = resolveWindows(clip, spans);
      const windows = outputWindows(clip, resolved, timelineAudioParts(state));
      if (windows.length > 0) {
        const boxById = new Map((state?.boxes ?? []).map((b) => [b.id, b]));
        const segSpanStart = Math.min(...windows.map((w) => Number(w.start) || 0));
        const segSpanEnd = Math.max(...windows.map((w) => (Number(w.start) || 0) + (Number(w.duration) || 0)));
        const recDuration = clipDur != null && clipDur > 0 ? clipDur : Math.max(0, segSpanEnd - segSpanStart);
        const segments = windows.map((w) => ({
          start: Number(w.start) || 0,
          duration: Number(w.duration) || 0,
          sourceStart: Number(w.source_start) || 0,
          reverse: Boolean(w.reverse || (w.box && model.clipReverse(boxById.get(w.box)))),
        }));
        return { clipStartSec: segSpanStart, maxDuration: recDuration, segments, clipSourceStartSec };
      }
      return { clipStartSec: 0, maxDuration: clipDur != null && clipDur > 0 ? clipDur : 0, segments: [], clipSourceStartSec };
    }
    if (clip.box_windows) {
      const spans = model.audioBoxSpans(state);
      const windows = resolveWindows(clip, spans);
      if (windows.length > 0) {
        const boxById = new Map((state?.boxes ?? []).map((b) => [b.id, b]));
        const insertedByBox = hasInsertedBridges
          ? new Map(spans.map((s) => [s.id, Number(s.inserted) || 0]))
          : null;
        const segments = windows.map((w) => ({
          start: (Number(w.start) || 0) + (insertedByBox ? (insertedByBox.get(w.box) ?? 0) : 0),
          duration: Number(w.duration) || 0,
          sourceStart: Number(w.source_start) || 0,
          reverse: Boolean(w.box && model.clipReverse(boxById.get(w.box))),
        }));
        const segSpanStart = Math.min(...segments.map((s) => s.start));
        const segSpanEnd = Math.max(...segments.map((s) => s.start + s.duration));
        const recDuration = clipDur != null && clipDur > 0 ? clipDur : Math.max(0, segSpanEnd - segSpanStart);
        return { clipStartSec: segSpanStart, maxDuration: recDuration, segments, clipSourceStartSec };
      }
      return { clipStartSec: 0, maxDuration: clipDur != null && clipDur > 0 ? clipDur : 0, segments: [], clipSourceStartSec };
    }
    if (hasInsertedBridges) {
      const segments = model.splitUnlockedAudioAcrossBridges(state, clip);
      if (segments.length > 0) {
        const segSpanStart = segments[0].start;
        const segSpanEnd = Math.max(...segments.map((s) => s.start + s.duration));
        const recDuration = clipDur != null && clipDur > 0 ? clipDur : Math.max(0, segSpanEnd - segSpanStart);
        return { clipStartSec: segSpanStart, maxDuration: recDuration, segments, clipSourceStartSec };
      }
      return { clipStartSec: 0, maxDuration: clipDur != null && clipDur > 0 ? clipDur : 0, segments: [], clipSourceStartSec };
    }
    const rawClipStartSec = finiteOrNull(clip.start) ?? 0;
    const maxDuration = clipDur != null && clipDur > 0 ? clipDur : 0;
    return { clipStartSec: rawClipStartSec, maxDuration, segments: undefined, clipSourceStartSec };
  }

  _playheadOutputFrame(playheadFrame = undefined) {
    const finiteOrNull = (v) => (v != null && v !== '' && Number.isFinite(Number(v)) ? Number(v) : null);
    const baseFrame = finiteOrNull(playheadFrame) ?? finiteOrNull(this.editor?.playheadFrame) ?? 0;
    return model.baseFrameToOutputFrame(this.editor?.state, baseFrame);
  }

  _isPlayheadInClip(clip, playheadFrame = undefined) {
    if (!clip) return false;
    const expanded = this.editor?.expandedTimeline;
    if (expanded?.active && typeof expanded._baseFrameToOutputFrame === 'function') {
      const finiteOrNull = (v) => (v != null && v !== '' && Number.isFinite(Number(v)) ? Number(v) : null);
      const baseFrame = finiteOrNull(playheadFrame)
        ?? finiteOrNull(expanded._playheadFrame)
        ?? finiteOrNull(this.editor?.playheadFrame)
        ?? 0;
      const outputFrame = expanded._baseFrameToOutputFrame(baseFrame);
      const span = expanded._audioLaneSpans?.get?.(clip.slot) ?? this._resolveClipKeyframeSpan(clip);
      return resolveAudioKeyframeLocalSec(clip, {
        playheadFrame: outputFrame,
        clipStartSec: span?.clipStartSec,
        maxDuration: span?.maxDuration,
        segments: span?.segments,
        clipSourceStartSec: span?.clipSourceStartSec,
      }).inRange;
    }
    const outputFrame = this._playheadOutputFrame(playheadFrame);
    const { clipStartSec, maxDuration, segments, clipSourceStartSec } = this._resolveClipKeyframeSpan(clip);
    return resolveAudioKeyframeLocalSec(clip, {
      playheadFrame: outputFrame,
      clipStartSec,
      maxDuration: maxDuration > 0 ? maxDuration : undefined,
      segments,
      clipSourceStartSec,
    }).inRange;
  }

  _syncLaneKfButtons() {
    if (!this._laneKfBtns?.size) return;
    const clipsBySlot = new Map(this.clips.map((c) => [c.slot, c]));
    for (const [slot, entry] of this._laneKfBtns) {
      const clip = clipsBySlot.get(slot);
      if (!clip || !entry?.btn) continue;
      const playheadInClip = this._isPlayheadInClip(clip);
      if (entry.playheadInClip === playheadInClip) continue;
      entry.playheadInClip = playheadInClip;
      entry.btn.disabled = Boolean(entry.isReadOnly || entry.locked || entry.atMaxKfs || !playheadInClip);
      entry.btn.title = entry.locked
        ? `Unlock @${slot} track to add volume keyframes`
        : entry.atMaxKfs
          ? `Maximum ${model.AUDIO_VOLUME_KEYFRAMES_MAX} volume keyframes reached on @${slot}`
          : !playheadInClip
            ? 'Move the playhead inside this audio clip to add a volume keyframe'
            : `Add volume keyframe at playhead on @${slot} (or Alt/Option-click curve)`;
    }
  }

  syncPlayheadState() {
    this._syncLaneKfButtons();
    const btn = this._addKfBtn;
    const meta = this._addKfBtnMeta;
    const clip = this.settingsClip;
    if (!btn || !meta || !clip || meta.slot !== clip.slot) return;
    const playheadInClip = this._isPlayheadInClip(clip);
    if (meta.playheadInClip === playheadInClip) return;
    meta.playheadInClip = playheadInClip;
    if (this._settingsBaseKey != null) {
      this.settingsKey = `${this._settingsBaseKey}:${playheadInClip ? 1 : 0}`;
    }
    btn.disabled = meta.isReadOnly || meta.settingsTrackLocked || meta.atMaxKfs || !playheadInClip;
    btn.title = meta.settingsTrackLocked
      ? `Unlock @${clip.slot} track to add volume keyframes`
      : meta.atMaxKfs
        ? `Maximum ${model.AUDIO_VOLUME_KEYFRAMES_MAX} volume keyframes reached`
        : !playheadInClip
          ? 'Move the playhead inside this audio clip to add a volume keyframe'
          : 'Add a volume keyframe at the current playhead time (or Alt/Option-click curve)';
  }

  addKeyframeAtPlayhead(slot, { playheadFrame } = {}) {
    if (this.editor?.expandedTimeline?.active && typeof this.editor.expandedTimeline.addAudioKeyframeAtPlayhead === 'function') {
      return this.editor.expandedTimeline.addAudioKeyframeAtPlayhead(slot, { playheadFrame });
    }
    const live = this.clips.find((c) => c.slot === slot);
    const frame = this._playheadOutputFrame(playheadFrame);
    const { clipStartSec, maxDuration, segments, clipSourceStartSec } = this._resolveClipKeyframeSpan(live);
    const added = addAudioClipKeyframeAtPlayhead(this.editor, slot, {
      playheadFrame: frame,
      clipStartSec,
      maxDuration: maxDuration > 0 ? maxDuration : undefined,
      segments,
      clipSourceStartSec,
      highlightContainer: this.lanes,
      onCommit: () => commitAudioMixEdit(this.editor),
    });
    if (added) {
      const updated = this.clips.find((c) => c.slot === slot);
      highlightAudioKeyframeNode(this.lanes, updated, slot, {
        playheadFrame: frame,
        clipStartSec,
        maxDuration: maxDuration > 0 ? maxDuration : undefined,
        segments,
        clipSourceStartSec,
      });
    }
    return added;
  }

  _syncInspectorMixInput(slot, key, value) {
    if (this.settingsClip?.slot === slot && this.settings) {
      const inputs = this.settings.querySelectorAll?.(`[data-mix-input="${key}"]`) ?? [];
      for (const input of inputs) {
        input.value = String(Number(Number(value).toFixed(4)));
      }
      return;
    }
    syncAudioMixInspectorInput(this.editor, slot, key, value);
  }

  dragMix(event, clip, kind, clipEl, clipDuration) {
    return startAudioMixDrag({
      event,
      clip,
      kind,
      clipEl,
      clipDuration,
      isDisabled: () => (this.editor?.readOnly?.length ?? 0) > 0 || this.editor?.promptDraftsReady?.() === false,
      getFallbackWidth: (dur) => ((this.laneTrackWidth() || 800) * dur * model.FPS) / Math.max(1, Number(this.span) || 1),
      target: this.root,
      listenerTarget: this.root,
      onSelect: (s) => this.selectAudio(s),
      onSyncInput: (s, key, value) => this._syncInspectorMixInput(s, key, value),
      onCommit: () => this.commitUndoStep(),
    });
  }

  drag(event, clip, mode, itemEl = null) {
    if (this.editor?.readOnly?.length || this.editor?.promptDraftsReady?.() === false) return;
    if (tracks.isAudioClipOnLockedTrack(this.editor.state, clip)) {
      this.editor.host?.showToast?.(tracks.trackLockedMessage(this.editor.state, clip.track));
      return;
    }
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
            setAudioClipSourceStart(clip, nextSourceStart);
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
          model.applyAudioClipEdit(clip, preview);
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
    if (!file || !this.editor.host.audioInfo || model.audioSourceDuration(clip) !== null || this.isReadOnly()) return;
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
    const isReadOnly = this._isReadOnlyForRender();
    const isMissing = clip ? this.isClipMissing(clip) : false;
    const settingsTrackLocked = clip ? tracks.isAudioClipOnLockedTrack(this.editor.state, clip) : false;
    const playheadInClip = this._isPlayheadInClip(clip);
    this._syncLaneKfButtons();
    const baseSignature = JSON.stringify([this.clips, clip?.slot, this.editor.state.boxes.map(b=>[b.id,b.frames]),this.editor.state.bridges,this.auditionBox,file,reference?.replaced,isReadOnly,isMissing,settingsTrackLocked,this.relinkingSlot === clip?.slot]);
    const signature = `${baseSignature}:${playheadInClip ? 1 : 0}`;
    const typing = this.settingsClip === clip && this.settingsState === this.editor.state
      && this.settings.contains(document.activeElement) && document.activeElement.tagName === 'TEXTAREA';
    if (typing) { this.renderPlayer(file, clip); return; }
    if (this.settingsKey === signature && this.settingsClip === clip) return;
    this.settingsState = this.editor.state;
    this._settingsBaseKey = baseSignature;
    this.settingsKey = signature; this.settingsClip = clip;
    const prevActive = typeof document !== 'undefined' ? document.activeElement : null;
    const prevHandleKey = prevActive && this.settings.contains?.(prevActive) ? (prevActive.dataset?.handleKey ?? null) : null;
    let renderedAddKfBtn = null;
    let renderedClearKfsBtn = null;
    preserveHandleFocus(this.settings, () => {
    this.settings.replaceChildren(node('summary', null, clip?.box_windows?'Audio settings · audio ranges follow clips':'Audio settings · move clips and trim their edges above the clips'));
    this.settings.hidden = !this.clips.length;
    if (!clip) return;
    const sourceDuration = model.audioSourceDuration(clip);
    if (!isReadOnly && !reference?.replaced) this.recoverSourceDuration(clip, file);
    const row = node('div', 'h3ct-row');
    const choose = node('select', 'h3ct-select'); choose.setAttribute('aria-label', 'Selected audio clip');
    for (const c of this.clips) { const option = node('option', null, `@${c.slot} · ${c.title||c.file?.filename||'Audio'}`); option.value = c.slot; choose.append(option); }
    choose.value = clip.slot;
    choose.addEventListener('change', () => this.selectAudio(choose.value));
    const topActions = node('fieldset', 'h3ct-audio-fieldset h3ct-audio-actions');
    topActions.disabled = isReadOnly;
    const fit=button('Fit to video', () => {
      if(this.isReadOnly() || clip.box_windows || sourceDuration === null)return;
      const duration = model.totalFrames(this.editor.state) / model.FPS;
      if (!duration) { this.message.textContent = 'Add video clips first.'; return; }
      clip.start = 0; clip.duration = Math.min(duration, clip.source_duration - clip.source_start);
      this.commitUndoStep();
    });
    fit.disabled=!!clip.box_windows || sourceDuration === null;fit.title=clip.box_windows?'Unlock audio from clips before fitting the recording.':'';
    if (sourceDuration === null && file && !reference?.replaced && this.editor.host.audioInfo)
      topActions.append(button('Read source duration', () => this.recoverSourceDuration(clip, file)));
    if (isMissing) {
      topActions.append(node('span', 'h3ct-missing-badge', 'Missing audio'));
      if (typeof this.editor.host?.uploadAudio === 'function') {
        const relinkBtn = button(this.relinkingSlot === clip.slot ? 'Relinking…' : 'Relink audio', () => {
          this.chooseRelinkAudio(clip.slot);
        });
        relinkBtn.className = 'h3ct-button h3ct-primary';
        relinkBtn.dataset.audioSlot = clip.slot;
        relinkBtn.dataset.audioRelink = clip.slot;
        relinkBtn.dataset.handleKey = `audio-settings-relink-${clip.slot}`;
        relinkBtn.disabled = isReadOnly || settingsTrackLocked || this.busy || this.relinkingSlot === clip.slot;
        relinkBtn.title = settingsTrackLocked
          ? tracks.trackLockedMessage(this.editor.state, clip.track)
          : `Upload a replacement audio file for @${clip.slot}`;
        relinkBtn.setAttribute('aria-label', `Relink audio for @${clip.slot}`);
        topActions.append(relinkBtn);
      }
    }
    topActions.append(fit, button('Remove audio', () => {
      removeAudioClip(this.editor, clip.slot, this);
    }));
    if (clip.file) {
      const field = node('label', 'h3ct-field', 'In the full video'), input = node('input');
      input.type = 'checkbox'; input.checked = clip.in_full_video === true;
      input.setAttribute('aria-label', 'In the full video');
      field.title = 'Play this clip in the full video instead of H3’s audio';
      input.addEventListener('change', () => {
        if (this.isReadOnly()) return;
        if (input.checked) clip.in_full_video = true; else delete clip.in_full_video;
        this.commitUndoStep();
      });
      field.append(input); topActions.append(field);
      const lock = node('label', 'h3ct-field', 'Locked to the sequence clock'), locked = node('input');
      locked.type = 'checkbox'; locked.checked = clip.locked === true;
      locked.setAttribute('aria-label', 'Locked to the sequence clock');
      lock.title = 'Keep this recording at its place in the full video: no bridge may add time across a cut inside '
        + 'it, so its dialogue stays in sync';
      locked.addEventListener('change', () => {
        if (this.isReadOnly()) return;
        if (locked.checked) clip.locked = true; else delete clip.locked;
        this.commitUndoStep();
      });
      lock.append(locked); topActions.append(lock);
    } else topActions.append(node('span', 'h3ct-hint', 'Upload this audio’s file to play it in the full video.'));
    row.append(choose, topActions);
    this.settings.append(row);
    const lockFields = node('fieldset', 'h3ct-audio-fieldset');
    lockFields.disabled = isReadOnly;
    const bound=node('label','h3ct-field','Lock audio to clips'),toggle=node('input');
    toggle.type='checkbox';toggle.checked=!!clip.box_windows;toggle.setAttribute('aria-label','Lock audio to clips');
    const eligibility=clip.box_windows?{ok:true,conflicts:[]}:lockEligibility(this.editor.state,clip);
    toggle.disabled=this.boxLockBusy || !eligibility.ok;
    bound.title=eligibility.conflicts.join(' ') || 'Keep each clip’s current source audio through length, order and insertion edits.';
    toggle.addEventListener('change',async()=>{await this.setBoxLock(toggle.checked);this.renderSettings();});
    bound.append(toggle);lockFields.append(bound);
    if(!eligibility.ok)lockFields.append(node('div','h3ct-hint',eligibility.conflicts.join(' ')));
    const through=node('label','h3ct-field','Plays through bridges'),runs=node('input');
    runs.type='checkbox';runs.checked=clip.through_bridges===true;runs.setAttribute('aria-label','Plays through bridges');
    through.title='Keep this recording running while an inserted bridge plays, instead of stopping it for the bridge. '
      + 'Each clip after the bridge then hears the recording later by the bridge’s length, so it is marked outdated '
      + 'until it is generated again in step with it.';
    runs.addEventListener('change',()=>{
      if(this.isReadOnly())return;
      if(runs.checked)clip.through_bridges=true;else delete clip.through_bridges;
      this.commitUndoStep();
    });
    through.append(runs);lockFields.append(through);
    // Playing through bridges reads on past the end of the clip's selection, by as long as the bridges inside it.
    const reads=clip.through_bridges===true?Math.max(0,...resolveWindows(clip,model.audioBoxSpans(this.editor.state)).map(w=>w.source_start+w.duration)):0;
    if(sourceDuration!==null && reads>sourceDuration+1e-6)lockFields.append(node('div','h3ct-hint',
      `Played through its bridges, this recording ends ${(reads-sourceDuration).toFixed(2)} s before its last clip does; the rest is silent.`));
    this.settings.append(lockFields);
    const beats = node('div', 'h3ct-row');
    beats.append(this.beatButton, this.snapField, this.beatMessage);
    this.settings.append(beats);
    const editFields = node('fieldset', 'h3ct-audio-fieldset');
    editFields.disabled = isReadOnly;
    editFields.append(this.beatEdit.root);
    const timing = node('div', 'h3ct-row');
    for (const [key, label] of [['start', 'Video start (s)'], ['source_start', 'Source in (s)'], ['duration', 'Length (s)']]) {
      const field = node('label', 'h3ct-field', label);
      const input = node('input', 'h3ct-number'); input.type = 'number'; input.min = key === 'duration' ? .001 : 0; input.step = '0.001';
      const numVal = Number.isFinite(Number(clip[key])) ? Number(clip[key]) : 0;
      input.value = String(Number(numVal.toFixed(6))); input.setAttribute('aria-label', label);
      input.disabled=!!clip.box_windows || (key !== 'start' && sourceDuration === null);
      markCommittedNumberInput(input);
      input.addEventListener('change', () => {
        if(this.isReadOnly() || clip.box_windows || (key !== 'start' && sourceDuration === null))return;
        const value = Number(input.value);
        if (!Number.isFinite(value) || value < 0 || (key === 'duration' && value === 0)) {
          input.value = String(clip[key]);
          markCommittedNumberInput(input);
          return;
        }
        if (key === 'source_start') {
          setAudioClipSourceStart(clip, value);
        }
        else if (key === 'duration') {
          clip.duration = Math.min(value, clip.source_duration - clip.source_start);
          if ((Number(clip.fade_in_sec) || 0) + (Number(clip.fade_out_sec) || 0) > clip.duration + 1e-9) {
            model.setAudioClipMix(clip, { fade_in_sec: clip.fade_in_sec ?? 0, fade_out_sec: clip.fade_out_sec ?? 0 });
          }
          if (Array.isArray(clip.volume_keyframes) && clip.volume_keyframes.length > 0) {
            const kept = clip.volume_keyframes.filter((kf) => Number(kf?.t_sec) >= -1e-6 && Number(kf?.t_sec) <= clip.duration + 1e-6);
            model.setAudioClipMix(clip, { volume_keyframes: kept });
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
    layer.value = clip.layer ?? 'music'; layer.addEventListener('change', () => { if (this.isReadOnly()) return; clip.layer = layer.value; this.commitUndoStep(); });
    timing.append(layer); editFields.append(timing);
    const mixRow = node('div', 'h3ct-row h3ct-audio-mix-row');
    const clipDur = Number.isFinite(Number(clip.duration)) && Number(clip.duration) > 0 ? Number(clip.duration) : 0;
    const kfCount = Array.isArray(clip.volume_keyframes) ? clip.volume_keyframes.length : 0;
    const hasKfs = kfCount > 0;
    const mixSpecs = [
      ['gain_db', 'Gain (dB)', model.AUDIO_GAIN_MIN_DB, model.AUDIO_GAIN_MAX_DB, '0.5', Number.isFinite(Number(clip.gain_db)) ? Number(clip.gain_db) : 0],
      ['fade_in_sec', 'Fade in (s)', 0, Math.max(0, clipDur - (Number(clip.fade_out_sec) || 0)), '0.05', Number.isFinite(Number(clip.fade_in_sec)) && Number(clip.fade_in_sec) > 0 ? Number(clip.fade_in_sec) : 0],
      ['fade_out_sec', 'Fade out (s)', 0, Math.max(0, clipDur - (Number(clip.fade_in_sec) || 0)), '0.05', Number.isFinite(Number(clip.fade_out_sec)) && Number(clip.fade_out_sec) > 0 ? Number(clip.fade_out_sec) : 0],
    ];
    for (const [key, label, min, max, step, currentVal] of mixSpecs) {
      const gainControlledByKfs = key === 'gain_db' && hasKfs;
      const field = node('label', 'h3ct-field', label);
      const input = node('input', 'h3ct-number');
      input.type = 'number';
      input.min = String(min);
      input.max = String(Number(max.toFixed(4)));
      input.step = step;
      input.value = String(Number(currentVal.toFixed(4)));
      input.dataset.mixInput = key;
      input.setAttribute('aria-label', label);
      input.disabled = isReadOnly || gainControlledByKfs;
      if (gainControlledByKfs) {
        field.title = 'Static gain is overridden while volume keyframes are active. Clear keyframes to edit Gain (dB).';
      }
      markCommittedNumberInput(input);
      input.addEventListener('change', () => {
        if (this.isReadOnly()) return;
        if (key === 'gain_db' && Array.isArray(clip.volume_keyframes) && clip.volume_keyframes.length > 0) return;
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
      if (gainControlledByKfs) {
        field.append(node('span', 'h3ct-audio-mix-hint h3ct-audio-gain-kf-hint', 'Controlled by keyframes'));
      }
      mixRow.append(field);
    }
    const muteField = node('label', 'h3ct-field', 'Mute');
    const muteInput = node('input');
    muteInput.type = 'checkbox';
    muteInput.checked = clip.muted === true;
    muteInput.disabled = isReadOnly;
    muteInput.setAttribute('aria-label', 'Mute clip');
    muteInput.addEventListener('change', () => {
      if (this.isReadOnly()) return;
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
      if (this.isReadOnly()) return;
      model.setAudioClipMix(clip, { solo: soloInput.checked });
      this.commitUndoStep();
    });
    soloField.append(soloInput);
    mixRow.append(muteField, soloField);
    const atMaxKfs = kfCount >= model.AUDIO_VOLUME_KEYFRAMES_MAX;
    const kfActions = node('div', 'h3ct-audio-mix-kf-actions');
    const kfHint = node('span', 'h3ct-audio-mix-hint', 'Alt/Option-click curve');
    kfActions.append(kfHint);
    if (kfCount > 0) {
      const clearKfsBtn = node('button', 'h3ct-button h3ct-btn', `Clear ${kfCount} kf`);
      clearKfsBtn.type = 'button';
      clearKfsBtn.disabled = isReadOnly || settingsTrackLocked;
      clearKfsBtn.dataset.audioSlot = clip.slot;
      clearKfsBtn.dataset.handleKey = `audio-settings-kf-clear-${clip.slot}`;
      clearKfsBtn.title = settingsTrackLocked
        ? `Unlock @${clip.slot} track to clear volume keyframes`
        : 'Remove all volume keyframes from this audio clip';
      clearKfsBtn.setAttribute('aria-label', `Clear ${kfCount} volume keyframes`);
      clearKfsBtn.addEventListener('click', () => {
        if (this.isReadOnly()) return;
        clearAudioClipKeyframes(this.editor, clip.slot, { onCommit: () => this.commitUndoStep() });
      });
      renderedClearKfsBtn = clearKfsBtn;
      kfActions.append(clearKfsBtn);
    }
    const addKfBtn = node('button', 'h3ct-button h3ct-primary h3ct-audio-kf-add-btn', '+ Add keyframe');
    addKfBtn.type = 'button';
    addKfBtn.disabled = isReadOnly || settingsTrackLocked || atMaxKfs || !playheadInClip;
    addKfBtn.dataset.audioSlot = clip.slot;
    addKfBtn.dataset.handleKey = `audio-settings-kf-add-${clip.slot}`;
    addKfBtn.title = settingsTrackLocked
      ? `Unlock @${clip.slot} track to add volume keyframes`
      : atMaxKfs
        ? `Maximum ${model.AUDIO_VOLUME_KEYFRAMES_MAX} volume keyframes reached`
        : !playheadInClip
          ? 'Move the playhead inside this audio clip to add a volume keyframe'
          : 'Add a volume keyframe at the current playhead time (or Alt/Option-click curve)';
    addKfBtn.setAttribute('aria-label', `Add volume keyframe at playhead for @${clip.slot}`);
    addKfBtn.addEventListener('click', () => {
      this.addKeyframeAtPlayhead(clip.slot);
    });
    renderedAddKfBtn = addKfBtn;
    this._addKfBtn = addKfBtn;
    this._addKfBtnMeta = { slot: clip.slot, isReadOnly, settingsTrackLocked, atMaxKfs, playheadInClip };
    kfActions.append(addKfBtn);
    mixRow.append(kfActions);
    editFields.append(mixRow);
    const description = node('textarea', 'h3ct-text'); description.rows = 2;
    description.setAttribute('aria-label', `Audio description for @${clip.slot}`);
    description.placeholder = `Describe @${clip.slot} for H3 Story: instruments, mood, rhythm, ambience or voice. Story Text descriptions can override this.`;
    description.value = clip.description ?? '';
    description.addEventListener('input', () => { if (this.isReadOnly()) return; clip.description = description.value; this.editor.typed(); });
    editFields.append(description);
    this.settings.append(editFields);
    this.renderPlayer(file, clip);
    const video = model.totalFrames(this.editor.state) / model.FPS;
    this.settings.append(node('div', 'h3ct-hint', (reference?.replaced ? 'Replaced source · current clip timing preserved. ' : (sourceDuration === null ? 'Source duration unavailable; source trimming is disabled until the audio file can be read. ' : `${sourceDuration.toFixed(3)} s source · original playback speed. `))
      + (clip.box_windows?'Audio ranges follow their clips. Unlock before moving or trimming this recording. ':'Shift-drag the clip to change its source window. ')
      + (clip.start > 0 || clip.start + clip.duration < video ? 'Uncovered time uses silence in this reference.' : '')));
    });
    if (clip && prevHandleKey) {
      if (prevHandleKey === `audio-settings-kf-clear-${clip.slot}` && !renderedClearKfsBtn && renderedAddKfBtn && !renderedAddKfBtn.disabled) {
        renderedAddKfBtn.focus?.({ preventScroll: true });
      } else if (prevHandleKey === `audio-settings-kf-add-${clip.slot}` && renderedAddKfBtn?.disabled && renderedClearKfsBtn && !renderedClearKfsBtn.disabled) {
        renderedClearKfsBtn.focus?.({ preventScroll: true });
      }
    }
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
