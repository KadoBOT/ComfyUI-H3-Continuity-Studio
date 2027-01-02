# Takes

Each new render of a clip moves the one before it into the sequence folder's `takes/`; a new render of a bridge or surgical chunk patch does the same. The **Takes** tab plays them beside the take in use, puts one back without rendering, layers a saved take into a clip comp (**Add to Comp**), renders several unique-seed takes at once, and safely deletes the ones you don't need while protecting takes referenced by edits and checkpoints. A Timeline whose takes you never open renders exactly as before.

## The Takes section

Select a clip and open the **Takes** tab. A bridge before the clip has its own list under the bridge's panel, **Takes of the bridge before clip N**.

[![The Takes tab](../assets/screens/takes.png){ align=right width=300 }](../assets/screens/takes.png)

The first line is the take in use, such as *In use: rendered 11-02 06:59 · seed 73555*. Then come the other takes, newest first, each with when it was rendered, its seed, whether it can be used, and **Play**, **Compare**, **Use** and **Delete**.

Under the take in use and under each take, a line says how it was made, for example *1280×720 · 97 frames at 24 fps · Model: h3_video · LoRAs: detail (0.8), style (1)*. The size, length and frame rate are those of the take's video. The model and the LoRAs are the ones its run loaded on the way to **H3 Save Segment**: a bypassed LoRA, one at strength 0, and the model **H3 Continuation Model** did not use for this clip are left out. Hover the line for the files' full names. Takes rendered before this was recorded show only the video's size and length.

A take **can be used** when it fits the clip as it is now and both clips beside it, so that using it never makes a neighbour render again. Otherwise its row says why, from the first rule it fails:

| Line | Means |
| --- | --- |
| Can be used | Its seed on the clip makes the clip current, and it joins the clips on both sides. |
| Can't be used: its files are missing | Its video or latents are gone from its folder. |
| Can't be used: seed not recorded | Saved before takes recorded their seed. It can still be played and deleted. |
| Can't be used: it was rendered as box 4 | Made for another place: clips were added or removed before it. |
| Can't be used: the box changed after this take | Its prompt, length, cut, pictures, RefMods, guides, clips, timed text or memory changed. |
| Can't be used: the node's settings changed | Width, height, context, audio or reference size changed since. |
| Can't be used: a box it remembers has another take | A clip it remembers a frame of rendered again, or has another take in use. |
| Can't be used: the box before changed | It continued from the clip before, which now ends with other frames. |
| Can't be used: the box after changed | The clip after continued from this one, and this take ends with other frames. |

Joins are compared against the saved latents of the neighbouring clip, within 0.001. A take that carried no frames (a cut, or clip 1) has no join with the clip before.

## Rating, tags and where a take came from

Each take, and the take in use, has five stars and a short **tag** (up to 40 characters, such as *wide* or *best smile*). Press a star to rate the take; press its current rating again to clear it. Marks are saved in the sequence folder's `takes_marks.json` by the take's render time, so they stay with a take when you **Use** it and when it goes back to `takes/`.

A take of a continuing clip also says which take of the clip before it continued from, for example *from box 2’s take of 11-04 07:30 (in use)*. Takes saved before this was recorded show no such line.

To try a different continuation without losing this one, use **Fork as a copy** ([Projects](../output/full-video-and-projects.md#projects)).

## Using a take

**Use** puts the take in place: the take in use moves to `takes/`, the chosen take's files move back, and the clip gets the take's seed, as one undo step. **Nothing renders.**

Using a take can put other renders out of date, so **Use** lists them first and asks, for example "Boxes 7 and 9 remember a frame of box 3 and will need a new render." or "The bridge before box 4 will need a new render." **Use this take** goes ahead; **Cancel** keeps the take in use. Each take keeps its files' stamps, so switching back makes the others current again. Once every clip is done, the status rebuilds the [full video](../output/full-video-and-projects.md) with the chosen take.

## Compare takes and comp into a clip

Takes can be compared directly inside the Studio Stage viewport using the inline **A/B comparison player**, which keeps your current timestamp and play/pause state when launched on the same clip and remembers your layout, wipe position, audio source, swap state, and lead-in preference across sessions.

### Entry points

- **Takes section header (`Compare A/B`)**: Available on **Clip takes**, **Bridge takes**, and **Patch takes** whenever at least two playable takes exist. Opens with the active take in slot A and the highest-priority saved take in slot B.
- **Per-take row or thumbnail (`Compare`)**: Opens with the active take in slot A and that specific saved take in slot B.
- **Stage toolbar (`Compare A/B`)**: Opens inline comparison for the selected clip (or bridge/chosen take) whenever at least two playable takes exist.
- **Single-take preview (`Play`)**: Plays a single saved take in the Stage player; from there you can click **Compare A/B** in the Stage toolbar to compare it inline against the active take.

### Selecting Take A and Take B

When two or more playable takes exist for the clip, bridge, or patch, the **Take A** and **Take B** pickers in the comparison control bar let you compare any pair of takes (active or saved) at the current timestamp. Choosing the take currently loaded in the opposite slot automatically swaps A and B.

- **Swap A/B** (`S`): Flips the left and right panes without reloading the videos.
- **Audio** (`A`, `B`, or `Mute` / `M`): Auditions Take A's audio, Take B's audio, or mutes both.
- **Use Take B**: Promotes the take currently loaded in slot B to the active take (disabled if slot B is already the active take or cannot be used).

### Modes and shortcuts

Switch comparison layouts from the control bar or keyboard without losing your playhead position or playback state:

| Mode / Action | Control | Shortcut |
| --- | --- | --- |
| Side-by-side (equal-width synchronized panes) | **Side-by-side** | `1` |
| Split-wipe overlay with draggable divider (`-5%`, `25%`, `50%`, `75%`, `+5%`; `←`/`→` when divider is focused) | **Wipe** | `2` |
| Rapid A/B Flip (full-frame toggle; click Stage to flip) | **Flip** | `3` (layout), `F` (flip A/B) |
| Swap left/right panes | **Swap A/B** | `S` |
| Toggle preceding-clip or patch-prefix pre-roll | **Lead-in** | `P` |
| Toggle mute | **Audio: Mute** | `M` |
| Play / pause, frame step, shuttle, loop | **Play**, **-1f** / **+1f**, scrubber, **Loop** | `Space`, `,`/`.` (`←`/`→`), `J`/`K` (shuttle), `L` (toggle loop) |
| Mark / clear clip `[In, Out]` range | Timeline ruler | `I`, `O`, `Alt+X` |
| Exit comparison | **Exit** / **Exit compare** | `Esc` |

Single-key shortcuts respect Studio's keyboard shortcut mode (in **Require Alt+Shift** mode, `Alt+Shift` is required for character keys including `1`/`2`/`3`); `Tab` is never hijacked so keyboard focus navigation continues to work normally. To customize Take Compare bindings or switch NLE presets, open the **Keyboard Shortcuts** modal (`?` or `Ctrl+/`) and select the **Take Compare** scope tab—remaps are isolated from the main Studio scope, support inline **Swap** / **Reassign** / **Cancel** conflict resolution, and are included in **Export JSON** / **Import JSON** keymap backups.

### `[In, Out]` range and preceding-clip Lead-in

- **`[In, Out]` range (clip takes)**: When an active `[In, Out]` range falls inside the compared clip, the comparison scrubber highlights that span and loops playback within `[In, Out]` (while **Lead-in** is off). Range edits (`I`, `O`, `Alt+X`, or ruler handles) sync live into the comparison player.
- **Lead-in (`P`)**: For clip takes and bridge takes that have a rendered preceding clip—and for mid-clip surgical patches that have rendered clip footage before `patch.in_frame`—toggling **Lead-in** prepends up to 1.0 s of pre-roll before a `CUT` tick on the scrubber so you can audition the continuity seam into both takes. During the pre-roll segment, take audio is muted and your selected `A`/`B`/`Mute` audio resumes at the cut. When no preceding footage is available (for example, Clip 1 or an unrendered predecessor), **Lead-in** is disabled with a tooltip explaining why.

### Exiting comparison

Click **Exit** in the comparison control bar, click **Exit compare** in the Stage toolbar, or press `Esc` to leave comparison mode. Studio preserves your current timestamp and play/pause state and returns to the Stage view you launched from (the active clip take, the bridge preview, or the single saved take preview).

When the clip gets a new take, the player goes back to the take in use, so a finished render is what you see: this holds while the Studio is open and when you render from the Timeline node (**Generate clip N**) and open the Studio afterwards.

Click **Add to Comp** on any saved clip take to overlay that take over the marked `[In, Out]` range (or the full clip) as a non-destructive `kind: "take"` patch lane—with zero GPU render and zero file duplication. Comped take lanes appear in the collapsible **Edits on Clip N** tray with an eye bypass toggle and remain active across base-take switches. See [Comping takes, the edit tray, and Flattening](../build/video-editing.md#comping-takes-the-edit-tray-and-flattening).

Rendered surgical patches (`Visual AI`, `Audio` AI regeneration, and `Fix frame`) keep their own take history in the Patch Inspector's **Takes** tab, where you can play, compare, use, rate, and prune patch takes independently of the host clip.

## Make several takes

The **Takes** selector beside **Render clip N** (and inside the Patch Inspector's **Settings** tab) sets how many takes to render in one batch, from **1 to 6**. Each run receives a pre-allocated unique 64-bit seed (keeping the clip's fixed seed on run 1 when `seed_mode` is Fixed without overwriting it) and defers rebuilding the full video until the final take lands. When the batch finishes, all generated takes are ready to play, rate, switch, or **Add to Comp**, and the selector resets to 1. **Retake** on [the continuity check](check.md) renders one take.

## Generate a new ending

When the next clip already has a compatible continuation, **Render clip N** preserves the ending overlap. The thumbnail shows the last frame, so it can look much the same after a new take.

To generate a new ending, hold **Ctrl** (Mac: **Cmd**) and click **Render clip N**. Studio lists the clips that will need a new render (and on multi-take batches applies the rebuild receipt cleanly on run 1 only). After the selected clip saves, Studio keeps the previous versions in **Takes**. Use **Render remaining** to rebuild the dependent clips from the new take.

## Delete takes

Each delete counts first and asks, for example "Delete 12 takes (1.4 GB)? This can't be undone." The question shows right under what you pressed: under the take's row, under the take in use, or under the section's buttons.

- **Delete** on a row deletes that take.
- **Delete other takes** deletes every saved take of this clip, bridge, or patch and keeps the take in use.
- **Delete unusable takes in this sequence** deletes every take that can't be used now, for any clip, bridge, or patch.

A deleted take is gone for good. Deletes never touch the take in use or anything outside `takes/`, and **automatically protect** any take still referenced by a saved [Checkpoint](../output/full-video-and-projects.md#checkpoints-and-autosave), a razor-split clip (`box.source_take`), a freeze hold (`box.freeze.source_take`), or a comped/split patch (`patch.source_take`), reporting how many referenced takes were kept.

## While the sequence renders

While a run of this sequence is running or waiting in ComfyUI's queue, **Use** and the deletes are off ("Wait until this sequence's runs finish."), and nothing is put back. **Play** still works. Right after an edit they are also off until the Studio has read the new status.

Playing a take while its clip renders again never costs the new render. On Windows a video that is playing can't be moved, so the new take is saved first and the earlier take is then copied to `takes/`; its original file is removed by a later save, once it is closed. If another program won't let the earlier take be copied either, the new take is still saved and the earlier one moves to `takes/` after that program closes it.

## Undo, Redo and older workflows

Whenever the Timeline names a seed that a saved take fits, that take is put back. So **Ctrl+Z** after a **Use** or a render brings the earlier take back with its seed, **Ctrl+Y** brings the newer one back, and opening an older copy of the workflow does the same. Keep **one Timeline per sequence open**: two tabs or two nodes on the same sequence with different seeds each put back their own take, so the take in use can flip back and forth.

## Files

Takes live in `output/h3_sequences/<name>/takes/`, one folder each, named for the files' stem and when they moved there, for example `seg_0003_20261006-135000`, `bridge@<id>_20261006-135000`, or `patch@<id>_20261130-120000`. The manifest lists them under `takes`.

The MP4 of every take rendered from a workflow carries that workflow, as ComfyUI's own **Save Video** files do: drop the file on the ComfyUI canvas to load the workflow, with the Timeline as it was for that render. Starting ComfyUI with `--disable-metadata` leaves it out. The full video is joined from the clips and carries no workflow.
