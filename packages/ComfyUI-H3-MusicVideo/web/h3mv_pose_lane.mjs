// Pose / Choreography track lane and interactive H3 `@video` skeleton-reference inspector.
// Pure DOM ES module (zero ComfyUI globals) so it can be tested directly in Node.

export const POSE_MODES = ['off', 'video_ref', 'add_guide', 'imported_video'];

export function selectPoseKeyframeIndices(frames, step = 17) {
  const n = Math.max(1, Math.round(Number(frames) || 1));
  const stride = Math.max(1, Math.round(Number(step) || 17));
  const out = [];
  for (let f = 0; f < n; f += stride) out.push(f);
  if (out[out.length - 1] !== n - 1) out.push(n - 1);
  return out;
}

export function posePlanForBox(box, index, boxes = []) {
  const frames = Math.max(1, Number(box?.frames) || 73);
  const imported = box?.imported === true;
  const prompt = String(box?.prompt ?? '');
  const usesVideoRef = /@video1\b/i.test(prompt);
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
  return {
    boxId: box?.id ?? `b${index + 1}`,
    frames,
    mode,
    usesVideoRef,
    guideCount: guides,
    keyframes,
    hasNativeRoot,
    advisory,
  };
}

export function injectPoseVideoReference(box, slot = 'video1') {
  const tag = `@${slot}`;
  const current = String(box?.prompt ?? '').trim();
  if (new RegExp(`@${slot}\\b`, 'i').test(current)) return false;
  const directive = `The artist from @image1 performs the exact choreography, arm trajectories, and body pose movements shown by the DWPose skeleton reference in ${tag}.`;
  box.prompt = current ? `${current} ${directive}` : directive;
  return true;
}

export function registerPoseHooks(plugins) {
  const unregLane = plugins.registerTimelineLane({
    id: 'h3mv_pose_lane',
    label: 'Pose / Choreography',
    modes: ['music_video'],
    render(container) {
      const bar = document.createElement('div');
      bar.className = 'h3mv-lane-bar h3mv-pose-bar';
      const badge = document.createElement('span');
      badge.className = 'h3mv-badge';
      badge.textContent = 'Pose';
      const summary = document.createElement('span');
      summary.className = 'h3mv-pose-summary';
      const chips = document.createElement('span');
      chips.className = 'h3mv-pose-chips';
      bar.append(badge, summary, chips);
      container.replaceChildren(bar);
      container._h3mvPoseSummary = summary;
      container._h3mvPoseChips = chips;
    },
    update(container, {editor, state}) {
      const summary = container?._h3mvPoseSummary;
      const chips = container?._h3mvPoseChips;
      if (!summary || !chips) return;
      const boxes = state?.boxes ?? [];
      const plans = boxes.map((box, i) => posePlanForBox(box, i, boxes));
      const vidRefs = plans.filter((p) => p.mode === 'video_ref').length;
      const guided = plans.filter((p) => p.mode === 'add_guide').length;
      const imported = plans.filter((p) => p.mode === 'imported_video').length;
      summary.textContent = `${vidRefs} @video1 Skeleton · ${guided} Pose-Guided (AddGuide) · ${imported} Pose-Locked (imported-videos-1)`;
      const buttons = plans.map((plan, idx) => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'h3ct-button h3mv-pose-chip';
        const tag = plan.mode === 'video_ref'
          ? '@video1'
          : plan.mode === 'imported_video'
            ? 'Import'
            : plan.mode === 'add_guide'
              ? `${plan.guideCount}g`
              : 'Off';
        btn.textContent = `C${idx + 1} · ${tag}`;
        btn.title = plan.advisory || `Configure DWPose skeleton reference (@video1) for Clip ${idx + 1}`;
        btn.addEventListener('click', () => {
          editor?.select?.(idx);
          editor?.inspect?.({kind: 'h3mv_pose', boxId: plan.boxId, index: idx});
        });
        return btn;
      });
      chips.replaceChildren(...buttons);
    },
  });

  const unregInspector = plugins.registerInspectorMode({
    kind: 'h3mv_pose',
    title: (target) => `Pose / Choreography · Clip ${(target?.index ?? 0) + 1}`,
    modes: ['music_video'],
    render(container) {
      const wrap = document.createElement('div');
      wrap.className = 'h3mv-panel';
      const detail = document.createElement('p');
      detail.className = 'h3cx-note';
      const applyBtn = document.createElement('button');
      applyBtn.type = 'button';
      applyBtn.className = 'h3ct-button';
      applyBtn.textContent = 'Drive Clip from @video1 DWPose Skeleton';
      const warning = document.createElement('p');
      warning.className = 'h3ct-callout';
      warning.hidden = true;
      wrap.append(detail, applyBtn, warning);
      container.replaceChildren(wrap);
      container._h3mvPoseDetail = detail;
      container._h3mvPoseApplyBtn = applyBtn;
      container._h3mvPoseWarning = warning;
    },
    onInspect(target, {editor, container}) {
      const boxes = editor?.state?.boxes ?? [];
      const idx = Number.isInteger(target?.index) ? target.index : (editor?.selected ?? 0);
      const box = boxes[idx];
      if (!box || !container?._h3mvPoseDetail) return;
      const plan = posePlanForBox(box, idx, boxes);
      container._h3mvPoseDetail.textContent =
        `Mode: ${plan.mode} · ${plan.frames}f @ 24 fps · Wire H3MV_DWPoseExtractor -> H3C_Timeline.videos.video1 (@video1) · 17f guides: [${plan.keyframes.join(', ')}]`;
      if (container._h3mvPoseApplyBtn) {
        container._h3mvPoseApplyBtn.disabled = plan.usesVideoRef;
        container._h3mvPoseApplyBtn.textContent = plan.usesVideoRef
          ? 'Clip Driven by @video1 DWPose Skeleton ✓'
          : 'Drive Clip from @video1 DWPose Skeleton';
        container._h3mvPoseApplyBtn.onclick = () => {
          if (injectPoseVideoReference(box, 'video1')) {
            editor?.commit?.();
            editor?.renderPanel?.();
          }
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
