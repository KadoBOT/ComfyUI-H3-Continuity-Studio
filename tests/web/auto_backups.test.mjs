import test from 'node:test';
import assert from 'node:assert/strict';

import {installDom, findAll} from './fake_dom.mjs';

installDom();
const origCreateElement = globalThis.document.createElement.bind(globalThis.document);
globalThis.document.createElement = (tag) => {
  const node = origCreateElement(tag);
  node.setCustomValidity ??= () => {};
  node.validity ??= {valid: true};
  node.closest ??= () => null;
  node.querySelector ??= () => null;
  node.querySelectorAll ??= () => [];
  node.click = () => node.dispatchEvent({type: 'click', target: node, currentTarget: node, preventDefault() {}, stopPropagation() {}});
  node.showModal ??= () => { node.open = true; };
  node.close ??= () => {
    if (!node.open) return;
    node.open = false;
    node.dispatchEvent?.({type: 'close', target: node});
  };
  if (node.style) {
    node.style.removeProperty ??= (k) => { delete node.style[k]; };
    node.style.setProperty ??= (k, v) => { node.style[k] = String(v); };
  }
  return node;
};
globalThis.matchMedia ??= () => ({matches: false, addEventListener() {}, removeEventListener() {}});
globalThis.MutationObserver ??= class { observe() {} disconnect() {} takeRecords() { return []; } };
globalThis.ResizeObserver ??= class { observe() {} disconnect() {} unobserve() {} };
globalThis.document.addEventListener ??= () => {};
globalThis.document.removeEventListener ??= () => {};
globalThis.innerWidth ??= 1440;
globalThis.innerHeight ??= 900;
globalThis.window ??= {
  addEventListener() {},
  removeEventListener() {},
  matchMedia: globalThis.matchMedia,
  innerWidth: 1440,
  innerHeight: 900,
};
globalThis.window.matchMedia ??= globalThis.matchMedia;
globalThis.window.addEventListener ??= () => {};
globalThis.window.removeEventListener ??= () => {};
const {ProjectStoreClient, DEFAULT_BACKUP_SETTINGS, normalizeBackupSettings} = await import('../../web/h3c_project_store.mjs');
const {Studio} = await import('../../web/h3c_studio.mjs');
const {TimelineEditor} = await import('../../web/h3c_timeline_editor.mjs');
const {openCheckpointDiffModal} = await import('../../web/h3c_checkpoint_diff.mjs');
const {parseState, serialize} = await import('../../web/h3c_timeline_model.mjs');

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const flushAsync = async () => {
  await sleep(25);
  for (let i = 0; i < 10; i++) await Promise.resolve();
};

function jsonResp(data, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: {get: () => 'application/json'},
    async json() { return data; },
    async text() { return JSON.stringify(data); },
  };
}

test('ProjectStoreClient dirty-tracking auto-backup timer saves after edit, stays idle when clean, and switches projects safely', async () => {
  const requests = [];
  let rev = 1;
  const client = new ProjectStoreClient({
    debounceMs: 10,
    fetchImpl: async (url, init = {}) => {
      const body = init.body ? JSON.parse(init.body) : null;
      requests.push({url, method: init.method || 'GET', body});
      if (url.endsWith('/save')) {
        rev += 1;
        return jsonResp({ok: true, revision: rev, project: {id: 'proj_a', revision: rev, timeline: body?.timeline ?? {}}});
      }
      if (url.endsWith('/checkpoints')) {
        return jsonResp({
          checkpoint: {
            id: `cp_${requests.length}`,
            name: body?.name || 'Auto backup',
            kind: body?.kind || 'manual',
            sequence: body?.sequence || 'seq_a',
            timeline: body?.timeline || {},
            created: '2026-12-30T20:00:00Z',
          },
          skipped: false,
        });
      }
      return jsonResp({ok: true});
    },
  });

  const created = [];
  client.bind('proj_a', 1);
  client.configureAutoBackup({
    enabled: true,
    intervalMs: 45,
    getPayload: () => ({sequence: 'seq_a', timeline: {boxes: [{id: 'b1', prompt: 'edited'}]}}),
    onBackupCreated: (res) => created.push(res),
  });

  // Idle unmodified project creates no automatic backup.
  await sleep(75);
  assert.equal(requests.filter((r) => r.url.endsWith('/checkpoints')).length, 0);

  // Trigger an edit via scheduleSave; after debounce + interval, an auto checkpoint is created.
  await client.scheduleSave({sequence: 'seq_a', timeline: {boxes: [{id: 'b1', prompt: 'edited'}]}});
  await sleep(85);
  const autoReqs = requests.filter((r) => r.url.endsWith('/checkpoints'));
  assert.equal(autoReqs.length, 1);
  assert.equal(autoReqs[0].body.kind, 'auto');
  assert.equal(created.length, 1);

  // Once clean, waiting another interval creates no redundant backup.
  await sleep(85);
  assert.equal(requests.filter((r) => r.url.endsWith('/checkpoints')).length, 1);

  // Switching projects cancels any pending auto backup for the old project.
  client.scheduleSave({sequence: 'seq_a', timeline: {boxes: [{id: 'b1', prompt: 'second edit'}]}});
  client.bind('proj_b', 1);
  await sleep(85);
  assert.equal(requests.filter((r) => r.url.endsWith('/checkpoints')).length, 1);

  client.dispose();
});

test('ProjectStoreClient auto-backup failures log a warning and never interrupt live scheduleSave', async () => {
  const warnings = [];
  const origWarn = console.warn;
  console.warn = (...args) => warnings.push(args.join(' '));
  let rev = 1;
  try {
    const client = new ProjectStoreClient({
      debounceMs: 10,
      fetchImpl: async (url, init = {}) => {
        if (url.endsWith('/save')) {
          rev += 1;
          return jsonResp({ok: true, revision: rev});
        }
        if (url.endsWith('/checkpoints')) {
          return jsonResp({error: 'disk busy'}, 500);
        }
        return jsonResp({ok: true});
      },
    });
    const errors = [];
    client.bind('proj_err', 1);
    client.configureAutoBackup({
      enabled: true,
      intervalMs: 35,
      onBackupError: (err) => errors.push(err),
    });

    const saveRes1 = await client.scheduleSave({sequence: 's1', timeline: {boxes: []}});
    assert.equal(saveRes1.revision, 2);
    await sleep(70);
    assert.ok(warnings.length >= 1, 'Expected non-blocking console.warn on auto-backup failure');
    assert.ok(errors.length >= 1, 'Expected onBackupError callback');

    // Subsequent live saves still succeed normally.
    const saveRes2 = await client.scheduleSave({sequence: 's1', timeline: {boxes: [{id: 'b1'}]}});
    assert.equal(saveRes2.revision, 3);
    client.dispose();
  } finally {
    console.warn = origWarn;
  }
});

test('ProjectStoreClient getBackupSettings and updateBackupSettings hit /h3c/projects/backup-settings', async () => {
  const calls = [];
  const client = new ProjectStoreClient({
    fetchImpl: async (url, init = {}) => {
      const body = init.body ? JSON.parse(init.body) : null;
      calls.push({url, method: init.method || 'GET', body});
      if ((init.method || 'GET') === 'GET') {
        return jsonResp({ok: true, settings: {enabled: true, interval_minutes: 5, max_auto_backups: 10, pre_destructive_enabled: true}});
      }
      return jsonResp({ok: true, settings: {...DEFAULT_BACKUP_SETTINGS, ...body}});
    },
  });

  const fetched = await client.getBackupSettings();
  assert.deepEqual(fetched, {enabled: true, interval_minutes: 5, max_auto_backups: 10, pre_destructive_enabled: true});
  const updated = await client.updateBackupSettings({interval_minutes: 2, max_auto_backups: 20, pre_destructive_enabled: false});
  assert.equal(updated.interval_minutes, 2);
  assert.equal(updated.max_auto_backups, 20);
  assert.equal(updated.pre_destructive_enabled, false);
  assert.equal(client.isPreDestructiveEnabled(), false);
  assert.equal(calls[0].url, '/h3c/projects/backup-settings');
  assert.equal(calls[1].url, '/h3c/projects/backup-settings');
  assert.equal(calls[1].method, 'POST');
  assert.equal(normalizeBackupSettings({interval_minutes: 999, max_auto_backups: 0}).interval_minutes, 120);
  assert.equal(normalizeBackupSettings({interval_minutes: 999, max_auto_backups: 0}).max_auto_backups, 1);
  client.dispose();
});

test('TimelineEditor saves pre_destructive snapshots before bulk delete, multi-layer delete, and flattenClip', async () => {
  const savedCheckpoints = [];
  let preDestructiveEnabled = true;
  const projectStore = {
    projectId: 'proj_ed',
    isPreDestructiveEnabled: () => preDestructiveEnabled,
    saveSafetyCheckpoint: async (name, payload) => {
      if (!preDestructiveEnabled) return null;
      savedCheckpoints.push({name, ...payload, kind: 'pre_destructive'});
      return {checkpoint: {id: `cp_${savedCheckpoints.length}`, name, kind: 'pre_destructive'}};
    },
  };
  let rawTimeline = JSON.stringify({
    boxes: [
      {id: 'b1', prompt: 'Clip 1', frames: 65, seed: 1, layers: [{id: 'l1', prompt: 'Layer 1'}]},
      {id: 'b2', prompt: 'Clip 2', frames: 65, seed: 2},
      {id: 'b3', prompt: 'Clip 3', frames: 65, seed: 3},
      {id: 'b4', prompt: 'Clip 4', frames: 65, seed: 4},
    ],
  });
  const host = {
    projectStore,
    sequenceName: () => 'seq_ed',
    context: () => 39,
    connected: () => ({images: [], audios: []}),
    images: () => [],
    audio: () => [],
    read: () => rawTimeline,
    write: (text) => { rawTimeline = text; },
    changed: () => {},
    refresh: () => {},
    undoStep: () => {},
    showUndoToast: () => {},
    flatten: async () => ({ok: true, mode: 'instant', frames: 65}),
  };

  const editor = new TimelineEditor(host);
  editor.load();

  // 1. Single single-layer clip delete -> synchronous, no safety checkpoint.
  editor.selected = 3;
  editor.selectedIds = new Set(['b4']);
  const singleRes = editor.deleteSelected();
  assert.equal(singleRes, true);
  assert.equal(savedCheckpoints.length, 0);

  // 2. Bulk delete (2 clips) -> awaits pre_destructive safety checkpoint with pre-deletion timeline (3 boxes).
  editor.selected = 1;
  editor.selectedIds = new Set(['b2', 'b3']);
  assert.equal(await editor.deleteSelected(), true);
  assert.equal(savedCheckpoints.length, 1);
  assert.equal(savedCheckpoints[0].kind, 'pre_destructive');
  assert.match(savedCheckpoints[0].name, /Before delete 2 clips/);
  assert.equal(JSON.parse(savedCheckpoints[0].timeline).boxes.length, 3);

  // 3. Flatten clip -> pre_destructive safety checkpoint before flatten.
  editor.selected = 0;
  editor.selectedIds = new Set(['b1']);
  const flatRes = await editor.flattenClip(0);
  assert.equal(flatRes?.ok, true);
  assert.equal(savedCheckpoints.length, 2);
  assert.equal(savedCheckpoints[1].kind, 'pre_destructive');
  assert.match(savedCheckpoints[1].name, /Before flatten Clip 1/);

  // 4. Multi-layer single clip delete -> awaits pre_destructive safety checkpoint.
  editor.state.boxes[0].layers = [{id: 'l1', prompt: 'Layer 1'}];
  editor.state.boxes.push({id: 'b5', prompt: 'Extra', frames: 65, seed: 5});
  editor.selected = 0;
  editor.selectedIds = new Set(['b1']);
  assert.equal(await editor.deleteSelected(), true);
  assert.equal(savedCheckpoints.length, 3);
  assert.equal(savedCheckpoints[2].kind, 'pre_destructive');
  assert.match(savedCheckpoints[2].name, /Before delete Clip 1/);

  // 5. When pre_destructive_enabled is false, no safety snapshot is created and delete stays synchronous.
  preDestructiveEnabled = false;
  editor.state.boxes.push({id: 'b6', prompt: 'Extra 2', frames: 65, seed: 6});
  editor.selected = 0;
  editor.selectedIds = new Set(['b5', 'b6']);
  assert.equal(editor.deleteSelected(), true);
  await editor.flattenClip(0);
  assert.equal(savedCheckpoints.length, 3);
});

test('TimelineEditor.deleteSelected persists deferred safety checkpoint before committing, preserves selection/project binding, and surfaces failures', async () => {
  const checkpointReqs = [];
  const makeDeferred = () => {
    let resolve;
    let reject;
    const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
    return {promise, resolve, reject};
  };

  const client = new ProjectStoreClient({
    fetchImpl: async (url, init = {}) => {
      const body = init.body ? JSON.parse(init.body) : null;
      if (url.endsWith('/checkpoints')) {
        const deferred = makeDeferred();
        checkpointReqs.push({url, method: init.method || 'GET', body, deferred});
        return deferred.promise;
      }
      return jsonResp({ok: true});
    },
  });
  client.bind('proj_a', 1);

  let currentSeq = 'seq_a';
  let rawTimeline = JSON.stringify({
    boxes: [
      {id: 'a1', prompt: 'A1', frames: 65, seed: 1, layers: [{id: 'l1', prompt: 'Layer 1'}]},
      {id: 'a2', prompt: 'A2', frames: 65, seed: 2},
      {id: 'a3', prompt: 'A3', frames: 65, seed: 3},
      {id: 'a4', prompt: 'A4', frames: 65, seed: 4},
    ],
  });
  let writeCount = 0;
  let changedCount = 0;
  const errorNotices = [];
  const host = {
    projectStore: client,
    sequenceName: () => currentSeq,
    context: () => 39,
    connected: () => ({images: [], audios: []}),
    images: () => [],
    audio: () => [],
    read: () => rawTimeline,
    write: (text) => { writeCount += 1; rawTimeline = text; },
    changed: () => { changedCount += 1; },
    refresh: () => {},
    undoStep: () => {},
    showUndoToast: () => {},
    showErrorNotice: (msg) => { errorNotices.push(msg); },
  };

  const editor = new TimelineEditor(host);
  editor.load();
  writeCount = 0;
  changedCount = 0;

  // 1. Bulk delete with deferred checkpoint response: delete must NOT commit before checkpoint resolves,
  // and must preserve the originally captured selection even if selection changes while awaiting.
  editor.selected = 1;
  editor.selectedIds = new Set(['a2', 'a3']);
  const bulkPromise = editor.deleteSelected();
  assert.equal(typeof bulkPromise?.then, 'function', 'Enabled bulk delete should return a Promise');
  assert.equal(checkpointReqs.length, 1);
  assert.equal(checkpointReqs[0].url, '/h3c/projects/proj_a/checkpoints');
  assert.equal(checkpointReqs[0].body.kind, 'pre_destructive');
  assert.equal(checkpointReqs[0].body.sequence, 'seq_a');
  assert.deepEqual(
    JSON.parse(checkpointReqs[0].body.timeline).boxes.map((b) => b.id),
    ['a1', 'a2', 'a3', 'a4'],
  );

  // Before the checkpoint response arrives, the delete has not been committed.
  assert.deepEqual(editor.state.boxes.map((b) => b.id), ['a1', 'a2', 'a3', 'a4']);
  assert.equal(writeCount, 0);
  assert.equal(changedCount, 0);

  // Re-entrant delete while checkpoint is in flight is ignored without issuing a duplicate POST.
  assert.equal(editor.deleteSelected(), false);
  assert.equal(checkpointReqs.length, 1);

  // User changes selection while checkpoint write is delayed; originally targeted clips must still be deleted.
  editor.selected = 0;
  editor.selectedIds = new Set(['a1']);

  checkpointReqs[0].deferred.resolve(jsonResp({
    checkpoint: {id: 'cp_bulk_1', name: checkpointReqs[0].body.name, kind: 'pre_destructive'},
    skipped: false,
  }));
  assert.equal(await bulkPromise, true);
  assert.deepEqual(editor.state.boxes.map((b) => b.id), ['a1', 'a4']);
  assert.deepEqual(JSON.parse(rawTimeline).boxes.map((b) => b.id), ['a1', 'a4']);
  assert.equal(writeCount, 1);
  assert.equal(changedCount, 1);

  // 2. In-place authoring edit on the same bound timeline while checkpoint POST awaits:
  // editRevision / serialized state changes even though editor.state object identity is unchanged,
  // so delete must abort gracefully and preserve the newly authored clip state.
  editor.selected = 0;
  editor.selectedIds = new Set(['a1']); // multi-layer clip
  const stateBeforeInPlaceEdit = editor.state;
  const revBeforeInPlaceEdit = editor.editRevision;
  const inPlaceEditPromise = editor.deleteSelected();
  assert.equal(typeof inPlaceEditPromise?.then, 'function');
  assert.equal(checkpointReqs.length, 2);
  assert.equal(checkpointReqs[1].url, '/h3c/projects/proj_a/checkpoints');
  assert.equal(JSON.parse(checkpointReqs[1].body.timeline).boxes[0].color, undefined);

  assert.equal(editor.setClipsColor([0], '#3B82F6'), true);
  assert.equal(editor.state, stateBeforeInPlaceEdit, 'setClipsColor mutates editor.state in place');
  assert.ok(editor.editRevision > revBeforeInPlaceEdit, 'setClipsColor increments editRevision');
  assert.equal(editor.state.boxes[0].color, '#3B82F6');
  const writesAfterInPlaceEdit = writeCount;

  checkpointReqs[1].deferred.resolve(jsonResp({
    checkpoint: {id: 'cp_stale_1', name: checkpointReqs[1].body.name, kind: 'pre_destructive'},
    skipped: false,
  }));
  assert.equal(await inPlaceEditPromise, false);
  assert.deepEqual(editor.state.boxes.map((b) => b.id), ['a1', 'a4']);
  assert.equal(editor.state.boxes[0].color, '#3B82F6');
  assert.equal(JSON.parse(rawTimeline).boxes[0].color, '#3B82F6');
  assert.equal(writeCount, writesAfterInPlaceEdit, 'Stale checkpoint must not commit deletion after in-place edit');
  assert.equal(errorNotices.length, 0, 'Graceful abort on timeline edit should not emit an error notice');
  assert.match(editor.followNote, /Timeline changed while saving safety checkpoint/i);

  // 3. Snapshot failure: when checkpoint POST fails, clips are NOT deleted and the error is surfaced.
  const origWarn = console.warn;
  const warnings = [];
  console.warn = (...args) => warnings.push(args.join(' '));
  try {
    editor.selected = 0;
    editor.selectedIds = new Set(['a1']); // multi-layer clip
    const failPromise = editor.deleteSelected();
    assert.equal(typeof failPromise?.then, 'function');
    assert.equal(checkpointReqs.length, 3);
    assert.equal(checkpointReqs[2].url, '/h3c/projects/proj_a/checkpoints');
    assert.deepEqual(editor.state.boxes.map((b) => b.id), ['a1', 'a4']);

    checkpointReqs[2].deferred.resolve(jsonResp({error: 'disk full'}, 500));
    assert.equal(await failPromise, false);
    assert.deepEqual(editor.state.boxes.map((b) => b.id), ['a1', 'a4']);
    assert.equal(writeCount, writesAfterInPlaceEdit, 'Failed safety checkpoint must not commit deletion');
    assert.match(editor.followNote, /Safety checkpoint failed/i);
    assert.match(editor.followNote, /disk full/i);
    assert.match(editor.hintEl.textContent, /disk full/i);
    assert.equal(errorNotices.length, 1);
    assert.match(errorNotices[0], /disk full/i);
    assert.ok(warnings.length >= 1);
  } finally {
    console.warn = origWarn;
  }

  // 4. Project switch while checkpoint write is delayed: snapshot targets proj_a with proj_a's timeline,
  // and resolving it MUST NOT delete clips from proj_b.
  editor.selected = 0;
  editor.selectedIds = new Set(['a1']); // multi-layer clip in proj_a
  const switchPromise = editor.deleteSelected();
  assert.equal(typeof switchPromise?.then, 'function');
  assert.equal(checkpointReqs.length, 4);
  assert.equal(checkpointReqs[3].url, '/h3c/projects/proj_a/checkpoints');
  assert.equal(checkpointReqs[3].body.sequence, 'seq_a');
  assert.deepEqual(
    JSON.parse(checkpointReqs[3].body.timeline).boxes.map((b) => b.id),
    ['a1', 'a4'],
  );

  // Switch to proj_b before proj_a's checkpoint resolves (even with a colliding clip id 'a1').
  client.bind('proj_b', 1);
  currentSeq = 'seq_b';
  rawTimeline = JSON.stringify({
    boxes: [
      {id: 'a1', prompt: 'Project B Clip 1', frames: 65, seed: 10},
      {id: 'b2', prompt: 'Project B Clip 2', frames: 65, seed: 11},
    ],
  });
  editor.load();
  const writesAfterSwitch = writeCount;

  checkpointReqs[3].deferred.resolve(jsonResp({
    checkpoint: {id: 'cp_switch_1', name: checkpointReqs[3].body.name, kind: 'pre_destructive'},
    skipped: false,
  }));
  assert.equal(await switchPromise, false);
  assert.deepEqual(editor.state.boxes.map((b) => b.id), ['a1', 'b2']);
  assert.equal(writeCount, writesAfterSwitch, 'Delayed proj_a checkpoint must not commit delete on proj_b');

  // 5. Ordinary single-layer delete on proj_b remains synchronous and creates no checkpoint.
  editor.selected = 1;
  editor.selectedIds = new Set(['b2']);
  const syncSingle = editor.deleteSelected();
  assert.equal(syncSingle, true);
  assert.equal(checkpointReqs.length, 4);
  assert.deepEqual(editor.state.boxes.map((b) => b.id), ['a1']);

  client.dispose();
});

test('Studio renders Manual/Auto/Safety badges, filters checkpoints, persists backup settings, and shows kind in Checkpoint Visual Diff', async () => {
  const updatedSettingsCalls = [];
  const savedLocalCheckpoints = [];
  const checkpoints = [
    {id: 'cp_m', name: 'Final Cut', kind: 'manual', boxes: 2, created: '2026-12-30T19:00:00Z'},
    {id: 'cp_a', name: 'Auto backup 19:05', kind: 'auto', boxes: 2, created: '2026-12-30T19:05:00Z'},
    {id: 'cp_s', name: 'Before flatten Clip 1', kind: 'pre_destructive', boxes: 2, created: '2026-12-30T19:10:00Z'},
  ];
  const tl = parseState(JSON.stringify({boxes: [{id: 'b1', prompt: 'Shot 1', frames: 65, seed: 1}]}));
  const host = {
    title: () => 'Test Project',
    sequenceName: () => 'seq_ui',
    projectPayload: () => ({title: 'Test Project', sequence: 'seq_ui', timeline: JSON.parse(serialize(tl))}),
    editor: {
      state: tl,
      context: () => 39,
      readOnly: [],
      commit: () => {},
      renderTrack: () => {},
      inspectClip: () => {},
      root: document.createElement('div'),
    },
    saved: {flush: async () => {}, cancelPending: () => {}},
    applyLoadedProject: () => {},
    projectStore: {
      projectId: 'proj_ui',
      getCachedBackupSettings: () => ({enabled: true, interval_minutes: 5, max_auto_backups: 10, pre_destructive_enabled: true}),
      getBackupSettings: async () => ({enabled: true, interval_minutes: 3, max_auto_backups: 15, pre_destructive_enabled: true}),
      updateBackupSettings: async (updates) => {
        updatedSettingsCalls.push(updates);
        return updates;
      },
      loadCheckpoint: async (cid) => {
        const found = checkpoints.find((c) => c.id === cid);
        return found ? {...found, timeline: JSON.parse(serialize(tl)), active_takes: {}} : null;
      },
      saveCheckpoint: async (name, payload) => {
        savedLocalCheckpoints.push({name, ...payload});
        return {checkpoint: {id: 'cp_safety', name, kind: payload.kind}};
      },
      restoreCheckpoint: async () => ({ok: true}),
      deleteCheckpoint: async () => ({ok: true}),
    },
  };

  const studio = new Studio(host);
  studio.host = host;
  await studio.refreshBackupSettings();
  assert.equal(studio.backupIntervalInput.value, '3');
  assert.equal(studio.backupMaxInput.value, '15');

  // Change backup interval & retention cap via UI controls.
  studio.backupIntervalInput.value = '2';
  studio.backupMaxInput.value = '20';
  studio.backupIntervalInput.dispatchEvent({type: 'change', target: studio.backupIntervalInput});
  await flushAsync();
  assert.equal(updatedSettingsCalls.length, 1);
  assert.equal(updatedSettingsCalls[0].interval_minutes, 2);
  assert.equal(updatedSettingsCalls[0].max_auto_backups, 20);

  // Render checkpoints with badges and filter pills.
  await studio.refreshCheckpoints(checkpoints);
  const badges = findAll(studio.checkpointList, (n) => n.classList?.contains('h3cx-cp-badge')).map((n) => n.textContent);
  assert.deepEqual(badges, ['Manual', 'Auto', 'Safety']);

  const filterButtons = findAll(studio.checkpointFilterBar, (n) => n.classList?.contains('h3cx-cp-filter'));
  assert.deepEqual(filterButtons.map((b) => b.dataset.checkpointFilter), ['all', 'manual', 'auto', 'pre_destructive']);

  // Click "Auto" filter pill -> only Auto row remains.
  filterButtons.find((b) => b.dataset.checkpointFilter === 'auto').click();
  const autoBadges = findAll(studio.checkpointList, (n) => n.classList?.contains('h3cx-cp-badge')).map((n) => n.textContent);
  assert.deepEqual(autoBadges, ['Auto']);

  // Click "Safety" filter pill -> only Safety row remains, and Compare… opens diff modal with Safety badge.
  filterButtons.find((b) => b.dataset.checkpointFilter === 'pre_destructive').click();
  const safetyBadges = findAll(studio.checkpointList, (n) => n.classList?.contains('h3cx-cp-badge')).map((n) => n.textContent);
  assert.deepEqual(safetyBadges, ['Safety']);

  const compareBtn = findAll(studio.checkpointList, (n) => n.tagName === 'BUTTON' && n.textContent === 'Compare…')[0];
  compareBtn.click();
  await flushAsync();
  const dialog = findAll(studio.root, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3ccd-dialog'))[0];
  assert.ok(dialog, 'Expected Checkpoint Visual Diff dialog to open');
  const modalKindBadge = findAll(dialog, (n) => n.classList?.contains('h3ccd-kind-badge'))[0];
  assert.ok(modalKindBadge, 'Expected checkpoint kind badge in Checkpoint Visual Diff header');
  assert.equal(modalKindBadge.textContent, 'Safety');
  assert.equal(modalKindBadge.dataset.checkpointKind, 'pre_destructive');
  dialog.close();

  // Verify local snapshot full restore tags "Before restore" as pre_destructive.
  const inspector = openCheckpointDiffModal({
    studio,
    host,
    snapshotLabel: 'Local Export',
    snapshotTimeline: JSON.parse(serialize(tl)),
    checkpointId: null,
  });
  await inspector.applyFullRestore();
  assert.equal(savedLocalCheckpoints.length, 1);
  assert.equal(savedLocalCheckpoints[0].name, 'Before restore');
  assert.equal(savedLocalCheckpoints[0].kind, 'pre_destructive');
});

test('Studio saveBackupPrefs serializes rapid changes and rolls back all four controls on rejection', async () => {
  const makeDeferred = () => {
    let resolve;
    let reject;
    const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
    return {promise, resolve, reject};
  };
  let cached = {enabled: true, interval_minutes: 5, max_auto_backups: 10, pre_destructive_enabled: true};
  let inFlight = 0;
  let maxConcurrent = 0;
  const requests = [];
  const tl = parseState(JSON.stringify({boxes: [{id: 'b1', prompt: 'Shot 1', frames: 65, seed: 1}]}));
  const host = {
    title: () => 'Backup Guard Project',
    sequenceName: () => 'seq_bg',
    projectPayload: () => ({title: 'Backup Guard Project', sequence: 'seq_bg', timeline: JSON.parse(serialize(tl))}),
    editor: {
      state: tl,
      context: () => 39,
      readOnly: [],
      commit: () => {},
      renderTrack: () => {},
      inspectClip: () => {},
      root: document.createElement('div'),
    },
    saved: {flush: async () => {}, cancelPending: () => {}},
    applyLoadedProject: () => {},
    projectStore: {
      projectId: 'proj_bg',
      getCachedBackupSettings: () => ({...cached}),
      getBackupSettings: async () => ({...cached}),
      updateBackupSettings: async (updates) => {
        inFlight += 1;
        maxConcurrent = Math.max(maxConcurrent, inFlight);
        const deferred = makeDeferred();
        requests.push({updates: {...updates}, deferred});
        try {
          const confirmed = await deferred.promise;
          cached = {...confirmed};
          return {...cached};
        } finally {
          inFlight -= 1;
        }
      },
    },
  };

  const studio = new Studio(host);
  studio.host = host;
  await studio.refreshBackupSettings();

  // Trigger 3 rapid changes across all four controls while the first request is in flight.
  studio.backupIntervalInput.value = '12';
  studio.backupIntervalInput.dispatchEvent({type: 'change', target: studio.backupIntervalInput});
  studio.backupMaxInput.value = '25';
  studio.backupMaxInput.dispatchEvent({type: 'change', target: studio.backupMaxInput});
  studio.backupPreDestructiveInput.checked = false;
  studio.backupPreDestructiveInput.dispatchEvent({type: 'change', target: studio.backupPreDestructiveInput});

  assert.equal(requests.length, 1, 'Only one updateBackupSettings call may be in flight at a time');
  assert.equal(requests[0].updates.interval_minutes, 12);

  // Resolve the first request; the coalesced latest state should immediately dispatch next.
  requests[0].deferred.resolve(requests[0].updates);
  await flushAsync();
  assert.equal(requests.length, 2, 'Queued latest change must flush after first request completes');
  assert.equal(maxConcurrent, 1, 'updateBackupSettings calls must never overlap');
  assert.equal(requests[1].updates.interval_minutes, 12);
  assert.equal(requests[1].updates.max_auto_backups, 25);
  assert.equal(requests[1].updates.pre_destructive_enabled, false);

  requests[1].deferred.resolve(requests[1].updates);
  await flushAsync();
  assert.equal(studio.backupEnabledInput.checked, true);
  assert.equal(studio.backupIntervalInput.value, '12');
  assert.equal(studio.backupMaxInput.value, '25');
  assert.equal(studio.backupPreDestructiveInput.checked, false);

  // Now reject an update after mutating all four controls; UI must revert to cached confirmed settings.
  studio.backupEnabledInput.checked = false;
  studio.backupIntervalInput.value = '45';
  studio.backupMaxInput.value = '50';
  studio.backupPreDestructiveInput.checked = true;
  studio.backupEnabledInput.dispatchEvent({type: 'change', target: studio.backupEnabledInput});
  assert.equal(requests.length, 3);
  requests[2].deferred.reject(new Error('Storage offline'));
  await flushAsync();

  assert.equal(studio.backupEnabledInput.checked, true);
  assert.equal(studio.backupIntervalInput.value, '12');
  assert.equal(studio.backupMaxInput.value, '25');
  assert.equal(studio.backupPreDestructiveInput.checked, false);
  assert.equal(studio.backupIntervalInput.disabled, false);
  assert.equal(studio.backupMaxInput.disabled, false);
  assert.match(studio.projectActionNote.textContent, /Storage offline|Could not update backup settings/i);
});

test('Studio checkpoint Restore requires confirmation, warns on pending saves, preserves saves on cancel/error, and cancels only after restore resolves', async () => {
  const checkpoints = [
    {id: 'cp_1', name: 'Safe Point', kind: 'manual', boxes: 2, created: '2026-12-30T19:00:00Z'},
  ];
  const tl = parseState(JSON.stringify({boxes: [{id: 'b1', prompt: 'Shot 1', frames: 65, seed: 1}]}));
  let cancelCalls = 0;
  let applyCalls = 0;
  let restoreCalls = 0;
  let shouldReject = true;
  const host = {
    title: () => 'Restore Guard Story',
    sequenceName: () => 'seq_rg',
    projectPayload: () => ({title: 'Restore Guard Story', sequence: 'seq_rg', timeline: JSON.parse(serialize(tl))}),
    editor: {
      state: tl,
      context: () => 39,
      readOnly: [],
      commit: () => {},
      renderTrack: () => {},
      inspectClip: () => {},
      root: document.createElement('div'),
    },
    saved: {
      isDirty: true,
      flush: async () => {},
      cancelPending: () => { cancelCalls += 1; },
    },
    applyLoadedProject: () => { applyCalls += 1; },
    projectStore: {
      projectId: 'proj_rg',
      _pendingPayload: {timeline: {boxes: [{id: 'b1', prompt: 'Unsaved'}]}},
      loadProject: async () => ({checkpoints}),
      restoreCheckpoint: async () => {
        restoreCalls += 1;
        if (shouldReject) throw new Error('Restore failed on disk');
        return {project: {id: 'proj_rg', title: 'Restore Guard Story', revision: 9}};
      },
      deleteCheckpoint: async () => ({ok: true}),
    },
  };

  const studio = new Studio(host);
  studio.host = host;
  await studio.refreshCheckpoints(checkpoints);

  const findRestoreBtn = () => findAll(studio.checkpointList, (n) => n.tagName === 'BUTTON' && n.textContent === 'Restore')[0];
  const findConfirmDialog = () => findAll(studio.root, (n) => n.tagName === 'DIALOG' && n.classList?.contains('h3cx-confirm-dialog'))[0];

  // 1. Clicking Restore opens confirm dialog with unsaved-edits warning; cancelling skips network call and preserves saves.
  findRestoreBtn().click();
  await flushAsync();
  const dialog1 = findConfirmDialog();
  assert.ok(dialog1, 'Expected confirmation dialog to open on Restore click');
  const warningItems = findAll(dialog1, (n) => n.classList?.contains('h3cx-confirm-list'));
  assert.equal(warningItems.length, 1, 'Expected unsaved-edits warning list in confirmation dialog');
  assert.match(warningItems[0].textContent, /unsaved|pending saves/i);
  const cancelBtn1 = findAll(dialog1, (n) => n.tagName === 'BUTTON' && n.textContent === 'Cancel')[0];
  cancelBtn1.click();
  await flushAsync();
  assert.equal(restoreCalls, 0);
  assert.equal(cancelCalls, 0);

  // 2. Confirming when restoreCheckpoint rejects must NOT call saved.cancelPending() or applyLoadedProject().
  findRestoreBtn().click();
  await flushAsync();
  const dialog2 = findConfirmDialog();
  assert.ok(dialog2);
  findAll(dialog2, (n) => n.tagName === 'BUTTON' && n.textContent === 'Restore checkpoint')[0].click();
  await flushAsync();
  assert.equal(restoreCalls, 1);
  assert.equal(cancelCalls, 0, 'Failed restore must preserve pending saves');
  assert.equal(applyCalls, 0);
  assert.match(studio.projectActionNote.textContent, /Restore failed on disk|Could not restore checkpoint/i);

  // 3. Confirming when restoreCheckpoint succeeds cancels pending saves and applies restored project.
  shouldReject = false;
  findRestoreBtn().click();
  await flushAsync();
  const dialog3 = findConfirmDialog();
  assert.ok(dialog3);
  findAll(dialog3, (n) => n.tagName === 'BUTTON' && n.textContent === 'Restore checkpoint')[0].click();
  await flushAsync();
  assert.equal(restoreCalls, 2);
  assert.equal(cancelCalls, 1, 'Pending saves must be cancelled after restoreCheckpoint resolves with a project');
  assert.equal(applyCalls, 1);
});

test('Studio refreshCheckpoints renders informative empty state with library/save actions when projectId is null', async () => {
  let libraryOpened = 0;
  let flushCalls = 0;
  const tl = parseState(JSON.stringify({boxes: []}));
  const host = {
    title: () => 'Unsaved Story',
    sequenceName: () => 'seq_unsaved',
    editor: {
      state: tl,
      context: () => 39,
      readOnly: [],
      commit: () => {},
      renderTrack: () => {},
      inspectClip: () => {},
      root: document.createElement('div'),
    },
    saved: {
      flush: async () => { flushCalls += 1; },
      cancelPending: () => {},
    },
    projectStore: {
      projectId: null,
    },
  };

  const studio = new Studio(host);
  studio.host = host;
  studio.storySavedList = document.createElement('div');
  studio.openLibrary = () => { libraryOpened += 1; };

  await studio.refreshCheckpoints();

  assert.equal(studio.checkpointFilterBar.hidden, true);
  assert.match(studio.storySavedList.textContent, /saved project/i);
  assert.match(studio.checkpointList.textContent, /saved project/i);

  const openLibBtn = findAll(studio.storySavedList, (n) => n.tagName === 'BUTTON' && /Open library/i.test(n.textContent))[0];
  assert.ok(openLibBtn, 'Expected Open library button in unbound Story Checkpoints empty state');
  openLibBtn.click();
  assert.equal(libraryOpened, 1);

  const saveProjBtn = findAll(studio.storySavedList, (n) => n.tagName === 'BUTTON' && /Save project/i.test(n.textContent))[0];
  assert.ok(saveProjBtn, 'Expected Save project button in unbound Story Checkpoints empty state');
  assert.ok(studio._checkpointMutationButtons.includes(saveProjBtn), 'Save project button must be registered in _checkpointMutationButtons');

  // While projectLock is busy, Save project button is disabled and ignores clicks.
  const projectLock = studio._projectBusyLock();
  let releaseLock = null;
  const holdLock = projectLock.run(() => new Promise((r) => { releaseLock = r; }));
  await studio.refreshCheckpoints();
  const busySaveBtn = findAll(studio.storySavedList, (n) => n.tagName === 'BUTTON' && /Save project/i.test(n.textContent))[0];
  assert.equal(busySaveBtn.disabled, true, 'Save project button must be disabled while projectLock is busy');
  releaseLock();
  await holdLock;
  await studio.refreshCheckpoints();

  // Save project acquires projectLock and guards against host changes during flush.
  let resolveFlush = null;
  let triggerRefreshes = 0;
  studio.refreshProjectTrigger = () => { triggerRefreshes += 1; };
  host.saved.flush = async () => {
    flushCalls += 1;
    await new Promise((r) => { resolveFlush = r; });
  };
  const activeSaveBtn = findAll(studio.storySavedList, (n) => n.tagName === 'BUTTON' && /Save project/i.test(n.textContent))[0];
  activeSaveBtn.click();
  await Promise.resolve();
  assert.equal(projectLock.busy, true, 'Save project must acquire projectLock');
  // Switch studio.host mid-flush -> post-await host guard must skip refreshProjectTrigger.
  studio.host = {...host, projectStore: {projectId: 'other_proj'}};
  resolveFlush();
  await flushAsync();
  assert.equal(projectLock.busy, false, 'projectLock must release after Save project completes');
  assert.equal(flushCalls, 1);
  assert.equal(triggerRefreshes, 0, 'Post-await host guard must skip refreshProjectTrigger after host change');

  // Attached .h3c project mode: omit Open library… and Save project buttons and explain checkpoints are library-only.
  const attachedHost = {
    ...host,
    project: {path: '/tmp/sample.h3c'},
    projectStore: {projectId: null},
  };
  studio.host = attachedHost;
  await studio.refreshCheckpoints();
  assert.match(studio.storySavedList.textContent, /library-managed projects/i);
  assert.match(studio.checkpointList.textContent, /library-managed projects/i);
  assert.equal(findAll(studio.storySavedList, (n) => n.tagName === 'BUTTON').length, 0, 'Attached mode must omit Open library and Save project buttons');
  assert.equal(findAll(studio.checkpointList, (n) => n.tagName === 'BUTTON').length, 0);
  assert.equal(studio._checkpointMutationButtons.length, 0);
});

test('Studio checkpoint Restore re-checks host and project identity after restoreCheckpoint resolves', async () => {
  const checkpoints = [
    {id: 'cp_stale', name: 'Old Snapshot', kind: 'manual', boxes: 1, created: '2026-12-30T19:00:00Z'},
  ];
  const tl = parseState(JSON.stringify({boxes: [{id: 'b1', prompt: 'Shot 1', frames: 65, seed: 1}]}));
  let cancelCalls = 0;
  let applyCalls = 0;
  let resolveRestore = null;
  const host = {
    title: () => 'Original Story',
    sequenceName: () => 'seq_orig',
    projectPayload: () => ({title: 'Original Story', sequence: 'seq_orig', timeline: JSON.parse(serialize(tl))}),
    editor: {
      state: tl,
      context: () => 39,
      readOnly: [],
      commit: () => {},
      renderTrack: () => {},
      inspectClip: () => {},
      root: document.createElement('div'),
    },
    saved: {
      flush: async () => {},
      cancelPending: () => { cancelCalls += 1; },
    },
    applyLoadedProject: () => { applyCalls += 1; },
    projectStore: {
      projectId: 'proj_orig',
      loadProject: async () => ({checkpoints}),
      restoreCheckpoint: () => new Promise((resolve) => {
        resolveRestore = () => resolve({project: {id: 'proj_orig', title: 'Original Story', revision: 7}});
      }),
      deleteCheckpoint: async () => ({ok: true}),
    },
  };

  const studio = new Studio(host);
  studio.host = host;
  await studio.refreshCheckpoints(checkpoints);

  const restoreBtn = findAll(studio.checkpointList, (n) => n.tagName === 'BUTTON' && n.textContent === 'Restore')[0];
  restoreBtn.click();
  await flushAsync();
  const dialog = findAll(studio.root, (n) => n.tagName === 'DIALOG' && n.classList?.contains('h3cx-confirm-dialog'))[0];
  assert.ok(dialog);
  findAll(dialog, (n) => n.tagName === 'BUTTON' && n.textContent === 'Restore checkpoint')[0].click();
  await flushAsync();
  assert.ok(resolveRestore, 'Expected restoreCheckpoint to be in-flight');

  // Switch project while restoreCheckpoint() is still in-flight.
  host.projectStore.projectId = 'proj_switched';
  studio.projectActionNote.textContent = 'Switched project';
  resolveRestore();
  await flushAsync();

  assert.equal(cancelCalls, 0, 'Post-await identity guard must skip cancelPending after project switch');
  assert.equal(applyCalls, 0, 'Post-await identity guard must skip applyLoadedProject after project switch');
  assert.equal(studio.projectActionNote.textContent, 'Switched project', 'Post-await identity guard must not overwrite projectActionNote');
});

test('Backup settings and checkpoint CSS rules in web/h3c_studio.mjs use shared theme tokens with zero hardcoded hex literals and AA contrast', async () => {
  const {readFileSync} = await import('node:fs');
  const {resolve} = await import('node:path');
  const root = resolve(import.meta.dirname, '../..');
  const studioSource = readFileSync(resolve(root, 'web/h3c_studio.mjs'), 'utf8');
  const themeSource = readFileSync(resolve(root, 'web/h3c_theme.mjs'), 'utf8');

  const startIdx = studioSource.indexOf('.h3cx-autosave-row, .h3cx-ai-check');
  const endIdx = studioSource.indexOf('.h3cx-key-meta');
  assert.ok(startIdx > 0 && endIdx > startIdx, 'Expected backup/checkpoint CSS block in web/h3c_studio.mjs');
  const block = studioSource.slice(startIdx, endIdx);

  assert.doesNotMatch(block, /#[0-9a-fA-F]{3,8}\b/, 'Backup/checkpoint CSS must contain zero hardcoded hex color literals');
  const usedTokens = [...block.matchAll(/var\((--h3[cb]-[a-z0-9-]+)\)/g)].map((m) => m[1]);
  assert.ok(usedTokens.length >= 10, 'Expected semantic --h3c-* / --h3b-* token references');
  for (const token of new Set(usedTokens)) {
    assert.ok(themeSource.includes(`${token}:`), `Token ${token} must be defined in web/h3c_theme.mjs`);
  }

  // Verify WCAG 2.2 AA contrast for migrated text/surface pairs.
  const tokenHex = (name) => {
    const match = new RegExp(`${name}:\\s*(#[0-9a-fA-F]{6})`).exec(themeSource);
    assert.ok(match, `Expected hex value for ${name} in web/h3c_theme.mjs`);
    return match[1];
  };
  const relLum = (hex) => {
    const [r, g, b] = [1, 3, 5].map((i) => {
      const s = parseInt(hex.slice(i, i + 2), 16) / 255;
      return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  const contrast = (fg, bg) => {
    const l1 = relLum(fg);
    const l2 = relLum(bg);
    return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
  };
  const pairs = [
    ['--h3c-text', '--h3c-surface-low', 4.5],
    ['--h3c-text-strong', '--h3c-surface-recessed', 4.5],
    ['--h3c-accent-text', '--h3b-pressed', 4.5],
    ['--h3c-accent-text', '--h3c-accent-surface', 4.5],
    ['--h3c-success-text', '--h3c-success-surface', 4.5],
    ['--h3c-warning-text', '--h3c-warning-surface', 4.5],
    ['--h3c-text-muted', '--h3c-surface', 4.5],
    ['--h3c-border-control', '--h3c-surface-low', 3.0],
    ['--h3c-border-control', '--h3c-surface-recessed', 3.0],
  ];
  for (const [fg, bg, minRatio] of pairs) {
    const ratio = contrast(tokenHex(fg), tokenHex(bg));
    assert.ok(ratio >= minRatio, `${fg} on ${bg} must be >= ${minRatio}:1, got ${ratio.toFixed(2)}`);
  }
});
