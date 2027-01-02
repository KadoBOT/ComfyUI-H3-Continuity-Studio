# Audio lanes

Place music, ambience and voice on **audio lanes** above the clips. H3 hears the part of each lane that covers a clip as a native audio reference, and you can optionally have the final video play your original recording instead of H3's generated audio.

!!! tip "Per-clip Mute, Duck, and AI audio patches"
    To silence (`Mute`), adjust volume (`Duck volume`, `-60` to `+12 dB`, instant on CPU with 20 ms cosine ramps and zero video re-encode), or regenerate sound with AI (`Regenerate audio (AI)` — Arm D with frozen video) over a specific `[In, Out]` range inside a rendered clip, see [Audio-only range patches](../build/video-editing.md#audio-only-range-patches).

## Add audio

In the Studio's Timeline, press **+ Audio** or drop an audio file on the AUDIO lane. Long files keep their original duration; the initial window fits the video when clips already exist.

[![An audio lane with a waveform, and its settings](../assets/screens/audio-text-lanes.png)](../assets/screens/audio-text-lanes.png)

[![Audio settings](../assets/screens/audio-settings.png){ align=right width=300 }](../assets/screens/audio-settings.png)

- **Move** the clip to align it; **trim** either edge; **Fit to video** snaps it to the video. Playback speed never changes.
- **Shift-drag** selects a different source window without moving the clip.
- **Mix directly on the timeline:** Drag the horizontal **volume bar** vertically to adjust per-clip gain (`-60` to `+24 dB`), drag the top-left or top-right **fade handles** inward to add linear fade-in/fade-out ramps (clamped so `fade_in_sec + fade_out_sec` never exceeds the active clip duration), and click **M** (Mute), **S** (Solo), or **+◆** (Add volume keyframe at playhead) on any lane header in either the Compact or Expanded Timeline. Click the **padlock** toggle beside **M** and **S** (or press ++alt+l++) to [lock the audio lane](../build/timeline.md#locking-video-audio-and-text-lanes) against timing, mix, keyframe, file, or delete edits while keeping selection, playback, and **M**/**S** auditioning available. Every handle and button is keyboard-accessible and records a single undo step.
- The clip shows the file's waveform and a live gain/fade envelope overlay. It is decoded in the browser once per file and session; until then the coarse saved outline shows.
- Select an audio lane, then use **Detect beats · @audio1** (or the selected lane's slot) in its **Audio settings** in the right-hand inspector. It analyses only that lane's file and draws beat ticks under its waveform. **Snap to beats**, beside it, lets a video clip's right edge land on the nearest detected beat within a few pixels; hold **Shift** to drag freely. A clip without [Exact length](../build/exact-lengths.md) still keeps a length on H3's frame grid, so it lands on the grid length nearest the beat. Beats are kept for the session only; detect another lane explicitly if you want its beats too, and detect again after reloading.
- The Audio Inspector settings give exact **Video start (s)**, **Source in (s)** and **Length (s)**, synchronized **Gain (dB)**, **Fade in (s)**, **Fade out (s)**, **Mute**, and **Solo** controls, **+ Add keyframe** / **Clear N kf** volume automation actions (with an inline `Alt/Option-click curve` hint), and an audition player.
- Choose **Music**, **Overall soundscape** or **Shot audio / voice**, then describe the sound for the Story writer.

Studio's **Story** writer reads each lane's description directly when writing H3's matching audio sections and keeps the reference binding.

### Volume keyframe automation

You can automate per-clip volume over time (`-60` to `+24 dB`, up to **256 keyframes** per audio clip) using mouse, keyboard, or touch without leaving the Timeline:

- **Audio Inspector (`+ Add keyframe` / `Clear N kf`):** Select an audio clip to open its settings in the right-hand inspector and click **+ Add keyframe** in the mix row to drop a volume keyframe at the current playhead. When a clip has one or more keyframes, **Clear N kf** appears beside it to remove all keyframes and return to the flat base **Gain (dB)** bar.
- **Timeline lane headers (`+◆`):** Both the Compact Timeline and [Expanded Timeline](../build/expanded-timeline.md) audio lane headers include a **+◆** button alongside **M** (Mute) and **S** (Solo). Clicking **+◆** inserts a keyframe at the playhead on that lane and briefly highlights the new keyframe node on the curve.
- **Shortcut entry points:**
  - **Pointer shortcut:** Hold ++alt++ (or ++option++ on macOS) and click anywhere along an audio clip's volume bar or curve to insert a keyframe at that point.
  - **Shortcuts & Commands modal:** Open the Shortcuts modal (++question++) and run **Add volume keyframe at playhead** under **Editing & Patches**. It targets the selected audio clip (or the first audio clip if none is selected) and respects the active Compact or Expanded Timeline context.
- **Clip-local automation:** Keyframe timestamps are stored relative to each clip's active span (`[0, duration]`). If the playhead sits before or after the clip, the inserted keyframe clamps cleanly to the clip's start (`0 s`) or end (`duration`). When [Lock audio to boxes](#lock-audio-to-boxes) is enabled, the local span follows the clip's resolved box windows; in Expanded Timeline, base playhead frames are mapped through any inserted bridges before computing clip-local time. Each newly inserted keyframe samples the curve's current evaluated gain at that timestamp (or the clip's base `gain_db` when no keyframes exist yet) so adding a point never causes a sudden level jump.
- **Editing, undo, and guards:** Drag keyframe dots (or focus a dot and nudge it with arrow keys) to shape the piecewise-linear gain curve; every add, drag, nudge, or clear records a single undo step. Playhead keyframe buttons and the shortcut command disable automatically on read-only timelines, while unapplied prompt drafts block timeline edits, or once a clip reaches the 256-keyframe cap.

## How H3 hears it

Connect an **audio VAE** to the Timeline. Each covered clip receives the matching audio window as a native reference, and continuing clips include the replayed audio context so the reference follows the generated clip clock. Uncovered parts of a clip are silent in that reference; audio outside its placed interval is excluded. A short source is padded, never stretched or looped.

Wired node audio inputs use `@audio1`–`@audio3`. Uploaded Timeline audio lanes allocate automatically from `@audio4` up (sharing the `@audio4+` pool with [character voice clips](../story/cast.md#voice-clips)) so they never collide with connected node inputs. Up to **three active audio references** can feed any single clip, shared across connected audio references, uploaded audio lanes, voice clips, and cached audio references. A Load Audio file can be placed directly; for computed audio, upload its source file to create a draggable lane.

Placement, trim, waveform and descriptions persist with the Timeline. Uploaded files remain in `input/h3_audio`.

!!! note "Moving audio re-renders"
    Moving or trimming a clip that H3 hears makes the clips it covers need a render again.

## In the full video

H3 *generates* from the reference and prompt. To hear the uploaded file itself in the final video, tick **In the full video** in the clip's settings. It is off by default, and a clip from a connected Load Audio node needs its file uploaded first.

With at least one clip ticked, the full video plays **only** the ticked clips:

- each plays the source window its lane shows, from its video start, at original speed;
- overlapping clips add up with each clip's `gain_db`, clip-local `volume_keyframes` automation curve, linear fade-in/fade-out ramps, and lane Mute/Solo rules applied before global export bus mixing and soft-knee clip protection (when any lane is soloed, non-soloed lanes are silenced while individual Mute flags are still respected);
- the video is silent where no ticked audible clip plays, except over an [inserted bridge](../continuity/joins-and-bridges.md#only-the-full-video-gets-longer), which plays its own audio; a clip past the last frame is cut there;
- the sample rate is the first ticked clip's (in slot order) and the audio is stereo if any ticked clip is;
- live preview playback (`SequencePlayer`) applies the same per-clip gain, volume keyframes, fades, and Mute/Solo rules through Web Audio `GainNode` chains (falling back automatically to `<audio>` volume attenuation if Web Audio is unavailable), and isolated audio stems respect the same mix. Where a bridge's audio meets a ticked clip, 3 ms on each side are smoothed so the join doesn't click.

Browser **Full video** playback updates immediately when a ticked clip changes—with nothing re-rendered—and the Full video view names the clips it plays. Ticking never puts a rendered clip out of date, and changing a ticked clip invalidates any previously exported MP4 without auto-rebuilding in the background; click **Export master** or **Export video** when you want a refreshed downloadable MP4 (see [Full video and projects](../output/full-video-and-projects.md#the-full-video)). If a ticked clip's file is missing, Studio names the file and skips exporting until it is restored. Clip and bridge takes keep H3's audio, and unticking every clip brings H3's audio back. When generated clip audio is exported, same-scene cuts receive default-on scene-scoped room-tone matching and boundary cross-bedding (with `new_scene` boundaries isolated); see [Room-Tone Matching](../output/delivery-and-nle-export.md#room-tone-matching). An [inserted bridge](../continuity/joins-and-bridges.md#only-the-full-video-gets-longer) (`Continuation Insert` or `First-to-Last Insert`) pushes a ticked clip: the recording stops where the bridge plays and goes on after it from where it stopped, so every clip keeps the part of the recording it has on the Timeline, and none of it is cut off the end. To keep the recording running under the bridge instead, turn on [Plays through bridges](#plays-through-bridges). **In-Place Replace (0s)** [Join Bridges](../continuity/joins-and-bridges.md#replacement-bridges) add no time, so a ticked clip plays at its exact place across them.

## Plays through bridges

An [inserted bridge](../continuity/joins-and-bridges.md#only-the-full-video-gets-longer) (`Continuation Insert` or `First-to-Last Insert`) adds time to the full video that the Timeline doesn't have. Each lane's Audio settings choose what the recording does with that time:

- **Off** (the default): the recording stops for the bridge and goes on after it from where it stopped. Every clip keeps the part of the recording it has on the Timeline, and a ticked clip leaves the bridge to its own audio. Music or words that run across the cut are interrupted for the bridge's length.
- **On**: the recording keeps running while the bridge plays. In the full video a ticked clip plays unbroken, the bridge's own audio stays out, and the recording is read further than its lane shows, by the length of the bridges inside it. A 12 s lane with two half-second bridges inside it plays 13 s of the recording. If the file ends first, the rest is silent and the settings say by how much.

Turning it on moves what the clips hear. Each clip after a bridge hears the recording later by the bridge time before it, counted from where the recording starts, so beats, dialogue cues and audio-synced timed text after the bridge move with it. Clips that H3 generates from the recording are marked outdated until you generate them again in step with it; a clip before the first bridge is untouched. The bridge itself is generated from its prompt and the frames around it, not from the recording, so its picture doesn't follow the music.

Set it on every lane that should run on. A song you play in the full video and a second lane of the same song that H3 listens to are two lanes: tick both, or the picture keeps following the old timing. The setting does nothing without an inserted bridge inside the recording, and **In-Place Replace (0s)** [Join Bridges](../continuity/joins-and-bridges.md#replacement-bridges) never need it. It works with **Lock audio to boxes** on or off. A [partial video](../output/full-video-and-projects.md) has no bridges, so a recording that plays through them skips each bridge's stretch there.

Saved workflows and checkpoints keep the setting. Older versions stop with a request to update rather than play the recording with the old timing.

## Lock audio to boxes

Turn on **Lock audio to boxes** in a lane's Audio settings to keep each existing box's current source range through later Timeline edits. It is off by default, independently for each lane. One recording supplies every segment; no audio files are cut and playback speed stays unchanged.

- The waveform separates at box boundaries. Selecting a segment auditions only its visible source range; outlined gaps contribute silence from that lane.
- Extending a box adds silence after its assigned range. Shortening hides its tail; extending again restores the hidden audio before adding silence. Other boxes retain their source ranges.
- Inserted, appended and duplicated boxes have no assigned audio. Moving a box carries its range; deleting removes its placement. Splitting divides the range, with the hidden tail belonging to the second half.
- Dialogue, audio-synced timed text and detected beats follow the assigned source ranges. Their words and original source timestamps do not change. Existing dialogue and lettering review checks still apply.
- If the audio mapping has gaps or reordered ranges, unlock audio before turning off text synchronization: one independent text clock cannot preserve those placements. A single continuous range can detach normally.
- Unlock before moving, trimming, fitting, slipping or replacing the recording. Descriptions and **In the full video** remain editable. Disabling a reference preserves its bindings.
- Unlocking restores the original continuous placement while keeping box edits. If playback would change, confirm before applying it. **Undo** restores the bindings and hidden tails; locking again captures fresh ranges.

Enabling does not change the audio you hear. Add boxes first. An inserted bridge is heard the same with the setting on or off: the lane is silent over it and the bridge plays its own audio, unless the lane [plays through bridges](#plays-through-bridges). If locking would still change how a selected soundtrack plays around an inserted bridge, the setting identifies that bridge and stays off until you resolve it. Existing sequence-clock lock restrictions still apply.

Silence is specific to this lane: other lanes keep playing. **In the full video** continues to choose whether the original recording plays; locking does not turn it on. An empty native reference does not guarantee that H3 generates silence. Source windows stay synchronized, but continuation, memory or changed replay can still make later takes outdated.

Saved workflows and checkpoints retain the bindings. Older readers stop with a request to update rather than silently play a continuous recording.

## Locked to the sequence clock

An uploaded clip's settings also have **Locked to the sequence clock**. A locked recording keeps its place in the full video and plays without a break: no bridge may add time across a cut inside it, so those cuts stay cuts, and the Timeline names any bridge or setting that would interrupt it. Lock a recording that must not stop for a bridge and must keep its timing, such as a line spoken across a cut. A song that may simply run on under a bridge can use [Plays through bridges](#plays-through-bridges) instead. See [Dialogue cues](dialogue.md#lock-a-recording). This per-clip sequence-clock lock (`audio_clips[].locked`) is separate from the lane-header **padlock** ([persistent lane lock](../build/timeline.md#locking-video-audio-and-text-lanes), `tracks[].locked`), which protects the lane against accidental edits while keeping Mute/Solo auditioning enabled.
