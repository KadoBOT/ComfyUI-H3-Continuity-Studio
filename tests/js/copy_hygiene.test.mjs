import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

import {
  BRIDGE_COPY,
  CHECKPOINT_DIFF_COPY,
  CLIP_RETIME_COPY,
  CONTINUITY_PROMPT_COPY,
  CONTINUITY_SHEET_COPY,
  CONTINUOUS_EXPORT_COPY,
  CUTAWAY_ASSISTANT_COPY,
  SEAM_METRIC_COPY,
  formatPromptPreview,
} from '../../web/h3c_copy.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
import { buildClipIndexEntries } from '../../web/h3c_timeline_index.mjs';
import { ContinuousExportClient } from '../../web/h3c_continuous_export_client.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const WEB_DIR = path.join(ROOT, 'web');

// Documented allowlist for non-user-facing technical tokens or intentional error-sanitization matchers.
const ALLOWED_RAW_BOX_ID_LITERALS = new Set([
  'box_id',
  'from_box_id',
  'before_box_id',
  'after_box_id',
  'target_box_id',
  'source_box_id',
  'anchor_box_id',
  'data-box-id',
]);

// Files that intentionally contain schema/protocol literals or sanitizers rather than user-facing UI strings.
const FORBIDDEN_JARGON_FILE_ALLOWLIST = new Map();

// Forbidden internal model/backend jargon tokens that must never appear in user-facing UI strings.
// Domain-truth audio loudness terms such as LUFS and dBTP are intentionally permitted.
const FORBIDDEN_UI_JARGON = [
  { id: 'CFG=1', pattern: /\bCFG\s*=\s*1\b/i },
  { id: 'CUSUM', pattern: /\bCUSUM\b/ },
  { id: 'ΔLuma', pattern: /ΔLuma/ },
  { id: 'FFmpeg atempo', pattern: /\bFFmpeg\s+atempo\b|\batempo\b/i },
  { id: 'CPU stack rebuild', pattern: /\bCPU\s+stack\s+rebuild\b/i },
  { id: 'ComfyUI VAE', pattern: /\bComfyUI\s+VAE\b/i },
  { id: 'latent master', pattern: /\blatent\s+master\b/i },
];

const REGEX_PRECEDING_KEYWORDS = new Set([
  'return',
  'throw',
  'case',
  'delete',
  'void',
  'typeof',
  'yield',
  'await',
  'in',
  'instanceof',
  'of',
  'new',
  'else',
  'do',
]);

const CONTROL_PAREN_KEYWORDS = new Set(['if', 'while', 'for', 'with']);

function stripCommentsAndStringsForScan(source) {
  // Single-pass lexical scanner extracting string/template literals from non-comment code,
  // tracking line numbers across newlines, scanning nested ${...} expressions, and skipping regex literals.
  const literals = [];
  const len = source.length;
  let i = 0;
  let line = 1;

  function canStartRegex(prevToken) {
    return (
      prevToken === 'start' ||
      prevToken === 'punct' ||
      prevToken === 'regex_keyword' ||
      prevToken === 'control_rparen'
    );
  }

  function scanQuotedString(quote) {
    const startLine = line;
    i += 1; // skip opening quote
    let staticText = '';
    let rawContent = '';
    while (i < len) {
      const c = source[i];
      if (c === '\\') {
        const next = i + 1 < len ? source[i + 1] : '';
        rawContent += c + next;
        staticText += c + next;
        if (next === '\n') line += 1;
        i += next ? 2 : 1;
        continue;
      }
      if (c === quote) {
        i += 1;
        break;
      }
      if (c === '\n') {
        line += 1;
        i += 1;
        break;
      }
      rawContent += c;
      staticText += c;
      i += 1;
    }
    literals.push({ line: startLine, quote, staticText, rawContent });
  }

  function scanTemplateLiteral() {
    const startLine = line;
    i += 1; // skip opening backtick
    let staticText = '';
    let rawContent = '';
    while (i < len) {
      const c = source[i];
      if (c === '\\') {
        const next = i + 1 < len ? source[i + 1] : '';
        rawContent += c + next;
        staticText += c + next;
        if (next === '\n') line += 1;
        i += next ? 2 : 1;
        continue;
      }
      if (c === '$' && source[i + 1] === '{') {
        const exprStart = i;
        i += 2; // skip ${
        scanCode(true);
        rawContent += source.slice(exprStart, i);
        staticText += ' ';
        continue;
      }
      if (c === '`') {
        i += 1;
        break;
      }
      if (c === '\n') line += 1;
      rawContent += c;
      staticText += c;
      i += 1;
    }
    literals.push({ line: startLine, quote: '`', staticText, rawContent });
  }

  function trySkipRegexLiteral() {
    let j = i + 1; // after opening /
    let inCharClass = false;
    while (j < len) {
      const c = source[j];
      if (c === '\n' || c === '\r') return false;
      if (c === '\\') {
        if (j + 1 >= len || source[j + 1] === '\n' || source[j + 1] === '\r') return false;
        j += 2;
        continue;
      }
      if (inCharClass) {
        if (c === ']') inCharClass = false;
        j += 1;
        continue;
      }
      if (c === '[') {
        inCharClass = true;
        j += 1;
        continue;
      }
      if (c === '/') {
        j += 1;
        while (j < len && /[a-zA-Z]/.test(source[j])) j += 1;
        i = j;
        return true;
      }
      j += 1;
    }
    return false;
  }

  function scanCode(stopAtCloseBrace) {
    let prevToken = 'start';
    let prevWord = '';
    let braceDepth = 0;
    const parenStack = [];

    while (i < len) {
      const ch = source[i];

      if (ch === '\n') {
        line += 1;
        i += 1;
        continue;
      }
      if (ch === ' ' || ch === '\t' || ch === '\r' || ch === '\f' || ch === '\v') {
        i += 1;
        continue;
      }

      // Line comment
      if (ch === '/' && source[i + 1] === '/') {
        i += 2;
        while (i < len && source[i] !== '\n') i += 1;
        continue;
      }

      // Block comment
      if (ch === '/' && source[i + 1] === '*') {
        i += 2;
        while (i < len) {
          if (source[i] === '*' && source[i + 1] === '/') {
            i += 2;
            break;
          }
          if (source[i] === '\n') line += 1;
          i += 1;
        }
        continue;
      }

      // String & template literals
      if (ch === '\'' || ch === '"') {
        scanQuotedString(ch);
        prevToken = 'string';
        prevWord = '';
        continue;
      }
      if (ch === '`') {
        scanTemplateLiteral();
        prevToken = 'string';
        prevWord = '';
        continue;
      }

      // Regex literal vs division operator
      if (ch === '/') {
        if (canStartRegex(prevToken) && trySkipRegexLiteral()) {
          prevToken = 'regex';
          prevWord = '';
          continue;
        }
        i += 1;
        prevToken = 'punct';
        prevWord = '';
        continue;
      }

      // Braces (for nested ${...} expressions)
      if (ch === '{') {
        if (stopAtCloseBrace) braceDepth += 1;
        i += 1;
        prevToken = 'punct';
        prevWord = '';
        continue;
      }
      if (ch === '}') {
        i += 1;
        if (stopAtCloseBrace) {
          if (braceDepth === 0) return;
          braceDepth -= 1;
        }
        prevToken = 'punct';
        prevWord = '';
        continue;
      }

      // Parentheses (track if/while/for/with for control_rparen)
      if (ch === '(') {
        parenStack.push(CONTROL_PAREN_KEYWORDS.has(prevWord));
        i += 1;
        prevToken = 'punct';
        prevWord = '';
        continue;
      }
      if (ch === ')') {
        const isControl = parenStack.pop() === true;
        i += 1;
        prevToken = isControl ? 'control_rparen' : 'rparen';
        prevWord = '';
        continue;
      }
      if (ch === ']') {
        i += 1;
        prevToken = 'rbracket';
        prevWord = '';
        continue;
      }
      if (ch === '.') {
        i += 1;
        prevToken = 'dot';
        prevWord = '';
        continue;
      }

      // Identifiers & keywords
      if (/[A-Za-z_$]/.test(ch)) {
        const start = i;
        i += 1;
        while (i < len && /[A-Za-z0-9_$]/.test(source[i])) i += 1;
        const word = source.slice(start, i);
        prevWord = word;
        prevToken = prevToken !== 'dot' && REGEX_PRECEDING_KEYWORDS.has(word) ? 'regex_keyword' : 'ident';
        continue;
      }

      // Numbers
      if (/[0-9]/.test(ch)) {
        i += 1;
        while (i < len && /[0-9A-Za-z_.]/.test(source[i])) i += 1;
        prevToken = 'number';
        prevWord = '';
        continue;
      }

      // Postfix ++ / --
      if ((ch === '+' && source[i + 1] === '+') || (ch === '-' && source[i + 1] === '-')) {
        i += 2;
        prevToken = 'postfix';
        prevWord = '';
        continue;
      }

      i += 1;
      prevToken = 'punct';
      prevWord = '';
    }
  }

  scanCode(false);
  return literals;
}

export function scanSourceForForbiddenJargon(fileName, source) {
  const violations = [];
  const fileAllow = FORBIDDEN_JARGON_FILE_ALLOWLIST.get(fileName) ?? new Set();
  const literals = stripCommentsAndStringsForScan(source);

  for (const lit of literals) {
    for (const rule of FORBIDDEN_UI_JARGON) {
      if (fileAllow.has(rule.id)) continue;
      if (rule.pattern.test(lit.staticText)) {
        violations.push(`${fileName}:${lit.line} [${rule.id}]: ${lit.rawContent}`);
      }
    }
    if (!fileAllow.has('box_id')) {
      const trimmedStatic = lit.staticText.trim();
      if (/\b(?:from_)?box_id\b/.test(trimmedStatic) && !ALLOWED_RAW_BOX_ID_LITERALS.has(trimmedStatic)) {
        violations.push(`${fileName}:${lit.line} [box_id]: ${lit.rawContent}`);
      }
      if (lit.quote === '`' && /\$\{[^}]*\bbox_id\b[^}]*\}/.test(lit.rawContent)) {
        // Flag template literals that interpolate box_id directly into visible text (not URLs/query strings/DOM selectors).
        const looksLikeUrlOrSelector = /^(?:\/h3c\/|\?|#|\[data-)|[?&][^=]*box_id=/.test(lit.rawContent.trim());
        if (!looksLikeUrlOrSelector) {
          violations.push(`${fileName}:${lit.line} [interpolated box_id]: ${lit.rawContent}`);
        }
      }
    }
  }
  return violations;
}

test('formatPromptPreview strips internal prompt_spec headers, empty Shot markers, and N/A soundscape boilerplate', () => {
  assert.equal(formatPromptPreview(null), '');
  assert.equal(formatPromptPreview(''), '');
  assert.equal(formatPromptPreview('   '), '');

  // Reproduces v310_edit_index_prefix_repro.log empty structured clip output (multi-line & single-line)
  const emptyCompiled = 'integrated_multimodal_description:\n[Shot 1]\n\noverall_soundscape:\nN/A\n\nnon_diegetic_music:\nN/A';
  assert.equal(formatPromptPreview(emptyCompiled), '');
  assert.equal(
    formatPromptPreview('integrated_multimodal_description: [Shot 1] overall_soundscape: N/A non_diegetic_music: N/A'),
    '',
  );

  // Structured compiled prompt with prose
  const richCompiled = [
    'subject_definitions:',
    '<Subject 1> is Mara; reference: @image1',
    '',
    'summary:',
    '[Action] Mara enters the rain-soaked courtyard.',
    '',
    'detailed_description:',
    '[Shot 1] Wide shot. Mara walks across the stone courtyard.',
    '[Shot 2] At 00:02.000, she pauses beside the lantern.',
    '',
    'overall_soundscape:',
    'N/A',
    '',
    'non_diegetic_music:',
    'N/A',
  ].join('\n');
  assert.equal(
    formatPromptPreview(richCompiled),
    'Wide shot. Mara walks across the stone courtyard. At 00:02.000, she pauses beside the lantern.',
  );

  // Structured prompt_spec object input
  const specObj = {
    version: 1,
    shots: [
      {
        composition: { shot_size: 'Medium close-up' },
        subject_state: { summary: 'Mara looks over her shoulder' },
        action_chain: { primary_action: 'She pulls her collar up against the wind' },
      },
    ],
    overall_soundscape: 'N/A',
    non_diegetic_music: 'N/A',
  };
  assert.equal(
    formatPromptPreview(specObj),
    'Medium close-up. Mara looks over her shoulder. She pulls her collar up against the wind.',
  );

  // Empty prompt_spec object returns empty string
  assert.equal(formatPromptPreview({ version: 1, shots: [{}], overall_soundscape: 'N/A', non_diegetic_music: 'N/A' }), '');

  // Plain raw prompt string passes through cleanly (including prose containing "summary:")
  assert.equal(
    formatPromptPreview('  Wide shot of @hero   walking in the rain  '),
    'Wide shot of @hero walking in the rain',
  );
  assert.equal(
    formatPromptPreview('Mission summary: rescue the pilot'),
    'Mission summary: rescue the pilot',
  );
  assert.equal(
    formatPromptPreview('Detective reads the summary: suspect fled north toward the docks.'),
    'Detective reads the summary: suspect fled north toward the docks.',
  );
  assert.equal(
    formatPromptPreview('Mission summary: rescue the pilot\nShe reads the summary: all clear.'),
    'Mission summary: rescue the pilot She reads the summary: all clear.',
  );
  assert.equal(
    formatPromptPreview('summary: Mara walks across the courtyard.'),
    'Mara walks across the courtyard.',
  );

  // Dialogue speaker falls back to dlg.identity when dlg.speaker is absent
  assert.equal(
    formatPromptPreview({
      version: 1,
      shots: [{ dialogue: [{ identity: 'Mara', text: 'Stay close.' }] }],
    }),
    'Mara: "Stay close."',
  );

  // Optional maxLength truncation
  assert.equal(formatPromptPreview('A very long cinematic shot description', { maxLength: 16 }), 'A very long cin…');
});

test('buildClipIndexEntries returns clean shot prose in promptPreview for structured clips while preserving mentions and search', () => {
  const raw = {
    version: 1,
    boxes: [
      {
        id: 'b_structured',
        frames: 81,
        prompt: '',
        prompt_spec: {
          version: 1,
          shots: [
            {
              composition: { shot_size: 'Wide shot' },
              subject_state: { summary: '@hero walks through the neon alley with @image1' },
              action_chain: { primary_action: 'She opens her umbrella' },
            },
          ],
          overall_soundscape: '',
          non_diegetic_music: '',
        },
      },
      {
        id: 'b_empty_structured',
        frames: 81,
        prompt: '',
        prompt_spec: {
          version: 1,
          shots: [{}],
          overall_soundscape: '',
          non_diegetic_music: '',
        },
      },
    ],
  };
  const state = model.parseState(JSON.stringify(raw));
  const entries = buildClipIndexEntries(state);
  assert.equal(entries.length, 2);

  assert.doesNotMatch(entries[0].promptPreview, /integrated_multimodal_description:/i);
  assert.doesNotMatch(entries[0].promptPreview, /overall_soundscape:/i);
  assert.doesNotMatch(entries[0].promptPreview, /non_diegetic_music:/i);
  assert.doesNotMatch(entries[0].promptPreview, /\bN\/A\b/);
  assert.match(entries[0].promptPreview, /Wide shot/);
  assert.match(entries[0].promptPreview, /@hero walks through the neon alley/);
  assert.ok(entries[0].mentions.includes('@hero'));
  assert.ok(entries[0].mentions.includes('@image1'));
  assert.ok(entries[0].searchText.includes('@hero'));

  assert.equal(entries[1].promptPreview, 'Empty prompt');
});

test('ContinuousExportClient uses CONTINUOUS_EXPORT_COPY queuing and running notices', () => {
  const client = new ContinuousExportClient();
  const gen = client.beginQueuing('p-1');
  assert.equal(client.notice, CONTINUOUS_EXPORT_COPY.queuedNotice);
  assert.doesNotMatch(client.notice, /ComfyUI VAE|latent master/i);

  assert.equal(client.markRunning('p-1', gen), true);
  assert.equal(client.notice, CONTINUOUS_EXPORT_COPY.exportingNotice);
  assert.doesNotMatch(client.notice, /ComfyUI VAE|latent master/i);
  client.dispose();
});

test('centralized copy dictionaries use plain creator language and omit raw box_id', () => {
  assert.equal(CHECKPOINT_DIFF_COPY.clipTitle({ status: 'removed', snapshot_index: 2, box_id: 'box_99' }), 'Snapshot clip #3');
  assert.equal(
    CHECKPOINT_DIFF_COPY.clipTitle({ status: 'reordered', current_index: 0, snapshot_index: 3, box_id: 'box_99' }),
    'Clip #1 (was #4)',
  );
  assert.equal(CHECKPOINT_DIFF_COPY.clipTitle({ status: 'modified', current_index: 1, snapshot_index: 1, box_id: 'box_99' }), 'Clip #2');

  const allCopyStrings = [
    BRIDGE_COPY.motionBlurTooltip,
    BRIDGE_COPY.inspectSeamTooltip,
    CUTAWAY_ASSISTANT_COPY.promptLabel,
    CUTAWAY_ASSISTANT_COPY.negationTip,
    CUTAWAY_ASSISTANT_COPY.positiveDescriptionHint,
    CONTINUITY_SHEET_COPY.matrixTabTooltip,
    CONTINUITY_SHEET_COPY.matrixSubtitle,
    CONTINUITY_SHEET_COPY.driftOnsetKpiLabel,
    CONTINUITY_SHEET_COPY.driftOnsetBadge(3),
    CONTINUITY_SHEET_COPY.driftScoreColumnLabel,
    CONTINUITY_SHEET_COPY.driftOnsetStatus,
    CLIP_RETIME_COPY.reverseTooltip,
    CLIP_RETIME_COPY.preservePitchTooltip,
    SEAM_METRIC_COPY.brightnessShiftLabel,
    SEAM_METRIC_COPY.meanBrightnessShiftLabel,
    CONTINUITY_PROMPT_COPY.entranceCueTitle('Mara'),
    CONTINUITY_PROMPT_COPY.insertEyelineTitle,
    CONTINUITY_PROMPT_COPY.anchorRationale('scene', 1),
    CONTINUITY_PROMPT_COPY.unsolicitedScreenFxMessage('grain', 'film_grain'),
  ];
  for (const text of allCopyStrings) {
    for (const rule of FORBIDDEN_UI_JARGON) {
      assert.doesNotMatch(text, rule.pattern, `Shared copy must not contain ${rule.id}: ${text}`);
    }
  }
});

test('all web/h3c_*.m?js modules contain zero forbidden internal jargon in user-facing strings', () => {
  const files = fs.readdirSync(WEB_DIR).filter((name) => /^h3c_.*\.m?js$/.test(name)).sort();
  assert.ok(files.length > 10, 'Expected web/h3c_*.m?js modules to scan');
  assert.ok(files.includes('h3c_timeline.js'), 'Expected web/h3c_timeline.js entrypoint to be scanned');
  assert.ok(files.includes('h3c_story.js'), 'Expected web/h3c_story.js entrypoint to be scanned');
  assert.ok(files.includes('h3c_scene_map.js'), 'Expected web/h3c_scene_map.js entrypoint to be scanned');

  const allViolations = [];
  for (const file of files) {
    const source = fs.readFileSync(path.join(WEB_DIR, file), 'utf8');
    allViolations.push(...scanSourceForForbiddenJargon(file, source));
  }
  assert.deepEqual(
    allViolations,
    [],
    `Found forbidden technical jargon in user-facing UI strings:\n${allViolations.join('\n')}`,
  );
});

test('jargon scanner catches newly injected forbidden tokens while permitting LUFS/dBTP domain terms', () => {
  const badSample = [
    "const a = 'Cutaway Prompt (CFG=1 Positive Prose)';",
    "const b = 'CUSUM Drift Onset';",
    "const c = 'Mean ΔLuma';",
    "const d = 'Keep original audio pitch with FFmpeg atempo';",
    "const e = 'non-destructive CPU stack rebuild';",
    "const f = 'Exporting continuous latent master via ComfyUI VAE';",
    'const g = `Clip #${n} (${clip.box_id})`;',
  ].join('\n');
  const violations = scanSourceForForbiddenJargon('h3c_synthetic_test.mjs', badSample);
  assert.ok(violations.some((v) => v.includes('[CFG=1]')));
  assert.ok(violations.some((v) => v.includes('[CUSUM]')));
  assert.ok(violations.some((v) => v.includes('[ΔLuma]')));
  assert.ok(violations.some((v) => v.includes('[FFmpeg atempo]')));
  assert.ok(violations.some((v) => v.includes('[CPU stack rebuild]')));
  assert.ok(violations.some((v) => v.includes('[ComfyUI VAE]')));
  assert.ok(violations.some((v) => v.includes('[latent master]')));
  assert.ok(violations.some((v) => v.includes('[interpolated box_id]')));

  // Multi-line template literals, nested ${...} strings, and apostrophes inside regex literals.
  const trickySample = [
    "const re = /don't/i;",
    'const multi = `First line',
    'Second line with CUSUM metric',
    "Third line ${cond ? 'CFG=1' : `nested ${flag ? 'ΔLuma' : 'ok'}`}`;",
  ].join('\n');
  const trickyViolations = scanSourceForForbiddenJargon('h3c_synthetic_tricky.mjs', trickySample);
  assert.ok(trickyViolations.some((v) => v.includes('[CUSUM]')), `Expected CUSUM in multi-line template: ${trickyViolations}`);
  assert.ok(trickyViolations.some((v) => v.includes('[CFG=1]')), `Expected CFG=1 in nested template expr: ${trickyViolations}`);
  assert.ok(trickyViolations.some((v) => v.includes('[ΔLuma]')), `Expected ΔLuma in nested template literal: ${trickyViolations}`);

  // Loudness domain standards LUFS and dBTP must remain allowed.
  const domainSample = "const loudness = 'Target -14 LUFS / -1.0 dBTP true peak';";
  assert.deepEqual(scanSourceForForbiddenJargon('h3c_synthetic_domain.mjs', domainSample), []);
});
