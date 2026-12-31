import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {findAll, installDom} from './fake_dom.mjs';

installDom();
const element = Object.getPrototypeOf(document.createElement('div'));
element.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100});
if (!('validity' in element)) Object.defineProperty(element, 'validity', {get: () => ({valid: true})});
element.querySelectorAll ??= () => [];
element.querySelector ??= () => null;
element.setCustomValidity ??= () => {};
element.pause ??= () => {};
element.load ??= () => {};
element.play ??= () => Promise.resolve();

const model = await import('../../web/h3c_timeline_model.mjs');
const {generationText} = await import('../../web/h3c_takes.mjs');
const {TimelineEditor} = await import('../../web/h3c_timeline_editor.mjs');
const {findClipLoraRouter, compiledClipLoraRouter, wireClipLoraRouterGraph} = await import('../../web/h3c_lora_router.mjs');

function makeFakeGraph() {
  let nextNodeId = 1;
  let nextLinkId = 1;
  const graph = {
    id: 'root',
    _version: 1,
    nodes: [],
    links: new Map(),
    subgraphs: new Map(),
    dirtyCalls: 0,
    getNodeById(id) {
      return this.nodes.find((n) => n.id === id) ?? null;
    },
    add(node) {
      if (node.id == null) node.id = nextNodeId++;
      node.graph = this;
      this.nodes.push(node);
      this._version++;
      return node;
    },
    setDirtyCanvas() {
      this.dirtyCalls++;
    },
  };

  function makeNode(type, {pos = [0, 0], size = [200, 100], inputs = [], outputs = [], widgets = [], mode = 0} = {}) {
    const node = {
      id: nextNodeId++,
      type,
      pos: [...pos],
      size: [...size],
      mode,
      graph: null,
      inputs: inputs.map((name) => ({name, link: null})),
      outputs: outputs.map((name) => ({name, links: []})),
      widgets: widgets.map((w) => ({...w})),
      addInput(name, inputType) {
        this.inputs.push({name, type: inputType, link: null});
      },
      connect(outSlot, targetNode, inSlot) {
        const g = this.graph ?? targetNode.graph;
        const oldLinkId = targetNode.inputs[inSlot].link;
        if (oldLinkId != null) {
          const old = g.links.get(oldLinkId);
          if (old) {
            const oldSrc = g.getNodeById(old.origin_id);
            const oldList = oldSrc?.outputs?.[old.origin_slot]?.links;
            if (oldList) {
              const idx = oldList.indexOf(oldLinkId);
              if (idx >= 0) oldList.splice(idx, 1);
            }
          }
          g.links.delete(oldLinkId);
        }
        const id = nextLinkId++;
        const link = {id, origin_id: this.id, origin_slot: outSlot, target_id: targetNode.id, target_slot: inSlot};
        g.links.set(id, link);
        this.outputs[outSlot].links.push(id);
        targetNode.inputs[inSlot].link = id;
        g._version++;
        return link;
      },
    };
    return node;
  }

  return {graph, makeNode};
}

test('timeline model omits clip-loras-1 when no box has lora_overrides', () => {
  const doc = {version: 1, boxes: [{id: 'b1', frames: 48, seed: 1, prompt: 'Wide.'}]};
  const state = model.parseState(JSON.stringify(doc));
  assert.equal(model.hasClipLoras(state), false);
  const out = JSON.parse(model.serialize(state));
  assert.equal(out.requires, undefined);
  assert.equal(out.boxes[0].lora_overrides, undefined);
});

test('timeline model round-trips lora_overrides and emits clip-loras-1', () => {
  const doc = {
    version: 1,
    requires: ['clip-loras-1'],
    boxes: [{
      id: 'b1',
      frames: 48,
      seed: 1,
      prompt: 'Wide.',
      lora_overrides: [
        {name: 'style.safetensors', strength_model: 0.75, strength_clip: 0.5, enabled: true},
        {name: 'motion.safetensors', strength_model: 0.4, enabled: false},
      ],
    }],
  };
  const state = model.parseState(JSON.stringify(doc));
  assert.equal(model.hasClipLoras(state), true);
  assert.ok(model.requiredFeatures(state).includes('clip-loras-1'));
  const out = JSON.parse(model.serialize(state));
  assert.ok(out.requires.includes('clip-loras-1'));
  assert.deepEqual(out.boxes[0].lora_overrides, [
    {name: 'style.safetensors', strength_model: 0.75, strength_clip: 0.5, enabled: true},
    {name: 'motion.safetensors', strength_model: 0.4, enabled: false},
  ]);
});

test('generationText formats LoRAs with optional CLIP strength', () => {
  const text = generationText({
    models: ['ltx_base.safetensors'],
    loras: [
      {name: 'stack.safetensors', strength: 0.9},
      {name: 'clip_style.safetensors', strength: 0.75, strength_clip: 0.4},
      {name: 'clip_only.safetensors', strength_clip: 0.5},
    ],
  });
  assert.match(text, /stack \(0\.9\)/);
  assert.match(text, /clip_style \(0\.75 \/ 0\.4\)/);
  assert.match(text, /clip_only \(clip 0\.5\)/);
});

test('Studio inspector seeds first LoRA on async first enable, preserves focus on edits, and toggles off cleanly', async () => {
  const doc = {version: 1, boxes: [{id: 'b1', frames: 48, seed: 1, prompt: 'Wide.'}]};
  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(value) { this.text = value; },
    context: () => 15,
    connected: () => ({images: [], audios: []}),
    viewUrl: (file) => `/view?filename=${file.filename}`,
    listLoras: async () => ['style.safetensors', 'motion.safetensors'],
    hasClipLoraRouter: () => false,
    changed() {},
  };
  const editor = new TimelineEditor(host);
  editor.setTab('box');
  assert.equal(editor.loraSection.hidden, false);

  // Toggle Clip LoRAs on -> triggers async listLoras and auto-seeds the first LoRA upon resolution.
  editor.setClipLorasEnabled(true);
  await new Promise((r) => setTimeout(r, 0));
  assert.deepEqual(editor.loraChoices, ['style.safetensors', 'motion.safetensors']);
  const seeded = JSON.parse(host.text);
  assert.ok(seeded.requires.includes('clip-loras-1'));
  assert.equal(seeded.boxes[0].lora_overrides.length, 1);
  assert.equal(seeded.boxes[0].lora_overrides[0].name, 'style.safetensors');

  // Visible Model and CLIP labels are rendered for each row.
  const fieldLabels = findAll(editor.loraBody, (n) => n.className === 'h3ct-lora-field-label').map((n) => n.textContent);
  assert.deepEqual(fieldLabels, ['Model', 'CLIP']);

  // Editing checkbox, dropdown, Model strength, and CLIP strength preserves DOM node identity (focus-safe).
  const rowBefore = findAll(editor.loraBody, (n) => n.className === 'h3ct-lora-row')[0];
  const toggleBefore = findAll(rowBefore, (n) => n.tagName === 'INPUT' && n.type === 'checkbox')[0];
  const selectBefore = findAll(rowBefore, (n) => n.tagName === 'SELECT')[0];
  const numInputsBefore = findAll(rowBefore, (n) => n.tagName === 'INPUT' && n.type === 'number');
  const [smBefore, scBefore] = numInputsBefore;
  assert.match(scBefore.title, /H3C_Timeline positive prompt encoding/);

  smBefore.value = '0.75';
  smBefore.dispatchEvent({type: 'change', preventDefault() {}, stopPropagation() {}});
  scBefore.value = '0.4';
  scBefore.dispatchEvent({type: 'change', preventDefault() {}, stopPropagation() {}});
  selectBefore.value = 'motion.safetensors';
  selectBefore.dispatchEvent({type: 'change', preventDefault() {}, stopPropagation() {}});
  toggleBefore.checked = false;
  toggleBefore.dispatchEvent({type: 'change', preventDefault() {}, stopPropagation() {}});

  const rowAfter = findAll(editor.loraBody, (n) => n.className === 'h3ct-lora-row')[0];
  assert.strictEqual(rowAfter, rowBefore, 'Row element must be reconciled in place');
  assert.strictEqual(findAll(rowAfter, (n) => n.tagName === 'SELECT')[0], selectBefore, 'Select must keep identity');
  assert.strictEqual(findAll(rowAfter, (n) => n.tagName === 'INPUT' && n.type === 'number')[0], smBefore, 'Model input must keep identity');
  assert.strictEqual(findAll(rowAfter, (n) => n.tagName === 'INPUT' && n.type === 'number')[1], scBefore, 'CLIP input must keep identity');
  assert.strictEqual(findAll(rowAfter, (n) => n.tagName === 'INPUT' && n.type === 'checkbox')[0], toggleBefore, 'Checkbox must keep identity');

  const edited = JSON.parse(host.text);
  assert.deepEqual(edited.boxes[0].lora_overrides[0], {
    name: 'motion.safetensors',
    strength_model: 0.75,
    strength_clip: 0.4,
    enabled: false,
  });

  // Add a second LoRA override and verify it picks the unused choice.
  const addBtn = findAll(editor.loraBody, (n) => n.tagName === 'BUTTON' && n.textContent.includes('Add LoRA'))[0];
  assert.ok(addBtn, 'Add LoRA button should be rendered');
  addBtn.dispatchEvent({type: 'click', preventDefault() {}, stopPropagation() {}});
  const saved = JSON.parse(host.text);
  assert.equal(saved.boxes[0].lora_overrides.length, 2);
  assert.equal(saved.boxes[0].lora_overrides[1].name, 'style.safetensors');

  // Toggle Clip LoRAs off -> clears overrides and drops clip-loras-1.
  editor.setClipLorasEnabled(false);
  const cleared = JSON.parse(host.text);
  assert.equal(cleared.boxes[0].lora_overrides, undefined);
  assert.equal(cleared.requires, undefined);
});

test('Clip LoRAs stylesheet defines dark-theme rules for all .h3ct-lora-* classes', () => {
  const src = fs.readFileSync(new URL('../../web/h3c_timeline_editor.mjs', import.meta.url), 'utf8');
  for (const selector of [
    '.h3ct-lora-section',
    '.h3ct-lora-body',
    '.h3ct-lora-row',
    '.h3ct-lora-select',
    '.h3ct-lora-strength',
    '.h3ct-lora-warning',
  ]) {
    assert.ok(src.includes(`${selector} {`), `Expected CSS rule for ${selector}`);
  }
});

test('Missing router banner renders Insert H3 Clip LoRA Router button and flips to connected state', async () => {
  const doc = {version: 1, boxes: [{id: 'b1', frames: 48, seed: 1, prompt: 'Wide.'}]};
  let wired = false;
  let wireCalls = 0;
  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(value) { this.text = value; },
    context: () => 15,
    connected: () => ({images: [], audios: []}),
    viewUrl: (file) => `/view?filename=${file.filename}`,
    listLoras: async () => ['style.safetensors'],
    hasClipLoraRouter: () => wired,
    wireClipLoraRouter: () => {
      wireCalls++;
      wired = true;
      return {ok: true, wired: true, fallback: false};
    },
    changed() {},
  };
  const editor = new TimelineEditor(host);
  editor.setTab('box');
  editor.setClipLorasEnabled(true);
  await new Promise((r) => setTimeout(r, 0));

  const warningCard = findAll(editor.loraBody, (n) => n.classList?.contains?.('h3ct-lora-warning'))[0];
  assert.ok(warningCard, 'Amber warning card should render when router is missing');
  assert.equal(warningCard.classList.contains('connected'), false);
  assert.match(warningCard.textContent, /H3 Clip LoRA Router not connected/);
  assert.match(warningCard.textContent, /Model-weight per-clip LoRAs require H3 Clip LoRA Router/);
  assert.match(warningCard.textContent, /CLIP-strength LoRAs still apply and record in take metadata when H3C_Timeline has a connected clip input/);

  const wireBtn = findAll(warningCard, (n) => n.tagName === 'BUTTON' && n.textContent.includes('Insert H3 Clip LoRA Router'))[0];
  assert.ok(wireBtn, 'Insert H3 Clip LoRA Router button should be present');
  wireBtn.dispatchEvent({type: 'click', preventDefault() {}, stopPropagation() {}});

  assert.equal(wireCalls, 1);
  assert.equal(warningCard.classList.contains('connected'), true);
  assert.match(warningCard.textContent, /H3 Clip LoRA Router connected/);
});

test('Missing LoRA entries display (missing) label and panel warning without mutating saved entry.name', async () => {
  const doc = {
    version: 1,
    requires: ['clip-loras-1'],
    boxes: [{
      id: 'b1',
      frames: 48,
      seed: 1,
      prompt: 'Wide.',
      lora_overrides: [
        {name: 'uninstalled_style.safetensors', strength_model: 0.75, enabled: true},
        {name: 'style.safetensors', strength_model: 0.5, enabled: true},
      ],
    }],
  };
  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(value) { this.text = value; },
    context: () => 15,
    connected: () => ({images: [], audios: []}),
    viewUrl: (file) => `/view?filename=${file.filename}`,
    listLoras: async () => ['style.safetensors', 'motion.safetensors'],
    hasClipLoraRouter: () => false,
    changed() {},
  };
  const editor = new TimelineEditor(host);
  editor.setTab('box');
  await new Promise((r) => setTimeout(r, 0));

  const rows = findAll(editor.loraBody, (n) => n.classList?.contains?.('h3ct-lora-row'));
  assert.equal(rows.length, 2);
  assert.equal(rows[0].classList.contains('is-missing'), true);
  assert.equal(rows[1].classList.contains('is-missing'), false);

  const firstSelect = findAll(rows[0], (n) => n.tagName === 'SELECT')[0];
  assert.equal(firstSelect.value, 'uninstalled_style.safetensors');
  const firstOptions = findAll(firstSelect, (n) => n.tagName === 'OPTION');
  assert.equal(firstOptions[0].value, 'uninstalled_style.safetensors');
  assert.equal(firstOptions[0].textContent, 'uninstalled_style.safetensors (missing)');
  assert.equal(firstOptions[1].textContent, 'style.safetensors');

  const missingWarning = findAll(editor.loraBody, (n) => n.classList?.contains?.('h3ct-lora-missing-warning'))[0];
  assert.ok(missingWarning, 'Panel warning should render when a referenced LoRA is missing');
  assert.match(missingWarning.textContent, /Missing LoRA file in models\/loras: uninstalled_style\.safetensors/);

  // Saved clip state must preserve the raw entry.name without mutating it.
  assert.equal(editor.state.boxes[0].lora_overrides[0].name, 'uninstalled_style.safetensors');
  const saved = JSON.parse(host.text);
  assert.equal(saved.boxes[0].lora_overrides[0].name, 'uninstalled_style.safetensors');
});

test('Windows backslash LoRA paths match forward-slash saved names without flagging (missing)', async () => {
  const doc = {
    version: 1,
    requires: ['clip-loras-1'],
    boxes: [{
      id: 'b1',
      frames: 48,
      seed: 1,
      prompt: 'Wide.',
      lora_overrides: [
        {name: 'sub/style.safetensors', strength_model: 0.75, enabled: true},
      ],
    }],
  };
  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(value) { this.text = value; },
    context: () => 15,
    connected: () => ({images: [], audios: []}),
    viewUrl: (file) => `/view?filename=${file.filename}`,
    listLoras: async () => ['sub\\style.safetensors', 'motion.safetensors'],
    hasClipLoraRouter: () => true,
    changed() {},
  };
  const editor = new TimelineEditor(host);
  editor.setTab('box');
  await new Promise((r) => setTimeout(r, 0));

  const rows = findAll(editor.loraBody, (n) => n.classList?.contains?.('h3ct-lora-row'));
  assert.equal(rows.length, 1);
  assert.equal(rows[0].classList.contains('is-missing'), false);

  const select = findAll(rows[0], (n) => n.tagName === 'SELECT')[0];
  assert.equal(select.value, 'sub/style.safetensors');
  const options = findAll(select, (n) => n.tagName === 'OPTION');
  assert.equal(options.length, 2);
  assert.equal(options[0].value, 'sub/style.safetensors');
  assert.equal(options[0].textContent, 'sub/style.safetensors');
  assert.equal(options[1].value, 'motion.safetensors');

  const missingWarning = findAll(editor.loraBody, (n) => n.classList?.contains?.('h3ct-lora-missing-warning'));
  assert.equal(missingWarning.length, 0);

  // Saved state preserves raw forward-slash entry.name.
  assert.equal(editor.state.boxes[0].lora_overrides[0].name, 'sub/style.safetensors');
  const saved = JSON.parse(host.text);
  assert.equal(saved.boxes[0].lora_overrides[0].name, 'sub/style.safetensors');
});

test('wireClipLoraRouterGraph splices standard single-model graph with Undo steps', () => {
  const {graph, makeNode} = makeFakeGraph();
  const unet = graph.add(makeNode('UNETLoader', {pos: [0, 0], outputs: ['MODEL']}));
  const tl = graph.add(makeNode('H3C_Timeline', {pos: [300, 200], inputs: ['clip'], outputs: ['positive', 'negative', 'latent', 'segment']}));
  const shift = graph.add(makeNode('MiniMaxH3SigmaShift', {pos: [600, 0], inputs: ['model'], outputs: ['MODEL']}));
  const guider = graph.add(makeNode('BasicGuider', {pos: [900, 0], inputs: ['model', 'conditioning'], outputs: ['GUIDER']}));
  unet.connect(0, shift, 0);
  shift.connect(0, guider, 0);
  tl.connect(0, guider, 1);

  assert.equal(findClipLoraRouter(tl), false);

  let undoCount = 0;
  const result = wireClipLoraRouterGraph(tl, {
    graph,
    rootGraph: graph,
    createNode: () => makeNode('H3C_ClipLoraRouter', {
      inputs: ['model', 'segment', 'clip', 'continuation_model', 'lora_stack'],
      outputs: ['model', 'clip'],
    }),
    undoStep: () => { undoCount++; },
  });

  assert.equal(result.ok, true);
  assert.equal(result.wired, true);
  assert.equal(result.fallback, false);
  assert.equal(undoCount, 2, 'undoStep must be called before and after mutation');
  assert.equal(findClipLoraRouter(tl), true);

  const router = result.router;
  const routerModelLink = graph.links.get(router.inputs[0].link);
  const routerSegLink = graph.links.get(router.inputs[1].link);
  const shiftModelLink = graph.links.get(shift.inputs[0].link);
  assert.equal(routerModelLink.origin_id, unet.id);
  assert.equal(routerSegLink.origin_id, tl.id);
  assert.equal(routerSegLink.origin_slot, 3);
  assert.equal(shiftModelLink.origin_id, router.id);
});

test('wireClipLoraRouterGraph splices continuation-model graph preserving both model and continuation_model', () => {
  const {graph, makeNode} = makeFakeGraph();
  const baseUnet = graph.add(makeNode('UNETLoader', {pos: [0, 0], outputs: ['MODEL']}));
  const contUnet = graph.add(makeNode('UNETLoader', {pos: [0, 120], outputs: ['MODEL']}));
  const tl = graph.add(makeNode('H3C_Timeline', {pos: [200, 240], outputs: ['positive', 'negative', 'latent', 'segment']}));
  const cont = graph.add(makeNode('H3C_ContinuationModel', {pos: [500, 40], inputs: ['model', 'continuation_model', 'segment'], outputs: ['model']}));
  const guider = graph.add(makeNode('BasicGuider', {pos: [800, 40], inputs: ['model', 'conditioning'], outputs: ['GUIDER']}));
  baseUnet.connect(0, cont, 0);
  contUnet.connect(0, cont, 1);
  tl.connect(3, cont, 2);
  cont.connect(0, guider, 0);

  let undoCount = 0;
  const result = wireClipLoraRouterGraph(tl, {
    graph,
    rootGraph: graph,
    createNode: () => makeNode('H3C_ClipLoraRouter', {
      inputs: ['model', 'segment', 'clip', 'continuation_model', 'lora_stack'],
      outputs: ['model', 'clip'],
    }),
    undoStep: () => { undoCount++; },
  });

  assert.equal(result.ok, true);
  assert.equal(result.wired, true);
  assert.equal(undoCount, 2);
  assert.equal(findClipLoraRouter(tl), true);

  const router = result.router;
  assert.equal(graph.links.get(router.inputs[0].link).origin_id, baseUnet.id);
  assert.equal(graph.links.get(router.inputs[1].link).origin_id, tl.id);
  assert.equal(graph.links.get(router.inputs[3].link).origin_id, contUnet.id);
  assert.equal(graph.links.get(guider.inputs[0].link).origin_id, router.id);
});

test('wireClipLoraRouterGraph copies seam_lora_strength and seam_lora_scoped widget values from H3C_ContinuationModel', () => {
  const {graph, makeNode} = makeFakeGraph();
  const baseUnet = graph.add(makeNode('UNETLoader', {pos: [0, 0], outputs: ['MODEL']}));
  const tl = graph.add(makeNode('H3C_Timeline', {pos: [200, 240], outputs: ['positive', 'negative', 'latent', 'segment']}));
  const cont = graph.add(makeNode('H3C_ContinuationModel', {
    pos: [500, 40],
    inputs: ['model', 'segment', 'continuation_model'],
    outputs: ['model'],
    widgets: [
      {name: 'seam_lora_strength', value: 0.6},
      {name: 'seam_lora_scoped', value: true},
    ],
  }));
  const guider = graph.add(makeNode('BasicGuider', {pos: [800, 40], inputs: ['model', 'conditioning'], outputs: ['GUIDER']}));
  baseUnet.connect(0, cont, 0);
  tl.connect(3, cont, 1);
  cont.connect(0, guider, 0);

  const result = wireClipLoraRouterGraph(tl, {
    graph,
    rootGraph: graph,
    createNode: () => makeNode('H3C_ClipLoraRouter', {
      inputs: ['model', 'segment', 'clip', 'continuation_model', 'lora_stack'],
      outputs: ['model', 'clip'],
      widgets: [
        {name: 'seam_lora_strength', value: 0.0},
        {name: 'seam_lora_scoped', value: false},
      ],
    }),
  });

  assert.equal(result.ok, true);
  assert.equal(result.wired, true);
  const router = result.router;
  assert.equal(router.widgets.find((w) => w.name === 'seam_lora_strength')?.value, 0.6);
  assert.equal(router.widgets.find((w) => w.name === 'seam_lora_scoped')?.value, true);
});

test('wireClipLoraRouterGraph preserves incoming links to seam_lora_strength and seam_lora_scoped from H3C_ContinuationModel', () => {
  const {graph, makeNode} = makeFakeGraph();
  const baseUnet = graph.add(makeNode('UNETLoader', {pos: [0, 0], outputs: ['MODEL']}));
  const strengthNode = graph.add(makeNode('PrimitiveFloat', {pos: [0, 120], outputs: ['FLOAT']}));
  const scopedNode = graph.add(makeNode('PrimitiveBoolean', {pos: [0, 180], outputs: ['BOOLEAN']}));
  const tl = graph.add(makeNode('H3C_Timeline', {pos: [200, 240], outputs: ['positive', 'negative', 'latent', 'segment']}));
  const cont = graph.add(makeNode('H3C_ContinuationModel', {
    pos: [500, 40],
    inputs: ['model', 'segment', 'continuation_model', 'seam_lora_strength', 'seam_lora_scoped'],
    outputs: ['model'],
    widgets: [
      {name: 'seam_lora_strength', value: 0.4},
      {name: 'seam_lora_scoped', value: false},
    ],
  }));
  const guider = graph.add(makeNode('BasicGuider', {pos: [800, 40], inputs: ['model', 'conditioning'], outputs: ['GUIDER']}));
  baseUnet.connect(0, cont, 0);
  tl.connect(3, cont, 1);
  strengthNode.connect(0, cont, 3);
  scopedNode.connect(0, cont, 4);
  cont.connect(0, guider, 0);

  const result = wireClipLoraRouterGraph(tl, {
    graph,
    rootGraph: graph,
    createNode: () => makeNode('H3C_ClipLoraRouter', {
      inputs: ['model', 'segment', 'clip', 'continuation_model', 'lora_stack'],
      outputs: ['model', 'clip'],
      widgets: [
        {name: 'seam_lora_strength', value: 0.0},
        {name: 'seam_lora_scoped', value: false},
      ],
    }),
  });

  assert.equal(result.ok, true);
  assert.equal(result.wired, true);
  const router = result.router;
  const strengthSlot = router.inputs.find((p) => p.name === 'seam_lora_strength');
  const scopedSlot = router.inputs.find((p) => p.name === 'seam_lora_scoped');
  assert.ok(strengthSlot, 'router should have seam_lora_strength input slot');
  assert.ok(scopedSlot, 'router should have seam_lora_scoped input slot');
  assert.equal(graph.links.get(strengthSlot.link)?.origin_id, strengthNode.id);
  assert.equal(graph.links.get(scopedSlot.link)?.origin_id, scopedNode.id);
  assert.equal(router.widgets.find((w) => w.name === 'seam_lora_strength')?.value, 0.4);
  assert.equal(router.widgets.find((w) => w.name === 'seam_lora_scoped')?.value, false);
});

test('wireClipLoraRouterGraph copies all five stg_* widget values from H3C_ContinuationModel', () => {
  const {graph, makeNode} = makeFakeGraph();
  const baseUnet = graph.add(makeNode('UNETLoader', {pos: [0, 0], outputs: ['MODEL']}));
  const tl = graph.add(makeNode('H3C_Timeline', {pos: [200, 240], outputs: ['positive', 'negative', 'latent', 'segment']}));
  const cont = graph.add(makeNode('H3C_ContinuationModel', {
    pos: [500, 40],
    inputs: ['model', 'segment', 'continuation_model'],
    outputs: ['model'],
    widgets: [
      {name: 'seam_lora_strength', value: 0.5},
      {name: 'seam_lora_scoped', value: true},
      {name: 'stg_scale', value: 1.1},
      {name: 'stg_mode', value: 'hybrid'},
      {name: 'stg_blocks', value: '24-28'},
      {name: 'stg_start', value: 0.15},
      {name: 'stg_end', value: 0.45},
    ],
  }));
  const guider = graph.add(makeNode('BasicGuider', {pos: [800, 40], inputs: ['model', 'conditioning'], outputs: ['GUIDER']}));
  baseUnet.connect(0, cont, 0);
  tl.connect(3, cont, 1);
  cont.connect(0, guider, 0);

  const result = wireClipLoraRouterGraph(tl, {
    graph,
    rootGraph: graph,
    createNode: () => makeNode('H3C_ClipLoraRouter', {
      inputs: ['model', 'segment', 'clip', 'continuation_model', 'lora_stack'],
      outputs: ['model', 'clip'],
      widgets: [
        {name: 'seam_lora_strength', value: 0.0},
        {name: 'seam_lora_scoped', value: false},
        {name: 'stg_scale', value: 0.0},
        {name: 'stg_mode', value: 'context_contrast'},
        {name: 'stg_blocks', value: '28'},
        {name: 'stg_start', value: 0.1},
        {name: 'stg_end', value: 0.38},
      ],
    }),
  });

  assert.equal(result.ok, true);
  assert.equal(result.wired, true);
  const router = result.router;
  assert.equal(router.widgets.find((w) => w.name === 'seam_lora_strength')?.value, 0.5);
  assert.equal(router.widgets.find((w) => w.name === 'seam_lora_scoped')?.value, true);
  assert.equal(router.widgets.find((w) => w.name === 'stg_scale')?.value, 1.1);
  assert.equal(router.widgets.find((w) => w.name === 'stg_mode')?.value, 'hybrid');
  assert.equal(router.widgets.find((w) => w.name === 'stg_blocks')?.value, '24-28');
  assert.equal(router.widgets.find((w) => w.name === 'stg_start')?.value, 0.15);
  assert.equal(router.widgets.find((w) => w.name === 'stg_end')?.value, 0.45);
});

test('wireClipLoraRouterGraph preserves incoming links to all five stg_* inputs from H3C_ContinuationModel', () => {
  const {graph, makeNode} = makeFakeGraph();
  const baseUnet = graph.add(makeNode('UNETLoader', {pos: [0, 0], outputs: ['MODEL']}));
  const scaleNode = graph.add(makeNode('PrimitiveFloat', {pos: [0, 100], outputs: ['FLOAT']}));
  const modeNode = graph.add(makeNode('PrimitiveString', {pos: [0, 140], outputs: ['COMBO']}));
  const blocksNode = graph.add(makeNode('PrimitiveString', {pos: [0, 180], outputs: ['STRING']}));
  const startNode = graph.add(makeNode('PrimitiveFloat', {pos: [0, 220], outputs: ['FLOAT']}));
  const endNode = graph.add(makeNode('PrimitiveFloat', {pos: [0, 260], outputs: ['FLOAT']}));
  const tl = graph.add(makeNode('H3C_Timeline', {pos: [200, 320], outputs: ['positive', 'negative', 'latent', 'segment']}));
  const cont = graph.add(makeNode('H3C_ContinuationModel', {
    pos: [500, 40],
    inputs: ['model', 'segment', 'continuation_model', 'stg_scale', 'stg_mode', 'stg_blocks', 'stg_start', 'stg_end'],
    outputs: ['model'],
    widgets: [
      {name: 'seam_lora_strength', value: 0.0},
      {name: 'seam_lora_scoped', value: false},
      {name: 'stg_scale', value: 1.1},
      {name: 'stg_mode', value: 'hybrid'},
      {name: 'stg_blocks', value: '28'},
      {name: 'stg_start', value: 0.10},
      {name: 'stg_end', value: 0.38},
    ],
  }));
  const guider = graph.add(makeNode('BasicGuider', {pos: [800, 40], inputs: ['model', 'conditioning'], outputs: ['GUIDER']}));
  baseUnet.connect(0, cont, 0);
  tl.connect(3, cont, 1);
  scaleNode.connect(0, cont, 3);
  modeNode.connect(0, cont, 4);
  blocksNode.connect(0, cont, 5);
  startNode.connect(0, cont, 6);
  endNode.connect(0, cont, 7);
  cont.connect(0, guider, 0);

  const result = wireClipLoraRouterGraph(tl, {
    graph,
    rootGraph: graph,
    createNode: () => makeNode('H3C_ClipLoraRouter', {
      inputs: ['model', 'segment', 'clip', 'continuation_model', 'lora_stack'],
      outputs: ['model', 'clip'],
      widgets: [
        {name: 'seam_lora_strength', value: 0.0},
        {name: 'seam_lora_scoped', value: false},
        {name: 'stg_scale', value: 0.0},
        {name: 'stg_mode', value: 'context_contrast'},
        {name: 'stg_blocks', value: '28'},
        {name: 'stg_start', value: 0.10},
        {name: 'stg_end', value: 0.38},
      ],
    }),
  });

  assert.equal(result.ok, true);
  assert.equal(result.wired, true);
  const router = result.router;
  for (const [name, srcNode] of [
    ['stg_scale', scaleNode],
    ['stg_mode', modeNode],
    ['stg_blocks', blocksNode],
    ['stg_start', startNode],
    ['stg_end', endNode],
  ]) {
    const slot = router.inputs.find((p) => p.name === name);
    assert.ok(slot, `router should have ${name} input slot`);
    assert.equal(graph.links.get(slot.link)?.origin_id, srcNode.id, `${name} link should preserve origin`);
  }
});

test('wireClipLoraRouterGraph falls back safely on nested or ambiguous graphs with toast instructions', () => {
  const {graph, makeNode} = makeFakeGraph();
  const tl = graph.add(makeNode('H3C_Timeline', {pos: [100, 100], size: [400, 200], outputs: ['positive', 'negative', 'latent', 'segment']}));
  const notifications = [];
  let undoCount = 0;

  const result = wireClipLoraRouterGraph(tl, {
    graph,
    rootGraph: graph,
    createNode: () => makeNode('H3C_ClipLoraRouter', {
      inputs: ['model', 'segment', 'clip', 'continuation_model', 'lora_stack'],
      outputs: ['model', 'clip'],
    }),
    undoStep: () => { undoCount++; },
    notify: (payload) => notifications.push(payload),
  });

  assert.equal(result.ok, true);
  assert.equal(result.wired, false);
  assert.equal(result.fallback, true);
  assert.equal(undoCount, 2);
  assert.equal(notifications.length, 1);
  assert.match(notifications[0].detail, /Connect your video model link/);
  assert.equal(result.router.pos[0], 560);
  assert.equal(graph.links.get(result.router.inputs[1].link).origin_id, tl.id);
  assert.equal(findClipLoraRouter(tl), false, 'Fallback router with only segment connected must not report connected');

  // Verify compiled subgraph helper recognizes wired router in compiled prompt.
  assert.equal(compiledClipLoraRouter({
    output: {
      '5': {class_type: 'H3C_Timeline', inputs: {}},
      '4': {class_type: 'H3C_ClipLoraRouter', inputs: {model: ['1', 0], segment: ['5', 3]}},
      '6': {class_type: 'BasicGuider', inputs: {model: ['4', 0]}},
    },
  }, '5'), true);
});

test('ensureLorasLoaded returns active promise without duplicate listLoras calls and handles failure safely', async () => {
  const doc = {version: 1, boxes: [{id: 'b1', frames: 48, seed: 1, prompt: 'Wide.'}]};
  let listCalls = 0;
  let resolveFetch = null;
  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(value) { this.text = value; },
    context: () => 15,
    connected: () => ({images: [], audios: []}),
    viewUrl: (file) => `/view?filename=${file.filename}`,
    listLoras: () => {
      listCalls += 1;
      return new Promise((resolve) => { resolveFetch = resolve; });
    },
    changed() {},
  };
  const editor = new TimelineEditor(host);
  const p1 = editor.ensureLorasLoaded();
  const p2 = editor.ensureLorasLoaded();
  assert.strictEqual(p1, p2, 'Concurrent calls must share the same in-flight promise');
  assert.equal(listCalls, 1, 'listLoras must not be called twice while loading');
  assert.equal(editor.loraLoading, true);

  resolveFetch(['style.safetensors']);
  const result = await p1;
  assert.deepEqual(result, ['style.safetensors']);
  assert.equal(editor.loraLoading, false);
  const p3 = await editor.ensureLorasLoaded();
  assert.deepEqual(p3, ['style.safetensors']);
  assert.equal(listCalls, 1, 'Resolved cache must not trigger another fetch');

  // Error path resolves cleanly (no unhandled rejection) and records loraError.
  const errHost = {
    ...host,
    listLoras: async () => { throw new Error('LoRA endpoint unavailable'); },
  };
  const errEditor = new TimelineEditor(errHost);
  const errResult = await errEditor.ensureLorasLoaded();
  assert.equal(errResult, null);
  assert.equal(errEditor.loraLoading, false);
  assert.equal(errEditor.loraError, 'LoRA endpoint unavailable');
});

test('Saved Windows backslash LoRA path matches forward-slash installed LoRA without false missing warning', async () => {
  const doc = {
    version: 1,
    requires: ['clip-loras-1'],
    boxes: [{
      id: 'b1',
      frames: 48,
      seed: 1,
      prompt: 'Wide.',
      lora_overrides: [
        {name: 'sub\\style.safetensors', strength_model: 0.75, enabled: true},
      ],
    }],
  };
  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(value) { this.text = value; },
    context: () => 15,
    connected: () => ({images: [], audios: []}),
    viewUrl: (file) => `/view?filename=${file.filename}`,
    listLoras: async () => ['sub/style.safetensors', 'motion.safetensors'],
    hasClipLoraRouter: () => true,
    changed() {},
  };
  const editor = new TimelineEditor(host);
  editor.setTab('box');
  await editor.ensureLorasLoaded();

  const rows = findAll(editor.loraBody, (n) => n.classList?.contains?.('h3ct-lora-row'));
  assert.equal(rows.length, 1);
  assert.equal(rows[0].classList.contains('is-missing'), false);

  const select = findAll(rows[0], (n) => n.tagName === 'SELECT')[0];
  assert.equal(select.value, 'sub\\style.safetensors');
  const options = findAll(select, (n) => n.tagName === 'OPTION');
  assert.equal(options[0].value, 'sub\\style.safetensors');
  assert.equal(options[0].textContent, 'sub\\style.safetensors');

  const missingWarning = findAll(editor.loraBody, (n) => n.classList?.contains?.('h3ct-lora-missing-warning'));
  assert.equal(missingWarning.length, 0);
  assert.equal(editor.state.boxes[0].lora_overrides[0].name, 'sub\\style.safetensors');
});

test('Single-clip fetch failure with saved LoRAs does not loop, keeps alert visible, and retries on + Add LoRA click', async () => {
  const doc = {
    version: 1,
    requires: ['clip-loras-1'],
    boxes: [{
      id: 'b1',
      frames: 48,
      seed: 1,
      prompt: 'Wide.',
      lora_overrides: [{name: 'saved.safetensors', strength_model: 0.75, enabled: true}],
    }],
  };
  let listCalls = 0;
  let shouldFail = true;
  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(value) { this.text = value; },
    context: () => 15,
    connected: () => ({images: [], audios: []}),
    viewUrl: (file) => `/view?filename=${file.filename}`,
    listLoras: async () => {
      listCalls += 1;
      if (shouldFail) throw new Error('HTTP 503 LoRA service down');
      return ['saved.safetensors', 'recovered.safetensors'];
    },
    hasClipLoraRouter: () => false,
    wireClipLoraRouter: () => ({ok: true, wired: true, fallback: false}),
    changed() {},
  };
  const editor = new TimelineEditor(host);
  editor.setTab('box');
  await new Promise((r) => setTimeout(r, 10));

  // Passive renders must NOT re-fetch in a loop; error alert remains visible and + Add LoRA is enabled.
  assert.equal(listCalls, 1, 'Failed /h3c/loras fetch must not trigger a render retry loop');
  assert.equal(editor.loraLoading, false);
  assert.equal(editor._loraAddBtn.disabled, false);
  assert.equal(editor._loraAddBtn.getAttribute('aria-busy'), null);
  assert.equal(editor._loraErrorEl.getAttribute('role'), 'alert');
  assert.match(editor._loraErrorEl.textContent, /HTTP 503 LoRA service down/);
  assert.ok(editor.loraBody.children.includes(editor._loraErrorEl), 'Error banner must stay mounted in loraBody');

  // Wire button uses .h3ct-button (not .h3ct-btn) and router banner uses aria-live="polite".
  assert.equal(editor._loraWireBtn.classList.contains('h3ct-button'), true);
  assert.equal(editor._loraWireBtn.classList.contains('h3ct-btn'), false);
  assert.equal(editor._loraWarningEl.getAttribute('aria-live'), 'polite');

  // Re-rendering passively still does not hammer /h3c/loras.
  editor.renderClipLorasSection();
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(listCalls, 1);

  // Explicit + Add LoRA click retries with { force: true } and appends next unused LoRA on recovery.
  shouldFail = false;
  await editor.addClipLoraOverride();
  assert.equal(listCalls, 2);
  assert.equal(editor.loraError, '');
  assert.deepEqual(
    editor.state.boxes[0].lora_overrides.map((o) => o.name),
    ['saved.safetensors', 'recovered.safetensors'],
  );
});

test('Destroying editor while /h3c/loras is in-flight prevents post-destroy state mutation and host writes', async () => {
  const doc = {version: 1, boxes: [{id: 'b1', frames: 48, seed: 1, prompt: 'Wide.'}]};
  let resolveFetch = null;
  let writeCount = 0;
  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(value) { writeCount += 1; this.text = value; },
    context: () => 15,
    connected: () => ({images: [], audios: []}),
    viewUrl: (file) => `/view?filename=${file.filename}`,
    listLoras: () => new Promise((resolve) => { resolveFetch = resolve; }),
    changed() {},
  };
  const editor = new TimelineEditor(host);
  editor.setTab('box');
  editor.setClipLorasEnabled(true);
  const writesBeforeDestroy = writeCount;
  editor.destroy();

  resolveFetch(['style.safetensors']);
  await new Promise((r) => setTimeout(r, 10));

  assert.equal(writeCount, writesBeforeDestroy, 'Destroyed editor must not write to host when fetch settles');
  assert.deepEqual(editor.state.boxes[0].lora_overrides, [], 'Destroyed editor must not auto-seed box');
  assert.equal(editor.loraChoices, null);
});

test('Switching clips or entering Bulk Inspector while /h3c/loras is pending clears _loraOpenForBox and does not auto-seed unselected clip', async () => {
  const doc = {
    version: 1,
    boxes: [
      {id: 'b1', frames: 48, seed: 1, prompt: 'Clip 1'},
      {id: 'b2', frames: 48, seed: 2, prompt: 'Clip 2'},
    ],
  };
  let resolveFetch = null;
  let writeCount = 0;
  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(value) { writeCount += 1; this.text = value; },
    context: () => 15,
    connected: () => ({images: [], audios: []}),
    viewUrl: (file) => `/view?filename=${file.filename}`,
    listLoras: () => new Promise((resolve) => { resolveFetch = resolve; }),
    changed() {},
  };
  const editor = new TimelineEditor(host);
  editor.setTab('box');
  editor.select(0);
  editor.setClipLorasEnabled(true);
  assert.equal(editor._loraOpenForBox, 'b1');

  // Switch to Clip 2 before /h3c/loras resolves.
  editor.select(1);
  assert.equal(editor._loraOpenForBox, null);
  const writesAfterSwitch = writeCount;

  resolveFetch(['style_a.safetensors']);
  await new Promise((r) => setTimeout(r, 10));

  assert.equal(writeCount, writesAfterSwitch, 'Switching clips must prevent unintended auto-seed commit');
  assert.deepEqual(editor.state.boxes[0].lora_overrides, [], 'Clip 1 must not be auto-seeded while unselected');

  // Also verify entering Bulk Inspector (multi-select) prevents auto-seeding.
  let resolveFetch2 = null;
  let writeCount2 = 0;
  const host2 = {
    ...host,
    text: JSON.stringify(doc),
    write(value) { writeCount2 += 1; this.text = value; },
    listLoras: () => new Promise((resolve) => { resolveFetch2 = resolve; }),
  };
  const editor2 = new TimelineEditor(host2);
  editor2.setTab('box');
  editor2.select(0);
  editor2.setClipLorasEnabled(true);
  editor2.setSelectedIds(['b1', 'b2']);
  assert.equal(editor2._loraOpenForBox, null);
  const writesAfterBulk = writeCount2;

  resolveFetch2(['style_a.safetensors']);
  await new Promise((r) => setTimeout(r, 10));

  assert.equal(writeCount2, writesAfterBulk, 'Entering Bulk Inspector must prevent unintended auto-seed commit');
  assert.deepEqual(editor2.state.boxes[0].lora_overrides, []);
});

test('Studio LoRA picker renders continuity weight readiness and router compatibility badges and updates ChainSettings', async () => {
  const doc = {
    version: 1,
    requires: ['clip-loras-1'],
    boxes: [{
      id: 'b1',
      frames: 48,
      seed: 1,
      prompt: 'Wide.',
      lora_overrides: [
        {name: 'h3_antiburn_universal_v1.safetensors', strength_model: 0.4, enabled: true},
        {name: 'style.safetensors', strength_model: 0.6, enabled: true},
      ],
    }],
  };
  let catalog = null;
  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(value) { this.text = value; },
    context: () => 15,
    connected: () => ({images: [], audios: [], videos: [], video_audios: []}),
    viewUrl: (file) => `/view?filename=${file.filename}`,
    continuityWeights: () => catalog,
    listLoras: async () => {
      catalog = Object.freeze([
        Object.freeze({
          filename: 'h3_vae_roundtrip_calibrator_v1.safetensors',
          kind: 'vae_calibrator',
          storage: 'bundled',
          available: true,
          size_bytes: 75304,
          sha256_verified: true,
          compatible_nodes: Object.freeze(['H3C_ContextAVDecode', 'H3C_Timeline']),
        }),
        Object.freeze({
          filename: 'h3_seam_continuity_lora_v1.safetensors',
          kind: 'dit_lora',
          storage: 'bundled',
          available: true,
          size_bytes: 2528872,
          sha256_verified: true,
          compatible_nodes: Object.freeze(['H3C_ContinuationModel', 'H3C_ClipLoraRouter']),
        }),
        Object.freeze({
          filename: 'h3_antiburn_universal_v1.safetensors',
          kind: 'dit_lora',
          storage: 'external',
          external_status: 'local_installed',
          available: true,
          size_bytes: 9437184,
          sha256: null,
          sha256_verified: false,
          local_sha256: 'abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789',
          compatible_nodes: Object.freeze(['H3C_ContinuationModel', 'H3C_ClipLoraRouter']),
        }),
      ]);
      return ['h3_antiburn_universal_v1.safetensors', 'style.safetensors'];
    },
    hasClipLoraRouter: () => true,
    changed() {},
  };
  const editor = new TimelineEditor(host);
  editor.setTab('box');
  await editor.ensureLorasLoaded();

  // ChainSettings was refreshed with the verified VAE calibrator badge.
  assert.equal(editor.chain.vaeCalibratorStatusEl.hidden, false);
  assert.equal(editor.chain.vaeCalibratorStatusEl.textContent, 'Verified');

  // Row 0 (antiburn LoRA) shows Local · Router badge; Row 1 (regular LoRA) keeps badge hidden.
  const rows = findAll(editor.loraBody, (n) => n.classList?.contains?.('h3ct-lora-row'));
  assert.equal(rows.length, 2);
  const badge0 = findAll(rows[0], (n) => n.classList?.contains?.('h3ct-lora-weight-badge'))[0];
  const badge1 = findAll(rows[1], (n) => n.classList?.contains?.('h3ct-lora-weight-badge'))[0];
  assert.equal(badge0.hidden, false);
  assert.equal(badge0.textContent, 'Local · Router');
  assert.match(badge0.className, /is-local/);
  assert.match(badge0.title, /local SHA-256 abcdef012345/);
  assert.equal(badge1.hidden, true);

  // Continuity weights catalog strip shows both dit_lora entries.
  const catalogEl = findAll(editor.loraBody, (n) => n.classList?.contains?.('h3ct-lora-catalog'))[0];
  assert.ok(catalogEl, 'Continuity weights catalog strip should render');
  assert.match(catalogEl.textContent, /Seam LoRA: Verified · Router/);
  assert.match(catalogEl.textContent, /Anti-burn LoRA: Local · Router/);
});

test('Clip LoRAs filters per-row matches to dit_lora and downgrades bundled Seam LoRA badge when missing from models/loras', async () => {
  const weights = [
    {
      filename: 'h3_seam_continuity_lora_v1.safetensors',
      kind: 'dit_lora',
      storage: 'bundled',
      compatible_nodes: ['H3C_ContinuationModel', 'H3C_ClipLoraRouter'],
      available: true,
      size_bytes: 2652000,
      sha256: '1111111111111111',
      sha256_verified: true,
    },
    {
      filename: 'h3_vae_roundtrip_calibrator_v1.safetensors',
      kind: 'vae_calibrator',
      storage: 'bundled',
      compatible_nodes: ['H3C_ContextAVDecode'],
      available: true,
      size_bytes: 75304,
      sha256: '2222222222222222',
      sha256_verified: true,
    },
    {
      filename: 'h3_custom_external_v1.safetensors',
      kind: 'dit_lora',
      storage: 'external',
      external_status: 'unpublished',
      compatible_nodes: ['H3C_ClipLoraRouter'],
      available: false,
      size_bytes: null,
      sha256: null,
      sha256_verified: false,
    },
    {
      filename: 'h3_custom_with_recipe_v1.safetensors',
      kind: 'dit_lora',
      storage: 'external',
      external_status: 'unpublished',
      recipe: 'configs/training/custom_recipe.yaml',
      compatible_nodes: ['H3C_ClipLoraRouter'],
      available: false,
      size_bytes: null,
      sha256: null,
      sha256_verified: false,
    },
  ];
  installDom();
  const doc = {
    version: 1,
    boxes: [{
      id: 'b1',
      prompt: 'Shot 1',
      frames: 48,
      seed: 1,
      lora_overrides: [
        { name: 'h3_seam_continuity_lora_v1.safetensors', strength_model: 0.7, enabled: true },
        { name: 'h3_vae_roundtrip_calibrator_v1.safetensors', strength_model: 1.0, enabled: true },
        { name: 'h3_custom_external_v1.safetensors', strength_model: 0.5, enabled: true },
        { name: 'h3_custom_with_recipe_v1.safetensors', strength_model: 0.5, enabled: true },
      ],
    }],
  };
  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(value) { this.text = value; },
    context: () => 15,
    connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
    viewUrl: (file) => `/view?filename=${file.filename}`,
    // Neither bundled Seam LoRA nor non-LoRA calibrator is installed in models/loras/.
    listLoras: async () => ['other_style.safetensors'],
    continuityWeights: () => weights,
    hasClipLoraRouter: () => true,
    changed() {},
  };
  const editor = new TimelineEditor(host);
  editor.setTab('box');
  await editor.ensureLorasLoaded();
  editor.render();

  const rows = findAll(editor.loraBody, (n) => n.classList?.contains?.('h3ct-lora-row'));
  assert.equal(rows.length, 4);

  // Row 0: bundled Seam LoRA missing from models/loras/ should downgrade to warn badge (not green Verified · Router).
  assert.equal(rows[0].classList.contains('is-missing'), true);
  const badge0 = findAll(rows[0], (n) => n.classList?.contains?.('h3ct-lora-weight-badge'))[0];
  assert.equal(badge0.hidden, false);
  assert.equal(badge0.textContent, 'Bundled · Not in models/loras');
  assert.match(badge0.className, /is-warn/);
  assert.match(badge0.title, /seam_lora_strength/);
  assert.match(badge0.title, /models\/loras\//);

  // Row 1: non-LoRA kind (vae_calibrator) must NOT receive a LoRA continuity badge.
  const badge1 = findAll(rows[1], (n) => n.classList?.contains?.('h3ct-lora-weight-badge'))[0];
  assert.equal(badge1.hidden, true);

  // Row 2: generic external weight without recipe must not mention antiburn_universal_lora.yaml.
  const badge2 = findAll(rows[2], (n) => n.classList?.contains?.('h3ct-lora-weight-badge'))[0];
  assert.equal(badge2.hidden, false);
  assert.doesNotMatch(badge2.title, /antiburn_universal_lora\.yaml/);
  assert.match(badge2.title, /Install into models\/loras\//);

  // Row 3: external weight with explicit recipe interpolates weight.recipe.
  const badge3 = findAll(rows[3], (n) => n.classList?.contains?.('h3ct-lora-weight-badge'))[0];
  assert.equal(badge3.hidden, false);
  assert.match(badge3.title, /configs\/training\/custom_recipe\.yaml/);
});

test('h3c_timeline.js preserves continuity_weights in loadLoras and exposes read-only host getter', () => {
  const src = fs.readFileSync(new URL('../../web/h3c_timeline.js', import.meta.url), 'utf8');
  assert.match(src, /continuityWeights:\s*\(\)\s*=>\s*this\.continuityWeights\s*\?\?\s*null/);
  assert.match(src, /this\.continuityWeights\s*=\s*freezeContinuityWeights\(result\?\.continuity_weights\)/);
  assert.match(src, /if\s*\(!this\.editor\?\._loraLoadPromise\)/);
  assert.match(src, /this\.editor\._refreshLoraInspectors\(\)/);
});
