import test from 'node:test';
import assert from 'node:assert/strict';
import {findAll, installDom} from './fake_dom.mjs';
import {ComboField, createComboField} from '../../web/h3c_combo_field.mjs';
import {
  LIGHTING_ATMOSPHERE,
  SOUNDSCAPE,
  DIALOGUE_DELIVERY,
  CHARACTER_VOICE,
  VISUAL_STYLE,
  TIMED_TEXT_LOOKS,
  JOIN_BRIDGE_CUE,
} from '../../web/h3c_presets.mjs';
import {DialoguePanel} from '../../web/h3c_dialogue.mjs';
import {CastPage} from '../../web/h3c_cast.mjs';
import {AudioLanes} from '../../web/h3c_audio_lanes.mjs';
import {BridgePanel} from '../../web/h3c_bridges.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';

installDom();

function keyEvent(key, extra = {}) {
  let prevented = false;
  let stopped = false;
  let immediateStopped = false;
  return {
    type: 'keydown',
    key,
    bubbles: true,
    ctrlKey: false,
    metaKey: false,
    altKey: false,
    preventDefault() { prevented = true; },
    stopPropagation() { stopped = true; },
    stopImmediatePropagation() { immediateStopped = true; stopped = true; },
    get defaultPrevented() { return prevented; },
    get propagationStopped() { return stopped; },
    get immediatePropagationStopped() { return immediateStopped; },
    ...extra,
  };
}

test('ComboField preserves custom text, navigates by keyboard without leaking shortcuts, and handles multi-pick and read-only', () => {
  // 1. Typing arbitrary custom text fires onChange with exact string and never snaps back on blur.
  const seen = [];
  const lighting = new ComboField({
    label: 'Lighting',
    options: LIGHTING_ATMOSPHERE,
    placeholder: 'Pick or type lighting',
    onChange: (value) => seen.push(value),
  });
  assert.equal(lighting.root.tagName, 'DIV');
  assert.ok(lighting.root.classList.contains('h3cf'));
  assert.equal(lighting.input.getAttribute('role'), 'combobox');
  assert.equal(lighting.list.getAttribute('role'), 'listbox');
  assert.equal(lighting.input.getAttribute('aria-controls'), lighting.list.id);

  lighting.input.value = 'Handheld @image1, flickering neon';
  lighting.input.fire('input');
  assert.equal(seen.at(-1), 'Handheld @image1, flickering neon');
  lighting.input.fire('blur');
  assert.equal(lighting.input.value, 'Handheld @image1, flickering neon');
  assert.equal(lighting.value, 'Handheld @image1, flickering neon');
  assert.equal(lighting.list.hidden, true);
  assert.equal(lighting.input.getAttribute('aria-expanded'), 'false');

  // 2. Typing "sunset" filters options by hint ("Golden hour — warm low sunset light"); ArrowDown + Enter selects "Golden hour"; Escape closes listbox.
  lighting.input.value = 'sunset';
  lighting.input.fire('input');
  assert.equal(lighting.list.hidden, false);
  assert.equal(lighting.input.getAttribute('aria-expanded'), 'true');
  const matches = lighting.list.children.filter((node) => node.getAttribute('role') === 'option');
  assert.ok(matches.length >= 1);
  assert.ok(matches.some((node) => node.textContent.includes('Golden hour') && node.textContent.toLowerCase().includes('sunset')));

  const down = keyEvent('ArrowDown');
  lighting.input.dispatchEvent(down);
  assert.equal(down.defaultPrevented, true);
  assert.equal(lighting.input.getAttribute('aria-activedescendant'), matches[0].id);

  const enter = keyEvent('Enter');
  lighting.input.dispatchEvent(enter);
  assert.equal(enter.defaultPrevented, true);
  assert.equal(lighting.input.value, 'Golden hour');
  assert.equal(seen.at(-1), 'Golden hour');
  assert.equal(lighting.list.hidden, true);
  assert.equal(lighting.input.getAttribute('aria-expanded'), 'false');
  assert.equal(lighting.input.getAttribute('aria-activedescendant'), null);

  lighting.open();
  assert.equal(lighting.list.hidden, false);
  const esc = keyEvent('Escape');
  lighting.input.dispatchEvent(esc);
  assert.equal(esc.defaultPrevented, true);
  assert.equal(lighting.list.hidden, true);
  assert.equal(lighting.input.getAttribute('aria-expanded'), 'false');

  // 3. Keydown for Space / 'j' / 's' while input focused does not propagate as Studio transport shortcut.
  const studioShell = document.createElement('div');
  studioShell.append(lighting.root);
  const leaked = [];
  studioShell.addEventListener('keydown', (event) => {
    if (!event.propagationStopped && document.activeElement !== lighting.input) leaked.push(event.key);
  });
  document.activeElement = lighting.input;
  for (const key of [' ', 'j', 's', 'k', 'l', 'Delete']) {
    const evt = keyEvent(key);
    lighting.input.dispatchEvent(evt);
    assert.equal(document.activeElement, lighting.input);
    assert.equal(evt.propagationStopped, true, `expected ${JSON.stringify(key)} to stop propagation`);
  }
  assert.deepEqual(leaked, []);
  document.activeElement = null;

  // 4. multi: true appends second pick with ", " and ignores duplicate pick ("Rain on window/street").
  const multiChanges = [];
  const sound = createComboField({
    ariaLabel: 'Soundscape',
    options: SOUNDSCAPE,
    multi: true,
    onChange: (value) => multiChanges.push(value),
  });
  sound.open();
  const pickOption = (label) => {
    const item = sound.list.children.find((node) => node.textContent.includes(label));
    assert.ok(item, `missing option ${label}`);
    item.click();
  };
  pickOption('Rain on window/street');
  assert.equal(sound.input.value, 'Rain on window/street');

  sound.open();
  pickOption('Wind & leaves');
  assert.equal(sound.input.value, 'Rain on window/street, Wind & leaves');

  sound.open();
  pickOption('Rain on window/street');
  assert.equal(sound.input.value, 'Rain on window/street, Wind & leaves');
  assert.equal(multiChanges.at(-1), 'Rain on window/street, Wind & leaves');

  // 5. setDisabled(true) prevents opening listbox and sets input.disabled = true.
  sound.setDisabled(true);
  assert.equal(sound.input.disabled, true);
  sound.open();
  assert.equal(sound.list.hidden, true);
  assert.equal(sound.input.getAttribute('aria-expanded'), 'false');

  sound.setDisabled(false);
  assert.equal(sound.input.disabled, false);
  sound.open();
  assert.equal(sound.list.hidden, false);

  lighting.destroy();
  sound.destroy();
});

test('ComboField supports ArrowUp, setOptions, setValue, and custom value vs label mapping', () => {
  const values = [];
  const field = createComboField({
    ariaLabel: 'Scope',
    options: [
      {label: 'First frame', hint: 'anchors opening frame match', value: 'first frame'},
      {label: 'Last frame', hint: 'anchors closing frame match', value: 'last frame'},
    ],
    onChange: (value) => values.push(value),
  });
  field.setValue('custom');
  assert.equal(field.input.value, 'custom');
  assert.deepEqual(values, []);

  field.open();
  field.input.dispatchEvent(keyEvent('ArrowUp'));
  field.input.dispatchEvent(keyEvent('Enter'));
  assert.equal(field.input.value, 'last frame');
  assert.deepEqual(values, ['last frame']);

  field.setOptions([{label: 'Only choice', hint: 'single curated option'}]);
  field.open();
  assert.equal(field.list.children.length, 1);
  field.list.children[0].click();
  assert.equal(field.input.value, 'Only choice');
  field.destroy();
});

test('Dialogue, Cast, AudioLanes, and Bridges mount ComboField on curated fields while keeping free-text fields as textareas', () => {
  const wav = {type: 'input', filename: 'line.wav', subfolder: ''};
  const state = model.parseState(JSON.stringify({
    version: 1,
    prompt: 'A street.',
    boxes: [
      {id: 'a', frames: 107, prompt: 'One.', seed: 1},
      {id: 'b', frames: 107, prompt: 'Two.', seed: 2, cut: true},
    ],
    bridges: [{before: 'b', frames: 29, seed: 7, prompt: ''}],
    audio_clips: [{slot: 'audio1', file: wav, title: 'Line', start: 0, source_start: 0, duration: 8, source_duration: 10, description: ''}],
    timed_text: {
      version: 1,
      source_name: 'whisper.json',
      source_sha256: 'a'.repeat(64),
      enabled: true,
      sync_audio: false,
      audio_slot: 'audio1',
      start: 0,
      source_start: 0,
      duration: 8,
      direction: '',
      cues: [{id: 't1', start: 0, end: 1, text: 'Hi'}],
    },
    dialogue: {version: 1, cues: [{id: 'c1', recording: {slot: 'audio1', file: wav}, start: 1, end: 2, text: 'Hello.', speaker: 'Mara', portrayal: 'on_screen'}]},
    bible: {entities: [{id: 'e1', kind: 'character', name: 'Mara', pictures: [], looks: [], description: 'Tall coat.'}], style: {look: ''}},
  }));
  const editor = {
    state,
    selected: 1,
    stale: false,
    status: {ok: true, boxes: [{id: 'a', status: 'done'}, {id: 'b', status: 'done'}], bridges: [{box: 'b', mode: 'insert', status: 'next'}]},
    queuing: false,
    commits: 0,
    typedCalls: 0,
    host: {
      connected: () => ({audios: [], images: [], videos: []}),
      context: () => 25,
      viewUrl: (f) => `/view?filename=${f.filename}`,
      bible: async () => ({ok: true}),
    },
    box() { return this.state.boxes[this.selected]; },
    statusOf(box) { return this.status.boxes.find((b) => b.id === box?.id); },
    bridgeStatusOf(id) { return this.status.bridges.find((b) => b.box === id); },
    referenceOptions() { return []; },
    renderCastChips() {},
    renderRefmods() {},
    commit() { this.commits += 1; },
    typed() { this.typedCalls += 1; },
    inspect() {},
    inspectClip() {},
  };

  // Dialogue: delivery is ComboField, words stays textarea.
  const dialoguePanel = new DialoguePanel(editor);
  dialoguePanel.render();
  const deliveryInputs = findAll(dialoguePanel.root, (n) => n.getAttribute('role') === 'combobox');
  assert.ok(deliveryInputs.length >= 2, 'cue row and draft row mount delivery ComboField');
  const cueWords = findAll(dialoguePanel.list, (n) => n.getAttribute('aria-label') === 'Cue c1 words')[0];
  assert.equal(cueWords.tagName, 'TEXTAREA');

  // Cast: bible.style and entity voice are ComboFields, entity description stays textarea.
  const castPage = new CastPage(editor);
  castPage.render();
  const styleCombo = findAll(castPage.root, (n) => n.getAttribute('aria-label') === 'Style of every clip')[0];
  const voiceCombo = findAll(castPage.root, (n) => n.getAttribute('aria-label') === 'Mara voice')[0];
  const descArea = findAll(castPage.root, (n) => n.getAttribute('aria-label') === 'Mara description')[0];
  assert.equal(styleCombo.getAttribute('role'), 'combobox');
  assert.equal(voiceCombo.getAttribute('role'), 'combobox');
  assert.equal(descArea.tagName, 'TEXTAREA');
  castPage.destroy();

  // AudioLanes: audio description (multi) and timed text direction are ComboFields.
  const create = document.createElement;
  document.createElement = (tag) => {
    const node = create(tag);
    if (tag === 'audio') node.pause = () => {};
    return node;
  };
  try {
    const lanes = new AudioLanes(editor);
    lanes.settings.querySelector = (tag) => findAll(lanes.settings, (n) => n.tagName === tag.toUpperCase())[0] ?? null;
    lanes.renderSettings();
    lanes.renderText();
    const audioDesc = findAll(lanes.settings, (n) => n.getAttribute('aria-label') === 'Audio description for @audio1')[0];
    const textDir = findAll(lanes.textSettings, (n) => n.getAttribute('aria-label') === 'Text direction')[0];
    assert.equal(audioDesc.getAttribute('role'), 'combobox');
    assert.equal(textDir.getAttribute('role'), 'combobox');
    lanes.audioDescriptionCombo.open();
    lanes.audioDescriptionCombo.list.children[0].click();
    lanes.audioDescriptionCombo.open();
    lanes.audioDescriptionCombo.list.children[1].click();
    assert.equal(state.audio_clips[0].description, `${SOUNDSCAPE[0].value}, ${SOUNDSCAPE[1].value}`);
    lanes.textDirectionCombo.open();
    lanes.textDirectionCombo.list.children[0].click();
    assert.equal(state.timed_text.direction, TIMED_TEXT_LOOKS[0].value);
  } finally {
    document.createElement = create;
  }

  // Bridges: bridge.prompt is ComboField with JOIN_BRIDGE_CUE.
  const bridgePanel = new BridgePanel(editor);
  bridgePanel.render();
  assert.equal(bridgePanel.promptEl.getAttribute('role'), 'combobox');
  bridgePanel.promptCombo.open();
  assert.equal(bridgePanel.promptCombo.list.children.length, JOIN_BRIDGE_CUE.length);
  bridgePanel.promptCombo.list.children[0].click();
  assert.equal(state.bridges[0].prompt, JOIN_BRIDGE_CUE[0].value);
  bridgePanel.destroy();

  // Ensure imported preset constants are non-empty.
  assert.ok(DIALOGUE_DELIVERY.length && CHARACTER_VOICE.length && VISUAL_STYLE.length && TIMED_TEXT_LOOKS.length);
});

test('ComboField option hint CSS meets WCAG AA contrast and tints active/hover hints from teal hue', () => {
  const field = createComboField({ariaLabel: 'Style', options: VISUAL_STYLE});
  const style = document.getElementById('h3cf-style');
  assert.ok(style, 'h3cf-style stylesheet must be injected');
  assert.match(style.textContent, /\.h3cf-opt-hint\s*\{[^}]*var\(--h3m-ink-muted,\s*#9595A3\)/);
  assert.match(style.textContent, /\.h3cf-item:hover \.h3cf-opt-hint,\s*\.h3cf-item\.is-active \.h3cf-opt-hint\s*\{[^}]*color:\s*#C2DCD9/);
  field.destroy();
});

test('DialoguePanel delivery uses debounced typed() per keystroke and commits on change', () => {
  const wav = {type: 'input', filename: 'line.wav', subfolder: ''};
  const state = model.parseState(JSON.stringify({
    version: 1,
    boxes: [{id: 'a', frames: 107, prompt: 'One.', seed: 1}],
    audio_clips: [{slot: 'audio1', file: wav, title: 'Line', start: 0, source_start: 0, duration: 8, source_duration: 10}],
    dialogue: {version: 1, cues: [{id: 'c1', recording: {slot: 'audio1', file: wav}, start: 1, end: 2, text: 'Hello.', speaker: 'Mara', portrayal: 'on_screen'}]},
  }));
  const editor = {
    state,
    selected: 0,
    stale: false,
    status: {ok: true, boxes: [{id: 'a', status: 'done'}]},
    commits: 0,
    typedCalls: 0,
    host: {context: () => 25, viewUrl: (f) => `/view?filename=${f.filename}`},
    commit() { this.commits += 1; },
    typed() { this.typedCalls += 1; },
  };
  const panel = new DialoguePanel(editor);
  panel.render();
  const deliveryInput = findAll(panel.list, (n) => n.getAttribute('aria-label') === 'Cue c1 delivery')[0];
  assert.ok(deliveryInput);
  deliveryInput.value = 'Quiet & intimate';
  deliveryInput.fire('input');
  assert.equal(state.dialogue.cues[0].delivery, 'Quiet & intimate');
  assert.equal(editor.typedCalls, 1);
  assert.equal(editor.commits, 0, 'typing in delivery must not call commit() per keystroke');
  deliveryInput.fire('change');
  assert.equal(editor.commits, 1, 'change event commits delivery');
  panel.destroy();
});

test('ComboField binds document pointerdown listener only while open and AudioLanes.destroy cleans up combos', () => {
  const listeners = new Set();
  const prevAdd = document.addEventListener;
  const prevRemove = document.removeEventListener;
  document.addEventListener = (type, fn) => { if (type === 'pointerdown') listeners.add(fn); };
  document.removeEventListener = (type, fn) => { if (type === 'pointerdown') listeners.delete(fn); };
  try {
    const field = createComboField({ariaLabel: 'Lighting', options: LIGHTING_ATMOSPHERE});
    assert.equal(listeners.size, 0, 'closed ComboField must not hold document pointerdown listener');
    field.open();
    assert.equal(listeners.size, 1, 'open ComboField binds document pointerdown listener');
    field.close();
    assert.equal(listeners.size, 0, 'closing ComboField detaches document pointerdown listener');
    field.open();
    assert.equal(listeners.size, 1);
    field.destroy();
    assert.equal(listeners.size, 0, 'destroy detaches document pointerdown listener');

    const wav = {type: 'input', filename: 'line.wav', subfolder: ''};
    const state = model.parseState(JSON.stringify({
      version: 1,
      boxes: [{id: 'a', frames: 107, prompt: 'One.', seed: 1}],
      audio_clips: [{slot: 'audio1', file: wav, title: 'Line', start: 0, source_start: 0, duration: 8, source_duration: 10}],
      timed_text: {
        version: 1,
        source_name: 'whisper.json',
        source_sha256: 'a'.repeat(64),
        enabled: true,
        sync_audio: false,
        audio_slot: 'audio1',
        start: 0,
        source_start: 0,
        duration: 8,
        direction: '',
        cues: [{id: 't1', start: 0, end: 1, text: 'Hi'}],
      },
    }));
    const editor = {
      state,
      selected: 0,
      host: {connected: () => ({audios: []}), context: () => 25, viewUrl: () => '/a.wav'},
      commit() {},
      typed() {},
      inspect() {},
      inspectClip() {},
    };
    const create = document.createElement;
    document.createElement = (tag) => {
      const node = create(tag);
      if (tag === 'audio') node.pause = () => {};
      return node;
    };
    try {
      const lanes = new AudioLanes(editor);
      lanes.settings.querySelector = (tag) => findAll(lanes.settings, (n) => n.tagName === tag.toUpperCase())[0] ?? null;
      lanes.renderSettings();
      lanes.renderText();
      lanes.audioDescriptionCombo.open();
      lanes.textDirectionCombo.open();
      assert.equal(listeners.size, 2);
      lanes.destroy();
      assert.equal(listeners.size, 0, 'AudioLanes.destroy() must clean up open ComboFields');
    } finally {
      document.createElement = create;
    }
  } finally {
    document.addEventListener = prevAdd;
    document.removeEventListener = prevRemove;
  }
});
