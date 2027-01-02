import test from 'node:test';
import assert from 'node:assert/strict';
import {buttonNamed, findAll, installDom} from './fake_dom.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
import {BridgePanel} from '../../web/h3c_bridges.mjs';
import {DialoguePanel} from '../../web/h3c_dialogue.mjs';

installDom();

const wav = {type: 'input', filename: 'line.wav', subfolder: ''};
const output = (filename) => ({filename, subfolder: 'h3_sequences/s', type: 'output', v: '1'});
const clip = (extra = {}) => ({slot: 'audio1', file: wav, title: 'Line', start: 0, source_start: 0, duration: 30,
  source_duration: 30, ...extra});
const swap = {before: 'b', mode: 'replace', left: 14, right: 15, seed: 7, prompt: 'A turn.', review: 'k1'};

function state(extra = {}) {
  return model.parseState(JSON.stringify({version: 1, prompt: 'A street.', boxes: [
    {id: 'a', frames: 107, prompt: 'One.', seed: 1},
    {id: 'b', frames: 107, prompt: 'Two.', seed: 2, cut: true}], ...extra}));
}

function replacementItem(extra = {}) {
  return {box: 'b', mode: 'replace', status: 'done',
    region: {join: 107, start: 93, end: 122, left: 14, right: 15, frames: 29, before: ['a', 93, 107], after: ['b', 0, 15]},
    region_key: 'k1', reviewed: true, options: [[29, [10, 11, 12, 13, 14]]], proposal: [29, 14],
    protected: [{kind: 'on_screen', id: 'c1', start: 80, end: 92, speaker: 'Mara', text: 'Hello there.', checked: true}],
    candidates: [{candidate: 'n1', created: '2026-11-03T11:00:00', seed: 7, state: 'current', recipe: true, left: 14,
      right: 15, frames: 29, video: output('n1.mp4'),
      preview: {file: output('n1-context.mp4'), original: output('n1-original.mp4'), frames: 77, region: [24, 53], fps: 24}}],
    selected: null, selection: 'none', plays: false, takes: {a: 'take-a', b: 'take-b'}, ...extra};
}

function editor(value, status, extra = {}) {
  const events = [];
  const target = {state: value, selected: 1, stale: false, status, queuing: false, commits: 0, undoSteps: 0, events,
    readOnly: [],
    host: {projectAttached: false, context: () => 25, viewUrl: (file) => `/view?filename=${file.filename}`,
      undoStep() { target.undoSteps += 1; events.push('undoStep'); }},
    box() { return this.state.boxes[this.selected]; },
    statusOf(box) { return this.status.boxes.find((item) => item.id === box?.id); },
    bridgeStatusOf(id) { return this.status.bridges?.find((item) => item.box === id); },
    commit(renderPanel = true) {
      if (this.readOnly?.length) return false;
      this.commits += 1;
      events.push(`commit:${renderPanel}`);
      return true;
    },
    queueBridge() { this.queued = true; },
    ...extra};
  return target;
}

const done = [{id: 'a', status: 'done'}, {id: 'b', status: 'done'}];

test('a replacement with a rendered candidate offers review, playback and selection', () => {
  const value = state({bridges: [swap]});
  const target = editor(value, {ok: true, boxes: done, bridges: [replacementItem()], full_video: output('full.mp4')});
  const panel = new BridgePanel(target);
  panel.render();
  assert.equal(panel.titleEl.textContent, 'Replacement before clip 2');
  assert.equal(panel.stateEl.textContent, 'Review the candidates, then select one or keep the original cut.');
  assert.equal(panel.renderButton.textContent, 'Render candidate');
  assert.equal(panel.renderButton.disabled, false);
  assert.equal(panel.confirmButton.textContent, 'Region confirmed ✓');
  assert.equal(panel.confirmButton.disabled, true);
  assert.equal(panel.suggestButton.hidden, true);
  assert.equal(panel.allowedEl.textContent, 'Allowed before the cut for 29 frames: 10–14.');
  assert.match(panel.regionEl.textContent, /^Replaces clip 1 frames 93–106 and clip 2 frames 0–14/);
  assert.equal(panel.protectedEl.children.length, 1);
  assert.equal(panel.playButton.hidden, true);

  const played = [];
  panel.root.addEventListener('h3c-play-candidate', (event) => played.push(event.detail));
  panel.root.addEventListener('h3c-play-region', (event) => played.push(event.detail));
  buttonNamed(panel.candidatesEl, 'In context').click();
  buttonNamed(panel.candidatesEl, 'Original').click();
  panel.previewButton.click();
  assert.deepEqual(played, [
    {box: 'b', file: output('n1-context.mp4'), label: 'Candidate 1 before clip 2 · in context'},
    {box: 'b', file: output('n1-original.mp4'), label: 'Candidate 1 before clip 2 · original cut'},
    {start: (93 - 24) / 24, end: (122 + 24) / 24}]);

  buttonNamed(panel.candidatesEl, 'Select').click();
  assert.equal(value.bridges[0].selected, 'n1');
  assert.equal(target.commits, 1);
  panel.render();
  assert.equal(buttonNamed(panel.candidatesEl, 'Selected').disabled, true);
  assert.equal(panel.useOriginalButton.hidden, false);
  panel.useOriginalButton.click();
  assert.equal('selected' in value.bridges[0], false);
});

test('a candidate is selectable only once its region is confirmed and it is current', () => {
  const value = state({bridges: [{...swap, review: undefined}]});
  const stale = replacementItem({status: 'review', reviewed: false, note: 'confirm the region before rendering a candidate',
    candidates: [{...replacementItem().candidates[0], state: 'stale'}]});
  const panel = new BridgePanel(editor(value, {ok: true, boxes: done, bridges: [stale]}));
  panel.render();
  assert.equal(buttonNamed(panel.candidatesEl, 'Select').disabled, true);
  assert.equal(panel.confirmButton.disabled, false);
  assert.equal(panel.renderButton.disabled, true);
  assert.equal(panel.stateEl.textContent, 'Confirm the region before rendering a candidate. The full video plays the original cut.');
  panel.confirmButton.click();
  assert.equal(value.bridges[0].review, 'k1');
});

test('a project attached through the API leaves candidate renders to the graph', () => {
  const target = editor(state({bridges: [{...swap}]}), {ok: true, boxes: done, bridges: [replacementItem({status: 'next'})]});
  target.host.projectAttached = true;
  const panel = new BridgePanel(target);
  panel.render();
  assert.equal(panel.renderButton.disabled, true);
  assert.match(panel.renderButton.title, /through the API/);
});

test('while the status catches up a replacement says it is waiting', () => {
  const target = editor(state({bridges: [{...swap}]}), {ok: true, boxes: done, bridges: [replacementItem()]});
  target.stale = true;
  const panel = new BridgePanel(target);
  panel.render();
  assert.equal(panel.stateEl.textContent, "Waiting for the Timeline's status.");
  assert.equal(panel.renderButton.disabled, true);
  assert.equal(panel.candidatesEl.hidden, true);
});

test('protecting footage writes an observed mark on the take the box plays', () => {
  const value = state({bridges: [{...swap}]});
  const panel = new BridgePanel(editor(value, {ok: true, boxes: done, bridges: [replacementItem()]}));
  panel.render();
  panel.protectBox.value = 'b';
  panel.protectFrom.value = '';
  panel.protectTo.value = '2';
  buttonNamed(panel.protectForm, 'Protect').click();
  assert.match(panel.protectMessage.textContent, /^Choose a range inside clip 2/);
  panel.protectFrom.value = '1';
  panel.protectLabel.value = ' door slam ';
  buttonNamed(panel.protectForm, 'Protect').click();
  assert.equal(panel.protectMessage.textContent, '');
  assert.deepEqual(value.dialogue.observed, [{id: 'o1', box: 'b', take: 'take-b', start: 24, end: 48, label: 'door slam'}]);
});

test('a locked recording turns Insert off and Replace adds a replacement', () => {
  const value = state({audio_clips: [clip({locked: true, in_full_video: true})]});
  const panel = new BridgePanel(editor(value, {ok: true, boxes: done, bridges: []}));
  panel.render();
  assert.equal(panel.field.hidden, false);
  assert.equal(panel.editButton.disabled, false);
  assert.equal(panel.flf2vaButton.disabled, true);
  assert.equal(panel.insertButton.disabled, true);
  assert.match(panel.insertButton.title, /^A locked recording keeps its place/);
  assert.equal(panel.replaceButton.disabled, false);
  panel.replaceButton.click();
  assert.deepEqual(value.bridges.map(({before, mode, left, right}) => ({before, mode, left, right})),
    [{before: 'b', mode: 'replace', left: 14, right: 15}]);
});

const OFF = 'replacement bridges are switched off';

test('while legacy replacement is unavailable a locked recording offers In-Place Replace (0s)', () => {
  const value = state({audio_clips: [clip({locked: true, in_full_video: true})]});
  const panel = new BridgePanel(editor(value, {ok: true, boxes: done, bridges: [], replacement_unavailable: OFF}));
  panel.render();
  assert.equal(panel.replaceButton.hidden, true);
  assert.equal(panel.editButton.disabled, false);
  assert.equal(panel.flf2vaButton.disabled, true);
  assert.equal(panel.insertButton.disabled, true);
  assert.match(panel.insertButton.title, /^A locked recording keeps its place/);
  assert.equal(panel.hint.hidden, false);
  assert.match(panel.hint.textContent, /In-Place Replace \(0s\)/);
});

test('while legacy replacement is unavailable an unlocked cut offers all three Join Bridge modes', () => {
  const panel = new BridgePanel(editor(state(), {ok: true, boxes: done, bridges: [], replacement_unavailable: OFF}));
  panel.render();
  assert.equal(panel.replaceButton.hidden, true);
  assert.equal(panel.editButton.disabled, false);
  assert.equal(panel.flf2vaButton.disabled, false);
  assert.equal(panel.insertButton.disabled, false);
  assert.equal(panel.hint.hidden, true);
});

test('an unavailable legacy replacement says why, offers migration to In-Place Replace (0s), and allows removal', () => {
  const value = state({bridges: [{...swap, selected: 'n1'}]});
  const panel = new BridgePanel(editor(value, {ok: true, boxes: done, replacement_unavailable: OFF,
    bridges: [replacementItem({status: 'unavailable', note: OFF, selected: 'n1', selection: 'current'})]}));
  panel.render();
  assert.equal(panel.stateEl.textContent, 'Replacement bridges are switched off.');
  assert.equal(panel.renderButton.disabled, true);
  assert.equal(panel.renderButton.title, 'Replacement bridges are switched off.');
  assert.equal(panel.replaceRoot.hidden, true);
  assert.equal(panel.migrationEl.hidden, false);
  const legacyOpt = panel.modeSelect.options.find((opt) => opt.value === 'replace');
  assert.equal(legacyOpt.disabled, true);
  panel.removeButton.click();
  assert.deepEqual(value.bridges, []);
});

test('an insertion keeps its controls and says why it waits', () => {
  const value = state();
  const panel = new BridgePanel(editor(value, {ok: true, boxes: [{id: 'a', status: 'done'}, {id: 'b', status: 'next'}], bridges: []}));
  panel.render();
  assert.equal(panel.insertButton.disabled, true);
  assert.equal(panel.editButton.disabled, true);
  assert.equal(panel.flf2vaButton.disabled, true);
  assert.equal(panel.hint.textContent, 'Render clip 2 first.');
  assert.equal(panel.replaceButton.disabled, false);
});

test('the dialogue panel lists cues with the server check and locks a recording', () => {
  const cue = {id: 'c1', recording: {slot: 'audio1', file: wav}, start: 1, end: 2, text: 'Hello there.', speaker: 'Mara',
    portrayal: 'on_screen'};
  const value = state({audio_clips: [clip({in_full_video: true})], dialogue: {version: 1, cues: [cue]}});
  const target = editor(value, {ok: true, boxes: done, dialogue: {cues: [
    {id: 'c1', slot: 'audio1', state: 'bound', aligned: false, placed: true, cut: false, sequence: [1, 2], frames: [24, 48],
      segments: []}]}});
  const panel = new DialoguePanel(target);
  panel.render();
  assert.equal(panel.root.hidden, false);
  assert.equal(panel.summary.textContent, 'Dialogue cues · 1, 0 checked');
  assert.equal(panel.list.children.length, 1);
  assert.match(panel.list.textContent, /Not checked · plays 1\.00–2\.00 s in the video\./);
  assert.equal(panel.lockButton.hidden, false);
  panel.lockButton.click();
  assert.equal(value.audio_clips[0].locked, true);

  const words = findAll(panel.draftEl, (node) => node.tagName === 'TEXTAREA')[0];
  words.value = 'Over here.';
  words.fire('input');
  buttonNamed(panel.draftEl, 'Add cue').click();
  assert.deepEqual(value.dialogue.cues.map((item) => [item.id, item.text]), [['c1', 'Hello there.'], ['c2', 'Over here.']]);
});

test('checking a cue whose recording changed binds it to the new file', async () => {
  const fresh = {type: 'input', filename: 'take2.wav', subfolder: ''};
  const cue = {id: 'c1', recording: {slot: 'audio1', file: wav}, start: 1, end: 2, text: 'Hello there.', speaker: 'Mara',
    portrayal: 'on_screen', aligned: 'an older key'};
  const value = state({audio_clips: [clip({file: fresh})], dialogue: {version: 1, cues: [cue]}});
  const target = editor(value, {ok: true, boxes: done, dialogue: {cues: [
    {id: 'c1', slot: 'audio1', state: 'changed', aligned: true, placed: false, cut: false, sequence: null, frames: null,
      segments: []}]}});
  const panel = new DialoguePanel(target);
  panel.render();
  const checkbox = () => findAll(panel.list, (node) => node.getAttribute('aria-label') === 'Cue c1 checked against the recording')[0];
  assert.equal(checkbox().checked, false);
  checkbox().checked = true;
  checkbox().fire('change');
  for (let tries = 0; tries < 100 && !target.commits; tries += 1) await new Promise((resolve) => setTimeout(resolve, 5));
  assert.equal(target.commits, 1);
  assert.deepEqual(value.dialogue.cues[0].recording, {slot: 'audio1', file: fresh});
  assert.notEqual(value.dialogue.cues[0].aligned, 'an older key');
});

test('editing a cue reconciles rows in place, preserves focus across Tab, keeps draft inputs mounted, and reverts invalid edits', () => {
  const cue = {id: 'c1', recording: {slot: 'audio1', file: wav}, start: 1, end: 3, text: 'Hello there.', speaker: 'Mara',
    portrayal: 'on_screen'};
  const value = state({audio_clips: [clip({in_full_video: true})], dialogue: {version: 1, cues: [cue]}});
  const status = {ok: true, boxes: done, dialogue: {cues: [
    {id: 'c1', slot: 'audio1', state: 'bound', aligned: false, placed: true, cut: false, sequence: [1, 3], frames: [24, 72],
      segments: []}]}};
  const target = editor(value, status);
  const panel = new DialoguePanel(target);
  panel.render();

  const row = panel.list.children[0];
  const startInput = findAll(panel.list, (node) => node.getAttribute('aria-label') === 'Cue c1 start')[0];
  const endInput = findAll(panel.list, (node) => node.getAttribute('aria-label') === 'Cue c1 end')[0];
  const draftWords = findAll(panel.draftEl, (node) => node.getAttribute('aria-label') === 'New cue words')[0];

  // Simulate user editing start, pressing Tab so focus moves to end, and typing in end before start's change commits.
  startInput.value = '1.5';
  document.activeElement = endInput;
  endInput.value = '2.75';
  startInput.fire('change');

  assert.equal(value.dialogue.cues[0].start, 1.5);
  assert.equal(panel.list.children[0] === row, true, 'existing cue row node should remain mounted');
  assert.equal(panel.list.contains(endInput), true, 'focused end input should remain attached to panel.list');
  assert.equal(document.activeElement === endInput, true, 'focus should stay on Cue c1 end');
  assert.equal(endInput.value, '2.75', 'focused input value should not be overwritten by reconciliation');
  assert.equal(
    findAll(panel.draftEl, (node) => node.getAttribute('aria-label') === 'New cue words')[0] === draftWords,
    true,
    'draft inputs should remain mounted when slot and read-only state are unchanged',
  );

  // Validation rejection reverts the focused invalid input in place without committing.
  const commitsBefore = target.commits;
  const undoStepsBefore = target.undoSteps;
  document.activeElement = startInput;
  startInput.value = '9';
  startInput.fire('change');
  assert.equal(target.commits, commitsBefore);
  assert.equal(target.undoSteps, undoStepsBefore);
  assert.equal(startInput.value, '1.5', 'rejected edit should revert the focused input');
  assert.match(panel.message.textContent, /end after its start/i);

  document.activeElement = null;
});

test('every dialogue mutation brackets editor.commit() with host.undoStep()', async () => {
  const cue = {id: 'c1', recording: {slot: 'audio1', file: wav}, start: 1, end: 2, text: 'Hello there.', speaker: 'Mara',
    portrayal: 'on_screen'};
  const value = state({audio_clips: [clip({in_full_video: true})], dialogue: {version: 1, cues: [cue]}});
  const target = editor(value, {ok: true, boxes: done, dialogue: {cues: [
    {id: 'c1', slot: 'audio1', state: 'bound', aligned: false, placed: true, cut: false, sequence: [1, 2], frames: [24, 48],
      segments: []}]}});
  const panel = new DialoguePanel(target);
  panel.render();

  // 1. lock()
  target.events.length = 0;
  panel.lockButton.click();
  assert.deepEqual(target.events, ['undoStep', 'commit:true', 'undoStep']);

  // 2. add() via Add cue
  target.events.length = 0;
  const words = findAll(panel.draftEl, (node) => node.getAttribute('aria-label') === 'New cue words')[0];
  words.value = 'Second line.';
  words.fire('input');
  buttonNamed(panel.draftEl, 'Add cue').click();
  assert.deepEqual(target.events, ['undoStep', 'commit:true', 'undoStep']);
  assert.match(panel.message.textContent, /^Added 1 cue from the form/);

  // 3. edit()
  target.events.length = 0;
  const speaker = findAll(panel.list, (node) => node.getAttribute('aria-label') === 'Cue c1 speaker')[0];
  speaker.value = 'Elena';
  speaker.fire('change');
  assert.deepEqual(target.events, ['undoStep', 'commit:false', 'undoStep']);
  assert.equal(value.dialogue.cues[0].speaker, 'Elena');

  // 4. checked handler
  target.events.length = 0;
  const checkbox = findAll(panel.list, (node) => node.getAttribute('aria-label') === 'Cue c1 checked against the recording')[0];
  checkbox.checked = true;
  checkbox.fire('change');
  for (let tries = 0; tries < 100 && target.events.length < 3; tries += 1) await new Promise((resolve) => setTimeout(resolve, 5));
  assert.deepEqual(target.events, ['undoStep', 'commit:false', 'undoStep']);

  // 5. Remove
  target.events.length = 0;
  buttonNamed(panel.list.children[0], 'Remove').click();
  assert.deepEqual(target.events, ['undoStep', 'commit:true', 'undoStep']);
  assert.deepEqual(value.dialogue.cues.map((item) => item.id), ['c2']);
});

test('read-only timelines disable dialogue edit controls, keep inspection enabled, and block all writes and false confirmations', async () => {
  const cue = {id: 'c1', recording: {slot: 'audio1', file: wav}, start: 1, end: 2, text: 'Hello there.', speaker: 'Mara',
    portrayal: 'on_screen'};
  const value = state({
    boxes: [
      {id: 'a', frames: 107, prompt: 'Mara says: <d>Hello there.</d>', seed: 1},
      {id: 'b', frames: 107, prompt: 'Two.', seed: 2, cut: true},
    ],
    audio_clips: [clip({in_full_video: true})],
    dialogue: {version: 1, cues: [cue]},
  });
  const target = editor(value, {ok: true, boxes: done, dialogue: {cues: [
    {id: 'c1', slot: 'audio1', state: 'bound', aligned: false, placed: true, cut: false, sequence: [1, 2], frames: [24, 48],
      segments: []}]}});
  const panel = new DialoguePanel(target);
  panel.render();

  // Confirm an editable write sets a confirmation message first, then switching to read-only clears it and disables controls.
  const draftWords = findAll(panel.draftEl, (node) => node.getAttribute('aria-label') === 'New cue words')[0];
  draftWords.value = 'Before lock.';
  draftWords.fire('input');
  buttonNamed(panel.draftEl, 'Add cue').click();
  assert.match(panel.message.textContent, /^Added 1 cue from the form/);

  const snapshot = JSON.stringify(value);
  target.commits = 0;
  target.undoSteps = 0;
  target.readOnly = ['newer-studio-feature'];
  // Even with an input focused, switching to read-only updates disabled states immediately via the render signature.
  const startInput = findAll(panel.list, (node) => node.getAttribute('aria-label') === 'Cue c1 start')[0];
  document.activeElement = startInput;
  panel.render();
  document.activeElement = null;

  assert.equal(panel.importButton.disabled, true);
  assert.equal(panel.storyButton.disabled, true);
  assert.equal(panel.lockButton.disabled, true);
  assert.equal(buttonNamed(panel.draftEl, 'Add cue').disabled, true);
  assert.equal(buttonNamed(panel.list.children[0], 'Remove').disabled, true);
  assert.equal(panel.slotSelect.disabled, false, 'slotSelect must remain enabled in read-only mode');
  assert.equal(buttonNamed(panel.list.children[0], '▶').disabled, false, 'cue audition button must remain enabled in read-only mode');

  for (const control of findAll(panel.list, (node) => ['INPUT', 'SELECT', 'TEXTAREA'].includes(node.tagName))) {
    assert.equal(control.disabled, true, `${control.getAttribute('aria-label')} must be disabled in read-only mode`);
  }
  for (const control of findAll(panel.draftEl, (node) => ['INPUT', 'SELECT', 'TEXTAREA'].includes(node.tagName))) {
    assert.equal(control.disabled, true, `${control.getAttribute('aria-label')} must be disabled in read-only mode`);
  }
  assert.doesNotMatch(panel.message.textContent, /^Added /);
  assert.match(panel.message.textContent, /read-only/i);

  // Triggering every write handler directly in read-only mode performs zero state writes and zero confirmation messages.
  panel.add({cues: [{...cue, id: 'c9'}], skipped: 0}, 'the form');
  panel.lock();
  panel.fromStory();
  panel.edit(0, (copy) => { copy.text = 'Mutated'; });
  const checkbox = findAll(panel.list, (node) => node.getAttribute('aria-label') === 'Cue c1 checked against the recording')[0];
  checkbox.checked = true;
  checkbox.fire('change');
  buttonNamed(panel.list.children[0], 'Remove').dispatchEvent({type: 'click', bubbles: true, preventDefault() {}});
  buttonNamed(panel.draftEl, 'Add cue').dispatchEvent({type: 'click', bubbles: true, preventDefault() {}});
  await new Promise((resolve) => setTimeout(resolve, 10));

  assert.equal(JSON.stringify(value), snapshot, 'read-only mode must never mutate editor.state');
  assert.equal(target.commits, 0);
  assert.equal(target.undoSteps, 0);
  assert.doesNotMatch(panel.message.textContent, /^Added /);

  // Switching back to editable re-enables controls and clears the read-only notice.
  target.readOnly = [];
  panel.render();
  assert.equal(panel.importButton.disabled, false);
  assert.equal(panel.lockButton.disabled, false);
  assert.equal(buttonNamed(panel.draftEl, 'Add cue').disabled, false);
  assert.equal(panel.message.textContent, '');

  // If editor.commit() returns false, add() must not write a success message and must roll back state without trailing undoStep.
  const beforeReject = JSON.stringify(value);
  target.events.length = 0;
  target.commit = (renderPanel = true) => { target.events.push(`commit:${renderPanel}`); return false; };
  assert.equal(panel.add({cues: [{...cue, id: 'c10'}], skipped: 0}, 'the form'), false);
  assert.equal(panel.message.textContent, '');
  assert.equal(JSON.stringify(value), beforeReject, 'rejected add() must roll back state.dialogue');
  assert.deepEqual(target.events, ['undoStep', 'commit:true']);
});

test('commit() === false rolls back state and DOM without trailing undoStep, and void commit() stubs succeed', async () => {
  const cue = {id: 'c1', recording: {slot: 'audio1', file: wav}, start: 1, end: 2, text: 'Hello there.', speaker: 'Mara',
    portrayal: 'on_screen'};
  const value = state({audio_clips: [clip({in_full_video: true})], dialogue: {version: 1, cues: [cue]}});
  const target = editor(value, {ok: true, boxes: done, dialogue: {cues: [
    {id: 'c1', slot: 'audio1', state: 'bound', aligned: false, placed: true, cut: false, sequence: [1, 2], frames: [24, 48],
      segments: []}]}});
  const panel = new DialoguePanel(target);
  panel.render();

  const rejectCommit = (renderPanel = true) => {
    target.events.push(`commit:${renderPanel}`);
    return false;
  };
  const acceptCommit = (renderPanel = true) => {
    target.commits += 1;
    target.events.push(`commit:${renderPanel}`);
    return true;
  };

  // 1. Draft Add cue rejected: rolls back state.dialogue, preserves draft without aliasing, and retry does not duplicate.
  target.commit = rejectCommit;
  target.events.length = 0;
  const draftWords = findAll(panel.draftEl, (node) => node.getAttribute('aria-label') === 'New cue words')[0];
  draftWords.value = 'Draft one.';
  draftWords.fire('input');
  buttonNamed(panel.draftEl, 'Add cue').click();
  assert.deepEqual(target.events, ['undoStep', 'commit:true']);
  assert.deepEqual(value.dialogue.cues.map((item) => item.id), ['c1']);
  assert.equal(draftWords.value, 'Draft one.');
  assert.equal(panel.message.textContent, '');

  // Further edit on draft and retry with commit() succeeding adds exactly one cue.
  draftWords.value = 'Draft revised.';
  draftWords.fire('input');
  target.commit = acceptCommit;
  target.events.length = 0;
  buttonNamed(panel.draftEl, 'Add cue').click();
  assert.deepEqual(target.events, ['undoStep', 'commit:true', 'undoStep']);
  assert.deepEqual(value.dialogue.cues.map((item) => [item.id, item.text]), [
    ['c1', 'Hello there.'],
    ['c2', 'Draft revised.'],
  ]);
  assert.equal(draftWords.value, '');

  // 2. edit() rejected: rolls back state and reverts focused input value via forceValues.
  target.commit = rejectCommit;
  target.events.length = 0;
  const speaker = findAll(panel.list, (node) => node.getAttribute('aria-label') === 'Cue c1 speaker')[0];
  document.activeElement = speaker;
  speaker.value = 'Rejected';
  speaker.fire('change');
  document.activeElement = null;
  assert.deepEqual(target.events, ['undoStep', 'commit:false']);
  assert.equal(value.dialogue.cues[0].speaker, 'Mara');
  assert.equal(speaker.value, 'Mara');

  // 3. checked handler rejected: rolls back state and reverts checkbox.
  target.events.length = 0;
  const checkbox = findAll(panel.list, (node) => node.getAttribute('aria-label') === 'Cue c1 checked against the recording')[0];
  checkbox.checked = true;
  checkbox.fire('change');
  for (let tries = 0; tries < 100 && target.events.length < 2; tries += 1) await new Promise((resolve) => setTimeout(resolve, 5));
  assert.deepEqual(target.events, ['undoStep', 'commit:false']);
  assert.equal(value.dialogue.cues[0].aligned, undefined);
  assert.equal(checkbox.checked, false);

  // 4. Remove rejected: rolls back removed cue.
  target.events.length = 0;
  buttonNamed(panel.list.children[0], 'Remove').click();
  assert.deepEqual(target.events, ['undoStep', 'commit:true']);
  assert.deepEqual(value.dialogue.cues.map((item) => item.id), ['c1', 'c2']);

  // 5. lock() rejected: rolls back clip.locked.
  target.events.length = 0;
  panel.lockButton.click();
  assert.deepEqual(target.events, ['undoStep', 'commit:true']);
  assert.equal('locked' in value.audio_clips[0], false);

  // 6. void commit() stub (returns undefined) is treated as committed.
  target.events.length = 0;
  target.commit = (renderPanel = true) => { target.events.push(`commit:${renderPanel}`); };
  assert.equal(panel.add({cues: [{...cue, id: 'c3', text: 'Void commit.'}], skipped: 0}, 'the form'), true);
  assert.deepEqual(target.events, ['undoStep', 'commit:true', 'undoStep']);
  assert.match(panel.message.textContent, /^Added 1 cue from the form/);
});

test('focused portrayal select and checked checkbox reconcile on Studio Undo and async checked aborts revert UI', async () => {
  const cue = {id: 'c1', recording: {slot: 'audio1', file: wav}, start: 1, end: 2, text: 'Hello there.', speaker: 'Mara',
    portrayal: 'voiceover', aligned: 'abc'};
  const value = state({audio_clips: [clip({in_full_video: true})], dialogue: {version: 1, cues: [cue]}});
  const status = {ok: true, boxes: done, dialogue: {cues: [
    {id: 'c1', slot: 'audio1', state: 'bound', aligned: true, placed: true, cut: false, sequence: [1, 2], frames: [24, 48],
      segments: []}]}};
  const target = editor(value, status);
  const panel = new DialoguePanel(target);
  panel.render();

  const portrayal = findAll(panel.list, (node) => node.getAttribute('aria-label') === 'Cue c1 portrayal')[0];
  const checkbox = findAll(panel.list, (node) => node.getAttribute('aria-label') === 'Cue c1 checked against the recording')[0];
  assert.equal(portrayal.value, 'voiceover');
  assert.equal(checkbox.checked, true);

  // Simulate Studio Undo while <select> is focused.
  document.activeElement = portrayal;
  value.dialogue.cues[0].portrayal = 'on_screen';
  panel.render();
  assert.equal(portrayal.value, 'on_screen', 'focused portrayal <select> must reconcile on Studio Undo');

  // Simulate Studio Undo while checkbox <input> is focused.
  document.activeElement = checkbox;
  delete value.dialogue.cues[0].aligned;
  status.dialogue.cues[0].aligned = false;
  panel.render();
  document.activeElement = null;
  assert.equal(checkbox.checked, false, 'focused checkbox must reconcile on Studio Undo');

  // Async checked abort when readOnly flips mid-flight reverts checkbox visually.
  target.commits = 0;
  checkbox.checked = true;
  checkbox.fire('change');
  target.readOnly = ['locked-midflight'];
  await new Promise((resolve) => setTimeout(resolve, 20));
  assert.equal(target.commits, 0);
  assert.equal(checkbox.checked, false, 'checkbox must revert when readOnly flips during async setChecked');

  // Async checked abort when cue is replaced mid-flight reverts checkbox visually.
  target.readOnly = [];
  panel.render(true);
  target.commits = 0;
  checkbox.checked = true;
  checkbox.fire('change');
  value.dialogue.cues[0] = {...value.dialogue.cues[0], text: 'Replaced midflight.'};
  await new Promise((resolve) => setTimeout(resolve, 20));
  assert.equal(target.commits, 0);
  assert.equal(checkbox.checked, false, 'checkbox must revert when cue changes during async setChecked');
});

test('reused cue row handlers resolve live cue by id across delete and reorder', async () => {
  const c1 = {id: 'c1', recording: {slot: 'audio1', file: wav}, start: 1, end: 2, text: 'One.', speaker: 'A', portrayal: 'on_screen'};
  const c2 = {id: 'c2', recording: {slot: 'audio1', file: wav}, start: 3, end: 4, text: 'Two.', speaker: 'B', portrayal: 'on_screen'};
  const c3 = {id: 'c3', recording: {slot: 'audio1', file: wav}, start: 5, end: 6, text: 'Three.', speaker: 'C', portrayal: 'on_screen'};
  const value = state({audio_clips: [clip({in_full_video: true})], dialogue: {version: 1, cues: [c1, c2, c3]}});
  const target = editor(value, {ok: true, boxes: done, dialogue: {cues: []}});
  const panel = new DialoguePanel(target);
  panel.render();

  const c2Row = panel.list.children[1];
  const c2Speaker = findAll(c2Row, (node) => node.getAttribute('aria-label') === 'Cue c2 speaker')[0];
  const c2Remove = buttonNamed(c2Row, 'Remove');

  // Delete c1 and reorder remaining cues to [c3, c2] — c2's DOM row is reused at a new index.
  value.dialogue.cues = [c3, c2];
  panel.render();
  assert.equal(panel.list.children[1], c2Row);

  // Edit via reused c2 speaker input updates c2 (index 1), not c3 (index 0).
  c2Speaker.value = 'B-updated';
  c2Speaker.fire('change');
  assert.equal(value.dialogue.cues[0].speaker, 'C');
  assert.equal(value.dialogue.cues[1].speaker, 'B-updated');

  // Remove via reused c2 Remove button removes c2, leaving c3 intact.
  c2Remove.click();
  assert.deepEqual(value.dialogue.cues.map((item) => item.id), ['c3']);
});

test('promptForm.hasDrafts() disables controls on render without side effects and promptDraftsReady() blocks mutations', () => {
  const cue = {id: 'c1', recording: {slot: 'audio1', file: wav}, start: 1, end: 2, text: 'Hello.', speaker: 'Mara',
    portrayal: 'on_screen'};
  const value = state({audio_clips: [clip({in_full_video: true})], dialogue: {version: 1, cues: [cue]}});
  let hasDrafts = true;
  let readyChecks = 0;
  const target = editor(value, {ok: true, boxes: done, dialogue: {cues: []}}, {
    promptForm: {hasDrafts: () => hasDrafts},
    promptDraftsReady() { readyChecks += 1; return !hasDrafts; },
  });
  const panel = new DialoguePanel(target);
  panel.render();

  // Render checks promptForm.hasDrafts() without calling promptDraftsReady().
  assert.equal(readyChecks, 0);
  assert.equal(panel.importButton.disabled, true);
  assert.equal(panel.lockButton.disabled, true);
  assert.equal(buttonNamed(panel.draftEl, 'Add cue').disabled, true);

  // Mutation paths check promptDraftsReady() and block writes, including dragover/drop.
  const snapshot = JSON.stringify(value);
  assert.equal(panel.add({cues: [{...cue, id: 'c2'}], skipped: 0}, 'the form'), false);
  assert.equal(panel.edit(0, (copy) => { copy.text = 'Blocked'; }), false);
  assert.equal(panel.lock(), false);
  let dragPrevented = false;
  panel.root.dispatchEvent({
    type: 'dragover',
    dataTransfer: {types: ['Files']},
    preventDefault() { dragPrevented = true; },
    stopPropagation() {},
  });
  assert.equal(dragPrevented, false);
  assert.ok(readyChecks >= 4);
  assert.equal(JSON.stringify(value), snapshot);
  assert.equal(target.commits, 0);
  assert.equal(target.undoSteps, 0);

  // Clearing prompt drafts re-enables controls.
  hasDrafts = false;
  panel.render();
  assert.equal(panel.importButton.disabled, false);
  assert.equal(panel.lockButton.disabled, false);
  assert.equal(buttonNamed(panel.draftEl, 'Add cue').disabled, false);
});
