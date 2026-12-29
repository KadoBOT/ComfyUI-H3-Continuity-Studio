import test from 'node:test';
import assert from 'node:assert/strict';

import { installDom, findAll, buttonNamed } from '../web/fake_dom.mjs';
import {
  MEMORY_MODES,
  MEMORY_MODE_MAP,
  renderMemoryModeDiagram,
  applicableMemoryModes,
  applyMemoryConnection,
  buildMemoryDiagramRow,
  buildMemoryConnectPopover,
  fitSvgPillLabel,
  measureSvgPillWidth,
} from '../../web/h3c_visual_memory_diagrams.mjs';

function makeTimeline(overrides = {}) {
  return {
    version: 1,
    boxes: [
      { id: 'c1', frames: 100, cut: true, memory: 'off', schedule: { entities: ['e1'], place: 'p1' } },
      { id: 'c2', frames: 80, cut: false, memory: 'scene', schedule: { entities: ['e1', 'e2'], place: 'p1' } },
      { id: 'c3', frames: 90, cut: true, memory: 'scene', schedule: { entities: ['e1'], place: 'p1' } },
      { id: 'c4', frames: 72, cut: true, new_scene: true, memory: 'cast', schedule: { entities: ['e1'], place: 'p2' } },
    ],
    bible: {
      entities: [
        { id: 'e1', name: 'Kira', kind: 'character', pins: [] },
        { id: 'e2', name: 'Jett', kind: 'character', pins: [] },
        { id: 'p1', name: 'Mirror Causeway', kind: 'place', pins: [] },
        { id: 'p2', name: 'Control Deck', kind: 'place', pins: [] },
      ],
    },
    ...overrides,
  };
}

test('MEMORY_MODES exposes all 5 modes with plain-English copy and Studio accents', () => {
  assert.deepEqual(
    MEMORY_MODES.map((m) => m.id),
    ['scene', 'scene_tail', 'cast', 'selected', 'off'],
  );
  for (const entry of MEMORY_MODES) {
    assert.equal(MEMORY_MODE_MAP[entry.id], entry);
    assert.ok(entry.title.length > 0);
    assert.ok(entry.shortTitle.length > 0);
    assert.ok(entry.accent.startsWith('#'));
    assert.ok(entry.summary.length > 10);
  }
});

test('renderMemoryModeDiagram builds distinct SVG schematics for every mode', () => {
  installDom();
  const signatures = new Set();
  for (const mode of ['scene', 'scene_tail', 'cast', 'selected', 'off']) {
    const svg = renderMemoryModeDiagram(mode, { width: 96, height: 36 });
    assert.equal(svg.tagName, 'SVG');
    assert.equal(svg.getAttribute('width'), '96');
    assert.equal(svg.getAttribute('height'), '36');
    assert.equal(svg.getAttribute('viewBox'), '0 0 96 36');
    assert.equal(svg.getAttribute('data-memory-diagram'), mode);
    const shapes = findAll(svg, (n) => ['RECT', 'PATH', 'LINE', 'CIRCLE'].includes(n.tagName));
    assert.ok(shapes.length >= 4, `expected rich vector schematic for ${mode}, got ${shapes.length}`);
    const sig = shapes.map((s) => `${s.tagName}:${s.getAttribute('d') ?? s.getAttribute('x') ?? s.getAttribute('cx') ?? s.getAttribute('x1')}`).join('|');
    signatures.add(sig);
  }
  assert.equal(signatures.size, 5, 'all 5 memory modes must render distinct schematics');
});

test('applicableMemoryModes enforces adjacency, scene boundaries, tracks, and cast entity matching', () => {
  const state = makeTimeline();

  // 1) Non-adjacent same-scene: c1 (0) -> c3 (2)
  const nonAdj = applicableMemoryModes(state, 0, 2);
  const byId = Object.fromEntries(nonAdj.map((o) => [o.id, o]));
  assert.equal(byId.selected.applicable, true);
  assert.equal(byId.selected.recommended, true);
  assert.equal(byId.scene.applicable, true);
  assert.equal(byId.scene_tail.applicable, false);
  assert.equal(byId.scene_tail.disabled, true);
  assert.equal(byId.scene_tail.reason, 'Adjacent clip only');
  assert.equal(byId.cast.applicable, true);
  assert.deepEqual(byId.cast.sharedEntities.map((e) => e.name), ['Kira', 'Mirror Causeway']);

  // 2) Adjacent across new_scene boundary: c3 (2) -> c4 (3, new_scene: true)
  const acrossScene = applicableMemoryModes(state, 2, 3);
  const acrossById = Object.fromEntries(acrossScene.map((o) => [o.id, o]));
  assert.equal(acrossById.scene.disabled, true);
  assert.equal(acrossById.scene.reason, 'Same scene only');
  assert.equal(acrossById.scene_tail.disabled, true);
  assert.equal(acrossById.scene_tail.reason, 'Same scene only');
  assert.equal(acrossById.cast.applicable, true);
  assert.equal(acrossById.cast.recommended, true);
  assert.equal(acrossById.selected.applicable, true);

  // 3) Adjacent same-scene without bible: c1 (0) -> c2 (1)
  const noBible = makeTimeline({ bible: null });
  const adj = applicableMemoryModes(noBible, 0, 1);
  const adjById = Object.fromEntries(adj.map((o) => [o.id, o]));
  assert.equal(adjById.scene_tail.applicable, true);
  assert.equal(adjById.scene_tail.recommended, true);
  assert.equal(adjById.scene.applicable, true);
  assert.match(adjById.cast.detail, /No Cast bible yet/i);

  // 4) Multi-track: clips on different video tracks cannot use scene, scene_tail, or cast
  const multiTrack = {
    version: 1,
    requires: ['timeline-tracks-1'],
    tracks: [
      { id: 'v1', name: 'V1', type: 'video' },
      { id: 'v2', name: 'V2', type: 'video' },
    ],
    boxes: [
      { id: 'a', track: 'v1', start: 0, frames: 60, cut: true, memory: 'off' },
      { id: 'b', track: 'v2', start: 60, frames: 60, cut: true, memory: 'off' },
    ],
  };
  const crossTrack = Object.fromEntries(applicableMemoryModes(multiTrack, 0, 1).map((o) => [o.id, o]));
  assert.equal(crossTrack.scene.disabled, true);
  assert.equal(crossTrack.scene_tail.disabled, true);
  assert.equal(crossTrack.cast.disabled, true);
  assert.equal(crossTrack.cast.applicable, false);
  assert.equal(crossTrack.cast.reason, 'Same track only');
  assert.equal(crossTrack.selected.applicable, true);
  assert.throws(
    () => applyMemoryConnection(multiTrack, { earlierIdx: 0, laterIdx: 1, mode: 'cast' }),
    /Same track only/,
  );

  // 5) Multi-track out-of-order flat indices on the same track compare chronological start
  const outOfOrder = {
    version: 1,
    requires: ['timeline-tracks-1'],
    tracks: [{ id: 'v1', name: 'V1', type: 'video' }],
    bible: { entities: [{ id: 'e1', kind: 'character', name: 'Mara' }] },
    boxes: [
      { id: 'late', track: 'v1', start: 60, frames: 60, cut: true, memory: 'off', schedule: { entities: ['e1'], place: null } },
      { id: 'early', track: 'v1', start: 0, frames: 60, cut: true, memory: 'off', schedule: { entities: ['e1'], place: null } },
    ],
  };
  // index 1 (start 0) precedes index 0 (start 60) chronologically, while 0 -> 1 is backwards
  assert.deepEqual(applicableMemoryModes(outOfOrder, 0, 1), []);
  const chronoOpts = Object.fromEntries(applicableMemoryModes(outOfOrder, 1, 0).map((o) => [o.id, o]));
  assert.equal(chronoOpts.cast.applicable, true);
  assert.equal(chronoOpts.scene_tail.applicable, true);
  const chronoRes = applyMemoryConnection(outOfOrder, { earlierIdx: 1, laterIdx: 0, mode: 'cast', frame: 12, pinEntityId: 'e1' });
  assert.equal(chronoRes.earlierId, 'early');
  assert.equal(chronoRes.laterId, 'late');
  assert.deepEqual(outOfOrder.bible.entities[0].pins, [{ box: 'early', frame: 12 }]);

  // Invalid index pairs return empty list
  assert.deepEqual(applicableMemoryModes(state, 2, 1), []);
  assert.deepEqual(applicableMemoryModes(state, 1, 1), []);
});

test('applyMemoryConnection mutates selected/cast/scene/scene_tail/off cleanly and preserves other pins', () => {
  const state = makeTimeline();
  state.boxes[2].memories = [{ box: 'c2', frame: 10, label: 'neon sign' }];

  // Pinned moment clamps frame to [0, earlierBox.frames - 1] and preserves existing pin on c2
  const res1 = applyMemoryConnection(state, {
    earlierIdx: 0,
    laterIdx: 2,
    mode: 'selected',
    frame: 999,
    label: '  red jacket  ',
  });
  assert.equal(res1.mode, 'selected');
  assert.equal(res1.frame, 99);
  assert.equal(res1.label, 'red jacket');
  assert.equal(state.boxes[2].memory, 'selected');
  assert.deepEqual(state.boxes[2].memories, [
    { box: 'c2', frame: 10, label: 'neon sign' },
    { box: 'c1', frame: 99, label: 'red jacket' },
  ]);

  // Updating an existing pin for c1 updates in place (no duplicate)
  applyMemoryConnection(state, {
    earlierIdx: 0,
    laterIdx: 2,
    mode: 'selected',
    frame: -5,
    label: 'opening frame',
  });
  assert.deepEqual(state.boxes[2].memories, [
    { box: 'c2', frame: 10, label: 'neon sign' },
    { box: 'c1', frame: 0, label: 'opening frame' },
  ]);

  // Max 3 pinned memories enforced when adding a 4th distinct source
  state.boxes[3].memories = [
    { box: 'x1', frame: 0, label: 'a' },
    { box: 'x2', frame: 1, label: 'b' },
    { box: 'x3', frame: 2, label: 'c' },
  ];
  applyMemoryConnection(state, { earlierIdx: 0, laterIdx: 3, mode: 'selected', frame: 24, label: 'fourth' });
  assert.equal(state.boxes[3].memories.length, 3);
  assert.deepEqual(state.boxes[3].memories.map((m) => m.box), ['x2', 'x3', 'c1']);

  // Cast connection with optional entity pin
  const resCast = applyMemoryConnection(state, {
    earlierIdx: 0,
    laterIdx: 3,
    mode: 'cast',
    frame: 42,
    pinEntityId: 'e1',
  });
  assert.equal(state.boxes[3].memory, 'cast');
  assert.equal(resCast.pinEntityId, 'e1');
  assert.equal(resCast.frame, 42);
  assert.deepEqual(state.bible.entities[0].pins, [{ box: 'c1', frame: 42 }]);

  // Updating same entity pin on same clip updates in place
  applyMemoryConnection(state, { earlierIdx: 0, laterIdx: 3, mode: 'cast', frame: 60, pinEntityId: 'e1' });
  assert.deepEqual(state.bible.entities[0].pins, [{ box: 'c1', frame: 60 }]);

  // Scene tail on adjacent same-scene clips works; non-adjacent throws
  applyMemoryConnection(state, { earlierIdx: 1, laterIdx: 2, mode: 'scene_tail' });
  assert.equal(state.boxes[2].memory, 'scene_tail');
  assert.throws(() => applyMemoryConnection(state, { earlierIdx: 0, laterIdx: 2, mode: 'scene_tail' }), /Adjacent clip only/);

  // Scene across new_scene boundary throws
  assert.throws(() => applyMemoryConnection(state, { earlierIdx: 2, laterIdx: 3, mode: 'scene' }), /Same scene only/);

  // Off always works
  applyMemoryConnection(state, { earlierIdx: 0, laterIdx: 2, mode: 'off' });
  assert.equal(state.boxes[2].memory, 'off');
});

test('buildMemoryDiagramRow creates reusable button with SVG diagram, badge, and click handler', () => {
  installDom();
  let clickedMode = null;
  const row = buildMemoryDiagramRow('selected', {
    active: true,
    recommended: true,
    compact: true,
    onClick: (_, mode) => { clickedMode = mode; },
  });
  assert.equal(row.tagName, 'BUTTON');
  assert.equal(row.dataset.memoryMode, 'selected');
  assert.equal(row.getAttribute('aria-pressed'), 'true');
  assert.ok(row.classList.contains('is-active'));
  assert.ok(row.classList.contains('is-compact'));
  const svgs = findAll(row, (n) => n.tagName === 'SVG');
  assert.equal(svgs.length, 1);
  assert.equal(svgs[0].getAttribute('data-memory-diagram'), 'selected');
  row.click();
  assert.equal(clickedMode, 'selected');

  // Disabled row blocks click and shows reason
  let disabledClicked = false;
  const disabledRow = buildMemoryDiagramRow('scene_tail', {
    disabled: true,
    reason: 'Adjacent clip only',
    onClick: () => { disabledClicked = true; },
  });
  assert.equal(disabledRow.disabled, true);
  assert.match(disabledRow.textContent, /Adjacent clip only/);
  disabledRow.click();
  assert.equal(disabledClicked, false);
});

test('buildMemoryConnectPopover renders mode cards, frame presets, cast pin flow, and Escape cancellation', () => {
  installDom();
  const container = document.createElement('div');
  const state = makeTimeline();

  // 1) Non-adjacent link auto-expands Pinned moment subpanel and supports presets + Link memory
  let applied = null;
  const { element } = buildMemoryConnectPopover({
    state,
    earlierIdx: 0,
    laterIdx: 2,
    anchorRect: { left: 1100, top: 720, bottom: 750 },
    container,
    getThumbUrl: (idx) => `https://example.test/clip_${idx + 1}.png`,
    onApply: (payload) => { applied = payload; },
  });

  assert.equal(element.parentNode, container);
  assert.match(element.textContent, /Clip 3 remembers Clip 1/);
  // Clamped inside default 1200x800 container
  assert.ok(parseInt(element.style.left, 10) <= 1200 - 344 - 8);
  assert.ok(parseInt(element.style.top, 10) <= 800 - 340 - 8);

  const thumbs = findAll(element, (n) => n.tagName === 'IMG');
  assert.equal(thumbs.length, 2);

  // Selected subpanel is visible by default for non-adjacent links
  const selSub = findAll(element, (n) => n.dataset.subpanel === 'selected')[0];
  assert.equal(selSub.hidden, false);

  // Click End preset -> sets frame to 99 (earlierBox.frames - 1)
  buttonNamed(element, 'End').click();
  const labelInput = findAll(element, (n) => n.tagName === 'INPUT' && n.type === 'text')[0];
  labelInput.value = 'mirror hallway';
  buttonNamed(element, 'Link memory').click();

  assert.deepEqual(applied, {
    earlierIdx: 0,
    laterIdx: 2,
    mode: 'selected',
    frame: 99,
    label: 'mirror hallway',
    pinEntityId: null,
  });
  assert.equal(element.parentNode, null, 'popover removes itself after apply');

  // 2) Clicking scene_tail on adjacent same-scene clips applies immediately
  let appliedAdj = null;
  const pop2 = buildMemoryConnectPopover({
    state: makeTimeline({ bible: null }),
    earlierIdx: 1,
    laterIdx: 2,
    container,
    onApply: (payload) => { appliedAdj = payload; },
  });
  const tailBtn = findAll(pop2.element, (n) => n.tagName === 'BUTTON' && n.dataset.memoryMode === 'scene_tail')[0];
  tailBtn.click();
  assert.equal(appliedAdj.mode, 'scene_tail');
  assert.equal(pop2.element.parentNode, null);

  // 3) Cast subpanel when bible entities exist allows pinning a shared entity
  let appliedCast = null;
  const popCast = buildMemoryConnectPopover({
    state,
    earlierIdx: 0,
    laterIdx: 3,
    container,
    onApply: (payload) => { appliedCast = payload; },
  });
  const castBtn = findAll(popCast.element, (n) => n.tagName === 'BUTTON' && n.dataset.memoryMode === 'cast')[0];
  castBtn.click();
  const castSub = findAll(popCast.element, (n) => n.dataset.subpanel === 'cast')[0];
  assert.equal(castSub.hidden, false);
  const castSel = findAll(castSub, (n) => n.tagName === 'SELECT')[0];
  assert.equal(castSel.value, 'e1', 'single shared cast entity should be preselected');
  buttonNamed(popCast.element, 'Link Cast memory').click();
  assert.deepEqual(appliedCast, {
    earlierIdx: 0,
    laterIdx: 3,
    mode: 'cast',
    frame: 95,
    label: '',
    pinEntityId: 'e1',
  });
  assert.equal(popCast.element.parentNode, null);

  // 4) Escape cancels and removes popover
  let cancelled = false;
  const pop3 = buildMemoryConnectPopover({
    state,
    earlierIdx: 0,
    laterIdx: 2,
    container,
    onCancel: () => { cancelled = true; },
  });
  pop3.element.dispatchEvent({ type: 'keydown', key: 'Escape', preventDefault() {}, stopPropagation() {} });
  assert.equal(cancelled, true);
  assert.equal(pop3.element.parentNode, null);
});

test('fitSvgPillLabel and measureSvgPillWidth prevent truncation glitches and pill overflow', () => {
  assert.equal(fitSvgPillLabel('Scene · Clip 1', 28), 'Scene · Clip 1');
  const wide = '← Cast memory · Clip 12 (Upper Mirror Causeway)';
  const fitted = fitSvgPillLabel(wide, 28);
  assert.ok(fitted.endsWith('…'));
  assert.ok(fitted.length <= 28);

  const narrowW = measureSvgPillWidth('Scene', { minWidth: 54, maxWidth: 220, fontSize: 10, padX: 10 });
  const fittedW = measureSvgPillWidth(fitted, { minWidth: 54, maxWidth: 220, fontSize: 10, padX: 10 });
  const wideCapsW = measureSvgPillWidth('WWWWMMMM 1234', { minWidth: 54, maxWidth: 300, fontSize: 10, padX: 10 });
  const narrowCharsW = measureSvgPillWidth('iiiillll 1234', { minWidth: 54, maxWidth: 300, fontSize: 10, padX: 10 });

  assert.ok(narrowW >= 54);
  assert.ok(fittedW > narrowW);
  assert.ok(fittedW <= 220);
  assert.ok(wideCapsW > narrowCharsW + 30, 'wide uppercase letters must measure noticeably wider than narrow glyphs');
});
