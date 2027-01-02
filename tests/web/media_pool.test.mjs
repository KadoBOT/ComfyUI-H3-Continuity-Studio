import test from 'node:test';
import assert from 'node:assert/strict';
import { installDom, findAll } from './fake_dom.mjs';
import { Studio } from '../../web/h3c_studio.mjs?v=7df1b37b2561';
import {
  MEDIA_POOL_DRAG_MIME,
  MediaPoolDrawer,
  assetTimelineUsageCount,
  buildBinTree,
  collectDescendantBinIds,
  collectTimelineMediaUsage,
  detectUploadMediaKind,
  filterMediaPoolAssets,
  hasMediaPoolDrag,
  insertMediaPoolAsset,
  parseMediaPoolDrag,
  serializeMediaPoolDrag,
} from '../../web/h3c_media_pool.mjs';

function makeTimelineState() {
  return {
    version: 3,
    prompt: 'A quiet alley at dusk @image17',
    boxes: [
      {
        id: 'clip-1',
        frames: 49,
        start: 0,
        track: 'v1',
        prompt: 'Wide shot',
        imported: true,
        import_name: 'alley_broll.mp4',
      },
    ],
    tracks: [
      { id: 'v1', type: 'video', name: 'V1', locked: false, visible: true },
      { id: 'v2', type: 'video', name: 'V2', locked: true, visible: true },
      { id: 'a1', type: 'audio', name: 'A1', locked: false },
      { id: 'a2', type: 'audio', name: 'A2', locked: true },
    ],
    audio_clips: [
      {
        id: 'ac-1',
        slot: 'audio4',
        track: 'a1',
        start: 0,
        file: { filename: 'rain_ambience.wav', subfolder: '', type: 'input' },
      },
    ],
    pictures: [
      {
        slot: 'image17',
        title: 'Alley plate',
        cast_asset_id: 'maya',
        file: { filename: 'alley_plate.png', subfolder: '', type: 'input' },
      },
    ],
    cast: [
      { id: 'maya', name: 'Maya', cast_asset_id: 'maya' },
    ],
  };
}

test('collectTimelineMediaUsage and assetTimelineUsageCount compute live counts across kinds', () => {
  const state = makeTimelineState();
  const usage = collectTimelineMediaUsage(state);

  assert.equal(assetTimelineUsageCount({ kind: 'video', filename: 'alley_broll.mp4', source_key: 'video:clip-1' }, usage), 1);
  assert.equal(assetTimelineUsageCount({ kind: 'video', filename: 'unused_broll.mp4', source_key: 'staged:1' }, usage), 0);
  assert.equal(assetTimelineUsageCount({
    kind: 'audio',
    filename: 'rain_ambience.wav',
    file: { filename: 'rain_ambience.wav', subfolder: '', type: 'input' },
  }, usage), 1);
  assert.equal(assetTimelineUsageCount({
    kind: 'still',
    filename: 'alley_plate.png',
    file: { filename: 'alley_plate.png', subfolder: '', type: 'input' },
  }, usage), 1);
  assert.equal(assetTimelineUsageCount({
    kind: 'cast',
    filename: 'maya.png',
    source_key: 'cast:maya',
    meta: { cast_id: 'maya' },
  }, usage), 2);
});

test('buildBinTree, collectDescendantBinIds, and filterMediaPoolAssets handle nested bins, search, and unused filter', () => {
  const bins = [
    { id: 'b-master', name: 'Master', parent_id: null, is_master: true },
    { id: 'b-broll', name: 'B-Roll', parent_id: 'b-master', is_master: false },
    { id: 'b-drone', name: 'Drone', parent_id: 'b-broll', is_master: false },
    { id: 'b-vo', name: 'VO', parent_id: 'b-master', is_master: false },
  ];
  const tree = buildBinTree(bins);
  assert.equal(tree.length, 4);
  assert.equal(tree[0].name, 'Master');
  assert.equal(tree[0].depth, 0);
  assert.equal(tree[1].name, 'B-Roll');
  assert.equal(tree[1].depth, 1);
  assert.equal(tree[2].name, 'Drone');
  assert.equal(tree[2].depth, 2);

  const brollDescendants = collectDescendantBinIds(bins, 'b-broll');
  assert.deepEqual([...brollDescendants].sort(), ['b-broll', 'b-drone']);

  const assets = [
    { id: 'a1', bin_id: 'b-drone', kind: 'video', label: 'City Skyline', filename: 'skyline.mp4', usage_count: 0 },
    { id: 'a2', bin_id: 'b-broll', kind: 'video', label: 'Alley Walk', filename: 'alley_broll.mp4', usage_count: 1 },
    { id: 'a3', bin_id: 'b-vo', kind: 'audio', label: 'Narrator Take 2', filename: 'vo_02.wav', usage_count: 0 },
    { id: 'a4', bin_id: 'b-master', kind: 'cast', label: 'Maya', filename: 'maya.png', usage_count: 1 },
  ];

  // Selecting B-Roll includes nested Drone assets
  const inBroll = filterMediaPoolAssets(assets, { bins, binId: 'b-broll', masterBinId: 'b-master', filter: 'all', query: '' });
  assert.deepEqual(inBroll.map((a) => a.id), ['a1', 'a2']);

  // Unused filter across Master
  const unused = filterMediaPoolAssets(assets, { bins, binId: 'b-master', masterBinId: 'b-master', filter: 'unused', query: '' });
  assert.deepEqual(unused.map((a) => a.id), ['a1', 'a3']);

  // Search by filename or label
  const search = filterMediaPoolAssets(assets, { bins, binId: 'b-master', masterBinId: 'b-master', filter: 'all', query: 'vo_02' });
  assert.deepEqual(search.map((a) => a.id), ['a3']);
});

test('detectUploadMediaKind and drag payload serialization round-trip', () => {
  assert.equal(detectUploadMediaKind({ name: 'shot01.mp4', type: 'video/mp4' }), 'video');
  assert.equal(detectUploadMediaKind({ name: 'line.wav', type: 'audio/wav' }), 'audio');
  assert.equal(detectUploadMediaKind({ name: 'plate.png', type: 'image/png' }), 'still');
  assert.equal(detectUploadMediaKind({ name: 'notes.txt', type: 'text/plain' }), null);

  const asset = {
    id: 'asset-1',
    kind: 'video',
    label: 'Skyline',
    filename: 'skyline.mp4',
    source_key: 'staged:skyline',
    file: { filename: 'skyline.mp4', subfolder: '', type: 'input' },
    meta: { frames: 65, width: 720, height: 1280 },
  };
  const payload = serializeMediaPoolDrag(asset);
  const dt = {
    types: [MEDIA_POOL_DRAG_MIME],
    getData: (mime) => (mime === MEDIA_POOL_DRAG_MIME ? payload : ''),
  };
  assert.equal(hasMediaPoolDrag(dt), true);
  assert.equal(hasMediaPoolDrag({ types: ['Files'] }), false);
  const parsed = parseMediaPoolDrag(dt);
  assert.equal(parsed.id, 'asset-1');
  assert.equal(parsed.meta.frames, 65);
});

test('insertMediaPoolAsset respects track locks, aspect mismatch, audio slots, and picture slots', () => {
  const state = makeTimelineState();
  let commits = 0;
  const toasts = [];
  const editor = {
    state,
    readOnly: [],
    select() {},
    commit() { commits += 1; },
    renderRefmods() {},
  };
  const host = {
    undoStep() {},
    showToast(msg) { toasts.push(msg); },
    timelineSize() { return [1280, 720]; },
  };

  // Locked video track rejects placement
  const lockedRes = insertMediaPoolAsset(
    { id: 'v-new', kind: 'video', filename: 'portrait.mp4', label: 'Portrait', meta: { frames: 49, width: 720, height: 1280 } },
    { editor, state, host, trackId: 'v2' },
  );
  assert.equal(lockedRes.ok, false);
  assert.equal(lockedRes.reason, 'track_locked');
  assert.equal(state.boxes.length, 1);

  // Unlocked video track places clip and reports aspectMismatch
  const okVideo = insertMediaPoolAsset(
    { id: 'v-new', kind: 'video', filename: 'portrait.mp4', label: 'Portrait', meta: { frames: 49, width: 720, height: 1280 } },
    { editor, state, host, trackId: 'v1', playheadFrame: 49 },
  );
  assert.equal(okVideo.ok, true);
  assert.equal(okVideo.kind, 'video');
  assert.equal(state.boxes.length, 2);
  assert.ok(okVideo.mismatch);
  assert.equal(okVideo.mismatch.clipW, 720);
  assert.equal(okVideo.mismatch.tlW, 1280);
  assert.equal(assetTimelineUsageCount({ kind: 'video', filename: 'portrait.mp4' }, collectTimelineMediaUsage(state)), 1);

  // Locked audio track rejects placement
  const lockedAudio = insertMediaPoolAsset(
    { id: 'a-new', kind: 'audio', filename: 'vo.wav', file: { filename: 'vo.wav', subfolder: '', type: 'input' }, meta: { duration: 3.5 } },
    { editor, state, host, trackId: 'a2' },
  );
  assert.equal(lockedAudio.ok, false);
  assert.equal(lockedAudio.reason, 'track_locked');

  // Unlocked audio track places clip in next free slot (audio4 is already used -> audio5)
  const okAudio = insertMediaPoolAsset(
    { id: 'a-new', kind: 'audio', filename: 'vo.wav', file: { filename: 'vo.wav', subfolder: '', type: 'input' }, meta: { duration: 3.5 } },
    { editor, state, host, trackId: 'a1', playheadFrame: 24 },
  );
  assert.equal(okAudio.ok, true);
  assert.equal(okAudio.kind, 'audio');
  assert.equal(state.audio_clips.length, 2);
  assert.equal(state.audio_clips[1].slot, 'audio5');
  assert.equal(assetTimelineUsageCount({
    kind: 'audio',
    filename: 'vo.wav',
    file: { filename: 'vo.wav', subfolder: '', type: 'input' },
  }, collectTimelineMediaUsage(state)), 1);

  // Still placement adds to next free picture slot
  const okStill = insertMediaPoolAsset(
    { id: 's-new', kind: 'still', label: 'Hero Frame', filename: 'hero.png', file: { filename: 'hero.png', subfolder: '', type: 'input' } },
    { editor, state, host },
  );
  assert.equal(okStill.ok, true);
  assert.equal(okStill.kind, 'still');
  assert.equal(okStill.slot, 'image18');
  assert.equal(state.pictures.length, 2);
  assert.ok(commits >= 3);
});

test('MediaPoolDrawer stages uploads into selected bin without mutating timeline until placed', async () => {
  installDom();
  const body = document.createElement('body');
  document.body = body;
  const proto = Object.getPrototypeOf(document.createElement('div'));
  proto.focus ??= () => {};
  proto.scrollIntoView ??= () => {};

  const state = makeTimelineState();
  const initialBoxCount = state.boxes.length;
  const initialAudioCount = state.audio_clips.length;

  const poolData = {
    project_id: 'proj-1',
    master_bin_id: 'b-master',
    bins: [
      { id: 'b-master', name: 'Master', parent_id: null, is_master: true, asset_count: 0 },
      { id: 'b-broll', name: 'B-Roll', parent_id: 'b-master', is_master: false, asset_count: 0 },
    ],
    assets: [],
  };

  const prevFetch = globalThis.fetch;
  globalThis.fetch = async (url, options = {}) => {
    const u = String(url);
    const method = (options.method || 'GET').toUpperCase();
    if (u.includes('/media-pool/assets') && method === 'POST') {
      const payload = JSON.parse(options.body);
      for (const item of payload.assets) {
        poolData.assets.push({
          id: `asset-${poolData.assets.length + 1}`,
          project_id: 'proj-1',
          bin_id: payload.bin_id || 'b-master',
          kind: item.kind,
          source_key: item.source_key,
          label: item.label,
          filename: item.filename,
          file: item.file,
          meta: item.meta || {},
          usage_count: 0,
        });
      }
      return {
        ok: true,
        status: 200,
        headers: { get: () => 'application/json' },
        async json() { return structuredClone(poolData); },
        async text() { return JSON.stringify(poolData); },
      };
    }
    return {
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      async json() { return structuredClone(poolData); },
      async text() { return JSON.stringify(poolData); },
    };
  };

  try {
    const editor = {
      state,
      readOnly: [],
      playheadFrame: 49,
      select() {},
      commit() {},
      renderRefmods() {},
    };
    const host = {
      editor,
      undoStep() {},
      showToast() {},
      timelineSize: () => [1280, 720],
      viewUrl: (file) => `/view?filename=${encodeURIComponent(file.filename)}`,
      uploadPicture: async (file) => ({
        file: { filename: file.name, subfolder: '', type: 'input' },
      }),
    };
    editor.host = host;

    const studio = {
      projectId: 'proj-1',
      currentProject: { id: 'proj-1' },
      host,
      currentFrame: () => 49,
      setMediaPoolVisible() {},
    };

    const drawer = new MediaPoolDrawer(studio, { fetchImpl: globalThis.fetch });
    document.body.append(drawer.root);
    await drawer.load({ projectId: 'proj-1' });
    drawer.selectedBinId = 'b-broll';

    // Stage a still image into B-Roll bin
    await drawer.stageFiles([{ name: 'staged_plate.png', type: 'image/png' }]);

    // Timeline must NOT be mutated by staging
    assert.equal(state.boxes.length, initialBoxCount);
    assert.equal(state.audio_clips.length, initialAudioCount);
    assert.equal(state.pictures.length, 1);

    // Asset is indexed in B-Roll with usage_count 0
    assert.equal(drawer.assets.length, 1);
    assert.equal(drawer.assets[0].bin_id, 'b-broll');
    assert.equal(assetTimelineUsageCount(drawer.assets[0], collectTimelineMediaUsage(state)), 0);

    // Clicking Insert at Playhead places it on the timeline and updates live usage count to 1
    const insertBtns = findAll(drawer.root, (n) => n.tagName === 'BUTTON' && n.textContent.includes('Insert'));
    assert.ok(insertBtns.length >= 1);
    insertBtns[0].dispatchEvent({ type: 'click', preventDefault() {}, stopPropagation() {} });

    assert.equal(state.pictures.length, 2);
    assert.equal(assetTimelineUsageCount(drawer.assets[0], collectTimelineMediaUsage(state)), 1);
  } finally {
    globalThis.fetch = prevFetch;
  }
});

test('staged video placement binds to staged box_id/take without mutating activeTakes early and prevents duplicate orphan placement', async () => {
  installDom();
  const body = document.createElement('body');
  document.body = body;
  const proto = Object.getPrototypeOf(document.createElement('div'));
  proto.focus ??= () => {};
  proto.scrollIntoView ??= () => {};

  const state = makeTimelineState();
  const poolData = {
    project_id: 'proj-1',
    master_bin_id: 'b-master',
    bins: [{ id: 'b-master', name: 'Master', parent_id: null, is_master: true }],
    assets: [],
  };
  const fetchMock = async (url, options = {}) => {
    const method = (options.method || 'GET').toUpperCase();
    if (String(url).includes('/media-pool/assets') && method === 'POST') {
      const payload = JSON.parse(options.body);
      for (const item of payload.assets) {
        poolData.assets.push({
          id: `asset-${poolData.assets.length + 1}`,
          project_id: 'proj-1',
          bin_id: payload.bin_id || 'b-master',
          ...item,
          usage_count: 0,
        });
      }
    }
    return {
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      async json() { return structuredClone(poolData); },
      async text() { return JSON.stringify(poolData); },
    };
  };

  const importCalls = [];
  const activeTakes = {};
  let undoSteps = 0;
  let sizeMatchSynced = 0;
  const toasts = [];
  const editorHost = {
    undoStep() { undoSteps += 1; },
    showToast(msg) { toasts.push(msg); },
    timelineSize: () => [1280, 720],
    setActiveTake(boxId, created) { activeTakes[boxId] = created; },
  };
  const editor = {
    state,
    host: editorHost,
    readOnly: [],
    playheadFrame: 49,
    lastImportMismatch: null,
    select() {},
    commit() {},
    renderRefmods() {},
  };
  // TimelineHost intentionally lacks undoStep() and showToast() (those live on editor.host)
  const timelineHost = {
    editor,
    importVideo: async (file, opts) => {
      importCalls.push({ name: file.name, opts });
      if (opts.activateTake !== false) activeTakes[opts.boxId] = '2027-01-01T00:00:00';
      return {
        ok: true,
        box_id: opts.boxId,
        frames: 65,
        width: 720,
        height: 1280,
        entry: { source_name: file.name, created: '2027-01-01T00:00:00' },
      };
    },
  };
  const studio = {
    _currentProjectId: () => 'proj-1',
    host: timelineHost,
    syncSizeMatchNotice() { sizeMatchSynced += 1; },
    setMediaPoolVisible() {},
  };

  const drawer = new MediaPoolDrawer(studio, { fetchImpl: fetchMock });
  document.body.append(drawer.root);
  await drawer.load({ projectId: 'proj-1' });

  await drawer.stageFiles([{ name: 'portrait_broll.mp4', type: 'video/mp4' }]);
  assert.equal(importCalls.length, 1);
  assert.equal(importCalls[0].opts.activateTake, false);
  // Staging must NOT mutate activeTakes before placement
  assert.deepEqual(activeTakes, {});

  const stagedAsset = drawer.assets[0];
  assert.ok(stagedAsset.meta.box_id);
  const placeRes = drawer.insertAtPlayhead(stagedAsset);
  assert.equal(placeRes.ok, true);
  assert.equal(placeRes.id, stagedAsset.meta.box_id);
  const placedBox = state.boxes.find((b) => b.id === stagedAsset.meta.box_id);
  assert.ok(placedBox);
  assert.equal(placedBox.frames, 65);
  assert.equal(activeTakes[stagedAsset.meta.box_id], '2027-01-01T00:00:00');
  // Insert at Playhead must use editor.host for undoStep and update editor.lastImportMismatch + syncSizeMatchNotice
  assert.equal(undoSteps, 2);
  assert.ok(editor.lastImportMismatch);
  assert.equal(editor.lastImportMismatch.clipW, 720);
  assert.equal(sizeMatchSynced, 1);

  // Attempting to place the same already-placed video asset again rejects cleanly instead of creating an orphan clip
  const dupRes = drawer.insertAtPlayhead(stagedAsset);
  assert.equal(dupRes.ok, false);
  assert.equal(dupRes.reason, 'already_placed');
  assert.equal(state.boxes.length, 2);
  assert.ok(toasts.some((m) => m.includes('already placed')));
});

test('insertMediaPoolAsset rejects mismatched track types and respects single-track playheadFrame', () => {
  const state = makeTimelineState();
  const toasts = [];
  const editor = { state, readOnly: [], select() {}, commit() {} };
  const host = { undoStep() {}, showToast(msg) { toasts.push(msg); }, timelineSize: () => [1280, 720] };

  // Audio asset onto video track v1 must be rejected
  const badAudio = insertMediaPoolAsset(
    { id: 'a-1', kind: 'audio', filename: 'vo.wav', file: { filename: 'vo.wav', type: 'input' } },
    { editor, state, host, trackId: 'v1' },
  );
  assert.equal(badAudio.ok, false);
  assert.equal(badAudio.reason, 'invalid_track_type');
  assert.equal(state.audio_clips.length, 1);

  // Video asset onto audio track a1 must be rejected
  const badVideo = insertMediaPoolAsset(
    { id: 'v-1', kind: 'video', filename: 'shot.mp4', meta: { frames: 49 } },
    { editor, state, host, trackId: 'a1' },
  );
  assert.equal(badVideo.ok, false);
  assert.equal(badVideo.reason, 'invalid_track_type');

  // Single-track mode respects playheadFrame instead of always appending to the end
  const singleState = {
    version: 3,
    boxes: [
      { id: 'c1', frames: 49, prompt: 'First' },
      { id: 'c2', frames: 49, prompt: 'Second' },
    ],
  };
  const singleEditor = { state: singleState, readOnly: [], select() {}, commit() {} };
  const inserted = insertMediaPoolAsset(
    { id: 'v-mid', kind: 'video', filename: 'mid.mp4', meta: { box_id: 'c-mid', frames: 25 } },
    { editor: singleEditor, state: singleState, host, playheadFrame: 49 },
  );
  assert.equal(inserted.ok, true);
  assert.equal(inserted.index, 1);
  assert.deepEqual(singleState.boxes.map((b) => b.id), ['c1', 'c-mid', 'c2']);
});

test('MediaPoolDrawer resetForProject clears stale state and ignores in-flight loads from previous project', async () => {
  installDom();
  const body = document.createElement('body');
  document.body = body;
  const proto = Object.getPrototypeOf(document.createElement('div'));
  proto.focus ??= () => {};
  proto.scrollIntoView ??= () => {};

  let resolveOldLoad = null;
  let currentPid = 'proj-a';
  const payloadA = {
    project_id: 'proj-a',
    master_bin_id: 'bin-a-master',
    bins: [{ id: 'bin-a-master', name: 'Master', is_master: true }],
    assets: [{ id: 'asset-a', bin_id: 'bin-a-master', kind: 'still', label: 'A', filename: 'a.png' }],
  };
  const payloadB = {
    project_id: 'proj-b',
    master_bin_id: 'bin-b-master',
    bins: [{ id: 'bin-b-master', name: 'Master', is_master: true }],
    assets: [{ id: 'asset-b', bin_id: 'bin-b-master', kind: 'still', label: 'B', filename: 'b.png' }],
  };
  const fetchMock = (url) => {
    const u = String(url);
    if (u.includes('proj-a')) {
      return new Promise((resolve) => {
        resolveOldLoad = () => resolve({
          ok: true,
          status: 200,
          headers: { get: () => 'application/json' },
          async json() { return structuredClone(payloadA); },
          async text() { return JSON.stringify(payloadA); },
        });
      });
    }
    return Promise.resolve({
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      async json() { return structuredClone(payloadB); },
      async text() { return JSON.stringify(payloadB); },
    });
  };

  const studio = { _currentProjectId: () => currentPid, host: null };
  const drawer = new MediaPoolDrawer(studio, { fetchImpl: fetchMock });
  drawer.bins = [{ id: 'old-bin', name: 'Old', is_master: false }];
  drawer.assets = [{ id: 'old-asset', bin_id: 'old-bin', kind: 'still', label: 'Old', filename: 'old.png' }];
  drawer.selectedBinId = 'old-bin';
  drawer.searchQuery = 'old';

  const oldPromise = drawer.load({ projectId: 'proj-a' });
  // Switch to proj-b while proj-a is still in flight
  currentPid = 'proj-b';
  drawer.resetForProject('proj-b');
  assert.equal(drawer.bins.length, 0);
  assert.equal(drawer.assets.length, 0);
  assert.equal(drawer.selectedBinId, '');
  assert.equal(drawer.searchQuery, '');

  await drawer.load({ projectId: 'proj-b' });
  assert.equal(drawer.assets.length, 1);
  assert.equal(drawer.assets[0].id, 'asset-b');

  // Late response from proj-a must be ignored
  resolveOldLoad();
  await oldPromise;
  assert.equal(drawer.assets.length, 1);
  assert.equal(drawer.assets[0].id, 'asset-b');
});

test('relinkAssetWithFile enforces read-only, track locks, undoStep, trim clamping, and marker clamping', async () => {
  installDom();
  const body = document.createElement('body');
  document.body = body;
  const proto = Object.getPrototypeOf(document.createElement('div'));
  proto.focus ??= () => {};
  proto.scrollIntoView ??= () => {};

  const state = makeTimelineState();
  state.boxes[0].trim_in = 10;
  state.boxes[0].trim_out = 45;
  state.markers = [{ id: 'm1', frame: 40, label: 'Beat' }];

  let undoSteps = 0;
  let importCalls = 0;
  const editorHost = {
    undoStep() { undoSteps += 1; },
    showToast() {},
    setActiveTake() {},
  };
  const editor = {
    state,
    host: editorHost,
    readOnly: ['Rendering'],
    commit() {},
  };
  const timelineHost = {
    editor,
    importVideo: async (file, opts) => {
      importCalls += 1;
      return { ok: true, box_id: opts.boxId, frames: 25, width: 1280, height: 720, entry: { source_name: file.name, created: '2027-01-01T00:01:00' } };
    },
  };
  const fetchMock = async () => ({
    ok: true,
    status: 200,
    headers: { get: () => 'application/json' },
    async json() { return { project_id: 'proj-1', master_bin_id: 'b-master', bins: [{ id: 'b-master', name: 'Master', is_master: true }], assets: [] }; },
    async text() { return '{}'; },
  });
  const studio = { _currentProjectId: () => 'proj-1', host: timelineHost };
  const drawer = new MediaPoolDrawer(studio, { fetchImpl: fetchMock });

  const videoAsset = {
    id: 'a-v1',
    bin_id: 'b-master',
    kind: 'video',
    label: 'alley_broll.mp4',
    filename: 'alley_broll.mp4',
    meta: { box_id: 'clip-1', frames: 49 },
  };

  // Read-only blocks both stageFiles and relinkAssetWithFile
  const roStage = await drawer.stageFiles([{ name: 'x.png', type: 'image/png' }]);
  assert.equal(roStage.ok, false);
  const roRelink = await drawer.relinkAssetWithFile(videoAsset, { name: 'short.mp4', type: 'video/mp4' });
  assert.equal(roRelink.ok, false);
  assert.equal(importCalls, 0);

  // Locked track blocks relink before upload
  editor.readOnly = [];
  state.boxes[0].track = 'v2'; // v2 is locked in makeTimelineState()
  const lockedRelink = await drawer.relinkAssetWithFile(videoAsset, { name: 'short.mp4', type: 'video/mp4' });
  assert.equal(lockedRelink.ok, false);
  assert.equal(lockedRelink.reason, 'track_locked');
  assert.equal(importCalls, 0);

  // Unlocked track relinks with undoStep, trim_out clamped/removed, and marker clamped to new duration
  state.boxes[0].track = 'v1';
  const okRelink = await drawer.relinkAssetWithFile(videoAsset, { name: 'short.mp4', type: 'video/mp4' });
  assert.equal(okRelink.ok, true);
  assert.equal(state.boxes[0].frames, 25);
  assert.equal(state.boxes[0].trim_out, undefined);
  assert.ok(state.markers[0].frame <= 24);
  assert.equal(undoSteps, 2);
});

test('bin tree exposes aria-level and supports ArrowDown/ArrowUp/Home/End keyboard navigation', () => {
  installDom();
  const body = document.createElement('body');
  document.body = body;
  const proto = Object.getPrototypeOf(document.createElement('div'));
  proto.focus ??= () => {};
  proto.scrollIntoView ??= () => {};

  const drawer = new MediaPoolDrawer({ _currentProjectId: () => 'proj-1', host: null });
  drawer.masterBinId = 'b-master';
  drawer.bins = [
    { id: 'b-master', name: 'Master', parent_id: null, is_master: true },
    { id: 'b-broll', name: 'B-Roll', parent_id: 'b-master', is_master: false },
    { id: 'b-drone', name: 'Drone', parent_id: 'b-broll', is_master: false },
  ];
  drawer.selectedBinId = 'b-master';
  drawer.renderBins();

  const items = [...drawer.binTreeEl.children];
  assert.deepEqual(items.map((n) => n.getAttribute('aria-level')), ['1', '2', '3']);
  assert.deepEqual(items.map((n) => n.tabIndex), [0, -1, -1]);

  drawer.binTreeEl.dispatchEvent({ type: 'keydown', key: 'ArrowDown', preventDefault() {} });
  assert.equal(drawer.selectedBinId, 'b-broll');

  drawer.binTreeEl.dispatchEvent({ type: 'keydown', key: 'End', preventDefault() {} });
  assert.equal(drawer.selectedBinId, 'b-drone');

  drawer.binTreeEl.dispatchEvent({ type: 'keydown', key: 'ArrowUp', preventDefault() {} });
  assert.equal(drawer.selectedBinId, 'b-broll');

  drawer.binTreeEl.dispatchEvent({ type: 'keydown', key: 'Home', preventDefault() {} });
  assert.equal(drawer.selectedBinId, 'b-master');
});

test('Studio.onProjectSwitched reloads open Media Pool drawer with new projectId and skips load when hidden', async () => {
  installDom();
  const body = document.createElement('body');
  document.body = body;
  const proto = Object.getPrototypeOf(document.createElement('div'));
  proto.focus ??= () => {};
  proto.scrollIntoView ??= () => {};

  const requestedUrls = [];
  const fetchMock = async (url) => {
    requestedUrls.push(String(url));
    const pid = String(url).includes('proj-b') ? 'proj-b' : 'proj-a';
    const payload = {
      project_id: pid,
      master_bin_id: `master-${pid}`,
      bins: [{ id: `master-${pid}`, name: 'Master', parent_id: null, is_master: true }],
      assets: [{ id: `asset-${pid}`, bin_id: `master-${pid}`, kind: 'video', label: `${pid}.mp4`, filename: `${pid}.mp4`, meta: {} }],
    };
    return {
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      async json() { return payload; },
      async text() { return JSON.stringify(payload); },
    };
  };

  let currentProjectId = 'proj-a';
  const host = {
    projectStore: { projectId: 'proj-a' },
    editor: {
      state: makeTimelineState(),
      box: () => null,
      clearReviseBoxes() {},
    },
  };

  const studioStub = {
    host,
    mediaPoolVisible: true,
    _currentProjectId: (h) => h?.projectStore?.projectId ?? currentProjectId,
    _teardownTransientUi() {},
    _teardownExportUi() {},
    setScreen() {},
    pinNote: document.createElement('span'),
    projectActionNote: document.createElement('span'),
    pinMenu: document.createElement('div'),
    refreshProjectTrigger() {},
    refreshNativeStory() {},
    refreshCheckpoints() {},
    refresh() {},
  };

  const drawer = new MediaPoolDrawer(studioStub, { fetchImpl: fetchMock });
  drawer.root.hidden = false;
  studioStub.mediaPoolDrawer = drawer;

  await drawer.load({ projectId: 'proj-a', sync: true });
  assert.equal(drawer.assets.length, 1);
  assert.equal(drawer.assets[0].id, 'asset-proj-a');

  // Switch project while Media Pool drawer is visible -> resets & reloads for proj-b
  currentProjectId = 'proj-b';
  host.projectStore.projectId = 'proj-b';
  requestedUrls.length = 0;
  Studio.prototype.onProjectSwitched.call(studioStub);
  // Allow async load triggered by onProjectSwitched to settle
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(requestedUrls.length, 1);
  assert.match(requestedUrls[0], /\/h3c\/projects\/proj-b\/media-pool\?sync=1$/);
  assert.equal(drawer.projectId, 'proj-b');
  assert.equal(drawer.assets.length, 1);
  assert.equal(drawer.assets[0].id, 'asset-proj-b');

  // Switch project while Media Pool drawer is closed -> resets without fetching
  studioStub.mediaPoolVisible = false;
  drawer.root.hidden = true;
  currentProjectId = 'proj-c';
  host.projectStore.projectId = 'proj-c';
  requestedUrls.length = 0;
  Studio.prototype.onProjectSwitched.call(studioStub);
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(requestedUrls.length, 0);
  assert.equal(drawer.projectId, 'proj-c');
  assert.equal(drawer.assets.length, 0);
});

function setupTestDom() {
  installDom();
  const body = document.createElement('body');
  document.body = body;
  const proto = Object.getPrototypeOf(document.createElement('div'));
  proto.focus = function focus() {
    if (!this.disabled) document.activeElement = this;
  };
  proto.scrollIntoView ??= () => {};
  proto.select ??= () => {};
  return body;
}

function makeJsonResponse(payload, { ok = true, status = 200 } = {}) {
  return {
    ok,
    status,
    headers: { get: () => 'application/json' },
    async json() { return structuredClone(payload); },
    async text() { return JSON.stringify(payload); },
  };
}

test('deleteBin requires confirmation via openConfirmDialog, supports cancel with focus restore, and disables button while deleting', async () => {
  setupTestDom();

  let resolveDelete = null;
  const binPosts = [];
  const poolData = {
    project_id: 'proj-1',
    master_bin_id: 'b-master',
    bins: [
      { id: 'b-master', name: 'Master', parent_id: null, is_master: true },
      { id: 'b-broll', name: 'B-Roll', parent_id: 'b-master', is_master: false },
      { id: 'b-drone', name: 'Drone', parent_id: 'b-broll', is_master: false },
    ],
    assets: [
      { id: 'a1', bin_id: 'b-broll', kind: 'video', label: 'Shot 1', filename: 'shot1.mp4', meta: {} },
      { id: 'a2', bin_id: 'b-broll', kind: 'still', label: 'Plate 1', filename: 'plate1.png', meta: {} },
      { id: 'a3', bin_id: 'b-drone', kind: 'video', label: 'Aerial', filename: 'aerial.mp4', meta: {} },
    ],
  };

  const fetchMock = (url, options = {}) => {
    const u = String(url);
    const method = (options.method || 'GET').toUpperCase();
    if (u.includes('/media-pool/bins') && method === 'POST') {
      const body = JSON.parse(options.body);
      binPosts.push(body);
      return new Promise((resolve) => {
        resolveDelete = () => resolve(makeJsonResponse({
          project_id: 'proj-1',
          master_bin_id: 'b-master',
          moved_assets: 2,
          bins: [
            { id: 'b-master', name: 'Master', parent_id: null, is_master: true },
            { id: 'b-drone', name: 'Drone', parent_id: 'b-master', is_master: false },
          ],
          assets: [
            { id: 'a1', bin_id: 'b-master', kind: 'video', label: 'Shot 1', filename: 'shot1.mp4', meta: {} },
            { id: 'a2', bin_id: 'b-master', kind: 'still', label: 'Plate 1', filename: 'plate1.png', meta: {} },
            { id: 'a3', bin_id: 'b-drone', kind: 'video', label: 'Aerial', filename: 'aerial.mp4', meta: {} },
          ],
        }));
      });
    }
    return Promise.resolve(makeJsonResponse(poolData));
  };

  const studio = {
    _currentProjectId: () => 'proj-1',
    root: document.body,
    host: { editor: { state: makeTimelineState(), readOnly: [] } },
  };
  const drawer = new MediaPoolDrawer(studio, { fetchImpl: fetchMock });
  drawer.root.hidden = false;
  document.body.append(drawer.root);
  await drawer.load({ projectId: 'proj-1' });

  // Select custom bin B-Roll
  drawer.selectedBinId = 'b-broll';
  drawer.renderBins();
  drawer.deleteBinBtn.focus();

  // 1. Clicking Delete bin opens danger confirm dialog with bin name + direct asset & child bin counts
  drawer.deleteBinBtn.dispatchEvent({ type: 'click', preventDefault() {}, stopPropagation() {} });
  const dialogs1 = findAll(document.body, (n) => n.tagName === 'DIALOG' && n.classList?.contains('h3cx-confirm-dialog'));
  assert.equal(dialogs1.length, 1);
  const dlg1 = dialogs1[0];
  assert.equal(dlg1.getAttribute('role'), 'alertdialog');
  const msgText = findAll(dlg1, (n) => n.classList?.contains('h3cx-confirm-message')).map((n) => n.textContent).join(' ');
  assert.match(msgText, /B-Roll/);
  assert.match(msgText, /2 assets will move to Master/);
  assert.match(msgText, /1 child bin will move up/);

  const confirmBtn1 = findAll(dlg1, (n) => n.tagName === 'BUTTON' && n.textContent === 'Delete bin')[0];
  const cancelBtn1 = findAll(dlg1, (n) => n.tagName === 'BUTTON' && n.textContent === 'Cancel')[0];
  assert.ok(confirmBtn1?.classList?.contains('h3cx-confirm-danger'), 'Confirm button must have danger styling');
  assert.ok(cancelBtn1);

  // Cancel closes cleanly, sends no POST, and restores focus to Delete bin
  cancelBtn1.dispatchEvent({ type: 'click', preventDefault() {}, stopPropagation() {} });
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(binPosts.length, 0);
  assert.equal(Boolean(document.activeElement === drawer.deleteBinBtn), true);

  // 2. Confirming sends delete request, disables deleteBinBtn while in flight, and focuses newBinBtn on success
  const deletePromise = drawer.deleteBin('b-broll');
  const dlg2 = findAll(document.body, (n) => n.tagName === 'DIALOG' && n.classList?.contains('h3cx-confirm-dialog'))[0];
  assert.ok(dlg2);
  const confirmBtn2 = findAll(dlg2, (n) => n.tagName === 'BUTTON' && n.textContent === 'Delete bin')[0];
  confirmBtn2.dispatchEvent({ type: 'click', preventDefault() {}, stopPropagation() {} });
  await new Promise((r) => setTimeout(r, 0));

  assert.equal(binPosts.length, 1);
  assert.deepEqual(binPosts[0], { action: 'delete', bin_id: 'b-broll' });
  assert.equal(drawer.deleteBinBtn.disabled, true, 'deleteBinBtn must be disabled while delete request runs');

  resolveDelete();
  await deletePromise;
  assert.equal(drawer.selectedBinId, 'b-master');
  assert.equal(drawer.deleteBinBtn.disabled, false);
  assert.equal(Boolean(document.activeElement === drawer.newBinBtn), true, 'Focus must move to newBinBtn after successful delete');
});

test('load renders loading placeholder with aria-busy and clears it when data arrives', async () => {
  setupTestDom();

  let resolveLoad = null;
  const fetchMock = () => new Promise((resolve) => {
    resolveLoad = () => resolve(makeJsonResponse({
      project_id: 'proj-1',
      master_bin_id: 'b-master',
      bins: [{ id: 'b-master', name: 'Master', parent_id: null, is_master: true }],
      assets: [{ id: 'a1', bin_id: 'b-master', kind: 'still', label: 'Hero', filename: 'hero.png', meta: {} }],
    }));
  });

  const drawer = new MediaPoolDrawer({ _currentProjectId: () => 'proj-1', host: null }, { fetchImpl: fetchMock });
  document.body.append(drawer.root);

  const pending = drawer.load({ projectId: 'proj-1' });
  assert.equal(drawer.loading, true);
  assert.equal(drawer.assetsEl.getAttribute('aria-busy'), 'true');
  const loaders = findAll(drawer.assetsEl, (n) => n.classList?.contains('h3cmp-loading'));
  assert.equal(loaders.length, 1);
  assert.match(loaders[0].textContent, /Loading Media Pool/);
  assert.doesNotMatch(drawer.assetsEl.textContent, /No matching media in this bin/);

  resolveLoad();
  await pending;
  assert.equal(drawer.loading, false);
  assert.equal(drawer.assetsEl.getAttribute('aria-busy'), 'false');
  assert.equal(findAll(drawer.assetsEl, (n) => n.classList?.contains('h3cmp-loading')).length, 0);
  assert.equal(findAll(drawer.assetsEl, (n) => n.classList?.contains('h3cmp-card')).length, 1);
});

test('load failure renders error message and working inline Retry button', async () => {
  setupTestDom();

  let attempt = 0;
  const fetchMock = async () => {
    attempt += 1;
    if (attempt === 1) {
      return makeJsonResponse({ ok: false, error: 'Database temporarily locked.' }, { ok: false, status: 503 });
    }
    return makeJsonResponse({
      project_id: 'proj-1',
      master_bin_id: 'b-master',
      bins: [{ id: 'b-master', name: 'Master', parent_id: null, is_master: true }],
      assets: [{ id: 'a1', bin_id: 'b-master', kind: 'audio', label: 'VO 01', filename: 'vo01.wav', meta: {} }],
    });
  };

  const drawer = new MediaPoolDrawer({ _currentProjectId: () => 'proj-1', host: null }, { fetchImpl: fetchMock });
  document.body.append(drawer.root);

  await drawer.load({ projectId: 'proj-1' });
  assert.equal(attempt, 1);
  assert.equal(drawer.loading, false);
  const errorBox = findAll(drawer.assetsEl, (n) => n.classList?.contains('h3cmp-error'))[0];
  assert.ok(errorBox, 'Error container must render inside assetsEl on load failure');
  assert.match(errorBox.textContent, /Database temporarily locked/);
  const retryBtn = findAll(errorBox, (n) => n.tagName === 'BUTTON' && n.textContent === 'Retry')[0];
  assert.ok(retryBtn, 'Inline Retry button must render on load failure');

  retryBtn.dispatchEvent({ type: 'click', preventDefault() {}, stopPropagation() {} });
  await new Promise((r) => setTimeout(r, 0));

  assert.equal(attempt, 2);
  assert.equal(findAll(drawer.assetsEl, (n) => n.classList?.contains('h3cmp-error')).length, 0);
  assert.equal(findAll(drawer.assetsEl, (n) => n.classList?.contains('h3cmp-card')).length, 1);
});

test('in-flight mutation guard deduplicates rapid submissions on binSaveBtn, deleteBinBtn, nestSelect, and moveSel', async () => {
  setupTestDom();

  const requests = [];
  let pendingResolve = null;
  const basePayload = {
    project_id: 'proj-1',
    master_bin_id: 'b-master',
    bins: [
      { id: 'b-master', name: 'Master', parent_id: null, is_master: true },
      { id: 'b-broll', name: 'B-Roll', parent_id: 'b-master', is_master: false },
      { id: 'b-vo', name: 'VO', parent_id: 'b-master', is_master: false },
    ],
    assets: [
      { id: 'a1', bin_id: 'b-broll', kind: 'video', label: 'Clip 1', filename: 'clip1.mp4', meta: {} },
    ],
  };

  const fetchMock = (url, options = {}) => {
    const method = (options.method || 'GET').toUpperCase();
    if (method === 'GET') return Promise.resolve(makeJsonResponse(basePayload));
    requests.push({ url: String(url), body: JSON.parse(options.body) });
    return new Promise((resolve) => {
      pendingResolve = () => resolve(makeJsonResponse(basePayload));
    });
  };

  const studio = {
    _currentProjectId: () => 'proj-1',
    root: document.body,
    host: { editor: { state: makeTimelineState(), readOnly: [] } },
  };
  const drawer = new MediaPoolDrawer(studio, { fetchImpl: fetchMock });
  document.body.append(drawer.root);
  await drawer.load({ projectId: 'proj-1' });
  drawer.selectedBinId = 'b-broll';
  drawer.render();

  // 1. binSaveBtn / submitBinForm rapid double submit
  drawer.openBinForm('create');
  drawer.binNameInput.value = 'SFX';
  const p1 = drawer.submitBinForm();
  const p2 = drawer.submitBinForm();
  assert.equal(requests.length, 1);
  assert.equal(drawer.binSaveBtn.disabled, true);
  pendingResolve();
  await Promise.all([p1, p2]);
  assert.equal(drawer.binSaveBtn.disabled, false);

  // 2. nestSelect rapid double change
  requests.length = 0;
  drawer.nestSelect.value = 'b-vo';
  drawer.nestSelect.dispatchEvent({ type: 'change', preventDefault() {}, stopPropagation() {} });
  drawer.nestSelect.dispatchEvent({ type: 'change', preventDefault() {}, stopPropagation() {} });
  assert.equal(requests.length, 1);
  assert.equal(requests[0].body.action, 'nest');
  assert.equal(drawer.nestSelect.disabled, true);
  pendingResolve();
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(drawer.nestSelect.disabled, false);

  // 3. moveSel rapid double change
  requests.length = 0;
  const moveSel = findAll(drawer.assetsEl, (n) => n.tagName === 'SELECT')[0];
  assert.ok(moveSel);
  moveSel.value = 'b-vo';
  moveSel.dispatchEvent({ type: 'change', preventDefault() {}, stopPropagation() {} });
  moveSel.dispatchEvent({ type: 'change', preventDefault() {}, stopPropagation() {} });
  assert.equal(requests.length, 1);
  assert.deepEqual(requests[0].body, { asset_ids: ['a1'], bin_id: 'b-vo' });
  assert.equal(moveSel.disabled, true);
  pendingResolve();
  await new Promise((r) => setTimeout(r, 0));

  // 4. deleteBinBtn rapid double-click while confirm modal open and while delete in flight
  requests.length = 0;
  drawer.selectedBinId = 'b-broll';
  drawer.renderBins();
  drawer.deleteBinBtn.dispatchEvent({ type: 'click', preventDefault() {}, stopPropagation() {} });
  drawer.deleteBinBtn.dispatchEvent({ type: 'click', preventDefault() {}, stopPropagation() {} });
  const openDialogs = findAll(document.body, (n) => n.tagName === 'DIALOG' && n.classList?.contains('h3cx-confirm-dialog'));
  assert.equal(openDialogs.length, 1, 'Double-clicking Delete bin must not stack multiple confirmation dialogs');
  const confirmBtn = findAll(openDialogs[0], (n) => n.tagName === 'BUTTON' && n.textContent === 'Delete bin')[0];
  confirmBtn.dispatchEvent({ type: 'click', preventDefault() {}, stopPropagation() {} });
  await new Promise((r) => setTimeout(r, 0));
  drawer.deleteBinBtn.dispatchEvent({ type: 'click', preventDefault() {}, stopPropagation() {} });
  assert.equal(requests.length, 1);
  assert.equal(requests[0].body.action, 'delete');
  pendingResolve();
  await new Promise((r) => setTimeout(r, 0));
});

test('read-only mode disables all mutating controls, blocks handlers, and syncs via refreshUsage including empty drawer', async () => {
  setupTestDom();

  const requests = [];
  const state = makeTimelineState();
  const editor = {
    state,
    readOnly: ['Playback'],
    playheadFrame: 0,
    select() {},
    commit() {},
  };
  const studio = {
    _currentProjectId: () => 'proj-1',
    root: document.body,
    host: { editor, undoStep() {}, showToast() {} },
  };
  const payload = {
    project_id: 'proj-1',
    master_bin_id: 'b-master',
    bins: [
      { id: 'b-master', name: 'Master', parent_id: null, is_master: true },
      { id: 'b-broll', name: 'B-Roll', parent_id: 'b-master', is_master: false },
    ],
    assets: [
      { id: 'a1', bin_id: 'b-broll', kind: 'still', label: 'Plate', filename: 'plate.png', file: { filename: 'plate.png', type: 'input' }, meta: {} },
    ],
  };
  const fetchMock = async (url, options = {}) => {
    const method = (options.method || 'GET').toUpperCase();
    if (method !== 'GET') requests.push({ url: String(url), method });
    return makeJsonResponse(payload);
  };

  // Empty drawer: refreshUsage must still sync read-only controls when bins and assets are empty
  const emptyDrawer = new MediaPoolDrawer(studio, { fetchImpl: fetchMock });
  assert.equal(emptyDrawer.importBtn.disabled, true);
  assert.equal(emptyDrawer.newBinBtn.disabled, true);
  assert.equal(emptyDrawer.renameBinBtn.disabled, true);
  assert.equal(emptyDrawer.nestSelect.disabled, true);
  assert.equal(emptyDrawer.deleteBinBtn.disabled, true);
  editor.readOnly = [];
  emptyDrawer.refreshUsage();
  assert.equal(emptyDrawer.importBtn.disabled, false);
  assert.equal(emptyDrawer.newBinBtn.disabled, false);
  assert.equal(emptyDrawer.renameBinBtn.disabled, false);
  assert.equal(emptyDrawer.nestSelect.disabled, false);
  assert.equal(emptyDrawer.deleteBinBtn.disabled, false);

  // Populated drawer in read-only mode
  editor.readOnly = ['Batch render'];
  const drawer = new MediaPoolDrawer(studio, { fetchImpl: fetchMock });
  document.body.append(drawer.root);
  await drawer.load({ projectId: 'proj-1' });
  drawer.selectedBinId = 'b-broll';
  drawer.render();

  const cardButtons = findAll(drawer.assetsEl, (n) => n.tagName === 'BUTTON');
  const insertBtn = cardButtons.find((b) => b.textContent === 'Insert at Playhead');
  const relinkBtn = cardButtons.find((b) => b.textContent === 'Relink');
  const moveSel = findAll(drawer.assetsEl, (n) => n.tagName === 'SELECT')[0];
  assert.ok(insertBtn && relinkBtn && moveSel);

  // All 8 mutating controls must be disabled while read-only
  for (const ctrl of [
    drawer.importBtn,
    drawer.newBinBtn,
    drawer.renameBinBtn,
    drawer.nestSelect,
    drawer.deleteBinBtn,
    insertBtn,
    relinkBtn,
    moveSel,
  ]) {
    assert.equal(ctrl.disabled, true);
    assert.match(ctrl.title, /read-only/i);
  }

  // Browsing controls remain active
  assert.equal(Boolean(drawer.searchInput.disabled), false);
  assert.equal(Boolean(drawer.syncBtn.disabled), false);

  // Programmatic mutating handlers and bin-row drop are guarded
  drawer.openBinForm('create');
  assert.equal(drawer.binForm.hidden, true);
  drawer.binNameInput.value = 'Blocked';
  await drawer.submitBinForm();
  await drawer.nestBin('b-broll', 'b-master');
  await drawer.deleteBin('b-broll');
  await drawer.moveAssets(['a1'], 'b-master');
  const insertRes = drawer.insertAtPlayhead(drawer.assets[0]);
  assert.equal(insertRes.ok, false);
  assert.match(insertRes.error, /read-only/i);

  const binRow = [...drawer.binTreeEl.children][0];
  const dragData = serializeMediaPoolDrag(drawer.assets[0]);
  binRow.dispatchEvent({
    type: 'drop',
    dataTransfer: { types: [MEDIA_POOL_DRAG_MIME], getData: () => dragData },
    preventDefault() {},
    stopPropagation() {},
  });
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(requests.length, 0, 'Read-only guards must prevent all mutating POST requests');
  assert.equal(state.pictures.length, 1, 'Read-only guard must prevent timeline insertion');

  // Exiting read-only and calling refreshUsage re-enables all 8 controls immediately
  editor.readOnly = [];
  drawer.refreshUsage();
  const refreshedButtons = findAll(drawer.assetsEl, (n) => n.tagName === 'BUTTON');
  const refreshedInsert = refreshedButtons.find((b) => b.textContent === 'Insert at Playhead');
  const refreshedRelink = refreshedButtons.find((b) => b.textContent === 'Relink');
  const refreshedMove = findAll(drawer.assetsEl, (n) => n.tagName === 'SELECT')[0];
  for (const ctrl of [
    drawer.importBtn,
    drawer.newBinBtn,
    drawer.renameBinBtn,
    drawer.nestSelect,
    drawer.deleteBinBtn,
    refreshedInsert,
    refreshedRelink,
    refreshedMove,
  ]) {
    assert.equal(ctrl.disabled, false);
  }
});



