# Full video and projects

## The full video

Full video playback is **instant in the browser**, and MP4 export is **explicit and on demand**, so previewing never stalls or interrupts active clip renders:

- Click **Full video** (or **Video so far** / **Play join**) in the Stage to play your rendered clips and bridges instantaneously in the browser with no server-side join wait. The sequential player steps across rendered takes using at most two `<video>` elements at once, keeping full transport controls (`Space`, `J`/`K`/`L`, frame step, In/Out range loop, unified scrubber, Timeline playhead sync), trims, composited stacks, insertion and in-place edit bridges, multi-track gaps (with overlap crossfades approximated as clean cuts), and synced [ticked soundtrack clips](../sound/audio.md#in-the-full-video) (replacing clip audio when any soundtrack clip is marked **In full video**).
- Click **Export master** (when every clip is rendered) to run full continuation seam blending, exposure smoothing, overlap fades, and master encoding into a single downloadable `<name>_full.mp4`. On an incomplete Timeline, click **Export video** to assemble a downloadable `<name>_sofar.mp4` or `<name>_partial.mp4` on demand.
- For broadcast/mezzanine delivery codecs (`ProRes 422`, `ProRes 422 HQ`, `DNxHR`, `FFV1`), ITU-R BS.1770-4 LUFS loudness mastering, lossless `WAV`/`FLAC` audio stems, `[in_frame, out_frame)` range exports, `SRT`/`WebVTT` subtitles, editable NLE timelines (`FCPXML 1.11`, `CMX 3600 EDL`, `OpenTimelineIO`, `Portable NLE Bundle` ZIP), or **Continuous Export**, see [Delivery and NLE export](delivery-and-nle-export.md).
- Exports run in the background without blocking active render queues while Studio keeps playing clips or instant previews. Once a current MP4 is exported in `output/h3_sequences/<name>/`, **Full video**, **Open in new tab**, and **Download video** play and save that single MP4 directly (and never downgrade a current master back to a draft).

While the video plays, a **playhead** follows it along the ruler, the clips and the audio lanes; it holds still at a cut while an [inserted bridge](../continuity/joins-and-bridges.md#only-the-full-video-gets-longer) plays. Click or drag the ruler to move it: the selected clip's take seeks there while the moment is inside that clip, otherwise the video so far (or the full video) plays from there.

- Before every clip is rendered, the Stage's switch reads **Video so far · 5/90**: the clips rendered from the first one on, up to the first clip without a take, played instantaneously with their bridges and the [ticked audio clips](../sound/audio.md#in-the-full-video) (or H3's audio). Play it after a few clips to check that picture and sound line up, instead of finding out after every clip has rendered. As more clips finish rendering, it appends them live while keeping your current playback position, and transitions to **Full video** once every clip has a take. Click **Export video** if you want a single downloadable `<name>_sofar.mp4` before the rest render. A clip rendered further on, after one that is still missing, waits until the gap is filled.
- In a Timeline that [splits a video across clips](../build/references.md#one-long-video-across-clips), a *partial video* (`<name>_partial.mp4`) stands in until every clip is rendered: current clips play their render, the others play the split video at the same moment. If Clip 1 is still unrendered, clicking **Partial video** builds `<name>_partial.mp4` on demand so the source video fills the unrendered stretch.
- An [outdated](../build/timeline.md#outdated-clips) clip plays its saved take until you regenerate it. Editing the Timeline, re-rendering a clip, or changing which take plays invalidates any previously exported MP4 without auto-rebuilding in the background: **Full video** immediately plays the updated takes sequentially, and **Export master** / **Export video** reappears when you want a refreshed downloadable MP4. Original segment videos and archived takes are preserved.
- Server-side **Export master** / **Export video** copies the video tracks directly when every clip has the same encoding and no seam blending or splicing is needed. Otherwise it re-encodes on the CPU (with bounded background threads so active renders stay responsive) into one common format: the highest frame rate (a 24 fps clip repeats its frames beside 48 fps interpolated clips; every clip keeps its duration, so sound stays in sync), HDR when any clip is HDR (SDR clips are converted, with SDR white where BT.2408 puts it), and the dimensions of the smallest clip by pixel count. Larger clips resize to that width and height, including when aspect ratios differ; this can stretch the picture slightly. Original clip files are preserved.
- An assembly progress bar and message appear in the conditional Activity strip while **Export master** or **Export video** is running, even when you are watching an individual clip or instant preview. A failed export shows its reason there.
- Saved clip MP4s already exclude carried context. Audio comes from the saved decoded waveforms with the usual context trimming and overlap fade. Connect decoded images and audio to **H3 Save Segment** to include them; export generates no transitions or new soundtrack.
- **Seamless looped video (`Loop to start`):** When [Loop to start](../build/frame-guides.md#seamless-loop-loop-to-start) is enabled on the last clip (and `trim_out` has not trimmed away its closing frame), both the instant sequential preview and exported full/draft MP4 trim 1 duplicate wrap frame (`1/24` s, with server assembly keeping interpolated 48/72 fps midpoints and applying a 35 ms raised-cosine cyclic audio crossfade) so playback wraps cleanly back to frame 0 without a freeze or click. The Stage viewer automatically enables looped playback in **Full video** view while loop mode is active (you can still toggle looping off or on anytime with the Transport **Loop** button).
- Rendered [Join Bridges](../continuity/joins-and-bridges.md) play at their cut seams (`Continuation Insert` and `First-to-Last Insert` add time to full video; **In-Place Replace (0s)** replaces `[cut - left, cut + right)` in place with zero duration change, keeping original audio or regenerated bridge audio as configured), and ticked [audio clips](../sound/audio.md#in-the-full-video) replace H3's audio. A ticked clip stops while an inserted bridge plays its own audio and goes on after it, so the sound is as long as the picture and every clip keeps its part of the recording; a clip set to [play through bridges](../sound/audio.md#plays-through-bridges) runs on under the bridge instead.
- Legacy `mode: "replace"` [replacement bridges](../continuity/joins-and-bridges.md#replacement-bridges) remain disabled; migrate them to **In-Place Replace (0s)** (`mode: "edit"`) instead. When an **In-Place Replace (0s)** bridge trims the boundary of adjacent clips, server export re-encodes cleanly across the spliced boundary.

## Checkpoints and autosave

Studio persists every project in a shared local SQLite database at `user/__system/h3c_projects/studio.sqlite3` (WAL mode + FTS5 full-text search) with debounced autosave and automatic non-destructive migration from earlier `h3c_state/*.json`, `h3c_agent/projects/*.json`, and flat `h3c_projects/` files:

- **Folder-first Projects Library Manager (`<title> ▾` or `Ctrl/Cmd+K`):** Every project belongs to a folder, defaulting to the protected **`General`** folder (which cannot be renamed or deleted; any existing unfoldered projects migrate automatically into `General`). Opening the Library loads lightweight SQLite metadata only and displays **folders first** (collapsed by default) with per-view counts; clicking a folder expands and loads only that folder's projects. Use **Search** to find projects across all folders, **Duplicates** to compare and clean up duplicate drafts side by side, **Move** / **Bulk Move** to file projects into any folder (or **`+ New folder…`**), or **Archive** / **Trash** to tidy older work. Deleting a custom folder lets you pick a destination folder for its projects (defaulting to **`General`**).
- **Non-blocking conflict banner:** If a saved draft in SQLite differs from the timeline embedded in an opened ComfyUI workflow, Studio displays a non-blocking banner below the header with **Keep saved draft** and **Load from workflow** so neither copy is silently overwritten.
- **Lightweight checkpoints:** Open **Project settings → Project & Checkpoints** (or **Story → Checkpoints**) to capture a named snapshot of your timeline, story, and active take IDs (`created` timestamps). Zero videos or latents are copied on disk.
- **Safe restore & cleanup protection:** Restoring a checkpoint validates required takes first, saves a `"Before restore"` **Safety** checkpoint, and then atomically restores the timeline and active takes. Takes referenced by any saved checkpoint or active edit are automatically protected from take deletion.

### Automatic backups and safety snapshots

Open **Project settings** in the top bar and scroll to **Project & Checkpoints** to configure automatic recovery points alongside manual checkpoints. These preferences apply globally across projects and save to `studio.sqlite3` as soon as you change them:

- **Auto backups (timed checkpoints):** Enabled by default, running **Every `5` min** (configurable `1`–`120` minutes) and keeping up to **`10`** automatic backups per project (**Keep**, configurable `1`–`100`).
  - **Dirty-project timing & deduplication:** The timer only triggers when the active project has been edited since the last backup and no save or project switch is in flight (deferring briefly if an autosave is active, and cancelling cleanly when you switch projects, restore a checkpoint, or delete a project). Idle projects do not accumulate backups, and if the current timeline, sequence, and active take IDs match the project's latest checkpoint, Studio skips creating a duplicate row.
- **Safety snapshots (pre-destructive checkpoints):** Enabled by default (keeping up to **`10`** safety snapshots per project). Studio automatically captures a **Safety** checkpoint before:
  - **Restoring a checkpoint** (`"Before restore"` — always saved as part of safe restore).
  - **Flattening a clip** (`"Before flatten Clip N"`, when **Safety snapshots** is enabled).
  - **Deleting multiple clips or a multi-layer clip** (`"Before delete N clips"` when deleting 2 or more selected clips, or `"Before delete Clip N"` when deleting a clip with extra video layers, when **Safety snapshots** is enabled; deleting a single single-layer clip does not create one).
- **Rolling retention & pruning:** Saving a new **Auto** or **Safety** checkpoint automatically prunes the oldest checkpoints of that same kind for the current project beyond its cap (**Keep** for **Auto**, `10` for **Safety**) and releases their take references. **Manual** checkpoints are never automatically pruned.
- **Finding, comparing, and restoring a snapshot:** In **Project settings → Project & Checkpoints**, use the **All**, **Manual**, **Auto**, and **Safety** filter pills (each showing its count) and the **Manual** / **Auto** / **Safety** badge and timestamp on every row to locate a recovery point. Click **Compare…** to open the Checkpoint Visual Diff modal (which also shows the checkpoint kind badge in its header) to inspect changes or cherry-pick clips, prompts, Cast, or Story, or click **Restore** to validate required takes, save a `"Before restore"` safety snapshot, and restore the full project state.
- **Checkpoints vs. self-contained archives:** **Auto backups** and **Safety snapshots** are lightweight SQLite checkpoints that reference existing takes under `output/h3_sequences/<name>/` (protecting referenced takes from deletion without duplicating media on disk) — they are **not** self-contained portable project archives. For a portable single-file backup that bundles rendered takes, audio, stills, and scene maps, use **Export archive** (`.h3c-archive.zip`) under [Project backups (`.h3c-archive.zip`)](#project-backups-h3c-archivezip).

## Projects

Open **Project settings** in the Studio's top bar to open the modal settings sheet.

[![Project settings](../assets/screens/project-settings.png)](../assets/screens/project-settings.png)

| Control | Does |
| --- | --- |
| **Shared prompt & visual style** | Curated **Visual style** (`ComboField`) plus shared text added before every clip's prompt. |
| **Chain settings** | Settings for [long continuing chains](../continuity/long-chains.md#in-the-studio). |
| **Project & Checkpoints** *(routine actions)* | **Autosave** toggle in the section header, plus **Manage library…** (when not attached to a library project), **Save checkpoint…**, **Duplicate project**, and the saved checkpoints list directly beneath. |
| **Auto backups & Safety snapshots** | Configure periodic timed checkpoints (**Every** `1`–`120` min, **Keep** `1`–`100`), toggle pre-destructive **Safety snapshots**, and filter or restore **Manual** / **Auto** / **Safety** checkpoints (see [Automatic backups and safety snapshots](#automatic-backups-and-safety-snapshots)). |
| **Backups & transfers** | **Export archive** paired directly with **Include archived takes**, plus **Import archive**, **Export JSON**, and **Import JSON** (lightweight JSON manifest of metadata, Story settings, Timeline, and Cast bible; media stays as file references). See [Project backups](#project-backups-h3c-archivezip) below. |
| **Advanced & maintenance** *(collapsed disclosure)* | Expand **Advanced & maintenance** to access [**Export dataset**](#export-dataset), **Import legacy stories** (read-only import of legacy `h3c_state/*.json` entries), and **Download diagnostics** (downloads a redacted troubleshooting bundle; also available from the command palette). |
| **Danger zone** | Isolated at the bottom of **Project & Checkpoints** for **Delete story**, which removes the saved story from Studio while keeping rendered media files on disk. |
| **Still prompt instructions** | Reusable conversion instructions for preparing still guide prompts. |
| **New project** | Start a fresh project in this workflow while keeping uploaded assets. |
| **Back to graph** | Close the sheet and return to the ComfyUI graph. |

AI backend settings and server-side API keys live in Studio's **Story** drawer, and the Timeline's name, width, height, context frames, carry audio and reference size stay on the Timeline node.

### Project backups (`.h3c-archive.zip`)

Use **Export archive** (under **Project settings → Project & Checkpoints → Backups & transfers**, or in the Library Manager) to stream a self-contained `.h3c-archive.zip` backup containing `archive_manifest.json`, `project.json`, sequence media and `manifest.json` (excluding `.latent_cache`), and referenced external audio tracks, reference images, stills, and scene maps.

- **Active dependencies vs. unreferenced history (`Include archived takes`):** Paired beside **Export archive** in **Backups & transfers**. With **Include archived takes** unchecked (the default), Studio keeps backups compact by omitting unreferenced historical takes under `takes/`, while still automatically bundling every `takes/<folder>/` subtree referenced by active timeline pointers (`source_take`, `audio_source_take`, `freeze.source_take`, and `patch.source_take`) and keeping their `manifest.json` `takes` entries so restored timelines stay lossless. Check **Include archived takes** to bundle the entire `takes/` history as well.
- **Unresolved take references:** If an active timeline pointer references a take `created` ID that does not match any active entry in `manifest.json` (`segments`, `patches`, `layers`) or any folder under `takes/`, export completes without aborting and records the unresolved ID in `archive_manifest.json` under both `missing_takes` and `missing_assets` (`{"type": "take", "created": "<id>"}`) so you can detect incomplete backups.
- **Restoring (`Import archive`):** Found in **Backups & transfers**; imports the archive into a new independent project with non-colliding sequence and asset paths, rewriting external asset references and remapping layout hashes across both `manifest.json` and any restored archived takes under `takes/`.

### Export dataset

Expand **Project settings → Project & Checkpoints → Advanced & maintenance** and click **Export dataset** to package rendered takes from the current project (or a multi-project corpus) into a read-only `h3c-dataset-v1` training bundle. Use **Preview** to inspect matched counts and skipped takes before writing files, and configure filters for minimum rating, required/excluded tags, take kinds, and active-only takes:

- **Continuation clips only:** Restricts the primary selection to continuation takes rather than standalone clips.
- **Include parent clips for continuation pairs (even if filtered out)** (`include_lineage_parents`, **checked by default**): Automatically pulls in the parent clip required by each exported continuation take so continuation training pairs remain intact even if filters (such as minimum rating, tags, or **Continuation clips only**) would otherwise exclude the parent. Uncheck it only when you want strict filtering without pulling in parent lineage clips.

For the full training and packaging workflow using exported `h3c-dataset-v1` bundles, see [Training and continuity weights](../continuity/training-and-weights.md#exporting-a-dataset-from-studio).

### New project

**New project** starts a fresh project in the current workflow and lets you pick its required Library **Folder** (defaulting to the currently selected folder or **`General`**, with **`+ New folder…`** to create one inline).

[![The New project confirmation](../assets/screens/new-project.png){ width=420 }](../assets/screens/new-project.png)

Timeline clips, Cast, Story beats and selected references are cleared. Uploaded pictures and connected images/audio remain available so you can begin a new sequence immediately. Generated files on disk are kept. Unapplied form drafts for the old Timeline are cleared. Even if you leave the title blank as an unsaved draft, your chosen folder is remembered and applied on first save.

## Folder layout

```text
user/__system/h3c_projects/
  studio.sqlite3        # unified SQLite store (projects, checkpoints, library metadata, FTS5 search, AI settings)

output/h3_sequences/<name>/
  seg_0001.mp4          # a clip's video, without carried context
  seg_0001.safetensors  # its original audio+video latents
  seg_0001_last.png     # its last frame
  patch@<id>.mp4        # a non-destructive range patch take (plus .safetensors)
  stack@<id>.mp4        # cached PyAV composite for edited or multi-layer clips
  bridge@<id>.mp4       # a bridge's new frames (plus .safetensors, _last.png)
  replace@<id>-<n>.mp4  # a replacement candidate (plus _preview.mp4, _original.mp4)
  <name>_draft.mp4      # on-demand draft full MP4 (also <name>_sofar.mp4 / <name>_partial.mp4 via Export video)
  <name>_full.mp4       # exported master full video (via Export master)
  manifest.json
  checks.json           # only if you ran the continuity check
  takes/                # earlier renders, one folder each
```
