import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {fileURLToPath} from 'node:url';
import {
  ProjectStoreClient,
  bindPersistenceUnloadGuard,
  formatPersistenceError,
  isProjectNotFoundError,
} from '../../web/h3c_project_store.mjs';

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

test('test_overlapping_inflight_saves_serialize_with_updated_revision', async () => {
  let serverRev = 1;
  let inFlight = 0;
  let maxConcurrent = 0;
  const resolvers = [];
  const calls = [];

  const fetchImpl = async (url, init = {}) => {
    inFlight += 1;
    maxConcurrent = Math.max(maxConcurrent, inFlight);
    const body = JSON.parse(init.body);
    calls.push({url, body});
    return new Promise(resolve => {
      resolvers.push(() => {
        inFlight -= 1;
        if (body.expected_revision !== serverRev) {
          resolve({
            ok: false,
            status: 409,
            text: async () => JSON.stringify({id: 'p1', revision: serverRev, conflict: true}),
          });
          return;
        }
        serverRev += 1;
        resolve({
          ok: true,
          status: 200,
          text: async () => JSON.stringify({id: 'p1', revision: serverRev, updated: serverRev * 10}),
        });
      });
    });
  };

  const client = new ProjectStoreClient({fetchImpl, debounceMs: 50});
  client.bind('p1', 1);

  const p1 = client.saveNow({title: 'v1', sequence: 's1', timeline: {boxes: []}});
  const p2 = client.saveNow({title: 'v2', sequence: 's1', timeline: {boxes: [{id: 'a'}]}});
  const p3 = client.saveNow({title: 'v3', sequence: 's1', timeline: {boxes: [{id: 'a'}, {id: 'b'}]}});

  assert.equal(calls.length, 1, 'second save waits while first save is in flight');
  assert.equal(calls[0].body.expected_revision, 1);

  resolvers.shift()();
  const r1 = await p1;
  assert.equal(r1.revision, 2);
  assert.ok(!r1.conflict);

  // Follow-up coalesced save should now be in flight with updated expected_revision=2 and latest payload v3.
  assert.equal(calls.length, 2);
  assert.equal(calls[1].body.expected_revision, 2);
  assert.equal(calls[1].body.title, 'v3');

  resolvers.shift()();
  const [r2, r3] = await Promise.all([p2, p3]);
  assert.equal(r2.revision, 3);
  assert.equal(r3.revision, 3);
  assert.ok(!r2.conflict && !r3.conflict);
  assert.equal(maxConcurrent, 1);
  assert.equal(client.revision, 3);
});

test('test_switching_project_during_inflight_save_or_restore_does_not_clobber_new_project', async () => {
  const pending = [];
  const statuses = [];
  const fetchImpl = async (url, init = {}) => new Promise(resolve => {
    pending.push({url, method: init.method || 'GET', resolve});
  });

  const client = new ProjectStoreClient({fetchImpl, onStatus: s => statuses.push(s)});
  client.bind('proj-A', 1);
  const savePromise = client.saveNow({title: 'A edit', sequence: 'sa', timeline: {boxes: []}});

  // Switch to proj-B while proj-A save is still in flight.
  client.bind('proj-B', 10);
  statuses.length = 0;

  pending.shift().resolve({
    ok: true,
    status: 200,
    text: async () => JSON.stringify({id: 'proj-A', revision: 2, updated: 200}),
  });
  await savePromise;

  assert.equal(client.projectId, 'proj-B');
  assert.equal(client.revision, 10);
  assert.equal(client.lastLoaded, null);
  assert.deepEqual(statuses, [], 'stale proj-A save must not emit status for proj-B');

  // Now start restoreCheckpoint on proj-B and switch to proj-C before it resolves.
  const restorePromise = client.restoreCheckpoint('cp1');
  client.bind('proj-C', 20);

  pending.shift().resolve({
    ok: true,
    status: 200,
    text: async () => JSON.stringify({
      project: {id: 'proj-B', revision: 11, timeline: {boxes: [{id: 'oldB'}]}},
      safety_checkpoint: {id: 'cp-safe', name: 'Before restore'},
      checkpoints: [],
    }),
  });
  await restorePromise;

  assert.equal(client.projectId, 'proj-C');
  assert.equal(client.revision, 20);
  assert.equal(client.lastLoaded, null);
});

test('test_client_id_and_poll_meta_detect_revision_or_disk_sig_change', async () => {
  let metaState = {ok: true, project_id: 'proj-sync', revision: 2, sequence: 's1', updated: 200, disk_sig: 'sig_v2'};
  const {fetchImpl, calls} = mockFetch(({url, method}) => {
    if (method === 'GET' && url === '/h3c/projects/proj-sync') {
      return {
        status: 200,
        data: {
          project: {id: 'proj-sync', revision: 2, sequence: 's1', disk_sig: 'sig_v2', timeline: {boxes: [{id: 'a'}]}},
          checkpoints: [],
        },
      };
    }
    if (method === 'GET' && url === '/h3c/projects/proj-sync?meta=1') {
      return {status: 200, data: metaState};
    }
    if (method === 'POST' && url === '/h3c/projects/proj-sync/save') {
      metaState = {...metaState, revision: 3, disk_sig: 'sig_v3'};
      return {status: 200, data: {id: 'proj-sync', revision: 3, updated: 300, disk_sig: 'sig_v3'}};
    }
    if (method === 'POST' && url === '/h3c/projects/proj-sync/checkpoints/cp1/restore') {
      metaState = {...metaState, revision: 4, disk_sig: 'sig_v4'};
      return {
        status: 200,
        data: {
          project: {id: 'proj-sync', revision: 4, sequence: 's1', disk_sig: 'sig_v4', timeline: {boxes: []}},
          checkpoints: [],
        },
      };
    }
    return {status: 404, data: {error: 'not found'}};
  });

  const client = new ProjectStoreClient({fetchImpl, clientId: 'tab-unique-1'});
  assert.equal(client.clientId, 'tab-unique-1');
  client.bind('proj-sync');
  await client.loadProject('proj-sync');
  assert.equal(client.revision, 2);
  assert.equal(client.diskSig, 'sig_v2');

  // Unchanged meta returns changed=false without triggering full load
  const c1 = await client.checkExternalUpdate();
  assert.equal(c1.changed, false);
  assert.equal(calls.filter(c => c.url === '/h3c/projects/proj-sync').length, 1);

  // Direct disk edit: same revision=2, new disk_sig -> changed=true!
  metaState = {...metaState, disk_sig: 'sig_disk_edit'};
  const c2 = await client.checkExternalUpdate();
  assert.equal(c2.changed, true);
  assert.equal(c2.revChanged, false);
  assert.equal(c2.sigChanged, true);

  // saveNow sends client_id and updates diskSig
  await client.saveNow({title: 'T', sequence: 's1', timeline: {boxes: []}});
  const saveCall = calls.find(c => c.url === '/h3c/projects/proj-sync/save');
  assert.equal(saveCall.body.client_id, 'tab-unique-1');
  assert.equal(client.revision, 3);
  assert.equal(client.diskSig, 'sig_v3');

  // After our own save, meta matches -> changed=false
  const c3 = await client.checkExternalUpdate();
  assert.equal(c3.changed, false);

  // restoreCheckpoint sends client_id and updates diskSig
  await client.restoreCheckpoint('cp1');
  const restoreCall = calls.find(c => c.url === '/h3c/projects/proj-sync/checkpoints/cp1/restore');
  assert.equal(restoreCall.body.client_id, 'tab-unique-1');
  assert.equal(client.revision, 4);
  assert.equal(client.diskSig, 'sig_v4');

  // loadProject({bind: false}) does not overwrite stored revision/diskSig
  await client.loadProject('proj-sync', {bind: false});
  assert.equal(client.revision, 4);
  assert.equal(client.diskSig, 'sig_v4');
});

test('test_project_store_and_canonical_json_handle_64bit_bigint_seeds_and_stamps', async () => {
  const {canonicalJson} = await import('../../web/h3c_project_switch.mjs');
  const bigSeed = 18446744073709551615n;
  const bigMtimeNs = 1796275296123456789n;
  const posted = [];
  const fetchImpl = async (url, init = {}) => {
    posted.push({url, body: init.body});
    if (url.endsWith('/save')) {
      return {
        ok: true,
        status: 200,
        text: async () => `{"id":"proj-big","revision":2,"updated":200,"disk_sig":"sig_big"}`,
      };
    }
    return {
      ok: true,
      status: 200,
      text: async () => `{"project":{"id":"proj-big","revision":2,"sequence":"sbig","timeline":{"boxes":[{"id":"b001","seed":${bigSeed}}],"still_requests":[{"provenance":{"seed":${bigSeed},"source":{"pixel_stamp":[${bigMtimeNs},1234]}}}]}}}`,
    };
  };

  const client = new ProjectStoreClient({fetchImpl});
  client.bind('proj-big', 1);
  const timeline = {
    boxes: [{id: 'b001', seed: bigSeed}],
    still_requests: [{provenance: {seed: bigSeed, source: {pixel_stamp: [bigMtimeNs, 1234]}}}],
  };
  await client.saveNow({title: 'BigInt Story', sequence: 'sbig', timeline});
  assert.equal(posted.length, 1);
  assert.match(posted[0].body, /18446744073709551615/);
  assert.match(posted[0].body, /1796275296123456789/);

  const loaded = await client.loadProject('proj-big');
  assert.equal(loaded.project.timeline.boxes[0].seed, bigSeed);
  assert.equal(loaded.project.timeline.still_requests[0].provenance.source.pixel_stamp[0], bigMtimeNs);

  const same = client.checkMismatch(timeline, null, loaded.project);
  assert.equal(same.mismatch, false);
  assert.equal(
    canonicalJson({b: bigSeed, a: [bigMtimeNs]}),
    '{"a":[1796275296123456789],"b":18446744073709551615}',
  );
});

test('test_new_project_resets_to_unsaved_blank_draft_without_eagerly_posting_0_clip_row', async () => {
  const {
    createTimelineProject,
    resetToBlankDraft,
    isBlankProjectDraft,
  } = await import('../../web/h3c_project_switch.mjs');
  const {freshProject} = await import('../../web/h3c_new_project.mjs');

  const {fetchImpl, calls} = mockFetch(() => ({status: 200, data: {ok: true, revision: 1}}));
  const store = new ProjectStoreClient({fetchImpl, debounceMs: 10});
  store.bind('old-proj', 3, 'sig-3');
  store.lastLoaded = {id: 'old-proj', revision: 3, sequence: 'old_seq', timeline: {version: 1, boxes: [{id: 'b1'}]}};

  const nameWidget = {name: 'name', value: 'old_seq'};
  const pidWidget = {name: 'project_id', value: 'old-proj'};
  const timelineWidget = {
    name: 'timeline',
    value: JSON.stringify({
      version: 1,
      prompt: 'Shared prompt',
      pictures: [{slot: 'image1', file: {filename: 'hero.png'}}],
      refmods: [{slot: 'image2', name: 'style_a'}],
      qwen: {enabled: true},
      boxes: [{id: 'b1', prompt: 'Old clip'}],
    }),
  };
  let switchedCount = 0;
  let editorLoaded = 0;
  const host = {
    project: null,
    projectLoading: false,
    removed: false,
    node: {properties: {h3c_project_id: 'old-proj', h3c_project_revision: 3}, widgets: [nameWidget, pidWidget, timelineWidget]},
    projectIdWidget: pidWidget,
    widget: timelineWidget,
    projectStore: store,
    editor: {
      setStatus() {},
      load() { editorLoaded += 1; },
      cancelPendingTyping() {},
    },
    saved: {
      hasConflict: false,
      flush: async () => {},
      clearConflict() {},
      cancelPending() {},
    },
    writeTimeline(text) { timelineWidget.value = text; },
    historyState: () => ({}),
    history: {reset() {}},
    schedule() {},
    _projectStatus() {},
  };
  const findWidget = (node, name) => node.widgets.find((w) => w.name === name);

  // Creating a blank project (empty title) resets in-memory WITHOUT posting to SQLite
  const draft = await createTimelineProject(host, '', {findWidget, onSwitched: () => { switchedCount += 1; }});
  assert.equal(draft.unsaved, true);
  assert.equal(calls.filter((c) => c.method === 'POST').length, 0, 'blank New project must NOT eagerly POST a 0-clip row');
  assert.equal(store.revision, 0);
  assert.equal(store.lastLoaded, null);
  assert.equal(host.node.properties.h3c_project_revision, undefined);
  assert.equal(switchedCount, 1);
  assert.equal(editorLoaded, 1);

  const parsed = JSON.parse(timelineWidget.value);
  assert.deepEqual(parsed.boxes, []);
  assert.equal(parsed.pictures.length, 1, 'preserves uploaded pictures');
  assert.equal(parsed.refmods.length, 1, 'preserves refmods');
  assert.deepEqual(parsed.qwen, {enabled: true}, 'preserves qwen config');
  assert.equal(isBlankProjectDraft({timeline: parsed}), true);

  // Adding a clip or writing story title/premise makes it non-blank (ready for normal autosave)
  assert.equal(isBlankProjectDraft({timeline: {...parsed, boxes: [{id: 'c1'}]}}), false);
  assert.equal(isBlankProjectDraft({timeline: {...parsed, story: {title: 'Named'}}}), false);
  assert.equal(isBlankProjectDraft({timeline: {...parsed, prompt: 'Noir rain'}}), false);

  // freshProject with optional title preserves sources + BigInt values and sets story.title
  const namedFresh = freshProject('{"version":1,"pictures":[{"seed":18446744073709551615}],"boxes":[{"id":"b1"}]}', 'Moonshot');
  assert.match(namedFresh.name, /^moonshot_/);
  assert.match(namedFresh.timeline, /18446744073709551615/);
  assert.match(namedFresh.timeline, /"title":"Moonshot"/);

  // Direct resetToBlankDraft also makes zero network calls
  resetToBlankDraft(host, {findWidget});
  assert.equal(calls.length, 0);
});

test('test_createTimelineProject_forwards_folder_on_titled_projects_and_preserves_pendingFolder_on_blank_draft', async () => {
  const {createTimelineProject, bindProjectState, resetToBlankDraft} = await import('../../web/h3c_project_switch.mjs');

  const {fetchImpl, calls} = mockFetch(() => ({status: 200, data: {ok: true, revision: 1, updated: 100, disk_sig: 'sig-1'}}));
  const store = new ProjectStoreClient({fetchImpl, debounceMs: 10});
  const nameWidget = {name: 'name', value: 'old_seq'};
  const pidWidget = {name: 'project_id', value: 'old-proj'};
  const timelineWidget = {name: 'timeline', value: '{"version":1,"boxes":[]}'};
  const libraryCalls = [];
  const host = {
    project: null,
    projectLoading: false,
    removed: false,
    node: {properties: {}, widgets: [nameWidget, pidWidget, timelineWidget]},
    projectIdWidget: pidWidget,
    widget: timelineWidget,
    projectStore: store,
    editor: {setStatus() {}, load() {}, cancelPendingTyping() {}},
    saved: {hasConflict: false, flush: async () => {}, clearConflict() {}, cancelPending() {}},
    libraryRequest: async (path, body) => { libraryCalls.push({path, body}); return {ok: true}; },
    writeTimeline(text) { timelineWidget.value = text; },
    historyState: () => ({}),
    history: {reset() {}},
    schedule() {},
    _projectStatus() {},
  };
  const findWidget = (node, name) => node.widgets.find((w) => w.name === name);

  // Untitled project with new folder creates folder immediately, keeps blank draft (revision 0, zero /save POSTs), stores _pendingFolder & _currentFolder
  const blank = await createTimelineProject(host, '', {folder: 'Commercials', createFolder: true, findWidget});
  assert.equal(blank.unsaved, true);
  assert.equal(blank.revision, 0);
  assert.equal(calls.length, 0, 'untitled project must not POST /save');
  assert.equal(host._pendingFolder, 'Commercials');
  assert.equal(host._currentFolder, 'Commercials');
  assert.deepEqual(libraryCalls, [{path: '/h3c/library/folders', body: {action: 'create', name: 'Commercials'}}]);

  // Untitled project in an EXISTING custom folder (createFolder omitted) must NOT POST /h3c/library/folders
  libraryCalls.length = 0;
  const blankExisting = await createTimelineProject(host, '', {folder: 'Album', findWidget});
  assert.equal(blankExisting.unsaved, true);
  assert.equal(libraryCalls.length, 0, 'existing folder selection must NOT call POST /h3c/library/folders');
  assert.equal(host._pendingFolder, 'Album');
  assert.equal(host._currentFolder, 'Album');

  // Titled project forwards folder in saveNow payload, clears _pendingFolder, and sets _currentFolder
  const titled = await createTimelineProject(host, 'Summer Spot', {folder: 'Album', findWidget});
  assert.equal(titled.revision, 1);
  assert.equal(host._pendingFolder, null, '_pendingFolder cleared once saved project has revision >= 1');
  assert.equal(host._currentFolder, 'Album', '_currentFolder updated from saved record');
  assert.equal(libraryCalls.length, 0, 'titled project in existing folder must NOT call POST /h3c/library/folders');
  const saveCall = calls.find((c) => c.url.endsWith('/save'));
  assert.ok(saveCall, 'titled project posts /save');
  assert.equal(saveCall.body.folder, 'Album');
  assert.equal(saveCall.body.title, 'Summer Spot');

  // Binding a persisted project without record.folder clears stale _pendingFolder AND _currentFolder
  host._pendingFolder = 'StaleFolder';
  host._currentFolder = 'Album';
  bindProjectState(host, {id: 'p-existing', sequence: 'seq_e', revision: 2, timeline: {version: 1, boxes: []}, record: {id: 'p-existing', revision: 2}}, {findWidget});
  assert.equal(host._pendingFolder, null);
  assert.equal(host._currentFolder, null, 'bindProjectState clears stale _currentFolder when record lacks folder');

  // Binding a persisted project WITH record.folder updates _currentFolder
  bindProjectState(host, {id: 'p-shorts', sequence: 'seq_s', revision: 3, timeline: {version: 1, boxes: []}, record: {id: 'p-shorts', revision: 3, folder: 'Shorts'}}, {findWidget});
  assert.equal(host._currentFolder, 'Shorts');

  // resetToBlankDraft without folder clears stale _currentFolder to null
  resetToBlankDraft(host, {findWidget});
  assert.equal(host._pendingFolder, null);
  assert.equal(host._currentFolder, null, 'resetToBlankDraft clears stale _currentFolder when no folder provided');
});

test('test_handleCurrentProjectRemoved_cancels_pending_autosave_and_switches_or_resets_to_blank_draft', async () => {
  const {handleCurrentProjectRemoved} = await import('../../web/h3c_project_switch.mjs');

  const {fetchImpl, calls} = mockFetch(({url, method}) => {
    if (method === 'GET' && url === '/h3c/projects/proj-B') {
      return {
        status: 200,
        data: {
          project: {
            id: 'proj-B',
            title: 'Second Project',
            sequence: 'second_seq',
            revision: 4,
            disk_sig: 'sig-b4',
            timeline: {version: 1, prompt: '', boxes: [{id: 'b2', prompt: 'Hello B'}]},
          },
          checkpoints: [],
        },
      };
    }
    return {status: 200, data: {ok: true, revision: 99}};
  });

  const store = new ProjectStoreClient({fetchImpl, debounceMs: 25});
  store.bind('proj-A', 2, 'sig-a2');
  store.lastLoaded = {id: 'proj-A', revision: 2, sequence: 'seq_a', timeline: {version: 1, boxes: [{id: 'b1'}]}};

  const nameWidget = {name: 'name', value: 'seq_a'};
  const pidWidget = {name: 'project_id', value: 'proj-A'};
  const timelineWidget = {name: 'timeline', value: '{"version":1,"pictures":[{"slot":"image1"}],"boxes":[{"id":"b1"}]}'};
  let cancelPendingCalls = 0;
  let flushCalls = 0;
  let activeQueue = [{id: 'proj-A', title: 'Trashed'}, {id: 'proj-B', title: 'Second Project'}];

  const host = {
    project: null,
    projectLoading: false,
    removed: false,
    node: {properties: {h3c_project_id: 'proj-A', h3c_project_revision: 2}, widgets: [nameWidget, pidWidget, timelineWidget]},
    projectIdWidget: pidWidget,
    widget: timelineWidget,
    projectStore: store,
    editor: {setStatus() {}, load() {}, cancelPendingTyping() {}},
    saved: {
      hasConflict: false,
      cancelPending() {
        cancelPendingCalls += 1;
        store.cancelPending();
      },
      clearConflict() {},
      flush: async () => { flushCalls += 1; },
    },
    libraryRequest: async (path) => {
      calls.push({url: path, method: 'GET'});
      return {ok: true, projects: activeQueue};
    },
    writeTimeline(text) { timelineWidget.value = text; },
    historyState: () => ({}),
    history: {reset() {}},
    schedule() {},
    _projectStatus() {},
  };
  const findWidget = (node, name) => node.widgets.find((w) => w.name === name);

  // Schedule a debounced save for proj-A right before trashing it
  const pendingSave = store.scheduleSave({title: 'Stale A', sequence: 'seq_a', timeline: {boxes: [{id: 'b1'}]}});
  const r1 = await handleCurrentProjectRemoved(host, ['proj-A'], 'trash', {findWidget});
  const saveResult = await pendingSave;
  // Wait well past debounceMs to ensure timer never fires and resurrects proj-A
  await new Promise((r) => setTimeout(r, 60));

  assert.equal(saveResult.cancelled, true, 'debounced save timer must be cancelled');
  assert.equal(cancelPendingCalls, 1);
  assert.equal(flushCalls, 0, 'switching away from removed project must NOT flush removed project');
  assert.equal(calls.filter((c) => c.url.includes('/proj-A/save')).length, 0, 'must never POST to removed project');
  assert.equal(r1.action, 'switched');
  assert.equal(r1.projectId, 'proj-B');
  assert.equal(store.projectId, 'proj-B');
  assert.equal(pidWidget.value, 'proj-B');
  assert.equal(nameWidget.value, 'second_seq');

  // Now delete the last remaining project (proj-B) -> resets to unsaved blank draft with zero POSTs
  activeQueue = [];
  const pendingSaveB = store.scheduleSave({title: 'Stale B', sequence: 'second_seq', timeline: {boxes: [{id: 'b2'}]}});
  const r2 = await handleCurrentProjectRemoved(host, ['proj-B'], 'delete', {findWidget});
  const saveResultB = await pendingSaveB;
  await new Promise((r) => setTimeout(r, 60));

  assert.equal(saveResultB.cancelled, true);
  assert.equal(r2.action, 'blank_draft');
  assert.equal(store.revision, 0);
  assert.equal(store.lastLoaded, null);
  assert.equal(calls.filter((c) => c.method === 'POST').length, 0, 'blank draft fallback must not POST');
  assert.deepEqual(JSON.parse(timelineWidget.value).boxes, []);
});

test('test_unbound_workflow_deduplication_reuses_existing_non_trashed_project_by_sequence', async () => {
  const {resolveUnboundWorkflowProject, isMatchableWorkflowSequence} = await import('../../web/h3c_project_switch.mjs');

  assert.equal(isMatchableWorkflowSequence(''), false);
  assert.equal(isMatchableWorkflowSequence('timeline'), false);
  assert.equal(isMatchableWorkflowSequence('Timeline'), false);
  assert.equal(isMatchableWorkflowSequence('stellar_jett_v3'), true);

  const {fetchImpl, calls} = mockFetch(({url, method}) => {
    if (method === 'GET' && url === '/h3c/projects?sequence=stellar_jett_v3') {
      return {
        status: 200,
        data: {
          projects: [
            {id: 'trashed-old', sequence: 'stellar_jett_v3', trashed_at: 1700000000},
            {id: 'existing-active-id', sequence: 'stellar_jett_v3', trashed_at: null},
          ],
        },
      };
    }
    if (method === 'GET' && url === '/h3c/projects/existing-active-id') {
      return {
        status: 200,
        data: {
          project: {id: 'existing-active-id', sequence: 'stellar_jett_v3', revision: 7, timeline: {boxes: [{id: 'b1'}]}},
          checkpoints: [],
        },
      };
    }
    if (method === 'GET' && url === '/h3c/projects?sequence=brand_new_seq') {
      return {status: 200, data: {projects: []}};
    }
    return {status: 404, data: {error: 'not found'}};
  });

  const store = new ProjectStoreClient({fetchImpl});
  const pidWidget = {name: 'project_id', value: ''};
  let minted = 0;
  const host = {
    removed: false,
    node: {properties: {}, widgets: [pidWidget]},
    projectIdWidget: pidWidget,
    projectStore: store,
    ensureProjectId() {
      minted += 1;
      pidWidget.value = `minted-${minted}`;
      this.node.properties.h3c_project_id = pidWidget.value;
      return pidWidget.value;
    },
  };

  let resolvedId = null;
  const res = await resolveUnboundWorkflowProject(host, 'stellar_jett_v3', {
    onResolved: (_loaded, pid) => { resolvedId = pid; },
  });
  assert.equal(res.matched, true);
  assert.equal(res.projectId, 'existing-active-id');
  assert.equal(resolvedId, 'existing-active-id');
  assert.equal(pidWidget.value, 'existing-active-id');
  assert.equal(host.node.properties.h3c_project_id, 'existing-active-id');
  assert.equal(minted, 0, 'must reuse existing non-trashed project ID instead of minting duplicate');
  assert.ok(calls.some((c) => c.url === '/h3c/projects?sequence=stellar_jett_v3'));

  // When no existing project matches the sequence, mints a fresh project_id
  pidWidget.value = '';
  delete host.node.properties.h3c_project_id;
  let unmatchedId = null;
  const res2 = await resolveUnboundWorkflowProject(host, 'brand_new_seq', {
    onUnmatched: (pid) => { unmatchedId = pid; },
  });
  assert.equal(res2.matched, false);
  assert.equal(res2.projectId, 'minted-1');
  assert.equal(unmatchedId, 'minted-1');
  assert.equal(minted, 1);
});

test('test_shouldSyncProjectEvent_never_hijacks_unrelated_tabs_sharing_sequence', async () => {
  const {shouldSyncProjectEvent} = await import('../../web/h3c_project_switch.mjs');

  // Two tabs sharing default sequence "timeline" with distinct persisted project IDs never overwrite each other
  const tabAStore = {
    projectId: 'proj-A',
    clientId: 'tab-A',
    revision: 3,
    lastLoaded: {id: 'proj-A', sequence: 'timeline', revision: 3},
  };
  const tabBStore = {
    projectId: 'proj-B',
    clientId: 'tab-B',
    revision: 2,
    lastLoaded: {id: 'proj-B', sequence: 'timeline', revision: 2},
  };
  assert.equal(
    shouldSyncProjectEvent({project_id: 'proj-B', sequence: 'timeline', client_id: 'tab-B'}, tabAStore, 'timeline'),
    false,
    'tab A on "timeline" must reject event for distinct project proj-B',
  );
  assert.equal(
    shouldSyncProjectEvent({project_id: 'proj-A', sequence: 'timeline', client_id: 'tab-A'}, tabBStore, 'timeline'),
    false,
    'tab B on "timeline" must reject event for distinct project proj-A',
  );
  // Even an unpersisted draft on "timeline" must not match by sequence
  assert.equal(
    shouldSyncProjectEvent(
      {project_id: 'proj-B', sequence: 'timeline', client_id: 'tab-B'},
      {projectId: 'draft-local', clientId: 'tab-A', revision: 0, lastLoaded: null},
      'timeline',
    ),
    false,
  );

  // Two tabs sharing a custom sequence with distinct persisted project IDs (either lastLoaded or revision > 0)
  assert.equal(
    shouldSyncProjectEvent(
      {project_id: 'proj-other', sequence: 'shared_film', client_id: 'tab-B'},
      {projectId: 'proj-A', clientId: 'tab-A', revision: 0, lastLoaded: {id: 'proj-A', sequence: 'shared_film'}},
      'shared_film',
    ),
    false,
    'tab with lastLoaded persisted project must not be hijacked by another project on same sequence',
  );
  assert.equal(
    shouldSyncProjectEvent(
      {project_id: 'proj-other', sequence: 'shared_film', client_id: 'tab-B'},
      {projectId: 'proj-A', clientId: 'tab-A', revision: 2, lastLoaded: null},
      'shared_film',
    ),
    false,
    'tab with revision > 0 must not be hijacked by another project on same sequence',
  );

  // Same project_id from another client still syncs even on "timeline" with revision > 0
  assert.equal(
    shouldSyncProjectEvent({project_id: 'proj-A', sequence: 'timeline', client_id: 'tab-B'}, tabAStore, 'timeline'),
    true,
  );

  // Unpersisted local workflow on a matchable custom sequence still syncs by sequence
  assert.equal(
    shouldSyncProjectEvent(
      {project_id: 'legacy_1234', sequence: 'custom_film', client_id: 'mcp-agent'},
      {projectId: 'temp-local', clientId: 'tab-A', revision: 0, lastLoaded: null},
      'custom_film',
    ),
    true,
  );
});

test('test_canonicalJson_json_undefined_semantics_and_checkMismatch_ignores_key_order', async () => {
  const {canonicalJson} = await import('../../web/h3c_project_switch.mjs');

  // canonicalJson omits undefined object properties and maps undefined array items to null
  assert.equal(
    canonicalJson({b: 2, a: 1, dropped: undefined, nested: {z: undefined, y: 'ok'}}),
    '{"a":1,"b":2,"nested":{"y":"ok"}}',
  );
  assert.equal(
    canonicalJson([1, undefined, 2, {k: undefined, v: 3}]),
    '[1,null,2,{"v":3}]',
  );
  assert.equal(canonicalJson(undefined), undefined);

  // checkMismatch uses canonicalJson so reordered keys or omitted undefined props do not cause false mismatch
  const client = new ProjectStoreClient({fetchImpl: async () => ({ok: true, status: 200, text: async () => '{}'})});
  const serverProject = {
    id: 'p-canon',
    revision: 4,
    timeline: {
      boxes: [{prompt: 'Shot 1', id: 'b1', seed: 18446744073709551615n}],
      prompt: 'Shared',
      version: 1,
    },
  };
  const reorderedCanvas = {
    version: 1,
    prompt: 'Shared',
    extraUndef: undefined,
    boxes: [{id: 'b1', seed: 18446744073709551615n, prompt: 'Shot 1', beat: undefined}],
  };
  assert.equal(client.checkMismatch(reorderedCanvas, null, serverProject).mismatch, false);
  assert.equal(
    client.checkMismatch('{"version":1,"prompt":"Shared","boxes":[{"id":"b1","seed":18446744073709551615,"prompt":"Shot 1"}]}', null, serverProject).mismatch,
    false,
  );

  // Genuine difference (e.g. 64-bit seed changed by 1) still flags mismatch
  const changedCanvas = {
    version: 1,
    prompt: 'Shared',
    boxes: [{id: 'b1', seed: 18446744073709551614n, prompt: 'Shot 1'}],
  };
  assert.equal(client.checkMismatch(changedCanvas, null, serverProject).mismatch, true);
});

test('test_executeSave_absorbs_identical_409_conflict_and_drains_queued_save', async () => {
  const statuses = [];
  const calls = [];
  const sharedTimeline = {
    version: 1,
    boxes: [{id: 'b1', prompt: 'Shot 1'}],
    reference_preparation: {
      version: 1,
      generate: {cast: true, locations: false, props: false},
      assets: [{key: 'entity:e24', name: 'Raincoat'}],
      requests: [{request_id: 'r1', prompt_id: 'p1', state: 'complete'}],
    },
  };
  let callIndex = 0;
  const resolvers = [];
  const fetchImpl = async (url, init = {}) => {
    const body = JSON.parse(init.body);
    calls.push({url, body});
    const idx = callIndex++;
    if (idx === 0) {
      return new Promise(resolve => {
        resolvers.push(() => resolve({
          ok: false,
          status: 409,
          text: async () => JSON.stringify({
            id: 'p-sync',
            revision: 247,
            disk_sig: 'sig-247',
            conflict: true,
            project: {
              id: 'p-sync',
              title: 'Two Seconds Behind',
              sequence: 'seq_two',
              revision: 247,
              disk_sig: 'sig-247',
              updated: 999,
              timeline: {
                reference_preparation: {
                  requests: [{state: 'complete', prompt_id: 'p1', request_id: 'r1'}],
                  assets: [{name: 'Raincoat', key: 'entity:e24'}],
                  generate: {props: false, locations: false, cast: true},
                  version: 1,
                },
                boxes: [{prompt: 'Shot 1', id: 'b1'}],
                version: 1,
              },
            },
          }),
        }));
      });
    }
    return {
      ok: true,
      status: 200,
      text: async () => JSON.stringify({id: 'p-sync', revision: 248, disk_sig: 'sig-248', updated: 1000}),
    };
  };

  const client = new ProjectStoreClient({fetchImpl, onStatus: s => statuses.push(s)});
  client.bind('p-sync', 246, 'sig-246');

  const first = client.saveNow({title: 'Two Seconds Behind', sequence: 'seq_two', timeline: sharedTimeline});
  const queued = client.saveNow({
    title: 'Two Seconds Behind',
    sequence: 'seq_two',
    timeline: {...sharedTimeline, boxes: [{id: 'b1', prompt: 'Next'}]},
  });

  resolvers.shift()();
  const res1 = await first;
  const res2 = await queued;

  assert.equal(res1.conflict, false, 'identical 409 payload must be absorbed without conflict');
  assert.equal(res1.deduped, true);
  assert.equal(res1.revision, 247);
  assert.equal(calls.length, 2, 'queued save drains after absorbed 409');
  assert.equal(calls[1].body.expected_revision, 247, 'queued save uses absorbed server revision');
  assert.equal(res2.revision, 248);
  assert.equal(client.revision, 248);
  assert.ok(!statuses.includes('Conflict'));

  // Genuine differing 409 still reports conflict.
  const conflictClient = new ProjectStoreClient({
    fetchImpl: async () => ({
      ok: false,
      status: 409,
      text: async () => JSON.stringify({
        id: 'p-sync',
        revision: 249,
        conflict: true,
        project: {
          id: 'p-sync',
          title: 'Two Seconds Behind',
          sequence: 'seq_two',
          revision: 249,
          timeline: {version: 1, boxes: [{id: 'b1', prompt: 'Different'}]},
        },
      }),
    }),
  });
  conflictClient.bind('p-sync', 248);
  const realConflict = await conflictClient.saveNow({
    title: 'Two Seconds Behind',
    sequence: 'seq_two',
    timeline: {version: 1, boxes: [{id: 'b1', prompt: 'Local edit'}]},
  });
  assert.equal(realConflict.conflict, true);
});

test('test_restoreCheckpoint_cancels_debounced_autosave_so_it_never_overwrites_restored_revision', async () => {
  const {fetchImpl, calls} = mockFetch(({url, method}) => {
    if (method === 'POST' && url === '/h3c/projects/proj-r1/checkpoints/cp1/restore') {
      return {
        status: 200,
        data: {
          project: {
            id: 'proj-r1',
            revision: 5,
            disk_sig: 'sig-restored-5',
            timeline: {boxes: [{id: 'b1', prompt: 'Restored'}]},
          },
          safety_checkpoint: {id: 'cp-safe', name: 'Before restore'},
          checkpoints: [],
        },
      };
    }
    if (method === 'POST' && url === '/h3c/projects/proj-r1/save') {
      return {status: 200, data: {id: 'proj-r1', revision: 6, disk_sig: 'sig-clobbered-6'}};
    }
    return {status: 404, data: {error: 'not found'}};
  });

  const client = new ProjectStoreClient({fetchImpl, debounceMs: 25});
  client.bind('proj-r1', 4, 'sig-4');

  const pendingSave = client.scheduleSave({
    title: 'Stale pre-restore edit',
    sequence: 'seq_r1',
    timeline: {boxes: [{id: 'b1', prompt: 'Stale'}]},
  });

  const restored = await client.restoreCheckpoint('cp1');
  const saveResult = await pendingSave;
  // Advance past debounceMs to ensure no post-restore /save fires.
  await new Promise(resolve => setTimeout(resolve, 60));

  assert.equal(saveResult.cancelled, true, 'debounced autosave must be cancelled on restoreCheckpoint');
  assert.equal(restored.project.revision, 5);
  assert.equal(client.revision, 5);
  assert.equal(client.diskSig, 'sig-restored-5');
  assert.equal(calls.filter(c => c.url.endsWith('/save')).length, 0, 'no post-restore /save may overwrite restored revision');
  client.dispose();
});

test('test_restoreCheckpoint_invalidates_inflight_save_and_cancels_queued_followup', async () => {
  const pendingSaves = [];
  const calls = [];
  const statuses = [];
  const fetchImpl = async (url, init = {}) => {
    const method = (init.method || 'GET').toUpperCase();
    const body = init.body ? JSON.parse(init.body) : undefined;
    calls.push({url, method, body});
    if (url.endsWith('/save')) {
      return new Promise(resolve => {
        pendingSaves.push(resolve);
      });
    }
    if (url.endsWith('/checkpoints/cp1/restore')) {
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({
          project: {
            id: 'proj-r2',
            revision: 12,
            disk_sig: 'sig-restored-12',
            timeline: {boxes: [{id: 'b1', prompt: 'Checkpoint state'}]},
          },
          safety_checkpoint: {id: 'cp-safe', name: 'Before restore'},
          checkpoints: [],
        }),
      };
    }
    return {ok: false, status: 404, text: async () => JSON.stringify({error: 'not found'})};
  };

  const client = new ProjectStoreClient({fetchImpl, debounceMs: 25, onStatus: s => statuses.push(s)});
  client.bind('proj-r2', 10, 'sig-10');

  const inFlightSave = client.saveNow({title: 'In-flight edit', sequence: 'seq_r2', timeline: {boxes: [{id: 'b1', prompt: 'Edit 1'}]}});
  const queuedSave = client.saveNow({title: 'Queued follow-up', sequence: 'seq_r2', timeline: {boxes: [{id: 'b1', prompt: 'Edit 2'}]}});
  assert.equal(calls.filter(c => c.url.endsWith('/save')).length, 1);

  const restored = await client.restoreCheckpoint('cp1');
  const queuedResult = await queuedSave;
  assert.equal(queuedResult.cancelled, true, 'queued follow-up save must be cancelled by restoreCheckpoint');
  assert.equal(restored.project.revision, 12);
  assert.equal(client.revision, 12);
  assert.equal(client.diskSig, 'sig-restored-12');

  statuses.length = 0;
  // Stale pre-restore in-flight save now resolves from the network.
  pendingSaves.shift()({
    ok: true,
    status: 200,
    text: async () => JSON.stringify({id: 'proj-r2', revision: 11, disk_sig: 'sig-stale-11', updated: 999}),
  });
  await inFlightSave;

  assert.equal(calls.filter(c => c.url.endsWith('/save')).length, 1, 'stale in-flight save must not drain queued follow-up');
  assert.equal(client.revision, 12, 'stale in-flight save must not overwrite restored revision');
  assert.equal(client.diskSig, 'sig-restored-12', 'stale in-flight save must not overwrite restored diskSig');
  assert.equal(client.lastLoaded.timeline.boxes[0].prompt, 'Checkpoint state');
  assert.deepEqual(statuses, [], 'stale in-flight save must not emit status updates');
  client.dispose();
});

test('test_bind_cancelPending_and_captured_expected_revision_guard_stale_edits', async () => {
  const {fetchImpl, calls} = mockFetch(() => ({
    status: 200,
    data: {id: 'proj-b1', revision: 6, disk_sig: 'sig-6'},
  }));
  const client = new ProjectStoreClient({fetchImpl, debounceMs: 25});
  client.bind('proj-b1', 3, 'sig-3');

  // Same-project bind with {cancelPending: true} cancels pending debounced saves.
  const cancelledSave = client.scheduleSave({title: 'Will cancel', sequence: 'seq_b1', timeline: {boxes: []}});
  client.bind('proj-b1', 4, 'sig-4', {cancelPending: true});
  const cancelledRes = await cancelledSave;
  await new Promise(resolve => setTimeout(resolve, 50));
  assert.equal(cancelledRes.cancelled, true);
  assert.equal(calls.length, 0);
  assert.equal(client.revision, 4);

  // If a debounced save is enqueued at rev 4 and revision advances via bind without cancelPending,
  // the save keeps its captured expected_revision=4 instead of inheriting rev 5.
  const staleSave = client.scheduleSave({title: 'Stale rev 4 edit', sequence: 'seq_b1', timeline: {boxes: []}});
  client.bind('proj-b1', 5, 'sig-5');
  await staleSave;
  assert.equal(calls.length, 1);
  assert.equal(calls[0].body.expected_revision, 4);
  client.dispose();
});

test('test_request_attaches_typed_http_status_and_network_error_flag', async () => {
  const {fetchImpl: httpFetch} = mockFetch(({url}) => {
    if (url.endsWith('/missing')) return {status: 404, data: {error: 'Project not found'}};
    if (url.endsWith('/broken')) return {status: 500, data: {error: 'disk write failed\n    at writeFile (/app/server.py:42)'}};
    return {status: 400, data: {error: 'invalid payload'}};
  });
  const httpClient = new ProjectStoreClient({fetchImpl: httpFetch});

  await assert.rejects(
    () => httpClient.loadProject('missing'),
    (err) => {
      assert.equal(err.status, 404);
      assert.equal(err.isNetworkError, false);
      assert.equal(isProjectNotFoundError(err), true);
      return true;
    },
  );

  await assert.rejects(
    () => httpClient.loadProject('broken'),
    (err) => {
      assert.equal(err.status, 500);
      assert.equal(err.isNetworkError, false);
      assert.equal(isProjectNotFoundError(err), false);
      assert.equal(err.message, 'disk write failed');
      assert.doesNotMatch(err.message, /at writeFile/);
      assert.equal(formatPersistenceError(err), 'Server error 500 (disk write failed)');
      return true;
    },
  );

  const offlineClient = new ProjectStoreClient({
    fetchImpl: async () => { throw new TypeError('Failed to fetch'); },
  });
  await assert.rejects(
    () => offlineClient.loadProject('proj-offline'),
    (err) => {
      assert.equal(err.status, 0);
      assert.equal(err.isNetworkError, true);
      assert.equal(isProjectNotFoundError(err), false);
      assert.equal(formatPersistenceError(err), 'Network error (server unreachable)');
      return true;
    },
  );
});

test('test_executeSave_exposes_failure_reason_instead_of_static_save_failed', async () => {
  const statuses = [];
  const metaEvents = [];
  const {fetchImpl} = mockFetch(() => ({
    status: 500,
    data: {error: 'disk write failed'},
  }));
  const client = new ProjectStoreClient({
    fetchImpl,
    onStatus: (status, meta) => {
      statuses.push(status);
      if (meta) metaEvents.push(meta);
    },
  });
  client.bind('proj-err', 2);

  await assert.rejects(
    () => client.saveNow({title: 'Draft', sequence: 's1', timeline: {boxes: []}}),
    (err) => err.status === 500 && err.isNetworkError === false,
  );

  assert.equal(statuses.at(-1), 'Save failed: Server error 500 (disk write failed)');
  assert.equal(metaEvents.length, 1);
  assert.equal(metaEvents[0].kind, 'save-error');
  assert.equal(metaEvents[0].reason, 'Server error 500 (disk write failed)');
  client.dispose();
});

test('test_flushKeepalive_sends_keepalive_post_and_swallows_errors', async () => {
  const calls = [];
  const client = new ProjectStoreClient({
    clientId: 'tab-keepalive',
    fetchImpl: async (url, init) => {
      calls.push({url, init});
      throw new Error('teardown aborted');
    },
  });
  client.bind('proj-ka', 7);

  const ok = client.flushKeepalive({title: 'Unsaved', sequence: 'seq_ka', timeline: {boxes: [{id: 'c1'}]}});
  assert.equal(ok, true);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, '/h3c/projects/proj-ka/save');
  assert.equal(calls[0].init.method, 'POST');
  assert.equal(calls[0].init.keepalive, true);
  const body = JSON.parse(calls[0].init.body);
  assert.equal(body.expected_revision, 7);
  assert.equal(body.client_id, 'tab-keepalive');
  assert.equal(body.title, 'Unsaved');

  const unbound = new ProjectStoreClient({fetchImpl: async () => ({ok: true, status: 200, text: async () => '{}'})});
  assert.equal(unbound.flushKeepalive({title: 'None'}), false);
});

test('test_bindPersistenceUnloadGuard_beforeunload_pagehide_and_destroy_cleanup', () => {
  const listeners = new Map();
  const fakeWindow = {
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type).add(fn);
    },
    removeEventListener(type, fn) {
      listeners.get(type)?.delete(fn);
    },
    dispatch(type, event = {}) {
      for (const fn of [...(listeners.get(type) ?? [])]) fn(event);
    },
  };

  let dirty = false;
  let saveError = false;
  let autosave = true;
  let keepaliveFlushes = 0;

  const guard = bindPersistenceUnloadGuard({
    target: fakeWindow,
    isDirty: () => dirty,
    hasSaveError: () => saveError,
    canFlushKeepalive: () => autosave,
    onKeepaliveFlush: () => { keepaliveFlushes += 1; },
  });

  // Clean and saved: beforeunload does nothing, pagehide does not flush.
  const cleanEvent = {prevented: false, preventDefault() { this.prevented = true; }};
  fakeWindow.dispatch('beforeunload', cleanEvent);
  assert.equal(cleanEvent.prevented, false);
  assert.equal('returnValue' in cleanEvent, false);
  fakeWindow.dispatch('pagehide');
  assert.equal(keepaliveFlushes, 0);

  // Dirty: beforeunload prevents default and sets returnValue; pagehide triggers keepalive flush.
  dirty = true;
  const dirtyEvent = {prevented: false, preventDefault() { this.prevented = true; }};
  fakeWindow.dispatch('beforeunload', dirtyEvent);
  assert.equal(dirtyEvent.prevented, true);
  assert.equal(dirtyEvent.returnValue, '');
  fakeWindow.dispatch('pagehide');
  assert.equal(keepaliveFlushes, 1);

  // Dirty with autosave off: pagehide does not flush, but beforeunload still warns.
  autosave = false;
  fakeWindow.dispatch('pagehide');
  assert.equal(keepaliveFlushes, 1);

  // Clean but save-error active: beforeunload still warns.
  dirty = false;
  saveError = true;
  const errorEvent = {prevented: false, preventDefault() { this.prevented = true; }};
  fakeWindow.dispatch('beforeunload', errorEvent);
  assert.equal(errorEvent.prevented, true);
  assert.equal(errorEvent.returnValue, '');

  // Destroy removes both listeners cleanly.
  guard.destroy();
  assert.equal(listeners.get('beforeunload')?.size ?? 0, 0);
  assert.equal(listeners.get('pagehide')?.size ?? 0, 0);

  const afterDestroyEvent = {prevented: false, preventDefault() { this.prevented = true; }};
  fakeWindow.dispatch('beforeunload', afterDestroyEvent);
  assert.equal(afterDestroyEvent.prevented, false);
});

test('test_executeSave_retries_transient_503_storage_busy_and_settles_on_saved', async () => {
  const statuses = [];
  let attempt = 0;
  const fetchImpl = async () => {
    attempt += 1;
    if (attempt === 1) {
      return {
        ok: false,
        status: 503,
        headers: new Headers({'Retry-After': '1'}),
        text: async () => JSON.stringify({
          ok: false,
          error: 'Studio storage is temporarily busy. Please try again in a moment.',
          error_code: 'storage_busy',
          retryable: true,
        }),
      };
    }
    return {
      ok: true,
      status: 200,
      text: async () => JSON.stringify({id: 'proj-retry', revision: 3, updated: 300}),
    };
  };

  const client = new ProjectStoreClient({
    fetchImpl,
    saveRetryDelaysMs: [5, 10],
    onStatus: (status) => statuses.push(status),
  });
  client.bind('proj-retry', 2);

  const result = await client.saveNow({title: 'Recovered', sequence: 'seq_r', timeline: {boxes: []}});
  assert.equal(attempt, 2);
  assert.equal(result.revision, 3);
  assert.equal(client.revision, 3);
  assert.equal(statuses.at(-1), 'Saved');
  assert.ok(!statuses.some((s) => s.startsWith('Save failed')), 'transient 503 recovery must not emit Save failed');
  client.dispose();
});

test('test_executeSave_does_not_retry_non_retryable_500_and_attaches_storage_metadata', async () => {
  const statuses = [];
  let attempts = 0;
  const fetchImpl = async () => {
    attempts += 1;
    return {
      ok: false,
      status: 500,
      text: async () => JSON.stringify({
        ok: false,
        error: 'Studio storage could not be saved because the disk is full. Free up disk space and try again.',
        error_code: 'storage_full',
        retryable: false,
      }),
    };
  };

  const client = new ProjectStoreClient({
    fetchImpl,
    saveRetryDelaysMs: [5, 10],
    onStatus: (status) => statuses.push(status),
  });
  client.bind('proj-full', 1);

  await assert.rejects(
    () => client.saveNow({title: 'Draft', sequence: 'seq_f', timeline: {boxes: []}}),
    (err) => {
      assert.equal(err.status, 500);
      assert.equal(err.error_code, 'storage_full');
      assert.equal(err.retryable, false);
      assert.match(err.message, /disk is full/i);
      return true;
    },
  );

  assert.equal(attempts, 1, 'non-retryable HTTP 500 must stop immediately without retrying');
  assert.match(statuses.at(-1), /Save failed: Studio storage could not be saved because the disk is full/);
  client.dispose();
});

test('test_request_sanitizes_non_json_500_and_cancels_retry_on_project_switch', async () => {
  const raw500Client = new ProjectStoreClient({
    fetchImpl: async () => ({
      ok: false,
      status: 500,
      text: async () => '500 Internal Server Error\n\nServer got itself in trouble\nsqlite3.OperationalError: disk full',
    }),
  });
  await assert.rejects(
    () => raw500Client.loadProject('proj-raw'),
    (err) => {
      assert.equal(err.status, 500);
      assert.equal(err.retryable, false);
      assert.doesNotMatch(err.message, /Server got itself in trouble|sqlite3/i);
      assert.match(err.message, /internal error/i);
      return true;
    },
  );

  let attempts = 0;
  const switchClient = new ProjectStoreClient({
    saveRetryDelaysMs: [40, 80],
    fetchImpl: async () => {
      attempts += 1;
      return {
        ok: false,
        status: 503,
        text: async () => JSON.stringify({
          ok: false,
          error: 'Studio storage is temporarily busy. Please try again in a moment.',
          error_code: 'storage_busy',
          retryable: true,
        }),
      };
    },
  });
  switchClient.bind('proj-A', 1);
  const savePromise = switchClient.saveNow({title: 'A', sequence: 'sa', timeline: {boxes: []}});
  await new Promise((r) => setTimeout(r, 10));
  switchClient.bind('proj-B', 5);
  const res = await savePromise;
  assert.equal(res.cancelled, true);
  assert.equal(attempts, 1, 'switching project during retry backoff must cancel subsequent attempts');
  switchClient.dispose();
});

test('test_scheduleSave_and_saveNow_during_503_backoff_do_not_deadlock_or_lose_edits', async () => {
  // 1. scheduleSave during 503 backoff must not cancel the retry timer or deadlock subsequent saves.
  {
    const bodies = [];
    let attempt = 0;
    const fetchImpl = async (_url, init) => {
      attempt += 1;
      const body = JSON.parse(init.body);
      bodies.push(body);
      if (attempt === 1) {
        return {
          ok: false,
          status: 503,
          text: async () => JSON.stringify({
            ok: false,
            error: 'Studio storage is temporarily busy. Please try again in a moment.',
            error_code: 'storage_busy',
            retryable: true,
          }),
        };
      }
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({id: 'proj-sched', revision: attempt, updated: attempt * 100}),
      };
    };
    const client = new ProjectStoreClient({
      fetchImpl,
      debounceMs: 15,
      saveRetryDelaysMs: [40, 80],
    });
    client.bind('proj-sched', 1);

    const firstPromise = client.saveNow({title: 'V1', sequence: 's1', timeline: {boxes: [{id: 'b1'}]}});
    await new Promise((r) => setTimeout(r, 10));
    // Trigger scheduleSave while first save is sleeping in 503 backoff.
    const secondPromise = client.scheduleSave({title: 'V2', sequence: 's1', timeline: {boxes: [{id: 'b2'}]}});

    const [firstRes, secondRes] = await Promise.all([firstPromise, secondPromise]);
    assert.equal(firstRes.cancelled, undefined, 'first save should retry and succeed');
    assert.equal(secondRes.cancelled, undefined, 'scheduled edit during backoff must not be lost');
    assert.equal(bodies.at(-1).title, 'V2', 'latest scheduled edit must be persisted');
    assert.equal(client.revision, 3);
    client.dispose();
  }

  // 2. saveNow during 503 backoff must queue and drain after the in-flight save settles.
  {
    const bodies = [];
    let attempt = 0;
    const fetchImpl = async (_url, init) => {
      attempt += 1;
      const body = JSON.parse(init.body);
      bodies.push(body);
      if (attempt === 1) {
        return {
          ok: false,
          status: 503,
          text: async () => JSON.stringify({
            ok: false,
            error: 'Studio storage is temporarily busy. Please try again in a moment.',
            error_code: 'storage_busy',
            retryable: true,
          }),
        };
      }
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({id: 'proj-now', revision: attempt, updated: attempt * 100}),
      };
    };
    const client = new ProjectStoreClient({
      fetchImpl,
      saveRetryDelaysMs: [30, 60],
    });
    client.bind('proj-now', 1);

    const p1 = client.saveNow({title: 'First', sequence: 's1', timeline: {boxes: []}});
    await new Promise((r) => setTimeout(r, 10));
    const p2 = client.saveNow({title: 'Second', sequence: 's1', timeline: {boxes: [{id: 'x'}]}});

    const [r1, r2] = await Promise.all([p1, p2]);
    assert.equal(r1.cancelled, undefined);
    assert.equal(r2.cancelled, undefined);
    assert.equal(bodies.at(-1).title, 'Second', 'queued saveNow payload must be drained and saved');
    client.dispose();
  }
});

test('test_cancelPendingSaves_during_503_backoff_clears_inflight_and_allows_future_saves', async () => {
  let attempts = 0;
  const fetchImpl = async (_url, init) => {
    attempts += 1;
    const body = JSON.parse(init.body);
    if (attempts === 1) {
      return {
        ok: false,
        status: 503,
        text: async () => JSON.stringify({
          ok: false,
          error: 'Studio storage is temporarily busy. Please try again in a moment.',
          error_code: 'storage_busy',
          retryable: true,
        }),
      };
    }
    return {
      ok: true,
      status: 200,
      text: async () => JSON.stringify({id: 'proj-cancel', revision: 10, title: body.title, updated: 999}),
    };
  };

  const client = new ProjectStoreClient({
    fetchImpl,
    saveRetryDelaysMs: [50, 100],
  });
  client.bind('proj-cancel', 1);

  const cancelledPromise = client.saveNow({title: 'Aborted', sequence: 's1', timeline: {boxes: []}});
  await new Promise((r) => setTimeout(r, 10));
  client.cancelPendingSaves();

  const cancelledRes = await cancelledPromise;
  assert.equal(cancelledRes.cancelled, true);
  assert.equal(attempts, 1, 'cancelled retry must not issue another attempt');

  // Subsequent save on the same project must NOT deadlock!
  const nextRes = await client.saveNow({title: 'RecoveredAfterCancel', sequence: 's1', timeline: {boxes: []}});
  assert.equal(nextRes.revision, 10);
  assert.equal(nextRes.title, 'RecoveredAfterCancel');
  assert.equal(attempts, 2);
  client.dispose();
});

test('test_save_handles_http_409_track_locked_conflict_distinctly', async () => {
  const statuses = [];
  const {fetchImpl, calls} = mockFetch(() => ({
    status: 409,
    data: {
      error: "Track 'Video 1' (v1) is locked and its clips cannot be modified. Unlock it first.",
      error_code: 'track_locked',
      code: 'track_locked',
      conflict: true,
      track_id: 'v1',
      track_name: 'Video 1',
      details: {track_id: 'v1', track_name: 'Video 1'},
    },
  }));
  const client = new ProjectStoreClient({
    fetchImpl,
    onStatus: (label) => statuses.push(label),
  });
  client.bind('proj-locked', 2);

  const res = await client.saveNow({
    title: 'Locked Film',
    sequence: 'seq-locked',
    timeline: {version: 1, tracks: [{id: 'v1', type: 'video', name: 'Video 1', locked: true}], boxes: [{id: 'b1', track: 'v1'}]},
  });
  assert.equal(calls.length, 1);
  assert.equal(res.conflict, true);
  assert.equal(res.trackLocked, true);
  assert.equal(res.error_code, 'track_locked');
  assert.equal(res.track_name, 'Video 1');
  assert.equal(statuses.at(-1), 'Track locked');
  assert.equal(client.revision, 2, 'revision stays unchanged after rejected locked save');
  client.dispose();
});

test('test_restoreCheckpoint_failure_preserves_pending_debounced_save', async () => {
  const calls = [];
  const fetchImpl = async (url, init = {}) => {
    const method = (init.method || 'GET').toUpperCase();
    const body = init.body ? JSON.parse(init.body) : undefined;
    calls.push({url, method, body});
    if (url.endsWith('/checkpoints/cp1/restore')) {
      return {
        ok: false,
        status: 500,
        text: async () => JSON.stringify({error: 'disk busy'}),
      };
    }
    if (url.endsWith('/save')) {
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({id: 'proj-rf', revision: 5, disk_sig: 'sig-5', title: body?.title}),
      };
    }
    return {ok: false, status: 404, text: async () => JSON.stringify({error: 'not found'})};
  };

  const client = new ProjectStoreClient({fetchImpl, debounceMs: 35});
  client.bind('proj-rf', 4, 'sig-4');

  const pendingSave = client.scheduleSave({
    title: 'Queued edit',
    sequence: 'seq_rf',
    timeline: {boxes: [{id: 'b1', prompt: 'Keep me'}]},
  });

  await assert.rejects(() => client.restoreCheckpoint('cp1'), /disk busy/i);

  const saveRes = await pendingSave;
  assert.notEqual(saveRes?.cancelled, true, 'Failed restoreCheckpoint must not cancel queued saves');
  assert.equal(saveRes.revision, 5);
  assert.equal(client.revision, 5);
  assert.equal(calls.filter((c) => c.url.endsWith('/save')).length, 1);
  client.dispose();
});

test('test_restoreCheckpoint_slow_success_suspends_debounced_save_and_auto_backup_with_zero_save_calls', async () => {
  const calls = [];
  let resolveRestore = null;
  const fetchImpl = async (url, init = {}) => {
    const method = (init.method || 'GET').toUpperCase();
    const body = init.body ? JSON.parse(init.body) : undefined;
    calls.push({url, method, body});
    if (url.endsWith('/checkpoints/cp1/restore')) {
      return new Promise((resolve) => {
        resolveRestore = () => resolve({
          ok: true,
          status: 200,
          text: async () => JSON.stringify({
            ok: true,
            project: {
              id: 'proj-slow-ok',
              title: 'Restored',
              sequence: 'seq_ok',
              revision: 10,
              disk_sig: 'sig-10',
              timeline: {boxes: [{id: 'cp-box', prompt: 'From checkpoint'}]},
            },
          }),
        });
      });
    }
    if (url.endsWith('/save')) {
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({id: 'proj-slow-ok', revision: 99, disk_sig: 'sig-99'}),
      };
    }
    if (url.endsWith('/checkpoints')) {
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({checkpoint: {id: 'auto-1', kind: 'auto'}}),
      };
    }
    return {ok: false, status: 404, text: async () => JSON.stringify({error: 'not found'})};
  };

  const client = new ProjectStoreClient({fetchImpl, debounceMs: 20});
  client.bind('proj-slow-ok', 4, 'sig-4');
  client.configureAutoBackup({enabled: true, intervalMs: 25});

  const pendingSave = client.scheduleSave({
    title: 'Stale pre-restore edit',
    sequence: 'seq_ok',
    timeline: {boxes: [{id: 'stale', prompt: 'Must not overwrite restored checkpoint'}]},
  });

  const restorePromise = client.restoreCheckpoint('cp1');

  // Wait well past debounceMs and auto-backup interval while /restore is still in-flight.
  await new Promise((r) => setTimeout(r, 65));
  assert.equal(calls.filter((c) => c.url.endsWith('/save')).length, 0, 'Debounced /save must be suspended while /restore is in-flight');
  assert.equal(calls.filter((c) => c.url.endsWith('/checkpoints')).length, 0, 'Auto-backup must be suspended while /restore is in-flight');

  resolveRestore();
  const restoreRes = await restorePromise;
  const saveRes = await pendingSave;

  // Wait again after restore completes to ensure no delayed stale save fires.
  await new Promise((r) => setTimeout(r, 40));

  assert.equal(restoreRes.project.revision, 10);
  assert.equal(saveRes?.cancelled, true, 'Successful restore must cancel suspended debounced save');
  assert.equal(client.revision, 10);
  assert.equal(client.diskSig, 'sig-10');
  assert.equal(calls.filter((c) => c.url.endsWith('/save')).length, 0, 'Zero /save calls allowed when slow restore succeeds');
  assert.equal(calls.filter((c) => c.url.endsWith('/checkpoints')).length, 0);
  client.dispose();
});

test('test_restoreCheckpoint_slow_failure_suspends_then_resumes_debounced_and_queued_saves', async () => {
  const calls = [];
  let resolveRestore = null;
  let resolveFirstSave = null;
  let saveSeq = 0;
  const fetchImpl = async (url, init = {}) => {
    const method = (init.method || 'GET').toUpperCase();
    const body = init.body ? JSON.parse(init.body) : undefined;
    calls.push({url, method, body});
    if (url.endsWith('/checkpoints/cp1/restore')) {
      return new Promise((resolve) => {
        resolveRestore = () => resolve({
          ok: false,
          status: 500,
          text: async () => JSON.stringify({error: 'restore timeout'}),
        });
      });
    }
    if (url.endsWith('/save')) {
      saveSeq += 1;
      const rev = 4 + saveSeq;
      if (saveSeq === 1 && body?.title === 'In-flight first') {
        return new Promise((resolve) => {
          resolveFirstSave = () => resolve({
            ok: true,
            status: 200,
            text: async () => JSON.stringify({id: 'proj-slow-fail', revision: rev, disk_sig: `sig-${rev}`, title: body?.title}),
          });
        });
      }
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({id: 'proj-slow-fail', revision: rev, disk_sig: `sig-${rev}`, title: body?.title}),
      };
    }
    return {ok: false, status: 404, text: async () => JSON.stringify({error: 'not found'})};
  };

  // Part A: Debounced save timer fires while slow /restore is in-flight, then resumes after /restore fails.
  const client = new ProjectStoreClient({fetchImpl, debounceMs: 20});
  client.bind('proj-slow-fail', 4, 'sig-4');

  const pendingDebounced = client.scheduleSave({
    title: 'Deferred debounced edit',
    sequence: 'seq_fail',
    timeline: {boxes: [{id: 'b1', prompt: 'Resume me'}]},
  });
  const restorePromiseA = client.restoreCheckpoint('cp1');

  await new Promise((r) => setTimeout(r, 60));
  assert.equal(calls.filter((c) => c.url.endsWith('/save')).length, 0, 'Debounced /save must wait while /restore is in-flight');

  resolveRestore();
  await assert.rejects(() => restorePromiseA, /restore timeout/i);

  const resumedDebounced = await pendingDebounced;
  assert.notEqual(resumedDebounced?.cancelled, true);
  assert.equal(resumedDebounced.revision, 5);
  assert.equal(client.revision, 5);
  assert.equal(calls.filter((c) => c.url.endsWith('/save')).length, 1);

  // Part B: Queued follow-up save (_drainQueuedSave) is suspended while slow /restore is in-flight, then resumes on failure.
  calls.length = 0;
  saveSeq = 0;
  client.bind('proj-slow-fail', 4, 'sig-4');
  const firstSave = client.saveNow({title: 'In-flight first', sequence: 'seq_fail', timeline: {boxes: [{id: 'b1'}]}});
  const queuedSave = client.saveNow({title: 'Queued follow-up', sequence: 'seq_fail', timeline: {boxes: [{id: 'b2'}]}});
  const restorePromiseB = client.restoreCheckpoint('cp1');

  // First save finishes while /restore is still in-flight; queued follow-up must NOT dispatch yet.
  resolveFirstSave();
  const firstRes = await firstSave;
  assert.equal(firstRes.revision, 5);
  await new Promise((r) => setTimeout(r, 30));
  assert.equal(calls.filter((c) => c.url.endsWith('/save')).length, 1, 'Queued follow-up save must be suspended while /restore is in-flight');

  // Fail /restore -> queued follow-up save immediately resumes and succeeds.
  resolveRestore();
  await assert.rejects(() => restorePromiseB, /restore timeout/i);
  const queuedRes = await queuedSave;
  assert.notEqual(queuedRes?.cancelled, true);
  assert.equal(queuedRes.revision, 6);
  assert.equal(calls.filter((c) => c.url.endsWith('/save')).length, 2);
  assert.equal(calls.filter((c) => c.url.endsWith('/save'))[1].body.title, 'Queued follow-up');
  client.dispose();
});

test('test_restoreCheckpoint_scoped_to_binding_allows_switched_project_saves_and_resumes_after_cancelPending', async () => {
  const calls = [];
  let resolveRestoreA = null;
  let resolveRestoreFail = null;
  let revB = 1;
  let revA = 4;
  const fetchImpl = async (url, init = {}) => {
    const method = (init.method || 'GET').toUpperCase();
    const body = init.body ? JSON.parse(init.body) : undefined;
    calls.push({url, method, body});
    if (url.endsWith('/proj-a/checkpoints/cp1/restore')) {
      return new Promise((resolve) => {
        resolveRestoreA = () => resolve({
          ok: true,
          status: 200,
          text: async () => JSON.stringify({
            ok: true,
            project: {
              id: 'proj-a',
              title: 'Restored A',
              sequence: 'seq_a',
              revision: 12,
              disk_sig: 'sig-a12',
              timeline: {boxes: [{id: 'a-restored'}]},
            },
          }),
        });
      });
    }
    if (url.endsWith('/proj-a/checkpoints/cp-fail/restore')) {
      return new Promise((resolve) => {
        resolveRestoreFail = () => resolve({
          ok: false,
          status: 500,
          text: async () => JSON.stringify({error: 'restore failed'}),
        });
      });
    }
    if (url.endsWith('/proj-b/save')) {
      revB += 1;
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({
          id: 'proj-b',
          revision: revB,
          disk_sig: `sig-b${revB}`,
          title: body?.title,
        }),
      };
    }
    if (url.endsWith('/proj-a/save')) {
      revA += 1;
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({
          id: 'proj-a',
          revision: revA,
          disk_sig: `sig-a${revA}`,
          title: body?.title,
        }),
      };
    }
    return {ok: false, status: 404, text: async () => JSON.stringify({error: 'not found'})};
  };

  // Part A: Switching to proj-b while proj-a's restoreCheckpoint() is in-flight must NOT suspend or strand proj-b saves.
  const client = new ProjectStoreClient({fetchImpl, debounceMs: 15});
  client.bind('proj-a', 4, 'sig-a4');

  const restoreA = client.restoreCheckpoint('cp1');

  // Switch to proj-b while proj-a restore is still in-flight.
  client.bind('proj-b', 1, 'sig-b1');

  const saveB1 = await client.saveNow({
    title: 'Edit B1',
    sequence: 'seq_b',
    timeline: {boxes: [{id: 'b1'}]},
  });
  assert.equal(saveB1.revision, 2, 'proj-b saveNow must not be suspended by proj-a restore');
  assert.equal(client.revision, 2);

  const saveB2 = await client.scheduleSave({
    title: 'Edit B2',
    sequence: 'seq_b',
    timeline: {boxes: [{id: 'b2'}]},
  });
  assert.equal(saveB2.revision, 3, 'proj-b scheduleSave must not be suspended by proj-a restore');
  assert.equal(client.revision, 3);

  // Now complete proj-a's in-flight restore; proj-b state must remain untouched and subsequent saves must not replay older edits.
  resolveRestoreA();
  await restoreA;

  assert.equal(client.projectId, 'proj-b');
  assert.equal(client.revision, 3);
  assert.equal(client.diskSig, 'sig-b3');

  const saveB3 = await client.saveNow({
    title: 'Edit B3',
    sequence: 'seq_b',
    timeline: {boxes: [{id: 'b3'}]},
  });
  assert.equal(saveB3.revision, 4);
  const projBSaves = calls.filter((c) => c.url.endsWith('/proj-b/save')).map((c) => c.body?.title);
  assert.deepEqual(projBSaves, ['Edit B1', 'Edit B2', 'Edit B3'], 'proj-b edits must save strictly in order with no stranded overwrites');

  // Part B: Intervening bind(..., {cancelPending: true}) bumps _saveEpoch while restore is in-flight;
  // when restore fails, deferred saves created in the new epoch must still resume.
  calls.length = 0;
  client.bind('proj-a', 4, 'sig-a4');
  const restoreFail = client.restoreCheckpoint('cp-fail');

  // Same projectId & bindGen, bumped _saveEpoch.
  client.bind('proj-a', 4, 'sig-a4', {cancelPending: true});

  const postCancelNow = client.saveNow({
    title: 'Post-cancel saveNow',
    sequence: 'seq_a',
    timeline: {boxes: [{id: 'a-now'}]},
  });
  const postCancelDebounced = client.scheduleSave({
    title: 'Post-cancel debounced',
    sequence: 'seq_a',
    timeline: {boxes: [{id: 'a-deb'}]},
  });

  // Wait past debounceMs while restore is still in-flight: saves must remain suspended.
  await new Promise((r) => setTimeout(r, 45));
  assert.equal(calls.filter((c) => c.url.endsWith('/proj-a/save')).length, 0, 'Same-binding saves must remain suspended while restore is in-flight');

  resolveRestoreFail();
  await assert.rejects(() => restoreFail, /restore failed/i);

  const [resNow, resDeb] = await Promise.all([postCancelNow, postCancelDebounced]);
  assert.notEqual(resNow?.cancelled, true);
  assert.notEqual(resDeb?.cancelled, true);
  const projASaves = calls.filter((c) => c.url.endsWith('/proj-a/save')).map((c) => c.body?.title);
  assert.deepEqual(projASaves, ['Post-cancel saveNow', 'Post-cancel debounced']);
  client.dispose();
});


