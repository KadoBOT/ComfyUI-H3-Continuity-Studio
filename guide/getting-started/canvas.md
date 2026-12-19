# Canvas

Canvas shows a film as a line of clips on a board. Each clip is a card, the label between two cards says how one follows the other, and the characters and pictures a clip uses are cards wired to it. One button at the top right always names the next useful step.

[![Canvas with a five-clip film](../assets/screens/canvas-board.png)](../assets/screens/canvas-board.png)

Canvas and the [Classic Studio](studio-tour.md) are two views of the same film. Both read and save the same Timeline, so you can move between them at any moment and nothing is converted or lost.

## Open it

Press **Open Studio** on the Timeline node.

- A film with nothing in it opens in Canvas.
- A film that already has clips opens in the view this browser used last. Before you have chosen one, that is Classic, so work in progress looks as it did.
- The **Canvas | Classic** switch in the top bar of both views changes view. The clip you had selected stays selected, text you were typing is saved first, and Undo keeps working across the switch. The choice is remembered in this browser.

## Make a first film

[![The empty board](../assets/screens/canvas-empty.png){ width=420 }](../assets/screens/canvas-empty.png)
[![A take that has just landed](../assets/screens/canvas-first-take.png){ width=420 }](../assets/screens/canvas-first-take.png)

1. Press **Write the first clip** and describe the first moment in a sentence or two under **What happens**.
2. Press **Generate clip 1** (the button at the top right, or **Generate** on the card). The card shows the progress, and **Stop** appears in the top bar while it runs.
3. When the take is ready it plays in the panel. Press **Keep take 1** to go on, or **Try again** for another take with a new seed. The earlier take is kept.
4. Press **Add what happens next** and choose how the new clip follows: **Extend**, **Cut** or **New scene**. Describe it and generate it.

The button at the top right follows the film. In order, it offers to write the first clip, describe a clip that has no text, generate a clip that has no take, update a clip that is out of date, and otherwise add what happens next.

## The board

| On the board | What it is |
| --- | --- |
| **Clip card** | One generation: its number, length, picture, the start of its text and its state (**Not written yet**, **Not generated yet**, **Generating…**, **Done**, **Out of date**). The button on the card does the step that clip needs. |
| **Join label** | How a clip follows the one before it. Click it to change it. |
| **+ at the end of the line** | Adds a clip after the last one. |
| **Character, Place, Picture and Sound cards** | What the film can use. A teal wire runs from a card to every clip it is plugged into. |
| **Remembers clip N** | A dashed green wire: this clip looks back at that earlier clip of the same scene ([visual memory](../continuity/visual-memory.md)). |
| **Edited in Classic** | A tag on a clip that has a trim, a fix to part of it, several videos, a scene map or another Classic edit. Canvas keeps the edit and generates the clip as it is. Click the tag to open that clip in Classic. |

Select a clip or a card to see and change it in the panel on the right. Drag the background to move around, scroll to pan, and hold **Ctrl** while scrolling to zoom. **Fit** shows the whole film. Drag a clip along the line to reorder it. Drag a reference card anywhere to place it, or onto a clip to plug it in. **Tidy** puts the cards back in their rows.

The rail on the left adds a **Clip**, a **Character** or a **Picture**.

### How a clip follows the one before

[![The join menu](../assets/screens/canvas-join-menu.png){ width=520 }](../assets/screens/canvas-join-menu.png)

| Canvas says | Classic says | What happens |
| --- | --- | --- |
| **Extend** | **Continue** | Carries straight on from the clip before, as one unbroken shot. |
| **Cut** | **Cut** | The same moment and place, seen from a new camera position. |
| **New scene** | **New scene** | A different time or place. Nothing carries over. |

These are the same three settings under two names; see [Joins and bridges](../continuity/joins-and-bridges.md) for what H3 receives in each case. A join that is a **Transition** or has a **bridge** is shown on the board and changed in Classic.

## The clip panel

| Part | What it does |
| --- | --- |
| **Player and takes** | Plays the take in use. Earlier takes are listed under it; watch one and press **Use take N** to put it in the clip's place. |
| **Generate / Try again / Update** | Generates this clip. A clip that already has a take keeps it as an earlier take. |
| **What happens** | The clip's prompt. **Sections** shows the same structured form Classic has (subjects, shots, sound, dialogue). |
| **Length (seconds)** and **Seed** | The length snaps to what the model can make, and the note under it gives the longest this clip can be. |
| **How it starts** | The join with the clip before. |
| **Plugged in** | The characters, places, pictures and sounds this clip uses. **Plug in…** adds one; **Unplug** removes it. |
| **Starts on picture / Ends on picture** | A picture the clip opens or closes on ([first and last frames](../build/frame-guides.md)). |
| **Remembering** | **Same scene** makes the clip look back at earlier clips of its scene; **Off** does not. Other memory settings show as they are and are changed in Classic. |
| **Something's not right** | Two plain fixes: turn remembering on when a person, their clothes or the room changed, or make another take when the clip does not do what you wrote. |
| **Duplicate / Delete** | Copy or remove the clip. Both can be undone. |

**Open in Classic** at the top of the panel opens the same clip in the Classic Studio.

## Characters and pictures

[![A character selected](../assets/screens/canvas-character.png)](../assets/screens/canvas-character.png)

- **Character** on the rail adds a character to the film's [Cast](../story/cast.md). Select a character or place card to give it a name, say what it looks like and choose its picture, and to plug it into clips.
- **Picture** on the rail uploads one or more pictures. Each becomes a card you can plug into a clip as a reference, or set as the picture a clip starts or ends on.
- Pictures and sounds connected to the Timeline node in the graph appear as cards too.

New places, props, looks, voices and the AI Cast tools are in Classic's **Cast** page.

## The film bar

The bar along the bottom has one segment per clip, sized by its length and coloured by its state. Click a segment to go to that clip. **Play the film** plays the clips joined in order, putting a quick preview together first when needed. **Export video** in the top bar builds the full-quality video and downloads it; when it is already built the button reads **Download video**.

**Add music** opens Classic's Timeline, where music, sound and timed words are placed in time. A film that already has them shows a **Soundtrack** tag.

## Keyboard

| Key | Does |
| --- | --- |
| **← / →** | Select the clip before or after. |
| **Alt + ← / →** | Move the selected clip earlier or later. |
| **Enter** or **Space** | Open the focused clip or card in the panel. |
| **Delete** | Delete the focused clip. |
| **Ctrl+Z**, **Ctrl+Y** (Mac: **Cmd+Z**, **Cmd+Shift+Z**) | Undo and redo, outside a text field. |
| **Ctrl+K** (Mac: **Cmd+K**) | Open the Projects Library. |
| **Esc** | Close a menu, leave a field, deselect a card, then leave Canvas. |

## On a phone

[![Canvas on a phone](../assets/screens/canvas-phone.png){ align=right width=240 }](../assets/screens/canvas-phone.png)

Below 900 px wide the board becomes a list: one row per clip, the join between rows as a pill you can tap to change, and what is plugged in as chips. The next step stays fixed at the bottom of the screen. Tapping a row opens its panel full-screen, with **Back to the film** at the top.

## What stays in Classic

Canvas covers writing, generating, joining and keeping a film consistent. These are in the [Classic Studio](studio-tour.md), one press away through the switch or **Open in Classic**:

- The [Story writer](../story/writer.md) (**Write the film for me** on the empty board opens it) and the full [Cast](../story/cast.md) page.
- [Editing part of a clip](../build/video-editing.md): trims, splits, patches, freeze frames, comped takes and baking.
- Music, sound and timed text on the Timeline, bridges and Transition joins.
- [Scene maps](../build/scene-maps.md), timed-shot guides, take ratings and the [continuity check](../continuity/check.md).
- The edit **History** list, checkpoints and Project settings. Canvas has Undo and Redo.
- Films with extra video lanes. Canvas says so and offers **Open in Classic** instead of drawing them.
