import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, findAll, buttonNamed } from './fake_dom.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
import { TimelineEditor } from '../../web/h3c_timeline_editor.mjs';
import { EditHistory } from '../../web/h3c_history.mjs';
import { PromptFormPanel } from '../../web/h3c_prompt_form.mjs';
import { CastPage } from '../../web/h3c_cast.mjs';
import {
  FEATURE,
  createEmptyPromptSpec,
  compilePromptSpec,
} from '../../web/h3c_prompt_spec.mjs';

installDom();

function makeEditorHarness({
  boxes = [{ id: 'a', frames: 192, exact: true, seed: 1, cut: true, prompt: '' }],
  sharedPrompt = '',
  bible = null,
  context = 24,
  hasTextAi = true,
  convertPromptImpl = null,
  assistImpl = null,
  assistBlockImpl = null,
  selected = 0,
} = {}) {
  const undoSteps = [];
  const assistCalls = [];
  const blockAssistCalls = [];
  const convertCalls = [];
  const state = model.parseState(JSON.stringify({
    prompt: sharedPrompt,
    ...(boxes.some((b) => b.prompt_spec) ? { requires: [FEATURE] } : {}),
    boxes,
    ...(bible ? { bible } : {}),
  }));
  // Keep explicit dialogue flag if provided
  boxes.forEach((b, i) => {
    if (b.dialogue) state.boxes[i].dialogue = b.dialogue;
    if (b.cast) state.boxes[i].cast = structuredClone(b.cast);
  });

  const host = {
    context: () => context,
    connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
    hasTextAi: () => hasTextAi,
    aiSettingsChecked: () => true,
    refreshTextAiStatus: () => Promise.resolve(hasTextAi),
    undoStep: () => undoSteps.push(Date.now()),
    convertPrompt: async (payload) => {
      convertCalls.push(structuredClone(payload));
      if (convertPromptImpl) return convertPromptImpl(payload);
      const spec = createEmptyPromptSpec({ advanced: true });
      spec.shots[0].action_chain.primary_action = 'AI decomposed shot action.';
      return {
        ok: true,
        mode: payload.mode ?? 'ai',
        prompt_spec: spec,
        compiled_prompt: compilePromptSpec(spec),
        warnings: [],
        notes: ['Decomposed by AI'],
        dropped_narratives: [],
        unparsed_prose_shots: [],
      };
    },
    assistPromptField: async (payload) => {
      assistCalls.push(structuredClone(payload));
      if (assistImpl) return assistImpl(payload);
      return { ok: true, text: 'Drives three urgent strides down the slick alley.' };
    },
    assistPromptBlock: async (payload) => {
      blockAssistCalls.push(structuredClone(payload));
      if (assistBlockImpl) return assistBlockImpl(payload);
      const fields = {};
      for (const f of payload.fields ?? []) fields[f.id] = f.current_value || `AI ${f.field_key}`;
      return { ok: true, fields };
    },
  };

  const editor = Object.assign(Object.create(TimelineEditor.prototype), {
    state,
    selected,
    picked: null,
    rawPrompt: false,
    host,
    sectionMarks: [],
    frameImages: { root: document.createElement('div'), target: { kind: 'shot', shot: 1 }, open() {}, destroy() {} },
    replacements: { close() {}, destroy() {} },
    cast: { changed() {}, destroy() {} },
    card: { hide() {} },
    selectedShot: 1,
    activeTab: 'prompt',
    previewsEl: document.createElement('div'),
    structureEl: document.createElement('div'),
    sectionsButton: document.createElement('button'),
    rawButton: document.createElement('button'),
    promptEl: document.createElement('textarea'),
    promptMarks: { root: document.createElement('div'), render() {}, destroy() {} },
    rawPromptEl: document.createElement('div'),
    video() { return this.state.boxes[this.selected]; },
    box() { return this.video(); },
    pickedLayer: () => null,
    pickedInfo: () => ({ tags: [] }),
    referenceOptions: () => [],
    connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
    connectedSets: () => ({ images: new Set(), audios: new Set(), videos: new Set(), video_audios: new Set() }),
    runsFlf: () => false,
    fillStill() {},
    shotSplit: () => document.createElement('div'),
    savedStills: () => document.createElement('div'),
    flushTyping() {},
  });
  Object.defineProperty(editor, 'readOnly', { value: [], configurable: true });
  editor.promptMarks.root.append(editor.promptEl);
  editor.rawPromptEl.append(editor.promptMarks.root);
  editor.promptEl.addEventListener('input', () => {
    if (editor.video()?.prompt_spec) return;
    editor.video().prompt = editor.promptEl.value;
    editor.typed();
  });

  const history = new EditHistory({ timeline: structuredClone(editor.state), settings: {} });
  const record = () => history.record({ timeline: structuredClone(editor.state), settings: {} }, 'Prompt');
  editor.typed = record;
  editor.commit = record;

  const panel = new PromptFormPanel(editor);
  editor.promptForm = panel;
  editor.structureEl.append(panel.root);
  editor.renderPrompt();

  const field = (label) => findAll(panel.root, (n) => n.getAttribute?.('aria-label') === label)[0];
  const input = (label, value) => {
    const node = field(label);
    if (!node) throw new Error(`No field ${label}`);
    node.value = value;
    node.fire('input');
    if (node.tagName !== 'TEXTAREA') node.fire('change');
  };
  const tabs = () => findAll(panel.root, (n) => n.getAttribute?.('role') === 'tab').map((n) => n.textContent);
  const openTab = (name) => findAll(panel.root, (n) => n.getAttribute?.('role') === 'tab' && n.textContent === name)[0].click();
  const advancedSwitch = () => findAll(panel.root, (n) => n.getAttribute?.('role') === 'switch' && /^Advanced/.test(n.textContent))[0];

  return {
    editor,
    panel,
    history,
    undoSteps,
    assistCalls,
    blockAssistCalls,
    convertCalls,
    field,
    input,
    tabs,
    openTab,
    advancedSwitch,
    stored: () => structuredClone(editor.state),
  };
}

function richSpec() {
  const spec = createEmptyPromptSpec({ advanced: true });
  spec.subject_definitions = [
    { target: '<Subject 1>', description: 'Nadia in a navy bomber', sources: [{ slot: 'image1', role: 'appearance' }] },
  ];
  spec.summary = 'Nadia slips away down a wet alley.';
  spec.shots[0].composition = {
    framing_id: 'lens-fisheye-low-8',
    shot_size: 'Medium wide shot',
    framing: 'Fisheye low framing beside a dumpster',
  };
  spec.shots[0].subject_state = {
    summary: '<Subject 1> crouched behind the damp dumpster',
    gaze: 'Locked toward the exit',
    expression: 'Jaw tight',
    breathing: 'Short tense breaths',
    posture: 'Coiled forward',
    hands: 'Fingers pressed against cold steel',
  };
  spec.shots[0].action_chain = {
    initial_state: '<Subject 1> holds motionless',
    trigger: 'A crimson scanning beam clips the steel rim',
    primary_action: '<Subject 1> lunges forward across wet asphalt',
    additional_actions: [],
    displacement: 'Drives three urgent paces down-alley',
    contact_or_reaction: 'Boots slap through a puddle',
    final_state: '<Subject 1> skids behind an archway',
  };
  spec.shots[0].camera_chain = {
    movement_id: 'move-side-track',
    variant_id: 'side-track',
    position: 'High aerial crane rig',
    movement: 'Side Tracking',
    direction: 'tracking left to right',
    speed: 'fast',
    amplitude: 'large',
    subject_followed: '<Subject 1>',
    focus: 'Rack focus to background alley',
    depth_of_field: 'Deep focus front-to-back sharp',
  };
  spec.shots[0].environment_feedback = {
    physical_response: 'Rain sprays upward off wet pavement',
    effects: [{ trigger: 'Beam sweep', effect: 'Red glare', motion: 'Sweeps left', response: 'Puddle glints' }],
  };
  spec.shots[0].lighting = {
    lighting: 'Cool sodium streetlight',
    light_direction: 'Backlit from alley entrance',
    colour_contrast: 'Deep teal shadows',
    reflections: 'Neon ribbons on asphalt',
    atmosphere: 'Fine drizzle',
    materials: 'Wet brick and matte nylon',
  };
  spec.shots[0].continuity = { continuity: 'Keep bomber wet', recovery: 'Stays balanced' };
  spec.shots[0].scene_sound = 'Sharp boot splashes.';
  spec.overall_soundscape = 'Rain hiss and distant traffic.';
  return spec;
}

test('test_advanced_off_renders_3_field_card_hides_detail_tabs_and_preserves_fields_across_reload', () => {
  const spec = richSpec();
  const h = makeEditorHarness({
    boxes: [{ id: 'a', frames: 192, exact: true, seed: 1, cut: true, prompt: '', prompt_spec: spec }],
  });

  // Advanced ON: all 6 causal detail tabs visible
  assert.equal(h.advancedSwitch().getAttribute('aria-checked'), 'true');
  assert.deepEqual(h.tabs(), [
    'Subjects & references', 'Summary', 'Reference retention', 'Shots',
    'Action', 'Camera', 'Effects', 'Lighting', 'Acting', 'Continuity',
    'Soundscape', 'Background music',
  ]);

  // Action tab shows all 6 causal steps in order
  h.openTab('Action');
  const actionLabels = findAll(h.panel.root, (n) => /^Shot 1 /.test(n.getAttribute?.('aria-label') ?? '') && (n.tagName === 'TEXTAREA' || n.tagName === 'INPUT'))
    .map((n) => n.getAttribute('aria-label'));
  assert.deepEqual(actionLabels, [
    'Shot 1 Initial state',
    'Shot 1 Trigger',
    'Shot 1 Primary action',
    'Shot 1 Displacement / momentum',
    'Shot 1 Contact or reaction',
    'Shot 1 Final state',
  ]);

  // Structured clips remove legacy Include in prompt switches
  for (const tabName of ['Summary', 'Soundscape', 'Background music']) {
    h.openTab(tabName);
    const includeSwitches = findAll(h.panel.root, (n) => n.getAttribute?.('role') === 'switch' && /Include in prompt/i.test(n.textContent));
    assert.equal(includeSwitches.length, 0, `${tabName} must not render legacy Include in prompt switch`);
  }

  // Toggle Advanced OFF — must NOT call confirm() or delete stored advanced fields
  let confirmCalled = false;
  globalThis.confirm = () => { confirmCalled = true; return false; };
  try {
    h.advancedSwitch().click();
  } finally {
    delete globalThis.confirm;
  }
  assert.equal(confirmCalled, false, 'Structured Advanced OFF must not confirm or delete data');
  assert.equal(h.advancedSwitch().getAttribute('aria-checked'), 'false');
  assert.equal(h.stored().boxes[0].prompt_spec.advanced, false);

  // All 6 detail tabs hidden
  assert.deepEqual(h.tabs(), [
    'Subjects & references', 'Summary', 'Reference retention', 'Shots',
    'Soundscape', 'Background music',
  ]);

  // Shots tab renders compact 3-field card (Subject / Scene, Main Action, Camera summary bar + picker)
  h.openTab('Shots');
  assert.ok(h.field('Shot 1 Subject / Scene'));
  assert.equal(h.field('Shot 1 Subject / Scene').value, spec.shots[0].subject_state.summary);
  assert.ok(h.field('Shot 1 Main Action'));
  assert.equal(h.field('Shot 1 Main Action').value, spec.shots[0].action_chain.primary_action);
  assert.ok(findAll(h.panel.root, (n) => n.getAttribute?.('aria-label') === 'Pick camera for Shot 1')[0]);
  assert.equal(h.field('Shot 1 description'), undefined, 'Structured shots must not render legacy Shot description');

  // Compiled prompt shrinks concisely while stored advanced fields stay intact
  assert.doesNotMatch(h.stored().boxes[0].prompt, /crimson scanning beam/);
  assert.equal(
    h.stored().boxes[0].prompt_spec.shots[0].action_chain.trigger,
    'A crimson scanning beam clips the steel rim',
  );

  // Reload from serialized JSON preserves Advanced: OFF and all stored advanced fields
  const serialized = model.serialize(h.editor.state);
  const reloadedState = model.parseState(serialized);
  const h2 = makeEditorHarness({ boxes: reloadedState.boxes });
  assert.equal(h2.advancedSwitch().getAttribute('aria-checked'), 'false');
  assert.ok(!h2.tabs().includes('Action'));
  h2.advancedSwitch().click();
  assert.equal(h2.advancedSwitch().getAttribute('aria-checked'), 'true');
  h2.openTab('Action');
  assert.equal(h2.field('Shot 1 Trigger').value, 'A crimson scanning beam clips the steel rim');
  assert.equal(h2.field('Shot 1 Displacement / momentum').value, 'Drives three urgent paces down-alley');
  assert.equal(h2.field('Shot 1 Final state').value, '<Subject 1> skids behind an archway');
  assert.match(h2.stored().boxes[0].prompt, /crimson scanning beam/);
});

test('test_blank_clip_auto_initializes_on_sections_edit_and_stays_raw_on_raw_typing', () => {
  // Case 1: Blank clip stays lightweight raw on initial render and when typing directly into Raw text
  const rawClip = makeEditorHarness({
    boxes: [{ id: 'a', frames: 120, exact: true, seed: 1, cut: true, prompt: '' }],
  });
  assert.equal(rawClip.stored().boxes[0].prompt_spec, undefined);
  assert.equal(rawClip.stored().boxes[0].prompt, '');
  assert.ok(!model.requiredFeatures(rawClip.editor.state).includes(FEATURE));
  assert.doesNotMatch(rawClip.panel.root.textContent, /Legacy raw text/i);

  rawClip.editor.rawPrompt = true;
  rawClip.editor.renderPrompt();
  assert.equal(rawClip.editor.promptEl.readOnly, false);
  rawClip.editor.promptEl.value = 'Hand-typed raw prompt.';
  rawClip.editor.promptEl.fire('input');
  assert.equal(rawClip.stored().boxes[0].prompt_spec, undefined);
  assert.equal(rawClip.stored().boxes[0].prompt, 'Hand-typed raw prompt.');
  assert.ok(!model.requiredFeatures(rawClip.editor.state).includes(FEATURE));

  // Case 2: Blank clip auto-initializes prompt_spec on first Sections edit
  const secClip = makeEditorHarness({
    boxes: [{ id: 'a', frames: 120, exact: true, seed: 1, cut: true, prompt: '' }],
  });
  secClip.openTab('Shots');
  secClip.input('Shot 1 Main Action', 'A gull glides past the pier.');
  assert.ok(secClip.stored().boxes[0].prompt_spec, 'First Sections edit on blank clip must auto-init prompt_spec');
  assert.equal(secClip.stored().boxes[0].prompt_spec.version, 1);
  assert.equal(secClip.stored().boxes[0].prompt_spec.shots[0].action_chain.primary_action, 'A gull glides past the pier.');
  assert.match(secClip.stored().boxes[0].prompt, /\[Shot 1\] A gull glides past the pier\./);
  assert.ok(model.requiredFeatures(secClip.editor.state).includes(FEATURE));

  // Case 3: Blank clip auto-initializes prompt_spec on Camera Picker apply
  const camClip = makeEditorHarness({
    boxes: [{ id: 'a', frames: 120, exact: true, seed: 1, cut: true, prompt: '' }],
  });
  camClip.openTab('Shots');
  findAll(camClip.panel.root, (n) => n.getAttribute?.('aria-label') === 'Pick camera for Shot 1')[0].click();
  const modal = camClip.panel.cameraPicker;
  findAll(modal.root, (n) => n.dataset?.id === 'size-ws')[0].click();
  buttonNamed(modal.root, 'Apply to Shot 1').click();
  assert.ok(camClip.stored().boxes[0].prompt_spec);
  assert.equal(camClip.stored().boxes[0].prompt_spec.shots[0].composition.framing_id, 'size-ws');
  assert.doesNotMatch(camClip.stored().boxes[0].prompt, /Shot size:/);

  // Case 4: Multi-keystroke subject definition entry commits once (no duplicate subject), and partial speed text never writes invalid enum
  camClip.openTab('Subjects & references');
  buttonNamed(camClip.panel.root, 'Add subject / reference').click();
  camClip.input('<Subject 1> description', 'M');
  camClip.input('<Subject 1> description', 'Mara in a raincoat.');
  assert.equal(camClip.stored().boxes[0].prompt_spec.subject_definitions.length, 1);
  assert.equal(camClip.stored().boxes[0].prompt_spec.subject_definitions[0].description, 'Mara in a raincoat.');

  camClip.advancedSwitch().click();
  camClip.openTab('Camera');
  camClip.input('Shot 1 Camera speed', 'fa');
  assert.equal(camClip.stored().boxes[0].prompt_spec.shots[0].camera_chain.speed, '');
  camClip.input('Shot 1 Camera speed', 'Fast');
  assert.equal(camClip.stored().boxes[0].prompt_spec.shots[0].camera_chain.speed, 'fast');
});

test('test_raw_preview_displays_carry_shifted_clock_while_persisting_local_start_ms', () => {
  const twoShot = createEmptyPromptSpec({ advanced: false });
  twoShot.shots[0].action_chain.primary_action = 'She steps through the arch.';
  twoShot.shots.push({
    ...createEmptyPromptSpec().shots[0],
    number: 2,
    start_ms: 2500,
    transition: 'cut',
    action_chain: { ...createEmptyPromptSpec().shots[0].action_chain, primary_action: 'Streetlights blink on.' },
  });

  const h = makeEditorHarness({
    context: 12, // 12 / 24 = 500ms carry
    selected: 1,
    boxes: [
      { id: 'b1', frames: 96, exact: true, seed: 1, cut: true, prompt: 'Opening shot.' },
      { id: 'b2', frames: 144, exact: true, seed: 2, cut: false, prompt: '', prompt_spec: twoShot },
    ],
  });

  // Switch to Raw text preview
  h.editor.rawPrompt = true;
  h.editor.renderPrompt();
  assert.equal(h.editor.promptEl.readOnly, true);
  assert.match(h.editor.promptEl.value, /\[Shot 2\] At 00:03\.000, the camera cuts to a new shot\./);
  assert.equal(h.stored().boxes[1].prompt_spec.shots[1].start_ms, 2500, 'Disk start_ms must stay clip-local');
  assert.ok(buttonNamed(h.editor.rawPromptEl, 'Copy'));
  assert.ok(buttonNamed(h.editor.rawPromptEl, 'Edit in Sections'));
  const detachBtn = buttonNamed(h.editor.rawPromptEl, 'Detach to raw text');
  assert.ok(detachBtn);
  assert.equal(findAll(h.editor.promptMarks.root, (el) => el.className === 'h3ct-raw-banner').length, 0);

  // Edit in Sections jumps back to Sections
  buttonNamed(h.editor.rawPromptEl, 'Edit in Sections').click();
  assert.equal(h.editor.rawPrompt, false);

  // Detach unlocks Raw text editing, keeps compiled prose, and removes structured-prompts-1 without confirm()
  h.editor.rawPrompt = true;
  h.editor.renderPrompt();
  let detachConfirmCalled = false;
  globalThis.confirm = () => { detachConfirmCalled = true; return false; };
  try {
    buttonNamed(h.editor.rawPromptEl, 'Detach to raw text').click();
  } finally {
    delete globalThis.confirm;
  }
  assert.equal(detachConfirmCalled, false, 'Detach to raw text must not call globalThis.confirm');
  assert.equal(h.stored().boxes[1].prompt_spec, undefined);
  assert.equal(h.editor.promptEl.readOnly, false);
  assert.match(h.stored().boxes[1].prompt, /Streetlights blink on\./);
  // Review #4: Detach on a continuing clip MUST preserve carry-shifted clock (00:03.000, not 00:02.500) so re-converting doesn't double-subtract carryMs!
  assert.match(h.stored().boxes[1].prompt, /\[Shot 2\] At 00:03\.000, the camera cuts to a new shot\./);
  assert.ok(!model.requiredFeatures(h.editor.state).includes(FEATURE));
});

test('Camera Picker apply updates composition + camera_chain with zero contradicting prose and triggers height/DoF warning pills', () => {
  const spec = richSpec();
  const h = makeEditorHarness({
    boxes: [{ id: 'a', frames: 192, exact: true, seed: 1, cut: true, prompt: '', prompt_spec: spec }],
  });

  // Contradiction warning pills appear for camera_height_clash and dof_focus_clash
  const pills = findAll(h.panel.root, (n) => n.classList?.contains('h3pf-warn-pill'));
  const heightPill = pills.find((p) => p.dataset?.code === 'camera_height_clash');
  const dofPill = pills.find((p) => p.dataset?.code === 'dof_focus_clash');
  assert.ok(heightPill, 'Must show camera_height_clash warning pill');
  assert.ok(dofPill, 'Must show dof_focus_clash warning pill');

  // Clicking warning pill navigates to Camera tab
  heightPill.click();
  assert.equal(h.panel.section, 'detail_camera');

  // Open Camera Picker -> recalls framing_id 'lens-fisheye-low-8' directly
  const beforeHistory = h.history.entries.length;
  findAll(h.panel.root, (n) => n.getAttribute?.('aria-label') === 'Visual picker for Shot 1')[0].click();
  const modal = h.panel.cameraPicker;
  assert.equal(modal.stagedFramingId, 'lens-fisheye-low-8');
  assert.equal(modal.stagedMovementId, 'move-side-track');
  assert.equal(modal.stagedVariantId, 'side-track');
  assert.equal(modal.stagedSpeed, 'Fast');
  assert.equal(modal.stagedAmplitude, 'Large');

  // Switch framing to comp-low-3-4 and movement to move-push-pull (push-in) + Slow + Small
  findAll(modal.root, (n) => n.dataset?.id === 'comp-low-3-4')[0].click();
  findAll(modal.root, (n) => n.getAttribute?.('role') === 'tab' && /Movement/.test(n.textContent))[0].click();
  findAll(modal.root, (n) => n.dataset?.id === 'move-push-pull')[0].click();
  findAll(modal.root, (n) => n.getAttribute?.('aria-label') === 'Camera speed Slow')[0].click();
  findAll(modal.root, (n) => n.getAttribute?.('aria-label') === 'Camera amplitude Small')[0].click();
  buttonNamed(modal.root, 'Apply to Shot 1').click();

  assert.equal(modal.isOpen(), false);
  assert.equal(h.history.entries.length, beforeHistory + 1);
  const nextShot = h.stored().boxes[0].prompt_spec.shots[0];
  assert.equal(nextShot.composition.framing_id, 'comp-low-3-4');
  assert.equal(nextShot.camera_chain.movement_id, 'move-push-pull');
  assert.equal(nextShot.camera_chain.speed, 'slow');
  assert.equal(nextShot.camera_chain.amplitude, 'small');
  const compiled = h.stored().boxes[0].prompt;
  assert.doesNotMatch(compiled, /^(?:Composition|Shot size|Camera movement|Camera speed):/m);
  assert.doesNotMatch(compiled, /tracks sideways|High aerial/i);
  assert.match(compiled, /The camera pushes in.*at slow speed with small amplitude/);
});

test('Legacy non-empty raw clip offers deterministic Convert to Structured JSON and AI Decompose', async () => {
  const legacyPrompt = 'integrated_multimodal_description:\n[Shot 1] Wide crane shot sweeping overhead.\nComposition: Close-up tight framing\nAction: She unlocks the brass padlock.\nCamera movement: Static Shot';
  const h = makeEditorHarness({
    boxes: [{ id: 'a', frames: 120, exact: true, seed: 1, cut: true, prompt: legacyPrompt }],
  });

  // Shows legacy banner in Sections while preserving legacy prompt untouched
  assert.match(h.panel.root.textContent, /Legacy raw text/i);
  const convertBtn = buttonNamed(h.panel.root, 'Convert to Structured Prompt');
  assert.ok(convertBtn);
  assert.ok(buttonNamed(h.panel.root, 'Decompose with AI'));

  // Deterministic conversion drops contradictory narrative and compiles clean prose
  convertBtn.click();
  await Promise.resolve();
  const converted = h.stored().boxes[0];
  assert.ok(converted.prompt_spec);
  assert.equal(converted.prompt_spec.shots[0].action_chain.primary_action, 'She unlocks the brass padlock.');
  assert.doesNotMatch(converted.prompt, /crane shot sweeping overhead/i);
  assert.doesNotMatch(converted.prompt, /^Camera movement:/m);
  assert.match(converted.prompt, /The camera remains static/);

  // Test AI Decompose on pure-prose legacy clip
  const hAi = makeEditorHarness({
    boxes: [{ id: 'a', frames: 120, exact: true, seed: 1, cut: true, prompt: 'Rain streaks the train window as she looks away.' }],
  });
  buttonNamed(hAi.panel.root, 'Decompose with AI').click();
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(hAi.convertCalls.length, 1);
  assert.equal(hAi.convertCalls[0].mode, 'ai');
  assert.equal(hAi.stored().boxes[0].prompt_spec.shots[0].action_chain.primary_action, 'AI decomposed shot action.');
});

test('FieldAssistController sends prompt_spec and field_path on structured clips and applies atomically', async () => {
  const spec = richSpec();
  const h = makeEditorHarness({
    boxes: [{ id: 'a', frames: 192, exact: true, seed: 1, cut: true, prompt: '', prompt_spec: spec }],
  });
  h.openTab('Action');
  const dispBtn = findAll(h.panel.root, (n) => n.getAttribute?.('aria-label') === 'Enhance Shot 1 Displacement / momentum with AI')[0];
  assert.ok(dispBtn);
  dispBtn.click();
  buttonNamed(h.panel.root, 'Enhance').click();
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(h.assistCalls.length, 1);
  assert.equal(h.assistCalls[0].field_path, 'shots[0].action_chain.displacement');
  assert.deepEqual(h.assistCalls[0].prompt_spec, h.stored().boxes[0].prompt_spec);
  buttonNamed(h.panel.root, 'Accept').click();
  assert.equal(h.stored().boxes[0].prompt_spec.shots[0].action_chain.displacement, 'Drives three urgent strides down the slick alley.');
  assert.match(h.stored().boxes[0].prompt, /Drives three urgent strides down the slick alley\./);
});

test('test_cast_apply_updates_prompt_specs_atomically', async () => {
  const initialSpec = createEmptyPromptSpec({ advanced: false });
  initialSpec.shots[0].action_chain.primary_action = '<Subject 1> enters the room.';

  const updatedSpec = structuredClone(initialSpec);
  updatedSpec.subject_definitions = [
    { target: '<Subject 1>', description: 'Mara in a dark wool coat', sources: [{ slot: 'image1', role: 'appearance' }] },
  ];
  const compiledUpdated = compilePromptSpec(updatedSpec);

  const answer = {
    ok: true,
    changed: true,
    subject: '<Subject 1>',
    prompts: { a: compiledUpdated },
    prompt_specs: { a: updatedSpec },
    casts: { a: { '<Subject 1>': 'e1' } },
    schedules: { a: { entities: ['e1'], place: null } },
  };

  const state = model.parseState(JSON.stringify({
    requires: [FEATURE],
    boxes: [{ id: 'a', frames: 96, exact: true, seed: 1, prompt: '', prompt_spec: initialSpec }],
    bible: { entities: [{ id: 'e1', kind: 'character', name: 'Mara', pictures: [], looks: [], description: 'Mara' }] },
  }));
  const editor = {
    state,
    editRevision: 0,
    commits: 0,
    steps: 0,
    renderRefmods() {},
    commit() { this.commits++; this.editRevision++; },
    host: { bible: async () => structuredClone(answer), undoStep() { editor.steps++; } },
  };
  const page = Object.assign(Object.create(CastPage.prototype), { editor, busy: false, drafts: new Map(), render() {} });

  assert.equal(await page.change({ action: 'assign', box: 'a', entity: 'e1' }), true);
  assert.equal(editor.commits, 1);
  assert.equal(editor.steps, 1);
  assert.deepEqual(editor.state.boxes[0].prompt_spec, updatedSpec);
  assert.equal(editor.state.boxes[0].prompt, compiledUpdated);

  // Survives authoritative recompile across save/reload!
  const reloaded = model.parseState(model.serialize(editor.state));
  assert.equal(reloaded.boxes[0].prompt_spec.subject_definitions[0].description, 'Mara in a dark wool coat');
  assert.equal(reloaded.boxes[0].prompt, compiledUpdated);

  // Stale guard rejects late Cast reply if prompt_spec changed while in flight
  let resolveLate;
  editor.host.bible = () => new Promise((r) => { resolveLate = r; });
  const pending = page.change({ action: 'apply', bible: editor.state.bible });
  editor.state.boxes[0].prompt_spec.shots[0].action_chain.primary_action = 'User edited while in flight.';
  resolveLate(structuredClone(answer));
  assert.equal(await pending, false);
});

test('Review #9 & #11: Clip style field + style warning jump, atomic blank-clip applyShot, multi-add/remove subject sources, and primary_action fieldKey', async () => {
  // 1. Clip-level style editable in Sections and reachable via style warning pill
  const spec = createEmptyPromptSpec({ advanced: false });
  spec.style = '35mm film aesthetic';
  spec.shots[0].action_chain.primary_action = 'She crosses the courtyard.';
  const h = makeEditorHarness({
    boxes: [{ id: 'a', frames: 192, exact: true, seed: 1, cut: true, prompt: '', prompt_spec: spec }],
  });
  const styleWarn = findAll(h.panel.root, (n) => n.classList?.contains('h3pf-warn-pill') && n.dataset?.code === 'unsolicited_screen_fx')[0];
  assert.ok(styleWarn, 'Must surface unsolicited_screen_fx pill for spec.style');
  styleWarn.click();
  assert.equal(h.panel.section, 'shots');
  const clipStyleInp = h.field('Clip style');
  assert.ok(clipStyleInp, 'Clip style field must be rendered in Sections mode');
  assert.equal(clipStyleInp.value, '35mm film aesthetic');
  h.input('Clip style', 'Crisp natural live-action cinematography');
  assert.equal(h.stored().boxes[0].prompt_spec.style, 'Crisp natural live-action cinematography');
  assert.match(h.stored().boxes[0].prompt, /Crisp natural live-action cinematography\./);
  assert.equal(findAll(h.panel.root, (n) => n.classList?.contains('h3pf-warn-pill') && n.dataset?.code === 'unsolicited_screen_fx').length, 0);

  // 2. Review #11: Main Action (Shots) and Primary action (Action tab) both send field_key: 'primary_action'
  const mainAssistBtn = findAll(h.panel.root, (n) => n.getAttribute?.('aria-label') === 'Enhance Shot 1 Main Action with AI')[0];
  assert.ok(mainAssistBtn);
  mainAssistBtn.click();
  buttonNamed(h.panel.root, 'Enhance').click();
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(h.assistCalls.at(-1).field_key, 'primary_action');
  assert.equal(h.assistCalls.at(-1).field_path, 'shots[0].action_chain.primary_action');
  buttonNamed(h.panel.root, 'Discard').click();

  h.advancedSwitch().click();
  h.openTab('Action');
  const primAssistBtn = findAll(h.panel.root, (n) => n.getAttribute?.('aria-label') === 'Enhance Shot 1 Primary action with AI')[0];
  assert.ok(primAssistBtn);
  primAssistBtn.click();
  buttonNamed(h.panel.root, 'Enhance').click();
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(h.assistCalls.at(-1).field_key, 'primary_action');
  assert.equal(h.assistCalls.at(-1).field_path, 'shots[0].action_chain.primary_action');
  buttonNamed(h.panel.root, 'Discard').click();

  // 3. Review #9: applyShot on blank clip validates BEFORE committing (no mutation/undo on error, single undo on valid Add shot)
  const blank = makeEditorHarness({
    boxes: [{ id: 'a', frames: 192, exact: true, seed: 1, cut: true, prompt: '' }],
  });
  const initHist = blank.history.entries.length;
  buttonNamed(blank.panel.root, 'Add shot').click();
  const newStartInp = blank.field('New shot start (seconds)');
  newStartInp.value = '-1';
  newStartInp.fire('input');
  buttonNamed(blank.panel.root, 'Apply new shot').click();
  assert.equal(blank.stored().boxes[0].prompt_spec, undefined, 'Invalid Add shot on blank clip must NOT initialize prompt_spec');
  assert.equal(blank.history.entries.length, initHist, 'Invalid Add shot must NOT push an undo entry');

  const newStartInp2 = blank.field('New shot start (seconds)');
  newStartInp2.value = '2.5';
  newStartInp2.fire('input');
  buttonNamed(blank.panel.root, 'Apply new shot').click();
  assert.equal(blank.stored().boxes[0].prompt_spec.shots.length, 2);
  assert.equal(blank.stored().boxes[0].prompt_spec.shots[1].start_ms, 2500);
  assert.equal(blank.history.entries.length, initHist + 1, 'Valid Add shot on blank clip must create exactly 1 undo step');

  // 4. Review #9: _specSubjectsTab multi-add source preserves prior draft row AND Remove source deletes existing source cleanly
  const subSpec = createEmptyPromptSpec({ advanced: false });
  subSpec.subject_definitions = [
    { target: '<Subject 1>', description: 'Nadia', sources: [{ slot: 'image1', role: 'appearance' }] },
  ];
  const sh = makeEditorHarness({
    boxes: [{ id: 'a', frames: 120, exact: true, seed: 1, cut: true, prompt: '', prompt_spec: subSpec }],
  });
  sh.editor.referenceOptions = () => [
    { name: 'image1', title: 'Nadia front' },
    { name: 'image2', title: 'Nadia side' },
    { name: 'image3', title: 'Nadia back' },
  ];
  sh.openTab('Subjects & references');
  // Click Add source twice -> 3 source rows total (1 committed + 2 drafts), never clobbering 1st draft!
  findAll(sh.panel.root, (n) => n.getAttribute?.('aria-label') === 'Add source')[0].click();
  findAll(sh.panel.root, (n) => n.getAttribute?.('aria-label') === 'Add source')[0].click();
  assert.ok(sh.field('<Subject 1> source 2'));
  assert.ok(sh.field('<Subject 1> source 3'));
  // Remove both draft rows then remove existing source 1 cleanly without stalling in drafts
  findAll(sh.panel.root, (n) => n.getAttribute?.('aria-label') === 'Remove <Subject 1> source 3')[0].click();
  findAll(sh.panel.root, (n) => n.getAttribute?.('aria-label') === 'Remove <Subject 1> source 2')[0].click();
  findAll(sh.panel.root, (n) => n.getAttribute?.('aria-label') === 'Remove <Subject 1> source 1')[0].click();
  assert.equal(sh.stored().boxes[0].prompt_spec.subject_definitions[0].sources.length, 0);
  assert.equal(sh.panel.hasDrafts(), false);
});

test('PromptFormPanel renders secondary camera fields, compound summary bar, and routes camera_axis_clash lint pill', () => {
  const spec = createEmptyPromptSpec({ advanced: true });
  spec.shots[0].composition = {
    framing_id: 'size-ws',
    shot_size: 'Wide shot',
    framing: 'Wide Shot, rule-of-thirds placement with open look-room',
  };
  spec.shots[0].action_chain.primary_action = 'She steps across the empty plaza.';
  spec.shots[0].camera_chain = {
    movement_id: 'move-orbit-360',
    variant_id: 'orbit-cw',
    position: 'Eye-level vantage',
    movement: 'Orbit',
    direction: 'Full 360-degree clockwise rotation circling the subject',
    speed: 'slow',
    amplitude: 'large',
    subject_followed: '',
    secondary_movement_id: 'move-crane',
    secondary_variant_id: 'crane-up',
    secondary_movement: 'Crane Up',
    secondary_direction: 'Sweeping ascent lifting away from subject to reveal scale',
    focus: '',
    depth_of_field: '',
  };

  const h = makeEditorHarness({
    boxes: [{ id: 'a', frames: 192, exact: true, seed: 1, cut: true, prompt: '', prompt_spec: spec }],
  });

  // 1. Shot card camera summary bar displays compound "Orbit + Crane Up" in both Basic and Advanced modes
  h.openTab('Shots');
  assert.match(h.panel.root.textContent, /Move:\s*Orbit \+ Crane Up/);
  h.advancedSwitch().click(); // OFF (Basic)
  assert.match(h.panel.root.textContent, /Move:\s*Orbit \+ Crane Up/);
  h.advancedSwitch().click(); // Back ON

  // 2. Camera tab renders Secondary movement & Secondary direction right below Camera direction
  h.openTab('Camera');
  const secMoveInp = h.field('Shot 1 Secondary movement');
  const secDirInp = h.field('Shot 1 Secondary direction');
  assert.ok(secMoveInp, 'Expected Shot 1 Secondary movement input on detail_camera tab');
  assert.ok(secDirInp, 'Expected Shot 1 Secondary direction input on detail_camera tab');
  assert.equal(secMoveInp.value, 'Crane Up');
  assert.match(secDirInp.value, /Sweeping ascent/);

  // 3. Reopening picker from Secondary movement icon opens Movement tab on Slot 2 with both moves recalled
  const secPickBtn = findAll(h.panel.root, (n) => n.getAttribute?.('aria-label') === 'Combine 2nd camera movement for Shot 1')[0];
  assert.ok(secPickBtn, 'Expected Combine 2nd camera movement button');
  secPickBtn.click();
  const modal = h.panel.cameraPicker;
  assert.equal(modal.mode, 'movement');
  assert.equal(modal.activeMoveSlot, 2);
  assert.equal(modal.stagedMovementId, 'move-orbit-360');
  assert.equal(modal.stagedSecondaryMovementId, 'move-crane');
  assert.equal(modal.stagedSecondaryVariantId, 'crane-up');
  modal.close();

  // 4. Typing a conflicting Secondary movement manually clears secondary_*_id, triggers camera_axis_clash pill, and clicking pill jumps to Camera tab
  h.input('Shot 1 Secondary movement', 'Side Tracking');
  assert.equal(h.stored().boxes[0].prompt_spec.shots[0].camera_chain.secondary_movement_id, '');
  assert.equal(h.stored().boxes[0].prompt_spec.shots[0].camera_chain.secondary_variant_id, '');
  h.openTab('Shots');
  const clashPill = findAll(h.panel.root, (n) => n.classList?.contains('h3pf-warn-pill') && n.dataset?.code === 'camera_axis_clash')[0];
  assert.ok(clashPill, 'Expected camera_axis_clash warning pill');
  clashPill.click();
  assert.equal(h.panel.section, 'detail_camera');

  // 5. Framing-only edit in CameraPickerModal preserves custom/conflicting secondary move untouched
  findAll(h.panel.root, (n) => n.getAttribute?.('aria-label') === 'Visual picker for Shot 1')[0].click();
  findAll(modal.root, (n) => n.classList?.contains('h3cam-card') && n.dataset.id === 'comp-low-3-4')[0].click();
  buttonNamed(modal.root, 'Apply to Shot 1').click();
  const afterFramingOnly = h.stored().boxes[0].prompt_spec.shots[0];
  assert.equal(afterFramingOnly.composition.framing_id, 'comp-low-3-4');
  assert.equal(afterFramingOnly.camera_chain.movement, 'Orbit');
  assert.equal(afterFramingOnly.camera_chain.secondary_movement, 'Side Tracking');

  // 6. Legacy raw-only non-empty clip passes allowCombine: false to CameraPickerModal
  const rawH = makeEditorHarness({
    boxes: [{ id: 'r', frames: 120, exact: true, seed: 1, cut: true, prompt: 'integrated_multimodal_description:\n[Shot 1] She waits.' }],
  });
  findAll(rawH.panel.root, (n) => n.getAttribute?.('aria-label') === 'Pick camera for Shot 1')[0].click();
  const rawModal = rawH.panel.cameraPicker;
  assert.equal(rawModal.allowCombine, false);
  findAll(rawModal.root, (n) => n.getAttribute?.('role') === 'tab' && /Movement/.test(n.textContent))[0].click();
  assert.equal(findAll(rawModal.root, (n) => n.dataset?.recipeId).length, 0, 'Raw-only clip must not show 2-axis recipes');
  assert.match(rawModal.root.textContent, /Structured Prompt/i);
  rawModal.close();
});

test('PromptFormPanel renders non_camera_field_camera_leak pills and jumps to subject_definitions, retention_analysis, shots style, and detail tabs', () => {
  const spec = createEmptyPromptSpec({ advanced: true });
  spec.subject_definitions = [
    { target: '<Subject 1>', description: 'Nadia framed in a tight close-up', sources: [{ slot: 'image1', role: 'appearance' }] },
  ];
  spec.retention_analysis = [
    { target: '<Subject 1>', shots: [1], scope: '', relationship: 'fully_preserved', detail: 'keep rack focus locked on her face' },
  ];
  spec.shots[0].style = 'Low-angle noir style';
  spec.shots[0].lighting.atmosphere = 'Mist softens into dreamy bokeh';
  spec.shots[0].action_chain.primary_action = '<Subject 1> sprints as the camera dollies in';

  const h = makeEditorHarness({
    boxes: [{ id: 'a', frames: 192, exact: true, seed: 1, cut: true, prompt: '', prompt_spec: spec }],
  });

  const leakPills = findAll(h.panel.root, (n) => n.classList?.contains('h3pf-warn-pill') && n.dataset?.code === 'non_camera_field_camera_leak');
  assert.equal(leakPills.length, 5);

  const clickMatching = (needle) => {
    const pill = findAll(h.panel.root, (n) => n.classList?.contains('h3pf-warn-pill') && n.dataset?.code === 'non_camera_field_camera_leak' && n.textContent.includes(needle))[0];
    assert.ok(pill, `Expected non_camera_field_camera_leak pill mentioning ${needle}`);
    pill.click();
  };

  clickMatching('Subjects & references · <Subject 1> description');
  assert.equal(h.panel.section, 'subject_definitions');

  clickMatching('Reference retention · <Subject 1> details');
  assert.equal(h.panel.section, 'retention_analysis');

  clickMatching('Shot 1 · Style');
  assert.equal(h.panel.section, 'shots');

  clickMatching('Shot 1 · Atmosphere');
  assert.equal(h.panel.section, 'detail_lighting');

  clickMatching('Shot 1 · Main Action');
  assert.equal(h.panel.section, 'detail_action');
});

test('Warning pills use plain labels, route basic actions to Shots, focus exact inputs without mutating prompt_spec.advanced or undo history', () => {
  const spec = createEmptyPromptSpec({ advanced: false });
  spec.subject_definitions = [
    { target: '<Subject 1>', description: 'Nadia in a tight close-up', sources: [{ slot: 'image1', role: 'appearance' }] },
  ];
  spec.shots[0].action_chain.primary_action = '<Subject 2> steps forward in 35mm film grain as the camera dollies in';
  spec.shots[0].action_chain.additional_actions = ['She ducks under a slow tilt down'];
  spec.shots[0].lighting.atmosphere = 'Mist softens into dreamy bokeh';
  spec.shots[0].environment_feedback.physical_response = 'Dust swirls in the defocused background';
  spec.shots[0].continuity.continuity = 'Keep the 360° orbit momentum';
  spec.shots[0].subject_state.gaze = 'Stares past the telephoto lens';
  spec.shots[0].scene_sound = 'Footsteps echo under an aerial flyover.';

  const h = makeEditorHarness({
    boxes: [{ id: 'a', frames: 192, exact: true, seed: 1, cut: true, prompt: '', prompt_spec: spec }],
  });

  const pills = findAll(h.panel.root, (n) => n.classList?.contains('h3pf-warn-pill'));
  assert.ok(pills.length >= 8, 'Expected warning pills for screen FX, unbound subject, and camera leaks');
  for (const pill of pills) {
    assert.doesNotMatch(pill.textContent, /CFG=1/, 'Warning pill must not contain CFG=1 jargon');
    assert.doesNotMatch(pill.textContent, /shots\[\d+\]\.|subject_definitions|camera_chain|action_chain/, 'Warning pill must not contain raw schema paths');
    assert.doesNotMatch(pill.textContent, /Shot \d+ · Shot \d+/, 'Warning pill must not duplicate Shot N prefix');
  }

  // Track which element receives .focus()
  let lastFocused = null;
  const origRender = h.panel.render.bind(h.panel);
  h.panel.render = () => {
    origRender();
    for (const ctrl of [...h.panel.controls.values(), ...h.panel.controlsByPath.values()]) {
      if (ctrl && !ctrl._focusSpyInstalled) {
        ctrl._focusSpyInstalled = true;
        const origFocus = ctrl.focus?.bind(ctrl);
        ctrl.focus = (...args) => { lastFocused = ctrl; return origFocus?.(...args); };
      }
    }
  };
  h.panel.render();

  const beforeHistory = h.history.entries.length;
  const beforeUndoSteps = h.undoSteps.length;
  const findPill = (code, textSub) => findAll(h.panel.root, (n) => n.classList?.contains('h3pf-warn-pill') && n.dataset?.code === code && n.textContent.includes(textSub))[0];

  // 1. Basic primary_action warning stays on Shots, focuses Shot 1 Main Action, keeps advanced=false, 0 undo steps
  const fxPill = findPill('unsolicited_screen_fx', 'Shot 1 · Main Action');
  assert.ok(fxPill, 'Expected plain-language unsolicited_screen_fx pill for Shot 1 · Main Action');
  fxPill.click();
  assert.equal(h.panel.section, 'shots');
  assert.equal(h.panel.advanced, false);
  assert.equal(h.stored().boxes[0].prompt_spec.advanced, false);
  assert.equal(h.history.entries.length, beforeHistory);
  assert.equal(h.undoSteps.length, beforeUndoSteps);
  assert.equal(lastFocused?.getAttribute?.('aria-label'), 'Shot 1 Main Action');

  // 2. Basic additional_actions[0] warning stays on Shots and focuses Shot 1 Action 2
  const extraActPill = findPill('non_camera_field_camera_leak', 'Shot 1 · Action 2');
  assert.ok(extraActPill, 'Expected pill for Shot 1 · Action 2');
  extraActPill.click();
  assert.equal(h.panel.section, 'shots');
  assert.equal(h.panel.advanced, false);
  assert.equal(lastFocused?.getAttribute?.('aria-label'), 'Shot 1 Action 2');

  // 3. Subject definition warning jumps to Subjects & references and focuses <Subject 1> description
  const subLeakPill = findPill('non_camera_field_camera_leak', 'Subjects & references · <Subject 1> description');
  assert.ok(subLeakPill);
  subLeakPill.click();
  assert.equal(h.panel.section, 'subject_definitions');
  assert.equal(lastFocused?.getAttribute?.('aria-label'), '<Subject 1> description');

  // 4. Unbound subject ref jumps to Subjects & references and focuses Add subject / reference
  const unboundPill = findPill('unbound_subject_ref', 'Subjects & references');
  assert.ok(unboundPill);
  unboundPill.click();
  assert.equal(h.panel.section, 'subject_definitions');
  assert.equal(lastFocused?.textContent, 'Add subject / reference');

  // 5. Scene sound warning jumps to overall_soundscape and focuses Shot 1 Scene sound
  const soundPill = findPill('non_camera_field_camera_leak', 'Shot 1 · Scene sound');
  assert.ok(soundPill);
  soundPill.click();
  assert.equal(h.panel.section, 'overall_soundscape');
  assert.equal(lastFocused?.getAttribute?.('aria-label'), 'Shot 1 Scene sound');

  // 6. Advanced detail warnings reveal advanced tabs via local pin ONLY (prompt_spec.advanced stays false, 0 undo steps)
  for (const [needle, expectedTab, expectedLabel] of [
    ['Shot 1 · Atmosphere', 'detail_lighting', 'Shot 1 Atmosphere'],
    ['Shot 1 · Physical response', 'detail_effects', 'Shot 1 Physical response'],
    ['Shot 1 · Continuity', 'detail_continuity', 'Shot 1 Continuity'],
    ['Shot 1 · Gaze', 'detail_acting', 'Shot 1 Gaze'],
  ]) {
    const p = findPill('non_camera_field_camera_leak', needle);
    assert.ok(p, `Expected pill for ${needle}`);
    p.click();
    assert.equal(h.panel.section, expectedTab);
    assert.equal(h.panel.advanced, true, 'Local UI pin should show advanced tabs');
    assert.equal(h.advancedSwitch().getAttribute('aria-checked'), 'false', 'Advanced switch must remain OFF during preview');
    assert.match(h.advancedSwitch().textContent, /Preview \(off\)/, 'Advanced switch must indicate Preview (off)');
    assert.ok(buttonNamed(h.panel.root, 'Enable Advanced'), 'Preview notice must offer Enable Advanced');
    assert.ok(buttonNamed(h.panel.root, 'Close preview'), 'Preview notice must offer Close preview');
    assert.equal(h.stored().boxes[0].prompt_spec.advanced, false, 'Must NOT mutate prompt_spec.advanced');
    assert.equal(h.history.entries.length, beforeHistory, 'Must NOT add history entry');
    assert.equal(h.undoSteps.length, beforeUndoSteps, 'Must NOT add undo step');
    assert.equal(lastFocused?.getAttribute?.('aria-label'), expectedLabel);
  }

  // 7. Clearing an advanced-only field during preview stays non-mutating for prompt_spec.advanced
  h.input('Shot 1 Gaze', '');
  assert.equal(h.stored().boxes[0].prompt_spec.advanced, false, 'Clearing an advanced-only field must not enable advanced');
  assert.equal(h.advancedSwitch().getAttribute('aria-checked'), 'false');

  // 8. Clicking Close preview clears local pin without mutating prompt_spec.advanced or adding an undo step
  const histBeforeClose = h.history.entries.length;
  const stepsBeforeClose = h.undoSteps.length;
  buttonNamed(h.panel.root, 'Close preview').click();
  assert.equal(h.panel.advanced, false);
  assert.equal(h.stored().boxes[0].prompt_spec.advanced, false);
  assert.equal(h.history.entries.length, histBeforeClose);
  assert.equal(h.undoSteps.length, stepsBeforeClose);

  // 9. Clicking Advanced switch during preview enables prompt_spec.advanced = true in one click
  findPill('non_camera_field_camera_leak', 'Shot 1 · Atmosphere').click();
  assert.equal(h.advancedSwitch().getAttribute('aria-checked'), 'false');
  h.advancedSwitch().click();
  assert.equal(h.stored().boxes[0].prompt_spec.advanced, true);
  assert.equal(h.advancedSwitch().getAttribute('aria-checked'), 'true');
  assert.equal(findAll(h.panel.root, (n) => n.classList?.contains('h3pf-adv-peek') && !n.hidden).length, 0);

  // 10. Writing non-empty text into an advanced-only field during preview auto-enables prompt_spec.advanced
  h.advancedSwitch().click(); // turn OFF
  assert.equal(h.stored().boxes[0].prompt_spec.advanced, false);
  findPill('non_camera_field_camera_leak', 'Shot 1 · Continuity').click();
  assert.equal(h.advancedSwitch().getAttribute('aria-checked'), 'false');
  h.input('Shot 1 Continuity', 'Keep jacket soaked across the cut');
  assert.equal(h.stored().boxes[0].prompt_spec.advanced, true, 'Writing non-empty text into advanced-only field must auto-enable advanced');
  assert.equal(h.advancedSwitch().getAttribute('aria-checked'), 'true');
  assert.match(h.stored().boxes[0].prompt, /Keep jacket soaked across the cut/);
});

test('unbound_subject_ref warnings in summary, style, and shot style route to Subjects & references and focus Add subject / reference', () => {
  const spec = createEmptyPromptSpec({ advanced: false });
  spec.summary = '<Subject 3> crosses the wet courtyard.';
  spec.style = 'Painterly portrait of <Subject 4> in dusk light.';
  spec.shots[0].style = 'High-contrast silhouette of <Subject 5>';
  const h = makeEditorHarness({
    boxes: [{ id: 'a', frames: 120, exact: true, seed: 1, cut: true, prompt: '', prompt_spec: spec }],
  });

  let lastFocused = null;
  const origRender = h.panel.render.bind(h.panel);
  h.panel.render = () => {
    origRender();
    for (const ctrl of [...h.panel.controls.values(), ...h.panel.controlsByPath.values()]) {
      if (ctrl && !ctrl._focusSpyInstalled) {
        ctrl._focusSpyInstalled = true;
        const origFocus = ctrl.focus?.bind(ctrl);
        ctrl.focus = (...args) => { lastFocused = ctrl; return origFocus?.(...args); };
      }
    }
  };
  h.panel.render();

  for (const [needle, subj] of [
    ['Summary', '<Subject 3>'],
    ['Clip style', '<Subject 4>'],
    ['Shot 1 · Style', '<Subject 5>'],
  ]) {
    h.openTab('Shots');
    lastFocused = null;
    const pill = findAll(h.panel.root, (n) => n.classList?.contains('h3pf-warn-pill') && n.dataset?.code === 'unbound_subject_ref' && n.textContent.includes(needle) && n.textContent.includes(subj))[0];
    assert.ok(pill, `Expected unbound_subject_ref pill for ${needle} / ${subj}`);
    pill.click();
    assert.equal(h.panel.section, 'subject_definitions', `unbound_subject_ref in ${needle} must open Subjects & references`);
    assert.equal(lastFocused?.textContent, 'Add subject / reference', `unbound_subject_ref in ${needle} must focus Add subject / reference`);
  }
});

test('Pre-existing structured dialogue rows stay editable when video.dialogue is unset and zero recording cues exist', () => {
  const spec = createEmptyPromptSpec({ advanced: false });
  spec.shots[0].action_chain.primary_action = 'She leans over the railing.';
  spec.shots[0].dialogue = [
    { speakers: ['S1'], identity: '<Subject 1>', language: 'English', text: 'Stay back in 35mm film grain.', delivery: 'Quietly', voiceover: false, singing: false, from_previous: false, to_next: false, cutoff: false },
    { speakers: ['S2'], identity: '', language: 'English', text: 'Too late.', delivery: '', voiceover: false, singing: false, from_previous: false, to_next: false, cutoff: false },
  ];
  const h = makeEditorHarness({
    boxes: [{ id: 'a', frames: 120, exact: true, seed: 1, cut: true, prompt: '', prompt_spec: spec }],
  });
  h.openTab('Shots');

  // Pre-existing dialogue rows must not be trapped inside a disabled fieldset
  const fieldsets = findAll(h.panel.root, (n) => n.tagName === 'FIELDSET' && n.classList?.contains('h3pf-dlg-row'));
  assert.equal(fieldsets.length, 2);
  assert.equal(fieldsets[0].disabled, false, 'Pre-existing dialogue fieldset must be enabled when zero cues exist');
  assert.equal(fieldsets[1].disabled, false);
  const removeBtns = findAll(h.panel.root, (n) => n.getAttribute?.('aria-label') === 'Remove dialogue');
  assert.equal(removeBtns.length, 2);
  assert.equal(removeBtns[0].disabled, false, 'Remove dialogue button must be enabled when zero cues exist');

  // Warning jump focuses the enabled dialogue words input
  let focusedEl = null;
  const origRender = h.panel.render.bind(h.panel);
  h.panel.render = () => {
    origRender();
    for (const ctrl of h.panel.controlsByPath.values()) {
      if (ctrl && !ctrl._focusSpyInstalled) {
        ctrl._focusSpyInstalled = true;
        const origFocus = ctrl.focus?.bind(ctrl);
        ctrl.focus = (...args) => { focusedEl = ctrl; return origFocus?.(...args); };
      }
    }
  };
  h.panel.render();
  const fxPill = findAll(h.panel.root, (n) => n.classList?.contains('h3pf-warn-pill') && n.dataset?.code === 'unsolicited_screen_fx')[0];
  assert.ok(fxPill);
  fxPill.click();
  assert.equal(focusedEl?.getAttribute?.('aria-label'), 'Shot 1 dialogue 1 words');

  // Editing an existing row auto-promotes video.dialogue to 'manual'
  assert.notEqual(h.stored().boxes[0].dialogue, 'manual');
  h.input('Shot 1 dialogue 1 words', 'Stay back.');
  assert.equal(h.stored().boxes[0].dialogue, 'manual', 'Editing pre-existing dialogue must auto-promote video.dialogue to manual');
  assert.equal(h.stored().boxes[0].prompt_spec.shots[0].dialogue[0].text, 'Stay back.');

  // Removing an existing row when video.dialogue is unset also auto-promotes video.dialogue to 'manual'
  const hDel = makeEditorHarness({
    boxes: [{ id: 'a', frames: 120, exact: true, seed: 1, cut: true, prompt: '', prompt_spec: structuredClone(spec) }],
  });
  hDel.openTab('Shots');
  assert.notEqual(hDel.stored().boxes[0].dialogue, 'manual');
  findAll(hDel.panel.root, (n) => n.getAttribute?.('aria-label') === 'Remove dialogue')[1].click();
  assert.equal(hDel.stored().boxes[0].dialogue, 'manual', 'Removing pre-existing dialogue must auto-promote video.dialogue to manual');
  assert.equal(hDel.stored().boxes[0].prompt_spec.shots[0].dialogue.length, 1);
});

test('Structured Shots tab omits recording-cues banner when no cues exist and switches to manual dialogue in one click', () => {
  // Case 1: Zero timeline dialogue cues -> no banner, direct Add dialogue button
  const spec = createEmptyPromptSpec({ advanced: false });
  spec.shots[0].action_chain.primary_action = 'She opens the door.';
  const h = makeEditorHarness({
    boxes: [{ id: 'a', frames: 120, exact: true, seed: 1, cut: true, prompt: '', prompt_spec: spec }],
    hasTextAi: false, // exercises pooled _specShotsTab path as well
  });
  h.openTab('Shots');
  assert.doesNotMatch(h.panel.root.textContent, /recording cues/i, 'Banner must stay hidden when no dialogue cues exist');
  assert.equal(findAll(h.panel.root, (n) => n.tagName === 'BUTTON' && n.textContent === 'Use typed dialogue').length, 0);
  const addDlgBtn = buttonNamed(h.panel.root, 'Add dialogue');
  assert.ok(addDlgBtn, 'Add dialogue must be rendered directly when no cues exist');

  // One click switches video.dialogue to manual and opens a draft dialogue row ready for typing
  addDlgBtn.click();
  assert.equal(h.stored().boxes[0].dialogue, 'manual');
  assert.ok(h.field('Shot 1 dialogue 1 words'), 'Draft dialogue words input must open in one click');
  h.input('Shot 1 dialogue 1 words', 'Good evening.');
  assert.equal(h.stored().boxes[0].prompt_spec.shots[0].dialogue.length, 1);
  assert.equal(h.stored().boxes[0].prompt_spec.shots[0].dialogue[0].text, 'Good evening.');

  // Case 2: Timeline has recording cues -> banner appears and Add dialogue is gated behind Use typed dialogue
  const hCues = makeEditorHarness({
    boxes: [{ id: 'a', frames: 120, exact: true, seed: 1, cut: true, prompt: '', prompt_spec: spec }],
    hasTextAi: false,
  });
  hCues.editor.state.dialogue = { cues: [{ id: 'cue-1', start: 0, end: 24, text: 'Hello from audio' }] };
  hCues.panel.render();
  hCues.openTab('Shots');
  assert.match(hCues.panel.root.textContent, /recording cues/i, 'Banner must appear when timeline has dialogue cues');
  assert.ok(buttonNamed(hCues.panel.root, 'Use typed dialogue'));
  assert.equal(findAll(hCues.panel.root, (n) => n.tagName === 'BUTTON' && n.textContent === 'Add dialogue').length, 0, 'Add dialogue must stay hidden until Use typed dialogue is clicked');
  buttonNamed(hCues.panel.root, 'Use typed dialogue').click();
  assert.equal(hCues.stored().boxes[0].dialogue, 'manual');
  assert.ok(buttonNamed(hCues.panel.root, 'Add dialogue'));
});

test('Structured clip switching pools DOM across AI assist, manual dialogue, and all structured tabs without _resetPanel and mutates active clip with undo/redo', async () => {
  const makeClipSpec = (n, { withWarning = false } = {}) => {
    const spec = createEmptyPromptSpec({ advanced: true });
    spec.style = `Neon noir ${n}`;
    spec.summary = `Summary for clip ${n}`;
    spec.shots[0].subject_state.summary = `Hero stands in alley ${n}`;
    spec.shots[0].action_chain.primary_action = withWarning
      ? `Hero sprints in 35mm film grain ${n}`
      : `Hero walks down alley ${n}`;
    spec.shots[0].dialogue = [{
      speakers: ['S1'],
      identity: 'Hero',
      language: 'English',
      text: `Line for clip ${n}`,
      delivery: 'Quietly',
      voiceover: false,
      singing: false,
      from_previous: false,
      to_next: false,
      cutoff: false,
    }];
    return spec;
  };

  const h = makeEditorHarness({
    boxes: [
      { id: 'c1', frames: 96, exact: true, seed: 1, cut: true, dialogue: 'manual', prompt: '', prompt_spec: makeClipSpec(1) },
      { id: 'c2', frames: 96, exact: true, seed: 2, cut: true, dialogue: 'manual', prompt: '', prompt_spec: makeClipSpec(2, { withWarning: true }) },
      { id: 'c3', frames: 96, exact: true, seed: 3, cut: true, dialogue: 'manual', prompt: '', prompt_spec: makeClipSpec(3) },
    ],
    hasTextAi: true,
  });
  h.openTab('Shots');

  // Capture initial pooled DOM references on Clip 1
  const mainActionEl = h.field('Shot 1 Main Action');
  const dlgFieldset = findAll(h.panel.root, (n) => n.tagName === 'FIELDSET' && n.classList?.contains('h3pf-dlg-row'))[0];
  const dlgWordsEl = h.field('Shot 1 dialogue 1 words');
  const dlgVoChk = findAll(h.panel.root, (n) => n.tagName === 'INPUT' && n.type === 'checkbox' && n.getAttribute?.('aria-label') === 'Shot 1 dialogue 1 Off-screen voiceover')[0];
  const aiTriggerBtn = findAll(h.panel.root, (n) => n.getAttribute?.('aria-label') === 'Enhance Shot 1 Main Action with AI')[0];
  const blockTriggerBtn = findAll(h.panel.root, (n) => n.getAttribute?.('aria-label') === 'Enhance Shot 1 block with AI')[0];
  assert.ok(mainActionEl && dlgFieldset && dlgWordsEl && dlgVoChk && aiTriggerBtn && blockTriggerBtn);

  // Spy on _resetPanel to guarantee zero panel rebuilds when switching clips on the same structured tab
  let resetCalls = 0;
  const origReset = h.panel._resetPanel.bind(h.panel);
  h.panel._resetPanel = (...args) => { resetCalls++; return origReset(...args); };

  // Switch from Clip 1 -> Clip 2 -> Clip 3 -> Clip 2 on Shots tab (AI assist + manual dialogue active)
  for (const idx of [1, 2, 1]) {
    h.editor.selected = idx;
    h.panel.render();
  }
  assert.equal(resetCalls, 0, 'Switching clips with AI assist and dialogue must not call _resetPanel()');
  assert.equal(h.field('Shot 1 Main Action'), mainActionEl, 'Main Action textarea must be reused from pool');
  assert.equal(findAll(h.panel.root, (n) => n.tagName === 'FIELDSET' && n.classList?.contains('h3pf-dlg-row'))[0], dlgFieldset, 'Dialogue fieldset must be reused from pool');
  assert.equal(h.field('Shot 1 dialogue 1 words'), dlgWordsEl, 'Dialogue words textarea must be reused from pool');
  assert.equal(findAll(h.panel.root, (n) => n.tagName === 'INPUT' && n.type === 'checkbox' && n.getAttribute?.('aria-label') === 'Shot 1 dialogue 1 Off-screen voiceover')[0], dlgVoChk, 'Dialogue checkbox must be reused from pool');
  assert.equal(findAll(h.panel.root, (n) => n.getAttribute?.('aria-label') === 'Enhance Shot 1 Main Action with AI')[0], aiTriggerBtn, 'Field AI trigger button must be reused in place');
  assert.equal(findAll(h.panel.root, (n) => n.getAttribute?.('aria-label') === 'Enhance Shot 1 block with AI')[0], blockTriggerBtn, 'Block AI trigger button must be reused in place');
  assert.equal(dlgWordsEl.value, 'Line for clip 2');

  // Verify memoized lint updates warning pills on clip switch and invalidates on _commitSpec
  assert.ok(findAll(h.panel.root, (n) => n.classList?.contains('h3pf-warn-pill') && n.dataset?.code === 'unsolicited_screen_fx').length > 0, 'Clip 2 warning pill must be shown');
  h.input('Shot 1 Main Action', 'Hero walks cleanly down alley 2');
  assert.equal(h.stored().boxes[1].prompt_spec.shots[0].action_chain.primary_action, 'Hero walks cleanly down alley 2');
  assert.equal(h.stored().boxes[0].prompt_spec.shots[0].action_chain.primary_action, 'Hero walks down alley 1', 'Clip 1 must remain untouched');
  assert.equal(findAll(h.panel.root, (n) => n.classList?.contains('h3pf-warn-pill') && n.dataset?.code === 'unsolicited_screen_fx').length, 0, 'Warning pill must clear after _commitSpec invalidates lint cache');

  // Edit pooled dialogue words and toggle pooled checkbox on Clip 2 -> verify mutation & undo/redo
  h.input('Shot 1 dialogue 1 words', 'Updated line on clip 2');
  assert.equal(h.stored().boxes[1].prompt_spec.shots[0].dialogue[0].text, 'Updated line on clip 2');
  assert.equal(h.stored().boxes[0].prompt_spec.shots[0].dialogue[0].text, 'Line for clip 1');

  const prevHistoryLen = h.history.entries.length;
  dlgVoChk.checked = true;
  dlgVoChk.fire('change');
  assert.equal(h.stored().boxes[1].prompt_spec.shots[0].dialogue[0].voiceover, true, 'Pooled checkbox must mutate Clip 2');
  assert.equal(h.stored().boxes[0].prompt_spec.shots[0].dialogue[0].voiceover, false, 'Clip 1 checkbox state must remain untouched');
  assert.ok(h.history.entries.length > prevHistoryLen, 'Pooled checkbox toggle must record history entry');

  const undone = h.history.jump(h.history.index - 1);
  assert.equal(undone.timeline.boxes[1].prompt_spec.shots[0].dialogue[0].voiceover, false, 'Undo must revert Clip 2 dialogue checkbox');
  const redone = h.history.jump(h.history.index + 1);
  assert.equal(redone.timeline.boxes[1].prompt_spec.shots[0].dialogue[0].voiceover, true, 'Redo must reapply Clip 2 dialogue checkbox');

  // Click pooled AI assist button on Clip 2 -> verify AI suggestion applies to Clip 2, not Clip 1
  const beforeAi = h.assistCalls.length;
  aiTriggerBtn.click();
  buttonNamed(h.panel.root, 'Enhance').click();
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(h.assistCalls.length, beforeAi + 1);
  buttonNamed(h.panel.root, 'Accept').click();
  assert.equal(h.stored().boxes[1].prompt_spec.shots[0].action_chain.primary_action, 'Drives three urgent strides down the slick alley.');
  assert.equal(h.stored().boxes[0].prompt_spec.shots[0].action_chain.primary_action, 'Hero walks down alley 1');

  // Verify pooling across non-Shots structured tabs (Summary and Camera)
  h.openTab('Summary');
  const summaryEl = h.panel.controls.get('Summary');
  resetCalls = 0;
  h.editor.selected = 2;
  h.panel.render();
  assert.equal(resetCalls, 0, 'Switching clips on Summary tab must not call _resetPanel()');
  assert.equal(h.panel.controls.get('Summary'), summaryEl, 'Summary textarea must be reused from pool');
  assert.equal(summaryEl.value, 'Summary for clip 3');

  h.openTab('Camera');
  const shotSizeEl = h.field('Shot 1 Shot size');
  resetCalls = 0;
  h.editor.selected = 0;
  h.panel.render();
  assert.equal(resetCalls, 0, 'Switching clips on Camera detail tab must not call _resetPanel()');
  assert.equal(h.field('Shot 1 Shot size'), shotSizeEl, 'Camera detail input must be reused from pool');
});

