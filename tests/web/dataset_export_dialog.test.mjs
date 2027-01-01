import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {findAll, installDom} from './fake_dom.mjs';
import {ProjectStoreClient} from '../../web/h3c_project_store.mjs';
import {DATASET_EXPORT_COPY} from '../../web/h3c_copy.mjs';
import {DatasetExportDialog, parseTagList} from '../../web/h3c_dataset_export_dialog.mjs';
import {DialoguePanel} from '../../web/h3c_dialogue.mjs';
import {LibraryManager} from '../../web/h3c_library_manager.mjs';
import {Studio} from '../../web/h3c_studio.mjs';

installDom();
const baseCreateElement = document.createElement;
document.createElement = (tag) => {
  const node = baseCreateElement(tag);
  if (tag === 'dialog') {
    node.showModal = () => { node.open = true; node.setAttribute('open', ''); };
    node.close = () => { node.open = false; node.removeAttribute('open'); };
  }
  node.matches = (selector) => {
    if (selector.startsWith('.')) return node.classList.contains(selector.slice(1));
    return String(tag).toLowerCase() === selector.toLowerCase();
  };
  node.closest = (selector) => {
    let cur = node;
    while (cur) {
      if (cur.matches?.(selector)) return cur;
      cur = cur.parentNode;
    }
    return null;
  };
  const baseDispatch = node.dispatchEvent.bind(node);
  node.dispatchEvent = (event) => {
    if (event && !event.target) event.target = node;
    return baseDispatch(event);
  };
  if (node.style && typeof node.style.removeProperty !== 'function') {
    node.style.removeProperty = (k) => { delete node.style[k]; };
    node.style.setProperty = (k, v) => { node.style[k] = v; };
  }
  node.querySelectorAll = (selector) => findAll(node, (child) => child !== node && Boolean(child.matches?.(selector)));
  node.querySelector = (selector) => node.querySelectorAll(selector)[0] ?? null;
  return node;
};

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

test('parseTagList trims, deduplicates case-insensitively, and drops blanks', () => {
  assert.deepEqual(parseTagList(' keeper, Hero , KEEPER, , alt '), ['keeper', 'Hero', 'alt']);
  assert.deepEqual(parseTagList(''), []);
});

test('ProjectStoreClient.exportDataset routes single-project, multi-project, and folder exports', async () => {
  const calls = [];
  const fetchImpl = async (url, init) => {
    calls.push({url, method: init?.method ?? 'GET', body: init?.body ? JSON.parse(init.body) : null});
    return {
      ok: true,
      status: 200,
      text: async () => JSON.stringify({ok: true, output_dir: '/out/h3_datasets/test', sample_count: 4, skipped_count: 1}),
    };
  };
  const client = new ProjectStoreClient({fetchImpl});
  client.bind('proj_1', 1, 'sig');

  await client.exportDataset({min_rating: 4, required_tags: ['keeper']});
  await client.exportDataset({projectIds: ['proj_1', 'proj_2'], test_fraction: 0.3, split_seed: 9});
  await client.exportDataset({folder: 'Curated', min_rating: 3});

  assert.equal(calls.length, 3);
  assert.equal(calls[0].url, '/h3c/projects/proj_1/export-dataset');
  assert.deepEqual(calls[0].body, {min_rating: 4, required_tags: ['keeper']});

  assert.equal(calls[1].url, '/h3c/datasets/export');
  assert.deepEqual(calls[1].body, {project_ids: ['proj_1', 'proj_2'], test_fraction: 0.3, split_seed: 9});

  assert.equal(calls[2].url, '/h3c/datasets/export');
  assert.deepEqual(calls[2].body, {folder: 'Curated', min_rating: 3});
});

test('DatasetExportDialog collects options, displays split summary on success, and surfaces errors', async () => {
  const submitted = [];
  const dialogCtrl = new DatasetExportDialog();
  const dialog = dialogCtrl.open({
    mode: 'corpus',
    label: '2 selected projects',
    onExport: async (payload) => {
      submitted.push(payload);
      if (payload.output_dir === 'fail_me') throw new Error('Destination exists');
      return {
        ok: true,
        sample_count: 5,
        skipped_count: 2,
        output_dir: '/out/h3_datasets/my_corpus',
        splits: {
          train_sequences: ['seq_a'],
          test_sequences: ['seq_b'],
          counts: {train: 3, test: 2},
        },
      };
    },
  });

  const field = (name) => findAll(dialog, (n) => n.getAttribute?.('data-dataset-field') === name)[0];
  field('output_dir').value = 'my_corpus';
  field('min_rating').value = '4';
  field('required_tags').value = 'keeper, hero';
  field('excluded_tags').value = 'blurry';
  field('continuation_only').checked = true;
  field('include_video').checked = false;
  field('test_fraction').value = '0.3';
  field('split_seed').value = '17';

  const submitBtn = findAll(dialog, (n) => n.getAttribute?.('data-dataset-action') === 'submit')[0];
  submitBtn.click();
  await flush();

  assert.equal(submitted.length, 1);
  assert.deepEqual(submitted[0], {
    output_dir: 'my_corpus',
    min_rating: 4,
    required_tags: ['keeper', 'hero'],
    excluded_tags: ['blurry'],
    active_only: false,
    continuation_only: true,
    include_lineage_parents: true,
    include_kinds: ['box', 'layer'],
    include_partial_patches: false,
    include_video: false,
    include_overlap: true,
    link_mode: 'hardlink',
    overwrite: false,
    test_fraction: 0.3,
    split_seed: 17,
  });

  const resultBox = dialog.querySelector('.h3cd-result');
  assert.equal(resultBox.hidden, false);
  assert.match(resultBox.textContent, /Exported 5 samples \(2 skipped\)/);
  assert.match(resultBox.textContent, /\/out\/h3_datasets\/my_corpus/);
  assert.match(resultBox.textContent, /Train: 1 seq \(3 samples\) \[seq_a\]/);
  assert.match(resultBox.textContent, /Test: 1 seq \(2 samples\) \[seq_b\]/);

  // Pair & orphan summary rendering
  const pairDialogCtrl = new DatasetExportDialog();
  const pairDialog = pairDialogCtrl.open({
    mode: 'project',
    label: 'Demo',
    onExport: async () => ({
      ok: true,
      sample_count: 8,
      skipped_count: 1,
      lineage_parent_count: 4,
      verified_pair_count: 4,
      orphaned_continuation_count: 1,
      output_dir: '/out/h3_datasets/pairs',
    }),
  });
  findAll(pairDialog, (n) => n.getAttribute?.('data-dataset-action') === 'submit')[0].click();
  await flush();
  const pairResultBox = pairDialog.querySelector('.h3cd-result');
  const pairLine = findAll(pairResultBox, (n) => n.className === 'h3cd-result-pairs')[0];
  assert.ok(pairLine);
  assert.equal(pairLine.getAttribute('data-has-orphans'), 'true');
  assert.match(pairResultBox.textContent, /4 verified pairs/);
  assert.match(pairResultBox.textContent, /4 parent clips included for pairs/);
  assert.match(pairResultBox.textContent, /1 continuation missing parent clip/);
  pairDialogCtrl.destroy();

  // Error case stays open and displays error banner
  field('output_dir').value = 'fail_me';
  submitBtn.click();
  await flush();
  assert.equal(dialogCtrl.isOpen, true);
  assert.equal(resultBox.getAttribute('data-error'), 'true');
  assert.match(resultBox.textContent, /Destination exists/);

  dialogCtrl.destroy();
});

test('DatasetExportDialog exposes include_lineage_parents toggle (default true) for Preview and Export across modes', async () => {
  assert.doesNotMatch(
    DATASET_EXPORT_COPY.continuationOnlyLabel,
    /includes parent|always/i,
    'continuationOnlyLabel must not claim parent clips are unconditionally included',
  );
  assert.ok(DATASET_EXPORT_COPY.includeLineageParentsLabel, 'includeLineageParentsLabel is defined');
  assert.doesNotMatch(DATASET_EXPORT_COPY.includeLineageParentsLabel, /carried_from|lineage/i);

  for (const mode of ['project', 'corpus', 'folder']) {
    const payloads = [];
    const dialogCtrl = new DatasetExportDialog();
    const dialog = dialogCtrl.open({
      mode,
      label: `Mode: ${mode}`,
      onExport: async (payload) => {
        payloads.push(payload);
        if (payload.include_lineage_parents) {
          return {
            ok: true,
            dry_run: Boolean(payload.dry_run),
            sample_count: 6,
            skipped_count: 1,
            verified_pair_count: 2,
            lineage_parent_count: 2,
            orphaned_continuation_count: 0,
            output_dir: `/out/h3_datasets/${mode}`,
          };
        }
        return {
          ok: true,
          dry_run: Boolean(payload.dry_run),
          sample_count: 4,
          skipped_count: 3,
          verified_pair_count: 0,
          lineage_parent_count: 0,
          orphaned_continuation_count: 2,
          output_dir: `/out/h3_datasets/${mode}`,
        };
      },
    });

    const lineageCheck = findAll(dialog, (n) => n.getAttribute?.('data-dataset-field') === 'include_lineage_parents')[0];
    assert.ok(lineageCheck, `include_lineage_parents checkbox rendered in ${mode} mode`);
    assert.equal(lineageCheck.checked, true, `include_lineage_parents defaults to true in ${mode} mode`);
    assert.equal(lineageCheck.parentNode?.textContent, DATASET_EXPORT_COPY.includeLineageParentsLabel);

    const previewBtn = findAll(dialog, (n) => n.getAttribute?.('data-dataset-action') === 'preview')[0];
    const submitBtn = findAll(dialog, (n) => n.getAttribute?.('data-dataset-action') === 'submit')[0];

    // Default state (true) sends include_lineage_parents: true for Preview and Export
    previewBtn.click();
    await flush();
    submitBtn.click();
    await flush();
    assert.equal(payloads.length, 2);
    assert.equal(payloads[0].dry_run, true);
    assert.equal(payloads[0].include_lineage_parents, true);
    assert.equal(payloads[1].dry_run, undefined);
    assert.equal(payloads[1].include_lineage_parents, true);

    const resultBox = dialog.querySelector('.h3cd-result');
    assert.match(resultBox.textContent, /2 verified pairs/);
    assert.match(resultBox.textContent, /2 parent clips included for pairs/);

    // Unchecked state (false) sends include_lineage_parents: false for Preview and Export
    lineageCheck.checked = false;
    previewBtn.click();
    await flush();
    assert.equal(payloads[2].dry_run, true);
    assert.equal(payloads[2].include_lineage_parents, false);
    const orphanLine = findAll(resultBox, (n) => n.className === 'h3cd-result-pairs')[0];
    assert.ok(orphanLine);
    assert.equal(orphanLine.getAttribute('data-has-orphans'), 'true');
    assert.match(orphanLine.textContent, /0 verified pairs/);
    assert.match(orphanLine.textContent, /2 continuations missing parent clip/);
    assert.doesNotMatch(orphanLine.textContent, /parent clips? included for pairs/);

    submitBtn.click();
    await flush();
    assert.equal(payloads.length, 4);
    assert.equal(payloads[3].dry_run, undefined);
    assert.equal(payloads[3].include_lineage_parents, false);

    dialogCtrl.destroy();
  }
});

test('DatasetExportDialog exposes include_kinds, dependent include_partial_patches, Preview dry_run, and skip diagnostics', async () => {
  const calls = [];
  let successCalls = 0;
  const dialogCtrl = new DatasetExportDialog();
  const dialog = dialogCtrl.open({
    mode: 'folder',
    label: 'Folder: General',
    onExport: async (payload) => {
      calls.push(payload);
      return {
        ok: true,
        dry_run: Boolean(payload.dry_run),
        sample_count: 4,
        skipped_count: 3,
        output_dir: '/out/h3_datasets/corpus_General',
        splits: {
          train_sequences: ['seq_a', 'seq_b'],
          test_sequences: ['seq_c'],
          counts: {train: 3, test: 1},
        },
        skipped_projects: [
          {id: 'proj_draft', title: 'Unrendered Draft', sequence: null, reason: 'no_sequence'},
          {id: 'proj_imp', title: 'Imported Plan', sequence: 'plan_seq', reason: 'missing_sequence_folder'},
        ],
        skipped: [
          {stem: 'seg_0001', kind: 'box', sequence: 'seq_a', reason: 'rating_below_min'},
          {stem: 'seg_0002', kind: 'bridge', sequence: 'seq_b', reason: 'excluded_kind'},
          {stem: 'seg_0003', kind: 'box', sequence: 'seq_c', reason: 'rating_below_min'},
        ],
      };
    },
    onSuccess: () => { successCalls += 1; },
  });

  const kindBox = (k) => findAll(dialog, (n) => n.getAttribute?.('data-dataset-kind') === k)[0];
  const partialCheck = findAll(dialog, (n) => n.getAttribute?.('data-dataset-field') === 'include_partial_patches')[0];

  // Defaults: box & layer checked; bridge & patch unchecked; partial patches disabled
  assert.equal(kindBox('box').checked, true);
  assert.equal(kindBox('layer').checked, true);
  assert.equal(kindBox('bridge').checked, false);
  assert.equal(kindBox('patch').checked, false);
  assert.equal(partialCheck.disabled, true);

  // Enabling patch enables include_partial_patches; unchecking patch disables & resets it
  kindBox('patch').checked = true;
  kindBox('patch').fire('change');
  assert.equal(partialCheck.disabled, false);
  partialCheck.checked = true;

  kindBox('bridge').checked = true;

  const previewBtn = findAll(dialog, (n) => n.getAttribute?.('data-dataset-action') === 'preview')[0];
  assert.ok(previewBtn, 'Preview button is rendered');
  previewBtn.click();
  await flush();

  assert.equal(calls.length, 1);
  assert.equal(calls[0].dry_run, true);
  assert.deepEqual(calls[0].include_kinds, ['box', 'layer', 'bridge', 'patch']);
  assert.equal(calls[0].include_partial_patches, true);
  assert.equal(successCalls, 0, 'Preview must not invoke onSuccess');

  const resultBox = dialog.querySelector('.h3cd-result');
  assert.equal(resultBox.hidden, false);
  assert.equal(resultBox.getAttribute('data-preview'), 'true');
  assert.match(resultBox.textContent, /Preview: 4 samples would be exported \(3 skipped\)/);
  assert.match(resultBox.textContent, /Skipped 2 unrendered projects/);
  assert.match(resultBox.textContent, /Unrendered Draft — No rendered sequence/);
  assert.match(resultBox.textContent, /Imported Plan \(plan_seq\) — Sequence folder missing/);

  const chips = findAll(resultBox, (n) => n.classList?.contains?.('h3cd-skip-chip'));
  assert.equal(chips.length, 2);
  assert.match(chips[0].textContent, /Below minimum rating: 2/);
  assert.match(chips[1].textContent, /Excluded take kind: 1/);

  const details = findAll(resultBox, (n) => n.tagName === 'DETAILS')[0];
  assert.ok(details, 'Expandable skip details element is rendered');
  assert.match(details.textContent, /seg_0001 \[Clip\] · seq_a — Below minimum rating/);
  assert.match(details.textContent, /seg_0002 \[Bridge\] · seq_b — Excluded take kind/);

  // Unchecking patch disables & unchecks partial patches
  kindBox('patch').checked = false;
  kindBox('patch').fire('change');
  assert.equal(partialCheck.disabled, true);
  assert.equal(partialCheck.checked, false);

  // Unchecking all kinds shows inline error without calling onExport
  kindBox('box').checked = false;
  kindBox('layer').checked = false;
  kindBox('bridge').checked = false;
  previewBtn.click();
  await flush();
  assert.equal(calls.length, 1);
  assert.equal(resultBox.getAttribute('data-error'), 'true');
  assert.match(resultBox.textContent, /Select at least one take kind/);

  dialogCtrl.destroy();
});

test('DatasetExportDialog ignores stale request settlements after close and reopen', async () => {
  const defer = () => {
    let resolve;
    let reject;
    const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
    return {promise, resolve, reject};
  };

  const dialogCtrl = new DatasetExportDialog();
  const req1 = defer();
  let success1 = 0;
  const dialog1 = dialogCtrl.open({
    mode: 'project',
    label: 'Project 1',
    onExport: () => req1.promise,
    onSuccess: () => { success1 += 1; },
  });

  const submit1 = findAll(dialog1, (n) => n.getAttribute?.('data-dataset-action') === 'submit')[0];
  submit1.click();
  assert.equal(dialogCtrl._exporting, true);

  // Close and reopen the reused controller while request #1 is still in flight.
  dialogCtrl.close();
  const req2 = defer();
  let success2 = 0;
  const dialog2 = dialogCtrl.open({
    mode: 'project',
    label: 'Project 2',
    onExport: () => req2.promise,
    onSuccess: () => { success2 += 1; },
  });
  const announcements = [];
  const origAnnounce = dialogCtrl.announcer.announce.bind(dialogCtrl.announcer);
  dialogCtrl.announcer.announce = (msg, opts) => {
    announcements.push({msg, opts});
    return origAnnounce(msg, opts);
  };

  const submit2 = findAll(dialog2, (n) => n.getAttribute?.('data-dataset-action') === 'submit')[0];
  submit2.click();
  assert.equal(dialogCtrl._exporting, true);

  // Settling request #1 must not announce into dialog2, invoke success1, or reset _exporting.
  req1.resolve({ok: true, sample_count: 9, skipped_count: 0, output_dir: '/out/stale'});
  await flush();
  const resultBox2 = dialog2.querySelector('.h3cd-result');
  assert.equal(dialogCtrl._exporting, true, 'Stale resolution must not clear _exporting for active request #2');
  assert.equal(resultBox2.hidden, true, 'Stale resolution must not populate dialog #2 resultBox');
  assert.equal(announcements.length, 0, 'Stale resolution must not announce into dialog #2 live region');
  assert.equal(success1, 0, 'Stale resolution must not invoke onSuccess after close');

  // Settling request #2 completes normally on dialog #2.
  req2.resolve({ok: true, sample_count: 2, skipped_count: 1, output_dir: '/out/fresh'});
  await flush();
  assert.equal(dialogCtrl._exporting, false);
  assert.equal(resultBox2.hidden, false);
  assert.match(resultBox2.textContent, /Exported 2 samples \(1 skipped\)/);
  assert.equal(announcements.length, 1);
  assert.equal(success2, 1);

  // Also verify stale rejection after close/reopen is ignored while a new request is in flight.
  const req3 = defer();
  const dialog3 = dialogCtrl.open({
    mode: 'project',
    label: 'Project 3',
    onExport: () => req3.promise,
  });
  findAll(dialog3, (n) => n.getAttribute?.('data-dataset-action') === 'submit')[0].click();
  dialogCtrl.close();

  const req4 = defer();
  const dialog4 = dialogCtrl.open({
    mode: 'project',
    label: 'Project 4',
    onExport: () => req4.promise,
  });
  const announcements4 = [];
  dialogCtrl.announcer.announce = (msg, opts) => announcements4.push({msg, opts});
  findAll(dialog4, (n) => n.getAttribute?.('data-dataset-action') === 'submit')[0].click();

  req3.reject(new Error('Stale boom'));
  await flush();
  const resultBox4 = dialog4.querySelector('.h3cd-result');
  assert.equal(dialogCtrl._exporting, true, 'Stale rejection must not clear _exporting for active request #4');
  assert.equal(resultBox4.hidden, true);
  assert.equal(announcements4.length, 0);

  req4.resolve({ok: true, dry_run: true, sample_count: 1, skipped_count: 0});
  await flush();
  assert.equal(dialogCtrl._exporting, false);
  dialogCtrl.destroy();
});

test('Studio Project panel exposes Export dataset button and updates projectActionNote', async () => {
  const studio = Object.create(Studio.prototype);
  studio.projectFiles = document.createElement('div');
  studio.projectActionNote = document.createElement('div');
  studio.refreshCheckpoints = async () => {};

  const exportCalls = [];
  let flushed = 0;
  studio.host = {
    project: null,
    editor: {host: {projectAttached: false}},
    title: () => 'Rainy Violinist',
    saved: {flush: async () => { flushed += 1; }},
    projectStore: {
      projectId: 'proj_demo',
      exportDataset: async (opts) => {
        exportCalls.push(opts);
        return {ok: true, sample_count: 3, skipped_count: 1, output_dir: '/out/h3_datasets/proj_demo'};
      },
    },
  };

  await studio.refreshProjectActions();
  const exportDatasetBtn = findAll(studio.projectFiles, (n) => n.tagName === 'BUTTON' && n.textContent === 'Export dataset')[0];
  assert.ok(exportDatasetBtn, 'Project panel renders Export dataset button');

  exportDatasetBtn.click();
  assert.equal(studio.datasetExportDialog?.isOpen, true);
  const submitBtn = findAll(studio.datasetExportDialog.dialog, (n) => n.getAttribute?.('data-dataset-action') === 'submit')[0];
  submitBtn.click();
  await flush();

  assert.equal(flushed, 1);
  assert.equal(exportCalls.length, 1);
  assert.equal(exportCalls[0].projectId, 'proj_demo');
  assert.match(studio.projectActionNote.textContent, /Exported 3 samples to \/out\/h3_datasets\/proj_demo/);
  studio.datasetExportDialog.destroy();
});

test('LibraryManager wires Export dataset in bulk bar (multi-project) and folder actions', async () => {
  const calls = [];
  const projects = [
    {id: 'p1', title: 'Alpha', display_title: 'Alpha', sequence: 'seq_a', folder: 'Curated', boxes: 2, updated: 200, pinned: false, archived: false, trashed_at: null},
    {id: 'p2', title: 'Beta', display_title: 'Beta', sequence: 'seq_b', folder: 'Curated', boxes: 3, updated: 100, pinned: false, archived: false, trashed_at: null},
  ];
  const folders = [
    {name: 'General', count: 0, total: 0},
    {name: 'Curated', count: 2, total: 2},
  ];

  const manager = new LibraryManager({
    request: async (path, body) => {
      calls.push({path, body});
      if (path.startsWith('/h3c/library/projects?')) {
        return {ok: true, default_folder: 'General', folders, counts: {active: 2, pinned: 0, archived: 0, trash: 0, duplicates: 0, empty: 0, all: 2}, projects};
      }
      if (path === '/h3c/datasets/export') {
        return {
          ok: true,
          sample_count: 6,
          skipped_count: 0,
          output_dir: '/out/h3_datasets/corpus_curated',
          splits: {train_sequences: ['seq_a'], test_sequences: ['seq_b'], counts: {train: 3, test: 3}},
        };
      }
      return {ok: true};
    },
    currentId: () => 'p1',
  });

  await manager.open();

  // 1. Custom folder action opens folder export dialog
  const curatedGroup = findAll(manager.dialog, (n) => n.dataset?.folder === 'Curated')[0];
  const folderExportBtn = findAll(curatedGroup, (n) => n.tagName === 'BUTTON' && n.textContent === 'Export dataset')[0];
  assert.ok(folderExportBtn, 'Custom folder summary renders Export dataset button');
  folderExportBtn.click();
  assert.equal(manager.datasetExportDialog?.isOpen, true);
  findAll(manager.datasetExportDialog.dialog, (n) => n.getAttribute?.('data-dataset-action') === 'submit')[0].click();
  await flush();
  const folderCall = calls.find((c) => c.path === '/h3c/datasets/export');
  assert.equal(folderCall?.body?.folder, 'Curated');
  manager.datasetExportDialog.close();

  // 2. Selecting 2+ projects shows Export dataset in bulk bar and posts project_ids
  await manager.toggleFolder('Curated');
  await flush();
  const checkboxes = findAll(manager.dialog, (n) => n.classList?.contains?.('h3cl-check'));
  assert.equal(checkboxes.length, 2);
  for (const cb of checkboxes) {
    cb.checked = true;
    cb.fire('change');
  }
  const bulkExportBtn = findAll(manager.bulkBar, (n) => n.tagName === 'BUTTON' && n.textContent === 'Export dataset')[0];
  assert.ok(bulkExportBtn, 'Bulk bar renders Export dataset button');
  bulkExportBtn.click();
  findAll(manager.datasetExportDialog.dialog, (n) => n.getAttribute?.('data-dataset-action') === 'submit')[0].click();
  await flush();

  const bulkCall = calls.filter((c) => c.path === '/h3c/datasets/export').at(-1);
  assert.deepEqual(bulkCall?.body?.project_ids, ['p1', 'p2']);

  manager.destroy();
});

test('Studio.close() closes datasetExportDialog and document keydown guard ignores keys while open', () => {
  let closeCalls = 0;
  const studio = Object.create(Studio.prototype);
  studio.root = document.createElement('div');
  studio.root.hidden = false;
  studio.libraryManager = {close() {}};
  studio.datasetExportDialog = {isOpen: true, close() { closeCalls += 1; this.isOpen = false; }};
  studio.historyDialog = {close() {}};
  studio.host = {history: {endGroup() {}}, saved: {syncPolling() {}}};
  studio.hideConflictBanner = () => {};
  studio.hideSyncNotice = () => {};
  studio.hideActivity = () => {};
  studio.snapshot = () => ({});
  studio.giveBack = () => {};
  studio.focusManager = {deactivate() {}};
  studio.scrollBefore = [];
  studio.cover = () => {};

  studio.close();
  assert.equal(closeCalls, 1, 'Studio.close() must close datasetExportDialog');
  assert.equal(studio.datasetExportDialog.isOpen, false);

  // Verify document-level keydown guard does not steal focus when datasetExportDialog.isOpen is true
  const docKeyListeners = [];
  const origAdd = document.addEventListener;
  const savedGlobals = {
    window: globalThis.window,
    innerWidth: globalThis.innerWidth,
    innerHeight: globalThis.innerHeight,
    matchMedia: globalThis.matchMedia,
    MutationObserver: globalThis.MutationObserver,
    requestAnimationFrame: globalThis.requestAnimationFrame,
    cancelAnimationFrame: globalThis.cancelAnimationFrame,
  };
  document.addEventListener = (type, fn, opts) => {
    if (type === 'keydown') docKeyListeners.push(fn);
    return origAdd?.call(document, type, fn, opts);
  };
  globalThis.window = {innerWidth: 1400, innerHeight: 900, addEventListener() {}, removeEventListener() {}};
  globalThis.innerWidth = 1400;
  globalThis.innerHeight = 900;
  globalThis.matchMedia = () => ({matches: false, addEventListener() {}, removeEventListener() {}});
  globalThis.MutationObserver = class { observe() {} disconnect() {} };
  globalThis.requestAnimationFrame = () => 1;
  globalThis.cancelAnimationFrame = () => {};
  let realStudio;
  try {
    realStudio = new Studio();
  } finally {
    document.addEventListener = origAdd;
    for (const [k, v] of Object.entries(savedGlobals)) {
      if (v === undefined) delete globalThis[k];
      else globalThis[k] = v;
    }
  }
  assert.ok(docKeyListeners.length > 0, 'Studio registers a document keydown listener');
  realStudio.root.hidden = false;
  let focused = 0;
  let keyHandled = 0;
  realStudio.root.focus = () => { focused += 1; };
  realStudio.key = () => { keyHandled += 1; };
  realStudio.datasetExportDialog = {isOpen: true, close() { this.isOpen = false; }};

  for (const fn of docKeyListeners) {
    fn({target: document.body, key: 'Escape', stopPropagation() {}, preventDefault() {}});
  }
  assert.equal(focused, 0, 'document keydown guard must not steal focus when datasetExportDialog is open');
  assert.equal(keyHandled, 0, 'document keydown guard must not forward keys when datasetExportDialog is open');

  realStudio.datasetExportDialog.isOpen = false;
  for (const fn of docKeyListeners) {
    fn({target: document.body, key: 'a', stopPropagation() {}, preventDefault() {}});
  }
  assert.equal(focused, 1, 'document keydown listener focuses root once datasetExportDialog closes');
  assert.equal(keyHandled, 1);
});

test('DatasetExportDialog mounts its own stylesheet alongside DialoguePanel and stays idempotent', () => {
  const removeStyle = (id) => {
    for (const node of [...document.head.children]) {
      if (node.id === id) node.remove();
    }
  };
  const countStyles = (id) => document.head.children.filter((node) => node.tagName === 'STYLE' && node.id === id).length;

  // Studio load order: DialoguePanel mounts #h3cd-style first, then DatasetExportDialog opens.
  removeStyle('h3cd-style');
  removeStyle('h3c-dataset-export-dialog-style');

  new DialoguePanel({});
  assert.equal(countStyles('h3cd-style'), 1, 'DialoguePanel mounts #h3cd-style');
  assert.equal(countStyles('h3c-dataset-export-dialog-style'), 0);

  const dialogCtrl = new DatasetExportDialog();
  dialogCtrl.open({onExport: async () => ({ok: true})});
  assert.equal(countStyles('h3cd-style'), 1, '#h3cd-style remains mounted');
  assert.equal(countStyles('h3c-dataset-export-dialog-style'), 1, 'DatasetExportDialog mounts #h3c-dataset-export-dialog-style');
  assert.match(document.getElementById('h3c-dataset-export-dialog-style').textContent, /\.h3cd-dialog\[open\]/);

  // Re-opening multiple times must keep ensureStyles() idempotent.
  dialogCtrl.open({onExport: async () => ({ok: true})});
  dialogCtrl.close();
  dialogCtrl.open({onExport: async () => ({ok: true})});
  assert.equal(countStyles('h3c-dataset-export-dialog-style'), 1, 'ensureStyles() is idempotent across repeated opens');
  dialogCtrl.destroy();

  // Library Manager load order: DatasetExportDialog opens before DialoguePanel initializes.
  removeStyle('h3cd-style');
  removeStyle('h3c-dataset-export-dialog-style');

  const earlyDialog = new DatasetExportDialog();
  earlyDialog.open({onExport: async () => ({ok: true})});
  assert.equal(countStyles('h3c-dataset-export-dialog-style'), 1, 'DatasetExportDialog mounts styles before DialoguePanel');
  assert.equal(countStyles('h3cd-style'), 0);
  new DialoguePanel({});
  assert.equal(countStyles('h3cd-style'), 1, 'DialoguePanel still mounts #h3cd-style afterward');
  assert.equal(countStyles('h3c-dataset-export-dialog-style'), 1);
  earlyDialog.destroy();
});

test('all web/*.mjs modules declare unique stylesheet element IDs', () => {
  const webDir = fileURLToPath(new URL('../../web', import.meta.url));
  const files = fs.readdirSync(webDir).filter((name) => name.endsWith('.mjs')).sort();
  const idToFiles = new Map();
  const fileToIds = new Map();

  for (const file of files) {
    const src = fs.readFileSync(path.join(webDir, file), 'utf8');
    const ids = new Set();
    for (const match of src.matchAll(/\b(?:[A-Z0-9_]*STYLE_ID)\s*=\s*['"]([^'"]+)['"]/g)) {
      ids.add(match[1]);
    }
    for (const match of src.matchAll(/\b(?:style|node)\.id\s*=\s*['"]([^'"]+)['"]/g)) {
      ids.add(match[1]);
    }
    for (const match of src.matchAll(/\b(?:el|element|createEl)\s*\(\s*['"]style['"]\s*,\s*\{[^}]*\bid\s*:\s*['"]([^'"]+)['"]/g)) {
      ids.add(match[1]);
    }
    if (ids.size) {
      fileToIds.set(file, [...ids]);
      for (const id of ids) {
        const owners = idToFiles.get(id) ?? [];
        owners.push(file);
        idToFiles.set(id, owners);
      }
    }
  }

  // Spot-check that both STYLE_ID constants and inline <style> ID assignments are scanned.
  assert.deepEqual(fileToIds.get('h3c_dialogue.mjs'), ['h3cd-style']);
  assert.deepEqual(fileToIds.get('h3c_dataset_export_dialog.mjs'), ['h3c-dataset-export-dialog-style']);
  assert.deepEqual(fileToIds.get('h3c_scene_map_editor.mjs'), ['h3csm-style']);
  assert.deepEqual(fileToIds.get('h3c_prompt_form.mjs'), ['h3pf-style']);
  assert.deepEqual(fileToIds.get('h3c_field_assist.mjs'), ['h3fa-style']);
  assert.deepEqual(fileToIds.get('h3c_camera_picker.mjs'), ['h3cam-style']);

  const collisions = [...idToFiles.entries()]
    .filter(([, owners]) => owners.length > 1)
    .map(([id, owners]) => `${id}: ${owners.join(', ')}`);
  assert.deepEqual(collisions, [], `Duplicate stylesheet IDs detected across web/*.mjs: ${collisions.join('; ')}`);
});
