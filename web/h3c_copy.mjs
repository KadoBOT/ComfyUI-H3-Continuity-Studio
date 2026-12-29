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

export const BRIDGE_MODE_BADGES = Object.freeze({
  edit: 'Edit',
  flf2va: 'First-Last',
  insert: 'Insert',
  replace: 'Legacy',
});

export function describeBridgeBadge(mode) {
  const key = String(mode ?? '').trim();
  return BRIDGE_MODE_BADGES[key] ?? describeBridgeMode(key);
}

export const BRIDGE_COPY = Object.freeze({
  modeSelectTooltip: `${BRIDGE_MODE_LABELS.edit} keeps total duration unchanged; ${BRIDGE_MODE_LABELS.flf2va} and ${BRIDGE_MODE_LABELS.insert} add frames at the cut`,
  migrateTooltip: `Convert this disabled legacy replacement bridge into an active ${BRIDGE_MODE_LABELS.edit} bridge`,
  migrateNotice: `Legacy replacement bridge (unavailable) — switch to ${BRIDGE_MODE_LABELS.edit} or remove.`,
  bypassedBelow: 'Bridge bypassed below',
  bridgeBelow(mode) {
    return `${describeBridgeMode(mode)} bridge below`;
  },
  bridgeBeforeClip(mode, clipNumber, bypassed = false) {
    return `${describeBridgeMode(mode)} bridge before Clip ${clipNumber}${bypassed ? ' (Bypassed)' : ''}`;
  },
  flfInsertedSummary(frames) {
    return `inserts ${frames}f first-to-last across the cut`;
  },
  flfInsertedState(frames) {
    return `${frames}f first-to-last inserted`;
  },
});

export const PROMPT_MODE_LABELS = Object.freeze({
  structured: 'Structured Prompt',
  raw: 'Raw Text',
  singleField: 'Single prompt',
  singleFieldTooltip: 'Switch back to a single prompt field',
  convertToStructured: 'Convert to Structured Prompt',
  convertTooltip: 'Convert legacy raw text into a Structured Prompt',
  detachToRaw: 'Detach to raw text',
  detachTooltip: 'Unlock raw text editing and drop Structured Prompt fields',
  detachConfirm: 'Detach this clip from Structured Prompt and unlock raw text editing? You can convert back later.',
  cameraCombineHint: '2-axis combining is available after converting this clip to Structured Prompt.',
});

export const CACHED_REF_COPY = Object.freeze({
  sectionTitle(count = 0) {
    return `Cached references${count ? ` (${count})` : ''}`;
  },
  addButtonLabel: '+ Cached reference',
  addButtonActionLabel: 'Add cached reference',
  addButtonTooltip: 'Assign a saved cached reference to an unused reference slot',
  refreshTooltip: 'Read saved cached references and descriptions',
  sectionHint: 'Assign cached references to unconnected slots. Story reads their saved descriptions automatically.',
  slotAriaLabel: 'Cached reference slot',
  selectAriaLabel(slot) {
    return `Cached reference for @${slot}`;
  },
  removeTooltip(slot) {
    return `Remove cached reference @${slot}`;
  },
  thumbnailAlt(slot) {
    return `Cached reference @${slot}`;
  },
  rawVideoBlocked(slotList) {
    return `${slotList}: raw video cannot be converted to a cached reference here. Create a cached video reference with RefForge, assign it under Cached references, and mention that slot instead.`;
  },
  stillReferenceGuidedFallback:
    'This clip still runs as Reference-guided video even with First & Last Frame + Cached References on.',
  videoRefReplaceProblem: 'Replace a cached video reference with a matching cached video reference.',
  lockedAudioAliasProblem: 'Clip-locked audio cannot use an aliased cached audio reference; unlock it first.',
  lockedAudioAliasConflict: 'Clip-locked audio cannot use an aliased cached audio reference; restore or switch its source before locking.',
  chooseVideoRefTooltip: 'Choose a matching cached video reference from the reference sources.',
  cardKindLabel: 'Cached ref',
  cardTitlePrefix: 'Cached reference',
  historyLabel: 'cached references',
  timelineAudioConflict(slot) {
    return `@${slot} has both a Timeline audio clip and a cached reference.`;
  },
  voiceClipConflict(slot) {
    return `@${slot} has both a voice clip and a cached reference.`;
  },
  audioInputConflict(slot) {
    return `@${slot} has both an audio input and a cached reference.`;
  },
  studioPictureConflict(slot) {
    return `@${slot} has both a Studio picture and a cached reference.`;
  },
  imageInputConflict(slot) {
    return `@${slot} has both an image input and a cached reference.`;
  },
  endpointNeedsImage(what) {
    return `${what} needs an image input, not a cached reference.`;
  },
  routeUnavailableError: 'The cached references route is unavailable. Restart ComfyUI, then refresh the library.',
  loadLibraryError(status) {
    return `Could not read the cached references library (HTTP ${status}).`;
  },
  invalidLibraryError: 'ComfyUI returned an invalid cached references library.',
});

export const CHAIN_GUIDE_COPY = Object.freeze({
  onOption: 'On',
  autoOption: 'Auto (moving reference-guided exits unguided)',
  offOption: 'Off',
  fieldTooltip:
    "Guides a continuing clip's first new frame with the previous clip's last frame so the opening frame keeps sharp contrast and pose. On is recommended; Auto skips moving reference-guided exits.",
});

export const DIALOGUE_CUE_COPY = Object.freeze({
  waitingForStatus: "Waiting for the Timeline's status.",
  changed(slot) {
    return `@${slot} has a different file than this cue was written for: play it, fix the words and times, then `
      + 'tick Checked to bind the cue to it, or remove the cue.';
  },
  missing(slot) {
    return `@${slot} isn't in the Timeline or is turned off, so no clip speaks this cue.`;
  },
  outsideWindow(checkedLabel) {
    return `${checkedLabel} · outside the clip window, so no clip speaks it.`;
  },
  playsInVideo(checkedLabel, spanText, cut) {
    return `${checkedLabel} · plays ${spanText} in the video`
      + (cut ? ' · cut by the clip window: extend the clip or edit the words.' : '.');
  },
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
  continuationOnlyLabel: 'Continuation clips only (clips that continue an earlier clip)',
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
      'text_generator is hidden by default on the Timeline node. Configure an API endpoint in AI Backend & Settings or reveal text_generator on the node to wire a local ComfyUI Generate Text node.',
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
  404: 'The requested item or endpoint could not be found on the ComfyUI server.',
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
  // Normalize leaked backend clip-ID tokens and standalone "Box"/"box"/"Boxes"/"boxes" terminology
  // while leaving unrelated snake_case or hyphenated identifiers like box_windows / box-audio-windows-1 intact.
  const isSentenceStart = (str, offset) => offset === 0 || /[.!?]\s+$/.test(str.slice(0, offset));
  out = out.replace(/(?<![a-zA-Z0-9_-])from_box_id(?![a-zA-Z0-9_-])/g, (_, offset, str) =>
    (isSentenceStart(str, offset) ? 'Starting clip ID' : 'starting clip ID'));
  out = out.replace(/(?<![a-zA-Z0-9_-])box_id(?![a-zA-Z0-9_-])/g, (_, offset, str) =>
    (isSentenceStart(str, offset) ? 'Clip ID' : 'clip ID'));
  out = out.replace(/(?<![a-zA-Z0-9_-])Boxes(?![a-zA-Z0-9_-])/g, 'Clips');
  out = out.replace(/(?<![a-zA-Z0-9_-])boxes(?![a-zA-Z0-9_-])/g, 'clips');
  out = out.replace(/(?<![a-zA-Z0-9_-])Box(?![a-zA-Z0-9_-])/g, 'Clip');
  out = out.replace(/(?<![a-zA-Z0-9_-])box(?![a-zA-Z0-9_-])/g, 'clip');
  return out;
}

function extractStatusCode(error, rawMessage) {
  if (error && typeof error === 'object') {
    const status = Number(error.status ?? error.statusCode);
    if (Number.isInteger(status) && status >= 400 && status <= 599) return status;
  }
  const match = String(rawMessage ?? '').match(/\b(?:HTTP\s+)?([45]\d{2})\b/i);
  if (match) {
    const parsed = Number(match[1]);
    if (Number.isInteger(parsed)) return parsed;
  }
  return null;
}

function isRawHttpOrTransportMessage(text) {
  if (!text) return true;
  if (/^<!doctype\b|^<html\b/i.test(text)) return true;
  if (/^(?:HTTP\s*)?[45]\d{2}(?:\s*[:\-–—]?\s*[A-Za-z][A-Za-z\s-]*)?\.?$/i.test(text)) return true;
  if (/^(?:Internal Server Error|Bad Gateway|Service Unavailable|Gateway Timeout|Bad Request|Not Found|Unauthorized|Forbidden|Conflict|Unprocessable Entity|Too Many Requests)\.?$/i.test(text)) return true;
  if (/^[^:]+failed\s*\(\s*HTTP\s+[45]\d{2}\s*\)\.?$/i.test(text)) return true;
  if (/^\[object\s+[^\]]+\]$/i.test(text)) return true;
  return false;
}

export function formatUserError(error, fallback = 'Something went wrong. Please try again.') {
  const safeFallback = sanitizeUserCopy(fallback) || 'Something went wrong. Please try again.';
  if (error == null || error === '') return safeFallback;

  let raw = '';
  if (typeof error === 'string') {
    raw = error;
  } else if (typeof error === 'object') {
    raw = String(error.message ?? error.error ?? '');
  } else {
    raw = String(error);
  }
  raw = raw.replace(/\s+/g, ' ').trim();

  if (/^(?:TypeError:\s*)?(?:Failed to fetch|NetworkError\b|Load failed\b)/i.test(raw)) {
    return 'Could not reach the ComfyUI server. Check that ComfyUI is running and try again.';
  }

  const status = extractStatusCode(error, raw);
  if (isRawHttpOrTransportMessage(raw)) {
    if (status && HTTP_STATUS_MESSAGES[status]) return HTTP_STATUS_MESSAGES[status];
    if (status && status >= 500) return HTTP_STATUS_MESSAGES[500];
    if (status && status >= 400) return HTTP_STATUS_MESSAGES[400];
    return safeFallback;
  }

  // Strip trailing "(HTTP 500)" or leading "HTTP 500:" wrappers while keeping domain details.
  let cleaned = raw
    .replace(/\s*\(\s*HTTP\s+[45]\d{2}\s*\)(?=[.!?]?\s*$)/i, '')
    .replace(/^HTTP\s+[45]\d{2}\s*[:\-–—]\s*/i, '')
    .trim();

  if (!cleaned || isRawHttpOrTransportMessage(cleaned)) {
    if (status && HTTP_STATUS_MESSAGES[status]) return HTTP_STATUS_MESSAGES[status];
    return safeFallback;
  }

  cleaned = sanitizeUserCopy(cleaned);
  return cleaned || safeFallback;
}
