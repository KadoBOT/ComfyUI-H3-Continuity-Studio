import test from 'node:test';
import assert from 'node:assert/strict';
import { commitClipEditsForRender, rebaseAfterLengthChange } from '../../web/h3c_timeline_model.mjs?v=94aa7e72e515';

function makeBox(overrides = {}) {
  const baseFile = { filename: 'mask_base.png', subfolder: 'h3_previews', type: 'output' };
  const imgA = { filename: 'guide_a.png', subfolder: 'h3_previews', type: 'output' };
  const imgB = { filename: 'guide_b.png', subfolder: 'h3_previews', type: 'output' };
  return {
    id: 'b1',
    frames: 90,
    cut: true,
    prompt: 'Clip 1',
    seed: 1,
    patches: [
      {
        id: 'p1',
        kind: 'keyframe_chunk',
        in_frame: 10,
        out_frame: 70,
        prompt: 'Edit object',
        seed: 2,
        lock_to_boxes: true,
        guide_frame: 20,
        keyframe_image: imgA,
        keyframe_guides: [
          { frame: 20, image: imgA, retouch_prompt: 'A' },
          { frame: 21, image: imgB, retouch_prompt: 'B' },
          { frame: 60, image: imgB, retouch_prompt: 'C' },
        ],
        spatial_mask: {
          file: baseFile,
          keyframes: [
            { frame: 10, tx: 0, ty: 0, sx: 1, sy: 1, rot_deg: 0 },
            { frame: 40, tx: 20, ty: 0, sx: 1, sy: 1, rot_deg: 10 },
          ],
        },
        visual_boxes: [
          {
            id: 1,
            intent: 'change',
            note: 'Target',
            keyframes: [
              { frame: 10, bbox: [0.1, 0.1, 0.2, 0.2], visible: true },
              { frame: 60, bbox: [0.4, 0.4, 0.2, 0.2], visible: true },
            ],
          },
        ],
      },
    ],
    previews: [{ frame: 10, image: imgA }, { frame: 80, image: imgB }],
    plate_changes: [{ frame: 5, slot: 'image1', revision: 'r1' }, { frame: 40, slot: 'image1', revision: 'r2' }],
    switch: { fade: 0, cuts: [{ at: 20, to: 'l2' }, { at: 60, to: 'b1' }] },
    ...overrides,
  };
}

test('commitClipEditsForRender remaps patches, visual_boxes, spatial_mask, guides, previews, plate_changes, and switch.cuts for 2x + reverse + trim', () => {
  const state = {
    version: 1,
    boxes: [makeBox({ trim_in: 10, trim_out: 70, speed: 2.0, reverse: true })],
  };
  const committed = commitClipEditsForRender(state, 0, 39);
  assert.equal(committed, true);
  const box = state.boxes[0];
  assert.equal(box.frames, 30);
  assert.equal(box.speed, undefined);
  assert.equal(box.reverse, undefined);
  assert.equal(box.trim_in, undefined);
  assert.equal(box.trim_out, undefined);

  const patch = box.patches[0];
  assert.equal(patch.in_frame, 0);
  assert.equal(patch.out_frame, 30);
  // Visual box keyframes should be reversed and ascending within [0, 30)
  const vbFrames = patch.visual_boxes[0].keyframes.map((k) => k.frame);
  assert.deepEqual(vbFrames, [4, 29]);
  // Spatial mask keyframes reversed and ascending
  const smFrames = patch.spatial_mask.keyframes.map((k) => k.frame);
  assert.deepEqual(smFrames, [14, 29]);
  // Keyframe guides deduplicated on 2x collision (20 & 21 both map to 24) and sorted ascending
  const kgFrames = patch.keyframe_guides.map((g) => g.frame);
  assert.deepEqual(kgFrames, [4, 24]);
  // Switch cuts reversed with pre-cut target video and sorted ascending
  assert.deepEqual(box.switch.cuts, [
    { at: 5, to: 'l2' },
    { at: 25, to: 'b1' },
  ]);
  // Plate changes reversed: frame 0 carries r2 (active at 69), transitioning to r1 at mapPoint(39) = 15
  assert.deepEqual(box.plate_changes, [
    { frame: 0, slot: 'image1', revision: 'r2' },
    { frame: 15, slot: 'image1', revision: 'r1' },
  ]);
});

test('rebaseAfterLengthChange ignores speed and reverse when isFreeze is true', () => {
  const box = makeBox();
  rebaseAfterLengthChange(box, 10, 50, true, { trimOut: 60, speed: 2.0, reverse: true, isFreeze: true });
  const patch = box.patches[0];
  assert.equal(patch.in_frame, 0);
  assert.equal(patch.out_frame, 50);
  assert.deepEqual(patch.visual_boxes[0].keyframes.map((k) => k.frame), [0, 49]);
});
