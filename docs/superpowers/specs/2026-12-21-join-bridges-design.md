# Join Bridges — Unified FLF2VA Insert & Zero-Time In-Place Transitions

**Date:** 2026-12-21
**Branch:** `feat/join-bridges` (stacked on `feat/visual-camera-picker` @ `8290b98`)
**Status:** Design Specification (Approved Direction: Approach A + Spike Option 1 — Unified FLF2VA Engine)
**Scope:** Backend timeline schema & validation, shared FLF2VA conditioning/media/audio engine, multi-track output, Studio UI + movement-only Visual Camera Picker reuse, Managed API `/h3c/api/v1`, MCP tools, docs & shipped skills.

---

## 1. Intent & Why

Creators assembling multi-clip stories in H3 Continuity Studio frequently cut between two separately rendered or imported clips (`Clip A` and `Clip B`) whose framing, camera trajectory, lighting, or visual elements do not naturally match. Today, the Studio offers only one working transition tool:

- **Latent-carry `insert` bridge (`h3_continuity/bridges.py:541-557`):** Pure T2VA (`Slots("t2va", ...)`) pinned between `C` carried frames of `A` and `E` frozen frames of `B`, adding `12 / 29 / 46` frames to total runtime. It works well for smooth latent blends on matching scenes, **but**:
  1. It always lengthens the timeline, breaking locked audio tracks and beat-synced edits (`dialogue.lock_conflicts`, `h3_continuity/dialogue.py:329-355`).
  2. Pure T2VA latent carry fights large visual jumps across mismatched scenes and cannot be steered cleanly by exact endpoint frames + visual camera moves.
- **Legacy `replace` bridge (`h3_continuity/replacement.py:16-17`):** Permanently disabled (`replacement.UNAVAILABLE`) because T2VA dual-end latent pins jumped visibly at boundaries, crashed on imported clips (`store.load_segment_latents`), forbade layered clips, and sat outside `manifest["bridges"]` (missing take history, checkpoints, and Managed API execution).

Meanwhile, the Studio now has two proven primitives — validated empirically on the local RTX 5090 (see §4.2) — that make crisp, fast, seamless transitions practical:
1. **`MiniMaxH3ImageToVideo(first_frame, last_frame)` + 1-frame-per-end trim** (`h3_continuity/conditioning.py:96-108`): Empirically delivers cinematic camera transitions across mismatched scenes in **~31s** (8-step FastH3) with outer-seam MAD (`3.61 / 4.94`) beating natural intra-clip motion and zero duplicate endpoint frames.
2. **Visual Camera Picker (`feat/visual-camera-picker` @ `8290b98`)** (`web/h3c_camera_picker.mjs`, `web/h3c_camera_catalog.mjs`, `h3_continuity/camera_catalog.py`): 24 animated camera-movement archetypes with direction/variant cues, speed, and amplitude controls.

**Join Bridges** unifies all three join strategies under a single first-class `timeline.bridges[]` model and `manifest["bridges"]` storage:
1. **`insert`** — Existing T2VA latent-carry + freeze insertion bridge (preserved 100% backward-compatible).
2. **`flf2va`** — New **Insert FLF2VA Bridge**: extracts `Clip A`'s final visible frame (`A[V_A - 1]`) and `Clip B`'s first visible frame (`B[0]`), runs `MiniMaxH3ImageToVideo` with camera motion and optional CFG=1-safe seam cues between them, trims 1 duplicate endpoint frame from each end (with sample-exact audio alignment), and inserts the unique interior frames at the cut.
3. **`edit`** — New **Zero-Time In-Place Replace Bridge**: keeps total timeline duration and locked audio tracks **unchanged** (`delta_frames = 0`) by taking the last surviving frame of `A` (`A[V_A - left - 1]`) and first surviving frame of `B` (`B[right]`), running the exact same empirically proven **FLF2VA + 1-frame-per-end trim** engine (optionally pinning locked/target/original audio via `latents.pin_target_audio` during sampling), and replacing `[A_end - left, A_end) + [B_start, B_start + right)` cleanly in-place with `N = left + right` unique frames.

---

## 2. Goals, Non-Goals & Anti-Goals

### Goals
- **One unified bridge model** (`timeline.bridges[]`, `manifest["bridges"]`, stem `bridge@<box_id>`) covering `mode: "insert" | "flf2va" | "edit"`, giving all three modes automatic parity with take history (`takes.py`), project checkpoints (`project_store.py`), undo/redo, Managed API planning/execution, and MCP tools.
- **One shared, empirically proven FLF2VA engine** powering both `flf2va` (Insert) and `edit` (Zero-Time In-Place Replace), with `trim_start_frames = 1` eliminating duplicate endpoint frames and keeping video/audio sample-locked at 24, 48, and 72 fps.
- **Exact duration preservation for `edit` bridges:** `durationFrames` and every clip's `start` frame remain bit-identical; locked audio tracks stay sample-locked.
- **Universal clip-source compatibility:** Both `flf2va` and `edit` work seamlessly across native H3 segments, imported external MP4s (`imported-videos-1`), trimmed clips (`trim_in`/`trim_out`), patched clips (`clip-edits-1`), and multi-layer clips (`layers`), reading visible composited frames via `stacks.ensure_clip_stack` + `media._frame_to_rgb`.
- **Movement-only camera picker reuse:** Parameterize `CameraPickerModal` (`modes: ['movement']`) so creators pick from the 24 animated camera-movement cards + direction/speed/amplitude without duplicating catalog data or GIFs.
- **Non-destructive A/B comparison and revert:** `bypass: true` toggles a rendered bridge out of full-video playback without deleting its rendered take; deleting the bridge archives its take to `takes/`.
- **Full multi-track, Managed API v1 & MCP parity:** Visible bridge diamonds and spanning edit brackets in both legacy `this.trackEl` and multi-track `TrackEditor`, full `track_output.edit_list()` splicing, Managed API `selection.kind == "bridges"` + `overlay: true` / `action: "bypassed"`, typed MCP operations (`upsert_bridge`/`remove_bridge`), updated `h3_story_draft`, docs, and `skills/h3-continuity-joins/SKILL.md`.

### Non-Goals
- **No new ComfyUI nodes or workflow JSON files.** All three modes execute inside the existing `H3C_Timeline -> Sampler -> VAEDecode/VAEDecodeAudio -> H3C_SaveSegment` graph.
- **No cross-track overlap transitions.** Cross-lane blends remain owned by `overlap_switches` / `OverlapInspector`; Join Bridges operate strictly on abutting same-track cut seams (`previous_index(parsed, idx)` where `is_fresh(parsed, idx)` is true).
- **No reviving legacy `mode: "replace"`.** Legacy `"replace"` stays read-only/disabled behind `replacement.UNAVAILABLE` so older timeline files parse safely without corruption.
- **No spliced-cut `<Video 1>` REF2VA or Arm-A dual-end latent pinning for `edit` bridges.** Empirically rejected by the RTX 5090 spike (§4.2).
- **No external FFmpeg CLI subprocesses or JS bundlers.** Media decode/splice/encode remains pure PyAV (`av`); frontend remains vanilla ES modules with `node tools/module_versions.mjs --write`.
- **No automatic rendering on AI Draft.** `AI Draft Bridge` strictly populates `bridge.prompt` and never auto-queues GPU renders.

### Anti-Goals
- **Do not emit `lint_screen_fx`-banned tokens** (`lens flare`, `light leak`, `flicker`, `overlay`, `vignette`, `grain`, etc.) in any `seam_mode` preset or drafted bridge prompt.
- **Do not center-crop mismatched aspect ratios in bridge helpers.** Match the rest of the pipeline (`media._frame_to_rgb`, `crop="disabled"` stretch) so there is zero aspect-ratio jump at cut boundaries on export.
- **Do not couple `mcp_adapter/` to ComfyUI, `torch`, `av`, or `folder_paths`.** Keep `h3c-mcp` startup resilient when ComfyUI is offline.
- **Do not duplicate `manifest["replacements"]` or `replacement_candidates.py` multi-candidate review ceremonies** for `edit` bridges. Take history (`takes.py`) + `bypass` toggle provide clean multi-take A/B review without locking the user behind a mandatory `Confirm region` gate.

---

## 3. Hard Constraints

| Constraint | Value / Rule | Reference |
| --- | --- | --- |
| Frame rate | Strictly `FPS = 24` native timeline clock; output/playback may interpolate to 48/72 fps via `timing.frames_at_fps` | `h3_continuity/timing.py:3-17` |
| H3 Video VAE grid | `FRAME_PER_TOKEN = (1, 4, 4, 4, 4)` (5 tokens = 17 frames). Valid generated run length = `17k + 5` (`22, 39, 56, 73, 90, 107, 124, ..., 362`). Grid-native trimmed FLF2VA interior length = `17k + 3` (`20, 37, 54, 71, 88, 105`). | `h3_continuity/timing.py:5-27`, `h3_continuity/timeline.py:20-27` |
| H3 Audio VAE grid | 40 Hz stereo latent (`[B, 32, 2, T_a]`, 32 kHz decoded waveform). | `h3_continuity/timing.py:4`, `h3_continuity/nodes.py:204-215` |
| Batch size | Strictly `1`. | `h3_continuity/latents.py` |
| Aspect-ratio framing | Stretch to `(width, height)` via `media._frame_to_rgb(..., width, height, color_mod)` (`crop="disabled"`), matching `imported_videos._decode_clip_frames`, `_resolve_bridge_edge`, `media.build_full_video`, and `track_output._track_frames`. | `h3_continuity/media.py:724-741`, `h3_continuity/imported_videos.py:818` |
| Media I/O | Pure PyAV (`av`) only; zero `ffmpeg` subprocess calls. | `h3_continuity/media.py` |
| ComfyUI graph | Zero new ComfyUI nodes (`h3_continuity/extension.py` and `coverage.json["nodes"]` unchanged); zero new workflow JSONs required. | `h3_continuity/extension.py`, `h3_continuity/agent_api/coverage.json` |
| CFG=1 prompt safety | Zero tokens matching `h3_prompt_validate.lint_screen_fx` (16 banned tokens). | `h3_continuity/h3_prompt_validate.py:675-692,819-842` |
| Branch stacking | Stacked on `feat/visual-camera-picker` (`8290b98`) to reuse `web/h3c_camera_catalog.mjs`, `web/h3c_camera_picker.mjs`, `web/assets/camera-moves/*.gif`, and `h3_continuity/camera_catalog.py` without duplication or `?v=` merge conflicts. | `web/h3c_camera_catalog.mjs`, `h3_continuity/camera_catalog.py` |
| MCP & Docs parity | Every HTTP route in `coverage.json`, bidirectional `@studio_tool(routes=...)`, every `Literal` enum documented in `docs/MCP.md`, tool inventory in `guide/automation/mcp.md`, updated `skills/h3-continuity-joins/SKILL.md`. | `AGENTS.md`, `.agents/skills/h3-mcp-parity/SKILL.md` |

---

## 4. Approaches Considered & Empirical GPU Spike Evidence

### 4.1 Architecture Selection (Approach A Selected)

| Criterion | Approach A: Unified Join Bridges (Selected) | Approach B: Separate Spanning Patch Primitive | Approach C: Standalone Bridge-Edit Node & Endpoint |
| --- | --- | --- | --- |
| Data model | Extends `timeline.bridges[]` with `mode: "insert" \| "flf2va" \| "edit"` + unified `manifest["bridges"]` keyed by `before`. | Adds a new top-level `timeline.join_edits[]` array + separate manifest/takes bucket alongside `bridges[]` and `patches[]`. | Adds a new `H3C_JoinBridge` ComfyUI node + standalone HTTP job routes. |
| Takes, checkpoints & undo | **Free** — `takes.py`, `project_store.py`, `timeline_api/service.py`, and `h3_takes_*` already index `manifest["bridges"]` by `before`. | Requires new take bucket, checkpoint copy/restore code, and new `h3_takes_*` target kind. | Breaks single-graph Studio workflow; requires separate workflow templates. |
| Multi-track & Managed API | Cleanly extends `tracks.output_spans()`, `track_output.edit_list()`, `planning.py`, and `NativeJobs._prepare()`. | Duplicates placement, invalidation, and export logic in a second pipeline. | Violates zero-new-nodes constraint and fragments Managed API planning. |
| UX cohesion | One inspector section (`BridgePanel`), one timeline affordance (diamond + optional spanning bracket), instant mode switch between `insert`, `flf2va`, and `edit`. | Forces users to decide between two separate UI concepts ("Bridge" vs "Join Patch") for the same cut point. | Forces users to swap ComfyUI graphs to render transitions. |

### 4.2 Empirical RTX 5090 Feasibility Spike (Why Option 1 — Zero-Time FLF2VA Replace — Was Chosen)

Before locking the `edit` generation engine, we ran an apples-to-apples 4-run GPU spike on the local RTX 5090 (`fastvideo_fasth3_8step_v2_pruned_int8_convrot` + `minimax_h3_ref2v_turbo_8step_v1.0`, `qwen3vl_32b_minimax_h3_int8_convrot`, `832x480`, 24 fps, 8 steps, CFG=1, seed `424242`, 0 `lint_screen_fx` warnings) across a realistic hard cut between two visibly different scenes (`Clip A`: dark neon bar counter, intra-MAD `6.74`, natural left step `6.96`; `Clip B`: bright warm kitchen, intra-MAD `5.07`, natural right step `4.62`; original hard cut MAD `69.13` at `f30->f31`):

| Run | Engine Tested | Gen / Delivered | Left Seam MAD | Right Seam MAD | Mid-Cut Peak MAD (@frame) | Time (warmed) | Visual Inspection Verdict |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Original Cut | `[A_tail \| B_head]` (`N=63`) | — / 63f | `6.96` | `4.62` | `69.13` (`30->31`) | — | Hard cut baseline |
| Run 1 | Spliced `<Video 1>` REF2VA + `AddGuide(0, N-1)`, `auto` | 73 / 63f | `7.45` | `6.20` | **`67.27`** (`30->31`) | `103.0s` | **FAIL** — reproduced exact hard cut at `f30->f31` + `31.7` MAD hop at `br[2->3]` |
| Run 2 | Spliced `<Video 1>` REF2VA + `AddGuide(0, N-1)`, `motion_blur` | 73 / 63f | `7.49` | `6.25` | **`66.96`** (`30->31`) | `103.0s` | **FAIL** — still hard-cut sharp bar `f30` -> sharp kitchen `f31` |
| Run 3 | Spliced `<Video 1>` REF2VA + Arm-A dual-end pins (`C'=E'=22`), `motion_blur` | 107 / 63f | **`38.28`** | `5.15`* | **`70.52`** (`30->31`) | `161.8s` | **FAIL** — still hard-cut at `f30->f31`, severe `38.28` left-seam jump & `42.40` snap jump at `f59->f60` before frozen `E'` |
| **Run 4** | **`FLF2VA` (`MiniMaxH3ImageToVideo(A_last, B_first, 39)`) trimmed 1f/end, `auto`** | **39 / 37f** | **`3.61`** | **`4.94`** | **`38.14`** (`8->9` motion blur) | **`30.8s`** | **PASS** — genuine cinematic motion-blurred whip pan right sweeping bar out left and kitchen in from right; zero duplicate endpoint frames (`MAD > 0` both ends) |

**Decision (Option 1 chosen by user):**
Feeding a spliced hard cut as `<Video 1>` into fast 8-step REF2VA caused H3 to copy `<Video 1>`'s exact cut timestamp instead of inventing a continuous move across it, while Arm-A dual-end pins added outer snap jumps and 5× runtime overhead (`162s` vs `30.8s`). By contrast, **FLF2VA + 1-frame-per-end trim** passed cleanly on the first run (`30.8s`, `3.61 / 4.94` outer seams, smooth whip pan, zero duplicate frames). The user therefore selected **Option 1 (Zero-Time FLF2VA Replace)** over running a speculative multi-ref spike: both `flf2va` (Insert) and `edit` (Zero-Time In-Place Replace) share the single proven FLF2VA + 1f-end-trim engine, differing only in which boundary frames they anchor on (`A[V_A - 1] -> B[0]` vs `A[V_A - left - 1] -> B[right]`), whether they add timeline duration (`+frames` vs `0`), and `edit`'s optional `keep_original` audio pinning/preservation.

---

## 5. Data Model, Schema & Validation Rules

### 5.1 `timeline.bridges[]` Schema

Each item in `timeline.bridges` is uniquely keyed by `"before": <after_box_id>` (the clip immediately after the cut). At most one bridge may exist per cut seam (`before` box id).

```jsonc
// 1. Existing latent-carry insertion bridge (100% backward-compatible)
{
  "before": "b2",
  "mode": "insert",            // default when omitted
  "frames": 29,                // 12 | 29 | 46 (17j - 5)
  "seed": 123456789,
  "prompt": "Smooth slow dolly push as the corridor opens into the plaza.",
  "camera": { ... },           // optional (see 5.2)
  "bypass": false              // optional, default false
}

// 2. New Insert FLF2VA bridge (endpoint-driven, inserts unique interior frames)
{
  "before": "b2",
  "mode": "flf2va",
  "frames": 37,                // presets 20 | 37 | 54 | 71 | 88 (17k + 3), or integer 10..120
  "seed": 123456789,
  "prompt": "Continuous whip-pan right from the dark neon bar into the bright warm kitchen.",
  "camera": {
    "movement_id": "whip-pan",
    "variant_id": "whip-pan-right",
    "movement": "whip pan",
    "direction": "right",
    "speed": "fast",
    "amplitude": "large"
  },
  "seam_mode": "motion_blur",  // "auto" | "motion_blur" | "rack_focus" | "foreground_pass"
  "bypass": false
}

// 3. New Zero-Time In-Place Replace bridge (FLF2VA engine; total timeline duration UNCHANGED)
{
  "before": "b2",
  "mode": "edit",
  "left": 18,                  // >= 1 frame replaced from end of A
  "right": 19,                 // >= 1 frame replaced from start of B; left + right in 10..120 (presets 20|37|54|71|88|105)
  "seed": 123456789,
  "prompt": "Continuous whip-pan right sweeping from the bar into the sunlit kitchen.",
  "camera": {
    "movement_id": "whip-pan",
    "variant_id": "whip-pan-right",
    "movement": "whip pan",
    "direction": "right",
    "speed": "fast",
    "amplitude": "large"
  },
  "seam_mode": "motion_blur",  // default "auto"
  "audio_mode": "keep_original", // "keep_original" (default) | "regenerate"
  "bypass": false
}
```

#### Field Specifications & Defaults

| Field | Applies to | Type / Allowed Values | Default | Notes |
| --- | --- | --- | --- | --- |
| `before` | All | Non-empty `str` (existing `box.id`) | Required | Must have a same-track predecessor (`previous_index(parsed, pos) is not None`) and `is_fresh(parsed, pos)` (`cut: true` or track-fresh). |
| `mode` | All | `"insert" \| "flf2va" \| "edit" \| "replace"` | `"insert"` | `"replace"` remains accepted on parse for legacy timelines, routed to `parsed.replacements`, and stays disabled (`replacement.UNAVAILABLE`). |
| `frames` | `insert`, `flf2va` | `int` | `29` (`insert`), `37` (`flf2va`) `(design call)` | Forbidden on `edit` and `replace`. `insert`: `{12, 29, 46}`. `flf2va`: integer in `[10, 120]` `(design call)` with grid-native UI presets `FLF2VA_BRIDGE_PRESETS = (20, 37, 54, 71, 88)` (`17k + 3`, where `generated = frames + 2` lands natively on `17k + 5` with zero wasted frames). |
| `left`, `right` | `edit` (and legacy `replace`) | `int` | `18, 19` (for default `37f` / `1.54s`) `(design call)` | Forbidden on `insert` and `flf2va`. On `edit`: `left >= 1`, `right >= 1`, and `N = left + right` in `[10, 120]` `(design call)` with grid-native UI presets `EDIT_BRIDGE_PRESETS = (20, 37, 54, 71, 88, 105)` (`17k + 3`, `0.83s`–`4.38s`, where `generated = N + 2` lands natively on `17k + 5`). |
| `seed` | All | `int` in `[0, 2^64 - 1]` | `zlib.crc32(f"bridge:{before}".encode())` | Matches existing `timeline.py:815-819`. |
| `prompt` | All | `str` | `""` | May be empty when authored/staged; rendering requires a non-empty effective prompt (user `prompt`, `camera` selection, or `seam_mode != "auto"`; see §6.4). |
| `camera` | `insert`, `flf2va`, `edit` | `dict \| None` | `None` | Optional structured camera-movement selection (see §5.2). |
| `seam_mode` | `flf2va`, `edit` | `"auto" \| "motion_blur" \| "rack_focus" \| "foreground_pass"` | `"auto"` | Controls optional CFG=1-safe transition cue at the midpoint (see §6.4). Rejected with a clear error if supplied on `insert` `(design call)`. |
| `audio_mode` | `edit` (always `"regenerate"` on `insert`/`flf2va`) | `"keep_original" \| "regenerate"` | `"keep_original"` `(design call)` | On `edit`, `"keep_original"` pins locked/target/original audio via `latents.pin_target_audio` during sampling and plays lossless original audio on export; `"regenerate"` slices the bridge's newly generated audio with 20 ms outer crossfade (see §6.3 & §6.5). On `insert`/`flf2va`, audio is always generated for the newly inserted frames (field omitted or `"regenerate"`). |
| `bypass` | `insert`, `flf2va`, `edit` | `bool` | `false` | When `true`, the bridge definition and rendered take remain saved on disk (`manifest["bridges"]`), but the bridge is excluded from full-video / draft / multi-track assembly so the join plays as the original hard cut (instant A/B check). |

### 5.2 `camera` Object Schema

Normalized against `h3_continuity/camera_catalog.py` (single-source loader for `web/h3c_camera_catalog.mjs`):

```jsonc
{
  "movement_id": "whip-pan",       // optional str: matches catalog.movements[].id when picked from modal
  "variant_id": "whip-pan-right",  // optional str: matches movement.variants[].id
  "movement": "whip pan",          // required non-empty str when camera object is present
  "direction": "right",            // optional str (e.g. "left", "right", "forward", "clockwise", "")
  "speed": "fast",                 // optional: "" | "slow" | "normal" | "fast"
  "amplitude": "large"             // optional: "" | "small" | "normal" | "large"
}
```

- Unknown keys inside `camera` are rejected (clear `BridgeError`).
- If `movement_id` is provided, it must exist in `camera_catalog.load_camera_catalog()["movements"]`; if `variant_id` is provided, it must belong to that movement, and empty `movement`/`direction` default from `variant["cues"]["camera_movement"]` / `variant["cues"]["camera_direction"]`.
- Manual / MCP callers may supply `{ "movement": "dolly in", "direction": "forward", "speed": "slow", "amplitude": "small" }` without knowing `movement_id` / `variant_id`; the UI modal will still highlight the matching card via `matchCameraSelection()`.

### 5.3 Feature Token (`requires`)

- Add `"join-bridges-1"` to `timeline.REQUIRES` (`h3_continuity/timeline.py:46-47`) `(design call)`.
- Written automatically by the serializer (`web/h3c_timeline_model.mjs`) and MCP `upsert_bridge` whenever any bridge uses `mode in ("flf2va", "edit")` or sets `camera`, `seam_mode`, `audio_mode`, or `bypass`.
- Pure legacy `mode: "insert"` timelines do **not** require `"join-bridges-1"`, keeping older saved timelines 100% backward-compatible.

### 5.4 Parsed Representation & Unified Manifest Storage

- **`timeline.py:522-524`:**
  - `parsed.all_bridges` holds all parsed bridge dicts in timeline order.
  - `parsed.bridges` holds all active Join Bridges (`mode in ("insert", "flf2va", "edit")`), excluding legacy `"replace"`.
  - `parsed.replacements` continues to hold only legacy `mode == "replace"` dicts (preserving `replacement.UNAVAILABLE` isolation).
- **Unified `manifest["bridges"]` entry (`h3_continuity/nodes.py:708-757`, `h3_continuity/bridges.py:288-336`):**
  - Every `insert`, `flf2va`, and `edit` bridge saves to `manifest["bridges"]` with `entry["box"] = before`, `entry["stem"] = bridges.stem(before)` (`bridge@<before>`).
  - Existing take archiving (`bridges.archive`), take listing/switching/deletion (`takes.py`), project checkpoint snapshot/restore (`project_store.py:466-495,1243-1262`), and `h3_takes_*` MCP tools work identically for all three modes with zero new manifest buckets.
  - Switching a bridge's mode (e.g. `flf2va` -> `edit`) and re-rendering automatically archives the previous mode's take into `takes/` under `bridge: <box_id>`, letting the creator switch back cleanly at any time.
  - `entry["trim_start_frames"]` (top-level integer, default `0`) is persisted on `entry` and in `entry["timeline"]["trim_start_frames"]`: `1` for both `flf2va` and `edit`, `0` for `insert`.
  - `entry["timeline"]` records:
    ```python
    {
        "bridge": bridge["before"],
        "mode": mode,                                # "insert" | "flf2va" | "edit"
        "layout": plan.layout,                       # digest of mode, frames/(left,right), camera, seam_mode, audio_mode, prompt, seed
        "settings": plan.settings,
        "from": link(b_dir, before, box_id=before_box_id),
        "to": link(a_dir, after, box_id=after_box_id),
        "before_edge_digest": ...,
        "after_edge_digest": ...,
        "played": plan.frames,                       # delivered unique interior frames (frames for insert/flf2va; left+right for edit)
        "trim_start_frames": trim_start_frames,      # 1 for flf2va and edit; 0 for insert
        "left": bridge["left"],                      # edit only
        "right": bridge["right"],                    # edit only
        "audio_mode": bridge["audio_mode"],          # edit only ("keep_original" | "regenerate")
        "pinned_audio_digest": pinned_audio_digest,  # edit + keep_original ONLY when Priority 1 or 2 pinned a timeline audio track
        "splice": splice(...),
        "seed": effective_seed,
        "edited_edge": True,                         # when either side used trimmed/patched/layered/imported footage
    }
    ```
  - **Backward-compatibility note for `bridges.layout()` (`bridges.py:72-73`):** For `mode == "insert"` with no `camera`, `layout()` MUST hash the exact legacy dict `{"prompt": prompt(timeline, bridge), "frames": bridge["frames"], "seed": bridge["seed"]}` so existing rendered `insert` bridges are NOT spuriously invalidated on upgrade. For `flf2va`, `edit`, or `insert` with `camera`, include `mode`, `frames` or `(left, right)`, `camera`, `seam_mode`, `audio_mode`, effective `prompt`, and `seed`. Do **not** include sibling bridges in `layout()` or `key()` so toggling `bypass` or editing a sibling bridge never cascades stale invalidations across unrelated cuts.
  - **Pinned-audio key isolation (`bridges.key()` / `bridges.reason()`):** When `mode == "edit"` and `audio_mode == "keep_original"`, compute `pinned_audio_digest` ONLY if Priority 1 (`H3C_Timeline.pin_target_audio`) or Priority 2 (a `locked: true`, `in_full_video: true` audio track) covers `[cut - left, cut + right)` (see §6.3). When present, include `"pinned_audio_digest"` in `bridges.key()`, `entry["timeline"]`, and `bridges.reason()` (`"the pinned audio track changed"`); when absent (Priority 3 fallback to spliced `A`/`B` clip waveforms, or non-locked BGM tracks), omit it so swapping non-locked BGM never stales visual bridges. `(design call)`

### 5.5 Exact Validation & Edge-Case Rules

1. **Cut-seam precondition (`timeline.py:782-789`):**
   - `previous = rules.previous_index(parsed, position)` must exist (`!= None`).
   - `rules.is_fresh(parsed, position)` must be `True` (`box.cut` or track start with abutting same-track predecessor). Continuing clips continue natively and cannot host a bridge.
   - At most one bridge per `before` box id.
2. **Short clips, surviving boundary frames & cross-bridge non-overlap (`bridges.problem()`):** `(design call)`
   - Let `V_A = rules.visible_frames(parsed, prev_idx)`, `V_B = rules.visible_frames(parsed, index)`.
   - **Per-bridge own minimums:**
     - **`insert`:** Requires `V_A >= 5` and `V_B >= 5` (unchanged, `bridges.py:59-66`).
     - **`flf2va`:** Requires `V_A >= 1` and `V_B >= 1` (anchors on `A[V_A - 1]` and `B[0]`).
     - **`edit`:** Requires `left >= 1`, `right >= 1`, `10 <= left + right <= 120`, and at least 1 surviving untouched boundary frame on each side:
       - Clip `A` survives `[0 .. V_A - left - 1]` -> requires `V_A - left >= 1` (anchor `first_frame = A[V_A - left - 1]`).
       - Clip `B` survives `[right .. V_B - 1]` -> requires `V_B - right >= 1` (anchor `last_frame = B[right]`).
   - **Delivered-span non-overlap across adjacent active (`not bypass`) bridges sharing any middle clip `B`** (with visible length `V_B`):
     - **`edit` (before `B`, takes `right_1`) + `edit` (after `B`, takes `left_2`):** require `V_B - right_1 - left_2 >= 1` (at least 1 untouched surviving frame of `B` between them; `>= 2` when `B` is the final clip with `loop_to_start: true`).
     - **`edit` + latent `insert` sharing clip `B`:**
       - `edit` before `B` (`right_1`) + `insert` after `B`: require `V_B - right_1 >= 5` and cap `insert`'s carried tail `C` to `min(context, canon_floor(V_B - right_1))` so `insert` never carries frames of `B` that `edit` replaced.
       - `insert` before `B` + `edit` after `B` (`left_2`): require `V_B - left_2 >= 5` and cap `insert`'s frozen head `E` to `min(context, canon_floor(V_B - left_2))`.
     - **`edit` + `flf2va` sharing clip `B`:** require `V_B - right_1 >= 1` (when `edit` precedes `B` and `flf2va` follows `B`) and `V_B - left_2 >= 1` (reverse), ensuring `B`'s untouched boundary frame stays owned by neither replaced span.
     - **Decoupled per-bridge rendering:** Because `edit` reads only its own two boundary frames (`A[V_A - left - 1]` and `B[right]`) from `A` and `B`'s base/stacked footage, toggling `bypass` on a sibling bridge never cascades stale invalidations to its neighbor.
     - **Bypassed validation guard:** A bridge with `bypass: true` does not consume surviving frames of `A`/`B` for playback or neighbor checks, but `bridges.problem()` still validates its own `(left, right)` against `V_A`/`V_B` (and checks non-overlap before un-bypassing) so setting `bypass: false` can never crash export.
3. **`loop_to_start` interaction:**
   - Box 0 (`index == 0`) never has `previous_index`, so a bridge cannot sit on the wrap seam between the last clip and box 0.
   - On the final clip (`index == len(boxes) - 1`) when `box.loop_to_start` is `True` (so `loop_trim=True` trims 1 wrap frame from the tail of the final clip in `nodes.ordered_parts:1631-1636` and `track_output.edit_list:80-87`): an `edit` bridge before the final clip requires `V_B - right >= 2` (leaving at least 1 frame after the 1-frame loop wrap trim, so `B[right]` is never the trimmed wrap frame).
4. **Mode-aware `edge_digest()` invalidation window (`bridges.py:130-217`):**
   - Extend `edge_digest(..., window=EDGE_WINDOW)` so callers pass the mode-specific inspection span:
     - **`insert`:** `window = EDGE_WINDOW` (`max(CONTEXT_OPTIONS) = 56`, unchanged).
     - **`flf2va`:** `window = 1` (only the last visible frame `[trim_end - 1, trim_end)` of `A` and first visible frame `[trim_in, trim_in + 1)` of `B` — patches strictly inside the interior of `A` or `B` that do not touch the cut frame will not spuriously invalidate an `flf2va` bridge).
     - **`edit`:** `before` side uses `window = max(EDGE_WINDOW, left + 1)` (covers BOTH the anchor frame `A[V_A - left - 1]` AND the entire replaced tail `[V_A - left, V_A)`); `after` side uses `window = max(EDGE_WINDOW, right + 1)` (covers BOTH the replaced head `[0, right)` AND the anchor frame `B[right]`).
   - Also record `base_video_stamp` / `base_latent` and any active patches/layers overlapping `[edge_start, edge_end)` so regenerating, trimming, patching, or changing layers on either touched edge marks the bridge `edge_stale = True` (`"edge changed"`).
5. **Locked audio tracks (`dialogue.lock_conflicts()`, `h3_continuity/dialogue.py:329-355`):**
   - **Time-inserting bridges (`mode in ("insert", "flf2va")` and `not bypass`):** Blocked when `start < join < end` of any locked audio clip, with updated advice: `"switch this bridge to In-Place Replace (0s) to keep recordings in sync, bypass it, or remove the bridge."`
   - **Zero-time bridges (`mode == "edit"`):** Allowed inside locked audio clips with ZERO lock conflict.
   - **On-screen dialogue warning (non-blocking):** In `bridges.status()` (and UI badge), check `parsed.dialogue.cues` overlapping `[join - left, join + right)` on `before`/`after`. If any overlapping cue has `visibility in ("on_screen", "unknown")`:
     - When `audio_mode == "keep_original"`: emit a non-blocking amber warning badge (`"On-screen dialogue in edit window — original audio is kept and pinned during generation; inspect lip-sync"`).
     - When `audio_mode == "regenerate"`: emit a stronger amber warning badge (`"Dialogue cue overlaps edit window with Regenerate audio — switch to Keep original audio to preserve spoken words"`). `(design call: warn rather than hard-block so users who intentionally want to rewrite a cut line aren't locked out.)`
6. **Imported, trimmed, patched, and layered clips:**
   - Unlike legacy `replace` (`timeline.py:793-797`), **no** ban on `layers`, `imported`, `trim_in`/`trim_out`, `source_take`, `freeze`, or `patches` for `flf2va` or `edit`.
   - Both modes resolve visible frames through `stacks.ensure_clip_stack()` / `_resolve_side()` so every clip type produces exact 24 fps sRGB frames and synchronized waveforms.
7. **Managed API `/h3c/api/v1` contract (`contracts.py`, `planning.py`, `artifacts.py`, `service.py`):** `(design call)`
   - **`contracts.py:162-170` (`bridge` schema `oneOf`):** Accept:
     - `insertion` (`mode: "insert"` or omitted, `frames ∈ {12, 29, 46}`, optional `camera`, `bypass`),
     - `flf2va` (`mode: "flf2va"`, `frames: int 10..120`, optional `camera`, `seam_mode`, `bypass`),
     - `edit` (`mode: "edit"`, `left >= 1`, `right >= 1`, optional `camera`, `seam_mode`, `audio_mode`, `bypass`; `not: {required: ["frames"]}`),
     - `replacing` (legacy `mode: "replace"`, unchanged).
   - **`contracts.py:227-231` (`selection` schema `oneOf`):** Add a third selection branch so Managed API `/plan` + `/jobs` have full parity with native MCP `h3_plan_video`/`h3_render_video`:
     ```python
     _object({"kind": {"const": "bridges"}, "ids": _array(ID, minItems=1, uniqueItems=True), "rerender": BOOL},
             ("kind", "ids"))
     ```
     When `selection.kind == "bridges"`, validate `ids` against known active `parsed.bridges` box IDs (`400 invalid_selection` otherwise); when `selection.rerender` is `True`, add `"bridge:" + box_id` to `forced` so explicit bridge re-renders produce a new take.
   - **`service.py:119-122` (`capabilities()["limits"]`):** Advertise `bridge_modes: ["insert", "flf2va", "edit"]`, `bridge_frames: [12, 29, 46]`, `flf2va_bridge_presets: [20, 37, 54, 71, 88]`, and `edit_bridge_presets: [20, 37, 54, 71, 88, 105]`.
   - **`planning.py:_units()` (`planning.py:185-198`):** Emit one `kind: "bridge"` unit (`id: "bridge:" + after`) per entry in `parsed.bridges` (`insert`, `flf2va`, `edit`), recording `"mode"`, `"bypass"`, `"frames"` (`left + right` for `edit`, `frames` for `insert`/`flf2va`), `"delta_frames"` (`0` for `edit` or `bypass: true`, else `frames`), `"left"`/`"right"` (for `edit`), `"generated_frames"`, `"carried_frames"` (`0` for `flf2va`/`edit`), `"frozen_frames"` (`0` for `flf2va`/`edit`), and `input_sha256` (including `pinned_audio_digest` ONLY when `edit` + `audio_mode == "keep_original"` pins a locked/target audio track; never including sibling bridges).
   - **`planning.py:plan()` (`planning.py:241-293`), `media_units()` (`:14-16`), and `splice_ranges()` (`:19-34`):**
     - **`bypass: true` bridges:** Emit `action = "bypassed"` in `plan.units[]` (unless explicitly targeted by `selection.kind == "bridges"`, which allows rendering a bypassed bridge on demand). Exclude `unit.get("action") == "bypassed"` (and `unit.get("bypass") is True`) from `media_units()` and `splice_ranges()`, preventing `409 native_media_stale` in `artifacts.finalize()` when a bypassed bridge has never been rendered.
     - **Active `edit` bridges (`mode == "edit"`, `not bypass`):** Stay **included** in `media_units()` (so `artifacts.finalize()` verifies and snapshots the bridge's unit artifact with `expected_frames = unit["frames"] = left + right`), emit `{"unit_id": bridge["id"], "range": [offset - bridge["left"], offset + bridge["right"]], "overlay": True, "delta_frames": 0}` in `splice_ranges()`, and contribute **`0` frames** to `total_frames` (`offset` does not advance).
     - **Active `insert`/`flf2va` bridges:** Emit `{"unit_id": bridge["id"], "range": [offset, offset + bridge["frames"]], "delta_frames": bridge["frames"]}` and advance `offset += bridge["frames"]`.
   - **`artifacts.py:144-200` (`finalize`):**
     - Loops over `media_units(job["plan"]["units"])` (skipping `replacement` and `bypassed` bridges; verifying and snapshotting active `edit` bridges as `kind="bridge"` artifacts).
     - Computes `full_video`'s `output_frames` (`artifacts.py:190-198`) strictly over duration-contributing units (`[unit["frames"] for unit in media_units(units) if unit.get("delta_frames", unit["frames"]) > 0]`, i.e., boxes + inserting `insert`/`flf2va` bridges, excluding zero-time `edit` bridges), preventing `422 media_invalid` when validating `full_video` frame counts.

---

## 6. Generation, Splicing & Playback Engine

### 6.1 Mode `insert` (Existing T2VA Latent-Carry + Freeze)

Unchanged execution path (`bridges.plan()` + `H3C_Timeline.bridge()` at `timeline_node.py:3548-3606`), except that when an adjacent active `edit` bridge shares clip `A` or `B`, `bridges.ends()` caps `before_frames` / `after_frames` to the surviving unreplaced frames (`V_A - prev_edit_right`, `V_B - next_edit_left`). If the user attaches an optional `camera` object to an `insert` bridge, its compiled camera sentence is merged into `bridges.prompt()` (see §6.4); when `camera` is absent, prompt and layout digest remain byte-for-byte identical to today.

### 6.2 Shared FLF2VA Engine for BOTH `flf2va` (Insert) & `edit` (Zero-Time Replace)

Both `mode == "flf2va"` and `mode == "edit"` execute through one shared helper `_render_flf2va_bridge(first_srgb, last_srgb, target_frames, prompt, ..., audio_pin=None)` inside `h3_continuity/timeline_node.py`:

| Property | `mode == "flf2va"` (Insert) | `mode == "edit"` (Zero-Time Replace) |
| --- | --- | --- |
| Delivered frames `N` | `bridge["frames"]` (`10..120`, presets `20, 37, 54, 71, 88`, default `37`) | `left + right` (`10..120`, presets `20, 37, 54, 71, 88, 105`, default `37` split `18/19`) |
| Timeline duration delta | `+N` frames | `0` frames (`delta_frames = 0`) |
| `first_frame` anchor | `A[V_A - 1]` (last visible frame of `A`) | `A[V_A - left - 1]` (last *surviving* visible frame of `A`) |
| `last_frame` anchor | `B[0]` (first visible frame of `B`) | `B[right]` (first *surviving* visible frame of `B`) |
| Generated run length `G` | `next_grid_17k5(N + 2) = max(22, 17 * ceil(max(0, N + 2 - 5) / 17) + 5)` (natively `N + 2` on all presets!) | Same exact formula (`G = N + 2` natively on all presets!) |
| `last_frame` placement | Frame `end = N + 1` (equals `G - 1` natively on presets; remapped via `conditioning.py:99-104` when `N + 2 < G`) | Same |
| Saved trim offsets | `context_frames = 0`, `trim_start_frames = 1`, `played = N` | Same (`context_frames = 0`, `trim_start_frames = 1`, `played = N`) |
| Delivered slice | `images[1 : 1 + N]` -> plays `..., A[V_A - 1], br[1..N], B[0], ...` (zero duplicates!) | `images[1 : 1 + N]` -> plays `..., A[V_A - left - 1], br[1..N], B[right], ...` (zero duplicates, zero drift!) |
| Sampling `audio_pin` | `None` (always generates fresh transition audio for the inserted time) | Optional `latents.pin_target_audio` when `audio_mode == "keep_original"` (see §6.3) |

#### 6.2.1 Visible Boundary Frame Extraction (`_extract_visible_frame_srgb`)
New helper `_extract_visible_frame_srgb(folder, parsed, manifest, clip_index, visible_frame_index, width, height)` in `h3_continuity/timeline_node.py`:
1. If clip `clip_index` has layers, patches, freeze, or `source_take`, call `stacks.ensure_clip_stack(folder, parsed, manifest, clip_index)` and read frame `visible_frame_index` from `stack@<clip_id>.mp4` (already sliced to `[trim_in : trim_out]` at 24 fps).
2. Otherwise resolve `(base_dir, base_entry)` via `bridges._resolve_side(folder, parsed, manifest, clip_index)` and decode frame `trim_in + visible_frame_index` directly from `base_entry["video"]["file"]` using PyAV (`media._picks` mapping onto the 24 fps timeline clock, matching `imported_videos._decode_clip_frames:799-829`).
3. Convert to float32 `[1, H, W, 3]` sRGB (`[0, 1]`) by **stretching** to exact `(width, height)` via `media._frame_to_rgb(frame, src_space, "sRGB", width, height, color_mod)` (`crop="disabled"`, `media.py:724-741`), matching `imported_videos._decode_clip_frames` (`imported_videos.py:818`), `_resolve_bridge_edge` Path 3 (`timeline_node.py:1707`), `media.build_full_video`, and `track_output._track_frames` (`track_output.py:161`). Pre-sizing both endpoints to exact `(width, height)` guarantees zero aspect-ratio jump at cut boundaries on export and makes `MiniMaxH3ImageToVideo`'s resize a no-op.

#### 6.2.2 Conditioning & Sampling
- Calls `conditioning.encode(plan, clip, vae, audio_vae, width, height, ref_image_size, {}, {}, endpoint_images={"first": first_srgb, "last": last_srgb})` with:
  - `plan.slots = Slots("flf2va", [], [], "", "", {})`
  - `plan.fresh = True`, `plan.carried = 0`
  - `plan.frames = N + 2`, `plan.generated = G`
  - **Exact check on `conditioning.py:80, 99-104`:** `end = plan.carried + plan.frames - 1 if plan.generated > plan.carried + plan.frames else -1`.
    - On all grid-native presets (`N ∈ {20, 37, 54, 71, 88, 105}`), `G == N + 2`, so `end == -1` and `MiniMaxH3ImageToVideo` pins `last_frame` natively at `G - 1` with zero wasted frames.
    - On arbitrary non-preset `N` (e.g., `N = 29 -> N + 2 = 31, G = 39`), `end = 30`, and lines `99-104` remap `last_frame`'s `resolved_frame_index` from `38` to `30`, and `_write_video` keeps `[1 : 30]` (delivering `29` unique frames and cleanly dropping `30..38`).
- On `segment.timeline`, record `"played": N` and `"trim_start_frames": 1` (so `H3C_SaveSegment` saves ONLY the `N` unique interior frames, NOT `N + 2`).
- `segment.context_frames = 0`, `segment.carried_ticks = 0`, `segment.preserve_following = True`.
- `H3C_ContinuityProtection` (`h3_continuity/protection.py:106-107`) already passes through for `'bridge'`.

#### 6.2.3 Exact 1-Frame Front & Back Trim + Audio Alignment (`_write_video` & `assemble_entry_audio`)
Because `_write_video` (`h3_continuity/nodes.py:1503-1563`) previously trimmed only `context_frames` from the front, FLF2VA trimming requires an explicit `trim_start_frames` offset:

1. **`nodes.save_bridge()` (`nodes.py:727-736`):**
   - Copy `trim_start = int(record.get("trim_start_frames") or 0)`. If `trim_start > 0`, store `entry["trim_start_frames"] = trim_start`.
2. **`nodes._write_video()` (`nodes.py:1508-1560`):**
   ```python
   context = int(entry["context_frames"])
   trim_start = int(entry.get("trim_start_frames") or 0)
   front = context + trim_start
   frames, played = entry["frames"], entry.get("played")
   trim = timing.frames_at_fps(front, fps)
   expected = timing.frames_at_fps(frames - front, fps)
   raw_new_images = images[trim:]
   ...
   if played is not None:
       expected = max(1, timing.frames_at_fps(played, fps))
       new_images = new_images[:expected]
       tail_source = raw_new_images[:expected]
       last_image = new_images[-1]
       if waveform is not None:
           end_sample = timing.sample_at_frame(front + played, sample_rate)
   ...
   if waveform is not None:
       segment_audio = (waveform[:, timing.sample_at_frame(front, sample_rate):end_sample], sample_rate)
   ```
   - `overlap_record` (`nodes.py:1540`) stays gated on `context > 0`, unaffected because `context == 0` for both `flf2va` and `edit`.
   - `store.save_first_frame` / `save_last_frame` save `new_images[0]` (frame `1`) and `new_images[-1]` (frame `N`), never the discarded duplicate endpoint frames `0` and `N + 1`.
3. **`media.assemble_entry_audio()` (`h3_continuity/media.py:271-287`):**
   ```python
   front = (int(entry.get("context_frames") or 0) + int(entry.get("trim_start_frames") or 0)) if entry is not None else 0
   ...
   this_local = local if local is not None else sample_at_frame(front + first, sr)
   ...
   parts.append((front + first + count, front + first, wave, sr, local))
   ```
   - Because `flf2va` (and `edit` with `audio_mode == "regenerate"`) use `break_seam=True`, `local` is `None`, so full-video audio slices the bridge's `.safetensors` waveform at `[sample_at_frame(1 + first, sr), sample_at_frame(1 + first + count, sr)]` — 100% sample-locked with `bridge@<id>.mp4` at 24, 48, and 72 fps.
4. **`track_output.py` audio extraction:** Must likewise add `int(entry.get("trim_start_frames") or 0)` to `context_frames` when slicing any bridge waveform from `store.load_waveform()`.

---

### 6.3 Audio Pinning During `edit` Sampling (`audio_mode == "keep_original"`)

When `mode == "edit"` and `audio_mode == "keep_original"` (default), frame `0` of the `G`-frame FLF2VA run sits at timeline frame `run_start_frame = cut - left - 1` (`A[V_A - left - 1]`), frames `1 .. N` cover `[cut - left, cut + right)`, and frame `N + 1` sits at `cut + right` (`B[right]`).

Build the `G`-frame target stereo waveform covering `[run_start_sec, run_end_sec)` (`run_start_sec = (cut - left - 1) / FPS`, `run_end_sec = (cut - left - 1 + G) / FPS`, where `cut = rules.box_start(parsed, after_idx)`) using strict 3-tier precedence `(design call)`:

1. **Priority 1 — Active `H3C_Timeline.pin_target_audio` lane:** When node input `pin_target_audio=True` (mirroring `timeline_node.py:2647-2655`), resolve the active audio clip or wired `audio1..3` covering `[cut - left, cut + right)` via `audio_tracks.load_sources(parsed, audios)` and slice `[round(run_start_sec * rate), round(run_end_sec * rate))` via `audio_tracks.samples(source, windows, first, last, placement)` (`audio_tracks.py:87-108`).
2. **Priority 2 — Locked `in_full_video` audio track(s):** When one or more `locked: true`, `in_full_video: true` audio clips (not in `parsed.disabled_refs`) overlap `[cut - left, cut + right)`, load their resolved file/snapshot via `audio_tracks.marked(parsed, manifest.get("reference_audio"))` / `audio_tracks.load_sources()` and slice `[run_start_sec, run_end_sec)` via `audio_tracks.samples()` (mixing overlapping locked tracks in slot order, matching `audio_tracks.soundtrack_audio()`). This ensures silent B-roll or cuts inside locked voice/dialogue recordings still pin the real spoken audio for accurate lip-sync and beat alignment.
3. **Priority 3 — Fallback (spliced `A`/`B` clip waveforms):** When neither Priority 1 nor Priority 2 covers the cut, splice `A`'s visible waveform `[V_A - left - 1 : V_A]` (`left + 1` frames) + `B`'s visible waveform `[0 : min(V_B, G - left - 1)]` (zero-padded past end of `B` only if `G - left - 1 > V_B`), joined with a 20 ms raised-cosine crossfade at the cut frame offset `left + 1`.

If `audio_vae is not None` and the resolved waveform is non-empty, call `latents.pin_target_audio(latent, {"waveform": run_wave, "sample_rate": sr}, audio_vae, node="H3 Timeline")` (`latents.py:143-188`), freezing `audio_mask = 0.0` while leaving `video_mask = 1.0` across the FLF2VA generation. At export/assembly time, lossless original audio plays (never the Audio-VAE re-encoded copy; see §6.5).

- **Key/invalidation rule:** Hash `pinned_audio_digest` (slot(s), file/snapshot stamp, window placement, and `[run_start_sec, run_end_sec)`) into `bridges.key()`, `entry["timeline"]["pinned_audio_digest"]`, and Managed API `planning.py` `input_sha256` **ONLY when Priority 1 or Priority 2 pinned a timeline audio track**. Non-locked BGM/soundscape tracks are never hashed, so swapping BGM never stales visual bridges.

When `mode == "edit"` and `audio_mode == "regenerate"`, do **not** call `pin_target_audio`: H3 generates fresh synchronized audio for the transition alongside the video, trimmed by `trim_start_frames = 1` and crossfaded (20 ms) at the outer boundaries during assembly.

---

### 6.4 CFG=1-Safe Prompt Composition & `POST /h3c/story/bridge-draft`

#### 6.4.1 Shared FL2VA Prompt Compilation (`bridges.compile_bridge_prompt`)
Add pure helper `bridges.compile_bridge_prompt(timeline, bridge)` in `h3_continuity/bridges.py`:

1. **FL2VA alignment header (for both `flf2va` and `edit`):**
   Matches `h3_prompt_compile.py:185-188` (unbracketed form for `MiniMaxH3ImageToVideo`):
   ```text
   How the reference pictures align with the target video — Picture 1 (from Shot 1) aligns with the 0.00-second mark of the target video; Picture 2 (from Shot 1) aligns with the {duration:.2f}-second mark of the target video.
   ```
   where `duration = (N + 2) / FPS` (exact timestamp span from `Picture 1` at frame `0` to `Picture 2` at frame `N + 1`).
2. **Camera clause** (when `bridge.get("camera")` is present):
   - Compiles `camera["movement"]`, optional `camera["direction"]`, `camera["speed"]`, `camera["amplitude"]` into natural prose, e.g.:
     `"Execute a fast, large-amplitude whip pan moving right across the transition."` (skipping redundant direction if `movement` already contains it, matching `h3_prompt_compile.py:295-311`).
3. **CFG=1-safe `seam_mode` transition cue table (verified 0 `lint_screen_fx` hits):**

   | `seam_mode` | Compiled Prompt Cue (appended only when not `"auto"` and not already described in `bridge["prompt"]`) |
   | --- | --- |
   | `"auto"` | *(none — let MiniMax-H3 resolve the transition naturally between Picture 1 and Picture 2 using the camera move)* |
   | `"motion_blur"` | `"Use brief kinetic motion blur at the peak of the camera movement so differing background and foreground elements sweep cleanly out and in."` |
   | `"rack_focus"` | `"Briefly rack focus into a soft optical defocus through the midpoint of the move, then sharpen cleanly onto Picture 2."` |
   | `"foreground_pass"` | `"Pass briefly behind a natural foreground silhouette or architectural edge at the midpoint to motivate a clean visual wipe into Picture 2."` |

   - **Strict linter invariant:** Every compiled string is unit-tested against `h3_prompt_validate.lint_screen_fx()` to assert **zero** warnings (no `lens flare`, `light leak`, `flicker`, `overlay`, `vignette`, `grain`, `anamorphic`, `35mm`, `VHS`, etc.).
4. **Mode-specific prompt assembly:**
   - **`insert`:** Keeps `timeline.prompt` + compiled camera clause (if any) + `bridge["prompt"]`, stripping all `@mentions` (100% backward-compatible with `bridges.py:46-50`).
   - **`flf2va` and `edit`:** Emits the FL2VA alignment header (unless the user's prompt already contains `"aligns with the 0.00-second mark"`) + optional `timeline.prompt` style context + `bridge["prompt"]` + camera clause + `seam_mode` cue (if not already present), stripping all `@mentions` (plain FLF2VA takes no external ref slots and never references `<Video 1>`).
   - **Auto-prompt when `bridge["prompt"]` is empty:** If the user selects a `camera` move (or `seam_mode != "auto"`) and leaves the textarea blank, `compile_bridge_prompt()` produces a complete ready-to-render FL2VA transition prompt automatically so `bridges.problem()` does NOT block rendering when a visual camera preset has been picked. `(design call)`

#### 6.4.2 `POST /h3c/story/bridge-draft` & `story_writer.draft_bridge_prompt` Extensions
Extend the existing route (`h3_continuity/routes.py:892-927`) and writer (`h3_continuity/story_writer.py:5034-5207`) with optional backward-compatible JSON body parameters (zero new HTTP routes):
- `bridge_mode`: `"insert" | "flf2va" | "edit"` (default inferred from `timeline.bridges` entry for `after_box_id`, or `"insert"`).
- `left_frames`: `int | None` (for `edit`).
- `right_frames`: `int | None` (for `edit`).
- `camera`: `dict | None` (structured camera movement selection from the picker).
- `seam_mode`: `"auto" | "motion_blur" | "rack_focus" | "foreground_pass" | None`.
- `audio_mode`: `"keep_original" | "regenerate" | None`.

**Behavior per mode:**
- **`insert`:** Existing system prompt + 3 closing keyframes of `A` + 3 opening keyframes of `B` (+ optional `camera` hint).
- **`flf2va`:** Extracts `A`'s exact final visible frame `A[V_A - 1]` (plus 2 preceding context frames) and `B`'s exact opening visible frame `B[0]` (plus 2 following frames); instructs the LLM to write concise visual transition prose connecting Picture 1 into Picture 2 honoring `camera` + `seam_mode`, forbidding `@mentions`, `<Video 1>`, and `lint_screen_fx` tokens.
- **`edit`:** Extracts keyframes centered around the exact surviving anchor frames **`A[V_A - left - 1]`** (outgoing Picture 1) and **`B[right]`** (incoming Picture 2); instructs the LLM to write concise FL2VA transition prose sweeping smoothly from Picture 1 into Picture 2 across `left + right` frames honoring `camera` + `seam_mode`, forbidding `@mentions`, `<Video 1>`, and `lint_screen_fx` tokens, and noting `audio_mode` (`keep_original` vs `regenerate`).

---

### 6.5 Audio Assembly, `ordered_parts`, `audio_parts` Trim Fix & Multi-Track Output

#### 6.5.1 `nodes.ordered_parts()` (`h3_continuity/nodes.py:1586-1637`)
Unify `manifest["bridges"]` handling without breaking legacy `replaced` callers:
- `bridges.spliced()` returns current, non-bypassed rendered bridge entries from `manifest["bridges"]`.
- Partition active bridges into:
  - `inserting`: `mode in ("insert", "flf2va")` -> inserted before `after` with `inserted=True` (increases total duration by `store.played_frames(entry)`).
  - `editing`: `mode == "edit"` -> merged alongside any legacy `replaced` entries with `cuts[before_idx] = (..., left)`, `cuts[after_idx] = (right, ...)`, emitted at the cut with `inserted=False` (total duration unchanged).
- **Bypassed bridges (`bypass: true`):** Filtered out by `bridges.spliced()` (and `tracks.output_spans()`), so the cut immediately reverts to the untouched original `A | B` segments with zero re-render.
- **Seam overlap blending (`nodes._video_seams()`, `nodes.py:1682-1702`):** Because both `flf2va` and `edit` run with `context_frames = 0` (no `_overlap.mp4` sidecar), `_video_seams` already skips overlap blending cleanly with no special-casing required.

#### 6.5.2 `nodes.audio_parts()` Trim Fix (`h3_continuity/nodes.py:1640-1662`)
Today, lines `1648-1652` have a latent bug when clips are trimmed or stacked: they compute `first = store.played_frames(before) - record['left']` and `after first = 0`, ignoring `trim_in` / `trim_out`.

**Fix:** Pass optional `timeline=None` (or read `before_trim_in` / `before_trim_end` and `after_trim_in` directly from `timeline` + `'stack' in entry`):
- For `before`:
  - `before_base = int(before.get("trim_in") or 0) if "stack" in before else trim_in_of(timeline, before_box)`
  - `before_vis = store.played_frames(before) if "stack" in before else (trim_end_of(timeline, before_box) - before_base)`
  - `before_cut_first = before_base + before_vis - record["left"]`
- For `after`:
  - `after_base = int(after.get("trim_in") or 0) if "stack" in after else trim_in_of(timeline, after_box)`
- Apply this branch for BOTH `(entry.get("timeline") or {}).get("mode") == "edit"` AND legacy `entry.get("candidate")`.
- This guarantees `audio_tracks.soundtrack_audio()` and box-windowed recordings stay frame-accurate on trimmed/stacked clips under zero-time `edit` bridges.

#### 6.5.3 Generated Audio Assembly (`nodes._generated_audio()`, `nodes.py:1665-1674`)
When assembling sequence audio (when no `in_full_video` soundtrack overrides it):
- **`insert` & `flf2va`:** Uses bridge's own waveform with `break_seam=True` (`inserted=True`), slicing from `front = context_frames + trim_start_frames` (`0 + 1 = 1` for `flf2va`) via `media.assemble_entry_audio`.
- **`edit` with `audio_mode == "regenerate"`:** Uses bridge's own waveform with `break_seam=True` (applying clean 20 ms crossfades at both outer boundaries without trying `carried_local_sample` against a truncated `before` segment) and `front = context_frames + trim_start_frames` (`0 + 1 = 1`).
- **`edit` with `audio_mode == "keep_original"` (default):** Instead of substituting the bridge's Audio-VAE-decoded waveform, `_generated_audio()` expands the `edit` part into its two original audio sub-spans:
  1. `(before_entry, before_cut_first_local, left)` from `before`'s original waveform,
  2. `(after_entry, after_base_local, right)` from `after`'s original waveform,
  assembled via `media.assemble_entry_audio` (applying a smooth 20 ms raised-cosine crossfade across the `A -> B` cut point and preserving sample-accurate continuity with surviving `A` before it and surviving `B` after it — zero Audio-VAE generational loss and zero drift).

#### 6.5.4 Multi-Track Output (`tracks.output_spans()` & `track_output.edit_list()`)
- **`h3_continuity/tracks.py:30-45` (`output_spans`):**
  - Filter inserting bridges to `b.get("mode", "insert") in ("insert", "flf2va") and not b.get("bypass")` (zero-time `edit`, bypassed bridges, and legacy `replace` do NOT add output time).
- **`h3_continuity/track_output.py:33-88` (`edit_list`):**
  - Build a lookup of active, rendered, non-bypassed `edit` bridges keyed by `(track_id, start_frame - left, start_frame + right, bridge_entry)` where `start_frame = placements[bridge["before"]]["start"]`.
  - Inside the per-frame loop (`track_output.py:61-79`), after resolving the winning `top` placement on the highest-priority active video track:
    - If `top["id"]` is the `before_box` or `after_box` of an active `edit` bridge on `top["track"]` whose span `[cut - left, cut + right)` contains `frame` (and no higher-priority `overlap_switch` overrides `top`):
      - Substitute video source with `dict(id="bridge:" + bridge["before"], first=frame - (cut - left), weight=1)` and `bridgeId=bridge["before"]`.
      - For `sound`: if `bridge["audio_mode"] == "regenerate"`, set `sound = "bridge:" + bridge["before"]`; if `bridge["audio_mode"] == "keep_original"`, keep `sound = top["id"]` (preserving the exact original `A` / `B` clip audio on the exact original timeline clock).
  - **Audio waveform slicing in `track_output.py`:** Whenever reading `store.load_waveform()` for `"bridge:<id>"`, include `front = context_frames + trim_start_frames` so `flf2va` and `edit` (`trim_start_frames = 1`) stay sample-locked in multi-track exports too.

#### 6.5.5 Per-Clip Flatten Interaction & Non-Destructive Undo/Bypass/Checkpoints
- **Flatten:** Flattening Clip `A` or Clip `B` (`H3C_Timeline.flatten()`) creates a new flattened base take (`base_created` / `base_latent`), which `edge_digest()` detects and flags as `edge_stale = True` (`"edge changed · re-render"`) while keeping the existing bridge take playable until the user chooses to re-render or keep it `(design call)`.
- **Instant A/B Bypass:** Setting `bridge.bypass = true` commits one lightweight timeline edit (`undoStep()`), invalidates full-video cache, and lets `full` / `draft` / `Play join` play the untouched original cut immediately while preserving `bridge@<box_id>.mp4` + `.safetensors` on disk.
- **Delete & Restore:** Removing a bridge archives its files to `takes/` on next save (`bridges.keep`), or stays recoverable via Studio undo stack and `project_store.py` checkpoints (which already snapshot `manifest["bridges"]`).

---

## 7. Studio UI & Movement-Only Visual Camera Picker

### 7.1 Parameterizing `CameraPickerModal` (`web/h3c_camera_picker.mjs`)

`CameraPickerModal` (`web/h3c_camera_picker.mjs:333-1032`) is already decoupled from `PromptFormPanel`. Add backward-compatible options to `constructor` and `open()` so existing Shot Prompt callers behave identically while `BridgePanel` opens a clean movement-only picker:

```js
// Existing Shot Prompt call (unchanged behavior):
new CameraPickerModal({ onApply, onClear, onClose });

// New BridgePanel movement-only call:
new CameraPickerModal({
  modes: ['movement'],              // hides .h3cam-modes tablist; forces mode = 'movement'
  showRigPosition: false,           // hides rig-position framing toggle irrelevant to transitions
  title: 'Pick bridge camera movement',
  subtitle: 'Choose a camera move to carry the shot across the cut',
  applyLabel: 'Apply movement',
  quickMovementIds: [               // transition-tuned quick picks (design call)
    'whip-pan', 'dolly-in', 'dolly-out', 'truck',
    'pan', 'orbit-360', 'crane', 'handheld'
  ],
  onApply: (patch, selection) => { ... }, // selection = { movementId, variantId, movement, variant, cameraSpeed, cameraAmplitude }
  onClear: () => { ... },
});
```

- **Selection recall on reopen:** Accept `initialSelection: { movementId, variantId, cameraSpeed, cameraAmplitude }` in `open()` (falling back to `matchCameraSelection(currentCues)` when `movementId` is absent, e.g. for manually typed or MCP-authored `camera` dicts).
- **Zero asset duplication:** Reuses `web/h3c_camera_catalog.mjs` (`movements` lines `859-1582`) and `web/assets/camera-moves/*.gif` directly from the `feat/visual-camera-picker` base branch.

### 7.2 `BridgePanel` Layout & Controls (`web/h3c_bridges.mjs`)

Replace the hidden `Experimental` replacement block with a clean unified `BridgePanel` supporting all 3 modes (`insert`, `flf2va`, `edit`). Legacy `mode === 'replace'` bridges render a read-only migration banner (`"Legacy replacement bridge (unavailable) — switch to In-Place Replace (0s) or remove"`).

**Empty state (when `index > 0 && box.cut` and no bridge exists):**
Three inline action buttons beside the `Bridge` label:
- **`+ In-Place Replace (0s)`** *(recommended when locked audio exists or user wants zero-time cut smoothing)*
- **`+ FLF2VA Insert`** *(inserts unique interior frames from `A`'s last frame to `B`'s first frame)*
- **`+ Latent Insert`** *(existing T2VA latent-carry bridge)*

**Active Bridge Panel ASCII Sketch:**

```text
+-------------------------------------------------------------------------+
| Bridge before Box 2   [Mode: In-Place Replace (0s) v]       [Bypass]    |
|                       [Render bridge]  [Play]  [Play join]  [Remove]    |
+-------------------------------------------------------------------------+
| [Warn: Trimmed footage]                                                 |
+-------------------------------------------------------------------------+
| Length: [37f · 1.54s v]   Before cut: [18] · After cut: 19   Seed:[auto]|
|                           [===|===] split slider (1..36)      [Shuffle] |
+-------------------------------------------------------------------------+
| Camera move:  [Whip Pan · Right · Fast · Large]  [Pick move...] [Clear] |
| Seam cues:    [Auto (H3) | Motion blur | Rack focus | Foreground pass]  |
| Audio:        [(•) Keep original audio   ( ) Regenerate audio]          |
+-------------------------------------------------------------------------+
| Bridge prompt                                        [AI Draft Bridge]  |
| +---------------------------------------------------------------------+ |
| | Continuous fast whip-pan right sweeping from the dark neon bar into | |
| | the bright warm kitchen...                                          | |
| +---------------------------------------------------------------------+ |
| Status: Ready — replaces 18f of Box 1 + 19f of Box 2 (total time 0.00s) |
+-------------------------------------------------------------------------+
```

**Mode-adaptive visibility:**
- **`insert`:** Shows `Length` (`12 / 29 / 46`), `Seed`, `Camera move` bar + picker, `Bypass`, `Bridge prompt` + `AI Draft Bridge`. Hides split controls, `Seam cues`, and `Audio`.
- **`flf2va`:** Shows `Length` (`20 / 37 / 54 / 71 / 88` + custom `10..120`), `Seed`, `Camera move` bar + picker, `Seam cues`, `Bypass`, `Bridge prompt` + `AI Draft Bridge`. Hides split controls and `Audio` (always generated for inserted time).
- **`edit`:** Shows `Length` (`20 / 37 / 54 / 71 / 88 / 105` + custom `10..120`), `Before cut` numeric + split slider (`[1 .. N-1]`, clamped to `V_A - left >= 1` and `V_B - right >= 1`), `Seed`, `Camera move` bar + picker, `Seam cues`, `Audio` (`Keep original` / `Regenerate`), `Bypass`, `Bridge prompt` + `AI Draft Bridge`.

### 7.3 Timeline Track Rendering (`this.trackEl` & `TrackEditor`)

Mirror bridge visuals consistently in **both** renderers:
1. **Legacy sequential `this.trackEl` (`web/h3c_timeline_editor.mjs:4053-4086`):**
   - `insert` / `flf2va`: `.h3ct-bridge-mark` diamond at the cut boundary (distinct subtle color/tooltip per mode: teal = `insert`, violet = `flf2va`; dimmed/hollow when `bypass: true` or pending).
   - `edit`: `.h3ct-replace-region` spanning overlay across `[starts[index] - left, starts[index] + right)` (dashed blue = pending/bypassed, solid green = active rendered, amber = edge stale) + clickable `.h3ct-bridge-mark` diamond at the cut.
2. **Multi-track `TrackEditor` (`web/h3c_track_editor.mjs:275-359`):**
   - Currently omits `.h3ct-bridge-mark` and `.h3ct-replace-region` completely.
   - Add bridge marker + spanning overlay rendering to **both** the collapsed `All video lanes` summary row and each expanded video lane row (positioned using the owning box's `start`, `left`, and `right` on the track timeline clock).
   - Clicking any bridge diamond or spanning region selects `bridge.before`, opens the `Box` tab, and expands `bridgeDetails`.
3. **Range-across-seam (`editChunkFromRange`, `h3c_timeline_editor.mjs:2257-2293`):**
   - When the user drags a `[In, Out]` range straddling a cut seam (`kind: 'seam'`) and clicks **`Edit range`**, create/update a zero-time `edit` bridge covering the dragged `[left, right]` span (clamped to `10..120` and surviving bounds, defaulting to nearest `EDIT_BRIDGE_PRESETS` if under `10f`), instead of only drafting an `insert` bridge. `(design call)`
4. **Seam-Warning Banner (`renderSeamBanner`, `h3c_timeline_editor.mjs:2808-2919`):**
   - Offer `In-Place Replace (0s)` alongside `Insert Bridge` (or default to `In-Place Replace (0s)` when locked audio clips are present).

### 7.4 Studio Preview Player & Scrubbing (`web/h3c_studio.mjs`)

- **`Studio.timelineFrameOf()` (`web/h3c_studio.mjs:4134-4149`):**
  - When `view === 'bridge'`:
    - If `bridge.mode === 'edit'`: return `(start - bridge.left) + time * model.FPS` so the timeline playhead scrubs continuously from `A`'s replaced tail through the cut into `B`'s replaced head.
    - If `bridge.mode` is `'insert'` or `'flf2va'`: keep returning `start` (playhead pauses at the cut while inserted frames play).
- **`Play join` action:** Plays `±1.75s` around the cut in `full` view; toggling `Bypass` on/off and hitting `Play join` gives an instant A/B comparison in context with the real soundtrack.
- **Cache-busting rule:** After all `web/*.mjs` edits are complete, run `node tools/module_versions.mjs --write` so `?v=` hashes stay consistent across all ES imports.

---

## 8. MCP, `coverage.json`, Docs & Shipped Skills Parity

Per `AGENTS.md` and `.agents/skills/h3-mcp-parity/SKILL.md`:

### 8.1 Zero New HTTP Routes & Zero New ComfyUI Nodes
- All authoring, drafting, rendering, take switching, and export flows reuse existing HTTP routes (`PUT/POST /h3c/projects/...`, `POST /h3c/timeline/status`, `POST /h3c/story/bridge-draft`, `POST /h3c/api/v1/projects/{id}/jobs`, etc.) and existing ComfyUI nodes.
- Therefore `h3_continuity/agent_api/coverage.json["nodes"]` and `coverage.json["routes"]` require **no new entries** (verify existing route-to-tool mappings pass `test_mcp_coverage_guardrail.py`).

### 8.2 `h3_timeline_edit` (`mcp_adapter/src/h3c_mcp/tools/timeline.py`)
Add two typed operations to `TimelineOperation.op`:
- **`'upsert_bridge'`** — creates or updates a bridge before `box_id` (or `box_index`):
  - Typed fields on `TimelineOperation` (explicit `Literal` types so JSON Schema and `docs/MCP.md` parity tests inspect every enum):
    - `bridge: dict[str, Any] | None = None` *(optional shorthand dict merged with explicit overrides)*
    - `bridge_mode: Literal['insert', 'flf2va', 'edit'] | None = None`
    - `bridge_frames: StrictInt | None = None` *(for `insert` / `flf2va`)*
    - `left_frames: StrictInt | None = None` *(for `edit`)*
    - `right_frames: StrictInt | None = None` *(for `edit`)*
    - `bridge_prompt: str | None = None`
    - `bridge_camera: dict[str, Any] | None = None`
    - `seam_mode: Literal['auto', 'motion_blur', 'rack_focus', 'foreground_pass'] | None = None`
    - `bridge_audio_mode: Literal['keep_original', 'regenerate'] | None = None`
    - `bypass: bool | None = None`
    - *(reuses existing `box_id`, `box_index`, `seed` fields on `TimelineOperation`)*
  - Automatically ensures `"join-bridges-1"` is present in `timeline["requires"]` when creating/updating an `flf2va` or `edit` bridge (or setting `camera` / `seam_mode` / `audio_mode` / `bypass`).
  - Validates cut precondition (`cut: true`) and frame bounds before saving, returning a clear `StudioError(code='invalid_arguments')` on violation.
- **`'remove_bridge'`** — removes the bridge targeting `box_id` (or `box_index`), keeping the cut cleanly intact.

### 8.3 `h3_story_draft` (`mcp_adapter/src/h3c_mcp/tools/story.py:220-277`)
Extend `h3_story_draft(kind='bridge', ...)` with optional typed parameters forwarded to `POST /h3c/story/bridge-draft`:
- `bridge_mode: Literal['insert', 'flf2va', 'edit'] | None = None`
- `left_frames: StrictInt | None = None`
- `right_frames: StrictInt | None = None`
- `camera: dict[str, Any] | None = None`
- `seam_mode: Literal['auto', 'motion_blur', 'rack_focus', 'foreground_pass'] | None = None`
- *(reuses existing `before_box_id`, `after_box_id`, `bridge_frames`, `audio_mode`, `instruction`)*

### 8.4 `NativeJobs._prepare()` (`mcp_adapter/src/h3c_mcp/jobs.py:439-446`) & Managed Parity
- Update `NativeJobs._prepare()` bridge selection loop so all three active modes (`insert`, `flf2va`, `edit`) are renderable via `h3_plan_video` / `h3_render_video` (`selection: {kind: 'bridges', ids: [box_id]}` or `{kind: 'all'}`):
  - Still skip legacy `row.get('mode', 'insert') == 'replace'`.
  - On `kind == 'all'`, skip bridges with `row.get('bypass') is True` (don't waste GPU time rendering bypassed bridges during full renders, while still allowing explicit `kind == 'bridges', ids: [box_id]` to render a bypassed bridge on demand). `(design call)`
- Because §5.5 #7 adds `selection.kind == 'bridges'` (plus bridge-level `rerender`) to Managed API `/plan` + `/jobs` (`contracts.py`, `planning.py`), `h3_plan_video` and `h3_render_video` (`mcp_adapter/src/h3c_mcp/tools/timeline.py:962-1024`) behave identically across native and managed targets without needing target-specific rejections.
- Verify `mcp_adapter/` imports zero ComfyUI/`torch`/`av`/`folder_paths` modules.

### 8.5 Docs & End-User Skill Pack Sync
Update in the same PR/branch:
- **`docs/MCP.md`:** Document `upsert_bridge` and `remove_bridge` ops on `h3_timeline_edit`, every new `Literal` enum (`insert`/`flf2va`/`edit`, `auto`/`motion_blur`/`rack_focus`/`foreground_pass`, `keep_original`/`regenerate`), and the extended `h3_story_draft(kind='bridge')` parameters (required by `mcp_adapter/tests/test_documentation.py`).
- **`guide/automation/mcp.md`:** Update tool examples and workflow notes for Join Bridges.
- **`guide/` (Timeline / Bridges user guide pages):** Document all 3 Join Bridge modes, movement-only camera picker, seam cues, zero-time locked-audio workflow, and A/B bypass.
- **`skills/h3-continuity-joins/SKILL.md`:** Update the shipped end-user skill served over `/h3c/agent/catalog` with guidance on when to pick `insert` vs `flf2va` vs `edit`, exact preset lengths (`17k + 3`), `seam_mode` choices, `audio_mode`, and MCP authoring steps.

---

## 9. What's Left to the Builder

Recommended milestone sequence (each milestone independently testable before proceeding):

1. **Milestone 1 — Schema, Validation, Managed API & Prompt Compiler (CPU-only Python):**
   - `h3_continuity/timeline.py`: `REQUIRES` (`"join-bridges-1"`), `FLF2VA_BRIDGE_PRESETS`, `EDIT_BRIDGE_PRESETS`, `_bridges()`, `camera` validation via `camera_catalog.py`.
   - `h3_continuity/bridges.py`: `compile_bridge_prompt()` (FL2VA alignment header + camera + CFG=1-safe `seam_mode`), mode-aware `layout()`, `problem()` (surviving boundary frames & cross-bridge non-overlap), `edge_digest(window=...)`, `status()`, `spliced()` (filtering `bypass`), `pinned_audio_digest` keying.
   - `h3_continuity/dialogue.py`: update `lock_conflicts()` for `flf2va` vs zero-time `edit` + on-screen dialogue warning helper.
   - `h3_continuity/timeline_api/contracts.py`, `planning.py`, `artifacts.py` & `service.py`: update bridge & `selection.kind == "bridges"` schemas, `capabilities()["limits"]`, `media_units`/`splice_ranges` (`overlay: true`, `delta_frames: 0`, `action: "bypassed"`), and `finalize()` `output_frames` filtering.
   - Unit tests covering `flf2va`/`edit` grids, chained `edit`+`edit` / `edit`+`insert` / `edit`+`flf2va` non-overlap & sibling-bypass decoupling, `loop_to_start`, `edge_digest`, `lint_screen_fx` zero-warning check, `lock_conflicts`, and Managed API plan/finalize contracts.
2. **Milestone 2 — Shared FLF2VA Engine, Save, Audio & Multi-Track Assembly (Python / PyAV):**
   - `h3_continuity/nodes.py`: `trim_start_frames` in `save_bridge()` & `_write_video()`, unified `ordered_parts()`, `audio_parts()` trim fix, `_generated_audio()` `keep_original` vs `regenerate`.
   - `h3_continuity/media.py`: `trim_start_frames` offset in `assemble_entry_audio()`.
   - `h3_continuity/tracks.py` & `h3_continuity/track_output.py`: `output_spans()` filtering, `edit_list()` zero-time `edit` splicing, bridge waveform `trim_start_frames` + `keep_original` audio support.
   - `h3_continuity/timeline_node.py`: `_extract_visible_frame_srgb()` (stretching via `media._frame_to_rgb`), `_resolve_edit_audio_pin()` (3-tier precedence via `audio_tracks.samples()` + `latents.pin_target_audio`), shared `_render_flf2va_bridge()`, and unified `H3C_Timeline.bridge()` dispatch for `insert` / `flf2va` / `edit`.
   - `h3_continuity/story_writer.py` & `h3_continuity/routes.py`: extend `draft_bridge_prompt()` (boundary-frame extraction for `flf2va` and `edit`) and `POST /h3c/story/bridge-draft`.
   - Unit tests (with mocked VAE/conditioning + real PyAV synthetic MP4s) verifying exact frame counts, zero duplicate endpoint frames on `flf2va` and `edit`, sample-accurate audio at 24/48/72 fps, `ordered_parts`, `audio_parts` on trimmed clips, and `track_output.edit_list()`.
3. **Milestone 3 — Studio UI & Movement-Only Camera Picker (`web/`):**
   - `web/h3c_timeline_model.mjs` & `web/h3c_tracks.mjs`: JS mirror of schema, defaults, `FLF2VA_BRIDGE_PRESETS`, `EDIT_BRIDGE_PRESETS`, `bypass`, `camera`, `seam_mode`, `audio_mode`, `join-bridges-1`, and `outputSpans` filtering.
   - `web/h3c_camera_picker.mjs`: `modes`, `showRigPosition`, `title`, `subtitle`, `applyLabel`, `quickMovementIds`, `(patch, selection)` callback, `initialSelection` recall.
   - `web/h3c_bridges.mjs`: unified `BridgePanel` (3 modes, split slider, camera bar + modal, seam cues, audio toggle, bypass, AI Draft Bridge forwarding new params).
   - `web/h3c_timeline_editor.mjs`, `web/h3c_track_editor.mjs`, `web/h3c_studio.mjs`: diamond + spanning overlay in both track renderers, `editChunkFromRange` seam->`edit` bridge support, `renderSeamBanner` CTA, `Studio.timelineFrameOf()` scrubbing across `[start - left, start + right)`.
   - Run `node tools/module_versions.mjs --write` and add JS unit tests in `tests/`.
4. **Milestone 4 — MCP Adapter, Docs & Shipped Skills:**
   - `mcp_adapter/src/h3c_mcp/tools/timeline.py` (`upsert_bridge`, `remove_bridge`), `tools/story.py` (`h3_story_draft` bridge params), `jobs.py` (`NativeJobs._prepare()`).
   - `docs/MCP.md`, `guide/automation/mcp.md`, relevant `guide/` pages, `skills/h3-continuity-joins/SKILL.md`.
   - MCP adapter unit tests + guardrail & doc parity verification.

---

## 10. Verification & Post-Build GPU Validation Plan

### 10.1 Automated Verification Suites (Required Before Completion)

Run all three repository suites inside `.worktrees/feat-join-bridges`:

```sh
# 1. Web/JS unit tests + Host Python test suite (includes test_mcp_coverage_guardrail.py)
node tests/run.mjs

# 2. Standalone MCP adapter tests + bidirectional tool/doc parity tests
uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v

# 3. Strict user-guide MkDocs build
uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site
```

Targeted fast checks during iteration:
```sh
python -m unittest discover -s tests -t . -p test_mcp_coverage_guardrail.py -v
uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -p test_documentation.py -v
```

### 10.2 Post-Build End-to-End GPU Smoke Verification (RTX 5090)

The core FLF2VA + 1-frame-per-end trim path (`39f -> 37f`) was **already empirically validated on the local RTX 5090** in the pre-build spike (§4.2: `30.8s`, `3.61 / 4.94` outer seam MAD, smooth whip pan, `zero_duplicate_verified = true`).

Once Milestones 1–4 are implemented and all CPU/parity suites pass, run **one concise end-to-end GPU smoke verification** (strictly following the `gpu` skill ticket protocol: `gpu.py status` -> `request` -> run -> confirm VRAM baseline -> `finish` -> `release`):
1. **End-to-end `edit` bridge render through `H3C_Timeline` + `H3C_SaveSegment`** on a real 2-clip sequence with a locked `in_full_video` audio track (`mode="edit"`, `left=18, right=19`, `camera="whip-pan-right"`, `seam_mode="motion_blur"`, `audio_mode="keep_original"`):
   - Verify `latents.pin_target_audio` activates cleanly against the locked soundtrack slice (`audio_mask = 0.0`) with zero shape/tick errors.
   - Verify `bridge@<box_id>.mp4` has exact `played = 37` frames, zero duplicate endpoint frames against `A[V_A - 19]` and `B[19]`, and `full_video` duration equals `V_A + V_B` (`delta_frames == 0`) with lossless locked soundtrack playback.
   - Verify toggling `bypass: true` -> rebuild -> `bypass: false` restores original cut and active bridge cleanly without re-rendering, and inspect the resulting outer-seam contact sheet visually.
