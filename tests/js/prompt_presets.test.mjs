import test from 'node:test';
import assert from 'node:assert/strict';

import {installDom} from '../web/fake_dom.mjs';
import {
  BUILTIN_PROMPT_PRESETS,
  applyPresetToLegacyPrompt,
  applyPresetToSpec,
  extractPresetFieldsFromClip,
  fetchPromptPresets,
  filterPresets,
  presetFieldBadges,
} from '../../web/h3c_prompt_presets.mjs';
import {PromptPresetsBar} from '../../web/h3c_prompt_presets_bar.mjs';
import {compilePromptSpec, createEmptyPromptSpec, lintPromptSpec} from '../../web/h3c_prompt_spec.mjs';
import {PromptFormPanel} from '../../web/h3c_prompt_form.mjs';
import {TimelineEditor} from '../../web/h3c_timeline_editor.mjs';

function installEditorDom() {
  installDom();
  const elementProto = Object.getPrototypeOf(document.createElement('div'));
  elementProto.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 346, bottom: 100, width: 346, height: 100});
  if (!('validity' in elementProto)) Object.defineProperty(elementProto, 'validity', {get: () => ({valid: true})});
  elementProto.querySelectorAll ??= () => [];
  elementProto.querySelector ??= () => null;
  elementProto.setCustomValidity ??= () => {};
  elementProto.focus ??= () => {};
  elementProto.scrollIntoView ??= () => {};
  elementProto.getContext ??= () => new Proxy({}, {get: () => () => {}});
}

function makeStructuredSpec() {
  const spec = createEmptyPromptSpec();
  spec.shots[0].style = '35mm anamorphic film';
  spec.shots[0].subject_state.summary = 'Mara standing by the window';
  spec.shots[0].action_chain.primary_action = 'Mara picks up the letter and opens it.';
  spec.shots[0].dialogue = [{
    speakers: ['S1'],
    identity: 'Mara',
    language: 'English',
    text: 'We should leave before dusk.',
    delivery: 'quietly',
  }];
  spec.shots[0].lighting.lighting = 'Warm golden hour key';
  spec.shots[0].camera_chain.movement = 'Push in';
  spec.shots[0].camera_chain.speed = 'slow';
  return spec;
}

function makePresetFetch(db = []) {
  return async (url, init = {}) => {
    const method = (init.method || 'GET').toUpperCase();
    if (method === 'GET' && url.startsWith('/h3c/prompt-presets')) {
      return {ok: true, json: async () => ({ok: true, presets: [...db, ...BUILTIN_PROMPT_PRESETS]})};
    }
    if (method === 'POST' && url === '/h3c/prompt-presets') {
      const body = JSON.parse(init.body);
      const created = {id: `preset_${db.length + 1}`, builtin: false, ...body};
      db.unshift(created);
      return {ok: true, json: async () => ({ok: true, preset: created})};
    }
    if (method === 'DELETE' && url.startsWith('/h3c/prompt-presets/')) {
      const id = decodeURIComponent(url.slice('/h3c/prompt-presets/'.length));
      const idx = db.findIndex(p => p.id === id);
      if (idx >= 0) db.splice(idx, 1);
      return {ok: true, json: async () => ({ok: true, deleted: true, id})};
    }
    return {ok: false, json: async () => ({ok: false, error: 'Not found'})};
  };
}

function makeTimelineHost(initialDoc, {presetFetch = null} = {}) {
  let raw = JSON.stringify(initialDoc);
  const snapshots = [raw];
  return {
    snapshots,
    read: () => raw,
    write: (value) => { raw = value; },
    context: () => 39,
    settings: () => ({width: 512, height: 512, context_frames: 39}),
    connected: () => ({images: [], audios: [], videos: [], video_audios: []}),
    viewUrl: () => '',
    watch: () => ({running: false}),
    runningBox: () => null,
    title: () => 'Presets Test',
    sequenceName: () => 'presets-test',
    titleOf: (id) => id,
    story: () => null,
    hasVideo: () => false,
    changed: () => {},
    promptPresetFetch: presetFetch,
    undoStep: () => {
      if (snapshots[snapshots.length - 1] !== raw) snapshots.push(raw);
    },
    undoOnce: () => {
      if (snapshots.length > 1) {
        snapshots.pop();
        raw = snapshots[snapshots.length - 1];
      }
      return raw;
    },
  };
}

test('applyPresetToSpec merges only preset fields and preserves subject_state, action_chain, and dialogue', () => {
  const spec = makeStructuredSpec();
  const preset = {
    id: 'ws_1',
    title: 'Neon Night',
    fields: {
      style: 'Vintage film (stylized FX)',
      lighting: {lighting: 'Side light', atmosphere: 'Light nocturnal mist'},
      camera_chain: {movement: 'Orbit', speed: 'slow'},
    },
  };
  const updated = applyPresetToSpec(spec, preset);
  assert.equal(updated.shots[0].style, 'Vintage film (stylized FX)');
  assert.equal(updated.shots[0].lighting.lighting, 'Side light');
  assert.equal(updated.shots[0].lighting.atmosphere, 'Light nocturnal mist');
  assert.equal(updated.shots[0].camera_chain.movement, 'Orbit');
  // Narrative fields untouched
  assert.equal(updated.shots[0].subject_state.summary, 'Mara standing by the window');
  assert.equal(updated.shots[0].action_chain.primary_action, 'Mara picks up the letter and opens it.');
  assert.equal(updated.shots[0].dialogue.length, 1);
  assert.equal(updated.shots[0].dialogue[0].text, 'We should leave before dusk.');
});

test('applyPresetToLegacyPrompt updates only preset cues and preserves narrative, action, and dialogue', () => {
  const raw = [
    'integrated_multimodal_description:',
    '[Shot 1] Mara walks across the dim studio.',
    'Style: Modern digital',
    'Action: Mara picks up the brass lamp.',
    'Lighting: Natural daylight',
    'Dialogue: Mara (S1), calmly, says: <d>[English] Keep the door shut.</d>',
  ].join('\n');
  const preset = {
    id: 'builtin:warm-golden-hour',
    title: 'Warm Golden Hour',
    fields: {
      style: '35mm anamorphic film',
      lighting: {lighting: 'Warm golden hour key'},
      camera_chain: {movement: 'Push in'},
    },
  };
  const next = applyPresetToLegacyPrompt(raw, preset);
  assert.match(next, /Style: 35mm anamorphic film/);
  assert.match(next, /Lighting: Warm golden hour key/);
  assert.match(next, /Camera movement: Push in/);
  assert.match(next, /Mara walks across the dim studio\./);
  assert.match(next, /Action: Mara picks up the brass lamp\./);
  assert.match(next, /Keep the door shut\./);
});

test('extractPresetFieldsFromClip extracts look fields and presetFieldBadges summarizes them', () => {
  const spec = makeStructuredSpec();
  const fields = extractPresetFieldsFromClip({prompt_spec: spec, prompt: compilePromptSpec(spec)});
  assert.equal(fields.style, '35mm anamorphic film');
  assert.equal(fields.lighting.lighting, 'Warm golden hour key');
  assert.equal(fields.camera_chain.movement, 'Push in');
  assert.equal(presetFieldBadges(fields), 'Style + Lighting + Camera');
  assert.equal(fields.action_chain, undefined);
  assert.equal(fields.dialogue, undefined);
});

test('filterPresets supports scope and search queries', () => {
  const all = [
    {id: 'ws_1', title: 'Desert Glow', category: 'look', description: 'Warm sand', builtin: false, fields: {style: '35mm'}},
    ...BUILTIN_PROMPT_PRESETS,
  ];
  assert.equal(filterPresets(all, {scope: 'workspace'}).length, 1);
  assert.equal(filterPresets(all, {scope: 'builtin'}).length, BUILTIN_PROMPT_PRESETS.length);
  assert.equal(filterPresets(all, {q: 'desert'}).length, 1);
  assert.equal(filterPresets(all, {q: 'golden'}).some(p => p.id === 'builtin:warm-golden-hour'), true);
});

test('PromptPresetsBar saves, persists across reload, applies with single undo, deletes, and respects readOnly', async () => {
  installDom();
  const db = [];
  const mockFetch = makePresetFetch(db);

  const clip1Spec = makeStructuredSpec();
  const clip1 = {id: 'b1', frames: 90, prompt_spec: clip1Spec, prompt: compilePromptSpec(clip1Spec)};
  const clip2Spec = createEmptyPromptSpec();
  clip2Spec.shots[0].action_chain.primary_action = 'Elena walks into the rain.';
  clip2Spec.shots[0].dialogue = [{speakers: ['S2'], identity: 'Elena', language: 'English', text: 'Wait for me.', delivery: ''}];
  const clip2 = {id: 'b2', frames: 90, prompt_spec: clip2Spec, prompt: compilePromptSpec(clip2Spec)};

  let activeVideo = clip1;
  const undoHistory = [];
  const snapshot = () => JSON.stringify(activeVideo.prompt_spec);
  let undoSteps = 0;
  const editor = {
    readOnly: [],
    selected: 0,
    state: {prompt: '', boxes: [clip1, clip2]},
    video: () => activeVideo,
    tags: () => [],
    pickedInfo: () => ({tags: []}),
    host: {
      promptPresetFetch: mockFetch,
      context: () => 39,
      undoStep: () => { undoSteps++; },
    },
    applyPromptSpec: (nextSpec, {structural = false} = {}) => {
      if (structural) undoHistory.push(snapshot());
      activeVideo.prompt_spec = nextSpec;
      activeVideo.prompt = compilePromptSpec(nextSpec);
      return true;
    },
    commit: () => {},
    typed: () => {},
  };

  const barCtrl = new PromptPresetsBar(editor);
  barCtrl.render();
  const bar = barCtrl.els;

  // Save preset from Clip 1
  bar.saveBtn.click();
  assert.equal(bar.popover.hidden, false);
  assert.equal(bar.saveForm.hidden, false);
  bar.titleInput.value = 'My Golden Look';
  const saved = await barCtrl.savePreset();
  assert.equal(saved, true);
  assert.equal(db.length, 1);
  assert.equal(db[0].title, 'My Golden Look');

  // Simulate reload: fresh PromptPresetsBar instance on Clip 2
  activeVideo = clip2;
  editor.selected = 1;
  const reloaded = new PromptPresetsBar(editor);
  reloaded.render();
  await reloaded.refresh({force: true});
  const found = reloaded._presets.find(p => p.title === 'My Golden Look');
  assert.ok(found, 'Saved preset should persist after reload');

  // Apply preset to Clip 2 -> single undoable edit, narrative & dialogue preserved
  const beforeSnapshot = snapshot();
  const applied = reloaded.applyPreset(found);
  assert.equal(applied, true);
  assert.equal(clip2.prompt_spec.shots[0].style, '35mm anamorphic film');
  assert.equal(clip2.prompt_spec.shots[0].lighting.lighting, 'Warm golden hour key');
  assert.equal(clip2.prompt_spec.shots[0].action_chain.primary_action, 'Elena walks into the rain.');
  assert.equal(clip2.prompt_spec.shots[0].dialogue[0].text, 'Wait for me.');
  assert.equal(undoHistory.length, 1);
  // Simulate single Undo click
  clip2.prompt_spec = JSON.parse(undoHistory.pop());
  assert.equal(JSON.stringify(clip2.prompt_spec), beforeSnapshot);

  // Read-only timeline: can browse/open popover, but Save/Apply/Delete are disabled
  editor.readOnly = ['future-feature-1'];
  reloaded.render();
  reloaded.open('browse');
  assert.equal(reloaded.els.popover.hidden, false);
  assert.equal(reloaded.els.saveBtn.disabled, true);
  assert.equal(reloaded.applyPreset(found), false);

  // Unlock and delete workspace preset
  editor.readOnly = [];
  reloaded.render();
  const deleted = await reloaded.deletePreset(found);
  assert.equal(deleted, true);
  assert.equal(db.length, 0);
});

test('applyPresetToSpec resets stale camera motion, framing_id, and clip-level style cleanly without lint clashes', () => {
  const spec = makeStructuredSpec();
  spec.style = 'Live-action';
  spec.shots[0].style = 'Live-action';
  spec.shots[0].composition.framing_id = 'framing-wide';
  spec.shots[0].camera_chain.movement_id = 'move-orbit-360';
  spec.shots[0].camera_chain.variant_id = 'orbit-cw';
  spec.shots[0].camera_chain.movement = 'Orbit';
  spec.shots[0].camera_chain.direction = 'clockwise';
  spec.shots[0].camera_chain.speed = 'fast';
  spec.shots[0].camera_chain.amplitude = 'large';
  spec.shots[0].camera_chain.secondary_movement_id = 'move-push-pull';
  spec.shots[0].camera_chain.secondary_movement = 'Pull out';

  const lockedDialogue = BUILTIN_PROMPT_PRESETS.find(p => p.id === 'builtin:locked-dialogue-frame');
  const afterLocked = applyPresetToSpec(spec, lockedDialogue);
  assert.equal(afterLocked.shots[0].camera_chain.movement, 'Static');
  assert.equal(afterLocked.shots[0].camera_chain.variant_id, '');
  assert.equal(afterLocked.shots[0].camera_chain.direction, '');
  assert.equal(afterLocked.shots[0].camera_chain.speed, '');
  assert.equal(afterLocked.shots[0].camera_chain.amplitude, '');
  assert.equal(afterLocked.shots[0].camera_chain.secondary_movement, '');
  assert.equal(afterLocked.shots[0].composition.framing_id, '');
  assert.deepEqual(lintPromptSpec(afterLocked), []);

  const goldenHour = BUILTIN_PROMPT_PRESETS.find(p => p.id === 'builtin:warm-golden-hour');
  const afterGolden = applyPresetToSpec(spec, goldenHour);
  assert.equal(afterGolden.shots[0].camera_chain.movement, 'Push in');
  assert.equal(afterGolden.shots[0].camera_chain.secondary_movement, '');
  assert.equal(afterGolden.style, goldenHour.fields.style);
  assert.equal(afterGolden.shots[0].style, goldenHour.fields.style);
  assert.deepEqual(lintPromptSpec(afterGolden), []);
});

test('fetchPromptPresets handles non-JSON error responses gracefully', async () => {
  const badFetch = async () => ({
    ok: false,
    json: async () => { throw new SyntaxError('Unexpected token <'); },
  });
  await assert.rejects(
    () => fetchPromptPresets(badFetch),
    /Could not load prompt presets\./,
  );
});

test('PromptPresetsBar preserves list DOM on unchanged render, closes popover on clip switch, and refreshes on browse open', async () => {
  installDom();
  let fetchCount = 0;
  const db = [];
  const mockFetch = async () => {
    fetchCount++;
    return {ok: true, json: async () => ({ok: true, presets: [...db, ...BUILTIN_PROMPT_PRESETS]})};
  };
  const clip1Spec = makeStructuredSpec();
  const clip1 = {id: 'b1', frames: 90, prompt_spec: clip1Spec, prompt: compilePromptSpec(clip1Spec)};
  const clip2Spec = makeStructuredSpec();
  const clip2 = {id: 'b2', frames: 90, prompt_spec: clip2Spec, prompt: compilePromptSpec(clip2Spec)};
  let activeVideo = clip1;
  const editor = {
    readOnly: [],
    selected: 0,
    state: {prompt: '', boxes: [clip1, clip2]},
    video: () => activeVideo,
    tags: () => [],
    pickedInfo: () => ({tags: []}),
    host: {promptPresetFetch: mockFetch, context: () => 39, undoStep: () => {}},
    applyPromptSpec: (nextSpec) => {
      activeVideo.prompt_spec = nextSpec;
      activeVideo.prompt = compilePromptSpec(nextSpec);
      return true;
    },
    commit: () => {},
    typed: () => {},
  };

  const barCtrl = new PromptPresetsBar(editor);
  barCtrl.render();
  barCtrl.open('browse');
  await new Promise(r => setTimeout(r, 0));
  assert.equal(fetchCount, 1);
  const firstRowBefore = barCtrl.els.listEl.childNodes[0];

  // Re-rendering without list changes must not rebuild listEl rows
  barCtrl.render();
  assert.equal(barCtrl.els.listEl.childNodes[0], firstRowBefore);

  // Applying a preset sets _lastPresetTitle, switching clips clears it and closes popover
  barCtrl.applyPreset(BUILTIN_PROMPT_PRESETS[0]);
  assert.equal(barCtrl._lastPresetTitle, BUILTIN_PROMPT_PRESETS[0].title);
  barCtrl.open('browse');
  await new Promise(r => setTimeout(r, 0));
  assert.equal(fetchCount, 2, 'Opening browse mode should re-fetch presets');

  activeVideo = clip2;
  barCtrl.render();
  assert.equal(barCtrl._open, false);
  assert.equal(barCtrl._lastPresetTitle, '');
  assert.equal(barCtrl.els.popover.hidden, true);
});

test('PromptPresetsBar applies updated preset fields when title and badges are unchanged and unbinds outside-click listener on apply', async () => {
  installDom();
  let removedOutsideClick = 0;
  const origAdd = globalThis.document.addEventListener;
  const origRemove = globalThis.document.removeEventListener;
  globalThis.document.addEventListener = () => {};
  globalThis.document.removeEventListener = (type) => {
    if (type === 'pointerdown') removedOutsideClick++;
  };
  try {
    const db = [
      {
        id: 'preset-ws-1',
        title: 'Studio Look',
        description: 'House look',
        category: 'look',
        builtin: false,
        updated: 100,
        fields: {
          style: 'Initial 35mm look',
          lighting: {lighting: 'Warm amber key'},
        },
      },
    ];
    const mockFetch = async () => ({
      ok: true,
      json: async () => ({
        ok: true,
        presets: db.map(p => structuredClone(p)),
      }),
    });
    const spec = makeStructuredSpec();
    const clip = {id: 'b1', frames: 90, prompt_spec: spec, prompt: compilePromptSpec(spec)};
    const editor = {
      readOnly: [],
      selected: 0,
      state: {prompt: '', boxes: [clip]},
      video: () => clip,
      tags: () => [],
      pickedInfo: () => ({tags: []}),
      host: {promptPresetFetch: mockFetch, context: () => 39, undoStep: () => {}},
      applyPromptSpec: (nextSpec) => {
        clip.prompt_spec = nextSpec;
        clip.prompt = compilePromptSpec(nextSpec);
        return true;
      },
      commit: () => {},
      typed: () => {},
    };

    const barCtrl = new PromptPresetsBar(editor);
    barCtrl.render();
    barCtrl.open('browse');
    await new Promise(r => setTimeout(r, 0));

    // Click Apply on initial version -> applies initial fields and unbinds outside-click listener
    const findApplyBtn = () => {
      const row = barCtrl.els.listEl.childNodes.find(r => r.dataset?.presetId === 'preset-ws-1');
      assert.ok(row, 'Workspace preset row should be rendered');
      const actions = row.childNodes[1];
      return actions.childNodes[0];
    };
    findApplyBtn().click();
    assert.equal(clip.prompt_spec.shots[0].style, 'Initial 35mm look');
    assert.equal(clip.prompt_spec.shots[0].lighting.lighting, 'Warm amber key');
    assert.equal(barCtrl._outsideHandler, null, 'applyPreset should clear outside-click listener');
    assert.equal(removedOutsideClick, 1, 'applyPreset should unbind pointerdown listener');

    // Backend/MCP edits preset fields without changing title, description, or badge groups
    db[0].fields = {
      style: 'Updated 65mm tungsten look',
      lighting: {lighting: 'Cool cyan rim'},
    };
    db[0].updated = 200;

    barCtrl.open('browse');
    await new Promise(r => setTimeout(r, 0));
    findApplyBtn().click();
    assert.equal(clip.prompt_spec.shots[0].style, 'Updated 65mm tungsten look');
    assert.equal(clip.prompt_spec.shots[0].lighting.lighting, 'Cool cyan rim');
    assert.equal(barCtrl._outsideHandler, null);
    assert.equal(removedOutsideClick, 2);
  } finally {
    globalThis.document.addEventListener = origAdd;
    globalThis.document.removeEventListener = origRemove;
  }
});

test('PromptPresetsBar Escape handler closes open popover from root and ignores Escape when closed', () => {
  installDom();
  const spec = makeStructuredSpec();
  const clip = {id: 'b1', frames: 90, prompt_spec: spec, prompt: compilePromptSpec(spec)};
  const editor = {
    readOnly: [],
    selected: 0,
    state: {prompt: '', boxes: [clip]},
    video: () => clip,
    tags: () => [],
    pickedInfo: () => ({tags: []}),
    host: {promptPresetFetch: null, context: () => 39, undoStep: () => {}},
    applyPromptSpec: () => true,
    commit: () => {},
    typed: () => {},
  };

  const barCtrl = new PromptPresetsBar(editor);
  barCtrl.render();
  const bar = barCtrl.els;

  // When closed, Escape on root should not be intercepted
  let stopped = 0;
  let prevented = 0;
  const closedEvt = {key: 'Escape', preventDefault: () => { prevented++; }, stopPropagation: () => { stopped++; }};
  for (const fn of bar.root.listeners.get('keydown') ?? []) fn(closedEvt);
  assert.equal(stopped, 0);
  assert.equal(prevented, 0);

  // When open, Escape on root closes popover, stops propagation, and focuses trigger
  let triggerFocused = 0;
  bar.trigger.focus = () => { triggerFocused++; };
  barCtrl.open('browse');
  assert.equal(barCtrl._open, true);
  const openEvt = {key: 'Escape', preventDefault: () => { prevented++; }, stopPropagation: () => { stopped++; }};
  for (const fn of bar.root.listeners.get('keydown') ?? []) fn(openEvt);
  assert.equal(barCtrl._open, false);
  assert.equal(bar.popover.hidden, true);
  assert.equal(stopped, 1);
  assert.equal(prevented, 1);
  assert.equal(triggerFocused, 1);
});

test('TimelineEditor mounts one shared presets bar above both prompt modes, applies & undoes on raw-text clips, and never duplicates', async () => {
  installEditorDom();
  const db = [];
  const rawPrompt = [
    'integrated_multimodal_description:',
    '[Shot 1] Mara walks across the dim studio and lights the brass lamp.',
    'Action: Mara strikes a match and lights the brass lamp.',
    'Dialogue: Mara (S1), quietly, says: <d>[English] We are safe here.</d>',
  ].join('\n');
  const host = makeTimelineHost({
    version: 1,
    prompt: '',
    boxes: [
      {id: 'c1', frames: 56, exact: true, seed: 610001, cut: true, prompt: rawPrompt},
    ],
  }, {presetFetch: makePresetFetch(db)});

  const editor = new TimelineEditor(host);
  editor.select(0);

  // Raw-text clip is default rawPrompt mode, structureEl is hidden, presets bar is mounted and visible
  assert.equal(editor.rawPrompt, true);
  assert.equal(editor.structureEl.hidden, true);
  assert.equal(editor.promptPresetsBar.root.hidden, false);

  // Verify DOM placement in tabPanels.prompt: right after promptTabs and before promptRefsEl, structureEl, rawPromptEl
  const children = editor.tabPanels.prompt.childNodes;
  const promptTabsIdx = children.findIndex(n => n.className === 'h3ct-prompt-tabs');
  const presetsIdx = children.indexOf(editor.promptPresetsBar.root);
  const refsIdx = children.indexOf(editor.promptRefsEl);
  const structureIdx = children.indexOf(editor.structureEl);
  const rawIdx = children.indexOf(editor.rawPromptEl);
  assert.ok(promptTabsIdx >= 0, 'promptTabs should be in tabPanels.prompt');
  assert.equal(presetsIdx, promptTabsIdx + 1, 'presets bar should be mounted right after promptTabs');
  assert.ok(presetsIdx < refsIdx && refsIdx < structureIdx && structureIdx < rawIdx);

  // Open presets popover in raw-text mode and apply Warm Golden Hour
  let marksRendered = 0;
  const origMarksRender = editor.promptMarks.render.bind(editor.promptMarks);
  editor.promptMarks.render = () => { marksRendered++; origMarksRender(); };

  editor.promptPresetsBar.els.trigger.click();
  await new Promise(r => setTimeout(r, 0));
  assert.equal(editor.promptPresetsBar.els.popover.hidden, false);

  const goldenRow = editor.promptPresetsBar.els.listEl.childNodes.find(r => r.dataset?.presetId === 'builtin:warm-golden-hour');
  assert.ok(goldenRow, 'Warm Golden Hour preset row should appear in raw-text mode');
  const applyBtn = goldenRow.childNodes[1].childNodes[0];
  applyBtn.click();

  // Stays in raw-text mode, does not create prompt_spec, updates video.prompt and promptEl, refreshes promptMarks
  assert.equal(editor.rawPrompt, true);
  assert.equal(editor.video().prompt_spec, undefined);
  assert.match(editor.video().prompt, /Style: Live-action cinema, warm amber color grade, rich natural texture/);
  assert.match(editor.video().prompt, /Lighting: Warm golden hour key, soft bounced fill, rim highlight/);
  assert.match(editor.video().prompt, /Camera movement: Push in/);
  assert.match(editor.video().prompt, /Mara walks across the dim studio and lights the brass lamp\./);
  assert.match(editor.video().prompt, /Action: Mara strikes a match and lights the brass lamp\./);
  assert.match(editor.video().prompt, /We are safe here\./);
  assert.equal(editor.promptEl.value, editor.video().prompt);
  assert.ok(marksRendered >= 1, 'promptMarks should be refreshed after raw-text preset apply');

  // Single undo restores the exact prior raw prompt text
  assert.equal(host.snapshots.length, 2, 'Applying preset should commit as a single undoable step');
  host.undoOnce();
  editor.load();
  assert.equal(editor.video().prompt, rawPrompt);
  assert.equal(editor.promptEl.value, rawPrompt);

  // Switching to Sections mode mounts PromptFormPanel with NO duplicate presets bar
  editor.sectionsButton.click();
  assert.equal(editor.rawPrompt, false);
  assert.ok(editor.promptForm, 'PromptFormPanel should mount in Sections mode');
  const countPresetsBars = (node) => {
    let n = node?.className === 'h3pf-presets-bar' ? 1 : 0;
    for (const child of node?.childNodes ?? []) n += countPresetsBars(child);
    return n;
  };
  assert.equal(countPresetsBars(editor.tabPanels.prompt), 1, 'Exactly one presets bar in tabPanels.prompt');
  assert.equal(countPresetsBars(editor.promptForm.root), 0, 'PromptFormPanel should not render a nested presets bar');
  assert.equal(editor.tabPanels.prompt.childNodes.indexOf(editor.promptPresetsBar.root), promptTabsIdx + 1);

  // Switching back to Raw text keeps the same single bar in the same position
  editor.rawButton.click();
  assert.equal(editor.rawPrompt, true);
  assert.equal(countPresetsBars(editor.tabPanels.prompt), 1);
  assert.equal(editor.tabPanels.prompt.childNodes.indexOf(editor.promptPresetsBar.root), promptTabsIdx + 1);

  editor.destroy();
});

test('TimelineEditor raw-text Save as preset extracts cues and shows inline status when plain prose has no cues', async () => {
  installEditorDom();
  const db = [];
  const plainClip = {id: 'c1', frames: 56, exact: true, seed: 1, cut: true, prompt: 'Mara walks across the dim studio.'};
  const cuedClip = {
    id: 'c2',
    frames: 56,
    exact: true,
    seed: 2,
    cut: true,
    prompt: [
      'integrated_multimodal_description:',
      '[Shot 1] Mara lights the brass lamp.',
      'Style: 35mm tungsten cinema',
      'Lighting: Warm practical lamp key',
    ].join('\n'),
  };
  const host = makeTimelineHost({version: 1, prompt: '', boxes: [plainClip, cuedClip]}, {presetFetch: makePresetFetch(db)});
  const editor = new TimelineEditor(host);
  editor.select(0);

  // Plain prose raw clip: Save as preset shows clear inline status text
  const bar = editor.promptPresetsBar;
  bar.els.saveBtn.click();
  assert.equal(bar.els.saveForm.hidden, false);
  bar.els.titleInput.value = 'Empty Look';
  const plainSaved = await bar.savePreset();
  assert.equal(plainSaved, false);
  assert.equal(bar.els.saveStatus.hidden, false);
  assert.match(bar.els.saveStatus.textContent, /No extractable Style, Lighting, Camera, or Framing cues/i);
  assert.equal(db.length, 0);

  // Raw clip with look cues: Save as preset extracts cues and adds to Workspace tab immediately
  editor.select(1);
  assert.equal(bar.els.popover.hidden, true, 'Switching clips should close open popover');
  bar.els.saveBtn.click();
  bar.els.titleInput.value = 'Tungsten Practical';
  const cuedSaved = await bar.savePreset();
  assert.equal(cuedSaved, true);
  assert.equal(db.length, 1);
  assert.equal(db[0].fields.style, '35mm tungsten cinema');
  assert.equal(db[0].fields.lighting.lighting, 'Warm practical lamp key');
  // Workspace scope tab lists the newly saved preset immediately
  bar.els.scopeBtns.get('workspace').click();
  assert.ok(bar.els.listEl.childNodes.some(r => r.dataset?.presetId === db[0].id));

  editor.destroy();
});

test('TimelineEditor read-only timeline allows browsing/searching presets while disabling Apply, Save, and Delete', async () => {
  installEditorDom();
  const db = [{
    id: 'ws_ro',
    title: 'House Amber',
    category: 'look',
    description: 'Workspace amber preset',
    builtin: false,
    fields: {style: 'Warm film'},
  }];
  const host = makeTimelineHost({
    version: 1,
    requires: ['unknown-future-feature-99'],
    prompt: '',
    boxes: [{id: 'c1', frames: 56, exact: true, seed: 1, cut: true, prompt: 'Mara enters.'}],
  }, {presetFetch: makePresetFetch(db)});
  const editor = new TimelineEditor(host);
  editor.select(0);

  assert.ok(editor.readOnly.length > 0);
  const bar = editor.promptPresetsBar;
  assert.equal(bar.els.saveBtn.disabled, true);

  // User can open popover and search presets
  bar.els.trigger.click();
  await new Promise(r => setTimeout(r, 0));
  assert.equal(bar.els.popover.hidden, false);
  bar.els.searchInput.value = 'House Amber';
  for (const fn of bar.els.searchInput.listeners.get('input') ?? []) fn();
  assert.equal(bar.els.listEl.childNodes.length, 1);
  const row = bar.els.listEl.childNodes[0];
  assert.equal(row.dataset.presetId, 'ws_ro');
  const [applyBtn, deleteBtn] = row.childNodes[1].childNodes;
  assert.equal(applyBtn.disabled, true);
  assert.equal(deleteBtn.disabled, true);
  assert.equal(bar.applyPreset(db[0]), false);
  assert.equal(await bar.deletePreset(db[0]), false);

  editor.destroy();
});
