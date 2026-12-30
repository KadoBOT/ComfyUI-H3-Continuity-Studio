import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { buttonNamed, findAll, installDom } from './fake_dom.mjs';

installDom();
const element = Object.getPrototypeOf(document.createElement('div'));
element.getBoundingClientRect ??= () => ({ left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100 });
if (!('validity' in element)) Object.defineProperty(element, 'validity', { get: () => ({ valid: true }) });
element.querySelectorAll ??= () => [];
element.querySelector ??= () => null;
element.setCustomValidity ??= () => {};
element.pause ??= () => {};
element.load ??= () => {};
element.play ??= () => Promise.resolve();
element.focus ??= function focus() { document.activeElement = this; };

// Install a real W3C-ordered window -> document -> target capture/bubble dispatcher for modal shortcut isolation tests.
function ensureWindowAndBody() {
  if (!document.body) {
    document.body = document.createElement('body');
  }
  const docCap = new Map();
  const docBub = new Map();
  document.addEventListener = (type, fn, capture = false) => {
    const store = capture ? docCap : docBub;
    if (!store.has(type)) store.set(type, []);
    store.get(type).push(fn);
  };
  document.removeEventListener = (type, fn, capture = false) => {
    const store = capture ? docCap : docBub;
    store.set(type, (store.get(type) ?? []).filter((f) => f !== fn));
  };
  document._captureCount = (type) => (docCap.get(type) ?? []).length;

  const winCap = new Map();
  const winBub = new Map();
  globalThis.window = {
    addEventListener(type, fn, capture = false) {
      const store = capture ? winCap : winBub;
      if (!store.has(type)) store.set(type, []);
      store.get(type).push(fn);
    },
    removeEventListener(type, fn, capture = false) {
      const store = capture ? winCap : winBub;
      store.set(type, (store.get(type) ?? []).filter((f) => f !== fn));
    },
    _captureCount(type) {
      return (winCap.get(type) ?? []).length;
    },
    dispatchW3CKey(rawEvent, targetNode = document.body) {
      let immediateStopped = false;
      let propagationStopped = false;
      let defaultPrevented = false;
      const ev = {
        type: 'keydown',
        bubbles: true,
        cancelable: true,
        target: targetNode,
        ...rawEvent,
        get defaultPrevented() { return defaultPrevented; },
        preventDefault() { defaultPrevented = true; },
        stopPropagation() { propagationStopped = true; },
        stopImmediatePropagation() { immediateStopped = true; propagationStopped = true; },
      };
      const runList = (list) => {
        for (const fn of [...(list ?? [])]) {
          if (immediateStopped) break;
          fn(ev);
        }
      };
      runList(winCap.get('keydown'));
      if (!propagationStopped) runList(docCap.get('keydown'));
      if (!propagationStopped && targetNode?.listeners) {
        const pathNodes = [];
        for (let n = targetNode; n; n = n.parentNode) pathNodes.push(n);
        for (const n of pathNodes) {
          if (propagationStopped) break;
          runList(n.listeners.get('keydown'));
        }
      }
      if (!propagationStopped) runList(docBub.get('keydown'));
      if (!propagationStopped) runList(winBub.get('keydown'));
      return ev;
    },
  };
}

ensureWindowAndBody();

const rootDir = fileURLToPath(new URL('../..', import.meta.url));
const pyScript = path.join(rootDir, 'h3_continuity', 'cutaway_broll.py');
const pythonBin = process.env.H3_PYTHON || 'python';

const cutaway = await import('../../web/h3c_cutaway_assistant.mjs');
const model = await import('../../web/h3c_timeline_model.mjs');
const layers = await import('../../web/h3c_layers.mjs');
const { TimelineHistory } = await import('../../web/h3c_history.mjs');
const { parseJSON, stringifyJSON } = await import('../../web/h3c_project.mjs');
const { TimelineEditor } = await import('../../web/h3c_timeline_editor.mjs');

function runPython(payload) {
  const res = spawnSync(pythonBin, ['-B', pyScript], {
    cwd: rootDir,
    input: JSON.stringify(payload),
    encoding: 'utf8',
  });
  assert.equal(res.status, 0, `Python CLI failed (${res.status}): ${res.stderr}`);
  return JSON.parse(res.stdout);
}

function dinerDoc(downstreamCut = false) {
  const wav = { type: 'input', filename: 'diner_line.wav', subfolder: '' };
  return {
    version: 1,
    prompt: 'Cinematic harbor noir.',
    requires: ['dialogue-cues-1'],
    bible: {
      next: 5,
      style: { look: 'warm amber tungsten booth light and cool rain reflections' },
      entities: [
        {
          id: 'e1',
          kind: 'character',
          name: 'Mara',
          description: 'young courier in a dark olive rain trench coat',
          pictures: ['image1'],
          looks: [],
          pins: [{ box: 'b1', frame: 12 }],
        },
        {
          id: 'e2',
          kind: 'character',
          name: 'Cole',
          description: 'weathered detective in a charcoal wool coat',
          pictures: ['image2'],
          looks: [],
          pins: [{ box: 'b1', frame: 40 }],
        },
        {
          id: 'e3',
          kind: 'place',
          name: 'Harbor Diner',
          description: 'rain-streaked harbor diner booth with fogged glass',
          pictures: ['image3'],
          looks: [],
          pins: [],
        },
        {
          id: 'e4',
          kind: 'prop',
          name: 'Brass Compass',
          description: 'tarnished brass pocket compass on the tabletop',
          pictures: ['image4'],
          looks: [],
          pins: [],
        },
      ],
    },
    audio_clips: [
      { slot: 'audio1', file: wav, start: 0, source_start: 0, duration: 12, source_duration: 12 },
    ],
    dialogue: {
      version: 1,
      cues: [
        {
          id: 'cue1',
          recording: { slot: 'audio1', file: wav },
          start: 2.6,
          end: 5.2,
          speaker: 'Mara',
          text: 'The beacon turned north before midnight.',
          portrayal: 'on_screen',
        },
      ],
      observed: [],
    },
    boxes: [
      {
        id: 'b1',
        frames: 56,
        exact: true,
        cut: true,
        new_scene: true,
        seed: 101,
        prompt: 'Two-shot inside Harbor Diner (@image3) as Mara (@image1) and Cole (@image2) sit across the booth.',
        first: '',
        last: '',
        schedule: { entities: ['e1', 'e2'], place: 'e3' },
        cast: { Mara: 'e1', Cole: 'e2' },
      },
      {
        id: 'b2',
        frames: 107,
        exact: true,
        cut: true,
        seed: 202,
        prompt: 'Medium shot of Mara (@image1) speaking beside the Brass Compass (@image4) in warm amber lamp light.',
        first: '',
        last: '',
        schedule: { entities: ['e1', 'e4'], place: 'e3' },
        cast: { Mara: 'e1', 'Brass Compass': 'e4' },
      },
      {
        id: 'b3',
        frames: 68,
        exact: true,
        cut: downstreamCut,
        seed: 303,
        prompt: 'Mara leans back against the vinyl booth seat.',
        first: '',
        last: '',
        schedule: { entities: ['e1', 'e2'], place: 'e3' },
      },
    ],
  };
}

function createEditorWithHistory(doc) {
  let stored = JSON.stringify(doc);
  let history = null;
  let groupCounter = 0;
  let activeGroup = null;
  const host = {
    read: () => stored,
    write: (value) => { stored = value; },
    context: () => 39,
    connected: () => ({
      images: [
        { name: 'image1', kind: 'image', title: 'Mara' },
        { name: 'image2', kind: 'image', title: 'Cole' },
        { name: 'image3', kind: 'image', title: 'Harbor Diner' },
        { name: 'image4', kind: 'image', title: 'Brass Compass' },
      ],
      audios: [{ name: 'audio1', kind: 'audio', title: 'Dialogue' }],
    }),
    viewUrl: (file) => `/view?filename=${file.filename}`,
    undoStep() { activeGroup = null; },
    changed() { history?.capture(); },
  };
  const editor = new TimelineEditor(host);
  history = new TimelineHistory({
    read: () => ({ timeline: parseJSON(stored), settings: {} }),
    identity: () => 'cutaway-test',
    apply: (value) => {
      stored = stringifyJSON(value.timeline);
      editor.load();
    },
    notify: () => {},
    group: () => activeGroup,
    flush: () => { groupCounter += 1; activeGroup = null; },
  });
  host.history = history;
  return { editor, host, history, readDoc: () => JSON.parse(stored), getFlushes: () => groupCounter };
}

test('1:1 Python <-> JS parity across context, recommendations, windowing, and apply', () => {
  const cases = [
    { doc: dinerDoc(false), clip_index: 1, placement: 'mid_clip_insert', fade: 6, recipe_kind: 'listener_reaction' },
    { doc: dinerDoc(false), clip_index: 1, placement: 'head_seam_cover', fade: 8, recipe_kind: 'environment_cutaway' },
    { doc: dinerDoc(true), clip_index: 1, placement: 'tail_bridge_lead', fade: 0, recipe_kind: 'prop_or_hands_insert' },
    { doc: dinerDoc(false), clip_index: 0, placement: 'mid_clip_insert', fade: 4, recipe_kind: 'reverse_angle_coverage' },
    {
      doc: {
        version: 1,
        prompt: '',
        boxes: [
          {
            id: 'raw1',
            frames: 90,
            exact: true,
            cut: true,
            seed: 55,
            prompt: '@elena argues with @cole while holding a coffee mug in a sunlit kitchen.',
            first: '',
            last: '',
          },
        ],
      },
      clip_index: 0,
      placement: 'mid_clip_insert',
      fade: 6,
      recipe_kind: 'listener_reaction',
    },
  ];

  for (const item of cases) {
    const jsCtx = cutaway.analyzeCutawayContext(item.doc, item.clip_index);
    const pyCtx = runPython({ action: 'context', timeline: item.doc, clip_index: item.clip_index });
    assert.deepEqual(jsCtx, pyCtx);

    const jsRec = cutaway.recommendCutaways(item.doc, item.clip_index, {
      placement: item.placement,
      fade: item.fade,
    });
    const pyRec = runPython({
      action: 'recommend',
      timeline: item.doc,
      clip_index: item.clip_index,
      placement: item.placement,
      fade: item.fade,
    });
    assert.deepEqual(jsRec, pyRec);

    const jsWin = cutaway.planCutawayWindow(item.doc, item.clip_index, {
      placement: item.placement,
      fade: item.fade,
    });
    const pyWin = runPython({
      action: 'window',
      timeline: item.doc,
      clip_index: item.clip_index,
      placement: item.placement,
      fade: item.fade,
    });
    assert.deepEqual(jsWin, pyWin);

    const jsApp = cutaway.applyCutawayRecipe(item.doc, item.clip_index, {
      recipe_kind: item.recipe_kind,
      placement: item.placement,
      fade: item.fade,
    });
    const pyApp = runPython({
      action: 'apply',
      timeline: item.doc,
      clip_index: item.clip_index,
      recipe_kind: item.recipe_kind,
      placement: item.placement,
      fade: item.fade,
    });
    assert.deepEqual(jsApp, pyApp);
  }

  // Also test 2nd layer stacking parity + blocked tail_bridge_lead parity.
  const firstApplied = cutaway.applyCutawayRecipe(dinerDoc(false), 1, {
    recipe_kind: 'listener_reaction',
    placement: 'mid_clip_insert',
    fade: 4,
  }).timeline;
  const jsSecond = cutaway.applyCutawayRecipe(firstApplied, 1, {
    recipe_kind: 'prop_or_hands_insert',
    placement: 'head_seam_cover',
    fade: 4,
  });
  const pySecond = runPython({
    action: 'apply',
    timeline: firstApplied,
    clip_index: 1,
    recipe_kind: 'prop_or_hands_insert',
    placement: 'head_seam_cover',
    fade: 4,
  });
  assert.deepEqual(jsSecond, pySecond);

  const jsBlockedWin = cutaway.planCutawayWindow(dinerDoc(false), 1, { placement: 'tail_bridge_lead', fade: 6 });
  const pyBlockedWin = runPython({ action: 'window', timeline: dinerDoc(false), clip_index: 1, placement: 'tail_bridge_lead', fade: 6 });
  assert.deepEqual(jsBlockedWin, pyBlockedWin);
  assert.equal(jsBlockedWin.ok, false);
});

test('timeline-tracks-1 multi-track memory pin validation, disabled_refs filtering, interleaved track adjacency, and 1:1 Python parity', () => {
  const mtDoc = {
    version: 1,
    prompt: '',
    requires: ['timeline-tracks-1'],
    disabled_refs: ['image2'],
    tracks: [
      { id: 'v1', type: 'video', name: 'Video 1' },
      { id: 'v2', type: 'video', name: 'Video 2' },
    ],
    bible: {
      next: 4,
      entities: [
        {
          id: 'e1',
          kind: 'character',
          name: 'Mara',
          description: 'courier in olive trench coat',
          pictures: ['image1'],
          looks: [],
          pins: [{ box: 'v1_a', frame: 10 }],
        },
        {
          id: 'e2',
          kind: 'character',
          name: 'Cole',
          description: 'detective in wool coat',
          pictures: ['image2'],
          looks: [],
          pins: [{ box: 'v2_cut', frame: 40 }], // 50 + 40 = 90 >= 60 (must be rejected!)
        },
        {
          id: 'e3',
          kind: 'place',
          name: 'Harbor Diner',
          description: 'rainy diner booth',
          pictures: ['image3'],
          looks: [],
          pins: [],
        },
      ],
    },
    boxes: [
      {
        id: 'v1_a',
        track: 'v1',
        start: 0,
        frames: 60,
        exact: true,
        cut: true,
        new_scene: true,
        seed: 11,
        prompt: 'Mara (@image1) and Cole sit in Harbor Diner (@image3).',
        first: '',
        last: '',
        schedule: { entities: ['e1', 'e2'], place: 'e3' },
      },
      {
        id: 'v2_cut',
        track: 'v2',
        start: 50,
        frames: 56,
        exact: true,
        cut: true,
        seed: 12,
        prompt: 'Overlay cutaway of Cole.',
        first: '',
        last: '',
        schedule: { entities: ['e2'], place: 'e3' },
      },
      {
        id: 'v1_b',
        track: 'v1',
        start: 60,
        frames: 107,
        exact: true,
        cut: true,
        seed: 13,
        prompt: 'Mara (@image1) speaks across the booth.',
        first: '',
        last: '',
        schedule: { entities: ['e1', 'e2'], place: 'e3' },
      },
      {
        id: 'v2_after',
        track: 'v2',
        start: 106,
        frames: 39,
        exact: true,
        cut: true,
        seed: 14,
        prompt: 'Rain on neon window.',
        first: '',
        last: '',
      },
      {
        id: 'v1_c',
        track: 'v1',
        start: 167,
        frames: 68,
        exact: true,
        cut: false,
        seed: 15,
        prompt: 'Mara leans forward.',
        first: '',
        last: '',
        schedule: { entities: ['e1', 'e2'], place: 'e3' },
      },
    ],
  };

  // 1:1 Python <-> JS parity on interleaved multi-track + disabled_refs timeline.
  const jsRec = cutaway.recommendCutaways(mtDoc, 2, { context_frames: 39 });
  const pyRec = runPython({ action: 'recommend', timeline: mtDoc, clip_index: 2, context_frames: 39 });
  assert.deepEqual(jsRec, pyRec);
  assert.equal(jsRec.recipes[0].reference_slots.length, 0);
  assert.equal(jsRec.recipes[0].prompt.toLowerCase().includes('@image2'), false);
  assert.equal(jsRec.recipes[0].memories.some((m) => m.box === 'v2_cut' && m.frame === 40), false);

  const jsApp = cutaway.applyCutawayRecipe(mtDoc, 2, { recipe_kind: 'listener_reaction', context_frames: 39 });
  const pyApp = runPython({ action: 'apply', timeline: mtDoc, clip_index: 2, recipe_kind: 'listener_reaction', context_frames: 39 });
  assert.deepEqual(jsApp, pyApp);

  // Open in real TimelineEditor and verify zero problems across all 5 interleaved track clips!
  const { editor } = createEditorWithHistory(jsApp.timeline);
  for (let i = 0; i < 5; i += 1) {
    assert.deepEqual(editor.describe(i).problems, [], `Expected 0 problems on interleaved clip ${i + 1}`);
  }
  assert.equal(layers.continueAfterStack(editor.state, 2), '');

  // If return swap on v1_b (index 2) is dropped, track-aware JS names interleaved Clip 5 (index 4), NOT Clip 4 (index 3)!
  editor.state.boxes[2].switch.cuts = [editor.state.boxes[2].switch.cuts[0]];
  assert.equal(
    layers.continueAfterStack(editor.state, 2),
    'Clip 5 continues from clip 3. With several videos in clip 3, clip 5 must start with a Cut. Change it?',
  );
  assert.deepEqual(editor.describe(3).problems, []);
  assert.deepEqual(editor.describe(4).problems, [
    'Clip 5 continues from clip 3. With several videos in clip 3, clip 5 must start with a Cut.',
  ]);
});

test('downstream continuation, switchFits, sound lock, memory auto-wiring, and zero swapWarnings', () => {
  const { editor, readDoc } = createEditorWithHistory(dinerDoc(false));
  editor.select(1);

  const applied = cutaway.applyCutawayRecipe(editor.state, 1, {
    recipe_kind: 'listener_reaction',
    placement: 'mid_clip_insert',
    fade: 6,
    mutate: true,
  });
  editor.picked = applied.layer_id;
  editor.commit();

  const box2 = editor.state.boxes[1];
  const played = editor.played(1);
  assert.equal(layers.switchFits(editor.state, 1), true);
  assert.equal(layers.closingVideo(box2, played), 'b2');
  assert.equal(layers.continueAfterStack(editor.state, 1), '');
  assert.equal(box2.switch.sound, 'b2');
  assert.equal(box2.layers[0].dialogue, 'cues');
  assert.equal(box2.layers[0].memory, 'selected');
  assert.deepEqual(box2.layers[0].memories[0], { box: 'b1', frame: 40, label: 'showing Cole' });

  // Clip 2 and continuing Clip 3 both have 0 problems and 0 dialogue-crossing swapWarnings!
  assert.deepEqual(editor.describe(1).problems, []);
  assert.deepEqual(editor.describe(1).warnings, []);
  assert.deepEqual(editor.describe(2).problems, []);

  const saved = readDoc();
  assert.equal(saved.boxes[2].cut, false);
  assert.ok(saved.requires.includes('video-layers-1'));
});

test('Inspector button mounting, interactive <dialog> flow, and single-step undo/redo', async () => {
  ensureWindowAndBody();
  const initial = dinerDoc(false);
  const { editor, history, readDoc } = createEditorWithHistory(initial);
  editor.select(1);
  editor.setTab('box');

  // 1-video clip: quick '+ Cutaway / B-Roll…' button is mounted in videoSettings while videoPicker is hidden.
  assert.equal(editor.regions().videoPicker.hidden, true);
  const quickButtons = findAll(editor.videoSettings, (n) => n.tagName === 'BUTTON' && n.textContent === '+ Cutaway / B-Roll…');
  assert.ok(quickButtons.length >= 1, 'Expected + Cutaway / B-Roll… button in videoSettings for 1-video clip');

  const beforeJson = JSON.stringify(readDoc());
  const dialogPromise = editor.openCutawayAssistant(1);
  const dialog = findAll(document.body, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3cca-dialog'))[0];
  assert.ok(dialog, 'Expected open <dialog class="h3cca-dialog">');
  assert.equal(dialog.open, true);
  assert.ok(document.getElementById(cutaway.STYLE_ID), 'Expected injected h3c-cutaway-assistant-style');

  // Verify 4 recipe cards, disabled tail_bridge_lead button, preview bar segments, and memory badge.
  const cards = findAll(dialog, (n) => n.classList?.contains('h3cca-card'));
  assert.equal(cards.length, 4);
  assert.equal(cards[0].dataset.recipeKind, 'listener_reaction');

  const tailBtn = findAll(dialog, (n) => n.dataset?.placementMode === 'tail_bridge_lead')[0];
  assert.equal(tailBtn.disabled, true);

  const previewSegs = findAll(dialog, (n) => n.classList?.contains('h3cca-seg'));
  assert.equal(previewSegs.length, 3, 'Expected [Main -> Cutaway -> Main] 3-segment preview bar');

  // Switch recipe to Prop / Detail Insert and adjust crossfade to 4 frames.
  const propCard = cards.find((c) => c.dataset.recipeKind === 'prop_or_hands_insert');
  propCard.click();
  const fadeInput = findAll(dialog, (n) => n.getAttribute?.('aria-label') === 'Cutaway crossfade frames')[0];
  fadeInput.value = '4';
  fadeInput.fire('change');

  const promptArea = findAll(dialog, (n) => n.getAttribute?.('aria-label') === 'Cutaway prompt')[0];
  assert.match(promptArea.value, /Brass Compass/);

  // Click primary 1-Click Add Cutaway Layer button.
  const applyBtn = findAll(dialog, (n) => n.classList?.contains('h3cca-btn-primary'))[0];
  applyBtn.click();
  const result = await dialogPromise;
  assert.equal(result.action, 'apply');
  assert.equal(result.recipe_kind, 'prop_or_hands_insert');
  assert.equal(result.fade, 4);

  // New cutaway layer is selected and multi-video picker now also exposes '+ Cutaway / B-Roll…' beside '+ Video'.
  assert.equal(editor.picked, result.applied.layer_id);
  assert.equal(editor.regions().videoPicker.hidden, false);
  const pickerLabels = findAll(editor.regions().videoPicker, (n) => n.tagName === 'BUTTON').map((n) => n.textContent);
  assert.deepEqual(pickerLabels, ['2 · main', '2b', '+ Video', '+ Cutaway / B-Roll…']);

  // Single-step undo restores the exact pre-cutaway timeline in one step!
  assert.equal(history.canUndo, true);
  history.undo();
  assert.equal(JSON.stringify(readDoc()), beforeJson);
  assert.equal(editor.state.boxes[1].layers, undefined);
  assert.equal(editor.state.boxes[1].switch, undefined);

  // Redo restores the cutaway cleanly.
  history.redo();
  assert.equal(editor.state.boxes[1].layers.length, 1);
  assert.equal(editor.state.boxes[1].switch.sound, 'b2');
});

test('window capture-phase keydown preempts Studio document capture listener with zero leaked listeners', async () => {
  ensureWindowAndBody();
  let studioCalls = 0;
  const studioDocumentListener = () => { studioCalls += 1; };
  // Register Studio's document capture listener BEFORE opening the dialog (simulating module-load Studio listener).
  document.addEventListener('keydown', studioDocumentListener, true);

  try {
    const winBefore = globalThis.window._captureCount('keydown');
    const docBefore = document._captureCount('keydown');

    const dialogPromise = cutaway.openCutawayAssistantDialog({
      state: dinerDoc(false),
      clipIndex: 1,
      container: document.body,
    });
    const dialog = findAll(document.body, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3cca-dialog'))[0];
    assert.ok(dialog?.open);

    // Dispatch Space, Delete, Backspace, Ctrl+Z, and 's' with focus blurred to document.body!
    for (const ev of [
      { key: ' ' },
      { key: 'Delete' },
      { key: 'Backspace' },
      { key: 'z', ctrlKey: true },
      { key: 's' },
    ]) {
      const out = globalThis.window.dispatchW3CKey(ev, document.body);
      assert.equal(out.defaultPrevented, true, `Expected preventDefault on blurred ${ev.key}`);
    }
    // Also dispatch Delete on a button inside the dialog.
    const cancelBtn = buttonNamed(dialog, 'Cancel');
    const delInside = globalThis.window.dispatchW3CKey({ key: 'Delete' }, cancelBtn);
    assert.equal(delInside.defaultPrevented, true);
    assert.equal(studioCalls, 0, 'Studio document capture listener must receive 0 calls while dialog is open');
    assert.equal(dialog.open, true);

    // Now dispatch Escape on document.body -> closes only the dialog and still blocks Studio document listener!
    const escOut = globalThis.window.dispatchW3CKey({ key: 'Escape' }, document.body);
    assert.equal(escOut.defaultPrevented, true);
    const closedResult = await dialogPromise;
    assert.equal(closedResult.action, 'cancel');
    assert.equal(studioCalls, 0);

    // Verify 0 leaked listeners on window or document after closing!
    assert.equal(globalThis.window._captureCount('keydown'), winBefore);
    assert.equal(document._captureCount('keydown'), docBefore);
  } finally {
    document.removeEventListener('keydown', studioDocumentListener, true);
  }
});

test('source files contain zero innerHTML assignments and zero forbidden strings', () => {
  const jsSrc = fs.readFileSync(path.join(rootDir, 'web', 'h3c_cutaway_assistant.mjs'), 'utf8');
  const pySrc = fs.readFileSync(pyScript, 'utf8');
  const forbidden = ['inner' + 'HTML', 'Canvas ' + 'view', 'H3 ' + 'Canvas'];
  for (const word of forbidden) {
    assert.equal(jsSrc.includes(word), false, `Forbidden token ${word} in h3c_cutaway_assistant.mjs`);
    assert.equal(pySrc.includes(word), false, `Forbidden token ${word} in cutaway_broll.py`);
  }
});
