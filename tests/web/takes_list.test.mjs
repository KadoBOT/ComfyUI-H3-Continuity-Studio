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

test('takes render calm 2-row cards with borderless gold stars, seed pill, status pill, and icon-assisted actions', async () => {
  const requests = [];
  const take = (n, extra = {}) => ({
    folder: `takes/t${n}`, created: `2026-12-19T10:0${n}:00`, seed: 100 + n, usable: true,
    video: output(`t${n}.mp4`), rating: n === 1 ? 3 : 0, tag: n === 1 ? 'keeper' : '', ...extra,
  });
  const editor = {
    state: {boxes: [{id: 'a'}]}, selected: 0, stale: false, activeTab: 'takes',
    status: {ok: true, boxes: [{id: 'a', status: 'done', video: output('a.mp4')}]},
    host: {
      projectAttached: false,
      takes: async (action, body) => {
        requests.push([action, body]);
        return {ok: true, bridge: null, box: {in_use: take(0), takes: [take(1)], warnings: []}};
      },
    },
    box() { return this.state.boxes[this.selected]; },
    statusOf(box) { return this.status.boxes.find((item) => item.id === box?.id); },
  };
  const panel = new TakesPanel(editor);
  panel.render();
  await settle();
  const section = panel.boxSection;

  // Active take card: 2 rows + Active status pill + icon-assisted New take & ghost Delete
  assert.equal(findAll(section.inUseEl, (n) => n.classList?.contains('h3ctk-card-top')).length, 1);
  assert.equal(findAll(section.inUseEl, (n) => n.classList?.contains('h3ctk-card-bottom')).length, 1);
  assert.equal(findAll(section.inUseEl, (n) => n.classList?.contains('h3ctk-why'))[0].textContent, 'Active');
  const activeDel = buttonNamed(section.inUseEl, 'Delete');
  assert.equal(activeDel.classList.contains('h3ctk-delete'), true);
  assert.equal(activeDel.children[1].className, 'h3ci-sr');

  // Saved take card: Row 1 meta + borderless stars + pill tag, Row 2 status pill + icon-assisted actions
  const row = rowsOf(section)[0];
  assert.equal(findAll(row, (n) => n.classList?.contains('h3ctk-card-top')).length, 1);
  assert.equal(findAll(row, (n) => n.classList?.contains('h3ctk-card-bottom')).length, 1);
  assert.equal(findAll(row, (n) => n.classList?.contains('h3ctk-time'))[0].textContent, '12-19 10:01');
  assert.equal(findAll(row, (n) => n.classList?.contains('h3ctk-seed'))[0].textContent, 'seed 101');
  assert.equal(findAll(row, (n) => n.classList?.contains('h3ctk-why'))[0].textContent, 'Can be used');

  const stars = findAll(row, (n) => n.classList?.contains('h3ctk-star'));
  assert.equal(stars.length, 5);
  for (const star of stars) assert.equal(star.classList.contains('h3ct-button'), false, 'stars must be borderless, not boxed .h3ct-button');
  assert.deepEqual(stars.map((s) => s.getAttribute('aria-pressed')), ['true', 'true', 'true', 'false', 'false']);
  assert.deepEqual(stars.map((s) => s.textContent), ['★', '★', '★', '☆', '☆']);

  const playBtn = buttonNamed(row, 'Play');
  const useBtn = buttonNamed(row, 'Use');
  const compBtn = buttonNamed(row, 'Add to Comp');
  const delBtn = buttonNamed(row, 'Delete');
  assert.equal(playBtn.children[0].tagName, 'SVG');
  assert.equal(playBtn.children[1].className, 'h3ci-caption');
  assert.equal(useBtn.classList.contains('h3ctk-use'), true);
  assert.equal(useBtn.children[0].tagName, 'SVG');
  assert.equal(compBtn.children[0].tagName, 'SVG');
  assert.equal(delBtn.classList.contains('h3ctk-delete'), true);
  assert.equal(delBtn.children[0].tagName, 'SVG');
  assert.equal(delBtn.children[1].className, 'h3ci-sr');

  // Clicking star 4 sends rate update
  stars[3].click();
  await settle();
  assert.deepEqual(requests.find(([action]) => action === 'rate'), ['rate', {created: '2026-12-19T10:01:00', rating: 4, tag: 'keeper'}]);

  // Rated/hover gold star rules match .h3cx-studio .h3ctk-stars specificity in cascade order
  const css = document.getElementById('h3ctk-style')?.textContent ?? '';
  const pressedIdx = css.indexOf('.h3cx-studio .h3ctk-stars .h3ctk-star[aria-pressed="true"]');
  const groupHoverIdx = css.indexOf('.h3cx-studio .h3ctk-stars:hover .h3ctk-star');
  const siblingIdx = css.indexOf('.h3cx-studio .h3ctk-stars .h3ctk-star:hover ~ .h3ctk-star');
  const directHoverIdx = css.indexOf('.h3cx-studio .h3ctk-stars .h3ctk-star:hover:not(:disabled)');
  assert.ok(pressedIdx > 0 && groupHoverIdx > pressedIdx && siblingIdx > groupHoverIdx && directHoverIdx > siblingIdx);
});

test('takes render lazy thumbnails via host.viewUrl and fall back to image placeholder when missing or broken', async () => {
  const thumb = (filename) => ({filename, subfolder: 'h3_sequences/seq/takes', type: 'output', v: '1'});
  const take = (n, extra = {}) => ({
    folder: `takes/t${n}`, created: `2026-12-19T10:0${n}:00`, seed: 200 + n, usable: true,
    video: output(`t${n}.mp4`), thumb: thumb(`t${n}_last.png`), ...extra,
  });
  const editor = {
    state: {boxes: [{id: 'a'}]}, selected: 0, stale: false, activeTab: 'takes',
    status: {ok: true, boxes: [{id: 'a', status: 'done', video: output('a.mp4')}]},
    host: {
      projectAttached: false,
      viewUrl: (file) => `/view?filename=${file.filename}&subfolder=${file.subfolder}`,
      takes: async () => ({
        ok: true, bridge: null,
        box: {in_use: take(0), takes: [take(1), take(2, {thumb: null})], warnings: []},
      }),
    },
    box() { return this.state.boxes[this.selected]; },
    statusOf(box) { return this.status.boxes.find((item) => item.id === box?.id); },
  };
  const panel = new TakesPanel(editor);
  panel.render();
  await settle();
  const section = panel.boxSection;

  // Active take and saved take 1 render lazy <img> via host.viewUrl
  const activeImg = findAll(section.inUseEl, (n) => n.tagName === 'IMG')[0];
  assert.ok(activeImg);
  assert.equal(activeImg.getAttribute('src'), '/view?filename=t0_last.png&subfolder=h3_sequences/seq/takes');
  assert.equal(activeImg.getAttribute('loading'), 'lazy');
  assert.equal(activeImg.getAttribute('decoding'), 'async');

  const rows = rowsOf(section);
  const savedImg = findAll(rows[0], (n) => n.tagName === 'IMG')[0];
  assert.ok(savedImg);
  assert.equal(savedImg.getAttribute('src'), '/view?filename=t1_last.png&subfolder=h3_sequences/seq/takes');
  assert.equal(savedImg.getAttribute('loading'), 'lazy');
  assert.equal(savedImg.getAttribute('decoding'), 'async');

  // Saved take 2 without thumb renders fallback placeholder with SVG icon
  assert.equal(findAll(rows[1], (n) => n.tagName === 'IMG').length, 0);
  const fallback2 = findAll(rows[1], (n) => n.classList?.contains('h3ctk-thumb-fallback'))[0];
  assert.ok(fallback2);
  assert.equal(fallback2.children[0]?.tagName, 'SVG');

  // Broken image switches once to placeholder without retrying on redraw and preserves DOM identity
  const firstRow = rows[0];
  const activeThumb = section.inUseEl.children[0];
  savedImg.onerror();
  assert.equal(findAll(rows[0], (n) => n.tagName === 'IMG').length, 0);
  assert.equal(findAll(rows[0], (n) => n.classList?.contains('h3ctk-thumb-fallback')).length, 1);
  assert.equal(savedImg.onerror, null);
  activeImg.onerror();
  assert.equal(findAll(section.inUseEl, (n) => n.tagName === 'IMG').length, 0);
  assert.equal(findAll(section.inUseEl, (n) => n.classList?.contains('h3ctk-thumb-fallback')).length, 1);
  panel.show();
  assert.equal(findAll(rowsOf(section)[0], (n) => n.tagName === 'IMG').length, 0, 'redraw must not retry failed thumb URL');
  assert.equal(rowsOf(section)[0], firstRow, 'redraw must preserve saved row DOM identity after thumb fallback');
  assert.equal(section.inUseEl.children[0], activeThumb, 'redraw must preserve active inUseEl child DOM identity after thumb fallback');

  // Host without viewUrl degrades gracefully to placeholders
  const noViewEditor = {...editor, host: {...editor.host, viewUrl: undefined}};
  const noViewPanel = new TakesPanel(noViewEditor);
  noViewPanel.render();
  await settle();
  assert.equal(findAll(noViewPanel.boxSection.root, (n) => n.tagName === 'IMG').length, 0);
  assert.ok(findAll(noViewPanel.boxSection.root, (n) => n.classList?.contains('h3ctk-thumb-fallback')).length >= 2);
});

test('List/Grid toggle updates aria-pressed, grid class, and persists safely with localStorage', async () => {
  const prevStorage = globalThis.localStorage;
  const store = new Map();
  globalThis.localStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => { store.set(k, String(v)); },
  };
  try {
    const {section} = await listed(4);
    assert.equal(section.listViewButton.getAttribute('aria-pressed'), 'true');
    assert.equal(section.gridViewButton.getAttribute('aria-pressed'), 'false');
    assert.equal(section.rowsEl.classList.contains('is-grid'), false);

    section.gridViewButton.click();
    assert.equal(section.listViewButton.getAttribute('aria-pressed'), 'false');
    assert.equal(section.gridViewButton.getAttribute('aria-pressed'), 'true');
    assert.equal(section.rowsEl.classList.contains('is-grid'), true);
    assert.equal(store.get('h3c.takes.viewMode'), 'grid');

    // New panel instance reads persisted grid mode
    const {section: reloaded} = await listed(2);
    assert.equal(reloaded.gridViewButton.getAttribute('aria-pressed'), 'true');
    assert.equal(reloaded.rowsEl.classList.contains('is-grid'), true);

    // Inline confirmation stays positioned after its row in grid mode and spans all grid columns
    const rows = rowsOf(reloaded);
    buttonNamed(rows[0], 'Delete').click();
    await settle();
    assert.equal(reloaded.confirmEl.hidden, false);
    assert.equal(after(rows[0]), reloaded.confirmEl);
    const css = document.getElementById('h3ctk-style')?.textContent ?? '';
    assert.match(css, /\.h3ctk-rows\.is-grid\s*\{[^}]*grid-template-columns:\s*repeat\(auto-fill,\s*minmax\(150px,\s*1fr\)\)/);
    assert.match(css, /\.h3ctk-rows\.is-grid\s+\.h3ctk-confirm\s*\{\s*grid-column:\s*1\s*\/\s*-1;\s*\}/);

    // Throwing localStorage degrades gracefully to default list mode
    globalThis.localStorage = {
      getItem: () => { throw new Error('denied'); },
      setItem: () => { throw new Error('denied'); },
    };
    const {section: restricted} = await listed(1);
    assert.equal(restricted.listViewButton.getAttribute('aria-pressed'), 'true');
    assert.equal(restricted.rowsEl.classList.contains('is-grid'), false);
    restricted.gridViewButton.click();
    assert.equal(restricted.rowsEl.classList.contains('is-grid'), true);
  } finally {
    if (prevStorage === undefined) delete globalThis.localStorage;
    else globalThis.localStorage = prevStorage;
  }
});

test('thumbnail click plays clip/bridge takes and hover action bar triggers Play and Compare', async () => {
  const thumb = (filename) => ({filename, subfolder: 'h3_sequences/seq', type: 'output'});
  const take = (n, extra = {}) => ({
    folder: `takes/t${n}`, created: `2026-12-19T10:0${n}:00`, seed: 300 + n, usable: true,
    video: output(`t${n}.mp4`), thumb: thumb(`t${n}_last.png`), ...extra,
  });
  const editor = {
    state: {boxes: [{id: 'b1'}]}, selected: 0, stale: false, activeTab: 'takes',
    status: {ok: true, boxes: [{id: 'b1', status: 'done', video: output('t0.mp4')}]},
    host: {
      projectAttached: false,
      viewUrl: (file) => `/view?filename=${file.filename}`,
      takes: async () => ({
        ok: true,
        box: {in_use: take(0), takes: [take(1), take(2, {video: null})], warnings: []},
        bridge: {in_use: take(9), takes: []},
      }),
    },
    box() { return this.state.boxes[this.selected]; },
    statusOf(box) { return this.status.boxes.find((item) => item.id === box?.id); },
    bridgeStatusOf() { return {video: output('bridge.mp4')}; },
  };
  const panel = new TakesPanel(editor);
  panel.render();
  await settle();

  const played = [];
  const compared = [];
  const playedBridge = [];
  panel.root.addEventListener('h3c-play-take', (e) => played.push(e.detail));
  panel.root.addEventListener('h3c-compare-take', (e) => compared.push(e.detail));
  panel.bridgeRoot.addEventListener('h3c-play-bridge', (e) => playedBridge.push(e.detail));

  // viewToggleEl is visible when saved takes exist, hidden when section has no saved takes, and syncs sibling sections
  assert.equal(panel.boxSection.viewToggleEl.hidden, false);
  assert.equal(panel.bridgeSection.viewToggleEl.hidden, true);
  panel.boxSection.gridViewButton.click();
  assert.equal(panel.bridgeSection.rowsEl.classList.contains('is-grid'), true, 'sibling bridge section syncs to grid mode');
  panel.boxSection.listViewButton.click();
  assert.equal(panel.bridgeSection.rowsEl.classList.contains('is-grid'), false, 'sibling bridge section syncs back to list mode');

  // Click active clip take thumbnail -> h3c-play-take with inUse: true
  const activeClipThumbBtn = findAll(panel.boxSection.inUseEl, (n) => n.classList?.contains('h3ctk-thumb-btn'))[0];
  activeClipThumbBtn.click();
  assert.equal(played.length, 1);
  assert.equal(played[0].inUse, true);
  assert.equal(played[0].box, 'b1');
  assert.equal(played[0].bridge, false);

  // Click saved take thumbnail -> h3c-play-take (not inUse)
  const savedRow = rowsOf(panel.boxSection)[0];
  const savedThumbBtn = findAll(savedRow, (n) => n.classList?.contains('h3ctk-thumb-btn'))[0];
  savedThumbBtn.click();
  assert.equal(played.length, 2);
  assert.equal(played[1].take, 'takes/t1');
  assert.equal(played[1].inUse, undefined);

  // Saved take with no video omits .h3ctk-thumb-actions overlay
  const noVideoRow = rowsOf(panel.boxSection)[1];
  assert.equal(findAll(noVideoRow, (n) => n.classList?.contains('h3ctk-thumb-actions')).length, 0);

  // Click hover Play and Compare buttons inside thumbnail overlay
  const hoverPlay = findAll(savedRow, (n) => n.classList?.contains('h3ctk-thumb-play'))[0];
  const hoverCompare = findAll(savedRow, (n) => n.classList?.contains('h3ctk-thumb-compare'))[0];
  hoverPlay.click();
  assert.equal(played.length, 3);
  assert.equal(played[2].take, 'takes/t1');
  hoverCompare.click();
  assert.equal(compared.length, 1);
  assert.equal(compared[0].take, 'takes/t1');
  assert.equal(compared[0].inUseVideo.filename, 't0.mp4');

  // Click active bridge take thumbnail -> h3c-play-bridge
  const bridgeThumbBtn = findAll(panel.bridgeSection.inUseEl, (n) => n.classList?.contains('h3ctk-thumb-btn'))[0];
  bridgeThumbBtn.click();
  assert.equal(playedBridge.length, 1);
  assert.deepEqual(playedBridge[0], {box: 'b1', autoplay: true});

  // Active patch take thumbnail click -> h3c-play-take with patch and inUse: true
  const patchEditor = {
    ...editor,
    host: {
      ...editor.host,
      takes: async () => ({
        ok: true,
        patch: {in_use: take(5, {video: output('patch_active.mp4')}), takes: [take(6)]},
      }),
    },
  };
  const patchPanel = new TakesPanel(patchEditor, {target: 'patch'});
  const patchPlayed = [];
  patchPanel.root.addEventListener('h3c-play-take', (e) => patchPlayed.push(e.detail));
  patchPanel.renderPatch('b1', 'p1');
  await settle();
  const activePatchThumbBtn = findAll(patchPanel.patchSection.inUseEl, (n) => n.classList?.contains('h3ctk-thumb-btn'))[0];
  activePatchThumbBtn.click();
  assert.equal(patchPlayed.length, 1);
  assert.equal(patchPlayed[0].patch, 'p1');
  assert.equal(patchPlayed[0].inUse, true);
  assert.equal(patchPlayed[0].video.filename, 'patch_active.mp4');

  // Accessibility CSS: inset focus ring, >= 24px targets + 44px coarse pointer, theme tokens, forced-colors
  const css = document.getElementById('h3ctk-style')?.textContent ?? '';
  assert.match(css, /\.h3ctk-thumb-btn:focus-visible[\s\S]*outline-offset:\s*var\(--h3c-focus-offset-inset,\s*-2px\)/);
  assert.match(css, /\.h3ctk-view-btn:not\(\[role=tab\]\)\s*\{[^}]*min-width:\s*var\(--h3c-target-min,\s*24px\)/);
  assert.match(css, /\.h3ctk-thumb-actions\s+\.h3ct-button:not\(\[role=tab\]\)\s*\{[^}]*min-height:\s*var\(--h3c-target-min,\s*24px\)/);
  assert.match(css, /@media\s*\(pointer:\s*coarse\)\s*\{[\s\S]*\.h3ctk-view-btn[\s\S]*--h3c-target-coarse,\s*44px/);
  assert.match(css, /--h3b-pressed,\s*#2a3a55/);
  assert.match(css, /--h3c-state-active-border,\s*#5b84c9/);
  assert.match(css, /@media\s*\(forced-colors:\s*active\)/);
});
