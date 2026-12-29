import {test} from 'node:test';
import assert from 'node:assert/strict';
import {installDom,findAll,buttonNamed} from '../web/fake_dom.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
import {TimelineEditor} from '../../web/h3c_timeline_editor.mjs';
import {EditHistory} from '../../web/h3c_history.mjs';
import {PromptFormPanel} from '../../web/h3c_prompt_form.mjs';
import {SHOT_FIELDS} from '../../web/h3c_prompt_fields.mjs';

installDom();

function deferred() {
  let resolve, reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return {promise, resolve, reject};
}

function keyEvent(node, key) {
  node.dispatchEvent({type: 'keydown', key, bubbles: true, preventDefault() {}, stopPropagation() {}});
}

function makeHarness({
  prompt = '',
  sharedPrompt = '',
  boxes = null,
  bible = null,
  hasTextAi = true,
  aiSettingsChecked = true,
  readOnly = [],
  dialogue = 'manual',
  assistImpl = null,
  assistBlockImpl = null,
} = {}) {
  let textAi = hasTextAi;
  let checked = aiSettingsChecked;
  let currentReadOnly = readOnly;
  let refreshCalls = 0;
  let flushCalls = 0;
  let undoSteps = 0;
  const applyCalls = [];
  const assistCalls = [];
  const blockAssistCalls = [];
  const rawBoxes = boxes ?? [{id: 'a', frames: 192, exact: true, seed: 1, prompt, dialogue}];
  const state = model.parseState(JSON.stringify({
    prompt: sharedPrompt,
    boxes: rawBoxes,
    ...(bible ? {bible} : {}),
  }));
  // Preserve test-supplied dialogue/cast/schedule cleanly if parseState normalized them.
  rawBoxes.forEach((raw, i) => {
    if (raw.dialogue !== undefined) state.boxes[i].dialogue = raw.dialogue;
    if (raw.cast !== undefined) state.boxes[i].cast = structuredClone(raw.cast);
    if (raw.schedule !== undefined) state.boxes[i].schedule = structuredClone(raw.schedule);
  });
  if (bible) state.bible = structuredClone(bible);

  const host = {
    context: () => 39,
    hasTextAi: () => textAi,
    aiSettingsChecked: () => checked,
    refreshTextAiStatus: () => {
      refreshCalls += 1;
      checked = true;
      return Promise.resolve(textAi);
    },
    undoStep: () => { undoSteps += 1; },
    assistPromptField: (payload, opts = {}) => {
      assistCalls.push({payload: structuredClone(payload), signal: opts.signal});
      if (assistImpl) return assistImpl(payload, opts);
      return Promise.resolve({ok: true, text: 'Warm golden-hour rim light', backend: 'http'});
    },
    assistPromptBlock: (payload, opts = {}) => {
      blockAssistCalls.push({payload: structuredClone(payload), signal: opts.signal});
      if (assistBlockImpl) return assistBlockImpl(payload, opts);
      const out = {};
      for (const f of payload.fields ?? []) out[f.id] = f.current_value || 'Suggested value';
      return Promise.resolve({ok: true, fields: out, backend: 'http'});
    },
  };

  const editor = Object.assign(Object.create(TimelineEditor.prototype), {
    state,
    selected: 0,
    picked: null,
    host,
    video() { return this.state.boxes[this.selected]; },
    box() { return this.state.boxes[this.selected]; },
    pickedLayer: () => null,
    referenceOptions: () => [],
    connectedSets: () => ({images: new Set(), audios: new Set(), videos: new Set(), video_audios: new Set()}),
    frameImages: {destroy() {}},
    replacements: {destroy() {}},
    sectionMarks: [],
    promptMarks: {destroy() {}},
    sharedMarks: {destroy() {}},
    card: {hide() {}},
    cast: {destroy() {}},
    flushTyping() { flushCalls += 1; },
  });
  Object.defineProperty(editor, 'readOnly', {get: () => currentReadOnly, configurable: true});

  const history = new EditHistory({timeline: structuredClone(editor.state), settings: {}});
  const record = () => history.record({timeline: structuredClone(editor.state), settings: {}}, 'Prompt');
  editor.typed = record;
  editor.commit = record;
  const origApply = TimelineEditor.prototype.applyPrompt;
  editor.applyPrompt = function (source, next, opts = {}) {
    applyCalls.push({source, next, structural: Boolean(opts.structural)});
    return origApply.call(this, source, next, opts);
  };

  const panel = new PromptFormPanel(editor);
  editor.promptForm = panel;
  panel.render();

  return {
    panel,
    editor,
    host,
    history,
    assistCalls,
    blockAssistCalls,
    applyCalls,
    refreshCalls: () => refreshCalls,
    flushCalls: () => flushCalls,
    undoSteps: () => undoSteps,
    setTextAi: (val) => { textAi = Boolean(val); panel.render(); },
    setReadOnly: (val) => { currentReadOnly = val; panel.render(); },
    openTab: (name) => findAll(panel.root, (n) => n.getAttribute?.('role') === 'tab' && n.textContent === name)[0].click(),
    advancedSwitch: () => findAll(panel.root, (n) => n.getAttribute?.('role') === 'switch' && /^Advanced/.test(n.textContent))[0],
    field: (label) => findAll(panel.root, (n) => n.getAttribute?.('aria-label') === label)[0],
    trigger: (label) => findAll(panel.root, (n) => n.tagName === 'BUTTON' && n.classList.contains('h3fa-trigger')
      && (n.getAttribute('aria-label') === `Generate ${label} with AI` || n.getAttribute('aria-label') === `Enhance ${label} with AI`))[0],
    allTriggers: () => findAll(panel.root, (n) => n.tagName === 'BUTTON' && n.classList.contains('h3fa-trigger')),
    region: () => findAll(panel.root, (n) => n.getAttribute?.('role') === 'region' && n.classList.contains('h3fa-bar'))[0],
  };
}

test('AI readiness, readOnly, dialogue mode, and excluded control eligibility', () => {
  const prompt = 'subject_definitions:\n<Subject 1> is Mara.\n\nsummary:\nA quiet pause.\n\nretention_analysis:\n<Subject 1> (appears in [Shot 1]): fully_preserved - Coat.\n\nintegrated_multimodal_description:\n[Shot 1] A room.\nDialogue: <Subject 1> (S1) says: <d>[English] Hello.</d>\n[Shot 2] At 00:02.000, the camera cuts to a doorway.';
  const h = makeHarness({prompt, hasTextAi: false, aiSettingsChecked: false, dialogue: 'recording'});
  h.editor.state.dialogue = { cues: [{ id: 'cue-1', start: 0, end: 24, text: 'Hello' }] };
  assert.equal(h.panel.assist.constructor.name, 'FieldAssistController');
  assert.equal(h.refreshCalls(), 1, 'lazy refreshTextAiStatus fires once when unchecked');
  assert.equal(h.allTriggers().length, 0, 'hidden when hasTextAi() is false');

  h.setTextAi(true);
  assert.equal(h.refreshCalls(), 1, 'refreshTextAiStatus is not spammed on re-render');
  h.openTab('Shots');
  assert.ok(h.trigger('Shot 1 description'));
  assert.ok(h.trigger('Shot 2 description'));
  // Excluded controls never get triggers
  assert.equal(h.trigger('Shot 2 start (seconds)'), undefined);
  assert.equal(h.trigger('Shot 2 change'), undefined);
  assert.equal(h.trigger('Shot 1 add detail'), undefined);
  // Dialogue triggers hidden while dialogue !== 'manual'
  assert.equal(h.trigger('Shot 1 dialogue 1 words'), undefined);
  assert.equal(h.trigger('Shot 1 dialogue 1 delivery'), undefined);

  // Switch to manual dialogue -> dialogue_words & dialogue_delivery appear, structural dialogue controls excluded
  h.editor.video().dialogue = 'manual';
  h.panel.render();
  assert.ok(h.trigger('Shot 1 dialogue 1 words'));
  assert.ok(h.trigger('Shot 1 dialogue 1 delivery'));
  assert.equal(h.trigger('Shot 1 dialogue 1 speaker IDs'), undefined);
  assert.equal(h.trigger('Shot 1 dialogue 1 speaker'), undefined);
  assert.equal(h.trigger('Shot 1 dialogue 1 language'), undefined);

  // Excluded controls on Summary & Retention tabs
  h.openTab('Summary');
  assert.ok(h.trigger('Summary'));
  assert.equal(h.trigger('Task types'), undefined);
  assert.equal(h.trigger('Custom task types'), undefined);

  h.openTab('Reference retention');
  assert.ok(h.trigger('Retention details'));
  assert.equal(h.trigger('Reference'), undefined);
  assert.equal(h.trigger('Appears in shots'), undefined);
  assert.equal(h.trigger('Reference role or scope'), undefined);
  assert.equal(h.trigger('Relationship'), undefined);

  // Read-only hides all triggers
  h.setReadOnly(['lock']);
  assert.equal(h.allTriggers().length, 0);
});

test('dynamic wand vs sparkles icon swaps live on input without full re-render', () => {
  const prompt = 'integrated_multimodal_description:\n[Shot 1] A quiet hall.';
  const h = makeHarness({prompt});

  // Narrative field (index != null) edits in place without calling panel.render()
  const input = h.field('Shot 1 description');
  const btn = h.trigger('Shot 1 description');
  assert.ok(input && btn);
  assert.equal(btn.getAttribute('aria-label'), 'Enhance Shot 1 description with AI');
  const sparklesPath = findAll(btn, (n) => n.tagName === 'PATH')[0].getAttribute('d');

  // Clearing to whitespace swaps to wand in place without replacing DOM nodes
  input.value = '   ';
  input.fire('input');
  assert.equal(h.field('Shot 1 description'), input, 'input node is preserved');
  assert.equal(h.trigger('Shot 1 description'), btn, 'trigger button node is preserved');
  assert.equal(btn.getAttribute('aria-label'), 'Generate Shot 1 description with AI');
  const wandPath = findAll(btn, (n) => n.tagName === 'PATH')[0].getAttribute('d');
  assert.notEqual(wandPath, sparklesPath, 'icon swaps from sparkles to wand');

  // Typing text back swaps to sparkles in place without replacing DOM nodes
  input.value = 'Rain taps the frosted glass.';
  input.fire('input');
  assert.equal(h.field('Shot 1 description'), input, 'input node stays preserved');
  assert.equal(h.trigger('Shot 1 description'), btn, 'trigger button node stays preserved');
  assert.equal(btn.getAttribute('aria-label'), 'Enhance Shot 1 description with AI');
  assert.equal(findAll(btn, (n) => n.tagName === 'PATH')[0].getAttribute('d'), sparklesPath);

  // Typing while compose is open keeps compose CTA & placeholder synced and snapshots at submit
  input.value = '';
  input.fire('input');
  btn.click();
  assert.ok(buttonNamed(h.region(), 'Generate'));
  input.value = 'A dim stone hallway.';
  input.fire('input');
  assert.ok(buttonNamed(h.region(), 'Enhance'));
  buttonNamed(h.region(), 'Enhance').click();
  assert.equal(h.assistCalls.at(-1).payload.mode, 'enhance');
  assert.equal(h.assistCalls.at(-1).payload.current_value, 'A dim stone hallway.');
});

test('full inline bar state machine: compose -> running -> preview -> Refine -> Try again -> Cancel -> Error -> Discard/Esc', async () => {
  let nextReply = deferred();
  const prompt = 'integrated_multimodal_description:\n[Shot 1] Mara pauses by the window.\n[Shot 2] At 00:02.000, the camera cuts to a hallway.';
  const bible = {
    entities: [
      {
        id: 'e1',
        kind: 'character',
        name: 'Mara',
        description: 'Woman in olive jacket.',
        looks: [{from: 'a', description: 'Rain-soaked olive jacket.'}],
      },
      {
        id: 'e2',
        kind: 'place',
        name: 'Hallway',
        description: 'Dim narrow corridor.',
        looks: [],
      },
    ],
  };
  const boxes = [{
    id: 'a',
    frames: 120,
    exact: true,
    seed: 1,
    prompt,
    dialogue: 'manual',
    cast: {'<Subject 1>': 'e1'},
    schedule: {entities: ['e1'], place: 'e2'},
  }];
  const h = makeHarness({
    boxes,
    bible,
    sharedPrompt: '35mm naturalistic drama',
    assistImpl: () => nextReply.promise,
  });
  h.advancedSwitch().click();
  h.openTab('Lighting');

  const btn = h.trigger('Shot 1 Lighting');
  assert.equal(btn.getAttribute('aria-expanded'), 'false');

  // Click icon -> compose
  btn.click();
  assert.equal(btn.getAttribute('aria-expanded'), 'true');
  let region = h.region();
  assert.ok(region);
  assert.equal(region.getAttribute('aria-label'), 'AI assist for Shot 1 Lighting');

  // Clicking same icon in compose toggles back to idle
  btn.click();
  assert.equal(h.region(), undefined);
  assert.equal(btn.getAttribute('aria-expanded'), 'false');

  // Reopen compose -> Esc closes to idle
  btn.click();
  region = h.region();
  const steerInput = findAll(region, (n) => n.tagName === 'INPUT')[0];
  keyEvent(steerInput, 'Escape');
  assert.equal(h.region(), undefined);

  // Reopen compose -> type feedback -> Enter submits -> running
  btn.click();
  region = h.region();
  const fbInput = findAll(region, (n) => n.tagName === 'INPUT')[0];
  fbInput.value = 'sunset rim light';
  fbInput.fire('input');
  keyEvent(fbInput, 'Enter');

  assert.equal(h.assistCalls.length, 1);
  const call1 = h.assistCalls[0];
  assert.equal(call1.payload.field_key, 'lighting');
  assert.equal(call1.payload.mode, 'generate');
  assert.equal(call1.payload.current_value, '');
  assert.equal(call1.payload.feedback, 'sunset rim light');
  assert.equal(call1.payload.attempt, 0);
  assert.equal(call1.payload.shot_number, 1);
  assert.equal(call1.payload.context.shared_prompt, '35mm naturalistic drama');
  assert.equal(call1.payload.context.clip_duration, 5);
  assert.equal(call1.payload.context.shot_timing.number, 1);
  assert.equal(call1.payload.context.shot_timing.seconds, 0);
  assert.equal(call1.payload.context.shot_timing.duration, 2);
  assert.equal(call1.payload.context.cast.length, 2);
  assert.equal(call1.payload.context.cast[0].label, '<Subject 1>');
  assert.equal(call1.payload.context.cast[0].look, 'Rain-soaked olive jacket.');
  assert.equal(call1.payload.context.cast[1].name, 'Hallway');
  assert.equal(btn.disabled, true);

  // Cancel during initial running aborts signal and returns to compose preserving feedback
  buttonNamed(h.region(), 'Cancel').click();
  assert.equal(call1.signal.aborted, true);
  assert.equal(btn.disabled, false);
  const restoredFb = findAll(h.region(), (n) => n.tagName === 'INPUT')[0];
  assert.equal(restoredFb.value, 'sunset rim light');

  // Submit again -> initial error -> standalone error state
  nextReply = deferred();
  buttonNamed(h.region(), 'Generate').click();
  nextReply.reject(new Error('Upstream timeout'));
  await new Promise((r) => setTimeout(r, 0));

  region = h.region();
  const errNode = findAll(region, (n) => n.classList.contains('h3pf-error'))[0];
  assert.ok(errNode);
  assert.match(errNode.textContent, /Upstream timeout/);
  assert.equal(h.panel.assist.blocksLeave(), false, 'standalone error does not block leave');
  assert.ok(buttonNamed(region, 'Retry'));

  // Retry succeeds -> preview
  nextReply = deferred();
  buttonNamed(region, 'Retry').click();
  nextReply.resolve({ok: true, text: 'Warm sunset rim light', backend: 'http'});
  await new Promise((r) => setTimeout(r, 0));

  region = h.region();
  const proposalArea = findAll(region, (n) => n.tagName === 'TEXTAREA')[0];
  assert.equal(proposalArea.value, 'Warm sunset rim light');
  assert.equal(proposalArea.rows, 2, 'suggestion-backed field uses rows=2');
  const refineBtn = buttonNamed(region, 'Refine');
  assert.equal(refineBtn.disabled, true, 'Refine disabled while follow-up feedback empty');

  // Edit proposal manually, enter follow-up, click Refine -> sends edited proposal
  proposalArea.value = 'Warm amber sunset rim light';
  proposalArea.fire('input');
  const followUp = findAll(region, (n) => n.tagName === 'INPUT')[0];
  followUp.value = 'softer shadows';
  followUp.fire('input');
  assert.equal(refineBtn.disabled, false);

  nextReply = deferred();
  refineBtn.click();
  const refineCall = h.assistCalls.at(-1);
  assert.equal(refineCall.payload.mode, 'enhance');
  assert.equal(refineCall.payload.current_value, 'Warm amber sunset rim light');
  assert.equal(refineCall.payload.feedback, 'softer shadows');
  assert.equal(refineCall.payload.attempt, 0);

  // Failed Refine returns to preview preserving edited proposal + inline .h3pf-error banner
  nextReply.reject(new Error('Rate limited'));
  await new Promise((r) => setTimeout(r, 0));

  region = h.region();
  const keptArea = findAll(region, (n) => n.tagName === 'TEXTAREA')[0];
  assert.equal(keptArea.value, 'Warm amber sunset rim light');
  const inlineErr = findAll(region, (n) => n.classList.contains('h3pf-error'))[0];
  assert.ok(inlineErr);
  assert.match(inlineErr.textContent, /Rate limited/);
  assert.equal(h.panel.assist.blocksLeave(), true, 'preview with inline error still blocks leave');

  // Cancel during Refine/Try again restores preview with prior proposal
  nextReply = deferred();
  buttonNamed(region, 'Try again').click();
  const try1 = h.assistCalls.at(-1);
  assert.equal(try1.payload.mode, 'generate');
  assert.equal(try1.payload.current_value, '');
  assert.equal(try1.payload.feedback, 'sunset rim light');
  assert.equal(try1.payload.attempt, 1);

  buttonNamed(h.region(), 'Cancel').click();
  assert.equal(try1.signal.aborted, true);
  assert.equal(findAll(h.region(), (n) => n.tagName === 'TEXTAREA')[0].value, 'Warm amber sunset rim light');

  // Second Try again bumps attempt to 2 and clears previous inline error
  nextReply = deferred();
  buttonNamed(h.region(), 'Try again').click();
  const try2 = h.assistCalls.at(-1);
  assert.equal(try2.payload.attempt, 2);
  nextReply.resolve({ok: true, text: 'Golden hour backlight', backend: 'comfy_node'});
  await new Promise((r) => setTimeout(r, 0));

  region = h.region();
  assert.equal(findAll(region, (n) => n.tagName === 'TEXTAREA')[0].value, 'Golden hour backlight');
  assert.equal(findAll(region, (n) => n.classList.contains('h3pf-error')).length, 0);

  // Discard closes to idle without modifying live field
  buttonNamed(region, 'Discard').click();
  assert.equal(h.region(), undefined);
  assert.equal(h.field('Shot 1 Lighting').value, '');
});

test('single active bar protection between Field A and Field B', async () => {
  const prompt = 'integrated_multimodal_description:\n[Shot 1] A quiet hall.';
  let pending = deferred();
  const h = makeHarness({prompt, assistImpl: () => pending.promise});
  h.advancedSwitch().click();
  h.openTab('Lighting');

  // Field A in compose -> clicking Field B switches cleanly
  h.trigger('Shot 1 Lighting').click();
  assert.equal(h.region().getAttribute('aria-label'), 'AI assist for Shot 1 Lighting');
  h.trigger('Shot 1 Atmosphere').click();
  assert.equal(h.region().getAttribute('aria-label'), 'AI assist for Shot 1 Atmosphere');

  // Field B fails initial run (standalone error) -> clicking Field A auto-closes standalone error
  buttonNamed(h.region(), 'Generate').click();
  pending.reject(new Error('Network down'));
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(h.region().getAttribute('aria-label'), 'AI assist for Shot 1 Atmosphere');

  h.trigger('Shot 1 Lighting').click();
  assert.equal(h.region().getAttribute('aria-label'), 'AI assist for Shot 1 Lighting');

  // Field A in running -> clicking Field B keeps Field A intact and notes message
  pending = deferred();
  buttonNamed(h.region(), 'Generate').click();
  h.trigger('Shot 1 Atmosphere').click();
  assert.equal(h.region().getAttribute('aria-label'), 'AI assist for Shot 1 Lighting');
  assert.equal(h.panel.note.textContent, 'Finish, discard, or cancel the active AI suggestion first.');

  // Field A in preview -> clicking Field B still keeps Field A intact
  pending.resolve({ok: true, text: 'Soft even key', backend: 'http'});
  await new Promise((r) => setTimeout(r, 0));
  h.trigger('Shot 1 Atmosphere').click();
  assert.equal(h.region().getAttribute('aria-label'), 'AI assist for Shot 1 Lighting');
  assert.equal(h.panel.note.textContent, 'Finish, discard, or cancel the active AI suggestion first.');
});

test('atomic undo on Accept, stale prompt edit during running, and clip-switch / dispose abort', async () => {
  const prompt = 'integrated_multimodal_description:\n[Shot 1] Mara stands still.';
  let pending = deferred();
  const h = makeHarness({
    boxes: [
      {id: 'a', frames: 120, exact: true, seed: 1, prompt, dialogue: 'manual'},
      {id: 'b', frames: 120, exact: true, seed: 2, prompt: 'integrated_multimodal_description:\n[Shot 1] Second clip.', dialogue: 'manual'},
    ],
    assistImpl: () => pending.promise,
  });

  // Prose field (shot_description) uses rows=4 and commits atomically with flushTyping + structural:true
  h.trigger('Shot 1 description').click();
  buttonNamed(h.region(), 'Enhance').click();
  pending.resolve({ok: true, text: 'Mara stands motionless beside the frosted pane.', backend: 'http'});
  await new Promise((r) => setTimeout(r, 0));

  const area = findAll(h.region(), (n) => n.tagName === 'TEXTAREA')[0];
  assert.equal(area.rows, 4, 'narrative/prose field uses rows=4');
  buttonNamed(h.region(), 'Accept').click();

  assert.equal(h.flushCalls(), 1, 'Accept flushes pending typing first');
  assert.equal(h.applyCalls.length, 1);
  assert.equal(h.applyCalls[0].structural, true, 'Accept commits with {structural: true}');
  assert.ok(h.undoSteps() >= 2, 'structural commit wraps with host.undoStep()');
  assert.equal(h.region(), undefined);
  assert.equal(h.field('Shot 1 description').value, 'Mara stands motionless beside the frosted pane.');
  assert.equal(h.trigger('Shot 1 description').getAttribute('aria-label'), 'Enhance Shot 1 description with AI');

  // Stale prompt edit during running disables Accept and preserves copyable proposal
  pending = deferred();
  h.trigger('Shot 1 description').click();
  buttonNamed(h.region(), 'Enhance').click();
  // Same-video re-render keeps running bar mounted (destroy does NOT abort)
  h.panel.render();
  assert.ok(h.region(), 'same-video render keeps running assist bar mounted');
  assert.equal(h.assistCalls.at(-1).signal.aborted, false);

  const editedPrompt = 'integrated_multimodal_description:\n[Shot 1] User edited this manually.';
  h.editor.video().prompt = editedPrompt;
  pending.resolve({ok: true, text: 'Stale AI proposal text', backend: 'http'});
  await new Promise((r) => setTimeout(r, 0));

  const region = h.region();
  assert.match(region.textContent, /The clip prompt changed while generating\. Copy this text or Discard and run again\./);
  const acceptBtn = buttonNamed(region, 'Accept');
  assert.equal(acceptBtn.disabled, true);
  const staleArea = findAll(region, (n) => n.tagName === 'TEXTAREA')[0];
  assert.equal(staleArea.value, 'Stale AI proposal text');
  assert.equal(staleArea.disabled, false, 'proposal textarea remains copyable');
  assert.equal(h.editor.video().prompt, editedPrompt, 'live prompt is never clobbered');
  buttonNamed(region, 'Discard').click();

  // Switching to a different video.id aborts in-flight request
  pending = deferred();
  h.trigger('Shot 1 description').click();
  buttonNamed(h.region(), 'Enhance').click();
  const clipSwitchSignal = h.assistCalls.at(-1).signal;
  h.editor.selected = 1;
  h.panel.render();
  assert.equal(clipSwitchSignal.aborted, true, 'switching clips aborts in-flight request');
  assert.equal(h.region(), undefined);

  // TimelineEditor.destroy() calls promptForm.dispose() and aborts in-flight request
  pending = deferred();
  h.trigger('Shot 1 description').click();
  buttonNamed(h.region(), 'Enhance').click();
  const disposeSignal = h.assistCalls.at(-1).signal;
  h.editor.destroy();
  assert.equal(disposeSignal.aborted, true, 'TimelineEditor.destroy() aborts in-flight request via dispose()');
  assert.equal(h.region(), undefined);
});

test('leave-guard integration: hasDrafts, canLeave, and discardDrafts across states', async () => {
  const prompt = 'integrated_multimodal_description:\n[Shot 1] A quiet room.';
  let pending = deferred();
  const h = makeHarness({prompt, assistImpl: () => pending.promise});

  // compose: does not block leave; canLeave closes compose silently
  h.trigger('Shot 1 description').click();
  assert.equal(h.panel.hasDrafts(), false);
  assert.equal(h.panel.canLeave(), true);
  assert.equal(h.region(), undefined);

  // standalone error: does not block leave; canLeave closes error silently
  h.trigger('Shot 1 description').click();
  buttonNamed(h.region(), 'Enhance').click();
  pending.reject(new Error('Boom'));
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(h.panel.hasDrafts(), false);
  assert.equal(h.panel.canLeave(), true);
  assert.equal(h.region(), undefined);

  // running: blocks leave; discardDrafts aborts and resets
  pending = deferred();
  h.trigger('Shot 1 description').click();
  buttonNamed(h.region(), 'Enhance').click();
  const runningSignal = h.assistCalls.at(-1).signal;
  assert.equal(h.panel.hasDrafts(), true);
  assert.equal(h.panel.canLeave(), false);
  assert.equal(h.panel.note.textContent, 'Accept, discard, or cancel the active AI suggestion before leaving this clip.');
  h.panel.discardDrafts();
  assert.equal(runningSignal.aborted, true);
  assert.equal(h.panel.hasDrafts(), false);
  assert.equal(h.region(), undefined);

  // preview (and preview with inline Refine error): blocks leave
  pending = deferred();
  h.trigger('Shot 1 description').click();
  buttonNamed(h.region(), 'Enhance').click();
  pending.resolve({ok: true, text: 'Enhanced description.', backend: 'http'});
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(h.panel.hasDrafts(), true);
  assert.equal(h.panel.canLeave(), false);

  const followUp = findAll(h.region(), (n) => n.tagName === 'INPUT')[0];
  followUp.value = 'tighter';
  followUp.fire('input');
  pending = deferred();
  buttonNamed(h.region(), 'Refine').click();
  pending.reject(new Error('Refine failed'));
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(h.panel.hasDrafts(), true);
  assert.equal(h.panel.canLeave(), false);
  h.panel.discardDrafts();
  assert.equal(h.panel.hasDrafts(), false);
});

test('multiple retention rows keep distinct assist sessions across re-render', async () => {
  const prompt = 'subject_definitions:\n<Subject 1> is Mara.\n<Subject 2> is Jonas.\n\nretention_analysis:\n<Subject 1> (appears in [Shot 1]): fully_preserved - Coat.\n<Subject 2> (appears in [Shot 1]): partially_preserved - Hat.\n\ndetailed_description:\n[Shot 1] A room.';
  const h = makeHarness({
    prompt,
    assistImpl: () => Promise.resolve({ok: true, text: 'Keep battered felt hat and brim crease.', backend: 'http'}),
  });
  h.openTab('Reference retention');

  const triggers = h.allTriggers().filter((b) => /Retention details/.test(b.getAttribute('aria-label')));
  assert.equal(triggers.length, 2, 'both retention rows have Retention details trigger');

  // Open assist on row 2
  triggers[1].click();
  buttonNamed(h.region(), 'Enhance').click();
  await new Promise((r) => setTimeout(r, 0));

  // Re-render panel -> exactly ONE assist region mounted, under row 2 only
  h.panel.render();
  const regions = findAll(h.panel.root, (n) => n.getAttribute?.('role') === 'region' && n.classList.contains('h3fa-bar'));
  assert.equal(regions.length, 1, 'bar mounts once without colliding across duplicate labels');
  const rows = findAll(h.panel.root, (n) => n.classList.contains('h3pf-row'));
  assert.equal(rows[0].contains(regions[0]), false);
  assert.equal(rows[1].contains(regions[0]), true);

  // Accept updates only row 2
  buttonNamed(regions[0], 'Accept').click();
  assert.match(h.editor.video().prompt, /<Subject 1> \(appears in \[Shot 1\]\): fully_preserved - Coat\./);
  assert.match(h.editor.video().prompt, /<Subject 2> \(appears in \[Shot 1\]\): partially_preserved - Keep battered felt hat and brim crease\./);
});

test('accepting proposal on incomplete dialogue row keeps accepted text in draft fallback', async () => {
  const prompt = 'integrated_multimodal_description:\n[Shot 1] Mara waits by the door.';
  const h = makeHarness({
    prompt,
    dialogue: 'manual',
    assistImpl: () => Promise.resolve({ok: true, text: 'Did you hear that?', backend: 'http'}),
  });
  buttonNamed(h.panel.root, 'Add dialogue').click();

  // Leave speaker IDs and language blank, generate dialogue_words
  h.trigger('Shot 1 dialogue 1 words').click();
  buttonNamed(h.region(), 'Generate').click();
  await new Promise((r) => setTimeout(r, 0));

  buttonNamed(h.region(), 'Accept').click();
  assert.equal(h.region(), undefined, 'assist bar closes cleanly');
  const wordsArea = h.field('Shot 1 dialogue 1 words');
  assert.equal(wordsArea.value, 'Did you hear that?', 'accepted words remain in textarea');
  assert.equal(h.panel.drafts.size, 1, 'accepted words retained in panel.drafts fallback');
  assert.match(h.panel.note.textContent, /speaker IDs.*language/i);

  // Completing speaker IDs and language commits the full dialogue including accepted words
  const spk = h.field('Shot 1 dialogue 1 speaker IDs');
  spk.value = 'S1';
  spk.fire('input');
  const lang = h.field('Shot 1 dialogue 1 language');
  lang.value = 'English';
  lang.fire('input');
  assert.ok(h.editor.video().prompt.includes('(S1) says: <d>[English] Did you hear that?</d>'));
  assert.equal(h.panel.drafts.size, 0);
});

test('all 44 canonical fields are eligible and Existing text fallbacks stay excluded', () => {
  const prompt = [
    'subject_definitions:',
    '<Subject 1> is Mara.',
    '',
    'summary:',
    'A tense beat.',
    '',
    'retention_analysis:',
    '<Subject 1> (appears in [Shot 1]): fully_preserved - Coat.',
    '',
    'integrated_multimodal_description:',
    '[Shot 1] A room.',
    'Style: Live-action',
    'Composition: Wide shot',
    'Action: She turns.',
    'Camera movement: Push In',
    'Camera speed: Slow',
    'Camera amplitude: Small',
    'Scene sound: Distant rain.',
    'Dialogue: <Subject 1> (S1), Quietly, says: <d>[English] Hello.</d>',
    '',
    'overall_soundscape:',
    'Room tone.',
    '',
    'non_diegetic_music:',
    'Low strings.',
  ].join('\n');

  const h = makeHarness({prompt, dialogue: 'manual'});
  const seen = new Set();
  const collect = () => {
    for (const entry of h.panel.assist.fields.values()) seen.add(entry.meta.fieldKey);
  };

  if (h.advancedSwitch().getAttribute('aria-checked') !== 'true') h.advancedSwitch().click();
  for (const tabName of [
    'Subjects & references',
    'Summary',
    'Reference retention',
    'Shots',
    'Action',
    'Camera',
    'Effects',
    'Lighting',
    'Acting',
    'Continuity',
    'Soundscape',
    'Background music',
  ]) {
    h.openTab(tabName);
    collect();
  }

  const expected = new Set([
    ...SHOT_FIELDS.filter((f) => f.key !== 'dialogue').map((f) => f.key),
    'dialogue_words',
    'dialogue_delivery',
    'shot_description',
    'subject_description',
    'summary',
    'retention_details',
    'overall_soundscape',
    'non_diegetic_music',
  ]);
  assert.equal(expected.size, 44);
  assert.deepEqual([...seen].sort(), [...expected].sort());

  // Existing text & duplicate section fallbacks stay excluded
  const hExisting = makeHarness({prompt: 'summary: One.\nsummary: Two.\ndetailed_description:\n[Shot 1] A room.'});
  hExisting.panel.section = 'existing';
  hExisting.panel.render();
  assert.equal(hExisting.allTriggers().length, 0, 'Existing text fallback gets no AI trigger');
});

test('multiple Action, Effect, and dialogue rows keep distinct assist sessions across re-render', async () => {
  const prompt = [
    'integrated_multimodal_description:',
    '[Shot 1] Mara crosses the room.',
    'Action 1: Steps inside.',
    'Action 2: Closes the latch.',
    'Dialogue 1: <Subject 1> (S1) says: <d>[English] One.</d>',
    'Dialogue 2: <Subject 1> (S1) says: <d>[English] Two.</d>',
  ].join('\n');
  const h = makeHarness({
    prompt,
    dialogue: 'manual',
    assistImpl: () => Promise.resolve({ok: true, text: 'Quietly locks the brass latch.', backend: 'http'}),
  });

  // Action 2 session stays scoped to Action 2 across re-render (Action cues auto-enable Advanced)
  assert.equal(h.advancedSwitch().getAttribute('aria-checked'), 'true');
  h.openTab('Action');
  h.trigger('Shot 1 Action 2').click();
  buttonNamed(h.region(), 'Enhance').click();
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(h.assistCalls.at(-1).payload.item_index, 2);
  h.panel.render();
  assert.equal(findAll(h.panel.root, (n) => n.classList.contains('h3fa-bar')).length, 1);
  assert.equal(h.region().getAttribute('aria-label'), 'AI assist for Shot 1 Action 2');
  buttonNamed(h.region(), 'Discard').click();

  // Dialogue 2 words session sends dialogue_meta and stays scoped to Dialogue 2 across re-render
  h.openTab('Shots');
  h.trigger('Shot 1 dialogue 2 words').click();
  buttonNamed(h.region(), 'Enhance').click();
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(h.assistCalls.at(-1).payload.context.dialogue_meta.language, 'English');
  assert.deepEqual(h.assistCalls.at(-1).payload.context.dialogue_meta.speakers, ['S1']);
  h.panel.render();
  assert.equal(findAll(h.panel.root, (n) => n.classList.contains('h3fa-bar')).length, 1);
  assert.equal(h.region().getAttribute('aria-label'), 'AI assist for Shot 1 dialogue 2 words');
  buttonNamed(h.region(), 'Discard').click();

  // Effect 2 motion stays distinct from Effect 1 motion across re-render
  h.openTab('Effects');
  buttonNamed(h.panel.root, 'Add Shot 1 effect').click();
  h.trigger('Shot 1 Effect 2 motion').click();
  buttonNamed(h.region(), 'Generate').click();
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(h.assistCalls.at(-1).payload.field_key, 'effect_motion');
  assert.equal(h.assistCalls.at(-1).payload.item_index, 2);
  h.panel.render();
  assert.equal(findAll(h.panel.root, (n) => n.classList.contains('h3fa-bar')).length, 1);
  assert.equal(h.region().getAttribute('aria-label'), 'AI assist for Shot 1 Effect 2 motion');
});

test('accepting proposal on incomplete definition row keeps accepted description in draft fallback', async () => {
  const prompt = 'subject_definitions:\n<Subject 1> is Mara.';
  const h = makeHarness({
    prompt,
    assistImpl: () => Promise.resolve({ok: true, text: 'Tall courier in a weathered coat.', backend: 'http'}),
  });
  buttonNamed(h.panel.root, 'Add subject / reference').click();
  // Verify AI trigger sits inside the input wrapper rather than the label row
  const trigger = h.trigger('<Subject 1> description');
  assert.ok(trigger.parentNode.classList.contains('h3pf-input-wrap'));
  assert.ok(trigger.parentNode.classList.contains('h3fa-has-trigger'));
  // Add an empty source slot to force writePromptField validation failure on Accept
  const addSourceBtns = findAll(h.panel.root, (n) => n.tagName === 'BUTTON' && n.textContent === 'Add source');
  addSourceBtns.at(-1).click();

  h.trigger('<Subject 2> description').click();
  buttonNamed(h.region(), 'Generate').click();
  await new Promise((r) => setTimeout(r, 0));

  buttonNamed(h.region(), 'Accept').click();
  assert.equal(h.region(), undefined);
  assert.equal(h.field('<Subject 2> description').value, 'Tall courier in a weathered coat.');
  assert.ok(h.panel.drafts.size >= 1);
  assert.match(h.panel.note.textContent, /source/i);
});

test('keyboard shortcuts: Enter in follow-up refines and Esc closes preview/running/error', async () => {
  const prompt = 'integrated_multimodal_description:\n[Shot 1] Mara waits.';
  let pending = deferred();
  const h = makeHarness({prompt, assistImpl: () => pending.promise});

  // Esc during running cancels back to compose
  h.trigger('Shot 1 description').click();
  buttonNamed(h.region(), 'Enhance').click();
  keyEvent(h.region(), 'Escape');
  assert.equal(h.assistCalls.at(-1).signal.aborted, true);
  assert.ok(buttonNamed(h.region(), 'Enhance'));

  // Enter in follow-up triggers Refine; Esc in preview discards
  pending = deferred();
  buttonNamed(h.region(), 'Enhance').click();
  pending.resolve({ok: true, text: 'Mara waits by the frosted window.', backend: 'http'});
  await new Promise((r) => setTimeout(r, 0));

  const followUp = findAll(h.region(), (n) => n.tagName === 'INPUT')[0];
  followUp.value = 'make it shorter';
  followUp.fire('input');
  pending = deferred();
  keyEvent(followUp, 'Enter');
  assert.equal(h.assistCalls.at(-1).payload.mode, 'enhance');
  assert.equal(h.assistCalls.at(-1).payload.feedback, 'make it shorter');
  pending.resolve({ok: true, text: 'Mara waits at the window.', backend: 'http'});
  await new Promise((r) => setTimeout(r, 0));

  const area = findAll(h.region(), (n) => n.tagName === 'TEXTAREA')[0];
  keyEvent(area, 'Escape');
  assert.equal(h.region(), undefined);
});

test('losing AI readiness, entering readOnly, or removing active row resets assist without trapping canLeave', async () => {
  const prompt = 'integrated_multimodal_description:\n[Shot 1] Mara waits.\nDialogue: <Subject 1> (S1) says: <d>[English] Hello.</d>';
  let pending = deferred();
  const h = makeHarness({prompt, dialogue: 'manual', assistImpl: () => pending.promise});

  // 1. Disabling text AI while running aborts fetch and unblocks canLeave
  h.trigger('Shot 1 description').click();
  buttonNamed(h.region(), 'Enhance').click();
  const signal1 = h.assistCalls.at(-1).signal;
  assert.equal(h.panel.hasDrafts(), true);

  h.setTextAi(false);
  assert.equal(signal1.aborted, true, 'disabling text AI aborts in-flight request');
  assert.equal(h.panel.hasDrafts(), false);
  assert.equal(h.panel.canLeave(), true);
  assert.equal(h.region(), undefined);

  // 2. Entering readOnly while in preview resets session and unblocks canLeave
  h.setTextAi(true);
  pending = deferred();
  h.trigger('Shot 1 description').click();
  buttonNamed(h.region(), 'Enhance').click();
  pending.resolve({ok: true, text: 'Mara waits quietly.', backend: 'http'});
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(h.panel.hasDrafts(), true);

  h.setReadOnly(['lock']);
  assert.equal(h.panel.hasDrafts(), false);
  assert.equal(h.panel.canLeave(), true);
  assert.equal(h.region(), undefined);

  // 3. Removing active dialogue row while running aborts fetch and unblocks canLeave
  h.setReadOnly([]);
  pending = deferred();
  h.trigger('Shot 1 dialogue 1 words').click();
  buttonNamed(h.region(), 'Enhance').click();
  const signal3 = h.assistCalls.at(-1).signal;
  assert.equal(h.panel.hasDrafts(), true);

  buttonNamed(h.panel.root, 'Remove dialogue').click();
  assert.equal(signal3.aborted, true, 'removing active row aborts in-flight request');
  assert.equal(h.panel.hasDrafts(), false);
  assert.equal(h.panel.canLeave(), true);
  assert.equal(h.region(), undefined);
});

test('writing-style dropdown placement, Preview switching, re-render retention, and session persistence', async () => {
  const prompt = 'integrated_multimodal_description:\n[Shot 1] Mara waits by the door.';
  let pending = deferred();
  const h = makeHarness({prompt, assistImpl: () => pending.promise});
  h.advancedSwitch().click();
  h.openTab('Lighting');

  // Compose row order: [steer input, style select, submit button, cancel button]
  h.trigger('Shot 1 Lighting').click();
  let region = h.region();
  const composeRow = findAll(region, (n) => n.classList.contains('h3fa-row'))[0];
  assert.equal(composeRow.children.length, 4);
  assert.equal(composeRow.children[0].tagName, 'INPUT');
  const styleSelect = composeRow.children[1];
  assert.equal(styleSelect.tagName, 'SELECT');
  assert.ok(styleSelect.classList.contains('h3ct-select'));
  assert.ok(styleSelect.classList.contains('h3fa-style'));
  assert.equal(styleSelect.value, 'short');
  assert.deepEqual(
    styleSelect.options.map((o) => [o.value, o.textContent]),
    [['short', 'Short'], ['detailed', 'Detailed'], ['elaborate', 'Elaborate']],
  );
  assert.equal(composeRow.children[2].textContent, 'Generate');
  assert.equal(composeRow.children[3].textContent, 'Cancel');

  // Re-render during Compose preserves chosen style
  styleSelect.value = 'detailed';
  styleSelect.fire('change');
  h.panel.render();
  assert.equal(findAll(h.region(), (n) => n.tagName === 'SELECT')[0].value, 'detailed');

  // Reset to short and submit -> sends style: 'short'
  const composeSel2 = findAll(h.region(), (n) => n.tagName === 'SELECT')[0];
  composeSel2.value = 'short';
  composeSel2.fire('change');
  buttonNamed(h.region(), 'Generate').click();
  assert.equal(h.assistCalls.at(-1).payload.style, 'short');

  pending.resolve({ok: true, text: 'Warm tungsten', backend: 'http'});
  await new Promise((r) => setTimeout(r, 0));

  // Preview mounts mirrored style dropdown beside follow-up input
  region = h.region();
  const previewSelect = findAll(region, (n) => n.tagName === 'SELECT')[0];
  assert.ok(previewSelect);
  assert.equal(previewSelect.value, 'short');

  // Switch to elaborate in Preview -> Try again sends elaborate + attempt 1
  previewSelect.value = 'elaborate';
  previewSelect.fire('change');
  h.panel.render();
  assert.equal(findAll(h.region(), (n) => n.tagName === 'SELECT')[0].value, 'elaborate');

  pending = deferred();
  buttonNamed(h.region(), 'Try again').click();
  assert.equal(h.assistCalls.at(-1).payload.style, 'elaborate');
  assert.equal(h.assistCalls.at(-1).payload.mode, 'generate');
  assert.equal(h.assistCalls.at(-1).payload.attempt, 1);
  pending.resolve({ok: true, text: 'Warm tungsten practical from left doorway', backend: 'http'});
  await new Promise((r) => setTimeout(r, 0));

  // Switch to detailed in Preview -> Refine sends detailed + current proposal
  const previewSelect2 = findAll(h.region(), (n) => n.tagName === 'SELECT')[0];
  previewSelect2.value = 'detailed';
  previewSelect2.fire('change');
  const followUp = findAll(h.region(), (n) => n.tagName === 'INPUT')[0];
  followUp.value = 'cooler rim';
  followUp.fire('input');
  pending = deferred();
  buttonNamed(h.region(), 'Refine').click();
  assert.equal(h.assistCalls.at(-1).payload.style, 'detailed');
  assert.equal(h.assistCalls.at(-1).payload.mode, 'enhance');
  assert.equal(h.assistCalls.at(-1).payload.current_value, 'Warm tungsten practical from left doorway');

  // Cancel during running + Discard preserves selectedStyle ('detailed') when opening another field
  buttonNamed(h.region(), 'Cancel').click();
  buttonNamed(h.region(), 'Discard').click();
  h.trigger('Shot 1 Atmosphere').click();
  assert.equal(findAll(h.region(), (n) => n.tagName === 'SELECT')[0].value, 'detailed');

  // CSS specificity must beat .h3pf :is(input,select,textarea) and .h3cx-inspector select (0,1,1)
  const styleTag = document.getElementById('h3fa-style');
  assert.ok(styleTag, '#h3fa-style stylesheet is mounted');
  assert.match(styleTag.textContent, /\.h3fa-bar\s+select\.h3fa-style\{[^}]*width:auto/);
});

test('assistPromptBlock POSTs to /h3c/prompt/block-assist with AbortSignal', async () => {
  const {assistPromptBlock, StoryClient} = await import('../../web/h3c_story_client.mjs');
  const calls = [];
  const origFetch = globalThis.fetch;
  globalThis.fetch = async (url, init) => {
    calls.push({url, init});
    return {ok: true, status: 200, text: async () => JSON.stringify({ok: true, fields: {f1: 'Push In'}, backend: 'http'})};
  };
  try {
    const ac = new AbortController();
    const client = new StoryClient();
    const res = await client.assistPromptBlock({block_key: 'detail_camera'}, {signal: ac.signal});
    assert.equal(res.fields.f1, 'Push In');
    assert.equal(calls.length, 1);
    assert.match(calls[0].url, /\/h3c\/prompt\/block-assist$/);
    assert.equal(calls[0].init.method, 'POST');
    assert.equal(calls[0].init.signal, ac.signal);
    assert.equal(typeof assistPromptBlock, 'function');
  } finally {
    globalThis.fetch = origFetch;
  }
});

test('FieldAssistController block mode: wand/sparkles sync, Preview New/Updated/Cleared, Keep restore, Refine, Try again, and no-op Accept', async () => {
  let pending = null;
  const h = makeHarness({
    prompt: 'detailed_description:\n[Shot 1] Elena pauses.\nCamera movement: Static Shot\nCamera speed: Fast',
    assistBlockImpl: () => {
      pending = deferred();
      return pending.promise;
    },
  });
  const ctrl = h.panel.assist;

  // Build standalone block container + anchor + 3 member inputs registered on ctrl
  const container = document.createElement('section');
  const anchor = document.createElement('div');
  container.append(anchor);
  const f1Input = document.createElement('input');
  f1Input.value = '';
  const f2Input = document.createElement('input');
  f2Input.value = 'Static Shot';
  const f3Input = document.createElement('input');
  f3Input.value = 'Fast';
  const f4Input = document.createElement('input');
  f4Input.value = 'Close-up';

  const makeWrap = (input) => {
    const w = document.createElement('div');
    const lr = document.createElement('div');
    const iw = document.createElement('div');
    iw.append(input);
    w.append(lr, iw);
    container.append(w);
    return {w, lr, iw};
  };
  const w1 = makeWrap(f1Input);
  const w2 = makeWrap(f2Input);
  const w3 = makeWrap(f3Input);
  const w4 = makeWrap(f4Input);

  ctrl.beginRender('a');
  ctrl.attach(w1.w, w1.lr, f1Input, {id: 'f1', fieldKey: 'camera_position', label: 'Shot 1 Camera position', shotNumber: 1, itemIndex: null, itemLabel: '', suggestions: null, onAccept() {}}, w1.iw);
  ctrl.attach(w2.w, w2.lr, f2Input, {id: 'f2', fieldKey: 'camera_movement', label: 'Shot 1 Camera movement', shotNumber: 1, itemIndex: null, itemLabel: '', suggestions: ['Push In', 'Static Shot'], onAccept() {}}, w2.iw);
  ctrl.attach(w3.w, w3.lr, f3Input, {id: 'f3', fieldKey: 'camera_speed', label: 'Shot 1 Camera speed', shotNumber: 1, itemIndex: null, itemLabel: '', suggestions: ['Slow', 'Normal', 'Fast'], onAccept() {}}, w3.iw);
  ctrl.attach(w4.w, w4.lr, f4Input, {id: 'f4', fieldKey: 'composition', label: 'Shot 1 Composition', shotNumber: 1, itemIndex: null, itemLabel: '', suggestions: ['Close-up', 'Wide shot'], onAccept() {}}, w4.iw);

  const acceptedCalls = [];
  let acceptResult = {ok: true};
  const blockMeta = {
    id: 'a:block:detail_camera:shot-1',
    blockKey: 'detail_camera',
    scope: 'shot',
    shotNumber: 1,
    label: 'Shot 1 Camera',
    fields: [
      {id: 'f1', fieldKey: 'camera_position', label: 'Shot 1 Camera position', shotNumber: 1, itemIndex: null, itemLabel: '', clearable: true, suggestions: null, getValue: () => f1Input.value},
      {id: 'f2', fieldKey: 'camera_movement', label: 'Shot 1 Camera movement', shotNumber: 1, itemIndex: null, itemLabel: '', clearable: true, suggestions: ['Push In', 'Static Shot'], getValue: () => f2Input.value},
      {id: 'f3', fieldKey: 'camera_speed', label: 'Shot 1 Camera speed', shotNumber: 1, itemIndex: null, itemLabel: '', clearable: true, suggestions: ['Slow', 'Normal', 'Fast'], getValue: () => f3Input.value},
      {id: 'f4', fieldKey: 'composition', label: 'Shot 1 Composition', shotNumber: 1, itemIndex: null, itemLabel: '', clearable: true, suggestions: ['Close-up', 'Wide shot'], getValue: () => f4Input.value},
    ],
    onAccept: (proposals) => {
      acceptedCalls.push(Object.fromEntries(proposals));
      return acceptResult;
    },
  };
  const trigger = ctrl.attachBlock(container, anchor, blockMeta);
  ctrl.endRender();

  // Starts non-empty -> sparkles / Enhance
  assert.equal(trigger.getAttribute('aria-label'), 'Enhance Shot 1 Camera with AI');

  // Empty all inputs -> live sync swaps to wand / Generate
  f2Input.value = ''; f2Input.fire('input');
  f3Input.value = ''; f3Input.fire('input');
  f4Input.value = ''; f4Input.fire('input');
  assert.equal(trigger.getAttribute('aria-label'), 'Generate Shot 1 Camera with AI');

  // Restore values -> live sync swaps back to Enhance
  f2Input.value = 'Static Shot'; f2Input.fire('input');
  f3Input.value = 'Fast'; f3Input.fire('input');
  f4Input.value = 'Close-up'; f4Input.fire('input');
  assert.equal(trigger.getAttribute('aria-label'), 'Enhance Shot 1 Camera with AI');

  // Open compose bar (mounted right after anchor)
  trigger.click();
  assert.equal(container.children[1].classList.contains('h3fa-bar'), true);
  assert.equal(ctrl.blocksLeave(), false);

  const steer = findAll(container, (n) => n.tagName === 'INPUT' && n.classList.contains('h3fa-input'))[0];
  steer.value = 'low push in';
  steer.fire('input');
  buttonNamed(container, 'Enhance').click();

  assert.equal(ctrl.blocksLeave(), true);
  assert.equal(h.blockAssistCalls.length, 1);
  assert.equal(h.blockAssistCalls[0].payload.block_key, 'detail_camera');
  assert.equal(h.blockAssistCalls[0].payload.scope, 'shot');
  assert.equal(h.blockAssistCalls[0].payload.shot_number, 1);
  assert.equal(h.blockAssistCalls[0].payload.mode, 'enhance');
  assert.equal(h.blockAssistCalls[0].payload.feedback, 'low push in');
  assert.equal(h.blockAssistCalls[0].payload.fields.length, 4);

  // Resolve with New (f1), Updated (f2), Cleared (f3), Unchanged (f4)
  pending.resolve({ok: true, fields: {f1: 'Low beside door', f2: 'Push In', f3: '', f4: 'Close-up'}, backend: 'http'});
  await new Promise((r) => setTimeout(r, 0));

  const bar = findAll(container, (n) => n.classList?.contains('h3fa-bar'))[0];
  const badges = findAll(bar, (n) => n.classList?.contains('h3fa-badge')).map((n) => n.textContent);
  assert.deepEqual(badges, ['New', 'Updated', 'Cleared']);
  assert.match(bar.textContent, /1 unchanged field kept/);

  // Click Keep on Cleared f3 -> restores 'Fast' in proposals, only New + Updated remain
  buttonNamed(bar, 'Keep').click();
  const bar2 = findAll(container, (n) => n.classList?.contains('h3fa-bar'))[0];
  const badges2 = findAll(bar2, (n) => n.classList?.contains('h3fa-badge')).map((n) => n.textContent);
  assert.deepEqual(badges2, ['New', 'Updated']);
  assert.match(bar2.textContent, /2 unchanged fields kept/);

  // Edit f1 in preview and click Refine -> sends live edited/kept proposals as current_value
  const f1Preview = findAll(bar2, (n) => n.getAttribute?.('aria-label') === 'Proposed Shot 1 Camera position')[0];
  f1Preview.value = 'Low ankle height beside door';
  f1Preview.fire('input');
  const followUp = findAll(bar2, (n) => n.classList?.contains('h3fa-input'))[0];
  followUp.value = 'make smoother';
  followUp.fire('input');
  buttonNamed(bar2, 'Refine').click();

  const refineCall = h.blockAssistCalls.at(-1).payload;
  assert.equal(refineCall.mode, 'enhance');
  assert.equal(refineCall.attempt, 0);
  assert.equal(refineCall.feedback, 'make smoother');
  assert.equal(refineCall.fields.find((f) => f.id === 'f1').current_value, 'Low ankle height beside door');
  assert.equal(refineCall.fields.find((f) => f.id === 'f3').current_value, 'Fast');

  // Refine failure preserves preview + shows inline error
  pending.reject(new Error('Upstream timeout'));
  await new Promise((r) => setTimeout(r, 0));
  const barErr = findAll(container, (n) => n.classList?.contains('h3fa-bar'))[0];
  assert.match(barErr.textContent, /Upstream timeout/);
  assert.equal(findAll(barErr, (n) => n.getAttribute?.('aria-label') === 'Proposed Shot 1 Camera position')[0].value, 'Low ankle height beside door');

  // Try again re-runs from originalValues with initialFeedback and attempt=1
  buttonNamed(barErr, 'Try again').click();
  const tryCall = h.blockAssistCalls.at(-1).payload;
  assert.equal(tryCall.attempt, 1);
  assert.equal(tryCall.feedback, 'low push in');
  assert.equal(tryCall.fields.find((f) => f.id === 'f1').current_value, '');
  assert.equal(tryCall.fields.find((f) => f.id === 'f2').current_value, 'Static Shot');
  pending.resolve({ok: true, fields: {f1: '', f2: 'Static Shot', f3: 'Fast', f4: 'Close-up'}, backend: 'http'});
  await new Promise((r) => setTimeout(r, 0));

  // No-op Accept (all values equal originals) closes cleanly without calling onAccept
  const barNoop = findAll(container, (n) => n.classList?.contains('h3fa-bar'))[0];
  buttonNamed(barNoop, 'Accept').click();
  assert.equal(acceptedCalls.length, 0);
  assert.equal(ctrl.session, null);
});

test('FieldAssistController block mode: mutual exclusion with field assist, onAccept error preservation, and stale guard', async () => {
  let pending = null;
  const h = makeHarness({
    prompt: 'detailed_description:\n[Shot 1] Elena pauses.\nCamera movement: Static Shot',
    assistBlockImpl: () => {
      pending = deferred();
      return pending.promise;
    },
  });
  const ctrl = h.panel.assist;
  const container = document.createElement('section');
  const anchor = document.createElement('div');
  container.append(anchor);
  const f1Input = document.createElement('input');
  f1Input.value = 'Static Shot';
  const w1 = document.createElement('div'), lr1 = document.createElement('div'), iw1 = document.createElement('div');
  iw1.append(f1Input); w1.append(lr1, iw1); container.append(w1);

  ctrl.beginRender('a');
  const fieldTrigger = ctrl.attach(w1, lr1, f1Input, {id: 'f1', fieldKey: 'camera_movement', label: 'Shot 1 Camera movement', shotNumber: 1, itemIndex: null, itemLabel: '', suggestions: ['Push In', 'Static Shot'], onAccept() {}}, iw1);
  let onAcceptResult = {ok: false, error: 'Validation boom'};
  const blockTrigger = ctrl.attachBlock(container, anchor, {
    id: 'a:block:detail_camera:shot-1',
    blockKey: 'detail_camera',
    scope: 'shot',
    shotNumber: 1,
    label: 'Shot 1 Camera',
    fields: [{id: 'f1', fieldKey: 'camera_movement', label: 'Shot 1 Camera movement', shotNumber: 1, itemIndex: null, itemLabel: '', clearable: true, suggestions: ['Push In', 'Static Shot'], getValue: () => f1Input.value}],
    onAccept: () => onAcceptResult,
  });
  ctrl.endRender();

  // Opening block while field is in compose auto-closes field
  fieldTrigger.click();
  assert.equal(ctrl.session.fieldId, 'f1');
  blockTrigger.click();
  assert.equal(ctrl.session.kind, 'block');
  assert.equal(ctrl.session.blockId, 'a:block:detail_camera:shot-1');

  // Running block blocks opening field assist
  buttonNamed(container, 'Enhance').click();
  fieldTrigger.click();
  assert.equal(ctrl.session.kind, 'block');
  assert.match(h.panel.message, /Finish, discard, or cancel/);

  // Preview onAccept error keeps preview open with error message
  pending.resolve({ok: true, fields: {f1: 'Push In'}, backend: 'http'});
  await new Promise((r) => setTimeout(r, 0));
  const bar = findAll(container, (n) => n.classList?.contains('h3fa-bar'))[0];
  buttonNamed(bar, 'Accept').click();
  assert.equal(ctrl.session.state, 'preview');
  assert.match(findAll(container, (n) => n.classList?.contains('h3fa-bar'))[0].textContent, /Validation boom/);

  // Stale prompt change disables Accept on retry/re-check
  h.editor.video().prompt += '\nLighting: Warm tungsten';
  onAcceptResult = {ok: true};
  buttonNamed(findAll(container, (n) => n.classList?.contains('h3fa-bar'))[0], 'Accept').click();
  assert.equal(ctrl.session.stale, true);
  assert.equal(buttonNamed(findAll(container, (n) => n.classList?.contains('h3fa-bar'))[0], 'Accept').disabled, true);
});

test('PromptFormPanel block triggers: per-shot, whole-tab on >=2 shots, clip-wide tabs, and exclusions', () => {
  // 1-shot clip on Camera tab -> only Shot 1 Camera trigger (no All shots — Camera)
  const h1 = makeHarness({
    prompt: 'subject_definitions:\n<Subject 1> is Elena.\n\nsummary:\nA quiet pause.\n\nretention_analysis:\n<Subject 1> (appears in [Shot 1]): fully_preserved - Coat.\n\ndetailed_description:\n[Shot 1] Elena pauses.\n\nnon_diegetic_music:\nLow strings.',
  });
  h1.advancedSwitch().click();
  h1.openTab('Camera');
  assert.ok(h1.trigger('Shot 1 Camera block'));
  assert.equal(h1.trigger('All shots — Camera'), undefined);

  // Clip-wide tabs with entries -> triggers present
  h1.openTab('Subjects & references');
  assert.ok(h1.trigger('Subjects & references'));
  h1.openTab('Reference retention');
  assert.ok(h1.trigger('Reference retention'));
  h1.openTab('Soundscape');
  assert.ok(h1.trigger('Soundscape block'));

  // Single-field tabs -> no block triggers (only the single field trigger)
  h1.openTab('Summary');
  assert.equal(findAll(h1.panel.root, (n) => n.classList?.contains('h3pf-block-head')).length, 0);
  h1.openTab('Background music');
  assert.equal(findAll(h1.panel.root, (n) => n.classList?.contains('h3pf-block-head')).length, 0);

  // 2-shot clip -> both All shots and per-Shot N triggers on Shots and detail tabs
  const h2 = makeHarness({
    prompt: 'detailed_description:\n[Shot 1] Elena opens door.\n[Shot 2] At 00:02.000, Marcus looks up.',
  });
  h2.advancedSwitch().click();
  h2.openTab('Shots');
  assert.ok(h2.trigger('All shots — Shots'));
  assert.ok(h2.trigger('Shot 1 block'));
  assert.ok(h2.trigger('Shot 2 block'));

  h2.openTab('Camera');
  assert.ok(h2.trigger('All shots — Camera'));
  assert.ok(h2.trigger('Shot 1 Camera block'));
  assert.ok(h2.trigger('Shot 2 Camera block'));

  // Empty structured tabs -> no block triggers
  h2.openTab('Subjects & references');
  assert.equal(h2.trigger('Subjects & references'), undefined);
  h2.openTab('Reference retention');
  assert.equal(h2.trigger('Reference retention'), undefined);

  // Read-only or no AI -> no block triggers
  h2.openTab('Camera');
  h2.setReadOnly(['Locked']);
  assert.equal(h2.trigger('All shots — Camera'), undefined);
  assert.equal(h2.trigger('Shot 1 Camera block'), undefined);
  h2.setReadOnly([]);
  h2.setTextAi(false);
  assert.equal(h2.trigger('Shot 1 Camera block'), undefined);
});

test('PromptFormPanel atomic Camera block Accept adds, updates, clears cues in 1-step Undo and pins Advanced', async () => {
  const initial = 'detailed_description:\n[Shot 1] Elena pauses at the doorway.\nCamera movement: Static Shot\nCamera speed: Fast';
  const h = makeHarness({
    prompt: initial,
    assistBlockImpl: (payload) => {
      const byKey = (fk) => payload.fields.find((f) => f.field_key === fk).id;
      return Promise.resolve({
        ok: true,
        fields: {
          [byKey('composition')]: 'Close-up',
          [byKey('camera_position')]: 'Low eye-level beside the doorframe',
          [byKey('camera_movement')]: 'Push In',
          [byKey('camera_speed')]: '',
        },
        backend: 'http',
      });
    },
  });
  if (h.advancedSwitch().getAttribute('aria-checked') !== 'true') h.advancedSwitch().click();
  h.openTab('Camera');
  h.trigger('Shot 1 Camera block').click();
  buttonNamed(h.region(), 'Enhance').click();
  await new Promise((r) => setTimeout(r, 0));

  buttonNamed(h.region(), 'Accept').click();
  assert.equal(h.applyCalls.length, 1);
  assert.equal(h.applyCalls[0].structural, true);
  const next = h.editor.video().prompt;
  assert.match(next, /Composition: Close-up/);
  assert.match(next, /Camera position: Low eye-level beside the doorframe/);
  assert.match(next, /Camera movement: Push In/);
  assert.doesNotMatch(next, /Camera speed:/);
  assert.equal(h.panel.advanced, true);

  // 1-step Undo: exactly one history entry added on top of initial state
  assert.equal(h.flushCalls(), 1);
  assert.ok(h.undoSteps() >= 2);
  assert.equal(h.history.entries.length, 2);
  assert.equal(JSON.parse(h.history.entries[0].value).timeline.boxes[0].prompt, initial);
});

test('PromptFormPanel atomic Action block Accept handles repeatable Action singleton promotion and clearing', async () => {
  const h = makeHarness({
    prompt: 'detailed_description:\n[Shot 1] Elena reaches.\nAction: Reaches for the latch.',
    assistBlockImpl: (payload) => {
      const actions = payload.fields.filter((f) => f.field_key === 'action');
      assert.equal(actions.length, 2);
      return Promise.resolve({
        ok: true,
        fields: {
          [actions[0].id]: 'Grabs the iron latch firmly',
          [actions[1].id]: 'Pulls the heavy door inward',
        },
        backend: 'http',
      });
    },
  });
  if (h.advancedSwitch().getAttribute('aria-checked') !== 'true') h.advancedSwitch().click();
  h.openTab('Action');
  buttonNamed(h.panel.root, 'Add Shot 1 action').click();
  h.trigger('Shot 1 Action block').click();
  buttonNamed(h.region(), 'Enhance').click();
  await new Promise((r) => setTimeout(r, 0));

  buttonNamed(h.region(), 'Accept').click();
  assert.equal(h.applyCalls.length, 1);
  const next = h.editor.video().prompt;
  assert.match(next, /Action 1: Grabs the iron latch firmly/);
  assert.match(next, /Action 2: Pulls the heavy door inward/);
});

test('PromptFormPanel atomic Shots block Accept updates narrative, style, dialogue words & delivery preserving metadata', async () => {
  const h = makeHarness({
    prompt: 'detailed_description:\n[Shot 1] At 00:00.000, Elena stands still.\nStyle: Live-action\nDialogue: <Subject 1> (S1), Quietly, says: <d>[English] Wait here.</d>',
    dialogue: 'manual',
    assistBlockImpl: (payload) => {
      const byKey = (fk) => payload.fields.find((f) => f.field_key === fk).id;
      return Promise.resolve({
        ok: true,
        fields: {
          [byKey('shot_description')]: 'Elena leans forward and checks the hallway.',
          [byKey('style')]: 'Modern digital',
          [byKey('dialogue_words')]: 'Stay right behind me.',
          [byKey('dialogue_delivery')]: 'Whispering',
        },
        backend: 'http',
      });
    },
  });
  h.openTab('Shots');
  h.trigger('Shot 1 block').click();
  buttonNamed(h.region(), 'Enhance').click();
  await new Promise((r) => setTimeout(r, 0));

  buttonNamed(h.region(), 'Accept').click();
  assert.equal(h.applyCalls.length, 1);
  const next = h.editor.video().prompt;
  assert.match(next, /\[Shot 1\] At 00:00\.000, Elena leans forward and checks the hallway\./);
  assert.match(next, /Style: Modern digital/);
  assert.match(next, /<Subject 1> \(S1\), Whispering, says: <d>\[English\] Stay right behind me\.<\/d>/);

  // Non-manual dialogue mode (when timeline has recording cues) excludes dialogue fields from block payload
  h.editor.state.dialogue = { cues: [{ id: 'cue-1', start: 0, end: 24, text: 'Wait here.' }] };
  h.editor.video().dialogue = 'recording';
  h.panel.render();
  h.trigger('Shot 1 block').click();
  buttonNamed(h.region(), 'Enhance').click();
  const keysSent = h.blockAssistCalls.at(-1).payload.fields.map((f) => f.field_key);
  assert.equal(keysSent.includes('dialogue_words'), false);
  assert.equal(keysSent.includes('dialogue_delivery'), false);
});

test('PromptFormPanel Subjects, Retention, and Soundscape (virtual + Include toggle) block Accepts preserve bindings', async () => {
  const h = makeHarness({
    prompt: 'subject_definitions:\n<Subject 1> is Woman in olive coat; appearance reference: @image1\n\nretention_analysis:\n<Subject 1> (appears in [Shot 1] wardrobe): fully_preserved - Coat only.\n\ndetailed_description:\n[Shot 1] Elena walks down the hall.',
    assistBlockImpl: (payload) => {
      if (payload.block_key === 'subject_definitions') {
        return Promise.resolve({
          ok: true,
          fields: Object.fromEntries(payload.fields.map((f, i) => [f.id, i === 0 ? 'Woman in rain-soaked olive coat' : 'Tall man carrying brass lantern'])),
          backend: 'http',
        });
      }
      if (payload.block_key === 'retention_analysis') {
        return Promise.resolve({
          ok: true,
          fields: {[payload.fields[0].id]: 'Preserve wet olive coat fabric and shoulder seam.'},
          backend: 'http',
        });
      }
      if (payload.block_key === 'overall_soundscape') {
        const byKey = (fk) => payload.fields.find((f) => f.field_key === fk).id;
        return Promise.resolve({
          ok: true,
          fields: {
            [byKey('overall_soundscape')]: 'Distant rain tapping against narrow corridor glass.',
            [byKey('scene_sound')]: 'Soft wet footsteps echoing on stone tiles.',
          },
          backend: 'http',
        });
      }
      return Promise.resolve({ok: true, fields: {}, backend: 'http'});
    },
  });

  // Subjects & references: existing with @image1 + freshly added complete <Subject 2> draft row
  h.openTab('Subjects & references');
  buttonNamed(h.panel.root, 'Add subject / reference').click();
  h.trigger('Subjects & references').click();
  buttonNamed(h.region(), 'Enhance').click();
  await new Promise((r) => setTimeout(r, 0));
  buttonNamed(h.region(), 'Accept').click();
  assert.match(h.editor.video().prompt, /<Subject 1> is Woman in rain-soaked olive coat; appearance reference: @image1/);
  assert.match(h.editor.video().prompt, /<Subject 2> is Tall man carrying brass lantern/);
  assert.equal(h.panel.newRows.length, 0);

  // Reference retention: preserves target, shots, scope, relationship
  h.openTab('Reference retention');
  h.trigger('Reference retention').click();
  buttonNamed(h.region(), 'Enhance').click();
  await new Promise((r) => setTimeout(r, 0));
  buttonNamed(h.region(), 'Accept').click();
  assert.match(h.editor.video().prompt, /<Subject 1> \(appears in \[Shot 1\] wardrobe\): fully_preserved - Preserve wet olive coat fabric and shoulder seam\./);

  // Soundscape (no overall_soundscape section yet, Include in prompt ON) -> creates overall_soundscape + Shot 1 Scene sound atomically
  h.openTab('Soundscape');
  h.trigger('Soundscape block').click();
  buttonNamed(h.region(), 'Generate').click();
  await new Promise((r) => setTimeout(r, 0));
  buttonNamed(h.region(), 'Accept').click();
  assert.match(h.editor.video().prompt, /overall_soundscape:\nDistant rain tapping against narrow corridor glass\./);
  assert.match(h.editor.video().prompt, /Scene sound: Soft wet footsteps echoing on stone tiles\./);

  // Toggle Include in prompt OFF on Soundscape -> clip-wide overall_soundscape excluded from block payload
  const includeSwitch = findAll(h.panel.root, (n) => n.getAttribute?.('role') === 'switch' && /Include in prompt/.test(n.textContent))[0];
  includeSwitch.click();
  h.trigger('Soundscape block').click();
  buttonNamed(h.region(), 'Enhance').click();
  const soundKeys = h.blockAssistCalls.at(-1).payload.fields.map((f) => f.field_key);
  assert.equal(soundKeys.includes('overall_soundscape'), false);
  assert.deepEqual(soundKeys, ['scene_sound']);
});

test('PromptFormPanel block Accept rejects blanked dialogue_words and blank-words new dialogue_delivery without silent drop or ordinal shift', async () => {
  // Case 1: Existing shot with 2 dialogues -> blanking Dialogue 1 words in Preview must error, never delete Dialogue 1 or shift Dialogue 2
  const initialTwo = 'detailed_description:\n[Shot 1] Hallway.\nDialogue 1: <Subject 1> (S1), Quietly, says: <d>[English] First line.</d>\nDialogue 2: <Subject 2> (S2), Measured, says: <d>[English] Second line.</d>';
  const h1 = makeHarness({
    prompt: initialTwo,
    dialogue: 'manual',
    assistBlockImpl: (payload) => {
      const d1Words = payload.fields.find((f) => f.field_key === 'dialogue_words' && f.label.includes('dialogue 1'));
      const d1Del = payload.fields.find((f) => f.field_key === 'dialogue_delivery' && f.label.includes('dialogue 1'));
      return Promise.resolve({
        ok: true,
        fields: {[d1Words.id]: 'Updated first line.', [d1Del.id]: 'Whispering'},
        backend: 'http',
      });
    },
  });
  h1.openTab('Shots');
  h1.trigger('Shot 1 block').click();
  buttonNamed(h1.region(), 'Enhance').click();
  await new Promise((r) => setTimeout(r, 0));

  // User manually blanks Dialogue 1 words in Preview textarea
  const d1Area = findAll(h1.region(), (n) => n.getAttribute?.('aria-label') === 'Proposed Shot 1 dialogue 1 words')[0];
  d1Area.value = '';
  d1Area.fire('input');
  buttonNamed(h1.region(), 'Accept').click();

  assert.equal(h1.editor.video().prompt, initialTwo, 'prompt untouched on blanked dialogue_words');
  assert.equal(h1.panel.assist.session.state, 'preview', 'stays in preview with error');
  assert.match(h1.region().textContent, /Dialogue words cannot be empty/);

  // Case 2: Complete new dialogue row (valid speaker + language, empty words) with AI proposing delivery only -> errors instead of silently dropping
  const initialNew = 'detailed_description:\n[Shot 1] Hallway.';
  const h2 = makeHarness({
    prompt: initialNew,
    dialogue: 'manual',
    assistBlockImpl: (payload) => {
      const del = payload.fields.find((f) => f.field_key === 'dialogue_delivery');
      return Promise.resolve({
        ok: true,
        fields: {[del.id]: 'Whispering'},
        backend: 'http',
      });
    },
  });
  h2.openTab('Shots');
  buttonNamed(h2.panel.root, 'Add dialogue').click();
  const spk = h2.field('Shot 1 dialogue 1 speaker IDs');
  spk.value = 'S1'; spk.fire('input');
  const lang = h2.field('Shot 1 dialogue 1 language');
  lang.value = 'English'; lang.fire('input');
  h2.panel.render();

  h2.trigger('Shot 1 block').click();
  buttonNamed(h2.region(), 'Enhance').click();
  await new Promise((r) => setTimeout(r, 0));
  buttonNamed(h2.region(), 'Accept').click();

  assert.equal(h2.editor.video().prompt, initialNew);
  assert.equal(h2.panel.assist.session.state, 'preview');
  assert.match(h2.region().textContent, /Add dialogue words before applying dialogue delivery/);
});

test('PromptFormPanel block Accept clears stale error draft on existing structured row so accepted text renders', async () => {
  const h = makeHarness({
    prompt: 'subject_definitions:\n<Subject 1> is Woman in olive coat.\n\ndetailed_description:\n[Shot 1] Hallway.',
    assistBlockImpl: (payload) => Promise.resolve({
      ok: true,
      fields: {[payload.fields[0].id]: 'Woman in rain-soaked olive coat'},
      backend: 'http',
    }),
  });
  h.openTab('Subjects & references');
  // Create a failed draft on existing <Subject 1> by clearing description (throws validation error, stored in panel.drafts)
  const desc = h.field('<Subject 1> description');
  desc.value = '';
  desc.fire('input');
  assert.equal(h.panel.drafts.size, 1);

  h.trigger('Subjects & references').click();
  buttonNamed(h.region(), 'Generate').click();
  await new Promise((r) => setTimeout(r, 0));
  buttonNamed(h.region(), 'Accept').click();

  assert.equal(h.panel.drafts.size, 0, 'stale draft on committed row is cleared');
  assert.equal(h.field('<Subject 1> description').value, 'Woman in rain-soaked olive coat');
  assert.match(h.editor.video().prompt, /<Subject 1> is Woman in rain-soaked olive coat/);
});
