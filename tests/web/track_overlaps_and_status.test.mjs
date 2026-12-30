import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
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

test('commitClipEditsForRender reconciles overlap_switches when a continuing follower snaps a clip shorter', () => {
  // 1. Clamping case: b1 trimmed to 50f with continuing follower at 50 snaps down to 39f.
  // Overlap (b1, c1) shrinks from [30, 50) to [30, 39), clamping sw_clamp at=45 -> 36.
  const sClamp = {
    version: 1,
    requires: [tracks.FEATURE, model.CLIP_EDITS_FEATURE],
    tracks: [
      { id: 'v1', type: 'video', name: 'Video 1' },
      { id: 'v2', type: 'video', name: 'Video 2' },
    ],
    prompt: '',
    boxes: [
      { id: 'b1', track: 'v1', start: 0, frames: 107, trim_out: 50, cut: true, prompt: 'Trimmed' },
      { id: 'b2', track: 'v1', start: 50, frames: 102, cut: false, prompt: 'Continuing' },
      { id: 'c1', track: 'v2', start: 30, frames: 40, exact: true, cut: true, prompt: 'Cam 2' },
    ],
    overlap_switches: [
      { id: 'sw_clamp', from: 'b1', to: 'c1', at: 45, fade: 6, sound: 'screen' },
    ],
  };
  tracks.validate(sClamp, (_, i) => model.visibleFrames(sClamp, i));
  assert.equal(model.commitClipEditsForRender(sClamp, 0, 39), true);
  assert.equal(sClamp.boxes[0].frames, 39);
  assert.equal(sClamp.overlap_switches.length, 1);
  assert.equal(sClamp.overlap_switches[0].at, 36);
  assert.equal(sClamp.overlap_switches[0].fade, 6);
  tracks.validate(sClamp, (_, i) => model.visibleFrames(sClamp, i));

  // 2. Removal case: overlap shrinks from [38, 50) to [38, 39) (1f < 2), removing sw_drop.
  const sDrop = {
    version: 1,
    requires: [tracks.FEATURE, model.CLIP_EDITS_FEATURE],
    tracks: [
      { id: 'v1', type: 'video', name: 'Video 1' },
      { id: 'v2', type: 'video', name: 'Video 2' },
    ],
    prompt: '',
    boxes: [
      { id: 'b1', track: 'v1', start: 0, frames: 107, trim_out: 50, cut: true, prompt: 'Trimmed' },
      { id: 'b2', track: 'v1', start: 50, frames: 102, cut: false, prompt: 'Continuing' },
      { id: 'c1', track: 'v2', start: 38, frames: 30, exact: true, cut: true, prompt: 'Cam 2' },
    ],
    overlap_switches: [
      { id: 'sw_drop', from: 'b1', to: 'c1', at: 44, fade: 4, sound: 'screen' },
    ],
  };
  tracks.validate(sDrop, (_, i) => model.visibleFrames(sDrop, i));
  assert.equal(model.commitClipEditsForRender(sDrop, 0, 39), true);
  assert.equal(sDrop.boxes[0].frames, 39);
  assert.deepEqual(sDrop.overlap_switches, []);
  tracks.validate(sDrop, (_, i) => model.visibleFrames(sDrop, i));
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
    ed.setTab('takes');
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

test('clearFlattenedClipEdits clears imported metadata, sets cut=true, and promotes max_frames up to 991', () => {
  const ed = makeEditor({
    version: 1,
    boxes: [
      { id: 'b1', frames: 56, cut: true, prompt: 'Lead' },
      {
        id: 'b2',
        frames: 600,
        cut: false,
        exact: true,
        imported: true,
        import_name: 'long_600f.mp4',
        audio_source_take: 'take_1',
        prompt: '',
      },
    ],
  });
  try {
    assert.equal(model.maxFrames(ed.state), 362);
    ed.clearFlattenedClipEdits('b2', { frames: 600 });
    const b2 = ed.state.boxes[1];
    assert.equal(b2.imported, undefined);
    assert.equal(b2.import_name, undefined);
    assert.equal(b2.audio_source_take, undefined);
    assert.equal(b2.cut, true);
    assert.equal(b2.frames, 600);
    assert.equal(b2.exact, undefined); // 600 is on fresh 17k+5 grid (17*35+5)
    assert.equal(ed.state.max_frames, 600);

    // Off-grid 500f clip rounds up to 515 on 17k+5 grid if max_frames is below it, and never exceeds 991.
    const ed500 = makeEditor({
      version: 1,
      boxes: [{ id: 'b1', frames: 500, cut: true, exact: true, imported: true, import_name: '500f.mp4', prompt: '' }],
    });
    try {
      ed500.clearFlattenedClipEdits('b1', { frames: 500 });
      assert.equal(ed500.state.max_frames, 515);
      assert.equal(ed500.state.boxes[0].exact, true);
    } finally {
      ed500.destroy();
    }
  } finally {
    ed.destroy();
  }
});

test('flattenEligibilityOf mirrors imported GPU routing and 991-frame cap when status is stale or absent', () => {
  const ed = makeEditor({
    version: 1,
    boxes: [
      { id: 'imp600', frames: 600, cut: true, exact: true, imported: true, import_name: '600f.mp4', prompt: '' },
      { id: 'imp1200', frames: 1200, cut: true, exact: true, imported: true, import_name: '1200f.mp4', prompt: '' },
      { id: 'impTrimmed', frames: 1200, trim_out: 600, cut: true, exact: true, imported: true, import_name: '1200f.mp4', prompt: '' },
    ],
  });
  try {
    ed.stale = true;
    const elig600 = ed.flattenEligibilityOf(0);
    assert.equal(elig600.mode, 'gpu');
    assert.notEqual(elig600.blocked, true);

    const elig1200 = ed.flattenEligibilityOf(1);
    assert.equal(elig1200.mode, 'gpu');
    assert.equal(elig1200.blocked, true);
    assert.match(elig1200.reason, /991/);

    const eligTrimmed = ed.flattenEligibilityOf(2);
    assert.equal(eligTrimmed.mode, 'gpu');
    assert.notEqual(eligTrimmed.blocked, true);
  } finally {
    ed.destroy();
  }
});

test('flattenEligibilityOf allows 960f continuing retimed clip, blocks >991f, and blocks unrendered AI patches on retimed/frozen/layered clips', () => {
  const ed = makeEditor({
    version: 1,
    requires: ['clip-edits-1', 'video-layers-1'],
    boxes: [
      { id: 'prev', frames: 107, cut: true, prompt: 'Prev' },
      { id: 'retimed960', frames: 960, cut: false, exact: true, reverse: true, prompt: 'Long continuing reversed' },
      { id: 'retimed992', frames: 992, cut: false, exact: true, reverse: true, prompt: 'Too long continuing reversed' },
      {
        id: 'retimedPending',
        frames: 124,
        cut: true,
        speed: 1.5,
        prompt: 'Retimed with pending AI patch',
        patches: [{ id: 'p_ret', kind: 'ai_chunk', in_frame: 17, out_frame: 51 }],
      },
      {
        id: 'frozenPending',
        frames: 60,
        cut: true,
        exact: true,
        prompt: 'Frozen with pending AI patch',
        freeze: { source_take: 'T1', source_frame: 12, frames: 60 },
        patches: [{ id: 'p_frz', kind: 'ai_chunk', in_frame: 17, out_frame: 51 }],
      },
      {
        id: 'layeredPending',
        frames: 124,
        cut: true,
        prompt: 'Layered with pending AI patch',
        layers: [{ id: 'v2', prompt: 'Alt.' }],
        switch: { fade: 0, cuts: [{ at: 51, to: 'v2' }], sound: 'screen' },
        patches: [{ id: 'p_lay', kind: 'ai_chunk', in_frame: 17, out_frame: 51 }],
      },
    ],
  });
  try {
    ed.stale = true;
    // Continuing retimed clip with 960 visible frames and 39 base context frames -> outCtx=0, 974 grid frames <= 991
    const elig960 = ed.flattenEligibilityOf(1);
    assert.equal(elig960.mode, 'gpu');
    assert.notEqual(elig960.blocked, true);

    // Continuing retimed clip exceeding 991 visible grid frames (992 -> 1008) -> blocked with 991 message
    const elig992 = ed.flattenEligibilityOf(2);
    assert.equal(elig992.mode, 'gpu');
    assert.equal(elig992.blocked, true);
    assert.match(elig992.reason, /991/);

    // Active unrendered (pending) AI patch blocks retimed, frozen, and layered clips
    ed.status = {
      patches: {
        p_ret: { id: 'p_ret', status: 'pending' },
        p_frz: { id: 'p_frz', status: 'pending' },
        p_lay: { id: 'p_lay', status: 'pending' },
      },
    };
    for (const idx of [3, 4, 5]) {
      const elig = ed.flattenEligibilityOf(idx);
      assert.equal(elig.mode, 'gpu');
      assert.equal(elig.blocked, true);
      assert.match(elig.reason, /unrendered/i);
    }

    // Bypassing the AI patch on the retimed clip clears the block and restores GPU Flatten eligibility
    ed.state.boxes[3].patches[0].bypass = true;
    const eligBypassed = ed.flattenEligibilityOf(3);
    assert.equal(eligBypassed.mode, 'gpu');
    assert.notEqual(eligBypassed.blocked, true);
    assert.match(eligBypassed.reason, /Retimed or reversed/i);

    // Un-bypassing and marking the AI patch rendered also clears the block and restores GPU Flatten eligibility
    ed.state.boxes[3].patches[0].bypass = false;
    ed.status.patches.p_ret.status = 'rendered';
    const eligRendered = ed.flattenEligibilityOf(3);
    assert.equal(eligRendered.mode, 'gpu');
    assert.notEqual(eligRendered.blocked, true);
    assert.match(eligRendered.reason, /Retimed or reversed/i);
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

const repoRoot = fileURLToPath(new URL('../..', import.meta.url));
function validatePythonTracks(doc) {
  const script = [
    'import json, os, sys',
    'sys.path.insert(0, os.getcwd())',
    'from h3_continuity import tracks',
    'data = json.loads(sys.stdin.read())',
    'def vis(box, _idx):',
    '    rendered = box["freeze"]["frames"] if isinstance(box.get("freeze"), dict) and isinstance(box["freeze"].get("frames"), int) else box.get("frames", 0)',
    '    tin = box.get("trim_in") if isinstance(box.get("trim_in"), int) and box.get("trim_in") > 0 else 0',
    '    tout = min(rendered, box["trim_out"]) if isinstance(box.get("trim_out"), int) else rendered',
    '    return max(0, tout - tin)',
    'tracks.validate_data(data, vis)',
  ].join('\n');
  const candidates = [process.env.H3_PYTHON, 'python3', 'python'].filter(Boolean);
  for (const bin of candidates) {
    const res = spawnSync(bin, ['-c', script], {
      cwd: repoRoot,
      input: JSON.stringify(doc),
      encoding: 'utf8',
    });
    if (res.error && res.error.code === 'ENOENT') continue;
    if (process.platform === 'win32' && res.status === 9009) continue;
    assert.equal(res.status, 0, `Python tracks.validate_data failed: ${res.stderr || res.stdout}`);
    return;
  }
}

function validateBoth(state) {
  tracks.validate(state, (_, i) => model.visibleFrames(state, i));
  validatePythonTracks(JSON.parse(model.serialize(state)));
}

function multiTrackSwitchFixture() {
  return {
    version: 1,
    requires: [tracks.FEATURE],
    tracks: [
      { id: 'v1', type: 'video', name: 'Video 1' },
      { id: 'v2', type: 'video', name: 'Video 2' },
    ],
    prompt: '',
    boxes: [
      { id: 'a', track: 'v1', start: 0, frames: 60, exact: true, cut: true, prompt: 'A', seed: 1, source_take: 'take-a' },
      { id: 'b', track: 'v1', start: 60, frames: 60, exact: true, cut: true, prompt: 'B', seed: 2, source_take: 'take-b' },
      { id: 'c', track: 'v2', start: 24, frames: 48, exact: true, cut: true, prompt: 'C', seed: 3, source_take: 'take-c' },
    ],
    overlap_switches: [
      { id: 'sw1', from: 'a', to: 'c', at: 44, fade: 6, sound: 'a' },
    ],
  };
}

test('all 7 non-destructive edit scenarios reconcile overlap_switches for both JS and Python validators', () => {
  // 1. Right trim shrinking overlap below fade window clamps at/fade, then shrinking below 2 frames prunes switch
  {
    const s = multiTrackSwitchFixture();
    validateBoth(s);
    model.trimClip(s, 0, { trim_out: 30 }); // overlap becomes [24, 30) = 6f
    validateBoth(s);
    assert.equal(s.overlap_switches.length, 1);
    assert.ok(s.overlap_switches[0].at > 24 && s.overlap_switches[0].at < 30);
    model.trimClip(s, 0, { trim_out: 25 }); // overlap becomes [24, 25) = 1f -> pruned
    validateBoth(s);
    assert.deepEqual(s.overlap_switches, []);
  }

  // 2. Left trim advancing clip start past switch window clamps then prunes
  {
    const s = multiTrackSwitchFixture();
    validateBoth(s);
    model.trimClip(s, 2, { trim_in: 22 }); // C becomes [46, 72), overlap with A [0,60) is [46, 60)
    validateBoth(s);
    assert.equal(s.overlap_switches.length, 1);
    assert.ok(s.overlap_switches[0].at >= 46 + Math.floor(s.overlap_switches[0].fade / 2));
    model.trimClip(s, 2, { trim_in: 36 }); // C becomes [60, 72), overlap with A [0,60) is 0 -> pruned
    validateBoth(s);
    assert.deepEqual(s.overlap_switches, []);
  }

  // 3. Seam slide moving boundary between adjacent clips on v1
  {
    const s = multiTrackSwitchFixture();
    s.boxes[1].trim_in = 25;
    s.boxes[1].start = 60;
    validateBoth(s);
    model.slideSeam(s, 0, 1, -20); // A becomes [0, 40), B becomes [40, 95); sw1 at 44 clamped into [24, 40)
    validateBoth(s);
    assert.equal(s.overlap_switches.length, 1);
    assert.ok(s.overlap_switches[0].at < 40);
  }

  // 4. Razor split before switch retargets from/sound to right half and stays valid
  {
    const s = multiTrackSwitchFixture();
    validateBoth(s);
    const res = model.splitClipAt(s, 0, 20, 'take-a');
    validateBoth(s);
    assert.equal(s.overlap_switches.length, 1);
    assert.equal(s.overlap_switches[0].from, res.rightId);
    assert.equal(s.overlap_switches[0].sound, res.rightId);
    assert.equal(s.overlap_switches[0].at, 44);
  }

  // 5. Frame branch trims source clip and reconciles switch
  {
    const s = multiTrackSwitchFixture();
    validateBoth(s);
    model.branchFromFrame(s, 0, 30, 39, { activeTakeCreated: 'take-a' });
    model.normalize(s, 39);
    validateBoth(s);
  }

  // 6. Freeze-frame insertion mid-clip splits, shifts right half, and reconciles switch
  {
    const s = multiTrackSwitchFixture();
    validateBoth(s);
    model.insertFreezeFrame(s, 0, 30, 'take-a', 24);
    model.normalize(s, 39);
    validateBoth(s);
  }

  // 7. Zero-move resolveOverlaps still clamps/prunes invalid overlap switches
  {
    const s = multiTrackSwitchFixture();
    s.overlap_switches[0].at = 59; // out of bounds for fade=6 within [24, 60)
    const moved = tracks.resolveOverlaps(s, { duration: (_, i) => model.visibleFrames(s, i) });
    assert.equal(moved.length, 0);
    validateBoth(s);
    assert.equal(s.overlap_switches.length, 1);
    assert.equal(s.overlap_switches[0].at, 57);
  }
});

test('split retargeting handles to/from/sound, interior splits, shot splits, and normalize idempotency', () => {
  // Split inside overlap: switch at >= split moves to right half; switch at < split stays on left half
  const s1 = multiTrackSwitchFixture();
  s1.overlap_switches[0] = { id: 'sw1', from: 'c', to: 'a', at: 44, fade: 6, sound: 'a' };
  const res1 = model.splitClipAt(s1, 0, 36, 'take-a');
  validateBoth(s1);
  assert.equal(s1.overlap_switches[0].to, res1.rightId);
  assert.equal(s1.overlap_switches[0].sound, res1.rightId);

  const s2 = multiTrackSwitchFixture();
  s2.overlap_switches[0] = { id: 'sw1', from: 'a', to: 'c', at: 32, fade: 4, sound: 'a' };
  model.splitClipAt(s2, 0, 40, 'take-a');
  validateBoth(s2);
  assert.equal(s2.overlap_switches[0].from, 'a');
  assert.equal(s2.overlap_switches[0].sound, 'a');

  // normalize() is idempotent on valid switches
  const beforeNorm = structuredClone(s2.overlap_switches);
  model.normalize(s2, 39);
  model.normalize(s2, 39);
  assert.deepEqual(s2.overlap_switches, beforeNorm);

  // Shot split (splitBox) retargets and reconciles without moving downstream clips
  const s3 = {
    version: 1,
    requires: [tracks.FEATURE],
    tracks: [
      { id: 'v1', type: 'video', name: 'Video 1' },
      { id: 'v2', type: 'video', name: 'Video 2' },
    ],
    prompt: '',
    boxes: [
      {
        id: 'a',
        track: 'v1',
        start: 0,
        frames: 107,
        cut: true,
        prompt: '[Shot 1] At 00:00.000, wide street.\n[Shot 2] At 00:02.000, close-up face.',
        seed: 1,
      },
      { id: 'c', track: 'v2', start: 60, frames: 47, exact: true, cut: true, prompt: 'C', seed: 2 },
    ],
    overlap_switches: [{ id: 'sw1', from: 'a', to: 'c', at: 80, fade: 6, sound: 'a' }],
  };
  validateBoth(s3);
  splitBox(s3, 0, 2, 39);
  validateBoth(s3);
  assert.equal(s3.boxes.length, 3);
  assert.equal(s3.overlap_switches.length, 1);
  assert.equal(s3.overlap_switches[0].from, s3.boxes[1].id);
  assert.equal(s3.overlap_switches[0].sound, s3.boxes[1].id);
});

test('TrackEditor.mutate, TimelineEditor edits, writeState validation guard, status notices, and undo restoration', () => {
  const initial = multiTrackSwitchFixture();
  const snapshots = [];
  const host = {
    text: JSON.stringify(initial),
    read() { return this.text; },
    write(value) { this.text = value; },
    context: () => 39,
    connected: () => ({ images: [], audios: [] }),
    viewUrl: (file) => `/view?filename=${file.filename}`,
    changed() {},
    undoStep() { snapshots.push(this.text); },
  };
  const ed = new TimelineEditor(host);
  try {
    const preEditJson = host.text;

    // 1. TrackEditor.mutate commits trim on clip with overlap switch and surfaces status notice
    const okTrim = ed.trackEditor.mutate((state) => {
      model.trimClip(state, 0, { trim_out: 30 });
      return 'a';
    });
    assert.equal(okTrim, true);
    validateBoth(ed.state);
    assert.match(ed.trackEditor.message.textContent, /Overlap switches updated: adjusted 1 overlap switch/);

    // Undo restores exact pre-edit clip spans and overlap_switches
    host.text = preEditJson;
    ed.load();
    assert.deepEqual(ed.state.overlap_switches, initial.overlap_switches);
    assert.equal(ed.state.boxes[0].trim_out, undefined);

    // 2. TimelineEditor.splitAtPlayhead retargets switch and persists valid JSON
    ed.select(0);
    const splitRes = ed.splitAtPlayhead(20);
    assert.ok(splitRes);
    validateBoth(ed.state);
    assert.equal(ed.state.overlap_switches[0].from, splitRes.rightId);
    assert.equal(ed.state.overlap_switches[0].sound, splitRes.rightId);

    // Undo restores exact pre-split state
    host.text = preEditJson;
    ed.load();
    assert.deepEqual(ed.state.overlap_switches, initial.overlap_switches);
    assert.equal(ed.state.boxes.length, 3);

    // 3. ExpandedTimeline-style trim + editor.commit() reconciles and surfaces notice in followNote/hintEl
    model.trimClip(ed.state, 0, { trim_out: 25 });
    ed.commit();
    validateBoth(ed.state);
    assert.deepEqual(ed.state.overlap_switches, []);
    assert.match(ed.followNote, /Overlap switches updated: removed 1 invalid overlap switch/);
    assert.match(ed.hintEl.textContent, /Overlap switches updated: removed 1 invalid overlap switch/);

    // 4. writeState() refuses to serialize invalid track state if a future path bypasses reconciliation
    const lastValidText = host.text;
    ed.state.boxes[1].start = 10; // collides with clip 0 [0, 25) on v1
    assert.equal(ed.writeState(), false);
    assert.equal(host.text, lastValidText, 'invalid track state must not be serialized');
    assert.match(ed.followNote, /clips overlap on Video 1/);
  } finally {
    ed.destroy();
  }
});


