# Stage Bounding-Box Visual Feedback Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Enable directors (and MCP agents) to draw keyframable numbered bounding boxes (`#1`–`#8`, `change` red vs. `keep` green, with optional notes and per-frame occlusion toggles) over Stage video in **Revise clip with AI** and **Edit range**, delivering annotated keyframes or video frames to Vision AI with anti-leak prompt guardrails and an optional 1-click **"Lock pixels outside Change boxes"** `spatial_mask` compiler in **Edit range**.

**Architecture:** Build one pure-Python geometry/annotation/mask-compilation engine (`h3_continuity/visual_boxes.py`) reused across `patches.py`, `H3C_ChunkMediaSource`, `story_backend.py`, `story_writer.py`, and a new single-source-of-truth host route `POST /h3c/patches/mask-from-boxes` (invoked identically by Studio's `PatchInspector` and `mcp_adapter`'s `h3_timeline_edit`). Pair it with a shared letterbox-accurate Stage overlay module (`web/h3c_stage_annotations.mjs`) mounted in `Studio.stage`, wired into both `TimelineEditor` (**Revise clip with AI**) and `PatchInspector` (**Edit range**), and synced across MCP tools, `coverage.json`, user guides, and shipped end-user skills.

**Tech Stack:** Python 3 (stdlib + Pillow in `h3_continuity/visual_boxes.py`; PyAV + PyTorch in `chunk_media_nodes.py` / `story_backend.py`), ComfyUI V3 `comfy_api.latest.io`, Vanilla ES Modules (`web/*.mjs`), Node test runner (`node tests/run.mjs`), `unittest`, `mcp_adapter` (`uv` / Pydantic / `httpx`), MkDocs (`--strict`).

**Spec:** `docs/superpowers/specs/2026-12-29-stage-bounding-box-feedback-design.md`

## Global Constraints

- Box schema: 1–8 boxes (`id` integer `1..8`, unique), `intent` in `("change", "keep")` (default `"change"` red `#FF3B30`; `"keep"` green `#22C55E`), `note` trimmed string `<= 200` chars, `keyframes` non-empty strictly ascending integer clip-local 24 fps `frame` with normalized `bbox: [x, y, w, h]` (`0 <= x, y <= 1`, `w >= 0.01`, `h >= 0.01`, `x + w <= 1`, `y + h <= 1`), `visible: bool` (at least one keyframe `visible: true`).
- Interpolation: clamp outside `[first.frame, last.frame]`; between `k0` and `k1`, if `k0.visible` is `false` then hidden on `[k0.frame, k1.frame)`, if both `true` then linearly interpolate `[x, y, w, h]`, if `k0.visible` is `true` and `k1.visible` is `false` then hold `k0.bbox` until `k1.frame`.
- Never burn colored bounding boxes onto pixels sent to MiniMax H3 (`@chunk` `<Video 1>`, `<Picture N>`, or `Fix frame` guide stills).
- Never allow `"Box #N"`, `"box N"`, `"bounding box"`, or `[x=...]` coordinate strings to leak into compiled MiniMax H3 prompts.
- Never add a new `timeline.requires` flag (`visual_boxes` / `lock_to_boxes` live on existing `clip-edits-1` patches; `Revise clip with AI` boxes live in transient per-clip UI state).
- Never alter `h3_continuity/latents.py`, `h3_continuity/stacks.py`, or `h3_continuity/timeline_node.py` masking semantics; compile boxes into the exact `spatial_mask` schema already supported by `patches.py`.
- Zero `torch`, `folder_paths`, `av`, or ComfyUI runtime imports in `h3_continuity/visual_boxes.py` and `mcp_adapter/`.
- `H3C_ChunkMediaSource.annotations_json` must be an optional trailing `io.String.Input("annotations_json", default="", optional=True)` included in `validate_inputs` and `fingerprint_inputs`.
- All user-entered box notes and AI captions rendered in DOM must use `textContent` / `setText` (never `innerHTML`).
- Full `AGENTS.md` parity & verification: `node tests/run.mjs`, `uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v`, and `uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site`.

## Review Focus

- **Top/right edge badges and 1% minimum boxes across 640p–4K frames:** A box at `y = 0.0` or `x = 0.98, w = 0.02` must flip its `#N` corner pill inside/below `y0` and clamp horizontally within `[0, W]` without mutating the source `PIL.Image` — pinned in Task 1 (`test_render_boxes_clamps_edge_badges_and_preserves_source`).
- **All-hidden keyframes or range trim/split leaving zero `visible: true` keyframes:** `validate_visual_boxes` rejects any box with zero `visible: true` keyframes, and `rebase_visual_boxes_for_range` / `rebaseVisualBoxes` drops any box whose surviving keyframes are all hidden while clamping a single-keyframe visible box into `[in_frame, out_frame)` — pinned in Task 1 (`test_rebase_drops_fully_hidden_boxes_and_clamps_single_keyframe`) and Task 4 (`test_split_and_trim_rebase_visual_boxes`).
- **Leaked box labels inside structured `prompt_spec` subfields (`shots[*].action`, `composition`, `retention_analysis[*].detail`) as well as raw `prompt` text:** Anti-leak detection inspects compiled prose, triggers the 1-shot retry with explicit correction, and strips residual `"in Box #1"` / `"inside box 2"` / `"[x=0.13...]"` phrases across `prompt_spec` fields on fallback — pinned in Task 1 (`test_strip_leaked_box_references_variants`) and Task 3 (`test_expand_and_chunk_edit_retry_and_strip_leaked_box_labels`).
- **9:16 pillarboxed / 2.39:1 letterboxed video inside `.h3cx-stage` and `videoWidth === 0` before `loadedmetadata`:** `computeVideoContentRect` maps pointers strictly to the inner `object-fit: contain` video rectangle (never offsetting across black bars) and returns a safe non-`NaN` fallback when `videoWidth === 0` — pinned in Task 4 (`test_compute_video_content_rect_letterbox_pillarbox_and_unloaded`).
- **Enabling `lock_to_boxes` with only green `"keep"` boxes, or painting an Advanced brush mask over a box-locked patch:** `POST /h3c/patches/mask-from-boxes` and `h3_timeline_edit(lock_to_boxes=True)` must reject cleanly when zero `"change"` boxes exist, while saving an Advanced brush mask sets `lock_to_boxes = false` without erasing `visual_boxes` — pinned in Task 5 (`test_custom_brush_mask_clears_lock_to_boxes_preserving_boxes`) and Task 6 (`test_mcp_lock_to_boxes_requires_change_box_and_clears_on_false`).

---

## File Structure

- `h3_continuity/visual_boxes.py` *(create)* — Pure-Python + Pillow validation, interpolation, range rebasing, PIL box drawing, prompt-block formatting, anti-leak detection/stripping, and canonical `compile_visual_boxes_to_spatial_mask`.
- `h3_continuity/patches.py` *(modify)* — Validate/preserve optional `visual_boxes` and `lock_to_boxes` on `ai_chunk`/`keyframe_chunk`, strip on `audio_patch`, rebase on range updates.
- `h3_continuity/chunk_media_nodes.py` *(modify)* — Add optional trailing `annotations_json` input to `H3C_ChunkMediaSource`, burn interpolated boxes onto decoded RGB frames.
- `h3_continuity/llm.py` *(modify)* — Support `kind == "video"` `video_url` content parts in `_openai` and expose a clean `refuses_video` flag on `ChatError` for 4xx video rejections.
- `h3_continuity/story_backend.py` *(modify)* — Thread `visual_boxes` through `_parse_chunk_media`, `sample_chunk_keyframes`, `_build_textgen_prompt` (single-slot precedence + `annotations_json`), and HTTP `video_url` encoding with automatic 4xx fallback to annotated PNG keyframes.
- `h3_continuity/story_writer.py` *(modify)* — Add `visual_boxes` + `chunk_media_mode` + rendered-clip vision + foreground-clone `@imageN` unbind + anti-leak retry/strip to `expand_clip` / `start_expand`; add `visual_boxes` + anti-leak retry/strip to `draft_chunk_edit`.
- `h3_continuity/routes.py` *(modify)* — Forward `visual_boxes` in `story_chunk_edit`; register `POST /h3c/patches/mask-from-boxes` backed by `visual_boxes.compile_visual_boxes_to_spatial_mask` + `stills.import_mask`.
- `web/h3c_stage_annotations.mjs` *(create)* — Pure box geometry/normalization/interpolation/letterbox helpers + interactive `StageAnnotationsOverlay` DOM/SVG component.
- `web/h3c_timeline_model.mjs` *(modify)* — Normalize/validate/preserve `visual_boxes` & `lock_to_boxes` on visual patches and rebase via `rebaseVisualBoxes` alongside every `rebaseSpatialMaskKeyframes` call.
- `web/h3c_studio.mjs` *(modify)* — Single active Stage overlay coordination, temporary base-take Stage preview while `PatchInspector` overlay is open on a patched clip, and forwarding `visualBoxes` / `chunkMediaMode` in `_handleClipStoryAction`.
- `web/h3c_story_client.mjs` & `web/h3c_timeline.js` *(modify)* — Allow empty text instruction when a box has a `note`; pass `visual_boxes` & `chunk_media_mode` to `/h3c/story/expand` and `/h3c/story/chunk-edit`.
- `web/h3c_timeline_editor.mjs` *(modify)* — Transient per-clip `_reviseBoxesByClip` UI state, **Draw boxes on Stage** toggle + count badge, `Vision input` selector + route caption, clickable box chips in **Revise clip with AI**.
- `web/h3c_patch_inspector.mjs` *(modify)* — Unified **Visual boxes & region lock** card, **"Lock pixels outside Change boxes"** + `Feather px` calling `POST /h3c/patches/mask-from-boxes`, `@chunk` removal tip, collapsible **Advanced brush mask** using `computeVideoContentRect`, forwarding `visual_boxes` in **Ask AI**.
- `h3_continuity/agent_api/coverage.json` *(modify)* — Classify `POST /h3c/patches/mask-from-boxes` as `mcp_covered` under `h3_timeline_edit`.
- `mcp_adapter/src/h3c_mcp/tools/story.py` & `timeline.py` *(modify)* — Typed `visual_boxes`, `chunk_media_mode`, and automatic `lock_to_boxes` host compilation on `h3_story_run`, `h3_story_draft`, and `h3_timeline_edit`.
- `docs/MCP.md`, `guide/automation/mcp.md`, `guide/build/video-editing.md`, `guide/build/prompts.md`, `guide/story/writer.md`, `skills/h3-continuity-editing/SKILL.md`, `skills/h3-continuity-story/SKILL.md` *(modify)* — Sync docs and shipped skills.

---

### Task 1: Pure-Python Visual Box Validation, Annotation, Anti-Leak & Spatial Mask Compiler

**Files:**
- Create: `h3_continuity/visual_boxes.py`
- Modify: `h3_continuity/patches.py:800-880` (patch validation & normalization) and patch range rebasing helpers
- Test: `tests/test_visual_boxes.py`

**Interfaces:**
- Consumes: `h3_continuity/patches.py` (`MAX_MASK_FEATHER_PX`, `resolve_spatial_mask_at_frame`) and `h3_continuity/stacks.py` (`evaluate_spatial_mask_luma` in test verification only).
- Produces:
  - `visual_boxes.MAX_VISUAL_BOXES = 8`, `MAX_BOX_NOTE_CHARS = 200`, `MIN_BOX_SIZE = 0.01`, `VISUAL_BOX_INTENTS = ("change", "keep")`, `MAX_COMPILED_MASK_KEYFRAMES = 24`
  - `visual_boxes.validate_visual_boxes(raw_boxes, *, min_frame: int = 0, max_frame: int | None = None, label: str = "visual_boxes") -> list[dict]`
  - `visual_boxes.evaluate_box_at_frame(box: dict, frame: float) -> dict` returning `{"visible": bool, "bbox": list[float] | None, "is_keyframe": bool}`
  - `visual_boxes.rebase_visual_boxes_for_range(visual_boxes: list[dict] | None, in_frame: int, out_frame: int, *, shift: int = 0) -> list[dict] | None`
  - `visual_boxes.render_boxes_on_pil_image(img: Image.Image, visual_boxes: list[dict], frame: int) -> Image.Image`
  - `visual_boxes.format_visual_boxes_prompt_block(visual_boxes: list[dict], *, fps: int = 24) -> str`
  - `visual_boxes.has_leaked_box_reference(text: str) -> bool`
  - `visual_boxes.strip_leaked_box_references(text: str) -> str`
  - `visual_boxes.compile_visual_boxes_to_spatial_mask(visual_boxes: list[dict], *, width: int, height: int, in_frame: int, out_frame: int, feather_px: float = 16.0, invert: bool = False, save_png_fn: Callable[[bytes], dict]) -> dict`
  - `patches.py` preserving optional `visual_boxes: list[dict] | None` and `lock_to_boxes: bool` on `ai_chunk` and `keyframe_chunk` (stripping both on `audio_patch`).

- [ ] **Step 1: Write failing unit tests in `tests/test_visual_boxes.py`**

Create `tests/test_visual_boxes.py` with `unittest.TestCase` methods asserting:
1. `test_validate_visual_boxes_bounds_and_rejections`:
   - Accepts valid 1–8 boxes with `"change"`/`"keep"`, `note` trimmed up to 200 chars, ascending integer `keyframes`, `bbox` `[x, y, w, h]` within `[0, 1]` with `w, h >= 0.01`.
   - Rejects `> 8` boxes, duplicate `id`, `id` outside `1..8`, invalid `intent`, `note > 200` chars, duplicate/unsorted frames, frame outside `[min_frame, max_frame)`, `w < 0.01`, `x + w > 1.0001`, and a box whose keyframes are all `visible: False`.
2. `test_evaluate_box_at_frame_interpolation_clamp_and_occlusion`:
   - Clamps before `first.frame` and after `last.frame`.
   - Linearly interpolates `[x, y, w, h]` between two `visible: True` keyframes (`f136 -> f191` midpoint at `f163.5`).
   - Holds `k0.bbox` across `[k0.frame, k1.frame)` when `k0.visible=True, k1.visible=False`, hides on `[k1.frame, k2.frame)` when `k1.visible=False`, and resumes at `k2.frame` when `k2.visible=True`.
3. `test_rebase_drops_fully_hidden_boxes_and_clamps_single_keyframe`:
   - Single-keyframe visible box at `f10` rebased into `[20, 60)` clamps to `frame=20`.
   - Multi-keyframe box where only a `visible: False` keyframe survives inside `[in_frame, out_frame)` is dropped (never emitting an invalid zero-visible box); returns `None` when no boxes survive.
4. `test_render_boxes_clamps_edge_badges_and_preserves_source`:
   - Drawing `#1` (`change`, `[0.0, 0.0, 0.02, 0.02]`) and `#2` (`keep`, `[0.98, 0.0, 0.02, 0.02]`) on `640×360` and `3840×2160` RGB images does not mutate the input `Image`, draws red (`#FF3B30`) and green (`#22C55E`) pixels inside image bounds, and omits any box with `visible: False` at `frame`.
5. `test_strip_leaked_box_references_variants`:
   - `has_leaked_box_reference` returns `True` for `"remove the man inside Box #1"`, `"keep box 2"`, `"outside the bounding box"`, `"[x=0.13, y=0.21, w=0.14, h=0.57]"` and `False` for `"she carries a cardboard box across the street"`.
   - `strip_leaked_box_references` cleans leaked box tags without corrupting normal prose like `"cardboard box"`.
6. `test_compile_single_change_box_affine_matches_stacks_luma`:
   - Single `"change"` box moving `f136: [0.22, 0.20, 0.15, 0.56]` → `f191: [0.11, 0.20, 0.17, 0.60]` plus a `"keep"` box calls `save_png_fn` **once** (ignoring `"keep"` box), emits affine `keyframes` (`tx, ty, sx, sy, rot_deg=0`), and checking pixel white centers after applying `stacks._affine_mask_coefficients` at `f136` and `f191` matches target box centers within `<= 2 px`.
7. `test_compile_multi_change_and_occluded_boxes_uses_file_overrides`:
   - Two independently moving `"change"` boxes (and a case with a `visible: False` occlusion keyframe) uploads per-keyframe union PNGs (capped `<= 24`), emits an all-black mask on the occluded keyframe, and raises `ValueError` when only `"keep"` boxes exist.
8. `test_patches_preserves_visual_boxes_and_strips_on_audio`:
   - `patches.validate_patches` keeps valid `visual_boxes` and `lock_to_boxes` on `ai_chunk` and `keyframe_chunk`, rejects out-of-range frames, strips both on `audio_patch`, and `stacks._spatial_mask_stamp` is unchanged when only `visual_boxes` changes with `spatial_mask=None`.

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest discover -s tests -t . -p test_visual_boxes.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'h3_continuity.visual_boxes'`).

- [ ] **Step 3: Implement `h3_continuity/visual_boxes.py` and wire `h3_continuity/patches.py`**

Implement `h3_continuity/visual_boxes.py` using only Python stdlib (`io`, `json`, `math`, `re`) and `PIL` (`Image`, `ImageDraw`, `ImageFont`):
- Affine single-box compiler formula matching `stacks._affine_mask_coefficients`:
  `sx = w_i / w_0`, `sy = h_i / h_0`, `tx = (cx_i - width/2) - sx * (cx_0 - width/2)`, `ty = (cy_i - height/2) - sy * (cy_0 - height/2)`.
- Multi-box / occluded union compiler: collect sorted authored keyframe frames inside `[in_frame, out_frame)`; whenever 2+ `"change"` boxes move concurrently across a gap `> 4` frames, add intermediate frames every 4 frames, capping total sampled frames at `MAX_COMPILED_MASK_KEYFRAMES = 24` (evenly subsampling intermediates while always preserving authored keyframes); deduplicate identical PNG byte payloads via SHA-256 before calling `save_png_fn`.
- Edge-safe pill badge layout in `render_boxes_on_pil_image`: place pill above `y0` when `y0 >= pill_h`, else flush inside `y0`; clamp `px0` to `[0, max(0, width - pill_w)]`.
- Wire `visual_boxes` and `lock_to_boxes` validation in `h3_continuity/patches.py` alongside `spatial_mask`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m unittest discover -s tests -t . -p test_visual_boxes.py -v`
Expected: PASS (all 8 tests green).

- [ ] **Step 5: Commit**

```bash
git add h3_continuity/visual_boxes.py h3_continuity/patches.py tests/test_visual_boxes.py
git commit -m "feat(visual-boxes): add pure-Python box model, annotator, anti-leak, and mask compiler"
```

---

### Task 2: Multimodal Media Annotation (`H3C_ChunkMediaSource`, Keyframe Sampling, Single-Slot Precedence & HTTP `video_url` Fallback)

**Files:**
- Modify: `h3_continuity/chunk_media_nodes.py:149-312` (`H3C_ChunkMediaSource`)
- Modify: `h3_continuity/llm.py:30-165` (`ChatError.refuses_video`, `_openai` `video_url` support)
- Modify: `h3_continuity/story_backend.py:480-990, 1145-1244` (`_parse_chunk_media`, `sample_chunk_keyframes`, `_encode_chunk_video_data_url`, `_build_textgen_prompt`, `generate_text`)
- Test: `tests/python/test_chunk_media_routing.py`, `tests/test_node_lifecycle_contract.py`

**Interfaces:**
- Consumes: Task 1's `visual_boxes.validate_visual_boxes`, `visual_boxes.render_boxes_on_pil_image`.
- Produces:
  - `H3C_ChunkMediaSource` optional trailing input `io.String.Input("annotations_json", default="", optional=True)` accepted in `validate_inputs`, `fingerprint_inputs`, and `execute`.
  - `story_backend._parse_chunk_media` supporting optional `"visual_boxes"` list.
  - `story_backend.sample_chunk_keyframes(chunk_media, *, as_data_urls=False, max_frames=None)` sampling authored visible keyframe frames (plus start/end if `< 2`, capped at `max_frames` / `MAX_TEXTGEN_IMAGES`), burning boxes before thumbnailing, and including box digest in cached temp PNG filenames.
  - `story_backend._encode_chunk_video_data_url(chunk_media, *, fps=8, max_side=768) -> str` encoding a silent H.264 MP4 `data:video/mp4;base64,...` via PyAV with boxes burned onto each sampled frame when `visual_boxes` is non-empty.
  - `llm.ChatError(..., refuses_video: bool = False)` and `llm._openai` emitting `{"type": "video_url", "video_url": {"url": item["url"]}}` when `item.get("kind") == "video"`.
  - `story_backend.generate_text` attempting HTTP silent `video_url` when `chunk_media_mode in ("video", "video_audio")` and automatically falling back to PNG keyframes on `ChatError.refuses_video` (recording fallback in `media_route_out`).

- [ ] **Step 1: Write failing unit tests in `tests/python/test_chunk_media_routing.py` and `tests/test_node_lifecycle_contract.py`**

Add tests asserting:
1. `test_chunk_media_source_annotations_json_burns_boxes_and_busts_fingerprint`:
   - Calling `H3C_ChunkMediaSource.fingerprint_inputs(..., annotations_json=...)` returns a distinct fingerprint when `annotations_json` changes and rejects malformed JSON in `validate_inputs`.
   - `H3C_ChunkMediaSource.execute(..., annotations_json=...)` draws red `#FF3B30` pixels on visible frames and leaves occluded (`visible: False`) frames identical to unannotated execution.
2. `test_sample_chunk_keyframes_uses_authored_frames_and_isolates_cache`:
   - With `visual_boxes` keyframed at `f5` and `f18`, `sample_chunk_keyframes` extracts frames `[5, 18]` (plus boundaries only when `< 2` authored frames), burns boxes onto the PNGs, and produces distinct cache filenames vs. unannotated calls on the same range.
3. `test_single_image_textgen_prioritizes_annotated_keyframe_over_caller_images`:
   - On `TEXTGEN_SINGLE_IMAGE_CLASSES` (`TextGenerate`), passing caller Cast images + annotated `chunk_media` selects the annotated clip keyframe instead of dropping it (`mode == "keyframes"`, 1 annotated keyframe wired to `image`).
4. `test_textgen_video_route_passes_annotations_json_to_chunk_media_source`:
   - On Qwen 3.5 / Gemma 4 `video` and `video_audio` routes, `build_comfy_prompt` injects `annotations_json` into `H3C_ChunkMediaSource.inputs`.
5. `test_http_explicit_video_mode_attempts_video_url_and_falls_back_to_keyframes_on_4xx`:
   - When `chunk_media_mode="video"` on HTTP backend and mocked `_generate_via_http` raises `ChatError(..., refuses_video=True)` (e.g., Basalt missing `avformat-*.dll`), `generate_text` retries once with annotated PNG keyframes and records `"fallback to keyframes"` in `media_route_out["reason"]`.
   - When `chunk_media_mode="auto"` on HTTP backend, `resolve_chunk_media_mode` remains `mode="keyframes"` (preserving existing tests).
6. Update `tests/test_node_lifecycle_contract.py` to assert `H3C_ChunkMediaSource.validate_inputs` rejects invalid `annotations_json` and accepts `""` / valid JSON.

- [ ] **Step 2: Run targeted tests to verify they fail**

Run: `D:\Projects\ComfyUI_windows_portable\python_embeded\python.exe -m unittest tests.python.test_chunk_media_routing tests.test_node_lifecycle_contract -v`
Expected: FAIL on the new annotation/fallback test cases.

- [ ] **Step 3: Implement changes in `chunk_media_nodes.py`, `llm.py`, and `story_backend.py`**

- In `h3_continuity/chunk_media_nodes.py`: append `io.String.Input("annotations_json", default="", optional=True)` to `H3C_ChunkMediaSource.define_schema()`, validate via `visual_boxes.validate_visual_boxes(..., min_frame=start_frame, max_frame=end_frame)` when non-empty, include a normalized hash of `annotations_json` in `fingerprint_inputs`, and apply `visual_boxes.render_boxes_on_pil_image` per frame in `execute()` when non-empty.
- In `h3_continuity/llm.py`: in `_openai`, emit `{"type": "video_url", "video_url": {"url": item["url"]}}` when `item.get("kind") == "video"`; on HTTP 4xx containing video/ffmpeg/avformat/video_url rejection text, raise `ChatError(..., refuses_video=True)`.
- In `h3_continuity/story_backend.py`: extend `_parse_chunk_media`, `sample_chunk_keyframes`, `_encode_chunk_video_data_url`, `_build_textgen_prompt` (single-slot precedence when `chunk_spec.get("visual_boxes")` is non-empty), and `generate_text` HTTP `video`/`video_audio` attempt + automatic `refuses_video` fallback.

- [ ] **Step 4: Run tests to verify they pass**

Run: `D:\Projects\ComfyUI_windows_portable\python_embeded\python.exe -m unittest tests.python.test_chunk_media_routing tests.test_node_lifecycle_contract -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add h3_continuity/chunk_media_nodes.py h3_continuity/llm.py h3_continuity/story_backend.py tests/python/test_chunk_media_routing.py tests/test_node_lifecycle_contract.py
git commit -m "feat(vision): annotate keyframes and video tensors with visual boxes and HTTP fallback"
```

---

### Task 3: Story Revision (`expand_clip`), Chunk Edit (`draft_chunk_edit`) & `POST /h3c/patches/mask-from-boxes` Route

**Files:**
- Modify: `h3_continuity/story_writer.py:3780-4215` (`expand_clip`), `:5370-5690` (`draft_chunk_edit`), `:6271-6305` (`start_expand`)
- Modify: `h3_continuity/routes.py:779-795` (`patch_mask_from_boxes`), `:1295-1340` (`story_chunk_edit`), `:2035-2045` (route registration)
- Test: `tests/python/test_visual_boxes_routes.py`

**Interfaces:**
- Consumes: Task 1 (`visual_boxes.*`) and Task 2 (`story_backend` `chunk_media` with `visual_boxes`, `media_route_out`), plus `stills.import_mask`.
- Produces:
  - `POST /h3c/patches/mask-from-boxes` (`routes.MASK_FROM_BOXES_ROUTE`) accepting `{visual_boxes, width, height, in_frame, out_frame, feather_px=16, invert=False}` and returning `{"ok": True, "spatial_mask": {...}}` (or HTTP 400 `{"ok": False, "error": "..."}`).
  - `story_writer.expand_clip(..., visual_boxes=None, chunk_media_mode=None)` and `start_expand` accepting `visual_boxes` and `chunk_media_mode`, returning optional `"media_route"` in the result payload.
  - `story_writer.draft_chunk_edit(..., visual_boxes=None)` and `POST /h3c/story/chunk-edit` accepting `visual_boxes` (defaulting to `patch.get("visual_boxes")` when omitted).

- [ ] **Step 1: Write failing unit/route tests in `tests/python/test_visual_boxes_routes.py`**

Create `tests/python/test_visual_boxes_routes.py` asserting:
1. `test_mask_from_boxes_route_compiles_single_and_rejects_keep_only`:
   - `POST /h3c/patches/mask-from-boxes` with a 2-keyframe `"change"` box + `"keep"` box saves one PNG via `stills.import_mask` and returns `200 {"ok": True, "spatial_mask": {"file": ..., "feather_px": 16, "invert": False, "bbox": ..., "keyframes": [...]}}`.
   - `POST /h3c/patches/mask-from-boxes` with only `"keep"` boxes or out-of-range frames returns `400 {"ok": False, "error": ...}`.
2. `test_expand_clip_attaches_rendered_media_only_when_visual_boxes_non_empty`:
   - When `visual_boxes` is `None`/`[]`, `expand_clip` passes `chunk_media=None` (preserving existing text-only speed and behavior).
   - When `visual_boxes` is non-empty on a rendered clip (including a patched clip preferring active stacked composite, and a trimmed clip validating frames against `[trim_in, trim_out)`), `expand_clip` passes `chunk_media` with `visual_boxes`, injects `format_visual_boxes_prompt_block`, includes the foreground-clone `@imageN` unbind system rule, accepts empty `instruction` if any box has a `note`, and returns `media_route`.
   - When `visual_boxes` is passed for an unrendered clip (no media on disk), `expand_clip` still appends the text box block without crashing and reports `media_route.mode == "none"`.
3. `test_expand_and_chunk_edit_retry_and_strip_leaked_box_labels`:
   - If the mocked LLM's first reply emits `"remove the man inside Box #1"` inside `shots[0].action` (`expand_clip`) or `prompt` (`draft_chunk_edit`), both functions trigger the 1-shot retry reminding the LLM to replace box labels with natural scene positions; if the retry still leaks `"in Box #1"`, `strip_leaked_box_references` cleans the compiled output before returning.
4. `test_draft_chunk_edit_defaults_to_patch_visual_boxes_and_allows_note_only`:
   - Calling `draft_chunk_edit` with `patch_id` (where `patch["visual_boxes"]` has a non-empty `note`) and `instruction=""` succeeds, validates box frames against `[in_frame, out_frame)`, and passes `visual_boxes` in `chunk_media`.

- [ ] **Step 2: Run test to verify it fails**

Run: `D:\Projects\ComfyUI_windows_portable\python_embeded\python.exe -m unittest tests.python.test_visual_boxes_routes -v`
Expected: FAIL (`TypeError: unexpected keyword argument 'visual_boxes'` / missing route).

- [ ] **Step 3: Implement changes in `h3_continuity/story_writer.py` and `h3_continuity/routes.py`**

- In `h3_continuity/story_writer.py`:
  - Add `_resolve_clip_active_display_media(seq_name, seq_folder, parsed, working, manifest, idx)` preferring the active stacked video when `stacks` has a current composite for `box_id` and falling back to `_resolve_clip_base_entry`.
  - Extend `expand_clip` and `WRITER_JOBS.start_expand` with `visual_boxes` and `chunk_media_mode`; synthesize `"Apply the visual feedback indicated in the drawn boxes."` when `instruction` is blank and at least one box has a non-empty `note`; add anti-leak and foreground-clone `@imageN` unbind instructions to `system_parts`; extend `_needs_clip_retry` to trigger retry on `has_leaked_box_reference` and strip leaked tokens on fallback.
  - Extend `draft_chunk_edit` with `visual_boxes` (fallback to `patch.get("visual_boxes")`), allow empty `instruction` when any box has a `note`, attach `visual_boxes` to `chunk_media` and `user_parts`, and apply anti-leak retry + fallback strip.
- In `h3_continuity/routes.py`:
  - Forward `visual_boxes=body.get("visual_boxes")` in `story_chunk_edit`.
  - Add `MASK_FROM_BOXES_ROUTE = "/h3c/patches/mask-from-boxes"` and `patch_mask_from_boxes(request)` running `visual_boxes.compile_visual_boxes_to_spatial_mask(..., save_png_fn=stills.import_mask)` on `_SEQUENCE_EXECUTOR`, registered in `register()`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `D:\Projects\ComfyUI_windows_portable\python_embeded\python.exe -m unittest tests.python.test_visual_boxes_routes tests.python.test_chunk_ai_routes -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add h3_continuity/story_writer.py h3_continuity/routes.py tests/python/test_visual_boxes_routes.py
git commit -m "feat(story,routes): wire visual boxes into expand_clip, draft_chunk_edit, and mask-from-boxes route"
```

---

### Task 4: Frontend Visual Box Model & Letterbox-Accurate Stage Overlay (`web/h3c_stage_annotations.mjs` & `web/h3c_timeline_model.mjs`)

**Files:**
- Create: `web/h3c_stage_annotations.mjs`
- Modify: `web/h3c_timeline_model.mjs:325-425, 960-1010, 3960-3990, 4225-4260, 4585-4605` (normalize/preserve/rebase `visual_boxes` & `lock_to_boxes` on visual patches)
- Test: `tests/web/stage_annotations.test.mjs`

**Interfaces:**
- Consumes: `web/h3c_icons.mjs`, `web/h3c_dom.mjs` (`setText`).
- Produces:
  - `web/h3c_stage_annotations.mjs`:
    - `MAX_VISUAL_BOXES = 8`, `MAX_BOX_NOTE_CHARS = 200`, `MIN_BOX_SIZE = 0.01`, `VISUAL_BOX_INTENTS = ['change', 'keep']`
    - `normalizeVisualBoxes(rawBoxes, { minFrame = 0, maxFrame = null, strict = false } = {})`
    - `evaluateBoxAtFrame(box, frame)` → `{ visible, bbox, isKeyframe }`
    - `upsertBoxKeyframe(box, frame, { bbox, visible } = {})`
    - `deleteBoxKeyframe(box, frame)`
    - `rebaseVisualBoxesForRange(boxes, keepIn, keepOut, shift = 0)`
    - `computeVideoContentRect(stageRect, videoRect, videoWidth, videoHeight)` → `{ left, top, width, height }`
    - `class StageAnnotationsOverlay` with `{ open({ stage, getVideo, getFrame, minFrame, maxFrame, boxes, readOnly, onChange, onClose }), setBoxes(boxes), syncFrame(frame), close(), isOpen() }`
  - `web/h3c_timeline_model.mjs`:
    - Patch objects preserve `visual_boxes: array | null` and `lock_to_boxes: boolean` on `ai_chunk` and `keyframe_chunk` (stripped on `audio_patch`), and export `rebaseVisualBoxes(patchCopy, keepIn, keepOut, shift = 0)` called alongside every `rebaseSpatialMaskKeyframes` call.

- [ ] **Step 1: Write failing JS unit tests in `tests/web/stage_annotations.test.mjs`**

Create `tests/web/stage_annotations.test.mjs` using `node:test` and `node:assert/strict` asserting:
1. `test_normalize_and_evaluate_visual_boxes_parity`:
   - Mirrors Python Task 1 rules: 1–8 boxes, `change`/`keep`, `<= 200` char note, ascending frames, linear interpolation, clamp outside endpoints, occlusion hold-forward (`k0.visible=true, k1.visible=false` holds until `k1.frame` then hides until `k2.frame`).
2. `test_upsert_and_delete_box_keyframe`:
   - Dragging a box at a new frame inserts a sorted keyframe; dragging on an existing keyframe updates in place; deleting the last remaining `visible: true` keyframe is blocked.
3. `test_compute_video_content_rect_letterbox_pillarbox_and_unloaded`:
   - 9:16 video (`540×960`) inside a `1600×900` stage returns `{ left: 546.875, top: 0, width: 506.25, height: 900 }`.
   - 2.39:1 video (`1912×800`) inside a `1600×900` stage returns centered horizontal letterbox rect (`top > 0, width === 1600`).
   - Unloaded video (`videoWidth === 0` or `videoHeight === 0`) returns the outer `videoRect` offset relative to `stageRect` with zero `NaN` values.
4. `test_split_and_trim_rebase_visual_boxes`:
   - Splitting a rendered clip across an `ai_chunk` patch in `h3c_timeline_model.mjs` rebases `visual_boxes` cleanly onto both halves and drops any box whose surviving keyframes on a half are all `visible: false`.
   - Trimming a patch's `[in_frame, out_frame)` clamps a single-keyframe box inside the new range; switching `kind` to `'audio_patch'` strips `visual_boxes` and `lock_to_boxes`.
5. `test_overlay_note_input_is_xss_safe_and_enforces_200_chars`:
   - Mounting `StageAnnotationsOverlay` on a stub DOM stage with `<img src=x onerror=alert(1)>` as a box note renders via `textContent` with zero injected child elements and clamps length to 200.

- [ ] **Step 2: Run JS tests to verify they fail**

Run: `node --test tests/web/stage_annotations.test.mjs`
Expected: FAIL (`ERR_MODULE_NOT_FOUND: web/h3c_stage_annotations.mjs`).

- [ ] **Step 3: Implement `web/h3c_stage_annotations.mjs` and update `web/h3c_timeline_model.mjs`**

- Create `web/h3c_stage_annotations.mjs`:
  - Export pure helpers + `StageAnnotationsOverlay` (pointer capture for drag-create, drag-move, and 8-handle resize; `ResizeObserver` + `loadedmetadata` recalculating `computeVideoContentRect`; top floating bar with `Change` / `Keep` buttons, selected-box `Note` input, `Hide at fN` toggle, `Delete keyframe`, `Delete box`, `Clear all`, `Done`; keyboard `Esc` close, `Delete`/`Backspace` delete selected box when outside text inputs, arrow-key nudge `±0.005`; pointer events confined strictly to the overlay container inside `Studio.stage` so bottom Timeline transport scrubbing stays live).
- Update `web/h3c_timeline_model.mjs`:
  - Import `normalizeVisualBoxes` and `rebaseVisualBoxesForRange` from `./h3c_stage_annotations.mjs`.
  - Normalize/preserve `visual_boxes` and `lock_to_boxes` in `normalizePatch` (strip on `audio_patch`); call `rebaseVisualBoxes` alongside all 6 `rebaseSpatialMaskKeyframes` call sites (`:416`, `:3969`, `:3981`, `:4235`, `:4252`, `:4597`).

- [ ] **Step 4: Run JS tests to verify they pass**

Run: `node --test tests/web/stage_annotations.test.mjs tests/web/patch*.test.mjs`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add web/h3c_stage_annotations.mjs web/h3c_timeline_model.mjs tests/web/stage_annotations.test.mjs
git commit -m "feat(web): add letterbox-accurate StageAnnotationsOverlay and patch visual_boxes model"
```

---

### Task 5: Studio Inspector Integration (`Revise clip with AI`, `PatchInspector`, & Stage Base-Take Preview)

**Files:**
- Modify: `web/h3c_studio.mjs:1375-1390, 2590-2620, 7180-7250` (shared `StageAnnotationsOverlay` host coordination, temporary raw base-take Stage preview for `PatchInspector` overlays, passing `visualBoxes` / `chunkMediaMode` in `_handleClipStoryAction`)
- Modify: `web/h3c_story_client.mjs:75-130` and `web/h3c_timeline.js:1860-2000` (allow note-only submission when text input is blank; forward `visual_boxes` & `chunk_media_mode`; add `compilePatchMaskFromBoxes(payload)` calling `POST /h3c/patches/mask-from-boxes`)
- Modify: `web/h3c_timeline_editor.mjs:816-830, 1435-1490, 7025-7040` (`Revise clip with AI` visual boxes bar, `_reviseBoxesByClip` transient state cleared on render-stamp change or **Clear**, `Vision input` selector + route caption, clickable box chips)
- Modify: `web/h3c_patch_inspector.mjs:130-145, 1385-1780, 2020-2125, 2575-2635` (unified **Visual boxes & region lock** card, **"Lock pixels outside Change boxes"** + `Feather px` calling `POST /h3c/patches/mask-from-boxes`, `@chunk` removal tip, collapsible **Advanced brush mask** using `computeVideoContentRect`, forwarding `visual_boxes` in **Ask AI**)
- Test: `tests/web/inspector_visual_boxes.test.mjs`

**Interfaces:**
- Consumes: Task 3 (`POST /h3c/patches/mask-from-boxes`, `visual_boxes` & `chunk_media_mode` on `/h3c/story/expand` and `/h3c/story/chunk-edit`) and Task 4 (`StageAnnotationsOverlay`, `computeVideoContentRect`, `patch.visual_boxes`, `patch.lock_to_boxes`).
- Produces:
  - `Studio.openStageBoxOverlay(config)` / `Studio.closeStageOverlays()` ensuring single-active-overlay exclusivity between `StageAnnotationsOverlay` and `PatchInspector`'s Advanced brush mask, plus temporary raw base-take display (`forceBaseTake`) while a `PatchInspector` overlay is open on a patched clip.
  - `TimelineHost.compilePatchMaskFromBoxes(payload)` calling `POST /h3c/patches/mask-from-boxes`.

- [ ] **Step 1: Write failing JS integration tests in `tests/web/inspector_visual_boxes.test.mjs`**

Create `tests/web/inspector_visual_boxes.test.mjs` (stub DOM + mock `fetchImpl`/`host`, matching existing `tests/web/` patterns) asserting:
1. `test_revise_clip_boxes_transient_state_and_payload`:
   - Opening **Draw boxes on Stage** on a rendered clip stores boxes in `_reviseBoxesByClip`, updates the `Boxes (N)` badge, allows submitting **Apply change** with empty `reviseInput` when a box has a `note`, forwards `visual_boxes` and `chunk_media_mode` to `runStoryExpand`, and clears `_reviseBoxesByClip` when the clip's render stamp changes.
   - On an unrendered clip, **Draw boxes on Stage** is disabled.
2. `test_patch_inspector_lock_to_boxes_compiles_and_unlocks_cleanly`:
   - Ticking **"Lock pixels outside Change boxes"** calls `POST /h3c/patches/mask-from-boxes` with `visual_boxes`, `width`, `height`, `in_frame`, `out_frame`, `feather_px`, persists returned `spatial_mask` + `lock_to_boxes: true`, and shows the inline `@chunk` removal tip while `ref_mode === 'video_ref'`.
   - Unchecking **"Lock pixels outside Change boxes"** sets `spatial_mask: null` and `lock_to_boxes: false` while preserving `patch.visual_boxes`.
   - When `visual_boxes` contains only `"keep"` boxes, **"Lock pixels outside Change boxes"** is disabled.
3. `test_custom_brush_mask_clears_lock_to_boxes_preserving_boxes`:
   - Saving or uploading a custom brush mask in **Advanced brush mask** sets `lock_to_boxes: false` and leaves `patch.visual_boxes` intact; patches with an existing custom non-box `spatial_mask` auto-expand **Advanced brush mask**.
4. `test_patch_inspector_ai_assist_forwards_visual_boxes_and_switches_base_take`:
   - Clicking **Ask AI** includes `patch.visual_boxes` in the `/h3c/story/chunk-edit` payload (and succeeds with empty text input when a box has a `note`).
   - Opening **Draw boxes on Stage** on a patched clip switches Stage to the raw base take (`forceBaseTake`) and restores the previous Stage mode when closed; opening the box overlay closes any open Advanced brush mask overlay.

- [ ] **Step 2: Run JS tests to verify they fail**

Run: `node --test tests/web/inspector_visual_boxes.test.mjs`
Expected: FAIL on missing inspector box controls and methods.

- [ ] **Step 3: Implement inspector & Studio wiring across `web/h3c_*.mjs` and `web/h3c_timeline.js`**

- Wire `Studio.openStageBoxOverlay` / `closeStageOverlays` and temporary base-take Stage preview in `web/h3c_studio.mjs`, plus `visualBoxes` and `chunkMediaMode` forwarding in `_handleClipStoryAction`.
- Update `web/h3c_story_client.mjs` and `web/h3c_timeline.js` to forward `visual_boxes` & `chunk_media_mode`, permit note-only revise submissions, and expose `compilePatchMaskFromBoxes`.
- Update `web/h3c_timeline_editor.mjs` **Revise clip with AI** UI with **Draw boxes on Stage**, `Vision input` selector + route caption, box chips, and render-stamp invalidation of `_reviseBoxesByClip`.
- Update `web/h3c_patch_inspector.mjs` with the unified **Visual boxes & region lock** card, automatic `POST /h3c/patches/mask-from-boxes` compilation on toggle / overlay close / pre-render when dirty, `@chunk` tip, collapsible **Advanced brush mask** using `computeVideoContentRect` in `pointOf`, and `visual_boxes` forwarding in `askAiAssist`.

- [ ] **Step 4: Run JS tests to verify they pass**

Run: `node --test tests/web/inspector_visual_boxes.test.mjs tests/web/stage_annotations.test.mjs`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add web/h3c_studio.mjs web/h3c_story_client.mjs web/h3c_timeline.js web/h3c_timeline_editor.mjs web/h3c_patch_inspector.mjs tests/web/inspector_visual_boxes.test.mjs
git commit -m "feat(studio): integrate Stage bounding boxes into Revise clip with AI and Edit range"
```

---

### Task 6: MCP Adapter Parity, Coverage Guardrail, User Guide & Shipped End-User Skills

**Files:**
- Modify: `h3_continuity/agent_api/coverage.json` (add `"POST /h3c/patches/mask-from-boxes"`)
- Modify: `mcp_adapter/src/h3c_mcp/tools/story.py:85-285` (`h3_story_run`, `h3_story_draft`)
- Modify: `mcp_adapter/src/h3c_mcp/tools/timeline.py:405-470, 1255-1360` (`h3_timeline_edit` routes, `visual_boxes` & `lock_to_boxes` validation + auto-compilation via `POST /h3c/patches/mask-from-boxes`)
- Modify: `docs/MCP.md`, `guide/automation/mcp.md`, `guide/build/video-editing.md`, `guide/build/prompts.md`, `guide/story/writer.md`, `skills/h3-continuity-editing/SKILL.md`, `skills/h3-continuity-story/SKILL.md`
- Test: `mcp_adapter/tests/test_visual_boxes_mcp.py`

**Interfaces:**
- Consumes: Task 3 (`POST /h3c/patches/mask-from-boxes`, `visual_boxes` / `chunk_media_mode` on `POST /h3c/story/expand` and `POST /h3c/story/chunk-edit`).
- Produces:
  - `h3_story_run(..., visual_boxes: list[dict[str, Any]] | None = None, chunk_media_mode: Literal['auto', 'video_audio', 'video', 'keyframes'] | None = None)`
  - `h3_story_draft(..., visual_boxes: list[dict[str, Any]] | None = None)`
  - `h3_timeline_edit` (`@studio_tool(..., routes=(..., 'POST /h3c/patches/mask-from-boxes'))`) validating `visual_boxes` & `lock_to_boxes`, auto-compiling `spatial_mask` via `POST /h3c/patches/mask-from-boxes` when `lock_to_boxes=True` without explicit `spatial_mask`, and clearing `spatial_mask` when `lock_to_boxes=False` on a box-locked patch.

- [ ] **Step 1: Write failing MCP tests in `mcp_adapter/tests/test_visual_boxes_mcp.py`**

Create `mcp_adapter/tests/test_visual_boxes_mcp.py` (following `mcp_adapter/tests/test_spatial_mask.py` with `FixtureStudio`) asserting:
1. `test_story_run_expand_and_story_draft_chunk_edit_forward_visual_boxes`:
   - `h3_story_run(action='expand', ..., visual_boxes=..., chunk_media_mode='keyframes')` validates and forwards `visual_boxes` and `chunk_media_mode`.
   - `h3_story_draft(kind='chunk_edit', ..., visual_boxes=...)` validates and posts `visual_boxes` to `/h3c/story/chunk-edit`.
   - Invalid `visual_boxes` (e.g., `> 8` boxes, invalid `intent`, zero visible keyframes) raises `StudioError(code='invalid_arguments')` client-side without hitting the host.
2. `test_mcp_lock_to_boxes_requires_change_box_and_clears_on_false`:
   - `h3_timeline_edit` `add_patch` with `visual_boxes` containing a `"change"` box and `lock_to_boxes=True` calls `POST /h3c/patches/mask-from-boxes` with project `settings.width` / `settings.height` and saves the returned `spatial_mask` onto the patch.
   - Calling `add_patch` / `update_patch` with `lock_to_boxes=True` and only `"keep"` boxes (or on `audio_patch`) raises `StudioError(code='invalid_arguments')`.
   - Calling `update_patch` with `lock_to_boxes=False` (without a new `spatial_mask`) on a box-locked patch clears `spatial_mask` to `None` while preserving `visual_boxes`.

- [ ] **Step 2: Run MCP tests to verify they fail**

Run: `uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -p test_visual_boxes_mcp.py -v`
Expected: FAIL (`TypeError: unexpected keyword argument 'visual_boxes'`).

- [ ] **Step 3: Implement MCP tools, `coverage.json` classification, docs, and skills**

- Update `h3_continuity/agent_api/coverage.json`: add `"POST /h3c/patches/mask-from-boxes": {"status": "mcp_covered", "tools": ["h3_timeline_edit"]}`.
- Update `mcp_adapter/src/h3c_mcp/tools/story.py` and `mcp_adapter/src/h3c_mcp/tools/timeline.py` (pure-stdlib validation helper shared in `mcp_adapter`, zero ComfyUI/`torch`/`av`/Pillow imports).
- Update `docs/MCP.md`, `guide/automation/mcp.md`, `guide/build/video-editing.md`, `guide/build/prompts.md`, `guide/story/writer.md`, `skills/h3-continuity-editing/SKILL.md`, and `skills/h3-continuity-story/SKILL.md`.

- [ ] **Step 4: Run all required repository verification suites (`AGENTS.md`)**

Run:
```sh
python -m unittest discover -s tests -t . -p test_mcp_coverage_guardrail.py -v
node tests/run.mjs
uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v
uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site
```
Expected: All four commands exit `0` with zero failures or MkDocs warnings.

- [ ] **Step 5: Commit**

```bash
git add h3_continuity/agent_api/coverage.json mcp_adapter/ docs/MCP.md guide/ skills/
git commit -m "feat(mcp,docs): add visual_boxes parity, mask-from-boxes route coverage, and user guides"
```
