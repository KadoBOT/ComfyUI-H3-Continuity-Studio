import * as model from './h3c_timeline_model.mjs?v=233df52ef698';
import {attachAccessibleSlider} from './h3c_accessible_handle.mjs?v=623d7a13445c';
import {bindPointerDrag} from './h3c_timeline_interactions.mjs?v=1666ee5b8f27';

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

export function evaluateKeyframeDb(kfs, localSec, fallbackGainDb = 0) {
  if (!Array.isArray(kfs) || kfs.length === 0) return Number.isFinite(Number(fallbackGainDb)) ? Number(fallbackGainDb) : 0;
  const t = Number.isFinite(Number(localSec)) ? Number(localSec) : 0;
  if (kfs.length === 1 || t <= kfs[0].t_sec) return kfs[0].gain_db;
  if (t >= kfs[kfs.length - 1].t_sec) return kfs[kfs.length - 1].gain_db;
  for (let i = 0; i < kfs.length - 1; i += 1) {
    const a = kfs[i];
    const b = kfs[i + 1];
    if (t <= b.t_sec) {
      const dt = b.t_sec - a.t_sec;
      if (dt <= 1e-12) return b.gain_db;
      return a.gain_db + (b.gain_db - a.gain_db) * ((t - a.t_sec) / dt);
    }
  }
  return kfs[kfs.length - 1].gain_db;
}

export function updateMixOverlay(clipEl, clipDuration, gainDb, fadeInSec, fadeOutSec, volumeKeyframes = null) {
  if (!clipEl) return;
  const dur = Number.isFinite(Number(clipDuration)) && Number(clipDuration) > 0 ? Number(clipDuration) : 0;
  const { fade_in_sec: fin, fade_out_sec: fout } = model.clampAudioFades(fadeInSec, fadeOutSec, dur);
  const yPct = gainDbToPercent(gainDb);
  const inPct = dur > 0 ? Math.max(0, Math.min(100, (fin / dur) * 100)) : 0;
  const outPct = dur > 0 ? Math.max(0, Math.min(100, (fout / dur) * 100)) : 0;
  const outX = Math.max(inPct, 100 - outPct);
  const rawKfs = Array.isArray(volumeKeyframes) ? volumeKeyframes : null;
  const kfs = rawKfs && rawKfs.length > 0 ? model.normalizeVolumeKeyframes(rawKfs, dur > 0 ? dur : null) : [];

  const refs = clipEl._mixOverlay;
  if (!refs) return;
  if (refs.fadeInPoly) {
    refs.fadeInPoly.setAttribute('points', inPct > 0 ? `0,0 ${inPct.toFixed(2)},0 0,100` : '0,0 0,0 0,0');
  }
  if (refs.fadeOutPoly) {
    refs.fadeOutPoly.setAttribute('points', outPct > 0 ? `${outX.toFixed(2)},0 100,0 100,100` : '100,0 100,0 100,0');
  }
  if (refs.gainCurve) {
    if (kfs.length > 0 && dur > 0) {
      const xVals = [0];
      if (inPct > 0) xVals.push(inPct);
      for (const kf of kfs) {
        xVals.push(Math.max(0, Math.min(100, (kf.t_sec / dur) * 100)));
      }
      if (outPct > 0) xVals.push(outX);
      xVals.push(100);
      xVals.sort((a, b) => a - b);
      const pts = [];
      for (const x of xVals) {
        if (pts.length > 0 && Math.abs(x - pts[pts.length - 1].x) < 1e-4) continue;
        const localT = (x / 100) * dur;
        const db = evaluateKeyframeDb(kfs, localT, gainDb);
        let y = gainDbToPercent(db);
        if (inPct > 0 && x < inPct) {
          y = x <= 1e-4 ? 100 : 100 - (100 - y) * (x / inPct);
        }
        if (outPct > 0 && x > outX) {
          y = x >= 100 - 1e-4 ? 100 : 100 - (100 - y) * ((100 - x) / outPct);
        }
        pts.push({ x, y });
      }
      refs.gainCurve.setAttribute(
        'points',
        pts.map((p) => `${p.x.toFixed(2)},${p.y.toFixed(2)}`).join(' '),
      );
    } else {
      const startY = inPct > 0 ? 100 : yPct;
      const endY = outPct > 0 ? 100 : yPct;
      refs.gainCurve.setAttribute(
        'points',
        `0,${startY.toFixed(2)} ${inPct.toFixed(2)},${yPct.toFixed(2)} ${outX.toFixed(2)},${yPct.toFixed(2)} 100,${endY.toFixed(2)}`,
      );
    }
  }
  if (refs.gainBar?.style) {
    refs.gainBar.style.top = `clamp(12px, ${yPct.toFixed(2)}%, calc(100% - 12px))`;
    if (refs.gainBar.dataset) refs.gainBar.dataset.hasKeyframes = kfs.length > 0 ? '1' : '0';
  }
  if (Array.isArray(refs.keyframeNodes) && rawKfs && refs.keyframeNodes.length === rawKfs.length && dur > 0) {
    for (let i = 0; i < rawKfs.length; i += 1) {
      const kf = rawKfs[i];
      const kfNode = refs.keyframeNodes[i];
      if (!kf || !kfNode?.style) continue;
      const xPct = Math.max(0, Math.min(100, (Number(kf.t_sec) / dur) * 100));
      const kfYPct = gainDbToPercent(kf.gain_db);
      kfNode.style.left = `${xPct.toFixed(2)}%`;
      kfNode.style.top = `clamp(12px, ${kfYPct.toFixed(2)}%, calc(100% - 12px))`;
      kfNode.title = `${Number(kf.t_sec).toFixed(2)} s · ${Number(kf.gain_db) >= 0 ? '+' : ''}${Number(kf.gain_db).toFixed(1)} dB (drag to move, double-click or Delete to remove)`;
    }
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

export function addAudioClipKeyframe(editor, slot, tSec, gainDb, { onCommit, maxDuration } = {}) {
  if (!editor || isEditorReadOnly(editor)) return false;
  const live = (editor.state?.audio_clips ?? []).find((c) => c.slot === slot);
  if (!live) return false;
  const dur = Number.isFinite(Number(maxDuration)) && Number(maxDuration) > 0
    ? Number(maxDuration)
    : (Number.isFinite(Number(live.duration)) ? Number(live.duration) : 0);
  const clampedT = dur > 0 ? Math.max(0, Math.min(dur, Number(tSec) || 0)) : Math.max(0, Number(tSec) || 0);
  const clampedDb = Math.max(model.AUDIO_GAIN_MIN_DB, Math.min(model.AUDIO_GAIN_MAX_DB, Number(gainDb) || 0));
  const existing = Array.isArray(live.volume_keyframes) ? live.volume_keyframes.map((k) => ({ ...k })) : [];
  existing.push({ t_sec: Number(clampedT.toFixed(4)), gain_db: Number(clampedDb.toFixed(3)) });
  model.setAudioClipMix(live, { volume_keyframes: existing });
  if (onCommit) onCommit();
  else commitAudioMixEdit(editor);
  return true;
}

export function removeAudioClipKeyframe(editor, slot, index, { onCommit } = {}) {
  if (!editor || isEditorReadOnly(editor)) return false;
  const live = (editor.state?.audio_clips ?? []).find((c) => c.slot === slot);
  if (!live || !Array.isArray(live.volume_keyframes)) return false;
  if (index < 0 || index >= live.volume_keyframes.length) return false;
  const next = live.volume_keyframes.filter((_, i) => i !== index).map((k) => ({ ...k }));
  model.setAudioClipMix(live, { volume_keyframes: next });
  if (onCommit) onCommit();
  else commitAudioMixEdit(editor);
  return true;
}

export function nudgeAudioClipKeyframeGain(editor, slot, index, deltaDb, { onCommit } = {}) {
  if (!editor || isEditorReadOnly(editor) || !deltaDb) return false;
  const live = (editor.state?.audio_clips ?? []).find((c) => c.slot === slot);
  if (!live || !Array.isArray(live.volume_keyframes)) return false;
  if (index < 0 || index >= live.volume_keyframes.length) return false;
  const prev = Number.isFinite(Number(live.volume_keyframes[index]?.gain_db)) ? Number(live.volume_keyframes[index].gain_db) : 0;
  const nextDb = Math.max(model.AUDIO_GAIN_MIN_DB, Math.min(model.AUDIO_GAIN_MAX_DB, Number((prev + deltaDb).toFixed(3))));
  if (Math.abs(nextDb - prev) < 1e-6) return false;
  const next = live.volume_keyframes.map((k, i) => (i === index ? { ...k, gain_db: nextDb } : { ...k }));
  model.setAudioClipMix(live, { volume_keyframes: next });
  if (onCommit) onCommit();
  else commitAudioMixEdit(editor);
  return true;
}

export function clearAudioClipKeyframes(editor, slot, { onCommit } = {}) {
  if (!editor || isEditorReadOnly(editor)) return false;
  const live = (editor.state?.audio_clips ?? []).find((c) => c.slot === slot);
  if (!live || !Array.isArray(live.volume_keyframes) || live.volume_keyframes.length === 0) return false;
  model.setAudioClipMix(live, { volume_keyframes: [] });
  if (onCommit) onCommit();
  else commitAudioMixEdit(editor);
  return true;
}

export function startKeyframeDrag({
  event,
  clip,
  kfIndex,
  clipEl,
  clipDuration,
  isDisabled,
  getFallbackWidth,
  target,
  listenerTarget,
  onSelect,
  onCommit,
  onDragStart,
  onDragEnd,
}) {
  if (isDisabled?.()) return;
  if (event.button !== 0) return;
  if (!Array.isArray(clip?.volume_keyframes) || kfIndex < 0 || kfIndex >= clip.volume_keyframes.length) return;
  event.stopPropagation?.();
  event.preventDefault?.();

  const dur = Number.isFinite(Number(clipDuration)) && Number(clipDuration) > 0
    ? Number(clipDuration)
    : (Number(clip.duration) || 0);
  const beforeGain = Number.isFinite(Number(clip.gain_db)) ? Number(clip.gain_db) : 0;
  const beforeFadeIn = Number.isFinite(Number(clip.fade_in_sec)) && Number(clip.fade_in_sec) > 0 ? Number(clip.fade_in_sec) : 0;
  const beforeFadeOut = Number.isFinite(Number(clip.fade_out_sec)) && Number(clip.fade_out_sec) > 0 ? Number(clip.fade_out_sec) : 0;
  const beforeKfs = clip.volume_keyframes.map((k) => ({ t_sec: Number(k.t_sec) || 0, gain_db: Number(k.gain_db) || 0 }));
  const beforePt = { ...beforeKfs[kfIndex] };
  let draftKfs = beforeKfs.map((k) => ({ ...k }));

  const rect = clipEl?.getBoundingClientRect?.() ?? {};
  const clipHeight = Number.isFinite(rect.height) && rect.height > 4 ? rect.height : 44;
  const fallbackWidth = Number(getFallbackWidth?.(dur)) || 200;
  const clipWidth = Number.isFinite(rect.width) && rect.width > 4 ? rect.width : Math.max(20, fallbackWidth);

  const restore = () => {
    updateMixOverlay(clipEl, dur, beforeGain, beforeFadeIn, beforeFadeOut, beforeKfs);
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
      const deltaT = dur > 0 ? (dx / clipWidth) * dur : 0;
      const nextT = Math.max(0, Math.min(dur, Number((beforePt.t_sec + deltaT).toFixed(3))));
      const deltaDb = -(dy / clipHeight) * (model.AUDIO_GAIN_MAX_DB - model.AUDIO_GAIN_MIN_DB);
      const rawDb = Math.max(model.AUDIO_GAIN_MIN_DB, Math.min(model.AUDIO_GAIN_MAX_DB, beforePt.gain_db + deltaDb));
      const nextDb = Math.round(rawDb * 2) / 2;
      draftKfs = beforeKfs.map((k, idx) => (idx === kfIndex ? { t_sec: nextT, gain_db: nextDb } : { ...k }));
      updateMixOverlay(clipEl, dur, beforeGain, beforeFadeIn, beforeFadeOut, draftKfs);
    },
    onEnd: (_e, { dragged }) => {
      onDragEnd?.();
      if (!dragged) return;
      if (clipEl) {
        clipEl._suppressNextAudioClick = true;
        setTimeout(() => { if (clipEl) clipEl._suppressNextAudioClick = false; }, 0);
      }
      const nextPt = draftKfs[kfIndex];
      const changed = Math.abs(nextPt.t_sec - beforePt.t_sec) > 1e-6 || Math.abs(nextPt.gain_db - beforePt.gain_db) > 1e-6;
      if (changed) {
        model.setAudioClipMix(clip, { volume_keyframes: draftKfs });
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
  const beforeKfs = Array.isArray(clip.volume_keyframes) && clip.volume_keyframes.length > 0 ? clip.volume_keyframes : null;
  let nextGain = beforeGain;
  let nextFadeIn = beforeFadeIn;
  let nextFadeOut = beforeFadeOut;

  const rect = clipEl?.getBoundingClientRect?.() ?? {};
  const clipHeight = Number.isFinite(rect.height) && rect.height > 4 ? rect.height : 44;
  const fallbackWidth = Number(getFallbackWidth?.(dur)) || 200;
  const clipWidth = Number.isFinite(rect.width) && rect.width > 4 ? rect.width : Math.max(20, fallbackWidth);

  const restore = () => {
    updateMixOverlay(clipEl, dur, beforeGain, beforeFadeIn, beforeFadeOut, beforeKfs);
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
        updateMixOverlay(clipEl, dur, nextGain, beforeFadeIn, beforeFadeOut, beforeKfs);
        onSyncInput?.(clip.slot, 'gain_db', nextGain);
      } else if (kind === 'fade-in') {
        const deltaSec = (dx / clipWidth) * dur;
        const maxIn = Math.max(0, dur - beforeFadeOut);
        nextFadeIn = Math.max(0, Math.min(maxIn, Number((beforeFadeIn + deltaSec).toFixed(3))));
        updateMixOverlay(clipEl, dur, beforeGain, nextFadeIn, beforeFadeOut, beforeKfs);
        onSyncInput?.(clip.slot, 'fade_in_sec', nextFadeIn);
      } else if (kind === 'fade-out') {
        const deltaSec = (-dx / clipWidth) * dur;
        const maxOut = Math.max(0, dur - beforeFadeIn);
        nextFadeOut = Math.max(0, Math.min(maxOut, Number((beforeFadeOut + deltaSec).toFixed(3))));
        updateMixOverlay(clipEl, dur, beforeGain, beforeFadeIn, nextFadeOut, beforeKfs);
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
  const dur = Number.isFinite(Number(clipDuration)) && Number(clipDuration) > 0 ? Number(clipDuration) : (Number(recording.duration) || 0);
  const volumeKeyframes = Array.isArray(recording.volume_keyframes) && recording.volume_keyframes.length > 0
    ? model.normalizeVolumeKeyframes(recording.volume_keyframes, dur > 0 ? dur : null)
    : [];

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

  const handleAltAddKeyframe = (event) => {
    if (!event?.altKey || event.button !== 0 || isDisabled?.()) return false;
    if (event.target?.closest?.('.h3ct-audio-kf-node, .h3ct-audio-fade-handle, .h3ct-audio-handle, .h3cet-audio-handle')) return false;
    const live = getClip?.(slot) ?? recording;
    if (!live || dur <= 0) return false;
    event.stopPropagation?.();
    event.preventDefault?.();
    const rect = clipEl?.getBoundingClientRect?.() ?? {};
    const fallbackWidth = Number(getFallbackWidth?.(dur)) || 200;
    const width = Number.isFinite(rect.width) && rect.width > 4 ? rect.width : Math.max(20, fallbackWidth);
    const left = Number.isFinite(rect.left) ? rect.left : 0;
    const relX = Number.isFinite(Number(event.clientX)) ? (event.clientX - left) / width : 0.5;
    const tSec = Math.max(0, Math.min(dur, Number((relX * dur).toFixed(3))));
    let nextDb = Number.isFinite(Number(live.gain_db)) ? Number(live.gain_db) : 0;
    if (Number.isFinite(rect.height) && rect.height > 4 && Number.isFinite(Number(event.clientY))) {
      const top = Number.isFinite(rect.top) ? rect.top : 0;
      const pct = Math.max(0, Math.min(100, ((event.clientY - top) / rect.height) * 100));
      nextDb = Math.round(percentToGainDb(pct) * 2) / 2;
    }
    const existing = Array.isArray(live.volume_keyframes) ? live.volume_keyframes.map((k) => ({ ...k })) : [];
    existing.push({ t_sec: tSec, gain_db: nextDb });
    model.setAudioClipMix(live, { volume_keyframes: existing });
    if (clipEl) {
      clipEl._suppressNextAudioClick = true;
      setTimeout(() => { if (clipEl) clipEl._suppressNextAudioClick = false; }, 0);
    }
    onSelect?.(slot);
    onCommit?.();
    return true;
  };

  if (clipEl?.addEventListener) {
    clipEl.addEventListener('pointerdown', (event) => {
      if (event.altKey) handleAltAddKeyframe(event);
    });
  }

  const startDrag = (event, kind) => {
    if (event.altKey && kind === 'gain') {
      handleAltAddKeyframe(event);
      return;
    }
    return startAudioMixDrag({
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
  };

  const gainBar = createNode('div', 'h3ct-audio-gain-bar');
  gainBar.dataset.audioSlot = slot;
  gainBar.dataset.mixHandle = 'gain';
  gainBar.title = `Drag vertically or use Arrow keys to adjust @${slot} gain (${gainDb >= 0 ? '+' : ''}${gainDb.toFixed(1)} dB); Alt/Option-click to add volume keyframe`;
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

  const keyframeLayer = createNode('div', 'h3ct-audio-kf-layer');
  keyframeLayer.dataset.audioSlot = slot;
  const keyframeNodes = [];
  for (let kfIdx = 0; kfIdx < volumeKeyframes.length; kfIdx += 1) {
    const kf = volumeKeyframes[kfIdx];
    const kfNode = createNode('div', 'h3ct-audio-kf-node');
    kfNode.dataset.audioSlot = slot;
    kfNode.dataset.mixHandle = 'keyframe';
    kfNode.dataset.kfIndex = String(kfIdx);
    const removeThisKf = () => {
      if (isDisabled?.()) return;
      const live = getClip?.(slot) ?? recording;
      if (!live || !Array.isArray(live.volume_keyframes) || kfIdx >= live.volume_keyframes.length) return;
      const next = live.volume_keyframes.filter((_, i) => i !== kfIdx).map((k) => ({ ...k }));
      model.setAudioClipMix(live, { volume_keyframes: next });
      onCommit?.();
    };
    kfNode.addEventListener('pointerdown', (event) => startKeyframeDrag({
      event,
      clip: getClip?.(slot) ?? recording,
      kfIndex: kfIdx,
      clipEl,
      clipDuration,
      isDisabled,
      getFallbackWidth,
      target: dragTarget ?? event.currentTarget,
      listenerTarget,
      onSelect,
      onCommit,
      onDragStart,
      onDragEnd,
    }));
    kfNode.addEventListener('dblclick', (event) => {
      event.stopPropagation?.();
      event.preventDefault?.();
      removeThisKf();
    });
    kfNode.addEventListener('keydown', (event) => {
      if (event.defaultPrevented) return;
      if ((event.key === 'Delete' || event.key === 'Backspace') && !event.ctrlKey && !event.metaKey && !event.altKey) {
        event.preventDefault();
        event.stopPropagation();
        removeThisKf();
      }
    });
    attachAccessibleSlider(kfNode, {
      handleKey: `${handleKeyPrefix}-kf-${slot}-${kfIdx}`,
      label: `Audio @${slot} volume keyframe ${kfIdx + 1} at ${kf.t_sec.toFixed(2)}s`,
      orientation: 'vertical',
      hintKind: 'audioKeyframe',
      isDisabled,
      getMin: () => model.AUDIO_GAIN_MIN_DB,
      getMax: () => model.AUDIO_GAIN_MAX_DB,
      getValue: () => {
        const live = getClip?.(slot) ?? recording;
        const cur = live?.volume_keyframes?.[kfIdx];
        return Number.isFinite(Number(cur?.gain_db)) ? Number(cur.gain_db) : 0;
      },
      step: 1,
      coarseStep: 6,
      formatValue: (v) => {
        const live = getClip?.(slot) ?? recording;
        const curT = Number(live?.volume_keyframes?.[kfIdx]?.t_sec ?? kf.t_sec);
        return `${curT.toFixed(2)}s · ${v >= 0 ? '+' : ''}${Number(v).toFixed(1)} dB`;
      },
      onStep: (deltaDb) => {
        if (isDisabled?.() || !deltaDb) return;
        const live = getClip?.(slot) ?? recording;
        if (!live || !Array.isArray(live.volume_keyframes) || kfIdx >= live.volume_keyframes.length) return;
        const prev = Number.isFinite(Number(live.volume_keyframes[kfIdx].gain_db)) ? Number(live.volume_keyframes[kfIdx].gain_db) : 0;
        const nextDb = Math.max(model.AUDIO_GAIN_MIN_DB, Math.min(model.AUDIO_GAIN_MAX_DB, Number((prev + deltaDb).toFixed(3))));
        if (Math.abs(nextDb - prev) < 1e-6) return;
        const next = live.volume_keyframes.map((k, i) => (i === kfIdx ? { ...k, gain_db: nextDb } : { ...k }));
        model.setAudioClipMix(live, { volume_keyframes: next });
        onCommit?.();
      },
    });
    keyframeNodes.push(kfNode);
    keyframeLayer.append(kfNode);
  }

  clipEl._mixOverlay = {
    svg: mixSvg,
    fadeInPoly,
    fadeOutPoly,
    gainCurve,
    gainBar,
    fadeInHandle,
    fadeOutHandle,
    keyframeLayer,
    keyframeNodes,
  };
  updateMixOverlay(clipEl, clipDuration, gainDb, fadeInSec, fadeOutSec, volumeKeyframes);

  return { svg: mixSvg, gainBar, fadeInHandle, fadeOutHandle, keyframeLayer, gainDb, fadeInSec, fadeOutSec, volumeKeyframes };
}
