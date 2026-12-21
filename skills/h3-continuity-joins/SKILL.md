---
name: h3-continuity-joins
description: Use when choosing or debugging how H3 Timeline clips connect or overlap — including continue vs cut vs new_scene, seam hiccups or freezes, soft seam_warnings after tail trims/patches, brightness and exposure drift, visual memory (cast, scene, scene_tail, selected, off), multi-track cutaways (tracks and overlap_switches), multi-video clip layers (layers and switch), unified Join Bridges (insert, flf2va, and zero-time in-place edit with camera moves, seam_mode, audio_mode, bypass, and AI Draft Bridge), Shot splitting, continuation_guide and H3C_ContinuityProtection.
---

# Joins, visual memory, cutaways and bridges

Choose each box's join and visual memory for what that shot needs. A long film mixes continuations, cuts, cutaways, and new scenes rather than forcing one mode everywhere.

## The joins

| Join | Box / Timeline fields | What H3 gets |
| --- | --- | --- |
| Continue | `cut: false, new_scene: false` | Last `context_frames` frozen video latents + 40 Hz tick-aligned `carry_audio`. `continuation_guide: true` (default) adds previous last image at frame 0 to prevent opening-frame contrast flash; `"auto"` skips moving `ref2va` exits (`>= 3.5`); `false` disables it. `<name>_overlap.mp4` crossfades seams and keeps interpolated midpoints. |
| Cut | `cut: true, new_scene: false` | Starts fresh (no carried context) in the same scene; keeps scene/cast visual memory. |
| New scene | `cut: true, new_scene: true` | Starts a fresh scene root for scene memory; prompt defines the new place, time, or look. |
| Transition | `join: {"kind": "transition", "note": "…"}` on continuing box (with `bible`) | Writer guidance for an in-scene motivated transition (`transitions` / `native-transitions` guides); rendering still follows `cut`/`new_scene`. |
| Bridge | Top-level `bridges[]` entry keyed by `before` | Unified Join Bridges on a cut between two rendered boxes: `edit` (zero-time in-place FLF2VA replace, `delta_frames = 0`, keeps locked audio in sync), `flf2va` (endpoint-driven FLF2VA insert), or `insert` (T2VA latent-carry + freeze insert). |
| Loop to start | `loop_to_start: true` on the **last** clip only (omitted when `false`; no `requires` token) | Guides the last clip's closing frame into Clip 1's opening frame (rendered frame 0 > Clip 1 `first` guide > `first` slot). Disallowed on imported, freeze, or multi-layer last clips (all allowed on Clip 1). |

- **Continuation prompt rules:** Continue from the actual rendered ending (pose, framing scale, camera/subject speed, lighting/exposure). Keep camera/subject motion moving through outgoing boxes instead of braking to a hold, and **never** jump framing scale (wide to close-up) or flip slow/fast pace across `cut: false` (`h3_prompt_fields` lints both; use `cut: true` for framing jumps).
- **Continuation limits & soft `seam_warnings` (B2):** A box **cannot** continue after a predecessor that drops frames (`exact: true` off-grid), plays `< context_frames`, or uses multi-video `layers` — make the follower `cut: true`. By contrast, trimming `trim_out`, splitting, or activating a tail patch on a clip before `cut: false` does **not** discard the follower or flip it to `cut: true`: it emits reversible soft `seam_warnings` with explicit `Keep as Cut`, `Insert Bridge`, or `Re-render from clip N+1` actions (`H3C_Timeline` carries continuation latents + guide directly from the trimmed/patched tail; see `h3-continuity-editing`).
- **Scene resets:** A scene begins at track start, at every `cut: true, new_scene: true`, and at every box with `plate_changes`. (`new_scene: true` without `cut: true` still continues!)
- **Seamless loop wrap (`loop_to_start: true`):** Only effective on the final clip (`boxes[-1]`, or in `tracks` mode the highest-priority clip ending at `max(end)` with no continuing follower); 1-clip loops require an authored First frame on Clip 1 and `played_frames >= 2`. `H3C_ContinuityProtection` suppresses its late capstone on the looped last clip while keeping Clip 1-rooted exposure/contrast stabilization active. Changing Clip 1's opening frame marks the looped last clip `outdated` (`stale_loop` seam warning) and includes it in Clip 1's regeneration dependencies. Complete full/draft export trims 1 duplicate wrap frame (`1/24` s, preserving 48/72 fps midpoints) when the closing frame is untrimmed (otherwise emitting `loop_tail_trimmed`) and applies a 35 ms raised-cosine cyclic audio crossfade (`status.loop` reports readiness/stale/trim state).

## Cutaways and multi-angle coverage without losing continuity

1. **Independent video `tracks` + `overlap_switches` (`requires: ["timeline-tracks-1"]`):**
   - `tracks: [{id, name, type: "video"|"audio"|"text"}]`; every clip sets `track` and integer `start` (`>= 0`, non-overlapping per track). `Continue` requires an immediately adjacent clip on the **same** track.
   - `overlap_switches: [{id, from, to, at, fade, sound}]` crossfades (`fade: 0..12` frames, `sound: "screen"|from|to`) between overlapping clips on different video tracks — ideal for B-roll / cutaways on Video 2 over a single unbroken performance on Video 1.
2. **Multiple videos per clip (`layers` + `switch`, `requires: ["video-layers-1"]`):**
   - Add up to 3 extra takes in `box.layers[]` (`{id, seed, prompt, first, last, previews, memory: "off"|"scene"|"selected", memories, dialogue}`) sharing the clip's `frames` and clock, plus `switch: {cuts: [{at, to}], fade: 0..12, sound: "screen"|id, align?: {id: {x, y, scale}}}`. Render individual layers via `render_layer`. Every added layer must appear in `cuts`, and the box immediately after a stacked box **must** be `cut: true`.

## Long chains & `H3C_ContinuityProtection`

- **`H3C_ContinuityProtection` node (opt-in graph guidance):** Connect sampling `MODEL` + native Timeline `latent`/`segment` -> `H3C_ContinuityProtection` -> `model` to guider, `latent` to sampler, **returned `segment` to `H3C_SaveSegment`**.
  - Defaults: `enabled: true`, `strength: 0.70`, `mode: "full"` (clamps latent std + replicate-padded 3×3 HF overshoot + mean matching against the clean scene root's exit tail on continuations, and full clip on `ctx=0` `cut_memory` shots; stabilizes `cond_video_latents` video refs too). Switch to `"contrast_only"` for intentional dark-to-bright pans so exposure isn't locked dark. Optional `attention_balance`/`attention_blocks` work on native dense attention only (not Veda sparse attention).
  - Rules: Disable old pixel `context_noise`; incompatible with `H3C_ContextWindows`. Visual chunk patches (`ai_chunk`, `keyframe_chunk`) stay **protected** (rooted at the host clip's base segment, suppressing the late capstone when a keyframe guide is active). Protected shots bypass `H3C_DiskCache`, while fresh, disabled, bridge, `plate_changes`, layer, Arm D `audio_patch`, and GPU Flatten (`render_flatten`) runs pass through with cache/latents intact. Graph edits do not mark takes outdated — Regenerate explicitly.
- **Timeline chain settings & 2-pass wiring:** `"continuation_guide": true|"auto"|false` (default `true`; `false` removes holds but can trigger an opening-frame contrast flash on unanchored `t2va` joins), `"context_noise": true` (pixel stabilization alternative when NOT using `H3C_ContinuityProtection`, optionally paired with `H3C_SigmasTail`), `"audio_feather": N` (lets last `N` carried audio ticks regenerate), `H3C_ContinuationModel`. On 2-pass / frame-interpolated workflows, always wire the 24 fps first-pass decode to `H3C_SaveSegment.guide_frames` so later clips don't inherit interpolated frames or fail `missing_guide_frames`. Watch `seam_warnings` for `mixed_protection` or `stale_continuation`.

## Visual memory

Each remembered moment is a 5-frame native video latent (`<Video N>`) snapped to a 17-frame boundary inside the source box's played footage (never inside carried overlap). Remembered sources must have a saved render first—cuts can reuse an existing saved take when box identity, latents/media, and resolution match (continuations still require current memory sources), and re-rendering/switching takes on a source marks dependents outdated.

| `memory` | What H3 sees | Best used when |
| --- | --- | --- |
| `cast` | Scheduled entities' current looks + place (up to 3 slots via Story `bible`; see `h3-continuity-story`) | **Default choice whenever a `bible` exists** (no manual frame guessing) |
| `scene` | Scene root frame 0 + mid/end view of previous clip (Studio/Story default without `bible`) | In-scene shots where blocking/pose stays close to scene start |
| `scene_tail` | Only 5 frames near the end of the previous clip in the current scene (skips scene-start frame 0) | **In-scene cuts after posture/blocking changed across earlier continuations** |
| `selected` | Up to 3 explicit `memories: [{box, frame, label}]` across any earlier box/scene | Callbacks to a specific prop/place in an earlier box |
| `off` | Nothing (default in raw JSON when omitted!) | Intentionally unrelated new scenes, or continuations needing no earlier recall |

- **At a same-scene cut (`scene`/`selected`/`cast`):** When neither side speaks, H3 supplies a capped trailing replay (up to 22 frames / ~0.92 s, 7 latent tokens of the preceding clip's own played frames—never prior carried overlap) first to carry layout/clothing/motion across the cut without bloating Qwen3-VL/Veda. **`scene_tail`** always stays at its 5-frame closing moment, **`new_scene: true`** cuts never replay the old scene (keeping only compact `cast`/`selected` views), and if either side speaks (`dialogue` cues or `<d>`), H3 falls back to the 5-frame moment before the cut so it doesn't mimic old lip movements. Qwen3-VL reuses cached raw keyframes (`_mem.zip`) or un-post-processed segment MP4s when available, avoiding full-latent VideoVAE decode.

## Join Bridges & splitting

All three active bridge modes live in `timeline.bridges[]` (uniquely keyed by `before: <after_box_id>` on a `cut: true` seam with an abutting same-track predecessor) and save into `manifest["bridges"]` (`stem: bridge@<box_id>`), sharing take history (`h3_takes_list` / `h3_takes_use`), project checkpoints, undo, and multi-track support.

### Choosing a Join Bridge mode

| `mode` | Timeline delta | Anchors & engine | Lengths (24 fps) | Best used when |
| --- | --- | --- | --- | --- |
| `edit` *(In-Place Replace 0s)* | **`0` frames** (`delta_frames = 0`) | Shared `MiniMaxH3ImageToVideo` FLF2VA + 1f-per-end trim (`trim_start_frames = 1`) from `A[V_A - left - 1]` to `B[right]` | `left >= 1`, `right >= 1`, `left + right` in `10..120`; grid-native `17k + 3` presets **`20, 37, 54, 71, 88, 105`** (default `18/19 = 37f`) | **Locked audio tracks, beat-synced edits, mismatched scenes, or any cut where total duration must stay unchanged.** |
| `flf2va` *(FLF2VA Insert)* | `+frames` (full video only) | Same FLF2VA + 1f-per-end trim from `A[V_A - 1]` to `B[0]` | `10..120`; grid-native `17k + 3` presets **`20, 37, 54, 71, 88`** (default `37f`) | Adding deliberate transition time across visually different scenes or imported/trimmed/layered clips (`visible_frames >= 1`). |
| `insert` *(Latent Insert)* | `+frames` (full video only) | Pure `t2va` latent-carry from `A` + freeze of `B` | `12`, `29`, or `46` (default `29f`) | Smooth latent blends between matching scenes when adding time is fine (`visible_frames >= 5`, no locked audio across the cut). |

- **Feature flag & compatibility:** `"join-bridges-1"` is required in `timeline.requires` whenever any bridge uses `mode: "flf2va"` or `"edit"`, or sets `camera`, `seam_mode`, `audio_mode`, or `bypass: true` (pure legacy `insert` bridges omit it). Legacy `mode: "replace"` stays disabled (`replacement.UNAVAILABLE`) — migrate it to `mode: "edit"` or remove it.
- **Universal clip compatibility:** `flf2va` and `edit` work seamlessly across native H3 takes, imported MP4s (`imported-videos-1`), trimmed (`trim_in`/`trim_out`), razor-split (`source_take`), patched (`clip-edits-1`), and multi-layer (`layers`) clips, stretching decoded endpoints via `media._frame_to_rgb` (`crop="disabled"`). `17k + 3` presets generate `G = N + 2 = 17k + 5` frames natively with zero wasted frames and `trim_start_frames = 1` keeps video and audio sample-locked at 24/48/72 fps with zero duplicate endpoint frames.
- **Camera moves, `seam_mode`, and CFG=1 safety:**
  - Optional `camera` (`{movement_id?, variant_id?, movement, direction?, speed?: ""|"slow"|"normal"|"fast", amplitude?: ""|"small"|"normal"|"large"}`) compiles a camera-movement clause automatically — leaving `prompt: ""` is valid whenever `camera` or a non-`"auto"` `seam_mode` is set (`compile_bridge_prompt` emits the FL2VA alignment header automatically).
  - `seam_mode` (`flf2va` and `edit` only): `"auto"` (default — let H3 resolve naturally), `"motion_blur"`, `"rack_focus"`, or `"foreground_pass"`. All cues are CFG=1-safe with zero `lint_screen_fx` tokens; never include `<Video 1>` or raw `@mentions` in FLF2VA/`edit` bridge prompts.
- **Audio & locked recordings (`audio_mode` on `edit`):**
  - `audio_mode: "keep_original"` (default on `edit`): pins audio during sampling via 3-tier `latents.pin_target_audio` precedence (wired `pin_target_audio` lane > overlapping `locked: true, in_full_video: true` track > spliced `A`/`B` clip waveforms) and plays lossless original audio with a 20 ms raised-cosine crossfade on export. `edit` causes **zero** `lock_conflicts` on locked recordings; overlapping `on_screen`/`unknown` dialogue cues surface a non-blocking amber warning (`dialogue_warnings`) instead of blocking.
  - `audio_mode: "regenerate"` (always used on `insert`/`flf2va`, optional on `edit`): generates fresh transition audio trimmed by `trim_start_frames = 1` and crossfaded at the outer boundaries.
- **Surviving-frame bounds & `bypass` A/B:**
  - `edit` requires `V_A - left >= 1` and `V_B - right >= 1` (or **`V_B - right >= 2`** when clip `B` is the final clip with `loop_to_start: true` because wrap-trim removes 1 tail frame). Adjacent active `edit` bridges sharing a middle clip `B` must leave `V_B - right_1 - left_2 >= 1` (`>= 2` if looped last clip).
  - Set `bypass: true` on any `insert`/`flf2va`/`edit` bridge to instantly audition the untouched hard cut on full/draft playback without deleting its rendered take (`kind: "all"` skips bypassed bridges; explicit `kind: "bridges"` still renders them on demand).
- **Splitting:** **Split before Shot N** splits timed `[Shot N]` (`At MM:SS.mmm,`) into two unrendered boxes (`cut: true`, guides stay with shots). For zero-re-render playhead razor splits (`S`), trimming, Branch-from-Frame, and in-clip patching on rendered clips, see `h3-continuity-editing`. Split-at-guide and Guide Recheck are retired.
- **MCP workflow:**
  - Author/update/bypass bridges with `h3_timeline_edit` (`upsert_bridge`, `remove_bridge`) — automatically validates cut preconditions, frame/loop bounds, and `"join-bridges-1"`.
  - Draft mode-aware bridge prompts via `h3_story_draft` (`kind: "bridge"`, passing `before_box_id`, `after_box_id`, `bridge_mode`, `bridge_frames` or `left_frames`/`right_frames`, `camera`, `seam_mode`, `audio_mode`; never auto-renders).
  - Plan and render bridges (native or managed) via `h3_plan_video` / `h3_render_video` (`selection: {"kind": "bridges", "ids": ["<before_box_id>"]}` or `{"kind": "all"}`), inspect status/edge-staleness/dialogue warnings with `h3_timeline_status`, switch bridge takes with `h3_takes_list` / `h3_takes_use`, and rebuild preview/master with `h3_timeline_build_video`. For clip regeneration preflight use `h3_timeline_regeneration` and pass `selection.rebuild_continuity` explicitly; never delete dependent takes without consent.
