import {test} from 'node:test';
import assert from 'node:assert/strict';
import {
  StoryClient,
  outline,
  expandClip,
  rippleDownstream,
  chunkEdit,
  draftBridge,
  assistPromptField,
  pollJob,
  cancel,
  getTemplates,
  loadSettings,
  saveSettings,
} from '../../web/h3c_story_client.mjs';
import {
  parseState,
  serialize,
  markDownstreamOutdated,
} from '../../web/h3c_timeline_model.mjs';

function mockFetch(handler) {
  const calls = [];
  const fetchImpl = async (url, init = {}) => {
    const method = (init.method || 'GET').toUpperCase();
    const body = init.body ? JSON.parse(init.body) : undefined;
    calls.push({url, method, body, signal: init.signal});
    const res = await handler({url, method, body, signal: init.signal});
    const status = res.status ?? 200;
    const data = res.data ?? res;
    return {
      ok: status >= 200 && status < 300,
      status,
      text: async () => JSON.stringify(data),
      json: async () => data,
    };
  };
  return {fetchImpl, calls};
}

test('story client exports call outline, expandClip, rippleDownstream, pollJob, cancel, templates and settings', async () => {
  let pollCount = 0;
  const {fetchImpl, calls} = mockFetch(({url, method, body}) => {
    if (method === 'POST' && url === '/h3c/story/outline') {
      return {data: {ok: true, job: 'j-outline', kind: 'outline'}};
    }
    if (method === 'POST' && url === '/h3c/story/expand') {
      return {data: {ok: true, job: 'j-expand', kind: 'expand'}};
    }
    if (method === 'POST' && url === '/h3c/story/ripple') {
      return {data: {ok: true, job: 'j-ripple', kind: 'ripple'}};
    }
    if (method === 'GET' && url === '/h3c/story/job?id=j-outline') {
      pollCount += 1;
      if (pollCount === 1) return {data: {id: 'j-outline', state: 'running', progress: 'Outlining...'}};
      return {data: {id: 'j-outline', state: 'done', progress: 'Done.', result: {beats: [{box_id: 'b1', beat: 'Hi'}]}}};
    }
    if (method === 'POST' && url === '/h3c/story/cancel') {
      return {data: {ok: true, cancelled: body.job}};
    }
    if (method === 'GET' && url === '/h3c/story/templates') {
      return {data: {folder: '/tmp/tpl', templates: [], examples: [{id: 'example:music-video.md', name: 'Music Video'}]}};
    }
    if (method === 'GET' && url.startsWith('/h3c/story/settings')) {
      return {data: {ok: true, settings: {base_url: '', model: '', preferred_backend: 'auto'}, active_backend: 'comfy_node'}};
    }
    if (method === 'POST' && url === '/h3c/story/settings') {
      return {data: {ok: true, settings: {...body}, active_backend: 'http'}};
    }
    return {status: 404, data: {error: 'unexpected route ' + url}};
  });

  const outJob = await outline({project_id: 'p1', timeline: {boxes: []}, total_seconds: 12}, {fetchImpl});
  assert.equal(outJob.job, 'j-outline');

  const progressUpdates = [];
  const finalView = await pollJob('j-outline', view => progressUpdates.push(view.progress), {fetchImpl, intervalMs: 5});
  assert.equal(finalView.state, 'done');
  assert.deepEqual(progressUpdates, ['Outlining...', 'Done.']);

  const expJob = await expandClip({project_id: 'p1', timeline: {boxes: []}, box_id: 'b1', force: false}, {fetchImpl});
  assert.equal(expJob.job, 'j-expand');

  const ripJob = await rippleDownstream({project_id: 'p1', timeline: {boxes: []}, from_box_id: 'b1', include_protected: false}, {fetchImpl});
  assert.equal(ripJob.job, 'j-ripple');

  const cancelled = await cancel('j-ripple', {fetchImpl});
  assert.equal(cancelled.ok, true);

  const templates = await getTemplates({fetchImpl});
  assert.equal(templates.examples.length, 1);

  const loaded = await loadSettings({project_id: 'p1', timeline_id: '3'}, {fetchImpl});
  assert.equal(loaded.active_backend, 'comfy_node');

  const saved = await saveSettings({base_url: 'https://api.example.com/v1', model: 'm1', preferred_backend: 'http'}, {fetchImpl});
  assert.equal(saved.active_backend, 'http');

  // StoryClient wrapper shares fetchImpl across calls
  const client = new StoryClient({fetchImpl, pollIntervalMs: 5});
  const tpl2 = await client.getTemplates();
  assert.equal(tpl2.examples[0].id, 'example:music-video.md');

  assert.equal(calls[0].url, '/h3c/story/outline');
  assert.equal(calls[3].url, '/h3c/story/expand');
  assert.equal(calls[4].url, '/h3c/story/ripple');
  assert.equal(calls[5].url, '/h3c/story/cancel');
  assert.equal(calls[7].url, '/h3c/story/settings?project_id=p1&timeline_id=3');
});

test('story client surfaces server error on ok:false responses', async () => {
  const {fetchImpl} = mockFetch(() => ({data: {ok: false, error: 'A story job is already running.'}}));
  await assert.rejects(() => expandClip({box_id: 'b1'}, {fetchImpl}), /already running/);
});

test('story client exports and StoryClient methods call chunk-edit and bridge-draft', async () => {
  const {fetchImpl, calls} = mockFetch(({url, method, body}) => {
    if (method === 'POST' && url === '/h3c/story/chunk-edit') {
      return {
        data: {
          ok: true,
          prompt: `In @chunk, ${body.instruction}`,
          exit_mode: 'continue_to_end',
          audio_mode: 'regenerate',
          loosen_ref: true,
          note: 'Recommended continue_to_end.',
          media_route: {mode: 'video', reason: 'Qwen 3.5/3.8 detected · sending chunk video (2fps)', clip_name: 'qwen3.5'},
        },
      };
    }
    if (method === 'POST' && url === '/h3c/story/bridge-draft') {
      return {
        data: {
          ok: true,
          prompt: `Smooth transition from ${body.before_box_id} to ${body.after_box_id}.`,
          note: 'Matches lighting and camera motion.',
        },
      };
    }
    return {status: 404, data: {error: 'unexpected route ' + url}};
  });

  const directChunk = await chunkEdit({
    timeline: {boxes: []},
    sequence: 'demo',
    box_id: 'b1',
    patch_id: 'p1',
    instruction: 'turn around and speak',
    history: [],
    chunk_media_mode: 'auto',
  }, {fetchImpl});
  assert.equal(directChunk.ok, true);
  assert.equal(directChunk.exit_mode, 'continue_to_end');
  assert.equal(directChunk.loosen_ref, true);
  assert.equal(directChunk.media_route.mode, 'video');

  const directBridge = await draftBridge({
    timeline: {boxes: []},
    sequence: 'demo',
    before_box_id: 'b1',
    after_box_id: 'b2',
  }, {fetchImpl});
  assert.equal(directBridge.ok, true);
  assert.match(directBridge.prompt, /b1 to b2/);

  const client = new StoryClient({fetchImpl});
  const viaClientChunk = await client.chunkEdit({box_id: 'b1', patch_id: 'p1', instruction: 'add fog'});
  assert.match(viaClientChunk.prompt, /@chunk, add fog/);
  const viaClientBridge = await client.draftBridge({before_box_id: 'b2', after_box_id: 'b3'});
  assert.match(viaClientBridge.prompt, /b2 to b3/);

  assert.deepEqual(calls.map(c => `${c.method} ${c.url}`), [
    'POST /h3c/story/chunk-edit',
    'POST /h3c/story/bridge-draft',
    'POST /h3c/story/chunk-edit',
    'POST /h3c/story/bridge-draft',
  ]);

  const {fetchImpl: errFetch} = mockFetch(() => ({data: {ok: false, error: 'Patch not found.'}}));
  await assert.rejects(() => new StoryClient({fetchImpl: errFetch}).chunkEdit({box_id: 'b1'}), /Patch not found/);
  await assert.rejects(() => new StoryClient({fetchImpl: errFetch}).draftBridge({before_box_id: 'b1', after_box_id: 'b2'}), /Patch not found/);
});

test('timeline model preserves living-beat story fields and marks downstream clips outdated until new_scene', () => {
  const raw = JSON.stringify({
    version: 1,
    prompt: 'Cinematic 35mm',
    story: {
      title: 'Midnight Train',
      premise: 'Two strangers share a compartment.',
      rules: 'Natural warm lighting.',
      template: 'example:music-video.md',
      idea_images: [{label: 'Train', file: {filename: 't.png', subfolder: '', type: 'input'}}],
      continuity_notes: 'Rain streaks on window.',
    },
    boxes: [
      {id: 'c1', frames: 107, prompt: 'P1', seed: 1, cut: false, first: '', last: '', beat: 'B1', ending_summary: 'E1', prompt_origin: 'ai', story_outdated: false},
      {id: 'c2', frames: 102, prompt: 'P2', seed: 2, cut: false, first: '', last: '', beat: 'B2', ending_summary: 'E2', prompt_origin: 'manual'},
      {id: 'c3', frames: 102, prompt: 'P3', seed: 3, cut: true, first: '', last: '', beat: 'B3', prompt_origin: 'ai'},
      {id: 'c4', frames: 107, prompt: 'P4', seed: 4, cut: true, new_scene: true, first: '', last: '', beat: 'B4'},
    ],
  });

  const state = parseState(raw);
  assert.equal(state.story.title, 'Midnight Train');
  assert.equal(state.story.premise, 'Two strangers share a compartment.');
  assert.equal(state.story.idea_images.length, 1);
  assert.equal(state.boxes[0].beat, 'B1');
  assert.equal(state.boxes[0].ending_summary, 'E1');
  assert.equal(state.boxes[1].prompt_origin, 'manual');

  const flagged = markDownstreamOutdated(state, 'c1');
  assert.deepEqual(flagged, ['c2', 'c3']);
  assert.equal(state.boxes[0].story_outdated, undefined);
  assert.equal(state.boxes[1].story_outdated, true);
  assert.equal(state.boxes[2].story_outdated, true);
  assert.equal(state.boxes[3].story_outdated, undefined);

  const roundTripped = parseState(serialize(state));
  assert.deepEqual(roundTripped.story, state.story);
  assert.equal(roundTripped.boxes[0].beat, 'B1');
  assert.equal(roundTripped.boxes[0].ending_summary, 'E1');
  assert.equal(roundTripped.boxes[1].prompt_origin, 'manual');
  assert.equal(roundTripped.boxes[1].story_outdated, true);
  assert.equal(roundTripped.boxes[2].story_outdated, true);
  assert.equal(roundTripped.boxes[3].story_outdated, undefined);
});

test('story client assistPromptField hits /h3c/prompt/field-assist and forwards AbortSignal', async () => {
  const {fetchImpl, calls} = mockFetch(({url, method, body}) => {
    if (method === 'POST' && (url === '/h3c/prompt/field-assist' || url === 'http://127.0.0.1:8188/h3c/prompt/field-assist')) {
      return {data: {ok: true, text: 'Warm rim light', backend: 'http', echo_key: body.field_key}};
    }
    return {status: 404, data: {error: 'unexpected route ' + url}};
  });

  const controller = new AbortController();
  const payload = {field_key: 'lighting', mode: 'generate', context: {prompt: '[Shot 1] Rain.'}};

  const direct = await assistPromptField(payload, {fetchImpl, signal: controller.signal});
  assert.equal(direct.ok, true);
  assert.equal(direct.text, 'Warm rim light');
  assert.equal(direct.backend, 'http');
  assert.equal(calls[0].url, '/h3c/prompt/field-assist');
  assert.equal(calls[0].method, 'POST');
  assert.equal(calls[0].signal, controller.signal);

  const client = new StoryClient({fetchImpl});
  const viaDefaultClient = await client.assistPromptField(payload, {signal: controller.signal});
  assert.equal(viaDefaultClient.text, 'Warm rim light');
  assert.equal(calls[1].url, '/h3c/prompt/field-assist');
  assert.equal(calls[1].signal, controller.signal);

  const customOriginClient = new StoryClient({fetchImpl, baseUrl: 'http://127.0.0.1:8188/h3c/story'});
  const viaCustomOrigin = await customOriginClient.assistPromptField(payload);
  assert.equal(viaCustomOrigin.text, 'Warm rim light');
  assert.equal(calls[2].url, 'http://127.0.0.1:8188/h3c/prompt/field-assist');

  const {fetchImpl: busyFetch} = mockFetch(() => ({
    status: 409,
    data: {ok: false, error: 'Another AI prompt request is already running.'},
  }));
  await assert.rejects(
    () => new StoryClient({fetchImpl: busyFetch}).assistPromptField(payload),
    /Another AI prompt request is already running\./,
  );
});
