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
];

const TAB_INVENTORY_GUIDES = [
  'guide/getting-started/studio-tour.md',
  'guide/build/timeline.md',
];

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
