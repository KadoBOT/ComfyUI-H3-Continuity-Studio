// Pure JS Bidirectional Generative Extend planner and timeline mutator.
// Mirrors h3_continuity/generative_extend.py (L168-L417, L604-L775) and h3_continuity/timing.py
// with zero ComfyUI dependencies so Node unit tests and unattached H3C_Timeline sessions work offline.
import * as model from './h3c_timeline_model.mjs?v=7b0681b2664b';
import * as tracks from './h3c_tracks.mjs?v=f03e4eec6bae';

export const FPS = model.FPS;
export const AUDIO_TICKS_PER_SECOND = model.AUDIO_TICKS_PER_SECOND;
export const GRID_STEP = model.GRID;
export const GRID_BASE = model.GRID_BASE;
export const MAX_FRAMES = model.MAX_FRAMES;
export const LONG_MAX_FRAMES = 991;
export const MAX_SEED = 0xFFFFFFFFFFFFFFFFn;
export const DEFAULT_CONTEXT_FRAMES = 39;
export const DEFAULT_HALO_TICKS = 40;
export const MAX_HALO_TICKS = 128;
export const MAX_AUDIO_FEATHER = 16;

export const DIRECTIONS = Object.freeze(['head', 'tail']);
export const SNAP_MODES = Object.freeze(['grid', 'exact']);
export const AUDIO_CONTINUATION_MODES = Object.freeze(['freeze', 'guide']);
export const EXTEND_PRESETS = Object.freeze([17, 34, 51, 68]);

function isInt(value) {
  return typeof value === 'number' && Number.isInteger(value);
}

function isFiniteNumber(value) {
  return typeof value === 'number' && Number.isFinite(value);
}

// Exact Python round-half-to-even for integer numerator / denominator (positive).
function roundHalfToEven(num, den) {
  const q = Math.floor(num / den);
  const r = num - q * den;
  const twice = r * 2;
  if (twice < den) return q;
  if (twice > den) return q + 1;
  return (q % 2 === 0) ? q : q + 1;
}

export function tokensForFrames(frames) {
  if (!isInt(frames) || frames < GRID_BASE || (frames - GRID_BASE) % GRID_STEP !== 0) {
    throw new Error(`${frames} frames is not on the H3 17k+5 frame grid.`);
  }
  return Math.trunc((frames - GRID_BASE) / GRID_STEP) * 5 + 2;
}

export function ticksForFrames(frames) {
  if (!isInt(frames) || frames < 0) {
    throw new Error(`frames (${frames}) must be a nonnegative integer.`);
  }
  return roundHalfToEven(frames * AUDIO_TICKS_PER_SECOND, FPS);
}

export function snapBoxFrames(frames, fresh) {
  const offset = fresh ? GRID_BASE : 0;
  return GRID_STEP * Math.max(1, Math.round((frames - offset) / GRID_STEP)) + offset;
}

export function ceilingGridFrames(frames, fresh) {
  const offset = fresh ? GRID_BASE : 0;
  return GRID_STEP * Math.max(1, Math.ceil((frames - offset) / GRID_STEP)) + offset;
}

export function validateAnchorContextFrames(contextFrames) {
  if (!isInt(contextFrames) || contextFrames < GRID_BASE || (contextFrames - GRID_BASE) % GRID_STEP !== 0) {
    throw new Error(
      `context_frames (${contextFrames}) must be an integer on the H3 17k+5 grid (>= 5, e.g. 22 or 39).`,
    );
  }
  return contextFrames;
}

function resolveAnchorContext(requestedContext, availableLatentFrames, generatedNewFrames, maxFrames) {
  validateAnchorContextFrames(requestedContext);
  if (availableLatentFrames < GRID_BASE) {
    throw new Error(`Source clip latent frames (${availableLatentFrames}) must be at least ${GRID_BASE}.`);
  }
  const maxAvailGrid = GRID_BASE + GRID_STEP * Math.floor((availableLatentFrames - GRID_BASE) / GRID_STEP);
  let anchor = Math.min(requestedContext, maxAvailGrid);
  while (anchor + generatedNewFrames > maxFrames && anchor >= GRID_BASE + GRID_STEP) {
    anchor -= GRID_STEP;
  }
  if (anchor + generatedNewFrames > maxFrames) {
    throw new Error(
      `Generative extend run (${anchor + generatedNewFrames} frames) exceeds max_frames (${maxFrames}).`,
    );
  }
  return anchor;
}

export function toBoxSpec(plan, { seed = null } = {}) {
  if (!plan?.needs_generation) return null;
  const spec = {
    direction: plan.direction,
    mode: plan.mode,
    snap_mode: plan.snap_mode,
    requested_delta_frames: plan.requested_delta_frames,
    effective_added_frames: plan.effective_added_frames,
    revealed_handle_frames: plan.revealed_handle_frames,
    generated_new_frames: plan.generated_new_frames,
    generated_new_tokens: plan.generated_new_tokens,
    anchor_context_frames: plan.anchor_context_frames,
    anchor_tokens: plan.anchor_tokens,
    run_total_frames: plan.run_total_frames,
    run_total_tokens: plan.run_total_tokens,
    run_audio_ticks: plan.run_audio_ticks,
    previous_rendered_frames: plan.previous_rendered_frames,
    head_frame_shift: plan.head_frame_shift,
    carry_audio: plan.carry_audio,
    audio_continuation: plan.audio_continuation,
    audio_feather: plan.audio_feather,
    halo_ticks: plan.halo_ticks,
  };
  if (plan.prompt) spec.prompt = plan.prompt;
  if (seed !== null && seed !== undefined) spec.seed = seed;
  return spec;
}

export function planGenerativeExtend({
  renderedFrames,
  direction,
  deltaFrames,
  trimIn = 0,
  trimOut = null,
  fresh = true,
  contextFrames = DEFAULT_CONTEXT_FRAMES,
  timelineContextFrames = null,
  snapMode = 'grid',
  maxFrames = MAX_FRAMES,
  carryAudio = true,
  audioContinuation = 'freeze',
  audioFeather = 0,
  haloTicks = DEFAULT_HALO_TICKS,
  imported = false,
  hasFreeze = false,
  rawBoxFrames = null,
  prompt = '',
}) {
  if (!isInt(renderedFrames) || renderedFrames < 1) {
    throw new Error('rendered_frames must be a positive integer.');
  }
  if (!DIRECTIONS.includes(direction)) {
    throw new Error(`direction must be 'head' or 'tail', got ${JSON.stringify(direction)}.`);
  }
  if (!isInt(deltaFrames) || deltaFrames < 1) {
    throw new Error('delta_frames must be a positive integer (>= 1).');
  }
  if (!isInt(trimIn) || trimIn < 0 || trimIn >= renderedFrames) {
    throw new Error(`trim_in (${trimIn}) must be an integer in [0, ${renderedFrames}).`);
  }
  if (trimOut !== null && trimOut !== undefined && (!isInt(trimOut) || !(trimIn < trimOut && trimOut <= renderedFrames))) {
    throw new Error(`trim_out (${trimOut}) must be an integer in (${trimIn}, ${renderedFrames}].`);
  }
  if (typeof fresh !== 'boolean') {
    throw new Error('fresh must be a boolean.');
  }
  if (!SNAP_MODES.includes(snapMode)) {
    throw new Error(`snap_mode must be 'grid' or 'exact', got ${JSON.stringify(snapMode)}.`);
  }
  if (!isInt(maxFrames) || maxFrames < 22) {
    throw new Error(`max_frames (${maxFrames}) must be an integer >= 22.`);
  }
  validateAnchorContextFrames(contextFrames);
  const tlCtx = (timelineContextFrames === null || timelineContextFrames === undefined)
    ? contextFrames
    : validateAnchorContextFrames(timelineContextFrames);
  if (typeof carryAudio !== 'boolean') {
    throw new Error('carry_audio must be a boolean.');
  }
  if (!AUDIO_CONTINUATION_MODES.includes(audioContinuation)) {
    throw new Error(`audio_continuation must be 'freeze' or 'guide', got ${JSON.stringify(audioContinuation)}.`);
  }
  if (!isInt(audioFeather) || audioFeather < 0 || audioFeather > MAX_AUDIO_FEATHER) {
    throw new Error(`audio_feather must be an integer from 0 to ${MAX_AUDIO_FEATHER}.`);
  }
  if (!isInt(haloTicks) || haloTicks < 0 || haloTicks > MAX_HALO_TICKS) {
    throw new Error(`halo_ticks must be an integer from 0 to ${MAX_HALO_TICKS}.`);
  }
  if (typeof prompt !== 'string') {
    throw new Error('prompt must be a string.');
  }

  const normalizedTrimOut = (trimOut === undefined) ? null : trimOut;
  const effTrimOut = normalizedTrimOut === null ? renderedFrames : normalizedTrimOut;
  const visibleBefore = effTrimOut - trimIn;
  const preservedBoxFrames = (rawBoxFrames === null || rawBoxFrames === undefined)
    ? renderedFrames
    : Math.trunc(rawBoxFrames);

  if (direction === 'tail') {
    const availTail = Math.max(0, renderedFrames - effTrimOut);
    const revealed = Math.min(deltaFrames, availTail);
    const rem = deltaFrames - revealed;
    if (rem === 0) {
      const uncoveredEnd = effTrimOut + revealed;
      const newTrimOut = uncoveredEnd >= renderedFrames ? null : uncoveredEnd;
      return {
        direction: 'tail',
        mode: 'handle_reveal',
        snap_mode: snapMode,
        requested_delta_frames: deltaFrames,
        effective_added_frames: revealed,
        revealed_handle_frames: revealed,
        generative_requested_frames: 0,
        generated_new_frames: 0,
        generated_new_tokens: 0,
        needs_generation: false,
        anchor_context_frames: 0,
        anchor_tokens: 0,
        run_total_frames: 0,
        run_total_tokens: 0,
        run_audio_ticks: 0,
        previous_rendered_frames: renderedFrames,
        new_box_frames: preservedBoxFrames,
        new_trim_in: trimIn,
        new_trim_out: newTrimOut,
        visible_frames_before: visibleBefore,
        visible_frames_after: visibleBefore + revealed,
        head_frame_shift: 0,
        carry_audio: carryAudio,
        audio_continuation: audioContinuation,
        audio_feather: audioFeather,
        halo_ticks: haloTicks,
        prompt,
      };
    }

    if (imported || hasFreeze) {
      throw new Error(
        'Cannot generatively extend an imported or freeze-frame clip beyond its rendered media handle.',
      );
    }

    const targetRaw = renderedFrames + rem;
    const baseGrid = ceilingGridFrames(renderedFrames, fresh);
    const gridTarget = Math.max(ceilingGridFrames(targetRaw, fresh), baseGrid + GRID_STEP);
    const maxBoxFrames = fresh ? maxFrames : (maxFrames - tlCtx);
    if (gridTarget > maxBoxFrames) {
      throw new Error(
        `Tail-extended clip length (${gridTarget} frames) exceeds H3 clip limit (${maxBoxFrames} frames).`,
      );
    }

    const generatedNewFrames = gridTarget - baseGrid;
    const generatedNewTokens = Math.trunc(generatedNewFrames / GRID_STEP) * 5;
    const availLatentFrames = fresh ? baseGrid : (tlCtx + baseGrid);
    const anchorCtx = resolveAnchorContext(contextFrames, availLatentFrames, generatedNewFrames, maxFrames);
    const anchorToks = tokensForFrames(anchorCtx);
    const runTotal = anchorCtx + generatedNewFrames;
    const runToks = tokensForFrames(runTotal);
    const runTicks = ticksForFrames(runTotal);

    const newTrimOut = (snapMode === 'exact' && targetRaw < gridTarget) ? targetRaw : null;
    const effEndAfter = newTrimOut === null ? gridTarget : newTrimOut;
    const visibleAfter = effEndAfter - trimIn;
    return {
      direction: 'tail',
      mode: 'tail_continuation',
      snap_mode: snapMode,
      requested_delta_frames: deltaFrames,
      effective_added_frames: visibleAfter - visibleBefore,
      revealed_handle_frames: revealed,
      generative_requested_frames: rem,
      generated_new_frames: generatedNewFrames,
      generated_new_tokens: generatedNewTokens,
      needs_generation: true,
      anchor_context_frames: anchorCtx,
      anchor_tokens: anchorToks,
      run_total_frames: runTotal,
      run_total_tokens: runToks,
      run_audio_ticks: runTicks,
      previous_rendered_frames: renderedFrames,
      new_box_frames: gridTarget,
      new_trim_in: trimIn,
      new_trim_out: newTrimOut,
      visible_frames_before: visibleBefore,
      visible_frames_after: visibleAfter,
      head_frame_shift: 0,
      carry_audio: carryAudio,
      audio_continuation: audioContinuation,
      audio_feather: audioFeather,
      halo_ticks: haloTicks,
      prompt,
    };
  }

  // direction === 'head'
  const availHead = Math.max(0, trimIn);
  const revealed = Math.min(deltaFrames, availHead);
  const rem = deltaFrames - revealed;
  if (rem === 0) {
    const newTrimIn = trimIn - revealed;
    return {
      direction: 'head',
      mode: 'handle_reveal',
      snap_mode: snapMode,
      requested_delta_frames: deltaFrames,
      effective_added_frames: revealed,
      revealed_handle_frames: revealed,
      generative_requested_frames: 0,
      generated_new_frames: 0,
      generated_new_tokens: 0,
      needs_generation: false,
      anchor_context_frames: 0,
      anchor_tokens: 0,
      run_total_frames: 0,
      run_total_tokens: 0,
      run_audio_ticks: 0,
      previous_rendered_frames: renderedFrames,
      new_box_frames: preservedBoxFrames,
      new_trim_in: newTrimIn,
      new_trim_out: normalizedTrimOut,
      visible_frames_before: visibleBefore,
      visible_frames_after: visibleBefore + revealed,
      head_frame_shift: 0,
      carry_audio: carryAudio,
      audio_continuation: audioContinuation,
      audio_feather: audioFeather,
      halo_ticks: haloTicks,
      prompt,
    };
  }

  if (imported || hasFreeze) {
    throw new Error(
      'Cannot generatively pre-extend an imported or freeze-frame clip before frame 0.',
    );
  }
  if (!fresh) {
    throw new Error(
      'Generative head pre-extend before frame 0 requires a fresh clip (first clip or cut); reveal within trim_in or extend the preceding clip tail instead.',
    );
  }

  const generatedNewFrames = GRID_STEP * Math.max(1, Math.ceil(rem / GRID_STEP));
  const generatedNewTokens = Math.trunc(generatedNewFrames / GRID_STEP) * 5;
  const baseGrid = ceilingGridFrames(renderedFrames, true);
  const newBoxFrames = generatedNewFrames + baseGrid;
  if (newBoxFrames > maxFrames) {
    throw new Error(
      `Head-extended clip length (${newBoxFrames} frames) exceeds H3 clip limit (${maxFrames} frames).`,
    );
  }

  const anchorCtx = resolveAnchorContext(contextFrames, baseGrid, generatedNewFrames, maxFrames);
  const anchorToks = tokensForFrames(anchorCtx);
  const runTotal = anchorCtx + generatedNewFrames;
  const runToks = tokensForFrames(runTotal);
  const runTicks = ticksForFrames(runTotal);

  const shift = generatedNewFrames;
  const shiftedEnd = effTrimOut + shift;
  const newTrimOut = shiftedEnd >= newBoxFrames ? null : shiftedEnd;
  const newTrimIn = snapMode === 'exact' ? (generatedNewFrames - rem) : 0;
  const effEndAfter = newTrimOut === null ? newBoxFrames : newTrimOut;
  const visibleAfter = effEndAfter - newTrimIn;

  return {
    direction: 'head',
    mode: 'head_precursor',
    snap_mode: snapMode,
    requested_delta_frames: deltaFrames,
    effective_added_frames: visibleAfter - visibleBefore,
    revealed_handle_frames: revealed,
    generative_requested_frames: rem,
    generated_new_frames: generatedNewFrames,
    generated_new_tokens: generatedNewTokens,
    needs_generation: true,
    anchor_context_frames: anchorCtx,
    anchor_tokens: anchorToks,
    run_total_frames: runTotal,
    run_total_tokens: runToks,
    run_audio_ticks: runTicks,
    previous_rendered_frames: renderedFrames,
    new_box_frames: newBoxFrames,
    new_trim_in: newTrimIn,
    new_trim_out: newTrimOut,
    visible_frames_before: visibleBefore,
    visible_frames_after: visibleAfter,
    head_frame_shift: shift,
    carry_audio: carryAudio,
    audio_continuation: audioContinuation,
    audio_feather: audioFeather,
    halo_ticks: haloTicks,
    prompt,
  };
}

function resolveTimelineContext(rawContext) {
  if (isInt(rawContext) && rawContext >= GRID_BASE && (rawContext - GRID_BASE) % GRID_STEP === 0) {
    return rawContext;
  }
  return DEFAULT_CONTEXT_FRAMES;
}

function rawBoxFrames(box) {
  if (box.frames !== null && box.frames !== undefined) {
    if (!isFiniteNumber(box.frames)) throw new Error('Clip frames must be a finite number.');
    const val = Math.round(box.frames);
    if (val < 1) throw new Error(`Clip ${box.id ?? ''} must have at least 1 frame.`);
    return val;
  }
  if (box.seconds !== null && box.seconds !== undefined) {
    if (!isFiniteNumber(box.seconds)) throw new Error('Clip seconds must be a finite number.');
    const val = Math.round(box.seconds * FPS);
    if (val < 1) throw new Error(`Clip ${box.id ?? ''} must have at least 1 frame.`);
    return val;
  }
  throw new Error(`Clip ${box.id ?? ''} requires frames or seconds.`);
}

function boxPlayedAndVisible(state, idx, trackIndex = null) {
  const box = state?.boxes?.[idx];
  const fresh = model.isFresh(state, idx, trackIndex);
  const hasFreeze = Boolean(box?.freeze && typeof box.freeze === 'object');
  const imported = box?.imported === true;
  let rendered;
  if (hasFreeze && isInt(box.freeze.frames) && box.freeze.frames > 0) {
    rendered = box.freeze.frames;
  } else {
    const rawF = rawBoxFrames(box);
    rendered = (box.exact === true || imported) ? rawF : snapBoxFrames(rawF, fresh);
  }
  const trimIn = isInt(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
  const rawTrimOut = isInt(box.trim_out) ? Math.min(rendered, box.trim_out) : null;
  const effTrimOut = rawTrimOut === null ? rendered : rawTrimOut;
  const trimmed = Math.max(0, effTrimOut - trimIn);
  const visible = (hasFreeze || trimmed <= 0) ? trimmed : model.retimedFrames(trimmed, model.clipSpeed(box));
  return { rendered, trimIn, rawTrimOut, visible, fresh, hasFreeze, imported };
}

export function canGenerativeExtend(state, idx, direction, { contextFrames = DEFAULT_CONTEXT_FRAMES, trackIndex = null } = {}) {
  const box = state?.boxes?.[idx];
  if (!box) {
    return {
      allowed: false,
      canRevealHandle: false,
      canGenerate: false,
      handleFrames: 0,
      maxGenerativeFrames: 0,
      maxDeltaFrames: 0,
      maxBoxFrames: MAX_FRAMES,
      renderedFrames: 0,
      fresh: true,
      imported: false,
      hasFreeze: false,
      reason: 'Clip not found.',
    };
  }
  const fresh = model.isFresh(state, idx, trackIndex);
  const imported = box.imported === true;
  const hasFreeze = Boolean(box.freeze && typeof box.freeze === 'object');
  let rendered = model.renderedFrames(state, idx, trackIndex);
  if (rendered === 0 && !hasFreeze && box.frames == null && box.seconds != null) {
    try {
      rendered = boxPlayedAndVisible(state, idx, trackIndex).rendered;
    } catch {
      rendered = 0;
    }
  }
  const trimIn = isInt(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
  const rawTrimOut = isInt(box.trim_out) ? Math.min(rendered, box.trim_out) : null;
  const effTrimOut = rawTrimOut === null ? rendered : rawTrimOut;
  const tlCtx = resolveTimelineContext(contextFrames);
  const maxFrames = model.maxFrames(state);
  const maxBoxFrames = fresh ? maxFrames : (maxFrames - tlCtx);

  if (direction === 'head') {
    const handleFrames = Math.max(0, trimIn);
    const canRevealHandle = handleFrames > 0;
    if (imported || hasFreeze) {
      return {
        allowed: canRevealHandle,
        canRevealHandle,
        canGenerate: false,
        handleFrames,
        maxGenerativeFrames: 0,
        maxDeltaFrames: handleFrames,
        maxBoxFrames,
        renderedFrames: rendered,
        fresh,
        imported,
        hasFreeze,
        reason: canRevealHandle
          ? `Reveal up to ${handleFrames}f of trimmed head handle. Imported and freeze-frame clips cannot extend past source media.`
          : 'Imported and freeze-frame clips cannot extend past source media.',
      };
    }
    if (!fresh) {
      return {
        allowed: canRevealHandle,
        canRevealHandle,
        canGenerate: false,
        handleFrames,
        maxGenerativeFrames: 0,
        maxDeltaFrames: handleFrames,
        maxBoxFrames,
        renderedFrames: rendered,
        fresh,
        imported,
        hasFreeze,
        reason: canRevealHandle
          ? `Reveal up to ${handleFrames}f of trimmed head handle. Generative head pre-extend is disabled on continuing clips — extend the preceding clip tail instead.`
          : 'Continuing clips cannot pre-extend before frame 0 — extend the preceding clip tail instead.',
      };
    }
    const baseGrid = ceilingGridFrames(rendered, true);
    const maxGenerativeFrames = Math.max(0, Math.floor((maxFrames - baseGrid) / GRID_STEP) * GRID_STEP);
    const canGenerate = maxGenerativeFrames >= GRID_STEP;
    const allowed = canRevealHandle || canGenerate;
    return {
      allowed,
      canRevealHandle,
      canGenerate,
      handleFrames,
      maxGenerativeFrames,
      maxDeltaFrames: handleFrames + maxGenerativeFrames,
      maxBoxFrames: maxFrames,
      renderedFrames: rendered,
      fresh,
      imported,
      hasFreeze,
      reason: allowed
        ? ''
        : `Clip is already at the H3 maximum length (${maxFrames} frames).`,
    };
  }

  // direction === 'tail'
  const handleFrames = Math.max(0, rendered - effTrimOut);
  const canRevealHandle = handleFrames > 0;
  if (imported || hasFreeze) {
    return {
      allowed: canRevealHandle,
      canRevealHandle,
      canGenerate: false,
      handleFrames,
      maxGenerativeFrames: 0,
      maxDeltaFrames: handleFrames,
      maxBoxFrames,
      renderedFrames: rendered,
      fresh,
      imported,
      hasFreeze,
      reason: canRevealHandle
        ? `Reveal up to ${handleFrames}f of trimmed tail handle. Imported and freeze-frame clips cannot extend past source media.`
        : 'Imported and freeze-frame clips cannot extend past source media.',
    };
  }
  const baseGrid = ceilingGridFrames(rendered, fresh);
  const maxGenerativeFrames = Math.max(0, Math.floor((maxBoxFrames - baseGrid) / GRID_STEP) * GRID_STEP);
  const canGenerate = maxGenerativeFrames >= GRID_STEP;
  const allowed = canRevealHandle || canGenerate;
  return {
    allowed,
    canRevealHandle,
    canGenerate,
    handleFrames,
    maxGenerativeFrames,
    maxDeltaFrames: handleFrames + maxGenerativeFrames,
    maxBoxFrames,
    renderedFrames: rendered,
    fresh,
    imported,
    hasFreeze,
    reason: allowed
      ? ''
      : `Clip is already at the H3 maximum length (${maxBoxFrames} frames).`,
  };
}

// Pure-JS synchronous SHA-256 (FIPS 180-4) for specFingerprint parity with Python hashlib.sha256.
const SHA256_K = new Uint32Array([
  0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
  0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
  0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
  0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
  0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
  0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
  0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
  0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
]);

function sha256AsciiHex(asciiStr) {
  const len = asciiStr.length;
  const bitLenHi = Math.floor((len * 8) / 0x100000000);
  const bitLenLo = (len * 8) >>> 0;
  const paddedLen = Math.ceil((len + 9) / 64) * 64;
  const bytes = new Uint8Array(paddedLen);
  for (let i = 0; i < len; i += 1) bytes[i] = asciiStr.charCodeAt(i) & 0xff;
  bytes[len] = 0x80;
  const view = new DataView(bytes.buffer);
  view.setUint32(paddedLen - 8, bitLenHi, false);
  view.setUint32(paddedLen - 4, bitLenLo, false);

  let h0 = 0x6a09e667;
  let h1 = 0xbb67ae85;
  let h2 = 0x3c6ef372;
  let h3 = 0xa54ff53a;
  let h4 = 0x510e527f;
  let h5 = 0x9b05688c;
  let h6 = 0x1f83d9ab;
  let h7 = 0x5be0cd19;
  const w = new Uint32Array(64);

  for (let offset = 0; offset < paddedLen; offset += 64) {
    for (let i = 0; i < 16; i += 1) w[i] = view.getUint32(offset + i * 4, false);
    for (let i = 16; i < 64; i += 1) {
      const w15 = w[i - 15];
      const w2 = w[i - 2];
      const s0 = ((w15 >>> 7) | (w15 << 25)) ^ ((w15 >>> 18) | (w15 << 14)) ^ (w15 >>> 3);
      const s1 = ((w2 >>> 17) | (w2 << 15)) ^ ((w2 >>> 19) | (w2 << 13)) ^ (w2 >>> 10);
      w[i] = (w[i - 16] + s0 + w[i - 7] + s1) >>> 0;
    }

    let a = h0;
    let b = h1;
    let c = h2;
    let d = h3;
    let e = h4;
    let f = h5;
    let g = h6;
    let h = h7;

    for (let i = 0; i < 64; i += 1) {
      const S1 = ((e >>> 6) | (e << 26)) ^ ((e >>> 11) | (e << 21)) ^ ((e >>> 25) | (e << 7));
      const ch = (e & f) ^ (~e & g);
      const temp1 = (h + S1 + ch + SHA256_K[i] + w[i]) >>> 0;
      const S0 = ((a >>> 2) | (a << 30)) ^ ((a >>> 13) | (a << 19)) ^ ((a >>> 22) | (a << 10));
      const maj = (a & b) ^ (a & c) ^ (b & c);
      const temp2 = (S0 + maj) >>> 0;

      h = g;
      g = f;
      f = e;
      e = (d + temp1) >>> 0;
      d = c;
      c = b;
      b = a;
      a = (temp1 + temp2) >>> 0;
    }

    h0 = (h0 + a) >>> 0;
    h1 = (h1 + b) >>> 0;
    h2 = (h2 + c) >>> 0;
    h3 = (h3 + d) >>> 0;
    h4 = (h4 + e) >>> 0;
    h5 = (h5 + f) >>> 0;
    h6 = (h6 + g) >>> 0;
    h7 = (h7 + h) >>> 0;
  }

  return [h0, h1, h2, h3, h4, h5, h6, h7]
    .map((v) => v.toString(16).padStart(8, '0'))
    .join('');
}

// Match Python json.dumps(..., ensure_ascii=True, separators=(",", ":")) escaping for non-ASCII code units.
function escapeJsonAscii(jsonStr) {
  let out = '';
  for (let i = 0; i < jsonStr.length; i += 1) {
    const code = jsonStr.charCodeAt(i);
    if (code >= 0x80) {
      out += `\\u${code.toString(16).padStart(4, '0')}`;
    } else {
      out += jsonStr[i];
    }
  }
  return out;
}

export function specFingerprint(spec) {
  if (!spec || typeof spec !== 'object' || Array.isArray(spec)) return null;
  const direction = spec.direction;
  const genNew = spec.generated_new_frames;
  if (!DIRECTIONS.includes(direction) || !isInt(genNew) || genNew < 1) return null;
  // Keys in exact sorted ASCII order to match Python json.dumps(canonical, sort_keys=True, separators=(",", ":")).
  const canonical = {
    anchor_context_frames: spec.anchor_context_frames ? Math.trunc(Number(spec.anchor_context_frames)) : DEFAULT_CONTEXT_FRAMES,
    audio_continuation: spec.audio_continuation ? String(spec.audio_continuation) : 'freeze',
    audio_feather: spec.audio_feather ? Math.trunc(Number(spec.audio_feather)) : 0,
    carry_audio: spec.carry_audio === undefined ? true : Boolean(spec.carry_audio),
    direction,
    generated_new_frames: Math.trunc(genNew),
    head_frame_shift: spec.head_frame_shift ? Math.trunc(Number(spec.head_frame_shift)) : 0,
    mode: spec.mode || (direction === 'head' ? 'head_precursor' : 'tail_continuation'),
    previous_rendered_frames: spec.previous_rendered_frames ? Math.trunc(Number(spec.previous_rendered_frames)) : 0,
    prompt: spec.prompt ? String(spec.prompt) : '',
    seed: spec.seed === undefined ? null : spec.seed,
  };
  const raw = escapeJsonAscii(JSON.stringify(canonical));
  return sha256AsciiHex(raw).slice(0, 16);
}

function shiftNonFirstPreviews(previews, shift) {
  for (const preview of previews ?? []) {
    if (!preview || typeof preview !== 'object' || !isInt(preview.frame)) continue;
    const target = (preview.target && typeof preview.target === 'object') ? preview.target : null;
    const isFirst = (target !== null && target.kind === 'first') || (target === null && preview.shot === 1);
    if (!isFirst) preview.frame += shift;
  }
}

function shiftHeadCoordinates(state, box, shift) {
  if (!isInt(shift) || shift <= 0 || !box || typeof box !== 'object') return;
  for (const patch of box.patches ?? []) {
    if (!patch || typeof patch !== 'object') continue;
    if (isInt(patch.in_frame)) patch.in_frame += shift;
    if (isInt(patch.out_frame)) patch.out_frame += shift;
    if (isInt(patch.snapped_start)) patch.snapped_start += shift;
    if (isInt(patch.snapped_end)) patch.snapped_end += shift;
    if (isInt(patch.guide_frame)) patch.guide_frame += shift;
    if (Array.isArray(patch.keyframe_guides)) {
      for (const guide of patch.keyframe_guides) {
        if (guide && typeof guide === 'object' && isInt(guide.frame)) {
          guide.frame += shift;
        }
      }
    }
    if (patch.spatial_mask && typeof patch.spatial_mask === 'object' && Array.isArray(patch.spatial_mask.keyframes)) {
      for (const kf of patch.spatial_mask.keyframes) {
        if (kf && typeof kf === 'object' && isInt(kf.frame)) {
          kf.frame += shift;
        }
      }
    }
    if (Array.isArray(patch.visual_boxes)) {
      for (const vbox of patch.visual_boxes) {
        if (vbox && typeof vbox === 'object' && Array.isArray(vbox.keyframes)) {
          for (const kf of vbox.keyframes) {
            if (kf && typeof kf === 'object' && isInt(kf.frame)) {
              kf.frame += shift;
            }
          }
        }
      }
    }
  }
  if (box.switch && typeof box.switch === 'object' && Array.isArray(box.switch.cuts)) {
    for (const cut of box.switch.cuts) {
      if (cut && typeof cut === 'object' && isInt(cut.at)) {
        cut.at += shift;
      }
    }
  }
  for (const change of box.plate_changes ?? []) {
    if (change && typeof change === 'object' && isInt(change.frame)) {
      change.frame += shift;
    }
  }
  shiftNonFirstPreviews(box.previews, shift);
  for (const layer of box.layers ?? []) {
    if (layer && typeof layer === 'object') {
      shiftNonFirstPreviews(layer.previews, shift);
    }
  }
  const boxId = box.id;
  if (typeof boxId === 'string' && boxId && state && typeof state === 'object') {
    for (const other of state.boxes ?? []) {
      if (!other || typeof other !== 'object') continue;
      for (const mem of other.memories ?? []) {
        if (mem && typeof mem === 'object' && mem.box === boxId && isInt(mem.frame)) {
          mem.frame += shift;
        }
      }
      for (const layer of other.layers ?? []) {
        if (!layer || typeof layer !== 'object') continue;
        for (const mem of layer.memories ?? []) {
          if (mem && typeof mem === 'object' && mem.box === boxId && isInt(mem.frame)) {
            mem.frame += shift;
          }
        }
      }
    }
    if (state.bible && typeof state.bible === 'object') {
      for (const entity of state.bible.entities ?? []) {
        if (!entity || typeof entity !== 'object') continue;
        for (const pin of entity.pins ?? []) {
          if (pin && typeof pin === 'object' && pin.box === boxId && isInt(pin.frame)) {
            pin.frame += shift;
          }
        }
      }
    }
  }
}

export function coalescePendingExtend(existing, {
  boxId,
  rendered,
  trimIn,
  rawTrimOut,
  fresh,
  direction,
  deltaFrames,
  snapMode,
  effCtx,
  tlCtx,
  maxFrames,
  effCarryAudio,
  effAudioCont,
  effAudioFeather,
  haloTicks,
  extendPrompt = '',
  seed = null,
}) {
  const existingDir = existing?.direction;
  if (direction !== existingDir) {
    throw new Error(
      `Cannot generatively extend clip ${JSON.stringify(boxId)} on ${JSON.stringify(direction)} while a pending ${JSON.stringify(existingDir)} generative_extend is unrendered; render the pending ${existingDir} extend first.`,
    );
  }
  const existingPrompt = existing?.prompt ? String(existing.prompt) : '';
  const nextPrompt = extendPrompt ? String(extendPrompt) : '';
  if (existingPrompt && nextPrompt && nextPrompt !== existingPrompt) {
    throw new Error(
      `Conflicting extend_prompt for pending ${JSON.stringify(direction)} extend on clip ${JSON.stringify(boxId)}; render the pending extend first or omit the conflicting prompt override.`,
    );
  }
  const mergedPrompt = nextPrompt || existingPrompt;

  const existingSeed = existing?.seed === undefined ? null : existing.seed;
  const nextSeed = seed === undefined ? null : seed;
  if (existingSeed !== null && nextSeed !== null && nextSeed !== existingSeed) {
    throw new Error(
      `Conflicting seed (${nextSeed} != ${existingSeed}) for pending ${JSON.stringify(direction)} extend on clip ${JSON.stringify(boxId)}; render the pending extend first or omit the conflicting seed override.`,
    );
  }
  const mergedSeed = nextSeed === null ? existingSeed : nextSeed;

  const prevRendered = existing?.previous_rendered_frames;
  if (!isInt(prevRendered) || prevRendered < 1) {
    throw new Error(
      `Pending generative_extend on clip ${JSON.stringify(boxId)} is missing valid previous_rendered_frames; render or clear the pending extend first.`,
    );
  }
  const prevHeadShift = existing?.head_frame_shift ? Math.trunc(Number(existing.head_frame_shift)) : 0;
  const effTrimOut = rawTrimOut === null || rawTrimOut === undefined ? rendered : rawTrimOut;
  const trimmedBefore = Math.max(0, effTrimOut - trimIn);
  validateAnchorContextFrames(effCtx);
  validateAnchorContextFrames(tlCtx);

  if (direction === 'tail') {
    const availTail = Math.max(0, rendered - effTrimOut);
    const revealed = Math.min(deltaFrames, availTail);
    const rem = deltaFrames - revealed;
    const targetRaw = rendered + rem;
    const curGrid = ceilingGridFrames(rendered, fresh);
    const gridTarget = Math.max(ceilingGridFrames(targetRaw, fresh), curGrid + GRID_STEP);
    const maxBoxFrames = fresh ? maxFrames : (maxFrames - tlCtx);
    if (gridTarget > maxBoxFrames) {
      throw new Error(
        `Tail-extended clip length (${gridTarget} frames) exceeds H3 clip limit (${maxBoxFrames} frames).`,
      );
    }
    const anchorBaseGrid = ceilingGridFrames(prevRendered, fresh);
    const generatedNewFrames = gridTarget - anchorBaseGrid;
    if (generatedNewFrames < GRID_STEP || generatedNewFrames % GRID_STEP !== 0) {
      throw new Error(
        `Pending tail extend on clip ${JSON.stringify(boxId)} cannot coalesce from previous_rendered_frames=${prevRendered} to ${gridTarget}; render the pending extend first.`,
      );
    }
    const generatedNewTokens = Math.trunc(generatedNewFrames / GRID_STEP) * 5;
    const availLatentFrames = fresh ? anchorBaseGrid : (tlCtx + anchorBaseGrid);
    const anchorCtx = resolveAnchorContext(effCtx, availLatentFrames, generatedNewFrames, maxFrames);
    const anchorToks = tokensForFrames(anchorCtx);
    const runTotal = anchorCtx + generatedNewFrames;
    const runToks = tokensForFrames(runTotal);
    const runTicks = ticksForFrames(runTotal);
    const newTrimOut = (snapMode === 'exact' && targetRaw < gridTarget) ? targetRaw : null;
    const effEndAfter = newTrimOut === null ? gridTarget : newTrimOut;
    const trimmedAfter = Math.max(0, effEndAfter - trimIn);
    const plan = {
      direction: 'tail',
      mode: 'tail_continuation',
      snap_mode: snapMode,
      requested_delta_frames: deltaFrames,
      effective_added_frames: trimmedAfter - trimmedBefore,
      revealed_handle_frames: revealed,
      generative_requested_frames: rem,
      generated_new_frames: generatedNewFrames,
      generated_new_tokens: generatedNewTokens,
      needs_generation: true,
      anchor_context_frames: anchorCtx,
      anchor_tokens: anchorToks,
      run_total_frames: runTotal,
      run_total_tokens: runToks,
      run_audio_ticks: runTicks,
      previous_rendered_frames: prevRendered,
      new_box_frames: gridTarget,
      new_trim_in: trimIn,
      new_trim_out: newTrimOut,
      visible_frames_before: trimmedBefore,
      visible_frames_after: trimmedAfter,
      head_frame_shift: 0,
      carry_audio: effCarryAudio,
      audio_continuation: effAudioCont,
      audio_feather: effAudioFeather,
      halo_ticks: haloTicks,
      prompt: mergedPrompt,
    };
    return { plan, coordShift: 0, mergedSeed };
  }

  // direction === 'head'
  if (!fresh) {
    throw new Error(
      'Generative head pre-extend before frame 0 requires a fresh clip (first clip or cut); reveal within trim_in or extend the preceding clip tail instead.',
    );
  }
  const availHead = Math.max(0, trimIn);
  const revealed = Math.min(deltaFrames, availHead);
  const rem = deltaFrames - revealed;
  const additionalGen = GRID_STEP * Math.max(1, Math.ceil(rem / GRID_STEP));
  const curGrid = ceilingGridFrames(rendered, true);
  const newBoxFrames = additionalGen + curGrid;
  if (newBoxFrames > maxFrames) {
    throw new Error(
      `Head-extended clip length (${newBoxFrames} frames) exceeds H3 clip limit (${maxFrames} frames).`,
    );
  }
  const anchorBaseGrid = ceilingGridFrames(prevRendered, true);
  const generatedNewFrames = newBoxFrames - anchorBaseGrid;
  if (generatedNewFrames < GRID_STEP || generatedNewFrames % GRID_STEP !== 0) {
    throw new Error(
      `Pending head extend on clip ${JSON.stringify(boxId)} cannot coalesce from previous_rendered_frames=${prevRendered} to ${newBoxFrames}; render the pending extend first.`,
    );
  }
  const generatedNewTokens = Math.trunc(generatedNewFrames / GRID_STEP) * 5;
  const anchorCtx = resolveAnchorContext(effCtx, anchorBaseGrid, generatedNewFrames, maxFrames);
  const anchorToks = tokensForFrames(anchorCtx);
  const runTotal = anchorCtx + generatedNewFrames;
  const runToks = tokensForFrames(runTotal);
  const runTicks = ticksForFrames(runTotal);
  const netHeadShift = additionalGen;
  const totalHeadShift = prevHeadShift + netHeadShift;
  const shiftedEnd = effTrimOut + netHeadShift;
  const newTrimOut = shiftedEnd >= newBoxFrames ? null : shiftedEnd;
  const newTrimIn = snapMode === 'exact' ? (additionalGen - rem) : 0;
  const effEndAfter = newTrimOut === null ? newBoxFrames : newTrimOut;
  const trimmedAfter = Math.max(0, effEndAfter - newTrimIn);
  const plan = {
    direction: 'head',
    mode: 'head_precursor',
    snap_mode: snapMode,
    requested_delta_frames: deltaFrames,
    effective_added_frames: trimmedAfter - trimmedBefore,
    revealed_handle_frames: revealed,
    generative_requested_frames: rem,
    generated_new_frames: generatedNewFrames,
    generated_new_tokens: generatedNewTokens,
    needs_generation: true,
    anchor_context_frames: anchorCtx,
    anchor_tokens: anchorToks,
    run_total_frames: runTotal,
    run_total_tokens: runToks,
    run_audio_ticks: runTicks,
    previous_rendered_frames: prevRendered,
    new_box_frames: newBoxFrames,
    new_trim_in: newTrimIn,
    new_trim_out: newTrimOut,
    visible_frames_before: trimmedBefore,
    visible_frames_after: trimmedAfter,
    head_frame_shift: totalHeadShift,
    carry_audio: effCarryAudio,
    audio_continuation: effAudioCont,
    audio_feather: effAudioFeather,
    halo_ticks: haloTicks,
    prompt: mergedPrompt,
  };
  return { plan, coordShift: netHeadShift, mergedSeed };
}

export function applyExtendClipToTimeline(state, {
  boxId = null,
  boxIndex = null,
  direction,
  deltaFrames,
  snapMode = 'grid',
  contextFrames = null,
  timelineContextFrames = DEFAULT_CONTEXT_FRAMES,
  ripple = true,
  carryAudio = true,
  audioContinuation = null,
  audioFeather = null,
  haloTicks = DEFAULT_HALO_TICKS,
  extendPrompt = '',
  seed = null,
  renderedExtendDone = null,
}) {
  if (!state || typeof state !== 'object') throw new Error('Timeline must be an object.');
  const boxes = Array.isArray(state.boxes) ? state.boxes : [];
  if (!boxes.length) throw new Error('Timeline has no clips to extend.');

  let idx = -1;
  if (boxId !== null && boxId !== undefined) {
    if (typeof boxId !== 'string' || !boxId.trim()) throw new Error('Clip ID must be a non-empty string.');
    idx = boxes.findIndex((b) => b && b.id === boxId);
    if (idx < 0) throw new Error(`Timeline clip ${JSON.stringify(boxId)} not found.`);
  } else if (boxIndex !== null && boxIndex !== undefined) {
    if (!isInt(boxIndex) || boxIndex < 0 || boxIndex >= boxes.length) {
      throw new Error(`Timeline clip index ${boxIndex} out of range.`);
    }
    idx = boxIndex;
  } else {
    throw new Error('extend_clip requires boxId or boxIndex.');
  }

  const box = boxes[idx];
  if (!box || typeof box !== 'object' || typeof box.id !== 'string' || !box.id) {
    throw new Error('Target timeline clip must have a non-empty id.');
  }
  if (typeof ripple !== 'boolean') throw new Error('ripple must be a boolean.');
  if (seed !== null && seed !== undefined && (!isInt(seed) || seed < 0 || BigInt(seed) > MAX_SEED)) {
    throw new Error(`seed must be an integer between 0 and ${MAX_SEED}.`);
  }

  const tlCtx = resolveTimelineContext(timelineContextFrames);
  const effCtx = (contextFrames === null || contextFrames === undefined) ? tlCtx : contextFrames;
  const effCarryAudio = Boolean(carryAudio);
  const effAudioCont = (audioContinuation === null || audioContinuation === undefined)
    ? (state.audio_continuation ?? 'freeze')
    : audioContinuation;
  const effAudioFeather = (audioFeather === null || audioFeather === undefined)
    ? (isInt(state.audio_feather) ? state.audio_feather : 0)
    : audioFeather;
  const maxFrames = model.maxFrames(state);

  const {
    rendered,
    trimIn,
    rawTrimOut,
    visible: visibleBefore,
    fresh,
    hasFreeze,
    imported,
  } = boxPlayedAndVisible(state, idx);
  const rawF = hasFreeze ? rendered : rawBoxFrames(box);

  const trackMode = tracks.enabled(state);
  let clipStartBefore = 0;
  if (trackMode) {
    clipStartBefore = Math.trunc(box.start ?? 0);
  } else {
    for (let i = 0; i < idx; i += 1) {
      clipStartBefore += boxPlayedAndVisible(state, i).visible;
    }
  }
  const clipEndBefore = clipStartBefore + visibleBefore;

  const existingSpec = box.generative_extend;
  const existingFp = specFingerprint(existingSpec);
  const hasPending = existingFp !== null && existingFp !== renderedExtendDone;

  let plan = planGenerativeExtend({
    renderedFrames: rendered,
    direction,
    deltaFrames,
    trimIn,
    trimOut: rawTrimOut,
    fresh,
    contextFrames: effCtx,
    timelineContextFrames: tlCtx,
    snapMode,
    maxFrames,
    carryAudio: effCarryAudio,
    audioContinuation: effAudioCont,
    audioFeather: effAudioFeather,
    haloTicks,
    imported,
    hasFreeze,
    rawBoxFrames: rawF,
    prompt: extendPrompt ?? '',
  });

  let coordShift = plan.head_frame_shift;
  let effectiveSeed = seed;
  let coalescing = false;
  if (plan.needs_generation && hasPending) {
    const coalesced = coalescePendingExtend(existingSpec, {
      boxId: box.id,
      rendered,
      trimIn,
      rawTrimOut,
      fresh,
      direction,
      deltaFrames,
      snapMode,
      effCtx,
      tlCtx,
      maxFrames,
      effCarryAudio,
      effAudioCont,
      effAudioFeather,
      haloTicks,
      extendPrompt: extendPrompt ?? '',
      seed,
    });
    plan = coalesced.plan;
    coordShift = coalesced.coordShift;
    effectiveSeed = coalesced.mergedSeed;
    coalescing = true;
  }

  const visibleAfter = hasFreeze
    ? plan.visible_frames_after
    : model.retimedFrames(plan.visible_frames_after, model.clipSpeed(box));
  const added = visibleAfter - visibleBefore;
  if (trackMode) {
    const trackId = box.track;
    if (direction === 'tail' && !ripple) {
      const nextStarts = [];
      for (let i = 0; i < boxes.length; i += 1) {
        const other = boxes[i];
        if (i === idx || !other || other.track !== trackId) continue;
        const st = Math.trunc(other.start ?? 0);
        if (st >= clipEndBefore) nextStarts.push(st);
      }
      if (nextStarts.length && clipEndBefore + added > Math.min(...nextStarts)) {
        throw new Error(
          `Tail extend of ${box.id} by ${added} frames overlaps clip starting at frame ${Math.min(...nextStarts)} on track ${trackId}; enable ripple or shorten delta_frames.`,
        );
      }
    } else if (direction === 'head' && !ripple) {
      const newStart = clipStartBefore - added;
      if (newStart < 0) {
        throw new Error(
          `Head extend of ${box.id} by ${added} frames without ripple would place start at ${newStart} (< 0); enable ripple.`,
        );
      }
      const prevEnds = [];
      for (let i = 0; i < boxes.length; i += 1) {
        const other = boxes[i];
        if (i === idx || !other || other.track !== trackId) continue;
        const st = Math.trunc(other.start ?? 0);
        if (st < clipStartBefore) {
          prevEnds.push(st + boxPlayedAndVisible(state, i).visible);
        }
      }
      if (prevEnds.length && newStart < Math.max(...prevEnds)) {
        throw new Error(
          `Head extend of ${box.id} by ${added} frames without ripple overlaps preceding clip ending at frame ${Math.max(...prevEnds)} on track ${trackId}; enable ripple.`,
        );
      }
    }
  }

  // Apply non-destructive trim and/or generative extension geometry to the target clip.
  if (plan.needs_generation) {
    box.frames = plan.new_box_frames;
    delete box.seconds;
    delete box.exact;
  }
  if (plan.new_trim_in > 0) box.trim_in = plan.new_trim_in;
  else delete box.trim_in;
  if (plan.new_trim_out !== null) box.trim_out = plan.new_trim_out;
  else delete box.trim_out;

  if (coordShift > 0) {
    shiftHeadCoordinates(state, box, coordShift);
  }

  const spec = toBoxSpec(plan, { seed: effectiveSeed });
  if (spec !== null) {
    if (coalescing && existingSpec && typeof existingSpec === 'object') {
      const prevReq = existingSpec.requested_delta_frames;
      const prevEff = existingSpec.effective_added_frames;
      const prevRev = existingSpec.revealed_handle_frames;
      if (isInt(prevReq) && prevReq > 0) {
        spec.requested_delta_frames = prevReq + deltaFrames;
      }
      if (isInt(prevEff) && prevEff > 0) {
        spec.effective_added_frames = prevEff + plan.effective_added_frames;
      }
      if (isInt(prevRev) && prevRev >= 0) {
        spec.revealed_handle_frames = prevRev + plan.revealed_handle_frames;
      }
    }
    box.generative_extend = spec;
  }

  // Apply track & marker ripple updates.
  if (trackMode) {
    const trackId = box.track;
    if (ripple) {
      for (let i = 0; i < boxes.length; i += 1) {
        const other = boxes[i];
        if (i === idx || !other || other.track !== trackId) continue;
        const st = Math.trunc(other.start ?? 0);
        if (st >= clipEndBefore) other.start = st + added;
      }
    } else if (direction === 'head') {
      box.start = clipStartBefore - added;
    }
  }

  if (ripple) {
    const markerOrigin = direction === 'head' ? clipStartBefore : clipEndBefore;
    for (const marker of state.markers ?? []) {
      if (marker && typeof marker === 'object' && isInt(marker.frame) && marker.frame >= markerOrigin) {
        marker.frame += added;
      }
    }
  }

  if (!Array.isArray(state.requires)) state.requires = [];
  if (!state.requires.includes('clip-edits-1')) state.requires.push('clip-edits-1');
  model.clearNonLastLoop(state);

  return {
    plan: {
      ...plan,
      visible_frames_before: visibleBefore,
      visible_frames_after: visibleAfter,
    },
    spec,
  };
}
