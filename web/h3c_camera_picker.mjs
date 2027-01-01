import CAMERA_CATALOG from './h3c_camera_catalog.mjs?v=4490ff3449e4';
import {icon} from './h3c_icons.mjs?v=f6b3f1bd27c2';
import {createModalFocusManager} from './h3c_focus_trap.mjs?v=b350e23a78be';
import {canCombineMovements} from './h3c_prompt_spec.mjs?v=14ec68931b6a';
import {bindTablist} from './h3c_a11y.mjs?v=07682f0adb7b';
import {ensureFocusStyle} from './h3c_dom.mjs?v=59dbfd6fe908';
import {ensureThemeStyle} from './h3c_theme.mjs?v=4c27dec7b1ef';
import {PROMPT_MODE_LABELS, formatCameraBadge} from './h3c_copy.mjs?v=9c6375399648';

let nextCameraPickerId = 0;

const FRAMING_BY_ID = new Map(CAMERA_CATALOG.framing.map((p) => [p.id, p]));
const MOVEMENT_BY_ID = new Map(CAMERA_CATALOG.movements.map((m) => [m.id, m]));
const ANGLE_CROSS_LIST = new Set(CAMERA_CATALOG.angleCrossListIds);
const COMBO_RECIPES = Array.isArray(CAMERA_CATALOG.comboRecipes) ? CAMERA_CATALOG.comboRecipes : [];

export const CAMERA_CUE_KEYS = [
  'composition', 'shot_size', 'camera_position',
  'camera_movement', 'camera_direction', 'camera_speed', 'camera_amplitude',
  'camera_secondary_movement', 'camera_secondary_direction',
  'depth_of_field',
];
const CAMERA_SPEED_OPTIONS = ['Slow', 'Normal', 'Fast'];
const CAMERA_AMPLITUDE_OPTIONS = ['Small', 'Normal', 'Large'];
const CUE_LABELS = {
  shot_size: 'Shot size',
  composition: 'Composition',
  camera_position: 'Camera position',
  depth_of_field: 'Depth of field',
  camera_movement: 'Camera movement',
  camera_direction: 'Camera direction',
  camera_secondary_movement: '2nd movement',
  camera_secondary_direction: '2nd direction',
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
  secondaryMovementId = null,
  secondaryVariantId = null,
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
  const secMove = move && move.id !== 'move-static' && secondaryMovementId
    ? (MOVEMENT_BY_ID.get(secondaryMovementId) ?? null) : null;
  const secVariant = secMove && secMove.id !== 'move-static' ? variantOf(secMove, secondaryVariantId) : null;
  if (move && variant) {
    Object.assign(patch, variant.cues);
    if (secMove && secVariant) {
      patch.camera_secondary_movement = secVariant.cues.camera_movement;
      patch.camera_secondary_direction = secVariant.cues.camera_direction ?? '';
    }
    if (move.id !== 'move-static') {
      const speed = String(cameraSpeed ?? '').trim();
      const amplitude = String(cameraAmplitude ?? '').trim();
      if (speed) patch.camera_speed = speed;
      if (amplitude) patch.camera_amplitude = amplitude;
    }
    const rigPosition = variant.rigPosition || secVariant?.rigPosition || '';
    if (rigPosition) {
      const hasConflict = Boolean(framing || String(existingCameraPosition ?? '').trim());
      const applyRig = includeRigPosition === null ? !hasConflict : Boolean(includeRigPosition);
      if (applyRig) patch.camera_position = rigPosition;
    }
  }
  return patch;
}

export function summarizeShotCamera(cues = {}) {
  const clean = (k) => String(cues?.[k] ?? '').trim();
  const framing = clean('shot_size') || clean('composition');
  const primary = clean('camera_movement');
  const secondary = clean('camera_secondary_movement');
  const movement = primary && secondary ? `${primary} + ${secondary}` : (primary || secondary);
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

function matchMovementCue(moveText, dirText) {
  const norm = (v) => String(v ?? '').trim().toLowerCase();
  const mt = norm(moveText);
  const dt = norm(dirText);
  if (!mt) return {movement: null, variant: null};
  for (const m of CAMERA_CATALOG.movements) {
    for (const v of m.variants) {
      if (norm(v.cues.camera_movement) === mt && norm(v.cues.camera_direction) === dt) {
        return {movement: m, variant: v};
      }
    }
  }
  for (const m of CAMERA_CATALOG.movements) {
    const def = variantOf(m, m.defaultVariant);
    if (def && norm(def.cues.camera_movement) === mt) {
      return {movement: m, variant: def};
    }
    const any = m.variants.find((v) => norm(v.cues.camera_movement) === mt);
    if (any) {
      return {movement: m, variant: any};
    }
  }
  return {movement: null, variant: null};
}

export function matchCameraSelection(cues = {}) {
  const norm = (v) => String(v ?? '').trim().toLowerCase();
  const comp = norm(cues.composition);
  const size = norm(cues.shot_size);
  const pos = norm(cues.camera_position);
  const speedText = norm(cues.camera_speed);
  const ampText = norm(cues.camera_amplitude);

  let framing = null;
  if (comp) {
    framing = CAMERA_CATALOG.framing.find((p) => norm(p.cues.composition) === comp)
      ?? CAMERA_CATALOG.framing.find((p) => comp.startsWith(norm(p.label)) && (!size || norm(p.cues.shot_size) === size))
      ?? null;
  }

  const {movement, variant} = matchMovementCue(cues.camera_movement, cues.camera_direction);
  const {movement: secMovement, variant: secVariant} = matchMovementCue(
    cues.camera_secondary_movement,
    cues.camera_secondary_direction,
  );

  const cameraSpeed = CAMERA_SPEED_OPTIONS.find((s) => norm(s) === speedText) ?? null;
  const cameraAmplitude = CAMERA_AMPLITUDE_OPTIONS.find((a) => norm(a) === ampText) ?? null;

  let includeRigPosition = false;
  let rigTouched = false;
  const rigPosition = variant?.rigPosition || secVariant?.rigPosition || '';
  if (rigPosition) {
    const rigMatch = pos && pos === norm(rigPosition);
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
    secondaryMovementId: secMovement?.id ?? null,
    secondaryVariantId: secVariant?.id ?? null,
    cameraSpeed: movement?.id === 'move-static' ? null : cameraSpeed,
    cameraAmplitude: movement?.id === 'move-static' ? null : cameraAmplitude,
    includeRigPosition,
    rigTouched,
  };
}

function injectStyle() {
  ensureFocusStyle();
  ensureThemeStyle();
  if (document.getElementById('h3cam-style')) return;
  const node = el('style');
  node.id = 'h3cam-style';
  node.textContent = `
.h3cam{position:fixed;inset:0;z-index:10060;display:flex;align-items:center;justify-content:center;padding:16px;background:var(--h3c-backdrop,rgba(10,14,21,.75));backdrop-filter:var(--h3c-backdrop-blur,blur(2px));color:var(--h3c-text,#dfe3ea);font:13px/1.45 system-ui,-apple-system,sans-serif}
.h3cam [hidden]{display:none!important}.h3cam *{box-sizing:border-box}
.h3cam-dialog{width:min(960px,100%);max-height:min(88vh,860px);background:var(--h3c-surface,#1d2027);border:1px solid var(--h3c-border-strong,#414754);border-radius:var(--h3c-dialog-radius,12px);box-shadow:var(--h3c-dialog-shadow,0 20px 60px rgba(0,0,0,.6));display:flex;flex-direction:column;overflow:hidden}
.h3cam-head{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:14px 18px;border-bottom:1px solid var(--h3c-border-strong,#414754);background:var(--h3c-surface,#1d2027);flex:none}
.h3cam-title{margin:0;font-size:15px;font-weight:600;color:var(--h3c-text-strong,#f0f3f8)}.h3cam-sub{margin:2px 0 0;font-size:12px;color:var(--h3b-muted,#aab1bd)}
.h3cam-head-actions{display:flex;align-items:center;gap:6px;flex:none}
.h3cam-close{min-width:30px;min-height:30px;padding:0 6px;border:1px solid transparent;border-radius:var(--h3c-control-radius,6px);background:transparent;color:var(--h3b-muted,#aab1bd);display:inline-flex;align-items:center;justify-content:center;cursor:pointer}
.h3cam-close:hover:not(:disabled){background:var(--h3b-hover,#2e343f);border-color:transparent;color:var(--h3c-text-strong,#f0f3f8)}
.h3cam-close svg{width:16px;height:16px}
.h3cam-toolbar{padding:10px 16px;border-bottom:1px solid #272d39;background:#14171e;display:flex;flex-direction:column;gap:9px;flex:none}
.h3cam-mode-row{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:10px}
.h3cam-mode-controls{display:flex;align-items:center;gap:8px;flex:1 1 260px;justify-content:flex-end;min-width:0}
.h3cam-modes{display:inline-flex;background:#101319;border:1px solid #2d3442;border-radius:6px;padding:3px;gap:3px}
.h3cam-mode-btn{display:inline-flex;align-items:center;gap:6px;padding:6px 12px;border:0;border-radius:4px;background:transparent;color:#9aa6b8;font:inherit;font-weight:500;cursor:pointer}
.h3cam-mode-btn:hover{color:#e6ecf5}.h3cam-mode-btn[aria-selected=true]{background:#293545;color:#f3f7ff;box-shadow:inset 0 0 0 1px #5b8fe8}
.h3cam-mode-btn svg{width:14px;height:14px}.h3cam-dot{width:7px;height:7px;border-radius:50%;background:#6ea5ff}
.h3cam-motion-btn{display:inline-flex;align-items:center;gap:6px;height:34px;padding:0 11px;border-radius:6px;border:1px solid #303746;background:#1a1e27;color:#cdd7e6;font:12px/1.3 inherit;font-weight:500;white-space:nowrap;cursor:pointer;flex:none}
.h3cam-motion-btn:hover{background:#232936;border-color:#4b576e;color:#f3f7ff}
.h3cam-motion-btn[aria-pressed=true]{background:#263c5e;border-color:#6ea5ff;color:#f3f8ff}
.h3cam-motion-btn svg{width:14px;height:14px;flex:none}
.h3cam-search-wrap{position:relative;flex:1 1 220px;max-width:340px;display:flex;align-items:center}
.h3cam-search-wrap>svg{position:absolute;left:9px;width:14px;height:14px;color:#8492a8;pointer-events:none}
.h3cam-search{width:100%;height:34px;padding:0 calc(var(--h3c-target-min,24px) + 10px) 0 30px;background:#101319;border:1px solid #303746;border-radius:6px;color:#e6ecf5;font:inherit}
.h3cam-search:focus{border-color:#5b8fe8;box-shadow:0 0 0 1px #5b8fe8}
.h3cam-search-clear{position:absolute;right:4px;width:var(--h3c-target-min,24px);height:var(--h3c-target-min,24px);min-width:var(--h3c-target-min,24px);min-height:var(--h3c-target-min,24px);padding:0;border:0;border-radius:4px;background:transparent;color:#93a0b4;display:inline-flex;align-items:center;justify-content:center;cursor:pointer}
.h3cam-search-clear:hover{background:#262c38;color:#eef3fc}.h3cam-search-clear:focus-visible{outline:2px solid #8fbcff;outline-offset:1px}.h3cam-search-clear svg{width:13px;height:13px}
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
.h3cam-card-disabled{opacity:.4;cursor:not-allowed;border-color:#242935;background:#151820}
.h3cam-card-disabled:hover{border-color:#242935;background:#151820}
.h3cam-thumb{position:relative;width:100%;aspect-ratio:3/2;background:#101319;overflow:hidden;border-bottom:1px solid #262c38}
.h3cam-thumb img,.h3cam-thumb canvas{width:100%;height:100%;object-fit:cover;display:block}
.h3cam-fallback{width:100%;height:100%;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:6px;padding:8px;background:#141821;color:#93a1b7}
.h3cam-fallback svg{width:22px;height:22px;color:#6f83a6}
.h3cam-fallback-tag{font-size:12px;padding:2px 7px;border-radius:4px;background:#1e2430;border:1px dashed #3e485c;color:#a9b7cc}
.h3cam-code{position:absolute;top:6px;left:6px;padding:2px 6px;border-radius:4px;background:rgba(16,19,25,.88);border:1px solid rgba(130,148,178,.35);color:#e6ecf5;font-size:12px;font-weight:600;line-height:1.2}
.h3cam-vbadge{position:absolute;top:6px;right:6px;padding:2px 6px;border-radius:4px;background:rgba(20,26,38,.9);border:1px solid rgba(91,143,232,.45);color:#bed6ff;font-size:12px;font-weight:500;line-height:1.2}
.h3cam-pbadge{position:absolute;bottom:6px;left:6px;padding:2px 6px;border-radius:4px;background:rgba(38,60,94,.92);border:1px solid #6ea5ff;color:#e6f0ff;font-size:11px;font-weight:600;line-height:1.2}
.h3cam-check{position:absolute;bottom:6px;right:6px;width:22px;height:22px;border-radius:999px;background:#4e86e4;color:#fff;display:inline-flex;align-items:center;justify-content:center}
.h3cam-check svg{width:13px;height:13px}
.h3cam-meta{padding:7px 9px 8px;display:flex;flex-direction:column;gap:2px;min-width:0}
.h3cam-label{font-size:12px;font-weight:600;color:#e6ecf5;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.h3cam-hint{font-size:12px;color:#8f9cb0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.h3cam-hint-reason{color:#f0b37e;font-weight:500}
.h3cam-slots{display:flex;align-items:center;flex-wrap:wrap;gap:6px;padding-top:2px;font-size:12px}
.h3cam-slot-label{font-weight:600;color:#9aa6b8;margin-right:2px}
.h3cam-slot-wrap{display:inline-flex;align-items:center;border-radius:6px;border:1px solid #354055;background:#1a202c;overflow:hidden}
.h3cam-slot-wrap.active{border-color:#6ea5ff;background:#22314a;box-shadow:0 0 0 1px rgba(110,165,255,.35)}
.h3cam-slot-btn{border:0;background:transparent;color:#dce6f5;padding:4px 9px;min-height:var(--h3c-target-min,24px);font:12px/1.3 inherit;font-weight:500;cursor:pointer}
.h3cam-slot-btn:hover:not(:disabled){color:#fff}
.h3cam-slot-rm{border:0;border-left:1px solid #303a4e;background:transparent;color:#9eb3d6;padding:0 6px;font:12px/1.3 inherit;cursor:pointer}
.h3cam-slot-rm:hover:not(:disabled){background:#2d3c56;color:#fff}
.h3cam-combine-btn{padding:4px 10px;border-radius:6px;border:1px dashed #4a6390;background:#18202e;color:#bed6ff;font:12px/1.3 inherit;font-weight:500;cursor:pointer}
.h3cam-combine-btn:hover:not(:disabled){border-color:#6ea5ff;background:#202d44;color:#f3f8ff}
.h3cam-combine-btn[aria-pressed=true]{border-style:solid;border-color:#6ea5ff;background:#263c5e;color:#f3f8ff}
.h3cam-slot-plus{color:#7f90ab;font-weight:600}
.h3cam-slot-cap,.h3cam-slot-hint{color:#8f9cb0;font-size:11px}
.h3cam-recipes{display:flex;flex-direction:column;gap:6px;padding:8px 10px;border-radius:8px;border:1px solid #283042;background:#131720}
.h3cam-recipe-row{display:flex;align-items:center;flex-wrap:wrap;gap:5px}
.h3cam-recipe-group{font-size:11px;font-weight:600;color:#8f9cb0;min-width:52px}
.h3cam-recipe{padding:3px 9px;border-radius:999px;border:1px solid #354055;background:#1c2230;color:#cfd9e8;font:12px/1.3 inherit;font-weight:500;cursor:pointer}
.h3cam-recipe:hover:not(:disabled){border-color:#6178a3;background:#242d40;color:#f4f8ff}
.h3cam-recipe[aria-pressed=true]{border-color:#6ea5ff;background:#263c5e;color:#f3f8ff}
.h3cam-craft{padding:7px 16px;border-top:1px solid #262c38;background:#13161d;display:flex;align-items:baseline;gap:8px;min-height:34px;font-size:12px;color:#9aa6b8;flex:none}
.h3cam-craft strong{color:#e6ecf5;white-space:nowrap}.h3cam-craft span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.h3cam-footer{padding:12px 18px;border-top:1px solid var(--h3c-border-strong,#414754);background:var(--h3c-surface-low,#181c23);display:flex;flex-direction:column;gap:8px;flex:none}
.h3cam-vrow{display:flex;align-items:center;flex-wrap:wrap;gap:6px}.h3cam-vlabel{font-size:12px;font-weight:600;color:#aab6c9;margin-right:4px}
.h3cam-vchip{padding:4px 10px;border-radius:999px;border:1px solid #384152;background:#1e232e;color:#cdd7e6;font:12px/1.3 inherit;font-weight:500;cursor:pointer}
.h3cam-vchip:hover{background:#272e3d;color:#f3f7ff}.h3cam-vchip[aria-pressed=true]{background:#263c5e;border-color:#6ea5ff;color:#f3f8ff}
.h3cam-overlap{display:flex;align-items:center;justify-content:flex-start;gap:8px;padding:6px 10px;border-radius:6px;background:#1e2330;border:1px solid #343d50;font-size:12px;color:#cdd7e6}
.h3cam-overlap-hint{color:#8f9db3}
.h3cam-cue-details{background:#11141b;border:1px solid #2a3140;border-radius:6px;font-size:12px}
.h3cam-cue-summary{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:6px 10px;cursor:pointer;list-style:none;color:#c5d3e8}
.h3cam-cue-summary::-webkit-details-marker{display:none}.h3cam-cue-toggle{color:#7da6e8;font-weight:500;white-space:nowrap}
.h3cam-cue-list{display:flex;flex-wrap:wrap;gap:5px;padding:7px 10px 8px;border-top:1px solid #222836}
.h3cam-cue-line{display:inline-flex;align-items:baseline;gap:5px;padding:2px 7px;border-radius:4px;background:#1a202c;border:1px solid #2e3748;color:#dce6f5;max-width:100%}
.h3cam-cue-k{color:#89a8d8;font-weight:600;white-space:nowrap}.h3cam-cue-v{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.h3cam-error{margin:0;color:#ffc2bb;font-size:12px}
.h3cam-bottom{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:10px}
.h3cam-staged{display:flex;align-items:center;flex-wrap:wrap;gap:6px;min-width:0}
.h3cam-pill{display:inline-flex;align-items:center;gap:var(--h3c-target-gap,4px);padding:0 2px 0 8px;min-height:var(--h3c-target-min,24px);border-radius:4px;background:#233046;border:1px solid #486492;font-size:12px;color:#e6f0ff}
.h3cam-pill button{border:0;background:transparent;color:#a9c4ee;cursor:pointer;padding:0;border-radius:3px;font:inherit}
.h3cam-pill button:hover{color:#fff}
.h3cam-actions{display:flex;align-items:center;gap:8px;margin-left:auto}
.h3cam .h3ct-button{background:var(--h3c-btn-bg,#252a33);border:1px solid var(--h3c-btn-border,#414754);border-radius:var(--h3c-control-radius,6px);color:var(--h3c-text,#dfe3ea);padding:6px 12px;font:inherit;font-weight:500;cursor:pointer}
.h3cam .h3ct-button:hover:not(:disabled){background:var(--h3c-btn-hover,#2e343f)}
.h3cam .h3ct-button.h3ct-primary{background:var(--h3b-accent,#3d6bb8);border-color:var(--h3b-accent-line,#5283d6);color:#fff;font-weight:600}
.h3cam .h3ct-button.h3ct-primary:hover:not(:disabled){background:var(--h3b-accent-hover,#335ea6)}
.h3cam .h3ct-button:disabled{opacity:.45;cursor:not-allowed}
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
    allowCombine = true,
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
    this.defaultAllowCombine = allowCombine !== false;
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
    this._focusManager = createModalFocusManager({
      container: () => this._dialogEl,
      initialFocus: () => this._searchEl ?? this._dialogEl,
    });
    this._brokenAssets = new Set();
    this._stillFrames = new Map();
    this._reducedMotionMql = null;
    this._onReducedMotionChange = (event) => {
      this.previewsPaused = Boolean(event?.matches ?? this._reducedMotionMql?.matches);
      this._syncMotionToggle();
      this._syncAllCardMedia();
    };
    this.previewsPaused = false;
    this._bindReducedMotion();
    this._dialogEl = null;
    this._searchEl = null;
    this._motionBtn = null;
    this._slotsEl = null;
    this._modeTabs = new Map();
    this._cardEntries = [];
    this._recipeBtns = [];
    this._resetState();
  }

  _bindReducedMotion() {
    if (this._reducedMotionMql) return;
    const mql = globalThis.matchMedia?.('(prefers-reduced-motion: reduce)') ?? null;
    if (!mql) return;
    this._reducedMotionMql = mql;
    this.previewsPaused = Boolean(mql.matches);
    if (typeof mql.addEventListener === 'function') {
      mql.addEventListener('change', this._onReducedMotionChange);
    } else if (typeof mql.addListener === 'function') {
      mql.addListener(this._onReducedMotionChange);
    }
  }

  _unbindReducedMotion() {
    const mql = this._reducedMotionMql;
    if (!mql) return;
    if (typeof mql.removeEventListener === 'function') {
      mql.removeEventListener('change', this._onReducedMotionChange);
    } else if (typeof mql.removeListener === 'function') {
      mql.removeListener(this._onReducedMotionChange);
    }
    this._reducedMotionMql = null;
  }

  _movementOnly() {
    return this.modes.length === 1 && this.modes[0] === 'movement';
  }

  _resetState() {
    this.shotNumber = 1;
    this.mode = this.modes[0] ?? 'framing';
    this.allowCombine = this.defaultAllowCombine;
    this.activeMoveSlot = 1;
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
    this.stagedSecondaryMovementId = null;
    this.stagedSecondaryVariantId = null;
    this.stagedSpeed = null;
    this.stagedAmplitude = null;
    this._initialSpeed = null;
    this._initialAmplitude = null;
    this._initialMovementPresent = false;
    this._initialSecondaryPresent = false;
    this._hasUnmatchedSecondary = false;
    this._hadConflictingSecondary = false;
    this._movementTouched = false;
    this._craftNotice = '';
    this.includeRigPosition = false;
    this.rigTouched = false;
    this.hovered = null;
    this.hoveredIsFraming = false;
    this.hoveredCard = null;
    this.hoveredRecipe = null;
    this.focused = null;
    this.focusedIsFraming = false;
    this.focusedCard = null;
    this.focusedRecipe = null;
    this._lastInteraction = 'hover';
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
    allowCombine = null,
    initialMoveSlot = null,
  } = {}) {
    injectStyle();
    this._bindReducedMotion();
    this._resetState();
    this.shotNumber = shotNumber;
    this.allowCombine = allowCombine === null ? this.defaultAllowCombine : Boolean(allowCombine);
    this._activeTitle = title ?? this.defaultTitle;
    this._activeSubtitle = subtitle ?? this.defaultSubtitle;
    this._activeApplyLabel = applyLabel ?? this.defaultApplyLabel;
    this.mode = this.modes.includes(initialMode) ? initialMode : this.modes[0];
    this.currentCues = {...currentCues};
    this.readOnly = Boolean(readOnly);
    const norm = (v) => String(v ?? '').trim().toLowerCase();
    const selCues = {};
    if (initialSelection) {
      if (!initialSelection.movementId && initialSelection.movement) {
        selCues.camera_movement = initialSelection.movement;
        selCues.camera_direction = initialSelection.direction ?? '';
      }
      if (!initialSelection.secondaryMovementId && initialSelection.secondaryMovement) {
        selCues.camera_secondary_movement = initialSelection.secondaryMovement;
        selCues.camera_secondary_direction = initialSelection.secondaryDirection ?? '';
      }
      if (initialSelection.cameraSpeed != null || initialSelection.speed != null) {
        selCues.camera_speed = initialSelection.cameraSpeed ?? initialSelection.speed ?? '';
      }
      if (initialSelection.cameraAmplitude != null || initialSelection.amplitude != null) {
        selCues.camera_amplitude = initialSelection.cameraAmplitude ?? initialSelection.amplitude ?? '';
      }
    }
    const matched = matchCameraSelection(Object.keys(selCues).length ? {...selCues, ...this.currentCues} : this.currentCues);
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

    const rawPrimMove = String(this.currentCues.camera_movement ?? initialSelection?.movement ?? '').trim();
    const rawPrimId = String(initialSelection?.movementId ?? '').trim();
    this._initialMovementPresent = Boolean(rawPrimMove || rawPrimId || this.stagedMovementId);
    const rawSecMove = String(this.currentCues.camera_secondary_movement ?? initialSelection?.secondaryMovement ?? '').trim();
    const rawSecDir = String(this.currentCues.camera_secondary_direction ?? initialSelection?.secondaryDirection ?? '').trim();
    const rawSecId = String(initialSelection?.secondaryMovementId ?? '').trim();
    this._initialSecondaryPresent = Boolean(rawSecMove || rawSecDir || rawSecId);

    if (this.modes.includes('movement') && this.allowCombine) {
      const initSecMove = rawSecId && MOVEMENT_BY_ID.has(rawSecId) ? MOVEMENT_BY_ID.get(rawSecId) : null;
      const candSecId = initSecMove ? initSecMove.id : matched.secondaryMovementId;
      const candSecVarId = initSecMove
        ? (variantOf(initSecMove, initialSelection?.secondaryVariantId)?.id ?? initSecMove.defaultVariant)
        : matched.secondaryVariantId;
      if (candSecId && this.stagedMovementId) {
        const compat = canCombineMovements(this.stagedMovementId, candSecId);
        if (compat.ok) {
          this.stagedSecondaryMovementId = candSecId;
          this.stagedSecondaryVariantId = candSecVarId;
        } else {
          this._hadConflictingSecondary = true;
        }
      } else if (rawSecMove || rawSecId || rawSecDir) {
        this._hasUnmatchedSecondary = true;
      }
    } else if (rawSecMove || rawSecId || rawSecDir) {
      this._hasUnmatchedSecondary = true;
    }

    if (initialMoveSlot === 2 && this.allowCombine && this.modes.includes('movement')
        && this.stagedMovementId && this.stagedMovementId !== 'move-static') {
      this.activeMoveSlot = 2;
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
    this._movementTouched = false;
    const previousFocus = document.activeElement ?? null;
    this._open = true;

    if (!this.root) {
      this.root = el('div', 'h3cam');
      this.root.setAttribute('data-h3c-surface', '');
      this.root.addEventListener('click', (event) => {
        event.stopPropagation();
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
    this._focusManager.activate({
      container: this._dialogEl,
      previousFocus,
      initialFocus: () => this._searchEl ?? this._dialogEl,
    });
  }

  close() {
    if (!this._open) return;
    this._open = false;
    globalThis.removeEventListener?.('keydown', this._onKeyDown);
    this.root?.remove();
    this._focusManager.deactivate({restoreFocus: true});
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
    this._unbindReducedMotion();
    this.root = null;
    this._dialogEl = null;
    this._searchEl = null;
    this._motionBtn = null;
    this._slotsEl = null;
    this._modeTabs.clear();
    this._stillFrames.clear();
    this._cardEntries = [];
    this._recipeBtns = [];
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
    if (event.key === 'Tab') return;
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

  _activeRigPosition() {
    if (!this.showRigPosition) return '';
    const move = this.stagedMovementId ? MOVEMENT_BY_ID.get(this.stagedMovementId) : null;
    const variant = variantOf(move, this.stagedVariantId);
    const secMove = this.allowCombine && this.stagedSecondaryMovementId
      ? MOVEMENT_BY_ID.get(this.stagedSecondaryMovementId) : null;
    const secVariant = variantOf(secMove, this.stagedSecondaryVariantId);
    return variant?.rigPosition || secVariant?.rigPosition || '';
  }

  _hasRigConflict() {
    const rigPos = this._activeRigPosition();
    if (!rigPos) return false;
    return Boolean(this.stagedFramingId || String(this.currentCues.camera_position ?? '').trim());
  }

  _includeMovementInPatch() {
    if (!this.modes.includes('movement')) return false;
    return !this.modes.includes('framing') || this._movementTouched;
  }

  _currentPatch() {
    const includeMove = this._includeMovementInPatch();
    const patch = computeCameraCuePatch({
      framingId: this.modes.includes('framing') ? this.stagedFramingId : null,
      movementId: includeMove ? this.stagedMovementId : null,
      variantId: includeMove ? this.stagedVariantId : null,
      secondaryMovementId: includeMove && this.allowCombine ? this.stagedSecondaryMovementId : null,
      secondaryVariantId: includeMove && this.allowCombine ? this.stagedSecondaryVariantId : null,
      includeRigPosition: !this.showRigPosition ? false : (this._hasRigConflict() ? this.includeRigPosition : null),
      existingCameraPosition: this.currentCues.camera_position ?? '',
      cameraSpeed: includeMove ? this.stagedSpeed : null,
      cameraAmplitude: includeMove ? this.stagedAmplitude : null,
    });
    if (!includeMove && this.stagedFramingId && this._hasRigConflict() && this.includeRigPosition) {
      patch.camera_position = this._activeRigPosition();
    } else if (includeMove) {
      if (this.stagedMovementId) {
        if (this._initialSpeed && !this.stagedSpeed) patch.camera_speed = '';
        if (this._initialAmplitude && !this.stagedAmplitude) patch.camera_amplitude = '';
      } else if (this._movementTouched && this._initialMovementPresent && this.stagedFramingId) {
        patch.camera_movement = '';
        patch.camera_direction = '';
        if (this._initialSpeed) patch.camera_speed = '';
        if (this._initialAmplitude) patch.camera_amplitude = '';
      }
      if (this._movementTouched && this._initialSecondaryPresent && !this.stagedSecondaryMovementId
          && (this.stagedMovementId || this.stagedFramingId)) {
        patch.camera_secondary_movement = '';
        patch.camera_secondary_direction = '';
      }
    }
    return patch;
  }

  _currentSelection() {
    const movement = this.stagedMovementId ? (MOVEMENT_BY_ID.get(this.stagedMovementId) ?? null) : null;
    const variant = variantOf(movement, this.stagedVariantId);
    const secAllowed = this.allowCombine && movement && movement.id !== 'move-static';
    const secondaryMovement = secAllowed && this.stagedSecondaryMovementId
      ? (MOVEMENT_BY_ID.get(this.stagedSecondaryMovementId) ?? null) : null;
    const secondaryVariant = variantOf(secondaryMovement, this.stagedSecondaryVariantId);
    return {
      framingId: this.modes.includes('framing') ? this.stagedFramingId : null,
      movementId: movement?.id ?? null,
      variantId: variant?.id ?? null,
      movement,
      variant,
      secondaryMovementId: secondaryMovement?.id ?? null,
      secondaryVariantId: secondaryVariant?.id ?? null,
      secondaryMovement,
      secondaryVariant,
      cameraSpeed: movement?.id === 'move-static' ? null : this.stagedSpeed,
      cameraAmplitude: movement?.id === 'move-static' ? null : this.stagedAmplitude,
      movementTouched: !this.modes.includes('framing') ? true : this._movementTouched,
    };
  }

  _activeRecipe() {
    if (!this.allowCombine || !this.stagedMovementId || !this.stagedSecondaryMovementId) return null;
    return COMBO_RECIPES.find((r) =>
      r.primary.movementId === this.stagedMovementId
      && r.primary.variantId === this.stagedVariantId
      && r.secondary.movementId === this.stagedSecondaryMovementId
      && r.secondary.variantId === this.stagedSecondaryVariantId) ?? null;
  }

  _stageFraming(id, {toggle = true} = {}) {
    this.errorMessage = '';
    this.stagedFramingId = (toggle && this.stagedFramingId === id) ? null : id;
    if (this.stagedFramingId && !this.rigTouched) this.includeRigPosition = false;
  }

  _removeMove1() {
    this._movementTouched = true;
    this._craftNotice = '';
    if (this.allowCombine && this.stagedSecondaryMovementId) {
      this.stagedMovementId = this.stagedSecondaryMovementId;
      this.stagedVariantId = this.stagedSecondaryVariantId;
      this.stagedSecondaryMovementId = null;
      this.stagedSecondaryVariantId = null;
      this.activeMoveSlot = 1;
      if (this.stagedMovementId === 'move-static') {
        this.stagedSpeed = null;
        this.stagedAmplitude = null;
      }
    } else {
      this.stagedMovementId = null;
      this.stagedVariantId = null;
      this.stagedSecondaryMovementId = null;
      this.stagedSecondaryVariantId = null;
      this.stagedSpeed = null;
      this.stagedAmplitude = null;
      this.activeMoveSlot = 1;
    }
  }

  _stageRecipe(recipe) {
    if (!recipe || !this.allowCombine) return;
    this.errorMessage = '';
    this._craftNotice = '';
    this._movementTouched = true;
    this.stagedMovementId = recipe.primary.movementId;
    this.stagedVariantId = recipe.primary.variantId;
    this.stagedSecondaryMovementId = recipe.secondary.movementId;
    this.stagedSecondaryVariantId = recipe.secondary.variantId;
    const norm = (v) => String(v ?? '').trim().toLowerCase();
    this.stagedSpeed = CAMERA_SPEED_OPTIONS.find((s) => norm(s) === norm(recipe.speed)) ?? null;
    this.stagedAmplitude = CAMERA_AMPLITUDE_OPTIONS.find((a) => norm(a) === norm(recipe.amplitude)) ?? null;
    this.activeMoveSlot = 2;
    this.rigTouched = false;
    this.includeRigPosition = !(this.stagedFramingId || String(this.currentCues.camera_position ?? '').trim());
  }

  _stageMovement(item, {toggle = true} = {}) {
    this.errorMessage = '';
    this._craftNotice = '';
    if (this.allowCombine && this.activeMoveSlot === 2 && this.stagedMovementId) {
      if (item.id === this.stagedMovementId) return false;
      const compat = canCombineMovements(this.stagedMovementId, item.id);
      if (!compat.ok) return false;
      this._movementTouched = true;
      if (toggle && this.stagedSecondaryMovementId === item.id) {
        this.stagedSecondaryMovementId = null;
        this.stagedSecondaryVariantId = null;
      } else {
        const changed = this.stagedSecondaryMovementId !== item.id;
        this.stagedSecondaryMovementId = item.id;
        if (changed || !this.stagedSecondaryVariantId) this.stagedSecondaryVariantId = item.defaultVariant;
        if (changed) {
          this.rigTouched = false;
          this.includeRigPosition = !(this.stagedFramingId || String(this.currentCues.camera_position ?? '').trim());
        }
      }
      return true;
    }

    this._movementTouched = true;
    if (toggle && this.stagedMovementId === item.id) {
      this._removeMove1();
      return true;
    }
    if (this.allowCombine && this.stagedSecondaryMovementId === item.id) {
      const prevId = this.stagedMovementId;
      const prevVar = this.stagedVariantId;
      this.stagedMovementId = item.id;
      this.stagedVariantId = this.stagedSecondaryVariantId || item.defaultVariant;
      if (prevId && prevId !== item.id && canCombineMovements(this.stagedMovementId, prevId).ok) {
        this.stagedSecondaryMovementId = prevId;
        this.stagedSecondaryVariantId = prevVar;
      } else {
        this.stagedSecondaryMovementId = null;
        this.stagedSecondaryVariantId = null;
      }
      return true;
    }
    const changed = this.stagedMovementId !== item.id;
    this.stagedMovementId = item.id;
    if (changed || !this.stagedVariantId) this.stagedVariantId = item.defaultVariant;
    if (item.id === 'move-static') {
      this.stagedSpeed = null;
      this.stagedAmplitude = null;
      if (this.stagedSecondaryMovementId) {
        this.stagedSecondaryMovementId = null;
        this.stagedSecondaryVariantId = null;
        this._craftNotice = 'Cleared 2nd move (Static lock cannot combine with motion)';
      }
      this.activeMoveSlot = 1;
    } else if (this.stagedSecondaryMovementId) {
      const compat = canCombineMovements(this.stagedMovementId, this.stagedSecondaryMovementId);
      if (!compat.ok) {
        this.stagedSecondaryMovementId = null;
        this.stagedSecondaryVariantId = null;
        this._craftNotice = `Cleared 2nd move (${compat.reason})`;
      }
    }
    if (changed) {
      this.rigTouched = false;
      this.includeRigPosition = !(this.stagedFramingId || String(this.currentCues.camera_position ?? '').trim());
    }
    return true;
  }

  _renderSlotsBar() {
    if (!this._slotsEl) return;
    if (this.mode !== 'movement') {
      this._slotsEl.hidden = true;
      this._slotsEl.replaceChildren();
      return;
    }
    this._slotsEl.hidden = false;
    if (!this.allowCombine) {
      this._slotsEl.replaceChildren(
        el('span', 'h3cam-slot-hint', PROMPT_MODE_LABELS.cameraCombineHint),
      );
      return;
    }
    const nodes = [el('span', 'h3cam-slot-label', 'Move slots:')];
    const move1 = this.stagedMovementId ? MOVEMENT_BY_ID.get(this.stagedMovementId) : null;
    const var1 = variantOf(move1, this.stagedVariantId);
    const move2 = this.stagedSecondaryMovementId ? MOVEMENT_BY_ID.get(this.stagedSecondaryMovementId) : null;
    const var2 = variantOf(move2, this.stagedSecondaryVariantId);

    const slot1Wrap = el('span', `h3cam-slot-wrap${this.activeMoveSlot === 1 ? ' active' : ''}`);
    const slot1Btn = el('button', 'h3cam-slot-btn', move1 && var1 ? `1: ${move1.label} · ${var1.label}` : '1: Pick primary move');
    slot1Btn.type = 'button';
    slot1Btn.dataset.slot = '1';
    slot1Btn.setAttribute('aria-pressed', String(this.activeMoveSlot === 1));
    slot1Btn.disabled = this.readOnly;
    slot1Btn.addEventListener('click', () => {
      if (this.readOnly) return;
      this.activeMoveSlot = 1;
      this._syncSelectionUI();
    });
    slot1Wrap.append(slot1Btn);
    if (move1) {
      const rm1 = el('button', 'h3cam-slot-rm h3c-target-24', '×');
      rm1.type = 'button';
      rm1.setAttribute('aria-label', 'Remove Move 1');
      rm1.disabled = this.readOnly;
      rm1.addEventListener('click', () => {
        if (this.readOnly) return;
        this._removeMove1();
        this._syncSelectionUI();
      });
      slot1Wrap.append(rm1);
    }
    nodes.push(slot1Wrap);

    if (move1 && move1.id !== 'move-static') {
      nodes.push(el('span', 'h3cam-slot-plus', '+'));
      if (move2 && var2) {
        const slot2Wrap = el('span', `h3cam-slot-wrap${this.activeMoveSlot === 2 ? ' active' : ''}`);
        const slot2Btn = el('button', 'h3cam-slot-btn', `2: ${move2.label} · ${var2.label}`);
        slot2Btn.type = 'button';
        slot2Btn.dataset.slot = '2';
        slot2Btn.setAttribute('aria-pressed', String(this.activeMoveSlot === 2));
        slot2Btn.disabled = this.readOnly;
        slot2Btn.addEventListener('click', () => {
          if (this.readOnly) return;
          this.activeMoveSlot = 2;
          this._syncSelectionUI();
        });
        const rm2 = el('button', 'h3cam-slot-rm h3c-target-24', '×');
        rm2.type = 'button';
        rm2.setAttribute('aria-label', 'Remove Move 2');
        rm2.disabled = this.readOnly;
        rm2.addEventListener('click', () => {
          if (this.readOnly) return;
          this.stagedSecondaryMovementId = null;
          this.stagedSecondaryVariantId = null;
          this._movementTouched = true;
          this._syncSelectionUI();
        });
        slot2Wrap.append(slot2Btn, rm2);
        nodes.push(slot2Wrap);
      } else {
        const combineBtn = el('button', 'h3cam-combine-btn', '+ Combine 2nd move');
        combineBtn.type = 'button';
        combineBtn.setAttribute('aria-pressed', String(this.activeMoveSlot === 2));
        combineBtn.disabled = this.readOnly;
        combineBtn.addEventListener('click', () => {
          if (this.readOnly) return;
          this.activeMoveSlot = 2;
          this._syncSelectionUI();
        });
        nodes.push(combineBtn);
      }
      nodes.push(el('span', 'h3cam-slot-cap', '(max 2 axes)'));
    }
    this._slotsEl.replaceChildren(...nodes);
  }

  _syncCardEntry(entry) {
    const {card, thumb, hintEl, item, isFraming, defaultHint} = entry;
    const checkBadge = [...(thumb.children ?? [])].find((c) => c.classList?.contains('h3cam-check'));
    const primBadge = [...(thumb.children ?? [])].find((c) => c.classList?.contains('h3cam-pbadge'));
    if (isFraming) {
      const selected = this.stagedFramingId === item.id;
      card.setAttribute('aria-pressed', String(selected));
      if (selected && !checkBadge) {
        const nextBadge = el('span', 'h3cam-check');
        nextBadge.append(icon('check'));
        thumb.append(nextBadge);
      } else if (!selected && checkBadge) {
        checkBadge.remove();
      }
      return;
    }

    const isPrimary = this.stagedMovementId === item.id;
    const isSecondary = this.allowCombine && this.stagedSecondaryMovementId === item.id;
    const pickingSecond = this.allowCombine && this.activeMoveSlot === 2 && Boolean(this.stagedMovementId);
    let disabledReason = '';
    if (pickingSecond && !isPrimary) {
      const compat = canCombineMovements(this.stagedMovementId, item.id);
      if (!compat.ok) disabledReason = compat.reason;
    }

    const selected = isPrimary || isSecondary;
    card.setAttribute('aria-pressed', String(!disabledReason && selected));
    card.classList.toggle('h3cam-card-disabled', Boolean(disabledReason));
    if (disabledReason) {
      card.setAttribute('aria-disabled', 'true');
      card.title = disabledReason;
      hintEl.textContent = disabledReason;
      hintEl.classList.add('h3cam-hint-reason');
    } else {
      card.removeAttribute('aria-disabled');
      card.title = isPrimary && pickingSecond ? 'Already selected as primary move' : '';
      hintEl.textContent = defaultHint;
      hintEl.classList.remove('h3cam-hint-reason');
    }

    const showCheck = !disabledReason && selected;
    if (showCheck && !checkBadge) {
      const nextBadge = el('span', 'h3cam-check');
      nextBadge.append(icon('check'));
      thumb.append(nextBadge);
    } else if (!showCheck && checkBadge) {
      checkBadge.remove();
    }

    const badgeText = isPrimary && (pickingSecond || this.stagedSecondaryMovementId)
      ? 'Primary'
      : (isSecondary ? '2nd' : '');
    if (badgeText) {
      if (primBadge) primBadge.textContent = badgeText;
      else thumb.append(el('span', 'h3cam-pbadge', badgeText));
    } else if (primBadge) {
      primBadge.remove();
    }
  }

  _syncSelectionUI() {
    for (const entry of this._cardEntries) this._syncCardEntry(entry);
    const activeRecipeId = this._activeRecipe()?.id ?? null;
    for (const {btn, recipe} of this._recipeBtns) {
      btn.setAttribute('aria-pressed', String(recipe.id === activeRecipeId));
    }
    this._renderSlotsBar();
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
    const badge = formatCameraBadge(item.shortCode, item.label);
    const tag = el('span', 'h3cam-fallback-tag', `${prefix} · ${badge.title}`);
    tag.title = badge.title;
    tag.setAttribute('aria-label', `${prefix}: ${badge.ariaLabel}`);
    box.append(icon('camera'), tag);
    return box;
  }

  _matchingRecipes(q) {
    if (!this.allowCombine || this.mode !== 'movement') return [];
    const needle = String(q ?? '').trim().toLowerCase();
    if (!needle) return this.movementCat === 'all' ? COMBO_RECIPES : [];
    return COMBO_RECIPES.filter((r) => {
      const m1 = MOVEMENT_BY_ID.get(r.primary.movementId);
      const m2 = MOVEMENT_BY_ID.get(r.secondary.movementId);
      const hay = [
        r.id, r.label, r.group, r.says,
        m1?.label, m1?.shortCode, m2?.label, m2?.shortCode,
      ].filter(Boolean).join(' ').toLowerCase();
      return hay.includes(needle);
    });
  }

  _captureStillFrame(itemId, img) {
    if (this._stillFrames.has(itemId)) return this._stillFrames.get(itemId);
    const width = img?.naturalWidth || img?.width || 0;
    const height = img?.naturalHeight || img?.height || 0;
    if (!width || !height) return null;
    const offscreen = el('canvas');
    offscreen.width = width;
    offscreen.height = height;
    const ctx = offscreen.getContext?.('2d');
    if (!ctx || typeof ctx.drawImage !== 'function') return null;
    try {
      ctx.drawImage(img, 0, 0, width, height);
    } catch {
      return null;
    }
    this._stillFrames.set(itemId, offscreen);
    return offscreen;
  }

  _paintStillCanvas(canvas, sourceCanvas) {
    if (!canvas || !sourceCanvas) return false;
    const width = sourceCanvas.width || 0;
    const height = sourceCanvas.height || 0;
    if (!width || !height) return false;
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext?.('2d');
    if (!ctx || typeof ctx.drawImage !== 'function') return false;
    try {
      ctx.drawImage(sourceCanvas, 0, 0, width, height);
      return true;
    } catch {
      return false;
    }
  }

  _attachStillCanvas(entry, sourceCanvas) {
    if (!entry || entry.isFraming || !entry.img || entry.img.parentNode !== entry.thumb) return false;
    if (!entry.stillCanvas) {
      const canvas = el('canvas', 'h3cam-still');
      canvas.setAttribute('aria-hidden', 'true');
      canvas.hidden = true;
      entry.img.after(canvas);
      entry.stillCanvas = canvas;
    }
    const ok = this._paintStillCanvas(entry.stillCanvas, sourceCanvas);
    if (!ok) {
      entry.stillCanvas.remove();
      entry.stillCanvas = null;
      entry.stillReady = false;
      return false;
    }
    entry.stillReady = true;
    return true;
  }

  _syncCardMedia(entry) {
    if (!entry || entry.isFraming || !entry.img) return;
    const active = this.hoveredCard === entry.card || this.focusedCard === entry.card;
    const showStill = Boolean(this.previewsPaused && entry.stillReady && entry.stillCanvas && !active);
    entry.img.hidden = showStill;
    if (entry.stillCanvas) entry.stillCanvas.hidden = !showStill;
  }

  _syncCardMediaByEl(cardEl) {
    if (!cardEl) return;
    const entry = this._cardEntries.find((e) => e.card === cardEl);
    if (entry) this._syncCardMedia(entry);
  }

  _syncAllCardMedia() {
    for (const entry of this._cardEntries) this._syncCardMedia(entry);
  }

  _syncMotionToggle() {
    const btn = this._motionBtn;
    if (!btn) return;
    btn.setAttribute('aria-pressed', String(this.previewsPaused));
    btn.title = this.previewsPaused
      ? 'Play all movement previews (hover or focus a card to preview one)'
      : 'Pause all movement previews';
    btn.replaceChildren(
      icon(this.previewsPaused ? 'play' : 'pause'),
      el('span', null, this.previewsPaused ? 'Play previews' : 'Pause previews'),
    );
  }

  _cardNode(item, isFraming) {
    const card = el('button', 'h3cam-card');
    card.type = 'button';
    card.dataset.id = item.id;

    const thumb = el('div', 'h3cam-thumb');
    const brokenKey = `${isFraming ? 'f' : 'm'}:${item.id}`;
    let img = null;
    if (this._brokenAssets.has(brokenKey)) {
      thumb.append(this._fallbackTile(item, isFraming));
    } else {
      img = el('img');
      img.src = assetUrl(isFraming ? 'camera-framing' : 'camera-moves', item.asset);
      img.alt = item.label;
      img.loading = 'lazy';
      thumb.append(img);
    }
    const badge = formatCameraBadge(item.shortCode, item.label);
    const codeEl = el('span', 'h3cam-code', badge.code);
    codeEl.title = badge.title;
    codeEl.setAttribute('aria-label', badge.ariaLabel);
    thumb.append(codeEl);
    if (isFraming && recommendCameraSubjects(item.cues, []).recommendedCount >= 2) {
      thumb.append(el('span', 'h3cam-vbadge', '2 subj'));
    } else if (!isFraming && item.variants.length > 1) {
      thumb.append(el('span', 'h3cam-vbadge', `${item.variants.length} dirs`));
    }
    const defaultHint = isFraming ? item.says : item.variants.map((v) => v.label).join(' · ');
    const hintEl = el('span', 'h3cam-hint', defaultHint);
    const meta = el('div', 'h3cam-meta');
    meta.append(el('span', 'h3cam-label', item.label), hintEl);
    card.append(thumb, meta);

    const entry = {
      card, thumb, hintEl, item, isFraming, defaultHint,
      img, stillCanvas: null, stillReady: false,
    };

    if (img) {
      img.addEventListener('error', () => {
        this._brokenAssets.add(brokenKey);
        if (entry.stillCanvas) {
          entry.stillCanvas.remove();
          entry.stillCanvas = null;
        }
        entry.stillReady = false;
        if (img.parentNode === thumb) thumb.replaceChild(this._fallbackTile(item, isFraming), img);
        entry.img = null;
      });
      if (!isFraming) {
        const cached = this._stillFrames.get(item.id);
        if (cached) {
          this._attachStillCanvas(entry, cached);
        } else {
          const onLoad = () => {
            const captured = this._captureStillFrame(item.id, img);
            if (!captured) return;
            for (const candidate of this._cardEntries) {
              if (!candidate.isFraming && candidate.item.id === item.id && !candidate.stillReady) {
                this._attachStillCanvas(candidate, captured);
                this._syncCardMedia(candidate);
              }
            }
            if (!entry.stillReady) {
              this._attachStillCanvas(entry, captured);
              this._syncCardMedia(entry);
            }
          };
          img.addEventListener('load', onLoad);
          if (img.complete && img.naturalWidth > 0) onLoad();
        }
      }
    }

    card.addEventListener('mouseenter', () => {
      const prevCard = this.hoveredCard;
      this.hovered = item;
      this.hoveredIsFraming = isFraming;
      this.hoveredCard = card;
      this.hoveredRecipe = null;
      this._lastInteraction = 'hover';
      if (prevCard && prevCard !== card) this._syncCardMediaByEl(prevCard);
      this._syncCardMedia(entry);
      this._updateCraft();
    });
    card.addEventListener('mouseleave', () => {
      if (this.hoveredCard === card) {
        this.hovered = null;
        this.hoveredCard = null;
        this._syncCardMedia(entry);
        this._updateCraft();
      }
    });
    card.addEventListener('focus', () => {
      const prevCard = this.focusedCard;
      this.focused = item;
      this.focusedIsFraming = isFraming;
      this.focusedCard = card;
      this.focusedRecipe = null;
      this._lastInteraction = 'focus';
      if (prevCard && prevCard !== card) this._syncCardMediaByEl(prevCard);
      this._syncCardMedia(entry);
      this._updateCraft();
    });
    card.addEventListener('blur', () => {
      if (this.focusedCard === card) {
        this.focused = null;
        this.focusedCard = null;
        this._syncCardMedia(entry);
        this._updateCraft();
      }
    });
    card.addEventListener('click', () => {
      if (this.readOnly) return;
      if (isFraming) this._stageFraming(item.id, {toggle: true});
      else if (!this._stageMovement(item, {toggle: true})) return;
      this._syncSelectionUI();
    });
    card.addEventListener('dblclick', () => {
      if (this.readOnly) return;
      if (isFraming) {
        this._stageFraming(item.id, {toggle: false});
        this._syncSelectionUI();
        this._commit();
      } else {
        if (!this._stageMovement(item, {toggle: false})) return;
        this._syncSelectionUI();
        this._commit();
      }
    });
    this._syncCardEntry(entry);
    this._syncCardMedia(entry);
    this._cardEntries.push(entry);
    return card;
  }

  _updateCraft() {
    if (!this._craftLabel || !this._craftText) return;
    const renderRecipeCraft = (recipe) => {
      this._craftLabel.textContent = recipe.label;
      this._craftText.textContent = recipe.says;
    };
    const renderItemCraft = (item, isFraming) => {
      if (!isFraming && this.allowCombine && this.activeMoveSlot === 2 && this.stagedMovementId) {
        const compat = canCombineMovements(this.stagedMovementId, item.id);
        if (!compat.ok) {
          this._craftLabel.textContent = `${item.label} (incompatible)`;
          this._craftText.textContent = `${compat.reason}. ${item.says}`;
          return;
        }
      }
      const multiNote = item.cues && recommendCameraSubjects(item.cues, []).recommendedCount >= 2
        ? ' · Recommends 2 subjects' : '';
      this._craftLabel.textContent = item.label;
      this._craftText.textContent = `${item.says} Best for: ${item.use}${multiNote}`;
    };
    const activeSources = this._lastInteraction === 'focus'
      ? [
        this.focusedRecipe && {recipe: this.focusedRecipe},
        this.focused && {item: this.focused, isFraming: this.focusedIsFraming},
        this.hoveredRecipe && {recipe: this.hoveredRecipe},
        this.hovered && {item: this.hovered, isFraming: this.hoveredIsFraming},
      ]
      : [
        this.hoveredRecipe && {recipe: this.hoveredRecipe},
        this.hovered && {item: this.hovered, isFraming: this.hoveredIsFraming},
        this.focusedRecipe && {recipe: this.focusedRecipe},
        this.focused && {item: this.focused, isFraming: this.focusedIsFraming},
      ];
    const active = activeSources.find(Boolean);
    if (active?.recipe) {
      renderRecipeCraft(active.recipe);
      return;
    }
    if (active?.item) {
      renderItemCraft(active.item, active.isFraming);
      return;
    }
    if (this._craftNotice) {
      this._craftLabel.textContent = 'Note';
      this._craftText.textContent = this._craftNotice;
      return;
    }
    if (this.mode === 'movement' && this._hadConflictingSecondary && !this._movementTouched) {
      this._craftLabel.textContent = 'Note';
      this._craftText.textContent = 'Existing 2nd move conflicts with primary; pick a replacement or clear';
      return;
    }
    const recipe = this._activeRecipe();
    if (recipe && this.mode === 'movement') {
      this._craftLabel.textContent = recipe.label;
      this._craftText.textContent = recipe.says;
      return;
    }
    const item = (this.mode === 'framing' ? FRAMING_BY_ID.get(this.stagedFramingId) : MOVEMENT_BY_ID.get(this.stagedMovementId))
      ?? FRAMING_BY_ID.get(this.stagedFramingId)
      ?? MOVEMENT_BY_ID.get(this.stagedMovementId);
    if (!item) {
      this._craftLabel.textContent = 'Tip';
      this._craftText.textContent = this._movementOnly()
        ? 'Click a card to stage a camera movement, combine a 2nd orthogonal axis or recipe, or double-click to apply.'
        : 'Click a card to stage it, pair up to 2 orthogonal movements, or double-click to apply.';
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
    if (this._focusManager?.isActive()) {
      this._focusManager.update({container: dialog});
    }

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
    const closeBtn = el('button', 'h3c-dialog-close h3cam-close');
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
    this._modeTablist = null;
    this._a11yPrefix ??= `h3cam-${++nextCameraPickerId}`;
    let modesEl = null;
    const modeEntries = [];
    const selectMode = (id, {viaKeyboard = false} = {}) => {
      if (this.mode === id) return;
      this._focusModeTab = viaKeyboard ? id : null;
      this.mode = id;
      this.render();
    };

    if (this.modes.length > 1) {
      modesEl = el('div', 'h3cam-modes');
      for (const [id, label, count, iconName, staged] of [
        ['framing', 'Framing', CAMERA_CATALOG.framing.length, 'camera', Boolean(this.stagedFramingId)],
        ['movement', 'Movement & Shots', CAMERA_CATALOG.movements.length, 'motion', Boolean(this.stagedMovementId)],
      ]) {
        if (!this.modes.includes(id)) continue;
        const tab = el('button', 'h3cam-mode-btn');
        tab.type = 'button';
        tab.append(icon(iconName), el('span', null, `${label} (${count})`));
        if (staged) tab.append(el('span', 'h3cam-dot'));
        tab.addEventListener('click', () => selectMode(id));
        this._modeTabs.set(id, tab);
        modeEntries.push({key: id, tab});
        modesEl.append(tab);
      }
      modeRow.append(modesEl);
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

    const modeControls = el('div', 'h3cam-mode-controls');
    modeControls.append(searchWrap);
    this._motionBtn = null;
    if (this.mode === 'movement') {
      const motionBtn = el('button', 'h3cam-motion-btn');
      motionBtn.type = 'button';
      motionBtn.addEventListener('click', () => {
        this.previewsPaused = !this.previewsPaused;
        this._syncMotionToggle();
        this._syncAllCardMedia();
      });
      this._motionBtn = motionBtn;
      this._syncMotionToggle();
      modeControls.append(motionBtn);
    }
    modeRow.append(modeControls);
    this._catsEl = el('div', 'h3cam-cats');
    this._slotsEl = el('div', 'h3cam-slots');
    this._slotsEl.setAttribute('aria-label', 'Active move slots');
    toolbar.append(modeRow, this._catsEl, this._slotsEl);

    // Body
    this._bodyEl = el('div', 'h3cam-body');
    if (modesEl && modeEntries.length) {
      this._modeTablist = bindTablist({
        container: modesEl,
        tabs: modeEntries,
        panel: this._bodyEl,
        activeKey: this.mode,
        prefix: this._a11yPrefix,
        label: 'Camera picker mode',
        onSelect: (id, {viaKeyboard}) => selectMode(id, {viaKeyboard}),
      });
    }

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
    this._renderSlotsBar();
    this._renderGridAndCats();
    this._updateCraft();
    this._renderFooter();
    if (this._focusModeTab) {
      const focusKey = this._focusModeTab;
      this._focusModeTab = null;
      this._modeTablist?.focus(focusKey);
    }
  }

  _renderRecipesStrip(recipes, q) {
    const wrap = el('div');
    wrap.append(el('h3', 'h3cam-sec-title', q ? `Matching Combos (${recipes.length})` : `Combos & Weird Recipes (${recipes.length})`));
    const box = el('div', 'h3cam-recipes');
    const activeRecipeId = this._activeRecipe()?.id ?? null;
    const groups = [
      ['classic', 'Classic:'],
      ['weird', 'Weird:'],
    ];
    for (const [groupKey, groupLabel] of groups) {
      const items = recipes.filter((r) => r.group === groupKey);
      if (!items.length) continue;
      const row = el('div', 'h3cam-recipe-row');
      row.append(el('span', 'h3cam-recipe-group', groupLabel));
      for (const recipe of items) {
        const btn = el('button', 'h3cam-recipe', recipe.label);
        btn.type = 'button';
        btn.dataset.recipeId = recipe.id;
        btn.title = recipe.says;
        btn.disabled = this.readOnly;
        btn.setAttribute('aria-pressed', String(recipe.id === activeRecipeId));
        btn.addEventListener('mouseenter', () => {
          const prevCard = this.hoveredCard;
          this.hoveredRecipe = recipe;
          this.hovered = null;
          this.hoveredCard = null;
          this._lastInteraction = 'hover';
          if (prevCard) this._syncCardMediaByEl(prevCard);
          this._updateCraft();
        });
        btn.addEventListener('mouseleave', () => {
          if (this.hoveredRecipe === recipe) {
            this.hoveredRecipe = null;
            this._updateCraft();
          }
        });
        btn.addEventListener('focus', () => {
          const prevCard = this.focusedCard;
          this.focusedRecipe = recipe;
          this.focused = null;
          this.focusedCard = null;
          this._lastInteraction = 'focus';
          if (prevCard) this._syncCardMediaByEl(prevCard);
          this._updateCraft();
        });
        btn.addEventListener('blur', () => {
          if (this.focusedRecipe === recipe) {
            this.focusedRecipe = null;
            this._updateCraft();
          }
        });
        btn.addEventListener('click', () => {
          if (this.readOnly) return;
          this._stageRecipe(recipe);
          this._syncSelectionUI();
        });
        this._recipeBtns.push({btn, recipe});
        row.append(btn);
      }
      box.append(row);
    }
    wrap.append(box);
    return wrap;
  }

  _renderGridAndCats() {
    const q = this.query.trim();
    if (this._clearSearchBtn) this._clearSearchBtn.hidden = !q;
    const isFraming = this.mode === 'framing';
    const visible = this._visibleItems();
    const matchedRecipes = isFraming ? [] : this._matchingRecipes(q);
    this._cardEntries = [];
    this._recipeBtns = [];
    this.hovered = null;
    this.hoveredCard = null;
    this.hoveredRecipe = null;
    this.focused = null;
    this.focusedCard = null;
    this.focusedRecipe = null;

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
    const totalMatches = visible.length + (q ? matchedRecipes.length : 0);
    if (q) this._catsEl.append(el('span', 'h3cam-match', `${totalMatches} match${totalMatches === 1 ? '' : 'es'}`));

    // Card sections (+ Combos & Weird Recipes strip)
    if (!visible.length && !matchedRecipes.length) {
      this._bodyEl.replaceChildren(el('div', 'h3cam-empty', `No camera presets match “${q}”. Clear search or switch tabs.`));
      return;
    }
    const bodyNodes = [];
    if (matchedRecipes.length) {
      bodyNodes.push(this._renderRecipesStrip(matchedRecipes, q));
    }
    const sections = [];
    if (!q && activeCat === 'all') {
      const quickIds = isFraming
        ? CAMERA_CATALOG.quickFramingIds
        : (this.quickMovementIds?.length ? this.quickMovementIds : CAMERA_CATALOG.quickMovementIds);
      const lookup = isFraming ? FRAMING_BY_ID : MOVEMENT_BY_ID;
      sections.push({title: 'Quick Picks', items: quickIds.map((id) => lookup.get(id)).filter(Boolean)});
      sections.push({title: isFraming ? `All Framing Presets (${CAMERA_CATALOG.framing.length})` : `All Movement & Creative Shots (${CAMERA_CATALOG.movements.length})`, items: visible});
    } else if (visible.length) {
      sections.push({title: q ? `Search results for “${q}”` : tabs.find((t) => t.id === activeCat)?.label ?? 'Presets', items: visible});
    }
    for (const sec of sections) {
      const wrap = el('div');
      wrap.append(el('h3', 'h3cam-sec-title', sec.title));
      const grid = el('div', 'h3cam-grid');
      grid.append(...sec.items.map((item) => this._cardNode(item, isFraming)));
      wrap.append(grid);
      bodyNodes.push(wrap);
    }
    this._bodyEl.replaceChildren(...bodyNodes);
  }

  _renderFooter() {
    const nodes = [];
    const move = this.stagedMovementId ? MOVEMENT_BY_ID.get(this.stagedMovementId) : null;
    const variant = variantOf(move, this.stagedVariantId);
    const secMove = this.allowCombine && move && move.id !== 'move-static' && this.stagedSecondaryMovementId
      ? MOVEMENT_BY_ID.get(this.stagedSecondaryMovementId) : null;
    const secVariant = variantOf(secMove, this.stagedSecondaryVariantId);

    if (move && move.variants.length > 1) {
      const vRow = el('div', 'h3cam-vrow');
      vRow.append(el('span', 'h3cam-vlabel', secMove ? 'Move 1 variant:' : 'Direction / variant:'));
      for (const opt of move.variants) {
        const chip = el('button', 'h3cam-vchip', opt.label);
        chip.type = 'button';
        chip.dataset.slot = '1';
        chip.setAttribute('aria-pressed', String(variant?.id === opt.id));
        chip.disabled = this.readOnly;
        chip.addEventListener('click', () => {
          this._movementTouched = true;
          this.stagedVariantId = opt.id;
          this._syncSelectionUI();
        });
        vRow.append(chip);
      }
      nodes.push(vRow);
    }

    if (secMove && secMove.variants.length > 1) {
      const vRow2 = el('div', 'h3cam-vrow');
      vRow2.append(el('span', 'h3cam-vlabel', 'Move 2 variant:'));
      for (const opt of secMove.variants) {
        const chip = el('button', 'h3cam-vchip', opt.label);
        chip.type = 'button';
        chip.dataset.slot = '2';
        chip.setAttribute('aria-pressed', String(secVariant?.id === opt.id));
        chip.disabled = this.readOnly;
        chip.addEventListener('click', () => {
          this._movementTouched = true;
          this.stagedSecondaryVariantId = opt.id;
          this._syncSelectionUI();
        });
        vRow2.append(chip);
      }
      nodes.push(vRow2);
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
          this._movementTouched = true;
          this.stagedSpeed = this.stagedSpeed === opt ? null : opt;
          this._syncSelectionUI();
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
          this._movementTouched = true;
          this.stagedAmplitude = this.stagedAmplitude === opt ? null : opt;
          this._syncSelectionUI();
        });
        tuneRow.append(chip);
      }
      nodes.push(tuneRow);
    }

    const activeRigPos = this._activeRigPosition();
    if (this._hasRigConflict() && activeRigPos) {
      const overlap = el('label', 'h3cam-overlap h3c-checkbox-target');
      const chk = el('input');
      chk.type = 'checkbox';
      chk.checked = this.includeRigPosition;
      chk.disabled = this.readOnly;
      chk.setAttribute('aria-label', 'Also update Camera position for rig');
      chk.addEventListener('change', () => {
        this._movementTouched = true;
        this.includeRigPosition = chk.checked;
        this.rigTouched = true;
        this._renderFooter();
      });
      overlap.append(
        chk,
        el('strong', null, 'Also update Camera position for rig'),
        el('span', 'h3cam-overlap-hint', `(${activeRigPos})`),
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
          const emptyHint = k.startsWith('camera_secondary_')
            ? '(clears stale 2nd move)'
            : k === 'camera_direction'
              ? '(clears stale direction)'
              : `(clears stale ${(CUE_LABELS[k] ?? k).toLowerCase()})`;
          line.append(
            el('span', 'h3cam-cue-k', `${CUE_LABELS[k] ?? k}:`),
            el('span', 'h3cam-cue-v', patch[k] === '' ? emptyHint : patch[k]),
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
      const rm = el('button', 'h3c-target-24', '×');
      rm.type = 'button';
      rm.setAttribute('aria-label', 'Unstage framing');
      rm.addEventListener('click', () => { this.stagedFramingId = null; this._syncSelectionUI(); });
      pill.append(el('span', null, `Framing: ${framing.label}`), rm);
      staged.append(pill);
    }
    const extras = [this.stagedSpeed, this.stagedAmplitude].filter(Boolean).join(' · ');
    if (move && variant) {
      const pill = el('span', 'h3cam-pill');
      const rm = el('button', 'h3c-target-24', '×');
      rm.type = 'button';
      rm.setAttribute('aria-label', 'Unstage movement');
      rm.addEventListener('click', () => {
        this._removeMove1();
        this._syncSelectionUI();
      });
      const label = secMove && secVariant
        ? `1: ${variant.label}`
        : `Move: ${variant.label}${extras ? ` · ${extras}` : ''}`;
      pill.append(el('span', null, label), rm);
      staged.append(pill);
    }
    if (secMove && secVariant) {
      const pill2 = el('span', 'h3cam-pill');
      const rm2 = el('button', 'h3c-target-24', '×');
      rm2.type = 'button';
      rm2.setAttribute('aria-label', 'Unstage 2nd movement');
      rm2.addEventListener('click', () => {
        this.stagedSecondaryMovementId = null;
        this.stagedSecondaryVariantId = null;
        this._movementTouched = true;
        this._syncSelectionUI();
      });
      pill2.append(el('span', null, `2: ${secVariant.label}${extras ? ` · ${extras}` : ''}`), rm2);
      staged.append(pill2);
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
