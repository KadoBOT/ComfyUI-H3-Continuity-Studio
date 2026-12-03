import test from 'node:test';
import assert from 'node:assert/strict';
import {buttonNamed, findAll, installDom} from './fake_dom.mjs';

installDom();

// Extend FakeElement with minimal dialog & selector helpers needed by LibraryManager.
const FakeElementProto = Object.getPrototypeOf(document.createElement('div'));
const origDispatchEvent = FakeElementProto.dispatchEvent;
FakeElementProto.dispatchEvent = function (event) {
  event.target ??= this;
  return origDispatchEvent.call(this, event);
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

const {LibraryManager, formatRelativeTime, selectDuplicateExtras} = await import('../../web/h3c_library_manager.mjs');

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
      updated: ts(86400 * 3), created: ts(86400 * 10), folder: '', pinned: false, archived: false,
      trashed_at: null, is_checkpoint: false, checkpoint_name: '', is_duplicate: true, duplicate_group: 'dup-stellar',
      origin: 'legacy', status: 'saved',
    },
    {
      id: 'p3', title: 'Stellar Jett - Heavy Things Fall Up (v3)', display_title: 'Stellar Jett - Heavy Things Fall Up (v3)',
      sequence: 'stellar_jett_2', boxes: 51, rendered: 12, duration_s: 102,
      updated: ts(86400 * 6), created: ts(86400 * 12), folder: '', pinned: false, archived: false,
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
  let mutated = 0;
  let created = 0;
  let projects = overrides.projects ?? sampleProjects();
  let folders = overrides.folders ?? [{name: 'Album', count: 1}, {name: 'Shorts', count: 1}];
  let counts = overrides.counts ?? {active: 4, pinned: 1, archived: 2, trash: 1, duplicates: 2, empty: 1, all: 7};
  let currentId = 'currentId' in overrides ? overrides.currentId : 'p1';

  const request = async (path, body) => {
    calls.push({path, body});
    if (overrides.request) {
      const custom = await overrides.request(path, body);
      if (custom !== undefined) return custom;
    }
    if (path.startsWith('/h3c/library/projects?')) {
      return {ok: true, projects, folders, counts};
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
    canOpen: overrides.canOpen ?? (() => true),
    openDisabledReason: overrides.openDisabledReason ?? (() => 'Open from a workflow with an H3C_Story node'),
    supportsDeleteMediaOption: overrides.supportsDeleteMediaOption ?? (() => false),
    openProject: async (project) => { opened.push(project); },
    createProject: async () => { created += 1; },
    onCurrentRemoved: async (ids, action) => { removed.push({ids, action}); },
    onMutated: () => { mutated += 1; },
    searchDebounceMs: 0,
  });

  return {
    manager, calls, opened, removed,
    get mutated() { return mutated; },
    get created() { return created; },
    setProjects(next) { projects = next; },
    setCounts(next) { counts = next; },
    setFolders(next) { folders = next; },
    setCurrentId(next) { currentId = next; },
  };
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

test('opens dialog, fetches projects, renders rows with stats, folder, pin, and highlights Current', async () => {
  const h = createHarness();
  await h.manager.open();
  assert.equal(h.manager.isOpen, true);
  assert.equal(h.calls[0].path, '/h3c/library/projects?q=&view=active&folder=&sort=updated&dir=desc');
  const rows = findAll(h.manager.dialog, (n) => n.classList.contains('h3cl-row'));
  assert.equal(rows.length, 4);
  assert.equal(rows[0].dataset.current, 'true');
  assert.match(rows[0].textContent, /audio-horizon-two-seconds-behind-v2/);
  assert.match(rows[0].textContent, /Current/);
  assert.match(rows[0].textContent, /56 clips/);
  assert.match(rows[0].textContent, /56 rendered/);
  assert.match(rows[0].textContent, /Album/);
  const pinBtn = rows[0].querySelector('.h3cl-pin');
  assert.equal(pinBtn.getAttribute('aria-pressed'), 'true');
  assert.equal(document.activeElement, h.manager.searchInput);
  h.manager.destroy();
});

test('search, view pills, conditional Duplicates/Empty pills, folder and sort selectors update backend queries', async () => {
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

  h.manager.searchInput.value = 'Stellar Jett';
  h.manager.searchInput.fire('input');
  await new Promise((r) => setTimeout(r, 15));
  assert.match(h.calls.at(-1).path, /q=Stellar\+Jett|q=Stellar%20Jett/);

  h.manager.folderSelect.value = 'Album';
  h.manager.folderSelect.fire('change');
  await flush();
  assert.match(h.calls.at(-1).path, /folder=Album/);

  h.manager.sortSelect.value = 'clips';
  h.manager.sortSelect.fire('change');
  await flush();
  assert.match(h.calls.at(-1).path, /sort=clips&dir=desc/);

  h.manager.sortSelect.value = 'title';
  h.manager.sortSelect.fire('change');
  await flush();
  assert.match(h.calls.at(-1).path, /sort=title&dir=asc/);

  dupTab.click();
  await flush();
  assert.match(h.calls.at(-1).path, /view=duplicates/);

  // Duplicates view exposes "Select extras" helper checking all non-newest copies
  const selectExtrasBtn = buttonNamed(h.manager.dialog, 'Select extras');
  assert.equal(selectExtrasBtn.hidden, false);
  selectExtrasBtn.click();
  const checked = findAll(h.manager.dialog, (n) => n.classList.contains('h3cl-check') && n.checked).map((n) => n.dataset.id);
  assert.deepEqual(checked, ['p3']);
  assert.equal(h.manager.bulkBar.hidden, false);
  assert.match(h.manager.bulkBar.textContent, /1 selected/);
  h.manager.destroy();
});

test('inline rename via Rename button and F2 saves on Enter and cancels on Esc without closing dialog', async () => {
  const h = createHarness();
  await h.manager.open();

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

  // F2 starts inline rename on focused row (p1 by default) and Enter submits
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

test('pin toggle, move to folder, duplicate, archive, trash, restore, and permanent delete (with and without delete_media)', async () => {
  const h = createHarness({supportsDeleteMediaOption: () => true});
  await h.manager.open();

  const row2 = () => findAll(h.manager.dialog, (n) => n.dataset.id === 'p2')[0];
  // Pin toggle
  row2().querySelector('.h3cl-pin').click();
  await flush();
  assert.deepEqual(h.calls.find((c) => c.path === '/h3c/library/projects/p2/meta')?.body, {pinned: true});

  // Move to folder
  buttonNamed(row2(), 'Move').click();
  const moveSelect = row2().querySelector('.h3cl-move-select');
  assert.ok(moveSelect);
  moveSelect.value = 'Shorts';
  moveSelect.fire('change');
  await flush();
  assert.deepEqual(h.calls.filter((c) => c.path === '/h3c/library/projects/p2/meta').at(-1)?.body, {folder: 'Shorts'});

  // Overflow: Duplicate & Archive & Trash
  const openMenu = () => {
    const more = findAll(row2(), (n) => n.classList.contains('h3cl-more-btn'))[0];
    more.click();
  };
  openMenu();
  buttonNamed(row2(), 'Duplicate').click();
  await flush();
  assert.ok(h.calls.some((c) => c.path === '/h3c/library/projects/p2/duplicate'));

  openMenu();
  buttonNamed(row2(), 'Archive').click();
  await flush();
  assert.deepEqual(h.calls.filter((c) => c.path === '/h3c/library/projects/p2/meta').at(-1)?.body, {archived: true});

  // Trash [Current] project p1 triggers onCurrentRemoved
  const row1 = () => findAll(h.manager.dialog, (n) => n.dataset.id === 'p1')[0];
  findAll(row1(), (n) => n.classList.contains('h3cl-more-btn'))[0].click();
  buttonNamed(row1(), 'Move to Trash').click();
  await flush();
  assert.ok(h.calls.some((c) => c.path === '/h3c/library/projects/p1/trash'));
  assert.deepEqual(h.removed, [{ids: ['p1'], action: 'trash'}]);

  // Switch to Trash view: Restore & Delete permanently with opt-in delete_media checkbox (unchecked by default)
  h.setProjects([
    {...sampleProjects()[1], trashed_at: ts(60)},
    {...sampleProjects()[2], trashed_at: ts(90)},
  ]);
  findAll(h.manager.dialog, (n) => n.dataset.view === 'trash')[0].click();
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
  });
  await mainH.manager.open();
  findAll(mainH.manager.dialog, (n) => n.dataset.view === 'trash')[0].click();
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
  const h = createHarness({
    request: async (path, body) => {
      if (path === '/h3c/library/bulk') {
        return {ok: true, succeeded: ['p1'], failed: [{id: 'p2', error: 'Sequence is currently rendering'}]};
      }
      return undefined;
    },
  });
  await h.manager.open();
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

test('keyboard navigation moves focus, opens on Enter, closes on Escape, and stops propagation to Studio', async () => {
  const h = createHarness();
  await h.manager.open();

  const down = keyEvent('ArrowDown', {target: h.manager.dialog});
  h.manager.dialog.dispatchEvent(down);
  assert.equal(down.stopped, true);
  assert.equal(down.prevented, true);
  assert.equal(h.manager.focusedIndex, 1);

  const up = keyEvent('ArrowUp', {target: h.manager.dialog});
  h.manager.dialog.dispatchEvent(up);
  assert.equal(h.manager.focusedIndex, 0);

  // Move to index 1 and press Enter to open p2
  h.manager.dialog.dispatchEvent(keyEvent('ArrowDown', {target: h.manager.dialog}));
  const enter = keyEvent('Enter', {target: h.manager.dialog});
  h.manager.dialog.dispatchEvent(enter);
  await flush();
  assert.equal(h.opened.length, 1);
  assert.equal(h.opened[0].id, 'p2');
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

test('folder create, rename, and delete work inline without window.prompt or window.confirm', async () => {
  const h = createHarness();
  await h.manager.open();

  // Create folder
  buttonNamed(h.manager.dialog, '+ Folder').click();
  const createInput = h.manager.folderBar.querySelector('.h3cl-folder-input');
  assert.ok(createInput);
  createInput.value = 'Commercials';
  createInput.dispatchEvent(keyEvent('Enter', {target: createInput}));
  await flush();
  assert.deepEqual(h.calls.find((c) => c.path === '/h3c/library/folders')?.body, {action: 'create', name: 'Commercials'});

  // Select folder -> rename & delete buttons appear
  h.manager.folderSelect.value = 'Album';
  h.manager.folderSelect.fire('change');
  await flush();
  assert.equal(h.manager.renameFolderButton.hidden, false);
  assert.equal(h.manager.deleteFolderButton.hidden, false);

  // Rename folder
  h.manager.renameFolderButton.click();
  const renameInput = h.manager.folderBar.querySelector('.h3cl-folder-input');
  renameInput.value = 'LP Releases';
  renameInput.dispatchEvent(keyEvent('Enter', {target: renameInput}));
  await flush();
  assert.deepEqual(
    h.calls.filter((c) => c.path === '/h3c/library/folders').at(-1)?.body,
    {action: 'rename', name: 'Album', new_name: 'LP Releases'},
  );

  // Delete folder via inline confirmation bar
  h.setFolders([{name: 'LP Releases', count: 1}, {name: 'Shorts', count: 1}]);
  await h.manager.refresh();
  h.manager.folderSelect.value = 'LP Releases';
  h.manager.folderSelect.fire('change');
  await flush();
  h.manager.deleteFolderButton.click();
  assert.equal(h.manager.confirmBar.hidden, false);
  assert.match(h.manager.confirmBar.textContent, /Projects inside it stay in your library/);
  buttonNamed(h.manager.confirmBar, 'Delete folder').click();
  await flush();
  assert.deepEqual(
    h.calls.filter((c) => c.path === '/h3c/library/folders').at(-1)?.body,
    {action: 'delete', name: 'LP Releases'},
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
          folders: [],
          counts: {active: 4, pinned: 1, archived: 0, trash: 0, duplicates: 2, empty: 0, all: 4},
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

    // + New project inside LibraryManager closes manager and opens unified New project dialog with optional title input
    await studioInstance.libraryManager.adapter.createProject();
    assert.equal(studioInstance.libraryManager.isOpen, false);
    assert.ok(studioInstance.newProjectDialog?.open, 'unified New project dialog opens');
    const titleInput = studioInstance.newProjectDialog.querySelector('input');
    assert.ok(titleInput, 'New project dialog includes optional title input');
    titleInput.value = 'Fresh Draft';
    buttonNamed(studioInstance.newProjectDialog, 'Create project').click();
    await flush();
    assert.deepEqual(newProjectArgs, {title: 'Fresh Draft'});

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
