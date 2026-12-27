import {test} from 'node:test';
import assert from 'node:assert/strict';
import {installDom, findAll, buttonNamed} from './fake_dom.mjs';
import {
  CameraPickerModal,
  computeCameraCuePatch,
  matchCameraSelection,
  recommendCameraSubjects,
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
  const framingCards = findAll(modal.root, (n) => n.classList?.contains('h3cam-card'));
  assert.equal(framingCards.length, 55 + 9);

  // Angle & Roll includes 11 own + 6 cross-listed = 17
  const anglePill = findAll(modal.root, (n) => n.classList?.contains('h3cam-cat') && /Angle & Roll/.test(n.textContent))[0];
  anglePill.click();
  const angleCards = findAll(modal.root, (n) => n.classList?.contains('h3cam-card'));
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
  const foundMoves = findAll(modal.root, (n) => n.classList?.contains('h3cam-card'));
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
  const arcCard = findAll(modal.root, (n) => n.classList?.contains('h3cam-card') && n.dataset.id === 'move-arc-180')[0];
  arcCard.click();
  const arcRightChip = findAll(modal.root, (n) => n.classList?.contains('h3cam-vchip') && n.textContent === 'Arc Right')[0];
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

  const fpvCard = findAll(modal.root, (n) => n.classList?.contains('h3cam-card') && n.dataset.id === 'move-fpv')[0];
  const img = findAll(fpvCard, (n) => n.tagName === 'IMG')[0];
  assert.ok(img);
  img.fire('error');
  assert.equal(findAll(fpvCard, (n) => n.classList?.contains('h3cam-fallback')).length, 1);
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
  const wsCard = findAll(modal.root, (n) => n.classList?.contains('h3cam-card') && n.dataset.id === 'size-ws')[0];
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

test('CameraPickerModal uses isolated #h3cam-style and .h3cam-* classes even when #h3cp-style already exists', () => {
  const existing = document.createElement('style');
  existing.id = 'h3cp-style';
  existing.textContent = '.h3cp-thumb{width:22px;height:22px}';
  document.head.append(existing);

  const modal = new CameraPickerModal({onApply: () => ({ok: true})});
  modal.open({shotNumber: 1, initialMode: 'framing', currentCues: {}});

  const camStyle = document.getElementById('h3cam-style');
  assert.ok(camStyle, 'CameraPickerModal must inject its own #h3cam-style');
  assert.match(camStyle.textContent, /\.h3cam-dialog/);
  assert.equal(modal.root.className, 'h3cam');
  const h3cpNodes = findAll(modal.root, (n) => /\bh3cp(?:-|\b)/.test(n.className || ''));
  assert.equal(h3cpNodes.length, 0, 'Modal must not emit any .h3cp / .h3cp-* classes');
  assert.ok(findAll(modal.root, (n) => n.classList?.contains('h3cam-card')).length > 0);
  modal.destroy();
});

test('CameraPickerModal updates card selection in place, reconciles rig overlap on dblclick, and syncs UI on failed dblclick', () => {
  let failNext = false;
  const applied = [];
  const modal = new CameraPickerModal({
    onApply: (patch) => {
      if (failNext) return {ok: false, error: 'Rejected'};
      applied.push(patch);
      return {ok: true};
    },
  });
  modal.open({shotNumber: 1, initialMode: 'framing', currentCues: {}});

  // Clicking a card preserves exact dialog, body, and card DOM nodes (preserves scroll, GIFs, and browser dblclick)
  const dialogBefore = modal.root.firstElementChild;
  const wsCardBefore = findAll(modal.root, (n) => n.dataset?.id === 'size-ws')[0];
  wsCardBefore.click();
  assert.equal(modal.root.firstElementChild, dialogBefore, 'Dialog must not be replaced on card click');
  const wsCardAfter = findAll(modal.root, (n) => n.dataset?.id === 'size-ws')[0];
  assert.equal(wsCardAfter, wsCardBefore, 'Clicked card node must stay mounted in place');
  assert.equal(wsCardAfter.getAttribute('aria-pressed'), 'true');
  assert.ok(findAll(wsCardAfter, (n) => n.classList?.contains('h3cam-check')).length === 1);

  // Clicking again unstages in place
  wsCardAfter.click();
  assert.equal(wsCardAfter.getAttribute('aria-pressed'), 'false');
  assert.equal(findAll(wsCardAfter, (n) => n.classList?.contains('h3cam-check')).length, 0);

  // Staging rig movement alone (empty camera_position) then dblclick on framing must NOT overwrite framing camera_position
  const moveTab = findAll(modal.root, (n) => n.getAttribute?.('role') === 'tab' && /Movement/.test(n.textContent))[0];
  moveTab.click();
  findAll(modal.root, (n) => n.dataset?.id === 'move-selfie')[0].click();
  const framingTab = findAll(modal.root, (n) => n.getAttribute?.('role') === 'tab' && /Framing/.test(n.textContent))[0];
  framingTab.click();
  findAll(modal.root, (n) => n.dataset?.id === 'size-ws')[0].fire('dblclick');
  assert.equal(applied.length, 1);
  assert.match(applied[0].camera_position, /eye-level/i);
  assert.doesNotMatch(applied[0].camera_position, /front-facing handheld/i);

  // Failed dblclick leaves card visibly selected and Apply button enabled
  failNext = true;
  modal.open({shotNumber: 1, initialMode: 'framing', currentCues: {}});
  const ecuCard = findAll(modal.root, (n) => n.dataset?.id === 'size-ecu')[0];
  ecuCard.fire('dblclick');
  assert.equal(modal.isOpen(), true);
  assert.equal(ecuCard.getAttribute('aria-pressed'), 'true');
  assert.equal(buttonNamed(modal.root, 'Apply to Shot 1').disabled, false);
  assert.match(modal.root.textContent, /Extreme Close-Up/);
  modal.destroy();
});

test('CameraPickerModal handles single keydown with stopPropagation, ignores Enter in search, and traps focus', () => {
  const proto = Object.getPrototypeOf(document.createElement('div'));
  proto.focus ??= function focus() { document.activeElement = this; };

  const winListeners = [];
  const origAdd = globalThis.addEventListener;
  const origRemove = globalThis.removeEventListener;
  globalThis.addEventListener = (type, fn) => { if (type === 'keydown') winListeners.push(fn); };
  globalThis.removeEventListener = (type, fn) => {
    const idx = winListeners.indexOf(fn);
    if (idx >= 0) winListeners.splice(idx, 1);
  };
  const dispatchBubblingKey = (target, key, extra = {}) => {
    let stopped = false;
    let prevented = false;
    const ev = {
      type: 'keydown', key, target, bubbles: true, ...extra,
      preventDefault() { prevented = true; },
      stopPropagation() { stopped = true; },
    };
    target.dispatchEvent(ev);
    if (!stopped) {
      for (const fn of [...winListeners]) fn(ev);
    }
    return {stopped, prevented};
  };

  try {
    let applyCalls = 0;
    const modal = new CameraPickerModal({
      onApply: () => {
        applyCalls += 1;
        return {ok: false, error: 'Blocked'};
      },
    });
    const trigger = document.createElement('button');
    trigger.focus();
    modal.open({shotNumber: 1, initialMode: 'framing', currentCues: {}});

    // Initial focus moves inside modal (to search input)
    const search = findAll(modal.root, (n) => n.getAttribute?.('aria-label') === 'Search camera presets')[0];
    assert.equal(document.activeElement, search, 'Opening modal must move focus into the dialog');

    // Stage framing preset, then press Enter while typing in search -> must NOT commit
    findAll(modal.root, (n) => n.dataset?.id === 'size-ws')[0].click();
    search.focus();
    dispatchBubblingKey(search, 'Enter');
    assert.equal(applyCalls, 0, 'Enter inside search input must not commit staged selection');

    // Press Enter on dialog (non-button, non-search) with failing onApply -> must fire ONCE, not twice via window bubbling
    const dialog = modal.root.firstElementChild;
    const enterRes = dispatchBubblingKey(dialog, 'Enter');
    assert.equal(applyCalls, 1, 'Failed Enter commit must invoke onApply exactly once');
    assert.equal(enterRes.stopped, true);

    // Tab wraps from last focusable element back to first, and Shift+Tab wraps backwards
    const focusables = findAll(dialog, (n) =>
      (n.tagName === 'BUTTON' || n.tagName === 'INPUT' || n.tagName === 'SUMMARY')
      && !n.disabled && !n.hidden);
    const first = focusables[0];
    const last = focusables.at(-1);
    last.focus();
    const tabFwd = dispatchBubblingKey(last, 'Tab');
    assert.equal(tabFwd.prevented, true);
    assert.equal(document.activeElement, first);
    const tabBack = dispatchBubblingKey(first, 'Tab', {shiftKey: true});
    assert.equal(tabBack.prevented, true);
    assert.equal(document.activeElement, last);

    // Escape stops propagation so Studio shortcuts don't fire, closes modal, and restores focus
    const escRes = dispatchBubblingKey(dialog, 'Escape');
    assert.equal(escRes.stopped, true);
    assert.equal(modal.isOpen(), false);
    assert.equal(document.activeElement, trigger);
    modal.destroy();
  } finally {
    globalThis.addEventListener = origAdd;
    globalThis.removeEventListener = origRemove;
  }
});

test('CameraPickerModal shows Preview unavailable fallback for broken framing webp and caches it across renders', () => {
  const modal = new CameraPickerModal({onApply: () => ({ok: true})});
  modal.open({shotNumber: 1, initialMode: 'framing', currentCues: {}});

  const wsCard = findAll(modal.root, (n) => n.dataset?.id === 'size-ws')[0];
  const img = findAll(wsCard, (n) => n.tagName === 'IMG')[0];
  assert.ok(img);
  img.fire('error');
  assert.match(wsCard.textContent, /Preview unavailable/);
  assert.doesNotMatch(wsCard.textContent, /GIF pending/);

  // Re-render via tab switch and back: broken asset cache must skip creating a new <img>
  const moveTab = findAll(modal.root, (n) => n.getAttribute?.('role') === 'tab' && /Movement/.test(n.textContent))[0];
  moveTab.click();
  const framingTab = findAll(modal.root, (n) => n.getAttribute?.('role') === 'tab' && /Framing/.test(n.textContent))[0];
  framingTab.click();
  const wsCardAfter = findAll(modal.root, (n) => n.dataset?.id === 'size-ws')[0];
  assert.equal(findAll(wsCardAfter, (n) => n.tagName === 'IMG').length, 0);
  assert.match(wsCardAfter.textContent, /Preview unavailable/);
  modal.destroy();
});

test('CameraPickerModal supports optional Speed and Amplitude pills for non-static moves and hides them on Static Shot', () => {
  const withSpeedAmp = computeCameraCuePatch({
    movementId: 'move-arc-180',
    variantId: 'arc-right',
    cameraSpeed: 'Slow',
    cameraAmplitude: 'Large',
  });
  assert.equal(withSpeedAmp.camera_speed, 'Slow');
  assert.equal(withSpeedAmp.camera_amplitude, 'Large');

  const staticWithSpeed = computeCameraCuePatch({
    movementId: 'move-static',
    cameraSpeed: 'Fast',
    cameraAmplitude: 'Large',
  });
  assert.equal('camera_speed' in staticWithSpeed, false);
  assert.equal('camera_amplitude' in staticWithSpeed, false);

  const applied = [];
  const modal = new CameraPickerModal({onApply: (patch) => { applied.push(patch); return {ok: true}; }});
  modal.open({shotNumber: 1, initialMode: 'movement', currentCues: {}});

  // Stage Static Shot -> no Speed or Amplitude pills shown
  findAll(modal.root, (n) => n.dataset?.id === 'move-static')[0].click();
  assert.equal(findAll(modal.root, (n) => n.getAttribute?.('aria-label') === 'Camera speed Slow').length, 0);

  // Switch to 180° Arc -> Speed & Amplitude pills appear, toggleable
  findAll(modal.root, (n) => n.dataset?.id === 'move-arc-180')[0].click();
  const slowBtn = findAll(modal.root, (n) => n.getAttribute?.('aria-label') === 'Camera speed Slow')[0];
  const smallBtn = findAll(modal.root, (n) => n.getAttribute?.('aria-label') === 'Camera amplitude Small')[0];
  assert.ok(slowBtn);
  assert.ok(smallBtn);
  slowBtn.click();
  smallBtn.click();
  // Toggle Small off then Large on
  findAll(modal.root, (n) => n.getAttribute?.('aria-label') === 'Camera amplitude Small')[0].click();
  findAll(modal.root, (n) => n.getAttribute?.('aria-label') === 'Camera amplitude Large')[0].click();

  buttonNamed(modal.root, 'Apply to Shot 1').click();
  assert.equal(applied.length, 1);
  assert.equal(applied[0].camera_movement, '180° Arc');
  assert.equal(applied[0].camera_speed, 'Slow');
  assert.equal(applied[0].camera_amplitude, 'Large');
  modal.destroy();
});

test('recommendCameraSubjects recommends tailored 2-subject combinations for OTS, Two-Shot, Face-Off, and Split-Depth', () => {
  const subjects = [
    {target: '<Subject 1>', name: 'Mara', description: 'Woman in coat'},
    {target: '<Subject 2>', name: 'Sato', description: 'Detective'},
  ];

  const ots = recommendCameraSubjects({composition: 'Over-the-Shoulder (OTS), balanced two-shot staging'}, subjects);
  assert.equal(ots.recommendedCount, 2);
  assert.equal(ots.kind, 'ots');
  assert.equal(ots.needsMoreSubjects, false);
  assert.equal(ots.options[0].value, "Over <Subject 1>'s shoulder onto <Subject 2>");
  assert.equal(ots.options[0].recommended, true);
  assert.equal(ots.options[1].value, "Over <Subject 2>'s shoulder onto <Subject 1>");
  assert.ok(ots.options.some((o) => o.value === '<Subject 1>' && /Mara/.test(o.hint)));

  const faceoff = recommendCameraSubjects({composition: 'Profile Face-Off, opposing side-profile face-off'}, subjects);
  assert.equal(faceoff.recommendedCount, 2);
  assert.equal(faceoff.options[0].value, '<Subject 1> facing <Subject 2>');

  const split = recommendCameraSubjects({composition: 'Foreground / Background Split, deep split-depth'}, subjects);
  assert.equal(split.recommendedCount, 2);
  assert.equal(split.options[0].value, '<Subject 1> in foreground and <Subject 2> in background');

  const twoShot = recommendCameraSubjects({composition: 'Two-Shot Balanced, balanced two-shot staging'}, subjects);
  assert.equal(twoShot.recommendedCount, 2);
  assert.equal(twoShot.options[0].value, '<Subject 1> and <Subject 2>');

  const single = recommendCameraSubjects({composition: 'Wide Shot, rule-of-thirds'}, subjects);
  assert.equal(single.recommendedCount, 1);
  assert.equal(single.options[0].value, '<Subject 1>');
  assert.ok(single.options.some((o) => o.value === '<Subject 1> and <Subject 2>'));

  const otsOneSubject = recommendCameraSubjects({composition: 'Low Over-the-Shoulder'}, [subjects[0]]);
  assert.equal(otsOneSubject.recommendedCount, 2);
  assert.equal(otsOneSubject.needsMoreSubjects, true);
  assert.equal(otsOneSubject.options[0].value, '<Subject 1>');

  // Modal surfaces 2-subject badge on OTS framing card
  const modal = new CameraPickerModal({onApply: () => ({ok: true})});
  modal.open({shotNumber: 1, initialMode: 'framing', currentCues: {}});
  const otsCard = findAll(modal.root, (n) => n.dataset?.id === 'comp-ots')[0];
  assert.match(otsCard.textContent, /2 subj/);
  modal.destroy();
});

test('CameraPickerModal remembers previous framing, movement variant, speed, amplitude, and rig override when reopened', () => {
  const firstPatch = computeCameraCuePatch({
    framingId: 'comp-ots-low',
    movementId: 'move-arc-180',
    variantId: 'arc-left',
    cameraSpeed: 'Slow',
    cameraAmplitude: 'Large',
  });
  const matched = matchCameraSelection(firstPatch);
  assert.equal(matched.framingId, 'comp-ots-low');
  assert.equal(matched.movementId, 'move-arc-180');
  assert.equal(matched.variantId, 'arc-left');
  assert.equal(matched.cameraSpeed, 'Slow');
  assert.equal(matched.cameraAmplitude, 'Large');

  // Reopening modal with currentCues pre-selects card, variant, speed, and amplitude
  const applied = [];
  const modal = new CameraPickerModal({onApply: (patch) => { applied.push(patch); return {ok: true}; }});
  modal.open({shotNumber: 1, initialMode: 'framing', currentCues: firstPatch});
  const otsCard = findAll(modal.root, (n) => n.dataset?.id === 'comp-ots-low')[0];
  assert.equal(otsCard.getAttribute('aria-pressed'), 'true');
  assert.equal(findAll(modal.root, (n) => n.classList?.contains('h3cam-vchip') && n.textContent === 'Arc Left')[0].getAttribute('aria-pressed'), 'true');
  assert.equal(findAll(modal.root, (n) => n.getAttribute?.('aria-label') === 'Camera speed Slow')[0].getAttribute('aria-pressed'), 'true');
  assert.equal(findAll(modal.root, (n) => n.getAttribute?.('aria-label') === 'Camera amplitude Large')[0].getAttribute('aria-pressed'), 'true');

  // Toggling previously-remembered Slow speed off clears camera_speed on Apply
  findAll(modal.root, (n) => n.getAttribute?.('aria-label') === 'Camera speed Slow')[0].click();
  buttonNamed(modal.root, 'Apply to Shot 1').click();
  assert.equal(applied.length, 1);
  assert.equal(applied[0].camera_speed, '');
  assert.equal(applied[0].camera_amplitude, 'Large');

  // Rig override is also remembered when reopening with framing + rig override applied
  const rigPatch = computeCameraCuePatch({
    framingId: 'size-ws',
    movementId: 'move-selfie',
    includeRigPosition: true,
  });
  modal.open({shotNumber: 1, initialMode: 'movement', currentCues: rigPatch});
  const rigChk = findAll(modal.root, (n) => n.getAttribute?.('aria-label') === 'Also update Camera position for rig')[0];
  assert.ok(rigChk);
  assert.equal(rigChk.checked, true);
  modal.destroy();
});

test('CameraPickerModal supports movement-only mode, custom copy/quickMovementIds, showRigPosition:false, (patch, selection), and initialSelection recall', () => {
  const calls = [];
  const customQuick = [
    'move-whip-pan', 'move-push-pull', 'move-zoom', 'move-side-track',
    'move-pan', 'move-orbit-360', 'move-crane', 'move-handheld',
  ];
  const modal = new CameraPickerModal({
    modes: ['movement'],
    showRigPosition: false,
    title: 'Pick bridge camera movement',
    subtitle: 'Choose a camera move to carry the shot across the cut',
    applyLabel: 'Apply movement',
    quickMovementIds: customQuick,
    onApply: (patch, selection) => {
      calls.push({patch, selection});
      return {ok: true};
    },
    onClear: () => ({ok: true}),
  });

  modal.open({currentCues: {}});

  // Hides framing/movement mode tablist and renders custom header & apply label
  assert.equal(findAll(modal.root, (n) => n.classList?.contains('h3cam-modes')).length, 0);
  assert.equal(findAll(modal.root, (n) => n.getAttribute?.('role') === 'tab').length, 0);
  assert.match(modal.root.textContent, /Pick bridge camera movement/);
  assert.match(modal.root.textContent, /Choose a camera move to carry the shot across the cut/);
  assert.ok(buttonNamed(modal.root, 'Apply movement'));

  // Shows only movement cards: 8 quick picks + 30 movements = 38 cards, zero framing cards
  const cards = findAll(modal.root, (n) => n.classList?.contains('h3cam-card'));
  assert.equal(cards.length, 8 + 30);
  assert.equal(cards.some((c) => c.dataset.id.startsWith('size-') || c.dataset.id.startsWith('comp-')), false);
  assert.equal(cards[0].dataset.id, 'move-whip-pan');

  // Rig movement hides rig-position control and omits camera_position from patch when showRigPosition: false
  findAll(modal.root, (n) => n.dataset?.id === 'move-selfie')[0].click();
  assert.equal(findAll(modal.root, (n) => n.getAttribute?.('aria-label') === 'Also update Camera position for rig').length, 0);
  buttonNamed(modal.root, 'Apply movement').click();
  assert.equal(calls.length, 1);
  assert.equal('camera_position' in calls[0].patch, false);
  assert.equal(calls[0].selection.movementId, 'move-selfie');

  // Pick Whip-pan -> Whip-pan Right -> Fast -> Large and verify (patch, selection)
  modal.open({currentCues: {}});
  findAll(modal.root, (n) => n.dataset?.id === 'move-whip-pan')[0].click();
  findAll(modal.root, (n) => n.classList?.contains('h3cam-vchip') && n.textContent === 'Whip-pan Right')[0].click();
  findAll(modal.root, (n) => n.getAttribute?.('aria-label') === 'Camera speed Fast')[0].click();
  findAll(modal.root, (n) => n.getAttribute?.('aria-label') === 'Camera amplitude Large')[0].click();
  buttonNamed(modal.root, 'Apply movement').click();

  assert.equal(calls.length, 2);
  assert.equal(calls[1].patch.camera_movement, 'Whip-pan');
  assert.match(calls[1].patch.camera_direction, /right/i);
  assert.equal(calls[1].patch.camera_speed, 'Fast');
  assert.equal(calls[1].patch.camera_amplitude, 'Large');
  assert.equal(calls[1].selection.movementId, 'move-whip-pan');
  assert.equal(calls[1].selection.variantId, 'whip-right');
  assert.equal(calls[1].selection.movement.id, 'move-whip-pan');
  assert.equal(calls[1].selection.variant.id, 'whip-right');
  assert.equal(calls[1].selection.cameraSpeed, 'Fast');
  assert.equal(calls[1].selection.cameraAmplitude, 'Large');

  // Reopen with initialSelection (including lowercase speed/amplitude from bridge schema) recalls staged pills
  modal.open({
    initialSelection: {
      movementId: 'move-whip-pan',
      variantId: 'whip-right',
      cameraSpeed: 'fast',
      cameraAmplitude: 'large',
    },
  });
  const whipCard = findAll(modal.root, (n) => n.dataset?.id === 'move-whip-pan')[0];
  assert.equal(whipCard.getAttribute('aria-pressed'), 'true');
  assert.equal(findAll(modal.root, (n) => n.classList?.contains('h3cam-vchip') && n.textContent === 'Whip-pan Right')[0].getAttribute('aria-pressed'), 'true');
  assert.equal(findAll(modal.root, (n) => n.getAttribute?.('aria-label') === 'Camera speed Fast')[0].getAttribute('aria-pressed'), 'true');
  assert.equal(findAll(modal.root, (n) => n.getAttribute?.('aria-label') === 'Camera amplitude Large')[0].getAttribute('aria-pressed'), 'true');
  modal.destroy();
});

test('CameraPickerModal.open recalls initialSelection.framingId directly', () => {
  const modal = new CameraPickerModal({onApply: () => ({ok: true})});
  modal.open({
    shotNumber: 1,
    initialMode: 'framing',
    currentCues: {composition: 'Custom non-catalog description'},
    initialSelection: {
      framingId: 'lens-fisheye-low-8',
      movementId: 'move-side-track',
      variantId: 'side-track',
      cameraSpeed: 'fast',
      cameraAmplitude: 'large',
    },
  });
  assert.equal(modal.stagedFramingId, 'lens-fisheye-low-8');
  assert.equal(modal.stagedMovementId, 'move-side-track');
  assert.equal(modal.stagedVariantId, 'side-track');
  assert.equal(modal.stagedSpeed, 'Fast');
  assert.equal(modal.stagedAmplitude, 'Large');
  const fisheyeCard = findAll(modal.root, (n) => n.dataset?.id === 'lens-fisheye-low-8')[0];
  assert.ok(fisheyeCard);
  assert.equal(fisheyeCard.getAttribute('aria-pressed'), 'true');
  modal.destroy();
});

test('CameraPickerModal 2-axis combiner dims incompatible cards with tooltips, stages recipes, and promotes Move 2 on Move 1 unstage', () => {
  // Helper unit checks for 2-axis patch, summary, and lossless match
  const spiralPatch = computeCameraCuePatch({
    movementId: 'move-orbit-360',
    variantId: 'orbit-cw',
    secondaryMovementId: 'move-crane',
    secondaryVariantId: 'crane-up',
    cameraSpeed: 'Slow',
    cameraAmplitude: 'Large',
  });
  assert.equal(spiralPatch.camera_movement, 'Orbit');
  assert.equal(spiralPatch.camera_secondary_movement, 'Crane Up');
  assert.match(spiralPatch.camera_secondary_direction, /ascent/i);
  assert.deepEqual(
    summarizeShotCamera({shot_size: 'Wide shot', ...spiralPatch}),
    {framing: 'Wide shot', movement: 'Orbit + Crane Up', count: 7},
  );
  const spiralMatched = matchCameraSelection(spiralPatch);
  assert.equal(spiralMatched.movementId, 'move-orbit-360');
  assert.equal(spiralMatched.variantId, 'orbit-cw');
  assert.equal(spiralMatched.secondaryMovementId, 'move-crane');
  assert.equal(spiralMatched.secondaryVariantId, 'crane-up');

  const calls = [];
  const modal = new CameraPickerModal({
    onApply: (patch, selection) => {
      calls.push({patch, selection});
      return {ok: true};
    },
  });
  modal.open({shotNumber: 1, initialMode: 'movement', currentCues: {}});

  // Stage Move 1: 360° Orbit (orbit-cw), then enter Slot 2 via "+ Combine 2nd move"
  const orbitCard = findAll(modal.root, (n) => n.classList?.contains('h3cam-card') && n.dataset.id === 'move-orbit-360')[0];
  orbitCard.click();
  const combineBtn = buttonNamed(modal.root, '+ Combine 2nd move');
  assert.ok(combineBtn, 'Expected "+ Combine 2nd move" button after staging Move 1');
  combineBtn.click();

  // Conflicting cards get dimmed with aria-disabled="true", exact 4-6 word tooltip, and ignore clicks
  const sideTrackCard = findAll(modal.root, (n) => n.classList?.contains('h3cam-card') && n.dataset.id === 'move-side-track')[0];
  const staticCard = findAll(modal.root, (n) => n.classList?.contains('h3cam-card') && n.dataset.id === 'move-static')[0];
  assert.equal(sideTrackCard.getAttribute('aria-disabled'), 'true');
  assert.equal(sideTrackCard.classList.contains('h3cam-card-disabled'), true);
  assert.equal(sideTrackCard.title, 'Both moves slide or orbit laterally');
  assert.match(sideTrackCard.textContent, /Both moves slide or orbit laterally/);
  assert.equal(staticCard.getAttribute('aria-disabled'), 'true');
  assert.equal(staticCard.title, 'Static lock cannot combine with motion');

  // Clicking or double-clicking a dimmed card does nothing (never clears Move 1 or applies)
  sideTrackCard.click();
  sideTrackCard.fire('dblclick');
  assert.equal(modal.stagedMovementId, 'move-orbit-360');
  assert.equal(modal.stagedSecondaryMovementId, null);
  assert.equal(calls.length, 0);

  // Stage compatible Move 2: Crane -> choose Crane Up independently of Move 1's Reverse Orbit
  const craneCard = findAll(modal.root, (n) => n.classList?.contains('h3cam-card') && n.dataset.id === 'move-crane')[0];
  assert.notEqual(craneCard.getAttribute('aria-disabled'), 'true');
  craneCard.click();
  assert.equal(modal.stagedSecondaryMovementId, 'move-crane');
  const craneUpChip = findAll(modal.root, (n) => n.classList?.contains('h3cam-vchip') && n.textContent === 'Crane Up')[0];
  const reverseOrbitChip = findAll(modal.root, (n) => n.classList?.contains('h3cam-vchip') && n.textContent === 'Reverse Orbit')[0];
  assert.ok(craneUpChip, 'Move 2 variant chips must render independently');
  assert.ok(reverseOrbitChip, 'Move 1 variant chips must include Reverse Orbit');
  craneUpChip.click();
  reverseOrbitChip.click();
  assert.equal(modal.stagedVariantId, 'reverse-orbit');
  assert.equal(modal.stagedSecondaryVariantId, 'crane-up');

  // Click Psychedelic Vertigo recipe pill -> stages both moves + default Slow/Normal tuning
  const vertigoRecipe = findAll(modal.root, (n) => n.dataset?.recipeId === 'combo-psychedelic-vertigo')[0];
  assert.ok(vertigoRecipe, 'Expected Combos & Weird Recipes strip with Psychedelic Vertigo');
  vertigoRecipe.click();
  assert.equal(modal.stagedMovementId, 'move-dolly-zoom');
  assert.equal(modal.stagedVariantId, 'dz-in');
  assert.equal(modal.stagedSecondaryMovementId, 'move-roll');
  assert.equal(modal.stagedSecondaryVariantId, 'roll-cw');
  assert.equal(modal.stagedSpeed, 'Slow');
  assert.equal(modal.stagedAmplitude, 'Normal');
  assert.equal(vertigoRecipe.getAttribute('aria-pressed'), 'true');

  // Searching 'weird' matches weird recipes cleanly without showing empty state
  const search = findAll(modal.root, (n) => n.getAttribute?.('aria-label') === 'Search camera presets')[0];
  search.value = 'weird';
  search.fire('input');
  assert.ok(findAll(modal.root, (n) => n.dataset?.recipeId === 'combo-psychedelic-vertigo').length === 1);
  assert.equal(findAll(modal.root, (n) => n.classList?.contains('h3cam-empty')).length, 0);
  search.value = '';
  search.fire('input');

  // Switching to Slot 1 and picking a conflicting Move 1 auto-clears Move 2 with a craft note
  findAll(modal.root, (n) => n.dataset?.slot === '1' && n.classList?.contains('h3cam-slot-btn'))[0].click();
  findAll(modal.root, (n) => n.classList?.contains('h3cam-card') && n.dataset.id === 'move-static')[0].click();
  assert.equal(modal.stagedMovementId, 'move-static');
  assert.equal(modal.stagedSecondaryMovementId, null);
  assert.match(modal.root.textContent, /Cleared 2nd move/);

  // Re-stage Psychedelic Vertigo, then unstage Move 1 -> Move 2 promotes cleanly to Slot 1 (never leaves orphan Move 2)
  findAll(modal.root, (n) => n.dataset?.recipeId === 'combo-psychedelic-vertigo')[0].click();
  const unstageMove1 = findAll(modal.root, (n) => n.getAttribute?.('aria-label') === 'Unstage movement')[0];
  assert.ok(unstageMove1);
  unstageMove1.click();
  assert.equal(modal.stagedMovementId, 'move-roll');
  assert.equal(modal.stagedVariantId, 'roll-cw');
  assert.equal(modal.stagedSecondaryMovementId, null);
  assert.equal(modal.stagedSecondaryVariantId, null);

  // Re-click Psychedelic Vertigo and Apply -> verify patch + selection carry both moves
  findAll(modal.root, (n) => n.dataset?.recipeId === 'combo-psychedelic-vertigo')[0].click();
  buttonNamed(modal.root, 'Apply to Shot 1').click();
  assert.equal(calls.length, 1);
  assert.equal(calls[0].patch.camera_movement, 'Dolly Zoom');
  assert.equal(calls[0].patch.camera_secondary_movement, 'Roll Clockwise');
  assert.equal(calls[0].selection.movementId, 'move-dolly-zoom');
  assert.equal(calls[0].selection.secondaryMovementId, 'move-roll');
  assert.equal(calls[0].selection.secondaryVariantId, 'roll-cw');
  assert.equal(calls[0].selection.movementTouched, true);
  modal.destroy();
});

test('framing-only edit preserves custom and conflicting secondary moves while movement edit clears them', () => {
  const calls = [];
  const modal = new CameraPickerModal({
    onApply: (patch, selection) => {
      calls.push({patch, selection});
      return {ok: true};
    },
  });

  // Case A: Custom non-catalog secondary_movement -> Framing-only edit omits ALL movement/secondary keys
  modal.open({
    shotNumber: 1,
    initialMode: 'framing',
    currentCues: {
      shot_size: 'Wide shot',
      composition: 'Wide Shot, rule-of-thirds placement with open look-room',
      camera_movement: 'Orbit',
      camera_direction: 'Full 360-degree clockwise rotation circling the subject',
      camera_secondary_movement: 'Custom spiral flutter',
      camera_secondary_direction: 'Gentle custom flutter',
    },
    initialSelection: {
      framingId: 'size-ws',
      movementId: 'move-orbit-360',
      variantId: 'orbit-cw',
    },
  });
  findAll(modal.root, (n) => n.classList?.contains('h3cam-card') && n.dataset.id === 'comp-low-3-4')[0].click();
  buttonNamed(modal.root, 'Apply to Shot 1').click();
  assert.equal(calls.length, 1);
  assert.equal(calls[0].selection.movementTouched, false);
  assert.equal(calls[0].patch.shot_size, 'Medium wide shot');
  for (const k of ['camera_movement', 'camera_direction', 'camera_speed', 'camera_amplitude', 'camera_secondary_movement', 'camera_secondary_direction']) {
    assert.equal(k in calls[0].patch, false, `Framing-only edit must omit ${k}`);
  }

  // Case B: Hand-edited conflicting catalog pair (Orbit + Side Tracking)
  modal.open({
    shotNumber: 1,
    initialMode: 'framing',
    currentCues: {
      shot_size: 'Wide shot',
      composition: 'Wide Shot, rule-of-thirds placement with open look-room',
      camera_movement: 'Orbit',
      camera_direction: 'Full 360-degree clockwise rotation circling the subject',
      camera_secondary_movement: 'Side Tracking',
      camera_secondary_direction: 'Horizontal lateral glide parallel to subject',
    },
    initialSelection: {
      framingId: 'size-ws',
      movementId: 'move-orbit-360',
      variantId: 'orbit-cw',
      secondaryMovementId: 'move-side-track',
      secondaryVariantId: 'side-track',
    },
  });
  // Conflicting Move 2 must not be staged as valid Move 2
  assert.equal(modal.stagedSecondaryMovementId, null);
  // Framing-only edit preserves conflicting secondary fields untouched
  findAll(modal.root, (n) => n.classList?.contains('h3cam-card') && n.dataset.id === 'size-mcu')[0].click();
  buttonNamed(modal.root, 'Apply to Shot 1').click();
  assert.equal(calls.length, 2);
  assert.equal(calls[1].selection.movementTouched, false);
  assert.equal('camera_secondary_movement' in calls[1].patch, false);
  assert.equal('camera_secondary_direction' in calls[1].patch, false);

  // Reopen same conflicting shot, switch to Movement tab (sees craft note), pick a Move 1 -> clears stale secondary on Apply
  modal.open({
    shotNumber: 1,
    initialMode: 'movement',
    currentCues: {
      camera_movement: 'Orbit',
      camera_secondary_movement: 'Side Tracking',
      camera_secondary_direction: 'Horizontal lateral glide parallel to subject',
    },
    initialSelection: {
      movementId: 'move-orbit-360',
      variantId: 'orbit-cw',
      secondaryMovementId: 'move-side-track',
      secondaryVariantId: 'side-track',
    },
  });
  assert.match(modal.root.textContent, /Existing 2nd move conflicts with primary/);
  findAll(modal.root, (n) => n.classList?.contains('h3cam-card') && n.dataset.id === 'move-push-pull')[0].click();
  buttonNamed(modal.root, 'Apply to Shot 1').click();
  assert.equal(calls.length, 3);
  assert.equal(calls[2].selection.movementTouched, true);
  assert.equal(calls[2].patch.camera_movement, 'Push In');
  assert.equal(calls[2].patch.camera_secondary_movement, '');
  assert.equal(calls[2].patch.camera_secondary_direction, '');
  modal.destroy();
});

test('Review fixes: checked rig-position preserved on framing-only edit and read-only slot-focus clicks never wipe secondary moves', () => {
  const calls = [];
  const modal = new CameraPickerModal({
    onApply: (patch, selection) => {
      calls.push({patch, selection});
      return {ok: true};
    },
  });

  // Important #1: Shot has move-fpv with its rigPosition and no framing.
  // Pick a Framing card without touching Movement -> checked rig checkbox must keep rigPosition instead of Framing's eye-level position.
  const fpvRigPos = 'Low agile flying vantage weaving through architectural space';
  modal.open({
    shotNumber: 1,
    initialMode: 'framing',
    currentCues: {
      camera_position: fpvRigPos,
      camera_movement: 'FPV Flythrough',
      camera_direction: 'Fast banking agile flight weaving through obstacles toward the subject',
    },
    initialSelection: {
      movementId: 'move-fpv',
      variantId: 'fpv',
    },
  });
  // Before staging framing or touching movement, nothing changed yet (Apply stays disabled)
  assert.equal(buttonNamed(modal.root, 'Apply to Shot 1').disabled, true);
  findAll(modal.root, (n) => n.classList?.contains('h3cam-card') && n.dataset.id === 'size-ews')[0].click();
  const rigChk = findAll(modal.root, (n) => n.getAttribute?.('aria-label') === 'Also update Camera position for rig')[0];
  assert.ok(rigChk);
  assert.equal(rigChk.checked, true);
  buttonNamed(modal.root, 'Apply to Shot 1').click();
  assert.equal(calls.length, 1);
  assert.equal(calls[0].selection.movementTouched, false);
  assert.equal(calls[0].patch.shot_size, 'Extreme wide shot');
  assert.equal(calls[0].patch.camera_position, fpvRigPos, 'Checked rig checkbox must preserve rig camera_position on framing-only edit');
  assert.equal('camera_movement' in calls[0].patch, false);

  // Important #2: Clicking "+ Combine 2nd move" or slot pills to browse cards without picking a move must NOT flip movementTouched
  // or wipe custom/conflicting secondary moves on Framing-only Apply.
  modal.open({
    shotNumber: 1,
    initialMode: 'movement',
    currentCues: {
      shot_size: 'Wide shot',
      composition: 'Wide Shot, rule-of-thirds placement with open look-room',
      camera_movement: 'Orbit',
      camera_direction: 'Full 360-degree clockwise rotation circling the subject',
      camera_secondary_movement: 'Custom spiral float',
      camera_secondary_direction: 'Gentle custom float',
    },
    initialSelection: {
      framingId: 'size-ws',
      movementId: 'move-orbit-360',
      variantId: 'orbit-cw',
    },
  });
  // Browse Slot 2 via "+ Combine 2nd move" and back to Slot 1 pill without picking any movement card
  buttonNamed(modal.root, '+ Combine 2nd move').click();
  findAll(modal.root, (n) => n.dataset?.slot === '1' && n.classList?.contains('h3cam-slot-btn'))[0].click();
  // Switch to Framing tab, pick a framing card, and Apply
  findAll(modal.root, (n) => n.getAttribute?.('role') === 'tab' && /Framing/.test(n.textContent))[0].click();
  findAll(modal.root, (n) => n.classList?.contains('h3cam-card') && n.dataset.id === 'size-mcu')[0].click();
  buttonNamed(modal.root, 'Apply to Shot 1').click();
  assert.equal(calls.length, 2);
  assert.equal(calls[1].selection.movementTouched, false, 'Pure slot-focus clicks must not mark movement touched');
  assert.equal('camera_secondary_movement' in calls[1].patch, false, 'Must not wipe custom secondary movement');
  assert.equal('camera_secondary_direction' in calls[1].patch, false, 'Must not wipe custom secondary direction');

  // Same check for Slot 2 pill on an existing 2-axis move
  modal.open({
    shotNumber: 1,
    initialMode: 'movement',
    currentCues: {
      shot_size: 'Wide shot',
      composition: 'Wide Shot, rule-of-thirds placement with open look-room',
      camera_movement: 'Orbit',
      camera_secondary_movement: 'Crane Up',
    },
    initialSelection: {
      framingId: 'size-ws',
      movementId: 'move-orbit-360',
      variantId: 'orbit-cw',
      secondaryMovementId: 'move-crane',
      secondaryVariantId: 'crane-up',
    },
  });
  findAll(modal.root, (n) => n.dataset?.slot === '2' && n.classList?.contains('h3cam-slot-btn'))[0].click();
  findAll(modal.root, (n) => n.getAttribute?.('role') === 'tab' && /Framing/.test(n.textContent))[0].click();
  findAll(modal.root, (n) => n.classList?.contains('h3cam-card') && n.dataset.id === 'size-cu')[0].click();
  buttonNamed(modal.root, 'Apply to Shot 1').click();
  assert.equal(calls.length, 3);
  assert.equal(calls[2].selection.movementTouched, false, 'Clicking Slot 2 pill alone must not mark movement touched');
  assert.equal('camera_movement' in calls[2].patch, false);
  assert.equal('camera_secondary_movement' in calls[2].patch, false);
  modal.destroy();
});

test('CameraPickerModal respects prefers-reduced-motion, updates Pause previews toggle, and cleans up matchMedia listener on destroy', () => {
  const origMatchMedia = globalThis.matchMedia;
  const listeners = new Set();
  let matches = true;
  const fakeMql = {
    get matches() { return matches; },
    addEventListener(type, fn) { if (type === 'change') listeners.add(fn); },
    removeEventListener(type, fn) { if (type === 'change') listeners.delete(fn); },
  };
  globalThis.matchMedia = (query) => (query === '(prefers-reduced-motion: reduce)' ? fakeMql : null);

  try {
    const modal = new CameraPickerModal({onApply: () => ({ok: true})});
    assert.equal(modal.previewsPaused, true);
    assert.equal(listeners.size, 1);

    // Framing mode hides the motion pause toggle
    modal.open({shotNumber: 1, initialMode: 'framing', currentCues: {}});
    assert.equal(findAll(modal.root, (n) => n.classList?.contains('h3cam-motion-btn')).length, 0);

    // Switching to Movement mode shows the toggle pressed with Play previews label
    findAll(modal.root, (n) => n.getAttribute?.('role') === 'tab' && /Movement/.test(n.textContent))[0].click();
    const toggle = findAll(modal.root, (n) => n.classList?.contains('h3cam-motion-btn'))[0];
    assert.ok(toggle, 'Expected Pause/Play previews button in movement mode');
    assert.equal(toggle.tagName, 'BUTTON');
    assert.equal(toggle.getAttribute('aria-pressed'), 'true');
    assert.match(toggle.textContent, /Play previews/);

    // Clicking toggles previewsPaused off -> aria-pressed="false", Pause previews
    toggle.click();
    assert.equal(modal.previewsPaused, false);
    assert.equal(toggle.getAttribute('aria-pressed'), 'false');
    assert.match(toggle.textContent, /Pause previews/);

    // Clicking again pauses previews
    toggle.click();
    assert.equal(modal.previewsPaused, true);
    assert.equal(toggle.getAttribute('aria-pressed'), 'true');
    assert.match(toggle.textContent, /Play previews/);

    // matchMedia change event updates state & toggle
    matches = false;
    for (const fn of [...listeners]) fn({matches: false});
    assert.equal(modal.previewsPaused, false);
    assert.equal(toggle.getAttribute('aria-pressed'), 'false');

    // destroy() removes matchMedia change listener
    modal.destroy();
    assert.equal(listeners.size, 0);
  } finally {
    globalThis.matchMedia = origMatchMedia;
  }
});

test('CameraPickerModal freezes movement GIFs onto cached aria-hidden canvas, animates single card on hover/focus, and handles SecurityError', () => {
  const origCreateElement = document.createElement;
  const origMatchMedia = globalThis.matchMedia;
  let drawCalls = [];
  let throwSecurityError = false;

  globalThis.matchMedia = () => ({matches: false});
  document.createElement = (tag) => {
    const node = origCreateElement(tag);
    if (String(tag).toLowerCase() === 'canvas') {
      node.getContext = (type) => {
        if (type !== '2d') return null;
        return {
          drawImage(src, x, y, w, h) {
            if (throwSecurityError) {
              const err = new Error('Tainted canvas');
              err.name = 'SecurityError';
              throw err;
            }
            drawCalls.push({target: node, src, x, y, w, h});
          },
        };
      };
    }
    return node;
  };

  try {
    const modal = new CameraPickerModal({onApply: () => ({ok: true})});
    modal.open({shotNumber: 1, initialMode: 'movement', currentCues: {}});

    // move-arc-180 appears in both Quick Picks and All Movements
    const arcCards = findAll(modal.root, (n) => n.classList?.contains('h3cam-card') && n.dataset.id === 'move-arc-180');
    assert.ok(arcCards.length >= 2, 'Expected move-arc-180 in Quick Picks and All Movements');
    const arcImg0 = findAll(arcCards[0], (n) => n.tagName === 'IMG')[0];
    arcImg0.naturalWidth = 320;
    arcImg0.naturalHeight = 213;
    arcImg0.fire('load');

    // Still frame captured once from img and painted onto both duplicate cards
    const imgCaptures = drawCalls.filter((c) => c.src === arcImg0);
    assert.equal(imgCaptures.length, 1);
    const arcCanvas0 = findAll(arcCards[0], (n) => n.tagName === 'CANVAS')[0];
    const arcCanvas1 = findAll(arcCards[1], (n) => n.tagName === 'CANVAS')[0];
    assert.ok(arcCanvas0 && arcCanvas1);
    assert.equal(arcCanvas0.getAttribute('aria-hidden'), 'true');
    // Unpaused: img visible, canvas hidden
    assert.equal(arcImg0.hidden, false);
    assert.equal(arcCanvas0.hidden, true);

    // Pause previews -> both move-arc-180 cards freeze onto canvas
    const toggle = findAll(modal.root, (n) => n.classList?.contains('h3cam-motion-btn'))[0];
    toggle.click();
    assert.equal(arcImg0.hidden, true);
    assert.equal(arcCanvas0.hidden, false);
    const arcImg1 = findAll(arcCards[1], (n) => n.tagName === 'IMG')[0];
    assert.equal(arcImg1.hidden, true);
    assert.equal(arcCanvas1.hidden, false);

    // Lazy-loaded GIF finishing load AFTER pause toggle freezes immediately
    const craneCard = findAll(modal.root, (n) => n.classList?.contains('h3cam-card') && n.dataset.id === 'move-crane')[0];
    const craneImg = findAll(craneCard, (n) => n.tagName === 'IMG')[0];
    assert.equal(craneImg.hidden, false, 'Unloaded lazy img stays visible so browser loads it');
    craneImg.naturalWidth = 320;
    craneImg.naturalHeight = 213;
    craneImg.fire('load');
    const craneCanvas = findAll(craneCard, (n) => n.tagName === 'CANVAS')[0];
    assert.ok(craneCanvas);
    assert.equal(craneImg.hidden, true);
    assert.equal(craneCanvas.hidden, false);

    // Hovering arcCards[0] animates ONLY arcCards[0]; arcCards[1] and craneCard stay frozen
    arcCards[0].fire('mouseenter');
    assert.equal(arcImg0.hidden, false);
    assert.equal(arcCanvas0.hidden, true);
    assert.equal(arcImg1.hidden, true);
    assert.equal(arcCanvas1.hidden, false);
    assert.equal(craneImg.hidden, true);

    // Focusing arcCards[0] too, then mouseleave -> stays animating because still focused
    arcCards[0].fire('focus');
    arcCards[0].fire('mouseleave');
    assert.equal(arcImg0.hidden, false);
    assert.equal(arcCanvas0.hidden, true);

    // Blur -> freezes again
    arcCards[0].fire('blur');
    assert.equal(arcImg0.hidden, true);
    assert.equal(arcCanvas0.hidden, false);

    // Focusing craneCard animates only craneCard
    craneCard.fire('focus');
    assert.equal(craneImg.hidden, false);
    assert.equal(craneCanvas.hidden, true);
    assert.equal(arcImg0.hidden, true);
    craneCard.fire('blur');
    assert.equal(craneImg.hidden, true);
    assert.equal(craneCanvas.hidden, false);

    // Search re-render reuses cached frame synchronously without re-capturing img
    const drawsBeforeSearch = drawCalls.length;
    const search = findAll(modal.root, (n) => n.getAttribute?.('aria-label') === 'Search camera presets')[0];
    search.value = '180° Arc';
    search.fire('input');
    const filteredArc = findAll(modal.root, (n) => n.classList?.contains('h3cam-card') && n.dataset.id === 'move-arc-180')[0];
    const filteredImg = findAll(filteredArc, (n) => n.tagName === 'IMG')[0];
    const filteredCanvas = findAll(filteredArc, (n) => n.tagName === 'CANVAS')[0];
    assert.ok(filteredCanvas, 'Cached still frame must mount synchronously on re-render');
    assert.equal(filteredImg.hidden, true);
    assert.equal(filteredCanvas.hidden, false);
    assert.equal(drawCalls.slice(drawsBeforeSearch).some((c) => c.src === filteredImg), false);

    // SecurityError during drawImage falls back gracefully to keeping <img> visible
    search.value = '';
    search.fire('input');
    throwSecurityError = true;
    const fpvCard = findAll(modal.root, (n) => n.classList?.contains('h3cam-card') && n.dataset.id === 'move-fpv')[0];
    const fpvImg = findAll(fpvCard, (n) => n.tagName === 'IMG')[0];
    fpvImg.naturalWidth = 320;
    fpvImg.naturalHeight = 213;
    assert.doesNotThrow(() => fpvImg.fire('load'));
    assert.equal(fpvImg.hidden, false);
    assert.equal(findAll(fpvCard, (n) => n.tagName === 'CANVAS').length, 0);

    assert.ok(modal._stillFrames.size > 0);
    modal.destroy();
    assert.equal(modal._stillFrames.size, 0);
  } finally {
    document.createElement = origCreateElement;
    globalThis.matchMedia = origMatchMedia;
  }
});

test('CameraPickerModal updates craft notes on keyboard focus/blur for cards and recipes without clobbering hover/focus', () => {
  const modal = new CameraPickerModal({onApply: () => ({ok: true})});
  modal.open({shotNumber: 1, initialMode: 'framing', currentCues: {}});

  const craftStrip = () => findAll(modal.root, (n) => n.classList?.contains('h3cam-craft'))[0];

  // Focusing a framing card updates craft notes, blur restores default Tip
  const wsCard = findAll(modal.root, (n) => n.classList?.contains('h3cam-card') && n.dataset.id === 'size-ws')[0];
  const ecuCard = findAll(modal.root, (n) => n.classList?.contains('h3cam-card') && n.dataset.id === 'size-ecu')[0];
  wsCard.fire('focus');
  assert.match(craftStrip().textContent, /Wide Shot/);
  assert.match(craftStrip().textContent, /Best for:/);

  // Hovering another card then leaving it must NOT clear the focused card's craft note
  ecuCard.fire('mouseenter');
  assert.match(craftStrip().textContent, /Extreme Close-Up/);
  ecuCard.fire('mouseleave');
  assert.match(craftStrip().textContent, /Wide Shot/);

  // Hovering ecuCard while wsCard is focused, then blurring wsCard must NOT clear the hovered card's craft note
  ecuCard.fire('mouseenter');
  wsCard.fire('blur');
  assert.match(craftStrip().textContent, /Extreme Close-Up/);
  ecuCard.fire('mouseleave');
  assert.match(craftStrip().textContent, /Tip/);

  // Movement mode: focus on combo recipe button and incompatible Slot 2 card
  findAll(modal.root, (n) => n.getAttribute?.('role') === 'tab' && /Movement/.test(n.textContent))[0].click();
  const vertigoRecipe = findAll(modal.root, (n) => n.dataset?.recipeId === 'combo-psychedelic-vertigo')[0];
  assert.ok(vertigoRecipe);
  vertigoRecipe.fire('focus');
  assert.match(craftStrip().textContent, /Psychedelic Vertigo/);
  vertigoRecipe.fire('blur');
  assert.match(craftStrip().textContent, /Tip/);

  // Stage Orbit in Slot 1, enter Slot 2, focus incompatible Side Tracking card -> shows incompatible craft note
  findAll(modal.root, (n) => n.classList?.contains('h3cam-card') && n.dataset.id === 'move-orbit-360')[0].click();
  buttonNamed(modal.root, '+ Combine 2nd move').click();
  const sideTrackCard = findAll(modal.root, (n) => n.classList?.contains('h3cam-card') && n.dataset.id === 'move-side-track')[0];
  sideTrackCard.fire('focus');
  assert.match(craftStrip().textContent, /Side Tracking \/ Truck \(incompatible\)/);
  assert.match(craftStrip().textContent, /Both moves slide or orbit laterally/);
  sideTrackCard.fire('blur');
  assert.match(craftStrip().textContent, /360° Orbit/);

  modal.destroy();
});
