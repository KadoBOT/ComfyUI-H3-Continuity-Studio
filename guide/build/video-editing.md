# Editing clips, patches, and audio

Once a clip is rendered, you do not have to re-render the whole clip—or rebuild every continuing clip after it—to fix a short mistake, adjust timing, quiet a stray sound, or comp the best moments from multiple takes. Studio provides non-destructive trimming, splitting, branching, freezing, take comping, and surgical `[In, Out]` visual, audio, and keyframe patches directly on the Timeline.

Projects that use trims, splits, freeze frames, speed/reverse retiming, patches, or timeline markers record the `clip-edits-1` feature flag so older versions of H3 Continuity open them read-only rather than dropping edits on save.

!!! tip "Editing existing or external videos"
    All of the non-destructive editing, `[In, Out]` AI patching, audio patching, and bridge tools on this page also work on external AI clips and real camera footage—see [Importing external videos](import-videos.md).

## Timeline transport, scrubber, and shortcuts

A persistent SVG transport and editing bar sits inside the Timeline dock at the bottom of the Studio, so playback, range marking, and editing tools stay visible even when you switch the centre pane between **Viewer**, **Story**, **Cast**, and **References**.

- **Playhead scrubber:** The `24px` ruler across the top of the Timeline carries a draggable playhead handle whose line spans the ruler, video clips (including expanded video lanes), and audio lanes (passing cleanly behind the clip-local edit tray). Click or drag anywhere on the ruler or handle to scrub frame by frame.
- **Timecode readout:** Shows the playhead position on the 24 fps Timeline clock (`MM:SS.ff · fN`).
- **Transport and range tools:** Rewind, Previous frame, Play/Pause, Next frame, Fast forward, Mark In, Mark Out, the active `[In, Out]` badge (with a one-click `×` clear button), and Loop marked range.
- **Editing actions:** **Split clip**, **Branch clip**, **Freeze frame**, **Edit range** (Visual AI), **Audio**, and **Fix frame**.

### Keyboard shortcuts and mouse gestures

Plain-key shortcuts stay active across the Studio whenever focus is outside text inputs, textareas, selects, and dialogs.

| Shortcut or gesture | Action |
| --- | --- |
| ++space++ | Play or pause the Stage video (works across tabs outside text fields). |
| ++j++ / ++k++ / ++l++ | Shuttle reverse / pause / forward (`1×`, `2×`). |
| ++arrow-left++ / ++arrow-right++ | Step `−1` or `+1` frame (`±1/24 s`, pausing playback). |
| ++shift+arrow-left++ / ++shift+arrow-right++ | Step `−17` or `+17` frames (one H3 latent-grid stride). |
| ++i++ / ++o++ | Set the **In** or **Out** point at the current playhead. |
| ++alt+x++ | Clear the marked `[In, Out]` range. |
| ++s++ | Non-destructive Razor Split at the playhead. |
| ++m++ | Add or edit a Timeline Marker at the playhead (snapping target on the ruler). |
| ++delete++ / ++backspace++ | Delete the selected patch (when inspecting a patch) or ripple-delete the selected clip(s). |
| ++shift+delete++ | Lift-delete selected clip(s) in expanded track mode, leaving the gap in place. |
| ++shift++ + click, ++ctrl++ / ++cmd++ + click, or marquee drag | Select multiple clips for grouped move or grouped delete. |
| Drag clip left or right edge | Non-destructive source trim (`trim_in` / `trim_out`) on rendered clips; resizes `frames` on unrendered clips. |
| ++shift++ + drag | Bypass snap; on a trimmed clip's body, **Slip** its source window; on a shared trimmed cut seam, **Slide** the cut point. |
| ++ctrl+z++ / ++ctrl+y++ (++cmd+z++ / ++cmd+shift+z++) | Undo / Redo (covers trims, splits, patches, bypass, comping, promote, flatten, and markers). |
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

Every structural edit below runs without copying MP4 or `.safetensors` files and without invalidating rendered takes:

- **Left and right source trim (`trim_in` / `trim_out`):** Dragging either edge of a *rendered* clip trims its visible span instantly while keeping the full rendered take recoverable up to its full length. In expanded track mode, dragging the left edge advances the clip's start position in lockstep so the right edge stays anchored without marking the take outdated. To change an unrendered clip's target generation length, drag its right edge or edit **Frames** in **Continuity**.
- **Slip and Slide (++shift++ + drag):** Hold ++shift++ and drag the body of a trimmed clip to **slip** its `[trim_in, trim_out]` window inside the rendered take without changing its visible duration or position. Hold ++shift++ and drag a shared cut seam between two trimmed clips to **slide** the cut point (`A.trim_out` and `B.trim_in`, plus `B.start` in expanded track mode, move together).
- **Razor Split (++s++):** Splits a rendered clip at the playhead. The left half keeps the native manifest segment and trims `trim_out`; the right half becomes an independent clip referencing the original immutable take via `source_take` (`cut: true`) with zero file duplication. Patches wholly before or after the split stay with their half, and a patch straddling the split crops cleanly across both halves. Re-rendering the right half later turns it into its own native segment; ++ctrl+z++ restores the single clip.
- **Branch clip (Branch from frame):** Click **Branch clip** in the transport bar while parked inside a rendered clip. Studio trims the clip's `trim_out` to the playhead (snapping to a zero-VAE carry boundary when needed) and inserts a fresh continuing clip (`Continue`) anchored directly to the kept prefix—no re-render of the original clip and no flattening required.
- **Freeze frame:** Click **Freeze frame** at the playhead to split (if mid-clip) and insert a lightweight 1-second (`24f`, trimmable) CPU hold clip repeating that exact frame, with zero GPU render.
- **Speed & reverse (`speed` / `reverse` / `audio_pitch_preserve`):** Open **Speed & reverse** in the clip inspector to slow down (`0.25×`–`0.75×`), speed up (`1.25×`–`4×`), or reverse a clip non-destructively on CPU without re-rendering H3 latents. Keep **Preserve pitch** enabled for pitch-locked `atempo` time-stretching, or turn it off for tape-style varispeed (automatically disabled at `1×` and unavailable on freeze clips). Retimed clips show a pill badge on the Timeline (e.g., `0.5×`, `↺ 2×`) and export natively as `<timeMap>` in FCPXML 1.11 and `M2` motion statements in CMX 3600 EDL.

### Reversible soft seam warnings

Trimming a clip's tail (`trim_out`), splitting it, deleting it, or activating a tail patch when the next clip is set to **Continue** never silently discards the next clip's render or flips it to **Cut**. Instead, Studio keeps the next clip's render intact and displays a reversible **seam warning** banner with three explicit choices:

- **Keep as Cut:** Explicitly switches the following clip to **Cut** (undoable).
- **Insert Bridge:** Switches the seam to **Cut** and opens an insertion bridge between the two clips.
- **Re-render from clip N+1:** Re-renders the following clip carrying directly from the updated trimmed or patched tail.

Undoing the trim or clicking the eye icon to bypass a tail patch clears the warning and restores the original seam cleanly.

## Surgical visual chunk edits

When only a few seconds inside a rendered clip need a visual fix—a hand glitch, wardrobe change, prop cleanup, lighting tweak, or a rewritten ending—mark the `[In, Out]` range and click **Edit range** in the transport bar. The Right Inspector opens the **Patch Inspector** in **Visual AI** mode.

### Exact 17-frame grid snapping and single-pass decode

You can mark any 24 fps `[In, Out]` range freely. Under the hood, `H3C_Timeline` snaps the editable window in saved-run latent space (`context_frames + frame`) onto MiniMax H3's 17-frame latent grid so both the prefix pin and suffix pin start at `0 (mod 17)` and slice directly from `.safetensors` with **zero VAE re-encoding**—even at frame 0 of a continuing clip, whose carried `context_frames` prefix provides the anchor. The **Settings** tab displays the snapped render window alongside your marked range (for example, `Range f39–f85 · 17f render window: f39–f85 (46f)`).

- **Standard clips (`<= 362f`):** `H3C_Timeline` passes the full stitched clip latent through your workflow's `VAEDecode` and any connected upscaler, 48–72 fps interpolator, colour grade, or HDR pipeline in **one single pass**, avoiding cross-VAE brightness or colour jumps at the patch boundaries.
- **Long clips (`> 362f` with Context Windows):** `H3C_Timeline` renders the exact snapped window with its prefix and suffix carry pins, splices the updated latent tokens into the saved `.safetensors`, and composites the post-processed frames cleanly.

### Prompting, `@chunk`, and references

- **`@chunk` video lock:** By default, the original clip's chunk slice is sent to H3 as `<Video 1>` so face, wardrobe, lighting, and background stay locked. Refer to it as `@chunk` in your edit prompt (any external `@video1..2` inputs on `H3C_Timeline` automatically shift to `<Video 2..3>`).
- **Allow major motion or lip-sync changes (drop `@chunk` video lock):** In the patch's **Settings** tab, tick this option (`ref_mode: "no_video_ref"`) when changing spoken words, head turns, or large blocking so H3 does not replay the original mouth or body motion.
- **Pictures and audio mentions:** Expand **Insert reference** under the prompt box to insert `@chunk`, `@imageN`, `@videoN`, `@audioN`, or Cast voice-clip mentions directly into the patch prompt.

### Exit modes, audio, fades, and batching

Under the patch's **Settings** tab:

| Control | Options and when to use them |
| --- | --- |
| **After this patch** (`exit_mode`) | **Keep original ending** (default, dual-end pins) for in-place fixes—wardrobe, expression, lighting, prop cleanup, hand fixes, or actions that return to the exit pose before `Out`. **Continue to end of clip** (prefix-only pin) for major action or blocking rewrites so there is zero exit snap. |
| **Soundtrack** (`audio_mode`) | **Keep original audio** (default) preserves the clip's original waveform untouched; **Regenerate video + audio** replaces both picture and sound with a 20 ms cosine audio crossfade at the edges. |
| **Edge blend** (`fade_in` / `fade_out`) | `0`–`12` frames of native YUV blending at the patch edges (e.g., `4f` fade-out on a **Keep original ending** patch). |
| **Takes** (`1`–`6`) and **Seed** | Queue 1 to 6 unique-seed renders of the patch in one batch. Full-video rebuild waits until the last take finishes so all takes are ready to compare in the patch's **Takes** tab. |

Visual chunk patches stay protected when [H3 Continuity Protection](../continuity/long-chains.md#h3-continuity-protection) is wired in your graph, anchoring exposure and colour directly to the host clip's own base take (`carryErr = 0.0`).

!!! note "Stale patch protection on base-take switches"
    Every rendered AI patch records the host clip's active base take (`base_take`). If you switch or re-render the host clip's base take, any AI patch rendered against the earlier take is automatically bypassed and shows a banner with a one-click **Re-render patch on new take** button, so old pixels never silently hide the new clip.

## Standalone `Generate Text` and multimodal AI Assist

You do not need an `H3C_Story` node or an external HTTP server to use Studio's AI editing and Story tools. Wire ComfyUI's native **Generate Text** (`TextGenerateV2`, legacy `TextGenerate`, or any `STRING`-output LLM node) directly to `H3C_Timeline.text_generator`. A ready-to-run workflow is included at `examples/h3c_timeline_generate_text_editing.json`.

!!! warning "Use a generative CLIP for `Generate Text`"
    MiniMax H3's own CLIP (`qwen3vl_32b_minimax_h3_*`) is truncated at layer 50 and has no language-model head, so it cannot generate text. Load a separate generative CLIP (such as **Qwen 3.5**, **Gemma 4**, or **Qwen3-VL**) into `CLIPLoader` and connect it to **Generate Text**. `H3C_Timeline.text_generator` is lazy, so video renders never trigger text generation.

### Automatic model-family routing (`H3C_ChunkMediaSource`)

When you ask **AI Assist** to inspect a marked chunk, Studio inspects the upstream CLIP feeding `Generate Text` and automatically chooses the safest multimodal input through the internal `H3C_ChunkMediaSource` node—avoiding silent input drops on models that ignore video or audio sockets:

| Detected model family / backend | `Auto` route | What Studio sends |
| --- | --- | --- |
| **Qwen 3.5 / Qwen 3.8** | **Video** | Chunk video frames via `H3C_ChunkMediaSource.images` → `videos.video1` (2 fps). |
| **Gemma 4** *(non-31B)* | **Video+Audio** | Chunk video (`videos.video1`) and aligned audio (`audios.audio1`, capped at 30 s). |
| **Qwen3-VL**, **Gemma 4 31B**, unknown CLIP, API LLM nodes, or HTTP endpoint | **Keyframes** | Evenly sampled PNG keyframes (including exact boundary frames) so vision models always see the chunk cleanly. |

You can override the default in **Story → Brief → AI Provider & Settings → Chunk AI media mode** or per patch in **AI Assist → Vision input** (**Auto**, **Video+Audio**, **Video**, or **Keyframes**). A live caption under the selector shows which route was resolved.

### Multi-turn AI Assist

Inside the Patch Inspector's **Edit** tab, type what you want to change in plain language under **AI Assist** and click **Ask AI** (if you drew labeled Stage visual boxes with notes below, you can even leave the text input blank). AI Assist inspects the chunk media (burning your numbered `#1`–`#8` Stage boxes onto the frames or video sent to the Vision AI while strictly preventing `"Box #N"` or coordinate tokens from leaking into MiniMax H3 prompts), the clip's beat and prompt, and your Cast registry, then updates the patch prompt and recommends the exit mode, soundtrack mode, and `@chunk` lock. You can continue refining across multiple turns or clear the conversation history. **AI Assist never queues GPU work automatically**—always review or tweak the drafted prompt and click **Render patch** when ready.

## Audio-only range patches

To fix, silence, duck, or regenerate sound over part of a clip without touching the video, mark `[In, Out]` and click **Audio** in the transport bar (or switch the Patch Inspector mode control to **Audio**).

### Instant CPU Mute and Duck volume

Both CPU audio actions apply in under a second with **zero GPU render** and **zero video re-encoding** (video packets are stream-copied untouched):

- **Mute:** Silences the marked range with smooth **20 ms cosine ramps** at both ends to prevent clicks.
- **Duck volume:** Applies a volume envelope from **`-60 dB` to `+12 dB`** (slider and numeric box) with **20 ms cosine ramps**.

CPU **Mute** and **Duck volume** patches stay active across base-take switches and never go stale.

### AI audio regeneration (`Regenerate audio (AI)`)

Switch **Audio action** to **Regenerate audio (AI)** to run H3's **Arm D** audio-only regeneration:

- **Frozen video, 40 Hz audio masking:** All video latent tokens stay locked (`video_mask = 0`) while only the 40 Hz audio ticks covering `[In, Out]` regenerate (shown live as `40 Hz audio ticks: tA–tB`). Running without `<Video 1>` reference attention is roughly twice as fast as a visual chunk edit.
- **Lazy video skip:** `H3C_SaveSegment` lazily omits `images` and `guide_frames` on audio-only runs, so ComfyUI skips `VAEDecode`, upscaling, frame interpolation, and colour grading completely and stream-copies the original video packets.
- **Continuity Protection passthrough:** If [H3 Continuity Protection](../continuity/long-chains.md#h3-continuity-protection) is wired, it automatically passes audio-only runs straight through because video tokens are frozen.
- **Raw `audio_vae` decode for loudness parity:** Connect your H3 audio VAE to `H3C_Timeline.audio_vae` so `H3C_SaveSegment` decodes the regenerated audio directly without `VAEDecodeAudio`'s global loudness limiter before splicing it into the base waveform with a 20 ms cosine crossfade. If `H3C_Timeline.audio_vae` is not wired, Studio falls back cleanly to the workflow's `audio` output.

## Keyframe-first surgical still fix

For pinpoint visual fixes—an object detail, a face expression, a prop swap, hand anatomy, or multi-point pose control across a range—you can fix one or more guide frames first and let H3 animate the range through every anchored guide in a single pass. Mark `[In, Out]`, park the playhead on a frame to repair, and click **Fix frame** in the transport bar (or switch the patch mode control to **Fix frame**).

1. **Step 1: Guide frames.** Use **+ Add anchor**, the anchor frame chips (`fN`), and **Remove anchor** to manage one or more distinct guide frames inside `[In, Out)`. For each selected anchor, confirm the **Guide frame** number (or click **Use playhead** to copy the current playhead frame clamped to `[In, Out)`), then prepare its fixed still using either path:
    - **Fix with AI:** Type a **Still edit prompt** (persisted per anchor in timeline state across reloads and undo; if left blank, it uses the motion prompt) and click **Fix with AI**. Studio extracts the exact clip frame via pure PyAV (supporting 24/48/72 fps renders and archived `source_take` clips), pins it as `<Picture 1>`, and queues your connected pixel still generator ([MiniMax H3 Image Still](minimax-h3-image-stills.md) or [your own image workflow](own-image-workflow-stills.md)). The finished still attaches automatically to the matching anchor frame.
    - **External retouch:** Click **Download frame** to save the extracted PNG, paint or retouch it in any image editor, and click **Upload still** to attach the retouched image to the selected anchor.
2. **Step 2: Motion prompt and render.** Describe how the clip should move around the guide frame (or use **AI Assist**), adjust **After this patch**, **Soundtrack**, and **Edge blend** under **Settings**, and click **Render patch**. H3 renders using Arm A + `MiniMaxH3AddGuide` anchored at the guide frame's exact relative index, with single-pass decode and `H3C_ContinuityProtection`.

## Feathered spatial mask compositing

Both **Visual AI** (`ai_chunk`) and **Fix frame** (`keyframe_chunk`) patches include a unified **Visual boxes & region lock** card in the Patch Inspector's **Edit** tab—combining fast Stage bounding-box visual feedback for **AI Assist** with an optional one-click pixel lock—plus a collapsible **Advanced brush mask** for freehand painting or PNG uploads:

1. **Draw boxes on Stage (AI feedback & moving-camera keyframes):** Click **Draw boxes on Stage** to draw up to 8 numbered, letterbox-accurate boxes (`#1`–`#8`) directly over the clip's base take video:
    - Tag each box as red **Change** (what to alter or remove) or green **Keep** (what to preserve), with an optional short inline **Note** (`<= 200` chars).
    - Scrub or step frames with the Timeline transport (`Space`, `J`/`K`/`L`, `←`/`→`) while the overlay is open and drag/resize a box on another frame to add automatic linear keyframes, or click **Hide at fN** to mark temporary occlusions cleanly.
    - Use full keyboard and single-pointer controls on any Stage box: press **Enter** or **Space** to select a focused box, **Esc** to dismiss an open edge stepper or close the overlay, **Arrow** keys to nudge by `0.5%` (or resize a focused edge/corner handle by `0.5%`), **Shift+Arrow** and **PageUp** / **PageDown** for `5%` resizing, **Home** / **End** to jump a focused edge handle to its bounds, click any edge handle for single-pointer stepper buttons, and press **Delete** or **Backspace** to remove the selected box.
    - Drawn boxes persist on the patch (`patch.visual_boxes`, full Undo/Redo) without invalidating rendered takes until you lock pixels or re-render, and are immediately burned onto frames/video sent to **AI Assist** (never onto MiniMax H3 pixels).
2. **Try before locking — 1-click "Lock pixels outside Change boxes":** Test an unmasked AI-drafted patch first, or tick **Lock pixels outside Change boxes** (`patch.lock_to_boxes`, off by default) and set **Feather px** (`0`–`128` px, default `16`). Studio compiles your red **Change** box(es)—including multi-frame keyframes and occlusions, ignoring green **Keep** boxes—via `POST /h3c/patches/mask-from-boxes` into an immutable keyframed `patch.spatial_mask` under `output/h3_previews/`. Unchecking the toggle clears `spatial_mask` while keeping your drawn boxes intact. When removing an object with region lock enabled and `@chunk` still active, consider enabling **Allow major motion or lip-sync changes (drop `@chunk` video lock)** in **Settings** so `<Video 1>` does not re-draw the removed object inside the box.
3. **Advanced brush mask (optional freehand / PNG upload):** Expand **Advanced brush mask** inside the same card to paint freehand masks directly on Stage (**Edit brush mask on Stage** with **Brush**, **Eraser**, **Rectangle**, **Brush px**, and **Invert**) or click **Upload mask** to attach an existing grayscale PNG. Saving a custom painted or uploaded mask turns off `lock_to_boxes` so box edits never overwrite your hand-painted mask.
4. **Native 8-bit & 10-bit YUV compositing:** Diffusion still runs with H3's proven binary temporal recipe (zero extra ControlNet checkpoints required). During compositing, Studio blends the rendered patch over the base clip in native 4:2:0 YUV (`yuv420p` for SDR, `yuv420p10le` for HDR), multiplying the feathered spatial alpha by the temporal fade weight so every pixel outside the mask stays bit-identical to the base clip.
5. **Flattening:** Clips with an active spatial mask automatically use **GPU Flatten** (`Bake edits`) so the spatially composited frames receive a unified latent encode before downstream continuing clips carry from them.

## Comping takes, the edit tray, and Baking / Flattening

### The `Edits on Clip N` tray

Whenever a selected clip has patches or layered takes, a full-width collapsible **Edits on Clip N** tray appears directly beneath the Timeline track:

- **Original clip:** Click to return the Right Inspector to the clip itself.
- **Patch and take lanes:** Each patch shows its range bar, label, status, and an **SVG eye bypass toggle** for instant A/B comparison against the original clip. Click any bar to open it in the tabbed **Patch Inspector** (`Edit | Settings | Takes`).
- **Overlap & compositing rule:** Active (un-bypassed) full-frame video patches and audio-channel patches never overlap in time on the same channel. Active video patches with a non-null `spatial_mask` may overlap temporally and composite bottom-to-top in `box.patches` order (audio-channel overlap remains disallowed). Bypassed patches may overlap freely so you can keep competing ideas over the same frames; un-bypassing one automatically bypasses any conflicting overlapping active patch, DAW-style.
- **Tray header buttons:** **+ Layer take** opens the clip's **Takes** tab to add a comp lane; **Bake edits** flattens active edits into a single clip take; the collapse button folds the tray out of the way when you want more Timeline space.

### DAW-style take comping (`Add to Comp`) and `Promote to Clip`

- **Add to Comp:** Open a clip's **Takes** tab and click **Add to Comp** on any saved take to layer it over the marked `[In, Out]` range (or the full clip) as a `kind: "take"` patch—zero GPU render and zero file copy. Promoted take lanes stay active if you later switch the base take, and their backing `source_take` is automatically protected from Takes cleanup.
- **Promote to Clip:** In the Patch Inspector header bar, click **Promote to Clip** on any rendered patch or comped take to split the host clip cleanly at `[In, Out]` (using `source_take` for before/after spans) and turn the patch into its own standalone middle clip on the Timeline.

### Two-tier Baking / Flattening (`Bake edits`)

Click **Bake edits** in the `Edits on Clip N` tray to commit all active edits on the clip into a single first-class segment take with real H3 video and audio `.safetensors` latents. The previous base take is archived to `takes/` and `box.patches[]` clears cleanly (recoverable via **Takes** or [Checkpoints](../output/full-video-and-projects.md#checkpoints-and-autosave)).

Studio automatically selects the fastest lossless path and labels the button accordingly:

| Mode | Button label | When it runs | How it works |
| --- | --- | --- | --- |
| **Instant Flatten (CPU)** | **Bake edits (instant)** | All active spans align on the 17-frame grid with `Fade In = 0`, `Fade Out = 0`, normal playback (`speed == 1.0`, `reverse: false`), and no spatial masks, gain envelopes, freezes, or legacy layers (including a single full-clip unfaded, unmasked AI patch). | Stitches H3 `.safetensors` latents and media directly on CPU with zero VAE loss. |
| **GPU Flatten** | **Bake edits** | The comp includes retimed or reversed clips (`speed != 1.0`, `reverse: true`), active spatial masks (`spatial_mask`), edge fades, off-grid trims/spans, CPU Mute/Duck gain envelopes, a freeze hold, or legacy video layers. | Queues a short ComfyUI pass (~5 s) that encodes the composited video and audio through the VAEs so the flattened take stays a full first-class anchor for **Continue**, future patches, **H3 Continuity Protection** (passed through during flatten), and visual memory. |

!!! info "Unrendered-draft protection"
    Unrendered-draft blocking runs **first**—before legacy video layers, freeze holds, or retiming are evaluated. If an active (non-bypassed) AI patch on the clip has not been rendered yet, **Bake edits** stays disabled and names the draft patch. Render, bypass, or delete that draft first so unrendered work is never silently discarded.

## Unblocked Insertion Bridges and AI Draft Bridge

Insertion bridges no longer require an unedited, grid-exact clip on either side:

- **Works across edited clips:** You can insert a bridge between trimmed (`trim_in`/`trim_out`), razor-split (`source_take`), exact-length (dropped-frame), outdated (`kept`), patched, or stacked clips as long as each side has at least **5 visible frames** (and no [locked recording](../sound/dialogue.md#lock-a-recording) forbids adding time).
- **Automatic edge extraction:** On-grid intact edges slice latents directly with zero VAE re-encode; off-grid or faded/composited edges decode and encode the edge automatically through `H3C_Timeline.vae` (and `H3C_Timeline.audio_vae` when `carry_audio` is on).
- **Edge-stale indicators:** Bridges track fingerprints of both adjacent edges (`before_edge_digest`, `after_edge_digest`). If you trim or patch an edge next to a rendered bridge, the Bridge panel shows an **Edge stale · re-render** badge so you know when to update it.
- **AI Draft Bridge:** Inside **Continuity → Bridge**, click **AI Draft Bridge** to have your wired `Generate Text` node (or HTTP AI backend) inspect both clips' boundary frames and prompts (across **Continuation Insert**, **First-to-Last Insert**, and **In-Place Replace (0s)** modes) and propose a transition prompt. Like chunk AI Assist, it never auto-renders.

For zero-time cut transitions that keep total duration and locked audio intact, use **In-Place Replace (0s)** (`mode: "edit"`); legacy `mode: "replace"` bridges remain disabled—see [Joins and bridges](../continuity/joins-and-bridges.md#replacement-bridges).
