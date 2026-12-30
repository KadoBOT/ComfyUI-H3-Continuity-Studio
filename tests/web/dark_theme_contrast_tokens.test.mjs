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

function readRepo(relPath) {
  return readFileSync(resolve(ROOT, relPath), 'utf8');
}

test('web/h3c_studio.mjs declares shared dark-theme contrast tokens on :root, .h3cx-studio', () => {
  const css = readWeb('h3c_studio.mjs');
  const match = /:root,\s*\.h3cx-studio\s*\{([^}]+)\}/.exec(css);
  assert.ok(match, 'Expected :root, .h3cx-studio token declaration block in web/h3c_studio.mjs');
  const block = match[1];
  assert.match(block, /--h3c-text-muted\s*:\s*#9ca5b5/i);
  assert.match(block, /--h3c-text-subtle\s*:\s*#8e98ab/i);
  assert.match(block, /--h3c-icon-muted\s*:\s*#8892a4/i);
  assert.match(block, /--h3c-border-control\s*:\s*#6b768c/i);
  assert.match(block, /--h3c-state-active-border\s*:\s*#5b84c9/i);
});

test('web/h3c_theme.mjs and guide/assets/wizard/wizard.css declare shared non-text contrast tokens', () => {
  const themeCss = readWeb('h3c_theme.mjs');
  const rootMatch = /:root\s*\{([^}]+)\}/.exec(themeCss);
  assert.ok(rootMatch, 'Expected :root token block in web/h3c_theme.mjs');
  assert.match(rootMatch[1], /--h3c-border-control\s*:\s*#6b768c/i);
  assert.match(rootMatch[1], /--h3c-state-active-border\s*:\s*#5b84c9/i);

  const wizardCss = readRepo('guide/assets/wizard/wizard.css');
  const lightMatch = /#h3-wizard-root\s*\{([^}]+)\}/.exec(wizardCss);
  assert.ok(lightMatch, 'Expected light theme #h3-wizard-root block in guide/assets/wizard/wizard.css');
  assert.match(lightMatch[1], /--h3w-border-control\s*:\s*#6e7a8e/i);

  const slateMatch = /\[data-md-color-scheme="slate"\]\s*#h3-wizard-root\s*\{([^}]+)\}/.exec(wizardCss);
  assert.ok(slateMatch, 'Expected slate theme #h3-wizard-root block in guide/assets/wizard/wizard.css');
  assert.match(slateMatch[1], /--h3w-border-control\s*:\s*#6e7c96/i);
});

test('shared non-text contrast tokens satisfy WCAG 2.2 SC 1.4.11 (>= 3.0:1) against adjacent surfaces', () => {
  const borderControl = '#6b768c';
  for (const bg of ['#1d2027', '#1a1c22', '#171a21', '#161922', '#161920', '#14161a', '#12151b', '#111318', '#0f1219']) {
    const ratio = contrastRatio(borderControl, bg);
    assert.ok(ratio >= 3.0, `--h3c-border-control (${borderControl}) on ${bg} must be >= 3.0:1, got ${ratio.toFixed(2)}`);
  }

  const activeBorder = '#5b84c9';
  for (const bg of ['#1d2027', '#2a303b', '#2a3a55', '#14161b', '#1a1e27', '#161920']) {
    const ratio = contrastRatio(activeBorder, bg);
    assert.ok(ratio >= 3.0, `--h3c-state-active-border (${activeBorder}) on ${bg} must be >= 3.0:1, got ${ratio.toFixed(2)}`);
  }

  const wizardLightBorder = '#6e7a8e';
  for (const bg of ['#ffffff', '#f6f7fa', '#edf0f5']) {
    const ratio = contrastRatio(wizardLightBorder, bg);
    assert.ok(ratio >= 3.0, `Light --h3w-border-control (${wizardLightBorder}) on ${bg} must be >= 3.0:1, got ${ratio.toFixed(2)}`);
  }

  const wizardSlateBorder = '#6e7c96';
  for (const bg of ['#11141a', '#171b23', '#1e232e']) {
    const ratio = contrastRatio(wizardSlateBorder, bg);
    assert.ok(ratio >= 3.0, `Slate --h3w-border-control (${wizardSlateBorder}) on ${bg} must be >= 3.0:1, got ${ratio.toFixed(2)}`);
  }
});

test('forced-colors: active maps non-text contrast border tokens to system colors in theme and studio CSS', () => {
  const themeCss = readWeb('h3c_theme.mjs');
  const themeForced = /@media\s*\(forced-colors:\s*active\)\s*\{[\s\S]*?:root\s*\{([^}]+)\}/.exec(themeCss);
  assert.ok(themeForced, 'Expected @media (forced-colors: active) :root override in web/h3c_theme.mjs');
  assert.match(themeForced[1], /--h3c-border-control\s*:\s*ButtonBorder/i);
  assert.match(themeForced[1], /--h3c-state-active-border\s*:\s*Highlight/i);
  assert.match(themeForced[1], /--h3c-forced-active-bg\s*:\s*Highlight/i);
  assert.match(themeForced[1], /--h3c-forced-active-text\s*:\s*HighlightText/i);
  assert.match(themeForced[1], /--h3c-forced-graphic\s*:\s*CanvasText/i);
  assert.match(themeForced[1], /--h3c-forced-border\s*:\s*ButtonBorder/i);

  const studioCss = readWeb('h3c_studio.mjs');
  const studioForced = /@media\s*\(forced-colors:\s*active\)\s*\{:root,\s*\.h3cx-studio\s*\{([^}]+)\}/.exec(studioCss);
  assert.ok(studioForced, 'Expected @media (forced-colors: active) :root, .h3cx-studio override in web/h3c_studio.mjs');
  assert.match(studioForced[1], /--h3c-border-control\s*:\s*ButtonBorder/i);
  assert.match(studioForced[1], /--h3c-state-active-border\s*:\s*Highlight/i);

  const transportCss = readWeb('h3c_transport.mjs');
  assert.match(
    transportCss,
    /\.h3c-transport\s+\.h3c-meter-clip\s*\{[^}]*border\s*:\s*1px\s+solid\s+var\(--h3c-border-control\s*,\s*#6b768c\)/i,
  );
  assert.ok(
    contrastRatio('#6b768c', '#1b2029') >= 3.5 && contrastRatio('#6b768c', '#111318') >= 3.5,
    '.h3c-meter-clip border token must achieve >= 3.5:1 against #1b2029 and #111318',
  );
  const [, transportForced = ''] = transportCss.split('@media (forced-colors: active)');
  assert.ok(transportForced, 'Expected @media (forced-colors: active) block in web/h3c_transport.mjs');
  assert.match(transportForced, /\.h3c-meter-track\s*\{[^}]*border\s*:\s*1px\s+solid\s+var\(--h3c-forced-graphic\s*,\s*CanvasText\)/i);
  assert.match(transportForced, /\.h3c-meter-peak-bar\s*\{[^}]*forced-color-adjust\s*:\s*none/i);
  assert.match(transportForced, /\.h3c-meter-rms-bar\s*\{[^}]*forced-color-adjust\s*:\s*none/i);
  assert.match(transportForced, /\.h3c-meter-hold\s*\{[^}]*background\s*:\s*var\(--h3c-forced-graphic\s*,\s*CanvasText\)/i);
  assert.match(transportForced, /\.h3c-meter-clip\.is-clipped[\s\S]*?border\s*:\s*2px\s+solid\s+var\(--h3c-state-active-border\s*,\s*Highlight\)/i);

  const timelineCss = readWeb('h3c_timeline_editor.mjs');
  assert.match(
    timelineCss,
    /\.h3ct-marker-pop-swatch::before\s*\{[^}]*forced-color-adjust\s*:\s*none/i,
  );
  const [, timelineForced = ''] = timelineCss.split('@media (forced-colors: active)');
  assert.ok(timelineForced, 'Expected @media (forced-colors: active) block in web/h3c_timeline_editor.mjs');
  assert.match(timelineForced, /\.h3ct-marker-pop-swatch\[aria-pressed="true"\]\s*\{[^}]*border\s*:\s*2px\s+solid\s+var\(--h3c-state-active-border\s*,\s*Highlight\)/i);

  const wizardCss = readRepo('guide/assets/wizard/wizard.css');
  const [, wizardForced = ''] = wizardCss.split('@media (forced-colors: active)');
  assert.ok(wizardForced, 'Expected @media (forced-colors: active) block in guide/assets/wizard/wizard.css');
  for (const selector of [
    '.h3w-tab[aria-selected="true"]',
    '.h3w-chip[aria-pressed="true"]',
    '.h3w-step-btn[aria-current="step"]',
    '.h3w-choice[aria-pressed="true"]',
    '.h3w-item-row[aria-current="true"]',
    '.h3w-table tr.is-highlighted td',
    '#h3-wizard-root .h3w-table tr.is-highlighted :is(a, a:visited, a:hover, a:focus-visible, .h3w-muted, .h3w-badge)',
  ]) {
    assert.ok(wizardForced.includes(selector), `wizard.css forced-colors block missing ${selector}`);
  }
  assert.match(wizardForced, /border-color\s*:\s*ButtonBorder/i);
  assert.match(wizardForced, /Highlight/);
  assert.match(wizardForced, /HighlightText/);
});

test('Studio and Feature Wizard inputs and active toggles consume non-text contrast tokens with fallbacks', () => {
  const theme = readWeb('h3c_theme.mjs');
  assert.match(
    theme,
    /\.h3c-select,\s*\.h3c-input\s*\{[^}]*border\s*:\s*1px\s+solid\s+var\(--h3c-border-control\s*,\s*#6b768c\)/i,
  );

  const timeline = readWeb('h3c_timeline_editor.mjs');
  assert.match(
    timeline,
    /\.h3ct-text\s*\{[^}]*border\s*:\s*1px\s+solid\s+var\(--h3c-border-control\s*,\s*#6b768c\)/i,
  );
  assert.match(
    timeline,
    /\.h3ct-select,\s*\.h3ct-number,\s*\.h3ct-note\s*\{[^}]*border\s*:\s*1px\s+solid\s+var\(--h3c-border-control\s*,\s*#6b768c\)/i,
  );
  assert.match(
    timeline,
    /\.h3ct-prompt-tabs\s+\.h3ct-prompt-mode\s+\.h3ci-button\[aria-pressed="true"\][\s\S]*?border-color\s*:\s*var\(--h3c-state-active-border\s*,\s*#5b84c9\)/i,
  );

  const studio = readWeb('h3c_studio.mjs');
  assert.match(
    studio,
    /\.h3cx-studio\s+\.h3ci-button:not\(\[role=tab\]\):has\(>\.h3ci-sr\):not\(\[aria-pressed=true\]\):not\(\[aria-expanded=true\]\):hover:not\(:disabled\)\{[^}]*border-color\s*:\s*transparent/i,
  );
  assert.match(
    studio,
    /\.h3cx-studio\s+\.h3ci-button:not\(\[role=tab\]\):has\(>\.h3ci-sr\):is\(\[aria-pressed=true\],\[aria-expanded=true\]\)\{[^}]*border-color\s*:\s*var\(--h3c-state-active-border\s*,\s*#5b84c9\)/i,
  );
  assert.match(
    studio,
    /\.h3cx-story-section\s+\.h3cx-inputs>:is\(select,input\[type="text"\],input\[type="password"\],input\[type="number"\]\)\{[^}]*border\s*:\s*1px\s+solid\s+var\(--h3c-border-control\s*,\s*#6b768c\)/i,
  );
  assert.match(
    studio,
    /\.h3cx-beat-card\s+textarea\{[^}]*border\s*:\s*1px\s+solid\s+var\(--h3c-border-control\s*,\s*#6b768c\)/i,
  );
  assert.match(
    studio,
    /\.h3cx-story-pane>\.h3cs-library\s+select\{[^}]*border\s*:\s*1px\s+solid\s+var\(--h3c-border-control\s*,\s*#6b768c\)/i,
  );
  assert.match(
    studio,
    /\.h3cx-export-field\s+select,\s*\.h3cx-export-field\s+input\s*\{[^}]*border\s*:\s*1px\s+solid\s+var\(--h3c-border-control\s*,\s*#6b768c\)/i,
  );
  assert.match(
    studio,
    /\.h3cx-field\s+textarea,\s*\.h3cx-field\s+select,\s*\.h3cx-field\s+input\[type="number"\],\s*\.h3cx-field\s+input\[type="text"\],\s*\.h3cx-field\s+input\[type="password"\]\s*\{[^}]*border\s*:\s*1px\s+solid\s+var\(--h3c-border-control\s*,\s*#6b768c\)/i,
  );

  const transport = readWeb('h3c_transport.mjs');
  assert.match(
    transport,
    /\.h3c-transport\s+\.h3c-tr-rate\s*\{[^}]*border\s*:\s*1px\s+solid\s+var\(--h3c-border-control\s*,\s*#6b768c\)/i,
  );
  assert.match(
    transport,
    /\.h3c-transport\s+\.h3c-tr-rate:hover:not\(:disabled\)\s*\{[^}]*border-color\s*:\s*var\(--h3c-state-active-border\s*,\s*#5b84c9\)/i,
  );

  const expanded = readWeb('h3c_expanded_timeline.mjs');
  assert.match(
    expanded,
    /\.h3cet-root\s+\.h3cet-prompt-mode\s*\{[^}]*border\s*:\s*1px\s+solid\s+var\(--h3c-border-control\s*,\s*#6b768c\)/i,
  );

  const wizard = readRepo('guide/assets/wizard/wizard.css');
  assert.match(
    wizard,
    /\.h3w-input,\s*\.h3w-select\s*\{[^}]*border\s*:\s*1px\s+solid\s+var\(--h3w-border-control(?:\s*,\s*#6e7a8e)?\)/i,
  );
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
