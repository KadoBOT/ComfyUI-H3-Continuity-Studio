import test from 'node:test';
import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {buttonNamed, findAll, installDom} from './fake_dom.mjs';

const REPO_ROOT = fileURLToPath(new URL('../..', import.meta.url));
const MODULE_PATH = path.join(REPO_ROOT, 'web', 'h3c_checkpoint_diff.mjs');

function setupTestDom() {
  installDom();
  const body = document.createElement('body');
  const docEl = document.createElement('html');
  document.body = body;
  document.documentElement = docEl;

  const proto = Object.getPrototypeOf(document.createElement('div'));
  if (!proto._checkpointDiffPatchedDispatch) {
    const origDispatch = proto.dispatchEvent;
    proto.dispatchEvent = function dispatchEvent(event) {
      event.target ??= this;
      return origDispatch.call(this, event);
    };
    proto._checkpointDiffPatchedDispatch = true;
  }
  Object.defineProperty(proto, 'isConnected', {
    configurable: true,
    get() {
      for (let cur = this; cur; cur = cur.parentNode) {
        if (cur === document.body || cur === document.head) return true;
      }
      return false;
    },
  });
  proto.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100});
  proto.getClientRects ??= () => [proto.getBoundingClientRect()];
  proto.setCustomValidity ??= () => {};
  proto.checkValidity ??= () => true;
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', {get: () => ({valid: true})});
  proto.focus = function focus() { document.activeElement = this; };
  proto.blur = function blur() {
    if (document.activeElement === this) document.activeElement = document.body;
  };
  proto.showModal = function showModal() { this.open = true; };
  proto.close = function close() {
    this.open = false;
    this.dispatchEvent({type: 'close', bubbles: false});
  };
  proto.matches = function matches(selector) {
    return String(selector || '').split(',').some((raw) => {
      const s = raw.trim();
      if (!s) return false;
      if (s.startsWith('.')) return this.classList?.contains(s.slice(1));
      if (s.includes('[type=')) {
        const m = /^(\w+)\[type="?([^"\]]+)"?\]$/.exec(s);
        return m ? this.tagName === m[1].toUpperCase() && this.type === m[2] : false;
      }
      if (s.startsWith('[')) {
        const m = /^\[([^=\]]+)(?:="?([^"\]]+)"?)?\]$/.exec(s);
        if (!m) return false;
        const val = this.getAttribute(m[1]);
        return m[2] === undefined ? val !== null : val === m[2];
      }
      return this.tagName === s.toUpperCase();
    });
  };
  proto.closest = function closest(selector) {
    for (let cur = this; cur; cur = cur.parentNode) {
      if (cur.matches?.(selector)) return cur;
    }
    return null;
  };
  proto.querySelectorAll = function querySelectorAll(selector) {
    return findAll(this, (node) => node !== this && node.matches?.(selector));
  };
  proto.querySelector = function querySelector(selector) {
    return this.querySelectorAll(selector)[0] ?? null;
  };
  proto.scrollIntoView ??= () => {};

  const patchStyle = (node) => {
    node.style.setProperty = function setProperty(k, v) { this[k] = v; };
    node.style.removeProperty = function removeProperty(k) { delete this[k]; };
    return node;
  };
  patchStyle(body);
  patchStyle(docEl);
  const origCreate = document.createElement.bind(document);
  document.createElement = (tag) => patchStyle(origCreate(tag));

  const docListeners = new Map();
  document.addEventListener = (type, fn, capture = false) => {
    const list = docListeners.get(type) ?? [];
    list.push({fn, capture: Boolean(capture)});
    docListeners.set(type, list);
  };
  document.removeEventListener = (type, fn, capture = false) => {
    const cap = Boolean(capture);
    const list = (docListeners.get(type) ?? []).filter((e) => !(e.fn === fn && e.capture === cap));
    docListeners.set(type, list);
  };

  const winListeners = new Map();
  globalThis.window = globalThis;
  globalThis.window.addEventListener = (type, fn, capture = false) => {
    const list = winListeners.get(type) ?? [];
    list.push({fn, capture: Boolean(capture)});
    winListeners.set(type, list);
  };
  globalThis.window.removeEventListener = (type, fn, capture = false) => {
    const cap = Boolean(capture);
    const list = (winListeners.get(type) ?? []).filter((e) => !(e.fn === fn && e.capture === cap));
    winListeners.set(type, list);
  };
  globalThis.innerWidth = 1440;
  globalThis.innerHeight = 900;
  globalThis.matchMedia = () => ({matches: false, addEventListener() {}, removeEventListener() {}});
  globalThis.MutationObserver = class { observe() {} disconnect() {} };
  globalThis.localStorage = {getItem: () => null, setItem() {}};
  globalThis.getComputedStyle = () => ({getPropertyValue: () => '', paddingLeft: '0px', paddingRight: '0px'});

  const dispatchBrowserKeydown = (key, extra = {}) => {
    let immediateStopped = false;
    let propagationStopped = false;
    let defaultPrevented = false;
    const event = {
      type: 'keydown',
      key,
      bubbles: true,
      ctrlKey: false,
      metaKey: false,
      altKey: false,
      shiftKey: false,
      repeat: false,
      isComposing: false,
      target: extra.target ?? document.body,
      preventDefault() { defaultPrevented = true; },
      stopPropagation() { propagationStopped = true; },
      stopImmediatePropagation() {
        immediateStopped = true;
        propagationStopped = true;
      },
      get defaultPrevented() { return defaultPrevented; },
      get propagationStopped() { return propagationStopped; },
      get immediateStopped() { return immediateStopped; },
      ...extra,
    };

    // Browser capture order: window(capture) -> document(capture) -> target/bubble
    for (const entry of [...(winListeners.get('keydown') ?? [])]) {
      if (!entry.capture) continue;
      entry.fn(event);
      if (immediateStopped) return event;
    }
    if (propagationStopped) return event;

    for (const entry of [...(docListeners.get('keydown') ?? [])]) {
      if (!entry.capture) continue;
      entry.fn(event);
      if (immediateStopped) return event;
    }
    if (propagationStopped) return event;

    if (event.target?.dispatchEvent) event.target.dispatchEvent(event);
    return event;
  };

  return {
    winListeners,
    docListeners,
    dispatchBrowserKeydown,
    windowKeydownCount: () => (winListeners.get('keydown') ?? []).length,
  };
}

let cachedPython = null;
function resolvePython() {
  if (cachedPython) return cachedPython;
  const candidates = [
    process.env.H3_PYTHON,
    process.platform === 'win32' ? 'python' : 'python3',
    'python',
  ].filter(Boolean);
  for (const cmd of candidates) {
    const probe = spawnSync(cmd, ['-B', '-c', 'import sys; print(sys.version_info[0])'], {
      cwd: REPO_ROOT,
      encoding: 'utf8',
    });
    if (probe.status === 0 && probe.stdout.trim() === '3') {
      cachedPython = cmd;
      return cmd;
    }
  }
  throw new Error('Could not find a Python 3 interpreter for checkpoint_diff parity tests.');
}

function runPythonCheckpointDiff(payload) {
  const py = resolvePython();
  const script = [
    'import json, os, sys',
    'sys.path.insert(0, os.getcwd())',
    'from h3_continuity import checkpoint_diff as cd',
    'req = json.loads(sys.stdin.read())',
    'if req["op"] == "diff":',
    '    out = cd.diff_timelines(req["current"], req["snapshot"], current_active_takes=req.get("current_takes"), snapshot_active_takes=req.get("snapshot_takes"))',
    'elif req["op"] == "restore":',
    '    out = cd.apply_selective_restore(req["current"], req["snapshot"], req["selection"], context_frames=req.get("context_frames", 39))',
    'else:',
    '    raise ValueError(req["op"])',
    'sys.stdout.write(json.dumps(out))',
  ].join('\n');
  const res = spawnSync(py, ['-B', '-c', script], {
    cwd: REPO_ROOT,
    input: JSON.stringify(payload),
    encoding: 'utf8',
  });
  assert.equal(res.status, 0, `Python checkpoint_diff failed: ${res.stderr}`);
  return JSON.parse(res.stdout);
}

setupTestDom();

const {
  STYLE_ID,
  CheckpointDiffInspector,
  applySelectiveRestore,
  diffTimelines,
  extractTimelinePayload,
  openCheckpointDiffModal,
  pickAndCompareSnapshotFile,
} = await import('../../web/h3c_checkpoint_diff.mjs');
const {ProjectStoreClient} = await import('../../web/h3c_project_store.mjs');
const {TimelineHistory} = await import('../../web/h3c_history.mjs');
const {compilePromptSpec, normalizePromptSpec} = await import('../../web/h3c_prompt_spec.mjs');
const {parseState} = await import('../../web/h3c_timeline_model.mjs');
const {Studio} = await import('../../web/h3c_studio.mjs');

const flushAsync = async () => {
  await new Promise((resolve) => setTimeout(resolve, 25));
  for (let i = 0; i < 12; i++) await Promise.resolve();
};

test('module hygiene: STYLE_ID, zero innerHTML, and zero banned Canvas strings', () => {
  assert.equal(STYLE_ID, 'h3c-checkpoint-diff-style');
  const src = fs.readFileSync(MODULE_PATH, 'utf8');
  assert.doesNotMatch(src, /\.innerHTML\b/);
  const forbidden = ['Canvas' + ' view', 'H3 ' + 'Canvas'];
  for (const phrase of forbidden) {
    assert.equal(src.includes(phrase), false, `Forbidden phrase found: ${phrase}`);
  }
});

test('ProjectStoreClient.loadCheckpoint queries GET /h3c/projects/{pid}?checkpoint_id={cid}', async () => {
  const seen = [];
  const client = new ProjectStoreClient({
    fetchImpl: async (url, init) => {
      seen.push({url, method: init?.method || 'GET'});
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({
          project: {id: 'proj_1', revision: 3},
          checkpoints: [],
          checkpoint: {
            id: 'cp_alpha',
            project_id: 'proj_1',
            name: 'Director Cut',
            sequence: 'seq_1',
            timeline: {version: 1, prompt: '', boxes: [{id: 'b1', frames: 39, cut: true, prompt: 'Shot 1', seed: 1}]},
            active_takes: {b1: '2026-12-01T10:00:00'},
          },
        }),
      };
    },
  });
  client.bind('proj_1', 3);
  const cp = await client.loadCheckpoint('cp_alpha');
  assert.equal(seen.length, 1);
  assert.equal(seen[0].url, '/h3c/projects/proj_1?checkpoint_id=cp_alpha');
  assert.equal(seen[0].method, 'GET');
  assert.equal(cp.id, 'cp_alpha');
  assert.equal(cp.name, 'Director Cut');
  assert.deepEqual(cp.active_takes, {b1: '2026-12-01T10:00:00'});
});

test('1:1 Python <-> JS parity on diffTimelines and applySelectiveRestore across ID-match, index-fallback, and Track Mode', () => {
  const baseSpec = normalizePromptSpec({
    version: 1,
    summary: 'Mara tunes the receiver on the rainy roof.',
    shots: [
      {
        number: 1,
        composition: {shot_size: 'medium shot'},
        action_chain: {primary_action: 'turns the dial'},
        camera_chain: {movement: 'push in', speed: 'slow'},
        dialogue: [{speakers: ['S1'], identity: 'Mara', text: 'Come in.'}],
      },
    ],
  });

  const snapshot = {
    version: 1,
    requires: ['clip-edits-1', 'structured-prompts-1'],
    prompt: 'Anamorphic noir 35mm',
    story: {
      title: 'Midnight Signal',
      premise: 'An engineer decodes a rooftop transmission.',
      rules: 'Cold tungsten + wet pavement.',
      continuity_notes: 'Headphones worn around neck.',
      format: 'Short film',
      template: '',
      idea_images: [],
      total_seconds: 30,
      pacing: 'balanced',
      clip_count: 4,
      dialogue_mode: 'minimal',
      dialogue_language: 'en',
      audio_mood: 'synth pulse',
      prompt_detail: 'standard',
    },
    pictures: [
      {slot: 'image17', file: {filename: 'mara.png', subfolder: '', type: 'input'}, title: 'Mara'},
    ],
    bible: {
      next: 3,
      style: {look: 'wet neon noir'},
      entities: [
        {
          id: 'e1',
          kind: 'character',
          name: 'Mara',
          description: 'Audio engineer in olive parka, @image17',
          pictures: ['image17'],
          looks: [],
          pins: [{box: 'b1', frame: 12}],
        },
        {
          id: 'e2',
          kind: 'prop',
          name: 'Receiver',
          description: 'Brushed steel shortwave receiver',
          pictures: ['image2'],
          looks: [],
        },
      ],
    },
    boxes: [
      {
        id: 'b1',
        frames: 56,
        cut: true,
        prompt: compilePromptSpec(baseSpec),
        prompt_spec: baseSpec,
        seed: 101,
        memory: 'scene',
      },
      {
        id: 'b_removed',
        frames: 34,
        cut: false,
        prompt: 'Insert close-up on oscillating green meter needle.',
        seed: 102,
        memory: 'scene',
      },
      {
        id: 'b2',
        frames: 73,
        cut: true,
        prompt: 'Wide shot across city skyline.',
        seed: 103,
        memory: 'scene',
      },
      {
        id: 'b3',
        frames: 56,
        cut: true,
        prompt: 'Radio tower blinking in fog.',
        seed: 104,
        memory: 'scene',
      },
    ],
    bridges: [
      {before: 'b2', frames: 29, seed: 700, prompt: 'Tilt up to skyline'},
    ],
  };

  const current = structuredClone(snapshot);
  current.story.premise = 'Updated live premise.';
  delete current.pictures;
  current.bible.entities = [
    {
      ...current.bible.entities[0],
      description: 'Updated parka description',
    },
  ];
  const modB1 = structuredClone(snapshot.boxes[0]);
  modB1.prompt_spec.summary = 'Mara slams the receiver switch on the rainy roof.';
  modB1.prompt_spec.shots[0].camera_chain.movement = 'orbit';
  modB1.trim_in = 4;
  modB1.trim_out = 50;
  modB1.memory = 'cast';
  const sameB2 = structuredClone(snapshot.boxes[2]);
  const movedB3 = structuredClone(snapshot.boxes[3]);
  const addedB4 = {
    id: 'b_added',
    frames: 39,
    cut: true,
    new_scene: true,
    prompt: 'Dawn street level epilogue.',
    seed: 999,
    memory: 'off',
  };
  current.boxes = [movedB3, modB1, sameB2, addedB4];

  const curTakes = {b1: 't_new', b2: 't_same'};
  const snapTakes = {b1: 't_old', b2: 't_same'};

  const jsDiff = diffTimelines(current, snapshot, {
    currentActiveTakes: curTakes,
    snapshotActiveTakes: snapTakes,
  });
  const pyDiff = runPythonCheckpointDiff({
    op: 'diff',
    current,
    snapshot,
    current_takes: curTakes,
    snapshot_takes: snapTakes,
  });
  assert.deepEqual(jsDiff, pyDiff);

  // Zero-overlap index fallback parity
  const forkCurrent = {
    version: 1,
    prompt: '',
    boxes: [
      {id: 'x1', frames: 39, cut: true, prompt: 'A', seed: 1},
      {id: 'x2', frames: 56, cut: true, prompt: 'B edited', seed: 2},
    ],
  };
  const forkSnap = {
    version: 1,
    prompt: '',
    boxes: [
      {id: 'y1', frames: 39, cut: true, prompt: 'A', seed: 1},
      {id: 'y2', frames: 39, cut: true, prompt: 'B orig', seed: 2},
      {id: 'y3', frames: 39, cut: true, prompt: 'C removed', seed: 3},
    ],
  };
  assert.deepEqual(
    diffTimelines(forkCurrent, forkSnap),
    runPythonCheckpointDiff({op: 'diff', current: forkCurrent, snapshot: forkSnap}),
  );

  // Selective cherry-pick restore parity
  const selection = {
    clips: [
      {box_id: 'b1', mode: 'prompt_only'},
      {box_id: 'b_removed', mode: 'full'},
    ],
    cast: ['e1', 'e2'],
    story: ['premise'],
  };
  const jsRestored = applySelectiveRestore(current, snapshot, selection, {contextFrames: 39});
  const pyRestored = runPythonCheckpointDiff({
    op: 'restore',
    current,
    snapshot,
    selection,
    context_frames: 39,
  });
  assert.deepEqual(jsRestored, pyRestored);
});

test('Studio checkpoint row Compare… click opens diff inspector, supports selective cherry-pick + Ctrl+Z single-step undo, and isolates Escape/keys with 0 leaked listeners', async () => {
  const dom = setupTestDom();
  const studio = new Studio();
  document.body.append(studio.root);

  const liveTimeline = {
    version: 1,
    prompt: 'Live look',
    story: {
      title: 'Live Cut',
      premise: 'Drifted premise',
      rules: 'Keep rain',
      continuity_notes: '',
      format: '',
      template: '',
      idea_images: [],
      total_seconds: 0,
      pacing: 'auto',
      clip_count: 0,
      dialogue_mode: 'auto',
      dialogue_language: '',
      audio_mood: '',
      prompt_detail: 'standard',
    },
    boxes: [
      {id: 'b1', frames: 56, cut: true, prompt: 'Accidental bad edit on clip 1', seed: 11, memory: 'scene'},
      {id: 'b3', frames: 56, cut: true, prompt: 'Keep clip 3 as-is', seed: 33, memory: 'scene'},
    ],
  };

  const checkpointTimeline = {
    version: 1,
    prompt: 'Live look',
    story: {
      ...liveTimeline.story,
      premise: 'Original golden premise',
    },
    boxes: [
      {id: 'b1', frames: 56, cut: true, prompt: 'Golden clip 1 prompt', seed: 11, memory: 'scene'},
      {id: 'b2_lost', frames: 39, cut: true, prompt: 'Recovered lost clip 2', seed: 22, memory: 'scene'},
      {id: 'b3', frames: 56, cut: true, prompt: 'Old clip 3 prompt', seed: 33, memory: 'scene'},
    ],
  };

  const widget = {name: 'timeline', value: JSON.stringify(liveTimeline)};
  let loadCpCalls = 0;
  let restoreCpCalls = 0;
  let studioKeyCount = 0;

  const editor = {
    state: parseState(widget.value),
    selected: 0,
    status: null,
    context: () => 39,
    flushTyping() {},
    box() { return this.state.boxes[this.selected] ?? null; },
    load() { this.state = parseState(widget.value); },
  };

  const host = {
    widget,
    editor,
    saved: {changed() {}, async flush() {}},
    schedule() {},
    node: {setDirtyCanvas() {}},
    projectStore: {
      projectId: 'proj_live',
      async loadCheckpoint(cid) {
        loadCpCalls++;
        assert.equal(cid, 'cp_golden');
        return {
          id: 'cp_golden',
          project_id: 'proj_live',
          name: 'Golden Pass',
          sequence: 'seq_live',
          timeline: checkpointTimeline,
          active_takes: {b1: '2026-12-01T00:00:00'},
        };
      },
      async restoreCheckpoint(cid) {
        restoreCpCalls++;
        return {project: {id: 'proj_live', revision: 9, timeline: checkpointTimeline}};
      },
    },
    applyLoadedProject(proj) {
      this.writeTimeline(JSON.stringify(proj.timeline));
      this.editor.load();
    },
    writeTimeline(text, typing = false) {
      this.widget.value = text;
      if (!typing) this.history.capture();
      return true;
    },
    replaceTimeline(text) {
      this.writeTimeline(text, false);
      this.editor.load();
    },
    undo() { this.history.undo(); },
    redo() { this.history.redo(); },
  };

  host.history = new TimelineHistory({
    read: () => ({timeline: JSON.parse(host.widget.value), settings: {}}),
    identity: () => 'seq_live/proj_live',
    apply: (snap) => {
      host.widget.value = JSON.stringify(snap.timeline);
      host.editor.load();
    },
    notify: () => {},
    group: () => null,
    flush: () => {},
    fresh: true,
  });

  // Mount host on studio and intercept studio.key to assert zero leakage while modal is open
  studio.host = host;
  studio.root.hidden = false;
  const origStudioKey = studio.key.bind(studio);
  studio.key = (ev) => {
    studioKeyCount++;
    return origStudioKey(ev);
  };

  await studio.refreshCheckpoints([{id: 'cp_golden', name: 'Golden Pass', boxes: 3}]);

  // Verify checkpoint row has Compare… before Restore, plus Compare .h3c file…
  const cpButtons = findAll(studio.checkpointList, (n) => n.tagName === 'BUTTON').map((b) => b.textContent);
  assert.deepEqual(cpButtons, ['Compare…', 'Restore', 'Delete', 'Compare .h3c file…']);
  assert.equal(dom.windowKeydownCount(), 0);

  // Click Compare… on the checkpoint row
  buttonNamed(studio.checkpointList, 'Compare…').click();
  await flushAsync();

  assert.equal(loadCpCalls, 1);
  const dialog = findAll(document.body, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3ccd-dialog'))[0];
  assert.ok(dialog, 'Expected <dialog class="h3ccd-dialog"> to be mounted');
  assert.equal(dialog.open, true);
  assert.ok(document.getElementById('h3c-checkpoint-diff-style'), 'Expected injected h3c-checkpoint-diff-style');
  assert.equal(dom.windowKeydownCount(), 1, 'Expected 1 window capture keydown listener while open');

  // Test filter pills exist and filter cleanly
  const filterLabels = findAll(dialog, (n) => n.classList.contains('h3ccd-pill')).map((b) => b.textContent);
  assert.deepEqual(filterLabels, ['All changes', 'Clips', 'Prompts & Joins', 'Cast & Story']);
  buttonNamed(dialog, 'Cast & Story').click();
  assert.equal(findAll(dialog, (n) => n.classList.contains('h3ccd-clip-check')).length, 0);
  assert.equal(findAll(dialog, (n) => n.classList.contains('h3ccd-story-check')).length, 1);
  buttonNamed(dialog, 'All changes').click();

  // Simulate focus blurring to document.body (e.g. after a button disables) and press Space, Delete, ',', '.'
  document.activeElement = document.body;
  for (const key of [' ', 'Delete', 'Backspace', ',', '.']) {
    const ev = dom.dispatchBrowserKeydown(key, {target: document.body});
    assert.equal(ev.immediateStopped, true, `Key ${key} must call stopImmediatePropagation`);
  }
  assert.equal(studioKeyCount, 0, 'Zero keys may leak to Studio while CheckpointDiffInspector is open');
  assert.equal(studio.root.hidden, false, 'Studio must remain open');

  // Press Escape -> closes ONLY the CheckpointDiffInspector modal, leaves Studio open, and leaves 0 window listeners!
  const escEv = dom.dispatchBrowserKeydown('Escape', {target: document.body});
  assert.equal(escEv.defaultPrevented, true);
  assert.equal(escEv.immediateStopped, true);
  assert.equal(dialog.open, false);
  assert.equal(studio.root.hidden, false, 'Escape must NOT close Studio');
  assert.equal(studioKeyCount, 0);
  assert.equal(dom.windowKeydownCount(), 0, 'Expected 0 leaked window listeners after Escape close');

  // Re-open via Compare… and test Selective Cherry-Pick + single-step Ctrl+Z Undo!
  buttonNamed(studio.checkpointList, 'Compare…').click();
  await flushAsync();
  const dialog2 = findAll(document.body, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3ccd-dialog'))[0];
  assert.ok(dialog2?.open);
  assert.equal(dom.windowKeydownCount(), 1);

  const applyBtn = buttonNamed(dialog2, 'Apply Selected (Undoable)');
  assert.equal(applyBtn.disabled, true, 'Apply Selected starts disabled when 0 items checked');

  // Check b1 (modified), b2_lost (removed), and premise (story), deliberately leaving modified b3 UNCHECKED!
  const clipChecks = findAll(dialog2, (n) => n.classList.contains('h3ccd-clip-check'));
  assert.deepEqual(clipChecks.map((c) => c.dataset.boxId), ['b1', 'b2_lost', 'b3']);
  for (const cb of clipChecks.filter((c) => c.dataset.boxId !== 'b3')) {
    cb.checked = true;
    cb.fire('change');
  }
  const storyChecks = findAll(dialog2, (n) => n.classList.contains('h3ccd-story-check'));
  assert.equal(storyChecks.length, 1);
  storyChecks[0].checked = true;
  storyChecks[0].fire('change');

  assert.equal(applyBtn.disabled, false);
  const historyEntriesBefore = host.history.entries.length;
  applyBtn.click();

  assert.equal(dialog2.open, false);
  assert.equal(dom.windowKeydownCount(), 0, 'Expected 0 leaked window listeners after Apply Selected');
  assert.equal(host.history.entries.length, historyEntriesBefore + 1, 'Selective restore must record exactly 1 Undo step');

  const afterPick = JSON.parse(host.widget.value);
  assert.deepEqual(afterPick.boxes.map((b) => b.id), ['b1', 'b2_lost', 'b3']);
  assert.equal(afterPick.boxes[0].prompt, 'Golden clip 1 prompt');
  assert.equal(afterPick.boxes[1].prompt, 'Recovered lost clip 2');
  assert.equal(afterPick.boxes[2].prompt, 'Keep clip 3 as-is');
  assert.equal(afterPick.story.premise, 'Original golden premise');

  // Single Ctrl+Z undo reverts the entire cherry-pick in 1 step!
  host.undo();
  const afterUndo = JSON.parse(host.widget.value);
  assert.deepEqual(afterUndo.boxes.map((b) => b.id), ['b1', 'b3']);
  assert.equal(afterUndo.boxes[0].prompt, 'Accidental bad edit on clip 1');
  assert.equal(afterUndo.story.premise, 'Drifted premise');

  // Redo re-applies the cherry-pick cleanly!
  host.redo();
  assert.deepEqual(JSON.parse(host.widget.value).boxes.map((b) => b.id), ['b1', 'b2_lost', 'b3']);

  // Also verify Full Restore button invokes restoreCheckpoint
  const inspector3 = openCheckpointDiffModal({
    studio,
    host,
    snapshotLabel: 'Golden Pass',
    snapshotTimeline: checkpointTimeline,
    checkpointId: 'cp_golden',
  });
  await inspector3.applyFullRestore();
  assert.equal(restoreCpCalls, 1);
  assert.equal(dom.windowKeydownCount(), 0);
});

test('extractTimelinePayload and pickAndCompareSnapshotFile load local .h3c/.json exports and support settings_only + safety checkpoint full restore', async () => {
  const dom = setupTestDom();
  const archive = {
    format: 'h3c-project-json',
    version: 1,
    metadata: {title: 'Exported Cut'},
    timeline: {
      version: 1,
      prompt: '',
      boxes: [
        {id: 'b1', frames: 56, cut: true, new_scene: true, memory: 'cast', seed: 777, prompt: 'Old file prompt'},
      ],
    },
    bible: {
      next: 2,
      entities: [{id: 'e1', kind: 'character', name: 'Kira', description: 'Lead', pictures: [], looks: []}],
    },
  };
  const extracted = extractTimelinePayload(JSON.stringify(archive));
  assert.equal(extracted.label, 'Exported Cut');
  assert.equal(extracted.timeline.bible.entities[0].name, 'Kira');

  let loadedPayload = null;
  const picker = pickAndCompareSnapshotFile({
    onLoaded: (res) => { loadedPayload = res; },
  });
  picker.files = [{
    name: 'director_v1.h3c-project.json',
    text: async () => JSON.stringify(archive),
  }];
  await picker.onchange();
  assert.ok(loadedPayload);
  assert.match(loadedPayload.label, /Exported Cut/);
  assert.equal(loadedPayload.timeline.bible.entities[0].id, 'e1');

  // Test settings_only scope selector + local file full restore safety checkpoint
  const liveTl = {
    version: 1,
    prompt: '',
    boxes: [{id: 'b1', frames: 56, cut: true, memory: 'off', seed: 111, prompt: 'Keep this live prompt!'}],
  };
  const savedSafety = [];
  const widget = {value: JSON.stringify(liveTl)};
  const host = {
    widget,
    editor: {
      state: parseState(widget.value),
      context: () => 39,
      flushTyping() {},
      load() { this.state = parseState(widget.value); },
    },
    saved: {changed() {}, async flush() {}},
    projectStore: {
      projectId: 'proj_file_test',
      async saveCheckpoint(name, payload) {
        savedSafety.push({name, payload});
        return {checkpoint: {id: 'cp_safe'}};
      },
    },
    projectPayload: () => ({timeline: JSON.parse(widget.value), sequence: 'seq_file'}),
    replaceTimeline(txt) {
      widget.value = txt;
      this.editor.load();
    },
  };

  const inspector = new CheckpointDiffInspector({
    host,
    snapshotLabel: loadedPayload.label,
    snapshotTimeline: loadedPayload.timeline,
    checkpointId: null,
  }).open();

  const scopeSel = findAll(inspector.dialog, (n) => n.classList.contains('h3ccd-scope-select'))[0];
  assert.ok(scopeSel);
  scopeSel.value = 'settings_only';
  scopeSel.fire('change');
  assert.equal(inspector.applySelected(), true);

  const afterSettingsOnly = JSON.parse(widget.value);
  assert.equal(afterSettingsOnly.boxes[0].prompt, 'Keep this live prompt!', 'settings_only must preserve live prompt');
  assert.equal(afterSettingsOnly.boxes[0].memory, 'cast', 'settings_only must restore memory setting');
  assert.equal(afterSettingsOnly.boxes[0].seed, 777, 'settings_only must restore seed');
  assert.equal(afterSettingsOnly.boxes[0].new_scene, true, 'settings_only must restore join flags');
  assert.equal(dom.windowKeydownCount(), 0);

  // Local file Full Restore saves "Before restore" safety checkpoint first
  const inspectorFull = new CheckpointDiffInspector({
    host,
    snapshotLabel: loadedPayload.label,
    snapshotTimeline: loadedPayload.timeline,
    checkpointId: null,
  }).open();
  await inspectorFull.applyFullRestore();
  assert.equal(savedSafety.length, 1);
  assert.equal(savedSafety[0].name, 'Before restore');
  assert.equal(JSON.parse(widget.value).boxes[0].prompt, 'Old file prompt');
  assert.equal(dom.windowKeydownCount(), 0);
});
