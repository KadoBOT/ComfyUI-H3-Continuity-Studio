# rebuild_v2 still reference capture

### Phase 14: v1.0.0 design and plan

- [x] **SR1** (State: `passing` | Verification: `targeted JS/Python reference tests; full suite`)
  - *Behavior:* Timeline supplies P-H3 Still references automatically without requiring manual IMAGE connections.
  - *Report:* rebuild_v2 fails with `Still recipe: references[1] (images.image_2) is missing, muted or invalid`.
  - *Scope:* Investigate saved workflow and recipe capture; smallest root-cause fix and regression tests. No GPU generation or service restart unless necessary and authorized.
  - *Prior focus:* V1-2 remains awaiting plan approval, unchanged. Existing dirty product/design files are preserved.
  - *Next:* User integrates PR #37 into their active ComfyUI checkout, then reloads and retries.
  - *Root cause:* captureRecipe required all eight optional autogrow sockets in the UI/API snapshot. Saved rebuild_v2 has only images.image_1 visible, so images.image_2 validation fails before backend reference injection. Old test fixtures incorrectly materialized all eight sockets.
  - *Fix:* Self-described P-H3 reference bindings use its known eight schema ports, with original node/scalar/legacy recipe validation retained. Both importing modules use a new cache version.
  - *Evidence:* Regression failed with exact reported message before fix; all 7 capture tests pass after fix, saved workflow shape passes, full node tests/run.mjs passes 113 JS + 230 Python with no skips.
  - *Installed:* Only web/h3c_stills.mjs, web/h3c_timeline.js and web/h3c_story.js copied after confirming installed files equal HEAD. Backups: C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/ComfyUI/user/default/h3c-backups/ph3-autogrow-20261105-065418. All three HTTP endpoints return bytes matching fixed source. No workflow rewiring, service restart or inference. Changes remain uncommitted.
  - *PR receipt (2026-11-05):* User requested commit/push to existing PR #37, branch fix/flf2va-endpoint-frames. Commit b9ebd60 includes only the five source/test/changelog files; pre-existing planning edits excluded. Fresh full suite: 113 JS + 230 Python, no skips. Push succeeded. User clarified the active ComfyUI checkout differs; the prior frontend copy/HTTP check does not prove their active session received the fix.
