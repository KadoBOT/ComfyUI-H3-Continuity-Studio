# Clip Take Clear, Delete Current Take, and Mobile Rebuild Button — Design

**Date:** 2026-12-05  
**Status:** Approved

## Intent & Why

Users need a direct way to empty a clip's active take without deleting the clip itself:
1. **Start a new take** — make the clip empty/unrendered while archiving its current take into `takes/` so it remains selectable in the Takes list.
2. **Delete current take** — make the clip empty/unrendered and permanently delete the active take's files from disk.
3. **Mobile/touch equivalent of `Ctrl+Click` on Generate clip** — `Ctrl+Click` (`⌘+Click` on Mac) triggers `queueBox(..., {rebuild: true})`, which generates a new ending when the following clip continues from this clip. Touch/mobile devices have no `Ctrl` key, so a dedicated button beside `Generate clip` is needed.

## Goals, Non-Goals & Anti-Goals

- **Goals:**
  - Archive the active clip take into `takes/` without `_follow_sequence` silently putting it back on the next status poll.
  - Permanently delete the active clip take's files (with confirmation and existing checkpoint/split/comp protection).
  - Expose a companion Rebuild-ending button next to `Generate clip` calling the exact same `{rebuild: true}` flow as `Ctrl+Click`.
- **Non-Goals:**
  - Changing backend wiring/reference validation for earlier clips (`timeline_node.py`).
  - Adding clear/delete-current actions to managed `projectAttached` API projects, bridges, or patches.
- **Anti-Goals:**
  - Mutating the user's clip seed to fake a cleared clip (changes Timeline state unexpectedly and breaks for imported clips).
  - Permanently deleting active take files that are still referenced by saved checkpoints, split clips, or active comps.

## Constraints

- Windows file locking: any take move or delete from the Studio must dispatch `h3c-takes-changing` before the request (so the viewer releases open `<video>` handles) and `h3c-takes-changed` + status refresh afterward.
- `tools/module_versions.mjs --check` must pass with 0 drift after any `web/*.mjs` edits.
- Mobile touch targets inherit the existing Studio 44px minimum height (`MOBILE_QUERY` / `pointer: coarse`).

## Approaches Considered

1. **Vacated marker in `manifest.json` + `/h3c/timeline/takes/clear` + `delete(scope="current")` + companion `boxRebuildButton` (Picked)**
   - Adds `manifest["vacated"]` (list of box IDs) pruned automatically in `store.write_manifest` whenever a box has an active entry in `manifest["segments"]`. `_follow_sequence` and `takes.status`'s fast-path check skip vacated boxes.
   - Companion button appears next to `boxRenderButton` whenever `keptEnding && !layer` (both desktop and mobile), calling the shared `runGenerate(true)` path.
2. **Roll a random seed on the clip to prevent auto-follow (Rejected)**
   - Silently mutates Timeline JSON, fails for imported clips (no seed match), and breaks users who want to re-render with the same seed after changing wiring/prompt.
3. **Mobile-only CSS button or always-visible Rebuild button (Rejected)**
   - `regeneration.py` treats `rebuild: true` identically to normal click when `!keptEnding`; showing the button whenever `keptEnding` is true avoids a no-op button on trailing/cut clips while remaining visible on both desktop and mobile whenever it applies.

## Decisions

- **Backend:**
  - `store.write_manifest` prunes any box ID present in `manifest["segments"]` from `manifest["vacated"]` and removes `"vacated"` when empty.
  - `takes.clear(body)` (`POST /h3c/timeline/takes/clear`): locks sequence, authorizes `"take_clear"`, checks `busy`, archives active box segment via `store.archive_box`, removes `full_video`/`draft_video`/`preview_video`/`partial_video`, adds `box_id` to `manifest["vacated"]`, writes manifest.
  - `takes.delete(body)` supports `scope="current"` for a box: enforces existing `project_store.referenced_takes` + timeline `source_take` protection, supports `apply=False` (dry run byte/count) and `apply=True` (deletes `<stem>.*`/`<stem>_*` directly inside sequence folder, removes segment from manifest, clears assembled video keys, adds `box_id` to `manifest["vacated"]`).
  - `takes._follow_sequence` and `takes.status` skip boxes listed in `manifest["vacated"]`.
- **Frontend:**
  - `web/h3c_takes.mjs`: `TakesClient` adds `clear: '/h3c/timeline/takes/clear'`. On `kind === 'box'` when `projectAttached !== true`, `In use:` row displays `New take` and `Delete` buttons (with existing inline confirmation for `Delete`, and a clear message pointing to `New take` if protected). Both clear `source_take`/`source_box`/`freeze`/`imported`/`import_name` on the clip if set and refresh Studio status.
  - `web/h3c_timeline.js`: guard `/clear` on attached projects like `/rate`.
  - `web/h3c_timeline_editor.mjs`: add `boxRebuildButton` (`rewrite` icon) next to `boxRenderButton` inside `.h3ctk-render`, sharing `runGenerate(rebuild)`, visible when `keptEnding && !layer`, disabled whenever `boxRenderButton` is disabled or during batch queueing.
