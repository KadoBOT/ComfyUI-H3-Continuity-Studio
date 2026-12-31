// Pure pre-render model preflight helpers (no DOM dependencies so Node tests can import directly).

const KNOWN_LOADER_INPUTS = new Set([
  'unet_name',
  'clip_name',
  'clip_name1',
  'clip_name2',
  'clip_name3',
  'clip_name4',
  'vae_name',
  'ckpt_name',
  'lora_name',
  'control_net_name',
  'model_name',
  'tae_name',
  'tiny_vae',
  'style_model_name',
  'gligen_name',
  'hypernetwork_name',
  'diffusion_model',
  'gguf_name',
]);

const LOADER_CLASS_RE = /loader|checkpoint|unet|vae|clip|lora|gguf|tae|controlnet|upscale|modelpreviewoverride/i;
const MODEL_FILE_EXT_RE = /\.(safetensors|ckpt|pt|pth|bin|gguf|onnx|sft)$/i;

const FALLBACK_OUTPUT_NODE_TYPES = new Set([
  'H3C_SaveSegment',
  'H3LabSaveSegment',
  'VHS_VideoCombine',
  'SaveVideo',
  'PreviewVideo',
  'SaveWEBM',
  'SaveAnimatedWEBP',
  'SaveImage',
  'PreviewImage',
]);

function extractComboOptions(spec) {
  if (!Array.isArray(spec) || spec.length === 0) return null;
  if (Array.isArray(spec[0])) {
    return spec[0].filter((item) => typeof item === 'string');
  }
  if (spec[0] === 'COMBO' && spec[1] && typeof spec[1] === 'object' && Array.isArray(spec[1].options)) {
    return spec[1].options.filter((item) => typeof item === 'string');
  }
  return null;
}

function isModelLoaderInput(classType, inputName, options) {
  if (KNOWN_LOADER_INPUTS.has(inputName)) return true;
  if (!LOADER_CLASS_RE.test(String(classType || ''))) return false;
  if (!Array.isArray(options) || options.length === 0) return false;
  return options.some((item) => MODEL_FILE_EXT_RE.test(item));
}

export function extractObjectInfoMetadata(rawObjectInfo) {
  const outputNodes = {};
  const loaderInputs = {};
  if (!rawObjectInfo || typeof rawObjectInfo !== 'object' || Array.isArray(rawObjectInfo)) {
    return { outputNodes, loaderInputs };
  }
  for (const [classType, def] of Object.entries(rawObjectInfo)) {
    if (!def || typeof def !== 'object') continue;
    if (def.output_node) outputNodes[classType] = { output_node: true };
    const inputGroups = [def.input?.required, def.input?.optional];
    let inputsForClass = null;
    for (const group of inputGroups) {
      if (!group || typeof group !== 'object') continue;
      for (const [inputName, spec] of Object.entries(group)) {
        const options = extractComboOptions(spec);
        if (!options) continue;
        if (!isModelLoaderInput(classType, inputName, options)) continue;
        if (!inputsForClass) inputsForClass = {};
        inputsForClass[inputName] = options;
      }
    }
    if (inputsForClass) loaderInputs[classType] = inputsForClass;
  }
  return { outputNodes, loaderInputs };
}

export function fallbackOutputNodeDefinitions(snapshot) {
  const defs = {};
  const graph = snapshot?.output;
  if (!graph || typeof graph !== 'object') return defs;
  for (const node of Object.values(graph)) {
    const classType = node?.class_type;
    if (typeof classType === 'string' && FALLBACK_OUTPUT_NODE_TYPES.has(classType)) {
      defs[classType] = { output_node: true };
    }
  }
  return defs;
}

function normalizeModelPath(name) {
  return String(name ?? '').replace(/\\/g, '/').trim().toLowerCase();
}

function basenameOf(name) {
  const norm = normalizeModelPath(name);
  const idx = norm.lastIndexOf('/');
  return idx >= 0 ? norm.slice(idx + 1) : norm;
}

function tokenizeModelName(name) {
  return normalizeModelPath(name)
    .replace(/\.[a-z0-9]+$/i, '')
    .split(/[^a-z0-9]+/)
    .filter((token) => token.length >= 2);
}

export function suggestInstalledModels(missingFilename, installedChoices, { maxSuggestions = 3, nodeTitle = '', inputName = '' } = {}) {
  const choices = Array.isArray(installedChoices)
    ? installedChoices.filter((item) => typeof item === 'string' && item.trim() !== '')
    : [];
  const totalInstalled = choices.length;
  if (!totalInstalled || maxSuggestions <= 0) {
    return { suggestions: [], totalInstalled };
  }
  const missingNorm = normalizeModelPath(missingFilename);
  const missingBase = basenameOf(missingFilename);
  const missingTokens = new Set(tokenizeModelName(missingFilename));
  const contextTokens = new Set(tokenizeModelName(`${nodeTitle} ${inputName}`));
  const missingHasAudio = missingTokens.has('audio') || (contextTokens.has('audio') && !missingTokens.has('video'));
  const missingHasVideo = missingTokens.has('video') || (contextTokens.has('video') && !missingTokens.has('audio'));

  const scored = choices.map((choice, index) => {
    const norm = normalizeModelPath(choice);
    const base = basenameOf(choice);
    let score = 0;
    if (norm === missingNorm) score += 1000;
    else if (base === missingBase) score += 500;
    const tokens = tokenizeModelName(choice);
    const isCrossDomainMismatch = (
      (missingHasAudio && tokens.includes('video') && !tokens.includes('audio'))
      || (missingHasVideo && tokens.includes('audio') && !tokens.includes('video'))
    );
    for (const token of tokens) {
      if (missingTokens.has(token)) score += 20;
      else if (contextTokens.has(token)) score += 8;
    }
    if (isCrossDomainMismatch) score -= 15;
    return { choice, score, index, isCrossDomainMismatch };
  });

  scored.sort((a, b) => (b.score - a.score) || (a.index - b.index));
  return {
    suggestions: scored
      .filter((entry) => entry.score > 0 && !entry.isCrossDomainMismatch)
      .slice(0, maxSuggestions)
      .map((entry) => entry.choice),
    totalInstalled,
  };
}

function resolveNodeTitle(nodeId, nodeDef, workflow, titleOf) {
  const fromHost = typeof titleOf === 'function' ? String(titleOf(nodeId) ?? '').trim() : '';
  if (fromHost) return fromHost;
  const metaTitle = String(nodeDef?._meta?.title ?? '').trim();
  if (metaTitle) return metaTitle;
  const workflowNodes = Array.isArray(workflow?.nodes) ? workflow.nodes : [];
  const rootId = String(nodeId).split(':')[0];
  const wfNode = workflowNodes.find((item) => String(item?.id) === String(nodeId) || String(item?.id) === rootId);
  const wfTitle = String(wfNode?.title ?? '').trim();
  if (wfTitle) return wfTitle;
  return String(nodeDef?.class_type ?? `Node ${nodeId}`);
}

export function runModelPreflight({
  promptOutput,
  workflow = null,
  objectInfoMeta = null,
  titleOf = null,
  maxSuggestions = 3,
} = {}) {
  const loaderInputs = objectInfoMeta?.loaderInputs;
  if (!promptOutput || typeof promptOutput !== 'object' || !loaderInputs || typeof loaderInputs !== 'object') {
    return { ok: true, unavailable: false, warning: '', missing: [], checkedCount: 0 };
  }

  const missing = [];
  let checkedCount = 0;

  for (const [nodeId, nodeDef] of Object.entries(promptOutput)) {
    if (!nodeDef || typeof nodeDef !== 'object') continue;
    const classType = nodeDef.class_type;
    const classLoaders = loaderInputs[classType];
    if (!classLoaders) continue;
    const inputs = nodeDef.inputs;
    if (!inputs || typeof inputs !== 'object') continue;

    for (const [inputName, installedChoices] of Object.entries(classLoaders)) {
      const value = inputs[inputName];
      // Skip linked inputs or unset optional inputs.
      if (Array.isArray(value) || value === undefined || value === null) continue;
      if (typeof value !== 'string') continue;
      checkedCount += 1;
      if (installedChoices.includes(value)) continue;
      const nodeTitle = resolveNodeTitle(nodeId, nodeDef, workflow, titleOf);
      const { suggestions, totalInstalled } = suggestInstalledModels(value, installedChoices, {
        maxSuggestions,
        nodeTitle,
        inputName,
      });
      const installedModels = [];
      const seenInstalled = new Set();
      for (const candidate of suggestions) {
        if (typeof candidate === 'string' && candidate.trim() !== '' && !seenInstalled.has(candidate)) {
          seenInstalled.add(candidate);
          installedModels.push(candidate);
        }
      }
      for (const candidate of installedChoices) {
        if (typeof candidate === 'string' && candidate.trim() !== '' && !seenInstalled.has(candidate)) {
          seenInstalled.add(candidate);
          installedModels.push(candidate);
        }
      }
      missing.push({
        nodeId: String(nodeId),
        classType: String(classType),
        nodeTitle,
        inputName,
        missingFile: value,
        suggestions,
        installedModels,
        totalInstalled,
      });
    }
  }

  return {
    ok: missing.length === 0,
    unavailable: false,
    warning: '',
    missing,
    checkedCount,
  };
}

export function createUnavailablePreflight(reason = '') {
  const detail = String(reason ?? '').trim();
  return {
    ok: false,
    unavailable: true,
    warning: detail
      ? `Model preflight could not check installed ComfyUI models (${detail}). You can re-check or proceed without validation.`
      : 'Model preflight could not check installed ComfyUI models. You can re-check or proceed without validation.',
    missing: [],
    checkedCount: 0,
  };
}

export function formatPreflightSummary(report) {
  if (!report || report.ok) return '';
  if (report.unavailable) return report.warning || 'Model preflight unavailable.';
  const count = report.missing?.length ?? 0;
  if (!count) return '';
  if (count === 1) {
    const item = report.missing[0];
    return `Render blocked: missing model "${item.missingFile}" in ${item.nodeTitle}.`;
  }
  return `Render blocked: ${count} missing model files in workflow loader nodes.`;
}
