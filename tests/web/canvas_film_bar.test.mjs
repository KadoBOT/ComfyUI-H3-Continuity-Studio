// Canvas's film bar, its one Next button and Export video.
import test from 'node:test';
import assert from 'node:assert/strict';
import {canvasOn, byClass, byText, menuItems, statusOf} from './canvas_dom.mjs';
import {film, clip} from '../js/film_core_helpers.mjs';

const three = (extra = {}) => film([clip('a'), clip('b'), clip('c', {cut: true})], extra);
const tick = () => new Promise((resolve) => setTimeout(resolve, 0));
const file = (filename) => ({filename, type: 'output', subfolder: ''});

test('the film bar has a segment per clip; a segment selects its clip', () => {
  const {view, core, writes} = canvasOn(three());
  const segments = byClass(view.segments, 'h3cv-segment');
  assert.deepEqual(segments.map((node) => node.textContent), ['1', '2', '3']);
  assert.equal(view.total.textContent, '12.0 s');
  segments[2].click();
  assert.equal(core.selected, 2);
  assert.equal(byClass(view.segments, 'h3cv-segment')[2].getAttribute('aria-current'), 'true');
  assert.deepEqual(writes, []);
});

test('Add music opens the timeline in Classic; a film with sound in time shows Soundtrack there', () => {
  const plain = canvasOn(three());
  assert.equal(plain.view.soundtrack.hidden, true);
  plain.view.musicButton.click();
  assert.deepEqual(plain.host.calls, [['switch', 'classic', 'timeline']]);
  const scored = canvasOn(three({audio_clips: [{slot: 'audio1', start: 0, frames: 48}]}));
  assert.equal(scored.view.soundtrack.hidden, false);
  assert.equal(scored.view.musicButton.hidden, true);
  scored.view.soundtrack.click();
  assert.deepEqual(scored.host.calls, [['switch', 'classic', 'timeline']]);
});

test('Next names the step and does it: describe, generate, update, then add what happens next', async () => {
  const {view, core, filmHost, writes} = canvasOn(film([clip('a'), clip('b', {prompt: ''})]));
  assert.equal(view.nextButton.textContent, 'Describe clip 2');
  view.nextButton.click();
  assert.equal(core.selected, 1);
  assert.equal(document.activeElement, view.panel.prompt);
  view.panel.prompt.value = 'She turns.';
  view.panel.prompt.fire('input');
  view.panel.prompt.fire('blur');
  view.refresh();
  assert.equal(view.nextButton.textContent, 'Generate clip 1');
  view.nextButton.click();
  await tick();
  assert.equal(filmHost.queued.length, 1);
  assert.equal(filmHost.queued[0][1], 1);
  core.setStatus(statusOf(core, [['outdated', 'a.mp4'], ['done', 'b.mp4']]));
  view.refresh();
  assert.equal(view.nextButton.textContent, 'Update clip 1');
  core.setStatus(statusOf(core, [['done', 'a.mp4'], ['done', 'b.mp4']]));
  view.refresh();
  assert.equal(view.nextButton.textContent, 'Add what happens next');
  view.nextButton.click();
  assert.deepEqual(menuItems(view).map((node) => node.children[1].textContent), ['Extend', 'Cut', 'New scene']);
  menuItems(view)[0].click();
  assert.equal(JSON.parse(writes.at(-1).text).boxes.length, 3);
  assert.equal(view.nextButton.textContent, 'Describe clip 3');
});

test('Export builds the master, then downloads it when it is ready', async () => {
  const {view, host, core} = canvasOn(three());
  assert.equal(view.exportButton.disabled, true, 'nothing is generated yet');
  const made = statusOf(core, [['done', 'a.mp4'], ['done', 'b.mp4'], ['done', 'c.mp4']]);
  core.setStatus({...made, video_export: {mode: 'full', can_build: true, ready: false, needs_master: true}});
  view.refresh();
  assert.equal(view.exportButton.disabled, false);
  assert.equal(view.exportButton.textContent, 'Export video');
  const downloads = [];
  view.download = (video) => downloads.push(video.filename);
  view.exportButton.click();
  await tick();
  assert.deepEqual(host.calls, [['build', 'master']]);
  assert.deepEqual(downloads, []);
  core.setStatus({...made, full_video: file('film.mp4'),
    video_export: {mode: 'full', can_build: true, ready: true, quality: 'master', needs_master: false}});
  view.refresh();
  assert.deepEqual(downloads, ['film.mp4']);
  assert.equal(view.exportButton.textContent, 'Download video');
  view.exportButton.click();
  assert.deepEqual(downloads, ['film.mp4', 'film.mp4']);
  assert.deepEqual(host.calls, [['build', 'master']], 'a finished film is not built again');
});

test('Play shows the film that exists, or asks for a quick preview and plays it when it arrives', async () => {
  const {view, host, core} = canvasOn(three());
  assert.equal(view.playButton.disabled, true);
  const made = statusOf(core, [['done', 'a.mp4']]);
  core.setStatus({...made, video_export: {mode: 'preview', can_build: true, ready: false}});
  view.refresh();
  assert.equal(view.playButton.disabled, false);
  view.playButton.click();
  await tick();
  assert.deepEqual(host.calls, [['build', 'draft']]);
  assert.equal(view.filmPlayer.open, false);
  core.setStatus({...made, full_video: file('film.mp4'), video_export: {mode: 'full', can_build: true, ready: true, quality: 'draft', needs_master: true}});
  view.refresh();
  assert.equal(view.filmPlayer.open, true);
  assert.equal(view.filmVideo.src, '/view?filename=film.mp4');
});

test('progress shows beside Stop while a clip generates, and Stop asks the host', () => {
  const {view, host} = canvasOn(three());
  assert.equal(view.stopButton.hidden, true);
  host.state = {running: true, turn: false};
  host.running = 2;
  host.text = 'Clip 2 · step 4 of 20';
  view.refresh();
  assert.equal(view.progress.textContent, 'Clip 2 · step 4 of 20');
  assert.deepEqual(byClass(view.root, 'h3cv-state').map((node) => node.textContent)[1], 'Generating…');
  view.stopButton.click();
  assert.deepEqual(host.calls, [['stop']]);
});
