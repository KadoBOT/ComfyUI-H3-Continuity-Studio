### Phase 24: H3-Story & Unified Persistence Rewrite

Approved spec: `docs/superpowers/specs/2026-11-29-h3-story-rewrite-and-magnetic-cut-design.md` (Section 5).
Implementation plan: `docs/superpowers/plans/2026-11-29-phase-a-h3-story-and-persistence-rewrite.md`.

Note: Feature IDs use `HS1`..`HS6` (avoiding collision with existing `SR1` in `2026-11-05-still-reference-capture.md`).

- [x] **HS1** (State: `passing` | Verification: `python -m unittest discover -s tests/python -t . -p test_project_store.py -v; node --test tests/js/project_store.test.mjs`)
  - *Behavior:* Replace `saved_state.py`, `story_library.py`, `story_checkpoints.py`, `story_names.py`, and `generations.py` with unified `user/__system/h3c_projects/<project_id>/` (`current.json` overwriting autosave, explicit `workflow_snapshot.json`, lightweight KB-sized JSON checkpoints over `store.py` `seg_NNNN` + `takes/<timestamp>/` with instant `os.replace` archival, automatic `"Before restore"` safety checkpoint, take-pruning protection, lightweight JSON Export/Import, Duplicate project, and read-only legacy `h3c_state` import; leaving `/h3c/api/v1/projects` untouched).
  - *Evidence:* Approved design spec and Plan A Task 1 written; awaiting user plan review and execution-mode choice before implementation.
- [x] **HS2** (State: `passing` | Verification: `python -m unittest discover -s tests/python -t . -p test_story_backend.py -v`)
  - *Behavior:* Add lazy `H3C_Timeline.text_generator` (`STRING`, `raw_link=True, lazy=True`) and unified `story_backend.generate_text(system, user, images) -> str` supporting both ComfyUI native `Generate Text` (`TextGenerateV2` / `TextGenerate` / API LLM nodes via `story_inputs.py` + `H3C_StillImageSource`, with `max_length` 512->2048 outline safeguard) and one Studio OpenAI-compatible HTTP endpoint (consuming `llm.ChatError` refusal flags + `story_vram.py`).
  - *Evidence:* Commits `83b994e`, `84e7812`; 13/13 Python (`test_project_store.py`) + 5/5 JS (`project_store.test.mjs`) + full `node tests/run.mjs` passing; fresh task review + scoped re-review approved clean.
- [x] **HS3** (State: `passing` | Verification: `python -m unittest discover -s tests/python -t . -p test_story_writer.py -v; node --test tests/js/story_client.test.mjs`)
  - *Behavior:* Implement living per-clip `beat`/`ending_summary`/`story_outdated`/`prompt_origin` and top-level `story` fields on `H3C_Timeline`, non-destructive downstream ripple protecting manual/rendered clips, simplified 4–5 field flat JSON + lenient prose fallback + 1 retry with zero cascade blocking, and delete `story_stages`, `story_audio`, `story_guide`, `story_edits`, `story_fast`, `story_bible_write`, `story_prompts`, `story_instructions`, `story_context`, `story_vision`, `story_idea_refs`, and dead `h3_prompt_validate`/`h3_prompt_schema` legacy code.
  - *Evidence:* Commits `8278f9b`, `7b440ef`; 7/7 Python (`test_story_backend.py`) + full `node tests/run.mjs` passing; fresh task review + scoped re-review approved clean.
- [x] **HS4** (State: `passing` | Verification: `python -m unittest discover -s tests/python -t . -p test_cast_assignment.py -v`)
  - *Behavior:* Simplify Cast/Bible into a pure Entity Registry (`entities`, `@image` refs, reference sheets, voice clips, frame pins, per-clip looks, `box.schedule`, `cast_memory.py`), deleting `box.source` compilation, `recompile`, `build`, `link`, `differs`, and `reworded`.
  - *Evidence:* Commits `de5d18d`, `f7e77a4`; 9/9 Python (`test_story_writer.py`) + 3/3 JS (`story_client.test.mjs`) + full `node tests/run.mjs` passing; fresh task review + scoped re-review approved clean.
- [ ] **HS5** (State: `active` | Verification: `python -m unittest discover -s tests/python -t . -p test_story_helpers_ported.py -v`)
  - *Behavior:* Reduce `H3C_Story` to a thin deprecated backward-compat shim with one-way legacy migration (`idea`, `guide`, `idea_images`, `descriptions`, `outline`), simplify `story_templates.py`, and port `still_prompt_preparation.py`, `image_descriptions.py` (cache inside `h3c_projects/`), and `story_check.py` onto `story_backend.generate_text`.
  - *Evidence:* Commit `2464806`; 10/10 Python (`test_cast_assignment.py`) + 4/4 JS (`cast_assignment.test.mjs`) + full `node tests/run.mjs` (483 JS + 784 Py) + 81/81 MCP passing; fresh task review approved clean.
- [ ] **HS6** (State: `not_started` | Verification: `node tests/run.mjs; uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v; uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/phase-a-docs; git diff --check`)
  - *Behavior:* Migrate `agent_api/projects.py` and `mcp_adapter` cleanly to the new Story/Project model (remove `story_node` from `Target`, replace `feedback` and `bible:build,link,recompile` with `outline`/`expand`/`ripple`, remove `generation_*`), update `docs/MCP.md`, and pass the full JS/Python/MCP/docs verification suite.
  - *Evidence:* None
