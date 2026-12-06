// Pure ES module BVH / Mixamo parser + FK solver + 24fps canonical 19-joint resampler.
// Mirrors `h3_music_video/bvh.py` with zero ComfyUI globals so it works in browser and Node tests.

export const FPS = 24;

export const CANONICAL_JOINTS = [
  'pelvis', 'spine', 'chest', 'neck', 'head',
  'l_shoulder', 'l_elbow', 'l_wrist',
  'r_shoulder', 'r_elbow', 'r_wrist',
  'l_hip', 'l_knee', 'l_ankle', 'l_foot',
  'r_hip', 'r_knee', 'r_ankle', 'r_foot',
];

export const JOINT_INDEX = Object.fromEntries(CANONICAL_JOINTS.map((name, i) => [name, i]));

const BONE_ALIASES = [
  ['pelvis', ['hips', 'pelvis', 'root', 'hip']],
  ['chest', ['spine2', 'spine3', 'chest', 'upperchest', 'upperback', 'torso']],
  ['spine', ['spine1', 'spine', 'abdomen', 'lowerback', 'waist']],
  ['neck', ['neck1', 'neck']],
  ['head', ['head', 'skull']],
  ['l_shoulder', ['leftarm', 'lshoulder', 'leftupperarm', 'larm', 'leftshoulder']],
  ['l_elbow', ['leftforearm', 'lelbow', 'leftlowerarm', 'lforearm']],
  ['l_wrist', ['lefthand', 'lwrist', 'lhand']],
  ['r_shoulder', ['rightarm', 'rshoulder', 'rightupperarm', 'rarm', 'rightshoulder']],
  ['r_elbow', ['rightforearm', 'relbow', 'rightlowerarm', 'rforearm']],
  ['r_wrist', ['righthand', 'rwrist', 'rhand']],
  ['l_hip', ['leftupleg', 'lhip', 'leftthigh', 'lthigh', 'lefthip']],
  ['l_knee', ['leftleg', 'lknee', 'leftshin', 'lshin', 'leftcalf', 'lleg']],
  ['l_ankle', ['leftfoot', 'lankle', 'lfoot']],
  ['l_foot', ['lefttoebase', 'lefttoe', 'ltoe', 'leftfootend']],
  ['r_hip', ['rightupleg', 'rhip', 'rightthigh', 'rthigh', 'righthip']],
  ['r_knee', ['rightleg', 'rknee', 'rightshin', 'rshin', 'rightcalf', 'rleg']],
  ['r_ankle', ['rightfoot', 'rankle', 'rfoot']],
  ['r_foot', ['righttoebase', 'righttoe', 'rtoe', 'rightfootend']],
];

export function mapBoneWithRank(raw) {
  let s = String(raw || '').trim().toLowerCase();
  const colon = s.lastIndexOf(':');
  if (colon >= 0) s = s.slice(colon + 1);
  const norm = s.replace(/[\s._-]+/g, '');
  if (!norm) return null;
  for (const [canonical, aliases] of BONE_ALIASES) {
    for (let rank = 0; rank < aliases.length; rank += 1) {
      if (norm === aliases[rank]) return { canonical, rank };
    }
  }
  for (const [canonical, aliases] of BONE_ALIASES) {
    for (let rank = 0; rank < aliases.length; rank += 1) {
      if (norm.endsWith(aliases[rank])) return { canonical, rank: rank + 100 };
    }
  }
  return null;
}

export function mapBoneName(raw) {
  return mapBoneWithRank(raw)?.canonical ?? null;
}

export function defaultRestPose() {
  return [
    [0.0, 0.94, 0.0],    // pelvis
    [0.0, 1.12, 0.0],    // spine
    [0.0, 1.32, 0.0],    // chest
    [0.0, 1.46, 0.0],    // neck
    [0.0, 1.63, 0.02],   // head
    [0.19, 1.40, 0.0],   // l_shoulder
    [0.31, 1.14, 0.02],  // l_elbow
    [0.36, 0.88, 0.06],  // l_wrist
    [-0.19, 1.40, 0.0],  // r_shoulder
    [-0.31, 1.14, 0.02], // r_elbow
    [-0.36, 0.88, 0.06], // r_wrist
    [0.11, 0.92, 0.0],   // l_hip
    [0.12, 0.50, 0.02],  // l_knee
    [0.12, 0.08, 0.0],   // l_ankle
    [0.12, 0.02, 0.12],  // l_foot
    [-0.11, 0.92, 0.0],  // r_hip
    [-0.12, 0.50, 0.02], // r_knee
    [-0.12, 0.08, 0.0],  // r_ankle
    [-0.12, 0.02, 0.12], // r_foot
  ];
}

function mulMat3(a, b) {
  const out = new Array(9).fill(0);
  for (let r = 0; r < 3; r += 1) {
    for (let c = 0; c < 3; c += 1) {
      out[r * 3 + c] = a[r * 3 + 0] * b[0 * 3 + c] + a[r * 3 + 1] * b[1 * 3 + c] + a[r * 3 + 2] * b[2 * 3 + c];
    }
  }
  return out;
}

function mulMat3Vec(m, v) {
  return [
    m[0] * v[0] + m[1] * v[1] + m[2] * v[2],
    m[3] * v[0] + m[4] * v[1] + m[5] * v[2],
    m[6] * v[0] + m[7] * v[1] + m[8] * v[2],
  ];
}

function rotAxis(axis, deg) {
  const a = (deg * Math.PI) / 180;
  const c = Math.cos(a), s = Math.sin(a);
  if (axis === 'xrotation') return [1, 0, 0, 0, c, -s, 0, s, c];
  if (axis === 'yrotation') return [c, 0, s, 0, 1, 0, -s, 0, c];
  return [c, -s, 0, s, c, 0, 0, 0, 1];
}

export function parseBvh(text) {
  if (typeof text !== 'string' || !text.includes('HIERARCHY')) {
    throw new Error('H3MV BVH: input is not a valid BVH file (missing HIERARCHY header)');
  }
  const lines = text.replace(/\r\n/g, '\n').split('\n').map((l) => l.trim()).filter(Boolean);
  const nodes = [];
  const stack = [];
  let channelCount = 0;
  let idx = 0;

  const hierStmts = [];
  while (idx < lines.length) {
    const line = lines[idx++];
    const upper = line.toUpperCase();
    if (upper === 'HIERARCHY') continue;
    if (upper === 'MOTION') break;
    for (const seg of line.split(/([{}])/)) {
      const s = seg.trim();
      if (s) hierStmts.push(s);
    }
  }

  for (const stmt of hierStmts) {
    const parts = stmt.split(/\s+/);
    const head = parts[0].toUpperCase();
    if (head === 'ROOT' || head === 'JOINT') {
      const parent = stack.length ? stack[stack.length - 1] : -1;
      nodes.push({
        name: parts.slice(1).join(' ') || `joint_${nodes.length}`,
        parent,
        offset: [0, 0, 0],
        channels: [],
        channelStart: channelCount,
        isEnd: false,
      });
      stack.push(nodes.length - 1);
    } else if (head === 'END' && parts[1]?.toUpperCase() === 'SITE') {
      const parent = stack.length ? stack[stack.length - 1] : -1;
      nodes.push({
        name: `${parent >= 0 ? nodes[parent].name : 'root'}_End`,
        parent,
        offset: [0, 0, 0],
        channels: [],
        channelStart: channelCount,
        isEnd: true,
      });
      stack.push(nodes.length - 1);
    } else if (head === 'OFFSET' && parts.length >= 4 && stack.length) {
      nodes[stack[stack.length - 1]].offset = [Number(parts[1]), Number(parts[2]), Number(parts[3])];
    } else if (head === 'CHANNELS' && parts.length >= 2 && stack.length) {
      const n = Number(parts[1]);
      const chs = parts.slice(2, 2 + n).map((c) => c.toLowerCase());
      nodes[stack[stack.length - 1]].channels = chs;
      nodes[stack[stack.length - 1]].channelStart = channelCount;
      channelCount += chs.length;
    } else if (head === '}' && stack.length) {
      stack.pop();
    }
  }

  if (!nodes.length) throw new Error('H3MV BVH: hierarchy contains no joints');

  let frameTime = 1 / FPS;
  const motion = [];
  while (idx < lines.length) {
    const line = lines[idx++];
    const low = line.toLowerCase();
    if (low.startsWith('frames:')) continue;
    if (low.startsWith('frame time:')) {
      frameTime = Number(line.split(':')[1]) || (1 / FPS);
      continue;
    }
    const vals = line.split(/\s+/).map(Number).filter(Number.isFinite);
    if (vals.length >= channelCount && channelCount > 0) motion.push(vals.slice(0, channelCount));
  }
  if (!motion.length) motion.push(new Array(channelCount).fill(0));
  if (frameTime <= 1e-6) frameTime = 1 / FPS;

  return {
    nodes,
    channelCount,
    frameCount: motion.length,
    frameTime,
    srcFps: Math.round((1 / frameTime) * 1000) / 1000,
    motion,
  };
}

export function bvhToJointFrames(bvhText, {targetFps = FPS, maxFrames = null, targetHeight = 1.72} = {}) {
  const parsed = parseBvh(bvhText);
  const {nodes, motion, srcFps} = parsed;
  const nNodes = nodes.length;
  const rawFrames = motion.map((row) => {
    const worldRot = new Array(nNodes);
    const worldPos = new Array(nNodes);
    for (let i = 0; i < nNodes; i += 1) {
      const node = nodes[i];
      const localPos = [...node.offset];
      let localRot = [1, 0, 0, 0, 1, 0, 0, 0, 1];
      for (let k = 0; k < node.channels.length; k += 1) {
        const ch = node.channels[k];
        const val = row[node.channelStart + k] || 0;
        if (ch === 'xposition') localPos[0] = node.parent < 0 ? val : node.offset[0] + val;
        else if (ch === 'yposition') localPos[1] = node.parent < 0 ? val : node.offset[1] + val;
        else if (ch === 'zposition') localPos[2] = node.parent < 0 ? val : node.offset[2] + val;
        else if (ch === 'xrotation' || ch === 'yrotation' || ch === 'zrotation') {
          localRot = mulMat3(localRot, rotAxis(ch, val));
        }
      }
      if (node.parent < 0) {
        worldPos[i] = localPos;
        worldRot[i] = localRot;
      } else {
        const rotated = mulMat3Vec(worldRot[node.parent], localPos);
        const pp = worldPos[node.parent];
        worldPos[i] = [pp[0] + rotated[0], pp[1] + rotated[1], pp[2] + rotated[2]];
        worldRot[i] = mulMat3(worldRot[node.parent], localRot);
      }
    }
    return worldPos;
  });

  // Resample to targetFps (24 fps CFR)
  let resampled = rawFrames;
  if (Math.abs(srcFps - targetFps) > 1e-2 && rawFrames.length > 1) {
    const outCount = Math.max(1, Math.round((rawFrames.length * targetFps) / srcFps));
    resampled = [];
    for (let f = 0; f < outCount; f += 1) {
      const pos = (f / Math.max(1, outCount - 1)) * (rawFrames.length - 1);
      const lo = Math.floor(pos);
      const hi = Math.min(rawFrames.length - 1, lo + 1);
      const alpha = pos - lo;
      resampled.push(rawFrames[lo].map((p, ni) => [
        p[0] * (1 - alpha) + rawFrames[hi][ni][0] * alpha,
        p[1] * (1 - alpha) + rawFrames[hi][ni][1] * alpha,
        p[2] * (1 - alpha) + rawFrames[hi][ni][2] * alpha,
      ]));
    }
  }
  if (maxFrames && resampled.length > maxFrames) resampled = resampled.slice(0, maxFrames);

  const mapping = new Map();
  const mappingRank = new Map();
  nodes.forEach((node, i) => {
    if (node.isEnd) return;
    const hit = mapBoneWithRank(node.name);
    if (hit && (!mapping.has(hit.canonical) || hit.rank < mappingRank.get(hit.canonical))) {
      mapping.set(hit.canonical, i);
      mappingRank.set(hit.canonical, hit.rank);
    }
  });

  let yMin = Infinity;
  const spans = [];
  for (const frame of resampled) {
    let fMin = Infinity, fMax = -Infinity;
    for (const pt of frame) {
      if (pt[1] < yMin) yMin = pt[1];
      if (pt[1] < fMin) fMin = pt[1];
      if (pt[1] > fMax) fMax = pt[1];
    }
    spans.push(fMax - fMin);
  }
  spans.sort((a, b) => a - b);
  const medianSpan = spans.length ? spans[Math.floor(spans.length / 2)] : 1.72;
  const scale = targetHeight / Math.max(1e-3, medianSpan);
  const pelvisNode = mapping.get('pelvis') ?? 0;
  const ox = resampled[0][pelvisNode][0];
  const oz = resampled[0][pelvisNode][2];
  const rest = defaultRestPose();

  const jointFrames = resampled.map((frame) => {
    const out = rest.map((p) => [...p]);
    for (const [name, ni] of mapping.entries()) {
      const raw = frame[ni];
      out[JOINT_INDEX[name]] = [(raw[0] - ox) * scale, (raw[1] - yMin) * scale, (raw[2] - oz) * scale];
    }
    if (!mapping.has('spine') && mapping.has('pelvis') && mapping.has('chest')) {
      const a = out[JOINT_INDEX.pelvis], b = out[JOINT_INDEX.chest];
      out[JOINT_INDEX.spine] = [0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1]), 0.5 * (a[2] + b[2])];
    }
    if (!mapping.has('l_foot') && mapping.has('l_ankle')) {
      const a = out[JOINT_INDEX.l_ankle];
      out[JOINT_INDEX.l_foot] = [a[0], Math.max(0.02, a[1] - 0.05), a[2] + 0.11];
    }
    if (!mapping.has('r_foot') && mapping.has('r_ankle')) {
      const a = out[JOINT_INDEX.r_ankle];
      out[JOINT_INDEX.r_foot] = [a[0], Math.max(0.02, a[1] - 0.05), a[2] + 0.11];
    }
    return out;
  });

  return {
    jointFrames,
    frames: jointFrames.length,
    fps: targetFps,
    srcFps,
    mappedJoints: [...mapping.keys()].sort(),
  };
}
