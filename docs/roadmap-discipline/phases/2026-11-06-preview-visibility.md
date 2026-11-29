# Partial preview visibility follow-up

### Phase 15: durable renders and stories

- [x] **PV2** (State: `passing` | Verification: `node tests/run.mjs`)
  - *Behavior:* Visible loading progress and failure status beside the viewer; existing preview plays while rebuilding. Selected audio lane's right inspector owns Detect beats and Snap to beats; detection reads only that file. Join at the smallest clip dimensions and automatically upgrade after re-render.
  - *Diagnosis:* Disabled Full video button hid progress/error text. Clips1–4 are2496x3328, clip5 is736x992 (aspect difference1.075%, above former1% limit). Global beat button analysed all lane files.
  - *User decisions:* Resize larger clips to smallest dimensions; after re-rendering the smallest clip at higher resolution, preview must automatically resize again. Move detection into selected lane's right-hand inspector. Preserve originals and timing.
  - *Implementation:* Native progress row above viewer; contextual button labels; selected-lane analysis/messages; smallest-pixel-area join dimensions across full/sofar/source partial exports; fingerprint policy update invalidates earlier output. Browser import cache versions updated.
  - *Evidence:* Commit9d97913. RED→GREEN viewer regressions and selected-lane regression;161JS+302Python pass. Re-render upgrade integration test proves new output dimensions/fingerprint and unchanged clock. Real five-clip windows joined736x992/48fps/HDR with144frames and3s video/audio; original source size/mtime unchanged. Desktop1440x900/mobile390x844 Chromium checks show loading/error and lane controls without overflow/errors. Strict MkDocs and diff checks pass. Independent reviewer: no findings.
  - *Limit:* Differing aspect ratios resize directly, so picture can stretch. Beat timing remains an estimate; no new GPU rendering requested.

- [x] **PV3** (State: `passing` | Verification: `PR checks; release tag; both main heads; live HTTP health`)
  - *Behavior:* Following user's earlier same-thread authorization, merge tested follow-up PR54, releasev0.16.1, fast-forward both checkouts, restart only when queue is idle with original flags.
  - *Evidence:* https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/pull/54 linked. GitGuardian passed; Docs initially running. Development and installed checkout main were d934177; queue empty and process51940. No installation/restart yet.
  - *Next:* Verify PR checks, merge/tag/release, fast-forward both, idle-only restart and HTTP verify. Preserve all unrelated files and live workflow/media.

## Release receipt

PR54 merged as `e154bb119214d379cc43843f886bc0de482fd370` after Docs and GitGuardian passed. Annotated v0.16.1 tag peels to merge; release published, not draft/prerelease. Both main checkouts fast-forwarded to merge. All14 development local files and54 installed local files preserved byte-for-byte. Idle-only restart51940→17320 retained original launch flags; queue0/0, H3C_Timeline registered and updated frontend routes healthy. Receipts: isolated worktree `.tmp/v0161-fast-forward.json`, `.tmp/v0161-live-verification.json`; main `.tmp/v0161-restart.json`. No GPU generation or user workflow/media mutation. Full original-song sync has not been judged physically.

Next: hard refresh browser. Select lane, then Detect beats in right Audio settings; select Video so far above player. Re-rendering any smallest clip recomputes preview dimensions. No pending release work.
