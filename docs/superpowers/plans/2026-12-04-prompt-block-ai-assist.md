# Prompt Block AI Assist Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add block-level AI generate/enhance/refine assistance to the Clip Prompt Form (Sections tab) — both per `Shot N` and across whole tabs — reusing the inline Compose → Preview → Refine / Try again → Accept / Discard workflow with one-step atomic Undo.

**Architecture:** Extend `h3_continuity/field_assist.py` with a 10-block catalog, semantic JSON slot keys, strict JSON Schema `response_format` (with tolerant `h3_prompt_ir.parse_json` fallback for ComfyUI `Generate Text` nodes), and `POST /h3c/prompt/block-assist` sharing `FIELD_ASSIST_LOCK` and `WRITER_JOBS.busy()`. On the frontend, extend `FieldAssistController` (`web/h3c_field_assist.mjs`) with a `kind: 'block'` session mode and wire per-shot and whole-tab triggers plus atomic sequential `writePromptField` commits into `PromptFormPanel` (`web/h3c_prompt_form.mjs`).

**Tech Stack:** Python 3 (aiohttp, unittest), vanilla ES Modules (`web/*.mjs`, `node:test`), `tools/module_versions.mjs`.

**Spec:** `docs/superpowers/specs/2026-12-04-prompt-block-ai-assist-design.md`

## Global Constraints

- Dual backend parity via `story_backend.generate_text`: works on both wired ComfyUI `text_generator` nodes and HTTP OpenAI-compatible endpoints, with `images=()`, `require_vision=False`, `chunk_media=None`, `seed_offset=attempt`.
- Concurrency serialization: `assist_block` shares `FIELD_ASSIST_LOCK` and `story_writer.WRITER_JOBS.busy()`, returning HTTP `409` with `BUSY_MESSAGE` immediately (never queuing), and releases `FIELD_ASSIST_LOCK` cleanly on `asyncio.CancelledError`.
- Writing styles: `"short"` (default), `"detailed"`, `"elaborate"`, shared via `FieldAssistController.selectedStyle` across field and block sessions.
- Non-clearable fields: `subject_description`, `shot_description`, `dialogue_words` MUST NEVER be cleared by AI (enforced server-side regardless of client flag); all other eligible fields are clearable (`""` clears/removes them).
- Single active assist session: only one field OR block assist bar may be open/active at a time in `PromptFormPanel`, enforcing `ACTIVE_ASSIST_MESSAGE`, `LEAVE_ASSIST_MESSAGE`, `blocksLeave()`, `closeTransient()`, `reset()`, and `dispose()`.
- Structural safety: Cast links, `@slot` bindings, `[Shot N]` timestamps/cuts, and dialogue speaker IDs/language/checkboxes remain untouched; atomic block Accept commits once via `editor.applyPrompt(source, next, {structural: true})`.
- Visibility guards: no block triggers rendered when `!editor.host?.hasTextAi?.()` or `editor.readOnly?.length > 0`, on single-field tabs (`summary`, `non_diegetic_music`), on `existing`, or on structured tabs (`subject_definitions`, `retention_analysis`, `shots`) with 0 eligible fields.
- Module cache-busting: run `node tools/module_versions.mjs --write` and verify `node tools/module_versions.mjs --check` passes with zero drift.

## Review Focus

1. **Repeatable `Action` singleton promotion during multi-field atomic Accept:** updating both singleton `Action` (`index: null`) and `Action 2` (`index: 2`) in one Accept promotes `Action:` to `Action 1:`; both lines must land with exact values without corruption or duplication, and clearing `Action 2` leaves `Action` intact (pinned in Task 4).
2. **Non-clearable protection & partial/wrapped local LLM JSON:** when a ComfyUI local model returns `<think>...</think>` + flat or wrapped JSON that omits unchanged keys or returns `""` for `subject_description` / `shot_description` / `dialogue_words`, `clean_block_output` preserves omitted keys and existing non-clearable values, and rejects zero-recognized-key or pure no-op replies with `FieldAssistError` (pinned in Task 1).
3. **Paired `dialogue_words` + `dialogue_delivery` update in a `Shots` block:** both fields target the same `dialogue` entry; atomic Accept must re-parse between writes and preserve speaker IDs, identity, language, and checkboxes (`voiceover`/`singing`/`fromPrevious`/`toNext`/`cutoff`) in one undo step (pinned in Task 4).
4. **Preview `Keep` undo-clear vs `Refine` & no-op Accept:** clicking `Keep` on a `Cleared` preview row restores the original value into `session.proposals`; clicking `Refine` sends live edited/kept proposal values as `current_value`; clicking `Accept` when all changes were restored back to originals closes cleanly without pushing a no-op undo step (pinned in Task 3).
5. **Virtual `overall_soundscape` slot & `Include in prompt` toggle:** on a clip with no `overall_soundscape:` section yet, `Soundscape` block assist includes the clip-wide slot alongside per-shot `Scene sound` and creates `overall_soundscape:` atomically on Accept when populated; when `Include in prompt` is off, the clip-wide slot is excluded so Accept never re-enables a muted soundscape (pinned in Task 4).

---

### Task 1: Backend Block Assist & Route (`field_assist.py` + `routes.py`)

**Files:**
- Modify: `h3_continuity/field_assist.py:1-20, 738-874`
- Modify: `h3_continuity/routes.py:155-165, 579-595, 1138-1145`
- Test: `tests/python/test_field_assist.py`

**Interfaces:**
- Consumes: existing `FIELD_INSTRUCTIONS`, `WRITING_STYLES`, `DEFAULT_WRITING_STYLE`, `COMPACT_H3_RULES`, `STYLE_SCALE_GUIDANCE`, `FIELD_ASSIST_LOCK`, `MAX_FEEDBACK_CHARS`, `BUSY_MESSAGE`, `FieldAssistBusyError`, `FieldAssistError`, `clean_field_output`, `_display_label`, `_insert_target_marker`, `_validate_positive_int`, `_safe_key_for`, `h3_prompt_ir.parse_json`, `story_backend.generate_text`, `story_writer.WRITER_JOBS`, `story_writer._resolve_snapshot_from_body`.
- Produces:
  - `h3_continuity.field_assist.BLOCK_INSTRUCTIONS: dict[str, dict]` (10 keys: `subject_definitions`, `retention_analysis`, `shots`, `detail_action`, `detail_camera`, `detail_effects`, `detail_lighting`, `detail_acting`, `detail_continuity`, `overall_soundscape`, each `{"label": str, "guidance": str}`)
  - `h3_continuity.field_assist.NON_CLEARABLE_FIELDS: frozenset[str]` (`{"subject_description", "shot_description", "dialogue_words"}`)
  - `h3_continuity.field_assist.MAX_BLOCK_FIELDS: int = 80`
  - `h3_continuity.field_assist.build_block_prompts(block_key, scope, mode, fields, *, style=DEFAULT_WRITING_STYLE, feedback="", shot_number=None, context=None) -> tuple[str, str, list[tuple[str, dict]], dict]` returning `(system_prompt, user_prompt, slot_entries, response_format)` where `slot_entries` is `[(slot_key, normalized_field_dict), ...]`
  - `h3_continuity.field_assist.clean_block_output(raw, slot_entries, *, mode) -> dict[str, str]` mapping each requested frontend `id` to sanitized text
  - `h3_continuity.field_assist.assist_block(body: dict, *, comfy=None) -> dict` returning `{"ok": True, "fields": dict[str, str], "backend": str}`
  - `h3_continuity.routes.BLOCK_ASSIST_ROUTE = "/h3c/prompt/block-assist"` and `prompt_block_assist(request)` registered via `routes.post(BLOCK_ASSIST_ROUTE)(prompt_block_assist)`.

- [ ] **Step 1: Write failing Python tests for block catalog, prompts, sanitizer, and route**

Append test classes `BlockAssistCatalogAndPromptsTest`, `BlockAssistSanitizerTest`, and `BlockAssistRouteTest` to `tests/python/test_field_assist.py`:

```python
def _base_block_payload(**overrides):
    payload = {
        "block_key": "detail_camera",
        "scope": "shot",
        "shot_number": 1,
        "mode": "enhance",
        "style": "short",
        "feedback": "low handheld push-in starting wide and ending tight on her hands",
        "attempt": 1,
        "fields": [
            {
                "id": "a:detail_camera:shot-1:0:composition",
                "field_key": "composition",
                "label": "Shot 1 Composition",
                "shot_number": 1,
                "item_index": None,
                "item_label": "",
                "current_value": "",
                "clearable": True,
            },
            {
                "id": "a:detail_camera:shot-1:0:camera_movement",
                "field_key": "camera_movement",
                "label": "Shot 1 Camera movement",
                "shot_number": 1,
                "item_index": None,
                "item_label": "",
                "current_value": "Static Shot",
                "clearable": True,
            },
            {
                "id": "a:detail_camera:shot-1:0:camera_speed",
                "field_key": "camera_speed",
                "label": "Shot 1 Camera speed",
                "shot_number": 1,
                "item_index": None,
                "item_label": "",
                "current_value": "Fast",
                "clearable": True,
            },
        ],
        "context": {
            "prompt": "detailed_description:\n[Shot 1] <Subject 1> opens the door.\nCamera movement: Static Shot\nCamera speed: Fast",
            "shared_prompt": "Naturalistic thriller",
            "clip_duration": 5.0,
            "carry_frames": 0,
            "shot_timing": {"number": 1, "seconds": 0, "duration": 5.0},
            "shots_timing": [{"number": 1, "seconds": 0, "duration": 5.0}],
            "cast": [{"label": "<Subject 1>", "name": "Elena", "kind": "character", "description": "Woman in olive jacket.", "look": ""}],
        },
        "snapshot": None,
        "timeline_id": "12",
    }
    payload.update(overrides)
    return payload


class BlockAssistCatalogAndPromptsTest(unittest.TestCase):
    def test_block_catalog_has_all_10_blocks(self):
        expected = {
            "subject_definitions", "retention_analysis", "shots",
            "detail_action", "detail_camera", "detail_effects",
            "detail_lighting", "detail_acting", "detail_continuity",
            "overall_soundscape",
        }
        self.assertEqual(set(field_assist.BLOCK_INSTRUCTIONS), expected)
        for key, spec in field_assist.BLOCK_INSTRUCTIONS.items():
            self.assertTrue(spec.get("label", "").strip(), key)
            self.assertTrue(spec.get("guidance", "").strip(), key)

    def test_build_block_prompts_schema_and_slot_uniqueness(self):
        fields = [
            {"id": "s1a", "field_key": "action", "label": "Shot 1 Action 1", "shot_number": 1, "item_index": 1, "item_label": "", "current_value": "", "clearable": True},
            {"id": "s1b", "field_key": "action", "label": "Shot 1 Action 2", "shot_number": 1, "item_index": 2, "item_label": "", "current_value": "", "clearable": True},
            {"id": "s2a", "field_key": "action", "label": "Shot 2 Action", "shot_number": 2, "item_index": None, "item_label": "", "current_value": "", "clearable": True},
        ]
        sys_p, user_p, slots, fmt = field_assist.build_block_prompts(
            "detail_action", "tab", "generate", fields,
            style="detailed", feedback="tighter pacing",
            context={"prompt": "detailed_description:\n[Shot 1] A\n[Shot 2] B", "shots_timing": [{"number": 1, "seconds": 0, "duration": 2.5}, {"number": 2, "seconds": 2.5, "duration": 2.5, "cut": True}]},
        )
        slot_keys = [k for k, _ in slots]
        self.assertEqual(len(slot_keys), len(set(slot_keys)))
        self.assertIn("Detailed", sys_p)
        self.assertIn("<<< TARGET BLOCK: Action (All shots) >>>", user_p)
        self.assertIn("tighter pacing", user_p)
        schema = fmt["json_schema"]["schema"]
        self.assertEqual(schema["required"], ["fields"])
        self.assertEqual(set(schema["properties"]["fields"]["required"]), set(slot_keys))
        self.assertFalse(schema["properties"]["fields"]["additionalProperties"])

    def test_dialogue_words_duration_guard_included_in_shots_block(self):
        fields = [
            {"id": "d1w", "field_key": "dialogue_words", "label": "Shot 1 dialogue 1 words", "shot_number": 1, "item_index": 1, "item_label": "", "current_value": "Hello", "clearable": False,
             "dialogue_meta": {"speakers": ["S1"], "identity": "<Subject 1>", "language": "English", "voiceover": False, "singing": False}},
            {"id": "d1d", "field_key": "dialogue_delivery", "label": "Shot 1 dialogue 1 delivery", "shot_number": 1, "item_index": 1, "item_label": "", "current_value": "", "clearable": True},
        ]
        sys_p, user_p, _, _ = field_assist.build_block_prompts("shots", "shot", "enhance", fields, shot_number=1, context={"prompt": "[Shot 1] Test"})
        self.assertIn("Duration limit", sys_p)
        self.assertIn("English", user_p)


class BlockAssistSanitizerTest(unittest.TestCase):
    def test_parses_think_wrapped_and_flat_json_and_sanitizes_fields(self):
        slots = [
            ("composition", {"id": "c1", "field_key": "composition", "item_index": None, "item_label": "", "current_value": "", "clearable": True}),
            ("camera_movement", {"id": "c2", "field_key": "camera_movement", "item_index": None, "item_label": "", "current_value": "Static Shot", "clearable": True}),
            ("camera_speed", {"id": "c3", "field_key": "camera_speed", "item_index": None, "item_label": "", "current_value": "Fast", "clearable": True}),
        ]
        raw = '<think>plan</think>\n```json\n{"fields": {"composition": "Composition: Close-up", "camera_movement": "Push In", "camera_speed": ""}}\n```'
        out = field_assist.clean_block_output(raw, slots, mode="enhance")
        self.assertEqual(out, {"c1": "Close-up", "c2": "Push In", "c3": ""})

        flat = '<think>ok</think> {"composition": "Wide shot"}'
        out_flat = field_assist.clean_block_output(flat, slots, mode="enhance")
        self.assertEqual(out_flat, {"c1": "Wide shot", "c2": "Static Shot", "c3": "Fast"})

    def test_non_clearable_field_never_blanked_and_noop_rejected(self):
        slots = [
            ("subject_1", {"id": "sub1", "field_key": "subject_description", "item_index": None, "item_label": "<Subject 1>", "current_value": "Woman in olive coat", "clearable": False}),
            ("subject_2", {"id": "sub2", "field_key": "subject_description", "item_index": None, "item_label": "<Subject 2>", "current_value": "Tall man", "clearable": False}),
        ]
        out = field_assist.clean_block_output('{"fields": {"subject_1": "", "subject_2": "<Subject 2> is Tall man in rain"}}', slots, mode="enhance")
        self.assertEqual(out["sub1"], "Woman in olive coat")
        self.assertEqual(out["sub2"], "Tall man in rain")

        with self.assertRaises(field_assist.FieldAssistError):
            field_assist.clean_block_output('{"fields": {"subject_1": "", "subject_2": "Tall man"}}', slots, mode="enhance")
        with self.assertRaises(field_assist.FieldAssistError):
            field_assist.clean_block_output('{"fields": {"unknown_key": "x"}}', slots, mode="enhance")
        with self.assertRaises(field_assist.FieldAssistError):
            field_assist.clean_block_output("not json at all", slots, mode="enhance")


class BlockAssistRouteTest(unittest.TestCase):
    def _run(self, coro):
        return asyncio.run(coro)

    def test_route_200_http_and_comfy_with_scaled_min_max_length(self):
        captured = {}
        async def fake_gen(system, user, **kwargs):
            captured.update(kwargs)
            return json.dumps({"fields": {"composition": "Wide shot", "camera_movement": "Push In", "camera_speed": ""}})

        with mock.patch.object(story_writer.WRITER_JOBS, "busy", return_value=False), \
             mock.patch.object(story_writer, "_resolve_snapshot_from_body", return_value=None), \
             mock.patch.object(story_backend, "load_ai_settings", return_value={"base_url": "http://localhost:11434/v1", "model": "qwen"}), \
             mock.patch.object(story_backend, "resolve_backend", return_value="http"), \
             mock.patch.object(story_backend, "generate_text", side_effect=fake_gen):
            resp = self._run(routes.prompt_block_assist(_FakeRequest(_base_block_payload())))
        self.assertEqual(resp.status, 200)
        body = json.loads(resp.text)
        self.assertTrue(body["ok"])
        self.assertEqual(body["backend"], "http")
        self.assertEqual(body["fields"]["a:detail_camera:shot-1:0:camera_movement"], "Push In")
        self.assertEqual(body["fields"]["a:detail_camera:shot-1:0:camera_speed"], "")
        self.assertIsNotNone(captured["response_format"])
        self.assertEqual(captured["min_max_length"], 1536)
        self.assertEqual(captured["seed_offset"], 1)
        self.assertFalse(captured["require_vision"])

    def test_route_400_409_500_and_cancel_releases_lock(self):
        resp_bad = self._run(routes.prompt_block_assist(_FakeRequest(_base_block_payload(block_key="bogus"))))
        self.assertEqual(resp_bad.status, 400)
        resp_empty_fields = self._run(routes.prompt_block_assist(_FakeRequest(_base_block_payload(fields=[]))))
        self.assertEqual(resp_empty_fields.status, 400)
        resp_shot_missing = self._run(routes.prompt_block_assist(_FakeRequest(_base_block_payload(scope="shot", shot_number=None))))
        self.assertEqual(resp_shot_missing.status, 400)

        with mock.patch.object(story_writer.WRITER_JOBS, "busy", return_value=True):
            resp_busy = self._run(routes.prompt_block_assist(_FakeRequest(_base_block_payload())))
        self.assertEqual(resp_busy.status, 409)

        async def cancel_gen(*args, **kwargs):
            raise asyncio.CancelledError()

        async def run_cancel():
            with mock.patch.object(story_writer.WRITER_JOBS, "busy", return_value=False), \
                 mock.patch.object(story_writer, "_resolve_snapshot_from_body", return_value=None), \
                 mock.patch.object(story_backend, "load_ai_settings", return_value={"base_url": "http://localhost:11434/v1", "model": "qwen"}), \
                 mock.patch.object(story_backend, "resolve_backend", return_value="http"), \
                 mock.patch.object(story_backend, "generate_text", side_effect=cancel_gen):
                with self.assertRaises(asyncio.CancelledError):
                    await field_assist.assist_block(_base_block_payload())
            self.assertFalse(field_assist.FIELD_ASSIST_LOCK.locked())
        self._run(run_cancel())

        with mock.patch.object(story_writer.WRITER_JOBS, "busy", return_value=False), \
             mock.patch.object(story_writer, "_resolve_snapshot_from_body", return_value=None), \
             mock.patch.object(story_backend, "load_ai_settings", return_value={"base_url": "http://localhost:11434/v1", "model": "qwen"}), \
             mock.patch.object(story_backend, "resolve_backend", return_value="http"), \
             mock.patch.object(story_keys, "key_for", return_value="sk-secret-999"), \
             mock.patch.object(story_backend, "generate_text", side_effect=llm.ChatError("failed sk-secret-999")):
            resp_err = self._run(routes.prompt_block_assist(_FakeRequest(_base_block_payload())))
        self.assertEqual(resp_err.status, 500)
        self.assertNotIn("sk-secret-999", resp_err.text)
```

- [ ] **Step 2: Run Python tests to verify they fail**

Run:
```powershell
& "$env:USERPROFILE\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest tests.python.test_field_assist -v
```
Expected: FAIL with `AttributeError: module 'h3_continuity.field_assist' has no attribute 'BLOCK_INSTRUCTIONS'`.

- [ ] **Step 3: Implement block assist in `h3_continuity/field_assist.py` and register route in `h3_continuity/routes.py`**

In `h3_continuity/field_assist.py`:
- Import `h3_prompt_ir` alongside `llm, prompt_guidance, story_backend, story_keys, story_writer`.
- Add `MAX_BLOCK_FIELDS = 80`, `NON_CLEARABLE_FIELDS = frozenset({"subject_description", "shot_description", "dialogue_words"})`, `NO_BLOCK_CHANGES_MESSAGE = "The AI returned no usable changes for this block. Try again."`, and `BLOCK_INSTRUCTIONS` for the 10 block keys from Spec Section 5.1/5.2.
- Implement `_assign_slot_keys(fields: list[dict], *, scope: str) -> list[tuple[str, dict]]`:
  - Base key per field: for `subject_description` → `subject`, `retention_analysis` (`retention_details`) → `retention`, `overall_soundscape` → `soundscape`, otherwise `field_key` (with `_{item_index}` appended when `item_index is not None`, and prefixed with `shot_{shot_number}_` when `scope == "tab"` and `shot_number is not None`).
  - If any base key collides (e.g. multiple subjects, retentions, or dialogues in the same shot), suffix deterministically with `_1`, `_2`, ... in list order so every `slot_key` is unique and valid `[a-z0-9_]+`.
- Implement `build_block_response_format(slot_entries) -> dict` producing the strict JSON Schema `{"type": "json_schema", "json_schema": {"name": "h3_prompt_block_assist", "strict": True, "schema": {"type": "object", "properties": {"fields": {"type": "object", "properties": {k: {"type": "string"} for k, _ in slot_entries}, "required": [k for k, _ in slot_entries], "additionalProperties": False}}, "required": ["fields"], "additionalProperties": False}}}`.
- Implement `build_block_prompts(block_key, scope, mode, fields, *, style=DEFAULT_WRITING_STYLE, feedback="", shot_number=None, context=None) -> tuple[str, str, list[tuple[str, dict]], dict]` assembling system + user prompts per Spec Section 5.2 (compact H3 rules for `short`, full `H3_WRITING_RULES` for `detailed`/`elaborate`, block cohesion guidance, writing style guidance for present scales, `dialogue_words` duration guard when present, per-field guidance + canonical suggestions for distinct `field_key`s, JSON output contract, target block slot list, clip/shot timing including `shots_timing`, shared prompt, assigned cast, marked prompt with `<<< TARGET BLOCK: ... >>>`, feedback, and mode/style task).
- Implement `clean_block_output(raw, slot_entries, *, mode) -> dict[str, str]` using `h3_prompt_ir.parse_json(raw)`, accepting `{"fields": {...}}` or flat `{...}`, rejecting non-dicts or zero recognized keys with `FieldAssistError`, preserving omitted keys as `current_value`, enforcing `NON_CLEARABLE_FIELDS` + `clearable`, sanitizing non-empty values through `clean_field_output(...)`, and raising `FieldAssistError(NO_BLOCK_CHANGES_MESSAGE)` when `mode == "generate"` leaves every field empty or `mode == "enhance"` produces zero changes.
- Implement `async def assist_block(body: dict, *, comfy=None) -> dict` validating all fields per Spec Section 5.2, enforcing `NON_CLEARABLE_FIELDS` (`clearable = False if field_key in NON_CLEARABLE_FIELDS else bool(raw_clearable)`), guarding `story_writer.WRITER_JOBS.busy() or FIELD_ASSIST_LOCK.locked()`, invoking `story_backend.generate_text` with `response_format`, `min_max_length=min(4096, max(1536, 1024 + 128 * len(normalized_fields)))`, `seed_offset=attempt`, `images=()`, `require_vision=False`, `chunk_media=None`, scrubbing errors identically to `assist_field`, and returning `{"ok": True, "fields": cleaned, "backend": backend}`.

In `h3_continuity/routes.py`:
- Add `BLOCK_ASSIST_ROUTE = "/h3c/prompt/block-assist"` right after `FIELD_ASSIST_ROUTE`.
- Add `async def prompt_block_assist(request)` mirroring `prompt_field_assist` (calling `field_assist.assist_block(body, comfy=story_writer.WRITER_JOBS.comfy)`).
- Register `routes.post(BLOCK_ASSIST_ROUTE)(prompt_block_assist)` right after `FIELD_ASSIST_ROUTE`.

- [ ] **Step 4: Run Python tests to verify they pass**

Run:
```powershell
& "$env:USERPROFILE\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest tests.python.test_field_assist -v
```
Expected: PASS (all existing field assist + new block assist tests pass).

- [ ] **Step 5: Commit**

```bash
git add h3_continuity/field_assist.py h3_continuity/routes.py tests/python/test_field_assist.py
git commit -m "feat(field-assist): add backend block assist endpoint and structured JSON parser"
```

---

### Task 2: Frontend Client & Timeline Host Wiring (`h3c_story_client.mjs` + `h3c_timeline.js`)

**Files:**
- Modify: `web/h3c_story_client.mjs:95-102, 169-174`
- Modify: `web/h3c_timeline.js:346-354, 1497-1514`
- Test: `tests/js/field_assist.test.mjs`

**Interfaces:**
- Consumes: `POST /h3c/prompt/block-assist` from Task 1, `resolvePromptBase` and `request` in `web/h3c_story_client.mjs`, `captureSnapshotForStory` in `web/h3c_timeline.js`.
- Produces:
  - `export async function assistPromptBlock(payload = {}, opts = {})` and `StoryClient.prototype.assistPromptBlock(payload, opts = {})` in `web/h3c_story_client.mjs`
  - `TimelineHost.prototype.assistPromptBlock(payload = {}, { signal } = {})` and `editor.host.assistPromptBlock(payload, opts)` in `web/h3c_timeline.js`.

- [ ] **Step 1: Write failing JS test for `assistPromptBlock` client export**

Add a test in `tests/js/field_assist.test.mjs` importing `assistPromptBlock` and `StoryClient` from `../../web/h3c_story_client.mjs`, stubbing `globalThis.fetch`, verifying it POSTs to `/h3c/prompt/block-assist` with JSON body + `signal` and checks `ok`:

```javascript
test('assistPromptBlock POSTs to /h3c/prompt/block-assist with AbortSignal', async () => {
  const {assistPromptBlock, StoryClient} = await import('../../web/h3c_story_client.mjs');
  const calls = [];
  const origFetch = globalThis.fetch;
  globalThis.fetch = async (url, init) => {
    calls.push({url, init});
    return {ok: true, status: 200, text: async () => JSON.stringify({ok: true, fields: {f1: 'Push In'}, backend: 'http'})};
  };
  try {
    const ac = new AbortController();
    const client = new StoryClient();
    const res = await client.assistPromptBlock({block_key: 'detail_camera'}, {signal: ac.signal});
    assert.equal(res.fields.f1, 'Push In');
    assert.equal(calls.length, 1);
    assert.match(calls[0].url, /\/h3c\/prompt\/block-assist$/);
    assert.equal(calls[0].init.method, 'POST');
    assert.equal(calls[0].init.signal, ac.signal);
    assert.equal(typeof assistPromptBlock, 'function');
  } finally {
    globalThis.fetch = origFetch;
  }
});
```

- [ ] **Step 2: Run JS test to verify it fails**

Run: `node --test tests/js/field_assist.test.mjs`
Expected: FAIL because `assistPromptBlock` is not exported from `web/h3c_story_client.mjs`.

- [ ] **Step 3: Implement `assistPromptBlock` in `web/h3c_story_client.mjs` and `web/h3c_timeline.js`**

- In `web/h3c_story_client.mjs`:
  - Add `export async function assistPromptBlock(payload = {}, opts = {})` calling `request('/block-assist', {...opts, baseUrl: resolvePromptBase(opts.baseUrl), method: 'POST', body: payload, checkOkField: true})`.
  - Add `assistPromptBlock(payload, opts = {})` method on `StoryClient`.
- In `web/h3c_timeline.js`:
  - Expose `assistPromptBlock: (payload, opts) => this.assistPromptBlock(payload, opts)` on the editor host adapter right next to `assistPromptField`.
  - Add `async assistPromptBlock(payload = {}, { signal } = {})` on `TimelineHost` mirroring `assistPromptField` (calling `captureSnapshotForStory()`, guarding `signal?.aborted`, calling `this.storyClient.assistPromptBlock({...payload, snapshot, timeline_id: timelineId, ...(this.projectId ? { project_id: this.projectId } : {})}, { signal })`).

- [ ] **Step 4: Run JS test to verify it passes**

Run: `node --test tests/js/field_assist.test.mjs`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add web/h3c_story_client.mjs web/h3c_timeline.js tests/js/field_assist.test.mjs
git commit -m "feat(field-assist): wire assistPromptBlock through story client and timeline host"
```

---

### Task 3: Frontend Block Assist Controller (`web/h3c_field_assist.mjs`)

**Files:**
- Modify: `web/h3c_field_assist.mjs`
- Test: `tests/js/field_assist.test.mjs`

**Interfaces:**
- Consumes: `editor.host.assistPromptBlock(payload, {signal})` from Task 2, existing `FieldAssistController` internals, `shotTiming`, `lookAt`, `decorateIcon`, `setText`.
- Produces:
  - `FieldAssistController.prototype.attachBlock(container, anchor, meta)`:
    - `container`: parent DOM node containing `anchor`
    - `anchor`: header DOM node (`.h3pf-row-head` or `.h3pf-block-head`); the trigger button is appended inside `anchor` and the inline assist bar is inserted immediately after `anchor` via `anchor.after(bar)` (supported in both browser DOM and `tests/web/fake_dom.mjs`).
    - `meta`: `{id, blockKey, scope: 'shot'|'tab', shotNumber: number|null, label: string, fields: Array<{id, fieldKey, label, shotNumber, itemIndex, itemLabel, clearable, suggestions, dialogueMeta?, getValue: () => string}>, onAccept: (proposalsMap: Map<string, string>) => {ok: boolean, error?: string, focusId?: string}}`
    - Returns the created trigger `<button>` or `null` if `!meta || !meta.fields?.length || !this.canAssist()`.
  - `FieldAssistController.prototype.syncBlockIcons()`: refreshes `wand`/`sparkles` icon and compose submit label for all registered blocks (called automatically when any attached field fires `input`).
  - `FieldAssistController.prototype.buildBlockContext(meta)`: returns `{prompt, shared_prompt, clip_duration, carry_frames, ...(shot_timing), ...(shots_timing), ...(cast)}`.

- [ ] **Step 1: Write failing JS unit tests for `FieldAssistController` block mode**

Extend `makeHarness` in `tests/js/field_assist.test.mjs` to support `assistBlockImpl` and `blockAssistCalls` on `host.assistPromptBlock`. Add tests exercising `FieldAssistController` directly with `attachBlock(...)` (or via a lightweight panel harness):

1. `block assist trigger icon flips wand <-> sparkles live when member fields change` — asserts empty block shows `wand` (`Generate Shot 1 Camera with AI`), typing in a member field swaps to `sparkles` (`Enhance Shot 1 Camera with AI`) and updates open Compose button text.
2. `block assist compose -> running -> preview shows New/Updated/Cleared rows, Keep restore, Refine, Try again, and no-op Accept` — asserts:
   - Compose submits `block_key`, `scope`, `shot_number`, `mode`, `style`, `feedback`, `fields`, `context` to `assistPromptBlock`.
   - Preview renders editable rows only for changed fields with `New` / `Updated` / `Cleared` badges and shows `1 unchanged field kept` when an existing filled field is untouched.
   - Clicking `Keep` on a `Cleared` row restores the original value into `session.proposals`.
   - Clicking `Refine` sends `mode: 'enhance'` with the live edited/kept proposal values as each field's `current_value` and `attempt: 0`.
   - Clicking `Try again` re-runs from `session.originalValues` with `session.initialMode`, `session.initialFeedback`, and `attempt: 1`.
   - If every proposal equals `originalValues` (e.g. after `Keep`/edits), clicking `Accept` closes cleanly without invoking `meta.onAccept` (no-op undo prevented).
   - If `meta.onAccept` returns `{ok: false, error: '...'}`, Preview stays open with inline error banner and preserves edited proposals.
3. `block assist enforces single active session with field assist, error preservation on Refine failure, Cancel/Esc, stale guard, and leave guard` — asserts:
   - Opening a field assist while block is in `preview`/`running` refuses and shows `ACTIVE_ASSIST_MESSAGE`; opening a block while field is in `compose`/`error` closes field cleanly.
   - `blocksLeave()` is `true` in block `running`/`preview` and `false` in `compose`/`error`.
   - Changing `video.prompt` during `running` sets `session.stale = true` and disables `Accept`.
   - Refine failure keeps existing `session.proposals` in `preview` with inline error banner.

- [ ] **Step 2: Run JS tests to verify they fail**

Run: `node --test tests/js/field_assist.test.mjs`
Expected: FAIL because `attachBlock` is not defined on `FieldAssistController`.

- [ ] **Step 3: Implement block mode in `web/h3c_field_assist.mjs`**

In `web/h3c_field_assist.mjs`:
- Add CSS rules in `style()` for `.h3fa-block-preview`, `.h3fa-block-item`, `.h3fa-block-item-head`, `.h3fa-badge`, `.h3fa-badge-new`, `.h3fa-badge-updated`, `.h3fa-badge-cleared`, `.h3fa-cleared-val`, and `.h3fa-kept-note` matching dark-theme tokens (`#1b2029`, `#3c485c`, etc.).
- Initialize `this.blocks = new Map()` in `constructor`, clear it in `beginRender` and `dispose`, and check both `this.fields` and `this.blocks` in `endRender` (matching `session.kind === 'block' ? this.blocks.has(session.blockId) : this.fields.has(session.fieldId)`).
- Call `this.syncBlockIcons()` inside each attached field's `input` listener.
- Implement `attachBlock(container, anchor, meta)`:
  - Guard `!meta || !Array.isArray(meta.fields) || !meta.fields.length || !this.canAssist()`.
  - Create `.h3ct-button.h3fa-trigger` with `wand`/`sparkles` based on whether any `f.getValue().trim() !== ''`, `aria-expanded`, `disabled` when active & running, and append it to `anchor`.
  - Store block entry in `this.blocks.set(meta.id, entry)` with `syncIcon()` that updates icon/aria and open compose submit label/placeholder.
  - If active (`this.session?.kind === 'block' && this.session.blockId === meta.id`), check stale prompt and call `_mountBlockBar(entry, {focus: false})`.
- Implement `buildBlockContext(meta)` reusing `buildContext` logic plus `shots_timing` array for all shots from `shotTiming(...)`.
- Implement block session lifecycle (`_onBlockTriggerClick`, `_mountBlockBar`, `_submitBlockCompose`, `_submitBlockRefine`, `_submitBlockTryAgain`, `_submitBlockRetry`, `_runBlockRequest`, `_acceptBlock`) sharing `_cancelRunning`, `_clearSession`, `_syncDiscardButton`, `_clearAssistNotice`, and `this.selectedStyle`:
  - Mount bar right after `entry.anchor` via `entry.anchor.after(bar)` (supported in both browser DOM and `tests/web/fake_dom.mjs`).
  - In `preview`: compute changed rows (`proposed !== original`), render each row with label + badge (`New` when `!original && proposed`, `Updated` when `original && proposed`, `Cleared` when `original && !proposed`), editable `<input>` (when `f.suggestions?.length`) or `<textarea rows="2">` for non-cleared rows, or strikethrough original preview + `Keep` button (restoring `session.proposals.set(f.id, original)` and re-mounting preview) for cleared rows. Also render a muted `.h3fa-kept-note` when unchanged filled fields exist (`${kept} unchanged field${kept === 1 ? '' : 's'} kept`), and if all fields have been restored to unchanged, show a short note (`No changes to apply.`).
  - In `_acceptBlock`: verify not stale/readOnly, check if any field differs from `session.originalValues` (if none differ, `_clearSession({restoreFocus: true})` without calling `onAccept`), otherwise call `const res = entry.meta.onAccept(new Map(session.proposals))`; if `res && res.ok === false`, set `session.error = res.error || 'Could not apply changes.'` and re-mount preview; otherwise clear session and focus the restored block trigger button (`this.blocks.get(blockId)?.button?.focus?.()`).

- [ ] **Step 4: Run JS tests to verify they pass**

Run: `node --test tests/js/field_assist.test.mjs`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add web/h3c_field_assist.mjs tests/js/field_assist.test.mjs
git commit -m "feat(field-assist): add block mode and multi-field preview to FieldAssistController"
```

---

### Task 4: Prompt Form Block Triggers, Atomic Apply & Module Versions (`h3c_prompt_form.mjs`)

**Files:**
- Modify: `web/h3c_prompt_form.mjs`
- Modify: `web/h3c_field_assist.mjs` (only if `fake_dom` or version hash updates touch imports)
- Test: `tests/js/field_assist.test.mjs`

**Interfaces:**
- Consumes: `FieldAssistController.attachBlock(container, anchor, meta)` from Task 3, `readPromptFields`, `writePromptField`, `SHOT_FIELDS` from `web/h3c_prompt_fields.mjs`, `shotTiming` from `web/h3c_prompt_shots.mjs`.
- Produces:
  - Per-shot `.h3pf-row-head` block triggers on `shots` and all 6 `DETAIL_TABS`.
  - Tab-level `.h3pf-block-head` block triggers on `subject_definitions`, `retention_analysis`, `overall_soundscape`, and on `shots` / `DETAIL_TABS` whenever ≥2 shots exist.
  - `PromptFormPanel.prototype.applyBlockFields(descriptors, proposalsMap, {pinAdvanced = false} = {}) -> {ok: boolean, error?: string}` applying all changed descriptors sequentially via `readPromptFields` + `writePromptField` and committing once with `editor.applyPrompt(source, next, {structural: true})`.

- [ ] **Step 1: Write failing JS integration tests for `PromptFormPanel` block assist**

Add integration tests to `tests/js/field_assist.test.mjs`:

1. `block triggers appear on per-shot headers, whole-tab on >=2 shots, and clip-wide tabs; omitted on 1-shot tab header, Summary, Background music, Existing text, empty Subjects, and read-only`:
   - 1-shot clip on `Camera` tab: only `Shot 1` trigger exists (no `All shots — Camera` trigger).
   - 2-shot clip on `Camera` tab: both `All shots — Camera` and `Shot 1` / `Shot 2` triggers exist.
   - 2-shot clip on `Shots` tab: both `All shots — Shots` and `Shot 1` / `Shot 2` triggers exist.
   - `Subjects & references`: trigger present when ≥1 definition exists; absent when 0 definitions exist.
   - `Reference retention`: trigger present when ≥1 retention exists; absent when 0 exist.
   - `Soundscape`: trigger present (includes virtual `overall_soundscape` when `Include in prompt` is on; excludes it when `Include in prompt` is off).
   - `Summary`, `Background music`, `Existing text`: no block trigger.
   - Read-only or `hasTextAi: false`: no block triggers anywhere.
2. `atomic Camera block Accept adds, updates, and clears cues in one structural applyPrompt call with 1-step Undo and pins Advanced`:
   - Start with `Camera movement: Static Shot` and `Camera speed: Fast`.
   - Accept `{composition: 'Close-up', camera_movement: 'Push In', camera_speed: ''}`.
   - Assert `applyCalls.length === 1`, `applyCalls[0].structural === true`, `Composition: Close-up` + `Camera movement: Push In` present, `Camera speed:` removed, `panel.advanced === true`, and 1 `history.undo()` restores the original prompt verbatim.
3. `atomic Action block Accept handles repeatable Action singleton promotion and clearing without corruption`:
   - Start with `[Shot 1] Elena reaches.\nAction: Reaches for the latch.` + user clicks `Add Shot 1 action` so `Action 2` slot is visible.
   - Accept `{action(null): 'Grabs the iron latch firmly', action(2): 'Pulls the heavy door inward'}`.
   - Assert prompt contains `Action 1: Grabs the iron latch firmly` and `Action 2: Pulls the heavy door inward` cleanly in one `applyPrompt`.
4. `atomic Shots block Accept updates narrative, style, dialogue words, and dialogue delivery while preserving timestamp and speaker metadata`:
   - Start with `[Shot 1] At 0:00.000, Elena stands.\nStyle: Live-action\nDialogue: <Subject 1> (S1), Quietly, says: <d>[English] Wait here.</d>`.
   - Accept updated `shot_description`, `style`, `dialogue_words`, and `dialogue_delivery` in one Shot 1 block Accept.
   - Assert `[Shot 1] At 0:00.000,` and `<Subject 1> (S1)` + `[English]` are preserved, all 4 text fields updated in 1 `applyPrompt` call, and non-manual dialogue mode excludes dialogue fields from the block payload.
5. `Subjects & references, Reference retention, and Soundscape block Accepts preserve structural bindings and handle virtual Soundscape + Include-in-prompt switch`:
   - `Subjects & references` (with `; appearance reference: @image1` and a freshly added `<Subject 2>` draft row): Accept updates `<Subject 1>` preserving `; appearance reference: @image1`, writes `<Subject 2>`, and clears `newRows`.
   - `Reference retention`: Accept updates `detail` preserving target, `[Shot 1]`, scope, and relationship.
   - `Soundscape` (no `overall_soundscape:` section yet, `Include in prompt` on): Accept creates `overall_soundscape:` and writes `Scene sound:` in Shot 1 in one atomic commit. When `Include in prompt` is toggled off, block payload excludes `overall_soundscape` and only contains per-shot `scene_sound`.

- [ ] **Step 2: Run JS tests to verify they fail**

Run: `node --test tests/js/field_assist.test.mjs`
Expected: FAIL because `PromptFormPanel` does not yet render block triggers or `applyBlockFields`.

- [ ] **Step 3: Implement block triggers and `applyBlockFields` in `web/h3c_prompt_form.mjs`**

In `web/h3c_prompt_form.mjs`:
- Add CSS rules in `style()` for `.h3pf-row-head` (`display:flex;align-items:center;justify-content:space-between;gap:6px;margin-bottom:4px`) and `.h3pf-block-head` (`display:flex;align-items:center;justify-content:space-between;gap:6px;padding:4px 0 8px;border-bottom:1px solid #343a46;margin-bottom:4px`).
- Add helper `isCompleteNewRow(kind, value)` returning `true` for complete unsaved rows (`definition` with non-empty `target` and all `sources` having a `slot`; `retention` with `target` and `relationship.trim()`; `dialogue` with valid `speakers` and `language.trim()`), `false` otherwise.
- Track block field descriptors collected during `render()` for the active tab (each descriptor includes `{id, fieldKey, label, shotNumber, itemIndex, itemLabel, clearable, suggestions, dialogueMeta, getValue, kind, section, entryOrdinal, draftKey, cueKey, cueIndex, virtualSoundscape}`):
  - In `shotCards(...)`: wrap `<strong>Shot N</strong>` in `<div class="h3pf-row-head">`, collect that shot's eligible fields (`shot_description`, `style`, and complete manual `dialogue_words` + `dialogue_delivery`), and call `this.assist.attachBlock(row, head, ...)`. If `timing.shots.length >= 2`, prepend `.h3pf-block-head` (`All shots — Shots`) at the top of `parent` and call `this.assist.attachBlock(parent, topHead, ...)` across all shots' descriptors.
  - In `detailTab(...)`: wrap `<strong>Shot N</strong>` in `<div class="h3pf-row-head">`, collect all non-duplicate cue fields rendered for that shot, and call `this.assist.attachBlock(row, head, ...)` with `pinAdvanced: true`. If `shots.length >= 2`, prepend `.h3pf-block-head` (`All shots — ${tab.title}`) at the top of `parent` and call `this.assist.attachBlock(parent, topHead, ...)` with `pinAdvanced: true`.
  - In `render()` for `subject_definitions` and `retention_analysis`: after building rows, if ≥1 eligible descriptor exists (all existing rows + complete `newRows`), prepend `.h3pf-block-head` (`titleOf(this.section)`) to `body` and call `this.assist.attachBlock(body, topHead, ...)`.
  - In `render()` for `overall_soundscape`: check `includeOn = !selected || selected.fields.some(f => f.value.trim())` (the live state of the `Include in prompt` switch); collect clip-wide `overall_soundscape` descriptor(s) if `includeOn` (adding a virtual empty descriptor `{virtualSoundscape: true, getValue: () => ''}` when `includeOn` is true and no existing `overall_soundscape` row is present), plus every shot's `scene_sound` descriptor from `sceneSoundRows(...)`. Prepend `.h3pf-block-head` (`Soundscape`) to `panel` and call `this.assist.attachBlock(panel, topHead, ...)`.
- Implement `applyBlockFields(descriptors, proposalsMap, {pinAdvanced = false} = {})`:
  - Starting from `source = this.editor.video().prompt`, `let next = source`, track `committedDraftKeys = []`, `changed = false`:
  - Iterate descriptors in order; skip any where `(proposalsMap.get(d.id) ?? d.getValue()) === d.getValue()`.
  - Re-parse `const parsed = readPromptFields(next, {tags})` before each write:
    - `cue`: locate live cue entry in `d.section` for `d.shotNumber` matching `e.value.key === d.cueKey && ((e.value.index ?? null) === d.cueIndex || (d.cueIndex === null && e.value.index === 1 && promotedActionSet.has(d.shotNumber)))`; call `writePromptField(next, {expectedSource: next, section: d.section, kind: 'cue', shot: d.shotNumber, entry, value: {key: d.cueKey, index: entry?.value.index ?? d.cueIndex, text: proposed}}, {tags})`. If writing a numbered `action` (`d.cueIndex >= 2`) when a singleton `Action` existed, record `d.shotNumber` in `promotedActionSet`.
    - `narrative`: locate live `kind === 'narrative' && e.shot === d.shotNumber` in `d.section`; call `writePromptField(next, {expectedSource: next, section: d.section, kind: 'narrative', shot: d.shotNumber, entry, value: {text: proposed}}, {tags})`.
    - `dialogue`: locate live `kind === 'dialogue' && e.shot === d.shotNumber` at `d.entryOrdinal` (or `entry = null` with `baseValue` for a complete `newRow`, updating ordinal tracking if newly inserted); merge `{...(entry?.value ?? d.draftValue), [d.fieldKey === 'dialogue_words' ? 'text' : 'delivery']: proposed}` and call `writePromptField(...)`.
    - `definition`: locate live `kind === 'definition'` at `d.entryOrdinal` in `subject_definitions` (or `entry = null` for a complete `newRow`); merge `{...(entry?.value ?? d.draftValue), description: proposed}` and call `writePromptField(...)`.
    - `retention`: locate live `kind === 'retention'` at `d.entryOrdinal` in `retention_analysis` (or `entry = null` for a complete `newRow`); merge `{...(entry?.value ?? d.draftValue), detail: proposed}` and call `writePromptField(...)`.
    - `existing` (`overall_soundscape`): locate existing entry at `d.entryOrdinal` (or `entry = null` for `virtualSoundscape`); if `d.virtualSoundscape && !proposed.trim()`, skip; else call `writePromptField(next, {expectedSource: next, section: 'overall_soundscape', kind: 'existing', shot: null, entry, value: {text: proposed}}, {tags})`.
  - Wrap the loop in `try { ... } catch (err) { return {ok: false, error: err.message}; }`.
  - If `next === source`, return `{ok: true}`.
  - Call `this.editor.flushTyping?.()`.
  - If `pinAdvanced`, call `this.advancedPins.set(this.editor.video().id, true)`.
  - Call `if (this.editor.applyPrompt(source, next, {structural: true}) === false) return {ok: false, error: 'This prompt is read-only or changed.'};`.
  - Update `this.source = next`, remove `committedDraftKeys` from `this.newRows` and `this.drafts`, clear `this.message = ''`, call `this.render()`, and return `{ok: true}`.

- [ ] **Step 4: Run JS tests, update module versions, and run full verification suite**

Run:
```powershell
node --test tests/js/field_assist.test.mjs
node tools/module_versions.mjs --write
node tools/module_versions.mjs --check
node tests/run.mjs
git diff --check
```
Expected:
- `tests/js/field_assist.test.mjs`: PASS
- `node tools/module_versions.mjs --check`: 0 drift
- `node tests/run.mjs`: 100% JS + Python suites PASS with 0 failures
- `git diff --check`: clean (no output)

- [ ] **Step 5: Commit**

```bash
git add web/h3c_prompt_form.mjs web/h3c_field_assist.mjs web/h3c_story_client.mjs web/h3c_timeline.js web/ tests/js/field_assist.test.mjs
git commit -m "feat(prompt-form): wire block AI triggers and atomic multi-field apply"
```
