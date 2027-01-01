import test from 'node:test';
import assert from 'node:assert/strict';
import {buttonNamed, findAll, installDom} from './fake_dom.mjs';

installDom();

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
FakeElementProto.click = function () {
  if (!this.disabled) {
    this.dispatchEvent({type: 'click', target: this, bubbles: true, preventDefault() {}, stopPropagation() {}});
  }
};
if (!document.body) {
  document.body = document.createElement('body');
}

const {CastPage} = await import('../../web/h3c_cast.mjs');
const {LibraryManager} = await import('../../web/h3c_library_manager.mjs');

function jsonResponse(body, {ok = true, status = 200} = {}) {
  return {
    ok,
    status,
    statusText: ok ? 'OK' : 'Error',
    async text() {
      return JSON.stringify(body);
    },
  };
}

function flushMicrotasks() {
  return new Promise((resolve) => setTimeout(resolve, 0));
}

test('CastPage Save to Library posts entity to /h3c/cast-assets and Import from Library applies copies without touching prompts', async () => {
  const originalFetch = globalThis.fetch;
  const requests = [];
  const sampleAssets = [
    {
      id: 'asset_maya',
      name: 'Maya Chen',
      kind: 'character',
      description: 'Red raincoat, brass compass.',
      voice: 'Warm mezzo, calm cadence.',
      tags: ['lead', 'noir'],
      pictures: [{filename: 'pic_1.png', label: 'Hero portrait'}],
      voice_clip: {filename: 'voice.wav', label: 'Voice ref'},
      updated_at: 1760000000,
    },
    {
      id: 'asset_diner',
      name: 'Neon Diner',
      kind: 'place',
      description: 'Wet asphalt reflections and turquoise booths.',
      voice: '',
      tags: ['night'],
      pictures: [],
      voice_clip: null,
      updated_at: 1760000000,
    },
  ];

  globalThis.fetch = async (url, init = {}) => {
    const method = init.method || 'GET';
    const body = init.body ? JSON.parse(init.body) : null;
    requests.push({url: String(url), method, body});
    if (String(url).startsWith('/h3c/cast-assets/import') && method === 'POST') {
      const tl = structuredClone(body.timeline);
      tl.bible.entities.push({
        id: 'e2',
        kind: 'character',
        name: 'Maya Chen',
        description: 'Red raincoat, brass compass.',
        voice: 'Warm mezzo, calm cadence.',
        pictures: ['image17'],
        voice_clip: 'audio4',
        looks: [],
      });
      tl.pictures = [
        ...(tl.pictures || []),
        {slot: 'image17', file: {filename: 'maya_pic_1.png', subfolder: 'h3c_cast_imports', type: 'input'}, title: 'Hero portrait'},
      ];
      tl.voice_clips = [
        ...(tl.voice_clips || []),
        {slot: 'audio4', file: {filename: 'maya_voice.wav', subfolder: 'h3c_cast_imports', type: 'input'}},
      ];
      return jsonResponse({
        ok: true,
        imported: [{asset_id: 'asset_maya', entity_id: 'e2', name: 'Maya Chen', pictures: ['image17'], voice_clip: 'audio4'}],
        bible: tl.bible,
        pictures: tl.pictures,
        voice_clips: tl.voice_clips,
      });
    }
    if (String(url) === '/h3c/cast-assets' && method === 'POST') {
      return jsonResponse({ok: true, asset: {id: 'asset_saved', name: 'Detective Lin'}});
    }
    if (String(url).startsWith('/h3c/cast-assets') && method === 'GET') {
      const parsed = new URL(String(url), 'http://localhost');
      const kind = parsed.searchParams.get('kind') || '';
      const q = (parsed.searchParams.get('q') || '').toLowerCase();
      const filtered = sampleAssets.filter((a) => {
        if (kind && a.kind !== kind) return false;
        if (q && !a.name.toLowerCase().includes(q) && !a.description.toLowerCase().includes(q)) return false;
        return true;
      });
      return jsonResponse({ok: true, assets: filtered, total: filtered.length});
    }
    throw new Error(`Unexpected fetch: ${method} ${url}`);
  };

  let page = null;
  try {
    const timeline = {
      style: 'Film noir',
      bible: {
        style: 'Film noir',
        entities: [
          {
            id: 'e1',
            kind: 'character',
            name: 'Detective Lin',
            description: 'Trench coat and fedora.',
            voice: 'Gravelly baritone.',
            pictures: ['image1'],
            voice_clip: '',
            looks: [],
          },
        ],
      },
      pictures: [{slot: 'image1', filename: 'lin.png', label: 'Lin', entities: ['e1']}],
      voice_clips: [],
      boxes: [{id: 'b1', prompt: 'Keep this exact clip prompt untouched.'}],
    };
    let commitCount = 0;
    const editor = {
      state: timeline,
      readOnly: [],
      host: {
        canRunStoryCast: () => false,
        storyReadiness: () => ({ready: false}),
        undoStep: () => {},
        bible: async () => ({ok: true}),
        context: () => ({}),
      },
      commit: () => { commitCount += 1; },
      renderRefmods: () => {},
      renderCastChips: () => {},
    };

    page = new CastPage(editor);
    document.body.append(page.root);
    page.selectedId = 'e1';
    page.render();
    const host = page.root;

    // 1) Save to Library on selected entity e1
    const saveBtn = buttonNamed(host, 'Save to Library');
    assert.ok(saveBtn, 'Expected Save to Library button in Cast entity detail');
    saveBtn.click();
    await flushMicrotasks();

    const saveReq = requests.find((r) => r.url === '/h3c/cast-assets' && r.method === 'POST');
    assert.ok(saveReq, 'Expected POST /h3c/cast-assets');
    assert.equal(saveReq.body.entity_id, 'e1');
    assert.ok(page.note.includes('Saved') && page.note.includes('Detective Lin'));

    // 2) Open Import from Library picker
    const importBtn = buttonNamed(host, 'Import from Library');
    assert.ok(importBtn, 'Expected Import from Library button in Cast header');
    importBtn.click();
    await flushMicrotasks();

    // Verify both assets loaded and checkbox for Maya Chen is present
    const checkboxes = findAll(host, (el) => el.tagName === 'INPUT' && el.type === 'checkbox');
    assert.equal(checkboxes.length, 2, 'Expected 2 workspace Cast assets in import picker');

    // Select Maya Chen and click Import selected
    checkboxes[0].checked = true;
    checkboxes[0].dispatchEvent({type: 'change', bubbles: true});
    const confirmImportBtn = findAll(host, (n) => n.tagName === 'BUTTON' && /Import selected/.test(n.textContent))[0];
    assert.ok(confirmImportBtn, 'Expected Import selected button');
    confirmImportBtn.click();
    await flushMicrotasks();

    const importReq = requests.find((r) => r.url === '/h3c/cast-assets/import' && r.method === 'POST');
    assert.ok(importReq, 'Expected POST /h3c/cast-assets/import');
    assert.deepEqual(importReq.body.asset_ids, ['asset_maya']);

    assert.equal(timeline.bible.entities.length, 2);
    assert.equal(timeline.bible.entities[1].id, 'e2');
    assert.equal(page.selectedId, 'e2');
    assert.equal(timeline.pictures.some((p) => p.slot === 'image17'), true);
    assert.equal(timeline.voice_clips.some((v) => v.slot === 'audio4'), true);
    assert.equal(timeline.boxes[0].prompt, 'Keep this exact clip prompt untouched.');
    assert.ok(commitCount >= 1);
    assert.ok(page.note.includes('Imported') && page.note.includes('Maya Chen'));
  } finally {
    page?.root?.remove();
    globalThis.fetch = originalFetch;
  }
});

test('LibraryManager Cast Assets mode lists, filters, edits, imports, and deletes workspace assets', async () => {
  const originalFetch = globalThis.fetch;
  const requests = [];
  let assets = [
    {
      id: 'asset_maya',
      name: 'Maya Chen',
      kind: 'character',
      description: 'Red raincoat, brass compass.',
      voice: 'Warm mezzo.',
      tags: ['lead'],
      pictures: [{filename: 'pic_1.png', label: 'Hero'}],
      voice_clip: {filename: 'voice.wav', label: 'Voice'},
      updated_at: 1760000000,
    },
    {
      id: 'asset_diner',
      name: 'Neon Diner',
      kind: 'place',
      description: 'Turquoise vinyl booths.',
      voice: '',
      tags: ['night'],
      pictures: [],
      voice_clip: null,
      updated_at: 1760000000,
    },
  ];

  globalThis.fetch = async (url, init = {}) => {
    const method = init.method || 'GET';
    const body = init.body ? JSON.parse(init.body) : null;
    requests.push({url: String(url), method, body});

    if (String(url).startsWith('/h3c/cast-assets/') && method === 'PUT') {
      const id = decodeURIComponent(String(url).split('/').pop());
      const target = assets.find((a) => a.id === id);
      Object.assign(target, body);
      return jsonResponse({ok: true, asset: target});
    }
    if (String(url).startsWith('/h3c/cast-assets/') && method === 'DELETE') {
      const id = decodeURIComponent(String(url).split('/').pop());
      assets = assets.filter((a) => a.id !== id);
      return jsonResponse({ok: true, deleted: true, id});
    }
    if (String(url).startsWith('/h3c/cast-assets') && method === 'GET') {
      const parsed = new URL(String(url), 'http://localhost');
      const kind = parsed.searchParams.get('kind') || '';
      const q = (parsed.searchParams.get('q') || '').toLowerCase();
      const filtered = assets.filter((a) => {
        if (kind && a.kind !== kind) return false;
        if (q && !a.name.toLowerCase().includes(q) && !a.description.toLowerCase().includes(q)) return false;
        return true;
      });
      return jsonResponse({ok: true, assets: filtered, total: filtered.length});
    }
    throw new Error(`Unexpected fetch: ${method} ${url}`);
  };

  let mount = null;
  let mgr = null;
  try {
    const importedIds = [];
    mount = document.createElement('div');
    document.body.append(mount);
    mgr = new LibraryManager({
      mount,
      request: async () => ({
        ok: true,
        projects: [],
        folders: [],
        counts: {active: 0, pinned: 0, archived: 0, trash: 0, duplicates: 0, empty: 0, all: 0},
        total_disk_bytes: 0,
      }),
      getCurrentProjectId: () => 'p1',
      openProject: async () => {},
      createProject: async () => {},
      importCastAsset: async (asset) => { importedIds.push(asset.id); },
    });

    await mgr.open();
    const castTabBtn = buttonNamed(mgr.dialog, 'Cast Assets');
    assert.ok(castTabBtn, 'Expected Cast Assets tab button in LibraryManager');
    castTabBtn.click();
    await flushMicrotasks();

    assert.equal(mgr.mode, 'cast');
    assert.equal(mgr.castAssets.length, 2);

    // Filter by Places
    const placesBtn = mgr.castKindButtons.place;
    assert.ok(placesBtn, 'Expected Places kind filter pill');
    placesBtn.click();
    await flushMicrotasks();
    assert.equal(mgr.castAssets.length, 1);
    assert.equal(mgr.castAssets[0].id, 'asset_diner');

    // Back to All
    const allBtn = mgr.castKindButtons[''];
    allBtn.click();
    await flushMicrotasks();
    assert.equal(mgr.castAssets.length, 2);

    // Import Maya Chen via adapter callback
    const importBtn = buttonNamed(mgr.dialog, 'Import');
    assert.ok(importBtn, 'Expected Import button on cast asset row');
    importBtn.click();
    await flushMicrotasks();
    assert.deepEqual(importedIds, ['asset_maya']);

    // Inline Edit Maya Chen
    const editBtn = buttonNamed(mgr.dialog, 'Edit');
    assert.ok(editBtn, 'Expected Edit button on cast asset row');
    editBtn.click();
    const editor = mgr.dialog.querySelector('.h3cl-cast-editor');
    assert.ok(editor, 'Expected inline Cast asset editor');
    const nameInput = editor.querySelector('input[type="text"]');
    nameInput.value = 'Maya Chen (V2)';
    const saveChangesBtn = buttonNamed(editor, 'Save changes');
    saveChangesBtn.click();
    await flushMicrotasks();

    const putReq = requests.find((r) => r.method === 'PUT' && r.url === '/h3c/cast-assets/asset_maya');
    assert.ok(putReq, 'Expected PUT /h3c/cast-assets/asset_maya');
    assert.equal(putReq.body.name, 'Maya Chen (V2)');

    // Delete asset via confirm bar
    const deleteBtn = buttonNamed(mgr.dialog, 'Delete');
    assert.ok(deleteBtn, 'Expected Delete button on cast asset row');
    deleteBtn.click();
    const confirmDeleteBtn = buttonNamed(mgr.confirmBar, 'Delete asset');
    assert.ok(confirmDeleteBtn, 'Expected Delete asset confirmation button');
    confirmDeleteBtn.click();
    await flushMicrotasks();

    const delReq = requests.find((r) => r.method === 'DELETE' && r.url === '/h3c/cast-assets/asset_maya');
    assert.ok(delReq, 'Expected DELETE /h3c/cast-assets/asset_maya');
    assert.equal(mgr.castAssets.length, 1);
    assert.equal(mgr.castAssets[0].id, 'asset_diner');

    mgr.destroy();
    mgr = null;
  } finally {
    mgr?.destroy();
    mount?.remove();
    globalThis.fetch = originalFetch;
  }
});

test('LibraryManager Cast Assets mode uses valid aria-pressed, guards Projects shortcuts, and restores focus on Escape', async () => {
  const originalFetch = globalThis.fetch;
  let openedProjects = 0;
  globalThis.fetch = async (url) => {
    if (String(url).startsWith('/h3c/cast-assets')) {
      return jsonResponse({
        ok: true,
        assets: [
          {
            id: 'asset_maya',
            name: 'Maya Chen',
            kind: 'character',
            description: 'Red raincoat.',
            voice: '',
            tags: ['lead'],
            pictures: [],
            voice_clip: null,
            updated_at: 1760000000,
          },
        ],
        counts: {all: 1, character: 1, place: 0, prop: 0},
      });
    }
    throw new Error(`Unexpected fetch: ${url}`);
  };

  let mount = null;
  let mgr = null;
  try {
    mount = document.createElement('div');
    document.body.append(mount);
    mgr = new LibraryManager({
      mount,
      request: async () => ({
        ok: true,
        projects: [{id: 'p1', title: 'Hidden Project'}],
        folders: [{name: 'General', count: 1}],
        counts: {active: 1, pinned: 0, archived: 0, trash: 0, duplicates: 0, empty: 0, all: 1},
        total_disk_bytes: 0,
      }),
      openProject: async () => { openedProjects += 1; },
      createProject: async () => {},
    });

    await mgr.open();
    mgr.projects = [{id: 'p1', title: 'Hidden Project'}];
    buttonNamed(mgr.dialog, 'Cast Assets').click();
    await flushMicrotasks();

    // Kind filter pills use role="group" + aria-pressed (never invalid aria-selected on plain buttons)
    assert.equal(mgr.castFiltersEl.getAttribute('role'), 'group');
    assert.equal(mgr.castKindButtons[''].getAttribute('aria-pressed'), 'true');
    assert.equal(mgr.castKindButtons[''].getAttribute('aria-selected'), null);
    assert.equal(mgr.castKindButtons.character.getAttribute('aria-pressed'), 'false');

    // Pressing Enter or F2 in Cast Assets mode must NOT open or rename hidden projects
    mgr.dialog.dispatchEvent({
      type: 'keydown',
      key: 'Enter',
      target: mgr.searchInput,
      bubbles: true,
      preventDefault() {},
      stopPropagation() {},
    });
    mgr.dialog.dispatchEvent({
      type: 'keydown',
      key: 'F2',
      target: mgr.dialog,
      bubbles: true,
      preventDefault() {},
      stopPropagation() {},
    });
    assert.equal(openedProjects, 0, 'Enter in Cast Assets mode must not open hidden projects');
    assert.equal(mgr.renamingId, null, 'F2 in Cast Assets mode must not start renaming hidden projects');

    // Opening inline editor focuses nameInput; pressing Escape closes editor and restores focus to Edit button
    const editBtn = buttonNamed(mgr.dialog, 'Edit');
    editBtn.click();
    await flushMicrotasks();
    const editor = mgr.dialog.querySelector('.h3cl-cast-editor');
    assert.ok(editor);
    assert.equal(document.activeElement, editor.querySelector('input[type="text"]'));

    editor.dispatchEvent({
      type: 'keydown',
      key: 'Escape',
      target: editor.querySelector('input[type="text"]'),
      bubbles: true,
      preventDefault() {},
      stopPropagation() {},
    });
    assert.equal(mgr.editingCastAssetId, null);
    assert.equal(document.activeElement?.dataset?.action, 'edit-cast-asset');

    mgr.destroy();
    mgr = null;
  } finally {
    mgr?.destroy();
    mount?.remove();
    globalThis.fetch = originalFetch;
  }
});

test('Studio openLibrary wires LibraryManager importCastAsset to editor.cast.importSelectedAssets', async () => {
  const {Studio} = await import('../../web/h3c_studio.mjs');
  const importedCalls = [];
  const fakeStudio = Object.create(Studio.prototype);
  fakeStudio.root = document.createElement('div');
  document.body.append(fakeStudio.root);
  fakeStudio.host = {
    project: null,
    libraryRequest: async () => ({
      ok: true,
      projects: [],
      folders: [],
      counts: {active: 0, pinned: 0, archived: 0, trash: 0, duplicates: 0, empty: 0, all: 0},
    }),
    editor: {
      host: {projectAttached: false},
      cast: {
        note: '',
        async importSelectedAssets(ids) {
          importedCalls.push(ids);
          return true;
        },
      },
    },
  };

  try {
    fakeStudio.openLibrary();
    assert.ok(fakeStudio.libraryManager, 'Expected Studio.openLibrary to instantiate LibraryManager');
    await fakeStudio.libraryManager.adapter.importCastAsset({id: 'asset_maya', name: 'Maya'});
    assert.deepEqual(importedCalls, [['asset_maya']]);
  } finally {
    fakeStudio.libraryManager?.destroy();
    fakeStudio.root.remove();
  }
});

test('CastPage importPicker renders role="alert" error with Retry, disables while loading, restores focus on recovery, and respects importLoadSeq cancellation', async () => {
  const originalFetch = globalThis.fetch;
  let attempt = 0;
  let resolveSlowFetch = null;
  globalThis.fetch = async (url) => {
    if (String(url).startsWith('/h3c/cast-assets')) {
      attempt += 1;
      if (attempt === 1) {
        return jsonResponse({ok: false, error: 'Library service unavailable'}, {ok: false, status: 503});
      }
      if (attempt === 2) {
        return jsonResponse({
          ok: true,
          assets: [
            {
              id: 'asset_maya',
              name: 'Maya Chen',
              kind: 'character',
              description: 'Red raincoat.',
              pictures: [{filename: 'broken.png', label: 'Hero'}],
              voice_clip: null,
            },
          ],
        });
      }
      return new Promise((resolve) => { resolveSlowFetch = resolve; });
    }
    throw new Error(`Unexpected fetch: ${url}`);
  };

  let page = null;
  try {
    const timeline = {
      style: '',
      bible: {style: '', entities: []},
      pictures: [],
      voice_clips: [],
      boxes: [{id: 'b1', prompt: 'p1'}],
    };
    const editor = {
      state: timeline,
      readOnly: [],
      host: {
        canRunStoryCast: () => false,
        storyReadiness: () => ({ready: false}),
        undoStep: () => {},
        bible: async () => ({ok: true}),
        context: () => ({}),
      },
      commit: () => {},
      renderRefmods: () => {},
      renderCastChips: () => {},
    };

    page = new CastPage(editor);
    document.body.append(page.root);
    page.render();

    // 1. Open picker -> initial fetch fails -> renders role="alert" banner with Retry button
    const openPromise = page.openImportPicker();
    await openPromise;
    await flushMicrotasks();

    const alertEl = page.root.querySelector('[role="alert"]');
    assert.ok(alertEl, 'Expected inline error container with role="alert"');
    assert.equal(alertEl.classList.contains('h3cc-library-error'), true);
    assert.match(alertEl.textContent, /Library service unavailable/);

    const retryBtn = alertEl.querySelector('[data-key="cast-library-retry"]');
    assert.ok(retryBtn, 'Expected Retry button inside role="alert" container');
    assert.equal(retryBtn.textContent, 'Retry');
    assert.equal(retryBtn.disabled, false);

    // 2. Retry button is disabled if importLoading is true
    page.importLoading = true;
    page.render();
    const disabledRetry = page.root.querySelector('[data-key="cast-library-retry"]');
    assert.ok(disabledRetry);
    assert.equal(disabledRetry.disabled, true);
    page.importLoading = false;
    page.render();

    // 3. Click focused Retry -> calls loadImportAssets(), recovers asset list, and moves focus to search input
    const activeRetry = page.root.querySelector('[data-key="cast-library-retry"]');
    activeRetry.focus();
    assert.equal(document.activeElement, activeRetry);
    activeRetry.click();
    await flushMicrotasks();

    assert.equal(attempt, 2, 'Clicking Retry should invoke loadImportAssets()');
    assert.equal(page.importError, '');
    assert.equal(page.importAssets.length, 1);
    const searchInput = page.root.querySelector('[data-key="cast-library-search"]');
    assert.ok(searchInput);
    assert.equal(document.activeElement, searchInput, 'Focus should move to search input after retry recovery');

    // 4. Closing picker while a retry is in flight cancels it via importLoadSeq and does not steal focus
    page.importError = 'Transient error';
    page.render();
    const retryBtn2 = page.root.querySelector('[data-key="cast-library-retry"]');
    retryBtn2.focus();
    retryBtn2.click();
    assert.equal(attempt, 3);
    page.closeImportPicker({restoreFocus: true});
    const importTrigger = page.root.querySelector('[data-key="import-from-library"]');
    assert.equal(document.activeElement, importTrigger);

    resolveSlowFetch(jsonResponse({ok: true, assets: [{id: 'late', name: 'Late Asset', kind: 'prop', pictures: []}]}));
    await flushMicrotasks();
    assert.equal(page.importPickerOpen, false);
    assert.equal(document.activeElement, importTrigger, 'Cancelled in-flight retry must not steal focus');
  } finally {
    page?.root?.remove();
    globalThis.fetch = originalFetch;
  }
});

test('CastPage importPicker and LibraryManager Cast Assets swap broken thumbnail images to placeholder marks once', async () => {
  const originalFetch = globalThis.fetch;
  const assets = [
    {
      id: 'asset_broken',
      name: 'Broken Thumb Hero',
      kind: 'character',
      description: 'Has missing thumbnail image.',
      voice: '',
      tags: [],
      pictures: [{filename: 'missing.png', label: 'Missing'}],
      voice_clip: null,
      updated_at: 1760000000,
    },
    {
      id: 'asset_empty',
      name: 'No Picture Prop',
      kind: 'prop',
      description: 'Has no pictures.',
      voice: '',
      tags: [],
      pictures: [],
      voice_clip: null,
      updated_at: 1760000000,
    },
  ];
  globalThis.fetch = async (url) => {
    if (String(url).startsWith('/h3c/cast-assets')) {
      return jsonResponse({ok: true, assets, counts: {all: 2, character: 1, place: 0, prop: 1}});
    }
    throw new Error(`Unexpected fetch: ${url}`);
  };

  let page = null;
  let mount = null;
  let mgr = null;
  try {
    // 1. CastPage importPicker thumbnail fallback
    const editor = {
      state: {style: '', bible: {style: '', entities: []}, pictures: [], voice_clips: [], boxes: []},
      readOnly: [],
      host: {
        canRunStoryCast: () => false,
        storyReadiness: () => ({ready: false}),
        undoStep: () => {},
        bible: async () => ({ok: true}),
        context: () => ({}),
      },
      commit: () => {},
      renderRefmods: () => {},
      renderCastChips: () => {},
    };
    page = new CastPage(editor);
    document.body.append(page.root);
    await page.openImportPicker();
    await flushMicrotasks();

    // Asset without pictures renders aria-hidden="true" placeholder directly
    const emptyRow = page.root.querySelector('[data-asset-id="asset_empty"]');
    const emptyMark = emptyRow?.querySelector('.h3cc-mark');
    assert.ok(emptyMark && emptyMark.tagName === 'SPAN', 'Expected span.h3cc-mark for asset without pictures');
    assert.equal(emptyMark.getAttribute('aria-hidden'), 'true');

    const castImg = page.root.querySelector('.h3cc-library-thumb');
    assert.ok(castImg && castImg.tagName === 'IMG', 'Expected img.h3cc-library-thumb in CastPage picker');
    const castRow = castImg.parentNode;
    castImg.dispatchEvent({type: 'error', bubbles: false});
    assert.equal(page.root.querySelector('.h3cc-library-thumb'), null, 'Broken img should be replaced');
    const castMark = castRow.querySelector('.h3cc-mark');
    assert.ok(castMark && castMark.tagName === 'SPAN', 'Expected span.h3cc-mark fallback');
    assert.equal(castMark.textContent, '◇');
    assert.equal(castMark.getAttribute('aria-hidden'), 'true');
    const replacedCountAfterFirst = castRow.replaced;
    // Firing error again on detached img must be a no-op
    castImg.dispatchEvent({type: 'error', bubbles: false});
    assert.equal(castRow.replaced, replacedCountAfterFirst, 'Fallback listener must not loop on repeated error');

    // Toggling a checkbox re-renders the list without re-creating broken <img> elements
    const brokenCheckbox = page.root.querySelector('[data-key="cast-library-select:asset_broken"]');
    assert.ok(brokenCheckbox, 'Expected checkbox for asset_broken');
    brokenCheckbox.checked = true;
    brokenCheckbox.dispatchEvent({type: 'change', bubbles: true});
    assert.equal(page.root.querySelector('.h3cc-library-thumb'), null, 'Broken thumb URL must stay cached across checkbox toggle re-renders');
    const rerenderedMark = page.root.querySelector('[data-asset-id="asset_broken"]')?.querySelector('.h3cc-mark');
    assert.ok(rerenderedMark && rerenderedMark.tagName === 'SPAN');
    assert.equal(rerenderedMark.getAttribute('aria-hidden'), 'true');

    // Reloading assets clears failed thumbnail cache so the image is tried again
    await page.loadImportAssets();
    await flushMicrotasks();
    assert.equal(page.importFailedThumbs.size, 0, 'loadImportAssets should clear importFailedThumbs');
    assert.ok(page.root.querySelector('.h3cc-library-thumb'), 'Reloading should render img again');

    // Closing picker also clears failed thumbnail cache
    page.root.querySelector('.h3cc-library-thumb').dispatchEvent({type: 'error', bubbles: false});
    assert.equal(page.importFailedThumbs.size, 1);
    page.closeImportPicker();
    assert.equal(page.importFailedThumbs.size, 0, 'closeImportPicker should clear importFailedThumbs');

    // 2. LibraryManager Cast Assets thumbnail fallback
    mount = document.createElement('div');
    document.body.append(mount);
    mgr = new LibraryManager({
      mount,
      request: async () => ({
        ok: true,
        projects: [],
        folders: [],
        counts: {active: 0, pinned: 0, archived: 0, trash: 0, duplicates: 0, empty: 0, all: 0},
        total_disk_bytes: 0,
      }),
      getCurrentProjectId: () => 'p1',
      openProject: async () => {},
      createProject: async () => {},
    });
    await mgr.open();
    buttonNamed(mgr.dialog, 'Cast Assets').click();
    await flushMicrotasks();

    // Asset without pictures renders aria-hidden="true" placeholder directly
    const libEmptyRow = mgr.dialog.querySelector('[data-cast-asset-id="asset_empty"]');
    const libEmptyMark = libEmptyRow?.querySelector('.h3cl-cast-mark');
    assert.ok(libEmptyMark && libEmptyMark.tagName === 'SPAN', 'Expected span.h3cl-cast-mark for asset without pictures');
    assert.equal(libEmptyMark.getAttribute('aria-hidden'), 'true');

    const libImg = mgr.dialog.querySelector('.h3cl-cast-thumb');
    assert.ok(libImg && libImg.tagName === 'IMG', 'Expected img.h3cl-cast-thumb in LibraryManager Cast list');
    const libRowTop = libImg.parentNode;
    libImg.dispatchEvent({type: 'error', bubbles: false});
    assert.equal(mgr.dialog.querySelector('.h3cl-cast-thumb'), null, 'Broken LibraryManager img should be replaced');
    const libMark = libRowTop.querySelector('.h3cl-cast-mark');
    assert.ok(libMark && libMark.tagName === 'SPAN', 'Expected span.h3cl-cast-mark fallback');
    assert.equal(libMark.textContent, '◇');
    assert.equal(libMark.getAttribute('aria-hidden'), 'true');
    const libReplacedCount = libRowTop.replaced;
    libImg.dispatchEvent({type: 'error', bubbles: false});
    assert.equal(libRowTop.replaced, libReplacedCount, 'LibraryManager fallback listener must not loop on repeated error');

    mgr.destroy();
    mgr = null;
  } finally {
    mgr?.destroy();
    mount?.remove();
    page?.root?.remove();
    globalThis.fetch = originalFetch;
  }
});
