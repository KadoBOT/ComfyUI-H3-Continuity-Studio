# Story checkpoints and autosave implementation plan

**Goal:** Named, immutable checkpoints distinct from mutable autosaves, with a persistent autosave switch.

**Architecture:** Reuse saved-state storage and Story library controls. Checkpoints capture the local serialized workflow directly, never overlay subsequent workflow saves, and are opened as editable working copies. A workflow-level autosave preference gates both background library saves and workflow synchronization; explicit required saves remain available.

**Tech Stack:** Existing Python/aiohttp backend and vanilla JavaScript modules; no dependencies.

**Constraints:** Preserve all existing versions and media; do not touch live workflows or restart ComfyUI. User confirmed snapshots must preserve the Timeline exactly as seen, including videos. Work in `feat/story-checkpoints`, preserving unrelated local documents.

## Tasks

- [x] Add failing SavedState tests for disabled background sync and explicit flush; implement an enabled callback and force flag, preserving enabled behavior.
- [x] Add backend checkpoint tests covering immutability, exact local Timeline capture, labels, repeated names, invalid input, copied native media, and editable restoration; implement checkpoint storage/routes.
- [x] Add Save checkpoint and Autosave controls to existing Saved stories, label checkpoint entries, gate background saves including attached projects, and persist preference through ComfyUI settings. Test host flows and panel controls in isolated Chromium at desktop/mobile sizes.
- [x] Run full CPU tests, syntax/diff checks, strict docs; fix read-only review findings and update guide/recovery evidence. Leave feature branch reviewable; release only upon request.
