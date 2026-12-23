import test from 'node:test';
import assert from 'node:assert/strict';
import { buttonNamed, findAll, installDom } from './fake_dom.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
import {
  closeActiveImageLightbox,
  fillPicturePicker,
  openImageLightbox,
  referenceChip,
  stopReferenceAudio,
} from '../../web/h3c_reference_pictures.mjs';
import { CastPage } from '../../web/h3c_cast.mjs';
import { FrameImages } from '../../web/h3c_frame_images.mjs';
import { ReferencePreparationPanel } from '../../web/h3c_reference_preparation.mjs';
import { PicturesPanel } from '../../web/h3c_pictures.mjs';
import { fillReferenceSwitches } from '../../web/h3c_reference_switches.mjs';
import { ideaImagesRow } from '../../web/h3c_idea_images.mjs';

function setupDom({ withBody = true, withShowModal = true } = {}) {
  installDom();
  const body = withBody ? document.createElement('body') : null;
  if (body) document.body = body;
  const docListeners = new Map();
  document.addEventListener = (type, fn) => {
    if (!docListeners.has(type)) docListeners.set(type, []);
    docListeners.get(type).push(fn);
  };
  document.removeEventListener = (type, fn) => {
    docListeners.set(type, (docListeners.get(type) ?? []).filter((item) => item !== fn));
  };
  document.dispatchEvent = (event) => {
    for (const fn of [...(docListeners.get(event.type) ?? [])]) fn(event);
    return true;
  };
  const origCreate = document.createElement.bind(document);
  document.createElement = (tag) => {
    const node = origCreate(tag);
    node.focus = () => { document.activeElement = node; };
    node.querySelectorAll = (sel) => {
      if (sel === ':scope > .h3cp-filter') return node.children.filter((c) => c.classList.contains('h3cp-filter'));
      if (sel === ':scope > .h3cp-choices') return node.children.filter((c) => c.classList.contains('h3cp-choices'));
      if (sel === '[data-key]') return findAll(node, (n) => n !== node && n.dataset?.key != null);
      if (sel === '[data-focus]') return findAll(node, (n) => n !== node && n.dataset?.focus != null);
      return [];
    };
    node.querySelector = (sel) => node.querySelectorAll(sel)[0] ?? null;
    if (tag === 'dialog' && withShowModal) {
      node.showModal = () => { node.open = true; };
      node.close = () => { node.open = false; };
    }
    return node;
  };
  return { body };
}

function makeCastEditor({ entities = [], boxes = null, refs = [] } = {}) {
  const state = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    bible: { entities, next: entities.length + 1 },
    boxes: boxes ?? [
      { id: 'b1', frames: 73, exact: true, seed: 1, cut: true, prompt: 'Clip 1.', schedule: { entities: entities.filter((e) => e.kind !== 'place').map((e) => e.id), place: entities.find((e) => e.kind === 'place')?.id ?? null } },
    ],
  }));
  const opened = [];
  const assigns = [];
  let commits = 0;
  const editor = {
    state,
    selected: 0,
    editRevision: 0,
    readOnly: [],
    referenceOptions: () => refs,
    renderCastChips() {},
    renderRefmods() {},
    commit() { commits += 1; this.editRevision += 1; },
    box() { return this.state.boxes[this.selected]; },
    host: {
      context: () => 25,
      connected: () => ({ images: refs.filter((r) => r.name.startsWith('image')), audios: [], videos: [], video_audios: [] }),
      viewUrl: (file) => `/view?filename=${file.filename}`,
      undoStep() {},
      bible: async (body) => {
        assigns.push(body);
        if (body.action === 'assign') {
          const targetBox = state.boxes.find((b) => b.id === body.box);
          const ent = state.bible.entities.find((e) => e.id === body.entity);
          const nextSched = structuredClone(targetBox.schedule ?? { entities: [], place: null });
          if (ent?.kind === 'place') nextSched.place = ent.id;
          else if (ent && !nextSched.entities.includes(ent.id)) nextSched.entities.push(ent.id);
          return {
            ok: true,
            changed: true,
            subject: '<Subject 1>',
            prompts: { [body.box]: targetBox.prompt },
            casts: { [body.box]: { ...(targetBox.cast ?? {}), '<Subject 1>': body.entity } },
            schedules: { [body.box]: nextSched },
          };
        }
        return { ok: true, bible: body.bible ?? state.bible, subjects: [], in_force: {} };
      },
    },
  };
  const page = new CastPage(editor);
  const origOpen = page.open.bind(page);
  page.open = (id) => { opened.push(id); origOpen(id); };
  return { editor, page, opened, assigns, getCommits: () => commits };
}

test('openImageLightbox renders dark modal dialog, handles backdrop/Escape/actions, and works without showModal', () => {
  const { body } = setupDom({ withShowModal: false });
  const opener = document.createElement('button');
  body.append(opener);

  let actionRan = 0;
  const dialog = openImageLightbox({
    src: '/view?filename=mara.png',
    title: 'Mara',
    opener,
    actions: [{ label: 'Open in Cast', icon: 'cast', onClick: () => { actionRan += 1; } }],
  });
  assert.equal(dialog.tagName, 'DIALOG');
  assert.ok(dialog.classList.contains('h3cr-lightbox'));
  assert.equal(dialog.open, true, 'falls back to open=true when showModal is absent');
  const img = findAll(dialog, (n) => n.tagName === 'IMG')[0];
  assert.equal(img?.src, '/view?filename=mara.png');
  const closeBtn = findAll(dialog, (n) => n.classList.contains('h3cr-lightbox-close'))[0];
  assert.equal(closeBtn.getAttribute('aria-label'), 'Close');
  assert.ok(findAll(closeBtn, (n) => n.tagName === 'SVG').length === 1);

  // Clicking action button dismisses lightbox and invokes callback without stealing focus back
  const castBtn = buttonNamed(dialog, 'Open in Cast');
  castBtn.click();
  assert.equal(actionRan, 1);
  assert.equal(dialog.parentNode, null);

  // Backdrop click (event.target === dialog) dismisses and restores focus to opener
  const dialog2 = openImageLightbox({ src: '/view?filename=two.png', title: 'Two', opener });
  assert.equal(dialog2.parentNode, body);
  dialog2.dispatchEvent({ type: 'click', target: dialog2, preventDefault() {}, stopPropagation() {} });
  assert.equal(dialog2.parentNode, null);
  assert.equal(document.activeElement, opener);

  // Escape key dismisses
  const dialog3 = openImageLightbox({ src: '/view?filename=three.png', title: 'Three', opener });
  dialog3.dispatchEvent({ type: 'keydown', key: 'Escape', preventDefault() {}, stopPropagation() {} });
  assert.equal(dialog3.parentNode, null);
  closeActiveImageLightbox();
});

test('FrameImages.previewImage and ReferencePreparationPanel.previewImage reuse openImageLightbox with backdrop dismiss', () => {
  setupDom();
  const editor = {
    state: { boxes: [{ id: 'a', frames: 73, exact: true, prompt: 'Test.' }] },
    selected: 0,
    readOnly: [],
    box: () => editor.state.boxes[0],
    commit() {},
    host: {
      context: () => 25,
      connected: () => ({ images: [] }),
      viewUrl: (f) => `/view?filename=${f.filename}`,
      read: () => JSON.stringify(editor.state),
      referenceContext: () => 'ctx',
      referenceCatalog: async () => [],
    },
  };
  const fi = new FrameImages(editor);
  const opener = document.createElement('button');
  fi.previewImage({ filename: 'guide.png' }, 'Accepted guide', opener);
  assert.ok(fi.previewDialog);
  assert.ok(fi.previewDialog.classList.contains('h3cr-lightbox'));
  assert.ok(fi.previewDialog.classList.contains('h3ct-image-preview'));
  // Backdrop click dismisses FrameImages preview (previously missing!)
  fi.previewDialog.dispatchEvent({ type: 'click', target: fi.previewDialog, preventDefault() {}, stopPropagation() {} });
  assert.equal(fi.previewDialog, null);

  const rp = new ReferencePreparationPanel(editor);
  rp.previewImage({ filename: 'sheet.png' }, 'Mara candidate', opener);
  assert.ok(rp.previewDialog);
  assert.ok(rp.previewDialog.classList.contains('h3cr-lightbox'));
  assert.ok(rp.previewDialog.classList.contains('h3cr-image-preview'));
  rp.previewDialog.dispatchEvent({ type: 'click', target: rp.previewDialog, preventDefault() {}, stopPropagation() {} });
  assert.equal(rp.previewDialog, null);
});

test('In this clip renders squared 56x56 thumbnails, fallback monogram, Place pin badge, hover-corner x, and click-to-lightbox', () => {
  const { body } = setupDom();
  const { editor, page, opened } = makeCastEditor({
    entities: [
      { id: 'e1', kind: 'character', name: 'Mara Vance', pictures: ['image1'], looks: [{ from: 'b2', description: 'Wet coat', pictures: ['image2'] }], description: 'Courier' },
      { id: 'e2', kind: 'prop', name: 'Brass Lantern', pictures: [], looks: [], description: 'Old lamp' },
      { id: 'e3', kind: 'place', name: 'Upper Mirror Causeway', pictures: ['image3'], looks: [], description: 'Bridge' },
    ],
    boxes: [
      { id: 'b1', frames: 73, exact: true, seed: 1, cut: true, prompt: 'P1', schedule: { entities: ['e1', 'e2', 'e3'], place: 'e3' } },
      { id: 'b2', frames: 73, exact: true, seed: 2, cut: true, prompt: 'P2', schedule: { entities: ['e1'], place: null } },
    ],
    refs: [
      { name: 'image1', title: 'Mara base', preview: '/view?filename=mara1.png' },
      { name: 'image2', title: 'Mara wet', preview: '/view?filename=mara2.png' },
      { name: 'image3', title: 'Causeway', preview: '/view?filename=causeway.png' },
    ],
  });

  const strip1 = document.createElement('div');
  strip1.append(...page.chips('b1'));
  body.append(strip1);

  const tiles = findAll(strip1, (n) => n.classList.contains('h3cc-chip') && n.classList.contains('scheduled'));
  assert.equal(tiles.length, 3);

  // Tile 1: Mara Vance resolves image1 in b1, click opens lightbox with Open in Cast action
  const maraImg = findAll(tiles[0], (n) => n.tagName === 'IMG')[0];
  assert.equal(maraImg?.src, '/view?filename=mara1.png');
  assert.equal(findAll(tiles[0], (n) => n.classList.contains('h3cc-chip-text'))[0]?.textContent, 'Mara Vance');
  const maraOpen = findAll(tiles[0], (n) => n.classList.contains('h3cc-tile-open'))[0];
  assert.match(maraOpen.title, /Mara Vance · Character/);
  maraOpen.click();
  const lightbox = findAll(body, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3cr-lightbox'))[0];
  assert.ok(lightbox, 'clicking thumbnail with image opens shared lightbox');
  assert.equal(findAll(lightbox, (n) => n.tagName === 'IMG')[0]?.src, '/view?filename=mara1.png');
  buttonNamed(lightbox, 'Open in Cast').click();
  assert.deepEqual(opened, ['e1']);

  // Tile 2: Brass Lantern has no image -> monogram fallback + click opens Cast directly
  assert.ok(tiles[1].classList.contains('no-image'));
  assert.equal(findAll(tiles[1], (n) => n.classList.contains('h3cc-tile-monogram'))[0]?.textContent, 'BL');
  findAll(tiles[1], (n) => n.classList.contains('h3cc-tile-open'))[0].click();
  assert.deepEqual(opened, ['e1', 'e2']);

  // Tile 3: Upper Mirror Causeway is active Place -> shows bottom-left pin badge & is-place class
  assert.ok(tiles[2].classList.contains('is-place'));
  assert.equal(findAll(tiles[2], (n) => n.classList.contains('h3cc-tile-place-badge')).length, 1);

  // Corner x button removes entity from schedule without opening preview
  const removeMara = findAll(tiles[0], (n) => n.classList.contains('h3cc-tile-remove'))[0];
  assert.equal(removeMara.getAttribute('aria-label'), 'Remove Mara Vance');
  assert.equal(removeMara.title, 'Remove from clip');
  removeMara.click();
  assert.deepEqual(editor.state.boxes[0].schedule.entities, ['e2', 'e3']);
  assert.equal(findAll(body, (n) => n.tagName === 'DIALOG').length, 0, 'clicking corner x must not open lightbox');

  // Look-aware picturesAt resolution in b2 uses image2
  const strip2 = document.createElement('div');
  strip2.append(...page.chips('b2'));
  const maraB2Img = findAll(strip2, (n) => n.tagName === 'IMG')[0];
  assert.equal(maraB2Img?.src, '/view?filename=mara2.png');

  // CSS guardrails: :focus-within + @media (pointer: coarse)
  const styleText = document.getElementById('h3cc-style')?.textContent ?? '';
  assert.match(styleText, /:focus-within/);
  assert.match(styleText, /@media\s*\(pointer:\s*coarse\)/);
  page.destroy();
});

test('Inline + add tile opens thumbnail popover with filter (>6 items), checkmarks, toggle, Escape/outside dismiss, and empty state', async () => {
  const { body } = setupDom();
  const entities = Array.from({ length: 8 }, (_, idx) => ({
    id: `e${idx + 1}`,
    kind: idx % 2 === 0 ? 'character' : 'prop',
    name: idx === 0 ? 'Mara' : idx === 1 ? 'Lantern' : `Extra ${idx + 1}`,
    pictures: idx === 0 ? ['image1'] : [],
    looks: [],
    description: '',
  }));
  const { editor, page, assigns } = makeCastEditor({
    entities,
    boxes: [{ id: 'b1', frames: 73, exact: true, seed: 1, cut: true, prompt: 'P1', schedule: { entities: ['e1'], place: null } }],
    refs: [{ name: 'image1', title: 'Mara', preview: '/view?filename=mara.png' }],
  });

  const strip = document.createElement('div');
  strip.append(...page.chips('b1'));
  body.append(strip);

  const addTile = findAll(strip, (n) => n.dataset?.key === 'schedule-add')[0];
  assert.ok(addTile.classList.contains('h3cc-tile-add'));
  assert.equal(addTile.tagName, 'BUTTON');
  addTile.click();

  const popover = findAll(body, (n) => n.classList.contains('h3cc-popover'))[0];
  assert.ok(popover, 'clicking + tile opens thumbnail popover');
  // Search input appears when >6 items
  const search = findAll(popover, (n) => n.classList.contains('h3cc-popover-search'))[0];
  assert.ok(search);
  // Attached e1 has checkmark indicator
  const maraItem = findAll(popover, (n) => n.dataset?.entity === 'e1')[0];
  assert.equal(maraItem.getAttribute('aria-pressed'), 'true');
  assert.equal(findAll(maraItem, (n) => n.classList.contains('h3cc-popover-check')).length, 1);

  // Filter narrows list to Lantern
  search.value = 'lant';
  search.fire('input');
  const filteredItems = findAll(popover, (n) => n.classList.contains('h3cc-popover-item'));
  assert.equal(filteredItems.length, 1);
  assert.equal(filteredItems[0].dataset.entity, 'e2');

  // Clicking unattached Lantern assigns via addToClip
  filteredItems[0].click();
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(assigns.length, 1);
  assert.equal(assigns[0].entity, 'e2');
  assert.ok(editor.state.boxes[0].schedule.entities.includes('e2'));

  // Clicking attached Lantern toggles it back off
  const lanternAgain = findAll(popover, (n) => n.dataset?.entity === 'e2')[0];
  lanternAgain.click();
  assert.equal(editor.state.boxes[0].schedule.entities.includes('e2'), false);

  // Escape closes popover
  popover.dispatchEvent({ type: 'keydown', key: 'Escape', preventDefault() {}, stopPropagation() {} });
  assert.equal(findAll(body, (n) => n.classList.contains('h3cc-popover')).length, 0);

  // Outside click closes popover
  addTile.click();
  assert.equal(findAll(body, (n) => n.classList.contains('h3cc-popover')).length, 1);
  const outside = document.createElement('div');
  body.append(outside);
  document.dispatchEvent({ type: 'pointerdown', target: outside });
  assert.equal(findAll(body, (n) => n.classList.contains('h3cc-popover')).length, 0);

  // Backwards-compatible scheduleAdd(box) (used by h3c_prompt_form.mjs) returns compact Add from Cast button
  const formAdd = page.scheduleAdd(editor.state.boxes[0]);
  assert.equal(formAdd.tagName, 'BUTTON');
  assert.equal(formAdd.textContent, 'Add from Cast');
  assert.equal(formAdd.classList.contains('h3cc-tile-add'), false);

  // Empty Cast state shows clean empty message + Open Cast button
  const emptyCast = makeCastEditor({ entities: [], boxes: [{ id: 'b1', frames: 73, exact: true, seed: 1, cut: true, prompt: 'P1', schedule: { entities: [], place: null } }] });
  const emptyTile = emptyCast.page.scheduleAdd(emptyCast.editor.state.boxes[0], { tile: true });
  body.append(emptyTile);
  emptyTile.click();
  const emptyPop = findAll(body, (n) => n.classList.contains('h3cc-popover'))[0];
  assert.match(emptyPop.textContent, /No Cast entities yet/);
  buttonNamed(emptyPop, 'Open Cast').click();
  assert.deepEqual(emptyCast.opened, [null]);
  page.destroy();
  emptyCast.page.destroy();
});

test('Compact Place visual chip displays thumbnail/placeholder, hover-clear x, and place-filtered popover with None/Clear', async () => {
  const { body } = setupDom();
  const { editor, page, assigns } = makeCastEditor({
    entities: [
      { id: 'e1', kind: 'character', name: 'Mara', pictures: [], looks: [], description: '' },
      { id: 'p1', kind: 'place', name: 'Mirror Causeway', pictures: ['image9'], looks: [], description: '' },
      { id: 'p2', kind: 'place', name: 'Rainy Harbor', pictures: [], looks: [], description: '' },
    ],
    boxes: [{ id: 'b1', frames: 73, exact: true, seed: 1, cut: true, prompt: 'P1', schedule: { entities: ['e1'], place: 'p1' } }],
    refs: [{ name: 'image9', title: 'Causeway', preview: '/view?filename=causeway9.png' }],
  });

  const placeRow = page.schedulePlace(editor.state.boxes[0]);
  body.append(placeRow);
  const placeBtn = findAll(placeRow, (n) => n.dataset?.key === 'schedule-place')[0];
  assert.equal(placeBtn.tagName, 'BUTTON');
  assert.equal(findAll(placeBtn, (n) => n.tagName === 'IMG')[0]?.src, '/view?filename=causeway9.png');
  assert.match(placeBtn.textContent, /Mirror Causeway/);

  // Opening place popover lists only place entities + None / Clear option
  placeBtn.click();
  const pop = findAll(body, (n) => n.classList.contains('h3cc-popover'))[0];
  assert.ok(pop);
  const items = findAll(pop, (n) => n.classList.contains('h3cc-popover-item'));
  assert.deepEqual(items.map((i) => i.dataset.entity), ['p1', 'p2']);

  // Picking Rainy Harbor assigns p2 and closes popover
  items[1].click();
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(assigns.at(-1).entity, 'p2');
  assert.equal(editor.state.boxes[0].schedule.place, 'p2');
  assert.equal(findAll(body, (n) => n.classList.contains('h3cc-popover')).length, 0);

  // Hover-clear x clears place without opening popover
  const placeRow2 = page.schedulePlace(editor.state.boxes[0]);
  const clearBtn = findAll(placeRow2, (n) => n.dataset?.key === 'schedule-place-clear')[0];
  assert.ok(clearBtn);
  clearBtn.click();
  assert.equal(editor.state.boxes[0].schedule.place, null);

  // When unset, displays marker icon + Set place… and no clear button
  const emptyPlaceRow = page.schedulePlace(editor.state.boxes[0]);
  assert.match(emptyPlaceRow.textContent, /Set place…/);
  assert.equal(findAll(emptyPlaceRow, (n) => n.dataset?.key === 'schedule-place-clear').length, 0);

  // None / Clear inside popover also clears place
  editor.state.boxes[0].schedule.place = 'p1';
  const row3 = page.schedulePlace(editor.state.boxes[0]);
  body.append(row3);
  findAll(row3, (n) => n.dataset?.key === 'schedule-place')[0].click();
  const pop2 = findAll(body, (n) => n.classList.contains('h3cc-popover'))[0];
  findAll(pop2, (n) => n.dataset?.action === 'clear-place')[0].click();
  assert.equal(editor.state.boxes[0].schedule.place, null);
  page.destroy();
});

test('Interactive referenceChip: image chip opens lightbox on click, audio chip auditions inline and stops prior chip', () => {
  const { body } = setupDom();
  const createdAudios = [];
  const prevAudio = globalThis.Audio;
  globalThis.Audio = class FakeAudio {
    constructor(url) {
      this.url = url;
      this.paused = true;
      this.currentTime = 0;
      this.listeners = new Map();
      createdAudios.push(this);
    }
    addEventListener(type, fn) { this.listeners.set(type, fn); }
    play() { this.paused = false; return Promise.resolve(); }
    pause() { this.paused = true; }
  };

  try {
    // 1. Image chip opens lightbox on click
    const imgChip = referenceChip({ name: 'image1', title: 'Hero portrait', preview: '/view?filename=hero.png' });
    body.append(imgChip);
    assert.ok(imgChip.classList.contains('is-previewable'));
    assert.equal(findAll(imgChip, (n) => n.tagName === 'IMG')[0]?.src, '/view?filename=hero.png');
    imgChip.click();
    const dlg = findAll(body, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3cr-lightbox'))[0];
    assert.ok(dlg);
    assert.equal(findAll(dlg, (n) => n.tagName === 'IMG')[0]?.src, '/view?filename=hero.png');
    closeActiveImageLightbox();

    // Picker choice chip (interactive: false) does not open lightbox
    const pickerRoot = document.createElement('div');
    let picked = null;
    fillPicturePicker(pickerRoot, { value: '', refs: [{ name: 'image1', title: 'Hero', preview: '/view?filename=hero.png' }], label: 'Pick' }, (v) => { picked = v; });
    const choiceChip = findAll(pickerRoot, (n) => n.classList.contains('h3cp-chip'))[0];
    assert.equal(choiceChip.classList.contains('is-previewable'), false);
    findAll(pickerRoot, (n) => n.dataset?.value === 'image1')[0].click();
    assert.equal(picked, 'image1');
    assert.equal(findAll(body, (n) => n.tagName === 'DIALOG').length, 0);

    // 2. Audio chips audition via shared Audio player and mutually stop each other
    const audioA = referenceChip({
      name: 'audio4',
      title: 'good-in-public.wav',
      mediaFile: { filename: 'good-in-public.wav', subfolder: 'h3_audio', type: 'input' },
    });
    const audioB = referenceChip({
      name: 'audio5',
      title: 'rain-loop.wav',
      audioUrl: '/view?filename=rain-loop.wav',
    });
    body.append(audioA, audioB);
    assert.ok(audioA.classList.contains('h3cp-audio-chip'));
    assert.equal(findAll(audioA, (n) => n.classList.contains('h3cp-tag'))[0]?.textContent, '@audio4');
    assert.equal(findAll(audioA, (n) => n.classList.contains('h3cp-title'))[0]?.title, 'good-in-public.wav');

    const playA = findAll(audioA, (n) => n.classList.contains('h3cp-audio-play'))[0];
    const playB = findAll(audioB, (n) => n.classList.contains('h3cp-audio-play'))[0];
    assert.ok(playA && playB);

    playA.click();
    assert.equal(createdAudios.length, 1);
    assert.match(createdAudios[0].url, /good-in-public\.wav/);
    assert.equal(createdAudios[0].paused, false);
    assert.ok(audioA.classList.contains('is-playing'));
    assert.equal(playA.getAttribute('aria-pressed'), 'true');

    // Starting audioB stops audioA
    playB.click();
    assert.equal(createdAudios.length, 2);
    assert.equal(createdAudios[0].paused, true);
    assert.equal(audioA.classList.contains('is-playing'), false);
    assert.equal(playA.getAttribute('aria-pressed'), 'false');
    assert.equal(createdAudios[1].paused, false);
    assert.ok(audioB.classList.contains('is-playing'));

    // Clicking Pause on audioB stops it
    playB.click();
    assert.equal(createdAudios[1].paused, true);
    assert.equal(audioB.classList.contains('is-playing'), false);

    // Audio chip without URL degrades cleanly (no broken play button)
    const audioNoUrl = referenceChip({ name: 'audio1', title: 'Load Audio' });
    assert.equal(findAll(audioNoUrl, (n) => n.classList.contains('h3cp-audio-play')).length, 0);
  } finally {
    stopReferenceAudio();
    globalThis.Audio = prevAudio;
  }
});

test('Asset cards consistency: Cast detail pictures, PicturesPanel, ReferenceSwitches, and IdeaImages', () => {
  const { body } = setupDom();

  // 1. Cast detail pictures render squared 64x64 tiles with lightbox + replace/remove icons
  const { page } = makeCastEditor({
    entities: [{ id: 'e1', kind: 'character', name: 'Mara', pictures: ['image17'], looks: [], description: 'Courier' }],
    refs: [{ name: 'image17', title: 'Portrait', preview: '/view?filename=portrait.png' }],
  });
  page.render();
  body.append(page.root);
  const castTile = findAll(page.root, (n) => n.classList.contains('h3cc-picture'))[0];
  assert.ok(castTile);
  findAll(castTile, (n) => n.classList.contains('h3cc-pic-open'))[0].click();
  assert.equal(findAll(body, (n) => n.classList.contains('h3cr-lightbox')).length, 1);
  closeActiveImageLightbox();
  assert.ok(findAll(castTile, (n) => n.getAttribute('aria-label') === 'Replace @image17').length === 1);
  assert.ok(findAll(castTile, (n) => n.getAttribute('aria-label') === 'Remove @image17').length === 1);
  assert.ok(findAll(page.root, (n) => n.classList.contains('h3cc-pic-add')).length === 1);

  // 2. PicturesPanel renders 64x64 tile with click-to-preview + accessible Replace…/Remove buttons
  const picEditor = {
    state: {
      boxes: [],
      pictures: [{ slot: 'image17', title: 'Hero', file: { filename: 'hero.png', subfolder: '', type: 'input' } }],
    },
    commit() {},
    renderRefmods() {},
    host: {
      connected: () => ({ images: [{ name: 'image17', title: 'Hero', preview: '/view?filename=hero.png' }] }),
      viewUrl: (f) => `/view?filename=${f.filename}`,
    },
  };
  const picsPanel = new PicturesPanel(picEditor);
  picsPanel.render();
  body.append(picsPanel.root);
  const picCard = findAll(picsPanel.root, (n) => n.classList.contains('h3cq-card'))[0];
  assert.ok(picCard);
  findAll(picCard, (n) => n.classList.contains('h3cq-tile-open'))[0].click();
  assert.equal(findAll(body, (n) => n.classList.contains('h3cr-lightbox')).length, 1);
  closeActiveImageLightbox();
  assert.ok(buttonNamed(picCard, 'Replace…'));
  buttonNamed(picCard, 'Remove').click();
  assert.equal(picEditor.state.pictures.length, 0);

  // 3. ReferenceSwitches renders 1px dark cards with corner checkbox pill and hover icon Replace/Restore actions
  const swRoot = document.createElement('details');
  const toggled = [];
  const replaced = [];
  const restored = [];
  fillReferenceSwitches(
    swRoot,
    [{ name: 'image1', title: 'Hero', preview: '/view?filename=h.png', replaced: true, replacementSource: 'image2' }],
    [],
    (names, on) => toggled.push([names, on]),
    { replace: (r) => replaced.push(r.name), restore: (r) => restored.push(r.name), preview: () => {} },
  );
  const cb = findAll(swRoot, (n) => n.tagName === 'INPUT' && n.type === 'checkbox')[0];
  assert.equal(cb.getAttribute('aria-label'), 'Enable reference image1');
  cb.checked = false;
  cb.fire('change');
  assert.deepEqual(toggled, [[['image1'], false]]);
  findAll(swRoot, (n) => n.getAttribute('aria-label') === 'Replace reference image1')[0].click();
  findAll(swRoot, (n) => n.getAttribute('aria-label') === 'Restore reference image1')[0].click();
  assert.deepEqual(replaced, ['image1']);
  assert.deepEqual(restored, ['image1']);

  // 4. Story Idea Images opens lightbox on preview click and removes on hover-corner x
  let raw = JSON.stringify([{ file: { filename: 'mood.png', type: 'input' } }]);
  const ideaRoot = ideaImagesRow(
    { value: raw, viewUrl: (f) => `/view?filename=${f.filename}`, upload: async () => [] },
    (next) => { raw = next; },
  );
  body.append(ideaRoot);
  findAll(ideaRoot, (n) => n.classList.contains('h3ci-preview'))[0].click();
  assert.equal(findAll(body, (n) => n.classList.contains('h3cr-lightbox')).length, 1);
  closeActiveImageLightbox();
  buttonNamed(ideaRoot, 'Remove').click();
  assert.deepEqual(JSON.parse(raw), []);
  page.destroy();
});

test('Popover measures actual height on upward flip, focuses real button when <=6 items, survives detached trigger redraw, and closes on scroll/resize', () => {
  const { body } = setupDom();
  const winListeners = new Map();
  const prevWin = globalThis.window;
  globalThis.window = {
    innerWidth: 1000,
    innerHeight: 600,
    addEventListener(type, fn) {
      if (!winListeners.has(type)) winListeners.set(type, []);
      winListeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      winListeners.set(type, (winListeners.get(type) ?? []).filter((item) => item !== fn));
    },
    dispatch(type) {
      for (const fn of [...(winListeners.get(type) ?? [])]) fn({ type });
    },
  };

  try {
    const entities = [
      { id: 'e1', kind: 'character', name: 'Mara', pictures: [], looks: [], description: '' },
      { id: 'e2', kind: 'prop', name: 'Key', pictures: [], looks: [], description: '' },
    ];
    const { editor, page } = makeCastEditor({
      entities,
      boxes: [{ id: 'b1', frames: 73, exact: true, seed: 1, cut: true, prompt: 'P1', schedule: { entities: ['e1'], place: null } }],
    });
    const chipsHost = document.createElement('div');
    body.append(chipsHost);
    editor.castChipsEl = chipsHost;
    const redrawChips = () => {
      chipsHost.replaceChildren(...page.chips('b1'));
      for (const node of findAll(chipsHost, () => true)) {
        Object.defineProperty(node, 'isConnected', {
          configurable: true,
          get() {
            for (let cur = this; cur; cur = cur.parentNode) if (cur === body) return true;
            return false;
          },
        });
      }
    };
    editor.commit = () => { redrawChips(); };
    redrawChips();

    const trigger1 = findAll(chipsHost, (n) => n.dataset?.key === 'schedule-add')[0];
    // Place trigger near bottom of 600px viewport so popover must flip upward
    trigger1.getBoundingClientRect = () => ({ left: 100, top: 530, bottom: 586, width: 56, height: 56 });

    // Patch createElement temporarily so mounted popover reports real height 120px
    const origCreate = document.createElement;
    document.createElement = (tag) => {
      const n = origCreate(tag);
      if (tag === 'div') {
        n.getBoundingClientRect = () => (n.classList.contains('h3cc-popover') ? { width: 256, height: 120 } : { width: 0, height: 0 });
      }
      return n;
    };
    try {
      trigger1.click();
    } finally {
      document.createElement = origCreate;
    }

    const popover = findAll(body, (n) => n.classList.contains('h3cc-popover'))[0];
    assert.ok(popover);
    // 1. Upward flip uses measured height (120px) -> 530 - 120 - 6 = 404px (not hardcoded 320px -> 210px!)
    assert.equal(popover.style.top, '404px');
    // 2. When <=6 items, focus lands on first real <button> inside popover (not non-focusable header <div>)
    assert.equal(document.activeElement?.tagName, 'BUTTON');
    assert.equal(popover.tabIndex, -1);

    // 3. Toggling an entity redraws castChipsEl, detaching trigger1 and creating trigger2
    findAll(popover, (n) => n.dataset?.entity === 'e1')[0].click();
    const trigger2 = findAll(chipsHost, (n) => n.dataset?.key === 'schedule-add')[0];
    assert.notEqual(trigger2, trigger1);
    assert.equal(trigger1.isConnected, false);
    assert.equal(trigger2.getAttribute('aria-expanded'), 'true');

    // pointerdown on replacement trigger2 does NOT close-then-reopen; click cleanly toggles popover closed
    document.dispatchEvent({ type: 'pointerdown', target: trigger2 });
    assert.equal(findAll(body, (n) => n.classList.contains('h3cc-popover')).length, 1);
    trigger2.click();
    assert.equal(findAll(body, (n) => n.classList.contains('h3cc-popover')).length, 0);
    assert.equal(trigger2.getAttribute('aria-expanded'), 'false');

    // 4. Escape restores focus to live trigger2 even if original trigger was detached
    trigger2.click();
    const pop2 = findAll(body, (n) => n.classList.contains('h3cc-popover'))[0];
    redrawChips();
    const trigger3 = findAll(chipsHost, (n) => n.dataset?.key === 'schedule-add')[0];
    pop2.dispatchEvent({ type: 'keydown', key: 'Escape', preventDefault() {}, stopPropagation() {} });
    assert.equal(findAll(body, (n) => n.classList.contains('h3cc-popover')).length, 0);
    assert.equal(document.activeElement, trigger3);

    // 5. External scroll (inspector scroll) closes fixed popover; internal scroll inside popover keeps it open
    trigger3.click();
    const pop3 = findAll(body, (n) => n.classList.contains('h3cc-popover'))[0];
    const grid = findAll(pop3, (n) => n.classList.contains('h3cc-popover-grid'))[0];
    document.dispatchEvent({ type: 'scroll', target: grid });
    assert.equal(findAll(body, (n) => n.classList.contains('h3cc-popover')).length, 1);
    document.dispatchEvent({ type: 'scroll', target: chipsHost });
    assert.equal(findAll(body, (n) => n.classList.contains('h3cc-popover')).length, 0);

    // 6. Window resize closes popover
    trigger3.click();
    assert.equal(findAll(body, (n) => n.classList.contains('h3cc-popover')).length, 1);
    globalThis.window.dispatch('resize');
    assert.equal(findAll(body, (n) => n.classList.contains('h3cc-popover')).length, 0);

    // 7. CSS specificity beats #h3cx-style (.h3cx-studio .h3ci-button:not([role=tab]):has(>.h3ci-sr) & svg)
    referenceChip({ name: 'audio4', title: 'a.wav', audioUrl: '/a.wav' });
    const castCss = document.getElementById('h3cc-style')?.textContent ?? '';
    const refPicCss = document.getElementById('h3cp-style')?.textContent ?? '';
    assert.match(castCss, /\.h3cx-studio \.h3cc-chips \.h3cc-tile-add\.h3ci-button:not\(\[role=tab\]\):has\(>\.h3ci-sr\)/);
    assert.match(castCss, /\.h3cx-studio \.h3cc-pictures \.h3cc-pic-add\.h3ci-button:not\(\[role=tab\]\):has\(>\.h3ci-sr\)/);
    assert.match(castCss, /\.h3cx-studio \.h3cc-pic-actions \.h3cc-pic-act\.h3ci-button:not\(\[role=tab\]\):has\(>\.h3ci-sr\)/);
    assert.match(castCss, /\.h3cx-studio \.h3cc-place-wrap \.h3cc-place-clear\.h3ci-button:not\(\[role=tab\]\):has\(>\.h3ci-sr\)/);
    assert.match(refPicCss, /\.h3cx-studio \.h3cp-audio-chip \.h3cp-audio-play\.h3ci-button:not\(\[role=tab\]\):has\(>\.h3ci-sr\)/);
    assert.match(refPicCss, /\.h3cx-studio \.h3cp-audio-chip \.h3cp-audio-play\.h3ci-button svg/);
    const sw = document.createElement('details');
    fillReferenceSwitches(sw, [], [], () => {});
    const swCss = document.getElementById('h3cr-style')?.textContent ?? '';
    assert.match(swCss, /\.h3cx-studio \.h3cr-card-actions \.h3cr-card-act\.h3ci-button:not\(\[role=tab\]\):has\(>\.h3ci-sr\)/);
    assert.match(swCss, /\.h3cr-enable\s*\{[^}]*padding:3px/);
    page.destroy();
  } finally {
    globalThis.window = prevWin;
  }
});

