# Video layers: several videos on one stretch of Timeline time

**Status:** approved by the user on 2026-11-12 with the four changes below (roadmap feature VL0). VL1 is scoped from this document.
**Checked against:** development `main` at `c36afbb` (tag v0.22.0), the same commit as the installed copy the handoff was written from.
**Handoff:** `D:/development/rambrogi/work/orrery-video-studio/docs/creative-studies/2026-11-11-animation-studio-crew-template/h3-studio-video-layers-handoff.md`
**Mockups:** `docs/superpowers/specs/2026-11-12-video-layers/` (`mockups.html`, rendered to `fig-*.png`)

## Approval

The user approved the design and all seven decisions as recommended on 2026-11-12, after a review in the Orrery session that wrote the handoff, with four changes. They are applied in the sections they name.

1. **The acceptance test is self-contained.** Downscaled copies of `02a` and `02b` are committed as test fixtures in this repository; the test never reads the production folder (First slice).
2. **The read-only guard ships before VL1.** An editor that meets an unknown `requires` entry opens the timeline read-only and says why. It lands as its own small change before stacks (caveat 3, Risks).
3. **The on-screen memory rule already covers the test production.** Its remembered frames of `09-hush-rises` fall on the side of the swap at frame 45 that shows the intended painting, so explicit memory sources are not needed for it (caveat 6).
4. **The collapsed stripes are thicker** than in figure 2, so they read at clip size (Timeline UI).

Kept as drawn: the *under 2b* caption on the main video's Last tile, and the thin bar for the main video's row in the expanded stack.

## Summary

A clip on the Timeline can hold up to four videos. Each is a full H3 generation with its own prompt, seed, First and Last frames, and all of them span exactly that clip's time. A switch plan on the clip says which video is on screen when: swap frames, a fade centred on each swap, and the sound choice.

The main track keeps defining time. Extra videos never advance the film clock, so every video in a clip hears the same audio windows, speaks the same dialogue cues and sits under the same timed text. The full video, "so far" and the Viewer play a composited shot.

Recommendation: **Model B, videos stacked inside a clip.** The main lanes of Model A would force a new answer to "the clip before" in about 290 lines of code that assume it is position − 1, while Model B needs none. It also leaves the Timeline unchanged for anyone who doesn't use the feature.

Words used here:

- **Video**: one generation in a clip. In the UI they are "2 · main", "2b", "2c", "2d"; the letters are display labels, and ids stay stable.
- **Main video**: the clip's own generation. It is the box as it is today.
- **Layer**: a video other than the main one. The word appears only in code and data. The UI says "video" because audio clips already have a *layer* setting (music, soundscape, shot).
- **Stack**: a clip with more than one video.
- **Closing video**: the video on screen at the clip's last frame.

## Model A or Model B

| | Model A: full-width video lanes | Model B: videos stacked inside a clip |
|---|---|---|
| Clock | One lane must still own it, so a main lane exists anyway | The main track owns it, as today |
| "The clip before" (Continue, memory, bridges, guides meeting neighbours, carried audio) | Ambiguous on every lane. About 205 Python lines in 31 files and 83 JS lines in 19 files assume position − 1 | Unchanged. Layers are not in the main sequence |
| Marker row | Repeats per lane: 74 px, or 146 px with Shot tiles, for each lane (figure 5) | Unchanged. Layer markers appear only inside the selected clip (figures 3 and 4) |
| Users who don't use it | See lane headers and empty lanes | See nothing new |
| Overlay spanning two main clips | Possible | Not possible. Nobody has asked for it, and it would break matching camera moves anyway (decision 1) |
| Storage | Segments by lane and position | Layers by id beside segments, following the bridge precedent |

![Model A for comparison](2026-11-12-video-layers/fig-modelA.png)

## Data

Clip 2 of the shot 02 example, with the switch at frame 27:

```json
{
  "id": "b2", "frames": 90, "cut": true, "seed": 5101,
  "prompt": "Slow push-in on the lamplighter at the first lamp ...",
  "first": "image3", "last": "",
  "layers": [
    {"id": "b2v1", "seed": 5101, "prompt": "Slow push-in on the lamplighter at the first lamp, now lit ...",
     "first": "image4", "last": "", "previews": [], "memory": "off", "memories": [], "dialogue": "cues"}
  ],
  "switch": {"cuts": [{"at": 27, "to": "b2v1"}], "fade": 6, "sound": "screen",
             "align": {"b2v1": {"x": 0, "y": 0, "scale": 1}}}
}
```

Rules:

- `layers` has up to three entries, so a clip has at most four videos. A layer carries only `id`, `seed`, `prompt`, `first`, `last`, `previews`, `memory`, `memories` and `dialogue`. It has no length, join, plate changes, story schedule, source or cast, because it takes all of those from its clip.
- Layer ids are unique across all box ids and layer ids, so `newId` must check both.
- `switch` is required when `layers` is not empty, and every layer must appear in at least one cut.
  - `cuts` is ordered by `at`. Each cut switches to a video other than the one on screen.
  - Each `at` must leave room for its fade: `at − ⌊fade/2⌋ ≥ 1` and `at + ⌈fade/2⌉ ≤ played frames`. Cuts must be at least `fade` frames apart.
- `fade` is 0 to 12 frames, centred on the swap, and 0 is a hard cut. During a fade, the incoming video's weight at frame `f` is `clamp((f − (at − ⌊fade/2⌋)) / fade, 0, 1)`. For fade 6 at frame 27, frame 24 is all outgoing, 27 is a 50 % mix and 30 is all incoming. This matches `join_pair.py` (`on = swap − 3`, `off = swap + 3`) and the shot 02 frame strips.
- `sound` is `"screen"` (the sound of the video on screen) or one video's id (the box id for the main video).
- `align` is an optional constant shift (x, y in pixels) and zoom (scale) per video, applied to the whole video. It is identity when absent.
- `layers` and `switch` are written only when a clip has layers, and `requires` gains `video-layers-1` only then. A timeline without layers serializes byte for byte as before.

### Rules that follow from the data

- **The clock.** A layer's length is its clip's played length: the main video's `played_frames`. Resizing the clip resizes its layers. A layer always starts fresh, so it generates `generated_frames(played, fresh=True)` frames (the next 17k + 5) and drops the rest, as Exact length does today.
- **A layer is planned as a Cut** with its own First frame, whatever the main video's join is. The main video keeps its join (Cut, New scene or Continue), unchanged.
- **The clip after a stack** must start with a Cut or New scene in the first slice. No bridge may touch a stacked clip, either before or after it.

### How a layer is planned: the layer view

Every planning function takes `(timeline, index)`. A layer is planned by calling the existing functions on a **layer view**: a copy of the Timeline in which `boxes[index]` is replaced by a `rules.Box` with these fields.

| Field | Value |
|---|---|
| `id` | The clip's id |
| `frames` | The clip's played frames |
| `cut` | `True` |
| `prompt`, `seed`, `first`, `last`, `previews`, `memory`, `memories` | The layer's own |
| `plate_changes`, `new_scene` | The clip's |

The view also sets `exact[index] = True` and `manual_dialogue[index]` from the layer's `dialogue`. `story[index]` keeps the schedule and cast but drops `source`, so the stage-schedule length check in `plan_box` does not fire.

Because the view keeps the clip's id and start, a layer inherits all of these without new code:

- `box_start`
- `audio_box_spans`
- `video_window`
- `active_audio_clips`
- `box_windows.by_box`, which is keyed by box id
- timed text
- `dialogue.box_events`

Bridges use the same stand-in pattern (`bridges.plan`, `bridges.py:178`).

## Storage, rendering and output

- **Renders** go to `manifest.layers`, keyed by layer id, with stem `layer@<id>`, following `manifest.bridges` and `bridge@<id>` (`bridges.stem`, `bridges.py:24`). They never go into `segments`: `store.align` (`store.py:177`) moves any segment whose box id is not a main box to the trailing tail.
- **Run target**: `render_layer: <layer id>`, parallel to `render_bridge` (`timeline.py:371`). A run renders one box, one bridge or one layer.
- **Order**: every layer renders right after its clip's main video and before bridges and replacements. "Render N remaining" counts every video.
- **Stack composite**: `stack@<clip id>.mp4` plus a waveform sidecar, recorded in `manifest.stacks` with a fingerprint over the videos' stems, the switch and the alignment.
  - The picture decodes each video's played frames, applies its alignment, blends by the fade weights and encodes in the main video's codec at `FULL_VIDEO_CRF` (16).
  - The sound uses `media.assemble_audio` (`media.py:129`) as it is. It is given two parts: the outgoing video up to the swap, then the incoming video with the frames before the swap treated as its carried frames. `assemble_audio` already fades a part in over the 0.1 s before its start from that part's own audio, which gives a sound switch ending on the swap.
- **Full video and "so far"**: the stack takes the main segment's place as a virtual segment (`audio_parts`, `rebuild_full_video`, `video_so_far`). `store.full_video_fingerprint` includes stacks.
  - "So far" plays the main video alone until the layers have rendered.
  - With some layers rendered, a cut to an unrendered video is skipped and the status says which video is missing.
  - The finished full video needs every video rendered.

## Timeline UI

The mockups reproduce the editor's geometry from `web/h3c_timeline_editor.mjs`:

- Marker band: 74 px, with the First tile on a clip's left half and the Last tile on its right half.
- Ruler: 16 px.
- Track: 54 px.

The frames come from the shot 02 strips. Figures 1 to 4 use the same four clips (96, 90, 107 and 73 frames, 366 frames or 15.25 s in total), and clip 2 holds the stack.

**One video in a shot.** This is the Timeline as it is today, and it does not change.

![One video per clip](2026-11-12-video-layers/fig-one.png)

**Two videos, clip not selected.** The clip shows a badge (▤ 2) and one stripe per video, drawn brighter where that video is on screen. The stripes are 5 px with a 1 px gap, thicker than first drawn, so they read at clip size; four of them still clear the clip's label (approval change 4). The main video's Last tile says *under 2b* because 2b closes the shot. Nothing else changes.

![Two videos, collapsed](2026-11-12-video-layers/fig-twoCollapsed.png)

**Two videos, clip selected.** One row per video opens under the track, inside the clip's own time.

- The main video's row shows only its on-screen bar, because its tiles stay in the marker row.
- Each layer row holds that video's First and Last tiles at its edges.
- A swap handle with a chip (frame and fade) connects the outgoing bar to the incoming one. It snaps to beats like clip edges (`nearestBeat`).
- "+ Video" adds a layer that copies the clip's prompt and seed.

![Two videos, expanded](2026-11-12-video-layers/fig-two.png)

**Four videos, clip selected.** The on-screen bars form a staircase. A Shot guide on a layer is a green tick on that layer's bar. Only this clip grows taller.

![Four videos, expanded](2026-11-12-video-layers/fig-four.png)

**The clip panel.** A video picker above the tabs: Prompt, Shots and Takes edit the picked video. Settings holds the videos list and the switch.

![Clip panel](2026-11-12-video-layers/fig-panel.png)

### Where the markers go

| Videos in the shot | Main video's First and Last | Other videos' First and Last | Shot markers |
|---|---|---|---|
| 1 | Marker row, left and right halves of the clip (today) | None | Marker row Shot tiles (today) |
| 2 | Marker row, unchanged. Last says *under 2b* when 2b closes the shot | 2b's row, at its left and right edges, while the clip is selected | Main: marker row. 2b: a tick on 2b's bar, with the tile in the Shots tab under the video picker |
| 4 | Marker row, unchanged. Last says *under* the closing video | One row each for 2b, 2c and 2d, at their edges | Main: marker row. Each layer: ticks on its own bar |

The status line becomes "4 clips · on screen 15.3 s · renders 19.0 s" when any clip has layers, and stays "4 clips · 15.3 s" otherwise. "Renders" sums the played length of every video. Both use the editor's one-decimal `model.seconds`, so 90 frames reads 3.8 s.

## The 23 caveats

Each answer was checked at `c36afbb`.

### Clock and identity

1. **Layers must not advance the clock.** They live inside `box.layers`, so every sum over `timeline.boxes` skips them unchanged. That covers `box_start` (`timeline.py:411`), `audio_box_spans` (415), `video_window` (424) and frame-to-movie time in Python, and `totalFrames` (`h3c_timeline_model.mjs:370`), `audioBoxSpans` (394) and `globalFrame` (425) in JS. Timed text, dialogue cues (`dialogue._covering`, `dialogue.py:218`) and beat snapping read the same clock. Only the status line and "Render N remaining" learn about layers.
2. **Identity.** *The handoff's premise is out of date:* saved segments are matched to boxes **by id**. `store.align` (`store.py:177`) renumbers segments by box order, and a bridge's `before` is a box id (`timeline._bridges`, `takes.bridge`).
   - Position still matters in `takes.box_fit` ("it was rendered as box N", `takes.py:167`), the `render_box` index, the status lists and the takes index.
   - The conclusion stands, with a stronger reason: a layer stored as a segment would become a "trailing" segment.
   - Layers get their own list, stem, take target (`("layer", id)`) and run target, as described above.
3. **Backward compatibility.** `layers`, `switch` and `requires: video-layers-1` are written only when a clip has layers. *Gap the handoff missed:* only Python refuses an unknown `requires` (`timeline.parse`). The JS editor keeps unknown `requires` entries (`requiredFeatures`), but `parseState` (`h3c_timeline_model.mjs:128`) copies only known box fields. An editor at v0.22.0 or earlier therefore drops `layers` the next time it saves. This can't be fixed for editors already installed. Approved as its own change that ships before VL1 (approval change 2): an editor that meets an unknown `requires` entry opens the timeline read-only and says why.

### Rules that mean "the clip before"

4. **Continuing after a stack.** In the first slice, only Cut or New scene may follow a stack, and no bridge may touch a stacked clip.
   - Adding a video to a clip whose next clip continues asks first: "Clip 3 continues from clip 2. With several videos in clip 2, clip 3 must start with a Cut. Change it?"
   - Python refuses a Continue after a stack with the same sentence.
   - Later, Continue carries the closing video's last frames.
5. **Layers start fresh.** Always in the first slice: each layer is planned as a Cut with its own First frame. Layers that continue come later, if ever (see decision 1).
6. **Visual memory.** "The previous video" after a stack is the **closing video**.
   - `memory_sources` (`timeline.py:553`) adds "the moment before this cut" from `played − 5` of index − 1, which reads the video on screen at that frame.
   - `replays_previous` (587) replays the closing video's whole latents.
   - A remembered moment in a stacked clip, from `memories`, `scene_sources` (595) or Cast, reads the video on screen at that frame. `visual_memory.records` loads that video's own latents.
   - The test production needs nothing more. Its shots `17-eyes-at-the-glass` and `19-sting` remember frame 100 of `09-hush-rises`, and `10-swing` remembers frame 40. With the swap at frame 45 (fade 42 to 48; the plan's first guess was 66), those frames show the second and the first painting, as intended.
   - In the second slice, a memory item gains an optional `layer` so a picker can choose a video that isn't on screen at that moment.
   - A layer's own memory works as a Cut's does, from its own `memory` setting.
7. **Plates and guides.** A layer sees exactly the plates its clip sees: the layer view keeps the clip's `plate_changes`, and `effective_plates` (`timeline.py:616`) walks the main sequence. A layer's guides never propagate to neighbours. `frame_guides` (790) shares a First frame only with a continuing next clip, and the clip after a stack is a Cut. The main video's Last keeps its meaning for the main generation.

### Lengths and alignment

8. **The frame grid.** A layer has no length of its own. It plays its clip's played frames, generates the next fresh length on the grid (`generated_frames`, `timeline.py:852`) and drops the rest. Resizing the clip resizes its layers. A switch whose cuts no longer fit after a resize is clamped and marked in the panel.
9. **Camera drift.** `switch.align` holds a constant shift and zoom per video, and the first slice applies it in the composite with no UI. The third slice adds measurement around the swap (as `join_pair.py` does: measure, split between the two videos, about 4 % zoom) and a nudge control. A plain fade with identity alignment will show the bump the handoff measured: about 20 px and 1 % scale on 90-frame clips.

### Audio and lip sync

10. **Same audio windows.** Inherited through the layer view, with no second audio slot and no remapping.
11. **Dialogue and lip sync.**
    - By default, every video in a clip receives the clip's cues (`dialogue.box_events`, `dialogue.py:225`), so the mouths agree at the swap.
    - The per-video override is the existing Manual dialogue setting in that video's Prompt tab, which gives no cues (silent, or voice-over written in the prompt).
    - "Lock audio to boxes" is keyed by box id, so every video gets the same windows.
    - New warning: a cue that spans a swap while sound is "The video on screen" will switch voices mid-line, so the warning suggests choosing that video's sound for the shot.
12. **Full-video sound.** The default is "The video on screen", switching over 0.1 s with the existing `assemble_audio` fade. The other option is one video's sound for the whole shot. A recording marked *In the full video* replaces H3's sound as it does for every clip today.
13. **Carried audio.** Not applicable in the first slice, because the clip after a stack is a Cut. Later, it comes from the closing video.

### Output

14. **Full video and "so far".** `build_full_video` (`media.py:201`) only concatenates, so a stack is composited first into `stack@<id>.mp4` and joins the concatenation as a virtual segment (see Storage).
15. **Viewer.** It plays the stack by default, and clicking a layer row plays that video alone. Reusing the Takes **Switch** to compare videos at the same moment comes in the second slice.
16. **Status line.** It reads "on screen 15.3 s · renders 19.0 s" when any clip has layers, and is unchanged otherwise (`h3c_timeline_editor.mjs:1284`).
17. **Export.** Third slice: each video plus the switch plan in the `compositor-plan.json` shape (swap, fade, sound, alignment), so a compositor can add a directional blur or finer tracking.

### Rendering and bookkeeping

18. **Render order and status.**
    - Each layer renders right after its clip's main video, before bridges and replacements. Today's `execute` order is box, `next_box`, bridges, replacements, finish.
    - `next_box` (`timeline.py:1283`) gains a next-layer step.
    - `status_payload` (1293) keeps `done_indices` for main clips and adds `done_layers`.
    - The queue and durable resume use `render_layer`.
19. **Takes per layer.** Take target `("layer", id)`, judged by a `layer_fit`: files, seed recorded, and the layout key and settings of the layer view. There are no join checks, because nothing carries frames into or out of a layer. *Needed in the first slice:* today `takes._target` (`takes.py:82`) returns nothing for an entry without `index`, so a layer take would read "its files are missing" and **Delete unusable takes** would remove it.
20. **Everything that copies a timeline.**
    - **Duplicate** gives the copy's layers new ids and inserts the copy as a Cut.
    - **Delete** asks before deleting a clip with layers.
    - **Split** is disallowed on stacked clips.
    - **Move**, and adding a layer, ask before turning a following Continue into a Cut.
    - **Undo and redo**, "Start a new generation", previous generations, Fork as a copy and the story library all carry the timeline text, so they carry layers. The JS editor's `editedTimeline` merge and `parseState`/`serialize` must keep the fields.
    - These must learn about layers: `newId` (`h3c_timeline_model.mjs:113`), `regeneration._fingerprint` (`regeneration.py:63`, today segments, bridges and replacements) and the export sidecar preflight (`generations.py`, today `segments` only).
21. **Which tools see layers.**
    - First slice: First and Last pickers, and upload or drop on a layer's tiles.
    - Second slice: candidate generation and **Prepare all still prompts** for layers. This is later than the handoff suggests, because a layer's still prompt needs new instructions: the same moment, in a different state.
    - The Story writer, templates, bible schedules, Cast memory and the continuity check iterate the main clips and ignore layers. Layers inherit their clip's schedule and cast through the layer view. `applyPlan` only fills an empty timeline, and story prompt edits change fields in place, so layers survive both.
22. **Timeline API and MCP.** The v1 box schema already has `extra=True` (`timeline_api/contracts.py:150`), so `layers` validates today.
    - The additive change declares `layers` and `switch` in the box schema and adds `render_layer` to the line's `not` clause (192), so clients can't start renders.
    - Clients that don't send layers see no change, and the `requires` entry stops an older server from silently ignoring them.
    - Managed jobs (`timeline_api/planning.py`, units `box:`, `bridge:`, `replacement:`) refuse timelines with layers in the first slice, with a clear sentence. `layer:<id>` units come in the second slice.
    - There are no new MCP tools.

### Takes as layers

23. **A saved take becomes a video in its clip** ("Use as a video in this clip"): a new layer with the take's seed and the files moved into `layer@<id>` (the `move_take` precedent), with no render. This works for takes of Cut or New scene clips, which have the same layout as a fresh layer. Takes of Continue clips carried frames, so they can't become layers. Second slice.

## Corrections to the handoff

- Segments and bridges are matched by **box id**, not position. Takes, `render_box`, the status lists and the takes index still use position. The recommended separation is right, and storing layers as segments would be worse than the handoff says (caveat 2).
- An older Studio doesn't always refuse a timeline it can't read. Python does, but the JS editor at v0.22.0 or earlier drops `layers` on save (caveat 3).
- "The lit lamp from frame 27": with a 6-frame fade centred on frame 27, frame 27 is a 50 % mix and the lamp is fully lit from frame 30. The evidence strips and `join_pair.py` agree.
- The external API already accepts extra box fields, so the schema change is declarative. The risk is an older *server* ignoring layers, which `requires` prevents.

## Decisions, each with a recommendation

1. **Model A or Model B.** **Model B.** A layer always spans its whole clip and never starts later or ends earlier. The switch plan already decides when a video is seen. Matching camera moves need both generations to start together: the pairs share seed and camera sentence (`build_v3.py`), and even then they drift about 20 px by frame 27. A later start would also need its own audio offset and frame grid inside the clip.
2. **Where the markers live.** The main video's First, Last and Shot markers stay in the marker row, unchanged. When another video closes the shot, the Last caption says *under 2b*. Each other video's First and Last sit at the edges of its row, shown while the clip is selected. Its Shot guides are ticks on its bar, with the tiles in the Shots tab under the video picker. See figures 1 to 4 and the table above.
3. **What follows a stack.** In the first slice, the clip after a stack starts with a Cut or New scene, and no bridge touches a stacked clip. "The previous video" is the closing video. A remembered moment reads the video on screen at that frame, and the second slice adds an explicit video choice to memory items. Continue from the closing video comes in the third slice.
4. **Dialogue and lip sync.** By default every video in the clip speaks the clip's cues. The override is Manual dialogue per video. A cue that crosses a swap while the sound follows the screen gets a warning.
5. **Full-video sound.** The default is the video on screen, with the existing 0.1 s audio cross-fade ending at the swap. The option is one video's sound for the whole shot. *In the full video* recordings override both, as today.
6. **Alignment and blur.** The Studio does the centred fade (0 to 12 frames) and a constant shift and zoom per video. The data and the composite come in the first slice; measurement and a nudge control come in the third. Directional blur, tracking and per-frame warps stay with an external compositor, fed by the third slice's export.
7. **Takes as layers.** Yes, in the second slice, for takes of Cut or New scene clips.

## First slice: stacks render and play

**In:**

- **Data:** `layers` (up to three) and `switch` (cuts, fade, sound, alignment applied with no UI), plus `requires: video-layers-1`, in both Python and JS.
- **Rendering:** the layer view, `render_layer`, "Render N remaining" and the queue, `next_box`, `status_payload.done_layers`, `manifest.layers`, and layer take identity (`_target`, `layer_fit`).
- **Output:** the stack composite for the full video, "so far" and the Viewer.
- **Rules:** Cut or New scene after a stack, no bridges next to a stack, and the on-screen memory rule.
- **Copy operations:** caveat 20.
- **UI:** badge and stripes, the expanded rows with edge tiles, swap handles snapping to beats, the fade and sound controls, the video picker (Prompt and Shots), First and Last pickers and drop for layers, and the status line.
- **API:** the declared fields, the `not` clause, and managed jobs refusing layers.

**Out:**

- Explicit memory sources per video.
- The Takes tab and Viewer Switch for layers.
- Takes as layers.
- Candidate generation and Prepare all still prompts for layers.
- Managed-job `layer:` units.
- Measured alignment and the nudge UI.
- Directional blur.
- Export.
- Continue after a stack, and layers that continue.
- Story writer support.
- Model A.

**Acceptance check.** One automated test, with no GPU work. It rebuilds the test production's shot 02 as one 90-frame Cut clip whose main video is `02a.mp4`, with `02b.mp4` as its second video (swap at frame 27, fade 6, sound "The video on screen"). The two renders are seeded into the manifest as the main segment and the layer render. The test uses downscaled copies of both, committed as fixtures in this repository, and never reads the production folder (approval change 1). The test passes when all of these hold:

- The rebuilt full video is exactly 90 frames at 24 fps, with 3.75 s of sound.
- Frames 0 to 24 match `02a` and frames 30 to 89 match `02b` at the same frame numbers, so the lit lamp holds with no jump back.
- Frames 25 to 29 match the linear mix with `02b` weight (f − 24) / 6.
- "Match" means at least 38 dB PSNR on every frame, against the expected picture computed from the decoded sources.
- The status line reads "1 clip · on screen 3.8 s · renders 7.5 s".
- A timeline without layers serializes byte for byte as before, and the existing Python and JS suites pass.

The EffectCraft join in the evidence folder adds offset, zoom and blur, so it can't be matched frame for frame. The test compares against the source clips instead.

## Later slices

- **Second slice:**
  - memory items with an explicit video
  - the Takes tab and Viewer Switch per video
  - takes as layers
  - candidate generation and Prepare all still prompts for layers
  - managed-job `layer:<id>` units
- **Third slice:**
  - measured alignment around the swap and a nudge control
  - optional directional blur
  - export of every video plus the switch plan
  - Continue after a stack, from the closing video

## Risks

- **Older editors.** v0.22.0 or earlier silently drop layers on save (caveat 3). The read-only guard for unknown features protects only versions released after it, so it ships before VL1 (approval change 2), and the installed and development copies are updated together.
- **Full-video speed.** A stack is re-encoded once at CRF 16. If its encoding signature differs from the segments', `build_full_video` can no longer copy packets, so the whole full video is re-encoded. The fix is to encode stacks with the segments' settings, and to measure this in the first slice.
- **GPU cost.** Every video renders its clip's full length, even the parts that are never on screen.
- **Visible bump at the swap.** Until the third slice measures alignment, the cut shows the measured camera drift.
- **Sound switching mid-line.** A 0.1 s audio switch inside a word is audible, which the warning in caveat 11 covers.
