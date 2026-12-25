# Clip still prompt fix implementation plan

**Goal:** Generate clip1's empty overpass and field from its own authored video prompt and single field reference, without requiring separate still prose.

**Accepted design:** User explicitly clarified that candidates always use the exact supplied clip prompt, with no hidden text. Frontend and backend use that prompt unchanged; shared character/style text, reference-role prose, generator instructions and explicit/prepared still overrides do not drive clip candidates. Checkpoint contents stay unchanged. Existing20MP output size is preserved.

1. Add a failing request-level test proving shared character text is absent and exact current clip text is submitted; cover blank overrides, current clip edits and explicit overrides.
2. Replace assembled shared+clip fallback with current selected clip prompt. Run targeted tests.
3. At the same failing seed/size/reference, prepare and generate one candidate with only the clip text. Inspect people and panel copying. Acquire/release the shared GPU turn and retain exact receipts.
4. Controlled vision-only experiment also failed. User explicitly identified20MPvs16MP as the known regression. Restore the recovered reference-size guard (max5472*3072 sampled pixels), retain native VAE conditioning and explicitly disclose upscale to requested output. Test the exact failed clip/seed at safe area before accepting it.
5. Run full suites, module tags, strict docs and independent review. Release/deploy the verified correction through the prior authorized workflow, preserving unrelated work and immutable checkpoint. Verify a successful scene image, not merely a successful job.
