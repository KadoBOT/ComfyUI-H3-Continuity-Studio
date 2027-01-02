import test from 'node:test';
import assert from 'node:assert/strict';
import {registerHooks} from 'node:module';
import {findAll, installDom} from './fake_dom.mjs';
import {Studio} from '../../web/h3c_studio.mjs';
import {idleWatch} from '../../web/h3c_render_watch.mjs';

const comfyMock = globalThis.__h3cExportDialogComfyMock = {
  fetchCalls: [],
  fetchHandler: null,
  reset() {
    this.fetchCalls = [];
    this.fetchHandler = null;
  },
};

registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier.endsWith('/scripts/app.js')) return {shortCircuit: true, url: 'h3c-export-mock://app.js'};
    if (specifier.endsWith('/scripts/api.js')) return {shortCircuit: true, url: 'h3c-export-mock://api.js'};
    return nextResolve(specifier, context);
  },
  load(url, context, nextLoad) {
    if (url === 'h3c-export-mock://app.js') {
      return {
        shortCircuit: true,
        format: 'module',
        source: `
          export const app = {
            rootGraph: null,
            graph: null,
            canvas: { pause_rendering: false, setDirty() {} },
            ui: { settings: { getSettingValue() { return true; }, setSettingValue() {} } },
            registerExtension() {},
            graphToPrompt: async () => ({output: {}, workflow: {nodes: []}}),
          };
        `,
      };
    }
    if (url === 'h3c-export-mock://api.js') {
      return {
        shortCircuit: true,
        format: 'module',
        source: `
          const m = globalThis.__h3cExportDialogComfyMock;
          export const api = {
            clientId: 'export-test-client',
            apiURL(path) { return path; },
            addEventListener() {},
            removeEventListener() {},
            async fetchApi(url, options = {}) {
              m.fetchCalls.push({url, options});
              if (m.fetchHandler) return m.fetchHandler(url, options);
              return { ok: true, status: 200, statusText: 'OK', text: async () => '{"ok":true}', json: async () => ({ok: true}) };
            },
          };
        `,
      };
    }
    return nextLoad(url, context);
  },
});

installDom();
globalThis.matchMedia ??= () => ({matches: false, addEventListener() {}, removeEventListener() {}});
globalThis.MutationObserver ??= class { observe() {} disconnect() {} };
globalThis.innerWidth ??= 1280;
globalThis.innerHeight ??= 800;
globalThis.window ??= {addEventListener() {}, removeEventListener() {}, matchMedia: globalThis.matchMedia, innerWidth: 1280, innerHeight: 800};
document.addEventListener ??= () => {};
document.removeEventListener ??= () => {};
const baseCreateElement = document.createElement;
document.createElement = tag => {
  const node = baseCreateElement(tag);
  node.style.setProperty ??= (k, v) => { node.style[k] = v; };
  node.style.removeProperty ??= (k) => { delete node.style[k]; };
  node.focus ??= () => { document.activeElement = node; };
  node.matches = selector => selector.startsWith('.') ? node.classList.contains(selector.slice(1)) : tag === selector;
  node.querySelectorAll = selector => findAll(node, child => child !== node && Boolean(child.matches?.(selector)));
  node.querySelector = selector => node.querySelectorAll(selector)[0] ?? null;
  return node;
};

function makeExportStudio(status, overrides = {}) {
  const studio = Object.create(Studio.prototype);
  for (const name of [
    'screen', 'badge', 'hint', 'fullButton', 'exportMasterButton', 'exportDialogButton', 'exportInterchangeButton',
    'takeButton', 'switchButton', 'fullLinks', 'takeLinks', 'takeOpen', 'takeDownload',
    'pinButton', 'pinMenu', 'pinNote', 'soundtrackNote', 'exportStatus', 'exportProgress', 'exportMessage',
  ]) {
    studio[name] = document.createElement('div');
  }
  studio.root = document.createElement('div');
  studio.root.hidden = false;
  studio.mobileMedia = {matches: false};
  studio.view = null;
  studio.sequencePlayer = null;
  studio.pendingFullPlay = false;
  studio.pendingRegion = null;

  const calls = {buildVideo: [], exportStems: [], exportInterchange: []};
  const editor = {
    selected: 0,
    state: {version: 1, boxes: [{id: 'a', frames: 24}, {id: 'b', frames: 24}]},
    status,
    playheadFrame: null,
    setPlayhead(f) { this.playheadFrame = f; },
    host: {projectAttached: false},
    box() { return this.state.boxes[this.selected]; },
    statusOf(box) { return {status: 'done', video: {file: {filename: `${box.id}.mp4`}}}; },
    fullLink: Object.assign(document.createElement('a'), {hidden: false}),
    fullDownloadLink: Object.assign(document.createElement('a'), {hidden: false}),
    partialVideo: null,
    previewVideo: null,
    cast: {pinTargets: () => []},
  };
  studio.host = {
    editor,
    runningBox: () => null,
    viewUrl: file => `/view/${file.filename}`,
    buildVideo: (quality, options) => {
      calls.buildVideo.push({quality, options});
      return Promise.resolve(overrides.buildResult ?? {
        ok: true,
        delivery_video: {
          building: false,
          file: {filename: 'demo_prores_422_hq_mov.mov', subfolder: 'h3_sequences/demo', type: 'output'},
          stems: [{role: 'mix', file: 'demo_stem_mix.wav', view: {filename: 'demo_stem_mix.wav'}}],
        },
      });
    },
    exportStems: (options) => {
      calls.exportStems.push(options);
      return Promise.resolve({
        ok: true,
        format: options.stem_format,
        stems: [
          {role: 'generated', file: 'demo_stem_generated.wav', view: {filename: 'demo_stem_generated.wav'}},
          {role: 'mix', file: 'demo_stem_mix.wav', view: {filename: 'demo_stem_mix.wav'}},
        ],
      });
    },
    exportInterchange: (options) => {
      calls.exportInterchange.push(options);
      const ext = options.format === 'edl' ? '.edl' : '.fcpxml';
      const filename = `demo_timeline${ext}`;
      return Promise.resolve(overrides.interchangeResult ?? {
        ok: true,
        format: options.format,
        version: options.format === 'edl' ? 'CMX 3600' : '1.11',
        filename,
        extension: ext,
        clips: 3,
        tracks: 2,
        transitions: 1,
        view: {filename, subfolder: 'h3_sequences/demo', type: 'output'},
      });
    },
  };
  return {studio, editor, calls};
}

test('Studio Export dialog button shows even when default master MP4 is ready', () => {
  const {studio} = makeExportStudio({
    ok: true,
    full_video: {filename: 'seq_full.mp4'},
    video_export: {mode: 'full', can_build: true, boxes: 2, total: 2, ready: true, quality: 'master', master_ready: true, needs_master: false, building: false, error: ''},
  });
  studio.refreshPlayer(idleWatch());
  assert.equal(studio.exportMasterButton.hidden, true);
  assert.equal(studio.exportDialogButton.hidden, false);
  assert.equal(studio.exportDialogButton.disabled, false);
});

test('Studio Export dialog handles probe_capabilities() list shape, disables CRF for ProRes, and triggers delivery and stem exports', async () => {
  const {studio, calls} = makeExportStudio({
    ok: true,
    delivery_capabilities: {
      profiles: [
        {id: 'h264_mp4', label: 'H.264 MP4', container: 'mp4', video_codec: 'H.264', audio_format: 'aac', default_crf: 16, extension: '.mp4', available: true},
        {id: 'hevc_mp4', label: 'HEVC MP4', container: 'mp4', video_codec: 'HEVC', audio_format: 'aac', default_crf: 18, extension: '.mp4', available: true},
        {id: 'prores_422_hq_mov', label: 'ProRes 422 HQ MOV', container: 'mov', video_codec: 'ProRes 422 HQ', audio_format: 'pcm_s24le', default_crf: null, extension: '.mov', available: true},
      ],
      video_codecs: {
        'H.264': {id: 'H.264', encoder: 'libx264', supports_crf: true, default_crf: 16, available: true},
        'HEVC': {id: 'HEVC', encoder: 'libx265', supports_crf: true, default_crf: 18, available: true},
        'ProRes 422 HQ': {id: 'ProRes 422 HQ', encoder: 'prores_ks', supports_crf: false, default_crf: null, available: true},
      },
    },
  });

  const dialog = studio.openExportDialog();
  assert.ok(dialog);

  const byField = name => findAll(dialog, n => n.getAttribute?.('data-export-field') === name)[0];
  const profileSel = byField('profile');
  const containerSel = byField('container');
  const codecSel = byField('video_codec');
  const crfInput = byField('crf');
  const audioFmtSel = byField('audio_format');
  const routingSel = byField('audio_routing');
  const genGain = byField('generated_gain_db');
  const stGain = byField('soundtrack_gain_db');
  const stemsCb = byField('export_stems');
  const stemFmt = byField('stem_format');

  // Option values must be profile IDs (not numeric array indices '0', '1', ...)
  const profileOptionValues = findAll(profileSel, n => n.tagName === 'OPTION').map(o => o.value);
  assert.deepEqual(profileOptionValues, ['h264_mp4', 'hevc_mp4', 'prores_422_hq_mov']);
  assert.equal(profileSel.value, 'h264_mp4');
  assert.equal(codecSel.value, 'H.264');
  assert.equal(crfInput.value, '16');
  assert.equal(crfInput.disabled, false);

  // Switch preset to HEVC MP4 and verify default_crf updates
  profileSel.value = 'hevc_mp4';
  profileSel.dispatchEvent({type: 'change'});
  assert.equal(codecSel.value, 'HEVC');
  assert.equal(crfInput.value, '18');
  assert.equal(crfInput.disabled, false);

  // Switch preset to ProRes 422 HQ MOV
  profileSel.value = 'prores_422_hq_mov';
  profileSel.dispatchEvent({type: 'change'});
  assert.equal(containerSel.value, 'mov');
  assert.equal(codecSel.value, 'ProRes 422 HQ');
  assert.equal(audioFmtSel.value, 'pcm_s24le');
  assert.equal(crfInput.disabled, true);

  // Configure audio mix + sidecar stems
  routingSel.value = 'mix';
  genGain.value = '-3';
  stGain.value = '-1.5';
  stemsCb.checked = true;
  stemFmt.value = 'wav';

  const click = (btn) => btn.dispatchEvent({type: 'click', preventDefault() {}, stopPropagation() {}});

  // Click Export video
  const exportVideoBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export video')[0];
  click(exportVideoBtn);
  await new Promise(r => setTimeout(r, 0));
  assert.equal(calls.buildVideo.length, 1);
  assert.equal(calls.buildVideo[0].quality, 'master');
  assert.equal(calls.buildVideo[0].options.profile, 'prores_422_hq_mov');
  assert.equal(calls.buildVideo[0].options.container, 'mov');
  assert.equal(calls.buildVideo[0].options.video_codec, 'ProRes 422 HQ');
  assert.equal(calls.buildVideo[0].options.audio_routing, 'mix');
  assert.equal(calls.buildVideo[0].options.generated_gain_db, -3);
  assert.equal(calls.buildVideo[0].options.soundtrack_gain_db, -1.5);
  assert.equal(calls.buildVideo[0].options.export_stems, true);

  // Click Export stems only
  const exportStemsBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export stems only')[0];
  click(exportStemsBtn);
  await new Promise(r => setTimeout(r, 0));
  assert.equal(calls.exportStems.length, 1);
  assert.equal(calls.exportStems[0].stem_format, 'wav');
  assert.equal(calls.exportStems[0].audio_routing, 'mix');

  studio.closeExportDialog();
  assert.equal(studio.exportDialog, null);
});

test('Studio Export dialog also supports legacy map-shaped profiles with crf field', () => {
  const {studio} = makeExportStudio({
    ok: true,
    delivery_capabilities: {
      profiles: {
        h264_mp4: {label: 'H.264 MP4', container: 'mp4', video_codec: 'h264', audio_format: 'aac', crf: 20, available: true},
        prores_422_hq_mov: {label: 'ProRes 422 HQ MOV', container: 'mov', video_codec: 'prores_422_hq', audio_format: 'pcm_s24le', crf: null, available: true},
      },
      video_codecs: {
        h264: {label: 'H.264', supports_crf: true, available: true},
        prores_422_hq: {label: 'ProRes 422 HQ', supports_crf: false, available: true},
      },
    },
  });

  const dialog = studio.openExportDialog();
  const byField = name => findAll(dialog, n => n.getAttribute?.('data-export-field') === name)[0];
  const profileSel = byField('profile');
  const codecSel = byField('video_codec');
  const crfInput = byField('crf');

  assert.equal(profileSel.value, 'h264_mp4');
  assert.equal(crfInput.value, '20');
  assert.equal(crfInput.disabled, false);

  profileSel.value = 'prores_422_hq_mov';
  profileSel.dispatchEvent({type: 'change'});
  assert.equal(codecSel.value, 'prores_422_hq');
  assert.equal(crfInput.disabled, true);

  studio.closeExportDialog();
});

test('Studio Export dialog locks buttons during background delivery encode and syncs completion and errors from refreshPlayer', async () => {
  let resolveBuild;
  const {studio, editor} = makeExportStudio({ok: true});
  studio.host.buildVideo = () => new Promise((resolve) => { resolveBuild = resolve; });

  const dialog = studio.openExportDialog();
  const click = (btn) => btn.dispatchEvent({type: 'click', preventDefault() {}, stopPropagation() {}});
  const exportVideoBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export video')[0];
  const exportStemsBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export stems only')[0];
  const statusLine = findAll(dialog, n => n.getAttribute?.('role') === 'status')[0];
  const resultsBox = findAll(dialog, n => n.classList?.contains('h3cx-export-results'))[0];

  // Clicking Export video immediately locks only the Video Delivery button while leaving other tabs unlocked
  click(exportVideoBtn);
  assert.equal(exportVideoBtn.disabled, true);
  assert.equal(exportStemsBtn.disabled, false);
  assert.equal(exportVideoBtn.getAttribute('aria-busy'), 'true');
  assert.equal(exportStemsBtn.getAttribute('aria-busy'), 'false');
  assert.match(statusLine.textContent, /Starting delivery export/);

  // Server responds with background building: true -> Video Delivery remains locked while Audio Stems stays unlocked
  resolveBuild({ok: true, delivery_video: {building: true}});
  await new Promise(r => setTimeout(r, 0));
  assert.equal(exportVideoBtn.disabled, true);
  assert.equal(exportStemsBtn.disabled, false);
  assert.match(statusLine.textContent, /Encoding delivery video in background/);

  // Status poll completes -> refreshPlayer syncs links and unlocks both buttons
  editor.status = {
    ok: true,
    delivery_video: {
      building: false,
      file: {filename: 'demo_prores_422_hq_mov.mov', subfolder: 'h3_sequences/demo', type: 'output'},
      stems: [{role: 'mix', file: 'demo_stem_mix.wav', view: {filename: 'demo_stem_mix.wav'}}],
    },
  };
  studio.refreshPlayer(idleWatch());
  assert.equal(exportVideoBtn.disabled, false);
  assert.equal(exportStemsBtn.disabled, false);
  assert.match(statusLine.textContent, /Delivery export ready/);
  const links = findAll(resultsBox, n => n.tagName === 'A');
  assert.equal(links.length, 2);
  assert.match(links[0].textContent, /demo_prores_422_hq_mov\.mov/);
  assert.match(links[1].textContent, /demo_stem_mix\.wav/);

  // Closing and reopening preserves cached download links
  studio.closeExportDialog();
  assert.equal(studio.exportDialog, null);
  const reopened = studio.openExportDialog();
  const reopenedLinks = findAll(reopened, n => n.tagName === 'A');
  assert.equal(reopenedLinks.length, 2);
  assert.match(reopenedLinks[0].textContent, /demo_prores_422_hq_mov\.mov/);

  // Backend encode error surfaces in status region and keeps buttons enabled for retry
  editor.status = {ok: true, delivery_video: {building: false, error: 'ffmpeg exited with code 1'}};
  studio.refreshPlayer(idleWatch());
  const reopenedStatus = findAll(reopened, n => n.getAttribute?.('role') === 'status')[0];
  const reopenedVideoBtn = findAll(reopened, n => n.tagName === 'BUTTON' && n.textContent === 'Export video')[0];
  const reopenedStemsBtn = findAll(reopened, n => n.tagName === 'BUTTON' && n.textContent === 'Export stems only')[0];
  assert.match(reopenedStatus.textContent, /ffmpeg exited with code 1/);
  assert.equal(reopenedVideoBtn.disabled, false);
  assert.equal(reopenedStemsBtn.disabled, false);

  // Escape key closes the dialog cleanly
  reopened.dispatchEvent({type: 'keydown', key: 'Escape', preventDefault() {}, stopPropagation() {}});
  assert.equal(studio.exportDialog, null);
});

test('Studio Export dialog catches rejected buildVideo and exportStems promises and restores controls', async () => {
  const {studio} = makeExportStudio({ok: true});
  studio.host.buildVideo = () => Promise.reject(new Error('Network offline'));
  studio.host.exportStems = () => Promise.reject(new Error('Disk full'));

  const dialog = studio.openExportDialog();
  const click = (btn) => btn.dispatchEvent({type: 'click', preventDefault() {}, stopPropagation() {}});
  const exportVideoBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export video')[0];
  const exportStemsBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export stems only')[0];
  const statusLine = findAll(dialog, n => n.getAttribute?.('role') === 'status')[0];

  click(exportVideoBtn);
  await new Promise(r => setTimeout(r, 0));
  assert.match(statusLine.textContent, /Network offline/);
  assert.equal(exportVideoBtn.disabled, false);
  assert.equal(exportStemsBtn.disabled, false);

  click(exportStemsBtn);
  await new Promise(r => setTimeout(r, 0));
  assert.match(statusLine.textContent, /Disk full/);
  assert.equal(exportVideoBtn.disabled, false);
  assert.equal(exportStemsBtn.disabled, false);

  studio.closeExportDialog();
});

test('Player toolbar consolidates export actions into a single Export menu trigger before and after master_ready', () => {
  const {studio, editor} = makeExportStudio({
    ok: true,
    video_export: {mode: 'full', can_build: true, boxes: 2, total: 2, ready: false, quality: null, master_ready: false, needs_master: true, building: false, error: ''},
  });
  studio.continuousExportButton = document.createElement('button');
  studio.exportMenuWrap = document.createElement('div');
  studio.exportMenuButton = document.createElement('button');
  studio.exportMenu = document.createElement('div');
  studio.exportMenu.hidden = true;
  studio.exportMenu.append(studio.exportMasterButton, studio.continuousExportButton, studio.exportDialogButton);
  studio.exportMenuWrap.append(studio.exportMenuButton, studio.exportMenu);

  // Before master_ready: single Export trigger visible, all 3 menu items available inside menu
  studio.refreshPlayer(idleWatch());
  assert.equal(studio.exportMenuWrap.hidden, false);
  assert.equal(studio.exportMenuButton.hidden, false);
  assert.equal(studio.exportMenuButton.textContent, 'Export ▾');
  assert.equal(studio.exportMenuButton.getAttribute('aria-busy'), 'false');
  assert.equal(studio.exportMasterButton.hidden, false);
  assert.equal(studio.continuousExportButton.hidden, false);
  assert.equal(studio.exportDialogButton.hidden, false);

  // After master_ready: single Export trigger remains visible, Export master hidden inside menu
  editor.status = {
    ok: true,
    full_video: {filename: 'seq_full.mp4'},
    video_export: {mode: 'full', can_build: true, boxes: 2, total: 2, ready: true, quality: 'master', master_ready: true, needs_master: false, building: false, error: ''},
    delivery_video: {building: true},
  };
  studio.refreshPlayer(idleWatch());
  assert.equal(studio.exportMenuWrap.hidden, false);
  assert.equal(studio.exportMenuButton.hidden, false);
  assert.equal(studio.exportMenuButton.textContent, 'Exporting… ▾');
  assert.equal(studio.exportMenuButton.getAttribute('aria-busy'), 'true');
  assert.equal(studio.exportMasterButton.hidden, true);
  assert.equal(studio.continuousExportButton.hidden, false);
  assert.equal(studio.exportDialogButton.hidden, false);

  // Toggle open and close menu
  studio.toggleExportMenu();
  assert.equal(studio.exportMenu.hidden, false);
  assert.equal(studio.exportMenuButton.getAttribute('aria-expanded'), 'true');
  studio.closeExportMenu();
  assert.equal(studio.exportMenu.hidden, true);
  assert.equal(studio.exportMenuButton.getAttribute('aria-expanded'), 'false');
});

test('Studio Export dialog parses interchange_formats capabilities, disables include_stems for EDL, and submits exportInterchange', async () => {
  const {studio, editor, calls} = makeExportStudio({
    ok: true,
    delivery_video: {
      building: false,
      file: {filename: 'existing_delivery.mp4', subfolder: 'h3_sequences/demo', type: 'output'},
    },
    delivery_capabilities: {
      interchange_formats: [
        {id: 'fcpxml', label: 'Final Cut Pro XML (FCPXML 1.11)', extension: '.fcpxml', version: '1.11', available: true},
        {id: 'edl', label: 'CMX 3600 EDL', extension: '.edl', version: 'CMX 3600', available: true},
      ],
    },
  });

  const dialog = studio.openExportDialog();
  const byField = name => findAll(dialog, n => n.getAttribute?.('data-export-field') === name)[0];
  const formatSel = byField('format');
  const pathModeSel = byField('media_path_mode');
  const startTcInput = byField('start_tc_frames');
  const includeStemsCb = byField('include_stems');
  const routingSel = byField('audio_routing');
  const stemFmtSel = byField('stem_format');
  const genGain = byField('generated_gain_db');
  const stGain = byField('soundtrack_gain_db');

  const formatValues = findAll(formatSel, n => n.tagName === 'OPTION').map(o => o.value);
  assert.deepEqual(formatValues, ['fcpxml', 'edl', 'otio', 'zip']);
  assert.equal(formatSel.value, 'fcpxml');
  assert.equal(pathModeSel.value, 'absolute');
  assert.equal(startTcInput.value, '0');
  assert.equal(includeStemsCb.disabled, false);

  // Configure FCPXML with stems and custom timecode
  pathModeSel.value = 'relative';
  startTcInput.value = '86400';
  includeStemsCb.checked = true;
  routingSel.value = 'mix';
  stemFmtSel.value = 'flac';
  genGain.value = '-2';
  stGain.value = '1.5';

  const click = (btn) => btn.dispatchEvent({type: 'click', preventDefault() {}, stopPropagation() {}});
  const exportInterchangeBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export FCPXML / EDL')[0];
  const statusLine = findAll(dialog, n => n.getAttribute?.('role') === 'status')[0];
  const resultsBox = findAll(dialog, n => n.classList?.contains('h3cx-export-results'))[0];

  click(exportInterchangeBtn);
  await new Promise(r => setTimeout(r, 0));

  assert.equal(calls.exportInterchange.length, 1);
  assert.deepEqual(calls.exportInterchange[0], {
    format: 'fcpxml',
    media_path_mode: 'relative',
    include_stems: true,
    start_tc_frames: 86400,
    stem_format: 'flac',
    audio_routing: 'mix',
    generated_gain_db: -2,
    soundtrack_gain_db: 1.5,
    loudness_preset: 'off',
  });
  assert.match(statusLine.textContent, /FCPXML/);
  assert.match(statusLine.textContent, /3 clips/);
  assert.match(statusLine.textContent, /2 tracks/);
  const fcpxmlLinks = findAll(resultsBox, n => n.tagName === 'A');
  assert.equal(fcpxmlLinks.length, 1);
  assert.equal(fcpxmlLinks[0].download, 'demo_timeline.fcpxml');
  assert.equal(fcpxmlLinks[0].href, '/view/demo_timeline.fcpxml');

  // Background status poll must preserve interchange result rather than overwriting with delivery_video
  editor.status = {
    ...editor.status,
    delivery_video: {
      building: false,
      file: {filename: 'other_delivery.mp4', subfolder: 'h3_sequences/demo', type: 'output'},
    },
  };
  studio.refreshPlayer(idleWatch());
  assert.match(statusLine.textContent, /FCPXML/);
  assert.equal(findAll(resultsBox, n => n.tagName === 'A')[0].download, 'demo_timeline.fcpxml');

  // Switching to EDL disables include_stems and submits include_stems: false
  formatSel.value = 'edl';
  formatSel.dispatchEvent({type: 'change'});
  assert.equal(includeStemsCb.disabled, true);

  click(exportInterchangeBtn);
  await new Promise(r => setTimeout(r, 0));
  assert.equal(calls.exportInterchange.length, 2);
  assert.deepEqual(calls.exportInterchange[1], {
    format: 'edl',
    media_path_mode: 'relative',
    include_stems: false,
    start_tc_frames: 86400,
  });
  assert.match(statusLine.textContent, /EDL/);
  const edlLinks = findAll(resultsBox, n => n.tagName === 'A');
  assert.equal(edlLinks.length, 1);
  assert.equal(edlLinks[0].download, 'demo_timeline.edl');

  // Switching back to FCPXML re-enables include_stems
  formatSel.value = 'fcpxml';
  formatSel.dispatchEvent({type: 'change'});
  assert.equal(includeStemsCb.disabled, false);

  studio.closeExportDialog();
});

test('Studio Export dialog falls back to static interchange defaults, disables unavailable formats, and surfaces errors without locking', async () => {
  // Missing delivery_capabilities falls back to static fcpxml + edl + otio + zip defaults
  const fallback = makeExportStudio({ok: true});
  const fallbackDialog = fallback.studio.openExportDialog();
  const fallbackFormatSel = findAll(fallbackDialog, n => n.getAttribute?.('data-export-field') === 'format')[0];
  assert.deepEqual(
    findAll(fallbackFormatSel, n => n.tagName === 'OPTION').map(o => o.value),
    ['fcpxml', 'edl', 'otio', 'zip'],
  );
  fallback.studio.closeExportDialog();

  // Unavailable format is marked disabled and first available format is selected
  const partial = makeExportStudio({
    ok: true,
    delivery_capabilities: {
      interchange_formats: [
        {id: 'fcpxml', label: 'Final Cut Pro XML (FCPXML 1.11)', available: false},
        {id: 'edl', label: 'CMX 3600 EDL', available: true},
      ],
    },
  });
  const partialDialog = partial.studio.openExportDialog();
  const partialFormatSel = findAll(partialDialog, n => n.getAttribute?.('data-export-field') === 'format')[0];
  const opts = findAll(partialFormatSel, n => n.tagName === 'OPTION');
  assert.equal(opts[0].disabled, true);
  assert.match(opts[0].textContent, /\(unavailable\)/);
  assert.equal(partialFormatSel.value, 'edl');
  const partialIncludeStems = findAll(partialDialog, n => n.getAttribute?.('data-export-field') === 'include_stems')[0];
  assert.equal(partialIncludeStems.disabled, true);
  partial.studio.closeExportDialog();

  // Backend error and rejected promise surface in statusLine without locking buttons
  const errCase = makeExportStudio(
    {ok: true},
    {interchangeResult: {ok: false, error: 'Stem export failed: no rendered audio'}},
  );
  const errDialog = errCase.studio.openExportDialog();
  const click = (btn) => btn.dispatchEvent({type: 'click', preventDefault() {}, stopPropagation() {}});
  const exportInterchangeBtn = findAll(errDialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export FCPXML / EDL')[0];
  const exportVideoBtn = findAll(errDialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export video')[0];
  const statusLine = findAll(errDialog, n => n.getAttribute?.('role') === 'status')[0];

  click(exportInterchangeBtn);
  await new Promise(r => setTimeout(r, 0));
  assert.match(statusLine.textContent, /Stem export failed: no rendered audio/);
  assert.equal(statusLine.classList.contains('is-error'), true);
  assert.equal(exportInterchangeBtn.disabled, false);
  assert.equal(exportVideoBtn.disabled, false);

  errCase.studio.host.exportInterchange = () => Promise.reject(new Error('Interchange network error'));
  click(exportInterchangeBtn);
  await new Promise(r => setTimeout(r, 0));
  assert.match(statusLine.textContent, /Interchange network error/);
  assert.equal(exportInterchangeBtn.disabled, false);

  errCase.studio.host.exportInterchange = () => Promise.resolve({ok: false, error: 'HTTP 500'});
  click(exportInterchangeBtn);
  await new Promise(r => setTimeout(r, 0));
  assert.doesNotMatch(statusLine.textContent, /^HTTP 500$/);
  assert.match(statusLine.textContent, /ComfyUI/i);
  assert.equal(exportInterchangeBtn.disabled, false);

  errCase.studio.host.exportInterchange = () => Promise.reject(new TypeError('Failed to fetch'));
  click(exportInterchangeBtn);
  await new Promise(r => setTimeout(r, 0));
  assert.match(statusLine.textContent, /Could not reach the ComfyUI server/i);
  assert.equal(exportInterchangeBtn.disabled, false);
  errCase.studio.closeExportDialog();
});

test('Studio Export menu includes Export FCPXML / EDL item, supports arrow navigation, focuses interchange section, and hides on attached projects', () => {
  const {studio, editor} = makeExportStudio({
    ok: true,
    video_export: {mode: 'full', can_build: true, boxes: 2, total: 2, ready: false, quality: null, master_ready: false, needs_master: true, building: false, error: ''},
  });
  studio.continuousExportButton = document.createElement('button');
  studio.exportMenuWrap = document.createElement('div');
  studio.exportMenuButton = document.createElement('button');
  studio.exportMenu = document.createElement('div');
  studio.exportMenu.hidden = true;
  studio.exportInterchangeButton = document.createElement('button');
  studio.exportMenu.append(
    studio.exportMasterButton,
    studio.continuousExportButton,
    studio.exportDialogButton,
    studio.exportInterchangeButton,
  );
  studio.exportMenuWrap.append(studio.exportMenuButton, studio.exportMenu);

  // Clicking exportInterchangeButton closes menu and opens Export dialog focused on interchange format select
  const real = new Studio();
  real.host = studio.host;
  real.root.hidden = false;
  real.refreshPlayer(idleWatch());
  assert.equal(real.exportInterchangeButton.hidden, false);
  assert.equal(real.exportInterchangeButton.disabled, false);
  assert.equal(real.exportInterchangeButton.textContent, 'Export FCPXML / EDL…');

  // ArrowDown / ArrowUp cycles through all 5 visible menu items including exportInterchangeButton and exportSubtitlesButton
  real.openExportMenu();
  assert.equal(document.activeElement, real.exportMasterButton);
  const key = (k) => real.exportMenu.dispatchEvent({type: 'keydown', key: k, preventDefault() {}, stopPropagation() {}});
  key('ArrowDown');
  assert.equal(document.activeElement, real.continuousExportButton);
  key('ArrowDown');
  assert.equal(document.activeElement, real.exportDialogButton);
  key('ArrowDown');
  assert.equal(document.activeElement, real.exportInterchangeButton);
  key('ArrowDown');
  assert.equal(document.activeElement, real.exportSubtitlesButton);
  key('ArrowDown');
  assert.equal(document.activeElement, real.exportMasterButton);
  key('ArrowUp');
  assert.equal(document.activeElement, real.exportSubtitlesButton);
  key('ArrowUp');
  assert.equal(document.activeElement, real.exportInterchangeButton);

  // Clicking exportInterchangeButton closes menu and opens Export dialog focused on the interchange format select
  real.exportInterchangeButton.dispatchEvent({type: 'click', preventDefault() {}, stopPropagation() {}});
  assert.equal(real.exportMenu.hidden, true);
  assert.ok(real.exportDialog);
  const formatSel = findAll(real.exportDialog, n => n.getAttribute?.('data-export-field') === 'format')[0];
  assert.equal(document.activeElement, formatSel);
  real.closeExportDialog();

  // Attached API project hides exportInterchangeButton and rejects openExportDialog
  editor.host.projectAttached = true;
  real.refreshPlayer(idleWatch());
  assert.equal(real.exportInterchangeButton.hidden, true);
  assert.equal(real.exportInterchangeButton.disabled, true);
  assert.equal(real.exportMenuWrap.hidden, true);
  assert.equal(real.openExportDialog({focusSection: 'interchange'}), null);
});

test('Studio Export dialog disables Marked In/Out range when no valid range is marked and omits range bounds', async () => {
  const {studio, calls} = makeExportStudio({ok: true});
  const dialog = studio.openExportDialog();
  const byField = name => findAll(dialog, n => n.getAttribute?.('data-export-field') === name)[0];
  const scopeSel = byField('export_scope');
  assert.ok(scopeSel);
  assert.equal(scopeSel.value, 'full');
  const opts = findAll(scopeSel, n => n.tagName === 'OPTION');
  assert.deepEqual(opts.map(o => o.value), ['full', 'range']);
  assert.equal(opts[0].disabled, false);
  assert.equal(opts[1].disabled, true);
  assert.match(opts[1].textContent, /mark I\/O first/i);

  const exportVideoBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export video')[0];
  exportVideoBtn.dispatchEvent({type: 'click', preventDefault() {}, stopPropagation() {}});
  await new Promise(r => setTimeout(r, 0));
  assert.equal(calls.buildVideo.length, 1);
  assert.equal('in_frame' in calls.buildVideo[0].options, false);
  assert.equal('out_frame' in calls.buildVideo[0].options, false);
  studio.closeExportDialog();
});

test('Studio Export dialog enables Marked In/Out range from editor rangeIn/rangeOut and sends in_frame/out_frame', async () => {
  const {studio, editor, calls} = makeExportStudio({ok: true});
  editor.rangeIn = 12;
  editor.rangeOut = 36;
  const dialog = studio.openExportDialog();
  const byField = name => findAll(dialog, n => n.getAttribute?.('data-export-field') === name)[0];
  const scopeSel = byField('export_scope');
  assert.ok(scopeSel);
  const opts = findAll(scopeSel, n => n.tagName === 'OPTION');
  assert.equal(opts[1].disabled, false);
  assert.match(opts[1].textContent, /f12–f36/);
  assert.match(opts[1].textContent, /24f/);
  assert.equal(scopeSel.dataset.rangeIn, '12');
  assert.equal(scopeSel.dataset.rangeOut, '36');

  // Switch to marked range and click Export video
  scopeSel.value = 'range';
  scopeSel.dispatchEvent({type: 'change'});
  const exportVideoBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export video')[0];
  exportVideoBtn.dispatchEvent({type: 'click', preventDefault() {}, stopPropagation() {}});
  await new Promise(r => setTimeout(r, 0));
  assert.equal(calls.buildVideo.length, 1);
  assert.equal(calls.buildVideo[0].quality, 'master');
  assert.equal(calls.buildVideo[0].options.in_frame, 12);
  assert.equal(calls.buildVideo[0].options.out_frame, 36);
  studio.closeExportDialog();
});

test('Studio Export dialog renders 4 WAI-ARIA tabs with keyboard switching, pinned footer, scope notes, and single contextual primary button', () => {
  const {studio} = makeExportStudio({ok: true});
  const dialog = studio.openExportDialog();

  // Single accessible name via aria-labelledby (no redundant aria-label)
  assert.equal(dialog.getAttribute('aria-labelledby'), 'h3cx-export-modal-title');
  assert.equal(dialog.getAttribute('aria-label'), null);
  const heading = findAll(dialog, n => n.id === 'h3cx-export-modal-title')[0];
  assert.equal(heading.textContent, 'Export');

  // Pinned footer is a direct child of dialog (outside scrollable .h3cx-export-body)
  const body = findAll(dialog, n => n.classList?.contains('h3cx-export-body'))[0];
  const foot = findAll(dialog, n => n.classList?.contains('h3cx-export-foot'))[0];
  assert.ok(body);
  assert.ok(foot);
  assert.equal(foot.parentNode, dialog);
  assert.equal(findAll(body, n => n === foot).length, 0);

  // 4 WAI-ARIA tabs and panels
  const tablist = findAll(dialog, n => n.getAttribute?.('role') === 'tablist')[0];
  assert.ok(tablist);
  const tabs = findAll(tablist, n => n.getAttribute?.('role') === 'tab');
  assert.deepEqual(tabs.map(t => t.textContent), ['Video Delivery', 'Audio Stems', 'NLE Interchange', 'Subtitles']);
  const panels = findAll(dialog, n => n.getAttribute?.('role') === 'tabpanel');
  assert.equal(panels.length, 4);
  for (let i = 0; i < 4; i++) {
    assert.equal(tabs[i].getAttribute('aria-controls'), panels[i].id);
    assert.equal(panels[i].getAttribute('aria-labelledby'), tabs[i].id);
  }

  // Export scope lives only in Video Delivery; other tabs show scope notes
  assert.equal(findAll(panels[0], n => n.getAttribute?.('data-export-field') === 'export_scope').length, 1);
  assert.equal(findAll(panels[1], n => n.getAttribute?.('data-export-field') === 'export_scope').length, 0);
  assert.equal(findAll(panels[2], n => n.getAttribute?.('data-export-field') === 'export_scope').length, 0);
  assert.equal(findAll(panels[3], n => n.getAttribute?.('data-export-field') === 'export_scope').length, 0);
  assert.match(findAll(panels[1], n => n.classList?.contains('h3cx-export-scope-note'))[0].textContent, /full timeline/i);
  assert.match(findAll(panels[2], n => n.classList?.contains('h3cx-export-scope-note'))[0].textContent, /full timeline/i);
  assert.match(findAll(panels[3], n => n.classList?.contains('h3cx-export-scope-note'))[0].textContent, /Active export scope: Full timeline\./);

  // Contextual primary button visibility per tab
  const visibleFooterButtons = () => findAll(foot, n => n.tagName === 'BUTTON' && !n.hidden).map(b => b.textContent);
  assert.equal(tabs[0].getAttribute('aria-selected'), 'true');
  assert.equal(panels[0].hidden, false);
  assert.equal(panels[1].hidden, true);
  assert.equal(panels[2].hidden, true);
  assert.equal(panels[3].hidden, true);
  assert.deepEqual(visibleFooterButtons(), ['Close', 'Export video']);

  // ArrowRight switches from Video Delivery -> Audio Stems -> NLE Interchange -> Subtitles
  tabs[0].dispatchEvent({type: 'keydown', key: 'ArrowRight', preventDefault() {}, stopPropagation() {}});
  assert.equal(tabs[1].getAttribute('aria-selected'), 'true');
  assert.equal(panels[0].hidden, true);
  assert.equal(panels[1].hidden, false);
  assert.equal(panels[2].hidden, true);
  assert.equal(panels[3].hidden, true);
  assert.deepEqual(visibleFooterButtons(), ['Close', 'Export stems only']);

  tabs[1].dispatchEvent({type: 'keydown', key: 'ArrowRight', preventDefault() {}, stopPropagation() {}});
  assert.equal(tabs[2].getAttribute('aria-selected'), 'true');
  assert.equal(panels[0].hidden, true);
  assert.equal(panels[1].hidden, true);
  assert.equal(panels[2].hidden, false);
  assert.equal(panels[3].hidden, true);
  assert.deepEqual(visibleFooterButtons(), ['Close', 'Export FCPXML / EDL']);

  tabs[2].dispatchEvent({type: 'keydown', key: 'ArrowRight', preventDefault() {}, stopPropagation() {}});
  assert.equal(tabs[3].getAttribute('aria-selected'), 'true');
  assert.equal(panels[0].hidden, true);
  assert.equal(panels[1].hidden, true);
  assert.equal(panels[2].hidden, true);
  assert.equal(panels[3].hidden, false);
  assert.deepEqual(visibleFooterButtons(), ['Close', 'Export SRT / VTT']);

  // ArrowLeft switches back to NLE Interchange
  tabs[3].dispatchEvent({type: 'keydown', key: 'ArrowLeft', preventDefault() {}, stopPropagation() {}});
  assert.equal(tabs[2].getAttribute('aria-selected'), 'true');
  assert.deepEqual(visibleFooterButtons(), ['Close', 'Export FCPXML / EDL']);

  studio.closeExportDialog();
});

test('Studio Export dialog pre-selects marked range with timeline fps and warns/disables export for unrendered clips', async () => {
  const {studio, editor, calls} = makeExportStudio({ok: true});
  editor.fps = 30;
  editor.state = {
    version: 1,
    boxes: [
      {id: 'clip1', frames: 30},
      {id: 'clip2', frames: 60},
      {id: 'clip3', frames: 30},
    ],
  };
  let clip2Rendered = false;
  editor.statusOf = (box) => {
    if (box.id === 'clip2' && !clip2Rendered) return {status: 'empty'};
    return {status: 'done', video: {file: {filename: `${box.id}.mp4`}}};
  };
  editor.rangeIn = 30;
  editor.rangeOut = 90;

  const dialog = studio.openExportDialog();
  const byField = name => findAll(dialog, n => n.getAttribute?.('data-export-field') === name)[0];
  const scopeSel = byField('export_scope');
  const warning = findAll(dialog, n => n.getAttribute?.('data-export-warning') === 'unrendered-range')[0];
  const exportVideoBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export video')[0];
  const statusLine = findAll(dialog, n => n.getAttribute?.('role') === 'status')[0];

  // Pre-selected to marked range, focused on scopeSelect, and formatted with 30 fps (60f = 2.00s at 30 fps)
  assert.equal(scopeSel.value, 'range');
  assert.equal(document.activeElement, scopeSel);
  const opts = findAll(scopeSel, n => n.tagName === 'OPTION');
  assert.match(opts[1].textContent, /f30–f90/);
  assert.match(opts[1].textContent, /60f · 2\.00s at 30 fps/);

  // Inline warning names Clip 2 without suggesting Full timeline, and disables Export video
  assert.equal(warning.hidden, false);
  assert.equal(warning.getAttribute('role'), 'alert');
  assert.match(warning.textContent, /Clip 2/);
  assert.doesNotMatch(warning.textContent, /Full timeline/i);
  assert.equal(exportVideoBtn.disabled, true);
  assert.match(statusLine.textContent, /Clip 2/);
  assert.doesNotMatch(statusLine.textContent, /Full timeline/i);

  // Clicking disabled Export video does not submit
  exportVideoBtn.dispatchEvent({type: 'click', preventDefault() {}, stopPropagation() {}});
  await new Promise(r => setTimeout(r, 0));
  assert.equal(calls.buildVideo.length, 0);

  // Switching to Full timeline still blocks master export because Clip 2 is unrendered
  scopeSel.value = 'full';
  scopeSel.dispatchEvent({type: 'change'});
  assert.equal(warning.hidden, false);
  assert.match(warning.textContent, /Clip 2/);
  assert.equal(exportVideoBtn.disabled, true);

  // Switching back to range keeps warning until clip 2 finishes rendering
  scopeSel.value = 'range';
  scopeSel.dispatchEvent({type: 'change'});
  assert.equal(warning.hidden, false);
  assert.equal(exportVideoBtn.disabled, true);

  // Once clip 2 renders and status refreshes, warning hides and Export video enables
  clip2Rendered = true;
  studio.refreshPlayer(idleWatch());
  assert.equal(warning.hidden, true);
  assert.equal(exportVideoBtn.disabled, false);

  studio.closeExportDialog();
});

test('Studio Export dialog does not block when status is unloaded and distinguishes missing media vs video.file rendered clips', () => {
  const {studio, editor} = makeExportStudio(null);
  editor.state = {
    version: 1,
    boxes: [
      {id: 'clip1', frames: 24, imported: true},
      {id: 'clip2', frames: 24, imported: true},
    ],
  };
  editor.statusOf = () => undefined;
  editor.rangeIn = 0;
  editor.rangeOut = 48;

  const dialog = studio.openExportDialog();
  const warning = findAll(dialog, n => n.getAttribute?.('data-export-warning') === 'unrendered-range')[0];
  const exportVideoBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export video')[0];
  const statusLine = findAll(dialog, n => n.getAttribute?.('role') === 'status')[0];

  // Unloaded status must not block export and shows non-blocking waiting hint
  assert.equal(warning.hidden, true);
  assert.equal(exportVideoBtn.disabled, false);
  assert.match(statusLine.textContent, /Waiting for timeline status/i);

  // Once status loads: clip1 has video.file (rendered), clip2 is missing media
  editor.status = {ok: true};
  editor.statusOf = (box) => (
    box.id === 'clip1'
      ? {video: {file: {filename: 'clip1.mp4'}}}
      : {status: 'missing'}
  );
  studio.refreshPlayer(idleWatch());
  assert.equal(warning.hidden, false);
  assert.equal(exportVideoBtn.disabled, true);
  assert.match(warning.textContent, /Clip 2.*missing media/i);
  assert.doesNotMatch(warning.textContent, /Clip 1/);
  assert.doesNotMatch(warning.textContent, /not rendered yet/i);

  studio.closeExportDialog();
});

test('Studio Export dialog uses output-frame coordinates for rendered legacy insert/edit bridges and ignores unrendered ones', () => {
  const {studio, editor} = makeExportStudio({ok: true});
  editor.state = {
    version: 1,
    boxes: [
      {id: 'clip1', frames: 30, imported: true},
      {id: 'clip2', frames: 30, imported: true},
    ],
    bridges: [
      {before: 'clip2', frames: 20, mode: 'insert'},
    ],
  };
  editor.statusOf = (box) => (
    box.id === 'clip1'
      ? {status: 'done', video: {file: {filename: 'clip1.mp4'}}}
      : {status: 'pending'}
  );

  // 1) Rendered legacy insert bridge: output spans clip1 [0,30), bridge [30,50), clip2 [50,80); totalOutputFrames = 80
  editor.bridgeStatusOf = (id) => (
    id === 'clip2'
      ? {box: 'clip2', status: 'done', edge_stale: false, video: {file: {filename: 'bridge_clip2.mp4'}}}
      : null
  );

  // Range [0, 40) only touches clip1 + rendered insert bridge (not clip2) -> NOT blocked
  editor.rangeIn = 0;
  editor.rangeOut = 40;
  let dialog = studio.openExportDialog();
  let scopeSel = findAll(dialog, n => n.getAttribute?.('data-export-field') === 'export_scope')[0];
  let fullOpt = findAll(scopeSel, n => n.tagName === 'OPTION')[0];
  let warning = findAll(dialog, n => n.getAttribute?.('data-export-warning') === 'unrendered-range')[0];
  let exportVideoBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export video')[0];
  assert.match(fullOpt.textContent, /f0–f80, 80f/);
  assert.equal(warning.hidden, true);
  assert.equal(exportVideoBtn.disabled, false);
  studio.closeExportDialog();

  // Range [55, 75) overlaps clip2 [50, 80) -> blocked naming Clip 2
  editor.rangeIn = 55;
  editor.rangeOut = 75;
  dialog = studio.openExportDialog();
  warning = findAll(dialog, n => n.getAttribute?.('data-export-warning') === 'unrendered-range')[0];
  exportVideoBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export video')[0];
  assert.equal(warning.hidden, false);
  assert.equal(exportVideoBtn.disabled, true);
  assert.match(warning.textContent, /Clip 2/);
  studio.closeExportDialog();

  // Out-of-bounds range [50, 90) exceeds 80 output frames -> blocked with bounds warning
  editor.rangeIn = 50;
  editor.rangeOut = 90;
  dialog = studio.openExportDialog();
  warning = findAll(dialog, n => n.getAttribute?.('data-export-warning') === 'unrendered-range')[0];
  exportVideoBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export video')[0];
  assert.equal(warning.hidden, false);
  assert.equal(exportVideoBtn.disabled, true);
  assert.match(warning.textContent, /exceeds timeline length \(80 frames\)/i);
  studio.closeExportDialog();

  // 2) Unrendered (pending or edge_stale) legacy insert bridge: ignored, so totalOutputFrames = 60
  editor.bridgeStatusOf = (id) => (
    id === 'clip2'
      ? {box: 'clip2', status: 'pending'}
      : null
  );
  // Range [0, 40) now overlaps clip2 [30, 60) -> blocked naming Clip 2, and full timeline is 60f
  editor.rangeIn = 0;
  editor.rangeOut = 40;
  dialog = studio.openExportDialog();
  scopeSel = findAll(dialog, n => n.getAttribute?.('data-export-field') === 'export_scope')[0];
  fullOpt = findAll(scopeSel, n => n.tagName === 'OPTION')[0];
  warning = findAll(dialog, n => n.getAttribute?.('data-export-warning') === 'unrendered-range')[0];
  exportVideoBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export video')[0];
  assert.match(fullOpt.textContent, /f0–f60, 60f/);
  assert.equal(warning.hidden, false);
  assert.equal(exportVideoBtn.disabled, true);
  assert.match(warning.textContent, /Clip 2/);
  studio.closeExportDialog();

  // Range [0, 70) exceeds unrendered-bridge timeline length (60 frames) -> blocked with bounds warning
  editor.rangeIn = 0;
  editor.rangeOut = 70;
  dialog = studio.openExportDialog();
  warning = findAll(dialog, n => n.getAttribute?.('data-export-warning') === 'unrendered-range')[0];
  exportVideoBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export video')[0];
  assert.equal(warning.hidden, false);
  assert.equal(exportVideoBtn.disabled, true);
  assert.match(warning.textContent, /exceeds timeline length \(60 frames\)/i);
  studio.closeExportDialog();

  // 3) Legacy edit bridge: unrendered edit bridge does NOT expand [cut - left, cut + right), rendered one DOES
  editor.state = {
    version: 1,
    boxes: [
      {id: 'clip1', frames: 30, imported: true},
      {id: 'clip2', frames: 30, imported: true},
    ],
    bridges: [
      {before: 'clip2', mode: 'edit', left: 10, right: 10},
    ],
  };
  editor.rangeIn = 20;
  editor.rangeOut = 28;

  // Unrendered edit bridge: [20, 28) is purely in rendered clip1 -> NOT blocked
  editor.bridgeStatusOf = () => ({box: 'clip2', status: 'pending'});
  dialog = studio.openExportDialog();
  warning = findAll(dialog, n => n.getAttribute?.('data-export-warning') === 'unrendered-range')[0];
  exportVideoBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export video')[0];
  assert.equal(warning.hidden, true);
  assert.equal(exportVideoBtn.disabled, false);

  // Rendered edit bridge via syncExportDialog statusOverride (also verifies statusOverride.boxes resolution):
  // Bridge becomes rendered -> [20, 28) overlaps [cut-10, cut+10) = [20, 40) -> pulls in unrendered clip2
  studio.syncExportDialog({
    ok: true,
    boxes: [
      {id: 'clip1', status: 'done', video: {file: {filename: 'clip1.mp4'}}},
      {id: 'clip2', status: 'pending'},
    ],
    bridges: [
      {box: 'clip2', status: 'done', edge_stale: false, video: {file: {filename: 'edit_bridge.mp4'}}},
    ],
  });
  assert.equal(warning.hidden, false);
  assert.equal(exportVideoBtn.disabled, true);
  assert.match(warning.textContent, /Clip 2/);

  // And when statusOverride.boxes marks clip2 as done (even while editor.statusOf still says pending), unblocks!
  studio.syncExportDialog({
    ok: true,
    boxes: [
      {id: 'clip1', status: 'done', video: {file: {filename: 'clip1.mp4'}}},
      {id: 'clip2', status: 'done', video: {file: {filename: 'clip2.mp4'}}},
    ],
    bridges: [
      {box: 'clip2', status: 'done', edge_stale: false, video: {file: {filename: 'edit_bridge.mp4'}}},
    ],
  });
  assert.equal(warning.hidden, true);
  assert.equal(exportVideoBtn.disabled, false);
  studio.closeExportDialog();
});

test('Studio Export dialog ignores occluded lower-track clips in multi-track ranges', () => {
  const {studio, editor} = makeExportStudio({ok: true});
  editor.state = {
    version: 1,
    tracks: [
      {id: 'v1', type: 'video', name: 'V1'},
      {id: 'v2', type: 'video', name: 'V2'},
    ],
    boxes: [
      {id: 'low', track: 'v1', start: 0, frames: 60, imported: true},
      {id: 'high', track: 'v2', start: 0, frames: 48, imported: true},
    ],
  };
  editor.statusOf = (box) => (
    box.id === 'high'
      ? {status: 'done', video: {file: {filename: 'high.mp4'}}}
      : {status: 'pending'}
  );

  // Range [0, 48): lower-track clip is completely occluded by rendered upper-track clip -> NOT blocked
  editor.rangeIn = 0;
  editor.rangeOut = 48;
  let dialog = studio.openExportDialog();
  let warning = findAll(dialog, n => n.getAttribute?.('data-export-warning') === 'unrendered-range')[0];
  let exportVideoBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export video')[0];
  assert.equal(warning.hidden, true);
  assert.equal(exportVideoBtn.disabled, false);
  studio.closeExportDialog();

  // Range [0, 60): lower-track clip is exposed on [48, 60) -> blocked naming Clip 1
  editor.rangeIn = 0;
  editor.rangeOut = 60;
  dialog = studio.openExportDialog();
  warning = findAll(dialog, n => n.getAttribute?.('data-export-warning') === 'unrendered-range')[0];
  exportVideoBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export video')[0];
  assert.equal(warning.hidden, false);
  assert.equal(exportVideoBtn.disabled, true);
  assert.match(warning.textContent, /Clip 1/);
  studio.closeExportDialog();
});

test('Studio Export dialog opening NLE Interchange keeps Interchange footer clean, hydrates Video Delivery tab, and updates progress aria-label per export type', async () => {
  const {studio, editor} = makeExportStudio({
    ok: true,
    delivery_video: {
      building: false,
      file: {filename: 'stale_delivery.mp4', subfolder: 'h3_sequences/demo', type: 'output'},
    },
  });

  const dialog = studio.openExportDialog({focusSection: 'interchange'});
  const tabs = findAll(dialog, n => n.getAttribute?.('role') === 'tab');
  const panels = findAll(dialog, n => n.getAttribute?.('role') === 'tabpanel');
  const formatSel = findAll(dialog, n => n.getAttribute?.('data-export-field') === 'format')[0];
  const statusLine = findAll(dialog, n => n.getAttribute?.('role') === 'status')[0];
  const resultsBox = findAll(dialog, n => n.classList?.contains('h3cx-export-results'))[0];
  const progressEl = findAll(dialog, n => n.tagName === 'PROGRESS')[0];
  const stemsNote = findAll(panels[1], n => n.classList?.contains('h3cx-export-scope-note'))[0];

  // Cross-tab audio settings helper copy is clear on Audio Stems tab
  assert.match(stemsNote.textContent, /Video Delivery/i);
  assert.match(stemsNote.textContent, /FCPXML/i);

  // Interchange opens clean with zero stale MP4 links
  assert.equal(tabs[2].getAttribute('aria-selected'), 'true');
  assert.equal(panels[2].hidden, false);
  assert.equal(panels[0].hidden, true);
  assert.equal(document.activeElement, formatSel);
  assert.equal(statusLine.textContent, '');
  assert.equal(findAll(resultsBox, n => n.tagName === 'A').length, 0);

  // Switching to Video Delivery immediately shows the hydrated delivery link without waiting for a poll
  const click = (btn) => btn.dispatchEvent({type: 'click', preventDefault() {}, stopPropagation() {}});
  click(tabs[0]);
  assert.match(statusLine.textContent, /Delivery export ready/i);
  assert.equal(findAll(resultsBox, n => n.tagName === 'A')[0].download, 'stale_delivery.mp4');

  // After running an interchange export, a subsequent delivery_video poll still updates Video Delivery tab
  click(tabs[2]);
  const exportInterchangeBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export FCPXML / EDL')[0];
  click(exportInterchangeBtn);
  assert.equal(progressEl.getAttribute('aria-label'), 'Exporting NLE timeline interchange');
  await new Promise(r => setTimeout(r, 0));

  editor.status = {
    ok: true,
    delivery_video: {
      building: false,
      file: {filename: 'fresh_delivery.mp4', subfolder: 'h3_sequences/demo', type: 'output'},
    },
  };
  studio.refreshPlayer(idleWatch());
  // Interchange tab keeps its own result
  assert.match(statusLine.textContent, /FCPXML/);
  // Video Delivery tab receives the updated delivery result
  click(tabs[0]);
  assert.equal(findAll(resultsBox, n => n.tagName === 'A')[0].download, 'fresh_delivery.mp4');

  // Audio Stems export updates progress aria-label
  click(tabs[1]);
  const exportStemsBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export stems only')[0];
  click(exportStemsBtn);
  assert.equal(progressEl.getAttribute('aria-label'), 'Exporting lossless audio stems');
  await new Promise(r => setTimeout(r, 0));

  studio.closeExportDialog();
});

test('Studio Export dialog warns and disables Export SRT / VTT when no cues exist, and exports subtitles with range and burn-in when cues exist', async () => {
  // 1. No cues => disabled Export SRT / VTT and warning note
  const emptyCase = makeExportStudio({ok: true, subtitle_cues: {dialogue: 0, timed_text: 0, total: 0}});
  const emptyDialog = emptyCase.studio.openExportDialog({focusSection: 'subtitles'});
  const emptySubBtn = findAll(emptyDialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export SRT / VTT')[0];
  const emptyNote = findAll(emptyDialog, n => n.getAttribute?.('data-export-subtitle-note') !== null)[0];
  assert.ok(emptySubBtn);
  assert.equal(emptySubBtn.disabled, true);
  assert.match(emptyNote.textContent, /No dialogue or timed text cues/i);
  emptyCase.studio.closeExportDialog();

  // 2. Cues present => standalone VTT export with In/Out range and speaker labels
  const subtitleCalls = [];
  const {studio, editor, calls} = makeExportStudio({
    ok: true,
    subtitle_cues: {dialogue: 2, timed_text: 1, total: 3},
    delivery_capabilities: {
      subtitle_formats: [
        {id: 'srt', label: 'SubRip (.srt)', extension: '.srt', available: true},
        {id: 'vtt', label: 'WebVTT (.vtt)', extension: '.vtt', available: true},
      ],
    },
  });
  editor.state = {version: 1, boxes: [{id: 'a', frames: 48}, {id: 'b', frames: 48}]};
  editor.rangeIn = 24;
  editor.rangeOut = 72;
  studio.host.exportSubtitles = async (opts) => {
    subtitleCalls.push(opts);
    return {
      ok: true,
      format: opts.format,
      cues: 2,
      filename: `demo.${opts.format}`,
      view: {filename: `demo.${opts.format}`, subfolder: 'h3_sequences/demo', type: 'output'},
    };
  };
  const dialog = studio.openExportDialog({focusSection: 'subtitles'});
  const byField = name => findAll(dialog, n => n.getAttribute?.('data-export-field') === name)[0];
  const fmtSel = byField('subtitle_format');
  const srcSel = byField('subtitle_source');
  const spkCb = byField('subtitle_include_speakers');
  const sidecarCb = byField('export_subtitles');
  const burnInCb = byField('burn_in_captions');
  const scopeSel = byField('export_scope');
  const exportSubBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export SRT / VTT')[0];
  const exportVideoBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export video')[0];

  assert.equal(exportSubBtn.disabled, false);
  fmtSel.value = 'vtt';
  srcSel.value = 'dialogue';
  srcSel.dispatchEvent({type: 'change'});
  spkCb.checked = true;
  scopeSel.value = 'range';

  exportSubBtn.dispatchEvent({type: 'click', preventDefault() {}, stopPropagation() {}});
  await new Promise(r => setTimeout(r, 0));
  assert.equal(subtitleCalls.length, 1);
  assert.deepEqual(subtitleCalls[0], {
    format: 'vtt',
    source: 'dialogue',
    include_speakers: true,
    in_frame: 24,
    out_frame: 72,
  });
  const links = findAll(dialog, n => n.tagName === 'A');
  assert.ok(links.some(a => /demo\.vtt/.test(a.textContent)));

  // 3. Paired sidecar + burn-in on Export video forwards subtitle options and renders paired sidecar download link
  sidecarCb.checked = true;
  burnInCb.checked = true;
  studio.host.buildVideo = async (quality, options) => {
    calls.buildVideo.push({quality, options});
    return {
      ok: true,
      delivery_video: {
        building: false,
        file: {filename: 'demo_captioned.mp4', subfolder: 'h3_sequences/demo', type: 'output'},
        subtitles: [
          {
            format: 'vtt',
            file: 'demo_captioned.vtt',
            view: {filename: 'demo_captioned.vtt', subfolder: 'h3_sequences/demo', type: 'output'},
          },
        ],
      },
    };
  };
  exportVideoBtn.dispatchEvent({type: 'click', preventDefault() {}, stopPropagation() {}});
  await new Promise(r => setTimeout(r, 0));
  assert.equal(calls.buildVideo.length, 1);
  assert.equal(calls.buildVideo[0].options.export_subtitles, true);
  assert.equal(calls.buildVideo[0].options.subtitle_format, 'vtt');
  assert.equal(calls.buildVideo[0].options.burn_in_captions, true);
  assert.equal(calls.buildVideo[0].options.subtitle_source, 'dialogue');
  assert.equal(calls.buildVideo[0].options.subtitle_include_speakers, true);
  const videoLinks = findAll(dialog, n => n.tagName === 'A');
  assert.ok(videoLinks.some(a => /demo_captioned\.mp4/.test(a.textContent)));
  assert.ok(videoLinks.some(a => /demo_captioned\.vtt/.test(a.textContent)));
  studio.closeExportDialog();
});

test('Studio Export dialog disables caption burn-in when Pillow is unavailable and falls back to editor.state cue counts', () => {
  const {studio, editor} = makeExportStudio({
    ok: true,
    delivery_capabilities: {
      caption_burn_in: false,
      subtitle_formats: [
        {id: 'srt', label: 'SubRip (.srt)', extension: '.srt', available: true},
        {id: 'vtt', label: 'WebVTT (.vtt)', extension: '.vtt', available: true},
      ],
    },
  });
  editor.state = {
    dialogue: {cues: [{id: 'd1', text: 'Hi'}]},
    timed_text: {enabled: true, cues: [{id: 't1', text: 'Title'}]},
  };
  const dialog = studio.openExportDialog({focusSection: 'subtitles'});
  const byField = name => findAll(dialog, n => n.getAttribute?.('data-export-field') === name)[0];
  const burnInCb = byField('burn_in_captions');
  const exportSubBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export SRT / VTT')[0];
  const note = findAll(dialog, n => n.getAttribute?.('data-export-subtitle-note') !== null)[0];

  assert.equal(burnInCb.disabled, true);
  assert.equal(burnInCb.checked, false);
  assert.match(burnInCb.title, /Pillow/i);
  assert.equal(exportSubBtn.disabled, false);
  assert.match(note.textContent, /2 subtitle cues ready/i);
  studio.closeExportDialog();
});

test('Studio Export dialog sends in_frame/out_frame on Export stems only and Export FCPXML / EDL in range mode, and forwards loudness_preset when bundling stems', async () => {
  const {studio, editor, calls} = makeExportStudio({
    ok: true,
    delivery_capabilities: {
      interchange_formats: [
        {id: 'fcpxml', label: 'FCPXML 1.11 (.fcpxml)', extension: '.fcpxml', available: true},
        {id: 'edl', label: 'CMX 3600 EDL (.edl)', extension: '.edl', available: true},
      ],
    },
  });
  editor.rangeIn = 12;
  editor.rangeOut = 36;

  const dialog = studio.openExportDialog();
  const byField = name => findAll(dialog, n => n.getAttribute?.('data-export-field') === name)[0];
  const scopeSel = byField('export_scope');
  const loudnessSel = byField('loudness_preset');
  const icFmtSel = byField('format');
  const includeStemsCb = byField('include_stems');
  const exportStemsBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export stems only')[0];
  const exportInterchangeBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export FCPXML / EDL')[0];
  const click = (btn) => btn.dispatchEvent({type: 'click', preventDefault() {}, stopPropagation() {}});

  // 1. Full timeline mode omits in_frame / out_frame
  scopeSel.value = 'full';
  scopeSel.dispatchEvent({type: 'change'});
  click(exportStemsBtn);
  await new Promise(r => setTimeout(r, 0));
  assert.equal(calls.exportStems.length, 1);
  assert.equal('in_frame' in calls.exportStems[0], false);
  assert.equal('out_frame' in calls.exportStems[0], false);

  // 2. Range mode attaches in_frame / out_frame to Export stems only
  scopeSel.value = 'range';
  scopeSel.dispatchEvent({type: 'change'});
  loudnessSel.value = 'streaming_14';
  click(exportStemsBtn);
  await new Promise(r => setTimeout(r, 0));
  assert.equal(calls.exportStems.length, 2);
  assert.equal(calls.exportStems[1].in_frame, 12);
  assert.equal(calls.exportStems[1].out_frame, 36);
  assert.equal(calls.exportStems[1].loudness_preset, 'streaming_14');

  // 3. Range mode + Include stems attaches in_frame, out_frame, and loudness_preset to Export FCPXML / EDL
  icFmtSel.value = 'fcpxml';
  icFmtSel.dispatchEvent({type: 'change'});
  includeStemsCb.checked = true;
  click(exportInterchangeBtn);
  await new Promise(r => setTimeout(r, 0));
  assert.equal(calls.exportInterchange.length, 1);
  assert.equal(calls.exportInterchange[0].format, 'fcpxml');
  assert.equal(calls.exportInterchange[0].include_stems, true);
  assert.equal(calls.exportInterchange[0].in_frame, 12);
  assert.equal(calls.exportInterchange[0].out_frame, 36);
  assert.equal(calls.exportInterchange[0].loudness_preset, 'streaming_14');

  // 4. Range mode EDL omits loudness_preset (stems disabled) but still attaches in_frame / out_frame
  icFmtSel.value = 'edl';
  icFmtSel.dispatchEvent({type: 'change'});
  click(exportInterchangeBtn);
  await new Promise(r => setTimeout(r, 0));
  assert.equal(calls.exportInterchange.length, 2);
  assert.equal(calls.exportInterchange[1].format, 'edl');
  assert.equal(calls.exportInterchange[1].include_stems, false);
  assert.equal(calls.exportInterchange[1].in_frame, 12);
  assert.equal(calls.exportInterchange[1].out_frame, 36);
  assert.equal('loudness_preset' in calls.exportInterchange[1], false);

  studio.closeExportDialog();
});

test('Studio Export dialog updates subtitlesScopeNote dynamically across range and full scopes', () => {
  // 1. With marked In/Out range: opening Subtitles tab surfaces the pre-selected range scope
  const {studio, editor} = makeExportStudio({
    ok: true,
    subtitle_cues: {dialogue: 2, timed_text: 0, total: 2},
  });
  editor.state = {version: 1, boxes: [{id: 'a', frames: 48}, {id: 'b', frames: 48}]};
  editor.rangeIn = 24;
  editor.rangeOut = 72;

  const dialog = studio.openExportDialog({focusSection: 'subtitles'});
  const scopeSel = findAll(dialog, n => n.getAttribute?.('data-export-field') === 'export_scope')[0];
  const subScopeNote = findAll(dialog, n => n.getAttribute?.('data-export-subtitle-scope-note') !== null)[0];
  const stemsPanel = findAll(dialog, n => n.dataset?.exportPanel === 'stems')[0];
  const stemsNote = findAll(stemsPanel, n => n.classList?.contains('h3cx-export-scope-note'))[0];

  assert.ok(subScopeNote);
  assert.match(
    subScopeNote.textContent,
    /Active export scope \(set on Video Delivery\): Marked In\/Out range \(f24–f72\) — switch to Video Delivery to export the full timeline\./,
  );
  assert.match(stemsNote.textContent, /loudness normalization/i);

  // Switching scope to full updates subtitlesScopeNote dynamically
  scopeSel.value = 'full';
  scopeSel.dispatchEvent({type: 'change'});
  assert.match(subScopeNote.textContent, /Active export scope: Full timeline\./);
  assert.doesNotMatch(subScopeNote.textContent, /Marked In\/Out range/);

  // Switching scope back to range restores the Marked In/Out range wording
  scopeSel.value = 'range';
  scopeSel.dispatchEvent({type: 'change'});
  assert.match(
    subScopeNote.textContent,
    /Active export scope \(set on Video Delivery\): Marked In\/Out range \(f24–f72\)/,
  );
  studio.closeExportDialog();

  // 2. Without marked In/Out range: starts with Full timeline scope
  const fullCase = makeExportStudio({
    ok: true,
    subtitle_cues: {dialogue: 1, timed_text: 0, total: 1},
  });
  const fullDialog = fullCase.studio.openExportDialog({focusSection: 'subtitles'});
  const fullSubScopeNote = findAll(fullDialog, n => n.getAttribute?.('data-export-subtitle-scope-note') !== null)[0];
  assert.match(fullSubScopeNote.textContent, /Active export scope: Full timeline\./);
  fullCase.studio.closeExportDialog();
});

test('Studio Export dialog surfaces range readiness warning and gates buttons on Audio Stems and NLE Interchange tabs', async () => {
  const {studio, editor, calls} = makeExportStudio({
    ok: true,
    subtitle_cues: {dialogue: 1, timed_text: 0, total: 1},
    delivery_capabilities: {
      interchange_formats: [
        {id: 'fcpxml', label: 'FCPXML 1.11 (.fcpxml)', extension: '.fcpxml', available: true},
      ],
    },
  });
  editor.state = {version: 1, boxes: [{id: 'a', frames: 48}, {id: 'b', frames: 48}]};
  editor.statusOf = (box) => (
    box.id === 'b'
      ? {status: 'empty'}
      : {status: 'done', video: {file: {filename: `${box.id}.mp4`}}}
  );
  // Marked range covers unrendered clip b (f24–f72)
  editor.rangeIn = 24;
  editor.rangeOut = 72;

  const dialog = studio.openExportDialog({focusSection: 'stems'});
  const warning = findAll(dialog, n => n.getAttribute?.('data-export-warning') === 'unrendered-range')[0];
  const exportVideoBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export video')[0];
  const exportStemsBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export stems only')[0];
  const exportInterchangeBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export FCPXML / EDL')[0];
  const stemsTabBtn = findAll(dialog, n => n.getAttribute?.('role') === 'tab' && /Audio Stems/i.test(n.textContent))[0];
  const icTabBtn = findAll(dialog, n => n.getAttribute?.('role') === 'tab' && /NLE Interchange/i.test(n.textContent))[0];
  const subTabBtn = findAll(dialog, n => n.getAttribute?.('role') === 'tab' && /Subtitles/i.test(n.textContent))[0];
  const click = (btn) => btn.dispatchEvent({type: 'click', preventDefault() {}, stopPropagation() {}});

  // Audio Stems tab: warning visible, stems & interchange & video buttons gated
  assert.equal(warning.hidden, false);
  assert.match(warning.textContent, /not rendered yet/i);
  assert.equal(exportVideoBtn.disabled, true);
  assert.equal(exportStemsBtn.disabled, true);
  assert.equal(exportInterchangeBtn.disabled, true);
  assert.match(exportStemsBtn.title, /Render/i);
  assert.match(exportInterchangeBtn.title, /Render/i);

  // Clicking gated buttons does not invoke host export handlers
  click(exportStemsBtn);
  click(exportInterchangeBtn);
  await new Promise(r => setTimeout(r, 0));
  assert.equal(calls.exportStems.length, 0);
  assert.equal(calls.exportInterchange.length, 0);

  // NLE Interchange tab: warning remains visible and button remains disabled
  click(icTabBtn);
  assert.equal(warning.hidden, false);
  assert.equal(exportInterchangeBtn.disabled, true);

  // Subtitles tab: video clip readiness warning hides on Subtitles tab
  click(subTabBtn);
  assert.equal(warning.hidden, true);

  // Switching back to Audio Stems tab restores warning visibility
  click(stemsTabBtn);
  assert.equal(warning.hidden, false);
  studio.closeExportDialog();
});

test('Studio Export dialog isolates busy state per tab, shows encoding indicator, and allows fast subtitle/interchange/stem exports during video encode', async () => {
  let resolveBuild;
  const subtitleCalls = [];
  const {studio, editor} = makeExportStudio({
    ok: true,
    subtitle_cues: {dialogue: 2, timed_text: 1, total: 3},
  });
  studio.host.buildVideo = (quality, options, extra) => new Promise((resolve) => {
    resolveBuild = resolve;
    assert.ok(extra?.signal instanceof AbortSignal);
  });
  studio.host.exportSubtitles = async (payload, extra) => {
    subtitleCalls.push({payload, signal: extra?.signal});
    return {
      ok: true,
      format: payload.format,
      cues: 3,
      filename: 'demo.srt',
      view: {filename: 'demo.srt', subfolder: 'h3_sequences/demo', type: 'output'},
    };
  };

  const dialog = studio.openExportDialog();
  const click = (btn) => btn.dispatchEvent({type: 'click', preventDefault() {}, stopPropagation() {}});
  const tabs = findAll(dialog, n => n.getAttribute?.('role') === 'tab');
  const videoIndicator = findAll(dialog, n => n.getAttribute?.('data-export-tab-indicator') === 'video')[0];
  const progressEl = findAll(dialog, n => n.tagName === 'PROGRESS')[0];
  const cancelBtn = findAll(dialog, n => n.getAttribute?.('data-export-cancel') === 'true')[0];
  const statusLine = findAll(dialog, n => n.getAttribute?.('role') === 'status')[0];
  const exportVideoBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export video')[0];
  const exportStemsBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export stems only')[0];
  const exportInterchangeBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export FCPXML / EDL')[0];
  const exportSubtitlesBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export SRT / VTT')[0];

  // Idle state: no indicator, progress or cancel hidden
  assert.equal(videoIndicator.hidden, true);
  assert.equal(progressEl.hidden, true);
  assert.equal(cancelBtn.hidden, true);

  // Start Video Delivery -> enters background building
  click(exportVideoBtn);
  resolveBuild({ok: true, delivery_video: {building: true}});
  await new Promise(r => setTimeout(r, 0));

  assert.equal(exportVideoBtn.disabled, true);
  assert.equal(exportVideoBtn.getAttribute('aria-busy'), 'true');
  assert.equal(videoIndicator.hidden, false);
  assert.equal(videoIndicator.textContent, 'Encoding');
  assert.equal(progressEl.hidden, false);
  assert.equal(cancelBtn.hidden, false);

  // Other tabs remain unlocked
  assert.equal(exportStemsBtn.disabled, false);
  assert.equal(exportInterchangeBtn.disabled, false);
  assert.equal(exportSubtitlesBtn.disabled, false);

  // Switch to Subtitles tab: progress & Cancel hide, quiet background status shows, SRT export works immediately
  click(tabs[3]);
  assert.equal(progressEl.hidden, true);
  assert.equal(cancelBtn.hidden, true);
  assert.equal(videoIndicator.hidden, false);
  assert.match(statusLine.textContent, /Video Delivery encoding in background\. Subtitles ready\./);
  assert.equal(exportSubtitlesBtn.disabled, false);

  click(exportSubtitlesBtn);
  await new Promise(r => setTimeout(r, 0));
  assert.equal(subtitleCalls.length, 1);
  assert.ok(subtitleCalls[0].signal instanceof AbortSignal);
  assert.match(statusLine.textContent, /Exported SRT: 3 cues\./);

  // Switch back to Video Delivery: still encoding with progress + Cancel visible
  click(tabs[0]);
  assert.equal(progressEl.hidden, false);
  assert.equal(cancelBtn.hidden, false);
  assert.equal(exportVideoBtn.disabled, true);

  // Complete background video encode
  editor.status = {
    ok: true,
    subtitle_cues: {dialogue: 2, timed_text: 1, total: 3},
    delivery_video: {
      building: false,
      file: {filename: 'final_master.mp4', subfolder: 'h3_sequences/demo', type: 'output'},
    },
  };
  studio.refreshPlayer(idleWatch());
  assert.equal(exportVideoBtn.disabled, false);
  assert.equal(videoIndicator.hidden, true);
  assert.equal(progressEl.hidden, true);
  assert.equal(cancelBtn.hidden, true);
  assert.match(statusLine.textContent, /Delivery export ready/);

  studio.closeExportDialog();
});

test('Studio Export dialog Cancel button aborts active stem/interchange/subtitle requests and detaches pending video delivery', async () => {
  const signals = {stems: null, interchange: null, subtitles: null, video: null};
  let resolveVideo;
  const {studio, editor} = makeExportStudio({
    ok: true,
    subtitle_cues: {dialogue: 2, timed_text: 0, total: 2},
  });
  studio.host.exportStems = (_payload, {signal} = {}) => {
    signals.stems = signal;
    return new Promise((_resolve, reject) => {
      signal.addEventListener('abort', () => reject(Object.assign(new Error('Aborted'), {name: 'AbortError'})));
    });
  };
  studio.host.exportInterchange = (_payload, {signal} = {}) => {
    signals.interchange = signal;
    return new Promise((resolve) => {
      signal.addEventListener('abort', () => resolve({ok: false, aborted: true, error: 'Interchange export cancelled.'}));
    });
  };
  studio.host.exportSubtitles = (_payload, {signal} = {}) => {
    signals.subtitles = signal;
    return new Promise((_resolve, reject) => {
      signal.addEventListener('abort', () => reject(Object.assign(new Error('Aborted'), {name: 'AbortError'})));
    });
  };
  studio.host.buildVideo = (_quality, _opts, {signal} = {}) => {
    signals.video = signal;
    return new Promise((resolve) => { resolveVideo = resolve; });
  };

  const dialog = studio.openExportDialog({focusSection: 'stems'});
  const click = (btn) => btn.dispatchEvent({type: 'click', preventDefault() {}, stopPropagation() {}});
  const tabs = findAll(dialog, n => n.getAttribute?.('role') === 'tab');
  const cancelBtn = findAll(dialog, n => n.getAttribute?.('data-export-cancel') === 'true')[0];
  const progressEl = findAll(dialog, n => n.tagName === 'PROGRESS')[0];
  const statusLine = findAll(dialog, n => n.getAttribute?.('role') === 'status')[0];
  const exportVideoBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export video')[0];
  const exportStemsBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export stems only')[0];
  const exportInterchangeBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export FCPXML / EDL')[0];
  const exportSubtitlesBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export SRT / VTT')[0];

  // 1. Cancel in-flight Audio Stems request
  click(exportStemsBtn);
  assert.equal(exportStemsBtn.disabled, true);
  assert.equal(cancelBtn.hidden, false);
  assert.equal(signals.stems.aborted, false);
  click(cancelBtn);
  assert.equal(signals.stems.aborted, true);
  assert.equal(exportStemsBtn.disabled, false);
  assert.equal(cancelBtn.hidden, true);
  assert.equal(progressEl.hidden, true);
  assert.equal(statusLine.classList.contains('is-error'), false);
  assert.match(statusLine.textContent, /Audio stem export cancelled/i);
  await new Promise(r => setTimeout(r, 0));
  assert.equal(statusLine.classList.contains('is-error'), false);

  // 2. Cancel in-flight NLE Interchange request
  click(tabs[2]);
  click(exportInterchangeBtn);
  assert.equal(exportInterchangeBtn.disabled, true);
  click(cancelBtn);
  assert.equal(signals.interchange.aborted, true);
  assert.equal(exportInterchangeBtn.disabled, false);
  assert.equal(statusLine.classList.contains('is-error'), false);
  assert.match(statusLine.textContent, /Interchange export cancelled/i);

  // 3. Cancel in-flight Subtitles request
  click(tabs[3]);
  click(exportSubtitlesBtn);
  assert.equal(exportSubtitlesBtn.disabled, true);
  click(cancelBtn);
  assert.equal(signals.subtitles.aborted, true);
  assert.equal(exportSubtitlesBtn.disabled, false);
  assert.equal(statusLine.classList.contains('is-error'), false);
  assert.match(statusLine.textContent, /Subtitle export cancelled/i);

  // 4. Cancel pending background Video Delivery encode detaches modal wait state
  click(tabs[0]);
  click(exportVideoBtn);
  resolveVideo({ok: true, delivery_video: {building: true}});
  await new Promise(r => setTimeout(r, 0));
  assert.equal(exportVideoBtn.disabled, true);
  assert.equal(cancelBtn.hidden, false);

  click(cancelBtn);
  assert.equal(exportVideoBtn.disabled, false);
  assert.equal(cancelBtn.hidden, true);
  assert.equal(progressEl.hidden, true);
  assert.equal(statusLine.classList.contains('is-error'), false);
  assert.match(statusLine.textContent, /may still finish in the background/i);

  // Subsequent poll with building: true must not re-lock the detached Video Delivery tab
  editor.status = {ok: true, delivery_video: {building: true}};
  studio.refreshPlayer(idleWatch());
  assert.equal(exportVideoBtn.disabled, false);
  assert.equal(cancelBtn.hidden, true);

  // When background encode eventually finishes, completion still surfaces cleanly
  editor.status = {
    ok: true,
    delivery_video: {
      building: false,
      file: {filename: 'background_done.mp4', subfolder: 'h3_sequences/demo', type: 'output'},
    },
  };
  studio.refreshPlayer(idleWatch());
  assert.match(statusLine.textContent, /Delivery export ready/);
  assert.ok(findAll(dialog, n => n.tagName === 'A').some(a => /background_done\.mp4/.test(a.textContent)));

  studio.closeExportDialog();
});

test('Studio Export dialog syncFromStatus still updates Video Delivery during active non-video export and closing dialog aborts controllers', async () => {
  let stemsSignal = null;
  const {studio, editor} = makeExportStudio({ok: true});
  studio.host.exportStems = (_payload, {signal} = {}) => {
    stemsSignal = signal;
    return new Promise(() => {});
  };

  const dialog = studio.openExportDialog({focusSection: 'stems'});
  const click = (btn) => btn.dispatchEvent({type: 'click', preventDefault() {}, stopPropagation() {}});
  const tabs = findAll(dialog, n => n.getAttribute?.('role') === 'tab');
  const statusLine = findAll(dialog, n => n.getAttribute?.('role') === 'status')[0];
  const exportStemsBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export stems only')[0];

  click(exportStemsBtn);
  assert.equal(stemsSignal.aborted, false);

  // Video Delivery finishes while Stems request is still in flight
  editor.status = {
    ok: true,
    delivery_video: {
      building: false,
      file: {filename: 'synced_during_stems.mp4', subfolder: 'h3_sequences/demo', type: 'output'},
    },
  };
  studio.refreshPlayer(idleWatch());

  // Switching to Video Delivery shows the synced completion even though Stems is still active
  click(tabs[0]);
  assert.match(statusLine.textContent, /Delivery export ready/);
  assert.ok(findAll(dialog, n => n.tagName === 'A').some(a => /synced_during_stems\.mp4/.test(a.textContent)));

  // Closing the dialog aborts active tab AbortControllers cleanly
  studio.closeExportDialog();
  assert.equal(stemsSignal.aborted, true);
});

test('TimelineHost.buildVideo is decoupled from this.request concurrent refresh races and always schedules 15s fallback poll when building', async () => {
  const {TimelineHost} = await import('../../web/h3c_timeline.js');
  comfyMock.reset();

  let resolveFetch;
  comfyMock.fetchHandler = (_url, options) => new Promise((resolve) => {
    resolveFetch = () => resolve({
      ok: true,
      status: 200,
      statusText: 'OK',
      text: async () => JSON.stringify({
        ok: true,
        delivery_video: {building: true},
      }),
    });
    assert.ok(options.signal instanceof AbortSignal);
  });

  const host = Object.create(TimelineHost.prototype);
  const scheduled = [];
  const statuses = [];
  host.projectAttached = false;
  host.project = null;
  host.removed = false;
  host.request = 1;
  host.videoBuildRequest = 0;
  host.node = {widgets: [{name: 'name', value: 'demo_seq'}]};
  host.requestBody = () => ({name: 'demo_seq', timeline: '{"boxes":[]}', settings: {}});
  host.editor = {
    status: {ok: true},
    setStatus(s) { this.status = s; statuses.push(s); },
  };
  host.schedule = (delay, opts) => { scheduled.push({delay, opts}); };

  const controller = new AbortController();
  const buildPromise = host.buildVideo('master', {profile: 'h264_mp4'}, {signal: controller.signal});

  // Simulate concurrent refresh() incrementing this.request while buildVideo() POST is in flight
  host.request += 3;

  resolveFetch();
  const result = await buildPromise;
  assert.equal(result.ok, true);
  assert.equal(result.delivery_video.building, true);
  assert.equal(statuses.length, 1);
  assert.equal(statuses[0].delivery_video.building, true);
  assert.deepEqual(scheduled, [{delay: 15000, opts: {force: true}}]);
});

test('TimelineHost export handlers parse HTTP 502 HTML errors safely and surface readable HTTP 502 error in Export modal footer', async () => {
  const {TimelineHost} = await import('../../web/h3c_timeline.js');
  comfyMock.reset();

  const html502 = '<!doctype html><html><body><h1>502 Bad Gateway</h1></body></html>';
  comfyMock.fetchHandler = async () => ({
    ok: false,
    status: 502,
    statusText: 'Bad Gateway',
    text: async () => html502,
    json: async () => { throw new SyntaxError('Unexpected token < in JSON at position 0'); },
  });

  const realHost = Object.create(TimelineHost.prototype);
  realHost.projectAttached = false;
  realHost.project = null;
  realHost.removed = false;
  realHost.request = 0;
  realHost.videoBuildRequest = 0;
  realHost.node = {widgets: [{name: 'name', value: 'demo_seq'}]};
  realHost.requestBody = () => ({name: 'demo_seq', timeline: '{"boxes":[]}', settings: {}});
  realHost.editor = {status: {ok: true}, setStatus() {}};
  realHost.schedule = () => {};

  for (const [label, call] of [
    ['buildVideo', () => realHost.buildVideo('master', {profile: 'h264_mp4'})],
    ['exportStems', () => realHost.exportStems({stem_format: 'wav'})],
    ['exportInterchange', () => realHost.exportInterchange({format: 'fcpxml'})],
    ['exportSubtitles', () => realHost.exportSubtitles({format: 'srt'})],
  ]) {
    const res = await call();
    assert.equal(res.ok, false, `${label} should return ok: false on HTTP 502`);
    assert.equal(res.status, 502, `${label} should preserve HTTP 502 status`);
    assert.match(res.error, /HTTP 502/, `${label} error should mention HTTP 502`);
    assert.doesNotMatch(res.error, /SyntaxError|Unexpected token|<html/i, `${label} error must not leak SyntaxError or HTML`);
  }

  // Verify the Export modal footer renders the readable HTTP 502 error and keeps button ready to retry
  const {studio} = makeExportStudio({
    ok: true,
    subtitle_cues: {dialogue: 2, timed_text: 0, total: 2},
  });
  studio.host.exportSubtitles = (payload, extra) => realHost.exportSubtitles(payload, extra);
  const dialog = studio.openExportDialog({focusSection: 'subtitles'});
  const exportSubtitlesBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export SRT / VTT')[0];
  const statusLine = findAll(dialog, n => n.getAttribute?.('role') === 'status')[0];

  exportSubtitlesBtn.dispatchEvent({type: 'click', preventDefault() {}, stopPropagation() {}});
  await new Promise(r => setTimeout(r, 0));

  assert.equal(statusLine.classList.contains('is-error'), true);
  assert.match(statusLine.textContent, /HTTP 502/);
  assert.doesNotMatch(statusLine.textContent, /SyntaxError/i);
  assert.equal(exportSubtitlesBtn.disabled, false);

  studio.closeExportDialog();
});

test('parseExportResponse and TimelineHost export handlers handle abort during response.text(), unknown status 0, and empty 204 bodies', async () => {
  const {TimelineHost, parseExportResponse} = await import('../../web/h3c_timeline.js');
  comfyMock.reset();

  // 1. Unknown status 0 is not coerced to 200; empty/204 body is distinguished from non-JSON body
  const statusZero = await parseExportResponse({ok: true, status: 0, text: async () => '<html>oops</html>'}, 'Export failed');
  assert.equal(statusZero.ok, false);
  assert.equal(statusZero.status, 0);
  assert.match(statusZero.error, /unexpected non-JSON response/i);

  const empty204 = await parseExportResponse({ok: true, status: 204, text: async () => ''}, 'Export failed');
  assert.equal(empty204.ok, false);
  assert.equal(empty204.status, 204);
  assert.match(empty204.error, /empty response \(HTTP 204\)/i);

  // 2. Abort during response.text() returns {ok: false, aborted: true} without mutating editor.status or calling schedule()
  const makeAbortingBodyFetch = (controller) => async () => ({
    ok: true,
    status: 200,
    statusText: 'OK',
    text: async () => {
      controller.abort();
      throw Object.assign(new Error('Body read aborted'), {name: 'AbortError'});
    },
  });

  const statuses = [];
  const scheduled = [];
  const host = Object.create(TimelineHost.prototype);
  host.projectAttached = false;
  host.project = null;
  host.removed = false;
  host.request = 0;
  host.videoBuildRequest = 0;
  host.timer = null;
  host.statusInFlight = null;
  host.node = {widgets: [{name: 'name', value: 'demo_seq'}]};
  host.requestBody = () => ({name: 'demo_seq', timeline: '{"boxes":[]}', settings: {}});
  host.editor = {
    status: {ok: true, delivery_video: {building: false}},
    setStatus(s) { this.status = s; statuses.push(s); },
  };
  host.schedule = (delay, opts) => { scheduled.push({delay, opts}); };

  for (const [label, fn] of [
    ['buildVideo', (signal) => host.buildVideo('master', {profile: 'h264_mp4'}, {signal})],
    ['exportStems', (signal) => host.exportStems({stem_format: 'wav'}, {signal})],
    ['exportInterchange', (signal) => host.exportInterchange({format: 'fcpxml'}, {signal})],
    ['exportSubtitles', (signal) => host.exportSubtitles({format: 'srt'}, {signal})],
  ]) {
    const controller = new AbortController();
    comfyMock.fetchHandler = makeAbortingBodyFetch(controller);
    const res = await fn(controller.signal);
    assert.equal(res.ok, false, `${label} should return ok: false on body-read abort`);
    assert.equal(res.aborted, true, `${label} should return aborted: true on body-read abort`);
    assert.doesNotMatch(res.error, /unexpected non-JSON/i, `${label} must not report non-JSON error on abort`);
  }
  assert.equal(statuses.length, 0, 'aborted buildVideo must not mutate editor.status');
  assert.equal(scheduled.length, 0, 'aborted buildVideo must not call schedule()');
});

test('TimelineHost.buildVideo skips 15s fallback schedule when stale, edited, or a refresh timer/request is already active', async () => {
  const {TimelineHost} = await import('../../web/h3c_timeline.js');
  comfyMock.reset();

  const makeHost = () => {
    const statuses = [];
    const scheduled = [];
    let timelineText = '{"boxes":[]}';
    const host = Object.create(TimelineHost.prototype);
    host.projectAttached = false;
    host.project = null;
    host.removed = false;
    host.request = 1;
    host.videoBuildRequest = 0;
    host.timer = null;
    host.statusInFlight = null;
    host.statusAbort = null;
    host.node = {widgets: [{name: 'name', value: 'demo_seq'}]};
    host.requestBody = () => ({name: 'demo_seq', timeline: timelineText, settings: {}});
    host.editor = {
      status: {ok: true},
      setStatus(s) { this.status = s; statuses.push(s); },
    };
    host.schedule = (delay, opts) => { scheduled.push({delay, opts}); };
    return {host, statuses, scheduled, setTimeline: (t) => { timelineText = t; }};
  };

  // 1. Stale buildVideo (superseded by newer videoBuildRequest) skips both setStatus and schedule
  {
    const {host, statuses, scheduled} = makeHost();
    let resolveFirst;
    comfyMock.fetchHandler = () => new Promise((resolve) => {
      resolveFirst = () => resolve({
        ok: true,
        status: 200,
        text: async () => JSON.stringify({ok: true, delivery_video: {building: true}}),
      });
    });
    const p1 = host.buildVideo('master', {profile: 'h264_mp4'});
    host.videoBuildRequest += 1;
    resolveFirst();
    await p1;
    assert.equal(statuses.length, 0);
    assert.equal(scheduled.length, 0);
  }

  // 2. Edited timeline (!unchanged()) skips both setStatus and schedule
  {
    const {host, statuses, scheduled, setTimeline} = makeHost();
    let resolveFetch;
    comfyMock.fetchHandler = () => new Promise((resolve) => {
      resolveFetch = () => resolve({
        ok: true,
        status: 200,
        text: async () => JSON.stringify({ok: true, delivery_video: {building: true}}),
      });
    });
    const p = host.buildVideo('master', {profile: 'h264_mp4'});
    setTimeline('{"boxes":[{"id":"edited"}]}');
    resolveFetch();
    await p;
    assert.equal(statuses.length, 0);
    assert.equal(scheduled.length, 0);
  }

  // 3. Active fast refresh timer (this.timer) prevents 15s override, while an in-flight pre-build poll is aborted/superseded and 15s fallback is scheduled
  {
    const {host, statuses, scheduled} = makeHost();
    comfyMock.fetchHandler = async () => ({
      ok: true,
      status: 200,
      text: async () => JSON.stringify({ok: true, delivery_video: {building: true}}),
    });
    host.timer = 123;
    await host.buildVideo('master', {profile: 'h264_mp4'});
    assert.equal(statuses.length, 1);
    assert.equal(scheduled.length, 0, 'existing timer must not be overwritten by 15s fallback');

    host.timer = null;
    const staleAbort = new AbortController();
    host.statusAbort = staleAbort;
    host.statusInFlight = {request: host.request};
    const prevRequest = host.request;
    await host.buildVideo('master', {profile: 'h264_mp4'});
    assert.equal(statuses.length, 2);
    assert.equal(staleAbort.signal.aborted, true, 'in-flight pre-build status poll must be aborted before applying build status');
    assert.equal(host.statusInFlight, null, 'in-flight pre-build status entry must be cleared');
    assert.equal(host.statusAbort, null, 'in-flight pre-build status abort controller must be cleared');
    assert.equal(host.request, prevRequest + 1, 'request counter must increment to supersede stale pre-build poll');
    assert.deepEqual(scheduled, [{delay: 15000, opts: {force: true}}], '15s fallback must be scheduled after superseding stale in-flight poll');
  }
});

test('Studio Export dialog manages focus across Cancel/primary button transitions, preserves detachedDelivery on failed retry, handles unexpected AbortError, and memoizes download links', async () => {
  let resolveBuild;
  let stemsReject;
  const {studio, editor} = makeExportStudio({
    ok: true,
    subtitle_cues: {dialogue: 2, timed_text: 0, total: 2},
    delivery_video: {
      building: false,
      file: {filename: 'initial_master.mp4', subfolder: 'h3_sequences/demo', type: 'output'},
    },
  });
  studio.host.buildVideo = () => new Promise((resolve) => { resolveBuild = resolve; });
  studio.host.exportStems = () => new Promise((_resolve, reject) => { stemsReject = reject; });

  const dialog = studio.openExportDialog();
  const click = (btn) => btn.dispatchEvent({type: 'click', preventDefault() {}, stopPropagation() {}});
  const tabs = findAll(dialog, n => n.getAttribute?.('role') === 'tab');
  const cancelBtn = findAll(dialog, n => n.getAttribute?.('data-export-cancel') === 'true')[0];
  const closeBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Close')[0];
  const statusLine = findAll(dialog, n => n.getAttribute?.('role') === 'status')[0];
  const resultsBox = findAll(dialog, n => n.classList?.contains('h3cx-export-results'))[0];
  const exportVideoBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export video')[0];
  const exportStemsBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export stems only')[0];

  // 1. Memoized resultsBox preserves <a> DOM node across unchanged status polls
  const initialLink = findAll(resultsBox, n => n.tagName === 'A')[0];
  assert.ok(initialLink);
  studio.refreshPlayer(idleWatch());
  assert.equal(findAll(resultsBox, n => n.tagName === 'A')[0], initialLink);

  // 2. Focus handoff: locking moves focus from primary button to Cancel; cancelling moves focus back to primary button
  exportVideoBtn.focus();
  assert.equal(document.activeElement, exportVideoBtn);
  click(exportVideoBtn);
  assert.equal(cancelBtn.hidden, false);
  assert.equal(document.activeElement, cancelBtn);

  // Enter background building, then detach via Cancel while Cancel is focused -> focus returns to Export video
  resolveBuild({ok: true, delivery_video: {building: true}});
  await new Promise(r => setTimeout(r, 0));
  cancelBtn.focus();
  click(cancelBtn);
  assert.equal(cancelBtn.hidden, true);
  assert.equal(document.activeElement, exportVideoBtn);

  // 3. Deferred detachedDelivery reset: failing retry while prior encode is still building keeps tab detached
  studio.host.buildVideo = async () => ({ok: false, status: 502, error: 'Video build failed: server returned HTTP 502.'});
  click(exportVideoBtn);
  await new Promise(r => setTimeout(r, 0));
  assert.equal(statusLine.classList.contains('is-error'), true);
  assert.match(statusLine.textContent, /HTTP 502/);

  editor.status = {ok: true, delivery_video: {building: true}};
  studio.refreshPlayer(idleWatch());
  assert.equal(exportVideoBtn.disabled, false, 'failed retry must not clear detachedDelivery and re-lock on building: true poll');
  assert.match(statusLine.textContent, /HTTP 502/, 'error status must not be overwritten by prior building poll');

  // 4. Unexpected AbortError (when controller.signal.aborted is false) updates footer instead of leaving "Exporting..." stuck
  click(tabs[1]);
  exportStemsBtn.focus();
  click(exportStemsBtn);
  assert.equal(document.activeElement, cancelBtn);
  stemsReject(Object.assign(new Error('Network aborted'), {name: 'AbortError'}));
  await new Promise(r => setTimeout(r, 0));
  assert.equal(exportStemsBtn.disabled, false);
  assert.match(statusLine.textContent, /Audio stem export cancelled/i);
  assert.equal(document.activeElement, exportStemsBtn);

  // 5. Fallback to closeBtn when primary button is disabled on unlock
  editor.state = {version: 1, boxes: [{id: 'c1', frames: 30}]};
  editor.statusOf = () => ({status: 'empty'});
  click(tabs[1]);
  studio.host.exportStems = () => new Promise((_resolve, reject) => { stemsReject = reject; });
  // Trigger unlock while primary is disabled due to readiness
  editor.statusOf = () => ({status: 'done', video: {file: {filename: 'c1.mp4'}}});
  studio.refreshPlayer(idleWatch());
  click(exportStemsBtn);
  cancelBtn.focus();
  editor.statusOf = () => ({status: 'empty'});
  studio.refreshPlayer(idleWatch());
  click(cancelBtn);
  assert.equal(exportStemsBtn.disabled, true);
  assert.equal(document.activeElement, closeBtn);

  studio.closeExportDialog();
});

test('Studio Export dialog filters unrendered and V2-occluded inserting bridges in multi-track mode', () => {
  const {studio, editor} = makeExportStudio({ok: true});
  editor.state = {
    version: 1,
    tracks: [
      {id: 'v1', type: 'video', name: 'V1'},
      {id: 'v2', type: 'video', name: 'V2'},
    ],
    boxes: [
      {id: 'a1', track: 'v1', start: 0, frames: 30, imported: true},
      {id: 'a2', track: 'v1', start: 30, frames: 30, imported: true},
      {id: 'c1', track: 'v2', start: 60, frames: 20, imported: true},
    ],
    bridges: [
      {before: 'a2', frames: 20, mode: 'insert'},
    ],
  };
  editor.statusOf = () => ({status: 'done', video: {file: {filename: 'clip.mp4'}}});

  // 1) Unrendered multi-track insert bridge -> excluded, totalOutputFrames = 80 (not 100)
  editor.bridgeStatusOf = () => ({box: 'a2', status: 'pending'});
  editor.rangeIn = 0;
  editor.rangeOut = 90;
  let dialog = studio.openExportDialog();
  let scopeSel = findAll(dialog, n => n.getAttribute?.('data-export-field') === 'export_scope')[0];
  let fullOpt = findAll(scopeSel, n => n.tagName === 'OPTION')[0];
  let warning = findAll(dialog, n => n.getAttribute?.('data-export-warning') === 'unrendered-range')[0];
  let exportVideoBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export video')[0];
  assert.match(fullOpt.textContent, /f0–f80, 80f/);
  assert.equal(warning.hidden, false);
  assert.equal(exportVideoBtn.disabled, true);
  assert.match(warning.textContent, /exceeds timeline length \(80 frames\)/i);
  studio.closeExportDialog();

  // 2) Rendered non-occluded insert bridge -> included, totalOutputFrames = 100
  editor.bridgeStatusOf = () => ({box: 'a2', status: 'done', edge_stale: false, video: {file: {filename: 'br_a2.mp4'}}});
  editor.rangeIn = 0;
  editor.rangeOut = 90;
  dialog = studio.openExportDialog();
  scopeSel = findAll(dialog, n => n.getAttribute?.('data-export-field') === 'export_scope')[0];
  fullOpt = findAll(scopeSel, n => n.tagName === 'OPTION')[0];
  warning = findAll(dialog, n => n.getAttribute?.('data-export-warning') === 'unrendered-range')[0];
  exportVideoBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export video')[0];
  assert.match(fullOpt.textContent, /f0–f100, 100f/);
  assert.equal(warning.hidden, true);
  assert.equal(exportVideoBtn.disabled, false);
  studio.closeExportDialog();

  // 3) Rendered V1 insert bridge occluded by V2 cutaway [15, 45) -> excluded, totalOutputFrames = 60
  editor.state.boxes[2].start = 15;
  editor.state.boxes[2].frames = 30;
  editor.rangeIn = 0;
  editor.rangeOut = 70;
  dialog = studio.openExportDialog();
  scopeSel = findAll(dialog, n => n.getAttribute?.('data-export-field') === 'export_scope')[0];
  fullOpt = findAll(scopeSel, n => n.tagName === 'OPTION')[0];
  warning = findAll(dialog, n => n.getAttribute?.('data-export-warning') === 'unrendered-range')[0];
  exportVideoBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export video')[0];
  assert.match(fullOpt.textContent, /f0–f60, 60f/);
  assert.equal(warning.hidden, false);
  assert.equal(exportVideoBtn.disabled, true);
  assert.match(warning.textContent, /exceeds timeline length \(60 frames\)/i);
  studio.closeExportDialog();
});

test('Studio Export dialog Render Queue queues multiple presets, runs Render All, survives reopen, and exposes Cancel/Retry/Download', async () => {
  const flush = () => new Promise((r) => setTimeout(r, 0));
  let nextId = 1;
  let serverRunning = false;
  const serverJobs = [];
  const calls = {enqueue: [], start: 0, cancel: [], retry: []};

  const {studio, editor} = makeExportStudio({ok: true});
  editor.state = {version: 1, boxes: [{id: 'c1', frames: 30}]};
  editor.statusOf = () => ({status: 'done', video: {file: {filename: 'c1.mp4'}}});
  Object.assign(studio.host, {
    sequenceName: () => 'demo_seq',
    listDeliveryQueue: async () => ({
      ok: true,
      running: serverRunning,
      jobs: serverJobs.map((j) => ({...j})),
    }),
    enqueueDeliveryJob: async (opts) => {
      calls.enqueue.push(opts);
      const job = {
        id: `job_${nextId++}`,
        sequence: 'demo_seq',
        state: 'queued',
        quality: 'master',
        delivery_spec: {
          profile: opts.profile,
          container: opts.container,
          video_codec: opts.video_codec,
          loudness_preset: opts.loudness_preset || 'off',
          in_frame: opts.in_frame ?? null,
          out_frame: opts.out_frame ?? null,
        },
        output: null,
        error: '',
        cancel_requested: false,
      };
      serverJobs.push(job);
      return {ok: true, job, jobs: [job], running: serverRunning};
    },
    startDeliveryQueue: async () => {
      calls.start += 1;
      serverRunning = true;
      if (serverJobs[0] && serverJobs[0].state === 'queued') {
        serverJobs[0].state = 'running';
      }
      return {ok: true, started: true, running: true, jobs: serverJobs.map((j) => ({...j}))};
    },
    cancelDeliveryJob: async (jobId) => {
      calls.cancel.push(jobId);
      const target = serverJobs.find((j) => j.id === jobId);
      if (target) target.state = 'cancelled';
      return {ok: true, job: target, running: serverRunning};
    },
    retryDeliveryJob: async (jobId, opts) => {
      calls.retry.push({jobId, opts});
      const target = serverJobs.find((j) => j.id === jobId);
      if (target) {
        target.state = 'queued';
        target.error = '';
      }
      return {ok: true, job: target, running: serverRunning};
    },
  });

  const dialog = studio.openExportDialog();
  await flush();

  const profileSel = findAll(dialog, (n) => n.getAttribute?.('data-export-field') === 'profile')[0];
  const addBtn = findAll(dialog, (n) => n.getAttribute?.('data-delivery-queue-add') === 'true')[0];
  const renderAllBtn = findAll(dialog, (n) => n.getAttribute?.('data-delivery-queue-start') === 'true')[0];
  const exportVideoBtn = findAll(dialog, (n) => n.tagName === 'BUTTON' && n.textContent === 'Export video')[0];

  assert.ok(addBtn, 'Add to Queue button must exist');
  assert.ok(renderAllBtn, 'Render All button must exist');
  assert.equal(renderAllBtn.disabled, true, 'Render All starts disabled when queue is empty');

  // Queue preset 1: ProRes 422 HQ
  profileSel.value = 'prores_422_hq_mov';
  profileSel.dispatchEvent({type: 'change'});
  addBtn.click();
  await flush();
  await flush();

  // Queue preset 2: H.264 MP4
  profileSel.value = 'h264_mp4';
  profileSel.dispatchEvent({type: 'change'});
  addBtn.click();
  await flush();
  await flush();

  assert.equal(calls.enqueue.length, 2);
  assert.equal(calls.enqueue[0].profile, 'prores_422_hq_mov');
  assert.equal(calls.enqueue[1].profile, 'h264_mp4');
  assert.equal(renderAllBtn.disabled, false, 'Render All enables once jobs are queued');

  // Start Render All -> Export video disabled while queue worker runs
  renderAllBtn.click();
  await flush();
  assert.equal(calls.start, 1);
  assert.equal(exportVideoBtn.disabled, true, 'Single-click Export video disabled while Render Queue is running');

  // Cancel queued job #2
  const cancelBtn2 = findAll(dialog, (n) => n.getAttribute?.('data-delivery-queue-cancel') === 'job_2')[0];
  assert.ok(cancelBtn2, 'Queued job #2 exposes Cancel button');
  cancelBtn2.click();
  await flush();
  await flush();
  assert.deepEqual(calls.cancel, ['job_2']);

  // Simulate job #1 finishing on the server while dialog is closed (browser reload)
  studio.closeExportDialog();
  serverRunning = false;
  serverJobs[0].state = 'succeeded';
  serverJobs[0].output = {
    kind: 'delivery',
    file: {filename: 'demo_seq_prores.mov', subfolder: 'h3_sequences/demo_seq', type: 'output'},
    stems: [],
    subtitles: [],
  };
  serverJobs[1].state = 'failed';
  serverJobs[1].error = 'Simulated failure';

  // Reopen Export dialog: queue hydrates with download link for job #1 and Retry button for job #2
  const reopened = studio.openExportDialog();
  await flush();
  await flush();

  const dlLinks = findAll(reopened, (n) => n.getAttribute?.('data-delivery-queue-download') === 'job_1');
  assert.equal(dlLinks.length, 1, 'Completed job exposes Download link after reopen');
  assert.match(dlLinks[0].textContent, /demo_seq_prores\.mov/);

  const retryBtn2 = findAll(reopened, (n) => n.getAttribute?.('data-delivery-queue-retry') === 'job_2')[0];
  assert.ok(retryBtn2, 'Failed job exposes Retry button');
  retryBtn2.click();
  await flush();
  await flush();
  assert.equal(calls.retry.length, 1);
  assert.equal(calls.retry[0].jobId, 'job_2');
  assert.equal(calls.retry[0].opts?.start, true);

  studio.closeExportDialog();
});

function clickEl(node) {
  node.dispatchEvent({type: 'click', target: node, bubbles: false, preventDefault() {}, stopPropagation() {}});
}

function makeRealExportToastStudio(initialStatus, overrides = {}) {
  const studio = new Studio();
  studio.root.hidden = false;
  document.body?.append?.(studio.root);
  const announcements = [];
  studio.announcer = {
    announce(text, opts = {}) {
      announcements.push({text, politeness: opts.politeness || 'polite'});
    },
    clear() {},
  };
  const editor = {
    selected: 0,
    state: {version: 1, boxes: [{id: 'a', frames: 24}, {id: 'b', frames: 24}]},
    status: initialStatus,
    playheadFrame: null,
    setPlayhead(f) { this.playheadFrame = f; },
    host: {projectAttached: false},
    box() { return this.state.boxes[this.selected]; },
    statusOf(box) { return {status: 'done', video: {file: {filename: `${box.id}.mp4`}}}; },
    fullLink: Object.assign(document.createElement('a'), {hidden: true}),
    fullDownloadLink: Object.assign(document.createElement('a'), {hidden: true}),
    partialVideo: null,
    previewVideo: null,
    cast: {pinTargets: () => []},
  };
  studio.host = {
    editor,
    runningBox: () => null,
    runningBridge: () => null,
    viewUrl: file => `/view/${file.filename}`,
    buildVideo: overrides.buildVideo ?? (() => Promise.resolve({ok: true, delivery_video: {building: true}})),
    exportStems: () => Promise.resolve({ok: true, stems: []}),
    exportInterchange: () => Promise.resolve({ok: true}),
  };
  return {studio, editor, announcements};
}

test('Shell export toast shows delivery progress on modal close, suppresses while modal open, and updates to ready with Download/Reopen/Dismiss', async () => {
  let resolveBuild;
  const {studio, editor, announcements} = makeRealExportToastStudio(
    {ok: true, delivery_video: {building: false}},
    {buildVideo: () => new Promise(r => { resolveBuild = r; })},
  );
  const watch = idleWatch();
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, true);

  // Open modal and start a delivery encode
  const dialog = studio.openExportDialog();
  const exportVideoBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export video')[0];
  clickEl(exportVideoBtn);
  resolveBuild({ok: true, delivery_video: {building: true}});
  await new Promise(r => setTimeout(r, 0));

  // Status poll arrives while modal is open -> shell toast must stay suppressed
  editor.status = {ok: true, delivery_video: {building: true}};
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, true, 'shell delivery toast is suppressed while export dialog is open');

  // Close modal -> shell toast immediately shows building state with Reopen
  studio.closeExportDialog();
  assert.equal(studio.exportStatus.hidden, false);
  assert.equal(studio.exportProgress.hidden, false);
  assert.equal(studio.exportMessage.textContent, 'Encoding delivery video…');
  assert.equal(studio.exportReopenBtn.hidden, false);
  assert.equal(studio.exportDownloadLink.hidden, true);
  assert.equal(studio.exportDismissBtn.hidden, true);
  assert.equal(studio.exportStatus.classList.contains('is-error'), false);
  assert.deepEqual(announcements.at(-1), {text: 'Encoding delivery video…', politeness: 'polite'});

  // Background poll completes delivery encode with file, stems, and subtitles
  editor.status = {
    ok: true,
    delivery_video: {
      building: false,
      file: {filename: 'final_delivery.mov', subfolder: 'h3_sequences/demo', type: 'output'},
      stems: [{role: 'mix', file: 'mix.wav'}],
      subtitles: [{format: 'srt', file: 'subs.srt'}],
    },
  };
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, false);
  assert.equal(studio.exportProgress.hidden, true);
  assert.equal(studio.exportMessage.textContent, 'Delivery export ready.');
  assert.equal(studio.exportDownloadLink.hidden, false);
  assert.equal(studio.exportDownloadLink.href, '/view/final_delivery.mov');
  assert.equal(studio.exportDownloadLink.download, 'final_delivery.mov');
  assert.equal(studio.exportReopenBtn.hidden, false);
  assert.equal(studio.exportDismissBtn.hidden, false);
  assert.equal(studio.exportStatus.classList.contains('is-error'), false);
  assert.deepEqual(announcements.at(-1), {text: 'Delivery export ready.', politeness: 'polite'});

  // Clicking Reopen opens Export dialog on Video tab and hides shell toast
  clickEl(studio.exportReopenBtn);
  assert.ok(studio.exportDialog, 'Reopen opens export dialog');
  const activeVideoTab = findAll(studio.exportDialog, n => n.dataset?.exportTab === 'video')[0];
  assert.equal(activeVideoTab.getAttribute('aria-selected'), 'true');
  assert.equal(studio.exportStatus.hidden, true, 'shell delivery toast hides when modal reopens');

  // Closing modal after viewing the completed result in the dialog keeps the toast hidden
  studio.closeExportDialog();
  assert.equal(studio.exportStatus.hidden, true, 'seen completion result must not replay toast on close');
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, true, 'subsequent poll with same seen signature stays hidden');

  // A subsequent background build + completion surfaces a fresh toast, and Dismiss suppresses it across polls
  editor.status = {ok: true, delivery_video: {building: true}};
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, false);
  assert.equal(studio.exportMessage.textContent, 'Encoding delivery video…');
  editor.status = {
    ok: true,
    delivery_video: {
      building: false,
      file: {filename: 'final_delivery_v2.mov', subfolder: 'h3_sequences/demo', type: 'output'},
    },
  };
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, false);
  assert.equal(studio.exportMessage.textContent, 'Delivery export ready.');

  clickEl(studio.exportDismissBtn);
  assert.equal(studio.exportStatus.hidden, true);
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, true, 'subsequent poll with same completed signature stays dismissed');
});

test('Detaching via Cancel in export dialog and closing still shows shell delivery progress, completion, and error alerts', async () => {
  let resolveBuild;
  const {studio, editor, announcements} = makeRealExportToastStudio(
    {ok: true, delivery_video: {building: false}},
    {buildVideo: () => new Promise(r => { resolveBuild = r; })},
  );
  const watch = idleWatch();
  studio.refreshPlayer(watch);

  const dialog = studio.openExportDialog();
  const exportVideoBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export video')[0];
  clickEl(exportVideoBtn);
  resolveBuild({ok: true, delivery_video: {building: true}});
  await new Promise(r => setTimeout(r, 0));

  editor.status = {ok: true, delivery_video: {building: true}};
  studio.refreshPlayer(watch);

  // Detach via Cancel inside dialog, then close dialog
  const cancelBtn = findAll(dialog, n => n.getAttribute?.('data-export-cancel') === 'true')[0];
  assert.equal(cancelBtn.hidden, false);
  clickEl(cancelBtn);
  studio.closeExportDialog();

  // Shell toast tracks server encode after detach + close
  assert.equal(studio.exportStatus.hidden, false);
  assert.equal(studio.exportProgress.hidden, false);
  assert.equal(studio.exportMessage.textContent, 'Encoding delivery video…');
  assert.equal(studio.exportReopenBtn.hidden, false);

  // Server encode fails -> error styling, assertive announcement, Reopen + Dismiss
  editor.status = {
    ok: true,
    delivery_video: {building: false, error: 'ffmpeg exited with code 1'},
  };
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, false);
  assert.equal(studio.exportProgress.hidden, true);
  assert.equal(studio.exportStatus.classList.contains('is-error'), true);
  assert.match(studio.exportMessage.textContent, /ffmpeg exited with code 1/i);
  assert.equal(studio.exportDownloadLink.hidden, true);
  assert.equal(studio.exportReopenBtn.hidden, false);
  assert.equal(studio.exportDismissBtn.hidden, false);
  assert.equal(announcements.at(-1).politeness, 'assertive');
  assert.match(announcements.at(-1).text, /ffmpeg exited with code 1/i);

  // Stays visible across subsequent polls until dismissed
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, false);

  // Clicking Reopen opens Video tab with error visible
  clickEl(studio.exportReopenBtn);
  assert.ok(studio.exportDialog);
  const statusLine = findAll(studio.exportDialog, n => n.classList?.contains('h3cx-export-status-line'))[0];
  assert.match(statusLine.textContent, /ffmpeg exited with code 1/i);
  studio.closeExportDialog();
  assert.equal(studio.exportStatus.hidden, true, 'seen error inside dialog must not replay toast on close');
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, true);

  // A new delivery error with a different signature still appears when dialog is closed
  editor.status = {
    ok: true,
    delivery_video: {building: false, error: 'ffmpeg exited with code 2'},
  };
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, false);
  assert.match(studio.exportMessage.textContent, /ffmpeg exited with code 2/i);

  // Dismissing error keeps it suppressed across polls, and a new build clears dismissal
  clickEl(studio.exportDismissBtn);
  assert.equal(studio.exportStatus.hidden, true);
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, true);

  editor.status = {ok: true, delivery_video: {building: true}};
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, false);
  assert.equal(studio.exportMessage.textContent, 'Encoding delivery video…');
  assert.equal(studio.exportStatus.classList.contains('is-error'), false);
});

test('Opening Studio with a prior completed delivery_video.file does not show a stale completion toast', () => {
  const {studio, editor, announcements} = makeRealExportToastStudio(null);
  const watch = idleWatch();
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, true);

  // Initial status hydration brings an existing delivery file with building: false
  editor.status = {
    ok: true,
    delivery_video: {
      building: false,
      file: {filename: 'older_delivery.mov', subfolder: 'h3_sequences/demo', type: 'output'},
    },
  };
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, true, 'must not show stale completion toast on initial hydration');
  assert.equal(announcements.length, 0);
});

test('Standard video export toast retains priority over delivery toast when both are active', () => {
  const {studio, editor} = makeRealExportToastStudio({
    ok: true,
    video_export: {building: true, mode: 'full', building_quality: 'master'},
    delivery_video: {building: true},
  });
  const watch = idleWatch();
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, false);
  assert.equal(studio.exportMessage.textContent, 'Exporting the master full video…');
  assert.equal(studio.exportReopenBtn.hidden, true);
  assert.equal(studio.exportDownloadLink.hidden, true);

  // Once standard export finishes, active delivery encode toast surfaces
  editor.status = {
    ok: true,
    video_export: {building: false, mode: 'full', ready: true, master_ready: true},
    delivery_video: {building: true},
  };
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, false);
  assert.equal(studio.exportMessage.textContent, 'Encoding delivery video…');
  assert.equal(studio.exportReopenBtn.hidden, false);
});

test('_teardownExportUi clears and hides shell export toast without flashing outgoing project toast or announcing mid-switch', () => {
  const {studio, editor, announcements} = makeRealExportToastStudio({
    ok: true,
    delivery_video: {building: true},
  });
  const watch = idleWatch();
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, false);

  // Transition to completed so Download/Reopen/Dismiss and href/download are all populated
  editor.status = {
    ok: true,
    delivery_video: {
      building: false,
      file: {filename: 'old_project.mov', subfolder: 'h3_sequences/old', type: 'output', v: '1'},
    },
  };
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, false);
  assert.equal(studio.exportDownloadLink.hidden, false);
  assert.equal(studio.exportDownloadLink.href, '/view/old_project.mov');

  // Open dialog while completed delivery exists, then trigger _teardownExportUi() as on project switch
  studio.openExportDialog();
  assert.equal(studio.exportStatus.hidden, true);
  const announcementsBefore = announcements.length;

  // Also test teardown when toast is actively visible (e.g. error state with dialog closed)
  studio._teardownExportUi();
  assert.equal(studio.exportDialog, null);
  assert.equal(announcements.length, announcementsBefore, 'teardown must not fire outgoing project toast announcements');
  assert.equal(studio.exportStatus.hidden, true);
  assert.equal(studio.exportMessage.textContent, '');
  assert.equal(studio.exportProgress.hidden, true);
  assert.equal(studio.exportDownloadLink.hidden, true);
  assert.equal(studio.exportDownloadLink.getAttribute('href'), null);
  assert.equal(studio.exportDownloadLink.getAttribute('download'), null);
  assert.equal(studio.exportReopenBtn.hidden, true);
  assert.equal(studio.exportDismissBtn.hidden, true);
  assert.equal(studio.exportStatus.classList.contains('is-error'), false);

  // Re-populate error toast while dialog is closed and verify _teardownExportUi clears it too
  editor.status = {
    ok: true,
    delivery_video: {building: false, error: 'encoder failed'},
  };
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, false);
  assert.equal(studio.exportStatus.classList.contains('is-error'), true);

  studio._teardownExportUi();
  assert.equal(studio.exportStatus.hidden, true);
  assert.equal(studio.exportStatus.classList.contains('is-error'), false);
  assert.equal(studio.exportMessage.textContent, '');
  assert.equal(studio.exportReopenBtn.hidden, true);
  assert.equal(studio.exportDismissBtn.hidden, true);
});

test('Reopen -> Close restores keyboard focus back to exportReopenBtn', () => {
  const {studio} = makeRealExportToastStudio({
    ok: true,
    delivery_video: {building: true},
  });
  const watch = idleWatch();
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, false);
  assert.equal(studio.exportReopenBtn.hidden, false);

  // Simulate real browser <dialog>.showModal() synchronously shifting focus inside the dialog
  const prevCreateElement = document.createElement;
  let showModalCalled = false;
  document.createElement = tag => {
    const node = prevCreateElement(tag);
    if (tag === 'dialog') {
      node.showModal = () => {
        showModalCalled = true;
        node.open = true;
        const firstInside = node.querySelector('button') ?? node;
        document.activeElement = firstInside;
      };
      node.close = () => {
        node.open = false;
      };
    }
    return node;
  };
  try {
    // Focus Reopen button and activate it
    studio.exportReopenBtn.focus();
    assert.equal(document.activeElement, studio.exportReopenBtn);
    clickEl(studio.exportReopenBtn);
    assert.ok(showModalCalled, 'native dialog.showModal() should be invoked');
    assert.ok(studio.exportDialog, 'Reopen opens export dialog');
    assert.equal(studio.exportStatus.hidden, true, 'toast hides while export dialog is open');
    assert.notEqual(document.activeElement, studio.exportReopenBtn, 'focus moves inside export dialog');

    // Closing the dialog must unhide exportReopenBtn before restoring focus to it
    studio.closeExportDialog();
    assert.equal(studio.exportStatus.hidden, false);
    assert.equal(studio.exportReopenBtn.hidden, false);
    assert.equal(document.activeElement, studio.exportReopenBtn, 'focus must return to exportReopenBtn on close');
  } finally {
    document.createElement = prevCreateElement;
  }
});

test('Delivery toast text does not leak into fullButton.title or empty Full-view stage message', () => {
  const {studio, editor} = makeRealExportToastStudio({
    ok: true,
    delivery_video: {building: true},
  });
  // Make timeline unrendered so fullButton is disabled and Full-view has no playable video
  editor.statusOf = () => ({status: 'empty'});
  studio.view = 'full';
  const watch = idleWatch();
  studio.refreshPlayer(watch);

  assert.equal(studio.exportStatus.hidden, false);
  assert.equal(studio.exportMessage.textContent, 'Encoding delivery video…');
  assert.doesNotMatch(studio.fullButton.title, /Encoding delivery video/i);
  assert.match(studio.fullButton.title, /No video yet/i);
  const stageMsg = findAll(studio.screen, n => n.classList?.contains('h3cx-message'))[0];
  assert.ok(stageMsg, 'empty Full-view stage message should be rendered');
  assert.doesNotMatch(stageMsg.textContent, /Encoding delivery video/i);
  assert.match(stageMsg.textContent, /No video yet/i);
});

test('Stale pre-build delivery snapshot with same file signature does not falsely mark completion, while updated dv.file.v does', async () => {
  let resolveBuild;
  const {studio, editor, announcements} = makeRealExportToastStudio(
    {
      ok: true,
      delivery_video: {
        building: false,
        file: {filename: 'master.mov', subfolder: 'h3_sequences/demo', type: 'output', v: '1'},
      },
    },
    {buildVideo: () => new Promise(r => { resolveBuild = r; })},
  );
  const watch = idleWatch();
  // Initial hydration with prior file v='1' -> no toast
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, true);

  // Open modal and start a rebuild
  const dialog = studio.openExportDialog();
  const exportVideoBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export video')[0];
  clickEl(exportVideoBtn);
  resolveBuild({ok: true, delivery_video: {building: true}});
  await new Promise(r => setTimeout(r, 0));
  studio.closeExportDialog();

  // Stale pre-build poll arrives carrying building: false and the old file v='1'
  editor.status = {
    ok: true,
    delivery_video: {
      building: false,
      file: {filename: 'master.mov', subfolder: 'h3_sequences/demo', type: 'output', v: '1'},
    },
  };
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, true, 'stale pre-build file snapshot must not falsely show Delivery export ready');
  assert.equal(announcements.some(a => /Delivery export ready/i.test(a.text)), false);

  // Real completion arrives with same filename/subfolder but updated v='2'
  editor.status = {
    ok: true,
    delivery_video: {
      building: false,
      file: {filename: 'master.mov', subfolder: 'h3_sequences/demo', type: 'output', v: '2'},
    },
  };
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, false, 'updated dv.file.v must surface completion toast');
  assert.equal(studio.exportMessage.textContent, 'Delivery export ready.');
  assert.equal(studio.exportDownloadLink.hidden, false);
  assert.equal(announcements.at(-1).text, 'Delivery export ready.');
});

test('Delivery queue controller keeps polling after Export dialog closes, updates Studio activity-bar status pill, and stops when idle or closed', async () => {
  const flush = () => new Promise((r) => setTimeout(r, 0));
  const {studio, editor} = makeRealExportToastStudio({ok: true});
  editor.state = {version: 1, boxes: [{id: 'c1', frames: 30}]};
  editor.statusOf = () => ({status: 'done', video: {file: {filename: 'c1.mp4'}}});

  let listCalls = 0;
  let serverRunning = true;
  let serverJobs = [
    {
      id: 'job_1',
      sequence: 'demo_seq',
      state: 'running',
      delivery_spec: {profile: 'h264_mp4', video_codec: 'H.264', container: 'mp4'},
      output: null,
      error: '',
    },
    {
      id: 'job_2',
      sequence: 'demo_seq',
      state: 'queued',
      delivery_spec: {profile: 'prores_422_hq_mov', video_codec: 'ProRes 422 HQ', container: 'mov'},
      output: null,
      error: '',
    },
  ];

  // Intercept setTimeout to inspect scheduled poll delays without waiting 2s
  const origSetTimeout = globalThis.setTimeout;
  const origClearTimeout = globalThis.clearTimeout;
  const scheduled = [];
  let nextTimerId = 9000;
  globalThis.setTimeout = (fn, ms, ...args) => {
    if (ms >= 1000) {
      const entry = {id: nextTimerId++, fn, ms, args, cleared: false};
      scheduled.push(entry);
      return {id: entry.id, unref() {}};
    }
    return origSetTimeout(fn, ms, ...args);
  };
  globalThis.clearTimeout = (handle) => {
    const id = typeof handle === 'object' ? handle?.id : handle;
    const found = scheduled.find((e) => e.id === id);
    if (found) found.cleared = true;
    else origClearTimeout(handle);
  };

  try {
    Object.assign(studio.host, {
      sequenceName: () => 'demo_seq',
      listDeliveryQueue: async () => {
        listCalls += 1;
        return {ok: true, running: serverRunning, jobs: serverJobs.map((j) => ({...j}))};
      },
      enqueueDeliveryJob: async () => ({ok: true}),
      startDeliveryQueue: async () => ({ok: true, running: true, jobs: serverJobs}),
    });
    studio.refreshPlayer(idleWatch());

    // Open Export dialog -> hydrates running queue
    const dialog = studio.openExportDialog();
    await flush();
    assert.equal(listCalls, 1);
    assert.equal(studio.deliveryQueuePill.hidden, false, 'Activity-bar delivery queue pill is visible while running');
    assert.equal(studio.activity.classList.contains('h3cx-empty'), false, 'Studio activity bar opens for delivery queue pill');
    assert.match(studio.deliveryQueuePillSummary.textContent, /1 running · 1 queued/);
    assert.equal(studio.deliveryQueuePillProgress.hidden, false, 'Indeterminate progress bar shown while running');
    assert.match(studio.exportMenuButton.textContent, /1 running/);

    // Close Export dialog -> polling MUST remain active and pill stays visible
    studio.closeExportDialog();
    assert.equal(studio.exportDialog, null);
    assert.equal(studio.deliveryQueuePill.hidden, false, 'Status pill remains visible after closing Export dialog');
    const activeTimer = scheduled.filter((e) => !e.cleared).at(-1);
    assert.ok(activeTimer, 'Poll timer must remain scheduled after _exportDialogCleanup');
    assert.equal(activeTimer.ms, 2000);

    // Clicking Open Queue reopens Export dialog on Video Delivery tab
    clickEl(studio.deliveryQueuePillOpenBtn);
    assert.ok(studio.exportDialog, 'Open Queue button reopens Export dialog');
    await flush();
    studio.closeExportDialog();

    // Simulate jobs completing while dialog is closed (server returns terminal jobs newest-first)
    serverRunning = false;
    serverJobs = [
      {
        id: 'job_2',
        sequence: 'demo_seq',
        state: 'succeeded',
        finished: 2000,
        delivery_spec: {profile: 'prores_422_hq_mov', video_codec: 'ProRes 422 HQ', container: 'mov'},
        output: {file: {filename: 'demo_prores.mov', subfolder: 'h3_sequences/demo_seq', type: 'output'}},
        error: '',
      },
      {
        id: 'job_1',
        sequence: 'demo_seq',
        state: 'succeeded',
        finished: 1000,
        delivery_spec: {profile: 'h264_mp4', video_codec: 'H.264', container: 'mp4'},
        output: {file: {filename: 'demo_h264.mp4', subfolder: 'h3_sequences/demo_seq', type: 'output'}},
        error: '',
      },
    ];
    const nextTimer = scheduled.filter((e) => !e.cleared).at(-1);
    assert.ok(nextTimer, 'Background poll timer still active');
    nextTimer.cleared = true;
    nextTimer.fn();
    await flush();

    // Pill transitions to ready with direct download link to newest job, and polling stops automatically
    assert.equal(studio.deliveryQueuePill.hidden, false);
    assert.match(studio.deliveryQueuePillSummary.textContent, /2 ready/);
    assert.equal(studio.deliveryQueuePillProgress.hidden, true);
    assert.equal(studio.deliveryQueuePillDownload.hidden, false);
    assert.match(studio.deliveryQueuePillDownload.textContent, /Download latest \(2 ready\)/);
    assert.match(studio.deliveryQueuePillDownload.href, /demo_prores\.mov/);
    assert.equal(studio.deliveryQueuePillDownload.title, 'Download demo_prores.mov');
    assert.equal(studio.deliveryQueuePillDownload.getAttribute('aria-label'), 'Download demo_prores.mov');
    assert.equal(studio.deliveryQueuePillDismissBtn.hidden, false);
    assert.equal(studio._getDeliveryQueueController()._hasPollTimer(), false, 'Polling stops automatically when no active jobs remain');

    // Dismissing terminal pill hides it
    clickEl(studio.deliveryQueuePillDismissBtn);
    assert.equal(studio.deliveryQueuePill.hidden, true);
  } finally {
    studio._deliveryQueueController?.stop?.();
    globalThis.setTimeout = origSetTimeout;
    globalThis.clearTimeout = origClearTimeout;
  }
});

test('Delivery queue poll errors show inline Retry now banner, retry with 2s->15s exponential backoff, and re-enable Export video on recovery', async () => {
  const flush = () => new Promise((r) => setTimeout(r, 0));
  const {studio, editor} = makeRealExportToastStudio({ok: true});
  editor.state = {version: 1, boxes: [{id: 'c1', frames: 30}]};
  editor.statusOf = () => ({status: 'done', video: {file: {filename: 'c1.mp4'}}});

  const origSetTimeout = globalThis.setTimeout;
  const origClearTimeout = globalThis.clearTimeout;
  const scheduled = [];
  let nextTimerId = 9100;
  globalThis.setTimeout = (fn, ms, ...args) => {
    if (ms >= 1000) {
      const entry = {id: nextTimerId++, fn, ms, args, cleared: false};
      scheduled.push(entry);
      return {id: entry.id, unref() {}};
    }
    return origSetTimeout(fn, ms, ...args);
  };
  globalThis.clearTimeout = (handle) => {
    const id = typeof handle === 'object' ? handle?.id : handle;
    const found = scheduled.find((e) => e.id === id);
    if (found) found.cleared = true;
    else origClearTimeout(handle);
  };

  let attempt = 0;
  try {
    Object.assign(studio.host, {
      sequenceName: () => 'demo_seq',
      listDeliveryQueue: async () => {
        attempt += 1;
        if (attempt === 1) {
          return {
            ok: true,
            running: true,
            jobs: [{id: 'j1', sequence: 'demo_seq', state: 'running', delivery_spec: {profile: 'h264_mp4'}}],
          };
        }
        if (attempt === 2) throw new Error('503 Service Unavailable');
        if (attempt === 3) return {ok: false, error: 'Temporary queue lock'};
        if (attempt === 4) throw new Error('Gateway timeout');
        if (attempt === 5) throw new Error('Still down');
        return {
          ok: true,
          running: false,
          jobs: [{
            id: 'j1',
            sequence: 'demo_seq',
            state: 'succeeded',
            delivery_spec: {profile: 'h264_mp4'},
            output: {file: {filename: 'done.mp4'}},
          }],
        };
      },
      enqueueDeliveryJob: async () => ({ok: true}),
      startDeliveryQueue: async () => ({ok: true}),
    });

    const dialog = studio.openExportDialog();
    await flush();

    const exportVideoBtn = findAll(dialog, (n) => n.tagName === 'BUTTON' && n.textContent === 'Export video')[0];
    const errorBanner = findAll(dialog, (n) => n.getAttribute?.('data-delivery-queue-error') === 'true')[0];
    const retryPollBtn = findAll(dialog, (n) => n.getAttribute?.('data-delivery-queue-retry-poll') === 'true')[0];
    const statusLine = findAll(dialog, (n) => n.getAttribute?.('role') === 'status')[0];

    assert.equal(exportVideoBtn.disabled, true, 'Export video disabled while queueRunning is true');
    assert.match(statusLine.textContent, /Render Queue is encoding/i, 'Footer status line visibly explains Export video disable reason');
    assert.equal(errorBanner.hidden, true);

    // Trigger 4 consecutive failures and verify exponential backoff: 2s -> 4s -> 8s -> 15s
    const expectedDelays = [2000, 4000, 8000, 15000];
    for (const expectedMs of expectedDelays) {
      const pending = scheduled.filter((e) => !e.cleared).at(-1);
      assert.ok(pending, `Expected scheduled poll before failure for ${expectedMs}ms`);
      pending.cleared = true;
      pending.fn();
      await flush();
      assert.equal(errorBanner.hidden, false, 'Error banner must be visible on poll failure');
      const nextBackoff = scheduled.filter((e) => !e.cleared).at(-1);
      assert.ok(nextBackoff, 'Backoff timer must be scheduled on poll failure');
      assert.equal(nextBackoff.ms, expectedMs, `Expected backoff delay ${expectedMs}ms, got ${nextBackoff.ms}ms`);
    }

    // Clicking Retry now immediately recovers, clears banner, and re-enables Export video
    clickEl(retryPollBtn);
    await flush();
    assert.equal(errorBanner.hidden, true, 'Error banner clears after successful recovery');
    assert.equal(exportVideoBtn.disabled, false, 'Export video re-enables automatically once active jobs finish');

    studio.closeExportDialog();
  } finally {
    studio._deliveryQueueController?.stop?.();
    globalThis.setTimeout = origSetTimeout;
    globalThis.clearTimeout = origClearTimeout;
  }
});

test('Delivery queue ignores out-of-order slow poll responses and shows initial loading state without flashing 0 jobs', async () => {
  const flush = () => new Promise((r) => setTimeout(r, 0));
  const {studio, editor} = makeExportStudio({ok: true});
  editor.state = {version: 1, boxes: [{id: 'c1', frames: 30}]};
  editor.statusOf = () => ({status: 'done', video: {file: {filename: 'c1.mp4'}}});

  const resolvers = [];
  Object.assign(studio.host, {
    sequenceName: () => 'demo_seq',
    listDeliveryQueue: () => new Promise((resolve) => { resolvers.push(resolve); }),
    enqueueDeliveryJob: async (opts) => ({
      ok: true,
      running: false,
      job: {
        id: 'job_new',
        sequence: 'demo_seq',
        state: 'queued',
        delivery_spec: {profile: opts.profile || 'h264_mp4', video_codec: 'H.264', container: 'mp4'},
      },
    }),
    startDeliveryQueue: async () => ({ok: true}),
  });

  // Open dialog while initial listDeliveryQueue is still pending
  const dialog = studio.openExportDialog();
  const countBadge = findAll(dialog, (n) => n.classList?.contains('h3cx-export-queue-count'))[0];
  const loadingEl = findAll(dialog, (n) => n.getAttribute?.('data-delivery-queue-loading') === 'true')[0];
  const emptyEl = findAll(dialog, (n) => n.classList?.contains('h3cx-export-queue-empty'))[0];
  const addBtn = findAll(dialog, (n) => n.getAttribute?.('data-delivery-queue-add') === 'true')[0];

  assert.equal(loadingEl.hidden, false, 'Loading state must be visible before initial listDeliveryQueue resolves');
  assert.equal(emptyEl.hidden, true, 'Empty-state text must not flash while loading');
  assert.equal(countBadge.textContent, 'Loading…', 'Count badge must show Loading… instead of 0');

  // While slow initial poll (#1) is still in flight, user clicks Add to Queue -> triggers refresh (#2)
  addBtn.click();
  await flush();
  assert.equal(resolvers.length, 2, 'Expected initial poll (#1) and post-enqueue refresh (#2)');

  // Resolve newer refresh (#2) first with the newly enqueued job
  resolvers[1]({
    ok: true,
    running: false,
    jobs: [{id: 'job_new', sequence: 'demo_seq', state: 'queued', delivery_spec: {profile: 'h264_mp4'}}],
  });
  await flush();
  assert.equal(loadingEl.hidden, true);
  assert.equal(findAll(dialog, (n) => n.getAttribute?.('data-job-id') === 'job_new').length, 1);

  // Now resolve stale initial poll (#1) with an empty list -> MUST be ignored!
  resolvers[0]({ok: true, running: false, jobs: []});
  await flush();
  assert.equal(
    findAll(dialog, (n) => n.getAttribute?.('data-job-id') === 'job_new').length,
    1,
    'Stale out-of-order poll must not overwrite newer Add to Queue result',
  );

  studio.closeExportDialog();
  studio._deliveryQueueController?.stop?.();
});

test('Delivery queue per-job Cancel and Retry buttons disable immediately and ignore rapid duplicate clicks', async () => {
  const flush = () => new Promise((r) => setTimeout(r, 0));
  const {studio, editor} = makeExportStudio({ok: true});
  editor.state = {version: 1, boxes: [{id: 'c1', frames: 30}]};
  editor.statusOf = () => ({status: 'done', video: {file: {filename: 'c1.mp4'}}});

  let resolveCancel;
  let resolveRetry;
  const cancelCalls = [];
  const retryCalls = [];
  let serverJobs = [
    {id: 'job_run', sequence: 'demo_seq', state: 'running', delivery_spec: {profile: 'h264_mp4'}},
    {id: 'job_fail', sequence: 'demo_seq', state: 'failed', error: 'Boom', delivery_spec: {profile: 'prores_422_hq_mov'}},
  ];

  Object.assign(studio.host, {
    sequenceName: () => 'demo_seq',
    listDeliveryQueue: async () => ({ok: true, running: serverJobs.some((j) => j.state === 'running'), jobs: serverJobs.map((j) => ({...j}))}),
    cancelDeliveryJob: (id) => {
      cancelCalls.push(id);
      return new Promise((resolve) => { resolveCancel = resolve; });
    },
    retryDeliveryJob: (id, opts) => {
      retryCalls.push({id, opts});
      return new Promise((resolve) => { resolveRetry = resolve; });
    },
  });

  const dialog = studio.openExportDialog();
  await flush();

  // Rapidly click Cancel twice on job_run
  const cancelBtn = findAll(dialog, (n) => n.getAttribute?.('data-delivery-queue-cancel') === 'job_run')[0];
  assert.ok(cancelBtn);
  cancelBtn.click();
  cancelBtn.click();
  const reRenderedCancelBtn = findAll(dialog, (n) => n.getAttribute?.('data-delivery-queue-cancel') === 'job_run')[0];
  assert.equal(cancelCalls.length, 1, 'Rapid Cancel clicks must dispatch only one host request');
  assert.equal(reRenderedCancelBtn.disabled, true, 'Cancel button disables immediately while pending');
  assert.equal(reRenderedCancelBtn.textContent, 'Cancelling…');

  serverJobs[0].state = 'cancelled';
  resolveCancel({ok: true, job: serverJobs[0], running: false});
  await flush();
  await flush();

  // Rapidly click Retry twice on job_fail
  const retryBtn = findAll(dialog, (n) => n.getAttribute?.('data-delivery-queue-retry') === 'job_fail')[0];
  assert.ok(retryBtn);
  retryBtn.click();
  retryBtn.click();
  const reRenderedRetryBtn = findAll(dialog, (n) => n.getAttribute?.('data-delivery-queue-retry') === 'job_fail')[0];
  assert.equal(retryCalls.length, 1, 'Rapid Retry clicks must dispatch only one host request');
  assert.equal(reRenderedRetryBtn.disabled, true, 'Retry button disables immediately while pending');
  assert.equal(reRenderedRetryBtn.textContent, 'Retrying…');

  serverJobs[1].state = 'queued';
  serverJobs[1].error = '';
  resolveRetry({ok: true, job: serverJobs[1], running: true});
  await flush();
  await flush();

  studio.closeExportDialog();
  studio._deliveryQueueController?.stop?.();
});

test('Export grid CSS collapses to a single column below 520px width', async () => {
  const {readFileSync} = await import('node:fs');
  const src = readFileSync(new URL('../../web/h3c_studio.mjs', import.meta.url), 'utf8');
  assert.match(
    src,
    /@media\s*\(max-width:\s*520px\)\s*\{[\s\S]*?\.h3cx-export-grid\s*\{\s*grid-template-columns:\s*minmax\(0,\s*1fr\);/,
    '.h3cx-export-grid must collapse to a single column below 520px width',
  );
});

test('Idle staged queued jobs do not schedule background polling when runner is not running', async () => {
  const flush = () => new Promise((r) => setTimeout(r, 0));
  const {studio, editor} = makeRealExportToastStudio({ok: true});
  editor.state = {version: 1, boxes: [{id: 'c1', frames: 30}]};
  editor.statusOf = () => ({status: 'done', video: {file: {filename: 'c1.mp4'}}});

  Object.assign(studio.host, {
    sequenceName: () => 'demo_seq',
    listDeliveryQueue: async () => ({
      ok: true,
      running: false,
      jobs: [
        {id: 'staged_1', sequence: 'demo_seq', state: 'queued', delivery_spec: {profile: 'h264_mp4'}},
      ],
    }),
  });

  studio.openExportDialog();
  await flush();
  studio.closeExportDialog();

  const ctrl = studio._getDeliveryQueueController();
  assert.equal(ctrl.isQueueRunning(), false);
  assert.equal(ctrl.hasPendingJobs(), true);
  assert.equal(ctrl._hasPollTimer(), false, 'Idle staged queued jobs must not poll every 2s when runner is idle');
  assert.equal(studio.deliveryQueuePill.hidden, false, 'Pill still surfaces staged queued count');
  assert.match(studio.deliveryQueuePillSummary.textContent, /1 queued/);

  ctrl.stop();
});

test('Studio close, destroy, and onProjectSwitched stop delivery queue timers, hide pill, and clear download attributes', async () => {
  const flush = () => new Promise((r) => setTimeout(r, 0));

  const setupActiveStudio = async () => {
    const {studio, editor} = makeRealExportToastStudio({ok: true});
    editor.state = {version: 1, boxes: [{id: 'c1', frames: 30}]};
    editor.statusOf = () => ({status: 'done', video: {file: {filename: 'c1.mp4'}}});
    editor.setLaneView = () => {};
    editor.renderTrack = () => {};
    editor.renderHint = () => {};
    studio.refresh = () => {};
    Object.assign(studio.host, {
      sequenceName: () => 'seq_a',
      watch: () => idleWatch(),
      history: {endGroup() {}},
      listDeliveryQueue: async () => ({
        ok: true,
        running: true,
        jobs: [
          {
            id: 'j_run',
            sequence: 'seq_a',
            state: 'running',
            delivery_spec: {profile: 'h264_mp4'},
          },
          {
            id: 'j_done',
            sequence: 'seq_a',
            state: 'succeeded',
            finished: 500,
            delivery_spec: {profile: 'prores_422_hq_mov'},
            output: {file: {filename: 'seq_a_done.mov', subfolder: 'h3_sequences/seq_a', type: 'output'}},
          },
        ],
      }),
    });
    studio.openExportDialog();
    await flush();
    studio.closeExportDialog();
    assert.equal(studio._getDeliveryQueueController()._hasPollTimer(), true);
    assert.equal(studio.deliveryQueuePill.hidden, false);
    assert.match(studio.deliveryQueuePillDownload.href, /seq_a_done\.mov/);
    return studio;
  };

  // 1. onProjectSwitched()
  {
    const studio = await setupActiveStudio();
    studio.onProjectSwitched();
    assert.equal(studio._getDeliveryQueueController()._hasPollTimer(), false, 'onProjectSwitched stops poll timer');
    assert.equal(studio.deliveryQueuePill.hidden, true, 'onProjectSwitched hides pill');
    assert.equal(studio.deliveryQueuePillDownload.getAttribute('href'), null, 'onProjectSwitched clears download href');
    assert.equal(studio.deliveryQueuePillDownload.getAttribute('download'), null, 'onProjectSwitched clears download attribute');
  }

  // 2. studio.close()
  {
    const studio = await setupActiveStudio();
    studio.close();
    assert.equal(studio._getDeliveryQueueController()._hasPollTimer(), false, 'close() stops poll timer');
    assert.equal(studio.deliveryQueuePill.hidden, true, 'close() hides pill via giveBack/_teardownExportUi');
    assert.equal(studio.deliveryQueuePillDownload.getAttribute('href'), null, 'close() clears download href');
  }

  // 3. studio.destroy()
  {
    const studio = await setupActiveStudio();
    studio.destroy();
    assert.equal(studio._getDeliveryQueueController()._hasPollTimer(), false, 'destroy() stops poll timer');
    assert.equal(studio.deliveryQueuePill.hidden, true, 'destroy() hides pill');
    assert.equal(studio.deliveryQueuePillDownload.getAttribute('href'), null, 'destroy() clears download href');
  }
});

test('Dismissed terminal pill un-dismisses when a new job is enqueued or a failed job is retried', async () => {
  const flush = () => new Promise((r) => setTimeout(r, 0));
  const {studio, editor} = makeRealExportToastStudio({ok: true});
  editor.state = {version: 1, boxes: [{id: 'c1', frames: 30}]};
  editor.statusOf = () => ({status: 'done', video: {file: {filename: 'c1.mp4'}}});

  let serverJobs = [
    {id: 'j_fail', sequence: 'demo_seq', state: 'failed', error: 'Disk full', delivery_spec: {profile: 'h264_mp4'}},
  ];
  Object.assign(studio.host, {
    sequenceName: () => 'demo_seq',
    listDeliveryQueue: async () => ({ok: true, running: serverJobs.some((j) => j.state === 'running'), jobs: serverJobs.map((j) => ({...j}))}),
    enqueueDeliveryJob: async (opts) => {
      const added = {id: 'j_new', sequence: 'demo_seq', state: 'queued', delivery_spec: {profile: opts.profile || 'h264_mp4'}};
      serverJobs = [added, ...serverJobs];
      return {ok: true, job: added, running: false};
    },
    retryDeliveryJob: async (id) => {
      serverJobs = serverJobs.map((j) => (j.id === id ? {...j, state: 'running', error: ''} : j));
      return {ok: true, job: serverJobs.find((j) => j.id === id), running: true};
    },
  });

  const ctrl = studio._getDeliveryQueueController();
  await ctrl.refresh();
  assert.equal(studio.deliveryQueuePill.hidden, false);

  // Dismiss terminal failed pill
  clickEl(studio.deliveryQueuePillDismissBtn);
  assert.equal(studio.deliveryQueuePill.hidden, true, 'Terminal pill hides after dismiss');

  // Enqueueing a new job un-dismisses pill
  await ctrl.enqueue({profile: 'h264_mp4'});
  await flush();
  assert.equal(studio.deliveryQueuePill.hidden, false, 'Pill un-dismisses on newly enqueued job');

  // Return to terminal failed state and dismiss again
  serverJobs = [
    {id: 'j_fail', sequence: 'demo_seq', state: 'failed', error: 'Disk full', delivery_spec: {profile: 'h264_mp4'}},
  ];
  await ctrl.refresh();
  clickEl(studio.deliveryQueuePillDismissBtn);
  assert.equal(studio.deliveryQueuePill.hidden, true);

  // Retrying the failed job un-dismisses pill
  await ctrl.retryJob('j_fail');
  await flush();
  assert.equal(studio.deliveryQueuePill.hidden, false, 'Pill un-dismisses on retried job');

  ctrl.stop();
});

test('Download link selects newest succeeded job for newest-first server order and timestamp ties/out-of-order', async () => {
  const {studio} = makeRealExportToastStudio({ok: true});
  const ctrl = studio._getDeliveryQueueController();

  // 1. Server newest-first order with no timestamps (first-match fallback picks newest)
  studio.host.sequenceName = () => 'demo_seq';
  studio.host.listDeliveryQueue = async () => ({
    ok: true,
    running: false,
    jobs: [
      {id: 'j_new', sequence: 'demo_seq', state: 'succeeded', output: {file: {filename: 'newest_first.mp4'}}},
      {id: 'j_old', sequence: 'demo_seq', state: 'succeeded', output: {file: {filename: 'older_second.mp4'}}},
    ],
  });
  await ctrl.refresh();
  assert.match(studio.deliveryQueuePillDownload.href, /newest_first\.mp4/);
  assert.equal(studio.deliveryQueuePillDownload.title, 'Download newest_first.mp4');
  assert.equal(studio.deliveryQueuePillDownload.getAttribute('aria-label'), 'Download newest_first.mp4');
  assert.equal(studio.deliveryQueuePillDownload.textContent, 'Download latest (2 ready)');

  // 2. Explicit timestamps out-of-order still pick largest finished/updated/created timestamp
  studio.host.listDeliveryQueue = async () => ({
    ok: true,
    running: false,
    jobs: [
      {id: 'j_old', sequence: 'demo_seq', state: 'succeeded', finished: 100, output: {file: {filename: 'older_ts.mp4'}}},
      {id: 'j_new', sequence: 'demo_seq', state: 'succeeded', finished: 250, output: {file: {filename: 'newest_ts.mp4'}}},
    ],
  });
  await ctrl.refresh();
  assert.match(studio.deliveryQueuePillDownload.href, /newest_ts\.mp4/);
  assert.equal(studio.deliveryQueuePillDownload.title, 'Download newest_ts.mp4');

  ctrl.stop();
});

test('notifyDeliveryQueueUpdated ignores events while Studio is closed/destroyed or for a different sequence', async () => {
  const {studio} = makeRealExportToastStudio({ok: true});
  let listCalls = 0;
  studio.host.sequenceName = () => 'seq_current';
  studio.host.listDeliveryQueue = async () => {
    listCalls += 1;
    return {ok: true, running: false, jobs: []};
  };

  // 1. Different sequence event must not mutate running or trigger refresh
  studio.notifyDeliveryQueueUpdated({
    running: true,
    job: {id: 'foreign_1', sequence: 'seq_other', state: 'running', delivery_spec: {profile: 'h264_mp4'}},
  });
  const ctrl = studio._getDeliveryQueueController();
  assert.equal(ctrl.getState().running, false, 'Cross-sequence event must not mutate running');
  assert.equal(ctrl.getState().jobs.length, 0, 'Cross-sequence event must not add foreign jobs');
  assert.equal(listCalls, 0, 'Cross-sequence event must not call listDeliveryQueue');
  assert.equal(ctrl._hasPollTimer(), false);

  // 2. Closed Studio (root.hidden = true) must ignore notifyDeliveryQueueUpdated
  studio.root.hidden = true;
  studio.notifyDeliveryQueueUpdated({
    running: true,
    job: {id: 'j1', sequence: 'seq_current', state: 'running', delivery_spec: {profile: 'h264_mp4'}},
  });
  assert.equal(ctrl.getState().running, false, 'Closed Studio must not revive controller');
  assert.equal(ctrl.getState().jobs.length, 0);
  assert.equal(listCalls, 0);
  assert.equal(ctrl._hasPollTimer(), false);
  assert.equal(studio.deliveryQueuePill.hidden, true);

  // 3. Detached/destroyed host (studio.host = null) must ignore notifyDeliveryQueueUpdated
  studio.root.hidden = false;
  studio.host = null;
  studio.notifyDeliveryQueueUpdated({
    running: true,
    job: {id: 'j2', sequence: 'seq_current', state: 'running', delivery_spec: {profile: 'h264_mp4'}},
  });
  assert.equal(ctrl.getState().running, false);
  assert.equal(ctrl._hasPollTimer(), false);
});

test('Stale in-flight delivery queue mutations cannot corrupt a newly switched sequence', async () => {
  const flush = () => new Promise((r) => setTimeout(r, 0));
  const {studio, editor} = makeRealExportToastStudio({ok: true});
  editor.state = {version: 1, boxes: [{id: 'c1', frames: 30}]};
  editor.statusOf = () => ({status: 'done', video: {file: {filename: 'c1.mp4'}}});
  studio.refresh = () => {};

  let currentSeq = 'seq_a';
  let resolveSeqAEnqueue;
  let resolveSeqBEnqueue;
  Object.assign(studio.host, {
    sequenceName: () => currentSeq,
    listDeliveryQueue: async (seq) => ({ok: true, running: false, jobs: [{id: `existing_${seq}`, sequence: seq, state: 'queued'}]}),
    enqueueDeliveryJob: () => new Promise((resolve) => {
      if (currentSeq === 'seq_a') resolveSeqAEnqueue = resolve;
      else resolveSeqBEnqueue = resolve;
    }),
  });

  const ctrl = studio._getDeliveryQueueController();
  const pA = ctrl.enqueue({profile: 'h264_mp4'});
  assert.equal(ctrl.getState().globalActionBusy, true);

  // Switch sequence while seq_a enqueue is still in flight
  currentSeq = 'seq_b';
  studio.onProjectSwitched();
  const pB = ctrl.enqueue({profile: 'prores_422_hq_mov'});
  assert.equal(ctrl.getState().globalActionBusy, true, 'seq_b enqueue holds globalActionBusy');

  // Now settle stale seq_a enqueue -> must NOT mutate seq_b jobs or clear seq_b globalActionBusy
  resolveSeqAEnqueue({ok: true, job: {id: 'stale_a', sequence: 'seq_a', state: 'queued'}, running: true});
  const resA = await pA;
  assert.equal(resA, null, 'Stale seq_a enqueue returns null after sequence switch');
  assert.equal(ctrl.getState().globalActionBusy, true, 'Stale seq_a settlement must not clear seq_b busy flag');
  assert.equal(ctrl.getState().jobs.some((j) => j.id === 'stale_a'), false, 'Stale seq_a job must not leak into seq_b');

  // Settle seq_b enqueue cleanly
  resolveSeqBEnqueue({ok: true, job: {id: 'fresh_b', sequence: 'seq_b', state: 'queued'}, running: false});
  const resB = await pB;
  await flush();
  assert.equal(resB?.ok, true);
  assert.equal(ctrl.getState().globalActionBusy, false);
  ctrl.stop();
});

test('Initial poll failure hides empty state, shows dash count, and Retry now disables with aria-busy and resets backoff', async () => {
  const flush = () => new Promise((r) => setTimeout(r, 0));
  const {studio, editor} = makeRealExportToastStudio({ok: true});
  editor.state = {version: 1, boxes: [{id: 'c1', frames: 30}]};
  editor.statusOf = () => ({status: 'done', video: {file: {filename: 'c1.mp4'}}});

  const origSetTimeout = globalThis.setTimeout;
  const origClearTimeout = globalThis.clearTimeout;
  const scheduled = [];
  let nextTimerId = 9500;
  globalThis.setTimeout = (fn, ms, ...args) => {
    if (ms >= 1000) {
      const entry = {id: nextTimerId++, fn, ms, args, cleared: false};
      scheduled.push(entry);
      return {id: entry.id, unref() {}};
    }
    return origSetTimeout(fn, ms, ...args);
  };
  globalThis.clearTimeout = (handle) => {
    const id = typeof handle === 'object' ? handle?.id : handle;
    const found = scheduled.find((e) => e.id === id);
    if (found) found.cleared = true;
    else origClearTimeout(handle);
  };

  let callCount = 0;
  let resolveManualRetry;
  try {
    Object.assign(studio.host, {
      sequenceName: () => 'demo_seq',
      listDeliveryQueue: () => {
        callCount += 1;
        if (callCount <= 2) return Promise.reject(new Error('503 Service Unavailable'));
        if (callCount === 3) return new Promise((resolve) => { resolveManualRetry = resolve; });
        return Promise.resolve({ok: true, running: false, jobs: []});
      },
    });

    const dialog = studio.openExportDialog();
    await flush();

    const countBadge = findAll(dialog, (n) => n.classList?.contains('h3cx-export-queue-count'))[0];
    const emptyEl = findAll(dialog, (n) => n.classList?.contains('h3cx-export-queue-empty'))[0];
    const errorBanner = findAll(dialog, (n) => n.getAttribute?.('data-delivery-queue-error') === 'true')[0];
    const retryPollBtn = findAll(dialog, (n) => n.getAttribute?.('data-delivery-queue-retry-poll') === 'true')[0];

    // Initial poll failed -> error banner visible, empty state hidden, count shows '—'
    assert.equal(errorBanner.hidden, false);
    assert.equal(emptyEl.hidden, true, 'Empty state must stay hidden on initial poll failure');
    assert.equal(countBadge.textContent, '—', 'Count badge must show dash instead of 0 on initial poll failure');

    // Trigger 2nd failure so backoff reaches 4000ms
    const timer1 = scheduled.filter((e) => !e.cleared).at(-1);
    assert.equal(timer1.ms, 2000);
    timer1.cleared = true;
    timer1.fn();
    await flush();
    const timer2 = scheduled.filter((e) => !e.cleared).at(-1);
    assert.equal(timer2.ms, 4000);

    // Click Retry now -> button immediately disables with aria-busy="true" and Retrying…
    clickEl(retryPollBtn);
    assert.equal(retryPollBtn.disabled, true, 'Retry now disables while manual retry is in flight');
    assert.equal(retryPollBtn.getAttribute('aria-busy'), 'true');
    assert.equal(retryPollBtn.textContent, 'Retrying…');

    // Fail the manual retry -> consecutiveErrors was reset to 0, so backoff restarts at 2000ms
    resolveManualRetry({ok: false, error: 'Still unavailable'});
    await flush();
    assert.equal(retryPollBtn.disabled, false);
    assert.equal(retryPollBtn.getAttribute('aria-busy'), 'false');
    assert.equal(retryPollBtn.textContent, 'Retry now');
    const timer3 = scheduled.filter((e) => !e.cleared).at(-1);
    assert.equal(timer3.ms, 2000, 'Manual retry resets backoff exponent so next failure starts at 2000ms');

    studio.closeExportDialog();
  } finally {
    studio._deliveryQueueController?.stop?.();
    globalThis.setTimeout = origSetTimeout;
    globalThis.clearTimeout = origClearTimeout;
  }
});

test('Failing mutations, applyDetail, and start during in-flight refresh never leave loading or manualRetrying stuck true', async () => {
  const flush = () => new Promise((r) => setTimeout(r, 0));
  const {studio, editor} = makeRealExportToastStudio({ok: true});
  editor.state = {version: 1, boxes: [{id: 'c1', frames: 30}]};
  editor.statusOf = () => ({status: 'done', video: {file: {filename: 'c1.mp4'}}});

  const listResolvers = [];
  let enqueueMode = 'fail_payload';
  Object.assign(studio.host, {
    sequenceName: () => 'demo_seq',
    listDeliveryQueue: () => new Promise((resolve) => { listResolvers.push(resolve); }),
    enqueueDeliveryJob: async () => {
      if (enqueueMode === 'throw') throw new Error('Network error');
      return {ok: false, error: 'Queue temporarily locked'};
    },
    startDeliveryQueue: async () => ({
      ok: true,
      running: true,
      jobs: [{id: 'j_started', sequence: 'demo_seq', state: 'running', delivery_spec: {profile: 'h264_mp4'}}],
    }),
  });

  const dialog = studio.openExportDialog();
  const ctrl = studio._getDeliveryQueueController();
  const countBadge = findAll(dialog, (n) => n.classList?.contains('h3cx-export-queue-count'))[0];
  const loadingEl = findAll(dialog, (n) => n.getAttribute?.('data-delivery-queue-loading') === 'true')[0];
  const retryPollBtn = findAll(dialog, (n) => n.getAttribute?.('data-delivery-queue-retry-poll') === 'true')[0];

  // 1. Failing enqueue ({ok: false} and throw) during in-flight initial refresh must not strand loading = true
  assert.equal(ctrl.getState().loading, true);
  assert.equal(loadingEl.hidden, false);
  assert.equal(countBadge.textContent, 'Loading…');

  const failRes1 = await ctrl.enqueue({profile: 'h264_mp4'});
  assert.equal(failRes1?.ok, false);
  enqueueMode = 'throw';
  const failRes2 = await ctrl.enqueue({profile: 'h264_mp4'});
  assert.equal(failRes2?.ok, false);

  // Initial refresh was NOT superseded by the failed mutations, so settling it clears loading cleanly
  assert.equal(listResolvers.length, 1);
  listResolvers[0]({ok: false, error: 'Initial poll failed'});
  await flush();
  assert.equal(ctrl.getState().loading, false, 'loading must clear after initial refresh settles despite earlier failed mutations');
  assert.equal(loadingEl.hidden, true);
  assert.equal(countBadge.textContent, '—');

  // 2. Failing enqueue during in-flight manual Retry now must not strand manualRetrying = true
  clickEl(retryPollBtn);
  assert.equal(ctrl.getState().manualRetrying, true);
  assert.equal(retryPollBtn.disabled, true);
  assert.equal(retryPollBtn.textContent, 'Retrying…');

  const failRes3 = await ctrl.enqueue({profile: 'h264_mp4'});
  assert.equal(failRes3?.ok, false);
  assert.equal(listResolvers.length, 2);
  listResolvers[1]({ok: false, error: 'Still down'});
  await flush();
  assert.equal(ctrl.getState().manualRetrying, false, 'manualRetrying must clear after manual refresh settles despite failed mutation');
  assert.equal(retryPollBtn.disabled, false);
  assert.equal(retryPollBtn.textContent, 'Retry now');

  // 3. applyDetail arriving during in-flight manual Retry now immediately clears manualRetrying & loading
  clickEl(retryPollBtn);
  assert.equal(ctrl.getState().manualRetrying, true);
  assert.equal(retryPollBtn.disabled, true);
  assert.equal(listResolvers.length, 3);

  studio.notifyDeliveryQueueUpdated({
    running: false,
    job: {id: 'j_push', sequence: 'demo_seq', state: 'queued', delivery_spec: {profile: 'h264_mp4'}},
  });
  assert.equal(ctrl.getState().manualRetrying, false, 'applyDetail must reset manualRetrying immediately');
  assert.equal(ctrl.getState().loading, false);
  assert.equal(retryPollBtn.disabled, false);
  assert.equal(retryPollBtn.textContent, 'Retry now');

  // Stale superseded manual refresh settling later must remain a clean no-op
  listResolvers[2]({ok: false, error: 'Stale error'});
  await flush();
  assert.equal(ctrl.getState().pollError, '', 'Superseded manual refresh must not overwrite applyDetail state');
  assert.equal(ctrl.getState().manualRetrying, false);

  // 4. start() succeeding during in-flight manual Retry now clears manualRetrying immediately
  const pManual = ctrl.refresh({manual: true});
  assert.equal(ctrl.getState().manualRetrying, true);
  assert.equal(listResolvers.length, 4);

  const startRes = await ctrl.start();
  assert.equal(startRes?.ok, true);
  assert.equal(ctrl.getState().manualRetrying, false, 'start() success must reset manualRetrying immediately');
  assert.equal(ctrl.getState().loading, false);
  assert.equal(ctrl.getState().running, true);

  listResolvers[3]({ok: false, error: 'Stale error after start'});
  assert.equal(await pManual, null);
  assert.equal(ctrl.getState().manualRetrying, false);
  assert.equal(ctrl.getState().pollError, '');

  studio.closeExportDialog();
  ctrl.stop();
});

test('Delivery completion and error seen while Export dialog is open stay hidden on close, while background builds still show toast', async () => {
  // 1. Completion while dialog is open (with refreshPlayer poll while open)
  let resolveBuild;
  const {studio, editor} = makeRealExportToastStudio(
    {ok: true, delivery_video: {building: false}},
    {buildVideo: () => new Promise(r => { resolveBuild = r; })},
  );
  const watch = idleWatch();
  studio.refreshPlayer(watch);

  const dialog = studio.openExportDialog();
  const exportVideoBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export video')[0];
  clickEl(exportVideoBtn);
  resolveBuild({ok: true, delivery_video: {building: true}});
  await new Promise(r => setTimeout(r, 0));

  editor.status = {ok: true, delivery_video: {building: true}};
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, true);

  // Delivery completes while Export dialog is still open
  editor.status = {
    ok: true,
    delivery_video: {
      building: false,
      file: {filename: 'seen_in_dialog.mp4', subfolder: 'h3_sequences/demo', type: 'output'},
    },
  };
  studio.syncExportDialog(editor.status);
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, true);

  studio.closeExportDialog();
  assert.equal(studio.exportStatus.hidden, true, 'completed delivery seen in dialog must not replay toast on close');
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, true, 'subsequent poll must keep seen completion hidden');

  // 2. Completion delivered via syncFromStatus only (no refreshPlayer before closeExportDialog)
  studio.openExportDialog();
  editor.status = {ok: true, delivery_video: {building: true}};
  studio.refreshPlayer(watch);
  editor.status = {
    ok: true,
    delivery_video: {
      building: false,
      file: {filename: 'seen_sync_only.mp4', subfolder: 'h3_sequences/demo', type: 'output'},
    },
  };
  studio.syncExportDialog(editor.status);
  studio.closeExportDialog();
  assert.equal(studio.exportStatus.hidden, true, 'syncFromStatus-only completion must be acknowledged in closeExportDialog');
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, true);

  // 3. Error while dialog is open stays hidden after close, but a new error signature still surfaces when closed
  studio.openExportDialog();
  editor.status = {ok: true, delivery_video: {building: true}};
  studio.refreshPlayer(watch);
  editor.status = {
    ok: true,
    delivery_video: {building: false, error: 'ffmpeg exited with code 1'},
  };
  studio.syncExportDialog(editor.status);
  studio.closeExportDialog();
  assert.equal(studio.exportStatus.hidden, true, 'error seen in dialog must not replay toast on close');
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, true);

  editor.status = {
    ok: true,
    delivery_video: {building: false, error: 'disk full during mux'},
  };
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, false, 'new error signature while dialog is closed must surface');
  assert.match(studio.exportMessage.textContent, /disk full during mux/i);

  // 4. Starting a new build and closing while still building shows the encoding progress toast
  studio.openExportDialog();
  editor.status = {ok: true, delivery_video: {building: true}};
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, true);
  studio.closeExportDialog();
  assert.equal(studio.exportStatus.hidden, false, 'background encoding must still show progress toast on close');
  assert.equal(studio.exportProgress.hidden, false);
  assert.equal(studio.exportMessage.textContent, 'Encoding delivery video…');
  assert.equal(studio.exportReopenBtn.hidden, false);
});

test('Reopening Export dialog from a terminal toast and closing does not restore focus to hidden exportReopenBtn', () => {
  const {studio} = makeRealExportToastStudio({
    ok: true,
    delivery_video: {building: false, error: 'ffmpeg exited with code 1'},
  });
  const watch = idleWatch();
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, false);
  assert.equal(studio.exportReopenBtn.hidden, false);

  const prevCreateElement = document.createElement;
  document.createElement = tag => {
    const node = prevCreateElement(tag);
    if (tag === 'dialog') {
      node.showModal = () => {
        node.open = true;
        const firstInside = node.querySelector('button') ?? node;
        document.activeElement = firstInside;
      };
      node.close = () => {
        node.open = false;
      };
    }
    return node;
  };
  try {
    studio.exportReopenBtn.focus();
    assert.equal(document.activeElement, studio.exportReopenBtn);
    clickEl(studio.exportReopenBtn);
    assert.ok(studio.exportDialog);
    assert.equal(studio.exportStatus.hidden, true);

    studio.closeExportDialog();
    assert.equal(studio.exportStatus.hidden, true, 'terminal error toast stays hidden after viewing in dialog');
    assert.equal(studio.exportReopenBtn.hidden, true);
    assert.notEqual(
      document.activeElement,
      studio.exportReopenBtn,
      'focus must not be restored to hidden exportReopenBtn',
    );
    const expectedFallback = studio.exportMenuButton ?? studio.exportDialogButton ?? studio.root;
    assert.equal(
      document.activeElement,
      expectedFallback,
      'focus should land on the expected fallback Export control rather than staying detached',
    );
  } finally {
    document.createElement = prevCreateElement;
  }
});

test('Delivery completion and error while Export dialog is open on a non-Video tab surface on close unless user switches to Video tab', () => {
  // 1. Background delivery finishes while user is viewing NLE Interchange tab -> closing surfaces completion toast
  const {studio, editor} = makeRealExportToastStudio({
    ok: true,
    delivery_video: {building: true},
  });
  const watch = idleWatch();
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, false);

  studio.openExportDialog({focusSection: 'interchange'});
  assert.equal(studio.exportStatus.hidden, true, 'shell toast stays hidden while modal is open');

  editor.status = {
    ok: true,
    delivery_video: {
      building: false,
      file: {filename: 'finished_while_on_interchange.mp4', subfolder: 'h3_sequences/demo', type: 'output'},
    },
  };
  studio.syncExportDialog(editor.status);
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, true, 'shell toast remains hidden behind open dialog');

  studio.closeExportDialog();
  assert.equal(studio.exportStatus.hidden, false, 'unseen completion must surface as shell toast when closing from a non-Video tab');
  assert.equal(studio.exportMessage.textContent, 'Delivery export ready.');
  assert.equal(studio.exportDownloadLink.hidden, false);
  assert.equal(studio.exportReopenBtn.hidden, false);

  // 2. Background delivery fails while user is viewing Subtitles tab -> closing surfaces error toast
  editor.status = {ok: true, delivery_video: {building: true}};
  studio.refreshPlayer(watch);
  studio.openExportDialog({focusSection: 'subtitles'});

  editor.status = {
    ok: true,
    delivery_video: {building: false, error: 'mux failed while viewing subtitles'},
  };
  studio.syncExportDialog(editor.status);
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, true);

  studio.closeExportDialog();
  assert.equal(studio.exportStatus.hidden, false, 'unseen error must surface as shell toast when closing from Subtitles tab');
  assert.match(studio.exportMessage.textContent, /mux failed while viewing subtitles/i);

  // 3. Switching to Video Delivery tab while dialog is open acknowledges the unseen terminal result
  editor.status = {ok: true, delivery_video: {building: true}};
  studio.refreshPlayer(watch);
  const dialog = studio.openExportDialog({focusSection: 'subtitles'});

  editor.status = {
    ok: true,
    delivery_video: {
      building: false,
      file: {filename: 'viewed_after_tab_switch.mp4', subfolder: 'h3_sequences/demo', type: 'output'},
    },
  };
  studio.syncExportDialog(editor.status);
  studio.refreshPlayer(watch);

  const videoTabBtn = findAll(dialog, n => n.getAttribute?.('role') === 'tab' && /video/i.test(n.textContent || ''))[0];
  assert.ok(videoTabBtn, 'expected Video Delivery tab button');
  clickEl(videoTabBtn);

  studio.closeExportDialog();
  assert.equal(studio.exportStatus.hidden, true, 'completion viewed after switching to Video tab must stay hidden on close');
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, true);
});

test('Synchronous delivery_video.error from buildVideo is acknowledged on Video tab so subsequent poll does not replay it', async () => {
  const {studio, editor} = makeRealExportToastStudio(
    {ok: true, delivery_video: {building: false}},
    {
      buildVideo: async () => ({
        ok: true,
        delivery_video: {building: false, error: 'sync encoder error'},
      }),
    },
  );
  const watch = idleWatch();
  studio.refreshPlayer(watch);

  const dialog = studio.openExportDialog({focusSection: 'video'});
  const exportVideoBtn = findAll(dialog, n => n.tagName === 'BUTTON' && n.textContent === 'Export video')[0];
  clickEl(exportVideoBtn);
  await new Promise(r => setTimeout(r, 0));

  // Close before editor.status is updated with the error
  studio.closeExportDialog();
  assert.equal(studio.exportStatus.hidden, true);

  // Subsequent poll arrives with the same delivery_video.error
  editor.status = {
    ok: true,
    delivery_video: {building: false, error: 'sync encoder error'},
  };
  studio.refreshPlayer(watch);
  assert.equal(studio.exportStatus.hidden, true, 'synchronous dv.error already shown on Video tab must not replay on next poll');
});

test('Export status toast CSS enables flex-wrap, flexible exportMessage sizing, and aligned mobile/coarse-pointer action targets', async () => {
  const fs = await import('node:fs/promises');
  const src = await fs.readFile(new URL('../../web/h3c_studio.mjs', import.meta.url), 'utf8');
  const rules = [...src.matchAll(/^\.h3cx-export-status\s*\{([^}]+)\}/gm)];
  assert.ok(rules.length >= 2, 'expected base and overlay .h3cx-export-status CSS rules');
  for (const match of rules) {
    assert.match(match[1], /flex-wrap:\s*wrap\b/, `.h3cx-export-status rule must set flex-wrap: wrap: ${match[0]}`);
  }
  assert.match(
    src,
    /\.h3cx-export-status-message\s*\{[^}]*flex:\s*1\s+1\s+auto[^}]*min-width:\s*0\b/,
    '.h3cx-export-status-message must use flexible sizing with min-width: 0',
  );
  assert.match(
    src,
    /\.h3cx-studio\s+\.h3cx-toasts\s+\.h3cx-export-toast-action\s*\{[^}]*min-height:\s*30px/,
    'mobile media query must align .h3cx-export-toast-action height with .h3ct-button',
  );
  assert.match(
    src,
    /@media\s*\(pointer:\s*coarse\)\s*\{\s*\.h3cx-studio\s+\.h3cx-export-status\s+\.h3cx-export-toast-action\s*\{[^}]*min-height:\s*var\(--h3c-target-coarse,\s*44px\)/,
    'coarse-pointer media query must restore 44px touch target height for .h3cx-export-toast-action',
  );
  const {studio} = makeRealExportToastStudio({ok: true});
  assert.equal(studio.exportMessage.classList.contains('h3cx-export-status-message'), true);
});

test('Studio Export dialog cropPanInput enforces read-only and locked-track guards, coalesces undo on change, and clears _cropXOverride on close', () => {
  const {studio, editor} = makeExportStudio({ok: true});
  const undoCalls = [];
  const commitCalls = [];
  const cropOverrideCalls = [];
  studio.host.undoStep = () => { undoCalls.push(editor.state.boxes[0].crop_x ?? 0); };
  editor.commit = (renderPanel) => { commitCalls.push(renderPanel); };
  studio.sequencePlayer = {
    viewerGuide: 'off',
    setViewerGuide(g) { this.viewerGuide = g; },
    setActiveCropX(v) { cropOverrideCalls.push(v); },
    syncViewerLayout() {},
  };
  studio._activeViewportOwner = () => studio.sequencePlayer;

  // 1) Read-only timeline disables and blocks cropPanInput
  editor.readOnly = ['future-feature'];
  editor.state = {
    version: 1,
    boxes: [{id: 'b1', frames: 30, prompt: 'a'}],
  };
  editor.selected = 0;
  let dialog = studio.openExportDialog();
  let aspectSel = findAll(dialog, n => n.getAttribute?.('data-export-field') === 'aspect_preset')[0];
  let cropPan = findAll(dialog, n => n.getAttribute?.('data-export-field') === 'clip_crop_x')[0];
  aspectSel.value = 'vertical_9_16';
  aspectSel.dispatchEvent({type: 'change'});
  assert.equal(cropPan.disabled, true, 'read-only timeline must disable crop pan slider');
  cropPan.value = '0.5';
  cropPan.dispatchEvent({type: 'input'});
  cropPan.dispatchEvent({type: 'change'});
  assert.equal(editor.state.boxes[0].crop_x, undefined, 'read-only timeline must not mutate crop_x');
  assert.equal(commitCalls.length, 0);
  studio.closeExportDialog();

  // 2) Locked track disables and blocks cropPanInput
  editor.readOnly = [];
  editor.state = {
    version: 1,
    tracks: [{id: 'v1', type: 'video', name: 'V1', locked: true}],
    boxes: [{id: 'b1', frames: 30, prompt: 'a', track: 'v1'}],
  };
  dialog = studio.openExportDialog();
  aspectSel = findAll(dialog, n => n.getAttribute?.('data-export-field') === 'aspect_preset')[0];
  cropPan = findAll(dialog, n => n.getAttribute?.('data-export-field') === 'clip_crop_x')[0];
  aspectSel.value = 'vertical_9_16';
  aspectSel.dispatchEvent({type: 'change'});
  assert.equal(cropPan.disabled, true, 'locked track must disable crop pan slider');
  cropPan.value = '-0.6';
  cropPan.dispatchEvent({type: 'input'});
  cropPan.dispatchEvent({type: 'change'});
  assert.equal(editor.state.boxes[0].crop_x, undefined, 'locked track must not mutate crop_x');
  assert.equal(commitCalls.length, 0);
  studio.closeExportDialog();

  // 3) Editable clip: multiple input ticks coalesce into one pre-drag undoStep, commit(true) on change, and clear override
  undoCalls.length = 0;
  commitCalls.length = 0;
  cropOverrideCalls.length = 0;
  editor.state = {
    version: 1,
    boxes: [{id: 'b1', frames: 30, prompt: 'a'}],
  };
  dialog = studio.openExportDialog();
  aspectSel = findAll(dialog, n => n.getAttribute?.('data-export-field') === 'aspect_preset')[0];
  cropPan = findAll(dialog, n => n.getAttribute?.('data-export-field') === 'clip_crop_x')[0];
  aspectSel.value = 'vertical_9_16';
  aspectSel.dispatchEvent({type: 'change'});
  assert.equal(cropPan.disabled, false);

  cropPan.value = '0.25';
  cropPan.dispatchEvent({type: 'input'});
  cropPan.value = '0.5';
  cropPan.dispatchEvent({type: 'input'});
  assert.equal(undoCalls.length, 1, 'pre-drag undoStep must fire once per drag gesture');
  assert.equal(commitCalls.length, 0, 'input ticks must not spam editor.commit()');
  assert.deepEqual(cropOverrideCalls, [0.25, 0.5]);

  cropPan.dispatchEvent({type: 'change'});
  assert.deepEqual(commitCalls, [true], 'change must commit with boolean renderPanel=true');
  assert.equal(undoCalls.length, 2, 'post-commit undoStep must seal the gesture');
  assert.equal(editor.state.boxes[0].crop_x, 0.5);
  assert.equal(cropOverrideCalls[cropOverrideCalls.length - 1], null, 'change must clear _cropXOverride via setActiveCropX(null)');

  // 4) Closing dialog mid-drag clears _cropXOverride and flushes commit
  cropOverrideCalls.length = 0;
  commitCalls.length = 0;
  cropPan.value = '-0.35';
  cropPan.dispatchEvent({type: 'input'});
  assert.deepEqual(cropOverrideCalls, [-0.35]);
  studio.closeExportDialog();
  assert.deepEqual(commitCalls, [true]);
  assert.equal(cropOverrideCalls[cropOverrideCalls.length - 1], null, 'closeExportDialog must reset _cropXOverride via setActiveCropX(null)');
});

test('Studio Export dialog cropPanInput honors editor.guardTrackLock return semantics (true=unlocked, false=locked)', () => {
  const {studio, editor} = makeExportStudio({ok: true});
  const commitCalls = [];
  const guardCalls = [];
  let allowEdit = true;
  editor.commit = (renderPanel) => { commitCalls.push(renderPanel); };
  editor.guardTrackLock = (target) => {
    guardCalls.push(target);
    return allowEdit;
  };
  editor.state = {
    version: 1,
    boxes: [{id: 'b1', frames: 30, prompt: 'a', crop_x: 0.1}],
  };
  editor.selected = 0;

  const dialog = studio.openExportDialog();
  const aspectSel = findAll(dialog, n => n.getAttribute?.('data-export-field') === 'aspect_preset')[0];
  const cropPan = findAll(dialog, n => n.getAttribute?.('data-export-field') === 'clip_crop_x')[0];
  aspectSel.value = 'vertical_9_16';
  aspectSel.dispatchEvent({type: 'change'});
  assert.equal(cropPan.disabled, false);

  // When guardTrackLock returns true (unlocked), editing succeeds and commits
  allowEdit = true;
  cropPan.value = '0.45';
  cropPan.dispatchEvent({type: 'input'});
  cropPan.dispatchEvent({type: 'change'});
  assert.deepEqual(guardCalls, [0, 0], 'guardTrackLock must be called with selected clip index on input and change');
  assert.equal(editor.state.boxes[0].crop_x, 0.45, 'cropPanInput must update crop_x when guardTrackLock returns true');
  assert.equal(cropPan.value, '0.45');
  assert.deepEqual(commitCalls, [true]);

  // When guardTrackLock returns false (locked), editing is blocked and slider reverts to current crop_x
  allowEdit = false;
  guardCalls.length = 0;
  commitCalls.length = 0;
  cropPan.value = '-0.8';
  cropPan.dispatchEvent({type: 'input'});
  cropPan.dispatchEvent({type: 'change'});
  assert.deepEqual(guardCalls, [0, 0]);
  assert.equal(editor.state.boxes[0].crop_x, 0.45, 'cropPanInput must not mutate crop_x when guardTrackLock returns false');
  assert.equal(cropPan.value, '0.45', 'cropPanInput must revert slider value when guardTrackLock returns false');
  assert.equal(commitCalls.length, 0);

  studio.closeExportDialog();
});



