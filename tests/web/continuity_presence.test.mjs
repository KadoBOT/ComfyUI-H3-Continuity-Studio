import test from 'node:test';
import assert from 'node:assert/strict';
import { findAll, installDom } from './fake_dom.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
import { EditHistory } from '../../web/h3c_history.mjs';
import { PromptFormPanel } from '../../web/h3c_prompt_form.mjs';
import { TimelineEditor } from '../../web/h3c_timeline_editor.mjs';
import { Studio } from '../../web/h3c_studio.mjs';
import { icon } from '../../web/h3c_icons.mjs';
import {
  compilePromptSpec,
  createEmptyPromptSpec,
  lintPromptSpec,
  normalizePromptSpec,
} from '../../web/h3c_prompt_spec.mjs';
import {
  addEntranceCueToShot1,
  analyzeClipContinuityPresence,
  applyContinuityQuickFix,
  carryPlaceAndCastFromPrevious,
  enableContinuityMemory,
  extractClipPresence,
  renderContinuityPresenceBar,
  switchJoinToNewScene,
} from '../../web/h3c_continuity_presence.mjs';

function makeBible() {
  return {
    next: 5,
    entities: [
      { id: 'e1', kind: 'place', name: 'Sunlit Kitchen', pictures: ['image1'], description: 'Warm sunlit kitchen with oak counter', looks: [] },
      { id: 'e2', kind: 'character', name: 'Marcus Cole', pictures: ['image2'], description: 'Marcus Cole, a chef in a linen apron', looks: [] },
      { id: 'e3', kind: 'character', name: 'Elena Vance', aliases: ['Detective Vance'], pictures: ['image3'], description: 'Elena Vance, a woman in a navy coat', looks: [] },
      { id: 'e4', kind: 'place', name: 'Rainy Alley', pictures: ['image4'], description: 'Narrow cobblestone alley at dusk', looks: [] },
    ],
  };
}

function makeSpec({ defs = [], action1 = '', camMove1 = '', shots = null, summary = '' } = {}) {
  const spec = createEmptyPromptSpec();
  spec.summary = summary;
  spec.subject_definitions = defs;
  if (shots) {
    spec.shots = shots;
  } else {
    spec.shots[0].action_chain.primary_action = action1;
    spec.shots[0].camera_chain.movement = camMove1;
  }
  return normalizePromptSpec(spec);
}

function makeTwoClipState({
  bible = makeBible(),
  clip1 = {},
  clip2 = {},
} = {}) {
  const spec1 = clip1.prompt_spec ?? makeSpec({
    defs: [{ target: '<Subject 1>', description: 'Marcus Cole, a chef in a linen apron', sources: [{ slot: 'image2', role: 'appearance' }] }],
    action1: '<Subject 1> chops herbs at the oak counter.',
  });
  const spec2 = clip2.prompt_spec === null
    ? undefined
    : (clip2.prompt_spec ?? makeSpec({
      defs: [{ target: '<Subject 1>', description: 'Marcus Cole, a chef in a linen apron', sources: [{ slot: 'image2', role: 'appearance' }] }],
      action1: '<Subject 1> stirs a simmering pot.',
    }));

  return {
    requires: [
      ...(spec1 || spec2 ? ['structured-prompts-1'] : []),
    ],
    bible,
    pictures: [
      { slot: 'image1', file: { filename: 'kitchen.png', type: 'input', subfolder: '' } },
      { slot: 'image2', file: { filename: 'marcus.png', type: 'input', subfolder: '' } },
      { slot: 'image3', file: { filename: 'elena.png', type: 'input', subfolder: '' } },
      { slot: 'image4', file: { filename: 'alley.png', type: 'input', subfolder: '' } },
    ],
    boxes: [
      {
        id: 'c1',
        frames: 56,
        seed: 11,
        cut: false,
        memory: 'off',
        schedule: { place: 'e1', entities: ['e2'] },
        cast: { '<Subject 1>': 'e2' },
        ...(spec1 ? { prompt_spec: spec1, prompt: compilePromptSpec(spec1) } : { prompt: clip1.prompt ?? '' }),
        ...clip1,
        ...(clip1.prompt_spec ? { prompt: compilePromptSpec(clip1.prompt_spec) } : {}),
      },
      {
        id: 'c2',
        frames: 51,
        seed: 22,
        cut: false,
        memory: 'scene',
        schedule: { place: 'e1', entities: ['e2'] },
        cast: { '<Subject 1>': 'e2' },
        ...(spec2 ? { prompt_spec: spec2, prompt: compilePromptSpec(spec2) } : { prompt: clip2.prompt ?? '' }),
        ...clip2,
        ...(clip2.prompt_spec ? { prompt: compilePromptSpec(clip2.prompt_spec) } : {}),
      },
    ],
  };
}

function setupStudioDom() {
  installDom();
  const body = document.createElement('body');
  const docEl = document.createElement('html');
  document.body = body;
  document.documentElement = docEl;
  const proto = Object.getPrototypeOf(document.createElement('div'));
  Object.defineProperty(proto, 'isConnected', {
    configurable: true,
    get() {
      for (let cur = this; cur; cur = cur.parentNode) {
        if (cur === document.body || cur === document.head) return true;
      }
      return false;
    },
  });
  proto.getBoundingClientRect ??= () => ({ left: 0, top: 0, right: 1200, bottom: 700, width: 1200, height: 700 });
  proto.getClientRects ??= () => [proto.getBoundingClientRect()];
  proto.setCustomValidity ??= () => {};
  proto.checkValidity ??= () => true;
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', { get: () => ({ valid: true }) });
  proto.focus = function focus() { document.activeElement = this; };
  proto.blur = function blur() { if (document.activeElement === this) document.activeElement = null; };
  proto.insertBefore ??= function insertBefore(node, ref) {
    node.remove();
    const at = ref ? this.childNodes.indexOf(ref) : -1;
    if (at >= 0) this.childNodes.splice(at, 0, node);
    else this.childNodes.push(node);
    node.parentNode = this;
    return node;
  };
  proto.click = function click() {
    if (!this.disabled) {
      this.dispatchEvent({ type: 'click', target: this, bubbles: true, button: 0, preventDefault() {}, stopPropagation() {} });
    }
  };
  proto.matches = function matches(selector) {
    const tag = this.tagName?.toLowerCase() ?? '';
    return selector.split(',').some((raw) => {
      const s = raw.trim();
      if (!s) return false;
      let rest = s;
      const attrs = [];
      rest = rest.replace(/\[([^\]=]+)(?:=(?:"([^"]*)"|'([^']*)'|([^\]]*)))?\]/g, (_, name, v1, v2, v3) => {
        attrs.push([name.trim(), v1 ?? v2 ?? v3 ?? null]);
        return '';
      });
      const classes = [];
      rest = rest.replace(/\.([a-zA-Z0-9_-]+)/g, (_, cls) => {
        classes.push(cls);
        return '';
      });
      const wantTag = rest.trim().toLowerCase();
      if (wantTag && wantTag !== '*' && wantTag !== tag) return false;
      for (const cls of classes) if (!this.classList?.contains(cls)) return false;
      for (const [name, expected] of attrs) {
        const actual = this.getAttribute?.(name);
        if (actual == null) return false;
        if (expected !== null && actual !== expected) return false;
      }
      return Boolean(wantTag || classes.length || attrs.length);
    });
  };
  proto.closest = function closest(selector) {
    for (let cur = this; cur; cur = cur.parentNode) if (cur.matches?.(selector)) return cur;
    return null;
  };
  proto.querySelectorAll = function querySelectorAll(selector) {
    const parts = selector.split(',').map((p) => p.trim()).filter(Boolean);
    return findAll(this, (node) => node !== this && parts.some((p) => node.matches?.(p)));
  };
  proto.querySelector = function querySelector(selector) { return this.querySelectorAll(selector)[0] ?? null; };
  proto.scrollIntoView ??= () => {};
  proto.pause ??= () => {};
  proto.play ??= () => Promise.resolve();
  proto.load ??= () => {};
  const patchStyle = (node) => {
    node.style.setProperty = function setProperty(k, v) { this[k] = v; };
    node.style.removeProperty = function removeProperty(k) { delete this[k]; };
    return node;
  };
  patchStyle(body);
  patchStyle(docEl);
  const origCreate = document.createElement.bind(document);
  document.createElement = (tag) => patchStyle(origCreate(tag));
  document.addEventListener ??= () => {};
  document.removeEventListener ??= () => {};
  globalThis.window = globalThis;
  globalThis.addEventListener ??= () => {};
  globalThis.removeEventListener ??= () => {};
  globalThis.innerWidth = 1440;
  globalThis.innerHeight = 900;
  globalThis.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  globalThis.MutationObserver = class { observe() {} disconnect() {} };
  const store = new Map();
  globalThis.localStorage = {
    getItem: (k) => store.get(k) ?? null,
    setItem: (k, v) => store.set(k, String(v)),
  };
  globalThis.CustomEvent ??= class CustomEvent {
    constructor(type, init = {}) {
      this.type = type;
      this.bubbles = Boolean(init.bubbles);
      this.detail = init.detail;
    }
    preventDefault() {}
    stopPropagation() {}
  };
}

test('inactive on Clip 1, new_scene joins, secondary layers, and null/empty timelines', () => {
  assert.equal(analyzeClipContinuityPresence(null, 0).active, false);
  assert.equal(analyzeClipContinuityPresence({ boxes: [] }, 0).active, false);

  const state = makeTwoClipState({
    clip2: { cut: true, new_scene: true },
  });
  assert.equal(analyzeClipContinuityPresence(state, 0).active, false, 'Clip 1 has no preceding clip');
  assert.equal(analyzeClipContinuityPresence(state, 1).active, false, 'new_scene join intentionally resets scene continuity');

  state.boxes[1].new_scene = false;
  assert.equal(analyzeClipContinuityPresence(state, 1, { layerId: 'layer2' }).active, false, 'Secondary angle layer stays inactive');

  installDom();
  const mount = document.createElement('div');
  const editor = { state, selected: 0, readOnly: [] };
  renderContinuityPresenceBar(mount, editor, { boxIndex: 0 });
  assert.equal(mount.hidden, true);

  // Blank clips with no cast, no place, and no warnings remain visually hidden
  const blankState = {
    boxes: [
      { id: 'b1', frames: 56, seed: 1, cut: false, prompt: '' },
      { id: 'b2', frames: 51, seed: 2, cut: false, memory: 'scene', prompt: '' },
    ],
  };
  const blankRes = renderContinuityPresenceBar(mount, { state: blankState, selected: 1, readOnly: [] }, { boxIndex: 1 });
  assert.equal(blankRes.active, true);
  assert.equal(blankRes.hasContent, false);
  assert.equal(mount.hidden, true);
});

test('detects Carried On-Set vs Unannounced Pop-In vs Announced Entrance across schedule, cast, @image, <Subject N>, and aliases', () => {
  // 1. Carried On-Set (clean continuation)
  const cleanState = makeTwoClipState();
  const clean = analyzeClipContinuityPresence(cleanState, 1);
  assert.equal(clean.active, true);
  assert.equal(clean.place.status, 'carried');
  assert.equal(clean.place.current.name, 'Sunlit Kitchen');
  assert.deepEqual(clean.carried.map((c) => c.name), ['Marcus Cole']);
  assert.equal(clean.entering.length, 0);
  assert.equal(clean.dropped.length, 0);
  assert.equal(clean.warnings.length, 0);

  // 2. Unannounced Pop-In via alias in prompt text ("Detective Vance") without scheduling or entrance cue!
  const aliasPopState = makeTwoClipState({
    clip2: {
      prompt_spec: makeSpec({
        defs: [{ target: '<Subject 1>', description: 'Marcus Cole, a chef in a linen apron', sources: [{ slot: 'image2', role: 'appearance' }] }],
        action1: '<Subject 1> stirs the pot while Detective Vance sits at the kitchen island.',
      }),
    },
  });
  const aliasPop = analyzeClipContinuityPresence(aliasPopState, 1);
  assert.deepEqual(aliasPop.carried.map((c) => c.name), ['Marcus Cole']);
  assert.deepEqual(aliasPop.unannounced.map((u) => u.name), ['Elena Vance']);
  assert.ok(aliasPop.warnings.some((w) => w.code === 'unannounced_pop_in'));
  assert.ok(aliasPop.fixes.some((f) => f.id === 'add_entrance_cue'));
  assert.ok(aliasPop.fixes.some((f) => f.id === 'switch_new_scene'));

  // 3. Clause-attribution precision: carried Marcus "walks in" while Elena sits already there -> Elena is STILL unannounced!
  const falseFriendState = makeTwoClipState({
    clip2: {
      prompt_spec: makeSpec({
        defs: [{ target: '<Subject 1>', description: 'Marcus Cole, a chef in a linen apron', sources: [{ slot: 'image2', role: 'appearance' }] }],
        action1: 'Marcus walks in from the pantry, and Elena sits reading at the table.',
      }),
    },
  });
  const falseFriend = analyzeClipContinuityPresence(falseFriendState, 1);
  assert.deepEqual(falseFriend.unannounced.map((u) => u.name), ['Elena Vance']);

  // 4. Announced Entrance via physical entrance cue ("walks in" / "door opens" / "camera pans to reveal")
  for (const cueAction of [
    'Elena walks in through the doorway and greets <Subject 1>.',
    'The kitchen door opens, and Detective Vance steps into frame.',
    '<Subject 1> turns toward the hall as the camera pans right to reveal Elena.',
  ]) {
    const announcedState = makeTwoClipState({
      clip2: {
        schedule: { place: 'e1', entities: ['e2', 'e3'] },
        prompt_spec: makeSpec({
          defs: [{ target: '<Subject 1>', description: 'Marcus Cole, a chef in a linen apron', sources: [{ slot: 'image2', role: 'appearance' }] }],
          action1: cueAction,
        }),
      },
    });
    const res = analyzeClipContinuityPresence(announcedState, 1);
    assert.equal(res.entering.length, 1, `Expected 1 entering entity for "${cueAction}"`);
    assert.equal(res.entering[0].announced, true, `Expected announced=true for "${cueAction}"`);
    assert.equal(res.unannounced.length, 0, `Expected 0 unannounced pop-ins for "${cueAction}"`);
    assert.equal(res.warnings.some((w) => w.code === 'unannounced_pop_in'), false);
  }

  // 5. Unowned @imageN slot pop-in on a non-bible timeline
  const rawSlotState = {
    bible: null,
    pictures: [
      { slot: 'image1', file: { filename: 'hero.png', type: 'input', subfolder: '' } },
      { slot: 'image2', title: 'Mysterious Courier', file: { filename: 'courier.png', type: 'input', subfolder: '' } },
    ],
    boxes: [
      { id: 'c1', frames: 56, seed: 1, cut: false, prompt: 'subject_definitions:\n<Subject 1> is a lone mechanic; appearance reference: @image1\n\ndetailed_description:\n[Shot 1] <Subject 1> repairs an engine.' },
      { id: 'c2', frames: 51, seed: 2, cut: false, memory: 'scene', prompt: 'subject_definitions:\n<Subject 1> is a lone mechanic; appearance reference: @image1\n<Subject 2> is a courier in a leather jacket; appearance reference: @image2\n\ndetailed_description:\n[Shot 1] <Subject 1> and <Subject 2> inspect the map.' },
    ],
  };
  const rawSlotRes = analyzeClipContinuityPresence(rawSlotState, 1);
  assert.equal(rawSlotRes.carried.length, 1);
  assert.equal(rawSlotRes.unannounced.length, 1);
  assert.match(rawSlotRes.unannounced[0].name, /courier/i);
});

test('flags Dropped (−) on continue without exit/angle cue, and excuses explicit exits, angle shifts, or same-scene cuts', () => {
  // 1. Unexplained drop on Continue: Marcus & Elena in Clip 1, Elena vanishes in Clip 2 without exit cue
  const dropState = makeTwoClipState({
    clip1: {
      schedule: { place: 'e1', entities: ['e2', 'e3'] },
      cast: { '<Subject 1>': 'e2', '<Subject 2>': 'e3' },
      prompt_spec: makeSpec({
        defs: [
          { target: '<Subject 1>', description: 'Marcus Cole, a chef in a linen apron', sources: [{ slot: 'image2', role: 'appearance' }] },
          { target: '<Subject 2>', description: 'Elena Vance, a woman in a navy coat', sources: [{ slot: 'image3', role: 'appearance' }] },
        ],
        action1: '<Subject 1> and <Subject 2> talk by the stove.',
      }),
    },
    clip2: {
      cut: false,
      schedule: { place: 'e1', entities: ['e2'] },
      cast: { '<Subject 1>': 'e2' },
    },
  });
  const dropRes = analyzeClipContinuityPresence(dropState, 1);
  assert.deepEqual(dropRes.dropped.map((d) => d.name), ['Elena Vance']);
  assert.equal(dropRes.dropped[0].explained, false);
  assert.ok(dropRes.warnings.some((w) => w.code === 'unexplained_drop'));
  assert.ok(dropRes.fixes.some((f) => f.id === 'carry_place_cast'));

  // 2. Exit cue in Clip 1 excuses the drop in Clip 2
  dropState.boxes[0].prompt_spec.shots[0].action_chain.final_state = '<Subject 2> walks out and closes the door behind her.';
  dropState.boxes[0].prompt = compilePromptSpec(dropState.boxes[0].prompt_spec);
  const exitedRes = analyzeClipContinuityPresence(dropState, 1);
  assert.equal(exitedRes.dropped.length, 1);
  assert.equal(exitedRes.dropped[0].explained, true);
  assert.equal(exitedRes.warnings.some((w) => w.code === 'unexplained_drop'), false);

  // 3. Same-scene Cut single shot shows Dropped (−) pill without false unexplained_drop warning
  dropState.boxes[0].prompt_spec.shots[0].action_chain.final_state = '';
  dropState.boxes[0].prompt = compilePromptSpec(dropState.boxes[0].prompt_spec);
  dropState.boxes[1].cut = true;
  dropState.boxes[1].memory = 'cast';
  const cutRes = analyzeClipContinuityPresence(dropState, 1);
  assert.equal(cutRes.dropped.length, 1);
  assert.equal(cutRes.dropped[0].explained, true);
  assert.equal(cutRes.warnings.some((w) => w.code === 'unexplained_drop'), false);
});

test('flags Same-Scene Disconnection Risks: place mismatch without new_scene, dropped place, and cut with memory: off', () => {
  const state = makeTwoClipState({
    clip2: {
      cut: true,
      new_scene: false,
      memory: 'off',
      schedule: { place: 'e4', entities: ['e2'] }, // Rainy Alley instead of Sunlit Kitchen!
    },
  });
  const res = analyzeClipContinuityPresence(state, 1);
  assert.equal(res.place.status, 'changed');
  assert.equal(res.cutMemoryOff, true);
  assert.ok(res.warnings.some((w) => w.code === 'place_mismatch'));
  assert.ok(res.warnings.some((w) => w.code === 'cut_memory_off'));
  assert.ok(res.fixes.some((f) => f.id === 'enable_memory'));
  assert.ok(res.fixes.some((f) => f.id === 'carry_place_cast'));
  assert.ok(res.fixes.some((f) => f.id === 'switch_new_scene'));
});

test('all 4 quick-fix mutators apply cleanly, preserve lint/schema invariants, and remain idempotent', () => {
  // (a) Carry Place & Cast from Clip N-1
  const carryState = makeTwoClipState({
    clip2: {
      cut: false,
      schedule: { place: null, entities: [] },
      cast: {},
      prompt_spec: makeSpec({ defs: [], action1: 'Steam rises from the pot.' }),
    },
  });
  assert.ok(analyzeClipContinuityPresence(carryState, 1).warnings.some((w) => w.code === 'place_dropped'));
  assert.ok(analyzeClipContinuityPresence(carryState, 1).warnings.some((w) => w.code === 'unexplained_drop'));

  const carried = carryPlaceAndCastFromPrevious(carryState, 1);
  assert.equal(carried.changed, true);
  assert.deepEqual(carryState.boxes[1].schedule, { entities: ['e2'], place: 'e1' });
  assert.equal(carryState.boxes[1].cast['<Subject 1>'], 'e2');
  assert.equal(carryState.boxes[1].prompt_spec.subject_definitions[0].target, '<Subject 1>');
  assert.equal(lintPromptSpec(carryState.boxes[1].prompt_spec).length, 0);
  assert.equal(carryPlaceAndCastFromPrevious(carryState, 1).changed, false, 'Idempotent on second invocation');
  assert.equal(analyzeClipContinuityPresence(carryState, 1).warnings.length, 0);

  // (b) Add Entrance Cue to Shot 1 (structured prompt_spec AND legacy raw prompt, 0 lint warnings)
  const popState = makeTwoClipState({
    clip2: {
      schedule: { place: 'e1', entities: ['e2', 'e3'] },
      cast: { '<Subject 1>': 'e2', '<Subject 2>': 'e3' },
      prompt_spec: makeSpec({
        defs: [
          { target: '<Subject 1>', description: 'Marcus Cole, a chef in a linen apron', sources: [{ slot: 'image2', role: 'appearance' }] },
          { target: '<Subject 2>', description: 'Elena Vance, a woman in a navy coat', sources: [{ slot: 'image3', role: 'appearance' }] },
        ],
        action1: '<Subject 2> sets a folder on the counter beside <Subject 1>.',
      }),
    },
  });
  assert.equal(analyzeClipContinuityPresence(popState, 1).unannounced.length, 1);
  const cueRes = addEntranceCueToShot1(popState, 1);
  assert.equal(cueRes.changed, true);
  assert.match(popState.boxes[1].prompt_spec.shots[0].action_chain.primary_action, /^<Subject 2> steps into view\./);
  assert.deepEqual(lintPromptSpec(popState.boxes[1].prompt_spec), [], 'Added entrance cue must introduce zero CFG=1/camera lint warnings');
  assert.equal(analyzeClipContinuityPresence(popState, 1).unannounced.length, 0);
  assert.equal(addEntranceCueToShot1(popState, 1).changed, false, 'Idempotent once entrance is announced');

  // Legacy raw prompt entrance cue
  const rawPopState = makeTwoClipState({
    clip2: {
      prompt_spec: null,
      schedule: { place: 'e1', entities: ['e2', 'e3'] },
      cast: {},
      prompt: 'integrated_multimodal_description:\n[Shot 1] (00:00-00:02) Elena talks to Marcus by the counter.',
    },
  });
  assert.equal(analyzeClipContinuityPresence(rawPopState, 1).unannounced.length, 1);
  assert.equal(addEntranceCueToShot1(rawPopState, 1).changed, true);
  assert.match(rawPopState.boxes[1].prompt, /\[Shot 1\] \(00:00-00:02\) Elena Vance steps into view\./);
  assert.equal(analyzeClipContinuityPresence(rawPopState, 1).unannounced.length, 0);

  // (c) Enable Scene/Cast Memory
  const memState = makeTwoClipState({
    clip2: { cut: true, new_scene: false, memory: 'off' },
  });
  const memRes = enableContinuityMemory(memState, 1);
  assert.equal(memRes.changed, true);
  assert.equal(memRes.mode, 'cast');
  assert.equal(memState.boxes[1].memory, 'cast');
  assert.equal(analyzeClipContinuityPresence(memState, 1).cutMemoryOff, false);

  const noBibleMemState = {
    bible: null,
    boxes: [
      { id: 'c1', frames: 56, seed: 1, cut: false, prompt: 'A room.' },
      { id: 'c2', frames: 56, seed: 2, cut: true, memory: 'off', prompt: 'Closer angle.' },
    ],
  };
  assert.equal(enableContinuityMemory(noBibleMemState, 1).mode, 'scene');
  assert.equal(noBibleMemState.boxes[1].memory, 'scene');

  // (d) Switch Join to New Scene (snaps 17k continuation length 51 -> 17k+5 fresh length 56)
  const sceneState = makeTwoClipState({
    clip2: {
      cut: false,
      frames: 51,
      schedule: { place: 'e4', entities: ['e3'] },
    },
  });
  assert.equal(switchJoinToNewScene(sceneState, 1, { context: 39 }).changed, true);
  assert.equal(model.joinKind(sceneState.boxes[1]), 'new_scene');
  assert.equal(sceneState.boxes[1].cut, true);
  assert.equal(sceneState.boxes[1].new_scene, true);
  assert.equal(sceneState.boxes[1].frames, 56, 'Non-exact continuation clip snaps cleanly to 17k+5 fresh grid');
  assert.equal(analyzeClipContinuityPresence(sceneState, 1).active, false);
});

test('multi-track timeline resolves preceding clip on the same track', () => {
  const state = {
    tracks: [
      { id: 'v1', name: 'V1', type: 'video' },
      { id: 'v2', name: 'V2', type: 'video' },
    ],
    bible: makeBible(),
    boxes: [
      { id: 'v1_a', track: 'v1', start: 0, frames: 56, seed: 1, cut: false, schedule: { place: 'e1', entities: ['e2'] }, prompt: 'Marcus cooks.' },
      { id: 'v2_cutaway', track: 'v2', start: 10, frames: 39, seed: 2, cut: true, new_scene: true, schedule: { place: 'e4', entities: ['e3'] }, prompt: 'Elena in alley.' },
      { id: 'v1_b', track: 'v1', start: 56, frames: 51, seed: 3, cut: false, schedule: { place: 'e1', entities: ['e2'] }, prompt: 'Marcus plates the dish.' },
    ],
  };
  const presence = extractClipPresence(state, 2);
  assert.ok(presence);
  const analysis = analyzeClipContinuityPresence(state, 2);
  assert.equal(analysis.active, true);
  assert.equal(analysis.prevIndex, 0, 'Compares v1_b against preceding v1_a on track v1, ignoring v2_cutaway');
  assert.equal(analysis.place.status, 'carried');
  assert.deepEqual(analysis.carried.map((c) => c.name), ['Marcus Cole']);
  assert.equal(analysis.warnings.length, 0);
});

test('PromptFormPanel mounts pillbar, updates live on typing, runs undo-safe quick fixes, and escapes XSS strings', () => {
  installDom();
  const xssBible = makeBible();
  xssBible.entities.push({
    id: 'e5',
    kind: 'character',
    name: '<img src=x onerror=alert(1)>',
    pictures: [],
    description: 'Untrusted label character',
    looks: [],
  });
  const rawState = makeTwoClipState({
    bible: xssBible,
    clip2: {
      cut: true,
      new_scene: false,
      memory: 'off',
      schedule: { place: 'e1', entities: ['e2', 'e3', 'e5'] },
      prompt_spec: makeSpec({
        defs: [{ target: '<Subject 1>', description: 'Marcus Cole, a chef in a linen apron', sources: [{ slot: 'image2', role: 'appearance' }] }],
        action1: 'Elena and <Subject 1> stand by the window.',
      }),
    },
  });

  let undoSteps = 0;
  let readOnlyReasons = [];
  const editor = Object.create(TimelineEditor.prototype);
  Object.defineProperty(editor, 'readOnly', {
    configurable: true,
    get() { return readOnlyReasons; },
  });
  Object.assign(editor, {
    state: structuredClone(rawState),
    selected: 1,
    picked: null,
    host: { context: () => 39, undoStep: () => { undoSteps += 1; }, queue: async () => {} },
    video() { return this.state.boxes[this.selected]; },
    box() { return this.state.boxes[this.selected]; },
    pickedLayer() { return null; },
    referenceOptions: () => [],
    connectedSets: () => ({ images: new Set(), audios: new Set(), videos: new Set(), video_audios: new Set() }),
  });
  const history = new EditHistory({ timeline: structuredClone(editor.state), settings: {} });
  const record = () => history.record({ timeline: structuredClone(editor.state), settings: {} }, 'Continuity');
  editor.typed = record;
  editor.commit = record;

  const panel = new PromptFormPanel(editor);
  editor.promptForm = panel;
  panel.section = 'shots';
  panel.render();

  const bar = findAll(panel.root, (n) => n.classList?.contains('h3cp-bar'))[0];
  assert.ok(bar, 'Pillbar renders inside PromptFormPanel on Clip 2');
  // XSS safety: literal textContent, zero <img> element created from entity name
  assert.equal(findAll(bar, (n) => n.tagName === 'IMG').length, 0);
  assert.ok(bar.textContent.includes('<img src=x onerror=alert(1)>'));

  // Read-only disables quick-fix buttons and blocks mutation
  readOnlyReasons = ['running'];
  panel.render();
  const disabledFixBtns = findAll(panel.root, (n) => n.classList?.contains('h3cp-fix'));
  assert.ok(disabledFixBtns.length >= 2);
  assert.ok(disabledFixBtns.every((b) => b.disabled === true));
  assert.equal(applyContinuityQuickFix(editor, 'enable_memory', { boxIndex: 1 }), false);

  // Re-enable editing and click "Enable Cast Memory"
  readOnlyReasons = [];
  panel.render();
  const memFixBtn = findAll(panel.root, (n) => n.dataset?.fix === 'enable_memory')[0];
  assert.ok(memFixBtn);
  memFixBtn.click();
  assert.equal(editor.state.boxes[1].memory, 'cast');
  assert.ok(undoSteps >= 2, 'Wraps quick-fix commit with host.undoStep() boundaries');
  assert.equal(findAll(panel.root, (n) => n.dataset?.warningCode === 'cut_memory_off').length, 0);

  // Click "Add entrance cue to Shot 1" -> resolves unannounced pop-ins and records undoable state
  const cueFixBtn = findAll(panel.root, (n) => n.dataset?.fix === 'add_entrance_cue')[0];
  assert.ok(cueFixBtn);
  cueFixBtn.click();
  assert.equal(findAll(panel.root, (n) => n.dataset?.warningCode === 'unannounced_pop_in').length, 0);
  assert.match(editor.state.boxes[1].prompt_spec.shots[0].action_chain.primary_action, /step into view\./);

  // Undo restores previous state cleanly
  const undone = history.jump(history.index - 1);
  assert.ok(undone);
  editor.state = structuredClone(undone.timeline);
  panel.render();
  assert.ok(findAll(panel.root, (n) => n.dataset?.warningCode === 'unannounced_pop_in').length > 0);
});

test('ExpandedTimeline Floating Composer mounts pillbar, updates live while typing without losing focus, and preserves composer on quick-fix click', () => {
  setupStudioDom();
  const initial = makeTwoClipState({
    clip2: {
      cut: false,
      memory: 'scene',
      schedule: { place: 'e1', entities: ['e2', 'e3'] },
      cast: { '<Subject 1>': 'e2' },
      prompt_spec: makeSpec({
        defs: [{ target: '<Subject 1>', description: 'Marcus Cole, a chef in a linen apron', sources: [{ slot: 'image2', role: 'appearance' }] }],
        action1: 'Elena stands at the kitchen counter beside <Subject 1>.',
      }),
    },
  });

  globalThis.getComputedStyle = () => ({ getPropertyValue: () => '', paddingLeft: '0px', paddingRight: '0px' });
  let editor;
  const editorHost = {
    text: JSON.stringify(initial),
    read() { return this.text; },
    write(value) { this.text = value; },
    context: () => 39,
    connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
    viewUrl: (f) => `/view?filename=${encodeURIComponent(f?.filename || '')}`,
    changed() { if (editor) editor.stale = false; },
    undoStep: () => {},
    queue: async () => {},
    hasVideo: () => true,
    projectAttached: false,
    bible: async () => ({ ok: true, entities: initial.bible.entities, in_force: {}, pins: {}, voice_clips: {}, subjects: [] }),
  };
  editor = new TimelineEditor(editorHost);
  editor.expandedTimeline.viewportEl.clientWidth = 1400;
  editor.expandedTimeline.viewportEl.scrollWidth = 1400;
  editor.laneEl.scrollWidth = 900;

  const studio = new Studio();
  studio.host = {
    editor,
    savedBar: document.createElement('div'),
    watch: () => ({ running: false }),
    runningBox: () => null,
    titleOf: () => '',
  };
  document.body.append(studio.root);
  studio.borrow();
  studio.expandTrackBtn.click();

  const et = editor.expandedTimeline;
  assert.ok(et?.active);
  et.openClipComposer(1);

  const composer = et._composerEl;
  assert.ok(composer, 'Floating Composer opened for Clip 2');
  const presenceMount = composer.querySelector('[data-presence-bar="c2"]');
  assert.ok(presenceMount && !presenceMount.hidden, 'Presence pillbar is visible in Floating Composer');
  assert.ok(presenceMount.querySelector('[data-warning-code="unannounced_pop_in"]'), 'Flags Elena unannounced pop-in');

  // Status poll preserves exact DOM identity when nothing changed
  const prevBarEl = presenceMount.querySelector('.h3cp-bar');
  et.render({ fromStatusPoll: true });
  assert.equal(composer.querySelector('.h3cp-bar'), prevBarEl, 'Signature guard avoids DOM churn during status polls');

  // Typing an entrance cue directly into the One-Box textarea updates the pillbar live without dropping textarea focus!
  const ta = composer.querySelector('.h3cet-prompt-ta');
  assert.ok(ta);
  ta.focus();
  ta.value = 'Elena walks in through the doorway and greets <Subject 1>.';
  ta.fire('input');
  assert.equal(document.activeElement, ta, 'Textarea retains focus while typing');
  assert.equal(
    composer.querySelector('[data-warning-code="unannounced_pop_in"]'),
    null,
    'Pillbar clears unannounced_pop_in warning live during typing',
  );
  assert.ok(composer.querySelector('[data-presence="entering"]'), 'Elena pill transitions live to announced Entering (+)');

  // Remove the entrance cue, then test 1-click quick-fix chip inside Floating Composer
  ta.value = 'Elena stands at the counter beside <Subject 1>.';
  ta.fire('input');
  assert.ok(composer.querySelector('[data-fix="add_entrance_cue"]'));

  const fixBtn = composer.querySelector('[data-fix="add_entrance_cue"]');
  fixBtn.click();
  assert.ok(et._composerEl, 'Clicking quick-fix chip keeps Floating Composer open');
  assert.equal(et._composerEl.querySelector('[data-warning-code="unannounced_pop_in"]'), null);
  assert.match(et._composerEl.querySelector('.h3cet-prompt-ta').value, /^Elena Vance steps into view\./);

  // Switch Floating Composer to Sections mode -> pillbar remains mounted and hides cleanly when Switch join to New scene is clicked
  const secToggle = et._composerEl.querySelector('[data-action="toggle-sections"]');
  assert.ok(secToggle);
  secToggle.click();
  assert.equal(et._composerEl.dataset.composerMode, 'sections');
  assert.ok(et._composerEl.querySelector('[data-presence-bar="c2"]'));
  assert.equal(et._composerEl.querySelector('[data-presence-bar="c2"]').hidden, false);

  // Trigger place mismatch and test Switch join to New scene chip inside Sections mode
  editor.state.boxes[1].schedule = { place: 'e4', entities: ['e2', 'e3'] };
  et._renderComposer();
  const newSceneBtn = et._composerEl.querySelector('[data-fix="switch_new_scene"]');
  assert.ok(newSceneBtn);
  newSceneBtn.click();
  assert.equal(model.joinKind(editor.state.boxes[1]), 'new_scene');
  assert.equal(et._composerEl.querySelector('[data-presence-bar="c2"]').hidden, true);
});

test('handles transition join notes, schedule.cast alias, Shot 2 entrances, disabled_refs, MAX_REF_IMAGES cap, and model.serialize round-trips', () => {
  // 1. Transition join with angle/reveal note excuses dropped character and announces entering character
  const transState = makeTwoClipState({
    clip2: {
      cut: false,
      join: { kind: 'transition', note: 'Camera pans down the corridor to reveal Elena waiting by the lift' },
      schedule: { place: 'e1', cast: ['e3'] }, // uses schedule.cast alias, drops e2
      cast: {},
      prompt_spec: makeSpec({ defs: [], action1: 'Elena checks her watch.' }),
    },
  });
  const transRes = analyzeClipContinuityPresence(transState, 1);
  assert.equal(transRes.join, 'transition');
  assert.equal(transRes.unannounced.length, 0, 'Transition join reveal note announces Elena');
  assert.equal(transRes.unexplainedDrops.length, 0, 'Transition join note explains camera move away from Marcus');

  // 2. Multi-shot Clip 2 where Elena first appears in Shot 2 with an entrance cue
  const shot2Spec = makeSpec({
    defs: [
      { target: '<Subject 1>', description: 'Marcus Cole, a chef in a linen apron', sources: [{ slot: 'image2', role: 'appearance' }] },
      { target: '<Subject 2>', description: 'Elena Vance, a woman in a navy coat', sources: [{ slot: 'image3', role: 'appearance' }] },
    ],
    shots: [
      { ...createEmptyPromptSpec().shots[0], number: 1, start_ms: 0, action_chain: { ...createEmptyPromptSpec().shots[0].action_chain, primary_action: '<Subject 1> wipes the counter.' } },
      { ...createEmptyPromptSpec().shots[0], number: 2, start_ms: 1500, transition: 'cut', action_chain: { ...createEmptyPromptSpec().shots[0].action_chain, primary_action: '<Subject 2> enters the room carrying groceries.' } },
    ],
  });
  shot2Spec.retention_analysis = [{ target: '<Subject 2>', shots: [2], scope: '', relationship: 'fully_preserved', detail: 'Elena' }];
  const shot2State = makeTwoClipState({
    clip2: {
      schedule: { place: 'e1', entities: ['e2', 'e3'] },
      cast: { '<Subject 1>': 'e2', '<Subject 2>': 'e3' },
      prompt_spec: shot2Spec,
    },
  });
  const shot2Res = analyzeClipContinuityPresence(shot2State, 1);
  assert.equal(shot2Res.entering[0].firstShot, 2);
  assert.equal(shot2Res.entering[0].announced, true);
  assert.equal(shot2Res.unannounced.length, 0);

  // 3. disabled_refs ignores disabled @image slot mentions
  const disabledState = {
    bible: null,
    disabled_refs: ['image9'],
    boxes: [
      { id: 'c1', frames: 56, seed: 1, cut: false, prompt: 'A quiet room with @image1.' },
      { id: 'c2', frames: 51, seed: 2, cut: false, memory: 'scene', prompt: 'Still quiet with @image1 and disabled @image9.' },
    ],
  };
  assert.equal(analyzeClipContinuityPresence(disabledState, 1).entering.length, 0);

  // 4. MAX_REF_IMAGES cap (9) respected by carryPlaceAndCastFromPrevious + clean model.serialize/parseState round-trip
  const crowdedBible = {
    next: 13,
    entities: Array.from({ length: 11 }, (_, i) => ({
      id: `e${i + 1}`,
      kind: 'character',
      name: `Actor${i + 1}`,
      pictures: [`image${i + 1}`],
      description: `Actor ${i + 1} portrait`,
      looks: [],
    })),
  };
  const crowdedState = {
    requires: ['structured-prompts-1'],
    bible: crowdedBible,
    pictures: Array.from({ length: 11 }, (_, i) => ({
      slot: `image${i + 1}`,
      file: { filename: `a${i + 1}.png`, type: 'input', subfolder: '' },
    })),
    boxes: [
      {
        id: 'c1',
        frames: 56,
        seed: 1,
        cut: false,
        schedule: { place: null, entities: crowdedBible.entities.map((e) => e.id) },
        cast: {},
        prompt_spec: makeSpec({ action1: 'Everyone waits.' }),
        prompt: 'Everyone waits.',
      },
      {
        id: 'c2',
        frames: 51,
        seed: 2,
        cut: false,
        memory: 'scene',
        schedule: { place: null, entities: [] },
        cast: {},
        prompt_spec: makeSpec({ action1: 'The group listens.' }),
        prompt: 'The group listens.',
      },
    ],
  };
  carryPlaceAndCastFromPrevious(crowdedState, 1);
  const c2Images = model.mentions(crowdedState.boxes[1].prompt).filter((m) => m.kind === 'image');
  assert.ok(c2Images.length <= model.MAX_REF_IMAGES, `Expected <= ${model.MAX_REF_IMAGES} @image refs, got ${c2Images.length}`);

  const parsed = model.parseState(model.serialize(crowdedState));
  assert.equal(parsed.boxes[1].schedule.entities.length, 11);
  assert.equal(Object.keys(parsed.boxes[1].cast).length, 11);
});
