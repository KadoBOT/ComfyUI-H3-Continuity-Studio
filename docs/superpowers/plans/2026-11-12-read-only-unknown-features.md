# Read-only guard for unknown Timeline features Implementation Plan

> **For agentic workers:** Execute natively in this session (the user's rules forbid subagents). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Timeline whose `requires` lists a feature this Studio doesn't know opens read-only, and no path in the browser rewrites its text.

**Architecture:** The model names the unknown features. Two gates refuse writes: `TimelineEditor.save` for everything the editor writes, and `TimelineHost.writeTimeline` for everything written into the node, including still, reference, story and undo writes. An edit attempt in the editor is reverted at once from the node's text, and the hint line shows why. Undo snapshots of a read-only Timeline keep its exact text, so undo and redo between whole Timelines stay lossless.

**Tech Stack:** Browser ES modules under `web/`, `node --test` with `tests/web/fake_dom.mjs`, and Playwright with an installed Chrome for the browser smoke.

**Spec:** `docs/superpowers/specs/2026-11-12-video-layers-design.md` (caveat 3, Approval change 2, Risks) and the VLG entry in `docs/roadmap-discipline/phases/2026-11-12-video-layers.md`.

## Global Constraints

- The message is exactly: `This Timeline needs a newer H3 Continuity (<features, comma-separated>). It is open read-only so nothing in it is lost; update the node pack to edit or render it.` The first part matches Python's `timeline.parse` refusal.
- Unknown means any `requires` entry not in `OWN_FEATURES` (`web/h3c_timeline_model.mjs`).
- A Timeline whose `requires` lists only known features behaves exactly as before. This includes `model_replacement.test.mjs`: unknown entries are still kept by `serialize`.
- No Python change. `timeline.parse` already refuses unknown features for rendering, Write, the continuity check and Start a new generation.
- After any `web/*.mjs` change, run `node tools/module_versions.mjs --write`; `tests/js/module_versions.test.mjs` checks the tags.

## Review Focus

- **Automatic rewrites.** `load()` adopts endpoints and `contextChanged()` normalizes, and both write without any edit. In read-only mode they must not write, and they must not change the editor's state (Task 2 tests).
- **Typing in a field.** Each key must be reverted, with the field showing the file's text, not the typed text (Task 2 typing test).
- **Undo history.** `historyState()` stores `serialize(readState())`, a lossy copy. A read-only Timeline must be stored as its exact text, so undo to the earlier Timeline and redo back are byte-exact (Task 3 browser test).
- **Story Undo or a late apply** on a Timeline that became read-only must not write (Task 3 browser test).
- **Queueing.** Render buttons are disabled, and `submit()` refuses, since it would otherwise randomize seeds and commit (Task 2 test).

---

### Task 1: Name the unknown features

**Files:**
- Modify: `web/h3c_timeline_model.mjs` (after `requiredFeatures`, line 247)
- Test: `tests/web/read_only_timeline.test.mjs`

**Interfaces:**
- Produces: `unknownFeatures(state) -> string[]`: the `requires` entries not in `OWN_FEATURES`, in file order, without repeats. `readOnlyNote(features: string[]) -> string`: the constraint's message.

- [ ] **Step 1: Write the failing tests**

```js
test('a Timeline that requires a feature this Studio does not know names it', () => {
  const state = model.parseState(JSON.stringify({requires: ['dialogue-cues-1', 'video-layers-1'], boxes: []}));
  assert.deepEqual(model.unknownFeatures(state), ['video-layers-1']);
});
test('known features or none leave a Timeline editable', () => {
  assert.deepEqual(model.unknownFeatures(model.parseState(JSON.stringify({requires: ['dialogue-cues-1'], boxes: []}))), []);
  assert.deepEqual(model.unknownFeatures(model.parseState('{"boxes":[]}')), []);
});
test('the read-only note names the features and says what to do', () => {
  assert.equal(model.readOnlyNote(['video-layers-1']), 'This Timeline needs a newer H3 Continuity (video-layers-1). '
    + 'It is open read-only so nothing in it is lost; update the node pack to edit or render it.');
});
```

- [ ] **Step 2: Run** `node --test tests/web/read_only_timeline.test.mjs`. Expected: FAIL (`model.unknownFeatures is not a function`).
- [ ] **Step 3: Implement** both functions in `web/h3c_timeline_model.mjs`.
- [ ] **Step 4: Run** the same command. Expected: PASS.

### Task 2: The editor never writes a read-only Timeline

**Files:**
- Modify: `web/h3c_timeline_editor.mjs`: constructor (line 300), `load` (801), `startIfEmpty` (813), `contextChanged` (820), `writeState` (892), `submit` (990), `renderHead` (1275), `renderHint` (1326), `renderPanelInfo` (2072).
- Test: `tests/web/read_only_timeline.test.mjs`

**Interfaces:**
- Consumes: `model.unknownFeatures`, `model.readOnlyNote`.
- Produces: `editor.readOnly: string[]`, set from the parsed state in the constructor and in `load()`. `editor.save(text, typing = false) -> boolean` is the only place the editor calls `host.write`. When it refuses, it reloads `this.state` from `host.read()` and calls `this.render()`.

Behavior:
- `load()` skips endpoint adoption when the Timeline is read-only.
- `startIfEmpty()` and `contextChanged()` change nothing in read-only mode; `contextChanged()` only redraws.
- `submit()` returns `false` before touching seeds.
- `renderHint()` shows `readOnlyNote` with the `problem` class, ahead of every other hint.
- `renderHead()` disables `addButton`, `renderButton` and `renderNextButton`, and `renderPanelInfo()` disables `boxRenderButton`.

- [ ] **Step 1: Write the failing tests.** Build the editor the way `typing_commit.test.mjs` does (`Object.create(TimelineEditor.prototype)`, drawing stubbed), with a host that reads `NEWER` and records writes. `NEWER` is a Timeline text with `requires: ['video-layers-1']`, a box with `layers` and `switch`, a converted box (`flf_refmods`) with endpoint guides to adopt, and a top-level `future` field.
  - `a Timeline from a newer Studio is never written by an edit`: change a prompt, then call `commit()`, `addBox()`, `duplicate()`, `remove()` and `move(1)`. After each, `host.writes` is empty and `serialize(editor.state) === serialize(parseState(NEWER))`.
  - `typing into a read-only Timeline is undone at each key`: `typed()` twice, then tick `TYPING_PAUSE`. No writes, and the state equals the file.
  - `loading or changing the context does not rewrite a read-only Timeline`: `load()` with the converted box, then `contextChanged()` with the host's context changed from 39 to 24. No writes.
  - `a read-only Timeline queues nothing`: `await submit(1)` returns `false`, `host.queue` is never called, and seeds are unchanged.
  - `the hint says why the Timeline is read-only`: real `hintEl`, `renderHint()` gives `readOnlyNote(['video-layers-1'])` with `problem` set.
  - `a Timeline with only known features still saves edits`: `requires: ['dialogue-cues-1']`; `commit()` writes once.
- [ ] **Step 2: Run** `node --test tests/web/read_only_timeline.test.mjs`. Expected: the new tests fail (writes recorded, no note).
- [ ] **Step 3: Implement** the interface and behavior above.
- [ ] **Step 4: Run** the same command, then `node --test tests/web/*.test.mjs tests/js/*.test.mjs`. Expected: PASS.

### Task 3: Nothing written into the node, and lossless undo

**Files:**
- Modify: `web/h3c_timeline.js`: `historyState` (497), `restoreHistory` (503), `writeTimeline` (630), `writeStillState` (636), `replaceTimeline` (1003).
- Modify: `web/h3c_story.js`: `replaceTimeline` (1003), plus the import of `unknownFeatures` and `readOnlyNote` (line 19).
- Create: `tests/browser/read_only_timeline.py`, following `tests/browser/new_generation.py` (routes serve checkout modules with a fixture `app` and `api`).

**Interfaces:**
- Produces: `TimelineHost.writeTimeline(text, typing = false, whole = false) -> boolean`. It refuses, returning `false` and writing nothing, when `!whole`, the text differs and the node's current Timeline has unknown features.
  - `restoreHistory` passes `whole = true`.
  - `writeStillState` throws `Error(readOnlyNote(...))` when refused.
  - `replaceTimeline(text) -> boolean` skips its load, save and schedule when refused.
  - `historyState()` stores the node's exact Timeline, as `dropReceipts(parseJSON(text))`, when it has unknown features.
  - The story writer's `replaceTimeline({node, widget}, text)` refuses in both branches when the widget's Timeline has unknown features, and says `readOnlyNote` in its panel.

- [ ] **Step 1: Write the browser test.** It builds a `TimelineHost` via `Object.create(TimelineHost.prototype)` with a widget holding `NEWER`, a stub editor, a real `TimelineHistory`, a saved-state stub and a story controller made with `Object.create` from the story module's class.
  - `writeTimeline`, `writeStillState` (expect the note as the error), `replaceTimeline` and the story writer's `replaceTimeline`, with and without `node.h3cTimeline`, leave `widget.value === NEWER`.
  - With the history at an earlier Timeline `X`, then `NEWER` captured: undo writes `X`, and redo writes `NEWER` byte for byte.
  - A real `TimelineEditor` on `NEWER`, in a page at 1440 × 1000, shows the note in its hint line, and `+ Clip`, Render and Generate are disabled. A screenshot goes to `.tmp/read-only-timeline.png`.
- [ ] **Step 2: Run** `uv run --with playwright python tests/browser/read_only_timeline.py`. Expected: FAIL (the widget changed, no note).
- [ ] **Step 3: Implement** the interfaces above.
- [ ] **Step 4: Run** the same command. Expected: it prints `pass` and reports no page errors. Look at the screenshot.

### Task 4: Documentation and full verification

**Files:**
- Modify: `guide/reference/troubleshooting.md` (new section "The Timeline opens read-only"), `CHANGELOG.md` (Unreleased, Fixed) and `tests/README.md` (the new browser smoke).

- [ ] **Step 1:** Write the guide section and the changelog entry: what the message means, that nothing in the file is lost, and to update the node pack, restart ComfyUI and refresh.
- [ ] **Step 2: Run** `node tools/module_versions.mjs --write`, then `node tools/module_versions.mjs`. Expected: no stale tags.
- [ ] **Step 3: Run** `node tests/run.mjs`. Expected: every JS and Python test passes, with no skips beyond the usual.
- [ ] **Step 4: Run** `uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/vlg-docs` and `git diff --check`. Expected: both clean.
- [ ] **Step 5: Commit** the product, test and doc files explicitly, by name. The pre-existing roadmap and local documents stay unstaged.
