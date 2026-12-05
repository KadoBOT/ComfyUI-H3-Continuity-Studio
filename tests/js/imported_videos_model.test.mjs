import test from 'node:test';
import assert from 'node:assert/strict';
import * as model from '../../web/h3c_timeline_model.mjs';
import * as tracks from '../../web/h3c_tracks.mjs';

const EMPTY_CONNECTED = { images: new Set(), audios: new Set(), videos: new Set(), video_audios: new Set() };

test('imported-videos-1 feature flag round-trip, lifted max frames, and zero dropped frames', () => {
  assert.equal(model.IMPORTED_VIDEOS_FEATURE, 'imported-videos-1');
  assert.equal(model.IMPORTED_MAX_FRAMES, 144000);
  assert.ok(model.OWN_FEATURES.includes('imported-videos-1'));

  const state = model.parseState('{}');
  const idx = model.addImportedBox(state, { id: 'imp1', frames: 600, importName: 'real.mov' });
  assert.equal(idx, 0);
  assert.equal(model.isImported(state, 0), true);
  assert.equal(model.isImported(state, 1), false);
  assert.equal(state.boxes[0].cut, true);
  assert.equal(state.boxes[0].exact, true);
  assert.equal(state.boxes[0].prompt, '');
  assert.equal(model.droppedFrames(state, 0), 0);
  assert.deepEqual(model.describeBox(state, 0, EMPTY_CONNECTED, 39).problems, []);
  assert.ok(model.requiredFeatures(state).includes('imported-videos-1'));

  // Continuing clip after 600f imported clip does not trigger dropConflict
  model.addBox(state, 39, 96);
  state.boxes[1].prompt = 'Continue cleanly.';
  assert.equal(model.dropConflict(state, 1, 39), '');

  const round = model.parseState(model.serialize(state));
  assert.equal(round.boxes[0].imported, true);
  assert.equal(round.boxes[0].import_name, 'real.mov');
  assert.equal(round.boxes[0].frames, 600);
  assert.deepEqual(model.unknownFeatures(round), []);

  // Exceeding IMPORTED_MAX_FRAMES reports a problem
  const tooLong = model.parseState('{}');
  model.addImportedBox(tooLong, { id: 'huge', frames: model.IMPORTED_MAX_FRAMES + 1, importName: 'huge.mp4' });
  assert.ok(model.describeBox(tooLong, 0, EMPTY_CONNECTED, 39).problems.some((p) => p.includes('144000')));
});

test('addImportedBox places clips consecutively on tracks in multi-track mode', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    requires: [tracks.FEATURE],
    tracks: [
      { id: 'v1', type: 'video', name: 'Video 1' },
      { id: 'v2', type: 'video', name: 'Video 2' },
    ],
    boxes: [{ id: 'a', track: 'v1', start: 0, frames: 90, cut: true, prompt: 'First.', seed: 1 }],
  }));

  const i1 = model.addImportedBox(state, { id: 'imp1', frames: 120, importName: 'one.mp4' });
  assert.equal(state.boxes[i1].track, 'v1');
  assert.equal(state.boxes[i1].start, 90);

  const i2 = model.addImportedBox(state, { id: 'imp2', frames: 48, importName: 'two.mp4', track: 'v2', start: 10 });
  assert.equal(state.boxes[i2].track, 'v2');
  assert.equal(state.boxes[i2].start, 10);
});

test('splitClipAt preserves imported metadata and commitClipEditsForRender clears imported on H3 regen', () => {
  const state = model.parseState('{}');
  model.addImportedBox(state, { id: 'imp1', frames: 200, importName: 'scene.mp4' });
  const { rightIndex } = model.splitClipAt(state, 0, 100, '2026-12-05T09:00:00.000001');
  assert.equal(rightIndex, 1);
  assert.equal(state.boxes[rightIndex].imported, true);
  assert.equal(state.boxes[rightIndex].import_name, 'scene.mp4');
  assert.equal(state.boxes[rightIndex].source_take, '2026-12-05T09:00:00.000001');

  assert.equal(model.commitClipEditsForRender(state, 0, 39), true);
  assert.equal(state.boxes[0].imported, undefined);
  assert.equal(state.boxes[0].import_name, undefined);
  assert.equal(state.boxes[0].frames, 100);
  assert.equal(state.boxes[0].trim_out, undefined);

  // Untrimmed imported clip also commits cleanly on explicit H3 regeneration
  const untrimmed = model.parseState('{}');
  model.addImportedBox(untrimmed, { id: 'imp2', frames: 200, importName: 'solo.mov' });
  assert.equal(model.hasRenderableClipEdits(untrimmed, 0), true);
  assert.equal(model.commitClipEditsForRender(untrimmed, 0, 39), true);
  assert.equal(untrimmed.boxes[0].imported, undefined);
  assert.equal(untrimmed.boxes[0].import_name, undefined);
  assert.equal(untrimmed.boxes[0].frames, 200);
  assert.equal(model.hasRenderableClipEdits(untrimmed, 0), false);
  assert.ok(!model.requiredFeatures(untrimmed).includes('imported-videos-1'));

  // Long imported clip clamps to maxFrames when committed for H3 regeneration
  const longClip = model.parseState('{}');
  model.addImportedBox(longClip, { id: 'imp3', frames: 600, importName: 'long.mp4' });
  assert.equal(model.commitClipEditsForRender(longClip, 0, 39), true);
  assert.equal(longClip.boxes[0].frames, model.MAX_FRAMES);
  assert.equal(longClip.boxes[0].imported, undefined);
  assert.equal(longClip.boxes[0].import_name, undefined);
});
