# Rendered video playback

### Phase 14: v1.0.0 design and plan

- [ ] **RV6** (State: `deferred` | Verification: `runtime diagnosis of exact missing surface; targeted/full checks if code changes`)
  - *Behavior:* Diagnose user report "Restarted and reloaded. I still don't see"; preserve released RV5 work and original media.
  - *Evidence:* 2026-11-05: runtime PID43728 on localhost8188 serves current114dda5 Studio/Timeline/video-preview module bytes. Fresh saved diagnostic Project-b62045ea status returns11 video descriptors,4current boxes and a4-of88 partial, no export error. No product changes. The Full video button and Mux uploaded audio checkbox live in Open Studio > Viewer; compact node has no such controls.
  - *Next:* User clarification pending: missing Full video control/playback, mux checkbox, or rendered videos themselves. Inspect the precise surface once identified; no speculative fix. Fresh status saved .tmp/rv6-status.json.

### Phase 14: v1.0.0 design and plan

- [ ] **RV5** (State: `deferred` | Verification: `exact workflow/browser evidence; targeted regression and full suite for changes; deployment receipts if needed`)
  - *Behavior:* Fix continued missing renders after v0.12.7 in the exact mobile URL `https://olares.hake-skink.ts.net:8188/#988e05f0-2aca-4390-9623-ad8b2634e9f2`.
  - *Evidence:* 2026-11-05: actual HTTPS native workflow and Load version at 390px retain Project-b62045ea. User confirms Android with boxes present but blank media. Actual original/partial videos are 2496x3328@48 H264 High10/yuv420p10le; Android only guarantees AVC Baseline/Main. Seven older clips had videos but no thumbnails. Added cached Main8/SDR/AAC phone previews with HDR tone mapping, desktop error fallback, poster/inline playback, and older thumbnails by box ID. Independent review found Windows source-file locks and hot-cache blocking; both reproduced red and fixed using coordinated private source copies and a cache fast path. Merged-main 143 JS +260 Python pass, zero skips; strict docs/syntax/diff pass. PR43 merged 114dda53e56dbc91561bb9e894b04db419da937d after Docs/GitGuardian success; annotated v0.12.8 published. Both main/origin/main/tag match; 14 task files identical, 8 unrelated dev and54 installed-node files preserved. Restart PID43368 ->37692 with original flags and idle queue. All 11 clips plus partial preview cached via HTTPS/range206; all11 previews probed Main/yuv420p/BT709@24 <=720px. All45 original render/take assets retain hashes. Fresh browser at exact workflow loads new Studio module, original sequence and11 video/thumbnail references; compatible source decodes540x720,5.916667s,readyState4 over HTTPS. No GPU inference. Normal save-before-switch/autosave behavior exercised using preinspection copies of9 relevant records in `.tmp/rv5-before-browser`.
  - *Next:* Implementation/release/update/restart complete. Open refreshed page on physical Android to confirm. Native Android decoder and perceptual HDR-to-SDR quality were not directly tested. Receipts: `.tmp/rv5-runtime-receipt.json`, `.tmp/rv5-preview-metadata.json`, `.tmp/rv5-release-receipt.json`, `.tmp/rv5-restart.json`.

### Phase 14: v1.0.0 design and plan

- [ ] **RV4** (State: `deferred` | Verification: `node tests/run.mjs; live snapshot regression; PR checks/release/deployment/restart receipts`)
  - *Behavior:* Fix saved-story render association, create and merge PR, publish tagged release, fast-forward development/custom-node main, restart ComfyUI. All explicitly authorized 2026-11-05.
  - *Evidence:* 2026-11-05: 17 new regressions; 140 JS + 254 Python pass on merged main, zero skips. Independent review found generic trimming hid CustomCombo/seed controls; two regressions failed before restricting the suffix exception to source-verified OrreryRefinementResult.comparison, then passed. Actual saved v17/newer snapshots retain Project-b62045ea; actual CustomCombo/seed changes remain incompatible. Strict guide, syntax and diff checks pass. PR42 merged cfc95c849db791365b83e7f7d48603c8d91e9414 after Docs/GitGuardian success; annotated v0.12.7 published. Both development and installed-node main/origin/main/tag match; nine release files identical. Eight unrelated dev files and 54 installed-node files preserved byte-for-byte. ComfyUI restarted PID6180 -> 43368 with original flags, idle queue; corrected served modules match release bytes. Local HTTP and mobile Tailscale HTTPS/media pass; all 11 segment videos return MP4 bytes, 45 original rendered/take assets unchanged. Status populated the normal four-current-clip partial preview and manifest cache entry. No inference or live story rewrites. Receipts `.tmp/story-restore-release-receipt.json`, `.tmp/story-restore-restart.json`, `.tmp/story-restore-runtime-receipt.json`.
  - *Next:* Complete. Refresh mobile browser and load the original saved version; existing older takes retain their status. No direct phone UI test performed.

### Phase 14: v1.0.0 design and plan

- [ ] **RV3** (State: `deferred` | Verification: `node .tmp/diagnose-story-render-restore.mjs; live saved-story/status HTTP inspection; git diff --check`)
  - *Behavior:* Diagnose why Heavy Things Fall Up v17 opened in another session/mobile does not display its nine rendered boxes.
  - *Evidence:* 2026-11-05 diagnosis verified. v17 library ID 77432445ff28ba74f8d52ea428afbd3a635f4b45181d94340df49cb4a84f6b8d links Project-b62045ea. Original folder has 11 MP4/latent/last-frame sets; live status with linked width/height correctly sent null returns 11 video descriptors (4 current, 7 older). sameStoryWiring rejects display-only h3c_image_output_box (8 versus 11), absent versus empty GetImageSize widget containers, and a blank OrreryRefinementResult comparison display. Each change alone reproduces renders=false and random empty Project sequence. Restoring all three display differences makes the newer v21 snapshot match v17. Five assert checks and diff check pass. Earlier isolated normalization attempts failed because other display differences remained; full reproduction now passes.
  - *Next:* Diagnosis complete; source/runtime/media unchanged. A repair should compare render-relevant wiring/input values while excluding output selection/display widgets, retain safety for actual generator changes, and add permanent regressions before deployment. Do not blindly mark older takes current or change the user's active mobile workflow.

### Phase 14: v1.0.0 design and plan

- [ ] **RV1** (State: `deferred` | Verification: `node tests/run.mjs; git diff --check`)
  - *Behavior:* Full video joins current rendered clips before completion; Mux uploaded audio controls H3 sound versus uploaded tracks in the assembled MP4.
  - *Evidence:* 2026-11-05: 123 JavaScript + 248 Python tests pass, zero skips. Real MP4 decoding verifies partial ordering, H3/uploaded soundtrack switching and API audio sample rates. Chromium actual Studio controls pass at 1440x1000 and 390x844 with a mocked host. Strict MkDocs, syntax and diff checks pass.
  - *Scope:* Existing development checkout; preserve prior roadmap/product/design edits. No GPU, deployment, commit, PR or release requested.
  - *Next:* Review the local diff; commit/PR/release/live installation only on user request.

## Decisions and review

- User clarified that muxing means H3 sound versus uploaded audio tracks, not video-only output. Persist `mux_audio: false` to retain H3 sound; default true uses tracks marked In the full video.
- Ordinary partials skip stale/unrendered boxes and absent MP4s. Source-filled partial behavior is preserved. Partial videos omit bridges and replacements with an explicit status note.
- Independent read-only reviewer found API export sample-rate validation and missing-MP4 suppression issues. Both were reproduced in red regressions, fixed locally, and pass in the final suite. No further concrete findings.
- No GPU generation, live ComfyUI execution, deployment, commit, PR or release performed. Browser smoke serves real UI modules with mocked host/media URLs; Python tests separately encode/decode real media.
- Roadmap helper remains unable to validate unrelated inherited V1-1 missing evidence and V1-2 invalid `in_progress` state. Preserved rather than rewriting pending v1 design work; recovery checkpoints maintained manually.

## Verification commands

- `H3_PYTHON=D:/Projects/ComfyUI_windows_portable/python_embeded/python.exe COMFY_ROOT=D:/Projects/ComfyUI_windows_portable/ComfyUI node tests/run.mjs`: 123 JS + 248 Python, no skips.
- `node .tmp/rendered-video-smoke.mjs`: actual Studio partial playback during rendering, downloads, saved mux checkbox and desktop/mobile layout pass; screenshots in `.tmp/rendered-video-smoke/`.
- `uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/rendered-video-docs`: passes. Direct system and ComfyUI Pythons lacked MkDocs; uv supplies build dependencies without changing product requirements.
- `node --check` on all 23 changed web modules and `git diff --check`: pass.

## Release follow-up

- [ ] **RV2** (State: `deferred` | Verification: `full CPU suite; strict docs; PR checks; release and both-checkout receipts`)
  - *Behavior:* User authorized PR, merge to main, tagged release, and fast-forward of development and custom ComfyUI-node main on 2026-11-05.
  - *Evidence:* Prior RV1 checks pass. Remote main/custom node advanced to HEVC merge 347f036; combined-main verification pending. Dirty files hashed in .tmp/rendered-video-preservation.json.
  - *Next:* Commit task files on feature branch, integrate origin/main, verify and release v0.12.6.

### PR receipt

- PR https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/pull/41, head 6166fed0b26bb75adaa58b0731b8ae2f957fe74a; base 347f036 (HEVC already merged).
- 123 JS + 254 Python pass, zero skips. Strict docs and desktop/mobile control checks pass. GitGuardian passed; Docs check running.
- Prepared release notes .tmp/rendered-video-release.md; preservation manifest .tmp/rendered-video-preservation.json. Custom-node checkout D:/Projects/ComfyUI_windows_portable/ComfyUI/custom_nodes/ComfyUI-H3-Continuity-Studio is on main 347f036 with 54 untracked files preserved.
- Next: on checks success merge PR41, publish annotated v0.12.6, git switch main and merge --ff-only origin/main in development; fetch and merge --ff-only origin/main in custom node; verify heads/tag/release and original dirty-file hashes. User already authorized all actions.

### Release receipt — 2026-11-05

- PR https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/pull/41 merged as 0993eeac1837876ee13a4c806a62a6d9e4e7f549 after Docs and GitGuardian success; PR deploy correctly skipped.
- Annotated tag v0.12.6 object 2ca4bbf1928007ae90774f58e4bdd2c7090d174e peels to merge SHA. Published release https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/releases/tag/v0.12.6, not draft/prerelease.
- Development and custom-node main/origin/main/tag match merge SHA. All 40 release files match byte-for-byte. 47 prior dev file contents preserved (2 newly committed task docs LF-normalized); 54 custom-node local files byte-identical. Deliberately edited recovery files excluded from preservation baseline. Receipt .tmp/rendered-video-release-receipt.json.
- Fresh merged-main suite: 123 JS + 254 Python, zero skips. Strict docs and actual desktop/mobile UI control smoke pass. No inference or service restart.
- RV2 complete. Restart ComfyUI and reload browser to load the updated files.

### RV6 persisted-association repair — 2026-11-05

- User clarified rendered clips/videos themselves are absent. Current served modules match v0.12.8. Recent saved copy80588430/graph870c32c5 still pointed to nonexistent Project-23dfa278; original Project-b62045ea has11 segment videos. Current sameStoryWiring confirms this saved copy matches the original rendered generator.
- Backups .tmp/rv6-before-repair; revision-checked HTTP repair changes only workflow name key to Project-b62045ea (state3->4), then library sequence/name association (15->16). All other saved workflow fields preserved. First repair step succeeded before a metadata-key lookup error; inspected partial state and completed library repair using workflow_revision, without repeating or overwriting the state write.
- Actual savedStoryContent loader reports renders:true with original sequence. Fresh status returns11 video descriptors and4-of88 current partial. All11 phone-compatible previews return HTTPS206 MP4 bytes;45 original render/take assets remain SHA256-identical. Historical manifest cache metadata differs as expected; excluded from immutable asset check. Receipt .tmp/rv6-repair-receipt.json.
- No product changes, inference, release or restart. Isolated diagnostic browser was closed; it cannot reproduce the physical phone session from a workflow tab hash alone. User needs refresh; physical Android visibility remains untested.

### Phase14: v1.0.0 design and plan

- [ ] **RV7** (State: `deferred` | Verification: `targeted regressions; full CPU suite; strict docs; actual sequence media duration and preservation; release receipts`)
  - *Behavior:* Include all saved rendered clips in partial playback without marking stale takes current; preserve48fps delivered duration and audio sync.
  - *Evidence:* User confirmed RV6 clips visible, now reports4of88 and lipsync off. Manifest has11 videos,7older; all48fps with delivered frames twice native played frames. Assembly passes native frame counts directly to delivered windows, truncating picture by half.
  - *Next:* Red regressions then stable-ID saved clip selection, native-to-delivered window conversion, cache invalidation, labels/docs; verify and deploy using existing release authorization.

### RV7 implementation checkpoint

-144 JS+269 Python pass, zero skips. Actual sequence dry-run .tmp/rv7-real-diagnosis.json verifies11savedclips/1704delivered48fpsframes/35.5s picture and audio; box12 Same scene reads box11 b10 native window shape1x24x15x62x46, without any GPU/model or originalasset writes.
- Independent review found authored lane timing shifted with saved-length changes and selected moments beyond older footage accepted. Both reproduced red then fixed. Original Timeline clock and saved output length now separate; explicit selected times bounded to saved delivery.
- PR44 https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/pull/44, head7d85f9c. Release v0.12.9 prepared, existing deployment/restart authorization retained. Preservation .tmp/rv7-preservation.json records8unrelateddevelopment+54installedfiles. .tmp/rv7-restart.ps1 retains original launchflags and idlequeueguard. No priorpublished assets changed.
- Existing source-filled24fps source with48fps rendered footage remains unsupported; existing archived replacement-preview MP4s are not rebuilt merely by this helper change. Native full/partial exports receive versioned cache invalidation.

### RV7 final release/runtime receipt —2026-11-05

- PR44 merged3225da8053e5ce02769d91ff7a58e68658dcab4d; Docs/GitGuardian pass. Annotatedv0.12.9 objectef9e7d904740b2d1211909be0774f88f8f55cc1d peels tomerge; published https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/releases/tag/v0.12.9. Bothmain/origin/tagmatch,20releasefilesidentical,8unrelateddev+54installedfilespreserved.
- ComfyUI restarted43728->42352 idle queue withoriginalflags. Live active saved-state preview91c9eaf126ffc6a43aa58347cd489e3e76f9fc46 includes11clips;10older/current-renderstatus1. Current clip2 planned118 vs fixture100 andclip6 planned125 vsfixture122; playbackavailability is separate from render-current status. No flags were forcibly set current.
- Native assembled1704frames48fps=35.5s; audio48kHz=35.5s. Phone-compatible852frames24fps540x720Main8SDR=35.5s, HTTPS206. Cached active file Project-b62045ea_partial_20261105-133837.mp4 uses the existing Windows open-file fallback; manifest references that verified file.45 original render/take assets unchanged.
- A subsequent extra diagnostic used the older fixture Timeline and triggered an additional cold partial build/60s clienttimeout. That build completed; the active saved version was rebuilt and warmed again. Finalreceipt .tmp/rv7-live-receipt.json is authoritative. Do not reuse oldfixtureTimeline for finalstatus/cache validation.
- Actual box12 scene-memory helper loads box11 b10 nativewindow1x24x15x62x46. No actualbox12GPUgeneration or perceptual lipsync acceptance test. Missing/identity/resolution and explicitlyselected-out-of-saved-range moments remain rejected; continuing-box checks untouched.
-144JS+269Python zero skips, strict docs, desktop/mobile actual Studio control smoke, syntax/diff checks pass. Original files and authored content preserved. No remaining implementation/deployment action; user reloads browser and tests playback/memory.

### Phase14: v1.0.0 design and plan

- [x] **RV8** (State: `passing` | Verification: `baseline tree comparison; full CPU suite; strict docs; release/deployment and preservation receipts`)
  - *Behavior:* User explicitly cancels and requests reverting all thread changes, including audio mux. Reverse PRs44/43/42/41, retain unrelated HEVC PR40, preserve user-authored changes and original media.
  - *Evidence:* Baseline347f036 is first-parent before PR41; all later code commits belong to this thread. Backup .tmp/thread-rollback and unrelated-file hashes recorded before mutations.
  - *Next:* Revert merge commits, verify exact baseline tree, publish/deploy rollback and inspect targeted saved-association undo without reverting later edits.

### RV8 rollback receipt —2026-11-05

- User explicitly requested reverting all thread changes, including mux, and confirmed previous release tag ascheckpoint. v0.12.5 is pre-threadtag; separateHEVC40was retained. PRs44/43/42/41 reversed newest-first withgitrevert,nohistoryreset.
- Entire rollbacktree59edfcac53508ed465cef8cebbbab84d0493cdd0 equals347f036=v0.12.5+HEVC40 exactly. PR45 https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/pull/45 merged0f25c6aa38b625fbf1acb718b53989c1b5a17474 afterDocs/GitGuardian success. Annotatedv0.12.10published https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/releases/tag/v0.12.10.
- Bothdevelopment/custom-node main/origin/tag matchrollbackmerge.8unrelateddevelopment+54installedfilespreserved. ComfyUIidlequeue restarted42352->12292withoriginalflags.4servedmodules matchbaseline; noMux uploaded audio/mux_audio/videoPlaybackUrl.11rawvideoURLsHTTPS206;45originalrender/takeassetsSHA256unchanged.
-120JS+246Pythonno skips andstrictguide/diffchecks pass. No newGPUrender. User musthardreloadbrowser to unloadoldmodules.
- Liveworkflow870revision21has authoredchanges since threadrepairrevision4. Savedprojectrecords deliberately retained, not reset to an oldsnapshot. Renderfilesandunusedderivedcaches retained; oldcode doesnotroute through removedpreviewhelper.
- RV1–RV7 markeddeferred because user cancelled/reverted theirsoftwarebehavior. Prior evidence above is historical, not currentdeployedstatus. No resumption authorized unless userrequests. Local recovery/roadmap records retained for audit; v1design work untouched.
- Final receipts .tmp/thread-rollback/receipt.json,tests.log,restart.json. Physical original-browser playback acceptance remains withuser afterhardreload.

### Phase14: v1.0.0 design and plan

- [ ] **RV9** (State: `deferred` | Verification: `targeted native-memory regressions; full CPU suite; exact failed-job memory read; narrow deployment/preservation receipts`)
  - *Behavior:* User requests fixing memorysource11rendered rejection forbox12 after rollback. Narrow scope: cut references may use saved native take evenif not current; continuations retain existing guards. No playback/audio/UI features restored.
  - *Evidence:* Failedjob9e0c9b53-dfa2-4500-a11d-8ff30456716f,Timeline1672,targetbox12b11a memoryscene/cuttrue. Source11b10nativeexists; resolved736x992matchsource. Failureguardnotis_done(source). .tmp/memory11-failure.json contains only relevantTimelineinputs.
  - *Next:* Test red with native tensors, patch fresh-target condition, verify safety and exactfailure, then deploy narrowfix.

### RV9 implementation checkpoint

- PR46 https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/pull/46,head055cde7.4filesonly:visual_memory.py,5testcases,guide,changelog. Nativecutreference bypassesonlycurrentness;continuiation/missingfile/identity/resolutionguardsremain.
-120JS+251Python andstrictdocspass. Exactfailedjob source11b10 nativewindow1x24x15x62x46 at736x992 loads forcut12. NoGPUororiginalwrites. Criticalplayback/audio/frontend/queuepathsbyteequalv0.12.10.
- UserRendernext5reportdiagnosedfromexactfailedjob: saved5=116nativeframes,currentplan43; saved8=36,current135. Lateraudio_box_start/layoutkeyschange,so5–11arecorrectlyoutdateddespiteMP4s. Do notforcecurrentoroverwriteauthoredtimings. Selectbox12Generateclip12 fornewcut;memoryfixsupports that path.

### Final user cancellation — 2026-11-05

- User explicitly requested undoing ALL assistant changes after the last valid tag and closing the open PR. Cancel RV9 and all queue/render-status follow-ups. No queue-policy code was implemented.
- PR46 was already merged, so reverted it directly on main as a8384885e339edaedbff9638d9c2d55c6a8d2ec8. Development and installed-node main/origin/main now match v0.12.10/347f036 tree 59edfcac53508ed465cef8cebbbab84d0493cdd0 exactly: pre-thread v0.12.5 plus separate HEVC PR40. No new PR or release created. No open PRs remain; PR41/46 unwatched. v0.12.10 latest, v0.12.11 marked Reverted/prerelease.
- Preserved 8 unrelated development files, 54 installed local files and 45 original render/take assets by SHA256. No story timing, prompts, manifests or later user renders edited by this cancellation.
- Live ComfyUI PID35576 has an active user render; did not restart or cancel it. Restart and browser reload after the render finishes are required to unload the last memory patch. Final receipt: .tmp/thread-rollback/final-cancellation.json. No further implementation authorized.

- Final runtime activation supersedes the pending restart above: user render finished and queue emptied; guarded restart35576->37028 completed with original flags. HTTP /queue200, queue0/0 and listener37028 confirmed. Rollback complete; browser hard reload remains with user.
