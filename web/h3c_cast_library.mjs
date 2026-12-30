// Workspace Cast asset library client & helpers for H3 Continuity Studio.
// Talks to /h3c/cast-assets* to save, browse, search, update, delete, and import
// reusable characters, places, and props with copied reference pictures and voice clips.

import {buildHttpError, readJsonResponseSafe} from './h3c_copy.mjs?v=d89bc6b31170';

export const CAST_ASSETS_URL = '/h3c/cast-assets';
export const CAST_ASSETS_IMPORT_URL = '/h3c/cast-assets/import';
export const CAST_ASSET_KINDS = Object.freeze(['character', 'place', 'prop']);

export function castAssetMediaUrl(assetId, filename) {
  if (!assetId || !filename) return '';
  return `/h3c/cast-assets/${encodeURIComponent(String(assetId))}/media/${encodeURIComponent(String(filename))}`;
}

export function parseTagsInput(raw) {
  if (Array.isArray(raw)) {
    return parseTagsInput(raw.join(','));
  }
  const seen = new Set();
  const out = [];
  for (const part of String(raw ?? '').split(',')) {
    const clean = part.trim();
    if (!clean) continue;
    const key = clean.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(clean);
  }
  return out;
}

export function formatTagsInput(tags) {
  if (!Array.isArray(tags)) return '';
  return tags.filter((t) => typeof t === 'string' && t.trim()).join(', ');
}

export function formatCastAssetMediaSummary(asset) {
  const picCount = Array.isArray(asset?.pictures) ? asset.pictures.length : 0;
  const hasVoice = Boolean(asset?.voice_clip?.filename);
  const parts = [];
  if (picCount > 0) parts.push(`${picCount} ${picCount === 1 ? 'picture' : 'pictures'}`);
  if (hasVoice) parts.push('voice clip');
  return parts.length ? parts.join(' · ') : 'Text only';
}

export function formatImportSummary(imported) {
  const list = Array.isArray(imported) ? imported : [];
  if (!list.length) return 'No Cast assets were imported.';
  if (list.length === 1) {
    const item = list[0];
    const slots = [...(Array.isArray(item.pictures) ? item.pictures : []), ...(item.voice_clip ? [item.voice_clip] : [])];
    const slotText = slots.length ? ` (${slots.map((s) => `@${s}`).join(', ')})` : '';
    return `Imported “${item.name}” into Cast${slotText}. Existing clip prompts stay unchanged.`;
  }
  const names = list.map((item) => item.name).filter(Boolean).slice(0, 3).join(', ');
  const more = list.length > 3 ? ` +${list.length - 3} more` : '';
  return `Imported ${list.length} Cast assets (${names}${more}). Existing clip prompts stay unchanged.`;
}

function resolveFetch(fetchImpl) {
  if (typeof fetchImpl === 'function') return fetchImpl;
  if (typeof globalThis.fetch === 'function') return globalThis.fetch.bind(globalThis);
  return null;
}

export async function fetchCastAssets(fetchImpl, {q = '', kind = '', tag = ''} = {}) {
  const fn = resolveFetch(fetchImpl);
  if (!fn) {
    throw new Error('Workspace Cast Library is unavailable while ComfyUI is offline.');
  }
  const params = new URLSearchParams();
  if (String(q || '').trim()) params.set('q', String(q).trim());
  if (String(kind || '').trim()) params.set('kind', String(kind).trim());
  if (String(tag || '').trim()) params.set('tag', String(tag).trim());
  const url = params.toString() ? `${CAST_ASSETS_URL}?${params}` : CAST_ASSETS_URL;
  const response = await fn(url, {method: 'GET'});
  const {data, rawText} = await readJsonResponseSafe(response);
  if (!response.ok || data?.ok === false) {
    throw buildHttpError(response, {data, rawText, fallback: 'Could not load workspace Cast assets.'});
  }
  return data;
}

export async function saveCastAsset(fetchImpl, payload) {
  const fn = resolveFetch(fetchImpl);
  if (!fn) {
    throw new Error('Saving to Workspace Cast Library is unavailable while ComfyUI is offline.');
  }
  const response = await fn(CAST_ASSETS_URL, {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(payload ?? {}),
  });
  const {data, rawText} = await readJsonResponseSafe(response);
  if (!response.ok || data?.ok === false) {
    throw buildHttpError(response, {data, rawText, fallback: 'Could not save Cast asset to workspace library.'});
  }
  return data;
}

export async function updateCastAsset(fetchImpl, assetId, payload) {
  const fn = resolveFetch(fetchImpl);
  if (!fn) {
    throw new Error('Updating workspace Cast assets is unavailable while ComfyUI is offline.');
  }
  const response = await fn(`${CAST_ASSETS_URL}/${encodeURIComponent(String(assetId))}`, {
    method: 'PUT',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(payload ?? {}),
  });
  const {data, rawText} = await readJsonResponseSafe(response);
  if (!response.ok || data?.ok === false) {
    throw buildHttpError(response, {data, rawText, fallback: 'Could not update workspace Cast asset.'});
  }
  return data;
}

export async function deleteCastAsset(fetchImpl, assetId) {
  const fn = resolveFetch(fetchImpl);
  if (!fn) {
    throw new Error('Deleting workspace Cast assets is unavailable while ComfyUI is offline.');
  }
  const response = await fn(`${CAST_ASSETS_URL}/${encodeURIComponent(String(assetId))}`, {
    method: 'DELETE',
  });
  const {data, rawText} = await readJsonResponseSafe(response);
  if (!response.ok || data?.ok === false) {
    throw buildHttpError(response, {data, rawText, fallback: 'Could not delete workspace Cast asset.'});
  }
  return data;
}

export async function importCastAssets(fetchImpl, {assetIds, timeline}) {
  const fn = resolveFetch(fetchImpl);
  if (!fn) {
    throw new Error('Importing from Workspace Cast Library is unavailable while ComfyUI is offline.');
  }
  const response = await fn(CAST_ASSETS_IMPORT_URL, {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({
      asset_ids: Array.isArray(assetIds) ? assetIds : [],
      timeline: timeline ?? {},
    }),
  });
  const {data, rawText} = await readJsonResponseSafe(response);
  if (!response.ok || data?.ok === false) {
    throw buildHttpError(response, {data, rawText, fallback: 'Could not import Cast assets from workspace library.'});
  }
  return data;
}
