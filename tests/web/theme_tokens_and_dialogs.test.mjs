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

test('Paste Attributes dialog uses shared .h3c-dialog shell classes and --h3c-* tokens with zero hardcoded hex colors', async () => {
  resetHead();
  const baseCreate = document.createElement;
  document.createElement = (tag) => {
    const node = baseCreate(tag);
    node.showModal ??= function () { this.open = true; this.setAttribute('open', ''); };
    node.close ??= function () { this.open = false; this.removeAttribute('open'); };
    node.focus ??= function () { document.activeElement = this; };
    node.querySelectorAll ??= () => [];
    node.querySelector ??= () => null;
    node.style.setProperty ??= (k, v) => { node.style[k] = v; };
    node.style.removeProperty ??= (k) => { delete node.style[k]; };
    return node;
  };
  document.body = document.createElement('body');
  document.documentElement = document.createElement('html');

  // Inspect .h3cb-paste-* rules in web/h3c_bulk_inspector.mjs for zero hardcoded hex literals
  const bulkSrc = readWeb('h3c_bulk_inspector.mjs');
  const pasteCssStart = bulkSrc.indexOf('.h3cb-paste-dialog');
  assert.ok(pasteCssStart > 0, 'Expected .h3cb-paste-dialog CSS block in h3c_bulk_inspector.mjs');
  const pasteCssEnd = bulkSrc.indexOf('`;', pasteCssStart);
  const pasteCss = bulkSrc.slice(pasteCssStart, pasteCssEnd);
  assert.doesNotMatch(pasteCss, /#[0-9a-fA-F]{3,8}\b/, 'Paste Attributes dialog CSS must not contain hardcoded hex colors');
  assert.match(pasteCss, /var\(--h3c-border\)/);
  assert.match(pasteCss, /var\(--h3c-surface-low\)/);
  assert.match(pasteCss, /var\(--h3c-bg\)/);
  assert.match(pasteCss, /var\(--h3c-text\)/);

  // Open dialog and verify shared .h3c-dialog shell classes
  const {openPasteAttributesDialog} = await import('../../web/h3c_bulk_inspector.mjs');
  const promise = openPasteAttributesDialog({
    clipboard: {sourceId: 'b1', sourceNumber: 1, frames: 73, exact: false, joinKind: 'cut', seed_mode: 'fixed', memory: 'off', flf_refmods: false, lora_overrides: []},
    targetCount: 2,
    mount: document.body,
  });
  const dialog = document.body.children.find((n) => n.tagName === 'DIALOG' && n.classList.contains('h3cb-paste-dialog'));
  assert.ok(dialog);
  assert.equal(dialog.classList.contains('h3c-dialog'), true);
  assert.equal(dialog.getAttribute('data-h3c-surface'), '');
  assert.ok(dialog.children.some((n) => n.classList?.contains('h3c-dialog-head')));
  assert.ok(dialog.children.some((n) => n.classList?.contains('h3c-dialog-body')));
  const foot = dialog.children.find((n) => n.classList?.contains('h3c-dialog-foot'));
  assert.ok(foot);
  const footBtns = foot.children.filter((n) => n.tagName === 'BUTTON');
  assert.equal(footBtns.length, 2);
  assert.equal(footBtns[0].classList.contains('h3c-btn'), true);
  assert.equal(footBtns[1].classList.contains('h3c-btn'), true);
  assert.equal(footBtns[1].classList.contains('h3c-btn-primary'), true);

  footBtns[0].click();
  const res = await promise;
  assert.equal(res.action, 'cancel');
});

function installDialogDom() {
  resetHead();
  const baseCreate = document.createElement;
  document.createElement = (tag) => {
    const node = baseCreate(tag);
    node.showModal ??= function () {
      this.open = true;
      this.setAttribute('open', '');
    };
    node.close ??= function () {
      if (!this.open) return;
      this.open = false;
      this.removeAttribute('open');
      this.dispatchEvent({type: 'close', target: this});
    };
    node.focus ??= function () { document.activeElement = this; };
    node.select ??= function () {};
    node.querySelector ??= () => null;
    node.querySelectorAll ??= () => [];
    node.getBoundingClientRect ??= () => ({width: 100, height: 32, left: 0, top: 0, right: 100, bottom: 32});
    node.contains ??= function (target) {
      if (target === this) return true;
      for (const child of this.children || []) {
        if (child === target || child.contains?.(target)) return true;
      }
      return false;
    };
    node.style.setProperty ??= (k, v) => { node.style[k] = v; };
    node.style.removeProperty ??= (k) => { delete node.style[k]; };
    return node;
  };
  document.body = document.createElement('body');
  document.documentElement = document.createElement('html');
}

function findDescendants(root, predicate, out = []) {
  for (const child of root?.children || []) {
    if (predicate(child)) out.push(child);
    findDescendants(child, predicate, out);
  }
  return out;
}

test('THEME_CSS defines semantic status tokens and scopes dark-mode + 24px checkbox rules to .h3c-dialog and [data-h3c-surface]', () => {
  const rootMatch = /:root\s*\{([^}]+)\}/.exec(THEME_CSS);
  assert.ok(rootMatch, 'Expected :root token block');
  const rootBlock = rootMatch[1];

  for (const token of [
    '--h3c-danger',
    '--h3c-danger-border',
    '--h3c-danger-hover',
    '--h3c-danger-hover-border',
    '--h3c-danger-surface',
    '--h3c-danger-surface-border',
    '--h3c-danger-text',
    '--h3c-warning-surface',
    '--h3c-warning-border',
    '--h3c-warning-text',
    '--h3c-warning-accent',
    '--h3c-success-surface',
    '--h3c-success-border',
    '--h3c-success-text',
  ]) {
    assert.ok(rootBlock.includes(`${token}:`), `Missing semantic status token ${token}`);
  }

  assert.ok(THEME_CSS.includes('.h3c-btn-danger'), 'Missing shared .h3c-btn-danger class');
  assert.match(THEME_CSS, /\.h3c-dialog[\s\S]*color-scheme:\s*dark;/);
  assert.match(THEME_CSS, /\[data-h3c-surface\][\s\S]*color-scheme:\s*dark;/);
  assert.match(THEME_CSS, /:is\(\.h3c-dialog,\s*\[data-h3c-surface\]\)\s+input\[type="checkbox"\]/);

  const [, forcedPart = ''] = THEME_CSS.split('@media (forced-colors: active)');
  assert.match(forcedPart, /:is\(\.h3c-dialog,\s*\[data-h3c-surface\]\)\s+input\[type="checkbox"\]/);
});

test('every <dialog> module in web/ imports ensureThemeStyle(), uses .h3c-dialog or shared shell tokens, and uses h3c_focus_trap.mjs', () => {
  const files = fs.readdirSync(WEB_DIR).filter((f) => /\.m?js$/.test(f)).sort();
  const dialogModules = [];

  for (const file of files) {
    const src = readWeb(file);
    const createsDialog = /createElement\([`"']dialog[`"']\)|\b(?:el|makeEl|element)\([`"']dialog[`"']/.test(src);
    const callsShowModal = /\.showModal\s*\(/.test(src);

    if (callsShowModal && file !== 'h3c_focus_trap.mjs') {
      assert.match(
        src,
        /h3c_focus_trap\.mjs/,
        `${file} calls showModal() without importing h3c_focus_trap.mjs`,
      );
    }

    if (!createsDialog) continue;
    dialogModules.push(file);

    assert.match(src, /h3c_theme\.mjs/, `${file} creates a <dialog> without importing h3c_theme.mjs`);
    assert.match(src, /ensureThemeStyle\s*\(/, `${file} creates a <dialog> without calling ensureThemeStyle()`);
    assert.match(
      src,
      /h3c_focus_trap\.mjs/,
      `${file} creates a <dialog> without importing h3c_focus_trap.mjs`,
    );
    const usesDialogShell = /\bh3c-dialog\b/.test(src)
      || (/var\(--h3c-surface/.test(src) && /var\(--h3c-dialog-radius/.test(src) && /var\(--h3c-backdrop\b/.test(src));
    assert.ok(
      usesDialogShell,
      `${file} creates a <dialog> without adopting .h3c-dialog or shared --h3c-* dialog shell tokens`,
    );
  }

  assert.ok(dialogModules.length >= 9, `Expected at least 9 <dialog> modules, found ${dialogModules.length}`);
});

test('migrated dialogs and five feature panels call ensureThemeStyle(), consume --h3c-*/--h3b-* tokens, and have zero hardcoded hex literals in CSS', () => {
  const migratedFiles = [
    'h3c_confirm_dialog.mjs',
    'h3c_still_batch.mjs',
    'h3c_cast.mjs',
    'h3c_visual_memory_diagrams.mjs',
    'h3c_reference_pictures.mjs',
    'h3c_compare_player.mjs',
    'h3c_reference_preparation.mjs',
  ];

  for (const file of migratedFiles) {
    const src = readWeb(file);
    assert.match(src, /ensureThemeStyle\s*\(/, `${file} must call ensureThemeStyle()`);
    assert.match(src, /var\(--h3c-/, `${file} must consume --h3c-* tokens`);
    if (file !== 'h3c_confirm_dialog.mjs') {
      assert.match(src, /var\(--h3b-/, `${file} must consume --h3b-* tokens`);
    }

    const cssBlocks = [...src.matchAll(/(?:const\s+[A-Z0-9_]*(?:CSS|STYLE_TEXT|STYLES)|\.textContent)\s*=\s*`([\s\S]*?)`/g)];
    assert.ok(cssBlocks.length >= 1, `Expected at least one CSS block in ${file}`);
    for (const match of cssBlocks) {
      const hexes = match[1].match(/#[0-9a-fA-F]{3,8}\b/g) || [];
      assert.deepEqual(
        hexes,
        [],
        `${file} stylesheet still contains hardcoded hex color literals: ${hexes.join(', ')}`,
      );
    }
  }
});

test('Confirm dialog injects #h3c-theme-style, captures opener focus before showModal(), and renders unified .h3c-dialog shell with plain .h3c-btn* footer buttons', async () => {
  installDialogDom();
  const baseCreate = document.createElement;
  document.createElement = (tag) => {
    const node = baseCreate(tag);
    if (String(tag).toLowerCase() === 'dialog') {
      // Simulate real browser showModal() shifting focus into the dialog before focusManager.activate()
      node.showModal = function () {
        this.open = true;
        this.setAttribute('open', '');
        const firstBtn = findDescendants(this, (n) => n.tagName === 'BUTTON')[0];
        if (firstBtn) document.activeElement = firstBtn;
      };
    }
    return node;
  };
  const opener = document.createElement('button');
  document.body.append(opener);
  opener.focus();

  const {openConfirmDialog} = await import('../../web/h3c_confirm_dialog.mjs');
  const pending = openConfirmDialog({
    title: 'Delete clip?',
    message: 'This action cannot be undone.',
    confirmLabel: 'Delete',
    danger: true,
    container: document.body,
  });

  assert.ok(document.getElementById(THEME_STYLE_ID), 'openConfirmDialog must inject #h3c-theme-style');
  const dialog = document.body.children.find((n) => n.tagName === 'DIALOG' && n.classList.contains('h3cx-confirm-dialog'));
  assert.ok(dialog);
  assert.equal(dialog.classList.contains('h3c-dialog'), true);
  assert.equal(dialog.getAttribute('data-h3c-surface'), '');

  const head = dialog.children.find((n) => n.classList?.contains('h3c-dialog-head'));
  const body = dialog.children.find((n) => n.classList?.contains('h3c-dialog-body'));
  const foot = dialog.children.find((n) => n.classList?.contains('h3c-dialog-foot'));
  assert.ok(head && body && foot, 'Confirm dialog must have .h3c-dialog-head, .h3c-dialog-body, and .h3c-dialog-foot');
  assert.equal(findDescendants(dialog, (n) => n.classList?.contains('h3c-dialog-close')).length, 1);

  const footBtns = foot.children.filter((n) => n.tagName === 'BUTTON');
  assert.equal(footBtns.length, 2);
  assert.equal(footBtns[0].classList.contains('h3c-btn'), true);
  assert.equal(footBtns[0].classList.contains('h3ct-button'), false, 'Confirm cancel button must not carry .h3ct-button');
  assert.equal(footBtns[1].classList.contains('h3c-btn'), true);
  assert.equal(footBtns[1].classList.contains('h3c-btn-danger'), true);
  assert.equal(footBtns[1].classList.contains('h3cx-confirm-danger'), true);
  assert.equal(footBtns[1].classList.contains('h3ct-button'), false, 'Confirm danger button must not carry .h3ct-button');
  assert.equal(footBtns[1].classList.contains('h3ct-primary'), false, 'Confirm button must not carry .h3ct-primary');

  footBtns[0].click();
  assert.equal(await pending, false);
  assert.equal(document.activeElement, opener, 'Confirm dialog must restore focus to opener captured before showModal()');
});

test('StillBatchControl dialog uses .h3c-dialog shell with single header close button, no redundant footer Close button, and plain .h3c-btn* footer buttons', async () => {
  installDialogDom();
  const {StillBatchControl} = await import('../../web/h3c_still_batch.mjs');
  const control = new StillBatchControl({
    state: {version: 1, boxes: [{id: 'b1', prompt: 'Opening shot', frames: 73}]},
    selected: 0,
    status: null,
    host: {
      connected: () => ({images: []}),
      context: () => 39,
      referenceContext: () => ({}),
    },
  });

  const dialog = control.dialog;
  assert.ok(dialog);
  assert.equal(dialog.classList.contains('h3c-dialog'), true);
  assert.equal(dialog.getAttribute('data-h3c-surface'), '');

  const closeBtns = findDescendants(dialog, (n) => n.classList?.contains('h3c-dialog-close'));
  assert.equal(closeBtns.length, 1, 'StillBatch dialog must have exactly one .h3c-dialog-close button');

  const foot = dialog.children.find((n) => n.classList?.contains('h3c-dialog-foot'));
  assert.ok(foot, 'StillBatch dialog must have .h3c-dialog-foot');
  const footBtns = findDescendants(foot, (n) => n.tagName === 'BUTTON');
  assert.equal(
    footBtns.some((b) => /^\s*close\s*$/i.test(b.textContent || '')),
    false,
    'StillBatch footer must not contain a redundant Close button',
  );
  assert.ok(footBtns.some((b) => b.classList.contains('h3c-btn-primary')));
  for (const btn of footBtns) {
    assert.equal(btn.classList.contains('h3c-btn'), true, `StillBatch footer button "${btn.textContent}" must have .h3c-btn`);
    assert.equal(btn.classList.contains('h3ct-button'), false, `StillBatch footer button "${btn.textContent}" must not carry .h3ct-button`);
    assert.equal(btn.classList.contains('h3ct-primary'), false, `StillBatch footer button "${btn.textContent}" must not carry .h3ct-primary`);
  }
});

test('Studio New Project, Project Error, History, and Shortcuts dialogs use .h3c-dialog shell, plain .h3c-btn* footers, and proper focus/controller lifecycle', async () => {
  installDialogDom();
  const {Studio} = await import('../../web/h3c_studio.mjs');
  const {getActiveModalLayers} = await import('../../web/h3c_focus_trap.mjs');

  const fakeStudio = Object.create(Studio.prototype);
  fakeStudio.root = document.createElement('div');
  const siblingEl = document.createElement('div');
  fakeStudio.root.append(siblingEl);
  document.body.append(fakeStudio.root);
  fakeStudio.projectId = 'proj-1';
  fakeStudio.projectName = 'Demo';
  fakeStudio.projects = [];
  fakeStudio.host = {
    history: {
      endGroup() {},
    },
  };
  fakeStudio.refreshHistory = () => {};
  fakeStudio.buildHistory();
  fakeStudio.buildShortcutsDialog();

  // Shortcuts dialog
  const shortcutsOpener = document.createElement('button');
  document.body.append(shortcutsOpener);
  shortcutsOpener.focus();
  fakeStudio.openShortcutsDialog();
  assert.ok(fakeStudio.shortcutsDialog);
  assert.equal(fakeStudio.shortcutsDialog.classList.contains('h3c-dialog'), true);
  assert.equal(fakeStudio.shortcutsDialog.getAttribute('data-h3c-surface'), '');
  assert.equal(findDescendants(fakeStudio.shortcutsDialog, (n) => n.classList?.contains('h3c-dialog-close')).length, 1);
  assert.ok(fakeStudio.shortcutsDialog.children.some((n) => n.classList?.contains('h3c-dialog-head')));
  assert.ok(fakeStudio.shortcutsDialog.children.some((n) => n.classList?.contains('h3c-dialog-body')));
  const shortcutsTitle = findDescendants(fakeStudio.shortcutsDialog, (n) => n.classList?.contains('h3c-dialog-title'))[0];
  assert.ok(shortcutsTitle && !shortcutsTitle.classList.contains('h3cx-title'));
  fakeStudio.closeShortcutsDialog();
  assert.equal(document.activeElement, shortcutsOpener);

  // History dialog
  const historyOpener = document.createElement('button');
  document.body.append(historyOpener);
  historyOpener.focus();
  fakeStudio.openHistory();
  assert.ok(fakeStudio.historyDialog);
  assert.equal(fakeStudio.historyDialog.classList.contains('h3c-dialog'), true);
  assert.equal(fakeStudio.historyDialog.getAttribute('data-h3c-surface'), '');
  assert.equal(findDescendants(fakeStudio.historyDialog, (n) => n.classList?.contains('h3c-dialog-close')).length, 1);
  assert.ok(fakeStudio.historyDialog.children.some((n) => n.classList?.contains('h3c-dialog-head')));
  assert.ok(fakeStudio.historyDialog.children.some((n) => n.classList?.contains('h3c-dialog-body')));
  const historyTitle = findDescendants(fakeStudio.historyDialog, (n) => n.classList?.contains('h3c-dialog-title'))[0];
  assert.ok(historyTitle && !historyTitle.classList.contains('h3cx-title'));
  assert.ok(fakeStudio._historyController, 'History dialog must open via openAccessibleModalDialog');
  fakeStudio.closeHistory();
  assert.equal(document.activeElement, historyOpener);

  // New Project dialog
  const newProjOpener = document.createElement('button');
  document.body.append(newProjOpener);
  newProjOpener.focus();
  fakeStudio.openNewProject();
  const newProjDialog = fakeStudio.root.children.find((n) => n.tagName === 'DIALOG' && n.classList.contains('h3cx-new-project'));
  assert.ok(newProjDialog);
  assert.equal(newProjDialog.classList.contains('h3c-dialog'), true);
  assert.equal(newProjDialog.getAttribute('data-h3c-surface'), '');
  assert.equal(findDescendants(newProjDialog, (n) => n.classList?.contains('h3c-dialog-close')).length, 1);
  assert.ok(newProjDialog.children.some((n) => n.classList?.contains('h3c-dialog-head')));
  assert.ok(newProjDialog.children.some((n) => n.classList?.contains('h3c-dialog-body')));
  const npTitle = findDescendants(newProjDialog, (n) => n.classList?.contains('h3c-dialog-title'))[0];
  assert.ok(npTitle && !npTitle.classList.contains('h3cx-title'));
  const npFoot = newProjDialog.children.find((n) => n.classList?.contains('h3c-dialog-foot'));
  assert.ok(npFoot, 'New Project dialog must have .h3c-dialog-foot');
  const npBtns = npFoot.children.filter((n) => n.tagName === 'BUTTON');
  assert.equal(npBtns[0].classList.contains('h3c-btn'), true);
  assert.equal(npBtns[0].classList.contains('h3ct-button'), false, 'New Project cancel button must not carry .h3ct-button');
  assert.equal(npBtns[1].classList.contains('h3c-btn'), true);
  assert.equal(npBtns[1].classList.contains('h3c-btn-primary'), true);
  assert.equal(npBtns[1].classList.contains('h3ct-button'), false, 'New Project create button must not carry .h3ct-button');
  assert.equal(npBtns[1].classList.contains('h3ct-primary'), false, 'New Project create button must not carry .h3ct-primary');
  npBtns[0].click();
  assert.equal(document.activeElement, newProjOpener);

  // Studio.key() Escape routes through _newProjectController.close() and clears inert siblings + focus layer
  newProjOpener.focus();
  fakeStudio.openNewProject();
  assert.equal(siblingEl.inert, true);
  assert.ok(fakeStudio._newProjectController);
  fakeStudio.key({key: 'Escape', preventDefault() {}, stopPropagation() {}});
  assert.equal(fakeStudio._newProjectController, null);
  assert.equal(siblingEl.inert, false);
  assert.equal(document.activeElement, newProjOpener);

  // Studio.close() tears down _newProjectController without leaking inert siblings or focus layers
  fakeStudio.openNewProject();
  assert.equal(siblingEl.inert, true);
  const layersBeforeClose = getActiveModalLayers().length;
  assert.ok(layersBeforeClose >= 1);
  fakeStudio.closeStageOverlays = () => {};
  fakeStudio.hideConflictBanner = () => {};
  fakeStudio.hidePersistenceErrorBanner = () => {};
  fakeStudio.hideModelPreflightBanner = () => {};
  fakeStudio.hideSyncNotice = () => {};
  fakeStudio.hideUndoToast = () => {};
  fakeStudio.hideStatusToast = () => {};
  fakeStudio.hideErrorNotice = () => {};
  fakeStudio.hideActivity = () => {};
  fakeStudio.closeExportDialog = () => {};
  fakeStudio.closeExportConfirmDialog = () => {};
  fakeStudio.closeContinuousExportDialog = () => {};
  fakeStudio.stopLivePip = () => {};
  fakeStudio.setFocusPage = () => {};
  fakeStudio.root.hidden = false;
  try { fakeStudio.close(); } catch {}
  assert.equal(fakeStudio._newProjectController, null);
  assert.equal(siblingEl.inert, false);
  assert.equal(getActiveModalLayers().length, layersBeforeClose - 1);

  // Project Error dialog footer button must not carry .h3ct-button
  fakeStudio.showProjectError(new Error('Disk full'));
  const errDialog = document.body.children.find((n) => n.tagName === 'DIALOG' && n.classList.contains('h3cx-new-project'));
  assert.ok(errDialog);
  const errTitle = findDescendants(errDialog, (n) => n.classList?.contains('h3c-dialog-title'))[0];
  assert.ok(errTitle && !errTitle.classList.contains('h3cx-title'));
  const errFoot = errDialog.children.find((n) => n.classList?.contains('h3c-dialog-foot'));
  const errBtn = errFoot.children.find((n) => n.tagName === 'BUTTON');
  assert.equal(errBtn.classList.contains('h3c-btn'), true);
  assert.equal(errBtn.classList.contains('h3c-btn-primary'), true);
  assert.equal(errBtn.classList.contains('h3ct-button'), false, 'Project Error button must not carry .h3ct-button');
  errDialog.dispatchEvent({type: 'keydown', key: 'Escape', preventDefault() {}, stopPropagation() {}});
});

test('all 16 RC.1 web modules migrate CSS to design tokens, call ensureThemeStyle(), avoid outline:none, and omit z-index on native <dialog>', () => {
  const rc1Modules = [
    'h3c_beat_edit.mjs',
    'h3c_checkpoint_diff.mjs',
    'h3c_compare_player.mjs',
    'h3c_continuity_badges.mjs',
    'h3c_continuity_preflight.mjs',
    'h3c_continuity_presence.mjs',
    'h3c_continuity_sheet.mjs',
    'h3c_cutaway_assistant.mjs',
    'h3c_eyeline_axis.mjs',
    'h3c_frame_capture.mjs',
    'h3c_join_repair.mjs',
    'h3c_nle_export.mjs',
    'h3c_rough_cut_advisor.mjs',
    'h3c_seam_inspector.mjs',
    'h3c_shortcuts_modal.mjs',
    'h3c_transcript_panel.mjs',
  ];

  const dialogModules = [
    'h3c_checkpoint_diff.mjs',
    'h3c_continuity_sheet.mjs',
    'h3c_cutaway_assistant.mjs',
    'h3c_nle_export.mjs',
    'h3c_rough_cut_advisor.mjs',
    'h3c_seam_inspector.mjs',
    'h3c_shortcuts_modal.mjs',
  ];

  const hexViolations = [];
  const outlineViolations = [];
  const dialogZIndexViolations = [];

  for (const file of rc1Modules) {
    const src = readWeb(file);
    assert.match(src, /ensureThemeStyle\(\)/, `${file} must call ensureThemeStyle()`);

    // Extract Studio stylesheet CSS template literal (const CSS / STYLE / STYLE_TEXT / MODAL_CSS = `...`)
    const cssMatch = /(?:const\s+(?:CSS|STYLE|STYLE_TEXT|MODAL_CSS)\s*=\s*`)([\s\S]*?)(`;)/.exec(src);
    assert.ok(cssMatch, `${file} must declare a CSS/STYLE template literal`);
    const css = cssMatch[1];

    assert.match(css, /var\(--h3[cb]-/, `${file} CSS must consume --h3c-* / --h3b-* tokens`);

    const hexes = [...css.matchAll(/#[0-9a-fA-F]{3,8}\b/g)].map((m) => m[0]);
    if (hexes.length) {
      hexViolations.push(`${file}: ${[...new Set(hexes)].join(', ')}`);
    }

    if (/outline\s*:\s*(?:none|0)\b/i.test(css)) {
      outlineViolations.push(file);
    }

    if (dialogModules.includes(file)) {
      assert.match(src, /data-h3c-surface/, `${file} dialog must carry data-h3c-surface`);
      // Native top-layer <dialog> rules must not declare redundant z-index overrides
      for (const ruleMatch of css.matchAll(/([^{}]*dialog[^{}]*)\{([^}]*)\}/gi)) {
        if (/\bz-index\s*:/i.test(ruleMatch[2])) {
          dialogZIndexViolations.push(`${file}: ${ruleMatch[1].trim()}`);
        }
      }
    }
  }

  assert.deepEqual(hexViolations, [], `Hardcoded hex literals found in RC.1 CSS:\n${hexViolations.join('\n')}`);
  assert.deepEqual(outlineViolations, [], `Forbidden outline:none found in RC.1 CSS: ${outlineViolations.join(', ')}`);
  assert.deepEqual(dialogZIndexViolations, [], `Redundant z-index on native <dialog> rules: ${dialogZIndexViolations.join(', ')}`);

  // Verify popover surface attributes and SeamInspector typo fix
  assert.match(readWeb('h3c_frame_capture.mjs'), /data-h3c-surface/);
  assert.doesNotMatch(readWeb('h3c_seam_inspector.mjs'), /var\(--h3c-accent\)/);
  assert.match(readWeb('h3c_seam_inspector.mjs'), /var\(--h3b-accent\)/);
});

test('THEME_CSS defines v3.1.0 semantic tokens for popovers, danger toasts, and retimed states', () => {
  const rootMatch = /:root\s*\{([^}]+)\}/.exec(THEME_CSS);
  assert.ok(rootMatch, 'Expected :root token block in THEME_CSS');
  const rootBlock = rootMatch[1];

  for (const token of [
    '--h3c-popover-surface',
    '--h3c-popover-border',
    '--h3c-composer-surface',
    '--h3c-composer-border',
    '--h3c-danger-toast-surface',
    '--h3c-danger-toast-border',
    '--h3c-danger-toast-text',
    '--h3c-danger-toast-action-bg',
    '--h3c-danger-toast-action-hover-bg',
    '--h3c-danger-toast-action-hover-border',
    '--h3c-danger-toast-action-hover-text',
    '--h3c-retime-surface',
    '--h3c-retime-surface-hover',
    '--h3c-retime-border',
    '--h3c-retime-border-hover',
    '--h3c-retime-text',
    '--h3c-retime-text-strong',
  ]) {
    assert.ok(rootBlock.includes(`${token}:`), `Missing v3.1.0 semantic token ${token}`);
  }
});

test('v3.1.0 Studio surfaces import ensureThemeStyle(), remove transport !important hex overrides, and use shared tokens on popovers and toasts', () => {
  for (const file of [
    'h3c_expanded_timeline.mjs',
    'h3c_transport.mjs',
    'h3c_studio.mjs',
    'h3c_reference_switches.mjs',
  ]) {
    const src = readWeb(file);
    assert.match(src, /h3c_theme\.mjs/, `${file} must import web/h3c_theme.mjs`);
    assert.match(src, /ensureThemeStyle\s*\(/, `${file} must invoke ensureThemeStyle()`);
  }

  // Transport: zero !important hex overrides, zero standalone hex literals, shared tokens on bar/menu/play/timecode/badge/meter
  const transportSrc = readWeb('h3c_transport.mjs');
  const transportCssMatch = /const\s+CSS\s*=\s*`([\s\S]*?)`;/.exec(transportSrc);
  assert.ok(transportCssMatch, 'Expected CSS template literal in web/h3c_transport.mjs');
  const transportCss = transportCssMatch[1];
  assert.doesNotMatch(
    transportCss,
    /#[0-9a-fA-F]{3,8}[^;}\n]*!important/i,
    'web/h3c_transport.mjs must not contain !important hex color overrides',
  );
  assert.doesNotMatch(
    transportCss,
    /\.h3c-tr-play[^{]*\{[^}]*(?:background|border-color|color)\s*:[^;{}]*!important/i,
    'web/h3c_transport.mjs .h3c-tr-play color rules must not use !important',
  );
  const transportWithoutVarFallbacks = transportCss.replace(/var\(--h3[cb]-[a-z0-9-]+\s*,\s*#[0-9a-fA-F]{3,8}\)/gi, 'var(--token)');
  const transportHexes = transportWithoutVarFallbacks.match(/#[0-9a-fA-F]{3,8}\b/g) || [];
  assert.deepEqual(
    transportHexes,
    [],
    `web/h3c_transport.mjs CSS still contains raw hex literals: ${transportHexes.join(', ')}`,
  );
  for (const token of ['--h3c-surface-low', '--h3c-popover-surface', '--h3c-surface-recessed', '--h3b-bg', '--h3b-pressed', '--h3c-danger']) {
    assert.ok(transportCss.includes(`var(${token}`), `web/h3c_transport.mjs should consume ${token}`);
  }

  // Expanded timeline: composer, popover, speed menu, and join popover CSS use shared tokens with zero raw hex literals
  const expandedSrc = readWeb('h3c_expanded_timeline.mjs');
  const composerStart = expandedSrc.indexOf('.h3cet-composer {');
  const popSubEnd = expandedSrc.indexOf('.h3cet-empty-track {', composerStart);
  assert.ok(composerStart > 0 && popSubEnd > composerStart, 'Expected .h3cet-composer .. .h3cet-pop-sub CSS block');
  const popoverBlock = expandedSrc.slice(composerStart, popSubEnd);
  const popoverHexes = popoverBlock.match(/#[0-9a-fA-F]{3,8}\b/g) || [];
  assert.deepEqual(
    popoverHexes,
    [],
    `Expanded timeline composer/popover/speed/join CSS still contains raw hex literals: ${popoverHexes.join(', ')}`,
  );
  for (const token of ['--h3c-composer-surface', '--h3c-popover-surface', '--h3c-retime-surface', '--h3c-danger-surface', '--h3b-pressed']) {
    assert.ok(popoverBlock.includes(`var(${token}`), `Expanded timeline popover CSS should consume ${token}`);
  }

  // Studio: activity, export-status, undo, status, error, and diagnostics toasts use --h3c-danger-* and surface tokens
  const studioSrc = readWeb('h3c_studio.mjs');
  const toastStart = studioSrc.indexOf('.h3cx-activity {');
  const toastEnd = studioSrc.indexOf('.h3cx-notice {', toastStart);
  assert.ok(toastStart > 0 && toastEnd > toastStart, 'Expected Studio toast CSS block');
  const toastBlock = studioSrc.slice(toastStart, toastEnd);
  const toastHexes = toastBlock.match(/#[0-9a-fA-F]{3,8}\b/g) || [];
  assert.deepEqual(
    toastHexes,
    [],
    `Studio toast CSS block still contains raw hex literals: ${toastHexes.join(', ')}`,
  );
  for (const token of [
    '--h3c-surface-overlay',
    '--h3c-danger-toast-surface',
    '--h3c-danger-toast-border',
    '--h3c-danger-toast-text',
    '--h3c-danger-toast-action-bg',
  ]) {
    assert.ok(toastBlock.includes(`var(${token}`), `Studio toast CSS should consume ${token}`);
  }
});

test('fillReferenceSwitches renders Disable all and Enable all with .h3ct-button and removes borderless link override', async () => {
  resetHead();
  const refSrc = readWeb('h3c_reference_switches.mjs');
  assert.doesNotMatch(
    refSrc,
    /\.h3cr-group-head\s+button\s*\{[^}]*(?:border\s*:\s*0|text-decoration\s*:\s*underline)/i,
    'web/h3c_reference_switches.mjs must not override .h3cr-group-head button as a borderless underlined link',
  );

  const {fillReferenceSwitches} = await import('../../web/h3c_reference_switches.mjs');
  const root = document.createElement('details');
  fillReferenceSwitches(
    root,
    [
      {name: 'image1', title: 'Hero'},
      {name: 'image2', title: 'Prop'},
    ],
    ['image2'],
    () => {},
  );

  assert.ok(document.getElementById(THEME_STYLE_ID), 'fillReferenceSwitches must inject #h3c-theme-style');
  const buttons = findDescendants(root, (n) => n.tagName === 'BUTTON');
  const disableAll = buttons.find((b) => b.textContent === 'Disable all');
  const enableAll = buttons.find((b) => b.textContent === 'Enable all');
  assert.ok(disableAll, 'Expected Disable all button');
  assert.ok(enableAll, 'Expected Enable all button');
  assert.equal(disableAll.classList.contains('h3ct-button'), true, 'Disable all must carry .h3ct-button');
  assert.equal(enableAll.classList.contains('h3ct-button'), true, 'Enable all must carry .h3ct-button');
});

test('five migrated Studio panels call ensureThemeStyle(), use only declared THEME_CSS tokens, and contain zero bare hex literals', () => {
  // Collect all canonical --h3c-* / --h3b-* custom properties declared in web/h3c_theme.mjs
  const declaredTokens = new Set(
    [...THEME_CSS.matchAll(/(--h3[cb]-[a-z0-9-]+)\s*:/gi)].map((m) => m[1]),
  );
  assert.ok(declaredTokens.size >= 50, 'Expected canonical --h3c-*/--h3b-* tokens in THEME_CSS');

  // Ensure all five modules import h3c_theme.mjs and invoke ensureThemeStyle()
  for (const file of [
    'h3c_color_inspector.mjs',
    'h3c_media_pool.mjs',
    'h3c_generation_history.mjs',
    'h3c_studio.mjs',
    'h3c_expanded_timeline.mjs',
  ]) {
    const src = readWeb(file);
    assert.match(src, /h3c_theme\.mjs/, `${file} must import web/h3c_theme.mjs`);
    assert.match(src, /ensureThemeStyle\s*\(/, `${file} must invoke ensureThemeStyle()`);
  }

  const colorSrc = readWeb('h3c_color_inspector.mjs');
  const colorCssMatch = /style\.textContent\s*=\s*`([\s\S]*?)`;/.exec(colorSrc);
  assert.ok(colorCssMatch, 'Expected style.textContent CSS block in web/h3c_color_inspector.mjs');
  const colorCss = colorCssMatch[1];

  const mediaPoolSrc = readWeb('h3c_media_pool.mjs');
  const mediaPoolCssMatch = /const\s+CSS\s*=\s*`([\s\S]*?)`;/.exec(mediaPoolSrc);
  assert.ok(mediaPoolCssMatch, 'Expected const CSS block in web/h3c_media_pool.mjs');
  const mediaPoolCss = mediaPoolCssMatch[1];

  const genHistSrc = readWeb('h3c_generation_history.mjs');
  const genHistCssMatch = /const\s+CSS\s*=\s*`([\s\S]*?)`;/.exec(genHistSrc);
  assert.ok(genHistCssMatch, 'Expected const CSS block in web/h3c_generation_history.mjs');
  const genHistCss = genHistCssMatch[1];

  const studioSrc = readWeb('h3c_studio.mjs');
  const checklistStart = studioSrc.indexOf('.h3cx-checklist{');
  const checklistEnd = studioSrc.indexOf('.h3cx-empty-inspector{', checklistStart);
  assert.ok(checklistStart > 0 && checklistEnd > checklistStart, 'Expected .h3cx-checklist .. .h3cx-sample-demo-bar CSS block in web/h3c_studio.mjs');
  const checklistCss = studioSrc.slice(checklistStart, checklistEnd);

  const expandedSrc = readWeb('h3c_expanded_timeline.mjs');
  const trimStart = expandedSrc.indexOf('.h3cet-root .h3cet-trim-toggle.is-active');
  const trimEnd = expandedSrc.indexOf('.h3cet-onscreen-track {', trimStart);
  assert.ok(trimStart > 0 && trimEnd > trimStart, 'Expected Trim Mode CSS block in web/h3c_expanded_timeline.mjs');
  const trimCss = expandedSrc.slice(trimStart, trimEnd);

  const blocks = [
    ['web/h3c_color_inspector.mjs (#h3c-color-inspector-style)', colorCss],
    ['web/h3c_media_pool.mjs (#h3cmp-style)', mediaPoolCss],
    ['web/h3c_generation_history.mjs (#h3cgh-style)', genHistCss],
    ['web/h3c_studio.mjs (Checklist & Sample Demo bar)', checklistCss],
    ['web/h3c_expanded_timeline.mjs (Trim Mode)', trimCss],
  ];

  for (const [label, css] of blocks) {
    const hexes = css.match(/#[0-9a-fA-F]{3,8}\b/g) || [];
    assert.deepEqual(
      hexes,
      [],
      `${label} must not contain bare hardcoded hex literals; found: ${[...new Set(hexes)].join(', ')}`,
    );

    const refs = [...css.matchAll(/var\(\s*(--h3[cb]-[a-z0-9-]+)/gi)].map((m) => m[1]);
    assert.ok(refs.length > 0, `${label} must consume canonical --h3c-* / --h3b-* tokens`);

    const undefinedRefs = [...new Set(refs.filter((tok) => !declaredTokens.has(tok)))];
    assert.deepEqual(
      undefinedRefs,
      [],
      `${label} references undefined theme tokens not declared in web/h3c_theme.mjs: ${undefinedRefs.join(', ')}`,
    );
  }

  // Color Inspector defines distinct RGB channel accent rules for .h3cc-ch-r, .h3cc-ch-g, and .h3cc-ch-b
  for (const cls of ['.h3cc-ch-r', '.h3cc-ch-g', '.h3cc-ch-b']) {
    assert.ok(colorCss.includes(cls), `web/h3c_color_inspector.mjs must define accent rules for ${cls}`);
  }
  assert.doesNotMatch(
    colorCss,
    /--h3c-(?:surface-alt|accent|accent-soft|focus-ring)(?![a-z0-9-])/,
    'web/h3c_color_inspector.mjs must not reference undefined legacy tokens',
  );
  assert.doesNotMatch(
    genHistCss,
    /--h3c-surface-panel(?![a-z0-9-])/,
    'web/h3c_generation_history.mjs must not reference undefined --h3c-surface-panel',
  );
});

test('ColorInspector, MediaPoolDrawer, and GenerationHistoryDrawer inject #h3c-theme-style automatically when mounted standalone', async () => {
  const {ColorInspector} = await import('../../web/h3c_color_inspector.mjs');
  const {MediaPoolDrawer} = await import('../../web/h3c_media_pool.mjs');
  const {GenerationHistoryDrawer} = await import('../../web/h3c_generation_history.mjs');

  // ColorInspector standalone
  resetHead();
  new ColorInspector({
    selectedBox: () => null,
    selectedId: null,
    doc: {boxes: []},
    isReadOnly: () => false,
    render() {},
  });
  const ciTheme = document.getElementById(THEME_STYLE_ID);
  const ciPanel = document.getElementById('h3c-color-inspector-style');
  assert.ok(ciTheme, 'ColorInspector must inject #h3c-theme-style');
  assert.ok(ciPanel, 'ColorInspector must inject #h3c-color-inspector-style');
  assert.ok(
    document.head.childNodes.indexOf(ciTheme) < document.head.childNodes.indexOf(ciPanel),
    '#h3c-theme-style must be injected before #h3c-color-inspector-style',
  );

  // MediaPoolDrawer standalone
  resetHead();
  new MediaPoolDrawer({editor: null}, {fetchImpl: async () => ({ok: true, json: async () => ({})})});
  const mpTheme = document.getElementById(THEME_STYLE_ID);
  const mpPanel = document.getElementById('h3cmp-style');
  assert.ok(mpTheme, 'MediaPoolDrawer must inject #h3c-theme-style');
  assert.ok(mpPanel, 'MediaPoolDrawer must inject #h3cmp-style');
  assert.ok(
    document.head.childNodes.indexOf(mpTheme) < document.head.childNodes.indexOf(mpPanel),
    '#h3c-theme-style must be injected before #h3cmp-style',
  );

  // GenerationHistoryDrawer standalone
  resetHead();
  new GenerationHistoryDrawer({editor: null}, {fetcher: async () => ({ok: true, items: [], total: 0})});
  const ghTheme = document.getElementById(THEME_STYLE_ID);
  const ghPanel = document.getElementById('h3cgh-style');
  assert.ok(ghTheme, 'GenerationHistoryDrawer must inject #h3c-theme-style');
  assert.ok(ghPanel, 'GenerationHistoryDrawer must inject #h3cgh-style');
  assert.ok(
    document.head.childNodes.indexOf(ghTheme) < document.head.childNodes.indexOf(ghPanel),
    '#h3c-theme-style must be injected before #h3cgh-style',
  );
});


