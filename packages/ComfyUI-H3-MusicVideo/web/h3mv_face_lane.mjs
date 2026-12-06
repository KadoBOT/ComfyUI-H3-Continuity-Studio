// Artist Face Performance inspector & Face Driving sub-lane for native H3 `@video2` MediaPipe 478-landmark references.
// Pure DOM ES module (zero ComfyUI globals) so it can be tested directly in Node.

export const FACE_DRIVING_MODES = ['off', 'h3_face_ref', 'audio_lipsync'];

export function isVocalBox(box) {
  return box?.vocals_on_screen === true || String(box?.prompt ?? '').includes('<|lyrics_start|>');
}

export function facePlanForBox(box, index = 0) {
  const vocal = isVocalBox(box);
  const frames = Math.max(1, Number(box?.frames) || 73);
  const prompt = String(box?.prompt ?? '');
  const usesFaceVideoRef = /@video2\b/i.test(prompt);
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
    ? 'Wire H3MV_FaceLandmarkOverlay (dark_bg=True, 24 fps) into H3C_Timeline.videos.video2 so MiniMax H3 natively drives brow, eye, gaze, and lip expressions in your 2.5D style.'
    : 'Non-vocal clip: Face Landmark driving skips rear/closed-lip clips untouched.';
  return {
    boxId: box?.id ?? `b${index + 1}`,
    index,
    frames,
    vocal,
    usesFaceVideoRef,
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

export function registerFaceHooks(plugins) {
  const unregLane = plugins.registerTimelineLane({
    id: 'h3mv_face_lane',
    label: 'Face Driving',
    modes: ['music_video'],
    render(container) {
      const bar = document.createElement('div');
      bar.className = 'h3mv-lane-bar h3mv-face-bar';
      const badge = document.createElement('span');
      badge.className = 'h3mv-badge';
      badge.textContent = 'Face';
      const summary = document.createElement('span');
      summary.className = 'h3mv-face-summary';
      const chips = document.createElement('span');
      chips.className = 'h3mv-face-chips';
      bar.append(badge, summary, chips);
      container.replaceChildren(bar);
      container._h3mvFaceSummary = summary;
      container._h3mvFaceChips = chips;
    },
    update(container, {editor, state}) {
      const summary = container?._h3mvFaceSummary;
      const chips = container?._h3mvFaceChips;
      if (!summary || !chips) return;
      const boxes = state?.boxes ?? [];
      const plans = boxes.map((box, i) => facePlanForBox(box, i));
      const activeRefs = plans.filter((p) => p.usesFaceVideoRef).length;
      const vocalCount = plans.filter((p) => p.vocal).length;
      const skipped = plans.length - vocalCount;
      summary.textContent = `${activeRefs} @video2 Face-Driven · ${vocalCount} Face-Eligible Vocal · ${skipped} Skipped (Rear/Closed-Lip)`;
      const buttons = plans.map((plan, idx) => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'h3ct-button h3mv-face-chip';
        const tag = plan.usesFaceVideoRef ? '@video2' : !plan.vocal ? 'Skip' : 'FaceQC';
        btn.textContent = `C${idx + 1} · ${tag}`;
        btn.title = plan.status;
        btn.addEventListener('click', () => {
          editor?.select?.(idx);
          editor?.inspect?.({kind: 'h3mv_face', boxId: plan.boxId, index: idx});
        });
        return btn;
      });
      chips.replaceChildren(...buttons);
    },
  });

  const unregInspector = plugins.registerInspectorMode({
    kind: 'h3mv_face',
    title: (target) => `Artist Face Performance · Clip ${(target?.index ?? 0) + 1}`,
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
        opt.value = val;
        opt.textContent = text;
        select.append(opt);
      }
      modeRow.append(modeLabel, select);
      const applyBtn = document.createElement('button');
      applyBtn.type = 'button';
      applyBtn.className = 'h3ct-button';
      applyBtn.textContent = 'Drive Clip Expressions from @video2 Face Mesh';
      const advisory = document.createElement('p');
      advisory.className = 'h3ct-callout';
      wrap.append(status, modeRow, applyBtn, advisory);
      container.replaceChildren(wrap);
      container._h3mvFaceStatus = status;
      container._h3mvFaceSelect = select;
      container._h3mvFaceApplyBtn = applyBtn;
      container._h3mvFaceAdvisory = advisory;
    },
    onInspect(target, {editor, container}) {
      const boxes = editor?.state?.boxes ?? [];
      const idx = Number.isInteger(target?.index) ? target.index : (editor?.selected ?? 0);
      const box = boxes[idx];
      if (!box || !container?._h3mvFaceStatus) return;
      const plan = facePlanForBox(box, idx);
      container._h3mvFaceStatus.textContent =
        `${plan.status} · ${plan.frames}f @ 24 fps · 478-pt MediaPipe FaceMesh (jaw/brows/eyes/iris/lips)`;
      if (container._h3mvFaceSelect) {
        container._h3mvFaceSelect.disabled = !plan.vocal && !plan.usesFaceVideoRef;
        container._h3mvFaceSelect.value = plan.mode;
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
