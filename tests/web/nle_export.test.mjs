import test from 'node:test';
import assert from 'node:assert/strict';
import {findAll, installDom} from './fake_dom.mjs';
import {
  NLE_EXPORT_URL,
  NLE_FORMATS,
  NleExportModal,
  STYLE_ID,
  buildNleExportPayload,
  summarizeTimelineForNle,
} from '../../web/h3c_nle_export.mjs';
import {Studio} from '../../web/h3c_studio.mjs';

function setupStudioDom() {
  installDom();
  const body = document.createElement('body');
  const docEl = document.createElement('html');
  document.body = body;
  document.documentElement = docEl;
  const proto = Object.getPrototypeOf(document.createElement('div'));
  proto.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100});
  proto.getClientRects ??= () => [proto.getBoundingClientRect()];
  proto.setCustomValidity ??= () => {};
  proto.checkValidity ??= () => true;
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', {get: () => ({valid: true})});
  proto.focus ??= function focus() { document.activeElement = this; };
  proto.blur ??= function blur() { if (document.activeElement === this) document.activeElement = null; };
  proto.matches ??= function matches(selector) {
    const tag = this.tagName?.toLowerCase() ?? '';
    return selector.split(',').some((raw) => {
      const s = raw.trim();
      if (!s) return false;
      if (s === tag) return true;
      if (s.startsWith('.') && this.classList?.contains(s.slice(1))) return true;
      return false;
    });
  };
  proto.closest ??= function closest(selector) {
    for (let cur = this; cur; cur = cur.parentNode) {
      if (cur.matches?.(selector)) return cur;
    }
    return null;
  };
  proto.querySelectorAll ??= function querySelectorAll(selector) {
    const parts = selector.split(',').map((p) => p.trim()).filter(Boolean);
    return findAll(this, (node) => node !== this && parts.some((p) => node.matches?.(p)));
  };
  proto.querySelector ??= function querySelector(selector) { return this.querySelectorAll(selector)[0] ?? null; };
  proto.showModal ??= function showModal() { this.open = true; };
  proto.close ??= function close() { this.open = false; };
  proto.scrollIntoView ??= () => {};
  const patchStyle = (node) => {
    node.style.setProperty = function setProperty(k, v) { this[k] = v; };
    node.style.removeProperty = function removeProperty(k) { delete this[k]; };
    return node;
  };
  patchStyle(body);
  patchStyle(docEl);
  const origCreate = document.createElement.bind(document);
  document.createElement = (tag) => patchStyle(origCreate(tag));
  const docListeners = new Map();
  document.addEventListener = (type, fn) => {
    if (!docListeners.has(type)) docListeners.set(type, []);
    docListeners.get(type).push(fn);
  };
  document.removeEventListener = (type, fn) => {
    docListeners.set(type, (docListeners.get(type) ?? []).filter((item) => item !== fn));
  };
  document.dispatchEvent = (event) => {
    for (const fn of [...(docListeners.get(event.type) ?? [])]) fn(event);
    return true;
  };
  document.querySelector = () => null;
  globalThis.window = globalThis;
  globalThis.addEventListener ??= () => {};
  globalThis.removeEventListener ??= () => {};
  globalThis.innerWidth = 1440;
  globalThis.innerHeight = 900;
  globalThis.matchMedia = () => ({matches: false, addEventListener() {}, removeEventListener() {}});
  globalThis.MutationObserver = class { observe() {} disconnect() {} };
  globalThis.localStorage = {getItem: () => null, setItem() {}};
  globalThis.getComputedStyle = () => ({getPropertyValue: () => '', paddingLeft: '0px', paddingRight: '0px'});
}

setupStudioDom();

function makeMockStudio({
  sequence = 'noir_cut',
  managedId = null,
  state = null,
} = {}) {
  const timelineState = state ?? {
    version: 1,
    requires: ['clip-edits-1', 'join-bridges-1', 'timeline-tracks-1'],
    tracks: [
      {id: 'v1', type: 'video', name: 'V1'},
      {id: 'v2', type: 'video', name: 'V2'},
    ],
    boxes: [
      {id: 'b1', track: 'v1', start: 0, frames: 72, exact: true, cut: true, trim_in: 12, trim_out: 60},
      {id: 'b2', track: 'v2', start: 24, frames: 48, exact: true, cut: true},
    ],
    bridges: [{before: 'b2', mode: 'insert', frames: 24}],
    markers: [{id: 'm1', frame: 12, label: 'Beat 1', color: '#4EA1F3'}],
    timed_text: {
      version: 1,
      enabled: true,
      cues: [{id: 'c1', start: 0, end: 1.5, text: 'Hello Resolve'}],
    },
  };
  const root = document.createElement('div');
  const host = {
    project: managedId ? {project: {id: managedId, sequence: `api_${managedId}`}} : null,
    editor: {state: timelineState},
    requestBody: () => ({
      name: sequence,
      timeline: JSON.stringify(timelineState),
      settings: {width: 1280, height: 720, context_frames: 39},
    }),
  };
  return {root, host, timelineState};
}

test('summarizeTimelineForNle and buildNleExportPayload handle native and managed projects accurately', () => {
  const {host, timelineState} = makeMockStudio();
  const stats = summarizeTimelineForNle(timelineState);
  assert.equal(stats.clips, 2);
  assert.equal(stats.bridges, 1);
  assert.equal(stats.videoTracks, 2);
  assert.equal(stats.markers, 1);
  assert.equal(stats.captions, 1);
  // max(0 + 48, 24 + 48) = 72 + 24 inserted bridge = 96f (4.0s)
  assert.equal(stats.frames, 96);
  assert.equal(stats.seconds, 4);

  const nativePayload = buildNleExportPayload(host, {format: 'otio', includeMedia: false, download: true});
  assert.equal(nativePayload.name, 'noir_cut');
  assert.equal(nativePayload.format, 'otio');
  assert.equal(nativePayload.include_media, false);
  assert.equal(nativePayload.download, true);

  const managed = makeMockStudio({managedId: 'uuid-99'});
  const managedPayload = buildNleExportPayload(managed.host, {format: 'zip', includeMedia: true, download: true});
  assert.deepEqual(managedPayload, {
    target: {kind: 'managed', id: 'uuid-99'},
    format: 'zip',
    include_media: true,
    download: true,
  });
});

test('NleExportModal opens, switches all 4 formats, downloads 1-click payload, isolates Escape, and handles HTTP errors', async () => {
  const studio = makeMockStudio();
  const fetchCalls = [];
  const downloads = [];

  const modal = new NleExportModal(studio, {
    fetchFn: async (url, init) => {
      const parsed = JSON.parse(init.body);
      fetchCalls.push({url, method: init.method, body: parsed});
      if (parsed.format === 'edl') {
        return {
          ok: false,
          status: 400,
          json: async () => ({ok: false, error: 'Simulated EDL export validation error'}),
        };
      }
      const ext = parsed.format === 'zip' ? '_nle_bundle.zip' : `.${parsed.format}`;
      return {
        ok: true,
        status: 200,
        headers: {
          get: (k) => (k.toLowerCase() === 'x-h3c-export-filename' ? `noir_cut${ext}` : null),
        },
        blob: async () => ({size: 512, type: 'application/octet-stream'}),
      };
    },
    onTriggerDownload: (item) => downloads.push(item),
  });

  assert.ok(document.getElementById(STYLE_ID), 'unique style sheet injected');
  assert.equal(NLE_FORMATS.length, 4);

  // Trigger open via header button click
  modal.button.click();
  assert.equal(modal.isOpen, true);
  assert.match(modal.summaryEl.textContent, /2 clips/);
  assert.match(modal.summaryEl.textContent, /2 video tracks/);
  assert.match(modal.summaryEl.textContent, /1 bridge/);
  assert.match(modal.summaryEl.textContent, /1 marker/);
  assert.match(modal.summaryEl.textContent, /1 caption/);
  assert.equal(modal.mediaRow.hidden, true, 'include_media row hidden for non-ZIP formats');
  assert.equal(modal.downloadBtn.textContent, 'Download .fcpxml');

  // 1-click download of default .fcpxml
  const fcpRes = await modal.downloadSelected();
  assert.equal(fcpRes.ok, true);
  assert.equal(fcpRes.filename, 'noir_cut.fcpxml');
  assert.equal(fetchCalls.at(-1).url, NLE_EXPORT_URL);
  assert.equal(fetchCalls.at(-1).body.format, 'fcpxml');
  assert.equal(downloads.at(-1).filename, 'noir_cut.fcpxml');

  // Switch to OpenTimelineIO (.otio) and download
  modal.optionButtons.get('otio').click();
  assert.equal(modal.selectedFormat, 'otio');
  assert.equal(modal.optionButtons.get('otio').getAttribute('aria-checked'), 'true');
  assert.equal(modal.optionButtons.get('fcpxml').getAttribute('aria-checked'), 'false');
  assert.equal(modal.downloadBtn.textContent, 'Download .otio');
  await modal.downloadSelected();
  assert.equal(downloads.at(-1).filename, 'noir_cut.otio');

  // Switch to Portable NLE Bundle (.zip) with include_media checked
  modal.optionButtons.get('zip').click();
  assert.equal(modal.mediaRow.hidden, false, 'include_media toggle revealed for ZIP bundle');
  modal.mediaCheckbox.checked = true;
  modal.mediaCheckbox.fire('change');
  await modal.downloadSelected();
  assert.equal(fetchCalls.at(-1).body.format, 'zip');
  assert.equal(fetchCalls.at(-1).body.include_media, true);
  assert.equal(downloads.at(-1).filename, 'noir_cut_nle_bundle.zip');

  // Switch to EDL and verify error banner renders cleanly without throwing
  modal.optionButtons.get('edl').click();
  const errRes = await modal.downloadSelected();
  assert.equal(errRes.ok, false);
  assert.equal(modal.statusEl.hidden, false);
  assert.equal(modal.statusEl.classList.contains('is-error'), true);
  assert.match(modal.statusEl.textContent, /Simulated EDL export validation error/);

  // Escape inside dialog stops propagation (never closes Studio underneath!) and closes dialog cleanly
  let bubbledToRoot = false;
  studio.root.addEventListener('keydown', () => { bubbledToRoot = true; });
  let prevented = false;
  modal.dialog.dispatchEvent({
    type: 'keydown',
    key: 'Escape',
    bubbles: true,
    preventDefault() { prevented = true; },
    stopPropagation() { this.bubbles = false; },
  });
  assert.equal(prevented, true);
  assert.equal(bubbledToRoot, false, 'Escape inside NLE modal must not bubble to Studio');
  assert.equal(modal.isOpen, false);
});

test('Studio mounts exportNleButton beside downloadVideo, isolates Studio.key/body Escape & shortcuts while open, and avoids disabled lock', async () => {
  const studio = new Studio();
  assert.ok(studio.exportNleButton, 'Studio exposes exportNleButton');
  assert.ok(studio.nleExport, 'Studio exposes NleExportModal controller');
  const barChildren = studio.bar.children;
  const paIdx = barChildren.indexOf(studio.projectActions);
  const nleIdx = barChildren.indexOf(studio.exportNleButton);
  assert.equal(studio.projectActions.children.at(-1), studio.downloadVideo);
  assert.ok(paIdx >= 0 && nleIdx === paIdx + 1, 'exportNleButton is mounted immediately beside projectActions/downloadVideo');
  assert.equal(studio.nleExport.dialog.tabIndex, -1, 'dialog is programmatically focusable');

  // Calling refreshSummary() while studio.host is null must NOT lock exportNleButton.disabled
  studio.host = null;
  studio.nleExport.refreshSummary();
  assert.equal(studio.exportNleButton.disabled, false, 'refreshSummary without host must not permanently disable exportNleButton');

  // Attach host and open NLE dialog via button click
  let undoCount = 0;
  studio.root.hidden = false;
  studio.host = {
    editor: {state: {version: 1, boxes: []}},
    history: {endGroup: () => {}},
    undo: () => { undoCount += 1; },
    requestBody: () => ({name: 'seq', timeline: '{}', settings: {}}),
  };
  studio.giveBack = () => {};
  studio.snapshot = () => ({});
  studio.exportNleButton.dispatchEvent({
    type: 'click',
    target: studio.exportNleButton,
    bubbles: true,
    button: 0,
    preventDefault() {},
    stopPropagation() {},
  });
  assert.equal(studio.nleExport.isOpen, true);

  // Clicking Download restores focus to downloadBtn when re-enabled instead of dropping to document.body
  studio.nleExport.fetchFn = async () => ({
    ok: true,
    status: 200,
    headers: {get: () => 'seq.fcpxml'},
    blob: async () => ({size: 64}),
  });
  studio.nleExport.onTriggerDownload = () => {};
  studio.nleExport.downloadBtn.focus();
  await studio.nleExport.downloadSelected();
  assert.equal(document.activeElement, studio.nleExport.downloadBtn, 'focus restored to downloadBtn after download completes');

  // Even when focus/target drops to document.body, document capture-phase keydown (shortcuts & Escape) must NOT yank root focus or close Studio!
  document.activeElement = document.body;
  let ctrlZStopped = false;
  document.dispatchEvent({
    type: 'keydown',
    key: 'z',
    ctrlKey: true,
    altKey: false,
    shiftKey: false,
    metaKey: false,
    target: document.body,
    preventDefault() {},
    stopPropagation() { ctrlZStopped = true; },
  });
  assert.equal(ctrlZStopped, true);
  assert.notEqual(document.activeElement, studio.root, 'document keydown capture must not yank focus onto studio.root while NLE modal is open');
  assert.equal(undoCount, 0, 'Ctrl+Z must not undo Studio history behind open NLE modal');
  assert.equal(studio.nleExport.isOpen, true);

  let escPrevented = false;
  let escStopped = false;
  document.dispatchEvent({
    type: 'keydown',
    key: 'Escape',
    target: document.body,
    preventDefault() { escPrevented = true; },
    stopPropagation() { escStopped = true; },
  });
  assert.equal(escPrevented, true);
  assert.equal(escStopped, true);
  assert.equal(studio.nleExport.isOpen, false, 'document Escape closes NLE modal');
  assert.equal(studio.root.hidden, false, 'Studio workspace must remain open underneath');

  // Native <dialog> cancel event also closes cleanly without closing Studio
  studio.nleExport.open();
  assert.equal(studio.nleExport.isOpen, true);
  let cancelPrevented = false;
  studio.nleExport.dialog.dispatchEvent({
    type: 'cancel',
    bubbles: false,
    preventDefault() { cancelPrevented = true; },
  });
  assert.equal(cancelPrevented, true);
  assert.equal(studio.nleExport.isOpen, false);
  assert.equal(studio.root.hidden, false);

  // Finally, Studio.close() closes an open NLE dialog cleanly
  studio.nleExport.open();
  assert.equal(studio.nleExport.isOpen, true);
  studio.close();
  assert.equal(studio.nleExport.isOpen, false);
});
