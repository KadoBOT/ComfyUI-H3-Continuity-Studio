import test from 'node:test';
import assert from 'node:assert/strict';

import {
  CAST_ASSETS_IMPORT_URL,
  CAST_ASSETS_URL,
  castAssetMediaUrl,
  deleteCastAsset,
  fetchCastAssets,
  formatCastAssetMediaSummary,
  formatImportSummary,
  formatTagsInput,
  importCastAssets,
  parseTagsInput,
  saveCastAsset,
  updateCastAsset,
} from '../../web/h3c_cast_library.mjs';

function makeResponse(body, {ok = true, status = 200} = {}) {
  return {
    ok,
    status,
    statusText: ok ? 'OK' : 'Error',
    async text() {
      return typeof body === 'string' ? body : JSON.stringify(body);
    },
  };
}

test('cast_library pure formatting and URL helpers handle tags, media summaries, and URLs', () => {
  assert.equal(castAssetMediaUrl('asset_1', 'pic 1.png'), '/h3c/cast-assets/asset_1/media/pic%201.png');
  assert.equal(castAssetMediaUrl('', 'pic.png'), '');
  assert.equal(castAssetMediaUrl('asset_1', ''), '');

  assert.deepEqual(parseTagsInput(' hero, Noir, HERO, , detective '), ['hero', 'Noir', 'detective']);
  assert.deepEqual(parseTagsInput(['lead', 'Lead', 'protagonist']), ['lead', 'protagonist']);
  assert.equal(formatTagsInput(['hero', 'noir', '']), 'hero, noir');

  assert.equal(formatCastAssetMediaSummary({pictures: [], voice_clip: null}), 'Text only');
  assert.equal(formatCastAssetMediaSummary({pictures: [{filename: 'a.png'}]}), '1 picture');
  assert.equal(
    formatCastAssetMediaSummary({pictures: [{filename: 'a.png'}, {filename: 'b.png'}], voice_clip: {filename: 'v.wav'}}),
    '2 pictures · voice clip',
  );

  assert.equal(formatImportSummary([]), 'No Cast assets were imported.');
  assert.equal(
    formatImportSummary([{name: 'Maya', pictures: ['image17'], voice_clip: 'audio4'}]),
    'Imported “Maya” into Cast (@image17, @audio4). Existing clip prompts stay unchanged.',
  );
  assert.equal(
    formatImportSummary([
      {name: 'Maya'}, {name: 'Diner'}, {name: 'Compass'}, {name: 'Taxi'},
    ]),
    'Imported 4 Cast assets (Maya, Diner, Compass +1 more). Existing clip prompts stay unchanged.',
  );
});

test('cast_library HTTP client helpers send expected URLs, methods, and payloads', async () => {
  const calls = [];
  const fakeFetch = async (url, init = {}) => {
    calls.push({url, method: init.method, body: init.body ? JSON.parse(init.body) : null});
    if (url.startsWith(CAST_ASSETS_IMPORT_URL)) {
      return makeResponse({ok: true, imported: [{id: 'e2', name: 'Maya', pictures: ['image17']}]});
    }
    if (init.method === 'DELETE') return makeResponse({ok: true, deleted: true});
    if (init.method === 'PUT') return makeResponse({ok: true, asset: {id: 'a1', name: 'Maya V2'}});
    if (init.method === 'POST') return makeResponse({ok: true, asset: {id: 'a1', name: 'Maya'}});
    return makeResponse({ok: true, assets: [{id: 'a1', name: 'Maya'}], total: 1});
  };

  const listed = await fetchCastAssets(fakeFetch, {q: 'maya', kind: 'character', tag: 'lead'});
  assert.equal(listed.total, 1);
  assert.equal(calls[0].method, 'GET');
  assert.equal(calls[0].url, `${CAST_ASSETS_URL}?q=maya&kind=character&tag=lead`);

  const saved = await saveCastAsset(fakeFetch, {timeline: {bible: {entities: []}}, entity_id: 'e1'});
  assert.equal(saved.asset.id, 'a1');
  assert.equal(calls[1].method, 'POST');
  assert.equal(calls[1].url, CAST_ASSETS_URL);
  assert.equal(calls[1].body.entity_id, 'e1');

  const updated = await updateCastAsset(fakeFetch, 'a1', {name: 'Maya V2', tags: ['lead']});
  assert.equal(updated.asset.name, 'Maya V2');
  assert.equal(calls[2].method, 'PUT');
  assert.equal(calls[2].url, `${CAST_ASSETS_URL}/a1`);
  assert.deepEqual(calls[2].body, {name: 'Maya V2', tags: ['lead']});

  const imported = await importCastAssets(fakeFetch, {assetIds: ['a1'], timeline: {boxes: []}});
  assert.equal(imported.imported.length, 1);
  assert.equal(calls[3].method, 'POST');
  assert.equal(calls[3].url, CAST_ASSETS_IMPORT_URL);
  assert.deepEqual(calls[3].body, {asset_ids: ['a1'], timeline: {boxes: []}});

  const removed = await deleteCastAsset(fakeFetch, 'a1');
  assert.equal(removed.deleted, true);
  assert.equal(calls[4].method, 'DELETE');
  assert.equal(calls[4].url, `${CAST_ASSETS_URL}/a1`);
});

test('cast_library HTTP client surfaces server error messages', async () => {
  const failingFetch = async () => makeResponse({ok: false, error: 'Cast asset not found.'}, {ok: false, status: 404});
  await assert.rejects(
    () => deleteCastAsset(failingFetch, 'missing'),
    /Cast asset not found\./,
  );
});
