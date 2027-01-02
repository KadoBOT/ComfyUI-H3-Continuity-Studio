# Continuity preflight

Before GPU rendering begins, the **Batch Render** review modal runs **Continuity Preflight**—a zero-GPU guard that scans the planned batch and its upstream sequence dependencies in under 5 ms. It catches broken H3 timing grids, missing upstream prerequisites, disconnected same-scene cuts, and Cast/place schedule gaps before you spend GPU time rendering.

## Preflight vs. Continuity check

Studio provides two complementary checks at opposite ends of a render:

| Aspect | Continuity preflight | [The continuity check](check.md) |
| --- | --- | --- |
| **When it runs** | **Pre-render**, automatically inside the Batch Render modal (and attached as `preflight_warnings` / `preflight_summary` on `h3_plan_video` MCP plans). | **Post-render**, when you click **Check** or **Check rendered clips**. |
| **Cost** | **Zero GPU** (< 5 ms). Reads only Timeline metadata, schedules, visual memory links, and render status. | Reads rendered MP4 frames for CIELAB drift/FX/holds and optionally runs a Vision AI model. |
| **What it catches** | Timing grid conflicts, missing/outdated upstream clips, disconnected same-scene cuts, dropped or jumped locations, unannounced subject pop-ins, and dropped on-set cast. | Actual visual drift, exposure steps, corner vignette, grain/crackle, motion speed discontinuities, seam freezes, and Vision-detected wardrobe/prop/place mismatches. |
| **Recovery** | One-click **Auto-Fix Safe Continuity Gaps** (undoable) before queueing, or edit clips and re-check. | **Retake** renders a new take with a fresh seed while archiving the previous take. |

## The seven preflight warnings

Preflight sorts warnings in canonical render order and then by rule priority. Each item in the Batch Render guard panel displays a badge label, severity (`error` or `warning`), explanation, and suggestion:

| Rule kind | UI badge | Severity | What triggers it | Auto-fixable |
| --- | --- | --- | --- | --- |
| `timing_grid_conflict` | **Timing grid** | Error | An H3 timing or carry-grid violation: an orphan `Continue` clip after a track gap (`orphan_continue`), off-grid exact-length dropped frames on a predecessor (`drop_conflict`), a preceding clip with fewer visible frames than `context_frames` (`carry_conflict`), or a non-imported clip whose played length exceeds H3's maximum frame budget (`max_frames_exceeded`). | No (manual fix) |
| `upstream_prerequisite_missing` | **Upstream clip** | Error (unrendered) / Warning (outdated) | A queued clip continues from, loops to, or references via [Visual memory](visual-memory.md) (including FramePack Tier-1 landmarks) an upstream clip that is unrendered or outdated and not included in the current batch. | Yes (when **Include missing upstream clips** is On) |
| `disconnected_same_scene_cut` | **Disconnected cut** | Warning | A same-scene **Cut** (`cut: true`, `new_scene: false`) has Visual Memory set to `off`, causing H3 to forget the room and on-set characters across the cut. | Yes |
| `same_scene_place_drop` | **Place dropped** | Warning | A clip stays in the same scene as the preceding clip, which has an active `schedule.place`, but the clip's own `schedule.place` is unset. | Yes |
| `same_scene_place_jump` | **Location jump** | Warning | A clip changes `schedule.place` to a different location while its join is `continue` or `cut` (not **New scene**) and without `plate_changes`. | No (manual fix) |
| `unannounced_subject_pop_in` | **Subject pop-in** | Warning | A character or subject appears in a same-scene clip without already being on-set in the scene and without an entrance verb or camera-reveal cue (such as *enters*, *pan to*, *pull out*, or a reveal camera movement). | No (manual fix) |
| `same_scene_cast_drop` | **Cast drop** | Warning | An on-set character from the previous clip vanishes across a `Continue` join (or when a clip drops its entire schedule) without an exit cue or close-up/isolation framing cue (such as *close-up*, *push in*, or *rack focus*). | No (manual fix) |

### FramePack Tier-1 landmark dependency checks

When a clip uses **`framepack`** ([FramePack pyramid](visual-memory.md#framepack-pyramid-framepack)), Continuity Preflight mirrors FramePack's metadata-only Tier-0, Tier-1, and Tier-2 selection without touching disk latents or GPU memory. It evaluates the scene's Tier 0 root, scores up to **6** Tier-1 mid-history landmarks (combining novelty, scheduled entity coverage, recency, returned-place views on `New scene` cuts, and explicit `memories` pins), and checks the Tier 2 working horizon. If any required Tier 0, Tier 1 landmark, or Tier 2 source clip is unrendered or outdated and excluded from the batch, preflight flags it under **`upstream_prerequisite_missing`** (**Upstream clip**) so you can include it before rendering.

### Constant speed retiming bounds

Preflight accounts for non-destructive constant speed retiming (`speed` under `clip-edits-1`) when computing each clip's retimed visible duration and carry-grid compatibility:

- Valid constant playback speeds span **`0.25x` to `4.0x`** (`MIN_CLIP_SPEED = 0.25`, `MAX_CLIP_SPEED = 4.0`). Unset, invalid, out-of-range, or freeze-hold values normalize to `1.0x`.
- Retimed visible frames are rounded half-up (`floor(trimmed_frames / speed + 0.5)`). These retimed visible lengths govern track adjacency checks (`orphan_continue`) and carried-context checks (`carry_conflict`).
- Separately, `max_frames_exceeded` checks a non-imported clip's un-retimed played/generated frame count (not its retimed visible length). If that played frame count exceeds H3's maximum frame budget (`max_frames` for a fresh clip, or `max_frames - context_frames` for a continuing clip), preflight emits a **`timing_grid_conflict`** (**Timing grid**) error with `conflict_type: "max_frames_exceeded"`, advising you to shorten or split the clip.

## Batch Render preflight controls

Whenever preflight finds warnings—or right after you apply an auto-fix—the **Continuity Preflight** panel appears inside the Batch Render modal ([Timeline and clips](../build/timeline.md#rendering)) with four controls:

1. **`Auto-Fix Safe Continuity Gaps`** — Applies every eligible safe fix in a single undoable transaction and immediately re-runs preflight so you can see what was resolved and what still needs manual review.
2. **`Include missing upstream clips: On/Off`** — Toggle button (default **On**) controlling whether `Auto-Fix Safe Continuity Gaps` also expands the batch selection to pull in missing or outdated upstream continuation, visual memory, and loop-to-start prerequisite clips. Turn it **Off** if you want Auto-Fix to repair only metadata gaps (`schedule.place` and `memory`) without changing which clips are queued.
3. **`Undo Auto-Fix`** — Appears after an auto-fix runs. Clicking it reverts both the timeline metadata edits (`schedule.place` and `memory`) and any upstream clips added to the batch selection from that transaction.
4. **`Queue Render Anyway`** — Proceeds to queue the currently selected render steps without blocking on remaining continuity warnings.

## What one-click Auto-Fix changes

`Auto-Fix Safe Continuity Gaps` never rewrites prompts, deletes clips, or guesses story intent. It repairs only three deterministic, safe continuity gaps in **one undoable transaction**:

1. **`same_scene_place_drop`** (**Place dropped**): Carries the active scene's `schedule.place` onto the clip that dropped it.
2. **`disconnected_same_scene_cut`** (**Disconnected cut**): Upgrades the clip's Visual Memory from `off` to **`cast`** (when the clip has a Cast binding or carried place) or **`scene`** (otherwise).
3. **`upstream_prerequisite_missing`** (**Upstream clip**): When **`Include missing upstream clips: On`** is active, transitively adds missing or outdated upstream continuation, visual memory (including FramePack Tier-1 landmarks), and loop-to-start prerequisite clips to the batch selection in canonical render order.

Manual warnings (`timing_grid_conflict`, `same_scene_place_jump`, `unannounced_subject_pop_in`, and `same_scene_cast_drop`) are never silently altered; adjust the clip's length, join type, schedule, or prompt—or click **`Queue Render Anyway`** if the jump or framing is intentional.
