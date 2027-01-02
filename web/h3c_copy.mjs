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
  motionBlurTooltip: 'Brief kinetic motion blur at the peak of the camera move (clean positive prompt)',
  inspectSeamTooltip: 'Open Seam A/B Split-Wipe, Onion-Skin & Brightness Frame Inspector',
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
  buttonLabel: 'Flatten clip',
  instantButtonLabel: 'Flatten clip (instant)',
  busyButtonLabel: 'Flattening clip…',
  buttonLabelFor(mode, { flattening = false } = {}) {
    if (flattening) return FLATTEN_COPY.busyButtonLabel;
    return mode === 'instant' ? FLATTEN_COPY.instantButtonLabel : FLATTEN_COPY.buttonLabel;
  },
  defaultTooltip: 'Flatten layered edits permanently into this clip',
  instantTooltip(clipNumber, reason = '') {
    const detail = String(reason ?? '').trim();
    return `Flatten layered edits permanently into Clip ${clipNumber} immediately (no GPU needed).${detail ? ` ${detail}` : ''}`;
  },
  gpuTooltip(clipNumber, reason = '') {
    const detail = String(reason ?? '').trim();
    return `Flatten layered edits permanently into Clip ${clipNumber} (re-encodes on GPU).${detail ? ` ${detail}` : ''}`;
  },
  busyNote(clipNumber) {
    return `Flattening Clip ${clipNumber}…`;
  },
  completedNote(clipNumber) {
    return `Flattened Clip ${clipNumber}.`;
  },
  completedInstantNote(clipNumber) {
    return `Flattened Clip ${clipNumber} instantaneously on CPU.`;
  },
  completedGpuNote(clipNumber) {
    return `Flattened Clip ${clipNumber} on GPU.`;
  },
  unavailableError: 'Clip flattening is unavailable right now. Check that ComfyUI is running and try again.',
  defaultError: 'Could not flatten clip.',
  retryError: 'Could not flatten clip. Try again or check the ComfyUI console.',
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

export const RANGE_EDIT_COPY = Object.freeze({
  buttonLabel: 'Edit range',
  transportTooltip: 'Edit marked In/Out range with AI, or click across a cut to open a Bridge (never auto-renders)',
  transcriptWordsTooltip: 'Prepare a surgical [In, Out] visual+audio AI chunk patch over the selected words',
  crossCutBracketTooltip(beforeClipNumber, afterClipNumber) {
    return `Cross-cut selection across seam (Clip ${beforeClipNumber} → Clip ${afterClipNumber}) · ${RANGE_EDIT_COPY.buttonLabel} opens Bridge settings`;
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
  continuationOnlyLabel: 'Continuation clips only',
  includeLineageParentsLabel: 'Include parent clips for continuation pairs (even if filtered out)',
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
  cancelledNotice(skipped) {
    return `Continuous Export cancelled (skipped edits: ${skipped}; flatten clips first or use Export master).`;
  },
  queuedNotice: 'Queued Continuous Export…',
  exportingNotice: 'Exporting seamless MP4 master…',
  defaultError: 'Continuous Export failed. Try again or check the ComfyUI console for details.',
});

export const CUTAWAY_ASSISTANT_COPY = Object.freeze({
  promptLabel: 'Cutaway Prompt (Positive description)',
  negationTip: 'Prompt tip: prefer positive physical cues (e.g. "lips gently closed") over negations ("not speaking").',
  positiveDescriptionHint: 'Positive description matched to active scene lighting, room, and cast references.',
});

export const CONTINUITY_SHEET_COPY = Object.freeze({
  matrixTabTooltip: 'Inspect cast & location identity drift scores, drift onset clips, and 1-click visual memory anchor pins',
  matrixSubtitle: 'Cast & location perceptual fidelity, drift onset detection, and 1-click visual memory anchor pinning.',
  driftOnsetKpiLabel: 'Drift Onset',
  driftOnsetBadge(clipNumber) {
    return `Drift onset · Clip ${clipNumber}`;
  },
  driftScoreColumnLabel: 'Drift Score',
  driftOnsetStatus: 'Drift onset',
});

export const CHECKPOINT_DIFF_COPY = Object.freeze({
  clipTitle(clip) {
    if (clip?.status === 'removed') {
      return `Snapshot clip #${(clip.snapshot_index ?? 0) + 1}`;
    }
    if (clip?.snapshot_index !== null && clip?.snapshot_index !== undefined && clip.snapshot_index !== clip.current_index) {
      return `Clip #${(clip.current_index ?? 0) + 1} (was #${clip.snapshot_index + 1})`;
    }
    return `Clip #${(clip?.current_index ?? 0) + 1}`;
  },
});

export const CLIP_RETIME_COPY = Object.freeze({
  reverseTooltip: 'Play this clip backward (non-destructive; original clip stays intact)',
  bulkReverseTooltip: 'Play eligible selected clips backward (non-destructive; original clips stay intact)',
  preservePitchTooltip: 'Preserve audio pitch when changing clip speed (uncheck for tape-style pitch shift)',
});

export const SEAM_METRIC_COPY = Object.freeze({
  brightnessShiftLabel: 'Brightness shift',
  meanBrightnessShiftLabel: 'Mean Brightness Shift',
  inspectSeamTooltip: BRIDGE_COPY.inspectSeamTooltip,
});

export const CONTINUITY_PROMPT_COPY = Object.freeze({
  entranceCueTitle(names) {
    return `Prepend a natural entrance cue in Shot 1 for ${names}`;
  },
  insertEyelineTitle: 'Insert positive screen-direction & eyeline clause into this clip’s prompt',
  anchorRationale(memoryMode, prevClipNumber) {
    return `Sets visual memory to "${memoryMode}", carries Clip ${prevClipNumber}'s on-set place/cast schedule, and injects a positive Shot 1 continuity anchor for the next take.`;
  },
  unsolicitedScreenFxMessage(matched, token) {
    return `Unsolicited screen-FX trigger '${matched}' (${token}); without a negative prompt this can introduce spontaneous vignette, grain, crackle, or overlays.`;
  },
});

const MULTILINE_PROMPT_SECTION_HEADER_RE = /^[ \t]*(subject_definitions|summary|retention_analysis|integrated_multimodal_description|detailed_description|overall_soundscape|non_diegetic_music)[ \t]*:/gim;
const DISTINCTIVE_PROMPT_SECTION_HEADER_RE = /(?:^|\s)(subject_definitions|retention_analysis|integrated_multimodal_description|detailed_description|overall_soundscape|non_diegetic_music)[ \t]*:/gi;
const INLINE_PROMPT_SECTION_HEADER_RE = /(?:^|\s)(subject_definitions|summary|retention_analysis|integrated_multimodal_description|detailed_description|overall_soundscape|non_diegetic_music)[ \t]*:/gi;
const LEADING_SUMMARY_HEADER_RE = /^[ \t]*(summary)[ \t]*:/gi;

function isPlaceholderPromptValue(text) {
  const cleaned = String(text ?? '').replace(/\s+/g, ' ').trim();
  return !cleaned || /^(?:n\/a|none|null|-|—)$/i.test(cleaned);
}

function ensureSentence(text) {
  const cleaned = String(text ?? '').replace(/\s+/g, ' ').trim();
  if (!cleaned) return '';
  return /[.!?…]$/.test(cleaned) ? cleaned : `${cleaned}.`;
}

function stripShotMarkers(text) {
  return String(text ?? '')
    .replace(/\[Shot\s+\d+\]\s*/gi, '')
    .replace(/\s+/g, ' ')
    .trim();
}

function formatPromptSpecPreview(spec) {
  const parts = [];
  const shots = Array.isArray(spec.shots) ? spec.shots : [];
  for (const shot of shots) {
    if (!shot || typeof shot !== 'object') continue;
    const comp = shot.composition && typeof shot.composition === 'object' ? shot.composition : {};
    const state = shot.subject_state && typeof shot.subject_state === 'object' ? shot.subject_state : {};
    const act = shot.action_chain && typeof shot.action_chain === 'object' ? shot.action_chain : {};
    const light = shot.lighting && typeof shot.lighting === 'object' ? shot.lighting : {};
    const shotParts = [];
    const framing = String(comp.shot_size || comp.framing || '').trim();
    if (framing) shotParts.push(ensureSentence(framing));
    const subjectSummary = String(state.summary || '').trim();
    if (subjectSummary) shotParts.push(ensureSentence(subjectSummary));
    const primaryAction = String(act.primary_action || act.initial_state || act.trigger || act.final_state || '').trim();
    if (primaryAction) shotParts.push(ensureSentence(primaryAction));
    const lighting = String(light.lighting || '').trim();
    if (!shotParts.length && lighting) shotParts.push(ensureSentence(lighting));
    if (Array.isArray(shot.dialogue)) {
      for (const dlg of shot.dialogue) {
        const line = String(dlg?.text ?? dlg?.line ?? '').trim();
        if (!line) continue;
        const speaker = String(dlg?.speaker || dlg?.identity || '').trim();
        shotParts.push(speaker ? `${speaker}: "${line}"` : `"${line}"`);
      }
    }
    const sceneSound = String(shot.scene_sound || '').trim();
    if (!shotParts.length && !isPlaceholderPromptValue(sceneSound)) {
      shotParts.push(ensureSentence(sceneSound));
    }
    if (shotParts.length) parts.push(shotParts.join(' '));
  }
  if (parts.length) return parts.join(' ').replace(/\s+/g, ' ').trim();

  const summary = String(spec.summary || '').replace(/\s+/g, ' ').trim();
  if (!isPlaceholderPromptValue(summary)) return summary;

  const style = String(spec.style || '').replace(/\s+/g, ' ').trim();
  if (!isPlaceholderPromptValue(style)) return style;

  const soundscape = String(spec.overall_soundscape || '').replace(/\s+/g, ' ').trim();
  if (!isPlaceholderPromptValue(soundscape)) return soundscape;

  const music = String(spec.non_diegetic_music || '').replace(/\s+/g, ' ').trim();
  if (!isPlaceholderPromptValue(music)) return music;

  return '';
}

function matchPromptSectionHeaders(source) {
  let headerRe = null;
  if (/\r?\n/.test(source)) {
    headerRe = MULTILINE_PROMPT_SECTION_HEADER_RE;
  } else {
    DISTINCTIVE_PROMPT_SECTION_HEADER_RE.lastIndex = 0;
    if (DISTINCTIVE_PROMPT_SECTION_HEADER_RE.test(source)) {
      headerRe = INLINE_PROMPT_SECTION_HEADER_RE;
    } else if (/^[ \t]*summary[ \t]*:/i.test(source)) {
      headerRe = LEADING_SUMMARY_HEADER_RE;
    }
  }
  if (!headerRe) return [];

  const matches = [];
  headerRe.lastIndex = 0;
  let m;
  while ((m = headerRe.exec(source)) !== null) {
    matches.push({
      key: m[1].toLowerCase(),
      start: m.index,
      bodyStart: m.index + m[0].length,
    });
  }
  return matches;
}

function formatRawPromptStringPreview(rawText) {
  const source = String(rawText ?? '').trim();
  if (!source) return '';

  // Parse structured section blocks (line-start for multi-line; guarded for single-line prose).
  const matches = matchPromptSectionHeaders(source);

  if (matches.length > 0) {
    const sections = new Map();
    const preamble = source.slice(0, matches[0].start).replace(/\s+/g, ' ').trim();
    for (let i = 0; i < matches.length; i += 1) {
      const end = i + 1 < matches.length ? matches[i + 1].start : source.length;
      const body = source.slice(matches[i].bodyStart, end).replace(/\s+/g, ' ').trim();
      if (!body) continue;
      const prev = sections.get(matches[i].key);
      sections.set(matches[i].key, prev ? `${prev} ${body}` : body);
    }

    for (const key of ['integrated_multimodal_description', 'detailed_description']) {
      const visual = stripShotMarkers(sections.get(key) || '');
      if (!isPlaceholderPromptValue(visual)) return visual;
    }

    const summary = stripShotMarkers(sections.get('summary') || '');
    if (!isPlaceholderPromptValue(summary)) return summary;

    for (const key of ['overall_soundscape', 'non_diegetic_music']) {
      const audio = stripShotMarkers(sections.get(key) || '');
      if (!isPlaceholderPromptValue(audio)) return audio;
    }

    if (!isPlaceholderPromptValue(preamble)) return stripShotMarkers(preamble);
    return '';
  }

  const cleaned = stripShotMarkers(source);
  return isPlaceholderPromptValue(cleaned) ? '' : cleaned;
}

export function formatPromptPreview(promptOrSpec, { maxLength = 0 } = {}) {
  let out = '';
  if (promptOrSpec && typeof promptOrSpec === 'object' && !Array.isArray(promptOrSpec)) {
    out = formatPromptSpecPreview(promptOrSpec);
  } else if (promptOrSpec != null) {
    out = formatRawPromptStringPreview(promptOrSpec);
  }
  out = out.replace(/\s+/g, ' ').trim();
  if (maxLength > 0 && out.length > maxLength) {
    return `${out.slice(0, Math.max(1, maxLength - 1)).trimEnd()}…`;
  }
  return out;
}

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
  images: Object.freeze({
    socket: 'images',
    revealLabel: 'Reveal images',
    revealTooltip: 'Close Studio, expose the hidden images socket on H3C_Timeline, and center the canvas on it',
    default:
      'images is hidden by default on the Timeline node. Reveal the socket and connect image references to mention @image1.',
  }),
  audios: Object.freeze({
    socket: 'audios',
    revealLabel: 'Reveal audio',
    revealTooltip: 'Close Studio, expose the hidden audios socket on H3C_Timeline, and center the canvas on it',
    default:
      'audios is hidden by default on the Timeline node. Reveal the socket and connect standalone audio references to mention @audio1.',
  }),
  videos: Object.freeze({
    socket: 'videos',
    revealLabel: 'Reveal video',
    revealTooltip: 'Close Studio, expose the hidden videos socket on H3C_Timeline, and center the canvas on it',
    default:
      'videos is hidden by default on the Timeline node. Reveal the socket and connect video references to mention @video1.',
  }),
  video_audios: Object.freeze({
    socket: 'video_audios',
    revealLabel: 'Reveal video audio',
    revealTooltip: 'Close Studio, expose the hidden video_audios socket on H3C_Timeline, and center the canvas on it',
    default:
      'video_audios is hidden by default on the Timeline node. Reveal the socket and connect paired video audio references to mention @video_audio1.',
  }),
  trigger_words: Object.freeze({
    socket: 'trigger_words',
    revealLabel: 'Reveal trigger_words',
    revealTooltip: 'Close Studio, expose the hidden trigger_words socket on H3C_Timeline, and center the canvas on it',
    default:
      'trigger_words is hidden by default on the Timeline node. Reveal the socket to wire LoRA trigger words injected at render time.',
    unwiredHint: '',
  }),
  still_recipe: Object.freeze({
    socket: 'still_recipe',
    revealLabel: 'Reveal still_recipe',
    revealTooltip: 'Close Studio, expose the hidden still_recipe socket on H3C_Timeline, and center the canvas on it',
    default:
      'still_recipe is hidden by default on the Timeline node. Reveal the socket and connect a still recipe.',
  }),
  story: Object.freeze({
    socket: 'story',
    revealLabel: 'Reveal story',
    revealTooltip: 'Close Studio, expose the hidden story socket on H3C_Timeline, and center the canvas on it',
    default:
      'story is hidden by default on the Timeline node. Reveal the socket and connect a Story node.',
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
  if (/\btrigger_words\b/.test(text)) return 'trigger_words';
  if (/\bvideo_audios(?:\.video_audio\d+)?\b/.test(text)) return 'video_audios';
  if (/\bstill_recipe\b/.test(text)) return 'still_recipe';
  if (/\bimages\.image\d+\b/.test(text)) return 'images';
  if (/\baudios\.audio\d+\b/.test(text)) return 'audios';
  if (/\bvideos\.video\d+\b/.test(text)) return 'videos';
  const contextualMatch = /\b(images|audios|videos|story)\s+(?:socket\b|is\s+hidden\s+by\s+default\b|on\s+(?:the\s+)?(?:H3C_)?Timeline\b)|\b(?:reveal|missing|connect|wire)\s+(?:the\s+)?(?:hidden\s+)?(images|audios|videos|story)\b(?:\s+socket\b)?|\bsocket\s+(images|audios|videos|story)\b/i.exec(text);
  if (contextualMatch) return (contextualMatch[1] || contextualMatch[2] || contextualMatch[3]).toLowerCase();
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

