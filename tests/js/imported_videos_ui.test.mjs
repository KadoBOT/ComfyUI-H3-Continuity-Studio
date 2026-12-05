import test from 'node:test';
import assert from 'node:assert/strict';
import { findAll, installDom } from '../web/fake_dom.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
import * as tracks from '../../web/h3c_tracks.mjs';
import {
  isVideoFile,
  sortImportFiles,
  aspectMismatch,
  importVideoBatch,
  applyTakeBoxPatch,
} from '../../web/h3c_video_import.mjs';

installDom();
const fakeElProto = Object.getPrototypeOf(document.createElement('div'));
fakeElProto.getBoundingClientRect ??= () => ({ left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100 });
if (!('validity' in fakeElProto)) Object.defineProperty(fakeElProto, 'validity', { get: () => ({ valid: true }) });
fakeElProto.querySelectorAll ??= function (sel) {
  if (sel.startsWith('.')) {
    const cls = sel.slice(1);
    return findAll(this, (n) => n !== this && n.classList?.contains(cls));
  }
  return [];
};
fakeElProto.querySelector ??= function (sel) { return this.querySelectorAll(sel)[0] ?? null; };
fakeElProto.setCustomValidity ??= () => {};
fakeElProto.focus ??= () => {};
fakeElProto.closest ??= function (sel) {
  if (!sel.startsWith('.')) return null;
  const cls = sel.slice(1);
  for (let cur = this; cur; cur = cur.parentNode) if (cur.classList?.contains(cls)) return cur;
  return null;
};
const { TimelineEditor } = await import('../../web/h3c_timeline_editor.mjs');
const { TakesPanel } = await import('../../web/h3c_takes.mjs');
const { Studio } = await import('../../web/h3c_studio.mjs');

test('test_sort_and_filter_video_files', () => {
  for (const name of ['a.mp4', 'B.MOV', 'c.webm', 'd.mkv', 'e.m4v', 'f.avi']) {
    assert.equal(isVideoFile({ name, type: '' }), true, `expected ${name} to be accepted`);
  }
  assert.equal(isVideoFile({ name: 'stream.bin', type: 'video/mp4' }), true);
  assert.equal(isVideoFile({ name: 'clip.unknown', type: 'video/quicktime' }), true);

  for (const file of [
    { name: 'still.png', type: 'image/png' },
    { name: 'voice.wav', type: 'audio/wav' },
    { name: 'timeline.json', type: 'application/json' },
    { name: 'notes.txt', type: 'text/plain' },
    null,
    undefined,
  ]) {
    assert.equal(isVideoFile(file), false);
  }

  const unsorted = [
    { name: 'clip10.mp4', type: 'video/mp4' },
    { name: 'clip2.mp4', type: 'video/mp4' },
    { name: 'clip1.mov', type: 'video/quicktime' },
    { name: 'clip20.mp4', type: 'video/mp4' },
  ];
  const sorted = sortImportFiles(unsorted);
  assert.deepEqual(
    sorted.map((f) => f.name),
    ['clip1.mov', 'clip2.mp4', 'clip10.mp4', 'clip20.mp4'],
  );
  // Original array must not be mutated
  assert.equal(unsorted[0].name, 'clip10.mp4');
});

test('test_import_video_batch_sequential_and_partial_failure', async () => {
  const state = model.parseState('{}');
  const progress = [];
  const calls = [];
  const host = {
    timelineSize: () => [1344, 768],
    async importVideo(file, opts) {
      calls.push({ name: file.name, opts });
      if (file.name === 'clip2.mp4') {
        throw new Error('Corrupt video stream');
      }
      const frames = file.name === 'clip1.mp4' ? 96 : 144;
      return {
        ok: true,
        box_id: opts.boxId,
        frames,
        width: 1344,
        height: 768,
        fps: 24,
        has_audio: true,
        normalized: false,
        recommended_size: [1344, 768],
        entry: { source_name: file.name },
      };
    },
  };

  const files = [
    { name: 'clip10.mp4', type: 'video/mp4' },
    { name: 'clip2.mp4', type: 'video/mp4' },
    { name: 'clip1.mp4', type: 'video/mp4' },
    { name: 'ignore.png', type: 'image/png' },
  ];

  const result = await importVideoBatch(files, {
    state,
    host,
    onProgress: (info) => progress.push(info),
  });

  assert.equal(result.wasEmpty, true);
  assert.deepEqual(result.imported, [0, 1]);
  assert.equal(result.failed.length, 1);
  assert.equal(result.failed[0].name, 'clip2.mp4');
  assert.match(result.failed[0].error, /Corrupt video stream/);
  assert.equal(result.firstMismatch, null);
  assert.deepEqual(calls.map((c) => c.name), ['clip1.mp4', 'clip2.mp4', 'clip10.mp4']);
  assert.equal(progress.length, 3);
  assert.match(progress[1].message, /Importing 2 of 3: clip2\.mp4/);

  assert.equal(state.boxes.length, 2);
  assert.equal(state.boxes[0].imported, true);
  assert.equal(state.boxes[0].exact, true);
  assert.equal(state.boxes[0].cut, true);
  assert.equal(state.boxes[0].frames, 96);
  assert.equal(state.boxes[0].import_name, 'clip1.mp4');
  assert.equal(state.boxes[1].imported, true);
  assert.equal(state.boxes[1].exact, true);
  assert.equal(state.boxes[1].cut, true);
  assert.equal(state.boxes[1].frames, 144);
  assert.equal(state.boxes[1].import_name, 'clip10.mp4');

  // Tracks-mode batch places clips consecutively with zero overlap on trackId
  const trackState = model.parseState(JSON.stringify({
    version: 1,
    requires: [tracks.FEATURE],
    tracks: [
      { id: 'v1', type: 'video', name: 'Video 1' },
      { id: 'v2', type: 'video', name: 'Video 2' },
    ],
    boxes: [{ id: 'existing', track: 'v2', start: 20, frames: 56, cut: true, prompt: 'Existing.', seed: 7 }],
  }));
  const trackRes = await importVideoBatch(
    [
      { name: 'b.mov', type: 'video/quicktime' },
      { name: 'a.mov', type: 'video/quicktime' },
    ],
    {
      state: trackState,
      trackId: 'v2',
      host: {
        async importVideo(file, opts) {
          return {
            ok: true,
            box_id: opts.boxId,
            frames: file.name === 'a.mov' ? 60 : 80,
            width: 1344,
            height: 768,
            fps: 24,
            entry: { source_name: file.name },
          };
        },
      },
    },
  );
  assert.equal(trackRes.wasEmpty, false);
  assert.deepEqual(trackRes.imported, [1, 2]);
  assert.equal(trackState.boxes[1].track, 'v2');
  assert.equal(trackState.boxes[1].start, 76);
  assert.equal(trackState.boxes[1].frames, 60);
  assert.equal(trackState.boxes[2].track, 'v2');
  assert.equal(trackState.boxes[2].start, 136);
  assert.equal(trackState.boxes[2].frames, 80);
  assert.doesNotThrow(() => tracks.validate(trackState));
});

test('test_ui_missing_imported_clip_relink', async () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    requires: ['imported-videos-1'],
    boxes: [
      { id: 'imp1', frames: 120, exact: true, cut: true, imported: true, import_name: 'missing.mov', seed: 42, trim_in: 10, trim_out: 110 },
      { id: 'gen2', frames: 96, cut: true, prompt: 'Native clip.', seed: 99 },
    ],
  }));

  const seenCalls = [];
  const host = {
    timelineSize: () => [1344, 768],
    async importVideo(file, opts) {
      seenCalls.push({ file, opts });
      return {
        ok: true,
        box_id: opts.boxId,
        frames: 80,
        width: 1344,
        height: 768,
        fps: 24,
        has_audio: true,
        normalized: true,
        recommended_size: [1344, 768],
        entry: { source_name: 'relinked.mp4' },
      };
    },
  };

  const res = await importVideoBatch([{ name: 'relinked.mp4', type: 'video/mp4' }], {
    state,
    host,
    relinkIndex: 0,
  });

  assert.deepEqual(res.imported, [0]);
  assert.deepEqual(res.failed, []);
  assert.equal(seenCalls.length, 1);
  assert.equal(seenCalls[0].opts.boxId, 'imp1');
  assert.equal(seenCalls[0].opts.seed, 42);
  // Updated in place without creating a duplicate box
  assert.equal(state.boxes.length, 2);
  assert.equal(state.boxes[0].id, 'imp1');
  assert.equal(state.boxes[0].imported, true);
  assert.equal(state.boxes[0].exact, true);
  assert.equal(state.boxes[0].frames, 80);
  assert.equal(state.boxes[0].import_name, 'relinked.mp4');
  // Stale trim_out > new frames is clamped cleanly
  assert.ok(state.boxes[0].trim_out == null || state.boxes[0].trim_out <= 80);

  // Verify TimelineEditor skips missing/imported clips in remaining() & nextBox(), labels Regenerate with H3,
  // and blocks isClipRendered() on missing status.
  const editor = Object.create(TimelineEditor.prototype);
  editor.state = model.parseState(JSON.stringify({
    version: 1,
    requires: ['imported-videos-1'],
    boxes: [
      { id: 'imp1', frames: 600, exact: true, cut: true, imported: true, import_name: 'long.mov', seed: 42 },
      { id: 'gen2', frames: 96, cut: true, prompt: 'Native clip.', seed: 99 },
    ],
  }));
  editor.selected = 0;
  editor.stale = false;
  editor.status = {
    ok: true,
    boxes: [
      { id: 'imp1', status: 'missing', imported: true, reason: 'Imported video file is missing — relink or re-import video.' },
      { id: 'gen2', status: 'next' },
    ],
  };
  editor.statusById = new Map(editor.status.boxes.map((b) => [b.id, b]));
  editor.bridgeById = new Map();
  editor.countInput = { value: '1' };
  editor.pickedLayer = () => null;
  editor.pickedLabel = () => null;
  assert.equal(editor.isClipRendered(0), false);
  assert.equal(editor.remaining(), 1);
  assert.equal(editor.nextBox(), 2);
  assert.equal(editor.generateLabel(), 'Regenerate with H3');
});

test('test_aspect_mismatch_detection_and_match_timeline_size', async () => {
  const portraitVsLandscape = aspectMismatch(1080, 1920, 1344, 768);
  assert.equal(portraitVsLandscape.mismatched, true);
  assert.equal(portraitVsLandscape.orientationDiffers, true);
  assert.match(portraitVsLandscape.label, /1080×1920/);
  assert.match(portraitVsLandscape.label, /1344×768/);

  const sameSize = aspectMismatch(1344, 768, 1344, 768);
  assert.equal(sameSize.mismatched, false);
  assert.equal(sameSize.orientationDiffers, false);
  assert.equal(sameSize.label, '');

  const higherResSameOrient = aspectMismatch(1920, 1080, 1344, 768);
  assert.equal(higherResSameOrient.mismatched, true);
  assert.equal(higherResSameOrient.orientationDiffers, false);

  // Importing portrait footage into an empty landscape Timeline surfaces firstMismatch
  const state = model.parseState('{}');
  const res = await importVideoBatch([{ name: 'phone.mov', type: 'video/quicktime' }], {
    state,
    host: {
      timelineSize: () => [1344, 768],
      async importVideo(file, opts) {
        return {
          ok: true,
          box_id: opts.boxId,
          frames: 150,
          width: 1080,
          height: 1920,
          fps: 24,
          recommended_size: [768, 1344],
          entry: { source_name: file.name },
        };
      },
    },
  });
  assert.equal(res.wasEmpty, true);
  assert.ok(res.firstMismatch);
  assert.equal(res.firstMismatch.mismatched, true);
  assert.equal(res.firstMismatch.orientationDiffers, true);
  assert.deepEqual(res.firstMismatch.recommendedSize, [768, 1344]);

  // Verify Studio Match Timeline size banner & clip/patch notices call host.setSize and dismiss cleanly
  const setSizeCalls = [];
  let currentSize = [1344, 768];
  const studio = Object.create(Studio.prototype);
  studio.sizeMatchBanner = document.createElement('div');
  studio.clipSizeMatchEl = document.createElement('div');
  studio.patchSizeMatchEl = document.createElement('div');
  studio.emptyImportMismatch = res.firstMismatch;
  studio.inspectorTarget = { kind: 'patch', boxId: state.boxes[0].id, patchId: 'p1' };
  studio.refresh = () => {};
  studio.host = {
    timelineSize: () => currentSize,
    setSize: (w, h) => {
      setSizeCalls.push([w, h]);
      currentSize = [w, h];
      return true;
    },
    editor: {
      state,
      readOnly: [],
      lastImportMismatch: res.firstMismatch,
      box: () => state.boxes[0],
      statusOf: () => ({
        id: state.boxes[0].id,
        status: 'done',
        imported: true,
        video: { width: 1080, height: 1920 },
        recommended_size: [768, 1344],
      }),
    },
  };
  studio.syncSizeMatchNotice();
  assert.equal(studio.sizeMatchBanner.hidden, false);
  assert.equal(studio.clipSizeMatchEl.hidden, false);
  assert.equal(studio.patchSizeMatchEl.hidden, false);
  assert.equal(studio.applyMatchTimelineSize(768, 1344), true);
  assert.deepEqual(setSizeCalls, [[768, 1344]]);
  assert.equal(studio.sizeMatchBanner.hidden, true);
  // 1080x1920 vs 768x1344 still differs in pixel resolution (non-blocking clip notice stays available, banner gone)
  assert.equal(studio.emptyImportMismatch, null);
});

test('test_takes_ui_applies_box_patch_on_use', async () => {
  // Start with a regenerated native clip (imported cleared) + a following continuing clip
  const state = model.parseState(JSON.stringify({
    version: 1,
    boxes: [
      { id: 'b1', frames: 90, cut: true, prompt: 'Native regen.', seed: 111 },
      { id: 'b2', frames: 96, cut: false, prompt: 'Continuing clip.', seed: 222 },
    ],
  }));

  // Restore archived imported take via box_patch
  const applied1 = applyTakeBoxPatch(
    state.boxes[0],
    { imported: true, import_name: 'a.mov', frames: 120, exact: true },
    state,
  );
  assert.equal(applied1, true);
  assert.equal(state.boxes[0].imported, true);
  assert.equal(state.boxes[0].import_name, 'a.mov');
  assert.equal(state.boxes[0].frames, 120);
  assert.equal(state.boxes[0].exact, true);
  assert.ok(state.requires.includes('imported-videos-1'));
  assert.ok(model.requiredFeatures(state).includes('imported-videos-1'));
  assert.equal(model.droppedFrames(state, 0), 0);
  assert.equal(model.dropConflict(state, 1, 39), '');

  const serialized1 = model.parseState(model.serialize(state));
  assert.equal(serialized1.boxes[0].imported, true);
  assert.equal(serialized1.boxes[0].import_name, 'a.mov');
  assert.equal(serialized1.boxes[0].frames, 120);

  // Switch back to native H3 take via box_patch
  const applied2 = applyTakeBoxPatch(
    state.boxes[0],
    { imported: false, import_name: null, frames: 90, exact: null },
    state,
  );
  assert.equal(applied2, true);
  assert.equal(state.boxes[0].imported, undefined);
  assert.equal(state.boxes[0].import_name, undefined);
  assert.equal(state.boxes[0].frames, 90);
  assert.equal(state.boxes[0].exact, undefined);
  assert.ok(!(state.requires ?? []).includes('imported-videos-1'));
  assert.ok(!model.requiredFeatures(state).includes('imported-videos-1'));

  const serialized2 = model.parseState(model.serialize(state));
  assert.equal(serialized2.boxes[0].imported, undefined);
  assert.equal(serialized2.boxes[0].import_name, undefined);
  assert.equal(serialized2.boxes[0].frames, 90);

  // End-to-end TakesPanel.use() restores box_patch onto live editor.state & commits
  let committed = 0;
  let undoSteps = 0;
  const fakeEditor = {
    state: model.parseState(JSON.stringify({
      version: 1,
      boxes: [
        { id: 'b1', frames: 90, cut: true, prompt: 'Native regen.', seed: 111 },
      ],
    })),
    selected: 0,
    stale: false,
    status: { ok: true, boxes: [{ id: 'b1', status: 'done' }] },
    box() { return this.state.boxes[this.selected]; },
    commit() { committed += 1; },
    host: {
      projectAttached: false,
      undoStep() { undoSteps += 1; },
      async takes(action, body) {
        assert.equal(action, 'use');
        assert.equal(body.box, 'b1');
        return {
          ok: true,
          box_patch: { imported: true, import_name: 'beach.mov', frames: 120, exact: true },
        };
      },
    },
  };
  const panel = new TakesPanel(fakeEditor);
  panel.list = { box: 'b1', found: { ok: true, box: { takes: [] } } };
  await panel.use(panel.boxSection, {
    folder: 'take_1',
    created: '2026-12-05T09:10:12.000001',
    seed: 111,
    imported: true,
    source_name: 'beach.mov',
  });
  assert.equal(committed, 1);
  assert.equal(undoSteps, 2);
  assert.equal(fakeEditor.state.boxes[0].imported, true);
  assert.equal(fakeEditor.state.boxes[0].import_name, 'beach.mov');
  assert.equal(fakeEditor.state.boxes[0].frames, 120);
  assert.equal(fakeEditor.state.boxes[0].exact, true);
  assert.ok(model.requiredFeatures(fakeEditor.state).includes('imported-videos-1'));
});

function makeTimelineEditor(initialState, { withImport = true } = {}) {
  let stored = JSON.stringify(initialState);
  const host = {
    read: () => stored,
    write: (value) => { stored = value; },
    context: () => 39,
    connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
    viewUrl: (file) => `/view?filename=${file?.filename ?? file ?? ''}`,
    changed() {},
    async queue() {},
    timelineSize: () => [1344, 768],
  };
  if (withImport) {
    host.importVideo = async (file, opts) => ({
      ok: true,
      box_id: opts.boxId,
      frames: 96,
      width: 1344,
      height: 768,
      fps: 24,
      entry: { source_name: file.name },
    });
  }
  return new TimelineEditor(host);
}

test('test_toolbar_has_no_import_button_and_sequential_inline_drop_slot', () => {
  // Blank sequential timeline
  const editor = makeTimelineEditor({ version: 1, prompt: '', boxes: [] });
  assert.equal(editor.importButton, undefined);
  assert.equal(editor.regions().import, undefined);
  const headButtons = findAll(editor.root.children[0], (n) => n.tagName === 'BUTTON');
  assert.equal(headButtons.some((b) => /import/i.test(b.textContent) || /import/i.test(b.getAttribute('aria-label') ?? '')), false);

  // Blank sequential lane renders inline dotted drop slot at tailStart=0
  const blankSlots = findAll(editor.trackEl, (n) => n.classList?.contains('h3ct-video-drop-slot'));
  assert.equal(blankSlots.length, 1);
  assert.equal(blankSlots[0].dataset.dropSlot, 'sequential');
  assert.equal(blankSlots[0].dataset.tailStart, '0');
  assert.match(blankSlots[0].textContent, /add video/i);

  // Clicking the dotted box calls chooseImportVideos() and pointerdown stops propagation
  const chooseCalls = [];
  editor.chooseImportVideos = (opts) => chooseCalls.push(opts ?? {});
  let pointerStopped = false;
  blankSlots[0].dispatchEvent({
    type: 'pointerdown',
    button: 0,
    bubbles: true,
    target: blankSlots[0],
    stopPropagation() { pointerStopped = true; },
    preventDefault() {},
  });
  assert.equal(pointerStopped, true);
  blankSlots[0].click();
  assert.equal(chooseCalls.length, 1);

  // Dragging over activates drop highlight and dropping imports once
  const dropCalls = [];
  editor.importVideoFiles = (files, opts) => dropCalls.push({ files, opts });
  const dragOverEvt = {
    type: 'dragover',
    bubbles: true,
    target: blankSlots[0],
    dataTransfer: { types: ['Files'], items: [{ kind: 'file', type: 'video/mp4' }], dropEffect: '' },
    preventDefault() {},
  };
  blankSlots[0].dispatchEvent(dragOverEvt);
  assert.equal(blankSlots[0].classList.contains('h3ct-drop-over'), true);
  blankSlots[0].dispatchEvent({
    type: 'drop',
    bubbles: true,
    target: blankSlots[0],
    dataTransfer: { files: [{ name: 'clip1.mp4', type: 'video/mp4' }] },
    preventDefault() {},
    stopPropagation() {},
  });
  assert.equal(blankSlots[0].classList.contains('h3ct-drop-over'), false);
  assert.equal(dropCalls.length, 1);
  assert.equal(dropCalls[0].files[0].name, 'clip1.mp4');

  // With existing clips, the dotted box sits right after the last clip and repositions when clips change
  editor.state.boxes.push({ id: 'b1', frames: 96, exact: true, cut: true, prompt: 'First.', seed: 1 });
  editor.renderTrack();
  const afterOne = findAll(editor.trackEl, (n) => n.classList?.contains('h3ct-video-drop-slot'));
  assert.equal(afterOne.length, 1);
  assert.equal(afterOne[0].dataset.dropSlot, 'sequential');
  assert.equal(afterOne[0].dataset.tailStart, '96');
  assert.match(afterOne[0].style.left, /^calc\(/);

  // Extending / adding another clip repositions the dotted box to the new tailStart
  editor.state.boxes.push({ id: 'b2', frames: 120, exact: true, cut: true, prompt: 'Second.', seed: 2 });
  editor.renderTrack();
  const afterTwo = findAll(editor.trackEl, (n) => n.classList?.contains('h3ct-video-drop-slot'));
  assert.equal(afterTwo.length, 1);
  assert.equal(afterTwo[0].dataset.tailStart, '216');
  assert.notEqual(afterTwo[0].style.left, afterOne[0].style.left);

  // Disabled state syncs when importingVideos toggles
  editor.importingVideos = true;
  editor.renderHead();
  assert.equal(afterTwo[0].disabled, true);
  editor.importingVideos = false;
  editor.renderHead();
  assert.equal(afterTwo[0].disabled, false);

  // No drop slot when host lacks importVideo
  const noImportEditor = makeTimelineEditor({ version: 1, prompt: '', boxes: [] }, { withImport: false });
  assert.equal(findAll(noImportEditor.trackEl, (n) => n.classList?.contains('h3ct-video-drop-slot')).length, 0);
});

test('test_multitrack_inline_drop_slot_blank_and_trailing_lanes', () => {
  const editor = makeTimelineEditor({
    version: 1,
    requires: [tracks.FEATURE],
    tracks: [
      { id: 'v1', type: 'video', name: 'Video 1' },
      { id: 'v2', type: 'video', name: 'Video 2' },
    ],
    boxes: [
      { id: 'c1', track: 'v1', start: 24, frames: 96, exact: true, cut: true, prompt: 'Lane 1 clip.', seed: 10 },
    ],
  });
  editor.trackEditor.expanded = true;
  editor.renderTrack();

  const slots = findAll(editor.trackEditor.rows, (n) => n.classList?.contains('h3ct-video-drop-slot'));
  assert.equal(slots.length, 2);

  // Blank lane (v2): compact + add-clip button kept, dotted box right beside it, no old empty-hint span
  const v2Row = findAll(editor.trackEditor.rows, (n) => n.dataset?.track === 'v2')[0];
  assert.ok(v2Row);
  const v2Add = findAll(v2Row, (n) => n.tagName === 'BUTTON' && n.getAttribute('aria-label') === 'Add clip to Video 2');
  assert.equal(v2Add.length, 1);
  assert.equal(findAll(v2Row, (n) => n.classList?.contains('h3ct-track-empty-hint')).length, 0);
  const v2Slot = slots.find((s) => s.dataset.dropSlot === 'v2');
  assert.ok(v2Slot);
  assert.equal(v2Slot.dataset.tailStart, '0');

  // Populated lane (v1): dotted box positioned right after c1 (start=24 + frames=96 = 120)
  const v1Slot = slots.find((s) => s.dataset.dropSlot === 'v1');
  assert.ok(v1Slot);
  assert.equal(v1Slot.dataset.tailStart, '120');
  assert.match(v1Slot.style.left, /^calc\(/);

  // Clicking each lane's dotted box selects that track and calls chooseImportVideos({ trackId })
  const chooseCalls = [];
  editor.chooseImportVideos = (opts) => chooseCalls.push(opts);
  v2Slot.click();
  assert.equal(editor.trackEditor.selectedTrack, 'v2');
  assert.deepEqual(chooseCalls[0], { trackId: 'v2' });

  v1Slot.click();
  assert.equal(editor.trackEditor.selectedTrack, 'v1');
  assert.deepEqual(chooseCalls[1], { trackId: 'v1' });

  // pointerdown stops propagation so marquee selection is never triggered
  let stopped = false;
  v1Slot.dispatchEvent({
    type: 'pointerdown',
    button: 0,
    bubbles: true,
    target: v1Slot,
    stopPropagation() { stopped = true; },
    preventDefault() {},
  });
  assert.equal(stopped, true);

  // Dropping video files directly onto a lane's dotted box highlights and imports into that exact trackId once
  const dropCalls = [];
  editor.importVideoFiles = (files, opts) => dropCalls.push({ files, opts });
  v2Slot.dispatchEvent({
    type: 'dragover',
    bubbles: true,
    target: v2Slot,
    dataTransfer: { types: ['Files'], items: [{ kind: 'file', type: 'video/quicktime' }], dropEffect: '' },
    preventDefault() {},
  });
  assert.equal(v2Slot.classList.contains('h3ct-drop-over'), true);
  v2Slot.dispatchEvent({
    type: 'drop',
    bubbles: true,
    target: v2Slot,
    dataTransfer: { files: [{ name: 'broll.mov', type: 'video/quicktime' }] },
    preventDefault() {},
    stopPropagation() {},
  });
  assert.equal(v2Slot.classList.contains('h3ct-drop-over'), false);
  assert.equal(dropCalls.length, 1);
  assert.deepEqual(dropCalls[0].opts, { trackId: 'v2' });
  assert.equal(editor.trackEditor.selectedTrack, 'v2');

  // Collapsed multi-track mode shows a dotted box on the combined row targeting the selected video track
  editor.trackEditor.expanded = false;
  editor.renderTrack();
  const collapsedSlots = findAll(editor.trackEditor.rows, (n) => n.classList?.contains('h3ct-video-drop-slot'));
  assert.equal(collapsedSlots.length, 1);
  assert.equal(collapsedSlots[0].dataset.dropSlot, 'v2');
  assert.equal(collapsedSlots[0].dataset.tailStart, '120');
});
