# Audio Lane `@audio4+` Slots & Timing-Preserving Replacement Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Allocate newly uploaded Timeline audio lanes starting from `@audio4+` (shared with `voice_clips`) so they never collide with wired `audio1..3`, and make audio-lane Replace bind `reference_replacements` while preserving trims, chunking, and locked `box_windows` splits.

**Architecture:** Widen backend and frontend audio-lane slot validation from `audio1..3` to any canonical `audio[1-9]\d*` (keeping `audio1..3` valid for connected lanes and existing projects, while requiring uploaded `file` on `audio4+` lanes and disjoint slots with `voice_clips`). Route audio-lane Replace in `ReferenceReplacements` through `setReferenceReplacement` instead of `switchReference`, and re-bind `box_windows.source` in place on Replace/Restore while still rejecting aliased audio RefMods on box-bound lanes.

**Tech Stack:** Python (`unittest` via `COMFY_ROOT=.../ComfyUI` + embedded Python or `node tests/run.mjs`), ES modules (`node --test`), `node tools/module_versions.mjs`.

**Spec:** [docs/superpowers/specs/2026-12-05-audio-lane-slots-and-replacement-design.md](../specs/2026-12-05-audio-lane-slots-and-replacement-design.md)

## Global Constraints
- Uploaded audio lanes allocate from `@audio4+`, sharing the namespace with `voice_clips`; neither may collide with wired `audio1..3` or with each other.
- Legacy timelines with uploaded clips on `audio1..3` and connected-audio lanes on `audio1..3` remain valid everywhere.
- H3's per-box limit of 3 active audio references (`MAX_REF_AUDIOS = 3`) remains unchanged.
- Pure Replace only: no soundtrack/conditioning split flag; Replace replaces both H3 conditioning and `In the full video` playback.
- Non-lane Replace (images, videos, voice clips) continues using `switchReference` when picking another existing reference.
- `box_windows` integrity (`saved.source == origin` and `saved.placement == placement(clip)`) remains enforced on parse/validation; `validate_box_audio` still rejects raw aliases of box-bound audio and aliased audio RefMods on box-bound lanes.
- JS cache-bust query strings must pass `node tools/module_versions.mjs --check`.

## Review Focus
1. **Dangling `audio4+` lane without `file`:** A Timeline JSON with `audio_clips: [{"slot": "audio4", ...}]` and no `"file"` must be rejected by `timeline.parse()` (since `audio4+` has no wired node socket), while `audio1..3` without `"file"` stays valid as a connected lane. -> Pinned in Task 1.
2. **Slot collision between `audio_clips` and `voice_clips`:** `timeline.parse()` must reject a slot appearing in both `audio_clips` and `voice_clips`, and both JS allocators must inspect `audio_clips`, `voice_clips`, `disabled_refs`, `reference_replacements`, prompts, `timed_text`/`text_lanes`, `dialogue`, and `bible`. -> Pinned in Tasks 1 & 2.
3. **Aliased audio RefMod onto a box-bound lane:** Replacing a locked `box_windows` lane with an active audio RefMod source must throw in `setReferenceReplacement` and be filtered out of Replace choices (matching `reference_replacements.py`). -> Pinned in Task 3.
4. **Transitive replacement & Restore of locked `box_windows`:** Replacing `audio4 -> audio1`, then replacing `audio1 -> audio2`, then restoring `audio1` and `audio4` must keep `box_windows.source` equal to `sourceOrigin(state, clip)` at every step without altering `placement` or `by_box`. -> Pinned in Task 3.
5. **Numeric slot ordering (`audio10` vs `audio4`):** Soundtrack ordering in `audio_tracks.marked`, `timeline_api/artifacts.py`, and `h3c_timeline_model.mjs:soundtrackSlots` must sort `audio4` before `audio10`. -> Pinned in Tasks 1 & 2.

---

### Task 1: Backend `@audio4+` Audio Lane Support, Numeric Ordering & Replacement Slicing

**Files:**
- Modify: `h3_continuity/timeline.py:263-267,351-398`
- Modify: `h3_continuity/dialogue.py:18,54-57`
- Modify: `h3_continuity/timed_text.py:52-53`
- Modify: `h3_continuity/audio_tracks.py:120`
- Modify: `h3_continuity/timeline_api/contracts.py:177,190,212`
- Modify: `h3_continuity/timeline_api/artifacts.py:165-166`
- Modify: `tests/python/test_dialogue.py:98`
- Create: `tests/python/test_audio_lane_slots_and_replacement.py`

**Interfaces:**
- Produces: `h3_continuity.timeline.is_audio_slot(name: str) -> bool` (matches `^audio[1-9]\d*$`), widened `audio_clips` / `dialogue` / `timed_text` / JSON schema validation accepting `audio[1-9]\d*`.
- Consumes: `h3_continuity.timeline.slot_number`, `h3_continuity.reference_replacements`, `h3_continuity.audio_tracks`, `h3_continuity.audio_windows`.

- [ ] **Step 1: Write the failing Python tests**

Create `tests/python/test_audio_lane_slots_and_replacement.py` with tests covering:
- `test_uploaded_audio_lane_on_audio4_and_higher_parses_and_maps_to_audio1_tag`: parses a timeline with `audio_clips` on `audio4` (with `file`) and `audio10` (with `file`), asserts `box_slots` maps `@audio4` to `<Audio 1>`, and asserts legacy uploaded/connected clips on `audio1..3` still parse.
- `test_audio4_lane_requires_uploaded_file_and_cannot_collide_with_voice_clip`: asserts `parse` raises `ValueError` for `audio4` without `"file"` and for `audio4` present in both `audio_clips` and `voice_clips`, while `audio1` without `"file"` parses.
- `test_dialogue_timed_text_and_contracts_accept_audio4`: asserts `dialogue.validate`, `timed_text.validate`, and `contracts` schema accept `audio4` and `audio10`, and reject `"audio0"` / `"video1"`.
- Update `tests/python/test_dialogue.py:98`: change `self.check_rejected(cues(cue(slot="audio4")), "audio1, audio2 or audio3")` to `self.check_rejected(cues(cue(slot="audio0")), "audio slot")` so invalid audio slots are still rejected while `audio4` is valid.
- `test_marked_soundtrack_sorts_numerically`: asserts `audio_tracks.marked` returns `[audio4, audio10]` (not `[audio10, audio4]`).
- `test_audio4_replaced_by_wired_audio1_slices_reactive_waveform_with_box_windows`: builds a timeline with `audio4` (with `start=0, source_start=2, duration=6`, `box_windows` split across 2 boxes) and `reference_replacements={"audio4": {"source": "audio1"}}`, runs `audio_tracks.load_sources`, `reference_replacements.media`, and `audio_tracks.for_box` over a distinct ramp tensor on `audios={"audio1": ...}`, asserts `audio4`'s per-box waveform matches the exact slices from `audio1`'s ramp (and not `audio4`'s file), and asserts adding `@audio1` directly to a prompt still raises the raw-alias error from `validate_box_audio`.

- [ ] **Step 2: Run the new test file to verify it fails**

Run: `$env:COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI"; C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe -m unittest tests.python.test_audio_lane_slots_and_replacement -v`
Expected: FAIL (`audio clips need unique audio1, audio2 or audio3 slots` and `dialogue`/`timed_text` slot rejections).

- [ ] **Step 3: Implement backend `@audio4+` slot support and numeric sorting**

1. `h3_continuity/timeline.py`:
   - Add `is_audio_slot(name) -> bool` returning `isinstance(name, str) and re.fullmatch(r"audio[1-9]\d*", name) is not None`. Simplify `is_voice_slot(name)` to `is_audio_slot(name) and slot_number(name) > MAX_REF_AUDIOS`.
   - In `parse()` (`audio_clips` loop): accept `is_audio_slot(clip.get("slot"))` with uniqueness; if `clip["slot"] not in AUDIO_SLOTS and "file" not in clip`, raise `_error(f"uploaded audio clip {clip['slot']} needs an audio file")`.
   - In `parse()` (`voice_clips` loop): if `clip["slot"] in audio_slots`, raise `_error(f"{clip['slot']} has both an audio clip and a voice clip")`.
2. `h3_continuity/dialogue.py`:
   - Replace `recording.get("slot") not in RECORDING_SLOTS` check with `not rules.is_audio_slot(recording.get("slot"))` (updating error text to `f"{name} needs a recording on an audio slot"`).
3. `h3_continuity/timed_text.py`:
   - Replace `value.get("audio_slot") not in ("audio1", "audio2", "audio3")` with `not isinstance(value.get("audio_slot"), str) or re.fullmatch(r"audio[1-9]\d*", value["audio_slot"]) is None` (error message: `"must be a canonical audio slot such as audio1 or audio4"`).
4. `h3_continuity/audio_tracks.py`:
   - In `marked()`: sort `timeline.audio_clips` by `key=lambda clip: rules.slot_number(clip['slot'])`.
5. `h3_continuity/timeline_api/contracts.py`:
   - Define `AUDIO_SLOT = {"type": "string", "pattern": r"^audio[1-9][0-9]*$"}`.
   - Use `AUDIO_SLOT` for `audio["slot"]` and `audio_clip` binding `"slot"`, and remove `maxItems=3` from `"audio_clips": _array(audio)`.
6. `h3_continuity/timeline_api/artifacts.py`:
   - Sort `soundtrack` by `key=lambda clip: rules.slot_number(clip["slot"])` (importing `timeline as rules` or `int(clip["slot"][5:])`).

- [ ] **Step 4: Run targeted Python tests (new + existing audio/dialogue/timed_text/contracts tests)**

Run: `$env:COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI"; C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe -m unittest tests.python.test_audio_lane_slots_and_replacement tests.python.test_audio_windows tests.python.test_audio_window_conditioning tests.python.test_audio_window_persistence tests.python.test_audio_window_soundtrack -v`
Expected: PASS (0 failures, 0 errors).

- [ ] **Step 5: Commit Task 1**

```bash
git add h3_continuity/timeline.py h3_continuity/dialogue.py h3_continuity/timed_text.py h3_continuity/audio_tracks.py h3_continuity/timeline_api/contracts.py h3_continuity/timeline_api/artifacts.py tests/python/test_dialogue.py tests/python/test_audio_lane_slots_and_replacement.py
git commit -m "feat(audio): support @audio4+ audio lanes and numeric soundtrack sorting"
```

---

### Task 2: Frontend Shared `@audio4+` Allocator & Audio-Slot Widening

**Files:**
- Modify: `web/h3c_voices.mjs:7-20`
- Modify: `web/h3c_audio_lanes.mjs:20,303-310,350-356,422-432`
- Modify: `web/h3c_dialogue.mjs:10,82-84`
- Modify: `web/h3c_timed_text.mjs:33`
- Modify: `web/h3c_timeline_model.mjs:1079-1081`
- Create: `tests/web/audio_lane_slots_and_replacement.test.mjs`

**Interfaces:**
- Produces: `freeAudioSlot(state)` exported from `web/h3c_voices.mjs` (also used by `freeVoiceSlot(state)` so both voice clips and uploaded audio lanes share one `audio4+` allocator).
- Consumes: `model.mentions`, `model.MAX_REF_AUDIOS` from `web/h3c_timeline_model.mjs`.

- [ ] **Step 1: Write the failing JS tests**

Create `tests/web/audio_lane_slots_and_replacement.test.mjs` with tests covering:
- `uploaded audio lanes allocate from audio4+ and never collide with wired audio1..3 or voice clips`:
  - With `audio1` wired in `connected().audios`, `AudioLanes.addFile` allocates `audio4` (not `audio2`).
  - With `voice_clips: [{slot: 'audio4', ...}]`, `AudioLanes.addFile` allocates `audio5`.
  - With `audio_clips: [{slot: 'audio4', ...}]`, `freeVoiceSlot(state)` returns `audio5`.
  - With `audio4` in `disabled_refs`, `audio5` in `reference_replacements`, `audio6` mentioned in a box prompt, `audio7` in `timed_text.audio_slot`, and `audio8` in `dialogue.cues[0].recording.slot`, `freeAudioSlot(state)` returns `audio9`.
- `dialogue, timed text, timed-text lane picker, and soundtrackSlots handle audio4+ and numeric order`:
  - `cueProblem` returns `''` for `recording.slot = 'audio4'` and rejects `'audio0'`.
  - `validateTimedText` accepts `audio_slot: 'audio4'` and rejects `'audio0'`.
  - `AudioLanes.renderText()` populates the `Text audio lane` `<select>` with `@audio4` when an `audio4` clip exists.
  - `model.soundtrackSlots` returns `['audio4', 'audio10']` (numeric order).

- [ ] **Step 2: Run the new JS test file to verify it fails**

Run: `node --test tests/web/audio_lane_slots_and_replacement.test.mjs`
Expected: FAIL (allocates `audio2`/`audio1`, rejects `audio4` in `cueProblem`/`validateTimedText`).

- [ ] **Step 3: Implement shared `@audio4+` allocator and frontend slot widening**

1. `web/h3c_voices.mjs`:
   - Export `freeAudioSlot(state)` collecting used audio slots from: `state.audio_clips` (`slot`), `state.voice_clips` (`slot`), `state.disabled_refs`, `Object.keys(state.reference_replacements ?? {})`, `Object.values(state.reference_replacements ?? {}).map(r => r?.source)`, `state.refmods` (`slot`), mentions in `[state.prompt, ...state.boxes.map(b => b.prompt), ...(state.bridges ?? []).map(b => b.prompt)]`, `state.bible?.entities` (`voice_clip`), `state.timed_text?.audio_slot`, `(state.text_lanes ?? []).map(l => l.attachment?.audio_slot)`, and `(state.dialogue?.cues ?? []).map(c => c.recording?.slot)`. Loop from `FIRST_SLOT = 4` (`audio4`, `audio5`, ...) until unused.
   - Make `freeVoiceSlot(state)` delegate to `freeAudioSlot(state)`.
2. `web/h3c_audio_lanes.mjs`:
   - Import `freeAudioSlot` from `./h3c_voices.mjs`.
   - Keep `CONNECTED_SLOTS = Array.from({length: model.MAX_REF_AUDIOS}, (_, i) => \`audio${i + 1}\`)` for `connectedSelect` (`addConnected`).
   - In `addFile(file)`: allocate `const slot = freeAudioSlot(this.editor.state)` (removing the 3-slot cap error on upload).
   - In `renderText()`: build the `Text audio lane` `<select>` options from unique slots across `[...this.clips.map(c => c.slot), ...CONNECTED_SLOTS, value.audio_slot].filter(Boolean)` sorted numerically by slot number.
3. `web/h3c_dialogue.mjs`:
   - Replace `SLOTS.includes(...)` with `/^audio[1-9]\d*$/.test(cue.recording?.slot ?? '')` and update error copy to `'Choose a recording uploaded on an audio slot.'`.
4. `web/h3c_timed_text.mjs`:
   - Replace `!['audio1', 'audio2', 'audio3'].includes(value.audio_slot)` with `!/^audio[1-9]\d*$/.test(value.audio_slot ?? '')` (error message: `'must be a canonical audio slot such as audio1 or audio4'`).
5. `web/h3c_timeline_model.mjs`:
   - In `soundtrackSlots(state)`: sort numerically via `(a, b) => slotNumber(a) - slotNumber(b)`.

- [ ] **Step 4: Run JS tests to verify Task 2 passes**

Run: `node --test tests/web/audio_lane_slots_and_replacement.test.mjs tests/web/dialogue.test.mjs`
Expected: PASS.

- [ ] **Step 5: Commit Task 2**

```bash
git add web/h3c_voices.mjs web/h3c_audio_lanes.mjs web/h3c_dialogue.mjs web/h3c_timed_text.mjs web/h3c_timeline_model.mjs tests/web/audio_lane_slots_and_replacement.test.mjs
git commit -m "feat(web): allocate uploaded audio lanes from @audio4+ sharing voice pool"
```

---

### Task 3: Timing-Preserving Audio-Lane Replace & Locked `box_windows` Re-binding

**Files:**
- Modify: `web/h3c_timeline_model.mjs:9,1667-1704`
- Modify: `web/h3c_reference_replacements.mjs:4,67,77-84,175-197`
- Modify: `web/h3c_timeline_editor.mjs:13,3315-3320`
- Modify: `web/h3c_audio_lanes.mjs:694-696`
- Modify: `tests/web/audio_window_controls.test.mjs:34-36`
- Modify: `tests/web/audio_lane_slots_and_replacement.test.mjs`

**Interfaces:**
- Consumes: `sourceOrigin` from `web/h3c_audio_windows.mjs`, `effectiveRefmods`, `setReferenceReplacement`, `restoreReferenceReplacement`, `switchReference` from `web/h3c_timeline_model.mjs`.
- Produces: `setReferenceReplacement` and `restoreReferenceReplacement` re-binding `box_windows.source` on affected `audio_clips` lanes (and rejecting active audio RefMods on box-bound lanes); `ReferenceReplacements` routing audio-lane Replace through `setReferenceReplacement`.

- [ ] **Step 1: Write the failing JS tests**

Extend `tests/web/audio_lane_slots_and_replacement.test.mjs` with tests covering:
- `replacing an audio lane with a wired audio source preserves lane timing, prompts, and box_windows`:
  - State with `audio_clips: [{slot: 'audio4', file: ..., start: 1, source_start: 5, duration: 10, box_windows: ...}]`, prompt mentioning `@audio4`, and wired `audio1` in `sources().audios`.
  - Opening `ReferenceReplacements` on `'audio4'` offers `'audio1'` as a choice and shows lane-replacement copy (not "switches every use to its name and disables @audio4").
  - Clicking the `'audio1'` choice sets `state.reference_replacements.audio4 = {source: 'audio1'}`, leaves prompts mentioning `@audio4`, keeps `'audio4'` enabled (not in `disabled_refs`), keeps `clip.start/source_start/duration` and `clip.box_windows.by_box`/`placement` intact, and updates `clip.box_windows.source` to `{source: 'audio1'}`.
  - Calling `restore('audio4')` clears `reference_replacements`, keeps `box_windows.by_box`/`placement` intact, and restores `clip.box_windows.source` back to `{file: clip.file}`.
- `transitive replacement and restore keep box_windows.source synchronized`:
  - With `audio4` locked and replaced by `audio1`, replacing `audio1 -> audio2` updates `audio4.box_windows.source` to `{source: 'audio2'}`; restoring `audio1` updates it back to `{source: 'audio1'}`.
- `box-bound audio lane rejects active audio RefMod replacement`:
  - Calling `setReferenceReplacement` on a locked `audio4` with `{source: 'audio1'}` where `audio1` is an active audio RefMod throws `/RefMod/i`, and `ReferenceReplacements.open('audio4')` omits that RefMod from choices.
- `non-lane Replace (images and voice clips) still uses switchReference`:
  - Opening `ReferenceReplacements` on `'image17'` (or a `voice_clips` `'audio5'`) and clicking `'image1'` (or `'audio1'`) rewrites prompts and disables the old slot just as before.
- Update `tests/web/audio_window_controls.test.mjs:35`: replace the old assertion that `setReferenceReplacement` throws `/unlock/i` with asserting that `setReferenceReplacement(editor.state, 'audio1', {file: ...}, {audios: []})` succeeds, preserves `clip.box_windows.by_box` & `placement`, and updates `clip.box_windows.source` to `{file: ...}` (while `editAudioClip` and `switchReference` still throw `/unlock/i`).

- [ ] **Step 2: Run the JS tests to verify they fail**

Run: `node --test tests/web/audio_lane_slots_and_replacement.test.mjs tests/web/audio_window_controls.test.mjs`
Expected: FAIL (`Unlock audio from boxes before replacing its source.` and `switchReference` disabling `audio4`).

- [ ] **Step 3: Implement audio-lane Replace & `box_windows` re-binding**

1. `web/h3c_timeline_model.mjs`:
   - Import `sourceOrigin` alongside `audioSourceLocked` from `./h3c_audio_windows.mjs`.
   - Add small helper `rebindLockedAudioWindows(state)` that updates `clip.box_windows.source = sourceOrigin(state, clip)` for each `clip` in `state.audio_clips ?? []` that has `clip.box_windows`.
   - Add helper `boxBoundRefmodProblem(state, replacements)`: builds `candidate = {...state, reference_replacements: replacements}` and checks whether any `clip` in `state.audio_clips ?? []` with `clip.box_windows` resolves to an active audio RefMod in `effectiveRefmods(candidate)`. If so, throw `Error('Box-bound audio cannot use an aliased audio RefMod; unlock it first.')`.
   - In `setReferenceReplacement(state, slot, replacement, pools)`: remove the `audioSourceLocked(state, slot)` throw; call `boxBoundRefmodProblem(state, replacements)` before committing `state.reference_replacements = replacements`; call `rebindLockedAudioWindows(state)` after committing.
   - In `restoreReferenceReplacement(state, slot)`: remove the `audioSourceLocked(state, slot)` throw; call `boxBoundRefmodProblem(state, replacements)` before committing; call `rebindLockedAudioWindows(state)` after committing.
   - Keep `switchReference(state, from, to, pools)` throwing on `audioSourceLocked` (it is only for non-lane references).
2. `web/h3c_reference_replacements.mjs`:
   - Add helper `isAudioLane(slot)` returning `(this.state?.audio_clips ?? []).some(clip => clip.slot === slot)`.
   - In `open(slot)`:
     - When `!preview && this.isAudioLane(slot)`, set message text to `` `Choosing a reference or uploading replaces the audio source under @${slot} while keeping its timeline placement and splits.` ``.
     - In the choices loop, test candidates with `setReferenceReplacement(structuredClone(this.state), slot, replacement, this.sources())` when `this.isAudioLane(slot)` (and `switchReference(...)` otherwise).
   - In `apply(replacement)`:
     - When `replacement.source && !this.isAudioLane(this.slot)`, call `switchReference(...)`.
     - Otherwise (upload OR audio-lane `{source}`), call `setReferenceReplacement(this.state, this.slot, replacement, this.sources())` and ensure `this.slot` is removed from `this.state.disabled_refs`.
   - In `upload(file)`: remove the `audioSourceLocked(this.state, this.slot)` guard so uploading a replacement into a locked audio lane works identically.
3. `web/h3c_timeline_editor.mjs`:
   - Remove the `replacementProblem: ref => audioSourceLocked(...)` block on `fillReferenceSwitches` (line 3318) and remove unused `audioSourceLocked` import if no longer used in `h3c_timeline_editor.mjs`.
4. `web/h3c_audio_lanes.mjs`:
   - Update line 695 hint text from `'Unlock before moving, trimming or replacing this recording. '` to `'Unlock before moving or trimming this recording. '`.
5. Run `node tools/module_versions.mjs` to update JS `?v=` cache-bust query strings.

- [ ] **Step 4: Run targeted tests, module version check, and full regression suite**

Run:
1. `node tools/module_versions.mjs --check`
2. `node tests/run.mjs`
3. `git diff --check`
Expected: `module_versions` clean (0 drift), all JS + Python tests pass (0 failures), `git diff --check` empty.

- [ ] **Step 5: Commit Task 3**

```bash
git add web/ tests/
git commit -m "feat(web): preserve audio lane timing and box_windows on Replace and Restore"
```
