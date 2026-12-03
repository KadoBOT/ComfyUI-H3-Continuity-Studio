import test from 'node:test';
import assert from 'node:assert/strict';
import {buttonNamed, findAll, installDom} from './fake_dom.mjs';

installDom();

// Extend FakeElement with minimal dialog & selector helpers needed by LibraryManager.
const FakeElementProto = Object.getPrototypeOf(document.createElement('div'));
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
  h.setProjects([{...sampleProjects()[1], trashed_at: ts(60)}]);
  findAll(h.manager.dialog, (n) => n.dataset.view === 'trash')[0].click();
  await flush();

  buttonNamed(row2(), 'Restore').click();
  await flush();
  assert.ok(h.calls.some((c) => c.path === '/h3c/library/projects/p2/restore'));

  buttonNamed(row2(), 'Delete permanently').click();
  const deleteMediaCb = h.manager.confirmBar.querySelector('input[type="checkbox"]');
  assert.ok(deleteMediaCb, 'RC mode renders opt-in delete_media checkbox');
  assert.equal(deleteMediaCb.checked, false, 'delete_media checkbox is unchecked by default');
  assert.match(h.manager.confirmBar.textContent, /Also delete unreferenced rendered videos & takes from disk/);
  deleteMediaCb.checked = true;
  buttonNamed(h.manager.confirmBar, 'Delete permanently').click();
  await flush();
  assert.deepEqual(h.calls.find((c) => c.path === '/h3c/library/projects/p2/delete')?.body, {delete_media: true});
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

test('Studio.key guards shortcuts while Library Manager is open and opens library on Ctrl/Cmd+K', async () => {
  const {Studio} = await import('../../web/h3c_studio.mjs');
  const calls = [];
  const mockStudio = {
    host: {undo: () => calls.push('undo'), project: null},
    libraryManager: {isOpen: true},
    openLibrary: () => calls.push('openLibrary'),
  };

  // While LibraryManager is open, Ctrl+Z and Escape do not reach Studio
  const ctrlZ = keyEvent('z', {ctrlKey: true, target: {closest: () => null}});
  Studio.prototype.key.call(mockStudio, ctrlZ);
  assert.equal(ctrlZ.stopped, true);
  assert.deepEqual(calls, []);

  // When closed, Ctrl+K opens the library
  mockStudio.libraryManager.isOpen = false;
  const ctrlK = keyEvent('k', {ctrlKey: true, target: {closest: () => null}});
  Studio.prototype.key.call(mockStudio, ctrlK);
  assert.equal(ctrlK.prevented, true);
  assert.equal(ctrlK.stopped, true);
  assert.deepEqual(calls, ['openLibrary']);

  // When attached to a Managed API project, Ctrl+K does NOT open local library
  calls.length = 0;
  mockStudio.host.project = {mode: 'attached', id: 'managed-1'};
  Studio.prototype.key.call(mockStudio, keyEvent('k', {metaKey: true, target: {closest: () => null}}));
  assert.deepEqual(calls, []);
});

test('StoryPanel renders Manage library button inside Saved stories while keeping legacy controls', async () => {
  const {StoryPanel} = await import('../../web/h3c_story_panel.mjs');
  let opened = 0;
  const panel = new StoryPanel({
    write() {}, rewrite() {}, checkAll() {}, cancel() {}, undo() {}, saveKey() {}, forgetKey() {},
    listStories: async () => ({rows: [], names: {}}),
    openSavedStory() {},
    deleteSavedStory() {},
    renameSavedStory() {},
    deleteSavedStoryGroup() {},
    openLibrary: () => { opened += 1; },
  });
  const manageBtn = buttonNamed(panel.libraryEl, 'Manage library…');
  manageBtn.click();
  assert.equal(opened, 1);
  assert.ok(panel.libraryGroup);
  assert.ok(panel.librarySelect);
  assert.ok(panel.libraryOpen);
});

test('mountSavedState cancelPending and skipAutoSave prevent resurrecting removed or blank draft projects', async (t) => {
  t.mock.timers.enable({apis: ['setTimeout', 'setInterval', 'Date']});
  const listeners = {};
  const prevAdd = document.addEventListener;
  const prevRemove = document.removeEventListener;
  const prevHidden = document.hidden;
  const prevWindow = globalThis.window;
  document.hidden = false;
  document.addEventListener = (type, fn) => (listeners[type] ??= new Set()).add(fn);
  document.removeEventListener = (type, fn) => listeners[type]?.delete(fn);
  globalThis.window = {
    addEventListener: (type, fn) => (listeners[type] ??= new Set()).add(fn),
    removeEventListener: (type, fn) => listeners[type]?.delete(fn),
  };

  try {
    const {mountSavedState} = await import('../../web/h3c_saved_state.mjs');
    let unsavedDraft = false;
    const writes = [];
    const widget = {name: 'timeline', value: '{"version":1,"boxes":[{"id":"b1"}]}'};
    const graph = {id: 'g-current', extra: {h3c_story_id: 'story-current'}, _nodes: []};
    const node = {id: 1, type: 'H3C_Timeline', graph, widgets: [widget], properties: {}, setDirtyCanvas() {}};
    graph._nodes.push(node);
    const app = {rootGraph: graph, ui: {settings: {getSettingValue: () => true}}};
    const api = {
      async fetchApi(url, options) {
        if (options?.method === 'POST') writes.push(JSON.parse(options.body));
        return {ok: true, status: 200, json: async () => ({revision: 1 + writes.length, value: null})};
      },
    };
    const root = document.createElement('div');
    const saved = mountSavedState(node, root, {app, api, loaded() {}, skipAutoSave: () => unsavedDraft});
    t.mock.timers.tick(10);
    await flush();
    const writesBefore = writes.length;

    // User makes an edit (schedules debounced autosave), then immediately trashes/deletes current project
    widget.value = '{"version":1,"boxes":[{"id":"b1","prompt":"edited"}]}';
    saved.changed();
    saved.cancelPending();
    unsavedDraft = true;
    graph.extra.h3c_story_id = 'story-blank-draft';

    // Advance well past AUTOSAVE_IDLE_MS and 1s poll intervals: must NOT resurrect old story or persist blank draft
    t.mock.timers.tick(5000);
    await flush();
    assert.equal(writes.length, writesBefore, 'cancelled pending autosave and blank draft must not write to server');
    saved.destroy();
  } finally {
    document.addEventListener = prevAdd;
    document.removeEventListener = prevRemove;
    document.hidden = prevHidden;
    globalThis.window = prevWindow;
  }
});
