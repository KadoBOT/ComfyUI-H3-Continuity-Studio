# Batch Render Outdated Clips — Design Specification

**Date:** 2026-12-23  
**Status:** Ready for user approval

## 1. Intent & Problem

Today, triggering batch render (`Render remaining` in Studio or `▶ Render` on the ComfyUI node face) silently skips every clip and clip video layer whose status is `outdated` (a saved take exists on disk, so it still plays, but prompt, settings, visual memory, loop source, or predecessor continuity changed):

1. `TimelineEditor.remaining()` in `web/h3c_timeline_editor.mjs` excludes any clip or layer with `status === 'done' || status === 'outdated'`.
2. When every clip already has a take and only `outdated` clips remain (`remaining === 0`), the batch button switches to `"All rendered"` and disables itself, making batch re-rendering impossible.
3. `TimelineHost.queue()` in `web/h3c_timeline.js` posts identical untargeted runs through `QueueFeed`, and `H3TimelineNode.execute()` in `h3_continuity/timeline_node.py` always selects the first clip in `rules.render_order(parsed)` not in `taken` (where `taken` includes outdated takes).

When a user edits earlier clips or settings and still has unrendered clips later in the timeline (or has several outdated clips), skipping outdated clips either forces tedious one-by-one regeneration or renders later clips before fixing earlier ones, breaking render order and continuity.

**Goal:** Detect outdated clips and layers when batch render is triggered, let the user review and selectively include them in a pre-render dialog (with hard upstream/downstream prerequisite safety), and execute the resulting mixed batch in canonical render order while preserving compatible continuing clips and keeping untouched takes and edits safe on disk if a run fails or is cancelled.

---

## 2. Goals, Non-Goals & Anti-Goals

### Goals
- Keep a single clean batch render button in Studio (`TimelineEditor`) and on the ComfyUI node face (`TimelineFace`), enabled whenever there is any unrendered work **or** any outdated clip/layer.
- Zero extra friction when nothing is outdated: clicking batch render starts immediately with no dialog (preserving current untargeted behavior).
- When outdated clips or video layers exist on a native timeline, run a read-only preflight and open a native `<dialog>` review modal (Approach A) showing outdated items (checked by default) with their reasons, any hard upstream/downstream prerequisites and auto-included dependents, and the exact resulting render order.
- **Option 1 continuity rule (user-decided):**
  - If an outdated clip (e.g., Clip 2) is followed by a continuing clip (Clip 3, `!Cut`) that is currently `done` and overlap-compatible, re-render Clip 2 pinned to Clip 3's saved opening frames and leave Clip 3 untouched.
  - If Clip 2's change makes the overlap incompatible (e.g., length, resolution, context frames, missing latents), pull Clip 3 into the batch automatically (`locked_required`) and explain why; only pull Clip 4 if Clip 3 is itself incompatible with Clip 4 (preserving compatible later clips and keeping Studio UI and step-by-step MCP plans identical).
  - Whenever a clip's continuing follower is *also* in the batch (either checked as outdated or pulled in by an incompatible rebuild), never freeze the earlier clip's ending to the follower's old frames—generate a fresh ending (`unfreeze_ending: true`) so the follower carries from the new tail right after.
- **Upstream hard prerequisite locking (user-decided):**
  - Detect ComfyUI's hard runtime blockers (resolution mismatch, `guide_chain`/`plate_chain`/`text_chain` mismatch, predecessor visual-memory change, outdated visual-memory source for continuing clips, `context_frames` exceeding predecessor length).
  - Keep any outdated upstream clip checked and locked while an unrendered or checked clip requires it, and disable `Skip outdated` with an explanation when unrendered clips cannot run without outdated predecessors.
- Preserve canonical `rules.render_order(parsed)`:
  - Linear mode: clip index order `0..N-1`.
  - Track mode: `(box_start, index)` order, with loop-closing clip placed after the first clip when `loop_to_start` is enabled.
  - A clip's included video layers render immediately after its main clip, before the next clip.
  - Active non-bypassed bridges (pending bridges plus `done` bridges adjacent to any clip rendered in the batch) render after all clips and layers, in bridge order.
- Non-destructive mid-batch failure/cancellation: untouched takes stay active on disk; non-destructive clip edits (`trim_in`/`trim_out`) and randomized seeds are committed lazily right before each step posts (so later clips are untouched if an earlier step fails); a failed or interrupted step stops the queue immediately so no downstream step runs against a stale predecessor; full video assembly runs once at the end (`defer_full_video: true` on non-final steps).
- Full MCP & documentation parity per `AGENTS.md` / `.agents/skills/h3-mcp-parity/SKILL.md`.

### Non-Goals
- Changing `Render next`: it stays a single-step shortcut for the next *unrendered* clip/layer/bridge and remains disabled when `remaining === 0` *(designer call)*.
- Auto-including clips with `status === 'done'` and a soft `tail_changed` seam warning (those intentionally offer Keep as Cut / Insert Bridge / Re-render choices on the seam banner) *(designer call)*.
- Auto-rendering or auto-pulling imported clips (`box.imported === true`), missing imported media (`status === 'missing'`), or pinned non-destructive editorial clips (`source_take` splits and `freeze` holds) *(designer call)*.
- Auto-approving replacement bridge (`mode === 'replace'`) candidates: affected `done` replacement bridges are noted in the dialog as needing review after render, and only already-`pending`/`next` replacements are queued (matching today's `remaining()`).
- Changing managed Project API (`/h3c/api/v1`) planning semantics: `timeline_api/planning.py` already re-renders non-reusable (`outdated`) units for `selection: {kind: "all"}`. In managed mode, enabling the batch button when `remaining === 0 && outdated > 0` and submitting `{kind: "all"}` directly (without the native per-clip checkbox dialog) suffices *(designer call)*.

### Anti-Goals
- **Pre-archiving outdated takes before GPU execution:** Archiving outdated clips to `takes/` up front would wipe active playable takes if the user cancels or hits OOM mid-batch, and would destroy `saved` manifest metadata used for `references_changed` detection.
- **Freezing an outdated clip's ending to an old neighbor that is also queued:** Would bake stale frames into the newly rendered clip right before discarding the neighbor.
- **Mutating later clips' trims/patches/seeds upfront:** Would permanently strip non-destructive clip edits on Clips `k+1..N` even if Clip `k` fails or is cancelled before they run.
- **Silently converting pinned split (`source_take`) or `freeze` clips into fresh H3 generations.**
- **Racing downstream steps after a failure:** Queueing multiple dependent steps into ComfyUI simultaneously where Step 2 could begin before cancel arrives after Step 1 fails.
- **Leaking transient keys:** `unfreeze_ending` must never persist in saved timelines, manifests, or managed project documents.

---

## 3. Approaches Considered

| Approach | Summary | Trade-offs | Decision |
|---|---|---|---|
| **A. Review Dialog with Per-Clip Checkboxes + Ordered Run Plan** | Single smart batch button (enabled even when only outdated exist). Opens a native `<dialog>` when outdated items exist, with per-item checkboxes (default checked), upstream/downstream prerequisite locking, live render-order preview, `Skip outdated`, and `Render N in order`. | Slightly more dialog UI than a plain confirm prompt, in exchange for full transparency into *why* clips are outdated, required rebuilds, and one-click opt-out for any clip you want to keep. | **Selected** |
| **B. Lightweight 3-Button Confirm Dialog + Ordered Run Plan** | Same backend/button logic, but an all-or-nothing summary dialog (`Render all` / `Skip outdated` / `Cancel`) with no checkboxes. | Simpler modal, but cannot exclude a single outdated clip from the batch. | Rejected |
| **C. Split Button with Scope Menu (No Routine Dialog)** | Permanent toolbar split button switching `Unrendered only` vs `Include outdated`, popping a dialog only on incompatible rebuilds. | Saves a click once learned, but adds toolbar chrome and makes it easy to miss outdated clips or why they need re-rendering. | Rejected |
| *(Execution alternative)* Pre-archive outdated clips then run existing untargeted batch | Server archives outdated takes to `takes/`, then existing untargeted `QueueFeed` renders them. | Violates non-destructive cancel/failure invariant and breaks `references_changed` check. | Rejected |

---

## 4. Architecture & Detailed Design

### 4.1 Backend: Transient `unfreeze_ending` Per-Run Flag

Introduce a transient boolean run key `unfreeze_ending` in the submitted timeline JSON (alongside `render_box`, `defer_full_video`, `render_seed`, `rebuild_continuity`):

1. **Parsing & Validation (`h3_continuity/timeline_node.py`):**
   - Read `raw_unfreeze = raw_timeline.get("unfreeze_ending", False)` from `json.loads(timeline)`.
   - If `type(raw_unfreeze) is not bool`: raise `ValueError("H3 Timeline: unfreeze_ending must be true or false")`.
   - If `raw_unfreeze` is `True` and `parsed.render_box is None`: raise `ValueError("H3 Timeline: unfreeze_ending requires render_box")`.
   - If `raw_unfreeze` is `True` and `receipt is not None`: raise `ValueError("H3 Timeline: unfreeze_ending cannot be combined with rebuild_continuity")` *(designer call: keeps semantics unambiguous)*.
2. **Runtime behavior in `H3TimelineNode.execute()`:**
   - Resolve `following_idx = rules.following_index(parsed, parsed.render_box - 1)` when `parsed.render_box is not None`.
   - Update `scheduled_next` (around line 2706):
     - True when `raw_unfreeze` is `True`, or when `owner_job` has a pending attempt for `following_idx` (using `rules.following_index` instead of hardcoding `parsed.render_box` so Track mode matches consistently).
     - When `scheduled_next` is `True` and `receipt is None`, skip the blocking `regeneration.inspect()` check.
   - Update `rebuilding_next` (around line 3057):
     - True when `raw_unfreeze` is `True` or `owner_job` has a pending attempt for `following_index`.
     - When `rebuilding_next and not cut`: do **not** call `latents.build_ending(...)` (leave `ending = 0` so a fresh ending is generated), keep `segment.preserve_following = True` (the follower's existing take stays on disk untouched until the follower's own step runs and overwrites it), and append note `"Following continuation is scheduled for rebuilding in this batch."` (when driven by `raw_unfreeze`).
   - If a batch fails or stops after this step saves, the follower's old take remains playable on disk and is immediately flagged `stale_continuation` (`status === 'outdated'`) by `box_checks.stale_continuation_problem` because `prev_ending == 0` and `prev_created` changed—so pressing batch render later automatically detects it and offers to resume.
3. **Persistence isolation (never saved):**
   - Add `"unfreeze_ending"` to:
     - `h3_continuity/nodes.py` (`UNSAVED`)
     - `mcp_adapter/src/h3c_mcp/jobs.py` (`_TRANSIENT_RENDER_KEYS`)
     - `h3_continuity/timeline_api/contracts.py` (`line["not"]["anyOf"]`)
     - `h3_continuity/timeline_api/planning.py` (`selected_graph` pops `"unfreeze_ending"`)
     - `h3_continuity/timeline_node.py` does NOT copy `unfreeze_ending` into `segment.timeline` (so saved manifest entries never hold it), and `regeneration._fingerprint()` operates on parsed `Timeline` dataclass fields which exclude it.

---

### 4.2 Backend: Read-Only Batch Preflight (`POST /h3c/timeline/batch-plan`)

Add a focused module `h3_continuity/batch_plan.py` and register `BATCH_PLAN_ROUTE = "/h3c/timeline/batch-plan"` in `h3_continuity/routes.py` using `_run_cancellable(_SEQUENCE_EXECUTOR, batch_plan.request, body)`.

#### Request Payload
Same request shape as `POST /h3c/timeline/regeneration` (without `box`/`rebuild`), plus optional `selected_outdated`:
```json
{
  "name": "my_sequence",
  "timeline": "{...timeline JSON string...}",
  "settings": {
    "width": 768,
    "height": 512,
    "context_frames": 39,
    "carry_audio": true,
    "ref_image_size": "match",
    "audio_context_frames": 0,
    "pin_target_audio": false
  },
  "workflow": {},
  "timeline_node": "1",
  "selected_outdated": ["box:b2", "layer:l1"]
}
```
- `workflow` and `timeline_node` are optional (provided when any setting in `settings` is `null` due to a linked ComfyUI producer, resolved via `timeline_prepare.scalar` identically to `regeneration.request`).
- `selected_outdated` is optional: when omitted (`None`), defaults to **all** outdated boxes and outdated layers (used by MCP and initial dialog load). When provided (list of keys `"box:<box_id>"` / `"layer:<layer_id>"`), computes `steps` for that selection after applying bidirectional prerequisite locking.

#### Preflight Inspection (Read-Only under `nodes.sequence_read_lock(folder)`)
1. Parse timeline (`timeline_node.read_request(body)`), resolve linked scalar `known` settings, load & align manifest read-only (`store.load_manifest`, `store.align` on in-memory copy—never writing disk).
2. Identify **excluded editorial clips** (never auto-rendered, never auto-pulled, never converted into fresh H3 renders):
   - Imported clips (`rules.is_imported(parsed, i)`).
   - Pinned split / freeze clips (`stacks._box_source_take(parsed, i) is not None` or `stacks._box_freeze(parsed, i) is not None`).
3. Run `status_test(parsed, folder, entries, known, context, stale_cache={}, manifest=manifest)` to classify every non-excluded box into:
   - `done`: current saved take on disk.
   - `outdated` (`kept`): saved latents exist on disk, not `done`.
   - `pending`: no saved latents on disk (unrendered).
4. Compute canonical `order = rules.render_order(parsed)` and filter to eligible (non-excluded) boxes for `box_meta`.
5. Compute layer states via `layers.states(folder, parsed, manifest, taken, known, context, None)` and bridge/replacement states via `bridges.states(...)` and `replacement_candidates.states(...)`.
6. For **every eligible box** `idx` in `order`, compute dependency metadata `box_meta[box.id]`:
   - `id`, `number` (`idx + 1`), `status` (`"done" | "outdated" | "pending"`), `reason` (from `reasons.get(idx, "")`).
   - `following_id`: `parsed.boxes[after].id` if `after = rules.following_index(parsed, idx)` exists, `!rules.is_fresh(parsed, after)`, `after` is eligible (not imported/pinned), and `after` has a saved take (`done | outdated`); else `None`.
   - **Downstream overlap compatibility check** (only when `following_id` is not `None`):
     - If box `idx` has non-destructive trims (`trim_in > 0` or `trim_out is not None`), simulate its post-commit length (`effective_parsed`, matching `commitClipEditsForRender`'s exact visible-frame snap/exact calculation) before calling `regeneration._reason(folder, effective_parsed, resolved_known, idx, following_entry)` so preflight matches runtime post-commit length!
     - If any of `width`, `height`, `context_frames`, `carry_audio`, `ref_image_size` is `None`: `deferred = True`, `incompatible_rebuild = False`, `required_continuations = []`.
     - Else if `reason = regeneration._reason(...)` is non-empty:
       - `incompatible_rebuild = True`
       - `incompatible_reason = reason`
       - **`required_continuations = [following_id]`** *(immediate incompatible follower ONLY—NOT `regeneration.inspect()["affected"]`! The fixed-point loop recursively checks `following_id`'s own `incompatible_rebuild` against Clip 4, preserving compatible later clips under Option 1 and keeping Studio UI and step-by-step MCP identical.)*
   - **Upstream hard prerequisites (`upstream_prerequisites`)** — outdated eligible clips that MUST re-render before box `idx` can legally execute in `H3TimelineNode.execute()`, mirroring its runtime `ValueError` guards:
     1. *Continuing predecessor* (`prev_idx = rules.previous_index(parsed, idx)` when `!rules.is_fresh(parsed, idx)`, `prev_idx` is eligible and `outdated`, with saved entry `prev_entry` and `prev_tl = prev_entry.get("timeline") or {}`):
        - Resolution mismatch (`latents.py:108`): `width`/`height` resolved and `(prev_entry.get("latent_width"), prev_entry.get("latent_height")) != (width, height)` → `"Resolution changed"`.
        - Preview guides changed (`timeline_node.py:2939-2941`): `prev_tl.get("guide_chain", "") != rules.guide_chain(parsed, prev_idx, eff_ctx)` or (`rules.guide_chain(parsed, prev_idx, eff_ctx)` and `prev_idx not in done`) → `"Preview guides changed"`.
        - Appearance plates changed (`timeline_node.py:2942-2943`): `prev_tl.get("plate_chain", "") != rules.plate_chain(parsed, prev_idx)` → `"Appearance plates changed"`.
        - Timed text changed (`timeline_node.py:2944-2945`): `prev_tl.get("text_chain", "") != rules.text_chain(parsed, prev_idx, eff_ctx)` → `"Timed text changed"`.
        - Predecessor visual memory outdated (`timeline_node.py:2946-2947`): `rules.memory_sources(parsed, prev_idx)` and `prev_idx not in done` → `"Visual memory changed"`.
        - Context frames exceed saved predecessor length (`timeline_node.py:1406-1410` / `latents.py:112`): `context` resolved and available saved frames up to `trim_end` (`int(prev_entry.get("context_frames") or 0) + trim_end`, or saved latent frames when unedited) `< context` → `"Saved clip shorter than context frames"`.
     2. *Visual-memory sources* (`for src_idx, _, _ in rules.memory_sources(parsed, idx)` where `src_idx` is eligible and `outdated` with saved entry `src_entry`):
        - Continuing clip with outdated memory source (`visual_memory.py:62-64`): `!rules.is_fresh(parsed, idx)` and `src_idx not in done` → `"Visual memory source is outdated"`.
        - Memory source resolution mismatch, even across a Cut (`visual_memory.py:66-69`): `width`/`height` resolved and `(src_entry.get("latent_width"), src_entry.get("latent_height")) != (width, height)` → `"Visual memory source resolution changed"`.
     - Deduplicate by `prereq_box_id` (keeping the first/primary reason).
   - **Non-frozen downstream soft dependents (`memory_loop_dependents`)** — saved eligible clips invalidated whenever box `idx` renders:
     - If `rules.first_clip_index(parsed) == idx`: any saved eligible box `other_idx != idx` where `rules.is_loop_closing(parsed, other_idx)` → `{id: other.id, number: other_idx + 1, kind: "loop", reason: f"Loops to Clip {idx + 1}"}`.
     - Any saved eligible box `other_idx != idx` whose `rules.memory_sources(parsed, other_idx)` or saved `entries[other_idx + 1]["timeline"]["memories"]` references `box.id` → `{id: other.id, number: other_idx + 1, kind: "memory", reason: f"Uses visual memory from Clip {idx + 1}"}`.
   - *Known limitation (matching `/h3c/timeline/status` and `/h3c/timeline/regeneration`):* pixel-level `references_changed` on an external wired image node cannot be hashed without executed tensors during HTTP preflight; `H3TimelineNode.execute()` still detects it at run time as before.
7. Collect bridge metadata `bridges_meta` (in timeline bridge order) for all active non-bypassed bridges & replacements:
   - `{id: bridge["before"], number: idx + 1, prev_id: prev_box_id, mode, status, can_auto_render: bool, is_replacement: bool, has_selected_candidate: bool}`.
   - `can_auto_render` matches `remaining()`: for non-replacement bridges, `status not in ("done", "problem")`; for replacements, `status in ("pending", "next")`.

#### Deterministic Bidirectional Fixed-Point Resolution (`resolve_steps`)
Implemented identically in `h3_continuity/batch_plan.py` (server) and `web/h3c_batch_render.mjs` (browser live recalculation on checkbox toggle):

1. Inputs: `order`, `box_meta`, `layers_meta`, `bridges_meta`, `selected_outdated` (set of `"box:<id>"` and `"layer:<id>"` keys).
2. **Core closure helper `expand(seed_boxes)`:**
   - Starts with `included = set(seed_boxes)`, tracks `hard_reasons` (`box_id -> {direction: "downstream" | "upstream", caused_by_id, caused_by_number, reason}`) and `auto_dependents` (`box_id -> {caused_by_id, caused_by_number, kind, reason}`).
   - Repeats until no new `box_id` enters `included`:
     - Iterate `box_id` in `order` where `box_id in included`:
       - `meta = box_meta[box_id]`
       - **Downstream hard continuation:** if `meta.incompatible_rebuild`, for each `dep_id` in `meta.required_continuations` (in `box_meta`): add `dep_id` to `included` and record `hard_reasons.setdefault(dep_id, {direction: "downstream", caused_by_id: box_id, caused_by_number: meta.number, reason: meta.incompatible_reason})`.
       - **Upstream hard prerequisite:** for each `pre` in `meta.upstream_prerequisites` (in `box_meta`): add `pre.id` to `included` and record `hard_reasons.setdefault(pre.id, {direction: "upstream", caused_by_id: box_id, caused_by_number: meta.number, reason: pre.reason})`.
       - **Downstream soft memory/loop (`done` clips only):** for each `dep` in `meta.memory_loop_dependents` (in `box_meta`): if `box_meta[dep.id].status == "done"`, add `dep.id` to `included` and record `auto_dependents.setdefault(dep.id, {caused_by_id: box_id, caused_by_number: meta.number, kind: dep.kind, reason: dep.reason})`. *(If `box_meta[dep.id].status == "outdated"`, it is already checked by default in the dialog; if the user explicitly unchecks it, we do NOT hard-lock it since the upstream clip can still render without error—instead the dialog shows a subtle hint `"May remain outdated after Clip N re-renders"`.)*
3. **Seed & lock computation (prevents checkbox lock deadlocks):**
   - `unrendered_seeds = {id for id, m in box_meta.items() if m.status == "pending"}`
   - `user_selected_boxes = {id for id, m in box_meta.items() if m.status == "outdated" and f"box:{id}" in selected_outdated}`
   - Run `full = expand(unrendered_seeds | user_selected_boxes)` → produces final `included_boxes` and `auto_dependents`.
   - **Per-checkbox lock status (`locked_required`):** An outdated box `X` is locked checked iff `X` is pulled into `expand(unrendered_seeds | (user_selected_boxes - {X}))`!
     - If `X` is pulled in by `expand(unrendered_seeds)` (required by an unrendered clip): `X` stays locked even on `Select none`, and `skip_outdated_blocked = {blocked: true, blockers: [...]}` disables **`Skip outdated`** with a concrete explanation (`"Clip 3 requires Clip 1 to re-render first (Resolution changed)"`).
     - If `X` is pulled in only because another outdated clip `Y` is checked: `X` is locked with `"Required by Clip Y"` while `Y` is checked, and **automatically unlocks** when the user unchecks `Y` or clicks `Select none`!
   - *(Note on `unrendered_seeds` with `Skip outdated`: `skip_outdated_blocked` checks `expand(unrendered_seeds) - unrendered_seeds`: if any outdated box is forced by `unrendered_seeds`, skipping outdated is guaranteed to fail, so `Skip outdated` is disabled with that reason!)*
4. **Emit ordered `steps`:**
   - For each `box_id` in `order`:
     - If `box_id in included_boxes`:
       - `meta = box_meta[box_id]`
       - `unfreeze_ending = bool(meta.following_id and meta.following_id in included_boxes)`
       - `role`: `"unrendered"` (`status == "pending"`), `"forced_outdated"` (`status == "outdated"` and in `locked_required`), `"outdated"` (`status == "outdated"`), or `"forced"` (`status == "done"`).
       - Append `{kind: "box", id: box_id, number: meta.number, role, reason, unfreeze_ending}`.
     - Immediately after `box_id`, for each layer belonging to `box_id` (in layer order):
       - Include if `layer.status in ("pending", "waiting", "next")` (parent clip has a take or is in `included_boxes`) OR (`layer.status == "outdated"` and `"layer:" + layer.id` in `selected_outdated`).
       - Append `{kind: "layer", id: layer.id, box_id: box_id, box_number: meta.number, label: layer.label, role: "unrendered" | "outdated"}`.
   - After all clips and layers, iterate `bridge` in `bridges_meta`:
     - `touches_included = (bridge.id in included_boxes) or (bridge.prev_id in included_boxes)`
     - If `bridge.is_replacement`:
       - If `bridge.can_auto_render`: append `{kind: "bridge", id: bridge.id, number: bridge.number, mode: bridge.mode, role: "unrendered"}`.
       - Else if `touches_included and bridge.has_selected_candidate`: add to `affected_replacements`.
     - Else (standard `insert` / `flf2va` / `edit` bridge):
       - If `bridge.can_auto_render`: append `{kind: "bridge", id: bridge.id, number: bridge.number, mode: bridge.mode, role: "unrendered"}`.
       - Else if `bridge.status == "done" and touches_included`: append `{kind: "bridge", id: bridge.id, number: bridge.number, mode: bridge.mode, role: "affected"}`.
   - Tag `defer_full_video`: `True` on every step `0 .. len(steps) - 2`, `False` on the final step `len(steps) - 1`.

#### Response Payload
```json
{
  "ok": true,
  "order": ["b1", "b2", "b3", "b4", "b5"],
  "unrendered_count": 1,
  "outdated_items": [
    {
      "key": "box:b2",
      "kind": "box",
      "id": "b2",
      "number": 2,
      "label": "Clip 2",
      "reason": "Its prompt or box settings changed since it was rendered.",
      "deferred": false
    }
  ],
  "box_meta": { "...": "..." },
  "layers_meta": [ "..." ],
  "bridges_meta": [ "..." ],
  "steps": [ "..." ],
  "locked_required": { "...": "..." },
  "auto_dependents": { "...": "..." },
  "skip_outdated_blocked": { "blocked": false, "blockers": [] },
  "affected_replacements": [ "..." ]
}
```

---

### 4.3 Frontend: Button States, Review Dialog & Lazy Sequential `QueueFeed`

#### Button Labels & Enabled States (`web/h3c_timeline_editor.mjs`, `web/h3c_timeline_face.mjs`, `web/h3c_timeline.js`)
- Add `TimelineEditor.outdatedCount()`:
  - Returns `0` when `this.stale || !this.status?.ok`.
  - Counts eligible (non-imported, non-`source_take`, non-`freeze`) boxes with `statusOf(box)?.status === 'outdated'` plus outdated video layers (`video.status === 'outdated'`) of eligible boxes.
- In `TimelineEditor.renderHead()`:
  - `remaining = this.remaining()`, `outdated = this.outdatedCount()`.
  - `renderButton` label:
    - `count && !remaining && !outdated` → `'All rendered'`
    - `remaining > 0 && outdated > 0` → `` `Render ${remaining} remaining (+${outdated} outdated)` ``
    - `!remaining && outdated > 0` → `` `Re-render ${outdated} outdated` ``
    - otherwise → `` `Render ${remaining} remaining` ``
  - `renderButton.disabled`: `hasVideo === false || (!remaining && !outdated) || queuing || feeding || !seedValid || readOnly.length > 0`.
  - `renderNextButton.disabled`: `hasVideo === false || !remaining || queuing || feeding || !seedValid || readOnly.length > 0`.
  - Tooltips clearly explain all 4 states.
- In `TimelineFace.update()` & `TimelineHost.showProgress()`:
  - Pass `canRenderNext: !editor.renderNextButton.disabled` and `canRenderAll: !editor.renderButton.disabled` alongside `canRender: !editor.renderButton.disabled` (backward-compatible with existing callers/tests).

#### Review Dialog (`web/h3c_batch_render.mjs`)
- New self-contained ES module (no ComfyUI imports so Node tests run directly):
  - `resolveBatchSteps(plan, selectedKeys)`: exact JS counterpart to Python's `resolve_steps`.
  - `openBatchRenderDialog({plan, mount})`: native `<dialog class="h3cb-batch-dialog">` matching Studio's dark theme (`#1d2027` background, `#2c313c` border, `#dfe3ea` text, `#3d6bb8` primary button, amber `#f0c47a` outdated accents, `z-index: 1600`, `::backdrop` `rgba(8, 10, 14, 0.68)`).
  - **Layout & interactions:**
    - **Header:** Title (`"Include outdated clips in this batch?"` when `plan.unrendered_count > 0`, else `"Re-render outdated clips?"`), subtitle, and close `×` button.
    - **Selection bar** (when `outdated_items.length >= 2`): `"Select all"` / `"Select none"` links (`Select none` clears all user-checked items; only items required by unrendered clips remain locked checked).
    - **Outdated item list** (scrollable container):
      - One row per outdated clip or outdated video layer in canonical render order.
      - Checkbox (all checked by default), item label (`Clip 2` or `Clip 2 · Video 2.2`), and reason text.
      - If `item.deferred`: amber badge `"Overlap checked on run"`.
      - If locked by `locked_required[item.id]`: checkbox stays checked & `disabled`, with badge `"Required by Clip N"` and reason tooltip.
      - When checked, any `done` clips pulled in by this item (`locked_required` or `auto_dependents` with `caused_by_id === item.id`) render underneath as indented sub-rows: `↳ Also rebuilds Clip 3 — <reason>` or `↳ Also updates Clip 5 — Loops to Clip 1`.
      - If unchecked while another checked clip lists it in `memory_loop_dependents`: subtle non-blocking hint `"May remain outdated after Clip N re-renders"`.
    - **Affected replacement notice** (conditional): shown when `affected_replacements.length > 0`.
    - **Render order preview:** Live chip/arrow strip (`Clip 2 ⟳ → Clip 3 ↳ → Clip 4 (new) → Clip 5 ⟳ → Bridge 2→3`), collapsing cleanly past 12 steps with `+N more` and full sequence in tooltip / toggle.
    - **Footer:**
      - `Cancel` (Esc and backdrop click also resolve `{action: 'cancel'}`).
      - `Skip outdated (${unrenderedStepCount})` — shown only when `unrenderedStepCount > 0`; **disabled** with explanatory tooltip when `skip_outdated_blocked.blocked === true` (e.g., `"Clip 3 requires Clip 1 to re-render first (Resolution changed)"`).
      - Primary button:
        - When `unrenderedStepCount > 0`: `` `Render ${steps.length} in order` ``
        - When `unrenderedStepCount === 0`: `` `Re-render ${steps.length} in order` `` (disabled when `steps.length === 0`).
    - Keyboard accessibility: `Escape` cancels; focus starts on the primary confirm button and restores to the triggering button on close.

#### Execution Flow (`web/h3c_timeline_editor.mjs`, `web/h3c_timeline.js`, `web/h3c_queue_feed.mjs`)
1. `TimelineEditor.queue()`:
   - Checks `promptDraftsReady()`, refreshes status if `stale || !status?.ok || status.unavailable`.
   - Computes `remaining = this.remaining()` and `outdated = this.outdatedCount()`.
   - If `!remaining && !outdated`: return.
   - If `this.host.isManaged?.()`: call `await this.submit(Math.max(1, remaining + outdated))`.
   - If `!outdated`: fast-path `await this.submit(remaining)` (unchanged).
   - Otherwise (`outdated > 0` on native workflow):
     - Guard against concurrent dialog/preflight (`if (this.batchDialogOpen || this.queuing || this.host.feeding?.()) return`).
     - Call `this.host.batchPreflight()`: flushes unsaved edits, records `snapshot = stringifyJSON([requestBody(), project?.revision])`, resolves linked workflow snapshot if any setting is `null`, and POSTs `/h3c/timeline/batch-plan`.
     - If `!preflight?.ok`: show error via `setStatus` and return.
     - If `!preflight.outdated_items?.length`: fall back cleanly to `if (this.remaining() > 0) await this.submit(this.remaining())`.
     - Open `openBatchRenderDialog({plan: preflight})`.
     - On `'cancel'`: return.
     - Verify snapshot unchanged since preflight; if changed, report `"The Timeline changed while reviewing the batch; press Render again."` via `setStatus` and return.
     - On `'skip_outdated'`: `await this.submit(this.remaining())`.
     - On `'render'`:
       - If no step in `steps` is an outdated/forced/affected re-render: `await this.submit(this.remaining())`.
       - Else: call `await this.submitSteps(steps)` → `this.host.queueSteps(steps)`.
2. `QueueFeed` (`web/h3c_queue_feed.mjs`):
   - Update `_postNext()` to call `await this.post(this.posted)` (passes the 0-based step index; backward-compatible with existing 0-arg `post()` callbacks).
3. `TimelineHost.queueSteps(steps)` (`web/h3c_timeline.js`):
   - Same guards as `queue()` (`promptDraftsReady`, `if (this.feed) throw ...`, `submitting = true`).
   - Fetches `/object_info` once.
   - **Lazy per-step preparation inside `postStep(stepIndex)`:**
     - Resolves `step = steps[stepIndex]` by stable ID (`box.id` / `layer.id` / `bridge.before`) against current `this.editor.state.boxes` (throwing clearly if removed).
     - Immediately before posting this step only (never touching later steps):
       - For `box` steps: if `model.hasRenderableClipEdits(state, idx)` (trimmed clips), backup `box`, call `undoStep()`, `model.commitClipEditsForRender(state, idx, context)`, roll randomized/missing seed, and `editor.commit()`; if `postRun` throws before ComfyUI accepts the prompt, restore `editBackup`.
       - For `layer` steps: roll randomized/missing seed on that layer and `editor.commit()` if changed.
     - Updates `this.requested` / `this.requestedBridge` so `progress()` shows the active clip/bridge accurately.
     - Calls `this.postRun(definitions, boxNum, bridgeId, label, null, layerId, {unfreezeEnding: Boolean(step.unfreeze_ending), deferFullVideo: stepIndex < steps.length - 1})`.
   - If `steps.length === 1`: calls `await postStep(0)` directly.
   - If `steps.length > 1`: starts `new QueueFeed({total: steps.length, ahead: 1, post: postStep, ...})`.
     - **`ahead: 1`** guarantees Step `k+1` is never prepared or posted until Step `k` emits `execution_success`—eliminating any race where ComfyUI could execute a continuing clip against a stale predecessor or mutate later clips' trims/seeds before an earlier step succeeds.

---

### 4.4 MCP Adapter, Coverage & Documentation Parity (`AGENTS.md`)

1. **`h3_continuity/agent_api/coverage.json`:**
   - Add `"POST /h3c/timeline/batch-plan"` with `"status": "mcp_covered"`, `"tools": ["h3_plan_video"]`.
2. **`mcp_adapter/src/h3c_mcp/context.py` (`VideoSelection`):**
   - Add typed fields (default `False`, fully backward-compatible):
     - `include_outdated: bool = False` — when `kind == "all"` on native targets, plan the next step in canonical batch order including outdated clips/layers, required rebuilds, and affected bridges.
     - `unfreeze_ending: bool = False` — for native `kind == "boxes"` renders whose continuing follower is being rebuilt next; generates an unfrozen ending without archiving the follower up front.
   - `wire_native()` forwards both when `True`; `wire_managed()` omits `include_outdated` (managed `all` already renders stale units) and raises `StudioError(..., code='unsupported_target_operation')` if `unfreeze_ending=True` is requested on a managed target.
3. **`mcp_adapter/src/h3c_mcp/jobs.py` (`NativeJobs._prepare`):**
   - Add `'unfreeze_ending'` to `_TRANSIENT_RENDER_KEYS`.
   - When `kind == 'all'` and `selection.get('include_outdated')`:
     - POST `/h3c/timeline/batch-plan` with `{name, timeline, settings, workflow: api, timeline_node: node}`.
     - Pick `steps[0]` (if any) as `unit` (`box` / `layer` / `bridge`), attach `batch_plan` summary (`total_steps`, `outdated_count`, `steps`, `affected_replacements`) to the returned `plan` dict, and if `steps[0]` has `unfreeze_ending: True`, inject `line['unfreeze_ending'] = True` and skip the blocking continuity preflight for that step.
   - When `kind == 'boxes'` and `selection.get('unfreeze_ending')`:
     - Reject combining with `rebuild_continuity` (`invalid_arguments`); otherwise inject `line['unfreeze_ending'] = True` and skip the blocking continuity preflight.
4. **`mcp_adapter/src/h3c_mcp/tools/timeline.py`:**
   - Declare `'POST /h3c/timeline/batch-plan'` in `h3_plan_video`'s `@studio_tool(..., routes=(...))` tuple and update its docstring.
5. **Docs & shipped end-user skills:**
   - Update `docs/MCP.md` (`h3_plan_video` / `h3_render_video` `VideoSelection` fields `include_outdated`, `unfreeze_ending`).
   - Update `guide/automation/mcp.md` (and any Studio rendering guide page describing `Render remaining`).
   - Update `skills/h3-continuity-api/SKILL.md` to document `include_outdated=True` and `unfreeze_ending=True`.

---

## 5. Decisions & What's Left to the Builder

### Decisions Recorded
- **User-decided:**
  - Approach A (review dialog with per-clip checkboxes, live render order, `Skip outdated`, and `Render N in order`).
  - Option 1 continuity behavior (preserve compatible continuing clips; rebuild downstream only when overlap is incompatible; never pin an outdated clip's ending to a continuing clip that is also queued in the same batch).
  - Bidirectional upstream hard-prerequisite locking in the dialog (lock required upstream outdated clips and disable `Skip outdated` with explanation when unrendered clips cannot legally run without them).
- **Designer calls (for user check during approval):**
  - `required_continuations` locks only the immediate incompatible continuing follower (`[following_id]`) and relies on fixed-point recursion for further clips—so compatible downstream clips (e.g. Clip 4 when Clip 3 is compatible with Clip 4) stay preserved under Option 1 and Studio UI matches step-by-step MCP.
  - Pinned editorial clips (`source_take` splits and `freeze` holds) are excluded from batch auto-inclusion (like `imported` clips) so batch rendering never silently turns them into fresh H3 generations.
  - For trimmed clips (`trim_in`/`trim_out`), preflight evaluates post-commit lengths and `commitClipEditsForRender()` + randomized seed rolling happen lazily per step right before posting—keeping later clips untouched if an earlier step fails.
  - `Render next` stays strictly for the next *unrendered* item and remains disabled when `remaining === 0`.
  - Soft `tail_changed` seam warnings (`status === 'done'`) are not auto-pulled into the outdated batch list.
  - Managed projects (`/h3c/api/v1`) enable the batch button when `outdated > 0` and submit `{kind: "all"}` directly (managed planning already includes stale units).
  - Explicit mixed/re-render batches run through `QueueFeed` with `ahead = 1` so a failure never races a continuing clip into ComfyUI against a stale predecessor.
  - Visual-memory / loop-to-start dependents that are `done` are auto-included; if already `outdated`, they stay uncheckable with a soft hint rather than hard-locked.
  - Combining `unfreeze_ending: true` with `rebuild_continuity` on the same run is rejected with a clear `ValueError`.
  - `POST /h3c/timeline/batch-plan` is wired into MCP `h3_plan_video` (`VideoSelection.include_outdated`) for full parity.

### Left to the Builder
- Exact CSS token spacing, responsive breakpoints, and DOM helper structure inside `web/h3c_batch_render.mjs` (consistent with `h3cl-dialog`).
- Module cache-busting hashes via `node tools/module_versions.mjs` for any modified/added `.mjs` files.
- Exact test fixtures, edge-case coverage, and doc wording updates.
- Required verification gates before completion:
  - `node tools/module_versions.mjs --check`
  - `node tests/run.mjs`
  - `python -m unittest discover -s tests -t . -p test_mcp_coverage_guardrail.py -v`
  - `uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v`
  - `uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site`
