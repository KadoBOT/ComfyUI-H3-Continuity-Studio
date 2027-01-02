import assert from 'node:assert/strict';
import test from 'node:test';
import { installDom, findAll } from './fake_dom.mjs';

function setupDom() {
  installDom();
  globalThis.matchMedia ??= () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  globalThis.localStorage ??= { getItem: () => null, setItem() {}, removeItem() {} };
  globalThis.window ??= globalThis;
  globalThis.CustomEvent ??= class CustomEvent extends Event {
    constructor(type, init = {}) {
      super(type, init);
      this.detail = init.detail ?? null;
    }
  };
  document.body = document.createElement('body');
  document.head = document.createElement('head');
  document.getElementById ??= (id) => findAll(document.head, (n) => n.id === id)[0] ?? null;
  document.createTextNode ??= (text) => ({ nodeType: 3, textContent: String(text), remove() {} });
}

test('ColorInspector renders controls, updates model, supports copy/paste/bypass/reset, and dispatches preview events', async () => {
  setupDom();
  const model = await import('../../web/h3c_timeline_model.mjs');
  const { ColorInspector } = await import('../../web/h3c_color_inspector.mjs');

  const state = model.parseState(JSON.stringify({
    prompt: 'Shared',
    boxes: [
      { id: 'clip-1', frames: 39, prompt: 'Shot one' },
      { id: 'clip-2', frames: 34, prompt: 'Shot two' },
    ],
  }));

  const previewEvents = [];
  let commits = 0;
  const root = document.createElement('div');
  document.body.append(root);
  root.addEventListener('h3c-color-grade-preview', (ev) => previewEvents.push(ev.detail));

  const editor = {
    state,
    selected: 0,
    root,
    instanceId: 'test',
    commit() { commits += 1; },
    host: { undoStep() {} },
  };

  const fetchImpl = async () => ({
    ok: true,
    async json() {
      return { luts: [{ name: 'kodak.cube', title: 'Kodak 2383', kind: '3D', size: 33 }] };
    },
  });

  const inspector = new ColorInspector(editor, { fetchImpl, instanceId: 'test' });
  root.append(inspector.root);
  inspector.render({ locked: false });
  await inspector.loadLuts();

  // Slider input updates live preview without committing; change commits.
  const expInput = inspector._primaryInputs.exposure;
  assert.ok(expInput);
  expInput.value = '1.25';
  expInput.dispatchEvent({ type: 'input', bubbles: true });
  assert.equal(commits, 0);
  assert.equal(previewEvents.length, 1);
  assert.equal(previewEvents[0].clipId, 'clip-1');
  assert.equal(previewEvents[0].grade.exposure, 1.25);

  expInput.dispatchEvent({ type: 'change', bubbles: true });
  assert.equal(commits, 1);
  assert.equal(model.clipColorGrade(state, 0).exposure, 1.25);

  // Select LUT
  inspector.clipLutSelect.value = 'kodak.cube';
  inspector.clipLutSelect.dispatchEvent({ type: 'change', bubbles: true });
  assert.equal(model.clipColorGrade(state, 0).lut_name, 'kodak.cube');

  // Copy grade and paste onto clip 2
  inspector.copyButton.click();
  editor.selected = 1;
  inspector.render({ locked: false });
  assert.equal(inspector.pasteButton.disabled, false);
  inspector.pasteButton.click();
  assert.equal(model.clipColorGrade(state, 1).exposure, 1.25);
  assert.equal(model.clipColorGrade(state, 1).lut_name, 'kodak.cube');

  // Toggle bypass
  inspector.bypassButton.click();
  assert.equal(inspector.bypassButton.getAttribute('aria-pressed'), 'true');
  assert.equal(model.clipColorGrade(state, 1).enabled, false);

  // Reset grade
  inspector.resetButton.click();
  assert.equal(model.clipColorGrade(state, 1).exposure, 0);
  assert.equal(model.clipColorGrade(state, 1).lut_name, null);
  assert.equal(model.clipColorGrade(state, 1).enabled, true);
});

test('SequencePlayer applies CSS filter fallback when WebGL2 is unavailable', async () => {
  setupDom();
  const { SequencePlayer } = await import('../../web/h3c_sequence_player.mjs');

  const playlist = {
    fps: 24,
    totalDuration: 2,
    totalFrames: 48,
    segments: [{
      kind: 'box',
      boxId: 'clip-1',
      url: '/view?filename=clip1.mp4',
      startFrame: 0,
      endFrame: 48,
      duration: 2,
      sourceOffset: 0,
      sourceDuration: 2,
      colorGrade: { exposure: 1.0, saturation: 1.4, enabled: true },
    }],
    look_lut: null,
  };

  const player = new SequencePlayer(playlist, { width: 320, height: 180 });
  document.body.append(player.root);
  player.renderColorGradeFrame();
  const activeSlot = player._activeSlot();
  assert.match(activeSlot.style.filter, /brightness\(/);

  // Bypass removes filter immediately
  player.setGradeBypass(true);
  assert.equal(activeSlot.style.filter, '');

  // Updating segment grade dynamically updates CSS filter
  player.setGradeBypass(false);
  player.setSegmentGrade('clip-1', { exposure: 0, contrast: 1, saturation: 1, enabled: true });
  assert.equal(activeSlot.style.filter, '');

  // Authoritative updatePlaylist() clears stale live overrides (Undo/Redo/Project-switch/MCP)
  player.setSegmentGrade('clip-1', { exposure: 2.0, enabled: true });
  assert.match(activeSlot.style.filter, /brightness\(/);
  player.updatePlaylist({
    ...playlist,
    segments: [{ ...playlist.segments[0], colorGrade: null }],
  });
  assert.equal(activeSlot.style.filter, '');

  // Graded canvas is fed into _getScopeSources() when visible
  player._gradeCanvas.hidden = false;
  player._gradeCanvas.width = 320;
  player._gradeCanvas.height = 180;
  const scopeSources = player._getScopeSources();
  assert.equal(scopeSources.length, 1);
  assert.equal(scopeSources[0].video, player._gradeCanvas);

  player.destroy();
});

test('ColorInspector slider drag captures pre-drag undo snapshot once and allows clean undo', async () => {
  setupDom();
  const model = await import('../../web/h3c_timeline_model.mjs');
  const { ColorInspector } = await import('../../web/h3c_color_inspector.mjs');

  const state = model.parseState(JSON.stringify({
    prompt: 'Shared',
    boxes: [{ id: 'clip-1', frames: 39, prompt: 'Shot one' }],
  }));

  const snapshots = [];
  const root = document.createElement('div');
  document.body.append(root);
  const editor = {
    state,
    selected: 0,
    root,
    instanceId: 'undo-test',
    commit() {},
    host: {
      undoStep() {
        snapshots.push(model.clipColorGrade(state, 0).exposure);
      },
    },
  };

  const inspector = new ColorInspector(editor, { instanceId: 'undo-test' });
  root.append(inspector.root);
  inspector.render({ locked: false });

  const expInput = inspector._primaryInputs.exposure;
  // Simulate drag: multiple input ticks followed by release change
  expInput.value = '0.4';
  expInput.dispatchEvent({ type: 'input', bubbles: true });
  expInput.value = '0.9';
  expInput.dispatchEvent({ type: 'input', bubbles: true });
  expInput.value = '1.2';
  expInput.dispatchEvent({ type: 'change', bubbles: true });

  // Exactly 2 undo snapshots: pre-drag (0) and post-drag (1.2), zero per-tick spam
  assert.deepEqual(snapshots, [0, 1.2]);
});

test('ColorInspector dragging a slider back to neutral does not throw and updates live preview without stale fallback', async () => {
  setupDom();
  const model = await import('../../web/h3c_timeline_model.mjs');
  const { ColorInspector } = await import('../../web/h3c_color_inspector.mjs');
  const { SequencePlayer } = await import('../../web/h3c_sequence_player.mjs');

  const state = model.parseState(JSON.stringify({
    prompt: 'Shared',
    boxes: [
      { id: 'clip-1', frames: 39, prompt: 'Shot one', color_grade: { exposure: 1.25 } },
    ],
  }));

  const playlist = {
    fps: 24,
    totalDuration: 2,
    totalFrames: 48,
    segments: [{
      kind: 'box',
      boxId: 'clip-1',
      url: '/view?filename=clip1.mp4',
      startFrame: 0,
      endFrame: 48,
      duration: 2,
      sourceOffset: 0,
      sourceDuration: 2,
      colorGrade: { exposure: 1.25, enabled: true },
    }],
    look_lut: null,
  };

  const player = new SequencePlayer(playlist, { width: 320, height: 180 });
  document.body.append(player.root);
  player.renderColorGradeFrame();
  const activeSlot = player._activeSlot();
  assert.match(activeSlot.style.filter, /brightness\(/);

  const previewEvents = [];
  let commits = 0;
  const root = document.createElement('div');
  document.body.append(root);
  root.addEventListener('h3c-color-grade-preview', (ev) => previewEvents.push(ev.detail));

  const editor = {
    state,
    selected: 0,
    root,
    instanceId: 'neutral-drag-test',
    commit() { commits += 1; },
    host: {
      undoStep() {},
      onColorGradePreview({ clipId, grade }) {
        player.setSegmentGrade(clipId, grade);
      },
    },
  };

  const inspector = new ColorInspector(editor, { instanceId: 'neutral-drag-test' });
  root.append(inspector.root);
  inspector.render({ locked: false });
  assert.equal(inspector.resetButton.disabled, false);

  // Drag exposure slider back to neutral (0) during live input (commit: false):
  // model.setClipColorGrade() deletes box.color_grade and returns null.
  const expInput = inspector._primaryInputs.exposure;
  expInput.value = '0';
  assert.doesNotThrow(() => {
    expInput.dispatchEvent({ type: 'input', bubbles: true });
  });
  assert.equal(commits, 0);
  assert.equal(inspector.resetButton.disabled, true);
  assert.equal(inspector.bypassButton.getAttribute('aria-pressed'), 'false');
  assert.equal(previewEvents.length, 1);
  assert.ok(previewEvents[0].grade !== null);
  assert.equal(previewEvents[0].grade.exposure, 0);
  // Live preview must show neutral (empty CSS filter), NOT fall back to stale pre-drag seg.colorGrade.
  assert.equal(activeSlot.style.filter, '');
  assert.equal(player._gradeOverrides.has('clip-1'), true);

  // Releasing slider commits and clears the live override entry (passes null).
  expInput.dispatchEvent({ type: 'change', bubbles: true });
  assert.equal(commits, 1);
  assert.equal(previewEvents.length, 2);
  assert.equal(previewEvents[1].grade, null);
  assert.equal(player._gradeOverrides.has('clip-1'), false);

  player.destroy();
});
