import test from 'node:test';
import assert from 'node:assert/strict';
import {findAll, installDom} from './fake_dom.mjs';
import {Studio} from '../../web/h3c_studio.mjs';
import {idleWatch} from '../../web/h3c_render_watch.mjs';

installDom();
const baseCreateElement = document.createElement;
document.createElement = tag => {
  const node = baseCreateElement(tag);
  node.matches = selector => selector.startsWith('.') ? node.classList.contains(selector.slice(1)) : tag === selector;
  node.querySelectorAll = selector => findAll(node, child => child !== node && Boolean(child.matches?.(selector)));
  node.querySelector = selector => node.querySelectorAll(selector)[0] ?? null;
  return node;
};

function makeExportStudio(status, overrides = {}) {
  const studio = Object.create(Studio.prototype);
  for (const name of [
    'screen', 'badge', 'hint', 'fullButton', 'exportMasterButton', 'exportDialogButton',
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

  const calls = {buildVideo: [], exportStems: []};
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

  // Clicking Export video immediately locks both buttons while the request is in flight
  click(exportVideoBtn);
  assert.equal(exportVideoBtn.disabled, true);
  assert.equal(exportStemsBtn.disabled, true);
  assert.equal(exportVideoBtn.getAttribute('aria-busy'), 'true');
  assert.match(statusLine.textContent, /Starting delivery export/);

  // Server responds with background building: true -> buttons remain locked
  resolveBuild({ok: true, delivery_video: {building: true}});
  await new Promise(r => setTimeout(r, 0));
  assert.equal(exportVideoBtn.disabled, true);
  assert.equal(exportStemsBtn.disabled, true);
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
