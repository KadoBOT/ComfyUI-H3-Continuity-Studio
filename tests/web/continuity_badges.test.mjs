import test from 'node:test';
import assert from 'node:assert/strict';
import { findAll, installDom } from './fake_dom.mjs';
import {
  CONTINUITY_BADGES_STYLE_ID,
  CONTINUITY_THRESHOLDS,
  computeSparklineGeometry,
  createContinuityBadge,
  decorateJoinPillContinuity,
  evaluateTimelineContinuity,
  hideContinuityScorecard,
} from '../../web/h3c_continuity_badges.mjs';
import { Studio } from '../../web/h3c_studio.mjs';
import { TimelineEditor } from '../../web/h3c_timeline_editor.mjs';

function setupStudioDom() {
  installDom();
  const body = document.createElement('body');
  const docEl = document.createElement('html');
  document.body = body;
  document.documentElement = docEl;
  const proto = Object.getPrototypeOf(document.createElement('div'));
  Object.defineProperty(proto, 'isConnected', {
    configurable: true,
    get() {
      let cur = this;
      while (cur) {
        if (cur === document.body || cur === document.head) return true;
        cur = cur.parentNode;
      }
      return false;
    },
  });
  proto.getBoundingClientRect = () => ({ left: 0, top: 0, right: 1200, bottom: 700, width: 1200, height: 700 });
  proto.getClientRects = () => [proto.getBoundingClientRect()];
  proto.setCustomValidity ??= () => {};
  proto.checkValidity ??= () => true;
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', { get: () => ({ valid: true }) });
  proto.focus = function focus() { document.activeElement = this; };
  proto.blur = function blur() { if (document.activeElement === this) document.activeElement = null; };
  proto.insertBefore = function insertBefore(node, ref) {
    node.remove();
    const at = ref ? this.childNodes.indexOf(ref) : -1;
    if (at >= 0) this.childNodes.splice(at, 0, node);
    else this.childNodes.push(node);
    node.parentNode = this;
    return node;
  };
  proto.click = function click() {
    if (!this.disabled) {
      this.dispatchEvent({ type: 'click', target: this, bubbles: true, button: 0, preventDefault() {}, stopPropagation() {} });
    }
  };
  proto.matches = function matches(selector) {
    const tag = this.tagName?.toLowerCase() ?? '';
    return selector.split(',').some((raw) => {
      const s = raw.trim();
      if (!s) return false;
      let rest = s;
      const attrs = [];
      rest = rest.replace(/\[([^\]=]+)(?:=(?:"([^"]*)"|'([^']*)'|([^\]]*)))?\]/g, (_, name, v1, v2, v3) => {
        attrs.push([name.trim(), v1 ?? v2 ?? v3 ?? null]);
        return '';
      });
      const classes = [];
      rest = rest.replace(/\.([a-zA-Z0-9_-]+)/g, (_, cls) => {
        classes.push(cls);
        return '';
      });
      const wantTag = rest.trim().toLowerCase();
      if (wantTag && wantTag !== '*' && wantTag !== tag) return false;
      for (const cls of classes) {
        if (!this.classList?.contains(cls)) return false;
      }
      for (const [name, expected] of attrs) {
        const actual = this.getAttribute?.(name);
        if (actual == null) return false;
        if (expected !== null && actual !== expected) return false;
      }
      return Boolean(wantTag || classes.length || attrs.length);
    });
  };
  proto.closest = function closest(selector) {
    for (let cur = this; cur; cur = cur.parentNode) {
      if (cur.matches?.(selector)) return cur;
    }
    return null;
  };
  proto.querySelectorAll = function querySelectorAll(selector) {
    const parts = selector.split(',').map((p) => p.trim()).filter(Boolean);
    return findAll(this, (node) => node !== this && parts.some((p) => node.matches?.(p)));
  };
  proto.querySelector = function querySelector(selector) { return this.querySelectorAll(selector)[0] ?? null; };
  proto.scrollIntoView = function scrollIntoView() { this._scrolledIntoView = (this._scrolledIntoView ?? 0) + 1; };
  proto.pause ??= () => {};
  proto.play ??= () => Promise.resolve();
  proto.load ??= () => {};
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
  document.addEventListener = (type, fn, opts) => {
    const capture = typeof opts === 'boolean' ? opts : Boolean(opts?.capture);
    if (!docListeners.has(type)) docListeners.set(type, []);
    docListeners.get(type).push({ fn, capture });
  };
  document.removeEventListener = (type, fn, opts) => {
    const capture = typeof opts === 'boolean' ? opts : Boolean(opts?.capture);
    docListeners.set(
      type,
      (docListeners.get(type) ?? []).filter((entry) => !(entry.fn === fn && entry.capture === capture)),
    );
  };
  document.dispatchEvent = (event) => {
    const entries = [...(docListeners.get(event.type) ?? [])];
    for (const entry of entries.filter((e) => e.capture)) entry.fn(event);
    for (const entry of entries.filter((e) => !e.capture)) entry.fn(event);
    return true;
  };
  globalThis.window = globalThis;
  globalThis.addEventListener ??= () => {};
  globalThis.removeEventListener ??= () => {};
  globalThis.innerWidth = 1440;
  globalThis.innerHeight = 900;
  globalThis.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  globalThis.MutationObserver = class { observe() {} disconnect() {} };
  const store = new Map();
  globalThis.localStorage = {
    getItem: (k) => store.get(k) ?? null,
    setItem: (k, v) => store.set(k, String(v)),
  };
  globalThis.CustomEvent = class CustomEvent {
    constructor(type, init = {}) {
      this.type = type;
      this.bubbles = Boolean(init.bubbles);
      this.detail = init.detail;
      this.defaultPrevented = false;
    }
    preventDefault() { this.defaultPrevented = true; }
    stopPropagation() {}
  };
  globalThis.getComputedStyle = () => ({ getPropertyValue: () => '', paddingLeft: '0px', paddingRight: '0px' });
}

function createEditorHost(doc, status) {
  let editor = null;
  const editorHost = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(value) { this.text = value; },
    projectAttached: false,
    hasVideo: () => true,
    context: () => 39,
    connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
    viewUrl: (f) => (typeof f === 'string' ? f : f?.filename ? `/view?filename=${f.filename}` : '/view'),
    changed() { if (editor) editor.stale = false; },
    undoStep() {},
    async queue() {},
    story: () => ({}),
    storyBusy: () => false,
    runStoryCheck: async () => {},
    takes: async (boxId) => ({ box: boxId, in_use: '2026-12-25T10:00:00', takes: [] }),
    refresh: () => {},
  };
  editor = new TimelineEditor(editorHost);
  const vp = editor.expandedTimeline.viewportEl;
  vp.clientWidth = 1400;
  vp.scrollWidth = 1400;
  vp.scrollLeft = 0;
  editor.laneEl.scrollWidth = 900;
  editor.laneEl.scrollLeft = 0;
  if (status) editor.setStatus(status);
  const studioHost = {
    editor,
    savedBar: document.createElement('div'),
    watch: () => ({ running: false }),
    runningBox: () => null,
    titleOf: () => '',
    history: {
      canUndo: () => false,
      canRedo: () => false,
      undoLabel: () => '',
      redoLabel: () => '',
      entries: () => [],
      endGroup() {},
    },
  };
  return { editor, editorHost, studioHost };
}

test('evaluateTimelineContinuity keeps unrendered, unchecked, stale-check, and clean new_scene clips clutter-free', () => {
  const state = {
    version: 1,
    boxes: [
      { id: 'c1', frames: 85, cut: true, prompt: 'Scene 1 root' },
      { id: 'c2', frames: 85, cut: false, prompt: 'Unrendered continuation' },
      { id: 'c3', frames: 85, cut: false, prompt: 'Rendered unchecked' },
      { id: 'c4', frames: 85, cut: false, prompt: 'Stale check render' },
      { id: 'c5', frames: 85, cut: true, new_scene: true, prompt: 'Scene 2 clean start' },
    ],
  };
  const status = {
    ok: true,
    boxes: [
      { id: 'c1', status: 'done', video: { file: 'c1.mp4', frames: 85, fps: 24 } },
      { id: 'c2', status: 'pending' },
      { id: 'c3', status: 'done', video: { file: 'c3.mp4', frames: 85, fps: 24 } },
      { id: 'c4', status: 'done', video: { file: 'c4.mp4', frames: 85, fps: 24 }, check: { stale: true } },
      {
        id: 'c5',
        status: 'done',
        video: { file: 'c5.mp4', frames: 85, fps: 24 },
        check: { checked: '2026-12-25T12:00:00', problems: [], continuity: { vignette: 0.03, crackle: 0.001, warnings: [] } },
      },
    ],
  };

  const reports = evaluateTimelineContinuity(state, status);
  assert.equal(reports.length, 5);
  assert.equal(reports[0].seamHealth.level, 'none');
  assert.equal(reports[0].seamHealth.visible, false);
  assert.equal(reports[0].showBadge, false, 'Unchecked scene root has zero badge clutter');

  assert.equal(reports[1].seamHealth.level, 'neutral');
  assert.equal(reports[1].seamHealth.visible, false);
  assert.equal(reports[1].showBadge, false, 'Unrendered clip hides badge');

  assert.equal(reports[2].seamHealth.level, 'neutral');
  assert.equal(reports[2].seamHealth.visible, false, 'Rendered but unchecked clip is never falsely green');
  assert.equal(reports[2].showBadge, false);

  assert.equal(reports[3].seamHealth.level, 'neutral');
  assert.equal(reports[3].checkStale, true);
  assert.equal(reports[3].showBadge, false, 'Stale check from old take stays hidden');

  // Clean new_scene start: seam dot stays neutral/hidden, while checked scene root gets its clean sparkline badge
  assert.equal(reports[4].joinKind, 'new_scene');
  assert.equal(reports[4].seamHealth.level, 'neutral');
  assert.equal(reports[4].seamHealth.visible, false);
  assert.equal(reports[4].showBadge, true);
  assert.equal(reports[4].badgeLevel, 'green');
  assert.equal(reports[4].sceneNumber, 2);
  assert.equal(reports[4].posInScene, 0);
});

test('evaluateTimelineContinuity classifies green, amber (exposure/drift/vignette/freeze/tail), and red (stale/reset/pop/join) accurately', () => {
  const state = {
    version: 1,
    boxes: [
      { id: 'c1', frames: 85, cut: true, prompt: 'Establish kitchen' },
      { id: 'c2', frames: 85, cut: false, prompt: 'Clean continuation' },
      { id: 'c3', frames: 85, cut: false, prompt: 'Mild exposure + drift + vignette' },
      { id: 'c4', frames: 85, cut: true, prompt: 'Same-scene cut with tail_changed' },
      { id: 'c5', frames: 85, cut: false, prompt: 'Stale continuation' },
      { id: 'c6', frames: 85, cut: false, prompt: 'Post-guide reset + localized pop' },
      { id: 'c7', frames: 85, cut: true, prompt: 'Vision join problem' },
    ],
  };

  const status = {
    ok: true,
    boxes: [
      {
        id: 'c1',
        status: 'done',
        video: { file: 'c1.mp4', frames: 85, fps: 24 },
        check: { checked: '2026-12-25T12:00:00', problems: [], continuity: { vignette: 0.04, crackle: 0.0012, warnings: [] } },
      },
      {
        id: 'c2',
        status: 'done',
        video: { file: 'c2.mp4', frames: 85, fps: 24 },
        check: {
          checked: '2026-12-25T12:01:00',
          problems: [],
          drift: { box: 'c1', words: '', texture: [1.02, 1.0, 0.99] },
          continuity: {
            previous_box: 'c1',
            adjacent_luma_step: 0.6,
            adjacent_color_step: 1.4,
            vignette: 0.05,
            vignette_step: 0.01,
            crackle: 0.0015,
            contrast_drop_ratio: 0.97,
            seam_freeze: { frozen: false },
            speed_ratio: { ratio: 1.05, flagged: false },
            warnings: [],
          },
        },
      },
      {
        id: 'c3',
        status: 'done',
        video: { file: 'c3.mp4', frames: 85, fps: 24 },
        check: {
          checked: '2026-12-25T12:02:00',
          problems: [],
          drift: { box: 'c1', words: 'warmer and 12% darker', delta_e: 8.6, texture: [1.32, 1.05, 1.0] },
          continuity: {
            previous_box: 'c2',
            adjacent_luma_step: -5.4,
            vignette: 0.19,
            vignette_step: 0.09,
            crackle: 0.0074,
            crackle_ratio: 1.85,
            contrast_drop_ratio: 0.64,
            seam_freeze: { frozen: true },
            speed_ratio: { ratio: 2.35, flagged: true },
            warnings: ['exposure jumped 5.4 L* darker from box 2'],
          },
        },
      },
      {
        id: 'c4',
        status: 'done',
        video: { file: 'c4.mp4', frames: 85, fps: 24 },
        seam_warnings: [{ kind: 'tail_changed', message: "Box 3's closing footage changed." }],
      },
      {
        id: 'c5',
        status: 'outdated',
        video: { file: 'c5.mp4', frames: 85, fps: 24 },
        seam_warnings: [{ kind: 'stale_continuation', overlap_mad: 0.142, message: 'Carried overlap mismatch.' }],
      },
      {
        id: 'c6',
        status: 'done',
        video: { file: 'c6.mp4', frames: 85, fps: 24 },
        check: {
          checked: '2026-12-25T12:05:00',
          problems: [],
          continuity: {
            previous_box: 'c5',
            adjacent_luma_step: -1.1,
            post_guide_reset: true,
            post_reset_frame: 1,
            post_seam_jump_ratio: 15.3,
            localized_pop: true,
            pop_cell: [8, 4],
            localized_pop_ratio: 6.4,
            warnings: [],
          },
        },
      },
      {
        id: 'c7',
        status: 'done',
        video: { file: 'c7.mp4', frames: 85, fps: 24 },
        check: {
          checked: '2026-12-25T12:06:00',
          problems: [{ about: 'join', what: 'A stranger appears mid-room without an entrance.', shot: 1 }],
          continuity: { previous_box: 'c6', adjacent_luma_step: 0.3, vignette: 0.04, crackle: 0.001, warnings: [] },
        },
      },
    ],
  };

  const reports = evaluateTimelineContinuity(state, status);

  // c2: verified clean green
  assert.equal(reports[1].seamHealth.level, 'green');
  assert.equal(reports[1].seamHealth.visible, true);
  assert.equal(reports[1].badgeLevel, 'green');
  assert.equal(reports[1].shortReadout, 'Δ+0.6');
  assert.match(reports[1].scorecard.titleText, /Seam Status: Continue from Clip 1 · Verified clean continuity/);
  assert.match(reports[1].scorecard.titleText, /Brightness shift: \+0\.6 L\*/);
  assert.match(reports[1].scorecard.titleText, /Contrast Ratio: 0\.97x \(stable\)/);
  assert.match(reports[1].scorecard.titleText, /Vignette: 5%/);

  // c3: amber mild warnings + rich scorecard metrics
  assert.equal(reports[2].seamHealth.level, 'amber');
  assert.equal(reports[2].badgeLevel, 'amber');
  assert.equal(reports[2].cumulativeLuma, -4.8, '0.6 + (-5.4) = -4.8 cumulative scene L*');
  assert.match(reports[2].scorecard.titleText, /Brightness shift: -5\.4 L\* \(jump\) · scene Σ -4\.8 L\*/);
  assert.match(reports[2].scorecard.titleText, /Drift: ΔE 8\.6 · warmer and 12% darker/);
  assert.match(reports[2].scorecard.titleText, /Contrast Ratio: 0\.64x \(-36% flash\)/);
  assert.match(reports[2].scorecard.titleText, /Vignette: 19% \(\+9% step\) · dark corners/);
  assert.match(reports[2].scorecard.titleText, /Crackle: 0\.0074 · 1\.85x/);
  assert.match(reports[2].scorecard.titleText, /Motion Speed: 2\.35x/);

  // c4: soft seam_warnings (tail_changed) even without Story Check -> amber
  assert.equal(reports[3].seamHealth.level, 'amber');
  assert.equal(reports[3].shortReadout, 'Tail');

  // c5: stale_continuation -> red with overlap MAD
  assert.equal(reports[4].seamHealth.level, 'red');
  assert.equal(reports[4].shortReadout, 'Stale');
  assert.match(reports[4].scorecard.titleText, /Stale continuation \(MAD 0\.142\)/);

  // c6: post_guide_reset & localized_pop -> red
  assert.equal(reports[5].seamHealth.level, 'red');
  assert.equal(reports[5].shortReadout, 'Reset');
  assert.match(reports[5].scorecard.titleText, /Post-guide camera reset at \+1f \(15\.3x\)/);
  assert.match(reports[5].scorecard.titleText, /Localized subject pop-in at cell \(8, 4\) \(6\.4x\)/);

  // c7: explicit Vision join problem -> red
  assert.equal(reports[6].seamHealth.level, 'red');
  assert.equal(reports[6].shortReadout, 'Join!');
  assert.match(reports[6].scorecard.titleText, /A stranger appears mid-room without an entrance\./);

  // When editor.stale === true, pre-edit alarms are suppressed until status catches up
  const staleReports = evaluateTimelineContinuity(state, status, { stale: true });
  assert.ok(staleReports.every((r) => !r.showBadge && !r.seamHealth.visible));
});

test('multi-track & multi-scene sparkline trajectories isolate tracks and reset at new_scene boundaries', () => {
  const state = {
    version: 1,
    tracks: [
      { id: 'v1', type: 'video', name: 'Track 1' },
      { id: 'v2', type: 'video', name: 'Track 2' },
    ],
    boxes: [
      { id: 'a1', track: 'v1', start: 0, frames: 68, cut: true, prompt: 'V1 S1 C1' },
      { id: 'a2', track: 'v1', start: 68, frames: 68, cut: false, prompt: 'V1 S1 C2' },
      { id: 'a3', track: 'v1', start: 136, frames: 68, cut: true, new_scene: true, prompt: 'V1 S2 C1' },
      { id: 'a4', track: 'v1', start: 204, frames: 68, cut: false, prompt: 'V1 S2 C2' },
      { id: 'b1', track: 'v2', start: 34, frames: 68, cut: true, prompt: 'V2 S3 C1' },
      { id: 'b2', track: 'v2', start: 102, frames: 68, cut: false, prompt: 'V2 S3 C2' },
    ],
  };
  const status = {
    ok: true,
    boxes: [
      { id: 'a1', status: 'done', video: { file: 'a1.mp4', frames: 68, fps: 24 } },
      { id: 'a2', status: 'done', video: { file: 'a2.mp4', frames: 68, fps: 24 }, check: { checked: '2026-12-25T12:00:00', problems: [], continuity: { adjacent_luma_step: -6.0, warnings: ['jump'] } } },
      { id: 'a3', status: 'done', video: { file: 'a3.mp4', frames: 68, fps: 24 } },
      { id: 'a4', status: 'done', video: { file: 'a4.mp4', frames: 68, fps: 24 }, check: { checked: '2026-12-25T12:00:00', problems: [], continuity: { adjacent_luma_step: 2.5, warnings: [] } } },
      { id: 'b1', status: 'done', video: { file: 'b1.mp4', frames: 68, fps: 24 } },
      { id: 'b2', status: 'done', video: { file: 'b2.mp4', frames: 68, fps: 24 }, check: { checked: '2026-12-25T12:00:00', problems: [], continuity: { adjacent_luma_step: 4.0, warnings: [] } } },
    ],
  };

  const reports = evaluateTimelineContinuity(state, status);
  // Scene 1 on V1: [0, -6]
  assert.deepEqual(reports[0].sparkline.lumaValues, [0, -6]);
  assert.equal(reports[0].showBadge, true, 'Rendered scene root of a checked multi-clip scene shows baseline sparkline');
  // Scene 2 on V1 resets baseline to 0 at new_scene a3: [0, 2.5]
  assert.deepEqual(reports[2].sparkline.lumaValues, [0, 2.5]);
  assert.deepEqual(reports[3].sparkline.lumaValues, [0, 2.5]);
  assert.equal(reports[3].seamHealth.level, 'green');
  // Track V2 first clip b1 has no incoming seam even though its index is 4
  assert.equal(reports[4].prevIndex, null);
  assert.equal(reports[4].seamHealth.level, 'none');
  assert.deepEqual(reports[5].sparkline.lumaValues, [0, 4]);
  assert.equal(reports[5].prevIndex, 4);
});

test('computeSparklineGeometry maps positive/negative L* deflection, clamps extremes, and handles 1-clip scenes', () => {
  const multi = computeSparklineGeometry(
    { lumaValues: [0, 6, -6, 30], driftValues: [0, 2, 9, 4], activeIndex: 2, hasDriftCurve: true },
    { width: 26, height: 11 },
  );
  const pts = multi.lumaPoints.split(' ').map((pair) => pair.split(',').map(Number));
  assert.equal(pts.length, 4);
  assert.equal(pts[0][1], multi.midY, '0 L* sits on midline');
  assert.ok(pts[1][1] < multi.midY, '+6 L* deflects above midline');
  assert.ok(pts[2][1] > multi.midY, '-6 L* deflects below midline');
  assert.ok(pts[3][1] >= 1.5 && pts[3][1] < pts[1][1], '+30 L* clamps cleanly inside top padding');
  assert.equal(multi.cursor.cx, pts[2][0]);
  assert.equal(multi.cursor.cy, pts[2][1]);
  assert.ok(multi.safeBand.height > 0 && multi.safeBand.height < multi.height);
  assert.ok(
    CONTINUITY_THRESHOLDS.LIGHTNESS_STEP < CONTINUITY_THRESHOLDS.SPARKLINE_FULL_SCALE_LUMA,
    'Safe band sits inside full scale',
  );

  const single = computeSparklineGeometry({ lumaValues: [0], driftValues: [0], activeIndex: 0 }, { width: 24, height: 10 });
  const singlePts = single.lumaPoints.split(' ');
  assert.equal(singlePts.length, 2, '1-clip scene draws non-degenerate horizontal baseline segment');
});

test('DOM builders keep XSS-safe text, preserve Join Pill textContent, and render real-browser hover scorecard portal', () => {
  setupStudioDom();
  const xssPayload = '<img src=x onerror=alert(1)>';
  const state = {
    version: 1,
    boxes: [
      { id: 'c1', frames: 85, cut: true, prompt: 'One' },
      { id: 'c2', frames: 85, cut: false, prompt: 'Two' },
    ],
  };
  const status = {
    ok: true,
    boxes: [
      { id: 'c1', status: 'done', video: { file: 'c1.mp4', frames: 85, fps: 24 } },
      {
        id: 'c2',
        status: 'done',
        video: { file: 'c2.mp4', frames: 85, fps: 24 },
        check: {
          checked: '2026-12-25T12:00:00',
          problems: [{ about: 'join', what: xssPayload, shot: 1 }],
          drift: { box: 'c1', words: xssPayload },
          continuity: { adjacent_luma_step: -5.0, warnings: [] },
        },
      },
    ],
  };
  const reports = evaluateTimelineContinuity(state, status);

  // Join pill decoration keeps exact label textContent ("Extend") while adding .h3chb-seam-dot
  const joinPill = document.createElement('button');
  joinPill.className = 'h3cet-join-pill kind-continue';
  joinPill.title = 'Join into Clip 2: Extend';
  const joinDot = document.createElement('span');
  joinDot.className = 'h3cet-join-dot';
  const joinText = document.createElement('span');
  joinText.textContent = 'Extend';
  joinPill.append(joinDot, joinText);
  decorateJoinPillContinuity(joinPill, reports[1]);
  assert.equal(joinPill.textContent, 'Extend', 'Seam health dot never pollutes Join Pill textContent');
  assert.equal(joinPill.dataset.seamHealth, 'red');
  assert.ok(joinPill.querySelector('.h3chb-seam-dot.is-red'));

  // Sparkline pill + real-browser bounding rect hover scorecard test
  const badge = createContinuityBadge(reports[1], { variant: 'expanded' });
  document.body.append(badge);
  badge.getBoundingClientRect = () => ({ left: 200, top: 240, right: 248, bottom: 256, width: 48, height: 16 });

  const savedTitle = badge.title;
  assert.ok(savedTitle.includes(xssPayload));
  assert.equal(findAll(badge, (n) => n.tagName === 'IMG').length, 0, 'Zero XSS HTML injection inside badge');

  badge.dispatchEvent({ type: 'pointerenter', bubbles: false });
  const portal = document.body.querySelector('.h3chb-scorecard');
  assert.ok(portal && !portal.hidden, 'Hovering badge opens floating Continuity Scorecard portal on document.body');
  assert.equal(badge.getAttribute('title'), null, 'Native title is stashed while custom hover scorecard is open');
  assert.equal(findAll(portal, (n) => n.tagName === 'IMG').length, 0, 'Zero XSS HTML injection inside scorecard portal');
  assert.ok(portal.textContent.includes(xssPayload), 'XSS string rendered safely as literal text');

  badge.dispatchEvent({ type: 'pointerleave', bubbles: false });
  assert.equal(portal.hidden, true, 'Leaving badge hides scorecard portal');
  assert.equal(badge.title, savedTitle, 'Native accessible title is restored on pointerleave');

  // Verify capture-phase dismissal on scroll, wheel, pointerdown, and Escape keydown so portal is never orphaned
  for (const dismissEvent of [
    { type: 'scroll' },
    { type: 'wheel' },
    { type: 'pointerdown' },
    { type: 'keydown', key: 'Escape', code: 'Escape' },
  ]) {
    badge.dispatchEvent({ type: 'pointerenter', bubbles: false });
    assert.equal(portal.hidden, false, `Portal opens before ${dismissEvent.type}`);
    document.dispatchEvent(dismissEvent);
    assert.equal(portal.hidden, true, `Capture-phase ${dismissEvent.type} immediately hides floating scorecard portal`);
    assert.equal(badge.title, savedTitle, `Capture-phase ${dismissEvent.type} restores stashed native title`);
  }
  hideContinuityScorecard();
});

test('Compact Timeline mounts sparkline badges with zero status-poll DOM replacement churn and navigates to CheckPanel', () => {
  setupStudioDom();
  const doc = {
    version: 1,
    boxes: [
      { id: 'c1', frames: 85, cut: true, prompt: 'Establish' },
      {
        id: 'c2',
        frames: 85,
        cut: false,
        prompt: 'Continue',
        layers: [{ id: 'c2_alt', prompt: 'Alt angle' }],
      },
    ],
  };
  const initialStatus = {
    ok: true,
    boxes: [
      { id: 'c1', status: 'done', thumb: 'c1.png', video: { file: 'c1.mp4', frames: 85, fps: 24 } },
      {
        id: 'c2',
        status: 'done',
        thumb: 'c2.png',
        video: { file: 'c2.mp4', frames: 85, fps: 24 },
        check: {
          checked: '2026-12-25T12:00:00',
          problems: [],
          drift: { box: 'c1', words: '' },
          continuity: { adjacent_luma_step: 0.4, contrast_drop_ratio: 0.96, vignette: 0.03, warnings: [] },
        },
      },
    ],
  };

  const { editor } = createEditorHost(doc, initialStatus);
  document.body.append(editor.root);

  // Verify BridgePanel (#h3cb-style) and ContinuityBadges (#h3c-continuity-badges-style) both coexist in document.head
  const bridgesStyle = document.getElementById('h3cb-style');
  const badgesStyle = document.getElementById(CONTINUITY_BADGES_STYLE_ID);
  assert.ok(bridgesStyle, 'BridgePanel stylesheet (#h3cb-style) is injected');
  assert.ok(badgesStyle, 'ContinuityBadges stylesheet (#h3c-continuity-badges-style) is injected without collision');
  assert.notEqual(bridgesStyle, badgesStyle);
  assert.match(bridgesStyle.textContent, /\.h3cb-root\b/, 'BridgePanel CSS retains .h3cb-root rules');
  assert.match(badgesStyle.textContent, /\.h3chb-pill\b/, 'ContinuityBadges CSS injects .h3chb-pill rules');
  assert.match(badgesStyle.textContent, /\.h3chb-seam-dot\b/, 'ContinuityBadges CSS injects .h3chb-seam-dot rules');
  assert.match(badgesStyle.textContent, /\.h3chb-scorecard\b/, 'ContinuityBadges CSS injects .h3chb-scorecard rules');

  const pagesShown = [];
  editor.root.addEventListener('h3c-show-page', (e) => pagesShown.push(e.detail?.page));

  const compactBadges = findAll(editor.trackEl, (n) => n.classList?.contains?.('h3chb-pill'));
  assert.equal(compactBadges.length, 2, 'Scene root + checked Clip 2 both mount compact sparkline badges');
  const c2Badge = compactBadges[1];
  assert.equal(c2Badge.dataset.continuityHealth, 'green');
  assert.equal(c2Badge.dataset.seamHealth, 'green');
  assert.ok(c2Badge.querySelector('svg.h3chb-spark'), 'Contains inline SVG sparkline');

  // Updating continuity telemetry in-place via setStatus patches attributes without replacing .h3ct-box DOM nodes!
  const replacedBefore = editor.trackEl.replaced ?? 0;
  editor.setStatus({
    ok: true,
    boxes: [
      initialStatus.boxes[0],
      {
        ...initialStatus.boxes[1],
        check: {
          checked: '2026-12-25T12:05:00',
          problems: [],
          drift: { box: 'c1', words: '14% darker' },
          continuity: { adjacent_luma_step: -6.2, contrast_drop_ratio: 0.66, vignette: 0.17, warnings: ['exposure jumped'] },
        },
      },
    ],
  });
  assert.equal(editor.trackEl.replaced ?? 0, replacedBefore, 'Zero .h3ct-box node replacement churn on telemetry update');
  const updatedC2Badge = findAll(editor.trackEl, (n) => n.classList?.contains?.('h3chb-pill'))[1];
  assert.equal(updatedC2Badge.dataset.continuityHealth, 'amber');
  assert.equal(updatedC2Badge.querySelector('.h3chb-readout').textContent, 'Δ-6.2');

  // Verify live hover scorecard portal after in-place replaceChanged patch reads the NEW -6.2 L* payload, not stale +0.4 L*
  updatedC2Badge.getBoundingClientRect = () => ({ left: 180, top: 220, right: 230, bottom: 236, width: 50, height: 16 });
  updatedC2Badge.dispatchEvent({ type: 'pointerenter', bubbles: false });
  const portal = document.body.querySelector('.h3chb-scorecard');
  assert.ok(portal && !portal.hidden);
  assert.match(portal.textContent, /-6\.2 L\*/, 'Patched badge hover portal shows updated -6.2 L* scorecard');
  assert.doesNotMatch(portal.textContent, /\+0\.4 L\*/);
  updatedC2Badge.dispatchEvent({ type: 'pointerleave', bubbles: false });

  // Pick secondary layer on Clip 2 and stay on 'prompt' tab, then click Clip 2's continuity badge:
  editor.select(1);
  editor.pick('c2_alt');
  assert.equal(editor.picked, 'c2_alt');
  editor.select(0);
  editor.setTab('prompt');
  updatedC2Badge.click();

  assert.equal(editor.selected, 1, 'Clicking Clip 2 badge selects Clip 2');
  assert.equal(editor.picked, null, 'Clears any secondary layer selection');
  assert.equal(editor.activeTab, 'takes', 'Switches inspector to Takes & Continuity check tab');
  assert.equal(editor.continuityDetails.open, true, 'Opens Continuity check SwitchSection');
  assert.deepEqual(pagesShown, ['box'], 'Dispatches h3c-show-page { page: "box" } for Studio inspector');
});

test('Expanded Timeline mounts Join Pill Seam Health Dots + Card Header Sparklines and clicking jumps to CheckPanel', () => {
  setupStudioDom();
  const doc = {
    version: 1,
    boxes: [
      { id: 'c1', frames: 85, cut: true, prompt: 'Scene 1 open' },
      { id: 'c2', frames: 85, cut: false, prompt: 'Scene 1 extend' },
      { id: 'c3', frames: 85, cut: true, prompt: 'Scene 1 cut' },
      { id: 'c4', frames: 85, cut: true, new_scene: true, prompt: 'Scene 2 clean start' },
    ],
  };
  const status = {
    ok: true,
    boxes: [
      { id: 'c1', status: 'done', thumb: 'c1.png', video: { file: 'c1.mp4', frames: 85, fps: 24 } },
      {
        id: 'c2',
        status: 'done',
        thumb: 'c2.png',
        video: { file: 'c2.mp4', frames: 85, fps: 24 },
        check: {
          checked: '2026-12-25T12:00:00',
          problems: [],
          drift: { box: 'c1', words: '' },
          continuity: { adjacent_luma_step: 0.5, contrast_drop_ratio: 0.99, vignette: 0.02, warnings: [] },
        },
      },
      {
        id: 'c3',
        status: 'outdated',
        thumb: 'c3.png',
        video: { file: 'c3.mp4', frames: 85, fps: 24 },
        seam_warnings: [{ kind: 'stale_continuation', overlap_mad: 0.19, message: 'Stale carry.' }],
      },
      {
        id: 'c4',
        status: 'done',
        thumb: 'c4.png',
        video: { file: 'c4.mp4', frames: 85, fps: 24 },
        check: {
          checked: '2026-12-25T12:03:00',
          problems: [],
          continuity: { vignette: 0.03, crackle: 0.001, warnings: [] },
        },
      },
    ],
  };

  const { editor, studioHost } = createEditorHost(doc, status);
  const studio = new Studio();
  document.body.append(studio.root);
  studio.host = studioHost;
  studio.borrow();
  studio.setTimelineExpanded(true);

  const et = editor.expandedTimeline;
  assert.equal(et.active, true);

  // Check Join Pills: c2 = green dot, c3 = red dot, c4 (new_scene clean start) = neutral (no extra dot, exact text)
  const pillC2 = et._seamJoinPills.get('c2');
  const pillC3 = et._seamJoinPills.get('c3');
  const pillC4 = et._seamJoinPills.get('c4');
  assert.equal(pillC2.dataset.seamHealth, 'green');
  assert.ok(pillC2.querySelector('.h3chb-seam-dot.is-green'));
  assert.equal(pillC2.textContent, 'Extend');

  assert.equal(pillC3.dataset.seamHealth, 'red');
  assert.ok(pillC3.querySelector('.h3chb-seam-dot.is-red'));
  assert.equal(pillC3.textContent, 'Cut');

  assert.equal(pillC4.dataset.seamHealth, 'neutral');
  assert.equal(pillC4.querySelector('.h3chb-seam-dot'), null, 'Clean new_scene join pill stays clutter-free');
  assert.equal(pillC4.textContent, 'New scene');

  // Identical status poll hits _videoStructKey fast-path without replacing card DOM
  const cardBefore = et._videoNodes.get('c2').card;
  editor.setStatus(structuredClone(status));
  assert.equal(et._videoNodes.get('c2').card, cardBefore, 'Zero ExpandedTimeline card DOM churn on unchanged status poll');

  // Clicking Clip 2's header sparkline pill minimizes Expanded Timeline and opens Clip 2's Continuity check in Studio
  const c2HeaderBadge = et._videoNodes.get('c2').card.querySelector('.h3chb-pill.is-expanded');
  assert.ok(c2HeaderBadge, 'Expanded clip card header mounts .h3cb-pill.is-expanded');
  c2HeaderBadge.click();

  assert.equal(et.active, false, 'Clicking Expanded continuity badge exits Expanded Timeline into Inspector');
  assert.equal(editor.selected, 1, 'Selects Clip 2');
  assert.equal(editor.activeTab, 'takes', 'Activates Takes & Continuity check tab');
  assert.equal(editor.continuityDetails.open, true, 'Continuity check section is open');
  assert.equal(editor.checks.root.hidden, false, 'CheckPanel is visible for Clip 2');
});

test('Expanded Timeline supports bridged joins, multi-track join pills, severe quantitative red breaks, and narrow .is-tight cards', () => {
  setupStudioDom();
  const doc = {
    version: 1,
    tracks: [
      { id: 'v1', type: 'video', name: 'V1' },
      { id: 'v2', type: 'video', name: 'V2' },
    ],
    bridges: [
      { before: 'c1', mode: 'insert', frames: 22, prompt: 'Whip pan bridge' },
    ],
    boxes: [
      { id: 'c1', track: 'v1', start: 0, frames: 85, cut: true, prompt: 'V1 Clip 1' },
      { id: 'c2', track: 'v1', start: 85, frames: 40, cut: true, prompt: 'V1 Clip 2 bridged' },
      { id: 'c3', track: 'v2', start: 17, frames: 85, cut: true, prompt: 'V2 Clip 1' },
      { id: 'c4', track: 'v2', start: 102, frames: 85, cut: false, prompt: 'V2 Clip 2 severe break' },
    ],
  };
  const status = {
    ok: true,
    boxes: [
      { id: 'c1', status: 'done', video: { file: 'c1.mp4', frames: 85, fps: 24 } },
      {
        id: 'c2',
        status: 'done',
        video: { file: 'c2.mp4', frames: 40, fps: 24 },
        check: {
          checked: '2026-12-25T12:00:00',
          problems: [],
          continuity: { adjacent_luma_step: 1.2, vignette: 0.03, warnings: [] },
        },
      },
      { id: 'c3', status: 'done', video: { file: 'c3.mp4', frames: 85, fps: 24 } },
      {
        id: 'c4',
        status: 'done',
        video: { file: 'c4.mp4', frames: 85, fps: 24 },
        check: {
          checked: '2026-12-25T12:01:00',
          problems: null,
          continuity: { adjacent_luma_step: -14.8, contrast_drop_ratio: 0.49, warnings: ['exposure jumped 14.8 L* darker'] },
        },
      },
    ],
  };

  const { editor, studioHost } = createEditorHost(doc, status);
  const studio = new Studio();
  document.body.append(studio.root);
  studio.host = studioHost;
  studio.borrow();
  studio.setTimelineExpanded(true);

  const et = editor.expandedTimeline;
  assert.equal(et._seamJoinPills.get('c2')?.dataset.seamHealth, 'green');
  assert.equal(et._seamJoinPills.get('c4')?.dataset.seamHealth, 'red', 'Severe >=12 L* / <0.55 contrast break is red even without Vision LLM');
  assert.equal(et._seamJoinPills.has('c3'), false, 'First clip on V2 has no incoming join pill');

  // Verify narrow badge .is-tight still keeps identical 3-child DOM shape ([dot, svg, readout])
  const reports = evaluateTimelineContinuity(editor.state, status);
  const wideBadge = createContinuityBadge(reports[1], { variant: 'compact', compact: false });
  const tightBadge = createContinuityBadge(reports[1], { variant: 'compact', compact: true });
  assert.equal(tightBadge.classList.contains('is-tight'), true);
  assert.equal(wideBadge.childNodes.length, tightBadge.childNodes.length);
  assert.equal(wideBadge.querySelector('svg').childNodes.length, tightBadge.querySelector('svg').childNodes.length);

  // Also verify multi-track Compact Timeline (.h3ct-independent -> TrackEditor.rows .h3ct-track-clip) mounts badges
  // and keeps them across lane expand/collapse without needing ExpandedTimeline open:
  studio.setTimelineExpanded(false);
  editor.trackEditor.expanded = true;
  editor.trackEditor.render(editor.trackEditor.span);
  const trackBadges = findAll(editor.trackEditor.rows, (n) => n.classList?.contains?.('h3chb-pill'));
  const c4TrackBadges = trackBadges.filter((n) => n.dataset?.continuityBadge === 'c4');
  assert.ok(c4TrackBadges.length >= 1, 'Multi-track Compact Timeline (.h3ct-track-clip) mounts continuity sparkline badge');
  assert.equal(c4TrackBadges[0].dataset.continuityHealth, 'red');
  editor.setTab('prompt');
  c4TrackBadges[0].click();
  assert.equal(editor.selected, 3, 'Clicking multi-track Compact badge selects Clip 4 on V2');
  assert.equal(editor.trackEditor.selectedTrack, 'v2', 'Syncs TrackEditor.selectedTrack to clicked clip track');
  assert.equal(editor.activeTab, 'takes', 'Opens Takes & Continuity check tab');

  // Verify Spacebar keydown on Expanded badge triggers CheckPanel navigation rather than bubbling to card playback
  studio.setTimelineExpanded(true);
  editor.select(0);
  editor.setTab('prompt');
  const c2ExpandedBadge = et._videoNodes.get('c2').card.querySelector('.h3chb-pill.is-expanded');
  c2ExpandedBadge.dispatchEvent({
    type: 'keydown',
    key: ' ',
    code: 'Space',
    bubbles: true,
    preventDefault() {},
    stopPropagation() {},
  });
  assert.equal(et.active, false, 'Space key on focused Expanded badge navigates to CheckPanel instead of card playback');
  assert.equal(editor.selected, 1);
  assert.equal(editor.activeTab, 'takes');
});

test('decorateJoinPillContinuity recolors existing .h3cet-join-dot in place (zero duplicate dots) and evaluateTimelineContinuity skips #533 disabled clips', () => {
  setupStudioDom();
  const state = {
    version: 1,
    boxes: [
      { id: 'c1', frames: 85, cut: true, prompt: 'Establish' },
      { id: 'c2', frames: 85, cut: false, disabled: true, prompt: 'Disabled middle clip' },
      { id: 'c3', frames: 85, cut: false, prompt: 'Enabled downstream clip' },
    ],
  };
  const status = {
    ok: true,
    boxes: [
      { id: 'c1', status: 'done', video: { file: 'c1.mp4', frames: 85, fps: 24 } },
      {
        id: 'c2',
        status: 'outdated',
        video: { file: 'c2.mp4', frames: 85, fps: 24 },
        seam_warnings: [{ kind: 'stale_continuation', message: 'Stale while disabled' }],
      },
      {
        id: 'c3',
        status: 'done',
        video: { file: 'c3.mp4', frames: 85, fps: 24 },
        check: {
          checked: '2026-12-25T12:00:00',
          problems: [],
          continuity: { adjacent_luma_step: 1.0, warnings: [] },
        },
      },
    ],
  };

  const reports = evaluateTimelineContinuity(state, status);
  assert.equal(reports[1].disabled, true);
  assert.equal(reports[1].showBadge, false, 'Disabled clip hides continuity badge');
  assert.equal(reports[1].seamHealth.visible, false, 'Disabled clip suppresses seam dot');
  assert.equal(reports[2].prevIndex, 0, 'Enabled downstream clip resolves previous enabled clip (skipping disabled c2)');
  assert.equal(reports[2].seamHealth.level, 'green');

  // Verify decorateJoinPillContinuity recolors the existing single .h3cet-join-dot instead of appending a second dot
  const joinPill = document.createElement('button');
  joinPill.className = 'h3cet-join-pill kind-continue';
  joinPill.title = 'Join into Clip 3: Extend';
  const existingDot = document.createElement('span');
  existingDot.className = 'h3cet-join-dot';
  const label = document.createElement('span');
  label.textContent = 'Extend';
  joinPill.append(existingDot, label);

  decorateJoinPillContinuity(joinPill, reports[2]);
  const allDots = findAll(joinPill, (n) => n.classList?.contains('h3cet-join-dot') || n.classList?.contains('h3chb-seam-dot'));
  assert.equal(allDots.length, 1, 'Recolors existing .h3cet-join-dot in place without adding a duplicate dot');
  assert.equal(existingDot.classList.contains('h3chb-seam-dot'), true);
  assert.equal(existingDot.classList.contains('is-green'), true);
  assert.equal(joinPill.textContent, 'Extend');
});
