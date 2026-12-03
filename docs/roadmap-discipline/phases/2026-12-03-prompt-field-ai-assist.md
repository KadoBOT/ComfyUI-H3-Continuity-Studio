### Phase 26: Prompt Field AI Assist

Approved spec: `docs/superpowers/specs/2026-12-03-prompt-field-ai-assist-design.md`.
Implementation plan: `docs/superpowers/plans/2026-12-03-prompt-field-ai-assist.md`.

Note: Built on isolated branch `feat/prompt-field-assist` (branched off `feat/h3-story-rewrite-magnetic-cut`). `FA1` and `FA2` have disjoint file ownership and can execute in parallel; `FA3` depends on `FA2`, and `FA4` depends on `FA1`–`FA3`.

- [ ] **FA1** [parallel: subagents recommended] (State: `active` | Verification: `python -m unittest tests.python.test_field_assist -v`)
  - *Behavior:* Implement `h3_continuity/field_assist.py` (44-key `FIELD_INSTRUCTIONS` catalog covering all 36 non-dialogue `SHOT_FIELDS` cues + `dialogue_words` + `dialogue_delivery` + `shot_description` + 5 clip-level sections, clip/shot/cast context builder, `clean_field_output` sanitizer, `FIELD_ASSIST_LOCK` + `WRITER_JOBS.busy()` guard, `story_backend.generate_text` call with `min_max_length=1024` and `seed_offset=attempt`) and register `POST /h3c/prompt/field-assist` in `h3_continuity/routes.py` with `200`/`400`/`409`/`500` mapping, API-key scrubbing, and clean `CancelledError` lock release.
  - *Evidence:* None
- [ ] **FA2** [parallel: subagents recommended] (State: `not_started` | Verification: `node --test tests/js/story_client.test.mjs tests/js/timeline_story_bridge.test.mjs tests/web/icon_label.test.mjs`)
  - *Behavior:* Add `wand` 24×24 stroke icon to `web/h3c_icons.mjs`, add `assistPromptField` / `StoryClient.assistPromptField` targeting `POST /h3c/prompt/field-assist` with `AbortSignal` to `web/h3c_story_client.mjs`, add `aiHttpReady` / `hasTextAi()` / `setAiHttpReady()` / deduplicated `refreshTextAiStatus()` / abort-safe `assistPromptField()` on `TimelineHost` + `TimelineEditor` bridge in `web/h3c_timeline.js`, and sync `host.setAiHttpReady(...)` from `web/h3c_studio.mjs`.
  - *Evidence:* None
- [ ] **FA3** (State: `not_started` | Verification: `node --test tests/js/field_assist.test.mjs tests/web/prompt_form.test.mjs`)
  - *Behavior:* Implement `FieldAssistController` in `web/h3c_field_assist.mjs` (inline direction/preview bar state machine `idle`/`compose`/`running`/`preview`/`error`, live `wand`/`sparkles` icon swap, `Refine` vs `Try again`, editable proposal textarea, stale-edit protection, `AbortController`, leave-guard) and wire it into all 44 eligible fields of `PromptFormPanel` (`web/h3c_prompt_form.mjs`, atomic `{structural: true}` undo on Accept, `dispose()` vs `destroy()`) and `TimelineEditor.destroy()` (`web/h3c_timeline_editor.mjs`).
  - *Evidence:* None
- [ ] **FA4** (State: `not_started` | Verification: `node tools/module_versions.mjs --write; node tests/run.mjs; git diff --check`)
  - *Behavior:* Add `h3c_field_assist.mjs` to `tests/js/module_versions.test.mjs`, stamp content-hash `?v=` import tags via `node tools/module_versions.mjs --write`, and verify zero-drift module versions, complete JS + Python regression suites (`node tests/run.mjs`), and clean `git diff --check`.
  - *Evidence:* None
