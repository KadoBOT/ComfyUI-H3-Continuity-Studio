import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { isFresh, joinKind, parseState, visibleFrames } from '../../web/h3c_timeline_model.mjs';
import { isOptionalCanvasSocket } from '../../web/h3c_timeline_sockets.mjs';

const root = fileURLToPath(new URL('../..', import.meta.url));
const STARTER_PATH = path.join(root, 'examples', 'h3c_first_sequence_starter.json');
const README_PATH = path.join(root, 'README.md');
const TIMELINE_NODE_PATH = path.join(root, 'h3_continuity', 'timeline_node.py');

// Core ComfyUI MiniMax H3 nodes + H3C starter continuity nodes only.
const ALLOWED_STARTER_NODE_TYPES = new Set([
  'UNETLoader',
  'CLIPLoader',
  'VAELoader',
  'MiniMaxH3SigmaShift',
  'BasicGuider',
  'BasicScheduler',
  'RandomNoise',
  'KSamplerSelect',
  'SamplerCustomAdvanced',
  'H3C_ContextAVDecode',
  'H3C_ContinuityProtection',
  'H3C_Timeline',
  'H3C_SaveSegment',
]);

const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function loadJson(filePath) {
  return JSON.parse(fs.readFileSync(filePath, 'utf8'));
}

test('primary starter workflow uses only core ComfyUI MiniMax H3 nodes and active H3C continuity nodes', () => {
  assert.ok(fs.existsSync(STARTER_PATH), 'examples/h3c_first_sequence_starter.json must exist');
  const workflow = loadJson(STARTER_PATH);
  assert.ok(Array.isArray(workflow.nodes) && workflow.nodes.length === 14, 'starter workflow must contain exactly 14 nodes');
  assert.ok(Array.isArray(workflow.links) && workflow.links.length > 0, 'starter workflow must contain links');

  const nodeTypes = workflow.nodes.map((n) => n.type);
  assert.ok(nodeTypes.includes('H3C_Timeline'), 'starter workflow must include H3C_Timeline');
  assert.ok(nodeTypes.includes('H3C_SaveSegment'), 'starter workflow must include H3C_SaveSegment');
  assert.ok(nodeTypes.includes('H3C_ContextAVDecode'), 'starter workflow must include H3C_ContextAVDecode');
  assert.ok(nodeTypes.includes('H3C_ContinuityProtection'), 'starter workflow must include H3C_ContinuityProtection');
  assert.ok(!nodeTypes.includes('VAEDecode'), 'starter workflow must not include stock VAEDecode');
  assert.ok(!nodeTypes.includes('VAEDecodeAudio'), 'starter workflow must not include stock VAEDecodeAudio');

  const activeCtx = workflow.nodes.filter((n) => n.type === 'H3C_ContextAVDecode' && (n.mode ?? 0) === 0);
  assert.equal(activeCtx.length, 1, 'starter workflow must have 1 active H3C_ContextAVDecode');
  assert.equal(activeCtx[0].widgets_values_named?.audio_normalize, 'raw');
  assert.equal(activeCtx[0].widgets_values_named?.video_output, 'full_clip');

  const activeProt = workflow.nodes.filter((n) => n.type === 'H3C_ContinuityProtection' && (n.mode ?? 0) === 0);
  assert.equal(activeProt.length, 1, 'starter workflow must have 1 active H3C_ContinuityProtection');
  assert.equal(activeProt[0].widgets_values_named?.enabled, true);

  for (const type of nodeTypes) {
    assert.ok(!UUID_PATTERN.test(type), `starter workflow must not contain opaque UUID subgraph node: ${type}`);
    assert.ok(
      ALLOWED_STARTER_NODE_TYPES.has(type),
      `starter workflow contains non-core or third-party node type: ${type}`
    );
  }
});

test('primary starter workflow pre-populates at least two self-contained clips with a continuing join', () => {
  const workflow = loadJson(STARTER_PATH);
  const timelineNode = workflow.nodes.find((n) => n.type === 'H3C_Timeline');
  assert.ok(timelineNode, 'H3C_Timeline node missing');

  const timelineJson = timelineNode.widgets_values_named?.timeline
    ?? timelineNode.widgets_values?.find((v) => typeof v === 'string' && v.includes('"boxes"'));
  assert.equal(typeof timelineJson, 'string', 'H3C_Timeline must contain serialized timeline JSON');

  const state = parseState(timelineJson);
  assert.ok(state.boxes.length >= 2, `expected at least 2 clips, found ${state.boxes.length}`);

  const [clip1, clip2] = state.boxes;
  assert.ok((clip1.prompt ?? '').trim().length >= 20, 'Clip 1 must have a self-contained scene prompt');
  assert.ok((clip2.prompt ?? '').trim().length >= 20, 'Clip 2 must have a continuation prompt');
  assert.equal(isFresh(state, 0), true, 'Clip 1 must establish a fresh scene');
  assert.equal(isFresh(state, 1), false, 'Clip 2 must continue from Clip 1');
  assert.equal(joinKind(clip2), 'continue', 'Clip 2 must use continue join mode');
  assert.ok(visibleFrames(state, 0) > 0 && visibleFrames(state, 1) > 0, 'both clips must have positive frame counts');
});

test('primary starter workflow has valid link endpoints and hides unconnected optional sockets on H3C_Timeline', () => {
  const workflow = loadJson(STARTER_PATH);
  const byId = new Map(workflow.nodes.map((n) => [n.id, n]));

  for (const link of workflow.links) {
    const [linkId, originId, originSlot, targetId, targetSlot] = link;
    const origin = byId.get(originId);
    const target = byId.get(targetId);
    assert.ok(origin, `link ${linkId} references missing origin node ${originId}`);
    assert.ok(target, `link ${linkId} references missing target node ${targetId}`);
    assert.ok(origin.outputs?.[originSlot], `link ${linkId} references missing output slot ${originSlot} on node ${originId}`);
    assert.ok(target.inputs?.[targetSlot], `link ${linkId} references missing input slot ${targetSlot} on node ${targetId}`);
    assert.equal(target.inputs[targetSlot].link, linkId, `link ${linkId} mismatch on node ${targetId} input ${targetSlot}`);
    assert.ok(
      origin.outputs[originSlot].links?.includes(linkId),
      `link ${linkId} missing from node ${originId} output ${originSlot}`
    );
  }

  const timelineNode = workflow.nodes.find((n) => n.type === 'H3C_Timeline');
  const unconnectedOptional = (timelineNode.inputs ?? []).filter(
    (input) => isOptionalCanvasSocket(input) && input.link == null
  );
  assert.deepEqual(
    unconnectedOptional.map((i) => i.name),
    [],
    'starter workflow H3C_Timeline must not expose unconnected optional canvas sockets'
  );
});

test('README First sequence directs new creators to the two-clip starter and keeps generate_text_editing labeled advanced', () => {
  const readme = fs.readFileSync(README_PATH, 'utf8');
  const firstSeqMatch = /## First sequence([\s\S]*?)(?=\n## |\n$)/.exec(readme);
  assert.ok(firstSeqMatch, 'README.md must have a First sequence section');
  const section = firstSeqMatch[1];

  const starterIdx = section.indexOf('examples/h3c_first_sequence_starter.json');
  const editingIdx = section.indexOf('examples/h3c_timeline_generate_text_editing.json');
  assert.ok(starterIdx !== -1, 'First sequence must reference examples/h3c_first_sequence_starter.json');
  assert.ok(editingIdx !== -1, 'First sequence must keep examples/h3c_timeline_generate_text_editing.json');
  assert.ok(starterIdx < editingIdx, 'Starter workflow must be recommended before the advanced editing workflow');
  assert.match(section, /advanced[^.\n]*examples\/h3c_timeline_generate_text_editing\.json/i);
});

test('H3C_Timeline.define_schema marks non-core widgets advanced and uses plain creator tooltips', () => {
  const source = fs.readFileSync(TIMELINE_NODE_PATH, 'utf8');
  const schemaMatch = /class H3C_Timeline[\s\S]*?def define_schema\(cls\):([\s\S]*?)outputs=\[/.exec(source);
  assert.ok(schemaMatch, 'Could not locate H3C_Timeline.define_schema');
  const schemaBody = schemaMatch[1];

  for (const name of ['ref_image_size', 'audio_context_frames', 'project_id', 'pin_target_audio']) {
    const inputPattern = new RegExp(`["']${name}["'][\\s\\S]{0,220}?advanced=True`);
    assert.match(schemaBody, inputPattern, `${name} must be marked advanced=True in H3C_Timeline.define_schema`);
  }

  for (const jargon of ['noise_mask = 0.0', 'Stereo-Stem Packer', 'ref_audios', 'truncated at layer 50']) {
    assert.equal(
      schemaBody.includes(jargon),
      false,
      `H3C_Timeline.define_schema tooltips must not contain raw implementation jargon: ${jargon}`
    );
  }
});

test('all existing example workflows with H3C_Timeline parse without errors', () => {
  const examplesDir = path.join(root, 'examples');
  const files = fs.readdirSync(examplesDir).filter((f) => f.endsWith('.json'));
  for (const file of files) {
    const wf = loadJson(path.join(examplesDir, file));
    for (const node of wf.nodes ?? []) {
      if (node.type !== 'H3C_Timeline') continue;
      const raw = node.widgets_values_named?.timeline
        ?? node.widgets_values?.find((v) => typeof v === 'string' && v.includes('"boxes"'));
      if (typeof raw === 'string') {
        const parsed = parseState(raw);
        assert.ok(Array.isArray(parsed.boxes), `${file}: parsed timeline boxes must be an array`);
      }
    }
  }
});
