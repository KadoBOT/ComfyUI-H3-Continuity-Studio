import test from 'node:test';
import assert from 'node:assert/strict';

import {installDom} from '../web/fake_dom.mjs';
import {
  BUILTIN_PROMPT_PRESETS,
  applyPresetToLegacyPrompt,
  applyPresetToSpec,
  extractPresetFieldsFromClip,
  filterPresets,
  presetFieldBadges,
} from '../../web/h3c_prompt_presets.mjs';
import {compilePromptSpec, createEmptyPromptSpec} from '../../web/h3c_prompt_spec.mjs';
import {PromptFormPanel} from '../../web/h3c_prompt_form.mjs';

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

test('PromptFormPanel saves, persists across reload, applies with single undo, deletes, and respects readOnly', async () => {
  installDom();
  const db = [];
    const mockFetch = async (url, init = {}) => {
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

    const form = new PromptFormPanel(editor);
    form.render();
    const bar = form._shell.presetsBar;

    // Save preset from Clip 1
    bar.saveBtn.click();
    assert.equal(bar.popover.hidden, false);
    assert.equal(bar.saveForm.hidden, false);
    bar.titleInput.value = 'My Golden Look';
    const saved = await form._handleSavePreset();
    assert.equal(saved, true);
    assert.equal(db.length, 1);
    assert.equal(db[0].title, 'My Golden Look');

    // Simulate reload: fresh PromptFormPanel instance on Clip 2
    activeVideo = clip2;
    editor.selected = 1;
    const reloaded = new PromptFormPanel(editor);
    reloaded.render();
    await reloaded._refreshPresets({force: true});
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
    reloaded._openPresetsPopover('browse');
    assert.equal(reloaded._shell.presetsBar.popover.hidden, false);
    assert.equal(reloaded._shell.presetsBar.saveBtn.disabled, true);
    assert.equal(reloaded.applyPreset(found), false);

    // Unlock and delete workspace preset
    editor.readOnly = [];
    reloaded.render();
    const deleted = await reloaded._handleDeletePreset(found);
    assert.equal(deleted, true);
    assert.equal(db.length, 0);
});
