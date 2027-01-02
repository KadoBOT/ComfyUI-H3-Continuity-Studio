import test from 'node:test';
import assert from 'node:assert/strict';
import {installDom, findAll} from './fake_dom.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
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

