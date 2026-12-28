import test from 'node:test';
import assert from 'node:assert/strict';
import {installDom} from './fake_dom.mjs';
import {Studio} from '../../web/h3c_studio.mjs';
import {idleWatch, watchEvent} from '../../web/h3c_render_watch.mjs';

installDom();
const createElement = document.createElement;
// Media DOM behavior needed by the real player, without loading video files.
document.createElement = tag => {
  const node = createElement(tag);
  Object.defineProperty(node, 'src', {
    get: () => node.getAttribute('src'), set: value => node.setAttribute('src', value),
  });
  node.matches = selector => selector === '.h3cx-message' ? node.className === 'h3cx-message'
    : selector === '.h3cx-live' ? node.className === 'h3cx-live'
    : selector === 'video:not(.h3cx-live)' ? tag === 'video' && node.className !== 'h3cx-live'
    : selector === `${tag}.h3cx-live` && node.className === 'h3cx-live';
  node.querySelectorAll = selector => node.children.filter(child => child.matches(selector));
  node.querySelector = selector => node.querySelectorAll(selector)[0] ?? null;
  node.pause = node.load = () => {};
  return node;
};

function player() {
  const studio = Object.create(Studio.prototype);
  for (const name of ['screen', 'badge', 'hint', 'fullButton', 'takeButton', 'switchButton', 'fullLinks',
    'takeLinks', 'takeOpen', 'takeDownload', 'pinButton', 'pinMenu', 'pinNote', 'soundtrackNote', 'exportStatus', 'exportProgress', 'exportMessage']) {
    studio[name] = document.createElement('div');
  }
  const editor = {
    selected: 0, state: {boxes: [{id: 'a'}, {id: 'b'}, {id: 'c'}]}, status: {ok: true},
    box() { return this.state.boxes[this.selected]; },
    statusOf(box) { return box.id === 'b' ? {status: 'done', video: {file: {filename: 'b.mp4'}}} : null; },
    fullLink: Object.assign(document.createElement('a'), {hidden: true}),
    cast: {pinTargets: () => [{id: 'actor', name: 'Actor'}]},
  };
  studio.view = 'take';
  studio.host = {editor, runningBox: () => 1, viewUrl: file => `/view/${file.filename}`};
  return studio;
}

for (const source of ['kj', 'core']) {
  test(`${source} live preview follows the selected rendering box and restores other boxes' content`, () => {
    const studio = player(), editor = studio.host.editor;
    const watch = watchEvent({...idleWatch(), running: true}, source === 'kj' ? 'kj_preview_override' : 'b_preview',
      source === 'kj' ? {image: 'frame', mime: 'image/webp', step: 2, total: 8} : new Blob(['frame'], {type: 'image/jpeg'}));
    studio.refreshPlayer(watch);
    assert.equal(studio.screen.firstElementChild.className, 'h3cx-live');
    assert.match(studio.badge.textContent, /^Live · clip 1/);

    editor.selected = 1;
    studio.refreshPlayer(watch);
    assert.equal(studio.screen.firstElementChild.tagName, 'VIDEO');
    assert.equal(studio.screen.firstElementChild.src, '/view/b.mp4');
    assert.equal(studio.badge.hidden, true);
    assert.equal(studio.hint.hidden, true);
    assert.equal(studio.pinButton.hidden, false);
    assert.equal(studio.blobSrc, null);
    // Further preview updates must not replace the selected box's video.
    studio.refreshPlayer({...watch, preview: {...watch.preview, step: 3}});
    assert.equal(studio.screen.firstElementChild.src, '/view/b.mp4');

    editor.selected = 2;
    studio.refreshPlayer(watch);
    assert.equal(studio.screen.textContent, 'Not rendered yet');

    editor.selected = 0;
    studio.refreshPlayer(watch);
    assert.equal(studio.screen.firstElementChild.className, 'h3cx-live');
    assert.equal(studio.hint.hidden, source !== 'core');

    studio.refreshPlayer(watchEvent(watch, 'execution_success'));
    assert.equal(studio.screen.textContent, 'Not rendered yet');
    assert.equal(studio.blobSrc, null);
  });
}

test('an unassociated render cannot take over the selected clip viewer', () => {
  const studio = player();
  studio.host.editor.selected = 1;
  studio.host.runningBox = () => null;
  studio.refreshPlayer({...idleWatch(), running: true, preview: {source: 'kj', mime: 'video/mp4', data: 'frame'}});
  assert.equal(studio.screen.firstElementChild.src, '/view/b.mp4');
});

// A player on clip "a" with `first` in use; render(file) puts another take in use, as a finished run's status does.
function takesPlayer() {
  const studio = player(), editor = studio.host.editor;
  const file = (filename, v) => ({filename, subfolder: 'h3_sequences/s', type: 'output', v});
  let inUse = file('first.mp4', '2026-12-19T10:00:00');
  editor.statusOf = (box) => box.id === 'a' && inUse ? {status: 'done', video: {file: inUse}} : null;
  editor.takes = {list: null};
  const older = {box: 'a', bridge: false, label: 'Box 1 · take rendered 12-19 09:00 · seed 7',
    video: {filename: 'older.mp4', subfolder: 'h3_sequences/s/takes/seg_0001_20261219-100000', type: 'output'}};
  const shown = () => studio.screen.firstElementChild.src;
  return {studio, editor, older, shown, render: (filename) => { inUse = filename ? file(filename, '2026-12-19T11:00:00') : null; }};
}

test('a take played from the list gives way to the take a new render puts in use', () => {
  const {studio, older, shown, render} = takesPlayer();
  studio.refreshPlayer(idleWatch());
  assert.equal(shown(), '/view/first.mp4');

  studio.chosen = older;
  studio.view = 'chosen';
  studio.refreshPlayer(idleWatch());
  studio.refreshPlayer(idleWatch());
  assert.equal(shown(), '/view/older.mp4', 'the played take stays while the take in use is the same');

  render('second.mp4');
  studio.refreshPlayer(idleWatch());
  assert.equal(shown(), '/view/second.mp4');
  assert.equal(studio.view, 'take');
  assert.equal(studio.chosen, null);
  assert.equal(studio.switchButton.hidden, true);
});

test('a played take stays while the status is fetched again and while the clip has no take in use', () => {
  const {studio, editor, older, shown, render} = takesPlayer();
  studio.refreshPlayer(idleWatch());
  studio.chosen = older;
  studio.view = 'chosen';
  studio.refreshPlayer(idleWatch());

  editor.status = null;
  render('second.mp4');
  studio.refreshPlayer(idleWatch());
  assert.equal(shown(), '/view/older.mp4');
  assert.equal(studio.view, 'chosen');

  // The clip cleared for a new take has no take in use to follow; the played take stays.
  editor.status = {ok: true};
  render(null);
  studio.refreshPlayer(idleWatch());
  assert.equal(shown(), '/view/older.mp4');
  render('third.mp4');
  studio.refreshPlayer(idleWatch());
  assert.equal(shown(), '/view/third.mp4');
});

test('the full video keeps playing when a clip renders with the Studio open', () => {
  const {studio, editor, shown, render} = takesPlayer();
  editor.fullLink.hidden = false;
  editor.fullLink.setAttribute('href', '/view/full.mp4');
  studio.view = 'full';
  studio.refreshPlayer(idleWatch());
  render('second.mp4');
  studio.refreshPlayer(idleWatch());
  assert.equal(studio.view, 'full');
  assert.equal(shown(), '/view/full.mp4');
});

for (const view of ['chosen', 'full']) {
  test(`a clip rendered from the node while the Studio was closed opens on its new take, not on the ${view === 'full' ? 'full video' : 'take played before'}`, () => {
    const {studio, editor, older, shown, render} = takesPlayer();
    editor.fullLink.hidden = false;
    editor.fullLink.setAttribute('href', '/view/full.mp4');
    editor.select = (index) => { editor.selected = index; };
    editor.setTab = () => {};
    for (const name of ['setLibrary', 'backToViewer', 'setReferencesVisible', 'setInspectorVisible', 'setMobilePage']) {
      studio[name] = () => {};
    }
    studio.inspectorVisible = true;
    studio.refresh = () => studio.refreshPlayer(idleWatch());
    if (view === 'chosen') studio.chosen = older;
    studio.view = view;
    studio.refresh();
    const before = view === 'full' ? '/view/full.mp4' : '/view/older.mp4';
    assert.equal(shown(), before);
    studio.screen.firstElementChild.currentTime = 3;

    // Reopening with nothing rendered meanwhile shows what was playing, at the same moment.
    const snapshot = studio.snapshot();
    studio.setScreen();
    studio.restoreSnapshot(snapshot, {refreshCast: false});
    assert.equal(studio.view, view);
    assert.equal(shown(), before);
    assert.equal(studio.screen.firstElementChild.currentTime, 3);

    const closed = studio.snapshot();
    studio.setScreen();
    render('second.mp4');
    studio.restoreSnapshot(closed, {refreshCast: false});
    assert.equal(studio.view, 'take');
    assert.equal(shown(), '/view/second.mp4');
    assert.equal(studio.screen.firstElementChild.currentTime, undefined, 'the new take plays from its start');
  });
}

test('preview build is visible while watching a clip and clears when the preview is ready', () => {
  const studio = player(), editor = studio.host.editor;
  editor.selected = 1;
  editor.status.preview_video_building = true;
  studio.refreshPlayer(idleWatch());
  assert.equal(studio.exportStatus.hidden, false);
  assert.equal(studio.exportProgress.hidden, false);
  assert.match(studio.exportMessage.textContent, /Building the video so far/);
  assert.match(studio.fullButton.textContent, /Video so far/);
  assert.equal(studio.fullButton.getAttribute('aria-busy'), 'true');
  assert.equal(studio.screen.firstElementChild.src, '/view/b.mp4');

  editor.status = {ok: true};
  editor.fullLink.hidden = false;
  editor.fullLink.setAttribute('href', '/view/preview.mp4');
  editor.previewVideo = {boxes: 2, total: 3};
  studio.refreshPlayer(idleWatch());
  assert.equal(studio.exportStatus.hidden, true);
  assert.equal(studio.exportProgress.hidden, true);
  assert.equal(studio.fullButton.disabled, false);
  assert.equal(studio.fullButton.getAttribute('aria-busy'), 'false');
});

test('a failed preview explains the disabled button beside the viewer', () => {
  const studio = player();
  studio.host.editor.status.preview_error = 'Video so far skipped: the segment videos have different aspect ratios.';
  studio.refreshPlayer(idleWatch());
  assert.equal(studio.exportStatus.hidden, false);
  assert.equal(studio.exportProgress.hidden, true);
  assert.match(studio.exportMessage.textContent, /different aspect ratios/);
  assert.match(studio.fullButton.textContent, /unavailable/);
  assert.equal(studio.fullButton.disabled, true);
});

test('an older preview stays playable while the next one builds', () => {
  const studio = player(), editor = studio.host.editor;
  editor.status.preview_video_building = true;
  editor.fullLink.hidden = false;
  editor.fullLink.setAttribute('href', '/view/preview.mp4');
  editor.previewVideo = {boxes: 2, total: 3};
  studio.view = 'full';
  studio.refreshPlayer(idleWatch());
  assert.equal(studio.fullButton.disabled, false);
  assert.equal(studio.screen.firstElementChild.src, '/view/preview.mp4');
  assert.equal(studio.exportStatus.hidden, false);
  assert.match(studio.exportMessage.textContent, /Updating the video so far/);
});

test('partial video build stays non-blocking while clip take plays and clears when ready', () => {
  const studio = player(), editor = studio.host.editor;
  editor.selected = 1;
  editor.status.partial_video_building = true;
  studio.refreshPlayer(idleWatch());
  assert.equal(studio.exportStatus.hidden, false);
  assert.equal(studio.exportProgress.hidden, false);
  assert.match(studio.exportMessage.textContent, /Building the partial video/);
  assert.match(studio.fullButton.textContent, /Partial video · building/);
  assert.equal(studio.fullButton.disabled, true);
  assert.equal(studio.fullButton.getAttribute('aria-busy'), 'true');
  assert.equal(studio.screen.firstElementChild.src, '/view/b.mp4');

  editor.status = {ok: true};
  editor.fullLink.hidden = false;
  editor.fullLink.setAttribute('href', '/view/seq_partial.mp4');
  editor.partialVideo = {rendered: 1, boxes: 34};
  studio.refreshPlayer(idleWatch());
  assert.equal(studio.exportStatus.hidden, true);
  assert.equal(studio.exportProgress.hidden, true);
  assert.equal(studio.fullButton.disabled, false);
  assert.equal(studio.fullButton.getAttribute('aria-busy'), 'false');

  editor.status = {ok: true, partial_video_building: true};
  studio.refreshPlayer(idleWatch());
  assert.equal(studio.exportStatus.hidden, false);
  assert.equal(studio.exportProgress.hidden, false);
  assert.match(studio.exportMessage.textContent, /Updating the partial video/);
  assert.equal(studio.fullButton.disabled, false);
  assert.equal(studio.fullButton.getAttribute('aria-busy'), 'true');
});
