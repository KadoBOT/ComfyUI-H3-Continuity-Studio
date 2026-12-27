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
