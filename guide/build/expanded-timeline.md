# Expanded timeline and Composer

Click the **Expand timeline** icon button beside the Zoom controls in the Timeline toolbar to switch to full-screen **Expanded Timeline** mode across the full Studio width (above both sidebars). Expanded mode remembers its own zoom level independently of the compact dock.

[![Full-screen Expanded Timeline showing the Memory lane, Video lane, nested Bridges lane, Prompt lane, and Audio lane](../assets/screens/expanded-timeline.png)](../assets/screens/expanded-timeline.png)

Click **Viewer** (or **Minimize timeline**, or press ++esc++) to return to the video Viewer and compact strip, or jump straight to **Story**, **Cast**, or **References** from the top tab bar.

## Lane layout at a glance

Expanded view shares the compact dock's `68px` sticky left rail across five stacked areas:

| Lane | What it shows and lets you do |
| --- | --- |
| **Memory** *(collapsible, above Video)* | Draws clickable visual-memory wire pills (**Scene**, **End of prev**, **Cast**, and **Pinned moment**) connecting each clip back to its source clips. Switch between **`On selection`**, **`All`**, and **`Off`** in the toolbar; takes zero vertical height when no backward link is active. |
| **Video** | Displays clip cards with inline playback, optional top [color label](timeline.md#clip-color-labels-bulk-inspector-and-edit-index) bars (assign or clear via right-click or the contextual **More** menu), hover edge trim/resize handles (drag a rendered clip's edge past its bounds for [Generative Extend](video-editing.md#bidirectional-generative-extend)), multi-video layer cards, clickable **`Disabled`** and pending **`Extend`** badges, clickable seam **Join** pills (**Extend**, **Cut**, **New scene**), and a header **padlock** toggle to [lock or unlock the lane](timeline.md#locking-video-audio-and-text-lanes). |
| **`↳ Bridges`** *(nested under Video)* | Dedicated sub-lane showing every bridge aligned under its seam—**In-Place Replace (0s)**, **First-to-Last Insert**, **Continuation Insert**, and bypassed bridges—with inline playback and click-to-edit controls. |
| **Prompt** | Compact scannable prompt cards switched between **Action**, **Beat**, **Summary**, and **Dialogue**. Clicking any card opens the Floating Composer. |
| **Audio, Edits, Text & Addable lanes** | Shows audio waveforms with live gain/fade curves, lane-header **M** (Mute), **S** (Solo), **+◆** ([playhead volume keyframe](../sound/audio.md#volume-keyframe-automation)), and **padlock** lock toggles in the `68px` audio rail, optional **Edits** and **Text** strips, interactive empty lanes (**+ Video lane**, **+ Audio lane**, **+ Text lane** with drag-and-drop), and a sticky bottom **Add lane** footer bar. Press ++alt+l++ to toggle lock on the selected lane; locked lanes block edits while keeping selection, playback, and **M**/**S** auditioning available. |

## Connecting visual memory directly on the timeline

You can inspect or wire [Visual memory](../continuity/visual-memory.md) without leaving Expanded view:

- **Inspect existing links:** Set the Memory filter to **`On selection`** to isolate the active clip's links, or **`All`** to audit the whole sequence. Click any wire pill to jump to or adjust that memory link.
- **Drag to link two clips:** Hover the top edge of any clip card to reveal its **connector handle**, then drag to another clip. Studio opens an illustrated mode picker with mini SVG schematics and frame presets so you can pick the memory type in one click.

## Editing clips in the Floating Composer

Click any card in the **Prompt** lane to open the unified **Floating Composer** directly over the timeline—no sidebar switching required. Clicking another clip's Prompt card retargets the open Composer cleanly, and you can drag the Composer header anywhere in the viewport.

[![The Floating Composer opened over Expanded Timeline for Clip 2, showing plugged references, shot tags, borderless prompt editing, and inline camera and memory chips](../assets/screens/expanded-composer.png)](../assets/screens/expanded-composer.png)

### Core Composer controls

- **Mode & shots:** Toggle between **Single prompt** and **Sections** (using one grouped **Section** dropdown plus the **Advanced** switch), and switch between `[Shot N]` pills directly above the text box.
- **Plugged references (`40×40`):** See every active reference thumbnail and audio chip at the top of the card, or click **`+`** to plug in another picture, Cast member, or audio slot.
- **Take stepper:** Cycle saved takes inline with **`< Take N of M >`** right in the header.
- **Borderless inline chips:** Adjust clip **Length** (in seconds), **Camera** (opens the [Visual Camera Picker](prompts.md#visual-camera-framing-movement-picker)), plain-English **Remembers** (with visual mode diagrams and inline **Pinned moments**), and **Takes (`1..6`)**, then click **Generate clip N** (or **Try again**).

### The `More ▾` drawer

Expand **`More ▾`** at the bottom-left of the Composer when you need deeper clip settings without leaving Expanded view:

- **Seed & joins:** Edit **Seed**, **How it starts**, and **Bridge** settings.
- **Frame guides & FLF2VA:** Assign **Starts on picture** / **Ends on picture**, click **Generate one in Classic**, or toggle **First & Last Frame + Cached References**.
- **Plugged-in roles & multi-video:** Tune reference retention roles and multi-video layer switches.
- **Something's not right:** Expand collapsible one-click remedies for common continuity, framing, or render issues.

## Disabling and re-enabling clips

You can disable clips non-destructively in Expanded Timeline to skip them during playback and delivery while keeping their prompts, takes, and edits intact (every toggle records an undo step):

- **Selection-bar toggle (`Disable` / `Enable`):** Select one or more clips and click **Disable** (or **Enable** when disabled) in the top contextual selection bar. On narrower viewports, the same action is mirrored in the **`More`** overflow menu. With multiple clips selected, the button shows **`Disable (N)`** / **`Enable (N)`**: toggling a mixed selection disables all selected clips, and toggling an all-disabled selection re-enables them.
- **Interactive `Disabled` thumbnail badge:** Disabled clips display a dashed **`Disabled`** pill on their **Video** lane thumbnail. On editable timelines, click the badge to re-enable that clip immediately without switching back to the compact dock.
- **Scoped ++d++ shortcut:** While Expanded Timeline is open, ++d++ targets only the active Expanded Timeline selection—muting or unmuting a selected audio clip in the **Audio** lane, bypassing or re-enabling a selected bridge in **`↳ Bridges`**, or toggling disable/enable on the selected clip(s). It never falls through to a previously inspected compact-dock patch or audio item, and does nothing when the timeline is deselected.
- **Shortcut modes:** Tooltip and hint copy in Expanded Timeline (as well as the compact **Clip enabled** row) follows Studio's character-key shortcut setting: **Single key** shows ++d++, **Require Alt+Shift** shows ++alt+shift+d++, and **Off** omits character-key hints while keeping pointer buttons active.
- **Read-only timelines and unsaved prompt drafts:** On read-only timelines (such as timelines requiring newer features), the **Disable** / **Enable** button is disabled, ++d++ is ignored, and the **`Disabled`** thumbnail badge renders as a static, non-interactive indicator without shortcut copy. While unapplied prompt drafts block timeline edits, the selection-bar toggle, **`Disabled`** badge button, and ++d++ shortcut stay disabled until drafts are applied or discarded.

## Multi-select, Bulk Inspector drawer, and per-track moves

You can select, bulk-edit, and reorder multiple clips directly inside Expanded Timeline without switching back to the compact dock:

- **Selecting multiple clips:** ++shift++-click a range or ++ctrl++/++cmd++-click individual clip cards to select two or more clips (on a single track or across tracks in Track Mode). Entering multi-select closes any open single-clip Floating Composer, switches the selection bar's primary **Edit** button to **Bulk Edit**, and disables single-clip-only actions such as **`+ Video`** until you return to a single clip. Click **Deselect** or make an unmodified click on any clip (including the primary clip) to collapse multi-select.
- **Opening and dismissing the Bulk Inspector drawer:** Click **Bulk Edit** in the contextual selection bar to open the docked right-side **Bulk Inspector** drawer. Only one right-side drawer stays open at a time, so opening **Bulk Edit** closes the **Timeline Index** drawer and vice versa. Dismiss the drawer by clicking **Bulk Edit** again, clicking the drawer's **`×`** close button, pressing ++esc++ (if focus is inside a drawer input, the first ++esc++ blurs the field and a second ++esc++ closes the drawer), clicking **Deselect**, or reducing the selection to one clip. Clicking empty timeline canvas leaves the docked drawer open; switching back to compact view remounts the Bulk Inspector in the compact sidebar.
- **Which clips move (`‹` / `›`):** The selection bar's **Move clip earlier** (**`‹`**) and **Move clip later** (**`›`**) controls evaluate bounds per track. In Track Mode, clicking **`‹`** or **`›`** shifts every selected clip that has an unselected neighbor on its own track in a single undoable step, preserving inter-clip gaps and keeping the multi-selection intact. Selected clips already at their track's start or end edge (or blocked by another selected clip at that edge) stay put while movable selected clips on other tracks still shift; an arrow disables only when no selected clip on any represented track can move in that direction.

## Live denoising previews and Studio Live PiP

While clips or bridges are rendering, Expanded view streams live denoising previews on the top activity banner, the active clip or bridge card, and the open Composer:

- **Hover** any live preview thumbnail to enlarge it in place.
- **Click** to pin a floating, draggable **Studio Live PiP** window that follows active renders automatically across every Studio tab, with one-click **Viewer** jump and **Stop** controls.
