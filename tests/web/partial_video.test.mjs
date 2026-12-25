import test from 'node:test';
import assert from 'node:assert/strict';
import {draftBadge, exportedVideo, instantPreviewBadge, partialBadge, partialTitle, previewBadge, previewLabel, previewTitle, timelineFrame, videoButtonLabel, videoExport, videoSeconds}
  from '../../web/h3c_partial_video.mjs';

const view = (filename) => ({filename, subfolder: 'h3_sequences/seq', type: 'output', v: 'x'});
const partial = {file: view('seq_partial.mp4'), rendered: 3, boxes: 6};
const soFar = {file: view('seq_sofar.mp4'), boxes: 5, total: 90, clock: [[0, 22, 0, 1]]};
const clock = [[0, 22, 0, 1], [22, 29, 22, 0], [51, 18, 22, 1]];

test('the full video wins; the partial video, then the video so far, plays only without one', () => {
  assert.deepEqual(exportedVideo({ok: true, full_video: view('seq_full.mp4'), full_video_clock: clock,
    partial_video: partial, preview_video: soFar}),
  {file: view('seq_full.mp4'), partial: null, preview: null, clock});
  assert.deepEqual(exportedVideo({ok: true, partial_video: partial, preview_video: soFar}),
    {file: partial.file, partial, preview: null, clock: null});
  assert.deepEqual(exportedVideo({ok: true, preview_video: soFar}),
    {file: soFar.file, partial: null, preview: soFar, clock: soFar.clock});
  assert.equal(exportedVideo({ok: true}), null);
  assert.equal(exportedVideo(null), null);
});

test('the label says how much is repainted, and the title adds what is left out', () => {
  assert.equal(partialBadge(partial), 'Partial video · 3 of 6 clips repainted, the rest from the source');
  assert.equal(partialTitle(partial), '3 of 6 clips repainted, the rest from the source.');
  assert.equal(partialTitle({...partial, note: 'Bridges and replacements are left out.'}),
    '3 of 6 clips repainted, the rest from the source. Bridges and replacements are left out.');
});

test('the video so far says which clips it plays', () => {
  assert.equal(previewLabel(soFar), 'Video so far · 5/90');
  assert.equal(previewBadge(soFar), 'Video so far · clips 1–5 of 90');
  assert.equal(previewBadge({...soFar, boxes: 1}), 'Video so far · clip 1 of 90');
  assert.match(previewTitle(soFar), /^Play clips 1–5 of 90, rendered so far, joined with the soundtrack/);
});

test('the playhead follows the video clock: a bridge holds the Timeline, then it moves on', () => {
  assert.equal(timelineFrame(clock, 0.5), 12);
  assert.equal(timelineFrame(clock, 30 / 24), 22, 'inside the bridge');
  assert.equal(timelineFrame(clock, 60 / 24), 31);
  assert.equal(timelineFrame(clock, 100), 40, 'past the end it holds at the end');
  assert.equal(timelineFrame(null, 1), 24, 'without a clock the video is the Timeline');
});

test('seeking finds the video moment of a Timeline frame, or null past the video', () => {
  assert.equal(videoSeconds(clock, 12), 0.5);
  assert.equal(videoSeconds(clock, 31), 60 / 24);
  assert.equal(videoSeconds(clock, 40), null);
  assert.equal(videoSeconds(null, 48), 2);
});

test('videoExport normalizes capability metadata and falls back for legacy statuses', () => {
  const explicit = {
    mode: 'full', can_build: true, boxes: 3, total: 3, ready: false,
    quality: null, master_ready: false, needs_master: true, building: false, building_quality: null, error: '',
  };
  assert.deepEqual(videoExport({ok: true, video_export: explicit}), explicit);
  const legacyFull = videoExport({ok: true, full_video: view('seq_full.mp4')});
  assert.equal(legacyFull.mode, 'full');
  assert.equal(legacyFull.ready, true);
  assert.equal(legacyFull.master_ready, true);
  assert.equal(legacyFull.needs_master, false);
  const legacyNone = videoExport({ok: true});
  assert.equal(legacyNone.can_build, false);
  assert.equal(legacyNone.ready, false);
});

test('videoButtonLabel and draftBadge format unbuilt, building, so-far, partial, and draft states', () => {
  assert.equal(videoButtonLabel({ok: true, video_export: {mode: 'full', can_build: true, boxes: 3, total: 3, building: false}}), 'Full video');
  assert.equal(videoButtonLabel({ok: true, video_export: {mode: 'full', can_build: true, boxes: 3, total: 3, building: true, building_quality: 'draft'}}), 'Full video · building…');
  assert.equal(videoButtonLabel({ok: true, video_export: {mode: 'so_far', can_build: true, boxes: 2, total: 5, building: false}}), 'Video so far · 2/5');
  assert.equal(videoButtonLabel({ok: true, video_export: {mode: 'so_far', can_build: true, boxes: 2, total: 5, building: true}}), 'Video so far · building…');
  assert.equal(videoButtonLabel({ok: true, video_export: {mode: 'partial', can_build: true, boxes: 2, total: 5, building: false}}), 'Partial video · 2/5');
  assert.equal(draftBadge(), 'Draft preview · seams not blended');
});

test('instantPreviewBadge formats full and so_far playlists with overlap and pending bridge notes', () => {
  assert.equal(instantPreviewBadge(null), '');
  assert.equal(instantPreviewBadge({mode: 'none', renderedBoxes: 0, totalBoxes: 2}), '');
  assert.equal(instantPreviewBadge({mode: 'full', renderedBoxes: 1, totalBoxes: 1}), 'Instant preview · 1 clip');
  assert.equal(instantPreviewBadge({mode: 'full', renderedBoxes: 2, totalBoxes: 2}), 'Instant preview · 2 clips');
  assert.equal(
    instantPreviewBadge({mode: 'full', renderedBoxes: 3, totalBoxes: 3, hasOverlapApprox: true}),
    'Instant preview · 3 clips · overlap cuts approximated',
  );
  assert.equal(
    instantPreviewBadge({mode: 'full', renderedBoxes: 3, totalBoxes: 3, hasPendingBridge: true}),
    'Instant preview · 3 clips · bridge pending',
  );
  assert.equal(
    instantPreviewBadge({mode: 'full', renderedBoxes: 3, totalBoxes: 3, hasOverlapApprox: true, hasPendingBridge: true}),
    'Instant preview · 3 clips · overlap cuts approximated · bridge pending',
  );
  assert.equal(
    instantPreviewBadge({mode: 'so_far', renderedBoxes: 1, totalBoxes: 2}),
    'Video so far · clip 1 of 2 · instant preview',
  );
  assert.equal(
    instantPreviewBadge({mode: 'so_far', renderedBoxes: 3, totalBoxes: 5}),
    'Video so far · clips 1–3 of 5 · instant preview',
  );
  assert.equal(
    instantPreviewBadge({mode: 'so_far', renderedBoxes: 2, totalBoxes: 5, hasPendingBridge: true}),
    'Video so far · clips 1–2 of 5 · instant preview · bridge pending',
  );
});
