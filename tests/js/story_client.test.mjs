import {test} from 'node:test';
import assert from 'node:assert/strict';
import {
  StoryClient,
  outline,
  expandClip,
  rippleDownstream,
  writeStory,
  generateCast,
  formatCastChanges,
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
  defaultStoryMeta,
  parseStoryMeta,
  isStarterBlankTimeline,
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

test('story client writeStory and generateCast hit /h3c/story/write and /h3c/story/cast, and formatCastChanges formats summaries', async () => {
  const {fetchImpl, calls} = mockFetch(({url, method, body}) => {
    if (method === 'POST' && url === '/h3c/story/write') {
      return {data: {ok: true, job_id: 'j-write', status: 'running', echo: body}};
    }
    if (method === 'POST' && url === '/h3c/story/cast') {
      return {data: {ok: true, job_id: 'j-cast', status: 'running', echo: body}};
    }
    return {status: 404, data: {error: 'unexpected route ' + url}};
  });

  const w = await writeStory({timeline: {boxes: []}, total_seconds: 30, pacing: 'fast', update_cast: true}, {fetchImpl});
  assert.equal(w.job_id, 'j-write');
  assert.equal(Object.hasOwn(calls[0].body, 'replace_existing'), false, 'writeStory omits replace_existing when not provided');
  const c = await generateCast({timeline: {boxes: []}, mode: 'sync', bind_clips: true}, {fetchImpl});
  assert.equal(c.job_id, 'j-cast');

  const client = new StoryClient({fetchImpl});
  const w2 = await client.writeStory({timeline: {boxes: []}, scope: 'empty_prompts', replace_existing: false});
  const w3 = await client.writeStory({timeline: {boxes: []}, scope: 'full', replace_existing: true});
  const c2 = await client.generateCast({timeline: {boxes: []}, instruction: 'Add Detective Nox', mode: 'generate'});
  assert.equal(w2.job_id, 'j-write');
  assert.equal(w3.job_id, 'j-write');
  assert.equal(c2.job_id, 'j-cast');

  assert.deepEqual(calls.map((x) => `${x.method} ${x.url}`), [
    'POST /h3c/story/write',
    'POST /h3c/story/cast',
    'POST /h3c/story/write',
    'POST /h3c/story/write',
    'POST /h3c/story/cast',
  ]);
  assert.equal(calls[2].body.replace_existing, false);
  assert.equal(calls[3].body.replace_existing, true);

  // outline also preserves tri-state replace_existing without injecting a default
  const {fetchImpl: outlineFetch, calls: outlineCalls} = mockFetch(({body}) => ({
    data: {ok: true, job: 'j-out-tri', echo: body},
  }));
  await outline({timeline: {boxes: []}, total_seconds: 15}, {fetchImpl: outlineFetch});
  await outline({timeline: {boxes: []}, total_seconds: 15, replace_existing: true}, {fetchImpl: outlineFetch});
  await outline({timeline: {boxes: []}, total_seconds: 15, replace_existing: false}, {fetchImpl: outlineFetch});
  assert.equal(Object.hasOwn(outlineCalls[0].body, 'replace_existing'), false, 'outline omits replace_existing when not provided');
  assert.equal(outlineCalls[1].body.replace_existing, true);
  assert.equal(outlineCalls[2].body.replace_existing, false);

  assert.equal(formatCastChanges(null), '');
  assert.equal(formatCastChanges({created: [], updated: [], removed: [], style_updated: false}), '');
  assert.equal(
    formatCastChanges({created: ['Mara', 'Harbor'], updated: ['Lantern'], removed: ['Extra'], style_updated: true}),
    'Created 2 cast (Mara, Harbor), updated 1 (Lantern), removed 1 (Extra), style updated',
  );
});

test('timeline model parses, clamps, defaults, and round-trips expanded story fields and detects starter blank timelines', () => {
  const defaults = defaultStoryMeta();
  assert.equal(defaults.total_seconds, 0);
  assert.equal(defaults.pacing, 'auto');
  assert.equal(defaults.clip_count, 0);
  assert.equal(defaults.dialogue_mode, 'auto');
  assert.equal(defaults.dialogue_language, '');
  assert.equal(defaults.audio_mood, '');
  assert.equal(defaults.prompt_detail, 'standard');

  const clamped = parseStoryMeta({
    title: 'Neon Rain',
    premise: 'A courier races dawn.',
    total_seconds: 9999,
    pacing: 'invalid_val',
    clip_count: 500,
    dialogue_mode: 'dialogue',
    dialogue_language: 'Spanish',
    audio_mood: 'Synth noir rain',
    prompt_detail: 'advanced',
  });
  assert.equal(clamped.total_seconds, 600);
  assert.equal(clamped.pacing, 'auto');
  assert.equal(clamped.clip_count, 100);
  assert.equal(clamped.dialogue_mode, 'dialogue');
  assert.equal(clamped.dialogue_language, 'Spanish');
  assert.equal(clamped.audio_mood, 'Synth noir rain');
  assert.equal(clamped.prompt_detail, 'advanced');

  // Round-trip via parseState / serialize preserves non-default story fields and omits defaults
  const state = parseState(JSON.stringify({
    version: 1,
    prompt: '',
    story: {
      title: 'Neon Rain',
      premise: 'A courier races dawn.',
      total_seconds: 45,
      pacing: 'balanced',
      clip_count: 8,
      dialogue_mode: 'minimal',
      dialogue_language: 'English',
      audio_mood: 'Rain & pulse',
      prompt_detail: 'advanced',
    },
    boxes: [{id: 'b1', frames: 96, prompt: '', beat: '', seed: 1}],
  }));
  const roundTripped = parseState(serialize(state));
  assert.equal(roundTripped.story.total_seconds, 45);
  assert.equal(roundTripped.story.pacing, 'balanced');
  assert.equal(roundTripped.story.clip_count, 8);
  assert.equal(roundTripped.story.dialogue_mode, 'minimal');
  assert.equal(roundTripped.story.dialogue_language, 'English');
  assert.equal(roundTripped.story.audio_mood, 'Rain & pulse');
  assert.equal(roundTripped.story.prompt_detail, 'advanced');

  // Starter blank detection
  assert.equal(isStarterBlankTimeline({boxes: []}), true);
  assert.equal(isStarterBlankTimeline({boxes: [{id: 'b1', prompt: '', beat: ''}]}), true);
  assert.equal(isStarterBlankTimeline({boxes: [{id: 'b1', prompt: 'A quiet harbor.', beat: ''}]}), false);
  assert.equal(isStarterBlankTimeline({boxes: [{id: 'b1', prompt: '', beat: 'Opening wide shot'}]}), false);
  assert.equal(
    isStarterBlankTimeline({boxes: [{id: 'b1', prompt: '', beat: ''}]}, () => ({status: 'done'})),
    false,
  );
  assert.equal(isStarterBlankTimeline({boxes: [{id: 'b1', prompt: ''}, {id: 'b2', prompt: ''}]}), false);
});

test('request attaches HTTP err.status on non-2xx responses', async () => {
  const {fetchImpl} = mockFetch(() => ({status: 503, data: {error: 'Service unavailable'}}));
  await assert.rejects(
    () => getTemplates({fetchImpl}),
    (err) => err instanceof Error && err.status === 503 && /Service unavailable/.test(err.message),
  );
});

test('pollJob recovers from consecutive 502, 503, 504, 429 and network errors with exponential backoff and cap', async () => {
  let attempt = 0;
  const delays = [];
  const progress = [];
  const fetchImpl = async () => {
    attempt += 1;
    if (attempt === 1) return {ok: false, status: 502, text: async () => JSON.stringify({error: 'Bad gateway'})};
    if (attempt === 2) return {ok: false, status: 503, text: async () => JSON.stringify({error: 'Unavailable'})};
    if (attempt === 3) throw new TypeError('Failed to fetch');
    if (attempt === 4) return {ok: false, status: 504, text: async () => JSON.stringify({error: 'Gateway timeout'})};
    if (attempt === 5) return {ok: false, status: 429, text: async () => JSON.stringify({error: 'Too many requests'})};
    return {
      ok: true,
      status: 200,
      text: async () => JSON.stringify({id: 'j-recover', state: 'done', progress: 'Done.'}),
    };
  };

  const view = await pollJob('j-recover', (v) => progress.push(v), {
    fetchImpl,
    intervalMs: 250,
    maxTransientRetries: 5,
    maxBackoffMs: 5000,
    sleepImpl: async (ms) => { delays.push(ms); },
  });

  assert.equal(view.state, 'done');
  assert.equal(attempt, 6);
  // Exponential backoff: 250*2, 250*4, 250*8, 250*16, capped at 5000
  assert.deepEqual(delays, [500, 1000, 2000, 4000, 5000]);
  assert.equal(progress.length, 6);
  for (let i = 0; i < 5; i += 1) {
    assert.equal(progress[i].reconnecting, true);
    assert.equal(progress[i].retry, i + 1);
    assert.equal(progress[i].max_retries, 5);
    assert.match(progress[i].progress, /reconnecting/i);
  }
  assert.equal(progress[5].state, 'done');
});

test('pollJob resets consecutive error counter after any successful poll', async () => {
  const sequence = [
    {ok: false, status: 502, error: 'Bad gateway'},
    {ok: false, status: 503, error: 'Unavailable'},
    {ok: true, status: 200, data: {id: 'j-reset', state: 'running', progress: 'Halfway'}},
    {ok: false, status: 502, error: 'Bad gateway again'},
    {ok: false, status: 503, error: 'Unavailable again'},
    {ok: true, status: 200, data: {id: 'j-reset', state: 'done', progress: 'Finished'}},
  ];
  let idx = 0;
  const delays = [];
  const fetchImpl = async () => {
    const step = sequence[idx++];
    return {
      ok: step.ok,
      status: step.status,
      text: async () => JSON.stringify(step.ok ? step.data : {error: step.error}),
    };
  };

  const view = await pollJob('j-reset', null, {
    fetchImpl,
    intervalMs: 100,
    maxTransientRetries: 2,
    sleepImpl: async (ms) => { delays.push(ms); },
  });

  assert.equal(view.state, 'done');
  // 2 errors (200, 400) -> 1 running poll (100) -> 2 errors (200, 400) -> done
  assert.deepEqual(delays, [200, 400, 100, 200, 400]);
});

test('pollJob fails fast on permanent 404 error without retrying', async () => {
  let calls = 0;
  const delays = [];
  const {fetchImpl} = mockFetch(() => {
    calls += 1;
    return {status: 404, data: {error: 'Job not found'}};
  });

  await assert.rejects(
    () => pollJob('j-missing', null, {
      fetchImpl,
      intervalMs: 10,
      maxTransientRetries: 5,
      sleepImpl: async (ms) => { delays.push(ms); },
    }),
    (err) => err.status === 404 && /Job not found/.test(err.message),
  );
  assert.equal(calls, 1);
  assert.deepEqual(delays, []);
});

test('pollJob aborts immediately on AbortSignal during poll or retry backoff', async () => {
  const preAborted = new AbortController();
  preAborted.abort(new Error('User cancelled'));
  let preCalls = 0;
  const {fetchImpl: preFetch} = mockFetch(() => {
    preCalls += 1;
    return {data: {id: 'j-abort', state: 'running'}};
  });
  await assert.rejects(
    () => pollJob('j-abort', null, {fetchImpl: preFetch, signal: preAborted.signal}),
    /User cancelled/,
  );
  assert.equal(preCalls, 0);

  // Abort mid-backoff after a transient 503
  const midController = new AbortController();
  let midCalls = 0;
  const fetchImpl = async () => {
    midCalls += 1;
    return {ok: false, status: 503, text: async () => JSON.stringify({error: 'Unavailable'})};
  };
  const pending = pollJob('j-abort-mid', () => {
    midController.abort(new Error('Cancelled mid-retry'));
  }, {
    fetchImpl,
    intervalMs: 5000,
    signal: midController.signal,
  });
  await assert.rejects(() => pending, /Cancelled mid-retry/);
  assert.equal(midCalls, 1);
});

test('pollJob throws after exceeding maxTransientRetries', async () => {
  let calls = 0;
  const delays = [];
  const fetchImpl = async () => {
    calls += 1;
    return {ok: false, status: 503, text: async () => JSON.stringify({error: 'Still unavailable'})};
  };

  await assert.rejects(
    () => pollJob('j-exhaust', null, {
      fetchImpl,
      intervalMs: 50,
      maxTransientRetries: 3,
      sleepImpl: async (ms) => { delays.push(ms); },
    }),
    (err) => err.status === 503 && /Still unavailable/.test(err.message),
  );
  // 1 initial attempt + 3 retries = 4 calls, 3 sleeps before the 4th failure throws
  assert.equal(calls, 4);
  assert.deepEqual(delays, [100, 200, 400]);
});

