import {test} from 'node:test';
import assert from 'node:assert/strict';
import {installDom, findAll, buttonNamed} from './fake_dom.mjs';
import {
  CameraPickerModal,
  computeCameraCuePatch,
  summarizeShotCamera,
} from '../../web/h3c_camera_picker.mjs';

installDom();

test('computeCameraCuePatch maps framing only without touching movement cues', () => {
  const patch = computeCameraCuePatch({framingId: 'comp-ots-low'});
  assert.equal(patch.shot_size, 'Medium close-up');
  assert.match(patch.composition, /Low Over-the-Shoulder/i);
  assert.match(patch.camera_position, /over-the-shoulder/i);
  assert.ok(patch.depth_of_field);
  assert.equal('camera_movement' in patch, false);
  assert.equal('camera_direction' in patch, false);
});

test('computeCameraCuePatch maps movement variants and clears stale direction on Static Shot', () => {
  const arcPatch = computeCameraCuePatch({movementId: 'move-arc-180', variantId: 'arc-left'});
  assert.deepEqual(arcPatch, {
    camera_movement: 'Arc Shot',
    camera_direction: 'Curved arc circling left around the subject',
  });
  const staticPatch = computeCameraCuePatch({movementId: 'move-static'});
  assert.deepEqual(staticPatch, {
    camera_movement: 'Static Shot',
    camera_direction: '',
  });
});

test('computeCameraCuePatch enforces rig Camera position overlap rules', () => {
  const autoFill = computeCameraCuePatch({movementId: 'move-selfie', existingCameraPosition: ''});
  assert.equal(autoFill.camera_movement, 'Selfie Handheld');
  assert.match(autoFill.camera_position, /front-facing handheld/i);

  const preservedExisting = computeCameraCuePatch({
    movementId: 'move-selfie',
    existingCameraPosition: 'Low worm angle',
    includeRigPosition: false,
  });
  assert.equal('camera_position' in preservedExisting, false);

  const preservedPaired = computeCameraCuePatch({
    framingId: 'size-ws',
    movementId: 'move-selfie',
    includeRigPosition: false,
  });
  assert.match(preservedPaired.camera_position, /eye-level/i);

  const overrideRig = computeCameraCuePatch({
    framingId: 'size-ws',
    movementId: 'move-selfie',
    includeRigPosition: true,
  });
  assert.match(overrideRig.camera_position, /front-facing handheld/i);
});

test('summarizeShotCamera returns compact framing and movement labels', () => {
  assert.deepEqual(summarizeShotCamera({}), {framing: '', movement: '', count: 0});
  assert.deepEqual(
    summarizeShotCamera({shot_size: 'Medium close-up', camera_movement: '180° Arc', camera_position: 'Low'}),
    {framing: 'Medium close-up', movement: '180° Arc', count: 3},
  );
});

test('CameraPickerModal supports search, category + angle cross-list, mode switching, variants, overlap toggle and Apply', () => {
  const applied = [];
  const modal = new CameraPickerModal({
    onApply: (patch) => {
      applied.push(patch);
      return {ok: true};
    },
    onClear: () => ({ok: true}),
  });
  modal.open({shotNumber: 2, initialMode: 'framing', currentCues: {}});

  // All 55 framing cards rendered (plus 9 quick picks when on All)
  const framingCards = findAll(modal.root, (n) => n.classList?.contains('h3cp-card'));
  assert.equal(framingCards.length, 55 + 9);

  // Angle & Roll includes 11 own + 6 cross-listed = 17
  const anglePill = findAll(modal.root, (n) => n.classList?.contains('h3cp-cat') && /Angle & Roll/.test(n.textContent))[0];
  anglePill.click();
  const angleCards = findAll(modal.root, (n) => n.classList?.contains('h3cp-card'));
  assert.equal(angleCards.length, 17);
  assert.ok(angleCards.some((c) => c.dataset.id === 'comp-ots-low'));

  // Stage Low Over-the-Shoulder
  angleCards.find((c) => c.dataset.id === 'comp-ots-low').click();

  // Switch to Movement & Shots tab, search 'snorricam'
  const moveTab = findAll(modal.root, (n) => n.getAttribute?.('role') === 'tab' && /Movement/.test(n.textContent))[0];
  moveTab.click();
  const search = findAll(modal.root, (n) => n.getAttribute?.('aria-label') === 'Search camera presets')[0];
  search.value = 'snorricam';
  search.fire('input');
  const foundMoves = findAll(modal.root, (n) => n.classList?.contains('h3cp-card'));
  assert.equal(foundMoves.length, 1);
  assert.equal(foundMoves[0].dataset.id, 'move-mount-rig');
  foundMoves[0].click();

  // Overlap checkbox appears because both Framing and a rig movement are staged, defaulting unchecked
  const rigChk = findAll(modal.root, (n) => n.getAttribute?.('aria-label') === 'Also update Camera position for rig')[0];
  assert.ok(rigChk);
  assert.equal(rigChk.checked, false);

  // Clear search, switch to 180° Arc and choose Arc Right variant
  search.value = '';
  search.fire('input');
  const arcCard = findAll(modal.root, (n) => n.classList?.contains('h3cp-card') && n.dataset.id === 'move-arc-180')[0];
  arcCard.click();
  const arcRightChip = findAll(modal.root, (n) => n.classList?.contains('h3cp-vchip') && n.textContent === 'Arc Right')[0];
  arcRightChip.click();

  buttonNamed(modal.root, 'Apply to Shot 2').click();
  assert.equal(applied.length, 1);
  assert.equal(applied[0].shot_size, 'Medium close-up');
  assert.equal(applied[0].camera_movement, 'Arc Shot');
  assert.match(applied[0].camera_direction, /circling right/i);
  assert.equal(modal.isOpen(), false);
  modal.destroy();
});

test('CameraPickerModal replaces broken movement GIF with fallback tile and keeps card selectable', () => {
  const applied = [];
  const modal = new CameraPickerModal({onApply: (patch) => { applied.push(patch); return {ok: true}; }});
  modal.open({shotNumber: 1, initialMode: 'movement', currentCues: {}});

  const fpvCard = findAll(modal.root, (n) => n.classList?.contains('h3cp-card') && n.dataset.id === 'move-fpv')[0];
  const img = findAll(fpvCard, (n) => n.tagName === 'IMG')[0];
  assert.ok(img);
  img.fire('error');
  assert.equal(findAll(fpvCard, (n) => n.classList?.contains('h3cp-fallback')).length, 1);
  assert.match(fpvCard.textContent, /GIF pending/);

  fpvCard.click();
  buttonNamed(modal.root, 'Apply to Shot 1').click();
  assert.equal(applied.length, 1);
  assert.equal(applied[0].camera_movement, 'FPV Flythrough');
  modal.destroy();
});

test('CameraPickerModal supports double-click apply, Escape close, inline errors, and read-only lock', () => {
  let failNext = true;
  const applied = [];
  const modal = new CameraPickerModal({
    onApply: (patch) => {
      if (failNext) return {ok: false, error: 'Prompt changed outside modal.'};
      applied.push(patch);
      return {ok: true};
    },
  });
  modal.open({shotNumber: 1, initialMode: 'framing', currentCues: {}});
  const wsCard = findAll(modal.root, (n) => n.classList?.contains('h3cp-card') && n.dataset.id === 'size-ws')[0];
  wsCard.fire('dblclick');
  assert.equal(modal.isOpen(), true);
  assert.match(modal.root.textContent, /Prompt changed outside modal\./);

  failNext = false;
  wsCard.fire('dblclick');
  assert.equal(applied.length, 1);
  assert.equal(applied[0].shot_size, 'Wide shot');
  assert.equal(modal.isOpen(), false);

  modal.open({shotNumber: 1, initialMode: 'framing', currentCues: {}, readOnly: true});
  const applyBtn = buttonNamed(modal.root, 'Apply to Shot 1');
  assert.equal(applyBtn.disabled, true);
  modal.root.dispatchEvent({type: 'keydown', key: 'Escape', bubbles: true, preventDefault() {}});
  assert.equal(modal.isOpen(), false);
  modal.destroy();
});
