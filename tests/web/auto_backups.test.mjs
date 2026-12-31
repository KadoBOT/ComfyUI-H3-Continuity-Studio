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

  // 1. Single single-layer clip delete -> no safety checkpoint.
  editor.selected = 3;
  editor.selectedIds = new Set(['b4']);
  assert.equal(editor.deleteSelected(), true);
  assert.equal(savedCheckpoints.length, 0);

  // 2. Bulk delete (2 clips) -> pre_destructive safety checkpoint with pre-deletion timeline (3 boxes).
  editor.selected = 1;
  editor.selectedIds = new Set(['b2', 'b3']);
  assert.equal(editor.deleteSelected(), true);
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

  // 4. Multi-layer single clip delete -> pre_destructive safety checkpoint.
  editor.state.boxes[0].layers = [{id: 'l1', prompt: 'Layer 1'}];
  editor.state.boxes.push({id: 'b5', prompt: 'Extra', frames: 65, seed: 5});
  editor.selected = 0;
  editor.selectedIds = new Set(['b1']);
  assert.equal(editor.deleteSelected(), true);
  assert.equal(savedCheckpoints.length, 3);
  assert.equal(savedCheckpoints[2].kind, 'pre_destructive');
  assert.match(savedCheckpoints[2].name, /Before delete Clip 1/);

  // 5. When pre_destructive_enabled is false, no safety snapshot is created.
  preDestructiveEnabled = false;
  await editor.flattenClip(0);
  assert.equal(savedCheckpoints.length, 3);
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
