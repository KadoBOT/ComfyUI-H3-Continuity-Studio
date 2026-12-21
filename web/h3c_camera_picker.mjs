import CAMERA_CATALOG from './h3c_camera_catalog.mjs?v=50b4a4398871';
import {icon} from './h3c_icons.mjs?v=2123dfc8c97d';

const FRAMING_BY_ID = new Map(CAMERA_CATALOG.framing.map((p) => [p.id, p]));
const MOVEMENT_BY_ID = new Map(CAMERA_CATALOG.movements.map((m) => [m.id, m]));
const ANGLE_CROSS_LIST = new Set(CAMERA_CATALOG.angleCrossListIds);

export const CAMERA_CUE_KEYS = ['composition', 'shot_size', 'camera_position', 'camera_movement', 'camera_direction', 'camera_speed', 'camera_amplitude', 'depth_of_field'];
const CAMERA_SPEED_OPTIONS = ['Slow', 'Normal', 'Fast'];
const CAMERA_AMPLITUDE_OPTIONS = ['Small', 'Normal', 'Large'];
const CUE_LABELS = {
  shot_size: 'Shot size',
  composition: 'Composition',
  camera_position: 'Camera position',
  depth_of_field: 'Depth of field',
  camera_movement: 'Camera movement',
  camera_direction: 'Camera direction',
  camera_speed: 'Camera speed',
  camera_amplitude: 'Camera amplitude',
};

const assetUrl = (dir, file) => new URL(`./assets/${dir}/${file}`, import.meta.url).href;
const el = (tag, cls, text) => {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
};

function variantOf(move, variantId) {
  if (!move) return null;
  return move.variants.find((v) => v.id === variantId)
    ?? move.variants.find((v) => v.id === move.defaultVariant)
    ?? move.variants[0] ?? null;
}

export function computeCameraCuePatch({
  framingId = null,
  movementId = null,
  variantId = null,
  includeRigPosition = null,
  existingCameraPosition = '',
  cameraSpeed = null,
  cameraAmplitude = null,
} = {}) {
  const patch = {};
  const framing = framingId ? FRAMING_BY_ID.get(framingId) : null;
  if (framing) Object.assign(patch, framing.cues);
  const move = movementId ? MOVEMENT_BY_ID.get(movementId) : null;
  const variant = variantOf(move, variantId);
  if (move && variant) {
    Object.assign(patch, variant.cues);
    if (move.id !== 'move-static') {
      const speed = String(cameraSpeed ?? '').trim();
      const amplitude = String(cameraAmplitude ?? '').trim();
      if (speed) patch.camera_speed = speed;
      if (amplitude) patch.camera_amplitude = amplitude;
    }
    if (variant.rigPosition) {
      const hasConflict = Boolean(framing || String(existingCameraPosition ?? '').trim());
      const applyRig = includeRigPosition === null ? !hasConflict : Boolean(includeRigPosition);
      if (applyRig) patch.camera_position = variant.rigPosition;
    }
  }
  return patch;
}

export function summarizeShotCamera(cues = {}) {
  const clean = (k) => String(cues?.[k] ?? '').trim();
  const framing = clean('shot_size') || clean('composition');
  const movement = clean('camera_movement');
  const count = Object.values(cues ?? {}).filter((v) => String(v ?? '').trim()).length;
  return {framing, movement, count};
}

export function recommendCameraSubjects(cues = {}, subjects = []) {
  const text = `${cues?.composition ?? ''} ${cues?.camera_position ?? ''}`.trim();
  const defs = (Array.isArray(subjects) ? subjects : [])
    .filter((s) => s && String(s.target ?? '').trim())
    .map((s) => ({
      target: String(s.target).trim(),
      name: String(s.name ?? '').trim(),
      description: String(s.description ?? '').trim(),
    }));

  let stage = {
    kind: 'single',
    recommendedCount: 1,
    label: '',
    hint: '',
    asymmetric: false,
    formatPair: (a, b) => `${a.target} and ${b.target}`,
    pairHint: (a, b) => `${a.name || a.target} + ${b.name || b.target}`,
  };
  if (/over-the-shoulder|\bots\b/i.test(text)) {
    stage = {
      kind: 'ots',
      recommendedCount: 2,
      label: 'Over-the-Shoulder',
      hint: 'Over-the-Shoulder recommends 2 subjects (foreground shoulder + framed subject)',
      asymmetric: true,
      formatPair: (a, b) => `Over ${a.target}'s shoulder onto ${b.target}`,
      pairHint: (a, b) => `${a.name || a.target} shoulder → ${b.name || b.target}`,
    };
  } else if (/face-?off/i.test(text)) {
    stage = {
      kind: 'faceoff',
      recommendedCount: 2,
      label: 'Profile Face-Off',
      hint: 'Profile Face-Off recommends 2 opposing subjects',
      asymmetric: false,
      formatPair: (a, b) => `${a.target} facing ${b.target}`,
      pairHint: (a, b) => `${a.name || a.target} ↔ ${b.name || b.target}`,
    };
  } else if (/split-depth|foreground\s*(?:\/|and)\s*background/i.test(text)) {
    stage = {
      kind: 'split-depth',
      recommendedCount: 2,
      label: 'Foreground / Background Split',
      hint: 'Split-Depth recommends 2 subjects (foreground + background)',
      asymmetric: true,
      formatPair: (a, b) => `${a.target} in foreground and ${b.target} in background`,
      pairHint: (a, b) => `${a.name || a.target} (FG) + ${b.name || b.target} (BG)`,
    };
  } else if (/two-?shot/i.test(text)) {
    stage = {
      kind: 'two-shot',
      recommendedCount: 2,
      label: 'Two-Shot',
      hint: 'Two-Shot recommends 2 subjects',
      asymmetric: false,
      formatPair: (a, b) => `${a.target} and ${b.target}`,
      pairHint: (a, b) => `${a.name || a.target} + ${b.name || b.target}`,
    };
  }

  const options = [];
  const pushPairs = (group, recommended, cap) => {
    let added = 0;
    for (let i = 0; i < defs.length && added < cap; i++) {
      for (let j = stage.asymmetric ? 0 : i + 1; j < defs.length && added < cap; j++) {
        if (i === j) continue;
        const a = defs[i], b = defs[j];
        const value = stage.formatPair(a, b);
        options.push({
          value,
          label: value,
          hint: stage.pairHint(a, b),
          group,
          recommended,
        });
        added += 1;
      }
    }
  };

  if (stage.recommendedCount >= 2 && defs.length >= 2) {
    pushPairs(`Recommended for ${stage.label} (${stage.recommendedCount} subjects)`, true, 12);
  }
  for (const s of defs) {
    const desc = s.description.length > 48 ? `${s.description.slice(0, 47)}…` : s.description;
    options.push({
      value: s.target,
      label: s.target,
      hint: s.name ? (desc ? `${s.name} · ${desc}` : s.name) : desc,
      group: 'Subjects',
      target: s.target,
      recommended: false,
    });
  }
  if (stage.recommendedCount === 1 && defs.length >= 2) {
    pushPairs('Multi-subject', false, 6);
  }

  return {
    kind: stage.kind,
    recommendedCount: stage.recommendedCount,
    label: stage.label,
    hint: stage.hint,
    needsMoreSubjects: stage.recommendedCount > defs.length,
    options,
  };
}

export function matchCameraSelection(cues = {}) {
  const norm = (v) => String(v ?? '').trim().toLowerCase();
  const comp = norm(cues.composition);
  const size = norm(cues.shot_size);
  const pos = norm(cues.camera_position);
  const moveText = norm(cues.camera_movement);
  const dirText = norm(cues.camera_direction);
  const speedText = norm(cues.camera_speed);
  const ampText = norm(cues.camera_amplitude);

  let framing = null;
  if (comp) {
    framing = CAMERA_CATALOG.framing.find((p) => norm(p.cues.composition) === comp)
      ?? CAMERA_CATALOG.framing.find((p) => comp.startsWith(norm(p.label)) && (!size || norm(p.cues.shot_size) === size))
      ?? null;
  }

  let movement = null;
  let variant = null;
  if (moveText) {
    outer: for (const m of CAMERA_CATALOG.movements) {
      for (const v of m.variants) {
        if (norm(v.cues.camera_movement) === moveText && norm(v.cues.camera_direction) === dirText) {
          movement = m;
          variant = v;
          break outer;
        }
      }
    }
    if (!movement) {
      for (const m of CAMERA_CATALOG.movements) {
        const def = variantOf(m, m.defaultVariant);
        if (def && norm(def.cues.camera_movement) === moveText) {
          movement = m;
          variant = def;
          break;
        }
        const any = m.variants.find((v) => norm(v.cues.camera_movement) === moveText);
        if (any) {
          movement = m;
          variant = any;
          break;
        }
      }
    }
  }

  const cameraSpeed = CAMERA_SPEED_OPTIONS.find((s) => norm(s) === speedText) ?? null;
  const cameraAmplitude = CAMERA_AMPLITUDE_OPTIONS.find((a) => norm(a) === ampText) ?? null;

  let includeRigPosition = false;
  let rigTouched = false;
  if (variant?.rigPosition) {
    const rigMatch = pos && pos === norm(variant.rigPosition);
    if (framing) {
      includeRigPosition = Boolean(rigMatch && norm(framing.cues.camera_position) !== pos);
      rigTouched = includeRigPosition;
    } else if (pos) {
      includeRigPosition = Boolean(rigMatch);
      rigTouched = includeRigPosition;
    } else {
      includeRigPosition = true;
    }
  }

  return {
    framingId: framing?.id ?? null,
    movementId: movement?.id ?? null,
    variantId: variant?.id ?? null,
    cameraSpeed: movement?.id === 'move-static' ? null : cameraSpeed,
    cameraAmplitude: movement?.id === 'move-static' ? null : cameraAmplitude,
    includeRigPosition,
    rigTouched,
  };
}

function injectStyle() {
  if (document.getElementById('h3cam-style')) return;
  const node = el('style');
  node.id = 'h3cam-style';
  node.textContent = `
.h3cam{position:fixed;inset:0;z-index:10060;display:flex;align-items:center;justify-content:center;padding:16px;background:rgba(7,9,14,.72);color:#e6ecf5;font:13px/1.45 system-ui,-apple-system,sans-serif}
.h3cam [hidden]{display:none!important}.h3cam *{box-sizing:border-box}
.h3cam-dialog{width:min(960px,100%);max-height:min(88vh,860px);background:#161920;border:1px solid #323948;border-radius:10px;box-shadow:0 22px 54px rgba(0,0,0,.6);display:flex;flex-direction:column;overflow:hidden}
.h3cam-head{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:12px 16px;border-bottom:1px solid #272d39;background:#181c24;flex:none}
.h3cam-title{margin:0;font-size:15px;font-weight:600;color:#eef3fc}.h3cam-sub{margin:2px 0 0;font-size:12px;color:#93a0b4}
.h3cam-head-actions{display:flex;align-items:center;gap:6px;flex:none}
.h3cam-toolbar{padding:10px 16px;border-bottom:1px solid #272d39;background:#14171e;display:flex;flex-direction:column;gap:9px;flex:none}
.h3cam-mode-row{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:10px}
.h3cam-modes{display:inline-flex;background:#101319;border:1px solid #2d3442;border-radius:6px;padding:3px;gap:3px}
.h3cam-mode-btn{display:inline-flex;align-items:center;gap:6px;padding:6px 12px;border:0;border-radius:4px;background:transparent;color:#9aa6b8;font:inherit;font-weight:500;cursor:pointer}
.h3cam-mode-btn:hover{color:#e6ecf5}.h3cam-mode-btn[aria-selected=true]{background:#293545;color:#f3f7ff;box-shadow:inset 0 0 0 1px #5b8fe8}
.h3cam-mode-btn svg{width:14px;height:14px}.h3cam-dot{width:7px;height:7px;border-radius:50%;background:#6ea5ff}
.h3cam-search-wrap{position:relative;flex:1 1 220px;max-width:340px;display:flex;align-items:center}
.h3cam-search-wrap>svg{position:absolute;left:9px;width:14px;height:14px;color:#8492a8;pointer-events:none}
.h3cam-search{width:100%;height:34px;padding:0 30px 0 30px;background:#101319;border:1px solid #303746;border-radius:6px;color:#e6ecf5;font:inherit}
.h3cam-search:focus{border-color:#5b8fe8;outline:none;box-shadow:0 0 0 1px #5b8fe8}
.h3cam-search-clear{position:absolute;right:5px;width:22px;height:22px;border:0;border-radius:4px;background:transparent;color:#93a0b4;display:inline-flex;align-items:center;justify-content:center;cursor:pointer}
.h3cam-search-clear:hover{background:#262c38;color:#eef3fc}.h3cam-search-clear svg{width:13px;height:13px}
.h3cam-cats{display:flex;align-items:center;gap:6px;overflow-x:auto;padding-bottom:2px}
.h3cam-cat{padding:4px 10px;border-radius:999px;border:1px solid #2e3543;background:#1a1e27;color:#a9b5c7;font:12px/1.3 inherit;font-weight:500;white-space:nowrap;cursor:pointer}
.h3cam-cat:hover{background:#232936;color:#edf2fa}.h3cam-cat[aria-pressed=true]{background:#293545;border-color:#7ea3da;color:#f3f7ff}
.h3cam-match{margin-left:auto;font-size:12px;color:#8f9cb0;white-space:nowrap}
.h3cam-body{flex:1 1 auto;overflow-y:auto;padding:14px 16px 16px;display:flex;flex-direction:column;gap:14px;min-height:220px}
.h3cam-sec-title{margin:0 0 8px;font-size:12px;font-weight:600;color:#9aa6b8}
.h3cam-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(175px,1fr));gap:10px}
.h3cam-card{display:flex;flex-direction:column;padding:0;text-align:left;background:#1b2029;border:1px solid #2c3342;border-radius:8px;overflow:hidden;cursor:pointer;color:inherit;font:inherit}
.h3cam-card:hover{border-color:#546682;background:#202633}
.h3cam-card[aria-pressed=true]{border-color:#6ea5ff;background:#212e42;box-shadow:0 0 0 1px #6ea5ff}
.h3cam-thumb{position:relative;width:100%;aspect-ratio:3/2;background:#101319;overflow:hidden;border-bottom:1px solid #262c38}
.h3cam-thumb img{width:100%;height:100%;object-fit:cover;display:block}
.h3cam-fallback{width:100%;height:100%;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:6px;padding:8px;background:#141821;color:#93a1b7}
.h3cam-fallback svg{width:22px;height:22px;color:#6f83a6}
.h3cam-fallback-tag{font-size:12px;padding:2px 7px;border-radius:4px;background:#1e2430;border:1px dashed #3e485c;color:#a9b7cc}
.h3cam-code{position:absolute;top:6px;left:6px;padding:2px 6px;border-radius:4px;background:rgba(16,19,25,.88);border:1px solid rgba(130,148,178,.35);color:#e6ecf5;font-size:12px;font-weight:600;line-height:1.2}
.h3cam-vbadge{position:absolute;top:6px;right:6px;padding:2px 6px;border-radius:4px;background:rgba(20,26,38,.9);border:1px solid rgba(91,143,232,.45);color:#bed6ff;font-size:12px;font-weight:500;line-height:1.2}
.h3cam-check{position:absolute;bottom:6px;right:6px;width:22px;height:22px;border-radius:999px;background:#4e86e4;color:#fff;display:inline-flex;align-items:center;justify-content:center}
.h3cam-check svg{width:13px;height:13px}
.h3cam-meta{padding:7px 9px 8px;display:flex;flex-direction:column;gap:2px;min-width:0}
.h3cam-label{font-size:12px;font-weight:600;color:#e6ecf5;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.h3cam-hint{font-size:12px;color:#8f9cb0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.h3cam-craft{padding:7px 16px;border-top:1px solid #262c38;background:#13161d;display:flex;align-items:baseline;gap:8px;min-height:34px;font-size:12px;color:#9aa6b8;flex:none}
.h3cam-craft strong{color:#e6ecf5;white-space:nowrap}.h3cam-craft span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.h3cam-footer{padding:10px 16px 12px;border-top:1px solid #2b3240;background:#181c24;display:flex;flex-direction:column;gap:8px;flex:none}
.h3cam-vrow{display:flex;align-items:center;flex-wrap:wrap;gap:6px}.h3cam-vlabel{font-size:12px;font-weight:600;color:#aab6c9;margin-right:4px}
.h3cam-vchip{padding:4px 10px;border-radius:999px;border:1px solid #384152;background:#1e232e;color:#cdd7e6;font:12px/1.3 inherit;font-weight:500;cursor:pointer}
.h3cam-vchip:hover{background:#272e3d;color:#f3f7ff}.h3cam-vchip[aria-pressed=true]{background:#263c5e;border-color:#6ea5ff;color:#f3f8ff}
.h3cam-overlap{display:flex;align-items:center;gap:8px;padding:6px 10px;border-radius:6px;background:#1e2330;border:1px solid #343d50;font-size:12px;color:#cdd7e6}
.h3cam-overlap input{width:15px;height:15px;margin:0;accent-color:#5b8fe8}.h3cam-overlap-hint{color:#8f9db3}
.h3cam-cue-details{background:#11141b;border:1px solid #2a3140;border-radius:6px;font-size:12px}
.h3cam-cue-summary{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:6px 10px;cursor:pointer;list-style:none;color:#c5d3e8}
.h3cam-cue-summary::-webkit-details-marker{display:none}.h3cam-cue-toggle{color:#7da6e8;font-weight:500;white-space:nowrap}
.h3cam-cue-list{display:flex;flex-wrap:wrap;gap:5px;padding:7px 10px 8px;border-top:1px solid #222836}
.h3cam-cue-line{display:inline-flex;align-items:baseline;gap:5px;padding:2px 7px;border-radius:4px;background:#1a202c;border:1px solid #2e3748;color:#dce6f5;max-width:100%}
.h3cam-cue-k{color:#89a8d8;font-weight:600;white-space:nowrap}.h3cam-cue-v{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.h3cam-error{margin:0;color:#ffc2bb;font-size:12px}
.h3cam-bottom{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:10px}
.h3cam-staged{display:flex;align-items:center;flex-wrap:wrap;gap:6px;min-width:0}
.h3cam-pill{display:inline-flex;align-items:center;gap:6px;padding:3px 8px;border-radius:4px;background:#233046;border:1px solid #486492;font-size:12px;color:#e6f0ff}
.h3cam-pill button{border:0;background:transparent;color:#a9c4ee;cursor:pointer;padding:0 2px;font:inherit}
.h3cam-pill button:hover{color:#fff}
.h3cam-actions{display:flex;align-items:center;gap:8px;margin-left:auto}
.h3cam-empty{padding:32px 16px;text-align:center;color:#8f9cb0;border:1px dashed #2e3646;border-radius:8px}
.h3cam :is(button,input):focus-visible{outline:2px solid #8fbcff;outline-offset:2px}
`;
  document.head.append(node);
}

export class CameraPickerModal {
  constructor({
    onApply = () => ({ok: true}),
    onClear = null,
    onClose = null,
    mount = null,
    modes = ['framing', 'movement'],
    showRigPosition = true,
    title = null,
    subtitle = null,
    applyLabel = null,
    quickMovementIds = null,
    showCueDetails = true,
  } = {}) {
    injectStyle();
    this.onApply = onApply;
    this.onClear = onClear;
    this.onClose = onClose;
    this.mount = mount;
    const validModes = Array.isArray(modes) ? modes.filter((m) => m === 'framing' || m === 'movement') : [];
    this.modes = validModes.length ? [...new Set(validModes)] : ['framing', 'movement'];
    this.showRigPosition = showRigPosition !== false;
    this.defaultTitle = title;
    this.defaultSubtitle = subtitle;
    this.defaultApplyLabel = applyLabel;
    this.quickMovementIds = Array.isArray(quickMovementIds)
      ? quickMovementIds.filter((id) => MOVEMENT_BY_ID.has(id))
      : null;
    this.showCueDetails = showCueDetails !== false;
    this.root = null;
    this._open = false;
    this._onKeyDown = (event) => this._handleKeyDown(event);
    this._handledEvents = new WeakSet();
    this._restoreFocus = null;
    this._brokenAssets = new Set();
    this._dialogEl = null;
    this._searchEl = null;
    this._modeTabs = new Map();
    this._cardEntries = [];
    this._resetState();
  }

  _movementOnly() {
    return this.modes.length === 1 && this.modes[0] === 'movement';
  }

  _resetState() {
    this.shotNumber = 1;
    this.mode = this.modes[0] ?? 'framing';
    this._activeTitle = this.defaultTitle;
    this._activeSubtitle = this.defaultSubtitle;
    this._activeApplyLabel = this.defaultApplyLabel;
    this.framingCat = 'all';
    this.movementCat = 'all';
    this.query = '';
    this.currentCues = {};
    this.readOnly = false;
    this.stagedFramingId = null;
    this.stagedMovementId = null;
    this.stagedVariantId = null;
    this.stagedSpeed = null;
    this.stagedAmplitude = null;
    this._initialSpeed = null;
    this._initialAmplitude = null;
    this.includeRigPosition = false;
    this.rigTouched = false;
    this.hovered = null;
    this.errorMessage = '';
    this.detailsOpen = false;
  }

  isOpen() { return this._open; }

  open({
    shotNumber = 1,
    initialMode = 'framing',
    currentCues = {},
    initialSelection = null,
    readOnly = false,
    title = null,
    subtitle = null,
    applyLabel = null,
  } = {}) {
    injectStyle();
    this._resetState();
    this.shotNumber = shotNumber;
    this._activeTitle = title ?? this.defaultTitle;
    this._activeSubtitle = subtitle ?? this.defaultSubtitle;
    this._activeApplyLabel = applyLabel ?? this.defaultApplyLabel;
    this.mode = this.modes.includes(initialMode) ? initialMode : this.modes[0];
    this.currentCues = {...currentCues};
    this.readOnly = Boolean(readOnly);
    const norm = (v) => String(v ?? '').trim().toLowerCase();
    const selCues = initialSelection && !initialSelection.movementId && initialSelection.movement
      ? {
        camera_movement: initialSelection.movement,
        camera_direction: initialSelection.direction ?? '',
        camera_speed: initialSelection.cameraSpeed ?? initialSelection.speed ?? '',
        camera_amplitude: initialSelection.cameraAmplitude ?? initialSelection.amplitude ?? '',
      }
      : null;
    const matched = matchCameraSelection(selCues ? {...selCues, ...this.currentCues} : this.currentCues);
    const initFramingId = initialSelection?.framingId && FRAMING_BY_ID.has(initialSelection.framingId)
      ? initialSelection.framingId : null;
    this.stagedFramingId = this.modes.includes('framing') ? (initFramingId ?? matched.framingId) : null;
    const initMove = initialSelection?.movementId && MOVEMENT_BY_ID.has(initialSelection.movementId)
      ? MOVEMENT_BY_ID.get(initialSelection.movementId) : null;
    if (initMove && this.modes.includes('movement')) {
      this.stagedMovementId = initMove.id;
      this.stagedVariantId = variantOf(initMove, initialSelection.variantId)?.id ?? initMove.defaultVariant;
    } else if (this.modes.includes('movement')) {
      this.stagedMovementId = matched.movementId;
      this.stagedVariantId = matched.variantId;
    } else {
      this.stagedMovementId = null;
      this.stagedVariantId = null;
    }
    const rawSpeed = initialSelection && (initialSelection.cameraSpeed != null || initialSelection.speed != null)
      ? (initialSelection.cameraSpeed ?? initialSelection.speed)
      : matched.cameraSpeed;
    const rawAmp = initialSelection && (initialSelection.cameraAmplitude != null || initialSelection.amplitude != null)
      ? (initialSelection.cameraAmplitude ?? initialSelection.amplitude)
      : matched.cameraAmplitude;
    const resolvedSpeed = CAMERA_SPEED_OPTIONS.find((s) => norm(s) === norm(rawSpeed)) ?? null;
    const resolvedAmp = CAMERA_AMPLITUDE_OPTIONS.find((a) => norm(a) === norm(rawAmp)) ?? null;
    this.stagedSpeed = this.stagedMovementId === 'move-static' ? null : resolvedSpeed;
    this.stagedAmplitude = this.stagedMovementId === 'move-static' ? null : resolvedAmp;
    this._initialSpeed = this.stagedSpeed;
    this._initialAmplitude = this.stagedAmplitude;
    this.includeRigPosition = this.showRigPosition ? matched.includeRigPosition : false;
    this.rigTouched = this.showRigPosition ? matched.rigTouched : false;
    this._restoreFocus = document.activeElement ?? null;
    this._open = true;

    if (!this.root) {
      this.root = el('div', 'h3cam');
      this.root.addEventListener('click', (event) => {
        if (event.target === this.root) this.close();
      });
      this.root.addEventListener('keydown', this._onKeyDown);
    }
    const host = this.mount ?? document.body ?? document.head;
    if (this.root.parentNode !== host) host.append(this.root);
    globalThis.addEventListener?.('keydown', this._onKeyDown);
    this.render();
    const activeSel = this._cardEntries.find((e) =>
      e.isFraming ? e.item.id === this.stagedFramingId : e.item.id === this.stagedMovementId);
    activeSel?.card?.scrollIntoView?.({block: 'nearest'});
    (this._searchEl ?? this._dialogEl)?.focus?.();
  }

  close() {
    if (!this._open) return;
    this._open = false;
    globalThis.removeEventListener?.('keydown', this._onKeyDown);
    this.root?.remove();
    const prev = this._restoreFocus;
    this._restoreFocus = null;
    prev?.focus?.();
    this.onClose?.();
  }

  showError(message) {
    this.errorMessage = String(message ?? '');
    if (this._errorEl) {
      this._errorEl.textContent = this.errorMessage;
      this._errorEl.hidden = !this.errorMessage;
    }
  }

  destroy() {
    this.close();
    this.root = null;
    this._dialogEl = null;
    this._searchEl = null;
    this._modeTabs.clear();
    this._cardEntries = [];
  }

  _focusables() {
    if (!this._dialogEl) return [];
    const out = [];
    const walk = (node) => {
      if (!node || node.hidden) return;
      const tag = node.tagName;
      if ((tag === 'BUTTON' || tag === 'INPUT' || tag === 'SUMMARY' || tag === 'SELECT' || tag === 'TEXTAREA') && !node.disabled) {
        out.push(node);
      }
      if (tag === 'DETAILS' && !node.open) {
        for (const child of node.children ?? []) {
          if (child.tagName === 'SUMMARY') walk(child);
        }
        return;
      }
      for (const child of node.children ?? []) walk(child);
    };
    walk(this._dialogEl);
    return out;
  }

  _handleKeyDown(event) {
    if (!this._open || !event) return;
    if (this._handledEvents.has(event)) return;
    this._handledEvents.add(event);

    if (event.key === 'Escape') {
      event.preventDefault?.();
      event.stopPropagation?.();
      this.close();
      return;
    }
    if (event.key === 'Tab' && this._dialogEl) {
      const focusables = this._focusables();
      if (focusables.length) {
        const first = focusables[0];
        const last = focusables.at(-1);
        const active = document.activeElement;
        if (event.shiftKey && (active === first || !this._dialogEl.contains(active))) {
          event.preventDefault?.();
          event.stopPropagation?.();
          last.focus?.();
        } else if (!event.shiftKey && (active === last || !this._dialogEl.contains(active))) {
          event.preventDefault?.();
          event.stopPropagation?.();
          first.focus?.();
        }
      }
      return;
    }
    if (event.key === 'Enter'
      && event.target !== this._searchEl
      && !event.target?.classList?.contains?.('h3cam-search')
      && event.target?.tagName !== 'BUTTON'
      && event.target?.tagName !== 'SUMMARY') {
      const patch = this._currentPatch();
      if (Object.keys(patch).length && !this.readOnly) {
        event.preventDefault?.();
        event.stopPropagation?.();
        this._commit();
      }
    }
  }

  _hasRigConflict() {
    if (!this.showRigPosition) return false;
    const move = this.stagedMovementId ? MOVEMENT_BY_ID.get(this.stagedMovementId) : null;
    const variant = variantOf(move, this.stagedVariantId);
    if (!variant?.rigPosition) return false;
    return Boolean(this.stagedFramingId || String(this.currentCues.camera_position ?? '').trim());
  }

  _currentPatch() {
    const patch = computeCameraCuePatch({
      framingId: this.modes.includes('framing') ? this.stagedFramingId : null,
      movementId: this.modes.includes('movement') ? this.stagedMovementId : null,
      variantId: this.stagedVariantId,
      includeRigPosition: !this.showRigPosition ? false : (this._hasRigConflict() ? this.includeRigPosition : null),
      existingCameraPosition: this.currentCues.camera_position ?? '',
      cameraSpeed: this.stagedSpeed,
      cameraAmplitude: this.stagedAmplitude,
    });
    if (this.stagedMovementId) {
      if (this._initialSpeed && !this.stagedSpeed) patch.camera_speed = '';
      if (this._initialAmplitude && !this.stagedAmplitude) patch.camera_amplitude = '';
    }
    return patch;
  }

  _currentSelection() {
    const movement = this.stagedMovementId ? (MOVEMENT_BY_ID.get(this.stagedMovementId) ?? null) : null;
    const variant = variantOf(movement, this.stagedVariantId);
    return {
      framingId: this.modes.includes('framing') ? this.stagedFramingId : null,
      movementId: movement?.id ?? null,
      variantId: variant?.id ?? null,
      movement,
      variant,
      cameraSpeed: movement?.id === 'move-static' ? null : this.stagedSpeed,
      cameraAmplitude: movement?.id === 'move-static' ? null : this.stagedAmplitude,
    };
  }

  _stageFraming(id, {toggle = true} = {}) {
    this.errorMessage = '';
    this.stagedFramingId = (toggle && this.stagedFramingId === id) ? null : id;
    if (this.stagedFramingId && !this.rigTouched) this.includeRigPosition = false;
  }

  _stageMovement(item, {toggle = true} = {}) {
    this.errorMessage = '';
    if (toggle && this.stagedMovementId === item.id) {
      this.stagedMovementId = null;
      this.stagedVariantId = null;
      this.stagedSpeed = null;
      this.stagedAmplitude = null;
    } else {
      const changed = this.stagedMovementId !== item.id;
      this.stagedMovementId = item.id;
      if (changed || !this.stagedVariantId) this.stagedVariantId = item.defaultVariant;
      if (item.id === 'move-static') {
        this.stagedSpeed = null;
        this.stagedAmplitude = null;
      }
      if (changed) {
        this.rigTouched = false;
        this.includeRigPosition = !(this.stagedFramingId || String(this.currentCues.camera_position ?? '').trim());
      }
    }
  }

  _syncSelectionUI() {
    for (const {card, thumb, item, isFraming} of this._cardEntries) {
      const selected = isFraming ? this.stagedFramingId === item.id : this.stagedMovementId === item.id;
      card.setAttribute('aria-pressed', String(selected));
      const badge = [...(thumb.children ?? [])].find((c) => c.classList?.contains('h3cam-check'));
      if (selected && !badge) {
        const nextBadge = el('span', 'h3cam-check');
        nextBadge.append(icon('check'));
        thumb.append(nextBadge);
      } else if (!selected && badge) {
        badge.remove();
      }
    }
    for (const [id, staged] of [
      ['framing', Boolean(this.stagedFramingId)],
      ['movement', Boolean(this.stagedMovementId)],
    ]) {
      const tab = this._modeTabs.get(id);
      if (!tab) continue;
      const dot = [...(tab.children ?? [])].find((c) => c.classList?.contains('h3cam-dot'));
      if (staged && !dot) tab.append(el('span', 'h3cam-dot'));
      else if (!staged && dot) dot.remove();
    }
    this._updateCraft();
    this._renderFooter();
  }

  _commit() {
    if (this.readOnly) return;
    const patch = this._currentPatch();
    if (!Object.keys(patch).length) return;
    const result = this.onApply(patch, this._currentSelection());
    if (result && result.ok === false) {
      this.showError(result.error || 'Could not apply camera selection.');
      return;
    }
    this.close();
  }

  _visibleItems() {
    const q = this.query.trim().toLowerCase();
    if (this.mode === 'framing') {
      if (q) {
        return CAMERA_CATALOG.framing.filter((p) =>
          p.label.toLowerCase().includes(q) || p.shortCode.toLowerCase().includes(q)
          || p.id.toLowerCase().includes(q) || p.says.toLowerCase().includes(q) || p.use.toLowerCase().includes(q));
      }
      if (this.framingCat === 'all') return CAMERA_CATALOG.framing;
      if (this.framingCat === 'angle-roll') {
        return CAMERA_CATALOG.framing.filter((p) => p.tab === 'angle-roll' || ANGLE_CROSS_LIST.has(p.id));
      }
      return CAMERA_CATALOG.framing.filter((p) => p.tab === this.framingCat);
    }
    if (q) {
      return CAMERA_CATALOG.movements.filter((m) =>
        m.label.toLowerCase().includes(q) || m.shortCode.toLowerCase().includes(q)
        || m.id.toLowerCase().includes(q) || m.says.toLowerCase().includes(q) || m.use.toLowerCase().includes(q)
        || m.variants.some((v) => v.label.toLowerCase().includes(q) || v.cues.camera_movement.toLowerCase().includes(q)));
    }
    if (this.movementCat === 'all') return CAMERA_CATALOG.movements;
    return CAMERA_CATALOG.movements.filter((m) => m.tab === this.movementCat);
  }

  _fallbackTile(item, isFraming) {
    const box = el('div', 'h3cam-fallback');
    const prefix = isFraming ? 'Preview unavailable' : 'GIF pending';
    box.append(icon('camera'), el('span', 'h3cam-fallback-tag', `${prefix} · ${item.shortCode}`));
    return box;
  }

  _cardNode(item, isFraming) {
    const selected = isFraming ? this.stagedFramingId === item.id : this.stagedMovementId === item.id;
    const card = el('button', 'h3cam-card');
    card.type = 'button';
    card.dataset.id = item.id;
    card.setAttribute('aria-pressed', String(selected));

    const thumb = el('div', 'h3cam-thumb');
    const brokenKey = `${isFraming ? 'f' : 'm'}:${item.id}`;
    if (this._brokenAssets.has(brokenKey)) {
      thumb.append(this._fallbackTile(item, isFraming));
    } else {
      const img = el('img');
      img.src = assetUrl(isFraming ? 'camera-framing' : 'camera-moves', item.asset);
      img.alt = item.label;
      img.loading = 'lazy';
      img.addEventListener('error', () => {
        this._brokenAssets.add(brokenKey);
        if (img.parentNode === thumb) thumb.replaceChild(this._fallbackTile(item, isFraming), img);
      });
      thumb.append(img);
    }
    thumb.append(el('span', 'h3cam-code', item.shortCode));
    if (isFraming && recommendCameraSubjects(item.cues, []).recommendedCount >= 2) {
      thumb.append(el('span', 'h3cam-vbadge', '2 subj'));
    } else if (!isFraming && item.variants.length > 1) {
      thumb.append(el('span', 'h3cam-vbadge', `${item.variants.length} dirs`));
    }
    if (selected) {
      const badge = el('span', 'h3cam-check');
      badge.append(icon('check'));
      thumb.append(badge);
    }
    const meta = el('div', 'h3cam-meta');
    meta.append(
      el('span', 'h3cam-label', item.label),
      el('span', 'h3cam-hint', isFraming ? item.says : item.variants.map((v) => v.label).join(' · ')),
    );
    card.append(thumb, meta);

    card.addEventListener('mouseenter', () => { this.hovered = item; this._updateCraft(); });
    card.addEventListener('mouseleave', () => { this.hovered = null; this._updateCraft(); });
    card.addEventListener('click', () => {
      if (this.readOnly) return;
      if (isFraming) this._stageFraming(item.id, {toggle: true});
      else this._stageMovement(item, {toggle: true});
      this._syncSelectionUI();
    });
    card.addEventListener('dblclick', () => {
      if (this.readOnly) return;
      if (isFraming) this._stageFraming(item.id, {toggle: false});
      else this._stageMovement(item, {toggle: false});
      this._syncSelectionUI();
      this._commit();
    });
    this._cardEntries.push({card, thumb, item, isFraming});
    return card;
  }

  _updateCraft() {
    if (!this._craftLabel || !this._craftText) return;
    const item = this.hovered
      ?? (this.mode === 'framing' ? FRAMING_BY_ID.get(this.stagedFramingId) : MOVEMENT_BY_ID.get(this.stagedMovementId))
      ?? FRAMING_BY_ID.get(this.stagedFramingId)
      ?? MOVEMENT_BY_ID.get(this.stagedMovementId);
    if (!item) {
      this._craftLabel.textContent = 'Tip';
      this._craftText.textContent = this._movementOnly()
        ? 'Click a card to stage a camera movement, refine direction/speed/amplitude below, or double-click to apply.'
        : 'Click a card to stage it, switch tabs to combine Framing + Movement, or double-click to apply.';
      return;
    }
    const multiNote = item.cues && recommendCameraSubjects(item.cues, []).recommendedCount >= 2
      ? ' · Recommends 2 subjects' : '';
    this._craftLabel.textContent = item.label;
    this._craftText.textContent = `${item.says} Best for: ${item.use}${multiNote}`;
  }

  render() {
    if (!this.root || !this._open) return;
    const dialog = el('div', 'h3cam-dialog');
    dialog.tabIndex = -1;
    dialog.setAttribute('role', 'dialog');
    dialog.setAttribute('aria-modal', 'true');
    const dialogTitle = this._activeTitle ?? (this._movementOnly() ? 'Pick camera movement' : `Camera Picker · Shot ${this.shotNumber}`);
    const dialogSub = this._activeSubtitle ?? (this._movementOnly()
      ? 'Choose a camera movement, direction, speed, and amplitude.'
      : 'Pair a framing shot and camera movement in one visit; all H3 prompt fields stay editable.');
    dialog.setAttribute('aria-label', this._activeTitle ?? `Camera Picker — Shot ${this.shotNumber}`);
    this._dialogEl = dialog;

    // Header
    const head = el('div', 'h3cam-head');
    const titleWrap = el('div');
    titleWrap.append(
      el('h2', 'h3cam-title', dialogTitle),
      el('p', 'h3cam-sub', dialogSub),
    );
    const headActions = el('div', 'h3cam-head-actions');
    if (this.onClear) {
      const clearBtn = el('button', 'h3ct-button', 'Clear camera');
      clearBtn.type = 'button';
      clearBtn.disabled = this.readOnly;
      clearBtn.addEventListener('click', () => {
        if (this.readOnly) return;
        const res = this.onClear();
        if (res && res.ok === false) { this.showError(res.error || 'Could not clear camera cues.'); return; }
        this.close();
      });
      headActions.append(clearBtn);
    }
    const closeBtn = el('button', 'h3ct-button');
    closeBtn.type = 'button';
    closeBtn.setAttribute('aria-label', 'Close camera picker');
    closeBtn.append(icon('close'));
    closeBtn.addEventListener('click', () => this.close());
    headActions.append(closeBtn);
    head.append(titleWrap, headActions);

    // Toolbar
    const toolbar = el('div', 'h3cam-toolbar');
    const modeRow = el('div', 'h3cam-mode-row');
    this._modeTabs = new Map();

    if (this.modes.length > 1) {
      const modes = el('div', 'h3cam-modes');
      modes.setAttribute('role', 'tablist');
      modes.setAttribute('aria-label', 'Camera picker mode');
      for (const [id, label, count, iconName, staged] of [
        ['framing', 'Framing', CAMERA_CATALOG.framing.length, 'camera', Boolean(this.stagedFramingId)],
        ['movement', 'Movement & Shots', CAMERA_CATALOG.movements.length, 'motion', Boolean(this.stagedMovementId)],
      ]) {
        if (!this.modes.includes(id)) continue;
        const tab = el('button', 'h3cam-mode-btn');
        tab.type = 'button';
        tab.setAttribute('role', 'tab');
        tab.setAttribute('aria-selected', String(this.mode === id));
        tab.append(icon(iconName), el('span', null, `${label} (${count})`));
        if (staged) tab.append(el('span', 'h3cam-dot'));
        tab.addEventListener('click', () => { this.mode = id; this.render(); });
        this._modeTabs.set(id, tab);
        modes.append(tab);
      }
      modeRow.append(modes);
    }

    const searchWrap = el('div', 'h3cam-search-wrap');
    searchWrap.append(icon('search'));
    const search = el('input', 'h3cam-search');
    search.type = 'text';
    search.value = this.query;
    search.placeholder = this._movementOnly()
      ? 'Search camera movements, directions…'
      : 'Search framing, angles, lenses, moves…';
    search.setAttribute('aria-label', 'Search camera presets');
    search.addEventListener('input', () => {
      this.query = search.value;
      this._renderGridAndCats();
    });
    this._searchEl = search;
    searchWrap.append(search);
    const clearSearch = el('button', 'h3cam-search-clear');
    clearSearch.type = 'button';
    clearSearch.setAttribute('aria-label', 'Clear search');
    clearSearch.hidden = !this.query.trim();
    clearSearch.append(icon('close'));
    clearSearch.addEventListener('click', () => {
      this.query = '';
      search.value = '';
      this._renderGridAndCats();
    });
    searchWrap.append(clearSearch);
    this._clearSearchBtn = clearSearch;

    modeRow.append(searchWrap);
    this._catsEl = el('div', 'h3cam-cats');
    toolbar.append(modeRow, this._catsEl);

    // Body
    this._bodyEl = el('div', 'h3cam-body');

    // Craft note strip
    const craft = el('div', 'h3cam-craft');
    this._craftLabel = el('strong');
    this._craftText = el('span');
    craft.append(this._craftLabel, this._craftText);

    // Footer
    const footer = el('div', 'h3cam-footer');
    this._footerEl = footer;

    dialog.append(head, toolbar, this._bodyEl, craft, footer);
    this.root.replaceChildren(dialog);
    this._renderGridAndCats();
    this._updateCraft();
    this._renderFooter();
  }

  _renderGridAndCats() {
    const q = this.query.trim();
    if (this._clearSearchBtn) this._clearSearchBtn.hidden = !q;
    const isFraming = this.mode === 'framing';
    const visible = this._visibleItems();
    this._cardEntries = [];

    // Category pills
    const activeCat = isFraming ? this.framingCat : this.movementCat;
    const tabs = isFraming
      ? [
        {id: 'all', label: `All (${CAMERA_CATALOG.framing.length})`},
        ...CAMERA_CATALOG.framingTabs.map((t) => ({
          id: t.id,
          label: `${t.label} (${t.id === 'angle-roll'
            ? CAMERA_CATALOG.framing.filter((p) => p.tab === 'angle-roll' || ANGLE_CROSS_LIST.has(p.id)).length
            : CAMERA_CATALOG.framing.filter((p) => p.tab === t.id).length})`,
        })),
      ]
      : [
        {id: 'all', label: `All (${CAMERA_CATALOG.movements.length})`},
        ...CAMERA_CATALOG.movementTabs.map((t) => ({
          id: t.id,
          label: `${t.label} (${CAMERA_CATALOG.movements.filter((m) => m.tab === t.id).length})`,
        })),
      ];
    this._catsEl.replaceChildren(...tabs.map((t) => {
      const btn = el('button', 'h3cam-cat', t.label);
      btn.type = 'button';
      btn.setAttribute('aria-pressed', String(!q && activeCat === t.id));
      btn.addEventListener('click', () => {
        if (isFraming) this.framingCat = t.id;
        else this.movementCat = t.id;
        this.query = '';
        if (this._searchEl) this._searchEl.value = '';
        this._renderGridAndCats();
      });
      return btn;
    }));
    if (q) this._catsEl.append(el('span', 'h3cam-match', `${visible.length} match${visible.length === 1 ? '' : 'es'}`));

    // Card sections
    if (!visible.length) {
      this._bodyEl.replaceChildren(el('div', 'h3cam-empty', `No camera presets match “${q}”. Clear search or switch tabs.`));
      return;
    }
    const sections = [];
    if (!q && activeCat === 'all') {
      const quickIds = isFraming
        ? CAMERA_CATALOG.quickFramingIds
        : (this.quickMovementIds?.length ? this.quickMovementIds : CAMERA_CATALOG.quickMovementIds);
      const lookup = isFraming ? FRAMING_BY_ID : MOVEMENT_BY_ID;
      sections.push({title: 'Quick Picks', items: quickIds.map((id) => lookup.get(id)).filter(Boolean)});
      sections.push({title: isFraming ? `All Framing Presets (${CAMERA_CATALOG.framing.length})` : `All Movement & Creative Shots (${CAMERA_CATALOG.movements.length})`, items: visible});
    } else {
      sections.push({title: q ? `Search results for “${q}”` : tabs.find((t) => t.id === activeCat)?.label ?? 'Presets', items: visible});
    }
    this._bodyEl.replaceChildren(...sections.map((sec) => {
      const wrap = el('div');
      wrap.append(el('h3', 'h3cam-sec-title', sec.title));
      const grid = el('div', 'h3cam-grid');
      grid.append(...sec.items.map((item) => this._cardNode(item, isFraming)));
      wrap.append(grid);
      return wrap;
    }));
  }

  _renderFooter() {
    const nodes = [];
    const move = this.stagedMovementId ? MOVEMENT_BY_ID.get(this.stagedMovementId) : null;
    const variant = variantOf(move, this.stagedVariantId);

    if (move && move.variants.length > 1) {
      const vRow = el('div', 'h3cam-vrow');
      vRow.append(el('span', 'h3cam-vlabel', 'Direction / variant:'));
      for (const opt of move.variants) {
        const chip = el('button', 'h3cam-vchip', opt.label);
        chip.type = 'button';
        chip.setAttribute('aria-pressed', String(variant?.id === opt.id));
        chip.disabled = this.readOnly;
        chip.addEventListener('click', () => {
          this.stagedVariantId = opt.id;
          this._renderFooter();
        });
        vRow.append(chip);
      }
      nodes.push(vRow);
    }

    if (move && move.id !== 'move-static') {
      const tuneRow = el('div', 'h3cam-vrow');
      tuneRow.append(el('span', 'h3cam-vlabel', 'Speed:'));
      for (const opt of CAMERA_SPEED_OPTIONS) {
        const chip = el('button', 'h3cam-vchip', opt);
        chip.type = 'button';
        chip.setAttribute('aria-label', `Camera speed ${opt}`);
        chip.setAttribute('aria-pressed', String(this.stagedSpeed === opt));
        chip.disabled = this.readOnly;
        chip.addEventListener('click', () => {
          this.stagedSpeed = this.stagedSpeed === opt ? null : opt;
          this._renderFooter();
        });
        tuneRow.append(chip);
      }
      tuneRow.append(el('span', 'h3cam-vlabel', 'Amplitude:'));
      for (const opt of CAMERA_AMPLITUDE_OPTIONS) {
        const chip = el('button', 'h3cam-vchip', opt);
        chip.type = 'button';
        chip.setAttribute('aria-label', `Camera amplitude ${opt}`);
        chip.setAttribute('aria-pressed', String(this.stagedAmplitude === opt));
        chip.disabled = this.readOnly;
        chip.addEventListener('click', () => {
          this.stagedAmplitude = this.stagedAmplitude === opt ? null : opt;
          this._renderFooter();
        });
        tuneRow.append(chip);
      }
      nodes.push(tuneRow);
    }

    if (this._hasRigConflict() && variant?.rigPosition) {
      const overlap = el('label', 'h3cam-overlap');
      const chk = el('input');
      chk.type = 'checkbox';
      chk.checked = this.includeRigPosition;
      chk.disabled = this.readOnly;
      chk.setAttribute('aria-label', 'Also update Camera position for rig');
      chk.addEventListener('change', () => {
        this.includeRigPosition = chk.checked;
        this.rigTouched = true;
        this._renderFooter();
      });
      overlap.append(
        chk,
        el('strong', null, 'Also update Camera position for rig'),
        el('span', 'h3cam-overlap-hint', `(${variant.rigPosition})`),
      );
      nodes.push(overlap);
    }

    // Collapsible live H3 cue preview
    const patch = this._currentPatch();
    const keys = Object.keys(patch);
    if (this.showCueDetails) {
      const details = el('details', 'h3cam-cue-details');
      details.open = this.detailsOpen && keys.length > 0;
      const summary = el('summary', 'h3cam-cue-summary');
      const sumKeys = el('span', null, keys.length
        ? `Writes ${keys.length} H3 cue${keys.length === 1 ? '' : 's'}: ${keys.map((k) => CUE_LABELS[k] ?? k).join(' · ')}`
        : (this._movementOnly()
          ? 'Select a camera movement above to preview cues.'
          : 'Select a framing thumbnail and/or camera movement above to preview H3 cues.'));
      const sumToggle = el('span', 'h3cam-cue-toggle', keys.length ? (details.open ? 'Hide details' : 'Inspect cues') : '');
      summary.append(sumKeys, sumToggle);
      details.append(summary);
      if (keys.length) {
        const list = el('div', 'h3cam-cue-list');
        for (const k of keys) {
          const line = el('span', 'h3cam-cue-line');
          line.append(
            el('span', 'h3cam-cue-k', `${CUE_LABELS[k] ?? k}:`),
            el('span', 'h3cam-cue-v', patch[k] === '' ? '(clears stale direction)' : patch[k]),
          );
          list.append(line);
        }
        details.append(list);
        details.addEventListener('toggle', () => {
          this.detailsOpen = details.open;
          sumToggle.textContent = details.open ? 'Hide details' : 'Inspect cues';
        });
      }
      nodes.push(details);
    }

    this._errorEl = el('p', 'h3cam-error', this.errorMessage);
    this._errorEl.setAttribute('role', 'alert');
    this._errorEl.hidden = !this.errorMessage;
    nodes.push(this._errorEl);

    // Bottom staged pills + Cancel / Apply
    const bottom = el('div', 'h3cam-bottom');
    const staged = el('div', 'h3cam-staged');
    const framing = this.stagedFramingId ? FRAMING_BY_ID.get(this.stagedFramingId) : null;
    if (framing) {
      const pill = el('span', 'h3cam-pill');
      const rm = el('button', null, '×');
      rm.type = 'button';
      rm.setAttribute('aria-label', 'Unstage framing');
      rm.addEventListener('click', () => { this.stagedFramingId = null; this._syncSelectionUI(); });
      pill.append(el('span', null, `Framing: ${framing.label}`), rm);
      staged.append(pill);
    }
    if (move && variant) {
      const pill = el('span', 'h3cam-pill');
      const rm = el('button', null, '×');
      rm.type = 'button';
      rm.setAttribute('aria-label', 'Unstage movement');
      rm.addEventListener('click', () => {
        this.stagedMovementId = null;
        this.stagedVariantId = null;
        this.stagedSpeed = null;
        this.stagedAmplitude = null;
        this._syncSelectionUI();
      });
      const extras = [this.stagedSpeed, this.stagedAmplitude].filter(Boolean).join(' · ');
      pill.append(el('span', null, `Move: ${variant.label}${extras ? ` · ${extras}` : ''}`), rm);
      staged.append(pill);
    }
    if (!framing && !move) staged.append(el('span', 'h3cam-hint', 'Nothing staged'));

    const actions = el('div', 'h3cam-actions');
    const cancel = el('button', 'h3ct-button', 'Cancel');
    cancel.type = 'button';
    cancel.addEventListener('click', () => this.close());
    const applyText = this._activeApplyLabel ?? (this._movementOnly() ? 'Apply movement' : `Apply to Shot ${this.shotNumber}`);
    const apply = el('button', 'h3ct-button h3ct-primary', applyText);
    apply.type = 'button';
    apply.disabled = this.readOnly || !keys.length;
    apply.addEventListener('click', () => this._commit());
    actions.append(cancel, apply);
    bottom.append(staged, actions);
    nodes.push(bottom);

    this._footerEl.replaceChildren(...nodes);
  }
}
