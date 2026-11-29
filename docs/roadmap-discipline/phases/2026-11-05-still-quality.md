# P-H3 still quality

### Phase 14: v1.0.0 design and plan

- [x] **SQ1** (State: `passing` | Verification: `targeted regressions; full CPU suite; strict docs; fresh review; release receipt`)
  - *Evidence:* 2026-11-05: 120 JS + 240 Python tests pass on merged main; strict MkDocs passes; review finding covered; PR #39 merged, v0.12.5 published and both main checkouts verified at bc431498 with local files preserved.
  - *Behavior:* Generate P-H3 stills at recommended size independently of video sampling size; preserve reference pixels and semantic descriptions; require a single-instant prepared or manual prompt when imported video has no snapshot.
  - *Authorization:* User requested fixes, PR, merge, tagged release and fast-forward of development and active ComfyUI checkout. No GPU generation requested.
  - *Prior state:* v0.12.4 release complete; v1 modular plan remains awaiting review.
  - *Next:* Add red regressions, implement, verify and release.

## Verification

- Baseline: 116 JS + 230 Python. Red regressions reproduced small inherited size, first-reference padding, imported video fallback, dropped subject/style context, duplicate metadata and stale descriptions.
- Current full suite: 120 JS + 240 Python, zero skips; strict MkDocs passes. Real ComfyUI CPU scheduler resolves the linked size before sampling (no model loads).
- Fresh reviewer found duplicate context loss; fixed by merging context and regression. Self-review also added description source/cache-clear and native-tag checks.
- Ruling: use 8 MP by default, with 4 MP/custom selectable; preserve aspect and explicit size. No GPU render, browser session or service restart.
- Next: commit task files, create PR, verify checks, merge and release v0.12.5; fast-forward both main checkouts.

## Release receipt — 2026-11-05

- [PR #39](https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/pull/39), head 9dfc60a, merged as bc431498f7c9950e9d324f6c7afe0249d1ba012e. PR Docs and GitGuardian passed.
- Annotated v0.12.5 tag object 90158da82e6d306edd1593eb55a368b25a9fa364 peels to merge SHA; [release](https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/releases/tag/v0.12.5) published, not draft/prerelease.
- Fresh full suite on merged main: 120 JS + 240 Python, no skips. Both checkouts main/origin/main/tag match. All 18 released files match. Prior development files and 54 local custom-node files preserved by hash (recovery index intentionally updated).
- Installed at D:/Projects/ComfyUI_windows_portable/ComfyUI/custom_nodes/ComfyUI-H3-Continuity-Studio. Running host reports no H3C_PH3StillSize yet: restart ComfyUI and reload browser to activate Python changes. No service restart or GPU inference performed.
