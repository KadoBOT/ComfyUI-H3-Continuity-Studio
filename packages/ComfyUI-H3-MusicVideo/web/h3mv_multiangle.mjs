// Beat-Synced Multi-Angle Cutter (`video-layers-1`) & MV Master Export UI hooks.
// Pure DOM ES module (zero ComfyUI globals) so it can be tested directly in Node.

const FPS = 24;

export function buildBeatSyncedSwitchJS({
  videoIds,
  playedFrames,
  bpm = 120,
  beatsPerCut = 2,
  offsetSeconds = 0,
  fadeFrames = 0,
  pattern = 'round_robin',
  sound = 'screen',
}) {
  const cleanIds = [...new Set((videoIds || []).map((v) => String(v || '').trim()).filter(Boolean))].slice(0, 4);
  if (cleanIds.length < 2) throw new Error('At least 2 unique video angle IDs are required.');
  const played = Math.max(4, Math.round(Number(playedFrames) || 73));
  const tempo = Number(bpm);
  if (!Number.isFinite(tempo) || tempo <= 0) throw new Error('BPM must be positive.');
  const bpc = Math.max(0.25, Number(beatsPerCut) || 2);

  let fade = Math.max(0, Math.min(6, Math.round(Number(fadeFrames) || 0)));
  let before = Math.floor(fade / 2);
  let after = Math.ceil(fade / 2);
  let minFrame = 1 + before;
  let maxFrame = Math.min(played - 1, played - after);
  if (maxFrame < minFrame) {
    fade = 0; before = 0; after = 0; minFrame = 1; maxFrame = played - 1;
  }

  const secondsPerCut = (60 / tempo) * bpc;
  const durationS = played / FPS;
  let candidates = [];
  for (let t = Math.max(0, Number(offsetSeconds) || 0) + secondsPerCut; t < durationS; t += secondsPerCut) {
    const f = Math.round(t * FPS);
    if (f >= minFrame && f <= maxFrame && (!candidates.length || f - candidates[candidates.length - 1] >= Math.max(1, fade))) {
      candidates.push(f);
    }
  }

  const needed = cleanIds.length - 1;
  if (candidates.length < needed) {
    let span = maxFrame - minFrame;
    if (span < needed) {
      fade = 0; minFrame = 1; maxFrame = played - 1; span = maxFrame - minFrame;
    }
    const step = Math.max(1, Math.floor(span / (needed + 1)));
    candidates = [];
    for (let i = 0; i < needed; i += 1) {
      let f = Math.min(maxFrame, minFrame + (i + 1) * step);
      if (candidates.length && f <= candidates[candidates.length - 1]) {
        f = Math.min(maxFrame, candidates[candidates.length - 1] + Math.max(1, fade));
      }
      if (f <= maxFrame && (!candidates.length || f > candidates[candidates.length - 1])) {
        candidates.push(f);
      }
    }
  }

  let cycle;
  if (pattern === 'ping_pong' && cleanIds.length > 2) {
    cycle = [...cleanIds, ...cleanIds.slice(1, -1).reverse()];
  } else if (pattern === 'hero_accent' && cleanIds.length > 2) {
    cycle = [];
    for (const alt of cleanIds.slice(1)) cycle.push(alt, cleanIds[0]);
  } else {
    cycle = [...cleanIds];
  }

  const cuts = [];
  let current = cleanIds[0];
  const shown = new Set([current]);
  let cursor = 1;
  for (let i = 0; i < candidates.length; i += 1) {
    const unshown = cleanIds.slice(1).filter((id) => !shown.has(id));
    const remaining = candidates.length - i;
    let target;
    if (unshown.length && remaining <= unshown.length) {
      target = unshown[0];
    } else {
      target = cycle[cursor % cycle.length];
      cursor += 1;
      if (target === current) {
        target = cycle[cursor % cycle.length];
        cursor += 1;
      }
      if (target === current) {
        target = cleanIds.find((id) => id !== current);
      }
    }
    cuts.push({at: candidates[i], to: target});
    current = target;
    shown.add(target);
  }

  const resolvedSound = sound === 'screen' || cleanIds.includes(sound) ? sound : 'screen';
  return {cuts, fade, sound: resolvedSound};
}

export function applyBeatMultiAngleCutToBox(box, opts = {}) {
  const layers = Array.isArray(box?.layers) ? box.layers : [];
  if (!layers.length) return null;
  const videoIds = [box.id, ...layers.map((l) => l.id)];
  const plan = buildBeatSyncedSwitchJS({
    videoIds,
    playedFrames: Number(box.frames) || 73,
    ...opts,
  });
  box.switch = plan;
  return plan;
}

export function registerMultiAngleHooks(plugins) {
  const unregInspector = plugins.registerInspectorMode({
    kind: 'h3mv_multiangle',
    title: (target) => `Beat Multi-Angle Cutter · Clip ${(target?.index ?? 0) + 1}`,
    modes: ['music_video'],
    render(container) {
      const wrap = document.createElement('div');
      wrap.className = 'h3mv-panel';
      const summary = document.createElement('p');
      summary.className = 'h3cx-note';
      const applyBtn = document.createElement('button');
      applyBtn.type = 'button';
      applyBtn.className = 'h3ct-button';
      applyBtn.textContent = 'Auto-Cut Angles to Beats (0–6f Fade)';
      wrap.append(summary, applyBtn);
      container.replaceChildren(wrap);
      container._h3mvMultiSummary = summary;
      container._h3mvMultiApply = applyBtn;
    },
    onInspect(target, {editor, container}) {
      const boxes = editor?.state?.boxes ?? [];
      const idx = Number.isInteger(target?.index) ? target.index : (editor?.selected ?? 0);
      const box = boxes[idx];
      if (!box || !container?._h3mvMultiSummary) return;
      const layerCount = Array.isArray(box.layers) ? box.layers.length : 0;
      const totalAngles = 1 + layerCount;
      const bpm = Number(target?.bpm) || 120;
      const fadeFrames = Math.max(0, Math.min(6, Number(target?.fadeFrames) || 2));
      container._h3mvMultiSummary.textContent = layerCount > 0
        ? `${totalAngles} performance angles ready · ${box.frames}f @ ${bpm} BPM · ${fadeFrames}f crossfade`
        : 'Add 1–3 alternate performance layers (video-layers-1) to enable Beat Multi-Angle Cutting.';
      if (container._h3mvMultiApply) {
        container._h3mvMultiApply.disabled = layerCount === 0;
        container._h3mvMultiApply.onclick = () => {
          const plan = applyBeatMultiAngleCutToBox(box, {bpm, beatsPerCut: 2, fadeFrames});
          if (plan) {
            container._h3mvMultiSummary.textContent =
              `Applied ${plan.cuts.length} beat-synced cuts across ${totalAngles} angles (${plan.fade}f fade).`;
            editor?.commit?.();
          }
        };
      }
    },
  });

  return () => {
    unregInspector();
  };
}
