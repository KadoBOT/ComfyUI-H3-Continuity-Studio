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
element.focus ??= () => {};
element.blur ??= () => {};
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
      {id: 'b1', status: 'done', video: {filename: 'b1.mp4', subfolder: 's', type: 'output'}},
      {id: 'b2', status: 'done', video: {filename: 'b2.mp4', subfolder: 's', type: 'output'}},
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
