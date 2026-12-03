import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {ProjectStoreClient} from '../../web/h3c_project_store.mjs';
import {STATUS_RETRY_DELAYS_MS, statusRetryDelay} from '../../web/h3c_render_watch.mjs';
import {installDom} from '../web/fake_dom.mjs';

const root = fileURLToPath(new URL('../..', import.meta.url));
const timelineSrc = fs.readFileSync(path.join(root, 'web/h3c_timeline.js'), 'utf8');
const storyShimSrc = fs.readFileSync(path.join(root, 'web/h3c_story.js'), 'utf8');
const studioSrc = fs.readFileSync(path.join(root, 'web/h3c_studio.mjs'), 'utf8');
const iconsSrc = fs.readFileSync(path.join(root, 'web/h3c_icons.mjs'), 'utf8');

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

function extractTimelineHostMethod(src, name) {
  const start = src.search(new RegExp(`^  (?:async )?${name}\\(`, 'm'));
  assert.notEqual(start, -1, `TimelineHost.${name} must exist in web/h3c_timeline.js`);
  const openParen = src.indexOf('(', start);
  let parenDepth = 0;
  let bodyStart = -1;
  for (let i = openParen; i < src.length; i += 1) {
    if (src[i] === '(') parenDepth += 1;
    else if (src[i] === ')') {
      parenDepth -= 1;
      if (parenDepth === 0) {
        bodyStart = src.indexOf('{', i);
        break;
      }
    }
  }
  assert.notEqual(bodyStart, -1, `Could not find body for TimelineHost.${name}`);
  let depth = 0;
  for (let i = bodyStart; i < src.length; i += 1) {
    if (src[i] === '{') depth += 1;
    else if (src[i] === '}') {
      depth -= 1;
      if (depth === 0) return src.slice(start, i + 1);
    }
  }
  assert.fail(`Could not parse method body for TimelineHost.${name}`);
}

test('wand icon is registered in h3c_icons.mjs', async () => {
  assert.match(iconsSrc, /\bwand\s*:/);
  assert.match(iconsSrc, /\bsparkles\s*:/);
  installDom();
  const {icon} = await import('../../web/h3c_icons.mjs');
  const wandSvg = icon('wand');
  const moreSvg = icon('more');
  const sparklesSvg = icon('sparkles');
  const wandD = wandSvg.children[0]?.getAttribute('d');
  const moreD = moreSvg.children[0]?.getAttribute('d');
  const sparklesD = sparklesSvg.children[0]?.getAttribute('d');
  assert.ok(wandD && wandD.length > 0, 'wand icon renders an SVG path');
  assert.notEqual(wandD, moreD, 'wand icon must not fall back to more');
  assert.notEqual(wandD, sparklesD, 'wand icon must be distinct from sparkles');
});

test('timeline host exposes text-AI readiness, deduplicated refresh, abort-safe assistPromptField, and studio settings sync', () => {
  assert.match(timelineSrc, /this\.aiHttpReady\s*=\s*false;/);
  assert.match(timelineSrc, /this\._aiSettingsChecked\s*=\s*false;/);
  assert.match(timelineSrc, /this\._aiSettingsPromise\s*=\s*null;/);
  assert.match(timelineSrc, /hasTextAi\(\)\s*\{[\s\S]*?hasTextGenerator\(\)\s*\|\|\s*this\.aiHttpReady/);
  assert.match(timelineSrc, /setAiHttpReady\(/);
  assert.match(timelineSrc, /refreshTextAiStatus\(\)\s*\{[\s\S]*?this\._aiSettingsPromise/);
  assert.match(timelineSrc, /async assistPromptField\([\s\S]*?captureSnapshotForStory\(\)[\s\S]*?signal\?\.aborted/);
  assert.match(timelineSrc, /new TimelineEditor\(\{[\s\S]*?hasTextAi:\s*\(\)\s*=>\s*this\.hasTextAi\(\)[\s\S]*?refreshTextAiStatus:\s*\(\)\s*=>\s*this\.refreshTextAiStatus\(\)[\s\S]*?aiSettingsChecked:\s*\(\)\s*=>\s*this\._aiSettingsChecked[\s\S]*?assistPromptField:\s*\(payload,\s*opts\)\s*=>\s*this\.assistPromptField\(payload,\s*opts\)/);
  assert.match(studioSrc, /const applyAiResponse = \(res\) => \{[\s\S]*?host\.setAiHttpReady\?\.\(/);
  assert.match(studioSrc, /const saveAiBtn = [\s\S]*?\} else \{[\s\S]*?host\.setAiHttpReady\?\.\(/);
});

test('timeline host assistPromptField aborts before fetch if signal already aborted or aborted during snapshot capture', async () => {
  const methods = [
    extractTimelineHostMethod(timelineSrc, 'hasTextAi'),
    extractTimelineHostMethod(timelineSrc, 'setAiHttpReady'),
    extractTimelineHostMethod(timelineSrc, 'refreshTextAiStatus'),
    extractTimelineHostMethod(timelineSrc, 'assistPromptField'),
  ].join('\n');
  const HostProto = new Function(`return class { ${methods} };`)();

  // 1. Pre-aborted signal stops before snapshot capture and fetch
  let snapshotCalls = 0;
  let fetchCalls = 0;
  const host = new HostProto();
  host.projectId = 'proj_1';
  host.captureSnapshotForStory = async () => {
    snapshotCalls += 1;
    return {snapshot: {n1: {}}, timelineId: '12'};
  };
  host.storyClient = {
    assistPromptField: async (body, opts) => {
      fetchCalls += 1;
      return {ok: true, text: 'ok', backend: 'http', body, opts};
    },
  };

  const preAborted = new AbortController();
  preAborted.abort();
  await assert.rejects(
    () => host.assistPromptField({field_key: 'lighting', mode: 'generate'}, {signal: preAborted.signal}),
    err => err?.name === 'AbortError',
  );
  assert.equal(snapshotCalls, 0);
  assert.equal(fetchCalls, 0);

  // 2. Abort during captureSnapshotForStory stops before fetch
  const duringAbort = new AbortController();
  host.captureSnapshotForStory = async () => {
    snapshotCalls += 1;
    duringAbort.abort();
    return {snapshot: {n1: {}}, timelineId: '12'};
  };
  await assert.rejects(
    () => host.assistPromptField({field_key: 'lighting', mode: 'generate'}, {signal: duringAbort.signal}),
    err => err?.name === 'AbortError',
  );
  assert.equal(snapshotCalls, 1);
  assert.equal(fetchCalls, 0);

  // 3. Normal call forwards snapshot, timeline_id, project_id, and signal
  const liveCtrl = new AbortController();
  host.captureSnapshotForStory = async () => ({snapshot: {n1: {class_type: 'H3C_Timeline'}}, timelineId: '42'});
  const res = await host.assistPromptField({field_key: 'lighting', mode: 'generate'}, {signal: liveCtrl.signal});
  assert.equal(fetchCalls, 1);
  assert.deepEqual(res.body, {
    field_key: 'lighting',
    mode: 'generate',
    snapshot: {n1: {class_type: 'H3C_Timeline'}},
    timeline_id: '42',
    project_id: 'proj_1',
  });
  assert.equal(res.opts.signal, liveCtrl.signal);

  // 4. Readiness cache, deduplicated refresh, and render-on-flip behavior
  let promptRenders = 0;
  let loadCalls = 0;
  host.aiHttpReady = false;
  host._aiSettingsChecked = false;
  host._aiSettingsPromise = null;
  host.removed = false;
  host.node = {id: 42};
  host.hasTextGenerator = () => false;
  host.editor = {promptForm: {render: () => { promptRenders += 1; }}};
  host.storyClient.loadSettings = async (query) => {
    loadCalls += 1;
    assert.deepEqual(query, {project_id: 'proj_1', timeline_id: '42'});
    return {ok: true, settings: {base_url: 'https://api.example.com/v1', model: 'gpt-4.1'}};
  };

  assert.equal(host.hasTextAi(), false);
  const [r1, r2] = await Promise.all([host.refreshTextAiStatus(), host.refreshTextAiStatus()]);
  assert.equal(r1, true);
  assert.equal(r2, true);
  assert.equal(loadCalls, 1, 'concurrent refreshTextAiStatus calls are deduplicated');
  assert.equal(host._aiSettingsChecked, true);
  assert.equal(host.hasTextAi(), true);
  assert.equal(promptRenders, 1, 'renders once when aiHttpReady flips false -> true');

  host.setAiHttpReady(true);
  assert.equal(promptRenders, 1, 'does not re-render when aiHttpReady does not flip');

  host.setAiHttpReady(false);
  assert.equal(promptRenders, 2, 're-renders when aiHttpReady flips true -> false');

  // Failure still marks _aiSettingsChecked = true
  host._aiSettingsChecked = false;
  host.storyClient.loadSettings = async () => { throw new Error('network down'); };
  const r3 = await host.refreshTextAiStatus();
  assert.equal(r3, false);
  assert.equal(host._aiSettingsChecked, true);
});
