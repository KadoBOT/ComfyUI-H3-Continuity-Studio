import test from 'node:test';
import assert from 'node:assert/strict';
import { installDom, findAll } from '../web/fake_dom.mjs';

function setupDom() {
  installDom();
  const origCreate = document.createElement.bind(document);
  document.createElement = (tag) => {
    const node = origCreate(tag);
    node.style.setProperty = (k, v) => { node.style[k] = String(v); };
    node.style.removeProperty = (k) => { delete node.style[k]; };
    return node;
  };
  document.body = document.createElement('body');
  document.documentElement = document.createElement('html');
  document.documentElement.append(document.head, document.body);
  const proto = Object.getPrototypeOf(document.createElement('div'));
  proto.focus = function () { document.activeElement = this; };
  proto.blur = function () { if (document.activeElement === this) document.activeElement = document.body; };
  proto.click = function () {
    if (this.disabled) return;
    let stopped = false;
    this.dispatchEvent({
      type: 'click',
      target: this,
      bubbles: true,
      preventDefault() {},
      stopPropagation() { stopped = true; },
      get _stopped() { return stopped; },
    });
  };
  proto.insertBefore = function (node, ref) {
    node.parentNode?.removeChild?.(node);
    const idx = ref ? this.childNodes.indexOf(ref) : -1;
    if (idx < 0) this.childNodes.push(node);
    else this.childNodes.splice(idx, 0, node);
    node.parentNode = this;
    return node;
  };
  proto.getBoundingClientRect = function () {
    return this._rect ?? { left: 20, top: 40, right: 900, bottom: 80, width: 880, height: 40 };
  };
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', { get: () => ({ valid: true }) });
  proto.querySelectorAll = function () { return []; };
  proto.querySelector = function (sel) {
    if (sel === 'button:not(:disabled)') {
      return findAll(this, (n) => n.tagName === 'BUTTON' && !n.disabled)[0] ?? null;
    }
    return null;
  };
  proto.setCustomValidity = () => {};
  proto.pause = () => {};
  proto.load = () => {};
  proto.play = () => Promise.resolve();
  proto.scrollIntoView = () => {};
  proto.showModal = function () {
    this.open = true;
    this.setAttribute('open', '');
  };
  proto.close = function () {
    this.open = false;
    this.removeAttribute('open');
  };
  proto.matches = function (selector) {
    const tag = this.tagName?.toLowerCase() ?? '';
    return String(selector || '').split(',').some((raw) => {
      const s = raw.trim();
      if (!s) return false;
      if (s === tag) return true;
      if (s.startsWith('.') && this.classList?.contains?.(s.slice(1))) return true;
      return false;
    });
  };
  proto.closest = function (selector) {
    const parts = String(selector || '').split(',').map((s) => s.trim());
    let cur = this;
    while (cur) {
      for (const part of parts) {
        if (part.startsWith('.') && cur.classList?.contains?.(part.slice(1))) return cur;
        if (!part.startsWith('.') && !part.startsWith('[') && cur.tagName === part.toUpperCase()) return cur;
      }
      cur = cur.parentNode;
    }
    return null;
  };
  Object.defineProperty(proto, 'isConnected', {
    configurable: true,
    get() { return Boolean(this.parentNode); },
  });
  globalThis.CustomEvent ??= class CustomEvent {
    constructor(type, init = {}) {
      this.type = type;
      this.bubbles = Boolean(init.bubbles);
      this.detail = init.detail;
    }
  };
  globalThis.getComputedStyle = (node) => ({
    touchAction: '',
    display: node?.hidden ? 'none' : 'block',
    visibility: 'visible',
    getPropertyValue: (prop) => String(node?.style?.[prop] ?? ''),
  });
  const docListeners = new Map();
  const docCaptureListeners = new Map();
  document.addEventListener = (type, fn, opts) => {
    const capture = typeof opts === 'boolean' ? opts : Boolean(opts?.capture);
    const map = capture ? docCaptureListeners : docListeners;
    const list = map.get(type) ?? [];
    list.push(fn);
    map.set(type, list);
  };
  document.removeEventListener = (type, fn, opts) => {
    const capture = typeof opts === 'boolean' ? opts : Boolean(opts?.capture);
    const map = capture ? docCaptureListeners : docListeners;
    const list = map.get(type);
    if (!list) return;
    const idx = list.indexOf(fn);
    if (idx >= 0) list.splice(idx, 1);
  };
  document.dispatchEvent = (event) => {
    for (const fn of [...(docCaptureListeners.get(event?.type) ?? [])]) fn(event);
    for (const fn of [...(docListeners.get(event?.type) ?? [])]) fn(event);
  };
  document._captureListenerCount = (type = null) => {
    if (type) return (docCaptureListeners.get(type) ?? []).length;
    let total = 0;
    for (const list of docCaptureListeners.values()) total += list.length;
    return total;
  };
  globalThis.window ??= globalThis;
  globalThis.window.innerWidth = 1280;
  globalThis.window.innerHeight = 800;
  globalThis.window.addEventListener ??= () => {};
  globalThis.window.removeEventListener ??= () => {};
  globalThis.addEventListener ??= () => {};
  globalThis.removeEventListener ??= () => {};
  globalThis.MutationObserver ??= class { observe() {} disconnect() {} };
  globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} };
  globalThis.matchMedia ??= () => ({ matches: false, addEventListener: () => {}, removeEventListener: () => {} });
}

function makeKeyEvent(key, target, extra = {}) {
  let defaultPrevented = false;
  let stopped = false;
  return {
    type: 'keydown',
    key,
    code: extra.code ?? '',
    ctrlKey: Boolean(extra.ctrlKey),
    metaKey: Boolean(extra.metaKey),
    altKey: Boolean(extra.altKey),
    shiftKey: Boolean(extra.shiftKey),
    isComposing: false,
    target,
    get defaultPrevented() { return defaultPrevented; },
    get stopped() { return stopped; },
    preventDefault() { defaultPrevented = true; },
    stopPropagation() { stopped = true; },
    stopImmediatePropagation() { stopped = true; },
  };
}

async function createStudioHarness({
  timelineJson,
  connected = { images: [], audios: [], videos: [], video_audios: [] },
  checkpoints = [{ id: 'cp1', name: 'Draft 1', boxes: 2 }],
} = {}) {
  setupDom();
  const { Studio } = await import('../../web/h3c_studio.mjs?v=c000e237d017');
  const { TimelineEditor } = await import('../../web/h3c_timeline_editor.mjs?v=83f6d44c8be9');
  const shortcutsMod = await import('../../web/h3c_shortcuts_modal.mjs?v=8a7a0eba05df');


  let rawText = typeof timelineJson === 'string'
    ? timelineJson
    : JSON.stringify(timelineJson ?? {
      version: 2,
      boxes: [
        { id: 'b1', frames: 73, prompt: 'Opening rain alley', seed: 1 },
        { id: 'b2', frames: 73, prompt: 'Runner under archway', seed: 2 },
      ],
    });

  const host = {
    name: 'Test Project',
    read: () => rawText,
    write: (text) => { rawText = text; },
    context: () => 39,
    connected: () => connected,
    watch: () => ({ clips: [], full: null, active: null }),
    runningBox: () => null,
    progress: () => null,
    activity: () => [],
    summary: () => '',
    undoStep: () => {},
    history: { canUndo: false, canRedo: false, endGroup: () => {} },
    projectStore: {
      projectId: 'proj-1',
      loadProject: async () => ({ checkpoints }),
      loadCheckpoint: async (id) => ({
        id,
        name: 'Draft 1',
        timeline: { version: 2, boxes: [{ id: 'b1', frames: 73, prompt: 'Old prompt', seed: 1 }] },
      }),
    },
    editor: null,
  };

  const editor = new TimelineEditor(host);
  host.editor = editor;
  editor.load(rawText);

  const studio = new Studio();
  document.body.append(studio.root);
  studio.open(host);

  return { studio, editor, host, shortcutsMod, getRawText: () => rawText };
}

test('buildStudioCommands registers all 8 workflow assistants with accurate keywords and updates open-story description', async () => {
  const { studio, shortcutsMod } = await createStudioHarness();
  try {
    const commands = shortcutsMod.buildStudioCommands(studio);
    const byId = new Map(commands.map((c) => [c.id, c]));

    const expectedIds = [
      'open-rough-cut-advisor',
      'open-cutaway-assistant',
      'open-continuity-sheet',
      'open-join-repair',
      'open-seam-inspector',
      'open-transcript-panel',
      'open-beat-edit',
      'open-checkpoint-diff',
    ];
    for (const id of expectedIds) {
      assert.ok(byId.has(id), `buildStudioCommands registers ${id}`);
    }

    const openStory = byId.get('open-story');
    assert.ok(openStory, 'open-story command exists');
    assert.doesNotMatch(openStory.description, /continuity sheet/i, 'open-story no longer implies Story opens ContinuitySheetModal');

    // Verify search queries surface each assistant
    const queries = [
      ['rough cut', 'open-rough-cut-advisor'],
      ['cutaway', 'open-cutaway-assistant'],
      ['continuity sheet', 'open-continuity-sheet'],
      ['doctor', 'open-join-repair'],
      ['seam inspector', 'open-seam-inspector'],
      ['transcript', 'open-transcript-panel'],
      ['beats', 'open-beat-edit'],
      ['checkpoint diff', 'open-checkpoint-diff'],
    ];
    for (const [query, expectedId] of queries) {
      const { items } = shortcutsMod.filterStudioCommands(commands, query);
      assert.ok(
        items.some((entry) => entry.command.id === expectedId),
        `Command Palette query "${query}" surfaces ${expectedId}`,
      );
    }
  } finally {
    studio.close();
  }
});

test('isEnabled and disabledReason guards handle empty, single-clip, read-only (unknown requires), and populated timelines', async () => {
  // 1. Empty timeline
  {
    const { studio, shortcutsMod } = await createStudioHarness({
      timelineJson: { version: 2, boxes: [] },
    });
    try {
      const byId = new Map(shortcutsMod.buildStudioCommands(studio).map((c) => [c.id, c]));
      for (const id of [
        'open-rough-cut-advisor',
        'open-cutaway-assistant',
        'open-continuity-sheet',
        'open-join-repair',
        'open-seam-inspector',
        'open-transcript-panel',
        'open-beat-edit',
      ]) {
        assert.equal(byId.get(id).isEnabled(), false, `${id} disabled on empty timeline`);
        const reason = byId.get(id).disabledReason?.() ?? '';
        assert.ok(reason.length > 5, `${id} exposes plain-language disabledReason on empty timeline`);
      }
      assert.equal(byId.get('open-checkpoint-diff').isEnabled(), true, 'Checkpoint Diff stays enabled when host exists');
    } finally {
      studio.close();
    }
  }

  // 2. Single-clip timeline without audio or timed text
  {
    const { studio, shortcutsMod } = await createStudioHarness({
      timelineJson: {
        version: 2,
        boxes: [{ id: 'b1', frames: 73, prompt: 'Solo clip', seed: 1 }],
      },
    });
    try {
      const byId = new Map(shortcutsMod.buildStudioCommands(studio).map((c) => [c.id, c]));
      assert.equal(byId.get('open-rough-cut-advisor').isEnabled(), true);
      assert.equal(byId.get('open-cutaway-assistant').isEnabled(), true);
      assert.equal(byId.get('open-continuity-sheet').isEnabled(), true);
      assert.equal(byId.get('open-join-repair').isEnabled(), false);
      assert.match(byId.get('open-join-repair').disabledReason(), /two clips|join/i);
      assert.equal(byId.get('open-seam-inspector').isEnabled(), false);
      assert.match(byId.get('open-seam-inspector').disabledReason(), /two clips|seam/i);
      assert.equal(byId.get('open-transcript-panel').isEnabled(), false);
      assert.match(byId.get('open-transcript-panel').disabledReason(), /timed text|SRT/i);
      assert.equal(byId.get('open-beat-edit').isEnabled(), false);
      assert.match(byId.get('open-beat-edit').disabledReason(), /audio track/i);
    } finally {
      studio.close();
    }
  }

  // 3. Read-only timeline with unknown `requires` feature: preserves text byte-for-byte, disables mutating assistants, keeps read-only inspection assistants enabled
  {
    const originalRaw = JSON.stringify({
      version: 2,
      requires: ['future-feature-99'],
      boxes: [
        { id: 'b1', frames: 73, prompt: 'Clip one', seed: 1 },
        { id: 'b2', frames: 73, prompt: 'Clip two', seed: 2 },
      ],
    }, null, 2);
    const { studio, editor, shortcutsMod, getRawText } = await createStudioHarness({
      timelineJson: originalRaw,
    });
    try {
      assert.ok(editor.readOnly.length > 0, 'unknown requires puts TimelineEditor in readOnly mode');
      const byId = new Map(shortcutsMod.buildStudioCommands(studio).map((c) => [c.id, c]));
      assert.equal(byId.get('open-cutaway-assistant').isEnabled(), false, 'Cutaway Assistant disabled on read-only timeline');
      assert.match(byId.get('open-cutaway-assistant').disabledReason(), /read-only/i);
      assert.equal(byId.get('open-join-repair').isEnabled(), false, 'AI Continuity Doctor disabled on read-only timeline');
      assert.match(byId.get('open-join-repair').disabledReason(), /read-only/i);

      assert.equal(byId.get('open-rough-cut-advisor').isEnabled(), true, 'Rough-Cut Advisor remains available on read-only timeline');
      assert.equal(byId.get('open-continuity-sheet').isEnabled(), true, 'Continuity Sheet remains available on read-only timeline');
      assert.equal(byId.get('open-seam-inspector').isEnabled(), true, 'Seam Inspector remains available on read-only timeline');
      assert.equal(byId.get('open-checkpoint-diff').isEnabled(), true, 'Checkpoint Diff remains available on read-only timeline');

      // Opening Assistants menu shows disabled reasons and preserves raw text byte-for-byte
      studio.openAssistantsMenu();
      assert.equal(studio.assistantsMenuItems.cutaway.disabled, true);
      assert.match(studio.assistantsMenuItems.cutaway.title, /read-only/i);
      assert.equal(studio.assistantsMenuItems['join-repair'].disabled, true);
      assert.match(studio.assistantsMenuItems['join-repair'].title, /read-only/i);
      studio.assistantsMenuItems.cutaway.click();
      studio.assistantsMenuItems['join-repair'].click();
      assert.equal(getRawText(), originalRaw, 'Read-only timeline text preserved byte-for-byte');
    } finally {
      studio.close();
    }
  }

  // 4. Fully populated timeline with audio track and timed text: all 8 enabled
  {
    const { studio, shortcutsMod } = await createStudioHarness({
      timelineJson: {
        version: 2,
        boxes: [
          { id: 'b1', frames: 73, prompt: 'Clip one', seed: 1 },
          { id: 'b2', frames: 73, prompt: 'Clip two', seed: 2 },
        ],
        audio_clips: [
          { slot: 'music', start: 0, source_start: 0, duration: 4 },
        ],
        timed_text: {
          enabled: true,
          source_name: 'dialogue.srt',
          source_sha256: 'a'.repeat(64),
          cues: [{ start: 0.2, end: 1.4, text: 'Hello world' }],
        },
      },
      connected: {
        images: [],
        audios: [{ name: 'music', url: '/music.wav' }],
        videos: [],
        video_audios: [],
      },
    });
    try {
      const byId = new Map(shortcutsMod.buildStudioCommands(studio).map((c) => [c.id, c]));
      for (const id of [
        'open-rough-cut-advisor',
        'open-cutaway-assistant',
        'open-continuity-sheet',
        'open-join-repair',
        'open-seam-inspector',
        'open-transcript-panel',
        'open-beat-edit',
        'open-checkpoint-diff',
      ]) {
        assert.equal(byId.get(id).isEnabled(), true, `${id} enabled on populated timeline`);
      }
    } finally {
      studio.close();
    }
  }
});

test('Assistants menu stays shared across Compact and Expanded Timeline, supports full keyboard navigation, and launches assistants', async () => {
  const { studio, editor } = await createStudioHarness({
    timelineJson: {
      version: 2,
      boxes: [
        { id: 'b1', frames: 73, prompt: 'Opening rain alley', seed: 1 },
        { id: 'b2', frames: 73, prompt: 'Runner under archway', seed: 2 },
      ],
      audio_clips: [
        { slot: 'music', start: 0, source_start: 0, duration: 4 },
      ],
      timed_text: {
        enabled: true,
        source_name: 'dialogue.srt',
        source_sha256: 'b'.repeat(64),
        cues: [{ start: 0.2, end: 1.4, text: 'Hello world' }],
      },
    },
    connected: {
      images: [],
      audios: [{ name: 'music', url: '/music.wav' }],
      videos: [],
      video_audios: [],
    },
  });

  try {
    // Shared trigger in trackToolbar, identical across Compact & Expanded views
    assert.equal(studio.trackToolbar.contains(studio.assistantsMenuWrap), true);
    assert.equal(studio.assistantsMenuButton.getAttribute('aria-haspopup'), 'menu');
    assert.equal(studio.assistantsMenuButton.getAttribute('aria-expanded'), 'false');
    assert.equal(studio.assistantsMenu.getAttribute('role'), 'menu');

    // ExpandedTimeline controlBar omits standalone Rough-Cut button
    const standaloneRoughCut = findAll(
      editor.expandedTimeline.controlBar,
      (n) => n.dataset?.action === 'open-rough-cut-advisor',
    );
    assert.equal(standaloneRoughCut.length, 0, 'ExpandedTimeline omits standalone Rough-Cut button');

    // Switch to Expanded Timeline and back -> trigger remains in trackToolbar with all 8 menu items
    studio.setTimelineExpanded(true);
    assert.equal(studio.trackToolbar.contains(studio.assistantsMenuWrap), true);
    assert.equal(Object.keys(studio.assistantsMenuItems).length, 8);
    studio.setTimelineExpanded(false);
    assert.equal(studio.trackToolbar.contains(studio.assistantsMenuWrap), true);

    // Keyboard navigation: ArrowDown on trigger opens menu and focuses first item
    studio.assistantsMenuButton.dispatchEvent(makeKeyEvent('ArrowDown', studio.assistantsMenuButton));
    assert.equal(studio.assistantsMenu.hidden, false);
    assert.equal(studio.assistantsMenuButton.getAttribute('aria-expanded'), 'true');
    assert.equal(document.activeElement, studio.assistantsMenuItems['rough-cut']);

    // ArrowDown moves to Cutaway / B-Roll Assistant
    studio.assistantsMenu.dispatchEvent(makeKeyEvent('ArrowDown', document.activeElement));
    assert.equal(document.activeElement, studio.assistantsMenuItems.cutaway);

    // End jumps to Checkpoint Diff (last item)
    studio.assistantsMenu.dispatchEvent(makeKeyEvent('End', document.activeElement));
    assert.equal(document.activeElement, studio.assistantsMenuItems['checkpoint-diff']);

    // Home jumps back to Rough-Cut Advisor (first item)
    studio.assistantsMenu.dispatchEvent(makeKeyEvent('Home', document.activeElement));
    assert.equal(document.activeElement, studio.assistantsMenuItems['rough-cut']);

    // ArrowUp wraps to Checkpoint Diff
    studio.assistantsMenu.dispatchEvent(makeKeyEvent('ArrowUp', document.activeElement));
    assert.equal(document.activeElement, studio.assistantsMenuItems['checkpoint-diff']);

    // Escape closes menu and restores focus to trigger button
    studio.assistantsMenu.dispatchEvent(makeKeyEvent('Escape', document.activeElement));
    assert.equal(studio.assistantsMenu.hidden, true);
    assert.equal(studio.assistantsMenuButton.getAttribute('aria-expanded'), 'false');
    assert.equal(document.activeElement, studio.assistantsMenuButton);

    // Spy on centralized launchers to verify menu clicks + Space/Enter activation invoke all 8 paths
    const calls = [];
    const origLaunchers = {
      openRoughCutAdvisor: studio.openRoughCutAdvisor,
      openCutawayAssistant: studio.openCutawayAssistant,
      openContinuitySheet: studio.openContinuitySheet,
      openJoinRepair: studio.openJoinRepair,
      openSeamInspector: studio.openSeamInspector,
      openTranscriptPanel: studio.openTranscriptPanel,
      openBeatEditControls: studio.openBeatEditControls,
      openCheckpointDiff: studio.openCheckpointDiff,
    };
    studio.openRoughCutAdvisor = () => { calls.push('rough-cut'); };
    studio.openCutawayAssistant = () => { calls.push('cutaway'); };
    studio.openContinuitySheet = () => { calls.push('continuity-sheet'); };
    studio.openJoinRepair = () => { calls.push('join-repair'); };
    studio.openSeamInspector = () => { calls.push('seam-inspector'); };
    studio.openTranscriptPanel = () => { calls.push('transcript-panel'); };
    studio.openBeatEditControls = () => { calls.push('beat-edit'); };
    studio.openCheckpointDiff = () => { calls.push('checkpoint-diff'); };

    try {
      // Activate via Enter on Rough-Cut Advisor
      studio.openAssistantsMenu({ initialFocus: 0 });
      studio.assistantsMenuItems['rough-cut'].dispatchEvent(makeKeyEvent('Enter', studio.assistantsMenuItems['rough-cut']));
      assert.equal(studio.assistantsMenu.hidden, true);

      // Activate via Space on Cutaway
      studio.openAssistantsMenu({ initialFocus: 1 });
      studio.assistantsMenuItems.cutaway.dispatchEvent(makeKeyEvent(' ', studio.assistantsMenuItems.cutaway));
      assert.equal(studio.assistantsMenu.hidden, true);

      // Activate remaining 6 via click from Expanded Timeline
      studio.setTimelineExpanded(true);
      for (const id of ['continuity-sheet', 'join-repair', 'seam-inspector', 'transcript-panel', 'beat-edit', 'checkpoint-diff']) {
        studio.openAssistantsMenu();
        studio.assistantsMenuItems[id].click();
        assert.equal(studio.assistantsMenu.hidden, true);
      }

      assert.deepEqual(calls, [
        'rough-cut',
        'cutaway',
        'continuity-sheet',
        'join-repair',
        'seam-inspector',
        'transcript-panel',
        'beat-edit',
        'checkpoint-diff',
      ]);
    } finally {
      Object.assign(studio, origLaunchers);
    }

    // Verify real panel focus launches (Join Repair, Transcript Panel, Beat-Edit Controls) exit Expanded Timeline and reveal Inspector
    studio.setTimelineExpanded(true);
    assert.equal(studio.openJoinRepair(), true);
    assert.equal(studio.isTimelineExpanded(), false);
    assert.equal(editor.activeTab, 'takes');
    assert.equal(editor.tabPanels.takes.hidden, false);
    assert.equal(editor.clipTakesEl.hidden, false);
    assert.equal(editor.continuityDetails.open, true);
    assert.equal(editor.checks.root.hidden, false);
    assert.equal(editor.checks.repairAssistant.open, true);
    assert.equal(editor.checks.repairAssistant.forceOpen, true);
    assert.equal(editor.checks.repairAssistant.root.hidden, false);
    assert.equal(editor.checks.checkButton.disabled, true);

    studio.setTimelineExpanded(true);
    assert.equal(studio.openTranscriptPanel(), true);
    assert.equal(studio.isTimelineExpanded(), false);
    assert.equal(studio.inspectorTarget.kind, 'text');

    studio.setTimelineExpanded(true);
    assert.equal(studio.openBeatEditControls(), true);
    assert.equal(studio.isTimelineExpanded(), false);
    assert.equal(studio.inspectorTarget.kind, 'audio');
  } finally {
    studio.close();
  }
});

test('openJoinRepair switches to takes tab, resets secondary video layer, and preserves forceOpen across clip switches', async () => {
  const { studio, editor } = await createStudioHarness({
    timelineJson: {
      version: 2,
      boxes: [
        { id: 'b1', frames: 73, prompt: 'Clip one', seed: 1 },
        {
          id: 'b2',
          frames: 73,
          prompt: 'Clip two',
          seed: 2,
          layers: [{ id: 'b2_layer', label: 'B', prompt: 'Cutaway B', seed: 22 }],
        },
        { id: 'b3', frames: 73, prompt: 'Clip three', seed: 3 },
      ],
    },
  });

  try {
    // Select clip 2, pick secondary video layer (which hides clipTakesEl), and stay on prompt tab
    editor.select(1);
    editor.pick('b2_layer');
    editor.setTab('prompt');
    assert.equal(editor.activeTab, 'prompt');
    assert.equal(editor.tabPanels.takes.hidden, true);
    assert.equal(editor.clipTakesEl.hidden, true);

    assert.equal(studio.openJoinRepair(), true);
    assert.equal(editor.picked, null, 'openJoinRepair resets secondary video layer selection');
    assert.equal(editor.activeTab, 'takes', 'openJoinRepair switches to takes tab');
    assert.equal(editor.tabPanels.takes.hidden, false, 'takes tab panel is visible');
    assert.equal(editor.clipTakesEl.hidden, false, 'clipTakesEl is visible');
    assert.equal(editor.continuityDetails.open, true, 'continuityDetails disclosure is open');
    assert.equal(editor.checks.root.hidden, false, 'CheckPanel root is visible');
    assert.equal(editor.checks.repairAssistant.open, true, 'JoinRepairAssistant is open');
    assert.equal(editor.checks.repairAssistant.forceOpen, true, 'JoinRepairAssistant keeps forceOpen');
    assert.equal(editor.checks.repairAssistant.root.hidden, false, 'JoinRepairAssistant root is visible');
    assert.equal(editor.checks.checkButton.disabled, true, 'Check button stays disabled when clip has no rendered video');

    // Switch to clip 3 (boxId changes) and re-launch openJoinRepair -> must stay visible
    editor.select(2);
    editor.setTab('prompt');
    assert.equal(studio.openJoinRepair(), true);
    assert.equal(editor.box().id, 'b3');
    assert.equal(editor.activeTab, 'takes');
    assert.equal(editor.tabPanels.takes.hidden, false);
    assert.equal(editor.continuityDetails.open, true);
    assert.equal(editor.checks.root.hidden, false);
    assert.equal(editor.checks.repairAssistant.forceOpen, true);
    assert.equal(editor.checks.repairAssistant.root.hidden, false);
  } finally {
    studio.close();
  }
});

test('Real openRoughCutAdvisor launches from Compact and Expanded timelines and Escape restores focus with zero leaked capture listeners', async () => {
  const { studio } = await createStudioHarness({
    timelineJson: {
      version: 2,
      boxes: [
        { id: 'b1', frames: 73, prompt: 'Opening rain alley', seed: 1 },
        { id: 'b2', frames: 73, prompt: 'Runner under archway', seed: 2 },
      ],
    },
  });

  try {
    for (const expanded of [false, true]) {
      studio.setTimelineExpanded(expanded);
      const beforeCapture = document._captureListenerCount();

      studio.openAssistantsMenu();
      studio.assistantsMenuItems['rough-cut'].click();
      assert.equal(studio.assistantsMenu.hidden, true);

      const dialog = findAll(document.body, (n) => n.tagName === 'DIALOG' && n.classList?.contains('h3crc-dialog'))[0];
      assert.ok(dialog && dialog.open, `Rough-Cut Advisor dialog opens in ${expanded ? 'Expanded' : 'Compact'} timeline`);

      // Press Escape to close modal
      document.dispatchEvent(makeKeyEvent('Escape', dialog));
      assert.equal(dialog.open, false, `Rough-Cut Advisor dialog closes on Escape (${expanded ? 'Expanded' : 'Compact'})`);
      assert.equal(
        document.activeElement,
        studio.assistantsMenuButton,
        `Escape restores focus to Assistants trigger (${expanded ? 'Expanded' : 'Compact'})`,
      );
      assert.equal(
        document._captureListenerCount(),
        beforeCapture,
        `Zero leaked capture listeners after closing Rough-Cut Advisor (${expanded ? 'Expanded' : 'Compact'})`,
      );
    }
  } finally {
    studio.close();
  }
});

test('openCheckpointDiff invalidates cache across project switches, guards stale hosts, passes snapshotKind, and surfaces errors', async () => {
  const { studio, host } = await createStudioHarness();
  try {
    const checkpointsByProject = {
      'proj-1': [{ id: 'cp-1', name: 'Project 1 Draft', kind: 'auto', boxes: 2 }],
      'proj-2': [{ id: 'cp-2', name: 'Project 2 Milestone', kind: 'manual', boxes: 2 }],
    };
    const loadedIds = [];
    let pendingResolve = null;

    host.projectStore = {
      projectId: 'proj-1',
      loadProject: async (pid) => ({ checkpoints: checkpointsByProject[pid] ?? [] }),
      loadCheckpoint: async (id) => {
        loadedIds.push(id);
        if (id === 'cp-stale') {
          return new Promise((resolve) => { pendingResolve = resolve; });
        }
        if (id === 'cp-error') {
          throw new Error('Disk read failed');
        }
        return {
          id,
          name: id === 'cp-1' ? 'Project 1 Draft' : 'Project 2 Milestone',
          kind: id === 'cp-1' ? 'auto' : 'manual',
          timeline: { version: 2, boxes: [{ id: 'b1', frames: 73, prompt: 'Old prompt', seed: 1 }] },
        };
      },
    };

    // 1. Open Checkpoint Diff on proj-1
    await studio.openCheckpointDiff();
    assert.deepEqual(loadedIds, ['cp-1']);
    let diffDialogs = findAll(document.body, (n) => n.tagName === 'DIALOG' && n.open);
    assert.ok(diffDialogs.length >= 1, 'Checkpoint Diff modal opened for proj-1');
    for (const d of diffDialogs) d.close();

    // 2. Switch to proj-2 -> must NOT reuse proj-1's cached checkpoint list
    host.projectStore.projectId = 'proj-2';
    studio.onProjectSwitched();
    await studio.openCheckpointDiff();
    assert.deepEqual(loadedIds, ['cp-1', 'cp-2'], 'openCheckpointDiff fetches fresh checkpoints for proj-2');
    diffDialogs = findAll(document.body, (n) => n.tagName === 'DIALOG' && n.open);
    assert.ok(diffDialogs.length >= 1, 'Checkpoint Diff modal opened for proj-2');
    for (const d of diffDialogs) d.close();

    // 3. Stale-host / project-switch guard during pending loadCheckpoint
    const stalePromise = studio.openCheckpointDiff({ checkpointId: 'cp-stale' });
    // Yield so import + loadCheckpoint start
    await new Promise((r) => setTimeout(r, 0));
    host.projectStore.projectId = 'proj-3';
    pendingResolve?.({
      id: 'cp-stale',
      name: 'Stale CP',
      kind: 'manual',
      timeline: { version: 2, boxes: [] },
    });
    const staleResult = await stalePromise;
    assert.equal(staleResult, null, 'Stale openCheckpointDiff aborts when project changes mid-flight');

    // 4. Error surfacing via both projectActionNote and showErrorNotice
    const surfacedErrors = [];
    const origShowError = studio.showErrorNotice.bind(studio);
    studio.showErrorNotice = (msg) => {
      surfacedErrors.push(msg);
      return origShowError(msg);
    };
    const errResult = await studio.openCheckpointDiff({ checkpointId: 'cp-error' });
    assert.equal(errResult, null);
    assert.match(studio.projectActionNote.textContent, /Disk read failed/i);
    assert.ok(surfacedErrors.some((m) => /Disk read failed/i.test(m)), 'showErrorNotice surfaces checkpoint diff error');
  } finally {
    studio.close();
  }
});

test('Assistants menu closes on openToolsMenu, setTimelineMinimized, setStoryboardActive, and restores trigger focus before running modal items', async () => {
  const { studio } = await createStudioHarness();
  try {
    // 1. openToolsMenu closes Assistants menu
    studio.toolsMenuWrap.hidden = false;
    studio.openAssistantsMenu();
    assert.equal(studio.assistantsMenu.hidden, false);
    studio.openToolsMenu();
    assert.equal(studio.assistantsMenu.hidden, true, 'openToolsMenu closes Assistants menu');
    studio.closeToolsMenu();

    // 2. setTimelineMinimized(true) closes Assistants menu
    studio.openAssistantsMenu();
    assert.equal(studio.assistantsMenu.hidden, false);
    studio.setTimelineMinimized(true);
    assert.equal(studio.assistantsMenu.hidden, true, 'setTimelineMinimized(true) closes Assistants menu');
    studio.setTimelineMinimized(false);

    // 3. setStoryboardActive(true) closes Assistants menu
    studio.openAssistantsMenu();
    assert.equal(studio.assistantsMenu.hidden, false);
    studio.setStoryboardActive(true);
    assert.equal(studio.assistantsMenu.hidden, true, 'setStoryboardActive(true) closes Assistants menu');
    studio.setStoryboardActive(false);

    // 4. Clicking an Assistants menu item restores focus to assistantsMenuButton BEFORE def.run() executes
    let activeBeforeModal = null;
    const origCutaway = studio.openCutawayAssistant;
    studio.openCutawayAssistant = () => {
      activeBeforeModal = document.activeElement;
      return null;
    };
    try {
      studio.openAssistantsMenu();
      assert.notEqual(document.activeElement, studio.assistantsMenuButton);
      studio.assistantsMenuItems.cutaway.click();
      assert.equal(activeBeforeModal, studio.assistantsMenuButton, 'Focus restored to Assistants trigger before modal opener captures activeElement');
    } finally {
      studio.openCutawayAssistant = origCutaway;
    }
  } finally {
    studio.close();
  }
});
