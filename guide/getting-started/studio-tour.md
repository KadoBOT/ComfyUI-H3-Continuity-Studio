# The Studio tour

Press **Open Studio** on the Timeline node. The Studio fills the window in a classic 3-column layout (**Slots** on the left, Viewer / Story / Cast / References in the centre, Contextual Inspector on the right) above a full-width Timeline dock. The close icon at the top left returns to the graph, and **Esc** leaves open popovers, fields, or focus views before closing the Studio.

[![The Studio](../assets/screens/studio-overview.png)](../assets/screens/studio-overview.png)

## Top bar

| Control | What it does |
| --- | --- |
| **✕** | Close the Studio. |
| **Slots / Inspector toggles** | Show or hide the left **Slots** sidebar and right Contextual Inspector. |
| *Project name, story switcher and status* | The sequence name, quick switcher for saved projects in `h3c_projects/`, clip count, length, render state, and active seam warning count. |
| **Saved · Checkpoints ▾** | Shows debounced autosave status and opens the lightweight JSON [Checkpoints](../output/full-video-and-projects.md#checkpoints-and-autosave) controls. |
| **Undo / Redo / History** | Step backward or forward through Timeline edits, or jump directly to any retained session state. |
| **AI Story / Write Story** | Quick-jump button in the Studio toolbar (and starter CTA in empty or single-blank-clip projects) that opens the **Story** tab to generate a full timed story and Cast with AI. Shown automatically when a text AI socket or External AI API is configured, or when saved Story data exists. |
| **+ Tools** | Compact header menu that holds optional workspace views (**Story**, **Cast**, **References**) while their sockets are unwired and empty. Each view promotes automatically into the main tab bar as soon as its socket connects or saved data appears, and **+ Tools** hides once all three are promoted. |
| **New project / Project settings / Download** | Start a fresh project, open Project Settings (shared prompt, [long continuing chain settings](../continuity/long-chains.md#in-the-studio), project export/import/duplicate, checkpoints, and still prompt conversion instructions), or download the full video. |

Conditional banners appear directly beneath the header only when active: a **Read-only** notice for Timelines requiring a newer version, a non-blocking **Saved draft differs from workflow** conflict banner (`Keep saved draft` / `Load from workflow`), a live **external update sync** notice, reversible **seam warnings** when a clip edit affects a following continuation, and an **Activity** strip while rendering or running Story tasks.

## Left: Slots sidebar

Lists connected and uploaded [Pictures](../build/references.md), audio references, video references, and reusable **Cached references** wired into the Timeline's graph slots so you can toggle, inspect, describe, or mention them (`@imageN`, `@audioN`, `@videoN`) while editing clips or patches, with a **Manage References** shortcut to open the full **References** workspace. On desktop starter workflows with zero connected references, the sidebar starts collapsed (with the top-bar **Slots** toggle ready whenever you want to open it, plus an inline **Reveal references socket** button in the empty state) and opens automatically as soon as references connect unless you explicitly toggled it.

!!! note "Cached references (RefMods)"
    **Cached references** (RefMods) are references stored as encoded H3 conditioning instead of pixels. The **References** view lists them and needs the companion **ComfyUI-MiniMaxH3Mod** node pack (its numbered RefMod encoder); without it the view says to install it. They share the Timeline's reference slots, and a Timeline picture cannot take a cached reference's slot. This guide does not cover cached references in depth.

## Centre: Viewer, Story, Cast, and References

Top tabs switch the centre workspace while the Timeline dock and its transport bar remain visible along the bottom. **Viewer** is always visible; **Story**, **Cast**, and **References** start tucked inside the compact **+ Tools** popover on unwired starter workflows and promote automatically to the main tab bar when their sockets connect (or External AI is configured for **Story**) or when saved data is present:

| View | Use it to |
| --- | --- |
| **Viewer** | Watch the **Full video** (or **Video so far**), the selected **Clip take**, a rendered **Bridge** (`Bridge → Clip N`), **Compare with active take**, or live denoising previews (with **Stop** and a **PiP** pop-out button to keep watching while editing other tabs), plus viewer zoom/pan and framing guides (full-sequence player), **Open in new tab**, **Download**, and **Pin moment for…**. |
| **Story** | Write a full timed story with AI (**Write Full Story**) or work stage-by-stage with duration/pacing controls, creative brief, synced visual style, idea images, editable [Outline beats, continuity notes, and checkpoints](../story/writer.md) (`Brief | Outline | Continuity | Checkpoints`), and configure the AI provider (**ComfyUI Generate Text node** vs **External AI service**), **Thinking** effort, and **Chunk AI media mode**. |
| **Cast** | Generate, extract, or sync Cast entries with the **AI Cast Director** and edit the [Cast Entity Registry](../story/cast.md): characters, places, props, visual style, looks, voice clips, and AI field assist, with a **Prepare references** shortcut to the **References** workspace. |
| **References** | Unified reference workspace with sub-tabs for **Prepare** (reusable reference image preparation), **Pictures** (uploaded Timeline pictures), and **Cached references** (`Prepare | Pictures | Cached references`), plus a **Graph Slots** toggle for the left sidebar. |

### Viewer zoom, pan, and framing guides

When the **Viewer** is showing the sequential **Full video** (or **Video so far**), two local-only view selectors appear in the player control bar alongside playback and frame capture. They affect only your on-screen preview and never crop, scale, or burn guides into rendered clips or exported videos:

- **Fit and numeric zoom:** Pick **Fit (100%)**, **50%**, **150%**, **200%**, or **400%** from the **Viewer zoom** selector, or scroll the mouse wheel over the viewer stage for continuous zoom between **50%** (`0.5×`) and **400%** (`4×`) (intermediate values appear as a rounded percentage in the selector). **Fit (100%)** fits the entire video inside the stage (`object-fit: contain`), and numeric percentages scale relative to that fitted frame rather than 1:1 source pixels (`100%` normalizes to **Fit (100%)**). Zooming to **Fit (100%)** or below (`<= 100%`) re-centers pan automatically.
- **Pan and reset gestures:** While zoomed above **Fit (100%)**, drag on the viewer stage with the primary pointer button to pan within the scaled video's rendered bounds (panning stays clamped across letterboxed/pillarboxed aspect ratios, stage resizes, and clip swaps). Drags of `4px` or more suppress the stage click-to-play/pause toggle so panning does not accidentally start or pause playback. **Double-click** the viewer stage—or choose **Fit (100%)**—to reset zoom and pan.
- **Framing guides:** Pick **Guides: Off**, **Rule of Thirds** (3×3 grid), **Safe 90/80** (90% Action Safe + 80% Title Safe boxes), or **Crosshair** (center axes and reticle) from the **Framing guides** selector. The non-blocking SVG overlay tracks the rendered video's `object-fit: contain` frame across aspect-ratio changes, stage resizes, and fullscreen transitions, and transforms with the video when zoomed or panned.
- **Saved layout:** Studio saves your **Viewer zoom** and **Framing guides** choices locally in browser `localStorage` (`h3cx-layout`, alongside panel layout preferences) and restores them when you reopen Studio. Pan position is session-only and resets to center when reopening. If browser storage is unavailable or contains invalid values, Studio falls back to **Fit (100%)** and **Guides: Off**.
- **Scope and overlay limits:**
    - Zoom, pan, and framing guides are available in the sequential **Full video / Video so far** player only—not in single **Clip take**, **Bridge**, **Compare with active take**, or live denoising previews.
    - Opening an interactive stage overlay (the Patch spatial mask editor or stage box annotations) resets viewer zoom to **Fit (100%)** and temporarily blocks zoom, pan, and double-click reset so drawn coordinates stay aligned with the frame.
    - Passive stage mask previews hide automatically while the viewer is zoomed or panned away from **Fit (100%)** and reappear as soon as you reset to **Fit (100%)**.

## Right: Contextual Inspector

The Right Inspector follows whatever you select on the Timeline — a **Clip**, a **Patch**, an **Audio** lane clip, a **Timed text** lane, or a multi-track **Overlap**:

[![Clip tab](../assets/screens/clip-prompt.png){ width=240 }](../assets/screens/clip-prompt.png)
[![Continuity tab](../assets/screens/clip-settings.png){ width=240 }](../assets/screens/clip-settings.png)

When inspecting a **Clip**, four tabs organize its controls:

| Tab | Contents |
| --- | --- |
| **Clip** | Compact editable **Story Beat**, Sections or raw-text [clip prompt](../build/prompts.md), **Revise clip with AI** (with **Allow AI to create/update Cast**), shared reference chips, and **Takes (1–6)** + **Render clip N** in the clip header (plus **Play join** on continuing/cut joins). |
| **Continuity** | Length, **Exact length**, Seed, Join with previous clip, **Bridge** controls (**Insert bridge** + **AI Draft Bridge**), [Visual memory](../continuity/visual-memory.md), **+ Video** layers, and **First & Last Frame + Cached References**. |
| **Takes** | Saved [takes](../continuity/takes.md) with ratings, tags, **Add to Comp** (`kind: "take"`), take switching, delete protection, and the [continuity check](../continuity/check.md). |
| **Still shots** | First, Last, and timed-shot [frame guides](../build/frame-guides.md), plus **Scene maps** ([Scene maps](../build/scene-maps.md)) and shot splitting. Hidden alongside the Stills toolbar controls when `still_image` is unwired and no stills exist, and promotes automatically when `still_image` connects, a still job is running, still data exists, or you jump directly into a frame guide (for example from Loop to start or the Expanded Composer). |

When inspecting a **Patch** (after clicking **Edit range**, **Audio**, **Fix frame**, or a patch bar in the edit tray), the Right Inspector switches to the tabbed **Patch Inspector** (`Edit | Settings | Takes`) with header actions (**← Clip N**, **Bypass**, **Promote to Clip**, **Delete Patch**), patch mode switcher (**Visual AI | Audio | Fix frame**), multi-turn **AI Assist**, and a sticky **Render patch** footer. See [Editing clips, patches, and audio](../build/video-editing.md).

## Bottom: Timeline dock, transport bar, and edit tray

[![The Timeline strip](../assets/screens/timeline-strip.png)](../assets/screens/timeline-strip.png)

The bottom Timeline dock stays visible across every workspace tab and combines four stacked areas:

- **Persistent SVG transport & editing bar:** Playback and shuttle (**Rewind**, **−1f**, **Play/Pause**, **+1f**, **Fast forward**), tabular 24 fps timecode readout, **Mark In / Out** + range badge + **Loop**, and one-click editing tools (**Split clip**, **Branch clip**, **Freeze frame**, **Edit range**, **Audio**, **Fix frame**).
- **`24px` ruler with draggable playhead scrubber:** Click or drag anywhere on the ruler or playhead handle to scrub frame by frame across the unified playhead line; press **M** to place Timeline markers.
- **Video, Audio, and Timed text tracks:** Drag rendered clip edges to trim non-destructively (`Shift+Drag` to Slip or Slide), drag unrendered clip edges to resize, click **Seam** badges or diamonds to edit joins and bridges, or expand independent video lanes.
- **Collapsible `Edits on Clip N` tray:** Appears full-width below the Timeline whenever the selected clip has patches or comped takes, showing **Original clip**, colour-coded range bars with **SVG eye bypass toggles**, **+ Layer take**, and **Bake edits** / **Bake edits (instant)**. See [Editing clips, patches, and audio](../build/video-editing.md) for the full shortcut table and editing workflows.
- **Full-Screen Expanded Timeline & Floating Composer:** Click the **Expand timeline** icon button beside the Zoom controls to open Expanded view across the full Studio width (above both the left and right sidebars) while remembering its own zoom level (or choosing a comfortable default showing most clips when unset). Expanded view shares the compact dock's `68px` sticky left rail across a collapsible unified **Memory** lane directly above **Video** (**Scene**, **End of prev**, **Cast**, and **Pinned moment**) that takes zero vertical space when no backward link is active, hover-revealed top-edge clip **connector handles** for dragging visual memory links directly between clips (opening a visual mode picker with mini SVG schematics), a dedicated nested **`↳ Bridges`** sub-lane directly under the **Video** lane for all bridge modes (`In-Place Replace (0s)`, `First-to-Last Insert`, `Continuation Insert`, and bypassed), seam **Join** pills (`Extend`, `Cut`, `New scene`), inline card playback, hover edge trim/resize handles, ruler markers, opt-in **Edits** and **Text** strips, a compact **Prompt** preview lane (`Action | Beat | Summary | Dialogue`), interactive addable empty lanes (**+ Video lane**, **+ Audio lane**, **+ Text lane** with drag-and-drop support), and a sticky bottom **Add lane** footer bar. Clicking any prompt card opens a unified floating **Composer** (`Single prompt` or `Sections` via a single grouped `Section` dropdown + `Advanced` switch) featuring `40×40` plugged reference thumbnails + `+` plug button, an inline take stepper (`< Take N of M >`), borderless prompt editing, inline borderless chips (length in seconds, **Camera**, plain-English **Remembers** with visual mode diagrams and inline **Pinned moments**, `1..6` takes, **More ▾**, and **Generate clip N** / **Try again**), and an inline **More ▾** drawer for **Seed**, **How it starts** / **Bridge**, **Starts on picture** / **Ends on picture** (**Generate one in Classic** + **First & Last Frame + Cached References**), **Plugged in** roles, multi-video switch controls, and collapsible **Something's not right** one-click remedies. Click **Viewer** (or **Minimize timeline**, or press **Esc**) to return to the video Viewer and compact dock, or jump directly to **Story**, **Cast**, or **References**. While clips or bridges are rendering, Expanded view streams live denoising previews on the top banner, active card, and open Composer (hover to enlarge, or click to pin a floating, draggable **Studio Live PiP** window that auto-follows active renders across every Studio tab with **Viewer** jump and **Stop** controls).

## Mobile layout

On phones (`<= 600px`) and short landscape viewports, the workspace switches to a **5-tab bottom bar** (**Viewer | Clip | Slots | Timeline | More**) with **44px** minimum touch targets and zero horizontal overflow. **Story**, **Cast**, **References**, **Undo/Redo/History**, and **Project settings** remain reachable under **More**.

## Undo, redo and history

Press **Undo** to reverse the last Timeline edit, or **Redo** to restore it. Outside a text field, **Ctrl+Z** (Mac: **Cmd+Z**) undoes; **Ctrl+Y** or **Ctrl+Shift+Z** (Mac: **Cmd+Shift+Z**) redoes. Text fields keep their own typing undo.

**History** lists named states such as *Add clip*, *Edit clip 2 prompt* and *Change width*. Select a row to restore that point, including all intervening edits. The current state is marked; later states remain available until you make a new edit, which replaces that later branch. Typing during one visit to a field is grouped as one edit, and a drag is one edit.

The latest **100 edits** are kept for each Timeline during the current session. Closing and reopening Studio keeps them; loading a different project, reloading the workflow or refreshing the page starts a new history. On a phone, the controls are under **More**.

History restores Timeline content (clips, beats, prompts, guides, Cast, pictures, references, audio and text) and the Timeline's size/context settings through normal debounced autosave. Story and Cast updates applied to the Timeline are included. History does not cancel jobs, erase rendered files or recover permanently deleted files; live job receipts continue following the server.
