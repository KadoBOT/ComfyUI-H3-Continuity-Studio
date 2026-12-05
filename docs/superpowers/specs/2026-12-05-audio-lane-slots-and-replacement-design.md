# Audio Lane `@audio4+` Slots & Timing-Preserving Audio Replacement

**Date:** 2026-12-05
**Size:** Small change

## Intent & Why
Uploaded Timeline audio lanes currently allocate from `audio1..audio3`, colliding with the node's 3 wired audio inputs (`audios.audio1..audio3`) — e.g., when a workflow wires an audio-reactive node (`H3StereoStemPacker`) into `audios.audio1` while the Story also has an uploaded song. Separately, clicking **Replace** on an audio lane and choosing another reference (`@audio1`) currently runs `switchReference` (rewriting prompts to `@audio1` and disabling the lane), discarding the lane's trims, start/source offsets, and per-box splits (`box_windows`).

## Goals
1. **Uploaded audio lanes start at `@audio4+`:** New uploaded audio lanes allocate the lowest unused slot from `@audio4` upward, sharing the `audio4+` namespace with `voice_clips` so neither collides with wired `audio1..audio3` nor with each other (matching how Studio pictures start at `@image17` after wired `image1..16`).
2. **Backward compatibility:** Existing timelines with uploaded clips on `audio1..audio3` and connected-audio lanes on `audio1..audio3` remain valid everywhere (parser, dialogue, timed text, prepare, API contracts). H3's per-box limit of 3 active audio references remains enforced by `box_slots`/`plan_box`.
3. **Audio-lane Replace preserves timing & splits:** Clicking **Replace** on an audio lane (e.g., `@audio4`) and choosing another audio reference (e.g., `@audio1`) binds `reference_replacements["audio4"] = {"source": "audio1"}` instead of running `switchReference`. Prompts keep `@audio4`, the lane stays active, and per-box slicing (`start`, `source_start`, `duration`, and locked `box_windows` splits/reorders) runs cleanly over `@audio1`.
4. **Locked `box_windows` survive Replace & Restore:** Replacing or restoring an audio lane's source re-binds `clip.box_windows.source` to the new effective origin while keeping `box_windows.placement` and `box_windows.by_box` intact (instead of blocking Replace and forcing an unlock that destroys splits).

## Non-Goals & Anti-Goals
- **No soundtrack/conditioning split:** Replace is a genuine replacement for both H3 conditioning and `In the full video` playback. If a user needs a separate final mix after using a DSP-packed node like `H3StereoStemPacker`, they mux it externally or uncheck `In the full video`.
- **No change to non-lane Replace:** Replacing images, videos, or voice clips with another existing reference continues using `switchReference` as today.
- **No silent lane collisions:** `audio_clips` and `voice_clips` must never be allowed to share a slot, and `audio4+` clips without a `file` cannot exist unless backed by a valid replacement.

## Constraints
- Backend (`h3_continuity/timeline.py`, `dialogue.py`, `timed_text.py`, `audio_tracks.py`, `timeline_api/contracts.py`, `timeline_api/artifacts.py`) and frontend (`web/h3c_audio_lanes.mjs`, `h3c_voices.mjs`, `h3c_dialogue.mjs`, `h3c_timed_text.mjs`, `h3c_timeline_model.mjs`, `h3c_reference_replacements.mjs`, `h3c_timeline_editor.mjs`) must agree on valid audio lane slots (`audio[1-9]\d*`).
- `reference_replacements` already resolves `{source: "audio1"}` in `check_lazy_status`, `audio_tracks.load_sources`, `reference_replacements.media`, and `audio_tracks.for_box`; `validate_box_audio` continues preventing raw aliases of box-bound audio and aliased audio RefMods on box-bound lanes.
- Module cache-bust versions (`node tools/module_versions.mjs`) must stay synced after JS edits.

## Approaches Considered
1. **Real Replace + opt-in "Keep original upload in full video" toggle:** Replace defaults to replacing both H3 and full video, with an extra checkbox on replaced lanes to keep the original upload for full-video muxing. Trades an extra conditional flag/UI control for one-lane DSP conditioning + clean full-video audio.
2. **Two separate lanes (`@audio1` for H3 + disabled `@audio4` for full video):** Allow computed wired nodes (no `mediaFile`) on lanes and keep two parallel lanes. Zero new replacement options, but requires manually mirroring trims and box splits blind without a waveform.
3. **Pure Replace (Selected):** Uploaded audio lanes allocate from `@audio4+`, and replacing an audio lane with another reference (`@audio1`) uses `reference_replacements` while preserving trims and locked `box_windows`. Chosen by the user for simplicity and honesty: Replace always means actual replacement, with external muxing if a DSP conditioning signal shouldn't be in the final video.

## Decisions Made
- **Selected approach:** Approach 3 (Pure Replace).
- **Slot allocation:** New uploaded audio lanes share `@audio4+` with `voice_clips`, checking `audio_clips`, `voice_clips`, `disabled_refs`, `reference_replacements`, prompts, `timed_text`, `dialogue`, and `bible` to avoid reusing referenced slots.
- **Audio-lane Replace behavior:** `ReferenceReplacements` uses `setReferenceReplacement(state, slot, {source})` when `slot` is an `audio_clips` lane (with updated dialog copy explaining timing/splits are preserved), and keeps `switchReference` for non-lane references.
- **Box-window re-binding:** `setReferenceReplacement` and `restoreReferenceReplacement` update `box_windows.source` in place for any affected `audio_clips` lane rather than rejecting locked lanes; `replacementProblem` in the editor no longer disables Replace/Restore for locked audio lanes (only RefMod/cycle/same-type rules still apply).

## Left to the Builder
- Exact shared slot-allocator helper structure between `h3c_voices.mjs` and `h3c_audio_lanes.mjs`.
- Numeric slot sorting (`slot_number`) where lexicographical sorting (`audio10` vs `audio4`) could misorder slots.
- Updating existing unit tests (including `tests/web/audio_window_controls.test.mjs`, where locked-source replacement previously asserted an unlock error) and adding focused Python + JS tests covering `@audio4+` allocation, disjointness with `voice_clips`, legacy `audio1..3` compatibility, audio-lane Replace with `{source: "audio1"}`, and `box_windows` preservation across Replace/Restore.
