import test from 'node:test';
import assert from 'node:assert/strict';
import {ProjectStoreClient} from '../../web/h3c_project_store.mjs';

test('ProjectStoreClient.archiveExportUrl encodes project id and include_archived_takes flag', () => {
  const client = new ProjectStoreClient({baseUrl: '/h3c/projects'});
  client.projectId = 'proj-42';
  assert.equal(
    client.archiveExportUrl(),
    '/h3c/projects/proj-42/export-archive?include_archived_takes=0',
  );
  assert.equal(
    client.archiveExportUrl('proj/a', {includeArchivedTakes: true}),
    '/h3c/projects/proj%2Fa/export-archive?include_archived_takes=1',
  );
});

test('ProjectStoreClient.exportArchive runs preflight check and returns streaming download URL without buffering a Blob', async () => {
  const seen = [];
  let blobCalled = false;
  const client = new ProjectStoreClient({
    baseUrl: '/h3c/projects',
    fetchImpl: async (url, init) => {
      seen.push({url, init});
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({ok: true, project_id: 'p1', filename: 'harbor.h3c-archive.zip'}),
        blob: async () => {
          blobCalled = true;
          return new Blob(['PK\x03\x04'], {type: 'application/zip'});
        },
      };
    },
  });
  client.projectId = 'p1';
  const res = await client.exportArchive(undefined, {includeArchivedTakes: true});
  assert.equal(seen.length, 1);
  assert.equal(seen[0].url, '/h3c/projects/p1/export-archive?include_archived_takes=1&preflight=1');
  assert.equal(res.url, '/h3c/projects/p1/export-archive?include_archived_takes=1');
  assert.equal(res.filename, 'harbor.h3c-archive.zip');
  assert.equal(blobCalled, false);
});

test('ProjectStoreClient.exportArchive surfaces HTTP 400 error details', async () => {
  const client = new ProjectStoreClient({
    baseUrl: '/h3c/projects',
    fetchImpl: async () => ({
      ok: false,
      status: 400,
      text: async () => JSON.stringify({error: 'Sequence is busy rendering'}),
    }),
  });
  client.projectId = 'p1';
  await assert.rejects(
    () => client.exportArchive(),
    (err) => err.status === 400 && /Sequence is busy rendering/.test(err.message),
  );
});

test('ProjectStoreClient.importArchive posts multipart FormData with archive and optional folder', async () => {
  const calls = [];
  const client = new ProjectStoreClient({
    baseUrl: '/h3c/projects',
    fetchImpl: async (url, init) => {
      calls.push({url, init});
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({
          project: {id: 'p-new', title: 'Restored', sequence: 'harbor_import'},
          summary: {sequence_files: 3, assets: 2},
        }),
      };
    },
  });
  const file = new Blob(['PK\x03\x04fake'], {type: 'application/zip'});
  file.name = 'harbor.h3c-archive.zip';
  const res = await client.importArchive(file, {folder: 'Client A'});
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, '/h3c/projects/import-archive');
  assert.equal(calls[0].init.method, 'POST');
  assert.ok(calls[0].init.body instanceof FormData);
  assert.equal(calls[0].init.body.get('folder'), 'Client A');
  assert.equal(res.project.id, 'p-new');
  assert.equal(res.summary.assets, 2);
});
