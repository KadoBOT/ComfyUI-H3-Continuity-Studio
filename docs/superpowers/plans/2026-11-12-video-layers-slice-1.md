# Video layers, slice 1 (stacks render and play) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task, natively in one session (the user's rules forbid subagents). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A clip can hold up to four videos sharing its time; each layer renders as its own H3 generation, and the full video, "so far" and the Viewer play the composited stack.

**Architecture:** Layers and the switch plan are parsed beside the boxes (`Timeline.layers`, `Timeline.switches`, keyed by clip id), like `story` and `exact`, so `Box`, every box plan and every sum over `timeline.boxes` stay unchanged. A layer is planned by calling the existing planning functions on a *layer view* (a copy of the Timeline whose clip is replaced by a Cut stand-in), rendered with `render_layer`, and saved in `manifest.layers` as `layer@<id>`. A stack composite `stack@<clip id>.mp4` (picture blended by the fade weights, sound joined by `media.assemble_audio`) takes the main segment's place in `nodes.ordered_parts` as a virtual segment.

**Tech Stack:** Python 3 (ComfyUI embedded), PyAV, torch, safetensors, `unittest`; browser ES modules, `node --test`, Playwright for the browser check; `ffmpeg` only to make the fixtures once.

**Spec:** `docs/superpowers/specs/2026-11-12-video-layers-design.md` (approved 2026-11-12 with four changes). Ledger: `docs/roadmap-discipline/phases/2026-11-12-video-layers.md`, feature VL1.

**Branch:** `feat/video-layers` from main `33b7466` (v0.24.0).

## Global Constraints

- Feature name `video-layers-1`, in `timeline.REQUIRES` and the editor's `OWN_FEATURES`.
- `layers` holds at most 3 entries per clip, so a clip has at most 4 videos. A layer carries only `id`, `seed`, `prompt`, `first`, `last`, `previews`, `memory`, `memories`, `dialogue`.
- Layer ids are unique across every box id and layer id.
- `switch` = `{"cuts": [{"at", "to"}], "fade", "sound", "align"?}`. It is required when `layers` is not empty, and every layer appears in at least one cut. `cuts` are ordered by `at`, and each cut switches to a video other than the one on screen.
- Fade room: `at − ⌊fade/2⌋ ≥ 1` and `at + ⌈fade/2⌉ ≤ played`. Cuts are at least `fade` frames apart. `fade` is an integer from 0 to 12.
- Incoming weight at frame `f`: `clamp((f − (at − ⌊fade/2⌋)) / fade, 0, 1)`, and 1 from `at` when `fade` is 0.
- `sound` is `"screen"` or one video's id (the clip id for the main video). `align` maps a video id to `{"x", "y", "scale"}` and is identity when absent.
- On screen: the incoming video is on screen from its `at` frame on (it is the 50 % frame of a centred fade). The closing video is the one on screen at frame `played − 1`.
- `layers`, `switch` and `requires: video-layers-1` are written only when a clip has layers. A Timeline without layers serializes byte for byte as before, in Python fingerprints and in the editor.
- The clip after a stack starts with a Cut or New scene. Refusal sentence, in Python and in the editor's question: "Clip N continues from clip M. With several videos in clip M, clip N must start with a Cut." The editor appends " Change it?".
- No bridge or replacement leads into or out of a stacked clip.
- Stems: `layer@<id>` and `stack@<clip id>`, built the way `bridges.stem` builds `bridge@<id>` (a hashed form for ids outside `[a-z0-9]{1,40}`).
- Stack video: the main video's codec, size and fps, encoded through `media._add_video_stream` (no B-frames) at `FULL_VIDEO_CRF` (16), so `build_full_video` can still copy packets.
- UI words: "video", never "layer". Labels are "2 · main", "2b", "2c", "2d". The status line reads "N clips · on screen X s · renders Y s" when any clip has layers, and "N clips · X s" otherwise. Both use `model.seconds`.
- After changing any web module, run `node tools/module_versions.mjs --write`; the suite fails otherwise.

## Review Focus

1. **Resizing a stacked clip** below its swaps: the editor clamps the cuts into the fade room and the panel marks it. When the cuts still can't fit (spacing), Python refuses with the fade-room sentence instead of rendering. Pinned in Task 1 (`test_switch_outside_the_clip_is_refused`) and Task 2 (`resize clamps the swaps`).
2. **Moving or deleting around a stack:** a Continue clip moved after a stack, or a stack moved before a Continue clip, asks to change the follower to a Cut, and so does adding a video. Pinned in Task 2 (`continueAfterStack names the follower`).
3. **Missing or outdated layer renders:** "so far" plays the stack with the videos that have takes. A swap to a video without a take is skipped, so the video on screen before it carries on (figure 4: "Until 2d renders, the stack plays the main video, 2b and 2c and says so"). The full video waits for every video, and the status names the missing video ("Clip 2's video 2d has no take yet."). Pinned in Task 7 (`test_full_video_waits_for_every_video`, `test_so_far_skips_swaps_to_unrendered_videos`).
4. **A layer take at another size or frame rate** than the main video (for example after the node's width changed): the composite rescales and resamples it to the main video. Pinned in Task 6 (`test_layer_at_another_size_is_scaled_to_the_main_video`).
5. **A removed video still named by the switch:** removing a video drops its cuts, and sets `sound` back to `"screen"` when it named that video. Python refuses a `to` or `sound` that names no video. Pinned in Task 1 (`test_switch_must_name_videos_of_its_clip`) and Task 2 (`removeVideo drops its cuts and sound`).

## Fixtures

Committed under `tests/fixtures/video_layers/`, made once from the production files (never read by any test):

```powershell
$src = 'D:/development/rambrogi/work/orrery-productions/unguarded-lamplighter-20261112/composite/v3/02-first-lamp'
foreach ($n in '02a','02b') {
  ffmpeg -y -i "$src/$n.mp4" -vf "scale=288:160:flags=area" -c:v libx264 -preset slow -crf 18 -pix_fmt yuv420p `
    -bf 0 -g 24 -c:a aac -b:a 64k -ar 32000 -ac 2 -map_metadata -1 -fflags +bitexact "tests/fixtures/video_layers/$n.mp4"
}
```

- Picture: 288 × 160 (a quarter of 1152 × 640 on each side), H.264 yuv420p, no B-frames, 24 fps, 90 frames.
- Sound: AAC, 32 kHz stereo, 3.75 s.
- Checks after making them: `ffprobe` reports 90 frames and a 3.75 s duration for each. Each file is under 400 KB.
- The source paths and the command are recorded in `tests/fixtures/video_layers/README.md`.

## File Structure

| File | Responsibility |
|---|---|
| `h3_continuity/layers.py` (new) | Pure rules: validation of `layers`/`switch`, ids, the switch's weights and on-screen video, the closing video, the layer view, stems, `layer_key`, `keep`/`archive` of saved layers, layer states for status and render order |
| `h3_continuity/stacks.py` (new) | The stack composite: picture blend, sound join, `manifest.stacks` record and fingerprint, the virtual segment |
| `h3_continuity/timeline.py` | `REQUIRES`, `Timeline.layers`/`switches`/`render_layer`, calls into `layers.validate`, the Continue-after-stack and bridge rules |
| `h3_continuity/visual_memory.py` | The on-screen rule: a memory record reads the on-screen video's latents |
| `h3_continuity/timeline_node.py` | Render order (box, its layers, bridges, replacements, finish), `render_layer` runs, status `layers`/`done_layers`, stacks in the full video and so far |
| `h3_continuity/nodes.py` | `save_layer` in H3 Save Segment; stacks in `ordered_parts` |
| `h3_continuity/store.py` | `full_video_fingerprint` covers stacks (through the virtual segment) |
| `h3_continuity/takes.py`, `regeneration.py`, `generations.py` | Layer take identity (`("layer", id)`, `layer_fit`), fingerprint and export preflight learn about layers |
| `h3_continuity/timeline_api/contracts.py`, `planning.py` | Declared `layers`/`switch`, `render_layer` in the `not` clause, managed jobs refuse layers |
| `web/h3c_layers.mjs` (new) | Editor model for videos: add, remove, swap, fade, sound, clamp, on-screen bars, labels, the status-line sums, the Continue-after-stack question |
| `web/h3c_timeline_model.mjs` | `parseState`/`serialize` keep the fields, `OWN_FEATURES`, `requiredFeatures`, `newId`, `duplicateBox`, `splitBox` refusal |
| `web/h3c_timeline_editor.mjs` | Badge and stripes, expanded rows, swap handles, "+ Video", the video picker, Settings controls, the status line, `remaining()` |
| `web/h3c_studio.mjs` | Places the video picker, and the Viewer plays the stack or the picked video |
| `web/h3c_timeline.js` | `render_layer` requests |
| `tests/python/test_layers.py`, `test_layer_render.py`, `test_stacks.py`, `test_video_layers_acceptance.py` (new) | Python tests |
| `tests/web/video_layers_model.test.mjs`, `video_layers_track.test.mjs` (new) | Editor model and track tests |
| `tests/browser/video_layers.py` (new) | Chrome check of the UI at 1440 and 390 px |
| `docs/TIMELINE-VIDEO-LAYERS.md` (new), `mkdocs.yml`, `CHANGELOG.md` | Guide page and Unreleased entry |

## Checkpoint features

The ledger tracks the slice as five features, checkpointed as each passes:

| Ledger feature | Tasks |
|---|---|
| VL1.1 Data and model | 1, 2 |
| VL1.2 Rendering and storage | 3, 4, 5 |
| VL1.3 Composite and output | 6, 7 (holds the acceptance check) |
| VL1.4 UI | 8, 9, 10 |
| VL1.5 API and docs | 11 |

---

### Task 1: Python data, validation and rules

**Files:**
- Create: `h3_continuity/layers.py`
- Modify: `h3_continuity/timeline.py` (`REQUIRES`, `Timeline`, `parse`, `_bridges`)
- Test: `tests/python/test_layers.py`

**Interfaces:**
- Produces:
  - `layers.FEATURE = "video-layers-1"`
  - `layers.MAX_LAYERS = 3`
  - `layers.MAX_FADE = 12`
  - `layers.validate(parsed, raw_boxes, requires) -> None`: fills `parsed.layers: dict[str, list[dict]]` and `parsed.switches: dict[str, dict]`, both keyed by clip id and holding only clips with layers. Raises `ValueError` through `timeline._error`.
  - `layers.videos(timeline, index) -> list[str]`: `[clip id, *layer ids]`.
  - `layers.weight(switch, cut, frame) -> float`: the incoming weight of `cut` at `frame`.
  - `layers.on_screen(timeline, index, frame) -> str`: the video id.
  - `layers.closing(timeline, index) -> str`.
  - `layers.stacked(timeline, index) -> bool`.
  - `layers.layer_of(timeline, layer_id) -> tuple[int, dict] | None`.
  - `Timeline.layers`, `Timeline.switches` (default `{}`) and `Timeline.render_layer: str | None`.

- [ ] **Step 1: Write the failing tests** in `tests/python/test_layers.py`. Build the documents with `helpers.box`/`helpers.document`, and the shot 02 clip from the spec's Data section (`b2`, 90 frames, Cut, layer `b2v1`, cut at 27, fade 6, sound `"screen"`).
  - `test_shot_02_parses`: `parsed.layers["b2"][0]["id"] == "b2v1"` and `parsed.switches["b2"]["cuts"] == [{"at": 27, "to": "b2v1"}]`.
  - `test_layers_need_the_feature`: without `requires: ["video-layers-1"]`, the error contains `"video layers require video-layers-1"`.
  - `test_at_most_three_layers`: 4 layers raise `"box 1 has 5 videos; a clip holds at most 4"`.
  - `test_layer_fields_are_limited`: a layer with `frames` raises `"box 1 video 2 has frames, which a video takes from its clip"`.
  - `test_ids_are_unique_across_boxes_and_layers`: a layer id equal to another box id raises `"video id 'b1' is already used"`.
  - `test_switch_must_name_videos_of_its_clip`: a `to` or `sound` naming no video of the clip raises `"box 1 switch names 'zz', which is not one of its videos"`. A layer that appears in no cut raises `"box 1 video 2 is never on screen; add a swap to it"`.
  - `test_switch_outside_the_clip_is_refused`: with fade 6 on a 90-frame clip, `at` 2 and `at` 88 raise `"box 1 swap at frame 2 needs 3 frames of fade before it and 3 after, inside frames 1 to 90"`. Two cuts 4 frames apart raise `"box 1 swaps at frames 27 and 31 are closer than the 6-frame fade"`.
  - `test_fade_range`: fade 13 or 2.5 raises `"box 1 fade must be a whole number of frames from 0 to 12"`.
  - `test_continue_after_a_stack_is_refused`: box 2 stacked and box 3 not a cut raises exactly `"H3 Timeline: Clip 3 continues from clip 2. With several videos in clip 2, clip 3 must start with a Cut."`.
  - `test_no_bridge_touches_a_stack`: an insert bridge before stacked box 2 raises a `BridgeError` with `"bridge 1 leads into box 2, which has several videos"`. A bridge before box 3 (after the stack) raises `"bridge 1 leads out of box 2, which has several videos"`.
  - `test_weights_and_screen`: for the shot 02 switch, the weight at frame 24 is 0.0, at 27 is 0.5 and at 30 is 1.0. `on_screen(…, 26) == "b2"`, `on_screen(…, 27) == "b2v1"` and `closing(…) == "b2v1"`. With fade 0 the weight at 26 is 0 and at 27 is 1.
  - `test_without_layers_nothing_changes`: a Timeline without layers has `parsed.layers == {}` and `parsed.switches == {}`, and `rules.layout_key` equals its value before the change (pin it as a literal).
- [ ] **Step 2: Run** `python -m unittest tests.python.test_layers -v` with ComfyUI's Python (the `node tests/run.mjs` Python). Expected: import error or failures.
- [ ] **Step 3: Implement** `layers.py` and the `timeline.py` changes.
  - `parse` calls `layers.validate(parsed, boxes, requires)` after `parsed.exact` and `manual_dialogue` are set and before `memory_sources`.
  - `_bridges` refuses `before` equal to a stacked clip or the clip after one.
  - `REQUIRES` gains `layers.FEATURE`, imported lazily (as `still_scene` and `reference_assets` are) if a cycle appears.
  - A layer's `first`/`last` go through `_image_slot` and its `previews` through `_previews`, with the error number `"box N video K"`.
  - Layer `memory` follows `MEMORY_MODES` minus `"cast"` (Cast memory is the clip's, through the view), and `memories` has at most 3 entries.
- [ ] **Step 4: Run** the same command. Expected: all pass. Then run `node tests/run.mjs`. Expected: everything still passes.
- [ ] **Step 5: Commit** `feat(layers): parse video layers and the switch plan`.

### Task 2: Editor model

**Files:**
- Create: `web/h3c_layers.mjs`
- Modify: `web/h3c_timeline_model.mjs` (`parseState`, `serialize`, `OWN_FEATURES`, `requiredFeatures`, `newId`, `duplicateBox`, `moveBox` callers, `splitBox` or the split entry point, `normalize`)
- Test: `tests/web/video_layers_model.test.mjs`

**Interfaces:**
- Consumes: the rules in Global Constraints. They mirror Task 1.
- Produces, from `web/h3c_layers.mjs`:
  - `FEATURE`
  - `MAX_VIDEOS = 4`
  - `videosOf(state, index) -> [{id, label, main}]`: the labels are `"2 · main"`, `"2b"` and so on, from the clip number.
  - `addVideo(state, index) -> string | null`: the new id, or null when there is no room. It copies the clip's prompt and seed with fresh `previews: []`, `memory: 'off'`, `memories: []` and `dialogue: 'cues'`. The first layer gets a cut at `Math.round(played / 2)`. Each later layer gets a cut at the middle of the last on-screen span. Fade 6 and sound `'screen'` on creation.
  - `removeVideo(state, index, id)`: drops the video's cuts, and resets `sound` to `'screen'` when it named that video. Removing the last layer deletes `layers` and `switch`.
  - `setSwap(state, index, cut, at)`: clamped to the fade room and the neighbouring cuts.
  - `setFade(state, index, fade)`.
  - `setSound(state, index, sound)`.
  - `clampSwitch(state, index) -> boolean`: whether the cuts still fit after clamping.
  - `onScreenBars(box, played) -> [{id, start, end}]`.
  - `closingVideo(box, played) -> string`.
  - `renderFrames(state) -> number`: the played frames of every video.
  - `hasLayers(state) -> boolean`.
  - `continueAfterStack(state, index) -> string`: the question for the clip after `index`, or `''`.
- In `h3c_timeline_model.mjs`: `newId` also avoids every layer id. `parseState`/`serialize` copy `layers` (only these 9 keys per layer) and `switch`, only when `layers` is non-empty. `requiredFeatures` adds `FEATURE` when `hasLayers`. `OWN_FEATURES` gains it. `normalize` calls `clampSwitch` per stacked clip. `duplicateBox` gives the copy's layers new ids, makes the copy a Cut and retargets its switch. Split refuses a stacked clip with `"Split is not available on a clip with several videos."`.

- [ ] **Step 1: Write the failing tests** in `tests/web/video_layers_model.test.mjs`.
  - `round trip keeps layers and switch`: `serialize(parseState(text))` equals `text` for the shot 02 Timeline written by `serialize`.
  - `a timeline without layers serializes byte for byte`: for every JSON fixture already used by `tests/web/*.test.mjs` (at least `tests/fixtures/box_audio_windows.json`), `serialize(parseState(x))` is unchanged by this task (compare against the output of `git show 33b7466:web/h3c_timeline_model.mjs`, imported from a temporary copy).
  - `requires is written only with layers`: `requiredFeatures` includes `'video-layers-1'` after `addVideo`, and not after `removeVideo` of the only layer.
  - `newId avoids layer ids`: with `Math.random` stubbed to repeat a layer id once, `newId` returns another id.
  - `addVideo copies prompt and seed and places the swap`: on a 90-frame clip, the cut is at 45, the fade 6 and the sound `'screen'`. A fifth video returns `null`.
  - `removeVideo drops its cuts and sound`.
  - `resize clamps the swaps`: setting the clip to 30 frames moves a cut at 45 to 27 (`30 − 3`). `clampSwitch` returns false when two cuts can't fit.
  - `continueAfterStack names the follower`: returns `'Clip 3 continues from clip 2. With several videos in clip 2, clip 3 must start with a Cut. Change it?'`.
  - `duplicate gives the copy new layer ids and a Cut`.
  - `renderFrames sums every video`: shot 02 gives 180.
- [ ] **Step 2: Run** `node --test tests/web/video_layers_model.test.mjs`. Expected: failures.
- [ ] **Step 3: Implement** both modules. Import `h3c_layers.mjs` from the model with a `?v=` tag, then run `node tools/module_versions.mjs --write`.
- [ ] **Step 4: Run** the test file, then `node tests/run.mjs`. Expected: all pass, including `read_only_timeline.test.mjs`. A Timeline needing `video-layers-1` is no longer read-only; the read-only tests use `video-layers-1` as their unknown feature, so change those fixtures to `video-layers-99` and keep their assertions.
- [ ] **Step 5: Commit** `feat(layers): editor model for videos in a clip`.

### Task 3: Layer view, planning and identity

**Files:**
- Modify: `h3_continuity/layers.py`, `h3_continuity/timeline.py` (`render_layer` parsing), `h3_continuity/visual_memory.py`
- Test: `tests/python/test_layers.py` (new class `LayerViewTest`)

**Interfaces:**
- Produces:
  - `layers.view(timeline, index, layer) -> rules.Timeline`. It is a deep copy whose `boxes[index]` is `rules.Box(clip.id, played, layer prompt, layer seed, True, layer first, layer last, layer previews, clip plate_changes, layer memory, layer memories, clip new_scene)`. It also sets `exact[index] = True`, `manual_dialogue[index] = layer.dialogue == "manual"`, and `story[index]` to the clip's schedule and cast with `source: None`.
  - `layers.plan(timeline, index, layer, context, carry_audio, width, height, ref_image_size, images, audios, *, audio_context_frames=0) -> rules.BoxPlan`: `rules.plan_box` on the view, with notes renamed from "Box N" to "Clip N video 2b".
  - `layers.stem(layer_id) -> str`.
  - `layers.layer_key(timeline, index, layer, context) -> str`: `rules.layout_key` of the view.
  - `visual_memory.records(..., layer_entries=None)`. When the source clip is stacked and `layers.on_screen` at the remembered frame is a layer, the record reads that layer's entry and gains `"layer": id`. The whole-video replay reads the closing video. A missing layer render raises `"memory source box N's video 2b needs rendering first, or set box M's Visual memory to Off"`. `visual_memory.load` reads `layer_entries[record["layer"]]` for such records.
  - `parse` accepts `render_layer` naming a layer id. `render_box`, `render_bridge` and `render_layer` are mutually exclusive, with `"a run renders one box, one bridge or one video"`.

- [ ] **Step 1: Write the failing tests.**
  - `test_view_keeps_clock_and_identity`: for box 2 of a 3-box Timeline whose box 2 continues box 1, the view's `box_start`, `audio_box_spans`, `active_audio_clips` and `dialogue.box_events` at index 1 equal the main clip's. `is_fresh(view, 1)` is True, and `generated_frames(played, True)` is the plan's `generated`.
  - `test_layer_plan_uses_its_own_prompt_seed_and_first`: the plan's `slots.first` is the layer's `first`, `box.seed` is the layer seed, and `settings["context_frames"] == 0`.
  - `test_layer_key_differs_from_main`.
  - `test_memory_reads_the_video_on_screen`: box 3 remembers frame 26 and frame 30 of stacked box 2 (cut at 27). The records' `layer` keys are absent and `"b2v1"` respectively. Without `b2v1`'s entry the second raises the sentence above.
  - `test_render_layer_target`.
- [ ] **Step 2: Run** `python -m unittest tests.python.test_layers -v`. Expected: the new tests fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the tests, then the full suite. Expected: pass. Records of non-stacked sources have no `layer` key, so saved `memories` still compare equal.
- [ ] **Step 5: Commit** `feat(layers): plan a video through the layer view`.

### Task 4: Render order, saving and status

**Files:**
- Modify: `h3_continuity/timeline_node.py` (`execute`, new `H3C_Timeline.layer`, `_status`, `status_payload` call), `h3_continuity/timeline.py` (`status_payload`), `h3_continuity/nodes.py` (`save_layer`), `h3_continuity/layers.py` (`saved`, `archive`, `keep`, `states`)
- Test: `tests/python/test_layer_render.py`

**Interfaces:**
- Produces:
  - `layers.saved(manifest, layer_id) -> dict | None`
  - `layers.archive(folder, manifest, entry, now)`: takes record `{"layer": id, "archived", "folder"}`.
  - `layers.keep(folder, manifest, ids, now) -> int`
  - `layers.states(folder, timeline, manifest, done, known, context) -> list[State]`: `State(layer, index, status, note, entry)` with status `"waiting"` (its clip's main video isn't done), `"pending"`, `"next"` or `"done"`. A layer entry is done when its files exist and its record's `layout` equals `layer_key` and its settings match `rules.box_settings(True, mode, …)`.
  - Saved layer entry: `{"layer": id, "box": clip id, "stem": "layer@…", "frames", "context_frames": 0, "played", "video", "audio_sample_rate", "latent_width", "latent_height", "created", "timeline": {"layer": id, "box": clip id, "layout", "mode", "settings", "media", "seed", "memories"?}}`.
  - Status: each box item of a stacked clip gains `"videos": [{"id", "status", "video"?, "reason"?}]` for its layers. The payload gains `"done_layers": [ids]` and `"layers_remaining": n`, and the message names the next video ("Clip 2's video 2b is next.").
- Order in `execute`: the next box without a take, then (once its main video has a take) each of its layers without one, before moving to the next box. Bridges, replacements and `finish` come after every box and layer. `render_layer` renders that layer alone and refuses with the layer's note when it is `"waiting"`.
- `H3 Save Segment` routes `"layer" in segment.timeline` to `save_layer`. It archives the layer's earlier take, appends to `manifest["layers"]` and calls `layers.keep` with the Timeline's layer ids (sent in the record as `"layer_ids"`, unsaved like `splice`).

- [ ] **Step 1: Write the failing tests** with the `test_video_so_far.py` pattern (patched `authorize_sequence`, coded segment videos, zero latents).
  - `test_layers_render_right_after_their_clip`: with boxes a, b (stacked with `b2`, `b3`) and c, and a/b saved, `execute` called through a stubbed `conditioning.encode`/`prepare_segment` picks layer `b2`, then `b3` once `b2` is saved, then box c. Simulate the saves by writing `manifest.layers` entries.
  - `test_render_layer_waits_for_its_clip`: `render_layer: "b2"` before b has a take raises `"H3 Timeline: render clip 2 first; its video 2b plays inside it"`.
  - `test_save_layer_keeps_segments`: `save_layer` writes `layer@b2.mp4` and `.safetensors`, records the entry in `manifest.layers`, moves an earlier `layer@b2` take to `takes/`, and leaves `manifest.segments` unchanged.
  - `test_status_lists_videos`: the status box item for b has `videos == [{"id": "b2", "status": "next"}, {"id": "b3", "status": "pending"}]`, and `layers_remaining == 2`.
  - `test_without_layers_status_is_unchanged`: the status payload for an existing fixture has no `videos`, `done_layers` or `layers_remaining` keys.
- [ ] **Step 2: Run** `python -m unittest tests.python.test_layer_render -v`. Expected: failures.
- [ ] **Step 3: Implement.** Follow `H3C_Timeline.bridge` and `save_bridge`. The layer run uses `layers.plan`, encodes like a fresh box (no carried frames, no ending), and sets `segment.timeline_complete` when every box and layer has a take after it.
- [ ] **Step 4: Run** the tests, then the full suite. Expected: pass.
- [ ] **Step 5: Commit** `feat(layers): render and save videos after their clip`.

### Task 5: Takes, regeneration and export bookkeeping

**Files:**
- Modify: `h3_continuity/takes.py` (`_target`, `why`, new `layer_fit`, `in_use`, `takes_of`), `h3_continuity/regeneration.py` (`_fingerprint`), `h3_continuity/generations.py` (export sidecar preflight)
- Test: `tests/python/test_layer_render.py` (class `LayerBookkeepingTest`)

**Interfaces:**
- `takes._target(entry)` returns `("layer", id)` for an entry whose record has `"layer"`.
- `takes.layer_fit(sequence, layer_id, take) -> str`: `"its files are missing"`, `"seed not recorded"`, `"its clip isn't in the Timeline"`, `"its video isn't in the clip"`, or the layout/settings sentence from `layers.states`, or `""`.
- `regeneration._fingerprint` adds `manifest["layers"]` and `manifest["stacks"]` records and stamps only when present, so a fingerprint of a Timeline without layers is unchanged. The test pins the literal digest for a fixed folder.
- The generations preflight checks the files of `layers` entries as it checks `segments`.

- [ ] **Step 1: Write the failing tests.**
  - `test_layer_take_is_usable`: an archived layer take with a matching record gives `why == ""`.
  - `test_delete_unusable_keeps_layer_takes`: the takes cleanup removes nothing for it.
  - `test_fingerprint_without_layers_is_unchanged`.
  - `test_fingerprint_follows_layer_files`.
  - `test_export_preflight_sees_layer_files`.
- [ ] **Step 2: Run** them. Expected: failures.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** them and the full suite. Expected: pass.
- [ ] **Step 5: Commit** `feat(layers): takes, regeneration and export know about videos`.

### Task 6: Stack composite

**Files:**
- Create: `h3_continuity/stacks.py`, `tests/fixtures/video_layers/{02a.mp4,02b.mp4,README.md}`
- Test: `tests/python/test_stacks.py`

**Interfaces:**
- Consumes: `layers.weight`, `layers.on_screen`, `layers.stem`, `media.read_frames`, `media.assemble_audio`, `media._add_video_stream`, `store.load_waveform`, `store.save_segment`.
- Produces:
  - `stacks.stem(clip_id) -> str`
  - `stacks.sources(folder, timeline, index, main_entry, layer_entries) -> str | None`: the fingerprint over each video's stem and file stamps, the switch and the alignment. None when a video file is missing.
  - `stacks.build(folder, timeline, index, main_entry, layer_entries, crf) -> dict`: writes `stack@<id>.mp4` and `stack@<id>.safetensors` (zero video and audio latents plus the joined `waveform`). Returns the stack entry `{"stack": clip id, "stem", "frames": played, "context_frames": 0, "played", "video": {...}, "audio_sample_rate", "sources", "timeline": {"box": clip id}}`. The entry is recorded in `manifest["stacks"]`, replacing any earlier one for that clip.
  - `stacks.current(folder, manifest, timeline, index, main_entry, layer_entries) -> dict | None`: the recorded entry while its `sources` match and its files exist.
- Picture: decode every video's played frames with `av` (each video's own fps resampled to the main video's on the 24 fps clock, as `media._picks` does). Scale each frame to the main video's size, apply `align` (shift x, y in pixels and scale about the centre; identity skips the warp), and blend in float by the weights. Encode with the main video's codec and colour space through `media._add_video_stream`.
- Sound: `"screen"` gives `assemble_audio` the parts `(at₁, 0, outgoing)`, then for each cut `(at_{k+1} or played, at_k, incoming)`, using each video's saved waveform. One video id gives that video's waveform for the whole clip.

- [ ] **Step 1: Make the fixtures** with the command in the Fixtures section, then check them with `ffprobe` as described there.
- [ ] **Step 2: Write the failing tests** with coded frames (`test_partial_video.coded`/`decoded`).
  - `test_weights_blend_the_videos`: two 30-frame coded videos with a cut at 12 and fade 6 give labels of the first video for frames 0 to 8 and of the second for 15 to 29. Frames 9 to 14 hold the mix, checked on the mean colour within ±2 levels of `(1 − w)·a + w·b`.
  - `test_hard_cut`: fade 0 switches at exactly frame 12.
  - `test_sound_follows_the_screen`: constant waveforms 0.1 and 0.5 give a joined waveform of 0.1 before `sample_at_frame(12) − fade samples` and 0.5 from `sample_at_frame(12)`. Its length is `sample_at_frame(30)`.
  - `test_one_videos_sound`: `sound: "b2"` gives 0.5 throughout.
  - `test_layer_at_another_size_is_scaled_to_the_main_video`: a 64 px layer under a 32 px main video gives a 32 px stack.
  - `test_stack_is_reused_until_a_source_changes`: `current` returns the entry, and None after rewriting the layer video.
  - `test_stack_copies_into_the_full_video`: `media.build_full_video` over [segment a, stack b] made by `build` gives no "re-encoded" note.
- [ ] **Step 3: Run** `python -m unittest tests.python.test_stacks -v`. Expected: failures.
- [ ] **Step 4: Implement** `stacks.py`.
- [ ] **Step 5: Run** the tests and the full suite. Expected: pass.
- [ ] **Step 6: Commit** `feat(layers): composite a stack into one clip` with the fixtures.

### Task 7: Stacks in the full video, so far and status (acceptance check)

**Files:**
- Modify: `h3_continuity/nodes.py` (`ordered_parts`, `_plan_full_video`, callers of `rebuild_full_video`), `h3_continuity/timeline_node.py` (`_status`, `video_so_far`, `finish`), `h3_continuity/stacks.py`
- Test: `tests/python/test_video_layers_acceptance.py`, `tests/python/test_stacks.py` (class `StackOutputTest`)

**Interfaces:**
- `stacks.substitute(folder, timeline, manifest, count, crf, partial=False) -> tuple[dict, list[str]]`: `manifest` with each stacked clip's placed segment replaced by its current stack entry (built when missing), and the notes for clips whose videos aren't all rendered ("Clip 2's video 2d has no take yet."). The full video is built from the substituted manifest only when the notes are empty. With `partial`, used by "so far", a stack is composited from the videos that have takes. Its switch drops the cuts to videos without one, so the video before carries on. Its `sources` cover only the videos it used, and the status keeps the note.
- `ordered_parts` and `audio_parts` treat a stack entry as the segment of its box (`timeline.box`), so `video_clock`, soundtracks and replacements on neighbouring clips work unchanged.
- The status box item of a stacked clip gains `"stack": {"file", "frames", "fps"}`, which the Viewer plays as the clip's take.

- [ ] **Step 1: Write the acceptance test** `tests/python/test_video_layers_acceptance.py::ShotTwoTest::test_shot_02_rebuilds_from_its_two_videos`.
  - The Timeline is one clip `b2`: 90 frames, Cut, exact, layer `b2v1`, cut at 27, fade 6, sound `"screen"`, `requires: ["video-layers-1"]`.
  - Copy `02a.mp4` to `seg_0001.mp4` and `02b.mp4` to `layer@b2v1.mp4`. Write their safetensors with zero latents and each fixture's decoded AAC as `waveform` (PyAV decode, stereo, 32000 Hz). Record the segment in `manifest.segments` and the layer in `manifest.layers`.
  - Call `timeline_node._status(..., materialize=True)` with `is_done` true and the layer states done, then `nodes.wait_full_video` and `_status` again.
  - Assert the full video has exactly 90 frames at 24 fps and an audio duration of 3.75 s ± one AAC frame (1024 samples).
  - Decode the fixtures and the full video to RGB float. Assert the PSNR is ≥ 38 dB on every frame against: `02a[f]` for f in 0–24, `(1 − w)·02a[f] + w·02b[f]` with `w = (f − 24) / 6` for f in 25–29, and `02b[f]` for f in 30–89.
- [ ] **Step 2: Write the companion tests.**
  - `test_full_video_waits_for_every_video`: without the layer entry there is no `full_video`, and `export_error` contains `"Clip 1's video 1b has no take yet."`.
  - `test_so_far_skips_swaps_to_unrendered_videos`: a stack of main, 2b and 2c with no take for 2c. The so-far labels follow main, then 2b from 2b's swap to the clip's end, and `preview_error` names 2c.
  - `test_without_layers_the_full_video_is_unchanged`: `store.full_video_fingerprint` for an existing fixture manifest equals its literal value from main.
- [ ] **Step 3: Run** `python -m unittest tests.python.test_video_layers_acceptance tests.python.test_stacks -v`. Expected: failures.
- [ ] **Step 4: Implement.** `_status` and `finish` call `stacks.substitute` before `store.current_full_video`/`rebuild_full_video`, and `video_so_far` before joining. A stack is built under `SEQUENCE_LOCK` only for the materializing status, as the full video is.
- [ ] **Step 5: Run** the tests and the full suite. Expected: pass. Record in the plan's progress the measured full-video encode path: copy, or re-encode and why (spec Risks: full-video speed).
- [ ] **Step 6: Commit** `feat(layers): stacks play in the full video and so far`.

### Task 8: Timeline track, collapsed and status line

**Files:**
- Modify: `web/h3c_timeline_editor.mjs` (`renderTrack`, `renderHead`, `remaining`, `nextBox`, the marker row Last caption), the editor's injected style block
- Test: `tests/web/video_layers_track.test.mjs` (with `tests/web/fake_dom.mjs`)

**Interfaces:**
- Consumes: `videosOf`, `onScreenBars`, `closingVideo`, `renderFrames` and `hasLayers` from Task 2, and the status `videos`/`layers_remaining` from Task 4.
- The DOM it produces is what the browser check reads:
  - `.h3ct-box .h3ct-stack-badge` with text `▤ N`.
  - `.h3ct-stripes > .h3ct-stripe` (5 px tall, 1 px gap), with `.on` spans where that video is on screen.
  - The Last marker caption `under 2b` when a layer closes the clip.

- [ ] **Step 1: Write the failing tests.**
  - `status line with layers`: one 90-frame clip with one layer reads `'1 clip · on screen 3.8 s · renders 7.5 s'`.
  - `status line without layers is unchanged`: `'1 clip · 3.8 s'`.
  - `badge and stripes`: two stripes, and stripe 2's `.on` span starts at 27/90 of the clip's width.
  - `Last caption names the closing video`.
  - `Render remaining counts videos`: with the status saying b has a take and b2 none, the button reads `'▶ Render 1 remaining'`.
- [ ] **Step 2: Run** `node --test tests/web/video_layers_track.test.mjs`. Expected: failures.
- [ ] **Step 3: Implement**, then run `node tools/module_versions.mjs --write`.
- [ ] **Step 4: Run** the file and `node tests/run.mjs`. Expected: pass.
- [ ] **Step 5: Commit** `feat(layers): show stacks on the Timeline`.

### Task 9: Expanded rows, swap handles and "+ Video"

**Files:**
- Modify: `web/h3c_timeline_editor.mjs` (new `renderStack(span)` called from `renderTrack` for the selected stacked clip, `swapStart(event, cut)`, the "+ Video" button)
- Test: `tests/web/video_layers_track.test.mjs`

**Interfaces:**
- `.h3ct-stack-rows > .h3ct-stack-row[data-video=<id>]`: the main row holds only `.h3ct-onscreen` bars and the caption "First and Last: marker row ↑". Each layer row holds `.h3ct-edge.first` and `.h3ct-edge.last` tiles, a heading (`"2b ✓ seed 5101"`, or `"2d not rendered"`) and its bars. A Shot guide on a layer is a green `.h3ct-shot-tick` on that layer's bar at its frame (figure 4).
- `.h3ct-swap[data-cut=<n>]` carries a chip with the text `"27 · fade 6"`. Dragging it calls `setSwap` with the frame snapped by `nearestBeat` within the editor's existing reach, then `commit()`.
- "+ Video" calls `addVideo`. When `continueAfterStack` returns a question, it asks through `confirm` and on Yes sets the follower's `cut = true` before adding. On No nothing changes. The button is disabled with title `'A clip holds at most 4 videos.'` at four, and with `'This clip is too short for another swap with this fade.'` when `addVideo` would return null.
- Only the selected stacked clip grows taller. Every other clip and the marker row keep their geometry.
- Clicking a layer row picks that video (Task 10's picker) and asks the Viewer to play it.

- [ ] **Step 1: Write the failing tests.**
  - `selected stack expands into one row per video`.
  - `layer rows carry their First and Last tiles`.
  - `a layer's Shot guide is a tick on its bar`.
  - `dragging a swap snaps to a beat`: a beat at frame 30 with the handle dropped at 29 gives `at == 30`.
  - `+ Video asks before turning a Continue into a Cut`: with `confirm` stubbed false nothing changes; with true the follower becomes a Cut and a layer is added.
  - `+ Video is disabled at four videos`.
- [ ] **Step 2: Run** them. Expected: failures.
- [ ] **Step 3: Implement**, then `node tools/module_versions.mjs --write`.
- [ ] **Step 4: Run** the file and the full suite. Expected: pass.
- [ ] **Step 5: Commit** `feat(layers): expanded stack rows and swap handles`.

### Task 10: Clip panel, pickers, Viewer and browser check

**Files:**
- Modify: `web/h3c_timeline_editor.mjs` (the video picker region, `video()` accessor, Prompt and Shots tabs, the First/Last pickers and `dropGuide`, Settings → videos list and switch controls, Delete and Move questions, the cue-across-swap warning), `web/h3c_frame_images.mjs` (guides for a layer target), `web/h3c_studio.mjs` (place the picker region, Viewer source), `web/h3c_timeline.js` (`render_layer` in `postRun`)
- Test: `tests/web/video_layers_track.test.mjs`, `tests/browser/video_layers.py`

**Interfaces:**
- `editor.video()` returns the picked video's object: the box for the main video, or the layer. Prompt, seed, first, last, previews, memory, memories and dialogue are read and written through it. Clip fields (frames, cut, new scene, exact, join, plate changes, cast, schedule) stay on `editor.box()`.
- The picker region is `regions().videoPicker`. It sits above the tabs and has one button per video (`2 · main`, `2b`, …) plus `+ Video` (figure 6). It is hidden for a clip with one video. Prompt, Shots and Takes edit the picked video (the Takes tab's layer support is slice 2, so it says so for a layer).
- Settings has three groups (figure 6):
  - **Videos in this clip:** label, First frame, Seed and Render state per video, with Remove on layers.
  - **Switch:** one row per cut, `2 → 2b at frame [27]` with a number input and the time in seconds, then Fade (0 to 12) and Sound (`'The video on screen'` or each video's label).
  - **Dialogue and joins:** the fixed notes from figure 6. "Clip N starts with a Cut: the clip after several videos can't continue yet." appears when there is a following clip.
- When `clampSwitch` returns false, Settings shows `'The swaps no longer fit this length; move them apart or shorten the fade.'` and the clip is marked as a problem.
- Generate on a picked layer queues `render_layer: <id>` through `host.queue(1, null, null, receipt, layer)`, which `postRun` turns into `{render_layer: id}`.
- Delete of a stacked clip asks `'Delete clip 2 and its 2 videos?'`. Move asks the Continue question when it would put a Continue clip after a stack.
- Warning in the clip's problems: `'A line crosses the swap at frame 27 while the sound follows the screen, so the voice switches mid-line. Choose one video’s sound for this clip.'` when a dialogue cue's span contains a swap and `sound === 'screen'`.
- Viewer: the clip take view plays the status item's `stack.file` when present. A picked layer plays its `videos[i].video.file` alone.

- [ ] **Step 1: Write the failing node tests.**
  - `picker edits the picked video's prompt`.
  - `First picker writes the layer's first`.
  - `Generate on a layer requests render_layer`: a stubbed `host.queue` receives the layer id.
  - `swap frame, fade and sound controls write the switch`.
  - `cue across a swap warns`.
  - `swaps that no longer fit are marked`.
  - `delete asks for a stack`.
- [ ] **Step 2: Run** them. Expected: failures.
- [ ] **Step 3: Implement**, then `node tools/module_versions.mjs --write`.
- [ ] **Step 4: Write `tests/browser/video_layers.py`.** Follow `tests/browser/read_only_timeline.py`, with mocked status responses.
  - It loads the shot 02 Timeline plus three plain clips, with a status where b2 has a take and b2v1 has a take and a stack file.
  - It checks the badge, the two stripes, the expanded rows after selecting clip 2, the swap chip text `27 · fade 6` and the status line.
  - It drags the swap to a beat and checks the Timeline text, adds and removes a video, and checks that Generate on 2b posts `render_layer`.
  - Screenshots at 1440 × 1000 and 390 × 844 go to `.tmp/video-layers-1440.png` and `.tmp/video-layers-390.png`, with no page errors.
- [ ] **Step 5: Run** `uv run --with playwright python tests/browser/video_layers.py`, the existing browser checks (`read_only_timeline`, `box_audio_windows`, `new_generation`, `saved_story_attachment`), and `node tests/run.mjs`. Expected: pass. Inspect both screenshots against figures 2 to 4 and the panel figure.
- [ ] **Step 6: Commit** `feat(layers): pick, edit and play each video`.

### Task 11: API contract, managed jobs and docs

**Files:**
- Modify: `h3_continuity/timeline_api/contracts.py` (box schema, `line["not"]`), `h3_continuity/timeline_api/planning.py` (`_units`), `h3_continuity/agent_api/coverage.json` if its documentation test lists box fields, `CHANGELOG.md` (Unreleased), `mkdocs.yml`
- Create: `docs/TIMELINE-VIDEO-LAYERS.md`
- Test: `tests/python/test_layers.py` (class `ApiTest`), and the existing API tests

**Interfaces:**
- The box schema declares `"layers": _array(layer, maxItems=3)` (layer = `_object` of the 9 fields, `("id",)` required, `extra=False`) and `"switch": _object({"cuts", "fade", "sound", "align"}, ("cuts", "fade", "sound"))`.
- `line["not"]` gains `{"required": ["render_layer"]}`.
- `planning._units` raises `ValueError("H3 Timeline API: this Timeline has clips with several videos, which managed jobs can't render yet. Render it from the Studio.")` when `parsed.layers` is non-empty.

- [ ] **Step 1: Write the failing tests.**
  - `test_schema_accepts_shot_02`.
  - `test_schema_refuses_render_layer`.
  - `test_schema_refuses_a_fifth_video`.
  - `test_managed_jobs_refuse_layers`.
- [ ] **Step 2: Run** them. Expected: failures.
- [ ] **Step 3: Implement**, and write the guide page.
  - It covers what a stack is and adding a video, the swap, fade and sound, what follows a stack, rendering order and "renders" time, and what slice 1 leaves out.
  - Add the page to `mkdocs.yml` and add the CHANGELOG Unreleased "Added" entry.
- [ ] **Step 4: Run the slice verification:**
  - `node tests/run.mjs`
  - `uv run --with playwright python tests/browser/video_layers.py`
  - `node tools/module_versions.mjs`
  - `uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/vl1-docs`
  - `git diff --check`

  Expected: all clean.
- [ ] **Step 5: Commit** `feat(layers): API declares videos; managed jobs refuse them; guide`.

## Out of this plan (spec "Out")

These are left out of this slice:

- explicit memory sources per video
- the Takes tab and Viewer Switch for layers
- takes as layers
- candidate generation and Prepare all still prompts for layers
- managed-job `layer:` units
- measured alignment and the nudge UI
- directional blur and export
- Continue after a stack
- Story writer support

The PR, merge, release and checkout updates need the user's go-ahead, as for VLG.
