# Stage Bounding-Box Visual Feedback for `Revise clip with AI` & `Edit range` — Design

**Date:** 2026-12-29
**Scope:** Project (shared keyframable Stage bounding-box overlay, Vision AI visual-feedback pipeline for `Revise clip with AI` and `Edit range → AI Assist`, optional 1-click `spatial_mask` bridge in `Edit range`, and full MCP + docs parity)

---

## Intent & Why

When MiniMax H3 renders a clip with a visual mistake—such as spawning an unwanted foreground duplicate of a character who was supposed to stand two blocks down under a streetlamp—text-only revision breaks down in two ways:

1. **In `Revise clip with AI`**, the AI currently never sees the clip's own rendered video (only text, Cast references, and the *preceding* clip's final frame). If the prompt text already says *"just one guy two blocks down"*, a text-only model has no idea the render spawned a second giant figure on the near-left sidewalk or why (e.g., binding a close-up Cast `@imageN` reference sheet plus close-readable stubble/hood descriptors).
2. **In `Edit range` (`Visual AI` and `Fix frame`)**, **AI Assist** sends unmarked video/keyframes to the Vision AI while **Spatial mask** (`Edit mask on Stage`) is a separate bitmap painting tool that AI Assist never sees and that currently lacks UI controls for moving-camera keyframes (even though `h3_continuity/patches.py` and `h3_continuity/stacks.py` already support keyframed affine `spatial_mask`).

Drawing numbered, color-coded bounding boxes (`#1`, `#2`, …) directly over the Stage video solves both flows with one unified "try before locking" workflow:
- Every drawn box immediately gives the Vision AI concrete visual grounding (via annotated keyframes or annotated video frames) so the director can point at `#1` (*remove duplicate*) and `#2` (*keep only this distant silhouette*) without describing pixel coordinates in prose.
- Inside **Edit range**, the director can first try an unmasked AI-drafted prompt or flip a single toggle (**"Lock pixels outside Change boxes"**, off by default) to compile their red **Change** box(es)—including moving-camera keyframes—directly into `patch.spatial_mask` without redrawing anything.

### Empirical Findings from Pre-Design Spike
A throwaway spike against a real 192-frame dolly/pan street clip (`qwen3.8-flash-next-iq3_s` on local Basalt `:8080`) established four constraints baked into this design:
1. **Annotated PNG keyframes vs. raw `video_url` on HTTP backends:** Local HTTP servers like Basalt on Windows reject raw `video_url` MP4 payloads when shared FFmpeg DLLs (`avformat-*.dll`) are absent, whereas 1–3 annotated PNG keyframes succeeded reliably in 10–38s (~485 tokens per 768px frame). Conversely, ComfyUI's native `Generate Text` path (`H3C_ChunkMediaSource`) passes decoded RGB `[T, H, W, 3]` tensors directly with zero external FFmpeg DLL dependency.
2. **Visual grounding surfaces root causes text-only misses:** Seeing red `#1` (foreground-left duplicate) alongside green `#2` (distant silhouette) let the Vision AI immediately diagnose both the conflicting close-up `@imageN` Cast binding and close-readable descriptors on `<Subject 2>`.
3. **Anti-leak guardrails are mandatory:** Without explicit instructions, a Vision AI drafting an `Edit range` prompt can literally write `"remove the hooded man inside Box #1"` into the MiniMax H3 prompt—even though H3 never sees the boxes.
4. **Camera motion & temporary occlusion separate callouts from masks:** On a dolly/pan shot, a target moves substantially across `[0, 192)` and can be temporarily occluded by a passing foreground character (`f96`). Single-frame boxes must stay zero-friction for AI callouts, while multi-frame keyframes + an *"occluded / hidden here"* state handle moving cameras and occlusions cleanly.

---

## Goals, Non-Goals, and Anti-Goals

### Goals
- Provide one shared, letterbox-accurate Stage bounding-box overlay (`web/h3c_stage_annotations.mjs`) mounted in `Studio.stage` (`web/h3c_studio.mjs`), launched from both **Revise clip with AI** (`web/h3c_timeline_editor.mjs`) and **Edit range** (`Visual AI` and `Fix frame` in `web/h3c_patch_inspector.mjs`).
- Support 1–8 numbered, intent-typed bounding boxes (`#1`..`#8`) with drag/resize handles, `change` (red) vs. `keep` (green) intent toggle, optional short inline note (`<= 200` chars), zero-friction single-frame creation, automatic keyframing when dragged/resized on another frame, linear `[x, y, w, h]` interpolation, and a per-keyframe *"Hidden / occluded here"* toggle.
- Give **Revise clip with AI** (`POST /h3c/story/expand` → `story_writer.expand_clip`) access to the current clip's rendered media (native take or `source_take`) and the same `Vision input` selector (`Auto | Keyframes | Video | Video+Audio`) already used in **Edit range → AI Assist**.
- Burn visible `#N` rectangles and corner pill badges onto media sent to the Vision AI across both paths:
  - **Keyframes route** (`story_backend.sample_chunk_keyframes` / HTTP vision backends / Qwen3-VL / Gemma 4 31B / API LLMs): extract user-keyframed frames + boundary context, burn `#N` boxes, and attach labeled images (with graceful fallback to annotated PNG keyframes if an HTTP backend rejects an explicit `Video` `video_url` request).
  - **Native ComfyUI Video / Video+Audio route** (`H3C_ChunkMediaSource` in `h3_continuity/chunk_media_nodes.py`): burn interpolated visible `#N` boxes directly onto the decoded `[T, H, W, 3]` RGB frame tensor.
- Enforce strict anti-leak prompt rules + post-parse check so `"Box #N"` / coordinates never enter MiniMax H3 prompts, and instruct `expand_clip` to drop conflicting close-up `@imageN` bindings when visual feedback reveals a foreground clone of a distant figure.
- Provide a **"Lock pixels outside Change boxes"** toggle (off by default) in **Edit range** (`ai_chunk` and `keyframe_chunk`) that compiles red `"change"` box(es) (ignoring `"keep"` boxes) and their keyframes into Studio's existing `patch.spatial_mask` via `POST /h3c/patches/mask-upload`, keeping the existing Brush/Eraser/Upload mask UI available under a collapsible **Advanced brush mask** section.
- Maintain full MCP, coverage, docs, and shipped end-user skill parity per `AGENTS.md` and `.agents/skills/h3-mcp-parity/SKILL.md`.

### Non-Goals
- No polygons, freehand arrows, or automated optical-flow / SAM object tracking in v1 (manual 1-to-N frame keyframes with linear interpolation handle dolly/pan camera motion cleanly).
- No Stage bounding-box drawing on unrendered clips in v1 (`(our call)`: unrendered clips have no rendered Stage video and continue using text-only **Revise clip with AI**).
- No Stage bounding-box overlay on `Audio`-only patches (`audio_patch`) or `Join & Bridge` seam panels in v1 (`(our call)`).

### Anti-Goals
- **Never** draw or burn colored bounding boxes onto pixels sent to MiniMax H3 (`@chunk` `<Video 1>`, `<Picture N>`, or `Fix frame` guide stills).
- **Never** allow `"Box #1"`, `"box 2"`, `"bounding box"`, or `[x=...]` coordinate strings to leak into compiled MiniMax H3 video prompts.
- **Never** introduce a new `timeline.requires` feature flag that forces older versions of H3 Continuity Studio to open projects read-only.
- **Never** compute pointer coordinates against the outer `.h3cx-stage` container instead of the actual rendered `<video>` content rectangle (which causes coordinate drift on 9:16 vertical, 1:1, or letterboxed/pillarboxed aspect ratios).

---

## Constraints

- **Backwards compatibility:** Existing projects, workflows, manifests, `H3C_ChunkMediaSource` callers, and `spatial_mask` patches must continue working unchanged. Adding `annotations_json` to `H3C_ChunkMediaSource` must be an optional trailing input (`default="", optional=True`) and included in `fingerprint_inputs` and `validate_inputs` so `test_node_lifecycle_contract.py` and `test_chunk_media_routing.py` remain green.
- **Adapter isolation (`AGENTS.md`):** Never import ComfyUI, `torch`, `folder_paths`, or `av` inside `mcp_adapter/`. Keep `h3c-mcp` startup resilient when ComfyUI is offline.
- **Pure-Python / headless-testable modules:** Box normalization, interpolation, and mask-keyframe affine math in `web/h3c_timeline_model.mjs`, `web/h3c_stage_annotations.mjs`, and `h3_continuity/patches.py` must remain runnable under Node (`node tests/run.mjs`) and standard Python `unittest` without requiring a live browser or ComfyUI GPU.
- **XSS safety:** All user-entered box notes and AI captions rendered in DOM must use `textContent` / `setText` (never `innerHTML`).
- **Existing `spatial_mask` engine reuse:** Do not alter `h3_continuity/latents.py`, `h3_continuity/stacks.py`, or `h3_continuity/timeline_node.py` masking semantics; compile `visual_boxes` into the exact `spatial_mask` schema already validated by `h3_continuity/patches.py`.

---

## Approaches Considered

1. **Approach 1 — Shared Single-Frame Callout Overlay (AI Guidance Only)**
   - Adds a lightweight Stage box overlay that sends annotated frame(s) to `Revise clip with AI` and `Edit range → AI Assist`, leaving `PatchInspector`'s existing `Spatial mask` tool completely separate.
   - *Trade-offs:* Smallest UI scope, but leaves two redundant Stage drawing tools in `Edit range` and forces users to redraw boxes by hand (without moving-camera keyframes) whenever they decide to pixel-lock a region.
2. **Approach 2 — Unified Keyframable Stage Boxes: AI Feedback + Optional 1-Click Pixel Lock *(Chosen)***
   - One shared, letterbox-accurate Stage box overlay across `Revise clip with AI` and `Edit range`, supporting fast single-frame callouts, optional multi-frame keyframes + occlusion toggles, adaptive Vision AI delivery (`Keyframes` / `Video` / `Video+Audio`), and a 1-click **"Lock pixels outside Change boxes"** toggle in `Edit range` compiling red boxes into Studio's existing keyframed `spatial_mask`.
   - *Trade-offs:* Slightly richer Stage overlay UI (handles, keyframe chips, occlusion toggle, mask compiler), but directly serves the "try before locking" workflow, unlocks Studio's already-built keyframed `spatial_mask` backend, and eliminates duplicate Stage drawing tools.
3. **Approach 3 — Persistent Top-Level Timeline Markup Track (Boxes + Arrows + Freehand Sketches)**
   - Persists vector markup tracks as a new top-level timeline feature with a new `requires` flag across Story, Timeline, and Scene Map.
   - *Trade-offs:* Over-engineered for fixing clips, breaks backwards compatibility with older Studio builds via a new `requires` flag, and freehand arrows/sketches cannot cleanly compile to `spatial_mask`.

**Decision:** User approved **Approach 2**.

---

## Decided Behavior & Our Calls

### Decided by User
- Draw bounding boxes over the Stage video in both **Revise clip with AI** and **Edit range** to provide visual feedback on what should change (or stay).
- Support **"try before locking"** (test AI prompt revision / unmasked patch first, or opt into pixel-locking in `Edit range`) and allow passing either **annotated frame image(s)** or **annotated video** to the Vision AI.
- Proceed with **Approach 2** (unified keyframable Stage boxes with AI feedback + optional 1-click `spatial_mask` compilation).

### Our Calls *(confirm or adjust during review)*
1. **Box data schema & limits (`(our call)`):**
   - Up to **8 boxes** per clip/patch (`id`: integer `1..8`, displayed as `#1`..`#8`).
   - Each box has:
     ```json
     {
       "id": 1,
       "intent": "change",
       "note": "remove duplicate hooded man",
       "keyframes": [
         { "frame": 136, "bbox": [0.238, 0.222, 0.120, 0.530], "visible": true },
         { "frame": 191, "bbox": [0.130, 0.215, 0.135, 0.570], "visible": true }
       ]
     }
     ```
   - `intent`: `"change"` (red `#FF3B30`, default) or `"keep"` (green `#22C55E`).
   - `note`: trimmed string, `<= 200` chars, optional (`""`).
   - `keyframes`: non-empty list sorted strictly ascending by integer clip-local 24 fps `frame` (duplicate frames rejected; at least one keyframe must have `visible: true`); `bbox` is `[x, y, w, h]` normalized to `[0, 1]` with `w >= 0.01`, `h >= 0.01`, `x + w <= 1`, `y + h <= 1`. Frame bounds: `[trim_in, trim_out)` (or `[0, rendered_frames)` when untrimmed) for `Revise clip with AI`, `[in_frame, out_frame)` for `Edit range`.
2. **Interpolation & occlusion rules (`(our call)`):**
   - Evaluating a box at clip-local frame `f`:
     - Before `keyframes[0].frame`: clamp to `keyframes[0]` (if `visible` is false, box is hidden).
     - After `keyframes[-1].frame`: clamp to `keyframes[-1]` (if `visible` is false, box is hidden).
     - Between adjacent keyframes `k0` and `k1` (`k0.frame <= f < k1.frame`):
       - If `k0.visible` is `false`: box is **hidden** across `[k0.frame, k1.frame)` (occlusion hold-forward until the next `visible: true` keyframe).
       - If `k0.visible` is `true` and `k1.visible` is `true`: linearly interpolate `[x, y, w, h]` with `t = (f - k0.frame) / (k1.frame - k0.frame)`.
       - If `k0.visible` is `true` and `k1.visible` is `false`: hold `k0.bbox` until `k1.frame` (so the box stays locked onto the target right up to the occlusion frame, then hides cleanly at `k1.frame`).
3. **Persistence & Undo/Redo (`(our call)`):**
   - **Revise clip with AI:** `visual_boxes` live in transient per-clip UI session state inside `TimelineEditor` (keyed by `box.id`, kept across revision iterations until the user clicks **Clear boxes** or switches projects, and cleared automatically if the clip's active render changes). They are NOT saved onto `timeline.boxes[*]` so clip JSON stays clean and zero new `requires` flags are needed.
   - **Edit range:** Persist optional `patch.visual_boxes` on `ai_chunk` and `keyframe_chunk` patches in `h3c_timeline_model.mjs` and `h3_continuity/patches.py` (covered by existing `clip-edits-1` flag, full Undo/Redo). When a patch's `[in_frame, out_frame)` is trimmed/moved or its host clip is split, rebase/clamp `visual_boxes[*].keyframes` identically to `spatial_mask.keyframes` (dropping keyframes outside the new span only if another remains, or clamping a single-keyframe box into the new `[in_frame, out_frame)`). Strip `visual_boxes` when converting a patch to `audio_patch`.
4. **Scope exclusions for v1 (`(our call)`):**
   - Disabled (hidden or tooltip-disabled) on unrendered clips in **Revise clip with AI** (since there is no rendered video on Stage to draw over).
   - Not mounted on `audio_patch` or `Join & Bridge` seam panels in v1.
5. **HTTP `Video` / `Video+Audio` mode behavior (`(our call)`):**
   - `resolve_chunk_media_mode` remains unchanged for `auto` and `keyframes` on HTTP vision backends (resolving to **Annotated PNG Keyframes** so existing route-preview tests and Basalt Windows work reliably out of the box).
   - When the caller explicitly selects `chunk_media_mode == "video"` or `"video_audio"` on an HTTP backend (for either annotated or unannotated requests), `story_backend.generate_text` encodes a **silent** 8 fps H.264 MP4 (long side `<= 768px`, even dimensions, via PyAV—no `.safetensors` AAC audio muxing on HTTP `video_url` in v1) and sends it as a `video_url` data URL; if the server returns an HTTP 4xx error rejecting video input (e.g., Basalt missing `avformat-*.dll` or a provider without `video_url` support), Studio automatically falls back to **Annotated PNG Keyframes** and records the fallback reason in `media_route.reason` (shown in the live route caption).
6. **When `Revise clip with AI` attaches clip media & single-image node precedence (`(our call)`):**
   - In `expand_clip` (`POST /h3c/story/expand`), attach the target clip's rendered media **only when `visual_boxes` is non-empty**. Leaving non-boxed `Revise clip with AI` text-only keeps existing revision latency/token cost, `settings.pictures = False` behavior, `ALLOWED_CHUNK_MEDIA_MODES` (no new `"off"` enum value), and existing `expand_clip` tests 100% unchanged.
   - When `visual_boxes` is non-empty on a single-image ComfyUI node (`TEXTGEN_SINGLE_IMAGE_CLASSES`, e.g., legacy `TextGenerate`), the annotated clip keyframe **preempts** Cast/previous-clip caller images so the Vision AI always receives the director's boxed frame instead of dropping it (`0 chunk keyframes sent`).
7. **Source video alignment for patched/trimmed clips (`(our call)`):**
   - **Edit range:** Because `H3C_Timeline._render_ai_chunk_patch` and `spatial_mask` always operate on the host clip's raw `base_entry`, opening **Draw boxes on Stage** inside `PatchInspector` switches Stage preview to the raw base take (if a stacked composite was playing) and restores the previous Stage view when closed. Both the Stage overlay and `draft_chunk_edit` annotate `base_entry` over `[in_frame, out_frame)`, guaranteeing 1:1 pixel alignment between drawn boxes, Vision AI frames, and compiled `spatial_mask`.
   - **Revise clip with AI:** Rewrites the whole clip from scratch, so Stage keeps showing the clip's active displayed video (stacked composite if active patches exist, else `base_entry`) over its visible `[trim_in, trim_out)` span, and `expand_clip` resolves that same active displayed video (falling back to `base_entry`) so what the user sees on Stage is exactly what the Vision AI receives.
8. **`Lock pixels outside Change boxes` & single-source-of-truth host mask compilation (`(our call)`):**
   - Store `patch.lock_to_boxes` (optional boolean, default `false`) on `ai_chunk` and `keyframe_chunk` patches so Studio knows whether `patch.spatial_mask` is synced from `visual_boxes` versus manually painted/uploaded in **Advanced brush mask**.
   - Place the canonical mask compiler **once** on the host backend (`h3_continuity/visual_boxes.py`, exposed via new route **`POST /h3c/patches/mask-from-boxes`**) so both the Studio browser UI (`PatchInspector`) and `mcp_adapter` (`h3_timeline_edit`) produce byte-identical masks with zero duplicated rasterization math and zero imaging dependencies in `mcp_adapter/`:
     - Request: `{ "visual_boxes": [...], "width": int, "height": int, "in_frame": int, "out_frame": int, "feather_px": float (default 16), "invert": bool (default false) }`.
     - Ignores `"keep"` boxes completely (returns HTTP 400 if no `"change"` box exists).
     - **Single `"change"` box, all keyframes visible:** Rasterizes `keyframes[0].bbox` onto a grayscale PNG at `width × height`, saves it under `output/h3_previews/` (reusing `patch_mask_upload`'s safe storage naming), and returns `spatial_mask` with `bbox`, `feather_px`, `invert`, and exact affine `keyframes: [{frame, tx, ty, sx, sy, rot_deg: 0}]` matching `stacks._affine_mask_coefficients`:
       - `sx = w_i / w_0`, `sy = h_i / h_0`
       - `tx = (cx_i - W/2) - sx * (cx_0 - W/2)`
       - `ty = (cy_i - H/2) - sy * (cy_0 - H/2)`
     - **Multiple `"change"` boxes or any `visible: false` occlusion keyframe:** Samples keyframes (all authored keyframe frames; plus intermediate frames every 4 frames across any span where 2+ `"change"` boxes move simultaneously, capped at 24 PNGs per patch), rasterizes the union of currently visible `"change"` boxes (or an all-black PNG on fully occluded frames), saves each distinct PNG under `output/h3_previews/`, and returns `spatial_mask.keyframes` using each keyframe's `file` override (`tx=0, ty=0, sx=1, sy=1, rot_deg=0`), which `patches.resolve_spatial_mask_at_frame` already evaluates with zero backend latent-engine changes.
   - In Studio (`PatchInspector`): when `lock_to_boxes` is toggled ON—or when `"change"` boxes or `feather_px` edit while ON—Studio calls `POST /h3c/patches/mask-from-boxes` (on toggle, on overlay close / **Done**, and before **Render patch** if dirty) and writes the returned `spatial_mask` onto the patch. Toggling `lock_to_boxes` OFF sets `patch.spatial_mask = null` while preserving `patch.visual_boxes`. Painting or uploading a custom mask in **Advanced brush mask** sets `patch.lock_to_boxes = false` so box edits don't overwrite a custom painted mask.
   - In MCP (`h3_timeline_edit` `add_patch` / `update_patch`): when `lock_to_boxes=True` and `visual_boxes` contains at least one `"change"` box (and the caller did not pass an explicit custom `spatial_mask`), `h3_timeline_edit` resolves clip `width`/`height` from the project `settings` and calls `POST /h3c/patches/mask-from-boxes` automatically before saving the document so `h3_render_video` and `h3_stills_generate` immediately honor `lock_to_boxes=True`. When `lock_to_boxes=False` is passed explicitly without a new `spatial_mask` on an existing box-locked patch, `spatial_mask` is cleared to `null`.
   - When `lock_to_boxes` is ON and `ref_mode` is still `"video_ref"`, Studio displays a concise inline tip noting that for object removal, ticking **"Allow major motion or lip-sync changes (drop `@chunk` video lock)"** in **Settings** helps prevent `<Video 1>` from re-introducing the removed object inside the box.
9. **Spatial mask padding option (`(our call)`):**
   - Keep `feather_px` (default `16`, matching existing `Spatial mask` control) exposed right beside the **"Lock pixels outside Change boxes"** checkbox; no extra padding slider in v1 (users can drag the box slightly wider if they want extra halo, and `feather_px` softens edges cleanly).
10. **Stage overlay conflict resolution (`(our call)`):**
    - Only one Stage overlay may be open at a time (opening the box overlay closes any open Advanced brush mask overlay and vice versa; switching inspected clip/patch or closing the inspector cleanly unmounts the overlay).

---

## Architecture & Exact Component Design

### 1. Shared Stage Bounding-Box Overlay (`web/h3c_stage_annotations.mjs`)
- **Mount & Letterbox Geometry:**
  - Mounts inside `Studio.stage` (`web/h3c_studio.mjs`) with an SVG/HTML interactive layer positioned to the **exact rendered `<video>` content rectangle** computed from the active `video:not(.h3cx-live)` element inside `Studio.screen`:
    - Read `rect = video.getBoundingClientRect()`, `stageRect = stage.getBoundingClientRect()`, `vw = video.videoWidth`, `vh = video.videoHeight`.
    - Compute `object-fit: contain` rendered width/height and `(offsetX, offsetY)` within `stage`, updating dynamically via `ResizeObserver` on `stage`/`video` and `loadedmetadata`.
    - All pointer drags and resize handles normalize strictly to `[0, 1]` inside that content rectangle, clamping `w >= 0.01`, `h >= 0.01`, `0 <= x <= 1 - w`, `0 <= y <= 1 - h`.
- **Interactive Controls (floating top toolbar + interactive boxes):**
  - Floating toolbar pinned to the top of the Stage overlay:
    - Intent preset for new boxes: **Change** (red `#FF3B30`, default) | **Keep** (green `#22C55E`)
    - Selected box controls: toggle selected box's **Change / Keep**, inline **Note** input (`maxlength="200"`), **Hide at fN** (`visible: false` toggle for occlusion), **Delete keyframe** (when parked on a non-sole keyframe), **Delete box**, **Clear all**, and **Done** (`Esc`).
    - Scrubbing & stepping stay live while the overlay is open: the bottom Timeline transport (`Play/Pause`, `−1f`, `+1f`, scrubber, `J/K/L`, `←/→`) continues to work so the user can pause at `f0`, draw `#1`, scrub to `f96` and click **Hide at f96**, scrub to `f191` and drag `#1` into position!
  - On-canvas box visuals:
    - Solid colored border (`#FF3B30` for `change`, `#22C55E` for `keep`), subtle translucent fill (`rgba(..., 0.12)`), filled top-left pill badge `#1` (plus truncated note preview if set), 8 resize handles (4 corners + 4 edges) on the selected box, and keyframe diamond indicators when parked on an authored keyframe.
    - When a box is hidden/occluded at the current playhead frame (`visible === false`), show a faint dashed ghost outline only when that box is selected (so the user can unhide or re-keyframe it), and never render it on unselected frames or in exported AI media.
  - Pure exported helpers (unit-tested in Node without DOM):
    - `normalizeVisualBoxes(rawBoxes, { minFrame, maxFrame, strict })`
    - `evaluateBoxAtFrame(box, frame)` → `{ visible, bbox, isKeyframe }`
    - `upsertBoxKeyframe(box, frame, { bbox, visible })`
    - `computeVideoContentRect(stageRect, videoRect, videoWidth, videoHeight)` → letterbox-accurate `{ left, top, width, height }` inside `Studio.stage`.

### 2. Entry Points in Studio Inspectors
- **`Revise clip with AI` (`web/h3c_timeline_editor.mjs` & `web/h3c_studio.mjs`):**
  - Inside `this.reviseDetails` (`Revise clip with AI` collapsible section on the clip's **Prompt** tab):
    - Add a compact visual-feedback row (enabled whenever the selected clip has rendered media):
      - **Draw boxes on Stage** toggle button (shows live count badge, e.g. `Boxes (2)` when boxes exist), plus **Clear** button when non-empty.
      - Compact **Vision input** `<select>` (`Auto | Keyframes | Video | Video+Audio`) matching `PatchInspector`'s `CHUNK_MEDIA_MODES` and showing a subtle resolved route caption when available.
      - Compact list of active box chips (`#1 Change · f191 · "remove duplicate"`, `#2 Keep · f191`) where clicking a chip seeks the Stage playhead to that box's first keyframe and selects it, with inline `×` delete.
    - When **Apply change** runs:
      - Passes `visualBoxes` and `chunkMediaMode` through `action: 'revise'` → `host.runStoryExpand(boxId, { ..., visualBoxes, chunkMediaMode })` → `POST /h3c/story/expand`.
      - Allows running **Revise clip with AI** even if the main text input is blank **provided** at least one drawn box has a non-empty `note` (`(our call)`: synthesizes a clean default instruction like `"Apply the visual feedback indicated in the drawn boxes."`).
- **`Edit range` (`web/h3c_patch_inspector.mjs`):**
  - Inside the **Edit** tab for `ai_chunk` and `keyframe_chunk` patches:
    - Replace the top-level **Spatial mask** card with a unified **Visual boxes & region lock** card placed right above/adjacent to **AI Assist**:
      - **Draw boxes on Stage** button (with box count badge), box summary chips (click to seek/select, edit note/intent/delete), and **Clear boxes**.
      - **"Lock pixels outside Change boxes"** checkbox (disabled with tooltip when no `"change"` box exists; off by default) + inline **Feather px** numeric input (`0..128`, default `16`).
      - Inline tip when locked + `ref_mode === 'video_ref'`: *"Tip: For object removal, enable 'Allow major motion or lip-sync changes' in Settings so `@chunk` doesn't re-draw the removed object."*
      - Collapsible `<details>` **Advanced brush mask** holding the existing `Edit brush mask on Stage`, `Brush / Eraser / Rectangle`, `Brush px`, `Invert`, `Upload mask`, `Save mask`, and `Clear mask` controls (auto-expanded when a patch has a custom non-box `spatial_mask`).
    - When **Ask AI** runs in **AI Assist**, sends `patch.visual_boxes` in the `POST /h3c/story/chunk-edit` payload alongside `chunk_media_mode`.
    - Allows **Ask AI** with an empty text box if at least one box has a `note` (`(our call)`).
    - Also fix `Edit range`'s existing `pointOf` coordinate mapping inside `Advanced brush mask` to share the same letterbox-accurate video content rect helper (`(our call)`).

### 3. Backend Annotation, Validation & Prompting (`h3_continuity/`)
- **Shared Validation & Geometry Module (`h3_continuity/visual_boxes.py`, pure Python + Pillow only — zero `torch`/ComfyUI imports at module import time):**
  - `validate_visual_boxes(raw_boxes, *, min_frame=0, max_frame=None)` — mirrors `web/h3c_stage_annotations.mjs` validation rules strictly (max 8 boxes, unique `id` `1..8`, `intent` in `("change", "keep")`, `note <= 200` chars, strictly ascending integer `keyframes[*].frame`, valid normalized `[x, y, w, h]`, at least one visible keyframe).
  - `evaluate_box_at_frame(box, frame)` — exact 1:1 mirror of JS interpolation & occlusion hold-forward.
  - `render_boxes_on_pil_image(img, visual_boxes, frame)` — draws crisp anti-aliased colored outlines (`#FF3B30` for `change`, `#22C55E` for `keep`, stroke proportional to `min(w, h)`) and filled corner pill badges `#1`, `#2` onto a copy of `img` (never mutating source frames).
  - `format_visual_boxes_prompt_block(visual_boxes, *, fps=24)` — renders the compact structured text summary of each box (`#N`, `CHANGE`/`KEEP`, keyframe timestamps & normalized coordinates, and `note`) for the Vision AI user prompt.
  - `has_leaked_box_reference(text)` & `strip_leaked_box_references(text)` — detects/cleans leaked `"Box #1"`, `"box 2"`, `"bounding box"`, or `[x=...]` tokens in generated H3 prose.
  - `rebase_visual_boxes_for_range(visual_boxes, in_frame, out_frame)` — called from `h3_continuity/patches.py` (mirroring `spatial_mask.keyframes` rebasing).
  - `compile_visual_boxes_to_spatial_mask(visual_boxes, *, width, height, in_frame, out_frame, feather_px=16, invert=False, output_dir)` — single canonical host-side compiler invoked by `POST /h3c/patches/mask-from-boxes` (used identically by `PatchInspector` and `mcp_adapter`'s `h3_timeline_edit`).
- **`h3_continuity/patches.py`:**
  - Normalize, validate, and preserve optional `visual_boxes` and `lock_to_boxes` on `ai_chunk` and `keyframe_chunk` patches inside patch validation; strip on `audio_patch`; include neither in latent cache invalidation unless `spatial_mask` itself changed (changing AI feedback boxes without locking pixels never invalidates already-rendered patch takes!).
- **`h3_continuity/chunk_media_nodes.py` (`H3C_ChunkMediaSource`):**
  - Append optional trailing input `io.String.Input("annotations_json", default="", optional=True)` to `define_schema()`.
  - Include `annotations_json` (validated via `visual_boxes.validate_visual_boxes` when non-empty) in `validate_inputs()` and `fingerprint_inputs()` (so changing boxes busts ComfyUI's node cache for `H3C_ChunkMediaSource`!).
  - In `execute()`, when `annotations_json` is non-empty, burn the interpolated visible boxes for each timeline frame `f` (`start + idx`) onto each RGB frame in `stacked` before converting to `images_tensor`.
- **`h3_continuity/story_backend.py` & `h3_continuity/llm.py`:**
  - Extend `_parse_chunk_media` / `chunk_media` dict to accept optional `"visual_boxes"` list.
  - In `sample_chunk_keyframes(chunk_media, ...)`:
    - When `visual_boxes` is non-empty, choose `frame_indices` as the sorted, deduplicated union of every user-authored visible keyframe frame inside `[start_frame, end_frame)` (supplemented by `start_frame`/`end_frame - 1` up to `keyframe_count` if fewer than 2 frames are authored, capped at `max_frames` / `MAX_TEXTGEN_IMAGES`).
    - Burn visible boxes onto each decoded frame via `visual_boxes.render_boxes_on_pil_image(img, boxes, timeline_idx)` **before** thumbnailing to `PICTURE_SIDE` and include box IDs in the PNG cache filename hash so annotated vs. clean keyframes never collide in `temp/h3c_chunk_keyframes/`.
  - In native ComfyUI `Generate Text` (`_build_textgen_prompt`): when `route_mode in ("video", "video_audio")` and `chunk_spec["visual_boxes"]` is non-empty, pass serialized `annotations_json` to `H3C_ChunkMediaSource.inputs`.
  - In HTTP vision path (`story_backend.py` + `llm.py`):
    - On `Auto` or `Keyframes`, send annotated PNG keyframes via existing `image_url` data URLs.
    - When the caller explicitly requests `chunk_media_mode == "video"` or `"video_audio"` on an HTTP backend (annotated or unannotated), encode a silent 8 fps H.264 MP4 (`<= 768px` long side, even width/height) via PyAV and send a `video_url` content part in `llm._openai`; if the HTTP server returns a 4xx error rejecting video input (e.g. missing FFmpeg DLLs on Basalt), catch it, fall back cleanly to PNG keyframes, and record the fallback in `media_route`.
  - In single-image ComfyUI nodes (`TEXTGEN_SINGLE_IMAGE_CLASSES`): when `chunk_spec["visual_boxes"]` is non-empty, prioritize the annotated clip keyframe ahead of caller images so it is never dropped by the single image slot limit.
- **`h3_continuity/story_writer.py` & `h3_continuity/routes.py`:**
  - **`POST /h3c/patches/mask-from-boxes` (`routes.py`):** Compiles `visual_boxes` (`intent == "change"` only) into grayscale PNG(s) under `output/h3_previews/` and returns `{ "ok": true, "spatial_mask": ... }` for both `PatchInspector` and `mcp_adapter`.
  - **`expand_clip` & `start_expand` (`POST /h3c/story/expand`):**
    - Accept optional `visual_boxes` and `chunk_media_mode`.
    - When `visual_boxes` is non-empty and the target clip has rendered media (preferring the active stacked composite if patches are applied, else `_resolve_clip_base_entry` for native segments or split `source_take` clips): validate box frames against `[trim_in, trim_out)` (or `[0, rendered_frames)`), build a `chunk_media` spec spanning that visible range with `visual_boxes` attached, and route it through `_call_backend(..., chunk_media=chunk_media, chunk_media_mode=req_mode, media_route_out=media_route)`. Return `media_route` in the expand result payload. When `visual_boxes` is empty/omitted, keep `expand_clip` behavior unchanged (no clip media attached).
    - Append `format_visual_boxes_prompt_block(visual_boxes)` to `user_parts`.
    - Add system rules:
      1. **Anti-leak:** Never write `"Box #N"`, `"box N"`, `"bounding box"`, or normalized coordinates in `prompt_spec` or `prompt`; describe locations in natural cinematography terms.
      2. **Foreground-clone Cast unbinding:** When visual feedback flags an unwanted close/midground duplicate of a character intended to be only a distant silhouette, omit that character's close-up `@imageN` from `subject_definitions[*].sources` (or omit them from `subject_definitions` and `cast`, describing only a tiny distant silhouette in `shots`).
    - In `_needs_clip_retry`: if `visual_boxes` was supplied and `has_leaked_box_reference(compiled_prompt)` is true, trigger the existing retry pass with an explicit reminder to replace box labels with natural scene locations, and strip any residual box token on fallback.
  - **`draft_chunk_edit` (`POST /h3c/story/chunk-edit`):**
    - Accept optional `visual_boxes` (defaulting to `patch.get("visual_boxes")` when `patch_id` is passed and `visual_boxes` is omitted).
    - Attach `visual_boxes` to `chunk_media`, append `format_visual_boxes_prompt_block(visual_boxes)` to `user_parts`, enforce the same anti-leak system rule + retry/strip check, and let the assistant mention in `note` (and `loosen_ref`) when locking pixels outside `Change` boxes + dropping `@chunk` is recommended for object removal.

---

## MCP, Coverage & Docs Parity (`AGENTS.md` / `h3-mcp-parity`)

1. **HTTP Routes & `h3_continuity/agent_api/coverage.json`:**
   - Reuses existing `mcp_covered` routes `POST /h3c/story/expand`, `POST /h3c/story/chunk-edit`, and `POST /h3c/patches/mask-upload`.
   - Adds one new host route **`POST /h3c/patches/mask-from-boxes`**, classified in `h3_continuity/agent_api/coverage.json` as `"status": "mcp_covered", "tools": ["h3_timeline_edit"]` (and declared in `h3_timeline_edit`'s `@studio_tool(..., routes=[...])` decorator so bidirectional coverage parity stays green).
   - `H3C_ChunkMediaSource` is already listed in `coverage.json["nodes"]` (node count remains 29).
2. **MCP Adapter (`mcp_adapter/src/h3c_mcp/tools/`):**
   - `story.py`:
     - Add typed `visual_boxes: list[dict[str, Any]] | None = None` and `chunk_media_mode: Literal['auto', 'video_audio', 'video', 'keyframes'] | None = None` to `h3_story_run` (forwarded for `action='expand'`, validated client-side with zero ComfyUI imports).
     - Add typed `visual_boxes: list[dict[str, Any]] | None = None` to `h3_story_draft` (forwarded for `kind='chunk_edit'`).
   - `timeline.py`:
     - Validate and persist optional `visual_boxes` and `lock_to_boxes` on `ai_chunk` and `keyframe_chunk` patches inside `h3_timeline_edit` (`add_patch` / `update_patch`), rejecting them cleanly on `audio_patch`.
     - When `lock_to_boxes=True` is set with `visual_boxes` (and no explicit `spatial_mask` override), call `POST /h3c/patches/mask-from-boxes` with the project's `settings.width` / `settings.height` to populate `patch.spatial_mask` automatically before saving (keeping `mcp_adapter/` 100% free of ComfyUI/`torch`/`av`/Pillow).
3. **Docs & Shipped End-User Skills:**
   - Sync `docs/MCP.md` and `guide/automation/mcp.md` with the new `visual_boxes` / `chunk_media_mode` parameters on `h3_story_run`, `h3_story_draft`, and `h3_timeline_edit`.
   - Update `guide/build/video-editing.md`, `guide/build/prompts.md`, and `guide/story/writer.md` with Stage bounding-box visual feedback and the 1-click pixel-lock workflow.
   - Update `skills/h3-continuity-editing/SKILL.md` and `skills/h3-continuity-story/SKILL.md` so agent workflows know how to pass `visual_boxes` cleanly.

---

## Left to the Builder

- Exact CSS styling, SVG/DOM handle layout, keyboard accessibility (`aria-label`, focus states, arrow-key nudging), and canvas DPR scaling inside `web/h3c_stage_annotations.mjs`.
- Internal structuring of `h3_continuity/visual_boxes.py` and the exact font/badge sizing formula for burning `#N` labels onto frames so badges stay legible at both 640p and 4K and never clip outside image bounds.
- Exact deduplication/hashing strategy for temporary annotated keyframes and multi-keyframe union mask uploads (avoiding redundant re-uploads when unchanged).
- Full test matrix covering JS unit tests (`tests/web/`), host Python unit/route tests (`tests/python/`), MCP adapter parity & validation tests (`mcp_adapter/tests/`), guardrail suites (`test_mcp_coverage_guardrail.py`, `test_node_lifecycle_contract.py`, `test_documentation.py`), and strict MkDocs build.
