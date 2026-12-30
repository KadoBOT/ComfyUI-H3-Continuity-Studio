import test from 'node:test';
import assert from 'node:assert/strict';
import {installDom, findAll, buttonNamed} from './fake_dom.mjs';

installDom();

// Extend FakeElement with minimal query/focus/dialog helpers matching Studio browser behavior.
const FakeElementProto = Object.getPrototypeOf(document.createElement('div'));
const origDispatch = FakeElementProto.dispatchEvent;
FakeElementProto.dispatchEvent = function (event) {
  if (event && event.target == null) {
    try { Object.defineProperty(event, 'target', {value: this, configurable: true}); } catch {}
  }
  return origDispatch.call(this, event);
};
FakeElementProto.focus ??= function () { document.activeElement = this; };
FakeElementProto.blur ??= function () { if (document.activeElement === this) document.activeElement = null; };
FakeElementProto.showModal ??= function () { this.open = true; };
FakeElementProto.close ??= function () {
  this.open = false;
  this.dispatchEvent({type: 'close', bubbles: false});
};
FakeElementProto.matches ??= function (selector) {
  return selector.split(',').some((part) => {
    const s = part.trim();
    if (!s) return false;
    if (s.startsWith('.')) return this.classList.contains(s.slice(1));
    if (s.startsWith('[')) {
      const m = /^\[([^=\]]+)(?:="?([^"\]]+)"?)?\]$/.exec(s);
      if (!m) return false;
      const val = this.getAttribute(m[1]);
      return m[2] === undefined ? val !== null : val === m[2];
    }
    return this.tagName === s.toUpperCase();
  });
};
FakeElementProto.querySelectorAll ??= function (selector) {
  return findAll(this, (node) => node !== this && node.matches?.(selector));
};
FakeElementProto.querySelector ??= function (selector) {
  return this.querySelectorAll(selector)[0] ?? null;
};

if (!document.body) {
  document.body = document.createElement('body');
}
// Document-level event listeners for capture-phase keyboard isolation verification.
const docCaptureListeners = new Map();
document.addEventListener = (type, fn, capture = false) => {
  const key = `${type}:${Boolean(capture)}`;
  if (!docCaptureListeners.has(key)) docCaptureListeners.set(key, []);
  docCaptureListeners.get(key).push(fn);
};
document.removeEventListener = (type, fn, capture = false) => {
  const key = `${type}:${Boolean(capture)}`;
  docCaptureListeners.set(key, (docCaptureListeners.get(key) ?? []).filter((f) => f !== fn));
};
document.dispatchCaptureKey = (event) => {
  let immediateStopped = false;
  event.stopImmediatePropagation = () => { immediateStopped = true; };
  for (const fn of [...(docCaptureListeners.get('keydown:true') ?? [])]) {
    fn(event);
    if (immediateStopped) break;
  }
};

if (typeof globalThis.CustomEvent !== 'function') {
  globalThis.CustomEvent = class CustomEvent {
    constructor(type, init = {}) {
      this.type = type;
      this.bubbles = Boolean(init.bubbles);
      this.detail = init.detail;
    }
  };
}

const model = await import('../../web/h3c_timeline_model.mjs');
const {TakesPanel} = await import('../../web/h3c_takes.mjs');
const {
  canCompareTakes,
  resolveSectionCandidates,
  resolvePrecedingLeadIn,
  pickDefaultPair,
  openTakeCompare,
  closeActiveTakeCompare,
  getActiveTakeCompare,
} = await import('../../web/h3c_take_compare.mjs');

const settle = () => new Promise((resolve) => setTimeout(resolve, 0));
const mediaFile = (filename, extra = {}) => ({
  filename,
  subfolder: 'h3_sequences/seq1',
  type: 'output',
  ...extra,
});

function makeTake(num, extra = {}) {
  const created = `2026-12-20T12:0${num}:00`;
  return {
    ...(num > 0 ? {folder: `takes/t${num}`} : {}),
    created,
    seed: 1000 + num,
    usable: true,
    why: '',
    rating: 0,
    tag: '',
    video: mediaFile(`take_${num}.mp4`, {v: created}),
    generation: {width: 1280, height: 720, frames: 96, fps: 24},
    ...extra,
  };
}

function makeHarness({
  selected = 1,
  boxes = null,
  bridges = [],
  statusBoxes = null,
  statusBridges = [],
  boxList = null,
  bridgeList = null,
  patchList = null,
  target = 'box',
  activeRange = null,
  projectAttached = false,
  readOnly = [],
  onTakesRequest = null,
} = {}) {
  const state = model.parseState(JSON.stringify({
    version: 1,
    boxes: boxes ?? [
      {id: 'b1', frames: 96, exact: true, prompt: 'Clip 1 outgoing walk.'},
      {id: 'b2', frames: 96, exact: true, cut: true, prompt: 'Clip 2 reaction.'},
    ],
    ...(bridges.length ? {bridges} : {}),
  }));

  const requests = [];
  const commits = [];
  const undoSteps = [];
  let currentRange = activeRange;

  const resolvedStatusBoxes = statusBoxes ?? [
    {id: 'b1', status: 'done', video: {file: mediaFile('b1_active.mp4'), frames: 96, fps: 24}},
    {id: 'b2', status: 'done', video: {file: mediaFile('b2_active.mp4'), frames: 96, fps: 24}},
  ];

  const defaultBoxList = boxList ?? {
    in_use: makeTake(0),
    takes: [makeTake(1, {rating: 4, tag: 'smooth'}), makeTake(2, {rating: 2})],
    warnings: [],
  };

  const editor = {
    state,
    selected,
    stale: false,
    activeTab: 'takes',
    readOnly,
    status: {
      ok: true,
      busy: false,
      boxes: resolvedStatusBoxes,
      bridges: statusBridges,
    },
    box() { return this.state.boxes[this.selected]; },
    statusOf(box) { return this.status.boxes.find((item) => item.id === box?.id) ?? null; },
    bridgeStatusOf(boxId) { return this.status.bridges.find((item) => item.box === boxId) ?? null; },
    activeRange() { return currentRange; },
    setRange(inFrame, outFrame) { currentRange = {inFrame, outFrame}; },
    classifyActiveRange(range) {
      if (!range) return null;
      return {
        kind: 'clip',
        boxIndex: this.selected,
        localIn: range.inFrame,
        localOut: range.outFrame,
      };
    },
    commit() { commits.push(JSON.parse(model.serialize(this.state))); },
    host: {
      projectAttached,
      undoStep: () => undoSteps.push(true),
      viewUrl: (file) => `/view?filename=${encodeURIComponent(file.filename)}&v=${encodeURIComponent(file.v ?? '')}`,
      takes: async (action, body) => {
        requests.push([action, body]);
        if (onTakesRequest) {
          const custom = await onTakesRequest(action, body);
          if (custom !== undefined) return custom;
        }
        if (action === 'list') {
          if (body.patch) return {ok: true, busy: false, patch: patchList};
          return {ok: true, busy: false, box: defaultBoxList, bridge: bridgeList};
        }
        return {ok: true};
      },
    },
  };

  const panel = new TakesPanel(editor, {target});
  return {editor, panel, requests, commits, undoSteps};
}

function dispatchKey(target, key, extra = {}) {
  let defaultPrevented = false;
  let propagationStopped = false;
  const event = {
    type: 'keydown',
    key,
    code: key === ' ' ? 'Space' : (extra.code ?? ''),
    bubbles: true,
    ctrlKey: false,
    metaKey: false,
    altKey: false,
    shiftKey: false,
    target,
    preventDefault() { defaultPrevented = true; },
    stopPropagation() { propagationStopped = true; },
    ...extra,
  };
  target.dispatchEvent(event);
  return {defaultPrevented, propagationStopped};
}

test('TakesPanel mounts Compare A/B on Clip, Bridge, and Patch takes only when >= 2 playable takes exist', async () => {
  closeActiveTakeCompare();

  // 1. Only 1 take (active only, 0 saved takes) -> Compare A/B hidden
  const single = makeHarness({
    boxList: {in_use: makeTake(0), takes: [], warnings: []},
  });
  single.panel.render();
  await settle();
  assert.equal(single.panel.boxSection.compareButton.hidden, true);

  // 2. Clip takes + Bridge takes (with active bridge video resolved via bridgeStatusOf fallback!)
  const multi = makeHarness({
    bridges: [{before: 'b2', mode: 'flf2va', frames: 37, prompt: 'Bridge pan.'}],
    statusBridges: [{box: 'b2', status: 'done', video: {file: mediaFile('br_active.mp4'), frames: 37, fps: 24}}],
    bridgeList: {
      in_use: {created: '2026-12-20T11:00:00', seed: 55}, // no inline .video -> tests status fallback
      takes: [makeTake(1, {generation: {frames: 37, fps: 24}})],
    },
  });
  multi.panel.render();
  await settle();

  assert.equal(multi.panel.boxSection.compareButton.hidden, false, 'Clip Compare A/B visible');
  assert.equal(multi.panel.bridgeSection.compareButton.hidden, false, 'Bridge Compare A/B visible');
  const clipRows = multi.panel.boxSection.rowsEl.children.filter((n) => n !== multi.panel.boxSection.confirmEl);
  assert.ok(buttonNamed(clipRows[0], 'Compare'), 'Saved take row renders Compare button');

  // Opening Take Compare modal targeting saved take 2 as Take B (header Compare A/B opens modal; row Compare dispatches stage compare)
  const modal = openTakeCompare(multi.panel.boxSection, {takeB: multi.panel.boxSection.drawnPart.takes[1]});
  assert.ok(modal?.isOpen, 'Compare modal opens targeting take 2 as Take B');
  assert.equal(modal.takeA.isActive, true);
  assert.equal(modal.takeB.take.folder, 'takes/t2');
  modal.close();

  // 3. Patch takes inside PatchInspector ({ target: 'patch' })
  const patchHarness = makeHarness({
    target: 'patch',
    boxes: [
      {id: 'b1', frames: 96, exact: true, prompt: 'Clip 1.'},
      {
        id: 'b2', frames: 96, exact: true, cut: true, prompt: 'Clip 2.',
        patches: [{id: 'p1', kind: 'ai_chunk', in_frame: 24, out_frame: 58, prompt: 'Fix smile.'}],
      },
    ],
    patchList: {
      in_use: makeTake(0, {generation: {frames: 34, fps: 24}}),
      takes: [makeTake(1, {generation: {frames: 34, fps: 24}})],
    },
  });
  patchHarness.panel.renderPatch('b2', 'p1');
  await settle();
  assert.equal(patchHarness.panel.patchSection.compareButton.hidden, false, 'Patch Compare A/B visible');
  patchHarness.panel.patchSection.compareButton.click();
  const patchModal = getActiveTakeCompare();
  assert.ok(patchModal?.isOpen);
  assert.equal(patchModal.kind, 'patch');
  assert.match(patchModal.titleEl.textContent, /Compare Patch Takes · Clip 2/);
  assert.equal(patchModal.compBtn.disabled, true, 'Comping disabled on patch takes');
  patchModal.close();
});

test('pickDefaultPair & Take A/B selectors support arbitrary pairing and instant A/B swap while preserving frame sync', async () => {
  closeActiveTakeCompare();
  const {panel} = makeHarness({
    boxList: {
      in_use: makeTake(0),
      takes: [
        makeTake(1, {rating: 1}),
        makeTake(2, {rating: 5, tag: 'best'}),
      ],
      warnings: [],
    },
  });
  panel.render();
  await settle();

  const modal = openTakeCompare(panel.boxSection);
  assert.ok(modal?.isOpen);
  // Default Take A = Active, Take B = highest-rated usable saved take (t2)
  assert.equal(modal.takeA.isActive, true);
  assert.equal(modal.takeB.take.folder, 'takes/t2');

  // Seek to frame 36 (1.5s at 24fps) and swap A <-> B
  modal.seek(1.5);
  assert.equal(modal.currentTakeFrame(), 36);
  assert.equal(Math.abs(modal.videoA.currentTime - 1.5) < 1e-4, true);
  assert.equal(Math.abs(modal.videoB.currentTime - 1.5) < 1e-4, true);

  modal.swapBtn.click();
  assert.equal(modal.takeA.take.folder, 'takes/t2');
  assert.equal(modal.takeB.isActive, true);
  assert.equal(modal.currentTakeFrame(), 36, 'Swap A <-> B preserves exact frame position');
  assert.equal(Math.abs(modal.videoA.currentTime - 1.5) < 1e-4, true);
  assert.equal(Math.abs(modal.videoB.currentTime - 1.5) < 1e-4, true);
  assert.equal(modal.useBBtn.disabled, true, 'Use Take B disables when slot B holds the active take');

  // Selecting slot A's current index in slot B auto-swaps so A and B remain distinct
  modal.selectB.value = String(modal.indexA);
  modal.selectB.fire('change');
  assert.notEqual(modal.indexA, modal.indexB);
  assert.equal(modal.takeB.take.folder, 'takes/t2');
  assert.equal(modal.takeA.isActive, true);

  modal.close();
});

test('3 visual compare modes: Side-by-Side (2-up), Interactive Split-Wipe curtain drag/keyboard, and Rapid A/B Flip (Tab)', async () => {
  closeActiveTakeCompare();
  const {panel} = makeHarness();
  panel.render();
  await settle();
  const modal = openTakeCompare(panel.boxSection);

  // 1. Default mode: Side-by-Side (2-up)
  assert.equal(modal.mode, 'side');
  assert.equal(modal.viewport.dataset.mode, 'side');
  assert.equal(modal.paneA.hidden, false);
  assert.equal(modal.paneB.hidden, false);
  assert.equal(modal.curtainEl.hidden, true);

  // 2. Switch to Interactive Split-Wipe
  modal.modeButtons.get('wipe').click();
  assert.equal(modal.mode, 'wipe');
  assert.equal(modal.viewport.dataset.mode, 'wipe');
  assert.equal(modal.curtainEl.hidden, false);
  assert.equal(modal.paneB.style.clipPath, 'inset(0 0 0 50%)');
  assert.equal(modal.curtainEl.style.left, '50%');

  // Drag vertical wipe curtain across viewport (mockWidth = 800 -> clientX 200 = 25%, clientX 620 = 77.5%)
  modal.viewport.dataset.mockWidth = '800';
  modal.viewport.dispatchEvent({type: 'pointerdown', button: 0, pointerId: 1, clientX: 200, bubbles: true});
  assert.equal(modal.wipePercent, 25);
  assert.equal(modal.paneB.style.clipPath, 'inset(0 0 0 25%)');
  assert.equal(modal.curtainHandle.getAttribute('aria-valuenow'), '25');

  modal.viewport.dispatchEvent({type: 'pointermove', pointerId: 1, clientX: 620, bubbles: true});
  assert.equal(modal.wipePercent, 77.5);
  assert.equal(modal.paneB.style.clipPath, 'inset(0 0 0 77.5%)');
  modal.viewport.dispatchEvent({type: 'pointerup', pointerId: 1, clientX: 620, bubbles: true});

  // Keyboard arrow step on wipe handle
  dispatchKey(modal.curtainHandle, 'ArrowLeft', {shiftKey: true});
  assert.equal(modal.wipePercent, 67.5);

  // 3. Tab MUST NEVER be hijacked (WCAG 2.1.2 No Keyboard Trap); Rapid A/B Flip uses F (and respects shortcutMode & editable guard)
  const tabEv = dispatchKey(modal.dialog, 'Tab');
  assert.equal(tabEv.defaultPrevented, false, 'Tab must never be hijacked for A/B flip');
  assert.equal(modal.mode, 'wipe', 'Tab leaves current compare mode intact');

  const flip1 = dispatchKey(modal.dialog, 'f', {code: 'KeyF'});
  assert.equal(flip1.defaultPrevented, true);
  assert.equal(modal.mode, 'flip', 'F enters Rapid A/B Flip mode');
  assert.equal(modal.flipSide, 'b');
  assert.equal(modal.paneA.hidden, true);
  assert.equal(modal.paneB.hidden, false);

  dispatchKey(modal.dialog, 'f', {code: 'KeyF'});
  assert.equal(modal.flipSide, 'a');
  assert.equal(modal.paneA.hidden, false);
  assert.equal(modal.paneB.hidden, true);

  // Respects editable target guard
  const noteInput = document.createElement('input');
  noteInput.type = 'text';
  const editableFlip = dispatchKey(noteInput, 'f', {code: 'KeyF'});
  assert.equal(editableFlip.defaultPrevented, false, 'F inside editable input must not flip');
  assert.equal(modal.flipSide, 'a');

  // Flip toggle button also toggles A <-> B
  modal.flipToggleBtn.click();
  assert.equal(modal.flipSide, 'b');

  // Clicking per-take Compare opens the SAME unified modal pre-selected to Active vs Clicked take
  modal.close();
  const secondTake = panel.boxSection.drawnPart.takes[0];
  const unifiedFromRow = panel.compare(panel.boxSection, secondTake);
  assert.ok(unifiedFromRow, 'TakesPanel.compare opens unified TakeCompareModal');
  assert.equal(unifiedFromRow.takeB?.take?.folder, secondTake.folder);
  unifiedFromRow.close();
});

test('Continuity Lead-In Audition pre-rolls last 1.0s of Clip N-1 seamlessly into both Take A and Take B across the cut', async () => {
  closeActiveTakeCompare();

  // Clip 1 has no preceding clip -> lead-in disabled
  const clip1 = makeHarness({selected: 0});
  clip1.panel.render();
  await settle();
  const modal1 = openTakeCompare(clip1.panel.boxSection);
  assert.equal(modal1.leadIn.available, false);
  assert.equal(modal1.leadInBtn.disabled, true);
  modal1.close();

  // Clip 2 with trimmed Clip 1 (96 rendered frames, trim_in=12, trim_out=84 -> outgoing frame 84 = 3.5s, last 1.0s = [2.5s, 3.5s])
  const clip2 = makeHarness({
    selected: 1,
    boxes: [
      {id: 'b1', frames: 96, exact: true, trim_in: 12, trim_out: 84, prompt: 'Clip 1 trimmed.'},
      {id: 'b2', frames: 96, exact: true, cut: true, prompt: 'Clip 2.'},
    ],
  });
  clip2.panel.render();
  await settle();

  const leadInfo = resolvePrecedingLeadIn(clip2.editor, clip2.panel.boxSection);
  assert.equal(leadInfo.available, true);
  assert.equal(leadInfo.clipNumber, 1);
  assert.equal(Math.abs(leadInfo.startSec - 2.5) < 1e-4, true);
  assert.equal(Math.abs(leadInfo.endSec - 3.5) < 1e-4, true);
  assert.equal(Math.abs(leadInfo.durationSec - 1.0) < 1e-4, true);

  const modal = openTakeCompare(clip2.panel.boxSection);
  assert.equal(modal.leadInBtn.disabled, false);
  assert.equal(modal.leadInActive(), false);
  assert.equal(modal.cutTickEl.hidden, true);

  // Toggle Pre-roll Clip 1 (1.0s) ON
  modal.leadInBtn.click();
  assert.equal(modal.leadInActive(), true);
  assert.equal(modal.inLeadInPhase, true);
  assert.equal(modal.cutTickEl.hidden, false, 'CUT marker appears on scrub bar');
  assert.equal(modal.leadWrapA.hidden, false, 'Pane A shows Clip 1 lead-in');
  assert.equal(modal.leadWrapB.hidden, false, 'Pane B shows Clip 1 lead-in simultaneously in 2-up mode');
  assert.equal(Math.abs(modal.leadVideoA.currentTime - 2.5) < 1e-4, true);
  assert.equal(Math.abs(modal.leadVideoB.currentTime - 2.5) < 1e-4, true);

  // Start playback: lead-in plays first, while Take A & Take B stay pre-parked at frame 0
  modal.play();
  assert.equal(modal.playing, true);
  assert.equal(modal.leadVideoA.paused, false);
  assert.equal(modal.leadVideoB.paused, false);
  assert.equal(modal.videoA.paused, true);
  assert.equal(modal.videoB.paused, true);

  // Advance leadVideoA to mid pre-roll (3.0s -> -0.50s before cut)
  modal.leadVideoA.currentTime = 3.0;
  modal.leadVideoA.fire('timeupdate');
  assert.equal(modal.inLeadInPhase, true);
  assert.equal(Math.abs(modal.cursorSec - 0.5) < 1e-4, true);
  assert.match(modal.timecodeEl.textContent, /^PRE −00:00\.12 · Clip 1$/);

  // Cross the cut at 3.5s -> seamlessly transitions into Take A and Take B simultaneously!
  modal.leadVideoA.currentTime = 3.5;
  modal.leadVideoA.fire('timeupdate');
  assert.equal(modal.inLeadInPhase, false);
  assert.equal(modal.leadWrapA.hidden, true);
  assert.equal(modal.leadWrapB.hidden, true);
  assert.equal(modal.videoA.paused, false);
  assert.equal(modal.videoB.paused, false);
  assert.equal(modal.videoA.currentTime, 0);
  assert.equal(modal.videoB.currentTime, 0);

  // Frame-step backward 1 frame (',') across the cut returns to outgoing frame of Clip 1!
  dispatchKey(modal.dialog, ',');
  assert.equal(modal.playing, false);
  assert.equal(modal.inLeadInPhase, true);
  assert.equal(Math.abs(modal.leadVideoA.currentTime - (3.5 - 1 / 24)) < 1e-3, true);

  // Frame-step forward 1 frame ('.') lands back on exact Frame 0 of Take A & Take B!
  dispatchKey(modal.dialog, '.');
  assert.equal(modal.inLeadInPhase, false);
  assert.equal(modal.currentTakeFrame(), 0);

  modal.close();
});

test('Mid-clip Patch takes resolve lead-in from same clip preceding patch.in_frame, while f0 Patch takes use Clip N-1', () => {
  const midPatch = makeHarness({
    target: 'patch',
    selected: 1,
    boxes: [
      {id: 'b1', frames: 96, exact: true, prompt: 'Clip 1.'},
      {
        id: 'b2', frames: 96, exact: true, cut: true, prompt: 'Clip 2.',
        patches: [{id: 'p_mid', kind: 'ai_chunk', in_frame: 48, out_frame: 82, prompt: 'Mid fix.'}],
      },
    ],
    patchList: {in_use: makeTake(0), takes: [makeTake(1)]},
  });
  midPatch.panel.patchTarget = {boxId: 'b2', patchId: 'p_mid'};
  const midLead = resolvePrecedingLeadIn(midPatch.editor, midPatch.panel.patchSection);
  assert.equal(midLead.available, true);
  assert.equal(midLead.sourceKind, 'same_clip_prefix');
  assert.equal(midLead.clipNumber, 2);
  assert.equal(Math.abs(midLead.startSec - 1.0) < 1e-4, true);
  assert.equal(Math.abs(midLead.endSec - 2.0) < 1e-4, true);

  const seamPatch = makeHarness({
    target: 'patch',
    selected: 1,
    boxes: [
      {id: 'b1', frames: 96, exact: true, prompt: 'Clip 1.'},
      {
        id: 'b2', frames: 96, exact: true, cut: true, prompt: 'Clip 2.',
        patches: [{id: 'p_seam', kind: 'ai_chunk', in_frame: 0, out_frame: 17, prompt: 'Opening seam fix.'}],
      },
    ],
    patchList: {in_use: makeTake(0), takes: [makeTake(1)]},
  });
  seamPatch.panel.patchTarget = {boxId: 'b2', patchId: 'p_seam'};
  const seamLead = resolvePrecedingLeadIn(seamPatch.editor, seamPatch.panel.patchSection);
  assert.equal(seamLead.available, true);
  assert.equal(seamLead.sourceKind, 'preceding_clip');
  assert.equal(seamLead.clipNumber, 1);
});

test('Frame-locked transport: Space play/pause, drift lock, Loop toggle, scrub bar, and Audio Solo A / Solo B / Mute', async () => {
  closeActiveTakeCompare();
  const {panel} = makeHarness();
  panel.render();
  await settle();
  const modal = openTakeCompare(panel.boxSection);
  modal.videoA.duration = 4.0;
  modal.videoB.duration = 4.0;

  // Audio defaults to Solo A
  assert.equal(modal.audioMode, 'a');
  assert.equal(modal.videoA.muted, false);
  assert.equal(modal.videoB.muted, true);

  // Switch to Solo B
  modal.audioButtons.get('b').click();
  assert.equal(modal.audioMode, 'b');
  assert.equal(modal.videoA.muted, true);
  assert.equal(modal.videoB.muted, false);

  // Switch to Mute
  modal.audioButtons.get('mute').click();
  assert.equal(modal.audioMode, 'mute');
  assert.equal(modal.videoA.muted, true);
  assert.equal(modal.videoB.muted, true);

  // Space starts synchronized playback
  dispatchKey(modal.dialog, ' ');
  assert.equal(modal.playing, true);
  assert.equal(modal.videoA.paused, false);
  assert.equal(modal.videoB.paused, false);

  // Drift lock: if videoB drifts > 42ms behind videoA, syncFromMedia snaps videoB back to videoA
  modal.videoA.currentTime = 2.0;
  modal.videoB.currentTime = 1.82;
  modal.videoA.fire('timeupdate');
  assert.equal(Math.abs(modal.videoB.currentTime - 2.0) < 1e-4, true, 'Drift > 1f snaps videoB back to videoA');
  assert.equal(modal.currentTakeFrame(), 48);

  // Loop ON: reaching end wraps to 0 and keeps playing
  modal.setLoop(true);
  modal.videoA.currentTime = 3.995;
  modal.videoB.currentTime = 3.995;
  modal.videoA.fire('timeupdate');
  assert.equal(modal.playing, true);
  assert.equal(modal.cursorSec, 0);

  // Loop OFF: reaching end pauses cleanly at end
  modal.setLoop(false);
  modal.videoA.currentTime = 3.995;
  modal.videoB.currentTime = 3.995;
  modal.videoA.fire('timeupdate');
  assert.equal(modal.playing, false);
  assert.equal(Math.abs(modal.cursorSec - 4.0) < 1e-3, true);

  // Scrub bar seeks both videos synchronously
  modal.scrubber.value = '1.25';
  modal.scrubber.fire('input');
  assert.equal(Math.abs(modal.videoA.currentTime - 1.25) < 1e-3, true);
  assert.equal(Math.abs(modal.videoB.currentTime - 1.25) < 1e-3, true);
  assert.equal(modal.currentTakeFrame(), 30);

  modal.close();
});

test('Inline star rating, 1-click Use Take B (with warning confirmation & handle release), and Send Range [In, Out] to Comp', async () => {
  closeActiveTakeCompare();
  let sourcesReleasedAtUseCall = false;
  const harness = makeHarness({
    boxList: {
      in_use: makeTake(0, {rating: 3}),
      takes: [makeTake(1, {rating: 4, tag: 'hero'}), makeTake(2, {usable: false, why: 'the box changed after this take'})],
      warnings: ['Box 3 remembers a frame of box 2 and will need a new render.'],
    },
    onTakesRequest: async (action) => {
      if (action === 'use') {
        const m = getActiveTakeCompare();
        sourcesReleasedAtUseCall = !m?.videoA.getAttribute('src') && !m?.videoB.getAttribute('src');
        return {ok: true};
      }
      return undefined;
    },
  });
  harness.panel.render();
  await settle();
  const modal = openTakeCompare(harness.panel.boxSection);

  // 1. Inline star rating on Take B (currently 4 -> click star 5 -> posts rating 5)
  modal.starBtnsB[4].click();
  await settle();
  const rateReq = harness.requests.find(([action]) => action === 'rate');
  assert.deepEqual(rateReq, ['rate', {created: '2026-12-20T12:01:00', rating: 5, tag: 'hero'}]);
  assert.equal(modal.starBtnsB[4].getAttribute('aria-pressed'), 'true');

  // 2. Mark [In, Out] range inside modal (I at f17, O at f51) and click Send Range [In, Out] to Comp
  modal.seek(17 / 24);
  dispatchKey(modal.dialog, 'i');
  modal.seek(51 / 24);
  dispatchKey(modal.dialog, 'o');
  assert.equal(modal.rangePillText.textContent, 'f17–f51');
  assert.match(modal.compBtn.textContent, /Send f17–f51 to Comp/);

  const patchId = modal.sendRangeToComp();
  assert.ok(patchId, 'sendRangeToComp creates a non-destructive take comp patch');
  const createdPatch = harness.editor.state.boxes[1].patches.find((p) => p.id === patchId);
  assert.ok(createdPatch);
  assert.equal(createdPatch.kind, 'take');
  assert.equal(createdPatch.in_frame, 17);
  assert.equal(createdPatch.out_frame, 51);
  assert.equal(createdPatch.source_take, '2026-12-20T12:01:00');
  assert.equal(harness.commits.length, 1);

  // 3. Unusable Take B disables Use Take B with exact reason
  modal.setTakeB('takes/t2');
  assert.equal(modal.useBBtn.disabled, true);
  assert.match(modal.useBBtn.title, /the box changed after this take/);

  // 4. Switch back to usable Take B (t1): Use Take B shows downstream warning confirmation first, then executes & releases video streams
  modal.setTakeB('takes/t1');
  assert.equal(modal.useBBtn.disabled, false);
  modal.useBBtn.click();
  await settle();
  assert.equal(modal.isOpen, true, 'Modal stays open showing downstream warning confirmation');
  assert.equal(modal.bannerEl.hidden, false);
  assert.match(modal.bannerTextEl.textContent, /Box 3 remembers a frame/);

  modal.confirmYesBtn.click();
  await settle();
  assert.equal(sourcesReleasedAtUseCall, true, 'Video file streams must be released before /takes/use moves files on Windows');
  const useReq = harness.requests.find(([action]) => action === 'use');
  assert.ok(useReq, 'Use request posted to backend');
  assert.equal(useReq[1].take, 'takes/t1');
  assert.equal(harness.editor.state.boxes[1].seed, 1001);
  assert.equal(modal.isOpen, false, 'Modal closes cleanly after Use Take B succeeds');
});

test('Document capture keyboard isolation intercepts stray body keys while open and detaches cleanly on Escape close', async () => {
  closeActiveTakeCompare();
  const {panel} = makeHarness();
  panel.render();
  await settle();
  const modal = openTakeCompare(panel.boxSection);

  let studioSawBodyKey = false;
  const studioCapture = () => { studioSawBodyKey = true; };
  document.addEventListener('keydown', studioCapture, true);

  // Stray Space key dispatched with target = document.body is intercepted by TakeCompareModal before Studio
  document.dispatchCaptureKey({
    type: 'keydown',
    key: ' ',
    code: 'Space',
    target: document.body,
    preventDefault() {},
    stopPropagation() {},
  });
  assert.equal(studioSawBodyKey, false, 'Studio capture listener must not fire while TakeCompareModal is open');
  assert.equal(modal.playing, true, 'TakeCompareModal handled the stray Space key');

  // Escape closes modal, releases media sources, and unregisters document capture listener
  dispatchKey(modal.dialog, 'Escape');
  assert.equal(modal.isOpen, false);
  assert.equal(modal.videoA.getAttribute('src'), null);
  assert.equal(modal.videoB.getAttribute('src'), null);

  document.dispatchCaptureKey({
    type: 'keydown',
    key: ' ',
    code: 'Space',
    target: document.body,
    preventDefault() {},
    stopPropagation() {},
  });
  assert.equal(studioSawBodyKey, true, 'After modal closes, Studio receives keys normally again');
  document.removeEventListener('keydown', studioCapture, true);
});

test('Edge cases: cleared active take with >=2 saved takes, stacked Clip N-1 lead-in, trimmed Clip N entry, audio handoff, inherited range + Alt+X, and 1-click Bridge Use Take B', async () => {
  closeActiveTakeCompare();

  // 1. Cleared active take (in_use: null) with 2 saved takes is still comparable
  const cleared = makeHarness({
    boxList: {in_use: null, takes: [makeTake(1), makeTake(2)], warnings: []},
  });
  cleared.panel.render();
  await settle();
  assert.equal(cleared.panel.boxSection.compareButton.hidden, false);
  const clearedModal = openTakeCompare(cleared.panel.boxSection);
  assert.equal(clearedModal.takeA.take.folder, 'takes/t1');
  assert.equal(clearedModal.takeB.take.folder, 'takes/t2');
  clearedModal.close();

  // 2. Stacked Clip N-1 (already pre-trimmed to 72f = 3.0s) + trimmed Clip N (trim_in = 24 = 1.0s) + Audio Solo B handoff
  const stacked = makeHarness({
    selected: 1,
    boxes: [
      {id: 'b1', frames: 96, exact: true, trim_in: 12, trim_out: 84, prompt: 'Clip 1 with comp stack.'},
      {id: 'b2', frames: 96, exact: true, cut: true, trim_in: 24, prompt: 'Clip 2 trimmed head.'},
    ],
    statusBoxes: [
      {
        id: 'b1',
        status: 'done',
        stack: {file: mediaFile('b1_stack.mp4'), frames: 72, fps: 24},
        video: {file: mediaFile('b1_raw.mp4'), frames: 96, fps: 24},
      },
      {id: 'b2', status: 'done', video: {file: mediaFile('b2_active.mp4'), frames: 96, fps: 24}},
    ],
    activeRange: {inFrame: 30, outFrame: 66},
  });
  stacked.panel.render();
  await settle();

  const stackLead = resolvePrecedingLeadIn(stacked.editor, stacked.panel.boxSection);
  assert.equal(stackLead.available, true);
  assert.match(stackLead.url, /b1_stack\.mp4/);
  assert.equal(Math.abs(stackLead.startSec - 2.0) < 1e-4, true, 'Stacked video uses pre-trimmed [2.0s, 3.0s] tail');
  assert.equal(Math.abs(stackLead.endSec - 3.0) < 1e-4, true);
  assert.equal(stackLead.takeEntryFrame, 24, 'Clip 2 trim_in=24 sets takeEntryFrame=24 across seam');

  const sModal = openTakeCompare(stacked.panel.boxSection, {leadIn: true, audioMode: 'b'});
  // Inherited timeline [In, Out] range [30, 66] is preloaded
  assert.equal(sModal.inFrame, 30);
  assert.equal(sModal.outFrame, 66);
  assert.equal(sModal.rangePillText.textContent, 'f30–f66');

  // During pre-roll with Solo B: only leadVideoA is unmuted (no double-chorus), Take A & B muted
  assert.equal(sModal.inLeadInPhase, true);
  assert.equal(sModal.leadVideoA.muted, false);
  assert.equal(sModal.leadVideoB.muted, true);
  assert.equal(sModal.videoA.muted, true);
  assert.equal(sModal.videoB.muted, true);

  // Cross seam into Take phase: audio hands off cleanly to Solo B, and both takes enter at trim_in = 1.0s (f24)!
  sModal.play();
  sModal.leadVideoA.currentTime = 3.0;
  sModal.leadVideoA.fire('timeupdate');
  assert.equal(sModal.inLeadInPhase, false);
  assert.equal(sModal.leadVideoA.muted, true);
  assert.equal(sModal.videoA.muted, true);
  assert.equal(sModal.videoB.muted, false, 'Audio hands off seamlessly to Take B at cut');
  assert.equal(Math.abs(sModal.videoA.currentTime - 1.0) < 1e-4, true, 'Take A starts at trim_in = 1.0s');
  assert.equal(Math.abs(sModal.videoB.currentTime - 1.0) < 1e-4, true, 'Take B starts at trim_in = 1.0s');
  assert.equal(sModal.currentTakeFrame(), 24);

  // Alt+X clears inherited range back to full visible clip [24, 96]
  dispatchKey(sModal.dialog, 'x', {altKey: true, code: 'KeyX'});
  assert.equal(sModal.rangePillEl.hidden, true);
  assert.deepEqual(sModal.effectiveCompRange(), {inFrame: 24, outFrame: 96, isSubRange: false});
  sModal.close();

  // 3. 1-click Bridge Use Take B (no warnings -> switches bridge take & closes immediately in 1 click)
  const brHarness = makeHarness({
    bridges: [{before: 'b2', mode: 'flf2va', frames: 37, seed: 11, prompt: 'Bridge.'}],
    statusBridges: [{box: 'b2', status: 'done', video: {file: mediaFile('br_active.mp4'), frames: 37, fps: 24}}],
    bridgeList: {
      in_use: makeTake(0, {seed: 11, generation: {frames: 37, fps: 24}}),
      takes: [makeTake(1, {seed: 777, generation: {frames: 37, fps: 24}})],
    },
  });
  brHarness.panel.render();
  await settle();
  const brModal = openTakeCompare(brHarness.panel.bridgeSection);
  assert.equal(brModal.kind, 'bridge');
  brModal.useBBtn.click();
  await settle();
  assert.equal(brModal.isOpen, false, 'Bridge Use Take B switches immediately in 1 click');
  const brUseReq = brHarness.requests.find(([action]) => action === 'use');
  assert.equal(brUseReq[1].bridge, true);
  assert.equal(brUseReq[1].take, 'takes/t1');
  assert.equal(brHarness.editor.state.bridges[0].seed, 777);
});

test('real browser HTMLMediaElement getter-only paused/ended/duration properties never throw', async () => {
  const origCreateElement = document.createElement.bind(document);
  const NativeLikeMediaProto = Object.create(FakeElementProto, {
    paused: {
      get() { return this._nativePaused ?? true; },
      enumerable: true,
      configurable: true,
    },
    ended: {
      get() { return this._nativeEnded ?? false; },
      enumerable: true,
      configurable: true,
    },
    duration: {
      get() { return this._nativeDuration ?? 4.0; },
      enumerable: true,
      configurable: true,
    },
  });
  NativeLikeMediaProto.play = function () {
    this._nativePaused = false;
    this._nativeEnded = false;
    return Promise.resolve();
  };
  NativeLikeMediaProto.pause = function () {
    this._nativePaused = true;
  };
  NativeLikeMediaProto.load = function () {
    this._nativePaused = true;
  };

  document.createElement = (tag) => {
    const el = origCreateElement(tag);
    if (String(tag).toLowerCase() === 'video') {
      Object.setPrototypeOf(el, NativeLikeMediaProto);
    }
    return el;
  };

  try {
    const h = makeHarness();
    h.panel.render();
    await settle();

    const modal = openTakeCompare(h.panel.boxSection, {leadIn: true});
    assert.equal(modal.isOpen, true, 'Modal opens cleanly with getter-only HTMLMediaElement properties');
    modal.play();
    assert.equal(modal.playing, true);
    modal.pause();
    assert.equal(modal.playing, false);
    modal.swapAB();
    modal.setMode('wipe');
    modal.setMode('flip');
    modal.toggleLeadIn();
    modal.close();
    assert.equal(modal.isOpen, false);
  } finally {
    document.createElement = origCreateElement;
  }
});


