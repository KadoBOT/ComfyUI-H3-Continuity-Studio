import test from 'node:test';
import assert from 'node:assert/strict';
import {buttonNamed, findAll, installDom} from './fake_dom.mjs';

installDom();

// Extend FakeElement with minimal dialog & selector helpers needed by LibraryManager.
const FakeElementProto = Object.getPrototypeOf(document.createElement('div'));
FakeElementProto.dispatchEvent = function (event) {
  event.target ??= this;
  for (let node = this; node; node = event.bubbles && !event.stopped ? node.parentNode : null) {
    for (const listener of [...(node.listeners.get(event.type) ?? [])]) listener(event);
  }
  return true;
};
FakeElementProto.focus ??= function () { document.activeElement = this; };
FakeElementProto.blur ??= function () { if (document.activeElement === this) document.activeElement = null; };
FakeElementProto.select ??= () => {};
FakeElementProto.scrollIntoView ??= () => {};
FakeElementProto.showModal ??= function () { this.open = true; };
FakeElementProto.close ??= function () { this.open = false; this.dispatchEvent({type: 'close', bubbles: false}); };
FakeElementProto.insertBefore ??= function (node, ref) {
  node.parentNode?.removeChild(node);
  const index = ref ? this.childNodes.indexOf(ref) : -1;
  if (index >= 0) this.childNodes.splice(index, 0, node);
  else this.childNodes.push(node);
  node.parentNode = this;
  return node;
};
FakeElementProto.closest ??= function (selector) {
  for (let node = this; node; node = node.parentNode) {
    if (node.matches?.(selector)) return node;
  }
  return null;
};
FakeElementProto.matches ??= function (selector) {
  return selector.split(',').some((part) => {
    const s = part.trim();
    if (!s) return false;
    if (s.startsWith('.')) return this.classList.contains(s.slice(1));
    if (s.includes('[type=')) {
      const m = /^(\w+)\[type="?([^"\]]+)"?\]$/.exec(s);
      return m ? this.tagName === m[1].toUpperCase() && this.type === m[2] : false;
    }
    if (s.startsWith('[')) {
      const m = /^\[([^=\]]+)(?:="?([^"\]]+)"?)?\]$/.exec(s);
      if (!m) return false;
      const val = this.getAttribute(m[1]);
      return m[2] === undefined ? val !== null : val === m[2];
    }
    return this.tagName === s.toUpperCase();
  });
};
FakeElementProto.querySelectorAll ??= function (selector) {
  return findAll(this, (node) => node !== this && node.matches?.(selector));
};
FakeElementProto.querySelector ??= function (selector) {
  return this.querySelectorAll(selector)[0] ?? null;
};

if (!document.body) {
  document.body = document.createElement('body');
}

const {LibraryManager, formatDiskBytes, formatRelativeTime, selectDuplicateExtras} = await import('../../web/h3c_library_manager.mjs');

const NOW = 1_760_000_000_000;
const ts = (secondsAgo) => Math.floor((NOW / 1000) - secondsAgo);

function sampleProjects() {
  return [
    {
      id: 'p1', title: 'audio-horizon-two-seconds-behind-v2', display_title: 'audio-horizon-two-seconds-behind-v2',
      sequence: 'audio_horizon_v2', boxes: 56, rendered: 56, duration_s: 112,
      updated: ts(120), created: ts(86400 * 5), folder: 'Album', pinned: true, archived: false,
      trashed_at: null, is_checkpoint: false, checkpoint_name: '', is_duplicate: false, duplicate_group: '',
      origin: 'studio', status: 'saved',
    },
    {
      id: 'p2', title: 'Stellar Jett - Heavy Things Fall Up (v3)', display_title: 'Stellar Jett - Heavy Things Fall Up (v3)',
      sequence: 'stellar_jett_3', boxes: 51, rendered: 51, duration_s: 102,
      updated: ts(86400 * 3), created: ts(86400 * 10), folder: 'General', pinned: false, archived: false,
      trashed_at: null, is_checkpoint: false, checkpoint_name: '', is_duplicate: true, duplicate_group: 'dup-stellar',
      origin: 'legacy', status: 'saved',
    },
    {
      id: 'p3', title: 'Stellar Jett - Heavy Things Fall Up (v3)', display_title: 'Stellar Jett - Heavy Things Fall Up (v3)',
      sequence: 'stellar_jett_2', boxes: 51, rendered: 12, duration_s: 102,
      updated: ts(86400 * 6), created: ts(86400 * 12), folder: 'General', pinned: false, archived: false,
      trashed_at: null, is_checkpoint: true, checkpoint_name: 'Old pass', is_duplicate: true, duplicate_group: 'dup-stellar',
      origin: 'checkpoint', status: 'saved',
    },
    {
      id: 'p4', title: 'The Red Cup Stays Here', display_title: 'The Red Cup Stays Here',
      sequence: 'red_cup', boxes: 5, rendered: 5, duration_s: 10,
      updated: ts(86400 * 8), created: ts(86400 * 9), folder: 'Shorts', pinned: false, archived: false,
      trashed_at: null, is_checkpoint: false, checkpoint_name: '', is_duplicate: false, duplicate_group: '',
      origin: 'studio', status: 'saved',
    },
  ];
}

function createHarness(overrides = {}) {
  const calls = [];
  const opened = [];
  const removed = [];
  const createProjectCalls = [];
  let mutated = 0;
  let projects = overrides.projects ?? sampleProjects();
  let folders = overrides.folders ?? [
    {name: 'General', count: 2, total: 2},
    {name: 'Album', count: 1, total: 1},
    {name: 'Shorts', count: 1, total: 1},
  ];
  let counts = overrides.counts ?? {active: 4, pinned: 1, archived: 2, trash: 1, duplicates: 2, empty: 1, all: 7};
  let currentId = 'currentId' in overrides ? overrides.currentId : 'p1';

  const request = async (path, body) => {
    calls.push({path, body});
    if (overrides.request) {
      const custom = await overrides.request(path, body);
      if (custom !== undefined) return custom;
    }
    if (path.startsWith('/h3c/library/projects?')) {
      const qs = new URLSearchParams(path.split('?')[1] ?? '');
      const includeProjects = !['0', 'false', 'no'].includes((qs.get('include_projects') ?? '1').toLowerCase());
      if (!includeProjects) {
        return {ok: true, projects: [], folders, counts, default_folder: 'General'};
      }
      const folderFilter = (qs.get('folder') ?? '').trim();
      const qFilter = (qs.get('q') ?? '').trim().toLowerCase();
      let filtered = [...projects];
      if (folderFilter) filtered = filtered.filter((p) => (p.folder || 'General') === folderFilter);
      if (qFilter) {
        filtered = filtered.filter((p) =>
          `${p.display_title} ${p.title} ${p.sequence} ${p.folder}`.toLowerCase().includes(qFilter));
      }
      return {ok: true, projects: filtered, folders, counts, default_folder: 'General'};
    }
    if (path.endsWith('/meta') || path.endsWith('/trash') || path.endsWith('/restore') || path.endsWith('/delete') || path.endsWith('/duplicate')) {
      return {ok: true};
    }
    if (path === '/h3c/library/bulk') {
      return {ok: true, succeeded: body.ids, failed: []};
    }
    if (path === '/h3c/library/folders') {
      return {ok: true};
    }
    return {ok: true};
  };

  const manager = new LibraryManager({
    mount: document.body,
    request,
    currentId: () => currentId,
    ...('currentFolder' in overrides
      ? {currentFolder: typeof overrides.currentFolder === 'function' ? overrides.currentFolder : () => overrides.currentFolder}
      : {}),
    canOpen: overrides.canOpen ?? (() => true),
    openDisabledReason: overrides.openDisabledReason ?? (() => 'Open from a workflow with an H3C_Story node'),
    supportsDeleteMediaOption: overrides.supportsDeleteMediaOption ?? (() => false),
    openProject: async (project) => {
      opened.push(project);
      if (overrides.openProject) return overrides.openProject(project);
    },
    createProject: async (opts) => {
      createProjectCalls.push(opts);
      if (overrides.createProject) return overrides.createProject(opts);
    },
    onCurrentRemoved: async (ids, action) => { removed.push({ids, action}); },
    onMutated: () => { mutated += 1; },
    castFetch: overrides.castFetch,
    searchDebounceMs: 0,
  });

  return {
    manager, calls, opened, removed, createProjectCalls,
    get mutated() { return mutated; },
    get created() { return createProjectCalls.length; },
    setProjects(next) { projects = next; },
    setCounts(next) { counts = next; },
    setFolders(next) { folders = next; },
    setCurrentId(next) { currentId = next; },
  };
}

function folderGroupByName(root, name) {
  return findAll(root, (n) => n.classList.contains('h3cl-folder-group') && n.dataset.folder === name)[0] ?? null;
}

function folderSummaryByName(root, name) {
  return folderGroupByName(root, name)?.querySelector('.h3cl-folder-toggle') ?? null;
}

function folderHeaderByName(root, name) {
  return folderGroupByName(root, name)?.querySelector('.h3cl-folder-summary') ?? null;
}

function keyEvent(key, extra = {}) {
  let stopped = false;
  let prevented = false;
  return {
    type: 'keydown',
    key,
    bubbles: true,
    ctrlKey: false,
    metaKey: false,
    altKey: false,
    shiftKey: false,
    target: extra.target ?? document.body,
    preventDefault() { prevented = true; },
    stopPropagation() { stopped = true; },
    get prevented() { return prevented; },
    get stopped() { return stopped; },
    ...extra,
  };
}

const flush = async () => { for (let i = 0; i < 12; i++) await Promise.resolve(); };

test('formatRelativeTime formats seconds and milliseconds into compact relative labels', () => {
  assert.equal(formatRelativeTime(ts(15), NOW), 'just now');
  assert.equal(formatRelativeTime(ts(120), NOW), '2m');
  assert.equal(formatRelativeTime(ts(3600 * 4), NOW), '4h');
  assert.equal(formatRelativeTime(ts(86400 * 3), NOW), '3d');
  assert.equal(formatRelativeTime(ts(86400 * 14), NOW), '2w');
  assert.equal(formatRelativeTime(NOW - 180_000, NOW), '3m');
  assert.equal(formatRelativeTime(null, NOW), '');
});

test('selectDuplicateExtras returns all non-newest copies in each duplicate group', () => {
  const extras = selectDuplicateExtras([
    {id: 'a-old', duplicate_group: 'g1', updated: 100, rendered: 5},
    {id: 'a-new', duplicate_group: 'g1', updated: 300, rendered: 5},
    {id: 'a-mid', duplicate_group: 'g1', updated: 200, rendered: 5},
    {id: 'solo', duplicate_group: 'g2', updated: 500, rendered: 1},
    {id: 'none', duplicate_group: '', updated: 10, rendered: 0},
    {id: 'b-1', duplicate_group: 'g3', updated: 400, rendered: 2},
    {id: 'b-2', duplicate_group: 'g3', updated: 400, rendered: 10},
  ]);
  assert.deepEqual(new Set(extras), new Set(['a-old', 'a-mid', 'b-1']));
});

test('opens dialog folder-first with include_projects=0, lazily loads only expanded folder, switches folders, and collapses cleanly', async () => {
  const h = createHarness();
  await h.manager.open();
  assert.equal(h.manager.isOpen, true);
  assert.equal(
    h.calls[0].path,
    '/h3c/library/projects?q=&view=active&folder=&sort=updated&dir=desc&include_projects=0',
  );

  // Zero project rows mounted initially; non-interactive folder header with disclosure button + sibling actions
  const initialRows = findAll(h.manager.dialog, (n) => n.classList.contains('h3cl-row'));
  assert.equal(initialRows.length, 0, 'zero project rows mounted on initial folder-first open');
  const groups = findAll(h.manager.dialog, (n) => n.classList.contains('h3cl-folder-group'));
  assert.equal(groups.length, 3);
  for (const group of groups) {
    assert.equal(group.tagName, 'DIV');
    assert.equal(group.dataset.expanded, 'false');
    const summary = group.querySelector('.h3cl-folder-summary');
    assert.ok(summary && summary.tagName === 'DIV');
    const toggle = group.querySelector('.h3cl-folder-toggle');
    assert.ok(toggle && toggle.tagName === 'BUTTON' && toggle.type === 'button');
    assert.equal(toggle.getAttribute('aria-expanded'), 'false');
    const body = group.querySelector('.h3cl-folder-body');
    assert.ok(body && body.id && toggle.getAttribute('aria-controls') === body.id);
    assert.equal(body.getAttribute('role'), 'list');
    assert.equal(body.hidden, true);
    const headings = findAll(summary, (n) => /^H[1-6]$/.test(n.tagName));
    assert.equal(headings.length, 0, 'no heading tags inside folder header');
    assert.ok(toggle.querySelector('.h3cl-folder-chevron'), 'rotated chevron marker present');
    // Sibling folder actions are NOT nested inside the disclosure toggle button
    const nestedButtons = findAll(toggle, (n) => n !== toggle && n.tagName === 'BUTTON');
    assert.equal(nestedButtons.length, 0, 'disclosure button must not nest action buttons');
  }
  assert.equal(document.activeElement, h.manager.searchInput);

  // Clicking Album disclosure button fetches ONLY Album with include_projects=1 and mounts Album's rows in .h3cl-folder-body
  folderSummaryByName(h.manager.dialog, 'Album').click();
  await flush();
  assert.equal(
    h.calls.at(-1).path,
    '/h3c/library/projects?q=&view=active&folder=Album&sort=updated&dir=desc&include_projects=1',
  );
  const albumGroup = folderGroupByName(h.manager.dialog, 'Album');
  assert.equal(albumGroup.dataset.expanded, 'true');
  assert.equal(albumGroup.querySelector('.h3cl-folder-toggle').getAttribute('aria-expanded'), 'true');
  const albumRows = findAll(albumGroup.querySelector('.h3cl-folder-body'), (n) => n.classList.contains('h3cl-row'));
  assert.equal(albumRows.length, 1);
  assert.equal(albumRows[0].getAttribute('role'), 'listitem');
  assert.equal(albumRows[0].getAttribute('aria-selected'), null);
  const albumMain = albumRows[0].querySelector('.h3cl-main');
  assert.equal(albumMain.tagName, 'BUTTON');
  assert.equal(albumMain.type, 'button');
  assert.equal(albumRows[0].dataset.id, 'p1');
  assert.equal(albumRows[0].dataset.current, 'true');
  assert.match(albumRows[0].textContent, /audio-horizon-two-seconds-behind-v2/);
  assert.match(albumRows[0].textContent, /Current/);
  assert.match(albumRows[0].textContent, /56 clips/);
  assert.match(albumRows[0].textContent, /56 rendered/);
  assert.match(albumRows[0].textContent, /Album/);
  assert.equal(albumRows[0].querySelector('.h3cl-pin').getAttribute('aria-pressed'), 'true');
  // All project rows across dialog belong strictly to Album
  assert.equal(findAll(h.manager.dialog, (n) => n.classList.contains('h3cl-row')).length, 1);

  // Clicking Shorts collapses Album, clears Album's rows, and loads ONLY Shorts
  folderSummaryByName(h.manager.dialog, 'Shorts').click();
  await flush();
  assert.equal(
    h.calls.at(-1).path,
    '/h3c/library/projects?q=&view=active&folder=Shorts&sort=updated&dir=desc&include_projects=1',
  );
  assert.equal(folderGroupByName(h.manager.dialog, 'Album').dataset.expanded, 'false');
  assert.equal(findAll(folderGroupByName(h.manager.dialog, 'Album'), (n) => n.classList.contains('h3cl-row')).length, 0);
  const shortsGroup = folderGroupByName(h.manager.dialog, 'Shorts');
  assert.equal(shortsGroup.dataset.expanded, 'true');
  const shortsRows = findAll(shortsGroup.querySelector('.h3cl-folder-body'), (n) => n.classList.contains('h3cl-row'));
  assert.equal(shortsRows.length, 1);
  assert.equal(shortsRows[0].dataset.id, 'p4');
  assert.equal(findAll(h.manager.dialog, (n) => n.classList.contains('h3cl-row')).length, 1);

  // Clicking Shorts again collapses back to folders-only with zero .h3cl-row mounted
  folderSummaryByName(h.manager.dialog, 'Shorts').click();
  await flush();
  assert.equal(folderGroupByName(h.manager.dialog, 'Shorts').dataset.expanded, 'false');
  assert.equal(findAll(h.manager.dialog, (n) => n.classList.contains('h3cl-row')).length, 0);

  // + New project passes {folder: 'General'} when collapsed, and {folder: 'Album'} when Album is expanded
  h.manager.newProjectButton.click();
  await flush();
  assert.deepEqual(h.createProjectCalls.at(-1), {folder: 'General'});

  await h.manager.open();
  folderSummaryByName(h.manager.dialog, 'Album').click();
  await flush();
  h.manager.newProjectButton.click();
  await flush();
  assert.deepEqual(h.createProjectCalls.at(-1), {folder: 'Album'});
  h.manager.destroy();
});

test('search queries include_projects=1 across all folders with folder pills and clearing search returns to folder-first mode', async () => {
  const h = createHarness({counts: {active: 4, pinned: 1, archived: 0, trash: 0, duplicates: 0, empty: 0, all: 4}});
  await h.manager.open();

  const dupTab = findAll(h.manager.dialog, (n) => n.dataset.view === 'duplicates')[0];
  const emptyTab = findAll(h.manager.dialog, (n) => n.dataset.view === 'empty')[0];
  assert.equal(dupTab.hidden, true, 'Duplicates pill hidden when count is 0');
  assert.equal(emptyTab.hidden, true, 'Empty pill hidden when count is 0');

  h.setCounts({active: 4, pinned: 1, archived: 1, trash: 1, duplicates: 2, empty: 1, all: 7});
  await h.manager.refresh();
  assert.equal(dupTab.hidden, false);
  assert.equal(emptyTab.hidden, false);

  // Expand Album first, then type search: must query across ALL folders (folder=) with include_projects=1
  folderSummaryByName(h.manager.dialog, 'Album').click();
  await flush();

  h.manager.searchInput.value = 'Stellar Jett';
  h.manager.searchInput.fire('input');
  await new Promise((r) => setTimeout(r, 15));
  const searchPath = h.calls.at(-1).path;
  assert.match(searchPath, /q=Stellar\+Jett|q=Stellar%20Jett/);
  assert.match(searchPath, /folder=(&|$)/, 'search across all folders does not lock to previously expanded folder');
  assert.match(searchPath, /include_projects=1/);
  // Flat list rendered (no folder accordion groups) with folder pills on rows
  assert.equal(findAll(h.manager.dialog, (n) => n.classList.contains('h3cl-folder-group')).length, 0);
  const searchRows = findAll(h.manager.dialog, (n) => n.classList.contains('h3cl-row'));
  assert.equal(searchRows.length, 2);
  assert.ok(searchRows[0].querySelector('.h3cl-folder-pill'), 'search rows show folder pill');

  // Clearing search returns to folder-first mode with include_projects=0 and zero project rows
  h.manager.searchInput.value = '';
  h.manager.searchInput.fire('input');
  await new Promise((r) => setTimeout(r, 15));
  assert.match(h.calls.at(-1).path, /q=(&|$)/);
  assert.match(h.calls.at(-1).path, /include_projects=0/);
  assert.equal(findAll(h.manager.dialog, (n) => n.classList.contains('h3cl-folder-group')).length, 3);
  assert.equal(findAll(h.manager.dialog, (n) => n.classList.contains('h3cl-row')).length, 0);

  // Folder filter select expands folder and updates sort queries
  h.manager.folderSelect.value = 'Album';
  h.manager.folderSelect.fire('change');
  await flush();
  assert.match(h.calls.at(-1).path, /folder=Album/);
  assert.match(h.calls.at(-1).path, /include_projects=1/);

  h.manager.sortSelect.value = 'clips';
  h.manager.sortSelect.fire('change');
  await flush();
  assert.match(h.calls.at(-1).path, /sort=clips&dir=desc/);

  h.manager.sortSelect.value = 'title';
  h.manager.sortSelect.fire('change');
  await flush();
  assert.match(h.calls.at(-1).path, /sort=title&dir=asc/);

  // Switching view tabs while folderSelect is set to 'Album' clears folder filter, hides toolbar Rename/Delete, and does NOT scope Duplicates to 'Album'
  assert.equal(h.manager.folderSelect.value, 'Album');
  assert.equal(h.manager.renameFolderButton.hidden, false);
  dupTab.click();
  await flush();
  assert.equal(h.manager.folder, '', 'setView clears active folder filter');
  assert.equal(h.manager.folderSelect.value, '', 'setView resets folderSelect to All folders');
  assert.equal(h.manager.renameFolderButton.hidden, true, 'setView hides toolbar Rename folder button');
  assert.equal(h.manager.deleteFolderButton.hidden, true, 'setView hides toolbar Delete folder button');
  assert.match(h.calls.at(-1).path, /view=duplicates/);
  assert.match(h.calls.at(-1).path, /folder=(&|$)/, 'Duplicates query is not silently scoped to previous folder');
  assert.match(h.calls.at(-1).path, /include_projects=1/);

  // Duplicates view exposes "Select extras" helper checking all non-newest copies
  const selectExtrasBtn = buttonNamed(h.manager.dialog, 'Select extras');
  assert.equal(selectExtrasBtn.hidden, false);
  selectExtrasBtn.click();
  const checked = findAll(h.manager.dialog, (n) => n.classList.contains('h3cl-check') && n.checked).map((n) => n.dataset.id);
  assert.deepEqual(checked, ['p3']);
  assert.equal(h.manager.bulkBar.hidden, false);
  assert.match(h.manager.bulkBar.textContent, /1 selected/);

  // Auto-collapse in refresh() when expanded folder becomes empty in a filtered view (Trash) also clears folder & folderSelect
  const trashTab = findAll(h.manager.dialog, (n) => n.dataset.view === 'trash')[0];
  h.setFolders([{name: 'General', count: 1, total: 2}, {name: 'Album', count: 1, total: 1}]);
  trashTab.click();
  await flush();
  h.manager.folderSelect.value = 'Album';
  h.manager.folderSelect.fire('change');
  await flush();
  assert.equal(h.manager.expandedFolder, 'Album');
  assert.equal(h.manager.folder, 'Album');
  // Last trashed project in Album restored -> Album count drops to 0 in Trash
  h.setFolders([{name: 'General', count: 1, total: 2}, {name: 'Album', count: 0, total: 1}]);
  await h.manager.refresh();
  assert.equal(h.manager.expandedFolder, null, 'auto-collapse clears expandedFolder');
  assert.equal(h.manager.folder, '', 'auto-collapse clears this.folder');
  assert.equal(h.manager.folderSelect.value, '', 'auto-collapse resets folderSelect to All folders');
  assert.equal(h.manager.renameFolderButton.hidden, true);
  h.manager.destroy();
});

test('inline rename via Rename button and F2 saves on Enter and cancels on Esc without closing dialog', async () => {
  const h = createHarness();
  await h.manager.open();
  folderSummaryByName(h.manager.dialog, 'General').click();
  await flush();

  const rowById = (id) => findAll(h.manager.dialog, (n) => n.dataset.id === id)[0];
  buttonNamed(rowById('p2'), 'Rename').click();
  const input = rowById('p2').querySelector('.h3cl-rename-input');
  assert.ok(input, 'inline rename input rendered');
  assert.equal(input.value, 'Stellar Jett - Heavy Things Fall Up (v3)');

  // Escape cancels rename WITHOUT closing the dialog
  input.value = 'Abandoned name';
  const esc = keyEvent('Escape', {target: input});
  input.dispatchEvent(esc);
  assert.equal(h.manager.isOpen, true, 'dialog stays open after Esc from rename');
  assert.equal(rowById('p2').querySelector('.h3cl-rename-input'), null);

  // Switch to Album and verify F2 starts inline rename on focused row (p1) and Enter submits
  folderSummaryByName(h.manager.dialog, 'Album').click();
  await flush();
  const f2 = keyEvent('F2', {target: h.manager.dialog});
  h.manager.dialog.dispatchEvent(f2);
  const p1Input = rowById('p1').querySelector('.h3cl-rename-input');
  assert.ok(p1Input, 'F2 starts inline rename on focused row');
  p1Input.value = 'Audio Horizon Final';
  p1Input.dispatchEvent(keyEvent('Enter', {target: p1Input}));
  await flush();

  const post = h.calls.find((c) => c.path === '/h3c/library/projects/p1/meta');
  assert.deepEqual(post?.body, {title: 'Audio Horizon Final'});
  assert.equal(h.mutated, 1);
  h.manager.destroy();
});

test('pin toggle, mandatory-folder Move/Bulk Move (no empty option), duplicate, archive, trash, restore, and permanent delete', async () => {
  const h = createHarness({supportsDeleteMediaOption: () => true});
  await h.manager.open();
  folderSummaryByName(h.manager.dialog, 'General').click();
  await flush();

  const row2 = () => findAll(h.manager.dialog, (n) => n.dataset.id === 'p2')[0];
  // Pin toggle
  row2().querySelector('.h3cl-pin').click();
  await flush();
  assert.deepEqual(h.calls.find((c) => c.path === '/h3c/library/projects/p2/meta')?.body, {pinned: true});

  // Row Move <select> has NO empty "(No folder)" option
  buttonNamed(row2(), 'Move').click();
  const moveSelect = row2().querySelector('.h3cl-move-select');
  assert.ok(moveSelect);
  const rowMoveValues = moveSelect.options.map((opt) => opt.value);
  assert.ok(!rowMoveValues.includes(''), 'row Move select must not include empty (No folder) option');
  assert.ok(rowMoveValues.includes('General'), 'row Move select includes General');
  assert.ok(rowMoveValues.includes('__new__'), 'row Move select includes + New folder…');
  moveSelect.value = 'Shorts';
  moveSelect.fire('change');
  await flush();
  assert.deepEqual(h.calls.filter((c) => c.path === '/h3c/library/projects/p2/meta').at(-1)?.body, {folder: 'Shorts'});

  // Bulk Move <select> also has NO empty "(No folder)" option and supports + New folder…
  const cb2 = row2().querySelector('.h3cl-check');
  cb2.checked = true;
  cb2.fire('change');
  const bulkMoveSelect = h.manager.bulkBar.querySelector('select');
  assert.ok(bulkMoveSelect, 'bulk bar renders Move select');
  const bulkMoveValues = bulkMoveSelect.options.map((opt) => opt.value);
  assert.ok(!bulkMoveValues.includes(''), 'bulk Move select must not include empty (No folder) option');
  assert.ok(bulkMoveValues.includes('General'), 'bulk Move select includes General');
  assert.ok(bulkMoveValues.includes('__new__'), 'bulk Move select includes + New folder…');
  buttonNamed(h.manager.bulkBar, 'Clear').click();

  // Overflow: Duplicate & Archive & Trash
  const moreBtn2 = () => findAll(row2(), (n) => n.classList.contains('h3cl-more-btn'))[0];
  assert.equal(moreBtn2().getAttribute('aria-haspopup'), 'menu');
  assert.equal(moreBtn2().getAttribute('aria-expanded'), 'false');
  const openMenu = () => {
    moreBtn2().click();
  };
  openMenu();
  assert.equal(moreBtn2().getAttribute('aria-expanded'), 'true');
  const openMenuEl = row2().querySelector('.h3cl-menu');
  assert.equal(openMenuEl?.getAttribute('role'), 'menu');
  assert.equal(openMenuEl?.querySelectorAll('[role="menuitem"]').length, 4);
  buttonNamed(row2(), 'Duplicate').click();
  await flush();
  assert.ok(h.calls.some((c) => c.path === '/h3c/library/projects/p2/duplicate'));

  openMenu();
  buttonNamed(row2(), 'Archive').click();
  await flush();
  assert.deepEqual(h.calls.filter((c) => c.path === '/h3c/library/projects/p2/meta').at(-1)?.body, {archived: true});

  // Trash [Current] project p1 in Album triggers onCurrentRemoved
  folderSummaryByName(h.manager.dialog, 'Album').click();
  await flush();
  const row1 = () => findAll(h.manager.dialog, (n) => n.dataset.id === 'p1')[0];
  findAll(row1(), (n) => n.classList.contains('h3cl-more-btn'))[0].click();
  buttonNamed(row1(), 'Move to Trash').click();
  await flush();
  assert.ok(h.calls.some((c) => c.path === '/h3c/library/projects/p1/trash'));
  assert.deepEqual(h.removed, [{ids: ['p1'], action: 'trash'}]);

  // Switch to Trash view: expand General folder -> Restore & Delete permanently with opt-in delete_media checkbox
  h.setProjects([
    {...sampleProjects()[1], trashed_at: ts(60)},
    {...sampleProjects()[2], trashed_at: ts(90)},
  ]);
  h.setFolders([{name: 'General', count: 2, total: 2}, {name: 'Album', count: 0, total: 1}]);
  findAll(h.manager.dialog, (n) => n.dataset.view === 'trash')[0].click();
  await flush();
  // Non-active views hide folders with 0 count
  assert.ok(folderGroupByName(h.manager.dialog, 'General'), 'Trash shows folders with trashed items');
  assert.equal(folderGroupByName(h.manager.dialog, 'Album'), null, 'Trash hides folders with 0 trashed items');
  folderSummaryByName(h.manager.dialog, 'General').click();
  await flush();

  buttonNamed(row2(), 'Restore').click();
  await flush();
  assert.ok(h.calls.some((c) => c.path === '/h3c/library/projects/p2/restore'));

  // Single delete with default unchecked checkbox -> delete_media: false
  buttonNamed(row2(), 'Delete permanently').click();
  let deleteMediaCb = h.manager.confirmBar.querySelector('input[type="checkbox"]');
  assert.ok(deleteMediaCb, 'RC mode renders opt-in delete_media checkbox');
  assert.equal(deleteMediaCb.checked, false, 'delete_media checkbox is unchecked by default');
  assert.match(h.manager.confirmBar.textContent, /Also delete unreferenced rendered videos & takes from disk/);
  buttonNamed(h.manager.confirmBar, 'Delete permanently').click();
  await flush();
  assert.deepEqual(h.calls.filter((c) => c.path === '/h3c/library/projects/p2/delete').at(-1)?.body, {delete_media: false});

  // Single delete with checkbox checked -> delete_media: true
  buttonNamed(row2(), 'Delete permanently').click();
  deleteMediaCb = h.manager.confirmBar.querySelector('input[type="checkbox"]');
  assert.equal(deleteMediaCb.checked, false, 'checkbox resets to unchecked on next confirm');
  deleteMediaCb.checked = true;
  buttonNamed(h.manager.confirmBar, 'Delete permanently').click();
  await flush();
  assert.deepEqual(h.calls.filter((c) => c.path === '/h3c/library/projects/p2/delete').at(-1)?.body, {delete_media: true});

  // Bulk delete in Trash: unchecked sends delete_media: false, checked sends delete_media: true
  const trashCbs = findAll(h.manager.dialog, (n) => n.classList.contains('h3cl-check'));
  for (const cb of trashCbs) { cb.checked = true; cb.fire('change'); }
  buttonNamed(h.manager.bulkBar, 'Delete permanently').click();
  let bulkCb = h.manager.confirmBar.querySelector('input[type="checkbox"]');
  assert.ok(bulkCb, 'RC bulk permanent delete shows delete_media checkbox');
  assert.equal(bulkCb.checked, false, 'RC bulk delete_media checkbox is unchecked by default');
  buttonNamed(h.manager.confirmBar, 'Delete permanently').click();
  await flush();
  assert.deepEqual(
    h.calls.filter((c) => c.path === '/h3c/library/bulk').at(-1)?.body,
    {ids: ['p2', 'p3'], action: 'delete', delete_media: false},
  );

  for (const cb of findAll(h.manager.dialog, (n) => n.classList.contains('h3cl-check'))) { cb.checked = true; cb.fire('change'); }
  buttonNamed(h.manager.bulkBar, 'Delete permanently').click();
  bulkCb = h.manager.confirmBar.querySelector('input[type="checkbox"]');
  bulkCb.checked = true;
  buttonNamed(h.manager.confirmBar, 'Delete permanently').click();
  await flush();
  assert.deepEqual(
    h.calls.filter((c) => c.path === '/h3c/library/bulk').at(-1)?.body,
    {ids: ['p2', 'p3'], action: 'delete', delete_media: true},
  );
  h.manager.destroy();

  // Main mode (supportsDeleteMediaOption === false) omits checkbox
  const mainH = createHarness({
    supportsDeleteMediaOption: () => false,
    projects: [{...sampleProjects()[1], trashed_at: ts(60)}],
    folders: [{name: 'General', count: 1, total: 1}],
  });
  await mainH.manager.open();
  findAll(mainH.manager.dialog, (n) => n.dataset.view === 'trash')[0].click();
  await flush();
  folderSummaryByName(mainH.manager.dialog, 'General').click();
  await flush();
  const mainRow = findAll(mainH.manager.dialog, (n) => n.dataset.id === 'p2')[0];
  buttonNamed(mainRow, 'Delete permanently').click();
  assert.equal(mainH.manager.confirmBar.querySelector('input[type="checkbox"]'), null);
  buttonNamed(mainH.manager.confirmBar, 'Delete permanently').click();
  await flush();
  assert.deepEqual(mainH.calls.find((c) => c.path === '/h3c/library/projects/p2/delete')?.body, {});
  mainH.manager.destroy();
});

test('bulk selection bar stays hidden until 1+ rows checked and surfaces partial bulk failures clearly', async () => {
  const sameFolderProjects = sampleProjects().map((p) => ({...p, folder: 'General'}));
  const h = createHarness({
    projects: sameFolderProjects,
    folders: [{name: 'General', count: 4, total: 4}],
    request: async (path, body) => {
      if (path === '/h3c/library/bulk') {
        return {ok: true, succeeded: ['p1'], failed: [{id: 'p2', error: 'Sequence is currently rendering'}]};
      }
      return undefined;
    },
  });
  await h.manager.open();
  // Sole non-empty folder ('General') auto-expands on open
  assert.equal(folderGroupByName(h.manager.dialog, 'General').dataset.expanded, 'true');
  assert.equal(h.manager.bulkBar.hidden, true);

  const cb1 = findAll(h.manager.dialog, (n) => n.classList.contains('h3cl-check') && n.dataset.id === 'p1')[0];
  const cb2 = findAll(h.manager.dialog, (n) => n.classList.contains('h3cl-check') && n.dataset.id === 'p2')[0];
  cb1.checked = true; cb1.fire('change');
  cb2.checked = true; cb2.fire('change');
  assert.equal(h.manager.bulkBar.hidden, false);
  assert.match(h.manager.bulkBar.textContent, /2 selected/);

  buttonNamed(h.manager.bulkBar, 'Move to Trash').click();
  await flush();

  const bulkCall = h.calls.find((c) => c.path === '/h3c/library/bulk');
  assert.deepEqual(bulkCall?.body, {ids: ['p1', 'p2'], action: 'trash'});
  assert.deepEqual(h.removed, [{ids: ['p1'], action: 'trash'}], 'onCurrentRemoved called for succeeded current ID');
  assert.equal(h.manager.statusBanner.hidden, false);
  assert.match(h.manager.statusBanner.textContent, /1 updated, 1 failed/);
  assert.match(h.manager.statusBanner.textContent, /Sequence is currently rendering/);
  // Failed item stays selected for retry
  assert.deepEqual([...h.manager.selected], ['p2']);
  h.manager.destroy();
});

test('Timeline-only main mode disables Open with inline hint while keeping search, rename, pin, and cleanup active', async () => {
  const h = createHarness({
    canOpen: () => false,
    openDisabledReason: () => 'Open from a workflow with an H3C_Story node',
  });
  await h.manager.open();
  folderSummaryByName(h.manager.dialog, 'General').click();
  await flush();

  assert.equal(h.manager.hintBanner.hidden, false);
  assert.match(h.manager.hintBanner.textContent, /Open from a workflow with an H3C_Story node/);

  const row = findAll(h.manager.dialog, (n) => n.dataset.id === 'p2')[0];
  const mainArea = row.querySelector('.h3cl-main');
  assert.equal(mainArea.getAttribute('aria-disabled'), 'true');
  mainArea.click();
  await flush();
  assert.equal(h.opened.length, 0, 'clicking row does not open when canOpen is false');
  assert.equal(h.manager.isOpen, true);

  // Rename and pin still work
  row.querySelector('.h3cl-pin').click();
  await flush();
  assert.ok(h.calls.some((c) => c.path === '/h3c/library/projects/p2/meta'));
  h.manager.destroy();
});

test('keyboard navigation moves focus inside expanded folder, opens on Enter, closes on Escape, and stops propagation to Studio', async () => {
  const h = createHarness();
  await h.manager.open();
  folderSummaryByName(h.manager.dialog, 'General').click();
  await flush();

  const down = keyEvent('ArrowDown', {target: h.manager.dialog});
  h.manager.dialog.dispatchEvent(down);
  assert.equal(down.stopped, true);
  assert.equal(down.prevented, true);
  assert.equal(h.manager.focusedIndex, 1);

  const up = keyEvent('ArrowUp', {target: h.manager.dialog});
  h.manager.dialog.dispatchEvent(up);
  assert.equal(h.manager.focusedIndex, 0);

  // Move to index 1 (p3 in General) and press Enter to open p3
  h.manager.dialog.dispatchEvent(keyEvent('ArrowDown', {target: h.manager.dialog}));
  const enter = keyEvent('Enter', {target: h.manager.dialog});
  h.manager.dialog.dispatchEvent(enter);
  await flush();
  assert.equal(h.opened.length, 1);
  assert.equal(h.opened[0].id, 'p3');
  assert.equal(h.manager.isOpen, false);

  // Reopen and verify Escape closes dialog and does not leak
  await h.manager.open();
  const esc = keyEvent('Escape', {target: h.manager.dialog});
  h.manager.dialog.dispatchEvent(esc);
  assert.equal(esc.stopped, true);
  assert.equal(esc.prevented, true);
  assert.equal(h.manager.isOpen, false);
  h.manager.destroy();
});

test('General folder shows Default badge without Rename/Delete; custom folder Delete shows destination select defaulting to General and sends move_to', async () => {
  const h = createHarness();
  await h.manager.open();

  // General folder shows Default badge and NO Rename/Delete buttons
  const generalHeader = folderHeaderByName(h.manager.dialog, 'General');
  assert.ok(generalHeader, 'General folder header rendered');
  assert.match(generalHeader.textContent, /Default/);
  const generalActionButtons = findAll(generalHeader.querySelector('.h3cl-folder-actions'), (n) => n.tagName === 'BUTTON');
  assert.equal(generalActionButtons.length, 0, 'General folder must have NO Rename or Delete buttons');

  // Selecting General in folder filter keeps toolbar Rename/Delete buttons hidden
  h.manager.folderSelect.value = 'General';
  h.manager.folderSelect.fire('change');
  await flush();
  assert.equal(h.manager.renameFolderButton.hidden, true);
  assert.equal(h.manager.deleteFolderButton.hidden, true);

  // Reset folder filter to All folders
  h.manager.folderSelect.value = '';
  h.manager.folderSelect.fire('change');
  await flush();

  // Create folder
  buttonNamed(h.manager.dialog, '+ Folder').click();
  const createInput = h.manager.folderBar.querySelector('.h3cl-folder-input');
  assert.ok(createInput);
  createInput.value = 'Commercials';
  createInput.dispatchEvent(keyEvent('Enter', {target: createInput}));
  await flush();
  assert.deepEqual(h.calls.find((c) => c.path === '/h3c/library/folders')?.body, {action: 'create', name: 'Commercials'});

  // Inline Rename button on Album header opens folder editor WITHOUT expanding Album
  const albumHeader = folderHeaderByName(h.manager.dialog, 'Album');
  buttonNamed(albumHeader, 'Rename').click();
  assert.equal(folderGroupByName(h.manager.dialog, 'Album').dataset.expanded, 'false', 'clicking Rename must not expand folder');
  const renameInput = h.manager.folderBar.querySelector('.h3cl-folder-input');
  assert.ok(renameInput);
  renameInput.value = 'LP Releases';
  renameInput.dispatchEvent(keyEvent('Enter', {target: renameInput}));
  await flush();
  assert.deepEqual(
    h.calls.filter((c) => c.path === '/h3c/library/folders').at(-1)?.body,
    {action: 'rename', name: 'Album', new_name: 'LP Releases'},
  );

  // Inline Delete button on custom folder opens confirm bar with destination <select> defaulting to General
  h.setFolders([
    {name: 'General', count: 2, total: 2},
    {name: 'LP Releases', count: 1, total: 1},
    {name: 'Shorts', count: 1, total: 1},
  ]);
  await h.manager.refresh();
  const lpHeader = folderHeaderByName(h.manager.dialog, 'LP Releases');
  buttonNamed(lpHeader, 'Delete').click();
  assert.equal(folderGroupByName(h.manager.dialog, 'LP Releases').dataset.expanded, 'false', 'clicking Delete must not expand folder');
  assert.equal(h.manager.confirmBar.hidden, false);
  assert.match(h.manager.confirmBar.textContent, /Move its projects to/);
  const destSelect = h.manager.confirmBar.querySelector('select');
  assert.ok(destSelect, 'delete folder confirm bar renders destination <select>');
  assert.equal(destSelect.value, 'General', 'destination <select> defaults to General');
  const destValues = destSelect.options.map((opt) => opt.value);
  assert.ok(!destValues.includes('LP Releases'), 'destination <select> excludes the folder being deleted');
  assert.ok(destValues.includes('General'));
  assert.ok(destValues.includes('Shorts'));

  // Confirm delete with default destination (General)
  buttonNamed(h.manager.confirmBar, 'Delete folder').click();
  await flush();
  assert.deepEqual(
    h.calls.filter((c) => c.path === '/h3c/library/folders').at(-1)?.body,
    {action: 'delete', name: 'LP Releases', move_to: 'General'},
  );

  // Confirm delete with custom destination (Shorts)
  buttonNamed(folderHeaderByName(h.manager.dialog, 'LP Releases'), 'Delete').click();
  const destSelect2 = h.manager.confirmBar.querySelector('select');
  destSelect2.value = 'Shorts';
  destSelect2.fire('change');
  buttonNamed(h.manager.confirmBar, 'Delete folder').click();
  await flush();
  assert.deepEqual(
    h.calls.filter((c) => c.path === '/h3c/library/folders').at(-1)?.body,
    {action: 'delete', name: 'LP Releases', move_to: 'Shorts'},
  );
  h.manager.destroy();
});

test('Studio.key guards ALL NLE shortcuts while Library Manager is open and opens library on Ctrl/Cmd+K', async () => {
  document.activeElement = document.body;
  const {Studio} = await import('../../web/h3c_studio.mjs');
  const calls = [];
  const mockStudio = {
    host: {
      undo: () => calls.push('undo'),
      project: null,
      editor: {
        setRangeIn: () => calls.push('in'),
        setRangeOut: () => calls.push('out'),
        clearRange: () => calls.push('clearRange'),
        deleteSelected: () => calls.push('delete'),
      },
    },
    libraryManager: {isOpen: true},
    openLibrary: () => calls.push('openLibrary'),
    togglePlayback: () => calls.push('play'),
    shuttle: (d) => calls.push(`shuttle:${d}`),
    splitAtPlayhead: () => calls.push('split'),
    addOrEditMarkerAtPlayhead: () => calls.push('marker'),
    close: () => calls.push('close'),
    currentPlayheadFrame: () => 0,
  };

  // While LibraryManager is open, NO shortcuts leak to Studio or timeline
  const leakedKeys = [
    [' ', {code: 'Space'}],
    ['j', {}],
    ['k', {}],
    ['l', {}],
    ['i', {}],
    ['o', {}],
    ['s', {}],
    ['m', {}],
    ['Delete', {}],
    ['Backspace', {}],
    ['Escape', {}],
    ['z', {ctrlKey: true}],
  ];
  for (const [k, extra] of leakedKeys) {
    const ev = keyEvent(k, {target: document.body, ...extra});
    Studio.prototype.key.call(mockStudio, ev);
    assert.equal(ev.stopped, true, `key ${k} must stop propagation while LibraryManager is open`);
  }
  assert.deepEqual(calls, [], 'no NLE or Studio actions should fire while LibraryManager is open');

  // When closed, Ctrl+K opens the library
  mockStudio.libraryManager.isOpen = false;
  const ctrlK = keyEvent('k', {ctrlKey: true, target: document.body});
  Studio.prototype.key.call(mockStudio, ctrlK);
  assert.equal(ctrlK.prevented, true);
  assert.equal(ctrlK.stopped, true);
  assert.deepEqual(calls, ['openLibrary']);

  // Inside an editable input, Ctrl+K does NOT steal focus to open library
  calls.length = 0;
  const textInput = document.createElement('input');
  Studio.prototype.key.call(mockStudio, keyEvent('k', {ctrlKey: true, target: textInput}));
  assert.deepEqual(calls, []);

  // When attached to a Managed API project, Ctrl/Cmd+K does NOT open local library
  calls.length = 0;
  mockStudio.host.project = {mode: 'attached', id: 'managed-1'};
  Studio.prototype.key.call(mockStudio, keyEvent('k', {metaKey: true, target: document.body}));
  assert.deepEqual(calls, []);
});

test('RC Studio renders ONE header project trigger (no duplicate select), wires LibraryManager with delete_media, removes + New story, and refreshes title on Brief edit', async () => {
  const prevWindow = globalThis.window;
  const prevMatchMedia = globalThis.matchMedia;
  const prevLocalStorage = globalThis.localStorage;
  const prevInnerWidth = globalThis.innerWidth;
  const prevInnerHeight = globalThis.innerHeight;
  const prevMutationObserver = globalThis.MutationObserver;
  const prevDocAdd = document.addEventListener;
  const prevDocRemove = document.removeEventListener;
  const prevSetProp = FakeElementProto.style;

  globalThis.window = {
    addEventListener() {},
    removeEventListener() {},
    visualViewport: null,
  };
  globalThis.matchMedia = () => ({matches: false, addEventListener() {}, removeEventListener() {}});
  globalThis.localStorage = {getItem: () => null, setItem() {}};
  globalThis.innerWidth = 1280;
  globalThis.innerHeight = 800;
  globalThis.MutationObserver = class { observe() {} disconnect() {} };
  document.addEventListener = () => {};
  document.removeEventListener = () => {};

  const origCreate = document.createElement.bind(document);
  document.createElement = (tag) => {
    const node = origCreate(tag);
    node.style.setProperty ??= (k, v) => { node.style[k] = v; };
    node.style.removeProperty ??= (k) => { delete node.style[k]; };
    return node;
  };

  try {
    const {Studio} = await import('../../web/h3c_studio.mjs');
    const studioInstance = new Studio();

    // Header has ONE project trigger button and ZERO story-switcher <select>
    assert.equal(studioInstance.bar.querySelectorAll('.h3cx-story-switcher').length, 0);
    assert.equal(studioInstance.bar.querySelectorAll('select').length, 0);
    const triggers = studioInstance.bar.querySelectorAll('.h3cx-project-trigger');
    assert.equal(triggers.length, 1);
    assert.equal(triggers[0].tagName, 'BUTTON');
    assert.equal(studioInstance.nameEl, triggers[0]);

    const libRequests = [];
    const switched = [];
    const removed = [];
    let newProjectArgs = null;
    const editorState = {story: {title: 'Stellar Cut'}, boxes: []};
    const host = {
      project: null,
      projectId: 'proj-rc-1',
      title() { return editorState.story.title || 'stellar_cut'; },
      sequenceName: () => 'stellar_cut',
      editor: {
        state: editorState,
        host: {projectAttached: false},
        typed() {},
        commit() {},
      },
      projectStore: {
        projectId: 'proj-rc-1',
        loadProject: async () => ({project: {id: 'proj-rc-1'}, checkpoints: []}),
      },
      libraryRequest: async (path, body) => {
        libRequests.push({path, body});
        return {
          ok: true,
          projects: sampleProjects(),
          folders: [{name: 'General', count: 2, total: 2}, {name: 'Album', count: 1, total: 1}],
          counts: {active: 4, pinned: 1, archived: 0, trash: 0, duplicates: 2, empty: 0, all: 4},
          default_folder: 'General',
        };
      },
      switchProject: async (id) => { switched.push(id); },
      handleCurrentProjectRemoved: async (ids, action) => { removed.push({ids, action}); },
      newProject: async (opts) => { newProjectArgs = opts; },
    };
    studioInstance.host = host;
    studioInstance.refreshProjectTrigger();

    assert.equal(studioInstance.nameLabel.textContent, 'Stellar Cut');
    assert.equal(studioInstance.nameEl.disabled, false);
    assert.equal(studioInstance.nameEl.title, 'Open project library (Ctrl/Cmd+K)');
    assert.equal(studioInstance.nameChevron.hidden, false);

    // Editing Story -> Brief title immediately refreshes the header project trigger
    studioInstance._updateStoryField('title', 'Stellar Cut Final', {typing: true});
    assert.equal(studioInstance.nameLabel.textContent, 'Stellar Cut Final');

    // Clicking the header project trigger opens LibraryManager configured for RC (canOpen=true, supportsDeleteMediaOption=true)
    studioInstance.nameEl.click();
    await flush();
    assert.ok(studioInstance.libraryManager);
    assert.equal(studioInstance.libraryManager.isOpen, true);
    assert.equal(studioInstance.libraryManager.canOpen(), true);
    assert.equal(studioInstance.libraryManager.supportsDeleteMediaOption(), true);
    assert.equal(studioInstance.libraryManager.adapter.currentId(), 'proj-rc-1');
    assert.ok(libRequests.some((r) => r.path.startsWith('/h3c/library/projects?')));

    // Adapter hooks route to RC host
    await studioInstance.libraryManager.adapter.openProject({id: 'p2'});
    assert.deepEqual(switched, ['p2']);
    await studioInstance.libraryManager.adapter.onCurrentRemoved(['proj-rc-1'], 'trash');
    assert.deepEqual(removed, [{ids: ['proj-rc-1'], action: 'trash'}]);

    // + New project inside LibraryManager closes manager and opens unified New project dialog with optional title + mandatory folder picker
    await studioInstance.libraryManager.adapter.createProject({folder: 'Album'});
    await flush();
    assert.equal(studioInstance.libraryManager.isOpen, false);
    assert.ok(studioInstance.newProjectDialog?.open, 'unified New project dialog opens');
    const titleInput = studioInstance.newProjectDialog.querySelector('input');
    const folderSelect = studioInstance.newProjectDialog.querySelector('select');
    assert.ok(titleInput, 'New project dialog includes optional title input');
    assert.ok(folderSelect, 'New project dialog includes Folder <select>');
    // Valid HTML: folder field is a <div> with explicit <label for="..."> pointing to folderSelect (never a <label> wrapping two controls)
    assert.equal(folderSelect.parentNode.tagName, 'DIV', 'folder field wrapper must be a <div>, not a <label> wrapping multiple controls');
    assert.equal(folderSelect.closest('label'), null, 'folderSelect must not be wrapped inside a <label> with sibling input');
    assert.ok(folderSelect.id, 'folderSelect has an id for explicit <label for=...>');
    const folderLabel = folderSelect.parentNode.querySelector('label');
    assert.ok(folderLabel, 'folder field has an explicit <label>');
    assert.equal(folderLabel.getAttribute('for'), folderSelect.id, 'folder <label> for attribute points to folderSelect.id');
    assert.equal(folderSelect.value, 'Album', 'Folder <select> pre-selects folder passed from LibraryManager');
    assert.ok(folderSelect.options.some((o) => o.value === 'General'));
    assert.ok(folderSelect.options.some((o) => o.value === '__new__'));
    titleInput.value = 'Fresh Draft';
    buttonNamed(studioInstance.newProjectDialog, 'Create project').click();
    await flush();
    // Selecting an existing folder passes {title, folder} WITHOUT createFolder: true
    assert.deepEqual(newProjectArgs, {title: 'Fresh Draft', folder: 'Album'});
    assert.equal(newProjectArgs.createFolder, undefined, 'existing folder selection must NOT pass createFolder: true');

    // + New folder… option reveals inline input and passes createFolder: true with typed folder name
    studioInstance.openNewProject();
    await flush();
    const folderSelect2 = studioInstance.newProjectDialog.querySelector('select');
    const newFolderInput = studioInstance.newProjectDialog.querySelector('.h3cx-new-folder-input');
    assert.ok(newFolderInput && newFolderInput.hidden === true, 'new folder input hidden until + New folder… chosen');
    assert.equal(newFolderInput.closest('label'), null, 'newFolderInput is a sibling control outside <label>');
    folderSelect2.value = '__new__';
    folderSelect2.fire('change');
    assert.equal(newFolderInput.hidden, false, 'selecting + New folder… reveals folder-name input');
    // Blank new folder name prevents submission
    newProjectArgs = null;
    buttonNamed(studioInstance.newProjectDialog, 'Create project').click();
    await flush();
    assert.equal(newProjectArgs, null, 'empty new folder name blocks submission');
    assert.equal(studioInstance.newProjectDialog.open, true, 'dialog stays open on empty new folder validation');
    newFolderInput.value = 'Commercials';
    buttonNamed(studioInstance.newProjectDialog, 'Create project').click();
    await flush();
    assert.deepEqual(newProjectArgs, {title: '', folder: 'Commercials', createFolder: true});

    // Authoritative server refresh prunes stale/deleted folders back to defaultFolder ('General')
    host._currentFolder = 'DeletedFolder';
    studioInstance.openNewProject();
    const folderSelect3 = studioInstance.newProjectDialog.querySelector('select');
    assert.equal(folderSelect3.value, 'DeletedFolder', 'optimistically seeded before async server refresh');
    await flush();
    const refreshedValues = folderSelect3.options.map((o) => o.value);
    assert.ok(!refreshedValues.includes('DeletedFolder'), 'authoritative server refresh prunes deleted/stale folder');
    assert.equal(folderSelect3.value, 'General', 'pruned deleted folder falls back to defaultFolder');
    studioInstance.newProjectDialog.close();
    host._currentFolder = null;

    // Project settings omits redundant "+ New story" and includes "Manage library…"
    await studioInstance.refreshProjectActions();
    const settingButtons = findAll(studioInstance.projectFiles, (n) => n.tagName === 'BUTTON').map((b) => b.textContent);
    assert.ok(!settingButtons.includes('+ New story'), 'redundant + New story button removed');
    assert.ok(settingButtons.includes('Manage library…'), 'Manage library button present in Project settings');

    // Managed API attached project makes header trigger plain/disabled
    host.project = {mode: 'attached', project: {name: 'Managed Film'}};
    studioInstance.refreshProjectTrigger();
    assert.equal(studioInstance.nameEl.disabled, true);
    assert.equal(studioInstance.nameEl.classList.contains('h3cx-name-plain'), true);
    assert.equal(studioInstance.nameChevron.hidden, true);
    studioInstance.libraryManager.destroy();
  } finally {
    document.createElement = origCreate;
    document.addEventListener = prevDocAdd;
    document.removeEventListener = prevDocRemove;
    globalThis.window = prevWindow;
    globalThis.matchMedia = prevMatchMedia;
    globalThis.localStorage = prevLocalStorage;
    globalThis.innerWidth = prevInnerWidth;
    globalThis.innerHeight = prevInnerHeight;
    globalThis.MutationObserver = prevMutationObserver;
    FakeElementProto.style = prevSetProp;
  }
});

test('LibraryManager passes client_id on /meta mutations and Studio syncs active host title & revision cleanly on rename', async () => {
  const renamed = [];
  const calls = [];
  const manager = new LibraryManager({
    mount: document.body,
    request: async (path, body) => {
      calls.push({path, body});
      if (path.startsWith('/h3c/library/projects?')) {
        return {ok: true, projects: sampleProjects(), folders: [{name: 'Album', count: 1}], counts: {active: 4, pinned: 1, archived: 0, trash: 0, duplicates: 2, empty: 0, all: 4}};
      }
      if (path === '/h3c/library/projects/p1/meta') {
        return {ok: true, project: {id: 'p1', title: body.title, display_title: body.title, revision: 8, disk_sig: 'sig-8'}};
      }
      return {ok: true};
    },
    currentId: () => 'p1',
    clientId: () => 'studio-tab-99',
    onCurrentRenamed: async (title, proj) => { renamed.push({title, proj}); },
    onMutated: () => {},
    searchDebounceMs: 0,
  });

  await manager.open();
  await manager.commitRename(sampleProjects()[0], 'Renamed Current Film');
  await manager.commitRename(sampleProjects()[1], 'Renamed Other Film');
  await manager.togglePin(sampleProjects()[1]);
  await manager.moveProject('p2', 'Album');
  await manager.setArchived('p2', true);

  const metaCalls = calls.filter((c) => c.path.endsWith('/meta'));
  assert.equal(metaCalls.length, 5);
  for (const call of metaCalls) {
    assert.equal(call.body.client_id, 'studio-tab-99', `meta call ${call.path} must include client_id`);
  }
  assert.equal(renamed.length, 1, 'onCurrentRenamed fires only for currently open project');
  assert.equal(renamed[0].title, 'Renamed Current Film');
  assert.equal(renamed[0].proj.revision, 8);
  manager.destroy();

  // Verify Studio.openLibrary wires clientId and onCurrentRenamed to update active host without false external conflict
  const {Studio} = await import('../../web/h3c_studio.mjs');
  const prevDocAdd = document.addEventListener;
  const prevDocRemove = document.removeEventListener;
  const prevWindow = globalThis.window;
  const prevMatchMedia = globalThis.matchMedia;
  const prevLocalStorage = globalThis.localStorage;
  const prevMutationObserver = globalThis.MutationObserver;
  const origCreate = document.createElement.bind(document);
  try {
    document.addEventListener = () => {};
    document.removeEventListener = () => {};
    globalThis.window = globalThis;
    globalThis.matchMedia = () => ({matches: false, addEventListener() {}, removeEventListener() {}});
    globalThis.localStorage = {getItem: () => null, setItem() {}};
    globalThis.MutationObserver = class { observe() {} disconnect() {} };
    document.createElement = (tag) => {
      const node = origCreate(tag);
      node.style.setProperty ??= function (k, v) { this[k] = v; };
      node.style.removeProperty ??= function (k) { delete this[k]; };
      return node;
    };

    const studioInstance = new Studio();
    const widget = {value: JSON.stringify({version: 1, story: {title: 'Before Rename', premise: 'Keep'}, boxes: []})};
    let editorLoaded = 0;
    const storeCalls = [];
    const host = {
      project: null,
      removed: false,
      projectId: 'p1',
      node: {properties: {h3c_project_revision: 5}, setDirtyCanvas() {}},
      widget,
      writeTimeline(text) { widget.value = text; },
      title() { return JSON.parse(widget.value).story?.title || 'seq'; },
      sequenceName: () => 'seq',
      editor: {
        state: JSON.parse(widget.value),
        host: {projectAttached: false, read: () => widget.value},
        flushTyping() {},
        load() { editorLoaded += 1; this.state = JSON.parse(widget.value); },
      },
      projectStore: {
        projectId: 'p1',
        clientId: 'tab-studio-7',
        revision: 5,
        diskSig: 'sig-5',
        lastLoaded: {id: 'p1', title: 'Before Rename', revision: 5, disk_sig: 'sig-5', timeline: {version: 1, story: {title: 'Before Rename'}, boxes: []}},
        pollMeta: async () => ({ok: true, revision: 6, disk_sig: 'sig-6'}),
      },
      libraryRequest: async (path, body) => {
        storeCalls.push({path, body});
        if (path.startsWith('/h3c/library/projects?')) {
          return {ok: true, projects: sampleProjects(), folders: [], counts: {active: 4, pinned: 1, archived: 0, trash: 0, duplicates: 2, empty: 0, all: 4}};
        }
        return {ok: true, project: {id: 'p1', title: body.title, display_title: body.title}};
      },
    };
    studioInstance.host = host;
    await studioInstance.openLibrary();
    assert.equal(studioInstance.libraryManager.adapter.clientId(), 'tab-studio-7');

    await studioInstance.libraryManager.commitRename(sampleProjects()[0], 'After Rename');
    const renamePost = storeCalls.find((c) => c.path === '/h3c/library/projects/p1/meta');
    assert.deepEqual(renamePost?.body, {title: 'After Rename', client_id: 'tab-studio-7'});
    assert.equal(JSON.parse(widget.value).story.title, 'After Rename');
    assert.equal(JSON.parse(widget.value).story.premise, 'Keep');
    assert.equal(editorLoaded, 1);
    assert.equal(host.projectStore.revision, 6);
    assert.equal(host.projectStore.diskSig, 'sig-6');
    assert.equal(host.projectStore.lastLoaded.title, 'After Rename');
    assert.equal(host.node.properties.h3c_project_revision, 6);
    assert.equal(studioInstance.nameLabel.textContent, 'After Rename');
    studioInstance.libraryManager.destroy();
  } finally {
    document.createElement = origCreate;
    document.addEventListener = prevDocAdd;
    document.removeEventListener = prevDocRemove;
    globalThis.window = prevWindow;
    globalThis.matchMedia = prevMatchMedia;
    globalThis.localStorage = prevLocalStorage;
    globalThis.MutationObserver = prevMutationObserver;
  }
});

test('mobile CSS restores 44px touch targets on .h3cl-folder-actions .h3cl-btn and .h3cl-actions .h3cl-btn', async () => {
  const h = createHarness();
  await h.manager.open();
  const css = document.getElementById('h3cl-style')?.textContent ?? '';
  const mobileMatch = /@media\s*\(\s*max-width:\s*600px\s*\)\s*\{([\s\S]*?)\n\}/.exec(css);
  assert.ok(mobileMatch, 'h3cl-style must include @media (max-width:600px) block');
  const mobileCss = mobileMatch[1];
  assert.match(
    mobileCss,
    /\.h3cl-folder-actions\s+\.h3cl-btn\s*,\s*\.h3cl-actions\s+\.h3cl-btn\s*\{[^}]*min-height:\s*44px[^}]*padding:\s*8px\s+10px/i,
    'mobile CSS must override 26px specificity on folder and row action buttons to 44px touch targets',
  );
  h.manager.destroy();
});

test('toggleFolder preserves keyboard focus on toggled folder summary across expand (including async refresh) and collapse', async () => {
  let resolveRefresh = null;
  let holdNextFolderFetch = false;
  const h = createHarness({
    request: async (path) => {
      if (holdNextFolderFetch && path.includes('folder=Album') && path.includes('include_projects=1')) {
        holdNextFolderFetch = false;
        await new Promise((r) => { resolveRefresh = r; });
      }
      return undefined;
    },
  });
  await h.manager.open();

  // Simulate real browser behavior: destroying the focused node via replaceChildren() drops activeElement to document.body.
  const origReplace = h.manager.listEl.replaceChildren.bind(h.manager.listEl);
  h.manager.listEl.replaceChildren = (...nodes) => {
    const active = document.activeElement;
    if (active && h.manager.listEl.contains(active)) {
      document.activeElement = document.body;
    }
    return origReplace(...nodes);
  };

  // 1. Focus Album <summary> and toggle to expand (async fetch held).
  try {
    const initialSummary = folderSummaryByName(h.manager.dialog, 'Album');
    initialSummary.focus();
    assert.equal(document.activeElement, initialSummary);

    holdNextFolderFetch = true;
    initialSummary.click();
    // Immediately after loading render, focus must be restored onto the NEW loading <summary>, not document.body.
    const loadingSummary = folderSummaryByName(h.manager.dialog, 'Album');
    assert.notEqual(loadingSummary, initialSummary);
    assert.equal(document.activeElement, loadingSummary, 'focus must remain on Album summary during loading render');

    // Resolve async refresh -> focus must remain on the final re-rendered Album <summary>.
    resolveRefresh();
    resolveRefresh = null;
    await flush();
    const expandedSummary = folderSummaryByName(h.manager.dialog, 'Album');
    assert.notEqual(expandedSummary, loadingSummary);
    assert.equal(document.activeElement, expandedSummary, 'focus must remain on Album summary after async refresh');

    // 2. Toggle again to collapse -> focus must remain on the re-rendered collapsed Album <summary>.
    expandedSummary.click();
    await flush();
    const collapsedSummary = folderSummaryByName(h.manager.dialog, 'Album');
    assert.notEqual(collapsedSummary, expandedSummary);
    assert.equal(document.activeElement, collapsedSummary, 'focus must remain on Album summary after collapse');

    // 3. If user moves focus elsewhere (e.g. searchInput) while async expand refresh is pending, do NOT steal focus back.
    holdNextFolderFetch = true;
    collapsedSummary.click();
    h.manager.searchInput.focus();
    assert.equal(document.activeElement, h.manager.searchInput);
    resolveRefresh();
    resolveRefresh = null;
    await flush();
    assert.equal(document.activeElement, h.manager.searchInput, 'async refresh must not steal focus moved by user');
  } finally {
    resolveRefresh?.();
    h.manager.destroy();
  }
});

test('onKeydown does not hijack ArrowDown or ArrowUp on <select> or non-search/non-checkbox <input> controls', async () => {
  const h = createHarness();
  await h.manager.open();
  folderSummaryByName(h.manager.dialog, 'General').click();
  await flush();
  assert.equal(h.manager.projects.length, 2, 'General folder has 2 projects for arrow navigation');
  assert.equal(h.manager.focusedIndex, 0);

  // Folder filter <select> and Sort <select>
  for (const selectEl of [h.manager.folderSelect, h.manager.sortSelect]) {
    const down = keyEvent('ArrowDown', {target: selectEl});
    h.manager.dialog.dispatchEvent(down);
    assert.equal(down.prevented, false, 'ArrowDown on <select> must not call preventDefault()');
    assert.equal(h.manager.focusedIndex, 0, 'ArrowDown on <select> must not move focusedIndex');

    const up = keyEvent('ArrowUp', {target: selectEl});
    h.manager.dialog.dispatchEvent(up);
    assert.equal(up.prevented, false, 'ArrowUp on <select> must not call preventDefault()');
    assert.equal(h.manager.focusedIndex, 0, 'ArrowUp on <select> must not move focusedIndex');
  }

  // Row Move <select>
  const row2 = findAll(h.manager.dialog, (n) => n.dataset.id === 'p2')[0];
  buttonNamed(row2, 'Move').click();
  const moveSelect = findAll(h.manager.dialog, (n) => n.classList.contains('h3cl-move-select'))[0];
  assert.ok(moveSelect);
  const moveDown = keyEvent('ArrowDown', {target: moveSelect});
  h.manager.dialog.dispatchEvent(moveDown);
  assert.equal(moveDown.prevented, false);
  assert.equal(h.manager.focusedIndex, 0);

  // Generic non-search, non-checkbox <input type="text">
  const textInput = document.createElement('input');
  textInput.type = 'text';
  const inputDown = keyEvent('ArrowDown', {target: textInput});
  h.manager.dialog.dispatchEvent(inputDown);
  assert.equal(inputDown.prevented, false, 'ArrowDown on text <input> must not call preventDefault()');
  assert.equal(h.manager.focusedIndex, 0);

  // Search <input type="search"> still supports ArrowDown / ArrowUp into the list
  const searchDown = keyEvent('ArrowDown', {target: h.manager.searchInput});
  h.manager.dialog.dispatchEvent(searchDown);
  assert.equal(searchDown.prevented, true);
  assert.equal(h.manager.focusedIndex, 1);

  h.manager.destroy();
});

test('Studio rememberDisclosures + MutationObserver does not block toggling Project Library folders open and closed', async () => {
  const prevWindow = globalThis.window;
  const prevMatchMedia = globalThis.matchMedia;
  const prevLocalStorage = globalThis.localStorage;
  const prevInnerWidth = globalThis.innerWidth;
  const prevInnerHeight = globalThis.innerHeight;
  const prevMutationObserver = globalThis.MutationObserver;
  const prevDocAdd = document.addEventListener;
  const prevDocRemove = document.removeEventListener;

  const storageMap = new Map();
  globalThis.localStorage = {
    getItem: (k) => (storageMap.has(k) ? storageMap.get(k) : null),
    setItem: (k, v) => { storageMap.set(k, String(v)); },
  };
  globalThis.window = {
    addEventListener() {},
    removeEventListener() {},
    visualViewport: null,
  };
  globalThis.matchMedia = () => ({matches: false, addEventListener() {}, removeEventListener() {}});
  globalThis.innerWidth = 1280;
  globalThis.innerHeight = 800;
  document.addEventListener = () => {};
  document.removeEventListener = () => {};

  const observers = new Set();
  globalThis.MutationObserver = class {
    constructor(cb) {
      this.cb = cb;
      this.root = null;
    }
    observe(target) {
      this.root = target;
      observers.add(this);
    }
    disconnect() {
      observers.delete(this);
    }
  };

  const notifyAdded = (parent, addedNodes) => {
    const clean = addedNodes.filter((n) => n && typeof n === 'object');
    if (!clean.length) return;
    queueMicrotask(() => {
      for (const obs of [...observers]) {
        if (obs.root && obs.root.contains(parent)) {
          obs.cb([{type: 'childList', target: parent, addedNodes: clean, removedNodes: []}]);
        }
      }
    });
  };

  const origCreate = document.createElement.bind(document);
  const captureMap = new WeakMap();
  const patchBrowserSemantics = (node) => {
    node.style.setProperty ??= (k, v) => { node.style[k] = v; };
    node.style.removeProperty ??= (k) => { delete node.style[k]; };
    Object.defineProperty(node, 'parentElement', {
      configurable: true,
      get() {
        return this.parentNode?.nodeType === 1 ? this.parentNode : null;
      },
    });
    Object.defineProperty(node, 'isConnected', {
      configurable: true,
      get() {
        for (let cur = this; cur; cur = cur.parentNode) {
          if (cur === document.body || cur === document.head || cur.classList?.contains?.('h3cx-studio')) return true;
        }
        return false;
      },
    });
    const baseAdd = node.addEventListener.bind(node);
    node.addEventListener = (type, fn, options) => {
      const capture = options === true || Boolean(options?.capture);
      if (capture) {
        let byType = captureMap.get(node);
        if (!byType) { byType = new Map(); captureMap.set(node, byType); }
        if (!byType.has(type)) byType.set(type, []);
        byType.get(type).push(fn);
        return;
      }
      baseAdd(type, fn);
    };
    const baseAppend = node.append.bind(node);
    node.append = (...children) => {
      baseAppend(...children);
      notifyAdded(node, children);
    };
  };

  document.createElement = (tag) => {
    const node = origCreate(tag);
    patchBrowserSemantics(node);
    return node;
  };

  const browserClick = (target) => {
    let defaultPrevented = false;
    let propagationStopped = false;
    const path = [];
    for (let cur = target; cur; cur = cur.parentNode) path.push(cur);
    const event = {
      type: 'click',
      bubbles: true,
      button: 0,
      target,
      get defaultPrevented() { return defaultPrevented; },
      preventDefault() { defaultPrevented = true; },
      stopPropagation() { propagationStopped = true; },
    };
    for (let i = path.length - 1; i >= 1 && !propagationStopped; i -= 1) {
      const listeners = captureMap.get(path[i])?.get('click') ?? [];
      for (const fn of [...listeners]) fn(event);
    }
    for (let i = 0; i < path.length && !propagationStopped; i += 1) {
      const listeners = path[i].listeners?.get('click') ?? [];
      for (const fn of [...listeners]) fn(event);
    }
    if (!defaultPrevented) {
      const summary = target.closest?.('summary');
      const details = summary?.parentNode;
      if (details?.tagName === 'DETAILS') details.open = !details.open;
    }
    return event;
  };

  const waitTick = () => new Promise((resolve) => setTimeout(resolve, 5));

  try {
    const {Studio} = await import('../../web/h3c_studio.mjs');
    const studioInstance = new Studio();
    const host = {
      project: null,
      projectId: 'p1',
      title: () => 'Stellar Cut',
      sequenceName: () => 'stellar_cut',
      editor: {state: {story: {title: 'Stellar Cut'}, boxes: []}, host: {projectAttached: false}},
      projectStore: {projectId: 'p1', loadProject: async () => ({project: {id: 'p1'}, checkpoints: []})},
      libraryRequest: async (path) => {
        await waitTick();
        const qs = new URLSearchParams(path.split('?')[1] ?? '');
        const includeProjects = qs.get('include_projects') !== '0';
        const folder = qs.get('folder') || '';
        const all = sampleProjects();
        const filtered = includeProjects
          ? (folder ? all.filter((p) => (p.folder || 'General') === folder) : all)
          : [];
        return {
          ok: true,
          projects: filtered,
          folders: [{name: 'General', count: 2, total: 2}, {name: 'Album', count: 1, total: 1}],
          counts: {active: 4, pinned: 1, archived: 0, trash: 0, duplicates: 2, empty: 0, all: 4},
          default_folder: 'General',
        };
      },
      switchProject: async () => {},
      handleCurrentProjectRemoved: async () => {},
      newProject: async () => {},
    };
    studioInstance.host = host;
    studioInstance.refreshProjectTrigger();

    await studioInstance.openLibrary();
    await waitTick();
    await flush();

    // 1. Click General folder summary to toggle open
    const s1 = folderSummaryByName(studioInstance.libraryManager.dialog, 'General');
    assert.ok(s1, 'General folder summary exists');
    browserClick(s1);
    await waitTick();
    await flush();
    await waitTick();

    const g1 = folderGroupByName(studioInstance.libraryManager.dialog, 'General');
    assert.equal(g1?.dataset.expanded, 'true', 'General folder stays expanded after async load and disclosure timers');
    assert.equal(
      findAll(g1, (n) => n.classList?.contains?.('h3cl-row')).length,
      2,
      'General folder renders its 2 projects while open',
    );

    // 2. Click General folder toggle again to collapse
    browserClick(folderSummaryByName(studioInstance.libraryManager.dialog, 'General'));
    await waitTick();
    await flush();
    assert.equal(
      folderGroupByName(studioInstance.libraryManager.dialog, 'General')?.dataset.expanded,
      'false',
      'General folder collapses on second click',
    );

    // 3. Click General folder toggle a third time to expand again
    browserClick(folderSummaryByName(studioInstance.libraryManager.dialog, 'General'));
    await waitTick();
    await flush();
    await waitTick();
    assert.equal(
      folderGroupByName(studioInstance.libraryManager.dialog, 'General')?.dataset.expanded,
      'true',
      'General folder expands cleanly on third click',
    );

    // 4. Plain uncontrolled Studio <details> sections still remember their user-toggled state across DOM rebuilds
    const makePlainDetails = () => {
      const d = document.createElement('details');
      d.className = 'h3ct-advanced';
      const sum = document.createElement('summary');
      sum.textContent = 'Long continuing chains';
      d.append(sum);
      return {d, sum};
    };
    const firstPlain = makePlainDetails();
    firstPlain.d.open = true;
    studioInstance.pages.project.append(firstPlain.d);
    await flush();
    browserClick(firstPlain.sum); // native toggle -> false
    assert.equal(firstPlain.d.open, false);
    await waitTick();
    firstPlain.d.remove();

    const rebuiltPlain = makePlainDetails();
    rebuiltPlain.d.open = true;
    studioInstance.pages.project.append(rebuiltPlain.d);
    await flush();
    assert.equal(rebuiltPlain.d.open, false, 'plain Studio <details> disclosure choice is still remembered');

    studioInstance.libraryManager.destroy();
  } finally {
    observers.clear();
    document.activeElement = null;
    document.createElement = origCreate;
    document.addEventListener = prevDocAdd;
    document.removeEventListener = prevDocRemove;
    globalThis.window = prevWindow;
    globalThis.matchMedia = prevMatchMedia;
    globalThis.localStorage = prevLocalStorage;
    globalThis.innerWidth = prevInnerWidth;
    globalThis.innerHeight = prevInnerHeight;
    globalThis.MutationObserver = prevMutationObserver;
  }
});

test('Studio Project settings button and Project library trigger toggle open and closed cleanly', async () => {
  const prevWindow = globalThis.window;
  const prevMatchMedia = globalThis.matchMedia;
  const prevLocalStorage = globalThis.localStorage;
  const prevInnerWidth = globalThis.innerWidth;
  const prevInnerHeight = globalThis.innerHeight;
  const prevMutationObserver = globalThis.MutationObserver;
  const prevDocAdd = document.addEventListener;
  const prevDocRemove = document.removeEventListener;

  globalThis.window = {addEventListener() {}, removeEventListener() {}, visualViewport: null};
  globalThis.matchMedia = () => ({matches: false, addEventListener() {}, removeEventListener() {}});
  globalThis.localStorage = {getItem: () => null, setItem() {}};
  globalThis.innerWidth = 1280;
  globalThis.innerHeight = 800;
  globalThis.MutationObserver = class { observe() {} disconnect() {} };
  document.addEventListener = () => {};
  document.removeEventListener = () => {};

  const origCreate = document.createElement.bind(document);
  document.createElement = (tag) => {
    const node = origCreate(tag);
    node.style.setProperty ??= (k, v) => { node.style[k] = v; };
    node.style.removeProperty ??= (k) => { delete node.style[k]; };
    return node;
  };

  try {
    const {Studio} = await import('../../web/h3c_studio.mjs');
    const studioInstance = new Studio();
    const expandedCalls = [];
    const host = {
      project: null,
      projectId: 'proj-toggle-1',
      title: () => 'Toggle Demo',
      sequenceName: () => 'toggle_demo',
      watch: () => ({running: false, turn: false}),
      editor: {
        state: {story: {title: 'Toggle Demo'}, boxes: []},
        host: {projectAttached: false},
        box: () => null,
        renderHint() {},
        setLaneView() {},
        flushHiddenViews() {},
        regions: () => ({}),
        expandedTimeline: {
          active: false,
          setActive(on) { this.active = Boolean(on); expandedCalls.push(Boolean(on)); },
          setZoom() {},
          render() {},
          setLivePreview() {},
          computeDefaultZoom: () => 1,
        },
      },
      projectStore: {
        projectId: 'proj-toggle-1',
        loadProject: async () => ({project: {id: 'proj-toggle-1'}, checkpoints: []}),
      },
      libraryRequest: async () => ({
        ok: true,
        projects: sampleProjects(),
        folders: [{name: 'General', count: 2, total: 2}],
        counts: {active: 4, pinned: 1, archived: 0, trash: 0, duplicates: 2, empty: 0, all: 4},
        default_folder: 'General',
      }),
    };
    studioInstance.host = host;
    studioInstance.root.hidden = false;
    studioInstance.refreshProjectTrigger();
    studioInstance.renderNavigation();

    // 1. Project settings button toggles Project settings focus page on and off (Viewer mode)
    assert.equal(studioInstance.focusPage, null);
    assert.equal(studioInstance.projectButton.getAttribute('aria-pressed'), 'false');

    studioInstance.projectButton.click();
    await flush();
    assert.equal(studioInstance.focusPage, 'project');
    assert.equal(studioInstance.projectButton.getAttribute('aria-pressed'), 'true');
    assert.equal(studioInstance.focus.hidden, false);
    assert.equal(studioInstance.player.hidden, true);

    studioInstance.projectButton.click();
    await flush();
    assert.equal(studioInstance.focusPage, null, 'clicking Project settings while active toggles back to Viewer');
    assert.equal(studioInstance.projectButton.getAttribute('aria-pressed'), 'false');
    assert.equal(studioInstance.focus.hidden, true);
    assert.equal(studioInstance.player.hidden, false);

    // 2. When opened from Expanded Timeline View, toggling Project settings off returns to Expanded Timeline View
    studioInstance.setTimelineExpanded(true);
    assert.equal(studioInstance.isTimelineExpanded(), true);

    studioInstance.projectButton.click();
    await flush();
    assert.equal(studioInstance.focusPage, 'project');
    assert.equal(studioInstance.projectButton.getAttribute('aria-pressed'), 'true');
    assert.equal(studioInstance.isTimelineExpanded(), false);

    studioInstance.projectButton.click();
    await flush();
    assert.equal(studioInstance.focusPage, null);
    assert.equal(studioInstance.projectButton.getAttribute('aria-pressed'), 'false');
    assert.equal(studioInstance.isTimelineExpanded(), true, 'toggling Project settings off restores Expanded View');
    studioInstance.setTimelineExpanded(false);

    // 3. Project library trigger (nameEl) and Ctrl/Cmd+K toggle LibraryManager open and closed + sync aria-expanded
    assert.equal(studioInstance.nameEl.getAttribute('aria-expanded'), 'false');
    studioInstance.nameEl.click();
    await flush();
    assert.equal(studioInstance.libraryManager?.isOpen, true);
    assert.equal(studioInstance.nameEl.getAttribute('aria-expanded'), 'true');

    // Clicking nameEl again while open toggles it closed
    studioInstance.nameEl.click();
    await flush();
    assert.equal(studioInstance.libraryManager?.isOpen, false);
    assert.equal(studioInstance.nameEl.getAttribute('aria-expanded'), 'false');

    // Ctrl+K opens, and Ctrl+K inside the open LibraryManager dialog toggles it closed
    studioInstance.key(keyEvent('k', {ctrlKey: true, target: document.body}));
    await flush();
    assert.equal(studioInstance.libraryManager?.isOpen, true);
    assert.equal(studioInstance.nameEl.getAttribute('aria-expanded'), 'true');

    const closeKey = keyEvent('k', {ctrlKey: true, target: studioInstance.libraryManager.searchInput});
    studioInstance.libraryManager.dialog.dispatchEvent(closeKey);
    assert.equal(closeKey.prevented, true);
    assert.equal(studioInstance.libraryManager.isOpen, false);
    assert.equal(studioInstance.nameEl.getAttribute('aria-expanded'), 'false');

    studioInstance.libraryManager.destroy();
  } finally {
    document.createElement = origCreate;
    document.addEventListener = prevDocAdd;
    document.removeEventListener = prevDocRemove;
    globalThis.window = prevWindow;
    globalThis.matchMedia = prevMatchMedia;
    globalThis.localStorage = prevLocalStorage;
    globalThis.innerWidth = prevInnerWidth;
    globalThis.innerHeight = prevInnerHeight;
    globalThis.MutationObserver = prevMutationObserver;
  }
});

test('overflow menu binds role=menu/menuitem, roving tabIndex, arrow/Home/End navigation, Escape focus restoration, and Tab close', async () => {
  const h = createHarness();
  await h.manager.open();
  folderSummaryByName(h.manager.dialog, 'General').click();
  await flush();
  assert.equal(h.manager.projects.length, 2);
  assert.equal(h.manager.focusedIndex, 0);

  const row2 = () => findAll(h.manager.dialog, (n) => n.dataset.id === 'p2')[0];
  const moreBtn2 = () => row2().querySelector('.h3cl-more-btn');

  // Trigger exposes aria-haspopup="menu" and aria-expanded="false" while closed
  assert.equal(moreBtn2().getAttribute('aria-haspopup'), 'menu');
  assert.equal(moreBtn2().getAttribute('aria-expanded'), 'false');
  assert.equal(row2().querySelector('.h3cl-menu'), null);

  // Opening menu binds menu/menuitem semantics, roving tabIndex, and focuses the first item
  moreBtn2().click();
  assert.equal(moreBtn2().getAttribute('aria-haspopup'), 'menu');
  assert.equal(moreBtn2().getAttribute('aria-expanded'), 'true');
  const menu = row2().querySelector('.h3cl-menu');
  assert.ok(menu, 'overflow menu is rendered');
  assert.equal(menu.getAttribute('role'), 'menu');
  assert.match(menu.getAttribute('aria-label') ?? '', /^More actions for /);

  const items = menu.querySelectorAll('button');
  assert.equal(items.length, 4);
  for (const item of items) {
    assert.equal(item.getAttribute('role'), 'menuitem');
  }
  assert.deepEqual(items.map((item) => item.tabIndex), [0, -1, -1, -1]);
  assert.equal(document.activeElement, items[0], 'first menuitem receives initial focus');

  // ArrowDown / ArrowUp / End / Home move roving tabIndex and focus without moving row focusedIndex
  const down1 = keyEvent('ArrowDown', {target: items[0]});
  items[0].dispatchEvent(down1);
  assert.equal(down1.prevented, true);
  assert.equal(down1.stopped, true);
  assert.equal(document.activeElement, items[1]);
  assert.deepEqual(items.map((item) => item.tabIndex), [-1, 0, -1, -1]);
  assert.equal(h.manager.focusedIndex, 0, 'ArrowDown inside menu must not move row focusedIndex');

  const endEv = keyEvent('End', {target: items[1]});
  items[1].dispatchEvent(endEv);
  assert.equal(document.activeElement, items[3]);
  assert.deepEqual(items.map((item) => item.tabIndex), [-1, -1, -1, 0]);

  const downWrap = keyEvent('ArrowDown', {target: items[3]});
  items[3].dispatchEvent(downWrap);
  assert.equal(document.activeElement, items[0], 'ArrowDown wraps from last to first menuitem');

  const upWrap = keyEvent('ArrowUp', {target: items[0]});
  items[0].dispatchEvent(upWrap);
  assert.equal(document.activeElement, items[3], 'ArrowUp wraps from first to last menuitem');
  assert.equal(h.manager.focusedIndex, 0, 'ArrowUp inside menu must not move row focusedIndex');

  const homeEv = keyEvent('Home', {target: items[3]});
  items[3].dispatchEvent(homeEv);
  assert.equal(document.activeElement, items[0]);
  assert.deepEqual(items.map((item) => item.tabIndex), [0, -1, -1, -1]);

  // Escape closes menu in place, keeps dialog open, resets aria-expanded, and restores focus to the same trigger
  const prevMoreBtn = moreBtn2();
  const escEv = keyEvent('Escape', {target: items[0]});
  items[0].dispatchEvent(escEv);
  assert.equal(escEv.prevented, true);
  assert.equal(escEv.stopped, true);
  assert.equal(h.manager.isOpen, true, 'Escape from menu must not close dialog');
  assert.equal(h.manager.menuOpenId, null);
  assert.equal(row2().querySelector('.h3cl-menu'), null);
  const restoredBtn = moreBtn2();
  assert.equal(restoredBtn, prevMoreBtn, 'Escape closes menu in place without rebuilding .h3cl-more-btn');
  assert.equal(restoredBtn.getAttribute('aria-haspopup'), 'menu');
  assert.equal(restoredBtn.getAttribute('aria-expanded'), 'false');
  assert.equal(document.activeElement, restoredBtn, 'Escape restores focus to .h3cl-more-btn');

  // dismissSubState() also restores focus to .h3cl-more-btn
  moreBtn2().click();
  assert.ok(row2().querySelector('.h3cl-menu'));
  h.manager.dismissSubState();
  assert.equal(h.manager.menuOpenId, null);
  assert.equal(row2().querySelector('.h3cl-menu'), null);
  assert.equal(document.activeElement, moreBtn2(), 'dismissSubState restores focus to .h3cl-more-btn');

  // Tab to next row's control and Shift+Tab to .h3cl-more-btn close the menu in place without rebuilding listEl
  moreBtn2().click();
  const row3 = () => findAll(h.manager.dialog, (n) => n.dataset.id === 'p3')[0];
  const p2RowForTab = row2();
  const p2MoreForTab = moreBtn2();
  const p3CheckForTab = row3().querySelector('.h3cl-check');
  const tabMenu = p2RowForTab.querySelector('.h3cl-menu');
  const tabItem = tabMenu.querySelectorAll('[role="menuitem"]')[0];
  const tabEv = keyEvent('Tab', {target: tabItem});
  tabItem.dispatchEvent(tabEv);
  assert.equal(tabEv.prevented, false, 'Tab must allow browser focus advancement');
  assert.equal(h.manager.menuOpenId, null);
  // Simulate browser advancing focus to the next row's checkbox before the deferred detach tick runs
  p3CheckForTab.focus();
  await new Promise((resolve) => setTimeout(resolve, 10));
  assert.equal(p2RowForTab.querySelector('.h3cl-menu'), null, 'deferred detach removes menu after Tab');
  assert.equal(p2RowForTab.dataset.menuOpen, undefined, 'Tab close clears row data-menu-open');
  assert.equal(p2MoreForTab.getAttribute('aria-expanded'), 'false');
  assert.equal(h.manager.listEl.contains(p3CheckForTab), true, 'next row checkbox remains connected in listEl');
  assert.equal(row3().querySelector('.h3cl-check'), p3CheckForTab, 'listEl was not rebuilt on Tab close');
  assert.equal(document.activeElement, p3CheckForTab, 'Tab focus stays on next row checkbox');

  // Shift+Tab to .h3cl-more-btn also keeps the trigger connected and focused (and dynamic toggle still works)
  p2MoreForTab.click();
  const p2RowForShiftTab = row2();
  const p2MoreForShiftTab = moreBtn2();
  const shiftTabItem = p2RowForShiftTab.querySelectorAll('[role="menuitem"]')[0];
  const shiftTabEv = keyEvent('Tab', {target: shiftTabItem, shiftKey: true});
  shiftTabItem.dispatchEvent(shiftTabEv);
  assert.equal(shiftTabEv.prevented, false, 'Shift+Tab must allow browser focus retreat');
  p2MoreForShiftTab.focus();
  await new Promise((resolve) => setTimeout(resolve, 10));
  assert.equal(p2RowForShiftTab.querySelector('.h3cl-menu'), null, 'deferred detach removes menu after Shift+Tab');
  assert.equal(p2RowForShiftTab.dataset.menuOpen, undefined);
  assert.equal(p2MoreForShiftTab.getAttribute('aria-expanded'), 'false');
  assert.equal(h.manager.listEl.contains(p2MoreForShiftTab), true, '.h3cl-more-btn remains connected in listEl');
  assert.equal(moreBtn2(), p2MoreForShiftTab, 'listEl was not rebuilt on Shift+Tab close');
  assert.equal(document.activeElement, p2MoreForShiftTab, 'Shift+Tab focus stays on .h3cl-more-btn');

  // Dynamic toggle on the same trigger after in-place close reopens and closes cleanly
  p2MoreForShiftTab.click();
  assert.equal(h.manager.menuOpenId, 'p2', 'clicking same trigger after in-place close reopens menu');
  const reopenedMoreBtn = moreBtn2();
  reopenedMoreBtn.click();
  assert.equal(h.manager.menuOpenId, null, 'clicking trigger while open closes menu in place');
  assert.equal(reopenedMoreBtn.getAttribute('aria-expanded'), 'false');
  assert.equal(document.activeElement, reopenedMoreBtn);
  reopenedMoreBtn.click();
  assert.equal(h.manager.menuOpenId, 'p2', 'clicking same trigger again reopens menu');
  h.manager._closeMenu({restoreFocus: false});

  // Missing project row during dismissSubState skips focusing without throwing
  moreBtn2().click();
  row2().remove();
  h.manager.projects = h.manager.projects.filter((p) => p.id !== 'p2');
  assert.doesNotThrow(() => h.manager.dismissSubState());
  assert.equal(h.manager.menuOpenId, null);

  // close() destroys active menu handle cleanly
  h.manager.projects = sampleProjects().filter((p) => p.folder === 'General');
  h.manager.renderList();
  moreBtn2().click();
  assert.ok(h.manager._activeMenuHandle);
  h.manager.close();
  assert.equal(h.manager._activeMenuHandle, null);

  h.manager.destroy();
});

test('overflow menu closes on outside click without stealing focus and cleans up on async/state-clearing paths', async () => {
  let failMutation = false;
  let pendingResolve = null;
  const h = createHarness({
    request: async (path) => {
      if (path.endsWith('/duplicate') || path.endsWith('/meta') || path.endsWith('/trash')) {
        if (failMutation) throw new Error('Simulated network failure');
        if (pendingResolve === 'hold') {
          await new Promise((resolve) => { pendingResolve = resolve; });
        }
        return {ok: true};
      }
      return undefined;
    },
  });
  await h.manager.open();
  folderSummaryByName(h.manager.dialog, 'General').click();
  await flush();

  const row2 = () => findAll(h.manager.dialog, (n) => n.dataset.id === 'p2')[0];
  const moreBtn2 = () => row2().querySelector('.h3cl-more-btn');

  // Outside pointerdown on searchInput closes menu in place without stealing focus
  moreBtn2().click();
  const triggerBeforeOutside = moreBtn2();
  assert.ok(row2().querySelector('.h3cl-menu'));
  h.manager.searchInput.focus();
  h.manager.searchInput.dispatchEvent({type: 'pointerdown', bubbles: true, target: h.manager.searchInput});
  assert.equal(h.manager.menuOpenId, null);
  assert.equal(h.manager._activeMenuHandle, null);
  assert.equal(row2().querySelector('.h3cl-menu'), null, 'outside pointerdown detaches .h3cl-menu');
  assert.equal(row2().dataset.menuOpen, undefined);
  assert.equal(triggerBeforeOutside.getAttribute('aria-expanded'), 'false');
  assert.equal(document.activeElement, h.manager.searchInput, 'outside click keeps focus on searchInput');

  // Subsequent Escape in searchInput closes dialog instead of stealing focus back to .h3cl-more-btn
  const escFromSearch = keyEvent('Escape', {target: h.manager.searchInput});
  h.manager.dialog.dispatchEvent(escFromSearch);
  assert.equal(h.manager.isOpen, false, 'Escape after outside-click dismissal closes dialog');
  assert.notEqual(document.activeElement, triggerBeforeOutside);

  // Reopen and verify dismissSubState() does NOT steal focus when focus is in searchInput,
  // but DOES restore focus when focus is lost to document.body
  await h.manager.open();
  folderSummaryByName(h.manager.dialog, 'General').click();
  await flush();
  moreBtn2().click();
  h.manager.searchInput.focus();
  h.manager.dismissSubState();
  assert.equal(h.manager.menuOpenId, null);
  assert.equal(row2().querySelector('.h3cl-menu'), null);
  assert.equal(document.activeElement, h.manager.searchInput, 'dismissSubState does not steal focus from searchInput');

  moreBtn2().click();
  document.activeElement = document.body;
  h.manager.dismissSubState();
  assert.equal(document.activeElement, moreBtn2(), 'dismissSubState restores focus to .h3cl-more-btn when focus is on body');

  // Async action paths detach menu immediately even during slow or failing requests,
  // restoring focus to .h3cl-more-btn when activated from inside the menu (never dropping to document.body)
  moreBtn2().click();
  const triggerDuringDup = moreBtn2();
  pendingResolve = 'hold';
  const dupPromise = h.manager.duplicateProject('p2');
  assert.equal(h.manager.menuOpenId, null);
  assert.equal(h.manager._activeMenuHandle, null);
  assert.equal(row2().querySelector('.h3cl-menu'), null, 'duplicateProject detaches menu before request resolves');
  assert.equal(triggerDuringDup.getAttribute('aria-expanded'), 'false');
  assert.equal(document.activeElement, h.manager.dialog, 'duplicateProject parks focus on dialog while .h3cl-more-btn is disabled during in-flight request');
  pendingResolve();
  pendingResolve = null;
  await dupPromise;
  await flush();
  assert.equal(document.activeElement, moreBtn2(), 'duplicateProject restores focus to .h3cl-more-btn after in-flight request resolves');

  failMutation = true;
  moreBtn2().click();
  const triggerDuringArchive = moreBtn2();
  await h.manager.setArchived('p2', true);
  assert.equal(h.manager._activeMenuHandle, null);
  assert.equal(row2().querySelector('.h3cl-menu'), null, 'setArchived keeps menu detached on request failure');
  assert.equal(triggerDuringArchive.getAttribute('aria-expanded'), 'false');
  assert.equal(document.activeElement, triggerDuringArchive, 'setArchived keeps focus on .h3cl-more-btn on failure');

  moreBtn2().click();
  const triggerDuringTrash = moreBtn2();
  await h.manager.trashProject('p2');
  assert.equal(h.manager._activeMenuHandle, null);
  assert.equal(row2().querySelector('.h3cl-menu'), null, 'trashProject keeps menu detached on request failure');
  assert.equal(triggerDuringTrash.getAttribute('aria-expanded'), 'false');
  assert.equal(document.activeElement, triggerDuringTrash, 'trashProject keeps focus on .h3cl-more-btn on failure');

  // Programmatic calls when focus is elsewhere (e.g. searchInput) must NOT steal focus
  moreBtn2().click();
  h.manager.searchInput.focus();
  await h.manager.setArchived('p2', true);
  assert.equal(h.manager.menuOpenId, null);
  assert.equal(document.activeElement, h.manager.searchInput, 'programmatic setArchived preserves external focus');
  failMutation = false;

  // Defensive closes on searchInput input, sortSelect change, openFolderEditor, and openConfirm
  moreBtn2().click();
  h.manager.sortSelect.value = 'title';
  h.manager.sortSelect.fire('change');
  assert.equal(h.manager.menuOpenId, null, 'sortSelect change closes open menu');
  await flush();

  moreBtn2().click();
  h.manager.openFolderEditor('create');
  assert.equal(h.manager.menuOpenId, null, 'openFolderEditor closes open menu');
  h.manager.dismissSubState();

  moreBtn2().click();
  h.manager.openConfirm({kind: 'delete-projects', projects: [h.manager.projects[0]]});
  assert.equal(h.manager.menuOpenId, null, 'openConfirm closes open menu');
  h.manager.dismissSubState();

  // State-clearing paths (folderSelect change and setView) immediately detach menu and destroy handle
  moreBtn2().click();
  assert.ok(h.manager._activeMenuHandle);
  const prevRowForFolder = row2();
  h.manager.folderSelect.value = 'Album';
  h.manager.folderSelect.fire('change');
  assert.equal(h.manager.menuOpenId, null);
  assert.equal(h.manager._activeMenuHandle, null);
  assert.equal(prevRowForFolder.querySelector('.h3cl-menu'), null, 'folderSelect change detaches menu immediately');
  await flush();

  h.manager.folderSelect.value = '';
  h.manager.folderSelect.fire('change');
  await flush();
  folderSummaryByName(h.manager.dialog, 'General').click();
  await flush();

  moreBtn2().click();
  const prevRowForView = row2();
  assert.ok(h.manager._activeMenuHandle);
  h.manager.setView('archived');
  assert.equal(h.manager.menuOpenId, null);
  assert.equal(h.manager._activeMenuHandle, null);
  assert.equal(prevRowForView.querySelector('.h3cl-menu'), null, 'setView detaches menu immediately');
  await flush();

  h.manager.destroy();
});

test('overflow menu closes via focusin on capture-phase Tab wrap from last row and defers same-row pointerdown for Rename/Move', async () => {
  const docListeners = new Map();
  const prevDocAdd = document.addEventListener;
  const prevDocRemove = document.removeEventListener;
  const prevFocus = FakeElementProto.focus;

  document.addEventListener = (type, fn, capture = false) => {
    const key = `${type}:${Boolean(capture)}`;
    if (!docListeners.has(key)) docListeners.set(key, []);
    docListeners.get(key).push(fn);
  };
  document.removeEventListener = (type, fn, capture = false) => {
    const key = `${type}:${Boolean(capture)}`;
    docListeners.set(key, (docListeners.get(key) ?? []).filter((f) => f !== fn));
  };
  FakeElementProto.focus = function () {
    const prev = document.activeElement;
    document.activeElement = this;
    if (prev !== this) {
      this.dispatchEvent({type: 'focusin', bubbles: true, target: this});
    }
  };

  const h = createHarness();
  try {
    await h.manager.open();
    // Switch to flat search list (bulkBar hidden) so the last row's active menuitem is the last focusable element in dialog
    h.manager.searchInput.value = 'Stellar';
    h.manager.searchInput.fire('input');
    await new Promise((resolve) => setTimeout(resolve, 25));
    await flush();
    assert.equal(h.manager.isFolderFirstMode(), false, 'search switches to flat list mode');
    assert.equal(h.manager.bulkBar.hidden, true, 'bulkBar is hidden');
    assert.equal(h.manager.projects.length, 2);

    const lastProject = h.manager.projects.at(-1);
    const lastRow = () => findAll(h.manager.dialog, (n) => n.dataset.id === lastProject.id)[0];
    const lastMoreBtn = () => lastRow().querySelector('.h3cl-more-btn');

    lastMoreBtn().click();
    const rowEl = lastRow();
    const moreBtnEl = lastMoreBtn();
    const menuEl = rowEl.querySelector('.h3cl-menu');
    assert.ok(menuEl, 'overflow menu opens on last row');
    const firstItem = menuEl.querySelectorAll('[role="menuitem"]')[0];
    assert.equal(document.activeElement, firstItem);

    // Simulate real browser capture-phase document keydown dispatch (as in #472 createModalFocusManager)
    const tabEv = keyEvent('Tab', {target: firstItem});
    for (const fn of [...(docListeners.get('keydown:true') ?? [])]) {
      if (tabEv.stopped) break;
      fn(tabEv);
    }
    if (!tabEv.stopped) firstItem.dispatchEvent(tabEv);

    assert.equal(tabEv.prevented, true, 'modal focus trap intercepts Tab on last focusable element');
    assert.equal(tabEv.stopped, true, 'modal focus trap stops propagation before bindMenuPopover');
    assert.equal(document.activeElement, h.manager.searchInput, 'Tab wrap moves focus to searchInput');
    assert.equal(h.manager.menuOpenId, null, 'focusin closes menu when Tab wraps to searchInput');
    assert.equal(h.manager._activeMenuHandle, null);
    assert.equal(rowEl.querySelector('.h3cl-menu'), null, 'focusin detaches .h3cl-menu in place');
    assert.equal(rowEl.dataset.menuOpen, undefined);
    assert.equal(moreBtnEl.getAttribute('aria-expanded'), 'false');

    // Typing in searchInput must keep focus on searchInput after refresh() -> renderList()
    h.manager.searchInput.value = 'Stellar Jett';
    h.manager.searchInput.fire('input');
    await new Promise((resolve) => setTimeout(resolve, 25));
    await flush();
    assert.equal(document.activeElement, h.manager.searchInput, 'typing in searchInput does not lose focus to menu');

    // Same-row pointerdown on Rename defers menu close until click so Rename does not shift mid-click
    lastMoreBtn().click();
    const rowForRename = lastRow();
    const renameBtn = buttonNamed(rowForRename, 'Rename');
    assert.ok(rowForRename.querySelector('.h3cl-menu'));
    renameBtn.dispatchEvent({type: 'pointerdown', bubbles: true, target: renameBtn});
    assert.ok(rowForRename.querySelector('.h3cl-menu'), 'same-row pointerdown keeps .h3cl-menu mounted');
    assert.equal(h.manager.menuOpenId, lastProject.id);
    renameBtn.focus();
    assert.ok(rowForRename.querySelector('.h3cl-menu'), 'focusin during same-row pointer press keeps .h3cl-menu mounted');
    renameBtn.click();
    assert.equal(h.manager.menuOpenId, null, 'click on Rename closes menu');
    assert.equal(h.manager.renamingId, lastProject.id, 'Rename click handler still activates inline rename');
    h.manager.dismissSubState();

    // Same-row pointerdown on Move defers menu close until click
    lastMoreBtn().click();
    const rowForMove = lastRow();
    const moveBtn = buttonNamed(rowForMove, 'Move');
    moveBtn.dispatchEvent({type: 'pointerdown', bubbles: true, target: moveBtn});
    assert.ok(rowForMove.querySelector('.h3cl-menu'), 'same-row pointerdown on Move keeps .h3cl-menu mounted');
    moveBtn.focus();
    assert.ok(rowForMove.querySelector('.h3cl-menu'), 'focusin on Move during press keeps .h3cl-menu mounted');
    moveBtn.click();
    assert.equal(h.manager.menuOpenId, null, 'click on Move closes menu');
    assert.equal(h.manager.moveOpenId, lastProject.id, 'Move click handler still opens folder move select');
    h.manager.dismissSubState();

    // Drag-off release (pointerup without click) and pointercancel still close the deferred menu
    lastMoreBtn().click();
    const rowForCancel = lastRow();
    const renameForCancel = buttonNamed(rowForCancel, 'Rename');
    renameForCancel.dispatchEvent({type: 'pointerdown', bubbles: true, target: renameForCancel});
    assert.ok(rowForCancel.querySelector('.h3cl-menu'));
    renameForCancel.dispatchEvent({type: 'pointercancel', bubbles: true, target: renameForCancel});
    assert.equal(h.manager.menuOpenId, null, 'pointercancel closes deferred same-row menu');
    assert.equal(rowForCancel.querySelector('.h3cl-menu'), null);

    lastMoreBtn().click();
    const rowForPointerUp = lastRow();
    const renameForPointerUp = buttonNamed(rowForPointerUp, 'Rename');
    renameForPointerUp.dispatchEvent({type: 'pointerdown', bubbles: true, target: renameForPointerUp});
    assert.ok(rowForPointerUp.querySelector('.h3cl-menu'));
    for (const fn of [...(docListeners.get('pointerup:true') ?? [])]) {
      fn({type: 'pointerup', target: document.body});
    }
    await new Promise((resolve) => setTimeout(resolve, 10));
    assert.equal(h.manager.menuOpenId, null, 'pointerup without click closes deferred same-row menu on next tick');
    assert.equal(rowForPointerUp.querySelector('.h3cl-menu'), null);
  } finally {
    h.manager.destroy();
    FakeElementProto.focus = prevFocus;
    if (prevDocAdd) document.addEventListener = prevDocAdd;
    else delete document.addEventListener;
    if (prevDocRemove) document.removeEventListener = prevDocRemove;
    else delete document.removeEventListener;
  }
});

test('formatDiskBytes formats byte sizes cleanly across units', () => {
  assert.equal(formatDiskBytes(0), '0 B');
  assert.equal(formatDiskBytes(512), '512 B');
  assert.equal(formatDiskBytes(4096), '4 KB');
  assert.equal(formatDiskBytes(15 * 1024 * 1024), '15.0 MB');
  assert.equal(formatDiskBytes(2.5 * 1024 ** 3), '2.5 GB');
  assert.equal(formatDiskBytes(-1), '');
  assert.equal(formatDiskBytes(null), '');
});

test('Library Manager hides storage total on cold null total_disk_bytes, hydrates via deduplicated compute_total=1, and supports Size sort', async () => {
  const sizedProjects = sampleProjects().map((p, idx) => ({
    ...p,
    disk_bytes: [50 * 1024 * 1024, 250 * 1024 * 1024, 250 * 1024 * 1024, 2048][idx],
  }));
  const totalBytes = 300 * 1024 * 1024 + 2048;
  let warm = false;
  let resolveWarmup = null;
  let warmupCount = 0;

  const h = createHarness({
    projects: sizedProjects,
    request: async (path) => {
      if (path.startsWith('/h3c/library/projects?')) {
        const qs = new URLSearchParams(path.split('?')[1] ?? '');
        const includeProjects = !['0', 'false', 'no'].includes((qs.get('include_projects') ?? '1').toLowerCase());
        const computeTotal = ['1', 'true', 'yes'].includes((qs.get('compute_total') ?? '0').toLowerCase());
        if (computeTotal) {
          warmupCount += 1;
          return new Promise((resolve) => {
            resolveWarmup = () => {
              warm = true;
              resolve({
                ok: true,
                projects: [],
                folders: [
                  {name: 'General', count: 2, total: 2},
                  {name: 'Album', count: 1, total: 1},
                  {name: 'Shorts', count: 1, total: 1},
                ],
                counts: {active: 4, pinned: 1, archived: 0, trash: 0, duplicates: 2, empty: 0, all: 4},
                default_folder: 'General',
                total_disk_bytes: totalBytes,
              });
            };
          });
        }
        const folderFilter = (qs.get('folder') ?? '').trim();
        let list = includeProjects ? [...sizedProjects] : [];
        if (folderFilter) list = list.filter((p) => p.folder === folderFilter);
        if (qs.get('sort') === 'size') {
          const mul = qs.get('dir') === 'asc' ? 1 : -1;
          list.sort((a, b) => mul * ((a.disk_bytes ?? 0) - (b.disk_bytes ?? 0)));
        }
        return {
          ok: true,
          projects: list,
          folders: [
            {name: 'General', count: 2, total: 2},
            {name: 'Album', count: 1, total: 1},
            {name: 'Shorts', count: 1, total: 1},
          ],
          counts: {active: 4, pinned: 1, archived: 0, trash: 0, duplicates: 2, empty: 0, all: 4},
          default_folder: 'General',
          total_disk_bytes: warm ? totalBytes : null,
        };
      }
      return undefined;
    },
  });

  await h.manager.open();
  await flush();
  // On cold cache (total_disk_bytes: null), badge stays hidden initially while background compute_total=1 runs.
  assert.equal(h.manager.storageTotalEl.hidden, true);
  assert.equal(h.manager.storageTotalEl.textContent, '');
  assert.equal(warmupCount, 1);
  assert.ok(h.calls.some((c) => c.path === '/h3c/library/projects?include_projects=0&compute_total=1'));

  // Sort select includes the Size option and sends sort=size&dir=desc.
  const sortOptions = [...h.manager.sortSelect.children].map((opt) => ({value: opt.value, text: opt.textContent}));
  assert.ok(sortOptions.some((o) => o.value === 'size' && o.text === 'Size'));

  // Expanding a folder while compute_total=1 is still in flight must NOT fire a duplicate warm-up request.
  folderSummaryByName(h.manager.dialog, 'General').click();
  await flush();
  assert.equal(warmupCount, 1);
  assert.equal(h.manager.storageTotalEl.hidden, true);
  const sizeSpans = findAll(h.manager.dialog, (n) => n.classList.contains('h3cl-size'));
  assert.equal(sizeSpans.length, 2);
  assert.equal(sizeSpans[0].textContent, '250.0 MB');

  // Once the background compute_total=1 resolves, storageTotalEl hydrates.
  resolveWarmup();
  await flush();
  assert.equal(h.manager.storageTotalEl.hidden, false);
  assert.equal(h.manager.storageTotalEl.textContent, 'Storage: 300.0 MB');

  h.manager.sortSelect.value = 'size';
  h.manager.sortSelect.fire('change');
  await flush();
  assert.match(h.calls.at(-1).path, /sort=size&dir=desc/);

  // Closing while a warm-up is in flight discards the stale resolution.
  warm = false;
  resolveWarmup = null;
  await h.manager.refresh();
  await flush();
  assert.equal(warmupCount, 2);
  assert.equal(h.manager.storageTotalEl.hidden, true);
  h.manager.close();
  resolveWarmup();
  await flush();
  assert.equal(h.manager.storageTotalEl.hidden, true);
  assert.equal(h.manager.storageTotalEl.textContent, '');

  h.manager.destroy();
});

test('+ New project keeps dialog open on error, disables concurrent actions while pending, and retries cleanly', async () => {
  let attempt = 0;
  let resolveFirst = null;
  let rejectFirst = null;
  const h = createHarness({
    createProject: async () => {
      attempt += 1;
      if (attempt === 1) {
        return new Promise((resolve, reject) => {
          resolveFirst = resolve;
          rejectFirst = reject;
        });
      }
      return {ok: true};
    },
  });

  await h.manager.open();
  folderSummaryByName(h.manager.dialog, 'Album').click();
  await flush();

  // Rapid double-click on + New project sends only ONE request and keeps dialog open while pending
  h.manager.newProjectButton.click();
  h.manager.newProjectButton.click();
  assert.equal(h.created, 1, 'rapid double-click on + New project must send only one request');
  assert.equal(h.manager.isOpen, true, 'dialog stays open while createProject is pending');
  assert.equal(h.manager.newProjectButton.disabled, true);
  assert.equal(h.manager.newProjectButton.getAttribute('aria-busy'), 'true');
  assert.equal(h.manager.newProjectButton.textContent, 'Creating…');
  assert.equal(h.manager.addFolderButton.disabled, true, 'sibling folder mutation control disabled while lock is busy');

  // Reject first attempt -> dialog remains open with error banner and Retry button
  rejectFirst(new Error('Disk full'));
  await flush();
  assert.equal(h.manager.isOpen, true, 'dialog remains open after createProject rejection');
  assert.equal(h.manager.newProjectButton.disabled, false);
  assert.equal(h.manager.newProjectButton.textContent, '+ New project');
  assert.equal(h.manager.statusBanner.hidden, false);
  assert.match(h.manager.statusBanner.textContent, /Disk full/);
  const retryBtn = buttonNamed(h.manager.statusBanner, 'Retry');
  assert.ok(retryBtn, 'statusBanner renders Retry button on createProject failure');

  // Clicking Retry re-invokes createProject with the same folder and closes dialog on success
  retryBtn.click();
  await flush();
  assert.equal(h.created, 2);
  assert.deepEqual(h.createProjectCalls, [{folder: 'Album'}, {folder: 'Album'}]);
  assert.equal(h.manager.isOpen, false, 'dialog closes once createProject succeeds');
  assert.equal(resolveFirst !== null, true);
  h.manager.destroy();
});

test('shared modal mutation lock prevents duplicate requests across project, folder, and bulk mutations and keeps controls disabled across re-renders', async () => {
  const pending = [];
  const defer = () => new Promise((resolve) => { pending.push(resolve); });
  const flushNext = async () => {
    const fn = pending.shift();
    if (fn) fn();
    await flush();
  };

  let deferPaths = new Set();
  const h = createHarness({
    openProject: async () => {
      if (deferPaths.has('openProject')) await defer();
    },
    request: async (path, body) => {
      if (deferPaths.has(path)) {
        await defer();
      }
      return undefined;
    },
  });

  await h.manager.open();
  folderSummaryByName(h.manager.dialog, 'General').click();
  await flush();

  const row2 = () => findAll(h.manager.dialog, (n) => n.dataset.id === 'p2')[0];

  // 1. Pin toggle: rapid double-click sends only one /meta request AND re-rendered row stays disabled while busy
  deferPaths = new Set(['/h3c/library/projects/p2/meta']);
  row2().querySelector('.h3cl-pin').click();
  row2().querySelector('.h3cl-pin').click();
  assert.equal(h.calls.filter((c) => c.path === '/h3c/library/projects/p2/meta').length, 1);
  assert.equal(row2().querySelector('.h3cl-pin').disabled, true, 're-rendered pin button stays disabled while lock is busy');
  assert.equal(buttonNamed(row2(), 'Rename').disabled, true, 're-rendered row buttons stay disabled while lock is busy');
  assert.equal(h.manager.newProjectButton.disabled, true);
  await flushNext();
  assert.equal(row2().querySelector('.h3cl-pin').disabled, false);

  // 2. Rename: double-click Save sends only one request
  buttonNamed(row2(), 'Rename').click();
  const renameInput = row2().querySelector('.h3cl-rename-input');
  renameInput.value = 'Renamed Once';
  const saveBtn = buttonNamed(row2(), 'Save');
  saveBtn.click();
  saveBtn.click();
  assert.equal(h.calls.filter((c) => c.path === '/h3c/library/projects/p2/meta').length, 2);
  assert.equal(saveBtn.textContent, 'Saving…');
  await flushNext();

  // 3. Move: concurrent moveProject calls send only one request
  h.manager.moveProject('p2', 'Shorts');
  h.manager.moveProject('p2', 'Album');
  assert.equal(h.calls.filter((c) => c.path === '/h3c/library/projects/p2/meta').length, 3);
  await flushNext();

  // 4. Duplicate, Archive, Trash: rapid double-clicks send only one request each
  deferPaths = new Set([
    '/h3c/library/projects/p2/duplicate',
    '/h3c/library/projects/p2/meta',
    '/h3c/library/projects/p2/trash',
    '/h3c/library/projects/p2/restore',
    '/h3c/library/bulk',
    '/h3c/library/folders',
  ]);

  row2().querySelector('.h3cl-more-btn').click();
  const dupBtn = buttonNamed(row2(), 'Duplicate');
  dupBtn.click();
  dupBtn.click();
  assert.equal(h.calls.filter((c) => c.path === '/h3c/library/projects/p2/duplicate').length, 1);
  await flushNext();

  row2().querySelector('.h3cl-more-btn').click();
  const archiveBtn = buttonNamed(row2(), 'Archive');
  archiveBtn.click();
  archiveBtn.click();
  assert.equal(h.calls.filter((c) => c.path === '/h3c/library/projects/p2/meta').length, 4);
  await flushNext();

  row2().querySelector('.h3cl-more-btn').click();
  const trashBtn = buttonNamed(row2(), 'Move to Trash');
  trashBtn.click();
  trashBtn.click();
  assert.equal(h.calls.filter((c) => c.path === '/h3c/library/projects/p2/trash').length, 1);
  await flushNext();

  // 5. Bulk action: rapid double-click sends only one /bulk request and disables sibling bulk buttons
  const cb2 = row2().querySelector('.h3cl-check');
  cb2.checked = true;
  cb2.fire('change');
  const bulkArchiveBtn = buttonNamed(h.manager.bulkBar, 'Archive');
  const bulkTrashBtn = buttonNamed(h.manager.bulkBar, 'Move to Trash');
  bulkArchiveBtn.click();
  bulkArchiveBtn.click();
  bulkTrashBtn.click();
  assert.equal(h.calls.filter((c) => c.path === '/h3c/library/bulk').length, 1);
  assert.equal(bulkArchiveBtn.textContent, 'Archiving…');
  assert.equal(bulkTrashBtn.disabled, true);
  await flushNext();

  // 6. Folder create submit: rapid double-click sends only one /folders request
  h.manager.addFolderButton.click();
  const folderInput = h.manager.folderBar.querySelector('.h3cl-folder-input');
  folderInput.value = 'Trailers';
  const createFolderBtn = buttonNamed(h.manager.folderBar, 'Create');
  createFolderBtn.click();
  createFolderBtn.click();
  assert.equal(h.calls.filter((c) => c.path === '/h3c/library/folders').length, 1);
  assert.equal(createFolderBtn.textContent, 'Creating…');
  await flushNext();

  // 7. Folder delete confirmation: rapid double-click sends only one /folders delete request
  buttonNamed(folderHeaderByName(h.manager.dialog, 'Album'), 'Delete').click();
  const deleteFolderBtn = buttonNamed(h.manager.confirmBar, 'Delete folder');
  deleteFolderBtn.click();
  deleteFolderBtn.click();
  assert.equal(h.calls.filter((c) => c.path === '/h3c/library/folders' && c.body?.action === 'delete').length, 1);
  assert.equal(deleteFolderBtn.textContent, 'Deleting…');
  assert.equal(h.manager.confirmBar.hidden, false);
  await flushNext();
  assert.equal(h.manager.confirmBar.hidden, true);

  // 8. Open row: rapid double-click invokes openProject once
  deferPaths = new Set(['openProject']);
  const mainBtn = row2().querySelector('.h3cl-main');
  mainBtn.click();
  mainBtn.click();
  assert.equal(h.opened.length, 1);
  assert.equal(mainBtn.disabled, true);
  assert.equal(mainBtn.getAttribute('aria-busy'), 'true');
  await flushNext();
  assert.equal(h.manager.isOpen, false);

  // 9. Restore in Trash view: rapid double-click sends only one /restore request
  h.setProjects([{...sampleProjects()[1], trashed_at: ts(60)}]);
  h.setFolders([{name: 'General', count: 1, total: 1}]);
  await h.manager.open();
  findAll(h.manager.dialog, (n) => n.dataset.view === 'trash')[0].click();
  await flush();
  folderSummaryByName(h.manager.dialog, 'General').click();
  await flush();
  deferPaths = new Set(['/h3c/library/projects/p2/restore']);
  const restoreBtn = buttonNamed(row2(), 'Restore');
  restoreBtn.click();
  restoreBtn.click();
  assert.equal(h.calls.filter((c) => c.path === '/h3c/library/projects/p2/restore').length, 1);
  assert.equal(restoreBtn.textContent, 'Restoring…');
  await flushNext();

  h.manager.destroy();
});

test('confirming Delete permanently keeps confirmBar visible in busy state until deleteSingle or runBulk settles and blocks Escape while locked', async () => {
  let resolveDelete = null;
  const h = createHarness({
    projects: [
      {...sampleProjects()[1], trashed_at: ts(60)},
      {...sampleProjects()[2], trashed_at: ts(90)},
    ],
    folders: [{name: 'General', count: 2, total: 2}],
    request: async (path) => {
      if (path.endsWith('/delete') || path === '/h3c/library/bulk') {
        await new Promise((resolve) => { resolveDelete = resolve; });
      }
      return undefined;
    },
  });

  await h.manager.open();
  findAll(h.manager.dialog, (n) => n.dataset.view === 'trash')[0].click();
  await flush();
  folderSummaryByName(h.manager.dialog, 'General').click();
  await flush();

  // Single permanent delete
  const row2 = findAll(h.manager.dialog, (n) => n.dataset.id === 'p2')[0];
  buttonNamed(row2, 'Delete permanently').click();
  const confirmBtn = buttonNamed(h.manager.confirmBar, 'Delete permanently');
  const cancelBtn = buttonNamed(h.manager.confirmBar, 'Cancel');
  confirmBtn.click();
  confirmBtn.click();

  assert.equal(h.calls.filter((c) => c.path === '/h3c/library/projects/p2/delete').length, 1);
  assert.equal(h.manager.confirmBar.hidden, false, 'confirmBar stays visible while deleteSingle is pending');
  assert.ok(h.manager.confirmState, 'confirmState remains set while deleteSingle is pending');
  assert.equal(confirmBtn.textContent, 'Deleting…');
  assert.equal(confirmBtn.disabled, true);
  assert.equal(cancelBtn.disabled, true);

  // Escape must not dismiss confirmBar or close dialog while destructive confirmation is locked
  h.manager.dialog.dispatchEvent(keyEvent('Escape', {target: h.manager.dialog}));
  assert.equal(h.manager.isOpen, true);
  assert.equal(h.manager.confirmBar.hidden, false);

  resolveDelete();
  await flush();
  assert.equal(h.manager.confirmState, null, 'confirmState cleared after deleteSingle settles');
  assert.equal(h.manager.confirmBar.hidden, true);

  // Bulk permanent delete
  for (const cb of findAll(h.manager.dialog, (n) => n.classList.contains('h3cl-check'))) {
    cb.checked = true;
    cb.fire('change');
  }
  buttonNamed(h.manager.bulkBar, 'Delete permanently').click();
  const bulkConfirmBtn = buttonNamed(h.manager.confirmBar, 'Delete permanently');
  bulkConfirmBtn.click();
  bulkConfirmBtn.click();
  assert.equal(h.calls.filter((c) => c.path === '/h3c/library/bulk').length, 1);
  assert.equal(h.manager.confirmBar.hidden, false, 'confirmBar stays visible while bulk delete is pending');
  assert.equal(bulkConfirmBtn.textContent, 'Deleting…');

  resolveDelete();
  await flush();
  assert.equal(h.manager.confirmState, null);
  assert.equal(h.manager.confirmBar.hidden, true);

  // Escape works normally when no destructive confirmation is locked
  h.manager.dialog.dispatchEvent(keyEvent('Escape', {target: h.manager.dialog}));
  assert.equal(h.manager.isOpen, false);
  h.manager.destroy();
});

test('open() and setView() render aria-busy loading indicator without flashing empty-state copy, and refresh() errors expose Retry in banner and empty list', async () => {
  let pendingFetch = null;
  let shouldFail = false;
  const h = createHarness({
    request: async (path) => {
      if (path.startsWith('/h3c/library/projects?')) {
        await new Promise((resolve, reject) => {
          pendingFetch = {resolve, reject};
        });
        if (shouldFail) throw new Error('Backend unavailable');
      }
      return undefined;
    },
  });

  // Initial open(): listEl is aria-busy="true" with loading text, NOT empty-state copy
  const openPromise = h.manager.open();
  assert.equal(h.manager.listEl.getAttribute('aria-busy'), 'true');
  assert.match(h.manager.listEl.textContent, /Loading projects…/);
  assert.doesNotMatch(h.manager.listEl.textContent, /No projects yet/);

  pendingFetch.resolve();
  await openPromise;
  assert.equal(h.manager.listEl.getAttribute('aria-busy'), null);
  assert.equal(findAll(h.manager.dialog, (n) => n.classList.contains('h3cl-folder-group')).length, 3);

  // Switch to Archived view while request is pending: shows loading indicator and aria-busy="true", never flashes "No archived projects."
  const archivedTab = findAll(h.manager.dialog, (n) => n.dataset.view === 'archived')[0];
  archivedTab.click();
  assert.equal(h.manager.listEl.getAttribute('aria-busy'), 'true');
  assert.match(h.manager.listEl.textContent, /Loading projects…/);
  assert.doesNotMatch(h.manager.listEl.textContent, /No archived projects/);

  // Simulate fetch failure -> both statusBanner and empty listEl render Retry buttons
  shouldFail = true;
  pendingFetch.resolve();
  await flush();
  assert.equal(h.manager.listEl.getAttribute('aria-busy'), null);
  assert.equal(h.manager.statusBanner.hidden, false);
  assert.match(h.manager.statusBanner.textContent, /Backend unavailable/);
  const bannerRetry = buttonNamed(h.manager.statusBanner, 'Retry');
  const listRetry = buttonNamed(h.manager.listEl, 'Retry');
  assert.ok(bannerRetry, 'statusBanner renders Retry button on refresh failure');
  assert.ok(listRetry, 'empty listEl renders inline Retry button on refresh failure');

  // Clicking inline Retry re-invokes refresh(), shows loading, and clears error banner on success
  shouldFail = false;
  listRetry.click();
  assert.equal(h.manager.listEl.getAttribute('aria-busy'), 'true');
  pendingFetch.resolve();
  await flush();
  assert.equal(h.manager.statusBanner.hidden, true, 'error banner clears after retry succeeds');
  assert.equal(h.manager.listEl.getAttribute('aria-busy'), null);

  // Flat view (Duplicates) also shows loading and inline Retry on failure
  const dupTab = findAll(h.manager.dialog, (n) => n.dataset.view === 'duplicates')[0];
  shouldFail = true;
  dupTab.click();
  assert.equal(h.manager.listEl.getAttribute('aria-busy'), 'true');
  assert.match(h.manager.listEl.textContent, /Loading projects…/);
  assert.doesNotMatch(h.manager.listEl.textContent, /No duplicate projects/);
  pendingFetch.resolve();
  await flush();
  assert.ok(buttonNamed(h.manager.listEl, 'Retry'), 'flat view renders inline Retry on failure');
  const bannerRetry2 = buttonNamed(h.manager.statusBanner, 'Retry');
  shouldFail = false;
  bannerRetry2.click();
  pendingFetch.resolve();
  await flush();
  assert.equal(h.manager.statusBanner.hidden, true);
  assert.ok(findAll(h.manager.dialog, (n) => n.classList.contains('h3cl-row')).length > 0);

  // destroy() unsubscribes mutationLock listener
  let syncCalls = 0;
  const origSync = h.manager._syncMutationControls.bind(h.manager);
  h.manager._syncMutationControls = () => { syncCalls += 1; origSync(); };
  h.manager.destroy();
  await h.manager.mutationLock.run(async () => {});
  assert.equal(syncCalls, 0, 'destroy() unsubscribes mutationLock listener');
});

async function withRealBrowserFocusSemantics(fn) {
  const prevFocus = FakeElementProto.focus;
  const prevDisabledDesc = Object.getOwnPropertyDescriptor(FakeElementProto, 'disabled');
  const prevConnectedDesc = Object.getOwnPropertyDescriptor(FakeElementProto, 'isConnected');
  const disabledMap = new WeakMap();
  FakeElementProto.focus = function () {
    if (this.disabled || this.hidden || this.isConnected === false) return;
    const changed = document.activeElement !== this;
    document.activeElement = this;
    if (changed) {
      this.dispatchEvent({type: 'focusin', bubbles: true, target: this});
    }
  };
  Object.defineProperty(FakeElementProto, 'isConnected', {
    configurable: true,
    enumerable: true,
    get() {
      for (let node = this; node; node = node.parentNode) {
        if (node === document.body) return true;
      }
      return false;
    },
  });
  Object.defineProperty(FakeElementProto, 'disabled', {
    configurable: true,
    enumerable: true,
    get() {
      return Boolean(disabledMap.get(this));
    },
    set(value) {
      const next = Boolean(value);
      disabledMap.set(this, next);
      if (next && document.activeElement && (document.activeElement === this || this.contains?.(document.activeElement))) {
        document.activeElement = document.body;
      }
    },
  });
  try {
    return await fn();
  } finally {
    FakeElementProto.focus = prevFocus;
    if (prevDisabledDesc) {
      Object.defineProperty(FakeElementProto, 'disabled', prevDisabledDesc);
    } else {
      delete FakeElementProto.disabled;
    }
    if (prevConnectedDesc) {
      Object.defineProperty(FakeElementProto, 'isConnected', prevConnectedDesc);
    } else {
      delete FakeElementProto.isConnected;
    }
  }
}

test('overflow menu actions preserve real-browser focus restoration, guard busy re-entry, and restore focus to moreBtn or searchInput', async () => {
  await withRealBrowserFocusSemantics(async () => {
    let deferAction = null;
    let shouldFail = false;
    const h = createHarness({
      request: async (path) => {
        if (path.endsWith('/duplicate') || path.endsWith('/trash') || path.endsWith('/meta')) {
          await new Promise((resolve) => { deferAction = resolve; });
          if (shouldFail) throw new Error('Mutation failed');
        }
        return undefined;
      },
    });

    await h.manager.open();
    folderSummaryByName(h.manager.dialog, 'General').click();
    await flush();

    const row2 = () => findAll(h.manager.dialog, (n) => n.dataset.id === 'p2')[0];

    // 1. Duplicate from keyboard-focused overflow menu item: closes menu before lock disables moreBtn,
    // keeps moreBtn icon intact (no busyLabel), and restores focus to new moreBtn after refresh.
    row2().querySelector('.h3cl-more-btn').click();
    const moreBtnBefore = row2().querySelector('.h3cl-more-btn');
    const dupBtn = buttonNamed(row2(), 'Duplicate');
    dupBtn.focus();
    assert.equal(document.activeElement, dupBtn);

    dupBtn.click();
    assert.equal(h.manager.menuOpenId, null, 'menu closes before async mutation runs');
    assert.equal(moreBtnBefore.getAttribute('aria-busy'), 'true', 'moreBtn reflects aria-busy while action runs');
    assert.equal(moreBtnBefore.disabled, true);
    assert.equal(moreBtnBefore.textContent, '', 'icon-only moreBtn must not be clobbered with busyLabel');
    assert.equal(document.activeElement, h.manager.dialog, 'focus parks on dialog instead of dropping to document.body while busy');

    deferAction();
    await flush();
    const moreBtnAfter = row2().querySelector('.h3cl-more-btn');
    assert.equal(moreBtnAfter.disabled, false);
    assert.equal(document.activeElement, moreBtnAfter, 'focus restores to re-rendered moreBtn on success');

    // 2. Archive failure keeps row mounted and restores focus to the still-connected moreBtn once unlocked.
    shouldFail = true;
    moreBtnAfter.click();
    const moreBtnForArchive = row2().querySelector('.h3cl-more-btn');
    const archiveBtn = buttonNamed(row2(), 'Archive');
    archiveBtn.focus();
    archiveBtn.click();
    deferAction();
    await flush();
    assert.equal(document.activeElement, moreBtnForArchive, 'focus restores to connected moreBtn after error');
    shouldFail = false;

    // 3. Move to Trash removes row from active list -> focus falls back to searchInput instead of document.body.
    moreBtnForArchive.click();
    const trashBtn = buttonNamed(row2(), 'Move to Trash');
    trashBtn.focus();
    h.setProjects(sampleProjects().filter((p) => p.id !== 'p2'));
    trashBtn.click();
    deferAction();
    await flush();
    assert.equal(row2(), undefined, 'trashed row is removed from active list');
    assert.equal(document.activeElement, h.manager.searchInput, 'focus falls back to searchInput when row is removed');

    h.manager.destroy();
  });
});

test('confirmBar restores focus only after mutationLock releases (real-browser disabled semantics) and blocks backdrop click while locked', async () => {
  await withRealBrowserFocusSemantics(async () => {
    let resolveReq = null;
    let failDelete = false;
    const h = createHarness({
      projects: [{...sampleProjects()[1], trashed_at: ts(60)}],
      folders: [
        {name: 'General', count: 1, total: 1},
        {name: 'Album', count: 0, total: 0},
      ],
      request: async (path) => {
        if (path === '/h3c/library/folders' || path.endsWith('/delete')) {
          await new Promise((resolve) => { resolveReq = resolve; });
          if (failDelete) throw new Error('Delete failed');
        }
        return undefined;
      },
    });

    await h.manager.open();
    // 1. Delete folder: confirmBar stays open during post + refresh, blocks backdrop click, and restores focus after lock release
    const deleteAlbumBtn = buttonNamed(folderHeaderByName(h.manager.dialog, 'Album'), 'Delete');
    deleteAlbumBtn.focus();
    deleteAlbumBtn.click();
    const confirmFolderBtn = buttonNamed(h.manager.confirmBar, 'Delete folder');
    confirmFolderBtn.focus();
    h.setFolders([{name: 'General', count: 1, total: 1}]);
    confirmFolderBtn.click();

    assert.equal(h.manager.mutationLock.busy, true);
    assert.equal(h.manager.confirmBar.hidden, false);
    // Backdrop click (clicking dialog itself) must NOT dismiss confirmBar or close dialog while locked
    h.manager.dialog.dispatchEvent({type: 'click', target: h.manager.dialog, bubbles: true});
    assert.equal(h.manager.isOpen, true, 'backdrop click blocked while destructive confirmation is locked');
    assert.equal(h.manager.confirmBar.hidden, false);

    resolveReq();
    await flush();
    assert.equal(h.manager.confirmState, null);
    assert.equal(h.manager.confirmBar.hidden, true);
    assert.equal(h.manager.mutationLock.busy, false);
    assert.equal(document.activeElement, h.manager.searchInput, 'focus restores to fallback searchInput after folder deleted and lock released');

    // 2. Delete permanently failure: opener button is still connected and re-enabled before confirmFocus.deactivate restores focus
    findAll(h.manager.dialog, (n) => n.dataset.view === 'trash')[0].click();
    await flush();
    folderSummaryByName(h.manager.dialog, 'General').click();
    await flush();

    failDelete = true;
    const row2 = findAll(h.manager.dialog, (n) => n.dataset.id === 'p2')[0];
    const deletePermOpener = buttonNamed(row2, 'Delete permanently');
    deletePermOpener.focus();
    deletePermOpener.click();
    const confirmPermBtn = buttonNamed(h.manager.confirmBar, 'Delete permanently');
    confirmPermBtn.focus();
    confirmPermBtn.click();

    // Backdrop click blocked during permanent delete
    h.manager.dialog.dispatchEvent({type: 'click', target: h.manager.dialog, bubbles: true});
    assert.equal(h.manager.isOpen, true);
    assert.equal(h.manager.confirmBar.hidden, false);

    resolveReq();
    await flush();
    assert.equal(h.manager.confirmState, null);
    assert.equal(deletePermOpener.disabled, false);
    assert.equal(document.activeElement, deletePermOpener, 'focus restores to enabled opener button after lock releases');

    h.manager.destroy();
  });
});

test('stale Retry closures clear across context switches and mutations, and openRow retry re-validates non-trashed project metadata by ID', async () => {
  let failOpen = true;
  const h = createHarness({
    openProject: async () => {
      if (failOpen) throw new Error('Open failed');
    },
  });

  await h.manager.open();
  folderSummaryByName(h.manager.dialog, 'General').click();
  await flush();

  // Trigger openRow failure -> statusBanner shows Retry
  const row2 = () => findAll(h.manager.dialog, (n) => n.dataset.id === 'p2')[0];
  row2().querySelector('.h3cl-main').click();
  await flush();
  assert.equal(h.manager.statusBanner.hidden, false);
  assert.ok(buttonNamed(h.manager.statusBanner, 'Retry'));

  // View switch clears stale Retry banner
  h.manager.setView('archived');
  assert.equal(h.manager.statusBanner.hidden, true, 'setView clears stale mutation Retry banner');
  await flush();

  // Return to active, trigger openRow failure again
  h.manager.setView('active');
  await flush();
  folderSummaryByName(h.manager.dialog, 'General').click();
  await flush();
  row2().querySelector('.h3cl-main').click();
  await flush();
  assert.equal(h.manager.statusBanner.hidden, false);

  // Sort change clears stale Retry banner
  h.manager.sortSelect.value = 'title';
  h.manager.sortSelect.fire('change');
  assert.equal(h.manager.statusBanner.hidden, true, 'sort change clears stale mutation Retry banner');
  await flush();

  // Search input clears stale Retry banner
  row2().querySelector('.h3cl-main').click();
  await flush();
  assert.equal(h.manager.statusBanner.hidden, false);
  h.manager.searchInput.value = 'Stellar';
  h.manager.searchInput.fire('input');
  assert.equal(h.manager.statusBanner.hidden, true, 'search input clears stale mutation Retry banner');
  await new Promise((resolve) => setTimeout(resolve, 10));
  await flush();

  // Starting a new mutation (pin) clears stale Retry banner
  row2().querySelector('.h3cl-main').click();
  await flush();
  assert.equal(h.manager.statusBanner.hidden, false);
  row2().querySelector('.h3cl-pin').click();
  assert.equal(h.manager.statusBanner.hidden, true, 'starting a new mutation clears stale Retry banner');
  await flush();

  // openRow retry re-validates project metadata by ID and refuses trashed projects
  row2().querySelector('.h3cl-main').click();
  await flush();
  const retryBtn = buttonNamed(h.manager.statusBanner, 'Retry');
  assert.ok(retryBtn);
  const openedCountBefore = h.opened.length;
  // Mutate current project in place to trashed_at != null
  const p2Current = h.manager.projects.find((p) => p.id === 'p2');
  p2Current.trashed_at = ts(5);
  failOpen = false;
  retryBtn.click();
  await flush();
  assert.equal(h.opened.length, openedCountBefore, 'openRow retry must not open a trashed project');
  assert.equal(h.manager.statusBanner.hidden, true, 'invalid openRow retry clears stale status banner');

  // If project is still non-trashed with updated metadata, openRow retry passes fresh metadata
  p2Current.trashed_at = null;
  failOpen = true;
  row2().querySelector('.h3cl-main').click();
  await flush();
  const retryBtn2 = buttonNamed(h.manager.statusBanner, 'Retry');
  const updatedProject = {...p2Current, folder: 'Shorts'};
  h.manager.projects = h.manager.projects.map((p) => (p.id === 'p2' ? updatedProject : p));
  failOpen = false;
  retryBtn2.click();
  await flush();
  assert.equal(h.opened.at(-1).folder, 'Shorts', 'openRow retry uses current project metadata by ID');

  h.manager.destroy();
});

test('close/reopen and destroy isolate in-flight mutations so settled old promises never close reopened modal or mutate destroyed instance', async () => {
  let resolveCreate = null;
  let resolvePin = null;
  const h = createHarness({
    createProject: () => new Promise((resolve) => { resolveCreate = resolve; }),
    request: async (path) => {
      if (path.endsWith('/meta')) {
        await new Promise((resolve) => { resolvePin = resolve; });
      }
      return undefined;
    },
  });

  await h.manager.open();
  h.manager.newProjectButton.click();
  assert.equal(h.manager.isOpen, true);

  // Close and reopen while createProject is still in flight
  h.manager.close();
  await h.manager.open();
  assert.equal(h.manager.isOpen, true);

  // Settling old createProject promise must NOT close the reopened modal
  resolveCreate();
  await flush();
  assert.equal(h.manager.isOpen, true, 'old settled createProject must not close reopened modal');

  // Start a pin mutation, then destroy() before it settles -> onMutated and refresh must not run
  folderSummaryByName(h.manager.dialog, 'General').click();
  await flush();
  const mutatedBefore = h.mutated;
  const callsBefore = h.calls.length;
  const row2 = findAll(h.manager.dialog, (n) => n.dataset.id === 'p2')[0];
  row2.querySelector('.h3cl-pin').click();
  h.manager.destroy();

  resolvePin();
  await flush();
  assert.equal(h.mutated, mutatedBefore, 'destroyed instance must not invoke onMutated');
  assert.equal(h.calls.length, callsBefore + 1, 'destroyed instance must not trigger post-await refresh');
});

test('folder collapse clears aria-busy, folder retry shows Loading…, rename Escape is locked, Retry buttons sync & preserve focus, and superseded refresh clears load error', async () => {
  await withRealBrowserFocusSemantics(async () => {
    let pendingFetches = [];
    let failNextFetch = false;
    let resolveRename = null;
    const h = createHarness({
      request: async (path) => {
        if (path.startsWith('/h3c/library/projects?')) {
          return new Promise((resolve, reject) => {
            pendingFetches.push({
              resolve: () => {
                if (failNextFetch) {
                  reject(new Error('Network down'));
                } else {
                  resolve(undefined);
                }
              },
            });
          });
        }
        if (path.endsWith('/meta')) {
          await new Promise((resolve) => { resolveRename = resolve; });
        }
        return undefined;
      },
    });

    // Initial open
    const openP = h.manager.open();
    pendingFetches.shift().resolve();
    await openP;

    // 1. Collapsing a folder during an in-flight refresh resets loading & aria-busy
    folderSummaryByName(h.manager.dialog, 'General').click();
    assert.equal(h.manager.loading, true);
    assert.equal(h.manager.listEl.getAttribute('aria-busy'), 'true');
    folderSummaryByName(h.manager.dialog, 'General').click();
    assert.equal(h.manager.loading, false, 'collapsing folder clears this.loading');
    assert.equal(h.manager.listEl.getAttribute('aria-busy'), null, 'collapsing folder removes aria-busy');
    pendingFetches.shift().resolve();
    await flush();
    assert.equal(h.manager.expandedFolder, null);

    // 2. Retrying a failed folder expansion shows "Loading…" instead of "No projects in this folder."
    // and preserves focus on Retry on repeat failure, then first interactive list item on recovery.
    failNextFetch = true;
    folderSummaryByName(h.manager.dialog, 'General').click();
    pendingFetches.shift().resolve();
    await flush();
    const generalGroup = () => folderGroupByName(h.manager.dialog, 'General');
    const inlineRetry = buttonNamed(generalGroup(), 'Retry');
    const bannerRetry = buttonNamed(h.manager.statusBanner, 'Retry');
    assert.ok(inlineRetry, 'failed folder expansion renders inline Retry');
    assert.ok(bannerRetry, 'failed folder expansion renders banner Retry');

    // Sync check: Retry buttons disable when mutationLock is busy
    let releaseLock = null;
    const lockRun = h.manager.mutationLock.run(() => new Promise((r) => { releaseLock = r; }));
    assert.equal(inlineRetry.disabled, true, 'inline Retry button disabled when mutationLock is busy');
    assert.equal(bannerRetry.disabled, true, 'banner Retry button disabled when mutationLock is busy');
    releaseLock();
    await lockRun;
    assert.equal(inlineRetry.disabled, false);
    assert.equal(bannerRetry.disabled, false);

    // Click inline Retry (focused) -> shows "Loading…" (never "No projects in this folder.")
    inlineRetry.focus();
    inlineRetry.click();
    assert.match(generalGroup().textContent, /Loading…/, 'folder retry shows Loading…');
    assert.doesNotMatch(generalGroup().textContent, /No projects in this folder/, 'folder retry never flashes empty folder copy');

    // Repeat failure -> focus moves to newly rendered inline Retry button
    failNextFetch = true;
    pendingFetches.shift().resolve();
    await flush();
    const newInlineRetry = buttonNamed(generalGroup(), 'Retry');
    assert.ok(newInlineRetry);
    assert.equal(document.activeElement, newInlineRetry, 'repeat failure preserves focus on newly rendered Retry button');

    // 3. Superseded refresh still clears stale load-error banner once the latest refresh succeeds
    failNextFetch = false;
    newInlineRetry.click(); // refresh #2 (will be superseded)
    const refresh3 = h.manager.refresh(); // refresh #3 (supersedes #2)
    pendingFetches.shift().resolve(); // settle superseded #2
    pendingFetches.shift().resolve(); // settle latest #3
    await refresh3;
    await flush();
    assert.equal(h.manager.statusBanner.hidden, true, 'superseded refresh clears stale load-error banner on success');
    assert.notEqual(document.activeElement, document.body, 'recovery from retry moves focus to interactive control');

    // 4. dismissSubState() does not tear down in-flight rename on Escape
    const row2 = () => findAll(h.manager.dialog, (n) => n.dataset.id === 'p2')[0];
    buttonNamed(row2(), 'Rename').click();
    const renameInput = row2().querySelector('.h3cl-rename-input');
    renameInput.value = 'Locked Rename';
    const saveBtn = buttonNamed(row2(), 'Save');
    saveBtn.click();
    assert.equal(h.manager.mutationLock.busy, true);
    assert.equal(h.manager.renamingId, 'p2');
    assert.equal(saveBtn.textContent, 'Saving…');

    h.manager.dismissSubState();
    assert.equal(h.manager.renamingId, 'p2', 'dismissSubState must not tear down rename while mutationLock is busy');
    assert.equal(saveBtn.textContent, 'Saving…');

    resolveRename();
    await flush();
    // Settle post-rename refresh
    if (pendingFetches.length) pendingFetches.shift().resolve();
    await flush();
    assert.equal(h.manager.renamingId, null);

    h.manager.destroy();
  });
});

test('LibraryManager row overflow menu exposes Export archive alongside Duplicate', async () => {
  const exported = [];
  const h = createHarness();
  h.manager.adapter.exportArchive = async (proj, opts) => {
    exported.push({id: proj.id, sequence: proj.sequence, opts});
    return {filename: `${proj.sequence}.h3c-archive.zip`};
  };
  await h.manager.open();
  folderSummaryByName(h.manager.dialog, 'Album').click();
  await flush();
  const row = findAll(h.manager.dialog, (n) => n.dataset?.id === 'p1')[0];
  assert.ok(row, 'expected project row p1');
  const moreBtn = row.querySelector('.h3cl-more-btn');
  assert.ok(moreBtn, 'expected More actions button');
  moreBtn.click();
  const updatedRow = findAll(h.manager.dialog, (n) => n.dataset?.id === 'p1')[0];
  const exportBtn = buttonNamed(updatedRow, 'Export archive');
  assert.ok(exportBtn, 'expected Export archive menu item');
  exportBtn.click();
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(exported.length, 1);
  assert.equal(exported[0].id, 'p1');
  assert.equal(exported[0].opts.includeArchivedTakes, false);
  h.manager.destroy();
});

test('open() pre-expands adapter.currentFolder in one request while keeping folder filter on All folders and preserving manual collapse', async () => {
  const h = createHarness({currentFolder: '  Album  '});
  await h.manager.open();

  // Single round-trip directly requests Album with include_projects=1
  assert.equal(h.calls.length, 1);
  assert.equal(
    h.calls[0].path,
    '/h3c/library/projects?q=&view=active&folder=Album&sort=updated&dir=desc&include_projects=1',
  );
  assert.equal(h.manager.expandedFolder, 'Album');
  assert.equal(h.manager.folder, '', 'folder filter state stays on All folders');
  assert.equal(h.manager.folderSelect.value, '', 'folder filter dropdown stays on All folders');

  const albumGroup = folderGroupByName(h.manager.dialog, 'Album');
  assert.equal(albumGroup.dataset.expanded, 'true');
  assert.equal(albumGroup.querySelector('.h3cl-folder-toggle').getAttribute('aria-expanded'), 'true');
  assert.equal(folderGroupByName(h.manager.dialog, 'General').dataset.expanded, 'false');
  assert.equal(folderGroupByName(h.manager.dialog, 'Shorts').dataset.expanded, 'false');
  const rows = findAll(h.manager.dialog, (n) => n.classList.contains('h3cl-row'));
  assert.equal(rows.length, 1);
  assert.equal(rows[0].dataset.id, 'p1');

  // Manual toggleFolder() collapses the auto-expanded folder cleanly
  folderSummaryByName(h.manager.dialog, 'Album').click();
  await flush();
  assert.equal(h.manager.expandedFolder, null);
  assert.equal(folderGroupByName(h.manager.dialog, 'Album').dataset.expanded, 'false');
  assert.equal(findAll(h.manager.dialog, (n) => n.classList.contains('h3cl-row')).length, 0);
  h.manager.destroy();
});

test('open() auto-expands a sole non-empty folder (count > 0 or count == null), skips empty sole folder, and preserves manual collapse', async () => {
  // 1. Sole folder with count > 0 auto-expands via one follow-up refresh
  const h = createHarness({
    projects: sampleProjects().filter((p) => p.folder === 'General'),
    folders: [{name: 'General', count: 2, total: 2}],
  });
  await h.manager.open();
  assert.equal(h.calls.length, 2);
  assert.equal(
    h.calls[0].path,
    '/h3c/library/projects?q=&view=active&folder=&sort=updated&dir=desc&include_projects=0',
  );
  assert.equal(
    h.calls[1].path,
    '/h3c/library/projects?q=&view=active&folder=General&sort=updated&dir=desc&include_projects=1',
  );
  assert.equal(h.manager.expandedFolder, 'General');
  assert.equal(h.manager.folder, '');
  assert.equal(folderGroupByName(h.manager.dialog, 'General').dataset.expanded, 'true');
  assert.equal(findAll(h.manager.dialog, (n) => n.classList.contains('h3cl-row')).length, 2);

  // Manual collapse stays collapsed and does not re-expand
  folderSummaryByName(h.manager.dialog, 'General').click();
  await flush();
  assert.equal(h.manager.expandedFolder, null);
  assert.equal(folderGroupByName(h.manager.dialog, 'General').dataset.expanded, 'false');
  assert.equal(findAll(h.manager.dialog, (n) => n.classList.contains('h3cl-row')).length, 0);
  h.manager.destroy();

  // 2. Sole folder with count == null also auto-expands
  const hNullCount = createHarness({
    projects: sampleProjects().filter((p) => p.folder === 'General'),
    folders: [{name: 'General', count: null}],
  });
  await hNullCount.manager.open();
  assert.equal(hNullCount.calls.length, 2);
  assert.equal(hNullCount.manager.expandedFolder, 'General');
  assert.equal(folderGroupByName(hNullCount.manager.dialog, 'General').dataset.expanded, 'true');
  hNullCount.manager.destroy();

  // 3. Empty sole folder (count === 0) does NOT auto-expand
  const hEmpty = createHarness({
    projects: [],
    folders: [{name: 'General', count: 0, total: 0}],
  });
  await hEmpty.manager.open();
  assert.equal(hEmpty.calls.length, 1, 'no follow-up refresh for empty sole folder');
  assert.equal(hEmpty.manager.expandedFolder, null);
  assert.equal(folderGroupByName(hEmpty.manager.dialog, 'General').dataset.expanded, 'false');
  hEmpty.manager.destroy();
});

test('open() falls back cleanly when adapter.currentFolder is stale or deleted and guards against stale follow-up on close or search', async () => {
  // 1. Stale currentFolder with a sole remaining non-empty folder -> clears stale folder and auto-expands sole folder
  const hSole = createHarness({
    currentFolder: 'DeletedFolder',
    projects: sampleProjects().filter((p) => p.folder === 'General'),
    folders: [{name: 'General', count: 2, total: 2}],
  });
  await hSole.manager.open();
  assert.equal(hSole.calls.length, 2);
  assert.match(hSole.calls[0].path, /folder=DeletedFolder&.*include_projects=1/);
  assert.match(hSole.calls[1].path, /folder=General&.*include_projects=1/);
  assert.equal(hSole.manager.expandedFolder, 'General');
  assert.equal(folderGroupByName(hSole.manager.dialog, 'General').dataset.expanded, 'true');
  assert.equal(findAll(hSole.manager.dialog, (n) => n.classList.contains('h3cl-row')).length, 2);
  hSole.manager.destroy();

  // 2. Stale currentFolder with multiple remaining folders -> clears stale folder and stays collapsed
  const hMulti = createHarness({currentFolder: 'DeletedFolder'});
  await hMulti.manager.open();
  assert.equal(hMulti.calls.length, 1);
  assert.equal(hMulti.manager.expandedFolder, null);
  assert.equal(findAll(hMulti.manager.dialog, (n) => n.classList.contains('h3cl-row')).length, 0);
  hMulti.manager.destroy();

  // 3. Closing dialog before initial refresh resolves prevents stale sole-folder follow-up
  let resolveCloseFetch = null;
  const hClose = createHarness({
    projects: sampleProjects().filter((p) => p.folder === 'General'),
    folders: [{name: 'General', count: 2, total: 2}],
    request: async (path) => {
      if (path.startsWith('/h3c/library/projects?')) {
        return new Promise((resolve) => { resolveCloseFetch = resolve; });
      }
      return undefined;
    },
  });
  const closeOpenPromise = hClose.manager.open();
  hClose.manager.close();
  resolveCloseFetch({
    ok: true,
    projects: [],
    folders: [{name: 'General', count: 2, total: 2}],
    counts: {active: 2, pinned: 0, archived: 0, trash: 0, duplicates: 0, empty: 0, all: 2},
    default_folder: 'General',
  });
  await closeOpenPromise;
  assert.equal(hClose.calls.length, 1, 'closing dialog before initial fetch resolves skips follow-up refresh');
  assert.equal(hClose.manager.expandedFolder, null);
  hClose.manager.destroy();

  // 4. Typing a search query before initial refresh resolves prevents stale sole-folder follow-up
  let resolveSearchInit = null;
  const hSearch = createHarness({
    projects: sampleProjects().filter((p) => p.folder === 'General'),
    folders: [{name: 'General', count: 2, total: 2}],
    request: async (path) => {
      if (path.includes('include_projects=0')) {
        return new Promise((resolve) => { resolveSearchInit = resolve; });
      }
      return undefined;
    },
  });
  const searchOpenPromise = hSearch.manager.open();
  hSearch.manager.searchInput.value = 'Stellar';
  hSearch.manager.searchInput.fire('input');
  await new Promise((r) => setTimeout(r, 15));
  resolveSearchInit({
    ok: true,
    projects: [],
    folders: [{name: 'General', count: 2, total: 2}],
    counts: {active: 2, pinned: 0, archived: 0, trash: 0, duplicates: 0, empty: 0, all: 2},
    default_folder: 'General',
  });
  await searchOpenPromise;
  assert.equal(hSearch.manager.expandedFolder, null, 'typing search before initial fetch resolves prevents sole-folder auto-expand');
  assert.ok(hSearch.calls.every((c) => !c.path.includes('folder=General')), 'no stale sole-folder request sent after search began');
  hSearch.manager.destroy();
});

test('Studio.openLibrary wires adapter.currentFolder from host fallback chain and pre-expands active folder', async () => {
  const {Studio} = await import('../../web/h3c_studio.mjs');
  const prevDocAdd = document.addEventListener;
  const prevDocRemove = document.removeEventListener;
  const prevWindow = globalThis.window;
  const prevMatchMedia = globalThis.matchMedia;
  const prevLocalStorage = globalThis.localStorage;
  const prevMutationObserver = globalThis.MutationObserver;
  const origCreate = document.createElement.bind(document);
  try {
    document.addEventListener = () => {};
    document.removeEventListener = () => {};
    globalThis.window = globalThis;
    globalThis.matchMedia = () => ({matches: false, addEventListener() {}, removeEventListener() {}});
    globalThis.localStorage = {getItem: () => null, setItem() {}};
    globalThis.MutationObserver = class { observe() {} disconnect() {} };
    document.createElement = (tag) => {
      const node = origCreate(tag);
      node.style.setProperty ??= function (k, v) { this[k] = v; };
      node.style.removeProperty ??= function (k) { delete this[k]; };
      return node;
    };

    const studioInstance = new Studio();
    const storeCalls = [];
    const host = {
      project: null,
      removed: false,
      projectId: 'p1',
      _pendingFolder: '',
      _currentFolder: '',
      projectStore: {
        projectId: 'p1',
        lastLoaded: {id: 'p1', folder: 'Album'},
      },
      editor: {host: {projectAttached: false}},
      libraryRequest: async (path) => {
        storeCalls.push(path);
        const qs = new URLSearchParams(path.split('?')[1] ?? '');
        const folder = qs.get('folder') || '';
        const includeProjects = qs.get('include_projects') === '1';
        return {
          ok: true,
          projects: includeProjects ? sampleProjects().filter((p) => !folder || p.folder === folder) : [],
          folders: [
            {name: 'General', count: 2, total: 2},
            {name: 'Album', count: 1, total: 1},
            {name: 'Shorts', count: 1, total: 1},
          ],
          counts: {active: 4, pinned: 1, archived: 0, trash: 0, duplicates: 0, empty: 0, all: 4},
          default_folder: 'General',
        };
      },
    };
    studioInstance.host = host;

    // 1. Falls back to host.projectStore.lastLoaded.folder
    await studioInstance.openLibrary();
    assert.equal(studioInstance.libraryManager.adapter.currentFolder(), 'Album');
    assert.equal(storeCalls.length, 1);
    assert.match(storeCalls[0], /folder=Album&.*include_projects=1/);
    assert.equal(studioInstance.libraryManager.expandedFolder, 'Album');

    // 2. Prefers host._currentFolder over lastLoaded.folder, and host._pendingFolder over both
    host._currentFolder = 'Shorts';
    assert.equal(studioInstance.libraryManager.adapter.currentFolder(), 'Shorts');
    host._pendingFolder = '  General  ';
    assert.equal(studioInstance.libraryManager.adapter.currentFolder(), 'General');

    studioInstance.libraryManager.destroy();
  } finally {
    document.createElement = origCreate;
    document.addEventListener = prevDocAdd;
    document.removeEventListener = prevDocRemove;
    globalThis.window = prevWindow;
    globalThis.matchMedia = prevMatchMedia;
    globalThis.localStorage = prevLocalStorage;
    globalThis.MutationObserver = prevMutationObserver;
  }
});

test('+ New project parks focus on dialog during mutationLock, restores on error, and skips restoration if focus moved or dialog closed', async () => {
  await withRealBrowserFocusSemantics(async () => {
    let resolveCreate = null;
    let shouldFail = true;
    const h = createHarness({
      createProject: async () => {
        await new Promise((resolve) => { resolveCreate = resolve; });
        if (shouldFail) throw new Error('Create failed');
      },
    });

    await h.manager.open();
    assert.equal(h.manager.dialog.tabIndex, -1, 'dialog is programmatically focusable');

    // 1. Failure path: focus parks on dialog while busy, then restores to + New project
    h.manager.newProjectButton.focus();
    assert.equal(document.activeElement, h.manager.newProjectButton);
    h.manager.newProjectButton.click();
    assert.equal(h.manager.mutationLock.busy, true);
    assert.equal(h.manager.newProjectButton.disabled, true);
    assert.equal(document.activeElement, h.manager.dialog, 'focus stays parked on dialog while + New project is disabled');

    resolveCreate();
    await flush();
    assert.equal(h.manager.mutationLock.busy, false);
    assert.equal(h.manager.newProjectButton.disabled, false);
    assert.equal(document.activeElement, h.manager.newProjectButton, 'focus restores to + New project after failure');

    // 2. User moves focus to searchInput while busy -> lock release does not steal focus back
    h.manager.newProjectButton.click();
    assert.equal(document.activeElement, h.manager.dialog);
    h.manager.searchInput.focus();
    assert.equal(document.activeElement, h.manager.searchInput);
    resolveCreate();
    await flush();
    assert.equal(document.activeElement, h.manager.searchInput, 'lock release skips restoration when user moved focus elsewhere');

    // 3. Success path: dialog closes cleanly and lock release does not re-focus dialog control
    shouldFail = false;
    h.manager.newProjectButton.focus();
    h.manager.newProjectButton.click();
    assert.equal(document.activeElement, h.manager.dialog);
    resolveCreate();
    await flush();
    assert.equal(h.manager.isOpen, false);
    assert.notEqual(document.activeElement, h.manager.newProjectButton);

    h.manager.destroy();
  });
});

test('confirmBar parks focus on confirmBar during mutationLock and restores to confirm button on error or opener on close', async () => {
  await withRealBrowserFocusSemantics(async () => {
    let resolveDelete = null;
    let shouldFail = true;
    const h = createHarness({
      folders: [
        {name: 'General', count: 1, total: 1},
        {name: 'Album', count: 0, total: 0},
      ],
      request: async (path) => {
        if (path === '/h3c/library/folders') {
          await new Promise((resolve) => { resolveDelete = resolve; });
          if (shouldFail) throw new Error('Folder delete failed');
        }
        return undefined;
      },
    });

    await h.manager.open();
    const deleteAlbumBtn = buttonNamed(folderHeaderByName(h.manager.dialog, 'Album'), 'Delete');
    deleteAlbumBtn.focus();
    deleteAlbumBtn.click();

    const confirmFolderBtn = buttonNamed(h.manager.confirmBar, 'Delete folder');
    confirmFolderBtn.focus();
    assert.equal(document.activeElement, confirmFolderBtn);

    // 1. Failure keeps confirmBar open: focus parks on confirmBar while busy, restores to confirmFolderBtn
    confirmFolderBtn.click();
    assert.equal(h.manager.mutationLock.busy, true);
    assert.equal(confirmFolderBtn.disabled, true);
    assert.equal(document.activeElement, h.manager.confirmBar, 'focus parks on confirmBar (not inert dialog sibling) while busy');

    resolveDelete();
    await flush();
    assert.equal(h.manager.mutationLock.busy, false);
    assert.equal(h.manager.confirmBar.hidden, false);
    assert.equal(confirmFolderBtn.disabled, false);
    assert.equal(document.activeElement, confirmFolderBtn, 'focus restores to confirm button after failed delete');

    // 2. Success closes confirmBar: focus parks on confirmBar while busy, then confirmFocus.deactivate restores fallback
    shouldFail = false;
    h.setFolders([{name: 'General', count: 1, total: 1}]);
    confirmFolderBtn.click();
    assert.equal(document.activeElement, h.manager.confirmBar);
    resolveDelete();
    await flush();
    assert.equal(h.manager.confirmBar.hidden, true);
    assert.equal(document.activeElement, h.manager.searchInput);

    h.manager.destroy();
  });
});

test('persistent polite live region announces project and folder loading states and clears when loading finishes', async () => {
  const pending = [];
  const h = createHarness({
    request: async (path) => {
      if (path.startsWith('/h3c/library/projects?')) {
        await new Promise((resolve) => pending.push(resolve));
      }
      return undefined;
    },
  });

  const politeRegion = h.manager.dialog.querySelector('[data-h3c-live="polite"]');
  assert.ok(politeRegion, 'persistent polite live region is mounted inside dialog');
  assert.equal(politeRegion.getAttribute('role'), 'status');
  assert.equal(politeRegion.getAttribute('aria-live'), 'polite');
  assert.equal(politeRegion.getAttribute('aria-atomic'), 'true');
  assert.equal(politeRegion.textContent, '');

  // 1. Initial open() in folder-first mode announces "Loading projects…"
  const openPromise = h.manager.open();
  assert.equal(politeRegion.textContent, 'Loading projects…');

  pending.shift()();
  await openPromise;
  await flush();
  assert.equal(politeRegion.textContent, '', 'live region clears once initial projects finish loading');

  // 2. Expanding a folder announces "Loading General projects…" and clears on settle
  folderSummaryByName(h.manager.dialog, 'General').click();
  assert.equal(politeRegion.textContent, 'Loading General projects…');

  pending.shift()();
  await flush();
  assert.equal(politeRegion.textContent, '', 'live region clears once folder projects finish loading');

  // 3. Flat list mode (search query) announces "Loading projects…" and clears on settle
  h.manager.query = 'Stellar';
  h.manager.projects = [];
  const searchPromise = h.manager.refresh();
  assert.equal(politeRegion.textContent, 'Loading projects…');

  pending.shift()();
  await searchPromise;
  await flush();
  assert.equal(politeRegion.textContent, '', 'live region clears once search results finish loading');

  // 4. Closing while loading clears live region; destroy() removes live region nodes
  h.manager.projects = [];
  h.manager.refresh();
  assert.equal(politeRegion.textContent, 'Loading projects…');
  h.manager.close();
  assert.equal(politeRegion.textContent, '', 'close() clears live region text');

  h.manager.destroy();
  assert.equal(h.manager.dialog.querySelector('[data-h3c-live="polite"]'), null, 'destroy() removes live region');
});

test('statusBanner and inline error Retry restore focus even when mutationLock parked focus on dialog', async () => {
  await withRealBrowserFocusSemantics(async () => {
    let resolveCreate = null;
    let createAttempt = 0;
    const h = createHarness({
      createProject: async () => {
        createAttempt += 1;
        await new Promise((resolve) => { resolveCreate = resolve; });
        throw new Error(`Create failed #${createAttempt}`);
      },
    });

    await h.manager.open();
    h.manager.newProjectButton.focus();
    h.manager.newProjectButton.click();
    resolveCreate();
    await flush();

    // First failure shows statusBanner with Retry button
    const firstRetryBtn = h.manager.statusBanner.querySelector('.h3cl-retry-btn');
    assert.ok(firstRetryBtn, 'statusBanner shows Retry button after failed createProject');
    firstRetryBtn.focus();
    assert.equal(document.activeElement, firstRetryBtn);

    // Clicking Retry runs locked createProject -> focus parks on dialog while busy
    firstRetryBtn.click();
    assert.equal(h.manager.mutationLock.busy, true);
    assert.equal(document.activeElement, h.manager.dialog, 'focus parks on dialog during locked Retry');

    // Repeat failure replaces retryBtn -> focus must restore to the new Retry button, not stay stranded on dialog
    resolveCreate();
    await flush();
    const secondRetryBtn = h.manager.statusBanner.querySelector('.h3cl-retry-btn');
    assert.ok(secondRetryBtn && secondRetryBtn !== firstRetryBtn);
    assert.equal(document.activeElement, secondRetryBtn, 'focus restores to replacement Retry button in statusBanner');

    // Inline error Retry: if focus is parked on dialog when refresh fails and replaces inline Retry, focus restores to new Retry
    let failRefresh = true;
    const h2 = createHarness({
      request: async (path) => {
        if (path.startsWith('/h3c/library/projects?') && failRefresh) {
          throw new Error('Network error');
        }
        return undefined;
      },
    });
    await h2.manager.open();
    const inlineRetry1 = h2.manager.listEl.querySelector('.h3cl-retry-btn');
    assert.ok(inlineRetry1);
    inlineRetry1.focus();
    assert.equal(document.activeElement, inlineRetry1);
    // Simulate focus parked on dialog during retry replacement
    const origRefresh = h2.manager.refresh.bind(h2.manager);
    h2.manager.refresh = async () => {
      h2.manager.dialog.focus();
      return origRefresh();
    };
    inlineRetry1.click();
    await flush();
    const inlineRetry2 = h2.manager.listEl.querySelector('.h3cl-retry-btn');
    assert.ok(inlineRetry2 && inlineRetry2 !== inlineRetry1);
    assert.equal(document.activeElement, inlineRetry2, 'focus restores to replacement inline Retry button');

    h.manager.destroy();
    h2.manager.destroy();
  });
});

test('Cast Assets mode announces loading, clears stale Projects loading announcement, and clears on error or empty', async () => {
  const pendingProjects = [];
  const pendingCast = [];
  let castResponse = {ok: true, assets: [{id: 'c1', name: 'Hero', kind: 'character', tags: []}], counts: {all: 1, character: 1, place: 0, prop: 0}};
  let failCast = false;

  const h = createHarness({
    request: async (path) => {
      if (path.startsWith('/h3c/library/projects?')) {
        await new Promise((resolve) => pendingProjects.push(resolve));
      }
      return undefined;
    },
    castFetch: async () => {
      await new Promise((resolve) => pendingCast.push(resolve));
      if (failCast) return {ok: false, status: 500, json: async () => ({ok: false, error: 'Cast load failed'})};
      return {ok: true, status: 200, json: async () => castResponse};
    },
  });

  const politeRegion = h.manager.dialog.querySelector('[data-h3c-live="polite"]');

  // Start opening Projects (leaves live region on "Loading projects…")
  const openPromise = h.manager.open();
  assert.equal(politeRegion.textContent, 'Loading projects…');

  // Switch to Cast Assets while Projects are still loading
  h.manager.setMode('cast');
  assert.equal(politeRegion.textContent, 'Loading workspace Cast assets…', 'switching to Cast replaces stale Projects announcement');

  // Resolve Cast Assets load -> live region clears
  pendingCast.shift()();
  await flush();
  assert.equal(politeRegion.textContent, '', 'live region clears after Cast Assets finish loading');

  // Empty state clears live region
  h.manager.castAssets = [];
  castResponse = {ok: true, assets: [], counts: {all: 0, character: 0, place: 0, prop: 0}};
  h.manager.refresh();
  assert.equal(politeRegion.textContent, 'Loading workspace Cast assets…');
  pendingCast.shift()();
  await flush();
  assert.equal(politeRegion.textContent, '', 'live region clears on empty Cast Assets');

  // Error state clears live region
  failCast = true;
  h.manager.refresh();
  assert.equal(politeRegion.textContent, 'Loading workspace Cast assets…');
  pendingCast.shift()();
  await flush();
  assert.equal(politeRegion.textContent, '', 'live region clears on Cast Assets error');

  pendingProjects.forEach((fn) => fn());
  await openPromise;
  h.manager.destroy();
});

test('confirmFocus exempts live-region announcer from inert and delete-cast-asset preserves focus on error and success', async () => {
  await withRealBrowserFocusSemantics(async () => {
    let resolveDelete = null;
    let failDelete = true;
    let assets = [{id: 'c1', name: 'Hero', kind: 'character', tags: []}];

    const h = createHarness({
      castFetch: async (url, init = {}) => {
        if (init.method === 'DELETE') {
          await new Promise((resolve) => { resolveDelete = resolve; });
          if (failDelete) {
            return {ok: false, status: 500, json: async () => ({ok: false, error: 'Delete asset failed'})};
          }
          assets = [];
          return {ok: true, status: 200, json: async () => ({ok: true})};
        }
        return {
          ok: true,
          status: 200,
          json: async () => ({
            ok: true,
            assets,
            counts: {all: assets.length, character: assets.length, place: 0, prop: 0},
          }),
        };
      },
    });

    await h.manager.open();
    h.manager.setMode('cast');
    await flush();

    const deleteTrigger = h.manager.listEl.querySelector('[data-action="delete-cast-asset"]');
    assert.ok(deleteTrigger);
    deleteTrigger.focus();
    deleteTrigger.click();

    // confirmBar is open: siblings like panelEl are inert, but live-region announcer nodes are exempt
    assert.equal(h.manager.confirmBar.hidden, false);
    assert.equal(h.manager.panelEl.inert, true, 'panelEl sibling is inert while confirmBar is open');
    assert.notEqual(h.manager.announcer.politeEl.inert, true, 'polite live region is exempt from inert');
    assert.notEqual(h.manager.announcer.assertiveEl.inert, true, 'assertive live region is exempt from inert');

    const deleteAssetBtn = buttonNamed(h.manager.confirmBar, 'Delete asset');
    deleteAssetBtn.focus();
    assert.equal(document.activeElement, deleteAssetBtn);

    // 1. Failure keeps confirmBar open and restores focus to Delete asset
    deleteAssetBtn.click();
    assert.equal(h.manager.mutationLock.busy, true);
    assert.equal(document.activeElement, h.manager.confirmBar, 'focus parks on confirmBar while deleting Cast asset');
    resolveDelete();
    await flush();
    assert.equal(h.manager.mutationLock.busy, false);
    assert.equal(h.manager.confirmBar.hidden, false, 'confirmBar stays open on delete-cast-asset failure');
    assert.equal(document.activeElement, deleteAssetBtn, 'focus restores to Delete asset on failure');

    // 2. Success closes confirmBar in onBusyChange(false) after lock releases, never dropping focus to body
    failDelete = false;
    deleteAssetBtn.click();
    assert.equal(document.activeElement, h.manager.confirmBar);
    resolveDelete();
    await flush();
    await flush();
    assert.equal(h.manager.mutationLock.busy, false);
    assert.equal(h.manager.confirmBar.hidden, true, 'confirmBar closes after successful delete-cast-asset');
    assert.notEqual(document.activeElement, document.body, 'focus does not drop to document.body after Cast asset delete');
    assert.equal(h.manager.dialog.contains(document.activeElement), true, 'focus remains inside dialog after Cast asset delete');

    h.manager.destroy();
  });
});

test('_syncMutationControls skips restoring focus to a control inside a hidden ancestor', async () => {
  await withRealBrowserFocusSemantics(async () => {
    const h = createHarness();
    await h.manager.open();
    // Expand General so we can select a row and populate bulkBar
    folderSummaryByName(h.manager.dialog, 'General').click();
    await flush();
    const cb = h.manager.listEl.querySelector('.h3cl-check');
    cb.checked = true;
    cb.dispatchEvent({type: 'change'});
    const bulkBtn = h.manager.bulkBar.querySelector('button');
    assert.ok(bulkBtn);
    assert.equal(h.manager.bulkBar.hidden, false);

    // Simulate parked focus with bulkBtn as restore target, then hide bulkBar (e.g. setMode('cast'))
    h.manager._mutationFocusRestoreTarget = bulkBtn;
    h.manager.dialog.focus();
    h.manager.bulkBar.hidden = true;
    h.manager._syncMutationControls();
    assert.equal(document.activeElement, h.manager.dialog, 'does not restore focus into hidden bulkBar ancestor');

    h.manager.destroy();
  });
});
