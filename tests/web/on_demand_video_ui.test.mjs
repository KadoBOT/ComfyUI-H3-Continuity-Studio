import test from 'node:test';
import assert from 'node:assert/strict';
import {installDom} from './fake_dom.mjs';
import {TimelineEditor} from '../../web/h3c_timeline_editor.mjs';

installDom();

function editorWithStatus(boxes, status) {
  const editor = Object.create(TimelineEditor.prototype);
  editor.state = {version: 1, boxes};
  editor.selected = 1;
  editor.status = status;
  editor.queuing = false;
  editor.videoClock = status?.full_video_clock ?? status?.preview_video?.clock ?? null;
  editor.pickedLayer = () => null;
  return editor;
}

test('joinPreviewRegion stays available before a joined video is built when clips around the join are rendered', () => {
  const boxes = [
    {id: 'a', frames: 48, prompt: 'First'},
    {id: 'b', frames: 48, prompt: 'Second'},
    {id: 'c', frames: 48, prompt: 'Third'},
  ];
  const unbuiltSoFar = {
    ok: true,
    full_video: null,
    boxes: [{status: 'done'}, {status: 'done'}, {status: 'pending'}],
    video_export: {mode: 'so_far', can_build: true, boxes: 2, total: 3, ready: false, building: false},
  };
  const editor = editorWithStatus(boxes, unbuiltSoFar);
  const region = editor.joinPreviewRegion(1);
  assert.deepEqual(region, {start: 0.25, end: 3.75});

  // Clip 3 (index 2) is beyond video_export.boxes (2), so Play join must stay hidden.
  assert.equal(editor.joinPreviewRegion(2), null);

  // Full unbuilt timeline covers all joins.
  editor.status = {
    ok: true,
    full_video: null,
    boxes: [{status: 'done'}, {status: 'done'}, {status: 'done'}],
    video_export: {mode: 'full', can_build: true, boxes: 3, total: 3, ready: false, building: false},
  };
  assert.deepEqual(editor.joinPreviewRegion(2), {start: 2.25, end: 5.75});
});
