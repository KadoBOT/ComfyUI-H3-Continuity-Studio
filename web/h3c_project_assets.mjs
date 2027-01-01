// Indexed binding reconciliation and bounded concurrent asset registration for managed project saves.
import {cloneJSON, stringifyJSON} from './h3c_project.mjs?v=e208a8947e2d';
import {referenceType as defaultReferenceType} from './h3c_timeline_model.mjs?v=09262289f44c';

export const DEFAULT_ASSET_UPLOAD_CONCURRENCY = 6;

export function projectFileKey(file) {
  return stringifyJSON([file?.type, file?.subfolder ?? '', file?.filename]);
}

export function projectBindingIdentity(binding) {
  return stringifyJSON([
    binding.kind,
    binding.slot,
    binding.id,
    binding.box,
    binding.kind === 'guide'
      ? binding.target ?? (binding.shot === 1 ? {kind: 'first'} : {kind: 'shot', shot: binding.shot})
      : null,
    binding.request_id,
    binding.prompt_id,
    binding.batch_index,
  ]);
}

export function collectProjectTargets(value = {}) {
  return [
    ...Object.entries(value.reference_replacements ?? {}).map(([slot, item]) => ({
      file: item.file,
      binding: {kind: 'reference_replacement', slot},
    })),
    ...(value.pictures ?? []).map(item => ({
      file: item.file,
      binding: {kind: 'picture', slot: item.slot, ...(item.title ? {title: item.title} : {})},
    })),
    ...(value.audio_clips ?? []).map(item => ({
      file: item.file,
      binding: {kind: 'audio_clip', slot: item.slot},
    })),
    ...(value.voice_clips ?? []).map(item => ({
      file: item.file,
      binding: {kind: 'voice_clip', slot: item.slot},
    })),
    ...(value.plates ?? []).map(item => ({
      file: item.image,
      binding: {kind: 'plate', id: item.id},
    })),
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
      binding: {
        kind: 'candidate',
        request_id: image.request_id,
        prompt_id: image.prompt_id,
        batch_index: image.batch_index,
      },
    })),
  ].filter(item => item.file);
}

function assetRoleForBinding(binding, referenceType) {
  if (binding.kind === 'reference_replacement') {
    return {image: 'picture', video: 'video', audio: 'audio', video_audio: 'audio'}[referenceType(binding.slot)];
  }
  if (binding.kind === 'audio_clip' || binding.kind === 'voice_clip') return 'audio';
  if (binding.kind === 'plate' || binding.kind === 'guide' || binding.kind === 'candidate') return 'guide';
  return 'picture';
}

export async function registerProjectAssets(body, {
  bindings: initialBindings,
  priorTimeline = {},
  uploadedAssets = [],
  fetchFile,
  uploadAsset,
  concurrency = DEFAULT_ASSET_UPLOAD_CONCURRENCY,
  referenceType = defaultReferenceType,
} = {}) {
  const line = body.timeline ?? {};

  // Phase 1: Precompute O(M) Map indexes for desired targets, authored groups, prior targets, and existing bindings.
  const desiredById = new Map();
  const authoredById = new Map();
  for (const item of collectProjectTargets(line)) {
    const id = projectBindingIdentity(item.binding);
    desiredById.set(id, item);
    let group = authoredById.get(id);
    if (!group) {
      group = [];
      authoredById.set(id, group);
    }
    group.push(item);
  }

  const priorById = new Map();
  for (const item of collectProjectTargets(priorTimeline)) {
    const id = projectBindingIdentity(item.binding);
    if (!priorById.has(id)) priorById.set(id, item);
  }

  const bindings = initialBindings ?? cloneJSON(body.assets ?? []);
  const existingById = new Map();
  const bindingIds = new WeakMap();
  for (const asset of bindings) {
    for (const binding of asset.bindings ?? []) {
      const id = projectBindingIdentity(binding);
      bindingIds.set(binding, id);
      let list = existingById.get(id);
      if (!list) {
        list = [];
        existingById.set(id, list);
      }
      list.push(binding);
    }
  }

  let uploadedByFileKey = null;
  const getUploadedByFileKey = () => {
    if (!uploadedByFileKey) {
      uploadedByFileKey = new Map();
      for (const item of uploadedAssets ?? []) {
        const key = projectFileKey(item.file);
        if (!uploadedByFileKey.has(key)) uploadedByFileKey.set(key, item);
      }
    }
    return uploadedByFileKey;
  };

  const titleSyncs = [];
  const pendingTargets = [];
  const uploadsToRun = new Map();

  for (const [id, target] of desiredById) {
    const existing = existingById.get(id);
    const was = priorById.get(id);
    const targetFileKey = projectFileKey(target.file);
    if (existing && was && projectFileKey(was.file) === targetFileKey) {
      if (target.binding.kind === 'picture') {
        titleSyncs.push({existing, title: target.binding.title});
      }
      continue;
    }
    pendingTargets.push({id, target, fileKey: targetFileKey});
    if (!getUploadedByFileKey().has(targetFileKey) && !uploadsToRun.has(targetFileKey)) {
      uploadsToRun.set(targetFileKey, {
        key: targetFileKey,
        file: target.file,
        role: assetRoleForBinding(target.binding, referenceType),
      });
    }
  }

  // Phase 2: Fetch and upload deduplicated unregistered assets through a bounded concurrency pool.
  const resolvedUploads = new Map();
  if (uploadsToRun.size > 0) {
    const jobs = [...uploadsToRun.values()];
    const workerCount = Math.min(Math.max(1, Math.floor(concurrency) || 1), jobs.length);
    let nextIndex = 0;
    let firstError = null;

    const worker = async () => {
      while (!firstError) {
        const index = nextIndex++;
        if (index >= jobs.length) return;
        const job = jobs[index];
        try {
          const response = await fetchFile(job.file);
          if (!response.ok) throw new Error('Could not read the selected source for this project.');
          const source = await response.blob();
          const uploaded = await uploadAsset(new File([source], job.file.filename), job.role);
          resolvedUploads.set(job.key, {asset_id: uploaded.asset_id, file: uploaded.file});
        } catch (error) {
          if (!firstError) firstError = error;
          return;
        }
      }
    };

    await Promise.all(Array.from({length: workerCount}, worker));
    if (firstError) throw firstError;
  }

  // Phase 3: Apply title syncs, binding updates, authored.file mutations, and whisper preservation deterministically.
  for (const {existing, title} of titleSyncs) {
    for (const binding of existing) {
      if (title) binding.title = title;
      else delete binding.title;
    }
  }

  const replacedIds = new Set();
  const appendedBindings = [];
  for (const {id, target, fileKey: key} of pendingTargets) {
    const upload = uploadedByFileKey?.get(key) ?? resolvedUploads.get(key);
    replacedIds.add(id);
    appendedBindings.push({asset_id: upload.asset_id, bindings: [target.binding]});
    // Use the registered role file in the editable document after ingestion.
    for (const authored of authoredById.get(id) ?? []) {
      Object.assign(authored.file, upload.file);
    }
  }

  const textHash = line.timed_text?.source_sha256;
  let hasWhisper = false;
  const nextAssets = [];
  for (const asset of bindings) {
    const kept = [];
    for (const binding of asset.bindings ?? []) {
      const id = bindingIds.get(binding);
      if (replacedIds.has(id)) continue;
      if (binding.kind === 'whisper') {
        if (binding.source_sha256 === textHash) {
          hasWhisper = true;
          kept.push(binding);
        }
        continue;
      }
      if ((binding.kind === 'picture' && Number(binding.slot.slice(5)) <= 16) || desiredById.has(id)) {
        kept.push(binding);
      }
    }
    if (kept.length) nextAssets.push({...asset, bindings: kept});
  }

  for (const entry of appendedBindings) nextAssets.push(entry);
  if (textHash && !hasWhisper) {
    // Asset IDs identify original bytes; this also restores a prior source on Undo.
    nextAssets.push({asset_id: `asset_${textHash}`, bindings: [{kind: 'whisper', source_sha256: textHash}]});
  }

  body.assets = nextAssets;
}
