# H3 Music Video Studio Guide

This guide covers end-to-end music video production using **ComfyUI-H3-Continuity-Studio** in **Music Video Workspace Mode** (`workspace_mode: "music_video"`) together with the companion extension pack **`packages/ComfyUI-H3-MusicVideo`**.

## 1. Quick Start

1. Load the clean starter workflow: `examples/music_video_starter.json` (MIT-compatible core graph with `H3C_Timeline`, `H3C_ContinuityProtection`, `CFGGuider 4.0`, `H3C_DiskCache`, and `H3C_SaveSegment`).
2. Open Studio **Settings -> Workspace Mode -> Music Video**. Narrative-only panels (`Story`, `SceneMap`, `ReferencePreparation`, `Bridge`, and multi-pass `StillPromptPreparation`) hide automatically and restore cleanly if you switch back to `Standard`.
3. Connect two audio inputs on `H3C_Timeline`:
   - `audios`: Stereo-Stem packed control audio (`H3MV_StereoStemPacker`, `CH-L` = gated/AGC vocals, `CH-R` = weighted drums/bass/other) with `pin_target_audio = True`.
   - `master_audio`: Your original uncompressed 48 kHz 24-bit Master WAV. Studio playback and final muxing use `master_audio` so packed stems never leak into the rendered music video.

## 2. Beat Grid, Section Markers & Lyric Sync

- In the **Audio Lane**, enter the song **BPM** and **Beats/bar**, click **Apply BPM grid**, add section markers (`Intro`, `Verse`, `Chorus`, `Bridge`, `Outro`), and click **Quantize clips to beats**.
  - Continuing shots (`cut: false`) stay strictly on the H3 `17k+5 / 17k` latent grid so `_drop_conflict` never triggers; `exact: true` is reserved strictly for clips ending on a `cut: true` boundary.
- Import timed `.lrc`, `.srt`, or Whisper JSON lyrics and click **Inject lyrics into clips**:
  - Clips with **On-screen vocals (Singing)** enabled receive `<|lyrics_start|>...<|lyrics_end|>` and run cut-bleed checks automatically.
  - Rear, wide, and instrumental clips stay unmarked (`Rear / Closed-Lip`) so H3 never hallucinates phantom lip movement.

## 3. Body & Dance Pose Maps (`DWPose` + `AddGuide` / `Wan-Animate`)

Two complementary pose workflows are built in:

1. **Pose-Guided H3 (`H3MV_DWPoseExtractor` -> `H3MV_PoseGuideExport`):** Extracts 17-frame-aligned pose keyframes (`[0, 17, 34, ...]`) into `output/h3_previews/` for `H3C_Timeline` `First` / `Last` / `MiniMaxH3AddGuide` shot guides.
2. **Pose-Locked Hybrid (`H3MV_FPSNormalize24` -> `H3MV_PoseClipIngest`):** Normalizes 16 fps Wan-Animate / VACE dance renders smoothly to 24 fps CFR (32 px-aligned, zero 2:3 judder) and ingests them via `imported-videos-1` with lazy 39-frame tail-latent encoding for downstream H3 `tail_carry` continuations.
   - **Continuity Protection tip:** Prepend a native H3 establishing shot as the first clip in the scene before an imported dance clip so `H3C_ContinuityProtection` stays active (`status='ready'`).

## 4. Artist Face Performance & Vocal Lip-Sync

- **Dense Landmark Alignment QC (`H3MV_FaceLandmarkOverlay`):** Renders color-coded jaw, brow, eye, iris, nose, and lip landmarks plus a side-by-side artist-to-character alignment strip with quantitative mouth-open and brow-height correlation.
- **Video-Driven Acting (`H3MV_FacePerformancePass`):** Supports LivePortrait (hero photoreal) and Wan-Animate face-crop re-synthesis (2.5D painterly preservation), auto-normalizing 16 fps driving clips to 24 fps CFR and compositing via a smooth feathered elliptical ROI mask.
- **Audio-Driven Fallback (`H3MV_VocalLipSyncPass`):** Drives lip articulation directly from `H3MV_AudioStemAnalyzer`'s isolated vocal stem when no driving actor video is available.
- **Safety & Ordering:** Both passes automatically leave `vocals_on_screen=False` (rear/instrumental) clips byte-for-byte untouched, and should run as a post-H3 take pass **before** color grading / VSR / VFI (`MSAMVGrade` / `DLSS5`).

## 5. Beat-Synced Multi-Angle Comping & Master Export

- **Multi-Angle Cutter (`H3MV_BeatMultiAngleCutter` / `h3mv_multiangle` inspector):** Cuts 2–4 performance layers (`video-layers-1`) onto bar/beat boundaries with `0–6f` crossfades while honoring every H3 layer invariant.
- **One-Click Master Export (`H3MV_MasterExport`):** Outputs a 24 fps CFR H.264 MP4 + 24-bit PCM Master WAV trimmed/padded to the exact sample count `round(frames * sample_rate / 24)` so 3–5 minute songs maintain `< 1 frame` (`< 41 ms`) A/V sync.
