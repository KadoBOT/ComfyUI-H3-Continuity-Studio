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

test('ColorInspector keeps Look Intensity enabled at 0%, supports Look Bypass without overwriting enabled, and resets both LUT sliders on dblclick', async () => {
  setupDom();
  const model = await import('../../web/h3c_timeline_model.mjs');
  const { ColorInspector } = await import('../../web/h3c_color_inspector.mjs');

  const state = model.parseState(JSON.stringify({
    prompt: 'Shared',
    boxes: [{ id: 'clip-1', frames: 39, prompt: 'Shot one' }],
  }));

  const undoSnapshots = [];
  const lookPreviewEvents = [];
  let commits = 0;
  const root = document.createElement('div');
  document.body.append(root);
  root.addEventListener('h3c-look-lut-preview', (ev) => lookPreviewEvents.push(ev.detail.lookLut));

  const editor = {
    state,
    selected: 0,
    root,
    instanceId: 'look-controls-test',
    commit() { commits += 1; },
    host: {
      undoStep() {
        undoSnapshots.push({
          clipLutInt: model.clipColorGrade(state, 0).lut_intensity,
          look: state.look_lut ? { ...state.look_lut } : null,
        });
      },
    },
  };

  const inspector = new ColorInspector(editor, { instanceId: 'look-controls-test' });
  root.append(inspector.root);
  inspector.setAvailableLuts([
    { name: 'harbor.cube', title: 'Harbor Nocturne', kind: '3D', size: 33 },
    { name: 'teal.cube', title: 'Teal Amber', kind: '3D', size: 33 },
  ]);
  inspector.render({ locked: false });

  // Initially no Look LUT selected -> intensity and bypass disabled
  assert.equal(inspector.lookLutIntensityInput.disabled, true);
  assert.equal(inspector.lookBypassButton.disabled, true);
  assert.equal(inspector.lookBypassButton.getAttribute('aria-pressed'), 'false');
  assert.equal(inspector.lookBypassBanner.hidden, true);

  // Select a Sequence Look LUT
  inspector.lookLutSelect.value = 'harbor.cube';
  inspector.lookLutSelect.dispatchEvent({ type: 'change', bubbles: true });
  assert.equal(state.look_lut.lut_name, 'harbor.cube');
  assert.equal(state.look_lut.enabled, true);
  assert.equal(inspector.lookLutIntensityInput.disabled, false);
  assert.equal(inspector.lookBypassButton.disabled, false);

  // Drag Look Intensity to 0% -> slider MUST remain enabled and draggable back up
  inspector.lookLutIntensityInput.value = '0';
  inspector.lookLutIntensityInput.dispatchEvent({ type: 'input', bubbles: true });
  inspector.lookLutIntensityInput.dispatchEvent({ type: 'change', bubbles: true });
  assert.equal(state.look_lut.lut_intensity, 0);
  assert.equal(inspector.lookLutIntensityOutput.textContent, '0%');
  assert.equal(inspector.lookLutIntensityInput.disabled, false);

  // Drag back above 0%
  inspector.lookLutIntensityInput.value = '0.45';
  inspector.lookLutIntensityInput.dispatchEvent({ type: 'input', bubbles: true });
  inspector.lookLutIntensityInput.dispatchEvent({ type: 'change', bubbles: true });
  assert.equal(state.look_lut.lut_intensity, 0.45);
  assert.equal(inspector.lookLutIntensityOutput.textContent, '45%');

  // Toggle Sequence Look LUT Bypass -> sets enabled=false, aria-pressed=true, shows banner, keeps slider enabled
  inspector.lookBypassButton.click();
  assert.equal(state.look_lut.enabled, false);
  assert.equal(inspector.lookBypassButton.getAttribute('aria-pressed'), 'true');
  assert.equal(inspector.lookBypassBanner.hidden, false);
  assert.equal(inspector.lookLutIntensityInput.disabled, false);
  assert.equal(lookPreviewEvents.at(-1).enabled, false);

  // Adjusting Look Intensity or switching Look LUT while bypassed preserves enabled: false
  inspector.lookLutIntensityInput.value = '0.7';
  inspector.lookLutIntensityInput.dispatchEvent({ type: 'input', bubbles: true });
  inspector.lookLutIntensityInput.dispatchEvent({ type: 'change', bubbles: true });
  assert.equal(state.look_lut.enabled, false);
  assert.equal(state.look_lut.lut_intensity, 0.7);

  inspector.lookLutSelect.value = 'teal.cube';
  inspector.lookLutSelect.dispatchEvent({ type: 'change', bubbles: true });
  assert.equal(state.look_lut.lut_name, 'teal.cube');
  assert.equal(state.look_lut.enabled, false);

  // Double-click Look Intensity resets to 100% and records one undo step (pre + post), preserving bypassed state
  undoSnapshots.length = 0;
  const commitsBeforeLookDbl = commits;
  inspector.lookLutIntensityInput.dispatchEvent({ type: 'dblclick', bubbles: true });
  assert.equal(state.look_lut.lut_intensity, 1);
  assert.equal(state.look_lut.enabled, false);
  assert.equal(inspector.lookLutIntensityOutput.textContent, '100%');
  assert.equal(commits, commitsBeforeLookDbl + 1);
  assert.equal(undoSnapshots.length, 2);
  assert.equal(undoSnapshots[0].look.lut_intensity, 0.7);
  assert.equal(undoSnapshots[1].look.lut_intensity, 1);

  // Un-bypass Look LUT
  inspector.lookBypassButton.click();
  assert.equal(state.look_lut.enabled, true);
  assert.equal(inspector.lookBypassButton.getAttribute('aria-pressed'), 'false');
  assert.equal(inspector.lookBypassBanner.hidden, true);

  // Double-click Clip LUT Intensity resets to 100% and records one undo step
  inspector.clipLutSelect.value = 'teal.cube';
  inspector.clipLutSelect.dispatchEvent({ type: 'change', bubbles: true });
  inspector.clipLutIntensityInput.value = '0.35';
  inspector.clipLutIntensityInput.dispatchEvent({ type: 'change', bubbles: true });
  assert.equal(model.clipColorGrade(state, 0).lut_intensity, 0.35);

  undoSnapshots.length = 0;
  const commitsBeforeClipDbl = commits;
  inspector.clipLutIntensityInput.dispatchEvent({ type: 'dblclick', bubbles: true });
  assert.equal(model.clipColorGrade(state, 0).lut_intensity, 1);
  assert.equal(inspector.clipLutIntensityOutput.textContent, '100%');
  assert.equal(commits, commitsBeforeClipDbl + 1);
  assert.equal(undoSnapshots.length, 2);
  assert.equal(undoSnapshots[0].clipLutInt, 0.35);
  assert.equal(undoSnapshots[1].clipLutInt, 1);
});

test('ColorInspector Refresh shows disabled aria-busy state while loading and Upload .cube persists and handles errors inline', async () => {
  setupDom();
  const model = await import('../../web/h3c_timeline_model.mjs');
  const { ColorInspector } = await import('../../web/h3c_color_inspector.mjs');

  const state = model.parseState(JSON.stringify({
    prompt: 'Shared',
    boxes: [{ id: 'clip-1', frames: 39, prompt: 'Shot one' }],
  }));

  let refreshNotifications = 0;
  const root = document.createElement('div');
  document.body.append(root);
  const editor = {
    state,
    selected: 0,
    root,
    instanceId: 'upload-refresh-test',
    commit() {},
    host: {
      undoStep() {},
      onLutsRefreshed() { refreshNotifications += 1; },
    },
  };

  let resolveList;
  let lutsOnServer = [{ name: 'existing.cube', title: 'Existing', kind: '3D', size: 17 }];
  const requests = [];
  const fetchImpl = async (url, opts = {}) => {
    requests.push({ url, method: opts.method || 'GET', body: opts.body });
    if ((opts.method || 'GET') === 'POST') {
      const file = opts.body?.get?.('file');
      if (file?.name === 'bad.cube') {
        return {
          ok: false,
          status: 422,
          async json() {
            return { ok: false, error: { code: 'invalid_lut', message: 'LUT is missing required LUT_1D_SIZE or LUT_3D_SIZE header' } };
          },
        };
      }
      lutsOnServer = [
        ...lutsOnServer,
        { name: file.name, title: 'Custom Look', kind: '3D', size: 33 },
      ];
      return {
        ok: true,
        status: 201,
        async json() {
          return { api_version: 1, lut: { name: file.name, title: 'Custom Look', kind: '3D', size: 33 } };
        },
      };
    }
    if (resolveList) {
      await new Promise((r) => { resolveList = r; });
    }
    return {
      ok: true,
      status: 200,
      async json() {
        return { luts: lutsOnServer };
      },
    };
  };

  const inspector = new ColorInspector(editor, { fetchImpl, instanceId: 'upload-refresh-test' });
  root.append(inspector.root);
  inspector.render({ locked: false });

  // Test Refresh busy state with deferred fetch
  let releasePending;
  const deferredFetch = async () => new Promise((resolve) => {
    releasePending = () => resolve({
      ok: true,
      status: 200,
      async json() { return { luts: lutsOnServer }; },
    });
  });
  inspector.fetchImpl = deferredFetch;
  const loadPromise = inspector.loadLuts({ force: true });
  assert.equal(inspector.refreshLutsButton.disabled, true);
  assert.equal(inspector.refreshLutsButton.getAttribute('aria-busy'), 'true');
  releasePending();
  await loadPromise;
  assert.equal(inspector.refreshLutsButton.disabled, false);
  assert.equal(inspector.refreshLutsButton.getAttribute('aria-busy'), null);

  // Switch back to full mock fetch for upload tests
  inspector.fetchImpl = fetchImpl;

  // Reject non-.cube file client-side
  const badExt = new File(['hello'], 'not_a_lut.txt', { type: 'text/plain' });
  const extRes = await inspector.uploadLutFile(badExt);
  assert.equal(extRes, null);
  assert.equal(inspector.lutNoteEl.hidden, false);
  assert.match(inspector.lutNoteEl.textContent, /\.cube/i);
  assert.equal(requests.length, 0);

  // Reject oversized file client-side
  const hugeFile = { name: 'huge.cube', size: 17 * 1024 * 1024 };
  const hugeRes = await inspector.uploadLutFile(hugeFile);
  assert.equal(hugeRes, null);
  assert.equal(inspector.lutNoteEl.hidden, false);
  assert.match(inspector.lutNoteEl.textContent, /16 MiB/i);
  assert.equal(requests.length, 0);

  // Server-side 422 validation error shows inline message
  const malformed = new File(['not valid cube'], 'bad.cube', { type: 'text/plain' });
  const badRes = await inspector.uploadLutFile(malformed);
  assert.equal(badRes, null);
  assert.equal(inspector.lutNoteEl.hidden, false);
  assert.match(inspector.lutNoteEl.textContent, /LUT_1D_SIZE or LUT_3D_SIZE/);

  // Valid .cube upload posts to /h3c/api/v1/luts, refreshes both dropdowns, and notifies host
  const valid = new File(['LUT_3D_SIZE 2\n0 0 0\n'], 'custom_look.cube', { type: 'text/plain' });
  const okRes = await inspector.uploadLutFile(valid);
  assert.equal(okRes.name, 'custom_look.cube');
  assert.equal(inspector.lutNoteEl.hidden, true);
  assert.equal(refreshNotifications, 1);

  const clipOpts = inspector.clipLutSelect.children.map((opt) => opt.value);
  const lookOpts = inspector.lookLutSelect.children.map((opt) => opt.value);
  assert.ok(clipOpts.includes('custom_look.cube'));
  assert.ok(lookOpts.includes('custom_look.cube'));
});

