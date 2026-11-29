import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {fileURLToPath} from 'node:url';
import {ProjectStoreClient} from '../../web/h3c_project_store.mjs';

function mockFetch(handlers) {
  const calls = [];
  const fetchImpl = async (url, init = {}) => {
    const method = (init.method || 'GET').toUpperCase();
    const body = init.body ? JSON.parse(init.body) : undefined;
    calls.push({url, method, body});
    const result = typeof handlers === 'function'
      ? await handlers({url, method, body})
      : {status: 200, data: {ok: true}};
    const status = result.status ?? 200;
    const data = result.data ?? result;
    return {
      ok: status >= 200 && status < 300,
      status,
      json: async () => data,
      text: async () => JSON.stringify(data),
    };
  };
  return {fetchImpl, calls};
}

test('test_debounced_save_overwrites_without_polling_timer', async () => {
  const source = fs.readFileSync(fileURLToPath(new URL('../../web/h3c_project_store.mjs', import.meta.url)), 'utf8');
  assert.doesNotMatch(source, /\bsetInterval\b/, 'ProjectStoreClient must not use setInterval polling');

  const {fetchImpl, calls} = mockFetch(({body}) => ({
    status: 200,
    data: {id: 'proj-1', revision: 1, updated: 100, savedTitle: body.title},
  }));
  const client = new ProjectStoreClient({fetchImpl, debounceMs: 25});
  client.bind('proj-1');

  client.scheduleSave({title: 'Draft 1', sequence: 'seq1', timeline: {boxes: []}});
  client.scheduleSave({title: 'Draft 2', sequence: 'seq1', timeline: {boxes: [{id: 'a'}]}});
  client.scheduleSave({title: 'Draft 3', sequence: 'seq1', timeline: {boxes: [{id: 'a'}, {id: 'b'}]}});

  assert.equal(calls.length, 0, 'debounced edits should coalesce before timer fires');
  await new Promise(resolve => setTimeout(resolve, 60));

  assert.equal(calls.length, 1);
  assert.equal(calls[0].method, 'POST');
  assert.equal(calls[0].url, '/h3c/projects/proj-1/save');
  assert.equal(calls[0].body.title, 'Draft 3');
  assert.equal(client.revision, 1);
  client.dispose();
});

test('test_mismatch_returns_non_blocking_choice', async () => {
  const {fetchImpl} = mockFetch(() => ({
    status: 200,
    data: {
      project: {id: 'proj-2', revision: 7, timeline: {boxes: [{id: 'server'}]}},
      checkpoints: [],
    },
  }));
  const client = new ProjectStoreClient({fetchImpl});
  client.bind('proj-2');
  await client.loadProject('proj-2');

  const mismatch = client.checkMismatch({boxes: [{id: 'canvas'}]}, 4);
  assert.equal(mismatch.mismatch, true);
  assert.deepEqual(mismatch.actions, ['keep_saved', 'load_workflow']);
  assert.equal(mismatch.serverRevision, 7);
  assert.equal(mismatch.canvasRevision, 4);

  const aligned = client.checkMismatch({boxes: [{id: 'server'}]}, 7);
  assert.equal(aligned.mismatch, false);
  assert.deepEqual(aligned.actions, []);
});

test('test_list_load_and_snapshot_methods', async () => {
  const {fetchImpl, calls} = mockFetch(({url, method}) => {
    if (method === 'GET' && url === '/h3c/projects') {
      return {status: 200, data: {projects: [{id: 'p1', title: 'Film 1'}]}};
    }
    if (method === 'GET' && url === '/h3c/projects/p1') {
      return {status: 200, data: {project: {id: 'p1', revision: 3, timeline: {boxes: []}}, checkpoints: []}};
    }
    if (method === 'POST' && url === '/h3c/projects/p1/snapshot') {
      return {status: 200, data: {ok: true}};
    }
    if (method === 'POST' && url === '/h3c/projects/p1/checkpoints') {
      return {status: 200, data: {checkpoint: {id: 'cp1', name: 'V1'}}};
    }
    if (method === 'POST' && url === '/h3c/projects/p1/checkpoints/cp1/restore') {
      return {status: 200, data: {project: {id: 'p1', revision: 4, timeline: {boxes: []}}, safety_checkpoint: {id: 'cp2', name: 'Before restore'}, checkpoints: []}};
    }
    if (method === 'DELETE' && url === '/h3c/projects/p1/checkpoints/cp1') {
      return {status: 200, data: {ok: true}};
    }
    if (method === 'POST' && url === '/h3c/projects/p1/duplicate') {
      return {status: 200, data: {project: {id: 'p2', title: 'Copy'}}};
    }
    if (method === 'GET' && url === '/h3c/projects/p1/export') {
      return {status: 200, data: {format: 'h3c-project-json', timeline: {}}};
    }
    if (method === 'POST' && url === '/h3c/projects/import') {
      return {status: 200, data: {project: {id: 'p3', title: 'Imported'}}};
    }
    if (method === 'DELETE' && url === '/h3c/projects/p2') {
      return {status: 200, data: {ok: true}};
    }
    return {status: 404, data: {error: 'not found'}};
  });

  const client = new ProjectStoreClient({fetchImpl});
  const listed = await client.listProjects();
  assert.equal(listed.projects.length, 1);

  client.bind('p1');
  const loaded = await client.loadProject('p1');
  assert.equal(loaded.project.revision, 3);

  const snap = await client.saveWorkflowSnapshot({id: 'ui-1'}, {'1': {class_type: 'H3C_Timeline'}});
  assert.equal(snap.ok, true);

  const cp = await client.saveCheckpoint('V1');
  assert.equal(cp.checkpoint.id, 'cp1');

  const restored = await client.restoreCheckpoint('cp1');
  assert.equal(restored.project.revision, 4);
  assert.equal(client.revision, 4);

  const delCp = await client.deleteCheckpoint('cp1');
  assert.equal(delCp.ok, true);

  const dup = await client.duplicate('Copy');
  assert.equal(dup.project.id, 'p2');

  const exported = await client.exportJson();
  assert.equal(exported.format, 'h3c-project-json');

  const imported = await client.importJson(exported);
  assert.equal(imported.project.id, 'p3');

  const deleted = await client.deleteProject('p2');
  assert.equal(deleted.ok, true);

  assert.deepEqual(
    calls.map(c => `${c.method} ${c.url}`),
    [
      'GET /h3c/projects',
      'GET /h3c/projects/p1',
      'POST /h3c/projects/p1/snapshot',
      'POST /h3c/projects/p1/checkpoints',
      'POST /h3c/projects/p1/checkpoints/cp1/restore',
      'DELETE /h3c/projects/p1/checkpoints/cp1',
      'POST /h3c/projects/p1/duplicate',
      'GET /h3c/projects/p1/export',
      'POST /h3c/projects/import',
      'DELETE /h3c/projects/p2',
    ],
  );
});
