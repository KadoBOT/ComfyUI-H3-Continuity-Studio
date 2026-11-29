# The Studio tour

Press **Open Studio** on the Timeline node. The Studio fills the window in the **Magnetic Cut** workspace; the close icon at the top left returns to the graph, and **Esc** closes it (outside open popovers or dialogs). Compact action buttons use 1.5px stroke icons with names on hover or keyboard focus; rail items and inspector tabs keep crisp icons and labels.

[![The Studio](../assets/screens/studio-overview.png)](../assets/screens/studio-overview.png)

## Top bar

| Control | What it does |
| --- | --- |
| **✕** | Close the Studio. |
| *Project name and status* | The sequence name, clip count, length, and render state ("All 6 boxes are rendered."). |
| **Saved · Checkpoints ▾** | Shows debounced autosave status and opens the lightweight JSON [Checkpoints](../output/full-video-and-projects.md#checkpoints-and-autosave) popover (`Save checkpoint…`, restore, delete). |
| **Undo / Redo** | Step backward or forward through Timeline edits. |
| **History** | Open the list of edits and jump directly to any retained state. |
| **Download** | Save the assembled full video (enabled once every clip is rendered). |
| **Project settings** | Opens the Project Settings modal sheet: shared prompt & visual style (`ComboField`), [long continuing chain settings](../continuity/long-chains.md#in-the-studio), reusable **Still prompt conversion instructions**, duplicate, export/import project JSON, and **New project**. |

Conditional banners appear directly beneath the header only when active: a **Read-only** notice for Timelines requiring a newer version, a non-blocking **Saved draft differs from workflow** conflict banner (`Keep saved draft` / `Load from workflow`), and an **Activity** strip while rendering or running Story tasks.

## Left: collapsed 56px Icon Rail & contextual drawers

The Left Rail starts collapsed at **56px** so the video Stage stays dominant. Click any rail icon to slide open a **300px** contextual drawer (click its maximize button to expand wider, or click the rail icon again to collapse it) while the Stage remains visible:

| Drawer | Use it to |
| --- | --- |
| **Media** | Manage connected & uploaded [Pictures](../build/references.md) (`@imageN` toggle, replace, descriptions) and reusable **RefMods**. |
| **Story** | Author the living [Story brief & per-clip outline](../story/writer.md): premise, rules, story format (`ComboField`), idea images, AI source (**ComfyUI node** vs **API endpoint**), outline beats, and continuity notes. |
| **Cast** | Build and edit the [Story bible](../story/cast.md): characters, places, props, looks, voice clips, and reference image preparation. |
| **Audio** | Inspect audio lanes and timing cues on the Timeline. |
| **Text** | Inspect Whisper timed-text captions and styles. |
| **Stills** | Prepare and manage still frame guides across clips. |

!!! note "RefMods"
    RefMods are references stored as encoded H3 conditioning instead of pixels. The **Media** drawer lists them and needs the companion **ComfyUI-MiniMaxH3Mod** node pack (its numbered RefMod encoder); without it the drawer says to install it. They share the Timeline's reference slots, and a Timeline picture cannot take a RefMod's slot. This guide does not cover RefMods in depth.

## Centre: always-visible Stage

The **Stage** stays visible across desktop editing so you can watch the **Full video** (or **Video so far**), a single **Clip N take**, or **Compare** while adjusting beats, prompts, or seams. **Open in new tab**, **Pin moment for…**, and frame-picking controls sit directly above the video well.

## Right: flat 4-tab Contextual Inspector

The **320px** Right Inspector follows whatever you select on the Timeline — a **Clip**, a **Seam** (join/bridge pill), an **Audio** clip, a **Timed text** lane, or a multi-track **Overlap**:

[![Prompt tab](../assets/screens/clip-prompt.png){ width=240 }](../assets/screens/clip-prompt.png)
[![Settings tab](../assets/screens/clip-settings.png){ width=240 }](../assets/screens/clip-settings.png)

| Tab | Contents |
| --- | --- |
| **Write** | Clip **Beat (Story)** + `AI ▾` menu (`Expand beat`, `Rewrite clip`, `Update downstream`), **Clip prompt**, compact Length/Seed controls, full-width **Render clip N** button, and the 2-tier passive disclosure for [Structured cues & dialogue](../build/prompts.md) (all 37 MiniMax-H3 `SHOT_FIELDS` + structured sections). |
| **Guides** | First, Last, and timed-shot [frame guides](../build/frame-guides.md), plus Scene maps and Appearance plates. |
| **Takes** | Saved [takes](../continuity/takes.md), ratings, and the [continuity check](../continuity/check.md). |
| **Continuity** | [Visual memory](../continuity/visual-memory.md), join & bridge summary, FLF2VA + cached RefMods, and alternate video layers. |

Clicking any **Seam pill** between clips switches the Inspector directly to the **Join & Bridge** panel (join kind, `Join cue` `ComboField`, `Play join`, and bridge controls).

## Bottom: magnetic Timeline dock

[![The Timeline strip](../assets/screens/timeline-strip.png)](../assets/screens/timeline-strip.png)

The bottom dock defaults to **160px** (resizable via its top splitter) with a compact toolbar (**Render next**, **▶ Render**, **[+ Track ▾]** menu for Video / Audio / Timed text lanes, zoom `100%–1600%`):

- Each clip shows its number, length, render state, an optional **4px top guide bar** when frame guides exist, and a **Story changed** badge when an earlier beat was edited.
- Zero-width overlaid **Seam pills** sit directly on clip boundaries without shifting horizontal alignment against the ruler, audio waveforms, or timed-text cues. Click any Seam pill to edit the join or add a [bridge](../continuity/joins-and-bridges.md#bridges).
- Drag a clip's right edge to resize it, or click the trailing **+ Clip** button at the end of the track.
- **NLE shortcuts** (outside text fields): **Space** play/pause, **J / K / L** shuttle reverse / pause / forward, **← / →** step frame, **S** split at playhead, **Delete** remove clip, **Ctrl/Cmd+Z / Y** undo/redo.

## Mobile layout

On phones (`<= 600px`) and short landscape viewports, the workspace switches to a **5-tab bottom bar** (**Viewer | Clip | Media | Timeline | More**) with **44px** minimum touch targets and zero horizontal overflow. **Story**, **Cast**, **Audio**, **Text**, **Stills**, **Undo/Redo/History**, and **Project settings** are reachable under **More**.

## Undo, redo and history

Press **Undo** to reverse the last Timeline edit, or **Redo** to restore it. Outside a text field, **Ctrl+Z** (Mac: **Cmd+Z**) undoes; **Ctrl+Y** or **Ctrl+Shift+Z** (Mac: **Cmd+Shift+Z**) redoes. Text fields keep their own typing undo.

**History** lists named states such as *Add clip*, *Edit clip 2 prompt* and *Change width*. Select a row to restore that point, including all intervening edits. The current state is marked; later states remain available until you make a new edit, which replaces that later branch. Typing during one visit to a field is grouped as one edit, and a drag is one edit.

The latest **100 edits** are kept for each Timeline during the current session. Closing and reopening Studio keeps them; loading a different project, reloading the workflow or refreshing the page starts a new history. On a phone, the controls are under **More**.

History restores Timeline content (clips, beats, prompts, guides, Cast, pictures, references, audio and text) and the Timeline's size/context settings through normal debounced autosave. Story drawer updates applied to the Timeline are included. History does not cancel jobs, erase rendered files or recover permanently deleted files; live job receipts continue following the server.
