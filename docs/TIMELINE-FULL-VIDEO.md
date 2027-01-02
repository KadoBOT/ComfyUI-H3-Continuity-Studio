# Timeline full video

Movie assembly for Timeline sequences is **on demand**: rendering clips, editing the Timeline, and polling status
never automatically re-encode the whole movie in the background. (The **write_full_video** toggle on **H3 Save Segment**
only controls the full video written after each segment of a legacy chain built with the deprecated H3 Sequence and
H3 Continue nodes.)

The Studio's player (**Open Studio** on the Timeline node) separates **instant in-browser preview** from **explicit MP4 export** (stored under `output/h3_sequences/<name>/`):

- **Full video / Video so far / Play join (instant sequential browser preview):** Clicking **Full video**, **Video so far**,
  or **Play join** starts playback instantaneously in the browser whenever rendered clip/bridge takes exist and no current
  assembled MP4 is already on disk—**without** calling `POST /h3c/timeline/video/build` or touching active render queues.
  `web/h3c_sequence_player.mjs` plays clips and bridges sequentially through at most **two `<video>` elements** (active +
  preloaded next) with a unified scrubber, playhead sync, keyboard transport (`Space`, `J`/`K`/`L`, frame step, In/Out range
  loop), trims, composited stacks, insertion and in-place edit bridges, multi-track visibility/gaps (approximating overlap
  crossfades as clean hard cuts), 1-frame `loop_to_start` wrap trimming, live appending as more clips finish rendering,
  Windows file-handle release on take changes, and synchronized soundtrack `<audio>` playback (muting clip audio when any
  soundtrack clip has `in_full_video: true`, including wired audio snapshots resolved via `status.soundtrack_files`). Only
  when no sequential segments can play yet on a split-source Timeline (`partial_video` where Clip 1 is unrendered) does
  **Partial video** fall back to an on-demand server `draft` build to splice the source video.
- **Export master / Export video (explicit downloadable MP4):** Triggered explicitly from the Stage bar (`POST /h3c/timeline/video/build`)
  without interrupting active render queues (`stacks.substitute` runs off `sequence_lock`, background `libx264`/`libx265`
  encoding uses bounded CPU threads, and `manifest.json` rewrites use unique atomic temp files with Windows retry). While
  a [Delivery Render Queue](#delivery-render-queue) job is actively encoding, `POST /h3c/timeline/video/build` returns
  HTTP `409` with `{"ok": false, "code": "delivery_queue_active", "error": ...}` to prevent concurrent ffmpeg encodes:
  - **Export master** (`quality: "master"`): shown on complete Timelines (`video_export.mode == "full"`) until
    `{name}_full.mp4` is current. Runs full continuation seam blending, exposure smoothing, overlap fades, and `medium`
    encoding (or direct packet copy when eligible) to write `{name}_full.mp4`.
  - **Export video** (`quality: "draft"`): shown on incomplete Timelines (**Video so far** or **Partial video**) until
    `{name}_sofar.mp4` or `{name}_partial.mp4` is current. Uses packet stream-copy when clip encodings match, falling back
    to a fast `veryfast` re-encode when formats differ or trims/edit bridges require splicing.
  - Once a current exported MP4 exists on disk (`{name}_full.mp4`, `{name}_sofar.mp4`, or `{name}_partial.mp4`),
    **Full video**, **Open in new tab**, and **Download video** play and download that single MP4 directly, and never
    downgrade a current master back to a draft.

Editing the Timeline, changing its render settings, or regenerating a clip invalidates the previous exported MP4 without
blocking status checks or instant preview; **Full video** immediately plays the updated takes sequentially, and you can
click **Export master** or **Export video** again whenever you want a refreshed downloadable MP4. Original segment videos
and archived takes are preserved. If Windows has an earlier file open, the links use the newly written filename and prune
superseded files once unlocked.

External HTTP scripts using `/h3c/timeline/status` should trigger `POST /h3c/timeline/video/build` with
`{"name", "timeline", "settings", "quality": "master"}` after the final clip completes and poll `/h3c/timeline/status`
until `full_video` is ready. Managed Timeline API v1 jobs materialize the verified master `{name}_full.mp4`
automatically when collecting final artifacts.

Assembly uses the existing PyAV path: compatible H.264/HEVC video tracks are packet-copied when formats match and seam
blending is off, with CPU re-encoding when seam blending is enabled or encodings differ. Saved box MP4s already exclude
carried context. Audio comes from the saved decoded waveforms and keeps the existing context trimming and continuation
overlap fade (or plays marked uploaded soundtrack clips); on generated clip audio across same-scene cuts, scene-scoped
O(N) room-tone matching and equal-power boundary cross-bedding run by default (`room_tone_matching=true`), while
`new_scene` boundaries stay isolated with micro-declick. Connect decoded images and audio to H3 Save Segment to
include them; no transitions or new soundtrack are generated by export.

## Seamless looped full video (`loop_to_start`)

When the last clip enables `"loop_to_start": true`, H3 guides the last clip's closing frame into Clip 1's opening frame
while keeping the saved segment MP4 on disk at its full `P` frames. During complete **full** and **draft** assembly
(both linear and independent-tracks timelines), whenever `loop_to_start` is active, total timeline duration is > 1
frame, and `trim_out` has not already cut off the closing frame:

- **Zero-stutter wrap-frame trim**: both the instant sequential browser preview and server-side assembly trim exactly 1 timeline frame (`1/24` s) from the end of the final clip
  (at interpolated 48/72 fps, assembly preserves intermediate subframes via `window_at_fps(first, count - 1, fps)` so the final
  exported frame count is reduced by `round(1 * fps / 24)`). This prevents the duplicate 1-frame freeze that otherwise
  occurs when the last frame matches Clip 1 frame 0 on loop wrap.
- **Cyclic audio crossfade**: generated audio and soundtracks apply a 35 ms raised-cosine cyclic overlap-add crossfade
  using the trimmed 41.67 ms tail (falling back to a ±3 ms symmetric wrap de-click when no extra tail is available),
  avoiding clicks at the loop seam.
- **Duration, clock & fingerprints**: `full_video_clock`, `sequence_seconds`, Managed API `total_frames`/`output_frames`,
  and full-video fingerprints all account for `loop_trim`. If `trim_out` cuts off the last clip's closing frame, loop
  trimming is inactive and `/h3c/timeline/status` emits a `loop_tail_trimmed` seam warning.

## Unified PyAV mezzanine delivery and lossless audio stems

In addition to default H.264 MP4 (`quality: "draft"` / `quality: "master"`), Studio's **Export…** dialog,
`POST /h3c/timeline/video/build`, `POST /h3c/timeline/export/stems`,
and `POST /h3c/api/v1/projects/{project_id}/export` support:

- **Mezzanine & delivery profiles** (probed at runtime via `av.codecs_available` and exposed in `status.delivery_capabilities` and `GET /h3c/api/v1/capabilities`):
  - `h264_mp4` (H.264 / `libx264` + AAC in `.mp4`)
  - `hevc_mp4` (HEVC / `libx265` + AAC in `.mp4`)
  - `prores_422_mov` (Apple ProRes 422 + 24-bit PCM in `.mov`)
  - `prores_422_hq_mov` (Apple ProRes 422 HQ + 24-bit PCM in `.mov`)
  - `dnxhr_hq_mov` (Avid DNxHR HQ / HQX + 24-bit PCM in `.mov`)
  - `ffv1_mkv` (FFV1 lossless + FLAC in `.mkv`)
- **Configurable audio bus routing, room-tone matching & lossless stems**:
  - `audio_routing`: `"replace"` (default: soundtrack replaces generated clip audio when present), `"mix"` (blend generated clip audio + soundtrack with `generated_gain_db` / `soundtrack_gain_db` and soft-knee clipping protection), or `"generated_only"`.
  - `room_tone_matching`: boolean (default `true`) accepted on `video`, `stems`, and `interchange` (when `include_stems=true`) exports; applies scene-scoped O(N) room-tone matching and equal-power boundary cross-bedding across same-scene cuts on generated clip audio while isolating `new_scene` boundaries with micro-declick. Pass `room_tone_matching: false` to opt out for raw diagnostic exports.
  - Standalone or sidecar lossless stems in 24-bit WAV (`pcm_s24le`) or FLAC (`flac`) for the generated bus, each soundtrack slot, and combined mix.

## Delivery Render Queue

Studio also exposes a persistent, server-side sequential **Delivery Render Queue** (backed by SQLite in
`h3_continuity/delivery_queue.py` and registered in `h3_continuity/routes.py`) for queuing multiple delivery profiles,
loudness targets, stem/subtitle sidecars, or `[in_frame, out_frame)` range exports and encoding them one at a time in
FIFO order. For the Studio **Export** dialog workflow, see
[Delivery and NLE export](../guide/output/delivery-and-nle-export.md#render-queue).

| Method & Route | Purpose & Contract |
| --- | --- |
| `GET /h3c/timeline/delivery-queue/jobs` | Lists persisted jobs (optional query filters: `sequence`, `state` in `queued`, `running`, `succeeded`, `failed`, `cancelled`). Returns HTTP `200` `{"ok": true, "jobs": [...], "running": bool}`. |
| `POST /h3c/timeline/delivery-queue/jobs` | Validates and enqueues one delivery job object or a batch (`jobs: [...]`) with optional shared defaults; does not start encoding unless `start` / `auto_start` is requested. Returns HTTP `201` `{"ok": true, "jobs": [...], "job": ..., "running": bool}`. |
| `POST /h3c/timeline/delivery-queue/start` | Starts the single-flight sequential worker (optional JSON body `{"sequence": ...}` or `{"name": ...}` to scope/filter). Returns HTTP `200` `{"ok": true, "started": bool, "running": bool, "jobs": [...]}`. |
| `POST /h3c/timeline/delivery-queue/jobs/{id}/cancel` | Cancels a `queued` job immediately (`state: "cancelled"`) or requests cooperative cancellation (`cancel_requested: true`) on a `running` job. Returns HTTP `200` `{"ok": true, "job": ..., "running": bool}`. |
| `POST /h3c/timeline/delivery-queue/jobs/{id}/retry` | Resets a `failed` or `cancelled` job back to `queued` (optional JSON body `{"start": true}` / `{"auto_start": true}` to schedule the worker). Returns HTTP `200` `{"ok": true, "job": ..., "running": bool}`. |

- **Single-flight exclusion (`409` `delivery_queue_active`):** Only one delivery encode runs at a time. While the queue
  worker is active (`running: true`), direct `POST /h3c/timeline/video/build` requests are rejected with HTTP **`409`**
  and JSON payload `{"ok": false, "code": "delivery_queue_active", "error": ...}`.
- **Error codes:** Validation failures return HTTP `400` (`invalid_delivery_spec`, `invalid_state`), unknown job IDs
  return HTTP `404` (`job_not_found`), and cancelling a terminal job or retrying a non-retryable job returns HTTP `409`
  (`invalid_state`).
- **Persistence & restart recovery:** Jobs survive browser reloads and server restarts; on startup, any interrupted
  `running` job is transitioned to `failed` with a restart notice while remaining `queued` jobs stay intact.
- **Studio UI & MCP:** See [Delivery and NLE export](../guide/output/delivery-and-nle-export.md) for the Studio Export
  menu and Render Queue UI, and `h3_delivery_queue` in [MCP](MCP.md) for automation.

`tests/verify_full_video.py <artifact-directory> [--serve PORT]` verifies four synthetic boxes through
the real Timeline/Save Segment/status path on CPU. The optional server exposes the fixture for browser
playback and download checks without restarting the installed ComfyUI.

Local verification on 2026-10-03 passed 476 Python tests (one skipped), 92 JavaScript tests,
17 full-video browser regressions and 18 existing Timeline/Story/Qwen UI behavior checks.
Four synthetic boxes used the real save/assembly path and produced 158 frames / 6.583333 seconds,
with no repeated context and 210667 stereo audio samples in the expected box order.
Chrome played the MP4 to the end and its actual download matched the source bytes and SHA256.
After an idle-safe ComfyUI restart, the installed status API independently created a missing full MP4,
served matching download bytes and byte ranges, reused the cached export and rejected changed settings.
No new GPU generation was required for these export checks.

Run browser checks with `python tests/js/full_video_ui_check.py` and
`python tests/js/browser_check.py`; `H3C_BROWSER` selects an installed browser executable.
Evidence is retained in the recovered coordinator checkout under `.tmp/f21-runtime/evidence.json`,
`.tmp/f21-browser-proof/browser-evidence.json` and `.tmp/installed-proof.json`.
