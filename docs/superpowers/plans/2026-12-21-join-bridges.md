# Join Bridges Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement unified Join Bridges (`insert`, `flf2va`, and zero-time in-place `edit`) across the Python backend, shared FLF2VA media/audio/multi-track engine, Studio UI (reusing `CameraPickerModal` in movement-only mode), Managed API `/h3c/api/v1`, MCP tools, docs, and end-user skills.

**Architecture:** All three bridge modes live in `timeline.bridges[]` keyed uniquely by `before` box ID and save into the existing `manifest["bridges"]` bucket (`stem: bridge@<box_id>`), inheriting take history, checkpoints, and undo automatically. Both `flf2va` (Insert) and `edit` (Zero-Time In-Place Replace, Option 1 proven on RTX 5090) share a single `_render_flf2va_bridge()` engine using `MiniMaxH3ImageToVideo(first_frame, last_frame)` trimmed by `trim_start_frames = 1` on each end, differing only in endpoint anchors (`A[V_A - 1] -> B[0]` vs `A[V_A - left - 1] -> B[right]`), duration delta (`+frames` vs `0`), and `edit`'s optional 3-tier `keep_original` audio pinning.

**Tech Stack:** Python 3.12 (ComfyUI portable runtime + PyAV + PyTorch + unittest), Vanilla ES Modules (`web/*.mjs` + `node --test`), Pydantic v2 / FastMCP (`mcp_adapter/` via `uv`), MkDocs (`--strict`).

**Spec:** `docs/superpowers/specs/2026-12-21-join-bridges-design.md`

## Global Constraints

- **Timeline clock & H3 grids:** Strictly `FPS = 24` native clock (`AUDIO_TICKS_PER_SECOND = 40`, `GRID = 17`, `GRID_BASE = 5`, batch size `1`). Valid generated run length = `17k + 5` (`22..362`). Presets: `BRIDGE_FRAMES = (12, 29, 46)`, `FLF2VA_BRIDGE_PRESETS = (20, 37, 54, 71, 88)`, `EDIT_BRIDGE_PRESETS = (20, 37, 54, 71, 88, 105)` (`17k + 3`), integer `frames` / `left + right` in `10..120`.
- **Media & aspect-ratio framing:** Pure PyAV (`av`) only (zero `ffmpeg` subprocesses). Stretch decoded endpoints to exact `(width, height)` via `media._frame_to_rgb(..., width, height, color_mod)` (`crop="disabled"`), matching `imported_videos._decode_clip_frames`, `_resolve_bridge_edge`, `media.build_full_video`, and `track_output._track_frames`.
- **Zero new nodes or HTTP routes:** Do not modify `h3_continuity/extension.py` or add HTTP routes; `h3_continuity/agent_api/coverage.json["nodes"]` and `["routes"]` stay unchanged and pass `test_mcp_coverage_guardrail.py`.
- **CFG=1 prompt safety:** Zero tokens matching `h3_prompt_validate.lint_screen_fx` (16 banned tokens) in any compiled `seam_mode` cue or drafted bridge prompt. Never emit `<Video 1>` or raw `@mentions` on FLF2VA/`edit` bridges.
- **Branch & asset stacking:** Stacked on `feat/visual-camera-picker` (`8290b98`). Reuse `web/h3c_camera_catalog.mjs`, `web/h3c_camera_picker.mjs`, `web/assets/camera-moves/*.gif`, and `h3_continuity/camera_catalog.py` directly without duplication.
- **Frontend modules:** Vanilla ES modules only (no bundler). Run `node tools/module_versions.mjs --write` after editing `web/*.mjs`.
- **MCP adapter isolation & parity:** Never import ComfyUI, `torch`, `av`, or `folder_paths` inside `mcp_adapter/`. Every new `Literal` enum and operation MUST be documented in `docs/MCP.md`, `guide/automation/mcp.md`, `guide/continuity/joins-and-bridges.md`, and `skills/h3-continuity-joins/SKILL.md`.
- **Windows verification runtime:** Host Python tests run via `C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe` with `COMFY_ROOT=C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI` (or `node tests/run.mjs`).

## Review Focus

1. **Trimmed + imported/stacked clip `edit` boundary anchor & `audio_parts` alignment:** When Clip A has `trim_in`/`trim_out` and Clip B is a trimmed mismatched-aspect imported clip, `edit` must extract `A[trim_in + V_A - left - 1]` and `B[trim_in + right]` via `media._frame_to_rgb(..., crop="disabled")` and `nodes.audio_parts()` must slice `[trim_in + V_A - left, trim_in + V_A)` + `[trim_in, trim_in + right)` instead of raw `played_frames - left` / `0`. *(Pinned in Task 2: `test_trimmed_imported_edit_boundary_and_audio_parts`.)*
2. **`loop_to_start: true` on the final clip with a zero-time `edit` bridge:** Because `loop_trim=True` drops 1 wrap frame from the tail of the final clip, `V_B - right == 1` would leave zero frames after wrap trim and anchor `B[right]` on the dropped frame; validation must require `V_B - right >= 2` and `ordered_parts(..., loop_trim=True)` must keep `delta_frames == 0` minus the 1 wrap frame. *(Pinned in Task 1: `test_loop_to_start_last_clip_edit_requires_two_surviving_frames`; Task 2: `test_ordered_parts_edit_with_loop_trim`.)*
3. **Adjacent `edit` bridges + `bypass: true` sibling decoupling & Managed API finalize:** Two `edit` bridges sharing Clip B must enforce `V_B - right_1 - left_2 >= 1`, yet toggling `bypass: true` on Bridge 2 must NOT change Bridge 1's `layout`/`key`/`input_sha256`, and Managed API `plan` + `artifacts.finalize()` must emit `action="bypassed"` for Bridge 2 with zero `409 native_media_stale` and zero `422 media_invalid` on `full_video`'s `output_frames`. *(Pinned in Task 1: `test_adjacent_edit_bypass_decoupling_and_managed_finalize`.)*
4. **Empty user prompt with visual `camera` + `seam_mode` auto-compilation & zero `lint_screen_fx` hits:** Leaving `bridge.prompt == ""` when `camera` and/or non-`"auto"` `seam_mode` is set must pass `bridges.problem()`, emit the exact FL2VA alignment header (`Picture 1 (from Shot 1) aligns with the 0.00-second mark ... Picture 2 (from Shot 1) aligns with the {(N+2)/24:.2f}-second mark`) + camera move + seam cue with zero `lint_screen_fx` warnings, and never emit `<Video 1>` or `@mentions`. *(Pinned in Task 1: `test_auto_compiled_bridge_prompt_header_and_zero_lint_warnings`.)*
5. **Multi-track `edit` bridge in `TrackEditor` + `track_output.edit_list()` (`keep_original` vs `regenerate`) & Studio scrubbing:** On a multi-track timeline (`tracks: [...]`), `TrackEditor` must draw `.h3ct-replace-region` and `.h3ct-bridge-mark` in `All video lanes` and expanded video rows, `Studio.timelineFrameOf()` must scrub across `[start - left, start + right)` when previewing an `edit` bridge take, and `track_output.edit_list()` must splice video to `bridge:<id>` with `delta_frames == 0` while keeping `sound = top["id"]` under `keep_original` vs `sound = "bridge:<id>"` under `regenerate` (honoring `trim_start_frames = 1`). *(Pinned in Task 2: `test_track_output_edit_list_keep_original_vs_regenerate`; Task 3: `edit bridge renders markers in TrackEditor and scrubs across [start - left, start + right)`.)*

## File Ownership Map (Swarm-Safe — Zero Overlap Across Tasks 1–5)

| Task | Owned Files | Can Run In Parallel With |
| --- | --- | --- |
| Task 1 | `h3_continuity/{timeline,bridges,dialogue,timeline_prepare}.py`, `h3_continuity/timeline_api/{contracts,planning,artifacts,service}.py`, `tests/python/test_join_bridges_schema.py` | Task 3, Task 4 (once Interfaces below are locked) |
| Task 2 | `h3_continuity/{timeline_node,nodes,media,tracks,track_output,story_writer,routes}.py`, `tests/python/test_join_bridges_engine.py` | After Task 1 (consumes Task 1 exports) |
| Task 3 | `web/h3c_{timeline_model,tracks,camera_picker,bridges,timeline_editor,track_editor,studio}.mjs`, `web/h3c_timeline.js`, `tests/web/{camera_picker,join_bridges}.test.mjs`, `tests/js/join_bridges_model.test.mjs` | Task 1, Task 2, Task 4 |
| Task 4 | `mcp_adapter/src/h3c_mcp/{jobs.py,tools/{timeline,story}.py}`, `mcp_adapter/tests/test_{timeline_edit,native_jobs,domain_tools}.py`, `docs/MCP.md`, `guide/automation/mcp.md`, `guide/continuity/joins-and-bridges.md`, `skills/h3-continuity-joins/SKILL.md` | Task 1, Task 2, Task 3 |
| Task 5 | `docs/roadmap-discipline/phases/2026-12-21-join-bridges.md`, `docs/roadmap-discipline/features.md` + full verification & optional RTX 5090 smoke check | After Tasks 1–4 merge cleanly |

---

### Task 1: Backend Schema, Validation, Prompt Compiler & Managed API Contract

**Files:**
- Modify: `h3_continuity/timeline.py:36-48,522-531,769-831`
- Modify: `h3_continuity/bridges.py:1-557`
- Modify: `h3_continuity/dialogue.py:325-355`
- Modify: `h3_continuity/timeline_prepare.py:51-66`
- Modify: `h3_continuity/timeline_api/contracts.py:162-171,227-232`
- Modify: `h3_continuity/timeline_api/planning.py:14-35,185-295`
- Modify: `h3_continuity/timeline_api/artifacts.py:144-200`
- Modify: `h3_continuity/timeline_api/service.py:110-124`
- Create: `tests/python/test_join_bridges_schema.py`

**Interfaces:**
- Consumes: `h3_continuity.camera_catalog.load_camera_catalog()`, `h3_continuity.h3_prompt_validate.lint_screen_fx()`, `h3_continuity.audio_tracks.marked()`, `h3_continuity.audio_windows.resolve()`.
- Produces:
  - `timeline.JOIN_BRIDGES_FEATURE = "join-bridges-1"` (added to `timeline.REQUIRES`)
  - `timeline.FLF2VA_BRIDGE_PRESETS = (20, 37, 54, 71, 88)`, `timeline.EDIT_BRIDGE_PRESETS = (20, 37, 54, 71, 88, 105)`, `timeline.BRIDGE_MIN_FRAMES = 10`, `timeline.BRIDGE_MAX_FRAMES = 120`
  - `timeline.BRIDGE_MODES = ("insert", "flf2va", "edit", "replace")`, `timeline.BRIDGE_SEAM_MODES = ("auto", "motion_blur", "rack_focus", "foreground_pass")`, `timeline.BRIDGE_AUDIO_MODES = ("keep_original", "regenerate")`
  - `parsed.bridges` contains all active non-`"replace"` bridges (`insert`, `flf2va`, `edit`), each normalized with `"mode"`, `"bypass"` (bool), optional `"camera"`, `"seam_mode"` (`flf2va`/`edit`), `"audio_mode"` (`edit`), `"frames"` (`insert`/`flf2va`) or `"left"`/`"right"` (`edit`)
  - `bridges.flf2va_generated_frames(target_frames: int) -> int`: `max(MIN_FRESH_FRAMES, GRID * math.ceil(max(0, target_frames + 2 - 5) / GRID) + 5)`
  - `bridges.compile_bridge_prompt(timeline, bridge) -> str` (exact FL2VA alignment header + camera clause + CFG=1-safe `seam_mode` cue; legacy byte-identical output for `insert` without `camera`)
  - `bridges.edge_digest(folder, timeline, index, entry, side, manifest, *, window=EDGE_WINDOW) -> str`
  - `bridges.pinned_audio_digest(timeline, bridge, manifest=None, *, pin_target_audio=False) -> str | None`
  - `bridges.dialogue_warnings(timeline, bridge) -> list[dict]` (`[{"kind": "dialogue_keep_original" | "dialogue_regenerate", "message": str}]`)
  - `bridges.adjacent_edit_margins(timeline, clip_index) -> tuple[int, int]` (`(left_taken, right_taken)` from active non-bypassed `edit` bridges touching clip `clip_index`)
  - `bridges.plan(timeline, bridge, context, carry_audio, width, height, before, after, *, audio_context_frames=0) -> rules.BoxPlan` (supports `insert`, `flf2va`, `edit`; sets `slots.mode = "flf2va"`, `carried = 0`, `frames = N + 2`, `generated = flf2va_generated_frames(N)` for `flf2va`/`edit`)
  - `bridges.record(..., trim_start_frames=0, pinned_audio_digest=None) -> dict` (persists `"mode"`, `"trim_start_frames"`, `"left"`/`"right"`, `"audio_mode"`, optional `"pinned_audio_digest"`, `"played": N`)
  - `bridges.spliced(folder, manifest, keys, *, timeline=None) -> list[dict]` (skips `bypass: true` bridges and filters stale `pinned_audio_digest`)
  - Managed API v1: `contracts.py` `selection` supports `{"kind": "bridges", "ids": [...], "rerender": bool}`; `planning.py` emits `action="bypassed"` for bypassed bridges, `overlay=True, delta_frames=0` in `splice_ranges` for active `edit` bridges; `artifacts.py` excludes `delta_frames == 0` units from `full_video`'s `output_frames`.

- [ ] **Step 1: Write failing unit tests for bridge parsing, grids, validation, prompt compilation, `edge_digest`, `lock_conflicts`, and Managed API contracts**

Create `tests/python/test_join_bridges_schema.py` covering:
- `test_parse_flf2va_and_edit_bridges_and_requires`: parses `insert` (backward-compatible without `"join-bridges-1"`), `flf2va` (`frames: 37`, `camera`, `seam_mode`), `edit` (`left: 18, right: 19`, `audio_mode: "keep_original"`, `bypass: False`), legacy `replace` (still routed to `parsed.replacements`); rejects `frames` on `edit`, `left`/`right` on `flf2va`, `seam_mode` on `insert`, `left < 1`, `left + right < 10`, `left + right > 120`, unknown `camera` keys, and unknown `movement_id`.
- `test_auto_compiled_bridge_prompt_header_and_zero_lint_warnings` *(Review Focus #4)*: verifies empty `bridge["prompt"] == ""` with `camera` + every `seam_mode` (`auto`, `motion_blur`, `rack_focus`, `foreground_pass`) passes `bridges.problem()`, emits `"How the reference pictures align with the target video — Picture 1 (from Shot 1) aligns with the 0.00-second mark of the target video; Picture 2 (from Shot 1) aligns with the 1.62-second mark of the target video."` for `N = 37` (`f"{(37 + 2) / 24:.2f}" == "1.62"`), produces zero `lint_screen_fx()` warnings, and never contains `<Video 1>` or `@image`/`@video`.
- `test_insert_layout_backward_compatibility`: `bridges.layout()` for legacy `mode="insert"` without `camera` equals exact legacy digest of `{"prompt", "frames", "seed"}`.
- `test_loop_to_start_last_clip_edit_requires_two_surviving_frames` *(Review Focus #2)*: on a 2-clip timeline with `loop_to_start: true` on clip 2 (`V_B = 20`), `edit` with `right = 19` (`V_B - right == 1`) returns a non-empty `bridges.problem()` error, while `right = 18` (`V_B - right == 2`) passes.
- `test_cross_bridge_non_overlap_and_insert_carry_cap`: verifies `edit`+`edit` requires `V_B - right_1 - left_2 >= 1`, `edit`+`insert` requires `V_B - right_1 >= 5` and caps `insert` carried frames `C` via `bridges.ends()`, and `edit`+`flf2va` requires `V_B - right_1 >= 1`.
- `test_lock_conflicts_and_dialogue_warnings`: locked `in_full_video` audio clip blocks active `insert` and `flf2va` (not bypassed), allows `edit` with zero `lock_conflicts`, and emits amber `dialogue_warnings()` when an `on_screen`/`unknown` dialogue cue overlaps `[join - left, join + right)`.
- `test_edge_digest_windows_and_pinned_audio_isolation`: `flf2va` uses `window=1` (interior patch does not change digest), `edit` uses `window=max(EDGE_WINDOW, left + 1)` / `max(EDGE_WINDOW, right + 1)` (patch touching `A[V_A - left - 1]` changes digest); `pinned_audio_digest()` is `None` for non-locked BGM and non-`None` ONLY when `pin_target_audio=True` or a `locked: true, in_full_video: true` track overlaps `[cut - left, cut + right)`.
- `test_adjacent_edit_bypass_decoupling_and_managed_finalize` *(Review Focus #3)*: two `edit` bridges sharing Clip B (`edit_1`, `edit_2`): toggling `bypass: True` on `edit_2` leaves `edit_1`'s `bridges.layout()`, `bridges.key()`, and Managed API `input_sha256` identical; `planning.plan()` emits `action="bypassed"` for `edit_2` (excluded from `media_units` and `splice_ranges`), `overlay=True, delta_frames=0` for `edit_1`, `total_frames == sum(box frames)`, `selection={"kind": "bridges", "ids": [box2_id], "rerender": True}` validates and forces `"bridge:" + box2_id`, and `artifacts.finalize()` computes `full_video`'s `output_frames` excluding `delta_frames == 0` `edit` units without `409` or `422`.

- [ ] **Step 2: Run failing tests to verify they fail**

Run:
```sh
COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI" "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest discover -s tests/python -t . -p test_join_bridges_schema.py -v
```
Expected: FAIL (missing constants/fields/functions).

- [ ] **Step 3: Implement schema & validation in `h3_continuity/timeline.py` and `h3_continuity/dialogue.py`**

- In `h3_continuity/timeline.py`:
  - Add constants `JOIN_BRIDGES_FEATURE = "join-bridges-1"`, `FLF2VA_BRIDGE_PRESETS = (20, 37, 54, 71, 88)`, `EDIT_BRIDGE_PRESETS = (20, 37, 54, 71, 88, 105)`, `BRIDGE_MIN_FRAMES = 10`, `BRIDGE_MAX_FRAMES = 120`, `BRIDGE_MODES`, `BRIDGE_SEAM_MODES`, `BRIDGE_AUDIO_MODES`, and add `JOIN_BRIDGES_FEATURE` to `REQUIRES`.
  - Add `_bridge_camera(raw_cam, index)` validating allowed keys (`movement_id`, `variant_id`, `movement`, `direction`, `speed`, `amplitude`), resolving `movement_id`/`variant_id` against `camera_catalog.load_camera_catalog()["movements"]`, requiring non-empty `movement` once resolved, and checking `speed in ("", "slow", "normal", "fast")` and `amplitude in ("", "small", "normal", "large")`.
  - Extend `_bridges(raw, parsed)` (`timeline.py:769-831`) for `"insert"`, `"flf2va"`, `"edit"`, and legacy `"replace"` per spec §5.1–§5.4; route `mode != "replace"` to `parsed.bridges` and `mode == "replace"` to `parsed.replacements`.
- In `h3_continuity/dialogue.py:329-355`:
  - Skip bridges where `bridge.get("mode") in ("edit", "replace")` or `bridge.get("bypass") is True`; update conflict advice string to `"switch this bridge to In-Place Replace (0s) to keep recordings in sync, bypass it, or remove the bridge"`.

- [ ] **Step 4: Implement prompt compiler, validation, `edge_digest`, `pinned_audio_digest`, and `plan`/`record`/`spliced` in `h3_continuity/bridges.py`**

- Add `flf2va_generated_frames(target_frames)`, `compile_bridge_prompt(timeline, bridge)`, `adjacent_edit_margins(timeline, clip_index)`, `dialogue_warnings(timeline, bridge)`, and `pinned_audio_digest(timeline, bridge, manifest=None, *, pin_target_audio=False)`.
- Update `bridges.problem()` with per-mode minimums (`insert >= 5`, `flf2va >= 1`, `edit`: `V_A - left >= 1`, `V_B - right >= 1` or `>= 2` when `loop_to_start` on final clip), cross-bridge non-overlap (`edit`+`edit`, `edit`+`insert`, `edit`+`flf2va`), bypass guard, and auto-compiled prompt acceptance.
- Update `bridges.ends()` / `bridges.plan()` to cap `insert` carry/freeze against adjacent active `edit` bridges and construct FLF2VA `BoxPlan` (`slots=Slots("flf2va", [], [], "", "", {})`, `fresh=True`, `carried=0`, `frames=N+2`, `generated=flf2va_generated_frames(N)`) for both `flf2va` and `edit`.
- Update `bridges.layout()` (preserving exact legacy hash for plain `insert`), `bridges.edge_digest(..., window=EDGE_WINDOW)`, `bridges.key()`, `bridges.record()`, `bridges.reason()`, `bridges.spliced()` (filtering `bypass: true`), and `bridges.status()` (exposing `mode`, `bypass`, `left`/`right`, `audio_mode`, `dialogue_warnings`).

- [ ] **Step 5: Implement Managed API v1 & `timeline_prepare.py` updates**

- `h3_continuity/timeline_prepare.py:58`: add `bridge_modes=["insert", "flf2va", "edit"]`, `flf2va_bridge_presets=list(rules.FLF2VA_BRIDGE_PRESETS)`, `edit_bridge_presets=list(rules.EDIT_BRIDGE_PRESETS)` to `instructions()["limits"]`.
- `h3_continuity/timeline_api/contracts.py:162-171,227-232`: update `bridge` `oneOf` (`insertion`, `flf2va`, `edit`, `replacing`) and add `{"kind": {"const": "bridges"}, "ids": ..., "rerender": BOOL}` to `selection` `oneOf`.
- `h3_continuity/timeline_api/service.py:119-122`: advertise `bridge_modes`, `flf2va_bridge_presets`, `edit_bridge_presets` in `capabilities()["limits"]`.
- `h3_continuity/timeline_api/planning.py:14-35,185-295`: update `_units()`, `media_units()` (exclude `replacement` and `bypassed`), `splice_ranges()` (skip bypassed; emit `overlay: True, delta_frames: 0` for `edit` without advancing `offset`), and `plan()` (`selection.kind == "bridges"`, `action = "bypassed"` for bypassed bridges unless explicitly forced).
- `h3_continuity/timeline_api/artifacts.py:190-198`: filter `unit_counts` to `unit.get("delta_frames", unit["frames"]) > 0` so `full_video`'s `output_frames` matches zero-time `edit` exports.

- [ ] **Step 6: Run Task 1 tests and verify existing bridge/API tests stay green**

Run:
```sh
COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI" "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest discover -s tests/python -t . -p test_join_bridges_schema.py -v && COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI" "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest discover -s tests/python -t . -p test_bridges_and_batching.py -v
```
Expected: All tests PASS.

- [ ] **Step 7: Commit Task 1**

```sh
git add h3_continuity/timeline.py h3_continuity/bridges.py h3_continuity/dialogue.py h3_continuity/timeline_prepare.py h3_continuity/timeline_api/contracts.py h3_continuity/timeline_api/planning.py h3_continuity/timeline_api/artifacts.py h3_continuity/timeline_api/service.py tests/python/test_join_bridges_schema.py
git commit -m "feat(bridges): add unified flf2va/edit schema, prompt compiler, and managed API v1 contract"
```

---

### Task 2: Shared FLF2VA Execution Engine, Save/Audio/Multi-Track Splicing & Bridge Draft

**Files:**
- Modify: `h3_continuity/nodes.py:708-758,1503-1675,1900-1930`
- Modify: `h3_continuity/media.py:254-306`
- Modify: `h3_continuity/tracks.py:30-46`
- Modify: `h3_continuity/track_output.py:33-95` (plus bridge waveform audio slicing)
- Modify: `h3_continuity/timeline_node.py:130-155,2507-2520,3548-3606` (plus new FLF2VA bridge helpers)
- Modify: `h3_continuity/story_writer.py:5034-5207`
- Modify: `h3_continuity/routes.py:892-928`
- Create: `tests/python/test_join_bridges_engine.py`

**Interfaces:**
- Consumes: Task 1's `timeline.FLF2VA_BRIDGE_PRESETS`, `timeline.EDIT_BRIDGE_PRESETS`, `bridges.compile_bridge_prompt`, `bridges.flf2va_generated_frames`, `bridges.pinned_audio_digest`, `bridges.plan`, `bridges.record`, `bridges.spliced`.
- Produces:
  - `nodes._write_video(...)` & `nodes.save_bridge(...)` honoring `entry["trim_start_frames"]` (`front = context_frames + trim_start_frames`) for video frames, `_first.png`/`_last.png`, and `segment_audio` at 24/48/72 fps
  - `media.assemble_entry_audio(...)` offsetting waveform local start by `context_frames + trim_start_frames`
  - `nodes.ordered_parts(manifest, spliced=(), replaced=(), *, timeline=None, loop_trim=False)` partitioning active `spliced` bridges into inserting (`insert`/`flf2va`, `inserted=True`) and zero-time `edit` (`inserted=False`, trimming `before` by `left` and `after` by `right`)
  - `nodes.audio_parts(manifest, ordered, *, timeline=None)` computing trimmed/stacked visible offsets for both `mode == "edit"` and legacy `candidate`
  - `nodes._generated_audio(folder, parts, *, loop_wrap=False, timeline=None)` expanding `edit` + `keep_original` into lossless `(before_tail, after_head)` sub-spans with 20 ms raised-cosine crossfade, and using `break_seam=True` + `trim_start_frames=1` for `flf2va` and `edit` + `regenerate`
  - `tracks.output_spans(data)` filtering inserting bridges to `mode in ("insert", "flf2va") and not bypass`
  - `track_output.edit_list(parsed, manifest, available=None, *, loop_trim=False)` splicing rendered active `edit` bridges over `[cut - left, cut + right)` (`sound = top["id"]` when `keep_original`, `"bridge:<id>"` when `regenerate`) and honoring `trim_start_frames` in multi-track waveform slicing
  - `timeline_node._extract_visible_frame_srgb(folder, parsed, manifest, clip_index, visible_frame_index, width, height) -> torch.Tensor` (`[1, H, W, 3]` float32 sRGB, stretched via `media._frame_to_rgb(..., crop="disabled")`)
  - `timeline_node._resolve_edit_audio_pin(folder, parsed, manifest, bridge, before_idx, after_idx, generated_frames, audios, *, pin_target_audio=False) -> tuple[dict | None, str | None]` (`({"waveform", "sample_rate"}, pinned_audio_digest)`)
  - `timeline_node._render_flf2va_bridge(...)` shared by `mode == "flf2va"` and `mode == "edit"` inside `H3C_Timeline.bridge()`
  - `POST /h3c/story/bridge-draft` & `story_writer.draft_bridge_prompt(..., bridge_mode=None, left_frames=None, right_frames=None, camera=None, seam_mode=None, audio_mode=None)`

- [ ] **Step 1: Write failing unit tests for FLF2VA 1f trim, audio sync, `edit` boundary extraction, `audio_parts` trim fix, `ordered_parts`, `track_output`, `pin_target_audio` 3-tier precedence, and `bridge-draft`**

Create `tests/python/test_join_bridges_engine.py` (using synthetic PyAV MP4s + mocked VAE/conditioning, zero GPU required) covering:
- `test_write_video_and_assemble_audio_trim_start_frames_24_48_72fps`: saves a 39f FLF2VA run (`context_frames=0, trim_start_frames=1, played=37`) at 24, 48, and 72 fps; asserts written MP4 frame count == `37 * fps / 24`, first/last frame pixels match frame `1` and frame `37` (NOT `0` or `38`), and `assemble_entry_audio` slices `[sample_at_frame(1, sr) : sample_at_frame(38, sr)]`.
- `test_trimmed_imported_edit_boundary_and_audio_parts` *(Review Focus #1)*: Clip A has `trim_in=6, trim_out=56` (`V_A=50`, 50 frames with unique color/value ramps per frame); Clip B is an imported non-16:9 30fps MP4 with `trim_in=4, trim_out=44` (`V_B=40`); `edit` has `left=18, right=19`. Asserts `_extract_visible_frame_srgb` returns exact stretched `(width, height)` frame `A[6 + 50 - 18 - 1]` and `B[4 + 19]` (`crop="disabled"`), and `nodes.audio_parts(manifest, ordered, timeline=parsed)` reports exact box ownership `(before_box, first=6 + 50 - 18, frames=18)` and `(after_box, first=4, frames=19)`.
- `test_ordered_parts_edit_with_loop_trim` *(Review Focus #2)*: verifies `ordered_parts()` with an active `edit` bridge (`left=18, right=19`) before a `loop_to_start: true` last clip yields total frames `V_A + V_B - 1` (`delta_frames == 0` minus 1 loop wrap frame), and toggling `bypass: true` restores untouched `A | B` with zero re-render.
- `test_generated_audio_keep_original_vs_regenerate`: verifies `edit` + `keep_original` preserves lossless `before` tail + `after` head samples (distinct from bridge's synthetic tone) with smooth 20 ms crossfade at the cut, while `edit` + `regenerate` uses the bridge's waveform trimmed by `trim_start_frames=1` with `break_seam=True`.
- `test_track_output_edit_list_keep_original_vs_regenerate` *(Review Focus #5)*: multi-track timeline (`video1` with clips A, B + `edit` bridge; `video2` cutaway elsewhere); asserts `tracks.output_spans()` adds `0` frames for `edit` and bypassed `flf2va`, `track_output.edit_list()` replaces `[cut - left, cut + right)` video with `bridge:<B.id>` at exact `first=0..N-1`, keeps `sound=A.id`/`B.id` under `keep_original`, switches `sound="bridge:<B.id>"` under `regenerate`, and slices waveform starting at `trim_start_frames=1`.
- `test_resolve_edit_audio_pin_three_tier_precedence`: verifies Priority 1 (`pin_target_audio=True` lane) > Priority 2 (`locked: true, in_full_video: true` track) > Priority 3 (spliced `A`/`B` clip waveforms aligned to `[cut - left - 1, +G)`), and that non-locked BGM falls through to Priority 3 with `pinned_audio_digest is None`.
- `test_render_flf2va_bridge_dispatch_insert_flf2va_edit`: invokes `H3C_Timeline.bridge()` with mocked `conditioning.encode` and `latents.pin_target_audio` for `flf2va` and `edit`, verifying exact `first`/`last` endpoint tensors, `plan.frames == N + 2`, `plan.generated == G`, `segment.timeline["played"] == N`, `segment.timeline["trim_start_frames"] == 1`, and `pin_target_audio` called ONLY for `edit` + `keep_original`.
- `test_story_bridge_draft_mode_and_camera_params`: calls `story_writer.draft_bridge_prompt()` / route handler with `bridge_mode="edit"`, `left_frames=18`, `right_frames=19`, `camera={...}`, `seam_mode="motion_blur"`, `audio_mode="keep_original"`, asserting keyframes come from `A[V_A - left - 1]` and `B[right]` and prompt instructions forbid `<Video 1>` and `lint_screen_fx` tokens.

- [ ] **Step 2: Run failing tests to verify they fail**

Run:
```sh
COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI" "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest discover -s tests/python -t . -p test_join_bridges_engine.py -v
```
Expected: FAIL.

- [ ] **Step 3: Implement `trim_start_frames`, unified `ordered_parts`, `audio_parts` trim fix, and `_generated_audio` in `nodes.py` and `media.py`**

- `h3_continuity/nodes.py`:
  - `save_bridge()` (`:727-736`): persist `entry["trim_start_frames"] = trim_start` when `> 0`.
  - `_write_video()` (`:1508-1560`): compute `front = context + int(entry.get("trim_start_frames") or 0)`; trim front video & audio by `front`; save `new_images[0]` and `new_images[-1]` as `_first.png`/`_last.png`.
  - `ordered_parts()` (`:1586-1637`): split `spliced` into inserting (`mode in ("insert", "flf2va")`) and editing (`mode == "edit"`, merged into `cuts` & `candidates` with `inserted=False`).
  - `audio_parts()` (`:1640-1662`): accept optional `timeline=None`; compute trimmed/stacked `before_cut_first` and `after_base` for both `mode == "edit"` and legacy `candidate`; thread `timeline` at `_plan_full_video()` (`nodes.py:1909-1922`) and `ordered_parts(..., timeline=parsed)` at `timeline_node.py:136,146` so raw trimmed clips never fall back to `played_frames - left` / `0`.
  - `_generated_audio()` (`:1665-1674`): expand `edit` + `audio_mode == "keep_original"` into `(before_tail, after_head)` original audio slices; set `break_seam=True` on `edit` + `regenerate` and `flf2va`.
- `h3_continuity/media.py:271-287`: include `int(entry.get("trim_start_frames") or 0)` in `front` inside `assemble_entry_audio()`.

- [ ] **Step 4: Implement multi-track splicing in `h3_continuity/tracks.py` and `h3_continuity/track_output.py`**

- `h3_continuity/tracks.py:30-45`: in `output_spans()`, filter bridges to `b.get("mode", "insert") in ("insert", "flf2va") and not b.get("bypass")`.
- `h3_continuity/track_output.py:33-95` and waveform loader: map active rendered non-bypassed `edit` bridges onto `[cut - left, cut + right)` per owning track inside `edit_list()`, swapping video source to `bridge:<id>` and selecting `sound` according to `audio_mode` (`keep_original` -> `top["id"]`, `regenerate` -> `"bridge:<id>"`); add `int(entry.get("trim_start_frames") or 0)` when slicing bridge waveforms.

- [ ] **Step 5: Implement shared FLF2VA engine in `h3_continuity/timeline_node.py` and extend `story_writer.py` + `routes.py`**

- `h3_continuity/timeline_node.py`:
  - Add `_extract_visible_frame_srgb()` (resolving via `stacks.ensure_clip_stack` when edited/stacked else `bridges._resolve_side`, decoding with PyAV `media._picks`, stretching to `(width, height)` via `media._frame_to_rgb(..., crop="disabled")`).
  - Add `_resolve_edit_audio_pin()` implementing the 3-tier precedence (`pin_target_audio` lane -> overlapping `locked: true, in_full_video: true` track(s) -> spliced `A`/`B` clip waveforms aligned to `[cut - left - 1, +G)`).
  - Add `_render_flf2va_bridge()` and dispatch `mode in ("flf2va", "edit")` inside `H3C_Timeline.bridge()` (`:3548-3606`), keeping `mode == "insert"` untouched except for adjacent-`edit` carry capping from Task 1. Pass `audios` and `pin_target_audio` into `cls.bridge()` at `:2518`.
- `h3_continuity/story_writer.py:5034-5207` & `h3_continuity/routes.py:892-928`:
  - Accept and validate optional `bridge_mode`, `left_frames`, `right_frames`, `camera`, `seam_mode`, `audio_mode` in `story_bridge_draft()` and `draft_bridge_prompt()`.
  - Extract boundary keyframes around `A[V_A - left - 1]` and `B[right]` for `edit`, and `A[V_A - 1]` / `B[0]` for `flf2va`; build mode-specific FL2VA system/user prompts forbidding `<Video 1>`, `@mentions`, and `lint_screen_fx` tokens.

- [ ] **Step 6: Run Task 2 + Task 1 Python tests**

Run:
```sh
COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI" "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest discover -s tests/python -t . -p "test_join_bridges_*.py" -v
```
Expected: All tests PASS.

- [ ] **Step 7: Commit Task 2**

```sh
git add h3_continuity/nodes.py h3_continuity/media.py h3_continuity/tracks.py h3_continuity/track_output.py h3_continuity/timeline_node.py h3_continuity/story_writer.py h3_continuity/routes.py tests/python/test_join_bridges_engine.py
git commit -m "feat(bridges): add shared FLF2VA engine, trim_start_frames audio sync, and multi-track edit splicing"
```

---

### Task 3: Studio Frontend — Movement-Only Camera Picker, `BridgePanel`, Legacy & Multi-Track Timeline UI & Scrubbing

**Files:**
- Modify: `web/h3c_timeline_model.mjs:18-26,1075-1205` (plus serializer `requires` emit)
- Modify: `web/h3c_tracks.mjs:211-225`
- Modify: `web/h3c_camera_picker.mjs:333-425` (and render/apply methods)
- Modify: `web/h3c_bridges.mjs:194-643`
- Modify: `web/h3c_timeline.js:1620-1636`
- Modify: `web/h3c_timeline_editor.mjs:2257-2295,2808-2919,4053-4086`
- Modify: `web/h3c_track_editor.mjs:275-359`
- Modify: `web/h3c_studio.mjs:4132-4150`
- Modify: `tests/web/camera_picker.test.mjs`
- Create: `tests/js/join_bridges_model.test.mjs`
- Create: `tests/web/join_bridges.test.mjs`

**Interfaces:**
- Consumes: `web/h3c_camera_catalog.mjs` (`movements`, `movementTabs`, `quickMovementIds`), server `POST /h3c/story/bridge-draft` extended payload (`bridge_mode`, `left_frames`, `right_frames`, `camera`, `seam_mode`, `audio_mode`), bridge status fields (`mode`, `bypass`, `left`, `right`, `audio_mode`, `dialogue_warnings`, `plays`).
- Produces:
  - `model.JOIN_BRIDGES_FEATURE = 'join-bridges-1'`, `model.FLF2VA_BRIDGE_PRESETS = [20, 37, 54, 71, 88]`, `model.EDIT_BRIDGE_PRESETS = [20, 37, 54, 71, 88, 105]`, `model.BRIDGE_SEAM_MODES = ['auto', 'motion_blur', 'rack_focus', 'foreground_pass']`, `model.BRIDGE_AUDIO_MODES = ['keep_original', 'regenerate']`
  - `model.isEditBridge(bridge)`, `model.isFlf2vaBridge(bridge)`, `model.isZeroTimeBridge(bridge)`, `model.insertBridge(state, index, mode, opts?)`, `model.setBridgeMode(state, index, mode)`, `model.setEditCoverage(bridge, totalFrames, leftFrames)`, `model.insertedFrames(state)` (ignores `edit`, legacy `replace`, and `bypass: true`)
  - `CameraPickerModal` options: `{ modes = ['framing', 'movement'], showRigPosition = true, title, subtitle, applyLabel, quickMovementIds, onApply(patch, selection), onClear, onClose }` and `open({ ..., initialSelection })`
  - `BridgePanel` unified 3-mode UI (`insert`, `flf2va`, `edit`) + movement-only camera picker + seam cues + audio toggle + bypass toggle + read-only legacy `replace` migration banner
  - `TrackEditor` `.h3ct-replace-region` and `.h3ct-bridge-mark` markers in both `All video lanes` and expanded video track rows
  - `Studio.timelineFrameOf(video)` returning `(start - bridge.left) + time * FPS` for `view === 'bridge'` when `bridge.mode === 'edit'`

- [ ] **Step 1: Write failing JS/Web tests for model rules, movement-only `CameraPickerModal`, `BridgePanel`, `TrackEditor` markers, and `Studio.timelineFrameOf()`**

- Create `tests/js/join_bridges_model.test.mjs`:
  - Tests `insertBridge` defaults (`edit` -> `left: 18, right: 19, audio_mode: 'keep_original', seam_mode: 'auto'`; `flf2va` -> `frames: 37, seam_mode: 'auto'`; `insert` -> `frames: 29`), `setBridgeMode` transitions, `serialize()` emitting `"join-bridges-1"` ONLY when needed (pure legacy `insert` omits it), `insertedFrames()` and `tracks.outputSpans()` returning `0` delta for `edit` and `bypass: true`, and `bridgeProblem()` matching backend rules (including `loop_to_start` `V_B - right >= 2` and cross-bridge non-overlap).
- Extend `tests/web/camera_picker.test.mjs`:
  - Tests `new CameraPickerModal({ modes: ['movement'], showRigPosition: false, title: 'Pick bridge camera movement', onApply })`: hides `.h3cam-modes` tablist and rig-position control, shows only movement cards, calls `onApply(patch, selection)` with `{ movementId, variantId, movement, variant, cameraSpeed, cameraAmplitude }`, and recalls staged movement/variant/speed/amplitude via `open({ initialSelection })`.
- Create `tests/web/join_bridges.test.mjs`:
  - Tests `BridgePanel` empty-state 3 buttons (`In-Place Replace (0s)`, `FLF2VA Insert`, `Latent Insert`), mode-adaptive controls (split slider + audio toggle visible only on `edit`, seam cues on `flf2va`/`edit`, bypass toggle on all 3, legacy `replace` migration banner), `AI Draft Bridge` forwarding `bridge_mode`/`left_frames`/`right_frames`/`camera`/`seam_mode`/`audio_mode`, and `editChunkFromRange()` creating a zero-time `edit` bridge on a cross-cut seam range.
  - *(Review Focus #5)* `edit bridge renders markers in TrackEditor and scrubs across [start - left, start + right)`: verifies `TrackEditor.render()` outputs `.h3ct-replace-region` and `.h3ct-bridge-mark` in both `All video lanes` and the owning expanded video lane, clicking opens Box tab + `bridgeDetails`, and `Studio.prototype.timelineFrameOf` maps `view='bridge'` with `mode='edit'` at `currentTime = 0.5` (`12f`) to `start - bridge.left + 12` (while `flf2va`/`insert` hold at `start`).

- [ ] **Step 2: Run failing JS/Web tests to verify they fail**

Run:
```sh
node --test tests/js/join_bridges_model.test.mjs tests/web/camera_picker.test.mjs tests/web/join_bridges.test.mjs
```
Expected: FAIL.

- [ ] **Step 3: Implement model & track clock updates in `web/h3c_timeline_model.mjs` and `web/h3c_tracks.mjs`**

- `web/h3c_timeline_model.mjs`: add constants (`JOIN_BRIDGES_FEATURE`, `FLF2VA_BRIDGE_PRESETS`, `EDIT_BRIDGE_PRESETS`, `BRIDGE_SEAM_MODES`, `BRIDGE_AUDIO_MODES`), helpers (`isEditBridge`, `isFlf2vaBridge`, `isZeroTimeBridge`, `setEditCoverage`), update `keptBridges`, `insertBridge`, `setBridgeMode`, `insertedFrames`, `bridgeProblem`, and `serialize()` `requires` injection.
- `web/h3c_tracks.mjs:211-223`: filter `outputSpans()` bridge events to `(b.mode ?? 'insert') !== 'replace' && b.mode !== 'edit' && !b.bypass` (which automatically fixes `videoClock` in `h3c_partial_video.mjs`).

- [ ] **Step 4: Parameterize `CameraPickerModal` (`web/h3c_camera_picker.mjs`) and rebuild unified `BridgePanel` (`web/h3c_bridges.mjs`) + host draft forwarding (`web/h3c_timeline.js`)**

- `web/h3c_camera_picker.mjs`: add `modes`, `showRigPosition`, `title`, `subtitle`, `applyLabel`, `quickMovementIds` constructor/open options, pass `(patch, selection)` to `onApply`, and honor `initialSelection` in `open()`.
- `web/h3c_bridges.mjs`: implement unified 3-mode `BridgePanel` per spec §7.2 (mode selector, presets + custom length `10..120`, `Before cut` input + split slider, camera summary bar + movement-only `CameraPickerModal` button, `seam_mode` selector, `audio_mode` toggle, `Bypass` toggle, `dialogue_warnings` amber badge, `AI Draft Bridge` forwarding new fields, legacy `replace` migration notice).
- `web/h3c_timeline.js:1620-1636`: forward `bridgeMode` -> `bridge_mode`, `leftFrames` -> `left_frames`, `rightFrames` -> `right_frames`, `camera`, `seamMode` -> `seam_mode`, `audioMode` -> `audio_mode` in `draftBridge()`.

- [ ] **Step 5: Implement timeline overlays (`web/h3c_timeline_editor.mjs`, `web/h3c_track_editor.mjs`) and preview scrubbing (`web/h3c_studio.mjs`), then refresh `?v=` tags**

- `web/h3c_timeline_editor.mjs`: draw `.h3ct-replace-region` for `edit` bridges (with pending/bypassed/active/stale styling) and distinct `.h3ct-bridge-mark` mode styling (`insert` vs `flf2va` vs `edit`); update `editChunkFromRange()` (`:2275-2292`) to draft a zero-time `edit` bridge covering the dragged seam range; add `In-Place Replace (0s)` CTA to `renderSeamBanner()` (`:2808-2919`).
- `web/h3c_track_editor.mjs:275-359`: mirror `.h3ct-replace-region` and `.h3ct-bridge-mark` into both `All video lanes` and each expanded video lane row, wired to select `bridge.before` and open `bridgeDetails`.
- `web/h3c_studio.mjs:4134-4149`: update `timelineFrameOf()` so `view === 'bridge'` returns `(start - bridge.left) + time * FPS` when `bridge?.mode === 'edit'`.
- Run `node tools/module_versions.mjs --write` to update all `?v=` import query tags cleanly.

- [ ] **Step 6: Run all JS/Web tests and module version check**

Run:
```sh
node tools/module_versions.mjs --check && node --test tests/js/*.test.mjs tests/web/*.test.mjs
```
Expected: All JS/Web tests PASS and `module_versions.mjs --check` exits 0.

- [ ] **Step 7: Commit Task 3**

```sh
git add web/ tests/js/join_bridges_model.test.mjs tests/web/camera_picker.test.mjs tests/web/join_bridges.test.mjs
git commit -m "feat(ui): add Join Bridges panel, movement-only camera picker, TrackEditor markers, and edit scrubbing"
```

---

### Task 4: MCP Adapter Parity, Docs & Shipped End-User Skill Pack

**Files:**
- Modify: `mcp_adapter/src/h3c_mcp/tools/timeline.py:26-105` (and `apply_timeline_operations`)
- Modify: `mcp_adapter/src/h3c_mcp/tools/story.py:220-278`
- Modify: `mcp_adapter/src/h3c_mcp/jobs.py:439-450`
- Modify: `mcp_adapter/tests/test_timeline_edit.py`
- Modify: `mcp_adapter/tests/test_native_jobs.py`
- Modify: `mcp_adapter/tests/test_domain_tools.py`
- Modify: `docs/MCP.md`
- Modify: `guide/automation/mcp.md`
- Modify: `guide/continuity/joins-and-bridges.md`
- Modify: `skills/h3-continuity-joins/SKILL.md`

**Interfaces:**
- Consumes: Task 1's timeline bridge schema (`insert`/`flf2va`/`edit`, `join-bridges-1`, `camera`, `seam_mode`, `audio_mode`, `bypass`) and Managed API `selection.kind == "bridges"`; Task 2's extended `POST /h3c/story/bridge-draft` body fields.
- Produces:
  - `h3_timeline_edit` operations `'upsert_bridge'` and `'remove_bridge'` on `TimelineOperation` with typed fields: `bridge`, `bridge_mode: Literal['insert', 'flf2va', 'edit'] | None`, `bridge_frames: StrictInt | None`, `left_frames: StrictInt | None`, `right_frames: StrictInt | None`, `bridge_prompt: str | None`, `bridge_camera: dict[str, Any] | None`, `seam_mode: Literal['auto', 'motion_blur', 'rack_focus', 'foreground_pass'] | None`, `bridge_audio_mode: Literal['keep_original', 'regenerate'] | None`, `bypass: bool | None`
  - `h3_story_draft(kind='bridge', ...)` extended typed params: `bridge_mode`, `left_frames`, `right_frames`, `camera`, `seam_mode` (reusing `before_box_id`, `after_box_id`, `bridge_frames`, `audio_mode`, `instruction`)
  - `NativeJobs._prepare()` rendering `insert`, `flf2va`, and `edit` bridges while skipping legacy `replace` and skipping `bypass: true` bridges on `kind == 'all'` (still allowing explicit `kind == 'bridges', ids: [box_id]`)
  - Full doc & skill sync passing `test_documentation.py`, `test_mcp_coverage_guardrail.py`, and `mkdocs build --strict`

- [ ] **Step 1: Write failing MCP adapter tests for `upsert_bridge`, `remove_bridge`, `h3_story_draft`, and `NativeJobs._prepare()`**

- `mcp_adapter/tests/test_timeline_edit.py`: test `upsert_bridge` creating `insert`, `flf2va`, and `edit` bridges (verifying `"join-bridges-1"` added to `requires` only when needed, `cut: true` precondition enforced, invalid frame bounds / mismatched `frames` vs `left_frames`/`right_frames` raising `StudioError(code='invalid_arguments')`, and `remove_bridge` cleanly removing the entry).
- `mcp_adapter/tests/test_domain_tools.py`: test `h3_story_draft(kind='bridge', bridge_mode='edit', left_frames=18, right_frames=19, camera={...}, seam_mode='motion_blur', audio_mode='keep_original')` forwards exact JSON keys to `POST /h3c/story/bridge-draft`.
- `mcp_adapter/tests/test_native_jobs.py`: test `NativeJobs._prepare()` selects `flf2va` and `edit` bridges for both `kind='all'` and `kind='bridges'`, skips `mode='replace'`, skips `bypass=True` on `kind='all'`, and allows explicit `kind='bridges', ids=[box_id]` on a bypassed bridge.

- [ ] **Step 2: Run failing MCP adapter tests to verify they fail**

Run:
```sh
uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -p "test_timeline_edit.py" -v
```
Expected: FAIL.

- [ ] **Step 3: Implement MCP adapter changes in `timeline.py`, `story.py`, and `jobs.py`**

- `mcp_adapter/src/h3c_mcp/tools/timeline.py`: add `'upsert_bridge'` and `'remove_bridge'` to `TimelineOperation.op`, add typed fields from Interfaces above, implement handlers in `apply_timeline_operations()` validating cut precondition & frame bounds (`10..120` for `flf2va`/`edit`, `{12, 29, 46}` for `insert`) and injecting `"join-bridges-1"` into `requires` when needed.
- `mcp_adapter/src/h3c_mcp/tools/story.py:220-278`: add typed `bridge_mode`, `left_frames`, `right_frames`, `camera`, `seam_mode` params to `h3_story_draft` and forward non-`None` values (plus `audio_mode`) to `POST /h3c/story/bridge-draft`.
- `mcp_adapter/src/h3c_mcp/jobs.py:439-446`: allow `insert`, `flf2va`, `edit`; skip `mode == 'replace'`; skip `row.get('bypass') is True` when `kind == 'all'`.
- Verify zero ComfyUI/`torch`/`av`/`folder_paths` imports inside `mcp_adapter/`.

- [ ] **Step 4: Sync `docs/MCP.md`, `guide/automation/mcp.md`, `guide/continuity/joins-and-bridges.md`, and `skills/h3-continuity-joins/SKILL.md`**

- `docs/MCP.md`: document `upsert_bridge` & `remove_bridge` on `h3_timeline_edit`, every new `Literal` value (`insert`, `flf2va`, `edit`; `auto`, `motion_blur`, `rack_focus`, `foreground_pass`; `keep_original`, `regenerate`), and new `h3_story_draft(kind='bridge')` parameters.
- `guide/automation/mcp.md`: add Join Bridges workflow example (`upsert_bridge` -> `h3_story_draft(kind='bridge')` -> `h3_plan_video` -> `h3_render_video`).
- `guide/continuity/joins-and-bridges.md`: document all 3 Join Bridge modes (`Latent Insert`, `FLF2VA Insert`, `In-Place Replace (0s)`), movement-only camera picker, `seam_mode`, `audio_mode` + locked-audio workflow, and `Bypass` A/B toggle.
- `skills/h3-continuity-joins/SKILL.md`: update the shipped end-user skill with mode selection guidance (`insert` vs `flf2va` vs `edit`), `17k + 3` preset lengths, `seam_mode`, `audio_mode`, and MCP usage.

- [ ] **Step 5: Run MCP adapter tests, coverage guardrail, and strict MkDocs build**

Run:
```sh
uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v && python -m unittest discover -s tests -t . -p test_mcp_coverage_guardrail.py -v && uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site
```
Expected: All MCP tests, `test_documentation.py`, `test_mcp_coverage_guardrail.py`, and `mkdocs build --strict` PASS with zero warnings/errors.

- [ ] **Step 6: Commit Task 4**

```sh
git add mcp_adapter/ docs/MCP.md guide/automation/mcp.md guide/continuity/joins-and-bridges.md skills/h3-continuity-joins/SKILL.md
git commit -m "feat(mcp,docs): add Join Bridges MCP parity, user guide, and end-user skill updates"
```

---

### Task 5: Integration, Full Verification Suite, Phase 29 Roadmap Ledger & Optional RTX 5090 `edit` Smoke Check

**Files:**
- Create: `docs/roadmap-discipline/phases/2026-12-21-join-bridges.md`
- Modify: `docs/roadmap-discipline/features.md`

**Interfaces:**
- Consumes: Completed Tasks 1–4 on branch `feat/join-bridges`.
- Produces: Verified passing full repository test/parity/docs gate, updated Phase 29 roadmap ledger (`JB1`–`JB5`) with fresh verification evidence, and optional end-to-end RTX 5090 smoke verification of `mode="edit"` + `keep_original` `pin_target_audio`.

- [ ] **Step 1: Run complete repository verification suite**

Run inside `.worktrees/feat-join-bridges`:
```sh
node tools/module_versions.mjs --check && node tests/run.mjs && uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v && uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site && git diff --check
```
Expected: Every JS/Web test, Host Python test (including `test_mcp_coverage_guardrail.py` and `test_skill_pack.py`), MCP adapter test (including `test_documentation.py`), strict MkDocs build, and `git diff --check` PASS with exit code `0`.

- [ ] **Step 2: Optional RTX 5090 end-to-end `edit` + `keep_original` `pin_target_audio` smoke check (if approved by user and GPU free)**

Follow `C:\Users\ricar\.agents\skills\gpu\SKILL.md` strictly (`gpu.py status` -> `request` -> run -> confirm VRAM baseline via `nvidia-smi` -> `finish` -> `release`):
- Run one end-to-end `H3C_Timeline` + `H3C_SaveSegment` render of `mode="edit"` (`left=18, right=19`, `camera="whip-pan-right"`, `seam_mode="motion_blur"`, `audio_mode="keep_original"`) on a 2-clip sequence with a locked `in_full_video` audio track.
- Verify: `pin_target_audio` runs with zero tick/shape errors, `bridge@<box_id>.mp4` has exact `37` frames, zero duplicate boundary frames against `A[V_A - 19]` and `B[19]`, `full_video` has exact `delta_frames == 0` with lossless locked audio, `bypass: true` -> `false` toggles playback cleanly without re-render, and visually inspect the outer-seam contact sheet PNG.

- [ ] **Step 3: Record Phase 29 roadmap ledger (`docs/roadmap-discipline/phases/2026-12-21-join-bridges.md` & `features.md`)**

Create the Phase 29 ledger (`JB1` Schema/Managed API, `JB2` Shared FLF2VA Engine/Audio/Multi-Track, `JB3` Studio UI/Camera Picker/TrackEditor, `JB4` MCP/Docs/Skills Parity, `JB5` Verification & E2E Smoke) with exact commands run, pass counts, and Recovery State, and add the Phase 29 link to `docs/roadmap-discipline/features.md`.

- [ ] **Step 4: Commit Task 5**

```sh
git add docs/roadmap-discipline/phases/2026-12-21-join-bridges.md docs/roadmap-discipline/features.md
git commit -m "docs(roadmap): record Phase 29 Join Bridges completion and verification ledger"
```
