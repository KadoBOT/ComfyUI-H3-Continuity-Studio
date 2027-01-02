import assert from 'node:assert/strict';
import test from 'node:test';
import { installDom, findAll } from './fake_dom.mjs';

function setupDom() {
  installDom();
  globalThis.matchMedia ??= () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  globalThis.localStorage ??= { getItem: () => null, setItem() {}, removeItem() {} };
  globalThis.MutationObserver ??= class { observe() {} disconnect() {} takeRecords() { return []; } };
  globalThis.innerWidth ??= 1280;
  globalThis.innerHeight ??= 800;
  globalThis.window ??= globalThis;
  globalThis.window.addEventListener ??= () => {};
  globalThis.window.removeEventListener ??= () => {};
  globalThis.CustomEvent ??= class CustomEvent extends Event {
    constructor(type, init = {}) {
      super(type, init);
      this.detail = init.detail ?? null;
    }
  };
  const origCreateElement = document.createElement.bind(document);
  document.createElement = (tag) => {
    const node = origCreateElement(tag);
    if (node?.style && typeof node.style.removeProperty !== 'function') {
      node.style.removeProperty = (prop) => { delete node.style[prop]; };
    }
    if (node?.style && typeof node.style.setProperty !== 'function') {
      node.style.setProperty = (prop, val) => { node.style[prop] = val; };
    }
    return node;
  };
  document.body = document.createElement('body');
  document.head = document.createElement('head');
  document.getElementById ??= (id) => findAll(document.head, (n) => n.id === id)[0] ?? null;
  document.createTextNode ??= (text) => ({ nodeType: 3, textContent: String(text), remove() {} });
  document.addEventListener ??= () => {};
  document.removeEventListener ??= () => {};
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

function makeMockWebGL2Context({ isLost = () => false, onDraw = null } = {}) {
  return {
    VERTEX_SHADER: 1,
    FRAGMENT_SHADER: 2,
    COMPILE_STATUS: 3,
    LINK_STATUS: 4,
    TEXTURE_2D: 5,
    TEXTURE_3D: 6,
    TEXTURE0: 100,
    TEXTURE1: 101,
    TEXTURE2: 102,
    TEXTURE_WRAP_S: 7,
    TEXTURE_WRAP_T: 8,
    TEXTURE_WRAP_R: 9,
    TEXTURE_MIN_FILTER: 10,
    TEXTURE_MAG_FILTER: 11,
    CLAMP_TO_EDGE: 12,
    LINEAR: 13,
    RGBA8: 14,
    RGBA: 15,
    UNSIGNED_BYTE: 16,
    TRIANGLE_STRIP: 17,
    isContextLost: isLost,
    createShader: () => ({}),
    shaderSource: () => {},
    compileShader: () => {},
    getShaderParameter: () => true,
    deleteShader: () => {},
    createProgram: () => ({}),
    attachShader: () => {},
    linkProgram: () => {},
    getProgramParameter: () => true,
    deleteProgram: () => {},
    getUniformLocation: () => ({}),
    createTexture: () => ({}),
    bindTexture: () => {},
    texParameteri: () => {},
    texImage2D: () => {},
    texImage3D: () => {},
    activeTexture: () => {},
    useProgram: () => {},
    viewport: () => {},
    uniform1i: () => {},
    uniform1f: () => {},
    uniform3fv: () => {},
    drawArrays: () => { onDraw?.(); },
    deleteTexture: () => {},
  };
}

test('SequencePlayer refreshes paused open scopes via sampleNow() on slider edit, LUT change, bypass, and reset — and stays idle when closed', async () => {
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
      colorGrade: { exposure: 0.5, enabled: true },
    }],
    lookLut: null,
  };

  const player = new SequencePlayer(playlist, { width: 320, height: 180 });
  document.body.append(player.root);

  let sampleCount = 0;
  let drawerOpen = false;
  player._scopesDrawer = {
    get open() { return drawerOpen; },
    sampleNow() {
      if (!drawerOpen) return Promise.resolve(false);
      sampleCount += 1;
      return Promise.resolve(true);
    },
    notifyPlaybackState() {},
    clear() {},
    destroy() {},
  };

  // Closed drawer: edits, bypass, and reset must not trigger any scope sampling.
  player.setSegmentGrade('clip-1', { exposure: 1.0, enabled: true });
  player.setLookLut({ lut_name: 'look.cube', lut_intensity: 0.5, enabled: true });
  player.setGradeBypass(true);
  player.setGradeBypass(false);
  player.setSegmentGrade('clip-1', null);
  assert.equal(sampleCount, 0);

  // Open drawer while paused: every edit, LUT change, bypass toggle, and neutral reset triggers sampleNow().
  drawerOpen = true;
  player.setSegmentGrade('clip-1', { exposure: 1.2, enabled: true });
  assert.equal(sampleCount, 1);

  player.setLookLut({ lut_name: 'show.cube', lut_intensity: 0.75, enabled: true });
  assert.equal(sampleCount, 2);

  // Bypass early-return path must refresh scopes.
  player.setGradeBypass(true);
  assert.equal(sampleCount, 3);

  player.setGradeBypass(false);
  assert.equal(sampleCount, 4);

  // Neutral reset early-return path must refresh scopes.
  player.setLookLut(null);
  assert.equal(sampleCount, 5);
  player.setSegmentGrade('clip-1', { exposure: 0, contrast: 1, saturation: 1, enabled: true });
  assert.equal(sampleCount, 6);

  player.destroy();
});

test('ComparePlayer mounts per-pane WebGL2 canvases, grades Pane A/B and lead-in, and feeds graded canvases to scopes', async () => {
  setupDom();
  const { ComparePlayer } = await import('../../web/h3c_compare_player.mjs');
  const { WebGL2ColorGradeRenderer } = await import('../../web/h3c_color_grade.mjs');

  let drawsA = 0;
  let drawsB = 0;
  let lostA = false;
  const fakeGlA = makeMockWebGL2Context({ isLost: () => lostA, onDraw: () => { drawsA += 1; } });
  const fakeGlB = makeMockWebGL2Context({ onDraw: () => { drawsB += 1; } });

  const player = new ComparePlayer({
    srcA: '/view?filename=take_a.mp4',
    srcB: '/view?filename=take_b.mp4',
    layout: 'side-by-side',
    dataset: { box: 'clip-1' },
    colorGrade: { exposure: 0.8, contrast: 1.15, enabled: true },
    lookLut: { lut_name: 'film.cube', lut_intensity: 0.6, enabled: true },
    fetchImpl: async () => ({
      ok: true,
      status: 200,
      async text() {
        return 'LUT_3D_SIZE 2\n0 0 0\n1 0 0\n0 1 0\n1 1 0\n0 0 1\n1 0 1\n0 1 1\n1 1 1\n';
      },
    }),
    leadIn: {
      available: true,
      boxId: 'clip-0',
      url: '/view?filename=lead.mp4',
      startSec: 0,
      endSec: 1,
      durationSec: 1,
      fps: 24,
      colorGrade: { saturation: 1.5, enabled: true },
      label: 'Pre-roll Clip 1 (1.0s)',
    },
    leadInEnabled: false,
  });
  document.body.append(player.root);

  // Canvases are mounted inside viewportA and viewportB.
  assert.ok(player.viewportA.children.includes(player.gradeCanvasA));
  assert.ok(player.viewportB.children.includes(player.gradeCanvasB));

  // Attach mock WebGL2 contexts to both pane canvases and re-mount renderers.
  player.gradeCanvasA.getContext = (kind) => (kind === 'webgl2' ? fakeGlA : null);
  player.gradeCanvasB.getContext = (kind) => (kind === 'webgl2' ? fakeGlB : null);
  player._gradeController.mountPane('a', player.gradeCanvasA);
  player._gradeController.mountPane('b', player.gradeCanvasB);
  assert.equal(player.webgl2GradingAvailable, true);

  for (const vid of [player.videoA, player.videoB, player.leadVideoA, player.leadVideoB]) {
    vid.videoWidth = 320;
    vid.videoHeight = 180;
    vid.readyState = 4;
  }

  // Render active take grade -> both panes draw via WebGL2 and scopes sample graded canvases.
  player.renderColorGradeFrame();
  assert.equal(drawsA, 1);
  assert.equal(drawsB, 1);
  assert.equal(player.gradeCanvasA.hidden, false);
  assert.equal(player.gradeCanvasB.hidden, false);

  const gradedSources = player._getScopeSources('both');
  assert.equal(gradedSources.length, 2);
  assert.equal(gradedSources[0].video, player.gradeCanvasA);
  assert.equal(gradedSources[1].video, player.gradeCanvasB);

  // Bypass immediately hides canvases and reverts scopes to raw video elements.
  player.setGradeBypass(true);
  assert.equal(player.gradeCanvasA.hidden, true);
  assert.equal(player.gradeCanvasB.hidden, true);
  const bypassedSources = player._getScopeSources('both');
  assert.equal(bypassedSources[0].video, player.videoA);
  assert.equal(bypassedSources[1].video, player.videoB);

  // Re-enable bypass=false, then activate lead-in -> grades lead-in clips and feeds graded canvas to scopes.
  player.setGradeBypass(false);
  player._leadInEnabled = true;
  player._inLeadInPhase = true;
  player.leadVideoA.setAttribute('src', '/view?filename=lead.mp4');
  player.leadVideoB.setAttribute('src', '/view?filename=lead.mp4');
  player.renderColorGradeFrame();
  const leadSources = player._getScopeSources('both');
  assert.equal(leadSources.length, 2);
  assert.equal(leadSources[0].id, 'lead-a');
  assert.equal(leadSources[0].video, player.gradeCanvasA);
  assert.equal(leadSources[1].id, 'lead-b');
  assert.equal(leadSources[1].video, player.gradeCanvasB);

  // Context loss on Pane A falls back cleanly and surfaces warning; restore clears it.
  lostA = true;
  player.gradeCanvasA.dispatchEvent({ type: 'webglcontextlost', preventDefault() {} });
  assert.equal(player.colorGradeStatus.fallbackActive, true);
  assert.match(player._gradeWarningBanner.textContent, /3D LUTs are inactive/i);

  lostA = false;
  player.gradeCanvasA.dispatchEvent({ type: 'webglcontextrestored' });
  assert.equal(player.colorGradeStatus.fallbackActive, false);
  assert.equal(player._gradeWarningBanner.hidden, true);

  // Neutral reset hides canvases and reverts scopes to raw videos.
  player._inLeadInPhase = false;
  player.setLookLut(null);
  player.setSegmentGrade('clip-1', { exposure: 0, contrast: 1, saturation: 1, enabled: true });
  assert.equal(player.gradeCanvasA.hidden, true);
  assert.equal(player.gradeCanvasB.hidden, true);
  const neutralSources = player._getScopeSources('both');
  assert.equal(neutralSources[0].video, player.videoA);
  assert.equal(neutralSources[1].video, player.videoB);

  assert.ok(WebGL2ColorGradeRenderer);
  player.destroy();
});

test('LUT load/parse errors and WebGL2 fallback notices surface in active player banner and ColorInspector', async () => {
  setupDom();
  const model = await import('../../web/h3c_timeline_model.mjs');
  const { ColorInspector } = await import('../../web/h3c_color_inspector.mjs');
  const { SequencePlayer } = await import('../../web/h3c_sequence_player.mjs');

  const state = model.parseState(JSON.stringify({
    prompt: 'Shared',
    boxes: [{ id: 'clip-1', frames: 39, prompt: 'Shot one' }],
  }));

  const root = document.createElement('div');
  document.body.append(root);
  const editor = { state, selected: 0, root, instanceId: 'warn-test', commit() {}, host: { undoStep() {} } };
  const inspector = new ColorInspector(editor, { instanceId: 'warn-test' });
  inspector.setAvailableLuts([{ name: 'missing.cube', title: 'Missing' }, { name: 'broken.cube', title: 'Broken' }]);
  inspector.render({ locked: false });

  const fetchImpl = async (url) => {
    if (url.includes('missing.cube')) return { ok: false, status: 404, async text() { return ''; } };
    if (url.includes('broken.cube')) return { ok: true, status: 200, async text() { return 'LUT_3D_SIZE 99\n0 0 0\n'; } };
    return { ok: false, status: 500, async text() { return ''; } };
  };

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
      colorGrade: { exposure: 0.75, lut_name: 'missing.cube', lut_intensity: 1, enabled: true },
    }],
    lookLut: null,
  };

  const player = new SequencePlayer(playlist, {
    width: 320,
    height: 180,
    fetchImpl,
    onColorGradeStatus: (status) => inspector.setRuntimeStatus(status),
  });
  document.body.append(player.root);

  // Trigger render: WebGL2 is unavailable in fake DOM -> fallback warning + HTTP 404 LUT fetch.
  player.renderColorGradeFrame();
  await new Promise((r) => setTimeout(r, 15));

  assert.equal(player.colorGradeStatus.fallbackActive, true);
  assert.equal(player.colorGradeStatus.lutErrors.length, 1);
  assert.equal(player.colorGradeStatus.lutErrors[0].lutName, 'missing.cube');
  assert.equal(player.colorGradeStatus.lutErrors[0].code, 'http');

  // Player banner shows both LUT error and WebGL2 fallback notice.
  assert.equal(player._gradeWarningBanner.hidden, false);
  assert.match(player._gradeWarningBanner.textContent, /missing\.cube/);
  assert.match(player._gradeWarningBanner.textContent, /404/);
  assert.match(player._gradeWarningBanner.textContent, /3D LUTs are inactive/i);

  // ColorInspector shows LUT load warning in lutNoteEl and WebGL2 fallback notice in runtimeStatusBanner.
  assert.equal(inspector.lutNoteEl.hidden, false);
  assert.match(inspector.lutNoteEl.textContent, /missing\.cube/);
  assert.match(inspector.lutNoteEl.textContent, /404/);
  assert.equal(inspector.runtimeStatusBanner.hidden, false);
  assert.match(inspector.runtimeStatusBanner.textContent, /3D LUTs are inactive/i);
  assert.match(inspector.runtimeStatusBanner.textContent, /scopes show ungraded video/i);

  // Selecting malformed .cube file surfaces parse error naming the LUT and reason.
  player.setSegmentGrade('clip-1', { lut_name: 'broken.cube', lut_intensity: 1, enabled: true });
  await new Promise((r) => setTimeout(r, 15));

  assert.equal(player.colorGradeStatus.lutErrors[0].lutName, 'broken.cube');
  assert.equal(player.colorGradeStatus.lutErrors[0].code, 'parse');
  assert.match(inspector.lutNoteEl.textContent, /broken\.cube/);
  assert.match(inspector.lutNoteEl.textContent, /LUT_3D_SIZE/);

  // Bypass clears warnings in both player banner and ColorInspector.
  player.setGradeBypass(true);
  assert.equal(player._gradeWarningBanner.hidden, true);
  assert.equal(inspector.runtimeStatusBanner.hidden, true);
  assert.equal(inspector.lutNoteEl.hidden, true);

  player.destroy();
});

test('Studio routes h3c-color-grade-preview, h3c-look-lut-preview, and h3c-luts-refreshed to both SequencePlayer and ComparePlayer', async () => {
  setupDom();
  const { Studio } = await import('../../web/h3c_studio.mjs');

  const studio = new Studio();
  const seqCalls = [];
  const cmpCalls = [];
  studio.sequencePlayer = {
    setSegmentGrade(id, g) { seqCalls.push(['grade', id, g]); },
    setLookLut(l) { seqCalls.push(['look', l]); },
    invalidateLutCache() { seqCalls.push(['refresh']); },
  };
  studio.comparePlayer = {
    setSegmentGrade(id, g) { cmpCalls.push(['grade', id, g]); },
    setLookLut(l) { cmpCalls.push(['look', l]); },
    invalidateLutCache() { cmpCalls.push(['refresh']); },
  };

  studio.root.dispatchEvent(new CustomEvent('h3c-color-grade-preview', {
    bubbles: true,
    detail: { clipId: 'clip-1', grade: { exposure: 1.1 } },
  }));
  studio.root.dispatchEvent(new CustomEvent('h3c-look-lut-preview', {
    bubbles: true,
    detail: { lookLut: { lut_name: 'show.cube', lut_intensity: 0.7, enabled: true } },
  }));
  studio.root.dispatchEvent(new CustomEvent('h3c-luts-refreshed', { bubbles: true }));

  assert.equal(seqCalls.length, 3);
  assert.equal(cmpCalls.length, 3);
  assert.deepEqual(cmpCalls[0], ['grade', 'clip-1', { exposure: 1.1 }]);
  assert.deepEqual(cmpCalls[1], ['look', { lut_name: 'show.cube', lut_intensity: 0.7, enabled: true }]);
  assert.deepEqual(cmpCalls[2], ['refresh']);
});
