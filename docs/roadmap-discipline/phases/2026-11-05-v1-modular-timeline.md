# v1.0.0 modular Timeline (UI/UX only)

### Phase 14: v1.0.0 design and plan

**Northstar:** A stranger loads one workflow, selects their models, presses Run, and gets a finished two-clip video with a visible continuity join. Nothing else to configure. Complexity is split into plug-and-play nodes the user adds on demand.

**Hard constraint:** Business logic does not change. Only UI and UX change. The render engine keeps consuming the same Timeline JSON and producing the same outputs.

**Process requested by the user:** superpowers brainstorming -> design spec -> implementation plan; ponytail (smallest complete change); roadmap-discipline; grilling; impeccable for UI/UX (installed globally 2026-11-05; PRODUCT.md not yet written, `impeccable init` pending). Native ComfyUI components preferred, but user experience wins when native widgets hurt it. Skills other than impeccable are read from `C:/Users/ricar/.agents/skills/` (not in Claude's skill list).

- [x] **V1-1** (State: `passing` | Verification: `docs/superpowers/specs/2026-11-05-v1-modular-timeline-design.md exists, user-approved; builder check done`)
  - *Behavior:* Brainstorm and grill to a user-approved design spec.
  - *Evidence of need:* User-reported feedback: a user lost 12+ hours; example workflows are "empty templates". Verified 2026-11-05: 9 of 12 example workflows carry `{"version":1,"boxes":[]}` or no Timeline; the 3 with boxes hold one single "mountain lake" clip; none shows continuity. Others ask for a YouTube tutorial. User has no specific feature to point at: the problem is time to first success plus undiscoverable features.
  - *Decisions (user-approved 2026-11-05):*
    1. Headline acceptance test: load one workflow, pick models, Run, get a two-clip video with a visible continuity join; shipped pre-filled with working prompts (no empty boxes); workflow `models` metadata so ComfyUI offers to download missing models.
    2. State sharing: new `H3C_PROJECT` socket type. Add-on nodes take a project in and pass it on with their slice filled in; Timeline Core reads it. Business logic unchanged.
    3. Always-on core: boxes, prompt, length, seed, continue/cut/new-scene. Opt-in nodes: references and pictures, first/last frames, audio lanes, dialogue and timed text, bridges and transitions, visual memory, takes, continuity check, Story, Cast, context windows, stills.
    4. `H3C_Timeline` stays registered as legacy so saved workflows load; new nodes are the default in search and examples.
  - *Open (next grilling round):* where each add-on's editing UI lives (own node body vs Studio panel appearing when connected); sample asset size/licence; YouTube tutorial scope; impeccable `init` interview (PRODUCT.md); node naming/categories; migration path from legacy.
  - *Round 2 decisions (user, 2026-11-05):* Studio is the single editor; panels show only for connected add-ons. Three new add-ons (References, Sound, Continuity tools) plus existing Story, Context Windows, Join Chain and Stills nodes. Hello H3 example is core-only (no pictures, no endpoint). Core takes the name H3 Timeline; old node becomes H3 Timeline (classic), hidden from search. User records the tutorial video. H3C_PROJECT carries JSON and settings only; media sockets stay on the core (engine lazy loading untouched).
  - *Done:* PRODUCT.md written; spec `docs/superpowers/specs/2026-11-05-v1-modular-timeline-design.md` written and builder-checked; the builder's answers are in the spec as marked calls.
  - *Evidence:* The user approved the spec ("LGTM") on 2026-11-05, recorded under V1-2; the spec file exists and carries the builder's answers.

- [x] **V1-2** (State: `passing` | Verification: `docs/superpowers/plans/2026-11-05-v1-modular-timeline.md exists, user-approved`)
  - *Behavior:* Implementation plan via superpowers:writing-plans, minimal per ponytail. No code until V1-1 and V1-2 are approved. Implementation features get added to this ledger after plan approval.
  - *Done:* Plan written 2026-11-05. Spec approved (LGTM) and amended: planning found ~30 hard-coded `H3C_Timeline` checks (Timeline API profiles, native queue, takes, stills, story library, Studio); user chose to keep the id and add Guided/Full modes (`properties.h3c_ui`, absent = Full) instead of a new core id plus hidden classic.
  - *Evidence:* The user approved the plan on 2026-11-05 with native execution on branch `feat/v1-modular-timeline` (from origin/main c0f3a00). That branch's committed copy of this ledger (same path, pushed to origin) records the approval and the implementation entries V1-S1, V1-S2 and V1-3 to V1-9.
  - *Later:* The implementation (branch head 807b73d) went to PR38 https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/pull/38, which the user closed unmerged on 2026-11-05: "Closing for now: the approach will be revisited later. The branch is kept for reference." Those entries are not tracked here; reopening v1 starts from the branch's ledger.

### Phase 19: v1 Script Studio (UX rebuild)

**Northstar:** The Studio is a script, not a control panel. A film is a list of clips read top to bottom; the user renders a clip, watches it, decides, and fixes what is wrong from what they see. Design and prototype: `docs/superpowers/specs/2026-11-13-v1-studio-redesign/proposal.html`.

**Hard constraint:** UI and UX only. The Timeline JSON, the node, the API and the render engine do not change.

**Decisions (user, 2026-11-13):** the first proposal (same editor, new skin) was rejected; the script model was accepted. The word is "clip" ("shot" stays a stage inside a clip's prompt). Deciding after each clip is on by default and can be switched off. No feature list or Add menu. "Start building" given 2026-11-13; work is in the worktree `D:/development/rambrogi/work/h3c-script-studio` on branch `feat/v1-script-studio`, uncommitted until the user asks for a commit. SCR1 is built but recorded as `not_started`, not `active`, because SSR6 is the active feature of the main checkout; this phase runs in parallel in its own worktree.

- [ ] **SCR1** (State: `not_started` | Verification: `node tests/run.mjs; headless screenshots of the real Studio from .tmp/script_fixture.html`)
  - *Behavior:* Script view as the Studio's default on desktop: clips with prompt beside their last frame, the join line between clips (change it in place), "What happens next?" adds a clip by choosing its join. A Script / Time switch keeps the classic layout as the Time view. Narrow and phone screens keep the classic layout.
  - *Done:* `web/h3c_script.mjs`, wiring in `web/h3c_studio.mjs`, `tests/web/script_view.test.mjs` (10 tests). 315 JS + 484 Python pass on 2026-11-13. Seen in headless Edge against the real Studio modules with a fixture host.
  - *Not done:* not opened inside a running ComfyUI; the five `tests/browser/*.py` checks were not run (no Playwright in any local Python) and assume the classic layout is the default.
- [ ] **SCR2** (State: `not_started` | Verification: `none yet`)
  - *Behavior:* One Next button naming the next step; keep / try again after a render; the "stop after each clip" switch.
- [ ] **SCR3** (State: `not_started` | Verification: `none yet`)
  - *Behavior:* "Something's not right" (symptom to remedy) and the cost line before an action. The symptom list needs the user's review first.
- [ ] **SCR4** (State: `not_started` | Verification: `none yet`)
  - *Behavior:* In the Script: length, seed, pictures, sound, words, shots inside a clip, a second video, memory and bridge on the join, Cast row; the Time view rebuilt.
- [ ] **SCR5** (State: `not_started` | Verification: `none yet`)
  - *Behavior:* Start screen with working films, phone layout, the node's next step, guide screenshots.
