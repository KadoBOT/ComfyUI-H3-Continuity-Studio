import test from 'node:test';
import assert from 'node:assert/strict';
import {registerHooks} from 'node:module';
import {installDom} from './fake_dom.mjs';

installDom();
const proto = Object.getPrototypeOf(document.createElement('div'));
proto.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100});
if (!('validity' in proto)) Object.defineProperty(proto, 'validity', {get: () => ({valid: true})});
proto.querySelectorAll ??= () => [];
proto.querySelector ??= () => null;
proto.setCustomValidity ??= () => {};
proto.focus ??= () => {};

// In-memory stub for ComfyUI core scripts so real h3c_timeline.js and h3c_story.js can run in Node.
const comfyMock = globalThis.__h3cPerfComfyMock = {
  fetchCalls: [],
  fetchHandler: null,
  extensions: [],
  listeners: new Map(),
  rootGraph: null,
  autosave: true,
  graphToPrompt: async () => ({output: {}, workflow: {nodes: []}}),
  reset() {
    this.fetchCalls = [];
    this.fetchHandler = null;
    this.rootGraph = null;
    this.autosave = true;
  },
};

registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier.endsWith('/scripts/app.js')) return {shortCircuit: true, url: 'h3c-mock://app.js'};
    if (specifier.endsWith('/scripts/api.js')) return {shortCircuit: true, url: 'h3c-mock://api.js'};
    return nextResolve(specifier, context);
  },
  load(url, context, nextLoad) {
    if (url === 'h3c-mock://app.js') {
      return {
        shortCircuit: true,
        format: 'module',
        source: `
          const m = globalThis.__h3cPerfComfyMock;
          export const app = {
            get rootGraph() { return m.rootGraph; },
            get graph() { return m.rootGraph; },
            canvas: { pause_rendering: false, setDirty() {} },
            ui: { settings: { getSettingValue() { return m.autosave; }, setSettingValue() {} } },
            registerExtension(ext) { m.extensions.push(ext); },
            graphToPrompt: (...args) => m.graphToPrompt(...args),
          };
        `,
      };
    }
    if (url === 'h3c-mock://api.js') {
      return {
        shortCircuit: true,
        format: 'module',
        source: `
          const m = globalThis.__h3cPerfComfyMock;
          export const api = {
            clientId: 'test-client',
            apiURL(path) { return path; },
            addEventListener(type, fn) {
              if (!m.listeners.has(type)) m.listeners.set(type, new Set());
              m.listeners.get(type).add(fn);
            },
            removeEventListener(type, fn) { m.listeners.get(type)?.delete(fn); },
            async fetchApi(url, options = {}) {
              m.fetchCalls.push({url, options});
              if (m.fetchHandler) return m.fetchHandler(url, options);
              return { ok: true, status: 200, json: async () => ({ok: true}), text: async () => '{"ok":true}' };
            },
          };
        `,
      };
    }
    return nextLoad(url, context);
  },
});

const model = await import('../../web/h3c_timeline_model.mjs');
const {TakesClient, TakesPanel} = await import('../../web/h3c_takes.mjs');
const {FrameImages} = await import('../../web/h3c_frame_images.mjs');
const {CastPage} = await import('../../web/h3c_cast.mjs');
const {SavedState, equal} = await import('../../web/h3c_saved_state.mjs');
const {ImageJobClient} = await import('../../web/h3c_image_jobs.mjs');
const {confirmRegeneration} = await import('../../web/h3c_regeneration.mjs');
const {TimelineHost} = await import('../../web/h3c_timeline.js');
const {StoryHost} = await import('../../web/h3c_story.js');
const {Studio} = await import('../../web/h3c_studio.mjs');

function deferred() {
  let resolve, reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return {promise, resolve, reject};
}

function makeHostStub(timelineObj) {
  const widget = {name: 'timeline', value: JSON.stringify(timelineObj)};
  const nameWidget = {name: 'name', value: 'seq_perf'};
  const settingWidgets = [
    {name: 'width', value: 768},
    {name: 'height', value: 448},
    {name: 'context_frames', value: 39},
    {name: 'carry_audio', value: true},
    {name: 'ref_image_size', value: 768},
    {name: 'audio_context_frames', value: 39},
  ];
  const graph = {_version: 1, id: 'g1', extra: {}, links: new Map(), getNodeById: () => null, _nodes: []};
  const node = {id: 1, type: 'H3C_Timeline', graph, inputs: [], outputs: [], widgets: [nameWidget, widget, ...settingWidgets], properties: {}};
  const host = Object.create(TimelineHost.prototype);
  const statuses = [];
  const state = model.parseState(widget.value);
  Object.assign(host, {
    node,
    widget,
    request: 0,
    removed: false,
    stillTimer: 1,
    referenceTimer: 1,
    saved: {
      ready: Promise.resolve(),
      flushed: 0,
      dirty: false,
      hasUnsavedChanges() { return this.dirty; },
      async flush() { this.flushed += 1; },
    },
    history: {capture() {}},
    editor: {
      state,
      editRevision: 1,
      stale: false,
      status: null,
      lastGoodStatus: null,
      setStatus(s) {
        if (s && !s.ok && this.lastGoodStatus) s = {...this.lastGoodStatus, unavailable: s.error};
        else if (s?.ok) this.lastGoodStatus = s;
        this.status = s;
        this.stale = false;
        statuses.push(s);
      },
      markStale() { this.stale = true; },
    },
    takesClient: new TakesClient(async (url, body, {signal} = {}) => {
      const res = await (await import('h3c-mock://api.js')).api.fetchApi(url, {
        method: 'POST', headers: {'Content-Type': 'application/json'}, signal,
        body: JSON.stringify({...host.requestBody(), ...body}),
      });
      return res.json();
    }, {listKey: (body) => JSON.stringify([host.requestBody(), body])}),
  });
  return {host, widget, statuses, graph};
}

// 1. TimelineHost.refresh() single-flight coalescing & abort + readBoundary reuse
test('TimelineHost.refresh coalesces identical in-flight status and aborts superseded status without losing lastGoodStatus', async () => {
  comfyMock.reset();
  const pending = [];
  comfyMock.fetchHandler = (url, options) => new Promise((resolve, reject) => {
    const entry = {url, options, resolve, reject, aborted: false};
    options.signal?.addEventListener('abort', () => {
      entry.aborted = true;
      reject(new DOMException('Aborted', 'AbortError'));
    });
    pending.push(entry);
  });

  const {host, widget, statuses} = makeHostStub({
    version: 1, prompt: '', boxes: [{id: 'b1', frames: 48, prompt: 'First.'}],
  });

  // Two concurrent refreshes for the exact same payload coalesce to ONE HTTP request.
  const r1 = host.refresh();
  const r2 = host.refresh();
  await Promise.resolve();
  assert.equal(pending.length, 1, 'identical in-flight status must coalesce');
  assert.equal(pending[0].url, '/h3c/timeline/status');

  const okStatus1 = {ok: true, boxes: [{id: 'b1', status: 'done'}]};
  pending[0].resolve({ok: true, status: 200, json: async () => okStatus1});
  await Promise.all([r1, r2]);
  assert.equal(statuses.length, 1);
  assert.equal(host.editor.status, okStatus1);

  // Start a refresh, then change the timeline and start a second refresh -> first is aborted, lastGoodStatus stays intact.
  widget.value = JSON.stringify({version: 1, prompt: '', boxes: [{id: 'b1', frames: 48, prompt: 'Edit 1.'}]});
  const r3 = host.refresh();
  await Promise.resolve();
  assert.equal(pending.length, 2);

  widget.value = JSON.stringify({version: 1, prompt: '', boxes: [{id: 'b1', frames: 48, prompt: 'Edit 2.'}]});
  const r4 = host.refresh();
  await Promise.resolve();
  assert.equal(pending.length, 3);
  assert.equal(pending[1].aborted, true, 'superseded status fetch must be aborted');
  assert.equal(pending[2].aborted, false);

  await r3;
  // Aborted refresh must NOT flash {ok: false, unavailable} over lastGoodStatus.
  assert.equal(host.editor.status, okStatus1);

  const okStatus2 = {ok: true, boxes: [{id: 'b1', status: 'outdated'}]};
  pending[2].resolve({ok: true, status: 200, json: async () => okStatus2});
  await r4;
  assert.equal(host.editor.status, okStatus2);
  assert.equal(host.takesClient.inFlight.size, 0, 'TakesClient.watch settles cleanly after abort and resolve');
});

test('TimelineHost.readBoundary reuses fresh matching editor.status, dedupes takes list, and aborts via signal', async () => {
  comfyMock.reset();
  const calls = [];
  comfyMock.fetchHandler = async (url, options) => {
    calls.push({url, body: JSON.parse(options.body), signal: options.signal});
    if (url === '/h3c/timeline/status') {
      return {ok: true, status: 200, json: async () => ({ok: true, boxes: [
        {id: 'a', status: 'done', video: {file: {filename: 'a.mp4', v: 't1'}}, thumb: {filename: 'a.png', v: 't1'}},
        {id: 'b', status: 'next'},
      ]})};
    }
    if (url === '/h3c/timeline/takes') {
      return {ok: true, status: 200, json: async () => ({ok: true, box: {in_use: {created: 't1'}, takes: []}})};
    }
    return {ok: true, status: 200, json: async () => ({ok: true})};
  };

  const {host} = makeHostStub({
    version: 1, prompt: '', boxes: [{id: 'a', frames: 48, prompt: 'A.'}, {id: 'b', frames: 48, prompt: 'B.'}],
  });

  // Prime fresh status via refresh().
  await host.refresh();
  assert.equal(calls.filter(c => c.url === '/h3c/timeline/status').length, 1);

  // readBoundary('b') must reuse fresh editor.status (0 extra /status calls!) and only ask /takes for [a, b].
  const boundary = await host.readBoundary('b');
  assert.equal(calls.filter(c => c.url === '/h3c/timeline/status').length, 1, 'fresh status reused without re-POSTing /status');
  assert.deepEqual(calls.filter(c => c.url === '/h3c/timeline/takes').map(c => c.body.box), ['a', 'b']);
  assert.equal(boundary.ending?.box, 'a');

  // Aborted signal cancels immediately before any network call.
  const preCount = calls.length;
  const ac = new AbortController();
  ac.abort();
  await assert.rejects(() => host.readBoundary('b', {signal: ac.signal}), /Abort/);
  assert.equal(calls.length, preCount);
});

// 2. TakesPanel cascade fix + slice-key skip + abort on clip switch
test('TakesPanel does not cascade into /takes on unavailable status error and skips unrelated status updates', async () => {
  const calls = [];
  const state = {boxes: [{id: 'a'}, {id: 'b'}], bible: null};
  const status1 = {ok: true, busy: false, boxes: [{id: 'a', status: 'done', video: {filename: 'a.mp4', v: '1'}}, {id: 'b', status: 'next'}]};
  const editor = {
    state, selected: 0, stale: false, activeTab: 'takes', status: status1,
    box() { return this.state.boxes[this.selected]; },
    statusOf(box) { return this.status?.boxes?.find(item => item.id === box?.id); },
    bridgeStatusOf() { return null; },
    host: {
      projectAttached: false,
      takes(action, body, {signal} = {}) {
        const d = deferred();
        const rec = {action, body, signal, aborted: false, resolve: d.resolve};
        signal?.addEventListener('abort', () => { rec.aborted = true; d.resolve({ok: false, aborted: true}); });
        calls.push(rec);
        return d.promise;
      },
    },
  };
  const panel = new TakesPanel(editor);

  panel.render();
  assert.equal(calls.length, 1);
  calls[0].resolve({ok: true, box: {in_use: null, takes: []}, bridge: null});
  await Promise.resolve();

  // Simulated failure/timeout spread from setStatus({ok: false, error}) -> MUST NOT trigger a new /takes request!
  editor.status = {...status1, unavailable: 'Status unavailable: timed out'};
  panel.render();
  assert.equal(calls.length, 1, 'unavailable status spread must never cascade into /takes');

  // New status object where only unrelated box 'b' changed -> box 'a' slice unchanged -> MUST NOT re-fetch /takes!
  editor.status = {ok: true, busy: false, boxes: [{id: 'a', status: 'done', video: {filename: 'a.mp4', v: '1'}}, {id: 'b', status: 'done'}]};
  panel.render();
  assert.equal(calls.length, 1, 'unrelated clip status change must not re-fetch /takes for selected clip');

  // Box 'a' slice actually changes -> fetches fresh /takes.
  editor.status = {ok: true, busy: false, boxes: [{id: 'a', status: 'outdated', video: {filename: 'a.mp4', v: '1'}}, {id: 'b', status: 'done'}]};
  panel.render();
  assert.equal(calls.length, 2);

  // Rapidly switch to clip 'b' while clip 'a' list is still in flight -> aborts clip 'a' list!
  editor.selected = 1;
  panel.render();
  assert.equal(calls.length, 3);
  assert.equal(calls[1].aborted, true, 'switching clips aborts superseded takes list');
  assert.equal(calls[2].aborted, false);
});

// 3. TakesClient list dedupe & multi-waiter abort
test('TakesClient deduplicates concurrent list requests and only aborts underlying fetch when all waiters abort', async () => {
  const posts = [];
  const client = new TakesClient((url, body, {signal} = {}) => {
    const d = deferred();
    const rec = {url, body, signal, aborted: false, resolve: d.resolve};
    signal?.addEventListener('abort', () => { rec.aborted = true; d.reject(new DOMException('Aborted', 'AbortError')); });
    posts.push(rec);
    return d.promise;
  });

  const ac1 = new AbortController(), ac2 = new AbortController();
  const p1 = client.send('list', {box: 'a'}, {signal: ac1.signal});
  const p2 = client.send('list', {box: 'a'}, {signal: ac2.signal});
  await Promise.resolve();
  assert.equal(posts.length, 1, 'identical concurrent list calls share one underlying post');

  // Aborting waiter 1 resolves waiter 1 immediately without aborting the shared fetch needed by waiter 2.
  ac1.abort();
  assert.equal((await p1).aborted, true);
  assert.equal(posts[0].aborted, false, 'shared fetch stays alive for remaining waiter');

  posts[0].resolve({ok: true, box: {in_use: null, takes: []}});
  assert.equal((await p2).ok, true);

  // Sole waiter abort immediately aborts the underlying fetch.
  const ac3 = new AbortController();
  const p3 = client.send('list', {box: 'b'}, {signal: ac3.signal});
  await Promise.resolve();
  assert.equal(posts.length, 2);
  ac3.abort();
  assert.equal((await p3).aborted, true);
  assert.equal(posts[1].aborted, true, 'underlying fetch aborted when last waiter aborts');
});

// 4. FrameImages tab-gating, onTabActivated, showEnding fast-path & abort, EL4 freshness invalidation
test('FrameImages gates showEnding & loadSources to active Still tab, fast-paths unrendered predecessor, aborts on move, and invalidates on EL4 changes', async () => {
  const sourceCalls = [], boundaryCalls = [];
  const state = model.parseState(JSON.stringify({
    version: 1, prompt: '',
    boxes: [{id: 'a', frames: 96, prompt: 'A.'}, {id: 'b', frames: 96, prompt: 'B.'}, {id: 'c', frames: 96, prompt: 'C.'}],
  }));
  const editor = {
    state, selected: 1, activeTab: 'prompt', editRevision: 1, stale: false,
    status: {ok: true, boxes: [{id: 'a', status: 'next'}, {id: 'b', status: 'next'}, {id: 'c', status: 'next'}]},
    box() { return this.state.boxes[this.selected]; },
    statusOf(box) { return this.status?.boxes?.find(item => item.id === box?.id); },
    commit() { this.editRevision += 1; },
    host: {
      context: () => 39, connected: () => ({images: []}), read: () => model.serialize(editor.state),
      referenceContext: () => 'g1', stillsSettled: async () => {}, touchStills() {},
      stillSources(req, {signal} = {}) {
        const d = deferred();
        const rec = {req, signal, aborted: false, resolve: d.resolve};
        signal?.addEventListener('abort', () => { rec.aborted = true; d.reject(signal.reason); });
        sourceCalls.push(rec);
        return d.promise;
      },
      readBoundary(id, {signal} = {}) {
        const d = deferred();
        const rec = {id, signal, aborted: false, resolve: d.resolve};
        signal?.addEventListener('abort', () => { rec.aborted = true; d.reject(signal.reason); });
        boundaryCalls.push(rec);
        return d.promise;
      },
    },
  };
  const frames = new FrameImages(editor);
  frames.render = () => {};

  // Opening clip 'b' while on Prompt tab -> ZERO network calls!
  frames.open('b', {kind: 'first'});
  await Promise.resolve();
  assert.equal(sourceCalls.length, 0, 'inactive tab must not call stillSources');
  assert.equal(boundaryCalls.length, 0, 'inactive tab must not call readBoundary');

  // Switch to Still tab -> triggers loadSources, but fast-paths showEnding because clip 'a' has no rendered video/thumb!
  editor.activeTab = 'still';
  frames.onTabActivated();
  await Promise.resolve();
  assert.equal(sourceCalls.length, 1);
  assert.equal(boundaryCalls.length, 0, 'fast-path skips readBoundary when predecessor has no video/thumb');
  sourceCalls[0].resolve({ok: true, choices: []});
  await frames.sourcesReady;

  // Calling open() again for same (box, target, editRevision, status) skips redundant stillSources.
  frames.open('b', {kind: 'first'});
  await Promise.resolve();
  assert.equal(sourceCalls.length, 1, 'same key skips redundant stillSources');

  // EL4 freshness: a new editor.status (e.g., render finished!) MUST invalidate and reload stillSources!
  editor.status = {ok: true, boxes: [
    {id: 'a', status: 'done', video: {file: {filename: 'a.mp4', v: '1'}}, thumb: {filename: 'a.png', v: '1'}},
    {id: 'b', status: 'done', video: {file: {filename: 'b.mp4', v: '2'}}, thumb: {filename: 'b.png', v: '2'}},
    {id: 'c', status: 'next'},
  ]};
  frames.open('b', {kind: 'first'});
  await Promise.resolve();
  assert.equal(sourceCalls.length, 2, 'new editor.status invalidates stillSources (EL4 freshness)');
  sourceCalls[1].resolve({ok: true, choices: []});

  // Moving to clip 'c' (whose predecessor 'b' HAS rendered video+thumb) fires readBoundary; moving back aborts it!
  frames.open('c', {kind: 'first'});
  await Promise.resolve();
  await Promise.resolve();
  assert.equal(boundaryCalls.length, 1);
  assert.equal(boundaryCalls[0].id, 'c');
  frames.open('a', {kind: 'first'});
  assert.equal(boundaryCalls[0].aborted, true, 'moving clips aborts in-flight readBoundary');
});

// 5. CastPage signature skip, abort, and BigInt-safe direct state pass
test('CastPage skips bible refresh on non-bible edits, aborts superseded refresh, and avoids JSON.parse on BigInt state', async () => {
  const calls = [];
  const state = model.parseState(JSON.stringify({
    boxes: [{id: 'a', frames: 96, exact: true, seed: 1, prompt: 'A room.'}],
    bible: {entities: [{id: 'e1', kind: 'character', name: 'Mara', pictures: [], looks: [], description: 'Mara'}]},
  }));
  state.boxes[0].seed = 18446744073709551615n;
  const editor = {
    state,
    host: {
      bible(body, {signal} = {}) {
        const d = deferred();
        const rec = {body, signal, aborted: false, resolve: d.resolve};
        signal?.addEventListener('abort', () => { rec.aborted = true; d.reject(new DOMException('Aborted', 'AbortError')); });
        calls.push(rec);
        return d.promise;
      },
    },
  };
  const page = Object.assign(Object.create(CastPage.prototype), {editor, busy: false, asked: 0, drafts: new Map(), render() {}});

  const p1 = page.refresh({link: false});
  assert.equal(calls.length, 1);
  assert.equal(calls[0].body.timeline, state, 'passes editor.state directly without serialize -> JSON.parse round-trip');
  calls[0].resolve({ok: true, subjects: [], unlinked_boxes: []});
  await p1;

  // Non-bible edit (seed/frames) -> refresh() and changed() skip network call!
  state.boxes[0].frames = 120;
  state.boxes[0].seed = 9999999999999999999n;
  await page.refresh({link: false});
  assert.equal(calls.length, 1, 'non-bible edit skips redundant /bible request');
  page.changed();
  assert.equal(page.timer, null, 'changed() skips scheduling /bible timer when signature unchanged');

  // Bible-relevant edit (prompt) -> triggers new /bible request, and another edit aborts the superseded one!
  state.boxes[0].prompt = 'A courtyard.';
  const p2 = page.refresh({link: false});
  assert.equal(calls.length, 2);
  state.boxes[0].prompt = 'A rooftop.';
  const p3 = page.refresh({link: false});
  assert.equal(calls.length, 3);
  assert.equal(calls[1].aborted, true, 'superseded bible refresh must be aborted');
  calls[2].resolve({ok: true, subjects: [], unlinked_boxes: []});
  await Promise.all([p2, p3]);
});

// 6. SavedState shallow equal(), concurrent sync() dedupe, hasUnsavedChanges()
test('SavedState shallow equal matches JSON semantics and sync dedupes concurrent non-forced calls', async () => {
  assert.equal(equal({a: 'x', b: 1, c: true}, {a: 'x', b: 1, c: true}), true);
  assert.equal(equal({a: 'x', b: 1}, {a: 'x', b: 2}), false);
  assert.equal(equal({a: 'x'}, {a: 'x', b: 1}), false);
  assert.equal(equal({nested: {k: [1, 2]}}, {nested: {k: [1, 2]}}), true);
  assert.equal(equal(null, {}), false);

  let reqs = 0;
  const d = deferred();
  const local = {timeline: 'v1'};
  const sync = new SavedState({
    read: () => local,
    apply() {},
    status() {},
    enabled: () => true,
    session: {revision: 1, base: {timeline: 'v1'}},
    request: async () => { reqs += 1; return d.promise; },
  });
  assert.equal(sync.hasUnsavedChanges(), false);
  const s1 = sync.sync(false);
  const s2 = sync.sync(false);
  assert.equal(reqs, 1, 'concurrent non-forced sync coalesces onto in-flight exchange');
  d.resolve({revision: 1});
  await Promise.all([s1, s2]);
  assert.equal(reqs, 1);

  local.timeline = 'v2';
  assert.equal(sync.hasUnsavedChanges(), true);
});

// 7. Regeneration preflight hardening & ImageJobClient early return
test('prepareRegeneration skips saved.flush when clean, dedupes concurrent preflights, and threads AbortSignal', async () => {
  comfyMock.reset();
  const d = deferred();
  const calls = [];
  comfyMock.fetchHandler = (url, options) => {
    calls.push({url, signal: options.signal});
    return d.promise;
  };
  const {host} = makeHostStub({version: 1, prompt: '', boxes: [{id: 'a', frames: 48, prompt: 'A.'}]});
  const p1 = host.prepareRegeneration(1, 1, false);
  const p2 = host.prepareRegeneration(1, 1, false);
  await Promise.resolve();
  assert.equal(host.saved.flushed, 0, 'skips saved.flush when hasUnsavedChanges() is false');
  assert.equal(calls.length, 1, 'concurrent prepareRegeneration calls deduplicate');
  assert.ok(calls[0].signal instanceof AbortSignal, 'threads AbortSignal into regeneration fetch');
  d.resolve({ok: true, status: 200, text: async () => JSON.stringify({ok: true, needs_rebuild: false})});
  assert.deepEqual(await p1, {cancelled: false, receipt: null});
  assert.deepEqual(await p2, {cancelled: false, receipt: null});

  // Direct confirmRegeneration respects aborted signal.
  const ac = new AbortController();
  ac.abort();
  await assert.rejects(() => confirmRegeneration({
    body: {}, box: 'a', snapshot: () => 's', request: async () => assert.fail('must not request'),
    confirm: async () => true, signal: ac.signal,
  }), /Abort/);
});

test('ImageJobClient.readResults returns early before structuredClone when all receipts are terminal', async () => {
  let asked = 0;
  const nonCloneable = {fn: () => {}}; // structuredClone throws DataCloneError if called!
  const store = [{request_id: 'r1', prompt_id: 'p1', state: 'complete', extra: nonCloneable}];
  const client = new ImageJobClient({
    receipts: () => store, context: () => 'g1', identify: () => ({}), capture: async () => {},
    request: async () => { asked += 1; return {ok: true}; }, save: async () => {},
  });
  assert.equal(await client.readResults(), 0);
  assert.equal(asked, 0);
});

// 8. writeTimeline avoids re-parse on typing, connected() caches per tick, StoryHost.saveLibrary skips idle ticks, Studio.open dedupes cast.refresh
test('TimelineHost.writeTimeline avoids keystroke re-parse and connected() caches within a synchronous tick', async () => {
  comfyMock.reset();
  const {host, widget} = makeHostStub({version: 1, prompt: '', boxes: [{id: 'a', frames: 48, prompt: 'Hi'}]});
  const next1 = JSON.stringify({version: 1, prompt: '', boxes: [{id: 'a', frames: 48, prompt: 'Hi!'}]});
  assert.equal(host.writeTimeline(next1, true), true);
  assert.equal(host.unknownCheck?.text, next1);
  assert.equal(host.unknownCheck?.unknown, false);

  // Subsequent keystroke uses cached unknownCheck without calling readState().
  let reads = 0;
  host.readState = () => { reads += 1; return host.editor.state; };
  const next2 = JSON.stringify({version: 1, prompt: '', boxes: [{id: 'a', frames: 48, prompt: 'Hi!!'}]});
  assert.equal(host.writeTimeline(next2, true), true);
  assert.equal(reads, 0, 'subsequent keystroke does not re-parse Timeline');

  // connected() caches within a synchronous tick and clears on microtask.
  let sourceWalks = 0;
  host.referenceSources = () => { sourceWalks += 1; return {images: [], audios: [], videos: [], video_audios: []}; };
  host.connected();
  host.connected();
  host.connected();
  assert.equal(sourceWalks, 1, 'connected() reuses cached pool within synchronous render pass');
  await Promise.resolve();
  host.connected();
  assert.equal(sourceWalks, 2, 'connected() cache clears after microtask');
});

test('StoryHost.saveLibrary skips graph.serialize on idle ticks when graph version and saved state are clean', async () => {
  comfyMock.reset();
  let serializes = 0;
  const graph = {_version: 4, extra: {h3c_story_id: 's1'}, serialize() { serializes += 1; return {nodes: []}; }};
  comfyMock.rootGraph = graph;
  const story = Object.create(StoryHost.prototype);
  Object.assign(story, {
    gone: false,
    node: {id: 2, graph, properties: {}},
    saved: {revision: 3, hasUnsavedChanges: () => false, async flush() { assert.fail('must not flush while idle'); }},
    state: () => ({title: 'My Film'}),
    graphId: () => 's1',
    librarySignature: '{"nodes":[]}',
    libraryGraphVersion: 4,
    librarySavedRevision: 3,
    libraryCheckedAt: Date.now() + 60_000,
  });
  await story.saveLibrary(false);
  assert.equal(serializes, 0, 'idle 5s tick skips graph.serialize() and saved.flush()');
});

test('Studio.open with remembered snapshot refreshes Cast at most once', () => {
  let castRefreshes = 0;
  const studio = Object.create(Studio.prototype);
  const host = {
    editor: {
      box: () => ({id: 'a'}),
      state: {boxes: [{id: 'a'}]},
      cast: {refresh() { castRefreshes += 1; }},
    },
  };
  Object.assign(studio, {
    openRevision: 0,
    root: {hidden: false, isConnected: true, focus() {}},
    host: null,
    remembered: {host, snapshot: {focusPage: 'cast', libraryPage: 'cast', selectedBoxId: 'a', tab: 'prompt'}},
    pinMenu: {hidden: true},
    pinNote: {textContent: ''},
    giveBack() {},
    borrow() {},
    restoreSnapshot(snap, opts) {
      if (opts?.refreshCast) host.editor.cast.refresh();
    },
    setPage() { host.editor.cast.refresh(); },
    setInspectorVisible() {},
    refresh() {},
    page: 'box',
  });
  studio.open(host, 'box', {link: false});
  assert.equal(castRefreshes, 1, 'Studio.open with remembered snapshot + explicit page refreshes cast once');

  castRefreshes = 0;
  studio.host = null;
  studio.page = 'cast';
  studio.open(host, undefined, {link: false});
  assert.equal(castRefreshes, 1, 'Studio.open with remembered snapshot and no page refreshes cast once');
});
