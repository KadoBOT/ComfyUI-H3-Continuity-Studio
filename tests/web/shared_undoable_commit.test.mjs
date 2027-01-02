import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';

import {installDom, findAll} from './fake_dom.mjs';

installDom();
document.addEventListener ??= () => {};
document.removeEventListener ??= () => {};
globalThis.matchMedia ??= () => ({matches: false, addEventListener() {}, removeEventListener() {}});
globalThis.innerWidth ??= 1280;
globalThis.innerHeight ??= 800;
globalThis.window ??= {
  addEventListener() {},
  removeEventListener() {},
  matchMedia: globalThis.matchMedia,
  innerWidth: 1280,
  innerHeight: 800,
};
globalThis.MutationObserver ??= class { observe() {} disconnect() {} };
globalThis.ResizeObserver ??= class { observe() {} disconnect() {} };
globalThis.requestAnimationFrame ??= (fn) => { fn(); return 1; };
globalThis.cancelAnimationFrame ??= () => {};
globalThis.localStorage ??= {getItem: () => null, setItem() {}, removeItem() {}};
globalThis.getComputedStyle ??= () => ({touchAction: '', getPropertyValue: () => ''});

const baseCreateElement = document.createElement.bind(document);
document.createElement = function (...args) {
  const node = baseCreateElement(...args);
  node.style.setProperty ??= (k, v) => { node.style[k] = v; };
  node.style.removeProperty ??= (k) => { delete node.style[k]; };
  node.focus ??= () => { document.activeElement = node; };
  node.blur ??= () => {};
  node.matches ??= () => false;
  node.closest ??= () => null;
  node.querySelectorAll ??= () => [];
  node.querySelector ??= () => null;
  node.setCustomValidity ??= () => {};
  if (!('validity' in node)) node.validity = {valid: true};
  node.pause ??= () => {};
  node.load ??= () => {};
  node.play ??= () => Promise.resolve();
  node.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100});
  if (node.tagName === 'DIALOG') {
    node.open = false;
    node.showModal ??= () => { node.open = true; };
    node.close ??= () => { node.open = false; };
  }
  return node;
};
document.body ??= document.createElement('body');

const {
  UNDO_MUTATION_NOOP,
  isEditorReadOnly,
  commitWithUndoToast,
} = await import('../../web/h3c_history.mjs');
const {TimelineEditor} = await import('../../web/h3c_timeline_editor.mjs');
const {ContinuitySheetModal} = await import('../../web/h3c_continuity_sheet.mjs');
const {applyRoughCutTrims} = await import('../../web/h3c_rough_cut_advisor.mjs');
const {draftJoinBridgeWithAI, executeJoinRepair} = await import('../../web/h3c_join_repair.mjs');
const {BeatEditControls} = await import('../../web/h3c_beat_edit.mjs');
const {TranscriptPanel} = await import('../../web/h3c_transcript_panel.mjs');
const {TakesPanel} = await import('../../web/h3c_takes.mjs');
const {
  grabFrameToPictures,
  pinFrameToCastEntity,
  setFrameAsClipGuide,
  openKeyframeFixPatchAtFrame,
} = await import('../../web/h3c_frame_capture.mjs');

const REPO_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');

function walkWebFiles(dir) {
  const out = [];
  for (const entry of fs.readdirSync(dir, {withFileTypes: true})) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) out.push(...walkWebFiles(full));
    else if (/\.m?js$/.test(entry.name)) out.push(full);
  }
  return out;
}

function makeRecorder(state, extra = {}) {
  const events = [];
  const toasts = [];
  let undoSteps = 0;
  let commits = 0;
  const host = {
    context: () => 39,
    connected: () => ({images: [], audios: []}),
    project: {name: 'demo'},
    undoStep: () => {
      undoSteps += 1;
      events.push('undoStep');
    },
    showUndoToast: (message, options) => {
      toasts.push({message, options});
      events.push(`toast:${message}`);
    },
    ...(extra.host ?? {}),
  };
  const editor = {
    state,
    selected: 0,
    selectionAnchor: 0,
    selectedIds: new Set(state.boxes?.[0] ? [state.boxes[0].id] : []),
    readOnly: [],
    host,
    commit: () => {
      commits += 1;
      events.push('commit');
      return true;
    },
    ...extra,
    host,
  };
  return {
    editor,
    events,
    toasts,
    get undoSteps() { return undoSteps; },
    get commits() { return commits; },
    reset() {
      events.length = 0;
      toasts.length = 0;
      undoSteps = 0;
      commits = 0;
    },
  };
}

test('zero references to editor.undoStep remain anywhere under web/', () => {
  const webDir = path.join(REPO_ROOT, 'web');
  const hits = [];
  for (const file of walkWebFiles(webDir)) {
    const text = fs.readFileSync(file, 'utf8');
    if (/\beditor\.undoStep\b/.test(text)) {
      hits.push(path.relative(REPO_ROOT, file));
    }
  }
  assert.deepEqual(hits, []);
});

test('commitWithUndoToast enforces lifecycle order, dynamic toasts, guards, no-ops, error propagation, and partial mock safety', () => {
  // 1) Normal mutation lifecycle order: undoStep -> mutate -> commit -> afterCommit -> undoStep -> showUndoToast
  const rec = makeRecorder({version: 1, boxes: [{id: 'c1', frames: 73, prompt: 'a'}]});
  const outcome = commitWithUndoToast(rec.editor, (state) => {
    rec.events.push('mutate');
    state.boxes[0].prompt = 'updated';
    return {clipNum: 1};
  }, {
    afterCommit: () => rec.events.push('afterCommit'),
    toast: ({clipNum}) => `Updated Clip ${clipNum}`,
  });
  assert.equal(outcome.committed, true);
  assert.equal(outcome.readOnly, false);
  assert.deepEqual(outcome.result, {clipNum: 1});
  assert.equal(outcome.toastMessage, 'Updated Clip 1');
  assert.deepEqual(rec.events, [
    'undoStep',
    'mutate',
    'commit',
    'afterCommit',
    'undoStep',
    'toast:Updated Clip 1',
  ]);

  // 2) Read-only via editor.readOnly
  rec.reset();
  rec.editor.readOnly = ['unknown-feature'];
  let readOnlyNotified = false;
  let mutated = false;
  const ro1 = commitWithUndoToast(rec.editor, () => {
    mutated = true;
    return 1;
  }, {
    onReadOnly: () => { readOnlyNotified = true; },
    toast: 'Should not fire',
  });
  assert.equal(ro1.committed, false);
  assert.equal(ro1.readOnly, true);
  assert.equal(readOnlyNotified, true);
  assert.equal(mutated, false);
  assert.equal(rec.undoSteps, 0);
  assert.equal(rec.commits, 0);
  assert.equal(rec.toasts.length, 0);

  // 3) Read-only via editor.promptDraftsReady() === false (evaluated only once)
  rec.reset();
  rec.editor.readOnly = [];
  let promptDraftsChecks = 0;
  rec.editor.promptDraftsReady = () => {
    promptDraftsChecks += 1;
    return false;
  };
  const ro2 = commitWithUndoToast(rec.editor, () => {
    mutated = true;
    return 1;
  }, {toast: 'Should not fire'});
  assert.equal(promptDraftsChecks, 1, 'isEditorReadOnly/promptDraftsReady should be invoked exactly once on blocked branch');
  assert.equal(ro2.committed, false);
  assert.equal(ro2.readOnly, true);
  assert.equal(ro2.noOp, false);
  assert.equal(ro2.commitFailed, false);
  assert.equal(mutated, false);
  assert.equal(rec.undoSteps, 0);
  assert.equal(rec.commits, 0);
  assert.equal(rec.toasts.length, 0);
  assert.equal(isEditorReadOnly(rec.editor), true);
  delete rec.editor.promptDraftsReady;

  // 4) No-op via UNDO_MUTATION_NOOP and via shouldCommit: () => false
  rec.reset();
  const noop1 = commitWithUndoToast(rec.editor, () => UNDO_MUTATION_NOOP, {toast: 'No-op'});
  assert.equal(noop1.committed, false);
  assert.equal(noop1.noOp, true);
  assert.equal(noop1.commitFailed, false);
  assert.equal(rec.undoSteps, 1);
  assert.equal(rec.commits, 0);
  assert.equal(rec.toasts.length, 0);

  rec.reset();
  const noop2 = commitWithUndoToast(rec.editor, () => ({changed: 0}), {
    shouldCommit: (r) => r.changed > 0,
    toast: 'No-op',
  });
  assert.equal(noop2.committed, false);
  assert.equal(noop2.noOp, true);
  assert.equal(noop2.commitFailed, false);
  assert.deepEqual(noop2.result, {changed: 0});
  assert.equal(rec.undoSteps, 1);
  assert.equal(rec.commits, 0);
  assert.equal(rec.toasts.length, 0);

  // 5) commit() returning false skips afterCommit, trailing undoStep, and toast, and flags commitFailed
  rec.reset();
  const origCommit = rec.editor.commit;
  rec.editor.commit = () => false;
  let afterRan = false;
  const aborted = commitWithUndoToast(rec.editor, () => 'ok', {
    afterCommit: () => { afterRan = true; },
    toast: 'Should not fire',
  });
  assert.equal(aborted.committed, false);
  assert.equal(aborted.readOnly, false);
  assert.equal(aborted.noOp, false);
  assert.equal(aborted.commitFailed, true);
  assert.equal(afterRan, false);
  assert.equal(rec.undoSteps, 1);
  assert.equal(rec.toasts.length, 0);
  rec.editor.commit = origCommit;

  // 6) Thrown error propagates without commit, trailing undoStep, or toast
  rec.reset();
  assert.throws(() => commitWithUndoToast(rec.editor, () => {
    throw new Error('boom');
  }, {toast: 'Should not fire'}), /boom/);
  assert.equal(rec.undoSteps, 1);
  assert.equal(rec.commits, 0);
  assert.equal(rec.toasts.length, 0);

  // 7) Partial mock editor without host works safely
  let partialCommits = 0;
  const partialEditor = {state: {boxes: []}, commit: () => { partialCommits += 1; }};
  const partialRes = commitWithUndoToast(partialEditor, () => 'done', {toast: 'Safe toast'});
  assert.equal(partialRes.committed, true);
  assert.equal(partialCommits, 1);
});

test('Panel 1 (Continuity Sheet): applyIdentityAnchors records 2 host.undoStep calls and emits undo toast', () => {
  const state = {
    version: 1,
    boxes: [
      {id: 'c1', frames: 73, cut: true, prompt: 'Mara enters.'},
      {id: 'c2', frames: 68, cut: false, prompt: 'Mara speaks.'},
    ],
  };
  const rec = makeRecorder(state);
  const modal = new ContinuitySheetModal(rec.editor);
  const ok = modal.applyIdentityAnchors('c2', [
    {box: 'c1', frame: 24, label: 'Mara root'},
    {box: 'c1', frame: 48, label: 'Mara close'},
  ]);
  assert.equal(ok, true);
  assert.equal(rec.undoSteps, 2);
  assert.equal(rec.commits, 1);
  assert.deepEqual(rec.events.slice(0, 3), ['undoStep', 'commit', 'undoStep']);
  assert.equal(rec.toasts.length, 1);
  assert.match(rec.toasts[0].message, /2 visual memory anchors.*Clip 2/);

  // Read-only guard skips commit, undoStep, and toast
  rec.reset();
  rec.editor.readOnly = ['future-feat'];
  const blocked = modal.applyIdentityAnchors('c2', [{box: 'c1', frame: 12, label: 'Root'}]);
  assert.equal(blocked, false);
  assert.equal(rec.undoSteps, 0);
  assert.equal(rec.commits, 0);
  assert.equal(rec.toasts.length, 0);
});

test('Panel 2 (Rough Cut Advisor): applyRoughCutTrims brackets commits with undoStep + toast and skips no-op / read-only', () => {
  const state = {
    version: 1,
    boxes: [
      {id: 'c1', frames: 124, cut: true, prompt: 'Intro.'},
      {id: 'c2', frames: 124, cut: false, prompt: 'Follow-up.'},
    ],
  };
  const rec = makeRecorder(state);
  const res = applyRoughCutTrims(state, [
    {box_id: 'c1', clip_index: 0, suggested_trim_in: 6, suggested_trim_out: 110},
  ], {editor: rec.editor});
  assert.equal(res.applied_count, 1);
  assert.equal(rec.undoSteps, 2);
  assert.equal(rec.commits, 1);
  assert.equal(rec.toasts.length, 1);
  assert.match(rec.toasts[0].message, /1 clip/);

  // No-op (empty suggestions) skips commit, trailing undoStep, and toast
  rec.reset();
  const noop = applyRoughCutTrims(state, [], {editor: rec.editor});
  assert.equal(noop.applied_count, 0);
  assert.equal(rec.commits, 0);
  assert.equal(rec.toasts.length, 0);

  // Read-only skips everything
  rec.reset();
  rec.editor.readOnly = ['future-feat'];
  const ro = applyRoughCutTrims(state, [
    {box_id: 'c2', clip_index: 1, suggested_trim_in: 4, suggested_trim_out: 100},
  ], {editor: rec.editor});
  assert.equal(ro.applied_count, 0);
  assert.equal(rec.undoSteps, 0);
  assert.equal(rec.commits, 0);
  assert.equal(rec.toasts.length, 0);
});

test('Panel 3 (Cutaway Assistant): TimelineEditor.openCutawayAssistant commits via runUndoableMutation with toast', async () => {
  let savedText = JSON.stringify({
    version: 1,
    boxes: [
      {id: 'c1', frames: 73, cut: true, prompt: 'Mara looks across the diner.'},
      {id: 'c2', frames: 68, cut: false, prompt: 'Devon responds.'},
    ],
  });
  const events = [];
  const toasts = [];
  const host = {
    read: () => savedText,
    write: (text) => { savedText = text; return true; },
    context: () => 39,
    connected: () => ({images: [], audios: []}),
    references: () => [],
    refFiles: () => [],
    voices: () => [],
    images: () => [],
    loras: () => [],
    watch: () => ({running: false}),
    title: () => 'Test',
    changed: () => {},
    undoStep: () => { events.push('undoStep'); },
    showUndoToast: (message) => { toasts.push(message); events.push(`toast:${message}`); },
  };
  const editor = new TimelineEditor(host);
  editor.load();

  const dialogPromise = editor.openCutawayAssistant(0);
  assert.ok(dialogPromise, 'Cutaway Assistant dialog opened');
  const dialog = findAll(document.body, (n) => n.tagName === 'DIALOG' && n.classList?.contains?.('h3cca-dialog')).at(-1);
  assert.ok(dialog, 'Found mounted Cutaway Assistant dialog');
  const applyBtn = findAll(dialog, (n) => n.tagName === 'BUTTON' && /Add Cutaway/i.test(n.textContent || ''))[0];
  assert.ok(applyBtn, 'Found Add Cutaway button');
  applyBtn.click();
  const res = await dialogPromise;
  assert.equal(res?.action, 'apply');

  assert.equal(events.filter((e) => e === 'undoStep').length, 2);
  assert.equal(toasts.length, 1);
  assert.match(toasts[0], /cutaway layer.*Clip 1/i);
});

test('Panel 4 (Join Repair): draftJoinBridgeWithAI and executeJoinRepair emit 2 undoSteps + toast and roll back on error', async () => {
  const state = {
    version: 1,
    boxes: [
      {id: 'c1', frames: 73, cut: true, prompt: 'Mara in the kitchen.'},
      {id: 'c2', frames: 68, cut: true, prompt: 'Mara walks into the hall.'},
    ],
    bridges: [{id: 'br1', before: 'c2', mode: 'edit', left: 12, right: 12, prompt: 'Old prompt'}],
  };
  const rec = makeRecorder(state, {
    host: {
      draftBridge: async () => ({ok: true, prompt: 'Seamless turn from kitchen to hall.'}),
    },
  });

  // 1) draftJoinBridgeWithAI
  await draftJoinBridgeWithAI(rec.editor, 1);
  assert.equal(rec.undoSteps, 2);
  assert.equal(rec.commits, 1);
  assert.equal(rec.toasts.length, 1);
  assert.match(rec.toasts[0].message, /bridge prompt.*Clip 2/i);
  assert.equal(state.bridges[0].prompt, 'Seamless turn from kitchen to hall.');

  // 2) executeJoinRepair success
  rec.reset();
  const okRes = executeJoinRepair(rec.editor, 'mark_new_scene', {boxIndex: 1});
  assert.equal(okRes.ok, true);
  assert.equal(rec.undoSteps, 2);
  assert.equal(rec.commits, 1);
  assert.equal(rec.toasts.length, 1);
  assert.match(rec.toasts[0].message, /Clip 2.*New scene/i);

  // 3) executeJoinRepair error rolls back stateBackup without commit or toast
  rec.reset();
  const snapshotBefore = structuredClone(rec.editor.state);
  const errRes = executeJoinRepair(rec.editor, 'nonexistent_recipe', {boxIndex: 1});
  assert.equal(errRes.ok, false);
  assert.equal(errRes.reason, 'error');
  assert.equal(rec.commits, 0);
  assert.equal(rec.toasts.length, 0);
  assert.equal(rec.undoSteps, 1);
  assert.deepEqual(rec.editor.state, snapshotBefore);
});

test('Panel 5 (Beat Edit): stamp, clear, conform, and split emit 2 undoSteps + toast; no-op clear skips commit & toast', async () => {
  const audioClip = {id: 'a1', slot: 'music1', file: 'music.wav', start: 0, source_start: 0, duration: 8, windows: [{start: 0, source_start: 0, duration: 8}]};
  const state = {
    version: 1,
    boxes: [
      {id: 'c1', frames: 73, cut: true, prompt: 'Shot 1.'},
      {id: 'c2', frames: 68, cut: true, prompt: 'Shot 2.'},
    ],
    audio_clips: [audioClip],
  };
  const rec = makeRecorder(state, {
    isClipRendered: () => false,
    statusOf: () => null,
  });
  const beatSecs = [0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0];
  const fakeAudioLanes = {
    editor: rec.editor,
    clips: [audioClip],
    selected: 'music1',
    findingBeats: false,
    sourceUrl: () => '/audio/music.wav',
    beats: new Map([['/audio/music.wav', beatSecs]]),
    detectBeats: async () => beatSecs,
  };
  const panel = new BeatEditControls(fakeAudioLanes);

  // 1) Stamp beat markers
  await panel.handleStampMarkers();
  assert.equal(rec.undoSteps, 2);
  assert.equal(rec.commits, 1);
  assert.equal(rec.toasts.length, 1);
  assert.match(rec.toasts[0].message, /Stamped \d+ bar marker/);

  // 2) Clear beat markers
  rec.reset();
  panel.handleClearMarkers();
  assert.equal(rec.undoSteps, 2);
  assert.equal(rec.commits, 1);
  assert.equal(rec.toasts.length, 1);
  assert.match(rec.toasts[0].message, /Cleared \d+ beat marker/);

  // 3) Clear again (no-op: 0 markers to clear) skips commit & toast
  rec.reset();
  panel.handleClearMarkers();
  assert.equal(rec.commits, 0);
  assert.equal(rec.toasts.length, 0);

  // 4) Conform clips to beats
  rec.reset();
  await panel.handleConform('conform');
  assert.equal(rec.undoSteps, 2);
  assert.equal(rec.commits, 1);
  assert.equal(rec.toasts.length, 1);
  assert.match(rec.toasts[0].message, /Conformed \d+ clip/);

  // 5) Adjacent J/L split cut
  rec.reset();
  rec.editor.selected = 1;
  panel.handleAdjacentSplit('j', 6);
  assert.equal(rec.undoSteps, 2);
  assert.equal(rec.commits, 1);
  assert.equal(rec.toasts.length, 1);
  assert.match(rec.toasts[0].message, /J-Cut 6f.*Clip 1.*Clip 2/);
});

test('Panel 6 (Transcript Panel): direct AI chunk, audio patch create/update, and split paths emit 2 undoSteps + toast', () => {
  const state = {
    version: 1,
    boxes: [
      {id: 'c1', frames: 73, cut: true, prompt: 'Mara speaks clearly.'},
    ],
    timed_text: [
      {
        id: 'tt1',
        box: 'c1',
        segments: [
          {
            start: 0,
            end: 3,
            text: 'Hello world today',
            words: [
              {word: 'Hello', start: 0.25, end: 0.75},
              {word: 'world', start: 1.0, end: 1.5},
              {word: 'today', start: 1.75, end: 2.25},
            ],
          },
        ],
      },
    ],
  };
  const rec = makeRecorder(state, {
    isClipRendered: () => true,
    renderTrack: () => {},
    inspect: () => {},
  });
  const panel = new TranscriptPanel(rec.editor);
  panel.render();
  panel.selectedFrameRange = () => ({
    inFrame: 12,
    outFrame: 36,
    words: [{text: 'world'}],
    outputStartSec: 0.5,
    outputEndSec: 1.5,
    boxIndex: 0,
  });

  // 1) AI chunk patch
  const aiRes = panel.aiEditSelection();
  assert.equal(aiRes.routed, 'patch');
  assert.equal(rec.undoSteps, 2);
  assert.equal(rec.commits, 1);
  assert.equal(rec.toasts.length, 1);
  assert.match(rec.toasts[0].message, /AI chunk patch.*Clip 1/);

  // 2) Audio patch create (fallback path)
  rec.reset();
  const muteRes = panel.audioPatchSelection('mute');
  assert.equal(muteRes.routed, 'patch');
  assert.equal(rec.undoSteps, 2);
  assert.equal(rec.commits, 1);
  assert.equal(rec.toasts.length, 1);
  assert.match(rec.toasts[0].message, /Muted words on Clip 1/);

  // 3) Audio patch update existing (fallback path)
  rec.reset();
  const duckRes = panel.audioPatchSelection('duck', {gainDb: -10});
  assert.equal(duckRes.routed, 'patch');
  assert.equal(duckRes.existing, true);
  assert.equal(rec.undoSteps, 2);
  assert.equal(rec.commits, 1);
  assert.equal(rec.toasts.length, 1);
  assert.match(rec.toasts[0].message, /Ducked \(-10 dB\) words on Clip 1/);

  // 4) Split at selection (fallback path)
  rec.reset();
  const splitRes = panel.splitAtSelection('start');
  assert.ok(splitRes);
  assert.equal(rec.undoSteps, 2);
  assert.equal(rec.commits, 1);
  assert.equal(rec.toasts.length, 1);
  assert.match(rec.toasts[0].message, /Split Clip 1 at f12/);
});

test('Panel 7 (Takes): addToComp emits 2 host.undoStep calls + showUndoToast', () => {
  const state = {
    version: 1,
    boxes: [
      {id: 'c1', frames: 73, cut: true, prompt: 'Mara looks up.'},
    ],
  };
  const rec = makeRecorder(state);
  rec.editor.activeRange = () => ({start: 10, end: 40});
  rec.editor.classifyActiveRange = () => ({kind: 'clip', boxIndex: 0, localIn: 10, localOut: 40});
  const panel = new TakesPanel(rec.editor);
  panel.list = {box: 'c1'};
  panel.setNote = () => {};

  const patchId = panel.addToComp(panel.boxSection, {
    created: '2026-01-01T00:00:00Z',
    file: 't2.mp4',
    frames: 73,
  });
  assert.ok(patchId);
  assert.equal(rec.undoSteps, 2);
  assert.equal(rec.commits, 1);
  assert.equal(rec.toasts.length, 1);
  assert.match(rec.toasts[0].message, /Added take to comp on Clip 1.*f10–f40/);
});

test('Panel 8 (Frame Capture): all four direct mutation paths emit 2 host.undoStep calls and showUndoToast', async () => {
  const sha = 'a'.repeat(64);
  const fakeFetch = async () => ({
    ok: true,
    status: 200,
    json: async () => ({
      ok: true,
      file: {filename: 'captured_f12.png', subfolder: '', type: 'output'},
      sha256: sha,
    }),
  });
  const state = {
    version: 1,
    boxes: [
      {id: 'c1', frames: 73, cut: true, prompt: 'Mara enters.'},
      {id: 'c2', frames: 68, cut: false, prompt: 'Mara sits.'},
    ],
    bible: {
      entities: [{id: 'e_mara', name: 'Mara', kind: 'character', description: 'Red coat'}],
    },
  };
  const status = {
    ok: true,
    boxes: [
      {id: 'c1', status: 'done', video: {file: 'c1.mp4', frames: 73, fps: 24}},
      {id: 'c2', status: 'next'},
    ],
  };
  const rec = makeRecorder(state, {
    status,
    isClipRendered: (i) => i === 0,
    statusOf: (box) => status.boxes.find((b) => b.id === box.id) ?? null,
    inspect: () => {},
  });
  const match = {
    kind: 'clip',
    boxId: 'c1',
    boxIndex: 0,
    clipNumber: 1,
    sourceFrame: 12,
    videoFile: 'c1.mp4',
  };

  // 1) grabFrameToPictures
  const grabRes = await grabFrameToPictures(rec.editor, match, {fetchImpl: fakeFetch});
  assert.equal(grabRes.ok, true);
  assert.equal(rec.undoSteps, 2);
  assert.equal(rec.commits, 1);
  assert.equal(rec.toasts.length, 1);
  assert.match(rec.toasts[0].message, /Grabbed Clip 1 f12 to @image/);

  // 2) pinFrameToCastEntity (direct fallback path)
  rec.reset();
  const castRes = await pinFrameToCastEntity(rec.editor, match, {
    entityId: 'e_mara',
    mode: 'portrait',
    fetchImpl: fakeFetch,
  });
  assert.equal(castRes.ok, true);
  assert.equal(rec.undoSteps, 2);
  assert.equal(rec.commits, 1);
  assert.equal(rec.toasts.length, 1);
  assert.match(rec.toasts[0].message, /Pinned Clip 1 f12.*Mara portrait/);

  // 3) setFrameAsClipGuide (direct fallback path)
  rec.reset();
  const guideRes = await setFrameAsClipGuide(rec.editor, match, {
    destination: 'next_first',
    fetchImpl: fakeFetch,
  });
  assert.equal(guideRes.ok, true);
  assert.equal(rec.undoSteps, 2);
  assert.equal(rec.commits, 1);
  assert.equal(rec.toasts.length, 1);
  assert.match(rec.toasts[0].message, /Pinned Clip 1 f12 as Clip 2/);

  // 4) openKeyframeFixPatchAtFrame (direct fallback path)
  rec.reset();
  const patchRes = openKeyframeFixPatchAtFrame(rec.editor, match);
  assert.equal(patchRes.ok, true);
  assert.equal(rec.undoSteps, 2);
  assert.equal(rec.commits, 1);
  assert.equal(rec.toasts.length, 1);
  assert.match(rec.toasts[0].message, /Keyframe Fix patch on Clip 1/);
});

test('Regression: UNDO_MUTATION_NOOP works across versioned (?v=) and unversioned ESM instances via TimelineEditor.runUndoableMutation', () => {
  let savedText = JSON.stringify({
    version: 1,
    boxes: [{id: 'c1', frames: 73, cut: true, prompt: 'Shot 1.'}],
  });
  let writes = 0;
  let undoSteps = 0;
  const toasts = [];
  const host = {
    read: () => savedText,
    write: (text) => { writes += 1; savedText = text; return true; },
    context: () => 39,
    connected: () => ({images: [], audios: []}),
    references: () => [],
    refFiles: () => [],
    voices: () => [],
    images: () => [],
    loras: () => [],
    watch: () => ({running: false}),
    title: () => 'Test',
    changed: () => {},
    undoStep: () => { undoSteps += 1; },
    showUndoToast: (message) => { toasts.push(message); },
  };
  const editor = new TimelineEditor(host);
  editor.load();
  writes = 0;
  undoSteps = 0;

  assert.equal(UNDO_MUTATION_NOOP, Symbol.for('h3c.undoMutationNoop'));
  const outcome = editor.runUndoableMutation(() => UNDO_MUTATION_NOOP, {toast: 'Should not fire'});
  assert.equal(outcome.committed, false);
  assert.equal(outcome.noOp, true);
  assert.equal(outcome.commitFailed, false);
  assert.equal(writes, 0, 'No-op mutation must not commit/write');
  assert.equal(undoSteps, 1, 'No-op mutation must skip trailing undoStep');
  assert.equal(toasts.length, 0, 'No-op mutation must not show undo toast');
});

test('Regression: commit() === false is surfaced as commit failure (not read-only or success) across panels', async () => {
  // 1) JoinRepair: executeJoinRepair returns commit_failed with followNote and rolls back state
  {
    const state = {
      version: 1,
      boxes: [
        {id: 'c1', frames: 73, cut: true, prompt: 'Shot 1.'},
        {id: 'c2', frames: 68, cut: false, prompt: 'Shot 2.'},
      ],
    };
    const rec = makeRecorder(state, {
      followNote: 'Save rejected: validation error.',
      commit: () => false,
    });
    const before = structuredClone(state);
    const res = executeJoinRepair(rec.editor, 'mark_new_scene', {boxIndex: 1});
    assert.equal(res.ok, false);
    assert.equal(res.reason, 'commit_failed');
    assert.equal(res.error, 'Save rejected: validation error.');
    assert.deepEqual(rec.editor.state, before);
    assert.equal(rec.toasts.length, 0);
  }

  // 2) TranscriptPanel: aiEditSelection, audioPatchSelection (create & update), splitAtSelection
  {
    const state = {
      version: 1,
      boxes: [
        {
          id: 'c1',
          frames: 73,
          cut: true,
          prompt: 'Mara speaks.',
          patches: [],
        },
      ],
      timed_text: [
        {
          id: 'tt1',
          box: 'c1',
          segments: [{start: 0, end: 3, text: 'Hello world', words: [{word: 'Hello', start: 0.5, end: 1.5}]}],
        },
      ],
    };
    const rec = makeRecorder(state, {
      followNote: 'Validation failed on commit.',
      commit: () => false,
      isClipRendered: () => true,
      renderTrack: () => {},
      inspect: () => {},
    });
    const panel = new TranscriptPanel(rec.editor);
    panel.render();
    panel.selectedFrameRange = () => ({
      inFrame: 12,
      outFrame: 36,
      words: [{text: 'Hello'}],
      outputStartSec: 0.5,
      outputEndSec: 1.5,
      boxIndex: 0,
    });

    const errors = [];
    const notices = [];
    panel.showError = (msg) => { if (msg) errors.push(msg); };
    panel.showNotice = (msg) => { if (msg) notices.push(msg); };

    const aiRes = panel.aiEditSelection();
    assert.equal(aiRes.routed, 'none');
    assert.equal(aiRes.reason, 'commit_failed');
    assert.equal(aiRes.error, 'Validation failed on commit.');
    assert.equal(errors.at(-1), 'Validation failed on commit.');
    assert.equal(notices.length, 0);

    // audioPatchSelection create fallback
    rec.editor.state.boxes[0].patches = [];
    const createRes = panel.audioPatchSelection('mute');
    assert.equal(createRes.routed, 'none');
    assert.equal(createRes.reason, 'commit_failed');
    assert.equal(errors.at(-1), 'Validation failed on commit.');
    assert.equal(notices.length, 0);

    // audioPatchSelection update existing fallback (previously ignored commit failure!)
    rec.editor.state.boxes[0].patches = [
      {id: 'p_exist', kind: 'audio_patch', in_frame: 12, out_frame: 36, audio_mode: 'mute', bypass: false},
    ];
    const updateRes = panel.audioPatchSelection('duck', {gainDb: -10});
    assert.equal(updateRes.routed, 'none');
    assert.equal(updateRes.reason, 'commit_failed');
    assert.equal(errors.at(-1), 'Validation failed on commit.');
    assert.equal(notices.length, 0);

    // splitAtSelection fallback
    const splitRes = panel.splitAtSelection('start');
    assert.equal(splitRes, null);
    assert.equal(errors.at(-1), 'Validation failed on commit.');
    assert.equal(notices.length, 0);
  }

  // 3) BeatEditControls: runUndoable returns false on commitFailed, preserves result on noOp
  {
    const audioClip = {id: 'a1', slot: 'music1', file: 'music.wav', start: 0, source_start: 0, duration: 8, windows: [{start: 0, source_start: 0, duration: 8}]};
    const state = {
      version: 1,
      boxes: [
        {id: 'c1', frames: 73, cut: true, prompt: 'Shot 1.'},
        {id: 'c2', frames: 68, cut: true, prompt: 'Shot 2.'},
      ],
      audio_clips: [audioClip],
    };
    const rec = makeRecorder(state, {
      selected: 1,
      commit: () => false,
      isClipRendered: () => false,
      statusOf: () => null,
    });
    const fakeAudioLanes = {
      editor: rec.editor,
      clips: [audioClip],
      selected: 'music1',
      findingBeats: false,
      sourceUrl: () => '/audio/music.wav',
      beats: new Map(),
      detectBeats: async () => [],
    };
    const panel = new BeatEditControls(fakeAudioLanes);
    const statuses = [];
    panel.setStatus = (msg) => { if (msg) statuses.push(msg); };

    // commit() === false => runUndoable returns false, handleAdjacentSplit does NOT report success
    panel.handleAdjacentSplit('j', 6);
    assert.equal(statuses.length, 0, 'handleAdjacentSplit must not report success when commit() returns false');
    assert.equal(rec.toasts.length, 0);

    // Intentional noOp (0 markers to clear) still returns outcome.result so status reports 0 cleared
    panel.handleClearMarkers();
    assert.equal(statuses.length, 1);
    assert.match(statuses[0], /Cleared 0 beat markers/);
  }

  // 4) FrameCapture: commit() === false throws followNote/fallback (not read-only) and cleans up picture on pinFrameToCastEntity
  {
    const sha = 'b'.repeat(64);
    const fakeFetch = async () => ({
      ok: true,
      status: 200,
      json: async () => ({
        ok: true,
        file: {filename: 'captured_f12.png', subfolder: '', type: 'output'},
        sha256: sha,
      }),
    });
    const state = {
      version: 1,
      boxes: [
        {id: 'c1', frames: 73, cut: true, prompt: 'Mara enters.'},
        {id: 'c2', frames: 68, cut: false, prompt: 'Mara sits.'},
      ],
      bible: {
        entities: [{id: 'e_mara', name: 'Mara', kind: 'character', description: 'Red coat'}],
      },
      pictures: [],
    };
    const status = {
      ok: true,
      boxes: [
        {id: 'c1', status: 'done', video: {file: 'c1.mp4', frames: 73, fps: 24}},
        {id: 'c2', status: 'next'},
      ],
    };
    const rec = makeRecorder(state, {
      status,
      followNote: 'Disk write failed.',
      commit: () => false,
      isClipRendered: (i) => i === 0,
      statusOf: (box) => status.boxes.find((b) => b.id === box.id) ?? null,
    });
    const match = {
      kind: 'clip',
      boxId: 'c1',
      boxIndex: 0,
      clipNumber: 1,
      sourceFrame: 12,
      videoFile: 'c1.mp4',
    };

    await assert.rejects(
      () => grabFrameToPictures(rec.editor, match, {fetchImpl: fakeFetch}),
      /Disk write failed\./,
    );
    rec.editor.state.pictures = [];
    await assert.rejects(
      () => pinFrameToCastEntity(rec.editor, match, {entityId: 'e_mara', mode: 'portrait', fetchImpl: fakeFetch}),
      /Disk write failed\./,
    );
    assert.equal(rec.editor.state.pictures.length, 0, 'pinFrameToCastEntity must remove added picture slot on commit failure');

    delete rec.editor.followNote;
    await assert.rejects(
      () => setFrameAsClipGuide(rec.editor, match, {destination: 'next_first', fetchImpl: fakeFetch}),
      /Could not commit timeline changes\./,
    );
    assert.throws(
      () => openKeyframeFixPatchAtFrame(rec.editor, match),
      /Could not commit timeline changes\./,
    );
  }
});

test('Regression: async FrameCapture helpers check promptDraftsReady() before calling backend frame extraction', async () => {
  let fetchCalls = 0;
  const spyFetch = async () => {
    fetchCalls += 1;
    throw new Error('fetchImpl should never be called when promptDraftsReady() returns false');
  };
  const state = {
    version: 1,
    boxes: [
      {id: 'c1', frames: 73, cut: true, prompt: 'Mara enters.'},
      {id: 'c2', frames: 68, cut: false, prompt: 'Mara sits.'},
    ],
    bible: {
      entities: [{id: 'e_mara', name: 'Mara', kind: 'character', description: 'Red coat'}],
    },
  };
  const status = {
    ok: true,
    boxes: [
      {id: 'c1', status: 'done', video: {file: 'c1.mp4', frames: 73, fps: 24}},
      {id: 'c2', status: 'next'},
    ],
  };
  const rec = makeRecorder(state, {
    status,
    readOnly: [],
    promptDraftsReady: () => false,
    isClipRendered: (i) => i === 0,
    statusOf: (box) => status.boxes.find((b) => b.id === box.id) ?? null,
  });
  const match = {
    kind: 'clip',
    boxId: 'c1',
    boxIndex: 0,
    clipNumber: 1,
    sourceFrame: 12,
    videoFile: 'c1.mp4',
  };

  await assert.rejects(
    () => grabFrameToPictures(rec.editor, match, {fetchImpl: spyFetch}),
    /Timeline is currently read-only\./,
  );
  await assert.rejects(
    () => pinFrameToCastEntity(rec.editor, match, {entityId: 'e_mara', mode: 'portrait', fetchImpl: spyFetch}),
    /Timeline is currently read-only\./,
  );
  await assert.rejects(
    () => setFrameAsClipGuide(rec.editor, match, {destination: 'next_first', fetchImpl: spyFetch}),
    /Timeline is currently read-only\./,
  );
  assert.equal(fetchCalls, 0, 'Backend frame extraction must not run when promptDraftsReady() is false');
});
