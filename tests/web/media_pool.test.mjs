import test from 'node:test';
import assert from 'node:assert/strict';
import { installDom, findAll } from './fake_dom.mjs';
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
