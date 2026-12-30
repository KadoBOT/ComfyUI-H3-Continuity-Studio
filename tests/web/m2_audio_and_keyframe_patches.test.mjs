import test from 'node:test';
import assert from 'node:assert/strict';
import { buttonNamed, findAll, installDom } from './fake_dom.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
import { PatchInspector } from '../../web/h3c_patch_inspector.mjs';
import { StillClient } from '../../web/h3c_stills.mjs';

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
  Object.defineProperty(proto, 'nextSibling', {
    configurable: true,
    get() {
      const list = this.parentNode?.childNodes;
      if (!list) return null;
      const i = list.indexOf(this);
      return i >= 0 && i + 1 < list.length ? list[i + 1] : null;
    },
  });
  proto.insertBefore ??= function insertBefore(node, ref) {
    node.parentNode?.removeChild(node);
    const idx = ref ? this.childNodes.indexOf(ref) : -1;
    if (idx < 0) this.childNodes.push(node);
    else this.childNodes.splice(idx, 0, node);
    node.parentNode = this;
    return node;
  };
  proto.getBoundingClientRect ??= () => ({ left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100 });
  proto.getClientRects ??= () => [proto.getBoundingClientRect()];
  proto.setCustomValidity ??= () => {};
  proto.checkValidity ??= () => true;
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', { get: () => ({ valid: true }) });
  proto.focus ??= function focus() { document.activeElement = this; };
  proto.blur ??= function blur() { if (document.activeElement === this) document.activeElement = null; };
  proto.matches ??= function matches(selector) {
    const tag = this.tagName?.toLowerCase() ?? '';
    return selector.split(',').some((raw) => {
      const s = raw.trim();
      if (!s) return false;
      if (s === tag) return true;
      if (s.startsWith('.') && this.classList?.contains(s.slice(1))) return true;
      return false;
    });
  };
  proto.closest ??= function closest(selector) {
    for (let cur = this; cur; cur = cur.parentNode) {
      if (cur.matches?.(selector)) return cur;
    }
    return null;
  };
  proto.querySelector ??= function querySelector(selector) {
    return this.querySelectorAll(selector)[0] ?? null;
  };
  proto.querySelectorAll ??= function querySelectorAll(selector) {
    const matchOne = (node, s) => {
      if (s === 'video:not(.h3cx-live)') return node.tagName === 'VIDEO' && !node.classList?.contains('h3cx-live');
      if (s.startsWith('.')) return Boolean(node.classList?.contains(s.slice(1)));
      if (s.startsWith('[') && s.endsWith(']')) {
        const inner = s.slice(1, -1);
        const eq = inner.indexOf('=');
        if (eq < 0) return node.getAttribute?.(inner) != null;
        const k = inner.slice(0, eq).trim();
        const v = inner.slice(eq + 1).trim().replace(/^["']|["']$/g, '');
        return node.getAttribute?.(k) === v;
      }
      return node.tagName?.toLowerCase() === s.toLowerCase();
    };
    const parts = selector.split(',').map((p) => p.trim()).filter(Boolean);
    return findAll(this, (node) => node !== this && parts.some((p) => matchOne(node, p)));
  };
  proto.pause ??= function pause() { this.paused = true; };
  proto.play ??= function play() { this.paused = false; return Promise.resolve(); };
  proto.load ??= () => {};
  proto.showModal ??= function showModal() { this.open = true; };
  proto.close ??= function close() { this.open = false; };
  proto.scrollIntoView ??= () => {};
  proto.setPointerCapture ??= () => {};
  proto.releasePointerCapture ??= () => {};
  const downloads = [];
  proto.click = function click() {
    if (this.tagName === 'A' && (this.download || this.getAttribute('download') != null)) {
      downloads.push({ href: this.href || this.getAttribute('href'), download: this.download || this.getAttribute('download') });
    }
    if (!this.disabled) {
      this.dispatchEvent({ type: 'click', target: this, bubbles: true, button: 0, preventDefault() {}, stopPropagation() {} });
    }
  };
  const patchStyle = (node) => {
    node.style.setProperty = function setProperty(k, v) { this[k] = v; };
    node.style.removeProperty = function removeProperty(k) { delete this[k]; };
    return node;
  };
  patchStyle(body);
  patchStyle(docEl);
  const origCreate = document.createElement.bind(document);
  document.createElement = (tag) => {
    const node = patchStyle(origCreate(tag));
    if (String(tag).toLowerCase() === 'video') {
      node.paused = true;
      node.currentTime = 0;
      node.duration = 10;
      node.readyState = 2;
      node.playbackRate = 1;
    }
    return node;
  };
  document.addEventListener ??= () => {};
  document.removeEventListener ??= () => {};
  globalThis.window = globalThis;
  globalThis.addEventListener ??= () => {};
  globalThis.removeEventListener ??= () => {};
  globalThis.innerWidth = 1440;
  globalThis.innerHeight = 900;
  globalThis.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  globalThis.MutationObserver = class { observe() {} disconnect() {} };
  globalThis.localStorage = { getItem: () => null, setItem() {} };
  globalThis.CustomEvent ??= class CustomEvent {
    constructor(type, init = {}) {
      this.type = type;
      this.bubbles = Boolean(init.bubbles);
      this.detail = init.detail;
    }
    preventDefault() {}
    stopPropagation() {}
  };
  globalThis.getComputedStyle = () => ({ getPropertyValue: () => '', paddingLeft: '0px', paddingRight: '0px' });
  globalThis.requestAnimationFrame = () => 1;
  globalThis.cancelAnimationFrame = () => {};
  return { downloads };
}

const byClass = (root, name) => findAll(root, (node) => node.classList?.contains(name));
const byAria = (root, label) => findAll(root, (node) => node.getAttribute?.('aria-label') === label)[0];
const byLabel = (root, labelText) => {
  const lbl = findAll(root, (node) => node.tagName === 'LABEL' && node.textContent.replace(/\s+/g, ' ').trim().includes(labelText))[0];
  return lbl ? findAll(lbl, (node) => ['INPUT', 'TEXTAREA', 'SELECT'].includes(node.tagName))[0] : undefined;
};
const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

async function makeHarness(doc, {
  status = null,
  chunkEditImpl = null,
  takesImpl = null,
  extractFrameImpl = undefined,
  stillControlsImpl = undefined,
  generateStillImpl = undefined,
  importGuideImpl = undefined,
  hasVideo = true,
} = {}) {
  const { downloads } = setupStudioDom();
  const [{ Studio }, { TimelineEditor }] = await Promise.all([
    import('../../web/h3c_studio.mjs'),
    import('../../web/h3c_timeline_editor.mjs'),
  ]);

  const calls = {
    queued: [],
    chunkEdit: [],
    takes: [],
    extractFrame: [],
    stillControls: 0,
    generateStill: [],
    importGuide: [],
    writes: 0,
    changed: 0,
    downloads,
  };

  const storyClient = {
    getTemplates: async () => ({ ok: true, templates: [] }),
    loadSettings: async () => ({
      ok: true,
      active_backend: 'comfy_node',
      settings: { preferred_backend: 'comfy_node', chunk_media_mode: 'auto' },
      hosts: [],
      has_key: false,
      chunk_media_route: { mode: 'video', reason: 'Qwen 3.5 native video' },
    }),
    saveSettings: async (payload) => ({ ok: true, active_backend: 'comfy_node', settings: payload }),
    chunkEdit: async (payload) => {
      calls.chunkEdit.push(payload);
      if (chunkEditImpl) return chunkEditImpl(payload);
      return {
        ok: true,
        prompt: 'Loud rain patter against the kitchen window.',
        exit_mode: 'keep_ending',
        audio_mode: 'regenerate',
        loosen_ref: true,
        note: 'Drafted audio-only ambience.',
      };
    },
  };

  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(value) { this.text = value; calls.writes += 1; },
    context: () => 39,
    connected: () => ({ images: [{ name: 'image1', kind: 'image', title: 'Hero' }], audios: [{ name: 'audio1', kind: 'audio', title: 'SFX' }], videos: [], video_audios: [] }),
    viewUrl: (file) => `/view?filename=${encodeURIComponent(file.filename)}&subfolder=${encodeURIComponent(file.subfolder ?? '')}&type=${encodeURIComponent(file.type ?? 'output')}`,
    changed() { calls.changed += 1; },
    undoStep() {},
    refresh() {},
    sequenceName: () => 'm2-seq',
    hasVideo: () => hasVideo,
    history: { canUndo: false, canRedo: false, entries: [], index: 0, endGroup() {} },
    watch: () => ({ running: false, preview: null }),
    runningBox: () => null,
    title: () => 'M2 Sequence',
    titleOf: (id) => id,
    savedBar: document.createElement('span'),
    storyClient,
    story: () => null,
    preflight: async () => ({ cancelled: false, receipt: null }),
    queue: async (...args) => { calls.queued.push(args); },
    takes: async (action, body) => {
      calls.takes.push([action, body]);
      if (takesImpl) return takesImpl(action, body);
      return { ok: true, busy: false, box: { in_use: null, takes: [] }, bridge: null, patch: { in_use: null, takes: [] } };
    },
    ...(extractFrameImpl !== false ? {
      extractPatchFrame: async (body) => {
        calls.extractFrame.push(body);
        if (typeof extractFrameImpl === 'function') return extractFrameImpl(body);
        return {
          ok: true,
          file: { filename: `import_frame_${body.frame}.png`, subfolder: 'h3_previews', type: 'output' },
          frame: body.frame,
          width: 960,
          height: 544,
        };
      },
    } : {}),
    ...(stillControlsImpl !== undefined ? {
      stillControls: async () => {
        calls.stillControls += 1;
        return typeof stillControlsImpl === 'function' ? stillControlsImpl() : stillControlsImpl;
      },
    } : {}),
    ...(generateStillImpl !== undefined ? {
      generateStill: async (req) => {
        calls.generateStill.push(req);
        return generateStillImpl(req);
      },
    } : {}),
    ...(importGuideImpl !== undefined ? {
      importGuide: async (file) => {
        calls.importGuide.push(file);
        return importGuideImpl(file);
      },
    } : {}),
  };

  const editor = new TimelineEditor(host);
  host.editor = editor;
  if (status) editor.setStatus(status);
  const studio = new Studio();
  studio.host = host;
  studio.root.hidden = false;
  document.body.append(studio.root);
  studio.borrow();
  studio.refresh();
  return { studio, editor, host, calls };
}

test('model round-trips audio_patch and keyframe_chunk with helpers, clamping, guide_image alias, active_take stripping, and cross-kind non-overlap', () => {
  const s = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [{ id: 'b1', frames: 124, prompt: 'Kitchen.', seed: 1, cut: true, first: '', last: '' }],
  }));

  // 1. Round-trip duck + keyframe_chunk (from task brief)
  const audioId = model.addPatch(s, 0, {
    kind: 'audio_patch',
    in_frame: 10,
    out_frame: 30,
    audio_mode: 'duck',
    gain_db: -12,
    active_take: 'SHOULD_STRIP',
  });
  const kfId = model.addPatch(s, 0, {
    kind: 'keyframe_chunk',
    in_frame: 39,
    out_frame: 85,
    guide_frame: 60,
    keyframe_image: { filename: 'import_abc.png', subfolder: 'h3_previews', type: 'output' },
    active_take: 'SHOULD_STRIP_KF',
  });

  const round = model.parseState(model.serialize(s));
  const pAudio = round.boxes[0].patches.find((p) => p.id === audioId);
  const pKf = round.boxes[0].patches.find((p) => p.id === kfId);
  assert.ok(round.requires.includes('clip-edits-1'));
  assert.equal(pAudio.gain_db, -12);
  assert.equal('active_take' in pAudio, false);
  assert.equal('active_take' in pKf, false);
  assert.equal(model.isCpuAudioPatch(pAudio), true);
  assert.equal(model.isAiPatch(pAudio), false);
  assert.equal(pKf.guide_frame, 60);
  assert.equal(pKf.keyframe_image.filename, 'import_abc.png');
  assert.equal(model.isCpuAudioPatch(pKf), false);
  assert.equal(model.isAiPatch(pKf), true);
  assert.deepEqual(model.audioTickRange(39, 10, 25), { inTick: 81, outTick: 107 });
  assert.deepEqual(model.audioTickRange(0, 39, 85), { inTick: 65, outTick: 142 });
  assert.deepEqual(model.audioTickRange(39, 118, 119, 263), { inTick: 261, outTick: 263 });

  // 2. isCpuAudioPatch / isAiPatch across all patch kinds & audio modes
  assert.equal(model.isCpuAudioPatch({ kind: 'audio_patch', audio_mode: 'mute' }), true);
  assert.equal(model.isAiPatch({ kind: 'audio_patch', audio_mode: 'mute' }), false);
  assert.equal(model.isCpuAudioPatch({ kind: 'audio_patch', audio_mode: 'ai_audio_only' }), false);
  assert.equal(model.isAiPatch({ kind: 'audio_patch', audio_mode: 'ai_audio_only' }), true);
  assert.equal(model.isAiPatch({ kind: 'ai_chunk' }), true);
  assert.equal(model.isAiPatch({ kind: 'take', source_take: 'T1' }), false);
  assert.equal(model.isCpuAudioPatch(null), false);
  assert.equal(model.isAiPatch(null), false);

  // 3. gain_db default (-12 for duck) & clamp [-60, 12], null for mute/ai_audio_only
  const sClamp = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [{ id: 'b1', frames: 124, prompt: 'Test.', seed: 1, cut: true }],
  }));
  const duckDefId = model.addPatch(sClamp, 0, { kind: 'audio_patch', in_frame: 0, out_frame: 10, audio_mode: 'duck' });
  const duckLowId = model.addPatch(sClamp, 0, { kind: 'audio_patch', in_frame: 10, out_frame: 20, audio_mode: 'duck', gain_db: -99 });
  const duckHighId = model.addPatch(sClamp, 0, { kind: 'audio_patch', in_frame: 20, out_frame: 30, audio_mode: 'duck', gain_db: 25 });
  const muteId = model.addPatch(sClamp, 0, { kind: 'audio_patch', in_frame: 30, out_frame: 40, audio_mode: 'mute', gain_db: -6 });
  assert.equal(sClamp.boxes[0].patches.find((p) => p.id === duckDefId).gain_db, -12);
  assert.equal(sClamp.boxes[0].patches.find((p) => p.id === duckLowId).gain_db, -60);
  assert.equal(sClamp.boxes[0].patches.find((p) => p.id === duckHighId).gain_db, 12);
  assert.equal(sClamp.boxes[0].patches.find((p) => p.id === muteId).gain_db, null);

  // 4. guide_frame default (in_frame) & clamp [in_frame, out_frame - 1], guide_image alias normalization
  const kfDefId = model.addPatch(sClamp, 0, { kind: 'keyframe_chunk', in_frame: 40, out_frame: 60 });
  const kfClampLow = model.addPatch(sClamp, 0, {
    kind: 'keyframe_chunk',
    in_frame: 60,
    out_frame: 80,
    guide_frame: 10,
    guide_image: { filename: 'alias_low.png', subfolder: 'h3_previews', type: 'output' },
  });
  const kfClampHigh = model.addPatch(sClamp, 0, {
    kind: 'keyframe_chunk',
    in_frame: 80,
    out_frame: 100,
    guide_frame: 100,
  });
  const pDef = sClamp.boxes[0].patches.find((p) => p.id === kfDefId);
  const pLow = sClamp.boxes[0].patches.find((p) => p.id === kfClampLow);
  const pHigh = sClamp.boxes[0].patches.find((p) => p.id === kfClampHigh);
  assert.equal(pDef.guide_frame, 40, 'keyframe_chunk defaults guide_frame to in_frame');
  assert.equal(pLow.guide_frame, 60, 'guide_frame clamps up to in_frame');
  assert.equal(pLow.keyframe_image.filename, 'alias_low.png', 'guide_image alias normalizes to keyframe_image');
  assert.equal('guide_image' in pLow, false);
  assert.equal(pHigh.guide_frame, 99, 'guide_frame clamps down to out_frame - 1');

  // Switching keyframe_chunk -> audio_patch clears keyframe_image and guide_frame (matching Python patches.py)
  const switched = model.updatePatch(sClamp, 0, kfClampLow, { kind: 'audio_patch', audio_mode: 'mute' });
  assert.equal(switched.keyframe_image, null);
  assert.equal(switched.guide_frame, undefined);

  // 5. Per-channel active non-overlap invariant matches Python patches.validate_non_overlapping:
  // Video-only keyframe_chunk (keep_original) CAN coexist with an overlapping audio_patch,
  // while switching keyframe_chunk to audio_mode='regenerate' detects the audio-channel conflict.
  const coexistingAudId = model.addPatch(s, 0, { kind: 'audio_patch', in_frame: 45, out_frame: 70, audio_mode: 'mute' });
  assert.equal(s.boxes[0].patches.find((p) => p.id === kfId).bypass, false);
  assert.equal(s.boxes[0].patches.find((p) => p.id === coexistingAudId).bypass, false);

  // Overlapping audio_patch on the audio channel is rejected without bypassOverlapping
  assert.throws(
    () => model.addPatch(s, 0, { kind: 'audio_patch', in_frame: 50, out_frame: 80, audio_mode: 'duck' }),
    /audio channel/i,
    'overlapping active audio_patch must conflict on the audio channel',
  );

  // Switching active keyframe_chunk to audio_mode='regenerate' conflicts with overlapping active audio_patch
  assert.throws(
    () => model.updatePatch(s, 0, kfId, { audio_mode: 'regenerate' }),
    /audio channel/i,
    'switching visual patch to regenerate must conflict with overlapping active audio_patch',
  );
  // With bypassOverlapping: true, switching to regenerate bypasses only the conflicting audio_patch
  model.updatePatch(s, 0, kfId, { audio_mode: 'regenerate' }, { bypassOverlapping: true });
  assert.equal(s.boxes[0].patches.find((p) => p.id === kfId).audio_mode, 'regenerate');
  assert.equal(s.boxes[0].patches.find((p) => p.id === coexistingAudId).bypass, true);

  // Un-bypassing coexistingAudId auto-bypasses the regenerate keyframe_chunk (shared audio channel)
  const toggleRes = model.togglePatchBypass(s, 0, coexistingAudId);
  assert.equal(toggleRes.bypass, false);
  assert.deepEqual(toggleRes.autoBypassed, [kfId]);
  assert.equal(s.boxes[0].patches.find((p) => p.id === kfId).bypass, true);
});

test('routeRangeAction creates ai_chunk at identical bounds to an active audio_patch without bypassing it, and flattenEligibility handles coexisting full-clip AI patches', async () => {
  const doc = {
    version: 1,
    prompt: '',
    boxes: [
      {
        id: 'b1',
        frames: 124,
        prompt: 'Kitchen scene.',
        seed: 1,
        cut: true,
        patches: [
          { id: 'p_aud', kind: 'audio_patch', in_frame: 39, out_frame: 85, audio_mode: 'mute', bypass: false },
        ],
      },
    ],
  };
  const { editor } = await makeHarness(doc, {
    status: {
      ok: true,
      message: 'Rendered.',
      boxes: [
        {
          id: 'b1',
          status: 'done',
          created: 'T1',
          video: { file: { filename: 'seg_0001.mp4', v: 'T1' }, frames: 124, fps: 24 },
          patches: [
            { id: 'p_aud', kind: 'audio_patch', status: 'done', created: 'PA1', base_take: 'T1', frames: 124 },
          ],
        },
      ],
    },
  });

  // Range routing at exact [39, 85) bounds creates a new ai_chunk instead of selecting p_aud, keeping both active
  const routed = editor.editChunkFromRange({ inFrame: 39, outFrame: 85 });
  assert.equal(routed.routed, 'patch');
  assert.notEqual(routed.patchId, 'p_aud');
  assert.equal(routed.existing, undefined);
  const visPatch = editor.state.boxes[0].patches.find((p) => p.id === routed.patchId);
  const audPatch = editor.state.boxes[0].patches.find((p) => p.id === 'p_aud');
  assert.equal(visPatch.kind, 'ai_chunk');
  assert.equal(visPatch.audio_mode, 'keep_original');
  assert.equal(visPatch.bypass, false);
  assert.equal(audPatch.bypass, false);

  // Calling editChunkFromRange again at [39, 85) now selects the existing visual patch
  const routedAgain = editor.editChunkFromRange({ inFrame: 39, outFrame: 85 });
  assert.equal(routedAgain.routed, 'patch');
  assert.equal(routedAgain.patchId, visPatch.id);
  assert.equal(routedAgain.existing, true);

  // With CPU mute + ai_chunk, flattenEligibilityOf requires GPU Audio VAE
  editor.status.boxes[0].patches.push({
    id: visPatch.id, kind: 'ai_chunk', status: 'done', created: 'PV1', base_take: 'T1', frames: 124,
  });
  const eligMute = editor.flattenEligibilityOf(0);
  assert.equal(eligMute.mode, 'gpu');
  assert.equal(eligMute.needs_audio_vae, true);

  // Switching p_aud to unfaded full-clip ai_audio_only + unfaded full-clip ai_chunk -> instant CPU flatten!
  model.updatePatch(editor.state, 0, 'p_aud', { audio_mode: 'ai_audio_only', fade_in: 0, fade_out: 0 });
  model.updatePatch(editor.state, 0, visPatch.id, { fade_in: 0, fade_out: 0 });
  const eligInstant = editor.flattenEligibilityOf(0);
  assert.equal(eligInstant.mode, 'instant');
  assert.equal(eligInstant.needs_audio_vae, false);
});

test('PatchInspector renders Mode Switcher (hidden on take), M2.1 Mute/Duck (zero GPU, never stale), and Arm D ai_audio_only (40Hz ticks, AI Assist, Render Audio Patch, stale banner)', async () => {
  const doc = {
    version: 1,
    prompt: '',
    boxes: [
      { id: 'b0', frames: 124, prompt: 'Opening.', seed: 1, cut: true },
      {
        id: 'b1',
        frames: 119,
        prompt: 'Continuing kitchen shot.',
        seed: 2,
        cut: false, // continuing clip -> context_frames = 39!
        patches: [
          { id: 'p_vis', kind: 'ai_chunk', in_frame: 0, out_frame: 10, prompt: 'Visual edit.', bypass: false },
          { id: 'p_aud', kind: 'audio_patch', in_frame: 10, out_frame: 25, audio_mode: 'mute', bypass: false },
          { id: 'p_take', kind: 'take', in_frame: 25, out_frame: 40, source_take: 'T0_OLD', bypass: false },
        ],
      },
    ],
  };

  const { studio, editor, calls } = await makeHarness(doc, {
    status: {
      ok: true,
      message: 'All rendered.',
      boxes: [
        { id: 'b0', status: 'done', created: 'TB0', video: { file: { filename: 'seg_0001.mp4', v: 'TB0' }, frames: 124, fps: 24 } },
        {
          id: 'b1',
          status: 'done',
          created: 'T2_NEW',
          video: { file: { filename: 'seg_0002.mp4', v: 'T2_NEW' }, frames: 119, fps: 24 },
          patches: [
            { id: 'p_aud', kind: 'audio_patch', status: 'stale', stale: true, created: 'PA1', base_take: 'T1_OLD', active_base_take: 'T2_NEW' },
          ],
        },
      ],
    },
    takesImpl: async (action, body) => {
      if (action === 'list' && body.patch === 'p_aud') {
        return {
          ok: true,
          busy: false,
          patch: { in_use: { created: 'PA1', seed: 12 }, takes: [] },
        };
      }
      return { ok: true, busy: false, box: { in_use: null, takes: [] }, bridge: null };
    },
  });

  // 1. Mode Switcher shown on ai_chunk with Visual AI | Audio | Fix frame
  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p_vis' });
  const root = studio.pages.patch;
  const switcher = byClass(root, 'h3cp-mode-switcher')[0];
  assert.ok(switcher && !switcher.hidden, 'Mode switcher must be visible for non-take patches');
  const switcherButtons = findAll(switcher, (n) => n.tagName === 'BUTTON');
  const switcherLabels = switcherButtons.map((b) => b.textContent);
  assert.deepEqual(switcherLabels, ['Visual AI', 'Audio', 'Fix frame']);
  assert.deepEqual(switcherButtons.map((b) => b.dataset.patchKind), ['ai_chunk', 'audio_patch', 'keyframe_chunk']);
  assert.equal(buttonNamed(switcher, 'Visual AI').getAttribute('aria-pressed'), 'true');

  // Mode Switcher cycles Visual AI -> Audio -> Fix frame -> Visual AI cleanly
  buttonNamed(switcher, 'Audio').click();
  assert.equal(editor.state.boxes[1].patches.find((p) => p.id === 'p_vis').kind, 'audio_patch');
  assert.equal(editor.state.boxes[1].patches.find((p) => p.id === 'p_vis').audio_mode, 'mute');
  assert.equal(editor.state.boxes[1].patches.find((p) => p.id === 'p_vis').fade_out, 0);
  assert.match(studio.inspectorTitle.textContent, /Audio patch/);
  buttonNamed(switcher, 'Fix frame').click();
  assert.equal(editor.state.boxes[1].patches.find((p) => p.id === 'p_vis').kind, 'keyframe_chunk');
  assert.equal(editor.state.boxes[1].patches.find((p) => p.id === 'p_vis').guide_frame, 0);
  assert.match(studio.inspectorTitle.textContent, /Keyframe patch/);
  buttonNamed(switcher, 'Visual AI').click();
  assert.equal(editor.state.boxes[1].patches.find((p) => p.id === 'p_vis').kind, 'ai_chunk');
  assert.match(studio.inspectorTitle.textContent, /Chunk patch/);

  // Mode Switcher hidden for kind: "take"
  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p_take' });
  assert.equal(switcher.hidden, true, 'Mode switcher must be hidden on take patches');

  // 2. M2.1 audio_patch 'mute': instant, zero GPU button, hides Exit Mode & AI Assist, never renders stale banner
  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p_aud' });
  assert.equal(switcher.hidden, false);
  assert.equal(buttonNamed(switcher, 'Audio').getAttribute('aria-pressed'), 'true');
  assert.match(root.textContent, /Silenced · 20ms cosine ramp · instant/);
  assert.equal(byClass(root, 'h3cp-render-btn')[0].hidden, true, 'CPU mute must hide GPU render button');
  assert.equal(byClass(root, 'h3cp-stale-banner')[0].hidden, true, 'CPU mute must NEVER render stale banner');
  assert.equal(byClass(root, 'h3cp-ai-assist')[0].hidden, true, 'CPU mute must hide AI Assist');
  assert.equal(studio.patchInspector.exitFieldEl.hidden, true, 'CPU mute must hide Exit Mode');
  assert.equal(calls.queued.length, 0);

  // 3. Switch audio_mode -> 'duck': gain slider [-60..12] step 0.5, instant commit, zero GPU, never stale
  const audioSel = studio.patchInspector.audioSelect;
  assert.equal(audioSel.getAttribute('aria-label'), null);
  assert.equal(audioSel.getAttribute('aria-description'), 'Audio mode');
  const writesBeforeDuck = calls.writes;
  audioSel.value = 'duck';
  audioSel.fire('change');
  assert.ok(calls.writes > writesBeforeDuck, 'Switching to duck commits immediately');
  assert.equal(editor.state.boxes[1].patches.find((p) => p.id === 'p_aud').gain_db, -12);
  assert.equal(byClass(root, 'h3cp-render-btn')[0].hidden, true, 'CPU duck must hide GPU render button');
  assert.equal(byClass(root, 'h3cp-stale-banner')[0].hidden, true, 'CPU duck must NEVER render stale banner');
  assert.equal(byClass(root, 'h3cp-ai-assist')[0].hidden, true, 'CPU duck must hide AI Assist');
  assert.equal(studio.patchInspector.exitFieldEl.hidden, true, 'CPU duck must hide Exit Mode');

  const gainSlider = findAll(root, (n) => n.tagName === 'INPUT' && n.type === 'range')[0];
  const gainNumber = findAll(root, (n) => n.tagName === 'INPUT' && n.type === 'number' && n.min === '-60' && n.max === '12')[0];
  assert.ok(gainSlider, 'Duck mode must render range slider');
  assert.ok(gainNumber, 'Duck mode must render numeric gain_db input');
  assert.equal(gainSlider.min, '-60');
  assert.equal(gainSlider.max, '12');
  assert.equal(gainSlider.step, '0.5');
  assert.equal(gainNumber.step, '0.5');

  const writesBeforeSlide = calls.writes;
  gainSlider.value = '-18.5';
  gainSlider.fire('change');
  assert.ok(calls.writes > writesBeforeSlide, 'Adjusting duck gain commits immediately');
  assert.equal(editor.state.boxes[1].patches.find((p) => p.id === 'p_aud').gain_db, -18.5);
  assert.equal(calls.queued.length, 0, 'Duck edits must NEVER queue GPU');

  // 4. Switch audio_mode -> 'ai_audio_only': 40Hz ticks t81–t107, audio prompt + AI Assist, Takes 1..6, Seed, "Render Audio Patch", stale banner, Patch Takes
  audioSel.value = 'ai_audio_only';
  audioSel.fire('change');
  await tick();

  assert.match(root.textContent, /t81[–-]t107/, 'ai_audio_only must display 40Hz tick readout t81–t107 for ctx=39 [10, 25)');
  assert.equal(studio.patchInspector.exitFieldEl.hidden, true, 'ai_audio_only hides visual Exit Mode');
  assert.equal(studio.patchInspector.promptWrapEl.hidden, false, 'ai_audio_only shows audio prompt');
  assert.equal(byClass(root, 'h3cp-ai-assist')[0].hidden, false, 'ai_audio_only shows AI Assist');
  assert.equal(byClass(root, 'h3cp-stale-banner')[0].hidden, false, 'Stale ai_audio_only renders stale banner on base take mismatch');
  assert.equal(studio.patchInspector.takesSlotEl.hidden, false, 'ai_audio_only shows Patch Takes');
  const renderAudioBtn = buttonNamed(root, 'Render audio patch');
  assert.equal(renderAudioBtn.hidden, false);

  // AI Assist on ai_audio_only drafts audio prompt without corrupting audio_mode or queueing GPU
  const aiInput = byAria(root, 'AI Assist instruction');
  aiInput.value = 'Add rain patter on the window';
  buttonNamed(root, 'Ask AI').click();
  await tick();
  assert.equal(calls.chunkEdit.length, 1);
  assert.equal(calls.chunkEdit[0].audio_mode, 'regenerate', 'Backend chunk-edit receives valid visual audio_mode');
  const pAudLive = editor.state.boxes[1].patches.find((p) => p.id === 'p_aud');
  assert.equal(pAudLive.audio_mode, 'ai_audio_only', 'AI Assist must preserve ai_audio_only mode');
  assert.equal(pAudLive.prompt, 'Loud rain patter against the kitchen window.');
  assert.equal(calls.queued.length, 0, 'AI Assist must NEVER auto-queue GPU');

  // Render audio patch with Takes=2 queues 2 patch renders via queueBatchTarget
  const takesSel = byAria(root, 'Patch takes');
  assert.deepEqual(takesSel.options.map((o) => o.value), ['1', '2', '3', '4', '5', '6']);
  takesSel.value = '2';
  takesSel.fire('change');
  buttonNamed(root, 'Render 2 audio takes').click();
  await tick();
  assert.equal(calls.queued.length, 2);
  assert.equal(calls.queued[0][5], 'p_aud');
  assert.equal(calls.queued[1][5], 'p_aud');
});

test('PatchInspector M2.2 Keyframe Fix: Guide Frame + Use Playhead, Download Frame, Fix Still Frame (with StillClient & disabled guard), Upload Retouched Still, Render Chunk gate, and async switch race safety', async () => {
  const doc = {
    version: 1,
    prompt: '',
    boxes: [{
      id: 'b1',
      frames: 124,
      trim_in: 10,
      trim_out: 110,
      prompt: 'Kitchen scene.',
      seed: 101,
      cut: true,
      patches: [
        {
          id: 'p_kf',
          kind: 'keyframe_chunk',
          in_frame: 39,
          out_frame: 85,
          guide_frame: 60,
          exit_mode: 'keep_ending',
          audio_mode: 'keep_original',
          prompt: 'Keep lighting from @chunk; fix left hand.',
          seed: 707,
        },
        {
          id: 'p_other',
          kind: 'keyframe_chunk',
          in_frame: 85,
          out_frame: 105,
          guide_frame: 90,
          exit_mode: 'keep_ending',
          audio_mode: 'keep_original',
          prompt: 'Other keyframe patch.',
          seed: 708,
        },
      ],
    }],
  };

  // Part A: When NO still generator is connected -> Fix Still Frame is disabled with clear hint
  {
    const { studio } = await makeHarness(doc, {
      status: {
        ok: true,
        boxes: [{ id: 'b1', status: 'done', created: 'T1', video: { file: { filename: 'seg_0001.mp4', v: 'T1' }, frames: 124, fps: 24 } }],
      },
      stillControlsImpl: null,
    });
    studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p_kf' });
    await tick();
    const root = studio.pages.patch;
    const fixBtn = buttonNamed(root, 'Fix with AI');
    assert.equal(fixBtn.disabled, true, 'Fix with AI must be disabled when no still generator is connected');
    assert.match(root.textContent + ' ' + fixBtn.title, /still|generator|image/i);

    // Non-pixel v1 H3 recipe (adapter omitted) must ALSO disable Fix with AI with clear hint
    const { studio: studioV1 } = await makeHarness(doc, {
      status: {
        ok: true,
        boxes: [{ id: 'b1', status: 'done', created: 'T1', video: { file: { filename: 'seg_0001.mp4', v: 'T1' }, frames: 124, fps: 24 } }],
      },
      stillControlsImpl: { instruction: '', seed: 1 },
      generateStillImpl: async () => ({ state: 'queued' }),
    });
    studioV1.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p_kf' });
    await tick();
    const fixBtnV1 = buttonNamed(studioV1.pages.patch, 'Fix with AI');
    assert.equal(fixBtnV1.disabled, true, 'v1 non-pixel still recipe must disable Fix with AI');
    assert.match(fixBtnV1.title, /pixel/i);
  }

  // Part B: Full M2.2 Keyframe Fix flow with StillClient (extract -> prepare -> /prompt -> result), Upload, Download, Clear, Render Chunk gate, and race safety
  const serverCalls = [];
  let stillClient;
  let queuedPromptId = null;
  let resultState = 'complete';
  let resultFilename = 'import_fixed_60.png';

  const { studio, editor, host, calls } = await makeHarness(doc, {
    status: {
      ok: true,
      boxes: [{ id: 'b1', status: 'done', created: 'T1', video: { file: { filename: 'seg_0001.mp4', v: 'T1' }, frames: 124, fps: 24 } }],
    },
    stillControlsImpl: { adapter: 'pixels', label: 'MiniMax H3 Image' },
    generateStillImpl: async (req) => {
      const receipt = await stillClient.generate(req);
      await stillClient.recover();
      return editor.state.still_requests?.find((r) => r.prompt_id === receipt.prompt_id) ?? receipt;
    },
    importGuideImpl: async (file) => ({
      filename: `import_uploaded_${file.name}`,
      subfolder: 'h3_previews',
      type: 'output',
    }),
  });

  stillClient = new StillClient({
    context: () => 'ctx1',
    read: () => model.parseState(host.read()),
    write: async (state) => {
      host.write(model.serialize(state));
      editor.load();
      studio.refresh();
    },
    capture: async (request) => {
      serverCalls.push(['/h3c/stills/prepare', request]);
      queuedPromptId = `11111111-1111-4111-8111-${String(serverCalls.length).padStart(12, '0')}`;
      return {
        ok: true,
        prompt_id: queuedPromptId,
        prompt: { '5': { class_type: 'H3C_MiniMaxH3ImageStill', inputs: {} } },
        outputs: ['h3c_still_output'],
        provenance: { frame: request.target.frame, target: request.target, prompt: request.prompt },
        request: { ...request, request_id: 'req-1', workflow: { ui: {} } },
      };
    },
    request: async (url, body) => {
      serverCalls.push([url, body]);
      if (url === '/prompt') return { prompt_id: body.prompt_id };
      if (url === '/h3c/stills/result') {
        return {
          ok: true,
          state: resultState,
          images: resultState === 'complete'
            ? [{ file: { filename: resultFilename, subfolder: 'h3_previews', type: 'output' }, batch_index: 0 }]
            : [],
          provenance: body.provenance,
        };
      }
      return { ok: true };
    },
  });

  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p_kf' });
  await tick();
  const root = studio.pages.patch;

  // 1. Render patch is DISABLED while !patch.keyframe_image with clear hint
  const renderBtn = buttonNamed(root, 'Render patch');
  assert.equal(renderBtn.disabled, true, 'Render patch must be disabled while !patch.keyframe_image');
  assert.match(renderBtn.title, /Generate or upload a guide still first/);
  assert.match(root.textContent, /Generate or upload a guide still first/);
  assert.match(root.textContent, /Guide frame:\s*f60/i);

  // 2. Guide Frame input clamps to [39, 84] and "Use playhead" respects clip trim_in=10
  const guideInput = byAria(root, 'Guide frame');
  assert.ok(guideInput);
  guideInput.value = '999';
  guideInput.fire('change');
  assert.equal(editor.state.boxes[0].patches[0].guide_frame, 84, 'Guide frame clamps to out_frame - 1');
  guideInput.value = '5';
  guideInput.fire('change');
  assert.equal(editor.state.boxes[0].patches[0].guide_frame, 39, 'Guide frame clamps to in_frame');

  // Playhead at global frame 55 on clip with trim_in=10 -> clip-local frame 65!
  editor.setPlayhead(55);
  buttonNamed(root, 'Use playhead').click();
  assert.equal(editor.state.boxes[0].patches[0].guide_frame, 65, 'Use playhead maps global 55 + trim_in 10 -> f65');
  assert.match(root.textContent, /Guide frame:\s*f65/i);

  // 3. Download frame calls /h3c/patches/extract-frame and triggers /view download
  buttonNamed(root, 'Download frame').click();
  await tick();
  assert.equal(calls.extractFrame.length, 1);
  assert.deepEqual({ box: calls.extractFrame[0].box, frame: calls.extractFrame[0].frame }, { box: 'b1', frame: 65 });
  assert.equal(calls.downloads.length, 1);
  assert.match(calls.downloads[0].href, /\/view\?filename=import_frame_65\.png/);

  // 4. Fix with AI extracts frame -> calls /h3c/stills/prepare with target.kind='patch_frame' -> /prompt -> /h3c/stills/result -> populates keyframe_image!
  const stillPromptInput = byLabel(root, 'Still edit prompt');
  assert.ok(stillPromptInput, 'Fix frame section must have a Still edit prompt input');
  stillPromptInput.value = 'Fix left hand fingers in <Picture 1>.';
  stillPromptInput.fire('input');
  buttonNamed(root, 'Fix with AI').click();
  await tick();
  await tick();

  assert.equal(calls.extractFrame.length, 2);
  const prepCall = serverCalls.find(([url]) => url === '/h3c/stills/prepare');
  assert.ok(prepCall, 'Fix with AI must call /h3c/stills/prepare');
  assert.deepEqual(prepCall[1].target, {
    kind: 'patch_frame',
    patch: 'p_kf',
    frame: 65,
    source_file: { filename: 'import_frame_65.png', subfolder: 'h3_previews', type: 'output' },
  });
  assert.equal(prepCall[1].prompt, 'Fix left hand fingers in <Picture 1>.');
  assert.ok(serverCalls.some(([url]) => url === '/prompt'), 'Fix with AI must submit /prompt');
  assert.ok(serverCalls.some(([url]) => url === '/h3c/stills/result'), 'Fix with AI must collect /h3c/stills/result');

  // keyframe_image is populated on p_kf, NOT leaked into box.previews, and FrameImages recovery ignores completed patch_frame!
  assert.equal(editor.state.boxes[0].patches[0].keyframe_image.filename, 'import_fixed_60.png');
  assert.equal(editor.state.boxes[0].previews, undefined, 'patch_frame still must NOT pollute box.previews');
  editor.frameImages.renderRecovery();
  assert.equal(editor.frameImages.recoveryEl.childNodes.length, 0, 'Completed patch_frame receipt must not show as unassigned candidate in FrameImages');

  // Thumbnail preview appears and Render patch becomes ENABLED!
  const thumbImg = findAll(root, (n) => n.tagName === 'IMG')[0];
  assert.ok(thumbImg, 'Thumbnail preview must render once keyframe_image is set');
  assert.match(thumbImg.src, /\/view\?filename=import_fixed_60\.png/);
  assert.equal(buttonNamed(root, 'Render patch').disabled, false, 'Render patch enables once keyframe_image is populated');

  // Clicking Render patch queues keyframe_chunk render via queueBatchTarget
  buttonNamed(root, 'Render patch').click();
  await tick();
  assert.equal(calls.queued.length, 1);
  assert.equal(calls.queued[0][5], 'p_kf');

  // 5. Clear button clears keyframe_image and re-disables Render patch
  buttonNamed(root, 'Clear').click();
  assert.equal(editor.state.boxes[0].patches[0].keyframe_image, null);
  assert.equal(buttonNamed(root, 'Render patch').disabled, true);

  // 6. Upload still posts image to /h3c/stills/import (via host.importGuide) and populates keyframe_image
  const fileInput = findAll(root, (n) => n.tagName === 'INPUT' && n.type === 'file')[0];
  assert.ok(fileInput, 'Upload still file input must exist');
  fileInput.files = [{ name: 'retouched_hand.png', type: 'image/png' }];
  fileInput.fire('change');
  await tick();
  assert.equal(calls.importGuide.length, 1);
  assert.equal(editor.state.boxes[0].patches[0].keyframe_image.filename, 'import_uploaded_retouched_hand.png');
  assert.equal(buttonNamed(root, 'Render patch').disabled, false);

  // 7. Async race safety: switch from p_kf to p_other while Fix Still Frame is in flight -> updates ONLY p_kf!
  let releaseExtract;
  const origExtract = host.extractPatchFrame;
  host.extractPatchFrame = async (body) => new Promise((resolve) => {
    releaseExtract = () => resolve({
      ok: true,
      file: { filename: `import_race_${body.frame}.png`, subfolder: 'h3_previews', type: 'output' },
      frame: body.frame,
      width: 960,
      height: 544,
    });
  });
  resultFilename = 'import_race_result.png';
  const inflight = studio.patchInspector.fixStillFrame();
  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p_other' });
  releaseExtract();
  await inflight;
  await tick();
  host.extractPatchFrame = origExtract;

  const liveKf = editor.state.boxes[0].patches.find((p) => p.id === 'p_kf');
  const liveOther = editor.state.boxes[0].patches.find((p) => p.id === 'p_other');
  assert.equal(liveKf.keyframe_image.filename, 'import_race_result.png', 'Originating p_kf receives the completed still');
  assert.equal(liveOther.keyframe_image, null, 'Switched-to p_other must NOT be overwritten by in-flight still');

  // 8. Async race safety on Upload Retouched Still: switch from p_kf to p_other mid-upload -> updates ONLY p_kf!
  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p_kf' });
  let releaseUpload;
  host.importGuide = async (file) => new Promise((resolve) => {
    releaseUpload = () => resolve({ filename: `import_race_upload_${file.name}`, subfolder: 'h3_previews', type: 'output' });
  });
  const uploadInflight = studio.patchInspector.uploadRetouchedStill({ name: 'late.png', type: 'image/png' });
  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p_other' });
  releaseUpload();
  await uploadInflight;
  assert.equal(editor.state.boxes[0].patches.find((p) => p.id === 'p_kf').keyframe_image.filename, 'import_race_upload_late.png');
  assert.equal(editor.state.boxes[0].patches.find((p) => p.id === 'p_other').keyframe_image, null);
});

test('Upload Retouched Still falls back to fetch POST /h3c/stills/import multipart/form-data when host.importGuide is absent', async () => {
  const doc = {
    version: 1,
    prompt: '',
    boxes: [{
      id: 'b1',
      frames: 124,
      prompt: 'Desk.',
      seed: 1,
      cut: true,
      patches: [{
        id: 'p_kf',
        kind: 'keyframe_chunk',
        in_frame: 20,
        out_frame: 60,
        guide_frame: 40,
        prompt: 'Fix mug.',
      }],
    }],
  };

  const fetchCalls = [];
  const origFetch = globalThis.fetch;
  globalThis.fetch = async (url, init) => {
    fetchCalls.push({ url, init });
    return {
      ok: true,
      json: async () => ({ ok: true, file: { filename: 'import_via_fetch.png', subfolder: 'h3_previews', type: 'output' } }),
    };
  };
  try {
    const { studio, editor } = await makeHarness(doc, {
      status: { ok: true, boxes: [{ id: 'b1', status: 'done', created: 'T1', video: { file: { filename: 'seg_0001.mp4', v: 'T1' }, frames: 124, fps: 24 } }] },
    });
    studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p_kf' });
    const fileInput = findAll(studio.pages.patch, (n) => n.tagName === 'INPUT' && n.type === 'file')[0];
    assert.ok(fileInput);
    const fakeBlob = new Blob(['png-bytes'], { type: 'image/png' });
    fileInput.files = [fakeBlob];
    fileInput.fire('change');
    await tick();
    assert.equal(fetchCalls.length, 1);
    assert.equal(fetchCalls[0].url, '/h3c/stills/import');
    assert.equal(fetchCalls[0].init.method, 'POST');
    assert.ok(fetchCalls[0].init.body instanceof FormData);
    assert.ok(fetchCalls[0].init.body.get('image'));
    assert.equal(editor.state.boxes[0].patches[0].keyframe_image.filename, 'import_via_fetch.png');
  } finally {
    globalThis.fetch = origFetch;
  }
});

test('Quick-create Audio Patch & Fix Still Frame triggers alongside Edit Chunk with AI respect disabled states and create patches with zero GPU queue', async () => {
  const doc = {
    version: 1,
    prompt: '',
    boxes: [
      { id: 'b1', frames: 124, prompt: 'Rendered clip.', seed: 1, cut: true },
      { id: 'b2', frames: 68, prompt: 'Unrendered clip.', seed: 2, cut: true },
    ],
  };

  const { studio, editor, calls } = await makeHarness(doc, {
    status: {
      ok: true,
      boxes: [
        { id: 'b1', status: 'done', created: 'T1', video: { file: { filename: 'seg_0001.mp4', v: 'T1' }, frames: 124, fps: 24 } },
        { id: 'b2', status: 'next' },
      ],
    },
  });

  const audioQuickBtn = findAll(
    studio.transport.root,
    (n) => n.tagName === 'BUTTON' && (n.dataset?.actionId === 'audio-patch' || /^(Audio|Audio Patch)$/.test(n.textContent)),
  )[0];
  const kfQuickBtn = findAll(
    studio.transport.root,
    (n) => n.tagName === 'BUTTON' && (n.dataset?.actionId === 'fix-still-frame' || /^(Fix frame|Fix Still Frame)$/.test(n.textContent)),
  )[0];
  assert.ok(audioQuickBtn, 'StageTransport must expose Audio quick-create trigger');
  assert.ok(kfQuickBtn, 'StageTransport must expose Fix frame quick-create trigger');

  // 1. Disabled when no active [In, Out] range
  assert.equal(audioQuickBtn.disabled, true, 'Audio Patch disabled without active [In, Out] range');
  assert.equal(kfQuickBtn.disabled, true, 'Fix Still Frame disabled without active [In, Out] range');

  // 2. Disabled on unrendered clip b2 ([130, 170))
  editor.setRange(130, 170);
  studio.syncTransport();
  assert.equal(audioQuickBtn.disabled, true, 'Audio Patch disabled on unrendered clip');
  assert.equal(kfQuickBtn.disabled, true, 'Fix Still Frame disabled on unrendered clip');

  // 3. Disabled on cross-cut seam ([110, 140))
  editor.setRange(110, 140);
  studio.syncTransport();
  assert.equal(audioQuickBtn.disabled, true, 'Audio Patch disabled across seam');
  assert.equal(kfQuickBtn.disabled, true, 'Fix Still Frame disabled across seam');

  // 4. Enabled on rendered clip b1 ([20, 50)) -> Audio Patch creates audio_patch and opens PatchInspector with zero GPU
  editor.setRange(20, 50);
  studio.syncTransport();
  assert.equal(audioQuickBtn.disabled, false);
  assert.equal(kfQuickBtn.disabled, false);

  audioQuickBtn.click();
  assert.equal(calls.queued.length, 0);
  const pAud = editor.state.boxes[0].patches.find((p) => p.kind === 'audio_patch');
  assert.ok(pAud, 'Clicking Audio Patch creates an audio_patch');
  assert.equal(pAud.in_frame, 20);
  assert.equal(pAud.out_frame, 50);
  assert.equal(studio.inspectorTarget.kind, 'patch');
  assert.equal(studio.inspectorTarget.patchId, pAud.id);

  // 5. Fix Still Frame on [60, 100) with playhead at 77 creates keyframe_chunk with guide_frame=77, zero GPU
  editor.setRange(60, 100);
  editor.setPlayhead(77);
  studio.syncTransport();
  kfQuickBtn.click();
  assert.equal(calls.queued.length, 0);
  const pKf = editor.state.boxes[0].patches.find((p) => p.kind === 'keyframe_chunk');
  assert.ok(pKf, 'Clicking Fix Still Frame creates a keyframe_chunk');
  assert.equal(pKf.in_frame, 60);
  assert.equal(pKf.out_frame, 100);
  assert.equal(pKf.guide_frame, 77);
  assert.equal(studio.inspectorTarget.kind, 'patch');
  assert.equal(studio.inspectorTarget.patchId, pKf.id);
});

test('stackEl renders Mute, Duck (-12 dB / decimals / +dB), AI Audio, and Keyframe f{k} badges, suppresses stale on CPU audio, shows stale on AI audio & keyframe, and aligns Flatten label', async () => {
  const doc = {
    version: 1,
    prompt: '',
    boxes: [{
      id: 'b1',
      frames: 124,
      prompt: 'Kitchen.',
      seed: 1,
      cut: true,
      patches: [
        { id: 'p_mute', kind: 'audio_patch', in_frame: 0, out_frame: 15, audio_mode: 'mute', bypass: false },
        { id: 'p_duck', kind: 'audio_patch', in_frame: 15, out_frame: 30, audio_mode: 'duck', gain_db: -12, bypass: false },
        { id: 'p_duck_dec', kind: 'audio_patch', in_frame: 30, out_frame: 40, audio_mode: 'duck', gain_db: -6.5, bypass: false },
        { id: 'p_ai_aud', kind: 'audio_patch', in_frame: 40, out_frame: 60, audio_mode: 'ai_audio_only', prompt: 'Rain.', bypass: false },
        { id: 'p_kf', kind: 'keyframe_chunk', in_frame: 60, out_frame: 100, guide_frame: 75, prompt: 'Fix hand.', bypass: false },
      ],
    }],
  };

  const { editor } = await makeHarness(doc, {
    status: {
      ok: true,
      boxes: [{
        id: 'b1',
        status: 'done',
        created: 'T2_CURRENT',
        video: { file: { filename: 'seg_0001.mp4', v: 'T2_CURRENT' }, frames: 124, fps: 24 },
        patches: [
          { id: 'p_mute', kind: 'audio_patch', status: 'stale', stale: true, base_take: 'T1_OLD', active_base_take: 'T2_CURRENT' },
          { id: 'p_duck', kind: 'audio_patch', status: 'stale', stale: true, base_take: 'T1_OLD', active_base_take: 'T2_CURRENT' },
          { id: 'p_ai_aud', kind: 'audio_patch', status: 'stale', stale: true, created: 'PA_OLD', base_take: 'T1_OLD', active_base_take: 'T2_CURRENT' },
          { id: 'p_kf', kind: 'keyframe_chunk', status: 'stale', stale: true, created: 'PKF_OLD', base_take: 'T1_OLD', active_base_take: 'T2_CURRENT' },
        ],
      }],
    },
  });

  const rows = byClass(editor.stackEl, 'h3ct-stack-row');
  const rowOf = (id) => rows.find((r) => r.dataset.patch === id);
  const badgeOf = (id) => byClass(rowOf(id), 'h3ct-patch-badge')[0]?.textContent;

  assert.equal(badgeOf('p_mute'), 'Mute');
  assert.equal(badgeOf('p_duck'), 'Duck -12 dB');
  assert.equal(badgeOf('p_duck_dec'), 'Duck -6.5 dB');
  assert.equal(badgeOf('p_ai_aud'), 'AI Audio');
  assert.equal(badgeOf('p_kf'), 'Keyframe f75');

  // Stale warnings suppressed on CPU mute & duck, shown on stale ai_audio_only & keyframe_chunk
  assert.equal(byClass(rowOf('p_mute'), 'h3ct-stale-badge').length, 0, 'CPU mute must suppress stale warning in stackEl');
  assert.equal(byClass(rowOf('p_duck'), 'h3ct-stale-badge').length, 0, 'CPU duck must suppress stale warning in stackEl');
  assert.equal(byClass(rowOf('p_ai_aud'), 'h3ct-stale-badge').length, 1, 'Stale ai_audio_only must show stale warning in stackEl');
  assert.equal(byClass(rowOf('p_kf'), 'h3ct-stale-badge').length, 1, 'Stale keyframe_chunk must show stale warning in stackEl');

  // Flatten label with active CPU mute/duck -> GPU flatten / Bake edits
  const gpuBakeBtn = byClass(editor.stackEl, 'h3ct-flatten-btn')[0];
  assert.ok(gpuBakeBtn);
  assert.match(gpuBakeBtn.textContent, /Flatten & Encode Latents \(GPU\)|Bake edits/);

  // Positive gain decimal formatting (+3.5 dB)
  editor.updatePatch('b1', 'p_duck_dec', { gain_db: 3.5 });
  assert.equal(byClass(byClass(editor.stackEl, 'h3ct-stack-row').find((r) => r.dataset.patch === 'p_duck_dec'), 'h3ct-patch-badge')[0].textContent, 'Duck +3.5 dB');

  // Single unfaded non-stale keyframe_chunk -> "Instant Flatten" (matches Python check_flatten_eligibility)
  editor.state.boxes[0].patches = [{
    id: 'p_kf_only',
    kind: 'keyframe_chunk',
    in_frame: 39,
    out_frame: 85,
    guide_frame: 60,
    fade_in: 0,
    fade_out: 0,
    prompt: 'Fix hand.',
    bypass: false,
  }];
  editor.setStatus({
    ok: true,
    boxes: [{
      id: 'b1',
      status: 'done',
      created: 'T2_CURRENT',
      video: { file: { filename: 'seg_0001.mp4', v: 'T2_CURRENT' }, frames: 124, fps: 24 },
      patches: [{ id: 'p_kf_only', kind: 'keyframe_chunk', status: 'done', stale: false, created: 'PK1', base_take: 'T2_CURRENT' }],
    }],
  });
  editor.renderTrack();
  const instantBakeBtn = byClass(editor.stackEl, 'h3ct-flatten-btn')[0];
  assert.ok(instantBakeBtn);
  assert.match(instantBakeBtn.textContent, /Instant Flatten|Bake edits \(instant\)/, 'Single full-clip unfaded keyframe_chunk must show instant flatten/bake');
});

test('Fix Round 1 regressions: DOM stability during Duck drag & Keyframe typing, async queued->complete/failed still fix, invalidateStillProbe, staleRerenderBtn/renderChunk gate, empty Duck gain & regenerate audio_mode preservation', async () => {
  const doc = {
    version: 1,
    prompt: '',
    boxes: [{
      id: 'b1',
      frames: 124,
      prompt: 'Studio scene.',
      seed: 10,
      cut: true,
      patches: [
        {
          id: 'p_duck',
          kind: 'audio_patch',
          in_frame: 0,
          out_frame: 20,
          audio_mode: 'duck',
          gain_db: -12,
          bypass: false,
        },
        {
          id: 'p_kf',
          kind: 'keyframe_chunk',
          in_frame: 30,
          out_frame: 70,
          guide_frame: 45,
          exit_mode: 'keep_ending',
          audio_mode: 'regenerate',
          ref_mode: 'video_ref',
          fade_in: 0,
          fade_out: 4,
          prompt: 'Fix hand.',
          seed: 55,
          bypass: false,
        },
        {
          id: 'p_ai',
          kind: 'ai_chunk',
          in_frame: 80,
          out_frame: 110,
          exit_mode: 'keep_ending',
          audio_mode: 'regenerate',
          ref_mode: 'video_ref',
          fade_in: 0,
          fade_out: 4,
          prompt: '',
          seed: 56,
          bypass: false,
        },
      ],
    }],
  };

  let controlsValue = null;
  let resultOk = true;
  let resultState = 'complete';
  let resultError = '';
  let resultFilename = 'import_async_fixed.png';
  let stillClient;
  let seq = 0;

  const { studio, editor, host, calls } = await makeHarness(doc, {
    status: {
      ok: true,
      boxes: [{
        id: 'b1',
        status: 'done',
        created: 'T2_CURRENT',
        video: { file: { filename: 'seg_0001.mp4', v: 'T2_CURRENT' }, frames: 124, fps: 24 },
        patches: [
          { id: 'p_kf', kind: 'keyframe_chunk', status: 'stale', stale: true, created: 'PK_OLD', base_take: 'T1_OLD', active_base_take: 'T2_CURRENT' },
          { id: 'p_ai', kind: 'ai_chunk', status: 'stale', stale: true, created: 'PA_OLD', base_take: 'T1_OLD', active_base_take: 'T2_CURRENT' },
        ],
      }],
    },
    stillControlsImpl: () => controlsValue,
    // Real ComfyUI behavior: generateStill returns queued receipt immediately; recover() runs later asynchronously!
    generateStillImpl: async (req) => stillClient.generate(req),
  });

  stillClient = new StillClient({
    context: () => 'ctx-r1',
    read: () => model.parseState(host.read()),
    write: async (state) => {
      host.write(model.serialize(state));
      editor.load();
      studio.refresh();
    },
    capture: async (request) => {
      seq += 1;
      const promptId = `22222222-2222-4222-8222-${String(seq).padStart(12, '0')}`;
      return {
        ok: true,
        prompt_id: promptId,
        prompt: { '5': { class_type: 'H3C_MiniMaxH3ImageStill', inputs: {} } },
        outputs: ['h3c_still_output'],
        provenance: { frame: request.target.frame, target: request.target, prompt: request.prompt },
        request: { ...request, request_id: `req-${seq}`, workflow: { ui: {} } },
      };
    },
    request: async (url, body) => {
      if (url === '/prompt') return { prompt_id: body.prompt_id };
      if (url === '/h3c/stills/result') {
        if (!resultOk) return { ok: false, error: resultError || 'Still poll error' };
        return {
          ok: true,
          state: resultState,
          images: resultState === 'complete'
            ? [{ file: { filename: resultFilename, subfolder: 'h3_previews', type: 'output' }, batch_index: 0 }]
            : [],
          provenance: body.provenance,
        };
      }
      return { ok: true };
    },
  });

  const root = studio.pages.patch;

  // --- 1. Critical #1 (Duck slider & number input DOM identity stability + activeElement preservation) & Minor #1 (empty string -> -12) ---
  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p_duck' });
  const sliderBefore = byAria(root, 'Duck gain slider');
  const numBefore = byAria(root, 'Duck gain (dB)');
  assert.ok(sliderBefore && numBefore);

  // Simulate mid-drag: focus slider, fire input (which triggers typing commit), then force studio.refresh() / commit(false)
  sliderBefore.focus();
  sliderBefore.value = '-18.5';
  sliderBefore.fire('input');
  editor.commit(false);
  studio.refresh();
  assert.ok(byAria(root, 'Duck gain slider') === sliderBefore, 'Duck slider DOM node must stay identical across refresh/commit mid-drag');
  assert.ok(byAria(root, 'Duck gain (dB)') === numBefore, 'Duck number input DOM node must stay identical across refresh/commit');
  assert.equal(sliderBefore.isConnected, true, 'Duck slider must remain connected in DOM during drag');
  assert.ok(document.activeElement === sliderBefore);

  // Simulate mid-typing in Duck number input: focused partial value is not clobbered by background refresh
  numBefore.focus();
  numBefore.value = '-';
  studio.refresh();
  assert.ok(byAria(root, 'Duck gain (dB)') === numBefore);
  assert.equal(numBefore.value, '-', 'Focused Duck number input value must not be overwritten during refresh');

  // Minor #1: empty string in Duck number input falls back to -12 (NOT 0), and model.updatePatch('') also falls back to -12
  numBefore.value = '';
  numBefore.fire('change');
  assert.equal(editor.state.boxes[0].patches.find((p) => p.id === 'p_duck').gain_db, -12, 'Empty Duck input must fall back to -12 dB');
  assert.equal(numBefore.value, '-12');
  model.updatePatch(editor.state, 0, 'p_duck', { gain_db: '' });
  assert.equal(editor.state.boxes[0].patches.find((p) => p.id === 'p_duck').gain_db, -12, 'Model empty gain_db must fall back to -12 dB');
  numBefore.blur();

  // --- 2. Critical #1 (Keyframe Fix DOM identity stability + activeElement preservation) & Important #2 (invalidateStillProbe) ---
  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p_kf' });
  await tick();
  const guideInputBefore = byAria(root, 'Guide frame');
  const stillPromptBefore = byLabel(root, 'Still edit prompt');
  const fileInputBefore = findAll(root, (n) => n.tagName === 'INPUT' && n.type === 'file')[0];
  assert.ok(guideInputBefore && stillPromptBefore && fileInputBefore);

  // Initially disconnected -> Fix with AI disabled
  assert.equal(buttonNamed(root, 'Fix with AI').disabled, true, 'Fix with AI disabled when no still generator connected');

  // Focus Still Fix Prompt & type while triggering background probe invalidation + refresh
  stillPromptBefore.focus();
  stillPromptBefore.value = 'Repair left hand';
  stillPromptBefore.fire('input');

  // Important #2: Wire pixel still generator and call invalidateStillProbe() -> Fix with AI enables WITHOUT replacing inputs!
  controlsValue = { adapter: 'pixels', label: 'MiniMax H3 Image' };
  studio.patchInspector.invalidateStillProbe();
  await tick();
  assert.equal(buttonNamed(root, 'Fix with AI').disabled, false, 'invalidateStillProbe() must refresh Fix with AI availability');
  assert.ok(byAria(root, 'Guide frame') === guideInputBefore, 'Guide frame input DOM node must persist across refresh/probe');
  assert.ok(byLabel(root, 'Still edit prompt') === stillPromptBefore, 'Still edit prompt textarea DOM node must persist across refresh/probe');
  assert.ok(findAll(root, (n) => n.tagName === 'INPUT' && n.type === 'file')[0] === fileInputBefore, 'File input DOM node must persist so open OS picker is not detached');
  assert.equal(stillPromptBefore.value, 'Repair left hand');

  // Guide input focused mid-typing keeps partial input across refresh
  guideInputBefore.focus();
  guideInputBefore.value = '5';
  studio.refresh();
  assert.equal(guideInputBefore.value, '5', 'Focused guide frame input must preserve partial typed value across refresh');
  guideInputBefore.blur();

  // --- 3. Important #3 (staleRerenderBtn & renderChunk bypass canRender / empty-prompt checks) ---
  const staleBanner = byClass(root, 'h3cp-stale-banner')[0];
  const staleRerenderBtn = buttonNamed(staleBanner, 'Re-render patch on new take');
  assert.equal(staleBanner.hidden, false, 'Stale keyframe_chunk must show stale banner');
  assert.equal(buttonNamed(root, 'Render patch').disabled, true, 'Render patch disabled without keyframe_image');
  assert.equal(staleRerenderBtn.disabled, true, 'staleRerenderBtn must ALSO be disabled without keyframe_image');
  assert.match(staleRerenderBtn.title, /Generate or upload a guide still first/);
  const blockedRes = await studio.patchInspector.renderChunk();
  assert.equal(blockedRes, null, 'renderChunk() must refuse to queue when keyframe_image is missing');
  assert.equal(calls.queued.length, 0);

  // Empty prompt on stale ai_chunk also disables staleRerenderBtn and blocks renderChunk()
  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p_ai' });
  const staleAiBtn = buttonNamed(byClass(root, 'h3cp-stale-banner')[0], 'Re-render patch on new take');
  assert.equal(staleAiBtn.disabled, true, 'staleRerenderBtn must be disabled on empty prompt');
  assert.equal(await studio.patchInspector.renderChunk(), null, 'renderChunk() must refuse to queue on empty prompt');
  assert.equal(calls.queued.length, 0);

  // --- 4. Important #1 (async Fix Still Frame 'queued' -> 'complete', 'queued' -> 'failed', and poll error) ---
  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p_kf' });
  await tick();
  // First async run: queued -> complete
  resultOk = true;
  resultState = 'complete';
  resultError = '';
  resultFilename = 'import_async_complete_45.png';
  await studio.patchInspector.fixStillFrame();
  assert.match(root.textContent, /queued/i, 'Queued message shows while still job is pending');
  assert.equal(editor.state.boxes[0].patches.find((p) => p.id === 'p_kf').keyframe_image, null);

  await stillClient.recover();
  await tick();
  assert.equal(editor.state.boxes[0].patches.find((p) => p.id === 'p_kf').keyframe_image?.filename, 'import_async_complete_45.png');
  assert.doesNotMatch(root.textContent, /will attach automatically/i, 'Queued note must clear once async receipt completes');
  assert.match(root.textContent, /Guide still ready for f45/i, 'Completion note must appear after async recover()');
  // Once keyframe_image is populated, staleRerenderBtn is NOW enabled and queues render!
  assert.equal(buttonNamed(byClass(root, 'h3cp-stale-banner')[0], 'Re-render patch on new take').disabled, false);

  // Second async run: queued -> failed (real ComfyUI result { ok: true, state: 'failed' }) must NOT be shadowed by queued note!
  resultOk = true;
  resultState = 'failed';
  resultError = '';
  await studio.patchInspector.fixStillFrame();
  assert.match(root.textContent, /queued/i);
  await stillClient.recover();
  await tick();
  assert.doesNotMatch(root.textContent, /will attach automatically/i, 'Queued note must clear when async receipt fails');
  assert.match(root.textContent, /Still generation failed\./, 'Async failure message must surface in inspector');
  const failedStatusEl = findAll(root, (n) => n.getAttribute?.('role') === 'status' && n.textContent.includes('Still generation failed.'))[0];
  assert.ok(failedStatusEl?.classList?.contains('problem'), 'Async failure note must have .problem class');

  // Third async run: queued -> poll error ({ ok: false, error: 'VRAM OOM during still fix' }) surfaces error with .problem!
  resultOk = false;
  resultError = 'VRAM OOM during still fix';
  await studio.patchInspector.fixStillFrame();
  await stillClient.recover();
  await tick();
  assert.match(root.textContent, /VRAM OOM during still fix/, 'Poll error must surface instead of being shadowed by queued note');
  const oomStatusEl = findAll(root, (n) => n.getAttribute?.('role') === 'status' && n.textContent.includes('VRAM OOM'))[0];
  assert.ok(oomStatusEl?.classList?.contains('problem'), 'Poll error note must have .problem class');
  // Resolve that receipt to cancelled so it finishes cleanly
  resultOk = true;
  resultState = 'cancelled';
  await stillClient.recover();
  await tick();
  assert.match(root.textContent, /Still generation cancelled\./, 'Async cancellation must surface in inspector');

  // Reopen Studio after unwiring generator -> studio.open() invalidates still probe!
  controlsValue = null;
  studio.close();
  studio.open(host);
  await tick();
  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p_kf' });
  await tick();
  assert.equal(buttonNamed(root, 'Fix with AI').disabled, true, 'studio.open() must invalidate stale still generator probe');

  // --- 5. Minor #2 (switching ai_chunk <-> keyframe_chunk preserves valid audio_mode: 'regenerate') ---
  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p_kf' });
  assert.equal(editor.state.boxes[0].patches.find((p) => p.id === 'p_kf').audio_mode, 'regenerate');
  buttonNamed(byClass(root, 'h3cp-mode-switcher')[0], 'Visual AI').click();
  assert.equal(editor.state.boxes[0].patches.find((p) => p.id === 'p_kf').kind, 'ai_chunk');
  assert.equal(editor.state.boxes[0].patches.find((p) => p.id === 'p_kf').audio_mode, 'regenerate',
    'Switching keyframe_chunk -> ai_chunk must preserve audio_mode: regenerate');
  buttonNamed(byClass(root, 'h3cp-mode-switcher')[0], 'Fix frame').click();
  assert.equal(editor.state.boxes[0].patches.find((p) => p.id === 'p_kf').kind, 'keyframe_chunk');
  assert.equal(editor.state.boxes[0].patches.find((p) => p.id === 'p_kf').audio_mode, 'regenerate',
    'Switching ai_chunk -> keyframe_chunk must preserve audio_mode: regenerate');
});

test('Final Review regressions: M2 (thumbImg getAttribute src avoids redundant browser src writes) & M4 (audio_patch filters ref chips and sends patch_kind)', async () => {
  const doc = {
    version: 1,
    prompt: '',
    boxes: [{
      id: 'b1',
      frames: 124,
      cut: true,
      prompt: 'Rainy street.',
      seed: 1,
      patches: [
        {
          id: 'p_kf',
          kind: 'keyframe_chunk',
          in_frame: 39,
          out_frame: 85,
          guide_frame: 60,
          keyframe_image: { filename: 'import_keep.png', subfolder: 'h3_previews', type: 'output' },
          prompt: 'Fix hand.',
          bypass: false,
        },
        {
          id: 'p_aud',
          kind: 'audio_patch',
          in_frame: 10,
          out_frame: 30,
          audio_mode: 'ai_audio_only',
          prompt: 'Rain and thunder.',
          bypass: false,
        },
      ],
    }],
  };

  const sentChunkEdits = [];
  const { studio, editor, host } = await makeHarness(doc, {
    chunkEditImpl: async (payload) => {
      sentChunkEdits.push(payload);
      return { ok: true, prompt: 'Heavy thunder and rain with @audio1.', exit_mode: 'keep_ending', audio_mode: 'regenerate', loosen_ref: true, note: 'Audio updated.' };
    },
  });
  host.connected = () => ({
    images: [{ name: 'image1', title: 'Hero' }],
    audios: [{ name: 'audio1', title: 'Voice A' }, { name: 'audio2', title: 'Voice B' }],
    videos: [{ name: 'video1', title: 'Ref Video' }],
    video_audios: [{ name: 'video_audio1', title: 'Ref Video Audio' }],
  });

  // M2: Browser-like HTMLImageElement where .src getter returns absolute URL while getAttribute('src') returns relative
  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p_kf' });
  const thumbImg = findAll(studio.pages.patch, (n) => n.tagName === 'IMG')[0];
  assert.ok(thumbImg);
  let srcSetCount = 0;
  let rawAttr = thumbImg.getAttribute('src');
  Object.defineProperty(thumbImg, 'src', {
    configurable: true,
    get() { return rawAttr ? `http://localhost:8188${rawAttr}` : ''; },
    set(val) {
      srcSetCount += 1;
      rawAttr = String(val);
      thumbImg.attributes.set('src', rawAttr);
    },
  });
  // First render with absolute getter already matches getAttribute('src') === nextSrc -> ZERO redundant writes!
  studio.patchInspector.render();
  studio.patchInspector.render();
  studio.patchInspector.render();
  assert.equal(srcSetCount, 0, 'M2: repeated renders with unchanged keyframe_image must not reassign img.src');
  // Changing keyframe_image triggers exactly 1 src assignment, then 0 on subsequent re-renders
  editor.updatePatch('b1', 'p_kf', {
    keyframe_image: { filename: 'import_next.png', subfolder: 'h3_previews', type: 'output' },
  });
  studio.patchInspector.render();
  studio.patchInspector.render();
  assert.equal(srcSetCount, 1, 'M2: changing keyframe_image assigns img.src once and does not thrash');

  // M4: audio_patch (ai_audio_only) filters reference chips to audio slots ONLY and sends patch_kind: 'audio_patch'
  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p_aud' });
  const chipLabels = findAll(studio.patchInspector.chipsEl, (n) => n.tagName === 'BUTTON').map((b) => b.textContent);
  assert.deepEqual(chipLabels, ['@audio1', '@audio2'], 'M4: audio_patch chips must only include @audioN slots');

  studio.patchInspector.aiInput.value = 'Louder thunder';
  await studio.patchInspector.askAi();
  assert.equal(sentChunkEdits.length, 1);
  assert.equal(sentChunkEdits[0].patch_kind, 'audio_patch', 'M4: askAi must send patch_kind to /h3c/story/chunk-edit');
});

test('Multi-anchor keyframe_guides: model validation, legacy migration, trim/split rebasing, PatchInspector controls, prompt persistence across reload, and async (patch, frame) receipt matching', async () => {
  // 1. Model normalization, legacy migration, ordering, and duplicate/out-of-range rejection
  const s = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [{ id: 'b1', frames: 124, prompt: 'Dance studio.', seed: 1, cut: true, first: '', last: '' }],
  }));

  // Legacy single-anchor normalizes into a single-entry keyframe_guides list
  const legacyId = model.addPatch(s, 0, {
    id: 'p_legacy',
    kind: 'keyframe_chunk',
    in_frame: 10,
    out_frame: 40,
    guide_frame: 22,
    keyframe_image: { filename: 'legacy_22.png', subfolder: 'h3_previews', type: 'output' },
  });
  const legacyPatch = s.boxes[0].patches.find((p) => p.id === legacyId);
  assert.deepEqual(legacyPatch.keyframe_guides, [
    { frame: 22, image: { filename: 'legacy_22.png', subfolder: 'h3_previews', type: 'output' }, retouch_prompt: '' },
  ]);
  assert.equal(legacyPatch.guide_frame, 22);
  assert.equal(legacyPatch.keyframe_image.filename, 'legacy_22.png');

  // Unsorted multi-anchor keyframe_guides sorts ascending and preserves retouch_prompt
  const multiId = model.addPatch(s, 0, {
    id: 'p_multi',
    kind: 'keyframe_chunk',
    in_frame: 50,
    out_frame: 110,
    keyframe_guides: [
      { frame: 90, image: { filename: 'g90.png', subfolder: 'h3_previews', type: 'output' }, retouch_prompt: 'Raise right arm' },
      { frame: 60, image: null, retouch_prompt: 'Fix left hand' },
    ],
  });
  const multiPatch = s.boxes[0].patches.find((p) => p.id === multiId);
  assert.deepEqual(multiPatch.keyframe_guides.map((g) => g.frame), [60, 90]);
  assert.equal(multiPatch.keyframe_guides[0].retouch_prompt, 'Fix left hand');
  assert.equal(multiPatch.keyframe_guides[1].retouch_prompt, 'Raise right arm');
  assert.equal(multiPatch.guide_frame, 60);

  // Duplicate and out-of-range frames are rejected in strict mode
  assert.throws(() => model.updatePatch(s, 0, multiId, {
    keyframe_guides: [
      { frame: 60, image: null, retouch_prompt: '' },
      { frame: 60, image: null, retouch_prompt: '' },
    ],
  }), /duplicate frame/i);
  assert.throws(() => model.updatePatch(s, 0, multiId, {
    keyframe_guides: [{ frame: 110, image: null, retouch_prompt: '' }],
  }), /within \[50, 110\)/);
  assert.throws(() => model.updatePatch(s, 0, multiId, {
    keyframe_guides: [{ frame: 49, image: null, retouch_prompt: '' }],
  }), /within \[50, 110\)/);

  // 2. Split (rendered & unrendered) and trim/length rebase shift/prune all keyframe_guides entries
  const splitRendered = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [{
      id: 'b1',
      frames: 124,
      prompt: 'Studio.',
      seed: 1,
      cut: true,
      patches: [{
        id: 'p_kf',
        kind: 'keyframe_chunk',
        in_frame: 20,
        out_frame: 100,
        keyframe_guides: [
          { frame: 30, image: { filename: 'f30.png', subfolder: 'h3_previews', type: 'output' }, retouch_prompt: 'Pose A' },
          { frame: 55, image: { filename: 'f55.png', subfolder: 'h3_previews', type: 'output' }, retouch_prompt: 'Pose B' },
          { frame: 85, image: { filename: 'f85.png', subfolder: 'h3_previews', type: 'output' }, retouch_prompt: 'Pose C' },
        ],
      }],
    }],
  }));
  model.splitClipAt(splitRendered, 0, 60, 'TAKE_1');
  assert.deepEqual(splitRendered.boxes[0].patches[0].keyframe_guides.map((g) => g.frame), [30, 55]);
  assert.deepEqual(splitRendered.boxes[1].patches[0].keyframe_guides.map((g) => g.frame), [85]);
  assert.equal(splitRendered.boxes[1].patches[0].guide_frame, 85);

  // Unrendered split with trim_in=10 at f=60 shifts left by -10 and right by -60
  const splitUnrendered = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [{
      id: 'b1',
      frames: 124,
      trim_in: 10,
      trim_out: 110,
      prompt: 'Studio.',
      seed: 1,
      cut: true,
      patches: [{
        id: 'p_kf',
        kind: 'keyframe_chunk',
        in_frame: 20,
        out_frame: 100,
        keyframe_guides: [
          { frame: 25, image: { filename: 'f25.png', subfolder: 'h3_previews', type: 'output' }, retouch_prompt: 'Left' },
          { frame: 75, image: { filename: 'f75.png', subfolder: 'h3_previews', type: 'output' }, retouch_prompt: 'Right' },
        ],
      }],
    }],
  }));
  model.splitClipAt(splitUnrendered, 0, 60);
  assert.deepEqual(splitUnrendered.boxes[0].patches[0].keyframe_guides.map((g) => g.frame), [15]);
  assert.deepEqual(splitUnrendered.boxes[1].patches[0].keyframe_guides.map((g) => g.frame), [15]);

  // 3. PatchInspector: no _stillFixPrompts, multi-anchor add/select/retouch/upload/clear/remove, reload persistence, async (patch, frame) attachment
  const doc = {
    version: 1,
    prompt: '',
    boxes: [{
      id: 'b1',
      frames: 124,
      prompt: 'Dance studio.',
      seed: 7,
      cut: true,
      patches: [{
        id: 'p_kf',
        kind: 'keyframe_chunk',
        in_frame: 30,
        out_frame: 86,
        guide_frame: 40,
        prompt: 'Keep smooth dance motion.',
        bypass: false,
      }],
    }],
  };

  let stillClient;
  let seq = 0;
  const generatedByFrame = new Map();
  const { studio, editor, host } = await makeHarness(doc, {
    status: {
      ok: true,
      boxes: [{ id: 'b1', status: 'done', created: 'T1', video: { file: { filename: 'seg_0001.mp4', v: 'T1' }, frames: 124, fps: 24 } }],
    },
    stillControlsImpl: { adapter: 'pixels', label: 'MiniMax H3 Image' },
    generateStillImpl: async (req) => stillClient.generate(req),
    importGuideImpl: async (file) => ({
      filename: `import_uploaded_${file.name}`,
      subfolder: 'h3_previews',
      type: 'output',
    }),
  });

  stillClient = new StillClient({
    context: () => 'ctx-multi',
    read: () => model.parseState(host.read()),
    write: async (state) => {
      host.write(model.serialize(state));
      editor.load();
      studio.refresh();
    },
    capture: async (request) => {
      seq += 1;
      const promptId = `33333333-3333-4333-8333-${String(seq).padStart(12, '0')}`;
      generatedByFrame.set(promptId, request.target.frame);
      return {
        ok: true,
        prompt_id: promptId,
        prompt: { '5': { class_type: 'H3C_MiniMaxH3ImageStill', inputs: {} } },
        outputs: ['h3c_still_output'],
        provenance: { frame: request.target.frame, target: request.target, prompt: request.prompt },
        request: { ...request, request_id: `req-${seq}`, workflow: { ui: {} } },
      };
    },
    request: async (url, body) => {
      if (url === '/prompt') return { prompt_id: body.prompt_id };
      if (url === '/h3c/stills/result') {
        const targetFrame = generatedByFrame.get(body.prompt_id) ?? body.provenance?.frame ?? 0;
        return {
          ok: true,
          state: 'complete',
          images: [{ file: { filename: `import_fixed_f${targetFrame}.png`, subfolder: 'h3_previews', type: 'output' }, batch_index: 0 }],
          provenance: body.provenance,
        };
      }
      return { ok: true };
    },
  });

  // _stillFixPrompts must be removed from PatchInspector
  assert.equal('_stillFixPrompts' in studio.patchInspector, false, 'PatchInspector must not keep ephemeral _stillFixPrompts map');

  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p_kf' });
  await tick();
  const root = studio.pages.patch;

  // Type retouch prompt for anchor f40 -> persisted directly in timeline state
  const stillPromptEl = byLabel(root, 'Still edit prompt');
  stillPromptEl.value = 'Fix left wrist at f40';
  stillPromptEl.fire('input');
  assert.equal(editor.state.boxes[0].patches[0].keyframe_guides[0].retouch_prompt, 'Fix left wrist at f40');

  // Add second anchor at playhead f68
  editor.setPlayhead(68);
  buttonNamed(root, '+ Add anchor').click();
  const guidesAfterAdd = editor.state.boxes[0].patches[0].keyframe_guides;
  assert.deepEqual(guidesAfterAdd.map((g) => g.frame), [40, 68]);

  // Type distinct retouch prompt for anchor f68
  stillPromptEl.value = 'Fix right elbow at f68';
  stillPromptEl.fire('input');
  assert.equal(editor.state.boxes[0].patches[0].keyframe_guides[1].retouch_prompt, 'Fix right elbow at f68');

  // Upload still for anchor f40 by selecting chip f40
  const chip40 = findAll(root, (n) => n.dataset?.guideFrame === '40')[0];
  assert.ok(chip40, 'Anchor chip f40 must exist');
  chip40.click();
  assert.equal(stillPromptEl.value, 'Fix left wrist at f40');
  const fileInput = findAll(root, (n) => n.tagName === 'INPUT' && n.type === 'file')[0];
  fileInput.files = [{ name: 'anchor40.png', type: 'image/png' }];
  fileInput.fire('change');
  await tick();
  assert.equal(editor.state.boxes[0].patches[0].keyframe_guides[0].image.filename, 'import_uploaded_anchor40.png');
  assert.equal(editor.state.boxes[0].patches[0].keyframe_guides[1].image, null);

  // Select chip f68 and run async Fix with AI -> StillClient.recover() attaches ONLY to frame 68!
  const chip68 = findAll(root, (n) => n.dataset?.guideFrame === '68')[0];
  assert.ok(chip68, 'Anchor chip f68 must exist');
  chip68.click();
  assert.equal(stillPromptEl.value, 'Fix right elbow at f68');
  await studio.patchInspector.fixStillFrame();
  await stillClient.recover();
  await tick();
  const liveGuides = editor.state.boxes[0].patches[0].keyframe_guides;
  assert.equal(liveGuides[0].image.filename, 'import_uploaded_anchor40.png', 'Anchor f40 image must remain intact');
  assert.equal(liveGuides[1].image.filename, 'import_fixed_f68.png', 'Async still must attach to matching frame 68');

  // Multi-anchor badge in stackEl shows both frames
  assert.equal(editor.patchLaneLabel(editor.state.boxes[0].patches[0]), 'Keyframe f40, f68');

  // Simulate full page reload from serialized timeline JSON -> both retouch prompts & images restore!
  const serializedAfterEdits = host.read();
  const reloaded = await makeHarness(JSON.parse(serializedAfterEdits), {
    status: {
      ok: true,
      boxes: [{ id: 'b1', status: 'done', created: 'T1', video: { file: { filename: 'seg_0001.mp4', v: 'T1' }, frames: 124, fps: 24 } }],
    },
  });
  reloaded.studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p_kf' });
  await tick();
  const reloadedPromptEl = byLabel(reloaded.studio.pages.patch, 'Still edit prompt');
  assert.equal(reloadedPromptEl.value, 'Fix left wrist at f40', 'Anchor f40 retouch_prompt must survive full reload');
  findAll(reloaded.studio.pages.patch, (n) => n.dataset?.guideFrame === '68')[0].click();
  assert.equal(reloadedPromptEl.value, 'Fix right elbow at f68', 'Anchor f68 retouch_prompt must survive full reload');

  // Clear clears ONLY f68 image; Remove anchor removes f68 and keeps f40
  buttonNamed(reloaded.studio.pages.patch, 'Clear').click();
  assert.equal(reloaded.editor.state.boxes[0].patches[0].keyframe_guides[0].image.filename, 'import_uploaded_anchor40.png');
  assert.equal(reloaded.editor.state.boxes[0].patches[0].keyframe_guides[1].image, null);
  buttonNamed(reloaded.studio.pages.patch, 'Remove anchor').click();
  assert.deepEqual(reloaded.editor.state.boxes[0].patches[0].keyframe_guides.map((g) => g.frame), [40]);
  assert.equal(buttonNamed(reloaded.studio.pages.patch, 'Remove anchor').disabled, true, 'Cannot remove the last remaining anchor');
});
