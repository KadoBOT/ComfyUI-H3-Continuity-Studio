import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const readRepoFile = (relPath) => fs.readFileSync(path.join(ROOT, relPath), 'utf8');

const STUDIO_UI_GUIDES = [
  'guide/getting-started/first-sequence.md',
  'guide/getting-started/studio-tour.md',
  'guide/build/timeline.md',
  'guide/build/prompts.md',
  'guide/build/video-editing.md',
  'guide/continuity/visual-memory.md',
  'guide/continuity/training-and-weights.md',
];

const TAB_INVENTORY_GUIDES = [
  'guide/getting-started/studio-tour.md',
  'guide/build/timeline.md',
];

const escapeRegExp = (str) => str.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

/**
 * Extracts the live Clip Inspector tab labels from web/h3c_timeline_editor.mjs.
 * Matches: for (const [key, label] of [['prompt', 'Clip'], ['box', 'Continuity'], ...])
 */
function extractLiveClipInspectorTabs(editorSource) {
  const match = editorSource.match(
    /for\s*\(\s*const\s*\[\s*key\s*,\s*label\s*\]\s+of\s+(\[[\s\S]*?\])\s*\)/,
  );
  assert.ok(match, 'Could not find Clip Inspector tab array in web/h3c_timeline_editor.mjs');
  const labels = [];
  for (const pair of match[1].matchAll(/\[\s*['"]([^'"]+)['"]\s*,\s*['"]([^'"]+)['"]\s*\]/g)) {
    labels.push(pair[2]);
  }
  return labels;
}

/**
 * Extracts live Bulk Inspector ATTRIBUTE_GROUPS labels keyed by id from web/h3c_bulk_inspector.mjs.
 */
function extractBulkInspectorAttributeGroups(bulkSource) {
  const match = bulkSource.match(/export\s+const\s+ATTRIBUTE_GROUPS\s*=\s*\[([\s\S]*?)\];/);
  assert.ok(match, 'Could not find ATTRIBUTE_GROUPS in web/h3c_bulk_inspector.mjs');
  const groups = new Map();
  for (const entry of match[1].matchAll(/\{\s*id:\s*['"]([^'"]+)['"]\s*,\s*label:\s*['"]([^'"]+)['"]\s*\}/g)) {
    groups.set(entry[1], entry[2]);
  }
  return groups;
}

/**
 * Extracts live continuity weight friendly names from web/h3c_continuity_weights.mjs.
 */
function extractContinuityWeightFriendlyNames(weightsSource) {
  const match = weightsSource.match(/const\s+FRIENDLY_NAMES\s*=\s*Object\.freeze\(\{([\s\S]*?)\}\);/);
  assert.ok(match, 'Could not find FRIENDLY_NAMES in web/h3c_continuity_weights.mjs');
  const names = new Map();
  for (const entry of match[1].matchAll(/\[\s*([A-Z0-9_]+)\s*\]\s*:\s*['"]([^'"]+)['"]/g)) {
    names.set(entry[1], entry[2]);
  }
  return names;
}

/**
 * Extracts shortcut key arrays for a command id from web/h3c_shortcuts_modal.mjs.
 */
function extractCommandShortcuts(shortcutsSource, commandId) {
  const idPattern = new RegExp(
    `id:\\s*['"]${escapeRegExp(commandId)}['"][\\s\\S]*?shortcuts:\\s*(\\[[\\s\\S]*?\\])\\s*,`,
  );
  const match = shortcutsSource.match(idPattern);
  assert.ok(match, `Could not find shortcuts for command "${commandId}" in web/h3c_shortcuts_modal.mjs`);
  const combos = [];
  for (const comboMatch of match[1].matchAll(/\[([^\]]+)\]/g)) {
    const keys = [...comboMatch[1].matchAll(/['"]([^'"]+)['"]/g)].map((m) => m[1]);
    if (keys.length) combos.push(keys);
  }
  return combos;
}

function hasFormattedUiLabel(content, label) {
  const pattern = new RegExp(`(?:\\*\\*|\`)${escapeRegExp(label)}(?:\\*\\*|\`)`);
  return pattern.test(content);
}

function hasShortcutDocumentation(content, keys) {
  if (keys.length === 1) {
    const key = escapeRegExp(keys[0]);
    const pattern = new RegExp(`(?:\\+\\+${key}\\+\\+|\`${key}\`)`, 'i');
    return pattern.test(content);
  }
  const lowerKbd = keys.map((k) => escapeRegExp(k.toLowerCase())).join('\\+');
  const proseParts = keys.map((k) => {
    if (k.toLowerCase() === 'ctrl') return '(?:Ctrl(?:\\s*\\/\\s*Cmd)?)';
    return escapeRegExp(k);
  });
  const proseCombo = proseParts.join('\\s*\\+\\s*');
  const pattern = new RegExp(`(?:\\+\\+${lowerKbd}\\+\\+|\\b${proseCombo}\\b)`, 'i');
  return pattern.test(content);
}

// Scoped legacy Clip Inspector tab and storage patterns.
// Intentionally preserves Patch Inspector tab names (`Edit | Settings | Takes`,
// `patch's **Settings** tab`, `under **Settings**`, `in **Settings**` within patch sections)
// and `Sections` sub-tab references (`Each shot card on **Shots**`).
const LEGACY_PATTERNS = [
  {
    name: 'legacy Write Clip Inspector tab',
    regex: /\*\*Write\*\*\s+tab\b|The Write tab\b|top of \*\*Write\*\*/i,
  },
  {
    name: 'legacy Prompt Clip Inspector tab',
    regex: /\|\s*\*\*Prompt\*\*\s*\||\*\*Prompt(?:\*\*\s+tab|\s+tab\*\*)|\[!\[Prompt tab\]/i,
  },
  {
    name: 'legacy Shots Clip Inspector tab',
    regex: /\*\*Shots\s*\/\s*Still shots\*\*|\*\*Shots(?:\*\*\s+tab|\s+tab\*\*)|under \*\*Shots\*\*/i,
  },
  {
    name: 'legacy Settings Clip Inspector tab',
    regex: /\|\s*\*\*Settings\*\*\s*\||\*\*Settings\s+tab\b|\[!\[Settings tab\]|\b(?:its|clip's)\s+\*\*Settings\*\*(?:\s+tab)?\b|\*\*Settings\s*(?:→|->)\s*(?:Join|Bridge|Visual memory)\b|edit \*\*Frames\*\* in \*\*Settings\*\*/i,
  },
  {
    name: 'legacy h3c_projects/<project_id>/ storage path',
    regex: /h3c_projects\/<project_id>\//i,
  },
  {
    name: 'legacy Shared LoRAs Bulk Inspector label',
    regex: /\bShared\s+LoRAs\b/i,
  },
];

function findLegacyDocViolations(relPath, content) {
  const violations = [];
  const lines = content.split('\n');
  lines.forEach((line, idx) => {
    for (const {name, regex} of LEGACY_PATTERNS) {
      if (regex.test(line)) {
        violations.push(`${relPath}:${idx + 1} (${name}): ${line.trim()}`);
      }
    }
  });
  return violations;
}

test('Studio tour and Timeline guides document all live Clip Inspector tabs from h3c_timeline_editor.mjs', () => {
  const editorSource = readRepoFile('web/h3c_timeline_editor.mjs');
  const liveTabs = extractLiveClipInspectorTabs(editorSource);
  assert.equal(liveTabs.length, 4, `Expected 4 Clip Inspector tabs, got ${JSON.stringify(liveTabs)}`);

  for (const relPath of TAB_INVENTORY_GUIDES) {
    const content = readRepoFile(relPath);
    for (const label of liveTabs) {
      const pattern = new RegExp(`\\*\\*${label.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}(?:\\*\\*|\\s+tab\\b)`);
      assert.match(
        content,
        pattern,
        `${relPath} must document live Clip Inspector tab "${label}" from web/h3c_timeline_editor.mjs`,
      );
    }
  }
});

test('Studio UI guides contain no legacy Clip Inspector tab names or legacy project storage paths', () => {
  const violations = [];
  for (const relPath of STUDIO_UI_GUIDES) {
    violations.push(...findLegacyDocViolations(relPath, readRepoFile(relPath)));
  }
  assert.deepEqual(
    violations,
    [],
    `Found outdated Clip Inspector tab or storage references in Studio guides:\n${violations.join('\n')}`,
  );
});

test('doc-lint helper rejects legacy Clip Inspector references while allowing Patch Inspector Settings', () => {
  const badSamples = [
    'Open the Right Inspector **Write** tab.',
    'Review or edit its prompt in the **Prompt** tab on the right.',
    '[![Prompt tab](../assets/screens/clip-prompt.png)](../assets/screens/clip-prompt.png)',
    '| **Settings** | Length, Seed, Join |',
    'In its **Settings** tab, leave the join on **Continue**.',
    'Open **Settings → Visual memory** in the clip.',
    'Edit **Frames** in **Settings**.',
    'Use **Shots / Still shots** for frame guides.',
    'Saved under `user/__system/h3c_projects/<project_id>/`.',
  ];
  for (const sample of badSamples) {
    assert.ok(
      findLegacyDocViolations('synthetic.md', sample).length > 0,
      `Expected doc-lint to reject legacy reference: ${sample}`,
    );
  }

  const allowedPatchInspectorSamples = [
    'switches to the tabbed **Patch Inspector** (`Edit | Settings | Takes`)',
    'In the patch\'s **Settings** tab, tick this option.',
    'Under the patch\'s **Settings** tab:',
    'adjust **After this patch**, **Soundtrack**, and **Edge blend** under **Settings**',
    'Each shot card on **Shots** includes a compact **Camera** summary bar',
  ];
  for (const sample of allowedPatchInspectorSamples) {
    assert.deepEqual(
      findLegacyDocViolations('synthetic.md', sample),
      [],
      `Expected doc-lint to allow Patch Inspector / Sections reference: ${sample}`,
    );
  }
});

test('Studio tour documents live Bulk Inspector labels and continuity weight labels', () => {
  const bulkSource = readRepoFile('web/h3c_bulk_inspector.mjs');
  const weightsSource = readRepoFile('web/h3c_continuity_weights.mjs');
  const tourContent = readRepoFile('guide/getting-started/studio-tour.md');

  const attrGroups = extractBulkInspectorAttributeGroups(bulkSource);
  const requiredBulkLabels = [
    attrGroups.get('lora_overrides'),
    attrGroups.get('retime'),
  ];
  assert.deepEqual(requiredBulkLabels, ['Clip LoRAs', 'Speed & reverse']);

  for (const label of requiredBulkLabels) {
    assert.ok(
      hasFormattedUiLabel(tourContent, label),
      `guide/getting-started/studio-tour.md must document live Bulk Inspector label "${label}" from web/h3c_bulk_inspector.mjs`,
    );
  }

  const friendlyNames = extractContinuityWeightFriendlyNames(weightsSource);
  const seamAdapterLabel = friendlyNames.get('SEAM_ADAPTER_FILENAME');
  assert.equal(seamAdapterLabel, 'Seam adapter');
  assert.ok(
    hasFormattedUiLabel(tourContent, seamAdapterLabel),
    `guide/getting-started/studio-tour.md must document continuity weight "${seamAdapterLabel}" from web/h3c_continuity_weights.mjs`,
  );
});

test('Video editing guide documents core disable and Copy/Paste Attributes shortcuts from h3c_shortcuts_modal.mjs', () => {
  const shortcutsSource = readRepoFile('web/h3c_shortcuts_modal.mjs');
  const editingContent = readRepoFile('guide/build/video-editing.md');

  for (const commandId of ['toggle-disable', 'copy-attributes', 'paste-attributes']) {
    const combos = extractCommandShortcuts(shortcutsSource, commandId);
    assert.ok(combos.length > 0, `Expected at least one shortcut for ${commandId}`);
    for (const keys of combos) {
      assert.ok(
        hasShortcutDocumentation(editingContent, keys),
        `guide/build/video-editing.md must document shortcut ${keys.join('+')} (${commandId}) from web/h3c_shortcuts_modal.mjs`,
      );
    }
  }
});

test('doc-lint helpers handle Shared LoRAs, UI labels, and shortcuts without false positives', () => {
  const badSharedLoraSamples = [
    'inspect **Shared LoRAs** in the Bulk Inspector',
    'Open **Bulk Inspector → Shared LoRAs** to check badges.',
    'The Shared LoRAs panel lists overrides.',
  ];
  for (const sample of badSharedLoraSamples) {
    assert.ok(
      findLegacyDocViolations('synthetic.md', sample).length > 0,
      `Expected doc-lint to reject legacy Shared LoRAs reference: ${sample}`,
    );
  }

  const allowedSharedLoraSamples = [
    'Click **Add shared LoRA** to replace mixed selections.',
    'Displays inline badges on uniform shared LoRA rows.',
    'Manage **Clip LoRAs** across selected clips.',
  ];
  for (const sample of allowedSharedLoraSamples) {
    assert.deepEqual(
      findLegacyDocViolations('synthetic.md', sample),
      [],
      `Expected doc-lint to allow singular shared LoRA / Clip LoRAs copy: ${sample}`,
    );
  }

  assert.equal(hasFormattedUiLabel('Manage **Clip LoRAs** here.', 'Clip LoRAs'), true);
  assert.equal(hasFormattedUiLabel('Includes `Seam adapter` chips.', 'Seam adapter'), true);
  assert.equal(hasFormattedUiLabel('Mentions seam adapter in lowercase prose.', 'Seam adapter'), false);
  assert.equal(hasFormattedUiLabel('Unformatted Speed & reverse prose.', 'Speed & reverse'), false);

  assert.equal(hasShortcutDocumentation('| ++d++ | Disable clip |', ['D']), true);
  assert.equal(hasShortcutDocumentation('Press `D` to toggle disable.', ['D']), true);
  assert.equal(hasShortcutDocumentation('Delete the selected clip in 3D view.', ['D']), false);

  assert.equal(hasShortcutDocumentation('| ++ctrl+shift+c++ / ++ctrl+shift+v++ | Copy/Paste |', ['Ctrl', 'Shift', 'C']), true);
  assert.equal(hasShortcutDocumentation('| ++ctrl+shift+c++ / ++ctrl+shift+v++ | Copy/Paste |', ['Ctrl', 'Shift', 'V']), true);
  assert.equal(hasShortcutDocumentation('Use Ctrl/Cmd+Shift+C and Ctrl/Cmd+Shift+V.', ['Ctrl', 'Shift', 'C']), true);
  assert.equal(hasShortcutDocumentation('Use Ctrl/Cmd+Shift+C and Ctrl/Cmd+Shift+V.', ['Ctrl', 'Shift', 'V']), true);
  assert.equal(hasShortcutDocumentation('Use Ctrl+C and Ctrl+V or ++ctrl+shift+z++.', ['Ctrl', 'Shift', 'C']), false);
  assert.equal(hasShortcutDocumentation('Use Ctrl+C and Ctrl+V or ++ctrl+shift+z++.', ['Ctrl', 'Shift', 'V']), false);
});
