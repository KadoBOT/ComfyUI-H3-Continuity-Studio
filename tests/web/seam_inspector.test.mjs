import test from 'node:test';
import assert from 'node:assert/strict';
import { installDom, findAll, buttonNamed } from './fake_dom.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
import * as tracks from '../../web/h3c_tracks.mjs';
import { BridgePanel } from '../../web/h3c_bridges.mjs';
import { OverlapInspector } from '../../web/h3c_overlap_inspector.mjs';
import { TimelineEditor } from '../../web/h3c_timeline_editor.mjs';
import {
  lumaBt709,
  computeCornerVignette,
  computeSeamMetrics,
  buildDiffHeatmapRgba,
  composeComparisonRgba,
  resolveSeamSources,
  listTimelineSeams,
  canInspectSeam,
  computeSeamLoopRegion,
  ensureInPlaceSeamBridge,
  defaultFrameLoader,
  SeamInspectorModal,
} from '../../web/h3c_seam_inspector.mjs';

function setupDom() {
  installDom();
  const proto = Object.getPrototypeOf(document.createElement('div'));
  proto.getBoundingClientRect ??= () => ({ left: 0, top: 0, right: 640, bottom: 360, width: 640, height: 360 });
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', { get: () => ({ valid: true }) });
  proto.focus ??= function focus() { document.activeElement = this; };
  proto.setPointerCapture ??= () => {};
  const origDispatch = proto.dispatchEvent;
  proto.dispatchEvent = function dispatchEvent(event) {
    if (event && event.target === undefined) event.target = this;
    return origDispatch.call(this, event);
  };
  globalThis.CustomEvent = class CustomEvent {
    constructor(type, init = {}) {
      this.type = type;
      this.bubbles = Boolean(init.bubbles);
      this.cancelable = Boolean(init.cancelable);
      this.detail = init.detail;
    }
    preventDefault() {}
    stopPropagation() {}
  };
  globalThis.addEventListener ??= () => {};
  globalThis.removeEventListener ??= () => {};
  document.body = document.createElement('body');
}

function makeSolidFrame(width, height, [r, g, b, a = 255]) {
  const data = new Uint8ClampedArray(width * height * 4);
  for (let i = 0; i < data.length; i += 4) {
    data[i] = r;
    data[i + 1] = g;
    data[i + 2] = b;
    data[i + 3] = a;
  }
  return { data, width, height };
}

function paintRect(frame, x0, y0, x1, y1, [r, g, b, a = 255]) {
  const out = {
    width: frame.width,
    height: frame.height,
    data: new Uint8ClampedArray(frame.data),
  };
  for (let y = Math.max(0, y0); y < Math.min(frame.height, y1); y += 1) {
    for (let x = Math.max(0, x0); x < Math.min(frame.width, x1); x += 1) {
      const idx = (y * frame.width + x) * 4;
      out.data[idx] = r;
      out.data[idx + 1] = g;
      out.data[idx + 2] = b;
      out.data[idx + 3] = a;
    }
  }
  return out;
}

test('computeSeamMetrics measures exact BT.709 ΔLuma, RGB shift, corner vignette delta, and localized pop-in vs new_scene', () => {
  const base = makeSolidFrame(64, 36, [100, 100, 100]);

  // 1. Identical frames -> zero drift, zero pop, all ok
  const same = computeSeamMetrics(base, base, { join: 'continue' });
  assert.equal(same.ok, true);
  assert.equal(same.meanDeltaLuma, 0);
  assert.equal(same.absDeltaLuma, 0);
  assert.equal(same.rgbColorShift.magnitude, 0);
  assert.equal(same.cornerVignetteDelta, 0);
  assert.equal(same.highDeltaAreaPct, 0);
  assert.equal(same.suspiciousPop, false);
  assert.deepEqual(same.severities, { luma: 'ok', rgb: 'ok', vignette: 'ok', pop: 'ok' });

  // 2. Uniform warm exposure shift (+20 R, +10 G, -10 B) -> exact BT.709 ΔLuma, NO localized foreground pop false alarm
  const warm = makeSolidFrame(64, 36, [120, 110, 90]);
  const expectedDy = lumaBt709(120, 110, 90) - lumaBt709(100, 100, 100);
  const shifted = computeSeamMetrics(base, warm, { join: 'continue' });
  assert.ok(Math.abs(shifted.meanDeltaLuma - expectedDy) < 1e-6);
  assert.equal(shifted.rgbColorShift.dR, 20);
  assert.equal(shifted.rgbColorShift.dG, 10);
  assert.equal(shifted.rgbColorShift.dB, -10);
  assert.ok(Math.abs(shifted.rgbColorShift.magnitude - Math.hypot(20, 10, -10)) < 1e-6);
  assert.equal(shifted.residualHighDeltaAreaPct, 0, 'uniform global lighting change leaves zero localized residual');
  assert.equal(shifted.suspiciousPop, false);
  assert.equal(shifted.severities.luma, 'warn');
  assert.equal(shifted.severities.rgb, 'alert');

  // 3. 4-corner vignette darkening -> positive cornerVignetteDelta
  const pw = Math.floor(64 / 8); // 8
  const ph = Math.floor(36 / 8); // 4
  let vignetted = paintRect(base, 0, 0, pw, ph, [40, 40, 40]);
  vignetted = paintRect(vignetted, 64 - pw, 0, 64, ph, [40, 40, 40]);
  vignetted = paintRect(vignetted, 0, 36 - ph, pw, 36, [40, 40, 40]);
  vignetted = paintRect(vignetted, 64 - pw, 36 - ph, 64, 36, [40, 40, 40]);
  assert.equal(computeCornerVignette(base), 0);
  assert.ok(Math.abs(computeCornerVignette(vignetted) - 60) < 1e-6);
  const vigMetrics = computeSeamMetrics(base, vignetted, { join: 'continue' });
  assert.ok(Math.abs(vigMetrics.cornerVignetteDelta - 60) < 1e-6);
  assert.equal(vigMetrics.severities.vignette, 'alert');

  // 4. Sudden person/prop pop-in in upper-right doorway on non-new_scene join -> suspiciousPop: true
  const popped = paintRect(base, 46, 2, 60, 14, [235, 220, 210]);
  const popContinue = computeSeamMetrics(base, popped, { join: 'continue' });
  assert.equal(popContinue.suspiciousPop, true);
  assert.equal(popContinue.severities.pop, 'alert');
  assert.equal(popContinue.popHotspot.region, 'upper-right');
  assert.match(popContinue.popReason, /upper-right/);

  const popCut = computeSeamMetrics(base, popped, { join: 'cut' });
  assert.equal(popCut.suspiciousPop, true, 'same-scene cut also flags sudden localized pop-in');

  // 5. Exact same frame pair on an explicit `new_scene` join -> never flagged as suspiciousPop!
  const popNewScene = computeSeamMetrics(base, popped, { join: 'new_scene' });
  assert.equal(popNewScene.suspiciousPop, false);
  assert.equal(popNewScene.severities.pop, 'muted');
  assert.equal(popNewScene.severities.luma, 'muted');

  // 6. Mismatched dimensions & invalid input resilience
  const halfB = makeSolidFrame(32, 18, [130, 130, 130]);
  const crossRes = computeSeamMetrics(base, halfB, { join: 'cut' });
  assert.equal(crossRes.ok, true);
  assert.ok(Math.abs(crossRes.meanDeltaLuma - 30) < 1e-5);
  assert.equal(computeSeamMetrics(null, base).ok, false);
});

test('composeComparisonRgba and buildDiffHeatmapRgba render exact pixels across all 4 modes', () => {
  const frameA = makeSolidFrame(20, 10, [20, 40, 200]);
  const frameB = makeSolidFrame(20, 10, [220, 100, 40]);

  // 1. Vertical Split-Wipe at 50% (x = 10)
  const splitV = composeComparisonRgba(frameA, frameB, { mode: 'split', wipe: 0.5, orientation: 'vertical' });
  assert.equal(splitV.width, 20);
  assert.equal(splitV.height, 10);
  const pixelAt = (img, x, y) => {
    const i = (y * img.width + x) * 4;
    return [img.data[i], img.data[i + 1], img.data[i + 2]];
  };
  assert.deepEqual(pixelAt(splitV, 3, 5), [20, 40, 200], 'left of vertical wipe shows Frame A');
  assert.deepEqual(pixelAt(splitV, 10, 5), [110, 165, 255], 'wipe line pixel highlighted');
  assert.deepEqual(pixelAt(splitV, 16, 5), [220, 100, 40], 'right of vertical wipe shows Frame B');

  // 2. Horizontal Split-Wipe at 40% (y = 4)
  const splitH = composeComparisonRgba(frameA, frameB, { mode: 'split', wipe: 0.4, orientation: 'horizontal' });
  assert.deepEqual(pixelAt(splitH, 8, 1), [20, 40, 200], 'above horizontal wipe shows Frame A');
  assert.deepEqual(pixelAt(splitH, 8, 4), [110, 165, 255], 'horizontal wipe divider');
  assert.deepEqual(pixelAt(splitH, 8, 8), [220, 100, 40], 'below horizontal wipe shows Frame B');

  // 3. 50/50 & 25/75 Onion-Skin
  const onion50 = composeComparisonRgba(frameA, frameB, { mode: 'onion', opacity: 0.5 });
  assert.deepEqual(pixelAt(onion50, 5, 5), [120, 70, 120]);
  const onion25 = composeComparisonRgba(frameA, frameB, { mode: 'onion', opacity: 0.25 });
  assert.deepEqual(pixelAt(onion25, 5, 5), [70, 55, 160]);

  // 4. Pixel-Diff Heatmap highlights popped-in region much hotter than unchanged background
  const bg = makeSolidFrame(20, 10, [80, 80, 80]);
  const withSubject = paintRect(bg, 12, 2, 18, 8, [240, 230, 220]);
  const heat = buildDiffHeatmapRgba(bg, withSubject, { gain: 3 });
  const coldPx = pixelAt(heat, 2, 5);
  const hotPx = pixelAt(heat, 15, 5);
  assert.ok(hotPx[0] > coldPx[0] + 180, `expected hot red channel >> cold background (${hotPx[0]} vs ${coldPx[0]})`);

  // 5. Side-by-Side (2-up with divider gap)
  const sbs = composeComparisonRgba(frameA, frameB, { mode: 'side_by_side' });
  assert.equal(sbs.width, 20 * 2 + 2);
  assert.equal(sbs.height, 10);
  assert.deepEqual(pixelAt(sbs, 4, 5), [20, 40, 200]);
  assert.deepEqual(pixelAt(sbs, 20, 5), [32, 39, 52], 'center divider gap');
  assert.deepEqual(pixelAt(sbs, 26, 5), [220, 100, 40]);
});

test('resolveSeamSources handles _last/_first PNGs, trimmed video seek, active bridges (flf2va & edit), and overlap switches', async () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    boxes: [
      { id: 'a', frames: 90, cut: true, prompt: 'A.' },
      { id: 'b', frames: 90, cut: true, prompt: 'B.' },
      { id: 'c', frames: 85, cut: false, trim_in: 6, prompt: 'C.' },
    ],
  }));
  const file = (filename) => ({ filename, type: 'output', subfolder: 'seq' });
  const status = {
    ok: true,
    boxes: [
      { id: 'a', status: 'done', thumb: file('001_last.png'), first_thumb: file('001_first.png'), video: { file: file('001.mp4'), frames: 90, fps: 24 } },
      { id: 'b', status: 'done', thumb: file('002_last.png'), first_thumb: file('002_first.png'), video: { file: file('002.mp4'), frames: 90, fps: 24 } },
      { id: 'c', status: 'done', thumb: file('003_last.png'), video: { file: file('003.mp4'), frames: 85, fps: 24 } },
    ],
    bridges: [],
  };
  const viewUrl = (f) => `/view?file=${f.filename}`;

  // 1. Standard untrimmed seam uses _last.png and _first.png directly without preferVideo
  const seam1 = resolveSeamSources(state, status, { index: 1, viewUrl });
  assert.equal(seam1.ok, true);
  assert.equal(seam1.activePair, 'clip_to_clip');
  assert.equal(seam1.frameA.imageUrl, '/view?file=001_last.png');
  assert.equal(seam1.frameA.preferVideo, false);
  assert.equal(seam1.frameB.imageUrl, '/view?file=002_first.png');
  assert.equal(seam1.frameB.preferVideo, false);

  // 2. Clip C has trim_in=6 and no first_thumb -> prefers <video> seek at frame 6 (~0.25s) and does NOT misuse _last.png!
  const seam2 = resolveSeamSources(state, status, { index: 2, viewUrl });
  assert.equal(seam2.ok, true);
  assert.equal(seam2.join, 'continue');
  assert.equal(seam2.frameB.preferVideo, true);
  assert.equal(seam2.frameB.imageUrl, null, 'must not substitute _last.png as incoming frame 0 when video exists');
  assert.equal(seam2.frameB.videoUrl, '/view?file=003.mp4');
  assert.ok(Math.abs(seam2.frameB.seekSeconds - (6.02 / 24)) < 1e-4);

  // 3. Active rendered edit bridge (left=14, right=15) exposes clip_to_clip, bridge_in, bridge_out with exact edge offsets
  model.insertBridge(state, 1, 'edit', { left: 14, right: 15, prompt: 'Match move.' });
  status.bridges = [{
    box: 'b',
    mode: 'edit',
    status: 'done',
    left: 14,
    right: 15,
    first_thumb: file('br_first.png'),
    thumb: file('br_last.png'),
    video: { file: file('br.mp4'), frames: 29, fps: 24 },
  }];
  const brAuto = resolveSeamSources(state, status, { index: 1, pair: 'auto', viewUrl });
  assert.equal(brAuto.bridgeReady, true);
  assert.deepEqual(brAuto.availablePairs, ['clip_to_clip', 'bridge_in', 'bridge_out']);
  assert.equal(brAuto.activePair, 'bridge_out');
  assert.equal(brAuto.frameA.imageUrl, '/view?file=br_last.png');
  assert.equal(brAuto.frameB.preferVideo, true, 'edit bridge_out seeks Clip B to +15f post-bridge resumption');
  assert.ok(Math.abs(brAuto.frameB.seekSeconds - (15.02 / 24)) < 1e-4);

  const brIn = resolveSeamSources(state, status, { index: 1, pair: 'bridge_in', viewUrl });
  assert.equal(brIn.frameA.preferVideo, true, 'edit bridge_in seeks Clip A to 90 - 1 - 14 = frame 75');
  assert.ok(Math.abs(brIn.frameA.seekSeconds - (75.05 / 24)) < 1e-4);
  assert.equal(brIn.frameB.imageUrl, '/view?file=br_first.png');

  // 4. defaultFrameLoader falls back from broken Image to <video> frame seek automatically
  setupDom();
  const origImage = globalThis.Image;
  const origCreate = document.createElement.bind(document);
  try {
    globalThis.Image = class FakeBrokenImage {
      set src(_url) {
        queueMicrotask(() => this.onerror?.(new Error('404')));
      }
    };
    const seekedTimes = [];
    document.createElement = (tag) => {
      const node = origCreate(tag);
      if (tag === 'video') {
        node.videoWidth = 8;
        node.videoHeight = 6;
        node.duration = 4.0;
        node.readyState = 4;
        let current = 0;
        Object.defineProperty(node, 'currentTime', {
          get: () => current,
          set: (val) => {
            current = val;
            seekedTimes.push(val);
            queueMicrotask(() => node.dispatchEvent({ type: 'seeked', bubbles: false }));
          },
        });
        Object.defineProperty(node, 'src', {
          get: () => node._src || '',
          set: (val) => {
            node._src = val;
            queueMicrotask(() => node.dispatchEvent({ type: 'loadedmetadata', bubbles: false }));
          },
        });
      } else if (tag === 'canvas') {
        node.getContext = () => ({
          drawImage() {},
          getImageData: (_x, _y, w, h) => ({ data: makeSolidFrame(w, h, [55, 88, 122]).data, width: w, height: h }),
        });
      }
      return node;
    };

    const recovered = await defaultFrameLoader({
      ready: true,
      imageUrl: '/view?file=missing_first.png',
      videoUrl: '/view?file=002.mp4',
      seekSeconds: 1.25,
      preferVideo: false,
    });
    assert.equal(recovered.width, 8);
    assert.equal(recovered.height, 6);
    assert.equal(recovered.data[0], 55);
    assert.deepEqual(seekedTimes, [1.25]);
  } finally {
    globalThis.Image = origImage;
    document.createElement = origCreate;
  }
});

test('BridgePanel & SeamInspectorModal end-to-end: 4 modes, pointer wipe, bridge pairs, Loop Seam (±1.5s), and Create In-Place Seam Bridge (0s)', async () => {
  setupDom();
  const putCalls = [];
  const origCreate = document.createElement.bind(document);
  document.createElement = (tag) => {
    const node = origCreate(tag);
    if (tag === 'canvas') {
      node.getContext = () => ({
        createImageData: (w, h) => ({ data: new Uint8ClampedArray(w * h * 4), width: w, height: h }),
        putImageData: (imgData) => { putCalls.push({ width: imgData.width, height: imgData.height, firstPx: [...imgData.data.slice(0, 3)] }); },
      });
    }
    return node;
  };

  try {
    const state = model.parseState(JSON.stringify({
      version: 1,
      prompt: 'Apartment hallway.',
      boxes: [
        { id: 'a', frames: 90, cut: true, prompt: 'Empty hallway.' },
        { id: 'b', frames: 90, cut: true, prompt: 'Person suddenly in doorway.' },
        { id: 'c', frames: 85, cut: false, prompt: 'Camera tracks forward.' },
      ],
    }));
    const file = (filename) => ({ filename, type: 'output', subfolder: '' });
    const status = {
      ok: true,
      full_video: file('full.mp4'),
      boxes: [
        { id: 'a', status: 'done', thumb: file('a_last.png'), first_thumb: file('a_first.png'), video: { file: file('a.mp4'), frames: 90, fps: 24 } },
        { id: 'b', status: 'done', thumb: file('b_last.png'), first_thumb: file('b_first.png'), video: { file: file('b.mp4'), frames: 90, fps: 24 }, seam_warnings: [{ kind: 'tail_changed', message: 'Check hallway lighting.' }] },
        { id: 'c', status: 'done', thumb: file('c_last.png'), first_thumb: file('c_first.png'), video: { file: file('c.mp4'), frames: 85, fps: 24 } },
      ],
      bridges: [],
      replacement_unavailable: 'replacement bridges are switched off',
    };

    const openedBridges = [];
    const undoCalls = [];
    const ed = {
      state,
      selected: 1,
      stale: false,
      status,
      queuing: false,
      readOnly: [],
      commits: 0,
      host: {
        projectAttached: false,
        context: () => 39,
        viewUrl: (f) => `/view?filename=${f.filename}`,
        undoStep: () => undoCalls.push('undo'),
      },
      box() { return this.state.boxes[this.selected]; },
      statusOf(b) { return this.status.boxes.find((item) => item.id === b?.id); },
      bridgeStatusOf(id) { return this.status.bridges.find((item) => item.box === id); },
      joinPreviewRegion(idx = this.selected) {
        const seamFrame = idx === 1 ? 90 : 180;
        const at = seamFrame / 24;
        return { start: at - 1.75, end: at + 1.75 };
      },
      openBridgeFor(idx) { this.selected = idx; openedBridges.push(idx); },
      commit() { this.commits += 1; },
      typed() {},
      queueBridge() {},
    };

    const framesByUrl = new Map([
      ['/view?filename=a_last.png', makeSolidFrame(40, 24, [70, 75, 85])],
      ['/view?filename=b_first.png', paintRect(makeSolidFrame(40, 24, [70, 75, 85]), 26, 2, 38, 12, [240, 210, 195])],
      ['/view?filename=b_last.png', makeSolidFrame(40, 24, [90, 92, 96])],
      ['/view?filename=c_first.png', makeSolidFrame(40, 24, [92, 93, 97])],
    ]);

    const panel = new BridgePanel(ed);
    const studioShell = document.createElement('div');
    studioShell.append(panel.root);
    panel.render();

    // Empty-state BridgePanel exposes Inspect A/B seam enabled when adjacent boxes have media
    assert.equal(panel.fieldInspectSeamButton.disabled, false);

    // Override seamInspector with deterministic synthetic frameLoader
    panel.seamInspector = new SeamInspectorModal(ed, {
      eventTarget: panel.root,
      frameLoader: async (desc) => framesByUrl.get(desc.imageUrl) ?? makeSolidFrame(40, 24, [100, 100, 100]),
    });

    await panel.openSeamInspector();
    const modal = panel.seamInspector;
    assert.equal(modal.isOpen(), true);
    assert.match(modal.titleEl.textContent, /Clip 1 → Clip 2/);
    assert.equal(modal.joinPillEl.textContent, 'Cut');

    // Header displays all 4 live metrics + flags suspicious localized pop-in!
    const metricsText = modal.metricsEl.textContent;
    assert.match(metricsText, /Mean Brightness Shift/);
    assert.match(metricsText, /RGB Color Shift/);
    assert.match(metricsText, /Corner Vignette Δ/);
    assert.match(metricsText, /Pop risk/);
    assert.equal(modal.calloutEl.hidden, false);
    assert.match(modal.calloutEl.textContent, /upper-right/);
    assert.match(modal.calloutEl.textContent, /Check hallway lighting\./);
    assert.ok(putCalls.length >= 1, 'canvas 2D putImageData drew initial Split-Wipe comparison');

    // Pointer drag on Split-Wipe canvas updates wipe % and redraws
    modal.canvasEl.dispatchEvent({ type: 'pointerdown', pointerId: 1, clientX: 160, clientY: 90, bubbles: false });
    assert.equal(modal.wipeValueEl.textContent, '25%');
    modal.canvasEl.dispatchEvent({ type: 'pointermove', pointerId: 1, clientX: 480, clientY: 90, bubbles: false });
    assert.equal(modal.wipeValueEl.textContent, '75%');
    modal.canvasEl.dispatchEvent({ type: 'pointerup', pointerId: 1, bubbles: false });

    // Toggle horizontal split orientation
    modal.orientationBtn.click();
    assert.equal(modal.orientation, 'horizontal');
    assert.equal(modal.tagBEl.classList.contains('horizontal-bottom'), true);

    // Switch through 50/50 Onion-Skin, Pixel-Diff Heatmap, and Side-by-Side modes
    buttonNamed(modal.dialogEl, '50/50 Onion-Skin').click();
    assert.equal(modal.mode, 'onion');
    assert.equal(modal.onionControlsEl.hidden, false);
    modal.opacitySlider.value = '30';
    modal.opacitySlider.fire('input');
    assert.equal(modal.opacityValueEl.textContent, '30%');
    modal.resetOnionBtn.click();
    assert.equal(modal.opacityValueEl.textContent, '50%');

    buttonNamed(modal.dialogEl, 'Pixel-Diff Heatmap').click();
    assert.equal(modal.mode, 'diff');
    assert.equal(modal.diffControlsEl.hidden, false);
    modal.gainSlider.value = '5';
    modal.gainSlider.fire('input');
    assert.equal(modal.gainValueEl.textContent, '5.0×');

    buttonNamed(modal.dialogEl, 'Side-by-Side').click();
    assert.equal(modal.mode, 'side_by_side');
    assert.equal(modal.lastRenderedFrame.width, 40 * 2 + 4);

    // Step to Next seam (Clip 2 -> Clip 3, which is a `continue` join!) and test Create In-Place Seam Bridge (0s)
    modal.nextSeamBtn.click();
    await new Promise((r) => setTimeout(r, 10));
    assert.match(modal.titleEl.textContent, /Clip 2 → Clip 3/);
    assert.equal(modal.joinPillEl.textContent, 'Continue');
    assert.equal(modal.bridgeActionBtn.textContent, 'Create In-Place Seam Bridge (0s)');

    // Clicking Create In-Place Seam Bridge (0s) converts Clip 3 to Cut + inserts zero-time edit bridge with undo steps
    modal.bridgeActionBtn.click();
    assert.equal(modal.isOpen(), false);
    assert.equal(state.boxes[2].cut, true);
    const createdBridge = model.bridgeOf(state, 2);
    assert.ok(createdBridge);
    assert.equal(createdBridge.mode, 'edit');
    assert.equal(undoCalls.length, 2);
    assert.deepEqual(openedBridges, [2]);

    // Reopen on Clip 3 -> button now reads "Jump to Bridge Controls", and Loop Seam (±1.5s) dispatches bubbling h3c-play-region
    status.bridges = [{
      box: 'c',
      mode: 'edit',
      status: 'done',
      left: 14,
      right: 15,
      first_thumb: file('br_c_first.png'),
      thumb: file('br_c_last.png'),
      video: { file: file('br_c.mp4'), frames: 29, fps: 24 },
    }];
    framesByUrl.set('/view?filename=br_c_first.png', makeSolidFrame(40, 24, [91, 92, 95]));
    framesByUrl.set('/view?filename=br_c_last.png', makeSolidFrame(40, 24, [91, 93, 96]));

    panel.render();
    assert.equal(panel.inspectSeamButton.hidden, false);
    assert.equal(panel.inspectSeamButton.disabled, false);
    await panel.inspectSeamButton.click();
    await new Promise((r) => setTimeout(r, 10));
    assert.equal(modal.isOpen(), true);
    assert.equal(modal.bridgeActionBtn.textContent, 'Jump to Bridge Controls');
    assert.equal(modal.pairsBarEl.hidden, false, 'rendered active bridge reveals Seam Pair switcher');
    assert.equal(modal.resolved.activePair, 'bridge_out');

    // Switch between Bridge In (A -> Bridge) and Raw Cut (A -> B)
    buttonNamed(modal.pairsBarEl, 'Bridge In (A → Bridge)').click();
    await new Promise((r) => setTimeout(r, 10));
    assert.equal(modal.resolved.activePair, 'bridge_in');
    assert.equal(modal.resolved.frameB.imageUrl, '/view?filename=br_c_first.png');

    buttonNamed(modal.pairsBarEl, 'Raw Cut (A → B)').click();
    await new Promise((r) => setTimeout(r, 10));
    assert.equal(modal.resolved.activePair, 'clip_to_clip');

    // Keyboard shortcuts 1..4 switch modes & Escape closes cleanly
    modal.root.dispatchEvent({ type: 'keydown', key: '2', bubbles: true, preventDefault() {}, stopPropagation() {} });
    assert.equal(modal.mode, 'onion');
    modal.root.dispatchEvent({ type: 'keydown', key: '3', bubbles: true, preventDefault() {}, stopPropagation() {} });
    assert.equal(modal.mode, 'diff');
    modal.root.dispatchEvent({ type: 'keydown', key: '1', bubbles: true, preventDefault() {}, stopPropagation() {} });
    assert.equal(modal.mode, 'split');

    const playedRegions = [];
    studioShell.addEventListener('h3c-play-region', (e) => playedRegions.push(e.detail));
    modal.loopSeamBtn.click();
    assert.equal(modal.isOpen(), false);
    assert.equal(playedRegions.length, 1);
    assert.deepEqual(playedRegions[0], { start: 6.0, end: 9.0, loop: true });

    // Reopen and verify Escape closes modal
    await panel.openSeamInspector();
    assert.equal(modal.isOpen(), true);
    modal.root.dispatchEvent({ type: 'keydown', key: 'Escape', bubbles: true, preventDefault() {}, stopPropagation() {} });
    assert.equal(modal.isOpen(), false);

    panel.destroy();
  } finally {
    document.createElement = origCreate;
  }
});

test('OverlapInspector mounts Inspect A/B seam button and compares cross-track switch frames', async () => {
  setupDom();
  const state = {
    version: 1,
    requires: [tracks.FEATURE],
    tracks: [
      { id: 'v1', type: 'video', name: 'Video 1' },
      { id: 'v2', type: 'video', name: 'Video 2' },
    ],
    boxes: [
      { id: 'A', track: 'v1', start: 0, frames: 60, exact: true, cut: true, prompt: 'Wide.' },
      { id: 'B', track: 'v2', start: 24, frames: 60, exact: true, cut: true, prompt: 'Cutaway.' },
    ],
    overlap_switches: [{ id: 'sw1', from: 'A', to: 'B', at: 36, fade: 4, sound: 'screen' }],
  };
  const file = (filename) => ({ filename, type: 'output' });
  const editor = {
    state,
    readOnly: [],
    stale: false,
    status: {
      ok: true,
      full_video: file('full.mp4'),
      boxes: [
        { id: 'A', status: 'done', thumb: file('A_last.png'), video: { file: file('A.mp4'), frames: 60, fps: 24 } },
        { id: 'B', status: 'done', first_thumb: file('B_first.png'), video: { file: file('B.mp4'), frames: 60, fps: 24 } },
      ],
    },
    inspect() {},
    trackEditor: { mutate: () => true, message: { textContent: '' } },
    host: { viewUrl: (f) => `/view?filename=${f.filename}` },
  };

  const overlap = new OverlapInspector(editor);
  overlap.show('A', 'B');
  const inspectBtn = buttonNamed(overlap.root, 'Inspect A/B seam');
  assert.ok(inspectBtn);

  overlap.seamInspector = new SeamInspectorModal(editor, {
    eventTarget: overlap.root,
    frameLoader: async () => makeSolidFrame(16, 12, [90, 100, 110]),
  });
  inspectBtn.click();
  await new Promise((r) => setTimeout(r, 10));

  assert.equal(overlap.seamInspector.isOpen(), true);
  assert.equal(overlap.seamInspector.resolved.kind, 'overlap');
  assert.equal(overlap.seamInspector.resolved.seamFrame, 36);
  assert.equal(overlap.seamInspector.bridgeActionBtn.hidden, true, 'single-track bridge button hidden on cross-track overlap');
  assert.equal(listTimelineSeams(state).length, 0, 'two clips on separate tracks have 0 same-track seams');
  assert.equal(canInspectSeam({ state, status: editor.status, selected: 0 }).ok, false);

  overlap.destroy();
  assert.equal(overlap.seamInspector, null);
});

test('TimelineEditor omits duplicate Inspect A/B seam from clip header actions (keeping BridgePanel & OverlapInspector) and SeamInspectorModal uses native <dialog>', async () => {
  setupDom();
  const proto = Object.getPrototypeOf(document.createElement('div'));
  proto.querySelectorAll ??= () => [];
  proto.querySelector ??= () => null;
  proto.setCustomValidity ??= () => {};
  proto.closest ??= function closest(selector) {
    const classes = String(selector || '')
      .split(',')
      .map((part) => part.trim())
      .filter((part) => part.startsWith('.'))
      .map((part) => part.slice(1));
    let cur = this;
    while (cur) {
      if (classes.some((name) => cur.classList?.contains?.(name))) return cur;
      cur = cur.parentNode;
    }
    return null;
  };
  if (!('isConnected' in proto)) {
    Object.defineProperty(proto, 'isConnected', {
      configurable: true,
      get() { return Boolean(this.parentNode); },
    });
  }
  const origCreate = document.createElement.bind(document);
  document.createElement = (tag) => {
    const node = origCreate(tag);
    node.style.setProperty ??= function setProperty(k, v) { this[k] = v; };
    node.style.removeProperty ??= function removeProperty(k) { delete this[k]; };
    return node;
  };
  globalThis.getComputedStyle ??= () => ({ touchAction: '', getPropertyValue: () => '' });

  const doc = {
    version: 1,
    prompt: 'Street walk.',
    boxes: [
      { id: 'b1', frames: 90, cut: true, prompt: 'Wide street.' },
      { id: 'b2', frames: 85, cut: false, prompt: 'Continue walking.' },
      { id: 'b3', frames: 90, cut: true, prompt: 'Unbridged cut.' },
      { id: 'b4', frames: 90, cut: true, new_scene: true, prompt: 'New location.' },
    ],
  };
  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(v) { this.text = v; },
    context: () => 39,
    connected: () => ({ images: [], audios: [] }),
    viewUrl: (f) => `/view?filename=${f.filename}`,
    changed() {},
    undoStep() {},
  };
  const file = (filename) => ({ filename, type: 'output' });
  const editor = new TimelineEditor(host);
  const studioShell = document.createElement('div');
  studioShell.className = 'h3cx-studio';
  studioShell.append(editor.root);

  try {
    // Critical #1: clipActions must NOT include duplicate Inspect A/B seam button (prevents inspector overflow clipping Delete)
    assert.equal(editor.inspectSeamButton, undefined, 'TimelineEditor clipActions omits duplicate inspectSeamButton');
    assert.throws(() => buttonNamed(editor.clipActions, 'Inspect A/B seam'));

    editor.setStatus({
      ok: true,
      full_video: file('full.mp4'),
      boxes: [
        { id: 'b1', status: 'done', thumb: file('1_last.png'), first_thumb: file('1_first.png'), video: { file: file('1.mp4'), frames: 90, fps: 24 } },
        { id: 'b2', status: 'done', thumb: file('2_last.png'), first_thumb: file('2_first.png'), video: { file: file('2.mp4'), frames: 85, fps: 24 } },
        { id: 'b3', status: 'done', thumb: file('3_last.png'), first_thumb: file('3_first.png'), video: { file: file('3.mp4'), frames: 90, fps: 24 } },
        { id: 'b4', status: 'done', thumb: file('4_last.png'), first_thumb: file('4_first.png'), video: { file: file('4.mp4'), frames: 90, fps: 24 } },
      ],
      bridges: [],
    });

    // Opening SeamInspectorModal directly via BridgePanel uses native <dialog class="h3c-dialog h3csi-dialog" data-h3c-surface="">
    editor.select(1);
    editor.bridges.seamInspector = new SeamInspectorModal(editor, {
      eventTarget: editor.clipActions,
      frameLoader: async () => makeSolidFrame(24, 16, [80, 90, 100]),
    });
    await editor.bridges.openSeamInspector({ boxIndex: 1 });
    await new Promise((r) => setTimeout(r, 10));

    const modal = editor.bridges.seamInspector;
    assert.equal(modal.isOpen(), true);
    assert.equal(modal.root.tagName, 'DIALOG');
    assert.equal(modal.root.classList.contains('h3c-dialog'), true);
    assert.equal(modal.root.getAttribute('data-h3c-surface'), '');
    assert.equal(modal.joinPillEl.textContent, 'Continue');
    assert.match(modal.titleEl.textContent, /Clip 1 → Clip 2/);

    const regions = [];
    studioShell.addEventListener('h3c-play-region', (e) => regions.push(e.detail));
    modal.loopSeamBtn.click();
    assert.equal(modal.isOpen(), false);
    assert.equal(regions.length, 1);
    assert.equal(regions[0].loop, true);
  } finally {
    editor.destroy();
    document.createElement = origCreate;
  }
});

test('SeamInspectorModal isolates document/window capture-phase keyboard shortcuts even when event.target is document.body', async () => {
  setupDom();

  // Wire realistic capture + bubble event registries on globalThis (window) and document
  const makeRegistry = () => {
    const capture = new Map();
    const bubble = new Map();
    return {
      add(type, fn, opts) {
        const isCap = opts === true || Boolean(opts?.capture);
        const map = isCap ? capture : bubble;
        if (!map.has(type)) map.set(type, []);
        if (!map.get(type).includes(fn)) map.get(type).push(fn);
      },
      remove(type, fn, opts) {
        const isCap = opts === true || Boolean(opts?.capture);
        const map = isCap ? capture : bubble;
        map.set(type, (map.get(type) ?? []).filter((f) => f !== fn));
      },
      run(phase, event) {
        const map = phase === 'capture' ? capture : bubble;
        for (const fn of [...(map.get(event.type) ?? [])]) {
          if (event._immediateStopped) break;
          fn(event);
        }
      },
    };
  };

  const winReg = makeRegistry();
  const docReg = makeRegistry();
  const origWinAdd = globalThis.addEventListener;
  const origWinRem = globalThis.removeEventListener;
  globalThis.addEventListener = (t, fn, o) => winReg.add(t, fn, o);
  globalThis.removeEventListener = (t, fn, o) => winReg.remove(t, fn, o);
  document.addEventListener = (t, fn, o) => docReg.add(t, fn, o);
  document.removeEventListener = (t, fn, o) => docReg.remove(t, fn, o);

  const dispatchBrowserKey = (key, target, extra = {}) => {
    const ev = {
      type: 'keydown',
      key,
      target,
      bubbles: true,
      defaultPrevented: false,
      _stopped: false,
      _immediateStopped: false,
      preventDefault() { this.defaultPrevented = true; },
      stopPropagation() { this._stopped = true; },
      stopImmediatePropagation() { this._immediateStopped = true; this._stopped = true; },
      ...extra,
    };
    winReg.run('capture', ev);
    if (!ev._stopped) docReg.run('capture', ev);
    if (!ev._stopped) target?.dispatchEvent?.(ev);
    if (!ev._stopped) docReg.run('bubble', ev);
    if (!ev._stopped) winReg.run('bubble', ev);
    return ev;
  };

  try {
    // Register Studio's document-capture listener BEFORE modal opens (mimicking web/h3c_studio.mjs:699-704)
    const leakedStudioKeys = [];
    document.addEventListener('keydown', (event) => {
      if (event.target !== document.body && event.target !== document.documentElement) return;
      leakedStudioKeys.push(event.key);
    }, true);

    const state = model.parseState(JSON.stringify({
      version: 1,
      boxes: [
        { id: 'a', frames: 90, cut: true, prompt: 'A.' },
        { id: 'b', frames: 90, cut: false, prompt: 'B.' },
      ],
    }));
    const file = (filename) => ({ filename, type: 'output' });
    const editor = {
      state,
      selected: 1,
      stale: false,
      readOnly: [],
      status: {
        ok: true,
        boxes: [
          { id: 'a', status: 'done', thumb: file('a_last.png') },
          { id: 'b', status: 'done', first_thumb: file('b_first.png') },
        ],
      },
      statusOf(b) { return this.status.boxes.find((x) => x.id === b?.id); },
      bridgeStatusOf: () => null,
      host: { viewUrl: (f) => `/view?filename=${f.filename}` },
    };

    const modal = new SeamInspectorModal(editor, {
      frameLoader: async () => makeSolidFrame(20, 12, [100, 110, 120]),
    });
    assert.equal(modal.dialogEl.tabIndex, -1, 'dialogEl has tabIndex = -1 so canvas/header clicks retain focus');

    await modal.open({ index: 1 });
    assert.equal(modal.isOpen(), true);

    // 1. Dragging Split-Wipe on <canvas> keeps focus on modal.dialogEl (never blurring to document.body)
    document.activeElement = document.body;
    modal.canvasEl.dispatchEvent({ type: 'pointerdown', pointerId: 1, clientX: 200, clientY: 100, bubbles: true });
    modal.canvasEl.dispatchEvent({ type: 'pointerup', pointerId: 1, bubbles: true });
    assert.equal(document.activeElement, modal.dialogEl);

    // 2. Even if focus is forcibly placed on document.body, keys ('2', ' ', 'Delete', 'j', 's', 'Escape') NEVER leak to Studio!
    document.activeElement = document.body;
    dispatchBrowserKey('2', document.body);
    assert.equal(modal.mode, 'onion', 'hotkey 2 switched modal to onion-skin');
    assert.equal(document.activeElement, modal.dialogEl, 'focus rescued back into dialogEl');

    for (const k of [' ', 'Delete', 'j', 'k', 'l', 's']) {
      document.activeElement = document.body;
      const ev = dispatchBrowserKey(k, document.body);
      assert.equal(ev._stopped, true, `key ${JSON.stringify(k)} stopped in capture phase`);
    }
    assert.deepEqual(leakedStudioKeys, [], 'zero keys leaked to Studio while modal was open');

    // 3. Escape with target === document.body closes ONLY SeamInspectorModal without leaking Escape to Studio
    document.activeElement = document.body;
    dispatchBrowserKey('Escape', document.body);
    assert.equal(modal.isOpen(), false);
    assert.deepEqual(leakedStudioKeys, [], 'Escape closed modal cleanly without firing Studio Escape');

    // 4. After modal closes, capture listeners are cleanly removed so Studio receives keys normally again
    dispatchBrowserKey('j', document.body);
    assert.deepEqual(leakedStudioKeys, ['j']);
  } finally {
    globalThis.addEventListener = origWinAdd;
    globalThis.removeEventListener = origWinRem;
  }
});

test('SeamInspectorModal renders an inline Retry button on frame-load error, clears it while reloading, and recovers to canvas', async () => {
  setupDom();
  const putCalls = [];
  const origCreate = document.createElement.bind(document);
  document.createElement = (tag) => {
    const node = origCreate(tag);
    if (tag === 'canvas') {
      node.getContext = () => ({
        createImageData: (w, h) => ({ data: new Uint8ClampedArray(w * h * 4), width: w, height: h }),
        putImageData: (imgData) => { putCalls.push({ width: imgData.width, height: imgData.height }); },
      });
    }
    return node;
  };

  try {
    const state = model.parseState(JSON.stringify({
      version: 1,
      boxes: [
        { id: 'a', frames: 90, cut: true, prompt: 'A.' },
        { id: 'b', frames: 90, cut: false, prompt: 'B.' },
      ],
    }));
    const file = (filename) => ({ filename, type: 'output' });
    const editor = {
      state,
      selected: 1,
      stale: false,
      readOnly: [],
      status: {
        ok: true,
        boxes: [
          { id: 'a', status: 'done', thumb: file('a_last.png') },
          { id: 'b', status: 'done', first_thumb: file('b_first.png') },
        ],
      },
      statusOf(b) { return this.status.boxes.find((x) => x.id === b?.id); },
      bridgeStatusOf: () => null,
      host: { viewUrl: (f) => `/view?filename=${f.filename}` },
    };

    let attempt = 0;
    let releaseRetry = null;
    const modal = new SeamInspectorModal(editor, {
      frameLoader: async (desc) => {
        attempt += 1;
        if (attempt <= 2) {
          throw new Error('Failed to decode boundary PNG');
        }
        await new Promise((resolve) => {
          if (!releaseRetry) {
            releaseRetry = resolve;
          } else {
            const prev = releaseRetry;
            releaseRetry = () => { prev(); resolve(); };
          }
        });
        return desc.imageUrl?.includes('a_last')
          ? makeSolidFrame(20, 12, [90, 95, 100])
          : makeSolidFrame(20, 12, [92, 96, 102]);
      },
    });

    await modal.open({ index: 1 });
    assert.equal(modal.isOpen(), true);
    assert.equal(modal.canvasBoxEl.hidden, true);
    assert.equal(modal.emptyEl.hidden, false);
    assert.match(modal.emptyEl.textContent, /Failed to decode boundary PNG/);

    const retryBtn = findAll(modal.emptyEl, (n) => n.tagName === 'BUTTON' && n.dataset?.action === 'retry-seam-frames')[0];
    assert.ok(retryBtn, 'renders inline Retry button inside emptyEl');
    assert.equal(retryBtn.textContent, 'Retry');
    assert.equal(retryBtn.classList.contains('h3csi-btn'), true);

    // Click Retry while focused: moves focus to dialogEl, enters loading state, and clears Retry button while in flight
    document.activeElement = retryBtn;
    retryBtn.click();
    assert.equal(document.activeElement, modal.dialogEl, 'activating focused Retry keeps focus inside dialogEl');
    assert.equal(modal.loading, true);
    assert.match(modal.emptyEl.textContent, /Loading boundary frames/);
    assert.equal(
      findAll(modal.emptyEl, (n) => n.tagName === 'BUTTON' && n.dataset?.action === 'retry-seam-frames').length,
      0,
      'Retry button is cleared while loading is in flight',
    );

    // Resolve retried frameLoader -> recovers to canvas with metrics
    releaseRetry();
    await new Promise((r) => setTimeout(r, 10));

    assert.equal(modal.loading, false);
    assert.equal(modal.loadError, '');
    assert.equal(modal.emptyEl.hidden, true);
    assert.equal(modal.canvasBoxEl.hidden, false);
    assert.equal(modal.metrics?.ok, true);
    assert.ok(putCalls.length >= 1, 'canvas redrew recovered boundary frames');
    assert.equal(attempt, 4, 'frameLoader re-ran for both A and B frames on retry');

    modal.close();
  } finally {
    document.createElement = origCreate;
  }
});

test('SeamInspectorModal omits Retry button when !resolved.ok (unrendered clips) and drops stale/post-close frameLoader results across refresh() and stepSeam()', async () => {
  setupDom();
  const state = model.parseState(JSON.stringify({
    version: 1,
    boxes: [
      { id: 'a', frames: 90, cut: true, prompt: 'A.' },
      { id: 'b', frames: 90, cut: false, prompt: 'B.' },
      { id: 'c', frames: 90, cut: false, prompt: 'C.' },
    ],
  }));
  const file = (filename) => ({ filename, type: 'output' });

  // 1) Unrendered seam (!resolved.ok) must NOT render inline Retry button
  {
    const unrenderedEditor = {
      state,
      selected: 1,
      stale: false,
      readOnly: [],
      status: {
        ok: true,
        boxes: [
          { id: 'a', status: 'pending' },
          { id: 'b', status: 'pending' },
          { id: 'c', status: 'pending' },
        ],
      },
      statusOf(b) { return this.status.boxes.find((x) => x.id === b?.id); },
      bridgeStatusOf: () => null,
      host: { viewUrl: (f) => `/view?filename=${f.filename}` },
    };
    const modal = new SeamInspectorModal(unrenderedEditor, {
      frameLoader: async () => { throw new Error('should not be called for unrendered clips'); },
    });
    await modal.open({ index: 1 });
    assert.equal(modal.resolved?.ok, false);
    assert.equal(modal.emptyEl.hidden, false);
    assert.equal(
      findAll(modal.emptyEl, (n) => n.tagName === 'BUTTON' && n.dataset?.action === 'retry-seam-frames').length,
      0,
      'unrendered seam (!resolved.ok) must not render a no-op Retry button',
    );
    modal.close({ restoreFocus: false });
  }

  // 2) Out-of-order resolution/rejection across stepSeam() & refresh(), plus closing mid-retry
  {
    const editor = {
      state,
      selected: 1,
      stale: false,
      readOnly: [],
      status: {
        ok: true,
        boxes: [
          { id: 'a', status: 'done', thumb: file('a_last.png') },
          { id: 'b', status: 'done', first_thumb: file('b_first.png'), thumb: file('b_last.png') },
          { id: 'c', status: 'done', first_thumb: file('c_first.png') },
        ],
      },
      statusOf(b) { return this.status.boxes.find((x) => x.id === b?.id); },
      bridgeStatusOf: () => null,
      host: { viewUrl: (f) => `/view?filename=${f.filename}` },
    };

    const pending = [];
    const modal = new SeamInspectorModal(editor, {
      frameLoader: (desc) => new Promise((resolve, reject) => {
        pending.push({ url: desc.imageUrl, resolve, reject });
      }),
    });

    // Open on seam 1 (Clip 1 -> Clip 2) — leaves 2 pending loads (a_last, b_first)
    const openPromise = modal.open({ index: 1 });
    assert.equal(pending.length, 2);
    assert.equal(modal.loading, true);

    // Immediately step to seam 2 (Clip 2 -> Clip 3) — starts 2 new loads (b_last, c_first)
    modal.stepSeam(1);
    assert.equal(pending.length, 4);
    assert.equal(modal.loading, true);

    // Resolve seam 2 first
    const seam2FrameA = makeSolidFrame(20, 12, [40, 50, 60]);
    const seam2FrameB = makeSolidFrame(20, 12, [42, 52, 62]);
    pending[2].resolve(seam2FrameA);
    pending[3].resolve(seam2FrameB);
    await new Promise((r) => setTimeout(r, 10));
    assert.equal(modal.loading, false);
    assert.equal(modal.frameA, seam2FrameA);
    assert.equal(modal.frameB, seam2FrameB);
    assert.equal(modal.loadError, '');

    // Late rejection from seam 1 must be dropped without overwriting seam 2's frames or setting loadError
    pending[0].reject(new Error('stale seam 1 decode error'));
    pending[1].reject(new Error('stale seam 1 decode error'));
    await openPromise;
    await new Promise((r) => setTimeout(r, 10));
    assert.equal(modal.frameA, seam2FrameA, 'stale seam 1 rejection must not clobber seam 2 frameA');
    assert.equal(modal.frameB, seam2FrameB, 'stale seam 1 rejection must not clobber seam 2 frameB');
    assert.equal(modal.loadError, '', 'stale seam 1 rejection must not set loadError');

    // Out-of-order refresh(): reqA resolves AFTER reqB starts and resolves
    const pRefreshA = modal.refresh();
    assert.equal(pending.length, 6);
    const pRefreshB = modal.refresh();
    assert.equal(pending.length, 8);
    const freshFrameA = makeSolidFrame(20, 12, [120, 130, 140]);
    const freshFrameB = makeSolidFrame(20, 12, [121, 131, 141]);
    pending[6].resolve(freshFrameA);
    pending[7].resolve(freshFrameB);
    await pRefreshB;
    assert.equal(modal.frameA, freshFrameA);
    assert.equal(modal.frameB, freshFrameB);

    pending[4].resolve(makeSolidFrame(20, 12, [1, 2, 3]));
    pending[5].resolve(makeSolidFrame(20, 12, [4, 5, 6]));
    await pRefreshA;
    assert.equal(modal.frameA, freshFrameA, 'older refresh resolve must not overwrite newer refresh frameA');
    assert.equal(modal.frameB, freshFrameB, 'older refresh resolve must not overwrite newer refresh frameB');

    // Close mid-retry: late resolution must be dropped and loading cleared
    const pRetry = modal.refresh();
    assert.equal(pending.length, 10);
    assert.equal(modal.loading, true);
    modal.close({ restoreFocus: false });
    assert.equal(modal.isOpen(), false);
    assert.equal(modal.loading, false, 'closing mid-retry clears loading');

    pending[8].resolve(makeSolidFrame(20, 12, [200, 200, 200]));
    pending[9].resolve(makeSolidFrame(20, 12, [201, 201, 201]));
    await pRetry;
    assert.equal(modal.frameA, null, 'late resolution after close must be dropped');
    assert.equal(modal.frameB, null, 'late resolution after close must be dropped');
    assert.equal(modal.loadError, '');
  }
});


