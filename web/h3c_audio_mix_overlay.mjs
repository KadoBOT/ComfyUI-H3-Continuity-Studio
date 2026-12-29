import * as model from './h3c_timeline_model.mjs?v=c0dab322ee65';
import {attachAccessibleSlider} from './h3c_accessible_handle.mjs?v=ec4a56eec0b8';
import {bindPointerDrag} from './h3c_timeline_interactions.mjs?v=d0fd1e02ba77';

const SVG_NS = 'http://www.w3.org/2000/svg';

const createNode = (tag, cls, text) => {
  const item = document.createElement(tag);
  if (cls) item.className = cls;
  if (text != null) item.textContent = text;
  return item;
};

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

export function updateMixOverlay(clipEl, clipDuration, gainDb, fadeInSec, fadeOutSec) {
  if (!clipEl) return;
  const dur = Number.isFinite(Number(clipDuration)) && Number(clipDuration) > 0 ? Number(clipDuration) : 0;
  const { fade_in_sec: fin, fade_out_sec: fout } = model.clampAudioFades(fadeInSec, fadeOutSec, dur);
  const yPct = gainDbToPercent(gainDb);
  const inPct = dur > 0 ? Math.max(0, Math.min(100, (fin / dur) * 100)) : 0;
  const outPct = dur > 0 ? Math.max(0, Math.min(100, (fout / dur) * 100)) : 0;
  const outX = Math.max(inPct, 100 - outPct);

  const refs = clipEl._mixOverlay;
  if (!refs) return;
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
    refs.gainBar.style.top = `clamp(12px, ${yPct.toFixed(2)}%, calc(100% - 12px))`;
  }
  if (refs.fadeInHandle?.style) {
    refs.fadeInHandle.style.left = inPct > 0
      ? `clamp(0px, calc(${inPct.toFixed(2)}% - 12px), calc(100% - var(--h3c-target-min, 24px)))`
      : '0px';
    if (refs.fadeInHandle.dataset) refs.fadeInHandle.dataset.fadeActive = inPct > 0 ? '1' : '0';
  }
  if (refs.fadeOutHandle?.style) {
    refs.fadeOutHandle.style.right = outPct > 0
      ? `clamp(0px, calc(${outPct.toFixed(2)}% - 12px), calc(100% - var(--h3c-target-min, 24px)))`
      : '0px';
    if (refs.fadeOutHandle.dataset) refs.fadeOutHandle.dataset.fadeActive = outPct > 0 ? '1' : '0';
  }
}

export function applyAudioLaneMixClasses(targetEl, { muted = false, solo = false, anySolo = false } = {}) {
  if (!targetEl?.classList) return;
  targetEl.classList.toggle('is-muted', muted === true);
  targetEl.classList.toggle('is-solo', solo === true);
  targetEl.classList.toggle('is-dimmed', anySolo === true && solo !== true);
}

export function createAudioLaneControls({
  slot,
  muted = false,
  solo = false,
  disabled = false,
  handleKeyPrefix = 'audio',
  onToggleMute,
  onToggleSolo,
} = {}) {
  const controls = createNode('div', 'h3ct-audio-lane-controls');
  controls.dataset.audioSlot = slot;

  const muteBtn = createNode('button', 'h3ct-audio-lane-btn h3ct-audio-mute', 'M');
  muteBtn.type = 'button';
  muteBtn.disabled = Boolean(disabled);
  muteBtn.dataset.audioSlot = slot;
  muteBtn.dataset.handleKey = `${handleKeyPrefix}-mute-${slot}`;
  muteBtn.classList.toggle('is-active', muted === true);
  muteBtn.setAttribute('aria-pressed', String(muted === true));
  muteBtn.setAttribute('aria-label', `Mute @${slot} audio lane`);
  muteBtn.title = muted === true ? `Unmute @${slot}` : `Mute @${slot}`;
  muteBtn.addEventListener('pointerdown', (event) => event.stopPropagation?.());
  muteBtn.addEventListener('click', (event) => {
    event.stopPropagation?.();
    onToggleMute?.(slot);
  });

  const soloBtn = createNode('button', 'h3ct-audio-lane-btn h3ct-audio-solo', 'S');
  soloBtn.type = 'button';
  soloBtn.disabled = Boolean(disabled);
  soloBtn.dataset.audioSlot = slot;
  soloBtn.dataset.handleKey = `${handleKeyPrefix}-solo-${slot}`;
  soloBtn.classList.toggle('is-active', solo === true);
  soloBtn.setAttribute('aria-pressed', String(solo === true));
  soloBtn.setAttribute('aria-label', `Solo @${slot} audio lane`);
  soloBtn.title = solo === true ? `Unsolo @${slot}` : `Solo @${slot}`;
  soloBtn.addEventListener('pointerdown', (event) => event.stopPropagation?.());
  soloBtn.addEventListener('click', (event) => {
    event.stopPropagation?.();
    onToggleSolo?.(slot);
  });

  controls.append(muteBtn, soloBtn);
  return { controls, muteBtn, soloBtn };
}

export function syncAudioMixInspectorInput(editor, slot, key, value) {
  const audioLanes = editor?.audioLanes;
  if (!audioLanes || audioLanes.settingsClip?.slot !== slot || !audioLanes.settings) return;
  const inputs = audioLanes.settings.querySelectorAll?.(`[data-mix-input="${key}"]`) ?? [];
  for (const input of inputs) {
    input.value = String(Number(Number(value).toFixed(4)));
  }
}

export function commitAudioMixEdit(editor, { syncSettings = true } = {}) {
  if (!editor) return;
  if (typeof editor.audioLanes?.commitUndoStep === 'function') {
    const res = editor.audioLanes.commitUndoStep();
    if (syncSettings && editor.expandedTimeline?.active) {
      editor.audioLanes.renderSettings?.();
    }
    return res;
  }
  editor.host?.undoStep?.();
  const result = editor.commit?.();
  if (result && typeof result.then === 'function') {
    return result.finally(() => {
      editor.host?.undoStep?.();
      if (syncSettings && editor.expandedTimeline?.active) {
        editor.audioLanes?.renderSettings?.();
      }
    });
  }
  editor.host?.undoStep?.();
  if (syncSettings && editor.expandedTimeline?.active) {
    editor.audioLanes?.renderSettings?.();
  }
  return result;
}

function isEditorReadOnly(editor) {
  return (editor?.readOnly?.length ?? 0) > 0 || editor?.promptDraftsReady?.() === false;
}

export function toggleAudioClipMute(editor, slot, { onCommit } = {}) {
  if (!editor || isEditorReadOnly(editor)) return false;
  const live = (editor.state?.audio_clips ?? []).find((c) => c.slot === slot);
  if (!live) return false;
  model.setAudioClipMix(live, { muted: live.muted !== true });
  if (onCommit) onCommit();
  else commitAudioMixEdit(editor);
  return true;
}

export function toggleAudioClipSolo(editor, slot, { onCommit } = {}) {
  if (!editor || isEditorReadOnly(editor)) return false;
  const live = (editor.state?.audio_clips ?? []).find((c) => c.slot === slot);
  if (!live) return false;
  model.setAudioClipMix(live, { solo: live.solo !== true });
  if (onCommit) onCommit();
  else commitAudioMixEdit(editor);
  return true;
}

export function nudgeAudioClipGain(editor, slot, deltaDb, { onCommit } = {}) {
  if (!editor || isEditorReadOnly(editor) || !deltaDb) return false;
  const live = (editor.state?.audio_clips ?? []).find((c) => c.slot === slot);
  if (!live) return false;
  const prev = Number.isFinite(Number(live.gain_db)) ? Number(live.gain_db) : 0;
  const next = Math.max(model.AUDIO_GAIN_MIN_DB, Math.min(model.AUDIO_GAIN_MAX_DB, Number((prev + deltaDb).toFixed(3))));
  if (Math.abs(next - prev) < 1e-6) return false;
  model.setAudioClipMix(live, { gain_db: next });
  if (onCommit) onCommit();
  else commitAudioMixEdit(editor);
  return true;
}

export function nudgeAudioClipFade(editor, slot, field, deltaSec, { onCommit, maxDuration } = {}) {
  if (!editor || isEditorReadOnly(editor) || !deltaSec) return false;
  const live = (editor.state?.audio_clips ?? []).find((c) => c.slot === slot);
  if (!live) return false;
  const prev = Number.isFinite(Number(live[field])) ? Number(live[field]) : 0;
  const dur = Number.isFinite(Number(maxDuration)) && Number(maxDuration) > 0
    ? Number(maxDuration)
    : (Number.isFinite(Number(live.duration)) ? Number(live.duration) : 0);
  const otherField = field === 'fade_in_sec' ? 'fade_out_sec' : 'fade_in_sec';
  const other = Number.isFinite(Number(live[otherField])) ? Number(live[otherField]) : 0;
  const next = Math.max(0, Math.min(Math.max(0, dur - other), Number((prev + deltaSec).toFixed(4))));
  if (Math.abs(next - prev) < 1e-6) return false;
  model.setAudioClipMix(live, { [field]: next });
  if (onCommit) onCommit();
  else commitAudioMixEdit(editor);
  return true;
}

export function startAudioMixDrag({
  event,
  clip,
  kind,
  clipEl,
  clipDuration,
  isDisabled,
  getFallbackWidth,
  target,
  listenerTarget,
  onSelect,
  onSyncInput,
  onCommit,
  onDragStart,
  onDragEnd,
}) {
  if (isDisabled?.()) return;
  if (event.button !== 0) return;
  event.stopPropagation?.();
  event.preventDefault?.();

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
  const clipHeight = Number.isFinite(rect.height) && rect.height > 4 ? rect.height : 44;
  const fallbackWidth = Number(getFallbackWidth?.(dur)) || 200;
  const clipWidth = Number.isFinite(rect.width) && rect.width > 4 ? rect.width : Math.max(20, fallbackWidth);

  const restore = () => {
    updateMixOverlay(clipEl, dur, beforeGain, beforeFadeIn, beforeFadeOut);
    onSyncInput?.(clip.slot, 'gain_db', beforeGain);
    onSyncInput?.(clip.slot, 'fade_in_sec', beforeFadeIn);
    onSyncInput?.(clip.slot, 'fade_out_sec', beforeFadeOut);
  };

  let abort = null;
  const cancel = () => abort?.();
  abort = bindPointerDrag({
    target: target ?? event.currentTarget ?? clipEl,
    listenerTarget: listenerTarget ?? globalThis.window,
    event,
    dragThresholdPx: 0,
    onStart: (e) => {
      e?.preventDefault?.();
      onDragStart?.(cancel);
      onSelect?.(clip.slot);
    },
    onMove: (_e, { dx, dy }) => {
      if (kind === 'gain') {
        const deltaDb = -(dy / clipHeight) * (model.AUDIO_GAIN_MAX_DB - model.AUDIO_GAIN_MIN_DB);
        const raw = Math.max(model.AUDIO_GAIN_MIN_DB, Math.min(model.AUDIO_GAIN_MAX_DB, beforeGain + deltaDb));
        nextGain = Math.round(raw * 2) / 2;
        updateMixOverlay(clipEl, dur, nextGain, beforeFadeIn, beforeFadeOut);
        onSyncInput?.(clip.slot, 'gain_db', nextGain);
      } else if (kind === 'fade-in') {
        const deltaSec = (dx / clipWidth) * dur;
        const maxIn = Math.max(0, dur - beforeFadeOut);
        nextFadeIn = Math.max(0, Math.min(maxIn, Number((beforeFadeIn + deltaSec).toFixed(3))));
        updateMixOverlay(clipEl, dur, beforeGain, nextFadeIn, beforeFadeOut);
        onSyncInput?.(clip.slot, 'fade_in_sec', nextFadeIn);
      } else if (kind === 'fade-out') {
        const deltaSec = (-dx / clipWidth) * dur;
        const maxOut = Math.max(0, dur - beforeFadeIn);
        nextFadeOut = Math.max(0, Math.min(maxOut, Number((beforeFadeOut + deltaSec).toFixed(3))));
        updateMixOverlay(clipEl, dur, beforeGain, beforeFadeIn, nextFadeOut);
        onSyncInput?.(clip.slot, 'fade_out_sec', nextFadeOut);
      }
    },
    onEnd: (_e, { dragged }) => {
      onDragEnd?.();
      if (!dragged) return;
      if (clipEl) {
        clipEl._suppressNextAudioClick = true;
        setTimeout(() => { if (clipEl) clipEl._suppressNextAudioClick = false; }, 0);
      }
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
        onCommit?.();
      } else {
        restore();
      }
    },
    onCancel: () => {
      onDragEnd?.();
      restore();
    },
  });
  return abort;
}

export function attachAudioMixOverlay({
  clipEl,
  recording,
  clipDuration,
  handleKeyPrefix = 'audio',
  isDisabled,
  getClip,
  getFallbackWidth,
  dragTarget,
  listenerTarget,
  onSelect,
  onSyncInput,
  onCommit,
  onNudgeGain,
  onNudgeFade,
  onDragStart,
  onDragEnd,
}) {
  const slot = recording.slot;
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

  const startDrag = (event, kind) => startAudioMixDrag({
    event,
    clip: recording,
    kind,
    clipEl,
    clipDuration,
    isDisabled,
    getFallbackWidth,
    target: dragTarget ?? event.currentTarget,
    listenerTarget,
    onSelect,
    onSyncInput,
    onCommit,
    onDragStart,
    onDragEnd,
  });

  const gainBar = createNode('div', 'h3ct-audio-gain-bar');
  gainBar.dataset.audioSlot = slot;
  gainBar.dataset.mixHandle = 'gain';
  gainBar.title = `Drag vertically or use Arrow keys to adjust @${slot} gain (${gainDb >= 0 ? '+' : ''}${gainDb.toFixed(1)} dB)`;
  gainBar.addEventListener('pointerdown', (event) => startDrag(event, 'gain'));
  attachAccessibleSlider(gainBar, {
    handleKey: `${handleKeyPrefix}-gain-${slot}`,
    label: `Audio @${slot} gain`,
    orientation: 'vertical',
    hintKind: 'audioGain',
    isDisabled,
    getMin: () => model.AUDIO_GAIN_MIN_DB,
    getMax: () => model.AUDIO_GAIN_MAX_DB,
    getValue: () => {
      const live = getClip?.(slot) ?? recording;
      return Number.isFinite(Number(live?.gain_db)) ? Number(live.gain_db) : 0;
    },
    step: 1,
    coarseStep: 6,
    formatValue: (v) => `${v >= 0 ? '+' : ''}${Number(v).toFixed(1)} dB`,
    onStep: (deltaDb) => onNudgeGain?.(slot, deltaDb),
  });

  const resolveFadeDuration = (live) => {
    const segDur = Number.isFinite(Number(clipDuration)) && Number(clipDuration) > 0 ? Number(clipDuration) : 0;
    if (live?.box_windows && segDur > 0) return segDur;
    const liveDur = Number(live?.duration);
    if (Number.isFinite(liveDur) && liveDur > 0) return liveDur;
    return segDur;
  };

  const fadeInHandle = createNode('div', 'h3ct-audio-fade-handle fade-in');
  fadeInHandle.dataset.audioSlot = slot;
  fadeInHandle.dataset.mixHandle = 'fade-in';
  fadeInHandle.title = `Drag or use Arrow keys to adjust @${slot} fade-in (${fadeInSec.toFixed(2)} s)`;
  fadeInHandle.addEventListener('pointerdown', (event) => startDrag(event, 'fade-in'));
  attachAccessibleSlider(fadeInHandle, {
    handleKey: `${handleKeyPrefix}-fade-in-${slot}`,
    label: `Audio @${slot} fade in`,
    hintKind: 'audioFade',
    isDisabled,
    getMin: () => 0,
    getMax: () => {
      const live = getClip?.(slot) ?? recording;
      if (!live) return 0;
      const dur = resolveFadeDuration(live);
      const fout = Number(live.fade_out_sec) || 0;
      return Math.max(0, Math.round(Math.max(0, dur - fout) * 10));
    },
    getValue: () => {
      const live = getClip?.(slot) ?? recording;
      return Math.max(0, Math.round((Number(live?.fade_in_sec) || 0) * 10));
    },
    step: 1,
    coarseStep: 10,
    formatValue: (v) => `Fade in ${(Number(v) / 10).toFixed(1)}s`,
    onStep: (deltaTenths) => {
      const live = getClip?.(slot) ?? recording;
      onNudgeFade?.(slot, 'fade_in_sec', deltaTenths / 10, resolveFadeDuration(live));
    },
  });

  const fadeOutHandle = createNode('div', 'h3ct-audio-fade-handle fade-out');
  fadeOutHandle.dataset.audioSlot = slot;
  fadeOutHandle.dataset.mixHandle = 'fade-out';
  fadeOutHandle.title = `Drag or use Arrow keys to adjust @${slot} fade-out (${fadeOutSec.toFixed(2)} s)`;
  fadeOutHandle.addEventListener('pointerdown', (event) => startDrag(event, 'fade-out'));
  attachAccessibleSlider(fadeOutHandle, {
    handleKey: `${handleKeyPrefix}-fade-out-${slot}`,
    label: `Audio @${slot} fade out`,
    hintKind: 'audioFade',
    isDisabled,
    getMin: () => 0,
    getMax: () => {
      const live = getClip?.(slot) ?? recording;
      if (!live) return 0;
      const dur = resolveFadeDuration(live);
      const fin = Number(live.fade_in_sec) || 0;
      return Math.max(0, Math.round(Math.max(0, dur - fin) * 10));
    },
    getValue: () => {
      const live = getClip?.(slot) ?? recording;
      return Math.max(0, Math.round((Number(live?.fade_out_sec) || 0) * 10));
    },
    step: 1,
    coarseStep: 10,
    formatValue: (v) => `Fade out ${(Number(v) / 10).toFixed(1)}s`,
    onStep: (deltaTenths) => {
      const live = getClip?.(slot) ?? recording;
      onNudgeFade?.(slot, 'fade_out_sec', deltaTenths / 10, resolveFadeDuration(live));
    },
  });

  clipEl._mixOverlay = {
    svg: mixSvg,
    fadeInPoly,
    fadeOutPoly,
    gainCurve,
    gainBar,
    fadeInHandle,
    fadeOutHandle,
  };
  updateMixOverlay(clipEl, clipDuration, gainDb, fadeInSec, fadeOutSec);

  return { svg: mixSvg, gainBar, fadeInHandle, fadeOutHandle, gainDb, fadeInSec, fadeOutSec };
}
