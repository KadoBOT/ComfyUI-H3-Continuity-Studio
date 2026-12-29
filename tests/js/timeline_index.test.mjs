import assert from 'node:assert/strict';
import test from 'node:test';
import * as model from '../../web/h3c_timeline_model.mjs?v=84db4b021698';
import {
  buildClipIndexEntries,
  buildMarkerIndexEntries,
  collectTimelineMentions,
  extractClipMentions,
  filterClipEntries,
  filterMarkerEntries,
  hasActiveFilter,
} from '../../web/h3c_timeline_index.mjs';

function makeState() {
  const raw = {
    version: 1,
    prompt: 'Shared cinematic film look',
    bible: {
      entities: [
        { id: 'ent_hero', name: 'Hero', kind: 'character' },
        { id: 'ent_villain', name: 'Villain', kind: 'character' },
        { id: 'ent_alley', name: 'Rainy Alley', kind: 'place' },
        { id: 'ent_rooftop', name: 'Neon Rooftop', kind: 'place' },
      ],
    },
    boxes: [
      {
        id: 'b1',
        frames: 81,
        prompt: 'Wide shot of @hero walking in the rain with @image1',
        cut: false,
        cast: { Hero: 'ent_hero' },
        schedule: { entities: ['ent_hero'], place: 'ent_alley' },
        beat: 'Opening inciting moment',
      },
      {
        id: 'b2',
        frames: 81,
        prompt: 'Close-up of antagonist laughing',
        cut: true,
        join: { kind: 'cut', note: 'Hard cut to antagonist' },
        cast: { Subject1: 'ent_villain' },
        schedule: { entities: ['ent_villain'], place: 'ent_rooftop' },
      },
      {
        id: 'b3',
        frames: 121,
        prompt: 'Tracking shot of @hero sprinting past @image1 and @audio1',
        cut: false,
        join: { kind: 'transition', note: 'Whip pan' },
        cast: { Hero: 'ent_hero' },
      },
      {
        id: 'b4',
        frames: 81,
        prompt: '',
        cut: true,
        new_scene: true,
        imported: true,
        import_name: 'broll_harbor_04.mp4',
      },
    ],
    markers: [
      { id: 'm2', frame: 200, label: 'Director note: tighten cut', color: '#e0605a' },
      { id: 'm1', frame: 48, label: 'Beat drop', color: '#f0b84a' },
      { id: 'm3', frame: 310, label: 'VFX seam check', color: '#6ea5ff' },
    ],
  };
  const parsed = model.parseState(JSON.stringify(raw));
  // Simulate upcoming #444 marker.notes field on marker m2
  parsed.markers[0].notes = 'Trim two frames before whip pan';
  return parsed;
}

test('extractClipMentions and collectTimelineMentions cover model.mentions, custom @mentions, bible.entities cast, and schedule', () => {
  const state = makeState();
  const m1 = extractClipMentions(state, state.boxes[0]);
  assert.ok(m1.includes('@image1'));
  assert.ok(m1.includes('@hero'));
  assert.ok(m1.includes('@rainy_alley'), 'resolves schedule.place from bible.entities');

  const m2 = extractClipMentions(state, state.boxes[1]);
  assert.ok(m2.includes('@villain'), 'resolves cast entity from bible.entities even without @villain in prompt');
  assert.ok(m2.includes('@neon_rooftop'), 'resolves schedule.place from bible.entities');

  const all = collectTimelineMentions(state);
  assert.ok(all.includes('@audio1'));
  assert.ok(all.includes('@hero'));
  assert.ok(all.includes('@image1'));
  assert.ok(all.includes('@villain'));
  assert.ok(all.includes('@rainy_alley'));
  assert.ok(all.includes('@neon_rooftop'));
});

test('buildClipIndexEntries preserves state immutability and computes status, joinKind, warnings, import_name, beat, and visibleFrames', () => {
  const state = makeState();
  const snapshot = JSON.stringify(state);
  const statuses = {
    b1: { status: 'done' },
    b2: { status: 'outdated', seam_warnings: [{ message: 'Seam drift' }] },
    b3: { status: 'next', check: { problems: ['Flicker'] } },
    b4: { status: 'missing' },
  };
  const entries = buildClipIndexEntries(state, {
    statusOf: (box) => statuses[box.id],
    stale: false,
  });

  assert.equal(JSON.stringify(state), snapshot, 'indexing must never mutate state');
  assert.equal(entries.length, 4);
  assert.deepEqual(entries.map((e) => e.id), ['b1', 'b2', 'b3', 'b4']);
  assert.deepEqual(entries.map((e) => e.joinKind), ['continue', 'cut', 'transition', 'new_scene']);
  assert.equal(entries[0].hasWarning, false);
  assert.equal(entries[1].hasWarning, true, 'seam warning sets hasWarning');
  assert.equal(entries[2].hasWarning, true, 'check issue sets hasWarning');
  assert.equal(entries[3].hasWarning, true, 'missing status sets hasWarning');
  assert.equal(entries[3].isImported, true);
  assert.equal(entries[3].promptPreview, 'broll_harbor_04.mp4', 'reads box.import_name when box.imported === true');
});

test('filterClipEntries supports free-text, beat, clip numbers, imported labels, @mentions, status facets, and cut modes', () => {
  const state = makeState();
  const statuses = {
    b1: { status: 'done' },
    b2: { status: 'outdated', seam_warnings: [{ message: 'Seam drift' }] },
    b3: { status: 'pending' },
    b4: { status: 'missing' },
  };
  const entries = buildClipIndexEntries(state, {
    statusOf: (box) => statuses[box.id],
    stale: false,
  });

  // Free-text prompt / schedule place match
  assert.deepEqual(filterClipEntries(entries, { query: 'rooftop' }).map((e) => e.id), ['b2']);
  // Story beat match
  assert.deepEqual(filterClipEntries(entries, { query: 'inciting' }).map((e) => e.id), ['b1']);
  // Clip number match
  assert.deepEqual(filterClipEntries(entries, { query: '#3' }).map((e) => e.id), ['b3']);
  // Imported label match (box.imported === true + box.import_name)
  assert.deepEqual(filterClipEntries(entries, { query: 'harbor' }).map((e) => e.id), ['b4']);
  // @mention in query
  assert.deepEqual(filterClipEntries(entries, { query: '@hero' }).map((e) => e.id), ['b1', 'b3']);
  // @mention facet resolved from bible.entities
  assert.deepEqual(filterClipEntries(entries, { mentions: new Set(['@villain']) }).map((e) => e.id), ['b2']);
  assert.deepEqual(filterClipEntries(entries, { mentions: new Set(['@image1']) }).map((e) => e.id), ['b1', 'b3']);

  // Status pills
  assert.deepEqual(filterClipEntries(entries, { statuses: new Set(['done']) }).map((e) => e.id), ['b1']);
  assert.deepEqual(filterClipEntries(entries, { statuses: new Set(['outdated']) }).map((e) => e.id), ['b2']);
  assert.deepEqual(filterClipEntries(entries, { statuses: new Set(['unrendered']) }).map((e) => e.id), ['b3', 'b4']);
  assert.deepEqual(filterClipEntries(entries, { statuses: new Set(['warnings']) }).map((e) => e.id), ['b2', 'b4']);
  // Multi-status OR within facet
  assert.deepEqual(filterClipEntries(entries, { statuses: new Set(['done', 'outdated']) }).map((e) => e.id), ['b1', 'b2']);

  // Cut/join mode pills
  assert.deepEqual(filterClipEntries(entries, { joinKinds: new Set(['cut']) }).map((e) => e.id), ['b2']);
  assert.deepEqual(filterClipEntries(entries, { joinKinds: new Set(['transition']) }).map((e) => e.id), ['b3']);
  assert.deepEqual(filterClipEntries(entries, { joinKinds: new Set(['new_scene']) }).map((e) => e.id), ['b4']);

  // Cross-facet AND
  assert.deepEqual(
    filterClipEntries(entries, {
      query: '@hero',
      joinKinds: new Set(['transition']),
    }).map((e) => e.id),
    ['b3'],
  );

  assert.equal(hasActiveFilter({ query: '', statuses: new Set(), joinKinds: new Set(), mentions: new Set() }), false);
  assert.equal(hasActiveFilter({ query: 'rain', statuses: new Set(), joinKinds: new Set(), mentions: new Set() }), true);
});

test('buildMarkerIndexEntries sorts markers chronologically and filterMarkerEntries matches labels, notes, and frames', () => {
  const state = makeState();
  const markers = buildMarkerIndexEntries(state);
  assert.deepEqual(markers.map((m) => m.id), ['m1', 'm2', 'm3']);
  assert.deepEqual(markers.map((m) => m.frame), [48, 200, 310]);

  assert.deepEqual(filterMarkerEntries(markers, 'director').map((m) => m.id), ['m2']);
  assert.deepEqual(filterMarkerEntries(markers, 'whip pan').map((m) => m.id), ['m2'], 'matches marker.notes');
  assert.deepEqual(filterMarkerEntries(markers, 'f310').map((m) => m.id), ['m3']);
  assert.deepEqual(filterMarkerEntries(markers, '').map((m) => m.id), ['m1', 'm2', 'm3']);
});
