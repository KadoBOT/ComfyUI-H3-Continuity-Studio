### Phase 16: MiniMax H3 Image Still

- [x] **MI4** (State: `passing` | Verification: `Full suite and strict docs; merged PR; published v0.21.1 tag/release; both checkouts fast-forwarded with local files preserved`)
  - *Behavior:* Publish the MiniMax LoRA fix and fast-forward development and installed ComfyUI custom-node checkouts.
  - *Authorization:* User explicitly requested PR, merge, tagged release and both checkout updates on 2026-11-11. No service restart or core update requested.
  - *State:* Complete: PR72 merged as 56e8a0cc259590a9f6e558511932ebab74536570; annotated v0.21.1 tag and published release verified on the same SHA. Both development and installed custom-node main match. No runtime restart or core update.
  - *Evidence:* Fresh 240 JS + 410 Python and strict docs/diff checks pass. Commit d68baae pushed; PR72 https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/pull/72 created and linked. Installed main e6a37dc clean; 46 unrelated development files backed up under .tmp/minimax-lora-release-preservation.
  - *Release evidence:* PR72 Docs and GitGuardian passed; no requested reviews. Merge tree identical to tested d68baae. Remote v0.21.1 peels to 56e8a0c; release published 2026-11-11T07:45:42Z, neither draft nor prerelease. Both checkouts main at that SHA; four product files byte-identical and 46 unrelated development files hash-preserved, installed checkout clean. Receipts .tmp/minimax-lora-release-preservation/receipt.json and .tmp/minimax-lora-release-verification.json. All prior local roadmap documents retained.
  - *Next:* No publication/update work remains. ComfyUI must be restarted to load the new Python socket; service restart and GPU generation were not part of this request.

- [x] **MI3** (State: `passing` | Verification: `node tests/run.mjs`)
  - *Behavior:* MiniMax H3 Still accepts and applies the optional LORA_STACK input with the same semantics as P-H3 Still.
  - *Scope:* User reported missing stack support on 2026-11-11. Diagnose native node and Studio recipe propagation, add a regression, implement the smallest compatible fix. No release or live deployment requested.
  - *Evidence:* RED confirmed missing optional socket and unexpected lora_stack argument. GREEN: 9 focused tests and full node tests/run.mjs (240 JS + 410 Python, no skips); strict MkDocs build and git diff --check pass. Socket appended after image inputs; native LoraLoader chain patches model and CLIP in stack order, preserving independent strengths and skipping disabled entries. Regression confirms Studio recipe ancestry already retains connected stacks. Guide and Unreleased changelog updated. Small diff manually reviewed against P-H3; no new dependency or frontend edit.
  - *Limit:* Local uncommitted fix on feat/minimax-h3-image-still at 19deef0. CPU graph/scheduler verification only; no GPU inference, release, deployment or restart. Prior local documents preserved.
  - *Next:* No implementation work remains. Release/deploy only if requested; use compatible MiniMax H3 Image LoRAs.

- [x] **MI1** (State: `passing` | Verification: `node tests/run.mjs`; strict guide build; HF checksums)
  - *Behavior:* A single MiniMax H3 Image node connects directly to Timeline still_recipe, with native sampling, prompt and reference bindings.
  - *Evidence:* Native upstream support verified. New node, recipe capture, scene references, Story identification, API coverage, wired example and guide implemented locally. 240 JS + 406 Python pass, strict docs/module tags pass, independent review clear. INT8 ConvRot (20,979,314,802 bytes), W4A8 (12,549,794,530 bytes), image VAE (1,168,505,312 bytes) SHA256 verified against official HF metadata. Shared Qwen3-VL encoder already installed. No live deployment or GPU image generation.
  - *Ruling:* Preserve modified, busy ComfyUI core; do not restart or auto-update it during the user's renders. Runtime support is a separately reported prerequisite.
  - *Next:* Safe core update preserving its local modifications and pending renders, then deploy the node and perform a live still check if requested. Installed core currently lacks MiniMaxH3ImageConditioning. Plan and runtime constraint: docs/superpowers/plans/2026-11-10-minimax-h3-image-still.md.

- [x] **MI2** (State: `passing` | Verification: merged GitHub PR; v0.21.0 tag and published release on merge SHA)
  - *Behavior:* Publish the verified MiniMax H3 Image node through a PR merged into main and a new tagged release.
  - *Authorization:* User requested PR, merge and new release on 2026-11-10. Runtime deployment/core update remains outside this release task.
  - *Evidence:* Branch feat/minimax-h3-image-still fast-forwarded onto origin/main 306553c (PR65 skills docs); CHANGELOG prepared for v0.21.0. Task product files staged explicitly; pre-existing roadmap/local documents remain unstaged.
  - *Next:* PR https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/pull/71 at 19deef0730c29ee71e8432b98b9bc0f833ed8d5f waits on Docs/GitGuardian checks. On wake verify checks/reviews, merge matching that head, then tag merge SHA and publish v0.21.0. All 646 product tests and strict docs pass locally.

  - *Release evidence:* PR71 merged 2026-11-10T18:23:52Z as e6a37dcf36d9be541a5cbde0667720836e51b615 after Docs/GitGuardian success (PR deploy skipped as configured). Annotated remote tag v0.21.0 peels to the same SHA; GitHub release published 18:24:23Z, neither draft nor prerelease. Merge tree equals verified PR head. https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/releases/tag/v0.21.0. No release work remains; previous Next is superseded.
