# Render storage, story identity and mixed-format joins

### Phase 15: durable renders and stories

- [x] **RS0** (State: `passing` | Verification: `design accepted by user before code`)
  - *Behavior:* User request 2026-11-06: rendered videos must not disappear from the Timeline; one saved story must not multiply into versions; joining clips that differ in fps/HDR/codec/size (same AR) must apply one common format instead of refusing.
  - *Evidence (diagnosis, main ba53741, no code changed):*
    1. `timeline_node._status` rebuilds the full video synchronously inside the status request while holding `SEQUENCE_LOCK` (~10 min for 88 boxes). Every status call blocks/times out, the Studio shows all boxes unrendered ("Render 93 remaining" screenshot 2026-11-06 05:20).
    2. Status conflates "has a video" with "current": thumbnails only for `done`; any upstream edit hides rendered boxes. `layout_key` includes `audio_box_start`, so changing one box length invalidates every later box with the shared audio lane; `remembered`/memory-stamp checks cascade.
    3. Saved segments are matched by position (`by_index[index+1]`), not box id; inserting/removing/reordering a box shifts every later match.
    4. Destructive saves: queue renders with `preserve_following=False` move segments N..end into `takes/` (`store.archive_from`).
    5. Loading a saved story with any wiring difference (`sameStoryWiring`) assigns a random new `Project-xxxx` sequence: renders vanish (RV3/RV6).
    6. Story library identity is the workflow tab/graph id; load into another tab, import, wiring-conflict fork, `applyGeneration` default all mint new ids -> new library entries.
    7. `media.build_full_video` refuses segments with different fps/size/color space; `story_check` refuses non-24 fps; `seam_checks` refuses differing geometry.
  - *Evidence:* The user decided the outdated-box policy, duplicate merge and common join format on 2026-11-06 before any code (Decisions below); built as RS1 on `feat/durable-renders-stories` and released as v0.13.0 (RS2 receipt: PR49, merge b43a5c9).

## Decisions (user, 2026-11-06)

- Outdated boxes: keep video/thumbnail with an "outdated" badge and reason; they play in the full video; "Render remaining" only renders boxes with no clip.
- Existing duplicate saved stories: merge entries that point at the same Project folder into one story with versions; delete nothing.
- Join format: best of the clips: highest fps (repeat frames), HDR if any clip is HDR (convert SDR), largest size (scale). Aspect ratio must match.
- Branch `feat/durable-renders-stories` from main ba53741.

## RS1 implementation checkpoint — 2026-11-06 (branch feat/durable-renders-stories, uncommitted)

- Backend: `store.align/placed/free_stem/archive_box`; Timeline status/render/finish/takes match takes by box id; Save Segment archives only the rendered box's take; `preserve_following=False` paths removed; outdated status (`kept`), Render skips boxes with takes; full video planned under lock, encoded off-lock on a per-folder background thread (`full_video_state`, `h3c-full-video` event), commit only if segments unchanged; finish no longer archives takes of removed boxes.
- Media: `build_full_video` joins mixed fps/HDR/size (same AR) into the best format; new `color.py` (sRGB/HLG/PQ, BT.2408 white). `story_check` reads interpolated clips.
- Stories: load keeps the saved sequence and adopts the saved library identity; picker groups by folder OR title (live data: one title spans 7 folders, so folder-only would split it); versions show folder and rendered count; listing adds `rendered`.
- Studio: outdated badge/tooltip, Render counts boxes without takes, failed/timed-out status keeps last good clips, background-build note and refresh.
- Evidence: full suite 138 JS + 270 Python pass (baseline 131 + 247); new tests red on main for moved/changed boxes; strict mkdocs and diff check pass. Read-only dry run on real Project-b62045ea: 87 done, 1 outdated (box 25 prompt changed), 88 thumbs, manifest byte-identical. Real 48 fps HDR clips + 24 fps SDR synthetic joined to 48 fps HDR 2496x3328, 72/72 frames.
- Not done: no commit/PR/release/deploy/restart (not requested yet). Physical Studio check after deploy remains with user.

## RS2 release receipt — 2026-11-06 (user authorized commit/PR/merge/tag/fast-forward/restart)

- Commit e6d1d4d on feat/durable-renders-stories; PR https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/pull/49 merged as b43a5c98d99468e5d2f47adfa377a8558af42c71 after Docs build + GitGuardian pass.
- Annotated tag v0.13.0 peels to the merge; release https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/releases/tag/v0.13.0 (not draft/prerelease). CHANGELOG: 0.13.0 also carries the unreleased HEVC codec and PR47/48 fixes.
- Development and custom-node checkouts fast-forwarded to b43a5c9; unrelated local docs and the custom node's two untracked web review folders preserved. Roadmap/v1 docs deliberately left uncommitted.
- Restart: `.tmp/v0130-restart.ps1` waits for an idle queue (a user render was running, PID 7172), never cancels, relaunches with the original flags; receipt `.tmp/v0130-restart.json`.
