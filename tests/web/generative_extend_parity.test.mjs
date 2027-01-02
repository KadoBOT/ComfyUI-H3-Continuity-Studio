import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import {
  applyExtendClipToTimeline,
  specFingerprint,
} from '../../web/h3c_generative_extend.mjs';

const REPO_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');

const PYTHON_RUNNER = `
import copy, json, sys
from dataclasses import asdict
from h3_continuity import generative_extend as ge

payload = json.loads(sys.stdin.read())
out = {"fingerprints": [], "cases": []}

for spec in payload.get("fingerprints", []):
    out["fingerprints"].append(ge.spec_fingerprint(spec))

for case in payload.get("cases", []):
    doc = {
        "name": "parity",
        "settings": {
            "context_frames": case.get("timeline_context_frames", 39),
            "carry_audio": True,
        },
        "timeline": copy.deepcopy(case["timeline"]),
    }
    step_results = []
    for step in case["steps"]:
        kwargs = {
            "direction": step["direction"],
            "delta_frames": step["delta_frames"],
            "snap_mode": step.get("snap_mode", "grid"),
            "ripple": step.get("ripple", True),
            "carry_audio": step.get("carry_audio", True),
            "extend_prompt": step.get("extend_prompt", ""),
        }
        if "box_id" in step and step["box_id"] is not None:
            kwargs["box_id"] = step["box_id"]
        if "box_index" in step and step["box_index"] is not None:
            kwargs["box_index"] = step["box_index"]
        if "context_frames" in step and step["context_frames"] is not None:
            kwargs["context_frames"] = step["context_frames"]
        if "audio_continuation" in step and step["audio_continuation"] is not None:
            kwargs["audio_continuation"] = step["audio_continuation"]
        if "audio_feather" in step and step["audio_feather"] is not None:
            kwargs["audio_feather"] = step["audio_feather"]
        if "halo_ticks" in step and step["halo_ticks"] is not None:
            kwargs["halo_ticks"] = step["halo_ticks"]
        if "seed" in step and step["seed"] is not None:
            kwargs["seed"] = step["seed"]
        if step.get("use_current_done_fingerprint"):
            boxes = doc["timeline"]["boxes"]
            target = next(b for b in boxes if b["id"] == step["box_id"])
            kwargs["rendered_extend_done"] = ge.spec_fingerprint(target.get("generative_extend"))
        elif "rendered_extend_done" in step:
            kwargs["rendered_extend_done"] = step["rendered_extend_done"]

        try:
            plan = ge.apply_extend_clip(doc, **kwargs)
            step_results.append({"ok": True, "plan": asdict(plan)})
        except Exception as exc:
            step_results.append({"ok": False, "error": str(exc)})
    out["cases"].append({
        "name": case["name"],
        "steps": step_results,
        "timeline": doc["timeline"],
    })

sys.stdout.write(json.dumps(out))
`;

function runPythonFixtures(payload) {
  const candidates = [process.env.H3_PYTHON, 'python3', 'python'].filter(Boolean);
  let lastRes = null;
  for (const bin of candidates) {
    const res = spawnSync(bin, ['-B', '-c', PYTHON_RUNNER], {
      cwd: REPO_ROOT,
      input: JSON.stringify(payload),
      encoding: 'utf-8',
    });
    if (res.error && res.error.code === 'ENOENT') {
      lastRes = res;
      continue;
    }
    if (process.platform === 'win32' && res.status === 9009) {
      lastRes = res;
      continue;
    }
    assert.equal(
      res.status,
      0,
      `Python parity runner (${bin}) failed: ${res.stderr || res.stdout || res.error}`,
    );
    return JSON.parse(res.stdout);
  }
  assert.fail(
    `No working Python interpreter found (tried ${candidates.join(', ')}): ${lastRes?.stderr || lastRes?.error || 'unknown error'}`,
  );
}

function runJsCase(caseDef) {
  const tl = structuredClone(caseDef.timeline);
  const stepResults = [];
  for (const step of caseDef.steps) {
    let renderedExtendDone = step.rendered_extend_done ?? null;
    if (step.use_current_done_fingerprint) {
      const target = tl.boxes.find((b) => b.id === step.box_id);
      renderedExtendDone = specFingerprint(target?.generative_extend);
    }
    try {
      const { plan } = applyExtendClipToTimeline(tl, {
        boxId: step.box_id ?? null,
        boxIndex: step.box_index ?? null,
        direction: step.direction,
        deltaFrames: step.delta_frames,
        snapMode: step.snap_mode ?? 'grid',
        contextFrames: step.context_frames ?? null,
        timelineContextFrames: caseDef.timeline_context_frames ?? 39,
        ripple: step.ripple ?? true,
        carryAudio: step.carry_audio ?? true,
        audioContinuation: step.audio_continuation ?? null,
        audioFeather: step.audio_feather ?? null,
        haloTicks: step.halo_ticks ?? 40,
        extendPrompt: step.extend_prompt ?? '',
        seed: step.seed ?? null,
        renderedExtendDone,
      });
      stepResults.push({ ok: true, plan });
    } catch (err) {
      stepResults.push({ ok: false, error: err?.message || String(err) });
    }
  }
  return { name: caseDef.name, steps: stepResults, timeline: tl };
}

test('Cross-language parity: Python apply_extend_clip & spec_fingerprint match JS applyExtendClipToTimeline & specFingerprint', () => {
  const fingerprints = [
    null,
    {},
    { direction: 'tail', generated_new_frames: 0 },
    { direction: 'tail', generated_new_frames: 17, previous_rendered_frames: 39 },
    {
      direction: 'head',
      mode: 'head_precursor',
      generated_new_frames: 34,
      anchor_context_frames: 22,
      previous_rendered_frames: 56,
      head_frame_shift: 34,
      carry_audio: false,
      audio_continuation: 'guide',
      audio_feather: 4,
      prompt: 'café 🎬 日本語 "quotes" \\ backslash',
      seed: 123456,
    },
    {
      direction: 'tail',
      generated_new_frames: 51,
      previous_rendered_frames: 90,
      carry_audio: true,
      prompt: '',
      seed: null,
    },
  ];

  const cases = [
    {
      name: 'tail_plus_tail_coalescing_grid_and_markers',
      timeline: {
        version: 1,
        markers: [{ id: 'm1', frame: 15, label: 'Beat' }, { id: 'm2', frame: 50, label: 'Cue' }],
        boxes: [
          { id: 'b1', frames: 39, cut: true, prompt: 'Opening' },
          { id: 'b2', frames: 68, cut: false, prompt: 'Continuation' },
        ],
      },
      steps: [
        { box_id: 'b1', direction: 'tail', delta_frames: 17, snap_mode: 'grid', extend_prompt: 'slow push', seed: 42 },
        { box_id: 'b1', direction: 'tail', delta_frames: 17, snap_mode: 'grid' },
      ],
    },
    {
      name: 'tail_plus_tail_exact_snap_coalescing',
      timeline: {
        version: 1,
        boxes: [{ id: 'b1', frames: 39, cut: true, prompt: 'Exact tail' }],
      },
      steps: [
        { box_id: 'b1', direction: 'tail', delta_frames: 10, snap_mode: 'exact' },
        { box_id: 'b1', direction: 'tail', delta_frames: 10, snap_mode: 'exact' },
      ],
    },
    {
      name: 'head_plus_head_exact_snap_and_full_nested_coordinates',
      timeline: {
        version: 1,
        tracks: [{ id: 'v1', name: 'V1' }],
        markers: [{ id: 'm1', frame: 0, label: 'Start' }, { id: 'm2', frame: 39, label: 'Cut' }],
        bible: {
          entities: [
            {
              id: 'char1',
              pins: [
                { box: 'b1', frame: 6 },
                { box: 'b2', frame: 3 },
              ],
            },
          ],
        },
        boxes: [
          {
            id: 'b1',
            track: 'v1',
            start: 0,
            frames: 39,
            cut: true,
            prompt: 'Nested shot',
            patches: [
              {
                id: 'p1',
                in_frame: 10,
                out_frame: 27,
                snapped_start: 5,
                snapped_end: 22,
                guide_frame: 12,
                keyframe_guides: [{ frame: 11, image: 'a.png' }, { frame: 18, image: 'b.png' }],
                spatial_mask: { keyframes: [{ frame: 13, x: 0.2 }] },
                visual_boxes: [{ id: 'vb1', keyframes: [{ frame: 14, w: 0.3 }, { frame: 25, w: 0.6 }] }],
              },
            ],
            switch: { cuts: [{ at: 16, to: 'camB' }] },
            plate_changes: [{ frame: 20, plate: 'p.png' }],
            previews: [
              { frame: 0, target: { kind: 'first' } },
              { frame: 22, target: { kind: 'shot', shot: 2 } },
            ],
            layers: [
              {
                id: 'l1',
                previews: [
                  { shot: 1, frame: 0 },
                  { frame: 15, target: { kind: 'shot', shot: 2 } },
                ],
              },
            ],
          },
          {
            id: 'b2',
            track: 'v1',
            start: 39,
            frames: 68,
            cut: false,
            prompt: 'Next',
            memories: [{ box: 'b1', frame: 8 }, { box: 'other', frame: 2 }],
            layers: [{ id: 'l2', memories: [{ box: 'b1', frame: 19 }] }],
          },
        ],
      },
      steps: [
        { box_id: 'b1', direction: 'head', delta_frames: 10, snap_mode: 'exact', ripple: true },
        { box_id: 'b1', direction: 'head', delta_frames: 10, snap_mode: 'exact', ripple: true },
      ],
    },
    {
      name: 'continuing_clip_tail_coalescing',
      timeline: {
        version: 1,
        boxes: [
          { id: 'b1', frames: 39, cut: true, prompt: 'First' },
          { id: 'b2', frames: 68, cut: false, prompt: 'Continuing' },
        ],
      },
      steps: [
        { box_id: 'b2', direction: 'tail', delta_frames: 17, snap_mode: 'grid' },
        { box_id: 'b2', direction: 'tail', delta_frames: 17, snap_mode: 'grid' },
      ],
    },
    {
      name: 'pure_handle_reveal_preserves_pending_spec',
      timeline: {
        version: 1,
        boxes: [{ id: 'b1', frames: 39, trim_in: 12, cut: true, prompt: 'Trimmed' }],
      },
      steps: [
        { box_id: 'b1', direction: 'tail', delta_frames: 17, snap_mode: 'grid' },
        { box_id: 'b1', direction: 'head', delta_frames: 8, snap_mode: 'grid' },
      ],
    },
    {
      name: 'speed_retimed_0_5x_and_2_0x_ripple_and_overlap',
      timeline: {
        version: 1,
        tracks: [{ id: 'v1', name: 'V1' }],
        markers: [{ id: 'm1', frame: 78, label: 'M1' }, { id: 'm2', frame: 140, label: 'M2' }],
        boxes: [
          { id: 'slow', track: 'v1', start: 0, frames: 39, speed: 0.5, cut: true, prompt: 'Slow' },
          { id: 'fast', track: 'v1', start: 100, frames: 39, speed: 2.0, cut: true, prompt: 'Fast' },
          { id: 'after', track: 'v1', start: 128, frames: 39, cut: true, prompt: 'After' },
        ],
      },
      steps: [
        // Slow non-ripple tail overlaps fast at 100 (78 + 34 = 112 > 100) -> both reject
        { box_id: 'slow', direction: 'tail', delta_frames: 17, ripple: false },
        // Slow ripple tail succeeds -> shifts fast & after by +34
        { box_id: 'slow', direction: 'tail', delta_frames: 17, ripple: true },
        // Fast non-ripple tail fits exactly (134 + 20 + 8 = 162 <= 162) -> both succeed
        { box_id: 'fast', direction: 'tail', delta_frames: 17, ripple: false },
      ],
    },
    {
      name: 'retimed_head_non_ripple_overlap_check',
      timeline: {
        version: 1,
        tracks: [{ id: 'v1', name: 'V1' }],
        boxes: [
          { id: 'b1', track: 'v1', start: 0, frames: 39, speed: 0.5, cut: true, prompt: 'Slow prev' },
          { id: 'b2', track: 'v1', start: 90, frames: 39, cut: true, prompt: 'Target' },
        ],
      },
      steps: [
        // b1 ends at 0 + 78 = 78; b2 head extend by 17 without ripple places start at 73 < 78 -> both reject
        { box_id: 'b2', direction: 'head', delta_frames: 17, ripple: false },
        // With ripple=true -> succeeds
        { box_id: 'b2', direction: 'head', delta_frames: 17, ripple: true },
      ],
    },
    {
      name: 'rendered_extend_done_unblocks_opposite_direction_and_conflicts_reject',
      timeline: {
        version: 1,
        boxes: [{ id: 'b1', frames: 39, cut: true, prompt: 'Shot' }],
      },
      steps: [
        { box_id: 'b1', direction: 'tail', delta_frames: 17, extend_prompt: 'push in', seed: 11 },
        // Opposite direction rejected
        { box_id: 'b1', direction: 'head', delta_frames: 17 },
        // Conflicting prompt rejected
        { box_id: 'b1', direction: 'tail', delta_frames: 17, extend_prompt: 'pan left' },
        // Conflicting seed rejected
        { box_id: 'b1', direction: 'tail', delta_frames: 17, seed: 22 },
        // With matching rendered_extend_done -> opposite direction succeeds
        { box_id: 'b1', direction: 'head', delta_frames: 17, use_current_done_fingerprint: true },
      ],
    },
    {
      name: 'seconds_only_boxes_and_seed_max_bound',
      timeline: {
        version: 1,
        boxes: [
          { id: 's1', seconds: 2, cut: true, prompt: 'Two-second opening shot' },
          { id: 's2', seconds: 1.5, cut: true, prompt: 'Follow-up shot' },
        ],
        markers: [{ id: 'm1', frame: 60, label: 'After s1' }],
      },
      steps: [
        // Seed above MAX_SEED (2**64 - 1) must be rejected in both Python and JS
        { box_id: 's1', direction: 'tail', delta_frames: 17, seed: 18446744073709551616 },
        // Direct seconds-only box tail extend (2s = 48f -> snapped fresh 56f -> +17f = 73f)
        { box_id: 's1', direction: 'tail', delta_frames: 17, ripple: true, seed: 42 },
      ],
    },
  ];

  const pyOut = runPythonFixtures({ fingerprints, cases });

  // 1. Assert exact fingerprint parity for every spec
  for (let i = 0; i < fingerprints.length; i += 1) {
    assert.equal(
      specFingerprint(fingerprints[i]),
      pyOut.fingerprints[i],
      `specFingerprint mismatch on fixture #${i}: ${JSON.stringify(fingerprints[i])}`,
    );
  }

  // 2. Assert exact timeline, spec, plan, and error parity for every scenario
  for (let i = 0; i < cases.length; i += 1) {
    const jsRes = runJsCase(cases[i]);
    const pyRes = pyOut.cases[i];
    assert.equal(jsRes.steps.length, pyRes.steps.length, `Step count mismatch in ${cases[i].name}`);
    for (let s = 0; s < jsRes.steps.length; s += 1) {
      assert.equal(
        jsRes.steps[s].ok,
        pyRes.steps[s].ok,
        `Step ${s} ok mismatch in ${cases[i].name}: JS=${JSON.stringify(jsRes.steps[s])} PY=${JSON.stringify(pyRes.steps[s])}`,
      );
      if (jsRes.steps[s].ok) {
        assert.deepEqual(
          jsRes.steps[s].plan,
          pyRes.steps[s].plan,
          `Step ${s} plan mismatch in ${cases[i].name}`,
        );
      }
    }
    assert.deepEqual(
      jsRes.timeline,
      pyRes.timeline,
      `Final timeline mismatch in ${cases[i].name}`,
    );
  }
});
