import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const ROOT = resolve(import.meta.dirname, '../..');

function readWeb(name) {
  return readFileSync(resolve(ROOT, 'web', name), 'utf8');
}

function hexToRgb(hex) {
  const clean = hex.replace('#', '');
  return [
    parseInt(clean.slice(0, 2), 16),
    parseInt(clean.slice(2, 4), 16),
    parseInt(clean.slice(4, 6), 16),
  ];
}

function relativeLuminance(hex) {
  const [r, g, b] = hexToRgb(hex).map((v) => {
    const s = v / 255;
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrastRatio(fg, bg) {
  const l1 = relativeLuminance(fg);
  const l2 = relativeLuminance(bg);
  return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
}

test('web/h3c_studio.mjs declares shared dark-theme contrast tokens on :root, .h3cx-studio', () => {
  const css = readWeb('h3c_studio.mjs');
  const match = /:root,\s*\.h3cx-studio\s*\{([^}]+)\}/.exec(css);
  assert.ok(match, 'Expected :root, .h3cx-studio token declaration block in web/h3c_studio.mjs');
  const block = match[1];
  assert.match(block, /--h3c-text-muted\s*:\s*#9ca5b5/i);
  assert.match(block, /--h3c-text-subtle\s*:\s*#8e98ab/i);
  assert.match(block, /--h3c-icon-muted\s*:\s*#8892a4/i);
});

test('shared contrast token hex values satisfy WCAG 2.2 AA across Studio dark surfaces', () => {
  const textMuted = '#9ca5b5';
  const textSubtle = '#8e98ab';
  const iconMuted = '#8892a4';

  for (const bg of ['#15171c', '#181b23', '#212329', '#252a33', '#293545']) {
    const ratio = contrastRatio(textMuted, bg);
    assert.ok(ratio >= 4.5, `--h3c-text-muted (${textMuted}) on ${bg} must be >= 4.5:1, got ${ratio.toFixed(2)}`);
  }

  for (const bg of ['#0c0f16', '#0f131a', '#15171c', '#181b23', '#212329', '#252a33']) {
    const ratio = contrastRatio(textSubtle, bg);
    assert.ok(ratio >= 4.5, `--h3c-text-subtle (${textSubtle}) on ${bg} must be >= 4.5:1, got ${ratio.toFixed(2)}`);
  }

  for (const bg of ['#15171c', '#181b23', '#1e222b', '#212329', '#252a33']) {
    const ratio = contrastRatio(iconMuted, bg);
    assert.ok(ratio >= 4.5, `--h3c-icon-muted (${iconMuted}) on ${bg} must be >= 4.5:1, got ${ratio.toFixed(2)}`);
  }

  assert.ok(contrastRatio('#e3edff', '#293545') >= 10.0, 'Selected empty tab caption must keep >= 10:1 contrast');
});

test('all 11 updated Studio selectors reference shared contrast tokens with verified hex fallbacks', () => {
  const promptForm = readWeb('h3c_prompt_form.mjs');
  assert.doesNotMatch(
    promptForm,
    /\.h3pf-tabs\s+\.empty\s*>\s*\.h3ci-caption\s*\{\s*opacity\s*:\s*\.6\s*\}/,
    'Empty prompt tab caption must not dim via opacity:.6',
  );
  assert.match(
    promptForm,
    /\.h3pf-tabs\s+\.empty:not\(\[aria-selected=true\]\)[^>]*>\s*\.h3ci-caption\s*\{[^}]*color\s*:\s*var\(--h3c-text-muted\s*,\s*#9ca5b5\)[^}]*opacity\s*:\s*1/i,
  );

  const expanded = readWeb('h3c_expanded_timeline.mjs');
  for (const [selector, token, hex] of [
    ['\\.h3cet-rail-sub', '--h3c-text-muted', '#9ca5b5'],
    ['\\.h3cet-thumb-empty', '--h3c-text-subtle', '#8e98ab'],
    ['\\.h3cet-p-preview\\.is-placeholder', '--h3c-text-subtle', '#8e98ab'],
    ['\\.h3cet-audio-empty', '--h3c-text-subtle', '#8e98ab'],
    ['\\.h3cet-empty-rail', '--h3c-text-subtle', '#8e98ab'],
    ['\\.h3cet-empty-lane-hint', '--h3c-text-subtle', '#8e98ab'],
    ['\\.h3cet-footer-hints', '--h3c-text-muted', '#9ca5b5'],
  ]) {
    const re = new RegExp(`${selector}\\s*\\{[^}]*color\\s*:\\s*var\\(${token}\\s*,\\s*${hex}\\)`, 'i');
    assert.match(expanded, re, `Expected ${selector} to use var(${token}, ${hex})`);
  }

  const takes = readWeb('h3c_takes.mjs');
  assert.match(
    takes,
    /\.h3ctk-star,\s*\.h3cx-studio\s+\.h3ctk-stars\s+\.h3ctk-star\s*\{[^}]*color\s*:\s*var\(--h3c-icon-muted\s*,\s*#8892a4\)/i,
  );
  assert.match(
    takes,
    /\.h3ctk-stars\s+\.h3ctk-star:hover\s*~\s*\.h3ctk-star,\s*\.h3cx-studio\s+\.h3ctk-stars\s+\.h3ctk-star:hover\s*~\s*\.h3ctk-star\s*\{[^}]*color\s*:\s*var\(--h3c-icon-muted\s*,\s*#8892a4\)/i,
  );
  assert.match(
    takes,
    /\.h3ctk-tag::placeholder\s*\{[^}]*color\s*:\s*var\(--h3c-text-muted\s*,\s*#9ca5b5\)[^}]*opacity\s*:\s*1/i,
  );

  const library = readWeb('h3c_library_manager.mjs');
  assert.match(
    library,
    /\.h3cl-pin\s*\{[^}]*color\s*:\s*var\(--h3c-icon-muted\s*,\s*#8892a4\)/i,
  );
});
