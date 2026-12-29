import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {installDom} from './fake_dom.mjs';
import {ensureThemeStyle, THEME_STYLE_ID, THEME_CSS} from '../../web/h3c_theme.mjs';
import {ChainSettings} from '../../web/h3c_chain_settings.mjs';
import {DialoguePanel} from '../../web/h3c_dialogue.mjs';
import {DatasetExportDialog} from '../../web/h3c_dataset_export_dialog.mjs';

const ROOT = fileURLToPath(new URL('../..', import.meta.url));
const WEB_DIR = path.join(ROOT, 'web');
const readWeb = (file) => fs.readFileSync(path.join(WEB_DIR, file), 'utf8');

function resetHead() {
  installDom();
  if (document.head) document.head.innerHTML = '';
}

test('ensureThemeStyle injects #h3c-theme-style idempotently with :root tokens and shared dialog/control classes', () => {
  resetHead();
  ensureThemeStyle();
  ensureThemeStyle();

  const styles = document.head.childNodes.filter((n) => n.id === THEME_STYLE_ID);
  assert.equal(styles.length, 1);

  const css = styles[0].textContent;
  assert.equal(css, THEME_CSS);

  // Hoisted :root tokens
  const rootMatch = /:root\s*\{([^}]+)\}/.exec(css);
  assert.ok(rootMatch, 'Expected :root token block in THEME_CSS');
  const rootBlock = rootMatch[1];
  for (const token of [
    '--h3c-bg',
    '--h3c-surface',
    '--h3c-surface-low',
    '--h3c-surface-recessed',
    '--h3c-border',
    '--h3c-border-strong',
    '--h3c-border-control',
    '--h3c-state-active-border',
    '--h3c-dialog-radius',
    '--h3c-dialog-shadow',
    '--h3c-backdrop',
    '--h3c-backdrop-blur',
    '--h3c-text',
    '--h3c-text-strong',
    '--h3c-text-muted',
    '--h3c-text-subtle',
    '--h3c-icon-muted',
    '--h3b-bg',
    '--h3b-line',
    '--h3b-hover',
    '--h3b-text',
    '--h3b-muted',
    '--h3b-accent',
    '--h3b-accent-line',
    '--h3b-accent-hover',
    '--h3b-pressed',
    '--h3c-focus-color',
    '--h3c-target-min',
    '--h3c-target-coarse',
    '--h3c-target-gap',
  ]) {
    assert.ok(rootBlock.includes(`${token}:`), `Missing :root token ${token}`);
  }

  // color-scheme: dark is scoped to Studio/dialog roots, NOT :root or body
  assert.doesNotMatch(rootBlock, /color-scheme\s*:/);
  assert.doesNotMatch(css, /(?:^|\n)\s*body\s*\{[^}]*color-scheme\s*:\s*dark/);
  assert.match(css, /\.h3cx-studio[\s\S]*color-scheme:\s*dark;/);
  assert.match(css, /\.h3cx-studio[\s\S]*accent-color:\s*var\(--h3b-accent\);/);

  // Shared dialog shell and form control classes
  for (const cls of [
    '.h3c-dialog[open]',
    '.h3c-dialog::backdrop',
    '.h3c-dialog-head',
    '.h3c-dialog-title',
    '.h3c-dialog-subtitle',
    '.h3c-dialog-close',
    '.h3c-dialog-body',
    '.h3c-dialog-foot',
    '.h3c-select',
    '.h3c-input',
    '.h3c-btn',
    '.h3c-btn-primary',
    '.h3c-target-24',
    '.h3c-checkbox-target',
  ]) {
    assert.ok(css.includes(cls), `Missing shared class ${cls}`);
  }
});

test('DialoguePanel and DatasetExportDialog use unique STYLE_IDs and both inject #h3c-theme-style', () => {
  resetHead();
  const baseCreate = document.createElement;
  document.createElement = (tag) => {
    const node = baseCreate(tag);
    node.showModal ??= function () { this.open = true; this.setAttribute('open', ''); };
    node.close ??= function () { this.open = false; this.removeAttribute('open'); };
    node.querySelectorAll ??= () => [];
    node.querySelector ??= () => null;
    node.style.setProperty ??= (k, v) => { node.style[k] = v; };
    node.style.removeProperty ??= (k) => { delete node.style[k]; };
    return node;
  };
  document.body = document.createElement('body');
  document.documentElement = document.createElement('html');

  // Load DialoguePanel first (historically caused STYLE_ID = 'h3cd-style' collision)
  new DialoguePanel({
    state: {boxes: []},
    host: {connected: () => ({audios: []})},
    commit() {},
  });
  assert.ok(document.getElementById('h3cd-style'), 'DialoguePanel should inject #h3cd-style');
  assert.ok(document.getElementById(THEME_STYLE_ID), 'DialoguePanel should inject #h3c-theme-style');

  // Opening DatasetExportDialog afterwards must still inject its own stylesheet
  const dlg = new DatasetExportDialog();
  dlg.open({onExport: async () => ({ok: true})});
  assert.ok(document.getElementById('h3c-dataset-export-dialog-style'), 'DatasetExportDialog should inject #h3c-dataset-export-dialog-style');
  dlg.close();
});

test('ChainSettings selects carry h3ct-select dark-theme class', () => {
  installDom();
  const panel = new ChainSettings({
    state: {version: 1, prompt: '', boxes: []},
    host: {connected: () => ({images: [], audios: [], videos: [], video_audios: []})},
    commit() {},
  });
  assert.ok(panel.guideInput.classList.contains('h3ct-select'), 'guideInput should have h3ct-select class');
  assert.ok(panel.audioContinuationInput.classList.contains('h3ct-select'), 'audioContinuationInput should have h3ct-select class');
});

test('all six modal modules call ensureThemeStyle() and consume shared surface, radius, and backdrop tokens', () => {
  const modalFiles = [
    'h3c_dataset_export_dialog.mjs',
    'h3c_library_manager.mjs',
    'h3c_batch_render.mjs',
    'h3c_studio.mjs',
    'h3c_reference_replacements.mjs',
    'h3c_camera_picker.mjs',
  ];
  for (const file of modalFiles) {
    const src = readWeb(file);
    assert.match(src, /ensureThemeStyle\(\)/, `${file} must call ensureThemeStyle()`);
    assert.match(src, /var\(--h3c-surface/, `${file} must use --h3c-surface`);
    assert.match(src, /var\(--h3c-dialog-radius/, `${file} must use --h3c-dialog-radius`);
    assert.match(src, /var\(--h3c-backdrop\b/, `${file} must use --h3c-backdrop`);
    assert.match(src, /var\(--h3c-backdrop-blur/, `${file} must use --h3c-backdrop-blur`);
  }
});

test('no hardcoded blue accent-color hex literals remain across web/', () => {
  const blueHexes = ['#3d6bb8', '#4d88ff', '#4d8eff', '#5283d6', '#5b8fe8', '#6ea5ff', '#729cdd', '#8fbcff'];
  const files = fs.readdirSync(WEB_DIR).filter((f) => /\.m?js$/.test(f));
  const violations = [];
  for (const file of files) {
    const src = readWeb(file);
    for (const m of src.matchAll(/accent-color\s*:\s*([^;}\n]+)/gi)) {
      const val = m[1].trim().toLowerCase();
      if (blueHexes.some((hex) => val.includes(hex))) {
        violations.push(`${file}: accent-color: ${m[1].trim()}`);
      }
    }
  }
  assert.deepEqual(violations, [], `Found hardcoded blue accent-color values:\n${violations.join('\n')}`);
});
