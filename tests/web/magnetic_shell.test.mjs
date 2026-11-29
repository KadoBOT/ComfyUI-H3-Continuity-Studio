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
const {TimelineHistory} = await import('../../web/h3c_history.mjs');
const {ProjectStoreClient} = await import('../../web/h3c_project_store.mjs');
const {switchTimelineProject, createTimelineProject, makeSequenceSlug, shouldSyncProjectEvent, syncExternalProjectUpdate} = await import('../../web/h3c_project_switch.mjs');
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
  assert.equal(host.editor.state.story.format, 'Noir');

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

test('Project switcher Fix Round 1: conflict abort, clean-node no phantom save, flushTyping + lastGoodStatus/takes reset, rollback, removed guard, and async switch token race', async () => {
  const flushTick = () => new Promise((resolve) => setTimeout(resolve, 10));
  const jsonResponse = (body, status = 200) => ({
    ok: status >= 200 && status < 300,
    status,
    text: async () => JSON.stringify(body),
  });

  const storeDb = new Map([
    ['proj-a', {
      id: 'proj-a', title: 'Alpha Story', sequence: 'alpha_seq', revision: 2,
      timeline: {version: 1, prompt: 'Alpha prompt', story: {title: 'Alpha Story'}, boxes: [{id: 'b1', frames: 71, prompt: 'Alpha clip 1', seed: 1, cut: true}]},
    }],
    ['proj-b', {
      id: 'proj-b', title: 'Beta Story', sequence: 'beta_seq', revision: 5,
      timeline: {version: 1, prompt: 'Beta prompt', story: {title: 'Beta Story'}, boxes: [{id: 'b1', frames: 95, prompt: 'Beta clip 1', seed: 2, cut: true}]},
    }],
  ]);

  let saveCalls = [];
  let forceNextSaveConflict = false;
  let failNextSave = false;
  let statusText = 'Saved';
  const fetchImpl = async (url, init = {}) => {
    const method = init.method || 'GET';
    const mSave = /\/h3c\/projects\/([^/]+)\/save$/.exec(url);
    if (method === 'POST' && mSave) {
      const pid = decodeURIComponent(mSave[1]);
      const body = JSON.parse(init.body || '{}');
      saveCalls.push({pid, body});
      if (failNextSave) {
        failNextSave = false;
        return jsonResponse({error: 'Disk full'}, 500);
      }
      if (forceNextSaveConflict) {
        forceNextSaveConflict = false;
        return jsonResponse({conflict: true, revision: 99, project: storeDb.get(pid)}, 409);
      }
      const nextRev = (storeDb.get(pid)?.revision ?? 0) + 1;
      const saved = {id: pid, title: body.title, sequence: body.sequence, revision: nextRev, timeline: body.timeline, updated: Date.now() / 1000};
      storeDb.set(pid, saved);
      return jsonResponse({id: pid, revision: nextRev, updated: saved.updated});
    }
    const mLoad = /\/h3c\/projects\/([^/]+)$/.exec(url);
    if (method === 'GET' && mLoad) {
      const pid = decodeURIComponent(mLoad[1]);
      const proj = storeDb.get(pid);
      if (!proj) return jsonResponse({error: 'Not found'}, 404);
      return jsonResponse({project: structuredClone(proj), checkpoints: []});
    }
    return jsonResponse({projects: [...storeDb.values()]});
  };

  function makeRealSwitchHost(initialId = 'proj-a') {
    const initial = structuredClone(storeDb.get(initialId));
    const widgets = [
      {name: 'project_id', value: initial.id},
      {name: 'name', value: initial.sequence},
      {name: 'timeline', value: JSON.stringify(initial.timeline)},
    ];
    const findW = (node, name) => node.widgets.find((w) => w.name === name);
    const node = {id: 42, widgets, properties: {h3c_project_id: initial.id, h3c_project_revision: initial.revision}, setDirtyCanvas() {}};
    const projectStore = new ProjectStoreClient({fetchImpl, onStatus: (s) => { statusText = s; }});
    projectStore.bind(initial.id, initial.revision);
    projectStore.lastLoaded = structuredClone(initial);

    let dirty = false;
    let conflict = false;
    let conflictBannerSynced = 0;
    let scheduleCount = 0;

    const host = {
      node,
      projectIdWidget: widgets[0],
      projectStore,
      removed: false,
      _projectStatus: (s) => { statusText = s; },
      writeTimeline(text) { widgets[2].value = text; return true; },
      historyState() { return {timeline: JSON.parse(widgets[2].value), settings: {}}; },
      schedule() { scheduleCount += 1; },
      get scheduleCount() { return scheduleCount; },
      saved: {
        get hasConflict() { return conflict; },
        setConflict(val) { conflict = val; },
        markDirty() { dirty = true; },
        statusText: () => statusText,
        syncConflictBanner() { conflictBannerSynced += 1; },
        clearConflict() { conflict = false; dirty = false; statusText = 'Saved'; },
        flush: async ({ifDirty = false, throwOnConflict = true} = {}) => {
          if (conflict) {
            conflictBannerSynced += 1;
            if (throwOnConflict) throw new Error('Resolve the saved draft conflict before switching stories.');
            return;
          }
          if (ifDirty && !dirty && !projectStore._pendingPayload && !projectStore._inFlightSave && !projectStore._queuedPayload) {
            return;
          }
          const res = await projectStore.saveNow({
            title: JSON.parse(widgets[2].value)?.story?.title || widgets[1].value,
            sequence: widgets[1].value,
            timeline: JSON.parse(widgets[2].value),
          });
          if (res?.conflict) {
            conflict = true;
            conflictBannerSynced += 1;
            if (throwOnConflict) throw new Error('Resolve the saved draft conflict before switching stories.');
            return;
          }
          dirty = false;
        },
      },
      get conflictBannerSynced() { return conflictBannerSynced; },
    };

    const editor = new TimelineEditor({
      read: () => widgets[2].value,
      write: (text) => { widgets[2].value = text; },
      context: () => 39,
      connected: () => ({images: [], audios: [], videos: [], video_audios: []}),
      viewUrl: (f) => `/view?filename=${f.filename}`,
      changed() { dirty = true; },
      async queue() {},
      takes: async () => ({ok: true, box: {in_use: null, takes: []}, bridge: null}),
    });
    host.editor = editor;
    host.history = new TimelineHistory({
      read: () => host.historyState(),
      identity: () => `${widgets[1].value}/${node.properties.h3c_project_id}`,
      apply: () => {},
      notify: () => {},
      group: () => null,
      flush: () => editor.flushTyping(),
      fresh: true,
    });
    host.history.reset(host.historyState());
    return {host, widgets, findW};
  }

  // 1. Clean untouched node switch does NOT POST /save (zero phantom saves).
  const ctx = makeRealSwitchHost('proj-a');
  const {host, widgets, findW} = ctx;
  const switchOpts = {findWidget: findW};
  saveCalls = [];
  await switchTimelineProject(host, 'proj-b', switchOpts);
  assert.equal(saveCalls.length, 0, 'clean untouched node does not POST /save when switching projects');
  assert.equal(widgets[0].value, 'proj-b');
  assert.equal(widgets[1].value, 'beta_seq');
  assert.equal(host.projectStore.projectId, 'proj-b');
  assert.equal(host.projectStore.revision, 5);

  // 2. Pre-existing conflict and 409 conflict on flush both abort switch/create without clearing conflict or switching.
  host.saved.setConflict(true);
  await assert.rejects(() => switchTimelineProject(host, 'proj-a', switchOpts), /conflict/i);
  await assert.rejects(() => createTimelineProject(host, 'Should Abort', switchOpts), /conflict/i);
  assert.equal(host.saved.hasConflict, true, 'pre-existing conflict preserved on aborted switch');
  assert.equal(widgets[0].value, 'proj-b', 'active project unchanged after aborted switch');

  host.saved.clearConflict();
  host.saved.markDirty();
  forceNextSaveConflict = true;
  await assert.rejects(() => switchTimelineProject(host, 'proj-a', switchOpts), /conflict/i);
  assert.equal(host.saved.hasConflict, true, '409 conflict during flush marks conflict and aborts switch');
  assert.equal(widgets[0].value, 'proj-b', 'project remains on proj-b after 409 conflict');
  host.saved.clearConflict();

  // 3. Active input blur + armed typingTimer flush into current project BEFORE switch, and lastGoodStatus + takes reset cleanly.
  host.editor.setStatus({
    ok: true,
    message: '1/1 done',
    full_video: {filename: 'beta_full.mp4', subfolder: 's', type: 'output'},
    boxes: [{id: 'b1', status: 'done', video: {file: {filename: 'beta_b1.mp4', subfolder: 's', type: 'output'}}}],
  });
  host.editor.picked = 'layer-1';
  host.editor.followNote = 'Followed Beta';
  host.editor.takes.list = {box: 'b1', found: {ok: true, box: {takes: [{folder: 'old-take'}]}}};
  host.editor.takes.asked = 'b1';
  const prevTicket = host.editor.takes.ticket;

  let blurred = false;
  const fakeActiveInput = {blur() { blurred = true; }};
  document.activeElement = fakeActiveInput;
  host.editor.box().prompt = 'Beta edited prompt';
  host.editor.typed(); // arms typingTimer!
  assert.ok(host.editor.typingTimer != null, 'typingTimer armed before switch');

  saveCalls = [];
  await switchTimelineProject(host, 'proj-a', switchOpts);
  document.activeElement = null;
  assert.equal(blurred, true, 'active editable input blurred before flush');
  assert.equal(host.editor.typingTimer, null, 'typingTimer flushed and cleared before switch');
  assert.equal(saveCalls.length, 1, 'dirty flushed edit saved to previous project before switching');
  assert.equal(saveCalls[0].pid, 'proj-b');
  assert.equal(saveCalls[0].body.timeline.boxes[0].prompt, 'Beta edited prompt');

  // Verify lastGoodStatus, picked, followNote, and takes cache reset cleanly
  assert.equal(host.editor.lastGoodStatus, null, 'lastGoodStatus cleared on project switch');
  assert.equal(host.editor.picked, null, 'picked layer cleared on project switch');
  assert.equal(host.editor.followNote, '', 'followNote cleared on project switch');
  assert.equal(host.editor.takes.list, null, 'takes.list cleared on project switch');
  assert.equal(host.editor.takes.asked, null, 'takes.asked cleared on project switch');
  assert.ok(host.editor.takes.ticket > prevTicket, 'takes.ticket incremented on project switch');
  // A failed status request after switching must NOT resurrect proj-b media
  host.editor.setStatus({ok: false, error: 'Status offline'});
  assert.equal(host.editor.fullLink.hidden, true, 'failed status after switch does not resurrect previous project full_video');

  // 4. createTimelineProject failure rolls back projectStore id, revision, lastLoaded, and status text cleanly.
  const prevPid = host.projectStore.projectId;
  const prevRev = host.projectStore.revision;
  const prevLoaded = host.projectStore.lastLoaded;
  statusText = 'Saved';
  failNextSave = true;
  await assert.rejects(() => createTimelineProject(host, 'Failed Story', switchOpts), /Disk full/);
  assert.equal(host.projectStore.projectId, prevPid, 'rollback restores projectId');
  assert.equal(host.projectStore.revision, prevRev, 'rollback restores revision');
  assert.equal(host.projectStore.lastLoaded, prevLoaded, 'rollback restores lastLoaded');
  assert.equal(statusText, 'Saved', 'rollback restores prior status text instead of leaving Save failed');

  // 5. host.removed after await prevents calling _bindProjectState / schedule().
  const schedulesBefore = host.scheduleCount;
  const origLoad = host.projectStore.loadProject.bind(host.projectStore);
  host.projectStore.loadProject = async (id) => {
    const res = await origLoad(id);
    host.removed = true;
    return res;
  };
  const removedRes = await switchTimelineProject(host, 'proj-b', switchOpts);
  assert.equal(removedRes, null, 'removed host aborts after await');
  assert.equal(host.scheduleCount, schedulesBefore, 'removed host does not re-arm schedule(0)');
  host.editor.destroy();

  // 6. makeSequenceSlug produces store.validate_name-compatible slugs.
  assert.match(makeSequenceSlug('  Midnight Train!!  ', 'abcdef1234567890'), /^midnight_train_abcdef12$/);
  assert.match(makeSequenceSlug('', 'abcdef1234567890'), /^story_abcdef12$/);

  // 7. Async race in Studio.onProjectSwitched() (loadSettings) & refreshCheckpoints() guarded by token + projectId.
  const pendingSettings = [];
  const pendingCheckpoints = [];
  const raceHost = makeHost();
  raceHost.projectStore.projectId = 'proj-A';
  raceHost.storyClient.loadSettings = (params) => new Promise((resolve) => pendingSettings.push({params, resolve}));
  raceHost.projectStore.loadProject = () => new Promise((resolve) => pendingCheckpoints.push({pid: raceHost.projectStore.projectId, resolve}));

  const studio = new Studio();
  studio.open(raceHost);
  studio.openDrawer('story');
  // Flush initial open requests cleanly
  while (pendingSettings.length) pendingSettings.shift().resolve({ok: true, settings: {model: 'initial'}});
  while (pendingCheckpoints.length) pendingCheckpoints.shift().resolve({project: {id: 'proj-A'}, checkpoints: []});
  await flushTick();

  // Set stale projectActionNote, then rapidly switch A -> B
  studio.projectActionNote.textContent = 'Stale note from A';
  raceHost.projectStore.projectId = 'proj-A';
  studio.onProjectSwitched();
  assert.equal(studio.projectActionNote.textContent, '', 'onProjectSwitched clears stale projectActionNote');

  raceHost.projectStore.projectId = 'proj-B';
  studio.onProjectSwitched();
  assert.equal(pendingSettings.length, 2);
  assert.equal(pendingCheckpoints.length, 2);

  // Resolve B first, then stale A afterwards — B must win!
  pendingSettings[1].resolve({ok: true, active_backend: 'http', settings: {preferred_backend: 'http', model: 'model-B'}});
  pendingCheckpoints[1].resolve({project: {id: 'proj-B'}, checkpoints: [{id: 'cp-B', name: 'Checkpoint B', boxes: 4}]});
  await flushTick();
  assert.equal(studio.storyDrawer.modelInput.value, 'model-B');
  assert.match(studio.checkpointList.textContent, /Checkpoint B/);

  // Now resolve stale A responses late
  pendingSettings[0].resolve({ok: true, active_backend: 'http', settings: {preferred_backend: 'http', model: 'model-A-STALE'}});
  pendingCheckpoints[0].resolve({project: {id: 'proj-A'}, checkpoints: [{id: 'cp-A', name: 'Checkpoint A STALE', boxes: 1}]});
  await flushTick();
  assert.equal(studio.storyDrawer.modelInput.value, 'model-B', 'stale A loadSettings does not overwrite B');
  assert.match(studio.checkpointList.textContent, /Checkpoint B/, 'stale A checkpoints do not overwrite B');
  assert.equal(studio.checkpointList.textContent.includes('STALE'), false);

  // Clearing projectId clears checkpointList instead of leaving stale rows
  raceHost.projectStore.projectId = null;
  await studio.refreshCheckpoints();
  assert.equal(studio.checkpointList.childNodes.length, 0, 'refreshCheckpoints clears list when projectId is absent');

  // 8. Hovered inactive project row metadata contrast token present in theme.
  const themeCss = document.getElementById('h3m-style').textContent;
  assert.match(themeCss, /\.h3m-project-item:hover:not\(:disabled\)\s+\.h3m-project-item-meta\s*\{\s*color:\s*#B8B8C8;/i);

  studio.close();
  raceHost.editor.destroy();
});

test('Write tab passive "Revise clip with AI" disclosure invokes runStoryExpand with instruction and updatePremise', async () => {
  const flushTick = () => new Promise((resolve) => setTimeout(resolve, 10));
  const expandCalls = [];
  const host = makeHost();
  host.runStoryExpand = async (boxId, opts) => {
    expandCalls.push({boxId, opts});
    return {ok: true};
  };

  const studio = new Studio();
  studio.open(host);

  const editor = host.editor;
  const writePane = editor.tabPanels.write;
  assert.ok(writePane.contains(editor.reviseDetails), 'Write tab contains Revise clip with AI disclosure');
  assert.equal(editor.reviseDetails.open, false, 'Revise clip with AI starts closed by default');
  assert.equal(editor.reviseSummary.textContent, 'Revise clip with AI');

  // Open disclosure, fill instruction + check "Also update story premise", click Apply change
  editor.reviseDetails.open = true;
  editor.reviseInput.value = 'make her angry, switch to night rain';
  editor.revisePremiseCheckbox.checked = true;
  editor.reviseApplyBtn.click();
  await flushTick();

  assert.equal(expandCalls.length, 1);
  assert.equal(expandCalls[0].boxId, 'b1');
  assert.equal(expandCalls[0].opts.force, true);
  assert.equal(expandCalls[0].opts.instruction, 'make her angry, switch to night rain');
  assert.equal(expandCalls[0].opts.updatePremise, true);
  assert.equal(editor.reviseInput.value, '', 'instruction input clears after successful revision');
  assert.match(studio.writerMessage.textContent, /Clip 1 and story premise updated/i);

  // Empty instruction does not fire runStoryExpand
  editor.reviseInput.value = '   ';
  editor.reviseApplyBtn.click();
  await flushTick();
  assert.equal(expandCalls.length, 1, 'blank instruction is ignored');

  studio.close();
  host.editor.destroy();
});

test('Parity fixes: bible.style {look}, idea_images canonical/bare, takeDownload, Forget key, Autosave/live status/Managed conflict, Audio/Text drawers, ripple notes, and MediaDrawer expand', async () => {
  const flushTick = () => new Promise((resolve) => setTimeout(resolve, 10));
  const {readFileSync} = await import('node:fs');

  // 0. Static checks: H3Continuity.Autosave setting, Managed API blur/autosave guard, and runCheck finally hideActivity cleanup
  const timelineJs = readFileSync(new URL('../../web/h3c_timeline.js', import.meta.url), 'utf8');
  assert.match(timelineJs, /AUTOSAVE_SETTING\s*=\s*['"]H3Continuity\.Autosave['"]/);
  assert.match(timelineJs, /id:\s*AUTOSAVE_SETTING/);
  assert.match(timelineJs, /const save = \(\) => \{\s*if \(!this\.isAutosaveEnabled\(\)\) return;\s*dirty = false;/);
  assert.match(timelineJs, /const leave = \(\) => \{\s*if \(!dirty \|\| !this\.isAutosaveEnabled\(\)\) return;/);
  assert.match(timelineJs, /finally \{\s*if \(typeof onProgress !== 'function'\) \{\s*const shown = studio\(\);\s*if \(shown\.host === this && !shown\.root\.hidden\) shown\.hideActivity\(\);/);

  const host = makeHost();
  // Seed bible with {style: {look}} and audio_clips + timed_text
  host.editor.state.bible = {version: 1, entities: [], style: {look: '35mm Kodak'}};
  host.editor.state.audio_clips = [
    {slot: 'audio1', title: 'Rain ambience', start: 0, source_start: 0, duration: 5, file: {filename: 'rain.wav', subfolder: '', type: 'input'}},
  ];
  host.editor.state.timed_text = {
    version: 1, enabled: true, sync_audio: false, start: 0, source_start: 0, duration: 5,
    source_name: 'subs.json', source_sha256: 'abc',
    cues: [{start: 0.5, end: 2.0, text: 'Hello on the platform.'}],
  };

  // Wire autosave, saved status, Forget key, ripple notes, idea image upload, and ref prep
  let autosaveState = true;
  let savedStatus = 'Saved';
  host.isAutosaveEnabled = () => autosaveState;
  host.setAutosave = (v) => { autosaveState = v; savedStatus = v ? 'Saved' : 'Autosave off'; };
  host.saved = {
    flush: async () => {},
    statusText: () => savedStatus,
    get hasConflict() { return false; },
  };
  const keyCalls = [];
  let savedHosts = ['api.openai.com'];
  host.storyClient.loadSettings = async () => ({
    ok: true,
    active_backend: 'http',
    host: 'api.openai.com',
    has_key: savedHosts.includes('api.openai.com'),
    hosts: [...savedHosts],
    settings: {preferred_backend: 'http', base_url: 'https://api.openai.com/v1', model: 'gpt-4o', pictures: true, thinking: 'off'},
  });
  host.storyClient.saveApiKey = async (baseUrl, key) => {
    keyCalls.push({baseUrl, key});
    if (!key) savedHosts = [];
    return {ok: true, hosts: [...savedHosts]};
  };
  const rippleCalls = [];
  host.runStoryRipple = async (boxId, opts) => {
    rippleCalls.push({boxId, opts});
    if (!opts?.includeProtected) {
      return {
        updated: [],
        skipped: [{box_id: 'b2', reason: 'manual', manual: true, rendered: false}],
        failed: [],
        notes: ['Skipped clip 2 (b2): protected (manual).'],
      };
    }
    return {updated: ['b2'], skipped: [], failed: [], notes: []};
  };
  host.editor.host.uploadPicture = async () => ({
    file: {filename: 'mood.png', subfolder: 'h3_pictures', type: 'input'},
  });
  let refPrepCalled = 0;
  host.editor.host.openReferencePreparation = () => {
    refPrepCalled += 1;
    // Simulate async h3c-show-page: cast event WITHOUT expand
    studio.root.dispatchEvent(new CustomEvent('h3c-show-page', {bubbles: true, detail: {page: 'cast'}}));
  };

  const studio = new Studio();
  studio.open(host);
  await flushTick();

  // 1. bible.style stays {look: string} and never renders [object Object], deletes cleanly when cleared
  studio.openProjectSettings();
  assert.equal(studio.visualStyleCombo.value, '35mm Kodak', 'reads bible.style.look cleanly');
  studio.visualStyleCombo.input.value = 'Noir monochrome';
  studio.visualStyleCombo.input.fire('input');
  studio.visualStyleCombo.input.fire('change');
  assert.deepEqual(host.editor.state.bible.style, {look: 'Noir monochrome'}, 'writes bible.style as {look} object');
  studio.visualStyleCombo.input.value = '';
  studio.visualStyleCombo.input.fire('input');
  studio.visualStyleCombo.input.fire('change');
  assert.equal('style' in host.editor.state.bible, false, 'clears bible.style cleanly when empty');
  studio.projectDialog.close();

  // 2. takeDownload visible inside takeLinks on clip take view, hidden on full view
  assert.ok(studio.takeLinks.contains(studio.takeDownload), 'takeDownload mounted inside takeLinks');
  assert.equal(studio.takeDownload.hidden, true, 'takeDownload hidden while viewing full video');
  studio.setView('take');
  assert.equal(studio.takeLinks.hidden, false);
  assert.equal(studio.takeDownload.hidden, false, 'takeDownload visible while viewing clip take');
  assert.equal(studio.takeDownload.download, 'b1.mp4');
  assert.match(studio.takeDownload.href, /filename=b1\.mp4/);
  studio.setView('full');
  assert.equal(studio.takeDownload.hidden, true, 'takeDownload hides again on full video');

  // 3. StoryDrawer API key saved-host indicator & Forget key
  studio.openDrawer('story');
  await flushTick();
  assert.match(studio.storyDrawer.keyStatus.textContent, /Key saved for api\.openai\.com/);
  assert.equal(studio.storyDrawer.forgetKeyBtn.hidden, false);
  studio.storyDrawer.forgetKeyBtn.click();
  await flushTick();
  assert.deepEqual(keyCalls, [{baseUrl: 'https://api.openai.com/v1', key: ''}]);
  assert.match(studio.storyDrawer.keyStatus.textContent, /No API key saved/);
  assert.equal(studio.storyDrawer.forgetKeyBtn.hidden, true);

  // 4. StoryDrawer idea_images: canonical {file} and legacy/bare both render thumbnails; upload stores canonical {file}
  host.editor.state.story.idea_images = [
    {file: {filename: 'legacy.png', subfolder: 'h3_pictures', type: 'input'}},
    {filename: 'bare.png', subfolder: 'h3_pictures', type: 'input'},
  ];
  studio.refreshNativeStory({checkpoints: false});
  const thumbImgs = findAll(studio.storyDrawer.ideaGrid, (n) => n.tagName === 'IMG');
  assert.equal(thumbImgs.length, 2);
  assert.match(thumbImgs[0].src, /filename=legacy\.png/);
  assert.match(thumbImgs[1].src, /filename=bare\.png/);

  // Simulate upload via _pickIdeaImage()
  const origCreate = document.createElement;
  let capturedPicker = null;
  document.createElement = (tag) => {
    const node = origCreate(tag);
    if (tag === 'input') {
      node.click = () => { capturedPicker = node; };
    }
    return node;
  };
  try {
    studio.storyDrawer._pickIdeaImage();
    assert.ok(capturedPicker, 'file picker created');
    capturedPicker.files = [{name: 'mood.png'}];
    capturedPicker.fire('change');
    await flushTick();
  } finally {
    document.createElement = origCreate;
  }
  assert.deepEqual(
    host.editor.state.story.idea_images.at(-1),
    {file: {filename: 'mood.png', subfolder: 'h3_pictures', type: 'input'}},
    'uploaded idea image stored in canonical {file: {...}} wrapper',
  );

  // 5. Autosave checkbox inside Saved popover & live status on savedPopoverBtn + Managed conflict labels
  studio.savedPopoverBtn.click();
  assert.equal(studio.savedPopover.hidden, false);
  assert.equal(studio.autosaveInput.checked, true);
  studio.autosaveInput.checked = false;
  studio.autosaveInput.fire('change');
  assert.equal(autosaveState, false);
  assert.match(studio.savedPopoverBtn.textContent, /Autosave off/);
  savedStatus = 'Saving…';
  studio.syncSaveStatus();
  assert.match(studio.savedPopoverBtn.textContent, /Saving…/);
  savedStatus = 'Save failed: disk full';
  studio.syncSaveStatus();
  assert.match(studio.savedPopoverBtn.textContent, /Save error/);
  savedStatus = 'Project not saved: Project HTTP 500';
  studio.syncSaveStatus();
  assert.match(studio.savedPopoverBtn.textContent, /Save error/);
  assert.equal(studio.savedPopoverBtn.dataset.saveState, 'error');
  studio.autosaveInput.checked = true;
  studio.autosaveInput.fire('change');
  assert.match(studio.savedPopoverBtn.textContent, /^Saved · Checkpoints/);

  let managedAction = null;
  studio.showConflictBanner({
    message: 'Attached project changed.',
    keepLabel: 'Load project edits',
    loadLabel: 'Keep my edits',
    onKeepSaved: () => { managedAction = 'load'; },
    onLoadWorkflow: () => { managedAction = 'keep'; },
  });
  assert.equal(studio.conflictBanner.hidden, false);
  assert.ok(buttonNamed(studio.conflictBanner, 'Load project edits'));
  assert.ok(buttonNamed(studio.conflictBanner, 'Keep my edits'));
  buttonNamed(studio.conflictBanner, 'Load project edits').click();
  assert.equal(managedAction, 'load');

  // 6. Audio & Text Left Rail drawers: quick actions & clickable lists
  studio.openDrawer('audio');
  assert.ok(buttonNamed(studio.drawerPanes.audio, '+ Add audio lane'));
  assert.ok(buttonNamed(studio.drawerPanes.audio, 'Open Dialogue cues'));
  const audioItem = findAll(studio.audioDrawerList, (n) => n.dataset?.audioSlot === 'audio1')[0];
  assert.ok(audioItem, 'Audio drawer lists audio1 clip');
  audioItem.click();
  assert.equal(studio.inspectorTarget.kind, 'audio');
  assert.equal(studio.inspectorTarget.slot, 'audio1');
  buttonNamed(studio.drawerPanes.audio, 'Open Dialogue cues').click();
  assert.equal(host.editor.dialogue.root.open, true);

  studio.openDrawer('text');
  assert.ok(buttonNamed(studio.drawerPanes.text, '+ Add timed text lane'));
  assert.ok(buttonNamed(studio.drawerPanes.text, 'Import Whisper JSON'));
  const textItem = findAll(studio.textDrawerList, (n) => n.dataset?.textCue === '0')[0];
  assert.ok(textItem, 'Text drawer lists timed text cue');
  textItem.click();
  assert.equal(studio.inspectorTarget.kind, 'text');

  // 7. Update downstream surfaces result.notes & offers Include protected clips retry
  studio.openDrawer('story');
  studio.storyDrawer.rippleBtn.click();
  await flushTick();
  assert.equal(rippleCalls.length, 1);
  assert.equal(rippleCalls[0].opts.includeProtected, false);
  assert.equal(studio.storyDrawer.rippleNotesEl.hidden, false);
  assert.match(studio.storyDrawer.rippleNotesEl.textContent, /Skipped clip 2/);
  const includeBtn = buttonNamed(studio.storyDrawer.rippleNotesEl, 'Include protected clips');
  assert.ok(includeBtn, 'StoryDrawer offers Include protected clips retry');
  includeBtn.click();
  await flushTick();
  assert.equal(rippleCalls.length, 2);
  assert.equal(rippleCalls[1].opts.includeProtected, true);
  assert.equal(studio.storyDrawer.rippleNotesEl.hidden, true);

  // 8. MediaDrawer "Open reference preparation sheets" preserves drawerExpanded=true
  studio.openDrawer('media');
  const prepBtn = buttonNamed(studio.drawerPanes.media, 'Open reference preparation sheets');
  assert.ok(prepBtn, 'MediaDrawer exposes Open reference preparation sheets');
  prepBtn.click();
  assert.equal(refPrepCalled, 1);
  assert.equal(studio.activeDrawer, 'cast');
  assert.equal(studio.drawerExpanded, true, 'Cast drawer stays expanded after h3c-show-page: cast');

  studio.close();
  host.editor.destroy();
});

test('Live external sync auto-applies clean WS & disk_sig updates preserving clip selection, ignores self-echo, and guards dirty edits', async () => {
  let serverProject = {
    id: 'proj-live',
    title: 'Original Story',
    sequence: 'seq_live',
    revision: 2,
    updated: 200,
    disk_sig: 'sig_rev2',
    timeline: {
      version: 1,
      prompt: 'Film noir.',
      story: {title: 'Original Story', premise: 'Start premise.', rules: '', template: '', idea_images: [], continuity_notes: ''},
      boxes: [
        {id: 'b1', frames: 141, exact: false, prompt: 'Shot 1', beat: 'Beat 1', seed: 101, cut: true, memory: 'off'},
        {id: 'b2', frames: 119, exact: false, prompt: 'Shot 2', beat: 'Beat 2', seed: 102, cut: false, memory: 'off'},
      ],
    },
  };
  let fullLoadCount = 0;
  let metaPollCount = 0;

  const fetchImpl = async (url, init = {}) => {
    const method = (init.method || 'GET').toUpperCase();
    if (method === 'GET' && url === '/h3c/projects/proj-live?meta=1') {
      metaPollCount += 1;
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({
          ok: true,
          project_id: serverProject.id,
          revision: serverProject.revision,
          sequence: serverProject.sequence,
          updated: serverProject.updated,
          disk_sig: serverProject.disk_sig,
        }),
      };
    }
    if (method === 'GET' && url === '/h3c/projects/proj-live') {
      fullLoadCount += 1;
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({
          project: structuredClone(serverProject),
          checkpoints: [{id: 'cp1', name: 'Live CP', boxes: serverProject.timeline.boxes.length}],
        }),
      };
    }
    return {ok: false, status: 404, text: async () => '{"error":"not found"}'};
  };

  const store = new ProjectStoreClient({fetchImpl, clientId: 'tab-local'});
  store.bind('proj-live');
  await store.loadProject('proj-live');
  assert.equal(fullLoadCount, 1);

  let widgetText = JSON.stringify(serverProject.timeline);
  let seqName = 'seq_live';
  let dirty = false;
  let conflictProj = null;
  let scheduled = 0;
  let statusText = 'Saved';
  const studio = new Studio();

  const editor = new TimelineEditor({
    read: () => widgetText,
    write: (v) => { widgetText = v; },
    context: () => 39,
    connected: () => ({images: [], audios: [], videos: [], video_audios: []}),
    viewUrl: (f) => `/view?filename=${f.filename}`,
    changed() { dirty = true; },
    async queue() {},
    takes: async () => ({ok: true}),
  });
  // Select clip b2 (index 1)
  editor.select(1);
  assert.equal(editor.box().id, 'b2');

  const host = {
    editor,
    node: {id: 9, properties: {h3c_project_id: 'proj-live', h3c_project_revision: 2}},
    widget: {get value() { return widgetText; }, set value(v) { widgetText = v; }},
    projectStore: store,
    savedBar: document.createElement('div'),
    title: () => editor.state.story?.title || seqName,
    sequenceName: () => seqName,
    watch: () => idleWatch(),
    runningBox: () => null,
    titleOf: () => '',
    viewUrl: (f) => `/view?filename=${f.filename}`,
    history: {canUndo: false, canRedo: false, index: 0, entries: [], endGroup() {}},
    saved: {
      get hasConflict() { return Boolean(conflictProj); },
      statusText: () => statusText,
      flush: async () => {},
    },
    storyClient: {
      loadSettings: async () => ({ok: true, active_backend: 'comfy_node', settings: {preferred_backend: 'auto', base_url: '', model: ''}}),
      saveSettings: async () => ({ok: true}),
      getTemplates: async () => ({templates: [], folder: ''}),
    },
    schedule() { scheduled += 1; },
    applyLoadedProject(project, {preserveSelection = false, note = null, checkpoints = null} = {}) {
      const prevId = preserveSelection ? (this.editor.box()?.id ?? null) : null;
      this.node.properties.h3c_project_revision = project.revision;
      if (project.sequence) seqName = project.sequence;
      widgetText = JSON.stringify(project.timeline);
      if (prevId) {
        const nextIdx = (project.timeline.boxes ?? []).findIndex((b) => b.id === prevId);
        if (nextIdx >= 0) this.editor.selected = nextIdx;
      }
      this.editor.load();
      this.schedule(0);
      if (studio.host === this) studio.onExternalProjectSynced(note, checkpoints);
    },
  };

  studio.open(host);
  studio.openDrawer('story');

  // 1. Self-echo WS event (same client_id) is ignored; other project_id is ignored; external client_id triggers sync
  assert.equal(shouldSyncProjectEvent({project_id: 'proj-live', client_id: 'tab-local'}, store), false);
  assert.equal(shouldSyncProjectEvent({project_id: 'other-proj', client_id: 'mcp-agent'}, store), false);
  assert.equal(shouldSyncProjectEvent({project_id: 'proj-live', client_id: 'mcp-agent'}, store), true);

  // 2. Clean external WS update (inserts b0 before b1 & b2, rewrites b2 prompt & story title) -> auto-applies & preserves b2 selection!
  serverProject = {
    ...serverProject,
    revision: 3,
    sequence: 'seq_live_v2',
    disk_sig: 'sig_rev3',
    timeline: {
      ...serverProject.timeline,
      story: {...serverProject.timeline.story, title: 'Updated By MCP', premise: 'New external premise.'},
      boxes: [
        {id: 'b0', frames: 90, exact: false, prompt: 'New intro', beat: 'Cold open', seed: 100, cut: true, memory: 'off'},
        {id: 'b1', frames: 141, exact: false, prompt: 'Shot 1', beat: 'Beat 1', seed: 101, cut: false, memory: 'off'},
        {id: 'b2', frames: 119, exact: false, prompt: 'Shot 2 rewritten by MCP', beat: 'Beat 2 updated', seed: 102, cut: false, memory: 'off'},
      ],
    },
  };

  const wsRes = await syncExternalProjectUpdate(host, {
    forceLoad: true,
    isDirty: () => dirty,
    hasConflict: () => Boolean(conflictProj),
    onApplied: () => { statusText = 'Synced external update'; },
    onConflict: (p) => { conflictProj = p; },
  });
  assert.equal(wsRes.status, 'applied');
  assert.equal(host.node.properties.h3c_project_revision, 3);
  assert.equal(store.revision, 3);
  assert.equal(store.diskSig, 'sig_rev3');
  assert.equal(seqName, 'seq_live_v2');
  assert.equal(editor.state.boxes.length, 3);
  assert.equal(editor.box().id, 'b2', 'selected clip box.id preserved even when shifted from index 1 to 2');
  assert.equal(editor.selected, 2);
  assert.equal(editor.box().prompt, 'Shot 2 rewritten by MCP');
  assert.equal(studio.storyDrawer.inputs.title.value, 'Updated By MCP', 'StoryDrawer refreshed on live sync');
  assert.equal(studio.projectActionNote.textContent, 'Synced external update');
  assert.match(studio.savedPopoverBtn.textContent, /^Synced · Checkpoints/);
  assert.equal(studio.conflictBanner.hidden, true);
  assert.ok(scheduled >= 1);

  // 2b. Studio sync notice banner displays external update message and supports × dismiss
  let syncNoticeDismissed = false;
  studio.showSyncNotice('Synced external update: "Updated By MCP" (rev 3)', {
    onDismiss: () => { syncNoticeDismissed = true; },
  });
  assert.equal(studio.syncNoticeBanner.hidden, false);
  assert.equal(studio.syncNoticeText.textContent, 'Synced external update: "Updated By MCP" (rev 3)');
  studio.syncNoticeDismissBtn.click();
  assert.equal(studio.syncNoticeBanner.hidden, true);
  assert.equal(syncNoticeDismissed, true);

  // 3. Idle ?meta=1 check when unchanged does NOT fetch full project JSON
  const loadsBeforeIdle = fullLoadCount;
  const idleRes = await syncExternalProjectUpdate(host, {
    forceLoad: false,
    isDirty: () => dirty,
    hasConflict: () => Boolean(conflictProj),
  });
  assert.equal(idleRes.status, 'current');
  assert.equal(metaPollCount, 1);
  assert.equal(fullLoadCount, loadsBeforeIdle, 'idle meta check must not fetch full project JSON');

  // 4. Direct disk edit (same revision=3, new disk_sig) detected via ?meta=1 auto-applies when clean!
  serverProject = {
    ...serverProject,
    disk_sig: 'sig_direct_disk_edit',
    timeline: {
      ...serverProject.timeline,
      boxes: serverProject.timeline.boxes.map((b) => (b.id === 'b2' ? {...b, prompt: 'Direct disk edit prompt'} : b)),
    },
  };
  const diskRes = await syncExternalProjectUpdate(host, {
    forceLoad: false,
    isDirty: () => dirty,
    hasConflict: () => Boolean(conflictProj),
    onApplied: () => { statusText = 'Synced external update'; },
  });
  assert.equal(diskRes.status, 'applied');
  assert.equal(store.diskSig, 'sig_direct_disk_edit');
  assert.equal(editor.box().id, 'b2');
  assert.equal(editor.box().prompt, 'Direct disk edit prompt');

  // 5. External change while user has unsaved local edits (dirty / typing) does NOT overwrite and surfaces conflict banner!
  editor.box().prompt = 'My unsaved local typing';
  editor.typed();
  assert.equal(editor.hasPendingTyping, true, 'active typing immediately marks editor as having pending typing');

  serverProject = {
    ...serverProject,
    revision: 4,
    disk_sig: 'sig_rev4',
    timeline: {
      ...serverProject.timeline,
      boxes: serverProject.timeline.boxes.map((b) => (b.id === 'b2' ? {...b, prompt: 'External conflicting edit'} : b)),
    },
  };

  let conflictChoice = null;
  const conflictRes = await syncExternalProjectUpdate(host, {
    forceLoad: true,
    isDirty: () => dirty,
    hasConflict: () => Boolean(conflictProj),
    onConflict: (proj) => {
      conflictProj = proj;
      statusText = 'Story changed externally';
      studio.showConflictBanner({
        message: 'Story changed externally',
        keepLabel: 'Keep external changes',
        loadLabel: 'Keep my local edits',
        onKeepSaved: () => { conflictChoice = 'external'; },
        onLoadWorkflow: () => { conflictChoice = 'local'; },
      });
    },
  });
  assert.equal(conflictRes.status, 'conflict');
  assert.equal(editor.box().prompt, 'My unsaved local typing', 'unsaved local edits must NOT be overwritten');
  assert.equal(store.revision, 3, 'base revision must NOT be bumped during conflict');
  assert.equal(studio.conflictBanner.hidden, false, 'conflict banner surfaced immediately');
  assert.equal(studio.conflictText.textContent, 'Story changed externally');
  assert.ok(buttonNamed(studio.conflictBanner, 'Keep external changes'));
  assert.ok(buttonNamed(studio.conflictBanner, 'Keep my local edits'));
  buttonNamed(studio.conflictBanner, 'Keep external changes').click();
  assert.equal(conflictChoice, 'external');

  editor.cancelPendingTyping();

  // 6. Uncommitted typing in StoryDrawer inputs, editor.beatInput, and cast.drafts guards against auto-apply
  conflictProj = null;
  dirty = false;
  studio.hideConflictBanner();

  // 6a. StoryDrawer titleInput 'input' marks pending typing immediately
  studio.storyDrawer.titleInput.value = 'Unsaved drawer title';
  studio.storyDrawer.titleInput.fire('input');
  assert.equal(editor.hasPendingTyping, true, 'StoryDrawer title input marks hasPendingTyping');
  const titleGuardRes = await syncExternalProjectUpdate(host, {
    forceLoad: true,
    isDirty: () => dirty,
    hasConflict: () => Boolean(conflictProj),
    onConflict: (p) => { conflictProj = p; },
  });
  assert.equal(titleGuardRes.status, 'conflict', 'external sync must not overwrite uncommitted StoryDrawer title');
  assert.equal(editor.state.story.title, 'Unsaved drawer title');
  editor.cancelPendingTyping();
  conflictProj = null;

  // 6b. StoryDrawer outline beatInput 'input' marks pending typing immediately
  const outlineBeats = findAll(studio.storyDrawer.outlineList, (n) => n.tagName === 'TEXTAREA');
  assert.ok(outlineBeats.length >= 1, 'StoryDrawer renders outline beat textareas');
  outlineBeats[0].value = 'Unsaved outline beat';
  outlineBeats[0].fire('input');
  assert.equal(editor.hasPendingTyping, true, 'StoryDrawer outline beat input marks hasPendingTyping');
  const beatGuardRes = await syncExternalProjectUpdate(host, {
    forceLoad: true,
    isDirty: () => dirty,
    hasConflict: () => Boolean(conflictProj),
    onConflict: (p) => { conflictProj = p; },
  });
  assert.equal(beatGuardRes.status, 'conflict', 'external sync must not overwrite uncommitted outline beat');
  assert.equal(editor.state.boxes[0].beat, 'Unsaved outline beat');
  editor.cancelPendingTyping();
  conflictProj = null;

  // 6c. TimelineEditor beatInput 'input' marks pending typing immediately
  editor.beatInput.value = 'Unsaved inspector beat';
  editor.beatInput.fire('input');
  assert.equal(editor.hasPendingTyping, true, 'TimelineEditor beatInput input marks hasPendingTyping');
  editor.cancelPendingTyping();

  // 6d. Cast drafts guard against auto-apply
  editor.cast.drafts.set('e1', {name: 'Draft character'});
  assert.equal(editor.hasPendingTyping, true, 'cast.drafts marks hasPendingTyping');
  const castGuardRes = await syncExternalProjectUpdate(host, {
    forceLoad: true,
    isDirty: () => dirty,
    hasConflict: () => Boolean(conflictProj),
    onConflict: (p) => { conflictProj = p; },
  });
  assert.equal(castGuardRes.status, 'conflict', 'external sync must not overwrite uncommitted cast drafts');
  editor.cast.drafts.clear();
  conflictProj = null;

  // 7. In-flight self-save skips external sync (prevents false conflict race)
  store._inFlightSave = true;
  const inFlightRes = await syncExternalProjectUpdate(host, {
    forceLoad: false,
    isDirty: () => true,
    hasConflict: () => false,
    onConflict: () => { throw new Error('must not fire false conflict during in-flight save'); },
  });
  assert.equal(inFlightRes.status, 'skipped');
  store._inFlightSave = false;

  // 8. refreshCheckpoints() fetches with {bind: false} so store.revision/diskSig stay at local base (3)
  assert.equal(store.revision, 3);
  await studio.refreshCheckpoints();
  assert.equal(store.revision, 3, 'refreshCheckpoints must not silently advance store.revision');
  assert.equal(store.diskSig, 'sig_direct_disk_edit', 'refreshCheckpoints must not silently advance store.diskSig');

  studio.close();
  host.editor.destroy();
});
