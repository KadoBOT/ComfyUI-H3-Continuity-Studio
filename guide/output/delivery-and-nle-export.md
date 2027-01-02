# Delivery and NLE export

Use the Studio **Export ▾** menu to export broadcast and mezzanine masters, isolated lossless audio stems, editable NLE timelines, subtitles, or continuous latent renders. For instant browser playback, basic **Export master** / **Export video** MP4 assembly, checkpoints, and project organization, see [Full video and projects](full-video-and-projects.md).

## Studio Export menu overview

Open **Export ▾** in the Stage bar to choose an export workflow:

| Menu item | Opens / Runs | Use when |
| --- | --- | --- |
| **Export master** / **Export video** | Background MP4 assembly | You want a single downloadable `<name>_full.mp4`, `<name>_sofar.mp4`, or `<name>_partial.mp4` ([Full video and projects](full-video-and-projects.md#the-full-video)). |
| **Continuous Export** | Pre-flight check and continuous latent export | You want seamless latent-space video and BigVGAN Halo audio decoding without pixel-space seam blending. |
| **Delivery & Audio Stems…** | **Export** dialog (**Video Delivery** tab) | You need mezzanine or archival codecs (`ProRes`, `DNxHR`, `FFV1`), ITU-R BS.1770-4 loudness targeting, lossless `WAV`/`FLAC` stems, `[in_frame, out_frame)` range exports, or the sequential **Render Queue** to batch multiple deliveries. |
| **Export FCPXML / EDL…** | **Export** dialog (**NLE Interchange** tab) | You want to hand off the editable timeline to DaVinci Resolve, Final Cut Pro, Premiere Pro, Avid, or an OpenTimelineIO pipeline. |
| **Export Subtitles (SRT / VTT)…** | **Export** dialog (**Subtitles** tab) | You want sequence-aligned `SRT` or `WebVTT` sidecar captions or burned-in open captions. |

## Delivery & Audio Stems

Clicking **Delivery & Audio Stems…** opens the four-tab **Export** dialog (**Video Delivery**, **Audio Stems**, **NLE Interchange**, and **Subtitles**). Studio probes the ComfyUI server for installed encoders at runtime and disables any unavailable codec or option with an explanation.

### Range slicing (`[in_frame, out_frame)`)

At the top of the **Video Delivery** tab, **Export scope** controls what span is exported across **Video Delivery**, **Audio Stems**, **NLE Interchange**, and **Subtitles**:

- **Full timeline:** Exports from frame `0` to the end of the sequence (`[0, total_frames)`).
- **Marked In/Out range:** When you have marked an In/Out range on the Timeline (`I` / `O`), Studio pre-selects the half-open `[in_frame, out_frame)` span and shows its exact frame bounds and duration (at the Timeline frame rate).

Before starting an export, Studio checks readiness for the chosen scope and warns you if any clip in that range is unrendered, missing media, or if the marked range extends past the end of the Timeline.

### Video Delivery

Choose a **Delivery preset** to populate **Container**, **Video codec**, **CRF**, and **Audio format**, or override individual fields directly:

| Delivery preset | Container | Video codec | Default CRF | Audio format | Best for |
| --- | --- | --- | --- | --- | --- |
| **H.264 MP4** | MP4 (`.mp4`) | `H.264` | `16` | `AAC` | Universal web, review, and client delivery. |
| **HEVC MP4** | MP4 (`.mp4`) | `HEVC` | `18` | `AAC` | Smaller files and 10-bit HDR delivery. |
| **ProRes 422 MOV** | QuickTime (`.mov`) | `ProRes 422` | N/A | `24-bit PCM` | Lightweight 10-bit 4:2:2 NLE editing mezzanine. |
| **ProRes 422 HQ MOV** | QuickTime (`.mov`) | `ProRes 422 HQ` | N/A | `24-bit PCM` | High-bitrate 10-bit 4:2:2 mastering mezzanine. |
| **DNxHR MOV** | QuickTime (`.mov`) | `DNxHR` | N/A | `24-bit PCM` | Avid and cross-platform NLE mezzanine workflows. |
| **FFV1 MKV** | Matroska (`.mkv`) | `FFV1` | N/A | `FLAC (Lossless)` | Mathematically lossless archival master. |

- **CRF (lower = higher quality):** Editable for `H.264` and `HEVC`; automatically disabled for fixed-profile mezzanine and lossless codecs (`ProRes 422`, `ProRes 422 HQ`, `DNxHR`, `FFV1`).
- **Audio format:** Supports `AAC`, `24-bit PCM (WAV/MOV)`, `16-bit PCM`, and `FLAC (Lossless)`.
- **Also export lossless audio stems:** Generates aligned stem files alongside the exported video using your settings from the **Audio Stems** tab.

### Render Queue

At the bottom of the **Video Delivery** tab, the **Render Queue** lets you queue multiple delivery exports—such as an H.264 review copy, a ProRes 422 HQ mezzanine, different loudness targets, or marked `[in_frame, out_frame)` ranges—and encode them sequentially on the ComfyUI server without blocking the browser tab.

- **Add to Queue:** Validates your current **Video Delivery** settings, **Export scope**, and enabled **Audio Stems** / **Subtitles** options, then appends a `Queued` job to the server-side queue without starting an encode immediately.
- **Render All:** Starts the server's single-flight sequential worker to encode queued jobs one at a time in FIFO order (never running overlapping ffmpeg encodes). While the queue worker is active, single-click **Export video** is disabled to prevent contention; once a job finishes, direct download links appear inline on the job row.
- **Job scope and persistence:** Each queued job snapshots its sequence name, delivery preset/overrides, mastering options, and **Export scope** (`Full timeline` or `[in_frame, out_frame)`) in Studio's server-side SQLite database. The **Render Queue** list displays jobs for the currently open sequence and hydrates automatically whenever you reopen the **Export** dialog or reload the browser, updating live over WebSocket (with automatic polling fallback while active).
- **Persistent status pill:** While jobs are queued, running, or have finished/failed, Studio displays a persistent **Render Queue** status pill in the Stage bar with live progress, direct download links for completed jobs, and a one-click button to reopen the queue without keeping the **Export** dialog open.
- **Cancel and Retry:**
  - **Cancel** on a `Queued` job removes it from the pending queue immediately and marks it `Cancelled`. **Cancel** on a `Running` job requests cooperative cancellation (`Cancelling…`) and marks it `Cancelled` once the active encode exits.
  - **Retry** on a `Failed` or `Cancelled` job resets it back to `Queued` and automatically schedules it on the sequential worker—if another job is already encoding (even on another sequence), the retried job runs automatically once the active encode finishes without needing another click.
- **Restart recovery:** If the ComfyUI server restarts while a job is `Running`, startup recovery transitions any interrupted `Running` jobs to `Failed` with a restart notice so nothing is left stuck in progress, while keeping all remaining `Queued` jobs intact. Use **Retry** on recovered jobs or **Render All** to resume queued work.

For headless or scripted queue management, the same server-side queue is exposed via the `h3_delivery_queue` MCP tool ([MCP automation](../automation/mcp.md)).

### Audio Stems and ITU-R BS.1770-4 loudness mastering

Switch to the **Audio Stems** tab to configure mixing, lossless stem output, and loudness targeting. Settings here also apply to **Video Delivery** and FCPXML stem exports:

- **Audio routing:**
  - **Replace (soundtrack replaces clip audio):** Ticked [audio lanes](../sound/audio.md#in-the-full-video) replace H3's generated audio (default).
  - **Mix (blend clip audio + soundtrack):** Blends generated clip audio and ticked soundtrack lanes together.
  - **Generated clip audio only:** Ignores soundtrack lanes and uses only H3's generated clip audio.
- **Generated gain (dB)** and **Soundtrack gain (dB):** Bus gain trims from `-48` to `+24 dB` (in `0.5 dB` steps), applied on top of per-clip volume bars, fades, and lane Mute/Solo states.
- **Stem format:** Export isolated lossless stems as **`24-bit WAV (.wav)`** or **`FLAC (.flac)`** (including separate generated, soundtrack, and combined mix stems).
- **Loudness normalization:** ITU-R BS.1770-4 / EBU R128 K-weighted gated integrated loudness normalization with a `-1.0 dBTP` 4× oversampled true-peak ceiling:
  - **Off (no normalization)**
  - **Streaming / YouTube (`-14 LUFS`)**
  - **Podcast / Mobile (`-16 LUFS`)**
  - **Broadcast EBU R128 (`-24 LUFS`)**

!!! note "Loudness scope on stems"
    Loudness normalization applies to **Video Delivery** exports and the combined **mix** stem. Individual **generated** and **soundtrack** stems remain un-normalized so you keep full headroom for external DAW mixing.

#### Room-Tone Matching

By default (`room_tone_matching=true`), Studio applies scene-scoped **O(N) room-tone matching** and **equal-power boundary cross-bedding** to generated clip audio across same-scene cuts on video delivery, lossless audio stem, NLE interchange-with-stems (`include_stems=true`), and continuous-latent exports:

- **Same-scene cuts:** Matches room-tone levels per scene in a single O(N) pass (at most once per clip) and cross-beds cut boundaries with equal-power smoothing so ambient noise floors do not jump between adjacent shots.
- **`new_scene` boundary isolation:** Boundaries marked `new_scene` stay isolated with micro-declick instead of cross-bedding ambience across distinct scenes.
- **Diagnostic opt-out:** Pass `room_tone_matching=false` via the HTTP API (`POST /h3c/timeline/video/build`, `POST /h3c/timeline/export/stems`, or `POST /h3c/api/v1/projects/{project_id}/export`) or MCP tools (`h3_timeline_build_video`, `h3_export_stems`, `h3_export_interchange`) when you want raw, un-matched clip audio for A/B diagnostics.

## NLE Interchange (`Export FCPXML / EDL…`)

Click **Export FCPXML / EDL…** in the **Export ▾** menu (or open the **NLE Interchange** tab in the Export dialog) to transfer your editable Timeline—including trims, multi-track video lanes, dissolves, audio windows, speed/reverse retiming, markers, and captions—into an external editor.

| Interchange format | Extension | Target tools | Highlights |
| --- | --- | --- | --- |
| **Final Cut Pro XML (`FCPXML 1.11`)** | `.fcpxml` | DaVinci Resolve, Final Cut Pro | Exact `1/24s` rational source trims, multi-track video lanes, dissolves, `<timeMap>` speed/reverse retiming, audio windows, markers, captions, and optional lossless audio stems. |
| **CMX 3600 EDL** | `.edl` | Premiere Pro, Avid Media Composer, Resolve | Industry-standard 24 fps NDF `HH:MM:SS:FF` edit decision list with cross-dissolves, `M2` speed/reverse motion statements, reel names, and marker locators. |
| **OpenTimelineIO** | `.otio` (`Timeline.1`) | DaVinci Resolve, Premiere OTIO, Nuke Studio, RV, Python pipelines | ASWF `RationalTime` JSON timeline interchange. |
| **Portable NLE Bundle** | `.zip` | Cross-machine handoff and archive | Self-contained archive containing `.fcpxml`, `.otio`, `.edl`, `.srt` subtitles, and relative `media/manifest.json`. |

Additional **NLE Interchange** controls:

- **Media path mode:** Choose **Absolute paths (local NLE)** when opening the timeline on the same machine, or **Relative paths (portable)** when moving files between machines.
- **Start timecode (frames):** Sets the starting timeline timecode offset in frames (default `0`).
- **Include lossless audio stems (`FCPXML` only):** Attaches aligned lossless stems generated with your **Audio Stems** tab settings.
- **Bundle active rendered clip & soundtrack media files inside `media/` (`ZIP` only):** Packages the referenced rendered clip videos and soundtrack files inside the **Portable NLE Bundle** `.zip` so it relinks offline.

## Subtitles (`Export Subtitles (SRT / VTT)…`)

Click **Export Subtitles (SRT / VTT)…** in the **Export ▾** menu (or open the **Subtitles** tab in the Export dialog) to export captions aligned to the active **Export scope** (including bridges and trims):

- **Subtitle format:** **SubRip (`.srt`)** or **WebVTT (`.vtt`)**.
- **Cue source:** **Dialogue + Timed text**, **Dialogue cues only**, or **Timed text only** (see [Dialogue cues](../sound/dialogue.md) and [Timed text](../sound/timed-text.md)).
- **Include speaker labels on dialogue cues:** Prefixes dialogue lines with the character or speaker name.
- **Also export subtitle sidecar alongside video:** Writes the matching `.srt` or `.vtt` file automatically whenever you run a **Video Delivery** export.
- **Burn in open captions onto exported video frames:** Renders open captions directly into exported video frames during **Video Delivery** (requires `Pillow` on the ComfyUI server).

## Continuous Export

**Continuous Export** (backed by **`H3C_ExportContinuousLatent`**) decodes contiguous same-scene runs directly from saved native `.safetensors` latents in **O(1) RAM** using chunked Video VAE streaming and BigVGAN Halo audio decoding—eliminating pixel-space seam blending and clip-to-clip audio loudness jumps, with scene-scoped [Room-Tone Matching](#room-tone-matching) and boundary cross-bedding enabled by default across same-scene cuts (while isolating `new_scene` boundaries). See [Continuous latent export & Halo AV decode](../continuity/long-chains.md#continuous-latent-export-halo-av-decode) for the underlying node architecture.

In addition to H.264/HEVC MP4, `H3C_ExportContinuousLatent` supports the same delivery pipeline options as **Delivery & Audio Stems…**:

- **Delivery profiles:** `H.264 MP4`, `HEVC MP4`, `ProRes 422 MOV`, `ProRes 422 HQ MOV`, `DNxHR MOV`, and `FFV1 MKV`.
- **Loudness mastering & room-tone matching:** ITU-R BS.1770-4 presets (`off`, `streaming_14` `-14 LUFS`, `podcast_16` `-16 LUFS`, `broadcast_24` `-24 LUFS`, or a custom LUFS target) plus audio bus routing, gains, soft-knee clip protection, and default-on [Room-Tone Matching](#room-tone-matching).
- **Lossless audio stems:** Aligned `WAV` or `FLAC` stems alongside the exported video.
- **Subtitles & open captions:** Paired `.srt` / `.vtt` sidecar export and optional Pillow caption burn-in.
- **Range export:** Half-open `[in_frame, out_frame)` slicing.

### Retiming and edit pre-flight guard

Because **Continuous Export** decodes directly from saved native clip latents, it cannot apply non-destructive CPU pixel edits such as [speed/reverse retiming](../build/video-editing.md#non-destructive-clip-edits) or unflattened layers, patches, and bridges.

Before queuing a Continuous Export, Studio runs an automatic **pre-flight check**:

1. If the sequence is ineligible (for example, missing native latents), Studio reports the reason and stops without queuing.
2. If the sequence contains edits that Continuous Export would skip (such as retimed clips), Studio opens the **Continuous Export Warning** dialog listing every skipped edit.
3. Click **Cancel** to keep those edits—then flatten the affected clips first or use **Export master** / **Delivery & Audio Stems…** instead.
4. Click **Proceed** only if you intentionally want to ignore those edits; Studio sends `allow_ignored_edits: true` to the server **only after your confirmation** and queues the export.
