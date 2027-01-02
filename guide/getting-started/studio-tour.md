# The Studio tour

Press **Open Studio** on the Timeline node. The Studio fills the window in a classic 3-column layout (**Slots** on the left, Viewer / Storyboard / Story / Cast / References in the centre, Contextual Inspector on the right) above a full-width Timeline dock. The close icon at the top left returns to the graph, and **Esc** leaves open popovers, fields, or focus views before closing the Studio.

[![The Studio](../assets/screens/studio-overview.png)](../assets/screens/studio-overview.png)

## Top bar

| Control | What it does |
| --- | --- |
| **✕** | Close the Studio. |
| **Slots / Inspector toggles** | Show or hide the left **Slots** sidebar and right Contextual Inspector. |
| *Project name, story switcher and status* | The sequence name, quick switcher for saved projects in `h3c_projects/`, clip count, length, render state, and active seam warning count. |
| **Saved · Checkpoints ▾** | Shows debounced autosave status and opens the lightweight JSON [Checkpoints](../output/full-video-and-projects.md#checkpoints-and-autosave) controls, **Auto backups** (interval and retention), and pre-destructive **Safety snapshots**. |
| **Undo / Redo / History** | Step backward or forward through Timeline edits, or jump directly to any retained session state. |
| **AI Story / Write Story** | Quick-jump button in the Studio toolbar (and starter CTA in empty or single-blank-clip projects) that opens the **Story** tab to generate a full timed story and Cast with AI. Shown automatically when a text AI socket or External AI API is configured, or when saved Story data exists. |
| **+ Tools** | Compact header menu that holds optional workspace views (**Story**, **Cast**, **References**) while their sockets are unwired and empty. Each view promotes automatically into the main tab bar as soon as its socket connects or saved data appears, and **+ Tools** hides once all three are promoted. |
| **New project / Project settings / Download** | Start a fresh project, open Project Settings (shared prompt, [long continuing chain settings](../continuity/long-chains.md#in-the-studio), **Auto backups**, **Safety snapshots**, grouped **Project & Checkpoints** zones — **Backups & transfers**, **Advanced & maintenance**, and **Danger zone** — and still prompt conversion instructions), or download the full video. |

Conditional banners appear directly beneath the header only when active: a **Read-only** notice for Timelines requiring a newer version, a non-blocking **Saved draft differs from workflow** conflict banner (`Keep saved draft` / `Load from workflow`), a live **external update sync** notice, reversible **seam warnings** when a clip edit affects a following continuation, a **Model preflight** inline relink banner (**Relink All Suggested** and **Re-check & Render**) when workflow model loaders reference missing files, and an **Activity** strip while rendering or running Story tasks—including render-failure recovery actions (**Edit clip**, **Check models**, **Jump to failing node**, **Copy error**, and **Diagnostics**).

## Left: Slots sidebar

Lists connected and uploaded [Pictures](../build/references.md), audio references, video references, and reusable **Cached references** wired into the Timeline's graph slots so you can toggle, inspect, describe, or mention them (`@imageN`, `@audioN`, `@videoN`) while editing clips or patches, with a **Manage References** shortcut to open the full **References** workspace. On desktop starter workflows with zero connected references, the sidebar starts collapsed (with the top-bar **Slots** toggle ready whenever you want to open it, plus per-type **Reveal images**, **Reveal audio**, **Reveal video**, and **Reveal video audio** actions for unwired reference sockets) and opens automatically as soon as references connect unless you explicitly toggled it.

!!! note "Cached references (RefMods)"
    **Cached references** (RefMods) are references stored as encoded H3 conditioning instead of pixels. The **References** view lists them and needs the companion **ComfyUI-MiniMaxH3Mod** node pack (its numbered RefMod encoder); without it the view says to install it. They share the Timeline's reference slots, and a Timeline picture cannot take a cached reference's slot. This guide does not cover cached references in depth.

## Centre: Viewer, Storyboard, Story, Cast, and References

Top tabs switch the centre workspace while the Timeline dock and its transport bar remain visible along the bottom. **Viewer** and **Storyboard** are always visible; **Story**, **Cast**, and **References** start tucked inside the compact **+ Tools** popover on unwired starter workflows and promote automatically to the main tab bar when their sockets connect (or External AI is configured for **Story**) or when saved data is present:

| View | Use it to |
| --- | --- |
| **Viewer** | Watch the **Full video** (or **Video so far**), the selected **Clip take**, a rendered **Bridge** (`Bridge → Clip N`), **Compare A/B**, or live denoising previews (with **Stop** and a **PiP** pop-out button to keep watching while editing other tabs), plus viewer zoom/pan, framing guides, a collapsible docked **Scopes** drawer (Waveform, RGB Parade, Histogram, Vectorscope, and Quad in Sequence and Compare views), **Open in new tab**, **Download**, and **Pin moment for…**. |
| **Storyboard** | Review and arrange every clip in a scene-grouped shot-card grid with incoming/outgoing thumbnails, join controls, drag or button reordering, inline prompt editing, and click-to-play video previews while keeping the right Inspector synced. |
| **Story** | Write a full timed story with AI (**Write Full Story**) or work stage-by-stage with duration/pacing controls, creative brief, synced visual style, idea images, editable [Outline beats, continuity notes, and checkpoints](../story/writer.md) (`Brief | Outline | Continuity | Checkpoints`), and configure the AI provider (**ComfyUI Generate Text node** vs **External AI service**), **Thinking** effort, and **Chunk AI media mode**. |
| **Cast** | Generate, extract, or sync Cast entries with the **AI Cast Director** and edit the [Cast Entity Registry](../story/cast.md): characters, places, props, visual style, looks, voice clips, and AI field assist, with a **Prepare references** shortcut to the **References** workspace. |
| **References** | Unified reference workspace with sub-tabs for **Prepare** (reusable reference image preparation), **Pictures** (uploaded Timeline pictures), and **Cached references** (`Prepare | Pictures | Cached references`), plus a **Graph Slots** toggle for the left sidebar. |

### Storyboard view

Open **Storyboard** from the **Storyboard** tab in the top workspace bar, the **Storyboard view** (2×2 grid) icon button beside **Expand timeline** in the bottom Timeline toolbar, or **More → Storyboard** on mobile. Click **Viewer** (or **Back to Viewer** on mobile, or toggle **Storyboard view** off) to return to the player. Cards are grouped by scene chapters and stay synced with both the right **Contextual Inspector** and the bottom Timeline strip.

- **Filter and add clips:** Filter the grid by **All**, **Flagged**, **Unrendered**, or **Disabled** in the Storyboard header, combine with dynamic **clip color** filter chips (populated automatically from colors assigned in the sequence), or click **+ Add Clip** to append a new shot.
- **Clip status, color, and track parity:** Each card displays a two-row header (clip number, join badge, health status, **Disabled** badge/dimming when disabled, and compact video track badges such as `V1`, `V2`, or `V1+N` on multi-track or stacked sequences, with full unclipped start timecode and duration on row 2) plus a top color accent stripe when a clip color label is set.
- **Select and inline preview:** Click a shot card to select it in the Inspector and Timeline. On rendered clips, click **Play** / **Stop** in the card control bar beside the join selector (or hover the thumbnail stage on desktop) to play an inline video preview (respecting non-destructive trim, speed, reverse, and stacked video rules; playback stops automatically when you play another card, leave Storyboard view, switch mobile tabs, switch projects, or close Studio). If a preview fails to load, the boundary stills stay restored with an inline error notice and **Retry** button.
- **Join mode selector:** Change a clip's join between **Continue**, **Cut**, and **New Scene** (or keep **Transition** when already configured); **Continue** is disabled on Clip 1 and after multi-video stacks, and downstream clips are marked outdated when affected.
- **Reorder shots:** Drag and drop cards—or click **Move Clip N earlier** / **Move Clip N later**—to reorder clips with full Undo/Redo history, marker reconciliation, and stack-to-Cut safety.
- **Insert, duplicate, and delete:** Use **Add clip after Clip N** (`+`), **Duplicate Clip N**, and **Delete Clip N** on any card to insert a following shot, copy a shot with a new seed, or remove it.
- **Inline prompt editing & structured prompt protection:** Edit raw-text clip prompts directly inside the card. Clips using structured prompts (`prompt_spec`) show a **Structured Prompt** badge and read-only summary with **Edit in Inspector** (to edit structured fields in the right Inspector) and **Flatten to Raw Text**, which asks for explicit confirmation (**Flatten to Raw Text** / **Keep Structured**) before compiling structured sections into raw text and removing structured fields, so structured prompts are never overwritten silently.
- **Read-only and draft guards:** Card editing controls disable automatically with a status banner when the Timeline is read-only, prompt drafts have not been applied, or a render lock is active.

### Viewer zoom, pan, and framing guides

Across the **Viewer**'s video modes—sequential **Full video / Video so far**, **Compare A/B**, and single-clip **Clip take**, **Bridge**, and **Patch** views—two local-only view selectors appear in the player control bar. They affect only your on-screen preview and never crop, scale, or burn guides into rendered clips or exported videos:

- **Fit and numeric zoom:** Pick **Fit (100%)**, **50%**, **150%**, **200%**, or **400%** from the **Viewer zoom** selector, or scroll the mouse wheel over the viewer stage for continuous zoom between **50%** (`0.5×`) and **400%** (`4×`) (intermediate values appear as a rounded percentage in the selector). **Fit (100%)** fits the entire video inside the stage (`object-fit: contain`), and numeric percentages scale relative to that fitted frame rather than 1:1 source pixels (`100%` normalizes to **Fit (100%)**). Zooming to **Fit (100%)** or below (`<= 100%`) re-centers pan automatically.
- **Pan and reset gestures:** While zoomed above **Fit (100%)**, drag on the viewer stage with the primary pointer button to pan within the scaled video's rendered bounds (panning stays clamped across letterboxed/pillarboxed aspect ratios, stage resizes, and clip swaps; in **Compare**, both panes zoom and pan in lockstep while the split-wipe divider remains independently draggable). Drags of `4px` or more suppress accidental stage click actions (such as play/pause or Compare wipe jump / A/B flip). **Double-click** the viewer stage—or choose **Fit (100%)**—to reset zoom and pan.
- **Framing guides:** Pick **Guides: Off**, **Rule of Thirds** (3×3 grid), **Safe 90/80** (90% Action Safe + 80% Title Safe boxes), or **Crosshair** (center axes and reticle) from the **Framing guides** selector. The non-blocking SVG overlay tracks the rendered video's `object-fit: contain` frame across aspect-ratio changes, stage resizes, per-pane Compare side-by-side layouts, and fullscreen transitions, and transforms with the video when zoomed or panned.
- **Saved layout:** Studio saves your **Viewer zoom** and **Framing guides** choices locally in browser `localStorage` (`h3cx-layout`, alongside panel layout preferences), shares them across Sequence, Compare, and single-clip Take, Bridge, and Patch views, and restores them when you reopen Studio. Pan position is session-only and resets to center when reopening. If browser storage is unavailable or contains invalid values, Studio falls back to **Fit (100%)** and **Guides: Off**.
- **Scope and overlay limits:**
    - Zoom, pan, and framing guides are available across sequential **Full video / Video so far**, **Compare A/B** (Split Wipe, Side-by-side, and Flip), and single-clip **Clip take**, **Bridge**, and **Patch** views. Only live denoising previews remain unzoomed.
    - Opening an interactive stage overlay (the Patch spatial mask editor or stage box annotations) resets viewer zoom to **Fit (100%)** and temporarily blocks zoom, pan, and double-click reset so drawn coordinates stay aligned with the frame.
    - Passive stage mask previews hide automatically while the viewer is zoomed or panned away from **Fit (100%)** and reappear as soon as you reset to **Fit (100%)**.

### Viewer scopes drawer

In sequential **Full video / Video so far** and **Compare A/B** views, click **Scopes** in the viewer control bar to toggle a collapsible docked Rec. 709 telemetry drawer beneath the stage (closed by default with zero background sampling until opened):

- **Scope modes:** Switch between **Waveform** (0–100 IRE luma), **Parade** (R/G/B 0–100 IRE), **Histogram** (RGB + luma with live **Clip Hi** / **Clip Lo** percentages), **Vectorscope** (Rec. 709 `R`/`Mg`/`B`/`Cy`/`G`/`Yl` 75% targets and skin-tone I-line), and **Quad** (2×2 simultaneous view), and adjust **Trace** brightness to inspect faint signal detail.
- **Compare A/B source selector:** In **Compare A/B**, switch scopes between paired **A + B** columns, **Take A**, or **Take B**—staying synced with **Swap**, **Flip** layout, and **Lead-in** pre-roll across the cut. Your open state, mode, trace brightness, and source selection persist locally in browser `localStorage`.

## Right: Contextual Inspector

The Right Inspector follows whatever you select on the Timeline — a **Clip**, a **Patch**, an **Audio** lane clip, a **Timed text** lane, or a multi-track **Overlap**:

[![Clip tab](../assets/screens/clip-prompt.png){ width=240 }](../assets/screens/clip-prompt.png)
[![Continuity tab](../assets/screens/clip-settings.png){ width=240 }](../assets/screens/clip-settings.png)

When inspecting a **Clip**, five tabs organize its controls:

| Tab | Contents |
| --- | --- |
| **Clip** | Compact editable **Story Beat**, **Moodboards** / **Save Moodboard** [visual style moodboards](../build/prompts.md#visual-style-moodboards-and-prompt-presets), Sections or raw-text [clip prompt](../build/prompts.md), **Revise clip with AI** (with **Allow AI to create/update Cast**), shared reference chips, and **Takes (1–6)** + **Render clip N** in the clip header (plus **Play join** on continuing/cut joins). |
| **Continuity** | Length, **Exact length**, Seed, Join with previous clip, **Bridge** controls (**Insert bridge** + **AI Draft Bridge**), [Visual memory](../continuity/visual-memory.md), **LoRA overrides** (with per-row continuity weight badges and the **`Continuity weights:`** catalog chip strip), **+ Video** layers, and **First & Last Frame + Cached References**. |
| **Color** | Non-destructive per-clip primary color grading (**Exposure**, **Contrast**, **Saturation**, **Temperature**, **Tint**, **Lift / Gamma / Gain** RGB controls), `.cube` 3D LUT picker with **LUT Intensity**, **Bypass** toggle, **Copy / Paste / Reset grade**, and sequence-wide **Look LUT** with live WebGL2 viewer preview. |
| **Takes** | Saved [takes](../continuity/takes.md) with ratings, tags, **Compare A/B**, **Add to Comp** (`kind: "take"`), take switching, delete protection, and the [continuity check](../continuity/check.md). |
| **Still shots** | First, Last, and timed-shot [frame guides](../build/frame-guides.md), plus **Scene maps** ([Scene maps](../build/scene-maps.md)) and shot splitting. Hidden alongside the Stills toolbar controls when `still_image` is unwired and no stills exist, and promotes automatically when `still_image` connects, a still job is running, still data exists, or you jump directly into a frame guide (for example from Loop to start or the Expanded Composer). |

When inspecting a **Patch** (after clicking **Edit range**, **Audio**, **Fix frame**, or a patch bar in the edit tray), the Right Inspector switches to the tabbed **Patch Inspector** (`Edit | Settings | Takes`) with header actions (**← Clip N**, **Bypass**, **Promote to Clip**, **Delete Patch**), patch mode switcher (**Visual AI | Audio | Fix frame**), multi-turn **AI Assist**, and a sticky **Render patch** footer. See [Editing clips, patches, and audio](../build/video-editing.md).

When multiple clips are selected, the Right Inspector switches to the **Bulk Inspector**, where you can edit shared clip settings, apply bulk **Speed & reverse** retiming (presets, custom speed, reverse, **Preserve pitch**, and **Reset retime**, automatically skipping freeze-frame clips), assign or clear [clip color labels](../build/timeline.md#clip-color-labels-bulk-inspector-and-edit-index) (and **Copy / Paste Attributes** including **Speed & reverse**, **Color label**, and **Clip LoRAs**), manage **Clip LoRAs** with the same per-row continuity LoRA verification badges (`Verified`, `Local`, `Unverified`, `External · Not installed`, `Missing`) as the Clip **Continuity** tab, and use **Moodboards** (**Apply Moodboard (N clips)**) to apply a saved [visual style moodboard](../build/prompts.md#visual-style-moodboards-and-prompt-presets) across all selected clips in one step. Continuity weight status badges from `GET /h3c/loras` appear in three Studio surfaces: **Project settings → Long continuing chains** (VAE calibrator badge), **Clip Continuity → LoRA overrides** (per-row badges and the interactive **`Continuity weights:`** chip strip for **Seam LoRA**, **Anti-burn LoRA**, and **Seam adapter** `h3_seam_transition_adapter_v1.safetensors`), and **Bulk Inspector → Clip LoRAs** (which mounts the same **`Continuity weights:`** chip strip with clickable detail popovers and **Add to selected clips** quick-add). See [Continuity weight status badges in Studio](../continuity/long-chains.md#continuity-weight-status-badges-in-studio) and [Training and continuity weights](../continuity/training-and-weights.md).

## Bottom: Timeline dock, transport bar, and edit tray

[![The Timeline strip](../assets/screens/timeline-strip.png)](../assets/screens/timeline-strip.png)

The bottom Timeline dock stays visible across every workspace tab and combines four stacked areas:

- **Persistent SVG transport & editing bar:** Playback and shuttle (**Rewind**, **−1f**, **Play/Pause**, **+1f**, **Fast forward**), clickable tabular 24 fps timecode readout (**Shift+T** for [inline timecode or frame jump](../build/video-editing.md#jumping-to-a-timecode-or-frame)), **Mark In / Out** + range badge + **Loop**, **Audio scrubbing** toggle (**Shift+S**) beside the stereo audio meter, and one-click editing tools (**Split clip**, **Branch clip**, **Freeze frame**, **Edit range**, **Audio**, **Fix frame**).
- **`24px` ruler with draggable playhead scrubber:** Click or drag anywhere on the ruler or playhead handle to scrub frame by frame across the unified playhead line; press **M** to place Timeline markers.
- **Video, Audio, and Timed text tracks:** Drag rendered clip edges to trim non-destructively (`Shift+Drag` to Slip or Slide), drag unrendered clip edges to resize, click **Seam** badges or diamonds to edit joins and bridges, or expand independent video lanes.
- **Collapsible `Edits on Clip N` tray:** Appears full-width below the Timeline whenever the selected clip has patches or comped takes, showing **Original clip**, colour-coded range bars with **SVG eye bypass toggles**, **+ Layer take**, and **Flatten clip** / **Flatten clip (instant)**. See [Editing clips, patches, and audio](../build/video-editing.md) for the full shortcut table and editing workflows.
- **Assistants menu & Command Palette:** Click **Assistants** in the shared Timeline toolbar (available in both Compact and Expanded Timeline) or press **Ctrl+/** (**Cmd+/** on Mac) to launch all eight workflow assistants (**Rough-Cut Advisor**, **Cutaway / B-Roll Assistant**, **Continuity Sheet**, **AI Continuity Doctor**, **Seam A/B Frame Inspector**, **Transcript Panel**, **Beat-Edit Controls**, and **Checkpoint Diff**) with contextual availability hints.
- **Storyboard view & Expanded Timeline:** Click the **Storyboard view** icon button beside **Expand timeline** to switch the centre stage to the scene-grouped [Storyboard view](#storyboard-view) shot-card grid, or click **Expand timeline** to switch to a full-screen multi-lane workspace with visual Memory wires, a nested `↳ Bridges` lane, inline playback, addable tracks, and live denoising PiP. Click any **Prompt** card in Expanded Timeline to edit shots, references, camera, and memory inside the Floating Composer—see [Expanded timeline and Composer](../build/expanded-timeline.md).

## Mobile layout

On phones (`<= 600px`) and short landscape viewports, the workspace switches to a **5-tab bottom bar** (**Viewer | Clip | Slots | Timeline | More**) with **44px** minimum touch targets and zero horizontal overflow. **Story**, **Cast**, **References**, **Storyboard** (with a **Back to Viewer** header pill), **Undo/Redo/History**, and **Project settings** remain reachable under **More**.

## Undo, redo and history

Press **Undo** to reverse the last Timeline edit, or **Redo** to restore it. Outside a text field, **Ctrl+Z** (Mac: **Cmd+Z**) undoes; **Ctrl+Y** or **Ctrl+Shift+Z** (Mac: **Cmd+Shift+Z**) redoes. Text fields keep their own typing undo.

**History** lists named states such as *Add clip*, *Edit clip 2 prompt* and *Change width*. Select a row to restore that point, including all intervening edits. The current state is marked; later states remain available until you make a new edit, which replaces that later branch. Typing during one visit to a field is grouped as one edit, and a drag is one edit.

The latest **100 edits** are kept for each Timeline during the current session. Closing and reopening Studio keeps them; loading a different project, reloading the workflow or refreshing the page starts a new history. On a phone, the controls are under **More**.

History restores Timeline content (clips, beats, prompts, guides, Cast, pictures, references, audio and text) and the Timeline's size/context settings through normal debounced autosave. Story and Cast updates applied to the Timeline are included. History does not cancel jobs, erase rendered files or recover permanently deleted files; live job receipts continue following the server.
