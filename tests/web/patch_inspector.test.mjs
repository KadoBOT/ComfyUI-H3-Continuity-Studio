import test from 'node:test';
import assert from 'node:assert/strict';
import { buttonNamed, findAll, installDom } from './fake_dom.mjs';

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
  proto.click = function click() {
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
}

const byClass = (root, name) => findAll(root, (node) => node.classList?.contains(name));
const byAria = (root, label) => findAll(root, (node) => node.getAttribute?.('aria-label') === label)[0];
const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

async function makeHarness(doc, {
  status = null,
  chunkEditImpl = null,
  takesImpl = null,
  flattenImpl = null,
  storySettings = { preferred_backend: 'comfy_node', chunk_media_mode: 'auto' },
  connected = { images: [{ name: 'image1', kind: 'image', title: 'Hero' }], audios: [], videos: [], video_audios: [] },
} = {}) {
  setupStudioDom();
  const [{ Studio }, { TimelineEditor }, { PatchInspector }, model] = await Promise.all([
    import('../../web/h3c_studio.mjs'),
    import('../../web/h3c_timeline_editor.mjs'),
    import('../../web/h3c_patch_inspector.mjs'),
    import('../../web/h3c_timeline_model.mjs'),
  ]);

  const calls = {
    queued: [],
    chunkEdit: [],
    takes: [],
    flatten: [],
    savedSettings: [],
  };

  let currentSettings = { ...storySettings };
  const storyClient = {
    getTemplates: async () => ({ ok: true, templates: [] }),
    loadSettings: async () => ({
      ok: true,
      active_backend: currentSettings.preferred_backend || 'comfy_node',
      settings: { ...currentSettings },
      hosts: [],
      has_key: false,
      chunk_media_route: {
        mode: currentSettings.chunk_media_mode === 'auto' ? 'video' : currentSettings.chunk_media_mode,
        reason: 'Qwen 3.5 native video support',
      },
    }),
    saveSettings: async (payload) => {
      calls.savedSettings.push(payload);
      currentSettings = { ...currentSettings, ...payload };
      return {
        ok: true,
        active_backend: currentSettings.preferred_backend || 'comfy_node',
        settings: { ...currentSettings },
      };
    },
    chunkEdit: async (payload) => {
      calls.chunkEdit.push(payload);
      if (chunkEditImpl) return chunkEditImpl(payload);
      return {
        ok: true,
        prompt: 'In @chunk, warm lantern light glows across the wooden table.',
        exit_mode: 'keep_ending',
        audio_mode: 'keep_original',
        loosen_ref: false,
        note: 'Localized lighting fix keeping original ending and audio.',
        media_route: { mode: payload.chunk_media_mode === 'keyframes' ? 'keyframes' : 'video', reason: 'Qwen 3.5 video frames' },
      };
    },
  };

  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(value) { this.text = value; },
    context: () => 39,
    connected: () => connected,
    viewUrl: (file) => `/view?filename=${file.filename}`,
    changed() {},
    undoStep() {},
    refresh() {},
    sequenceName: () => 'test-seq',
    hasVideo: () => true,
    history: { canUndo: false, canRedo: false, entries: [], index: 0, endGroup() {} },
    watch: () => ({ running: false, preview: null }),
    runningBox: () => null,
    title: () => 'Test Sequence',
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
    flatten: async (body) => {
      calls.flatten.push(body);
      if (flattenImpl) return flattenImpl(body);
      return { ok: true, mode: 'instant', box: body.box, index: 1, frames: 124, cleared_patches: [] };
    },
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
  return { studio, editor, host, calls, PatchInspector, model };
}

test('Studio.inspect({ kind: "patch" }) renders PatchInspector with M1 controls, multi-turn AI Assist (zero GPU), Render Chunk, Bypass, Promote, Delete, and Patch Takes', async () => {
  const doc = {
    version: 1,
    prompt: '',
    boxes: [{
      id: 'b1',
      frames: 124,
      prompt: 'Mara walks through the kitchen.',
      seed: 101,
      cut: true,
      first: '',
      last: '',
      patches: [{
        id: 'p1',
        kind: 'ai_chunk',
        in_frame: 20,
        out_frame: 60,
        snapped_start: 5,
        snapped_end: 68,
        exit_mode: 'keep_ending',
        audio_mode: 'keep_original',
        ref_mode: 'video_ref',
        fade_in: 0,
        fade_out: 4,
        bypass: false,
        seed: 777,
        seed_mode: 'fixed',
        prompt: 'In @chunk, Mara glances at the door.',
        ai_history: [],
      }],
    }],
  };

  const patchTakesData = {
    in_use: { created: '2026-11-10T12:00:00', seed: 777, rating: 4, tag: 'clean' },
    takes: [
      {
        folder: 'takes/patch@p1_1',
        created: '2026-11-10T11:55:00',
        seed: 888,
        usable: true,
        why: '',
        bytes: 204800,
        rating: 0,
        tag: '',
        video: { filename: 'patch@p1.mp4', subfolder: 'h3_sequences/test-seq/takes/patch@p1_1', type: 'output' },
      },
    ],
  };

  let turnCounter = 0;
  const initialStatus = {
    ok: true,
    message: 'All rendered.',
    boxes: [{
      id: 'b1',
      status: 'done',
      created: '2026-11-10T11:00:00',
      video: { file: { filename: 'seg_0001.mp4', v: '2026-11-10T11:00:00' }, frames: 124, fps: 24 },
      patches: [{ id: 'p1', kind: 'ai_chunk', status: 'done', stale: false, created: '2026-11-10T12:00:00', base_take: '2026-11-10T11:00:00' }],
    }],
  };
  const { studio, editor, calls } = await makeHarness(doc, {
    status: initialStatus,
    chunkEditImpl: async (payload) => {
      turnCounter += 1;
      if (turnCounter === 1) {
        return {
          ok: true,
          prompt: 'In @chunk, she smiles warmly and lifts the mug.',
          exit_mode: 'keep_ending',
          audio_mode: 'keep_original',
          loosen_ref: false,
          note: 'Subtle expression fix.',
          media_route: { mode: 'video', reason: 'Qwen 3.5 native video' },
        };
      }
      return {
        ok: true,
        prompt: 'She turns sharply and says <d>[English] Wait outside!</d>',
        exit_mode: 'continue_to_end',
        audio_mode: 'regenerate',
        loosen_ref: true,
        note: 'Dialogue change: loosened @chunk ref and switched to Edit & Continue to End.',
        media_route: { mode: 'keyframes', reason: 'Manual keyframes override' },
      };
    },
    takesImpl: async (action, body) => {
      if (action === 'list' && body.patch === 'p1') {
        return { ok: true, busy: false, patch: patchTakesData };
      }
      if (action === 'use' || action === 'rate') return { ok: true };
      if (action === 'delete') return { ok: true, count: 1, bytes: 204800, protected_by_checkpoints: 0 };
      return { ok: true, busy: false, box: { in_use: null, takes: [] }, bridge: null };
    },
  });

  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p1' });
  await tick();

  assert.ok(studio.patchInspector, 'Studio must mount real PatchInspector');
  assert.equal(studio.pages.patch.hidden, false);
  const root = studio.pages.patch;

  // Range + snapped 17f window readout
  assert.match(root.textContent, /f20[–-]f?60/);
  assert.match(root.textContent, /f5[–-]f?68/);

  // @chunk chip inserts @chunk into prompt textarea
  const promptEl = byAria(root, 'Patch prompt');
  assert.ok(promptEl, 'Direct H3 Prompt textarea must exist');
  assert.equal(promptEl.value, 'In @chunk, Mara glances at the door.');
  const chunkChip = buttonNamed(root, '@chunk');
  promptEl.value = 'Warm glow on ';
  promptEl.fire('input');
  chunkChip.click();
  assert.match(promptEl.value, /@chunk/);
  assert.equal('active_take' in JSON.parse(editor.host.text).boxes[0].patches[0], false);

  // Built-in Exit Mode, Audio Mode, Loosen ref, Fade In/Out, Takes 1..6, Seed
  const exitSelect = byAria(root, 'Exit mode');
  assert.deepEqual(exitSelect.options.map((o) => [o.value, o.textContent]), [
    ['keep_ending', 'Keep Ending'],
    ['continue_to_end', 'Edit & Continue to End'],
  ]);
  const audioSelect = byAria(root, 'Audio mode');
  assert.equal(audioSelect.value, 'keep_original');
  assert.deepEqual(audioSelect.options.map((o) => [o.value, o.textContent]), [
    ['keep_original', 'Keep Original Audio'],
    ['regenerate', 'Regenerate Video + Audio'],
  ]);
  const loosenCheck = byAria(root, 'Loosen / drop @chunk ref');
  assert.equal(loosenCheck.checked, false);
  const fadeIn = byAria(root, 'Fade In');
  const fadeOut = byAria(root, 'Fade Out');
  assert.equal(fadeIn.value, '0');
  assert.equal(fadeOut.value, '4');
  assert.equal(fadeIn.min, '0');
  assert.equal(fadeIn.max, '12');
  assert.equal(fadeOut.min, '0');
  assert.equal(fadeOut.max, '12');
  const takesSelect = byAria(root, 'Patch takes');
  assert.deepEqual(takesSelect.options.map((o) => o.value), ['1', '2', '3', '4', '5', '6']);

  // Multi-turn AI Assist (Turn 1 + Turn 2) populates prompt + toggles and NEVER queues GPU
  const mediaModeSelect = byAria(root, 'Chunk media mode');
  assert.deepEqual(mediaModeSelect.options.map((o) => o.value), ['auto', 'video_audio', 'video', 'keyframes']);
  const aiInput = byAria(root, 'AI Assist instruction');
  const askBtn = buttonNamed(root, 'Ask AI');
  aiInput.value = 'Make her smile warmly';
  askBtn.click();
  await tick();
  assert.equal(calls.chunkEdit.length, 1);
  assert.equal(calls.queued.length, 0, 'AI Assist Turn 1 must NEVER auto-queue GPU');
  assert.equal(promptEl.value, 'In @chunk, she smiles warmly and lifts the mug.');
  assert.match(byClass(root, 'h3cp-media-route')[0].textContent, /video/i);
  assert.equal(editor.state.boxes[0].patches[0].ai_history.length, 2);

  // Turn 2 with keyframes override flips exit_mode, audio_mode, loosen_ref and sends prior history
  mediaModeSelect.value = 'keyframes';
  mediaModeSelect.fire('change');
  aiInput.value = 'Change her dialogue to Wait outside!';
  askBtn.click();
  await tick();
  assert.equal(calls.chunkEdit.length, 2);
  assert.equal(calls.chunkEdit[1].chunk_media_mode, 'keyframes');
  assert.equal(calls.chunkEdit[1].history.length, 2);
  assert.equal(calls.queued.length, 0, 'AI Assist Turn 2 must NEVER auto-queue GPU');
  assert.equal(exitSelect.value, 'continue_to_end');
  assert.equal(audioSelect.value, 'regenerate');
  assert.equal(loosenCheck.checked, true);
  assert.equal(editor.state.boxes[0].patches[0].ref_mode, 'no_video_ref');
  assert.match(byClass(root, 'h3cp-media-route')[0].textContent, /keyframes/i);
  assert.match(root.textContent, /f5[–-]f?124/, 'Snapped window updates to end of clip for continue_to_end');

  // Render Chunk queues count=2 batch via queueBatchTarget with patchId
  takesSelect.value = '2';
  takesSelect.fire('change');
  buttonNamed(root, 'Render Chunk').click();
  await tick();
  assert.equal(calls.queued.length, 2, 'Render Chunk with Takes=2 queues 2 patch renders');
  assert.equal(calls.queued[0][5], 'p1');
  assert.equal(calls.queued[0][6].deferFullVideo, true);
  assert.equal(calls.queued[1][6].deferFullVideo, false);

  // Embedded Patch TakesPanel lists, swaps, rates, and deletes without writing active_take
  editor.setStatus(structuredClone(initialStatus));
  studio.refresh();
  await tick();
  assert.ok(calls.takes.some(([action, body]) => action === 'list' && body.patch === 'p1'));
  const patchTakesRoot = byClass(root, 'h3ctk-root')[0];
  assert.ok(patchTakesRoot && !patchTakesRoot.hidden, 'Embedded Patch TakesPanel must be visible');
  buttonNamed(patchTakesRoot, 'Use').click();
  await tick();
  const useCall = calls.takes.find(([action, body]) => action === 'use' && body.patch === 'p1');
  assert.ok(useCall, 'Patch Takes Use must send patch id');
  assert.equal(editor.state.boxes[0].patches[0].seed, 888);
  assert.equal('active_take' in JSON.parse(editor.host.text).boxes[0].patches[0], false);

  // Rate & Delete other takes on Patch TakesPanel
  editor.setStatus(structuredClone(initialStatus));
  studio.refresh();
  await tick();
  const starBtn = findAll(patchTakesRoot, (n) => n.classList?.contains('h3ctk-star'))[0];
  starBtn.click();
  await tick();
  assert.ok(calls.takes.some(([action, body]) => action === 'rate' && body.created));
  buttonNamed(patchTakesRoot, 'Delete other takes').click();
  await tick();
  assert.ok(calls.takes.some(([action, body]) => action === 'delete' && body.scope === 'other' && body.patch === 'p1'));

  // Bypass A/B toggle
  const bypassBtn = findAll(root, (n) => n.tagName === 'BUTTON' && /Bypass/i.test(n.textContent))[0];
  assert.ok(bypassBtn);
  bypassBtn.click();
  assert.equal(editor.state.boxes[0].patches[0].bypass, true);
  assert.equal(bypassBtn.getAttribute('aria-pressed'), 'true');
  bypassBtn.click();
  assert.equal(editor.state.boxes[0].patches[0].bypass, false);

  // Promote to Clip splits around [20, 60) -> 3 clips
  const beforePromote = editor.host.text;
  buttonNamed(root, 'Promote to Clip').click();
  assert.equal(editor.state.boxes.length, 3);
  assert.equal(editor.state.boxes[1].source_take, '2026-11-10T12:00:00');
  assert.equal(studio.inspectorTarget.kind, 'clip');

  // Restore & test Delete Patch
  editor.host.text = beforePromote;
  editor.load();
  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p1' });
  buttonNamed(studio.pages.patch, 'Delete Patch').click();
  assert.equal(editor.state.boxes[0].patches, undefined);
  assert.equal(studio.inspectorTarget.kind, 'clip');
});

test('PatchInspector renders stale base_take banner + one-click "Re-render patch on new take" CTA and supports M2 extension registries', async () => {
  const doc = {
    version: 1,
    prompt: '',
    boxes: [{
      id: 'b1',
      frames: 124,
      prompt: 'Kitchen.',
      seed: 101,
      cut: true,
      patches: [
        {
          id: 'p_stale',
          kind: 'ai_chunk',
          in_frame: 17,
          out_frame: 51,
          exit_mode: 'keep_ending',
          audio_mode: 'keep_original',
          ref_mode: 'video_ref',
          fade_in: 0,
          fade_out: 4,
          bypass: false,
          seed: 555,
          prompt: 'In @chunk, dim the lamp.',
        },
        {
          id: 'p_kf',
          kind: 'keyframe_chunk',
          in_frame: 68,
          out_frame: 102,
          guide_frame: 80,
          exit_mode: 'keep_ending',
          audio_mode: 'keep_original',
          ref_mode: 'video_ref',
          fade_in: 0,
          fade_out: 4,
          bypass: false,
          seed: 556,
          prompt: 'Match guide frame.',
        },
        {
          id: 'p_aud',
          kind: 'audio_patch',
          in_frame: 0,
          out_frame: 17,
          audio_mode: 'duck',
          gain_db: -12,
          fade_in: 0,
          fade_out: 0,
          bypass: false,
        },
      ],
    }],
  };

  const { studio, calls } = await makeHarness(doc, {
    status: {
      ok: true,
      message: 'All rendered.',
      boxes: [{
        id: 'b1',
        status: 'done',
        created: 'T2_NEW_BASE',
        video: { file: { filename: 'seg_0001.mp4', v: 'T2_NEW_BASE' }, frames: 124, fps: 24 },
        patches: [
          {
            id: 'p_stale',
            kind: 'ai_chunk',
            status: 'stale',
            stale: true,
            created: 'P1_OLD',
            base_take: 'T1_OLD_BASE',
            active_base_take: 'T2_NEW_BASE',
          },
        ],
      }],
    },
  });

  // 1. Stale base_take banner + one-click CTA
  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p_stale' });
  const root = studio.pages.patch;
  const staleBanner = byClass(root, 'h3cp-stale-banner')[0];
  assert.ok(staleBanner && !staleBanner.hidden, 'Stale banner must render on base_take mismatch');
  assert.equal(staleBanner.getAttribute('role'), 'alert');
  const rerenderCta = buttonNamed(staleBanner, 'Re-render patch on new take');
  rerenderCta.click();
  await tick();
  assert.equal(calls.queued.length, 1);
  assert.equal(calls.queued[0][5], 'p_stale');

  // 2. M2 registerAudioMode extension point (CPU duck: hides Render GPU button & Exit Mode, suppresses stale)
  studio.patchInspector.registerAudioMode('duck', {
    label: 'Duck Audio',
    kinds: ['audio_patch'],
    usesGpu: false,
    suppressStale: true,
    renderControls(container, { patch }) {
      const span = document.createElement('span');
      span.className = 'm2-duck-custom';
      span.textContent = `Gain ${patch.gain_db} dB`;
      container.append(span);
    },
  });
  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p_aud' });
  assert.match(root.textContent, /Gain -12 dB/);
  const renderBtnOnDuck = findAll(root, (n) => n.classList?.contains('h3cp-render-btn') && !n.hidden);
  assert.equal(renderBtnOnDuck.length, 0, 'CPU audio mode hides GPU Render button');

  // 3. M2 registerKindSection extension point (keyframe_chunk blocks render until keyframe_image exists)
  studio.patchInspector.registerKindSection('keyframe_chunk', {
    label: 'Keyframe Fix',
    canRender(patch) {
      return patch.keyframe_image ? { ok: true } : { ok: false, reason: 'Generate or upload a guide still first' };
    },
    render(container, { patch }) {
      const note = document.createElement('p');
      note.className = 'm2-kf-custom';
      note.textContent = `Guide Frame: f${patch.guide_frame}`;
      container.append(note);
    },
  });
  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p_kf' });
  assert.match(root.textContent, /Guide Frame: f80/);
  const renderBtnOnKf = byClass(root, 'h3cp-render-btn')[0];
  assert.equal(renderBtnOnKf.disabled, true);
  assert.match(renderBtnOnKf.title, /Generate or upload a guide still first/);
});

test('Studio AI settings renders chunk_media_mode selector + resolved route caption and saves via StoryClient', async () => {
  const doc = {
    version: 1,
    prompt: '',
    boxes: [{ id: 'b1', frames: 124, prompt: 'Test.', seed: 1, cut: true }],
  };
  const { studio, calls } = await makeHarness(doc, {
    storySettings: { preferred_backend: 'comfy_node', chunk_media_mode: 'video_audio' },
  });
  await tick();
  const modeSel = byAria(studio.storyPage, 'Chunk media mode');
  assert.ok(modeSel, 'AI Settings must include Chunk media mode select');
  assert.deepEqual(modeSel.options.map((o) => [o.value, o.textContent]), [
    ['auto', 'Auto'],
    ['video_audio', 'Video+Audio'],
    ['video', 'Video'],
    ['keyframes', 'Keyframes'],
  ]);
  assert.equal(modeSel.value, 'video_audio');
  const routeCaption = byClass(studio.storyPage, 'h3cx-chunk-media-route')[0];
  assert.ok(routeCaption && routeCaption.textContent.length > 0);
  modeSel.value = 'keyframes';
  modeSel.fire('change');
  buttonNamed(studio.storyPage, 'Save AI settings').click();
  await tick();
  assert.equal(calls.savedSettings.at(-1)?.chunk_media_mode, 'keyframes');
});

test('Takes "Add to Comp" creates kind:"take" patch with zero GPU render, stackEl shows Base + Promoted Takes + AI Patches + Legacy Layers + transparent Flatten, and BOTH trackEl & TrackEditor.clip show badges/stripes', async () => {
  const doc = {
    version: 1,
    prompt: '',
    requires: ['timeline-tracks-1', 'video-layers-1'],
    tracks: [{ id: 'v1', type: 'video', name: 'Video 1' }],
    boxes: [{
      id: 'b1',
      track: 'v1',
      start: 0,
      frames: 124,
      prompt: 'Street.',
      seed: 1,
      cut: true,
      layers: [{ id: 'b1v1', seed: 2, prompt: 'Alt angle.', first: '', last: '', previews: [], memory: 'off', memories: [], dialogue: 'cues' }],
      switch: { cuts: [{ at: 40, to: 'b1v1' }], fade: 6, sound: 'screen' },
      patches: [{
        id: 'p_ai',
        kind: 'ai_chunk',
        in_frame: 68,
        out_frame: 102,
        exit_mode: 'keep_ending',
        audio_mode: 'keep_original',
        ref_mode: 'video_ref',
        fade_in: 0,
        fade_out: 4,
        bypass: false,
        seed: 55,
        prompt: 'In @chunk, red coat.',
      }],
    }],
  };

  const savedClipTake = {
    folder: 'takes/seg_0001_old',
    created: '2026-11-09T08:15:00',
    seed: 99,
    usable: true,
    why: '',
    bytes: 512000,
    rating: 5,
    tag: 'best smile',
    video: { filename: 'seg_0001.mp4', subfolder: 'h3_sequences/test-seq/takes/seg_0001_old', type: 'output' },
  };

  let flattenModeToReturn = 'gpu';
  const { editor, calls } = await makeHarness(doc, {
    status: {
      ok: true,
      message: 'All rendered.',
      boxes: [{
        id: 'b1',
        status: 'done',
        created: 'T2_CURRENT',
        video: { file: { filename: 'seg_0001.mp4', v: 'T2_CURRENT' }, frames: 124, fps: 24 },
        patches: [{ id: 'p_ai', kind: 'ai_chunk', status: 'stale', stale: true, created: 'P_OLD', base_take: 'T1_OLD', active_base_take: 'T2_CURRENT' }],
      }],
    },
    takesImpl: async (action, body) => {
      if (action === 'list' && body.box === 'b1') {
        return {
          ok: true,
          busy: false,
          box: {
            in_use: { created: 'T2_CURRENT', seed: 1, rating: 0, tag: '' },
            takes: [savedClipTake],
            warnings: [],
            before: null,
          },
          bridge: null,
        };
      }
      return { ok: true };
    },
    flattenImpl: async (body) => (
      flattenModeToReturn === 'instant'
        ? { ok: true, mode: 'instant', box: body.box, index: 1, frames: 124, cleared_patches: ['p_ai'] }
        : { ok: true, mode: 'gpu', box: body.box, index: 1, reason: 'Legacy layers require GPU VAE flatten.', needs_audio_vae: true, plan: { render_flatten: body.box } }
    ),
  });

  // Set active [In, Out] inside clip b1 ([17, 51)) and click "Add to Comp" in TakesPanel
  editor.setRange(17, 51);
  editor.setTab('takes');
  editor.takes.render();
  await tick();
  const addCompBtn = buttonNamed(editor.takes.boxSection.rowsEl, 'Add to Comp');
  addCompBtn.click();
  assert.equal(calls.queued.length, 0, 'Add to Comp must trigger ZERO GPU renders');
  const takePatch = editor.state.boxes[0].patches.find((p) => p.kind === 'take');
  assert.ok(takePatch, 'Add to Comp must create a kind:"take" patch');
  assert.equal(takePatch.source_take, '2026-11-09T08:15:00');
  assert.equal(takePatch.in_frame, 17);
  assert.equal(takePatch.out_frame, 51);
  assert.equal('active_take' in takePatch, false);

  // BOTH trackEl (.h3ct-box) and TrackEditor.clip (.h3ct-track-clip) show badges & colored stripes
  const [legacyClip] = byClass(editor.trackEl, 'h3ct-box');
  assert.ok(byClass(legacyClip, 'h3ct-stack-badge').length > 0, 'trackEl clip must show badge');
  assert.ok(byClass(legacyClip, 'h3ct-stripes').length > 0, 'trackEl clip must show stripes');

  const [trackClip] = byClass(editor.trackEditor.rows, 'h3ct-track-clip');
  assert.ok(byClass(trackClip, 'h3ct-stack-badge').length > 0, 'TrackEditor.clip must show badge');
  assert.ok(byClass(trackClip, 'h3ct-stripes').length > 0, 'TrackEditor.clip must show stripes');

  // stackEl shows Base Take + Legacy Layers + Promoted Take + AI Patch with inline 👁 Bypass, stale badge, fade handles, + Add Take, and GPU Flatten button
  assert.equal(editor.stackEl.hidden, false);
  const stackRows = byClass(editor.stackEl, 'h3ct-stack-row');
  assert.equal(stackRows.length, 4, 'Base/main + 1 legacy layer + 1 AI patch + 1 promoted take = 4 rows');
  const aiRow = stackRows.find((r) => r.dataset.patch === 'p_ai');
  const takeRow = stackRows.find((r) => r.dataset.patch === takePatch.id);
  assert.ok(aiRow, 'AI Patch row must render in stackEl');
  assert.ok(takeRow, 'Promoted Take row must render in stackEl');
  assert.ok(byClass(aiRow, 'h3ct-stale-badge').length === 1, 'Stale AI patch must show stale badge in stackEl');
  assert.ok(byClass(takeRow, 'h3ct-stale-badge').length === 0, 'Promoted take must NEVER show stale badge');
  assert.ok(byClass(aiRow, 'h3ct-fade-handle').length >= 2, 'Patch lane must render fade handles');
  assert.ok(buttonNamed(editor.stackEl, '+ Add Take'), 'stackEl must have + Add Take button');

  // Inline 👁 Bypass in stackEl
  const inlineBypass = byClass(aiRow, 'h3ct-patch-bypass')[0];
  assert.ok(inlineBypass);
  inlineBypass.click();
  assert.equal(editor.state.boxes[0].patches.find((p) => p.id === 'p_ai').bypass, true);
  inlineBypass.click();
  assert.equal(editor.state.boxes[0].patches.find((p) => p.id === 'p_ai').bypass, false);

  // Transparent GPU Flatten label (due to legacy layers + fade_out: 4)
  const gpuFlattenBtn = buttonNamed(editor.stackEl, 'Flatten & Encode Latents (GPU)');
  gpuFlattenBtn.click();
  await tick();
  assert.equal(calls.flatten.length, 1);
  assert.equal(calls.flatten[0].box, 'b1');
  assert.equal(calls.queued.length, 1, 'GPU flatten queues ComfyUI render_flatten run');
  assert.equal(calls.queued[0][6]?.flatten, 'b1');
  assert.ok(editor.state.boxes[0].patches.length === 2, 'GPU flatten preserves patches in timeline until ComfyUI finishes');

  // Switch to on-grid unfaded single AI patch (no layers) -> label changes transparently to "Instant Flatten"
  delete editor.state.boxes[0].layers;
  delete editor.state.boxes[0].switch;
  editor.state.boxes[0].patches = [{
    id: 'p_grid',
    kind: 'ai_chunk',
    in_frame: 17,
    out_frame: 51,
    exit_mode: 'keep_ending',
    audio_mode: 'keep_original',
    ref_mode: 'video_ref',
    fade_in: 0,
    fade_out: 0,
    bypass: false,
    seed: 12,
    prompt: 'In @chunk, subtle fix.',
  }];
  editor.setStatus({
    ok: true,
    message: 'All rendered.',
    boxes: [{
      id: 'b1',
      status: 'done',
      created: 'T2_CURRENT',
      video: { file: { filename: 'seg_0001.mp4', v: 'T2_CURRENT' }, frames: 124, fps: 24 },
      patches: [{ id: 'p_grid', kind: 'ai_chunk', status: 'done', stale: false, created: 'PG1', base_take: 'T2_CURRENT' }],
      flatten: { mode: 'instant', reason: 'All active spans on-grid and unfaded', needs_audio_vae: false },
    }],
  });
  editor.renderTrack();
  assert.equal(editor.stackEl.hidden, false, 'stackEl must expand when box.patches.length > 0 even without legacy layers');
  flattenModeToReturn = 'instant';
  const instantBtn = buttonNamed(editor.stackEl, 'Instant Flatten');
  instantBtn.click();
  await tick();
  assert.equal(calls.flatten.length, 2);
  assert.equal(calls.queued.length, 1, 'Instant Flatten must NOT queue GPU');
  assert.equal(editor.state.boxes[0].patches, undefined, 'Instant Flatten clears box.patches on success');

  // Add to Comp WITHOUT an active [In, Out] range adds full clip take [0, 124) with zero GPU render
  editor.clearRange();
  editor.setTab('takes');
  editor.takes.render();
  await tick();
  buttonNamed(editor.takes.boxSection.rowsEl, 'Add to Comp').click();
  assert.equal(calls.queued.length, 1, 'Full-clip Add to Comp must NOT queue GPU');
  const fullTakePatch = editor.state.boxes[0].patches.find((p) => p.kind === 'take');
  assert.ok(fullTakePatch);
  assert.equal(fullTakePatch.in_frame, 0);
  assert.equal(fullTakePatch.out_frame, 124);
  assert.equal(fullTakePatch.source_take, '2026-11-09T08:15:00');
});

test('PatchInspector works standalone with TimelineEditor and stackEl fade handle drag updates fade_in/fade_out (0..12f)', async () => {
  const doc = {
    version: 1,
    prompt: '',
    boxes: [{
      id: 'b1',
      frames: 124,
      prompt: 'Desk.',
      seed: 42,
      cut: true,
      patches: [{
        id: 'p1',
        kind: 'ai_chunk',
        in_frame: 17,
        out_frame: 68,
        exit_mode: 'keep_ending',
        audio_mode: 'keep_original',
        ref_mode: 'video_ref',
        fade_in: 0,
        fade_out: 4,
        bypass: false,
        seed: 7,
        prompt: 'In @chunk, shift lamp.',
      }],
    }],
  };
  const { editor, PatchInspector } = await makeHarness(doc);
  const standalone = new PatchInspector(editor);
  standalone.show('b1', 'p1');
  assert.equal(standalone.emptyEl.hidden, true);
  assert.match(standalone.root.textContent, /f17[–-]f?68/);

  // Drag fade-in handle in stackEl to adjust fade_in
  const aiRow = byClass(editor.stackEl, 'h3ct-stack-row').find((r) => r.dataset.patch === 'p1');
  const fadeInHandle = findAll(aiRow, (n) => n.dataset?.fadeEdge === 'in')[0];
  assert.ok(fadeInHandle);
  const pointer = (type, clientX) => ({
    type, button: 0, pointerId: 1, clientX, bubbles: false, preventDefault() {}, stopPropagation() {},
  });
  // Patch spans 51 frames over bar width 900px (~17.6px/frame) -> dragging +106px adds ~6 frames
  fadeInHandle.dispatchEvent(pointer('pointerdown', 100));
  editor.stackEl.dispatchEvent(pointer('pointermove', 206));
  editor.stackEl.dispatchEvent(pointer('pointerup', 206));
  const updated = editor.state.boxes[0].patches[0];
  assert.ok(updated.fade_in > 0 && updated.fade_in <= 12, `expected fade_in in 1..12, got ${updated.fade_in}`);
});
