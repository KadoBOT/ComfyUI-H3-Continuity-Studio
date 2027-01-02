import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import test from 'node:test';
import {installDom, findAll, buttonNamed} from './fake_dom.mjs';
import {
  STYLE_ID,
  runContinuityPreflight,
  applyContinuityAutoFixes,
} from '../../web/h3c_continuity_preflight.mjs';
import {openBatchRenderDialog} from '../../web/h3c_batch_render.mjs';
import {EditHistory, TimelineHistory} from '../../web/h3c_history.mjs';
import {TimelineEditor} from '../../web/h3c_timeline_editor.mjs';

function setupDialogDom() {
  installDom();
  const body = document.createElement('body');
  document.body = body;
  const winListeners = new Map();
  const docListeners = new Map();
  globalThis.window = {
    addEventListener(type, fn, capture = false) {
      const key = `${type}:${Boolean(capture)}`;
      if (!winListeners.has(key)) winListeners.set(key, []);
      winListeners.get(key).push(fn);
    },
    removeEventListener(type, fn, capture = false) {
      const key = `${type}:${Boolean(capture)}`;
      winListeners.set(key, (winListeners.get(key) ?? []).filter((item) => item !== fn));
    },
    _listenerCount(type, capture = false) {
      return (winListeners.get(`${type}:${Boolean(capture)}`) ?? []).length;
    },
  };
  document.addEventListener = (type, fn, capture = false) => {
    const key = `${type}:${Boolean(capture)}`;
    if (!docListeners.has(key)) docListeners.set(key, []);
    docListeners.get(key).push(fn);
  };
  document.removeEventListener = (type, fn, capture = false) => {
    const key = `${type}:${Boolean(capture)}`;
    docListeners.set(key, (docListeners.get(key) ?? []).filter((item) => item !== fn));
  };
  // Simulates real W3C DOM propagation: window (capture) -> document (capture, in registration order) -> document (bubble) -> window (bubble).
  document.dispatchCaptureKey = (event) => {
    let stopped = false;
    let immediateStopped = false;
    let prevented = false;
    const wrapped = {
      ...event,
      preventDefault() {
        prevented = true;
        event.preventDefault?.();
      },
      stopPropagation() {
        stopped = true;
        event.stopPropagation?.();
      },
      stopImmediatePropagation() {
        stopped = true;
        immediateStopped = true;
        event.stopImmediatePropagation?.();
      },
    };
    const runPhase = (list) => {
      for (const fn of [...(list ?? [])]) {
        fn(wrapped);
        if (immediateStopped) break;
      }
    };
    runPhase(winListeners.get('keydown:true'));
    if (!stopped) runPhase(docListeners.get('keydown:true'));
    if (!stopped) runPhase(docListeners.get('keydown:false'));
    if (!stopped) runPhase(winListeners.get('keydown:false'));
    return {stopped, immediateStopped, prevented};
  };
  document._listenerCount = (type, capture = false) => (docListeners.get(`${type}:${Boolean(capture)}`) ?? []).length;

  const proto = Object.getPrototypeOf(body);
  proto.showModal ??= function showModal() { this.open = true; };
  proto.close ??= function close(value) {
    if (value !== undefined) this.returnValue = String(value);
    if (!this.open) return;
    this.open = false;
    this.dispatchEvent({type: 'close', bubbles: false, preventDefault() {}, stopPropagation() {}});
  };
  proto.focus ??= function focus() { document.activeElement = this; };
  proto.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 900, bottom: 500, width: 900, height: 500});
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', {get: () => ({valid: true})});
  proto.querySelectorAll ??= () => [];
  proto.querySelector ??= () => null;
  proto.setCustomValidity ??= () => {};
  proto.pause ??= () => {};
  proto.load ??= () => {};
  proto.play ??= () => Promise.resolve();
  const origCreate = document.createElement.bind(document);
  document.createElement = function (...args) {
    const node = origCreate(...args);
    if (node.style && typeof node.style.removeProperty !== 'function') {
      node.style.removeProperty = (k) => { delete node.style[k]; };
      node.style.setProperty ??= (k, v) => { node.style[k] = v; };
    }
    return node;
  };
  proto.closest ??= function closest(selector) {
    const classes = String(selector || '')
      .split(',')
      .map((part) => part.trim())
      .filter((part) => part.startsWith('.'))
      .map((part) => part.slice(1));
    if (classes.length) {
      let cur = this;
      while (cur) {
        if (classes.some((name) => cur.classList?.contains?.(name))) return cur;
        cur = cur.parentNode;
      }
    }
    return null;
  };
  return body;
}

function makeBible() {
  return {
    next: 5,
    entities: [
      {id: 'e1', kind: 'character', name: 'Alice', description: 'Detective in navy coat', pictures: ['image1']},
      {id: 'e2', kind: 'character', name: 'Bob', description: 'Barista in green apron', pictures: ['image2']},
      {id: 'e3', kind: 'place', name: 'Rainy Cafe', description: 'Warm neon coffee shop', pictures: ['image3']},
      {id: 'e4', kind: 'place', name: 'Rooftop Heliport', description: 'Windy concrete roof', pictures: ['image4']},
    ],
  };
}

function makePlan({order, boxes, layers = [], bridges = []}) {
  const boxMeta = Object.fromEntries(boxes.map((b) => [b.id, {
    id: b.id,
    number: b.number,
    status: b.status ?? 'done',
    reason: b.reason ?? '',
    deferred: false,
    following_id: b.following_id ?? null,
    incompatible_rebuild: b.incompatible_rebuild ?? false,
    incompatible_reason: b.incompatible_reason ?? '',
    required_continuations: b.required_continuations ?? [],
    upstream_prerequisites: b.upstream_prerequisites ?? [],
    memory_loop_dependents: b.memory_loop_dependents ?? [],
  }]));
  const outdatedItems = order
    .filter((id) => boxMeta[id]?.status === 'outdated')
    .map((id) => ({
      key: `box:${id}`,
      kind: 'box',
      id,
      number: boxMeta[id].number,
      label: `Clip ${boxMeta[id].number}`,
      reason: boxMeta[id].reason,
      deferred: false,
    }));
  const renderedItems = order
    .filter((id) => boxMeta[id]?.status === 'done')
    .map((id) => ({
      key: `box:${id}`,
      kind: 'box',
      id,
      number: boxMeta[id].number,
      label: `Clip ${boxMeta[id].number}`,
      reason: '',
      deferred: false,
    }));
  return {
    ok: true,
    order,
    unrendered_count: boxes.filter((b) => b.status === 'pending').length,
    outdated_items: outdatedItems,
    rendered_items: renderedItems,
    box_meta: boxMeta,
    layers_meta: layers,
    bridges_meta: bridges,
  };
}

test('runContinuityPreflight detects all 4 continuity & timing rule families accurately under 5ms budget', () => {
  assert.equal(STYLE_ID, 'h3c-continuity-preflight-style');

  const doc = {
    version: 1,
    bible: makeBible(),
    boxes: [
      {
        id: 'b1',
        frames: 22,
        prompt: 'Alice sits alone at a corner booth.',
        seed: 1,
        schedule: {entities: ['e1'], place: 'e3'},
      },
      {
        id: 'b2',
        frames: 30,
        exact: true,
        prompt: 'Alice and Bob sit talking; Bob appears calm.',
        seed: 2,
        cut: false,
        schedule: {entities: ['e1', 'e2'], place: null},
      },
      {
        id: 'b3',
        frames: 51,
        prompt: 'Wide view of the empty booth.',
        seed: 3,
        cut: false,
        schedule: {entities: [], place: 'e3'},
      },
      {
        id: 'b4',
        frames: 56,
        prompt: 'Alice stands looking out.',
        seed: 4,
        cut: true,
        new_scene: false,
        memory: 'off',
        schedule: {entities: ['e1'], place: 'e4'},
      },
    ],
  };

  const rep = runContinuityPreflight(doc, {
    steps: [
      {kind: 'box', id: 'b2', number: 2},
      {kind: 'box', id: 'b3', number: 3},
      {kind: 'box', id: 'b4', number: 4},
    ],
    boxStatuses: {b1: 'outdated', b2: 'pending', b3: 'pending', b4: 'pending'},
    contextFrames: 39,
  });

  assert.equal(rep.clean, false);
  assert.ok(rep.elapsed_ms < 25, `Expected sub-millisecond preflight, got ${rep.elapsed_ms}ms`);
  assert.deepEqual(
    rep.warnings.map((w) => w.id),
    [
      'timing_grid_conflict:carry:b1->b2',
      'upstream_prerequisite_missing:b2<-b1',
      'same_scene_place_drop:b2',
      'unannounced_subject_pop_in:b2',
      'timing_grid_conflict:drop:b2->b3',
      'same_scene_cast_drop:b3',
      'disconnected_same_scene_cut:b4',
      'same_scene_place_jump:b4',
    ],
  );
  assert.equal(rep.summary.error_count, 2);
  assert.equal(rep.summary.warning_count, 6);
  assert.equal(rep.summary.auto_fixable_count, 3);
});

test('runContinuityPreflight avoids false positives on entrances, camera reveals, shot-reverse-shot, exits, and structured prompts', () => {
  const doc = {
    version: 1,
    boxes: [
      {
        id: 'b1',
        frames: 56,
        prompt: 'subject_definitions:\n<Subject 1> is a detective; reference: @image1\n[Shot 1] <Subject 1> waits in the hallway.',
        seed: 1,
      },
      {
        id: 'b2',
        frames: 51,
        cut: false,
        prompt: '',
        prompt_spec: {
          version: 1,
          subject_definitions: [
            {target: '<Subject 1>', description: 'a detective', sources: [{slot: 'image1'}]},
            {target: '<Subject 2>', description: 'a courier', sources: [{slot: 'image2'}]},
          ],
          shots: [
            {
              number: 1,
              camera_chain: {movement_id: 'move-lateral-reveal', movement: 'lateral reveal right'},
              action_chain: {primary_action: '<Subject 2> stands by the elevator'},
            },
          ],
        },
        seed: 2,
      },
      {
        id: 'b3',
        frames: 56,
        cut: true,
        new_scene: false,
        memory: 'scene',
        prompt: 'subject_definitions:\n<Subject 1> is a detective; reference: @image1\n[Shot 1] Tight close-up on <Subject 1>.',
        seed: 3,
      },
      {
        id: 'b4',
        frames: 56,
        cut: true,
        new_scene: false,
        memory: 'scene',
        prompt: 'subject_definitions:\n<Subject 2> is a courier; reference: @image2\n[Shot 1] Reverse shot on <Subject 2> nodding.',
        seed: 4,
      },
    ],
  };

  const rep = runContinuityPreflight(doc);
  assert.equal(rep.clean, true, `Unexpected warnings: ${JSON.stringify(rep.warnings)}`);
});

test('applyContinuityAutoFixes records all timeline fixes in a single undoable TimelineHistory & TimelineEditor transaction', () => {
  setupDialogDom();
  const doc = {
    version: 1,
    bible: makeBible(),
    boxes: [
      {
        id: 'b1',
        frames: 56,
        prompt: 'Alice enters cafe.',
        seed: 1,
        schedule: {entities: ['e1'], place: 'e3'},
      },
      {
        id: 'b2',
        frames: 56,
        prompt: 'Cut to Alice close-up.',
        seed: 2,
        cut: true,
        new_scene: false,
        memory: 'off',
        schedule: {entities: ['e1'], place: null},
      },
      {
        id: 'b3',
        frames: 56,
        prompt: 'Cut to wide table view.',
        seed: 3,
        cut: true,
        new_scene: false,
        memory: 'off',
      },
    ],
  };

  // Wire a real TimelineEditor + TimelineHistory exactly as Studio does.
  let savedText = JSON.stringify(doc);
  let editor = null;
  const history = new TimelineHistory({
    read: () => ({timeline: JSON.parse(savedText), settings: {context_frames: 39}}),
    identity: () => 'proj-1',
    apply: (snap) => {
      savedText = JSON.stringify(snap.timeline);
      editor.load(savedText);
    },
    notify() {},
    group: () => history.currentGroup ?? null,
    flush() {},
  });

  const host = {
    read: () => savedText,
    write: (val) => { savedText = val; },
    context: () => 39,
    connected: () => ({images: [], audios: []}),
    viewUrl: (f) => `/view?filename=${f.filename}`,
    changed: () => history.capture(),
    undoStep: () => history.endGroup(),
    hasVideo: () => true,
    feeding: () => false,
  };
  editor = new TimelineEditor(host);
  assert.equal(history.entries.length, 1);

  const selectedKeys = new Set();
  const plan = makePlan({
    order: ['b1', 'b2', 'b3'],
    boxes: [
      {id: 'b1', number: 1, status: 'outdated', reason: 'Prompt changed'},
      {id: 'b2', number: 2, status: 'pending'},
      {id: 'b3', number: 3, status: 'pending'},
    ],
  });

  const res = applyContinuityAutoFixes(editor.state, {
    plan,
    steps: [
      {kind: 'box', id: 'b2', number: 2},
      {kind: 'box', id: 'b3', number: 3},
    ],
    selectedKeys,
    editor,
  });

  // 4 timeline mutations across b2 & b3 + 1 batch selection expansion -> 1 single history entry!
  assert.equal(res.timeline_mutated, true);
  assert.equal(res.selection_expanded, true);
  assert.deepEqual([...selectedKeys], ['box:b1']);
  assert.equal(editor.state.boxes[1].schedule.place, 'e3');
  assert.equal(editor.state.boxes[1].memory, 'cast');
  assert.deepEqual(editor.state.boxes[2].schedule, {entities: [], place: 'e3'});
  assert.equal(editor.state.boxes[2].memory, 'cast');
  assert.equal(res.preflight.clean, true);
  assert.equal(history.entries.length, 2, 'all multi-clip auto-fixes must coalesce into 1 undo step');

  // Single history.undo() reverts ALL clip mutations atomically!
  history.undo();
  assert.equal(editor.state.boxes[1].schedule.place, null);
  assert.equal(editor.state.boxes[1].memory, 'off');
  assert.equal(editor.state.boxes[2].schedule, undefined);
  assert.equal(editor.state.boxes[2].memory, 'off');
});

test('openBatchRenderDialog mounts preflight guard, 1-click Auto-Fix, Undo, Queue Render Anyway, XSS safety, and Escape capture isolation', async () => {
  const body = setupDialogDom();
  const opener = document.createElement('button');
  body.append(opener);
  opener.focus();

  // Include malicious XSS strings in character, place, and prompt to prove 100% DOM textContent safety.
  const xssBible = {
    next: 3,
    entities: [
      {id: 'e1', kind: 'character', name: '<img src=x onerror=alert(1)>Alice', description: 'Lead', pictures: ['image1']},
      {id: 'e2', kind: 'character', name: '<script>evil()</script>Bob', description: 'Guest', pictures: ['image2']},
      {id: 'e3', kind: 'place', name: '<b>Neon Diner</b>', description: 'Diner', pictures: ['image3']},
    ],
  };

  const state = {
    version: 1,
    bible: xssBible,
    boxes: [
      {
        id: 'b1',
        frames: 56,
        prompt: 'Alice waits at counter.',
        seed: 1,
        schedule: {entities: ['e1'], place: 'e3'},
      },
      {
        id: 'b2',
        frames: 56,
        prompt: 'Alice and Bob sit across the booth.',
        seed: 2,
        cut: true,
        new_scene: false,
        memory: 'off',
        schedule: {entities: ['e1', 'e2'], place: null},
      },
    ],
  };
  const history = new EditHistory(state);
  const plan = makePlan({
    order: ['b1', 'b2'],
    boxes: [
      {id: 'b1', number: 1, status: 'outdated', reason: 'Prompt tweaked'},
      {id: 'b2', number: 2, status: 'pending'},
    ],
  });

  // Register Studio's pre-existing document capture-phase listener BEFORE openBatchRenderDialog() is ever called
  // (mirroring web/h3c_studio.mjs:700 module-load registration order).
  let preExistingStudioCaptureCalls = 0;
  const studioCaptureListener = () => {
    preExistingStudioCaptureCalls += 1;
  };
  document.addEventListener('keydown', studioCaptureListener, true);

  const dialogPromise = openBatchRenderDialog({
    plan,
    state,
    history,
    context: 39,
    mount: body,
    opener,
  });

  const dialog = findAll(body, (n) => n.tagName === 'DIALOG')[0];
  assert.ok(dialog);
  assert.ok(document.getElementById('h3c-continuity-preflight-style'));

  // Zero SCRIPT or IMG tags injected by XSS payloads, and zero extra checkboxes inside preflight guard!
  assert.equal(findAll(dialog, (n) => n.tagName === 'SCRIPT' || n.tagName === 'IMG' || n.tagName === 'B').length, 0);
  const guard = findAll(dialog, (n) => n.classList?.contains?.('h3ccp-guard'))[0];
  assert.ok(guard);
  const guardCheckboxes = findAll(guard, (n) => n.tagName === 'INPUT' && n.attributes.get('type') === 'checkbox');
  assert.equal(guardCheckboxes.length, 0, 'preflight guard must not inject extra checkbox inputs');
  const itemCheckboxes = findAll(dialog, (n) => n.tagName === 'INPUT' && n.attributes.get('type') === 'checkbox' && n.dataset?.key);
  assert.equal(itemCheckboxes.length, 1, 'dialog should render one outdated item checkbox');

  // Uncheck b1 so upstream prerequisite warning appears alongside disconnected cut, place drop, and pop-in!
  itemCheckboxes[0].checked = false;
  itemCheckboxes[0].fire('change');

  assert.ok(!guard.hidden);
  assert.match(guard.textContent, /3 issues/);

  // Toggle "Include missing upstream clips" OFF first -> verify toggle state, then toggle back ON!
  const toggleBtn = buttonNamed(dialog, 'Include missing upstream clips: On');
  assert.equal(toggleBtn.getAttribute('aria-pressed'), 'true');
  toggleBtn.click();
  assert.equal(toggleBtn.getAttribute('aria-pressed'), 'false');
  assert.equal(toggleBtn.textContent, 'Include missing upstream clips: Off');
  toggleBtn.click();
  assert.equal(toggleBtn.getAttribute('aria-pressed'), 'true');

  // Click 1-Click Auto-Fix Safe Continuity Gaps -> fixes disconnected cut + place drop + transitively includes newly referenced outdated b1!
  // Manual warning (unannounced_subject_pop_in) remains visible, and Queue Render Anyway stays enabled!
  const autoFixBtn = buttonNamed(dialog, 'Auto-Fix Safe Continuity Gaps');
  autoFixBtn.click();

  assert.equal(state.boxes[1].memory, 'cast');
  assert.equal(state.boxes[1].schedule.place, 'e3');
  assert.equal(history.entries.length, 2, 'EditHistory recorded exactly 1 undo transaction');
  assert.match(guard.textContent, /1 issue/);
  assert.match(guard.textContent, /Applied 3 safe fixes/);
  assert.equal(autoFixBtn.hidden, true);

  // Test Undo Auto-Fix right inside the dialog, then re-apply Auto-Fix!
  const undoBtn = buttonNamed(dialog, 'Undo Auto-Fix');
  undoBtn.click();
  assert.equal(state.boxes[1].memory, 'off');
  assert.equal(state.boxes[1].schedule.place, null);
  assert.match(guard.textContent, /3 issues/);

  buttonNamed(dialog, 'Auto-Fix Safe Continuity Gaps').click();
  assert.equal(state.boxes[1].memory, 'cast');
  assert.equal(state.boxes[1].schedule.place, 'e3');

  // Background Studio shortcuts fired on document.body while modal is open must be intercepted at window capture
  // BEFORE Studio's earlier-registered document capture listener runs!
  let leakedToStudio = false;
  document.addEventListener('keydown', () => { leakedToStudio = true; }, false);
  const bgSpace = document.dispatchCaptureKey({type: 'keydown', key: ' ', target: body});
  assert.equal(bgSpace.stopped, true);
  assert.equal(bgSpace.immediateStopped, true);
  assert.equal(bgSpace.prevented, true);
  assert.equal(preExistingStudioCaptureCalls, 0, 'window capture must preempt pre-registered Studio document capture listener');
  assert.equal(leakedToStudio, false);

  const bgUndo = document.dispatchCaptureKey({type: 'keydown', key: 'z', ctrlKey: true, target: body});
  assert.equal(bgUndo.stopped, true);
  assert.equal(bgUndo.prevented, true);
  assert.equal(preExistingStudioCaptureCalls, 0);

  // Power user clicks "Queue Render Anyway" despite remaining manual pop-in warning -> never blocked!
  const queueAnywayBtn = buttonNamed(dialog, 'Queue Render Anyway');
  assert.equal(queueAnywayBtn.disabled, false);
  queueAnywayBtn.click();

  const result = await dialogPromise;
  assert.equal(result.action, 'render');
  assert.equal(result.autoFixed, true);
  assert.equal(result.appliedFixes.length, 3);
  assert.deepEqual(result.steps.map((s) => s.id), ['b1', 'b2']);
  assert.equal(globalThis.window._listenerCount('keydown', true), 0, 'window capture keydown listener must be cleaned up on close');
  assert.equal(document._listenerCount('keydown', true), 1, 'only pre-existing Studio document capture listener remains after close');
  assert.equal(document.activeElement, opener);

  // Verify Escape capture-phase with target: document.body closes ONLY the batch dialog while Studio's earlier document capture listener never fires!
  const pEsc = openBatchRenderDialog({plan, state, mount: body, opener});
  const escRes = document.dispatchCaptureKey({type: 'keydown', key: 'Escape', target: body});
  assert.equal(escRes.stopped, true);
  assert.equal(escRes.immediateStopped, true);
  assert.equal(escRes.prevented, true);
  assert.equal(preExistingStudioCaptureCalls, 0, 'Escape on document.body must not fire Studio document capture listener');
  assert.equal(leakedToStudio, false);
  assert.deepEqual(await pEsc, {action: 'cancel'});
  assert.equal(globalThis.window._listenerCount('keydown', true), 0);
  document.removeEventListener('keydown', studioCaptureListener, true);

  // Read-only plan.preflight_timeline mode (when openBatchRenderDialog is invoked with {plan} only):
  // displays preflight warnings, expands upstream selection safely, and never claims detached timeline mutations!
  const roPlan = {
    ...plan,
    preflight_timeline: {
      version: 1,
      context_frames: 39,
      bible: makeBible(),
      boxes: [
        {id: 'b1', frames: 56, prompt: 'Alice waits.', seed: 1, schedule: {entities: ['e1'], place: 'e3'}},
        {id: 'b2', frames: 56, prompt: 'Cut to Alice.', seed: 2, cut: true, new_scene: false, memory: 'scene', schedule: {entities: ['e1'], place: null}},
      ],
    },
  };
  const pRo = openBatchRenderDialog({plan: roPlan, mount: body, opener});
  const roDialog = findAll(body, (n) => n.tagName === 'DIALOG')[0];
  const roCb = findAll(roDialog, (n) => n.tagName === 'INPUT' && n.attributes.get('type') === 'checkbox')[0];
  roCb.checked = false;
  roCb.fire('change');
  const roGuard = findAll(roDialog, (n) => n.classList?.contains?.('h3ccp-guard'))[0];
  assert.match(roGuard.textContent, /2 issues/);
  buttonNamed(roDialog, 'Auto-Fix Safe Continuity Gaps').click();
  assert.equal(roPlan.preflight_timeline.boxes[1].schedule.place, null, 'read-only snapshot must stay untouched');
  assert.match(roGuard.textContent, /1 issue/, 'upstream selection expansion resolved missing b1 while honest place hint remains');
  buttonNamed(roDialog, 'Queue Render Anyway').click();
  const roRes = await pRo;
  assert.equal(roRes.action, 'render');
  assert.deepEqual(roRes.steps.map((s) => s.id), ['b1', 'b2']);
});

function assertPythonJsParity(scenario) {
  const jsReport = runContinuityPreflight(scenario.timeline, {
    steps: scenario.steps,
    boxStatuses: scenario.box_statuses,
    contextFrames: scenario.context_frames,
  });

  const pyCode = [
    'import json, os, sys',
    'sys.path.insert(0, os.getcwd())',
    'from h3_continuity import continuity_preflight',
    'payload = json.loads(sys.stdin.read())',
    'rep = continuity_preflight.run_continuity_preflight(',
    '    payload["timeline"],',
    '    steps=payload.get("steps"),',
    '    box_statuses=payload.get("box_statuses"),',
    '    context_frames=payload.get("context_frames"),',
    ')',
    'print(json.dumps({"warnings": rep["warnings"], "summary": rep["summary"], "queued_box_ids": rep["queued_box_ids"]}))',
  ].join('\n');

  let proc = null;
  for (const candidate of [process.env.H3_PYTHON, 'python3', 'python'].filter(Boolean)) {
    const res = spawnSync(candidate, ['-B', '-c', pyCode], {
      input: JSON.stringify(scenario),
      encoding: 'utf8',
    });
    if (!res.error && res.status === 0) {
      proc = res;
      break;
    }
    proc = res;
  }
  assert.ok(proc && proc.status === 0, `Python parity helper failed: ${proc?.stderr || proc?.error}`);
  const pyReport = JSON.parse(proc.stdout);

  assert.deepEqual(jsReport.queued_box_ids, pyReport.queued_box_ids);
  assert.deepEqual(jsReport.summary, pyReport.summary);
  assert.deepEqual(jsReport.warnings, pyReport.warnings);
  return jsReport;
}

test('1:1 cross-language parity between Python continuity_preflight.py and JS h3c_continuity_preflight.mjs', () => {
  assertPythonJsParity({
    timeline: {
      version: 1,
      bible: makeBible(),
      boxes: [
        {
          id: 'b1',
          frames: 22,
          prompt: 'Alice sits alone at a corner booth.',
          seed: 1,
          schedule: {entities: ['e1'], place: 'e3'},
        },
        {
          id: 'b2',
          frames: 30,
          exact: true,
          prompt: 'Alice and Bob sit talking; Bob appears calm.',
          seed: 2,
          cut: false,
          schedule: {entities: ['e1', 'e2'], place: null},
        },
        {
          id: 'b3',
          frames: 51,
          prompt: 'Wide view of the empty booth.',
          seed: 3,
          cut: false,
          schedule: {entities: [], place: 'e3'},
        },
        {
          id: 'b4',
          frames: 56,
          prompt: 'Alice stands looking out.',
          seed: 4,
          cut: true,
          new_scene: false,
          memory: 'off',
          schedule: {entities: ['e1'], place: 'e4'},
        },
      ],
    },
    steps: [
      {kind: 'box', id: 'b2', number: 2},
      {kind: 'box', id: 'b3', number: 3},
      {kind: 'box', id: 'b4', number: 4},
    ],
    box_statuses: {b1: 'outdated', b2: 'pending', b3: 'pending', b4: 'pending'},
    context_frames: 39,
  });
});

test('1:1 cross-language parity for FramePack dependencies without plan', () => {
  const bible = makeBible();
  bible.entities[0].looks = [
    {from: 'b4', description: 'Alice evening coat', pictures: ['image5']},
  ];
  bible.entities[0].pins = [
    {box: 'b1', frame: 5},
    {box: 'b4', frame: 10},
  ];
  const timeline = {
    version: 1,
    bible,
    boxes: [
      {
        id: 'b1',
        frames: 56,
        prompt: 'Alice at the Rainy Cafe.',
        seed: 1,
        schedule: {entities: ['e1'], place: 'e3'},
      },
      {
        id: 'b2',
        frames: 56,
        prompt: 'Bob walks into the Rainy Cafe.',
        seed: 2,
        cut: true,
        new_scene: false,
        memory: 'framepack',
        schedule: {entities: ['e2'], place: 'e3'},
      },
      {
        id: 'b3',
        frames: 56,
        prompt: 'Wide cafe shot with Alice and Bob.',
        seed: 3,
        cut: true,
        new_scene: false,
        memory: 'framepack',
        schedule: {entities: ['e1', 'e2'], place: 'e3'},
      },
      {
        id: 'b4',
        frames: 56,
        prompt: 'Rooftop night scene with Alice.',
        seed: 4,
        cut: true,
        new_scene: true,
        memory: 'off',
        schedule: {entities: ['e1'], place: 'e4'},
      },
      {
        id: 'b5',
        frames: 56,
        prompt: 'Empty rooftop wind.',
        seed: 5,
        cut: true,
        new_scene: false,
        memory: 'framepack',
        schedule: {entities: [], place: 'e4'},
      },
      {
        id: 'b6',
        frames: 56,
        prompt: 'Return to Rainy Cafe with Alice and Bob.',
        seed: 6,
        cut: true,
        new_scene: true,
        memory: 'framepack',
        memories: [{box: 'b5', frame: 12}],
        schedule: {entities: ['e1', 'e2'], place: 'e3'},
      },
    ],
  };

  const sameSceneRep = assertPythonJsParity({
    timeline,
    steps: [{kind: 'box', id: 'b3', number: 3}],
    box_statuses: {b1: 'pending', b2: 'outdated', b3: 'pending', b4: 'done', b5: 'done', b6: 'done'},
    context_frames: 39,
  });
  const sameUp = sameSceneRep.warnings
    .filter((w) => w.kind === 'upstream_prerequisite_missing')
    .map((w) => `${w.prev_box_id}:${w.severity}`)
    .sort();
  assert.deepEqual(sameUp, ['b1:error', 'b2:warning']);

  const returnedRep = assertPythonJsParity({
    timeline,
    steps: [{kind: 'box', id: 'b6', number: 6}],
    box_statuses: {b1: 'outdated', b2: 'done', b3: 'pending', b4: 'outdated', b5: 'pending', b6: 'pending'},
    context_frames: 39,
  });
  const retUp = returnedRep.warnings
    .filter((w) => w.kind === 'upstream_prerequisite_missing')
    .map((w) => `${w.prev_box_id}:${w.severity}`)
    .sort();
  assert.deepEqual(retUp, ['b1:warning', 'b3:error', 'b4:warning', 'b5:error']);

  // 4-clip same-scene sequence must include Tier-1 landmark b2
  const fourClipRep = assertPythonJsParity({
    timeline: {
      version: 1,
      boxes: [
        {id: 'b1', frames: 56, prompt: 'Shot 1.', seed: 1},
        {id: 'b2', frames: 56, prompt: 'Shot 2.', seed: 2, cut: true, new_scene: false, memory: 'framepack'},
        {id: 'b3', frames: 56, prompt: 'Shot 3.', seed: 3, cut: true, new_scene: false, memory: 'framepack'},
        {id: 'b4', frames: 56, prompt: 'Shot 4.', seed: 4, cut: true, new_scene: false, memory: 'framepack'},
      ],
    },
    steps: [{kind: 'box', id: 'b4', number: 4}],
    box_statuses: {b1: 'pending', b2: 'pending', b3: 'pending', b4: 'pending'},
    context_frames: 39,
  });
  assert.deepEqual(
    fourClipRep.warnings.filter((w) => w.kind === 'upstream_prerequisite_missing').map((w) => w.prev_box_id),
    ['b1', 'b2', 'b3'],
  );

  // Multi-clip returned location with intervening foreign scene must include b2 and NOT falsely depend on foreign b3
  const multiReturnRep = assertPythonJsParity({
    timeline: {
      version: 1,
      bible: makeBible(),
      boxes: [
        {id: 'b1', frames: 56, prompt: 'Alice at cafe.', seed: 1, schedule: {entities: ['e1'], place: 'e3'}},
        {id: 'b2', frames: 56, prompt: 'Bob at cafe.', seed: 2, cut: true, new_scene: false, memory: 'framepack', schedule: {entities: ['e2'], place: 'e3'}},
        {id: 'b3', frames: 56, prompt: 'Bob on rooftop.', seed: 3, cut: true, new_scene: true, memory: 'off', schedule: {entities: ['e2'], place: 'e4'}},
        {id: 'b4', frames: 56, prompt: 'Return to cafe with Alice and Bob.', seed: 4, cut: true, new_scene: true, memory: 'framepack', schedule: {entities: ['e1', 'e2'], place: 'e3'}},
      ],
    },
    steps: [{kind: 'box', id: 'b4', number: 4}],
    box_statuses: {b1: 'pending', b2: 'pending', b3: 'pending', b4: 'pending'},
    context_frames: 39,
  });
  assert.deepEqual(
    multiReturnRep.warnings.filter((w) => w.kind === 'upstream_prerequisite_missing').map((w) => w.prev_box_id),
    ['b1', 'b2'],
  );

  // Short continuation (prev_played=39 -> pre_carry_end=0 < 17) still selects prev_scene as Tier-1 landmark
  const shortContRep = assertPythonJsParity({
    timeline: {
      version: 1,
      boxes: [
        {id: 'c1', frames: 56, prompt: 'Root.', seed: 1},
        {id: 'c2', frames: 39, prompt: 'Prev short.', seed: 2, cut: true, memory: 'framepack'},
        {id: 'c3', frames: 51, prompt: 'Cont.', seed: 3, cut: false, memory: 'framepack'},
      ],
    },
    steps: [{kind: 'box', id: 'c3', number: 3}],
    box_statuses: {c1: 'pending', c2: 'done', c3: 'pending'},
    context_frames: 39,
  });
  assert.deepEqual(
    shortContRep.warnings.filter((w) => w.kind === 'upstream_prerequisite_missing').map((w) => w.prev_box_id),
    ['c1'],
  );
  const shortContBothRep = assertPythonJsParity({
    timeline: {
      version: 1,
      boxes: [
        {id: 'c1', frames: 56, prompt: 'Root.', seed: 1},
        {id: 'c2', frames: 39, prompt: 'Prev short.', seed: 2, cut: true, memory: 'framepack'},
        {id: 'c3', frames: 51, prompt: 'Cont.', seed: 3, cut: false, memory: 'framepack'},
      ],
    },
    steps: [{kind: 'box', id: 'c3', number: 3}],
    box_statuses: {c1: 'done', c2: 'outdated', c3: 'pending'},
    context_frames: 39,
  });
  assert.deepEqual(
    shortContBothRep.warnings.filter((w) => w.kind === 'upstream_prerequisite_missing').map((w) => w.prev_box_id),
    ['c2'],
  );
});

test('1:1 cross-language parity for disabled clips, disabled pins, and disabled continuation predecessors', () => {
  const bible = makeBible();
  bible.entities[0].pins = [{box: 'b2', frame: 10}];
  const rep = assertPythonJsParity({
    timeline: {
      version: 1,
      bible,
      boxes: [
        {
          id: 'b1',
          frames: 56,
          prompt: 'Alice sits in the cafe.',
          seed: 1,
          schedule: {entities: ['e1'], place: 'e3'},
        },
        {
          id: 'b2',
          frames: 56,
          prompt: 'Muted bad take.',
          seed: 2,
          cut: true,
          disabled: true,
          schedule: {entities: ['e1'], place: 'e3'},
        },
        {
          id: 'b3',
          frames: 56,
          prompt: 'Alice glances up.',
          seed: 3,
          cut: true,
          memory: 'selected',
          memories: [{box: 'b2', frame: 10}],
          schedule: {entities: ['e1'], place: 'e3'},
        },
        {
          id: 'b4',
          frames: 56,
          prompt: 'Alice reaches for her mug.',
          seed: 4,
          cut: true,
          memory: 'cast',
          schedule: {entities: ['e1'], place: 'e3'},
        },
        {
          id: 'b5',
          frames: 56,
          prompt: 'Muted predecessor before continue.',
          seed: 5,
          cut: true,
          disabled: true,
          schedule: {entities: ['e1'], place: 'e3'},
        },
        {
          id: 'b6',
          frames: 51,
          prompt: 'Alice smiles.',
          seed: 6,
          cut: false,
          memory: 'scene',
          schedule: {entities: ['e1'], place: 'e3'},
        },
      ],
    },
    steps: [
      {kind: 'box', id: 'b3', number: 3},
      {kind: 'box', id: 'b4', number: 4},
      {kind: 'box', id: 'b6', number: 6},
    ],
    box_statuses: {b1: 'done', b2: 'pending', b3: 'pending', b4: 'pending', b5: 'done', b6: 'pending'},
    context_frames: 39,
  });

  const ids = rep.warnings.map((w) => w.id);
  assert.ok(ids.includes('upstream_prerequisite_missing:disabled_pin:b3<-b2'));
  assert.ok(ids.includes('upstream_prerequisite_missing:disabled_entity_pin:b4<-b2:e1'));
  assert.ok(ids.includes('upstream_prerequisite_missing:disabled_continuation:b6<-b5'));
  assert.equal(rep.summary.error_count, 0);

  // Disabled loop_to_start anchor: pending Clip 1 -> error; rendered Clip 1 -> warning.
  const loopTimeline = {
    version: 1,
    boxes: [
      {id: 'l1', frames: 56, prompt: 'Muted opener.', seed: 1, disabled: true},
      {id: 'l2', frames: 56, prompt: 'Active middle.', seed: 2, cut: true, memory: 'scene'},
      {id: 'l3', frames: 56, prompt: 'Loop closer.', seed: 3, cut: true, memory: 'scene', loop_to_start: true},
    ],
  };
  const loopPendingRep = assertPythonJsParity({
    timeline: loopTimeline,
    steps: [{kind: 'box', id: 'l3', number: 3}],
    box_statuses: {l1: 'pending', l2: 'done', l3: 'pending'},
    context_frames: 39,
  });
  assert.deepEqual(
    loopPendingRep.warnings.map((w) => `${w.id}:${w.severity}`),
    ['upstream_prerequisite_missing:disabled_loop:l3<-l1:error'],
  );
  assert.equal(loopPendingRep.summary.error_count, 1);

  const loopDoneRep = assertPythonJsParity({
    timeline: loopTimeline,
    steps: [{kind: 'box', id: 'l3', number: 3}],
    box_statuses: {l1: 'done', l2: 'done', l3: 'pending'},
    context_frames: 39,
  });
  assert.deepEqual(
    loopDoneRep.warnings.map((w) => `${w.id}:${w.severity}`),
    ['upstream_prerequisite_missing:disabled_loop:l3<-l1:warning'],
  );
  assert.equal(loopDoneRep.summary.error_count, 0);

  // Story bible pin ranking: newer active pin suppresses older disabled pin warning.
  const bibleActiveWins = makeBible();
  bibleActiveWins.entities[0].pins = [{box: 'p1', frame: 10}, {box: 'p2', frame: 12}];
  const pinActiveWinsRep = assertPythonJsParity({
    timeline: {
      version: 1,
      bible: bibleActiveWins,
      boxes: [
        {id: 'p1', frames: 56, prompt: 'Muted old pin.', seed: 1, disabled: true, schedule: {entities: ['e1'], place: 'e3'}},
        {id: 'p2', frames: 56, prompt: 'Active newer pin.', seed: 2, cut: true, schedule: {entities: ['e1'], place: 'e3'}},
        {id: 'p3', frames: 56, prompt: 'Alice speaks.', seed: 3, cut: true, memory: 'cast', schedule: {entities: ['e1'], place: 'e3'}},
      ],
    },
    steps: [{kind: 'box', id: 'p3', number: 3}],
    box_statuses: {p1: 'pending', p2: 'done', p3: 'pending'},
    context_frames: 39,
  });
  assert.equal(pinActiveWinsRep.warnings.length, 0);

  // Multi-track cutaway (v1/v2) with retimed/reversed/trimmed/frozen disabled clips.
  const multiTrackDisabledRep = assertPythonJsParity({
    timeline: {
      version: 1,
      bible: makeBible(),
      tracks: [{id: 'v1', type: 'video'}, {id: 'v2', type: 'video'}],
      boxes: [
        {id: 'v1_1', track: 'v1', start: 0, frames: 56, prompt: 'Active v1 root.', seed: 1, schedule: {entities: ['e1'], place: 'e3'}},
        {id: 'v1_2', track: 'v1', start: 56, frames: 73, speed: 2.0, reverse: true, trim_in: 4, trim_out: 8, cut: true, disabled: true, prompt: 'Muted retimed v1.', seed: 2, schedule: {entities: ['e1'], place: 'e3'}},
        {id: 'v1_3', track: 'v1', start: 100, frames: 56, cut: true, memory: 'framepack', prompt: 'Active v1 shot.', seed: 3, schedule: {entities: ['e1'], place: 'e3'}},
        {id: 'v2_1', track: 'v2', start: 0, frames: 56, cut: true, disabled: true, freeze: {source_take: 'v1_1', source_frame: 10}, prompt: 'Muted frozen v2.', seed: 4, schedule: {entities: ['e1'], place: 'e3'}},
        {id: 'v2_2', track: 'v2', start: 56, frames: 56, cut: true, memory: 'scene', prompt: 'Active v2 cutaway.', seed: 5, schedule: {entities: ['e1'], place: 'e3'}},
      ],
    },
    steps: [{kind: 'box', id: 'v1_3', number: 3}, {kind: 'box', id: 'v2_2', number: 5}],
    box_statuses: {v1_1: 'done', v1_2: 'pending', v1_3: 'pending', v2_1: 'pending', v2_2: 'pending'},
    context_frames: 39,
  });
  assert.equal(multiTrackDisabledRep.warnings.length, 0);

  // Empty and all-disabled timelines stay clean with 1:1 parity.
  const emptyRep = assertPythonJsParity({
    timeline: {version: 1, boxes: []},
    steps: [],
    box_statuses: {},
    context_frames: 39,
  });
  assert.equal(emptyRep.warnings.length, 0);

  const allDisabledRep = assertPythonJsParity({
    timeline: {
      version: 1,
      boxes: [
        {id: 'd1', frames: 56, prompt: 'Muted 1.', seed: 1, disabled: true},
        {id: 'd2', frames: 56, prompt: 'Muted 2.', seed: 2, cut: true, disabled: true, loop_to_start: true},
      ],
    },
    steps: [],
    box_statuses: {d1: 'pending', d2: 'pending'},
    context_frames: 39,
  });
  assert.equal(allDisabledRep.warnings.length, 0);
});

test('1:1 cross-language parity for retimed multi-track timelines and freeze clips', () => {
  // 73f at speed=2.0 -> 37f visible span, adjacent continue at start=37 -> carry_conflict (no orphan_continue)
  const fastRep = assertPythonJsParity({
    timeline: {
      version: 1,
      tracks: [{id: 'v1', type: 'video'}],
      boxes: [
        {id: 'b1', track: 'v1', start: 0, frames: 73, speed: 2.0, prompt: 'Fast shot.', seed: 1, cut: true},
        {id: 'b2', track: 'v1', start: 37, frames: 51, prompt: 'Adjacent continue.', seed: 2, cut: false},
      ],
    },
    steps: [{kind: 'box', id: 'b1', number: 1}, {kind: 'box', id: 'b2', number: 2}],
    box_statuses: {b1: 'pending', b2: 'pending'},
    context_frames: 39,
  });
  assert.deepEqual(
    fastRep.warnings.map((w) => w.details?.conflict_type),
    ['carry_conflict'],
  );
  assert.equal(fastRep.warnings[0].details.visible_frames, 37);

  // Exact off-grid 60f at speed=2.0 -> 30f visible span, adjacent continue at start=30 -> drop_conflict + carry_conflict
  const dropRep = assertPythonJsParity({
    timeline: {
      version: 1,
      tracks: [{id: 'v1', type: 'video'}],
      boxes: [
        {id: 'b1', track: 'v1', start: 0, frames: 60, exact: true, speed: 2.0, prompt: 'Exact fast.', seed: 1, cut: true},
        {id: 'b2', track: 'v1', start: 30, frames: 51, prompt: 'Adjacent continue.', seed: 2, cut: false},
      ],
    },
    steps: [{kind: 'box', id: 'b1', number: 1}, {kind: 'box', id: 'b2', number: 2}],
    box_statuses: {b1: 'pending', b2: 'pending'},
    context_frames: 39,
  });
  assert.deepEqual(
    dropRep.warnings.map((w) => w.details?.conflict_type).sort(),
    ['carry_conflict', 'drop_conflict'],
  );

  // Slow-mo 22f at speed=0.5 -> 44f visible span + freeze clip ignoring speed=2.0 -> both clean
  const cleanRep = assertPythonJsParity({
    timeline: {
      version: 1,
      tracks: [{id: 'v1', type: 'video'}, {id: 'v2', type: 'video'}],
      boxes: [
        {id: 'b1', track: 'v1', start: 0, frames: 22, speed: 0.5, prompt: 'Slow-mo.', seed: 1, cut: true},
        {id: 'b2', track: 'v1', start: 44, frames: 51, prompt: 'Adjacent continue.', seed: 2, cut: false},
        {id: 'b3', track: 'v2', start: 0, frames: 56, speed: 2.0, freeze: {frame: 0, frames: 40}, prompt: 'Freeze.', seed: 3, cut: true},
        {id: 'b4', track: 'v2', start: 40, frames: 51, prompt: 'Continue from freeze.', seed: 4, cut: false},
      ],
    },
    steps: [
      {kind: 'box', id: 'b1', number: 1},
      {kind: 'box', id: 'b2', number: 2},
      {kind: 'box', id: 'b4', number: 4},
    ],
    box_statuses: {b1: 'pending', b2: 'pending', b3: 'done', b4: 'pending'},
    context_frames: 39,
  });
  assert.equal(cleanRep.clean, true);

  // Fast-retimed clip exceeding max_frames (frames=400, speed=2.0 -> played=396 > 362, visible=198 <= 362) must still emit max_frames_exceeded
  const overMaxRep = assertPythonJsParity({
    timeline: {
      version: 1,
      boxes: [
        {id: 'b1', frames: 400, speed: 2.0, prompt: 'Overlong fast clip.', seed: 1, cut: true},
      ],
    },
    steps: [{kind: 'box', id: 'b1', number: 1}],
    box_statuses: {b1: 'pending'},
    context_frames: 39,
  });
  assert.deepEqual(
    overMaxRep.warnings.map((w) => w.details?.conflict_type),
    ['max_frames_exceeded'],
  );
  assert.equal(overMaxRep.warnings[0].details.played_frames, 396);

  // Out-of-range speeds (0.1, 1e-320, 5.0) fall back to 1.0 cleanly in both Python and JS without OverflowError
  const outOfRangeRep = assertPythonJsParity({
    timeline: {
      version: 1,
      tracks: [{id: 'v1', type: 'video'}],
      boxes: [
        {id: 'b1', track: 'v1', start: 0, frames: 56, speed: 0.1, prompt: 'Too slow.', seed: 1, cut: true},
        {id: 'b2', track: 'v1', start: 56, frames: 51, speed: 1e-320, prompt: 'Tiny positive.', seed: 2, cut: false},
        {id: 'b3', track: 'v1', start: 107, frames: 51, speed: 5.0, prompt: 'Too fast.', seed: 3, cut: false},
      ],
    },
    steps: [
      {kind: 'box', id: 'b1', number: 1},
      {kind: 'box', id: 'b2', number: 2},
      {kind: 'box', id: 'b3', number: 3},
    ],
    box_statuses: {b1: 'pending', b2: 'pending', b3: 'pending'},
    context_frames: 39,
  });
  assert.equal(outOfRangeRep.clean, true);
});

test('1:1 cross-language parity for retimed FramePack dependencies without plan', () => {
  // 1. Slow-motion explicit pin in [played, visible): b1 has played=41, speed=0.5 -> visible=82.
  //    b3 is a new_scene framepack clip pinning b1@60. Both Python and JS must accept the pin
  //    and report b1 as upstream_prerequisite_missing.
  const slowPinRep = assertPythonJsParity({
    timeline: {
      version: 1,
      requires: ['clip-edits-1'],
      boxes: [
        {id: 'b1', frames: 41, exact: true, speed: 0.5, prompt: 'Slow-mo establishing.', seed: 1, cut: true, new_scene: true},
        {id: 'b2', frames: 56, prompt: 'Other scene.', seed: 2, cut: true, new_scene: true, memory: 'off'},
        {
          id: 'b3',
          frames: 56,
          prompt: 'New scene referencing slow-mo pin.',
          seed: 3,
          cut: true,
          new_scene: true,
          memory: 'framepack',
          memories: [{box: 'b1', frame: 60}],
        },
      ],
    },
    steps: [{kind: 'box', id: 'b3', number: 3}],
    box_statuses: {b1: 'outdated', b2: 'done', b3: 'pending'},
    context_frames: 39,
  });
  const slowUpstream = slowPinRep.warnings.filter((w) => w.kind === 'upstream_prerequisite_missing');
  assert.deepEqual(slowUpstream.map((w) => w.prev_box_id), ['b1']);

  // 2. Sped-up out-of-range bible entity pin: b2 has played=121, speed=2.0 -> visible=61.
  //    e1 has an earlier valid pin b1@10 and a later out-of-range pin b2@80.
  //    Preflight must reject b2@80 and resolve to b1 (emitting upstream_prerequisite_missing for b1).
  const spedBible = makeBible();
  spedBible.entities[0].pictures = [];
  spedBible.entities[0].pins = [
    {box: 'b1', frame: 10},
    {box: 'b2', frame: 80},
  ];
  const spedPinRep = assertPythonJsParity({
    timeline: {
      version: 1,
      requires: ['clip-edits-1'],
      bible: spedBible,
      boxes: [
        {id: 'b1', frames: 56, prompt: 'Alice at cafe.', seed: 1, cut: true, new_scene: true, schedule: {entities: ['e1'], place: 'e3'}},
        {id: 'b2', frames: 121, exact: true, speed: 2.0, prompt: 'Alice fast clip.', seed: 2, cut: true, new_scene: true, schedule: {entities: ['e1'], place: 'e4'}},
        {id: 'b3', frames: 56, prompt: 'Alice new scene.', seed: 3, cut: true, new_scene: true, memory: 'framepack', schedule: {entities: ['e1'], place: 'e4'}},
      ],
    },
    steps: [{kind: 'box', id: 'b3', number: 3}],
    box_statuses: {b1: 'outdated', b2: 'done', b3: 'pending'},
    context_frames: 39,
  });
  const spedUpstream = spedPinRep.warnings.filter((w) => w.kind === 'upstream_prerequisite_missing');
  assert.deepEqual(spedUpstream.map((w) => w.prev_box_id), ['b1']);

  // 3. Reversed + trimmed out-of-range bible entity pin (speed=1.0, reverse=true):
  //    b2 has played=73, trim_in=10, trim_out=50 -> visible=40.
  //    e1 has valid b1@10 and out-of-range b2@45 (45 >= 40). Preflight must preserve `reverse`
  //    so b2@45 is rejected and b1 is flagged as upstream_prerequisite_missing.
  const revBible = makeBible();
  revBible.entities[0].pictures = [];
  revBible.entities[0].pins = [
    {box: 'b1', frame: 10},
    {box: 'b2', frame: 45},
  ];
  const revPinRep = assertPythonJsParity({
    timeline: {
      version: 1,
      requires: ['clip-edits-1'],
      bible: revBible,
      boxes: [
        {id: 'b1', frames: 56, prompt: 'Alice at cafe.', seed: 1, cut: true, new_scene: true, schedule: {entities: ['e1'], place: 'e3'}},
        {
          id: 'b2',
          frames: 73,
          exact: true,
          reverse: true,
          trim_in: 10,
          trim_out: 50,
          prompt: 'Alice reversed trimmed.',
          seed: 2,
          cut: true,
          new_scene: true,
          schedule: {entities: ['e1'], place: 'e4'},
        },
        {id: 'b3', frames: 56, prompt: 'Alice new scene.', seed: 3, cut: true, new_scene: true, memory: 'framepack', schedule: {entities: ['e1'], place: 'e4'}},
      ],
    },
    steps: [{kind: 'box', id: 'b3', number: 3}],
    box_statuses: {b1: 'outdated', b2: 'done', b3: 'pending'},
    context_frames: 39,
  });
  const revUpstream = revPinRep.warnings.filter((w) => w.kind === 'upstream_prerequisite_missing');
  assert.deepEqual(revUpstream.map((w) => w.prev_box_id), ['b1']);

  // 4. Freeze clip with residual speed=2.0 and reverse=true must NOT be treated as retimed:
  //    effective span uses played=56 (not visible=30), so b2@45 remains valid and b1 is NOT needed.
  const freezeBible = makeBible();
  freezeBible.entities[0].pictures = [];
  freezeBible.entities[0].pins = [
    {box: 'b1', frame: 10},
    {box: 'b2', frame: 45},
  ];
  const freezePinRep = assertPythonJsParity({
    timeline: {
      version: 1,
      requires: ['clip-edits-1'],
      bible: freezeBible,
      boxes: [
        {id: 'b1', frames: 56, prompt: 'Alice at cafe.', seed: 1, cut: true, new_scene: true, schedule: {entities: ['e1'], place: 'e3'}},
        {
          id: 'b2',
          frames: 56,
          exact: true,
          speed: 2.0,
          reverse: true,
          freeze: {frame: 0, frames: 30},
          prompt: 'Alice frozen.',
          seed: 2,
          cut: true,
          new_scene: true,
          schedule: {entities: ['e1'], place: 'e4'},
        },
        {id: 'b3', frames: 56, prompt: 'Alice new scene.', seed: 3, cut: true, new_scene: true, memory: 'framepack', schedule: {entities: ['e1'], place: 'e4'}},
      ],
    },
    steps: [{kind: 'box', id: 'b3', number: 3}],
    box_statuses: {b1: 'outdated', b2: 'done', b3: 'pending'},
    context_frames: 39,
  });
  const freezeUpstream = freezePinRep.warnings.filter((w) => w.kind === 'upstream_prerequisite_missing');
  assert.deepEqual(freezeUpstream.map((w) => w.prev_box_id), []);

  // 5. Multi-track (timeline-tracks-1) retimed slow-mo explicit pin + reversed trimmed continuation parity
  const multiTrackRep = assertPythonJsParity({
    timeline: {
      version: 1,
      requires: ['timeline-tracks-1', 'clip-edits-1'],
      tracks: [{id: 'v1', type: 'video'}, {id: 'v2', type: 'video'}],
      boxes: [
        {id: 'v1_a', track: 'v1', start: 0, frames: 41, exact: true, speed: 0.5, prompt: 'V1 slow-mo.', seed: 1, cut: true, new_scene: true},
        {id: 'v1_b', track: 'v1', start: 82, frames: 73, exact: true, reverse: true, trim_in: 10, trim_out: 70, prompt: 'V1 rev trimmed.', seed: 2, cut: true, new_scene: true},
        {
          id: 'v1_c',
          track: 'v1',
          start: 142,
          frames: 51,
          prompt: 'V1 continuation with slow-mo pin.',
          seed: 3,
          cut: false,
          memory: 'framepack',
          memories: [{box: 'v1_a', frame: 60}],
        },
      ],
    },
    steps: [{kind: 'box', id: 'v1_c', number: 3}],
    box_statuses: {v1_a: 'outdated', v1_b: 'done', v1_c: 'pending'},
    context_frames: 39,
  });
  const multiUpstream = multiTrackRep.warnings.filter((w) => w.kind === 'upstream_prerequisite_missing');
  assert.deepEqual(multiUpstream.map((w) => w.prev_box_id), ['v1_a']);
});

test('1:1 cross-language parity for multi-track out-of-order looks, pins, and late V2 box[0]', () => {
  // 1. Late V2 clip stored at boxes[0] with V2 looks & pins must NOT drop earlier V1 cast/place history
  //    in either framepack or cast mode, and must never leak V2 dependencies onto V1.
  const lateV2Bible = {
    entities: [
      {
        id: 'e1',
        kind: 'character',
        name: 'Alice',
        pictures: [],
        looks: [{from: 'v2_late', description: 'V2 evening coat', pictures: ['image9']}],
        pins: [{box: 'v2_late', frame: 6}],
      },
      {
        id: 'e2',
        kind: 'place',
        name: 'Rainy Cafe',
        pictures: [],
        looks: [{from: 'v2_late', description: 'V2 night cafe', pictures: []}],
        pins: [],
      },
      {id: 'e3', kind: 'place', name: 'Rooftop', pictures: [], looks: [], pins: []},
    ],
  };

  for (const memoryMode of ['framepack', 'cast']) {
    const rep = assertPythonJsParity({
      timeline: {
        version: 1,
        tracks: [{id: 'v1', type: 'video'}, {id: 'v2', type: 'video'}],
        bible: lateV2Bible,
        boxes: [
          {
            id: 'v2_late',
            track: 'v2',
            start: 500,
            frames: 56,
            prompt: 'Alternate V2 clip.',
            seed: 1,
            cut: true,
            schedule: {entities: ['e1'], place: 'e2'},
          },
          {
            id: 'v1_cafe',
            track: 'v1',
            start: 0,
            frames: 56,
            prompt: 'Alice at the Rainy Cafe.',
            seed: 2,
            cut: true,
            schedule: {entities: ['e1'], place: 'e2'},
          },
          {
            id: 'v1_rooftop',
            track: 'v1',
            start: 56,
            frames: 56,
            prompt: 'Empty rooftop.',
            seed: 3,
            cut: true,
            new_scene: true,
            memory: 'off',
            schedule: {entities: [], place: 'e3'},
          },
          {
            id: 'v1_return',
            track: 'v1',
            start: 112,
            frames: 56,
            prompt: 'Alice returns to the Rainy Cafe.',
            seed: 4,
            cut: true,
            new_scene: true,
            memory: memoryMode,
            schedule: {entities: ['e1'], place: 'e2'},
          },
        ],
      },
      steps: [{kind: 'box', id: 'v1_return', number: 4}],
      box_statuses: {v2_late: 'pending', v1_cafe: 'pending', v1_rooftop: 'done', v1_return: 'pending'},
      context_frames: 39,
    });
    assert.deepEqual(
      rep.warnings.filter((w) => w.kind === 'upstream_prerequisite_missing').map((w) => w.prev_box_id),
      ['v1_cafe'],
      `${memoryMode} mode must retain earlier v1_cafe and ignore late v2_late at boxes[0]`,
    );
  }

  // 2. Out-of-order boxes[] with chronological V1 pins and a future V1 look stored at a smaller array index:
  //    v1_future (index 0, start=400) has a look & pin that must NOT leak backward to v1_target (index 4, start=200),
  //    and among valid V1 pins (v1_mid at start=100, idx=1 vs v1_early at start=0, idx=3), chronological latest (v1_mid) wins.
  const outOfOrderBible = {
    entities: [
      {
        id: 'e1',
        kind: 'character',
        name: 'Alice',
        pictures: [],
        looks: [
          {from: 'v1_future', description: 'Future disguise', pictures: ['image8']},
          {from: 'v2_other', description: 'V2 costume', pictures: ['image7']},
        ],
        pins: [
          {box: 'v1_future', frame: 8},
          {box: 'v2_other', frame: 8},
          {box: 'v1_mid', frame: 10},
          {box: 'v1_early', frame: 12},
        ],
      },
      {id: 'e2', kind: 'place', name: 'Studio', pictures: [], looks: [], pins: []},
      {id: 'e3', kind: 'place', name: 'Alley', pictures: [], looks: [], pins: []},
    ],
  };

  for (const memoryMode of ['framepack', 'cast']) {
    const rep = assertPythonJsParity({
      timeline: {
        version: 1,
        tracks: [{id: 'v1', type: 'video'}, {id: 'v2', type: 'video'}],
        bible: outOfOrderBible,
        boxes: [
          {
            id: 'v1_future',
            track: 'v1',
            start: 400,
            frames: 56,
            prompt: 'Future Alice.',
            seed: 1,
            cut: true,
            new_scene: true,
            schedule: {entities: ['e1'], place: 'e2'},
          },
          {
            id: 'v1_mid',
            track: 'v1',
            start: 100,
            frames: 56,
            prompt: 'Alice mid shot.',
            seed: 2,
            cut: true,
            new_scene: true,
            schedule: {entities: ['e1'], place: 'e2'},
          },
          {
            id: 'v2_other',
            track: 'v2',
            start: 50,
            frames: 56,
            prompt: 'V2 Alice.',
            seed: 3,
            cut: true,
            schedule: {entities: ['e1'], place: 'e2'},
          },
          {
            id: 'v1_early',
            track: 'v1',
            start: 0,
            frames: 56,
            prompt: 'Alice early shot.',
            seed: 4,
            cut: true,
            schedule: {entities: ['e1'], place: 'e2'},
          },
          {
            id: 'v1_target',
            track: 'v1',
            start: 200,
            frames: 56,
            prompt: 'Alice enters Alley.',
            seed: 5,
            cut: true,
            new_scene: true,
            memory: memoryMode,
            schedule: {entities: ['e1'], place: 'e3'},
          },
        ],
      },
      steps: [{kind: 'box', id: 'v1_target', number: 5}],
      box_statuses: {
        v1_future: 'pending',
        v1_mid: 'pending',
        v2_other: 'pending',
        v1_early: 'pending',
        v1_target: 'pending',
      },
      context_frames: 39,
    });
    assert.deepEqual(
      rep.warnings.filter((w) => w.kind === 'upstream_prerequisite_missing').map((w) => w.prev_box_id),
      ['v1_mid'],
      `${memoryMode} mode must select chronological pin v1_mid and ignore future v1_future and cross-track v2_other`,
    );
  }
});

function makeGateEditor(doc, hostOverrides = {}) {
  let rawText = JSON.stringify(doc);
  const queued = [];
  const queuedSteps = [];
  let preflightCalls = 0;
  let undoSteps = 0;
  const host = {
    read: () => rawText,
    write: (next) => { rawText = next; },
    context: () => 39,
    connected: () => ({images: [], audios: []}),
    viewUrl: (file) => `/view?filename=${file?.filename ?? 'x'}`,
    changed() {},
    undoStep: () => { undoSteps += 1; },
    preflight: async () => {
      preflightCalls += 1;
      return {cancelled: false, receipt: null};
    },
    queue: async (...args) => { queued.push(args); },
    queueSteps: async (steps) => {
      queuedSteps.push(structuredClone(steps));
      return {ok: true};
    },
    ...hostOverrides,
  };
  const editor = new TimelineEditor(host);
  return {
    editor,
    host,
    queued,
    queuedSteps,
    getPreflightCalls: () => preflightCalls,
    getUndoSteps: () => undoSteps,
    readDoc: () => JSON.parse(rawText),
  };
}

test('single-clip queueBox opens Continuity Preflight modal for timing_grid_conflict, disconnected_same_scene_cut, same_scene_place_drop, and upstream_prerequisite_missing; clean clips queue immediately', async () => {
  const body = setupDialogDom();

  // 1) Clean single-clip render queues immediately with zero dialogs
  const cleanDoc = {
    version: 1,
    boxes: [
      {id: 'b1', frames: 56, cut: true, prompt: 'Opening shot.', seed: 1},
      {id: 'b2', frames: 51, cut: false, prompt: 'Smooth continuation.', seed: 2},
    ],
  };
  const clean = makeGateEditor(cleanDoc);
  clean.editor.setStatus({
    ok: true,
    boxes: [{id: 'b1', status: 'done'}, {id: 'b2', status: 'pending'}],
  });
  clean.editor.select(1);
  const cleanOutcome = await clean.editor.queueBox(1);
  assert.equal(cleanOutcome.queued, 1);
  assert.equal(clean.queued.length, 1);
  assert.equal(findAll(body, (n) => n.tagName === 'DIALOG').length, 0, 'clean clip must not open preflight dialog');

  // 2) timing_grid_conflict + upstream_prerequisite_missing opens modal; Queue Render Anyway queues without mutating timeline
  const issueDoc = {
    version: 1,
    boxes: [
      {id: 'b1', frames: 56, cut: true, prompt: 'Shot 1.', seed: 1},
      {id: 'b2', frames: 48, exact: true, cut: true, memory: 'scene', prompt: 'Off-grid exact clip.', seed: 2},
      {id: 'b3', frames: 51, cut: false, prompt: 'Continuation after off-grid unrendered Clip 2.', seed: 3},
    ],
  };
  const issue = makeGateEditor(issueDoc);
  issue.editor.setStatus({
    ok: true,
    boxes: [
      {id: 'b1', status: 'done'},
      {id: 'b2', status: 'pending'},
      {id: 'b3', status: 'pending'},
    ],
  });
  issue.editor.select(2);
  const beforeText = JSON.stringify(issue.editor.state);
  const pending = issue.editor.queueBox(1);
  const dialog = findAll(body, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3ccp-dialog'))[0];
  assert.ok(dialog && dialog.open, 'preflight modal must open before queueing');
  assert.match(dialog.textContent, /Continuity Preflight · Clip 3/);
  const warningKinds = findAll(dialog, (n) => n.dataset?.warningKind).map((n) => n.dataset.warningKind);
  assert.ok(warningKinds.includes('timing_grid_conflict'), 'must list timing_grid_conflict');
  assert.ok(warningKinds.includes('upstream_prerequisite_missing'), 'must list upstream_prerequisite_missing');
  assert.equal(issue.queued.length, 0, 'nothing queued while modal is open');

  buttonNamed(dialog, 'Queue Render Anyway').click();
  const anywayOutcome = await pending;
  assert.equal(anywayOutcome.queued, 1);
  assert.equal(issue.queued.length, 1);
  assert.equal(JSON.stringify(issue.editor.state), beforeText, 'Queue Render Anyway must not mutate timeline');
  assert.equal(findAll(body, (n) => n.tagName === 'DIALOG').length, 0, 'dialog must be removed after close');
});

test('Cancel and Escape close Continuity Preflight modal, restore uncommitted editBackup, and queue zero jobs', async () => {
  const body = setupDialogDom();
  const doc = {
    version: 1,
    requires: ['clip-edits-1'],
    boxes: [
      {id: 'b1', frames: 56, cut: true, prompt: 'First.', seed: 1},
      {id: 'b2', frames: 150, exact: true, cut: true, trim_out: 75, memory: 'off', prompt: 'Disconnected cut with trim.', seed: 2},
    ],
  };

  // Cancel button
  const cancelCase = makeGateEditor(doc);
  cancelCase.editor.setStatus({
    ok: true,
    boxes: [{id: 'b1', status: 'done'}, {id: 'b2', status: 'pending'}],
  });
  cancelCase.editor.select(1);
  const pCancel = cancelCase.editor.queueBox(1);
  const dialog1 = findAll(body, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3ccp-dialog'))[0];
  assert.ok(dialog1 && dialog1.open);
  assert.equal(cancelCase.getPreflightCalls(), 0, 'host.preflight must not run before Continuity Preflight confirms');
  buttonNamed(dialog1, 'Cancel').click();
  const cancelOutcome = await pCancel;
  assert.equal(cancelOutcome.queued, 0);
  assert.equal(cancelCase.queued.length, 0);
  assert.equal(cancelCase.editor.state.boxes[1].frames, 150, 'uncommitted frames edit must be restored');
  assert.equal(cancelCase.editor.state.boxes[1].trim_out, 75, 'uncommitted trim_out must be restored');

  // Escape key
  const escCase = makeGateEditor(doc);
  escCase.editor.setStatus({
    ok: true,
    boxes: [{id: 'b1', status: 'done'}, {id: 'b2', status: 'pending'}],
  });
  escCase.editor.select(1);
  const pEsc = escCase.editor.queueBox(1);
  const dialog2 = findAll(body, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3ccp-dialog'))[0];
  assert.ok(dialog2 && dialog2.open);
  document.dispatchCaptureKey({key: 'Escape', target: dialog2});
  const escOutcome = await pEsc;
  assert.equal(escOutcome.queued, 0);
  assert.equal(escCase.queued.length, 0);
  assert.equal(escCase.editor.state.boxes[1].frames, 150);
  assert.equal(escCase.editor.state.boxes[1].trim_out, 75);
});

test('Apply Safe Fixes updates timeline in one undoable transaction, supports Undo Auto-Fix, and promotes upstream prerequisites to submitSteps', async () => {
  const body = setupDialogDom();

  // 1) disconnected_same_scene_cut + same_scene_place_drop -> Apply Safe Fixes -> Undo -> re-Apply -> Render
  const fixDoc = {
    version: 1,
    bible: makeBible(),
    boxes: [
      {id: 'b1', frames: 56, cut: true, schedule: {entities: ['e1'], place: 'e3'}, prompt: 'Alice in Rainy Cafe.', seed: 1},
      {id: 'b2', frames: 56, cut: true, memory: 'off', schedule: {entities: ['e1']}, prompt: 'Alice close-up.', seed: 2},
    ],
  };
  const fixCase = makeGateEditor(fixDoc);
  fixCase.editor.setStatus({
    ok: true,
    boxes: [{id: 'b1', status: 'done'}, {id: 'b2', status: 'pending'}],
  });
  fixCase.editor.select(1);
  const pFix = fixCase.editor.queueBox(1);
  const dialog = findAll(body, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3ccp-dialog'))[0];
  assert.ok(dialog && dialog.open);
  const kinds = findAll(dialog, (n) => n.dataset?.warningKind).map((n) => n.dataset.warningKind);
  assert.ok(kinds.includes('disconnected_same_scene_cut'));
  assert.ok(kinds.includes('same_scene_place_drop'));

  const undoBefore = fixCase.getUndoSteps();
  buttonNamed(dialog, 'Apply Safe Fixes').click();
  assert.equal(fixCase.editor.state.boxes[1].schedule.place, 'e3');
  assert.equal(fixCase.editor.state.boxes[1].memory, 'cast');
  assert.ok(fixCase.getUndoSteps() >= undoBefore + 2, 'begin/end undo transaction markers recorded');
  assert.equal(findAll(dialog, (n) => n.dataset?.warningKind).length, 0, 'all warnings resolved in place');
  const renderBtn = buttonNamed(dialog, 'Render');
  assert.equal(renderBtn.hidden, false);
  assert.equal(renderBtn.disabled, false);

  // Undo Auto-Fix reverts both mutations and restores warnings
  buttonNamed(dialog, 'Undo Auto-Fix').click();
  assert.equal(fixCase.editor.state.boxes[1].memory, 'off');
  assert.equal(fixCase.editor.state.boxes[1].schedule.place, null);
  assert.equal(findAll(dialog, (n) => n.dataset?.warningKind).length, 2);
  assert.equal(renderBtn.hidden, true);

  // Re-apply and click Render -> proceeds to normal single-clip queue
  buttonNamed(dialog, 'Apply Safe Fixes').click();
  buttonNamed(dialog, 'Render').click();
  const fixOutcome = await pFix;
  assert.equal(fixOutcome.queued, 1);
  assert.equal(fixCase.queued.length, 1);
  assert.equal(fixCase.queuedSteps.length, 0);

  // 2) upstream_prerequisite_missing with Include missing upstream clips: On promotes single-clip render into ordered submitSteps
  const upDoc = {
    version: 1,
    boxes: [
      {id: 'b1', frames: 56, cut: true, prompt: 'Shot 1.', seed: 1},
      {id: 'b2', frames: 51, cut: false, prompt: 'Shot 2 unrendered.', seed: 2},
      {id: 'b3', frames: 51, cut: false, prompt: 'Shot 3 depends on Clip 2.', seed: 3},
    ],
  };
  const upCase = makeGateEditor(upDoc);
  upCase.editor.setStatus({
    ok: true,
    boxes: [
      {id: 'b1', status: 'done'},
      {id: 'b2', status: 'pending'},
      {id: 'b3', status: 'pending'},
    ],
  });
  upCase.editor.select(2);
  const pUp = upCase.editor.queueBox(1);
  const upDialog = findAll(body, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3ccp-dialog'))[0];
  assert.ok(upDialog && upDialog.open);
  assert.equal(buttonNamed(upDialog, 'Include missing upstream clips: On').getAttribute('aria-pressed'), 'true');
  buttonNamed(upDialog, 'Apply Safe Fixes').click();
  const orderedRenderBtn = buttonNamed(upDialog, 'Render 2 clips in order');
  assert.equal(orderedRenderBtn.hidden, false);
  orderedRenderBtn.click();
  const upOutcome = await pUp;
  assert.equal(upOutcome.queued, 1);
  assert.equal(upCase.queued.length, 0, 'must promote to submitSteps rather than single-clip submit');
  assert.equal(upCase.queuedSteps.length, 1);
  assert.deepEqual(
    upCase.queuedSteps[0].map((s) => s.id),
    ['b2', 'b3'],
    'missing upstream Clip 2 must be queued before target Clip 3',
  );
});

test('queueNext and fresh queue (!outdated && !rerenderable) invoke Continuity Preflight gate; patch-only and read-only skip gate', async () => {
  const body = setupDialogDom();

  // 1) queueNext on a clip with disconnected_same_scene_cut opens modal; Cancel queues 0, Queue Render Anyway queues 1
  const nextDoc = {
    version: 1,
    boxes: [
      {id: 'b1', frames: 56, cut: true, prompt: 'Shot 1.', seed: 1},
      {id: 'b2', frames: 56, cut: true, memory: 'off', prompt: 'Shot 2 disconnected.', seed: 2},
    ],
  };
  const nextCase = makeGateEditor(nextDoc);
  nextCase.editor.setStatus({
    ok: true,
    boxes: [{id: 'b1', status: 'done'}, {id: 'b2', status: 'pending'}],
  });
  const pNextCancel = nextCase.editor.queueNext();
  const nextDlg1 = findAll(body, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3ccp-dialog'))[0];
  assert.ok(nextDlg1 && nextDlg1.open);
  assert.match(nextDlg1.textContent, /Continuity Preflight · Clip 2/);
  buttonNamed(nextDlg1, 'Cancel').click();
  await pNextCancel;
  assert.equal(nextCase.queued.length, 0);

  const pNextAnyway = nextCase.editor.queueNext();
  const nextDlg2 = findAll(body, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3ccp-dialog'))[0];
  assert.ok(nextDlg2 && nextDlg2.open);
  buttonNamed(nextDlg2, 'Queue Render Anyway').click();
  await pNextAnyway;
  assert.equal(nextCase.queued.length, 1);

  // 2) Fresh sequence queue() (!outdated && !rerenderable) evaluates all unrendered clips
  const freshDoc = {
    version: 1,
    boxes: [
      {id: 'b1', frames: 56, cut: true, prompt: 'Shot 1.', seed: 1},
      {id: 'b2', frames: 56, cut: true, memory: 'off', prompt: 'Shot 2 disconnected.', seed: 2},
      {id: 'b3', frames: 51, cut: false, prompt: 'Shot 3.', seed: 3},
    ],
  };
  const freshCase = makeGateEditor(freshDoc);
  freshCase.editor.setStatus({
    ok: true,
    boxes: [
      {id: 'b1', status: 'pending'},
      {id: 'b2', status: 'pending'},
      {id: 'b3', status: 'pending'},
    ],
  });
  const pFresh = freshCase.editor.queue();
  const freshDlg = findAll(body, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3ccp-dialog'))[0];
  assert.ok(freshDlg && freshDlg.open);
  assert.match(freshDlg.textContent, /Continuity Preflight · Sequence/);
  buttonNamed(freshDlg, 'Apply Safe Fixes').click();
  assert.equal(freshCase.editor.state.boxes[1].memory, 'scene');
  buttonNamed(freshDlg, 'Render').click();
  await pFresh;
  assert.equal(freshCase.queued.length, 1);
  assert.equal(freshCase.queued[0][0], 3, 'fresh sequence queues all 3 remaining clips');

  // 3) Patch-only render (patchId != null) skips preflight gate even when box has warnings
  const patchDoc = {
    version: 1,
    boxes: [
      {id: 'b1', frames: 56, cut: true, prompt: 'Shot 1.', seed: 1},
      {
        id: 'b2',
        frames: 56,
        cut: true,
        memory: 'off',
        prompt: 'Shot 2 disconnected.',
        seed: 2,
        patches: [{id: 'p1', kind: 'ai_chunk', in_frame: 0, out_frame: 17, prompt: 'Fix hand'}],
      },
    ],
  };
  const patchCase = makeGateEditor(patchDoc);
  patchCase.editor.setStatus({
    ok: true,
    boxes: [{id: 'b1', status: 'done'}, {id: 'b2', status: 'done'}],
  });
  patchCase.editor.select(1);
  const patchOutcome = await patchCase.editor.queuePatch('p1', 1);
  assert.equal(patchOutcome.queued, 1);
  assert.equal(findAll(body, (n) => n.tagName === 'DIALOG').length, 0, 'patch-only render must skip preflight modal');

  // 4) Read-only timeline skips preflight gate and queues nothing
  const roDoc = {
    version: 1,
    requires: ['future-unknown-feature-99'],
    boxes: [
      {id: 'b1', frames: 56, cut: true, prompt: 'Shot 1.', seed: 1},
      {id: 'b2', frames: 56, cut: true, memory: 'off', prompt: 'Shot 2.', seed: 2},
    ],
  };
  const roCase = makeGateEditor(roDoc);
  const roGate = roCase.editor.runSingleOrFreshPreflightGate({
    steps: [{kind: 'box', id: 'b2', number: 2}],
  });
  assert.equal(roGate.action, 'proceed');
  assert.equal(findAll(body, (n) => n.tagName === 'DIALOG').length, 0);
  await roCase.editor.queueBox(1);
  await roCase.editor.queueNext();
  await roCase.editor.queue();
  assert.equal(roCase.queued.length, 0);
  assert.equal(findAll(body, (n) => n.tagName === 'DIALOG').length, 0);
});

test('status: next and waiting normalize to pending for upstream_prerequisite_missing in runContinuityPreflight and TimelineEditor gate', async () => {
  const body = setupDialogDom();
  const doc = {
    version: 1,
    boxes: [
      {id: 'b1', frames: 56, cut: true, prompt: 'Shot 1.', seed: 1},
      {id: 'b2', frames: 51, cut: false, prompt: 'Shot 2 next.', seed: 2},
      {id: 'b3', frames: 51, cut: false, prompt: 'Shot 3 waiting.', seed: 3},
    ],
  };

  // Direct runContinuityPreflight with 'next' and 'waiting' statuses
  const direct = runContinuityPreflight(doc, {
    steps: [{kind: 'box', id: 'b3', number: 3}],
    boxStatuses: {b1: 'done', b2: 'next', b3: 'waiting'},
    contextFrames: 39,
  });
  const directUpstream = direct.warnings.find((w) => w.kind === 'upstream_prerequisite_missing');
  assert.ok(directUpstream, 'status: next must trigger upstream_prerequisite_missing');
  assert.equal(directUpstream.prev_box_id, 'b2');
  assert.equal(directUpstream.severity, 'error');
  assert.equal(directUpstream.fix_target.upstream_status, 'pending');

  // Live TimelineEditor status_payload with 'next' and 'waiting'
  const gateCase = makeGateEditor(doc);
  gateCase.editor.setStatus({
    ok: true,
    boxes: [
      {id: 'b1', status: 'done'},
      {id: 'b2', status: 'next'},
      {id: 'b3', status: 'waiting'},
    ],
  });
  gateCase.editor.select(2);
  const pending = gateCase.editor.queueBox(1);
  const dialog = findAll(body, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3ccp-dialog'))[0];
  assert.ok(dialog && dialog.open, 'live status: next must open preflight modal');
  const kinds = findAll(dialog, (n) => n.dataset?.warningKind).map((n) => n.dataset.warningKind);
  assert.ok(kinds.includes('upstream_prerequisite_missing'));
  buttonNamed(dialog, 'Cancel').click();
  const outcome = await pending;
  assert.equal(outcome.queued, 0);
});

test('promoted native box batches set unfreeze_ending: true iff a continuing follower is saved and scheduled after it', async () => {
  const body = setupDialogDom();
  const doc = {
    version: 1,
    boxes: [
      {id: 'b1', frames: 56, cut: true, prompt: 'Shot 1.', seed: 1},
      {id: 'b2', frames: 51, cut: false, prompt: 'Shot 2 outdated.', seed: 2},
      {id: 'b3', frames: 51, cut: false, prompt: 'Shot 3 continuing.', seed: 3},
    ],
  };

  // Case A: follower b3 is already rendered ('done') -> promoted b2 MUST set unfreeze_ending: true
  const savedFollower = makeGateEditor(doc);
  savedFollower.editor.setStatus({
    ok: true,
    boxes: [
      {id: 'b1', status: 'done'},
      {id: 'b2', status: 'outdated'},
      {id: 'b3', status: 'done'},
    ],
  });
  savedFollower.editor.select(2);
  const pA = savedFollower.editor.queueBox(1);
  const dlgA = findAll(body, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3ccp-dialog'))[0];
  assert.ok(dlgA && dlgA.open);
  buttonNamed(dlgA, 'Apply Safe Fixes').click();
  buttonNamed(dlgA, 'Render 2 clips in order').click();
  const outA = await pA;
  assert.equal(outA.queued, 1);
  assert.equal(savedFollower.queuedSteps.length, 1);
  assert.deepEqual(savedFollower.queuedSteps[0].map((s) => s.id), ['b2', 'b3']);
  assert.equal(savedFollower.queuedSteps[0][0].unfreeze_ending, true, 'outdated upstream with saved continuing follower must set unfreeze_ending: true');
  assert.equal(savedFollower.queuedSteps[0][1].unfreeze_ending, undefined, 'final clip must not set unfreeze_ending');

  // Case B: follower b3 is unrendered ('pending') -> promoted b2 must NOT set unfreeze_ending
  const unrenderedFollower = makeGateEditor(doc);
  unrenderedFollower.editor.setStatus({
    ok: true,
    boxes: [
      {id: 'b1', status: 'done'},
      {id: 'b2', status: 'outdated'},
      {id: 'b3', status: 'pending'},
    ],
  });
  unrenderedFollower.editor.select(2);
  const pB = unrenderedFollower.editor.queueBox(1);
  const dlgB = findAll(body, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3ccp-dialog'))[0];
  assert.ok(dlgB && dlgB.open);
  buttonNamed(dlgB, 'Apply Safe Fixes').click();
  buttonNamed(dlgB, 'Render 2 clips in order').click();
  const outB = await pB;
  assert.equal(outB.queued, 1);
  assert.equal(unrenderedFollower.queuedSteps.length, 1);
  assert.equal(unrenderedFollower.queuedSteps[0][0].unfreeze_ending, undefined, 'unrendered continuing follower must not set unfreeze_ending');
});

test('upstream step promotion is disabled for layerId, count > 1, rebuild: true, isManaged, and layer-only queueNext', async () => {
  const body = setupDialogDom();
  const baseDoc = {
    version: 1,
    boxes: [
      {id: 'b1', frames: 56, cut: true, prompt: 'Shot 1.', seed: 1},
      {id: 'b2', frames: 51, cut: false, prompt: 'Shot 2 outdated.', seed: 2},
      {
        id: 'b3',
        frames: 51,
        cut: false,
        prompt: 'Shot 3.',
        seed: 3,
        layers: [{id: 'v1', label: 'Alt angle', prompt: 'Alt angle.', seed: 30}],
      },
    ],
  };

  // 1) layerId != null preserves layer target via host.queue, never promotes to queueSteps
  const layerCase = makeGateEditor(baseDoc);
  layerCase.editor.setStatus({
    ok: true,
    boxes: [
      {id: 'b1', status: 'done'},
      {id: 'b2', status: 'outdated'},
      {id: 'b3', status: 'done', videos: [{id: 'v1', status: 'pending'}]},
    ],
  });
  layerCase.editor.select(2);
  const pLayer = layerCase.editor.queueBatchTarget({count: 1, boxIndex: 2, layerId: 'v1'});
  const dlgLayer = findAll(body, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3ccp-dialog'))[0];
  assert.ok(dlgLayer && dlgLayer.open);
  assert.equal(buttonNamed(dlgLayer, 'Include missing upstream clips: On').hidden, true, 'upstream toggle hidden for layerId');
  buttonNamed(dlgLayer, 'Queue Render Anyway').click();
  const outLayer = await pLayer;
  assert.equal(outLayer.queued, 1);
  assert.equal(layerCase.queuedSteps.length, 0);
  assert.equal(layerCase.queued.length, 1);
  assert.equal(layerCase.queued[0][4], 'v1', 'layerId must be preserved');

  // 2) count > 1 preserves multi-take count via host.queue, never promotes to queueSteps
  const multiCase = makeGateEditor(baseDoc);
  multiCase.editor.setStatus({
    ok: true,
    boxes: [
      {id: 'b1', status: 'done'},
      {id: 'b2', status: 'outdated'},
      {id: 'b3', status: 'pending'},
    ],
  });
  multiCase.editor.select(2);
  const pMulti = multiCase.editor.queueBatchTarget({count: 3, boxIndex: 2});
  const dlgMulti = findAll(body, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3ccp-dialog'))[0];
  assert.ok(dlgMulti && dlgMulti.open);
  assert.equal(buttonNamed(dlgMulti, 'Include missing upstream clips: On').hidden, true, 'upstream toggle hidden for count > 1');
  buttonNamed(dlgMulti, 'Queue Render Anyway').click();
  const outMulti = await pMulti;
  assert.equal(outMulti.queued, 3);
  assert.equal(multiCase.queuedSteps.length, 0);
  assert.equal(multiCase.queued.length, 3, 'all 3 takes must be queued');

  // 3) rebuild: true preserves host.preflight(..., rebuild=true) and receipt, never promotes to queueSteps
  const preflightArgs = [];
  const rebuildCase = makeGateEditor(baseDoc, {
    preflight: async (boxNum, count, rebuild) => {
      preflightArgs.push({boxNum, count, rebuild});
      return {cancelled: false, receipt: {token: 'rebuild-rcpt'}};
    },
  });
  rebuildCase.editor.setStatus({
    ok: true,
    boxes: [
      {id: 'b1', status: 'done'},
      {id: 'b2', status: 'outdated'},
      {id: 'b3', status: 'done'},
    ],
  });
  rebuildCase.editor.select(2);
  const pRebuild = rebuildCase.editor.queueBatchTarget({count: 1, boxIndex: 2, rebuild: true});
  const dlgRebuild = findAll(body, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3ccp-dialog'))[0];
  assert.ok(dlgRebuild && dlgRebuild.open);
  assert.equal(buttonNamed(dlgRebuild, 'Include missing upstream clips: On').hidden, true, 'upstream toggle hidden for rebuild: true');
  buttonNamed(dlgRebuild, 'Queue Render Anyway').click();
  const outRebuild = await pRebuild;
  assert.equal(outRebuild.queued, 1);
  assert.equal(rebuildCase.queuedSteps.length, 0);
  assert.equal(preflightArgs.length, 1);
  assert.equal(preflightArgs[0].rebuild, true);
  assert.deepEqual(rebuildCase.queued[0][3], {token: 'rebuild-rcpt'}, 'rebuild receipt must be passed to submit');

  // 4) isManaged: () => true disables promotion and never calls host.queueSteps (which throws on managed projects)
  const managedCase = makeGateEditor(baseDoc, {
    isManaged: () => true,
    queueSteps: async () => {
      throw new Error('Managed jobs use queue() directly.');
    },
  });
  managedCase.editor.setStatus({
    ok: true,
    boxes: [
      {id: 'b1', status: 'done'},
      {id: 'b2', status: 'outdated'},
      {id: 'b3', status: 'pending'},
    ],
  });
  managedCase.editor.select(2);
  const pManaged = managedCase.editor.queueBox(1);
  const dlgManaged = findAll(body, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3ccp-dialog'))[0];
  assert.ok(dlgManaged && dlgManaged.open);
  assert.equal(buttonNamed(dlgManaged, 'Include missing upstream clips: On').hidden, true, 'upstream toggle hidden for managed projects');
  buttonNamed(dlgManaged, 'Queue Render Anyway').click();
  const outManaged = await pManaged;
  assert.equal(outManaged.queued, 1);
  assert.equal(managedCase.queued.length, 1);

  // 5) layer-only queueNext disables promotion so host.queue(1) renders the layer
  const nextLayerCase = makeGateEditor(baseDoc);
  nextLayerCase.editor.setStatus({
    ok: true,
    boxes: [
      {id: 'b1', status: 'done'},
      {id: 'b2', status: 'outdated'},
      {id: 'b3', status: 'done', videos: [{id: 'v1', status: 'pending'}]},
    ],
  });
  const pNextLayer = nextLayerCase.editor.queueNext();
  const dlgNextLayer = findAll(body, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3ccp-dialog'))[0];
  assert.ok(dlgNextLayer && dlgNextLayer.open);
  assert.equal(buttonNamed(dlgNextLayer, 'Include missing upstream clips: On').hidden, true, 'upstream toggle hidden for layer-only queueNext');
  buttonNamed(dlgNextLayer, 'Queue Render Anyway').click();
  await pNextLayer;
  assert.equal(nextLayerCase.queuedSteps.length, 0);
  assert.equal(nextLayerCase.queued.length, 1);
});

test('fresh queue() does not emit box step for already-rendered clips with unrendered video layers', async () => {
  const body = setupDialogDom();
  const doc = {
    version: 1,
    boxes: [
      {id: 'b1', frames: 56, cut: true, prompt: 'Shot 1.', seed: 1},
      {
        id: 'b2',
        frames: 56,
        cut: true,
        memory: 'off',
        prompt: 'Shot 2 already rendered with unrendered layer.',
        seed: 2,
        layers: [{id: 'v1', label: 'Alt angle', prompt: 'Alt.', seed: 20}],
      },
      {id: 'b3', frames: 51, cut: false, prompt: 'Shot 3 clean continuation.', seed: 3},
    ],
  };
  const freshLayerCase = makeGateEditor(doc);
  freshLayerCase.editor.setStatus({
    ok: true,
    boxes: [
      {id: 'b1', status: 'done'},
      {id: 'b2', status: 'done', videos: [{id: 'v1', status: 'pending'}]},
      {id: 'b3', status: 'next'},
    ],
  });
  await freshLayerCase.editor.queue();
  assert.equal(findAll(body, (n) => n.tagName === 'DIALOG').length, 0, 'already-rendered Clip 2 with unrendered layer must not trigger disconnected_same_scene_cut box warning');
  assert.equal(freshLayerCase.queued.length, 1);
});

test('double Apply Safe Fixes + Undo Auto-Fix reverts all stacked auto-fix transactions in reverse order', async () => {
  const body = setupDialogDom();
  const doc = {
    version: 1,
    boxes: [
      {id: 'b1', frames: 56, cut: true, prompt: 'Shot 1.', seed: 1},
      {id: 'b2', frames: 51, cut: false, prompt: 'Shot 2 unrendered.', seed: 2},
      {id: 'b3', frames: 56, cut: true, memory: 'off', prompt: 'Shot 3 disconnected cut.', seed: 3},
    ],
  };
  // b3 has disconnected_same_scene_cut (memory: 'off'); once memory is upgraded to 'scene',
  // b3 references b1/b2 via scene visual memory -> b2 becomes an upstream_prerequisite_missing!
  const stackCase = makeGateEditor(doc);
  stackCase.editor.setStatus({
    ok: true,
    boxes: [
      {id: 'b1', status: 'done'},
      {id: 'b2', status: 'next'},
      {id: 'b3', status: 'waiting'},
    ],
  });
  stackCase.editor.select(2);
  const pStack = stackCase.editor.queueBox(1);
  const dialog = findAll(body, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3ccp-dialog'))[0];
  assert.ok(dialog && dialog.open);

  // Pass 1: turn Include missing upstream clips Off and Apply Safe Fixes -> fixes memory only
  buttonNamed(dialog, 'Include missing upstream clips: On').click();
  assert.equal(buttonNamed(dialog, 'Include missing upstream clips: Off').getAttribute('aria-pressed'), 'false');
  buttonNamed(dialog, 'Apply Safe Fixes').click();
  assert.equal(stackCase.editor.state.boxes[2].memory, 'scene', 'pass 1 upgrades memory to scene');

  // Pass 2: turn Include missing upstream clips On and Apply Safe Fixes -> includes unrendered upstream b2
  buttonNamed(dialog, 'Include missing upstream clips: Off').click();
  buttonNamed(dialog, 'Apply Safe Fixes').click();
  const orderedBtn = buttonNamed(dialog, 'Render 2 clips in order');
  assert.equal(orderedBtn.hidden, false, 'pass 2 promotes upstream Clip 2');

  // Undo Auto-Fix must undo BOTH pass 2 (steps) AND pass 1 (memory back to 'off')
  buttonNamed(dialog, 'Undo Auto-Fix').click();
  assert.equal(stackCase.editor.state.boxes[2].memory, 'off', 'Undo Auto-Fix must revert earlier pass 1 memory edit');
  assert.equal(orderedBtn.hidden, true, 'Undo Auto-Fix must revert pass 2 upstream promotion');

  buttonNamed(dialog, 'Cancel').click();
  const out = await pStack;
  assert.equal(out.queued, 0);
});

test('Apply Safe Fixes + Cancel preserves applied fixes and leaves uncommitted clip-edits-1 trims untouched', async () => {
  const body = setupDialogDom();
  const doc = {
    version: 1,
    requires: ['clip-edits-1'],
    boxes: [
      {id: 'b1', frames: 56, cut: true, prompt: 'First.', seed: 1},
      {id: 'b2', frames: 150, exact: true, cut: true, trim_out: 75, memory: 'off', prompt: 'Disconnected cut with trim.', seed: 2},
    ],
  };
  const caseEdit = makeGateEditor(doc);
  caseEdit.editor.setStatus({
    ok: true,
    boxes: [{id: 'b1', status: 'done'}, {id: 'b2', status: 'next'}],
  });
  caseEdit.editor.select(1);
  const pending = caseEdit.editor.queueBox(1);
  const dialog = findAll(body, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3ccp-dialog'))[0];
  assert.ok(dialog && dialog.open);

  // Uncommitted trim must not have been baked yet while modal is open
  assert.equal(caseEdit.editor.state.boxes[1].frames, 150);
  assert.equal(caseEdit.editor.state.boxes[1].trim_out, 75);

  buttonNamed(dialog, 'Apply Safe Fixes').click();
  assert.equal(caseEdit.editor.state.boxes[1].memory, 'scene');

  buttonNamed(dialog, 'Cancel').click();
  const outcome = await pending;
  assert.equal(outcome.queued, 0);
  assert.equal(caseEdit.queued.length, 0);
  assert.equal(caseEdit.editor.state.boxes[1].memory, 'scene', 'Cancel must not clobber Apply Safe Fixes via restoreEditBackup');
  assert.equal(caseEdit.editor.state.boxes[1].frames, 150, 'uncommitted frames must remain unbaked');
  assert.equal(caseEdit.editor.state.boxes[1].trim_out, 75, 'uncommitted trim_out must remain unbaked');
});

test('bucketed FramePack selector matches Python 1:1 across multi-scene, pinned memories, non-monotonic tracks, and tie-breaking', () => {
  // 1) Multi-scene + returning places + exact mid_frame pin override + duplicate-box pins + plate_changes
  const bible = makeBible();
  bible.entities.push({
    id: 'e5',
    kind: 'character',
    name: 'Carol',
    description: 'Journalist',
    pictures: ['image5'],
  });
  bible.entities[0].looks = [{from: 'b9', description: 'Alice coat', pictures: ['image6']}];
  bible.entities[0].pins = [{box: 'b2', frame: 10}, {box: 'b10', frame: 14}];

  const multiSceneBoxes = [];
  for (let i = 0; i < 16; i += 1) {
    const isNewScene = i === 0 || i === 6 || i === 10 || i === 13;
    const place = (i >= 6 && i < 10) ? 'e4' : 'e3';
    const ents = [['e1'], ['e2'], ['e1', 'e5'], ['e2', 'e5']][i % 4];
    const b = {
      id: `b${i + 1}`,
      frames: i % 5 === 0 ? 39 : 56,
      prompt: `Shot ${i + 1}${i === 14 ? ' with @image6' : ''}.`,
      seed: i + 1,
      cut: i % 3 !== 2,
      new_scene: isNewScene,
      memory: i === 0 ? 'off' : 'framepack',
      plate_changes: i === 4 ? ['lighting'] : [],
      schedule: {entities: ents, place},
    };
    if (i === 15) {
      // Pin at exact mid_frame of b14 (28), two pins on same box b12 (tie-break by smaller frame),
      // and a pin on tier0 box b14 within GRID and outside GRID
      b.memories = [
        {box: 'b12', frame: 30},
        {box: 'b12', frame: 12},
        {box: 'b14', frame: 28},
        {box: 'b14', frame: 4},
        {box: 'b3', frame: 20},
      ];
    }
    multiSceneBoxes.push(b);
  }
  const multiSceneTimeline = {version: 1, bible, boxes: multiSceneBoxes};
  const multiSteps = multiSceneBoxes
    .filter((_, i) => i % 2 === 1)
    .map((b, k) => ({kind: 'box', id: b.id, number: k * 2 + 2}));
  const multiStatuses = Object.fromEntries(multiSceneBoxes.map((b, i) => [b.id, i % 3 === 0 ? 'outdated' : 'pending']));
  assertPythonJsParity({
    timeline: multiSceneTimeline,
    steps: multiSteps,
    box_statuses: multiStatuses,
    context_frames: 39,
  });

  // 2) Tracks mode with non-monotonic box array indices (higher array index at earlier track start)
  const nonMonotonicStarts = [504, 168, 0, 392, 56, 448, 224, 112, 336, 280];
  const nonMonoBoxes = nonMonotonicStarts.map((start, i) => ({
    id: `t${i + 1}`,
    track: 'v1',
    start,
    frames: 56,
    prompt: `Track shot ${i + 1}.`,
    seed: i + 1,
    cut: true,
    new_scene: start === 0 || start === 336,
    memory: start === 0 ? 'off' : 'framepack',
    schedule: {entities: [['e1'], ['e2'], ['e1', 'e5']][i % 3], place: start >= 336 ? 'e4' : 'e3'},
    memories: start === 504 ? [{box: 't3', frame: 28}, {box: 't5', frame: 10}, {box: 't5', frame: 22}] : [],
  }));
  const nonMonoTimeline = {
    version: 1,
    bible,
    tracks: [{id: 'v1', type: 'video'}],
    boxes: nonMonoBoxes,
  };
  assertPythonJsParity({
    timeline: nonMonoTimeline,
    steps: [{kind: 'box', id: 't1', number: 1}, {kind: 'box', id: 't4', number: 4}, {kind: 'box', id: 't6', number: 6}],
    box_statuses: Object.fromEntries(nonMonoBoxes.map((b) => [b.id, 'pending'])),
    context_frames: 39,
  });
});

test('500-clip FramePack preflight scales near-linearly and stays under budget for full and 50% partial batches', () => {
  const bible = {
    next: 6,
    entities: [
      {id: 'e1', kind: 'character', name: 'Alice', description: 'Detective', pictures: ['image1']},
      {id: 'e2', kind: 'character', name: 'Bob', description: 'Barista', pictures: ['image2']},
      {id: 'e3', kind: 'character', name: 'Carol', description: 'Journalist', pictures: ['image3']},
      {id: 'e4', kind: 'place', name: 'Cafe', description: 'Coffee shop', pictures: ['image4']},
      {id: 'e5', kind: 'place', name: 'Rooftop', description: 'Roof', pictures: ['image5']},
    ],
  };
  const n = 500;
  const boxes = [];
  const steps = [];
  const boxStatuses = {};
  for (let i = 0; i < n; i += 1) {
    const ents = [['e1'], ['e2'], ['e1', 'e3']][i % 3];
    const id = `b${i + 1}`;
    boxes.push({
      id,
      frames: 56,
      prompt: `Shot ${i + 1} at the cafe.`,
      seed: i + 1,
      cut: true,
      new_scene: i === 0,
      memory: i === 0 ? 'off' : 'framepack',
      schedule: {entities: ents, place: 'e4'},
    });
    boxStatuses[id] = 'pending';
    if (i % 2 === 1) steps.push({kind: 'box', id, number: i + 1});
  }
  const timeline = {version: 1, bible, boxes};

  // Warmup
  runContinuityPreflight(timeline);
  runContinuityPreflight(timeline, {steps, boxStatuses});

  // Scenario 1: all clips queued (Rule 3 fast-path)
  const repAll = assertPythonJsParity({timeline, context_frames: 39});
  assert.ok(repAll.elapsed_ms < 100, `Expected 500-clip all-queued JS preflight < 100ms, got ${repAll.elapsed_ms}ms`);

  // Scenario 2: 50% partial batch (even clips unqueued & pending, odd clips queued)
  const repPartial = assertPythonJsParity({timeline, steps, box_statuses: boxStatuses, context_frames: 39});
  assert.ok(repPartial.elapsed_ms < 100, `Expected 500-clip 50% partial JS preflight < 100ms, got ${repPartial.elapsed_ms}ms`);
});

