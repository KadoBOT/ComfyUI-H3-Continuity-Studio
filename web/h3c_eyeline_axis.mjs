// 180-degree Line-of-Action, Frustum Visibility, Screen-Direction & Eyeline-Match Cinematography Director.
// Zero-dependency ES module mirroring `h3_continuity/cinematography_continuity.py` 1:1, plus the XSS-safe
// `CinematographyDirectorBar` UI mounted in `SceneMapSection` and `SceneMapPage`.
import {ensureThemeStyle} from './h3c_theme.mjs?v=4c27dec7b1ef';
import * as maps from './h3c_scene_maps.mjs?v=d297eb3989e9';
import * as tracks from './h3c_tracks.mjs?v=59007ed75699';
import {compilePromptSpec} from './h3c_prompt_spec.mjs?v=14ec68931b6a';
import {CONTINUITY_PROMPT_COPY} from './h3c_copy.mjs?v=8269e23369bf';

export const EYELINE_AXIS_STYLE_ID = 'h3c-eyeline-axis-style';
export const DEFAULT_WIDTH = 1600;
export const DEFAULT_HEIGHT = 900;
export const DEFAULT_FOV = 55;
export const DEFAULT_CAMERA_HEIGHT = 1.5;
export const ON_AXIS_SIN_THRESHOLD = 0.05;
export const CENTER_OFFSET_THRESHOLD = 0.20;
export const DEFAULT_OTS_ANGLE_DEG = 35;
export const MIN_OTS_ANGLE_DEG = 30;
export const MAX_OTS_ANGLE_DEG = 45;
export const DEFAULT_OTS_DISTANCE_RATIO = 0.42;
export const TWO_SHOT_FRUSTUM_FILL = 0.62;
export const CANVAS_MARGIN = 0.02;

export const CAMERA_PRESETS = Object.freeze([
  'reverse_ots',
  'ots_a_to_b',
  'ots_b_to_a',
  'two_shot_master',
  'keep_safe_side',
]);

const MOTIVATING_BRIDGE_MOVEMENTS = new Set([
  '180° arc',
  'arc shot',
  'orbit',
  'reverse orbit',
  'bullet time',
  'fpv flythrough',
  'move-arc-180',
  'move-orbit-360',
  'move-fpv',
]);

const HEADER_RE = /^(\w+):[ \t]*$/gm;
const SHOT_ONE_RE = /^\[Shot 1\][^\n]*/m;
const DESCRIPTIONS = ['detailed_description', 'integrated_multimodal_description'];
const EYELINE_CLAUSE_RE = /(?:Over [^\n.]+? in the screen-(?:left|center|right) foreground, [^\n.]+? positioned screen-(?:left|center|right) facing [^\n.]+?\.|[^\n.;]+? positioned screen-(?:left|center|right) facing (?:screen-(?:left|right)|toward camera|away from camera)(?: toward [^\n.,;]+?)?(?:, (?:while [^\n.]+? stands screen-(?:left|center|right) facing [^\n.]+?|looking [^\n.]+?|facing [^\n.]+?))?\.)/g;

const STYLE = `
.h3cea-director{display:flex;flex-direction:column;gap:5px;padding:6px 8px;border-radius:var(--h3c-control-radius);background:var(--h3c-surface-low);border:1px solid var(--h3c-border);font:11.5px/1.35 system-ui,sans-serif;color:var(--h3c-text)}
.h3cea-director[hidden]{display:none}
.h3cea-row{display:flex;flex-wrap:wrap;gap:5px 7px;align-items:center}
.h3cea-title{font-weight:600;color:var(--h3c-text-strong);font-size:11.5px}
.h3cea-toggle{display:inline-flex;align-items:center;gap:4px;color:var(--h3c-text-muted);font-size:11px;cursor:pointer;user-select:none}
.h3cea-badge{display:inline-flex;align-items:center;gap:4px;padding:1px 7px;border-radius:999px;font-size:11px;font-weight:600;letter-spacing:.01em;border:1px solid transparent}
.h3cea-badge-safe{background:var(--h3c-success-surface);border-color:var(--h3c-success-border);color:var(--h3c-success-text)}
.h3cea-badge-warn{background:var(--h3c-warning-surface);border-color:var(--h3c-warning-border);color:var(--h3c-warning-text)}
.h3cea-badge-neutral{background:var(--h3c-accent-surface);border-color:var(--h3b-pressed-line);color:var(--h3c-accent-text)}
.h3cea-warning{margin:0;padding:4px 7px;border-radius:5px;background:var(--h3c-warning-surface);border:1px solid var(--h3c-warning-border);color:var(--h3c-warning-text);font-size:11px}
.h3cea-pair{display:flex;flex-wrap:wrap;gap:4px 8px;align-items:center;color:var(--h3c-text-muted);font-size:11px}
.h3cea-select{font:inherit;font-size:11px;color:var(--h3c-text-strong);background:var(--h3c-surface-recessed);border:1px solid var(--h3c-border-strong);border-radius:4px;padding:2px 5px;max-width:140px}
.h3cea-presets{display:flex;flex-wrap:wrap;gap:4px;align-items:center}
.h3cea-btn,.h3cx-studio .h3cea-btn{font:inherit;font-size:11px;font-weight:500;color:var(--h3b-text);background:var(--h3b-bg);border:1px solid var(--h3b-line);border-radius:5px;padding:2px 7px;min-height:var(--h3c-target-min,24px);cursor:pointer;transition:background-color .14s ease,border-color .14s ease,color .14s ease}
.h3cea-btn:hover:not(:disabled),.h3cx-studio .h3cea-btn:hover:not(:disabled){background:var(--h3b-hover);border-color:var(--h3b-hover-line);color:var(--h3c-text-on-accent)}
.h3cea-btn:disabled,.h3cx-studio .h3cea-btn:disabled{opacity:.48;cursor:not-allowed}
.h3cea-btn-fix,.h3cx-studio .h3cea-btn-fix{background:var(--h3c-warning-surface);border-color:var(--h3c-warning-border);color:var(--h3c-warning-text)}
.h3cea-btn-fix:hover:not(:disabled),.h3cx-studio .h3cea-btn-fix:hover:not(:disabled){background:var(--h3c-warning-surface);border-color:var(--h3c-warning-accent);color:var(--h3c-text-strong)}
.h3cea-btn-insert,.h3cx-studio .h3cea-btn-insert{background:var(--h3c-accent-surface);border-color:var(--h3b-pressed-line);color:var(--h3c-accent-text)}
.h3cea-btn-insert:hover:not(:disabled),.h3cx-studio .h3cea-btn-insert:hover:not(:disabled){background:var(--h3c-accent-surface-hover);border-color:var(--h3b-accent-line);color:var(--h3c-text-on-accent)}
.h3cea-clause-row{display:flex;flex-wrap:wrap;gap:5px;align-items:center;justify-content:space-between;padding-top:2px;border-top:1px solid var(--h3c-border-subtle)}
.h3cea-clause{flex:1;min-width:160px;font:11px/1.35 ui-monospace,SFMono-Regular,Consolas,monospace;color:var(--h3c-text-muted);word-break:break-word}
`;

const clamp = (value, low, high) => Math.min(high, Math.max(low, value));
const finiteNumber = (value, fallback) => (typeof value === 'number' && Number.isFinite(value) ? value : fallback);
const wrapAngle = angle => Math.atan2(Math.sin(angle), Math.cos(angle));
const record = value => !!value && typeof value === 'object' && !Array.isArray(value);
const toRadians = deg => deg * Math.PI / 180;
const toDegrees = rad => rad * 180 / Math.PI;
const roundTo = (value, digits) => {
  const factor = 10 ** digits;
  return Math.round(value * factor) / factor;
};

function domEl(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter(child => child != null));
  return node;
}

export function injectEyelineAxisStyle(doc = globalThis.document) {
  ensureThemeStyle();
  if (!doc?.head || doc.getElementById?.(EYELINE_AXIS_STYLE_ID)) return;
  const styleNode = doc.createElement('style');
  styleNode.id = EYELINE_AXIS_STYLE_ID;
  styleNode.textContent = STYLE;
  doc.head.append(styleNode);
}

function dimensions(layout, width = null, height = null) {
  const rawW = width ?? layout?.width;
  const rawH = height ?? layout?.height;
  const w = finiteNumber(rawW, DEFAULT_WIDTH);
  const h = finiteNumber(rawH, DEFAULT_HEIGHT);
  return [w > 0 ? w : DEFAULT_WIDTH, h > 0 ? h : DEFAULT_HEIGHT];
}

function cameraOf(layout) {
  const cam = layout?.camera;
  if (!record(cam)) return null;
  const x = clamp(finiteNumber(cam.x, 0.5), 0, 1);
  const y = clamp(finiteNumber(cam.y, 0.8), 0, 1);
  const tx = clamp(finiteNumber(cam.tx, 0.5), 0, 1);
  let ty = clamp(finiteNumber(cam.ty, 0.4), 0, 1);
  if (x === tx && y === ty) ty = y > 0 ? Math.max(0, y - 0.1) : 0.1;
  return {
    x,
    y,
    tx,
    ty,
    fov: clamp(finiteNumber(cam.fov, DEFAULT_FOV), 5, 170),
    height: clamp(finiteNumber(cam.height, DEFAULT_CAMERA_HEIGHT), 0, 10000),
    label: String(cam.label || 'CAMERA').trim().slice(0, 40) || 'CAMERA',
    color: typeof cam.color === 'string' && /^#[0-9a-f]{6}$/i.test(cam.color.trim())
      ? cam.color.trim().toLowerCase()
      : '#ffffff',
  };
}

function markersOf(layout) {
  const raw = layout?.markers;
  if (!Array.isArray(raw)) return [];
  const out = [];
  raw.forEach((item, idx) => {
    if (!record(item)) return;
    const id = String(item.id || `m${idx + 1}`).trim().slice(0, 40) || `m${idx + 1}`;
    const entry = {
      id,
      x: clamp(finiteNumber(item.x, 0.5), 0, 1),
      y: clamp(finiteNumber(item.y, 0.5), 0, 1),
      label: String(item.label || '').trim().slice(0, 60),
      text: String(item.text || '').trim().slice(0, 3),
      icon: typeof item.icon === 'string' && item.icon ? item.icon : 'dot',
    };
    if (typeof item.entity === 'string' && item.entity.trim()) entry.entity = item.entity.trim();
    out.push(entry);
  });
  return out;
}

function entityMap(bible) {
  const map = new Map();
  const list = record(bible) && Array.isArray(bible.entities) ? bible.entities : [];
  for (const item of list) {
    if (record(item) && typeof item.id === 'string' && item.id) map.set(item.id, item);
  }
  return map;
}

function markerInFrustum(marker, camera, width, height) {
  if (!camera) return false;
  const px = camera.x * width, py = camera.y * height;
  const heading = Math.atan2(camera.ty * height - py, camera.tx * width - px);
  const half = toRadians(camera.fov) / 2;
  const dx = marker.x * width - px, dy = marker.y * height - py;
  const dist = Math.hypot(dx, dy);
  if (dist <= 1e-6) return false;
  const angle = wrapAngle(Math.atan2(dy, dx) - heading);
  return Math.abs(angle) <= half;
}

export function selectPrimarySubjects(layout, {
  subjectAId = null,
  subjectBId = null,
  bible = null,
  cast = null,
  width = null,
  height = null,
} = {}) {
  const markers = markersOf(layout);
  if (markers.length < 2) return [markers[0] ?? null, null];

  const byId = new Map(markers.map(m => [m.id, m]));
  if (subjectAId && subjectBId && subjectAId !== subjectBId && byId.has(subjectAId) && byId.has(subjectBId)) {
    return [byId.get(subjectAId), byId.get(subjectBId)];
  }

  const [w, h] = dimensions(layout, width, height);
  const camera = cameraOf(layout);
  const entities = entityMap(bible);
  const castEntities = new Set(record(cast) ? Object.values(cast) : []);

  const scoreOf = marker => {
    let pts = 0;
    const entId = marker.entity;
    if (entId) {
      const ent = entities.get(entId);
      if (!ent || (ent.kind ?? 'character') === 'character') pts += 40;
      else pts += 25;
      if (castEntities.has(entId)) pts += 10;
    }
    if (marker.icon === 'person' || marker.icon === 'paw') pts += 15;
    if (markerInFrustum(marker, camera, w, h)) pts += 8;
    if (marker.label) pts += 4;
    return pts;
  };

  const compare = (a, b) => (b.score - a.score) || (a.idx - b.idx);

  if (subjectAId && byId.has(subjectAId)) {
    const rest = markers
      .map((m, idx) => ({m, idx, score: scoreOf(m)}))
      .filter(item => item.m.id !== subjectAId)
      .sort(compare);
    return [byId.get(subjectAId), rest[0].m];
  }
  if (subjectBId && byId.has(subjectBId)) {
    const rest = markers
      .map((m, idx) => ({m, idx, score: scoreOf(m)}))
      .filter(item => item.m.id !== subjectBId)
      .sort(compare);
    return [rest[0].m, byId.get(subjectBId)];
  }

  const ranked = markers
    .map((m, idx) => ({m, idx, score: scoreOf(m)}))
    .sort(compare)
    .slice(0, 2)
    .sort((a, b) => a.idx - b.idx);
  return [ranked[0].m, ranked[1].m];
}

export function resolveSubjectName(marker, {cast = null, bible = null, prompt = ''} = {}) {
  const entityId = marker?.entity;
  if (typeof entityId === 'string' && entityId) {
    if (record(cast)) {
      const entries = Object.entries(cast);
      const inPrompt = entries.find(([tag, target]) => target === entityId && prompt && prompt.includes(tag));
      if (inPrompt) return inPrompt[0];
      const anyTag = entries.find(([, target]) => target === entityId);
      if (anyTag) return anyTag[0];
    }
    const ent = entityMap(bible).get(entityId);
    if (ent && typeof ent.name === 'string' && ent.name.trim()) return ent.name.trim();
  }
  if (marker?.label) return String(marker.label).trim();
  if (marker?.text) return String(marker.text).trim();
  return String(marker?.id || 'Subject');
}

export function matchSubjectInLayout(subject, otherLayout, {excludeIds = null} = {}) {
  const candidates = markersOf(otherLayout).filter(m => !excludeIds || !excludeIds.has(m.id));
  if (!candidates.length) return null;
  if (typeof subject?.entity === 'string' && subject.entity) {
    const hit = candidates.find(m => m.entity === subject.entity);
    if (hit) return hit;
  }
  if (typeof subject?.id === 'string' && subject.id) {
    const hit = candidates.find(m => m.id === subject.id);
    if (hit) return hit;
  }
  const label = String(subject?.label || '').trim().toLowerCase();
  if (label) {
    const hit = candidates.find(m => String(m.label || '').trim().toLowerCase() === label);
    if (hit) return hit;
  }
  return null;
}

export function computeAxisSide(pointA, pointB, pointCam, width = DEFAULT_WIDTH, height = DEFAULT_HEIGHT, {
  onAxisSinThreshold = ON_AXIS_SIN_THRESHOLD,
} = {}) {
  const w = width > 0 ? width : DEFAULT_WIDTH;
  const h = height > 0 ? height : DEFAULT_HEIGHT;
  const ax = finiteNumber(pointA?.x, 0.5) * w, ay = finiteNumber(pointA?.y, 0.5) * h;
  const bx = finiteNumber(pointB?.x, 0.5) * w, by = finiteNumber(pointB?.y, 0.5) * h;
  const cx = finiteNumber(pointCam?.x, 0.5) * w, cy = finiteNumber(pointCam?.y, 0.5) * h;

  const abx = bx - ax, aby = by - ay;
  const axisLength = Math.hypot(abx, aby);
  if (axisLength <= 1e-6) {
    return {
      side: 0,
      cross: 0,
      perp_distance: 0,
      sin_elevation: 0,
      axis_length: 0,
      degenerate: true,
    };
  }

  const cross = abx * (cy - ay) - aby * (cx - ax);
  const perpDistance = cross / axisLength;
  const mx = 0.5 * (ax + bx), my = 0.5 * (ay + by);
  const midDistance = Math.hypot(cx - mx, cy - my);
  const sinElevation = Math.abs(perpDistance) / Math.max(axisLength, midDistance, 1e-6);
  const side = sinElevation <= onAxisSinThreshold ? 0 : (cross > 0 ? 1 : -1);

  return {
    side,
    cross,
    perp_distance: perpDistance,
    sin_elevation: sinElevation,
    axis_length: axisLength,
    degenerate: false,
  };
}

export function chooseDefaultSafeSide(pointA, pointB, camera = null, width = DEFAULT_WIDTH, height = DEFAULT_HEIGHT) {
  if (camera) {
    const info = computeAxisSide(pointA, pointB, camera, width, height);
    if (info.side === 1 || info.side === -1) return info.side;
  }
  const w = width > 0 ? width : DEFAULT_WIDTH;
  const h = height > 0 ? height : DEFAULT_HEIGHT;
  const ax = finiteNumber(pointA?.x, 0.5) * w, ay = finiteNumber(pointA?.y, 0.5) * h;
  const bx = finiteNumber(pointB?.x, 0.5) * w, by = finiteNumber(pointB?.y, 0.5) * h;
  const abx = bx - ax, aby = by - ay;
  const length = Math.hypot(abx, aby);
  if (length <= 1e-6) return 1;
  const ux = abx / length, uy = aby / length;
  const nx = -uy, ny = ux;
  const mx = 0.5 * (ax + bx), my = 0.5 * (ay + by);
  const toCenterDot = (0.5 * w - mx) * nx + (0.5 * h - my) * ny;
  return toCenterDot >= -1e-6 ? 1 : -1;
}

function subjectMetrics(subject, partner, name, partnerName, isSubjectA, camera, axisSide, width, height) {
  const cx = camera.x * width, cy = camera.y * height;
  const heading = Math.atan2(camera.ty * height - cy, camera.tx * width - cx);
  const halfFov = toRadians(camera.fov) / 2;

  const sx = subject.x * width, sy = subject.y * height;
  const px = partner.x * width, py = partner.y * height;

  const dx = sx - cx, dy = sy - cy;
  const distance = Math.hypot(dx, dy);
  const azimuthRad = distance > 1e-6 ? wrapAngle(Math.atan2(dy, dx) - heading) : 0;
  const azimuthDeg = toDegrees(azimuthRad);
  const frustumOffset = halfFov > 1e-6 ? azimuthRad / halfFov : 0;
  const inFrustum = distance > 1e-6 && Math.abs(azimuthRad) <= halfFov;

  let screenPosition;
  if (inFrustum) {
    if (Math.abs(frustumOffset) <= CENTER_OFFSET_THRESHOLD) screenPosition = 'screen-center';
    else screenPosition = frustumOffset < 0 ? 'screen-left' : 'screen-right';
  } else {
    screenPosition = azimuthRad < 0 ? 'off-screen-left' : 'off-screen-right';
  }

  const effectiveGazeSign = isSubjectA ? axisSide : -axisSide;
  let facingDir, eyeline;
  if (effectiveGazeSign > 0) {
    facingDir = 'screen-right';
    eyeline = 'looking screen-right';
  } else if (effectiveGazeSign < 0) {
    facingDir = 'screen-left';
    eyeline = 'looking screen-left';
  } else {
    const gazeToCamDot = (px - sx) * (cx - sx) + (py - sy) * (cy - sy);
    if (gazeToCamDot >= 0) {
      facingDir = 'toward camera';
      eyeline = 'looking toward camera';
    } else {
      facingDir = 'away from camera';
      eyeline = 'facing away toward background';
    }
  }

  const partnerInFrustum = markerInFrustum(partner, camera, width, height);
  let clause = '';
  if (inFrustum && partnerInFrustum && effectiveGazeSign !== 0) {
    clause = `${name} positioned ${screenPosition} facing ${facingDir} toward ${partnerName}`;
  } else if (inFrustum) {
    clause = `${name} positioned ${screenPosition} facing ${facingDir}`;
  }

  return {
    id: subject.id,
    name,
    label: subject.label || '',
    entity: subject.entity || '',
    x: subject.x,
    y: subject.y,
    azimuth_rad: azimuthRad,
    azimuth_deg: roundTo(azimuthDeg, 3),
    frustum_offset: roundTo(frustumOffset, 4),
    distance,
    in_frustum: inFrustum,
    screen_position: screenPosition,
    facing_dir: facingDir,
    eyeline,
    clause,
  };
}

function composeShotClause(subA, subB, framingKind) {
  if (framingKind === 'ots_a_to_b' && subA.in_frustum && subB.in_frustum) {
    return `Over ${subA.name} in the ${subA.screen_position} foreground, ${subB.name} positioned ${subB.screen_position} facing ${subB.facing_dir} toward ${subA.name}.`;
  }
  if (framingKind === 'ots_b_to_a' && subA.in_frustum && subB.in_frustum) {
    return `Over ${subB.name} in the ${subB.screen_position} foreground, ${subA.name} positioned ${subA.screen_position} facing ${subA.facing_dir} toward ${subB.name}.`;
  }
  if (subA.in_frustum && subB.in_frustum) {
    const [first, second] = subA.azimuth_rad <= subB.azimuth_rad ? [subA, subB] : [subB, subA];
    return `${first.name} positioned ${first.screen_position} facing ${first.facing_dir} toward ${second.name}, while ${second.name} stands ${second.screen_position} facing ${second.facing_dir} toward ${first.name}.`;
  }
  if (subA.in_frustum) {
    return `${subA.name} positioned ${subA.screen_position} facing ${subA.facing_dir}, ${subA.eyeline}.`;
  }
  if (subB.in_frustum) {
    return `${subB.name} positioned ${subB.screen_position} facing ${subB.facing_dir}, ${subB.eyeline}.`;
  }
  return '';
}

export function analyzeLayout(layout, {
  width = null,
  height = null,
  subjectAId = null,
  subjectBId = null,
  cast = null,
  bible = null,
  prompt = '',
} = {}) {
  const [w, h] = dimensions(layout, width, height);
  const [markerA, markerB] = selectPrimarySubjects(layout, {subjectAId, subjectBId, bible, cast, width: w, height: h});
  const camera = cameraOf(layout);

  if (!markerA || !markerB) {
    return {
      has_pair: false,
      has_camera: camera !== null,
      width: w,
      height: h,
      axis: null,
      subjects: [],
      framing_kind: 'insufficient_subjects',
      eyelines_reciprocal: false,
      clause: '',
    };
  }

  let nameA = resolveSubjectName(markerA, {cast, bible, prompt});
  let nameB = resolveSubjectName(markerB, {cast, bible, prompt});
  if (nameA === nameB) {
    nameA = `${nameA} (${markerA.id})`;
    nameB = `${nameB} (${markerB.id})`;
  }

  if (!camera) {
    return {
      has_pair: true,
      has_camera: false,
      width: w,
      height: h,
      axis: null,
      subjects: [
        {id: markerA.id, name: nameA, label: markerA.label || '', x: markerA.x, y: markerA.y},
        {id: markerB.id, name: nameB, label: markerB.label || '', x: markerB.x, y: markerB.y},
      ],
      framing_kind: 'no_camera',
      eyelines_reciprocal: false,
      clause: '',
    };
  }

  const axis = computeAxisSide(markerA, markerB, camera, w, h);
  const subA = subjectMetrics(markerA, markerB, nameA, nameB, true, camera, axis.side, w, h);
  const subB = subjectMetrics(markerB, markerA, nameB, nameA, false, camera, axis.side, w, h);

  let framingKind;
  if (subA.in_frustum && subB.in_frustum) {
    if (subA.distance < 0.72 * subB.distance && Math.abs(subB.azimuth_rad) <= Math.abs(subA.azimuth_rad) + 0.05) {
      framingKind = 'ots_a_to_b';
    } else if (subB.distance < 0.72 * subA.distance && Math.abs(subA.azimuth_rad) <= Math.abs(subB.azimuth_rad) + 0.05) {
      framingKind = 'ots_b_to_a';
    } else {
      framingKind = 'two_shot';
    }
  } else if (subA.in_frustum) {
    framingKind = 'single_a';
  } else if (subB.in_frustum) {
    framingKind = 'single_b';
  } else {
    framingKind = 'off_frame';
  }

  const eyelinesReciprocal = (
    (subA.eyeline === 'looking screen-right' && subB.eyeline === 'looking screen-left')
    || (subA.eyeline === 'looking screen-left' && subB.eyeline === 'looking screen-right')
  );
  const clause = composeShotClause(subA, subB, framingKind);

  return {
    has_pair: true,
    has_camera: true,
    width: w,
    height: h,
    axis,
    subjects: [subA, subB],
    framing_kind: framingKind,
    eyelines_reciprocal: eyelinesReciprocal,
    clause,
  };
}

function clampRayToCanvas(originX, originY, targetX, targetY, width, height, margin = CANVAS_MARGIN) {
  for (const pad of [margin, 0.002, 0]) {
    const minX = pad * width, maxX = (1 - pad) * width;
    const minY = pad * height, maxY = (1 - pad) * height;
    if (originX >= minX && originX <= maxX && originY >= minY && originY <= maxY) {
      const dx = targetX - originX, dy = targetY - originY;
      let t = 1;
      if (dx > 1e-9) t = Math.min(t, (maxX - originX) / dx);
      else if (dx < -1e-9) t = Math.min(t, (minX - originX) / dx);
      if (dy > 1e-9) t = Math.min(t, (maxY - originY) / dy);
      else if (dy < -1e-9) t = Math.min(t, (minY - originY) / dy);
      t = clamp(t, 0, 1);
      return [clamp(originX + t * dx, 0, width), clamp(originY + t * dy, 0, height)];
    }
  }
  return [clamp(targetX, 0, width), clamp(targetY, 0, height)];
}

function finalizeCamera(baseCamera, cx, cy, tx, ty, width, height) {
  const look = baseCamera ?? {
    fov: DEFAULT_FOV,
    height: DEFAULT_CAMERA_HEIGHT,
    label: 'CAMERA',
    color: '#ffffff',
  };
  const nx = clamp(cx / width, 0, 1);
  const ny = clamp(cy / height, 0, 1);
  const ntx = clamp(tx / width, 0, 1);
  let nty = clamp(ty / height, 0, 1);
  if (Math.hypot(ntx - nx, nty - ny) < 1e-4) {
    nty = clamp(ny > 0.1 ? ny - 0.1 : ny + 0.1, 0, 1);
  }
  return {
    fov: look.fov,
    height: look.height,
    label: look.label,
    color: look.color,
    x: roundTo(nx, 6),
    y: roundTo(ny, 6),
    tx: roundTo(ntx, 6),
    ty: roundTo(nty, 6),
  };
}

function cameraDirectionPreference(markerA, markerB, cam, width, height) {
  const cx = cam.x * width, cy = cam.y * height;
  const ax = markerA.x * width, ay = markerA.y * height;
  const bx = markerB.x * width, by = markerB.y * height;
  const distA = Math.hypot(ax - cx, ay - cy);
  const distB = Math.hypot(bx - cx, by - cy);
  if (Math.abs(distA - distB) > 0.04 * Math.max(distA, distB, 1)) {
    return distA < distB ? 'ots_b_to_a' : 'ots_a_to_b';
  }
  const tx = cam.tx * width, ty = cam.ty * height;
  const aimA = Math.hypot(ax - tx, ay - ty);
  const aimB = Math.hypot(bx - tx, by - ty);
  if (Math.abs(aimA - aimB) > 1e-3) {
    return aimB < aimA ? 'ots_b_to_a' : 'ots_a_to_b';
  }
  return null;
}

function resolveReverseOtsDirection(markerA, markerB, currentCamera, previousLayout, width, height) {
  if (currentCamera) {
    const pref = cameraDirectionPreference(markerA, markerB, currentCamera, width, height);
    if (pref) return pref;
  }
  if (previousLayout) {
    const prevCam = cameraOf(previousLayout);
    const pa = matchSubjectInLayout(markerA, previousLayout);
    const pb = matchSubjectInLayout(markerB, previousLayout, {excludeIds: pa ? new Set([pa.id]) : null});
    if (prevCam && pa && pb) {
      const [pw, ph] = dimensions(previousLayout);
      const pref = cameraDirectionPreference(pa, pb, prevCam, pw, ph);
      if (pref) return pref;
    }
  }
  return 'ots_a_to_b';
}

export function buildCameraPreset(layout, preset, {
  safeSide = null,
  subjectAId = null,
  subjectBId = null,
  otsAngleDeg = DEFAULT_OTS_ANGLE_DEG,
  previousLayout = null,
  bible = null,
  cast = null,
  width = null,
  height = null,
} = {}) {
  if (!CAMERA_PRESETS.includes(preset)) {
    throw new Error(`Unknown cinematography camera preset '${preset}'; expected one of ${CAMERA_PRESETS.join(', ')}`);
  }

  const [w, h] = dimensions(layout, width, height);
  const [markerA, markerB] = selectPrimarySubjects(layout, {subjectAId, subjectBId, bible, cast, width: w, height: h});
  const currentCam = cameraOf(layout);
  if (!markerA || !markerB) {
    return {
      changed: false,
      preset,
      safe_side: 0,
      camera: currentCam,
      layout: structuredClone(layout),
    };
  }

  const targetSide = (safeSide === 1 || safeSide === -1)
    ? safeSide
    : chooseDefaultSafeSide(markerA, markerB, currentCam, w, h);

  const ax = markerA.x * w, ay = markerA.y * h;
  const bx = markerB.x * w, by = markerB.y * h;
  const abx = bx - ax, aby = by - ay;
  const length = Math.hypot(abx, aby);
  if (length <= 1e-6) {
    return {
      changed: false,
      preset,
      safe_side: 0,
      camera: currentCam,
      layout: structuredClone(layout),
    };
  }

  const ux = abx / length, uy = aby / length;
  const nx = targetSide * (-uy), ny = targetSide * ux;
  const mx = 0.5 * (ax + bx), my = 0.5 * (ay + by);
  const fov = currentCam ? currentCam.fov : DEFAULT_FOV;
  const halfFov = toRadians(fov) / 2;

  const resolvedPreset = preset === 'reverse_ots'
    ? resolveReverseOtsDirection(markerA, markerB, currentCam, previousLayout, w, h)
    : preset;

  let nextCam;
  if (resolvedPreset === 'ots_a_to_b' || resolvedPreset === 'ots_b_to_a') {
    const theta = toRadians(clamp(finiteNumber(otsAngleDeg, DEFAULT_OTS_ANGLE_DEG), MIN_OTS_ANGLE_DEG, MAX_OTS_ANGLE_DEG));
    const [sx, sy, txAct, tyAct, backX, backY] = resolvedPreset === 'ots_a_to_b'
      ? [ax, ay, bx, by, -ux, -uy]
      : [bx, by, ax, ay, ux, uy];

    const dist = Math.max(0.06 * Math.min(w, h), DEFAULT_OTS_DISTANCE_RATIO * length);
    const rawCx = sx + dist * (Math.cos(theta) * backX + Math.sin(theta) * nx);
    const rawCy = sy + dist * (Math.cos(theta) * backY + Math.sin(theta) * ny);
    const [cx, cy] = clampRayToCanvas(sx, sy, rawCx, rawCy, w, h);

    const angT = Math.atan2(tyAct - cy, txAct - cx);
    const angS = Math.atan2(sy - cy, sx - cx);
    const deltaTS = wrapAngle(angS - angT);
    const aimShift = Math.sign(deltaTS) * Math.min(Math.abs(deltaTS) * 0.36, halfFov * 0.35);
    const aimAngle = angT + aimShift;
    const aimLen = Math.max(0.15 * Math.min(w, h), 0.85 * Math.hypot(txAct - cx, tyAct - cy));
    const [aimX, aimY] = clampRayToCanvas(
      cx,
      cy,
      cx + aimLen * Math.cos(aimAngle),
      cy + aimLen * Math.sin(aimAngle),
      w,
      h,
      0.005,
    );
    nextCam = finalizeCamera(currentCam, cx, cy, aimX, aimY, w, h);
  } else if (resolvedPreset === 'two_shot_master') {
    const tanFill = Math.tan(Math.max(toRadians(4), Math.min(toRadians(72), TWO_SHOT_FRUSTUM_FILL * halfFov)));
    const masterDist = Math.max(0.35 * length, (0.5 * length) / Math.max(tanFill, 0.12));
    const [cx, cy] = clampRayToCanvas(mx, my, mx + masterDist * nx, my + masterDist * ny, w, h);
    const actualDist = Math.hypot(cx - mx, cy - my);
    const neededHalf = Math.atan2(0.5 * length, Math.max(actualDist, 1e-6));
    const camBase = currentCam ? {...currentCam} : {
      fov: DEFAULT_FOV,
      height: DEFAULT_CAMERA_HEIGHT,
      label: 'CAMERA',
      color: '#ffffff',
    };
    if (neededHalf > 0.85 * halfFov) {
      camBase.fov = Math.min(130, Math.max(fov, Math.ceil(toDegrees(2 * neededHalf / 0.78))));
    }
    nextCam = finalizeCamera(camBase, cx, cy, mx, my, w, h);
  } else {
    if (!currentCam) {
      return buildCameraPreset(layout, 'two_shot_master', {
        safeSide: targetSide,
        subjectAId: markerA.id,
        subjectBId: markerB.id,
        bible,
        cast,
        width: w,
        height: h,
      });
    }
    const axisNow = computeAxisSide(markerA, markerB, currentCam, w, h);
    if (axisNow.side === targetSide) {
      return {
        changed: false,
        preset: resolvedPreset,
        safe_side: targetSide,
        camera: currentCam,
        layout: structuredClone(layout),
      };
    }
    const cx0 = currentCam.x * w, cy0 = currentCam.y * h;
    const tx0 = currentCam.tx * w, ty0 = currentCam.ty * h;
    const nPlusX = -uy, nPlusY = ux;
    const alphaC = (cx0 - ax) * ux + (cy0 - ay) * uy;
    const betaC = (cx0 - ax) * nPlusX + (cy0 - ay) * nPlusY;
    const alphaT = (tx0 - ax) * ux + (ty0 - ay) * uy;
    const betaT = (tx0 - ax) * nPlusX + (ty0 - ay) * nPlusY;

    let refCx, refCy, refTx, refTy;
    if (axisNow.side === -targetSide) {
      refCx = ax + alphaC * ux - betaC * nPlusX;
      refCy = ay + alphaC * uy - betaC * nPlusY;
      refTx = ax + alphaT * ux - betaT * nPlusX;
      refTy = ay + alphaT * uy - betaT * nPlusY;
    } else {
      const nudge = Math.max(0.25 * length, 0.08 * Math.min(w, h));
      refCx = ax + alphaC * ux + nudge * nx;
      refCy = ay + alphaC * uy + nudge * ny;
      refTx = tx0;
      refTy = ty0;
    }
    const footX = clamp(ax + clamp(alphaC, 0, length) * ux, 0, w);
    const footY = clamp(ay + clamp(alphaC, 0, length) * uy, 0, h);
    const [cx, cy] = clampRayToCanvas(footX, footY, refCx, refCy, w, h);
    const [aimX, aimY] = clampRayToCanvas(cx, cy, refTx, refTy, w, h, 0.005);
    nextCam = finalizeCamera(currentCam, cx, cy, aimX, aimY, w, h);
  }

  const nextLayout = structuredClone(layout);
  nextLayout.camera = nextCam;
  const changed = !currentCam || ['x', 'y', 'tx', 'ty', 'fov'].some(k => Math.abs(nextCam[k] - currentCam[k]) > 1e-6);
  return {
    changed,
    preset: resolvedPreset,
    safe_side: targetSide,
    camera: nextCam,
    layout: nextLayout,
  };
}

function hasMotivatingBridge(state, boxId) {
  for (const bridge of state?.bridges ?? []) {
    if (!record(bridge) || bridge.before !== boxId || bridge.bypass === true) continue;
    const cam = bridge.camera;
    if (record(cam)) {
      for (const key of ['movement_id', 'movement', 'secondary_movement_id', 'secondary_movement']) {
        const val = String(cam[key] || '').trim().toLowerCase();
        if (MOTIVATING_BRIDGE_MOVEMENTS.has(val)) return true;
      }
    }
  }
  return false;
}

function boxPromptText(state, index) {
  const box = state?.boxes?.[index];
  if (!box) return '';
  if (record(box.prompt_spec)) {
    try { return compilePromptSpec(box.prompt_spec); } catch { return box.prompt ?? ''; }
  }
  return [state.prompt, box.prompt].filter(Boolean).join('\n\n');
}

export function analyzeClipContinuity(state, index, {
  phase = 'opening',
  subjectAId = null,
  subjectBId = null,
  layoutOverride = null,
} = {}) {
  const boxes = state?.boxes ?? [];
  if (index < 0 || index >= boxes.length) {
    throw new RangeError(`Clip index ${index} out of range for state with ${boxes.length} boxes`);
  }
  const box = boxes[index];
  const resolved = maps.resolve(state, index);
  const trackList = tracks.enabled(state) ? tracks.trackIndices(state, index) : boxes.map((_, i) => i);
  const pos = Math.max(0, trackList.indexOf(index));

  let join;
  if (pos === 0) join = 'first';
  else if ((box.cut && box.new_scene) || (Array.isArray(box.plate_changes) && box.plate_changes.length > 0)) join = 'new_scene';
  else if (box.cut || tracks.previousIndex(state, index, true) === null) join = 'cut';
  else join = 'continue';

  if (!resolved && !layoutOverride) {
    return {
      index,
      box_id: box.id,
      phase,
      map_on: false,
      join,
      status: 'map_off',
      axis_crossed: false,
      motivated_by: '',
      reference_side: null,
      reference_clip_index: null,
      safe_side: null,
      current_side: null,
      previous_layout: null,
      warning: '',
      shot: null,
    };
  }

  const layout = layoutOverride ?? resolved[phase === 'end' ? 'end' : 'opening'];
  const w = layout?.width || resolved?.width || DEFAULT_WIDTH;
  const h = layout?.height || resolved?.height || DEFAULT_HEIGHT;
  const cast = record(box.cast) ? box.cast : (record(state.story?.[index]?.cast) ? state.story[index].cast : null);
  const promptText = boxPromptText(state, index);

  const shot = analyzeLayout(layout, {
    width: w,
    height: h,
    subjectAId,
    subjectBId,
    cast,
    bible: state.bible,
    prompt: promptText,
  });

  if (!shot.has_pair) {
    return {
      index,
      box_id: box.id,
      phase,
      map_on: true,
      join,
      status: 'insufficient_subjects',
      axis_crossed: false,
      motivated_by: '',
      reference_side: null,
      reference_clip_index: null,
      safe_side: null,
      current_side: null,
      previous_layout: null,
      warning: '',
      shot,
    };
  }

  let [markerA, markerB] = selectPrimarySubjects(layout, {
    subjectAId,
    subjectBId,
    bible: state.bible,
    cast,
    width: w,
    height: h,
  });
  let activeShot = shot;
  let currentSide = activeShot.has_camera && activeShot.axis ? activeShot.axis.side : null;

  let referenceSide = null;
  let referenceClipIndex = null;
  let previousLayout = null;
  let motivatedBy = '';

  if (join !== 'first' && join !== 'new_scene' && markerA && markerB) {
    for (let p = pos - 1; p >= 0; p--) {
      const prevIdx = trackList[p];
      const prevRes = maps.resolve(state, prevIdx);
      if (prevRes) {
        const prevEnd = prevRes.end;
        const prevCam = cameraOf(prevEnd);
        let pa = matchSubjectInLayout(markerA, prevEnd);
        let pb = matchSubjectInLayout(markerB, prevEnd, {excludeIds: pa ? new Set([pa.id]) : null});
        if (prevCam && pa && pb) {
          const [pw, ph] = dimensions(prevEnd, prevRes.width, prevRes.height);
          if (!subjectAId && !subjectBId) {
            const [prevA, prevB] = selectPrimarySubjects(prevEnd, {bible: state.bible, width: pw, height: ph});
            if (prevA && prevB && pa.id === prevB.id && pb.id === prevA.id) {
              [markerA, markerB] = [markerB, markerA];
              [pa, pb] = [pb, pa];
              activeShot = analyzeLayout(layout, {
                width: w,
                height: h,
                subjectAId: markerA.id,
                subjectBId: markerB.id,
                cast,
                bible: state.bible,
                prompt: promptText,
              });
              currentSide = activeShot.has_camera && activeShot.axis ? activeShot.axis.side : null;
            }
          }
          const prevAxis = computeAxisSide(pa, pb, prevCam, pw, ph);
          previousLayout = prevEnd;
          referenceClipIndex = prevIdx;
          if (prevAxis.side === 0) {
            referenceSide = 0;
            motivatedBy = 'neutral_on_axis_bridge';
          } else {
            referenceSide = prevAxis.side;
          }
          break;
        }
      }
      const prevBox = boxes[prevIdx];
      if ((prevBox.cut && prevBox.new_scene) || (Array.isArray(prevBox.plate_changes) && prevBox.plate_changes.length > 0)) {
        break;
      }
    }
  }

  if (phase === 'end' && resolved && markerA && markerB) {
    const openLayout = resolved.opening;
    const openCam = cameraOf(openLayout);
    const oa = matchSubjectInLayout(markerA, openLayout);
    const ob = matchSubjectInLayout(markerB, openLayout, {excludeIds: oa ? new Set([oa.id]) : null});
    if (openCam && oa && ob) {
      const openAxis = computeAxisSide(oa, ob, openCam, w, h);
      if ((openAxis.side === 1 || openAxis.side === -1) && (currentSide === 1 || currentSide === -1) && openAxis.side === -currentSide) {
        motivatedBy = 'within_shot_camera_move';
      }
      if (!previousLayout) previousLayout = openLayout;
    }
  }

  if (!motivatedBy && join === 'cut' && hasMotivatingBridge(state, box.id)) {
    motivatedBy = 'bridge_camera_move';
  }

  let status, axisCrossed, safeSide, warning = '';
  if (!activeShot.has_camera || currentSide === null) {
    status = 'no_camera';
    axisCrossed = false;
    safeSide = (referenceSide === 1 || referenceSide === -1)
      ? referenceSide
      : chooseDefaultSafeSide(markerA, markerB, null, w, h);
  } else if (currentSide === 0) {
    status = 'on_axis';
    axisCrossed = false;
    safeSide = (referenceSide === 1 || referenceSide === -1)
      ? referenceSide
      : chooseDefaultSafeSide(markerA, markerB, cameraOf(layout), w, h);
  } else if (motivatedBy === 'within_shot_camera_move') {
    status = 'motivated_crossing';
    axisCrossed = false;
    safeSide = currentSide;
  } else if (join === 'first' || join === 'new_scene' || referenceSide === null || referenceSide === 0) {
    status = 'established';
    axisCrossed = false;
    safeSide = currentSide;
  } else if (currentSide === referenceSide) {
    status = 'safe';
    axisCrossed = false;
    safeSide = referenceSide;
  } else if (motivatedBy) {
    status = 'motivated_crossing';
    axisCrossed = false;
    safeSide = currentSide;
  } else {
    status = 'crossed';
    axisCrossed = true;
    safeSide = referenceSide;
    const subNames = `${activeShot.subjects[0].name}–${activeShot.subjects[1].name}`;
    const refNum = referenceClipIndex !== null ? referenceClipIndex + 1 : index;
    warning = `180° axis crossed from Clip ${refNum}: camera jumped across the ${subNames} line of action on a same-scene cut, flipping screen directions and eyelines.`;
  }

  return {
    index,
    box_id: box.id,
    phase,
    map_on: true,
    join,
    status,
    axis_crossed: axisCrossed,
    motivated_by: motivatedBy,
    reference_side: referenceSide,
    reference_clip_index: referenceClipIndex,
    safe_side: safeSide,
    current_side: currentSide,
    previous_layout: previousLayout,
    warning,
    shot: activeShot,
  };
}

export function analyzeTimelineContinuity(state) {
  return (state?.boxes ?? []).map((_, idx) => analyzeClipContinuity(state, idx, {phase: 'opening'}));
}

export function buildCanvasAxisGuide(continuity, {show = true} = {}) {
  if (!show || !continuity?.map_on || !continuity?.shot?.has_pair) return null;
  const [subA, subB] = continuity.shot.subjects;
  return {
    show: true,
    ax: subA.x,
    ay: subA.y,
    bx: subB.x,
    by: subB.y,
    labelA: subA.name,
    labelB: subB.name,
    status: continuity.status,
    crossed: continuity.axis_crossed,
    safeSide: continuity.safe_side,
    currentSide: continuity.current_side,
  };
}

function sectionsOf(prompt) {
  const headers = [...prompt.matchAll(HEADER_RE)];
  const found = new Map();
  headers.forEach((header, num) => {
    const start = header.index + header[0].length;
    let end = num + 1 < headers.length ? headers[num + 1].index : prompt.length;
    while (end > start && ' \t\r\n'.includes(prompt[end - 1])) end--;
    if (!found.has(header[1])) found.set(header[1], [start, end]);
  });
  return found;
}

function appendOrReplaceClauseInLine(line, clause) {
  const clean = clause.trim();
  if (!clean || line.includes(clean)) return line;
  EYELINE_CLAUSE_RE.lastIndex = 0;
  const matches = [...line.matchAll(EYELINE_CLAUSE_RE)];
  if (matches.length) {
    const last = matches.at(-1);
    const prefix = line.slice(0, last.index).trimEnd();
    return `${prefix}${prefix ? ' ' : ''}${clean}${line.slice(last.index + last[0].length)}`;
  }
  const base = line.trimEnd();
  if (!base) return clean;
  const sep = '.!?;:'.includes(base.at(-1)) ? ' ' : '. ';
  return `${base}${sep}${clean}`;
}

export function insertEyelineClause(prompt, clause) {
  let clean = String(clause ?? '').trim();
  if (!clean) return prompt;
  if (!'.!?'.includes(clean.at(-1))) clean += '.';
  const text = String(prompt ?? '');
  if (text.includes(clean)) return text;

  const sections = sectionsOf(text);
  const descName = DESCRIPTIONS.find(name => sections.has(name));
  if (descName) {
    const [secStart, secEnd] = sections.get(descName);
    const body = text.slice(secStart, secEnd);
    const shotMatch = SHOT_ONE_RE.exec(body);
    if (shotMatch) {
      const updated = appendOrReplaceClauseInLine(shotMatch[0], clean);
      const absStart = secStart + shotMatch.index;
      return text.slice(0, absStart) + updated + text.slice(absStart + shotMatch[0].length);
    }
    const updatedBody = appendOrReplaceClauseInLine(body, clean);
    return text.slice(0, secStart) + updatedBody + text.slice(secEnd);
  }

  const shotMatch = SHOT_ONE_RE.exec(text);
  if (shotMatch) {
    const updated = appendOrReplaceClauseInLine(shotMatch[0], clean);
    return text.slice(0, shotMatch.index) + updated + text.slice(shotMatch.index + shotMatch[0].length);
  }

  return appendOrReplaceClauseInLine(text, clean);
}

export function applyCameraPresetToState(state, index, phase, preset, options = {}) {
  const resolved = maps.resolve(state, index);
  if (!resolved) return {changed: false};
  const continuity = analyzeClipContinuity(state, index, {
    phase,
    subjectAId: options.subjectAId ?? null,
    subjectBId: options.subjectBId ?? null,
  });
  const layout = resolved[phase === 'end' ? 'end' : 'opening'];
  const built = buildCameraPreset(layout, preset, {
    safeSide: options.safeSide ?? continuity.safe_side,
    subjectAId: options.subjectAId ?? null,
    subjectBId: options.subjectBId ?? null,
    otsAngleDeg: options.otsAngleDeg ?? DEFAULT_OTS_ANGLE_DEG,
    previousLayout: continuity.previous_layout,
    bible: state.bible,
    cast: record(state.boxes?.[index]?.cast) ? state.boxes[index].cast : null,
    width: resolved.width,
    height: resolved.height,
  });
  if (!built.changed || !built.camera) return {changed: false, preset: built.preset, safe_side: built.safe_side};
  if (Math.abs(built.camera.fov - (layout?.camera?.fov ?? resolved.look?.fov ?? DEFAULT_FOV)) > 1e-6) {
    maps.setShared(state, index, {camera: {fov: built.camera.fov}});
  }
  const coords = {
    x: built.camera.x,
    y: built.camera.y,
    tx: built.camera.tx,
    ty: built.camera.ty,
  };
  if (phase === 'end' && !resolved.opening.camera) {
    maps.move(state, index, 'opening', {kind: 'camera'}, coords);
  }
  maps.move(state, index, phase, {kind: 'camera'}, coords);
  return {changed: true, preset: built.preset, safe_side: built.safe_side, camera: built.camera};
}

export function applyEyelineClauseToBox(state, index, clause) {
  const box = state?.boxes?.[index];
  const clean = String(clause ?? '').trim();
  if (!box || !clean) return false;

  if (record(box.prompt_spec) && Array.isArray(box.prompt_spec.shots) && box.prompt_spec.shots.length > 0) {
    const shot0 = box.prompt_spec.shots[0];
    shot0.composition ??= {framing_id: '', shot_size: '', framing: ''};
    const before = String(shot0.composition.framing ?? '');
    const after = appendOrReplaceClauseInLine(before, clean.endsWith('.') ? clean : `${clean}.`);
    if (after === before) return false;
    shot0.composition.framing = after;
    try { box.prompt = compilePromptSpec(box.prompt_spec); } catch { box.prompt = insertEyelineClause(box.prompt ?? '', clean); }
    return true;
  }

  const before = box.prompt ?? '';
  const after = insertEyelineClause(before, clean);
  if (after === before) return false;
  box.prompt = after;
  return true;
}

const STATUS_BADGE = {
  safe: {text: '180° Safe', cls: 'h3cea-badge-safe'},
  established: {text: '180° Axis Set', cls: 'h3cea-badge-safe'},
  motivated_crossing: {text: '180° Motivated Move', cls: 'h3cea-badge-neutral'},
  on_axis: {text: '180° Neutral On-Axis', cls: 'h3cea-badge-neutral'},
  no_camera: {text: 'Place Camera', cls: 'h3cea-badge-neutral'},
  crossed: {text: '180° Axis Crossed', cls: 'h3cea-badge-warn'},
};

// Shared XSS-safe Cinematography Director bar mounted inside both `SceneMapSection` and `SceneMapPage`.
export class CinematographyDirectorBar {
  constructor({onToggleAxis, onPreset, onInsertClause, onPairChange} = {}) {
    injectEyelineAxisStyle();
    this.callbacks = {onToggleAxis, onPreset, onInsertClause, onPairChange};
    this.showAxis = true;
    this.pairByClip = new Map();

    this.axisCheck = domEl('input', {type: 'checkbox', checked: true});
    this.axisCheck.addEventListener('change', () => {
      this.showAxis = !!this.axisCheck.checked;
      this.callbacks.onToggleAxis?.(this.showAxis);
    });
    const toggleLabel = domEl('label', {
      className: 'h3cea-toggle',
      title: 'Draw the dashed 180° Line-of-Action guide on the map preview (editor only; never baked into rendered map images)',
    }, this.axisCheck, '180° line');

    this.badge = domEl('span', {className: 'h3cea-badge h3cea-badge-neutral'});
    this.phaseHint = domEl('span', {className: 'h3csm-hint'});
    const topRow = domEl('div', {className: 'h3cea-row'},
      domEl('span', {className: 'h3cea-title', textContent: '180° Director'}),
      this.badge,
      toggleLabel,
      this.phaseHint,
    );

    this.warningEl = domEl('p', {className: 'h3cea-warning', hidden: true});

    this.selectA = domEl('select', {className: 'h3cea-select', title: 'Primary subject A on the 180° axis'});
    this.selectB = domEl('select', {className: 'h3cea-select', title: 'Primary subject B on the 180° axis'});
    const onSelect = changedWhich => {
      if (!this.currentClipId) return;
      let a = this.selectA.value, b = this.selectB.value;
      if (a && b && a === b) {
        const alt = [...this.selectA.options].map(opt => opt.value).find(v => v !== a) ?? '';
        if (changedWhich === 'a') b = alt;
        else a = alt;
      }
      this.pairByClip.set(this.currentClipId, {subjectAId: a || null, subjectBId: b || null});
      this.callbacks.onPairChange?.({subjectAId: a || null, subjectBId: b || null});
    };
    this.selectA.addEventListener('change', () => onSelect('a'));
    this.selectB.addEventListener('change', () => onSelect('b'));

    this.pairSummary = domEl('span');
    this.pairSelectorsWrap = domEl('span', {className: 'h3cea-row', hidden: true}, this.selectA, '↔', this.selectB);
    this.pairRow = domEl('div', {className: 'h3cea-pair'}, this.pairSelectorsWrap, this.pairSummary);

    const makeBtn = (preset, label, title, extraCls = '') => {
      const btn = domEl('button', {
        type: 'button',
        className: `h3cea-btn${extraCls ? ` ${extraCls}` : ''}`,
        textContent: label,
        title,
      });
      btn.dataset.preset = preset;
      btn.addEventListener('click', () => this.callbacks.onPreset?.(preset, this.pairSelection(this.currentClipId)));
      return btn;
    };

    this.reverseOtsBtn = makeBtn('reverse_ots', 'Reverse OTS', 'Place camera at the matching 35° reverse over-the-shoulder angle on the safe 180° side');
    this.otsABBtn = makeBtn('ots_a_to_b', 'OTS A → B', 'Over Subject A’s shoulder looking toward Subject B on the safe 180° side');
    this.otsBABtn = makeBtn('ots_b_to_a', 'OTS B → A', 'Over Subject B’s shoulder looking toward Subject A on the safe 180° side');
    this.twoShotBtn = makeBtn('two_shot_master', 'Two-Shot Master', 'Frame both subjects symmetrically perpendicular to the 180° axis on the safe side');
    this.keepSafeBtn = makeBtn('keep_safe_side', 'Keep Safe 180° Side', 'Reflect an accidentally crossed camera back onto the safe side of the 180° line while preserving distance & framing', 'h3cea-btn-fix');

    this.presetsRow = domEl('div', {className: 'h3cea-presets'},
      this.reverseOtsBtn,
      this.otsABBtn,
      this.otsBABtn,
      this.twoShotBtn,
      this.keepSafeBtn,
    );

    this.clauseText = domEl('span', {className: 'h3cea-clause'});
    this.insertBtn = domEl('button', {
      type: 'button',
      className: 'h3cea-btn h3cea-btn-insert',
      textContent: 'Insert Eyeline',
      title: CONTINUITY_PROMPT_COPY.insertEyelineTitle,
    });
    this.insertBtn.dataset.action = 'insert_eyeline';
    this.insertBtn.addEventListener('click', () => {
      if (this.latestClause) this.callbacks.onInsertClause?.(this.latestClause);
    });
    this.clauseRow = domEl('div', {className: 'h3cea-clause-row', hidden: true}, this.clauseText, this.insertBtn);

    this.root = domEl('div', {className: 'h3cea-director', hidden: true},
      topRow,
      this.warningEl,
      this.pairRow,
      this.presetsRow,
      this.clauseRow,
    );
  }

  pairSelection(clipId) {
    return (clipId && this.pairByClip.get(clipId)) || {subjectAId: null, subjectBId: null};
  }

  setShowAxis(show) {
    this.showAxis = !!show;
    this.axisCheck.checked = this.showAxis;
  }

  update(state, index, {phase = 'opening', locked = false, layoutOverride = null, phaseNote = ''} = {}) {
    const box = state?.boxes?.[index];
    this.currentClipId = box?.id ?? null;
    this.axisCheck.checked = this.showAxis;

    if (!box) {
      this.root.hidden = true;
      return null;
    }

    const pair = this.pairSelection(box.id);
    const continuity = analyzeClipContinuity(state, index, {
      phase,
      subjectAId: pair.subjectAId,
      subjectBId: pair.subjectBId,
      layoutOverride,
    });

    if (!continuity.map_on || !continuity.shot?.has_pair) {
      this.root.hidden = true;
      return continuity;
    }

    this.root.hidden = false;
    const badgeSpec = STATUS_BADGE[continuity.status] ?? STATUS_BADGE.no_camera;
    this.badge.className = `h3cea-badge ${badgeSpec.cls}`;
    this.badge.textContent = badgeSpec.text;
    this.phaseHint.textContent = phaseNote;
    this.phaseHint.hidden = !phaseNote;

    this.warningEl.hidden = !continuity.warning;
    this.warningEl.textContent = continuity.warning;

    const resolved = maps.resolve(state, index);
    const activeLayout = layoutOverride ?? resolved?.[phase === 'end' ? 'end' : 'opening'];
    const allMarkers = markersOf(activeLayout);
    const [subA, subB] = continuity.shot.subjects;

    this.pairSelectorsWrap.hidden = allMarkers.length <= 2;
    if (allMarkers.length > 2) {
      const fillSelect = (sel, chosenId) => {
        sel.replaceChildren(...allMarkers.map(m => domEl('option', {
          value: m.id,
          textContent: m.label || m.text || m.id,
        })));
        sel.value = chosenId;
        sel.disabled = locked;
      };
      fillSelect(this.selectA, subA.id);
      fillSelect(this.selectB, subB.id);
    }

    if (continuity.shot.has_camera) {
      this.pairSummary.textContent = `${subA.name}: ${subA.screen_position} (${subA.eyeline}) · ${subB.name}: ${subB.screen_position} (${subB.eyeline})`;
    } else {
      this.pairSummary.textContent = `${subA.name} ↔ ${subB.name} · Choose a camera rig preset below`;
    }

    const shortName = name => (name.length > 14 ? `${name.slice(0, 13)}…` : name);
    this.otsABBtn.textContent = `OTS ${shortName(subA.name)} → ${shortName(subB.name)}`;
    this.otsBABtn.textContent = `OTS ${shortName(subB.name)} → ${shortName(subA.name)}`;

    for (const btn of [this.reverseOtsBtn, this.otsABBtn, this.otsBABtn, this.twoShotBtn]) {
      btn.disabled = locked;
    }
    const alreadySafe = continuity.shot.has_camera
      && continuity.current_side !== null
      && continuity.current_side === continuity.safe_side;
    this.keepSafeBtn.disabled = locked || alreadySafe;

    this.latestClause = continuity.shot.clause || '';
    this.clauseRow.hidden = !this.latestClause;
    this.clauseText.textContent = this.latestClause;
    this.insertBtn.disabled = locked || !this.latestClause;

    return continuity;
  }
}
