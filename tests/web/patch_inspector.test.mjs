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
  const promptEl = byClass(root, 'h3cp-prompt')[0];
  assert.ok(promptEl, 'Direct H3 Prompt textarea must exist');
  assert.equal(promptEl.value, 'In @chunk, Mara glances at the door.');
  const chunkChip = buttonNamed(root, '@chunk');
  promptEl.value = 'Warm glow on ';
  promptEl.fire('input');
  chunkChip.click();
  assert.match(promptEl.value, /@chunk/);
  assert.equal('active_take' in JSON.parse(editor.host.text).boxes[0].patches[0], false);

  // Built-in Exit Mode, Audio Mode, Loosen ref, Fade In/Out, Takes 1..6, Seed
  const exitSelect = studio.patchInspector.exitSelect;
  assert.equal(exitSelect.getAttribute('aria-label'), null);
  assert.equal(exitSelect.getAttribute('aria-description'), 'Exit mode');
  assert.deepEqual(exitSelect.options.map((o) => [o.value, o.textContent]), [
    ['keep_ending', 'Keep original ending'],
    ['continue_to_end', 'Continue to end of clip'],
  ]);
  const audioSelect = studio.patchInspector.audioSelect;
  assert.equal(audioSelect.getAttribute('aria-label'), null);
  assert.equal(audioSelect.getAttribute('aria-description'), 'Audio mode');
  assert.equal(audioSelect.value, 'keep_original');
  assert.deepEqual(audioSelect.options.map((o) => [o.value, o.textContent]), [
    ['keep_original', 'Keep original audio'],
    ['regenerate', 'Regenerate video + audio'],
  ]);
  const loosenCheck = studio.patchInspector.loosenInput;
  assert.equal(loosenCheck.getAttribute('aria-label'), null);
  assert.equal(loosenCheck.checked, false);
  const fadeIn = studio.patchInspector.fadeInInput;
  const fadeOut = studio.patchInspector.fadeOutInput;
  assert.equal(fadeIn.getAttribute('aria-label'), null);
  assert.equal(fadeOut.getAttribute('aria-label'), null);
  assert.equal(fadeIn.value, '0');
  assert.equal(fadeOut.value, '4');
  assert.equal(fadeIn.min, '0');
  assert.equal(fadeIn.max, '12');
  assert.equal(fadeOut.min, '0');
  assert.equal(fadeOut.max, '12');
  const takesSelect = byAria(root, 'Patch takes');
  assert.deepEqual(takesSelect.options.map((o) => o.value), ['1', '2', '3', '4', '5', '6']);

  // Multi-turn AI Assist (Turn 1 + Turn 2) populates prompt + toggles and NEVER queues GPU
  const mediaModeSelect = byClass(root, 'h3cp-select-compact')[0];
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

  // Render patch queues count=2 batch via queueBatchTarget with patchId (and updates button label dynamically)
  assert.equal(studio.patchInspector.renderBtn.textContent, 'Render patch');
  takesSelect.value = '2';
  takesSelect.fire('change');
  assert.equal(studio.patchInspector.renderBtn.textContent, 'Render 2 takes');
  buttonNamed(root, 'Render 2 takes').click();
  await tick();
  assert.equal(calls.queued.length, 2, 'Render patch with Takes=2 queues 2 patch renders');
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
  const modeSel = findAll(studio.storyPage, (n) => n.tagName === 'SELECT' && n.getAttribute?.('aria-description') === 'Chunk media mode')[0];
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
  assert.ok(byClass(editor.stackEl, 'h3ct-add-take')[0], 'stackEl must have add-take button');

  // Inline 👁 Bypass in stackEl
  const inlineBypass = byClass(aiRow, 'h3ct-patch-bypass')[0];
  assert.ok(inlineBypass);
  inlineBypass.click();
  assert.equal(editor.state.boxes[0].patches.find((p) => p.id === 'p_ai').bypass, true);
  inlineBypass.click();
  assert.equal(editor.state.boxes[0].patches.find((p) => p.id === 'p_ai').bypass, false);

  // Transparent GPU Flatten label (due to legacy layers + fade_out: 4)
  const gpuFlattenBtn = byClass(editor.stackEl, 'h3ct-flatten-btn')[0];
  assert.ok(gpuFlattenBtn);
  assert.equal(gpuFlattenBtn.textContent, 'Flatten clip');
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
  const instantBtn = byClass(editor.stackEl, 'h3ct-flatten-btn')[0];
  assert.ok(instantBtn);
  assert.equal(instantBtn.textContent, 'Flatten clip (instant)');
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

test('Fix Round 1 regressions: Critical #1 (HTMLOptionsCollection), #2 (fade handle pointer-events), #3 (GPU flatten reconciliation) & Minor #9/#10', async () => {
  const doc = {
    version: 1,
    prompt: '',
    boxes: [
      {
        id: 'b1',
        frames: 124,
        trim_in: 10,
        trim_out: 98,
        source_take: 'T_OLD',
        source_box: 'b0',
        prompt: 'Base.',
        seed: 11,
        cut: true,
        patches: [{
          id: 'p1',
          kind: 'ai_chunk',
          in_frame: 20,
          out_frame: 60,
          exit_mode: 'keep_ending',
          audio_mode: 'keep_original',
          ref_mode: 'video_ref',
          fade_in: 0,
          fade_out: 4,
          bypass: false,
          seed: 77,
          prompt: 'In @chunk, brighten.',
        }],
      },
      {
        id: 'b2',
        frames: 124,
        prompt: 'Unrendered clip.',
        seed: 12345,
        seed_mode: 'randomize',
        cut: true,
      },
    ],
  };

  let resolveFlatten;
  const flattenDeferred = new Promise((r) => { resolveFlatten = r; });
  let mode = 'gpu';
  const { studio, editor, calls } = await makeHarness(doc, {
    status: {
      ok: true,
      message: '1 rendered.',
      boxes: [
        { id: 'b1', status: 'done', video: { file: { filename: 'seg_0001.mp4', v: 'T_OLD' }, frames: 124, fps: 24 } },
        { id: 'b2', status: 'next' },
      ],
    },
    takesImpl: async (action, body) => {
      if (action === 'list' && body.patch === 'p1') {
        return {
          ok: true,
          busy: false,
          patch: {
            in_use: {
              created: '2026-11-10T12:00:00',
              seed: 77,
              video: { filename: 'patch@p1_active.mp4', subfolder: 'h3_sequences/test-seq', type: 'output' },
            },
            takes: [{
              folder: 'takes/patch@p1_1',
              created: '2026-11-10T11:55:00',
              seed: 88,
              usable: true,
              why: '',
              bytes: 1024,
              video: { filename: 'patch@p1.mp4', subfolder: 'h3_sequences/test-seq/takes/patch@p1_1', type: 'output' },
            }],
          },
        };
      }
      return { ok: true, busy: false, box: { in_use: { created: '2026-11-10T12:00:00', seed: 11, video: { filename: 'seg_0001.mp4', subfolder: 'h3_sequences/test-seq', type: 'output' } }, takes: [] }, bridge: null };
    },
    flattenImpl: async (body) => {
      if (mode === 'instant_async') return flattenDeferred;
      return { ok: true, mode: 'gpu', box: body.box, index: 1, reason: 'Faded patch requires GPU VAE flatten.' };
    },
  });

  // Critical #1: Real browser HTMLOptionsCollection has NO .map() method
  const select = studio.patchInspector.audioSelect;
  Object.defineProperty(select, 'options', {
    configurable: true,
    get() {
      const items = select.children.filter((n) => n.tagName === 'OPTION');
      const collection = {
        length: items.length,
        [Symbol.iterator]: () => items[Symbol.iterator](),
      };
      items.forEach((it, idx) => { collection[idx] = it; });
      return collection;
    },
  });
  assert.equal(typeof select.options.map, 'undefined');
  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p1' });
  await tick();
  assert.equal(select.value, 'keep_original');

  // Minor #10: Studio.chosenLabel and chosenAvailable validate patch takes (including video.type)
  const validPatchChosen = {
    box: 'b1',
    patch: 'p1',
    bridge: false,
    video: { filename: 'patch@p1.mp4', subfolder: 'h3_sequences/test-seq/takes/patch@p1_1', type: 'output' },
    label: 'Box 1 · patch p1 · take rendered 11-10 11:55 · seed 88',
  };
  assert.equal(studio.chosenAvailable(validPatchChosen), true);
  assert.equal(studio.chosenAvailable({ ...validPatchChosen, video: { ...validPatchChosen.video, type: 'temp' } }), false);
  assert.equal(studio.chosenLabel(validPatchChosen), 'Clip 1 · patch p1 · take 1');

  // Active patch thumbnail click keeps chosen view intact and chosenAvailable accepts section.in_use.video
  const activePatchThumb = studio.patchInspector.takesPanel.patchSection.inUseEl
    .querySelector?.('.h3ctk-thumb-btn')
    ?? (function walk(n) {
      if (n.classList?.contains('h3ctk-thumb-btn')) return n;
      for (const c of n.children ?? []) { const f = walk(c); if (f) return f; }
      return null;
    })(studio.patchInspector.takesPanel.patchSection.inUseEl);
  assert.ok(activePatchThumb, 'active patch take renders clickable thumbnail');
  activePatchThumb.click();
  assert.equal(studio.view, 'chosen');
  assert.equal(studio.chosen?.patch, 'p1');
  assert.equal(studio.chosen?.video?.filename, 'patch@p1_active.mp4');
  assert.equal(studio.chosenAvailable(studio.chosen), true);
  assert.equal(studio.chosenAvailable({ ...studio.chosen, video: { ...studio.chosen.video, type: 'temp' } }), false);

  // Active clip thumbnail click routes through h3c-play-take(inUse: true) to 'take' view with autoplay, without clearing via chosenAvailable
  studio.root.dispatchEvent(new CustomEvent('h3c-play-take', {
    bubbles: true,
    detail: {
      box: 'b1',
      bridge: false,
      inUse: true,
      video: { filename: 'seg_0001.mp4', subfolder: 'h3_sequences/test-seq', type: 'output' },
      label: 'Clip 1 · active',
      autoplay: true,
    },
  }));
  assert.equal(studio.chosen, null);
  assert.equal(studio.view, 'take');

  // Critical #2: CSS ensures .h3ct-patch-meta doesn't block .h3ct-fade-handle drags, while .h3ct-patch-bypass stays clickable
  const editorStyle = document.getElementById('h3ct-style')?.textContent ?? '';
  const metaRule = /\.h3ct-patch-meta\s*\{[^}]*\}/.exec(editorStyle)?.[0] ?? '';
  const handleRule = /\.h3ct-fade-handle\s*\{[^}]*\}/.exec(editorStyle)?.[0] ?? '';
  const bypassRule = /\.h3ct-patch-bypass\s*\{[^}]*\}/.exec(editorStyle)?.[0] ?? '';
  assert.match(metaRule, /pointer-events:\s*none/, '.h3ct-patch-meta must not intercept pointer events over fade handles');
  assert.match(handleRule, /pointer-events:\s*auto/, '.h3ct-fade-handle must accept pointer events');
  assert.match(bypassRule, /pointer-events:\s*auto/, '.h3ct-patch-bypass must remain clickable inside non-intercepting meta');
  const metaZ = Number(/z-index:\s*(\d+)/.exec(metaRule)?.[1] ?? 0);
  const handleZ = Number(/z-index:\s*(\d+)/.exec(handleRule)?.[1] ?? 0);
  assert.ok(handleZ > metaZ, `fade handle z-index (${handleZ}) must be above patch meta z-index (${metaZ})`);

  // Important #4 + Critical #3: GPU flatten must NOT randomize clip 2's seed, keeps edits while running, then clears on flattened status
  await editor.flattenClip(0);
  assert.equal(calls.queued.length, 1);
  assert.equal(editor.state.boxes[1].seed, 12345, 'queueFlatten must NOT mutate unrelated unrendered clip seed');
  assert.equal(editor.state.boxes[0].patches.length, 1, 'edits stay intact while GPU flatten runs');

  // Status poll BEFORE flatten finishes (same old created id) must NOT clear edits prematurely
  editor.setStatus({
    ok: true,
    message: '1 rendered.',
    boxes: [
      { id: 'b1', status: 'done', flattened: { created: 'T_OLD', played: 88 }, video: { file: { filename: 'seg_0001.mp4', v: 'T_OLD' }, frames: 124, fps: 24 } },
      { id: 'b2', status: 'next' },
    ],
  });
  assert.equal(editor.state.boxes[0].patches.length, 1, 'old created id must not trigger flatten cleanup');

  // Status poll AFTER save_flatten completes (new created id + flattened metadata) reconciles and clears all clip edits!
  editor.setStatus({
    ok: true,
    message: '1 rendered.',
    boxes: [
      { id: 'b1', status: 'done', flattened: { created: 'T_FLAT_NEW', played: 88 }, video: { file: { filename: 'seg_0002.mp4', v: 'T_FLAT_NEW' }, frames: 88, fps: 24 } },
      { id: 'b2', status: 'next' },
    ],
  });
  assert.equal(editor.state.boxes[0].patches, undefined, 'GPU flatten completion must clear patches');
  assert.equal(editor.state.boxes[0].trim_in, undefined, 'GPU flatten completion must clear trim_in');
  assert.equal(editor.state.boxes[0].trim_out, undefined, 'GPU flatten completion must clear trim_out');
  assert.equal(editor.state.boxes[0].source_take, undefined, 'GPU flatten completion must clear source_take');
  assert.equal(editor.state.boxes[0].frames, 88, 'GPU flatten completion updates frames to flattened played length');
  assert.equal(editor.state.boxes[0].exact, true);

  // Minor #9: Instant flatten re-looks up box by id after await even if editor.load() replaced box objects mid-flight
  editor.state.boxes[0].patches = [{
    id: 'p_reload', kind: 'ai_chunk', in_frame: 17, out_frame: 51, exit_mode: 'keep_ending', audio_mode: 'keep_original',
    ref_mode: 'video_ref', fade_in: 0, fade_out: 0, bypass: false, seed: 5, prompt: 'Test.',
  }];
  editor.commit();
  mode = 'instant_async';
  const pendingFlat = editor.flattenClip(0);
  editor.load(); // replaces this.state.boxes[0] with a freshly parsed object!
  resolveFlatten({ ok: true, mode: 'instant', box: 'b1', index: 1, frames: 90, cleared_patches: ['p_reload'] });
  await pendingFlat;
  assert.equal(editor.state.boxes[0].patches, undefined, 'instant flatten must clear patches on reloaded live box');
});

test('Fix Round 1 regressions: Important #5 (askAi async switch race), #6 (live spanFrames & pxPerFrame<1), #7 (showAiAssist), #8 (defaultMediaRoute refresh)', async () => {
  const doc = {
    version: 1,
    prompt: '',
    boxes: [{
      id: 'b1',
      frames: 209,
      prompt: 'Hallway.',
      seed: 10,
      cut: true,
      patches: [
        {
          id: 'p1', kind: 'ai_chunk', in_frame: 0, out_frame: 40, exit_mode: 'keep_ending', audio_mode: 'keep_original',
          ref_mode: 'video_ref', fade_in: 0, fade_out: 4, bypass: false, seed: 1, prompt: 'Original P1.', ai_history: [],
        },
        {
          id: 'p2', kind: 'ai_chunk', in_frame: 50, out_frame: 110, exit_mode: 'keep_ending', audio_mode: 'keep_original',
          ref_mode: 'video_ref', fade_in: 0, fade_out: 4, bypass: false, seed: 2, prompt: 'Original P2.', ai_history: [],
        },
        {
          id: 'p_aud', kind: 'audio_patch', in_frame: 160, out_frame: 190, audio_mode: 'ai_audio_only',
          fade_in: 0, fade_out: 0, bypass: false, seed: 3, prompt: 'Footsteps on tile.',
        },
      ],
    }],
  };

  let resolveAi;
  const aiDeferred = new Promise((r) => { resolveAi = r; });
  const { studio, editor } = await makeHarness(doc, {
    storySettings: { preferred_backend: 'comfy_node', chunk_media_mode: 'auto' },
    chunkEditImpl: async () => aiDeferred,
  });
  await tick();

  // Important #8: Saving new AI settings updates PatchInspector defaultMediaRoute even after initial loadSettings() AND across patch switches
  const modeSel = findAll(studio.storyPage, (n) => n.tagName === 'SELECT' && n.getAttribute?.('aria-description') === 'Chunk media mode')[0];
  modeSel.value = 'keyframes';
  modeSel.fire('change');
  buttonNamed(studio.storyPage, 'Save AI settings').click();
  await tick();
  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p1' });
  assert.match(byClass(studio.pages.patch, 'h3cp-media-route')[0].textContent, /keyframes/i,
    'updated defaultMediaRoute must replace prior loadSettings route');
  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p2' });
  assert.match(byClass(studio.pages.patch, 'h3cp-media-route')[0].textContent, /keyframes/i,
    'defaultMediaRoute must survive switching to another patch');

  // Important #5: Starting askAi() on p1 and switching to p2 mid-flight updates ONLY p1, never overwriting p2 or p2 DOM
  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p1' });
  const aiInput = byAria(studio.pages.patch, 'AI Assist instruction');
  aiInput.value = 'Make P1 warmer';
  const aiPromise = studio.patchInspector.askAi();
  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p2' });
  resolveAi({
    ok: true,
    prompt: 'In @chunk, warm amber hallway light for P1.',
    exit_mode: 'continue_to_end',
    audio_mode: 'regenerate',
    loosen_ref: true,
    note: 'Updated P1.',
    media_route: { mode: 'video', reason: 'Native video' },
  });
  await aiPromise;
  const p1 = editor.state.boxes[0].patches.find((p) => p.id === 'p1');
  const p2 = editor.state.boxes[0].patches.find((p) => p.id === 'p2');
  assert.equal(p1.prompt, 'In @chunk, warm amber hallway light for P1.', 'original target p1 must receive AI update');
  assert.equal(p1.exit_mode, 'continue_to_end');
  assert.equal(p2.prompt, 'Original P2.', 'newly inspected p2 must NOT be overwritten');
  assert.equal(p2.exit_mode, 'keep_ending');
  assert.equal(p2.ai_history.length, 0);
  assert.equal(byClass(studio.pages.patch, 'h3cp-prompt')[0].value, 'Original P2.', 'live prompt textarea must stay on p2');

  // Important #7: M2 audio_patch with ai_audio_only hides AI Assist by default (while keeping Direct prompt & Render button)
  studio.patchInspector.registerAudioMode('ai_audio_only', {
    label: 'AI Audio Only',
    kinds: ['audio_patch'],
    usesGpu: true,
    renderButtonLabel: 'Render Audio Patch',
  });
  studio.patchInspector.registerKindSection('audio_patch', {
    label: 'Audio Only',
    showPrompt: true,
    showExitMode: false,
    showLoosenRef: false,
    showRenderControls: true,
    showPatchTakes: true,
  });
  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p_aud' });
  assert.equal(byClass(studio.pages.patch, 'h3cp-ai-assist')[0].hidden, true,
    'AI Assist must hide for audio_patch when showAiAssist defaults to showExitMode (false)');
  assert.equal(byClass(studio.pages.patch, 'h3cp-prompt')[0].hidden, false);
  assert.equal(buttonNamed(studio.pages.patch, 'Render Audio Patch').hidden, false);

  // Important #6: patchFadeStart computes live spanFrames across replaceChanged and supports zoomed-out bars (pxPerFrame < 1)
  const p2Row = byClass(editor.stackEl, 'h3ct-stack-row').find((r) => r.dataset.patch === 'p2');
  const bar = byClass(p2Row, 'h3ct-patch-bar')[0];
  const fadeInHandle = findAll(p2Row, (n) => n.dataset?.fadeEdge === 'in')[0];
  // Narrow bar width to 30px over 60 frames (pxPerFrame = 0.5 < 1); mutate patch to 100 frames (pxPerFrame = 0.3) and re-render via replaceChanged keeping stackKey identical
  bar.getBoundingClientRect = () => ({ left: 0, top: 0, right: 30, bottom: 24, width: 30, height: 24 });
  editor.state.boxes[0].patches.find((p) => p.id === 'p2').in_frame = 50;
  editor.state.boxes[0].patches.find((p) => p.id === 'p2').out_frame = 150; // 100f live span -> pxPerFrame = 0.3
  editor.renderTrack();
  const pointer = (type, clientX) => ({
    type, button: 0, pointerId: 1, clientX, bubbles: false, preventDefault() {}, stopPropagation() {},
  });
  // Drag +3px at 0.3 px/frame => +10 frames (previously Math.max(1, pxPerFrame) gave +3 frames, and stale closure used 60f!)
  const liveRow = byClass(editor.stackEl, 'h3ct-stack-row').find((r) => r.dataset.patch === 'p2');
  const liveBar = byClass(liveRow, 'h3ct-patch-bar')[0];
  liveBar.getBoundingClientRect = () => ({ left: 0, top: 0, right: 30, bottom: 24, width: 30, height: 24 });
  const liveHandle = findAll(liveRow, (n) => n.dataset?.fadeEdge === 'in')[0];
  assert.equal(liveHandle, fadeInHandle, 'replaceChanged should preserve the handle node and its listener in place');
  liveHandle.dispatchEvent(pointer('pointerdown', 10));
  editor.stackEl.dispatchEvent(pointer('pointermove', 13));
  editor.stackEl.dispatchEvent(pointer('pointerup', 13));
  assert.equal(editor.state.boxes[0].patches.find((p) => p.id === 'p2').fade_in, 10);
});

test('Final Review regressions: M1 (aiNoteEl cleared on show & mid-flight guard) & I1 (unrendered AI draft blocks flatten button)', async () => {
  const doc = {
    version: 1,
    prompt: '',
    boxes: [{
      id: 'b1',
      frames: 124,
      cut: true,
      prompt: 'Alley.',
      seed: 1,
      patches: [
        { id: 'p1', kind: 'ai_chunk', in_frame: 17, out_frame: 51, exit_mode: 'keep_ending', audio_mode: 'keep_original', ref_mode: 'video_ref', fade_in: 0, fade_out: 0, bypass: false, seed: 1, prompt: 'P1.' },
        { id: 'p2', kind: 'ai_chunk', in_frame: 68, out_frame: 102, exit_mode: 'keep_ending', audio_mode: 'keep_original', ref_mode: 'video_ref', fade_in: 0, fade_out: 0, bypass: false, seed: 2, prompt: 'P2.' },
      ],
    }],
  };

  let nextReply;
  const { studio, editor } = await makeHarness(doc, {
    status: {
      ok: true,
      boxes: [{
        id: 'b1',
        status: 'done',
        created: 'T1',
        video: { file: { filename: 'seg_0001.mp4', v: 'T1' }, frames: 124, fps: 24 },
        patches: [
          { id: 'p1', kind: 'ai_chunk', status: 'done', stale: false, created: 'P1_T', base_take: 'T1' },
          { id: 'p2', kind: 'ai_chunk', status: 'pending', stale: false },
        ],
      }],
    },
    chunkEditImpl: () => nextReply(),
  });

  // I1: unrendered active AI patch p2 (status === 'pending') blocks Flatten button with actionable reason
  editor.renderTrack();
  const flattenBtnBlocked = byClass(editor.stackEl, 'h3ct-flatten-btn')[0];
  assert.ok(flattenBtnBlocked);
  assert.equal(flattenBtnBlocked.disabled, true, 'Unrendered active AI patch must disable Flatten button');
  assert.equal(flattenBtnBlocked.dataset.flattenBlocked, 'true');
  assert.match(flattenBtnBlocked.title, /unrendered or missing/i);
  assert.doesNotMatch(flattenBtnBlocked.title, /\bp2\b/);

  // Bypassing unrendered draft p2 unblocks Flatten cleanly -> Flatten clip (instant) enabled
  editor.togglePatchBypass('b1', 'p2');
  const flattenBtnReady = byClass(editor.stackEl, 'h3ct-flatten-btn')[0];
  assert.equal(flattenBtnReady.disabled, false, 'Bypassing unrendered draft must unblock Flatten');
  assert.equal(flattenBtnReady.textContent, 'Flatten clip (instant)');

  // M1a: Completed askAi() note on p1 must clear when switching to p2 via show()
  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p1' });
  nextReply = async () => ({ ok: true, prompt: 'In @chunk, amber glow.', exit_mode: 'keep_ending', audio_mode: 'keep_original', loosen_ref: false, note: 'P1 note only.' });
  studio.patchInspector.aiInput.value = 'Warm glow';
  await studio.patchInspector.askAi();
  assert.equal(studio.patchInspector.aiNoteEl.hidden, false);
  assert.equal(studio.patchInspector.aiNoteEl.textContent, 'P1 note only.');

  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p2' });
  assert.equal(studio.patchInspector.aiNoteEl.hidden, true, 'Switching patches must hide aiNoteEl');
  assert.equal(studio.patchInspector.aiNoteEl.textContent, '', 'Switching patches must clear aiNoteEl text');

  // M1b: Mid-flight askAi() rejection on p1 after switching to p2 must NOT overwrite p2's aiNoteEl
  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p1' });
  let rejectInFlight;
  nextReply = () => new Promise((_, rej) => { rejectInFlight = rej; });
  studio.patchInspector.aiInput.value = 'Fail later';
  const pending = studio.patchInspector.askAi();
  assert.equal(studio.patchInspector.aiNoteEl.textContent, 'Drafting chunk edit…');

  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p2' });
  assert.equal(studio.patchInspector.aiNoteEl.hidden, true);
  assert.equal(studio.patchInspector.aiNoteEl.textContent, '');

  rejectInFlight(new Error('Network down on P1'));
  await pending;
  assert.equal(studio.patchInspector.aiNoteEl.hidden, true, 'Stale error from p1 must NOT unhide p2 aiNoteEl');
  assert.equal(studio.patchInspector.aiNoteEl.textContent, '', 'Stale error from p1 must NOT overwrite p2 aiNoteEl');
});

test('PatchInspector UX overhaul: header bar (← Clip N + SVG icon buttons), Edit | Settings | Takes tabs with Takes (N) badge, collapsible refs, and dynamic sticky footer', async () => {
  const doc = {
    version: 1,
    prompt: '',
    boxes: [{
      id: 'b1',
      frames: 124,
      cut: true,
      prompt: 'Kitchen.',
      seed: 1,
      patches: [
        {
          id: 'p1',
          kind: 'ai_chunk',
          in_frame: 24,
          out_frame: 72,
          exit_mode: 'keep_ending',
          audio_mode: 'keep_original',
          ref_mode: 'video_ref',
          fade_in: 0,
          fade_out: 4,
          bypass: false,
          seed: 777,
          seed_mode: 'fixed',
          prompt: '',
          ai_history: [],
        },
        {
          id: 'p_mute',
          kind: 'audio_patch',
          in_frame: 72,
          out_frame: 96,
          audio_mode: 'mute',
          bypass: false,
        },
      ],
    }],
  };

  const { studio, editor } = await makeHarness(doc, {
    status: {
      ok: true,
      boxes: [{
        id: 'b1',
        status: 'done',
        created: 'T1',
        video: { file: { filename: 'seg_0001.mp4', v: 'T1' }, frames: 124, fps: 24 },
        patches: [{ id: 'p1', kind: 'ai_chunk', status: 'done', stale: false, created: 'P1_CUR', base_take: 'T1' }],
      }],
    },
    takesImpl: async (action, body) => {
      if (action === 'list' && body.patch === 'p1') {
        return {
          ok: true,
          busy: false,
          patch: {
            in_use: { created: '2026-11-10T12:00:00', seed: 777 },
            takes: [{
              folder: 'takes/patch@p1_1',
              created: '2026-11-10T11:55:00',
              seed: 888,
              usable: true,
              why: '',
              bytes: 1024,
              video: { filename: 'patch@p1.mp4', subfolder: 'h3_sequences/test-seq/takes/patch@p1_1', type: 'output' },
            }],
          },
        };
      }
      return { ok: true, busy: false, box: { in_use: null, takes: [] }, bridge: null, patch: { in_use: null, takes: [] } };
    },
    connected: {
      images: [{ name: 'image1', title: 'Hero' }, { name: 'image2', title: 'Prop' }],
      audios: [{ name: 'audio1', title: 'Ambience' }],
      videos: [],
      video_audios: [],
    },
  });

  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p1' });
  await tick();
  const pi = studio.patchInspector;
  const root = studio.pages.patch;

  // 1. Header bar: ← Clip 1 back button + plain human seconds range + SVG icon actions (zero emoji!)
  assert.equal(pi.backBtn.textContent, 'Clip 1');
  assert.ok(findAll(pi.backBtn, (n) => n.tagName === 'SVG').length === 1, 'Back button must render SVG icon');
  assert.match(pi.rangeEl.textContent, /^Patch on Clip 1 · 1\.0s–3\.0s \(48f\)$/);
  assert.ok(findAll(pi.bypassBtn, (n) => n.tagName === 'SVG').length === 1, 'Bypass button must use SVG icon');
  assert.ok(findAll(pi.promoteBtn, (n) => n.tagName === 'SVG').length === 1, 'Promote button must use SVG icon');
  assert.ok(findAll(pi.deleteBtn, (n) => n.tagName === 'SVG').length === 1, 'Delete button must use SVG icon');
  assert.ok(findAll(pi.rollSeedBtn, (n) => n.tagName === 'SVG').length === 1, 'Roll seed button must use SVG icon');
  assert.doesNotMatch(root.textContent, /🎲|👁/, 'Inspector must not render raw emoji');

  // 2. Collapsible references collapsed by default with count summary
  assert.equal(pi.refsDetailsEl.tagName, 'DETAILS');
  assert.equal(pi.refsDetailsEl.open, false, 'Reference chips disclosure must be collapsed by default');
  assert.equal(pi.refsSummaryEl.textContent, 'Insert reference (4)');

  // 3. AI Assist: labeled Vision input + Clear chat hidden when history is empty
  assert.match(pi.aiAssistEl.textContent, /Vision input/);
  assert.equal(pi.aiClearBtn.hidden, true, 'Clear chat button hides when AI history is empty');

  // 4. Edit | Settings | Takes underline tabs + Takes (2) badge + keyboard navigation
  const tabsEl = byClass(root, 'h3cp-tabs')[0];
  assert.equal(tabsEl.getAttribute('role'), 'tablist');
  assert.ok(tabsEl.classList.contains('h3ct-panel-tabs'));
  assert.equal(pi.tabButtons.edit.getAttribute('aria-selected'), 'true');
  assert.equal(pi.tabPanels.edit.hidden, false);
  assert.equal(pi.tabPanels.settings.hidden, true);
  assert.equal(pi.tabPanels.takes.hidden, true);
  assert.equal(pi.tabButtons.takes.textContent, 'Takes (2)', 'Takes tab must show count badge when takes exist');

  // Click Settings tab -> reveals Settings panel & hides Edit
  pi.tabButtons.settings.click();
  assert.equal(pi.activeTab, 'settings');
  assert.equal(pi.tabPanels.edit.hidden, true);
  assert.equal(pi.tabPanels.settings.hidden, false);
  assert.equal(pi.tabPanels.takes.hidden, true);
  assert.match(pi.snappedEl.textContent, /17f render window:/);

  // ArrowRight keyboard navigation moves from Settings -> Takes
  pi.tabButtons.settings.dispatchEvent({ type: 'keydown', key: 'ArrowRight', preventDefault() {} });
  assert.equal(pi.activeTab, 'takes');
  assert.equal(pi.tabPanels.takes.hidden, false);

  // Sticky footer shows clear hint when prompt is empty, then enables & dynamically reflects takes count
  assert.equal(pi.renderBtn.disabled, true);
  assert.equal(pi.renderHintEl.hidden, false);
  assert.match(pi.renderHintEl.textContent, /Write what should change/i);
  pi.insertReference('@chunk');
  assert.equal(pi.activeTab, 'edit', 'Inserting a reference brings user back to Edit tab');
  assert.equal(pi.renderBtn.disabled, false);
  assert.equal(pi.renderHintEl.hidden, true);
  pi.takesSelect.value = '3';
  pi.takesSelect.fire('change');
  assert.equal(pi.renderBtn.textContent, 'Render 3 takes');

  // Switching to CPU mute audio patch resets to Edit tab, hides Settings/Takes tabs, and mounts Audio action in Edit
  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p_mute' });
  assert.equal(pi.activeTab, 'edit');
  assert.equal(pi.tabButtons.settings.hidden, true, 'CPU mute hides empty Settings tab');
  assert.equal(pi.tabButtons.takes.hidden, true, 'CPU mute hides Takes tab');
  assert.equal(pi.tabsEl.hidden, true, 'Single-tab CPU mute hides redundant tab bar');
  assert.equal(pi.audioBlockEl.parentNode, pi.editAudioSlotEl, 'Audio action mounts in Edit tab for audio_patch');

  // Clicking ← Clip 1 back button returns to clip inspector
  pi.backBtn.click();
  assert.equal(studio.inspectorTarget.kind, 'clip', 'Back button must return to clip inspector');
});

test('UI polish regressions: render button CSS specificity & disabled contrast, clip edits tray playhead layering, and tab-aware disabled hint', async () => {
  const doc = {
    version: 1,
    prompt: '',
    boxes: [{
      id: 'b1',
      frames: 124,
      cut: true,
      prompt: 'Kitchen.',
      seed: 1,
      patches: [{
        id: 'p1',
        kind: 'ai_chunk',
        in_frame: 24,
        out_frame: 72,
        exit_mode: 'keep_ending',
        audio_mode: 'keep_original',
        ref_mode: 'video_ref',
        fade_in: 0,
        fade_out: 4,
        bypass: false,
        seed: 777,
        seed_mode: 'fixed',
        prompt: '',
        ai_history: [],
      }],
    }],
  };

  const { studio } = await makeHarness(doc, {
    status: {
      ok: true,
      boxes: [{
        id: 'b1',
        status: 'done',
        created: 'T1',
        video: { file: { filename: 'seg_0001.mp4', v: 'T1' }, frames: 124, fps: 24 },
      }],
    },
  });

  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p1' });
  await tick();
  const pi = studio.patchInspector;

  // 1. Injected PatchInspector CSS raises .h3cp-render-btn specificity above Studio button base rule & sets disabled opacity .55
  const patchStyle = document.getElementById('h3c-patch-inspector-style')?.textContent ?? '';
  const renderBtnRule = /\.h3cx-studio\s+\.h3cp-root\s+button\.h3cp-render-btn[\s\S]*?\.h3cx-studio\s+\.h3cp-root\s+\.h3cp-render-btn[^{]*\{[^}]*\}/.exec(patchStyle)?.[0] ?? '';
  assert.ok(renderBtnRule, 'Injected CSS must include .h3cx-studio .h3cp-root .h3cp-render-btn specificity rule');
  assert.match(renderBtnRule, /min-height:\s*36px/, 'Render button rule must enforce min-height: 36px');
  assert.match(renderBtnRule, /font-weight:\s*600/, 'Render button rule must enforce font-weight: 600');
  const renderBtnDisabledRule = /\.h3cx-studio\s+\.h3cp-root\s+\.h3cp-render-btn:disabled[^{]*\{[^}]*\}/.exec(patchStyle)?.[0] ?? '';
  assert.ok(renderBtnDisabledRule, 'Injected CSS must include disabled specificity rule for .h3cp-render-btn');
  assert.match(renderBtnDisabledRule, /opacity:\s*0?\.55/, 'Disabled render button must raise opacity to .55');

  // 2. Timeline editor CSS places .h3ct-stack (z-index: 6 + opaque dark background) above .h3ct-playhead-overlay (z-index: 5)
  const editorStyle = document.getElementById('h3ct-style')?.textContent ?? '';
  const stackRule = /\.h3ct-stack\s*\{[^}]*\}/.exec(editorStyle)?.[0] ?? '';
  const overlayRule = /\.h3ct-playhead-overlay\s*\{[^}]*\}/.exec(editorStyle)?.[0] ?? '';
  const stackZ = Number(/z-index:\s*(\d+)/.exec(stackRule)?.[1] ?? 0);
  const overlayZ = Number(/z-index:\s*(\d+)/.exec(overlayRule)?.[1] ?? 0);
  assert.equal(overlayZ, 5, '.h3ct-playhead-overlay must remain at z-index: 5');
  assert.equal(stackZ, 6, '.h3ct-stack must be at z-index: 6 above .h3ct-playhead-overlay');
  assert.ok(stackZ > overlayZ, '.h3ct-stack z-index must exceed .h3ct-playhead-overlay z-index');
  assert.match(stackRule, /background:\s*#[0-9a-f]{6}\b/i, '.h3ct-stack must have an opaque dark surface background');

  // 3. Tab-aware disabled hint switches cleanly between "above" on edit tab and "on the Edit tab" on settings/takes tabs
  assert.equal(pi.activeTab, 'edit');
  assert.equal(pi.renderBtn.disabled, true);
  assert.equal(pi.renderHintEl.hidden, false);
  assert.equal(
    pi.renderHintEl.textContent,
    'Write what should change above (or ask AI Assist) to enable rendering',
  );
  assert.equal(
    pi.renderBtn.title,
    'Write what should change above (or ask AI Assist) to enable rendering',
  );

  pi.tabButtons.settings.click();
  assert.equal(pi.activeTab, 'settings');
  assert.equal(
    pi.renderHintEl.textContent,
    'Write what should change on the Edit tab (or ask AI Assist) to enable rendering',
  );
  assert.equal(
    pi.renderBtn.title,
    'Write what should change on the Edit tab (or ask AI Assist) to enable rendering',
  );

  pi.tabButtons.takes.click();
  assert.equal(pi.activeTab, 'takes');
  assert.equal(
    pi.renderHintEl.textContent,
    'Write what should change on the Edit tab (or ask AI Assist) to enable rendering',
  );

  pi.tabButtons.edit.click();
  assert.equal(pi.activeTab, 'edit');
  assert.equal(
    pi.renderHintEl.textContent,
    'Write what should change above (or ask AI Assist) to enable rendering',
  );
});

test('PatchInspector parses manually pasted 64-bit integer seeds > 2^53 - 1 via model.parseState without dropping them', async () => {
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
        prompt: 'In @chunk, warm light.',
        ai_history: [],
      }],
    }],
  };

  const { studio, editor } = await makeHarness(doc, {
    status: {
      ok: true,
      boxes: [{ id: 'b1', status: 'done', video: { file: { filename: 'seg_0001.mp4' }, frames: 124, fps: 24 } }],
    },
  });

  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p1' });
  await tick();

  const pi = studio.patchInspector;
  assert.equal(pi.seedInput.type, 'text');
  assert.equal(pi.seedInput.inputMode, 'numeric');

  let lastValidity = '';
  pi.seedInput.setCustomValidity = (msg) => { lastValidity = msg; };

  // Pasting max uint64 seed (18446744073709551615 > Number.MAX_SAFE_INTEGER) persists exact BigInt
  pi.seedInput.value = '18446744073709551615';
  pi.seedInput.fire('change');
  assert.equal(lastValidity, '');
  assert.equal(editor.state.boxes[0].patches[0].seed, 18446744073709551615n);
  assert.match(editor.host.text, /"seed":18446744073709551615\b/);

  // Pasting 2^53 + 1 persists exact BigInt without float rounding
  pi.seedInput.value = '9007199254740993';
  pi.seedInput.fire('change');
  assert.equal(lastValidity, '');
  assert.equal(editor.state.boxes[0].patches[0].seed, 9007199254740993n);
  assert.match(editor.host.text, /"seed":9007199254740993\b/);

  // Invalid values (negative, overflow, garbage) set custom validity and preserve previous valid seed
  for (const bad of ['-1', '18446744073709551616', 'not-a-seed']) {
    lastValidity = '';
    pi.seedInput.value = bad;
    pi.seedInput.fire('change');
    assert.match(lastValidity, /64-bit/i, `invalid seed '${bad}' should report custom validity`);
    assert.equal(editor.state.boxes[0].patches[0].seed, 9007199254740993n);
  }

  // Empty string clears validity and delegates {seed: null} (model.updatePatch auto-rolls a fresh AI seed)
  pi.seedInput.value = '';
  pi.seedInput.fire('change');
  assert.equal(lastValidity, '');
  assert.notEqual(editor.state.boxes[0].patches[0].seed, 9007199254740993n);
  assert.equal(typeof editor.state.boxes[0].patches[0].seed, 'number');
});

test('PatchInspector disables Promote to Clip with specific tooltips for audio_patch, masked visual patch, and unrendered patch', async () => {
  const mask = {
    file: { filename: 'mask_01.png', subfolder: 'h3c_masks', type: 'input' },
    feather_px: 12,
    invert: false,
  };
  const doc = {
    version: 3,
    boxes: [{
      id: 'b1',
      frames: 124,
      cut: true,
      prompt: 'Base clip.',
      seed: 1,
      first: '',
      last: '',
      patches: [
        {
          id: 'p_audio',
          kind: 'audio_patch',
          in_frame: 0,
          out_frame: 40,
          audio_mode: 'ai_audio_only',
          source_take: 'AUD_T1',
        },
        {
          id: 'p_masked',
          kind: 'ai_chunk',
          in_frame: 40,
          out_frame: 80,
          audio_mode: 'keep_original',
          source_take: 'VIS_MASKED_T1',
          spatial_mask: mask,
          prompt: 'Masked edit.',
        },
        {
          id: 'p_unrendered',
          kind: 'ai_chunk',
          in_frame: 80,
          out_frame: 100,
          audio_mode: 'keep_original',
          prompt: 'Unrendered edit.',
        },
        {
          id: 'p_ready',
          kind: 'ai_chunk',
          in_frame: 100,
          out_frame: 124,
          audio_mode: 'keep_original',
          source_take: 'VIS_READY_T1',
          prompt: 'Ready edit.',
        },
      ],
    }],
  };

  const { studio } = await makeHarness(doc, {
    status: {
      ok: true,
      boxes: [{ id: 'b1', status: 'done', video: { file: { filename: 'seg_0001.mp4' }, frames: 124, fps: 24 } }],
    },
  });

  const pi = studio.patchInspector;

  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p_audio' });
  await tick();
  assert.equal(pi.promoteBtn.disabled, true);
  assert.match(pi.promoteBtn.title, /audio/i);

  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p_masked' });
  await tick();
  assert.equal(pi.promoteBtn.disabled, true);
  assert.match(pi.promoteBtn.title, /spatial mask/i);
  assert.match(pi.promoteBtn.title, /flatten|clear/i);

  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p_unrendered' });
  await tick();
  assert.equal(pi.promoteBtn.disabled, true);
  assert.match(pi.promoteBtn.title, /render/i);

  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p_ready' });
  await tick();
  assert.equal(pi.promoteBtn.disabled, false);
  assert.match(pi.promoteBtn.title, /standalone clip/i);
});

test('Retimed clips: PatchInspector keyframe/guide playhead, Studio seek & Stage mask preview, and .h3ct-patch-bar layout stay aligned', async () => {
  const mask = {
    file: { filename: 'mask_base.png', subfolder: 'h3c/masks', type: 'output' },
    feather_px: 6,
    invert: false,
    keyframes: [
      { frame: 20, tx: 0, ty: 0, sx: 1, sy: 1, rot_deg: 0 },
    ],
  };
  const doc = {
    version: 1,
    requires: ['clip-edits-1'],
    prompt: '',
    boxes: [
      {
        id: 'b_slow',
        frames: 48,
        exact: true,
        speed: 0.5, // visible = 96, start = 0
        seed: 1,
        prompt: 'Slow clip',
        patches: [
          {
            id: 'p_slow',
            kind: 'keyframe_chunk',
            in_frame: 12,
            out_frame: 36,
            keyframe_guides: [{ frame: 12, image: null, retouch_prompt: '' }],
            spatial_mask: mask,
            prompt: 'Slow patch',
          },
        ],
      },
      {
        id: 'b_rev',
        frames: 48,
        exact: true,
        cut: true,
        trim_in: 10,
        trim_out: 40,
        reverse: true, // visible = 30, start = 96
        seed: 2,
        prompt: 'Reversed trimmed clip',
        patches: [
          {
            id: 'p_rev',
            kind: 'keyframe_chunk',
            in_frame: 20,
            out_frame: 40, // covers tail [20, 40) -> left side [0, 20) of reversed clip!
            keyframe_guides: [{ frame: 20, image: null, retouch_prompt: '' }],
            spatial_mask: {
              file: { filename: 'mask_rev.png', subfolder: 'h3c/masks', type: 'output' },
              feather_px: 4,
              invert: false,
              keyframes: [{ frame: 20, tx: 0, ty: 0, sx: 1, sy: 1, rot_deg: 0 }],
            },
            prompt: 'Reversed patch',
          },
        ],
      },
      {
        id: 'b_fast',
        frames: 48,
        exact: true,
        cut: true,
        speed: 2.0, // visible = 24, start = 126
        seed: 3,
        prompt: 'Fast clip',
        patches: [
          {
            id: 'p_fast',
            kind: 'ai_chunk',
            in_frame: 12,
            out_frame: 36,
            spatial_mask: {
              file: { filename: 'mask_fast.png', subfolder: 'h3c/masks', type: 'output' },
              feather_px: 4,
              invert: false,
              keyframes: [{ frame: 12, tx: 0, ty: 0, sx: 1, sy: 1, rot_deg: 0 }],
            },
            prompt: 'Fast patch',
          },
        ],
      },
    ],
  };

  const { studio, editor } = await makeHarness(doc, {
    status: {
      ok: true,
      boxes: [
        { id: 'b_slow', status: 'done', video: { file: { filename: 'seg_slow.mp4' }, frames: 48, fps: 24 } },
        { id: 'b_rev', status: 'done', video: { file: { filename: 'seg_rev.mp4' }, frames: 48, fps: 24 } },
        { id: 'b_fast', status: 'done', video: { file: { filename: 'seg_fast.mp4' }, frames: 48, fps: 24 } },
      ],
    },
  });

  const pi = studio.patchInspector;
  let playheadFrame = 0;
  let seekedFrames = [];
  studio.currentPlayheadFrame = () => playheadFrame;
  studio.seekTimeline = (frame) => {
    seekedFrames.push(frame);
    playheadFrame = frame;
    editor.playheadFrame = frame;
  };

  // Mount a full-sequence video on Stage so stacked/sequence projection path is active
  const fullVideo = document.createElement('video');
  fullVideo.videoWidth = 640;
  fullVideo.videoHeight = 360;
  fullVideo.dataset.view = 'full';
  studio.view = 'full';
  studio.screen.replaceChildren(fullVideo);

  // Pre-seed Stage mask image cache so syncStageMaskPreview draws synchronously
  const fakeImg = { width: 640, height: 360 };
  studio._stageMaskImageCache.set('output:h3c/masks:mask_base.png', fakeImg);
  studio._stageMaskImageCache.set('output:h3c/masks:mask_rev.png', fakeImg);
  studio._stageMaskImageCache.set('output:h3c/masks:mask_fast.png', fakeImg);

  // 1. Slow clip (0.5x, start=0, vis=96): timeline frame 48 -> source frame 24
  editor.select(0);
  studio.inspect({ kind: 'patch', boxId: 'b_slow', patchId: 'p_slow' });
  await tick();

  playheadFrame = 48;
  editor.playheadFrame = 48;
  assert.equal(studio.clipLocalFrameFor('b_slow'), 24);
  assert.equal(pi.addGuideAnchor(), 24, 'PatchInspector addGuideAnchor uses retimed source frame 24 on 0.5x clip');
  assert.equal(pi.addMaskKeyframe(), 24, 'PatchInspector addMaskKeyframe uses retimed source frame 24 on 0.5x clip');

  seekedFrames = [];
  studio.seekClipLocalFrame('b_slow', 24);
  assert.equal(seekedFrames[0], 48, 'seekClipLocalFrame seeks to timeline frame 48 for source frame 24 on 0.5x clip');

  // Mask preview visible inside [12, 36) -> timeline [24, 72) and hidden outside
  playheadFrame = 20; // source 10 (outside [12, 36))
  studio.syncStageMaskPreview();
  assert.equal(studio.stageMaskPreview.hidden, true, 'mask hidden before slow patch start (src 10 < 12)');
  playheadFrame = 48; // source 24 (inside [12, 36))
  studio.syncStageMaskPreview();
  assert.equal(studio.stageMaskPreview.hidden, false, 'mask visible inside slow patch (src 24)');
  playheadFrame = 80; // source 40 (outside [12, 36))
  studio.syncStageMaskPreview();
  assert.equal(studio.stageMaskPreview.hidden, true, 'mask hidden after slow patch end (src 40 >= 36)');

  // Check .h3ct-patch-bar on slow clip: [12, 36) -> [24, 72] of 96 => left 25%, width 50%
  editor.renderTrack();
  const slowBar = byClass(editor.stackEl, 'h3ct-patch-bar')[0];
  assert.equal(slowBar.style.left, '25.000%');
  assert.equal(slowBar.style.width, '50.000%');

  // 2. Reversed trimmed clip ([10, 40), reverse=true, start=96, vis=30) with patch [20, 40)
  editor.select(1);
  studio.inspect({ kind: 'patch', boxId: 'b_rev', patchId: 'p_rev' });
  await tick();

  // First visible frame of reversed clip (globalFrame = 96, visOffset = 0) resolves to source frame 39 (inside [20, 40)!)
  playheadFrame = 96;
  editor.playheadFrame = 96;
  assert.equal(studio.clipLocalFrameFor('b_rev'), 39, 'first visible frame of reversed clip resolves to tOut - 1 = 39');
  assert.equal(pi.addGuideAnchor(), 39, 'addGuideAnchor at first visible frame of reversed clip stores source frame 39');
  assert.equal(pi.addMaskKeyframe(), 39, 'addMaskKeyframe at first visible frame of reversed clip stores source frame 39');
  studio.syncStageMaskPreview();
  assert.equal(studio.stageMaskPreview.hidden, false, 'mask preview visible on first visible frame of reversed clip');

  // Timeline offset 19 (globalFrame = 115) -> source 20 (inside [20, 40)) -> visible
  playheadFrame = 115;
  studio.syncStageMaskPreview();
  assert.equal(studio.stageMaskPreview.hidden, false, 'mask preview visible at reversed patch tail (src 20)');

  // Timeline offset 20 (globalFrame = 116) -> source 19 (outside [20, 40)) -> hidden
  playheadFrame = 116;
  studio.syncStageMaskPreview();
  assert.equal(studio.stageMaskPreview.hidden, true, 'mask preview hidden past reversed patch (src 19 < 20)');

  // Seeking to source frame 39 lands at clipStart (96); seeking to source frame 20 lands at 96 + 19 = 115
  seekedFrames = [];
  studio.seekClipLocalFrame('b_rev', 39);
  assert.equal(seekedFrames[0], 96);
  studio.seekClipLocalFrame('b_rev', 20);
  assert.equal(seekedFrames[1], 115);

  // .h3ct-patch-bar for [20, 40) on reversed [10, 40) sits on the LEFT edge: [0, 20] of 30 => left 0%, width 66.667%
  editor.renderTrack();
  const revBar = byClass(editor.stackEl, 'h3ct-patch-bar')[0];
  assert.equal(revBar.style.left, '0.000%');
  assert.equal(revBar.style.width, '66.667%');

  // 3. Fast clip (2.0x, start=126, vis=24) with patch [12, 36) -> timeline [6, 18] of 24 => left 25%, width 50%
  editor.select(2);
  studio.inspect({ kind: 'patch', boxId: 'b_fast', patchId: 'p_fast' });
  await tick();

  playheadFrame = 126 + 12; // offset 12 -> source 24
  editor.playheadFrame = playheadFrame;
  assert.equal(studio.clipLocalFrameFor('b_fast'), 24);
  studio.syncStageMaskPreview();
  assert.equal(studio.stageMaskPreview.hidden, false, 'mask preview visible inside 2.0x patch');
  playheadFrame = 126 + 20; // offset 20 -> source 40 (outside [12, 36))
  studio.syncStageMaskPreview();
  assert.equal(studio.stageMaskPreview.hidden, true, 'mask preview hidden outside 2.0x patch');

  seekedFrames = [];
  studio.seekClipLocalFrame('b_fast', 24);
  assert.equal(seekedFrames[0], 126 + 12);

  editor.renderTrack();
  const fastBar = byClass(editor.stackEl, 'h3ct-patch-bar')[0];
  assert.equal(fastBar.style.left, '25.000%');
  assert.equal(fastBar.style.width, '50.000%');

  // 4. Unstacked raw take continues mapping directly to raw source seconds without retiming
  const rawVideo = document.createElement('video');
  rawVideo.videoWidth = 640;
  rawVideo.videoHeight = 360;
  rawVideo.dataset.view = 'take';
  rawVideo.dataset.box = 'b_rev';
  rawVideo.dataset.stacked = '';
  rawVideo.currentTime = 25 / 24;
  studio.view = 'take';
  studio.screen.replaceChildren(rawVideo);
  assert.equal(studio.clipLocalFrameFor('b_rev'), 25, 'unstacked raw take reads raw video frame directly');
  studio.seekClipLocalFrame('b_rev', 30);
  assert.ok(Math.abs(rawVideo.currentTime - 30 / 24) < 1e-6, 'unstacked raw take seeks raw video seconds directly');
});

test('Retimed clips: PatchInspector clipLocalPlayhead uses raw video frame on unstacked raw takes without off-by-1 shift', async () => {
  const doc = {
    version: 1,
    requires: ['clip-edits-1'],
    prompt: '',
    boxes: [
      {
        id: 'b_rev_raw',
        frames: 48,
        exact: true,
        trim_in: 10,
        trim_out: 40,
        reverse: true, // visible = 30, start = 0
        seed: 1,
        prompt: 'Reversed raw take clip',
        patches: [
          {
            id: 'p_rev_raw',
            kind: 'keyframe_chunk',
            in_frame: 15,
            out_frame: 38,
            keyframe_guides: [{ frame: 15, image: null, retouch_prompt: '' }],
            spatial_mask: {
              file: { filename: 'mask_rev_raw.png', subfolder: 'h3c/masks', type: 'output' },
              feather_px: 4,
              invert: false,
              keyframes: [{ frame: 15, tx: 0, ty: 0, sx: 1, sy: 1, rot_deg: 0 }],
            },
            prompt: 'Reversed raw take patch',
          },
        ],
      },
    ],
  };

  const { studio, editor } = await makeHarness(doc, {
    status: {
      ok: true,
      boxes: [
        { id: 'b_rev_raw', status: 'done', video: { file: { filename: 'seg_rev_raw.mp4' }, frames: 48, fps: 24 } },
      ],
    },
  });

  const pi = studio.patchInspector;
  editor.select(0);
  studio.inspect({ kind: 'patch', boxId: 'b_rev_raw', patchId: 'p_rev_raw' });
  await tick();

  // Mount an unstacked raw take at source frame 30; boundary-space timeline sync places playhead at tOut - 30 = 10.
  const rawVideo = document.createElement('video');
  rawVideo.videoWidth = 640;
  rawVideo.videoHeight = 360;
  rawVideo.dataset.view = 'take';
  rawVideo.dataset.box = 'b_rev_raw';
  rawVideo.dataset.stacked = '';
  rawVideo.currentTime = 30 / 24;
  studio.view = 'take';
  studio.screen.replaceChildren(rawVideo);
  editor.playheadFrame = 10;
  studio.currentPlayheadFrame = () => 10;

  assert.equal(pi.addGuideAnchor(), 30, 'unstacked raw take addGuideAnchor uses exact raw frame 30 (not 29)');
  assert.equal(pi.addMaskKeyframe(), 30, 'unstacked raw take addMaskKeyframe uses exact raw frame 30 (not 29)');

  // Moving the active guide to the playhead at raw source frame 26 (timeline offset 14) must land on 26, not 25.
  rawVideo.currentTime = 26 / 24;
  editor.playheadFrame = 14;
  studio.currentPlayheadFrame = () => 14;
  pi.setGuideFrameFromPlayhead();
  const guides = editor.state.boxes[0].patches[0].keyframe_guides;
  assert.ok(guides.some((g) => g.frame === 26), 'setGuideFrameFromPlayhead lands on exact raw frame 26');
  assert.ok(!guides.some((g) => g.frame === 25), 'setGuideFrameFromPlayhead does not shift off-by-1 to 25');

  // Stacked take still projects playhead through timelineOffsetToSourceFrame(..., { inclusive: true }): offset 10 -> 39 - 10 = 29.
  rawVideo.dataset.stacked = '1';
  editor.playheadFrame = 10;
  studio.currentPlayheadFrame = () => 10;
  assert.equal(pi.addGuideAnchor(), 29, 'stacked take maps timeline offset 10 to inclusive reversed source frame 29');
});

test('Retimed clips: layered renderStack projects on-screen bars, shot ticks, and swap handles in retimed timeline coordinates', async () => {
  const makeLayeredBox = (id, extra, cutAt, previewFrame) => ({
    id,
    frames: 48,
    exact: true,
    seed: 1,
    prompt: `Layered ${id}`,
    layers: [
      {
        id: `${id}_l1`,
        seed: 2,
        previews: [
          { target: { kind: 'shot', shot: 1 }, guide: true, frame: previewFrame },
        ],
      },
    ],
    switch: {
      fade: 4,
      cuts: [{ at: cutAt, to: `${id}_l1` }],
    },
    ...extra,
  });

  const doc = {
    version: 1,
    requires: ['clip-edits-1'],
    prompt: '',
    boxes: [
      makeLayeredBox('b_layer_slow', { speed: 0.5 }, 24, 12), // visible 96
      makeLayeredBox('b_layer_fast', { cut: true, speed: 2.0 }, 24, 36), // visible 24
      makeLayeredBox('b_layer_rev', { cut: true, reverse: true }, 12, 36), // visible 48
    ],
  };

  const { editor } = await makeHarness(doc, {
    status: {
      ok: true,
      boxes: [
        { id: 'b_layer_slow', status: 'done', video: { file: { filename: 'l_slow.mp4' }, frames: 48, fps: 24 } },
        { id: 'b_layer_fast', status: 'done', video: { file: { filename: 'l_fast.mp4' }, frames: 48, fps: 24 } },
        { id: 'b_layer_rev', status: 'done', video: { file: { filename: 'l_rev.mp4' }, frames: 48, fps: 24 } },
      ],
    },
  });

  // 1. Slow 0.5x (48 source -> 96 visible): cut at 24 -> 50%, preview at 12 -> 25%
  editor.select(0);
  editor.renderTrack();
  const slowRows = byClass(editor.stackEl, 'h3ct-stack-row');
  assert.equal(slowRows.length, 2);
  const slowMainOn = byClass(slowRows[0], 'h3ct-onscreen')[0];
  const slowLayerOn = byClass(slowRows[1], 'h3ct-onscreen')[0];
  const slowSwap = byClass(slowRows[1], 'h3ct-swap')[0];
  const slowTick = byClass(slowRows[1], 'h3ct-shot-tick')[0];
  assert.equal(slowMainOn.style.left, '0.000%');
  assert.equal(slowMainOn.style.width, '50.000%');
  assert.equal(slowLayerOn.style.left, '50.000%');
  assert.equal(slowLayerOn.style.width, '50.000%');
  assert.equal(slowSwap.style.left, '50.000%');
  assert.equal(slowTick.style.left, '25.000%');

  // 2. Fast 2.0x (48 source -> 24 visible): cut at 24 -> 50%, preview at 36 -> 75% (no >100% overflow)
  editor.select(1);
  editor.renderTrack();
  const fastRows = byClass(editor.stackEl, 'h3ct-stack-row');
  assert.equal(fastRows.length, 2);
  const fastMainOn = byClass(fastRows[0], 'h3ct-onscreen')[0];
  const fastLayerOn = byClass(fastRows[1], 'h3ct-onscreen')[0];
  const fastSwap = byClass(fastRows[1], 'h3ct-swap')[0];
  const fastTick = byClass(fastRows[1], 'h3ct-shot-tick')[0];
  assert.equal(fastMainOn.style.left, '0.000%');
  assert.equal(fastMainOn.style.width, '50.000%');
  assert.equal(fastLayerOn.style.left, '50.000%');
  assert.equal(fastLayerOn.style.width, '50.000%');
  assert.equal(fastSwap.style.left, '50.000%');
  assert.equal(fastTick.style.left, '75.000%');

  // 3. Reversed (48 source -> 48 visible): main [0, 12) -> [36, 48) (left 75%, width 25%),
  //    layer [12, 48) -> [0, 36) (left 0%, width 75%), swap at 12 -> 75%, preview at 36 -> 25%
  editor.select(2);
  editor.renderTrack();
  const revRows = byClass(editor.stackEl, 'h3ct-stack-row');
  assert.equal(revRows.length, 2);
  const revMainOn = byClass(revRows[0], 'h3ct-onscreen')[0];
  const revLayerOn = byClass(revRows[1], 'h3ct-onscreen')[0];
  const revSwap = byClass(revRows[1], 'h3ct-swap')[0];
  const revTick = byClass(revRows[1], 'h3ct-shot-tick')[0];
  assert.equal(revMainOn.style.left, '75.000%');
  assert.equal(revMainOn.style.width, '25.000%');
  assert.equal(revLayerOn.style.left, '0.000%');
  assert.equal(revLayerOn.style.width, '75.000%');
  assert.equal(revSwap.style.left, '75.000%');
  assert.equal(revTick.style.left, '25.000%');
});

test('Studio global history shortcut never calls host.undo/redo while mask editor is open, and Studio.inspect guards dirty mask switches', async () => {
  const doc = {
    version: 1,
    prompt: '',
    boxes: [
      {
        id: 'b1',
        frames: 90,
        exact: true,
        prompt: 'Wide street.',
        seed: 7,
        patches: [
          { id: 'p1', kind: 'ai_chunk', in_frame: 0, out_frame: 30, prompt: 'Fix 1', audio_mode: 'keep_original' },
          { id: 'p2', kind: 'ai_chunk', in_frame: 30, out_frame: 60, prompt: 'Fix 2', audio_mode: 'keep_original' },
        ],
      },
    ],
  };
  const { studio, host } = await makeHarness(doc, {
    status: {
      ok: true,
      boxes: [{ id: 'b1', status: 'done', video: { file: { filename: 'b1.mp4', subfolder: 'h3', type: 'output' }, frames: 90, fps: 24 } }],
    },
  });

  let hostUndoCalls = 0;
  let hostRedoCalls = 0;
  host.undo = () => { hostUndoCalls += 1; };
  host.redo = () => { hostRedoCalls += 1; };

  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p1' });
  studio.patchInspector.openMaskEditor();
  assert.equal(studio.patchInspector._maskOpen, true);

  // Dispatch Ctrl+Z, Ctrl+Shift+Z, and Ctrl+Y directly to studio.root keydown handler while mask is open
  for (const init of [
    { key: 'z', code: 'KeyZ', ctrlKey: true, shiftKey: false },
    { key: 'Z', code: 'KeyZ', ctrlKey: true, shiftKey: true },
    { key: 'y', code: 'KeyY', ctrlKey: true, shiftKey: false },
  ]) {
    let prevented = false;
    let stopped = false;
    studio.root.dispatchEvent({
      type: 'keydown',
      key: init.key,
      code: init.code,
      ctrlKey: init.ctrlKey,
      metaKey: false,
      altKey: false,
      shiftKey: init.shiftKey,
      repeat: false,
      isComposing: false,
      target: studio.patchInspector._maskCanvasEl,
      preventDefault() { prevented = true; },
      stopPropagation() { stopped = true; },
      stopImmediatePropagation() { stopped = true; },
    });
    assert.equal(prevented, true);
    assert.equal(stopped, true);
  }
  assert.equal(hostUndoCalls, 0, 'Studio must never call host.undo() while mask editor is open');
  assert.equal(hostRedoCalls, 0, 'Studio must never call host.redo() while mask editor is open');

  // Paint a stroke so mask is dirty, then attempt Studio.inspect on another patch -> blocked by inline confirmation strip
  studio.patchInspector.applyMaskRectPercent(25, 25, 50, 50, 'Center');
  assert.equal(studio.patchInspector._maskDirty, true);
  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p2' });
  assert.equal(studio.inspectorTarget.patchId, 'p1', 'Studio.inspect must keep current patch until dirty guard is resolved');
  assert.equal(studio.patchInspector._maskConfirmEl.hidden, false);

  // Clicking Discard completes the pending Studio.inspect switch
  studio.patchInspector._maskConfirmDiscardBtn.click();
  assert.equal(studio.patchInspector._maskOpen, false);
  assert.equal(studio.inspectorTarget.patchId, 'p2', 'Discard must complete pending Studio.inspect target switch');

  // Switching from dirty mask to a non-patch target resets mask canvas state including params
  studio.patchInspector.openMaskEditor();
  studio.patchInspector._maskFeatherPx = 36;
  studio.patchInspector._maskDilationPx = 8;
  studio.patchInspector._maskInvert = true;
  studio.patchInspector.applyMaskRectPercent(25, 25, 50, 50, 'Center');
  studio.inspect({ kind: 'clip', box: 'b1' });
  assert.equal(studio.inspectorTarget.kind, 'patch');
  assert.equal(studio.patchInspector._maskConfirmEl.hidden, false);
  studio.patchInspector._maskConfirmDiscardBtn.click();
  assert.equal(studio.inspectorTarget.kind, 'clip');
  assert.equal(studio.patchInspector._maskOpen, false);
  assert.equal(studio.patchInspector._maskDirty, false);
  assert.equal(studio.patchInspector._maskStrokes.length, 0);
  assert.equal(studio.patchInspector._maskFeatherPx, 12);
  assert.equal(studio.patchInspector._maskDilationPx, 0);
  assert.equal(studio.patchInspector._maskInvert, false);
});

test('Dirty mask strokes and redo stack do not leak across Studio.onProjectSwitched() or Studio.close()', async () => {
  const doc = {
    version: 1,
    prompt: '',
    boxes: [
      {
        id: 'b1',
        frames: 90,
        exact: true,
        prompt: 'Wide street.',
        seed: 7,
        patches: [
          { id: 'p1', kind: 'ai_chunk', in_frame: 0, out_frame: 30, prompt: 'Fix 1', audio_mode: 'keep_original' },
        ],
      },
    ],
  };
  const { studio, host } = await makeHarness(doc, {
    status: {
      ok: true,
      boxes: [{ id: 'b1', status: 'done', video: { file: { filename: 'b1.mp4', subfolder: 'h3', type: 'output' }, frames: 90, fps: 24 } }],
    },
  });

  // 1. Create dirty strokes + redo entry, then trigger onProjectSwitched()
  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p1' });
  studio.patchInspector.openMaskEditor();
  studio.patchInspector.applyMaskRectPercent(10, 10, 30, 30, 'First');
  studio.patchInspector.applyMaskRectPercent(50, 50, 30, 30, 'Second');
  studio.patchInspector.undoMaskStroke();
  assert.equal(studio.patchInspector._maskDirty, true);
  assert.equal(studio.patchInspector._maskStrokes.length, 1);
  assert.equal(studio.patchInspector._maskRedoStrokes.length, 1);

  studio.onProjectSwitched();
  assert.equal(studio.patchInspector._maskOpen, false);
  assert.equal(studio.patchInspector.target, null);
  assert.equal(studio.patchInspector._maskTargetKey, null);
  assert.equal(studio.patchInspector._maskDirty, false);
  assert.equal(studio.patchInspector._maskStrokes.length, 0);
  assert.equal(studio.patchInspector._maskRedoStrokes.length, 0);

  // Re-inspecting same b1:p1 in the switched project must start clean
  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p1' });
  studio.patchInspector.openMaskEditor();
  assert.equal(studio.patchInspector._maskStrokes.length, 0);
  assert.equal(studio.patchInspector._maskRedoStrokes.length, 0);
  assert.equal(studio.patchInspector._maskDirty, false);

  // 2. Create dirty strokes + redo entry again, then close Studio and reopen
  studio.patchInspector.applyMaskRectPercent(20, 20, 40, 40, 'Third');
  studio.patchInspector.applyMaskRectPercent(60, 60, 20, 20, 'Fourth');
  studio.patchInspector.undoMaskStroke();
  assert.equal(studio.patchInspector._maskDirty, true);
  assert.equal(studio.patchInspector._maskStrokes.length, 1);
  assert.equal(studio.patchInspector._maskRedoStrokes.length, 1);

  studio.close();
  assert.equal(studio.patchInspector._maskOpen, false);
  assert.equal(studio.patchInspector.target, null);
  assert.equal(studio.patchInspector._maskTargetKey, null);
  assert.equal(studio.patchInspector._maskDirty, false);
  assert.equal(studio.patchInspector._maskStrokes.length, 0);
  assert.equal(studio.patchInspector._maskRedoStrokes.length, 0);

  studio.open(host);
  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p1' });
  studio.patchInspector.openMaskEditor();
  assert.equal(studio.patchInspector._maskStrokes.length, 0);
  assert.equal(studio.patchInspector._maskRedoStrokes.length, 0);
  assert.equal(studio.patchInspector._maskDirty, false);
});


