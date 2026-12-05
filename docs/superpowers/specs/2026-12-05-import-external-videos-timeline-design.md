# Import External & Real-Footage Videos onto the H3 Timeline — Design Specification

**Date:** 2026-12-05
**Status:** Design Specification (Builder Check Complete; Ready for User Approval)
**Branch / Worktree:** `import_external_videos_timeline`
**Selected Architecture:** Approach A — First-Class Imported Segments (`imported-videos-1`) + Instant CPU PyAV Ingestion + Lazy Windowed / Cached H3 VAE Encoding.

---

## 1. Intent & Why

With v2.0 (`clip-edits-1`), H3 Continuity Studio gained non-destructive trimming, razor splitting, freeze frames, take comping, AI vision-assisted inline visual/keyframe/audio chunk patching, and unblocked insertion bridges. Users immediately asked how to bring **existing videos**—clips generated externally (Sora, Kling, Veo, Seedance, prior H3 exports, etc.) or **real camera/phone footage**—into the Timeline and edit them with the exact same tools as natively generated H3 clips.

Today, every Timeline clip starts as an unrendered H3 generation box and must be rendered by MiniMax H3 before it has media or can be edited inline. There is no UI or backend path to import video files as Timeline clips.

---

## 2. Goals, Non-Goals, and Anti-Goals

### Goals
- **Multi-video import onto the Timeline:** Users can import one or multiple video files in a single action via a toolbar **Import videos** control next to **+ Clip** or by dragging and dropping video files directly onto the Timeline (in both sequential mode and multi-track mode).
- **Flexible NLE-style import (arbitrary duration, instant CPU ingest):** Support common real-world video containers/codecs (`.mp4`, `.mov`, `.webm`, `.mkv`, `.m4v`, `.avi`), arbitrary resolutions/aspect ratios, arbitrary frame rates (including VFR phone footage), with or without audio, and **arbitrary durations** (lifting H3's 362-frame / ~15.1s box length limit for imported clips) with **zero GPU queue required on import**.
- **Full non-destructive NLE parity:** Imported clips behave identically to native H3 clips for playback, scrubbing, trimming (`trim_in`/`trim_out`), slip/slide, razor split (`S`), freeze frames, reordering, multi-track placement, audio lanes, mute/duck, Chunk Edit AI vision chat (`H3C_ChunkMediaSource`), Takes archive/restore, checkpoints, project export/import, and draft/master full & partial video export.
- **Full AI editing & continuity parity via lazy on-demand VAE encoding:** Imported clips work seamlessly with inline AI visual patches (`ai_chunk`), keyframe-guided patches (`keyframe_chunk`), AI audio-only patches (`ai_audio_only`), `Continue` from an imported clip, insertion `Bridges` on either or both sides, and Visual Memory (`scene` / `cast` / `selected`).
- **Clear, non-blocking resolution/aspect guidance:** Keep imported clips at their natural resolution for playback and export; when an imported clip's dimensions/aspect ratio differ from the Timeline's generation settings, surface a non-blocking hint with a one-click **Match Timeline size** action (snapped to multiples of 32).

### Non-Goals
- Auto-splitting long videos into 15-second H3 chunks on import.
- Blocking import behind a ComfyUI GPU queue run.
- Adding FFmpeg CLI subprocesses or JS bundlers/frameworks (media processing remains pure PyAV + NumPy/PyTorch/PIL/safetensors; frontend remains vanilla ES Modules in `web/`).
- Modifying the user's original source files on disk outside the sequence folder.
- Adding managed-job (`h3_continuity/timeline_api/`) execution support for imported-video Timelines in this iteration (managed planning returns an explicit `unsupported_timeline` error, mirroring `video-layers-1`).
- Adding `.zip` media-archive project export/import (`project_store.export_json` / `import_json` remains JSON-only; see Section 5.8 for missing-media handling and relink).
- Changing `media.py` full-video aspect-ratio framing policy (keeps existing resize-to-smallest behavior, fixing only `track_output.py`'s independent `min(w)`/`min(h)` square-stretch bug and `stacks.py`'s mismatched-size stream-copy guard; see Section 5.5).

### Anti-Goals (Explicit Failure Modes to Prevent)
- **Never mark imported clips `outdated` or auto-queue them in `Render remaining`** when the user edits their prompt/notes/seed or changes Timeline `width`, `height`, `context_frames`, `carry_audio`, or `ref_image_size`. Only an explicit user action (**Generate clip**) renders a native H3 replacement, archiving the imported footage into `takes/` first so it stays reversible.
- **Never OOM VRAM by full-clip VAE-encoding long footage (> 362 frames):** Any AI patch, Continue, Bridge, or Visual Memory operation on an imported clip longer than 362 frames encodes **only** the bounded local window required by that run.
- **Never suffer VFR or B-frame frame-index drift:** VFR phone footage, B-frame streams, and non-MP4 containers must be normalized to clean CFR MP4 (`max_b_frames = 0`) on import so `<video>` scrubbing, `[In, Out]` patch markers, razor splits, and full-video assembly agree to the exact frame.
- **Never break `takes.py`'s single-`.safetensors` invariant:** Every segment (native or imported) keeps **strictly one** `.safetensors` file (`<stem>.safetensors`) so `takes.saved_takes()`, `store.move_take()`, `store.restore_take()`, and `project_store` checkpoints work uniformly.
- **Never silently discard or corrupt audio:** Silent imported videos must work cleanly (no crash on missing audio stream); videos with audio must carry their decoded PCM waveform into full-video export, stacks, mute/duck, and AI audio encoding.

---

## 3. Hard Constraints

- **Media stack:** Pure PyAV (`av`) + NumPy/PyTorch/PIL/safetensors; zero external FFmpeg CLI calls.
- **Timeline clock & H3 engine:**
  - Fixed Timeline clock: **24 fps** (`FPS = 24`).
  - H3 video latent grid: `17k + 5` frames (`GRID = 17`, `GRID_BASE = 5`, `5 tokens = 17 frames`), native single-pass max **362 frames** (`LONG_MAX_FRAMES = 991` with `H3C_ContextWindows`).
  - H3 audio latent clock: **40 Hz stereo** (`32ch × 2`).
  - H3 pixel dimensions: integer multiples of 32 in `[32, 16384]`.
- **Single `.safetensors` per take:** `takes.py:saved_takes()` inspects `takes/<subdir>/` and expects `len(latents) == 1` (`*.safetensors`) containing `"h3c"` JSON metadata.
- **Upload streaming:** Large real-footage files (hundreds of MB) must stream via `request.multipart()` chunks (`read_chunk`) to a temporary file rather than `await field.read()` into RAM or `request.post()`.
- **Frontend runtime:** Vanilla ES Modules in `web/`; every modified module must update `?v=` cache tags via `node tools/module_versions.mjs --write`.

---

## 4. Approaches Considered & Selection

| Approach | Summary | Trade-offs | Verdict |
|---|---|---|---|
| **Approach A (Selected): First-Class Imported Segments + Lazy Windowed VAE Encode** | New `POST /h3c/timeline/import-video` stores each imported video directly as a `manifest["segments"]` entry tagged `imported: true` (clean CFR MP4 + `_last.png` + single `<stem>.safetensors` holding metadata & PCM waveform, zero GPU). Lifts the 362f cap for imported boxes (`imported-videos-1`). AI operations lazily encode via `vae` + `audio_vae` (cached in `<stem>.safetensors` for `<= 362f`, windowed in-memory for `> 362f`). | Touches `store.py`, `timeline.py`, `timeline_node.py`, `nodes.py`, `takes.py`, `project_store.py`, `routes.py`, and frontend Timeline/Track UI; cleanly handles both 5s external AI clips and multi-minute real footage with instant CPU import and full Takes/checkpoint parity. | **Selected** |
| **Approach B: Virtual Reference Clips via `stacks.py`** | Keep imported videos as external file pointers in Timeline JSON (like `pictures[]`) and materialize `stack@<id>.mp4` on demand. | Keeps `manifest["segments"]` strictly H3-native, but duplicates disk space via `stack@*.mp4` before playback/export, breaks natural `Takes` archive/restore, and splits lookup logic across `takes.py`, `nodes.py`, `bridges.py`, `partial_video.py`, and `track_output.py`. | Rejected |
| **Approach C: Upfront ComfyUI GPU Import Queue** | Queue a ComfyUI run per imported video to resize and VAE-encode `.safetensors` latents immediately on import. | Minimal changes to downstream patch/bridge/continue code, but blocks import behind GPU queue even for CPU-only edits, OOMs/fails on clips `> 362f`, and prematurely locks clips to import-time Timeline resolution. | Rejected |

---

## 5. Detailed Design

### 5.1 Feature Flag & Timeline Schema (`imported-videos-1`)

- **Feature flag:** Add `IMPORTED_VIDEOS_FEATURE = "imported-videos-1"` to:
  - `h3_continuity/timeline.py` (`REQUIRES`)
  - `web/h3c_timeline_model.mjs` (`OWN_FEATURES`, `requiredFeatures(state)`)
  - Emitted in `timeline.requires[]` whenever any box has `imported: true`. Older Studios detect it via `unknownFeatures()` and open read-only instead of stripping fields or rejecting long boxes.
- **Box JSON field:**
  - `imported`: optional boolean (`false` / omitted for native H3 boxes; `true` for imported clips).
  - `import_name`: optional string (original uploaded filename stem/label, e.g. `"beach_take2.mov"`, preserved for display/tooltips; omitted when absent).
  - Stored in parallel lists on `Timeline` (`timeline.imported: list[bool]`, `timeline.import_name: list[str]`) — **NOT** on `Box`, matching `Timeline.exact`, `Timeline.trim_in`, `Timeline.patches`, so metadata never perturbs native `layout_key()`.
  - Imported boxes are created with `cut: true`, `exact: true`, `frames: <24fps_frame_count>`, `imported: true`, `import_name: <filename>`, `prompt: ""`, and a normal `seed`.
- **Lifted length limit & frame rules (`timeline.py` & `h3c_timeline_model.mjs`):**
  - `rules.is_imported(timeline, index)` returns `index < len(timeline.imported) and bool(timeline.imported[index])`.
  - In `rules.box_length()` (and JS `boxProblem` / `fitExact` / `validate`):
    - When `is_imported(timeline, index)` is `True`:
      - Minimum length is `1` frame; **no 362 / `max_frames` upper cap** is enforced during parsing/status (hard safety ceiling: e.g. `144000` frames = 100 minutes at 24fps to guard against corrupt/absurd inputs).
      - `dropped_frames()` returns `0` for imported boxes (no H3 generation ran, so no trailing generated frames were dropped). Therefore, a following clip **can** `Continue` from an imported clip of any length `>= context_frames` without triggering `_drop_conflict`!
  - **Re-generating an imported clip into a native H3 clip, Flattening, and `Takes` switching *(Design call)*:**
    - Every imported manifest entry includes `"seed": box.seed` inside `entry["timeline"]` so existing `takes.py` validation never rejects it.
    - When the user explicitly clicks **Regenerate with H3** (or runs GPU **Flatten**), `commitClipEditsForRender()` (and `flatten_mod._apply_flattened_box_state()`) **clears `box.imported` and `box.import_name`** on the Timeline box (after verifying `visible_frames <= max_frames` and snapping as needed) because the clip is now a native H3 generation. `SaveSegment` archives the imported take into `takes/` untouched (`entry["imported"] == True`).
    - When an imported box is **split (`S`)** at playhead frame `f`, the right half inherits `source_take = <imported take created>`, `imported: true`, and `import_name`, preserving full non-destructive split semantics.
    - **`Takes` tab compatibility (`takes.py` + `web/h3c_takes.mjs`):**
      - `box_fit()` / `list_takes()` recognizes imported takes (`entry.get("imported") == True`) as restorable takes labeled `"Imported · <source_name>"` (never rejecting them for layout/settings/seed drift).
      - `joins()` skips latent-edge cosine comparison (`store.load_video_edge`) when either side lacks H3 latents, returning `compatible: null` (`"Imported video"`) instead of failing.
      - `use()` returns an optional `box_patch` (`{ imported, import_name, frames, exact }`) whenever switching between an imported take and a native take (or restoring an imported take whose length differs from the current box), and `web/h3c_takes.mjs` applies `box_patch` to the Timeline box atomically (also recomputing `requires`). Switching back to an archived imported take therefore cleanly restores `box.imported = true`, `box.import_name`, `box.frames = entry["played"]`, and `box.exact = true`.

### 5.2 Storage Model & Single-`.safetensors` Invariant (`store.py` & `imported_videos.py`)

#### New Module: `h3_continuity/imported_videos.py`
Owns CPU-only video probing, normalization, waveform extraction, segment writing, and lazy GPU VAE latent encoding.

#### On-Disk Layout for an Imported Segment *(Design call: Immutable `<stem>.safetensors` + External `.latent_cache/`)*
Inside `<sequences_root>/<sequence_name>/`:
- `<stem>.mp4` — clean CFR playback/export video (`max_b_frames = 0`), preserving original resolution and color space (see normalization rules below).
- `<stem>_last.png` — thumbnail PNG extracted from the clip's last frame (or representative frame for `_last.png` continuity & timeline strip thumbnail).
- `<stem>.safetensors` — **strictly one** safetensors file per segment, **100% immutable after import**:
  - Always carries `metadata={"h3c": json.dumps(entry)}`.
  - Stores `"waveform"` (`float32 [C, S]` at native/48kHz PCM) if the imported video has audio, OR a 0-element sentinel tensor `"_imported": uint8[0]` if the video is silent (`torch.empty(0, dtype=torch.uint8)` guarantees valid safetensors on every version without creating a fake `"waveform"`).
  - Never overwritten on lazy VAE encoding, so `bridges.py` (`edge_digest`), `visual_memory.py` (`file_stamp`), `stacks.py` (`_file_stamp`), `store.full_video_fingerprint()`, and `box_checks.py` NEVER suffer false staleness invalidation or padded-tail mismatch!
- `.latent_cache/<created_sha1>_<width>x<height>.safetensors` — **disposable sidecar VAE cache** (outside `takes/`, ignored by `store._stem_files()` and `takes.saved_takes()`):
  - Used ONLY for short imported clips (`played <= 362f`) to cache lazily encoded `{"video", "audio"}` H3 latents keyed by `(entry["created"], width, height)` with metadata `{created, played, padded_frames, width, height}`.
  - Supports multiple Timeline resolutions side-by-side without evicting prior caches, continues working even after an imported take is archived into `takes/` and referenced by `source_take`, and auto-rebuilds transparently if deleted.

#### Manifest Entry Shape for an Imported Segment
```json
{
  "index": 1,
  "stem": "seg_0001",
  "frames": 120,
  "played": 120,
  "context_frames": 0,
  "carried_audio": false,
  "imported": true,
  "has_latents": false,
  "source_name": "beach_take2.mov",
  "source_fps": 29.97,
  "audio_sample_rate": 48000,
  "created": "2026-12-05T09:10:12.123456",
  "video": {
    "file": "seg_0001.mp4",
    "frames": 120,
    "fps": 24,
    "width": 1920,
    "height": 1080,
    "color_space": "sRGB",
    "codec": "H.264"
  },
  "timeline": {
    "box": "a1b2c3",
    "seed": 123456789,
    "imported": true,
    "source_name": "beach_take2.mov"
  }
}
```
*(Timestamp `created` uses microsecond precision or monotonic dedup when importing multiple files in the same second so every imported take has a globally unique `created` ID for `source_take`, `takes.py`, and checkpoints!)*

#### `store.py` Contract Updates
- **`store.has_segment_latents(folder, entry)`:**
  - Fast path for native clips (`not entry.get("imported")`): unchanged (`os.path.exists(_latent_path(folder, entry))`).
  - For imported entries (`entry.get("imported")`): returns `False` (since immutable `<stem>.safetensors` stores only metadata + waveform; cached VAE latents live in `.latent_cache/` and are accessed through `imported_videos.load_cached_latents()`).
  - Thus `store.load_waveform(folder, entry)` and `store.latent_stamp(folder, entry)` continue to work seamlessly across all modules because `<stem>.safetensors` exists and never mutates!
- **`store.has_segment_media(folder, entry)` (new helper):**
  - Returns `True` if `entry` has a valid on-disk video file AND either `has_segment_latents(folder, entry)` is `True` OR (`entry.get("imported")` and `_latent_path(folder, entry)` exists).
  - Used by `takes.py:_files`, `project_store.py:_entry_files_present`, `timeline_node.py` (`kept`, status checks), `visual_memory.py`, and `bridges.py` so imported segments are first-class citizens without needing H3 latents.
- **`store.save_imported_segment(folder, entry, waveform)`:**
  - Atomically writes immutable `<stem>.safetensors` with `waveform` (if non-None) or `_imported` sentinel and `metadata={"h3c": json.dumps(entry)}`.
- **`.latent_cache/` helpers (`imported_videos.py`):**
  - `load_cached_latents(seq_folder, entry, width, height)` / `save_cached_latents(seq_folder, entry, width, height, video, audio, padded_frames)` read/write `<seq_folder>/.latent_cache/<sha1(created)>_<width>x<height>.safetensors` atomically via temp file + `_replace_with_retry`.

### 5.3 Video Ingestion, Probing & Normalization Rules (`imported_videos.py`)

When a file is uploaded to `POST /h3c/timeline/import-video`:
1. **Streaming receive:** Stream the multipart file field in 1 MB chunks to a temp file inside the sequence directory (preventing OOM and respecting a generous configurable safety ceiling, e.g. 2 GB, rejecting empty files or non-video streams cleanly).
2. **PyAV probe:** Open with `av.open(tmp_path)`:
   - Validate at least one video stream with positive dimensions (`width >= 32`, `height >= 32`) and `>= 1` decodable frame.
   - Read display rotation metadata (`side_data` `DISPLAYMATRIX` / stream metadata `rotate`, e.g. 90°/180°/270° portrait phone recordings!) so upright orientation is preserved accurately.
   - Read frame rate (`average_rate` / `guessed_rate`), frame count / duration, pixel format, color space (`video_stream_color_space`), codec (`h264` / `hevc` / other), and check whether packets have B-frames (`pts != dts` / `has_b_frames`) or VFR (non-uniform PTS deltas).
3. **Fast-copy vs CFR 24fps Normalization:**
   - **Fast-copy eligible** iff ALL of:
     - Container is MP4/MOV-compatible and codec is `h264` or `hevc`,
     - No display rotation (`rotation == 0`),
     - Constant frame rate whose rate is `24 fps` (or exact integer multiple `48 / 72 fps` matching H3's `window_at_fps` contract),
     - Zero B-frames (`codec_context.has_b_frames == 0` and monotonic `pts == dts` across packets),
     - Even width & height (`w % 2 == 0 and h % 2 == 0`).
     - In this fast path: copy video into `<stem>.mp4` cleanly without video re-encode (instant for prior H3 exports and clean 24fps AI clips!).
   - **Normalize path (all other real footage / external AI clips: 25/29.97/30/60fps, VFR phone clips, B-frames, rotated clips, WebM/MKV/AVI/ProRes):**
     - Decode frames via PyAV, apply rotation if needed, resample cleanly onto **CFR 24 fps** using PTS-driven nearest-frame selection (handles VFR accurately without audio/video drift!), pad odd dimensions by 1 edge pixel if needed, preserve HDR color space (`HDR` / `HDR PQ` → 10-bit HEVC `hvc1`, SDR → H.264 `yuv420p`), and encode with `max_b_frames = 0`, `crf = 18` (visually transparent), `preset = "veryfast"` (fast CPU ingest).
   - **Audio extraction (both paths):**
     - If an audio stream exists, decode via PyAV resampler to `float32` planar stereo/mono PCM (`sample_rate` preserved, e.g. 44100/48000, or resampled to 48000 if exotic), pad/trim to exact `played` 24fps duration, mux AAC audio into `<stem>.mp4` (on normalize path; preserved on fast-copy), and save `"waveform"` into `<stem>.safetensors` with `audio_sample_rate` on the manifest entry.
     - If no audio stream exists, omit `audio_sample_rate` (silent clip).
4. **Thumbnail:** Save the last decoded 24fps frame as `<stem>_last.png`.
5. **Manifest registration (under `continuity.sequence_lock(folder)`):**
   - Pick free stem via `store.free_stem(folder, manifest, next_index)`.
   - Append the imported segment entry to `manifest["segments"]` and write `manifest.json` atomically.
   - Return HTTP 200 JSON:
     ```json
     {
       "ok": true,
       "box_id": "a1b2c3",
       "entry": { ... },
       "frames": 120,
       "width": 1920,
       "height": 1080,
       "fps": 24,
       "has_audio": true,
       "normalized": true,
       "thumb": { "filename": "seg_0001_last.png", "subfolder": "h3_sequences/<seq>", "type": "output", "v": "..." },
       "recommended_size": [1344, 768]
     }
     ```
   - `recommended_size`: closest H3-friendly multiple-of-32 `(w, h)` preserving the imported clip's aspect ratio (capped around ~1M pixels / standard H3 working size unless the clip is smaller, e.g. `1920×1080 → 1280×736` or exact snapped `1920×1088`? Let's define clearly: snap `(width, height)` preserving aspect ratio to multiples of 32 within a sensible H3 budget `<= 1344` long edge, e.g. `1920×1080 → 1344×768` (16:9), `1080×1920 → 768×1344` (9:16), `1024×1024 → 1024×1024` (1:1), `720×1280 → 736×1280` — and if the clip itself is already `<= 1344` long edge and multiple of 32, return exact `[width, height]`).

### 5.4 Status & Lifecycle Rules (`timeline_node.py`)

- **`box_problem()` for imported clips:**
  - Detect imported segment via `entry.get("imported") is True` (or `record.get("imported") is True`).
  - For an imported segment:
    - Check only that its video file exists on disk AND `<stem>.safetensors` exists (i.e. `store.has_segment_media(files or folder, entry)`).
    - Do **NOT** fail on missing H3 latents (`has_segment_latents`), prompt/seed/layout drift (`layout_key`), or node resolution/context changes (`segment_matches`).
    - Return `None` (status `"done"`).
  - Consequently:
    - Imported clips immediately show as **done / rendered** on the Timeline with their thumbnail and playable video.
    - **Render next** / **Render remaining** skips imported clips and renders only genuinely unrendered H3 clips (and bridges/patches).
    - Editing an imported clip's prompt, beat, or notes (e.g. writing notes for AI assist or preparing to regenerate) never turns it outdated.
    - Changing Timeline `width`/`height` or `context_frames` never invalidates imported clips.
- **Missing imported media status (`status: "missing"`) *(Design call)*:**
  - When a box has `imported: true` on the Timeline (`rules.is_imported(parsed, i)`) AND its manifest segment is missing or its video file is missing on disk (e.g. after JSON-only `export_json` → `import_json` or manual file deletion):
    - `_status()` marks that box with `status: "missing"` and `reason: "Imported video file is missing — relink or re-import video."` (instead of falling back to `"next"` / `"pending"`).
    - `next_index` / **Render next** / **Render remaining** **skips** `"missing"` boxes (never attempting to H3-generate them), and `H3C_Timeline.execute()` refuses to render a `"missing"` imported box with a clear error directing the user to relink the video or explicitly regenerate with H3.
    - Full-video export is blocked cleanly with a message naming the missing imported clip(s).
    - In the UI, a `"missing"` imported clip displays a clear **Relink video** button in the Clip panel & tile badge that uploads a replacement file to `POST /h3c/timeline/import-video` with the existing `box_id` (updating `box.frames` and `import_name` cleanly).
- **`_status()` payload additions:**
  - Include `"imported": True` and `"video": {"file": ..., "width": ..., "height": ..., "fps": ..., "frames": ...}` (already present for rendered boxes) on each imported box item so the UI can render a subtle `Imported` chip and detect resolution/aspect mismatches against the Timeline settings.
- **`_status()` `kept` set & `_needs_materialize_write`:**
  - Keep existing `kept` logic for native clips; imported clips with valid media are already in `done`, and missing imported clips are in `"missing"` (neither `done`, `kept`, nor `next`).

### 5.5 Lazy On-Demand VAE Encoding for AI Operations (`imported_videos.py` & `timeline_node.py`)

Add a single shared helper in `h3_continuity/imported_videos.py`:
```python
def encode_clip_window(
    folder: str,
    entry: dict,
    start_frame: int,
    frame_count: int,
    width: int,
    height: int,
    vae,
    audio_vae=None,
    *,
    carry_audio: bool = True,
) -> tuple[torch.Tensor, torch.Tensor, int]
```
- **What it does:**
  1. Computes `grid_frames = rules.generated_frames(frame_count, fresh=True)` (smallest `17k + 5 >= frame_count`, at least `22` — or `5` when `frame_count == 5` for 5-frame visual memory windows!).
  2. Decodes frames `[start_frame, start_frame + frame_count)` at 24fps from `entry["video"]["file"]` using `media._picks` + `media._frame_to_rgb` converted to sRGB float32 `[T, H, W, 3]` at `(width, height)`.
  3. Pads to `grid_frames` via `media.fit_frame_count(frames_t, grid_frames)`.
  4. Encodes video via `vae.encode(padded)` → `[1, 24, tokens_for_frames(grid_frames), height // 16, width // 16]`.
  5. Encodes audio:
     - If `carry_audio` and `entry.get("audio_sample_rate")` and `store.load_waveform(folder, entry)` is present:
       - Requires `audio_vae` (clear actionable error: `"H3 Timeline: connect audio_vae to AI-edit or carry audio from imported clip N"`).
       - Slices `[start_frame, start_frame + frame_count)` from the saved PCM waveform, resamples to `audio_vae.audio_sample_rate` (32 kHz), matches 2-channel stereo, pads/trims to `grid_frames`, encodes via `audio_vae.encode(...)` → `[1, 32, 2, ticks_for_frames(grid_frames)]`.
     - Otherwise (silent clip or `carry_audio=False`): returns zero audio latent `[1, 32, 2, ticks_for_frames(grid_frames)]`.
  6. Returns `(video_latent, audio_latent, grid_frames)`.

#### Caching Strategy (Short vs Long Imported Clips)
Add `ensure_source_latents_for_patch(seq_folder, entry_dir, entry, width, height, vae, audio_vae, *, window_start, window_frames, carry_audio)`:
- **Short imported clip (`played <= 362` frames):**
  - Check `load_cached_latents(seq_folder, entry, width, height)` in `<seq_folder>/.latent_cache/<sha1(created)>_<width>x<height>.safetensors`.
  - On **cache hit**: load directly — zero VAE encode, zero mutation of `<stem>.safetensors` or `manifest.json`.
  - On **cache miss**: encode the full clip `[0, played)` once via `encode_clip_window(...)` at `(width, height)` (padded to `grid_frames = 17k + 5 <= 362`), and persist atomically to `.latent_cache/`.
  - Result: **single-pass full-clip Arm A visual patching (`is_full_clip = True`)** works identically to native clips (passing `rendered_frames = grid_frames` into `compute_window` while trimming decoded video back to `played` frames on save), AND repeat patches / bridges / continuations hit `.latent_cache/` instantly without invalidating any downstream stamps!
- **Long imported clip (`played > 362` frames, e.g., 45s or 5-minute real footage):**
  - **Never** encode or persist full-clip latents.
  - Compute the bounded window `[output_start_l, output_end_l)` first using `patches.compute_window(...)` (visual/keyframe patch) or `patches.compute_audio_tick_window(...)` (Arm D audio patch), which already guarantees `output_end_l - output_start_l <= 362` (or `<= parsed.max_frames`) and aligns `output_start_l` to `0 mod 17`.
  - Encode **only** `[output_start_l, output_end_l)` in memory via `encode_clip_window(...)` and pass `(run_video, run_audio)` directly into the patch builder!
  - `SaveSegment.save_patch` / `save_audio_patch` handles windowed saves (`is_full_clip = False`) without requiring full-clip base latents:
    - Visual/keyframe patch: saves `patch@<id>.mp4` + `patch@<id>.safetensors` for `[output_start_l, output_end_l)` with `patch_origin_frame = output_start_l`, and `stacks.py` composites it cleanly over `[in_frame, out_frame)` of the long base MP4.
    - Audio-only patch (`ai_audio_only`): decodes the sampled windowed `audio_latent` via `audio_vae`, splices `[in_frame, out_frame)` with 20 ms cosine crossfades into the long clip's `base_wave`, stream-copies the long base MP4 with the updated audio (or writes the spliced waveform to `patch@<id>.safetensors` for `stacks.py`), and saves `patch@<id>.safetensors` with the windowed `(video_latent, audio_latent)` + spliced waveform without loading full-clip base latents!

#### Mixed Resolution & Aspect Ratio Handling (User-Approved Policy)
- **Playback & export:** Keep existing `media.build_full_video` resize-to-smallest behavior untouched so existing export contracts and tests stay intact.
- **Two targeted fixes required for imported clips:**
  1. **`stacks.py` single-pass fast path (`stacks.py:901-907`):** Bypass stream-copying `patch@<id>.mp4` when the patch video's `(width, height)` differs from the base clip's `(width, height)` so a Timeline-sized AI patch (e.g. `1344×768`) on a higher-res imported clip (e.g. `1920×1080`) composites cleanly at the base clip's resolution.
  2. **`track_output.py` mixed-orientation size selection (`track_output.py:194-195`):** Pick target `(width, height)` from the smallest-area clip tuple (`min((w, h), key=lambda p: p[0] * p[1])`, matching `media.build_full_video:751`) instead of taking `min(width)` and `min(height)` independently (which would otherwise distort a 16:9 + 9:16 mix into a square).
- **Lazy VAE encode:** Uses `media._frame_to_rgb` to resize to Timeline `(width, height)`. Whenever an imported clip's resolution or aspect ratio differs from Timeline settings, the Studio shows a clear non-blocking warning and one-click **Match Timeline size** button.

#### How Every AI Operation Works on an Imported Clip
1. **Inline Visual Chunk Patch (`ai_chunk`) & Keyframe Patch (`keyframe_chunk`):**
   - Works on both short (`<= 362f`, full-clip single-pass + cached latents) and long (`> 362f`, windowed lazy encode) imported clips.
   - Note on resolution mismatch: if the imported clip's native video is e.g. 1920×1080 while Timeline is 1344×768, the patch is encoded & rendered at 1344×768 and `stacks.py` scales it back to the base clip's 1920×1080 during compositing (or if the user clicked **Match Timeline size**, they match 1:1 with zero scaling).
   - `H3C_ContinuityProtection`: when `source` is an imported clip without native `.safetensors` video latents (`not store.has_segment_latents`), `protection.py` gracefully skips (`status='skip'`) instead of failing on missing latent file (or reads from `.latent_cache/` if available for `<= 362f` clips).
2. **Inline Audio-Only Patch (`ai_audio_only`) & CPU Audio (`mute` / `duck`):**
   - CPU `mute` / `duck` works immediately on the imported clip's saved PCM waveform with zero GPU.
   - `ai_audio_only` uses lazy full-clip (≤362f) or windowed (>362f) encode and splices regenerated audio into the base waveform while preserving the original video packets untouched!
3. **Continue from an Imported Clip (`cut: false` on next box):**
   - Already largely supported by `_resolve_continuation_tail` Path 4 (`timeline_node.py:1024-1122`)!
   - Update `_resolve_continuation_tail` so when `base_entry` is an imported clip without cached latents (or whose cached latents don't match `(width, height)`), it cleanly encodes ONLY the closing `context_frames` (`[trim_end - context, trim_end)`) at Timeline `(width, height)` via `encode_clip_window(...)` instead of unnecessarily building a `stack@<id>.mp4` first (using `stack@<id>.mp4` only when the clip also has active patches/layers/freeze).
   - Lift the `not store.has_segment_latents(folder, previous)` guard in `timeline_node.py:2059` when `previous` is a valid imported clip!
4. **Insertion Bridges (`before` or `after` an imported clip):**
   - `bridges.py` already supports video-only sides via `_has_resolvable_footage` and `base_video_stamp`.
   - Update `_resolve_bridge_edge` (`timeline_node.py:1125`) similarly to `_resolve_continuation_tail`: encode just the `edge_frames` edge window at `(width, height)` directly from the imported MP4 + waveform (or from `stack@<id>.mp4` if the clip has active edits).
5. **Visual Memory (`memory: "scene"`, `"cast"`, `"selected"`):**
   - Update `visual_memory.records()` to accept imported clips (`store.has_segment_media(entry_dir, entry)`) as valid memory sources and skip the `latent_width`/`latent_height` rejection when `not has_latents` (since lazy encode will match `(width, height)`).
   - Update `visual_memory.load()` to accept `vae=None, width=None, height=None`: if `not store.has_segment_latents(entry_dir, entry)` (or resolution mismatch on an imported clip), lazily encode the requested 5-frame memory window (or whole clip capped at `MAX_FRAMES` for `whole=True`) via `encode_clip_window(..., carry_audio=False)`.
6. **Chunk Edit AI Vision Chat (`H3C_ChunkMediaSource`):**
   - Already reads frames directly from `<stem>.mp4` via PyAV and waveform via `store.load_waveform()` — works out of the box on imported clips of any length!
7. **Flatten Comp to Take (`flatten.py` & `timeline_node.py:flatten`):**
   - Instant CPU flatten requires matching latents; for imported clips without latents or with fades/trims, `flatten_eligibility` cleanly routes to Tier 2 GPU Flatten (if visible length `<= max_frames`), or clearly explains `"Clip exceeds H3 max length for Flatten; split or trim to <= 362 frames first"` when visible length `> max_frames`.

### 5.6 HTTP Endpoint (`routes.py`)

Add `POST /h3c/timeline/import-video`:
- Content-Type: `multipart/form-data`
- Fields:
  - `sequence`: required sequence folder name (validated via `store.validate_name`)
  - `box_id`: required unique Timeline box ID generated by the Studio (validated safe alphanumeric/id format)
  - `filename`: optional display name fallback
  - `video`: required video file stream (streamed in 1 MB chunks to temp file; cleaned up on any error)
- Runs PyAV ingest on `_SEQUENCE_EXECUTOR` (non-blocking for ComfyUI event loop).
- Returns JSON `{ ok, box_id, entry, frames, width, height, fps, has_audio, normalized, thumb, recommended_size }` (HTTP 200) or `{ ok: false, error: "..." }` (HTTP 400).
- Supports multiple concurrent/sequential uploads cleanly because `manifest.json` mutation is serialized under `continuity.sequence_lock(folder)`.

### 5.7 Studio Frontend UX (`web/`)

1. **Toolbar & Multi-File Picker (`web/h3c_timeline_editor.mjs` & `web/h3c_track_editor.mjs`):**
   - Add an **Import videos** button (`+ Import` / upload-video icon) right beside **+ Clip** in the Timeline toolbar (and on empty-track / empty-timeline hint copy: `"Start with + Clip, Import videos, or drop video files here."`).
   - Hidden `<input type="file" multiple accept="video/*,.mp4,.mov,.webm,.mkv,.m4v,.avi">`.
   - Users can select 1 or N videos at once; files are sorted deterministically (natural filename order, matching `h3c_pictures.mjs`), uploaded sequentially with clear inline progress status (e.g., `"Importing 2 of 5: clip_02.mov…"`), and appended as one undoable Timeline batch (or per-clip commit with single undo snapshot at start so `Ctrl+Z` cleanly undoes the batch!).
   - If one file in a multi-file batch fails (e.g. corrupt or unsupported file), report which file failed without discarding the files that succeeded.
2. **Drag-and-Drop onto the Timeline:**
   - Dropping one or more video files onto the Timeline track area (sequential mode) or onto a specific video track lane (tracks mode) triggers the exact same multi-video import flow:
     - In sequential mode: appends the imported clips at the end (or inserts at drop position if unambiguous; appending at end in deterministic order is the default).
     - In tracks mode: places them consecutively on the targeted (or currently selected) video track starting after the last clip on that track (with zero overlap).
   - Non-video files (images, audio, Whisper JSON) keep their existing drop handlers untouched (`h3c_audio_lanes.mjs`, `h3c_pictures.mjs`, etc.).
3. **Imported Clip Visuals & Controls:**
   - Subtle `Imported` badge/pill on the clip tile and in the Clip detail header (showing original filename & native resolution, e.g. `Imported · beach_take2.mov · 1920×1080`).
   - **Resolution / Aspect Match Helper:**
     - If an imported clip's dimensions or aspect ratio differ from the Timeline node's `(width, height)`, show a compact non-blocking notice in the Clip panel & Patch Inspector (e.g. `"Clip is 1920×1080; Timeline is 1344×768. AI patches render at Timeline size."`) with a one-click **`Match Timeline size (1344×768)`** (or exact aspect-matched multiple-of-32 `recommended_size`, e.g. `768×1344` for vertical 9:16 footage!) button that updates the Timeline node's `width` and `height` widgets cleanly.
     - On a **brand-new empty Timeline** where the user's first action is importing video(s) whose aspect ratio doesn't match the current Timeline orientation (e.g. dropping 9:16 phone footage into a 16:9 default Timeline), prominently offer the one-click **Match Timeline size** banner right above the Timeline so they don't accidentally patch portrait video in landscape.
   - **Clip Actions:**
     - **Edit Chunk (`[In, Out]`):** Enabled immediately on every imported clip (just like a rendered clip!).
     - **Split (`S`), Trim edges, Slip/Slide, Freeze Frame, Add Bridge, Continue next clip:** All enabled immediately.
     - **Generate clip / Replace with H3:** Available in Clip actions (clearly labeled `"Regenerate with H3"` for imported clips, with tooltip `"Generates a new H3 clip and archives the imported video in Takes"`; disabled with clear explanation if the clip is longer than H3's `max_frames` unless trimmed/split).
   - **Clip Duration & Settings:**
     - `Frames` input is read-only / informational for an imported clip while its imported take is active (trimming uses the non-destructive handles, matching rendered clips).

### 5.8 Project Persistence, Undo, Checkpoints & Export Compatibility
- **Project save/load (`project_store.py`):** `current.json` stores the Timeline JSON with `imported: true`, `import_name`, and `requires: ["imported-videos-1", ...]`. Checkpoints record the imported segment's `created` timestamp in `take_refs`, and `_entry_files_present` recognizes imported segments via `store.has_segment_media()`, so checkpoint save/restore and `takes.delete()` orphan protection protect imported clips and split/frozen references identically to native takes.
- **Project duplication & deletion:** Because imported clips live as standard `seg_XXXX.mp4` + `seg_XXXX_last.png` + `seg_XXXX.safetensors` inside the sequence folder, `duplicate_project()` and `delete_project()` carry/clean them automatically (and `.latent_cache/` is deleted with the sequence folder on delete and safely omitted/regenerable on duplicate).
- **JSON-only project export/import (`export_json` / `import_json`) *(Design call)*:** `project_store.py` stays JSON-only (no `.zip` media bundler in this iteration). If a user imports an exported JSON containing `imported: true` boxes into a fresh empty sequence folder, those boxes open cleanly in `"missing"` status (skipped by **Render remaining**) with a one-click **Relink video** action to re-attach the media.
- **Timeline API (`timeline_api/planning.py`):** Reject Timelines requiring `imported-videos-1` with a clear `unsupported_timeline` message (`"H3 Timeline API: this Timeline has imported videos, which managed jobs can't render yet. Render it from the Studio."`), matching `video-layers-1`.

---

## 6. What's Left to the Builder

- Exact CSS styling details for the `+ Import` button, drop-zone highlight state, `Imported` badge, and non-blocking `Match Timeline size` notice (matching existing Studio visual tokens).
- Exact natural-sort comparator and drag-and-drop MIME/extension filtering helper in `web/`.
- Exact PyAV PTS-to-24fps frame resampling loop details (handling edge cases like missing stream `duration`, variable frame timing, or short 1-frame videos) and exact rotation matrix handling for 90°/180°/270° metadata.
- Exact unit/integration test structure (synthetic PyAV-generated MP4/MOV/VFR/silent/audio/long-clip test fixtures in `tests/python/` and model/UI tests in `tests/js/`).
- Updating `web/` module versions via `node tools/module_versions.mjs --write` and running full verification (`node tests/run.mjs`, `git diff --check`).
