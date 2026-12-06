// Pose / Choreography auto-referenced timeline lane (`@video1`) and interactive inspector.
// Supports Colored 3D Mannequins AND Colored Skeleton Lines, `.bvh`/Mixamo import, and automatic overlap binding below empty H3 clips.
// Pure DOM ES module (zero ComfyUI globals) so it can be tested directly in Node.

import { createDefaultStageSpec, upsertReferenceLane } from './h3mv_stage3d.mjs';

export const POSE_MODES = ['off', 'video_ref', 'add_guide', 'imported_video'];

export function selectPoseKeyframeIndices(frames, step = 17) {
  const n = Math.max(1, Math.round(Number(frames) || 1));
  const stride = Math.max(1, Math.round(Number(step) || 17));
  const out = [];
  for (let f = 0; f < n; f += stride) out.push(f);
  if (out[out.length - 1] !== n - 1) out.push(n - 1);
  return out;
}

export function boxStartFrame(boxes, index) {
  const box = boxes?.[index];
  if (Number.isInteger(box?.start)) return box.start;
  let cursor = 0;
  for (let i = 0; i < index; i += 1) cursor += Math.max(1, Number(boxes[i]?.frames) || 0);
  return cursor;
}

export function totalTimelineFrames(state) {
  const boxes = state?.boxes ?? [];
  let maxEnd = 0;
  for (let i = 0; i < boxes.length; i += 1) {
    const end = boxStartFrame(boxes, i) + Math.max(1, Number(boxes[i]?.frames) || 0);
    if (end > maxEnd) maxEnd = end;
  }
  for (const lane of state?.reference_lanes ?? []) {
    const end = (Number(lane.start) || 0) + Math.max(1, Number(lane.frames) || 0);
    if (end > maxEnd) maxEnd = end;
  }
  return Math.max(1, maxEnd);
}

export function overlappingPoseLanes(state, boxIndex) {
  const boxes = state?.boxes ?? [];
  const box = boxes[boxIndex];
  if (!box) return [];
  const start = boxStartFrame(boxes, boxIndex);
  const end = start + Math.max(1, Number(box.frames) || 73);
  return (state?.reference_lanes ?? []).filter(
    (item) =>
      item.enabled !== false &&
      (item.slot === 'video1' || item.kind === 'pose' || item.kind === 'previz') &&
      (Number(item.start) || 0) + Math.max(1, Number(item.frames) || 0) > start &&
      (Number(item.start) || 0) < end,
  );
}

export function posePlanForBox(box, index, boxes = [], state = null) {
  const frames = Math.max(1, Number(box?.frames) || 73);
  const imported = box?.imported === true;
  const prompt = String(box?.prompt ?? '');
  const refLanes = state ? overlappingPoseLanes(state, index) : [];
  const usesVideoRef = /@video1\b/i.test(prompt) || refLanes.length > 0;
  const guides = Array.isArray(box?.previews) ? box.previews.filter((p) => p?.guide).length : 0;
  const mode = imported ? 'imported_video' : usesVideoRef ? 'video_ref' : guides > 0 ? 'add_guide' : 'off';

  let hasNativeRoot = !imported;
  if (imported) {
    hasNativeRoot = false;
    for (let i = index - 1; i >= 0; i -= 1) {
      const prev = boxes[i];
      if (!prev) continue;
      if (prev.imported !== true) {
        hasNativeRoot = true;
        break;
      }
      if (prev.cut && prev.new_scene) break;
    }
  }
  const keyframes = selectPoseKeyframeIndices(frames, 17);
  const advisory = imported && !hasNativeRoot
    ? 'Imported pose clip is scene root: prepend a native H3 establishing shot to keep H3C_ContinuityProtection active.'
    : '';
  const activeLane = refLanes[0] ?? null;
  return {
    boxId: box?.id ?? `b${index + 1}`,
    frames,
    mode,
    usesVideoRef,
    autoLane: activeLane,
    renderMode: activeLane?.render_mode ?? null,
    guideCount: guides,
    keyframes,
    hasNativeRoot,
    advisory,
  };
}

export function injectPoseVideoReference(box, slot = 'video1', renderMode = 'skeleton') {
  const tag = `@${slot}`;
  const current = String(box?.prompt ?? '').trim();
  if (new RegExp(`@${slot}\\b`, 'i').test(current)) return false;
  const directive = renderMode === 'mannequin'
    ? `The artist from @image1 performs the exact full-body choreography, limb trajectories, and camera blocking of the color-coded 3D mannequin in ${tag}.`
    : `The artist from @image1 performs the exact choreography, arm trajectories, and body pose movements shown by the DWPose skeleton reference in ${tag}.`;
  box.prompt = current ? `${current} ${directive}` : directive;
  return true;
}

export async function rebakePoseLaneMode(editor, laneClip, nextMode) {
  if (!laneClip) return null;
  const baseSpec = structuredClone(
    laneClip.stage_spec || createDefaultStageSpec({ frames: laneClip.frames || 73, renderMode: nextMode }),
  );
  baseSpec.render_mode = nextMode === 'skeleton' ? 'skeleton' : 'mannequin';
  baseSpec.frames = laneClip.frames || baseSpec.frames;
  const seqName = String(editor?.host?.sequenceName?.() ?? '').trim() || 'default';
  const res = await fetch('/h3mv/previz/render', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ spec: baseSpec, sequence: seqName, clip_name: laneClip.id || 'pose_lane' }),
  });
  const data = await res.json();
  if (!data.ok) throw new Error(data.error || 'Previz re-bake failed');
  laneClip.file = data.file;
  laneClip.render_mode = data.render_mode;
  laneClip.performers = data.performers;
  laneClip.stage_spec = baseSpec;
  laneClip.label = `3D Stage (${data.render_mode === 'mannequin' ? 'Mannequins' : 'Skeleton'})`;
  editor?.commit?.();
  return data;
}

export function registerPoseHooks(plugins) {
  const unregLane = plugins.registerTimelineLane({
    id: 'h3mv_pose_lane',
    label: 'Pose / Choreography (@video1)',
    modes: ['music_video'],
    render(container) {
      const wrap = document.createElement('div');
      wrap.className = 'h3mv-ref-lane-wrap';

      const bar = document.createElement('div');
      bar.className = 'h3mv-lane-bar h3mv-pose-bar';
      const badge = document.createElement('span');
      badge.className = 'h3mv-badge';
      badge.textContent = 'Pose @video1';
      const summary = document.createElement('span');
      summary.className = 'h3mv-pose-summary';
      const chips = document.createElement('span');
      chips.className = 'h3mv-pose-chips';

      const bvhInput = document.createElement('input');
      bvhInput.type = 'file'; bvhInput.accept = '.bvh'; bvhInput.hidden = true;
      const bvhBtn = document.createElement('button');
      bvhBtn.type = 'button'; bvhBtn.className = 'h3ct-button'; bvhBtn.textContent = '+ .BVH';
      bvhBtn.title = 'Import Mixamo / .BVH motion capture directly onto the @video1 Pose lane';
      bvhBtn.addEventListener('click', () => bvhInput.click());

      bar.append(badge, summary, chips, bvhBtn, bvhInput);

      const track = document.createElement('div');
      track.className = 'h3mv-ref-track';
      track.setAttribute('aria-label', 'Pose / Choreography @video1 timeline lane');

      wrap.append(bar, track);
      container.replaceChildren(wrap);
      container._h3mvPoseSummary = summary;
      container._h3mvPoseChips = chips;
      container._h3mvPoseTrack = track;
      container._h3mvPoseBvhInput = bvhInput;
    },
    update(container, { editor, state }) {
      const summary = container?._h3mvPoseSummary;
      const chips = container?._h3mvPoseChips;
      const track = container?._h3mvPoseTrack;
      if (!summary || !chips) return;

      const boxes = state?.boxes ?? [];
      const plans = boxes.map((box, i) => posePlanForBox(box, i, boxes, state));
      const vidRefs = plans.filter((p) => p.mode === 'video_ref').length;
      const guided = plans.filter((p) => p.mode === 'add_guide').length;
      const imported = plans.filter((p) => p.mode === 'imported_video').length;
      const poseLanes = (state?.reference_lanes ?? []).filter((l) => l.slot === 'video1' || l.kind === 'pose' || l.kind === 'previz');
      summary.textContent = poseLanes.length
        ? `${poseLanes.length} Auto-Ref Lane Clip${poseLanes.length === 1 ? '' : 's'} · ${vidRefs} @video1 Active`
        : `${vidRefs} @video1 Skeleton · ${guided} Pose-Guided (AddGuide) · ${imported} Pose-Locked (imported-videos-1)`;

      const buttons = plans.map((plan, idx) => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'h3ct-button h3mv-pose-chip';
        const tag = plan.autoLane
          ? `@video1·${plan.renderMode === 'mannequin' ? '3D' : 'Skel'}`
          : plan.mode === 'video_ref'
            ? '@video1'
            : plan.mode === 'imported_video'
              ? 'Import'
              : plan.mode === 'add_guide'
                ? `${plan.guideCount}g`
                : 'Off';
        btn.textContent = `C${idx + 1} · ${tag}`;
        btn.title = plan.advisory || `Configure @video1 pose/choreography reference for Clip ${idx + 1}`;
        btn.addEventListener('click', () => {
          editor?.select?.(idx);
          editor?.inspect?.({ kind: 'h3mv_pose', boxId: plan.boxId, index: idx });
        });
        return btn;
      });
      chips.replaceChildren(...buttons);

      if (container._h3mvPoseBvhInput) {
        container._h3mvPoseBvhInput.onchange = async () => {
          const file = container._h3mvPoseBvhInput.files?.[0];
          container._h3mvPoseBvhInput.value = '';
          if (!file || !editor?.state) return;
          try {
            const bvhText = await file.text();
            const selIdx = Math.max(0, editor.selected ?? 0);
            const selBox = boxes[selIdx];
            const startFrame = selBox ? boxStartFrame(boxes, selIdx) : 0;
            const frames = Math.max(1, Number(selBox?.frames) || 73);
            const spec = createDefaultStageSpec({ frames, renderMode: 'mannequin' });
            spec.performers[0].bvh_text = bvhText;
            const seqName = String(editor?.host?.sequenceName?.() ?? '').trim() || 'default';
            const res = await fetch('/h3mv/previz/render', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ spec, sequence: seqName, clip_name: file.name.replace(/\.bvh$/i, '') }),
            });
            const data = await res.json();
            if (!data.ok) throw new Error(data.error || 'BVH render failed');
            upsertReferenceLane(editor.state, {
              id: `rl_pose_bvh_${Date.now().toString(36)}`,
              slot: 'video1',
              kind: 'pose',
              start: startFrame,
              frames: data.frames,
              source_start: 0,
              file: data.file,
              render_mode: data.render_mode,
              performers: data.performers,
              auto_prompt: true,
              enabled: true,
              label: `BVH: ${file.name}`,
              stage_spec: spec,
            });
            editor.commit?.();
          } catch (err) {
            summary.textContent = `BVH import failed: ${err.message}`;
          }
        };
      }

      if (track) {
        const span = totalTimelineFrames(state);
        const laneNodes = poseLanes.map((item) => {
          const pill = document.createElement('div');
          pill.className = `h3mv-ref-clip h3mv-ref-${item.render_mode || 'mannequin'}`;
          pill.style.left = `${(100 * (Number(item.start) || 0)) / span}%`;
          pill.style.width = `${Math.max(4, (100 * Math.max(1, Number(item.frames) || 1)) / span)}%`;
          const colors = (item.performers || []).map((p) => `${p.color}=@${p.slot}`).join(' · ');
          pill.textContent = `${item.label || item.id} [${item.render_mode || 'mannequin'}]${colors ? ` · ${colors}` : ''}`;
          pill.title = `Auto-sends @video1 to overlapping clips (frames ${item.start}–${(item.start || 0) + (item.frames || 0)}). Click to toggle Mannequin/Skeleton or edit.`;
          pill.addEventListener('click', () => {
            editor?.inspect?.({ kind: 'h3mv_pose', laneId: item.id, index: editor?.selected ?? 0 });
          });
          return pill;
        });
        track.replaceChildren(...laneNodes);
        track.hidden = !laneNodes.length;
      }
    },
  });

  const unregInspector = plugins.registerInspectorMode({
    kind: 'h3mv_pose',
    title: (target) => `Pose / Choreography (@video1) · Clip ${(target?.index ?? 0) + 1}`,
    modes: ['music_video'],
    render(container) {
      const wrap = document.createElement('div');
      wrap.className = 'h3mv-panel';
      const detail = document.createElement('p');
      detail.className = 'h3cx-note';
      const actions = document.createElement('div');
      actions.className = 'h3mv-stage-bar';
      const applyBtn = document.createElement('button');
      applyBtn.type = 'button'; applyBtn.className = 'h3ct-button';
      applyBtn.textContent = 'Drive Clip from @video1 DWPose Skeleton';
      const toggleModeBtn = document.createElement('button');
      toggleModeBtn.type = 'button'; toggleModeBtn.className = 'h3ct-button';
      toggleModeBtn.textContent = 'Switch Mannequin ↔ Skeleton';
      const removeLaneBtn = document.createElement('button');
      removeLaneBtn.type = 'button'; removeLaneBtn.className = 'h3ct-button';
      removeLaneBtn.textContent = 'Remove Auto-Ref Clip';
      actions.append(applyBtn, toggleModeBtn, removeLaneBtn);
      const status = document.createElement('p');
      status.className = 'h3cx-note';
      const warning = document.createElement('p');
      warning.className = 'h3ct-callout';
      warning.hidden = true;
      wrap.append(detail, actions, status, warning);
      container.replaceChildren(wrap);
      container._h3mvPoseDetail = detail;
      container._h3mvPoseApplyBtn = applyBtn;
      container._h3mvPoseToggleBtn = toggleModeBtn;
      container._h3mvPoseRemoveBtn = removeLaneBtn;
      container._h3mvPoseStatus = status;
      container._h3mvPoseWarning = warning;
    },
    onInspect(target, { editor, container }) {
      const boxes = editor?.state?.boxes ?? [];
      const idx = Number.isInteger(target?.index) ? target.index : (editor?.selected ?? 0);
      const box = boxes[idx];
      if (!box || !container?._h3mvPoseDetail) return;
      const plan = posePlanForBox(box, idx, boxes, editor?.state);
      const laneClip = target?.laneId
        ? (editor?.state?.reference_lanes ?? []).find((l) => l.id === target.laneId)
        : plan.autoLane;

      container._h3mvPoseDetail.textContent = laneClip
        ? `Auto-Ref Lane Active (${laneClip.render_mode}) · frames ${laneClip.start}–${laneClip.start + laneClip.frames} · Overlapping clips automatically receive sliced @video1 & color mapping.`
        : `Mode: ${plan.mode} · ${plan.frames}f @ 24 fps · Bake from 3D Stage tab, import .BVH, or wire H3MV_DWPoseExtractor -> @video1 · 17f guides: [${plan.keyframes.join(', ')}]`;

      if (container._h3mvPoseApplyBtn) {
        container._h3mvPoseApplyBtn.disabled = plan.usesVideoRef;
        container._h3mvPoseApplyBtn.textContent = plan.usesVideoRef
          ? 'Clip Driven by @video1 ✓'
          : 'Drive Clip from @video1 DWPose Skeleton';
        container._h3mvPoseApplyBtn.onclick = () => {
          if (injectPoseVideoReference(box, 'video1', laneClip?.render_mode || 'skeleton')) {
            editor?.commit?.();
            editor?.renderPanel?.();
          }
        };
      }
      if (container._h3mvPoseToggleBtn) {
        container._h3mvPoseToggleBtn.hidden = !laneClip;
        if (laneClip) {
          const nextMode = laneClip.render_mode === 'mannequin' ? 'skeleton' : 'mannequin';
          container._h3mvPoseToggleBtn.textContent = `Switch @video1 -> ${nextMode === 'mannequin' ? 'Colored 3D Mannequins' : 'Colored Skeleton Lines'}`;
          container._h3mvPoseToggleBtn.onclick = async () => {
            container._h3mvPoseToggleBtn.disabled = true;
            container._h3mvPoseStatus.textContent = `Re-baking @video1 as ${nextMode}…`;
            try {
              await rebakePoseLaneMode(editor, laneClip, nextMode);
              container._h3mvPoseStatus.textContent = `Switched @video1 to ${nextMode} ✓`;
            } catch (err) {
              container._h3mvPoseStatus.textContent = `Re-bake failed: ${err.message}`;
            } finally {
              container._h3mvPoseToggleBtn.disabled = false;
            }
          };
        }
      }
      if (container._h3mvPoseRemoveBtn) {
        container._h3mvPoseRemoveBtn.hidden = !laneClip;
        container._h3mvPoseRemoveBtn.onclick = () => {
          if (!laneClip || !editor?.state?.reference_lanes) return;
          editor.state.reference_lanes = editor.state.reference_lanes.filter((l) => l.id !== laneClip.id);
          editor.commit?.();
          editor.renderPanel?.();
        };
      }
      if (container._h3mvPoseWarning) {
        container._h3mvPoseWarning.hidden = !plan.advisory;
        container._h3mvPoseWarning.textContent = plan.advisory;
      }
    },
  });

  return () => {
    unregLane();
    unregInspector();
  };
}
