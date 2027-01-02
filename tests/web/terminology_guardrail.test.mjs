import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';

import {
  BRIDGE_COPY,
  BRIDGE_MODE_BADGES,
  BRIDGE_MODE_LABELS,
  CACHED_REF_COPY,
  CAMERA_BADGE_LABELS,
  CHAIN_GUIDE_COPY,
  CONTINUOUS_EXPORT_COPY,
  DATASET_EXPORT_COPY,
  DIALOGUE_CUE_COPY,
  FLATTEN_COPY,
  FLATTEN_MODE_LABELS,
  FLF_REFMODS_COPY,
  H3_MODE_LABELS,
  PROMPT_MODE_LABELS,
  RANGE_EDIT_COPY,
  describeBridgeBadge,
  describeBridgeMode,
  describeH3Mode,
  formatCameraBadge,
  formatUserError,
  sanitizeUserCopy,
} from '../../web/h3c_copy.mjs?v=57ebc74834cd';
import {
  H3_MODE_LABELS as EDITOR_H3_MODE_LABELS,
  describeH3Mode as editorDescribeH3Mode,
} from '../../web/h3c_timeline_editor.mjs?v=398f4a5c40f4';


const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const readWeb = (name) => fs.readFileSync(path.join(ROOT, 'web', name), 'utf8');

test('h3c_copy exports plain labels and timeline_editor re-exports H3_MODE_LABELS & describeH3Mode', () => {
  assert.equal(EDITOR_H3_MODE_LABELS, H3_MODE_LABELS);
  assert.equal(editorDescribeH3Mode, describeH3Mode);
  assert.deepEqual(describeH3Mode('T2VA'), { code: 'T2VA', label: 'Text to video' });
  assert.deepEqual(describeH3Mode('REF2VA'), { code: 'REF2VA', label: 'Reference-guided video' });
  assert.deepEqual(describeH3Mode('FLF2VA'), { code: 'FLF2VA', label: 'First and last frame video' });
  assert.deepEqual(describeH3Mode('FLF2VA + RefMods'), {
    code: 'FLF2VA + RefMods',
    label: 'First and last frame video with cached references',
  });
  assert.equal(describeBridgeMode('edit'), BRIDGE_MODE_LABELS.edit);
  assert.equal(describeBridgeMode('flf2va'), BRIDGE_MODE_LABELS.flf2va);
  assert.equal(describeBridgeMode('insert'), BRIDGE_MODE_LABELS.insert);
  assert.equal(describeBridgeBadge('flf2va'), BRIDGE_MODE_BADGES.flf2va);
  assert.equal(describeBridgeBadge('insert'), BRIDGE_MODE_BADGES.insert);
  assert.doesNotMatch(BRIDGE_COPY.modeSelectTooltip, /FLF2VA|Latent Insert/);
  assert.doesNotMatch(BRIDGE_COPY.migrateTooltip, /FLF2VA/);
  assert.doesNotMatch(BRIDGE_COPY.bridgeBelow('flf2va'), /FLF2VA/);
  assert.doesNotMatch(BRIDGE_COPY.bridgeBeforeClip('flf2va', 2), /FLF2VA/);
  assert.doesNotMatch(BRIDGE_COPY.flfInsertedSummary(37), /FLF2VA/);
  assert.doesNotMatch(BRIDGE_COPY.flfInsertedState(37), /FLF2VA/);
  assert.equal(PROMPT_MODE_LABELS.structured, 'Structured Prompt');
  assert.equal(PROMPT_MODE_LABELS.singleField, 'Single prompt');
  assert.doesNotMatch(PROMPT_MODE_LABELS.singleField, /\bbox\b/i);
  assert.doesNotMatch(CACHED_REF_COPY.sectionTitle(2), /RefMod/i);
  assert.doesNotMatch(CACHED_REF_COPY.rawVideoBlocked('@video1'), /RefMod|REF2VA|FLF2VA/);
  assert.doesNotMatch(CACHED_REF_COPY.stillReferenceGuidedFallback, /RefMod|REF2VA|FLF2VA/);
  assert.doesNotMatch(CHAIN_GUIDE_COPY.autoOption, /Ref2VA/i);
  assert.doesNotMatch(CHAIN_GUIDE_COPY.fieldTooltip, /Ref2VA/i);
  assert.doesNotMatch(DIALOGUE_CUE_COPY.missing('audio1'), /\bbox\b/i);
  assert.doesNotMatch(DIALOGUE_CUE_COPY.outsideWindow('Checked'), /\bbox\b/i);
  assert.equal(FLATTEN_MODE_LABELS.instant, 'Instant flatten');
  assert.equal(FLATTEN_MODE_LABELS.gpu, 'Full GPU flatten');
  assert.equal(FLATTEN_COPY.buttonLabel, 'Flatten clip');
  assert.equal(FLATTEN_COPY.instantButtonLabel, 'Flatten clip (instant)');
  assert.equal(FLATTEN_COPY.busyButtonLabel, 'Flattening clip…');
  assert.equal(FLATTEN_COPY.buttonLabelFor('gpu'), 'Flatten clip');
  assert.equal(FLATTEN_COPY.buttonLabelFor('instant'), 'Flatten clip (instant)');
  assert.equal(FLATTEN_COPY.buttonLabelFor('instant', { flattening: true }), 'Flattening clip…');
  assert.equal(FLATTEN_COPY.busyNote(2), 'Flattening Clip 2…');
  assert.equal(FLATTEN_COPY.completedNote(2), 'Flattened Clip 2.');
  assert.equal(FLATTEN_COPY.completedInstantNote(2), 'Flattened Clip 2 instantaneously on CPU.');
  assert.equal(FLATTEN_COPY.completedGpuNote(2), 'Flattened Clip 2 on GPU.');
  assert.doesNotMatch(FLATTEN_COPY.defaultTooltip, /\bBake\b/i);
  assert.doesNotMatch(FLATTEN_COPY.instantTooltip(1, FLATTEN_COPY.allOnGridInstant), /\bBake\b/i);
  assert.doesNotMatch(FLATTEN_COPY.gpuTooltip(1, FLATTEN_COPY.legacyLayers), /\bBake\b/i);
  assert.equal(RANGE_EDIT_COPY.buttonLabel, 'Edit range');
  assert.match(RANGE_EDIT_COPY.transcriptWordsTooltip, /selected words/i);
  assert.equal(
    RANGE_EDIT_COPY.crossCutBracketTooltip(1, 2),
    'Cross-cut selection across seam (Clip 1 → Clip 2) · Edit range opens Bridge settings',
  );
  assert.match(CONTINUOUS_EXPORT_COPY.cancelledNotice('Clip 1'), /flatten clips first or use Export master/i);
  assert.doesNotMatch(FLF_REFMODS_COPY.label, /FLF2VA|RefMods/);
  assert.doesNotMatch(FLATTEN_COPY.legacyLayers, /VAE|latent/i);
  assert.doesNotMatch(FLATTEN_COPY.offGridPatch(1), /VAE|latent/i);
  assert.doesNotMatch(DATASET_EXPORT_COPY.continuationOnlyLabel, /carried_from/);
  assert.doesNotMatch(DATASET_EXPORT_COPY.includeLineageParentsLabel, /carried_from|lineage/i);
  assert.doesNotMatch(DATASET_EXPORT_COPY.includeOverlapLabel, /_overlap\.mp4/);
  assert.doesNotMatch(DATASET_EXPORT_COPY.outputDirLabel, /output\/h3_datasets/);
  assert.doesNotMatch(DATASET_EXPORT_COPY.linkFastOption, /Hardlink/);
  assert.doesNotMatch(CONTINUOUS_EXPORT_COPY.buttonTooltip, /latent|VAE/i);
  assert.doesNotMatch(CONTINUOUS_EXPORT_COPY.warningLead, /latent|VAE/i);
});

test('formatCameraBadge expands shortCode badges such as INS into full accessible labels', () => {
  assert.equal(CAMERA_BADGE_LABELS.INS, 'Insert');
  assert.deepEqual(formatCameraBadge('INS'), {
    code: 'INS',
    fullName: 'Insert',
    title: 'Insert (INS)',
    ariaLabel: 'Insert (INS)',
  });
  assert.deepEqual(formatCameraBadge('INS', 'Insert'), {
    code: 'INS',
    fullName: 'Insert',
    title: 'Insert (INS)',
    ariaLabel: 'Insert (INS)',
  });
  assert.deepEqual(formatCameraBadge('CU', 'Close-Up'), {
    code: 'CU',
    fullName: 'Close-Up',
    title: 'Close-Up (CU)',
    ariaLabel: 'Close-Up (CU)',
  });
});

test('formatUserError maps raw HTTP errors, HTML pages, network failures, and leaked box wording to plain copy', () => {
  const err500 = formatUserError(new Error('HTTP 500'));
  assert.doesNotMatch(err500, /HTTP 500/i);
  assert.match(err500, /internal error|try again/i);

  const errStatusObj = formatUserError({ status: 503, message: '503 Service Unavailable' });
  assert.doesNotMatch(errStatusObj, /503/);
  assert.match(errStatusObj, /temporarily unavailable|busy/i);

  const errWrapped = formatUserError({ status: 500, message: 'Queue delete failed (HTTP 500)' });
  assert.doesNotMatch(errWrapped, /HTTP 500/i);

  const errHtml = formatUserError('<!DOCTYPE html><html><body>500 Internal Server Error</body></html>');
  assert.doesNotMatch(errHtml, /<html|500/i);

  const errNetwork = formatUserError(new TypeError('Failed to fetch'));
  assert.match(errNetwork, /ComfyUI server/i);

  const errBox = formatUserError(new Error('Box 2 cannot continue box 1; adjust boxes first (HTTP 400).'));
  assert.doesNotMatch(errBox, /\b[Bb]ox(?:es)?\b/);
  assert.doesNotMatch(errBox, /HTTP 400/i);
  assert.match(errBox, /Clip 2 cannot continue clip 1; adjust clips first/);

  assert.equal(formatUserError(null, 'Custom fallback.'), 'Custom fallback.');
  assert.equal(sanitizeUserCopy('box_windows stays intact while Box 1 becomes Clip 1'), 'box_windows stays intact while Clip 1 becomes Clip 1');
  assert.equal(sanitizeUserCopy('box-audio-windows-1 stays intact while box 2 becomes clip 2'), 'box-audio-windows-1 stays intact while clip 2 becomes clip 2');
  assert.equal(sanitizeUserCopy('H3 Timeline: invalid box_id "bad"'), 'H3 Timeline: invalid clip ID "bad"');
  assert.equal(sanitizeUserCopy('from_box_id is required.'), 'Starting clip ID is required.');
  assert.equal(sanitizeUserCopy('box_id is missing. from_box_id must match.'), 'Clip ID is missing. Starting clip ID must match.');
  assert.equal(sanitizeUserCopy('H3 Timeline: from_box_id is required.'), 'H3 Timeline: starting clip ID is required.');
  assert.doesNotMatch(formatUserError(new Error('from_box_id is required for box_id lookup.')), /\b(?:from_)?box_id\b/);

  // Server error <N>, Queue/History lookup HTTP <N>, non-JSON data (HTTP <N>), live Studio backend, and endpoint jargon.
  const errServer500 = formatUserError('Server error 500');
  assert.doesNotMatch(errServer500, /Server error 500|\b500\b/i);
  assert.match(errServer500, /internal error|try again/i);

  const errServer500Detail = formatUserError('Server error 500 (disk write failed)');
  assert.doesNotMatch(errServer500Detail, /Server error 500|\b500\b/i);
  assert.match(errServer500Detail, /disk write failed/i);

  const errQueue503 = formatUserError(new Error('Queue lookup HTTP 503'));
  assert.doesNotMatch(errQueue503, /HTTP|503/i);
  assert.match(errQueue503, /temporarily unavailable|busy/i);

  const errHistory502 = formatUserError(new Error('History lookup HTTP 502'));
  assert.doesNotMatch(errHistory502, /HTTP|502/i);
  assert.match(errHistory502, /invalid response|ComfyUI/i);

  const errNonJson = formatUserError('non-JSON data (HTTP 502)');
  assert.doesNotMatch(errNonJson, /non-JSON|HTTP|502/i);
  assert.match(errNonJson, /invalid response|ComfyUI/i);

  const errPreflightNonJson = formatUserError('Continuous Export preflight returned non-JSON data (HTTP 502): <html>502 Bad Gateway</html>');
  assert.doesNotMatch(errPreflightNonJson, /non-JSON|HTTP|502|<html/i);
  assert.match(errPreflightNonJson, /invalid response|ComfyUI/i);

  const errPreflightDetail = formatUserError('Continuous Export preflight failed (HTTP 400): Clip 1 has no rendered video');
  assert.doesNotMatch(errPreflightDetail, /HTTP 400/i);
  assert.match(errPreflightDetail, /Clip 1 has no rendered video/);

  const errBackendBare = formatUserError('requires a live Studio backend');
  assert.doesNotMatch(errBackendBare, /backend/i);
  assert.match(errBackendBare, /ComfyUI/i);

  const errBackendPrefixed = formatUserError('Saving workspace presets requires a live Studio backend.');
  assert.doesNotMatch(errBackendPrefixed, /backend/i);
  assert.match(errBackendPrefixed, /Saving workspace presets/i);

  const errEndpoint = formatUserError('Flatten endpoint is unavailable.');
  assert.doesNotMatch(errEndpoint, /endpoint/i);
  assert.match(errEndpoint, /unavailable|ComfyUI/i);

  const errAudio = formatUserError('Could not read the audio (HTTP 404).');
  assert.doesNotMatch(errAudio, /HTTP 404/i);
  assert.equal(errAudio, 'Could not read the audio.');

  // Item 1: HTTP 200 non-JSON / HTML proxy responses fall back to 502 invalid response guidance.
  const err200Html = formatUserError('Continuous Export preflight returned non-JSON data (HTTP 200): <html><body>Sign in</body></html>');
  assert.doesNotMatch(err200Html, /<html|HTTP 200|non-JSON/i);
  assert.match(err200Html, /invalid response|ComfyUI/i);

  const err200InvalidJson = formatUserError('Continuous Export preflight returned invalid JSON (HTTP 200).');
  assert.doesNotMatch(err200InvalidJson, /HTTP 200|invalid JSON/i);
  assert.match(err200InvalidJson, /invalid response|ComfyUI/i);

  const err200With500InBody = formatUserError('Continuous Export preflight returned non-JSON data (HTTP 200): <html>500 frames</html>');
  assert.doesNotMatch(err200With500InBody, /internal error|<html|HTTP 200/i);
  assert.match(err200With500InBody, /invalid response|ComfyUI/i);

  // Item 2: Actionable HTTP 4xx/5xx domain errors unwrap while standard reason phrases still map.
  assert.equal(formatUserError('HTTP 400: Project title already exists.'), 'Project title already exists.');
  assert.equal(formatUserError('HTTP 409: Revision conflict'), 'Revision conflict');
  assert.equal(formatUserError('HTTP 422: Folder name cannot be empty'), 'Folder name cannot be empty');
  assert.match(formatUserError('HTTP 409: Conflict'), /conflicts with/i);

  // Item 2: Explicit HTTP status takes precedence over bare numbers in message text.
  assert.equal(formatUserError('Export of 500 frames failed (HTTP 400)'), 'Export of 500 frames failed');
  assert.match(
    formatUserError('Export of 500 frames failed (HTTP 400): Bad Request'),
    /settings are invalid/i,
  );

  // Item 2: Domain sentences ending in "(HTTP 500)." unwrap while generic transport wrappers map.
  assert.equal(formatUserError('Disk write failed (HTTP 500).'), 'Disk write failed.');
  assert.match(formatUserError('Request failed (HTTP 500).'), /internal error/i);
  assert.match(formatUserError('Continuous Export preflight failed (HTTP 502)'), /invalid response/i);

  // Item 6: isNetworkError flag, error.reason, bare Network error, and leading Error: prefixes.
  assert.match(formatUserError({isNetworkError: true, message: 'connect ECONNREFUSED'}), /Could not reach the ComfyUI server/i);
  assert.match(formatUserError({reason: 'HTTP 503'}), /temporarily unavailable|busy/i);
  assert.match(formatUserError('Network error'), /Could not reach the ComfyUI server/i);
  assert.match(formatUserError('Network error (ECONNREFUSED)'), /Could not reach the ComfyUI server/i);
  assert.match(formatUserError('Error: HTTP 500'), /internal error/i);
  assert.doesNotMatch(formatUserError('Error: HTTP 500'), /Error:|HTTP 500|\b500\b/i);
  assert.match(formatUserError('Error: Server error 502'), /invalid response/i);
});

function stripInlineComment(line) {
  let quote = null;
  for (let i = 0; i < line.length; i += 1) {
    const ch = line[i];
    if (quote) {
      if (ch === '\\') { i += 1; continue; }
      if (ch === quote) quote = null;
      continue;
    }
    if (ch === '\'' || ch === '"' || ch === '`') {
      quote = ch;
    } else if (ch === '/' && line[i + 1] === '/') {
      return line.slice(0, i);
    }
  }
  return line;
}

function stripInterpolations(str) {
  let out = '';
  let i = 0;
  while (i < str.length) {
    if (str[i] === '$' && str[i + 1] === '{') {
      let depth = 1;
      i += 2;
      while (i < str.length && depth > 0) {
        if (str[i] === '{') depth += 1;
        else if (str[i] === '}') depth -= 1;
        i += 1;
      }
      out += ' ';
    } else {
      out += str[i];
      i += 1;
    }
  }
  return out;
}

test('targeted UI modules contain no banned internal jargon or raw schema labels', () => {
  const banned = [
    /Structured JSON/i,
    /GPU\s+(?:Audio\s+)?VAE\s+flatten/i,
    /FLF2VA \+ cached RefMods/,
    /FLF2VA Insert/,
    /Latent Insert/,
    /Keep RefMods on FLF/,
    /Still REF2VA/,
    /Convert from REF2VA/,
    /\bRef2VA\b/,
    /\bRefMods?\b/,
    /raw saved segment latents/i,
    /continuous latent master/i,
    /via ComfyUI VAE/i,
    /re-encodes latents via VAE/i,
    /_overlap\.mp4/,
    /output\/h3_datasets/,
    /Hardlink \(fast/,
    /carried_from \/ context frames/,
    /AI Backend & Settings/,
    /OpenAI-compatible API endpoint/,
    /HTTP API endpoint/,
    /\bBake edits\b/i,
    /\bBaking edits\b/i,
    /\bEdit Chunk\b/i,
    /\bAI Edit Words\b/i,
  ];
  const bannedTransportJargon = [
    /requires a live Studio backend/,
    /\bendpoint is unavailable\b/i,
  ];
  const files = [
    'h3c_copy.mjs',
    'h3c_dataset_export_dialog.mjs',
    'h3c_timeline_editor.mjs',
    'h3c_expanded_timeline.mjs',
    'h3c_timeline_face.mjs',
    'h3c_timeline_model.mjs',
    'h3c_chain_settings.mjs',
    'h3c_dialogue.mjs',
    'h3c_prompt_form.mjs',
    'h3c_prompt_presets.mjs',
    'h3c_patch_inspector.mjs',
    'h3c_camera_picker.mjs',
    'h3c_studio.mjs',
    'h3c_bridges.mjs',
    'h3c_batch_client.mjs',
    'h3c_scene_map_editor.mjs',
    'h3c_timeline.js',
    'h3c_audio_windows.mjs',
    'h3c_reference_switches.mjs',
    'h3c_reference_replacements.mjs',
    'h3c_history.mjs',
    'h3c_transport.mjs',
    'h3c_transcript_panel.mjs',
  ];
  for (const file of files) {
    const codeOnly = readWeb(file)
      .split('\n')
      .filter((line) => !/^\s*(?:\/\/|\/\*|\*)/.test(line))
      .map(stripInlineComment)
      .join('\n')
      // Preserve the exact H3 engine mode map key used by H3_MODE_LABELS / describeH3Mode.
      .replaceAll("'FLF2VA + RefMods'", "''");
    for (const pattern of banned) {
      assert.doesNotMatch(codeOnly, pattern, `${file} must not contain banned user-facing term ${pattern}`);
    }
    if (file !== 'h3c_copy.mjs') {
      for (const pattern of bannedTransportJargon) {
        assert.doesNotMatch(codeOnly, pattern, `${file} must not contain banned transport jargon ${pattern}`);
      }
    }
  }
});

test('covered frontend modules do not expose user-facing box_id or from_box_id strings', () => {
  const files = [
    'h3c_expanded_timeline.mjs',
    'h3c_bridges.mjs',
    'h3c_timeline_editor.mjs',
    'h3c_chain_settings.mjs',
    'h3c_timeline_model.mjs',
    'h3c_dialogue.mjs',
    'h3c_studio.mjs',
    'h3c_timeline.js',
    'h3c_audio_windows.mjs',
    'h3c_reference_switches.mjs',
    'h3c_reference_replacements.mjs',
    'h3c_history.mjs',
  ];
  const stringLiteralRx = /(['"`])((?:\\.|(?!\1)[^\\])*)\1/g;
  const boxIdRx = /\b(?:from_)?box_id\b/;
  const allowedProtocolTokens = new Set(['box_id', 'from_box_id', 'before_box_id', 'after_box_id']);
  const violations = [];
  for (const file of files) {
    const lines = readWeb(file).split('\n');
    lines.forEach((rawLine, idx) => {
      const trimmed = rawLine.trim();
      if (trimmed.startsWith('//') || trimmed.startsWith('*') || trimmed.startsWith('/*')) return;
      const codeLine = stripInlineComment(rawLine);
      for (const match of codeLine.matchAll(stringLiteralRx)) {
        const quote = match[1];
        const rawContent = match[2];
        const content = quote === '`' ? stripInterpolations(rawContent) : rawContent;
        if (!boxIdRx.test(content)) continue;
        if (allowedProtocolTokens.has(content.trim())) continue;
        violations.push(`${file}:${idx + 1}: ${rawContent}`);
      }
    });
  }
  assert.deepEqual(violations, [], `Found user-facing box_id strings:\n${violations.join('\n')}`);
});

test('targeted timeline, bridge, audio, picture, check, take, and render modules have no user-facing Box wording', () => {
  const files = [
    'h3c_timeline_model.mjs',
    'h3c_timeline_editor.mjs',
    'h3c_expanded_timeline.mjs',
    'h3c_studio.mjs',
    'h3c_bridges.mjs',
    'h3c_chain_settings.mjs',
    'h3c_dialogue.mjs',
    'h3c_audio_windows.mjs',
    'h3c_audio_lanes.mjs',
    'h3c_pictures.mjs',
    'h3c_check.mjs',
    'h3c_takes.mjs',
    'h3c_render_watch.mjs',
    'h3c_timeline.js',
    'h3c_timeline_face.mjs',
  ];

  // Match string literals containing standalone word Box/box/Boxes/boxes (stripping ${...} code expressions).
  const stringLiteralRx = /(['"`])((?:\\.|(?!\1)[^\\])*)\1/g;
  const boxWordRx = /(?<![a-zA-Z0-9_-])[Bb]ox(?:es)?(?![a-zA-Z0-9_-])/;
  // Exact internal protocol/DOM/CSS/key tokens that are not user-facing copy.
  const allowedTechnicalTokens = new Set([
    'box',
    'boxes',
    'box-audio-windows-1',
    'box-bound',
    'border-box',
    'content-box',
    'checkbox',
    'combobox',
    'listbox',
    'textbox',
  ]);

  const violations = [];
  for (const file of files) {
    const lines = readWeb(file).split('\n');
    lines.forEach((rawLine, idx) => {
      const trimmed = rawLine.trim();
      if (trimmed.startsWith('//') || trimmed.startsWith('*') || trimmed.startsWith('/*')) return;
      if (/\bbox-(?:sizing|shadow)\b|\bcontent-box\b|\bborder-box\b/.test(trimmed)) return;
      const codeLine = stripInlineComment(rawLine);
      for (const match of codeLine.matchAll(stringLiteralRx)) {
        const quote = match[1];
        const rawContent = match[2];
        const content = quote === '`' ? stripInterpolations(rawContent) : rawContent;
        if (!boxWordRx.test(content)) continue;
        if (allowedTechnicalTokens.has(content.trim())) continue;
        if (/^box\s*$|^box:|^\{"boxes":\[/.test(content.trim())) continue;
        // Geometric Change/Keep bounding boxes drawn on Stage are literal rectangles, not timeline clips.
        if (/\b(?:bounding|visual)\s+box(?:es)?\b|Draw boxes on Stage|^Boxes\s*\(\s*\)$|^(?:Jump to f\s+and select|Remove)\s+box\s+#$/.test(content.trim())) continue;
        violations.push(`${file}:${idx + 1}: ${rawContent}`);
      }
    });
  }
  assert.deepEqual(violations, [], `Found user-facing Box/box wording:\n${violations.join('\n')}`);
});

test('PromptPresetsBar and BulkInspector use unified Moodboard copy with no leftover Preset or Look labels', () => {
  const banned = [
    /Save Look from Clip/,
    /Moodboard \/ preset name/,
    /Visual look \/ Moodboards/,
    /Loading presets/,
    /No matching presets/,
    /Search presets/,
    /Preset scope/,
    /Preset category/,
    /Preset description/,
    /Delete workspace preset/,
    /Enter a preset name/,
    /Could not load workspace presets/,
    /Could not save prompt preset/,
    /Could not delete prompt preset/,
    /look fields to this clip/,
  ];
  for (const file of ['h3c_prompt_presets_bar.mjs', 'h3c_bulk_inspector.mjs']) {
    const codeOnly = readWeb(file)
      .split('\n')
      .filter((line) => !/^\s*(?:\/\/|\/\*|\*)/.test(line))
      .map(stripInlineComment)
      .join('\n');
    for (const pattern of banned) {
      assert.doesNotMatch(codeOnly, pattern, `${file} must not contain legacy label ${pattern}`);
    }
  }
});
