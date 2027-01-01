import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {installDom, findAll} from './fake_dom.mjs';

installDom();
const {Studio} = await import('../../web/h3c_studio.mjs');

function makeStudioFixture({attached = false, exportArchiveSpy = null} = {}) {
  installDom();
  const body = document.body || document.createElement('body');
  if (!document.body) document.body = body;
  const docEl = document.documentElement || document.createElement('html');
  if (!document.documentElement) document.documentElement = docEl;
  const patchStyle = (node) => {
    if (node?.style && typeof node.style.setProperty !== 'function') {
      node.style.setProperty = (k, v) => { node.style[k] = v; };
      node.style.removeProperty = (k) => { delete node.style[k]; };
    }
    return node;
  };
  patchStyle(body);
  patchStyle(docEl);
  const origCreate = document.createElement.bind(document);
  const proto = Object.getPrototypeOf(origCreate('div'));
  if (typeof proto.closest !== 'function') proto.closest = () => null;
  document.createElement = (tag) => patchStyle(origCreate(tag));
  document.addEventListener ??= () => {};
  document.removeEventListener ??= () => {};
  globalThis.window = globalThis;
  globalThis.addEventListener ??= () => {};
  globalThis.removeEventListener ??= () => {};
  globalThis.innerWidth = 1280;
  globalThis.innerHeight = 800;
  globalThis.matchMedia = () => ({matches: false, addEventListener() {}, removeEventListener() {}});
  globalThis.MutationObserver = class { observe() {} disconnect() {} };
  globalThis.localStorage = {getItem: () => null, setItem() {}};
  globalThis.getComputedStyle ??= () => ({overflow: 'visible', getPropertyValue: () => ''});
  globalThis.CustomEvent ??= class CustomEvent {
    constructor(type, init = {}) { this.type = type; this.detail = init.detail; }
  };

  const studio = new Studio();
  studio.host = {
    project: attached ? {mode: 'attached'} : null,
    editor: {host: {projectAttached: attached}},
    title: () => 'Rainy Night Chase',
    sequenceName: () => 'rainy_night',
    projectPayload: () => ({title: 'Rainy Night Chase'}),
    applyLoadedProject: () => {},
    saved: {flush: async () => {}, cancelPending: () => {}},
    projectStore: {
      projectId: 'proj_rainy',
      loadProject: async () => ({checkpoints: [{id: 'cp1', name: 'Before alley color pass', boxes: 3}]}),
      exportArchive: async (id, opts) => {
        exportArchiveSpy?.({id, opts});
        return {url: '/h3c/projects/proj_rainy/export-archive', filename: 'rainy_night.h3c-archive.zip'};
      },
    },
  };
  return studio;
}

test('Project & Checkpoints groups actions into routine, backups, advanced disclosure, and danger zone', async () => {
  const studio = makeStudioFixture({attached: false});
  await studio.refreshProjectActions();

  const zones = findAll(studio.projectFiles, (n) => Boolean(n.dataset?.projectZone));
  assert.deepEqual(
    zones.map((z) => z.dataset.projectZone),
    ['routine', 'backups', 'advanced', 'danger'],
    'Project actions render four ordered visual zones inside projectFiles',
  );

  const [routine, backups, advanced, danger] = zones;

  // 1. Routine actions: at most 3 actions directly beneath Autosave, above checkpointList
  const routineButtons = findAll(routine, (n) => n.tagName === 'BUTTON');
  assert.deepEqual(
    routineButtons.map((b) => b.textContent),
    ['Manage library…', 'Save checkpoint…', 'Duplicate project'],
  );
  assert.equal(routineButtons[0].hidden, false, 'Manage library… is visible when no project is attached');
  assert.ok(
    studio.projectFiles.childNodes.indexOf(routine) < studio.projectFiles.childNodes.indexOf(studio.checkpointList),
    'Routine action row appears above checkpointList',
  );
  assert.ok(
    studio.projectFiles.childNodes.indexOf(studio.checkpointList) < studio.projectFiles.childNodes.indexOf(backups),
    'checkpointList appears above Backups & transfers',
  );

  // 2. Backups & transfers: pairs Include archived takes directly beside Export archive
  const backupsTitle = findAll(backups, (n) => n.classList?.contains('h3cx-project-zone-title'))[0];
  assert.equal(backupsTitle?.textContent, 'Backups & transfers');
  const backupsButtons = findAll(backups, (n) => n.tagName === 'BUTTON').map((b) => b.textContent);
  assert.deepEqual(backupsButtons, ['Export archive', 'Import archive', 'Export JSON', 'Import JSON']);
  const primaryPair = findAll(backups, (n) => n.classList?.contains('h3cx-project-backups-primary'))[0];
  assert.ok(primaryPair, 'Backups & transfers wraps Export archive and Include archived takes together');
  assert.ok(
    primaryPair.childNodes.includes(studio.archiveIncludeTakesRow),
    'Include archived takes is mounted directly beside Export archive',
  );
  assert.equal(
    studio.autosaveRow.parentNode?.contains?.(studio.archiveIncludeTakesRow) ?? false,
    false,
    'Include archived takes is no longer mounted in the Autosave header stack',
  );

  // 3. Advanced & maintenance: collapsed <details> by default with Export dataset, Import legacy stories, Download diagnostics
  assert.equal(advanced.tagName, 'DETAILS');
  assert.equal(Boolean(advanced.open), false, 'Advanced & maintenance starts collapsed by default');
  const summary = findAll(advanced, (n) => n.tagName === 'SUMMARY')[0];
  assert.equal(summary?.textContent, 'Advanced & maintenance');
  const advancedButtons = findAll(advanced, (n) => n.tagName === 'BUTTON').map((b) => b.textContent);
  assert.deepEqual(advancedButtons, ['Export dataset', 'Import legacy stories', 'Download diagnostics']);

  // 4. Danger zone: Delete story with .h3c-btn-danger and helper text about media on disk
  const dangerTitle = findAll(danger, (n) => n.classList?.contains('h3cx-project-zone-title'))[0];
  assert.equal(dangerTitle?.textContent, 'Danger zone');
  assert.match(danger.textContent, /Rendered media files on disk are kept\./);
  const dangerButtons = findAll(danger, (n) => n.tagName === 'BUTTON');
  assert.deepEqual(dangerButtons.map((b) => b.textContent), ['Delete story']);
  assert.equal(
    dangerButtons[0].classList.contains('h3c-btn-danger'),
    true,
    'Delete story uses canonical .h3c-btn-danger styling',
  );
});

test('Include archived takes in Backups & transfers controls includeArchivedTakes during archive export', async () => {
  const calls = [];
  const studio = makeStudioFixture({attached: true, exportArchiveSpy: (call) => calls.push(call)});
  await studio.refreshProjectActions();

  const routine = findAll(studio.projectFiles, (n) => n.dataset?.projectZone === 'routine')[0];
  const libraryBtn = findAll(routine, (n) => n.tagName === 'BUTTON' && n.textContent === 'Manage library…')[0];
  assert.equal(libraryBtn.hidden, true, 'Manage library… is hidden when a project is attached');

  const backups = findAll(studio.projectFiles, (n) => n.dataset?.projectZone === 'backups')[0];
  const exportArchiveBtn = findAll(backups, (n) => n.tagName === 'BUTTON' && n.textContent === 'Export archive')[0];
  assert.ok(exportArchiveBtn);

  studio.archiveIncludeTakesInput.checked = true;
  exportArchiveBtn.dispatchEvent({
    type: 'click',
    target: exportArchiveBtn,
    preventDefault() {},
    stopPropagation() {},
  });
  await new Promise((r) => setTimeout(r, 10));

  assert.equal(calls.length, 1);
  assert.equal(calls[0].opts.includeArchivedTakes, true);
  assert.match(studio.projectActionNote.textContent, /with archived takes/i);
});

test('Project & Checkpoints disclosure summary uses canonical focus-visible tokens and backups secondary row wraps left-aligned', () => {
  const studioSource = readFileSync(new URL('../../web/h3c_studio.mjs', import.meta.url), 'utf8');
  assert.doesNotMatch(
    studioSource,
    /--h3c-focus-ring\b/,
    'h3c_studio.mjs must not reference undefined --h3c-focus-ring token',
  );
  assert.match(
    studioSource,
    /\.h3cx-project-disclosure-summary:focus-visible\{[^}]*outline:\s*var\(--h3c-focus-width,\s*2px\)\s+solid\s+var\(--h3c-focus-color,\s*#8fbcff\);[^}]*outline-offset:\s*var\(--h3c-focus-offset-inset,\s*-2px\)/,
    'Advanced & maintenance summary uses canonical focus-visible ring tokens',
  );
  assert.match(
    studioSource,
    /\.h3cx-project-backups\s+\.h3cx-project-zone-actions\{[^}]*justify-content:\s*space-between/,
    'Backups & transfers action row uses justify-content: space-between',
  );
  assert.doesNotMatch(
    studioSource,
    /\.h3cx-project-backups-secondary\{[^}]*margin-left:\s*auto/,
    'Backups secondary group does not use margin-left: auto so wrapped buttons left-align',
  );

  const studio = makeStudioFixture({attached: false});
  assert.equal('projectFileNote' in studio, false, 'Unused projectFileNote property is removed');
});

