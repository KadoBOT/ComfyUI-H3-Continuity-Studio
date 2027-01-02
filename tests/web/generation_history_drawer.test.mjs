import test from 'node:test';
import assert from 'node:assert/strict';
import {installDom, findAll} from './fake_dom.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
import {Studio} from '../../web/h3c_studio.mjs';
import {
  GenerationHistoryDrawer,
  GENERATION_HISTORY_URL,
  applyReusePromptAndSeed,
  buildHistoryQueryUrl,
  classifyLoadAction,
} from '../../web/h3c_generation_history.mjs';

installDom();

function makeStudioHarness({
  sequence = 'seq_alpha',
  projectId = 'proj_1',
  boxes = null,
  readOnly = [],
  takesHandler = null,
  fetchHandler = null,
} = {}) {
  const state = model.parseState(JSON.stringify({
    version: 1,
    boxes: boxes ?? [
      {id: 'box_a', frames: 73, exact: true, prompt: 'Original prompt A', seed: 101},
      {id: 'box_b', frames: 73, exact: true, prompt: 'Original prompt B', seed: 202},
    ],
  }));
  const events = [];
  const undoSteps = [];
  const toasts = [];
  const activeTakes = [];
  let commits = 0;

  const host = {
    projectId: () => projectId,
    sequenceName: () => sequence,
    viewUrl: (ref) => `/view?filename=${ref.filename}&subfolder=${ref.subfolder}&type=${ref.type}`,
    undoStep: () => undoSteps.push(model.serialize(state)),
    showUndoToast: (msg) => toasts.push(msg),
    setActiveTake: (key, created) => activeTakes.push({key, created}),
    takes: takesHandler ?? (async () => ({ok: true, box: {takes: []}})),
  };
  const editor = {
    state,
    selected: 0,
    readOnly,
    host,
    box: () => state.boxes[editor.selected] ?? null,
    guardTrackLock: () => true,
    commit: () => { commits += 1; return true; },
  };
  host.editor = editor;

  const toggleBtn = document.createElement('button');
  toggleBtn.focus = () => { toggleBtn._focused = true; };

  const studio = {
    host,
    genHistoryToggle: toggleBtn,
  };

  const drawer = new GenerationHistoryDrawer(studio, {
    fetcher: fetchHandler ?? (async () => ({
      ok: true,
      status: 200,
      text: async () => JSON.stringify({ok: true, items: [], next_cursor: null, total: 0}),
    })),
  });
  drawer.root.addEventListener('h3c-play-take', (e) => events.push({type: 'h3c-play-take', detail: e.detail}));
  drawer.root.addEventListener('h3c-takes-changed', (e) => events.push({type: 'h3c-takes-changed', detail: e.detail}));

  return {
    state,
    host,
    editor,
    studio,
    drawer,
    toggleBtn,
    events,
    undoSteps,
    toasts,
    activeTakes,
    getCommits: () => commits,
  };
}

test('buildHistoryQueryUrl builds clip, project, and all-project scope URLs', () => {
  const clipUrl = buildHistoryQueryUrl({
    q: 'neon rain',
    scope: 'clip',
    sequence: 'seq_alpha',
    boxId: 'box_a',
    minRating: 4,
    model: 'h3_v2',
    limit: 25,
  });
  assert.ok(clipUrl.startsWith(GENERATION_HISTORY_URL + '?'));
  const clipParams = new URLSearchParams(clipUrl.split('?')[1]);
  assert.equal(clipParams.get('q'), 'neon rain');
  assert.equal(clipParams.get('sequence'), 'seq_alpha');
  assert.equal(clipParams.get('box_id'), 'box_a');
  assert.equal(clipParams.get('min_rating'), '4');
  assert.equal(clipParams.get('model'), 'h3_v2');
  assert.equal(clipParams.get('limit'), '25');

  const projUrl = buildHistoryQueryUrl({scope: 'project', projectId: 'proj_1', sequence: 'seq_alpha'});
  const projParams = new URLSearchParams(projUrl.split('?')[1]);
  assert.equal(projParams.get('project_id'), 'proj_1');
  assert.equal(projParams.get('box_id'), null);

  const allUrl = buildHistoryQueryUrl({scope: 'all', projectId: 'proj_1', sequence: 'seq_alpha', boxId: 'box_a'});
  const allParams = new URLSearchParams(allUrl.split('?')[1]);
  assert.equal(allParams.get('project_id'), null);
  assert.equal(allParams.get('sequence'), null);
  assert.equal(allParams.get('box_id'), null);
});

test('applyReusePromptAndSeed updates selected clip prompt & seed in one undoable edit and marks downstream outdated', () => {
  const h = makeStudioHarness();
  const res = applyReusePromptAndSeed(h.editor, {
    id: 'other::2026-06-01T10:00:00',
    description: 'Moonlit rooftop chase with rain streaks',
    seed: 777888,
    seed_text: '777888',
  });
  assert.equal(res.ok, true);
  assert.equal(res.noOp, false);
  assert.equal(h.state.boxes[0].prompt, 'Moonlit rooftop chase with rain streaks');
  assert.equal(h.state.boxes[0].seed, 777888);
  assert.equal(h.state.boxes[1].story_outdated, true, 'downstream clip marked outdated');
  assert.equal(h.getCommits(), 1);
  assert.equal(h.undoSteps.length, 2, 'bracketed by undoStep before and after commit');
  assert.equal(h.toasts.length, 1);
  assert.match(h.toasts[0], /Applied prompt & seed to Clip 1/);
});

test('applyReusePromptAndSeed respects read-only timelines and track locks', () => {
  const ro = makeStudioHarness({readOnly: ['future-feature-9']});
  const resRo = applyReusePromptAndSeed(ro.editor, {description: 'Blocked', seed: 123});
  assert.equal(resRo.ok, false);
  assert.equal(ro.state.boxes[0].prompt, 'Original prompt A');

  const locked = makeStudioHarness();
  locked.editor.guardTrackLock = () => false;
  const resLocked = applyReusePromptAndSeed(locked.editor, {description: 'Blocked', seed: 123});
  assert.equal(resLocked.ok, false);
  assert.equal(locked.state.boxes[0].prompt, 'Original prompt A');
});

test('drawer renders thumbnail cards, badges, search/scope filters, and Escape closes restoring focus', async () => {
  const requestedUrls = [];
  const sampleItem = {
    id: 'seq_alpha::2026-06-01T10:00:00',
    sequence: 'seq_alpha',
    project_id: 'proj_1',
    project_title: 'Neon Alley',
    box_id: 'box_a',
    kind: 'box',
    created: '2026-06-01T10:00:00',
    description: 'Golden sunset over rainy harbor',
    seed: 554433,
    seed_text: '554433',
    take_folder: 'takes/2026-06-01T10-00-00',
    thumb: {filename: '001_last.png', subfolder: 'h3_sequences/seq_alpha/takes/2026-06-01T10-00-00', type: 'output', v: '2026-06-01T10:00:00'},
    video: {filename: '001.mp4', subfolder: 'h3_sequences/seq_alpha/takes/2026-06-01T10-00-00', type: 'output', v: '2026-06-01T10:00:00'},
    models: ['minimax_h3.safetensors'],
    loras: [{name: 'cinematic.safetensors', strength: 0.7}],
    rating: 5,
    tag: 'hero',
  };
  const h = makeStudioHarness({
    fetchHandler: async (url) => {
      requestedUrls.push(url);
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({ok: true, items: [sampleItem], next_cursor: 'cur_2', total: 2}),
      };
    },
  });

  await h.drawer.open({returnFocusTo: h.toggleBtn});
  assert.equal(h.drawer.isOpen, true);
  assert.equal(h.drawer.root.hidden, false);
  assert.equal(requestedUrls.length, 1);

  const cards = findAll(h.drawer.listEl, (n) => n.className === 'h3cgh-card');
  assert.equal(cards.length, 1);
  assert.match(cards[0].textContent, /Golden sunset over rainy harbor/);
  assert.match(cards[0].textContent, /Seed 554433/);
  assert.match(cards[0].textContent, /minimax_h3\.safetensors/);
  assert.match(cards[0].textContent, /#hero/);
  assert.equal(h.drawer.footerEl.hidden, false, 'Load more visible when next_cursor present');

  const imgs = findAll(cards[0], (n) => n.tagName === 'IMG');
  assert.equal(imgs.length, 1);
  assert.match(imgs[0].src, /001_last\.png/);

  // Scope switch to clip triggers scoped fetch
  h.drawer.setScope('clip');
  await new Promise((r) => setTimeout(r, 0));
  assert.match(requestedUrls.at(-1), /box_id=box_a/);

  // Escape closes drawer and restores focus to opener
  h.drawer.root.dispatchEvent({type: 'keydown', key: 'Escape', preventDefault() {}, stopPropagation() {}});
  assert.equal(h.drawer.isOpen, false);
  assert.equal(h.drawer.root.hidden, true);
  assert.equal(h.toggleBtn._focused, true);
});

test('loadIntoSelectedClip swaps compatible same-clip take via host.takes and previews incompatible cross-clip take', async () => {
  const calls = [];
  const h = makeStudioHarness({
    takesHandler: async (action, body) => {
      calls.push({action, body});
      if (action === 'list') {
        return {
          ok: true,
          box: {
            takes: [
              {folder: 'takes/ok_take', created: '2026-06-01T10:00:00', seed: 9001, usable: true, why: ''},
              {folder: 'takes/bad_take', created: '2026-06-01T09:00:00', seed: 9002, usable: false, why: 'the box changed after this take'},
            ],
          },
        };
      }
      if (action === 'use') return {ok: true, created: body.created};
      return {ok: false};
    },
  });

  // 1. Compatible same-clip take swaps in directly via host.takes('use', ...)
  const okRes = await h.drawer.loadIntoSelectedClip({
    id: 'seq_alpha::2026-06-01T10:00:00',
    sequence: 'seq_alpha',
    box_id: 'box_a',
    kind: 'box',
    created: '2026-06-01T10:00:00',
    seed: 9001,
    take_folder: 'takes/ok_take',
    video: {filename: '001.mp4', subfolder: 'h3_sequences/seq_alpha/takes/ok_take', type: 'output'},
  });
  assert.equal(okRes.ok, true);
  assert.equal(okRes.mode, 'swap');
  assert.equal(calls.some((c) => c.action === 'use' && c.body.take === 'takes/ok_take'), true);
  assert.equal(h.state.boxes[0].seed, 9001);
  assert.equal(h.activeTakes[0]?.created, '2026-06-01T10:00:00');

  // 2. Incompatible same-clip take (box_fit rejected) does NOT call takes('use'), previews instead
  calls.length = 0;
  const badRes = await h.drawer.loadIntoSelectedClip({
    id: 'seq_alpha::2026-06-01T09:00:00',
    sequence: 'seq_alpha',
    box_id: 'box_a',
    kind: 'box',
    created: '2026-06-01T09:00:00',
    seed: 9002,
    take_folder: 'takes/bad_take',
    video: {filename: '001.mp4', subfolder: 'h3_sequences/seq_alpha/takes/bad_take', type: 'output'},
  });
  assert.equal(badRes.ok, false);
  assert.equal(badRes.mode, 'preview');
  assert.match(badRes.reason, /the box changed after this take/);
  assert.equal(calls.some((c) => c.action === 'use'), false, 'never bypasses box_fit');
  assert.equal(h.events.some((e) => e.type === 'h3c-play-take' && e.detail.historyPreview === true), true);

  // 3. Cross-project take explains why and previews in player
  h.events.length = 0;
  const crossDecision = classifyLoadAction({
    item: {sequence: 'other_proj', box_id: 'box_z', kind: 'box', take_folder: 'takes/t1'},
    currentSequence: 'seq_alpha',
    selectedBoxId: 'box_a',
  });
  assert.equal(crossDecision.mode, 'preview');
  assert.match(crossDecision.reason, /another project\/sequence/);
});

test('loadIntoSelectedClip checks guardTrackLock and dispatches h3c-takes-changing + h3c-takes-changed with boxId', async () => {
  const order = [];
  let locked = true;
  const h = makeStudioHarness({
    takesHandler: async (action, body) => {
      order.push(`takes:${action}`);
      if (action === 'list') {
        return {
          ok: true,
          box: {
            takes: [{folder: 'takes/ok_take', created: '2026-06-01T10:00:00', seed: 9001, usable: true, why: ''}],
          },
        };
      }
      if (action === 'use') return {ok: true, created: body.created};
      return {ok: false};
    },
  });
  h.editor.guardTrackLock = () => !locked;
  h.drawer.root.addEventListener('h3c-takes-changing', (e) => order.push(`event:changing:${e.detail.boxId}`));
  h.drawer.root.addEventListener('h3c-takes-changed', (e) => order.push(`event:changed:${e.detail.boxId}`));

  const item = {
    id: 'seq_alpha::2026-06-01T10:00:00',
    sequence: 'seq_alpha',
    box_id: 'box_a',
    kind: 'box',
    created: '2026-06-01T10:00:00',
    seed: 9001,
    take_folder: 'takes/ok_take',
    video: {filename: '001.mp4', subfolder: 'h3_sequences/seq_alpha/takes/ok_take', type: 'output'},
  };

  // Locked track prevents swap and falls back to preview
  const lockedRes = await h.drawer.loadIntoSelectedClip(item);
  assert.equal(lockedRes.ok, false);
  assert.equal(lockedRes.mode, 'preview');
  assert.match(lockedRes.reason, /locked/i);
  assert.equal(order.length, 0);

  // Unlocked track dispatches h3c-takes-changing before takes('use') and h3c-takes-changed after with boxId
  locked = false;
  const okRes = await h.drawer.loadIntoSelectedClip(item);
  assert.equal(okRes.ok, true);
  assert.deepEqual(order, [
    'takes:list',
    'event:changing:box_a',
    'takes:use',
    'event:changed:box_a',
  ]);
});

test('onSelectionChanged refreshes clip/project scopes and close clears history preview', async () => {
  const requestedUrls = [];
  let previewCleared = 0;
  let activeBoxId = 'box_a';
  let activeProjectId = 'proj_1';
  let activeSequence = 'seq_alpha';
  const h = makeStudioHarness({
    fetchHandler: async (url) => {
      requestedUrls.push(url);
      return {
        ok: true,
        status: 200,
        async text() {
          return JSON.stringify({ok: true, items: [], total: 0, next_cursor: null});
        },
      };
    },
  });
  h.editor.box = () => h.state.boxes.find((b) => b.id === activeBoxId) ?? h.state.boxes[0];
  h.host.projectId = () => activeProjectId;
  h.host.sequenceName = () => activeSequence;
  h.drawer.studio.clearHistoryPreview = () => { previewCleared += 1; };

  await h.drawer.open();
  await h.drawer.setScope('project');
  const countBefore = requestedUrls.length;
  // Clip change alone does not refetch project scope
  activeBoxId = 'box_b';
  h.drawer.onSelectionChanged();
  assert.equal(requestedUrls.length, countBefore);

  // Project switch DOES refetch project scope
  activeProjectId = 'proj_2';
  activeSequence = 'seq_beta';
  h.drawer.onSelectionChanged();
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(requestedUrls.length, countBefore + 1);
  assert.match(requestedUrls.at(-1), /project_id=proj_2/);

  // Close clears history preview
  h.drawer.close();
  assert.equal(previewCleared, 1);
});

test('Studio.onProjectSwitched resets genHistoryDrawer in all scope, clears cardNotes and errors, aborts pending fetch, and preserves scope', async () => {
  const sampleItem = {
    id: 'seq_alpha::2026-06-01T10:00:00',
    sequence: 'seq_alpha',
    project_id: 'proj_1',
    project_title: 'Neon Alley',
    box_id: 'box_a',
    kind: 'box',
    created: '2026-06-01T10:00:00',
    description: 'Rainy street',
    seed: 111,
    seed_text: '111',
  };
  let fetchCount = 0;
  let pendingSignal = null;
  let releasePending = null;
  const h = makeStudioHarness({
    fetchHandler: async (url, {signal} = {}) => {
      fetchCount += 1;
      if (fetchCount === 2) {
        pendingSignal = signal;
        await new Promise((resolve) => { releasePending = resolve; });
      }
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({ok: true, items: [sampleItem], next_cursor: null, total: 1}),
      };
    },
  });

  // Wire Studio stub methods expected by Studio.prototype.onProjectSwitched
  const studioStub = Object.assign(h.studio, {
    _currentProjectId: () => 'proj_2',
    _teardownTransientUi() {},
    _teardownExportUi() {},
    setScreen() {},
    pinNote: document.createElement('span'),
    projectActionNote: document.createElement('span'),
    pinMenu: document.createElement('div'),
    refreshProjectTrigger() {},
    refreshNativeStory() {},
    refreshCheckpoints() {},
    refresh() {},
    genHistoryDrawer: h.drawer,
  });

  await h.drawer.open();
  assert.equal(h.drawer.scope, 'all');
  // Create a card note and an error banner in all scope
  h.drawer._setCardNote(sampleItem.id, 'Stale project note', {warn: true});
  h.drawer.error = 'Old project error';
  h.drawer.render();
  assert.equal(h.drawer.cardNotes.size, 1);
  assert.equal(findAll(h.drawer.listEl, (n) => n.className.includes('h3cgh-card-note')).length, 1);

  // Start an in-flight history fetch (fetch #2) and debounce timer before switching projects
  h.drawer._scheduleFetch();
  const inFlight = h.drawer.fetchHistory({reset: true});
  assert.ok(pendingSignal, 'second fetch captured AbortSignal');
  assert.equal(pendingSignal.aborted, false);

  // Trigger Studio.onProjectSwitched while drawer is open in all scope
  Studio.prototype.onProjectSwitched.call(studioStub);

  // Synchronously clears cardNotes, error, debounce timer, aborts in-flight fetch, preserves scope, and starts fresh fetch
  assert.equal(pendingSignal.aborted, true, 'pending fetch aborted on project switch');
  assert.equal(h.drawer._debounceTimer, null, 'debounce timer cleared');
  assert.equal(h.drawer.scope, 'all', 'user scope preserved across project switch');
  assert.equal(h.drawer.cardNotes.size, 0, 'cardNotes cleared in all scope');
  assert.equal(h.drawer.error, '', 'error cleared on project switch');
  assert.equal(findAll(h.drawer.listEl, (n) => n.className.includes('h3cgh-card-note')).length, 0);
  assert.equal(fetchCount, 3, 'open drawer refreshes cleanly for new project context');

  releasePending();
  await inFlight;
  await new Promise((r) => setTimeout(r, 0));

  // Switch projects again while drawer is closed -> resets without fetching
  h.drawer.close();
  h.drawer._setCardNote(sampleItem.id, 'Another stale note', {warn: false});
  const countBeforeClosedSwitch = fetchCount;
  Studio.prototype.onProjectSwitched.call(studioStub);
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(h.drawer.cardNotes.size, 0);
  assert.equal(fetchCount, countBeforeClosedSwitch, 'closed drawer skips network fetch on project switch');
});

test('loadIntoSelectedClip locks concurrent swaps, disables Load buttons with aria-busy, keeps Reuse enabled, and restores state in finally', async () => {
  const itemA = {
    id: 'seq_alpha::take_a',
    sequence: 'seq_alpha',
    box_id: 'box_a',
    kind: 'box',
    created: '2026-06-01T10:00:00',
    description: 'Prompt A',
    seed: 9001,
    take_folder: 'takes/take_a',
    video: {filename: '001.mp4', subfolder: 'h3_sequences/seq_alpha/takes/take_a', type: 'output'},
  };
  const itemB = {
    id: 'seq_alpha::take_b',
    sequence: 'seq_alpha',
    box_id: 'box_a',
    kind: 'box',
    created: '2026-06-01T11:00:00',
    description: 'Prompt B',
    seed: 9002,
    take_folder: 'takes/take_b',
    video: {filename: '002.mp4', subfolder: 'h3_sequences/seq_alpha/takes/take_b', type: 'output'},
  };

  let releaseList = null;
  let releaseUse = null;
  let shouldThrow = false;
  const calls = [];
  const h = makeStudioHarness({
    fetchHandler: async () => ({
      ok: true,
      status: 200,
      text: async () => JSON.stringify({ok: true, items: [itemA, itemB], next_cursor: null, total: 2}),
    }),
    takesHandler: async (action, body) => {
      calls.push({action, body});
      if (shouldThrow) throw new Error('Simulated network failure');
      if (action === 'list') {
        await new Promise((resolve) => { releaseList = resolve; });
        return {
          ok: true,
          box: {
            takes: [
              {folder: 'takes/take_a', created: itemA.created, seed: 9001, usable: true, why: ''},
              {folder: 'takes/take_b', created: itemB.created, seed: 9002, usable: true, why: ''},
            ],
          },
        };
      }
      if (action === 'use') {
        await new Promise((resolve) => { releaseUse = resolve; });
        return {ok: true, created: body.created};
      }
      return {ok: false};
    },
  });

  await h.drawer.open();

  // Start first swap
  const p1 = h.drawer.loadIntoSelectedClip(itemA);
  // Immediately start overlapping second swap
  const p2 = h.drawer.loadIntoSelectedClip(itemB);
  const res2 = await p2;
  assert.equal(res2.ok, false);
  assert.equal(res2.mode, 'busy');

  // Verify Load buttons are disabled, active button shows busy state, and Reuse buttons remain enabled
  const loadBtnsDuring = findAll(h.drawer.listEl, (n) => n.tagName === 'BUTTON' && n.dataset.action === 'load');
  const reuseBtnsDuring = findAll(h.drawer.listEl, (n) => n.tagName === 'BUTTON' && n.dataset.action === 'reuse');
  assert.equal(loadBtnsDuring.length, 2);
  assert.equal(loadBtnsDuring[0].disabled, true);
  assert.equal(loadBtnsDuring[1].disabled, true);
  assert.equal(loadBtnsDuring[0].getAttribute('aria-busy'), 'true');
  assert.equal(loadBtnsDuring[0].textContent, 'Loading take…');
  assert.equal(loadBtnsDuring[1].getAttribute('aria-busy'), null);
  assert.equal(loadBtnsDuring[1].textContent, 'Load into Selected Clip');
  assert.equal(reuseBtnsDuring.every((b) => b.disabled === false), true, 'Reuse Prompt & Seed remains enabled');

  // Complete list then use
  releaseList();
  await new Promise((r) => setTimeout(r, 0));
  releaseUse();
  const res1 = await p1;
  assert.equal(res1.ok, true);
  assert.equal(res1.mode, 'swap');
  assert.equal(calls.filter((c) => c.action === 'list').length, 1);
  assert.equal(calls.filter((c) => c.action === 'use').length, 1);

  // Verify buttons are restored after completion
  const loadBtnsAfter = findAll(h.drawer.listEl, (n) => n.tagName === 'BUTTON' && n.dataset.action === 'load');
  assert.equal(loadBtnsAfter.every((b) => b.disabled === false), true);
  assert.equal(loadBtnsAfter.every((b) => b.getAttribute('aria-busy') === null), true);
  assert.equal(loadBtnsAfter.every((b) => b.textContent === 'Load into Selected Clip'), true);

  // Verify finally restores busy state even when host.takes throws
  shouldThrow = true;
  await assert.rejects(() => h.drawer.loadIntoSelectedClip(itemA), /Simulated network failure/);
  assert.equal(h.drawer._swapping, false);
  const loadBtnsAfterErr = findAll(h.drawer.listEl, (n) => n.tagName === 'BUTTON' && n.dataset.action === 'load');
  assert.equal(loadBtnsAfterErr.every((b) => b.disabled === false), true);
});

test('mid-flight project switch or clip change cancels stale loadIntoSelectedClip completions without mutating timeline or cardNotes', async () => {
  const item = {
    id: 'seq_alpha::take_stale',
    sequence: 'seq_alpha',
    box_id: 'box_a',
    kind: 'box',
    created: '2026-06-01T10:00:00',
    seed: 7777,
    take_folder: 'takes/take_stale',
    video: {filename: '001.mp4', subfolder: 'h3_sequences/seq_alpha/takes/take_stale', type: 'output'},
  };

  // Case 1: project switch during takes('list') skips takes('use') completely
  let releaseList = null;
  let releaseUse = null;
  const calls = [];
  const h1 = makeStudioHarness({
    takesHandler: async (action) => {
      calls.push(action);
      if (action === 'list') {
        await new Promise((resolve) => { releaseList = resolve; });
        return {ok: true, box: {takes: [{folder: 'takes/take_stale', created: item.created, seed: 7777, usable: true}]}};
      }
      if (action === 'use') {
        await new Promise((resolve) => { releaseUse = resolve; });
        return {ok: true, created: item.created};
      }
      return {ok: false};
    },
  });

  const pList = h1.drawer.loadIntoSelectedClip(item);
  h1.drawer.resetForProject();
  releaseList();
  const resList = await pList;
  assert.equal(resList.ok, false);
  assert.equal(resList.mode, 'cancelled');
  assert.deepEqual(calls, ['list'], 'takes(use) is never called after mid-flight project switch');
  assert.equal(h1.state.boxes[0].seed, 101, 'timeline seed unchanged');
  assert.equal(h1.drawer.cardNotes.size, 0, 'no stale cardNote added');
  assert.equal(h1.getCommits(), 0);

  // Case 2: project switch during takes('use') ignores completion and leaves new project untouched
  calls.length = 0;
  releaseList = null;
  releaseUse = null;
  const pUse = h1.drawer.loadIntoSelectedClip(item);
  releaseList();
  await new Promise((r) => setTimeout(r, 0));
  assert.deepEqual(calls, ['list', 'use']);
  h1.drawer.resetForProject();
  releaseUse();
  const resUse = await pUse;
  assert.equal(resUse.ok, false);
  assert.equal(resUse.mode, 'cancelled');
  assert.equal(h1.state.boxes[0].seed, 101, 'stale takes(use) completion does not mutate timeline');
  assert.equal(h1.activeTakes.length, 0, 'stale takes(use) does not setActiveTake');
  assert.equal(h1.drawer.cardNotes.size, 0, 'stale takes(use) does not write cardNotes');
  assert.equal(h1.getCommits(), 0);

  // Case 3: selected clip changes mid-flight during takes('list')
  calls.length = 0;
  releaseList = null;
  const pClip = h1.drawer.loadIntoSelectedClip(item);
  h1.editor.selected = 1; // switch from box_a to box_b
  releaseList();
  const resClip = await pClip;
  assert.equal(resClip.ok, false);
  assert.equal(resClip.mode, 'cancelled');
  assert.deepEqual(calls, ['list']);
  assert.equal(h1.drawer._swapping, false, 'busy flag cleared after clip-change cancellation');
});

test('failed fetchHistory renders inline Retry buttons in status banner and empty state, disables while loading, and re-fetches on click', async () => {
  let attempt = 0;
  let releaseRetryFetch = null;
  const recoveredItem = {
    id: 'seq_alpha::recovered',
    sequence: 'seq_alpha',
    project_id: 'proj_1',
    project_title: 'Recovered Project',
    box_id: 'box_a',
    kind: 'box',
    created: '2026-06-02T12:00:00',
    description: 'Recovered prompt',
    seed: 4242,
    seed_text: '4242',
  };

  const h = makeStudioHarness({
    fetchHandler: async () => {
      attempt += 1;
      if (attempt === 1) {
        return {
          ok: false,
          status: 500,
          text: async () => JSON.stringify({ok: false, error: 'Database unavailable'}),
        };
      }
      await new Promise((resolve) => { releaseRetryFetch = resolve; });
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({ok: true, items: [recoveredItem], next_cursor: null, total: 1}),
      };
    },
  });

  await h.drawer.open();
  assert.equal(attempt, 1);
  assert.equal(h.drawer.statusEl.hidden, false);
  assert.match(h.drawer.statusEl.className, /is-error/);
  assert.match(h.drawer.statusEl.textContent, /Database unavailable/);

  const statusRetryBtns = findAll(h.drawer.statusEl, (n) => n.tagName === 'BUTTON' && n.dataset.action === 'retry');
  const emptyRetryBtns = findAll(h.drawer.listEl, (n) => n.tagName === 'BUTTON' && n.dataset.action === 'retry');
  assert.equal(statusRetryBtns.length, 1, 'status error banner includes inline Retry button');
  assert.equal(emptyRetryBtns.length, 1, 'empty error state includes inline Retry button');
  assert.equal(statusRetryBtns[0].disabled, false);
  assert.equal(emptyRetryBtns[0].disabled, false);

  // Clicking empty-state Retry starts a fresh fetch and disables Retry while loading
  emptyRetryBtns[0].click();
  assert.equal(attempt, 2);
  assert.equal(h.drawer.loading, true);
  assert.equal(emptyRetryBtns[0].disabled, true, 'Retry button disabled while loading');

  // Complete retry fetch -> error clears and cards render
  releaseRetryFetch();
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(h.drawer.loading, false);
  assert.equal(h.drawer.error, '');
  assert.equal(h.drawer.statusEl.hidden, true);
  const cards = findAll(h.drawer.listEl, (n) => n.className === 'h3cgh-card');
  assert.equal(cards.length, 1);
  assert.match(cards[0].textContent, /Recovered prompt/);
});


