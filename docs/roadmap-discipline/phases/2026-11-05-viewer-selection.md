# Viewer selected-box preview

### Phase 14: v1.0.0 design and plan

- [x] **VS1** (State: `passing` | Verification: `focused regression; node tests/run.mjs`)
  - *Behavior:* Live preview is visible only for the selected rendering box; other selections show their own video or empty state.
  - *Scope:* Fix viewer routing and add a regression test. No live inference, deployment, PR, or unrelated design changes requested.
  - *Prior state:* SR1 complete on PR #37; V1-2 awaits review. Existing dirty files preserved.
  - *Next:* Review/integrate the local fix into the active ComfyUI checkout and reload the frontend.
  - *Root cause:* refreshPlayer selected any running preview regardless of editor.selected. host.runningBox() already reports the rendering box as a one-based number.
  - *Fix:* Gate previews by the selected rendering box, preserving existing video/empty-state routing and revoking unused preview object URLs. Bumped Studio import version.
  - *Evidence:* All three regressions fail before the fix and pass after it. Full node tests/run.mjs passes 116 JS + 230 Python with zero skips; syntax and diff checks pass. No live inference or deployment performed.
  - *Push receipt:* User authorized commit/push; 0905b41 contains only web/h3c_studio.mjs, web/h3c_timeline.js and tests/web/viewer_selection.test.mjs. Pushed to existing PR #37. Fresh full suite: 116 JS + 230 Python, zero skips. Unrelated design and local roadmap edits excluded.
  - *Release receipt:* User authorized merge, release and main fast-forward. PR #37 merged as e2b3631; annotated v0.12.4 tag and published GitHub release verified at that merge commit. Local main fast-forwarded to origin/main/e2b3631. Full suite on merged main passes 116 JS + 230 Python with zero skips. Nine uncommitted regular files preserved byte-for-byte across the switch; local roadmap receipt updated afterward. No live deployment.
