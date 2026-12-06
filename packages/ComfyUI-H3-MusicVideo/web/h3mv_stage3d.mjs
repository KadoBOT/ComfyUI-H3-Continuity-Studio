// Built-in Three.js 3D Previz Stage inside H3 Studio (`h3mv_stage3d` center tab).
// Supports Colored 3D Mannequins AND Colored Skeleton Lines, multi-performer color mapping (Cyan=@image1, Magenta=@image2...),
// animated/keyframed camera angles, BPM-synced dance library, live posing & motion recording, BVH/Mixamo import, and AI Director JSON.
// Uses Three.js WebGL when available with a deterministic built-in 3D Perspective Canvas2D fallback (zero external crash risk / Node-testable).

import { bvhToJointFrames, defaultRestPose, JOINT_INDEX } from './h3mv_bvh.mjs';

export const FPS = 24;

export const PERFORMER_COLORS = {
  cyan: { label: 'Cyan', hex: '#00e5ff', rgb: [0, 229, 255] },
  magenta: { label: 'Magenta', hex: '#ff2e97', rgb: [255, 46, 151] },
  yellow: { label: 'Yellow', hex: '#ffd600', rgb: [255, 214, 0] },
  lime: { label: 'Lime', hex: '#4dff4d', rgb: [77, 255, 77] },
  orange: { label: 'Orange', hex: '#ff7a00', rgb: [255, 122, 0] },
  violet: { label: 'Violet', hex: '#b066ff', rgb: [176, 102, 255] },
};

export const COLOR_ORDER = ['cyan', 'magenta', 'yellow', 'lime'];

export const DANCE_MOVES = [
  { id: 'hip_hop_bounce', label: 'Hip-Hop Bounce' },
  { id: 'chorus_arms_wave', label: 'Chorus Arms Wave' },
  { id: 'pop_step_touch', label: 'Pop Step-Touch' },
  { id: 'spin_turn', label: '360° Spin Turn' },
  { id: 'dramatic_reach', label: 'Dramatic Reach' },
  { id: 'mic_stand_vocal', label: 'Vocal Performance' },
  { id: 'duo_mirror_dance', label: 'Duo Mirror Choreography' },
  { id: 'jump_drop', label: 'Beat Drop Jump' },
  { id: 'idle_groove', label: 'Subtle Idle Groove' },
  { id: 't_pose', label: 'Neutral T-Pose' },
];

export const CAMERA_PRESETS = {
  medium_front: { label: 'Medium Front', pos: [0, 1.38, 3.45], endPos: [0, 1.38, 3.45], target: [0, 1.06, 0], endTarget: [0, 1.06, 0], fov: 44 },
  wide_stage: { label: 'Wide Stage', pos: [0, 1.65, 5.2], endPos: [0, 1.65, 5.2], target: [0, 0.98, 0], endTarget: [0, 0.98, 0], fov: 48 },
  low_hero: { label: 'Low-Angle Hero', pos: [-0.45, 0.68, 3.25], endPos: [0.45, 0.72, 3.15], target: [0, 1.18, 0], endTarget: [0, 1.18, 0], fov: 42 },
  dolly_in: { label: 'Dolly Push-In', pos: [0, 1.48, 4.65], endPos: [0, 1.4, 2.55], target: [0, 1.04, 0], endTarget: [0, 1.18, 0], fov: 44 },
  orbit_360: { label: 'Smooth Orbit', pos: [-1.8, 1.48, 3.4], endPos: [1.8, 1.48, 3.4], target: [0, 1.02, 0], endTarget: [0, 1.02, 0], fov: 45 },
  side_profile: { label: 'Side Profile', pos: [3.5, 1.35, 1.1], endPos: [3.2, 1.38, 1.55], target: [0, 1.04, 0], endTarget: [0, 1.04, 0], fov: 42 },
  high_crane: { label: 'High Crane Down', pos: [0.8, 3.2, 4.1], endPos: [-0.3, 1.7, 3.5], target: [0, 0.95, 0], endTarget: [0, 1.05, 0], fov: 46 },
};

const LIMB_SEGMENTS = [
  ['pelvis', 'spine', 0.12, 0.11],
  ['spine', 'chest', 0.115, 0.15],
  ['chest', 'neck', 0.065, 0.055],
  ['neck', 'head', 0.058, 0.095],
  ['chest', 'l_shoulder', 0.07, 0.065],
  ['chest', 'r_shoulder', 0.07, 0.065],
  ['l_shoulder', 'l_elbow', 0.055, 0.046],
  ['l_elbow', 'l_wrist', 0.044, 0.035],
  ['r_shoulder', 'r_elbow', 0.055, 0.046],
  ['r_elbow', 'r_wrist', 0.044, 0.035],
  ['pelvis', 'l_hip', 0.085, 0.075],
  ['pelvis', 'r_hip', 0.085, 0.075],
  ['l_hip', 'l_knee', 0.075, 0.058],
  ['l_knee', 'l_ankle', 0.055, 0.042],
  ['l_ankle', 'l_foot', 0.04, 0.032],
  ['r_hip', 'r_knee', 0.075, 0.058],
  ['r_knee', 'r_ankle', 0.055, 0.042],
  ['r_ankle', 'r_foot', 0.04, 0.032],
];

export function createDefaultStageSpec({ frames = 73, bpm = 120, renderMode = 'mannequin' } = {}) {
  return {
    version: 1,
    fps: FPS,
    frames: Math.max(1, Math.round(Number(frames) || 73)),
    width: 768,
    height: 448,
    bpm: Number(bpm) || 120,
    render_mode: renderMode === 'skeleton' ? 'skeleton' : 'mannequin',
    show_floor: true,
    performers: [
      {
        id: 'p1',
        image_slot: 'image1',
        color: 'cyan',
        label: 'Lead',
        position: [0, 0, 0],
        rotation_y: 0,
        scale: 1.0,
        dance_move: 'hip_hop_bounce',
        phase_offset: 0,
        energy: 1.0,
        keyframes: [],
      },
    ],
    camera: {
      preset: 'medium_front',
      fov: 44,
      keyframes: [],
    },
  };
}

export function buildStageDirective(spec, slot = 'video1') {
  const mode = spec?.render_mode === 'skeleton' ? 'skeleton' : 'mannequin';
  const noun = mode === 'mannequin' ? 'mannequin' : 'skeleton';
  const mapping = (spec?.performers || [])
    .map((p) => `${p.color || 'cyan'} ${noun} = @${String(p.image_slot || 'image1').replace(/^@/, '')}${p.label ? ` (${p.label})` : ''}`)
    .join(', ');
  if (mode === 'mannequin') {
    return `Follow the exact full-body choreography, limb trajectories, camera framing, and spatial blocking of the color-coded 3D mannequins in @${slot} (${mapping}).`;
  }
  return `Follow the exact full-body choreography, arm and leg trajectories, and stance of the color-coded skeletons in @${slot} (${mapping}). Use the stick-figure guide strictly as an invisible motion blueprint; never draw glowing lines, bones, or wireframe markings on the performer's clothes or skin.`;
}

export function evalProceduralPose(move, beatPhase, energy = 1.0) {
  const j = defaultRestPose().map((p) => [...p]);
  const e = Math.max(0, Math.min(2, Number(energy) || 1));
  const tau = Math.PI * 2;
  const b1 = Math.sin(beatPhase * tau);
  const b1c = Math.cos(beatPhase * tau);
  const b2 = Math.sin(beatPhase * tau * 0.5);
  const b2c = Math.cos(beatPhase * tau * 0.5);

  if (move === 't_pose') {
    j[JOINT_INDEX.l_elbow] = [0.46, 1.4, 0];
    j[JOINT_INDEX.l_wrist] = [0.74, 1.4, 0];
    j[JOINT_INDEX.r_elbow] = [-0.46, 1.4, 0];
    j[JOINT_INDEX.r_wrist] = [-0.74, 1.4, 0];
    return j;
  }

  let bounce = 0, swayX = 0, twistY = 0, leanZ = 0;
  if (move === 'hip_hop_bounce') {
    bounce = -Math.abs(b1) * 0.11 * e;
    swayX = b2 * 0.16 * e;
    twistY = b2 * 0.24 * e;
    j[JOINT_INDEX.l_elbow] = [0.34 + 0.12 * b2 * e, 1.24 + 0.18 * b1 * e, 0.22 * e];
    j[JOINT_INDEX.l_wrist] = [0.24 + 0.2 * b2c * e, 1.44 + 0.22 * b1 * e, 0.36 * e];
    j[JOINT_INDEX.r_elbow] = [-0.34 + 0.12 * b2 * e, 1.18 - 0.14 * b1 * e, 0.2 * e];
    j[JOINT_INDEX.r_wrist] = [-0.26 - 0.16 * b2 * e, 1.3 - 0.18 * b1 * e, 0.34 * e];
  } else if (move === 'chorus_arms_wave') {
    bounce = -0.05 * (0.5 + 0.5 * b1c) * e;
    swayX = b2 * 0.22 * e;
    j[JOINT_INDEX.l_elbow] = [0.42, 1.56 + 0.14 * b2 * e, 0.1];
    j[JOINT_INDEX.l_wrist] = [0.52 + 0.14 * b2c * e, 1.84 + 0.16 * b2 * e, 0.14];
    j[JOINT_INDEX.r_elbow] = [-0.42, 1.56 - 0.14 * b2 * e, 0.1];
    j[JOINT_INDEX.r_wrist] = [-0.52 + 0.14 * b2c * e, 1.84 - 0.16 * b2 * e, 0.14];
  } else if (move === 'pop_step_touch') {
    swayX = b2 * 0.32 * e;
    bounce = -Math.abs(b1) * 0.07 * e;
    const clap = Math.max(0, b1c) * e;
    j[JOINT_INDEX.l_wrist] = [0.28 - 0.2 * clap, 1.36 + 0.08 * clap, 0.26 + 0.14 * clap];
    j[JOINT_INDEX.r_wrist] = [-0.28 + 0.2 * clap, 1.36 + 0.08 * clap, 0.26 + 0.14 * clap];
  } else if (move === 'spin_turn') {
    twistY = beatPhase * 0.5 * tau;
    j[JOINT_INDEX.l_elbow] = [0.44, 1.36, 0.08];
    j[JOINT_INDEX.l_wrist] = [0.66, 1.42, 0.16];
    j[JOINT_INDEX.r_elbow] = [-0.4, 1.28, 0.12];
    j[JOINT_INDEX.r_wrist] = [-0.54, 1.34, 0.26];
  } else if (move === 'dramatic_reach') {
    leanZ = (0.14 + 0.1 * b2) * e;
    j[JOINT_INDEX.r_elbow] = [-0.22, 1.38, 0.36 * e];
    j[JOINT_INDEX.r_wrist] = [-0.08, 1.48 + 0.08 * b2 * e, 0.68 * e];
  } else if (move === 'mic_stand_vocal') {
    bounce = -0.03 * Math.abs(b1) * e;
    j[JOINT_INDEX.r_elbow] = [-0.24, 1.24, 0.2];
    j[JOINT_INDEX.r_wrist] = [-0.05, 1.48, 0.24];
    j[JOINT_INDEX.l_wrist] = [0.46 + 0.12 * b2c * e, 1.42 + 0.16 * b2 * e, 0.32];
  } else if (move === 'duo_mirror_dance') {
    swayX = 0.28 * b2 * e;
    bounce = -0.09 * Math.abs(b1) * e;
    j[JOINT_INDEX.l_wrist] = [0.44 + 0.28 * b2 * e, 1.62 + 0.22 * b2 * e, 0.24];
    j[JOINT_INDEX.r_wrist] = [-0.44 + 0.28 * b2 * e, 1.62 - 0.22 * b2 * e, 0.24];
  } else if (move === 'jump_drop') {
    const pm = ((beatPhase % 2) + 2) % 2;
    bounce = pm < 0.45 ? -0.24 * (pm / 0.45) * e : pm < 1.15 ? Math.sin(((pm - 0.45) / 0.7) * Math.PI) * 0.42 * e : -0.14 * (1 - (pm - 1.15) / 0.85) * e;
  } else {
    bounce = -0.025 * Math.abs(b1) * e;
    swayX = 0.06 * b2 * e;
  }

  for (const name of ['pelvis', 'spine', 'chest', 'neck', 'head', 'l_shoulder', 'l_elbow', 'l_wrist', 'r_shoulder', 'r_elbow', 'r_wrist', 'l_hip', 'r_hip']) {
    const idx = JOINT_INDEX[name];
    j[idx][0] += swayX * (name === 'pelvis' ? 0.6 : 1.0);
    j[idx][1] += bounce;
    if (name !== 'pelvis') j[idx][2] += leanZ;
  }
  if (Math.abs(twistY) > 1e-4) {
    const c = Math.cos(twistY), s = Math.sin(twistY);
    for (let i = 0; i < j.length; i += 1) {
      const [x, y, z] = j[i];
      j[i] = [c * x + s * z, y, -s * x + c * z];
    }
  }
  return j;
}

function smoothstep(t) {
  const c = Math.max(0, Math.min(1, t));
  return c * c * (3 - 2 * c);
}

export function evalCameraAtFrame(cameraSpec, frameIdx, totalFrames) {
  const preset = CAMERA_PRESETS[cameraSpec?.preset] || CAMERA_PRESETS.medium_front;
  const kfs = Array.isArray(cameraSpec?.keyframes) && cameraSpec.keyframes.length ? cameraSpec.keyframes : null;
  if (kfs) {
    const ordered = [...kfs].sort((a, b) => (a.frame || 0) - (b.frame || 0));
    let k0 = ordered[0], k1 = ordered[ordered.length - 1], alpha = 0;
    if (frameIdx <= (k0.frame || 0)) k1 = k0;
    else if (frameIdx >= (k1.frame || 0)) k0 = k1;
    else {
      for (let i = 0; i < ordered.length - 1; i += 1) {
        if ((ordered[i].frame || 0) <= frameIdx && frameIdx <= (ordered[i + 1].frame || 0)) {
          k0 = ordered[i]; k1 = ordered[i + 1];
          alpha = smoothstep((frameIdx - (k0.frame || 0)) / Math.max(1e-5, (k1.frame || 0) - (k0.frame || 0)));
          break;
        }
      }
    }
    const lerp3 = (a, b) => [a[0] * (1 - alpha) + b[0] * alpha, a[1] * (1 - alpha) + b[1] * alpha, a[2] * (1 - alpha) + b[2] * alpha];
    return {
      pos: lerp3(k0.pos || preset.pos, k1.pos || preset.pos),
      target: lerp3(k0.target || preset.target, k1.target || preset.target),
      fov: (k0.fov || preset.fov) * (1 - alpha) + (k1.fov || preset.fov) * alpha,
    };
  }
  const u = frameIdx / Math.max(1, totalFrames - 1);
  if (cameraSpec?.preset === 'orbit_360') {
    const ang = ((-37.5 + 75 * smoothstep(u)) * Math.PI) / 180;
    return { pos: [Math.sin(ang) * 3.85, 1.48, Math.cos(ang) * 3.85], target: [0, 1.02, 0], fov: cameraSpec?.fov || 45 };
  }
  const s = smoothstep(u);
  const lerp3 = (a, b) => [a[0] * (1 - s) + b[0] * s, a[1] * (1 - s) + b[1] * s, a[2] * (1 - s) + b[2] * s];
  return {
    pos: lerp3(preset.pos, preset.endPos || preset.pos),
    target: lerp3(preset.target, preset.endTarget || preset.target),
    fov: cameraSpec?.fov || preset.fov,
  };
}

function evalPerformerAtFrame(performer, frameIdx, bpm, bvhCache) {
  let joints;
  if (performer.bvh_text && bvhCache?.has(performer.id)) {
    const seq = bvhCache.get(performer.id);
    joints = seq[Math.min(frameIdx, seq.length - 1)].map((p) => [...p]);
  } else {
    const beat = (frameIdx / FPS) * ((bpm || 120) / 60) + (Number(performer.phase_offset) || 0);
    joints = evalProceduralPose(performer.dance_move || 'hip_hop_bounce', beat, performer.energy ?? 1.0);
  }
  // Apply recorded pose keyframes if present (mirrors previz3d.py: supports additive/absolute joints + position).
  if (Array.isArray(performer.keyframes) && performer.keyframes.length) {
    const ordered = [...performer.keyframes].sort((a, b) => (a.frame || 0) - (b.frame || 0));
    let k0 = ordered[0], k1 = ordered[ordered.length - 1], alpha = 0;
    if (frameIdx <= (k0.frame || 0)) k1 = k0;
    else if (frameIdx >= (k1.frame || 0)) k0 = k1;
    else {
      for (let i = 0; i < ordered.length - 1; i += 1) {
        if ((ordered[i].frame || 0) <= frameIdx && frameIdx <= (ordered[i + 1].frame || 0)) {
          k0 = ordered[i]; k1 = ordered[i + 1];
          alpha = smoothstep((frameIdx - (k0.frame || 0)) / Math.max(1e-5, (k1.frame || 0) - (k0.frame || 0)));
          break;
        }
      }
    }
    const keys = new Set([...Object.keys(k0.joints || {}), ...Object.keys(k1.joints || {})]);
    const isAbsolute = Boolean(k0.absolute || k1.absolute);
    for (const name of keys) {
      const ji = JOINT_INDEX[name];
      if (ji == null) continue;
      const a = k0.joints?.[name] || [0, 0, 0];
      const b = k1.joints?.[name] || [0, 0, 0];
      const vx = a[0] * (1 - alpha) + b[0] * alpha;
      const vy = a[1] * (1 - alpha) + b[1] * alpha;
      const vz = a[2] * (1 - alpha) + b[2] * alpha;
      if (isAbsolute) {
        joints[ji] = [vx, vy, vz];
      } else {
        joints[ji][0] += vx;
        joints[ji][1] += vy;
        joints[ji][2] += vz;
      }
    }
    if (k0.position || k1.position) {
      const pa = k0.position || [0, 0, 0];
      const pb = k1.position || [0, 0, 0];
      const dx = pa[0] * (1 - alpha) + pb[0] * alpha;
      const dy = pa[1] * (1 - alpha) + pb[1] * alpha;
      const dz = pa[2] * (1 - alpha) + pb[2] * alpha;
      for (let i = 0; i < joints.length; i += 1) {
        joints[i][0] += dx;
        joints[i][1] += dy;
        joints[i][2] += dz;
      }
    }
  }
  const sc = Number(performer.scale) || 1.0;
  const ry = ((Number(performer.rotation_y) || 0) * Math.PI) / 180;
  const c = Math.cos(ry), s = Math.sin(ry);
  const [px, py, pz] = performer.position || [0, 0, 0];
  return joints.map(([x, y, z]) => {
    const sx = x * sc, sy = y * sc, sz = z * sc;
    return [c * sx + s * sz + px, sy + py, -s * sx + c * sz + pz];
  });
}

// Software 3D Perspective Canvas2D Renderer (identical camera math to previz3d.py; runs offline and in tests).
export function drawStage2D(canvas, spec, frameIdx, { orbitYaw = 0, orbitPitch = 0, orbitZoom = 1, bvhCache = null } = {}) {
  const ctx = canvas?.getContext?.('2d');
  if (!ctx) return false;
  const w = canvas.width || 480;
  const h = canvas.height || 270;
  const mode = spec.render_mode === 'skeleton' ? 'skeleton' : 'mannequin';
  ctx.fillStyle = mode === 'mannequin' ? '#080a0e' : '#000000';
  ctx.fillRect(0, 0, w, h);

  const cam = evalCameraAtFrame(spec.camera, frameIdx, spec.frames || 73);
  // Apply interactive orbit offset when user drags the 3D stage
  const rel = [cam.pos[0] - cam.target[0], cam.pos[1] - cam.target[1], cam.pos[2] - cam.target[2]];
  const rDist = Math.hypot(rel[0], rel[1], rel[2]) * Math.max(0.35, Math.min(3.0, orbitZoom));
  const baseYaw = Math.atan2(rel[0], rel[2]) + orbitYaw;
  const basePitch = Math.max(-1.2, Math.min(1.2, Math.asin(Math.max(-0.99, Math.min(0.99, rel[1] / Math.max(1e-4, Math.hypot(rel[0], rel[1], rel[2]))))) + orbitPitch));
  const camPos = [
    cam.target[0] + Math.sin(baseYaw) * Math.cos(basePitch) * rDist,
    cam.target[1] + Math.sin(basePitch) * rDist,
    cam.target[2] + Math.cos(baseYaw) * Math.cos(basePitch) * rDist,
  ];
  const fwdRaw = [cam.target[0] - camPos[0], cam.target[1] - camPos[1], cam.target[2] - camPos[2]];
  const fn = Math.hypot(...fwdRaw) || 1;
  const fwd = fwdRaw.map((v) => v / fn);
  const rightRaw = [fwd[1] * 0 - fwd[2] * 1, fwd[2] * 0 - fwd[0] * 0, fwd[0] * 1 - fwd[1] * 0];
  // cross(fwd, [0,1,0]) = [-fwd[2], 0, fwd[0]]
  const rr = [-fwd[2], 0, fwd[0]];
  const rn = Math.hypot(...rr) || 1;
  const right = rr.map((v) => v / rn);
  const up = [
    right[1] * fwd[2] - right[2] * fwd[1],
    right[2] * fwd[0] - right[0] * fwd[2],
    right[0] * fwd[1] - right[1] * fwd[0],
  ];
  const focal = (h * 0.5) / Math.tan(((cam.fov || 44) * Math.PI) / 360);
  const project = (pt) => {
    const dx = pt[0] - camPos[0], dy = pt[1] - camPos[1], dz = pt[2] - camPos[2];
    const z = dx * fwd[0] + dy * fwd[1] + dz * fwd[2];
    if (z <= 0.15) return null;
    const x = dx * right[0] + dy * right[1] + dz * right[2];
    const y = dx * up[0] + dy * up[1] + dz * up[2];
    return [w * 0.5 + (x / z) * focal, h * 0.5 - (y / z) * focal, z];
  };

  if (mode === 'mannequin' && spec.show_floor !== false) {
    ctx.strokeStyle = '#1b202b';
    ctx.lineWidth = 1;
    for (let g = -4; g <= 4; g += 1) {
      const a = project([g, 0, -4]), b = project([g, 0, 4]);
      if (a && b) { ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); ctx.stroke(); }
      const c = project([-4, 0, g]), d = project([4, 0, g]);
      if (c && d) { ctx.beginPath(); ctx.moveTo(c[0], c[1]); ctx.lineTo(d[0], d[1]); ctx.stroke(); }
    }
  }

  const queue = [];
  for (const p of spec.performers || []) {
    const joints = evalPerformerAtFrame(p, frameIdx, spec.bpm || 120, bvhCache);
    const col = PERFORMER_COLORS[p.color] || PERFORMER_COLORS.cyan;
    const sc = Number(p.scale) || 1.0;
    for (const [ja, jb, ra, rb] of LIMB_SEGMENTS) {
      const pa = project(joints[JOINT_INDEX[ja]]), pb = project(joints[JOINT_INDEX[jb]]);
      if (!pa || !pb) continue;
      queue.push({ z: 0.5 * (pa[2] + pb[2]), pa, pb, ra: (ra * sc / pa[2]) * focal, rb: (rb * sc / pb[2]) * focal, hex: col.hex, rgb: col.rgb, isHead: jb === 'head' });
    }
  }
  queue.sort((a, b) => b.z - a.z);
  for (const seg of queue) {
    if (mode === 'mannequin') {
      const width = Math.max(3, seg.ra + seg.rb);
      ctx.lineCap = 'round';
      ctx.strokeStyle = `rgb(${Math.round(seg.rgb[0] * 0.52)},${Math.round(seg.rgb[1] * 0.52)},${Math.round(seg.rgb[2] * 0.52)})`;
      ctx.lineWidth = width + 3;
      ctx.beginPath(); ctx.moveTo(seg.pa[0], seg.pa[1]); ctx.lineTo(seg.pb[0], seg.pb[1]); ctx.stroke();
      ctx.strokeStyle = seg.hex;
      ctx.lineWidth = width;
      ctx.beginPath(); ctx.moveTo(seg.pa[0], seg.pa[1]); ctx.lineTo(seg.pb[0], seg.pb[1]); ctx.stroke();
      if (seg.isHead) {
        const hr = Math.max(5, seg.rb * 1.15);
        ctx.fillStyle = seg.hex;
        ctx.beginPath(); ctx.arc(seg.pb[0], seg.pb[1], hr, 0, Math.PI * 2); ctx.fill();
      }
    } else {
      ctx.lineCap = 'round';
      ctx.strokeStyle = seg.hex;
      ctx.lineWidth = Math.max(2, Math.round(3.5 * (3.5 / Math.max(1.2, seg.z))));
      ctx.beginPath(); ctx.moveTo(seg.pa[0], seg.pa[1]); ctx.lineTo(seg.pb[0], seg.pb[1]); ctx.stroke();
      ctx.fillStyle = '#ffffff';
      ctx.beginPath(); ctx.arc(seg.pb[0], seg.pb[1], seg.isHead ? 4.5 : 2.5, 0, Math.PI * 2); ctx.fill();
    }
  }
  return true;
}

// Optional real Three.js WebGL renderer controller (activates automatically when THREE is present or loadable).
async function tryLoadThree() {
  if (globalThis.THREE?.Scene) return globalThis.THREE;
  if (typeof window === 'undefined' || typeof document === 'undefined') return null;
  try {
    const mod = await import(/* @vite-ignore */ 'https://unpkg.com/three@0.170.0/build/three.module.min.js');
    if (mod?.Scene) return mod;
  } catch {
    // Offline or restricted CSP: gracefully use built-in Canvas2D 3D perspective engine.
  }
  return null;
}

class ThreeStageRenderer {
  constructor(THREE, container, width, height) {
    this.THREE = THREE;
    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color(0x080a0e);
    this.camera = new THREE.PerspectiveCamera(44, width / height, 0.1, 100);
    this.renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true });
    this.renderer.setSize(width, height, false);
    this.canvas = this.renderer.domElement;
    this.canvas.className = 'h3mv-stage-canvas';
    this.grid = new THREE.GridHelper(8, 8, 0x2a3444, 0x1a1e26);
    this.scene.add(this.grid);
    const hemi = new THREE.HemisphereLight(0xffffff, 0x222630, 0.9);
    const dir = new THREE.DirectionalLight(0xffffff, 1.15);
    dir.position.set(3, 6, 4);
    this.scene.add(hemi, dir);
    this.root = new THREE.Group();
    this.scene.add(this.root);
    container.replaceChildren(this.canvas);
  }

  _clearRoot() {
    const disposedMaterials = new Set();
    while (this.root.children.length) {
      const child = this.root.children[0];
      this.root.remove(child);
      child.geometry?.dispose?.();
      const mats = Array.isArray(child.material) ? child.material : (child.material ? [child.material] : []);
      for (const m of mats) {
        if (m && !disposedMaterials.has(m)) {
          disposedMaterials.add(m);
          m.dispose?.();
        }
      }
    }
  }

  dispose() {
    this._clearRoot();
    this.grid?.geometry?.dispose?.();
    if (Array.isArray(this.grid?.material)) this.grid.material.forEach((m) => m?.dispose?.());
    else this.grid?.material?.dispose?.();
    this.renderer?.dispose?.();
  }

  render(spec, frameIdx, { orbitYaw = 0, orbitPitch = 0, orbitZoom = 1, bvhCache = null } = {}) {
    const THREE = this.THREE;
    const mode = spec.render_mode === 'skeleton' ? 'skeleton' : 'mannequin';
    this.scene.background.setHex(mode === 'mannequin' ? 0x080a0e : 0x000000);
    this.grid.visible = mode === 'mannequin' && spec.show_floor !== false;

    const cam = evalCameraAtFrame(spec.camera, frameIdx, spec.frames || 73);
    const rel = [cam.pos[0] - cam.target[0], cam.pos[1] - cam.target[1], cam.pos[2] - cam.target[2]];
    const rDist = Math.hypot(...rel) * Math.max(0.35, Math.min(3.0, orbitZoom));
    const yaw = Math.atan2(rel[0], rel[2]) + orbitYaw;
    const pitch = Math.max(-1.2, Math.min(1.2, Math.asin(Math.max(-0.99, Math.min(0.99, rel[1] / Math.max(1e-4, Math.hypot(...rel))))) + orbitPitch));
    this.camera.fov = cam.fov || 44;
    this.camera.updateProjectionMatrix();
    this.camera.position.set(
      cam.target[0] + Math.sin(yaw) * Math.cos(pitch) * rDist,
      cam.target[1] + Math.sin(pitch) * rDist,
      cam.target[2] + Math.cos(yaw) * Math.cos(pitch) * rDist,
    );
    this.camera.lookAt(cam.target[0], cam.target[1], cam.target[2]);

    this._clearRoot();
    const upVec = new THREE.Vector3(0, 1, 0);

    for (const p of spec.performers || []) {
      const joints = evalPerformerAtFrame(p, frameIdx, spec.bpm || 120, bvhCache);
      const col = PERFORMER_COLORS[p.color] || PERFORMER_COLORS.cyan;
      const colorHex = Number.parseInt(col.hex.slice(1), 16);
      const sc = Number(p.scale) || 1.0;

      if (mode === 'mannequin') {
        const mat = new THREE.MeshStandardMaterial({ color: colorHex, roughness: 0.35, metalness: 0.08 });
        for (const [ja, jb, ra, rb] of LIMB_SEGMENTS) {
          const va = new THREE.Vector3(...joints[JOINT_INDEX[ja]]);
          const vb = new THREE.Vector3(...joints[JOINT_INDEX[jb]]);
          const dir = new THREE.Vector3().subVectors(vb, va);
          const len = dir.length();
          if (len < 1e-4) continue;
          const geom = new THREE.CylinderGeometry(rb * sc, ra * sc, len, 10);
          const mesh = new THREE.Mesh(geom, mat);
          mesh.position.copy(va).addScaledVector(dir, 0.5);
          mesh.quaternion.setFromUnitVectors(upVec, dir.clone().normalize());
          this.root.add(mesh);
        }
        const headV = new THREE.Vector3(...joints[JOINT_INDEX.head]);
        const headMesh = new THREE.Mesh(new THREE.SphereGeometry(0.115 * sc, 14, 12), mat);
        headMesh.scale.set(0.88, 1.08, 0.92);
        headMesh.position.copy(headV);
        this.root.add(headMesh);
      } else {
        const positions = [];
        for (const [ja, jb] of LIMB_SEGMENTS) {
          positions.push(...joints[JOINT_INDEX[ja]], ...joints[JOINT_INDEX[jb]]);
        }
        const geom = new THREE.BufferGeometry();
        geom.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3));
        const lines = new THREE.LineSegments(geom, new THREE.LineBasicMaterial({ color: colorHex, linewidth: 2 }));
        this.root.add(lines);
        const dotMat = new THREE.MeshBasicMaterial({ color: 0xffffff });
        for (let i = 0; i < joints.length; i += 1) {
          const dot = new THREE.Mesh(new THREE.SphereGeometry(i === JOINT_INDEX.head ? 0.045 * sc : 0.024 * sc, 8, 8), dotMat);
          dot.position.set(...joints[i]);
          this.root.add(dot);
        }
      }
    }
    this.renderer.render(this.scene, this.camera);
  }
}

export function upsertReferenceLane(state, laneClip) {
  state.reference_lanes ??= [];
  const idx = state.reference_lanes.findIndex((item) => item.id === laneClip.id);
  if (idx >= 0) state.reference_lanes[idx] = laneClip;
  else state.reference_lanes.push(laneClip);
  return laneClip;
}

export function registerStage3DHooks(plugins) {
  return plugins.registerCenterTab({
    id: 'h3mv_stage3d',
    label: '3D Stage',
    title: 'Built-in Three.js 3D Previz Stage (Colored 3D Mannequins & Colored Skeleton Lines for @video1)',
    modes: ['music_video'],
    render(container, ctx = {}) {
      if (ctx?.studio) container._h3mvStudio = ctx.studio;
      if (ctx?.host) container._h3mvHost = ctx.host;
      if (ctx?.editor) container._h3mvEditor = ctx.editor;
      const spec = createDefaultStageSpec();
      const bvhCache = new Map();
      let currentFrame = 0;
      let selectedPerformerIdx = 0;
      let playing = false;
      let recording = false;
      let playTimer = null;
      let orbitYaw = 0, orbitPitch = 0, orbitZoom = 1;
      let threeRenderer = null;

      const wrap = document.createElement('div');
      wrap.className = 'h3mv-stage-wrap';

      const header = document.createElement('div');
      header.className = 'h3mv-stage-bar';
      const title = document.createElement('strong');
      title.textContent = '3D Previz Stage · @video1';
      const engineBadge = document.createElement('span');
      engineBadge.className = 'h3mv-badge';
      engineBadge.textContent = '3D Canvas';

      // Render Mode Toggle: Colored 3D Mannequins vs Colored Skeleton Lines!
      const modeToggle = document.createElement('select');
      modeToggle.className = 'h3ct-select';
      modeToggle.setAttribute('aria-label', '@video1 Render Mode');
      for (const [val, txt] of [
        ['mannequin', '@video1 Mode: Colored 3D Mannequins'],
        ['skeleton', '@video1 Mode: Colored Skeleton Lines'],
      ]) {
        const opt = document.createElement('option');
        opt.value = val; opt.textContent = txt;
        modeToggle.append(opt);
      }

      const playBtn = document.createElement('button');
      playBtn.type = 'button'; playBtn.className = 'h3ct-button'; playBtn.textContent = '▶ Play';
      const recBtn = document.createElement('button');
      recBtn.type = 'button'; recBtn.className = 'h3ct-button'; recBtn.textContent = '● Record';
      recBtn.title = 'Record live posing / camera adjustments as keyframes while scrubbing or playing';
      const bakeBtn = document.createElement('button');
      bakeBtn.type = 'button'; bakeBtn.className = 'h3ct-button h3ct-primary';
      bakeBtn.textContent = 'Bake to Timeline (@video1)';
      header.append(title, engineBadge, modeToggle, playBtn, recBtn, bakeBtn);

      const viewportBox = document.createElement('div');
      viewportBox.className = 'h3mv-stage-viewport';
      const canvas = document.createElement('canvas');
      canvas.className = 'h3mv-stage-canvas';
      canvas.width = 512; canvas.height = 288;
      viewportBox.append(canvas);

      const scrubRow = document.createElement('div');
      scrubRow.className = 'h3mv-stage-bar';
      const frameSlider = document.createElement('input');
      frameSlider.type = 'range'; frameSlider.min = '0'; frameSlider.max = String(spec.frames - 1); frameSlider.value = '0';
      frameSlider.style.flex = '1';
      const frameLabel = document.createElement('span');
      frameLabel.className = 'h3cx-note';
      const bpmInput = document.createElement('input');
      bpmInput.type = 'number'; bpmInput.className = 'h3ct-number'; bpmInput.value = '120'; bpmInput.min = '40'; bpmInput.max = '240';
      bpmInput.title = 'BPM';
      const camPreset = document.createElement('select');
      camPreset.className = 'h3ct-select'; camPreset.setAttribute('aria-label', 'Camera angle preset');
      for (const [id, info] of Object.entries(CAMERA_PRESETS)) {
        const opt = document.createElement('option'); opt.value = id; opt.textContent = `Cam: ${info.label}`; camPreset.append(opt);
      }
      const addCamKfBtn = document.createElement('button');
      addCamKfBtn.type = 'button'; addCamKfBtn.className = 'h3ct-button'; addCamKfBtn.textContent = '+ Cam Keyframe';
      scrubRow.append(frameLabel, frameSlider, bpmInput, camPreset, addCamKfBtn);

      // Performer & Choreography Controls
      const perfBar = document.createElement('div');
      perfBar.className = 'h3mv-card';
      const perfHead = document.createElement('div');
      perfHead.className = 'h3mv-stage-bar';
      const perfSelect = document.createElement('select');
      perfSelect.className = 'h3ct-select'; perfSelect.setAttribute('aria-label', 'Active performer');
      const addPerfBtn = document.createElement('button');
      addPerfBtn.type = 'button'; addPerfBtn.className = 'h3ct-button'; addPerfBtn.textContent = '+ Performer';
      const remPerfBtn = document.createElement('button');
      remPerfBtn.type = 'button'; remPerfBtn.className = 'h3ct-button'; remPerfBtn.textContent = 'Remove';
      const moveSelect = document.createElement('select');
      moveSelect.className = 'h3ct-select'; moveSelect.setAttribute('aria-label', 'BPM Dance Move');
      for (const mv of DANCE_MOVES) {
        const opt = document.createElement('option'); opt.value = mv.id; opt.textContent = mv.label; moveSelect.append(opt);
      }
      const bvhUpload = document.createElement('input');
      bvhUpload.type = 'file'; bvhUpload.accept = '.bvh'; bvhUpload.hidden = true;
      const bvhBtn = document.createElement('button');
      bvhBtn.type = 'button'; bvhBtn.className = 'h3ct-button'; bvhBtn.textContent = 'Import .BVH / Mixamo';
      bvhBtn.addEventListener('click', () => bvhUpload.click());
      perfHead.append(perfSelect, addPerfBtn, remPerfBtn, moveSelect, bvhBtn, bvhUpload);

      const poseRow = document.createElement('div');
      poseRow.className = 'h3mv-stage-bar';
      const makeSlider = (label, min, max, step, val, onInput) => {
        const wrapF = document.createElement('label');
        wrapF.className = 'h3ct-field';
        wrapF.textContent = label;
        const inp = document.createElement('input');
        inp.type = 'range'; inp.min = String(min); inp.max = String(max); inp.step = String(step); inp.value = String(val);
        inp.addEventListener('input', () => onInput(Number(inp.value)));
        wrapF.append(inp);
        return { wrap: wrapF, input: inp };
      };
      const posX = makeSlider('Pos X', -2.2, 2.2, 0.05, 0, (v) => {
        const p = spec.performers[selectedPerformerIdx];
        if (!p) return;
        if (recording) {
          p.keyframes ??= [];
          const dx = Number((v - (p.position?.[0] ?? 0)).toFixed(3));
          const existing = p.keyframes.find((k) => k.frame === currentFrame);
          if (existing) existing.position = [dx, existing.position?.[1] ?? 0, existing.position?.[2] ?? 0];
          else p.keyframes.push({ frame: currentFrame, position: [dx, 0, 0] });
        } else {
          p.position[0] = v;
        }
        draw(); syncJson();
      });
      const rotY = makeSlider('Turn Y°', -180, 180, 5, 0, (v) => {
        const p = spec.performers[selectedPerformerIdx];
        if (p) { p.rotation_y = v; draw(); syncJson(); }
      });
      const armLift = makeSlider('Pose Arms', -0.4, 0.7, 0.05, 0, (v) => {
        const p = spec.performers[selectedPerformerIdx];
        if (!p) return;
        if (recording || v !== 0) {
          p.keyframes ??= [];
          const existing = p.keyframes.find((k) => k.frame === currentFrame);
          const joints = { l_wrist: [0, v, v * 0.25], r_wrist: [0, v, v * 0.25], l_elbow: [0, v * 0.5, 0], r_elbow: [0, v * 0.5, 0] };
          if (existing) existing.joints = joints;
          else p.keyframes.push({ frame: currentFrame, joints });
        }
        draw(); syncJson();
      });
      poseRow.append(posX.wrap, rotY.wrap, armLift.wrap);
      perfBar.append(perfHead, poseRow);

      const directiveLine = document.createElement('p');
      directiveLine.className = 'h3cx-note';
      const statusMsg = document.createElement('p');
      statusMsg.className = 'h3cx-note';

      // AI Director JSON Control
      const jsonDetails = document.createElement('details');
      jsonDetails.className = 'h3mv-card';
      const jsonSum = document.createElement('summary');
      jsonSum.textContent = 'AI Director JSON Control (previz_stage_spec)';
      const jsonArea = document.createElement('textarea');
      jsonArea.rows = 6; jsonArea.className = 'h3ct-text'; jsonArea.style.width = '100%';
      const applyJsonBtn = document.createElement('button');
      applyJsonBtn.type = 'button'; applyJsonBtn.className = 'h3ct-button'; applyJsonBtn.textContent = 'Apply Director JSON';
      jsonDetails.append(jsonSum, jsonArea, applyJsonBtn);

      wrap.append(header, viewportBox, scrubRow, perfBar, directiveLine, statusMsg, jsonDetails);
      container.replaceChildren(wrap);

      const syncPerformersUi = () => {
        perfSelect.replaceChildren();
        spec.performers.forEach((p, idx) => {
          const opt = document.createElement('option');
          opt.value = String(idx);
          opt.textContent = `${p.color.toUpperCase()} = @${p.image_slot}${p.label ? ` (${p.label})` : ''}`;
          perfSelect.append(opt);
        });
        selectedPerformerIdx = Math.min(selectedPerformerIdx, Math.max(0, spec.performers.length - 1));
        perfSelect.value = String(selectedPerformerIdx);
        const cur = spec.performers[selectedPerformerIdx];
        if (cur) {
          moveSelect.value = cur.dance_move || 'hip_hop_bounce';
          posX.input.value = String(cur.position?.[0] ?? 0);
          rotY.input.value = String(cur.rotation_y ?? 0);
        }
        remPerfBtn.disabled = spec.performers.length <= 1;
        addPerfBtn.disabled = spec.performers.length >= 4;
      };

      const BVH_TRUNC_MARKER = '[BVH_OMITTED_IN_PREVIEW:';
      const syncJson = () => {
        const clean = structuredClone(spec);
        for (const p of clean.performers) {
          if (p.bvh_text && p.bvh_text.length > 240) {
            p.bvh_text = `${BVH_TRUNC_MARKER}${p.id}:${p.bvh_text.length}]`;
          }
        }
        jsonArea.value = JSON.stringify(clean, null, 2);
        directiveLine.textContent = buildStageDirective(spec, 'video1');
      };

      const draw = () => {
        const totalFrames = Math.max(1, Number(spec.frames) || 1);
        currentFrame = Math.max(0, Math.min(currentFrame, totalFrames - 1));
        frameLabel.textContent = `Frame ${currentFrame + 1}/${totalFrames} (${(currentFrame / FPS).toFixed(2)}s)`;
        frameSlider.max = String(Math.max(1, totalFrames - 1));
        frameSlider.value = String(currentFrame);
        if (threeRenderer) {
          threeRenderer.render(spec, currentFrame, { orbitYaw, orbitPitch, orbitZoom, bvhCache });
        } else {
          drawStage2D(canvas, spec, currentFrame, { orbitYaw, orbitPitch, orbitZoom, bvhCache });
        }
      };

      // Interactive orbit drag on viewport
      let dragging = false, lastX = 0, lastY = 0;
      viewportBox.addEventListener('pointerdown', (e) => { dragging = true; lastX = e.clientX; lastY = e.clientY; });
      viewportBox.addEventListener('pointermove', (e) => {
        if (!dragging) return;
        orbitYaw -= (e.clientX - lastX) * 0.01;
        orbitPitch = Math.max(-1.0, Math.min(1.0, orbitPitch + (e.clientY - lastY) * 0.008));
        lastX = e.clientX; lastY = e.clientY;
        draw();
      });
      viewportBox.addEventListener('pointerup', () => { dragging = false; });
      viewportBox.addEventListener('wheel', (e) => {
        e.preventDefault?.();
        orbitZoom = Math.max(0.45, Math.min(2.5, orbitZoom * (e.deltaY > 0 ? 1.08 : 0.92)));
        draw();
      });

      modeToggle.addEventListener('change', () => {
        spec.render_mode = modeToggle.value === 'skeleton' ? 'skeleton' : 'mannequin';
        draw(); syncJson();
      });
      frameSlider.addEventListener('input', () => {
        currentFrame = Number(frameSlider.value) || 0;
        draw();
      });
      bpmInput.addEventListener('change', () => {
        spec.bpm = Math.max(20, Math.min(300, Number(bpmInput.value) || 120));
        draw(); syncJson();
      });
      camPreset.addEventListener('change', () => {
        spec.camera.preset = camPreset.value;
        spec.camera.keyframes = [];
        orbitYaw = 0; orbitPitch = 0; orbitZoom = 1;
        draw(); syncJson();
      });
      addCamKfBtn.addEventListener('click', () => {
        const cur = evalCameraAtFrame(spec.camera, currentFrame, spec.frames);
        const rel = [cur.pos[0] - cur.target[0], cur.pos[1] - cur.target[1], cur.pos[2] - cur.target[2]];
        const rDist = Math.hypot(...rel) * orbitZoom;
        const yaw = Math.atan2(rel[0], rel[2]) + orbitYaw;
        const pitch = Math.max(-1.2, Math.min(1.2, Math.asin(Math.max(-0.99, Math.min(0.99, rel[1] / Math.max(1e-4, Math.hypot(...rel))))) + orbitPitch));
        const pos = [
          Number((cur.target[0] + Math.sin(yaw) * Math.cos(pitch) * rDist).toFixed(3)),
          Number((cur.target[1] + Math.sin(pitch) * rDist).toFixed(3)),
          Number((cur.target[2] + Math.cos(yaw) * Math.cos(pitch) * rDist).toFixed(3)),
        ];
        spec.camera.keyframes ??= [];
        const existing = spec.camera.keyframes.find((k) => k.frame === currentFrame);
        if (existing) Object.assign(existing, { pos, target: cur.target, fov: cur.fov });
        else spec.camera.keyframes.push({ frame: currentFrame, pos, target: cur.target, fov: cur.fov });
        orbitYaw = 0; orbitPitch = 0; orbitZoom = 1;
        statusMsg.textContent = `Saved camera keyframe at frame ${currentFrame} (${spec.camera.keyframes.length} total).`;
        syncJson(); draw();
      });
      perfSelect.addEventListener('change', () => {
        selectedPerformerIdx = Number(perfSelect.value) || 0;
        syncPerformersUi();
      });
      addPerfBtn.addEventListener('click', () => {
        const n = spec.performers.length;
        if (n >= 4) return;
        const usedIds = new Set(spec.performers.map((p) => p.id));
        const usedSlots = new Set(spec.performers.map((p) => p.image_slot));
        const usedColors = new Set(spec.performers.map((p) => p.color));
        let nextNum = 1;
        while (usedIds.has(`p${nextNum}`) || usedSlots.has(`image${nextNum}`)) nextNum += 1;
        const nextColor = COLOR_ORDER.find((c) => !usedColors.has(c)) || COLOR_ORDER[n % COLOR_ORDER.length];
        const spacing = [-0.9, 0.9, -1.6, 1.6];
        if (n === 1 && (spec.performers[0].position?.[0] ?? 0) === 0) spec.performers[0].position[0] = -0.8;
        spec.performers.push({
          id: `p${nextNum}`,
          image_slot: `image${nextNum}`,
          color: nextColor,
          label: `Dancer ${nextNum}`,
          position: [spacing[n] ?? 0.8, 0, 0],
          rotation_y: 0,
          scale: 1.0,
          dance_move: spec.performers[0].dance_move,
          phase_offset: n * 0.25,
          energy: 1.0,
          keyframes: [],
        });
        selectedPerformerIdx = n;
        syncPerformersUi(); syncJson(); draw();
      });
      remPerfBtn.addEventListener('click', () => {
        if (spec.performers.length <= 1) return;
        spec.performers.splice(selectedPerformerIdx, 1);
        syncPerformersUi(); syncJson(); draw();
      });
      moveSelect.addEventListener('change', () => {
        const cur = spec.performers[selectedPerformerIdx];
        if (cur) { cur.dance_move = moveSelect.value; delete cur.bvh_text; bvhCache.delete(cur.id); draw(); syncJson(); }
      });
      bvhUpload.addEventListener('change', async () => {
        const file = bvhUpload.files?.[0]; bvhUpload.value = '';
        if (!file) return;
        try {
          const text = await file.text();
          const parsed = bvhToJointFrames(text, { targetFps: FPS, maxFrames: spec.frames });
          const cur = spec.performers[selectedPerformerIdx];
          if (cur) {
            cur.bvh_text = text;
            bvhCache.set(cur.id, parsed.jointFrames);
            statusMsg.textContent = `Loaded BVH "${file.name}" (${parsed.frames}f @ 24fps, ${parsed.mappedJoints.length} joints mapped) on ${cur.color.toUpperCase()}.`;
            draw(); syncJson();
          }
        } catch (err) {
          statusMsg.textContent = `BVH load error: ${err.message}`;
        }
      });
      applyJsonBtn.addEventListener('click', () => {
        try {
          const prevBvhById = new Map(spec.performers.filter((p) => p.bvh_text).map((p) => [p.id, p.bvh_text]));
          const next = JSON.parse(jsonArea.value);
          if (!next || typeof next !== 'object' || Array.isArray(next)) throw new Error('Spec must be a JSON object');
          if (Array.isArray(next.performers)) {
            for (const p of next.performers) {
              if (typeof p.bvh_text === 'string' && p.bvh_text.startsWith(BVH_TRUNC_MARKER)) {
                if (prevBvhById.has(p.id)) p.bvh_text = prevBvhById.get(p.id);
                else delete p.bvh_text;
              } else if (typeof p.bvh_text === 'string' && p.bvh_text.includes('HIERARCHY')) {
                const parsed = bvhToJointFrames(p.bvh_text, { targetFps: FPS, maxFrames: next.frames || spec.frames });
                bvhCache.set(p.id, parsed.jointFrames);
              }
            }
          }
          Object.assign(spec, next);
          modeToggle.value = spec.render_mode === 'skeleton' ? 'skeleton' : 'mannequin';
          bpmInput.value = String(spec.bpm || 120);
          if (spec.camera?.preset && CAMERA_PRESETS[spec.camera.preset]) camPreset.value = spec.camera.preset;
          syncPerformersUi(); draw(); syncJson();
          statusMsg.textContent = 'Applied AI Director JSON spec.';
        } catch (err) {
          statusMsg.textContent = `Invalid JSON: ${err.message}`;
        }
      });
      const stopPlayback = () => {
        if (playTimer) {
          clearInterval(playTimer);
          playTimer = null;
        }
        playing = false;
        playBtn.textContent = '▶ Play';
      };
      playBtn.addEventListener('click', () => {
        if (playing) {
          stopPlayback();
          return;
        }
        playing = true;
        playBtn.textContent = '⏸ Pause';
        playTimer = setInterval(() => {
          if (typeof document !== 'undefined' && viewportBox.isConnected === false) {
            stopPlayback();
            return;
          }
          currentFrame = (currentFrame + 1) % Math.max(1, spec.frames);
          draw();
        }, Math.round(1000 / FPS));
      });
      recBtn.addEventListener('click', () => {
        recording = !recording;
        recBtn.textContent = recording ? '■ Stop Rec' : '● Record';
        statusMsg.textContent = recording ? 'Recording live pose edits as keyframes on the active performer…' : 'Stopped recording.';
      });

      const resolveStudio = () => container._h3mvStudio || ctx?.studio || null;
      const resolveHost = () => {
        const studio = resolveStudio();
        if (studio && 'host' in studio) return studio.host || null;
        return container._h3mvHost || ctx?.host || null;
      };
      const resolveEditor = (explicit) => {
        if (explicit) return explicit;
        const studio = resolveStudio();
        if (studio && 'host' in studio) return studio.host?.editor || null;
        return container._h3mvHost?.editor || ctx?.host?.editor || container._h3mvEditor || ctx?.editor || null;
      };
      const resolveSequenceName = (editor) => {
        const candidates = [editor?.host?.sequenceName?.()];
        const host = resolveHost();
        if (host && (!host.editor || host.editor === editor)) {
          candidates.push(host.sequenceName?.());
        }
        for (const candidate of candidates) {
          const trimmed = String(candidate ?? '').trim();
          if (trimmed) return trimmed;
        }
        return 'default';
      };

      const bakeToTimeline = async (explicitEditor) => {
        const editor = resolveEditor(explicitEditor);
        if (!editor?.state) {
          statusMsg.textContent = 'Bake failed: no active timeline editor attached.';
          return;
        }
        const boxes = editor.state.boxes ?? [];
        const selIdx = boxes.length ? Math.min(Math.max(0, editor.selected ?? 0), boxes.length - 1) : 0;
        const selBox = boxes[selIdx];
        let startFrame = 0;
        if (Number.isInteger(selBox?.start)) {
          startFrame = selBox.start;
        } else {
          for (let i = 0; i < selIdx; i += 1) {
            const b = boxes[i];
            const rendered = Number(b?.freeze?.frames) || Number(b?.frames) || 0;
            const vis = Math.max(1, rendered - (Number(b?.trim_in) || 0) - (Number(b?.trim_out) || 0));
            startFrame += vis;
          }
        }
        if (selBox) {
          const nextFrames = Math.max(1, Number(selBox.frames) || spec.frames);
          if (nextFrames !== spec.frames) {
            spec.frames = nextFrames;
            draw();
            syncJson();
          }
        }
        statusMsg.textContent = `Baking ${spec.render_mode} @video1 (${spec.frames}f @ 24fps)…`;
        bakeBtn.disabled = true;
        try {
          const seqName = resolveSequenceName(editor);
          const res = await fetch('/h3mv/previz/render', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ spec, sequence: seqName, clip_name: `stage_${selBox?.id || 'clip1'}` }),
          });
          if (res.ok === false) {
            let detail = `HTTP ${res.status}`;
            try {
              const errData = await res.json();
              if (errData?.error) detail = errData.error;
            } catch {
              // Ignore non-JSON error body and surface HTTP status.
            }
            throw new Error(detail);
          }
          const data = await res.json();
          if (!data.ok) throw new Error(data.error || 'Previz render failed');
          const laneId = `rl_pose_${selBox?.id || 'main'}`;
          upsertReferenceLane(editor.state, {
            id: laneId,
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
            label: `3D Stage (${data.render_mode === 'mannequin' ? 'Mannequins' : 'Skeleton'})`,
            stage_spec: structuredClone(spec),
          });
          editor.commit?.();
          statusMsg.textContent = `Baked & attached ${data.render_mode} @video1 (${data.frames}f) below Clip ${selIdx + 1}. Overlapping empty clips will auto-mimic it!`;
        } catch (err) {
          statusMsg.textContent = `Bake failed: ${err.message}`;
        } finally {
          bakeBtn.disabled = false;
        }
      };

      bakeBtn.addEventListener('click', () => {
        const editor = resolveEditor();
        if (!editor?.state) {
          statusMsg.textContent = 'Bake failed: no active timeline editor attached.';
          return;
        }
        void bakeToTimeline(editor);
      });

      syncPerformersUi();
      syncJson();
      draw();

      // Upgrade to real Three.js WebGL asynchronously if available in browser.
      tryLoadThree().then((THREE) => {
        if (!THREE || !viewportBox.isConnected) return;
        try {
          threeRenderer = new ThreeStageRenderer(THREE, viewportBox, 512, 288);
          engineBadge.textContent = 'Three.js WebGL';
          draw();
        } catch {
          // Keep Canvas2D 3D fallback if WebGL context is unavailable.
        }
      });

      container._h3mvStage = {
        spec,
        draw,
        syncJson,
        bakeToTimeline,
        stopPlayback,
        isPlaying: () => playing,
        statusMsg,
        setMode: (m) => { modeToggle.value = m; modeToggle.dispatchEvent(new Event('change')); },
      };
    },
    onShow({ container, editor, host, studio } = {}) {
      const resolvedHost = host !== undefined ? host : (studio && 'host' in studio ? studio.host : undefined);
      const resolvedEditor = editor || resolvedHost?.editor || null;
      if (container) {
        if (studio !== undefined) container._h3mvStudio = studio;
        if (resolvedHost !== undefined) container._h3mvHost = resolvedHost;
        container._h3mvEditor = resolvedEditor;
      }
      const boxes = resolvedEditor?.state?.boxes ?? [];
      const selIdx = boxes.length ? Math.min(Math.max(0, resolvedEditor?.selected ?? 0), boxes.length - 1) : 0;
      const box = boxes[selIdx];
      if (box && container?._h3mvStage) {
        container._h3mvStage.spec.frames = Math.max(1, Number(box.frames) || 73);
        container._h3mvStage.draw();
        container._h3mvStage.syncJson();
      }
    },
    onHide({ container } = {}) {
      container?._h3mvStage?.stopPlayback?.();
    },
  });
}
