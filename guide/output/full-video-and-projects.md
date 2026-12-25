# Full video and projects

## The full video

Full video joining is **on demand** so individual clip renders and timeline edits stay fast:

- Click **Full video** (or **Video so far** / **Partial video**) in the Stage to build a fast **draft** preview on demand (`<name>_draft.mp4`, `<name>_sofar.mp4`, or `<name>_partial.mp4`) via packet stream-copy where formats match, skipping continuation seam blending so you can review timing quickly.
- When all clips are rendered and continuation seams need blending, click **Export master** to run full continuation seam blending, exposure smoothing, and master encoding into `<name>_full.mp4`. Zero-seam timelines that packet-copy cleanly promote directly to master.
- Builds run in the background while Studio keeps playing individual clips; **Open in new tab** and **Download** save the assembled MP4 from `output/h3_sequences/<name>/`.

While the video plays, a **playhead** follows it along the ruler, the clips and the audio lanes; it holds still at a cut while an [inserted bridge](../continuity/joins-and-bridges.md#only-the-full-video-gets-longer) plays. Click or drag the ruler to move it: the selected clip's take seeks there while the moment is inside that clip, otherwise the video so far (or the full video) plays from there.

- Before that, the Stage's switch reads **Video so far · 5/90**: the clips rendered from the first one on, up to the first clip without a take, joined into `<name>_sofar.mp4` with their bridges and the [ticked audio clips](../sound/audio.md#in-the-full-video) (or H3's audio). Play it after a few clips to check that picture and sound line up, instead of finding out after every clip has rendered. It is built in the background after each status check while clips render, grows as more clips render, keeps playing from the same moment when it grows, and gives way to the full video once every clip has a take. A clip rendered further on, after one that is still missing, waits until the gap is filled.
- In a Timeline that [splits a video across clips](../build/references.md#one-long-video-across-clips), a *partial video* (`<name>_partial.mp4`) stands in until every clip is rendered: current clips play their render, the others play the split video at the same moment.
- Otherwise the full-video links appear once **every clip has a saved take**. An [outdated](../build/timeline.md#outdated-clips) clip plays its saved take until you regenerate it. Re-rendering a clip or changing which take plays invalidates the previous export, and the next status check rebuilds it. Original segment videos and archived takes are preserved.
- Assembly copies the tracks when every clip has the same encoding. Otherwise it re-encodes on the CPU into one common format: the highest frame rate (a 24 fps clip repeats its frames beside 48 fps interpolated clips; every clip keeps its duration, so sound stays in sync), HDR when any clip is HDR (SDR clips are converted, with SDR white where BT.2408 puts it), and the dimensions of the smallest clip by pixel count. Larger clips resize to that width and height, including when aspect ratios differ; this can stretch the picture slightly. Re-rendering a smaller clip at higher resolution automatically rebuilds the preview at the new common size. Original clip files are preserved.
- An assembly progress bar and message appear in the conditional Activity strip while **Video so far** or **Full video** is building, even when you are watching an individual clip. A failed build shows its reason there. An existing preview stays playable during rebuilding.
- Saved clip MP4s already exclude carried context. Audio comes from the saved decoded waveforms with the usual context trimming and overlap fade. Connect decoded images and audio to **H3 Save Segment** to include them; export generates no transitions or new soundtrack.
- **Seamless looped video (`Loop to start`):** When [Loop to start](../build/frame-guides.md#seamless-loop-loop-to-start) is enabled on the last clip (and `trim_out` has not trimmed away its closing frame), full and draft video assembly trims 1 duplicate wrap frame (`1/24` s, keeping interpolated 48/72 fps midpoints) from the end of the final clip and applies a 35 ms raised-cosine cyclic audio crossfade so playback wraps cleanly back to frame 0 without a freeze or click. The Stage viewer automatically enables looped playback in **Full video** view while loop mode is active (you can still toggle looping off or on anytime with the Transport **Loop** button).
- Rendered [bridges](../continuity/joins-and-bridges.md) are played between their clips, and ticked [audio clips](../sound/audio.md#in-the-full-video) replace the clips' H3 audio. A ticked clip stops while an inserted bridge plays its own audio and goes on after it, so the sound is as long as the picture and every clip keeps its part of the recording. A clip set to [play through bridges](../sound/audio.md#plays-through-bridges) runs on under the bridge instead.
- Once [replacement bridges](../continuity/joins-and-bridges.md#replacement-bridges) are available, a selected, current candidate plays in place of the footage it replaces, so the video keeps its length. When the clip after it then starts partway into its file, assembly re-encodes instead of copying.

## Checkpoints and autosave

Studio persists every project in a shared local SQLite database at `user/__system/h3c_projects/studio.sqlite3` (WAL mode + FTS5 full-text search) with debounced autosave and automatic non-destructive migration from earlier `h3c_state/*.json`, `h3c_agent/projects/*.json`, and flat `h3c_projects/` files:

- **Projects Library Manager (`<title> ▾` or `Ctrl/Cmd+K`):** Search, sort, pin, organize into folders, duplicate, archive, soft-delete to Trash, or clean up empty/duplicate drafts without cluttering your library with untouched blank projects.
- **Non-blocking conflict banner:** If a saved draft in SQLite differs from the timeline embedded in an opened ComfyUI workflow, Studio displays a non-blocking banner below the header with **Keep saved draft** and **Load from workflow** so neither copy is silently overwritten.
- **Lightweight checkpoints:** Open **Story → Checkpoints** (or **Project settings → Save checkpoint…**) to capture a named snapshot of your timeline, story, and active take IDs (`created` timestamps). Zero videos or latents are copied on disk.
- **Safe restore & cleanup protection:** Restoring a checkpoint validates required takes first, saves a `"Before restore"` safety checkpoint, and then atomically restores the timeline and active takes. Takes referenced by any saved checkpoint or active edit are automatically protected from take deletion.

## Projects

Open **Project settings** in the Studio's top bar to open the modal settings sheet.

[![Project settings](../assets/screens/project-settings.png)](../assets/screens/project-settings.png)

| Control | Does |
| --- | --- |
| **Shared prompt & visual style** | Curated **Visual style** (`ComboField`) plus shared text added before every clip's prompt. |
| **Chain settings** | Settings for [long continuing chains](../continuity/long-chains.md#in-the-studio). |
| **Duplicate / Export project JSON / Import project JSON** | Duplicate the current project into an independent sequence, or export/import a lightweight JSON project archive (metadata, Story settings, Timeline, Cast bible; media stays as file references). |
| **Still prompt instructions** | Reusable conversion instructions for preparing still guide prompts. |
| **New project** | Start a fresh project in this workflow while keeping uploaded assets. |
| **Back to graph** | Close the sheet and return to the ComfyUI graph. |

AI backend settings and server-side API keys live in Studio's **Story** drawer, and the Timeline's name, width, height, context frames, carry audio and reference size stay on the Timeline node.

### New project

**New project** starts a fresh project in the current workflow.

[![The New project confirmation](../assets/screens/new-project.png){ width=420 }](../assets/screens/new-project.png)

Timeline clips, Cast, Story beats and selected references are cleared. Uploaded pictures and connected images/audio remain available so you can begin a new sequence immediately. Generated files on disk are kept. Unapplied form drafts for the old Timeline are cleared.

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
  <name>_draft.mp4      # fast on-demand packet-copy preview
  <name>_full.mp4       # exported master full video
  manifest.json
  checks.json           # only if you ran the continuity check
  takes/                # earlier renders, one folder each
```
