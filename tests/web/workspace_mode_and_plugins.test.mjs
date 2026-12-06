import test from 'node:test';
import assert from 'node:assert/strict';
import {findAll, installDom} from './fake_dom.mjs';

installDom();
globalThis.window ??= globalThis;
globalThis.innerWidth ??= 1440;
globalThis.innerHeight ??= 900;
globalThis.matchMedia ??= () => ({matches: false, addEventListener() {}, removeEventListener() {}});
globalThis.MutationObserver ??= class { observe() {} disconnect() {} };
document.head ??= document.createElement('head');
document.body ??= document.createElement('body');
document.getElementById ??= () => null;
document.addEventListener ??= () => {};
document.removeEventListener ??= () => {};
const origCreate = document.createElement;
document.createElement = (tag) => {
  const node = origCreate(tag);
  node.style.setProperty ??= (k, v) => { node.style[k] = v; };
  node.style.removeProperty ??= (k) => { delete node.style[k]; };
  return node;
};
const element = Object.getPrototypeOf(document.createElement('div'));
element.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100});
if (!('validity' in element)) Object.defineProperty(element, 'validity', {get: () => ({valid: true})});
element.querySelectorAll ??= () => [];
element.querySelector ??= () => null;
element.setCustomValidity ??= () => {};
element.focus ??= () => {};
element.blur ??= () => {};

const model = await import('../../web/h3c_timeline_model.mjs');
const plugins = await import('../../web/h3c_plugins.mjs');
const {TimelineEditor} = await import('../../web/h3c_timeline_editor.mjs');
const {Studio} = await import('../../web/h3c_studio.mjs');

function makeEditor(rawState = {}) {
  const state = {
    version: 1,
    prompt: '',
    boxes: [
      {id: 'a1', frames: 73, prompt: 'Intro.', seed: 1, cut: true, first: '', last: '', memory: 'cast'},
      {id: 'a2', frames: 73, prompt: 'Chorus.', seed: 2, cut: true, first: '', last: '', memory: 'cast'},
    ],
    ...rawState,
  };
  const host = {
    text: JSON.stringify(state),
    read() { return this.text; },
    write(value) { this.text = value; },
    context: () => 39,
    connected: () => ({images: [], audios: [], videos: [], video_audios: []}),
    viewUrl: () => '/view',
    changed() {},
    async queue() {},
  };
  return new TimelineEditor(host);
}

test('workspace_mode round-trips music_video and omits standard default', () => {
  const std = model.parseState(JSON.stringify({version: 1, prompt: '', boxes: [{id: 'b1', frames: 73, prompt: '', seed: 1, cut: true}]}));
  assert.equal('workspace_mode' in std, false);
  assert.equal('workspace_mode' in JSON.parse(model.serialize(std)), false);

  const mv = model.parseState(JSON.stringify({version: 1, workspace_mode: 'music_video', prompt: '', boxes: [{id: 'b1', frames: 73, prompt: '', seed: 1, cut: true}]}));
  assert.equal(mv.workspace_mode, 'music_video');
  assert.equal(JSON.parse(model.serialize(mv)).workspace_mode, 'music_video');
});

test('music_video workspace_mode hides narrative tabs/panels and restores them in standard mode', () => {
  plugins.resetPlugins();
  const editor = makeEditor({workspace_mode: 'music_video'});
  editor.select(1); // cut box where Bridge would normally appear
  const studio = new Studio();
  studio.host = {
    editor,
    watch: () => ({running: false}),
    title: () => 'MV Project',
    runningBox: () => null,
    titleOf: () => '',
    history: {endGroup() {}, canUndo: () => false, canRedo: () => false, entries: () => [], cursor: () => 0},
    savedBar: document.createElement('span'),
  };
  // Ensure stillPrompts and cast.preparation start visible before MV mode hides them.
  editor.frameImages.preparation.root.hidden = false;
  editor.cast.preparation ??= {root: document.createElement('details'), refresh() {}};
  editor.cast.preparation.root.hidden = false;

  studio.renderNavigation();

  assert.equal(studio.root.dataset.workspaceMode, 'music_video');
  assert.equal(studio.workspaceModeSelect.value, 'music_video');
  assert.equal(studio.pageButtons.story.hidden, true);
  assert.equal(studio.mobileMoreButtons.story.hidden, true);
  assert.equal(studio.projectStillSection.hidden, true);
  assert.equal(editor.frameImages.preparation.root.hidden, true);
  assert.equal(editor.cast.preparation.root.hidden, true);
  assert.equal(editor.bridgeDetails.root.hidden, true);
  assert.equal(editor.sceneMap.root.hidden, true);

  // Attempting to open Story in music_video mode is blocked.
  studio.openFocus('story');
  assert.equal(studio.focusPage, null);

  // Switching back to Standard mode cleanly restores narrative tabs and panels.
  studio.setWorkspaceMode('standard');
  assert.equal(studio.root.dataset.workspaceMode, 'standard');
  assert.equal(editor.state.workspace_mode, undefined);
  assert.equal(studio.pageButtons.story.hidden, false);
  assert.equal(studio.mobileMoreButtons.story.hidden, false);
  assert.equal(studio.projectStillSection.hidden, false);
  assert.equal(editor.frameImages.preparation.root.hidden, false);
  assert.equal(editor.cast.preparation.root.hidden, false);
  assert.equal(editor.bridgeDetails.root.hidden, false);
  assert.equal(editor.sceneMap.root.hidden, false);
});

test('Studio and TimelineEditor plugin hooks register center tabs, inspector modes, timeline lanes, and prompt templates', () => {
  plugins.resetPlugins();
  assert.ok(globalThis.H3CStudioPlugins, 'globalThis.H3CStudioPlugins must be exposed for companion packs');

  const editor = makeEditor({workspace_mode: 'music_video'});
  const studio = new Studio();
  studio.host = {
    editor,
    watch: () => ({running: false}),
    title: () => 'MV Project',
    runningBox: () => null,
    titleOf: () => '',
    history: {endGroup() {}, canUndo: () => false, canRedo: () => false, entries: () => [], cursor: () => 0},
    savedBar: document.createElement('span'),
  };
  studio.root.hidden = false;

  let shown = 0;
  let inspectedPayload = null;
  let laneUpdates = 0;

  const unregTab = studio.registerCenterTab({
    id: 'h3mv_performance',
    label: 'Performance',
    modes: ['music_video'],
    render: (el) => { el.textContent = 'MV Performance Center'; },
    onShow: () => { shown += 1; },
  });
  const unregInspector = studio.registerInspectorMode({
    kind: 'h3mv_face',
    title: (target) => `Face · ${target.clipId}`,
    modes: ['music_video'],
    render: (el) => { el.textContent = 'Face Inspector Body'; },
    onInspect: (target) => { inspectedPayload = target; },
  });
  const unregLane = editor.registerTimelineLane({
    id: 'h3mv_pose_lane',
    label: 'Pose lane',
    modes: ['music_video'],
    render: (el) => { el.textContent = 'DWPose Lane'; },
    update: () => { laneUpdates += 1; },
  });
  const unregTemplate = editor.registerPromptTemplate({
    id: 'h3mv_chorus_closeup',
    label: 'Chorus Close-Up',
    modes: ['music_video'],
    apply: (box) => { box.prompt = '<|lyrics_start|>Hook line<|lyrics_end|>'; box.vocals_on_screen = true; },
  });

  studio.renderNavigation();
  editor.renderPanel();

  // Center tab works in music_video mode.
  assert.equal(studio.pageButtons.h3mv_performance.hidden, false);
  studio.openFocus('h3mv_performance');
  assert.equal(studio.focusPage, 'h3mv_performance');
  assert.equal(studio.pages.h3mv_performance.hidden, false);
  assert.equal(shown, 1);

  // Inspector mode works in music_video mode.
  studio.inspect({kind: 'h3mv_face', clipId: 'a1'});
  assert.equal(studio.pages.h3mv_face.hidden, false);
  assert.equal(studio.inspectorTitle.textContent, 'Face · a1');
  assert.deepEqual(inspectedPayload, {kind: 'h3mv_face', clipId: 'a1'});

  // Timeline lane & prompt template render and apply cleanly.
  assert.equal(editor.pluginLanesEl.hidden, false);
  assert.ok(laneUpdates >= 1);
  assert.equal(editor.promptTemplateBar.hidden, false);
  const templateBtn = findAll(editor.promptTemplateBar, (n) => n.tagName === 'BUTTON')[0];
  assert.equal(templateBtn.textContent, 'Chorus Close-Up');
  templateBtn.click();
  assert.equal(editor.box().prompt, '<|lyrics_start|>Hook line<|lyrics_end|>');
  assert.equal(editor.box().vocals_on_screen, true);

  // Switching to standard mode hides music_video-only plugin hooks.
  studio.setWorkspaceMode('standard');
  assert.equal(studio.pageButtons.h3mv_performance.hidden, true);
  assert.equal(studio.focusPage, null);
  assert.equal(editor.pluginLanesEl.hidden, true);
  assert.equal(editor.promptTemplateBar.hidden, true);

  unregTab();
  unregInspector();
  unregLane();
  unregTemplate();
  assert.equal(studio.pageButtons.h3mv_performance, undefined);
  assert.equal(studio.pages.h3mv_face, undefined);
});

test('wrapGraphToPrompt preserves this, is idempotent, and skips compile when no H3C_Timeline nodes are mounted', async () => {
  let receivedThis = null;
  let compileCalls = 0;
  let beforeCalls = 0;
  const appObj = {
    tag: 'comfy-app',
    async graphToPrompt(arg) {
      receivedThis = this;
      return {output: {ok: arg}};
    },
  };
  const mounted = new Set();
  const first = plugins.wrapGraphToPrompt(appObj, {
    mounted,
    onBeforePrompt: () => { beforeCalls += 1; },
    compile: (res) => { compileCalls += 1; return {...res, compiled: true}; },
  });
  const second = plugins.wrapGraphToPrompt(appObj, {
    mounted,
    onBeforePrompt: () => { beforeCalls += 1; },
    compile: (res) => { compileCalls += 1; return res; },
  });
  assert.equal(first, second, 'wrapping twice must be idempotent');

  // Empty mounted set: zero H3C interception on unrelated graphs.
  const plain = await appObj.graphToPrompt('plain');
  assert.equal(receivedThis, appObj);
  assert.deepEqual(plain, {output: {ok: 'plain'}});
  assert.equal(beforeCalls, 0);
  assert.equal(compileCalls, 0);

  // With a mounted H3C_Timeline host: runs onBeforePrompt and compile once.
  mounted.add({id: 'tl1'});
  const compiled = await appObj.graphToPrompt('h3');
  assert.equal(beforeCalls, 1);
  assert.equal(compileCalls, 1);
  assert.deepEqual(compiled, {output: {ok: 'h3'}, compiled: true});
});
