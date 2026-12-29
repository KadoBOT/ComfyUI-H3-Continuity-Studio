import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {installDom} from './fake_dom.mjs';
import {ensureFocusStyle} from '../../web/h3c_dom.mjs';
import {SceneMapEditor} from '../../web/h3c_scene_map_editor.mjs';
import {LibraryManager} from '../../web/h3c_library_manager.mjs';
import {TakesPanel} from '../../web/h3c_takes.mjs';
import {CastPage} from '../../web/h3c_cast.mjs';
import {ExpandedTimeline} from '../../web/h3c_expanded_timeline.mjs';
import {Studio} from '../../web/h3c_studio.mjs';
import {DatasetExportDialog} from '../../web/h3c_dataset_export_dialog.mjs';
import {openBatchRenderDialog} from '../../web/h3c_batch_render.mjs';
import {StillBatchControl} from '../../web/h3c_still_batch.mjs';
import {CameraPickerModal} from '../../web/h3c_camera_picker.mjs';
import {openImageLightbox, closeActiveImageLightbox} from '../../web/h3c_reference_pictures.mjs';
import {ReferenceReplacements} from '../../web/h3c_reference_replacements.mjs';

const root = fileURLToPath(new URL('../..', import.meta.url));
const readWeb = (file) => fs.readFileSync(path.join(root, 'web', file), 'utf8');

const noopCanvasCtx = new Proxy(function () {}, {
  get: (_, key) => (key === 'measureText' ? () => ({width: 10}) : noopCanvasCtx),
  apply: () => noopCanvasCtx,
});

function resetStyles() {
  installDom();
  const create = document.createElement;
  document.createElement = (tag) => Object.assign(create(tag), {
    getContext: () => noopCanvasCtx,
    getBoundingClientRect: () => ({left: 0, top: 0, width: 200, height: 100}),
    focus() {},
  });
  globalThis.window = {devicePixelRatio: 1, matchMedia: () => ({matches: false, addEventListener() {}, removeEventListener() {}})};
  globalThis.Image = class { set src(value) { this.url = value; } };
  if (document.head) document.head.innerHTML = '';
}

test('ensureFocusStyle injects a single #h3c-focus-style sheet with tokens, scoped roots, and forced-colors rules', () => {
  resetStyles();
  ensureFocusStyle();
  ensureFocusStyle();

  const styles = document.head.childNodes.filter((n) => n.id === 'h3c-focus-style');
  assert.equal(styles.length, 1);

  const css = styles[0].textContent;
  assert.match(css, /--h3c-focus-color:\s*#8fbcff;/);
  assert.match(css, /--h3c-focus-width:\s*2px;/);
  assert.match(css, /--h3c-focus-offset:\s*1px;/);
  assert.match(css, /--h3c-focus-offset-inset:\s*-2px;/);
  assert.match(css, /--h3c-placeholder:\s*#9ca5b5;/);
  assert.match(css, /--h3c-action-muted:\s*#939cab;/);

  for (const surface of ['[data-h3c-surface]', '.h3cx-studio', '.h3cl-dialog', '.h3cd-dialog', '.h3csb-dialog', '.h3cc-popover', '.h3csm', '.h3cet-root', '.h3ctk-root']) {
    assert.ok(css.includes(surface), `missing scoped root ${surface}`);
  }
  assert.match(css, /:where\([^)]*\[data-h3c-surface\][^)]*\.h3cd-dialog[^)]*\.h3csb-dialog[^)]*\)\s*:where\(input,\s*textarea\)::placeholder\s*\{[^}]*color:\s*var\(--h3c-placeholder\);[^}]*opacity:\s*1;/);
  assert.match(css, /@media\s*\(forced-colors:\s*active\)/);
  assert.match(css, /--h3c-placeholder:\s*GrayText;/);
  assert.match(css, /--h3c-action-muted:\s*ButtonText;/);
  assert.match(css, /solid\s+Highlight/);
});

test('SceneMapEditor, LibraryManager, TakesPanel, CastPage, ExpandedTimeline, and Studio style init inject #h3c-focus-style', () => {
  // SceneMapEditor
  resetStyles();
  const mapEditor = new SceneMapEditor({
    api: {fetchApi: async () => ({ok: true, json: async () => ({images: []})}), apiURL: (u) => u},
    layout: {},
    onLayout: () => {},
    onImage: () => {},
    linked: () => false,
  });
  assert.ok(document.getElementById('h3c-focus-style'), 'SceneMapEditor should inject #h3c-focus-style');
  assert.ok(document.getElementById('h3csm-style'), 'SceneMapEditor should inject #h3csm-style');
  mapEditor.destroy?.();

  // LibraryManager
  resetStyles();
  const lm = new LibraryManager({
    list: async () => ({items: [], counts: {}}),
  });
  assert.ok(document.getElementById('h3c-focus-style'), 'LibraryManager should inject #h3c-focus-style');
  assert.ok(document.getElementById('h3cl-style'), 'LibraryManager should inject #h3cl-style');
  lm.destroy?.();

  // TakesPanel
  resetStyles();
  new TakesPanel({state: {boxes: []}, host: {takes: async () => ({})}});
  assert.ok(document.getElementById('h3c-focus-style'), 'TakesPanel should inject #h3c-focus-style');
  assert.ok(document.getElementById('h3ctk-style'), 'TakesPanel should inject #h3ctk-style');

  // CastPage
  resetStyles();
  new CastPage({state: {boxes: [], bible: {entities: []}}, host: {}});
  assert.ok(document.getElementById('h3c-focus-style'), 'CastPage should inject #h3c-focus-style');
  assert.ok(document.getElementById('h3cc-style'), 'CastPage should inject #h3cc-style');

  // ExpandedTimeline, Studio, and StillBatchControl call ensureFocusStyle() in their ensureStyle() paths
  assert.match(readWeb('h3c_expanded_timeline.mjs'), /function ensureStyle\(\)\s*\{\s*ensureFocusStyle\(\);/);
  assert.match(readWeb('h3c_studio.mjs'), /function ensureStyle\(\)\s*\{\s*ensureFocusStyle\(\);/);
  assert.match(readWeb('h3c_still_batch.mjs'), /function ensureStyle\(\)\s*\{\s*ensureFocusStyle\(\);/);
  assert.equal(typeof ExpandedTimeline, 'function');
  assert.equal(typeof Studio, 'function');
});

test('dark-theme contrast rules in LibraryManager, DatasetExportDialog, and StillBatch meet WCAG AA targets', () => {
  const library = readWeb('h3c_library_manager.mjs');
  assert.doesNotMatch(library, /\.h3cl-search::placeholder/);
  assert.doesNotMatch(library, /\.h3cl-actions\s*\{[^}]*opacity:\s*0\.45/);
  assert.match(library, /\.h3cl-actions\s+\.h3cl-btn-quiet\s*\{[^}]*color:\s*var\(--h3c-action-muted,\s*#939cab\);/);
  assert.match(library, /\.h3cl-btn-danger\s*\{[^}]*background:\s*#b83b3b;/);
  assert.match(library, /\.h3cl-btn-danger:hover:not\(:disabled\)\s*\{[^}]*background:\s*#a33232;/);

  const exportDialog = readWeb('h3c_dataset_export_dialog.mjs');
  assert.match(exportDialog, /\.h3cd-btn-primary:hover:not\(:disabled\)\s*\{[^}]*background:\s*var\(--h3b-accent-hover,\s*#335ea6\);/);

  const stillBatch = readWeb('h3c_still_batch.mjs');
  assert.match(stillBatch, /\.h3csb-badge\.disabled\{background:var\(--h3c-border\);color:var\(--h3b-muted\)\}/);
});

test('all nine repaired rules drop outline: none, inset offsets are applied, and .h3cx-studio keeps outline: none', () => {
  const expanded = readWeb('h3c_expanded_timeline.mjs');
  assert.doesNotMatch(expanded, /\.h3cet-prompt-ta:focus[^{]*\{[^}]*outline:\s*none/);
  assert.doesNotMatch(expanded, /\.h3cet-sec-ta:focus[^{]*\{[^}]*outline:\s*none/);
  assert.doesNotMatch(expanded, /\.h3cet-chip\s+select,\s*\.h3cet-root\s+\.h3cet-chip\s+input[^{]*\{[^}]*outline:\s*none/);
  assert.doesNotMatch(expanded, /\.h3cet-pop-input:focus,\s*\.h3cet-root\s+\.h3cet-pop-select:focus[^{]*\{[^}]*outline:\s*none/);

  const sceneMap = readWeb('h3c_scene_map_editor.mjs');
  assert.doesNotMatch(sceneMap, /\.h3csm-stage\s+canvas\{[^}]*outline:\s*none/);
  assert.match(sceneMap, /\.h3csm-stage\s+canvas:focus-visible\{[^}]*outline-offset:\s*var\(--h3c-focus-offset-inset\)/);

  const studio = readWeb('h3c_studio.mjs');
  assert.doesNotMatch(studio, /\.h3cx-split:hover,\s*\.h3cx-split:focus-visible,\s*\.h3cx-split\.h3cx-dragging\s*\{[^}]*outline:\s*none/);
  assert.match(studio, /\.h3cx-split:focus-visible\s*\{[^}]*outline-offset:\s*var\(--h3c-focus-offset-inset\)/);
  assert.match(studio, /\.h3cx-studio\s*\{[^}]*outline:\s*none;/);

  const library = readWeb('h3c_library_manager.mjs');
  assert.doesNotMatch(library, /\.h3cl-search\s*\{[^}]*outline:\s*none/);

  const takes = readWeb('h3c_takes.mjs');
  assert.doesNotMatch(takes, /\.h3ctk-tag:focus\s*\{[^}]*outline:\s*none/);

  const cast = readWeb('h3c_cast.mjs');
  assert.doesNotMatch(cast, /\.h3cc-popover-search:focus\s*\{[^}]*outline:\s*none/);
});

test('FOCUS_CSS includes [data-h3c-surface] in both :focus-visible and forced-colors rules alongside legacy selectors', () => {
  resetStyles();
  ensureFocusStyle();
  const css = document.getElementById('h3c-focus-style').textContent;
  const [normalPart, forcedPart = ''] = css.split('@media (forced-colors: active)');

  for (const selector of ['[data-h3c-surface]', '.h3cx-studio', '.h3cl-dialog', '.h3cc-popover', '.h3csm', '.h3cet-root', '.h3ctk-root']) {
    assert.ok(normalPart.includes(selector), `normal :focus-visible missing ${selector}`);
    assert.ok(forcedPart.includes(selector), `forced-colors :focus-visible missing ${selector}`);
  }
});

test('all seven body-mounted dialog roots carry data-h3c-surface and inject #h3c-focus-style before display', () => {
  const prepDom = () => {
    resetStyles();
    const baseCreate = document.createElement;
    document.createElement = (tag) => {
      const node = baseCreate(tag);
      node.style.setProperty ??= (k, v) => { node.style[k] = v; };
      node.style.removeProperty ??= (k) => { delete node.style[k]; };
      node.showModal ??= function () { this.open = true; this.setAttribute('open', ''); };
      node.close ??= function () { this.open = false; this.removeAttribute('open'); };
      node.querySelectorAll ??= () => [];
      node.querySelector ??= function (sel) {
        if (sel === 'button') {
          const stack = [...this.children];
          while (stack.length) {
            const next = stack.shift();
            if (next.tagName === 'BUTTON') return next;
            stack.push(...(next.children ?? []));
          }
        }
        return null;
      };
      return node;
    };
    document.body = document.createElement('body');
    document.documentElement = document.createElement('html');
    document.addEventListener ??= () => {};
    document.removeEventListener ??= () => {};
    globalThis.window.addEventListener ??= () => {};
    globalThis.window.removeEventListener ??= () => {};
    globalThis.matchMedia ??= () => ({matches: false, addEventListener() {}, removeEventListener() {}});
    globalThis.MutationObserver ??= class { observe() {} disconnect() {} };
    globalThis.innerWidth ??= 1440;
    globalThis.innerHeight ??= 900;
  };

  // 1. DatasetExportDialog (.h3cd-dialog)
  prepDom();
  const exportDialog = new DatasetExportDialog();
  const exportEl = exportDialog.open({onExport: async () => ({ok: true})});
  assert.ok(document.getElementById('h3c-focus-style'), 'DatasetExportDialog should inject #h3c-focus-style');
  assert.equal(exportEl.getAttribute('data-h3c-surface'), '');
  exportDialog.close();

  // 2. BatchRenderDialog (.h3cb-batch-dialog)
  prepDom();
  openBatchRenderDialog({
    plan: {order: [], box_meta: {}, outdated_items: [], bridges_meta: []},
    mount: document.body,
  });
  const batchEl = document.body.children.find((n) => n.classList?.contains('h3cb-batch-dialog'));
  assert.ok(batchEl, 'BatchRenderDialog should mount .h3cb-batch-dialog');
  assert.ok(document.getElementById('h3c-focus-style'), 'BatchRenderDialog should inject #h3c-focus-style');
  assert.equal(batchEl.getAttribute('data-h3c-surface'), '');

  // 3. StillBatchControl (.h3csb-dialog)
  prepDom();
  const stillBatch = new StillBatchControl({
    editor: {state: {boxes: []}, selected: 0},
    host: {startStillBatch: () => {}, stillBatchState: () => null, stillControls: async () => ({})},
  });
  document.head.innerHTML = '';
  stillBatch.open();
  assert.ok(document.getElementById('h3c-focus-style'), 'StillBatchControls.open should inject #h3c-focus-style');
  assert.equal(stillBatch.dialog.getAttribute('data-h3c-surface'), '');
  stillBatch.close();

  // 4. CameraPickerModal (.h3cam)
  prepDom();
  const camModal = new CameraPickerModal({onApply: () => ({ok: true}), onClear: () => ({ok: true})});
  document.head.innerHTML = '';
  camModal.open({shotNumber: 1, initialMode: 'framing', currentCues: {}});
  assert.ok(document.getElementById('h3c-focus-style'), 'CameraPickerModal.open should inject #h3c-focus-style');
  assert.equal(camModal.root.getAttribute('data-h3c-surface'), '');
  camModal.close();

  // 5. Image Lightbox (.h3cr-lightbox)
  prepDom();
  const lightbox = openImageLightbox({src: '/view?filename=a.png', title: 'Preview'});
  assert.ok(document.getElementById('h3c-focus-style'), 'openImageLightbox should inject #h3c-focus-style');
  assert.equal(lightbox.getAttribute('data-h3c-surface'), '');
  closeActiveImageLightbox();

  // 6. ReferenceReplacements (.h3cr-replacement)
  prepDom();
  const replacements = new ReferenceReplacements({
    state: {boxes: [], reference_replacements: {}},
    referenceOptions: () => [{name: 'image1', title: 'Hero'}],
    host: {connected: () => ({images: []}), viewUrl: (f) => f},
  });
  assert.ok(document.getElementById('h3c-focus-style'), 'ReferenceReplacements constructor should inject #h3c-focus-style');
  assert.equal(replacements.dialog.getAttribute('data-h3c-surface'), '');
  document.head.innerHTML = '';
  replacements.open('image1', {preview: true});
  assert.ok(document.getElementById('h3c-focus-style'), 'ReferenceReplacements.open should inject #h3c-focus-style');

  // 7. Studio showProjectError (.h3cx-new-project)
  prepDom();
  const studio = new Studio();
  document.head.innerHTML = '';
  studio.showProjectError(new Error('failed'));
  assert.ok(document.getElementById('h3c-focus-style'), 'Studio.showProjectError should inject #h3c-focus-style');
  assert.equal(studio.projectErrorDialog.getAttribute('data-h3c-surface'), '');
});

test('CameraPickerModal drops outline: none on .h3cam-search:focus', () => {
  const cameraPicker = readWeb('h3c_camera_picker.mjs');
  assert.doesNotMatch(cameraPicker, /\.h3cam-search:focus\s*\{[^}]*outline:\s*none/);
});
