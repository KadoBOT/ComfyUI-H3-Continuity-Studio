import assert from 'node:assert/strict';
import test from 'node:test';
import {buttonNamed, findAll, installDom} from './fake_dom.mjs';

installDom();

const canvasCalls = [];
function makeRecordingContext() {
  const ctx = new Proxy(function () {}, {
    get(target, key) {
      if (key === 'measureText') return text => ({width: String(text).length * 7});
      return (...args) => {
        canvasCalls.push({op: key, args, strokeStyle: ctx.strokeStyle, fillStyle: ctx.fillStyle});
        return ctx;
      };
    },
    set(target, key, value) {
      target[key] = value;
      canvasCalls.push({op: `set:${key}`, value});
      return true;
    },
  });
  return ctx;
}

const create = document.createElement;
document.createElement = tag => Object.assign(create(tag), {
  getContext: () => makeRecordingContext(),
  getBoundingClientRect: () => ({left: 0, top: 0, width: 320, height: 180}),
  focus() {},
  blur() {},
});
globalThis.window = {devicePixelRatio: 1};
globalThis.Image = class {
  set src(value) { this.url = value; }
};

const model = await import('../../web/h3c_timeline_model.mjs');
const maps = await import('../../web/h3c_scene_maps.mjs');
const {drawLayout} = await import('../../web/h3c_scene_map_draw.mjs');
const {SceneMapPage, SceneMapSection} = await import('../../web/h3c_scene_map_panel.mjs');
const {
  EYELINE_AXIS_STYLE_ID,
  analyzeClipContinuity,
  analyzeLayout,
  analyzeTimelineContinuity,
  applyCameraPresetToState,
  applyEyelineClauseToBox,
  buildCameraPreset,
  buildCanvasAxisGuide,
  computeAxisSide,
  insertEyelineClause,
  selectPrimarySubjects,
} = await import('../../web/h3c_eyeline_axis.mjs');

function makeLayout({
  width = 1600,
  height = 900,
  ax = 0.30,
  ay = 0.50,
  bx = 0.70,
  by = 0.50,
  camera = null,
  extraMarkers = [],
  aMeta = {},
  bMeta = {},
} = {}) {
  return {
    version: 1,
    width,
    height,
    scale: 1,
    legend: {show: true, position: 'bottom-left'},
    camera,
    markers: [
      {id: 'm1', x: ax, y: ay, label: 'STRAY', icon: 'person', entity: 'e1', ...aMeta},
      {id: 'm2', x: bx, y: by, label: 'OUTCAST', icon: 'paw', entity: 'e2', ...bMeta},
      ...extraMarkers,
    ],
  };
}

function makeState(boxes, {bridges = [], bible = true} = {}) {
  const doc = {
    version: 1,
    requires: ['scene-map-1', ...(bridges.length ? ['join-bridges-1'] : [])],
    prompt: '',
    boxes,
  };
  if (bible) {
    doc.bible = {
      entities: [
        {id: 'e1', kind: 'character', name: 'STRAY', pictures: [], description: '', looks: []},
        {id: 'e2', kind: 'character', name: 'OUTCAST', pictures: [], description: '', looks: []},
        {id: 'e3', kind: 'place', name: 'OVERPASS', pictures: [], description: '', looks: []},
      ],
    };
  }
  if (bridges.length) doc.bridges = bridges;
  return model.parseState(JSON.stringify(doc));
}

function boxWithMap(id, {
  cut = true,
  newScene = false,
  ax = 0.30,
  ay = 0.50,
  bx = 0.70,
  by = 0.50,
  camera = null,
  endCamera = null,
  cast = null,
  prompt = '[Shot 1] Wide standoff under the concrete overpass.',
  reverseMarkerOrder = false,
  extraMarkers = [],
} = {}) {
  let markers = [
    {id: 'm1', label: 'STRAY', icon: 'person', entity: 'e1'},
    {id: 'm2', label: 'OUTCAST', icon: 'paw', entity: 'e2'},
    ...extraMarkers,
  ];
  if (reverseMarkerOrder) markers = [...markers].reverse();
  const openingMarkers = {m1: [ax, ay], m2: [bx, by]};
  for (const extra of extraMarkers) {
    if (Array.isArray(extra.at)) openingMarkers[extra.id] = extra.at;
  }
  return {
    id,
    frames: 39,
    prompt,
    cut,
    ...(newScene ? {new_scene: true} : {}),
    ...(cast ? {cast} : {}),
    scene_map: {
      on: true,
      picture: {type: 'input', subfolder: 'maps', filename: 'yard.png'},
      width: 1600,
      height: 900,
      markers: markers.map(({at, ...rest}) => rest),
      camera: {fov: 55, height: 1.5, label: 'CAMERA', color: '#ffffff'},
      opening: {camera, markers: openingMarkers},
      end: {camera: endCamera, markers: {}},
    },
  };
}

test('computeAxisSide and analyzeLayout match Python 180° geometry and reciprocal eyelines', () => {
  const a = {x: 0.30, y: 0.50};
  const b = {x: 0.70, y: 0.50};
  assert.equal(computeAxisSide(a, b, {x: 0.50, y: 0.80}, 1600, 900).side, 1);
  assert.equal(computeAxisSide(a, b, {x: 0.50, y: 0.20}, 1600, 900).side, -1);
  assert.equal(computeAxisSide(a, b, {x: 0.50, y: 0.505}, 1600, 900).side, 0);
  assert.equal(computeAxisSide(a, a, {x: 0.50, y: 0.80}, 1600, 900).degenerate, true);

  const layout = makeLayout({ax: 0.40, bx: 0.60, camera: {x: 0.50, y: 0.86, tx: 0.50, ty: 0.50, fov: 55}});
  const cast = {'<Subject 1>': 'e1', '<Subject 2>': 'e2'};
  const got = analyzeLayout(layout, {cast, prompt: '<Subject 1> and <Subject 2> face off.'});

  assert.equal(got.axis.side, 1);
  assert.equal(got.framing_kind, 'two_shot');
  assert.equal(got.eyelines_reciprocal, true);
  assert.equal(got.subjects[0].screen_position, 'screen-left');
  assert.equal(got.subjects[1].screen_position, 'screen-right');
  assert.equal(got.subjects[0].eyeline, 'looking screen-right');
  assert.equal(got.subjects[1].eyeline, 'looking screen-left');
  assert.equal(got.subjects[0].clause, '<Subject 1> positioned screen-left facing screen-right toward <Subject 2>');
});

test('selectPrimarySubjects prioritizes characters over props and honors explicit pair overrides', () => {
  const layout = makeLayout({
    aMeta: {id: 'prop1', label: 'CRATE', icon: 'flag', entity: ''},
    bMeta: {id: 'char1', label: 'STRAY', icon: 'person', entity: 'e1'},
    extraMarkers: [{id: 'char2', x: 0.8, y: 0.4, label: 'OUTCAST', icon: 'paw', entity: 'e2'}],
  });
  const bible = {entities: [{id: 'e1', kind: 'character'}, {id: 'e2', kind: 'character'}]};
  const [mA, mB] = selectPrimarySubjects(layout, {bible});
  assert.deepEqual([mA.id, mB.id], ['char1', 'char2']);

  const [oA, oB] = selectPrimarySubjects(layout, {subjectAId: 'prop1', subjectBId: 'char2', bible});
  assert.deepEqual([oA.id, oB.id], ['prop1', 'char2']);
});

test('buildCameraPreset: Reverse OTS (35°), Two-Shot Master (90°), and Keep Safe 180° Side reflection', () => {
  const base = makeLayout({camera: {x: 0.50, y: 0.80, tx: 0.50, ty: 0.50, fov: 55}});
  const otsAB = buildCameraPreset(base, 'ots_a_to_b', {safeSide: 1});
  const otsBA = buildCameraPreset(otsAB.layout, 'reverse_ots', {safeSide: 1});

  assert.equal(otsAB.preset, 'ots_a_to_b');
  assert.equal(otsBA.preset, 'ots_b_to_a');

  const shotAB = analyzeLayout(otsAB.layout);
  const shotBA = analyzeLayout(otsBA.layout);
  assert.equal(shotAB.axis.side, 1);
  assert.equal(shotBA.axis.side, 1);
  assert.equal(shotAB.framing_kind, 'ots_a_to_b');
  assert.equal(shotBA.framing_kind, 'ots_b_to_a');
  // Across the OTS cut, B looks screen-left and A looks screen-right (at each other, not off the same edge!).
  assert.equal(shotAB.subjects[1].eyeline, 'looking screen-left');
  assert.equal(shotBA.subjects[0].eyeline, 'looking screen-right');

  const angleDeg = Math.atan2((otsAB.camera.y - 0.50) * 900, -((otsAB.camera.x - 0.30) * 1600)) * 180 / Math.PI;
  assert.ok(Math.abs(angleDeg - 35) < 0.05, `expected ~35° OTS angle, got ${angleDeg}`);

  // Two-Shot Master perpendicularity on diagonal axis
  const diag = makeLayout({ax: 0.32, ay: 0.38, bx: 0.66, by: 0.58});
  const master = buildCameraPreset(diag, 'two_shot_master', {safeSide: -1});
  const abx = (0.66 - 0.32) * 1600, aby = (0.58 - 0.38) * 900;
  const vx = (master.camera.tx - master.camera.x) * 1600, vy = (master.camera.ty - master.camera.y) * 900;
  const cosAngle = (abx * vx + aby * vy) / (Math.hypot(abx, aby) * Math.hypot(vx, vy));
  assert.ok(Math.abs(cosAngle) < 1e-4);

  // Keep Safe 180° Side reflection preserves distance & framing
  const crossed = makeLayout({camera: {x: 0.65, y: 0.25, tx: 0.35, ty: 0.48, fov: 50}});
  const before = analyzeLayout(crossed);
  const fixed = buildCameraPreset(crossed, 'keep_safe_side', {safeSide: 1});
  const after = analyzeLayout(fixed.layout);
  assert.equal(before.axis.side, -1);
  assert.equal(after.axis.side, 1);
  assert.ok(Math.abs(before.subjects[0].distance - after.subjects[0].distance) < 0.02);
  assert.ok(Math.abs(before.subjects[1].distance - after.subjects[1].distance) < 0.02);
  assert.ok(Math.abs(Math.abs(before.subjects[0].frustum_offset) - Math.abs(after.subjects[0].frustum_offset)) < 1e-3);
  assert.equal(buildCameraPreset(fixed.layout, 'keep_safe_side', {safeSide: 1}).changed, false);
});

test('analyzeTimelineContinuity flags unmotivated same-scene 180° crossings and respects new_scene / bridges', () => {
  const state = makeState([
    boxWithMap('c1', {cut: false, camera: {x: 0.50, y: 0.80, tx: 0.50, ty: 0.50}}),
    boxWithMap('c2', {cut: true, camera: {x: 0.78, y: 0.64, tx: 0.32, ty: 0.50}}),
    boxWithMap('c3', {cut: true, camera: {x: 0.78, y: 0.30, tx: 0.32, ty: 0.50}, reverseMarkerOrder: true}),
    boxWithMap('c4', {cut: true, newScene: true, camera: {x: 0.50, y: 0.22, tx: 0.50, ty: 0.50}}),
  ]);
  const res = analyzeTimelineContinuity(state);
  assert.equal(res[0].status, 'established');
  assert.equal(res[1].status, 'safe');
  assert.equal(res[1].axis_crossed, false);
  assert.equal(res[2].status, 'crossed');
  assert.equal(res[2].axis_crossed, true);
  assert.match(res[2].warning, /180° axis crossed from Clip 2/);
  assert.equal(res[3].status, 'established');
  assert.equal(res[3].axis_crossed, false);

  // Motivating 180° arc bridge excuses crossing
  const bridged = makeState(
    [
      boxWithMap('c1', {cut: false, camera: {x: 0.50, y: 0.80, tx: 0.50, ty: 0.50}}),
      boxWithMap('c2', {cut: true, camera: {x: 0.50, y: 0.20, tx: 0.50, ty: 0.50}}),
    ],
    {bridges: [{before: 'c2', mode: 'flf2va', frames: 37, seed: 7, prompt: 'Arc.', camera: {movement: '180° arc'}}]},
  );
  const bRes = analyzeClipContinuity(bridged, 1);
  assert.equal(bRes.status, 'motivated_crossing');
  assert.equal(bRes.axis_crossed, false);

  // Multi-track timeline isolates per-track 180° continuity
  const multiTrack = model.parseState(JSON.stringify({
    version: 1,
    requires: ['scene-map-1', 'timeline-tracks-1'],
    prompt: '',
    tracks: [
      {id: 'v1', type: 'video', name: 'Video 1'},
      {id: 'v2', type: 'video', name: 'Video 2'},
    ],
    boxes: [
      {...boxWithMap('v1_a', {cut: false, camera: {x: 0.50, y: 0.80, tx: 0.50, ty: 0.50}}), track: 'v1', start: 0},
      {...boxWithMap('v2_a', {cut: true, camera: {x: 0.50, y: 0.20, tx: 0.50, ty: 0.50}}), track: 'v2', start: 10},
      {...boxWithMap('v1_b', {cut: true, camera: {x: 0.50, y: 0.20, tx: 0.50, ty: 0.50}}), track: 'v1', start: 39},
    ],
  }));
  const mtRes = analyzeTimelineContinuity(multiTrack);
  assert.equal(mtRes[1].join, 'first');
  assert.equal(mtRes[1].axis_crossed, false);
  assert.equal(mtRes[2].reference_clip_index, 0);
  assert.equal(mtRes[2].axis_crossed, true);
});

test('insertEyelineClause and applyEyelineClauseToBox update both plain prompts and structured prompt_spec', () => {
  const structuredText = [
    'subject_definitions:',
    '<Subject 1> is a woman in @image17.',
    '',
    'detailed_description:',
    '[Shot 1] Medium booth shot.',
    '[Shot 2] Close reaction.',
    '',
    'overall_soundscape:',
    'Room tone.',
    '',
    'non_diegetic_music:',
    'N/A',
  ].join('\n');

  const c1 = 'Over <Subject 1> in the screen-left foreground, <Subject 2> positioned screen-right facing screen-left toward <Subject 1>.';
  const c2 = 'Over <Subject 2> in the screen-right foreground, <Subject 1> positioned screen-left facing screen-right toward <Subject 2>.';
  const once = insertEyelineClause(structuredText, c1);
  assert.ok(once.includes(`[Shot 1] Medium booth shot. ${c1}\n[Shot 2]`));
  assert.equal(insertEyelineClause(once, c1), once);
  const replaced = insertEyelineClause(once, c2);
  assert.ok(replaced.includes(c2));
  assert.ok(!replaced.includes(c1));

  // Structured `box.prompt_spec` update + recompile
  const state = makeState([boxWithMap('c1', {cut: false, camera: {x: 0.50, y: 0.80, tx: 0.50, ty: 0.50}})]);
  state.boxes[0].prompt_spec = {
    version: 1,
    mode: 'auto',
    shots: [{number: 1, composition: {framing_id: '', shot_size: 'medium shot', framing: 'Diner booth.'}}],
  };
  assert.equal(applyEyelineClauseToBox(state, 0, c1), true);
  assert.ok(state.boxes[0].prompt_spec.shots[0].composition.framing.includes(c1));
  assert.ok(state.boxes[0].prompt.includes(c1));
  assert.equal(applyEyelineClauseToBox(state, 0, c1), false);
});

test('drawLayout renders green dashed 180° axis when safe and amber warning pill when crossed', () => {
  const state = makeState([
    boxWithMap('c1', {cut: false, camera: {x: 0.50, y: 0.80, tx: 0.50, ty: 0.50}}),
    boxWithMap('c2', {cut: true, camera: {x: 0.50, y: 0.20, tx: 0.50, ty: 0.50}}),
  ]);
  const safeCont = analyzeClipContinuity(state, 0);
  const crossedCont = analyzeClipContinuity(state, 1);

  canvasCalls.length = 0;
  const ctx1 = makeRecordingContext();
  drawLayout(ctx1, maps.layoutFor(state, 0, 'opening'), 1600, 900, {
    editor: false,
    axis: buildCanvasAxisGuide(safeCont, {show: true}),
  });
  assert.ok(canvasCalls.some(call => call.op === 'set:strokeStyle' && call.value === 'rgba(34,197,94,0.92)'));
  assert.ok(canvasCalls.some(call => call.op === 'fillText' && call.args[0] === '180° AXIS'));

  canvasCalls.length = 0;
  const ctx2 = makeRecordingContext();
  drawLayout(ctx2, maps.layoutFor(state, 1, 'opening'), 1600, 900, {
    editor: false,
    axis: buildCanvasAxisGuide(crossedCont, {show: true}),
  });
  assert.ok(canvasCalls.some(call => call.op === 'set:strokeStyle' && call.value === 'rgba(245,158,11,0.95)'));
  assert.ok(canvasCalls.some(call => call.op === 'fillText' && call.args[0] === '180° AXIS CROSSED'));

  // Hidden when show=false
  canvasCalls.length = 0;
  drawLayout(ctx2, maps.layoutFor(state, 1, 'opening'), 1600, 900, {
    editor: false,
    axis: buildCanvasAxisGuide(crossedCont, {show: false}),
  });
  assert.ok(!canvasCalls.some(call => call.op === 'fillText' && String(call.args[0]).includes('180°')));
});

test('SceneMapSection and SceneMapPage mount isolated styles, XSS-safe labels, and undo-safe 1-click presets', () => {
  const state = makeState([
    boxWithMap('c1', {
      cut: false,
      camera: {x: 0.20, y: 0.62, tx: 0.65, ty: 0.50},
      cast: {'<Subject 1>': 'e1'},
      extraMarkers: [{id: 'm3', label: '<img src=x onerror=alert(1)>', icon: 'flag', at: [0.5, 0.2]}],
    }),
    boxWithMap('c2', {
      cut: true,
      camera: {x: 0.75, y: 0.25, tx: 0.30, ty: 0.50},
      cast: {'<Subject 1>': 'e1', '<Subject 2>': 'e2'},
      extraMarkers: [{id: 'm3', label: '<script>evil()</script>', icon: 'flag', at: [0.5, 0.2]}],
    }),
  ]);

  let commits = 0;
  const fakeEditor = {
    state,
    selected: 1,
    readOnly: [],
    box() { return this.state.boxes[this.selected]; },
    commit() { commits++; section.render(); page.refresh(this); },
    host: {
      api: {apiURL: p => p, fetchApi: async () => ({status: 200, json: async () => ({ok: true, video: {mode: 'ref2va', reason: ''}, stills: {}, images: []})})},
      read: () => JSON.stringify(state),
    },
  };

  const section = new SceneMapSection(fakeEditor);
  const pageRoot = document.createElement('div');
  const page = new SceneMapPage(pageRoot);
  section.render();
  page.refresh(fakeEditor);

  // Coexisting isolated stylesheets in document.head
  assert.ok(document.getElementById('h3csm-panel-style'));
  assert.ok(document.getElementById(EYELINE_AXIS_STYLE_ID));

  // XSS-safe rendering: hostile `<script>` tag stays literal text in `<option>`, never parsed into `<SCRIPT>` or `<IMG>` DOM nodes
  assert.equal(findAll(section.root, n => n.tagName === 'SCRIPT' || n.tagName === 'IMG').length, 0);
  assert.equal(findAll(page.root, n => n.tagName === 'SCRIPT' || n.tagName === 'IMG').length, 0);
  assert.ok(section.director.selectA.options.some(opt => opt.textContent === '<script>evil()</script>'));

  // Clip 2 initially crossed Clip 1's 180° axis -> amber warning badge active
  assert.equal(section.director.badge.textContent, '180° Axis Crossed');
  assert.equal(section.director.warningEl.hidden, false);
  assert.equal(section.director.keepSafeBtn.disabled, false);

  // 1-click "Keep Safe 180° Side" reflects camera onto safe side and commits for undo
  buttonNamed(section.director.root, 'Keep Safe 180° Side').click();
  assert.equal(commits, 1);
  assert.equal(section.director.badge.textContent, '180° Safe');
  assert.equal(section.director.warningEl.hidden, true);
  assert.equal(section.director.keepSafeBtn.disabled, true);

  // 1-click "Reverse OTS" on SceneMapPage places matching 35° reverse OTS on safe side and commits
  buttonNamed(page.director.root, 'Reverse OTS').click();
  assert.equal(commits, 2);
  assert.equal(analyzeClipContinuity(state, 1).axis_crossed, false);

  // 1-click "Two-Shot Master" frames both subjects perpendicularly and commits
  buttonNamed(page.director.root, 'Two-Shot Master').click();
  assert.equal(commits, 3);
  assert.equal(analyzeClipContinuity(state, 1).shot.framing_kind, 'two_shot');

  // 1-click "Insert Eyeline" appends CFG=1 positive clause into Clip 2's prompt and commits
  buttonNamed(section.director.root, 'Insert Eyeline').click();
  assert.equal(commits, 4);
  assert.match(state.boxes[1].prompt, /<Subject 1> positioned screen-left facing screen-right toward <Subject 2>/);

  // Read-only lock disables preset & insert buttons and blocks mutations
  fakeEditor.readOnly = ['rendering'];
  section.render();
  assert.equal(section.director.reverseOtsBtn.disabled, true);
  assert.equal(section.director.insertBtn.disabled, true);

  // End-tab camera preset when opening camera was initially null initializes cleanly
  const noCamState = makeState([boxWithMap('c1', {cut: false, camera: null})]);
  const endApplied = applyCameraPresetToState(noCamState, 0, 'end', 'two_shot_master');
  assert.equal(endApplied.changed, true);
  assert.ok(maps.resolve(noCamState, 0).end.camera !== null);
});

test('SceneMapPage preserves 180° axis overlay and resets CinematographyDirectorBar after canceling an axis-crossing drag', () => {
  const state = makeState([
    boxWithMap('c1', {
      cut: false,
      camera: {x: 0.20, y: 0.72, tx: 0.65, ty: 0.50},
      cast: {'<Subject 1>': 'e1', '<Subject 2>': 'e2'},
    }),
    boxWithMap('c2', {
      cut: true,
      // Safe side (same side of horizontal axis y=0.50 as Clip 1: y > 0.50)
      camera: {x: 0.75, y: 0.72, tx: 0.30, ty: 0.50},
      cast: {'<Subject 1>': 'e1', '<Subject 2>': 'e2'},
    }),
  ]);

  let commits = 0;
  const fakeEditor = {
    state,
    selected: 1,
    readOnly: [],
    box() { return this.state.boxes[this.selected]; },
    commit() { commits++; page.refresh(this); },
    host: {
      api: {apiURL: p => p, fetchApi: async () => ({status: 200, json: async () => ({images: []})})},
      read: () => JSON.stringify(state),
    },
  };

  const pageRoot = document.createElement('div');
  const page = new SceneMapPage(pageRoot);
  page.refresh(fakeEditor);

  assert.equal(page.director.badge.textContent, '180° Safe');
  assert.equal(page.director.warningEl.hidden, true);
  const initialLayoutRef = page.editor.layout;

  // Start dragging Clip 2's camera at (0.75 * 320 = 240, 0.72 * 180 = 129.6) across the 180° axis to y=0.20 (36)
  const press = (x, y) => ({button: 0, clientX: x, clientY: y, pointerId: 1, preventDefault() {}, stopPropagation() {}});
  page.editor.pointerDown(press(240, 129.6));
  assert.equal(page.editor.drag?.kind, 'camera');

  canvasCalls.length = 0;
  page.editor.pointerMove(press(240, 36));
  // Synchronous draw in node test (no rAF) updates director bar to crossed warning and draws crossed axis pill
  assert.equal(page.director.badge.textContent, '180° Axis Crossed');
  assert.equal(page.director.warningEl.hidden, false);
  assert.ok(canvasCalls.some(call => call.op === 'fillText' && String(call.args[0]) === '180° AXIS CROSSED'));

  // Cancel the drag with Escape -> director resets to safe, layout identity preserved, and 180° SAFE overlay still draws
  canvasCalls.length = 0;
  page.editor.keyDown({key: 'Escape', preventDefault() {}, stopPropagation() {}});
  assert.equal(page.editor.drag, null);
  assert.equal(page.editor.layout, initialLayoutRef, 'layout object identity must be preserved for WeakMap axis resolver');
  assert.equal(page.director.badge.textContent, '180° Safe');
  assert.equal(page.director.warningEl.hidden, true);
  assert.ok(canvasCalls.some(call => call.op === 'fillText' && String(call.args[0]) === '180° SAFE'),
    '180° axis overlay must remain attached and render after drag cancel');
  assert.equal(commits, 0);
});

