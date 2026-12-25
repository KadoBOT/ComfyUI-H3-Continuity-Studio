import test from 'node:test';
import assert from 'node:assert/strict';
import { findAll, installDom, buttonNamed } from './fake_dom.mjs';

installDom();
const element = Object.getPrototypeOf(document.createElement('div'));
element.getBoundingClientRect ??= () => ({ left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100 });
if (!('validity' in element)) Object.defineProperty(element, 'validity', { get: () => ({ valid: true }) });
element.querySelectorAll ??= () => [];
element.querySelector ??= () => null;
element.setCustomValidity ??= () => {};
element.focus ??= () => {};
element.scrollIntoView ??= () => {};

const tracks = await import('../../web/h3c_tracks.mjs');
const model = await import('../../web/h3c_timeline_model.mjs');
const { splitBox } = await import('../../web/h3c_shot_split.mjs');
const { applyTakeBoxPatch, importVideoBatch } = await import('../../web/h3c_video_import.mjs');
const { TimelineEditor } = await import('../../web/h3c_timeline_editor.mjs');
const { BridgePanel } = await import('../../web/h3c_bridges.mjs');
const { TakesPanel } = await import('../../web/h3c_takes.mjs');

function tracksTimeline(boxes, extra = {}) {
  return {
    version: 1,
    requires: [tracks.FEATURE],
    tracks: [{ id: 'v1', type: 'video', name: 'Video 1' }],
    prompt: '',
    boxes,
    ...extra,
  };
}

function makeEditor(doc) {
  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(value) { this.text = value; },
    context: () => 39,
    connected: () => ({ images: [], audios: [] }),
    viewUrl: (file) => `/view?filename=${file.filename}`,
    changed() {},
    undoSteps: 0,
    undoStep() { this.undoSteps += 1; },
  };
  return new TimelineEditor(host);
}

test('tracks.validate names the colliding clips and overlap frames, and findOverlaps/resolveOverlaps separate them cleanly', () => {
  const s = tracksTimeline([
    { id: 'b1', track: 'v1', start: 0, frames: 107, cut: true, prompt: 'One' },
    { id: 'b2', track: 'v1', start: 102, frames: 102, cut: false, prompt: 'Two' },
    { id: 'b3', track: 'v1', start: 204, frames: 102, cut: false, prompt: 'Three' },
    { id: 'b4', track: 'v1', start: 400, frames: 107, cut: true, prompt: 'Four after gap' },
  ]);

  assert.throws(
    () => tracks.validate(s, (_, i) => model.visibleFrames(s, i)),
    /clips overlap on Video 1.*Clip 1 and Clip 2.*5 frames/,
  );

  const overlaps = tracks.findOverlaps(s, (_, i) => model.visibleFrames(s, i));
  assert.equal(overlaps.length, 1);
  assert.deepEqual(
    { leftId: overlaps[0].leftId, rightId: overlaps[0].rightId, overlap: overlaps[0].overlap, trackName: overlaps[0].trackName },
    { leftId: 'b1', rightId: 'b2', overlap: 5, trackName: 'Video 1' },
  );

  const moved = tracks.resolveOverlaps(s, { duration: (_, i) => model.visibleFrames(s, i) });
  assert.equal(moved.length, 2, 'cascades through b2 and b3 without disturbing b4 past the gap');
  assert.deepEqual(s.boxes.map((b) => b.start), [0, 107, 209, 400]);
  tracks.validate(s, (_, i) => model.visibleFrames(s, i));
});

test('tracks.resolveOverlaps reconciles cross-track overlap_switches so validation stays valid', () => {
  const s = {
    version: 1,
    requires: [tracks.FEATURE],
    tracks: [
      { id: 'v1', type: 'video', name: 'Video 1' },
      { id: 'v2', type: 'video', name: 'Video 2' },
    ],
    boxes: [
      { id: 'a', track: 'v1', start: 0, frames: 60, exact: true, cut: true, prompt: 'A' },
      { id: 'b', track: 'v1', start: 48, frames: 60, exact: true, cut: true, prompt: 'B' },
      { id: 'c', track: 'v2', start: 50, frames: 40, exact: true, cut: true, prompt: 'C' },
    ],
    overlap_switches: [{ id: 'sw1', from: 'b', to: 'c', at: 55, fade: 6, sound: 'screen' }],
  };
  tracks.resolveOverlaps(s, { duration: (_, i) => model.visibleFrames(s, i) });
  assert.equal(s.boxes[1].start, 60);
  tracks.validate(s, (_, i) => model.visibleFrames(s, i));
});

test('setCut and setJoin growing a continuing clip (+5f grid snap) push following clips and keep bridges intact', () => {
  const s = tracksTimeline(
    [
      { id: 'b1', track: 'v1', start: 0, frames: 107, cut: true, prompt: 'One' },
      { id: 'b2', track: 'v1', start: 107, frames: 102, cut: false, prompt: 'Two' },
      { id: 'b3', track: 'v1', start: 209, frames: 107, cut: true, prompt: 'Three' },
    ],
    { bridges: [{ before: 'b3', frames: 29, seed: 1, prompt: 'Bridge' }] },
  );

  model.setCut(s, 1, true, 39);
  assert.equal(s.boxes[1].frames, 107);
  assert.equal(s.boxes[2].start, 214);
  assert.equal(s.bridges.length, 1, 'insertion bridge into b3 survives +5f snap');
  tracks.validate(s, (_, i) => model.visibleFrames(s, i));

  // Same for setJoin('new_scene') on another continuing clip
  const s2 = tracksTimeline([
    { id: 'b1', track: 'v1', start: 0, frames: 107, cut: true, prompt: 'One' },
    { id: 'b2', track: 'v1', start: 107, frames: 102, cut: false, prompt: 'Two' },
    { id: 'b3', track: 'v1', start: 209, frames: 102, cut: false, prompt: 'Three' },
  ]);
  model.setJoin(s2, 1, 'new_scene', '', 39);
  assert.equal(s2.boxes[1].frames, 107);
  assert.equal(s2.boxes[2].start, 214);
  tracks.validate(s2, (_, i) => model.visibleFrames(s2, i));
});

test('setFrames and setExact lengthening a clip in tracks mode push colliding later clips right', () => {
  const s = tracksTimeline([
    { id: 'b1', track: 'v1', start: 0, frames: 100, exact: true, cut: true, prompt: 'One' },
    { id: 'b2', track: 'v1', start: 100, frames: 102, cut: false, prompt: 'Two' },
    { id: 'b3', track: 'v1', start: 202, frames: 102, cut: false, prompt: 'Three' },
  ]);

  // Turning exact off snaps 100 -> 107 (+7f)
  model.setExact(s, 0, false, 39);
  assert.equal(s.boxes[0].frames, 107);
  assert.equal(s.boxes[1].start, 107);
  assert.equal(s.boxes[2].start, 209);
  tracks.validate(s, (_, i) => model.visibleFrames(s, i));

  // Lengthening b2 via setFrames pushes b3 right
  model.setFrames(s, 1, 136, 39);
  assert.equal(s.boxes[1].frames, 136);
  assert.equal(s.boxes[2].start, 243);
  tracks.validate(s, (_, i) => model.visibleFrames(s, i));
});

test('commitClipEditsForRender resolves overlap when a short trimmed clip snaps up to minimum grid length', () => {
  const s = tracksTimeline([
    { id: 'b1', track: 'v1', start: 0, frames: 107, trim_out: 10, cut: true, prompt: 'Short trimmed' },
    { id: 'b2', track: 'v1', start: 10, frames: 102, cut: false, prompt: 'Continuing' },
  ]);
  model.commitClipEditsForRender(s, 0, 39);
  assert.equal(s.boxes[0].frames, 22);
  assert.equal(s.boxes[1].start, 22);
  tracks.validate(s, (_, i) => model.visibleFrames(s, i));
});

test('splitBox in tracks mode positions the right half after the left half and pushes colliding later clips', () => {
  const s = tracksTimeline([
    {
      id: 'b1',
      track: 'v1',
      start: 0,
      frames: 107,
      cut: true,
      prompt: '[Shot 1] At 00:00.000, wide street.\n[Shot 2] At 00:02.000, close-up face.',
    },
    { id: 'b2', track: 'v1', start: 107, frames: 102, cut: false, prompt: 'Next clip' },
  ]);
  splitBox(s, 0, 2, 39);
  assert.equal(s.boxes.length, 3);
  assert.equal(s.boxes[0].start, 0);
  assert.equal(s.boxes[1].start, s.boxes[0].frames);
  assert.ok(s.boxes[2].start >= s.boxes[1].start + s.boxes[1].frames);
  tracks.validate(s, (_, i) => model.visibleFrames(s, i));
});

test('applyTakeBoxPatch and importVideoBatch relink push colliding later clips when clip length grows', async () => {
  const s = tracksTimeline([
    { id: 'b1', track: 'v1', start: 0, frames: 48, exact: true, cut: true, imported: true, prompt: '' },
    { id: 'b2', track: 'v1', start: 48, frames: 107, cut: true, prompt: 'Later' },
  ]);
  applyTakeBoxPatch(s.boxes[0], { frames: 80, exact: true, imported: true }, s);
  assert.equal(s.boxes[1].start, 80);
  tracks.validate(s, (_, i) => model.visibleFrames(s, i));

  await importVideoBatch(
    [{ name: 'longer.mp4', type: 'video/mp4' }],
    {
      state: s,
      relinkIndex: 0,
      host: {
        async importVideo() {
          return { ok: true, frames: 120, width: 768, height: 448, entry: { source_name: 'longer.mp4' } };
        },
      },
    },
  );
  assert.equal(s.boxes[0].frames, 120);
  assert.equal(s.boxes[1].start, 120);
  tracks.validate(s, (_, i) => model.visibleFrames(s, i));
});

test('TrackEditor move, deleteSelected, and duplicate never trigger +5f fresh-snap overlaps', () => {
  // 1. Delete Clip 1 when Clip 2 is continuing (102f -> becomes first on track -> snaps to 107f)
  const ed1 = makeEditor(tracksTimeline([
    { id: 'b1', track: 'v1', start: 0, frames: 107, cut: true, prompt: 'One' },
    { id: 'b2', track: 'v1', start: 107, frames: 102, cut: false, prompt: 'Two' },
    { id: 'b3', track: 'v1', start: 209, frames: 102, cut: false, prompt: 'Three' },
  ]));
  try {
    ed1.select(0);
    assert.equal(ed1.trackEditor.deleteSelected({ lift: false }), true);
    assert.equal(ed1.state.boxes.length, 2);
    assert.equal(ed1.state.boxes[0].frames, 107);
    assert.equal(ed1.state.boxes[1].start, 107);
    tracks.validate(ed1.state, (_, i) => model.visibleFrames(ed1.state, i));
  } finally {
    ed1.destroy();
  }

  // 2. Move continuing Clip 2 left before Clip 1 (b2 becomes first -> 102 -> 107)
  const ed2 = makeEditor(tracksTimeline([
    { id: 'b1', track: 'v1', start: 0, frames: 107, cut: false, prompt: 'One' },
    { id: 'b2', track: 'v1', start: 107, frames: 102, cut: false, prompt: 'Two' },
    { id: 'b3', track: 'v1', start: 209, frames: 102, cut: false, prompt: 'Three' },
  ]));
  try {
    ed2.select(1);
    ed2.trackEditor.move(-1);
    tracks.validate(ed2.state, (_, i) => model.visibleFrames(ed2.state, i));
  } finally {
    ed2.destroy();
  }

  // 3. Duplicate continuing Clip 2 (102f) when a 102f gap exists before Clip 3 — copy becomes cut (107f)
  const ed3 = makeEditor(tracksTimeline([
    { id: 'b1', track: 'v1', start: 0, frames: 107, cut: true, prompt: 'One' },
    { id: 'b2', track: 'v1', start: 107, frames: 102, cut: false, prompt: 'Two' },
    { id: 'b3', track: 'v1', start: 311, frames: 107, cut: true, prompt: 'Three after 102f gap' },
  ]));
  try {
    ed3.select(1);
    ed3.trackEditor.duplicate();
    tracks.validate(ed3.state, (_, i) => model.visibleFrames(ed3.state, i));
  } finally {
    ed3.destroy();
  }
});

test('TimelineEditor detects pre-existing overlaps, shows Fix overlaps banner, and repairs them with Undo', () => {
  const ed = makeEditor(tracksTimeline([
    { id: 'b1', track: 'v1', start: 0, frames: 107, cut: true, prompt: 'One' },
    { id: 'b2', track: 'v1', start: 102, frames: 102, cut: false, prompt: 'Two' },
    { id: 'b3', track: 'v1', start: 204, frames: 102, cut: false, prompt: 'Three' },
  ]));
  try {
    ed.setStatus({ ok: false, error: 'H3 Timeline tracks: clips overlap on Video 1 (Clip 1 and Clip 2 overlap by 5 frames)' });

    const desc0 = model.describeBox(ed.state, 0, ed.connectedSets(), 39);
    const desc1 = model.describeBox(ed.state, 1, ed.connectedSets(), 39);
    assert.ok(desc0.problems.some((p) => /Overlaps Clip 2 on Video 1 by 5 frames/.test(p)));
    assert.ok(desc1.problems.some((p) => /Overlaps Clip 1 on Video 1 by 5 frames/.test(p)));

    assert.equal(ed.seamBannerEl.hidden, false, 'overlap repair banner is visible even when status.ok is false');
    assert.match(ed.seamBannerEl.textContent, /Clip 1 and Clip 2 overlap by 5 frames on Video 1/);
    const fixBtn = buttonNamed(ed.seamBannerEl, 'Fix overlaps');
    assert.ok(fixBtn, 'Fix overlaps CTA button exists');
    fixBtn.click();

    assert.deepEqual(ed.state.boxes.map((b) => b.start), [0, 107, 209]);
    tracks.validate(ed.state, (_, i) => model.visibleFrames(ed.state, i));
    assert.equal(ed.seamBannerEl.hidden, true);
  } finally {
    ed.destroy();
  }
});

test('BridgePanel, TakesPanel, ExpandedTimeline, and syncTakesEmpty show the real status error instead of Wait-to-catch-up', async () => {
  const errMsg = 'H3 Timeline tracks: clips overlap on Video 1 (Clip 12 and Clip 13 overlap by 5 frames)';
  const doc = tracksTimeline([
    { id: 'b1', track: 'v1', start: 0, frames: 107, cut: true, prompt: 'One' },
    { id: 'b2', track: 'v1', start: 102, frames: 107, cut: true, prompt: 'Two' },
  ]);
  const ed = makeEditor(doc);
  try {
    ed.select(1);
    ed.setStatus({ ok: false, error: errMsg });

    // BridgePanel must NOT tell the user to wait forever when status already returned an error
    const blocked = ed.bridges.blocked('edit');
    assert.equal(blocked, errMsg);
    assert.doesNotMatch(blocked, /catch up/i);

    // ExpandedTimeline._bridgeModeFor must surface the real error too
    const expBridge = ed.expandedTimeline._bridgeModeFor(1);
    assert.equal(expBridge.mode, null);
    assert.equal(expBridge.reason, errMsg);

    // Takes empty state shows the real error rather than "No takes yet"
    assert.match(ed.takesEmptyTitle.textContent, /status error/i);
    assert.equal(ed.takesEmptyBody.textContent, errMsg);

    // TakesPanel buttons show the real status error in `off` tooltip when status failed
    const stubEditor = {
      state: doc,
      selected: 1,
      stale: false,
      queuing: false,
      activeTab: 'takes',
      status: { ok: false, error: errMsg },
      host: { projectAttached: false, takes: async () => ({ ok: true, box: { in_use: null, takes: [] }, bridge: null }) },
      box() { return this.state.boxes[this.selected]; },
      statusOf() { return null; },
    };
    const takesPanel = new TakesPanel(stubEditor);
    takesPanel.list = {
      box: 'b2',
      found: {
        ok: true,
        box: {
          in_use: null,
          takes: [{ folder: 't1', created: '2026-12-25T10:00:00', seed: 1, usable: true, video: { filename: 'a.mp4' } }],
        },
        bridge: null,
      },
    };
    takesPanel.show();
    const useBtn = buttonNamed(takesPanel.boxSection.rowsEl, 'Use');
    assert.equal(useBtn.disabled, true);
    assert.equal(useBtn.title, errMsg);
    assert.doesNotMatch(useBtn.title, /catch up/i);
  } finally {
    ed.destroy();
  }
});

test('model.addBox in tracks mode places clip cleanly without overlap', () => {
  const s = tracksTimeline([
    { id: 'b1', track: 'v1', start: 0, frames: 107, cut: true, prompt: 'One' },
  ]);
  const idx = model.addBox(s, 39);
  assert.equal(idx, 1);
  assert.equal(s.boxes[1].track, 'v1');
  assert.equal(s.boxes[1].start, 107);
  tracks.validate(s, (_, i) => model.visibleFrames(s, i));
});

test('clearFlattenedClipEdits resolves overlap if flattened frames exceed prior visible length', () => {
  const ed = makeEditor(tracksTimeline([
    { id: 'b1', track: 'v1', start: 0, frames: 107, trim_out: 40, cut: true, prompt: 'One' },
    { id: 'b2', track: 'v1', start: 40, frames: 107, cut: true, prompt: 'Two' },
  ]));
  try {
    ed.clearFlattenedClipEdits('b1', { frames: 60 });
    assert.equal(ed.state.boxes[0].frames, 60);
    assert.equal(ed.state.boxes[1].start, 60);
    tracks.validate(ed.state, (_, i) => model.visibleFrames(ed.state, i));
  } finally {
    ed.destroy();
  }
});

test('ExpandedTimeline end-cap + Cut applies join to the live tracks state without overlap, and errors stay visible in hintEl', () => {
  const ed = makeEditor(tracksTimeline([
    { id: 'b1', track: 'v1', start: 0, frames: 107, cut: true, prompt: 'One' },
    { id: 'b2', track: 'v1', start: 107, frames: 102, cut: false, prompt: 'Two' },
  ]));
  try {
    ed.playheadFrame = 209;
    ed.expandedTimeline.setActive(true);
    const anchor = document.createElement('button');
    ed.expandedTimeline._openEndCapPopover(anchor);
    const cutBtn = findAll(ed.expandedTimeline.root, (n) => n.dataset?.addJoin === 'cut')[0];
    assert.ok(cutBtn, 'end-cap popover has + Cut button');
    cutBtn.click();

    assert.equal(ed.state.boxes.length, 3);
    assert.equal(ed.state.boxes[2].cut, true, 'join kind applies to the live cloned tracks state, not stale closure');
    assert.equal(ed.state.boxes[2].frames, 158);
    tracks.validate(ed.state, (_, i) => model.visibleFrames(ed.state, i));

    // When Expanded Timeline is active and an error arrives, hintEl must become visible to show it.
    ed.hintEl.hidden = true;
    ed.setStatus({ ok: false, error: 'Could not queue: H3 Timeline tracks: clips overlap on Video 1' });
    assert.equal(ed.hintEl.hidden, false);
    assert.match(ed.hintEl.textContent, /Could not queue/);
  } finally {
    ed.destroy();
  }
});

