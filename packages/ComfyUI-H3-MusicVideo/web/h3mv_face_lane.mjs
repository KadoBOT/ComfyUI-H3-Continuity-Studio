// Artist Face Performance & Head/Face Expression Authoring feeding native H3 `@video2` (478-pt MediaPipe color-coded mesh).
// Coupled with the audio-locked Whisper/LRC/SRT lyric timeline for exact clip-local singing articulation.
// Pure DOM ES module (zero ComfyUI globals) so it can be tested directly in Node.

import { boxStartFrame, totalTimelineFrames } from './h3mv_pose_lane.mjs';
import { upsertReferenceLane } from './h3mv_stage3d.mjs';

export const FACE_DRIVING_MODES = ['off', 'h3_face_ref', 'audio_lipsync'];

export const FACE_EXPRESSION_PRESETS = {
  intense_singing: { label: 'Intense Singing', yaw: 4, pitch: -3, roll: 3, jaw_open: 0.58, smile: 0.18, brow_raise: 0.55, brow_furrow: 0.35, gaze_x: 0, gaze_y: 0.05 },
  emotional_ballad: { label: 'Emotional Ballad', yaw: -8, pitch: 4, roll: -5, jaw_open: 0.36, smile: 0.1, brow_raise: 0.65, brow_furrow: 0.2, gaze_x: -0.15, gaze_y: -0.05 },
  confident_smirk: { label: 'Confident Smirk', yaw: 10, pitch: -4, roll: 4, jaw_open: 0.24, smile: 0.68, brow_raise: 0.28, brow_furrow: 0.05, gaze_x: 0.1, gaze_y: 0 },
  fierce_rap: { label: 'Fierce Rap / Hook', yaw: -5, pitch: -7, roll: -3, jaw_open: 0.5, smile: 0.05, brow_raise: 0.15, brow_furrow: 0.78, gaze_x: 0, gaze_y: 0.08 },
  dreamy_gaze: { label: 'Dreamy Off-Camera Gaze', yaw: 18, pitch: 5, roll: 6, jaw_open: 0.2, smile: 0.28, brow_raise: 0.22, brow_furrow: 0, gaze_x: 0.35, gaze_y: 0.12 },
  neutral_closed: { label: 'Neutral Closed-Lip', yaw: 0, pitch: 0, roll: 0, jaw_open: 0, smile: 0.08, brow_raise: 0.05, brow_furrow: 0, gaze_x: 0, gaze_y: 0 },
};

export function isVocalBox(box) {
  return box?.vocals_on_screen === true || String(box?.prompt ?? '').includes('<|lyrics_start|>');
}

export function overlappingFaceLanes(state, boxIndex) {
  const boxes = state?.boxes ?? [];
  const box = boxes[boxIndex];
  if (!box) return [];
  const start = boxStartFrame(boxes, boxIndex);
  const end = start + Math.max(1, Number(box.frames) || 73);
  return (state?.reference_lanes ?? []).filter(
    (item) =>
      item.enabled !== false &&
      (item.slot === 'video2' || item.kind === 'face') &&
      (Number(item.start) || 0) + Math.max(1, Number(item.frames) || 0) > start &&
      (Number(item.start) || 0) < end,
  );
}

// Extract clip-local lyric cues (in ms relative to box start) from the audio-synced timed_text / text_lanes attachment.
export function extractClipLocalLyricCues(state, boxIndex) {
  const boxes = state?.boxes ?? [];
  const box = boxes[boxIndex];
  if (!box) return [];
  const startSec = boxStartFrame(boxes, boxIndex) / 24;
  const durSec = Math.max(1, Number(box.frames) || 73) / 24;
  const endSec = startSec + durSec;

  const attachments = [];
  if (Array.isArray(state?.text_lanes)) {
    for (const lane of state.text_lanes) if (lane?.attachment?.enabled) attachments.push(lane.attachment);
  }
  if (!attachments.length && state?.timed_text?.enabled) attachments.push(state.timed_text);

  const out = [];
  for (const att of attachments) {
    const audioClip = att.sync_audio
      ? (state?.audio_clips ?? []).find((c) => c.slot === att.audio_slot)
      : null;
    if (att.sync_audio && !audioClip) continue;
    const effStart = audioClip ? Number(audioClip.start) || 0 : Number(att.start) || 0;
    const effSrcStart = audioClip ? Number(audioClip.source_start) || 0 : Number(att.source_start) || 0;
    const effDur = audioClip ? Number(audioClip.duration) || 0 : Number(att.duration) || 0;
    const items = att.granularity === 'word' && att.words?.length ? att.words : (att.cues ?? []);
    for (const cue of items) {
      const s = Math.max(Number(cue.start) || 0, effSrcStart);
      const e = Math.min(Number(cue.end) || 0, effSrcStart + effDur);
      if (e <= s) continue;
      const movieStart = effStart + (s - effSrcStart);
      const movieEnd = effStart + (e - effSrcStart);
      const ovStart = Math.max(startSec, movieStart);
      const ovEnd = Math.min(endSec, movieEnd);
      if (ovEnd <= ovStart) continue;
      out.push({
        text: String(cue.text ?? '').trim(),
        start_ms: Math.round((ovStart - startSec) * 1000),
        end_ms: Math.round((ovEnd - startSec) * 1000),
      });
    }
  }
  return out;
}

export function facePlanForBox(box, index = 0, state = null) {
  const vocal = isVocalBox(box);
  const frames = Math.max(1, Number(box?.frames) || 73);
  const prompt = String(box?.prompt ?? '');
  const refLanes = state ? overlappingFaceLanes(state, index) : [];
  const usesFaceVideoRef = /@video2\b/i.test(prompt) || refLanes.length > 0;
  const mode = usesFaceVideoRef ? 'h3_face_ref' : vocal ? (box?.face_driving_mode || 'h3_face_ref') : 'off';
  const backend = mode === 'audio_lipsync'
    ? 'latentsync'
    : mode === 'h3_face_ref'
      ? 'mediapipe_ref'
      : 'none';
  const status = !vocal && !usesFaceVideoRef
    ? 'Untouched (Rear / Closed-Lip clip)'
    : usesFaceVideoRef
      ? 'H3 Native @video2 Face Landmark Reference (Active)'
      : mode === 'audio_lipsync'
        ? 'Audio-Driven Lip-Sync (Vocal Stem)'
        : 'Video-Driven Acting (MediaPipe 478-pt @video2 ready)';
  const advisory = vocal || usesFaceVideoRef
    ? 'Wire H3MV_FaceLandmarkOverlay (dark_bg=True, 24 fps) or Bake Face @video2 below so MiniMax H3 natively drives brow, eye, gaze, and lip expressions.'
    : 'Non-vocal clip: Face Landmark driving skips rear/closed-lip clips untouched.';
  return {
    boxId: box?.id ?? `b${index + 1}`,
    index,
    frames,
    vocal,
    usesFaceVideoRef,
    autoLane: refLanes[0] ?? null,
    mode,
    backend,
    status,
    advisory,
  };
}

export function injectFaceVideoReference(box, slot = 'video2') {
  const tag = `@${slot}`;
  const current = String(box?.prompt ?? '').trim();
  if (new RegExp(`@${slot}\\b`, 'i').test(current)) return false;
  box.vocals_on_screen = true;
  const directive = `Perform the exact intense facial expressions, eyebrow articulation, eye gaze, nose scrunch, and lip movements tracked by the 478-point facial landmark motion reference in ${tag}.`;
  box.prompt = current ? `${current} ${directive}` : directive;
  return true;
}

// Live 478-pt MediaPipe-style color-coded face preview on Canvas2D (cyan oval, amber brows, emerald eyes, white irises, sky-blue nose, magenta lips).
export function drawFaceMeshPreview(canvas, params) {
  const ctx = canvas?.getContext?.('2d');
  if (!ctx) return false;
  const w = canvas.width || 240;
  const h = canvas.height || 160;
  ctx.fillStyle = '#000000';
  ctx.fillRect(0, 0, w, h);

  const cx = w * 0.5 + (Number(params.yaw) || 0) * 0.7;
  const cy = h * 0.5 + (Number(params.pitch) || 0) * 0.5;
  const rollRad = ((Number(params.roll) || 0) * Math.PI) / 180;
  const rx = Math.min(w, h) * 0.30;
  const ry = Math.min(w, h) * 0.39;
  const jaw = Number(params.jaw_open) || 0;
  const smile = Number(params.smile) || 0;
  const browUp = Number(params.brow_raise) || 0;
  const browDown = Number(params.brow_furrow) || 0;
  const gx = Number(params.gaze_x) || 0;
  const gy = Number(params.gaze_y) || 0;

  ctx.save();
  ctx.translate(cx, cy);
  ctx.rotate(rollRad);

  // Cyan face oval
  ctx.strokeStyle = '#00dce8';
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.ellipse(0, jaw * 4, rx, ry + jaw * 6, 0, 0, Math.PI * 2);
  ctx.stroke();

  // Amber eyebrows
  ctx.strokeStyle = '#ffb900';
  ctx.lineWidth = 2.5;
  for (const side of [-1, 1]) {
    ctx.beginPath();
    ctx.moveTo(side * rx * 0.65, -ry * 0.30 - browUp * 8);
    ctx.quadraticCurveTo(side * rx * 0.40, -ry * 0.42 - browUp * 10 + browDown * 4, side * rx * 0.16, -ry * 0.32 - browUp * 6 + browDown * 8);
    ctx.stroke();
  }

  // Emerald eyes + white irises/pupils
  for (const side of [-1, 1]) {
    const ex = side * rx * 0.40, ey = -ry * 0.14;
    ctx.strokeStyle = '#46f578';
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.ellipse(ex, ey, rx * 0.20, ry * 0.08, 0, 0, Math.PI * 2);
    ctx.stroke();
    ctx.fillStyle = '#ffffff';
    ctx.beginPath();
    ctx.arc(ex + gx * 5, ey - gy * 3, 3, 0, Math.PI * 2);
    ctx.fill();
  }

  // Sky-blue nose bridge & nostrils
  ctx.strokeStyle = '#5aafff';
  ctx.lineWidth = 1.8;
  ctx.beginPath();
  ctx.moveTo(0, -ry * 0.16);
  ctx.lineTo(0, ry * 0.18);
  ctx.moveTo(-rx * 0.18, ry * 0.20);
  ctx.lineTo(0, ry * 0.24);
  ctx.lineTo(rx * 0.18, ry * 0.20);
  ctx.stroke();

  // Vivid magenta outer lips + coral inner lips
  const my = ry * 0.46 + jaw * 4;
  const mw = rx * (0.34 + 0.10 * smile);
  const mh = ry * (0.07 + 0.20 * jaw);
  ctx.strokeStyle = '#ff419b';
  ctx.lineWidth = 2.5;
  ctx.beginPath();
  ctx.ellipse(0, my, mw, mh, 0, 0, Math.PI * 2);
  ctx.stroke();
  ctx.strokeStyle = '#ff91cd';
  ctx.lineWidth = 1.5;
  ctx.beginPath();
  ctx.ellipse(0, my, mw * 0.78, Math.max(1.5, mh * 0.58), 0, 0, Math.PI * 2);
  ctx.stroke();

  ctx.restore();
  return true;
}

export function registerFaceHooks(plugins) {
  const unregLane = plugins.registerTimelineLane({
    id: 'h3mv_face_lane',
    label: 'Face / Expressions (@video2)',
    modes: ['music_video'],
    render(container) {
      const wrap = document.createElement('div');
      wrap.className = 'h3mv-ref-lane-wrap';

      const bar = document.createElement('div');
      bar.className = 'h3mv-lane-bar h3mv-face-bar';
      const badge = document.createElement('span');
      badge.className = 'h3mv-badge';
      badge.textContent = 'Face @video2';
      const summary = document.createElement('span');
      summary.className = 'h3mv-face-summary';
      const chips = document.createElement('span');
      chips.className = 'h3mv-face-chips';
      bar.append(badge, summary, chips);

      const track = document.createElement('div');
      track.className = 'h3mv-ref-track';
      track.setAttribute('aria-label', 'Face Expression @video2 timeline lane');

      wrap.append(bar, track);
      container.replaceChildren(wrap);
      container._h3mvFaceSummary = summary;
      container._h3mvFaceChips = chips;
      container._h3mvFaceTrack = track;
    },
    update(container, { editor, state }) {
      const summary = container?._h3mvFaceSummary;
      const chips = container?._h3mvFaceChips;
      const track = container?._h3mvFaceTrack;
      if (!summary || !chips) return;
      const boxes = state?.boxes ?? [];
      const plans = boxes.map((box, i) => facePlanForBox(box, i, state));
      const activeRefs = plans.filter((p) => p.usesFaceVideoRef).length;
      const vocalCount = plans.filter((p) => p.vocal).length;
      const skipped = plans.length - vocalCount;
      const faceLanes = (state?.reference_lanes ?? []).filter((l) => l.slot === 'video2' || l.kind === 'face');
      summary.textContent = faceLanes.length
        ? `${faceLanes.length} Auto-Ref Face Lane Clip${faceLanes.length === 1 ? '' : 's'} · ${activeRefs} @video2 Active`
        : `${activeRefs} @video2 Face-Driven · ${vocalCount} Face-Eligible Vocal · ${skipped} Skipped (Rear/Closed-Lip)`;

      const buttons = plans.map((plan, idx) => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'h3ct-button h3mv-face-chip';
        const tag = plan.autoLane ? '@video2·Auto' : plan.usesFaceVideoRef ? '@video2' : !plan.vocal ? 'Skip' : 'FaceQC';
        btn.textContent = `C${idx + 1} · ${tag}`;
        btn.title = plan.status;
        btn.addEventListener('click', () => {
          editor?.select?.(idx);
          editor?.inspect?.({ kind: 'h3mv_face', boxId: plan.boxId, index: idx });
        });
        return btn;
      });
      chips.replaceChildren(...buttons);

      if (track) {
        const span = totalTimelineFrames(state);
        const laneNodes = faceLanes.map((item) => {
          const pill = document.createElement('div');
          pill.className = 'h3mv-ref-clip h3mv-ref-face';
          pill.style.left = `${(100 * (Number(item.start) || 0)) / span}%`;
          pill.style.width = `${Math.max(4, (100 * Math.max(1, Number(item.frames) || 1)) / span)}%`;
          pill.textContent = `${item.label || 'Face 478-pt Mesh'} [@video2]`;
          pill.title = `Auto-sends @video2 478-pt face expression mesh to overlapping clips (frames ${item.start}–${(item.start || 0) + (item.frames || 0)}).`;
          pill.addEventListener('click', () => {
            editor?.inspect?.({ kind: 'h3mv_face', laneId: item.id, index: editor?.selected ?? 0 });
          });
          return pill;
        });
        track.replaceChildren(...laneNodes);
        track.hidden = !laneNodes.length;
      }
    },
  });

  const unregInspector = plugins.registerInspectorMode({
    kind: 'h3mv_face',
    title: (target) => `Head + Face Expression Authoring (@video2) · Clip ${(target?.index ?? 0) + 1}`,
    modes: ['music_video'],
    render(container) {
      const wrap = document.createElement('div');
      wrap.className = 'h3mv-panel';
      const status = document.createElement('p');
      status.className = 'h3cx-note';

      const modeRow = document.createElement('label');
      modeRow.className = 'h3cx-field';
      const modeLabel = document.createElement('span');
      modeLabel.className = 'h3cx-label';
      modeLabel.textContent = 'Face Driving Mode';
      const select = document.createElement('select');
      for (const [val, text] of [
        ['h3_face_ref', 'H3 Native @video2 · MediaPipe 478-pt Face Motion Reference'],
        ['audio_lipsync', 'Audio-Driven · Isolated Vocal Stem Fallback'],
        ['off', 'Off (Untouched H3 Base Take)'],
      ]) {
        const opt = document.createElement('option');
        opt.value = val; opt.textContent = text;
        select.append(opt);
      }
      modeRow.append(modeLabel, select);

      // Head + Face Expression Authoring Card
      const authorCard = document.createElement('div');
      authorCard.className = 'h3mv-card';
      const authorTitle = document.createElement('strong');
      authorTitle.textContent = 'Author Head + 478-pt Face Expression (@video2)';

      const preview = document.createElement('canvas');
      preview.className = 'h3mv-face-preview';
      preview.width = 240; preview.height = 150;

      const presetSel = document.createElement('select');
      presetSel.className = 'h3ct-select'; presetSel.setAttribute('aria-label', 'Face expression preset');
      for (const [id, p] of Object.entries(FACE_EXPRESSION_PRESETS)) {
        const opt = document.createElement('option'); opt.value = id; opt.textContent = p.label; presetSel.append(opt);
      }

      const coupleLabel = document.createElement('label');
      coupleLabel.className = 'h3ct-field';
      const coupleCheck = document.createElement('input');
      coupleCheck.type = 'checkbox'; coupleCheck.checked = true;
      coupleLabel.append(coupleCheck, ' Couple jaw/lips to audio-synced clip-local lyrics');

      const sliders = {};
      const sliderBox = document.createElement('div');
      sliderBox.className = 'h3mv-stage-bar';
      for (const [key, label, min, max, step] of [
        ['yaw', 'Yaw°', -35, 35, 1],
        ['pitch', 'Pitch°', -25, 25, 1],
        ['roll', 'Roll°', -25, 25, 1],
        ['jaw_open', 'Mouth', 0, 1, 0.05],
        ['smile', 'Smile', 0, 1, 0.05],
        ['brow_raise', 'Brows+', 0, 1, 0.05],
        ['brow_furrow', 'Furrow', 0, 1, 0.05],
      ]) {
        const f = document.createElement('label');
        f.className = 'h3ct-field';
        f.textContent = label;
        const inp = document.createElement('input');
        inp.type = 'range'; inp.min = String(min); inp.max = String(max); inp.step = String(step);
        inp.value = String(FACE_EXPRESSION_PRESETS.intense_singing[key] ?? 0);
        f.append(inp);
        sliders[key] = inp;
        sliderBox.append(f);
      }

      const bakeFaceBtn = document.createElement('button');
      bakeFaceBtn.type = 'button'; bakeFaceBtn.className = 'h3ct-button h3ct-primary';
      bakeFaceBtn.textContent = 'Bake Face @video2 to Timeline';
      const removeFaceBtn = document.createElement('button');
      removeFaceBtn.type = 'button'; removeFaceBtn.className = 'h3ct-button';
      removeFaceBtn.textContent = 'Remove Auto-Ref Face Clip';
      removeFaceBtn.hidden = true;
      const applyBtn = document.createElement('button');
      applyBtn.type = 'button'; applyBtn.className = 'h3ct-button';
      applyBtn.textContent = 'Drive Clip Expressions from @video2 Face Mesh';
      const authorMsg = document.createElement('p');
      authorMsg.className = 'h3cx-note';

      const readParams = () => ({
        preset: presetSel.value,
        yaw: Number(sliders.yaw.value),
        pitch: Number(sliders.pitch.value),
        roll: Number(sliders.roll.value),
        jaw_open: Number(sliders.jaw_open.value),
        smile: Number(sliders.smile.value),
        brow_raise: Number(sliders.brow_raise.value),
        brow_furrow: Number(sliders.brow_furrow.value),
        gaze_x: FACE_EXPRESSION_PRESETS[presetSel.value]?.gaze_x ?? 0,
        gaze_y: FACE_EXPRESSION_PRESETS[presetSel.value]?.gaze_y ?? 0,
        couple_lyrics: coupleCheck.checked,
      });

      const redrawPreview = () => drawFaceMeshPreview(preview, readParams());
      presetSel.addEventListener('change', () => {
        const p = FACE_EXPRESSION_PRESETS[presetSel.value];
        if (p) {
          for (const key of Object.keys(sliders)) if (p[key] !== undefined) sliders[key].value = String(p[key]);
        }
        redrawPreview();
      });
      for (const inp of Object.values(sliders)) inp.addEventListener('input', redrawPreview);

      const faceActions = document.createElement('div');
      faceActions.className = 'h3mv-stage-bar';
      faceActions.append(bakeFaceBtn, removeFaceBtn);
      authorCard.append(authorTitle, preview, presetSel, coupleLabel, sliderBox, faceActions, authorMsg);

      const advisory = document.createElement('p');
      advisory.className = 'h3ct-callout';
      wrap.append(status, modeRow, applyBtn, authorCard, advisory);
      container.replaceChildren(wrap);

      container._h3mvFaceStatus = status;
      container._h3mvFaceSelect = select;
      container._h3mvFaceApplyBtn = applyBtn;
      container._h3mvFaceBakeBtn = bakeFaceBtn;
      container._h3mvFaceRemoveBtn = removeFaceBtn;
      container._h3mvFaceAuthorMsg = authorMsg;
      container._h3mvFaceReadParams = readParams;
      container._h3mvFaceAdvisory = advisory;
      redrawPreview();
    },
    onInspect(target, { editor, host, container }) {
      const boxes = editor?.state?.boxes ?? [];
      const idx = Number.isInteger(target?.index) ? target.index : (editor?.selected ?? 0);
      const box = boxes[idx];
      if (!box || !container?._h3mvFaceStatus) return;
      const plan = facePlanForBox(box, idx, editor?.state);
      const clipLyrics = extractClipLocalLyricCues(editor?.state, idx);
      container._h3mvFaceStatus.textContent =
        `${plan.status} · ${plan.frames}f @ 24 fps · 478-pt MediaPipe FaceMesh${clipLyrics.length ? ` · ${clipLyrics.length} clip-local lyric cue(s)` : ''}`;
      if (container._h3mvFaceSelect) {
        container._h3mvFaceSelect.disabled = !plan.vocal && !plan.usesFaceVideoRef;
        container._h3mvFaceSelect.value = plan.mode;
        container._h3mvFaceSelect.onchange = () => {
          const next = container._h3mvFaceSelect.value;
          if (FACE_DRIVING_MODES.includes(next)) {
            box.face_driving_mode = next;
            if (next === 'off') delete box.vocals_on_screen;
            else box.vocals_on_screen = true;
            editor?.commit?.();
            editor?.renderPanel?.();
          }
        };
      }
      if (container._h3mvFaceRemoveBtn) {
        const laneClip = target?.laneId
          ? (editor?.state?.reference_lanes ?? []).find((l) => l.id === target.laneId)
          : plan.autoLane;
        container._h3mvFaceRemoveBtn.hidden = !laneClip;
        container._h3mvFaceRemoveBtn.onclick = () => {
          if (!laneClip || !editor?.state?.reference_lanes) return;
          editor.state.reference_lanes = editor.state.reference_lanes.filter((l) => l.id !== laneClip.id);
          editor.commit?.();
          editor.renderPanel?.();
        };
      }
      if (container._h3mvFaceApplyBtn) {
        container._h3mvFaceApplyBtn.disabled = plan.usesFaceVideoRef;
        container._h3mvFaceApplyBtn.textContent = plan.usesFaceVideoRef
          ? 'Clip Driven by @video2 Face Mesh ✓'
          : 'Drive Clip Expressions from @video2 Face Mesh';
        container._h3mvFaceApplyBtn.onclick = () => {
          if (injectFaceVideoReference(box, 'video2')) {
            editor?.commit?.();
            editor?.renderPanel?.();
          }
        };
      }
      if (container._h3mvFaceBakeBtn) {
        container._h3mvFaceBakeBtn.onclick = async () => {
          const params = container._h3mvFaceReadParams();
          const startFrame = boxStartFrame(boxes, idx);
          const spec = {
            ...params,
            frames: plan.frames,
            width: 768,
            height: 448,
            bpm: 120,
            lyric_cues: params.couple_lyrics ? clipLyrics : [],
          };
          container._h3mvFaceBakeBtn.disabled = true;
          container._h3mvFaceAuthorMsg.textContent = `Baking 478-pt Face @video2 (${plan.frames}f)…`;
          try {
            const seqName = String(editor?.host?.sequenceName?.() ?? host?.sequenceName?.() ?? '').trim() || 'default';
            const res = await fetch('/h3mv/face/author', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ spec, sequence: seqName, clip_name: `face_${box.id || idx + 1}` }),
            });
            const data = await res.json();
            if (!data.ok) throw new Error(data.error || 'Face authoring failed');
            upsertReferenceLane(editor.state, {
              id: `rl_face_${box.id || idx + 1}`,
              slot: 'video2',
              kind: 'face',
              start: startFrame,
              frames: data.frames,
              source_start: 0,
              file: data.file,
              render_mode: 'face_mesh',
              auto_prompt: true,
              enabled: true,
              label: `Face: ${FACE_EXPRESSION_PRESETS[params.preset]?.label || params.preset}`,
              expression_hint: data.expression_hint,
              face_spec: spec,
            });
            box.vocals_on_screen = true;
            editor?.commit?.();
            container._h3mvFaceAuthorMsg.textContent = `Baked & attached @video2 Face Mesh (${data.frames}f${clipLyrics.length && params.couple_lyrics ? `, synced to ${clipLyrics.length} lyric cue(s)` : ''}) below Clip ${idx + 1}!`;
          } catch (err) {
            container._h3mvFaceAuthorMsg.textContent = `Face bake failed: ${err.message}`;
          } finally {
            container._h3mvFaceBakeBtn.disabled = false;
          }
        };
      }
      if (container._h3mvFaceAdvisory) {
        container._h3mvFaceAdvisory.textContent = plan.advisory;
      }
    },
  });

  return () => {
    unregLane();
    unregInspector();
  };
}
