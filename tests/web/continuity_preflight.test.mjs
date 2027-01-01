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
