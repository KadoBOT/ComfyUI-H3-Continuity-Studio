# Importing external and real-footage videos

You do not have to generate every clip from scratch with MiniMax H3. You can import one or multiple existing videos—clips from external AI video tools or real camera and phone footage—directly onto the Timeline and edit them with the exact same tools as natively generated H3 clips.

Projects containing imported clips record the `imported-videos-1` feature flag so older versions of H3 Continuity open them read-only rather than dropping clip metadata or rejecting clips longer than 362 frames.

## Importing videos onto a lane

Every video lane shows a subtle dotted **Add video** drop box in empty space—both on a blank lane (beside the **+** clip button in multi-track mode) and right after the last clip on a populated lane:

- **Click the dotted box** to open a multi-file picker (`.mp4`, `.mov`, `.webm`, `.mkv`, `.m4v`, `.avi`) and import one or several videos at once in natural filename order.
- **Drag and drop** one or more video files directly onto the dotted box or anywhere on a video lane to place them consecutively onto that lane.
- **Single-step undo:** Multi-file imports land as one undoable Timeline action (++ctrl+z++ / ++cmd+z++). If one file in a batch fails to decode, the rest still import and Studio reports only the failed file.

### Instant CPU ingest and normalization

Importing runs purely on CPU via PyAV—no ComfyUI GPU queue is required just to load footage onto the Timeline:

- **Arbitrary clip duration:** Imported clips lift H3's 362-frame (~15.1 s) single-clip cap, so longer real footage stays intact as one clip without being chopped up on import.
- **Fast-copy vs. automatic CFR normalization:** Clean 24/48/72 fps H.264/HEVC MP4s without B-frames or rotation metadata copy directly without video re-encoding. Variable-frame-rate (VFR) phone recordings, rotated portrait footage (90°/180°/270°), B-frame streams, odd dimensions, and `.mov`/`.webm`/`.mkv`/`.avi` files are automatically rotated upright and normalized to constant-frame-rate 24 fps MP4 (`max_b_frames=0`) so browser scrubbing, razor splits, and `[In, Out]` patch markers stay frame-accurate.
- **Audio and silent clips:** Audio tracks are extracted into the segment's PCM waveform for full-video export, stacks, mute/duck, and AI audio encoding. Silent videos import cleanly and can even receive new AI-generated sound via [Audio-only range patches](video-editing.md#audio-only-range-patches).

## Editing imported clips inline

Imported clips start immediately in the **done** state and support the full [Editing clips, patches, and audio](video-editing.md) workflow:

- **Instant CPU NLE tools:** Left/right non-destructive trim (`trim_in` / `trim_out`), Slip/Slide (++shift++ + drag), Razor Split (++s++), Freeze frame, reordering, multi-track placement, audio lanes, CPU Mute/Duck, and draft/master full-video export all work with zero GPU queue.
- **Lazy on-demand VAE encoding for AI edits:** When you run a **Visual AI** chunk patch, **Fix frame** keyframe patch, **Regenerate audio (AI)** patch, **Continue** into a following clip, **Insertion Bridge**, or **Visual Memory**, `H3C_Timeline` encodes the imported footage through your connected `vae` (and `audio_vae` when carrying audio) automatically at render time:
    - **Clips `<= 362` frames (~15 s):** Encoded once and cached per `(width, height)` inside a disposable `.latent_cache/` sidecar so repeat patches reuse the cache without mutating the immutable segment or invalidating downstream bridges.
    - **Long footage (`> 362` frames):** Only the local `[In, Out]` snapped window (plus its prefix/suffix carry pins) is encoded in memory—so you can surgically AI-edit a few seconds inside a multi-minute clip without running out of VRAM.
- **Never auto-outdated:** Editing notes, prompts, seeds, or Timeline settings never marks an imported clip outdated or queues it in **Render remaining**. To replace an imported clip with a fresh H3 generation, click **Regenerate with H3** (the original imported footage is archived in **Takes** so you can switch back at any time).
- **Match Timeline size:** If an imported clip's resolution or orientation differs from your Timeline's `width × height` (for example, importing 9:16 portrait footage into a 16:9 Timeline), Studio shows a non-blocking **Match Timeline size** button (snapped to multiples of 32) in the Clip/Patch panels and above an initially empty Timeline.
- **Missing media & Relink:** If a project JSON is imported without its sequence folder (or an imported video file is removed on disk), the clip shows a **Missing video** state, is skipped by **Render remaining**, and offers a one-click **Relink video** button to re-attach the file.

## Example: inline AI edit on an imported video

The screenshot below shows an imported video edited inline in Studio using **Visual AI** + **AI Assist**:

1. The external video (`960×544`, 24 fps, 158 frames / `6.58 s`) was imported onto the Timeline.
2. In the closing shot (`3.04 s–6.58 s`, 85 frames), **AI Assist** inspected the clip and drafted a **Visual AI** patch with **Continue to end** (`continue_to_end`) asking the grey-haired man in the navy coat to raise his free left hand and put on a propeller beanie while keeping the phone pressed to his ear.
3. Rendering the patch lazily encoded the imported footage through H3's VAEs and composited the edited tail cleanly onto the original clip.

[![Studio showing an inline Visual AI patch and AI Assist conversation on an imported video](../assets/screens/import-video-inline-edit.jpg)](../assets/screens/import-video-inline-edit.jpg)

### Before and after comparison

Both videos below have the exact same duration (`6.58 s`, 158 frames at 24 fps, `960×544`)—only the closing timestamp (`3.04 s–6.58 s`) was edited inline in Studio:

=== "Original imported video"

    <video controls playsinline preload="metadata" src="../../assets/videos/import-edit-original.mp4" style="width: 100%; max-width: 960px; border-radius: 6px;">
      <source src="../../assets/videos/import-edit-original.mp4" type="video/mp4">
    </video>

    [Open or download original MP4](../assets/videos/import-edit-original.mp4)

=== "Edited version (inline patch on 3.04 s–6.58 s)"

    <video controls playsinline preload="metadata" src="../../assets/videos/import-edit-patched.mp4" style="width: 100%; max-width: 960px; border-radius: 6px;">
      <source src="../../assets/videos/import-edit-patched.mp4" type="video/mp4">
    </video>

    [Open or download edited MP4](../assets/videos/import-edit-patched.mp4)
