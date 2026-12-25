# Canvas: a second Studio interface on a shared film core

Date: 2026-12-19. Status: awaiting the owner's approval. Nothing here is built yet.

Figures, from the mockup the owner picked (layout only, not the final look):

- [Railed board, desktop](2026-12-19-canvas-studio/fig-railed-board.png)
- [Changing a join on its wire](2026-12-19-canvas-studio/fig-join-menu.png)
- [The same film on a phone](2026-12-19-canvas-studio/fig-phone.png)

Words used here: **Classic** is the Studio as it ships in 2.9.0. **Canvas** is the new interface. **The film** is the
Timeline JSON the `H3C_Timeline` node holds. **The core** is the new module both interfaces sit on.

## Intent and why

Many users find the H3 Timeline Studio too complex: see issues #144 and #150, and the note in `PRODUCT.md` about a
user who lost more than twelve hours. These users are not new to ComfyUI. They already know two things: ComfyUI's
node graphs, and the canvas of AI video tools such as Higgsfield, where every generation is a card, the prompt sits
on the card, and one result feeds the next.

V3 gives them an interface built on that knowledge. A film is a line of clip cards. The wire between two clips is
how one leads into the next. Characters, pictures and sounds are cards the user plugs into a clip. Nothing else is
on screen until the user adds it.

Not every user has trouble, so Classic stays, unchanged, and both interfaces open the same film. A user can switch
between them at any moment without converting anything.

## What the owner decided

These are the owner's decisions, in the order they were made.

1. "Too complex" means the H3 Timeline Studio itself, not ComfyUI.
2. The new interface is our own canvas, not ComfyUI's graph, so users see only what they use.
3. Classic is not deprecated. Both interfaces ship side by side, the user chooses, and a compatible API lets them
   switch on the fly.
4. The board is railed: clips sit on a self-arranging left-to-right line, and only plugged-in cards move freely.
   Alternatives to a clip stay takes; there are no forks.
5. Build the long-term solution, even if it takes more work.
6. Scope of the first version, and every other choice in this document, was handed to the designer. Those are
   listed under "Calls made by the designer" so the owner can overrule any of them.

## Goals

- A new user makes a first film of two clips, the second continuing the first, on the board alone, without opening
  Classic or reading the guide.
- Any film opens in either interface and reads the same. Switching writes nothing and loses nothing.
- Classic looks and behaves exactly as it does in 2.9.0, apart from one new switch.
- Canvas runs without Classic's interface being built. This is what "shared core" means, and it is testable.
- On a phone the same film is usable as a list.

## Non-goals for the first version

- Drawing Classic's editing tools on the board. They stay in Classic (see "What the board cannot draw").
- A free board, forks, or clips that are not part of the film.
- A standalone page outside ComfyUI (approach C below).
- New HTTP routes, ComfyUI nodes, MCP tools, or Timeline JSON fields.
- The visual look: colour, type, card styling. It is decided in a separate step with mockups, before the Canvas
  screens are built.
- Moving every Classic operation into the core. An operation moves when a second interface needs it.

## Anti-goals

The project has failed, even if it works, when any of these is true.

- The board changes what the render engine produces for the same film.
- The board drops or rewrites something Classic made: a bridge, extra lanes, several videos in one clip, a range
  fix, a trim.
- The film's rules exist twice, once per interface, and drift apart.
- Canvas works only because a hidden Classic editor is running underneath it.
- A Classic user notices V3 in any way other than the switch.
- The board explains ComfyUI, or shows a control for a feature the user has not opted into.

## Constraints

- Vanilla JavaScript ES modules, no bundler, CSS kept in JS strings, imports stamped by `tools/module_versions.mjs`.
- The Timeline JSON, its `requires` feature list, and the rule that a film with unknown features opens read-only
  all stay as they are. The read-only rule applies to Canvas too.
- `PRODUCT.md` principles: the first run must succeed; show a feature only when opted in; explain H3, never
  ComfyUI; never change what the render engine produces; desktop first, mobile must not break.
- `AGENTS.md`: Canvas is a user-facing feature in `web/`, so the builder reads
  `.agents/skills/h3-mcp-parity/SKILL.md` first. With no new route, node or tool, `coverage.json` should not
  change; the guide and any affected `skills/h3-continuity-*/SKILL.md` do. All three verification suites run
  before each stage is called done.
- The Impeccable craft floor applies to every Canvas screen.
- Classic's editor is exercised by 222 test cases in 26 test files through `tests/fake_dom.mjs`. They stay green
  through every step of the extraction, unchanged unless a test reached into something that moved.

## Approaches

**A. A second shell over Classic's editor.** The board reads `TimelineEditor`'s state and calls its methods, as the
node face does today. Fastest to a visible board, and Classic gains only a switch. Its cost is permanent: the
editor's rules live in its own fields, so the board would depend on a hidden Classic interface for as long as it
exists. The node face shows what that looks like. It changes a seed by writing into `editor.seedInput` and firing a
change event, reads `editor.boxRenderButton.disabled` to know whether it may generate, and reads
`editor.framesInput.max` for a clip's length limit.

**B. A film core with no interface code, and both interfaces on it.** The state, selection, saving, clip
operations and generating move out of `TimelineEditor` into a module that never touches the page. Classic's editor
becomes a view of it; Canvas is a second view. More work before anything is visible, and the work lands on
Classic's code. The test suite above is the safety net.

**C. A standalone board page over the HTTP API.** It would give a phone a direct address. Generating, progress and
uploads run through the ComfyUI graph in the browser today, so this needs a second path for all three, kept in
step forever. A later step, if ever.

**Chosen: B.** The owner asked for the long-term solution and accepted more work. A is the short-term one: it
never reaches B on its own, because its adapter hides the coupling instead of removing it. B is scoped so the cost
stays bounded: only what the board and the node face need moves now.

## The design

### 1. The film core

A new module (suggested name `web/h3c_film_core.mjs`) holds everything about a film that is not drawing.

It owns:

- the parsed film (`state`), loading it, and every write: what `load`, `save`, `writeState`, `commit`, `typed`,
  `flushTyping` and `cancelPendingTyping` do in `TimelineEditor` today
- selection: the selected clip, the multi-selection, the picked video inside a clip
- render status: what `setStatus`, `markStale`, `statusOf`, `bridgeStatusOf` and `isClipRendered` do today
- clip operations: add, remove, move, duplicate, set join, set length and exact, set seed and seed mode, new seed,
  set prompt, set visual memory, set or clear a first or last frame, plug in or unplug a reference
- generating: what `queue`, `queueNext`, `queueBatchTarget` and `queueBox` do today, with the take count passed
  in as a number
- answers the node face currently reads off Classic's fields: whether a clip can be generated and, when not, why;
  whether a seed is valid; the longest length a clip may have
- the read-only rule

It receives from `TimelineHost` the same services the editor receives today (`read`, `write`, `context`,
`connected`, `queue`, `preflight`, `refresh`, `takes`, `changed`, `undoStep`, `hasVideo`, uploads). It never
imports or touches `document`, `window`, an element, or `confirm`. When an operation must ask the user something,
as `move()` does before turning a Continue into a Cut, it calls an `ask` service that the interface on screen
provides.

It tells its views what changed through one subscription, with the kind of change: film, selection, status, busy.
Views redraw from that; the core never calls a view.

Rule for later: an operation moves into the core when a second interface needs it. It is never copied.

### 2. Classic on the core

`TimelineHost` creates the core, then creates `TimelineEditor` with it. The editor keeps all of its DOM and its
Classic-only tools: range selection, range fixes, flatten, markers, split, branch, freeze, lanes, bridges. Those
keep working as they do, and write through the core's `commit`.

For everything listed in section 1, the editor's methods hand over to the core and redraw when the core reports a
change. The editor's public surface stays as pass-throughs: `state`, `selected`, `box()`, `commit()`, `select()`,
`addBox()`, `queueBox()`, `flushTyping()` and the rest that the Studio, the panels holding `this.editor`, and the
tests call. They can move to the core directly later, one at a time.

The node face becomes the core's first user. It stops writing into `editor.seedInput`, `editor.framesInput`,
`editor.exactInput`, `editor.joinSelect`, `editor.seedMode` and `editor.refmodFramesInput`, stops clicking
`editor.rollSeedButton`, and stops reading `editor.boxRenderButton`. It proves the core before any board exists.

### 3. The Canvas shell

Canvas is its own full-window overlay, a sibling of the Classic Studio, opened on the same `TimelineHost`. It does
not live inside the Studio's root, because the Studio borrows the editor's DOM and Canvas must run without it.

Parts, as in the figures:

- **Top bar.** Leave, film name with the project switcher, the **Canvas | Classic** switch, clip and take counts,
  Undo and Redo, one **Next** button, Export video.
- **Tool rail.** Add a Clip, a Character or a Picture. The mockup's Sound and Still tools are gone: a sound card
  appears by itself when audio is wired to the node, and a still is a picture plugged into a clip's start or end.
- **Board.** Clip cards on a line that arranges itself, left to right, in film order. A card shows its take's
  picture, its number, the start of its prompt, its length and its state (empty, ready, generating, done, out of
  date). Each card has its own Generate button. After the last clip an end cap asks "What happens next?" and adds
  a clip with the chosen join. The board pans and zooms; clip cards cannot be dragged off the line, only
  reordered along it.
- **Wires.** Between two clips, the join, with a label that opens a menu to change it. From a plugged-in card to a
  clip, the reference. A dashed wire from an earlier clip, what the clip remembers.
- **Side panel**, for the selected card. For a clip: player, takes with Keep and Try again, prompt, length, seed,
  how it starts, what is plugged in (the same facts as the wires, as a list that works from the keyboard),
  remembering, and "Something's not right" with remedies. For a character, picture or sound: its own few fields
  and the clips it is plugged into.
- **Film bar.** Play the film, the clips as segments, total length, Add music.

Details a builder needs:

- The board selects one card at a time. The core still holds Classic's multi-selection.
- Generate on the board makes one take. "Try again" makes one more. Classic's take count stays in Classic.
- After a take finishes, the panel shows it with **Keep take N** and **Try again**. Keep puts that take in use, if
  it is not already, and dismisses the question. Whether the question is showing is not saved anywhere; after a
  reload the panel shows the take in use and the takes list.
- "How it starts" in the panel is the clip's join, the same fact as the wire on its left.
- "Something's not right" holds two remedies: "A person, their clothes or the room changed" sets remembering to
  Same scene, and "It doesn't do what I wrote" makes another take.
- Delete and Duplicate for a clip are in the panel. Reordering is dragging along the line. Both go through the
  core, which asks before a move that would turn a Continue into a Cut, as Classic does.
- The Character tool adds a character. Places and props made in Classic show as the same kind of card.
- **Open in Classic** in the panel's header opens Classic on the selected clip.

The side panel reuses existing components instead of new copies: `PromptFormPanel` for the sectioned prompt,
`TakesClient` for takes, `StageTransport` or its playback logic for playing, the pure helpers in
`h3c_pictures.mjs`, `h3c_cast.mjs` and `h3c_voices.mjs` for the cards.

Project switching, save status, the conflict banner, the sync notice and Undo/Redo exist once. Where one of them is
written inside `Studio` today, it is lifted into a module both shells mount.

A pure function turns the film, its status and any saved card positions into what to draw: cards, wires, tags and,
for a phone, rows. It has no DOM and is tested directly.

### 4. What each thing on the board is in the film

A wire is never saved. It is drawn from what the film already says, and plugging or unplugging writes exactly what
Classic would have written.

| On the board | In the film | Read with | Written with |
|---|---|---|---|
| Clip card and its place | `boxes[i]`, array order | | `model.addBox`, `moveBox`, `removeBox`, `duplicateBox` |
| Wire between clips | the later clip's join | `model.joinKind` | `model.setJoin` |
| Picture card | a `pictures[]` entry, or an image wired to the node | `pictureRefs`, host `connected()` | `addPictures`, `removePicture` |
| Picture plugged into a clip | `@imageN` in the clip's prompt | `model.mentions` | adding or removing the mention |
| Picture as a clip's first or last frame | `box.first`, `box.last` | as `usedBy` reads them | the function Classic's First and Last controls call |
| Character card | a `bible.entities[]` entry | `castRows` | the Cast page's functions |
| Character plugged into a clip | the clip's Cast link | `chipsFor`, `scheduleFor` | the Cast page's functions |
| A character's voice | the entity's `voice_clip` and its `voice_clips[]` entry | `voiceClipOf` | `setVoiceClip`, `dropVoiceClip` |
| Sound card | audio wired to the node (`audio1` to `audio3`) | host `connected()` | none; it is wired in ComfyUI |
| Sound plugged into a clip | `@audioN` in the clip's prompt | `model.mentions` | adding or removing the mention |
| "Remembers" wire | `box.memory` and its sources | `model.memorySources` | setting `box.memory` |

Joins on the board: **Extend** is `continue`, **Cut** is `cut`, **New scene** is `new_scene`. The user-facing
words are the mockup's; the guide keeps naming Classic's words beside them.

### 5. What the board cannot draw

Nothing is hidden and nothing is blocked. The board says what it cannot show and opens Classic there.

- **A clip edited in Classic** carries a small "Edited in Classic" tag that names what: several videos in the
  clip, a fix to part of it, a trim, split or freeze, a scene map, an imported video, converted first/last frames.
  The clip can still be selected, re-prompted and generated from the board, through the same core path and the
  same warnings Classic gives. The tag opens Classic on that clip.
- **A Transition join** shows as a labelled wire that cannot be changed on the board, so a bridge is never removed
  by accident. Its label opens Classic on that join.
- **Visual memory** is drawn for every mode, because the wire comes from `model.memorySources`. The board can set
  it to Off or Same scene. Any other mode shows under its Classic name with a link to Classic.
- **A film with extra video lanes** (`tracks.enabled`) opens in Canvas as a single notice that Canvas cannot show
  lanes yet, with a button to open Classic. A partial drawing would be wrong.
- **Sound placed in time**: audio lanes, timed text, dialogue cues. A film that has any shows a "Soundtrack" tag
  on the film bar that opens Classic's sound page. The film bar's **Add music** opens Classic there too.
- **Generating a picture with AI** calls the host's existing still generator (`openStillGenerator`). If that needs
  the Classic Studio on screen, it opens Classic there.
- **The Story workspace**: outline, continuity notes, checkpoints. An empty board offers "Write the first clip" or
  "Write the film for me". The second runs the existing Story writer and the clips appear on the line. Everything
  else about Story opens Classic's Story page.

### 6. Switching, and which interface opens

- The switch is in both top bars. Switching finishes any pending typing, closes one shell and opens the other on
  the same host. The selected clip carries over because selection is in the core. Undo history carries over
  because it belongs to the host. Switching during a generation is allowed, and progress shows in both.
- `TimelineHost.openStudio()` stays the one way in, so the node face's buttons need no change of meaning. It opens
  the interface this browser used last. A request for a particular Classic page, such as the face's Story button,
  opens Classic on that page.
- The host's Undo history tells whichever shell is on screen to refresh; today it tells the Classic Studio only.
- With nothing remembered: an empty film opens in Canvas, and a film that already has content opens in Classic.
  Someone updating from 2.9.0 with work in progress sees what they had, plus the switch.
- The choice is remembered per browser, as the Studio's panel sizes are (`localStorage`).

### 7. The Next button

One button always names the next useful step. A pure, tested function picks it, first match wins:

1. The film is empty or a blank starter: **Write the first clip** (puts the cursor in its prompt).
2. A clip has no prompt: **Describe clip N**.
3. A clip has a prompt and no take: **Generate clip N**.
4. A clip is out of date: **Update clip N**.
5. Otherwise: **Add what happens next** (opens the end cap's menu).

While something is generating it reads "Generating clip N…" and is disabled. Export video is its own button.

### 8. Card positions

Clip cards have no saved position; the line is computed. A plugged-in card is placed automatically beside the first
clip it plugs into, and cards plugged into nothing rest in a row of their own. If the user drags one, its position
is remembered in this browser, keyed by project. Dragging never writes to the film, never adds an Undo step and
never marks the project unsaved. On another device the cards fall back to their automatic places.

### 9. On a phone

Below the width where the Classic Studio already switches to its phone layout (900 px), the line becomes a
vertical list of clip rows. A join is a pill between two rows. Plugged-in things are chips on the row. Tapping a
row opens the side panel full-screen. The Next button is fixed at the bottom. There is no panning, zooming or
dragging. It is the same film, drawn from the same pure function.

### 10. Keyboard and motion

Tab moves through cards in film order, arrow keys move between clips, Enter opens the side panel. Everything a
wire says or does is also in the side panel's "plugged in" list, so nothing needs a pointer. Motion respects the
reduced-motion setting.

### 11. Order of work

1. **Core.** Extract the core, move Classic's editor and the node face onto it. No visible change. Done when every
   existing suite is green, the core has tests that run with no fake DOM, a static check proves the core and
   everything it imports never name `document`, `window` or an element, and the node face no longer reaches into
   the editor's fields. This can ship by itself as a 2.x release.
2. **Canvas on desktop.** Shell, board, wires, side panel, film bar, Next button, tags, the switch.
3. **Phone list, guide, release.** The guide's getting-started leads with Canvas and keeps the Classic tour.
   Ships as 3.0.0.

The look is decided with the owner, with mockups, while stage 1 is under way, and must be settled before stage 2
builds screens.

### 12. Tests that prove the goals

- Core: add a clip, set a join, generate, with no DOM present.
- Same result either way: for each board operation, doing it through the core and doing it through Classic's
  editor give the same saved film, byte for byte.
- Opening a film in Canvas makes no write that opening it in Classic would not make. Run over every film fixture
  the tests already have, including ones with lanes, bridges, several videos per clip and range fixes.
- The pure drawing function: cards, wires, tags and phone rows for those same fixtures.
- The Next button's rules.
- By hand in a browser: the first-film walk on desktop and at 390 px wide, and switching mid-edit and
  mid-generation.

## Calls made by the designer

The owner said to use best judgement. These are the designer's, not the owner's, and any can be overruled.

1. Approach B is the long-term one, scoped to what the board and node face need.
2. The node face moves onto the core in stage 1. It keeps its buttons and widgets.
3. Canvas is a separate overlay, not a page of the Classic Studio.
4. On the board's first version: clips with prompt, length, seed, Generate and takes; Extend, Cut and New scene;
   characters, pictures and wired sounds plugged in; a picture as first or last frame; remembering as Off or Same
   scene; play and export.
5. **Sound is narrower than the mockup's Sound tool suggested.** A character's voice lives on its Character card.
   A Sound card is audio wired to the node, and the board cannot add one. Music across the film stays in Classic,
   because an audio lane is placed in time and a wire to a clip would misdescribe it. The mockup's Still tool is
   folded into Picture.
6. The Transition join is read-only on the board.
7. The AI Story writer is a way to start an empty board, not a card.
8. The prompt is one plain box, with a Sections switch that opens the existing form.
9. A film with extra video lanes shows a notice instead of a partial board.
10. An empty film opens in Canvas, a film with content opens in Classic, and after that the browser remembers.
11. Card positions are kept per browser, not in the film and not on the server.
12. Stage 1 can ship alone as 2.x; Canvas ships as 3.0.0.
13. The board's words for joins are Extend, Cut and New scene.
14. The board makes one take at a time, and "Keep / Try again" is a prompt on screen, not something saved.

## Left to the builder

- Module names and how the Canvas modules are split.
- The core's exact method names and the shape of its change notifications.
- The order in which operations are extracted inside stage 1, and how the editor's pass-throughs are written.
- How the line is laid out, how wires are routed, and how automatic card placement avoids overlaps.
- Which of the Studio's chrome (save status, conflict banner, sync notice) needs lifting into shared modules, and
  how.
- The write paths this document names but did not trace: plugging a character into a clip, setting a first or
  last frame, and Export video. Each must go through the function Classic already uses.
- Whether the existing still generator can open over Canvas.
- Which guide pages and end-user skills mention the Studio's layout and need a line about Canvas.

## Not decided yet

The look of Canvas. It is the owner's to decide, from mockups, as its own step.
