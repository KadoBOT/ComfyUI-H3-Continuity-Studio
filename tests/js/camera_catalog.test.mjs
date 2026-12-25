import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import CATALOG from '../../web/h3c_camera_catalog.mjs';
import {canCombineMovements} from '../../web/h3c_prompt_spec.mjs';
import {SHOT_FIELDS} from '../../web/h3c_prompt_fields.mjs';

const WEB = fileURLToPath(new URL('../../web', import.meta.url));
const VALID_AXES = new Set([
  'lock', 'z_depth', 'x_lateral', 'y_vertical',
  'yaw', 'pitch', 'roll', 'zoom', 'feel', 'rig_attached',
]);
const EXPECTED_MOVEMENT_TABS = ['linear', 'vertical-aerial', 'arcs-paths', 'head-rotation', 'optical-rigs'];
const LEGACY_MOVEMENTS = [
  'Zoom In', 'Zoom Out', 'Push In', 'Pull Out', 'Pan Left', 'Pan Right', 'Truck Left', 'Truck Right',
  'Tilt Up', 'Tilt Down', 'Pedestal Up', 'Pedestal Down', 'Arc Shot', 'Tracking Shot', 'Static Shot',
  'Shake Slightly', 'Shake Strongly', 'POV', 'Roll Clockwise', 'Roll Counterclockwise',
  'Orbit', 'Swoop', 'Whip-pan', 'Dive', 'Barrel roll', 'Handheld',
];

test('camera catalog has 55 valid framing presets and 30 axis-tagged movement archetypes with assets on disk', () => {
  assert.equal(CATALOG.version, 1);
  assert.equal(CATALOG.framing.length, 55);
  assert.equal(CATALOG.movements.length, 30);
  const framingIds = new Set(CATALOG.framing.map((p) => p.id));
  assert.equal(framingIds.size, 55);
  const framingTabIds = new Set(CATALOG.framingTabs.map((t) => t.id));
  for (const p of CATALOG.framing) {
    assert.ok(framingTabIds.has(p.tab), p.id);
    assert.ok(p.cues.shot_size && p.cues.composition && p.cues.camera_position, p.id);
    assert.ok(fs.existsSync(path.join(WEB, 'assets', 'camera-framing', p.asset)), `Missing ${p.asset}`);
  }
  assert.deepEqual(CATALOG.movementTabs.map((t) => t.id), EXPECTED_MOVEMENT_TABS);
  const moveIds = new Set(CATALOG.movements.map((m) => m.id));
  assert.equal(moveIds.size, 30);
  const moveTabIds = new Set(CATALOG.movementTabs.map((t) => t.id));
  const moveAssetsDir = path.join(WEB, 'assets', 'camera-moves');
  const dirEntries = fs.readdirSync(moveAssetsDir);
  assert.equal(dirEntries.some((f) => f.endsWith('.mp4') || f.endsWith('.md') || f.endsWith('.txt')), false);
  for (const m of CATALOG.movements) {
    assert.ok(moveTabIds.has(m.tab), m.id);
    assert.ok(Array.isArray(m.axes) && m.axes.length >= 1, `${m.id} missing axes`);
    for (const axis of m.axes) {
      assert.ok(VALID_AXES.has(axis), `${m.id} invalid axis ${axis}`);
    }
    assert.ok(m.variants.length >= 1, m.id);
    assert.ok(m.variants.some((v) => v.id === m.defaultVariant), `${m.id} defaultVariant`);
    assert.ok(fs.existsSync(path.join(moveAssetsDir, m.asset)), `Missing ${m.asset}`);
    for (const v of m.variants) {
      assert.ok(v.cues.camera_movement, `${m.id}:${v.id}`);
      assert.equal(typeof v.cues.camera_direction, 'string', `${m.id}:${v.id}`);
    }
  }
});

test('all 12 comboRecipes reference valid movement variants and pass canCombineMovements', () => {
  assert.ok(Array.isArray(CATALOG.comboRecipes));
  assert.equal(CATALOG.comboRecipes.length, 12);
  const moveById = new Map(CATALOG.movements.map((m) => [m.id, m]));
  const recipeIds = new Set();
  for (const r of CATALOG.comboRecipes) {
    assert.ok(!recipeIds.has(r.id), `duplicate recipe ${r.id}`);
    recipeIds.add(r.id);
    assert.ok(['classic', 'weird'].includes(r.group), r.id);
    assert.ok(r.label && r.says, r.id);
    const m1 = moveById.get(r.primary.movementId);
    const m2 = moveById.get(r.secondary.movementId);
    assert.ok(m1, `${r.id} primary move`);
    assert.ok(m2, `${r.id} secondary move`);
    assert.ok(m1.variants.some((v) => v.id === r.primary.variantId), `${r.id} primary variant`);
    assert.ok(m2.variants.some((v) => v.id === r.secondary.variantId), `${r.id} secondary variant`);
    const compat = canCombineMovements(m1.id, m2.id);
    assert.equal(compat.ok, true, `${r.id} should be compatible, got: ${compat.reason}`);
  }
});

test('SHOT_FIELDS camera suggestions match catalog and preserve all legacy + new movements', () => {
  const byKey = new Map(SHOT_FIELDS.map((f) => [f.key, f.suggestions]));
  assert.deepEqual(byKey.get('composition'), CATALOG.compositionSuggestions);
  for (const legacy of ['Wide shot', 'Medium shot', 'Close-up', 'Extreme close-up']) {
    assert.ok(byKey.get('composition').includes(legacy), legacy);
  }
  assert.equal(byKey.get('shot_size').length, 10);
  assert.equal(byKey.get('camera_movement').length, 53);
  for (const legacy of LEGACY_MOVEMENTS) {
    assert.ok(byKey.get('camera_movement').includes(legacy), `Missing legacy movement: ${legacy}`);
  }
  for (const added of ['Snap Zoom', 'Reverse Orbit', 'Wide Selfie Handheld', 'Ground Skim Forward', 'Push Past', 'Lateral Reveal Left', 'S-Curve Glide', 'Bullet Time', 'Counter-Motion']) {
    assert.ok(byKey.get('camera_movement').includes(added), `Missing added movement: ${added}`);
  }
});
