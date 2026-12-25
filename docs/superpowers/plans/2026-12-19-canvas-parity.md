# Canvas parity, waves 1 and 2

> Executed inline (no subagents, owner's rule). Source: the Classic-only audit of 19 Dec 2026; the owner chose
> "Waves 1 and 2 now, design the soundtrack and lanes after".

**Goal:** the Classic-only features a film runs into most become reachable in Canvas, each attached to something
already on the board (a clip, a join, a card, a wire, the film bar). No new page, tab or mode.

**Branch:** `feat/canvas-parity`, stacked on `feat/canvas` (#154).

**Rules kept from the Canvas plan:** every write goes through `FilmCore` and equals what Classic writes; opening a
film writes nothing; pure functions (`h3c_canvas_board.mjs`, `h3c_canvas_next.mjs`) stay DOM-free; an operation moves
into the core when Canvas needs it and is never copied; `?v=` tags restamped with `node tools/module_versions.mjs
--write`; no route, node or MCP tool is added.

**Not in this plan (design pass after):** the soundtrack row, independent video lanes with overlap switches, AI edit
of part of a clip, Write the film for me inside Canvas, loop to start, bringing in a video.

## Review Focus

- A Canvas control that writes something Classic's control would not.
- Operations copied from the editor instead of moved into the core.
- Canvas growing a page, tab or mode.

---

### Task 1: What the board says

Story beat on a card instead of the structured prompt; the server's reason under an out-of-date clip; wired video
references as cards; **Generate all N remaining** beside Next.

- [ ] Tests first in `tests/js/canvas_board.test.mjs`, `tests/js/canvas_next.test.mjs`, `tests/web/canvas_shell.test.mjs`.
- [ ] Implement, whole JS suite, commit.

### Task 2: Remembering, all five modes

`core.setMemoryOf` takes every mode; `core.addMoment`, `removeMoment`, `setMomentLabel` for Selected moments (at
most three). The panel shows Off, Same scene, Scene tail, Cast (with a Cast), Selected moments, and for Selected
moments the earlier clip's player, the time, what to keep, and the remembered list.

- [ ] Core tests with no DOM; parity with the statements Classic's controls run; panel tests.
- [ ] Implement, suite, commit.

### Task 3: Takes

Delete a take from the strip (through the core, as Classic's Delete does); Try again for 1 to 6 takes.

- [ ] Tests, implement, suite, commit.

### Task 4: Cast tool and film settings

The rail's Character tool offers Character, Place and Prop. A Film settings popover from the film's name: size,
frames carried between clips, carried sound, the shared prompt.

- [ ] Tests, implement, suite, commit.

### Task 5: Bridges and Transition

A bridge is added from the join menu, drawn as a card on the wire, and has a panel: length, prompt, seed, Generate,
Play, Remove. Transition is a fourth join where the film has a Cast. Core operations for both.

- [ ] Core tests and parity, board tests, panel tests.
- [ ] Implement, suite, commit.

### Task 6: Several videos in one clip

+ Video in the clip panel, a picker for which video the panel edits, the card shows the stack, and a Switch
section: when the next video comes on screen, the fade, whose sound plays.

- [ ] Core tests and parity, board and panel tests.
- [ ] Implement, suite, commit.

### Task 7: Play a join

The join menu plays the end of one clip into the start of the next.

- [ ] Tests, implement, suite, commit.

### Task 8: AI pictures and voices

Make a start or end picture with the host's still generator; a character's voice on its card.

- [ ] Tests, implement, suite, commit.

### Task 9: Proof, guide, skills, changelog

- [ ] `tests/browser/canvas.py` extended; run it and the Classic browser scripts; read the screenshots; fix.
- [ ] Guide (`guide/getting-started/canvas.md`), affected skills, `CHANGELOG.md` under `[Unreleased]`.
- [ ] `node tests/run.mjs`, the MCP adapter suite, the strict mkdocs build. Commit.

### Task 10: Final check

- [ ] Whole-branch self-review against the audit and Review Focus; fix what it finds.
- [ ] Push, PR stacked on #154, move the owner's ComfyUI copy, verify on the running ComfyUI without writing.
