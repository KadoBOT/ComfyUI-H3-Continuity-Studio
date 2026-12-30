// Shared helpers for normalizing and displaying H3 continuity weight manifest records from GET /h3c/loras.

export const VAE_CALIBRATOR_FILENAME = 'h3_vae_roundtrip_calibrator_v1.safetensors';
export const SEAM_LORA_FILENAME = 'h3_seam_continuity_lora_v1.safetensors';
export const ANTIBURN_LORA_FILENAME = 'h3_antiburn_universal_v1.safetensors';

const FRIENDLY_NAMES = Object.freeze({
  [VAE_CALIBRATOR_FILENAME]: 'VAE calibrator',
  [SEAM_LORA_FILENAME]: 'Seam LoRA',
  [ANTIBURN_LORA_FILENAME]: 'Anti-burn LoRA',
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

  if (isMissingFromLoras && weight.available) {
    if (weight.storage === 'bundled') {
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

  if (weight.available && weight.sha256_verified) {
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

export function listContinuityLoraSummaries(weights) {
  if (!Array.isArray(weights)) return [];
  return weights
    .filter((item) => item?.kind === 'dit_lora')
    .map((item) => {
      const badge = describeContinuityLoraBadge(item);
      const shortName = FRIENDLY_NAMES[item.filename] ?? item.filename;
      return {
        filename: item.filename,
        shortName,
        available: Boolean(item.available),
        storage: item.storage,
        externalStatus: item.external_status ?? null,
        routerCompatible: badge?.routerCompatible ?? false,
        tone: badge?.tone ?? 'warn',
        label: `${shortName}: ${badge?.label ?? 'Unknown'}`,
        title: badge?.title ?? item.filename,
      };
    });
}
