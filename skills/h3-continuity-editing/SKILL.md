---
name: h3-continuity-editing
description: Use when non-destructively editing H3 Timeline clips, regenerating part of a clip instead of a full clip, or debugging clip-edits-1 — including [In, Out] ai_chunk patches, audio_patch (CPU mute/duck or Arm D ai_audio_only), keyframe_chunk still fixes (Fix Still Frame, retouched still, MiniMaxH3AddGuide), trim_in/trim_out, slip/slide, razor split (S), Branch-from-Frame, Freeze Frame, comping takes (Add to Comp), 1..6 multi-take batching, Instant/GPU Flatten (Bake edits), Edits on Clip N, PatchInspector, and chunk AI Assist.
---

# Non-destructive clip editing & surgical chunk patching (`clip-edits-1`)

Edit rendered clips in place without wasting GPU on full-clip regenerations or breaking downstream continuations. All editing state lives cleanly alongside the base take and composites in pure PyAV (`stacks.py`).

## Data model & strict invariants

- **Feature flag & fields:** Set `"requires": ["clip-edits-1"]` whenever any clip uses `trim_in`, `trim_out`, `source_take`, `source_box`, `freeze`, or `patches[]`, or when `timeline.markers[]` is non-empty. All coordinates (`trim_in`, `trim_out`, `in_frame`, `out_frame`) are 24 fps indices in the base take's space (`0 <= trim_in < trim_out <= rendered_frames`). Editing fields are excluded from `layout_key()` (and raw `box.start` is excluded unless locked `audio_clips`/`timed_text`/`video_slices` shift relative to the clip), so trimming, comping, bypassing, or marking never invalidates renders.
- **Authoritative take truth (`manifest["patches"]`):** Rendered patch takes live in `manifest["patches"]` (stem `patch@<id>`, history in `takes/patch@<id>_<ts>/`). **NEVER** persist `active_take` on `box.patches[]` (`parse_patches` strips it). `source_take` is exclusively for immutable pinned take IDs (split right-halves, `freeze`, promoted `kind: "take"` lanes, and split-straddling patch copies).
- **Disjoint active patches & `base_take` staleness:** Active patches (`bypass: false`) on one clip MUST have non-overlapping `[in_frame, out_frame)` spans; bypassed patches may overlap for instant A/B compare, and un-bypassing auto-bypasses overlapping active lanes. Every rendered AI patch (`ai_chunk`, `keyframe_chunk`, `ai_audio_only`) records `base_take`; if the host clip's active take changes, mismatched AI patches auto-bypass as stale with a one-click re-render action (`kind: "take"` and CPU `mute`/`duck` stay active).
- **Hard architectural boundaries:**
  - Keep `h3_continuity/layers.py` (`box.layers[]` / `video-layers-1`) separate and never overload it (`stacks.py` composites legacy `layers` first, then active `patches[]`).
  - Noise masks are **strictly binary `0.0` / `1.0`** — never use fractional `denoise_mask < 1.0` (`KSamplerX0Inpaint` blends clean original latents every step and kills edits).
  - `replacement.UNAVAILABLE = True` stays permanently disabled (forward-causal H3 snaps on diverging cross-cut replacement poses).

## Visual AI chunk patches (`kind: "ai_chunk"` — Arm A)

- **Exact 17f zero-VAE dual-end pins:** Clip-local `[in_frame, out_frame)` maps to saved-run latent space `L = context_frames + f` (`total_l = 17T + 5`) and snaps to `prefix_start_l % 17 == 0`, `edit_start_l = 17q + 5`, `edit_end_l = 17r`, and `<Video 1>` ref slice `ref_start_l % 17 == 0` (`17k + 5` length) with zero VAE re-encode on both ends (`h3-continuity-timing`).
- **Full-clip vs windowed execution:** Clips with `total_l <= 362f` (`max_frames`) output `[0..total_l)` in one drop-in `VAEDecode` + upscale/RIFE/HDR pass (eliminating causal-VAE and cross-VAE color seams). Clips `> 362f` run windowed `[prefix_start_l..suffix_end_l)` (tracked via `patch_origin_frame`) and splice into full latents/video.
- **`@chunk` reference & loosening:** `@chunk` binds `<Video 1>` to the original chunk latent slice, shifting wired external `@video1..2` to `<Video 2..3>` (`@video1` silently aliases `@chunk` only when no external videos are wired). Set `ref_mode: "no_video_ref"` (`loosen_ref`) to drop `@chunk` for major motion or lip-sync rewrites.
- **Modes, fades, protection & refs:** Choose `exit_mode`: `"keep_ending"` (dual-pinned for in-place wardrobe/lighting/face/prop fixes; default `fade_out: 4`) or `"continue_to_end"` (prefix-only through clip end for major blocking/action rewrites; zero exit snap). `audio_mode` defaults to `"keep_original"` (toggle `"regenerate"` for video+audio); `fade_in`/`fade_out` span `0..12` frames. `H3C_ContinuityProtection` stays **enabled** for visual patches (rooted at the host clip's base segment); Studio `pictures[]` (`@image17+`) and `voice_clips` (`@audio4+`) load automatically even when referenced solely inside the patch prompt (`h3-continuity-references`).

## Audio-only range patches (`kind: "audio_patch"`)

| Mode | Compute | Behavior & invariants |
| --- | --- | --- |
| `mute` / `duck` | CPU (`< 1 s`, zero GPU) | `gain_db` clamped `[-60, 12]` (default `-12` dB); 20 ms raised-cosine ramps (edge-aware: skipped cleanly at clip start/end); zero-reencode video packet stream-copy; never stale on base take switches. |
| `ai_audio_only` (Arm D) | GPU T2VA (`~2x` faster) | Freezes video (`video_mask = 0`) and sets `audio_mask = 1` strictly on saved-run 40 Hz ticks `[floor((ctx+in)*40/24), ceil((ctx+out)*40/24))`. `H3C_ContinuityProtection` passes through; lazy `H3C_SaveSegment` omits `images`/`guide_frames` (skips `VAEDecode`/upscale/RIFE) and stream-copies video packets. Decodes via stashed raw `audio_vae` (bypassing `VAEDecodeAudio`'s `std*5` limiter) or lazily requests `VAEDecodeAudio` fallback, then 20 ms raised-cosine splices into original audio. Auto-bypasses on `base_take` mismatch. |

See `h3-continuity-sound` for timeline `audio_clips`, `in_full_video`, and unified `base_start` on trimmed clips.

## Keyframe-first surgical still fix (`kind: "keyframe_chunk"`)

1. `POST /h3c/patches/extract-frame` extracts clip-local frame `k` via pure PyAV (handles 24/48/72 fps and archived `source_take`).
2. **Fix Still Frame** calls `POST /h3c/stills/prepare` with `target: {kind: "patch_frame", patch, frame, source_file}`, pinning the extracted frame as `<Picture 1>` in `H3C_MiniMaxH3ImageStill` or custom pixel still workflows — or upload a retouched PNG via `POST /h3c/stills/import`.
3. Renders with Arm A + `MiniMaxH3AddGuide` anchored at `(context_frames + guide_frame) - output_start_l`; when `H3C_ContinuityProtection` is active, capstone suppression ensures the keyframe guide owns the target pose.

## NLE operations, comping, batching, bridges & Flatten

- **Trim, Slip & Slide:** Edge-dragging a rendered clip updates `trim_in`/`trim_out` without re-rendering (in `tracks` mode, left-trim advances `box.start` by `Δtrim_in`). `Shift+Drag` on a trimmed body **slips** the window; on a shared trimmed seam **slides** `A.trim_out`, `B.trim_in`, and `B.start` together. Modifying a continuing clip's tail emits reversible soft `seam_warnings` without flipping downstream `cut: false` (`H3C_Timeline` carries continuation latents + guide directly from `trim_out` or tail-patched footage; see `h3-continuity-joins`).
- **Razor Split (`S`), Branch, Freeze & Promote:** `S` splits mid-clip via immutable `source_take` (zero disk copy; pins straddling patches via `source_take`; preserves `exact: true` on cut-converted continuing clips so frames never snap away). **Branch-from-Frame** trims at playhead (snapping to zero-VAE carry end unless `exact`) and appends a `cut: false` follower. **Freeze Frame** inserts a CPU hold clip (`freeze: {source_take, source_frame, frames}`). **Promote Patch to Clip** splits around `[in, out)` into an independent clip. `project_store.referenced_takes()` protects all `source_take`, freeze, patch, and checkpoint takes from take GC/deletion.
- **Take comping & multi-take batching (`1..6`):** **Add to Comp** promotes any saved take as `kind: "take"` (`source_take`, zero GPU render). Batching `1..6` takes (whole clip, layer, or patch) pre-allocates unique 64-bit seeds, sends `rebuild` approval receipt on **run 0 only**, and sets `defer_full_video: true` on runs `0..count-2` so full video rebuilds once at the end.
- **Unblocked Insertion Bridges:** Bridges now work beside trimmed, split, exact-length, outdated (`kept`), patched, and stacked clips (`visible_frames >= 5`, tracking `before_edge_digest`/`after_edge_digest` staleness, with **AI Draft Bridge** via `/h3c/story/bridge-draft`). Cross-cut `[In, Out]` selections auto-route to the seam's Bridge panel (`h3-continuity-joins`).
- **Two-tier Flatten (`POST /h3c/timeline/flatten` / Studio `Bake edits`):** Any active unrendered AI draft **blocks** flatten so drafts are never lost (render, bypass, or delete it first). When all active spans are on-grid, unfaded, have intact matching-shape latents, and have no mute/duck/freeze/layers, **Instant Flatten** runs synchronous lossless CPU latent + packet stitching; otherwise **GPU Flatten** queues a 0-step passthrough (`H3C_ContinuityProtection` passthrough) encoding `stack@<clip>.mp4` + waveform through Video/Audio VAE into real first-class `.safetensors`.

## Standalone `Generate Text` chunk AI Assist & Studio UI map

- **Multimodal AI Assist (`POST /h3c/story/chunk-edit`):** Wire native ComfyUI `TextGenerateV2` (or compatible LLM) directly to `H3C_Timeline.text_generator` — zero `H3C_Story` node needed (`examples/h3c_timeline_generate_text_editing.json`). `H3C_ChunkMediaSource` feeds `(IMAGE, AUDIO)` with automatic CLIP-family routing (`chunk_media_mode`: `"auto"`, `"video_audio"` for Gemma 4 non-31B, `"video"` for Qwen 3.5/3.8, `"keyframes"` for Qwen3-VL / Gemma 4 31B / unknown / HTTP; `h3-continuity-story`). Multi-turn chat returns `{prompt, exit_mode, audio_mode, loosen_ref, note}` and **never** auto-queues GPU renders.
- **Studio UI quick map:** Persistent SVG transport bar inside the Timeline panel (`Space` play/pause across tabs, `J`/`K`/`L` shuttle, `I`/`O` In/Out, `←`/`→` ±1f, `Shift+←/→` ±17f, `S` razor split, `M` markers), `24px` ruler with draggable playhead scrubber, collapsible `Edits on Clip N` tray (`Original clip`, `+ Layer take`, eye bypass, `Bake edits`), and tabbed `PatchInspector` (`Edit | Settings | Takes`). Managed Project API (`/h3c/api/v1`) stays frozen for patches/flatten (`h3-continuity-api`).
