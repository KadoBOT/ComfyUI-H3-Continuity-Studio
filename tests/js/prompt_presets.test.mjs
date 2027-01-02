import test from 'node:test';
import assert from 'node:assert/strict';

import {installDom} from '../web/fake_dom.mjs';
import {
  BUILTIN_PROMPT_PRESETS,
  applyPresetToLegacyPrompt,
  applyPresetToSpec,
  deletePromptPreset,
  extractPresetFieldsFromClip,
  fetchPromptPresets,
  filterPresets,
  presetFieldBadges,
  savePromptPreset,
} from '../../web/h3c_prompt_presets.mjs';
import {PromptPresetsBar} from '../../web/h3c_prompt_presets_bar.mjs';
import {getActiveModalLayers, getFocusableElements} from '../../web/h3c_focus_trap.mjs';
import {compilePromptSpec, createEmptyPromptSpec, lintPromptSpec} from '../../web/h3c_prompt_spec.mjs';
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

test('prompt preset helpers surface structured storage errors and sanitize raw HTTP 500 bodies', async () => {
  const busyFetch = async () => ({
    ok: false,
    status: 503,
    headers: new Headers({'Retry-After': '1'}),
    text: async () => JSON.stringify({
      ok: false,
      error: 'Studio storage is temporarily busy. Please try again in a moment.',
      error_code: 'storage_busy',
      retryable: true,
    }),
  });
  await assert.rejects(
    () => savePromptPreset(busyFetch, {title: 'Look', fields: {style: '35mm'}}),
    (err) => {
      assert.equal(err.status, 503);
      assert.equal(err.error_code, 'storage_busy');
      assert.equal(err.retryable, true);
      assert.match(err.message, /temporarily busy/i);
      return true;
    },
  );

  const rawText500 = async () => ({
    ok: false,
    status: 500,
    text: async () => '500 Internal Server Error\n\nServer got itself in trouble\nsqlite3.OperationalError: database is locked',
  });
  await assert.rejects(
    () => fetchPromptPresets(rawText500),
    (err) => {
      assert.equal(err.status, 500);
      assert.doesNotMatch(err.message, /Server got itself in trouble|sqlite3/i);
      assert.match(err.message, /internal error/i);
      return true;
    },
  );

  const html500 = async () => ({
    ok: false,
    status: 500,
    text: async () => '<html><body><h1>500 Internal Server Error</h1><p>readonly database</p></body></html>',
  });
  await assert.rejects(
    () => deletePromptPreset(html500, 'preset_1'),
    (err) => {
      assert.equal(err.status, 500);
      assert.doesNotMatch(err.message, /<html|<h1>|readonly database/i);
      assert.match(err.message, /internal error/i);
      return true;
    },
  );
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
  const [applyBtn, editBtn, deleteBtn] = row.childNodes[1].childNodes;
  assert.equal(applyBtn.disabled, true);
  assert.equal(editBtn.disabled, true);
  assert.equal(deleteBtn.disabled, true);
  assert.equal(bar.applyPreset(db[0]), false);
  assert.equal(await bar.deletePreset(db[0]), false);

  editor.destroy();
});

test('Blank clips apply presets via prompt_spec in Sections mode and via legacy raw text in Raw text mode', () => {
  installEditorDom();
  const host = makeTimelineHost({
    version: 1,
    prompt: '',
    boxes: [
      {id: 'c_sec', frames: 56, exact: true, seed: 1, cut: true, prompt: ''},
      {id: 'c_raw', frames: 56, exact: true, seed: 2, cut: true, prompt: ''},
    ],
  });
  const editor = new TimelineEditor(host);
  const preset = BUILTIN_PROMPT_PRESETS.find(p => p.id === 'builtin:warm-golden-hour');

  // Blank clip in Sections mode: stays structured (creates prompt_spec, honors advancedPins)
  editor.select(0);
  editor.sectionsButton.click();
  assert.equal(editor.rawPrompt, false);
  editor.promptForm.advancedPins.set('c_sec', true);
  assert.equal(editor.promptPresetsBar.applyPreset(preset), true);
  assert.equal(editor.rawPrompt, false);
  assert.ok(editor.video().prompt_spec, 'Blank clip in Sections mode should create prompt_spec');
  assert.equal(editor.video().prompt_spec.advanced, true, 'Should preserve advancedPins for blank clip');
  assert.equal(editor.video().prompt_spec.shots[0].camera_chain.movement, 'Push in');
  assert.ok(editor.video().prompt_spec.shots[0].camera_chain.movement_id, 'Should preserve structured movement_id');
  assert.equal(editor.promptForm._isStructured(editor.video()), true);

  // Blank clip in Raw text mode: stays raw text (no prompt_spec created)
  editor.select(1);
  editor.rawButton.click();
  assert.equal(editor.rawPrompt, true);
  assert.equal(editor.promptPresetsBar.applyPreset(preset), true);
  assert.equal(editor.rawPrompt, true);
  assert.equal(editor.video().prompt_spec, undefined, 'Blank clip in Raw text mode must not create prompt_spec');
  assert.match(editor.video().prompt, /Style: Live-action cinema/);
  assert.match(editor.video().prompt, /Lighting: Warm golden hour key/);

  editor.destroy();
});

test('TimelineEditor closes open presets popover and unbinds document listeners on tab switch, bulk select, expanded timeline, and empty selection', () => {
  installEditorDom();
  const docListeners = new Map();
  const origAdd = globalThis.document.addEventListener;
  const origRemove = globalThis.document.removeEventListener;
  globalThis.document.addEventListener = (type, fn) => {
    if (!docListeners.has(type)) docListeners.set(type, new Set());
    docListeners.get(type).add(fn);
  };
  globalThis.document.removeEventListener = (type, fn) => {
    docListeners.get(type)?.delete(fn);
  };
  try {
    const host = makeTimelineHost({
      version: 1,
      prompt: '',
      boxes: [
        {id: 'c1', frames: 56, exact: true, seed: 1, cut: true, prompt: 'Shot one.'},
        {id: 'c2', frames: 56, exact: true, seed: 2, cut: true, prompt: 'Shot two.'},
      ],
    });
    const editor = new TimelineEditor(host);
    const bar = editor.promptPresetsBar;
    editor.select(0);

    const openAndAssertBound = () => {
      bar.open('browse');
      assert.equal(bar._open, true);
      assert.ok(bar._outsideHandler, 'pointerdown listener should be attached while open');
      assert.ok(bar._escapeHandler, 'keydown listener should be attached while open');
      assert.equal(docListeners.get('pointerdown')?.has(bar._outsideHandler), true);
      assert.equal(docListeners.get('keydown')?.has(bar._escapeHandler), true);
    };
    const assertClosedAndUnbound = (label) => {
      assert.equal(bar._open, false, `${label}: popover should close`);
      assert.equal(bar.els.popover.hidden, true, `${label}: popover should be hidden`);
      assert.equal(bar._outsideHandler, null, `${label}: pointerdown listener should be unbound`);
      assert.equal(bar._escapeHandler, null, `${label}: keydown listener should be unbound`);
      assert.equal(docListeners.get('pointerdown')?.size ?? 0, 0, `${label}: no leaked pointerdown listeners`);
      assert.equal(docListeners.get('keydown')?.size ?? 0, 0, `${label}: no leaked keydown listeners`);
    };

    // 1. Leaving Prompt tab via setTab()
    openAndAssertBound();
    editor.setTab('box');
    assertClosedAndUnbound('setTab(box)');
    editor.setTab('prompt');

    // 2. Entering bulk selection (isBulk)
    openAndAssertBound();
    editor.selectedIds = new Set(['c1', 'c2']);
    editor.renderPanel();
    assertClosedAndUnbound('isBulk');
    editor.selectedIds = new Set(['c1']);
    editor.renderPanel();

    // 3. Activating expanded timeline
    openAndAssertBound();
    const origExpanded = editor.expandedTimeline;
    editor.expandedTimeline = {active: true, render: () => {}};
    editor.renderPanel();
    assertClosedAndUnbound('expandedTimeline.active');
    editor.expandedTimeline = origExpanded;
    editor.renderPanel();

    // 4. Hiding inspector when !box
    openAndAssertBound();
    editor.state.boxes = [];
    editor.selected = -1;
    editor.renderPanel();
    assertClosedAndUnbound('!box');

    editor.destroy();
  } finally {
    globalThis.document.addEventListener = origAdd;
    globalThis.document.removeEventListener = origRemove;
  }
});

test('PromptPresetsBar guards async races across refresh, savePreset, deletePreset, clip switch, and destroy', async () => {
  installDom();
  const deferred = () => {
    let resolve, reject;
    const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
    return {promise, resolve, reject};
  };

  const getQueue = [];
  const postQueue = [];
  const delQueue = [];
  let deleteCalls = 0;

  const mockFetch = (url, init = {}) => {
    const method = (init.method || 'GET').toUpperCase();
    if (method === 'GET') {
      const d = deferred();
      getQueue.push(d);
      return d.promise;
    }
    if (method === 'POST') {
      const d = deferred();
      postQueue.push({d, body: JSON.parse(init.body)});
      return d.promise;
    }
    if (method === 'DELETE') {
      deleteCalls++;
      const d = deferred();
      delQueue.push({d, url});
      return d.promise;
    }
    throw new Error(`Unexpected ${method} ${url}`);
  };

  const clip1Spec = makeStructuredSpec();
  const clip1 = {id: 'b1', frames: 90, prompt_spec: clip1Spec, prompt: compilePromptSpec(clip1Spec)};
  const clip2Spec = makeStructuredSpec();
  const clip2 = {id: 'b2', frames: 90, prompt_spec: clip2Spec, prompt: compilePromptSpec(clip2Spec)};
  let activeVideo = clip1;
  const editor = {
    readOnly: [],
    rawPrompt: false,
    video: () => activeVideo,
    tags: () => [],
    pickedInfo: () => ({tags: []}),
    host: {promptPresetFetch: mockFetch, undoStep: () => {}},
    applyPromptSpec: () => true,
  };

  const bar = new PromptPresetsBar(editor);
  bar.render();

  // 1. Force refresh is not dropped while an earlier refresh is pending; older GET is ignored
  const pGet1 = bar.refresh({force: true});
  const pGet2 = bar.refresh({force: true});
  assert.equal(getQueue.length, 2, 'force: true refresh should not be dropped while loading');
  getQueue[1].resolve({ok: true, json: async () => ({ok: true, presets: [{id: 'newer', title: 'Newer', builtin: false, fields: {style: 'A'}}]})});
  await pGet2;
  assert.deepEqual(bar._presets.map(p => p.id), ['newer']);
  getQueue[0].resolve({ok: true, json: async () => ({ok: true, presets: [{id: 'stale', title: 'Stale', builtin: false, fields: {style: 'B'}}]})});
  await pGet1;
  assert.deepEqual(bar._presets.map(p => p.id), ['newer'], 'Stale GET must not overwrite newer GET');

  // 2. Slow GET resolving after POST mutation does not overwrite the saved preset
  const pSlowGet = bar.refresh({force: true});
  bar.open('save');
  bar.els.titleInput.value = 'Fresh Save';
  const pSave = bar.savePreset();
  // Concurrent save while already saving is ignored
  assert.equal(await bar.savePreset(), false);
  assert.equal(postQueue.length, 1);
  postQueue[0].d.resolve({ok: true, json: async () => ({ok: true, preset: {id: 'saved_1', title: 'Fresh Save', builtin: false, fields: {style: '35mm'}}})});
  assert.equal(await pSave, true);
  getQueue[2].resolve({ok: true, json: async () => ({ok: true, presets: [{id: 'older_list', title: 'Older', builtin: false, fields: {style: 'X'}}]})});
  await pSlowGet;
  assert.ok(bar._presets.some(p => p.id === 'saved_1'), 'Slow GET must not clobber newer POST');

  // 3. Double-clicking Delete sends only one DELETE and disables the button while pending
  bar.open('browse');
  const getDeleteBtn = () => {
    const row = bar.els.listEl.childNodes.find(r => r.dataset?.presetId === 'saved_1');
    return row?.childNodes?.[1]?.childNodes?.[2];
  };
  const delBtn = getDeleteBtn();
  assert.ok(delBtn);
  const pDel1 = bar.deletePreset(bar._presets.find(p => p.id === 'saved_1'));
  assert.equal(getDeleteBtn().disabled, true, 'Delete button should be disabled while pending');
  const pDel2 = bar.deletePreset(bar._presets.find(p => p.id === 'saved_1'));
  assert.equal(await pDel2, false);
  assert.equal(deleteCalls, 1, 'Double-clicking Delete must send only one DELETE request');
  delQueue[0].d.resolve({ok: true, json: async () => ({ok: true, deleted: true, id: 'saved_1'})});
  assert.equal(await pDel1, true);
  assert.equal(bar._presets.some(p => p.id === 'saved_1'), false);

  // 4. Switching clips mid-save does not stamp Clip A title or error onto Clip B
  bar.open('save');
  bar.els.titleInput.value = 'Clip A Save';
  const pSaveClipA = bar.savePreset();
  activeVideo = clip2;
  bar.render();
  bar.open('save');
  bar.els.titleInput.value = 'Clip B Draft';
  postQueue[1].d.resolve({ok: true, json: async () => ({ok: true, preset: {id: 'saved_a', title: 'Clip A Save', builtin: false, fields: {style: '35mm'}}})});
  await pSaveClipA;
  assert.equal(bar._lastPresetTitle, '', 'Clip A save must not stamp _lastPresetTitle onto Clip B');
  assert.equal(bar._mode, 'save', 'Clip A save must not clobber Clip B Save form');
  assert.equal(bar.els.titleInput.value, 'Clip B Draft');

  // Failing save on Clip B after switching back to Clip A does not write error to Clip A's form
  const pFailSave = bar.savePreset();
  activeVideo = clip1;
  bar.render();
  bar.open('save');
  postQueue[2].d.reject(new Error('Network down'));
  await pFailSave;
  assert.equal(bar.els.saveStatus.hidden, true, 'Stale save error must not pollute new clip Save form');

  // 5. destroy() prevents in-flight refresh from mutating state
  const pAfterDestroy = bar.refresh({force: true});
  bar.destroy();
  getQueue.at(-1).resolve({ok: true, json: async () => ({ok: true, presets: [{id: 'ghost', title: 'Ghost', builtin: false, fields: {style: 'G'}}]})});
  await pAfterDestroy;
  assert.equal(bar._presets.some(p => p.id === 'ghost'), false);
});

test('PromptPresetsBar implements WAI-ARIA tablist, dialog ARIA, document Escape, focus restoration, and CSS accessibility tokens', async () => {
  installDom();
  const docListeners = new Map();
  const origAdd = globalThis.document.addEventListener;
  const origRemove = globalThis.document.removeEventListener;
  globalThis.document.addEventListener = (type, fn) => {
    if (!docListeners.has(type)) docListeners.set(type, new Set());
    docListeners.get(type).add(fn);
  };
  globalThis.document.removeEventListener = (type, fn) => {
    docListeners.get(type)?.delete(fn);
  };

  try {
    const db = [
      {id: 'ws_1', title: 'First WS', builtin: false, fields: {style: '35mm'}},
      {id: 'ws_2', title: 'Second WS', builtin: false, fields: {style: '65mm'}},
    ];
    const spec = makeStructuredSpec();
    const clip = {id: 'b1', frames: 90, prompt_spec: spec, prompt: compilePromptSpec(spec)};
    const editor = {
      readOnly: [],
      rawPrompt: false,
      video: () => clip,
      tags: () => [],
      pickedInfo: () => ({tags: []}),
      host: {promptPresetFetch: makePresetFetch(db), undoStep: () => {}},
      applyPromptSpec: (nextSpec) => { clip.prompt_spec = nextSpec; return true; },
    };

    const bar = new PromptPresetsBar(editor);
    bar.render();
    const {trigger, saveBtn, popover, scopeTabs, scopeBtns, listEl, cancelSaveBtn, searchInput} = bar.els;

    // Dialog ARIA on both trigger and saveBtn
    assert.ok(popover.id, 'popover should have a unique id');
    assert.equal(trigger.getAttribute('aria-haspopup'), 'dialog');
    assert.equal(trigger.getAttribute('aria-controls'), popover.id);
    assert.equal(saveBtn.getAttribute('aria-haspopup'), 'dialog');
    assert.equal(saveBtn.getAttribute('aria-controls'), popover.id);
    assert.equal(saveBtn.getAttribute('aria-expanded'), 'false');

    // WAI-ARIA tablist contract on scopeTabs + listEl
    assert.equal(scopeTabs.getAttribute('role'), 'tablist');
    assert.equal(listEl.getAttribute('role'), 'tabpanel');
    const allTab = scopeBtns.get('all');
    const wsTab = scopeBtns.get('workspace');
    assert.equal(allTab.getAttribute('role'), 'tab');
    assert.equal(allTab.getAttribute('aria-selected'), 'true');
    assert.equal(allTab.getAttribute('aria-pressed'), null);
    assert.equal(allTab.getAttribute('aria-controls'), listEl.id);
    assert.equal(listEl.getAttribute('aria-labelledby'), allTab.id);

    // ArrowRight keyboard navigation on tablist switches scope to workspace
    let wsFocused = 0;
    wsTab.focus = () => { wsFocused++; };
    bar.open('browse');
    await new Promise(r => setTimeout(r, 0));
    assert.equal(trigger.getAttribute('aria-expanded'), 'true');
    assert.equal(saveBtn.getAttribute('aria-expanded'), 'false');
    allTab.dispatchEvent({type: 'keydown', key: 'ArrowRight', preventDefault() {}, stopPropagation() {}});
    assert.equal(bar._scope, 'workspace');
    assert.equal(wsTab.getAttribute('aria-selected'), 'true');
    assert.equal(allTab.getAttribute('aria-selected'), 'false');
    assert.equal(wsFocused, 1);

    // Document-level Escape closes popover even when focus is outside root and restores focus to trigger
    let triggerFocused = 0;
    trigger.focus = () => { triggerFocused++; };
    for (const fn of [...(docListeners.get('keydown') ?? [])]) {
      fn({key: 'Escape', preventDefault() {}, stopPropagation() {}});
    }
    assert.equal(bar._open, false);
    assert.equal(triggerFocused, 1);
    assert.equal(docListeners.get('keydown')?.size ?? 0, 0, 'document keydown listener should be removed on close');

    // Save mode sets aria-expanded on saveBtn and Cancel restores focus to saveBtn
    let saveBtnFocused = 0;
    saveBtn.focus = () => { saveBtnFocused++; };
    bar.open('save');
    assert.equal(saveBtn.getAttribute('aria-expanded'), 'true');
    assert.equal(trigger.getAttribute('aria-expanded'), 'false');
    cancelSaveBtn.click();
    assert.equal(bar._open, false);
    assert.equal(saveBtn.getAttribute('aria-expanded'), 'false');
    assert.equal(saveBtnFocused, 1);

    // Keyboard Apply restores focus to trigger
    bar.open('browse');
    await new Promise(r => setTimeout(r, 0));
    bar.els.scopeBtns.get('workspace').click();
    const firstRow = bar.els.listEl.childNodes[0];
    const applyBtn = firstRow.childNodes[1].childNodes[0];
    applyBtn.dispatchEvent({type: 'click', detail: 0});
    assert.equal(bar._open, false);
    assert.equal(triggerFocused, 2, 'Keyboard Apply should restore focus to trigger');

    // Keyboard Delete focuses next row, and deleting last remaining row focuses searchInput
    bar.open('browse');
    await new Promise(r => setTimeout(r, 0));
    bar.els.scopeBtns.get('workspace').click();
    let searchFocused = 0;
    searchInput.focus = () => { searchFocused++; };
    const ws1 = bar._presets.find(p => p.id === 'ws_1');
    const ws2 = bar._presets.find(p => p.id === 'ws_2');
    await bar.deletePreset(ws1, {viaKeyboard: true});
    assert.equal(bar.els.listEl.childNodes.length, 1);
    assert.equal(searchFocused, 0, 'Should focus remaining row, not searchInput yet');
    await bar.deletePreset(ws2, {viaKeyboard: true});
    assert.equal(searchFocused, 1, 'Deleting last row via keyboard should restore focus to searchInput');

    // CSS tokens, contrast, forced-colors, coarse targets, wrapping, and no outline:none
    const styleEl = document.getElementById('h3pf-presets-style');
    assert.ok(styleEl, 'Presets stylesheet should be injected');
    assert.doesNotMatch(styleEl.textContent, /outline\s*:\s*none/i);
    assert.match(styleEl.textContent, /--h3c-border-control/);
    assert.match(styleEl.textContent, /--h3c-state-active-border/);
    assert.match(styleEl.textContent, /--h3c-focus-color/);
    assert.match(styleEl.textContent, /--h3c-target-min/);
    assert.match(styleEl.textContent, /@media\s*\(pointer:\s*coarse\)/);
    assert.match(styleEl.textContent, /@media\s*\(forced-colors:\s*active\)/);
    assert.match(styleEl.textContent, /\.h3pf-presets-bar\{[^}]*flex-wrap:wrap/);
    assert.match(styleEl.textContent, /\.h3pf-presets-tabs\{[^}]*flex-wrap:wrap/);
    assert.match(styleEl.textContent, /\.h3pf-preset-row\{[^}]*flex-wrap:wrap/);
    assert.match(styleEl.textContent, /\.h3pf-preset-badge\{[^}]*white-space:normal/);

    bar.destroy();
  } finally {
    globalThis.document.addEventListener = origAdd;
    globalThis.document.removeEventListener = origRemove;
  }
});

test('PromptPresetsBar closes popover when promptDraftsReady() blocks Apply and syncs _mode on read-only lock while Save is open', () => {
  installDom();
  const spec = makeStructuredSpec();
  const clip = {id: 'b1', frames: 90, prompt_spec: spec, prompt: compilePromptSpec(spec)};
  let draftsReady = false;
  const editor = {
    readOnly: [],
    rawPrompt: false,
    video: () => clip,
    tags: () => [],
    pickedInfo: () => ({tags: []}),
    host: {promptPresetFetch: null, undoStep: () => {}},
    promptDraftsReady: () => draftsReady,
    applyPromptSpec: () => true,
  };

  const bar = new PromptPresetsBar(editor);
  bar.render();

  // Unsaved drafts block Apply and close the popover so PromptFormPanel's banner is visible
  bar.open('browse');
  assert.equal(bar._open, true);
  assert.equal(bar.applyPreset(BUILTIN_PROMPT_PRESETS[0]), false);
  assert.equal(bar._open, false, 'Popover should close when promptDraftsReady() returns false');
  assert.equal(bar.els.popover.hidden, true);

  // Transitioning to read-only while Save is open syncs _mode back to browse
  draftsReady = true;
  bar.open('save');
  assert.equal(bar._mode, 'save');
  assert.equal(bar.els.saveForm.hidden, false);
  editor.readOnly = ['future-feature-1'];
  bar.render();
  assert.equal(bar._mode, 'browse', '_mode should sync to browse when timeline becomes read-only');
  assert.equal(bar.els.saveForm.hidden, true);
  assert.equal(bar.els.browseWrap.hidden, false);
  assert.equal(bar.els.saveBtn.getAttribute('aria-expanded'), 'false');
  assert.equal(bar.els.trigger.getAttribute('aria-expanded'), 'true');

  // Clicking trigger now cleanly closes the popover instead of getting stuck
  bar.els.trigger.click();
  assert.equal(bar._open, false);

  bar.destroy();
});

test('PromptPresetsBar restores focus to searchInput after save and uses window-capture Escape ahead of document listeners', async () => {
  installDom();
  const winCaptureKeydown = new Set();
  const docCaptureKeydown = new Set();
  const origWindow = globalThis.window;
  const origDocAdd = globalThis.document.addEventListener;
  const origDocRemove = globalThis.document.removeEventListener;

  globalThis.window = {
    addEventListener: (type, fn, capture) => {
      if (type === 'keydown' && capture === true) winCaptureKeydown.add(fn);
    },
    removeEventListener: (type, fn, capture) => {
      if (type === 'keydown' && capture === true) winCaptureKeydown.delete(fn);
    },
  };
  globalThis.document.addEventListener = (type, fn, capture) => {
    if (type === 'keydown' && capture === true) docCaptureKeydown.add(fn);
  };
  globalThis.document.removeEventListener = (type, fn, capture) => {
    if (type === 'keydown' && capture === true) docCaptureKeydown.delete(fn);
  };

  try {
    // Simulate Studio registering an earlier document-capture Escape listener
    let studioClosed = 0;
    const studioDocEscape = (event) => {
      if (event.key === 'Escape') studioClosed++;
    };
    globalThis.document.addEventListener('keydown', studioDocEscape, true);

    const db = [];
    const spec = makeStructuredSpec();
    const clip = {id: 'b1', frames: 90, prompt_spec: spec, prompt: compilePromptSpec(spec)};
    const editor = {
      readOnly: [],
      rawPrompt: false,
      video: () => clip,
      tags: () => [],
      pickedInfo: () => ({tags: []}),
      host: {promptPresetFetch: makePresetFetch(db), undoStep: () => {}},
      applyPromptSpec: (nextSpec) => { clip.prompt_spec = nextSpec; return true; },
    };

    const bar = new PromptPresetsBar(editor);
    bar.render();
    let searchFocused = 0;
    let saveBtnFocused = 0;
    bar.els.searchInput.focus = () => { searchFocused++; };
    bar.els.saveBtn.focus = () => { saveBtnFocused++; };

    bar.open('save');
    assert.equal(winCaptureKeydown.size, 1, 'Escape listener should attach to window in capture phase');
    assert.equal(docCaptureKeydown.size, 2, 'document capture should hold the pre-existing Studio listener plus the focus-trap Tab listener');
    assert.equal(searchFocused, 0);

    bar.els.titleInput.value = 'Post Save Look';
    const saved = await bar.savePreset();
    assert.equal(saved, true);
    assert.equal(bar._open, true);
    assert.equal(bar._mode, 'browse');
    assert.equal(searchFocused, 1, 'savePreset transitioning to browse should move focus to searchInput');

    // Simulate browser capture dispatch: window capture runs before document capture,
    // and stopPropagation() prevents Studio's document listener from closing the modal.
    let stopped = false;
    let prevented = false;
    const escEvent = {
      key: 'Escape',
      preventDefault() { prevented = true; },
      stopPropagation() { stopped = true; },
    };
    for (const fn of [...winCaptureKeydown]) fn(escEvent);
    if (!stopped) {
      for (const fn of [...docCaptureKeydown]) fn(escEvent);
    }

    assert.equal(prevented, true);
    assert.equal(stopped, true);
    assert.equal(bar._open, false, 'window-capture Escape should close the presets popover');
    assert.equal(studioClosed, 0, 'Studio document-capture listener must not fire after presets popover handles Escape');
    assert.equal(saveBtnFocused, 1, 'Escape should restore focus to the opener');
    assert.equal(winCaptureKeydown.size, 0, 'window-capture Escape listener should be detached on close');
    assert.equal(docCaptureKeydown.size, 1, 'document capture should return to only the pre-existing Studio listener after close');

    bar.destroy();
  } finally {
    if (origWindow === undefined) delete globalThis.window;
    else globalThis.window = origWindow;
    globalThis.document.addEventListener = origDocAdd;
    globalThis.document.removeEventListener = origDocRemove;
  }
});

test('PromptPresetsBar traps Tab/Shift+Tab focus inside aria-modal dialog, tracks mode switches, and cleans up modal layers', async () => {
  installDom();
  const elementProto = Object.getPrototypeOf(document.createElement('div'));
  const hasOwnFocus = Object.prototype.hasOwnProperty.call(elementProto, 'focus');
  const origFocus = elementProto.focus;
  elementProto.focus = function focus() {
    globalThis.document.activeElement = this;
  };
  const docListeners = new Map();
  const origAdd = globalThis.document.addEventListener;
  const origRemove = globalThis.document.removeEventListener;
  globalThis.document.addEventListener = (type, fn, capture) => {
    const key = `${type}:${Boolean(capture)}`;
    if (!docListeners.has(key)) docListeners.set(key, new Set());
    docListeners.get(key).add(fn);
  };
  globalThis.document.removeEventListener = (type, fn, capture) => {
    docListeners.get(`${type}:${Boolean(capture)}`)?.delete(fn);
  };

  const dispatchDocCaptureKeydown = (key, extra = {}) => {
    let prevented = false;
    let stopped = false;
    const event = {
      key,
      shiftKey: false,
      ...extra,
      preventDefault() { prevented = true; },
      stopPropagation() { stopped = true; },
    };
    for (const fn of [...(docListeners.get('keydown:true') ?? [])]) fn(event);
    return {prevented, stopped};
  };

  let bar = null;
  try {
    const db = [
      {id: 'ws_1', title: 'Warm Sunset', builtin: false, fields: {style: '35mm'}},
    ];
    const spec = makeStructuredSpec();
    const clip = {id: 'b1', frames: 90, prompt_spec: spec, prompt: compilePromptSpec(spec)};
    const editor = {
      readOnly: [],
      rawPrompt: false,
      video: () => clip,
      tags: () => [],
      pickedInfo: () => ({tags: []}),
      host: {promptPresetFetch: makePresetFetch(db), undoStep: () => {}},
      applyPromptSpec: (nextSpec) => { clip.prompt_spec = nextSpec; return true; },
    };

    bar = new PromptPresetsBar(editor);
    bar.render();
    const {trigger, saveBtn, popover, searchInput, titleInput, cancelSaveBtn} = bar.els;
    const baseLayers = getActiveModalLayers().length;
    assert.equal(popover.getAttribute('role'), 'dialog');
    assert.equal(popover.getAttribute('aria-modal'), 'true');

    // Opening browse mode activates focus manager and focuses searchInput
    bar.open('browse');
    await new Promise(r => setTimeout(r, 0));
    assert.equal(popover.getAttribute('aria-modal'), 'true');
    assert.equal(getActiveModalLayers().length, baseLayers + 1);
    assert.equal(document.activeElement, searchInput);

    // Tab wraps from last focusable to first, Shift+Tab wraps from first to last
    const browseFocusables = getFocusableElements(popover);
    assert.ok(browseFocusables.length >= 3, 'browse popover should contain multiple focusable controls');
    const firstBrowse = browseFocusables[0];
    const lastBrowse = browseFocusables.at(-1);

    document.activeElement = lastBrowse;
    const tabWrap = dispatchDocCaptureKeydown('Tab');
    assert.equal(tabWrap.prevented, true);
    assert.equal(document.activeElement, firstBrowse, 'Tab on last control should wrap to first control');

    document.activeElement = firstBrowse;
    const shiftTabWrap = dispatchDocCaptureKeydown('Tab', {shiftKey: true});
    assert.equal(shiftTabWrap.prevented, true);
    assert.equal(document.activeElement, lastBrowse, 'Shift+Tab on first control should wrap to last control');

    // Direct mode switch browse -> save updates previousFocus to saveBtn
    bar.open('save');
    assert.equal(getActiveModalLayers().length, baseLayers + 1, 'direct mode switch must not stack duplicate modal layers');
    assert.equal(document.activeElement, titleInput, 'save mode should focus titleInput');
    const saveFocusables = getFocusableElements(popover);
    document.activeElement = saveFocusables.at(-1);
    dispatchDocCaptureKeydown('Tab');
    assert.equal(document.activeElement, saveFocusables[0], 'Tab in save mode should wrap to first save control');

    // Cancel closes save mode and restores focus to saveBtn
    cancelSaveBtn.click();
    assert.equal(bar._open, false);
    assert.equal(getActiveModalLayers().length, baseLayers);
    assert.equal(document.activeElement, saveBtn, 'Cancel after browse->save switch should restore focus to saveBtn');

    // Direct mode switch save -> browse updates previousFocus to trigger; Escape restores focus to trigger
    bar.open('save');
    bar.open('browse');
    await new Promise(r => setTimeout(r, 0));
    assert.equal(getActiveModalLayers().length, baseLayers + 1);
    dispatchDocCaptureKeydown('Escape');
    assert.equal(bar._open, false);
    assert.equal(getActiveModalLayers().length, baseLayers);
    assert.equal(document.activeElement, trigger, 'Escape after save->browse switch should restore focus to trigger');

    // Keyboard Apply deactivates modal layer and restores focus to trigger
    bar.open('browse');
    await new Promise(r => setTimeout(r, 0));
    assert.equal(getActiveModalLayers().length, baseLayers + 1);
    const applyBtn = bar.els.listEl.childNodes[0].childNodes[1].childNodes[0];
    applyBtn.dispatchEvent({type: 'click', detail: 0});
    assert.equal(bar._open, false);
    assert.equal(getActiveModalLayers().length, baseLayers, 'applyPreset() must deactivate modal focus layer');
    assert.equal(document.activeElement, trigger, 'Keyboard Apply should restore focus to trigger');

    // Toggle-closing via trigger or saveBtn restores focus to the clicked button
    bar.open('browse');
    await new Promise(r => setTimeout(r, 0));
    trigger.click();
    assert.equal(bar._open, false);
    assert.ok(document.activeElement === trigger, 'Toggle-closing browse via trigger should restore focus to trigger');

    bar.open('save');
    saveBtn.click();
    assert.equal(bar._open, false);
    assert.ok(document.activeElement === saveBtn, 'Toggle-closing save via saveBtn should restore focus to saveBtn');

    // Escape after save -> read-only (saveBtn.disabled = true) falls back to trigger
    bar.open('save');
    editor.readOnly = ['future-feature'];
    bar.render();
    assert.equal(saveBtn.disabled, true);
    dispatchDocCaptureKeydown('Escape');
    assert.equal(bar._open, false);
    assert.ok(document.activeElement === trigger, 'Escape when opener saveBtn becomes disabled should fall back to trigger');
    editor.readOnly = [];
    bar.render();
    assert.equal(saveBtn.disabled, false);

    // Escape when _opener is detached (isConnected: false) falls back to trigger
    bar.open('save');
    saveBtn.isConnected = false;
    dispatchDocCaptureKeydown('Escape');
    assert.equal(bar._open, false);
    assert.ok(document.activeElement === trigger, 'Escape when opener is detached should fall back to trigger');
    delete saveBtn.isConnected;

    // destroy() while open deactivates modal layer and detaches capture listeners
    bar.open('browse');
    assert.equal(getActiveModalLayers().length, baseLayers + 1);
    bar.destroy();
    assert.equal(getActiveModalLayers().length, baseLayers, 'destroy() while open must not leave stale modal layer');
    assert.equal(docListeners.get('keydown:true')?.size ?? 0, 0, 'destroy() should remove all keydown capture listeners');
    assert.equal(docListeners.get('focusin:true')?.size ?? 0, 0, 'destroy() should remove all focusin capture listeners');
  } finally {
    bar?.destroy();
    if (hasOwnFocus) elementProto.focus = origFocus;
    else delete elementProto.focus;
    globalThis.document.addEventListener = origAdd;
    globalThis.document.removeEventListener = origRemove;
  }
});

test('PromptPresetsBar assigns unique WCAG-compliant aria-label values to Apply, Edit, and Delete buttons in idle, deleting, and fallback states', async () => {
  installDom();
  let resolveDelete;
  const fetchImpl = async (url, init = {}) => {
    const method = (init.method || 'GET').toUpperCase();
    if (method === 'GET') {
      return {
        ok: true,
        json: async () => ({
          ok: true,
          presets: [
            {id: 'ws_named', title: '  Neon Rain  ', builtin: false, fields: {style: 'Neon'}},
            {id: 'ws_blank', title: '   ', builtin: false, fields: {style: 'Plain'}},
            ...BUILTIN_PROMPT_PRESETS.slice(0, 2),
          ],
        }),
      };
    }
    if (method === 'DELETE') {
      return new Promise((resolve) => { resolveDelete = resolve; });
    }
    return {ok: false, status: 404, json: async () => ({})};
  };

  const spec = makeStructuredSpec();
  const clip = {id: 'b1', frames: 90, prompt_spec: spec, prompt: compilePromptSpec(spec)};
  const editor = {
    readOnly: [],
    rawPrompt: false,
    video: () => clip,
    tags: () => [],
    pickedInfo: () => ({tags: []}),
    host: {promptPresetFetch: fetchImpl, undoStep: () => {}},
    applyPromptSpec: () => true,
  };

  const bar = new PromptPresetsBar(editor);
  bar.render();
  bar.open('browse');
  await new Promise(r => setTimeout(r, 0));

  const rowById = (id) => bar.els.listEl.childNodes.find(r => r.dataset?.presetId === id);
  const namedRow = rowById('ws_named');
  const namedApply = namedRow.childNodes[1].childNodes[0];
  const namedEdit = namedRow.childNodes[1].childNodes[1];
  const namedDel = namedRow.childNodes[1].childNodes[2];

  assert.equal(namedApply.textContent, 'Apply');
  assert.equal(namedApply.getAttribute('aria-label'), 'Apply Neon Rain');
  assert.equal(namedApply.title, 'Apply "  Neon Rain  " moodboard to this clip');
  assert.equal(namedEdit.textContent, 'Edit');
  assert.equal(namedEdit.getAttribute('aria-label'), 'Edit Neon Rain');
  assert.equal(namedEdit.title, 'Edit workspace moodboard "  Neon Rain  "');
  assert.equal(namedDel.textContent, 'Delete');
  assert.equal(namedDel.getAttribute('aria-label'), 'Delete Neon Rain');
  assert.equal(namedDel.title, 'Delete workspace moodboard "  Neon Rain  "');

  // Empty/whitespace title falls back to "moodboard" without trailing spaces
  const blankRow = rowById('ws_blank');
  const blankApply = blankRow.childNodes[1].childNodes[0];
  const blankEdit = blankRow.childNodes[1].childNodes[1];
  const blankDel = blankRow.childNodes[1].childNodes[2];
  assert.equal(blankApply.getAttribute('aria-label'), 'Apply moodboard');
  assert.equal(blankEdit.getAttribute('aria-label'), 'Edit moodboard');
  assert.equal(blankDel.getAttribute('aria-label'), 'Delete moodboard');

  // Built-in moodboards also get unique Apply aria-labels starting with visible text
  const builtin0 = BUILTIN_PROMPT_PRESETS[0];
  const builtinRow = rowById(builtin0.id);
  const builtinApply = builtinRow.childNodes[1].childNodes[0];
  assert.equal(builtinApply.getAttribute('aria-label'), `Apply ${builtin0.title.trim()}`);
  assert.ok(builtinApply.getAttribute('aria-label').startsWith(builtinApply.textContent));

  // Deleting state updates aria-label to start with visible "Deleting…" text and preserves aria-busy="true"
  const pendingDel = bar.deletePreset(bar._presets.find(p => p.id === 'ws_named'));
  const deletingEditBtn = rowById('ws_named').childNodes[1].childNodes[1];
  const deletingDelBtn = rowById('ws_named').childNodes[1].childNodes[2];
  assert.equal(deletingEditBtn.disabled, true);
  assert.equal(deletingDelBtn.textContent, 'Deleting…');
  assert.equal(deletingDelBtn.getAttribute('aria-busy'), 'true');
  assert.equal(deletingDelBtn.getAttribute('aria-label'), 'Deleting… Neon Rain');
  assert.ok(deletingDelBtn.getAttribute('aria-label').startsWith(deletingDelBtn.textContent));

  resolveDelete({ok: true, json: async () => ({ok: true, deleted: true, id: 'ws_named'})});
  await pendingDel;

  bar.destroy();
});

test('Moodboard helpers extract style images and clip LoRAs, remap slots, and detect missing LoRAs', async () => {
  const mod = await import('../../web/h3c_prompt_presets.mjs');
  const spec = makeStructuredSpec();
  spec.shots[0].style = 'Neon film matching @image17';
  const box = {
    id: 'b1',
    prompt_spec: spec,
    prompt: compilePromptSpec(spec),
    lora_overrides: [
      {name: 'styles/neon.safetensors', strength_model: 0.75, enabled: true},
      {name: 'missing_film.safetensors', strength_model: 0.5, strength_clip: 0.4, enabled: true},
    ],
  };
  const pictures = [
    {slot: 'image17', file: {filename: 'neon_ref.png', subfolder: '', type: 'input'}, title: 'Neon Ref'},
    {slot: 'image18', file: {filename: 'unused.png', subfolder: '', type: 'input'}, title: 'Unused'},
  ];

  const {matched, available} = mod.extractStyleImagesFromClip(box, pictures);
  assert.equal(available.length, 2);
  assert.equal(matched.length, 1);
  assert.equal(matched[0].slot, 'image17');

  const loras = mod.extractClipLorasFromClip(box);
  assert.equal(loras.length, 2);
  assert.equal(loras[0].name, 'styles/neon.safetensors');

  const remapped = mod.remapPresetFieldsSlots({style: 'Grade matching @image17'}, {image17: 'image19'});
  assert.equal(remapped.style, 'Grade matching @image19');

  const missing = mod.findMissingPresetLoras(loras, ['styles\\neon.safetensors']);
  assert.deepEqual(missing, ['missing_film.safetensors']);

  const badge = presetFieldBadges(
    {style: 'Neon'},
    {style_images: [{filename: 'a.png'}], clip_loras: loras},
  );
  assert.equal(badge, 'Style + 1 ref + 2 LoRAs');
});

test('PromptPresetsBar saves moodboard with style images & LoRAs, renders thumbnails/badges, applies to single & multiple clips, and warns on missing LoRAs', async () => {
  installEditorDom();
  const savedDb = [];
  const presetFetch = async (url, init = {}) => {
    const method = (init.method || 'GET').toUpperCase();
    if (method === 'GET' && url.startsWith('/h3c/prompt-presets')) {
      return {ok: true, json: async () => ({ok: true, presets: [...savedDb, ...BUILTIN_PROMPT_PRESETS]})};
    }
    if (method === 'POST' && url === '/h3c/prompt-presets') {
      const body = JSON.parse(init.body);
      const pid = `preset_mb_${savedDb.length + 1}`;
      const styleImages = (body.style_images ?? []).map((img, i) => ({
        filename: `img_0${i + 1}_${img.file.filename}`,
        original_filename: img.file.filename,
        title: img.title || img.file.filename,
        slot_hint: img.slot_hint,
        media_url: `/h3c/prompt-presets/${pid}/media/img_0${i + 1}_${img.file.filename}`,
      }));
      const created = {
        id: pid,
        builtin: false,
        title: body.title,
        category: body.category || 'look',
        description: body.description || '',
        fields: body.fields || {},
        style_images: styleImages,
        clip_loras: body.clip_loras || [],
      };
      savedDb.unshift(created);
      return {ok: true, json: async () => ({ok: true, preset: created})};
    }
    if (method === 'POST' && url === '/h3c/prompt-presets/apply') {
      const body = JSON.parse(init.body);
      const found = savedDb.find(p => p.id === body.preset_id);
      const existingPics = Array.isArray(body.timeline?.pictures) ? [...body.timeline.pictures] : [];
      const usedSlots = new Set(existingPics.map(p => p.slot));
      let nextNum = 17;
      const slotRemap = {};
      const importedPictures = [];
      for (const img of found.style_images ?? []) {
        while (usedSlots.has(`image${nextNum}`)) nextNum++;
        const slot = `image${nextNum++}`;
        usedSlots.add(slot);
        const entry = {
          slot,
          title: img.title,
          file: {filename: `look_${img.filename}`, subfolder: 'h3c_preset_imports', type: 'input'},
        };
        existingPics.push(entry);
        importedPictures.push(entry);
        if (img.slot_hint) slotRemap[img.slot_hint] = slot;
      }
      return {
        ok: true,
        json: async () => ({
          ok: true,
          preset: found,
          pictures: existingPics,
          imported_pictures: importedPictures,
          assigned_slots: importedPictures.map(p => p.slot),
          slot_remap: slotRemap,
          clip_loras: found.clip_loras ?? [],
          missing_loras: ['missing_grade.safetensors'],
        }),
      };
    }
    return {ok: false, json: async () => ({ok: false, error: 'Not found'})};
  };

  const spec1 = makeStructuredSpec();
  spec1.shots[0].style = 'Neon film matching @image17';
  const spec2 = createEmptyPromptSpec();
  spec2.shots[0].subject_state.summary = 'Kael in the workshop';
  spec2.shots[0].action_chain.primary_action = 'Kael solders a circuit board.';
  spec2.shots[0].dialogue = [{speakers: ['S2'], identity: 'Kael', language: 'English', text: 'Almost done.', delivery: 'focused'}];
  const spec3 = createEmptyPromptSpec();
  spec3.shots[0].subject_state.summary = 'Nora at the doorway';
  spec3.shots[0].action_chain.primary_action = 'Nora knocks twice.';

  const host = makeTimelineHost({
    version: 1,
    pictures: [{slot: 'image17', file: {filename: 'neon_ref.png', subfolder: '', type: 'input'}, title: 'Neon Ref'}],
    boxes: [
      {
        id: 'b1',
        frames: 39,
        prompt_spec: spec1,
        prompt: compilePromptSpec(spec1),
        lora_overrides: [{name: 'missing_grade.safetensors', strength_model: 0.7, enabled: true}],
      },
      {id: 'b2', frames: 39, prompt_spec: spec2, prompt: compilePromptSpec(spec2)},
      {id: 'b3', frames: 39, prompt_spec: spec3, prompt: compilePromptSpec(spec3)},
    ],
  }, {presetFetch});

  const editor = new TimelineEditor(host);
  editor.loraChoices = ['installed_only.safetensors'];

  // 1. Save Look from Clip 1
  editor.promptPresetsBar.open('save');
  assert.equal(editor.promptPresetsBar.els.mediaSection.hidden, false);
  assert.equal(editor.promptPresetsBar.els.loraSection.hidden, false);
  assert.equal(editor.promptPresetsBar.els.loraCheck.checked, true);
  editor.promptPresetsBar.els.titleInput.value = 'Neon Workshop Look';
  const savedOk = await editor.promptPresetsBar.savePreset();
  assert.equal(savedOk, true);
  assert.equal(savedDb.length, 1);
  assert.equal(savedDb[0].style_images.length, 1);
  assert.equal(savedDb[0].clip_loras.length, 1);

  // Verify thumbnail and LoRA badge rendered in browse list
  const mbRow = editor.promptPresetsBar.els.listEl.childNodes.find(r => r.dataset?.presetId === savedDb[0].id);
  assert.ok(mbRow, 'Moodboard row should be rendered');
  const findByClass = (node, cls) => {
    const out = [];
    if (String(node?.className ?? '').split(/\s+/).includes(cls)) out.push(node);
    for (const child of node?.childNodes ?? []) out.push(...findByClass(child, cls));
    return out;
  };
  assert.equal(findByClass(mbRow, 'h3pf-preset-thumb').length, 1, 'Should render style reference thumbnail');
  const loraPills = findByClass(mbRow, 'h3pf-preset-lora-pill');
  assert.equal(loraPills.length, 1, 'Should render LoRA badge');
  assert.ok(loraPills[0].className.includes('is-missing'), 'Missing local LoRA should be marked');

  // 2. Select Clips 2 & 3 (bulk selection) and apply moodboard via BulkInspector.moodboardBar
  editor.setSelectedIds(['b2', 'b3']);
  editor.render();
  assert.equal(editor.bulkInspector.root.hidden, false);
  assert.equal(editor.bulkInspector.moodboardBar.root.hidden, false);

  const appliedBulk = await editor.bulkInspector.moodboardBar.applyPreset(savedDb[0]);
  assert.equal(appliedBulk, true);

  // Verify image18 was allocated (since image17 was already used)
  assert.equal(editor.state.pictures.length, 2);
  assert.equal(editor.state.pictures[1].slot, 'image18');

  // Verify Clips 2 & 3 got remapped look fields + lora_overrides while preserving narrative fields
  const b2 = editor.state.boxes[1];
  const b3 = editor.state.boxes[2];
  assert.equal(b2.prompt_spec.shots[0].style, 'Neon film matching @image18');
  assert.equal(b2.prompt_spec.shots[0].subject_state.summary, 'Kael in the workshop');
  assert.equal(b2.prompt_spec.shots[0].action_chain.primary_action, 'Kael solders a circuit board.');
  assert.equal(b2.prompt_spec.shots[0].dialogue[0].text, 'Almost done.');
  assert.equal(b2.lora_overrides[0].name, 'missing_grade.safetensors');

  assert.equal(b3.prompt_spec.shots[0].style, 'Neon film matching @image18');
  assert.equal(b3.prompt_spec.shots[0].subject_state.summary, 'Nora at the doorway');
  assert.equal(b3.prompt_spec.shots[0].action_chain.primary_action, 'Nora knocks twice.');
  assert.equal(b3.lora_overrides[0].name, 'missing_grade.safetensors');

  // Verify missing LoRA warning is displayed
  assert.equal(editor.bulkInspector.moodboardBar.els.warningEl.hidden, false);
  assert.match(editor.bulkInspector.moodboardBar.els.warningEl.textContent, /missing_grade\.safetensors/);

  editor.destroy();
});

test('savePromptPreset omits fields, style_images, and clip_loras on PUT when caller does not pass them', async () => {
  const sent = [];
  const mockFetch = async (url, init = {}) => {
    sent.push({url, method: init.method, body: JSON.parse(init.body)});
    return {ok: true, json: async () => ({ok: true, preset: {id: 'ws_1', ...JSON.parse(init.body)}})};
  };

  // Metadata-only PUT omits fields, style_images, and clip_loras
  await savePromptPreset(mockFetch, {
    id: 'ws_1',
    title: 'Renamed Moodboard',
    category: 'lighting',
    description: 'Updated note',
  });
  assert.equal(sent.length, 1);
  assert.equal(sent[0].method, 'PUT');
  assert.equal(sent[0].url, '/h3c/prompt-presets/ws_1');
  assert.equal('fields' in sent[0].body, false);
  assert.equal('style_images' in sent[0].body, false);
  assert.equal('clip_loras' in sent[0].body, false);

  // POST without fields still sends fields: {}
  await savePromptPreset(mockFetch, {title: 'New Moodboard'});
  assert.equal(sent[1].method, 'POST');
  assert.deepEqual(sent[1].body.fields, {});
});

test('PromptPresetsBar unifies Moodboard labels, formats singular/plural clip counts, and replaces broken thumbnails with accessible fallbacks', async () => {
  installEditorDom();
  const spec = makeStructuredSpec();
  const clip1 = {id: 'b1', frames: 48, prompt_spec: spec, prompt: compilePromptSpec(spec)};
  const clip2 = {id: 'b2', frames: 48, prompt_spec: spec, prompt: compilePromptSpec(spec)};
  const editor = {
    readOnly: [],
    rawPrompt: false,
    selected: 0,
    selectedIds: new Set(['b1']),
    state: {
      version: 1,
      pictures: [{slot: 'image17', file: {filename: 'missing_ref.png', type: 'input'}, title: 'Broken Ref'}],
      boxes: [clip1, clip2],
    },
    video: () => clip1,
    box: () => clip1,
    tags: () => [],
    host: {
      promptPresetFetch: null,
      viewUrl: (f) => `/view?filename=${f.filename}`,
      undoStep: () => {},
    },
    applyPromptSpec: () => true,
  };

  // Single-clip unified labels
  const singleBar = new PromptPresetsBar(editor);
  singleBar.render();
  assert.equal(singleBar.els.triggerLabel.textContent, 'Moodboards');
  assert.equal(singleBar.els.saveBtn.textContent, 'Save Moodboard');
  assert.equal(singleBar.els.popover.getAttribute('aria-label'), 'Moodboards');
  assert.equal(singleBar.els.searchInput.getAttribute('aria-label'), 'Search moodboards');
  assert.equal(singleBar.els.titleInput.getAttribute('aria-label'), 'Moodboard name');
  assert.equal(singleBar.els.catSelect.getAttribute('aria-label'), 'Moodboard category');
  assert.equal(singleBar.els.descInput.getAttribute('aria-description'), 'Moodboard description');

  // Empty name validation uses Moodboard copy
  singleBar.open('save');
  singleBar.els.titleInput.value = '';
  assert.equal(await singleBar.savePreset(), false);
  assert.equal(singleBar.els.saveStatus.textContent, 'Enter a moodboard name.');

  // Save-grid thumbnail error replaces <img> with fixed-size accessible fallback placeholder
  const findAllNodes = (node, pred) => {
    const out = [];
    if (pred(node)) out.push(node);
    for (const c of node?.childNodes ?? []) out.push(...findAllNodes(c, pred));
    return out;
  };
  const saveImgs = findAllNodes(singleBar.els.mediaGrid, (n) => n.tagName === 'IMG' && n.classList?.contains('h3pf-preset-media-thumb'));
  assert.equal(saveImgs.length, 1);
  saveImgs[0].dispatchEvent({type: 'error'});
  assert.equal(findAllNodes(singleBar.els.mediaGrid, (n) => n.tagName === 'IMG').length, 0);
  const saveFallbacks = findAllNodes(singleBar.els.mediaGrid, (n) => n.classList?.contains('h3pf-preset-media-thumb') && n.classList?.contains('is-fallback'));
  assert.equal(saveFallbacks.length, 1);
  assert.equal(saveFallbacks[0].getAttribute('role'), 'img');
  assert.match(saveFallbacks[0].getAttribute('aria-label'), /Missing style reference: Broken Ref/);
  assert.match(saveFallbacks[0].title, /Missing style reference: Broken Ref/);

  // Browse-list thumbnail error replaces <img> with fixed-size accessible fallback placeholder
  singleBar._presets = [
    {
      id: 'ws_broken',
      title: 'Broken Thumb Look',
      builtin: false,
      fields: {style: '35mm'},
      style_images: [{filename: 'gone.png', title: 'Missing Key', media_url: '/h3c/prompt-presets/ws_broken/media/gone.png'}],
      clip_loras: [],
    },
  ];
  singleBar.open('browse');
  const browseImgs = findAllNodes(singleBar.els.listEl, (n) => n.tagName === 'IMG' && n.classList?.contains('h3pf-preset-thumb'));
  assert.equal(browseImgs.length, 1);
  browseImgs[0].dispatchEvent({type: 'error'});
  assert.equal(findAllNodes(singleBar.els.listEl, (n) => n.tagName === 'IMG').length, 0);
  const browseFallbacks = findAllNodes(singleBar.els.listEl, (n) => n.classList?.contains('h3pf-preset-thumb') && n.classList?.contains('is-fallback'));
  assert.equal(browseFallbacks.length, 1);
  assert.equal(browseFallbacks[0].getAttribute('role'), 'img');
  assert.match(browseFallbacks[0].getAttribute('aria-label'), /Missing style reference: Missing Key/);
  singleBar.destroy();

  // Bulk singular vs plural clip counts in trigger label and Apply tooltip
  const bulkBar = new PromptPresetsBar(editor, {bulk: true});
  bulkBar._presets = [{id: 'ws_1', title: 'Noir', builtin: false, fields: {style: 'Noir'}}];
  bulkBar._open = true;
  bulkBar._renderPopover();
  assert.equal(bulkBar.els.triggerLabel.textContent, 'Apply Moodboard (1 clip)');
  const applyOne = bulkBar.els.listEl.childNodes[0].childNodes[1].childNodes[0];
  assert.equal(applyOne.title, 'Apply "Noir" moodboard to 1 clip');

  editor.selectedIds = new Set(['b1', 'b2']);
  bulkBar.render();
  assert.equal(bulkBar.els.triggerLabel.textContent, 'Apply Moodboard (2 clips)');
  const applyTwo = bulkBar.els.listEl.childNodes[0].childNodes[1].childNodes[0];
  assert.equal(applyTwo.title, 'Apply "Noir" moodboard to 2 clips');
  bulkBar.destroy();
});

test('PromptPresetsBar inline Edit updates workspace moodboard metadata in place via PUT and supports optional clip recapture', async () => {
  installEditorDom();
  const putRequests = [];
  const db = [
    {
      id: 'ws_edit_1',
      title: 'Original Mood',
      category: 'look',
      description: 'First note',
      builtin: false,
      fields: {style: 'Original 35mm'},
      style_images: [{filename: 'stored_ref.png', title: 'Stored Ref', media_url: '/h3c/prompt-presets/ws_edit_1/media/stored_ref.png'}],
      clip_loras: [{name: 'stored.safetensors', strength_model: 0.7, enabled: true}],
    },
  ];
  const mockFetch = async (url, init = {}) => {
    const method = (init.method || 'GET').toUpperCase();
    if (method === 'GET' && url.startsWith('/h3c/prompt-presets')) {
      return {ok: true, json: async () => ({ok: true, presets: db.map(p => structuredClone(p))})};
    }
    if (method === 'PUT' && url.startsWith('/h3c/prompt-presets/')) {
      const id = decodeURIComponent(url.slice('/h3c/prompt-presets/'.length));
      const body = JSON.parse(init.body);
      putRequests.push({id, body});
      const existing = db.find(p => p.id === id);
      const updated = {
        ...existing,
        title: body.title ?? existing.title,
        category: body.category ?? existing.category,
        description: body.description ?? existing.description,
        fields: 'fields' in body ? body.fields : existing.fields,
        style_images: 'style_images' in body ? body.style_images : existing.style_images,
        clip_loras: 'clip_loras' in body ? body.clip_loras : existing.clip_loras,
      };
      db[0] = updated;
      return {ok: true, json: async () => ({ok: true, preset: structuredClone(updated)})};
    }
    return {ok: false, json: async () => ({ok: false, error: 'Not found'})};
  };

  const spec = makeStructuredSpec();
  spec.shots[0].style = 'Recaptured 65mm';
  const clip = {
    id: 'b1',
    frames: 48,
    prompt_spec: spec,
    prompt: compilePromptSpec(spec),
    lora_overrides: [{name: 'fresh_clip.safetensors', strength_model: 0.9, enabled: true}],
  };
  const editor = {
    readOnly: [],
    rawPrompt: false,
    selected: 0,
    state: {
      version: 1,
      pictures: [{slot: 'image17', file: {filename: 'clip_ref.png', type: 'input'}, title: 'Clip Ref'}],
      boxes: [clip],
    },
    video: () => clip,
    box: () => clip,
    tags: () => [],
    host: {promptPresetFetch: mockFetch, viewUrl: (f) => `/view?filename=${f.filename}`, undoStep: () => {}},
    applyPromptSpec: () => true,
  };

  const bar = new PromptPresetsBar(editor);
  bar.render();
  bar._lastPresetTitle = 'Original Mood';
  bar.open('browse');
  await new Promise(r => setTimeout(r, 0));

  // Click Edit on workspace row -> opens inline form pre-filled inside the popover
  const row = bar.els.listEl.childNodes.find(r => r.dataset?.presetId === 'ws_edit_1');
  const editBtn = row.childNodes[1].childNodes[1];
  assert.equal(editBtn.textContent, 'Edit');
  editBtn.click();

  assert.equal(bar._open, true);
  assert.equal(bar._mode, 'edit');
  assert.equal(bar.els.saveForm.hidden, false);
  assert.equal(bar.els.browseWrap.hidden, true);
  assert.equal(bar.els.titleInput.value, 'Original Mood');
  assert.equal(bar.els.catSelect.value, 'look');
  assert.equal(bar.els.descInput.value, 'First note');
  assert.equal(bar.els.confirmSaveBtn.textContent, 'Update moodboard');
  assert.equal(bar.els.recaptureWrap.hidden, false);
  assert.equal(bar.els.recaptureCheck.checked, false);
  assert.equal(bar.els.checksWrap.hidden, true);

  // Cancel in edit mode returns to browse without closing popover
  bar.els.cancelSaveBtn.click();
  assert.equal(bar._open, true);
  assert.equal(bar._mode, 'browse');

  // Re-open Edit and save metadata-only rename -> PUT omits fields, style_images, clip_loras
  bar.els.listEl.childNodes.find(r => r.dataset?.presetId === 'ws_edit_1').childNodes[1].childNodes[1].click();
  bar.els.titleInput.value = 'Renamed Mood';
  bar.els.catSelect.value = 'lighting';
  bar.els.descInput.value = 'Updated description';
  assert.equal(await bar.savePreset(), true);

  assert.equal(putRequests.length, 1);
  assert.equal(putRequests[0].id, 'ws_edit_1');
  assert.equal(putRequests[0].body.title, 'Renamed Mood');
  assert.equal(putRequests[0].body.category, 'lighting');
  assert.equal(putRequests[0].body.description, 'Updated description');
  assert.equal('fields' in putRequests[0].body, false);
  assert.equal('style_images' in putRequests[0].body, false);
  assert.equal('clip_loras' in putRequests[0].body, false);
  assert.equal(db.length, 1, 'Inline edit must not duplicate the moodboard');
  assert.equal(db[0].style_images.length, 1, 'Stored style images preserved on metadata edit');
  assert.equal(db[0].clip_loras[0].name, 'stored.safetensors', 'Stored LoRAs preserved on metadata edit');
  assert.equal(bar._lastPresetTitle, 'Renamed Mood');
  assert.equal(bar._mode, 'browse');

  // Re-open Edit and enable recapture -> overwrites fields, style_images, clip_loras from active clip
  bar.els.listEl.childNodes.find(r => r.dataset?.presetId === 'ws_edit_1').childNodes[1].childNodes[1].click();
  bar.els.recaptureCheck.checked = true;
  bar.els.recaptureCheck.dispatchEvent({type: 'change'});
  assert.equal(bar.els.checksWrap.hidden, false);
  assert.equal(bar.els.loraSection.hidden, false);
  assert.equal(await bar.savePreset(), true);

  assert.equal(putRequests.length, 2);
  assert.equal(putRequests[1].body.fields.style, 'Recaptured 65mm');
  assert.equal(putRequests[1].body.clip_loras[0].name, 'fresh_clip.safetensors');
  assert.equal(db.length, 1);
  bar.destroy();
});
