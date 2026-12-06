// ComfyUI-H3-MusicVideo Studio extension (`h3mv.studio`).
// Hooks cleanly into `window.H3CStudioPlugins` without patching `app.graphToPrompt` or colliding with `h3c.*`.

import { app } from '../../scripts/app.js';
import { registerFaceHooks } from './h3mv_face_lane.mjs';
import { registerMultiAngleHooks } from './h3mv_multiangle.mjs';
import { registerPoseHooks } from './h3mv_pose_lane.mjs';
import { registerStage3DHooks } from './h3mv_stage3d.mjs';

const STYLE_ID = 'h3mv-studio-style';

function ensureStyle() {
  if (typeof document === 'undefined' || document.getElementById(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = `
.h3mv-panel{display:flex;flex-direction:column;gap:10px;max-width:760px}
.h3mv-card{padding:10px 12px;border:1px solid #2c313c;border-radius:6px;background:#ffffff06}
.h3mv-lane-bar{display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:4px 8px;font-size:12px;color:#aab1bd;border-top:1px solid #2c313c}
.h3mv-badge{display:inline-flex;align-items:center;padding:1px 6px;border-radius:9px;background:#293e60;color:#d6e5ff;font-size:11px}
.h3mv-stage-wrap{display:flex;flex-direction:column;gap:8px;max-width:920px}
.h3mv-stage-bar{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.h3mv-stage-viewport{position:relative;width:100%;max-width:640px;aspect-ratio:16/9;background:#080a0e;border:1px solid #303846;border-radius:6px;overflow:hidden;cursor:grab}
.h3mv-stage-canvas{width:100%;height:100%;display:block}
.h3mv-ref-lane-wrap{display:flex;flex-direction:column}
.h3mv-ref-track{position:relative;height:28px;background:#11141c;border-top:1px solid #242934;overflow:hidden}
.h3mv-ref-clip{position:absolute;top:3px;bottom:3px;padding:1px 6px;border-radius:4px;font-size:11px;line-height:20px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;cursor:pointer;color:#edf5ff;border:1px solid #4ba8c8;background:#153c4a}
.h3mv-ref-clip.h3mv-ref-skeleton{border-color:#d9549c;background:#3e1c34}
.h3mv-ref-clip.h3mv-ref-face{border-color:#46d98c;background:#183a2c}
.h3mv-face-preview{display:block;width:240px;height:150px;background:#000;border:1px solid #303846;border-radius:5px;margin:6px 0}
`;
  document.head.append(style);
}

function registerMusicVideoHooks(plugins) {
  if (!plugins || plugins.__h3mvRegistered) return false;
  ensureStyle();

  plugins.registerCenterTab({
    id: 'h3mv_performance',
    label: 'Performance',
    title: 'Music Video Beat Grid, Pose Maps, and Facial Performance Status',
    modes: ['music_video'],
    render(container) {
      const wrap = document.createElement('div');
      wrap.className = 'h3mv-panel';
      const card = document.createElement('div');
      card.className = 'h3mv-card';
      const heading = document.createElement('h3');
      heading.className = 'h3cx-title';
      heading.textContent = 'H3 Music Video Studio · Companion Pack';
      const status = document.createElement('p');
      status.className = 'h3cx-note';
      status.textContent = 'Checking installed dependency tiers (/h3mv/capabilities)…';
      card.append(heading, status);
      wrap.append(card);
      container.replaceChildren(wrap);
      container._h3mvStatus = status;
    },
    async onShow({container}) {
      const status = container?._h3mvStatus;
      if (!status || typeof fetch !== 'function') return;
      try {
        const res = await fetch('/h3mv/capabilities');
        const data = await res.json();
        const ready = Object.values(data.tiers || {})
          .filter((t) => t.available)
          .map((t) => t.label);
        status.textContent = ready.length
          ? `Active tiers: ${ready.join(' · ')}`
          : 'Core Music-Video tier active.';
      } catch {
        status.textContent = 'ComfyUI-H3-MusicVideo companion server routes not reachable.';
      }
    },
  });

  plugins.registerTimelineLane({
    id: 'h3mv_performance_lane',
    label: 'MV Performance',
    modes: ['music_video'],
    render(container) {
      const bar = document.createElement('div');
      bar.className = 'h3mv-lane-bar';
      const badge = document.createElement('span');
      badge.className = 'h3mv-badge';
      badge.textContent = 'MV Mode';
      const info = document.createElement('span');
      bar.append(badge, info);
      container.replaceChildren(bar);
      container._h3mvInfo = info;
    },
    update(container, {state}) {
      const info = container?._h3mvInfo;
      if (!info) return;
      const boxes = state?.boxes ?? [];
      const singing = boxes.filter((b) => b.vocals_on_screen === true || String(b.prompt ?? '').includes('<|lyrics_start|>')).length;
      info.textContent = `${boxes.length} clip${boxes.length === 1 ? '' : 's'} · ${singing} vocal · Master audio decoupled`;
    },
  });

  plugins.registerPromptTemplate({
    id: 'h3mv_performance_preset',
    label: 'MV Performance Form',
    description: 'Insert structured Music Video performance preset (Style Plate, Artist Look, Stem Physics, Vocal Tag)',
    modes: ['music_video'],
    apply(box) {
      box.vocals_on_screen = true;
      box.prompt = [
        'Style Plate: Visual style and artist identity locked to @image1.',
        '[Shot 1] Medium close-up of the artist from @image1 performing on beat; lighting pulses and atmospheric particles react to @audio1 rhythm.',
        'Artist Vocals: <|lyrics_start|>Insert lyric line here<|lyrics_end|>.',
      ].join('\n');
    },
  });

  plugins.registerPromptTemplate({
    id: 'h3mv_vocal_closeup',
    label: 'Vocal Close-Up',
    description: 'Configure selected clip for front-facing singing with <|lyrics_start|> and vocals_on_screen',
    modes: ['music_video'],
    apply(box) {
      box.vocals_on_screen = true;
      if (!String(box.prompt ?? '').includes('<|lyrics_start|>')) {
        const prefix = (box.prompt || '').trim();
        const line = '[Shot 1] Tight close-up of the artist from @image1 singing into camera: <|lyrics_start|>Insert lyrics here<|lyrics_end|>.';
        box.prompt = prefix ? `${prefix}\n${line}` : line;
      }
    },
  });

  plugins.registerPromptTemplate({
    id: 'h3mv_pose_plus_face',
    label: 'Body @video1 + Face @video2',
    description: 'Drive selected clip simultaneously from full-body DWPose skeleton (@video1) and 478-pt MediaPipe head+face mesh (@video2)',
    modes: ['music_video'],
    apply(box) {
      box.vocals_on_screen = true;
      box.prompt = [
        '[Shot 1] Dynamic medium performance of the artist from @image1 following the full-body choreography, arms, and stance from the DWPose skeleton in @video1,',
        'while simultaneously performing the exact head motion, furrowed eyebrows, eye gaze, and expressive singing lips tracked by the 478-point facial landmark reference in @video2:',
        '<|lyrics_start|>Insert chorus lyrics here<|lyrics_end|>.',
      ].join(' ');
    },
  });

  plugins.registerPromptTemplate({
    id: 'h3mv_instrumental_cut',
    label: 'Instrumental / Lips Closed',
    description: 'Mark selected clip as non-vocal (rear/environment/dance shot with closed lips)',
    modes: ['music_video'],
    apply(box) {
      delete box.vocals_on_screen;
      const prefix = (box.prompt || '').trim();
      if (!prefix) {
        box.prompt = '[Shot 1] Wide atmospheric shot of @image1 in motion, lips closed during the instrumental break, lighting and particles synced to @audio1.';
      }
    },
  });

  registerStage3DHooks(plugins);
  registerPoseHooks(plugins);
  registerFaceHooks(plugins);
  registerMultiAngleHooks(plugins);
  plugins.__h3mvRegistered = true;
  return true;
}

app.registerExtension({
  name: 'h3mv.studio',
  setup() {
    if (globalThis.H3CStudioPlugins) {
      registerMusicVideoHooks(globalThis.H3CStudioPlugins);
      return;
    }
    // Wait briefly if ComfyUI loads h3mv.studio before h3c.timeline.
    let attempts = 0;
    const timer = setInterval(() => {
      attempts += 1;
      if (globalThis.H3CStudioPlugins) {
        clearInterval(timer);
        registerMusicVideoHooks(globalThis.H3CStudioPlugins);
      } else if (attempts >= 40) {
        clearInterval(timer);
      }
    }, 100);
  },
});
