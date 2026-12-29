import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';

import {
  BRIDGE_MODE_LABELS,
  CAMERA_BADGE_LABELS,
  CONTINUOUS_EXPORT_COPY,
  DATASET_EXPORT_COPY,
  FLATTEN_COPY,
  FLATTEN_MODE_LABELS,
  FLF_REFMODS_COPY,
  H3_MODE_LABELS,
  PROMPT_MODE_LABELS,
  describeBridgeMode,
  describeH3Mode,
  formatCameraBadge,
  formatUserError,
  sanitizeUserCopy,
} from '../../web/h3c_copy.mjs?v=241e5d5ec826';
import {
  H3_MODE_LABELS as EDITOR_H3_MODE_LABELS,
  describeH3Mode as editorDescribeH3Mode,
} from '../../web/h3c_timeline_editor.mjs?v=a383fc93d025';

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
  assert.equal(PROMPT_MODE_LABELS.structured, 'Structured Prompt');
  assert.equal(FLATTEN_MODE_LABELS.instant, 'Instant flatten');
  assert.equal(FLATTEN_MODE_LABELS.gpu, 'Full GPU flatten');
  assert.doesNotMatch(FLF_REFMODS_COPY.label, /FLF2VA|RefMods/);
  assert.doesNotMatch(FLATTEN_COPY.legacyLayers, /VAE|latent/i);
  assert.doesNotMatch(FLATTEN_COPY.offGridPatch(1), /VAE|latent/i);
  assert.doesNotMatch(DATASET_EXPORT_COPY.continuationOnlyLabel, /carried_from/);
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

test('targeted UI modules contain no banned internal jargon or raw schema labels', () => {
  const banned = [
    /Structured JSON/i,
    /GPU\s+(?:Audio\s+)?VAE\s+flatten/i,
    /FLF2VA \+ cached RefMods/,
    /Still REF2VA/,
    /Convert from REF2VA/,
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
  ];
  const bannedTransportJargon = [
    /requires a live Studio backend/,
    /\bendpoint is unavailable\b/i,
  ];
  const files = [
    'h3c_copy.mjs',
    'h3c_dataset_export_dialog.mjs',
    'h3c_timeline_editor.mjs',
    'h3c_timeline_face.mjs',
    'h3c_prompt_form.mjs',
    'h3c_prompt_presets.mjs',
    'h3c_patch_inspector.mjs',
    'h3c_camera_picker.mjs',
    'h3c_studio.mjs',
    'h3c_bridges.mjs',
    'h3c_batch_client.mjs',
    'h3c_scene_map_editor.mjs',
  ];
  for (const file of files) {
    const codeOnly = readWeb(file)
      .split('\n')
      .filter((line) => !/^\s*(?:\/\/|\/\*|\*)/.test(line))
      .join('\n');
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

test('targeted timeline, bridge, audio, picture, check, take, and render modules have no user-facing Box wording', () => {
  const files = [
    'h3c_timeline_model.mjs',
    'h3c_bridges.mjs',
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
  const stripInterpolations = (str) => {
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
  };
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
      for (const match of rawLine.matchAll(stringLiteralRx)) {
        const quote = match[1];
        const rawContent = match[2];
        const content = quote === '`' ? stripInterpolations(rawContent) : rawContent;
        if (!boxWordRx.test(content)) continue;
        if (allowedTechnicalTokens.has(content.trim())) continue;
        if (/^box\s*$|^box:/.test(content.trim())) continue;
        violations.push(`${file}:${idx + 1}: ${rawContent}`);
      }
    });
  }
  assert.deepEqual(violations, [], `Found user-facing Box/box wording:\n${violations.join('\n')}`);
});
