import test from 'node:test';
import assert from 'node:assert/strict';
import {registerHooks} from 'node:module';
import {installDom} from './fake_dom.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';

installDom();
const {TimelineEditor, TYPING_PAUSE} = await import('../../web/h3c_timeline_editor.mjs');

const file = name => ({filename: `${name}.png`, subfolder: 'h3_previews', type: 'output'});
// What a newer Studio might write: a feature this one doesn't know, fields it doesn't copy, and a converted clip
// whose free endpoint guides this editor would otherwise adopt as soon as it loads.
const NEWER = JSON.stringify({version: 1, prompt: '', requires: ['video-layers-99'], future: {kept: true}, boxes: [
  {id: 'a', frames: 71, exact: true, prompt: 'A walk.', seed: 1, cut: false, flf_refmods: true,
    previews: [{shot: 1000, frame: 0, guide: file('start')}, {shot: 1001, frame: 70, guide: file('end')}]},
  {id: 'b', frames: 71, prompt: 'Two angles.', seed: 1, seed_mode: 'randomize', cut: true,
    layers: [{id: 'l1', prompt: 'The other angle.'}], switch: {at: 0.5, fade: 6}}]});

// The real edit path with drawing stubbed out, loaded from the host the way TimelineHost loads it.
function stub(text = NEWER) {
  const editor = Object.create(TimelineEditor.prototype);
  const host = {text, writes: [], queued: 0, frames: 39, context() { return this.frames; }, read() { return this.text; },
    write(value) { this.writes.push(value); this.text = value; }, changed() {}, async queue() { this.queued += 1; }};
  Object.assign(editor, {
    host, selected: 0, status: null, statusById: new Map(), bridgeById: new Map(), stale: true, followNote: '',
    cast: {changed() {}, render() {}}, replacements: {close() {}}, renders: 0,
    render() { this.renders += 1; }, renderTrack() {}, renderHead() {}, renderPanel() {}, renderPanelInfo() {},
    renderReferenceOverview() {}, inspectClip() {},
  });
  editor.load();
  return editor;
}

test('a Timeline that requires a feature this Studio does not know names it', () => {
  const state = model.parseState(JSON.stringify({requires: ['dialogue-cues-1', 'video-layers-99', 'video-layers-99'], boxes: []}));
  assert.deepEqual(model.unknownFeatures(state), ['video-layers-99']);
});

test('known features or none leave a Timeline editable', () => {
  assert.deepEqual(model.unknownFeatures(model.parseState(JSON.stringify({requires: ['dialogue-cues-1'], boxes: []}))), []);
  assert.deepEqual(model.unknownFeatures(model.parseState('{"boxes":[]}')), []);
});

test('the read-only note names the features and says what to do', () => {
  assert.equal(model.readOnlyNote(['video-layers-99']), 'This Timeline needs a newer H3 Continuity (video-layers-99). '
    + 'It is open read-only so nothing in it is lost; update the node pack to edit or render it.');
  assert.match(model.readOnlyNote(['a-1', 'b-1']), /\(a-1, b-1\)/);
});

test('loading a Timeline from a newer Studio writes nothing and marks it read-only', () => {
  const editor = stub();
  assert.deepEqual(editor.readOnly, ['video-layers-99']);
  assert.deepEqual(editor.host.writes, []);
});

test('a Timeline from a newer Studio is never written by an edit, and the edit is undone', () => {
  const editor = stub();
  const loaded = model.serialize(editor.state);
  const edits = [
    () => { editor.state.boxes[1].prompt = 'Changed.'; editor.commit(); },
    () => editor.addBox(),
    () => editor.duplicate(),
    () => editor.remove(),
    () => { editor.selected = 0; editor.move(1); },
  ];
  for (const edit of edits) {
    edit();
    assert.deepEqual(editor.host.writes, []);
    assert.equal(model.serialize(editor.state), loaded);
    assert.ok(editor.selected < editor.state.boxes.length);
  }
});

test('typing into a read-only Timeline is undone at each key and never written', (t) => {
  t.mock.timers.enable({apis: ['setTimeout']});
  const editor = stub();
  const loaded = model.serialize(editor.state);
  editor.state.boxes[1].prompt = 'T';
  editor.typed();
  assert.equal(model.serialize(editor.state), loaded);
  editor.state.boxes[1].prompt = 'Ty';
  editor.typed();
  t.mock.timers.tick(TYPING_PAUSE);
  assert.deepEqual(editor.host.writes, []);
  assert.equal(model.serialize(editor.state), loaded);
});

test('a new context, or an empty Timeline, does not rewrite a read-only Timeline', () => {
  const editor = stub();
  editor.host.frames = 24;
  editor.contextChanged();
  const empty = stub(JSON.stringify({version: 1, prompt: '', requires: ['video-layers-99'], boxes: []}));
  empty.startIfEmpty();
  assert.deepEqual(editor.host.writes, []);
  assert.deepEqual(empty.host.writes, []);
  assert.equal(empty.state.boxes.length, 0);
});

test('a read-only Timeline queues nothing and keeps its seeds', async () => {
  const editor = stub();
  assert.equal(await editor.submit(1), false);
  editor.selected = 1;
  await editor.queueBox(2);
  assert.equal(editor.host.queued, 0);
  assert.deepEqual(editor.host.writes, []);
  assert.equal(editor.state.boxes[1].seed, 1);
});

function drawnHead(editor) {
  const node = (tag) => document.createElement(tag);
  const readOnlyEl = node('p');
  readOnlyEl.hidden = true;
  Object.assign(editor, {renderHead: TimelineEditor.prototype.renderHead, renderHint: TimelineEditor.prototype.renderHint,
    frameImages: {preparation: {render() {}}}, feedbackEl: node('div'), feedbackButton: node('button'),
    summaryEl: node('span'), addButton: node('button'), renderButton: node('button'), renderNextButton: node('button'),
    seedInput: {validity: {valid: true}}, fullLink: node('a'), fullDownloadLink: node('a'), hintEl: node('p'), readOnlyEl,
    checks: {render() {}}, queuing: false});
  editor.renderHead();
  return editor;
}

test('a notice says why the Timeline is read-only, and add and render are off', () => {
  const editor = drawnHead(stub());
  assert.equal(editor.readOnlyEl.textContent, model.readOnlyNote(['video-layers-99']));
  assert.equal(editor.readOnlyEl.hidden, false);
  assert.equal(editor.addButton.disabled, true);
  assert.equal(editor.renderButton.disabled, true);
  assert.equal(editor.renderNextButton.disabled, true);
});

test('an editable Timeline shows no read-only notice and keeps its hint', () => {
  const editor = drawnHead(stub(JSON.stringify({...JSON.parse(NEWER), requires: ['dialogue-cues-1']})));
  assert.equal(editor.readOnlyEl.hidden, true);
  assert.match(editor.hintEl.textContent, /^Drag a clip/);
  assert.equal(editor.addButton.disabled, false);
});

test('a Timeline that needs only known features still loads, saves and queues as before', async () => {
  const text = JSON.stringify({...JSON.parse(NEWER), requires: ['dialogue-cues-1']});
  const editor = stub(text);
  assert.deepEqual(editor.readOnly, []);
  assert.equal(editor.host.writes.length, 1);
  editor.state.boxes[1].prompt = 'Changed.';
  editor.commit();
  assert.equal(editor.host.writes.length, 2);
  assert.equal(JSON.parse(editor.host.writes.at(-1)).boxes[1].prompt, 'Changed.');
  assert.equal(await editor.submit(1), true);
  assert.equal(editor.host.queued, 1);
});

const {AudioLanes} = await import('../../web/h3c_audio_lanes.mjs');
const {TrackEditor} = await import('../../web/h3c_track_editor.mjs');
const {findAll} = await import('./fake_dom.mjs');

function inDisabledFieldset(el) {
  for (let p = el?.parentNode; p; p = p.parentNode) {
    if (p.tagName === 'FIELDSET' && p.disabled) return true;
  }
  return false;
}

function makeAudioEditor({readOnly = ['video-layers-99'], draftsReady = true, tracksMode = false} = {}) {
  let uploadAudioCalls = 0, uploadWhisperCalls = 0, confirmUnlockCalls = 0, audioInfoCalls = 0;
  const state = {
    version: 1,
    prompt: '',
    requires: [...readOnly],
    boxes: [
      {id: 'a', frames: 71, prompt: 'A walk.', seed: 1, cut: false, ...(tracksMode ? {track: 'v1', start: 0} : {})},
      {id: 'b', frames: 71, prompt: 'Two angles.', seed: 1, cut: true, ...(tracksMode ? {track: 'v1', start: 71} : {})},
    ],
    audio_clips: [{
      slot: 'audio4',
      file: {filename: 'score.wav', subfolder: 'h3_audio', type: 'input'},
      title: 'score.wav',
      start: 0,
      source_start: 0,
      duration: 4,
      source_duration: 6,
      peaks: [0.2, 0.5, 0.8],
      layer: 'music',
      description: 'Ambient strings',
      volume_keyframes: [{t_sec: 0, gain_db: 0}, {t_sec: 2, gain_db: -3}],
      box_windows: {a: {source_start: 0, duration: 2}},
      ...(tracksMode ? {track: 'a1'} : {}),
    }],
    timed_text: {
      version: 1,
      enabled: true,
      sync_audio: false,
      audio_slot: 'audio4',
      start: 0,
      source_start: 0,
      duration: 4,
      direction: 'Bottom captions',
      source_name: 'subs.srt',
      source_sha256: 'a'.repeat(64),
      cues: [{id: 'c1', start: 0, end: 1.5, text: 'Hello world'}],
    },
    ...(tracksMode ? {
      tracks: [
        {id: 'v1', type: 'video', name: 'Video 1'},
        {id: 'a1', type: 'audio', name: 'Audio 1'},
        {id: 'a2', type: 'audio', name: 'Audio 2'},
        {id: 't1', type: 'text', name: 'Text 1'},
      ],
    } : {}),
  };
  const host = {
    connected: () => ({
      images: [],
      audios: [{name: 'audio1', title: 'Wired Mic', mediaFile: {filename: 'mic.wav', subfolder: '', type: 'input'}}],
      videos: [],
      video_audios: [],
    }),
    viewUrl: (f) => `/view?filename=${encodeURIComponent(f.filename)}`,
    context: () => 39,
    undoStep() {},
    async uploadAudio() { uploadAudioCalls += 1; return {file: {filename: 'new.wav', subfolder: 'h3_audio', type: 'input'}, title: 'new.wav', duration: 2, peaks: [0.5]}; },
    async uploadWhisper() { uploadWhisperCalls += 1; },
    async confirmAudioUnlock() { confirmUnlockCalls += 1; return true; },
    async audioInfo() { audioInfoCalls += 1; return {duration: 6, peaks: [0.5]}; },
  };
  let currentReadOnly = [...readOnly];
  let currentDraftsReady = draftsReady;
  const editor = {
    host,
    state,
    selected: 0,
    selectedIds: new Set(['a']),
    laneEl: document.createElement('div'),
    get readOnly() { return currentReadOnly; },
    setReadOnly(next) { currentReadOnly = [...next]; },
    promptDraftsReady: () => currentDraftsReady,
    setDraftsReady(next) { currentDraftsReady = next; },
    box: () => state.boxes[0],
    statusOf: () => null,
    describe: (i) => ({label: `Clip ${i + 1}`, cls: 'pending', title: '', sub: '', warnings: [], problems: []}),
    commit() {},
    typed() {},
    inspect() {},
    inspectClip() {},
    connectedSets: () => new Set(),
    get counts() { return {uploadAudioCalls, uploadWhisperCalls, confirmUnlockCalls, audioInfoCalls}; },
  };
  const FakeElProto = Object.getPrototypeOf(document.createElement('audio'));
  if (typeof FakeElProto.pause !== 'function') FakeElProto.pause = () => {};
  const lanes = new AudioLanes(editor);
  lanes.settings.querySelector = (sel) => findAll(lanes.settings, (n) => n.tagName === sel.toUpperCase())[0] ?? null;
  editor.audioLanes = lanes;
  return {editor, lanes};
}

test('AudioLanes locks mutating header, audio settings, and timed text controls in disabled fieldsets while keeping read-only inspection interactive', () => {
  const {editor, lanes} = makeAudioEditor();
  lanes.render(142, 800);

  // Header import controls are wrapped in disabled fieldsets, while textSelect remains interactive.
  assert.equal(lanes.audioImportFieldset.tagName, 'FIELDSET');
  assert.equal(lanes.audioImportFieldset.disabled, true);
  assert.ok(lanes.audioImportFieldset.contains(lanes.addButton));
  assert.ok(lanes.audioImportFieldset.contains(lanes.connectedSelect));
  assert.ok(lanes.audioImportFieldset.contains(lanes.upload));

  assert.equal(lanes.textImportFieldset.tagName, 'FIELDSET');
  assert.equal(lanes.textImportFieldset.disabled, true);
  assert.ok(lanes.textImportFieldset.contains(lanes.textButton));
  assert.ok(lanes.textImportFieldset.contains(lanes.textUpload));
  assert.equal(inDisabledFieldset(lanes.textSelect), false);
  assert.equal(lanes.textSelect.disabled, false);

  // Audio settings: mutating controls live inside disabled fieldsets; summary, choose, beats, and <audio> stay outside.
  const settingsFieldsets = findAll(lanes.settings, (n) => n.tagName === 'FIELDSET');
  assert.ok(settingsFieldsets.length >= 2);
  assert.ok(settingsFieldsets.every((fs) => fs.disabled === true));

  const choose = findAll(lanes.settings, (n) => n.tagName === 'SELECT' && n.getAttribute('aria-label') === 'Selected audio clip')[0];
  const player = findAll(lanes.settings, (n) => n.tagName === 'AUDIO')[0];
  assert.ok(choose, 'clip selector exists');
  assert.ok(player, 'audio player exists');
  assert.equal(inDisabledFieldset(choose), false);
  assert.equal(choose.disabled, false);
  assert.equal(inDisabledFieldset(lanes.beatButton), false);
  assert.equal(lanes.beatButton.disabled, false);
  assert.equal(inDisabledFieldset(lanes.snapInput), false);
  assert.equal(lanes.snapInput.disabled, false);
  assert.equal(inDisabledFieldset(player), false);

  for (const label of ['Fit to video', 'Remove audio', 'Clear 2 kf']) {
    const btn = findAll(lanes.settings, (n) => n.tagName === 'BUTTON' && n.textContent === label)[0];
    assert.ok(btn, `${label} button exists`);
    assert.equal(inDisabledFieldset(btn), true, `${label} must be inside a disabled fieldset`);
  }
  for (const aria of ['In the full video', 'Locked to the sequence clock', 'Lock audio to clips', 'Plays through bridges',
    'Video start (s)', 'Source in (s)', 'Length (s)', 'Audio description layer', 'Gain (dB)', 'Mute clip', 'Solo clip', 'Audio description for @audio4']) {
    const ctrl = findAll(lanes.settings, (n) => n.getAttribute('aria-label') === aria)[0];
    assert.ok(ctrl, `${aria} control exists`);
    assert.equal(inDisabledFieldset(ctrl), true, `${aria} must be inside a disabled fieldset`);
  }

  // Timed text settings: mutating controls live inside a disabled fieldset; summary and TranscriptPanel search/export/seek stay outside.
  const textFieldsets = findAll(lanes.textSettings, (n) => n.tagName === 'FIELDSET');
  assert.equal(textFieldsets.length, 2);
  assert.ok(textFieldsets.every((fs) => fs.disabled === true));
  assert.equal(lanes.textEditFieldset.disabled, true);
  assert.equal(lanes.transcriptPanel.actionsFieldset.disabled, true);
  const removeTextBtn = findAll(lanes.textSettings, (n) => n.tagName === 'BUTTON' && n.textContent === 'Remove text')[0];
  assert.ok(removeTextBtn && inDisabledFieldset(removeTextBtn));
  for (const aria of ['Enable timed text', 'Sync text to audio', 'Text audio lane', 'Text video start (s)', 'Text direction']) {
    const ctrl = findAll(lanes.textSettings, (n) => n.getAttribute('aria-label') === aria)[0];
    assert.ok(ctrl && inDisabledFieldset(ctrl), `${aria} must be inside a disabled fieldset`);
  }
  assert.equal(inDisabledFieldset(lanes.transcriptPanel.root), false);
  const tp = lanes.transcriptPanel;
  for (const paperBtn of [tp.aiEditBtn, tp.muteBtn, tp.duckBtn, tp.splitBtn]) {
    assert.ok(paperBtn && inDisabledFieldset(paperBtn), 'TranscriptPanel paper-edit button must be inside a disabled fieldset');
  }
  const searchInput = findAll(tp.root, (n) => n.tagName === 'INPUT' && n.classList.contains('h3ctp-search'))[0];
  const wordBtn = findAll(tp.root, (n) => n.tagName === 'BUTTON' && n.classList.contains('h3ctp-word'))[0];
  const clipJumpBtn = findAll(tp.root, (n) => n.tagName === 'BUTTON' && n.classList.contains('h3ctp-clip-jump'))[0];
  assert.ok(searchInput && !inDisabledFieldset(searchInput) && !searchInput.disabled);
  assert.ok(!inDisabledFieldset(tp.exportSrtBtn) && !tp.exportSrtBtn.disabled);
  assert.ok(!inDisabledFieldset(tp.exportVttBtn) && !tp.exportVttBtn.disabled);
  assert.ok(wordBtn && !inDisabledFieldset(wordBtn) && !wordBtn.disabled);
  assert.ok(clipJumpBtn && !inDisabledFieldset(clipJumpBtn) && !clipJumpBtn.disabled);

  // Switching read-only off re-enables all fieldsets immediately (cache keys include read-only state).
  editor.setReadOnly([]);
  lanes.render(142, 800);
  assert.equal(lanes.audioImportFieldset.disabled, false);
  assert.equal(lanes.textImportFieldset.disabled, false);
  assert.equal(lanes.textEditFieldset.disabled, false);
  assert.equal(tp.actionsFieldset.disabled, false);
  assert.ok(findAll(lanes.settings, (n) => n.tagName === 'FIELDSET').every((fs) => fs.disabled === false));
  assert.ok(findAll(lanes.textSettings, (n) => n.tagName === 'FIELDSET').every((fs) => fs.disabled === false));

  // Unready prompt drafts also lock all audio, timed-text, and TranscriptPanel paper-edit fieldsets even while focus is inside TranscriptPanel.
  const prevActive = document.activeElement;
  document.activeElement = searchInput;
  try {
    editor.setDraftsReady(false);
    lanes.render(142, 800);
    assert.equal(lanes.audioImportFieldset.disabled, true);
    assert.equal(lanes.textImportFieldset.disabled, true);
    assert.equal(lanes.textEditFieldset.disabled, true);
    assert.equal(tp.actionsFieldset.disabled, true);
    assert.ok(findAll(lanes.settings, (n) => n.tagName === 'FIELDSET').every((fs) => fs.disabled === true));
    assert.ok(findAll(lanes.textSettings, (n) => n.tagName === 'FIELDSET').every((fs) => fs.disabled === true));
  } finally {
    document.activeElement = prevActive;
  }
});

test('TranscriptPanel paper-edit methods refuse mutations when read-only or promptDraftsReady() is false', () => {
  const {editor, lanes} = makeAudioEditor({readOnly: ['video-layers-99'], draftsReady: true});
  lanes.render(142, 800);
  const tp = lanes.transcriptPanel;
  tp.selectWordRange(0, 0);
  assert.equal(tp.actionsFieldset.disabled, true);

  const before = JSON.stringify(editor.state);
  assert.deepEqual(tp.aiEditSelection(), {routed: 'none', reason: 'readonly'});
  assert.deepEqual(tp.audioPatchSelection('mute'), {routed: 'none', reason: 'readonly'});
  assert.deepEqual(tp.audioPatchSelection('duck', {gainDb: -12}), {routed: 'none', reason: 'readonly'});
  assert.equal(tp.splitAtSelection('auto'), null);
  assert.equal(JSON.stringify(editor.state), before);

  // Also refuse when readOnly is empty but promptDraftsReady() returns false.
  editor.setReadOnly([]);
  editor.setDraftsReady(false);
  tp.selectWordRange(0, 0);
  assert.equal(tp.actionsFieldset.disabled, true);
  assert.deepEqual(tp.aiEditSelection(), {routed: 'none', reason: 'readonly'});
  assert.deepEqual(tp.audioPatchSelection('mute'), {routed: 'none', reason: 'readonly'});
  assert.deepEqual(tp.audioPatchSelection('duck', {gainDb: -12}), {routed: 'none', reason: 'readonly'});
  assert.equal(tp.splitAtSelection('auto'), null);
  assert.equal(JSON.stringify(editor.state), before);
});

test('AudioLanes ignores file drops and blocks setBoxLock without uploads or dialogs when read-only', async () => {
  const {editor, lanes} = makeAudioEditor();
  lanes.render(142, 800);
  const before = JSON.stringify(editor.state);

  const audioFile = {name: 'drop.wav', size: 16, async arrayBuffer() { return new ArrayBuffer(16); }};
  const srtFile = {name: 'drop.srt', size: 32, async arrayBuffer() { return new TextEncoder().encode('1\n00:00:00,000 --> 00:00:01,000\nHi\n').buffer; }};

  let audioPrevented = false;
  lanes.root.dispatchEvent({
    type: 'drop',
    target: lanes.root,
    dataTransfer: {files: [audioFile], types: ['Files']},
    preventDefault() { audioPrevented = true; },
    stopPropagation() {},
  });
  let textPrevented = false;
  lanes.root.dispatchEvent({
    type: 'drop',
    target: lanes.textLane,
    dataTransfer: {files: [srtFile], types: ['Files']},
    preventDefault() { textPrevented = true; },
    stopPropagation() {},
  });
  await new Promise((r) => setTimeout(r, 0));

  assert.equal(audioPrevented, false);
  assert.equal(textPrevented, false);
  assert.equal(editor.counts.uploadAudioCalls, 0);
  assert.equal(editor.counts.uploadWhisperCalls, 0);
  assert.equal(await lanes.setBoxLock(false), false);
  assert.equal(editor.counts.confirmUnlockCalls, 0);
  assert.equal(JSON.stringify(editor.state), before);
});

test('TrackEditor disables empty audio and timed-text lane upload buttons when read-only or drafts are unready', () => {
  const {editor} = makeAudioEditor({readOnly: ['video-layers-99'], tracksMode: true});
  const trackEditor = new TrackEditor(editor);
  trackEditor.render(142);

  const textUploadBtn = findAll(trackEditor.rows, (n) => n.tagName === 'BUTTON' && n.getAttribute('aria-label') === 'Import timed text into Text 1')[0];
  const audioUploadBtn = findAll(trackEditor.rows, (n) => n.tagName === 'BUTTON' && n.getAttribute('aria-label') === 'Add audio to Audio 2')[0];
  assert.ok(textUploadBtn && audioUploadBtn);
  assert.equal(textUploadBtn.disabled, true);
  assert.equal(audioUploadBtn.disabled, true);

  editor.setReadOnly([]);
  editor.setDraftsReady(false);
  trackEditor.render(142);
  assert.equal(findAll(trackEditor.rows, (n) => n.tagName === 'BUTTON' && n.getAttribute('aria-label') === 'Import timed text into Text 1')[0].disabled, true);
  assert.equal(findAll(trackEditor.rows, (n) => n.tagName === 'BUTTON' && n.getAttribute('aria-label') === 'Add audio to Audio 2')[0].disabled, true);

  editor.setDraftsReady(true);
  trackEditor.render(142);
  assert.equal(findAll(trackEditor.rows, (n) => n.tagName === 'BUTTON' && n.getAttribute('aria-label') === 'Import timed text into Text 1')[0].disabled, false);
  assert.equal(findAll(trackEditor.rows, (n) => n.tagName === 'BUTTON' && n.getAttribute('aria-label') === 'Add audio to Audio 2')[0].disabled, false);
});

const hostComfyMock = globalThis.__h3cReadOnlyHostMock = {
  fetchCalls: [],
  fetchHandler: null,
  confirmCalls: 0,
  reset() {
    this.fetchCalls = [];
    this.fetchHandler = null;
    this.confirmCalls = 0;
  },
};

registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier.endsWith('/scripts/app.js')) return {shortCircuit: true, url: 'h3c-readonly-mock://app.js'};
    if (specifier.endsWith('/scripts/api.js')) return {shortCircuit: true, url: 'h3c-readonly-mock://api.js'};
    return nextResolve(specifier, context);
  },
  load(url, context, nextLoad) {
    if (url === 'h3c-readonly-mock://app.js') {
      return {
        shortCircuit: true,
        format: 'module',
        source: `
          const m = globalThis.__h3cReadOnlyHostMock;
          export const app = {
            rootGraph: null,
            graph: null,
            canvas: { pause_rendering: false, setDirty() {} },
            ui: { settings: { getSettingValue() { return false; }, setSettingValue() {} } },
            extensionManager: { dialog: { async confirm() { m.confirmCalls += 1; return true; } } },
            registerExtension() {},
            graphToPrompt: async () => ({output: {}, workflow: {nodes: []}}),
          };
        `,
      };
    }
    if (url === 'h3c-readonly-mock://api.js') {
      return {
        shortCircuit: true,
        format: 'module',
        source: `
          const m = globalThis.__h3cReadOnlyHostMock;
          export const api = {
            clientId: 'test-readonly',
            apiURL(path) { return path; },
            addEventListener() {},
            removeEventListener() {},
            async fetchApi(url, options = {}) {
              m.fetchCalls.push({url, options});
              if (m.fetchHandler) return m.fetchHandler(url, options);
              return { ok: true, status: 200, json: async () => ({ok: true}), text: async () => '{"ok":true}' };
            },
          };
        `,
      };
    }
    return nextLoad(url, context);
  },
});

const {TimelineHost} = await import('../../web/h3c_timeline.js');

function makeReadOnlyHost({withProject = false} = {}) {
  const host = Object.create(TimelineHost.prototype);
  host.widget = {value: NEWER};
  host.node = {properties: {}};
  host.project = withProject ? {project: {timeline: {}}} : null;
  return host;
}

test('TimelineHost uploadAudio, uploadWhisper, uploadProjectAsset, and confirmAudioUnlock block read-only timelines without network requests or dialogs', async () => {
  hostComfyMock.reset();
  const note = model.readOnlyNote(['video-layers-99']);
  const audioFile = new File(['abc'], 'clip.wav', {type: 'audio/wav'});
  const srtFile = new File(['1\n00:00:00,000 --> 00:00:01,000\nHi\n'], 'sub.srt', {type: 'text/plain'});

  for (const withProject of [false, true]) {
    const host = makeReadOnlyHost({withProject});
    await assert.rejects(() => host.uploadAudio(audioFile), {message: note});
    await assert.rejects(() => host.uploadWhisper(srtFile, 'a'.repeat(64)), {message: note});
    await assert.rejects(() => host.uploadProjectAsset(audioFile, 'audio'), {message: note});
    assert.equal(await host.confirmAudioUnlock(), false);
  }
  assert.equal(hostComfyMock.fetchCalls.length, 0);
  assert.equal(hostComfyMock.confirmCalls, 0);
});

test('TimelineHost.registerProjectFiles uses internal _uploadProjectAsset without opening an async bypass window on public uploadProjectAsset', async () => {
  hostComfyMock.reset();
  const note = model.readOnlyNote(['video-layers-99']);
  const host = makeReadOnlyHost({withProject: true});

  let releaseUpload;
  const uploadStarted = new Promise((resolve) => {
    hostComfyMock.fetchHandler = async (url) => {
      if (url.startsWith('/view?')) {
        return {ok: true, status: 200, blob: async () => new Blob(['audio-bytes'], {type: 'audio/wav'})};
      }
      if (url === '/h3c/api/v1/assets') {
        resolve();
        await new Promise((r) => { releaseUpload = r; });
        return {
          ok: true,
          status: 200,
          text: async () => JSON.stringify({
            id: 'asset-1',
            files: {audio: {filename: 'score.wav', subfolder: 'h3_audio', type: 'input'}},
          }),
        };
      }
      return {ok: true, status: 200, text: async () => '{}', json: async () => ({})};
    };
  });

  const body = {
    timeline: {
      version: 1,
      requires: ['video-layers-99'],
      audio_clips: [{slot: 'audio4', file: {filename: 'score.wav', subfolder: 'h3_audio', type: 'input'}}],
      boxes: [],
    },
    assets: [],
  };

  const regPromise = host.registerProjectFiles(body);
  await uploadStarted;

  // While registerProjectFiles is awaiting an internal asset upload, public uploadProjectAsset MUST still reject!
  const injectedFile = new File(['evil'], 'injected.wav', {type: 'audio/wav'});
  await assert.rejects(() => host.uploadProjectAsset(injectedFile, 'audio'), {message: note});
  await assert.rejects(() => host.uploadAudio(injectedFile), {message: note});

  releaseUpload();
  await regPromise;
  // Exactly one /h3c/api/v1/assets upload occurred (from registerProjectFiles, none from the blocked public calls).
  const assetUploads = hostComfyMock.fetchCalls.filter((c) => c.url === '/h3c/api/v1/assets');
  assert.equal(assetUploads.length, 1);
});

