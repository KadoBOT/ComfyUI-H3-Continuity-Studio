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
