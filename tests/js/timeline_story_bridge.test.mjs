import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {ProjectStoreClient} from '../../web/h3c_project_store.mjs';
import {STATUS_RETRY_DELAYS_MS, statusRetryDelay} from '../../web/h3c_render_watch.mjs';

const root = fileURLToPath(new URL('../..', import.meta.url));
const timelineSrc = fs.readFileSync(path.join(root, 'web/h3c_timeline.js'), 'utf8');
const storyShimSrc = fs.readFileSync(path.join(root, 'web/h3c_story.js'), 'utf8');
const studioSrc = fs.readFileSync(path.join(root, 'web/h3c_studio.mjs'), 'utf8');

test('timeline Story bridge uses from_box_id for ripple and applies partial results', () => {
  assert.match(timelineSrc, /rippleDownstream\(\{[\s\S]*?from_box_id:\s*fromBoxId/);
  assert.doesNotMatch(timelineSrc, /changed_box_id:/);
  assert.match(timelineSrc, /view\?\.state\s*!==\s*'done'\s*&&\s*view\?\.state\s*!==\s*'partial'/);
});

test('timeline persistence re-syncs projectStore on onConfigure and persists revision on forced load', () => {
  assert.match(timelineSrc, /this\.hook\('onConfigure'[\s\S]*?this\.saved\.sync\?\.\(\)/);
  assert.match(timelineSrc, /loadBtn\.onclick[\s\S]*?saveNow\(\{[\s\S]*?force:\s*true[\s\S]*?h3c_project_revision\s*=\s*res\.revision/);
});

test('legacy H3C_Story migration waits for configured shim or real content before setting h3c_story_migrated', () => {
  assert.match(storyShimSrc, /self\.configured\s*=\s*true/);
  assert.match(storyShimSrc, /migrateLegacyStoryOnce\(\)/);
  assert.match(timelineSrc, /if\s*\(changed\s*\|\|\s*hasAi\s*\|\|\s*legacy\.configured\)/);
  assert.match(storyShimSrc, /isDefaultUrl\s*=\s*base_url\s*===\s*'https:\/\/api\.openai\.com\/v1'/);
});

test('studio Story panel passes project_id/timeline_id to loadSettings and syncs form fields', () => {
  assert.match(studioSrc, /loadSettings\?\.\(\{\s*project_id:/);
  assert.match(studioSrc, /this\._storyInputs\s*=\s*\{/);
  assert.match(studioSrc, /refreshNativeStory\(\{\s*checkpoints:\s*false\s*\}\)/);
});

test('ProjectStoreClient re-binding on reopened workflow detects revision mismatch and force-save updates revision', async () => {
  let serverRevision = 5;
  const serverTimeline = {boxes: [{id: 'b1', prompt: 'Server draft'}]};
  const fetchImpl = async (url, init = {}) => {
    if ((init.method || 'GET') === 'GET' && url === '/h3c/projects/saved_proj_1') {
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({
          project: {id: 'saved_proj_1', revision: serverRevision, timeline: serverTimeline},
          checkpoints: [],
        }),
      };
    }
    if (init.method === 'POST' && url === '/h3c/projects/saved_proj_1/save') {
      const body = JSON.parse(init.body);
      assert.equal(body.expected_revision, undefined, 'force save omits expected_revision');
      serverRevision += 1;
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({id: 'saved_proj_1', revision: serverRevision, updated: 123}),
      };
    }
    return {ok: false, status: 404, text: async () => '{"error":"not found"}'};
  };

  const client = new ProjectStoreClient({fetchImpl, debounceMs: 5});
  // Constructor initially bound a fresh random ID, then onConfigure restores saved_proj_1 at canvas rev 3
  client.bind('ephemeral_init');
  client.bind('saved_proj_1', 3);
  const loaded = await client.loadProject('saved_proj_1');
  const mismatch = client.checkMismatch({boxes: [{id: 'b1', prompt: 'Older workflow'}]}, 3, loaded.project);
  assert.equal(mismatch.mismatch, true);
  assert.equal(mismatch.serverRevision, 5);

  const forced = await client.saveNow({title: 'T', sequence: 's', timeline: {boxes: []}, force: true});
  assert.equal(forced.revision, 6);
  assert.equal(client.revision, 6);
});

test('timeline live-sync wires WS push, focus/visibility/openStudio, visibility-gated poll, and cleans up on destroy', () => {
  assert.match(timelineSrc, /api\.addEventListener\('h3c-project-updated'/);
  assert.match(timelineSrc, /api\.removeEventListener\('h3c-project-updated'/);
  assert.match(timelineSrc, /window\.addEventListener\('focus'/);
  assert.match(timelineSrc, /window\.removeEventListener\('focus'/);
  assert.match(timelineSrc, /document\.addEventListener\('visibilitychange'/);
  assert.match(timelineSrc, /document\.removeEventListener\('visibilitychange'/);
  assert.match(timelineSrc, /openStudio\([\s\S]*?syncExternalUpdate\?\.\(/);
  assert.match(timelineSrc, /document\.hidden/);
  assert.match(timelineSrc, /Story changed externally/);
  assert.match(timelineSrc, /Keep external changes/);
  assert.match(timelineSrc, /Keep my local edits/);
  assert.match(timelineSrc, /Synced external update/);
  assert.match(timelineSrc, /loadBtn\.onclick\s*=\s*\(\)\s*=>\s*\{[\s\S]*?flushTyping\?\.\(\)/);
  assert.match(timelineSrc, /hasPersistedProject\s*=\s*\(\)\s*=>/);
  assert.match(timelineSrc, /projectStore\._inFlightSave/);
  assert.match(studioSrc, /loadProject\(expectedPid,\s*\{bind:\s*false\}\)/);
});

test('timeline refreshes on all RUN_ENDS and uses bounded retry backoff on transient status failures', () => {
  assert.deepEqual(STATUS_RETRY_DELAYS_MS, [3000, 6000, 12000]);
  assert.equal(statusRetryDelay(0), 3000);
  assert.equal(statusRetryDelay(1), 6000);
  assert.equal(statusRetryDelay(2), 12000);
  assert.equal(statusRetryDelay(3), null);
  assert.equal(statusRetryDelay(-1), null);

  assert.match(timelineSrc, /const RUN_ENDS = new Set\(\['execution_success', 'execution_error', 'execution_interrupted'\]\)/);
  assert.match(timelineSrc, /if \(RUN_ENDS\.has\(type\)\) \{[\s\S]*?host\.schedule\(0\);[\s\S]*?\}/);
  assert.match(timelineSrc, /schedule\(delay = 300, \{retry = false(?:, force = false)?\} = \{\}\) \{[\s\S]*?if \(!retry\) this\.statusRetries = 0;/);
  assert.match(timelineSrc, /catch \(error\) \{[\s\S]*?statusRetryDelay\(this\.statusRetries\)[\s\S]*?this\.schedule\(retryDelay, \{retry: true\}\)/);
});
