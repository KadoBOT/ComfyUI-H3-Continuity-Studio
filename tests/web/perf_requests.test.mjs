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
const {ImageJobClient} = await import('../../web/h3c_image_jobs.mjs');
const {confirmRegeneration} = await import('../../web/h3c_regeneration.mjs');
const {TimelineHost} = await import('../../web/h3c_timeline.js');
const {Studio} = await import('../../web/h3c_studio.mjs');
const {videoOutputs} = await import('../../web/h3c_stills.mjs');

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
      flushCalls: [],
      dirty: false,
      hasUnsavedChanges() { return this.dirty; },
      async flush(opts = {}) {
        this.flushCalls.push(opts);
        if (opts?.ifDirty && !this.dirty) return;
        this.flushed += 1;
      },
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

test('TakesClient serializes overlapping mutating actions (use, clear, delete, reconcile) and recovers after errors or aborts', async () => {
  let inFlight = 0;
  let maxInFlight = 0;
  const started = [];
  const gates = [];
  const client = new TakesClient((url, body) => {
    inFlight += 1;
    maxInFlight = Math.max(maxInFlight, inFlight);
    started.push({url, body});
    const d = deferred();
    gates.push({
      resolve: (val) => { inFlight -= 1; d.resolve(val); },
      reject: (err) => { inFlight -= 1; d.reject(err); },
    });
    return d.promise;
  });

  const acAborted = new AbortController();
  const pUse = client.send('use', {box: 'a', take: 't1'});
  const pClear = client.send('clear', {box: 'a'}, {signal: acAborted.signal});
  const pDelete = client.send('delete', {box: 'a', scope: 'other'});
  const pReconcile = client.send('reconcile', {active_takes: {a: 't2'}});

  await new Promise((r) => setTimeout(r, 0));
  assert.equal(started.length, 1, 'only first mutating action should start immediately');
  assert.equal(started[0].url, '/h3c/timeline/takes/use');
  assert.equal(client.pending, 4);

  // Abort queued second action before first finishes.
  acAborted.abort();
  gates.shift().resolve({ok: true});
  assert.equal((await pUse).ok, true);
  assert.equal((await pClear).aborted, true);

  await new Promise((r) => setTimeout(r, 0));
  assert.equal(started.length, 2, 'aborted queued action must not call post; delete runs next');
  assert.equal(started[1].url, '/h3c/timeline/takes/delete');

  // Reject third action; fourth action must still run without deadlocking.
  gates.shift().reject(new Error('network blip'));
  const delRes = await pDelete;
  assert.equal(delRes.ok, false);
  assert.match(delRes.error, /network blip/);

  await new Promise((r) => setTimeout(r, 0));
  assert.equal(started.length, 3);
  assert.equal(started[2].url, '/h3c/timeline/takes/reconcile');
  gates.shift().resolve({ok: true, reconciled: true});
  assert.equal((await pReconcile).ok, true);
  assert.equal(maxInFlight, 1, 'mutating actions must never overlap');
  assert.equal(client.pending, 0);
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

// 6. Regeneration preflight hardening & ImageJobClient early return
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
  assert.deepEqual(host.saved.flushCalls, [{ifDirty: true}], 'prepareRegeneration passes {ifDirty: true} to saved.flush');
  assert.equal(host.saved.flushed, 0, 'skips saved.flush when clean');
  assert.equal(calls.length, 1, 'concurrent prepareRegeneration calls deduplicate');
  assert.ok(calls[0].signal instanceof AbortSignal, 'threads AbortSignal into regeneration fetch');
  d.resolve({ok: true, status: 200, text: async () => JSON.stringify({ok: true, needs_rebuild: false})});
  assert.deepEqual(await p1, {cancelled: false, receipt: null});
  assert.deepEqual(await p2, {cancelled: false, receipt: null});

  // When dirty, prepareRegeneration flushes before preflight fetch
  host.saved.dirty = true;
  const d2 = deferred();
  comfyMock.fetchHandler = (url, options) => {
    calls.push({url, signal: options.signal});
    return d2.promise;
  };
  const p3 = host.prepareRegeneration(1, 1, false);
  await Promise.resolve();
  assert.equal(host.saved.flushed, 1, 'flushes when dirty');
  d2.resolve({ok: true, status: 200, text: async () => JSON.stringify({ok: true, needs_rebuild: false})});
  await p3;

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

// 7. writeTimeline avoids re-parse on typing, connected() caches per tick, Studio.open dedupes cast.refresh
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

  // writeStillState must not poison this.parsed with stale editor.state before editor.load().
  const fresh = makeHostStub({version: 1, prompt: '', boxes: [{id: 'a', frames: 48, prompt: 'Hi'}], reference_preparation: {version: 1, generate: {cast: true, locations: false, props: false}, assets: [], requests: []}});
  fresh.host.editor.load = () => { fresh.host.editor.state = JSON.parse(fresh.widget.value); };
  fresh.host.saved = {changed() {}, flush: async () => {}, hasConflict: false};
  const updated = structuredClone(fresh.host.readState());
  updated.reference_preparation.assets.push({key: 'entity:e23', category: 'cast', role: 'identity', candidates: []});
  await fresh.host.writeStillState(updated);
  assert.deepEqual(
    fresh.host.readState().reference_preparation.assets.map(a => a.key),
    ['entity:e23'],
    'readState() immediately after writeStillState must see newly added reference asset',
  );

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
    hideConflictBanner() {},
    hideSyncNotice() {},
    hideActivity() {},
    syncSaveStatus() {},
    refreshProjectTrigger() {},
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

test('TimelineHost.title and projectPayload preserve projectStore.lastLoaded.title when timeline.story.title is unset', () => {
  const {host} = makeHostStub({version: 1, prompt: '', boxes: [{id: 'a', frames: 48, prompt: 'A.'}]});
  host.projectStore = {lastLoaded: {id: 'p1', title: 'Custom Library Title', sequence: 'seq_perf'}};

  assert.equal(host.title(), 'Custom Library Title');
  assert.equal(host.projectPayload().title, 'Custom Library Title');

  // Explicit timeline.story.title takes precedence over lastLoaded.title
  host.widget.value = JSON.stringify({
    version: 1, prompt: '', story: {title: 'Explicit Story Title'}, boxes: [{id: 'a', frames: 48, prompt: 'A.'}],
  });
  host.editor.state = model.parseState(host.widget.value);
  assert.equal(host.title(), 'Explicit Story Title');
  assert.equal(host.projectPayload().title, 'Explicit Story Title');

  // Falls back to sequenceName when neither story.title nor lastLoaded.title is set
  host.widget.value = JSON.stringify({version: 1, prompt: '', boxes: [{id: 'a', frames: 48, prompt: 'A.'}]});
  host.editor.state = model.parseState(host.widget.value);
  host.projectStore = {lastLoaded: {id: 'p1', title: '   ', sequence: 'seq_perf'}};
  assert.equal(host.title(), 'seq_perf');
  assert.equal(host.projectPayload().title, 'seq_perf');
});

test('TimelineHost.migrateLegacyStoryOnce waits for saved.ready and skips on conflict, removal, or loaded DB story', async () => {
  const makeLegacy = (story) => ({
    configured: true,
    node: {properties: {}},
    extractLegacy: () => ({story}),
  });

  // 1. Waits for saved.ready before running; when DB already populated timeline.story, skips migration
  const ready1 = deferred();
  const {host: h1} = makeHostStub({version: 1, prompt: '', boxes: [{id: 'a', frames: 48, prompt: 'A.'}]});
  const legacy1 = makeLegacy({title: 'Old Node Title', premise: 'Old premise'});
  let savedChanged1 = 0;
  h1.saved = {ready: ready1.promise, hasConflict: false, changed() { savedChanged1 += 1; }};
  h1.story = () => legacy1;
  h1.projectStore = {lastLoaded: null};
  h1.editor.load = () => {};
  h1.schedule = () => {};
  const m1 = h1.migrateLegacyStoryOnce();
  await Promise.resolve();
  // Still waiting for saved.ready -> must NOT have mutated widget or migrated yet
  assert.equal(JSON.parse(h1.widget.value).story, undefined);
  assert.equal(legacy1.node.properties.h3c_story_migrated, undefined);
  // DB finishes loading with story already populated
  h1.projectStore.lastLoaded = {id: 'p1', timeline: {story: {title: 'DB Title', premise: 'DB premise'}}};
  ready1.resolve();
  assert.equal(await m1, false);
  assert.equal(savedChanged1, 0, 'must not overwrite DB-populated story with legacy H3C_Story fields');
  assert.equal(legacy1.node.properties.h3c_story_migrated, true);

  // 2. Skips cleanly when saved.hasConflict is true after saved.ready settles
  const ready2 = deferred();
  const {host: h2} = makeHostStub({version: 1, prompt: '', boxes: [{id: 'a', frames: 48, prompt: 'A.'}]});
  const legacy2 = makeLegacy({title: 'Legacy Title', premise: 'Legacy premise'});
  h2.saved = {ready: ready2.promise, hasConflict: false, changed() { assert.fail('must not save on conflict'); }};
  h2.story = () => legacy2;
  h2.projectStore = {lastLoaded: null};
  const m2 = h2.migrateLegacyStoryOnce();
  h2.saved.hasConflict = true;
  ready2.resolve();
  assert.equal(await m2, false);
  assert.equal(legacy2.node.properties.h3c_story_migrated, undefined);

  // 3. Migrates cleanly after saved.ready resolves when DB has no story and no conflict
  const ready3 = deferred();
  const {host: h3} = makeHostStub({version: 1, prompt: '', boxes: [{id: 'a', frames: 48, prompt: 'A.'}]});
  const legacy3 = makeLegacy({title: 'Upgraded Story', premise: 'A long journey'});
  let savedChanged3 = 0;
  let editorLoaded3 = 0;
  h3.saved = {ready: ready3.promise, hasConflict: false, changed() { savedChanged3 += 1; }};
  h3.story = () => legacy3;
  h3.projectStore = {lastLoaded: {id: 'p3', timeline: {boxes: [{id: 'a'}]}}};
  h3.editor.load = () => { editorLoaded3 += 1; };
  h3.schedule = () => {};
  const m3 = h3.migrateLegacyStoryOnce();
  ready3.resolve();
  assert.equal(await m3, true);
  assert.equal(JSON.parse(h3.widget.value).story.title, 'Upgraded Story');
  assert.equal(JSON.parse(h3.widget.value).story.premise, 'A long journey');
  assert.equal(savedChanged3, 1);
  assert.equal(editorLoaded3, 1);
  assert.equal(legacy3.node.properties.h3c_story_migrated, true);
});

test('TakesPanel patch mode uses statusKey to skip unrelated status updates and aborts superseded askPatch', async () => {
  const calls = [];
  const state = {boxes: [{id: 'a', patches: [{id: 'p1'}, {id: 'p2'}]}, {id: 'b', patches: []}], bible: null};
  const status1 = {
    ok: true,
    busy: false,
    boxes: [
      {id: 'a', status: 'done', patches: [{id: 'p1', status: 'done', created: 't1'}, {id: 'p2', status: 'next'}]},
      {id: 'b', status: 'next'},
    ],
  };
  const editor = {
    state, selected: 0, stale: false, activeTab: 'prompt', status: status1,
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
  const panel = new TakesPanel(editor, {target: 'patch'});

  panel.renderPatch('a', 'p1');
  assert.equal(calls.length, 1);
  assert.ok(calls[0].signal instanceof AbortSignal, 'askPatch threads AbortSignal');
  calls[0].resolve({ok: true, patch: {in_use: null, takes: []}});
  await Promise.resolve();

  // New status object where ONLY unrelated box 'b' changed -> box 'a' statusKey unchanged -> skips redundant fetch
  editor.status = {
    ok: true,
    busy: false,
    boxes: [
      {id: 'a', status: 'done', patches: [{id: 'p1', status: 'done', created: 't1'}, {id: 'p2', status: 'next'}]},
      {id: 'b', status: 'done'},
    ],
  };
  panel.renderPatch('a', 'p1');
  assert.equal(calls.length, 1, 'unrelated clip status change must not re-fetch patch takes');

  // Patch status on box 'a' actually changes -> fetches fresh patch takes
  editor.status = {
    ok: true,
    busy: false,
    boxes: [
      {id: 'a', status: 'done', patches: [{id: 'p1', status: 'done', created: 't2'}, {id: 'p2', status: 'next'}]},
      {id: 'b', status: 'done'},
    ],
  };
  panel.renderPatch('a', 'p1');
  assert.equal(calls.length, 2);

  // Switching to patch 'p2' while 'p1' is still in flight aborts 'p1'
  panel.renderPatch('a', 'p2');
  assert.equal(calls.length, 3);
  assert.equal(calls[1].aborted, true, 'switching patches aborts superseded askPatch request');
  assert.equal(calls[2].aborted, false);
});

test('TimelineHost.newProject flushes active typing, aborts on conflict or flush error, and resets editor state', async () => {
  comfyMock.reset();
  const initialDoc = {version: 1, prompt: '', boxes: [{id: 'a', frames: 48, prompt: 'Keep me safe'}]};
  const {host, graph} = makeHostStub(initialDoc);
  comfyMock.rootGraph = graph;
  const events = [];
  host.newProjectBusy = () => null;
  host.projectStore = {bind(id, rev) { events.push(['bind', id, rev]); }};
  host.configureProject = () => {};
  host.historyState = () => ({});
  host.history = {reset() { events.push(['historyReset']); }};
  host.schedule = () => {};
  host.showProgress = () => {};
  host.openStudio = () => {};
  host.isAutosaveEnabled = () => true;
  host._projectStatus = () => {};
  host.editor.flushTyping = () => { events.push(['flushTyping']); };
  host.editor.load = () => { events.push(['editorLoad']); };
  host.editor.selected = 3;
  host.editor.selectedShot = 2;
  host.editor.picked = 'a_l1';
  host.editor.lastGoodStatus = {ok: true};
  host.editor.takes = {ticket: 1, list: {box: 'a'}, asked: {box: 'a'}, shownBox: 'a'};

  // 1. Existing conflict aborts without touching widget
  let syncedConflict = 0;
  host.saved = {
    hasConflict: true,
    syncConflictBanner() { syncedConflict += 1; },
    async flush() { assert.fail('must not flush when already conflicted'); },
    cancelPending() {},
  };
  await assert.rejects(() => host.newProject(), /conflict/i);
  assert.equal(syncedConflict, 1);
  assert.equal(JSON.parse(host.widget.value).boxes.length, 1);

  // 2. Flush failure aborts and surfaces error without resetting timeline
  events.length = 0;
  host.saved = {
    hasConflict: false,
    syncConflictBanner() {},
    async flush(opts) {
      events.push(['flush', opts]);
      throw new Error('Disk full');
    },
    cancelPending() {},
  };
  await assert.rejects(() => host.newProject(), /Disk full/);
  assert.deepEqual(events[0], ['flushTyping']);
  assert.deepEqual(events[1], ['flush', {ifDirty: true, throwOnConflict: true}]);
  assert.equal(JSON.parse(host.widget.value).boxes.length, 1, 'failed flush must preserve current timeline');

  // 3. Clean flush succeeds and resets editor state via resetEditorForProject
  events.length = 0;
  host.saved = {
    hasConflict: false,
    syncConflictBanner() {},
    async flush(opts) { events.push(['flush', opts]); },
    cancelPending() { events.push(['cancelPending']); },
    changed() { events.push(['savedChanged']); },
  };
  const prevMatchMedia = globalThis.matchMedia;
  const prevLocalStorage = globalThis.localStorage;
  const prevMutationObserver = globalThis.MutationObserver;
  const prevWindow = globalThis.window;
  const prevInnerWidth = globalThis.innerWidth;
  const prevInnerHeight = globalThis.innerHeight;
  const prevWinAdd = globalThis.addEventListener;
  const prevWinRemove = globalThis.removeEventListener;
  const prevBody = document.body;
  const prevDocAdd = document.addEventListener;
  const prevDocRemove = document.removeEventListener;
  const origCreate = document.createElement.bind(document);
  try {
    globalThis.window ??= globalThis;
    globalThis.innerWidth ??= 1440;
    globalThis.innerHeight ??= 900;
    globalThis.addEventListener ??= () => {};
    globalThis.removeEventListener ??= () => {};
    globalThis.matchMedia ??= () => ({matches: false, addEventListener() {}, removeEventListener() {}});
    globalThis.localStorage ??= {getItem: () => null, setItem() {}};
    globalThis.MutationObserver ??= class { observe() {} disconnect() {} };
    document.createElement = (tag) => {
      const node = origCreate(tag);
      node.style.setProperty ??= function (k, v) { this[k] = v; };
      node.style.removeProperty ??= function (k) { delete this[k]; };
      return node;
    };
    document.body ??= document.createElement('body');
    document.addEventListener ??= () => {};
    document.removeEventListener ??= () => {};
    await host.newProject();
  } finally {
    document.createElement = origCreate;
    globalThis.matchMedia = prevMatchMedia;
    globalThis.localStorage = prevLocalStorage;
    globalThis.MutationObserver = prevMutationObserver;
    globalThis.window = prevWindow;
    globalThis.innerWidth = prevInnerWidth;
    globalThis.innerHeight = prevInnerHeight;
    globalThis.addEventListener = prevWinAdd;
    globalThis.removeEventListener = prevWinRemove;
    document.body = prevBody;
    document.addEventListener = prevDocAdd;
    document.removeEventListener = prevDocRemove;
  }
  assert.deepEqual(events[0], ['flushTyping']);
  assert.deepEqual(events[1], ['flush', {ifDirty: true, throwOnConflict: true}]);
  assert.equal(host.editor.selected, 0);
  assert.equal(host.editor.selectedShot, 1);
  assert.equal(host.editor.picked, null);
  assert.equal(host.editor.lastGoodStatus, null);
  assert.equal(host.editor.takes.list, null);
  assert.equal(host.editor.takes.asked, null);
  assert.equal(JSON.parse(host.widget.value).boxes.length, 0);
});

// 8. TimelineHost /object_info output node metadata caching, deduplication, error recovery, and videoOutputs equivalence
test('TimelineHost caches distilled /object_info output nodes across queue(), queueSteps(), and captureBatchGraph()', async () => {
  comfyMock.reset();
  const prevGraphToPrompt = comfyMock.graphToPrompt;
  const fullCatalog = {
    H3C_Timeline: {
      output_node: false,
      description: 'Large unused timeline schema',
      input: {required: {timeline: ['STRING', {multiline: true}]}},
    },
    H3C_RenderBridge: {
      description: 'Intermediate node without output_node flag',
      input: {required: {frames: ['INT', {default: 48}]}},
    },
    H3C_SaveSegment: {
      output_node: true,
      description: 'Video output node with large input schema',
      input: {required: {images: ['IMAGE'], fps: ['FLOAT', {default: 24}]}},
    },
    VHS_VideoCombine: {
      output_node: true,
      input: {required: {images: ['IMAGE']}},
    },
    UnrelatedOutput: {
      output_node: true,
      input: {required: {text: ['STRING']}},
    },
  };

  function makeRenderableHost() {
    const timelineDoc = {
      version: 1,
      prompt: '',
      boxes: [{id: 'a', frames: 48, prompt: 'First clip.'}],
    };
    const {host, graph} = makeHostStub(timelineDoc);
    comfyMock.rootGraph = graph;
    Object.assign(host, {
      project: null,
      projectStore: {projectId: null},
      directPromptIds: new Set(),
      serverBatch: null,
      feed: null,
      showProgress() {},
      _applyBatchConflict() {},
    });
    host.editor.host = {context: () => 39, undoStep() {}};
    host.editor.commit = () => {};
    return host;
  }

  let objectInfoFetches = 0;
  let promptPosts = 0;
  try {
    comfyMock.autosave = 0;
    const timelineJson = JSON.stringify({
      version: 1,
      prompt: '',
      boxes: [{id: 'a', frames: 48, prompt: 'First clip.'}],
    });
    const promptSnapshot = {
      output: {
        '1': {class_type: 'H3C_Timeline', inputs: {timeline: timelineJson, context_frames: 39}},
        '2': {class_type: 'H3C_RenderBridge', inputs: {timeline: ['1', 0]}},
        '3': {class_type: 'H3C_SaveSegment', inputs: {images: ['2', 0]}},
        '4': {class_type: 'VHS_VideoCombine', inputs: {images: ['2', 0]}},
        '5': {class_type: 'UnrelatedOutput', inputs: {text: 'disconnected'}},
      },
      workflow: {nodes: [{id: 1, type: 'H3C_Timeline'}]},
    };
    comfyMock.graphToPrompt = async () => structuredClone(promptSnapshot);
    comfyMock.fetchHandler = async (url) => {
      if (url === '/object_info') {
        objectInfoFetches += 1;
        return {ok: true, status: 200, json: async () => fullCatalog};
      }
      if (url === '/prompt') {
        promptPosts += 1;
        return {
          ok: true,
          status: 200,
          json: async () => ({prompt_id: `p-${promptPosts}`}),
          text: async () => JSON.stringify({prompt_id: `p-${promptPosts}`}),
        };
      }
      return {ok: true, status: 200, json: async () => ({ok: true}), text: async () => '{"ok":true}'};
    };

    const host = makeRenderableHost();

    // 4 render submissions across captureBatchGraph(), queue(), and queueSteps() -> only 1 /object_info fetch.
    const batchGraph = await host.captureBatchGraph();
    await host.queue(1, 1);
    await host.queueSteps([{kind: 'box', id: 'a', number: 1, label: 'Clip 1'}]);
    await host.queue(1, 1);

    assert.equal(objectInfoFetches, 1, 'repeated render submissions must reuse cached /object_info output nodes');
    assert.equal(promptPosts, 3, 'all 3 direct render submissions still post to /prompt');
    assert.deepEqual(batchGraph.outputs, ['3', '4']);

    // Verify distilled cache strips non-output nodes and schemas while preserving exact videoOutputs() equivalence.
    const distilled = await host.loadOutputNodeDefinitions();
    assert.deepEqual(distilled, {
      H3C_SaveSegment: {output_node: true},
      VHS_VideoCombine: {output_node: true},
      UnrelatedOutput: {output_node: true},
    });
    assert.deepEqual(
      videoOutputs(promptSnapshot, '1', distilled),
      videoOutputs(promptSnapshot, '1', fullCatalog),
      'videoOutputs() with distilled definitions must match full /object_info catalog exactly',
    );

    // Separate TimelineHost instance has its own isolated cache.
    const host2 = makeRenderableHost();
    await host2.captureBatchGraph();
    assert.equal(objectInfoFetches, 2, 'separate TimelineHost instances must not share /object_info cache');
  } finally {
    comfyMock.graphToPrompt = prevGraphToPrompt;
  }
});

test('TimelineHost.loadOutputNodeDefinitions deduplicates concurrent fetches and clears cache on fetch, HTTP, or JSON errors', async () => {
  comfyMock.reset();
  const prevGraphToPrompt = comfyMock.graphToPrompt;
  try {
    const {host, graph} = makeHostStub({
      version: 1,
      prompt: '',
      boxes: [{id: 'a', frames: 48, prompt: 'First clip.'}],
    });
    comfyMock.rootGraph = graph;
    Object.assign(host, {
      project: null,
      projectStore: {projectId: null},
      directPromptIds: new Set(),
      serverBatch: null,
      feed: null,
      showProgress() {},
      _applyBatchConflict() {},
    });

    // 1. Concurrent callers share a single in-flight /object_info request.
    let fetches = 0;
    const inflight = deferred();
    comfyMock.fetchHandler = (url) => {
      if (url === '/object_info') {
        fetches += 1;
        return inflight.promise;
      }
      return Promise.resolve({ok: true, status: 200, json: async () => ({ok: true})});
    };

    const p1 = host.loadOutputNodeDefinitions();
    const p2 = host.loadOutputNodeDefinitions();
    assert.equal(fetches, 1, 'concurrent calls must share one in-flight /object_info fetch');
    inflight.resolve({
      ok: true,
      status: 200,
      json: async () => ({H3C_SaveSegment: {output_node: true, input: {required: {}}}, Other: {output_node: false}}),
    });
    const [d1, d2] = await Promise.all([p1, p2]);
    assert.equal(d1, d2);
    assert.deepEqual(d1, {H3C_SaveSegment: {output_node: true}});

    // 2. Network error clears cache so next call retries.
    const {host: errHost} = makeHostStub({version: 1, prompt: '', boxes: [{id: 'a', frames: 48, prompt: 'A.'}]});
    Object.assign(errHost, {
      project: null,
      projectStore: {projectId: null},
      directPromptIds: new Set(),
      serverBatch: null,
      feed: null,
      showProgress() {},
      _applyBatchConflict() {},
    });
    let attempts = 0;
    comfyMock.fetchHandler = async (url) => {
      if (url !== '/object_info') return {ok: true, status: 200, json: async () => ({ok: true})};
      attempts += 1;
      if (attempts === 1) throw new Error('network down');
      if (attempts === 2) return {ok: false, status: 503, json: async () => ({})};
      if (attempts === 3) return {ok: true, status: 200, json: async () => { throw new SyntaxError('Unexpected token'); }};
      return {ok: true, status: 200, json: async () => ({H3C_SaveSegment: {output_node: true}})};
    };

    await assert.rejects(() => errHost.queue(1, 1), /network down/);
    assert.equal(errHost.submitting, false, 'queue() resets submitting after network error');
    assert.equal(errHost._outputNodeDefinitionsPromise, null, 'network error clears cached promise');

    await assert.rejects(() => errHost.loadOutputNodeDefinitions(), /503/);
    assert.equal(errHost._outputNodeDefinitionsPromise, null, 'HTTP error clears cached promise');

    await assert.rejects(() => errHost.loadOutputNodeDefinitions(), /Unexpected token/);
    assert.equal(errHost._outputNodeDefinitionsPromise, null, 'JSON parse error clears cached promise');

    const recovered = await errHost.loadOutputNodeDefinitions();
    assert.deepEqual(recovered, {H3C_SaveSegment: {output_node: true}});
    assert.equal(attempts, 4, 'subsequent call retries after errors');

    // Once succeeded, stays cached.
    await errHost.loadOutputNodeDefinitions();
    assert.equal(attempts, 4, 'successful retry is cached for subsequent calls');
  } finally {
    comfyMock.graphToPrompt = prevGraphToPrompt;
  }
});
