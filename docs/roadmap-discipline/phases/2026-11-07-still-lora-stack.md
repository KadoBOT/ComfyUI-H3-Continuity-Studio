# P-H3 Still LoRA stack

### Phase 15: durable renders and stories

- [x] **SL1** (State: `passing` | Verification: `node tests/run.mjs`)
  - *Behavior:* P-H3 Still accepts an optional LORA_STACK of (filename, model strength, CLIP strength) entries, compatible with installed Easy Use. Native LoraLoader nodes apply entries in order before sigma shift and conditioning. Direct images and Studio candidates use the same stack. Unconnected, empty and disabled stacks retain the existing graph.
  - *Implementation:* Optional socket appended after existing image inputs; execute forwards the stack into graph expansion. Model and conditioning text encoder are patched; prompt upsampler stays independent. Studio already retains connected ancestors, verified by regression.
  - *Evidence:* RED observed missing socket and unexpected lora_stack argument. GREEN: 41 focused P-H3 tests; final node tests/run.mjs passes 191 JavaScript + 359 Python tests with no skips. git diff --check passes. Diff reviewed for native loader links, independent strengths, ordering and compatibility.
  - *Limit:* CPU graph/scheduler tests only; no GPU inference, deployment or service restart. LoRA weights must be compatible with P-H3-Image. Feature changes committed as27511c8 and released through SL2 below.
  - *Roadmap validation:* Three pre-existing historical errors remain: RS0 and V1-2 use in_progress rather than a legal feature state; V1-1 is passing without evidence. These unrelated entries were preserved.

- [x] **SL2** (State: `passing` | Verification: `node tests/run.mjs; PR checks; release and live HTTP`)
  - *Behavior:* User authorized PR creation/merge, tagged release, both development/installed checkout updates and idle ComfyUI restart with original flags.
  - *Plan:* v0.19.0 feature release; commit only feature code/tests/guide and changelog. Preserve unrelated local documents and installed untracked web files.
  - *Evidence:* Initial heads b7c1c58/v0.18.0; running ComfyUI PID29228 on port8188.

## Release receipt

PR58 https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/pull/58 merged as `88c6b27b6ba46bc2f01b2ee65f1514a9d48397c8`. Annotated v0.19.0 tag peels to that merge; GitHub release published (not draft/prerelease). Both main checkouts fast-forwarded to merge. Full suite passed191JS+359Python; strict MkDocs and independent read-only review passed, including connected/lazy CPU stack probes. Docs and GitGuardian PR checks passed.

Idle-only restart29228→40992 preserved all original launch flags. Live object_info exposes optional lora_stack of typeLORA_STACK; H3C_Timeline and frontend route healthy, queue0/0. All14 development and54 installed pre-existing local files preserved byte-for-byte. Receipts: `.tmp/still-lora-preservation.json`, `.tmp/v0190-restart.json`, `.tmp/still-lora-live-verification.json`. No GPU generation performed. Hard refresh ComfyUI to reload node definitions.
