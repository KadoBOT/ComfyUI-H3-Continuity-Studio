import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {exportedVideo} from '../../web/h3c_partial_video.mjs';
import {ProjectStoreClient} from '../../web/h3c_project_store.mjs';
import {
  shouldSyncProjectEvent,
  sameExternalProjectState,
  syncExternalProjectUpdate,
  formatExternalSyncMessage,
  createExternalSyncNotifier,
} from '../../web/h3c_project_switch.mjs';

const root = fileURLToPath(new URL('../..', import.meta.url));
const timelineSrc = fs.readFileSync(path.join(root, 'web/h3c_timeline.js'), 'utf8');
const storyShimSrc = fs.readFileSync(path.join(root, 'web/h3c_story.js'), 'utf8');
const studioSrc = fs.readFileSync(path.join(root, 'web/h3c_studio.mjs'), 'utf8');

test('exportedVideo preserves status.partial_video.clock instead of hardcoding null', () => {
  const clock = [[0, 107, 0, 1], [107, 107, 107, 1]];
  const withClock = exportedVideo({
    partial_video: {file: {filename: 'seq_partial.mp4', subfolder: 'h3_sequences/seq', type: 'output'}, rendered: 1, boxes: 2, clock},
  });
  assert.deepEqual(withClock.clock, clock);

  const withoutClock = exportedVideo({
    partial_video: {file: {filename: 'seq_partial.mp4', subfolder: 'h3_sequences/seq', type: 'output'}, rendered: 1, boxes: 2},
  });
  assert.equal(withoutClock.clock, null);
});

test('H3C_Story shim openStudio shows toast/note when unlinked or linked to multiple timelines and skips non-HTTP base_url', () => {
  assert.match(storyShimSrc, /timelines\.length === 0/);
  assert.match(storyShimSrc, /toast\?\.add\?\.\(/);
  assert.match(storyShimSrc, /this\.statusNote\.hidden = false/);
  assert.match(storyShimSrc, /validBaseUrl = \/\^https\?:\\\/\\\/\/i\.test\(base_url\)/);
});

test('TimelineHost forwards layer, patch, and options args in queue callback', () => {
  assert.match(
    timelineSrc,
    /queue:\s*\(count,\s*box,\s*bridge,\s*receipt,\s*layer,\s*patch,\s*options\)\s*=>\s*this\.queue\(count,\s*box,\s*bridge,\s*receipt,\s*layer,\s*patch,\s*options\)/,
  );
});

test('TimelineHost fixes Studio open stale status race and legacy migration reload/schedule', () => {
  assert.match(timelineSrc, /migrateLegacyStoryOnce\([\s\S]*?this\.writeTimeline\(stringifyJSON\(doc\),\s*false,\s*true\);[\s\S]*?this\.editor\.load\(\);[\s\S]*?this\.saved\.changed\(\);[\s\S]*?this\.schedule\(0\);/);
  assert.match(timelineSrc, /_isStatusInFlightForCurrent\(\)/);
  assert.match(timelineSrc, /if \(unchanged\(\)\) \{[\s\S]*?this\.editor\.setStatus\(status\);[\s\S]*?\} else \{[\s\S]*?this\.editor\.markStale\(\);[\s\S]*?this\.schedule\(0\);[\s\S]*?\}/);
  assert.match(timelineSrc, /openStudio\([\s\S]*?ensureFreshStatus/);
});

test('TimelineHost prevents read-only selection/connection events from firing no-op disk saves', () => {
  assert.match(timelineSrc, /this\.hook\('onConnectionsChange',\s*\(\)\s*=>\s*\{[\s\S]*?this\.editor\.markStale\(\);[\s\S]*?this\.schedule\(\);[\s\S]*?this\.showProgress\(\);[\s\S]*?\}\);/);
  assert.match(timelineSrc, /canonicalJson\(last\.timeline \?\? \{\}\) === canonicalJson\(payload\.timeline \?\? \{\}\)/);
});

test('TimelineHost skips invalid non-HTTP legacy base_url preset labels during migration', () => {
  assert.match(timelineSrc, /rawAi\.base_url && !\/\^https\?:\\\/\\\/\/i\.test\(String\(rawAi\.base_url\)\.trim\(\)\)/);
  assert.match(timelineSrc, /delete rawAi\.base_url;/);
});

test('TimelineHost eliminates brand-new 404s, gates 4s poll to open Studio, and coalesces project load & still instructions', () => {
  assert.match(timelineSrc, /existingProjectId\(\)/);
  assert.match(timelineSrc, /if \(!existingId\) \{[\s\S]*?return Promise\.resolve\(\);/);
  assert.match(timelineSrc, /openStudio\([\s\S]*?this\.saved\?\.hasPersistedProject\?\.\(\)/);
  assert.match(timelineSrc, /isStudioOpenForHost\s*=\s*\(\)\s*=>/);
  assert.match(timelineSrc, /if \(!covered\) \{[\s\S]*?host\.saved\?\.syncPolling\?\.\(\)/);
  assert.match(timelineSrc, /inFlightProjectLoads = new Map\(\)/);
  assert.match(timelineSrc, /cachedStillPromptInstructions/);
  assert.match(timelineSrc, /stillPromptInstructionsPromise/);
});

test('TimelineHost sequenceName falls back to project sequence, passes project_id, and makes check cancellable with busy guard & WS listener', () => {
  assert.match(timelineSrc, /sequenceName\(\)\s*\{[\s\S]*?this\.project\?\.project\?\.sequence/);
  assert.match(timelineSrc, /get projectId\(\)/);
  assert.match(timelineSrc, /runStoryOutline\([\s\S]*?project_id:\s*this\.projectId/);
  assert.match(timelineSrc, /runStoryExpand\([\s\S]*?project_id:\s*this\.projectId/);
  assert.match(timelineSrc, /runStoryRipple\([\s\S]*?project_id:\s*this\.projectId/);
  assert.match(timelineSrc, /Boolean\(this\.checkJob\)/);
  assert.match(timelineSrc, /node\.h3cTimeline\?\.checkJob/);
  assert.match(timelineSrc, /this\.checkAbort = abort/);
  assert.match(timelineSrc, /const ids = \[this\.storyJob\?\.id, this\.checkJob\?\.id\]\.filter\(Boolean\)/);
  assert.match(timelineSrc, /showActivity\(\{text: view\?\.progress \|\| 'Checking clip continuity…', onStop\}\)/);
  assert.match(timelineSrc, /api\.addEventListener\('h3c-story'/);
});

test('TimelineHost canvas conflict actions use CSS class instead of inline display:inline-flex', () => {
  assert.doesNotMatch(timelineSrc, /choices\.style\.cssText\s*=\s*'display:inline-flex/);
  assert.match(timelineSrc, /choices\.className\s*=\s*'h3ct-conflict-actions'/);
  assert.match(timelineSrc, /keepBtn\.className\s*=\s*'h3ct-button/);
  assert.match(timelineSrc, /loadBtn\.className\s*=\s*'h3ct-button'/);
});

test('shouldSyncProjectEvent matches by sequence when project_id differs and still rejects self client_id echo', () => {
  const store = {projectId: 'generated_local_id', clientId: 'tab-local'};

  // Matches same project_id from external client
  assert.equal(shouldSyncProjectEvent({project_id: 'generated_local_id', client_id: 'mcp-agent'}, store, 'generation_ae44e38c'), true);
  // Matches different project_id (e.g. legacy_*) when sequence matches hostSequence
  assert.equal(
    shouldSyncProjectEvent(
      {project_id: 'legacy_7539b8d2', sequence: 'generation_ae44e38c', client_id: 'mcp-agent'},
      store,
      'generation_ae44e38c',
    ),
    true,
  );
  // Trims whitespace when matching sequence
  assert.equal(
    shouldSyncProjectEvent(
      {project_id: 'legacy_7539b8d2', sequence: ' generation_ae44e38c ', client_id: ''},
      store,
      'generation_ae44e38c',
    ),
    true,
  );
  // Still rejects self echo even when sequence matches
  assert.equal(
    shouldSyncProjectEvent(
      {project_id: 'legacy_7539b8d2', sequence: 'generation_ae44e38c', client_id: 'tab-local'},
      store,
      'generation_ae44e38c',
    ),
    false,
  );
  // Rejects mismatched sequence and mismatched project_id
  assert.equal(
    shouldSyncProjectEvent(
      {project_id: 'other_proj', sequence: 'other_seq', client_id: 'mcp-agent'},
      store,
      'generation_ae44e38c',
    ),
    false,
  );
  // Rejects missing detail or missing project_id
  assert.equal(shouldSyncProjectEvent(null, store, 'generation_ae44e38c'), false);
  assert.equal(shouldSyncProjectEvent({sequence: 'generation_ae44e38c', client_id: 'mcp-agent'}, store, 'generation_ae44e38c'), false);
});

test('sameExternalProjectState detects external title and story_settings changes even when timeline is identical', () => {
  const baseTimeline = {version: 1, prompt: '', boxes: [{id: 'b1', prompt: 'Shot 1'}]};
  const host = {
    sequenceName: () => 'seq_demo',
    widget: {value: JSON.stringify(baseTimeline)},
    projectStore: {
      lastLoaded: {
        id: 'proj_1',
        title: 'Original Title',
        sequence: 'seq_demo',
        timeline: baseTimeline,
        story_settings: {model: 'gpt-4o', temperature: 0.7},
      },
    },
  };

  // Identical state -> true
  assert.equal(sameExternalProjectState(host, {
    id: 'proj_1',
    title: 'Original Title',
    sequence: 'seq_demo',
    timeline: structuredClone(baseTimeline),
    story_settings: {temperature: 0.7, model: 'gpt-4o'},
  }), true);

  // Changed title -> false
  assert.equal(sameExternalProjectState(host, {
    id: 'proj_1',
    title: 'Renamed Externally',
    sequence: 'seq_demo',
    timeline: structuredClone(baseTimeline),
    story_settings: {model: 'gpt-4o', temperature: 0.7},
  }), false);

  // Changed story_settings -> false
  assert.equal(sameExternalProjectState(host, {
    id: 'proj_1',
    title: 'Original Title',
    sequence: 'seq_demo',
    timeline: structuredClone(baseTimeline),
    story_settings: {model: 'claude-sonnet', temperature: 0.7},
  }), false);
});

test('syncExternalProjectUpdate rebinds cleanly to targetProjectId when clean and raises conflict when dirty', async () => {
  const externalProject = {
    id: 'legacy_7539b8d2',
    title: 'External Rewrite',
    sequence: 'generation_ae44e38c',
    revision: 5,
    disk_sig: 'sig_rev5',
    timeline: {version: 1, prompt: '', boxes: [{id: 'b1', prompt: 'Updated externally'}]},
    story_settings: {},
  };

  const makeFixture = () => {
    const store = new ProjectStoreClient({
      clientId: 'tab-local',
      fetchImpl: async (url) => {
        if (url === '/h3c/projects/legacy_7539b8d2') {
          return {
            ok: true,
            status: 200,
            text: async () => JSON.stringify({project: externalProject, checkpoints: []}),
          };
        }
        return {ok: false, status: 404, text: async () => JSON.stringify({error: 'not found'})};
      },
    });
    store.bind('random_node_pid', 0);

    let appliedArgs = null;
    const host = {
      removed: false,
      project: null,
      projectLoading: false,
      storyJob: null,
      node: {properties: {h3c_project_id: 'random_node_pid', h3c_project_revision: 0}},
      projectIdWidget: {value: 'random_node_pid'},
      widget: {value: JSON.stringify({version: 1, prompt: '', boxes: [{id: 'b1', prompt: 'Old local'}]})},
      projectStore: store,
      sequenceName: () => 'generation_ae44e38c',
      applyLoadedProject(project, opts) {
        appliedArgs = {project, opts};
        this.projectIdWidget.value = project.id;
        this.node.properties.h3c_project_id = project.id;
        this.node.properties.h3c_project_revision = project.revision;
        this.widget.value = JSON.stringify(project.timeline);
      },
    };
    return {store, host, getApplied: () => appliedArgs};
  };

  // Clean rebind applies external project and passes project to onApplied
  const clean = makeFixture();
  let notifiedProject = null;
  const resClean = await syncExternalProjectUpdate(clean.host, {
    forceLoad: false,
    targetProjectId: 'legacy_7539b8d2',
    isDirty: () => false,
    onApplied: (proj) => { notifiedProject = proj; },
  });
  assert.equal(resClean.status, 'applied');
  assert.equal(clean.store.projectId, 'legacy_7539b8d2');
  assert.equal(clean.store.revision, 5);
  assert.equal(clean.host.projectIdWidget.value, 'legacy_7539b8d2');
  assert.equal(clean.host.node.properties.h3c_project_id, 'legacy_7539b8d2');
  assert.equal(notifiedProject?.title, 'External Rewrite');
  assert.equal(notifiedProject?.revision, 5);
  assert.equal(clean.getApplied()?.project?.id, 'legacy_7539b8d2');

  // Dirty rebind does NOT overwrite or rebind; raises conflict with loaded external project
  const dirty = makeFixture();
  let conflictProject = null;
  const resDirty = await syncExternalProjectUpdate(dirty.host, {
    forceLoad: true,
    targetProjectId: 'legacy_7539b8d2',
    isDirty: () => true,
    onConflict: (proj) => { conflictProject = proj; },
  });
  assert.equal(resDirty.status, 'conflict');
  assert.equal(conflictProject?.id, 'legacy_7539b8d2');
  assert.equal(dirty.store.projectId, 'random_node_pid', 'conflict must not rebind projectStore');
  assert.equal(dirty.host.projectIdWidget.value, 'random_node_pid', 'conflict must not overwrite project_id widget');
  assert.equal(dirty.getApplied(), null);
});

test('createExternalSyncNotifier defers toast and 8s auto-dismiss while hidden/unfocused and fires once on return', () => {
  assert.equal(
    formatExternalSyncMessage({title: 'Neon City', revision: 7}),
    'Synced external update: "Neon City" (rev 7)',
  );
  assert.equal(formatExternalSyncMessage(null), 'Synced external update');

  const doc = {hidden: false, _focused: false, hasFocus() { return this._focused; }};
  const timers = new Map();
  let nextTimerId = 1;
  const shown = [];
  const toasts = [];
  let expired = 0;

  const notifier = createExternalSyncNotifier({
    durationMs: 8000,
    getDocument: () => doc,
    setTimer: (fn, ms) => {
      const id = nextTimerId++;
      timers.set(id, {fn, ms});
      return id;
    },
    clearTimer: (id) => { timers.delete(id); },
    onShow: (msg) => shown.push(msg),
    onToast: (t) => toasts.push(t),
    onExpire: () => { expired += 1; },
  });

  // 1. Update arrives while window is unfocused (e.g. user in another app/window)
  const r1 = notifier.notify({title: 'Neon City', revision: 7});
  assert.equal(r1.deferred, true);
  assert.deepEqual(shown, ['Synced external update: "Neon City" (rev 7)']);
  assert.equal(toasts.length, 0, 'toast must wait until user returns to ComfyUI');
  assert.equal(timers.size, 0, '8s auto-dismiss timer must NOT start while unfocused');
  assert.equal(notifier.pendingToastDetail, 'Synced external update: "Neon City" (rev 7)');

  // 2. While hidden, flushDeferred does nothing
  doc.hidden = true;
  assert.equal(notifier.flushDeferred(), false);
  assert.equal(toasts.length, 0);
  assert.equal(timers.size, 0);

  // 3. User switches back (visibilitychange -> visible, then focus)
  doc.hidden = false;
  doc._focused = true;
  assert.equal(notifier.flushDeferred(), true);
  assert.equal(notifier.flushDeferred(), false, 'second focus/visibility event must not double-fire toast');
  assert.equal(toasts.length, 1);
  assert.deepEqual(toasts[0], {
    severity: 'info',
    summary: 'Story updated externally',
    detail: 'Synced external update: "Neon City" (rev 7)',
    life: 8000,
  });
  assert.equal(timers.size, 1, '8s auto-dismiss timer starts after returning to page');
  const [[timerId, entry]] = [...timers.entries()];
  assert.equal(entry.ms, 8000);

  // 4. Timer fires after 8s -> expires banner and label
  timers.delete(timerId);
  entry.fn();
  assert.equal(expired, 1);
  assert.equal(notifier.activeMessage, null);
  assert.equal(notifier.pendingToastDetail, null);

  // 5. Focused update fires toast immediately and starts 8s timer; destroy cleans it up
  const r2 = notifier.notify({title: 'Neon City', revision: 8});
  assert.equal(r2.deferred, false);
  assert.equal(toasts.length, 2);
  assert.equal(timers.size, 1);
  notifier.destroy();
  assert.equal(timers.size, 0);
  assert.equal(notifier.activeMessage, null);
});

test('TimelineHost, Studio, and theme wire sequence-matched sync, visible banner, and focus-aware toast', () => {
  assert.match(timelineSrc, /shouldSyncProjectEvent\(event\?\.detail,\s*this\.projectStore,\s*this\.sequenceName\(\)\)/);
  assert.match(timelineSrc, /targetProjectId:\s*event\?\.detail\?\.project_id \|\| null/);
  assert.match(timelineSrc, /syncQueuedTargetId/);
  assert.match(timelineSrc, /app\.extensionManager\?\.toast\?\.add\?\.\(/);
  assert.match(timelineSrc, /syncNotifier\.flushDeferred\(\)/);
  assert.match(timelineSrc, /showSyncedNote\(loaded\.project\)/);
  assert.match(timelineSrc, /syncNotifier\.destroy\(\)/);
  assert.match(studioSrc, /h3cx-sync-notice/);
  assert.match(studioSrc, /showSyncNotice\(/);
  assert.match(studioSrc, /hideSyncNotice\(/);
  assert.match(studioSrc, /\.h3cx-sync-notice\b/);
});

test('syncExternalProjectUpdate never raises a false conflict against own revision or concurrent local save', async () => {
  const localTimeline = {version: 1, prompt: '', boxes: [{id: 'b1', prompt: 'New local edit'}]};
  const serverTimeline = {version: 1, prompt: '', boxes: [{id: 'b1', prompt: 'Saved rev 10'}]};
  let resolveMeta;
  const store = new ProjectStoreClient({
    clientId: 'tab-local',
    fetchImpl: async (url, init) => {
      if (url.endsWith('?meta=1')) {
        return {
          ok: true,
          status: 200,
          text: async () => new Promise(resolve => {
            resolveMeta = () => resolve(JSON.stringify({revision: 10, disk_sig: 'sig10'}));
          }),
        };
      }
      if (url.endsWith('/save')) {
        return {
          ok: true,
          status: 200,
          text: async () => JSON.stringify({id: 'p1', revision: 11, disk_sig: 'sig11', updated: 2}),
        };
      }
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({
          project: {id: 'p1', title: 'Demo', sequence: 'seq1', revision: 11, disk_sig: 'sig11', timeline: serverTimeline, story_settings: {}},
          checkpoints: [],
        }),
      };
    },
  });
  store.bind('p1', 10, 'sig10');
  let conflicts = 0;
  const host = {
    removed: false,
    project: null,
    projectLoading: false,
    storyJob: null,
    node: {properties: {h3c_project_id: 'p1', h3c_project_revision: 10}},
    widget: {value: JSON.stringify(localTimeline)},
    projectStore: store,
    sequenceName: () => 'seq1',
    applyLoadedProject() {},
  };

  // 1. Poll starts while rev=10, local save advances rev->11 before poll finishes: poll is stale, no conflict.
  const pollPromise = syncExternalProjectUpdate(host, {
    forceLoad: false,
    isDirty: () => true,
    onConflict: () => { conflicts += 1; },
  });
  await Promise.resolve();
  await store.saveNow({title: 'Demo', sequence: 'seq1', timeline: localTimeline});
  resolveMeta();
  const res1 = await pollPromise;
  assert.equal(res1.status, 'stale');
  assert.equal(conflicts, 0);

  // 2. Forced load returning rev 11 (same rev & disk_sig as store) while local edits are dirty: NOT a conflict.
  const res2 = await syncExternalProjectUpdate(host, {
    forceLoad: true,
    isDirty: () => true,
    onConflict: () => { conflicts += 1; },
  });
  assert.equal(res2.status, 'current');
  assert.equal(conflicts, 0);

  // 3. Pending debounced save skips non-forced background poll.
  const pendingSave = store.scheduleSave({title: 'Demo', sequence: 'seq1', timeline: localTimeline});
  const res3 = await syncExternalProjectUpdate(host, {
    forceLoad: false,
    isDirty: () => true,
    onConflict: () => { conflicts += 1; },
  });
  assert.equal(res3.status, 'skipped');
  assert.equal(conflicts, 0);
  store.cancelPendingSaves();
  await pendingSave;
});

test('ReferenceClient.save absorbs recovered completion already synced externally during referenceCatalog', async () => {
  const {ReferenceClient} = await import('../../web/h3c_reference_preparation.mjs');
  let state = {
    version: 1,
    boxes: [],
    reference_preparation: {
      version: 1,
      generate: {cast: true, locations: false, props: false},
      assets: [{key: 'entity:e24', category: 'cast', role: 'character', name: 'Raincoat', candidates: []}],
      requests: [{request_id: 'req-24', prompt_id: 'prompt-24', asset_key: 'entity:e24', input_fingerprint: 'a'.repeat(64), state: 'queued'}],
    },
  };
  let writes = 0;
  const host = {
    referenceState: () => state,
    referenceContext: () => 'ctx-1',
    referenceOwner: () => 'client-phone',
    referenceCatalog: async () => {
      // Simulate another browser syncing the exact same completion while catalog is in flight.
      state = structuredClone(state);
      state.reference_preparation.requests[0].state = 'complete';
      state.reference_preparation.assets[0].candidates.push({id: 'prompt-24:0'});
      return [{key: 'entity:e24', category: 'cast', role: 'character', name: 'Raincoat', status: 'needs_review'}];
    },
    writeReferenceState: async (next) => { writes += 1; state = next; },
    prepareReference: async () => ({}),
    request: async () => ({ok: true}),
    referenceChanged: () => {},
  };
  const client = new ReferenceClient(host);
  const out = await client.save(
    {
      request_id: 'req-24',
      prompt_id: 'prompt-24',
      asset_key: 'entity:e24',
      input_fingerprint: 'a'.repeat(64),
      state: 'complete',
      provenance: {frame: 0},
      images: [{prompt_id: 'prompt-24', batch_index: 0, file: {filename: 'e24.png'}, sha256: 'b'.repeat(64)}],
    },
    'ctx-1',
    {recovered: true},
  );
  assert.equal(out.state, 'complete');
  assert.equal(writes, 0, 'must not rewrite or throw when external sync already applied completion');
});
