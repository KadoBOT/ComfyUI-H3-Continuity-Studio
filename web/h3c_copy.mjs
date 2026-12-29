// Centralized user-facing copy, plain-language mode/option labels, and error formatting for H3 Continuity Studio.
// Pure zero-dependency browser ES module so Node unit tests can import it offline without ComfyUI.

export const H3_MODE_LABELS = Object.freeze({
  T2VA: 'Text to video',
  REF2VA: 'Reference-guided video',
  FLF2VA: 'First and last frame video',
  'FLF2VA + RefMods': 'First and last frame video with cached references',
});

export function describeH3Mode(modeToken) {
  const code = String(modeToken ?? '').trim();
  const label = H3_MODE_LABELS[code] ?? code;
  return { code, label };
}

export const BRIDGE_MODE_LABELS = Object.freeze({
  edit: 'In-Place Replace (0s)',
  flf2va: 'First-to-Last Insert',
  insert: 'Continuation Insert',
  replace: 'Legacy Replacement',
});

export function describeBridgeMode(mode) {
  const key = String(mode ?? '').trim();
  return BRIDGE_MODE_LABELS[key] ?? key;
}

export const PROMPT_MODE_LABELS = Object.freeze({
  structured: 'Structured Prompt',
  raw: 'Raw Text',
  convertToStructured: 'Convert to Structured Prompt',
  convertTooltip: 'Convert legacy raw text into a Structured Prompt',
  detachToRaw: 'Detach to raw text',
  detachTooltip: 'Unlock raw text editing and drop Structured Prompt fields',
  detachConfirm: 'Detach this clip from Structured Prompt and unlock raw text editing? You can convert back later.',
  cameraCombineHint: '2-axis combining is available after converting this clip to Structured Prompt.',
});

export const FLF_REFMODS_COPY = Object.freeze({
  label: 'First & Last Frame + Cached References',
  shortLabel: 'First & Last Frame',
  activeState: 'Active',
  stillReferenceGuidedState: 'Still Reference-guided',
  waitingForFirstState: 'Waiting for First frame',
  unavailableState: 'Unavailable',
  needsFirstState: 'Needs First frame',
  convertActionState: 'Switch to First & Last Frame',
  fieldTooltip:
    'Experimental. Fresh clips use native First/Last endpoints. Continuous clips keep the full carried video/audio overlap without creating a still. Additional image references use cached references, and audio references stay audio references. Requires First & Last Frame video model weights and compatible LoRAs. Stills also reuse compressed image references and accepted guides, with less reference detail. Raw video references stay Reference-guided.',
  hint:
    'First/Last become start and end frames; mentioned images become cached references; audio stays. Experimental — requires First & Last Frame weights and compatible LoRAs.',
  turnOffTooltip: 'Turn off First & Last Frame + Cached References.',
  turnOnFromRefTooltip:
    'Turn on First & Last Frame + Cached References: First/Last frames become start and end frames, mentioned images become cached references, and audio stays an audio reference. Requires First & Last Frame video model weights and compatible LoRAs.',
});

export const FLATTEN_MODE_LABELS = Object.freeze({
  instant: 'Instant flatten',
  gpu: 'Full GPU flatten',
});

export const FLATTEN_COPY = Object.freeze({
  selectClipFirst: 'Select a clip first.',
  legacyLayers: 'Clip has legacy video layers; requires a full GPU flatten.',
  freezeFrame: 'Freeze frame hold requires a full GPU flatten.',
  audioEnvelope: 'Active audio mute or ducking envelope requires a full GPU flatten.',
  offGridTrim: 'Off-grid trim boundaries require a full GPU flatten.',
  patchFade: 'Non-zero patch fade requires a full GPU flatten.',
  spatialMask: 'Active spatial mask requires a full GPU flatten.',
  fullClipInstant: 'Full-clip unfaded AI edits are eligible for instant flatten.',
  allOnGridInstant: 'All active edits align to the 17-frame grid and are unfaded; eligible for instant flatten.',
  unrenderedPatches(count) {
    return count === 1
      ? 'An active patch is unrendered or missing its take; render, bypass, or delete it before flattening.'
      : `${count} active patches are unrendered or missing takes; render, bypass, or delete them before flattening.`;
  },
  offGridPatch(patchNumber) {
    return `Patch ${patchNumber} is off the 17-frame grid; requires a full GPU flatten.`;
  },
  queuedGpuFlatten(clipNumber) {
    return `Queued full GPU flatten for Clip ${clipNumber} (re-renders edited clip).`;
  },
});

export const DATASET_EXPORT_COPY = Object.freeze({
  buttonTooltip: 'Export rated takes and training clips as a dataset bundle',
  outputDirLabel: 'Dataset folder name (optional)',
  outputDirPlaceholderProject: 'Optional folder name (auto-named if blank)',
  outputDirPlaceholderCorpus: 'Optional folder name (auto-named if blank)',
  fileLinkModeLabel: 'File transfer mode',
  linkFastOption: 'Link files (fast, copies if needed)',
  copyOption: 'Copy files',
  activeOnlyLabel: 'Active timeline clips only (skip archived takes)',
  continuationOnlyLabel: 'Continuation clips only (includes parent clips for seam pairs)',
  includeVideoLabel: 'Include played MP4 video clips',
  includeOverlapLabel: 'Include seam overlap clips',
  overwriteLabel: 'Overwrite existing non-empty export folder',
  defaultError: 'Could not export the dataset. Check the folder settings and try again.',
});

export const CONTINUOUS_EXPORT_COPY = Object.freeze({
  buttonTooltip: 'Join all rendered clips into a single seamless MP4 master',
  openTitle: 'Open seamless MP4 master in a new tab',
  downloadTitle: 'Download seamless MP4 master',
  warningLead: 'Continuous Export decodes directly from saved clips and will skip the following edits:',
  warningHint: 'Flatten clips first or use Export master to include those edits. Continue with Continuous Export anyway?',
  warningConfirm(skipped) {
    return `Continuous Export decodes directly from saved clips and will skip: ${skipped}.\n\n`
      + 'Flatten clips first or use Export master to include those edits.\n\n'
      + 'Continue with Continuous Export anyway?';
  },
  queuedNotice: 'Queued Continuous Export…',
  exportingNotice: 'Exporting seamless MP4 master…',
  defaultError: 'Continuous Export failed. Try again or check the ComfyUI console for details.',
});

export const OPTIONAL_SOCKET_COPY = Object.freeze({
  showSocketsLabel: 'Show sockets',
  hideSocketsLabel: 'Hide sockets',
  showSocketsTooltip: 'Show unconnected optional sockets on this H3C_Timeline node',
  hideSocketsTooltip: 'Hide unconnected optional sockets on this H3C_Timeline node',
  showAllOptionalLabel: 'Show all optional sockets',
  still_image: Object.freeze({
    socket: 'still_image',
    revealLabel: 'Reveal still_image on node',
    revealTooltip: 'Close Studio, expose the hidden still_image socket on H3C_Timeline, and center the canvas on it',
    default:
      'still_image is hidden by default on the Timeline node. Reveal the socket and connect an image workflow.',
    referenceGeneration:
      'still_image is hidden by default on the Timeline node. Reveal the socket and connect an image workflow before generating references.',
    stillGeneratorSettings:
      'still_image is hidden by default on the Timeline node. Reveal the socket and connect an image workflow first.',
    stillBatch:
      'still_image is hidden by default on the Timeline node. Reveal the socket and connect an image workflow before generating stills.',
    stillPreparation:
      'still_image is hidden by default on the Timeline node. Reveal the socket and connect an image workflow to prepare stills.',
    fixWithAi:
      'still_image is hidden by default on the Timeline node. Reveal the socket and connect an image workflow to use Fix with AI.',
    fixWithAiPixelRequired:
      'Fix with AI requires a pixel image generator (such as MiniMax H3 Image Still or a connected still_image workflow). Reveal still_image on the Timeline node to connect one.',
    referencesBanner:
      'still_image is hidden by default on the Timeline node. Reveal the socket and connect an image workflow to generate stills or references, or upload images manually.',
  }),
  text_generator: Object.freeze({
    socket: 'text_generator',
    revealLabel: 'Reveal text_generator on node',
    revealTooltip: 'Close Studio, expose the hidden text_generator socket on H3C_Timeline, and center the canvas on it',
    default:
      'text_generator is hidden by default on the Timeline node. Reveal the socket and wire a ComfyUI Generate Text node.',
    projectGraphSettings:
      'AI Story settings live in Studio (Story → Brief). To wire a local ComfyUI Generate Text node, reveal the hidden text_generator socket on H3C_Timeline.',
    storyBackendFallback:
      'Configure an API URL & model, or reveal the hidden text_generator socket on H3C_Timeline to wire a ComfyUI Generate Text node.',
    storyBanner:
      'text_generator is hidden by default on the Timeline node. Configure an External AI service in AI Provider & Settings or reveal text_generator on the node to wire a local ComfyUI Generate Text node.',
  }),
});

export function formatUnwiredSocketGuidance(socketName, context = 'default') {
  const key = String(socketName ?? '').trim();
  const entry = OPTIONAL_SOCKET_COPY[key];
  if (!entry || typeof entry !== 'object') {
    const safeName = key || 'optional';
    return `${safeName} is hidden by default on the Timeline node. Click "Show sockets" on H3C_Timeline to reveal it.`;
  }
  const msg = entry[context] ?? entry.default;
  return typeof msg === 'string' ? msg : entry.default;
}

export function unwiredSocketError(socketName, context = 'default') {
  const err = new Error(formatUnwiredSocketGuidance(socketName, context));
  err.h3cMissingSocket = String(socketName ?? '').trim();
  return err;
}

export function missingSocketFromError(error) {
  if (!error) return null;
  if (typeof error === 'object' && typeof error.h3cMissingSocket === 'string' && error.h3cMissingSocket) {
    return error.h3cMissingSocket;
  }
  const text = typeof error === 'string' ? error : String(error.message ?? error.error ?? '');
  if (!text) return null;
  if (/\bstill_image\b/.test(text)) return 'still_image';
  if (/\btext_generator\b/.test(text)) return 'text_generator';
  return null;
}

export const CAMERA_BADGE_LABELS = Object.freeze({
  EWS: 'Extreme Wide Shot',
  WS: 'Wide Shot',
  FS: 'Full Shot',
  MWS: 'Medium Wide Shot',
  MS: 'Medium Shot',
  MCU: 'Medium Close-Up',
  CU: 'Close-Up',
  ECU: 'Extreme Close-Up',
  EYES: 'Eyes Close-Up',
  INS: 'Insert',
  FOOT: 'Foot / Detail Insert',
  ENV: 'Establishing / Environment',
  EYE: 'Eye Level',
  BIRD: "Bird's-Eye View",
  WORM: "Worm's-Eye View",
  UP90: 'Straight Up (90°)',
  PROF: 'Profile',
  '3/4': 'Three-Quarter View',
  BACK: 'From Behind',
  DTCH: 'Dutch Angle',
  'DTCH-H': 'Heavy Dutch Angle',
  INV: 'Inverted',
  HIGH: 'High Angle',
  LOW: 'Low Angle',
  OVHD: 'Overhead',
  OTS: 'Over the Shoulder',
  POV: 'Point of View',
  SYM: 'Symmetrical',
});

export function formatCameraBadge(shortCode, label = '') {
  const code = String(shortCode ?? '').trim();
  const explicit = String(label ?? '').trim();
  const fullName = explicit || CAMERA_BADGE_LABELS[code] || code;
  const alreadyIncludesCode = Boolean(
    code && fullName && (
      code.toLowerCase() === fullName.toLowerCase()
      || fullName.toLowerCase().includes(`(${code.toLowerCase()})`)
    )
  );
  const title = code && fullName && !alreadyIncludesCode
    ? `${fullName} (${code})`
    : (fullName || code);
  return {
    code,
    fullName,
    title,
    ariaLabel: title,
  };
}

const HTTP_STATUS_MESSAGES = Object.freeze({
  400: 'The request was rejected because some settings are invalid. Check your inputs and try again.',
  401: 'Authentication is required to complete this action.',
  403: 'Permission was denied for this action.',
  404: 'The requested item could not be found on the ComfyUI server.',
  409: 'This action conflicts with an active render or another change. Wait a moment and try again.',
  413: 'The uploaded file or request is too large for the server.',
  422: 'The server could not process the request with the current settings.',
  429: 'Too many requests were sent at once. Wait a moment and try again.',
  500: 'The ComfyUI server encountered an internal error. Try again or check the ComfyUI console.',
  502: 'The ComfyUI server returned an invalid response. Check that ComfyUI is running and try again.',
  503: 'The ComfyUI server is temporarily unavailable or busy. Wait a moment and try again.',
  504: 'The ComfyUI server timed out while handling this request. Try again.',
});

export function sanitizeUserCopy(text) {
  let out = String(text ?? '').replace(/\s+/g, ' ').trim();
  if (!out) return '';
  // Replace leaked backend "Box"/"box"/"Boxes"/"boxes" terminology with "Clip"/"clip"/"Clips"/"clips",
  // avoiding snake_case identifiers like box_windows or box_id.
  out = out.replace(/(?<![a-zA-Z0-9_])Boxes(?![a-zA-Z0-9_])/g, 'Clips');
  out = out.replace(/(?<![a-zA-Z0-9_])boxes(?![a-zA-Z0-9_])/g, 'clips');
  out = out.replace(/(?<![a-zA-Z0-9_])Box(?![a-zA-Z0-9_])/g, 'Clip');
  out = out.replace(/(?<![a-zA-Z0-9_])box(?![a-zA-Z0-9_])/g, 'clip');
  // Replace leaked transport/backend jargon with plain creator language.
  out = out.replace(/\brequires a live Studio backend\b/gi, 'requires a running ComfyUI server');
  out = out.replace(/\blive Studio backend\b/gi, 'running ComfyUI server');
  out = out.replace(/\bendpoint is unavailable\b/gi, 'is unavailable right now');
  return out;
}

const RAW_HTTP_REASON_PHRASES = '(?:Bad Request|Unauthorized|Payment Required|Forbidden|Not Found|Method Not Allowed|Not Acceptable|Proxy Authentication Required|Request Timeout|Conflict|Gone|Length Required|Precondition Failed|Payload Too Large|Request Entity Too Large|Content Too Large|URI Too Long|Unsupported Media Type|Range Not Satisfiable|Expectation Failed|Unprocessable (?:Entity|Content)|Locked|Failed Dependency|Too Early|Upgrade Required|Precondition Required|Too Many Requests|Request Header Fields Too Large|Unavailable For Legal Reasons|Internal Server Error|Server Error|Not Implemented|Bad Gateway|Service Unavailable|Gateway Timeout|HTTP Version Not Supported|Insufficient Storage|Loop Detected|Not Extended|Network Authentication Required|Unknown Error|Error)';
const RAW_HTTP_STATUS_LINE_RE = new RegExp(`^(?:HTTP\\s*)?[45]\\d{2}(?:\\s*[:\\-–—]?\\s*${RAW_HTTP_REASON_PHRASES})?\\.?$`, 'i');
const RAW_HTTP_REASON_ONLY_RE = new RegExp(`^${RAW_HTTP_REASON_PHRASES}\\.?$`, 'i');

function extractStatusCode(error, rawMessage) {
  if (error && typeof error === 'object') {
    const status = Number(error.status ?? error.statusCode);
    if (Number.isInteger(status) && status >= 400 && status <= 599) return status;
  }
  const text = String(rawMessage ?? '');
  const explicit = text.match(/\b(?:HTTP|Server\s+error)\s+(\d{3})\b/i);
  if (explicit) {
    const parsed = Number(explicit[1]);
    if (Number.isInteger(parsed) && parsed >= 400 && parsed <= 599) return parsed;
    return null;
  }
  const bare = text.match(/\b([45]\d{2})\b/);
  if (bare) {
    const parsed = Number(bare[1]);
    if (Number.isInteger(parsed)) return parsed;
  }
  return null;
}

function isRawHttpOrTransportMessage(text) {
  if (!text) return true;
  if (/^<!doctype\b|^<html\b/i.test(text)) return true;
  if (RAW_HTTP_STATUS_LINE_RE.test(text)) return true;
  if (/^Server\s+error\s+[45]\d{2}\.?$/i.test(text)) return true;
  if (/^(?:Queue|History)\s+lookup\s+HTTP\s+(?:[45]\d{2}|error)\.?$/i.test(text)) return true;
  if (/\b(?:non-JSON\s+data|invalid\s+JSON)\s*\(\s*HTTP\s+(?:\d{3}|error)\s*\)/i.test(text)) return true;
  if (RAW_HTTP_REASON_ONLY_RE.test(text)) return true;
  if (/^(?:(?:continuous\s+export\s+)?(?:preflight(?:\s+request)?|request|upload|download|(?:queue\s+|history\s+)?lookup))\s+failed\s*\(\s*HTTP\s+(?:[45]\d{2}|error)\s*\)\.?$/i.test(text)) return true;
  if (/^\[object\s+[^\]]+\]$/i.test(text)) return true;
  return false;
}

export function formatUserError(error, fallback = 'Something went wrong. Please try again.') {
  const safeFallback = sanitizeUserCopy(fallback) || 'Something went wrong. Please try again.';
  if (error == null || error === '') return safeFallback;

  if (typeof error === 'object' && error.isNetworkError === true) {
    return 'Could not reach the ComfyUI server. Check that ComfyUI is running and try again.';
  }

  let raw = '';
  if (typeof error === 'string') {
    raw = error;
  } else if (typeof error === 'object') {
    raw = String(error.message ?? error.error ?? error.reason ?? '');
  } else {
    raw = String(error);
  }
  raw = raw.replace(/\s+/g, ' ').trim();
  raw = raw.replace(/^(?:Error:\s*)+/i, '').trim();

  if (/^(?:TypeError:\s*)?(?:Failed to fetch|NetworkError\b|Load failed\b|Network\s+error(?:\s*\([^)]*\))?\.?$)/i.test(raw)) {
    return 'Could not reach the ComfyUI server. Check that ComfyUI is running and try again.';
  }

  if (/^requires a live Studio backend\.?$/i.test(raw)) {
    return 'This action requires a running ComfyUI server. Check that ComfyUI is running and try again.';
  }

  const endpointUnavailable = raw.match(/^(?:(.+?)\s+)?endpoint\s+is\s+unavailable\.?$/i);
  if (endpointUnavailable) {
    const subject = sanitizeUserCopy(endpointUnavailable[1] || '');
    return subject
      ? `${subject} is unavailable right now. Check that ComfyUI is running and try again.`
      : 'This action is unavailable right now. Check that ComfyUI is running and try again.';
  }

  const status = extractStatusCode(error, raw);
  const statusFallback = () => {
    if (status && HTTP_STATUS_MESSAGES[status]) return HTTP_STATUS_MESSAGES[status];
    if (status && status >= 500) return HTTP_STATUS_MESSAGES[500];
    if (status && status >= 400) return HTTP_STATUS_MESSAGES[400];
    return safeFallback;
  };

  if (isRawHttpOrTransportMessage(raw)) {
    if (/\b(?:non-JSON\s+data|invalid\s+JSON)\b/i.test(raw)) {
      return (status && HTTP_STATUS_MESSAGES[status]) || HTTP_STATUS_MESSAGES[502];
    }
    return statusFallback();
  }

  // Unwrap "Server error 500 (detail)" or "HTTP 400 (detail)" while preserving actionable detail.
  let cleaned = raw;
  const wrappedStatus = cleaned.match(/^(?:Server\s+error|HTTP)\s+[45]\d{2}\s*\((.+)\)\.?$/i);
  if (wrappedStatus) {
    cleaned = wrappedStatus[1].trim();
  } else {
    // Handle "<Prefix> failed (HTTP 500): <detail>" where detail may be HTML or raw HTTP text.
    const prefixedHttp = cleaned.match(/^([^:]+?)\s*\(\s*HTTP\s+(?:[45]\d{2}|error)\s*\)\s*:\s*(.+)$/i);
    if (prefixedHttp) {
      const prefix = prefixedHttp[1].trim();
      const detail = prefixedHttp[2].trim();
      if (!detail || isRawHttpOrTransportMessage(detail)) {
        return statusFallback();
      }
      cleaned = `${prefix}: ${detail}`;
    } else {
      // Strip trailing "(HTTP 500)" or leading "HTTP 500:" / "Server error 500:" wrappers while keeping domain details.
      cleaned = cleaned
        .replace(/\s*\(\s*HTTP\s+(?:[45]\d{2}|error)\s*\)(?=[.!?]?\s*$)/i, '')
        .replace(/^(?:HTTP|Server\s+error)\s+[45]\d{2}\s*[:\-–—]\s*/i, '')
        .trim();
    }
  }

  if (!cleaned || isRawHttpOrTransportMessage(cleaned)) {
    return statusFallback();
  }

  cleaned = sanitizeUserCopy(cleaned);
  return cleaned || safeFallback;
}

export function parseRetryAfterMs(response, {maxMs = 5000} = {}) {
  const raw = response?.headers?.get?.('Retry-After') ?? response?.headers?.get?.('retry-after');
  const trimmed = String(raw ?? '').trim();
  if (!trimmed) return undefined;
  const sec = Number(trimmed);
  if (!Number.isFinite(sec) || sec < 0) return undefined;
  return Math.min(Math.round(sec * 1000), maxMs);
}

export async function readJsonResponseSafe(response, {parseJSON = JSON.parse} = {}) {
  let rawText = '';
  if (typeof response?.text === 'function') {
    try {
      rawText = await response.text();
    } catch {
      rawText = '';
    }
    if (rawText) {
      try {
        return {data: parseJSON(rawText), rawText};
      } catch {
        return {data: null, rawText};
      }
    }
    return {data: null, rawText: ''};
  }
  if (typeof response?.json === 'function') {
    try {
      return {data: await response.json(), rawText: ''};
    } catch {
      return {data: null, rawText: ''};
    }
  }
  return {data: null, rawText: ''};
}

export function buildHttpError(
  response,
  {data = null, rawText = '', fallback = 'Something went wrong. Please try again.'} = {},
) {
  const status = Number(response?.status) || 0;
  const structuredMsg = data && typeof data === 'object' && typeof data.error === 'string'
    ? data.error.trim()
    : '';
  // Never pass raw non-JSON server body text (e.g. HTML or aiohttp 500 plain-text dumps)
  // straight through as user copy; fall back to plain-language HTTP status copy instead.
  const message = structuredMsg
    ? formatUserError({status, message: structuredMsg}, fallback)
    : formatUserError({status, message: ''}, fallback);
  const error = new Error(message);
  error.status = status;
  error.isNetworkError = false;
  error.error_code = data && typeof data === 'object' && typeof data.error_code === 'string' && data.error_code
    ? data.error_code
    : null;
  error.retryable = data && typeof data === 'object' && typeof data.retryable === 'boolean'
    ? data.retryable
    : (status === 503 && error.error_code === 'storage_busy');
  const retryAfterMs = parseRetryAfterMs(response);
  if (retryAfterMs !== undefined) {
    error.retryAfterMs = retryAfterMs;
  }
  return error;
}

export async function sendLibraryRequest(
  fetchApi,
  path,
  body,
  {
    parseJSON = JSON.parse,
    stringifyJSON = JSON.stringify,
    fallback = 'The library request failed. Please try again.',
  } = {},
) {
  const init = body === undefined
    ? {method: 'GET'}
    : {method: 'POST', headers: {'Content-Type': 'application/json'}, body: stringifyJSON(body)};
  const response = await fetchApi(path, init);
  const {data, rawText} = await readJsonResponseSafe(response, {parseJSON});
  if (!response?.ok || data?.ok === false) {
    throw buildHttpError(response, {data, rawText, fallback});
  }
  return data ?? {ok: true};
}

