// Shared helpers for normalizing and displaying H3 continuity weight manifest records from GET /h3c/loras.

export const VAE_CALIBRATOR_FILENAME = 'h3_vae_roundtrip_calibrator_v1.safetensors';
export const SEAM_LORA_FILENAME = 'h3_seam_continuity_lora_v1.safetensors';
export const SEAM_ADAPTER_FILENAME = 'h3_seam_transition_adapter_v1.safetensors';
export const ANTIBURN_LORA_FILENAME = 'h3_antiburn_universal_v1.safetensors';

const FRIENDLY_NAMES = Object.freeze({
  [VAE_CALIBRATOR_FILENAME]: 'VAE calibrator',
  [SEAM_LORA_FILENAME]: 'Seam LoRA',
  [SEAM_ADAPTER_FILENAME]: 'Seam adapter',
  [ANTIBURN_LORA_FILENAME]: 'Anti-burn LoRA',
});

const DEFAULT_RECIPES = Object.freeze({
  [VAE_CALIBRATOR_FILENAME]: 'configs/training/vae_roundtrip_calibrator.yaml',
  [SEAM_LORA_FILENAME]: 'configs/training/seam_continuity_lora.yaml',
  [SEAM_ADAPTER_FILENAME]: 'configs/training/seam_transition_adapter.yaml',
  [ANTIBURN_LORA_FILENAME]: 'configs/training/antiburn_universal_lora.yaml',
});

export function normalizeWeightName(name) {
  return String(name ?? '').replaceAll('\\', '/').trim();
}

export function basenameOf(name) {
  const normalized = normalizeWeightName(name);
  const idx = normalized.lastIndexOf('/');
  return idx >= 0 ? normalized.slice(idx + 1) : normalized;
}

export function formatWeightBytes(bytes) {
  if (typeof bytes !== 'number' || !Number.isFinite(bytes) || bytes < 0) return '';
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${Math.round(bytes)} B`;
}

export function freezeContinuityWeights(raw) {
  if (!Array.isArray(raw)) return null;
  const items = raw
    .filter((item) => item && typeof item === 'object' && typeof item.filename === 'string' && item.filename.trim())
    .map((item) => Object.freeze({
      ...item,
      compatible_nodes: Array.isArray(item.compatible_nodes)
        ? Object.freeze(item.compatible_nodes.filter((n) => typeof n === 'string' && n))
        : Object.freeze([]),
    }));
  return Object.freeze(items);
}

export function findContinuityWeight(weights, filename, { kind } = {}) {
  if (!Array.isArray(weights) || !filename) return null;
  const target = normalizeWeightName(filename);
  const targetBase = basenameOf(target);
  if (!targetBase) return null;
  return weights.find((item) => {
    if (kind && item?.kind !== kind) return false;
    const candidate = normalizeWeightName(item?.filename);
    return candidate === target || basenameOf(candidate) === targetBase;
  }) ?? null;
}

export function isRouterCompatible(weight) {
  return Array.isArray(weight?.compatible_nodes) && weight.compatible_nodes.includes('H3C_ClipLoraRouter');
}

export function describeVaeCalibratorStatus(weights) {
  if (!Array.isArray(weights)) return null;
  const entry = findContinuityWeight(weights, VAE_CALIBRATOR_FILENAME, { kind: 'vae_calibrator' })
    ?? weights.find((item) => item?.kind === 'vae_calibrator' && item?.storage === 'bundled')
    ?? weights.find((item) => item?.kind === 'vae_calibrator')
    ?? null;
  const filename = entry?.filename || VAE_CALIBRATOR_FILENAME;
  const size = formatWeightBytes(entry?.size_bytes);
  const sizeSuffix = size ? ` (${size})` : '';
  if (entry?.available && entry?.sha256_verified) {
    return {
      tone: 'verified',
      label: 'Verified',
      title: `${filename}${sizeSuffix} is installed and SHA-256 verified.`,
    };
  }
  if (entry?.available) {
    return {
      tone: 'warn',
      label: 'Unverified',
      title: `${filename}${sizeSuffix} is present on disk, but SHA-256 verification did not match manifest.json.`,
    };
  }
  return {
    tone: 'missing',
    label: 'Missing',
    title: `Bundled ${filename} is missing from h3_continuity/weights/.`,
  };
}

export function describeContinuityLoraBadge(weight, { isMissingFromLoras = false } = {}) {
  if (!weight || typeof weight !== 'object') return null;
  const filename = String(weight.filename ?? '');
  const routerOk = isRouterCompatible(weight);
  const nodes = Array.isArray(weight.compatible_nodes) && weight.compatible_nodes.length
    ? weight.compatible_nodes.join(', ')
    : 'none listed';
  const size = formatWeightBytes(weight.size_bytes);
  const sizePart = size ? `, ${size}` : '';
  const shaPrefix = typeof weight.local_sha256 === 'string' && weight.local_sha256
    ? `, local SHA-256 ${weight.local_sha256.slice(0, 12)}…`
    : (typeof weight.sha256 === 'string' && weight.sha256
      ? `, SHA-256 ${weight.sha256.slice(0, 12)}…`
      : '');
  const compatSuffix = routerOk ? 'Router' : 'Continuation only';

  const storage = weight.storage || 'bundled';
  const isBundledDitLora = storage === 'bundled' && weight.kind === 'dit_lora';
  const missingFromLoras = Boolean(isMissingFromLoras || (isBundledDitLora && weight.installed_in_loras === false));

  if (missingFromLoras && weight.available) {
    if (storage === 'bundled') {
      return {
        tone: 'warn',
        label: 'Bundled · Not in models/loras',
        title: `${filename}: bundled weight is available in h3_continuity/weights/${sizePart}${shaPrefix}, but is not installed in models/loras/ for per-clip lora_overrides. Bundled Seam LoRA is driven by seam_lora_strength unless copied to models/loras/. Compatible nodes: ${nodes}.`,
        routerCompatible: routerOk,
      };
    }
    return {
      tone: 'warn',
      label: 'Not in models/loras',
      title: `${filename}: not found in models/loras/ for per-clip lora_overrides${sizePart}${shaPrefix}. Compatible nodes: ${nodes}.`,
      routerCompatible: routerOk,
    };
  }

  const hasInstalledVerification = typeof weight.installed_sha256_verified === 'boolean';
  const effectiveSha256Verified = isBundledDitLora && hasInstalledVerification
    ? Boolean(weight.sha256_verified && weight.installed_sha256_verified)
    : Boolean(weight.sha256_verified);

  if (weight.available && effectiveSha256Verified) {
    return {
      tone: routerOk ? 'verified' : 'warn',
      label: `Verified · ${compatSuffix}`,
      title: `${filename}: installed and SHA-256 verified${sizePart}${shaPrefix}. Compatible nodes: ${nodes}.`,
      routerCompatible: routerOk,
    };
  }
  if (weight.available && weight.external_status === 'local_installed') {
    return {
      tone: routerOk ? 'local' : 'warn',
      label: `Local · ${compatSuffix}`,
      title: `${filename}: locally installed external weight${sizePart}${shaPrefix}. Compatible nodes: ${nodes}.`,
      routerCompatible: routerOk,
    };
  }
  if (weight.available) {
    if (isBundledDitLora && weight.sha256_verified && weight.installed_sha256_verified === false) {
      return {
        tone: 'warn',
        label: `Unverified · ${compatSuffix}`,
        title: `${filename}: copy in models/loras/ failed SHA-256 verification and must be re-copied from h3_continuity/weights/${sizePart}. Compatible nodes: ${nodes}.`,
        routerCompatible: routerOk,
      };
    }
    return {
      tone: 'warn',
      label: `Unverified · ${compatSuffix}`,
      title: `${filename}: installed on disk but not SHA-256 verified${sizePart}. Compatible nodes: ${nodes}.`,
      routerCompatible: routerOk,
    };
  }
  if (weight.storage === 'external') {
    const recipe = typeof weight.recipe === 'string' && weight.recipe.trim()
      ? weight.recipe.trim()
      : (basenameOf(filename) === ANTIBURN_LORA_FILENAME ? 'configs/training/antiburn_universal_lora.yaml' : '');
    const installHint = recipe
      ? `Train locally with ${recipe} or install into models/loras/.`
      : 'Install into models/loras/.';
    return {
      tone: 'warn',
      label: `External · Not installed`,
      title: `${filename}: external weight (${weight.external_status || 'unpublished'}) not installed in models/loras. ${installHint} Compatible nodes: ${nodes}.`,
      routerCompatible: routerOk,
    };
  }
  return {
    tone: 'missing',
    label: 'Missing',
    title: `${filename}: bundled weight is missing from h3_continuity/weights/. Compatible nodes: ${nodes}.`,
    routerCompatible: routerOk,
  };
}

export function describeSeamAdapterBadge(weight) {
  if (!weight || typeof weight !== 'object') return null;
  const filename = String(weight.filename ?? SEAM_ADAPTER_FILENAME);
  const nodes = Array.isArray(weight.compatible_nodes) && weight.compatible_nodes.length
    ? weight.compatible_nodes.join(', ')
    : 'none listed';
  const size = formatWeightBytes(weight.size_bytes);
  const sizePart = size ? `, ${size}` : '';
  const shaPrefix = typeof weight.local_sha256 === 'string' && weight.local_sha256
    ? `, local SHA-256 ${weight.local_sha256.slice(0, 12)}…`
    : (typeof weight.sha256 === 'string' && weight.sha256
      ? `, SHA-256 ${weight.sha256.slice(0, 12)}…`
      : '');
  if (weight.available && weight.sha256_verified) {
    return {
      tone: 'verified',
      label: 'Verified',
      title: `${filename}: bundled seam transition adapter is installed and SHA-256 verified${sizePart}${shaPrefix}. Compatible nodes: ${nodes}.`,
      routerCompatible: false,
    };
  }
  if (weight.available) {
    return {
      tone: 'warn',
      label: 'Unverified',
      title: `${filename}: seam transition adapter is present on disk, but SHA-256 verification did not match manifest.json${sizePart}. Compatible nodes: ${nodes}.`,
      routerCompatible: false,
    };
  }
  return {
    tone: 'missing',
    label: 'Missing',
    title: `${filename}: bundled seam transition adapter is missing from h3_continuity/weights/. Compatible nodes: ${nodes}.`,
    routerCompatible: false,
  };
}

function findInstalledLoraName(installedLoras, filename) {
  if (!installedLoras || !filename) return null;
  const target = normalizeWeightName(filename);
  const targetBase = basenameOf(target);
  if (!targetBase) return null;
  const items = installedLoras instanceof Set
    ? installedLoras
    : (Array.isArray(installedLoras) ? installedLoras : null);
  if (!items) return null;
  for (const candidate of items) {
    const normalized = normalizeWeightName(candidate);
    if (!normalized) continue;
    if (normalized === target || basenameOf(normalized) === targetBase) {
      return String(candidate);
    }
  }
  return null;
}

function normalizeOptionalText(raw) {
  return typeof raw === 'string' ? raw.trim() : '';
}

function normalizeHttpUrl(raw) {
  const trimmed = normalizeOptionalText(raw);
  if (!trimmed) return '';
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return '';
    return trimmed;
  } catch {
    return '';
  }
}

function resolveWeightRecipe(weight) {
  if (typeof weight?.recipe === 'string' && weight.recipe.trim()) {
    return weight.recipe.trim();
  }
  const base = basenameOf(weight?.filename);
  return DEFAULT_RECIPES[base] ?? '';
}

function describeSetupNotice(item, {
  isMissingFromLoras = false,
  recipe = '',
  downloadUrl = '',
  storageNote = '',
} = {}) {
  const storage = item?.storage || 'bundled';
  if (item?.kind === 'seam_adapter') {
    if (item.available && item.sha256_verified) {
      return 'Bundled in h3_continuity/weights/ and SHA-256 verified. Loaded automatically by compatible seam nodes (not a per-clip LoRA).';
    }
    if (item.available) {
      return 'Present in h3_continuity/weights/, but SHA-256 verification did not match manifest.json.';
    }
    return 'Bundled seam transition adapter is missing from h3_continuity/weights/.';
  }
  const isBundledDitLora = storage === 'bundled' && item?.kind === 'dit_lora';
  const missingFromLoras = Boolean(isMissingFromLoras || (isBundledDitLora && item?.installed_in_loras === false));
  if (missingFromLoras && item?.available) {
    if (storage === 'bundled') {
      return 'Bundled in h3_continuity/weights/ but not in models/loras/. Copy to models/loras/ to use as a per-clip override.';
    }
    return 'Weight is available on disk but not found in models/loras/ for per-clip overrides.';
  }
  const hasInstalledVerification = typeof item?.installed_sha256_verified === 'boolean';
  const effectiveSha256Verified = isBundledDitLora && hasInstalledVerification
    ? Boolean(item?.sha256_verified && item?.installed_sha256_verified)
    : Boolean(item?.sha256_verified);
  if (item?.available && effectiveSha256Verified) {
    return 'Installed in models/loras/ and SHA-256 verified. Ready to attach as a per-clip LoRA override.';
  }
  if (item?.available && item?.external_status === 'local_installed') {
    return 'Locally installed in models/loras/. Ready to attach as a per-clip LoRA override.';
  }
  if (item?.available) {
    if (isBundledDitLora && item?.sha256_verified && item?.installed_sha256_verified === false) {
      return 'Copy in models/loras/ failed SHA-256 verification against manifest.json and must be re-copied from h3_continuity/weights/.';
    }
    return 'Installed in models/loras/ but not SHA-256 verified against manifest.json.';
  }
  if (storage === 'external') {
    const status = item.external_status || 'unpublished';
    let base;
    if (downloadUrl && recipe) {
      base = `External weight (${status}) not installed in models/loras/. Download from ${downloadUrl}, train locally with ${recipe}, or copy into models/loras/.`;
    } else if (downloadUrl) {
      base = `External weight (${status}) not installed in models/loras/. Download from ${downloadUrl} or copy into models/loras/.`;
    } else if (recipe) {
      base = `External weight (${status}) not installed in models/loras/. Train locally with ${recipe} or copy into models/loras/.`;
    } else {
      base = `External weight (${status}) not installed in models/loras/. Copy into models/loras/ to use as a per-clip override.`;
    }
    return storageNote ? `${base} ${storageNote}` : base;
  }
  return 'Bundled weight is missing from h3_continuity/weights/.';
}

export function listContinuityLoraSummaries(weights, {
  installedLoras = null,
  choicesLoaded = false,
} = {}) {
  if (!Array.isArray(weights)) return [];
  const ditLoras = weights.filter((item) => item?.kind === 'dit_lora');
  const seamAdapters = weights.filter((item) => item?.kind === 'seam_adapter');
  const ordered = [...ditLoras, ...seamAdapters];

  return ordered.map((item) => {
    const isAdapter = item.kind === 'seam_adapter';
    const storage = item.storage || 'bundled';
    const isBundledDitLora = storage === 'bundled' && item.kind === 'dit_lora';
    const installedName = !isAdapter ? findInstalledLoraName(installedLoras, item.filename) : null;
    const inModelsLoras = Boolean(installedName);
    const isMissingFromLoras = Boolean(
      !isAdapter && ((choicesLoaded && !inModelsLoras) || (isBundledDitLora && item.installed_in_loras === false)),
    );
    const badge = isAdapter
      ? describeSeamAdapterBadge(item)
      : describeContinuityLoraBadge(item, { isMissingFromLoras });
    const shortName = FRIENDLY_NAMES[item.filename] ?? FRIENDLY_NAMES[basenameOf(item.filename)] ?? item.filename;
    const recipe = resolveWeightRecipe(item);
    const recipeCommand = recipe ? `python -m tools.training train --config ${recipe}` : '';
    const downloadUrl = normalizeHttpUrl(item.download_url);
    const storageNote = normalizeOptionalText(item.storage_note);
    const sourcePath = storage === 'bundled'
      ? `h3_continuity/weights/${item.filename}`
      : `models/loras/${installedName || item.filename}`;
    const shaSource = typeof item.local_sha256 === 'string' && item.local_sha256
      ? item.local_sha256
      : (typeof item.sha256 === 'string' && item.sha256 ? item.sha256 : '');
    const shaPrefix = shaSource ? shaSource.slice(0, 12) : '';
    const compatibleNodes = Array.isArray(item.compatible_nodes) ? [...item.compatible_nodes] : [];
    const statusLabel = badge?.label ?? 'Unknown';

    return {
      filename: item.filename,
      kind: item.kind,
      shortName,
      available: Boolean(item.available),
      storage,
      externalStatus: item.external_status ?? null,
      routerCompatible: badge?.routerCompatible ?? false,
      inModelsLoras,
      installedName,
      isMissingFromLoras,
      sizeBytes: item.size_bytes ?? null,
      sizeLabel: formatWeightBytes(item.size_bytes),
      sha256: item.sha256 ?? null,
      localSha256: item.local_sha256 ?? null,
      sha256Verified: Boolean(item.sha256_verified),
      installedInLoras: typeof item.installed_in_loras === 'boolean' ? item.installed_in_loras : null,
      installedSha256Verified: typeof item.installed_sha256_verified === 'boolean' ? item.installed_sha256_verified : null,
      shaPrefix,
      compatibleNodes,
      recipe,
      recipeCommand,
      downloadUrl,
      storageNote,
      sourcePath,
      setupNotice: describeSetupNotice(item, { isMissingFromLoras, recipe, downloadUrl, storageNote }),
      canQuickAdd: Boolean(!isAdapter && inModelsLoras),
      tone: badge?.tone ?? 'warn',
      statusLabel,
      label: `${shortName}: ${statusLabel}`,
      title: badge?.title ?? item.filename,
    };
  });
}
