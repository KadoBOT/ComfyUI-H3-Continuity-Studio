# Editing clips, patches, and audio

Once a clip is rendered, you do not have to re-render the whole clip—or rebuild every continuing clip after it—to fix a short mistake, adjust timing, quiet a stray sound, or comp the best moments from multiple takes.

Studio provides non-destructive trimming, splitting, branching, freezing, retiming, take comping, and surgical `[In, Out]` visual, audio, and keyframe patches directly on the Timeline. Projects that use these edits record the `clip-edits-1` feature flag so older versions open them read-only rather than dropping edits on save.

!!! tip "Editing existing or external videos"
    Every non-destructive edit, `[In, Out]` AI patch, audio patch, and bridge tool on this page also works on external AI clips and real camera footage—see [Importing external videos](import-videos.md).

## Timeline transport, scrubber, and shortcuts

A persistent SVG transport and editing bar sits inside the Timeline dock at the bottom of the Studio. Playback, range marking, and editing tools stay visible even when you switch the centre pane between **Viewer**, **Storyboard**, **Story**, **Cast**, and **References**.

[![Timeline dock showing the SVG transport bar, 24 fps ruler, video clips, and the collapsible Edits on Clip 2 tray](../assets/screens/video-editing-transport-tray.png)](../assets/screens/video-editing-transport-tray.png)

- **Playhead scrubber:** The `24px` ruler carries a draggable playhead handle whose line spans the ruler, video clips (including expanded lanes), and audio lanes. Click or drag anywhere on the ruler to scrub frame by frame.
- **Timecode readout:** Displays the playhead position on the 24 fps Timeline clock (`MM:SS.ff · fN`). Click the readout button (or press ++shift+t++) to open inline timecode jump—see [Jumping to a timecode or frame](#jumping-to-a-timecode-or-frame).
- **Transport and range tools:** Rewind, Previous frame, Play/Pause, Next frame, Fast forward, Mark In, Mark Out, the active `[In, Out]` badge (with a one-click `×` clear button), and Loop marked range.
- **Editing actions:** **Split clip**, **Branch clip**, **Freeze frame**, **Edit range** (Visual AI), **Audio**, and **Fix frame**.

### Jumping to a timecode or frame

Click or focus and activate the **timecode readout button** (`MM:SS.ff · fN`) in the Timeline transport bar—or press ++shift+t++—to switch the readout into an inline jump field prefilled with the current playhead position. The button tooltip updates to match your active shortcut mode.

Press ++enter++ to seek to the entered position (values outside the Timeline are clamped to the first or last frame), or press ++esc++ (or click away) to cancel and return to the readout.

| Format | Examples | How Studio interprets it (at 24 fps) |
| --- | --- | --- |
| **Dot-frame timecode** (`MM:SS.FF`, `HH:MM:SS.FF`) | `01:02.03`, `00:02.12`, `01:02:03.04` | Matches the readout format. Digits after `.` are **frames** (`00`–`23`), not fractional seconds—`01:02.03` jumps to 1 min 2 s + 3 frames. |
| **Colon timecode** (`MM:SS:FF`, `HH:MM:SS:FF`, `MM:SS`) | `01:02:03`, `00:02:12`, `01:02` | Colon-separated equivalent—`01:02:03` matches `01:02.03` (1 min 2 s + 3 frames), and `01:02` jumps to 1 min 2 s (`00` frames). |
| **Bare seconds** (`SS.ms`, `.ms`, `SSs`) | `2.5`, `.5`, `62s`, `62.03` | A decimal **without** colons (or any number ending in `s`) is parsed as **seconds**, not frames, and rounded to the nearest frame. Compare `01:02.03` (1 min 2 s + **3 frames**) with `62.03` or `62.03s` (62.03 **seconds**). |
| **Raw frame index** (`fN`, `Nf`, `N`) | `f120`, `120f`, `120` | Jumps directly to that 0-based Timeline frame. |
| **Relative offset** (`+` / `-`) | `+17`, `-24`, `+f17`, `+2s`, `-1.5s` | Steps forward or backward from the current playhead in frames or seconds. |

**When a value fails validation:** If an entry cannot be parsed or a field is out of range (for example, seconds `>= 60`, minutes `>= 60` in `HH:MM:SS`, or a frame count `>= 24` at 24 fps such as `00:01.24`), pressing ++enter++ leaves the playhead unchanged, keeps the jump field open and focused with an invalid border, shows the inline hint **`Use MM:SS.FF, f120, or +17`**, and announces the error for assistive technology. Edit the value directly—typing clears the error immediately—and press ++enter++ again, or press ++esc++ (or click outside the field) to cancel and return focus to the timecode readout.

### Keyboard shortcuts and mouse gestures

Plain-key shortcuts stay active across Studio whenever focus is outside text inputs, textareas, selects, and dialogs. Press ++?++ or ++ctrl+slash++ to open the **Keyboard Shortcuts & Command Palette** modal, where you can:

- **Switch NLE keymap presets:** Choose **H3 Default**, **DaVinci Resolve**, **Premiere Pro**, or **Final Cut Pro** from the **Keymap preset** selector. Presets update live key dispatch, keycap badges, and button tooltips across Studio immediately.
- **Remap any action inline:** Switch between the **Studio** and **Take Compare** scope tabs, click any keycap button, and press a new key or modifier combination. Press ++esc++ to cancel capture without closing the dialog, or ++backspace++ to unbind an action. Customized rows show a per-row **Reset** button, and **Reset to preset** restores all bindings to the active preset. (`Esc` and `Ctrl+/` remain reserved so dialogs and the shortcut modal are always reachable.)
- **Resolve conflicts safely:** Binding a key already used in the same scope shows an inline conflict banner with **Swap**, **Reassign**, and **Cancel** options. **Studio** and **Take Compare** scopes are isolated so each workspace can reuse keys without conflicting.
- **Adjust character shortcut mode:** Choose **Single key**, **Require Alt+Shift**, or **Off** (WCAG 2.2 SC 2.1.4). All four NLE presets and custom single-character bindings honor the active shortcut mode.
- **Back up or share keymaps:** Use **Export JSON** and **Import JSON** in the modal header to save or load your preset, shortcut mode, and custom overrides.

The table below lists the **H3 Default** keymap:

| Shortcut or gesture | Action |
| --- | --- |
| ++space++ | Play or pause the Stage video (works across tabs outside text fields). |
| ++j++ / ++k++ / ++l++ | Shuttle reverse / pause / forward (`1×`, `2×`). |
| ++arrow-left++ / ++arrow-right++ | Step `−1` or `+1` frame (`±1/24 s`, pausing playback). |
| ++shift+arrow-left++ / ++shift+arrow-right++ | Step `−17` or `+17` frames (one H3 latent-grid stride). |
| ++shift+t++ | Open inline jump on the transport timecode readout (`MM:SS.FF`, `MM:SS:FF`, seconds, `fN`, or `±` offsets). |
| ++i++ / ++o++ | Set the **In** or **Out** point at the current playhead. |
| ++alt+x++ | Clear the marked `[In, Out]` range. |
| ++s++ | Non-destructive Razor Split at the playhead. |
| ++d++ | Enable or disable the selected clip, audio clip, bridge, or patch non-destructively (scoped to the active selection in [Expanded Timeline](expanded-timeline.md#disabling-and-re-enabling-clips)). |
| ++m++ | Add or edit a Timeline Marker at the playhead (snapping target on the ruler). |
| ++alt+l++ | Lock or unlock the selected video, audio, or text lane (see [Locking video, audio, and text lanes](timeline.md#locking-video-audio-and-text-lanes)). |
| ++delete++ / ++backspace++ | Delete the selected patch (when inspecting a patch) or ripple-delete the selected clip(s). |
| ++shift+delete++ | Lift-delete selected clip(s) in expanded track mode, leaving the gap in place. |
| ++shift++ + click, ++ctrl++ / ++cmd++ + click, or marquee drag | Select multiple clips to open the **Bulk Inspector** (or the **Bulk Edit** drawer in [Expanded Timeline](expanded-timeline.md#multi-select-bulk-inspector-drawer-and-per-track-moves)), paste attributes, or run grouped move, delete, or disable. |
| ++ctrl+shift+c++ / ++ctrl+shift+v++ (++cmd+shift+c++ / ++cmd+shift+v++) | **Copy Attributes** from the selected clip and **Paste Attributes** selectively onto selected clip(s) (including **Speed & reverse**, **Color label**, **Visual memory**, and **Clip LoRAs**). |
| Drag clip left or right edge | Non-destructive source trim (`trim_in` / `trim_out`) on rendered clips; resizes `frames` on unrendered clips. In Expanded Timeline, dragging a rendered clip's edge outward past its rendered bounds enters a dashed [Generative Extend](#bidirectional-generative-extend) preview zone and opens the extend popover on release. |
| ++shift++ + drag | Bypass snap; on a trimmed clip's body, **Slip** its source window; on a shared trimmed cut seam, **Slide** the cut point. |
| ++ctrl+z++ / ++ctrl+y++ (++cmd+z++ / ++cmd+shift+z++) | Undo / Redo (covers trims, splits, patches, bypass, comping, promote, flatten, and markers). |
| ++alt++ + click on audio curve *(or **Editing & Patches → Add volume keyframe at playhead** in the Shortcuts modal)* | Insert a clip-local [volume automation keyframe](../sound/audio.md#volume-keyframe-automation) on an audio lane without leaving the Timeline. |
| ++ctrl++ + wheel | Zoom the Timeline (up to 16×). |

When the Stage bounding-box overlay (**Draw boxes on Stage**) is open, focus-aware keyboard and single-pointer controls adjust boxes without dragging:

| Stage box control | Action |
| --- | --- |
| ++enter++ / ++space++ | Select the focused bounding box on Stage. |
| ++esc++ | Dismiss an active single-pointer edge stepper first, or close the Stage box overlay. |
| Arrow keys (++arrow-left++ / ++arrow-right++ / ++arrow-up++ / ++arrow-down++) | Nudge the selected box by `0.5%`, or resize a focused edge/corner handle by `0.5%`. |
| ++shift++ + Arrow keys / ++page-up++ / ++page-down++ | Resize by `5%` on a focused edge/corner handle (`PageUp` / `PageDown` also resizes the selected box by `5%`; `Shift` + Arrow on a selected box resizes its right/bottom edges by `0.5%`). |
| ++home++ / ++end++ | Jump a focused edge handle to its minimum or maximum bounds. |
| Click an edge handle | Open single-pointer stepper buttons for fine (`0.5%`) and coarse (`5%`) resizing without dragging. |
| ++delete++ / ++backspace++ | Remove the selected Stage box. |

!!! tip "Marking across a cut"
    If **In** falls inside clip *N* and **Out** falls inside the adjacent clip *N+1*, clicking **Edit range** detects the cross-cut selection and opens the **Join & Bridge** panel for that cut instead of showing an error.

## Non-destructive clip edits

All structural edits below run without copying MP4 or `.safetensors` files and without invalidating rendered takes:

| Edit | How to trigger | What happens |
| --- | --- | --- |
| **Source trim** (`trim_in` / `trim_out`) | Drag either edge of a *rendered* clip | Trims its visible span instantly while keeping the full rendered take recoverable. In expanded track mode, dragging the left edge shifts start time in lockstep so the right edge stays anchored. |
| **Slip & Slide** | ++shift++ + drag a trimmed clip body or shared cut seam | **Slip** shifts `[trim_in, trim_out]` inside the rendered take without changing duration or position. **Slide** moves a shared cut point (`A.trim_out` and `B.trim_in`) together. |
| **Razor Split** | Press ++s++ at the playhead | Left half trims `trim_out`; right half becomes an independent clip referencing the original immutable take via `source_take` (`cut: true`) with zero file duplication. Straddling patches crop cleanly across both halves. |
| **Branch clip** | Click **Branch clip** while parked inside a rendered clip | Trims `trim_out` to the playhead (snapping to a zero-VAE carry boundary when needed) and inserts a fresh **Continue** clip anchored directly to the kept prefix—no re-render or flattening required. |
| **Freeze frame** | Click **Freeze frame** at the playhead | Splits (if mid-clip) and inserts a lightweight 1-second (`24f`, trimmable) CPU hold clip repeating that exact frame, with zero GPU render. |
| **Speed & reverse** | Open **Speed & reverse** in the clip inspector or **Bulk Inspector** / **Bulk Edit** drawer, or paste the **Speed & reverse** group via **Paste Attributes** | Slows (`0.25×`–`0.75×`), speeds up (`1.25×`–`4×`), accepts custom speed multipliers (`0.25×`–`4×`), or reverses clips on CPU without re-rendering H3 latents. Toggle **Preserve pitch** for `atempo` time-stretching vs tape varispeed; to return to `1×` normal, toggle **Speed & reverse** off in the Clip Inspector or click **Reset retime** in the **Bulk Inspector** / Expanded Timeline **Bulk Edit** drawer. In bulk retiming and **Paste Attributes**, freeze-frame clips are automatically skipped with a notice. Exports natively as FCPXML `<timeMap>` and EDL `M2`. |
| **Generative Extend** (`+Head` / `+Tail`) | Click **`+Head`** / **`+Tail`** in the Clip Inspector card, **Extend** on a Storyboard card, right-click a rendered clip in Classic or Expanded Timeline, drag a rendered clip edge past its bounds in Expanded Timeline, or run **Extend Clip Head...** / **Extend Clip Tail...** from the Command Palette | Reveals trimmed `trim_in`/`trim_out` handles first with zero GPU work, or schedules bidirectional H3 generation before frame 0 or after the clip end in the shared **Generative Extend** dialog—see [Bidirectional Generative Extend](#bidirectional-generative-extend). |

### Reversible soft seam warnings

Trimming a clip's tail (`trim_out`), splitting it, deleting it, or activating a tail patch before a **Continue** clip never silently discards the next clip's render. Instead, Studio keeps the render intact and shows a reversible **seam warning** banner with three choices:

- **Keep as Cut:** Explicitly switches the following clip to **Cut** (undoable).
- **Insert Bridge:** Switches the seam to **Cut** and opens an insertion bridge between the two clips.
- **Re-render from clip N+1:** Re-renders the following clip carrying directly from the updated tail.

Undoing the trim or clicking the eye icon to bypass a tail patch clears the warning and restores the original seam cleanly.

## Bidirectional Generative Extend

When a rendered clip needs extra frames at the beginning or end—without splitting into a separate clip—use **Generative Extend** (`+Head` / `+Tail`). Studio reveals any hidden non-destructive trim handles first and only schedules GPU generation for frames beyond the existing render, recording the `clip-edits-1` feature flag and `box.generative_extend` metadata cleanly for both attached projects and local `H3C_Timeline` sessions.

### Entry points

Every primary Studio surface opens the same **Generative Extend** dialog (or anchored popover in Expanded Timeline), automatically disabling blocked directions, unrendered clips, read-only timelines, and locked tracks with an explanatory tooltip:

- **Clip Inspector (`Generative Extend` card):** Select any rendered clip to see the **Generative Extend** card directly under **Exact length** with **`+Head`**, **`+Tail`**, and a clickable pending **`Extend Head +Nf`** / **`Extend Tail +Nf`** status badge.
- **Classic Timeline (context menu & pending badges):** Right-click any rendered clip bar (single-track or multi-track) and choose **Extend Head…** or **Extend Tail…**, or click an amber **`Extend Head +Nf`** / **`Extend Tail +Nf`** badge directly on the clip bar.
- **Storyboard (`Extend` button & header badge):** Click **Extend** on any rendered Storyboard card (or click its **`Extend Head +Nf`** / **`Extend Tail +Nf`** header badge) to open the shared **Generative Extend** modal without leaving Storyboard view.
- **Expanded Timeline (chips, edge drag, context menu & end-cap):** Click **`+Head`** / **`+Tail`** in the clip inspector chips row, right-click a rendered clip for **Extend Head…** / **Extend Tail…**, click the timeline tail **`+`** end-cap (**Extend last clip…**), or drag a rendered clip's left or right edge outward past its rendered bounds to enter a dashed preview zone (`+Nf Head` / `+Nf Tail`) snapped to 17-frame H3 grid increments and release to open the popover pre-filled with that frame count.
- **Command Palette (`Editing & Patches`):** Open the Shortcuts / Command Palette modal and run **Extend Clip Head...** or **Extend Clip Tail...** to open the shared **Generative Extend** modal directly over whichever Studio view is active.
- **Pending badges & Batch Render:** Clips with a staged extension display a clickable **`Extend Head +Nf`** or **`Extend Tail +Nf`** badge across Clip Inspector, Classic Timeline, Storyboard, and Expanded Timeline. Clicking a pending badge opens the dialog in pending-render mode (**Render pending (+Nf)**) so you can queue the render directly without double-extending, and **Batch Render** shows a matching badge (noting **`· full render`** if prior latents are unavailable).
- **Compact Timeline, API & MCP:** Compact Timeline and attached projects share the same extend planner and `clip-edits-1` state (`box.generative_extend`). Automation workflows can trigger the exact same operation via `h3_timeline_edit` (`extend_clip`)—see [MCP for AI agents](../automation/mcp.md)—or `POST /h3c/api/v1/projects/{project_id}/clips/{clip_id}/extend`—see [Timeline HTTP API](../automation/api.md).

### Head vs. tail behavior

| Direction | Mode & supported clips | What happens |
| --- | --- | --- |
| **`+Tail` (Extend end)** | `tail_continuation` — any rendered H3 clip | Uncovers any hidden `trim_out` handle first, then builds a forward H3 continuation latent (`build_continuation`) carrying trailing `17k + 5` anchor frames (`22f`/`39f`+) and 40 Hz audio ticks up to the active clip limit (`362f` default, or `991f` with [Context Windows](long-clips.md)). |
| **`+Head` (Pre-extend)** | `head_precursor` — fresh clips (first clip or after a **Cut**) | Uncovers any hidden `trim_in` handle first, then synthesizes a reverse suffix-pinned precursor before frame `0` on the `17k + 5` grid (using `build_ending` with frozen trailing anchor tokens + lossless latent token stitching, zero VAE re-encode) and automatically shifts existing clip-local coordinates (`patches`, `plate_changes`, non-first `previews`, and cross-clip visual `memories`) forward by `head_frame_shift` (`17 * j` generated frames) so edits and anchors stay aligned. Continuing (`cut: false`) clips can only reveal existing `trim_in` handles; to add new frames before a continuing clip, extend the preceding clip's tail instead. |

Imported clips and freeze-frame clips can reveal trimmed `trim_in` / `trim_out` handles (`mode: "handle_reveal"`), but cannot generatively extend beyond their source media.

### Handle reveal vs. new generation

Studio always consumes hidden `trim_in` (head) or `trim_out` (tail) handles before requesting new GPU frames:

- **Handle reveal only (`mode: "handle_reveal"`):** When the requested delta fits inside the hidden trim handle, the popover shows **Handle reveal only · No GPU render needed** and the confirm button changes to **Reveal Handle** (instant, zero GPU render).
- **Handle reveal + new generation (`tail_continuation` / `head_precursor`):** When the request exceeds the hidden handle, Studio uncovers the remaining handle and schedules GPU synthesis only for the extra frames (persisted under `box.generative_extend` in Timeline JSON). Click **Extend** to stage the extension (for example, to include it in Batch Render) or **Extend & Render** to apply and queue the render immediately.

### Snap modes, presets, context, and planner options

Inside the **Generative Extend** popover (and via the MCP `extend_clip` and REST `POST /h3c/api/v1/projects/{project_id}/clips/{clip_id}/extend` planner endpoints, which persist resolved fields under Timeline JSON `box.generative_extend`):

- **H3 grid presets & custom frames (`delta_frames`):** Pick **`+17f`** (`0.7s`), **`+34f`** (`1.4s`), **`+51f`** (`2.1s`), or **`+68f`** (`2.8s`), or type any positive integer into **Frames to add** (persisted as `requested_delta_frames` and `generated_new_frames` in `box.generative_extend`).
- **Snap mode (`snap_mode`):**
  - **H3 Grid (17f steps)** (`grid`, default): Rounds the extended length onto MiniMax H3's `17k + 5` (fresh) or `17k` (continuing) frame grid with no extra trim.
  - **Exact frame count** (`exact`): Generates the smallest enclosing 17-frame grid step and applies a non-destructive `trim_in` (head) or `trim_out` (tail) so the visible clip matches your exact requested frame count.
- **Anchor context, prompt & seed:** Reuses the timeline's H3 `context_frames` on the `17k + 5` grid (default `39f`, clamping automatically to available latent frames and clip length limits, and resolving to `anchor_context_frames` in `box.generative_extend`). Optionally set **`extend_prompt`** (**Extend prompt guidance**; persisted as `box.generative_extend.prompt`) to steer motion in the newly generated frames (defaults to the clip's prompt when blank). API/MCP/JSON specs also accept **`seed`** (`uint64`) to pin the extension sampling seed independently of the base take.
- **Audio (`carry_audio`, `audio_continuation`, `audio_feather`, `halo_ticks`):** Toggle **Carry audio** (`carry_audio`) and choose **`audio_continuation`**—**Freeze (anchor existing audio)** (`freeze`) or **Guide (soft continuation)** (`guide`)—to control how 40 Hz soundtrack latents carry across the extended boundary. API/MCP/JSON specs also accept **`audio_feather`** (`0`–`16` ticks of 25 ms tail feathering in `freeze` mode) and **`halo_ticks`** (`0`–`128`, default `40` = 1.0 s BigVGAN overlap-discard halo).
- **Head coordinate shift (`head_frame_shift`):** On `head_precursor` runs, `head_frame_shift` (`17 * j`, equal to `generated_new_frames`) shifts clip-local `patches`, `plate_changes`, non-first `previews`, and cross-clip visual `memories` forward so existing edits remain aligned with the original footage.

### Ripple behavior (`ripple`)

- **Ripple following clips on track** *(default on in multi-track mode)*: Shifts downstream clips on the same track and timeline markers at or after the extended edge forward by the added visible frames so nothing collides.
- **Ripple unchecked:** Keeps downstream clips fixed. Tail extend requires enough open gap before the next clip on the track; head extend shifts the clip's `start` earlier into available gap (never before frame `0`). If the extension would overlap an adjacent clip or move past frame `0`, Studio blocks the edit and prompts you to enable ripple or shorten the frame count.

## Surgical visual chunk edits

When only a few seconds inside a rendered clip need a visual fix—a hand glitch, wardrobe change, prop cleanup, lighting tweak, or rewritten ending—mark `[In, Out]` and click **Edit range** in the transport bar. The Right Inspector opens the tabbed **Patch Inspector** (`Edit | Settings | Takes`) in **Visual AI** mode.

[![Tabbed Patch Inspector showing mode switcher, Visual boxes & region lock, edit prompt, AI Assist, and sticky Render patch button](../assets/screens/patch-inspector.png){ align=right width=290 }](../assets/screens/patch-inspector.png)

### Quick workflow

1. **Mark the range:** Scrub to the start and end of the glitch and press ++i++ and ++o++.
2. **Open the Patch Inspector:** Click **Edit range** in the transport bar (or click an existing patch bar in the **Edits on Clip** tray).
3. **Describe or draft the fix:** Write what should change using `@chunk` to keep the clip's look locked, or use **Draw boxes on Stage** + **AI Assist** to draft the prompt and settings.
4. **Tune Settings & render:** Review **After this patch**, **Soundtrack**, **Edge blend**, and **Takes** in **Settings**, then click **Render patch**.

<div style="clear: both"></div>

### Exact 17-frame grid snapping and single-pass decode

Mark any 24 fps `[In, Out]` range freely. `H3C_Timeline` snaps the editable window in saved-run latent space (`context_frames + frame`) onto MiniMax H3's 17-frame latent grid so both prefix and suffix pins start at `0 (mod 17)` and slice directly from `.safetensors` with **zero VAE re-encoding**—even at frame 0 of a continuing clip. The **Settings** tab displays the snapped render window alongside your marked range (e.g., `Range f39–f85 · 17f render window: f39–f85 (46f)`).

- **Standard clips (`<= 362f`):** `H3C_Timeline` decodes the full stitched clip latent through your workflow's `VAEDecode` and any connected upscaler, 48–72 fps interpolator, colour grade, or HDR pipeline in **one single pass**, avoiding cross-VAE brightness or colour jumps.
- **Long clips (`> 362f` with Context Windows):** `H3C_Timeline` renders the exact snapped window with its carry pins, splices the updated latent tokens into `.safetensors`, and composites the post-processed frames cleanly.

### Prompting, `@chunk`, and references

- **`@chunk` video lock:** By default, the original clip's chunk slice is sent to H3 as `<Video 1>` so face, wardrobe, lighting, and background stay locked. Refer to it as `@chunk` in your edit prompt (external `@video1..2` inputs automatically shift to `<Video 2..3>`).
- **Allow major motion or lip-sync changes:** In **Settings**, tick this option (`ref_mode: "no_video_ref"`) when changing spoken words, head turns, or large blocking so H3 does not replay the original mouth or body motion.
- **Pictures and audio mentions:** Toggle **Insert reference** under the prompt box to insert `@chunk`, `@imageN`, `@videoN`, `@audioN`, or Cast voice-clip mentions directly into the patch prompt.

### Exit modes, audio, fades, and batching

Under the patch's **Settings** tab:

| Control | Options and when to use them |
| --- | --- |
| **After this patch** (`exit_mode`) | **Keep original ending** (default, dual-end pins) for in-place fixes that return to the exit pose before `Out`. **Continue to end of clip** (prefix-only pin) for major action or blocking rewrites so there is zero exit snap. |
| **Soundtrack** (`audio_mode`) | **Keep original audio** (default) preserves the original waveform untouched; **Regenerate video + audio** replaces both picture and sound with a 20 ms cosine crossfade. |
| **Edge blend** (`fade_in` / `fade_out`) | `0`–`12` frames of native YUV blending at the patch edges (e.g., `4f` fade-out on a **Keep original ending** patch). |
| **Takes** (`1`–`6`) and **Seed** | Queue 1 to 6 unique-seed renders in one batch. Full-video rebuild waits until the last take finishes so all takes are ready in **Takes**. |

Visual chunk patches stay protected when [H3 Continuity Protection](../continuity/long-chains.md#h3-continuity-protection) is wired, anchoring exposure and colour directly to the host clip's own base take (`carryErr = 0.0`).

!!! note "Stale patch protection on base-take switches"
    Every rendered AI patch records the host clip's active `base_take`. Switching or re-rendering the host clip's base take automatically bypasses earlier AI patches and offers a one-click **Re-render patch on new take** button so old pixels never silently hide the new clip.

## Standalone `Generate Text` and multimodal AI Assist

You do not need an `H3C_Story` node or an external HTTP server to use Studio's AI editing and Story tools. Wire ComfyUI's native **Generate Text** (`TextGenerateV2`, legacy `TextGenerate`, or any `STRING`-output LLM node) directly to `H3C_Timeline.text_generator`. A ready-to-run workflow is included at `examples/h3c_timeline_generate_text_editing.json`.

!!! warning "Use a generative CLIP for `Generate Text`"
    MiniMax H3's own CLIP (`qwen3vl_32b_minimax_h3_*`) is truncated at layer 50 and has no language-model head. Load a separate generative CLIP (such as **Qwen 3.5**, **Gemma 4**, or **Qwen3-VL**) into `CLIPLoader` and connect it to **Generate Text**. `H3C_Timeline.text_generator` is lazy, so video renders never trigger text generation.

### Automatic model-family routing (`H3C_ChunkMediaSource`)

When **AI Assist** inspects a marked chunk, Studio inspects the upstream CLIP feeding `Generate Text` and chooses the safest multimodal input through `H3C_ChunkMediaSource`:

| Detected model family / backend | `Auto` route | What Studio sends |
| --- | --- | --- |
| **Qwen 3.5 / Qwen 3.8** | **Video** | Chunk video frames via `H3C_ChunkMediaSource.images` → `videos.video1` (2 fps). |
| **Gemma 4** *(non-31B)* | **Video+Audio** | Chunk video (`videos.video1`) and aligned audio (`audios.audio1`, capped at 30 s). |
| **Qwen3-VL**, **Gemma 4 31B**, unknown CLIP, API LLM nodes, or HTTP endpoint | **Keyframes** | Evenly sampled PNG keyframes (including exact boundary frames) so vision models always see the chunk cleanly. |

Override the default in **Story → Brief → AI Provider & Settings → Chunk AI media mode** or per patch in **AI Assist → Vision input** (**Auto**, **Video+Audio**, **Video**, or **Keyframes**).

### Multi-turn AI Assist

1. In the Patch Inspector's **Edit** tab, type what you want to change under **AI Assist** (or leave it blank if you drew labeled Stage boxes) and click **Ask AI**.
2. AI Assist inspects the chunk media (burning your numbered `#1`–`#8` Stage boxes onto frames sent to the Vision AI while preventing `"Box #N"` or coordinate tokens from leaking into H3 prompts), the clip's beat/prompt, and your Cast registry.
3. Review the updated prompt and recommended **After this patch**, **Soundtrack**, and `@chunk` settings, refine across additional turns if needed, and click **Render patch** when ready. **AI Assist never queues GPU work automatically.**

## Audio-only range patches

To silence, duck, or regenerate sound over part of a clip without touching video, mark `[In, Out]` and click **Audio** in the transport bar (or switch the Patch Inspector mode to **Audio**).

### Instant CPU Mute and Duck volume

Both CPU audio actions apply in under a second with **zero GPU render** and **zero video re-encoding** (video packets are stream-copied untouched):

- **Mute:** Silences the marked range with smooth **20 ms cosine ramps** at both ends to prevent clicks.
- **Duck volume:** Applies a volume envelope from **`-60 dB` to `+12 dB`** (slider and numeric box) with **20 ms cosine ramps**.

CPU **Mute** and **Duck volume** patches stay active across base-take switches and never go stale.

### AI audio regeneration (`Regenerate audio (AI)`)

Switch **Audio action** to **Regenerate audio (AI)** to run H3's **Arm D** audio-only regeneration:

- **Frozen video, 40 Hz audio masking:** Video latent tokens stay locked (`video_mask = 0`) while only the 40 Hz audio ticks covering `[In, Out]` regenerate (shown live as `40 Hz audio ticks: tA–tB`). Running without `<Video 1>` reference attention is roughly twice as fast as a visual chunk edit.
- **Lazy video skip:** `H3C_SaveSegment` lazily omits `images` and `guide_frames`, so ComfyUI skips `VAEDecode`, upscaling, interpolation, and colour grading and stream-copies the original video packets.
- **Continuity Protection passthrough:** If [H3 Continuity Protection](../continuity/long-chains.md#h3-continuity-protection) is wired, it automatically passes audio-only runs straight through because video tokens are frozen.
- **Raw `audio_vae` decode for loudness parity:** Connect your H3 audio VAE to `H3C_Timeline.audio_vae` so `H3C_SaveSegment` decodes regenerated audio directly without `VAEDecodeAudio`'s global loudness limiter before splicing with a 20 ms cosine crossfade (falls back cleanly to `audio` output when unwired).

## Keyframe-first surgical still fix

For pinpoint visual fixes—an object detail, face expression, prop swap, hand anatomy, or multi-point pose control—fix one or more guide frames first and let H3 animate the range through every anchored guide in one pass. Mark `[In, Out]`, park the playhead on the frame to repair, and click **Fix frame** in the transport bar.

1. **Manage guide anchors:** Use **+ Add anchor**, anchor frame chips (`fN`), and **Remove anchor** inside `[In, Out)`. Confirm each anchor's **Guide frame** (or click **Use playhead**).
2. **Repair each guide frame** using either path:
   - **Fix with AI:** Enter a **Still edit prompt** (persisted per anchor across reloads/undo; falls back to the motion prompt if blank) and click **Fix with AI**. Studio extracts the exact frame via pure PyAV (supporting 24/48/72 fps renders and archived `source_take` clips), pins it as `<Picture 1>`, and queues your connected pixel still generator ([MiniMax H3 Image Still](minimax-h3-image-stills.md) or [your own image workflow](own-image-workflow-stills.md)).
   - **External retouch:** Click **Download frame** to save the PNG, retouch it externally, and click **Upload still** to attach it to the selected anchor (capped at **32 MiB**; larger files return HTTP `413` — see [Still and spatial mask upload limits](../reference/security-and-limits.md#still-and-spatial-mask-upload-limits)).
3. **Render the motion range:** Describe how the clip should move around the guide frame (or use **AI Assist**), adjust **Settings**, and click **Render patch**. H3 renders using Arm A + `MiniMaxH3AddGuide` anchored at the exact relative index, with single-pass decode and `H3C_ContinuityProtection`.

## Feathered spatial mask compositing

Both **Visual AI** (`ai_chunk`) and **Fix frame** (`keyframe_chunk`) patches include a unified **Visual boxes & region lock** card in **Edit**, plus a collapsible **Advanced brush mask**:

1. **Draw boxes on Stage (AI feedback & moving-camera keyframes):** Click **Draw boxes on Stage** to draw up to 8 numbered, letterbox-accurate boxes (`#1`–`#8`) over the clip's base video:
   - Tag each box red **Change** (alter/remove) or green **Keep** (preserve), with an optional **Note** (`<= 200` chars).
   - Scrub or step frames (`Space`, `J`/`K`/`L`, `←`/`→`) while the overlay is open to drag/resize boxes into automatic linear keyframes, or click **Hide at fN** for temporary occlusions.
   - Boxes persist on `patch.visual_boxes` (full Undo/Redo) without invalidating rendered takes until you lock pixels or re-render, and are burned onto Vision AI media only—never onto MiniMax H3 pixels.
2. **1-click "Lock pixels outside Change boxes":** Tick **Lock pixels outside Change boxes** (`patch.lock_to_boxes`, off by default) and set **Feather px** (`0`–`128` px, default `16`). Studio compiles red **Change** boxes (including keyframes and occlusions, ignoring green **Keep** boxes) via `POST /h3c/patches/mask-from-boxes` into an immutable keyframed `patch.spatial_mask`. Unchecking clears `spatial_mask` while keeping your drawn boxes intact. When removing an object with region lock enabled, consider enabling **Allow major motion or lip-sync changes** in **Settings** so `<Video 1>` does not re-draw it.
3. **Advanced brush mask (optional freehand / PNG):** Expand **Advanced brush mask** to paint on Stage (**Brush**, **Eraser**, **Rectangle**, **Brush px**, **Invert**) or click **Upload mask** for a grayscale PNG (capped at **32 MiB**; larger files return HTTP `413` — see [Still and spatial mask upload limits](../reference/security-and-limits.md#still-and-spatial-mask-upload-limits)). Saving a custom mask turns off `lock_to_boxes` so box edits never overwrite hand-painted masks.
4. **Native 8-bit & 10-bit YUV compositing:** Diffusion still runs with H3's binary temporal recipe (zero extra ControlNet checkpoints). Studio blends in native 4:2:0 YUV (`yuv420p` SDR / `yuv420p10le` HDR), multiplying spatial alpha by temporal fade weight so pixels outside the mask stay bit-identical.
5. **Flattening:** Clips with an active spatial mask automatically use **GPU Flatten** (**Flatten clip**) so the composited frames receive a unified latent encode before downstream continuing clips carry from them.

## Comping takes, the edit tray, and Flattening

### The `Edits on Clip N` tray

Whenever a selected clip has patches or layered takes, a full-width collapsible **Edits on Clip N** tray appears directly beneath the Timeline track (shown in the [transport bar screenshot above](#timeline-transport-scrubber-and-shortcuts)):

- **Original clip:** Click to return the Right Inspector to the clip itself.
- **Patch and take lanes:** Each lane shows its range bar, label, status, and an **SVG eye bypass toggle** for instant A/B comparison. Click any bar to open it in the tabbed **Patch Inspector** (`Edit | Settings | Takes`).
- **Overlap & compositing rule:** Active full-frame video patches and audio-channel patches never overlap on the same channel. Active video patches with a non-null `spatial_mask` may overlap temporally and composite bottom-to-top in `box.patches` order. Bypassed patches may overlap freely; un-bypassing one automatically bypasses conflicting active patches, DAW-style.
- **Tray header buttons:** **+ Layer take** opens **Takes** to add a comp lane; **Flatten clip** flattens active edits into one clip take; the collapse button folds the tray when you want more Timeline space.

### DAW-style take comping (`Add to Comp`) and `Promote to Clip`

- **Add to Comp:** In a clip's **Takes** tab, click **Add to Comp** on any saved take to layer it over `[In, Out]` (or the full clip) as a `kind: "take"` patch—zero GPU render and zero file copy. Its backing `source_take` is automatically protected from Takes cleanup.
- **Promote to Clip:** In the Patch Inspector header bar, click **Promote to Clip** on any rendered patch or comped take to split the host clip at `[In, Out]` and turn the patch into its own standalone middle clip on the Timeline.

### Two-tier Flattening (`Flatten clip`)

Click **Flatten clip** in the `Edits on Clip N` tray to commit all active edits into a single first-class segment take with real H3 video and audio `.safetensors` latents. The previous base take archives to `takes/` and `box.patches[]` clears cleanly (recoverable via **Takes** or [Checkpoints](../output/full-video-and-projects.md#checkpoints-and-autosave)).

Studio automatically chooses the fastest lossless path and labels the button accordingly:

| Mode | Button label | When it runs | How it works |
| --- | --- | --- | --- |
| **Instant Flatten (CPU)** | **Flatten clip (instant)** | All active spans align on the 17-frame grid with `Fade In = 0`, `Fade Out = 0`, normal playback (`speed == 1.0`, `reverse: false`), and no spatial masks, gain envelopes, freezes, or legacy layers (including a single full-clip unfaded, unmasked AI patch). | Stitches H3 `.safetensors` latents and media directly on CPU with zero VAE loss. |
| **GPU Flatten** | **Flatten clip** | The comp includes retimed or reversed clips (`speed != 1.0`, `reverse: true`), active spatial masks (`spatial_mask`), edge fades, off-grid trims/spans, CPU Mute/Duck gain envelopes, a freeze hold, or legacy video layers. | Queues a short ComfyUI pass (~5 s) that encodes the composited video and audio through the VAEs so the flattened take stays a full first-class anchor for **Continue**, future patches, **H3 Continuity Protection** (passed through during flatten), and visual memory. |

!!! info "Unrendered-draft protection"
    Unrendered-draft blocking runs **first**—before legacy video layers, freeze holds, or retiming are evaluated. If an active (non-bypassed) AI patch on the clip has not been rendered yet, **Flatten clip** stays disabled and names the draft patch. Render, bypass, or delete that draft first so unrendered work is never silently discarded.

## Unblocked Insertion Bridges and AI Draft Bridge

Insertion bridges work across edited clips without requiring unedited, grid-exact clips on either side:

- **Works across edited clips:** Insert a bridge between trimmed (`trim_in`/`trim_out`), razor-split (`source_take`), exact-length, outdated (`kept`), patched, or stacked clips whenever each side has at least **5 visible frames** (and no [locked recording](../sound/dialogue.md#lock-a-recording) forbids adding time).
- **Automatic edge extraction:** On-grid intact edges slice latents directly with zero VAE re-encode; off-grid or faded/composited edges decode and encode automatically through `H3C_Timeline.vae` (and `H3C_Timeline.audio_vae` when `carry_audio` is on).
- **Edge-stale indicators:** Bridges track fingerprints of both adjacent edges (`before_edge_digest`, `after_edge_digest`). Trimming or patching an edge next to a rendered bridge displays an **Edge stale · re-render** badge.
- **AI Draft Bridge:** Inside **Continuity → Bridge**, click **AI Draft Bridge** to have your wired `Generate Text` node (or HTTP AI backend) inspect both clips' boundary frames and prompts (across **Continuation Insert**, **First-to-Last Insert**, and **In-Place Replace (0s)** modes) and draft a transition prompt. Like chunk AI Assist, it never auto-renders.

For zero-time cut transitions that keep total duration and locked audio intact, use **In-Place Replace (0s)** (`mode: "edit"`); legacy `mode: "replace"` bridges remain disabled—see [Joins and bridges](../continuity/joins-and-bridges.md#replacement-bridges).
