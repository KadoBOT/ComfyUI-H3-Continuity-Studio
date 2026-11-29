import test from 'node:test';
import assert from 'node:assert/strict';
import {buttonNamed, findAll, installDom} from './fake_dom.mjs';

installDom();
// Extend fake DOM enough for Studio, TimelineEditor, and TakesPanel.
const element = Object.getPrototypeOf(document.createElement('div'));
element.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 1200, bottom: 800, width: 1200, height: 800});
if (!('validity' in element)) Object.defineProperty(element, 'validity', {get: () => ({valid: true})});
if (!('isConnected' in element)) Object.defineProperty(element, 'isConnected', {get() { return !!this.parentNode; }});
element.querySelectorAll ??= function (selector) {
  const match = (node) => {
    if (selector === 'details') return node.tagName === 'DETAILS';
    if (selector === 'video:not(.h3cx-live)') return node.tagName === 'VIDEO' && !node.classList?.contains?.('h3cx-live');
    if (selector === '.h3cx-live') return node.classList?.contains?.('h3cx-live');
    if (selector.startsWith('.')) return node.classList?.contains?.(selector.slice(1));
    if (selector.startsWith('[')) {
      const m = /^\[([^=\]]+)(?:="([^"]*)")?\]$/.exec(selector);
      if (!m) return false;
      const val = node.getAttribute?.(m[1]);
      return m[2] === undefined ? val != null : val === m[2];
    }
    return node.tagName === selector.toUpperCase();
  };
  return findAll(this, (n) => n !== this && match(n));
};
element.querySelector ??= function (selector) { return this.querySelectorAll(selector)[0] ?? null; };
element.matches ??= function (selector) {
  return selector.split(',').some((part) => {
    const s = part.trim();
    if (s === '.h3cx-message') return this.classList?.contains?.('h3cx-message');
    if (s === '.h3cx-live') return this.classList?.contains?.('h3cx-live');
    if (s === 'video:not(.h3cx-live)') return this.tagName === 'VIDEO' && !this.classList?.contains?.('h3cx-live');
    if (s.startsWith('.')) return this.classList?.contains?.(s.slice(1));
    return this.tagName === s.toUpperCase();
  });
};
element.closest ??= function (selector) {
  for (let cur = this; cur; cur = cur.parentNode) {
    if (cur.matches?.(selector)) return cur;
  }
  return null;
};
element.setCustomValidity ??= () => {};
element.focus = function () { document.activeElement = this; };
element.blur = function () { if (document.activeElement === this) document.activeElement = null; };
element.pause ??= () => {};
element.load ??= () => {};
element.play ??= () => Promise.resolve();
element.scrollIntoView ??= () => {};
element.insertBefore ??= function (node, ref) {
  node.parentNode?.removeChild(node);
  const idx = ref ? this.childNodes.indexOf(ref) : -1;
  if (idx < 0) this.childNodes.push(node);
  else this.childNodes.splice(idx, 0, node);
  node.parentNode = this;
};
if (!('nextSibling' in element)) {
  Object.defineProperty(element, 'nextSibling', {
    get() {
      const siblings = this.parentNode?.childNodes ?? [];
      const i = siblings.indexOf(this);
      return i >= 0 ? siblings[i + 1] ?? null : null;
    },
  });
}
if (!('previousSibling' in element)) {
  Object.defineProperty(element, 'previousSibling', {
    get() {
      const siblings = this.parentNode?.childNodes ?? [];
      const i = siblings.indexOf(this);
      return i > 0 ? siblings[i - 1] ?? null : null;
    },
  });
}
element.showModal ??= function () { this.open = true; };
element.close ??= function () { this.open = false; };
const origCreate = document.createElement;
document.createElement = (tag) => {
  const node = origCreate(tag);
  Object.defineProperty(node, 'src', {
    get: () => node.getAttribute('src'),
    set: (v) => node.setAttribute('src', v),
  });
  Object.defineProperty(node, 'href', {
    get: () => node.getAttribute('href'),
    set: (v) => node.setAttribute('href', v),
  });
  if (tag === 'video') node.currentTime = 0;
  node.style.setProperty ??= function (k, v) { this[k] = v; };
  node.style.removeProperty ??= function (k) { delete this[k]; };
  return node;
};
document.body = document.createElement('body');
document.documentElement = document.createElement('html');
document.addEventListener ??= () => {};
document.removeEventListener ??= () => {};
globalThis.window ??= globalThis;
globalThis.innerWidth = 1440;
globalThis.innerHeight = 900;
globalThis.matchMedia ??= () => ({matches: false, addEventListener() {}, removeEventListener() {}});
globalThis.getComputedStyle ??= () => new Proxy({}, {get: () => ''});
globalThis.MutationObserver ??= class { observe() {} disconnect() {} };
globalThis.CustomEvent ??= class CustomEvent {
  constructor(type, init = {}) {
    this.type = type;
    this.bubbles = !!init.bubbles;
    this.detail = init.detail;
  }
  preventDefault() {}
  stopPropagation() {}
};

const {injectMagneticTheme} = await import('../../web/h3c_magnetic_theme.mjs');
const {Studio} = await import('../../web/h3c_studio.mjs');
const {TimelineEditor} = await import('../../web/h3c_timeline_editor.mjs');
const {idleWatch} = await import('../../web/h3c_render_watch.mjs');

function makeHost({boxes, deleteResult} = {}) {
  const doc = {
    version: 1,
    prompt: 'Cinematic 35mm.',
    story: {title: 'Rainy Porch', premise: 'A letter arrives.', rules: 'Keep lighting warm.', template: '', idea_images: [], continuity_notes: ''},
    boxes: boxes ?? [
      {id: 'b1', frames: 141, exact: false, prompt: 'Wide shot of porch.', beat: 'Woman answers door.', seed: 73101, cut: true, memory: 'off'},
      {id: 'b2', frames: 119, exact: false, prompt: 'Close on letter.', beat: 'She opens the envelope.', seed: 73102, cut: false, memory: 'selected', memories: []},
    ],
  };
  let text = JSON.stringify(doc);
  const takesRequests = [];
  const editorHost = {
    read: () => text,
    write: (v) => { text = v; },
    context: () => 39,
    connected: () => ({images: [{name: 'image1', title: 'Porch', preview: '/view/p.png'}], audios: [{name: 'audio1', title: 'Rain'}], videos: [], video_audios: []}),
    viewUrl: (file) => `/view?filename=${file.filename}`,
    changed() {},
    async queue() {},
    takes: async (action, body) => {
      takesRequests.push([action, body]);
      if (action === 'list') {
        const take = (n) => ({folder: `t${n}`, created: `2026-11-29T10:0${n}:00`, seed: 73100 + n, usable: true, video: {filename: `t${n}.mp4`, subfolder: 's', type: 'output'}});
        return {ok: true, box: {in_use: take(0), takes: [take(1), take(2)]}, bridge: null};
      }
      if (action === 'delete') {
        return deleteResult ?? {ok: true, count: 1, bytes: 2 * 1024 * 1024, protected_by_checkpoints: 2};
      }
      return {ok: true};
    },
  };
  const editor = new TimelineEditor(editorHost);
  editor.setStatus({
    ok: true,
    message: '2/2 done',
    full_video: {filename: 'full.mp4', subfolder: 's', type: 'output'},
    boxes: [
      {id: 'b1', status: 'done', video: {file: {filename: 'b1.mp4', subfolder: 's', type: 'output'}}},
      {id: 'b2', status: 'done', video: {file: {filename: 'b2.mp4', subfolder: 's', type: 'output'}}},
    ],
  });
  const savedBar = document.createElement('div');
  savedBar.textContent = 'Saved';
  const host = {
    editor,
    savedBar,
    takesRequests,
    node: {id: 7},
    title: () => 'Rainy Porch',
    sequenceName: () => 'rainy_porch',
    watch: () => idleWatch(),
    runningBox: () => null,
    titleOf: () => '',
    viewUrl: (file) => `/view?filename=${file.filename}`,
    history: {canUndo: true, canRedo: false, index: 0, entries: [{label: 'Initial', time: Date.now()}], endGroup() {}},
    saved: {flush: async () => {}},
    projectStore: {
      projectId: 'proj-1',
      loadProject: async () => ({project: {id: 'proj-1', revision: 1}, checkpoints: [{id: 'cp1', name: 'Draft 1', boxes: 2}]}),
      saveCheckpoint: async () => ({ok: true}),
      restoreCheckpoint: async () => ({ok: true}),
      deleteCheckpoint: async () => ({ok: true}),
      duplicate: async () => ({ok: true}),
      exportJson: async () => ({ok: true}),
      importJson: async () => ({ok: true}),
      migrateLegacy: async () => ({imported: []}),
    },
    storyClient: {
      loadSettings: async () => ({ok: true, active_backend: 'comfy_node', settings: {preferred_backend: 'auto', base_url: '', model: ''}}),
      saveSettings: async () => ({ok: true}),
      getTemplates: async () => ({templates: [], folder: ''}),
    },
    async runStoryOutline() {},
    async runStoryExpand() {},
    async runStoryRipple() {},
    async cancelStoryJob() {},
    async runCheck() {},
    undo() {},
    redo() {},
    stop() {},
  };
  return host;
}

test('Magnetic Cut shell starts with 56px collapsed rail, always-visible stage, flat 4-tab inspector, and single header Download', async () => {
  injectMagneticTheme();
  const themeStyle = document.getElementById('h3m-style');
  assert.ok(themeStyle, 'injectMagneticTheme installs #h3m-style');
  for (const token of ['#0E0E10', '#151518', '#1E1E22', '#28282E', '#EAEAEF', '#9595A3', '#8C8C9E', '#2AA9A1', '#3B8F6A', '#D49A3A', '#D95B57']) {
    assert.ok(themeStyle.textContent.includes(token), `theme defines ${token}`);
  }

  const host = makeHost();
  const studio = new Studio();
  studio.open(host);

  // 1. Left Rail has 6 icons [Media, Story, Cast, Audio, Text, Stills] and drawer starts collapsed (hidden).
  const railButtons = findAll(studio.rail, (n) => n.tagName === 'BUTTON');
  assert.deepEqual(railButtons.map((b) => b.dataset.rail), ['media', 'story', 'cast', 'audio', 'text', 'stills']);
  assert.deepEqual(railButtons.map((b) => b.textContent.trim()), ['Media', 'Story', 'Cast', 'Audio', 'Text', 'Stills']);
  assert.equal(studio.drawer.hidden, true, 'drawer starts collapsed');
  assert.equal(studio.player.hidden, false, 'stage starts visible');

  // 2. Opening Story or Media drawer keeps Stage visible; clicking same icon collapses back; expand toggle widens drawer.
  railButtons.find((b) => b.dataset.rail === 'story').click();
  assert.equal(studio.drawer.hidden, false, 'Story drawer opens');
  assert.equal(studio.activeDrawer, 'story');
  assert.equal(studio.player.hidden, false, 'Stage stays visible while Story drawer is open');

  const expandBtn = findAll(studio.drawer, (n) => n.tagName === 'BUTTON' && n.classList?.contains?.('h3m-drawer-expand'))[0];
  assert.ok(expandBtn, 'drawer has expand toggle');
  expandBtn.click();
  assert.equal(studio.drawer.classList.contains('is-expanded'), true, 'expand toggle widens drawer');
  expandBtn.click();
  assert.equal(studio.drawer.classList.contains('is-expanded'), false, 'second click restores 300px width');

  railButtons.find((b) => b.dataset.rail === 'media').click();
  assert.equal(studio.activeDrawer, 'media');
  assert.equal(studio.player.hidden, false, 'Stage stays visible while Media drawer is open');

  railButtons.find((b) => b.dataset.rail === 'media').click();
  assert.equal(studio.drawer.hidden, true, 'clicking active rail icon collapses back to 56px rail');
  assert.equal(studio.activeDrawer, null);

  // 3. Clip Inspector has exactly 4 tabs: ['Write', 'Guides', 'Takes', 'Continuity'];
  //    Write shows Beat + AI menu + Prompt + H3 Mode line + Render clip 1.
  const inspectorTabs = findAll(host.editor.panelTabsEl, (n) => n.getAttribute?.('role') === 'tab');
  assert.deepEqual(inspectorTabs.map((t) => t.textContent.trim()), ['Write', 'Guides', 'Takes', 'Continuity']);
  const writePane = host.editor.tabPanels.write;
  assert.equal(writePane.hidden, false);
  const beatField = findAll(writePane, (n) => n.getAttribute?.('aria-label') === 'Clip beat')[0];
  assert.ok(beatField, 'Write tab has Beat input');
  assert.equal(beatField.value, 'Woman answers door.');
  const aiMenu = findAll(writePane, (n) => n.classList?.contains?.('h3ct-ai-menu'))[0];
  assert.ok(aiMenu, 'Write tab has AI menu');
  assert.ok(writePane.contains(host.editor.promptEl), 'Write tab contains Prompt textarea');
  assert.ok(writePane.contains(host.editor.modeEl), 'Write tab contains H3 Mode line');
  assert.match(host.editor.modeEl.textContent, /Runs as /);
  assert.ok(writePane.contains(host.editor.boxRenderButton), 'Write tab contains Render clip N button');
  assert.equal(host.editor.boxRenderButton.textContent.trim(), 'Render clip 1');

  // 4. Header shows single Download button, [Saved · Checkpoints] popover trigger, Undo/Redo/History, and Project Settings gear.
  const headerDownloads = findAll(studio.bar, (n) => (n.tagName === 'BUTTON' || n.tagName === 'A') && /Download/i.test(n.getAttribute?.('aria-label') || n.textContent || ''));
  assert.equal(headerDownloads.length, 1, 'exactly one Download control in header');
  const stageDownloads = findAll(studio.player, (n) => (n.tagName === 'BUTTON' || n.tagName === 'A') && /Download/i.test(n.textContent || '') && !n.hidden);
  assert.equal(stageDownloads.length, 0, 'no duplicate Download link on Stage');
  const headerRenders = findAll(studio.bar, (n) => (n.tagName === 'BUTTON' || n.tagName === 'A') && /Render/i.test(n.textContent || ''));
  assert.equal(headerRenders.length, 0, 'no duplicate Render button in header');
  assert.ok(studio.bar.contains(studio.savedPopoverBtn), 'header has [Saved · Checkpoints] popover trigger');
  assert.ok(studio.bar.contains(studio.undoButton));
  assert.ok(studio.bar.contains(studio.redoButton));
  assert.ok(studio.bar.contains(studio.historyButton));
  assert.ok(studio.bar.contains(studio.projectButton));

  // 5. Continuity tab offers "Pick frame from Stage" button and zero <video class="h3ct-moment-player"> elements.
  host.editor.select(1); // b2 has memory: 'selected'
  host.editor.setTab('continuity');
  const continuityPane = host.editor.tabPanels.continuity;
  assert.equal(continuityPane.hidden, false);
  const pickStageBtn = buttonNamed(continuityPane, 'Pick frame from Stage');
  assert.ok(pickStageBtn, 'Continuity tab offers "Pick frame from Stage" button');
  const momentVideos = findAll(studio.root, (n) => n.tagName === 'VIDEO' && n.classList?.contains?.('h3ct-moment-player'));
  assert.equal(momentVideos.length, 0, 'zero embedded <video class="h3ct-moment-player"> elements');

  // 6. Takes tab renders checkpoint-protected count when delete returns protected_by_checkpoints > 0.
  host.editor.setTab('takes');
  await new Promise((resolve) => setTimeout(resolve, 10));
  host.editor.takes.boxSection.otherButton.click();
  await new Promise((resolve) => setTimeout(resolve, 10));
  assert.match(host.editor.takes.boxSection.askEl.textContent, /2.*protected by checkpoints/i);
  host.editor.takes.boxSection.yesButton.click();
  await new Promise((resolve) => setTimeout(resolve, 10));
  assert.match(host.editor.takes.boxSection.noteEl.textContent, /2.*protected by checkpoints/i);

  // 7. Conflict banner exposes "Keep saved draft" and "Load from workflow" without disabling inspector inputs.
  let kept = 0, loaded = 0;
  studio.showConflictBanner({onKeepSaved: () => { kept++; }, onLoadWorkflow: () => { loaded++; }});
  assert.equal(studio.conflictBanner.hidden, false);
  const keepBtn = buttonNamed(studio.conflictBanner, 'Keep saved draft');
  const loadBtn = buttonNamed(studio.conflictBanner, 'Load from workflow');
  assert.equal(host.editor.promptEl.disabled, false, 'conflict banner does not disable inspector inputs');
  keepBtn.click();
  assert.equal(kept, 1);
  assert.equal(studio.conflictBanner.hidden, true);
  studio.showConflictBanner({onKeepSaved: () => { kept++; }, onLoadWorkflow: () => { loaded++; }});
  loadBtn.click();
  assert.equal(loaded, 1);
  assert.equal(studio.conflictBanner.hidden, true);

  studio.close();
  host.editor.destroy();
});

test('Fix Round 1: promptEl <-> PromptForm sync, Visual style preset, MediaDrawer Pictures, StoryDrawer ComfyUI persistence, ComboField leak/filter, Join Bridge UI, Stage frame pick, and header compaction', async () => {
  // Track document pointerdown listener balance for Fix 5
  const pointerdownListeners = new Set();
  const prevAdd = document.addEventListener;
  const prevRemove = document.removeEventListener;
  document.addEventListener = (type, fn, opts) => {
    if (type === 'pointerdown') pointerdownListeners.add(fn);
    prevAdd?.(type, fn, opts);
  };
  document.removeEventListener = (type, fn, opts) => {
    if (type === 'pointerdown') pointerdownListeners.delete(fn);
    prevRemove?.(type, fn, opts);
  };

  try {
    const savedSettingsCalls = [];
    const host = makeHost({
      boxes: [
        {id: 'b1', frames: 141, exact: false, prompt: 'integrated_multimodal_description:\n[Shot 1] Wide porch.', beat: 'Answers door.', seed: 73101, cut: true, memory: 'off'},
        {id: 'b2', frames: 119, exact: false, prompt: 'Close on letter.', beat: 'Opens letter.', seed: 73102, cut: true, memory: 'selected', memories: []},
      ],
    });
    host.storyClient.saveSettings = async (payload) => { savedSettingsCalls.push(payload); return {ok: true}; };

    const studio = new Studio();
    studio.open(host);

    // Fix 1: Editing raw Clip prompt syncs PromptFormPanel so Tier 1 edits / Add shot never fail with stale source.
    host.editor.promptEl.value = 'integrated_multimodal_description:\n[Shot 1] Wide porch in rain.';
    host.editor.promptEl.fire('input');
    host.editor.promptEl.fire('blur');
    const tier1 = findAll(host.editor.promptForm.root, (n) => n.tagName === 'DETAILS' && n.classList?.contains?.('h3pf-structured'))[0];
    tier1.open = true;
    tier1.fire('toggle');
    assert.equal(host.editor.promptForm.source, host.editor.box().prompt, 'PromptFormPanel.source stays synced after raw prompt edit');
    const styleInput = findAll(host.editor.promptForm.root, (n) => n.getAttribute?.('aria-label') === 'Shot 1 Style')[0];
    assert.ok(styleInput);
    styleInput.value = 'Live-action 35mm film';
    styleInput.fire('input');
    assert.equal(host.editor.promptForm.message, '', 'editing structured cue after raw edit succeeds without stale error');
    assert.match(host.editor.box().prompt, /Style: Live-action 35mm film/);

    // Fix 5: Empty ComboField inside PromptFormPanel keeps dropdown open & filtered on first keystroke and leaks 0 pointerdown listeners.
    const camMoveBefore = findAll(host.editor.promptForm.root, (n) => n.getAttribute?.('aria-label') === 'Shot 1 Camera movement')[0];
    assert.ok(camMoveBefore);
    document.activeElement = camMoveBefore;
    camMoveBefore.value = 'sl';
    camMoveBefore.fire('input');
    const camMoveAfter = findAll(host.editor.promptForm.root, (n) => n.getAttribute?.('aria-label') === 'Shot 1 Camera movement')[0];
    assert.equal(camMoveAfter.getAttribute('aria-expanded'), 'true', 'recreated ComboField keeps filtered dropdown open on first keystroke');
    assert.equal(pointerdownListeners.size, 1, 'old destroyed ComboField leaks zero document pointerdown listeners');
    document.activeElement = null;

    // Fix 2: Visual style ComboField does not corrupt shared prompt per keystroke, replaces instead of stacking, and resets across projects.
    studio.openProjectSettings();
    const vsInput = studio.visualStyleCombo.input;
    for (const partial of ['A', 'An', 'Ani', 'Anim', 'Anime']) {
      vsInput.value = partial;
      vsInput.fire('input');
    }
    assert.equal(host.editor.state.prompt, 'Cinematic 35mm.', 'typing in Visual style does not stack per keystroke');
    vsInput.fire('change');
    vsInput.fire('blur');
    assert.equal(host.editor.state.prompt, 'Anime. Cinematic 35mm.', 'committing Visual style prepends once');
    // Picking a dropdown preset replaces previous style instead of stacking
    studio.visualStyleCombo.open();
    const opt3d = findAll(studio.visualStyleCombo.list, (n) => n.tagName === 'LI' && /3D CG animation/.test(n.textContent))[0];
    assert.ok(opt3d);
    opt3d.click();
    assert.equal(host.editor.state.prompt, '3D CG animation. Cinematic 35mm.', 'picking second preset replaces first without stacking');
    studio.projectDialog.close();

    // Switching to another host without bible.style resets Visual style ComboField cleanly
    const freshHost = makeHost();
    studio.open(freshHost);
    studio.openProjectSettings();
    assert.equal(studio.visualStyleCombo.value, '', 'Visual style ComboField resets for project without bible.style');
    studio.projectDialog.close();
    freshHost.editor.destroy();
    studio.open(host);

    // Fix 3: Studio Pictures (@image17+) details stays open in MediaDrawer after borrow() and render().
    studio.openDrawer('media');
    assert.equal(host.editor.regions().pictures.open, true, 'Studio Pictures <details> is open in MediaDrawer');
    assert.equal(host.editor.regions().references.open, true);
    assert.equal(host.editor.regions().refmods.open, true);

    // Fix 4: StoryDrawer AI backend toggle persists switching back to ComfyUI node, and saveAiBtn stays visible.
    studio.openDrawer('story');
    studio.storyDrawer.apiBtn.click();
    assert.equal(savedSettingsCalls.at(-1)?.preferred_backend, 'http');
    studio.storyDrawer.comfyBtn.click();
    assert.equal(savedSettingsCalls.at(-1)?.preferred_backend, 'comfy_node', 'switching back to ComfyUI node persists preferred_backend');
    assert.equal(studio.storyDrawer.saveAiBtn.hidden, false, 'Save AI settings button stays visible when ComfyUI node is selected');

    // Fix 6: Join & Bridge contextual panel mounts real Bridge controls for a cut join, and restores to Continuity.
    host.editor.inspectJoin(1);
    assert.equal(studio.inspectorTarget.kind, 'join');
    assert.equal(host.editor.joinPanelEl.contains(host.editor.bridgeDetails.root), true, 'Join & Bridge panel contains live Bridge controls');
    assert.equal(host.editor.joinPanelEl.contains(host.editor.bridges.root), true);
    studio.setInspectorContext('clip', {box: 'b2'});
    assert.equal(host.editor.tabPanels.continuity.contains(host.editor.bridgeDetails.root), true, 'Bridge controls return cleanly to Continuity tab');

    // Fix 7: startStageFramePick switches Stage to show the chosen earlier clip (b1) and confirms its frame.
    host.editor.select(1);
    host.editor.setTab('continuity');
    const pickBtn = buttonNamed(host.editor.tabPanels.continuity, 'Pick frame from Stage');
    pickBtn.click();
    assert.equal(studio.framePickBar.hidden, false);
    assert.equal(studio.view, 'full', 'Stage switches to full video seeked to earlier clip when full video is available');
    assert.match(studio.framePickLabel.textContent, /Clip 1/);
    const stageVideo = studio.screen.querySelector('video:not(.h3cx-live)');
    assert.ok(stageVideo, 'Stage displays video during frame pick');
    stageVideo.currentTime = 2.0; // 48 frames into Clip 1
    studio.framePickConfirm.click();
    assert.equal(studio.framePickBar.hidden, true);
    assert.equal(host.editor.memoryDraft.frame, 48);

    // Fix 7b: When no full video exists, startStageFramePick resolves real entry.video.file (or stack.file)
    // and refreshPlayer() keeps Stage pinned to the chosen earlier clip during background refreshes.
    host.editor.setStatus({
      ok: true,
      message: '2/2 done',
      boxes: [
        {id: 'b1', status: 'done', video: {file: {filename: 'b1.mp4', subfolder: 's', type: 'output'}}},
        {id: 'b2', status: 'done', video: {file: {filename: 'b2.mp4', subfolder: 's', type: 'output'}}},
      ],
    });
    studio.refresh();
    pickBtn.click();
    assert.equal(studio.view, 'take');
    let takeVideo = studio.screen.querySelector('video:not(.h3cx-live)');
    assert.ok(takeVideo);
    assert.match(takeVideo.getAttribute('src'), /b1\.mp4/, 'Stage plays chosen earlier clip take from video.file');
    assert.equal(takeVideo.dataset.box, 'b1');
    // Background refresh while frame-pick is active must NOT clobber Stage back to selected clip b2
    studio.refresh();
    takeVideo = studio.screen.querySelector('video:not(.h3cx-live)');
    assert.ok(takeVideo);
    assert.match(takeVideo.getAttribute('src'), /b1\.mp4/, 'refreshPlayer keeps Stage pinned to frame-pick source b1');
    assert.equal(takeVideo.dataset.box, 'b1');
    takeVideo.currentTime = 1.0; // 24 frames into Clip 1
    studio.framePickConfirm.click();
    assert.equal(host.editor.memoryDraft.frame, 24);
    const restoredVideo = studio.screen.querySelector('video:not(.h3cx-live)');
    assert.match(restoredVideo.getAttribute('src'), /b2\.mp4/, 'after confirming pick, Stage returns to selected clip b2');

    // Fix 8: Magnetic theme includes <= 1150px header compaction & summary truncation.
    const themeCss = document.getElementById('h3m-style').textContent;
    assert.match(themeCss, /@media\s*\(max-width:\s*1150px\)/);
    assert.match(themeCss, /\.h3cx-bar\s+\.h3ct-summary[^}]*text-overflow:\s*ellipsis/);

    studio.close();
    host.editor.destroy();
    assert.equal(pointerdownListeners.size, 0, 'all ComboField pointerdown listeners cleaned up on destroy');
  } finally {
    document.addEventListener = prevAdd;
    document.removeEventListener = prevRemove;
  }
});

test('StoryDrawer AI settings contract: pictures & thinking string semantics, SVG icons, and debounced formatCombo', async () => {
  const host = makeHost();
  const savedSettingsCalls = [];
  host.storyClient.saveSettings = async (payload) => {
    savedSettingsCalls.push(payload);
    return {ok: true, settings: payload};
  };
  const studio = new Studio();
  studio.open(host);
  studio.openDrawer('story');

  const drawer = studio.storyDrawer;
  // {pictures: false, thinking: 'off'} must render both checkboxes unchecked
  drawer.applySettings({
    ok: true,
    active_backend: 'http',
    settings: {preferred_backend: 'http', base_url: 'http://localhost:1234/v1', model: 'qwen', pictures: false, thinking: 'off'},
  });
  assert.equal(drawer.picturesInput.checked, false, 'pictures: false renders unchecked');
  assert.equal(drawer.thinkingInput.checked, false, 'thinking: "off" renders unchecked');

  // Saving without toggling preserves pictures: false and thinking: 'off' (and never sends send_pictures)
  await drawer._saveAiSettings();
  assert.equal(savedSettingsCalls.at(-1).pictures, false);
  assert.equal(savedSettingsCalls.at(-1).thinking, 'off');
  assert.equal('send_pictures' in savedSettingsCalls.at(-1), false, 'does not emit stale send_pictures key');

  // Toggling both checked and saving sends pictures: true and thinking: 'on'
  drawer.picturesInput.checked = true;
  drawer.thinkingInput.checked = true;
  await drawer._saveAiSettings();
  assert.equal(savedSettingsCalls.at(-1).pictures, true);
  assert.equal(savedSettingsCalls.at(-1).thinking, 'on');

  // String thinking levels ('low'/'high') render checked; 'none'/'false'/'' render unchecked
  for (const activeVal of ['on', 'low', 'medium', 'high', true]) {
    drawer.applySettings({ok: true, settings: {pictures: true, thinking: activeVal}});
    assert.equal(drawer.thinkingInput.checked, true, `thinking=${JSON.stringify(activeVal)} renders checked`);
  }
  for (const offVal of ['off', 'OFF', 'none', 'false', '', false, null]) {
    drawer.applySettings({ok: true, settings: {pictures: true, thinking: offVal}});
    assert.equal(drawer.thinkingInput.checked, false, `thinking=${JSON.stringify(offVal)} renders unchecked`);
  }

  // Outline row controls use 1.5px stroke SVG icons instead of raw Unicode glyphs
  const outlineSvgs = findAll(drawer.outlineList, (n) => n.tagName === 'SVG');
  assert.ok(outlineSvgs.length >= 4, 'outline row action buttons render SVG icons');
  assert.ok(outlineSvgs.every((svg) => svg.getAttribute('stroke-width') === '1.5'));

  // Typing in formatCombo uses typed() debounce rather than committing immediately on every keystroke
  let commitCount = 0;
  let typedCount = 0;
  const origCommit = host.editor.commit.bind(host.editor);
  const origTyped = host.editor.typed.bind(host.editor);
  host.editor.commit = (...args) => { commitCount += 1; return origCommit(...args); };
  host.editor.typed = (...args) => { typedCount += 1; return origTyped(...args); };
  drawer.formatCombo.input.value = 'Noir';
  drawer.formatCombo.input.fire('input');
  assert.equal(typedCount, 1, 'typing in formatCombo calls editor.typed()');
  assert.equal(commitCount, 0, 'typing in formatCombo does not immediately commit on keystroke');
  drawer.formatCombo.input.fire('change');
  assert.equal(commitCount, 1, 'change event on formatCombo commits');
  assert.equal(host.editor.state.story.template, 'Noir');

  studio.close();
  host.editor.destroy();
});

test('Header Story/Project switcher lists, switches, creates, deletes, imports legacy, guards Managed API, and stays mutually exclusive with Checkpoints', async () => {
  const flushTick = () => new Promise((resolve) => setTimeout(resolve, 10));
  let projects = [
    {id: 'proj-1', title: 'Rainy Porch', sequence: 'rainy_porch', boxes: 2, updated: Math.floor(Date.now() / 1000) - 120},
    {id: 'proj-2', title: '', sequence: 'neon_alley', boxes: 5, updated: Math.floor(Date.now() / 1000) - 3600},
  ];
  const switchedTo = [];
  const createdTitles = [];
  const deletedIds = [];
  let listCalls = 0;

  const host = makeHost();
  host.projectStore.listProjects = async () => {
    listCalls += 1;
    return {projects: projects.map((p) => ({...p}))};
  };
  host.projectStore.deleteProject = async (id) => {
    deletedIds.push(id);
    projects = projects.filter((p) => p.id !== id);
    return {ok: true, id};
  };
  host.projectStore.migrateLegacy = async () => {
    projects = [
      ...projects,
      {id: 'proj-legacy', title: 'Old Harbor', sequence: 'old_harbor', boxes: 3, updated: Math.floor(Date.now() / 1000) - 10},
    ];
    return {imported: [{id: 'proj-legacy', title: 'Old Harbor'}]};
  };
  host.projectStore.duplicate = async () => ({
    project: {id: 'proj-dup', title: 'Rainy Porch (copy)', sequence: 'rainy_porch_copy', revision: 1, timeline: {version: 1, prompt: '', boxes: []}},
  });
  host.switchProject = async (id) => {
    switchedTo.push(id);
    host.projectStore.projectId = id;
    const found = projects.find((p) => p.id === id);
    if (found) {
      host.title = () => found.title || found.sequence;
      host.sequenceName = () => found.sequence;
    }
    studio.onProjectSwitched();
    return found ?? {id};
  };
  host.createNewProject = async (title) => {
    createdTitles.push(title);
    const created = {id: 'proj-new', title: title || 'Untitled story', sequence: 'midnight_train_1234', boxes: 0, updated: Math.floor(Date.now() / 1000)};
    projects = [created, ...projects];
    host.projectStore.projectId = created.id;
    host.title = () => title || created.sequence;
    host.sequenceName = () => created.sequence;
    studio.onProjectSwitched();
    return created;
  };

  const studio = new Studio();
  studio.open(host);

  // 1. Trigger button uses crisp 1.5px stroke chevron SVG via decorateIcon and proper ARIA menu attributes.
  assert.equal(studio.nameEl.tagName, 'BUTTON');
  assert.equal(studio.nameEl.getAttribute('aria-haspopup'), 'menu');
  assert.equal(studio.nameEl.getAttribute('aria-expanded'), 'false');
  assert.equal(studio.projectPopover.hidden, true);
  const triggerSvg = findAll(studio.nameEl, (n) => n.tagName === 'SVG')[0];
  assert.ok(triggerSvg, 'header switcher trigger has SVG chevron');
  assert.equal(triggerSvg.getAttribute('stroke-width'), '1.5');
  assert.equal(studio.nameLabelEl.textContent, 'Rainy Porch');

  // 2. Opening switcher calls listProjects() and renders active badge, fallback sequence title, metadata without middle dots, and delete only on inactive rows.
  studio.nameEl.click();
  await flushTick();
  assert.equal(studio.projectPopover.hidden, false);
  assert.equal(studio.nameEl.getAttribute('aria-expanded'), 'true');
  assert.equal(listCalls, 1);

  const rows = findAll(studio.projectListEl, (n) => n.classList?.contains?.('h3m-project-row'));
  assert.equal(rows.length, 2);
  assert.equal(rows[0].classList.contains('is-active'), true);
  assert.ok(findAll(rows[0], (n) => n.classList?.contains?.('h3m-project-active-badge'))[0], 'active row shows Active badge');
  assert.equal(findAll(rows[0], (n) => n.classList?.contains?.('h3m-project-delete')).length, 0, 'active row has no Delete button');

  assert.equal(rows[1].classList.contains('is-active'), false);
  const secondTitle = findAll(rows[1], (n) => n.classList?.contains?.('h3m-project-item-title'))[0];
  assert.equal(secondTitle.textContent, 'neon_alley', 'empty title falls back to sequence name');
  const secondMeta = findAll(rows[1], (n) => n.classList?.contains?.('h3m-project-item-meta'))[0];
  assert.equal(secondMeta.textContent.includes('·'), false, 'secondary metadata avoids middle-dot soup');
  assert.match(secondMeta.textContent, /5 clips/);
  assert.equal(findAll(rows[1], (n) => n.classList?.contains?.('h3m-project-delete')).length, 1, 'inactive row shows Delete icon button');

  // 3. Mutual exclusion with Saved · Checkpoints popover.
  studio.savedPopoverBtn.click();
  assert.equal(studio.savedPopover.hidden, false, 'Saved popover opens');
  assert.equal(studio.projectPopover.hidden, true, 'opening Saved closes Story switcher');
  assert.equal(studio.nameEl.getAttribute('aria-expanded'), 'false');

  studio.nameEl.click();
  await flushTick();
  assert.equal(studio.projectPopover.hidden, false, 'opening Story switcher re-opens it');
  assert.equal(studio.savedPopover.hidden, true, 'opening Story switcher closes Saved popover');
  assert.equal(studio.savedPopoverBtn.getAttribute('aria-expanded'), 'false');

  // 4. Import legacy migrates and refreshes list immediately.
  studio.importLegacyBtn.click();
  await flushTick();
  assert.match(studio.projectSwitcherNote.textContent, /Imported 1 legacy story/i);
  const afterMigrateRows = findAll(studio.projectListEl, (n) => n.classList?.contains?.('h3m-project-row'));
  assert.equal(afterMigrateRows.length, 3, 'migrated legacy story immediately appears in list');

  // 5. Deleting an inactive story requires inline confirmation, calls deleteProject, and refreshes list.
  const legacyRow = afterMigrateRows.find((r) => r.dataset.projectId === 'proj-legacy');
  const delTrigger = findAll(legacyRow, (n) => n.classList?.contains?.('h3m-project-delete'))[0];
  delTrigger.click();
  const delConfirm = findAll(legacyRow, (n) => n.classList?.contains?.('h3m-project-delete-confirm'))[0];
  assert.ok(delConfirm, 'delete icon reveals inline confirmation button');
  delConfirm.click();
  await flushTick();
  assert.deepEqual(deletedIds, ['proj-legacy']);
  assert.match(studio.projectSwitcherNote.textContent, /Deleted “Old Harbor”/);
  assert.equal(findAll(studio.projectListEl, (n) => n.classList?.contains?.('h3m-project-row')).length, 2);

  // 6. Clicking an inactive project switches to it and closes the popover.
  const secondRowBtn = findAll(studio.projectListEl, (n) => n.classList?.contains?.('h3m-project-row'))[1]
    .querySelector('.h3m-project-item');
  secondRowBtn.click();
  await flushTick();
  assert.deepEqual(switchedTo, ['proj-2']);
  assert.equal(studio.projectPopover.hidden, true, 'switching story closes popover');
  assert.equal(studio.nameLabelEl.textContent, 'neon_alley', 'header title updates to switched story');

  // 7. Creating a + New story via inline form calls createNewProject(title) and closes popover.
  studio.nameEl.click();
  await flushTick();
  studio.newStoryBtn.click();
  assert.equal(studio.newStoryForm.hidden, false, 'New story inline form opens');
  studio.newStoryInput.value = 'Midnight Train';
  studio.newStoryCreateBtn.click();
  await flushTick();
  assert.deepEqual(createdTitles, ['Midnight Train']);
  assert.equal(studio.projectPopover.hidden, true, 'creating story closes popover');
  assert.equal(studio.nameLabelEl.textContent, 'Midnight Train', 'header title updates to new story');

  // 8. Escape closes open project switcher popover without closing Studio.
  studio.nameEl.click();
  await flushTick();
  assert.equal(studio.projectPopover.hidden, false);
  studio.key({key: 'Escape', target: studio.root, preventDefault() {}, stopPropagation() {}});
  assert.equal(studio.projectPopover.hidden, true, 'Escape closes project switcher');
  assert.equal(studio.root.hidden, false, 'Escape does not close Studio when closing popover');

  // 9. Project settings -> Duplicate project switches cleanly via host.switchProject.
  studio.openProjectSettings();
  const dupBtn = buttonNamed(studio.projectFiles, 'Duplicate project');
  dupBtn.click();
  await flushTick();
  assert.equal(switchedTo.at(-1), 'proj-dup', 'Duplicate project switches to newly duplicated project');
  studio.projectDialog.close();

  // 10. Guard when Managed API project is attached: hides native actions/list and shows note without calling listProjects().
  const callsBeforeAttached = listCalls;
  host.editor.host.projectAttached = true;
  studio.nameEl.click();
  await flushTick();
  assert.equal(listCalls, callsBeforeAttached, 'does not call listProjects() when Managed API is attached');
  assert.equal(studio.projectPopoverHead.hidden, true, 'native New/Import actions hidden when Managed API is attached');
  assert.match(studio.projectSwitcherNote.textContent, /Managed API project attached/i);

  studio.close();
  host.editor.destroy();
});
