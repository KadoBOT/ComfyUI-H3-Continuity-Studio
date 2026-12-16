import test from 'node:test';
import assert from 'node:assert/strict';
import {installDom} from './fake_dom.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';

installDom();
const {FrameImages} = await import('../../web/h3c_frame_images.mjs');

// The still panel against a host whose saved-sources answers the test releases by hand.
function panel() {
  const asked = [];
  const state = model.parseState(JSON.stringify({version: 1, prompt: '', boxes: [{id: 'a', frames: 96, prompt: 'A street.'}]}));
  const host = {
    context: () => 39, connected: () => ({images: []}), read: () => model.serialize(editor.state), referenceContext: () => 'g1',
    stillSources(request, {signal} = {}) {
      return new Promise((resolve, reject) => {
        asked.push({request, signal, resolve});
        signal?.addEventListener('abort', () => reject(signal.reason));
      });
    },
  };
  const editor = {host, state, selected: 0, commits: 0, box() { return this.state.boxes[this.selected]; },
    commit() { this.commits += 1; }};
  const frames = new FrameImages(editor);
  editor.frameImages = frames;
  Object.assign(frames, {boxId: 'a', target: {kind: 'first'}, render() {}});
  return {frames, editor, asked};
}

const pin = (take) => ({sequence: 's', box: 'a', take, created: '2026-11-01T10:00:00', layout: 'h3', latent_stamp: [1, 2], moment: 0});

test('frame prompt edits persist separately and blank text uses the latest clip prompt', async () => {
  const {frames, editor} = panel();
  editor.state.prompt="Soft graphite shading. MIRA carries a blue umbrella.";
  editor.state.boxes[0].prompt='integrated_multimodal_description:\n\n[Shot 1] The stone fountain in a quiet courtyard. Nobody.\n\noverall_soundscape:\nSoft rain.\n\nnon_diegetic_music:\nN/A';
  frames.adapter='pixels';frames.referenceLabel='<Picture {index}>';
  assert.equal(frames.promptEl.value,'');
  frames.refreshControls=()=>{};
  const submitted=[];
  frames.host.generateStill=async request=>{submitted.push(request);return {state:'complete', request};};
  frames.renderGenerateControls();
  assert.equal(frames.generateButton.disabled,false);
  assert.equal((await frames.generate()).request.prompt,'integrated_multimodal_description:\n\n[Shot 1] The stone fountain in a quiet courtyard. Nobody.\n\noverall_soundscape:\nSoft rain.\n\nnon_diegetic_music:\nN/A');
  editor.state.boxes[0].prompt='The courtyard at dusk. Nobody.';
  frames.promptEl.value='   ';
  frames.renderGenerateControls();
  assert.equal(frames.generateButton.disabled,false);
  assert.equal((await frames.generate()).request.prompt,'The courtyard at dusk. Nobody.');
  frames.promptEl.value='An explicit still.';
  frames.promptEl.dispatchEvent({type:'input'});
  frames.promptEl.dispatchEvent({type:'change'});
  assert.equal(editor.state.boxes[0].previews[0].still_prompt,'An explicit still.');
  assert.equal(editor.state.boxes[0].prompt,'The courtyard at dusk. Nobody.');
  editor.state=model.parseState(model.serialize(editor.state));
  frames.promptEl.value='';
  frames.renderGenerateControls();
  assert.equal(frames.generateButton.disabled,false);
  assert.equal((await frames.generate()).request.prompt,'An explicit still.');
  frames.promptEl.dispatchEvent({type:'input'});
  frames.promptEl.dispatchEvent({type:'change'});
  assert.equal((await frames.generate()).request.prompt,'The courtyard at dusk. Nobody.');
  assert.equal(submitted.length,4);
});

test('a frame edit overrides a shared prepared prompt only for its own target', async () => {
  const {frames, editor}=panel();
  const first={kind:'first'},last={kind:'last'};
  editor.state.boxes[0].prompt='';
  editor.state.still_prompt_preparation={prompts:[{members:[{box:'a',target:first},{box:'a',target:last}],prompt:'A prepared still.'}]};
  frames.refreshControls=()=>{};
  frames.host.generateStill=async request=>({state:'complete',request});
  assert.ok(frames.promptSummary.children[0].children.includes(frames.promptEl));
  frames.saveField('still_prompt','First frame only.');
  assert.equal((await frames.generate()).request.prompt,'First frame only.');
  frames.target=last;
  assert.equal((await frames.generate()).request.prompt,'A prepared still.');
  assert.equal(editor.state.boxes[0].prompt,'');
});

test('Generate stays disabled only when neither still nor video text is available', async () => {
  const {frames,editor}=panel();
  editor.state.prompt='A global style cannot stand in for an empty clip.';
  editor.state.boxes[0].prompt='';frames.promptEl.value='   ';
  frames.refreshControls=()=>{};
  frames.host.generateStill=async()=>assert.fail('No request should be submitted');
  frames.renderGenerateControls();
  assert.equal(frames.generateButton.disabled,true);
  await assert.rejects(frames.generate(),/frame image prompt or a clip video prompt/);
});

test('an empty image seed draws a new random seed for every candidate request', async () => {
  const {frames, editor} = panel();
  frames.promptEl.value='A still.';
  frames.refreshControls=()=>{};
  frames.host.generateStill=async request=>({state:'complete', request});
  editor.state.boxes[0].seed=610001;
  for (const scope of ['native', 'box']) {
    frames.seedScope=scope;frames.seedEl.value='';
    const seeds=[];
    for (let i=0;i<4;i++) seeds.push((await frames.generate()).request.seed);
    for (const seed of seeds) assert.ok(Number.isSafeInteger(seed) && seed >= 0 && seed < 2 ** 32, `seed ${seed}`);
    assert.ok(new Set(seeds).size > 1, `${scope} seeds repeat: ${seeds}`);
    assert.ok(!seeds.includes(610001));
  }
  frames.seedEl.value='42';
  assert.equal((await frames.generate()).request.seed, 42);
});

test('a newer saved-sources load cancels the one it replaces before the host asks the server', async () => {
  const {frames, asked} = panel();
  const first = frames.loadSources(), second = frames.loadSources();
  assert.equal(asked.length, 2);
  assert.equal(asked[0].signal?.aborted, true);
  assert.equal(asked[1].signal?.aborted, false);
  asked[1].resolve({
    ok: true,
    choices: [pin('t2')],
    suggested: pin('t2'),
    continuity: {
      active: true, mode: 'scene_tail', reason: 'cut', new_scene: false, inherited: true,
      summary: 'Scene tail · Clip 1 last frame', vl_available: false,
      sources: [{kind: 'video_frame', box: 0, box_id: 'a', clip: 1, frame: 95, label: 'moment before this cut', ready: true}],
      missing: [],
    },
  });
  await Promise.all([first, second]);
  assert.equal(frames.sourcesFailed, false);
  assert.equal(frames.noteEl.textContent, '');
  assert.equal(frames.sourcePins.length, 1);
  assert.equal(frames.sourcePins[0].take, 't2');
  assert.equal(frames.continuity.summary, 'Scene tail · Clip 1 last frame');
});

test('the only load for a target is never cancelled and stores continuity without writing default still_source', async () => {
  const {frames, editor, asked} = panel();
  const load = frames.loadSources();
  assert.equal(asked[0].signal?.aborted, false);
  asked[0].resolve({ok: true, choices: [pin('t1')], suggested: pin('t1'), continuity: {active: false, mode: 'off', summary: 'Off (Visual memory is off)', sources: [], missing: []}});
  await load;
  assert.equal(frames.sourcePins.length, 1);
  assert.equal(editor.state.boxes[0].previews, undefined);
});

test('Continuity switch inherits video continuity, toggles per-shot opt-out without writing defaults, and updates generate payload', async () => {
  const {frames, editor} = panel();
  editor.state = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [
      {id: 'a', frames: 96, prompt: 'Lobby.', cut: true, memory: 'scene_tail'},
      {id: 'b', frames: 96, prompt: 'Elevator.', cut: true, memory: 'scene_tail'},
    ],
  }));
  Object.assign(editor, {selected: 1, uploadNote: null});
  frames.boxId = 'b';
  frames.target = {kind: 'first'};
  frames.host.viewUrl = file => `/view?filename=${file.filename}`;
  frames.host.pinGuide = null;
  frames.refreshControls = () => {};
  const submitted = [];
  frames.host.generateStill = async request => {submitted.push(request); return {state: 'complete', request};};
  delete frames.render;

  frames.continuity = {
    active: true, mode: 'scene_tail', reason: 'cut', new_scene: false, inherited: true,
    summary: 'Scene tail · Clip 1 last frame', vl_available: true,
    sources: [{kind: 'video_frame', box: 0, box_id: 'a', clip: 1, frame: 95, label: 'moment before this cut', ready: true}],
    missing: [{box: 0, box_id: 'a', clip: 1, label: 'scene establishing view', reason: 'not_rendered'}],
  };
  frames.render();
  assert.equal(frames.continuitySection.on, true);
  assert.equal(frames.continuitySection.head.disabled, false);
  assert.equal(frames.continuitySection.stateEl.textContent, 'Scene tail · Clip 1 last frame · VL');
  assert.match(frames.continuityBody.textContent, /Clip 1 frame 95 · moment before this cut/);
  assert.match(frames.continuityBody.textContent, /Clip 1 · scene establishing view \(not rendered yet\)/);
  assert.match(frames.continuityBody.textContent, /Clip Settings → Visual memory/);

  // Inheriting omits continuity override in request and serialized JSON.
  await frames.generate();
  assert.equal('continuity' in submitted[0], false);
  assert.equal(submitted[0].source, null);
  assert.equal('still_continuity' in (JSON.parse(model.serialize(editor.state)).boxes[1].previews?.[0] ?? {}), false);

  // Toggle OFF writes still_continuity: 'off' and sends continuity: 'off'.
  frames.continuitySection.onToggle(false);
  assert.equal(frames.continuitySection.on, false);
  assert.equal(frames.continuitySection.stateEl.textContent, 'Off for this shot');
  assert.equal(JSON.parse(model.serialize(editor.state)).boxes[1].previews[0].still_continuity, 'off');
  await frames.generate();
  assert.equal(submitted[1].continuity, 'off');

  // Toggle back ON deletes still_continuity (never serializes 'auto') and omits continuity from request.
  frames.host.stillSources = undefined;
  frames.continuitySection.onToggle(true);
  assert.equal(frames.continuitySection.on, true);
  assert.equal('still_continuity' in JSON.parse(model.serialize(editor.state)).boxes[1].previews[0], false);
  await frames.generate();
  assert.equal('continuity' in submitted[2], false);
});

test('Continuity switch handles cut with memory off, continuing clip with memory off, and default omission in model', () => {
  const {frames, editor} = panel();
  editor.state = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [
      {id: 'a', frames: 96, prompt: 'Lobby.', cut: true, memory: 'off', previews: [{target: {kind: 'first'}, frame: 0, still_continuity: 'auto'}]},
      {id: 'b', frames: 96, prompt: 'Elevator.', cut: false, memory: 'off', previews: [{target: {kind: 'first'}, frame: 0, still_continuity: 'off'}]},
    ],
  }));
  const saved = JSON.parse(model.serialize(editor.state));
  assert.equal('still_continuity' in saved.boxes[0].previews[0], false, 'non-off still_continuity is never serialized');
  assert.equal(saved.boxes[1].previews[0].still_continuity, 'off');

  Object.assign(editor, {uploadNote: null});
  frames.host.viewUrl = file => `/view?filename=${file.filename}`;
  frames.host.pinGuide = null;
  delete frames.render;

  // Box 0 (cut, memory off) -> switch OFF & disabled.
  frames.boxId = 'a';
  frames.target = {kind: 'first'};
  frames.render();
  assert.equal(frames.continuitySection.on, false);
  assert.equal(frames.continuitySection.head.disabled, true);
  assert.equal(frames.continuitySection.stateEl.textContent, 'Off (Visual memory is off)');

  // Box 1 (continuing, memory off, without opt-out) -> switch ON by default.
  delete editor.state.boxes[1].previews[0].still_continuity;
  frames.boxId = 'b';
  frames.target = {kind: 'first'};
  frames.render();
  assert.equal(frames.continuitySection.on, true);
  assert.equal(frames.continuitySection.head.disabled, false);
  assert.equal(frames.continuitySection.stateEl.textContent, 'Continue · previous clip');
});

test('candidate Render details displays provenance.continuity refs, skipped reasons, and VL summary', () => {
  const {frames, editor} = panel();
  const box = editor.state.boxes[0];
  box.previews = [{
    target: {kind: 'first'},
    frame: 0,
    images: [{
      file: {filename: 'c1.png', subfolder: 'h3_previews', type: 'output'},
      seed: 7,
      prompt: 'Elevator doors closing.',
      continuity: {
        mode: 'scene_tail',
        applied: true,
        refs: [{label: '<Picture 2>', slot: 'images.image_2', box: 0, box_id: 'a', clip: 1, frame: 95, kind: 'video_frame'}],
        skipped: [{label: 'scene establishing view', reason: 'capacity'}],
        vl_summary: 'Curly-haired man in grey suit holding dark suitcase in warm marble lobby.',
      },
    }],
  }];
  Object.assign(editor, {uploadNote: null});
  frames.host.viewUrl = file => `/view?filename=${file.filename}`;
  frames.host.pinGuide = null;
  frames.promptEl.value = 'Elevator doors closing.';
  delete frames.render;
  frames.render();
  const cardText = frames.candidatesEl.children[0].textContent;
  assert.match(cardText, /Continuity: scene_tail · <Picture 2> \(Clip 1 frame 95\)/);
  assert.match(cardText, /Skipped continuity: scene establishing view \(capacity\)/);
  assert.match(cardText, /VL continuity: Curly-haired man in grey suit holding dark suitcase/);
});

test('finished candidates are chosen right under the image, not below the prompt', () => {
  const {frames, editor} = panel();
  const box = editor.state.boxes[0];
  box.previews = [{target: {kind: 'first'}, frame: 0, images: [1, 2].map(n => ({file: {filename: `c${n}.png`, subfolder: '', type: 'output'}, seed: n, prompt: 'p'}))}];
  Object.assign(editor, {uploadNote: null});
  frames.host.viewUrl = file => `/view?filename=${file.filename}`;
  frames.host.pinGuide = null;
  frames.promptEl.value = 'p';
  delete frames.render;
  frames.render();
  const order = [...frames.root.children];
  assert.equal(order.indexOf(frames.candidatePicker), order.indexOf(frames.acceptedEl) + 1);
  assert.equal(frames.candidatePicker.hidden, false);
  assert.equal(frames.candidatesEl.children.length, 2);
  const caption = frames.acceptedEl.children.at(-1);
  assert.ok(caption.children.some(child => child.textContent === 'Use as guide'), 'the previewed candidate can be used from the image itself');
});

test('the saved ending of the clip before waits for edits to pause, and is not read for a clip left meanwhile', async () => {
  const {frames, editor} = panel();
  editor.state.boxes.push({id: 'b', frames: 96, prompt: 'B.'});
  const read = [];
  let release;
  frames.host.readBoundary = async id => {read.push(id);return null;};
  frames.host.stillsSettled = () => new Promise(resolve => {release = resolve;});
  frames.host.touchStills = () => {};
  Object.assign(frames, {boxId: 'b', target: {kind: 'first'}});
  const stayed = frames.showEnding();
  await Promise.resolve();
  assert.deepEqual(read, []);
  release();
  await stayed;
  assert.deepEqual(read, ['b']);
  const left = frames.showEnding();
  await Promise.resolve();
  frames.boxId = 'a';
  release();
  await left;
  assert.deepEqual(read, ['b'], 'the clip was left before the pause');
});

test('still generation with continuity and 64-bit BigInt seed/stamps serializes and recovers cleanly', async () => {
  const {StillClient} = await import('../../web/h3c_stills.mjs');
  const {parseJSON, stringifyJSON} = await import('../../web/h3c_project.mjs');
  const {frames, editor} = panel();
  const bigSeed = '18446744073709551615';
  const bigStampNs = '1796275296123456789';
  editor.state.boxes[0].prompt = 'Inside the brass elevator.';
  frames.refreshControls = () => {};
  frames.seedEl.value = bigSeed;
  const posted = [];
  const stillClient = new StillClient({
    context: () => 'g1',
    read: () => editor.state,
    write: async state => {
      // Round-trip through serialize/parseState just like TimelineHost.writeStillState.
      editor.state = model.parseState(model.serialize(state));
    },
    capture: async request => {
      // Simulate server response parsed via parseJSON with 64-bit seed and 19-digit st_mtime_ns stamp.
      const wire = `{"ok":true,"prompt_id":"00000000-0000-4000-8000-000000000001","prompt":{"5":{"class_type":"H3C_MiniMaxH3ImageStill","inputs":{"seed":${bigSeed}}}},"outputs":["h3c_still_output"],"provenance":{"request_id":"req-1","box":"a","target":{"kind":"first"},"frame":0,"prompt":"Inside the brass elevator.","seed":${bigSeed},"source":{"box":"prev","moment":174,"pixel_stamp":[${bigStampNs},123456]},"continuity":{"mode":"scene_tail","applied":true,"refs":[{"label":"<Picture 1>","clip":1,"frame":174,"kind":"video_frame"}]}}}`;
      const prepared = parseJSON(wire);
      return {...prepared, request: {...request, request_id: 'req-1', workflow: {ui: {nodes: []}}}};
    },
    request: async (url, body) => {
      const jsonText = stringifyJSON(body);
      posted.push({url, jsonText});
      if (url === '/prompt') return parseJSON(`{"prompt_id":"00000000-0000-4000-8000-000000000001"}`);
      return parseJSON(`{"ok":true,"state":"complete","images":[{"file":{"filename":"still_b2.png","subfolder":"h3_previews","type":"output"},"batch_index":0}]}`);
    },
  });
  frames.host.generateStill = async request => {
    const receipt = await stillClient.generate(request);
    await stillClient.recover();
    return receipt;
  };
  const receipt = await frames.generate();
  assert.equal(receipt.state, 'queued');
  assert.equal(posted.some(p => p.url === '/prompt' && p.jsonText.includes(bigSeed)), true);
  assert.equal(editor.state.still_requests[0].state, 'complete');
  assert.equal(editor.state.still_requests[0].provenance.seed, BigInt(bigSeed));
  assert.equal(editor.state.boxes[0].previews[0].images[0].file.filename, 'still_b2.png');
  assert.equal(editor.state.boxes[0].previews[0].images[0].seed, BigInt(bigSeed));
});

test('FrameImages disables single-still Generate while isStillBatchBusy returns true', async () => {
  const {editor} = panel();
  let busy = true;
  const frames = new FrameImages(editor, {isStillBatchBusy: () => busy});
  frames.boxId = 'a';
  frames.target = {kind: 'first'};
  frames.refreshControls = () => {};
  let called = 0;
  frames.host.generateStill = async () => { called += 1; return {state: 'complete'}; };
  frames.renderGenerateControls();
  assert.equal(frames.generateButton.disabled, true);
  assert.match(frames.generateButton.title, /batch/i);
  await frames.generate();
  assert.equal(called, 0);
  busy = false;
  frames.renderGenerateControls();
  assert.equal(frames.generateButton.disabled, false);
  await frames.generate();
  assert.equal(called, 1);
});

test('blank cut Last prompt shows end-state excerpt with clip duration and refuses mutation when continuous', async () => {
  const {frames, editor} = panel();
  editor.state = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [
      {id: 'a', frames: 96, prompt: 'Wide shot. End state: Mira stands at the open door holding the lantern.', ending_summary: 'Mira stands at the open doorway with the lantern raised.', cut: true},
      {id: 'b', frames: 96, prompt: 'Next shot.', cut: true},
    ],
  }));
  frames.boxId = 'a';
  frames.target = {kind: 'last'};
  frames.refreshControls = () => {};
  frames.host.generateStill = async request => ({state: 'complete', request});
  frames.renderGenerateControls();
  assert.equal(frames.promptExcerpt.hidden, false);
  assert.match(frames.promptExcerpt.textContent, /Using end state \(4s\): Mira stands at the open doorway/);

  // Make Clip 2 continuous -> Clip 1 Last refuses generate/upload/accept/saveField.
  editor.state.boxes[1].cut = false;
  frames.renderGenerateControls();
  assert.equal(frames.generateButton.disabled, true);
  await assert.rejects(frames.generate(), /Last frame is disabled/);
  await assert.rejects(frames.accept({filename: 'x.png', subfolder: '', type: 'output'}), /Last frame is disabled/);
});
