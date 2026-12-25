# Canvas: on the board, not in a panel

Owner feedback on PR #155 (20 Dec): "we are going a direction where it is becoming another classic". Approved sketch:
`.superpowers/brainstorm/291-1797672095/shots/on-the-board-{calm,selected}.png` ("Perfect. I like this UI").
Branch `feat/canvas-on-board`, stacked on `feat/canvas-parity` (#155). Same rules as the parity plan: no new route,
node or MCP tool; operations stay in the core; tests first; `git add web tests` only; do not merge, bump or publish.

## Design (approved)

1. **Nothing selected = only the film.** No side panel. Reference wires are faint. Nothing about remembering shows.
2. **Selected clip** gets a small toolbar above it and a composer below it (like the owner's Dreamina screenshot):
   what is plugged in (thumbnails + `+`), the words, one row of chips (length, remembering, takes) and Generate.
   Seed, start/end picture, the join, fixes and the detailed plug list sit behind **More**. The take plays in the
   clip card; **Watch big** opens the large player. The clips a selected clip remembers get a green ring.
3. **Videos in one clip** are cards stacked right below the clip. A yellow bar on each shows when it is on screen.
   The label between them ("switches at 1.9 s · quick fade") opens the switch. Clicking a stacked card picks it.
4. **A bridge** is a small clip card on the line between its two clips, with its own picture; it plays like a clip.
5. **Sound on the timeline**: each clip carries the piece it hears docked under it (waveform strip + source times);
   the recording is one card. Selecting either shows the recording (play, what it is, where it plays). Placing and
   trimming sound stays in Classic until the soundtrack design pass.
6. Cards (character, place, picture, sound) use the same composer under the card; extra fields behind **More**.
7. Phone: unchanged list; the composer is the full-screen sheet it already is, with the toolbar as its first row.

## Rulings so far

- The side panel is removed on desktop (owner was asked; approved the sketch that removes it).
- `CanvasPanel` keeps its class, fields and operations; only where its parts sit changes. Tests keep their handles.
- Memory wires are replaced on the board by a ring + "Remembered" mark on the source clips of the selected clip.
- A timeline recording is a card of kind `track` with no wires; the docked chunk is the plug.
- Sound editing (move, trim, kind, description) is not in this PR.

## Tasks

- [ ] **1. Board model** (`h3c_canvas_board.mjs`, tests `tests/js/canvas_board.test.mjs`): bridge items with a place
      on the line (wider gap), `clip.videos` with on-screen spans and a switch label, `clip.sounds` chunks and `track`
      cards, shelf and board size below the stacks.
- [ ] **2. Board view** (`h3c_canvas_view.mjs`, style): draw bridge cards, stacked video cards with on-screen bars and
      the switch label, docked chunks; faint wires; remembered ring; `rectOf(key)` and `onView`; reorder by clip centres.
- [ ] **3. Composer** (`h3c_canvas_panel.mjs`, `h3c_canvas_videos.mjs`, `h3c_canvas_bridge.mjs`, `h3c_canvas.mjs`,
      style): panel root becomes the floating composer + toolbar anchored to the selection; chips; More; player slot in
      the card; Watch big; calm state when nothing is selected; track card body.
- [ ] **4. Tests and browser proof**: update `tests/web/canvas_*.test.mjs`, `tests/browser/canvas.py`; read every
      screenshot; Classic browser scripts.
- [ ] **5. Guide, changelog, suites** (`guide/getting-started/canvas.md` + screenshots, `CHANGELOG.md`,
      `node tests/run.mjs`, MCP suite, strict mkdocs).
- [ ] **6. Push, PR stacked on #155, move the owner's ComfyUI copy, read-only live check on the diorama project
      (the song chunks must show), final report with Rulings and Deferred minors.**
