import test from 'node:test';
import assert from 'node:assert/strict';
import {
  formatTriggerWordsNotice,
  hasCollapsedOptionalSockets,
  isOptionalCanvasSocket,
  optionalSocketsExpanded,
  resolveTriggerWords,
  revealOptionalSocket,
  setOptionalSocketsExpanded,
  syncOptionalSockets,
} from '../../web/h3c_timeline_sockets.mjs';
import {
  OPTIONAL_SOCKET_COPY,
  formatUnwiredSocketGuidance,
  missingSocketFromError,
  unwiredSocketError,
} from '../../web/h3c_copy.mjs';
import { buttonNamed, installDom } from './fake_dom.mjs';

function makeNode(inputs, properties = {}) {
  const node = {
    properties,
    inputs: inputs.map((slot) => ({ link: null, ...slot })),
    removeInput(index) {
      this.inputs.splice(index, 1);
    },
    addInput(name, type, extra = {}) {
      this.inputs.push({ name, type, link: null, ...extra });
    },
  };
  return node;
}

test('isOptionalCanvasSocket identifies optional reference and add-on sockets while excluding core and widget inputs', () => {
  for (const name of [
    'still_recipe',
    'still_image',
    'story',
    'text_generator',
    'trigger_words',
    'images',
    'images.image1',
    'audios.audio1',
    'videos.video1',
    'video_audios.video_audio1',
  ]) {
    assert.equal(isOptionalCanvasSocket({ name, type: 'ANY' }), true, `${name} should be optional`);
  }

  for (const name of ['clip', 'vae', 'audio_vae', 'negative']) {
    assert.equal(isOptionalCanvasSocket({ name, type: 'ANY' }), false, `${name} should be core`);
  }

  assert.equal(
    isOptionalCanvasSocket({ name: 'text_generator', type: 'STRING', widget: { name: 'text_generator' } }),
    false,
    'widget-backed inputs must never be treated as removable canvas sockets'
  );
  assert.equal(
    isOptionalCanvasSocket({ name: 'trigger_words', type: 'STRING', widget: { name: 'trigger_words' } }),
    false,
    'widget-backed trigger_words must never be treated as removable canvas socket'
  );
});

test('syncOptionalSockets collapses unconnected optional sockets by default and restores them when expanded', () => {
  const node = makeNode([
    { name: 'clip', type: 'CLIP', link: 1 },
    { name: 'vae', type: 'VAE', link: 2 },
    { name: 'audio_vae', type: 'VAE', link: 3 },
    { name: 'negative', type: 'CONDITIONING', link: null },
    { name: 'images.image1', type: 'IMAGE', shape: 7 },
    { name: 'audios.audio1', type: 'AUDIO', shape: 7 },
    { name: 'videos.video1', type: 'IMAGE', shape: 7 },
    { name: 'video_audios.video_audio1', type: 'AUDIO', shape: 7 },
    { name: 'still_recipe', type: 'H3C_STILL_RECIPE', shape: 7 },
    { name: 'still_image', type: 'IMAGE', shape: 7 },
    { name: 'story', type: 'H3C_STORY', shape: 7 },
    { name: 'text_generator', type: 'STRING', shape: 7 },
    { name: 'trigger_words', type: 'STRING', shape: 7 },
  ]);

  const collapsed = syncOptionalSockets(node);
  assert.equal(collapsed.collapsed, 9);
  assert.equal(hasCollapsedOptionalSockets(node), true);
  assert.equal(optionalSocketsExpanded(node), false);
  assert.deepEqual(
    node.inputs.map((i) => i.name),
    ['clip', 'vae', 'audio_vae', 'negative']
  );

  const restored = setOptionalSocketsExpanded(node, true);
  assert.equal(restored.restored, 9);
  assert.equal(optionalSocketsExpanded(node), true);
  assert.equal(hasCollapsedOptionalSockets(node), false);
  assert.deepEqual(
    node.inputs.map((i) => i.name),
    [
      'clip',
      'vae',
      'audio_vae',
      'negative',
      'images.image1',
      'audios.audio1',
      'videos.video1',
      'video_audios.video_audio1',
      'still_recipe',
      'still_image',
      'story',
      'text_generator',
      'trigger_words',
    ]
  );
});

test('syncOptionalSockets preserves connected optional sockets and connected Autogrow groups in saved workflows', () => {
  const node = makeNode([
    { name: 'clip', type: 'CLIP', link: 1 },
    { name: 'vae', type: 'VAE', link: 2 },
    { name: 'audio_vae', type: 'VAE', link: 3 },
    { name: 'images.image1', type: 'IMAGE', link: 10 },
    { name: 'images.image2', type: 'IMAGE', link: null },
    { name: 'audios.audio1', type: 'AUDIO', link: null },
    { name: 'still_recipe', type: 'H3C_STILL_RECIPE', link: 11 },
    { name: 'story', type: 'H3C_STORY', link: null },
    { name: 'text_generator', type: 'STRING', link: 12 },
    { name: 'trigger_words', type: 'STRING', link: 13 },
  ]);

  const result = syncOptionalSockets(node);
  assert.equal(result.collapsed, 2);
  assert.deepEqual(
    node.inputs.map((i) => i.name),
    ['clip', 'vae', 'audio_vae', 'images.image1', 'images.image2', 'still_recipe', 'text_generator', 'trigger_words']
  );
  assert.equal(node.inputs.find((i) => i.name === 'still_recipe').link, 11);
  assert.equal(node.inputs.find((i) => i.name === 'text_generator').link, 12);
  assert.equal(node.inputs.find((i) => i.name === 'trigger_words').link, 13);
});

test('resolveTriggerWords reports unwired, static primitive, bypassed, muted, last-rendered, and runtime-only states', () => {
  const nodesById = new Map();
  const links = new Map();
  const graph = {
    links,
    getNodeById: (id) => nodesById.get(id) ?? null,
  };

  // Unwired
  const timeline = { graph, inputs: [{ name: 'trigger_words', type: 'STRING', link: null }] };
  assert.deepEqual(resolveTriggerWords(timeline), { wired: false, sourceTitle: '', tokens: '', tokensSource: null });

  // Wired to static PrimitiveString
  nodesById.set(10, {
    id: 10,
    title: 'Trigger Words',
    comfyClass: 'PrimitiveString',
    outputs: [{ name: 'STRING', type: 'STRING' }],
    widgets: [{ name: 'value', value: 'watercolor_fx, ink_outline' }],
    inputs: [],
  });
  links.set(100, { origin_id: 10, origin_slot: 0 });
  timeline.inputs[0].link = 100;
  assert.deepEqual(resolveTriggerWords(timeline), {
    wired: true,
    sourceTitle: 'Trigger Words',
    tokens: 'watercolor_fx, ink_outline',
    tokensSource: 'static',
  });

  // Bypassed passthrough node forwards to static PrimitiveString
  nodesById.set(11, {
    id: 11,
    title: 'Bypassed Toggle',
    mode: 4,
    inputs: [{ name: 'text', type: 'STRING', link: 100 }],
    outputs: [{ name: 'filtered_trigger_words', type: 'STRING' }],
  });
  links.set(101, { origin_id: 11, origin_slot: 0 });
  timeline.inputs[0].link = 101;
  assert.deepEqual(resolveTriggerWords(timeline), {
    wired: true,
    sourceTitle: 'Trigger Words',
    tokens: 'watercolor_fx, ink_outline',
    tokensSource: 'static',
  });

  // Muted upstream node reports unwired
  nodesById.set(12, { id: 12, title: 'Muted Lora', mode: 2, outputs: [{ name: 'trigger_words', type: 'STRING' }] });
  links.set(102, { origin_id: 12, origin_slot: 0 });
  timeline.inputs[0].link = 102;
  assert.deepEqual(resolveTriggerWords(timeline), { wired: false, sourceTitle: '', tokens: '', tokensSource: null });

  // Runtime-only Lora Loader (does not read unrelated lora_name widget)
  nodesById.set(13, {
    id: 13,
    title: 'Lora Loader (LoraManager)',
    comfyClass: 'Lora Loader (LoraManager)',
    outputs: [{ name: 'trigger_words', type: 'STRING' }],
    widgets: [{ name: 'lora_name', value: 'watercolor.safetensors' }],
    inputs: [],
  });
  links.set(103, { origin_id: 13, origin_slot: 0 });
  timeline.inputs[0].link = 103;
  assert.deepEqual(resolveTriggerWords(timeline), {
    wired: true,
    sourceTitle: 'Lora Loader (LoraManager)',
    tokens: '',
    tokensSource: 'runtime',
  });

  // Falls back to last-rendered settings.trigger_words from status
  const status = {
    boxes: [
      { id: 'b1', trigger_words: 'watercolor_fx, ink_outline' },
      { id: 'b2', trigger_words: 'oil_paint' },
    ],
  };
  assert.deepEqual(resolveTriggerWords(timeline, { status, boxId: 'b2' }), {
    wired: true,
    sourceTitle: 'Lora Loader (LoraManager)',
    tokens: 'oil_paint',
    tokensSource: 'last_rendered',
  });
});

test('formatTriggerWordsNotice formats hidden, static, last-rendered, and runtime notices', () => {
  assert.equal(formatTriggerWordsNotice(null).visible, false);
  assert.equal(formatTriggerWordsNotice({ wired: false }).visible, false);

  const staticFmt = formatTriggerWordsNotice({
    wired: true,
    sourceTitle: 'Lora Loader (LoraManager)',
    tokens: 'watercolor_fx, ink_outline',
    tokensSource: 'static',
  });
  assert.equal(staticFmt.visible, true);
  assert.equal(staticFmt.lead, 'Wired from ');
  assert.equal(staticFmt.tokensPrefix, ': ');
  assert.equal(staticFmt.tokensSuffix, '');

  const lastFmt = formatTriggerWordsNotice({
    wired: true,
    sourceTitle: 'Lora Loader (LoraManager)',
    tokens: 'watercolor_fx',
    tokensSource: 'last_rendered',
  });
  assert.equal(lastFmt.tokensPrefix, ' (last rendered: ');
  assert.equal(lastFmt.tokensSuffix, ')');

  const runtimeFmt = formatTriggerWordsNotice({
    wired: true,
    sourceTitle: '',
    tokens: '',
    tokensSource: 'runtime',
  });
  assert.equal(runtimeFmt.lead, 'Wired on node');
  assert.equal(runtimeFmt.tokensPrefix, '');
});

test('revealOptionalSocket exposes only the requested socket without expanding all optional groups', () => {
  const node = makeNode([
    { name: 'clip', type: 'CLIP', link: 1 },
    { name: 'vae', type: 'VAE', link: 2 },
    { name: 'images.image1', type: 'IMAGE', shape: 7 },
    { name: 'audios.audio1', type: 'AUDIO', shape: 7 },
    { name: 'still_recipe', type: 'H3C_STILL_RECIPE', shape: 7 },
    { name: 'still_image', type: 'IMAGE', shape: 7 },
    { name: 'story', type: 'H3C_STORY', shape: 7 },
    { name: 'text_generator', type: 'STRING', shape: 7 },
    { name: 'trigger_words', type: 'STRING', shape: 7 },
  ]);

  syncOptionalSockets(node);
  assert.deepEqual(node.inputs.map((i) => i.name), ['clip', 'vae']);
  assert.equal(optionalSocketsExpanded(node), false);

  const revealStill = revealOptionalSocket(node, 'still_image');
  assert.equal(revealStill.revealed, 1);
  assert.equal(revealStill.alreadyVisible, true);
  assert.equal(revealStill.group, 'still_image');
  assert.deepEqual(node.inputs.map((i) => i.name), ['clip', 'vae', 'still_image']);
  assert.equal(optionalSocketsExpanded(node), false, 'targeted reveal must not expand all optional sockets');
  assert.equal(hasCollapsedOptionalSockets(node), true, 'other optional sockets stay collapsed');

  // Re-running syncOptionalSockets preserves the revealed socket while keeping others collapsed.
  const resync = syncOptionalSockets(node);
  assert.equal(resync.collapsed, 0);
  assert.deepEqual(node.inputs.map((i) => i.name), ['clip', 'vae', 'still_image']);

  // Second targeted reveal exposes text_generator alongside still_image only.
  const revealText = revealOptionalSocket(node, 'text_generator');
  assert.equal(revealText.revealed, 1);
  assert.deepEqual(node.inputs.map((i) => i.name), ['clip', 'vae', 'still_image', 'text_generator']);

  // Connect still_image, then explicitly hide optional sockets: connected still_image stays, unconnected text_generator hides.
  node.inputs.find((i) => i.name === 'still_image').link = 99;
  const hidden = setOptionalSocketsExpanded(node, false);
  assert.equal(hidden.collapsed, 1);
  assert.deepEqual(node.inputs.map((i) => i.name), ['clip', 'vae', 'still_image']);
});

test('formatUnwiredSocketGuidance and unwiredSocketError centralize copy across all unwired surfaces', () => {
  const stillContexts = [
    'referenceGeneration',
    'stillGeneratorSettings',
    'stillBatch',
    'stillPreparation',
    'fixWithAi',
    'fixWithAiPixelRequired',
    'referencesBanner',
  ];
  for (const ctx of stillContexts) {
    const msg = formatUnwiredSocketGuidance('still_image', ctx);
    assert.match(msg, /still_image/, `${ctx} must name still_image`);
    assert.match(msg, /Reveal/i, `${ctx} must explain how to reveal still_image`);
  }

  for (const ctx of ['projectGraphSettings', 'storyBackendFallback', 'storyBanner']) {
    const msg = formatUnwiredSocketGuidance('text_generator', ctx);
    assert.match(msg, /text_generator/, `${ctx} must name text_generator`);
    assert.match(msg, /reveal/i, `${ctx} must explain how to reveal text_generator`);
  }

  const err = unwiredSocketError('still_image', 'stillBatch');
  assert.equal(err.h3cMissingSocket, 'still_image');
  assert.equal(missingSocketFromError(err), 'still_image');
  assert.equal(missingSocketFromError(formatUnwiredSocketGuidance('text_generator', 'storyBackendFallback')), 'text_generator');
  assert.equal(missingSocketFromError('Unrelated error'), null);
});

test('TimelineFace Show sockets / Hide sockets button stays synchronized with Advanced toggle and node sockets', async () => {
  installDom();
  const { TimelineFace } = await import('../../web/h3c_timeline_face.mjs');

  const node = makeNode([
    { name: 'clip', type: 'CLIP', link: 1 },
    { name: 'still_image', type: 'IMAGE', shape: 7 },
    { name: 'text_generator', type: 'STRING', shape: 7 },
  ]);
  node.addWidget = (type, name, value, callback, options = {}) => ({ type, name, value, callback, options });
  syncOptionalSockets(node);
  assert.deepEqual(node.inputs.map((i) => i.name), ['clip']);

  const editor = {
    selected: 0,
    state: { boxes: [{ id: 'b1', frames: 39, seed: 1, seed_mode: 'fixed' }] },
    box: () => editor.state.boxes[0],
    boxRenderButton: { disabled: false },
    seedInput: { validationMessage: '', value: '1', dispatchEvent() {} },
    framesInput: { max: 362, value: '39', dispatchEvent() {} },
    refmodFramesField: { title: 'RefMods' },
    rollSeedButton: { click() {} },
    commit() {},
  };

  const toggle = (expanded) => {
    setOptionalSocketsExpanded(node, expanded);
    face.syncOptionalSockets(optionalSocketsExpanded(node));
  };

  const face = new TimelineFace({
    open() {},
    openStory() {},
    renderNext() {},
    renderAll() {},
    editor,
    optionalSockets: () => optionalSocketsExpanded(node),
    onToggleOptionalSockets: toggle,
  });
  face.mountWidgets(node, {
    optionalSockets: () => optionalSocketsExpanded(node),
    onToggleOptionalSockets: toggle,
  });

  assert.equal(face.socketsButton.hidden, false);
  assert.equal(face.socketsButton.textContent, OPTIONAL_SOCKET_COPY.showSocketsLabel);
  assert.equal(face.socketsButton.getAttribute('aria-pressed'), null, 'swapping label must not combine with aria-pressed');
  assert.equal(face.optionalSocketsWidget.value, false);

  const faceStyle = document.getElementById('h3ct-face-style')?.textContent ?? '';
  assert.match(faceStyle, /\.h3ct-face button\s*\{[^}]*min-height:\s*24px/, 'face buttons meet 24px target height');
  assert.match(faceStyle, /\.h3ct-face button:focus-visible\s*\{[^}]*outline:/, 'face buttons have :focus-visible outline');
  assert.ok(document.getElementById('h3c-focus-style'), 'ensureFocusStyle() is injected');

  // Clicking Show sockets reveals all optional sockets and updates both controls.
  face.socketsButton.click();
  assert.equal(optionalSocketsExpanded(node), true);
  assert.deepEqual(node.inputs.map((i) => i.name), ['clip', 'still_image', 'text_generator']);
  assert.equal(face.socketsButton.textContent, OPTIONAL_SOCKET_COPY.hideSocketsLabel);
  assert.equal(face.socketsButton.getAttribute('aria-pressed'), null);
  assert.equal(face.optionalSocketsWidget.value, true);

  // Toggling via Advanced widget collapses sockets and updates the node-face button back to Show sockets.
  face.optionalSocketsWidget.callback(false);
  assert.equal(optionalSocketsExpanded(node), false);
  assert.deepEqual(node.inputs.map((i) => i.name), ['clip']);
  assert.equal(face.socketsButton.textContent, OPTIONAL_SOCKET_COPY.showSocketsLabel);
  assert.equal(face.socketsButton.getAttribute('aria-pressed'), null);
  assert.equal(face.optionalSocketsWidget.value, false);
});

test('StillBatchClient and StillBatchControl display unwired still_image callout with working Reveal button', async () => {
  installDom();
  const body = document.createElement('body');
  document.body = body;
  const { StillBatchClient, StillBatchControl } = await import('../../web/h3c_still_batch.mjs');

  const revealed = [];
  const client = new StillBatchClient({
    readState: () => ({ boxes: [{ id: 'b1', prompt: 'A city street at dusk', frames: 39 }] }),
    context: () => 'ctx1',
    stillControls: async () => null,
    generateStill: async () => ({}),
    writeState: async () => {},
  });

  await assert.rejects(
    () => client.run([{ key: 'b1:first', boxId: 'b1', target: { kind: 'first' }, label: 'Clip 1 · First' }]),
    (err) => err.h3cMissingSocket === 'still_image' && /hidden by default/i.test(err.message),
  );

  const editor = {
    state: { boxes: [{ id: 'b1', prompt: 'A city street at dusk', frames: 39 }] },
    selected: 0,
    readOnly: '',
    host: {
      context: () => 39,
      connected: () => ({ images: [] }),
      referenceContext: () => 'ctx1',
      stillBatch: () => null,
      stillBatchOutcome: () => null,
      startStillBatch: async () => { throw unwiredSocketError('still_image', 'stillBatch'); },
      revealOptionalSocket: (socketName, opts) => revealed.push({ socketName, opts }),
    },
  };
  const control = new StillBatchControl(editor);
  control.open();
  await control.start();

  assert.equal(control.socketCalloutEl.hidden, false, 'unwired still_image callout is visible');
  assert.equal(control.socketRevealButton.textContent, OPTIONAL_SOCKET_COPY.still_image.revealLabel);
  control.socketRevealButton.click();
  assert.deepEqual(revealed, [{ socketName: 'still_image', opts: undefined }]);
  assert.equal(control.dialog.open, false, 'dialog closes when revealing socket');
});

test('PatchInspector Fix with AI shows amber callout and Reveal still_image on node button when unwired', async () => {
  installDom();
  const body = document.createElement('body');
  document.body = body;
  const { PatchInspector } = await import('../../web/h3c_patch_inspector.mjs');

  const revealed = [];
  const patch = {
    id: 'p1',
    kind: 'keyframe_chunk',
    in_frame: 0,
    out_frame: 39,
    prompt: 'Hold steady',
    guides: [{ frame: 0, image: null, retouch_prompt: '' }],
  };
  const box = { id: 'b1', frames: 39, prompt: 'Wide shot', patches: [patch] };
  const editor = {
    state: { boxes: [box] },
    selected: 0,
    readOnly: '',
    status: { boxes: [{ id: 'b1', video: { file: { filename: 'c1.mp4' } } }] },
    commit() {},
    render() {},
    host: {
      stillControls: async () => null,
      generateStill: async () => ({}),
      revealOptionalSocket: (socketName, opts) => revealed.push({ socketName, opts }),
    },
  };
  const studioMock = {
    host: { editor },
    setPage() {},
    backToViewer() {},
    inspect() {},
    playheadFrame: () => 0,
  };

  const inspector = new PatchInspector(studioMock);
  inspector.inspect('b1', 'p1');
  await new Promise((resolve) => setTimeout(resolve, 0));

  const revealBtn = buttonNamed(inspector.root, OPTIONAL_SOCKET_COPY.still_image.revealLabel);
  const showAllBtn = buttonNamed(inspector.root, OPTIONAL_SOCKET_COPY.showAllOptionalLabel);
  assert.ok(revealBtn && !revealBtn.hidden, 'Reveal still_image on node button is rendered and visible');
  assert.ok(showAllBtn && !showAllBtn.hidden, 'Show all optional sockets button is rendered and visible');
  assert.match(inspector.root.textContent, /still_image is hidden by default/i);

  revealBtn.click();
  showAllBtn.click();
  assert.deepEqual(revealed, [
    { socketName: 'still_image', opts: undefined },
    { socketName: 'still_image', opts: { showAll: true } },
  ]);
});

test('Studio keeps Story, Cast, and References tabs visible and shows inline setup banners when optional sockets are unwired', async () => {
  installDom();
  const origCreate = document.createElement.bind(document);
  document.createElement = (tag) => {
    const el = origCreate(tag);
    el.style.setProperty ??= function setProperty(k, v) { this[k] = v; };
    el.style.removeProperty ??= function removeProperty(k) { delete this[k]; };
    return el;
  };
  const proto = Object.getPrototypeOf(document.createElement('div'));
  proto.closest ??= function closest() { return null; };
  proto.click = function click() {
    if (!this.disabled) {
      this.dispatchEvent({ type: 'click', target: this, bubbles: true, button: 0, preventDefault() {}, stopPropagation() {} });
    }
  };
  const body = document.createElement('body');
  document.body = body;
  document.documentElement = document.createElement('html');
  document.addEventListener ??= () => {};
  document.removeEventListener ??= () => {};
  globalThis.window ??= globalThis;
  globalThis.addEventListener ??= () => {};
  globalThis.removeEventListener ??= () => {};
  globalThis.matchMedia ??= () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  globalThis.MutationObserver ??= class { observe() {} disconnect() {} };
  globalThis.innerWidth ??= 1440;
  const { Studio } = await import('../../web/h3c_studio.mjs');

  const revealed = [];
  let textGenWired = false;
  let stillWired = false;
  const prepRoot = document.createElement('details');
  prepRoot.open = false;

  const studio = new Studio();
  studio.host = {
    story: () => null,
    hasTextGenerator: () => textGenWired,
    hasTextAi: () => textGenWired,
    hasStillImageInput: () => stillWired,
    revealOptionalSocket: (socketName, opts) => revealed.push({ socketName, opts }),
    connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
    editor: { state: { boxes: [] }, cast: { preparation: { root: prepRoot } } },
  };
  studio.syncStarterCta();

  // Top-level Story, Cast, References tabs stay visible
  assert.equal(studio.pageButtons.story.hidden, false);
  assert.equal(studio.pageButtons.cast.hidden, false);
  assert.equal(studio.pageButtons.assets.hidden, false);

  // Unwired banners are visible across Story, Cast, References, and Project Graph settings
  assert.equal(studio.storySocketBanner.hidden, false);
  assert.equal(studio.projectTextGeneratorBanner.hidden, false);
  assert.equal(studio.castSocketBanner.hidden, false);
  assert.equal(studio.referencesSocketBanner.hidden, false);

  // Opening ReferencePreparationPanel hides referencesSocketBanner while Prepare is active so References never stacks duplicate callouts
  prepRoot.open = true;
  prepRoot.dispatchEvent({ type: 'toggle', target: prepRoot });
  assert.equal(studio.referencesSocketBanner.hidden, true, 'referencesSocketBanner hides while ReferencePreparationPanel is open on Prepare');
  assert.equal(studio.castSocketBanner.hidden, false, 'castSocketBanner stays visible on Cast since ReferencePreparationPanel moved to References');
  studio.setReferencesTab('pictures');
  assert.equal(studio.referencesSocketBanner.hidden, false, 'referencesSocketBanner reappears when switching to Pictures sub-tab');
  studio.setReferencesTab('prepare');
  assert.equal(studio.referencesSocketBanner.hidden, true, 'referencesSocketBanner hides again when returning to Prepare with panel open');
  prepRoot.open = false;
  prepRoot.dispatchEvent({ type: 'toggle', target: prepRoot });
  assert.equal(studio.referencesSocketBanner.hidden, false, 'referencesSocketBanner reappears when ReferencePreparationPanel closes');

  const revealTextBtn = buttonNamed(studio.projectTextGeneratorBanner, OPTIONAL_SOCKET_COPY.text_generator.revealLabel);
  const revealStillBtn = buttonNamed(studio.referencesSocketBanner, OPTIONAL_SOCKET_COPY.still_image.revealLabel);
  assert.ok(revealTextBtn, 'Project Graph settings has Reveal text_generator on node button');
  assert.ok(revealStillBtn, 'References panel has Reveal still_image on node button');

  revealTextBtn.click();
  revealStillBtn.click();
  assert.deepEqual(revealed, [
    { socketName: 'text_generator', opts: undefined },
    { socketName: 'still_image', opts: undefined },
  ]);

  // Once wired, the corresponding inline setup banners hide automatically
  textGenWired = true;
  stillWired = true;
  studio.syncStarterCta();
  assert.equal(studio.storySocketBanner.hidden, true);
  assert.equal(studio.projectTextGeneratorBanner.hidden, true);
  assert.equal(studio.castSocketBanner.hidden, true);
  assert.equal(studio.referencesSocketBanner.hidden, true);
});

test('FrameImages proactively displays inline still_image callout when stillControls returns null', async () => {
  installDom();
  const proto = Object.getPrototypeOf(document.createElement('div'));
  proto.querySelectorAll ??= () => [];
  const body = document.createElement('body');
  document.body = body;
  const { FrameImages } = await import('../../web/h3c_frame_images.mjs');

  const revealed = [];
  let controlsValue = null;
  const box = { id: 'b1', frames: 39, prompt: 'A foggy harbor at dawn' };
  const editor = {
    state: { boxes: [box] },
    selected: 0,
    readOnly: '',
    status: { boxes: [] },
    commit() {},
    render() {},
    host: {
      context: () => 39,
      connected: () => ({ images: [] }),
      referenceContext: () => 'ctx1',
      viewUrl: (f) => `/view?filename=${f?.filename ?? ''}`,
      stillControls: async () => controlsValue,
      generateStill: async () => ({}),
      revealOptionalSocket: (socketName) => revealed.push(socketName),
    },
  };

  const panel = new FrameImages(editor);
  panel.open('b1', { kind: 'first' });
  await panel.controlsReady;

  assert.equal(panel.recipeAvailable, false);
  assert.equal(panel.socketCalloutEl.hidden, false, 'proactive .h3c-socket-callout is visible when recipeAvailable is false');
  assert.equal(panel.revealSocketButton.hidden, false, 'Reveal still_image on node button is visible');
  assert.match(panel.socketCalloutEl.textContent, /still_image is hidden by default/i);

  panel.revealSocketButton.click();
  await Promise.resolve();
  assert.deepEqual(revealed, ['still_image']);

  // Once still_image is wired and controls resolve, the callout hides automatically.
  controlsValue = { label: 'Flux', adapter: 'pixels' };
  await panel.refreshControls();
  assert.equal(panel.recipeAvailable, true);
  assert.equal(panel.socketCalloutEl.hidden, true, 'callout hides once still_image recipe is wired');
});

test('PatchInspector does not show Reveal still_image button on unrelated server/network errors', async () => {
  installDom();
  const body = document.createElement('body');
  document.body = body;
  const { PatchInspector } = await import('../../web/h3c_patch_inspector.mjs');

  const patch = {
    id: 'p1',
    kind: 'keyframe_chunk',
    in_frame: 0,
    out_frame: 39,
    prompt: 'Hold steady',
    guides: [{ frame: 0, image: null, retouch_prompt: '' }],
  };
  const box = { id: 'b1', frames: 39, prompt: 'Wide shot', patches: [patch] };
  const editor = {
    state: { boxes: [box] },
    selected: 0,
    readOnly: '',
    status: { boxes: [{ id: 'b1', video: { file: { filename: 'c1.mp4' } } }] },
    commit() {},
    render() {},
    host: {
      stillControls: async () => { throw new Error('504 Gateway Timeout'); },
      generateStill: async () => ({}),
      revealOptionalSocket: () => {},
    },
  };
  const studioMock = {
    host: { editor },
    setPage() {},
    backToViewer() {},
    inspect() {},
    playheadFrame: () => 0,
  };

  const inspector = new PatchInspector(studioMock);
  inspector.inspect('b1', 'p1');
  await new Promise((resolve) => setTimeout(resolve, 0));

  const revealBtn = buttonNamed(inspector.root, OPTIONAL_SOCKET_COPY.still_image.revealLabel);
  assert.ok(!revealBtn || revealBtn.hidden, 'Reveal still_image button must stay hidden for unrelated server errors');
  assert.match(inspector.root.textContent, /504 Gateway Timeout/);
});
