# Canvas

Canvas shows a film as a line of clips on a board. Each clip is a card, the label between two cards says how one follows the other, and the characters and pictures a clip uses are cards wired to it. A bridge, a second video of the same moment and the music a clip plays over sit on the board beside the clip they belong to. One button at the top right always names the next useful step.

The board shows as little as it can. Select a clip and its tools appear above it and its words below it; the settings you need less often are behind **More**.

[![Canvas with a three-clip film, a bridge, a second video and music](../assets/screens/canvas-board.png)](../assets/screens/canvas-board.png)

Canvas and the [Classic Studio](studio-tour.md) are two views of the same film. Both read and save the same Timeline, so you can move between them at any moment and nothing is converted or lost.

## Open it

Press **Open Studio** on the Timeline node.

- A film with nothing in it opens in Canvas.
- A film that already has clips opens in the view this browser used last. Before you have chosen one, that is Classic, so work in progress looks as it did.
- The **Canvas | Classic** switch in the top bar of both views changes view. Text you were typing is saved first, and Undo keeps working across the switch. Going to Classic, the clip you had selected stays selected; Canvas opens with nothing selected. The choice is remembered in this browser.

## Make a first film

[![The empty board](../assets/screens/canvas-empty.png){ width=420 }](../assets/screens/canvas-empty.png)
[![A take that has just landed](../assets/screens/canvas-first-take.png){ width=420 }](../assets/screens/canvas-first-take.png)

1. Press **Write the first clip** and describe the first moment in a sentence or two under **What happens**.
2. Press **Generate clip 1** (the button at the top right, or **Generate** on the card). The card shows the progress, and **Stop** appears in the top bar while it runs.
3. When the take is ready it plays in the clip's card. Press **Keep take 1** to go on, or **Try again** for another take with a new seed. The earlier take is kept.
4. Press **Add what happens next** and choose how the new clip follows: **Extend**, **Cut** or **New scene**. Describe it and generate it.

The button at the top right follows the film. In order, it offers to write the first clip, describe a clip that has no text, generate a clip that has no take, update a clip that is out of date, and otherwise add what happens next.

Once every clip is written and two or more have no take, **Generate all N** appears beside it. It generates every clip, bridge and other video that has no take yet, in film order. Clips that are out of date keep their take.

## The board

The board opens with nothing selected: the clips, how they follow one another, and faint wires to what they use. Everything else appears when you select something.

| On the board | What it is |
| --- | --- |
| **Clip card** | One generation: its number, length, picture, the start of its text and its state (**Not written yet**, **Not generated yet**, **Generating…**, **Done**, **Out of date**). The button on the card does the step that clip needs. |
| **Join label** | How a clip follows the one before it. Click it to change it, to add a bridge or to play the join. |
| **Bridge card** | A small card on the line between two clips: the [bridge](#a-bridge-between-two-clips) that carries the picture across that cut. |
| **Video card under a clip** | [Another video of the same moment](#several-videos-in-one-clip). A bar across the top of each picture shows the part of the clip that video is on screen for. |
| **Strip under a clip** | The piece of the film's [music or sound](#music-and-sound) this clip plays over, drawn as the recording's outline with its times. |
| **+ at the end of the line** | Adds a clip after the last one. |
| **Character, Place, Picture and Sound cards** | What the film can use. A wire runs from a card to every clip it is plugged into. The wires are faint until you select a clip or a card; then the ones that belong to it light up. |
| **Remembered** | A green ring and mark on the earlier clips the selected clip looks back at ([visual memory](../continuity/visual-memory.md)). |
| **Edited in Classic** | A tag on a clip that has a trim, a fix to part of it, a scene map or another Classic edit. Canvas keeps the edit and generates the clip as it is. Click the tag to open that clip in Classic. |

Drag the background to move around, scroll to pan, and hold **Ctrl** while scrolling to zoom. **Fit** shows the whole film. Drag a clip along the line to reorder it. Drag a reference card anywhere to place it, or onto a clip to plug it in. **Tidy** puts the cards back in their rows.

The rail on the left adds a **Clip**, a **Cast** card (a character, a place or a prop) or a **Picture**, and **Sound** opens Classic's Timeline to add music or sound.

## Select a clip

[![A clip selected: its tools above it and its words below](../assets/screens/canvas-clip.png)](../assets/screens/canvas-clip.png)

Click a clip. Its take plays in the card itself, a row of tools appears above it and a small box with its words opens below it. The board moves to make room and goes back when you let go. Click the background or press **Esc** to let go of the clip.

**Above the clip**

| Tool | What it does |
| --- | --- |
| **Take N of M** | Shown once the clip has more than one take. The arrows step through the takes, and the count opens the list. A take that is not in use offers **Use take N**, which puts it in the clip's place, and **Delete take N**, which removes its files. The take in use is never deleted from here. |
| **+ Video** | Adds [another video of the same moment](#several-videos-in-one-clip) under the clip. |
| **Duplicate**, **Delete** | Copy or remove the clip. Both can be undone. |
| **Watch big** | Plays the take large, with sound. |

**Below the clip**

| Part | What it does |
| --- | --- |
| **Small pictures and +** | What is plugged into this clip. Click one to show its card or unplug it. **+** plugs in a character, a place, a picture or a sound. |
| **The words** | The clip's prompt. **Sections** shows the same structured form Classic has (subjects, shots, sound, dialogue). The **Section** button names the part you are writing and says how many are written; press it to choose another. The menu groups them by the clip, its shots and its sound, with a dot on each one that has text. **Advanced**, on the same line, adds the details of a shot (action, camera, effects, lighting, acting, continuity). |
| **Length** | In seconds. It snaps to what the model can make. |
| **Remembers** | What the clip looks back at ([visual memory](../continuity/visual-memory.md)): **nothing**, **the scene**, **the end of the clip before**, **moments I choose** or **the Cast**. With **moments I choose**, pick an earlier clip, the time in it and a few words on what to keep, up to three moments. |
| **1 take** | Makes up to six takes at once, each with its own seed. |
| **Generate / Try again / Update** | Generates this clip. A clip that already has a take keeps it as an earlier take. |
| **More** | The settings you need less often. See below. |

**Open in Classic** opens the same clip in the Classic Studio.

### More

[![More, opened under the clip's words](../assets/screens/canvas-more.png){ width=620 }](../assets/screens/canvas-more.png)

**More** opens the rest of the clip's settings under its words, and closes again when you select something else.

| Part | What it does |
| --- | --- |
| **Seed** | The seed of the next take. |
| **How it starts** | The join with the clip before, the same setting as the join label. |
| **Starts on picture / Ends on picture** | A picture the clip opens or closes on ([first and last frames](../build/frame-guides.md)). **Generate one in Classic** opens the Classic picture generator on that clip and picture, where you generate candidates and choose one. |
| **What it remembers** | In words, what the **Remembers** setting does for this clip. |
| **Plugged in** | The same list as the small pictures, by name, with **Unplug**. |
| **Something's not right** | Two plain fixes: turn remembering on when a person, their clothes or the room changed, or make another take when the clip does not do what you wrote. |

### How a clip follows the one before

[![The join menu](../assets/screens/canvas-join-menu.png){ width=520 }](../assets/screens/canvas-join-menu.png)

| Canvas says | Classic says | What happens |
| --- | --- | --- |
| **Extend** | **Continue** | Carries straight on from the clip before, as one unbroken shot. |
| **Cut** | **Cut** | The same moment and place, seen from a new camera position. |
| **New scene** | **New scene** | A different time or place. Nothing carries over. |
| **Transition** | **Transition** | Carries on like Extend, and asks the story writer to stage a move into a new shot. Offered once the film has a Cast. |

These are the same settings under two names; see [Joins and bridges](../continuity/joins-and-bridges.md) for what H3 receives in each case.

**Play this join**, at the bottom of the menu, plays the last seconds of one clip into the first seconds of the next on the film, so you can judge the join without watching the whole film. It puts a quick preview together first when there is none.

### A bridge between two clips

[![A bridge on the line between two clips, selected](../assets/screens/canvas-bridge.png)](../assets/screens/canvas-bridge.png)

A [bridge](../continuity/joins-and-bridges.md) is a short generated shot that carries the picture across a **Cut** or a **New scene**. Once both clips have a take, the join menu offers **Add a bridge**. The bridge is then a card of its own on the line between the two clips, with its length and its state, and a segment of its own in the film bar. Select it like a clip:

- Once generated, it plays in its card. **Watch big** plays it large.
- **The words** below it say how the shot gets from one clip into the next. Pictures and sounds are not sent with a bridge, so describe what is seen.
- **Length**: 0.5, 1.2 or 1.9 seconds, added between the two clips.
- **Seed**, **Generate the bridge** and **Try again**. Only the bridge is generated; both clips keep their takes.
- **Remove the bridge**, above the card, makes the join a plain cut again.

While a join has a bridge it can be a Cut or a New scene. A bridge that replaces footage around the cut instead of adding time is made and reviewed in Classic; Canvas shows its card.

### Several videos in one clip

[![A clip with a second video under it and the switch between them](../assets/screens/canvas-videos.png)](../assets/screens/canvas-videos.png)

A clip can hold up to four videos of the same moment, a wide shot and a close-up for example, and switch between them while it plays ([videos in one clip](../build/video-layers.md)).

1. Select the clip and press **+ Video**. A card appears under the clip, numbered **1b** (then **1c**, **1d**), starting as a copy of the clip's words and seed.
2. Select that card to change its words and seed and to generate it. It plays in its own card. **Remove this video**, above it, takes it out again.
3. The bar across the top of each picture shows when that video is on screen, and the label between the cards says when the clip switches and how (**Switches at 1.9 s · quick fade**). Click the label to set the second, whether it is a hard cut, a quick fade or a soft fade, and whose sound plays.

While a clip has videos under it, its box of words opens beside it instead of below.

A clip with several videos ends on a cut, so the clip after it starts new. Canvas asks before it changes that join.

## Music and sound

[![A recording selected: the pieces under the clips light up](../assets/screens/canvas-sound.png)](../assets/screens/canvas-sound.png)

Music and sound placed on Classic's Timeline show on the board. Each clip the recording plays over carries a strip under it with the outline of that part of the recording and its times in the film, so you can see which part of the music a clip is made to.

Select a strip, or the recording's card, to play the recording, read its description and see every clip that hears it. Where it lies in time, its trim and its description are set on Classic's Timeline: **Sound** on the rail, **Soundtrack** in the film bar and **Open in Classic** all go there.

A sound connected to the Timeline node in the graph, or a character's voice recording, is a card you plug into clips like a picture.

## Characters and pictures

[![A character selected](../assets/screens/canvas-character.png)](../assets/screens/canvas-character.png)

- **Cast** on the rail adds a character, a place or a prop to the film's [Cast](../story/cast.md). Select its card to give it a name and say what it looks like. The numbered buttons under **Plugged into clips** plug it into a clip or take it out.
- **Picture and voice**, under that, holds the character's picture, **Voice** (a few words on how they sound, which the story writer uses for what they say) and **Voice recording** (a short recording of them speaking, sent with the clips where they speak).
- **Picture** on the rail uploads one or more pictures. Each becomes a card you can plug into a clip as a reference, or set as the picture a clip starts or ends on.
- Pictures connected to the Timeline node in the graph appear as cards too.

Looks over time and the AI Cast tools are in Classic's **Cast** page.

## Film settings

[![Film settings](../assets/screens/canvas-film-settings.png){ width=520 }](../assets/screens/canvas-film-settings.png)

The button beside the film's name opens **Film settings**:

- **Width** and **Height** of the picture. Takes made at another size go out of date.
- **A clip that continues starts from**: how much of the clip before an Extend clip is given. More gives a smoother hand-over and leaves less of the clip to be new.
- **Carry the sound across as well**.
- **Said before every clip**: the style, the place or who a picture is, written once and added in front of every clip's words.

A setting that is wired to another node in the graph is shown and changed there.

## The film bar

The bar along the bottom has one segment per clip, sized by its length and coloured by its state. Click a segment to go to that clip. **Play the film** plays the clips joined in order, putting a quick preview together first when needed. **Export video** in the top bar builds the full-quality video and downloads it; when it is already built the button reads **Download video**.

A bridge has a segment of its own between its two clips. A film with music, sound or timed words shows a **Soundtrack** tag at the end of the bar; it opens Classic's Timeline, where they are placed in time. See [Music and sound](#music-and-sound).

## Keyboard

| Key | Does |
| --- | --- |
| **← / →** | Select the clip before or after, and open its tools and words. |
| **Alt + ← / →** | Move the selected clip earlier or later. |
| **Enter** or **Space** | Select the focused clip or card. |
| **Delete** | Delete the focused clip. |
| **Ctrl+Z**, **Ctrl+Y** (Mac: **Cmd+Z**, **Cmd+Shift+Z**) | Undo and redo, outside a text field. |
| **Ctrl+K** (Mac: **Cmd+K**) | Open the Projects Library. |
| **Esc** | Close a menu, leave a field, let go of the selection, then leave Canvas. |

## On a phone

[![Canvas on a phone](../assets/screens/canvas-phone.png){ align=right width=240 }](../assets/screens/canvas-phone.png)

Below 900 px wide the board becomes a list: one row per clip, the join between rows as a pill you can tap to change, and what is plugged in as chips, with the piece of music a clip plays over named with its times. The next step stays fixed at the bottom of the screen. Tapping a row opens the clip full-screen: **Back** and its tools at the top, then its take, its words and **More**.

## What stays in Classic

Canvas covers writing, generating, joining and keeping a film consistent. These are in the [Classic Studio](studio-tour.md), one press away through the switch or **Open in Classic**:

- The [Story writer](../story/writer.md) (**Write the film for me** on the empty board opens it) and the full [Cast](../story/cast.md) page.
- The picture generator for a clip's first and last pictures. **Generate one in Classic**, under **More**, opens it on the right clip.
- [Editing part of a clip](../build/video-editing.md): trims, splits, patches, freeze frames, comped takes and baking.
- Placing, trimming and describing music and sound, and timed text, on the Timeline. Canvas shows the pieces under the clips and plays the recording.
- Bridges that replace footage around a cut.
- [Scene maps](../build/scene-maps.md), timed-shot guides, take ratings and the [continuity check](../continuity/check.md).
- The edit **History** list, checkpoints and the rest of Project settings. Canvas has Undo, Redo and Film settings.
- Films with extra video lanes. Canvas says so and offers **Open in Classic** instead of drawing them.
