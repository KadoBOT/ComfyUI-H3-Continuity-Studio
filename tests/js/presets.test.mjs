import test from 'node:test';
import assert from 'node:assert/strict';
import * as presets from '../../web/h3c_presets.mjs';
import {SHOT_FIELDS} from '../../web/h3c_prompt_fields.mjs';

const wordCount = (text) => String(text ?? '').trim().split(/\s+/).filter(Boolean).length;

test('curated 10-field catalog and 4 advanced preset sets have plain labels and 3-6 word explanations, excluding free-text fields', () => {
  const coreCatalog = [
    ['CAMERA_FRAMING', 10],
    ['CAMERA_MOVEMENT', 10],
    ['LIGHTING_ATMOSPHERE', 10],
    ['VISUAL_STYLE', 8],
    ['SOUNDSCAPE', 10],
    ['BACKGROUND_MUSIC', 8],
    ['DIALOGUE_DELIVERY', 10],
    ['JOIN_BRIDGE_CUE', 7],
    ['CHARACTER_VOICE', 7],
    ['STORY_FORMATS', 6],
    ['TIMED_TEXT_LOOKS', 4],
  ];
  const advancedSets = [
    ['EFFECT_TYPE', 8],
    ['CAMERA_SPEED', 3],
    ['CAMERA_AMPLITUDE', 3],
    ['RETENTION_SCOPE', 4],
  ];

  for (const [name, expectedCount] of [...coreCatalog, ...advancedSets]) {
    const list = presets[name];
    assert.ok(Array.isArray(list), `${name} must be an exported array`);
    assert.equal(list.length, expectedCount, `${name} expected ${expectedCount} items, got ${list.length}`);
    for (const item of list) {
      assert.equal(typeof item.label, 'string', `${name} item label must be string`);
      assert.ok(item.label.trim().length > 0, `${name} item label must be non-empty`);
      assert.equal(typeof item.hint, 'string', `${name} item hint must be string`);
      const words = wordCount(item.hint);
      assert.ok(words >= 3 && words <= 6, `${name} "${item.label}" hint "${item.hint}" has ${words} words (expected 3-6)`);
      assert.equal(typeof item.value, 'string', `${name} item value must be string`);
      assert.ok(item.value.trim().length > 0, `${name} item value must be non-empty`);
    }
  }

  // Spot-check key spec examples.
  const goldenHour = presets.LIGHTING_ATMOSPHERE.find((item) => item.label === 'Golden hour');
  assert.ok(goldenHour, 'Golden hour preset must exist in LIGHTING_ATMOSPHERE');
  assert.match(goldenHour.hint.toLowerCase(), /sunset/);

  const ots = presets.CAMERA_FRAMING.find((item) => item.label === 'Over the shoulder');
  assert.ok(ots, 'Over the shoulder preset must exist in CAMERA_FRAMING');

  const rain = presets.SOUNDSCAPE.find((item) => item.label === 'Rain on window/street');
  assert.ok(rain, 'Rain on window/street preset must exist in SOUNDSCAPE');

  // Verify FREE_TEXT_ONLY and SHOT_FIELD_PRESETS invariants.
  assert.deepEqual(presets.FREE_TEXT_ONLY, ['beat', 'prompt', 'action', 'dialogue_words', 'entity_description']);
  const shotFieldKeys = new Set(SHOT_FIELDS.map((field) => field.key));
  for (const forbidden of presets.FREE_TEXT_ONLY) {
    assert.equal(forbidden in presets.SHOT_FIELD_PRESETS, false, `${forbidden} must not appear in SHOT_FIELD_PRESETS`);
  }
  const presetEntries = Object.entries(presets.SHOT_FIELD_PRESETS);
  assert.ok(presetEntries.length >= 8, 'SHOT_FIELD_PRESETS must map curated shot fields');
  for (const [key, binding] of presetEntries) {
    assert.ok(shotFieldKeys.has(key), `SHOT_FIELD_PRESETS key "${key}" must exist in SHOT_FIELDS`);
    assert.ok(Array.isArray(binding.options) && binding.options.length > 0, `SHOT_FIELD_PRESETS.${key}.options must be non-empty`);
    assert.equal(typeof binding.multi, 'boolean', `SHOT_FIELD_PRESETS.${key}.multi must be boolean`);
  }
});
