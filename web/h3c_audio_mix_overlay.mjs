import * as model from './h3c_timeline_model.mjs?v=fd59ea4524fd';
import * as tracks from './h3c_tracks.mjs?v=f03e4eec6bae';
import {icon} from './h3c_icons.mjs?v=16b364896c84';
import {attachAccessibleSlider, closeHandleStepper, getActiveHandleStepper} from './h3c_accessible_handle.mjs?v=623d7a13445c';
import {bindPointerDrag} from './h3c_timeline_interactions.mjs?v=3587f3a43521';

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

export function evaluateKeyframeDb(kfs, localSec, fallbackGainDb = 0, { side = 'right' } = {}) {
  if (!Array.isArray(kfs) || kfs.length === 0) return Number.isFinite(Number(fallbackGainDb)) ? Number(fallbackGainDb) : 0;
  const t = Number.isFinite(Number(localSec)) ? Number(localSec) : 0;
  if (side === 'left') {
    if (kfs.length === 1 || t <= kfs[0].t_sec) return kfs[0].gain_db;
    if (t > kfs[kfs.length - 1].t_sec) return kfs[kfs.length - 1].gain_db;
    let lo = 0;
    let hi = kfs.length - 1;
    while (lo + 1 < hi) {
      const mid = (lo + hi) >> 1;
      if (kfs[mid].t_sec < t) lo = mid;
      else hi = mid;
    }
    const a = kfs[lo];
    const b = kfs[hi];
    const dt = b.t_sec - a.t_sec;
    if (dt <= 1e-12) return a.gain_db;
    return a.gain_db + (b.gain_db - a.gain_db) * ((t - a.t_sec) / dt);
  }
  if (kfs.length === 1 || t < kfs[0].t_sec) return kfs[0].gain_db;
  if (t >= kfs[kfs.length - 1].t_sec) return kfs[kfs.length - 1].gain_db;
  let lo = 0;
  let hi = kfs.length - 1;
  while (lo + 1 < hi) {
    const mid = (lo + hi) >> 1;
    if (kfs[mid].t_sec <= t) lo = mid;
    else hi = mid;
  }
  const a = kfs[lo];
  const b = kfs[hi];
  const dt = b.t_sec - a.t_sec;
  if (dt <= 1e-12) return b.gain_db;
  return a.gain_db + (b.gain_db - a.gain_db) * ((t - a.t_sec) / dt);
}

export function updateMixOverlay(
  clipEl,
  clipDuration,
  gainDb,
  fadeInSec,
  fadeOutSec,
  volumeKeyframes = null,
  {
    segmentOffsetSec = 0,
    totalDurationSec = null,
    keyframeOffsetSec = null,
    keyframeDurationSec = null,
    reverse = false,
  } = {},
) {
  if (!clipEl) return;
  const segDur = Number.isFinite(Number(clipDuration)) && Number(clipDuration) > 0 ? Number(clipDuration) : 0;
  const segStart = Math.max(0, Number.isFinite(Number(segmentOffsetSec)) ? Number(segmentOffsetSec) : 0);
  const segEnd = segStart + segDur;
  const fullDur = Number.isFinite(Number(totalDurationSec)) && Number(totalDurationSec) > 0
    ? Math.max(segEnd, Number(totalDurationSec))
    : Math.max(segEnd, segDur);
  const kfStart = Math.max(
    0,
    keyframeOffsetSec != null && Number.isFinite(Number(keyframeOffsetSec)) ? Number(keyframeOffsetSec) : segStart,
  );
  const kfEnd = kfStart + segDur;
  const kfFullDur = Number.isFinite(Number(keyframeDurationSec)) && Number(keyframeDurationSec) > 0
    ? Number(keyframeDurationSec)
    : fullDur;
  const isRev = Boolean(reverse);
  const { fade_in_sec: fin, fade_out_sec: fout } = model.clampAudioFades(fadeInSec, fadeOutSec, fullDur);
  const yPct = gainDbToPercent(gainDb);
  const inPct = segDur > 0 && fin > segStart ? Math.max(0, Math.min(100, ((fin - segStart) / segDur) * 100)) : 0;
  const fadeOutStart = fullDur - fout;
  const outX = segDur > 0 && fout > 0 && segEnd > fadeOutStart
    ? Math.max(inPct, Math.min(100, ((fadeOutStart - segStart) / segDur) * 100))
    : 100;
  const outPct = 100 - outX;
  const rawKfs = Array.isArray(volumeKeyframes) ? volumeKeyframes : null;
  const kfs = rawKfs && rawKfs.length > 0 ? model.normalizeVolumeKeyframes(rawKfs, kfFullDur > 0 ? kfFullDur : null) : [];

  const refs = clipEl._mixOverlay;
  if (!refs) return;
  if (refs.fadeInPoly) {
    refs.fadeInPoly.setAttribute('points', inPct > 0 ? `0,0 ${inPct.toFixed(2)},0 0,100` : '0,0 0,0 0,0');
  }
  if (refs.fadeOutPoly) {
    refs.fadeOutPoly.setAttribute('points', outPct > 0 ? `${outX.toFixed(2)},0 100,0 100,100` : '100,0 100,0 100,0');
  }
  if (refs.gainCurve) {
    if (kfs.length > 0 && segDur > 0) {
      const tVals = [segStart, segEnd];
      if (fin > segStart && fin < segEnd) tVals.push(fin);
      if (fout > 0 && fadeOutStart > segStart && fadeOutStart < segEnd) tVals.push(fadeOutStart);
      for (const kf of kfs) {
        if (kf.t_sec >= kfStart - 1e-6 && kf.t_sec <= kfEnd + 1e-6) {
          const clampedKf = Math.max(kfStart, Math.min(kfEnd, kf.t_sec));
          const outT = isRev ? (segStart + (kfEnd - clampedKf)) : (segStart + (clampedKf - kfStart));
          tVals.push(Math.max(segStart, Math.min(segEnd, outT)));
        }
      }
      tVals.sort((a, b) => a - b);
      const applyFadeY = (outT, db) => {
        let y = gainDbToPercent(db);
        if (fin > 1e-9 && outT < fin) {
          y = outT <= 1e-6 ? 100 : 100 - (100 - y) * Math.max(0, Math.min(1, outT / fin));
        }
        if (fout > 1e-9 && outT > fadeOutStart) {
          y = outT >= fullDur - 1e-6 ? 100 : 100 - (100 - y) * Math.max(0, Math.min(1, (fullDur - outT) / fout));
        }
        return y;
      };
      const pts = [];
      let prevT = null;
      for (const outT of tVals) {
        if (prevT !== null && Math.abs(outT - prevT) < 1e-6) continue;
        prevT = outT;
        const x = Math.max(0, Math.min(100, ((outT - segStart) / segDur) * 100));
        const kfT = isRev ? (kfEnd - (outT - segStart)) : (kfStart + (outT - segStart));
        const dbLeft = evaluateKeyframeDb(kfs, kfT, gainDb, { side: isRev ? 'right' : 'left' });
        const dbRight = evaluateKeyframeDb(kfs, kfT, gainDb, { side: isRev ? 'left' : 'right' });
        if (Math.abs(dbRight - dbLeft) > 1e-4) {
          pts.push({ x, y: applyFadeY(outT, dbLeft) });
          pts.push({ x, y: applyFadeY(outT, dbRight) });
        } else {
          pts.push({ x, y: applyFadeY(outT, dbRight) });
        }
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
  if (refs.gainBar) {
    const hasKfs = kfs.length > 0;
    const wasHidden = refs.gainBar.hidden === true || refs.gainBar.dataset?.hasKeyframes === '1';
    if (refs.gainBar.style) {
      refs.gainBar.style.top = `clamp(12px, ${yPct.toFixed(2)}%, calc(100% - 12px))`;
    }
    if (refs.gainBar.dataset) refs.gainBar.dataset.hasKeyframes = hasKfs ? '1' : '0';
    refs.gainBar.hidden = hasKfs;
    if (hasKfs) {
      refs.gainBar.tabIndex = -1;
      refs.gainBar.setAttribute?.('aria-hidden', 'true');
      const gainHandleKey = refs.gainBar.dataset?.handleKey;
      if (!wasHidden && gainHandleKey && getActiveHandleStepper()?.dataset?.forHandle === gainHandleKey) {
        closeHandleStepper();
      }
    } else {
      const sliderDisabled = refs.gainBar.getAttribute?.('aria-disabled') === 'true';
      refs.gainBar.tabIndex = sliderDisabled ? -1 : 0;
      refs.gainBar.removeAttribute?.('aria-hidden');
    }
  }
  if (Array.isArray(refs.keyframeNodes) && rawKfs && segDur > 0) {
    for (let i = 0; i < refs.keyframeNodes.length; i += 1) {
      const kfNode = refs.keyframeNodes[i];
      const idx = Number.isInteger(Number(kfNode?.dataset?.kfIndex)) ? Number(kfNode.dataset.kfIndex) : i;
      const kf = rawKfs[idx];
      if (!kf || !kfNode?.style) continue;
      const kfT = Number(kf.t_sec);
      const xPct = isRev
        ? Math.max(0, Math.min(100, ((kfEnd - kfT) / segDur) * 100))
        : Math.max(0, Math.min(100, ((kfT - kfStart) / segDur) * 100));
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

export function applyAudioLaneMixClasses(targetEl, { muted = false, solo = false, anySolo = false, locked = false } = {}) {
  if (!targetEl?.classList) return;
  targetEl.classList.toggle('is-muted', muted === true);
  targetEl.classList.toggle('is-solo', solo === true);
  targetEl.classList.toggle('is-dimmed', anySolo === true && solo !== true);
  targetEl.classList.toggle('is-locked', locked === true);
}

export function createAudioLaneControls({
  slot,
  muted = false,
  solo = false,
  locked = false,
  disabled = false,
  keyframeDisabled = false,
  keyframeDisabledTitle = '',
  keyframeCount = 0,
  handleKeyPrefix = 'audio',
  onToggleMute,
  onToggleSolo,
  onToggleLock,
  onAddKeyframe,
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

  let lockBtn = null;
  if (typeof onToggleLock === 'function') {
    lockBtn = createNode('button', 'h3ct-audio-lane-btn h3ct-audio-lock');
    lockBtn.type = 'button';
    lockBtn.disabled = Boolean(disabled);
    lockBtn.dataset.audioSlot = slot;
    lockBtn.dataset.handleKey = `${handleKeyPrefix}-lock-${slot}`;
    lockBtn.classList.toggle('is-active', locked === true);
    lockBtn.setAttribute('aria-pressed', String(locked === true));
    lockBtn.setAttribute('aria-label', locked === true ? `Unlock @${slot} audio track` : `Lock @${slot} audio track`);
    lockBtn.title = locked === true ? `Unlock @${slot} track` : `Lock @${slot} track`;
    lockBtn.append(icon(locked === true ? 'lock' : 'unlock'));
    lockBtn.addEventListener('pointerdown', (event) => event.stopPropagation?.());
    lockBtn.addEventListener('click', (event) => {
      event.stopPropagation?.();
      onToggleLock(slot);
    });
  }

  const safeKfCount = Math.max(0, Number(keyframeCount) || 0);
  const atMaxKfs = safeKfCount >= model.AUDIO_VOLUME_KEYFRAMES_MAX;
  const kfBtn = createNode('button', 'h3ct-audio-lane-btn h3ct-audio-kf-add', '+◆');
  kfBtn.type = 'button';
  kfBtn.disabled = Boolean(disabled || keyframeDisabled || locked || atMaxKfs);
  kfBtn.dataset.audioSlot = slot;
  kfBtn.dataset.handleKey = `${handleKeyPrefix}-kf-add-${slot}`;
  kfBtn.dataset.kfCount = String(safeKfCount);
  kfBtn.setAttribute('aria-label', `Add volume keyframe at playhead on @${slot}`);
  kfBtn.title = locked
    ? `Unlock @${slot} track to add volume keyframes`
    : atMaxKfs
      ? `Maximum ${model.AUDIO_VOLUME_KEYFRAMES_MAX} volume keyframes reached on @${slot}`
      : keyframeDisabled && keyframeDisabledTitle
        ? keyframeDisabledTitle
        : `Add volume keyframe at playhead on @${slot} (or Alt/Option-click curve)`;
  kfBtn.addEventListener('pointerdown', (event) => event.stopPropagation?.());
  kfBtn.addEventListener('click', (event) => {
    event.stopPropagation?.();
    onAddKeyframe?.(slot);
  });

  if (lockBtn) controls.append(muteBtn, soloBtn, kfBtn, lockBtn);
  else controls.append(muteBtn, soloBtn, kfBtn);
  return { controls, muteBtn, soloBtn, kfBtn, lockBtn };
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

export function toggleAudioTrackLock(editor, slot, { onCommit } = {}) {
  if (!editor || isEditorReadOnly(editor)) return false;
  if (!tracks.enabled(editor.state)) tracks.enableTracks(editor.state);
  const live = (editor.state?.audio_clips ?? []).find((c) => c.slot === slot);
  if (!live?.track) return false;
  const nextLocked = !tracks.isTrackLocked(editor.state, live.track);
  tracks.setTrackLocked(editor.state, live.track, nextLocked);
  if (onCommit) onCommit();
  else commitAudioMixEdit(editor);
  return true;
}

export function nudgeAudioClipGain(editor, slot, deltaDb, { onCommit } = {}) {
  if (!editor || isEditorReadOnly(editor) || !deltaDb) return false;
  const live = (editor.state?.audio_clips ?? []).find((c) => c.slot === slot);
  if (!live) return false;
  if (Array.isArray(live.volume_keyframes) && live.volume_keyframes.length > 0) return false;
  if (tracks.isAudioClipOnLockedTrack(editor.state, live)) {
    editor.host?.showToast?.(tracks.trackLockedMessage(editor.state, live.track));
    return false;
  }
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
  if (tracks.isAudioClipOnLockedTrack(editor.state, live)) {
    editor.host?.showToast?.(tracks.trackLockedMessage(editor.state, live.track));
    return false;
  }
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

export function addAudioClipKeyframe(editor, slot, tSec, gainDb, { onCommit, maxDuration, highlightContainer } = {}) {
  if (!editor || isEditorReadOnly(editor)) return false;
  const live = (editor.state?.audio_clips ?? []).find((c) => c.slot === slot);
  if (!live) return false;
  if (tracks.isAudioClipOnLockedTrack(editor.state, live)) {
    editor.host?.showToast?.(tracks.trackLockedMessage(editor.state, live.track));
    return false;
  }
  const existing = Array.isArray(live.volume_keyframes) ? live.volume_keyframes.map((k) => ({ ...k })) : [];
  const dur = Number.isFinite(Number(maxDuration)) && Number(maxDuration) > 0
    ? Number(maxDuration)
    : (Number.isFinite(Number(live.duration)) ? Number(live.duration) : 0);
  const clampedT = dur > 0 ? Math.max(0, Math.min(dur, Number(tSec) || 0)) : Math.max(0, Number(tSec) || 0);
  const roundedT = Number(clampedT.toFixed(4));
  const safeT = Math.max(0, dur > 0 ? Math.min(dur, roundedT) : roundedT);
  const eps = model.AUDIO_VOLUME_KEYFRAME_EPSILON_SEC ?? 1e-4;
  const hasCoincident = existing.some((k) => Math.abs((Number(k?.t_sec) || 0) - safeT) <= eps + 1e-12);
  if (hasCoincident) {
    const container = highlightContainer
      ?? (editor.expandedTimeline?.active ? editor.expandedTimeline.audioTrack : editor.audioLanes?.lanes);
    if (container) {
      highlightAudioKeyframeNode(container, live, slot, { targetSec: safeT });
    }
    return false;
  }
  if (existing.length >= model.AUDIO_VOLUME_KEYFRAMES_MAX) return false;
  const clampedDb = Math.max(model.AUDIO_GAIN_MIN_DB, Math.min(model.AUDIO_GAIN_MAX_DB, Number(gainDb) || 0));
  existing.push({ t_sec: safeT, gain_db: Number(clampedDb.toFixed(3)) });
  model.setAudioClipMix(live, { volume_keyframes: existing });
  if (onCommit) onCommit();
  else commitAudioMixEdit(editor);
  return true;
}

const finiteOrNull = (v) => (v != null && v !== '' && Number.isFinite(Number(v)) ? Number(v) : null);

export function resolveAudioKeyframeLocalSec(
  live,
  { playheadFrame, clipStartSec, maxDuration, segments, clipSourceStartSec } = {},
) {
  const frame = finiteOrNull(playheadFrame) ?? 0;
  const playheadSec = frame / model.FPS;
  const clipStart = finiteOrNull(clipStartSec) ?? finiteOrNull(live?.start) ?? 0;
  const maxDur = finiteOrNull(maxDuration);
  const liveDur = finiteOrNull(live?.duration);
  const clipDur = (maxDur != null && maxDur > 0)
    ? maxDur
    : (liveDur != null && liveDur > 0 ? liveDur : 0);
  if (Array.isArray(segments)) {
    if (segments.length === 0) {
      return { clampedLocal: 0, clipDur, inRange: false };
    }
    const baseSrc = finiteOrNull(clipSourceStartSec) ?? finiteOrNull(live?.source_start) ?? 0;
    let matched = null;
    for (const seg of segments) {
      const sStart = finiteOrNull(seg?.start);
      const sDur = finiteOrNull(seg?.duration);
      if (sStart == null || sDur == null || sDur <= 0) continue;
      const sEnd = sStart + sDur;
      if (playheadSec >= sStart - 1e-6 && playheadSec < sEnd - 1e-9) {
        matched = seg;
        break;
      }
      if (!matched && playheadSec >= sStart - 1e-6 && playheadSec <= sEnd + 1e-6) {
        matched = seg;
      }
    }
    if (matched) {
      const sStart = Number(matched.start) || 0;
      const sDur = Number(matched.duration) || 0;
      const sSrc = finiteOrNull(matched.sourceStart) ?? baseSrc;
      const kfOffset = Math.max(0, sSrc - baseSrc);
      const elapsed = Math.max(0, Math.min(sDur, playheadSec - sStart));
      const rawLocal = matched.reverse === true ? kfOffset + (sDur - elapsed) : kfOffset + elapsed;
      const clampedLocal = clipDur > 0 ? Math.max(0, Math.min(clipDur, rawLocal)) : Math.max(0, rawLocal);
      return { clampedLocal, clipDur, inRange: frame >= -1e-6 };
    }
    const rawLocal = Math.max(0, playheadSec) - clipStart;
    const clampedLocal = clipDur > 0 ? Math.max(0, Math.min(clipDur, rawLocal)) : Math.max(0, rawLocal);
    return { clampedLocal, clipDur, inRange: false };
  }
  const inRange = frame >= -1e-6
    && playheadSec >= clipStart - 1e-6
    && (clipDur <= 0 || playheadSec <= clipStart + clipDur + 1e-6);
  const rawLocal = Math.max(0, playheadSec) - clipStart;
  const clampedLocal = clipDur > 0 ? Math.max(0, Math.min(clipDur, rawLocal)) : Math.max(0, rawLocal);
  return { clampedLocal, clipDur, inRange };
}

export function addAudioClipKeyframeAtPlayhead(
  editor,
  slot,
  { onCommit, playheadFrame, clipStartSec, maxDuration, segments, clipSourceStartSec, highlightContainer } = {},
) {
  if (!editor || isEditorReadOnly(editor)) return false;
  const live = (editor.state?.audio_clips ?? []).find((c) => c.slot === slot);
  if (!live) return false;
  const existing = Array.isArray(live.volume_keyframes) ? live.volume_keyframes : [];
  const frame = finiteOrNull(playheadFrame) ?? finiteOrNull(editor.playheadFrame) ?? 0;
  const { clampedLocal, clipDur, inRange } = resolveAudioKeyframeLocalSec(live, {
    playheadFrame: frame,
    clipStartSec,
    maxDuration,
    segments,
    clipSourceStartSec,
  });
  if (!inRange) return false;
  const baseGain = finiteOrNull(live.gain_db) ?? 0;
  const normalizedKfs = existing.length > 0
    ? model.normalizeVolumeKeyframes(existing, clipDur > 0 ? clipDur : null)
    : [];
  const gainDb = normalizedKfs.length > 0 ? evaluateKeyframeDb(normalizedKfs, clampedLocal, baseGain) : baseGain;
  return addAudioClipKeyframe(editor, slot, clampedLocal, gainDb, {
    onCommit,
    maxDuration: clipDur > 0 ? clipDur : undefined,
    highlightContainer,
  });
}

export function highlightAudioKeyframeNode(
  container,
  live,
  slot,
  { targetSec, playheadFrame, clipStartSec, maxDuration, segments, clipSourceStartSec, durationMs = 900 } = {},
) {
  if (!container?.querySelectorAll || !live) return null;
  const kfs = Array.isArray(live.volume_keyframes) ? live.volume_keyframes : [];
  if (!kfs.length) return null;
  const targetT = finiteOrNull(targetSec)
    ?? resolveAudioKeyframeLocalSec(live, { playheadFrame, clipStartSec, maxDuration, segments, clipSourceStartSec }).clampedLocal;
  let bestIdx = kfs.length - 1;
  let bestDist = Infinity;
  for (let i = 0; i < kfs.length; i += 1) {
    const dist = Math.abs((Number(kfs[i]?.t_sec) || 0) - targetT);
    if (dist <= bestDist) {
      bestDist = dist;
      bestIdx = i;
    }
  }
  const nodes = [...(container.querySelectorAll('.h3ct-audio-kf-node') ?? [])];
  const match = nodes.find((n) => n.dataset?.audioSlot === slot && Number(n.dataset?.kfIndex) === bestIdx);
  if (!match?.classList) return null;
  match.classList.add('is-highlight');
  setTimeout(() => { match.classList?.remove('is-highlight'); }, durationMs);
  return match;
}

export function removeAudioClipKeyframe(editor, slot, index, { onCommit } = {}) {
  if (!editor || isEditorReadOnly(editor)) return false;
  const live = (editor.state?.audio_clips ?? []).find((c) => c.slot === slot);
  if (!live || !Array.isArray(live.volume_keyframes)) return false;
  if (tracks.isAudioClipOnLockedTrack(editor.state, live)) {
    editor.host?.showToast?.(tracks.trackLockedMessage(editor.state, live.track));
    return false;
  }
  if (index < 0 || index >= live.volume_keyframes.length) return false;
  const next = live.volume_keyframes.filter((_, i) => i !== index).map((k) => ({ ...k }));
  model.setAudioClipMix(live, { volume_keyframes: next });
  closeHandleStepper();
  if (onCommit) onCommit();
  else commitAudioMixEdit(editor);
  return true;
}

export function nudgeAudioClipKeyframeGain(editor, slot, index, deltaDb, { onCommit } = {}) {
  if (!editor || isEditorReadOnly(editor) || !deltaDb) return false;
  const live = (editor.state?.audio_clips ?? []).find((c) => c.slot === slot);
  if (!live || !Array.isArray(live.volume_keyframes)) return false;
  if (tracks.isAudioClipOnLockedTrack(editor.state, live)) {
    editor.host?.showToast?.(tracks.trackLockedMessage(editor.state, live.track));
    return false;
  }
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
  if (tracks.isAudioClipOnLockedTrack(editor.state, live)) {
    editor.host?.showToast?.(tracks.trackLockedMessage(editor.state, live.track));
    return false;
  }
  model.setAudioClipMix(live, { volume_keyframes: [] });
  closeHandleStepper();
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
  segmentOffsetSec = 0,
  totalDurationSec = null,
  keyframeOffsetSec = null,
  keyframeDurationSec = null,
  reverse = false,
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

  const segDur = Number.isFinite(Number(clipDuration)) && Number(clipDuration) > 0
    ? Number(clipDuration)
    : (Number(clip.duration) || 0);
  const segStart = Math.max(0, Number.isFinite(Number(segmentOffsetSec)) ? Number(segmentOffsetSec) : 0);
  const segEnd = segStart + segDur;
  const fullDur = Number.isFinite(Number(totalDurationSec)) && Number(totalDurationSec) > 0
    ? Math.max(segEnd, Number(totalDurationSec))
    : Math.max(segEnd, Number(clip.duration) || segDur);
  const kfStart = Math.max(
    0,
    keyframeOffsetSec != null && Number.isFinite(Number(keyframeOffsetSec)) ? Number(keyframeOffsetSec) : segStart,
  );
  const kfEnd = kfStart + segDur;
  const kfFullDur = Number.isFinite(Number(keyframeDurationSec)) && Number(keyframeDurationSec) > 0
    ? Number(keyframeDurationSec)
    : fullDur;
  const isRev = Boolean(reverse);
  const liveDur = Number(clip.duration);
  if (Number.isFinite(liveDur) && liveDur > 0 && liveDur < kfStart - 1e-6) return;
  const clipLimit = Number.isFinite(liveDur) && liveDur > 0
    ? Math.min(kfFullDur, liveDur)
    : kfFullDur;
  const maxT = Math.max(kfStart, Math.min(kfEnd, clipLimit));
  const beforeGain = Number.isFinite(Number(clip.gain_db)) ? Number(clip.gain_db) : 0;
  const beforeFadeIn = Number.isFinite(Number(clip.fade_in_sec)) && Number(clip.fade_in_sec) > 0 ? Number(clip.fade_in_sec) : 0;
  const beforeFadeOut = Number.isFinite(Number(clip.fade_out_sec)) && Number(clip.fade_out_sec) > 0 ? Number(clip.fade_out_sec) : 0;
  const beforeKfs = clip.volume_keyframes.map((k) => ({ t_sec: Number(k.t_sec) || 0, gain_db: Number(k.gain_db) || 0 }));
  const beforePt = { ...beforeKfs[kfIndex] };
  let draftKfs = beforeKfs.map((k) => ({ ...k }));

  const rect = clipEl?.getBoundingClientRect?.() ?? {};
  const clipHeight = Number.isFinite(rect.height) && rect.height > 4 ? rect.height : 44;
  const fallbackWidth = Number(getFallbackWidth?.(segDur)) || 200;
  const clipWidth = Number.isFinite(rect.width) && rect.width > 4 ? rect.width : Math.max(20, fallbackWidth);

  const overlayOpts = {
    segmentOffsetSec: segStart,
    totalDurationSec: fullDur,
    keyframeOffsetSec: kfStart,
    keyframeDurationSec: kfFullDur,
    reverse: isRev,
  };
  const restore = () => {
    updateMixOverlay(clipEl, segDur, beforeGain, beforeFadeIn, beforeFadeOut, beforeKfs, overlayOpts);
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
      const rawDeltaT = segDur > 0 ? (dx / clipWidth) * segDur : 0;
      const deltaT = isRev ? -rawDeltaT : rawDeltaT;
      const clampedT = Math.max(kfStart, Math.min(maxT, beforePt.t_sec + deltaT));
      const nextT = Math.max(kfStart, Math.min(maxT, Number(clampedT.toFixed(3))));
      const deltaDb = -(dy / clipHeight) * (model.AUDIO_GAIN_MAX_DB - model.AUDIO_GAIN_MIN_DB);
      const rawDb = Math.max(model.AUDIO_GAIN_MIN_DB, Math.min(model.AUDIO_GAIN_MAX_DB, beforePt.gain_db + deltaDb));
      const nextDb = Math.round(rawDb * 2) / 2;
      draftKfs = beforeKfs.map((k, idx) => (idx === kfIndex ? { t_sec: nextT, gain_db: nextDb } : { ...k }));
      updateMixOverlay(clipEl, segDur, beforeGain, beforeFadeIn, beforeFadeOut, draftKfs, overlayOpts);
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
  segmentOffsetSec = 0,
  totalDurationSec = null,
  keyframeOffsetSec = null,
  keyframeDurationSec = null,
  reverse = false,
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
  const segStart = Math.max(0, Number.isFinite(Number(segmentOffsetSec)) ? Number(segmentOffsetSec) : 0);
  const segEnd = segStart + dur;
  const fullDur = Number.isFinite(Number(totalDurationSec)) && Number(totalDurationSec) > 0
    ? Math.max(segEnd, Number(totalDurationSec))
    : Math.max(segEnd, Number(clip.duration) || dur);
  const kfStart = Math.max(
    0,
    keyframeOffsetSec != null && Number.isFinite(Number(keyframeOffsetSec)) ? Number(keyframeOffsetSec) : segStart,
  );
  const kfFullDur = Number.isFinite(Number(keyframeDurationSec)) && Number(keyframeDurationSec) > 0
    ? Number(keyframeDurationSec)
    : fullDur;
  const overlayOpts = {
    segmentOffsetSec: segStart,
    totalDurationSec: fullDur,
    keyframeOffsetSec: kfStart,
    keyframeDurationSec: kfFullDur,
    reverse: Boolean(reverse),
  };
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
    updateMixOverlay(clipEl, dur, beforeGain, beforeFadeIn, beforeFadeOut, beforeKfs, overlayOpts);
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
        updateMixOverlay(clipEl, dur, nextGain, beforeFadeIn, beforeFadeOut, beforeKfs, overlayOpts);
        onSyncInput?.(clip.slot, 'gain_db', nextGain);
      } else if (kind === 'fade-in') {
        const deltaSec = (dx / clipWidth) * dur;
        const maxIn = Math.max(0, dur - beforeFadeOut);
        nextFadeIn = Math.max(0, Math.min(maxIn, Number((beforeFadeIn + deltaSec).toFixed(3))));
        updateMixOverlay(clipEl, dur, beforeGain, nextFadeIn, beforeFadeOut, beforeKfs, overlayOpts);
        onSyncInput?.(clip.slot, 'fade_in_sec', nextFadeIn);
      } else if (kind === 'fade-out') {
        const deltaSec = (-dx / clipWidth) * dur;
        const maxOut = Math.max(0, dur - beforeFadeIn);
        nextFadeOut = Math.max(0, Math.min(maxOut, Number((beforeFadeOut + deltaSec).toFixed(3))));
        updateMixOverlay(clipEl, dur, beforeGain, beforeFadeIn, nextFadeOut, beforeKfs, overlayOpts);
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
  segmentOffsetSec = 0,
  totalDurationSec = null,
  keyframeOffsetSec = null,
  keyframeDurationSec = null,
  reverse = false,
  segmentIndex = 0,
  touchesPrevSegment = false,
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
  const segDur = Number.isFinite(Number(clipDuration)) && Number(clipDuration) > 0 ? Number(clipDuration) : (Number(recording.duration) || 0);
  const segStart = Math.max(0, Number.isFinite(Number(segmentOffsetSec)) ? Number(segmentOffsetSec) : 0);
  const segEnd = segStart + segDur;
  const fullDur = Number.isFinite(Number(totalDurationSec)) && Number(totalDurationSec) > 0
    ? Math.max(segEnd, Number(totalDurationSec))
    : Math.max(segEnd, Number(recording.duration) || segDur);
  const kfStart = Math.max(
    0,
    keyframeOffsetSec != null && Number.isFinite(Number(keyframeOffsetSec)) ? Number(keyframeOffsetSec) : segStart,
  );
  const kfEnd = kfStart + segDur;
  const kfFullDur = Number.isFinite(Number(keyframeDurationSec)) && Number(keyframeDurationSec) > 0
    ? Number(keyframeDurationSec)
    : fullDur;
  const isRev = Boolean(reverse);
  const overlayOpts = {
    segmentOffsetSec: segStart,
    totalDurationSec: fullDur,
    keyframeOffsetSec: kfStart,
    keyframeDurationSec: kfFullDur,
    reverse: isRev,
  };
  const volumeKeyframes = Array.isArray(recording.volume_keyframes) && recording.volume_keyframes.length > 0
    ? model.normalizeVolumeKeyframes(recording.volume_keyframes, kfFullDur > 0 ? kfFullDur : null)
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
    if (!live || segDur <= 0) return false;
    const existing = Array.isArray(live.volume_keyframes) ? live.volume_keyframes.map((k) => ({ ...k })) : [];
    if (existing.length >= model.AUDIO_VOLUME_KEYFRAMES_MAX) return false;
    event.stopPropagation?.();
    event.preventDefault?.();
    const rect = clipEl?.getBoundingClientRect?.() ?? {};
    const fallbackWidth = Number(getFallbackWidth?.(segDur)) || 200;
    const width = Number.isFinite(rect.width) && rect.width > 4 ? rect.width : Math.max(20, fallbackWidth);
    const left = Number.isFinite(rect.left) ? rect.left : 0;
    const relX = Number.isFinite(Number(event.clientX)) ? Math.max(0, Math.min(1, (event.clientX - left) / width)) : 0.5;
    const liveDur = Number(live.duration);
    if (Number.isFinite(liveDur) && liveDur > 0 && liveDur < kfStart - 1e-6) return false;
    const clipLimit = Number.isFinite(liveDur) && liveDur > 0
      ? Math.min(kfFullDur, liveDur)
      : kfFullDur;
    const rawKfT = isRev ? (kfEnd - relX * segDur) : (kfStart + relX * segDur);
    const rawT = Math.max(0, Math.min(clipLimit, rawKfT));
    const tSec = Math.max(0, Math.min(clipLimit, Number(rawT.toFixed(3))));
    let nextDb = Number.isFinite(Number(live.gain_db)) ? Number(live.gain_db) : 0;
    if (Number.isFinite(rect.height) && rect.height > 4 && Number.isFinite(Number(event.clientY))) {
      const top = Number.isFinite(rect.top) ? rect.top : 0;
      const pct = Math.max(0, Math.min(100, ((event.clientY - top) / rect.height) * 100));
      nextDb = Math.round(percentToGainDb(pct) * 2) / 2;
    }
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
      segmentOffsetSec: segStart,
      totalDurationSec: fullDur,
      keyframeOffsetSec: kfStart,
      keyframeDurationSec: kfFullDur,
      reverse: isRev,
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
    const inSegment = kf.t_sec >= kfStart - 1e-6 && kf.t_sec <= kfEnd + 1e-6
      && (!touchesPrevSegment || isRev || kf.t_sec > kfStart + 1e-6);
    if (!inSegment) continue;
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
      closeHandleStepper();
      onCommit?.();
    };
    kfNode.addEventListener('pointerdown', (event) => startKeyframeDrag({
      event,
      clip: getClip?.(slot) ?? recording,
      kfIndex: kfIdx,
      clipEl,
      clipDuration,
      segmentOffsetSec: segStart,
      totalDurationSec: fullDur,
      keyframeOffsetSec: kfStart,
      keyframeDurationSec: kfFullDur,
      reverse: isRev,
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
  updateMixOverlay(clipEl, clipDuration, gainDb, fadeInSec, fadeOutSec, volumeKeyframes, overlayOpts);

  return { svg: mixSvg, gainBar, fadeInHandle, fadeOutHandle, keyframeLayer, gainDb, fadeInSec, fadeOutSec, volumeKeyframes };
}
