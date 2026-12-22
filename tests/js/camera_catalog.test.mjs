import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import CATALOG from '../../web/h3c_camera_catalog.mjs';
import {SHOT_FIELDS} from '../../web/h3c_prompt_fields.mjs';

const WEB = fileURLToPath(new URL('../../web', import.meta.url));
const LEGACY_MOVEMENTS = [
  'Zoom In', 'Zoom Out', 'Push In', 'Pull Out', 'Pan Left', 'Pan Right', 'Truck Left', 'Truck Right',
  'Tilt Up', 'Tilt Down', 'Pedestal Up', 'Pedestal Down', 'Arc Shot', 'Tracking Shot', 'Static Shot',
  'Shake Slightly', 'Shake Strongly', 'POV', 'Roll Clockwise', 'Roll Counterclockwise',
  'Orbit', 'Swoop', 'Whip-pan', 'Dive', 'Barrel roll', 'Handheld',
];

test('camera catalog has 55 valid framing presets and 24 movement archetypes with assets on disk', () => {
  assert.equal(CATALOG.version, 1);
  assert.equal(CATALOG.framing.length, 55);
  assert.equal(CATALOG.movements.length, 24);
  const framingIds = new Set(CATALOG.framing.map((p) => p.id));
  assert.equal(framingIds.size, 55);
  const framingTabIds = new Set(CATALOG.framingTabs.map((t) => t.id));
  for (const p of CATALOG.framing) {
    assert.ok(framingTabIds.has(p.tab), p.id);
    assert.ok(p.cues.shot_size && p.cues.composition && p.cues.camera_position, p.id);
    assert.ok(fs.existsSync(path.join(WEB, 'assets', 'camera-framing', p.asset)), `Missing ${p.asset}`);
  }
  const moveIds = new Set(CATALOG.movements.map((m) => m.id));
  assert.equal(moveIds.size, 24);
  const moveTabIds = new Set(CATALOG.movementTabs.map((t) => t.id));
  for (const m of CATALOG.movements) {
    assert.ok(moveTabIds.has(m.tab), m.id);
    assert.ok(m.variants.length >= 1, m.id);
    assert.ok(m.variants.some((v) => v.id === m.defaultVariant), `${m.id} defaultVariant`);
    assert.ok(fs.existsSync(path.join(WEB, 'assets', 'camera-moves', m.asset)), `Missing ${m.asset}`);
    for (const v of m.variants) {
      assert.ok(v.cues.camera_movement, `${m.id}:${v.id}`);
      assert.equal(typeof v.cues.camera_direction, 'string', `${m.id}:${v.id}`);
    }
  }
});

test('SHOT_FIELDS camera suggestions match catalog and preserve all legacy movements and compositions', () => {
  const byKey = new Map(SHOT_FIELDS.map((f) => [f.key, f.suggestions]));
  assert.deepEqual(byKey.get('composition'), CATALOG.compositionSuggestions);
  for (const legacy of ['Wide shot', 'Medium shot', 'Close-up', 'Extreme close-up']) {
    assert.ok(byKey.get('composition').includes(legacy), legacy);
  }
  assert.equal(byKey.get('shot_size').length, 10);
  for (const legacy of LEGACY_MOVEMENTS) {
    assert.ok(byKey.get('camera_movement').includes(legacy), `Missing legacy movement: ${legacy}`);
  }
});
