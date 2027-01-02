import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {snapPlacement,visibleSpans,placeClip} from '../../web/h3c_track_editor.mjs';
const fixture=()=>JSON.parse(fs.readFileSync(new URL('../fixtures/timeline_tracks.json',import.meta.url)));
test('cross-track edges snap and Shift bypass preserves exact drag position',()=>{
 const s=fixture();let p=snapPlacement(s,{id:'C',track:'v2',start:49,end:97,tolerance:3});assert.equal(p.start,48);assert.equal(p.end,96);assert.equal(p.guide,48);
 p=snapPlacement(s,{id:'C',track:'v2',start:49,end:97,tolerance:3,bypass:true});assert.equal(p.start,49);assert.equal(p.guide,null);
});
test('placement rejects same-track collisions without partial edits',()=>{
 const s=fixture(),before=structuredClone(s);assert.throws(()=>placeClip(s,'C','v1',20),/overlap/);assert.deepEqual(s,before);
 placeClip(s,'C','v2',48);assert.equal(s.boxes[1].start,48);
});
test('combined row represents uppermost picture and lower return with stable IDs',()=>{
 const s=fixture();assert.deepEqual(visibleSpans(s).map(p=>[p.start,p.end,p.id]),[[0,24,'A'],[24,72,'C'],[72,120,'B']]);
});

test('moving a clip away from its insertion bridge is refused and deleting a lane forgets its clips',async()=>{
 const {TrackEditor}=await import('../../web/h3c_track_editor.mjs');
 const s=fixture();s.bridges=[{before:'B',frames:12}];s.boxes[2].cut=true;
 const model=await import('../../web/h3c_timeline_model.mjs');
 assert.deepEqual(model.keptBridges(s).map(b=>b.before),['B']);
 s.boxes[2].start=60;assert.deepEqual(model.keptBridges(s),[]);
 const t=fixture();t.audio_clips=[{slot:'audio1',track:'a1',box_windows:{by_box:{C:{offset:0,duration:1},A:{offset:0,duration:1}}}}];
 t.bible={entities:[{id:'e',pins:[{box:'C'},{box:'A'}],looks:[{from:'C'},{from:'A'}]}]};
 const gone=t.boxes.filter(b=>b.track==='v2').map(b=>b.id);
 const tracks=await import('../../web/h3c_tracks.mjs');
 tracks.removeTrack(t,'v2');model.forgetBoxes(t,gone);
 assert.deepEqual(Object.keys(t.audio_clips[0].box_windows.by_box),['A']);
 assert.deepEqual(t.bible.entities[0].pins,[{box:'A'}]);assert.deepEqual(t.bible.entities[0].looks,[{from:'A'}]);
});

test('retracted timeline ruler and stills have sticky left gutter heads above playhead and scrub relative to rulerBody', async () => {
 const { findAll, installDom } = await import('./fake_dom.mjs');
 installDom();
 const proto = Object.getPrototypeOf(document.createElement('div'));
 proto.getBoundingClientRect ??= () => ({ left: 0, top: 0, right: 600, bottom: 40, width: 600, height: 40 });
 proto.querySelectorAll ??= () => [];
 proto.querySelector ??= () => null;
 proto.setCustomValidity ??= () => {};
 proto.checkValidity ??= () => true;
 if (!('validity' in proto)) Object.defineProperty(proto, 'validity', { get: () => ({ valid: true }) });
 proto.focus ??= () => {};
 proto.closest ??= function closest(selector) {
  const classes = selector.split(',').map((p) => p.trim()).filter((p) => p.startsWith('.')).map((p) => p.slice(1));
  for (let cur = this; cur; cur = cur.parentNode) {
   if (classes.some((c) => cur.classList?.contains?.(c))) return cur;
  }
  return null;
 };
 globalThis.CustomEvent ??= class CustomEvent {
  constructor(type, init = {}) { this.type = type; this.bubbles = Boolean(init.bubbles); this.detail = init.detail; }
 };
 const { TimelineEditor } = await import('../../web/h3c_timeline_editor.mjs');
 const { Studio } = await import('../../web/h3c_studio.mjs');

 // 1. Track Mode: rulerHead and stillsHead are visible; ticks/markers live in rulerBody and stills live in stillsBody
 const trackState = fixture();
 trackState.markers = [{ id: 'm1', frame: 24, label: 'Beat 1' }];
 const host = {
  text: JSON.stringify(trackState),
  read() { return this.text; },
  write(v) { this.text = v; },
  context: () => 39,
  connected: () => ({ images: [], audios: [] }),
  viewUrl: () => '/view',
  changed() {},
  async queue() {},
 };
 const editor = new TimelineEditor(host);
 assert.ok(editor.rulerHead && editor.rulerBody, 'TimelineEditor exposes rulerHead and rulerBody inside rulerEl');
 assert.ok(editor.stillsHead && editor.stillsBody, 'TimelineEditor exposes stillsHead and stillsBody inside stillsEl');
 assert.equal(editor.rulerHead.parentNode, editor.rulerEl);
 assert.equal(editor.rulerBody.parentNode, editor.rulerEl);
 assert.equal(editor.stillsHead.parentNode, editor.stillsEl);
 assert.equal(editor.stillsBody.parentNode, editor.stillsEl);
 assert.equal(editor.rulerHead.hidden, false, 'rulerHead is visible in Track Mode');
 assert.equal(editor.stillsHead.hidden, false, 'stillsHead is visible in Track Mode');
 assert.ok(findAll(editor.rulerBody, (n) => n.classList?.contains('h3ct-tick')).length > 0, 'ruler ticks render inside rulerBody');
 assert.equal(findAll(editor.rulerBody, (n) => n.classList?.contains('h3ct-marker')).length, 1, 'markers render inside rulerBody');
 assert.ok(findAll(editor.stillsBody, (n) => n.classList?.contains('h3ct-still')).length > 0, 'still buttons render inside stillsBody');

 // 2. Scrubbing ignores pointerdown on rulerHead and measures against rulerBody (not rulerEl including gutter)
 editor.setPlayhead(10);
 editor.rulerEl.getBoundingClientRect = () => ({ left: 0, top: 0, right: 568, bottom: 24, width: 568, height: 24 });
 editor.rulerBody.getBoundingClientRect = () => ({ left: 68, top: 0, right: 568, bottom: 24, width: 500, height: 24 });
 let sought = [];
 editor.rulerEl.addEventListener('h3c-seek', (e) => sought.push(e.detail.frame));
 editor.scrubStart({
  button: 0, pointerId: 1, clientX: 20, target: editor.rulerHead, currentTarget: editor.rulerEl,
  preventDefault() {}, stopPropagation() {},
 });
 assert.equal(sought.length, 0, 'Pointerdown on sticky rulerHead must not seek playhead');
 assert.equal(editor.playheadFrame, 10);

 editor.scrubStart({
  button: 0, pointerId: 2, clientX: 318, target: editor.rulerBody, currentTarget: editor.rulerEl,
  preventDefault() {}, stopPropagation() {},
 });
 // (318 - 68) / 500 = 0.5 of span (defaultSpan = 480) -> frame 240
 assert.equal(editor.playheadFrame, Math.round(0.5 * editor.defaultSpan()), 'Scrubbing computes frame relative to rulerBody');
 assert.equal(sought.at(-1), editor.playheadFrame);

 // 3. Single-track mode hides rulerHead and stillsHead
 const singleHost = {
  ...host,
  text: JSON.stringify({ version: 1, prompt: '', boxes: [{ id: 'a1', frames: 48, cut: true, prompt: '', seed: 1 }] }),
 };
 const singleEditor = new TimelineEditor(singleHost);
 assert.equal(singleEditor.rulerHead.hidden, true, 'rulerHead hidden when tracks are disabled');
 assert.equal(singleEditor.stillsHead.hidden, true, 'stillsHead hidden when tracks are disabled');

 // 4. CSS guarantees sticky gutters sit at z-index 7 above playhead (z-index 5), zero margin-left overhang on ruler/stills, and compact coarse lane actions
 const origCreate = document.createElement.bind(document);
 document.createElement = (tag) => {
  const n = origCreate(tag);
  n.style.setProperty ??= function (k, v) { this[k] = v; };
  n.style.removeProperty ??= function (k) { delete this[k]; };
  return n;
 };
 globalThis.matchMedia ??= () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
 globalThis.MutationObserver ??= class { observe() {} disconnect() {} };
 document.addEventListener ??= () => {};
 globalThis.window ??= globalThis;
 globalThis.addEventListener ??= () => {};
 globalThis.innerWidth ??= 1440;
 globalThis.innerHeight ??= 900;
 globalThis.localStorage ??= { getItem: () => null, setItem() {} };
 new Studio();
 const timelineCss = document.getElementById('h3ct-style')?.textContent ?? '';
 const trackCss = document.getElementById('h3ct-track-editor-style')?.textContent ?? '';
 const studioCss = document.getElementById('h3cx-style')?.textContent ?? '';

 assert.match(timelineCss, /\.h3ct-ruler-head[^{]*\{[^}]*position:\s*sticky[^}]*left:\s*0[^}]*z-index:\s*7/i);
 assert.match(timelineCss, /\.h3ct-stills-head[^{]*\{[^}]*position:\s*sticky[^}]*left:\s*0[^}]*z-index:\s*7/i);
 assert.match(trackCss, /\.h3ct-track-head\{[^}]*position:sticky;left:0;z-index:7;/);
 assert.match(trackCss, /\.h3ct-independent \.h3ct-lane-header\{[^}]*z-index:7;/);
 assert.doesNotMatch(trackCss, /\.h3ct-lane\.h3ct-independent>\.h3ct-stills,[^}]*margin-left:var\(--h3ct-track-head/);
 assert.match(trackCss, /\.h3ct-independent>\.h3ct-audio \.h3ct-audio-lanes>\.h3ct-audio-lane\{[^}]*width:calc\(100% - var\(--h3ct-track-head/);
 assert.match(trackCss, /@media\(pointer:coarse\)\{[\s\S]*?\.h3ct-lane \.h3ci-button\.h3ct-lane-action\{[^}]*min-height:32px;min-width:32px/);
 assert.match(studioCss, /\.h3ct-lane-action[^{]*\{[^}]*min-height:\s*32px[^}]*min-width:\s*32px/i);
});

test('TimelineEditor.scrubStart caches ruler bounds, coalesces pointermove h3c-seek via rAF, and commits scrubbing: false on release', async () => {
 const { TimelineEditor } = await import('../../web/h3c_timeline_editor.mjs');
 const host = {
  text: JSON.stringify({
   version: 1,
   prompt: '',
   boxes: [
    { id: 'c1', frames: 48, exact: true, cut: false, prompt: 'A', seed: 1 },
    { id: 'c2', frames: 48, exact: true, cut: true, prompt: 'B', seed: 2 },
    { id: 'c3', frames: 48, exact: true, cut: true, prompt: 'C', seed: 3 },
   ],
  }),
  read() { return this.text; },
  write(t) { this.text = t; },
  context: () => 39,
  connected: () => ({ images: [], audios: [] }),
  viewUrl: (f) => `/view?filename=${f.filename}`,
  changed() {},
  async queue() {},
 };
 const editor = new TimelineEditor(host);

 let bodyRectCalls = 0;
 let rulerRectCalls = 0;
 editor.rulerBody.getBoundingClientRect = () => {
  bodyRectCalls += 1;
  return { left: 100, top: 0, right: 600, bottom: 24, width: 500, height: 24 };
 };
 editor.rulerEl.getBoundingClientRect = () => {
  rulerRectCalls += 1;
  return { left: 0, top: 0, right: 600, bottom: 24, width: 600, height: 24 };
 };

 const rafQueue = [];
 const origRaf = globalThis.requestAnimationFrame;
 const origCancelRaf = globalThis.cancelAnimationFrame;
 globalThis.requestAnimationFrame = (cb) => { rafQueue.push(cb); return rafQueue.length; };
 globalThis.cancelAnimationFrame = (id) => { rafQueue[id - 1] = null; };

 const events = [];
 editor.rulerEl.addEventListener('h3c-seek', (e) => events.push({ ...e.detail }));

 try {
  // 1. pointerdown reads bounds once and emits initial scrubbing: true event
  editor.scrubStart({
   button: 0, pointerId: 7, clientX: 150, target: editor.rulerBody, currentTarget: editor.rulerEl,
   preventDefault() {}, stopPropagation() {},
  });
  assert.equal(bodyRectCalls, 1, 'pointerdown reads rulerBody bounds once');
  assert.equal(rulerRectCalls, 0);
  assert.equal(events.length, 1);
  assert.equal(events[0].scrubbing, true);

  // 2. 10 rapid pointermove events: zero getBoundingClientRect calls, immediate playhead update, 1 coalesced rAF
  for (let i = 1; i <= 10; i += 1) {
   editor.rulerEl.dispatchEvent({ type: 'pointermove', pointerId: 7, clientX: 150 + i * 30 });
  }
  assert.equal(bodyRectCalls, 1, '10 pointermoves must not call getBoundingClientRect() again');
  assert.equal(rulerRectCalls, 0);
  assert.equal(events.length, 1, 'pointermoves before rAF must not dispatch synchronous h3c-seek');
  const expectedMoveFrame = Math.round(((450 - 100) / 500) * (editor.span ?? editor.defaultSpan()));
  assert.equal(editor.playheadFrame, expectedMoveFrame, 'visual playhead updates immediately on every move');
  assert.equal(rafQueue.length, 1, '10 pointermoves coalesce to 1 scheduled rAF');

  // Flushing rAF dispatches a single scrubbing: true h3c-seek for the latest pointer position
  rafQueue.shift()();
  assert.equal(events.length, 2);
  assert.deepEqual(events[1], { frame: expectedMoveFrame, scrubbing: true });

  // 3. Another move + pointerup cancels pending rAF and emits final scrubbing: false commit
  editor.rulerEl.dispatchEvent({ type: 'pointermove', pointerId: 7, clientX: 500 });
  assert.equal(rafQueue.length, 1);
  editor.rulerEl.dispatchEvent({ type: 'pointerup', pointerId: 7, clientX: 550 });
  assert.equal(events.length, 3);
  const expectedFinalFrame = Math.round(((550 - 100) / 500) * (editor.span ?? editor.defaultSpan()));
  assert.deepEqual(events[2], { frame: expectedFinalFrame, scrubbing: false });
  assert.equal(bodyRectCalls, 1, 'pointerup reuses cached bounds without extra reflow');

  // 4. pointercancel also emits final scrubbing: false commit using lastFrame when clientX is absent
  events.length = 0;
  editor.scrubStart({
   button: 0, pointerId: 8, clientX: 200, target: editor.rulerBody, currentTarget: editor.rulerEl,
   preventDefault() {}, stopPropagation() {},
  });
  editor.rulerEl.dispatchEvent({ type: 'pointermove', pointerId: 8, clientX: 350 });
  editor.rulerEl.dispatchEvent({ type: 'pointercancel', pointerId: 8 });
  assert.equal(events.at(-1).scrubbing, false, 'pointercancel emits scrubbing: false commit');
  assert.equal(events.at(-1).frame, Math.round(((350 - 100) / 500) * (editor.span ?? editor.defaultSpan())));

  // 5. Programmatic seekPlayheadTo leaves scrubbing undefined (defaults to immediate commit)
  events.length = 0;
  editor.seekPlayheadTo(24);
  assert.equal(events.length, 1);
  assert.equal(events[0].frame, 24);
  assert.equal(events[0].scrubbing, undefined);
 } finally {
  globalThis.requestAnimationFrame = origRaf;
  globalThis.cancelAnimationFrame = origCancelRaf;
 }
});

test('Classic track clips render data-clip-color and --h3c-clip-color alongside cut/trim classes, and support Inspector & contextmenu color pickers', async () => {
 const { findAll, installDom } = await import('./fake_dom.mjs');
 installDom();
 const proto = Object.getPrototypeOf(document.createElement('div'));
 proto.getBoundingClientRect ??= () => ({ left: 10, top: 20, right: 210, bottom: 60, width: 200, height: 40 });
 proto.querySelectorAll ??= () => [];
 proto.querySelector ??= () => null;
 proto.setCustomValidity ??= () => {};
 proto.checkValidity ??= () => true;
 if (!('validity' in proto)) Object.defineProperty(proto, 'validity', { get: () => ({ valid: true }) });
 proto.focus ??= () => {};
 proto.closest ??= () => null;
 document.body ??= document.createElement('body');
 document.addEventListener ??= () => {};
 document.removeEventListener ??= () => {};
 globalThis.ResizeObserver ??= class { observe() {} disconnect() {} };
 globalThis.matchMedia ??= () => ({ matches: false, addEventListener() {}, removeEventListener() {} });

 const { TimelineEditor } = await import('../../web/h3c_timeline_editor.mjs');
 const model = await import('../../web/h3c_timeline_model.mjs');
 let saved = JSON.stringify({
  version: 1,
  tracks: [{ id: 'v1', type: 'video', name: 'V1' }],
  prompt: '',
  boxes: [
   { id: 'c1', track: 'v1', start: 0, frames: 25, prompt: 'First', seed: 1, cut: false, color: '#4EA1F3' },
   { id: 'c2', track: 'v1', start: 25, frames: 25, prompt: 'Second', seed: 2, cut: true, new_scene: true, trim_in: 4, color: '#E0605A' },
  ],
 });
 const editor = new TimelineEditor({
  read: () => saved,
  write: (text) => { saved = text; },
  changed: () => {},
  connected: () => ({ images: [], audios: [], videos: [] }),
  context: () => 39,
  viewUrl: () => '',
 });
 try {
  editor.render();
  const trackClips = findAll(editor.root, (n) => n.classList?.contains('h3ct-track-clip'));
  assert.equal(trackClips.length, 2);
  assert.equal(trackClips[0].dataset.clipColor, '#4EA1F3');
  assert.equal(trackClips[0].style['--h3c-clip-color'] || trackClips[0].style.getPropertyValue?.('--h3c-clip-color'), '#4EA1F3');
  assert.equal(trackClips[1].dataset.clipColor, '#E0605A');
  assert.equal(trackClips[1].classList.contains('cut'), true);
  assert.equal(trackClips[1].classList.contains('new-scene'), true);
  assert.equal(trackClips[1].classList.contains('trimmed-left'), true);

  // Clip Inspector swatch picker updates clip color and Clear resets it
  assert.equal(editor.clipColorSwatches.length, model.MARKER_COLORS.length);
  const blueSwatch = editor.clipColorSwatches.find((s) => s.dataset.clipColor === '#4EA1F3');
  const purpleSwatch = editor.clipColorSwatches.find((s) => s.dataset.clipColor === '#A78BFA');
  assert.equal(blueSwatch.getAttribute('aria-pressed'), 'true');
  purpleSwatch.click();
  assert.equal(editor.state.boxes[0].color, '#A78BFA');
  assert.equal(purpleSwatch.getAttribute('aria-pressed'), 'true');
  editor.clipColorClearBtn.click();
  assert.equal(editor.state.boxes[0].color, undefined);
  assert.equal(editor.clipColorClearBtn.disabled, true);

  // Track clip contextmenu opens color picker and assigns color
  const refreshedClips = findAll(editor.root, (n) => n.classList?.contains('h3ct-track-clip'));
  refreshedClips[0].dispatchEvent({ type: 'contextmenu', clientX: 50, clientY: 60, preventDefault() {}, stopPropagation() {} });
  const ctxMenu = findAll(editor.root, (n) => n.dataset?.clipCtxMenu === '1')[0];
  assert.ok(ctxMenu, 'contextmenu should open clip color menu');
  const cyanSwatch = findAll(ctxMenu, (n) => n.dataset?.clipColor === '#4FD1C5')[0];
  assert.ok(cyanSwatch);
  cyanSwatch.click();
  assert.equal(editor.state.boxes[0].color, '#4FD1C5');

  // Read-only disables Clip Inspector & contextmenu swatches
  editor.state.requires = ['future-feature-1'];
  editor.render();
  assert.equal(editor.clipColorSwatches.every((s) => s.disabled === true), true);
  assert.equal(editor.clipColorClearBtn.disabled, true);
  const roClips = findAll(editor.root, (n) => n.classList?.contains('h3ct-track-clip'));
  roClips[0].dispatchEvent({ type: 'contextmenu', clientX: 50, clientY: 60, preventDefault() {}, stopPropagation() {} });
  const roMenu = findAll(editor.root, (n) => n.dataset?.clipCtxMenu === '1')[0];
  assert.ok(roMenu);
  const roSwatches = findAll(roMenu, (n) => n.dataset?.clipColor);
  assert.equal(roSwatches.every((s) => s.disabled === true), true);
 } finally {
  editor.trackEditor?._closeClipContextMenu?.();
  editor.destroy();
 }
});

