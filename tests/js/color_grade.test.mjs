import assert from 'node:assert/strict';
import test from 'node:test';

import {
  DEFAULT_COLOR_GRADE,
  normalizeColorGrade,
  isColorGradeActive,
  normalizeLookLut,
  isLookLutActive,
  parseCubeLut,
  buildCssFilterFallback,
  validateLutName,
  WebGL2ColorGradeRenderer,
  CubeLutCache,
  ColorGradeController,
  LUT_RETRY_COOLDOWN_MS,
} from '../../web/h3c_color_grade.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';

function makeIdentityCube3D(size = 2) {
  const lines = ['TITLE "Identity"', `LUT_3D_SIZE ${size}`];
  const denom = Math.max(1, size - 1);
  for (let b = 0; b < size; b += 1) {
    for (let g = 0; g < size; g += 1) {
      for (let r = 0; r < size; r += 1) {
        lines.push(`${(r / denom).toFixed(4)} ${(g / denom).toFixed(4)} ${(b / denom).toFixed(4)}`);
      }
    }
  }
  return lines.join('\n');
}

test('normalizeColorGrade clamps ranges and validates lut_name', () => {
  assert.equal(normalizeColorGrade(null), null);
  assert.equal(isColorGradeActive(DEFAULT_COLOR_GRADE), false);

  const clamped = normalizeColorGrade({
    exposure: 12,
    contrast: -2,
    saturation: 9,
    temperature: -5,
    tint: 5,
    lift: [-4, 0.2, 4],
    gamma: [0.01, 1.0, 9],
    gain: [-1, 1.5, 9],
    lut_name: '../bad.cube',
    lut_intensity: 2,
  });
  assert.equal(clamped.exposure, 4);
  assert.equal(clamped.contrast, 0);
  assert.equal(clamped.saturation, 3);
  assert.equal(clamped.temperature, -1);
  assert.equal(clamped.tint, 1);
  assert.deepEqual(clamped.lift, [-1, 0.2, 1]);
  assert.deepEqual(clamped.gamma, [0.1, 1, 4]);
  assert.deepEqual(clamped.gain, [0, 1.5, 4]);
  assert.equal(clamped.lut_name, null);
  assert.equal(clamped.lut_intensity, 1);
  assert.equal(isColorGradeActive(clamped), true);
});

test('parseCubeLut parses 3D and 1D LUTs and rejects invalid inputs', () => {
  const cube3d = parseCubeLut(makeIdentityCube3D(2));
  assert.equal(cube3d.kind, '3D');
  assert.equal(cube3d.size, 2);
  assert.equal(cube3d.title, 'Identity');
  assert.equal(cube3d.dataFloat.length, 2 * 2 * 2 * 3);

  const cube1d = parseCubeLut('LUT_1D_SIZE 2\n0 0 0\n1 1 1\n');
  assert.equal(cube1d.kind, '1D');
  assert.equal(cube1d.size, 2);

  assert.throws(() => parseCubeLut('LUT_3D_SIZE 66\n'), /LUT_3D_SIZE/);
  assert.throws(() => parseCubeLut('LUT_3D_SIZE 2\n0 0 0\n'), /requires 8 entries/);
});

test('buildCssFilterFallback returns empty string for neutral/disabled and filter string for active grades', () => {
  assert.equal(buildCssFilterFallback(null), '');
  assert.equal(buildCssFilterFallback({ exposure: 1.0, enabled: false }), '');
  const filter = buildCssFilterFallback({ exposure: 0.5, contrast: 1.2, saturation: 1.3, temperature: 0.4 });
  assert.match(filter, /brightness\(/);
  assert.match(filter, /contrast\(/);
  assert.match(filter, /saturate\(/);
});

test('timeline model round-trips color_grade and look_lut cleanly', () => {
  const state = model.parseState(JSON.stringify({
    prompt: 'Shared',
    boxes: [
      { id: 'c1', frames: 39, prompt: 'First' },
      { id: 'c2', frames: 34, prompt: 'Second' },
    ],
  }));
  model.setClipColorGrade(state, 0, {
    exposure: 0.75,
    saturation: 1.25,
    lut_name: 'film.cube',
    lut_intensity: 0.8,
  });
  model.setSequenceLookLut(state, { lut_name: 'show.cube', lut_intensity: 0.5, enabled: true });

  const serialized = JSON.parse(model.serialize(state));
  assert.equal(serialized.boxes[0].color_grade.exposure, 0.75);
  assert.equal(serialized.boxes[0].color_grade.lut_name, 'film.cube');
  assert.equal(serialized.boxes[1].color_grade, undefined);
  assert.equal(serialized.look_lut.lut_name, 'show.cube');

  const reparsed = model.parseState(JSON.stringify(serialized));
  assert.equal(model.clipColorGrade(reparsed, 0).exposure, 0.75);
  assert.equal(model.clipColorGrade(reparsed, 0).lut_name, 'film.cube');
  assert.equal(isLookLutActive(normalizeLookLut(reparsed.look_lut)), true);

  model.resetClipColorGrade(reparsed, 0);
  assert.equal(isColorGradeActive(model.clipColorGrade(reparsed, 0)), false);
});

test('validateLutName rejects colons and control characters', () => {
  assert.equal(validateLutName('C:evil.cube'), null);
  assert.equal(validateLutName('foo.cube:stream'), null);
  assert.equal(validateLutName('foo\n.cube'), null);
  assert.equal(validateLutName('foo\r.cube'), null);
  assert.equal(validateLutName('foo\t.cube'), null);
  assert.equal(validateLutName('valid_look-01.cube'), 'valid_look-01.cube');
});

test('WebGL2ColorGradeRenderer handles webglcontextlost and webglcontextrestored cleanly', () => {
  const listeners = new Map();
  let contextLost = false;
  const fakeGl = {
    VERTEX_SHADER: 1,
    FRAGMENT_SHADER: 2,
    COMPILE_STATUS: 3,
    LINK_STATUS: 4,
    TEXTURE_2D: 5,
    TEXTURE_3D: 6,
    TEXTURE_WRAP_S: 7,
    TEXTURE_WRAP_T: 8,
    TEXTURE_WRAP_R: 9,
    TEXTURE_MIN_FILTER: 10,
    TEXTURE_MAG_FILTER: 11,
    CLAMP_TO_EDGE: 12,
    LINEAR: 13,
    RGBA8: 14,
    RGBA: 15,
    UNSIGNED_BYTE: 16,
    isContextLost: () => contextLost,
    createShader: () => ({}),
    shaderSource: () => {},
    compileShader: () => {},
    getShaderParameter: () => true,
    deleteShader: () => {},
    createProgram: () => ({}),
    attachShader: () => {},
    linkProgram: () => {},
    getProgramParameter: () => true,
    deleteProgram: () => {},
    getUniformLocation: () => ({}),
    createTexture: () => ({}),
    bindTexture: () => {},
    texParameteri: () => {},
    texImage3D: () => {},
    deleteTexture: () => {},
  };
  const fakeCanvas = {
    width: 0,
    height: 0,
    getContext: () => fakeGl,
    addEventListener: (type, fn) => listeners.set(type, fn),
    removeEventListener: (type) => listeners.delete(type),
  };

  let lostCount = 0;
  let restoredCount = 0;
  const renderer = new WebGL2ColorGradeRenderer(fakeCanvas, {
    onContextLost: () => { lostCount += 1; },
    onContextRestored: () => { restoredCount += 1; },
  });
  assert.equal(renderer.webgl2Available, true);

  let prevented = false;
  contextLost = true;
  listeners.get('webglcontextlost')({ preventDefault() { prevented = true; } });
  assert.equal(prevented, true);
  assert.equal(renderer.webgl2Available, false);
  assert.equal(lostCount, 1);
  assert.equal(renderer.renderFrame({ videoWidth: 64, videoHeight: 64, readyState: 4 }), false);

  contextLost = false;
  listeners.get('webglcontextrestored')({});
  assert.equal(renderer.webgl2Available, true);
  assert.equal(restoredCount, 1);

  renderer.destroy();
  assert.equal(listeners.size, 0);
});

test('CubeLutCache reports HTTP, parse, and network errors, respects 5s retry cooldown, and retries immediately on invalidate()', async () => {
  let nowMs = 10000;
  let mode = 'http404';
  let fetchCount = 0;
  const events = [];

  const cache = new CubeLutCache({
    now: () => nowMs,
    retryCooldownMs: LUT_RETRY_COOLDOWN_MS,
    fetchImpl: async (url) => {
      fetchCount += 1;
      if (mode === 'http404') return { ok: false, status: 404, async text() { return ''; } };
      if (mode === 'parse') return { ok: true, status: 200, async text() { return 'LUT_3D_SIZE 99\n0 0 0\n'; } };
      if (mode === 'network') throw new Error('ECONNREFUSED');
      if (mode === 'ok') return { ok: true, status: 200, async text() { return makeIdentityCube3D(2); } };
      throw new Error(`unexpected ${url}`);
    },
  });
  cache.subscribe((ev) => events.push(ev));

  // HTTP 404 error
  await cache.ensureLoaded('missing.cube');
  assert.equal(fetchCount, 1);
  assert.equal(cache.getError('missing.cube')?.code, 'http');
  assert.match(cache.getError('missing.cube')?.message ?? '', /missing\.cube/);
  assert.match(cache.getError('missing.cube')?.message ?? '', /404/);

  // Within 5s cooldown: does not refetch
  nowMs += 2000;
  assert.equal(cache.ensureLoaded('missing.cube'), null);
  assert.equal(fetchCount, 1);

  // Manual invalidate() clears cooldown and allows immediate retry
  mode = 'parse';
  cache.invalidate();
  await cache.ensureLoaded('missing.cube');
  assert.equal(fetchCount, 2);
  assert.equal(cache.getError('missing.cube')?.code, 'parse');
  assert.match(cache.getError('missing.cube')?.message ?? '', /LUT_3D_SIZE/);

  // After 5s cooldown expires: retries automatically and handles network error
  nowMs += LUT_RETRY_COOLDOWN_MS + 1;
  mode = 'network';
  await cache.ensureLoaded('missing.cube');
  assert.equal(fetchCount, 3);
  assert.equal(cache.getError('missing.cube')?.code, 'network');
  assert.match(cache.getError('missing.cube')?.message ?? '', /ECONNREFUSED/);

  // Recovery after invalidate() + valid LUT
  mode = 'ok';
  cache.invalidate();
  const parsed = await cache.ensureLoaded('missing.cube');
  assert.equal(fetchCount, 4);
  assert.equal(parsed?.kind, '3D');
  assert.equal(cache.get('missing.cube')?.size, 2);
  assert.equal(cache.getError('missing.cube'), null);
  assert.ok(events.some((ev) => ev.type === 'lut-loaded' && ev.lutName === 'missing.cube'));
});

test('ColorGradeController tracks fallback status and clears warnings when bypassed or neutral', () => {
  const statuses = [];
  const controller = new ColorGradeController({
    onStatusChange: (status) => statuses.push(status),
  });
  const canvas = { hidden: true, width: 0, height: 0, getContext: () => null };
  controller.mountPane('a', canvas);
  const video = { style: { filter: '' }, videoWidth: 320, videoHeight: 180, readyState: 4 };

  const resActive = controller.renderPane('a', video, {
    grade: { exposure: 1.0, enabled: true },
    lookLut: null,
  });
  controller.updateStatus([resActive]);
  assert.equal(resActive.fallbackActive, true);
  assert.equal(controller.status.fallbackActive, true);
  assert.match(controller.status.message, /3D LUTs are inactive/i);
  assert.match(video.style.filter, /brightness\(/);

  controller.setBypass(true);
  const resBypass = controller.renderPane('a', video, {
    grade: { exposure: 1.0, enabled: true },
    lookLut: null,
  });
  controller.updateStatus([resBypass]);
  assert.equal(resBypass.fallbackActive, false);
  assert.equal(controller.status.fallbackActive, false);
  assert.equal(controller.status.message, '');
  assert.equal(video.style.filter, '');
  assert.equal(statuses.length, 2);

  controller.destroy();
});
