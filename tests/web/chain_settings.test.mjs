import test from 'node:test';
import assert from 'node:assert/strict';
import {findAll, installDom} from './fake_dom.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
import {ChainSettings} from '../../web/h3c_chain_settings.mjs';

installDom();

function editor(extra = {}, videos = []) {
  const state = model.parseState(JSON.stringify({version: 1, prompt: '', boxes: [
    {id: 'a', frames: 107, prompt: 'One.', seed: 1}, {id: 'b', frames: 107, prompt: 'Two.', seed: 2}], ...extra}));
  return {state, commits: 0, host: {connected: () => ({images: [], audios: [], videos, video_audios: []})},
    commit() { this.commits += 1; },
    saved() { return JSON.parse(model.serialize(this.state)); }};
}

const video = (name, extra = {}) => ({name, title: `${name}.mp4`, ...extra});
const slices = (panel) => findAll(panel.slicesEl, (node) => node.tagName === 'INPUT');
const KEYS = ['context_noise', 'continuation_guide', 'audio_feather', 'audio_continuation', 'vae_calibrator_strength', 'video_slices'];

test('a Timeline without the keys shows the defaults and saves none of them', () => {
  const target = editor();
  const panel = new ChainSettings(target);
  panel.render();
  assert.equal(panel.noiseInput.checked, false);
  assert.equal(panel.guideInput.value, 'on');
  assert.deepEqual(panel.guideInput.options.map((opt) => opt.value), ['on', 'auto', 'off']);
  assert.equal(panel.featherInput.value, '0');
  assert.equal(panel.audioContinuationInput.value, 'freeze');
  assert.equal(panel.featherInput.disabled, false);
  assert.equal(panel.vaeCalibratorInput.value, '0');
  assert.deepEqual(slices(panel), []);
  assert.match(panel.slicesEl.textContent, /Connect a video/);
  assert.deepEqual(KEYS.filter((key) => key in target.saved()), []);
});

test('saved values are drawn', () => {
  const panel = new ChainSettings(editor({context_noise: true, continuation_guide: false, audio_feather: 6,
    video_slices: ['video1']}, [video('video1')]));
  panel.render();
  assert.equal(panel.noiseInput.checked, true);
  assert.equal(panel.guideInput.value, 'off');
  assert.equal(panel.featherInput.value, '6');
  assert.deepEqual(slices(panel).map((input) => input.checked), [true]);

  const autoMode = new ChainSettings(editor({continuation_guide: 'auto'}));
  autoMode.render();
  assert.equal(autoMode.guideInput.value, 'auto');

  const guideMode = new ChainSettings(editor({audio_continuation: 'guide', audio_feather: 6, vae_calibrator_strength: 0.45}));
  guideMode.render();
  assert.equal(guideMode.audioContinuationInput.value, 'guide');
  assert.equal(guideMode.featherInput.disabled, true);
  assert.equal(guideMode.vaeCalibratorInput.value, '0.45');
});

test('context noise and the last-frame guide write their key only when not the default', () => {
  const target = editor();
  const panel = new ChainSettings(target);
  panel.render();
  panel.noiseInput.checked = true;
  panel.noiseInput.fire('change');
  panel.guideInput.value = 'off';
  panel.guideInput.fire('change');
  assert.equal(target.commits, 2);
  assert.equal(target.saved().context_noise, true);
  assert.equal(target.saved().continuation_guide, false);
  panel.guideInput.value = 'auto';
  panel.guideInput.fire('change');
  assert.equal(target.saved().continuation_guide, 'auto');
  panel.noiseInput.checked = false;
  panel.noiseInput.fire('change');
  panel.guideInput.value = 'on';
  panel.guideInput.fire('change');
  assert.equal('context_noise' in target.saved(), false);
  assert.equal('continuation_guide' in target.saved(), false);
});

test('audio feather is a whole number of ticks from 0 to 16; 0 or empty removes it', () => {
  const target = editor();
  const panel = new ChainSettings(target);
  panel.render();
  for (const [typed, saved] of [['4', 4], ['40', 16], ['2.6', 3], ['-3', undefined], ['', undefined]]) {
    panel.featherInput.value = typed;
    panel.featherInput.fire('change');
    assert.equal(target.saved().audio_feather, saved, typed);
    assert.equal(panel.featherInput.value, String(saved ?? 0), typed);
  }
});

test('the split lists connected videos and listed ones, and saves the ticked slots in order', () => {
  const target = editor({video_slices: ['video3']}, [video('video2'), video('video1'), video('video4', {problem: 'missing'})]);
  const panel = new ChainSettings(target);
  panel.render();
  const labels = findAll(panel.slicesEl, (node) => node.tagName === 'LABEL').map((node) => node.textContent);
  assert.deepEqual(labels, ['Split @video1 across clips', 'Split @video2 across clips', 'Split @video3 across clips']);
  assert.deepEqual(slices(panel).map((input) => input.checked), [false, false, true]);
  slices(panel)[1].checked = true;
  slices(panel)[1].fire('change');
  slices(panel)[0].checked = true;
  slices(panel)[0].fire('change');
  assert.deepEqual(target.saved().video_slices, ['video1', 'video2', 'video3']);
  for (const input of slices(panel)) { input.checked = false; input.fire('change'); }
  assert.equal('video_slices' in target.saved(), false);
});

test('audio continuation writes guide only when active and disables audio feather in guide mode', () => {
  const target = editor();
  const panel = new ChainSettings(target);
  panel.render();
  panel.audioContinuationInput.value = 'guide';
  panel.audioContinuationInput.fire('change');
  panel.render();
  assert.equal(target.saved().audio_continuation, 'guide');
  assert.equal(panel.featherInput.disabled, true);
  panel.audioContinuationInput.value = 'freeze';
  panel.audioContinuationInput.fire('change');
  panel.render();
  assert.equal('audio_continuation' in target.saved(), false);
  assert.equal(panel.featherInput.disabled, false);
});

test('vae calibrator strength round-trips in (0, 1] and omits 0 or empty', () => {
  const target = editor({vae_calibrator_strength: 0.5});
  assert.equal(target.saved().vae_calibrator_strength, 0.5);
  const panel = new ChainSettings(target);
  panel.render();
  assert.equal(panel.vaeCalibratorInput.value, '0.5');
  for (const [typed, saved] of [['0.35', 0.35], ['1.5', 1], ['-0.2', undefined], ['0', undefined], ['', undefined]]) {
    panel.vaeCalibratorInput.value = typed;
    panel.vaeCalibratorInput.fire('change');
    assert.equal(target.saved().vae_calibrator_strength, saved, typed);
    assert.equal(panel.vaeCalibratorInput.value, String(saved ?? 0), typed);
    if (saved === undefined) assert.equal('vae_calibrator_strength' in target.saved(), false, typed);
  }
});

test('vae calibrator health badge renders verified, unverified, and missing states from continuity_weights', () => {
  let weights = null;
  let loadCalls = 0;
  const target = editor();
  target.host.continuityWeights = () => weights;
  target.ensureLorasLoaded = () => { loadCalls += 1; };
  const panel = new ChainSettings(target);

  // Unloaded and closed: badge stays hidden and does not eagerly fetch.
  panel.render();
  assert.equal(panel.vaeCalibratorStatusEl.hidden, true);
  assert.equal(loadCalls, 0);

  // Opening ChainSettings triggers lazy LoRA / continuity weights load.
  panel.root.open = true;
  panel.root.fire('toggle');
  assert.equal(loadCalls, 1);

  // Verified bundled weight.
  weights = [{
    filename: 'h3_vae_roundtrip_calibrator_v1.safetensors',
    kind: 'vae_calibrator',
    storage: 'bundled',
    available: true,
    size_bytes: 75304,
    sha256_verified: true,
    compatible_nodes: ['H3C_ContextAVDecode', 'H3C_Timeline'],
  }];
  panel.render();
  assert.equal(panel.vaeCalibratorStatusEl.hidden, false);
  assert.equal(panel.vaeCalibratorStatusEl.textContent, 'Verified');
  assert.match(panel.vaeCalibratorStatusEl.className, /is-verified/);
  assert.match(panel.vaeCalibratorStatusEl.title, /SHA-256 verified/);

  // Present on disk but unverified.
  weights = [{
    filename: 'h3_vae_roundtrip_calibrator_v1.safetensors',
    kind: 'vae_calibrator',
    storage: 'bundled',
    available: true,
    size_bytes: 75304,
    sha256_verified: false,
  }];
  panel.render();
  assert.equal(panel.vaeCalibratorStatusEl.hidden, false);
  assert.equal(panel.vaeCalibratorStatusEl.textContent, 'Unverified');
  assert.match(panel.vaeCalibratorStatusEl.className, /is-warn/);

  // Missing bundled weight.
  weights = [{
    filename: 'h3_vae_roundtrip_calibrator_v1.safetensors',
    kind: 'vae_calibrator',
    storage: 'bundled',
    available: false,
    size_bytes: 75304,
    sha256_verified: false,
  }];
  panel.render();
  assert.equal(panel.vaeCalibratorStatusEl.hidden, false);
  assert.equal(panel.vaeCalibratorStatusEl.textContent, 'Missing');
  assert.match(panel.vaeCalibratorStatusEl.className, /is-missing/);

  // Manifest bumped to v2 resolves by kind === 'vae_calibrator' (preferring bundled) and interpolates filename.
  weights = [
    {
      filename: 'h3_vae_roundtrip_calibrator_ext.safetensors',
      kind: 'vae_calibrator',
      storage: 'external',
      available: false,
      size_bytes: null,
      sha256_verified: false,
    },
    {
      filename: 'h3_vae_roundtrip_calibrator_v2.safetensors',
      kind: 'vae_calibrator',
      storage: 'bundled',
      available: true,
      size_bytes: 80000,
      sha256_verified: true,
    },
  ];
  panel.render();
  assert.equal(panel.vaeCalibratorStatusEl.hidden, false);
  assert.equal(panel.vaeCalibratorStatusEl.textContent, 'Verified');
  assert.match(panel.vaeCalibratorStatusEl.className, /is-verified/);
  assert.match(panel.vaeCalibratorStatusEl.title, /h3_vae_roundtrip_calibrator_v2\.safetensors/);
});

test('the video model is H3 until Magi-2 is chosen, which an older Studio then opens read-only', () => {
  const target = editor({boxes: [{id: 'a', frames: 100, exact: true, prompt: 'One.', seed: 1}]});
  const panel = new ChainSettings(target);
  panel.render();
  assert.equal(panel.modelInput.value, 'h3');
  assert.equal(panel.root.hidden, false);
  assert.equal(panel.modelNote.hidden, true);
  assert.ok(model.droppedFrames(target.state, 0) > 0);
  assert.equal('engine' in target.saved(), false);
  panel.modelInput.value = 'magi2';
  panel.modelInput.dispatchEvent({type: 'change'});
  panel.render();
  assert.equal(target.saved().engine, 'magi2');
  assert.deepEqual(target.saved().requires, [model.ENGINE_FEATURE]);
  assert.equal(panel.root.hidden, true);                             // H3's own settings
  assert.equal(panel.modelNote.hidden, false);
  assert.equal(model.droppedFrames(target.state, 0), 0);
  const reopened = model.parseState(model.serialize(target.state));
  assert.equal(model.isMagi2(reopened), true);
  assert.deepEqual(model.unknownFeatures(reopened), []);
  panel.modelInput.value = 'h3';
  panel.modelInput.dispatchEvent({type: 'change'});
  assert.equal('engine' in target.saved(), false);
  assert.equal('requires' in target.saved(), false);
});
