import test from 'node:test';
import assert from 'node:assert/strict';

import {
  normalizeCropX,
  clipCropX,
  setClipCropX,
  parseState,
  serialize,
  hasClipEdits,
} from '../../web/h3c_timeline_model.mjs?v=8d5e03757ae6';
import {
  VIEWER_GUIDE_MODES,
  SOCIAL_CROP_GUIDE_RATIOS,
  computeCropGuideRect,
  renderGuidesIntoSvg,
  StageViewportController,
} from '../../web/h3c_stage_viewport.mjs?v=19b6361a6830';

function createFakeSvgDoc() {
  const makeEl = (tag) => ({
    tagName: tag,
    attrs: {},
    children: [],
    setAttribute(k, v) { this.attrs[k] = String(v); },
    getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null; },
    removeAttribute(k) { delete this.attrs[k]; },
    replaceChildren(...nodes) { this.children = [...nodes]; },
  });
  return {
    createElementNS(_ns, tag) { return makeEl(tag); },
    makeEl,
  };
}

test('clip_edits crop_x normalization, serialization, and hasClipEdits (clip-edits-1)', () => {
  assert.equal(normalizeCropX(undefined), 0);
  assert.equal(normalizeCropX('not-a-number'), 0);
  assert.equal(normalizeCropX(-2.5), -1);
  assert.equal(normalizeCropX(3.0), 1);
  assert.equal(normalizeCropX(0.00001), 0);
  assert.equal(normalizeCropX(-0.34567), -0.3457);

  const state = parseState(JSON.stringify({boxes: [{id: 'b1', prompt: 'hello', frames: 85, seed: 42}]}));
  assert.equal(clipCropX(state.boxes[0]), 0);
  assert.equal(hasClipEdits(state), false);

  setClipCropX(state, 0, -0.5);
  assert.equal(clipCropX(state.boxes[0]), -0.5);
  assert.equal(hasClipEdits(state), true);

  const rawJson = serialize(state);
  const rawObj = JSON.parse(rawJson);
  assert.equal(rawObj.boxes[0].crop_x, -0.5);
  assert.ok(Array.isArray(rawObj.requires) && rawObj.requires.includes('clip-edits-1'));
  const parsed = parseState(rawJson);
  assert.equal(clipCropX(parsed.boxes[0]), -0.5);

  // Resetting to 0 removes crop_x and clears hasClipEdits
  setClipCropX(state, 0, 0);
  assert.equal(clipCropX(state.boxes[0]), 0);
  assert.equal('crop_x' in state.boxes[0], false);
  assert.equal(hasClipEdits(state), false);
  const cleanObj = JSON.parse(serialize(state));
  assert.equal('crop_x' in cleanObj.boxes[0], false);
  assert.ok(!Array.isArray(cleanObj.requires) || !cleanObj.requires.includes('clip-edits-1'));
});

test('computeCropGuideRect matches social aspect ratios and crop_x pan math', () => {
  assert.ok(VIEWER_GUIDE_MODES.includes('9:16'));
  assert.ok(VIEWER_GUIDE_MODES.includes('1:1'));
  assert.ok(VIEWER_GUIDE_MODES.includes('4:5'));
  assert.equal(SOCIAL_CROP_GUIDE_RATIOS['9:16'], 9 / 16);
  assert.equal(SOCIAL_CROP_GUIDE_RATIOS['1:1'], 1);
  assert.equal(SOCIAL_CROP_GUIDE_RATIOS['4:5'], 4 / 5);

  const rect = {left: 0, top: 0, width: 1280, height: 720};

  // 9:16 on 1280x720 -> cropH=720, cropW=405
  const left916 = computeCropGuideRect(rect, '9:16', -1);
  const center916 = computeCropGuideRect(rect, '9:16', 0);
  const right916 = computeCropGuideRect(rect, '9:16', 1);
  assert.equal(left916.height, 720);
  assert.equal(left916.width, 405);
  assert.equal(left916.left, 0);
  assert.equal(center916.left, (1280 - 405) / 2);
  assert.equal(right916.left, 1280 - 405);

  // 1:1 on 1280x720 -> cropW=720, cropH=720
  const center11 = computeCropGuideRect(rect, '1:1', 0);
  assert.equal(center11.width, 720);
  assert.equal(center11.height, 720);
  assert.equal(center11.left, 280);

  // 4:5 on 1280x720 -> cropW=576, cropH=720
  const center45 = computeCropGuideRect(rect, '4:5', 0);
  assert.equal(center45.width, 576);
  assert.equal(center45.height, 720);
  assert.equal(center45.left, 352);
});

test('renderGuidesIntoSvg draws matte and crop outline shifted by cropX', () => {
  const prevDoc = globalThis.document;
  const fakeDoc = createFakeSvgDoc();
  globalThis.document = fakeDoc;
  try {
    const svg = fakeDoc.makeEl('svg');
    const content = {left: 0, top: 0, width: 1280, height: 720};

    renderGuidesIntoSvg(svg, '9:16', 1280, 720, content, {cropX: -1});
    const cropLeft = svg.children.find((c) => c.attrs.class === 'h3csp-guide-crop');
    const mattesLeft = svg.children.filter((c) => c.attrs.class === 'h3csp-guide-matte');
    assert.ok(cropLeft, 'expected crop rect element');
    assert.equal(Number(cropLeft.attrs.x), 0);
    assert.equal(Number(cropLeft.attrs.width), 405);
    assert.equal(mattesLeft.length, 1, 'left-aligned crop should only have right matte');

    renderGuidesIntoSvg(svg, '9:16', 1280, 720, content, {cropX: 0});
    const cropCenter = svg.children.find((c) => c.attrs.class === 'h3csp-guide-crop');
    const mattesCenter = svg.children.filter((c) => c.attrs.class === 'h3csp-guide-matte');
    assert.equal(Number(cropCenter.attrs.x), 437.5);
    assert.equal(mattesCenter.length, 2, 'centered crop should have left and right mattes');
  } finally {
    globalThis.document = prevDoc;
  }
});

test('StageViewportController getCropGuideRect tracks dynamic getActiveCropX', () => {
  const prevDoc = globalThis.document;
  const makeNode = (tag) => ({
    tagName: tag,
    className: '',
    attrs: {},
    style: {},
    children: [],
    dataset: {},
    classList: {toggle() {}, add() {}, remove() {}, contains() { return false; }},
    setAttribute(k, v) { this.attrs[k] = String(v); },
    getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null; },
    removeAttribute(k) { delete this.attrs[k]; },
    append(...nodes) { this.children.push(...nodes); },
    appendChild(node) { this.children.push(node); return node; },
    replaceChildren(...nodes) { this.children = [...nodes]; },
    addEventListener() {},
    removeEventListener() {},
    remove() {},
    getBoundingClientRect() { return {left: 0, top: 0, width: 1280, height: 720}; },
  });
  globalThis.document = {
    head: makeNode('head'),
    createElement: makeNode,
    createElementNS: (_ns, tag) => makeNode(tag),
    getElementById: () => null,
    addEventListener() {},
    removeEventListener() {},
  };
  try {
    let activeCropX = -0.5;
    const ctrl = new StageViewportController({
      viewerGuide: '9:16',
      getActiveCropX: () => activeCropX,
      getContentRect: () => ({left: 0, top: 0, width: 1280, height: 720}),
    });
    const r1 = ctrl.getCropGuideRect();
    assert.ok(r1);
    assert.equal(r1.width, 405);
    assert.equal(r1.left, 0.25 * (1280 - 405));

    activeCropX = 0.5;
    const r2 = ctrl.getCropGuideRect();
    assert.equal(r2.left, 0.75 * (1280 - 405));
    ctrl.destroy();
  } finally {
    globalThis.document = prevDoc;
  }
});

test('SequencePlayer._activeCropX prioritizes _cropXOverride, then active playing segment cropX, then _getActiveCropX fallback', async () => {
  const {SequencePlayer} = await import('../../web/h3c_sequence_player.mjs?v=73e8deaff2f7');
  const fakePlayer = {
    _cropXOverride: null,
    _getActiveCropX: () => -0.8,
    _activeIndex: 0,
    playlist: {
      segments: [
        {boxId: 'b1', cropX: 0.45},
        {boxId: 'b2'}, // cropX omitted => 0
      ],
    },
  };
  const activeCropX = SequencePlayer.prototype._activeCropX;

  // 1. Playing segment 0 with cropX=0.45 wins over _getActiveCropX()=-0.8
  assert.equal(activeCropX.call(fakePlayer), 0.45);

  // 2. Playing segment 1 with omitted cropX returns 0 (does NOT leak selected clip's -0.8)
  fakePlayer._activeIndex = 1;
  assert.equal(activeCropX.call(fakePlayer), 0);

  // 3. When no segment is active (_activeIndex = -1), falls back to _getActiveCropX()
  fakePlayer._activeIndex = -1;
  assert.equal(activeCropX.call(fakePlayer), -0.8);

  // 4. Live _cropXOverride wins over both segment and callback
  fakePlayer._activeIndex = 0;
  fakePlayer._cropXOverride = -0.25;
  assert.equal(activeCropX.call(fakePlayer), -0.25);

  // 5. Clearing override restores active segment cropX
  fakePlayer._cropXOverride = null;
  assert.equal(activeCropX.call(fakePlayer), 0.45);
});
