// The Takes list: where its questions show, and what each take says about how it was made.
import test from 'node:test';
import assert from 'node:assert/strict';
import {installDom, buttonNamed, findAll} from './fake_dom.mjs';

installDom();
const {TakesPanel, generationText} = await import('../../web/h3c_takes.mjs');

const output = (filename) => ({filename, subfolder: 'h3c', type: 'output'});
const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

// A panel on a clip with a take in use and `count` saved takes; `requests` collects what it sends.
async function listed(count, {generation = null, warnings = []} = {}) {
  const requests = [];
  const take = (n) => ({folder: `takes/t${n}`, created: `2026-12-19T10:0${n}:00`, seed: n, usable: true,
    video: output(`t${n}.mp4`), generation});
  const editor = {state: {boxes: [{id: 'a'}]}, selected: 0, stale: false, activeTab: 'takes',
    status: {ok: true, boxes: [{id: 'a', status: 'done', video: output('a.mp4')}]},
    host: {projectAttached: false,
      takes: async (action, body) => {
        requests.push([action, body]);
        if (action === 'delete') return {ok: true, count: 1, bytes: 2048};
        return {ok: true, bridge: null,
          box: {in_use: take(0), takes: Array.from({length: count}, (item, index) => take(index + 1)), warnings}};
      }},
    box() { return this.state.boxes[this.selected]; },
    statusOf(box) { return this.status.boxes.find((item) => item.id === box?.id); }};
  const panel = new TakesPanel(editor);
  panel.render();
  await settle();
  return {panel, section: panel.boxSection, requests};
}

const rowsOf = (section) => section.rowsEl.children.filter((node) => node !== section.confirmEl);
const after = (node) => node.parentNode.children[node.parentNode.children.indexOf(node) + 1];

test('the question of a take’s Delete shows under that take’s row, however long the list is', async () => {
  const {section, requests} = await listed(12);
  const rows = rowsOf(section);
  let scrolled = 0;
  section.confirmEl.scrollIntoView = () => { scrolled += 1; };
  buttonNamed(rows[1], 'Delete').click();
  await settle();

  assert.deepEqual(requests.at(-1), ['delete', {scope: 'take', take: 'takes/t2', apply: false}]);
  assert.equal(section.confirmEl.hidden, false);
  assert.match(section.askEl.textContent, /^Delete 1 take \(2 KB\)\?/);
  assert.equal(after(rows[1]), section.confirmEl);
  assert.equal(scrolled, 1, 'the question is brought into view once');
  // The rows are the ones that were there: the pressed button keeps the focus.
  assert.deepEqual(rowsOf(section), rows);

  // Another take's Delete moves the question to that take.
  buttonNamed(rows[10], 'Delete').click();
  await settle();
  assert.equal(after(rows[10]), section.confirmEl);
  assert.notEqual(after(rows[1]), section.confirmEl);
  assert.equal(scrolled, 2);

  buttonNamed(section.confirmEl, 'Cancel').click();
  assert.equal(section.confirmEl.hidden, true);
  assert.equal(after(section.actions), section.confirmEl);
  assert.deepEqual(rowsOf(section), rows);
});

test('the question of Delete other takes shows under that button', async () => {
  const {section} = await listed(12);
  buttonNamed(section.actions, 'Delete other takes').click();
  await settle();
  assert.equal(section.confirmEl.hidden, false);
  assert.equal(after(section.actions), section.confirmEl);
});

test('the warnings of a take’s Use show under that take’s row', async () => {
  const {section} = await listed(3, {warnings: ['The bridge before box 2 will need a new render.']});
  const rows = rowsOf(section);
  buttonNamed(rows[2], 'Use').click();
  assert.equal(section.askEl.textContent, 'The bridge before box 2 will need a new render.');
  assert.equal(buttonNamed(section.confirmEl, 'Use this take').disabled, false);
  assert.equal(after(rows[2]), section.confirmEl);
});

test('a take and the take in use say how they were made', async () => {
  const generation = {width: 1280, height: 720, frames: 97, fps: 24.0, models: ['video\\h3_video.safetensors'],
    loras: [{name: 'h3/detail.safetensors', strength: 0.8}, {name: 'linked.safetensors'}]};
  const {section} = await listed(1, {generation});
  const text = '1280×720 · 97 frames at 24 fps · Model: h3_video · LoRAs: detail (0.8), linked';
  const lines = [section.inUseEl, rowsOf(section)[0]].map((node) => findAll(node, (item) => item.className === 'h3ctk-details'));
  assert.deepEqual(lines.map((found) => found.map((line) => line.textContent)), [[text], [text]]);
  assert.equal(lines[1][0].title, 'video\\h3_video.safetensors\nh3/detail.safetensors\nlinked.safetensors');
});

test('generationText says what is known and nothing else', () => {
  assert.equal(generationText(null), '');
  assert.equal(generationText({}), '');
  // A take saved before runs were recorded has only its video's size and length.
  assert.equal(generationText({width: 768, height: 1344, frames: 49, fps: 23.976}), '768×1344 · 49 frames at 23.976 fps');
  assert.equal(generationText({width: 768, height: 1344, frames: 49, fps: 24, models: [], loras: []}),
    '768×1344 · 49 frames at 24 fps · No LoRAs');
  assert.equal(generationText({models: ['a.gguf', 'b.sft'], loras: [{name: 'x.safetensors', strength: -0.5}]}),
    'Model: a, b · LoRAs: x (-0.5)');
});

test('a take with nothing recorded has no line for it', async () => {
  const {section} = await listed(1);
  assert.deepEqual(findAll(section.root, (item) => item.className === 'h3ctk-details'), []);
});
