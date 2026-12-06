// Artist Face Performance inspector & Face Driving sub-lane for ComfyUI-H3-MusicVideo.
// Pure DOM ES module (zero ComfyUI globals) so it can be tested directly in Node.

export const FACE_DRIVING_MODES = ['off', 'video_liveportrait', 'video_wan_crop', 'audio_lipsync'];

export function isVocalBox(box) {
  return box?.vocals_on_screen === true || String(box?.prompt ?? '').includes('<|lyrics_start|>');
}

export function facePlanForBox(box, index = 0) {
  const vocal = isVocalBox(box);
  const frames = Math.max(1, Number(box?.frames) || 73);
  const mode = vocal ? (box?.face_driving_mode || 'video_liveportrait') : 'off';
  const backend = mode === 'video_wan_crop'
    ? 'wan_animate_crop'
    : mode === 'audio_lipsync'
      ? 'latentsync'
      : mode === 'video_liveportrait'
        ? 'liveportrait'
        : 'none';
  const status = !vocal
    ? 'Untouched (Rear / Closed-Lip clip)'
    : mode === 'audio_lipsync'
      ? 'Audio-Driven Lip-Sync (Vocal Stem)'
      : `Video-Driven Acting (${backend})`;
  const advisory = vocal
    ? 'Post-H3 take pass: run Face Performance BEFORE MSAMVGrade / DLSS5 / VSR; base H3 take stays archived via H3C_SaveSegment.'
    : 'Non-vocal clip: Face Performance & Lip-Sync passes skip this clip untouched.';
  return {
    boxId: box?.id ?? `b${index + 1}`,
    index,
    frames,
    vocal,
    mode,
    backend,
    status,
    advisory,
  };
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
      const vocalCount = plans.filter((p) => p.vocal).length;
      const skipped = plans.length - vocalCount;
      summary.textContent = `${vocalCount} Face-Eligible Vocal · ${skipped} Skipped (Rear/Closed-Lip)`;
      const buttons = plans.map((plan, idx) => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'h3ct-button h3mv-face-chip';
        const tag = !plan.vocal ? 'Skip' : plan.mode === 'audio_lipsync' ? 'LipSync' : 'FaceQC';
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
      modeLabel.textContent = 'Face Driving Backend';
      const select = document.createElement('select');
      for (const [val, text] of [
        ['video_liveportrait', 'Video-Driven · LivePortrait (Hero Acting)'],
        ['video_wan_crop', 'Video-Driven · Wan-Animate Face Crop (2.5D Painterly)'],
        ['audio_lipsync', 'Audio-Driven · LatentSync (Vocal Stem Fallback)'],
        ['off', 'Off (Untouched H3 Base Take)'],
      ]) {
        const opt = document.createElement('option');
        opt.value = val;
        opt.textContent = text;
        select.append(opt);
      }
      modeRow.append(modeLabel, select);
      const advisory = document.createElement('p');
      advisory.className = 'h3ct-callout';
      wrap.append(status, modeRow, advisory);
      container.replaceChildren(wrap);
      container._h3mvFaceStatus = status;
      container._h3mvFaceSelect = select;
      container._h3mvFaceAdvisory = advisory;
    },
    onInspect(target, {editor, container}) {
      const boxes = editor?.state?.boxes ?? [];
      const idx = Number.isInteger(target?.index) ? target.index : (editor?.selected ?? 0);
      const box = boxes[idx];
      if (!box || !container?._h3mvFaceStatus) return;
      const plan = facePlanForBox(box, idx);
      container._h3mvFaceStatus.textContent =
        `${plan.status} · ${plan.frames}f @ 24 fps · Dense Landmark QC (jaw/brows/eyes/iris/lips)`;
      if (container._h3mvFaceSelect) {
        container._h3mvFaceSelect.disabled = !plan.vocal;
        container._h3mvFaceSelect.value = plan.mode;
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
