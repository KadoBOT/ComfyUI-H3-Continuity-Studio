# Timeline and clips

The Timeline contains **clips**, each with its own prompt, seed, length and join. The strip along the bottom of the Studio is where you arrange them. Independent video lanes can place clips at the same time.

[![The Timeline strip, with six rendered clips and a bridge](../assets/screens/timeline-strip.png)](../assets/screens/timeline-strip.png)

## Add, resize and arrange

| To | Do this |
| --- | --- |
| Add a clip | Click the trailing **+ Clip** button at the end of the track (or **Add clip** in expanded track mode). |
| Resize or trim a clip | Drag an **unrendered** clip's right edge to resize its `frames` (snapping to H3's frame grid unless [Exact length](exact-lengths.md) is on; with [beats detected](../sound/audio.md#add-audio) and **Snap to beats** ticked, it snaps to beats). Drag either edge of a **rendered** clip to trim it non-destructively without re-rendering (`Shift+Drag` to Slip or Slide). |
| Find a moment | Click or drag the `24px` ruler or its playhead scrubber handle: the unified playhead moves across every lane and the [video so far or the full video](../output/full-video-and-projects.md#the-full-video) plays from that moment. |
| Select a clip | Click it. The Right Inspector and the Stage follow. Use `Shift+Click`, `Ctrl/Cmd+Click`, or marquee drag to select multiple clips. |
| Edit a join or bridge | Select the following clip and open **Continuity → Join with previous clip / Bridge**, or click the bridge diamond on the join. |
| Add another video of a clip's time | **+ Video** in the clip's **Continuity** tab: a second angle that the clip swaps to. See [Videos in one clip](video-layers.md). |
| Grade clip color or apply a 3D LUT | Open the clip's **Color** tab for non-destructive **Exposure**, **Contrast**, **Saturation**, **Temperature**, **Tint**, **Lift / Gamma / Gain**, `.cube` 3D LUTs, **Bypass**, **Copy / Paste / Reset**, and sequence **Look LUT** with live WebGL2 preview. |
| Move, copy or delete | Use the clip header controls (`Play join`, reorder, copy, delete). The copy gets a new seed. |
| Split a clip | Press **S** at the playhead for an instant non-destructive razor split (`source_take` on rendered clips, zero file duplication), or use **Split before Shot N** in the clip's **Still shots** tab when a prompt has multiple `[Shot N]` stages. |
| Work in Storyboard view | Click the **Storyboard** tab in the top bar (or the **Storyboard view** icon button beside **Expand timeline**) to review scene-grouped shot cards, reorder shots, edit joins/prompts inline, add/duplicate/delete clips, and play inline previews; see [Storyboard view](../getting-started/studio-tour.md#storyboard-view). |
| Work in Expanded Timeline view | Click the **Expand timeline** icon button beside Zoom to open the full-screen workspace with visual **Memory** wires, a nested **`↳ Bridges`** lane, inline playback, addable lanes, and the Floating **Composer**. Click **Viewer** (or press **Esc**) to return; see [Expanded timeline and Composer](expanded-timeline.md). |

!!! tip "Non-destructive editing, sub-clip patches, and take comping"
    For the full Timeline transport bar, keyboard shortcuts (`Space`, `J`/`K`/`L`, `I`/`O`, `S`, `M`), non-destructive trim/branch/freeze, surgical `[In, Out]` **Visual AI**, **Audio** (`Mute` / `Duck` / Arm D AI audio), and **Fix frame** patches, the collapsible **Edits on Clip N** tray, take comping, and **Flatten clip** (Instant vs GPU Flatten), see [Editing clips, patches, and audio](video-editing.md).

!!! info "H3's frame grid"
    H3 generates at 24 fps, in lengths of `17k + 5` frames for a clip that starts fresh (at least 22) and `17k` new frames for a clip that continues the one before (at least 17). Without Exact length, every clip snaps to that grid. The default maximum is 362 frames; see [Long clips](long-clips.md) to raise it.

## Independent video, audio and text lanes

Click **[+ Track ▾]** in the Timeline toolbar to add a **Video lane**, **Audio lane**, or **Timed text lane**. Video adds an empty lane above the others. Audio offers the upload flow; timed text imports Whisper JSON. Cancelling an import leaves an empty lane. Audio lanes still share H3's three standard audio-reference slots.

Use **Expand video lanes** beside the combined Video row to see each independent lane. **Collapse video lanes** restores the compact output view without changing the project. The uppermost video lane is visible wherever it contains a clip; gaps reveal lower lanes, and a gap in every lane is black. The combined row shows that visible output.

Drag a clip in an expanded lane to move it without shifting other clips. It snaps to clip starts and ends across video lanes and to the playhead, with a vertical guide. Hold **Shift** to bypass snapping. Drag the right edge to resize. Clips on the same lane cannot overlap.

The **Overlaps** row identifies pairs by clip number. Select a pair to open its inspector: enable **Use switch**, choose its source order, switch frame, centered fade (0–12 frames) and sound source. The complete fade must fit within the overlap. A third higher lane can still cover that pair. The existing [videos within one clip](video-layers.md) keep their own switch controls.

The trash icon in a lane header deletes it immediately when empty. A lane with clips, audio or text asks for confirmation. **Undo** restores its contents, placement and switches. Deleting a lane keeps its media files.

### Locking video, audio, and text lanes

Lock any video, audio, or timed-text lane to protect finalized cuts, music, or transcripts from accidental edits while you work on other lanes. Lock state persists in the project (`tracks[].locked: true`, omitted when unlocked) across saves, checkpoints, and reloads.

- **Where to lock and unlock:**
    - **Classic Track Editor (`Expand video lanes`):** Click the **padlock** button in any video, audio, or text lane header.
    - **Classic Audio Lanes:** Click the **padlock** button next to **M** (Mute) and **S** (Solo) in the audio lane header.
    - **Expanded Timeline:** Click the **padlock** button in any **Video** lane header or in the `68px` **Audio** rail header beside **M** and **S** (and on text lane headers when shown).
    - **Keyboard shortcut:** Press ++alt+l++ (active in every shortcut mode; ++alt+shift+l++ also works in **Single key** and **Off** modes, while **Require Alt+Shift** keeps ++alt+shift+l++ for shuttle forward) to toggle lock on the currently selected video, audio, or text lane.
- **Visual cue:** Locked lanes show an amber padlock, dimmed header controls with disabled add/delete buttons, and a subtle diagonal hatch overlay across the lane body.
- **Blocked edit actions:** While a lane is locked, Studio blocks mutations on that lane with a toast notice (and the [Timeline HTTP API](../automation/api.md#revisions-plans-and-idempotency) / [MCP](../automation/mcp.md) return `409 track_locked`):
    - *Video lanes:* moving or dragging clips onto or off the lane, trimming, slipping, sliding, resizing, splitting, duplicating, retiming, deleting clips, adding clips or dropping video files onto the lane, and deleting the lane.
    - *Audio lanes:* dragging/moving, trimming/resizing, replacing or dropping audio files, editing gain/fade/timing settings, deleting audio clips, and deleting the lane.
    - *Text lanes:* editing timed-text cues/settings on the lane and deleting the lane.
- **Actions that remain available:**
    - **Selection and inspection:** Click any clip, audio clip, or text lane on a locked track to inspect its settings.
    - **Playback and scrubbing:** Play, shuttle, step frames, and scrub the playhead across locked lanes normally.
    - **Audio auditioning:** **M** (Mute) and **S** (Solo) stay interactive on locked audio lanes so you can isolate or silence protected soundtracks while editing other lanes.
    - **Independent sequence-clock lock:** Persistent lane locking (`tracks[].locked`) is separate from an uploaded recording's per-clip [Locked to the sequence clock](../sound/audio.md#locked-to-the-sequence-clock) setting (`audio_clips[].locked`).

Existing projects keep their old layout until you add a typed lane. That edit converts their clips to one video lane at the same times and retains existing layers, audio and text. Simply opening a project does not migrate it.

Clip placement, audio and text use the Timeline clock. An insertion bridge pauses that clock globally while its extra movie frames play; every track resumes at the same authored time. An audio lane set to [play through bridges](../sound/audio.md#plays-through-bridges) is the exception: it keeps running, so the clips after the bridge hear it later. Output length is the latest clip end plus inserted bridges. A missing visible take prevents a complete export; the partial preview labels missing footage.

## Join with the previous clip

With independent lanes, Continue uses the preceding adjacent clip on the **same video lane**. A gap needs Cut or New scene; a clip on another lane cannot provide its carry frames.

Click the **Seam pill** between two clips (or the join chip in the clip header) to open the **Join & Bridge** inspector, or check the clip's **Continuity** tab.

[![Continuity tab](../assets/screens/clip-settings.png){ align=right width=280 }](../assets/screens/clip-settings.png)

- **Continue**: the clip carries the previous clip's last frames, `context_frames` of them, as native H3 context, so motion and sound continue.
- **Transition**: carries preceding frames while staging a motivated transition move (`Join cue` `ComboField`).
- **Cut**: a new camera angle in the same place. No frames are carried, but with [visual memory](../continuity/visual-memory.md) the clip can still remember the scene.
- **New scene**: a cut to a different place, time or look. It starts a new scene for visual memory.

A **bridge** is a generated move between two rendered clips; see [Joins and bridges](../continuity/joins-and-bridges.md).

## Inspector tabs, section by section

**Clip tab (Clip prompt, Sections/Raw text & Story beat)**
:   Edit the clip's **Prompt** in **Sections** or **Raw text** mode, insert `@imageN` / `@audioN` / `@videoN` mentions, and manage Story beat actions. See [Writing prompts](prompts.md).

**Continuity tab (Length, Seed, Join, Bridge, Visual memory, Loop to start, FLF2VA & Layers)**
:   Configure clip **Length** (with **Exact length** for [frame-exact edits](exact-lengths.md)), **Seed** & **Seed mode**, join type, **Bridge** controls (**Insert bridge** and **AI Draft Bridge**), [Visual memory](../continuity/visual-memory.md), **+ Video** layers ([Videos in one clip](video-layers.md)), **Loop to start** on the last clip ([Seamless loop](frame-guides.md#seamless-loop-loop-to-start) — turns the final clip's closing frame into Clip 1's opening frame for infinite looping videos), and **First & Last Frame + Cached References** (an experimental per-clip switch right under **First & last frame** / **Loop to start** that converts first, last and reference images into reusable cached references for FLF2VA workflows).

    On a clip that currently runs as Reference-guided video (`REF2VA`), **First & Last Frame + Cached References** reads **Switch to First & Last Frame**. Turning it on adopts accepted First and Last guides as the clip's start and end frames and turns mentioned images into cached image references. Audio it mentions (`@audio1`, or an audio clip in the audio lane under this clip) stays an audio reference, encoded by the H3 audio VAE exactly as REF2VA encodes it and numbered before any cached audio references. Use FLF2VA base weights together with FLF2VA-compatible LoRAs (disable Ref2VA-trained LoRAs such as LMS sharpness that patch `adaln_proj` and can break Frame 0 locking). The switch is disabled with the reason shown inline when the clip cannot convert:

    - **Raw video** (`@video1`, `@video_audio1`): the Studio cannot convert raw video to a cached reference. Create a cached video reference with RefForge's **Create H3 RefMod** node, assign it under **Cached references** on the **References** view, and mention that slot instead.
    - **No First frame** on a fresh clip: choose one under **First & last frame** or accept a First guide under **Still shots**.

**Takes tab (Saved takes, Add to Comp & Continuity check)**
:   Review, rate, and switch saved [takes](../continuity/takes.md), click **Add to Comp** to layer a saved take over `[In, Out]` with zero GPU render, and inspect [continuity check](../continuity/check.md) results.

**Still shots tab (First & last frame, Timed shots & Scene map)**
:   Pick or upload [First and last frames](frame-guides.md), manage timed-shot guides and shot splits, **Scene maps** ([Scene maps](scene-maps.md)), and accepted appearance plates.

## Clip color labels, Bulk Inspector, and Edit Index

You can tag clips with optional `#RRGGBB` color labels (`Blue`, `Cyan`, `Green`, `Yellow`, `Red`, `Pink`, `Purple`, or `Sand`) to organize scenes, B-roll, or review passes. Color labels are visual-only metadata: assigning, changing, or clearing a color never changes `layout_key()` or invalidates rendered takes, and split or duplicated clips inherit the source clip's color.

- **Single-clip color labels:** Open a clip in the Right Inspector and pick a swatch in the **Color label** row—or click **Clear** to remove it. You can also assign or clear a clip's color label from the **Color label** swatch row inside the Floating Composer's **More** drawer in [Expanded Timeline](expanded-timeline.md), from the Storyboard shot card swatch button popover, or by right-clicking any clip on the Timeline strip, in an expanded video lane, or in Expanded Timeline (or via the contextual **More** menu). Labeled clips display a 3 px top color stripe across Timeline strip, Expanded Timeline, Storyboard cards, and Continuity Sheet views while preserving cut, new-scene, trim, selection, and check-issue border indicators.
- **Bulk color labels:** Select multiple clips (`Shift+Click`, `Ctrl/Cmd+Click`, or marquee drag) to open the **Bulk Inspector**. Its **Color label** section displays the shared color name, `None`, or `Mixed colors`, and lets you apply or clear a color label across every selected clip in one undoable edit.
- **Paste Attributes:** Click **Copy Attributes** (`Ctrl/Cmd+Shift+C`) on a source clip, select one or more target clips, and click **Paste Attributes** (`Ctrl/Cmd+Shift+V`). Tick or untick **Color label** in the **Paste Attributes** dialog to copy and paste a clip's color label (or clear it when the source clip has none) alongside or independently of other clip attributes without overwriting prompts, beats, or frame uploads.
- **Edit Index & Storyboard color filtering:** Click **Index** in the Timeline toolbar (or press `Cmd/Ctrl+F`) to open the **Edit Index** drawer in Classic or Expanded Timeline, or switch to **Storyboard** view. Labeled clips show their color stripe (and a matching color dot in Edit Index rows), and the **Color** filter chip row lets you filter clips by one or more color labels (combinable with status filters such as `All`, `Flagged`, and `Unrendered`, plus Edit Index search text, join kind, and `@` mentions; click **Clear** or **Show all shots** to reset). Typing a preset color name such as `Blue` or `Red` in the Edit Index search box also matches labeled clips.
- **Read-only timelines:** On read-only timelines or when prompt drafts are locked, single-clip, Floating Composer, Storyboard card popover, right-click, Bulk Inspector, and Paste Attributes color controls are disabled while existing color stripes and Edit Index / Storyboard color filters remain usable.

## Rendering

| Button | Renders |
| --- | --- |
| **Render next** | The next unrendered clip, or once every clip has a take, the next unrendered [bridge](../continuity/joins-and-bridges.md#bridges). Stays disabled when only [outdated](#outdated-clips) clips remain. Runs zero-GPU [Continuity preflight](../continuity/preflight.md) before queueing (clean clips queue immediately; issues open the standalone preflight modal). |
| **Render N remaining** / **Render N remaining (+M outdated)** / **Re-render M outdated** | Renders unrendered clips, video layers, and active bridges in canonical Timeline order. Fresh-sequence runs check all unrendered clips with zero-GPU [Continuity preflight](../continuity/preflight.md) (opening the standalone modal only when warnings exist). When the Batch Render review dialog opens—for [outdated](#outdated-clips) clips or video layers on a native timeline (all outdated items checked by default), **Re-render all**, or **Render Selected**—Continuity preflight runs inside it to surface timing, upstream, and continuity warnings and offer one-click safe auto-fixes alongside choosing which outdated items to include, previewing the exact render order, or clicking **Skip outdated**. |
| **Render clip N** | Only that clip, using its saved neighbours as anchors. Runs zero-GPU [Continuity preflight](../continuity/preflight.md) before queueing (clean clips queue immediately; patch-only and read-only renders skip the gate) and opens the standalone preflight modal only when timing, upstream, or continuity issues are found. |

ComfyUI's **Run** button also works: each queued run renders the next clip that needs it.

Multi-step Studio batch renders run on the **ComfyUI server** (persisted in `studio.sqlite3` with one active batch per sequence and FIFO scheduling across workflows). Closing the browser tab, reloading, or switching to another workflow tab does not interrupt a running batch, while switching, creating, or deleting a story in the same Studio workflow requires finishing or stopping an active or paused batch first; each step's trim baking and randomized seed allocation run lazily on the server right before submission, and only one prompt sits in ComfyUI's queue at a time so ad-hoc renders from other workflows interleave cleanly.

- **Pause, Resume & Scoped Stop:** Use **Pause** in Studio (or on the Timeline node face) to finish the current clip and pause before the next step, or **Stop** to cancel only this workflow's active render or batch without clearing or interrupting other workflows. While a batch is paused, you can edit clips or render single clips manually, then press **Resume** to pick up saved edits and continue.
- **Restart safety:** If ComfyUI restarts while a batch is queued or running, the batch recovers safely as **paused** (never auto-starting GPU work on boot) with one-click **Resume** and **Cancel** controls.
- **After a failure:** Fix the cause and press **Render** again: it carries on with the clips that are not rendered yet.

A clip is **current** when its saved render still matches its prompt, seed, length, join, pictures, memory and the node's settings. Change any of those and the clip needs a render again; the Timeline says why when you point at it. A clip that **continues** another also needs a render when the clip before it renders again.

!!! tip "Re-rendering one clip"
    **Render clip N** renders only that clip, with its saved neighbours as anchors. Re-rendering can put later clips that continue it, or remember frames from it, out of date; the Timeline marks them and says why, and nothing renders again until you ask.

If the next clip's saved starting frames cannot be reused (for example, it was rendered as a Cut or at another resolution), **Render clip N** asks before queueing. The confirmation lists the dependent clips that will need rebuilding. Their existing videos and affected bridges move to **Takes** only after the new clip saves successfully; independent clips keep their renders. Cancelling or a failed save leaves the existing renders in place. Use **Render remaining** afterward to rebuild continuity and the complete video.

## Where files go

### Checkpoints and duplicating a project

Studio keeps your live draft in `user/__system/h3c_projects/studio.sqlite3` without duplicating media files.

- **Saved · Checkpoints ▾** (in the 44px header): save or restore lightweight JSON **Checkpoints** recording the Timeline, Story brief, Cast registry and active take pointers. Any take referenced by a checkpoint is protected during Takes cleanup.
- **Project settings → Duplicate project**: fork the current Timeline, prompts, Cast and settings into a new independent project with its own render folder (`output/h3_sequences/<new_name>/`) so you can explore an alternate cut without overwriting the original renders.
- **Project settings → Export JSON / Import JSON**: share or archive lightweight project JSON without copying MP4 or latent files.

### Outdated clips

A clip whose prompt, length, settings or references changed after it rendered, or whose remembered clip was rendered again, is **outdated**: it keeps its picture and video, is drawn with a dashed border and ⟳, and plays in the full video until you regenerate it. Its tooltip says what changed. Clicking **Render N remaining (+M outdated)** or **Re-render M outdated** opens a pre-render review dialog with outdated clips and video layers checked by default:

- **Selective inclusion & live order preview:** Uncheck any outdated clip or video layer you want to keep as-is, use **Select all** / **Select none**, and review the exact canonical render order before starting.
- **Prerequisite locking:** Any outdated clip required by an unrendered or checked clip (for example, resolution, guide, plate, text, or visual-memory changes) stays checked and locked with the reason shown; **Skip outdated** is disabled when unrendered clips cannot legally run without outdated predecessors.
- **Continuity-preserving rebuilds:** Compatible continuing followers stay untouched while earlier clips pin to their saved opening frames. Incompatible followers are pulled in automatically, and whenever a clip and its continuing follower both run in the batch, the earlier clip generates a fresh ending instead of freezing to the follower's old frames.
- **Safe cancellation:** Untouched takes remain playable on disk, non-destructive trims and randomized seeds commit lazily right before each step runs, and mixed/re-render batches execute one step at a time (`ahead = 1`) so a failed or cancelled step never runs downstream clips against stale predecessors. You can also select a single clip and press **Render clip N** to update just that clip.

Saved takes stay with their clip, not its position: inserting, removing or moving a clip never hides the clips after it, and rendering a clip normally moves only that clip's earlier take to `takes/`. Confirmed continuity recovery also archives the dependent clips named in the warning. Takes of a clip you removed stay in the folder and come back with the clip (for example through Undo).

If a status check fails or times out, the Studio keeps showing the clips it last knew about, with a note, instead of showing them as unrendered.

Renders are written to `output/h3_sequences/<name>/`: one MP4, one latent file (`.safetensors`) and a last-frame PNG per clip, a manifest, the full video, and a `takes/` folder for earlier renders. Keep the folder together; the latents are what let a later clip continue exactly. Each clip's MP4 carries the workflow that rendered it: drop it on the ComfyUI canvas to load that workflow ([Takes](../continuity/takes.md#files)).

## Status you can read

The head of the Studio reads like **6 clips · 30.8 s · 1 bridge, +1.9 s · All 6 boxes are rendered.** The *+1.9 s* is the time inserted bridges add to the *full video only*; the Timeline's own time, audio lanes and timed text do not include it. [Replacements](../continuity/joins-and-bridges.md#replacement-bridges) are counted after it, for example *· 2 replacements*, and add no time.
