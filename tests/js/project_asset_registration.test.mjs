import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {performance} from 'node:perf_hooks';
import {fileURLToPath} from 'node:url';
import {cloneJSON, stringifyJSON} from '../../web/h3c_project.mjs';
import {referenceType} from '../../web/h3c_timeline_model.mjs';
import {
  DEFAULT_ASSET_UPLOAD_CONCURRENCY,
  registerProjectAssets,
} from '../../web/h3c_project_assets.mjs';

/**
 * Faithful baseline reference implementation of the pre-patch registerProjectFiles
 * (O(M^2) nested find/some scans + serial fetch/blob/upload waterfall + audioInfo probe)
 * used for output parity checks and before/after microbenchmarks.
 */
async function baselineRegisterProjectFiles(body, {
  priorTimeline = {},
  uploadedAssets = [],
  fetchFile,
  uploadAsset,
}) {
  const line = body.timeline;
  const old = priorTimeline;
  const fileKey = file => stringifyJSON([file?.type, file?.subfolder ?? '', file?.filename]);
  const targets = value => [
    ...Object.entries(value.reference_replacements ?? {}).map(([slot, item]) => ({file: item.file, binding: {kind: 'reference_replacement', slot}})),
    ...(value.pictures ?? []).map(item => ({file: item.file, binding: {kind: 'picture', slot: item.slot, ...(item.title ? {title: item.title} : {})}})),
    ...(value.audio_clips ?? []).map(item => ({file: item.file, binding: {kind: 'audio_clip', slot: item.slot}})),
    ...(value.voice_clips ?? []).map(item => ({file: item.file, binding: {kind: 'voice_clip', slot: item.slot}})),
    ...(value.plates ?? []).map(item => ({file: item.image, binding: {kind: 'plate', id: item.id}})),
    ...(value.boxes ?? []).flatMap(box => (box.previews ?? []).map(item => ({
      file: item.guide,
      binding: {kind: 'guide', box: box.id, ...(item.target ? {target: item.target} : {shot: item.shot})},
    }))),
    ...[
      ...(value.boxes ?? []).flatMap(box => (box.previews ?? []).flatMap(item => item.images ?? [])),
      ...(value.still_requests ?? []).flatMap(item => item.images ?? []),
      ...(value.reference_preparation?.assets ?? []).flatMap(item => item.candidates ?? []),
    ].map(image => ({
      file: image.file,
      binding: {kind: 'candidate', request_id: image.request_id, prompt_id: image.prompt_id, batch_index: image.batch_index},
    })),
  ].filter(item => item.file);
  const identity = binding => stringifyJSON([
    binding.kind, binding.slot, binding.id, binding.box,
    binding.kind === 'guide' ? binding.target ?? (binding.shot === 1 ? {kind: 'first'} : {kind: 'shot', shot: binding.shot}) : null,
    binding.request_id, binding.prompt_id, binding.batch_index,
  ]);
  const desired = [...new Map(targets(line).map(item => [identity(item.binding), item])).values()];
  const prior = targets(old);
  let bindings = cloneJSON(body.assets ?? []);
  for (const target of desired) {
    const was = prior.find(item => identity(item.binding) === identity(target.binding));
    const registered = bindings.some(asset => asset.bindings.some(binding => identity(binding) === identity(target.binding)));
    if (registered && was && fileKey(was.file) === fileKey(target.file)) {
      if (target.binding.kind === 'picture') {
        for (const asset of bindings) {
          for (const binding of asset.bindings) {
            if (identity(binding) !== identity(target.binding)) continue;
            if (target.binding.title) binding.title = target.binding.title;
            else delete binding.title;
          }
        }
      }
      continue;
    }
    let upload = uploadedAssets?.find(item => fileKey(item.file) === fileKey(target.file));
    if (!upload) {
      const response = await fetchFile(target.file);
      if (!response.ok) throw new Error('Could not read the selected source for this project.');
      const role = target.binding.kind === 'reference_replacement'
        ? {image: 'picture', video: 'video', audio: 'audio', video_audio: 'audio'}[referenceType(target.binding.slot)]
        : ['audio_clip', 'voice_clip'].includes(target.binding.kind) ? 'audio'
        : ['plate', 'guide', 'candidate'].includes(target.binding.kind) ? 'guide' : 'picture';
      const source = await response.blob();
      const uploaded = await uploadAsset(new File([source], target.file.filename), role, {probeAudio: true});
      uploadedAssets.push({asset_id: uploaded.asset_id, file: uploaded.file});
      upload = uploadedAssets.at(-1);
    }
    bindings = bindings.map(asset => ({...asset, bindings: asset.bindings.filter(binding => identity(binding) !== identity(target.binding))}));
    bindings.push({asset_id: upload.asset_id, bindings: [target.binding]});
    for (const authored of targets(line).filter(item => identity(item.binding) === identity(target.binding))) {
      Object.assign(authored.file, upload.file);
    }
  }
  const active = new Set(desired.map(item => identity(item.binding)));
  const textHash = line.timed_text?.source_sha256;
  bindings = bindings.map(asset => ({
    ...asset,
    bindings: asset.bindings.filter(binding => binding.kind !== 'whisper' || binding.source_sha256 === textHash),
  }));
  if (textHash && !bindings.some(asset => asset.bindings.some(binding => binding.kind === 'whisper'))) {
    bindings.push({asset_id: `asset_${textHash}`, bindings: [{kind: 'whisper', source_sha256: textHash}]});
  }
  body.assets = bindings.map(asset => ({
    ...asset,
    bindings: asset.bindings.filter(binding =>
      binding.kind === 'whisper'
      || (binding.kind === 'picture' && Number(binding.slot.slice(5)) <= 16)
      || active.has(identity(binding))),
  })).filter(asset => asset.bindings.length);
}

function makeFile(name, subfolder = 'h3_test', type = 'input') {
  return {type, subfolder, filename: name};
}

function makeRegisteredFixture(count) {
  const plates = [];
  const pictures = [];
  const audio_clips = [];
  const assets = [];
  for (let i = 0; i < count; i++) {
    const kindIndex = i % 3;
    if (kindIndex === 0) {
      const file = makeFile(`plate_${i}.png`, 'h3_plates');
      plates.push({id: `p_${i}`, image: file});
      assets.push({asset_id: `asset_p_${i}`, bindings: [{kind: 'plate', id: `p_${i}`}]});
    } else if (kindIndex === 1) {
      const slot = `image${17 + i}`;
      const file = makeFile(`pic_${i}.png`, 'h3_pictures');
      pictures.push({slot, title: `Pic ${i}`, file});
      assets.push({asset_id: `asset_pic_${i}`, bindings: [{kind: 'picture', slot, title: `Pic ${i}`}]});
    } else {
      const slot = `audio${i + 1}`;
      const file = makeFile(`aud_${i}.wav`, 'h3_audio');
      audio_clips.push({slot, file});
      assets.push({asset_id: `asset_aud_${i}`, bindings: [{kind: 'audio_clip', slot}]});
    }
  }
  const timeline = {plates, pictures, audio_clips, boxes: []};
  return {
    priorTimeline: cloneJSON(timeline),
    body: {timeline: cloneJSON(timeline), assets: cloneJSON(assets)},
  };
}

function makeUnregisteredFixture(count) {
  const plates = [];
  const audio_clips = [];
  for (let i = 0; i < count; i++) {
    if (i % 2 === 0) {
      plates.push({id: `new_p_${i}`, image: makeFile(`new_plate_${i}.png`, 'h3_plates')});
    } else {
      audio_clips.push({slot: `audio${i + 1}`, file: makeFile(`new_audio_${i}.wav`, 'h3_audio')});
    }
  }
  return {
    priorTimeline: {plates: [], audio_clips: [], boxes: []},
    body: {timeline: {plates, audio_clips, boxes: []}, assets: []},
  };
}

async function countJsonStringify(fn) {
  const original = JSON.stringify;
  let count = 0;
  JSON.stringify = function countedStringify(...args) {
    count += 1;
    return original.apply(this, args);
  };
  try {
    const result = await fn();
    return {count, result};
  } finally {
    JSON.stringify = original;
  }
}

test('registerProjectAssets produces identical body.assets and authored.file mutations across all binding kinds', async () => {
  const priorTimeline = {
    reference_replacements: {
      video1: {file: makeFile('ref_vid_old.mp4', 'h3_ref')},
      audio1: {file: makeFile('ref_aud_same.wav', 'h3_ref')},
    },
    pictures: [
      {slot: 'image17', title: 'Old Title', file: makeFile('pic17.png')},
      {slot: 'image18', title: 'Keep Empty', file: makeFile('pic18.png')},
      {slot: 'image19', title: 'Replaced Pic', file: makeFile('pic19_old.png')},
    ],
    audio_clips: [
      {slot: 'audio2', file: makeFile('clip2_same.wav')},
    ],
    voice_clips: [],
    plates: [
      {id: 'plate1', image: makeFile('plate1_same.png')},
    ],
    boxes: [
      {
        id: 'b1',
        previews: [
          {shot: 1, guide: makeFile('guide1_same.png'), images: []},
          {target: {kind: 'last'}, guide: makeFile('guide_last_old.png'), images: []},
        ],
      },
    ],
    still_requests: [],
    reference_preparation: {assets: []},
    timed_text: {source_sha256: 'hash_old'},
  };

  const nextTimeline = {
    reference_replacements: {
      video1: {file: makeFile('ref_vid_new.mp4', 'h3_ref')},
      audio1: {file: makeFile('ref_aud_same.wav', 'h3_ref')},
    },
    pictures: [
      {slot: 'image17', title: 'New Title', file: makeFile('pic17.png')},
      {slot: 'image18', file: makeFile('pic18.png')},
      {slot: 'image19', title: 'Replaced Pic', file: makeFile('pic19_new.png')},
    ],
    audio_clips: [
      {slot: 'audio2', file: makeFile('clip2_same.wav')},
      {slot: 'audio3', file: makeFile('clip3_new.wav')},
    ],
    voice_clips: [
      {slot: 'audio4', file: makeFile('voice4_new.wav')},
    ],
    plates: [
      {id: 'plate1', image: makeFile('plate1_same.png')},
      {id: 'plate2', image: makeFile('plate2_preuploaded.png')},
    ],
    boxes: [
      {
        id: 'b1',
        previews: [
          {
            shot: 1,
            guide: makeFile('guide1_same.png'),
            images: [
              {request_id: 'r1', prompt_id: 'pr1', batch_index: 0, file: makeFile('cand_dup.png')},
            ],
          },
          {target: {kind: 'last'}, guide: makeFile('guide_last_new.png'), images: []},
        ],
      },
    ],
    still_requests: [
      {
        images: [
          {request_id: 'r1', prompt_id: 'pr1', batch_index: 0, file: makeFile('cand_dup.png')},
        ],
      },
    ],
    reference_preparation: {
      assets: [
        {
          candidates: [
            {request_id: 'r2', prompt_id: 'pr2', batch_index: 1, file: makeFile('cand_prep.png')},
          ],
        },
      ],
    },
    timed_text: {source_sha256: 'hash_new'},
  };

  const initialAssets = [
    {asset_id: 'a_ref_vid', bindings: [{kind: 'reference_replacement', slot: 'video1'}]},
    {asset_id: 'a_ref_aud', bindings: [{kind: 'reference_replacement', slot: 'audio1'}]},
    {asset_id: 'a_pic_low', bindings: [{kind: 'picture', slot: 'image3', title: 'Slot <= 16 kept'}]},
    {
      asset_id: 'a_pic_shared',
      bindings: [
        {kind: 'picture', slot: 'image17', title: 'Old Title'},
        {kind: 'picture', slot: 'image18', title: 'Keep Empty'},
      ],
    },
    {asset_id: 'a_pic19', bindings: [{kind: 'picture', slot: 'image19', title: 'Replaced Pic'}]},
    {asset_id: 'a_aud2', bindings: [{kind: 'audio_clip', slot: 'audio2'}]},
    {asset_id: 'a_plate1', bindings: [{kind: 'plate', id: 'plate1'}]},
    {asset_id: 'a_guide1', bindings: [{kind: 'guide', box: 'b1', target: {kind: 'first'}}]},
    {asset_id: 'a_guide_last', bindings: [{kind: 'guide', box: 'b1', target: {kind: 'last'}}]},
    {asset_id: 'a_stale', bindings: [{kind: 'plate', id: 'removed_plate'}]},
    {asset_id: 'asset_hash_old', bindings: [{kind: 'whisper', source_sha256: 'hash_old'}]},
  ];

  const preuploaded = [
    {
      asset_id: 'asset_preuploaded_plate2',
      file: {type: 'input', subfolder: 'h3_test', filename: 'plate2_preuploaded.png'},
    },
  ];

  const makeMockIO = () => ({
    fetchFile: async file => ({
      ok: true,
      blob: async () => new Blob([`bytes:${file.filename}`]),
    }),
    uploadAsset: async (file, role) => ({
      asset_id: `uploaded_${role}_${file.name}`,
      file: {type: 'input', subfolder: `managed_${role}`, filename: `reg_${file.name}`},
    }),
  });

  const baselineBody = {timeline: cloneJSON(nextTimeline), assets: cloneJSON(initialAssets)};
  const patchedBody = {timeline: cloneJSON(nextTimeline), assets: cloneJSON(initialAssets)};

  await baselineRegisterProjectFiles(baselineBody, {
    priorTimeline: cloneJSON(priorTimeline),
    uploadedAssets: cloneJSON(preuploaded),
    ...makeMockIO(),
  });

  await registerProjectAssets(patchedBody, {
    priorTimeline: cloneJSON(priorTimeline),
    uploadedAssets: cloneJSON(preuploaded),
    ...makeMockIO(),
  });

  assert.deepEqual(patchedBody.assets, baselineBody.assets);
  assert.deepEqual(patchedBody.timeline, baselineBody.timeline);

  // Verify specific semantics:
  // 1. Picture slot <= 16 preserved even though absent from nextTimeline.pictures
  assert.ok(patchedBody.assets.some(a => a.asset_id === 'a_pic_low'));
  // 2. Stale plate removed
  assert.ok(!patchedBody.assets.some(a => a.asset_id === 'a_stale'));
  // 3. Picture title updated & deleted in place
  const pic17 = patchedBody.assets.flatMap(a => a.bindings).find(b => b.kind === 'picture' && b.slot === 'image17');
  const pic18 = patchedBody.assets.flatMap(a => a.bindings).find(b => b.kind === 'picture' && b.slot === 'image18');
  assert.equal(pic17.title, 'New Title');
  assert.equal('title' in pic18, false);
  // 4. Duplicate authored candidate items both updated to registered file
  assert.equal(patchedBody.timeline.boxes[0].previews[0].images[0].file.filename, 'reg_cand_dup.png');
  assert.equal(patchedBody.timeline.still_requests[0].images[0].file.filename, 'reg_cand_dup.png');
  // 5. Whisper updated to hash_new
  assert.ok(patchedBody.assets.some(a => a.asset_id === 'asset_hash_new' && a.bindings[0].kind === 'whisper'));
  assert.ok(!patchedBody.assets.some(a => a.asset_id === 'asset_hash_old'));
});

test('registerProjectAssets deduplicates unregistered uploads sharing the same fileKey', async () => {
  const sharedFileA = makeFile('shared_hero.png', 'h3_shared');
  const sharedFileB = makeFile('shared_hero.png', 'h3_shared');
  const sharedFileC = makeFile('shared_hero.png', 'h3_shared');

  const body = {
    timeline: {
      pictures: [{slot: 'image17', title: 'Hero', file: sharedFileA}],
      plates: [{id: 'plate_hero', image: sharedFileB}],
      boxes: [{id: 'b1', previews: [{shot: 1, guide: sharedFileC, images: []}]}],
    },
    assets: [],
  };

  let fetchCalls = 0;
  let uploadCalls = 0;
  await registerProjectAssets(body, {
    priorTimeline: {},
    uploadedAssets: [],
    fetchFile: async () => {
      fetchCalls += 1;
      return {ok: true, blob: async () => new Blob(['hero-bytes'])};
    },
    uploadAsset: async (file, role) => {
      uploadCalls += 1;
      return {
        asset_id: 'asset_shared_hero',
        file: {type: 'input', subfolder: `managed_${role}`, filename: 'registered_shared_hero.png'},
      };
    },
  });

  assert.equal(fetchCalls, 1, 'shared fileKey must trigger only one /view fetch');
  assert.equal(uploadCalls, 1, 'shared fileKey must trigger only one upload');
  assert.equal(body.assets.length, 3, 'all three bindings must be registered');
  assert.ok(body.assets.every(a => a.asset_id === 'asset_shared_hero'));
  assert.equal(body.timeline.pictures[0].file.filename, 'registered_shared_hero.png');
  assert.equal(body.timeline.plates[0].image.filename, 'registered_shared_hero.png');
  assert.equal(body.timeline.boxes[0].previews[0].guide.filename, 'registered_shared_hero.png');
});

test('registerProjectAssets runs unregistered uploads in bounded parallel waves (fails if strictly serial)', async () => {
  const count = 24;
  const concurrency = DEFAULT_ASSET_UPLOAD_CONCURRENCY;
  const {priorTimeline, body} = makeUnregisteredFixture(count);

  let inFlight = 0;
  let peakInFlight = 0;
  let uploadCount = 0;
  const delayMs = 10;

  await registerProjectAssets(body, {
    priorTimeline,
    uploadedAssets: [],
    concurrency,
    fetchFile: async file => {
      inFlight += 1;
      peakInFlight = Math.max(peakInFlight, inFlight);
      await new Promise(resolve => setTimeout(resolve, delayMs));
      return {
        ok: true,
        blob: async () => new Blob([file.filename]),
      };
    },
    uploadAsset: async (file, role) => {
      await new Promise(resolve => setTimeout(resolve, delayMs));
      inFlight -= 1;
      uploadCount += 1;
      return {
        asset_id: `asset_${role}_${file.name}`,
        file: {type: 'input', subfolder: `managed_${role}`, filename: `reg_${file.name}`},
      };
    },
  });

  assert.equal(uploadCount, count);
  assert.equal(body.assets.length, count);
  assert.ok(peakInFlight > 1, `expected concurrent uploads (peakInFlight=${peakInFlight}), not strictly serial execution`);
  assert.ok(peakInFlight <= concurrency, `expected peakInFlight (${peakInFlight}) <= concurrency (${concurrency})`);
  assert.equal(peakInFlight, concurrency, `expected pool to saturate up to concurrency=${concurrency}`);
});

test('registerProjectFiles skips /h3c/audio/info while direct uploadAudio preserves audioInfo', () => {
  const source = fs.readFileSync(
    fileURLToPath(new URL('../../web/h3c_timeline.js', import.meta.url)),
    'utf8',
  );
  // uploadProjectAsset accepts probeAudio defaulting to true and gates audioInfo on it
  assert.match(source, /async uploadProjectAsset\(file,\s*kind,\s*expectedHash,\s*\{probeAudio\s*=\s*true\}\s*=\s*\{\}\)/);
  assert.match(source, /kind === 'audio' && probeAudio \? await this\.audioInfo\(sourceFile\) : \{\}/);
  // registerProjectFiles disables audioInfo probing via internal _uploadProjectAsset
  assert.match(source, /this\._uploadProjectAsset\(file,\s*role,\s*undefined,\s*\{probeAudio:\s*false\}\)/);
  // uploadAudio keeps default probeAudio = true
  assert.match(source, /async uploadAudio\(file\)\s*\{[\s\S]*?if \(this\.project\) return this\.uploadProjectAsset\(file,\s*'audio'\);/);
});

test('registerProjectAssets aborts cleanly and propagates errors without mutating body.assets or authored files', async () => {
  const {priorTimeline, body} = makeUnregisteredFixture(12);
  const originalAssets = cloneJSON(body.assets);
  const originalTimeline = cloneJSON(body.timeline);

  // Case 1: /view returns non-ok
  let fetchAttempts = 0;
  await assert.rejects(
    registerProjectAssets(body, {
      priorTimeline,
      uploadedAssets: [],
      concurrency: 4,
      fetchFile: async () => {
        fetchAttempts += 1;
        if (fetchAttempts === 2) return {ok: false, status: 404};
        await new Promise(resolve => setTimeout(resolve, 15));
        return {ok: true, blob: async () => new Blob(['ok'])};
      },
      uploadAsset: async (file, role) => ({
        asset_id: `a_${file.name}`,
        file: {type: 'input', subfolder: role, filename: `reg_${file.name}`},
      }),
    }),
    /Could not read the selected source for this project\./,
  );
  assert.deepEqual(body.assets, originalAssets);
  assert.deepEqual(body.timeline, originalTimeline);
  assert.ok(fetchAttempts < 12, `expected worker pool to stop scheduling new jobs after failure (started ${fetchAttempts}/12)`);

  // Case 2: uploadAsset rejects
  await assert.rejects(
    registerProjectAssets(body, {
      priorTimeline,
      uploadedAssets: [],
      concurrency: 4,
      fetchFile: async () => ({ok: true, blob: async () => new Blob(['ok'])}),
      uploadAsset: async () => {
        throw new Error('Could not upload project source.');
      },
    }),
    /Could not upload project source\./,
  );
  assert.deepEqual(body.assets, originalAssets);
  assert.deepEqual(body.timeline, originalTimeline);
});

test('scaling regression & microbenchmark: steady-state JSON.stringify scales O(M) and batch uploads run concurrently (M=50, M=200)', async () => {
  const results = {};

  for (const M of [50, 200]) {
    // 1. Steady-state save (0 new uploads): baseline vs patched
    const baseFix = makeRegisteredFixture(M);
    const patchFix = makeRegisteredFixture(M);

    const t0 = performance.now();
    const baseStats = await countJsonStringify(() => baselineRegisterProjectFiles(baseFix.body, {
      priorTimeline: baseFix.priorTimeline,
      uploadedAssets: [],
      fetchFile: async () => { throw new Error('unexpected fetch'); },
      uploadAsset: async () => { throw new Error('unexpected upload'); },
    }));
    const baseMs = performance.now() - t0;

    const t1 = performance.now();
    const patchStats = await countJsonStringify(() => registerProjectAssets(patchFix.body, {
      priorTimeline: patchFix.priorTimeline,
      uploadedAssets: [],
      fetchFile: async () => { throw new Error('unexpected fetch'); },
      uploadAsset: async () => { throw new Error('unexpected upload'); },
    }));
    const patchMs = performance.now() - t1;

    assert.deepEqual(patchFix.body.assets, baseFix.body.assets);

    // 2. Batch import of M unregistered assets with simulated 2ms network RTT
    const rttMs = 2;
    const baseUploadFix = makeUnregisteredFixture(M);
    const patchUploadFix = makeUnregisteredFixture(M);

    let baseAudioProbes = 0;
    let basePeak = 0;
    let baseInFlight = 0;
    const tu0 = performance.now();
    await baselineRegisterProjectFiles(baseUploadFix.body, {
      priorTimeline: baseUploadFix.priorTimeline,
      uploadedAssets: [],
      fetchFile: async file => {
        baseInFlight += 1;
        basePeak = Math.max(basePeak, baseInFlight);
        await new Promise(resolve => setTimeout(resolve, rttMs));
        return {ok: true, blob: async () => new Blob([file.filename])};
      },
      uploadAsset: async (file, role, {probeAudio = true} = {}) => {
        await new Promise(resolve => setTimeout(resolve, rttMs));
        if (role === 'audio' && probeAudio) {
          baseAudioProbes += 1;
          await new Promise(resolve => setTimeout(resolve, rttMs));
        }
        baseInFlight -= 1;
        return {
          asset_id: `a_${file.name}`,
          file: {type: 'input', subfolder: `managed_${role}`, filename: `reg_${file.name}`},
        };
      },
    });
    const baseUploadMs = performance.now() - tu0;

    let patchAudioProbes = 0;
    let patchPeak = 0;
    let patchInFlight = 0;
    const tu1 = performance.now();
    await registerProjectAssets(patchUploadFix.body, {
      priorTimeline: patchUploadFix.priorTimeline,
      uploadedAssets: [],
      concurrency: DEFAULT_ASSET_UPLOAD_CONCURRENCY,
      fetchFile: async file => {
        patchInFlight += 1;
        patchPeak = Math.max(patchPeak, patchInFlight);
        await new Promise(resolve => setTimeout(resolve, rttMs));
        return {ok: true, blob: async () => new Blob([file.filename])};
      },
      uploadAsset: async (file, role) => {
        await new Promise(resolve => setTimeout(resolve, rttMs));
        patchInFlight -= 1;
        return {
          asset_id: `a_${file.name}`,
          file: {type: 'input', subfolder: `managed_${role}`, filename: `reg_${file.name}`},
        };
      },
    });
    const patchUploadMs = performance.now() - tu1;

    assert.deepEqual(patchUploadFix.body.assets, baseUploadFix.body.assets);
    assert.equal(basePeak, 1);
    assert.equal(patchAudioProbes, 0);
    assert.ok(baseAudioProbes > 0);
    assert.ok(patchPeak >= 4 && patchPeak <= DEFAULT_ASSET_UPLOAD_CONCURRENCY,
      `M=${M}: expected bounded concurrency (4..${DEFAULT_ASSET_UPLOAD_CONCURRENCY}), got peakInFlight=${patchPeak}`);

    results[M] = {
      steadyBaseCalls: baseStats.count,
      steadyPatchCalls: patchStats.count,
      steadyBaseMs: Number(baseMs.toFixed(2)),
      steadyPatchMs: Number(patchMs.toFixed(2)),
      batchBaseMs: Number(baseUploadMs.toFixed(1)),
      batchPatchMs: Number(patchUploadMs.toFixed(1)),
      batchBasePeak: basePeak,
      batchPatchPeak: patchPeak,
      batchBaseAudioProbes: baseAudioProbes,
      batchPatchAudioProbes: patchAudioProbes,
    };
  }

  // Quadratic scaling regression check:
  // Going from M=50 to M=200 (4x assets): O(M) scales ~4x, whereas O(M^2) scales ~16x.
  const patchScaleRatio = results[200].steadyPatchCalls / results[50].steadyPatchCalls;
  const baseScaleRatio = results[200].steadyBaseCalls / results[50].steadyBaseCalls;
  assert.ok(baseScaleRatio > 12, `expected baseline to exhibit quadratic scaling (~16x), got ${baseScaleRatio.toFixed(2)}x`);
  assert.ok(patchScaleRatio < 5, `expected patched JSON.stringify calls to scale linearly (~4x), got ${patchScaleRatio.toFixed(2)}x`);
  assert.ok(results[200].steadyPatchCalls < results[200].steadyBaseCalls / 10,
    `expected >10x fewer JSON.stringify calls at M=200 (patched=${results[200].steadyPatchCalls}, baseline=${results[200].steadyBaseCalls})`);

  // Batch upload speedup check: bounded concurrency must beat serial waterfall significantly
  assert.ok(results[50].batchPatchMs < results[50].batchBaseMs * 0.5,
    `expected M=50 batch upload to be >2x faster than serial (patched=${results[50].batchPatchMs}ms, baseline=${results[50].batchBaseMs}ms)`);
  assert.ok(results[200].batchPatchMs < results[200].batchBaseMs * 0.5,
    `expected M=200 batch upload to be >2x faster than serial (patched=${results[200].batchPatchMs}ms, baseline=${results[200].batchBaseMs}ms)`);

  console.log('# Microbenchmark summary (baseline vs patched):', JSON.stringify(results));
});
