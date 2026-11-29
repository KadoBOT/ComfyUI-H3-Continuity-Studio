import test from 'node:test';
import assert from 'node:assert/strict';
import {findAll, installDom} from './fake_dom.mjs';

installDom();
const element = Object.getPrototypeOf(document.createElement('div'));
element.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100});
if (!('validity' in element)) Object.defineProperty(element, 'validity', {get: () => ({valid: true})});
element.querySelectorAll ??= () => [];
element.querySelector ??= () => null;
element.setCustomValidity ??= () => {};
element.focus ??= () => {};
const {TimelineEditor} = await import('../../web/h3c_timeline_editor.mjs');

const PROMPT = 'subject_definitions:\n<Subject 1> is Mara, a traveler.\nsummary:\nShe climbs the deck.\n'
  + 'retention_analysis:\n<Subject 1> keeps her coat.\ndetailed_description:\nWarm light.\n[Shot 1] Wide on the deck.\n'
  + 'overall_soundscape:\nWind.\nnon_diegetic_music:\nCello.\n';

function editor() {
  const state = {version: 1, prompt: '', boxes: [{id: 'a1', frames: 48, exact: true, prompt: PROMPT, seed: 7, cut: true, memory: 'off'}]};
  const host = {text: JSON.stringify(state), read() { return this.text; }, write(value) { this.text = value; },
    context: () => 39, connected: () => ({images: [], audios: []}), viewUrl: () => '/view', changed() {}, async queue() {}};
  return new TimelineEditor(host);
}

const inspectorTabs = (ed) => findAll(ed.panelTabsEl, (node) => node.getAttribute?.('role') === 'tab');
const shownPanel = (ed) => ['write', 'guides', 'takes', 'continuity'].filter((k) => !ed.tabPanels[k]?.hidden);

test('Clip Inspector exposes flat 4 tabs [Write, Guides, Takes, Continuity] and maps legacy aliases', () => {
  const timeline = editor();
  assert.deepEqual(inspectorTabs(timeline).map((tab) => tab.textContent.trim()),
    ['Write', 'Guides', 'Takes', 'Continuity']);
  assert.deepEqual(shownPanel(timeline), ['write']);

  timeline.setTab('guides');
  assert.deepEqual(shownPanel(timeline), ['guides']);
  timeline.setTab('takes');
  assert.deepEqual(shownPanel(timeline), ['takes']);
  timeline.setTab('continuity');
  assert.deepEqual(shownPanel(timeline), ['continuity']);

  // Legacy aliases map cleanly
  timeline.setTab('prompt');
  assert.deepEqual(shownPanel(timeline), ['write']);
  timeline.setTab('still');
  assert.deepEqual(shownPanel(timeline), ['guides']);
  timeline.setTab('box');
  assert.deepEqual(shownPanel(timeline), ['continuity']);
});

test('Write tab uses passive 2-tier <details> without nested sub-tabs and preserves open state across redraws', () => {
  const timeline = editor();
  assert.equal(findAll(timeline.structureEl, (node) => node.getAttribute?.('role') === 'tab').length, 0);
  const tier1 = findAll(timeline.structureEl, (node) => node.tagName === 'DETAILS' && node.classList?.contains?.('h3pf-structured'))[0];
  assert.ok(tier1);
  assert.equal(tier1.open, false);
  tier1.open = true;
  timeline.renderPrompt();
  const tier1After = findAll(timeline.structureEl, (node) => node.tagName === 'DETAILS' && node.classList?.contains?.('h3pf-structured'))[0];
  assert.equal(tier1After.open, true);
});
