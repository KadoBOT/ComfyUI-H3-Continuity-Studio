// Shared Studio training dataset & multi-project corpus export dialog (<dialog class="h3cd-dialog">).
// Used by both Studio's Project panel (single project) and the Library Manager (multi-project & folder corpora).
import {ensureFocusStyle} from './h3c_dom.mjs?v=59dbfd6fe908';
import {ensureThemeStyle} from './h3c_theme.mjs?v=51de5e61ad5a';
import {createLiveAnnouncer} from './h3c_a11y.mjs?v=07682f0adb7b';
import {openAccessibleModalDialog} from './h3c_focus_trap.mjs?v=b350e23a78be';
import {DATASET_EXPORT_COPY, formatUserError} from './h3c_copy.mjs?v=57ebc74834cd';

let nextDatasetDialogId = 0;
const STYLE_ID = 'h3c-dataset-export-dialog-style';

const CSS = `
.h3cd-dialog:not([open]) { display: none; }
.h3cd-dialog[open] {
  position: fixed; inset: 0; margin: auto; padding: 0;
  width: min(560px, calc(100vw - 32px)); max-width: calc(100vw - 32px);
  max-height: 86dvh;
  display: flex; flex-direction: column; overflow: hidden;
  background: var(--h3c-surface, #1d2027); color: var(--h3c-text, #dfe3ea);
  border: 1px solid var(--h3c-border-strong, #414754); border-radius: var(--h3c-dialog-radius, 12px);
  font: 14px/1.45 system-ui, sans-serif;
  box-shadow: var(--h3c-dialog-shadow, 0 20px 60px rgba(0, 0, 0, 0.6));
  z-index: 1700;
}
.h3cd-dialog::backdrop {
  background: var(--h3c-backdrop, rgba(10, 14, 21, 0.75));
  backdrop-filter: var(--h3c-backdrop-blur, blur(2px));
}
.h3cd-dialog * { box-sizing: border-box; }
.h3cd-dialog [hidden] { display: none !important; }

.h3cd-head {
  flex: 0 0 auto; display: flex; align-items: center; justify-content: space-between; gap: 10px;
  padding: 14px 18px; background: var(--h3c-surface, #1d2027); border-bottom: 1px solid var(--h3c-border-strong, #414754);
}
.h3cd-title-wrap { min-width: 0; display: flex; flex-direction: column; gap: 2px; }
.h3cd-title { margin: 0; font-size: 16px; font-weight: 600; color: var(--h3c-text-strong, #f0f3f8); }
.h3cd-subtitle { font-size: 12px; color: var(--h3b-muted, #aab1bd); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

.h3cd-body {
  flex: 1 1 auto; overflow-y: auto; padding: 16px 18px;
  display: flex; flex-direction: column; gap: 12px;
}
.h3cd-grid {
  display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px 12px;
}
.h3cd-field {
  display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: #c5ccd8;
}
.h3cd-field.h3cd-span-2 { grid-column: 1 / -1; }
.h3cd-field input[type="text"],
.h3cd-field input[type="number"],
.h3cd-field select {
  width: 100%; min-height: 32px; padding: 6px 10px;
  background: var(--h3c-surface-recessed, #12151b); color: var(--h3c-text, #dfe3ea);
  border: 1px solid var(--h3c-border-strong, #414754); border-radius: var(--h3c-control-radius, 6px);
  font: 13px/1.3 system-ui, sans-serif; color-scheme: dark;
}
.h3cd-checks {
  display: flex; flex-direction: column; gap: 6px;
  padding: 10px 12px; background: var(--h3c-surface-recessed, #12151b);
  border: 1px solid var(--h3c-border-strong, #414754); border-radius: var(--h3c-control-radius, 6px);
}
.h3cd-check {
  display: flex; align-items: center; gap: 8px; font-size: 13px; color: var(--h3c-text, #dfe3ea); cursor: pointer;
}
.h3cd-check.is-disabled { color: #8c95a6; cursor: default; }
.h3cd-check input[type="checkbox"] { width: 15px; height: 15px; accent-color: var(--h3b-accent); }
.h3cd-kinds-fieldset {
  margin: 0; padding: 10px 12px;
  background: var(--h3c-surface-recessed, #12151b);
  border: 1px solid var(--h3c-border-strong, #414754); border-radius: var(--h3c-control-radius, 6px);
  display: flex; flex-direction: column; gap: 8px;
}
.h3cd-kinds-legend {
  padding: 0 4px; font-size: 12px; font-weight: 600; color: #c5ccd8;
}
.h3cd-kinds-grid {
  display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 6px 12px;
}
.h3cd-kinds-divider {
  border-top: 1px solid var(--h3c-border-strong, #303642); padding-top: 8px;
}

.h3cd-section-title {
  margin: 4px 0 0; font-size: 12px; font-weight: 600; text-transform: uppercase;
  letter-spacing: 0.04em; color: #aab1bd;
}

.h3cd-result {
  padding: 10px 12px; border-radius: 6px; font-size: 13px;
  background: #14221a; border: 1px solid #264d36; color: #d5f2df;
  display: flex; flex-direction: column; gap: 6px;
}
.h3cd-result[data-preview="true"] {
  background: #152131; border-color: #345680; color: #dce9ff;
}
.h3cd-result[data-error="true"] {
  background: #2b1719; border-color: #6b2930; color: #ffd4d8;
}
.h3cd-result-path {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px;
  word-break: break-all; color: #f0f3f8;
}
.h3cd-result-pairs { font-size: 12px; color: inherit; }
.h3cd-result-pairs[data-has-orphans="true"] { color: #f8e2b5; }
.h3cd-result-splits { font-size: 12px; color: #c5ccd8; }
.h3cd-skipped-projects {
  margin-top: 2px; padding: 8px 10px; border-radius: 5px; font-size: 12px;
  background: #2a2112; border: 1px solid #6b5224; color: #f8e2b5;
  display: flex; flex-direction: column; gap: 4px;
}
.h3cd-skipped-projects-list {
  margin: 0; padding-left: 16px; display: flex; flex-direction: column; gap: 2px;
}
.h3cd-skip-summary {
  display: flex; flex-wrap: wrap; gap: 6px; margin-top: 2px;
}
.h3cd-skip-chip {
  display: inline-flex; align-items: center; gap: 4px; padding: 2px 8px;
  border-radius: 999px; font-size: 12px;
  background: rgba(15, 20, 28, 0.72); border: 1px solid rgba(255, 255, 255, 0.16); color: #e4eaf3;
}
.h3cd-skip-details {
  margin-top: 2px; font-size: 12px; color: #d6dde8;
}
.h3cd-skip-details summary {
  cursor: pointer; font-weight: 500; color: #e8eef7;
}
.h3cd-skip-list {
  margin: 6px 0 0; padding-left: 16px; max-height: 160px; overflow-y: auto;
  display: flex; flex-direction: column; gap: 3px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11px; color: #d6dde8;
}

.h3cd-foot {
  flex: 0 0 auto; display: flex; align-items: center; justify-content: flex-end; gap: 8px;
  padding: 12px 18px; background: var(--h3c-surface-low, #181c23); border-top: 1px solid var(--h3c-border-strong, #414754);
}
.h3cd-btn {
  min-height: 32px; padding: 6px 12px; border-radius: var(--h3c-control-radius, 6px); cursor: pointer;
  border: 1px solid var(--h3b-line, #3a414d); background: var(--h3b-bg, #252a33); color: var(--h3b-text, #dfe3ea);
  font: 500 13px/1.2 system-ui, sans-serif;
}
.h3cd-btn:hover:not(:disabled) { background: var(--h3b-hover, #2e343f); border-color: var(--h3b-hover-line, #4b5363); }
.h3cd-btn:disabled { opacity: 0.55; cursor: default; }
.h3cd-btn-primary {
  background: var(--h3b-accent, #3d6bb8); border-color: var(--h3b-accent-line, #5283d6); color: #ffffff; font-weight: 600;
}
.h3cd-btn-primary:hover:not(:disabled) { background: var(--h3b-accent-hover, #335ea6); border-color: var(--h3b-accent-hover-line, #6b97e0); }
.h3cd-btn-close {
  min-width: 30px; min-height: 30px; padding: 0; font-size: 18px; line-height: 1;
  border-color: transparent; background: transparent; color: var(--h3b-muted, #aab1bd);
}
.h3cd-btn-close:hover:not(:disabled) { background: var(--h3b-hover, #2e343f); border-color: transparent; color: var(--h3c-text-strong, #f0f3f8); }

@media (max-width: 520px) {
  .h3cd-grid { grid-template-columns: 1fr; }
}
`;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function ensureStyles() {
  ensureFocusStyle();
  ensureThemeStyle();
  if (typeof document === 'undefined' || !document.head) return;
  if (document.getElementById?.(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

export function parseTagList(raw) {
  if (!raw || typeof raw !== 'string') return [];
  const seen = new Set();
  const out = [];
  for (const part of raw.split(',')) {
    const cleaned = part.trim();
    if (!cleaned) continue;
    const key = cleaned.toLowerCase();
    if (!seen.has(key)) {
      seen.add(key);
      out.push(cleaned);
    }
  }
  return out;
}

const TAKE_KINDS = Object.freeze(['box', 'layer', 'bridge', 'patch']);
const DEFAULT_TAKE_KINDS = new Set(['box', 'layer']);
const TAKE_KIND_LABELS = Object.freeze({
  box: 'Clips',
  layer: 'Layers',
  bridge: 'Bridges',
  patch: 'Patches',
});
const TAKE_KIND_SINGULAR_LABELS = Object.freeze({
  box: 'Clip',
  layer: 'Layer',
  bridge: 'Bridge',
  patch: 'Patch',
});
const TAKE_KINDS_TITLE = 'Take kinds to include';
const INCLUDE_PARTIAL_PATCHES_LABEL = 'Include partial-window patches (requires Patches)';
const NO_KINDS_SELECTED_ERROR = 'Select at least one take kind to preview or export.';
const PREVIEW_ACTION = 'Preview';
const PREVIEWING_ACTION = 'Previewing…';
const SKIP_REASON_LABELS = Object.freeze({
  active_only: 'Archived take (active only)',
  unreadable_entry: 'Unreadable metadata',
  imported_no_latents: 'Imported clip (no training data)',
  partial_patch_latent: 'Partial-window patch',
  excluded_kind: 'Excluded take kind',
  missing_latent: 'Missing training data file',
  duplicate_created: 'Duplicate take',
  rating_below_min: 'Below minimum rating',
  missing_required_tag: 'Missing required tag',
  excluded_tag: 'Excluded tag',
  not_continuation: 'Not a continuation clip',
  invalid_safetensors_header: 'Corrupt training data header',
  missing_video_tensor: 'Missing video tensor',
});
const SKIPPED_PROJECT_REASON_LABELS = Object.freeze({
  no_sequence: 'No rendered sequence',
  missing_sequence_folder: 'Sequence folder missing',
  project_not_found: 'Project not found',
});

function formatTakeKind(kind) {
  const key = String(kind ?? '').trim();
  if (!key) return 'Unknown';
  return TAKE_KIND_SINGULAR_LABELS[key] ?? key;
}

function formatSkipReason(reason) {
  const key = String(reason ?? '').trim();
  if (!key) return 'Unknown reason';
  return SKIP_REASON_LABELS[key] ?? key;
}

function formatSkippedProjectReason(reason) {
  const key = String(reason ?? '').trim();
  if (!key) return 'Unavailable';
  return SKIPPED_PROJECT_REASON_LABELS[key] ?? key;
}

function groupSkipReasons(skippedEntries) {
  const counts = new Map();
  for (const item of skippedEntries) {
    const reason = String(item?.reason ?? 'unknown').trim() || 'unknown';
    counts.set(reason, (counts.get(reason) ?? 0) + 1);
  }
  return [...counts.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
}

export class DatasetExportDialog {
  constructor() {
    this.dialog = null;
    this.focusManager = null;
    this.announcer = null;
    this.isOpen = false;
    this._exporting = false;
    this._idPrefix = `h3cd-${++nextDatasetDialogId}`;
  }

  open({
    mode = 'project',
    label = '',
    onExport,
    onSuccess = null,
    onClose = null,
  } = {}) {
    if (typeof onExport !== 'function') {
      throw new Error('DatasetExportDialog.open requires an onExport handler.');
    }
    this.close();
    ensureStyles();

    const isCorpus = mode === 'corpus' || mode === 'folder';
    const titleId = `${this._idPrefix}-title`;
    const dialog = el('dialog', 'h3cd-dialog');
    dialog.setAttribute('data-h3c-surface', '');
    dialog.setAttribute('aria-modal', 'true');
    dialog.setAttribute('aria-labelledby', titleId);
    dialog.dataset.mode = mode;

    const head = el('div', 'h3cd-head');
    const titleWrap = el('div', 'h3cd-title-wrap');
    const heading = el('h2', 'h3cd-title', isCorpus ? 'Export Training Corpus' : 'Export Training Dataset');
    heading.id = titleId;
    const subtitle = el('div', 'h3cd-subtitle', label || (isCorpus ? 'Multi-project corpus' : 'Active project'));
    titleWrap.append(heading, subtitle);
    const closeX = el('button', 'h3cd-btn h3cd-btn-close', '×');
    closeX.type = 'button';
    closeX.setAttribute('aria-label', 'Close dataset export dialog');
    closeX.addEventListener('click', () => this.close());
    head.append(titleWrap, closeX);

    const body = el('div', 'h3cd-body');
    const grid = el('div', 'h3cd-grid');

    const makeField = (labelText, control, spanTwo = false) => {
      const wrap = el('label', spanTwo ? 'h3cd-field h3cd-span-2' : 'h3cd-field');
      wrap.append(el('span', null, labelText), control);
      return wrap;
    };

    const outputInput = Object.assign(el('input'), {
      type: 'text',
      placeholder: isCorpus ? DATASET_EXPORT_COPY.outputDirPlaceholderCorpus : DATASET_EXPORT_COPY.outputDirPlaceholderProject,
    });
    outputInput.setAttribute('data-dataset-field', 'output_dir');

    const ratingSelect = el('select');
    ratingSelect.setAttribute('data-dataset-field', 'min_rating');
    for (const [val, text] of [
      ['0', '0+ (All takes)'],
      ['1', '1+ stars'],
      ['2', '2+ stars'],
      ['3', '3+ stars'],
      ['4', '4+ stars'],
      ['5', '5 stars only'],
    ]) {
      const opt = el('option', null, text);
      opt.value = val;
      ratingSelect.append(opt);
    }
    ratingSelect.value = '0';

    const linkModeSelect = el('select');
    linkModeSelect.setAttribute('data-dataset-field', 'link_mode');
    for (const [val, text] of [
      ['hardlink', DATASET_EXPORT_COPY.linkFastOption],
      ['copy', DATASET_EXPORT_COPY.copyOption],
    ]) {
      const opt = el('option', null, text);
      opt.value = val;
      linkModeSelect.append(opt);
    }
    linkModeSelect.value = 'hardlink';

    const reqTagsInput = Object.assign(el('input'), {type: 'text', placeholder: 'e.g. keeper, hero'});
    reqTagsInput.setAttribute('data-dataset-field', 'required_tags');

    const excTagsInput = Object.assign(el('input'), {type: 'text', placeholder: 'e.g. blurry, test'});
    excTagsInput.setAttribute('data-dataset-field', 'excluded_tags');

    grid.append(
      makeField(DATASET_EXPORT_COPY.outputDirLabel, outputInput, true),
      makeField('Minimum rating', ratingSelect),
      makeField(DATASET_EXPORT_COPY.fileLinkModeLabel, linkModeSelect),
      makeField('Required tags (comma-separated)', reqTagsInput),
      makeField('Excluded tags (comma-separated)', excTagsInput),
    );
    body.append(grid);

    const makeCheck = (fieldName, labelText, checked) => {
      const wrap = el('label', 'h3cd-check');
      const input = Object.assign(el('input'), {type: 'checkbox', checked});
      input.setAttribute('data-dataset-field', fieldName);
      wrap.append(input, el('span', null, labelText));
      return {wrap, input};
    };

    const kindsFieldset = el('fieldset', 'h3cd-kinds-fieldset');
    kindsFieldset.append(el('legend', 'h3cd-kinds-legend', TAKE_KINDS_TITLE));
    const kindsGrid = el('div', 'h3cd-kinds-grid');
    const kindInputs = new Map();
    for (const kind of TAKE_KINDS) {
      const wrap = el('label', 'h3cd-check');
      const input = Object.assign(el('input'), {
        type: 'checkbox',
        value: kind,
        checked: DEFAULT_TAKE_KINDS.has(kind),
      });
      input.setAttribute('data-dataset-field', 'include_kinds');
      input.setAttribute('data-dataset-kind', kind);
      wrap.append(input, el('span', null, TAKE_KIND_LABELS[kind] ?? kind));
      kindsGrid.append(wrap);
      kindInputs.set(kind, input);
    }
    const partialWrap = el('div', 'h3cd-kinds-divider');
    const includePartialPatches = makeCheck(
      'include_partial_patches',
      INCLUDE_PARTIAL_PATCHES_LABEL,
      false,
    );
    const syncPartialPatchesState = () => {
      const patchEnabled = Boolean(kindInputs.get('patch')?.checked);
      includePartialPatches.input.disabled = !patchEnabled;
      if (!patchEnabled) includePartialPatches.input.checked = false;
      includePartialPatches.wrap.classList.toggle('is-disabled', !patchEnabled);
    };
    kindInputs.get('patch')?.addEventListener('change', syncPartialPatchesState);
    syncPartialPatchesState();
    partialWrap.append(includePartialPatches.wrap);
    kindsFieldset.append(kindsGrid, partialWrap);
    body.append(kindsFieldset);

    const checks = el('div', 'h3cd-checks');
    const activeOnly = makeCheck('active_only', DATASET_EXPORT_COPY.activeOnlyLabel, false);
    const continuationOnly = makeCheck('continuation_only', DATASET_EXPORT_COPY.continuationOnlyLabel, false);
    const includeLineageParents = makeCheck('include_lineage_parents', DATASET_EXPORT_COPY.includeLineageParentsLabel, true);
    const includeVideo = makeCheck('include_video', DATASET_EXPORT_COPY.includeVideoLabel, true);
    const includeOverlap = makeCheck('include_overlap', DATASET_EXPORT_COPY.includeOverlapLabel, true);
    const overwrite = makeCheck('overwrite', DATASET_EXPORT_COPY.overwriteLabel, false);
    checks.append(activeOnly.wrap, continuationOnly.wrap, includeLineageParents.wrap, includeVideo.wrap, includeOverlap.wrap, overwrite.wrap);
    body.append(checks);

    const testFractionInput = Object.assign(el('input'), {
      type: 'number',
      min: '0',
      max: '0.5',
      step: '0.05',
      value: '0.25',
    });
    testFractionInput.setAttribute('data-dataset-field', 'test_fraction');

    const splitSeedInput = Object.assign(el('input'), {
      type: 'number',
      step: '1',
      value: '42',
    });
    splitSeedInput.setAttribute('data-dataset-field', 'split_seed');

    const splitSection = el('div', 'h3cd-splits-section');
    splitSection.append(el('div', 'h3cd-section-title', 'Train / Test Sequence Split'));
    const splitGrid = el('div', 'h3cd-grid');
    splitGrid.append(
      makeField('Test fraction (0.0 – 0.5)', testFractionInput),
      makeField('Split seed', splitSeedInput),
    );
    splitSection.append(splitGrid);
    splitSection.hidden = !isCorpus;
    body.append(splitSection);

    const resultBox = el('div', 'h3cd-result');
    resultBox.hidden = true;
    body.append(resultBox);

    const foot = el('div', 'h3cd-foot');
    const cancelBtn = el('button', 'h3cd-btn', 'Cancel');
    cancelBtn.type = 'button';
    cancelBtn.addEventListener('click', () => this.close());

    const previewBtn = el('button', 'h3cd-btn', PREVIEW_ACTION);
    previewBtn.type = 'button';
    previewBtn.setAttribute('data-dataset-action', 'preview');

    const exportBtn = el('button', 'h3cd-btn h3cd-btn-primary', 'Export dataset');
    exportBtn.type = 'button';
    exportBtn.setAttribute('data-dataset-action', 'submit');

    const renderSkipDiagnostics = (res) => {
      const skippedProjects = Array.isArray(res?.skipped_projects) ? res.skipped_projects : [];
      if (skippedProjects.length) {
        const notice = el('div', 'h3cd-skipped-projects');
        notice.setAttribute('data-dataset-skipped-projects', 'true');
        notice.append(
          el(
            'div',
            null,
            `Skipped ${skippedProjects.length} unrendered ${skippedProjects.length === 1 ? 'project' : 'projects'}:`,
          ),
        );
        const list = el('ul', 'h3cd-skipped-projects-list');
        for (const proj of skippedProjects) {
          const title = proj?.title || proj?.id || 'Untitled project';
          const seqPart = proj?.sequence ? ` (${proj.sequence})` : '';
          const reasonLabel = formatSkippedProjectReason(proj?.reason);
          list.append(el('li', null, `${title}${seqPart} — ${reasonLabel}`));
        }
        notice.append(list);
        resultBox.append(notice);
      }

      const skippedEntries = Array.isArray(res?.skipped) ? res.skipped : [];
      if (skippedEntries.length) {
        const grouped = groupSkipReasons(skippedEntries);
        const summaryRow = el('div', 'h3cd-skip-summary');
        summaryRow.setAttribute('data-dataset-skip-summary', 'true');
        for (const [reason, count] of grouped) {
          const chip = el('span', 'h3cd-skip-chip', `${formatSkipReason(reason)}: ${count}`);
          chip.setAttribute('data-skip-reason', reason);
          summaryRow.append(chip);
        }
        resultBox.append(summaryRow);

        const details = el('details', 'h3cd-skip-details');
        details.setAttribute('data-dataset-skip-details', 'true');
        details.append(
          el('summary', null, `Skipped take details (${skippedEntries.length})`),
        );
        const list = el('ul', 'h3cd-skip-list');
        for (const item of skippedEntries) {
          const stem = item?.stem || item?.source_folder || item?.created || 'unknown';
          const kind = formatTakeKind(item?.kind);
          const seq = item?.sequence ? ` · ${item.sequence}` : '';
          const reason = formatSkipReason(item?.reason);
          list.append(el('li', null, `${stem} [${kind}]${seq} — ${reason}`));
        }
        details.append(list);
        resultBox.append(details);
      }
    };

    const runAction = async ({dryRun = false} = {}) => {
      if (this._exporting) return;

      const selectedKinds = TAKE_KINDS.filter((kind) => Boolean(kindInputs.get(kind)?.checked));
      if (!selectedKinds.length) {
        const errorText = NO_KINDS_SELECTED_ERROR;
        resultBox.hidden = false;
        resultBox.removeAttribute('data-preview');
        resultBox.setAttribute('data-error', 'true');
        resultBox.replaceChildren(el('div', null, errorText));
        this.announcer?.announce(errorText, {politeness: 'assertive'});
        return;
      }

      this._exporting = true;
      previewBtn.disabled = true;
      exportBtn.disabled = true;
      if (dryRun) {
        previewBtn.textContent = PREVIEWING_ACTION;
      } else {
        exportBtn.textContent = 'Exporting…';
      }
      resultBox.hidden = true;
      resultBox.removeAttribute('data-error');
      resultBox.removeAttribute('data-preview');
      resultBox.replaceChildren();

      const patchChecked = selectedKinds.includes('patch');
      const payload = {
        min_rating: Math.max(0, Math.min(5, Math.trunc(Number(ratingSelect.value) || 0))),
        active_only: Boolean(activeOnly.input.checked),
        continuation_only: Boolean(continuationOnly.input.checked),
        include_lineage_parents: Boolean(includeLineageParents.input.checked),
        include_kinds: selectedKinds,
        include_partial_patches: Boolean(patchChecked && includePartialPatches.input.checked),
        include_video: Boolean(includeVideo.input.checked),
        include_overlap: Boolean(includeOverlap.input.checked),
        link_mode: linkModeSelect.value || 'hardlink',
        overwrite: Boolean(overwrite.input.checked),
      };
      if (dryRun) payload.dry_run = true;
      const outDir = outputInput.value.trim();
      if (outDir) payload.output_dir = outDir;
      const reqTags = parseTagList(reqTagsInput.value);
      if (reqTags.length) payload.required_tags = reqTags;
      const excTags = parseTagList(excTagsInput.value);
      if (excTags.length) payload.excluded_tags = excTags;
      if (isCorpus) {
        const frac = Number(testFractionInput.value);
        const seed = Number(splitSeedInput.value);
        payload.test_fraction = Number.isFinite(frac) ? frac : 0.25;
        payload.split_seed = Number.isFinite(seed) ? Math.trunc(seed) : 42;
      }

      try {
        const res = await onExport(payload);
        if (this.dialog !== dialog) return;
        const isPreview = dryRun || Boolean(res?.dry_run);
        const exported = res?.sample_count ?? 0;
        const skipped = res?.skipped_count ?? 0;
        const lineageParents = Number(res?.lineage_parent_count ?? 0);
        const verifiedPairs = Number(res?.verified_pair_count ?? 0);
        const orphaned = Number(res?.orphaned_continuation_count ?? 0);
        const dest = res?.output_dir ?? '';
        resultBox.hidden = false;
        resultBox.removeAttribute('data-error');
        if (isPreview) {
          resultBox.setAttribute('data-preview', 'true');
        } else {
          resultBox.removeAttribute('data-preview');
        }
        const sampleWord = exported === 1 ? 'sample' : 'samples';
        const summaryText = isPreview
          ? `Preview: ${exported} ${sampleWord} would be exported (${skipped} skipped). No files written.`
          : `Exported ${exported} ${sampleWord} (${skipped} skipped).`;
        resultBox.append(
          el('div', null, summaryText),
        );
        const hasPairCounts =
          res?.verified_pair_count !== undefined
          || res?.lineage_parent_count !== undefined
          || res?.orphaned_continuation_count !== undefined;
        let pairSummaryText = '';
        if (hasPairCounts && (verifiedPairs > 0 || lineageParents > 0 || orphaned > 0)) {
          const parts = [`${verifiedPairs} verified ${verifiedPairs === 1 ? 'pair' : 'pairs'}`];
          if (lineageParents > 0) {
            parts.push(`${lineageParents} parent ${lineageParents === 1 ? 'clip' : 'clips'} included for pairs`);
          }
          if (orphaned > 0) {
            parts.push(`${orphaned} ${orphaned === 1 ? 'continuation' : 'continuations'} missing parent clip`);
          }
          pairSummaryText = `${parts.join(' · ')}.`;
          const pairsEl = el('div', 'h3cd-result-pairs', pairSummaryText);
          if (orphaned > 0) pairsEl.setAttribute('data-has-orphans', 'true');
          resultBox.append(pairsEl);
        }
        if (dest) {
          resultBox.append(el('div', 'h3cd-result-path', isPreview ? `Target folder: ${dest}` : dest));
        }
        if (res?.splits && typeof res.splits === 'object') {
          const trainSeqs = Array.isArray(res.splits.train_sequences) ? res.splits.train_sequences : [];
          const testSeqs = Array.isArray(res.splits.test_sequences) ? res.splits.test_sequences : [];
          const trainCount = res.splits.counts?.train ?? 0;
          const testCount = res.splits.counts?.test ?? 0;
          const splitText = `Splits — Train: ${trainSeqs.length} seq (${trainCount} samples)${trainSeqs.length ? ` [${trainSeqs.join(', ')}]` : ''} · Test: ${testSeqs.length} seq (${testCount} samples)${testSeqs.length ? ` [${testSeqs.join(', ')}]` : ''}`;
          resultBox.append(el('div', 'h3cd-result-splits', splitText));
        }
        renderSkipDiagnostics(res);
        this.announcer?.announce(
          pairSummaryText ? `${summaryText} ${pairSummaryText}` : summaryText,
          {politeness: 'polite'},
        );
        if (!isPreview) {
          onSuccess?.(res);
        }
      } catch (err) {
        if (this.dialog !== dialog) return;
        const errorText = formatUserError(err, DATASET_EXPORT_COPY.defaultError);
        resultBox.hidden = false;
        resultBox.removeAttribute('data-preview');
        resultBox.setAttribute('data-error', 'true');
        resultBox.append(el('div', null, errorText));
        this.announcer?.announce(errorText, {politeness: 'assertive'});
      } finally {
        if (this.dialog !== dialog) return;
        this._exporting = false;
        previewBtn.disabled = false;
        exportBtn.disabled = false;
        previewBtn.textContent = PREVIEW_ACTION;
        exportBtn.textContent = 'Export dataset';
      }
    };

    previewBtn.addEventListener('click', () => runAction({dryRun: true}));
    exportBtn.addEventListener('click', () => runAction({dryRun: false}));
    foot.append(cancelBtn, previewBtn, exportBtn);
    dialog.append(head, body, foot);
    this.announcer = createLiveAnnouncer({container: dialog});

    this._onClose = onClose;
    this.dialog = dialog;
    this.isOpen = true;
    this._dialogController = openAccessibleModalDialog(dialog, {
      mount: typeof document !== 'undefined' ? document.body : null,
      initialFocus: outputInput,
      stopKeydownPropagation: true,
      removeOnClose: true,
      onClose: () => this._finishClose(),
    });
    this.focusManager = this._dialogController.focusManager;
    return dialog;
  }

  _finishClose() {
    if (!this.dialog) return;
    const onClose = this._onClose;
    this.dialog = null;
    this._onClose = null;
    this._dialogController = null;
    this.focusManager = null;
    this.isOpen = false;
    this._exporting = false;
    this.announcer?.destroy?.();
    this.announcer = null;
    onClose?.();
  }

  close() {
    if (!this.dialog) return;
    const controller = this._dialogController;
    this._dialogController = null;
    if (controller) {
      controller.close({restoreFocus: true});
    } else {
      const dialog = this.dialog;
      try {
        if (typeof dialog.close === 'function' && dialog.open) dialog.close();
      } catch {
        dialog.open = false;
      }
      dialog.remove?.();
      this._finishClose();
    }
  }

  destroy() {
    this.close();
  }
}
