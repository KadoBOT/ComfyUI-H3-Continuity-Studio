---
name: h3-continuity-editing
description: Use when non-destructively editing H3 Timeline clips, regenerating part of a clip instead of a full clip, or debugging clip-edits-1 — including [In, Out] ai_chunk patches, audio_patch (CPU mute/duck or Arm D ai_audio_only), keyframe_chunk still fixes (Fix Still Frame, retouched still, MiniMaxH3AddGuide), Stage visual_boxes & lock_to_boxes, bidirectional Generative Extend (extend_clip head/tail), trim_in/trim_out, slip/slide, razor split (S), Branch-from-Frame, Freeze Frame, comping takes (Add to Comp), 1..6 multi-take batching, Instant/GPU Flatten (Bake edits), NLE export, and chunk AI Assist.
---

# Non-destructive clip editing & surgical chunk patching (`clip-edits-1`)

Edit rendered clips in place without wasting GPU on full-clip regenerations or breaking downstream continuations. Editing state lives alongside the base take and composites in pure PyAV (`stacks.py`).

## Data model & strict invariants

- **Feature flag & fields:** Set `"requires": ["clip-edits-1"]` whenever any clip uses `trim_in`, `trim_out`, `source_take`, `source_box`, `freeze`, or `patches[]`, or `timeline.markers[]` is non-empty. Coordinates are 24 fps indices in base-take space (`0 <= trim_in < trim_out <= rendered_frames`). Editing fields are excluded from `layout_key()` (and `box.start` unless locked `audio_clips`/`timed_text`/`video_slices` shift relative to the clip), so trimming/comping/bypassing/marking never invalidates renders.
- **Authoritative take truth (`manifest["patches"]`):** Patch takes live in `manifest["patches"]` (`patch@<id>`, history in `takes/patch@<id>_<ts>/`). **NEVER** persist `active_take` on `box.patches[]` (`parse_patches` strips it). `source_take` is solely for immutable pinned take IDs (split right-halves, `freeze`, promoted `kind: "take"` lanes, split-straddling patch copies).
- **Disjoint active patches & `base_take` staleness:** Active patches (`bypass: false`) on one clip MUST have non-overlapping `[in_frame, out_frame)` spans; bypassed patches may overlap for A/B compare, and un-bypassing auto-bypasses overlapping lanes. Rendered AI patches (`ai_chunk`, `keyframe_chunk`, `ai_audio_only`) record `base_take` and auto-bypass as stale when the host take changes (`kind: "take"` and CPU `mute`/`duck` stay active).
- **Hard boundaries:** Keep `h3_continuity/layers.py` (`box.layers[]` / `video-layers-1`) separate (`stacks.py` composites legacy `layers` first, then active `patches[]`). Noise masks are **strictly binary `0.0` / `1.0`** (never fractional `denoise_mask < 1.0`). `replacement.UNAVAILABLE = True` stays disabled.

## Visual AI chunk patches (`kind: "ai_chunk"` — Arm A)

- **Exact 17f zero-VAE dual-end pins:** Clip-local `[in_frame, out_frame)` maps to latent space `L = context_frames + f` (`total_l = 17T + 5`) and snaps to `prefix_start_l % 17 == 0`, `edit_start_l = 17q + 5`, `edit_end_l = 17r`, and `<Video 1>` ref slice `ref_start_l % 17 == 0` (`17k + 5` length) with zero VAE re-encode on both ends (`h3-continuity-timing`).
- **Full-clip vs windowed:** Clips with `total_l <= 362f` (`max_frames`) output `[0..total_l)` in one drop-in `VAEDecode` + upscale/RIFE/HDR pass (no cross-VAE seams). Clips `> 362f` run windowed `[prefix_start_l..suffix_end_l)` (`patch_origin_frame`) and splice into full latents/video.
- **`@chunk` & loosening:** `@chunk` binds `<Video 1>` to the original chunk slice, shifting external `@video1..2` to `<Video 2..3>` (`@video1` aliases `@chunk` only when no external videos are wired). Set `ref_mode: "no_video_ref"` (`loosen_ref`) to drop `@chunk` for major motion, object removal, or lip-sync rewrites.
- **Modes, fades, protection & refs:** `exit_mode`: `"keep_ending"` (dual-pinned in-place fixes; default `fade_out: 4`) or `"continue_to_end"` (prefix-only through clip end for major blocking rewrites). `audio_mode` defaults to `"keep_original"` (or `"regenerate"`); `fade_in`/`fade_out` span `0..12f`. `H3C_ContinuityProtection` stays enabled (rooted at host clip's base segment); `pictures[]` (`@image17+`) and `voice_clips` (`@audio4+`) load automatically even when referenced only in the patch (`h3-continuity-references`).
- **Stage `visual_boxes`, `lock_to_boxes` & `spatial_mask`:** `ai_chunk`/`keyframe_chunk` accept optional `visual_boxes` (`1..8` normalized `[0,1]` keyframed boxes: `{id, intent: "change"|"keep", note?, keyframes: [{frame, bbox, visible}]}` — burned onto Vision AI inputs only, never H3 pixels), `lock_to_boxes` (bool, default `false`), and `spatial_mask: {file, feather_px, invert, bbox?, keyframes?}` (`POST /h3c/patches/mask-upload` / `h3_upload_media(kind="mask")` or compiled from `"change"` boxes via `POST /h3c/patches/mask-from-boxes`). In `h3_timeline_edit`, `lock_to_boxes=true` without explicit `spatial_mask` auto-compiles `spatial_mask` (rejects `"keep"`-only or `audio_patch`); `false` clears it while keeping `visual_boxes`. Diffusion stays binary; `stacks.py` Gaussian-feathers (`0..128px`) in native `yuv420p`/`yuv420p10le`. Active masked patches require **GPU Flatten**.

## Audio-only range patches (`kind: "audio_patch"`)

| Mode | Compute | Behavior & invariants |
| --- | --- | --- |
| `mute` / `duck` | CPU (`< 1 s`) | `gain_db` clamped `[-60, 12]` (default `-12` dB); 20 ms raised-cosine ramps (edge-aware); zero-reencode video stream-copy; never stale on base-take switches. |
| `ai_audio_only` (Arm D) | GPU T2VA (`~2x` faster) | Freezes video (`video_mask = 0`), masks 40 Hz ticks `[floor((ctx+in)*40/24), ceil((ctx+out)*40/24))`. `H3C_ContinuityProtection` passes through; lazy `H3C_SaveSegment` omits `images`/`guide_frames` and stream-copies video. Decodes via raw `audio_vae` or `VAEDecodeAudio` fallback with 20 ms cosine splice. Auto-bypasses on `base_take` mismatch. |

See `h3-continuity-sound` for `audio_clips`, `in_full_video`, and `base_start` on trimmed clips.

## Keyframe-first surgical still fix (`kind: "keyframe_chunk"`)

1. `POST /h3c/patches/extract-frame` extracts clip-local frame `k` via PyAV (24/48/72 fps and `source_take`).
2. **Fix Still Frame** persists ordered `keyframe_guides` (`[{frame, image, retouch_prompt}, ...]`) on the patch (legacy `guide_frame`/`keyframe_image` normalize on load). `POST /h3c/stills/prepare` with `target: {kind: "patch_frame", patch, frame, source_file}` pins the extracted frame as `<Picture 1>` in `H3C_MiniMaxH3ImageStill` or custom still workflows (or upload via `POST /h3c/stills/import`).
3. Renders Arm A + `MiniMaxH3AddGuide` at `(context_frames + frame) - output_start_l` (deduplicating colliding `minimax_keyframes`, recording `guide_frames`); `H3C_ContinuityProtection` capstone suppression lets guides own target poses.

## NLE operations, comping, batching, bridges & Flatten

- **Trim, Slip & Slide:** Edge-dragging updates `trim_in`/`trim_out` without re-rendering (`tracks` left-trim advances `box.start` by `Δtrim_in`). `Shift+Drag` **slips** a trimmed body or **slides** a shared seam (`A.trim_out`, `B.trim_in`, `B.start`). Trimming a continuing tail emits soft `seam_warnings` without flipping `cut: false` (`h3-continuity-joins`).
- **Bidirectional Generative Extend (`extend_clip` — Head & Tail):** Over `h3_timeline_edit` (`op: "extend_clip"`, `direction: "head"|"tail"`, `delta_frames`, `snap_mode: "grid"|"exact"`, `ripple`), reveals handles first. Beyond rendered bounds (`generative_extend.py`), `"tail"` plans a `17k+5`/`17k` continuation (`22f`/`39f` + BigVGAN `halo_ticks`); `"head"` on fresh clips freezes opening `22f`/`39f` tokens at suffix (`video_mask = 0`) and stitches losslessly, shifting patches/memories by `+17j` and rippling downstream.
- **Razor Split (`S`), Branch, Freeze & Promote:** `S` splits via `source_take` (zero disk copy; pins straddling patches; keeps `exact: true`). **Branch-from-Frame** trims at playhead and appends a `cut: false` follower. **Freeze Frame** inserts a CPU hold (`freeze: {source_take, source_frame, frames}`). **Promote Patch to Clip** splits around `[in, out)` and detaches `prompt_spec`. `project_store.referenced_takes()` protects pinned takes from GC.
- **Structured `prompt_spec`, 2-axis camera picker, Detach & Convert:** `prompt_spec` v1 (`structured-prompts-1`) shows read-only compiled `Raw text`, pairs up to 2 orthogonal moves across 30 archetypes + 12 Combos in Visual Camera Picker, and converts legacy clips via `h3_prompt_convert` (`h3_timeline_edit` `set_prompt_spec`/`patch_prompt_spec`/`detach_prompt_spec`).
- **Comping & batching (`1..6`):** **Add to Comp** promotes any take as `kind: "take"` (zero GPU). Batching `1..6` pre-allocates unique 64-bit seeds, sends `rebuild` on run 0 only, and sets `defer_full_video: true` on `0..count-2`.
- **Bridges & Flatten (`POST /h3c/timeline/flatten` / `Bake edits`):** Insertion bridges work beside edited clips (`visible_frames >= 5`, **AI Draft Bridge** `/h3c/story/bridge-draft`); cross-cut `[In, Out]` routes to Bridge (`h3-continuity-joins`). Active unrendered AI drafts **block** flatten. **Instant Flatten** runs lossless stitch on-grid without fades/masks/mute/duck/freeze/layers; otherwise **GPU Flatten** queues a 0-step passthrough into `.safetensors`.

## AI Assist, NLE Export, Mastering & MCP map

- **Multimodal AI Assist (`POST /h3c/story/chunk-edit`):** Wire `TextGenerateV2` to `H3C_Timeline.text_generator`. `H3C_ChunkMediaSource` feeds `(IMAGE, AUDIO)` (burning `annotations_json` onto video frames when `visual_boxes` are present) by CLIP family (`chunk_media_mode`: `"auto"|"video_audio"|"video"|"keyframes"`; `h3-continuity-story`). Pass `visual_boxes` via `h3_story_draft(kind="chunk_edit", ...)` (anti-leak guards keep `"Box #N"` / coordinates out of H3 prompts). Returns `{prompt, exit_mode, audio_mode, loosen_ref, note}` without auto-queuing GPU.
- **NLE Export (`POST /h3c/timeline/export-nle` / `h3_timeline_export_nle` / `Export NLE`):** Exports non-destructive timelines to Resolve/FCP/Premiere/Avid/OTIO as `.fcpxml`, `.otio`, `.edl`, or `.zip` (`+ .srt + manifest + optional include_media`).
- **Mastering (`h3_timeline_build_video`):** Opt-in `color_match` (`"off"|"scene_lock"|"seam_grade"`), `loudness_preset` (`"off"|"streaming_-14lufs"|"broadcast_-23lufs"|"cinema_-27lufs"`, ITU-R BS.1770-4 `-1.0 dBTP`), `balance_clips`, and `declick_seams`.
- **Studio UI & MCP map:** SVG transport bar (`Space`, `J`/`K`/`L`, `I`/`O`, `,`/`.`, `<`/`>`, `[`/`]`, `P` seam loop, `?` palette, `S`, `M`, `Shift+F`), `Edits on Clip N` tray, `Export NLE`, `PatchInspector` (`Edit | Settings | Takes`). MCP: `h3_timeline_edit`, `h3_story_draft`, `h3_extract_frame`, `h3_view_image`, `h3_import_video`, `h3_render_video`, `h3_timeline_flatten`, `h3_timeline_build_video`, `h3_timeline_export_nle`, `h3_takes_clear`, `h3_takes_delete`. Managed API stays frozen (`h3-continuity-api`).
