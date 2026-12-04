# Prompt Field Assist Writing Styles Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a `Short / Detailed / Elaborate` writing-style dropdown (default `Short`) to Prompt Field AI Assist with 3-tier per-field length boundaries and style-tailored H3 rules.

**Architecture:** Extend `h3_continuity/field_assist.py` with explicit `scale` tiers (`token` / `cue` / `narrative`) on all 44 fields, a compact core H3 rule block for `short`, a `(style, scale)` guidance matrix, and optional `style` validation on `assist_field` / `build_prompts`. Extend `web/h3c_field_assist.mjs` with a session-persistent `<select class="h3ct-select h3fa-style">` in Compose (between the steering input and Generate/Enhance) and Preview (beside follow-up feedback), sending `style` on every request, then re-stamp module versions.

**Tech Stack:** Python (`unittest`, ComfyUI portable Python), vanilla ES Modules (`node --test` with `tests/web/fake_dom.mjs`), `tools/module_versions.mjs`.

**Spec:** `docs/superpowers/specs/2026-12-04-field-assist-writing-styles-design.md`

## Global Constraints

- Allowed `style` values are exactly `"short"` (default), `"detailed"`, and `"elaborate"`.
- `POST /h3c/prompt/field-assist` remains backwards-compatible: omitted or `null` `style` defaults to `"short"`; any other type or string returns HTTP `400`.
- All 44 `FIELD_INSTRUCTIONS` entries declare `"scale"` in `("token", "cue", "narrative")`: 9 `token` (exact match with suggestion-backed fields), 32 `cue`, 3 `narrative` (`shot_description`, `subject_description`, `summary`).
- Keep `min_max_length=1024` in `story_backend.generate_text(...)` so local thinking models (`<think>`) are not truncated.
- `dialogue_words` stays bounded by the shot's playable duration across all three styles.
- `Elaborate` modifies only the target field and keeps `token` fields single-line.
- Reuse existing `h3ct-select` class; add zero new dependencies.
- After modifying `web/h3c_field_assist.mjs`, run `node tools/module_versions.mjs --write` so `tests/js/module_versions.test.mjs` passes.

## Review Focus

1. **Missing, `null`, or malformed `style` in API requests:** omitted or `null` `style` must default to `"short"`, while non-strings (`True`, `123`, `[]`) or unknown/wrong-case strings (`""`, `"dense"`, `"SHORT"`) must return HTTP `400` before acquiring `FIELD_ASSIST_LOCK`. *(Pinned in Task 1)*
2. **`token` single-line invariant under `elaborate`:** `elaborate` on a `token` field (e.g. `camera_movement`, `lighting`) must instruct a single-line compact phrase (~12–18 words, never prose sentences) and `clean_field_output` must still flatten newlines. *(Pinned in Task 1)*
3. **Preview style switching across `Try again`, `Refine`, and `Cancel`:** changing the Preview dropdown from `short` to `elaborate` must flow into `Try again` (`mode: session.initialMode`, bumped `attempt`) and `Refine` (`mode: 'enhance'`, `current_value: session.proposal`), and cancelling/closing must preserve the chosen style for the next field in the session. *(Pinned in Task 2)*
4. **Same-video `panel.render()` while Compose or Preview bar is open:** re-rendering must keep the mounted `<select>` value aligned with `controller.selectedStyle` instead of resetting to `"short"`. *(Pinned in Task 2)*
5. **Module `?v=` hash drift after editing `web/h3c_field_assist.mjs`:** import specifiers in `web/h3c_prompt_form.mjs` must be re-stamped with `node tools/module_versions.mjs --write` and verified by `node tests/run.mjs`. *(Pinned in Task 2)*

---

### Task 1: Backend writing styles & 3-tier field scale boundaries

**Files:**
- Modify: `h3_continuity/field_assist.py`
- Test: `tests/python/test_field_assist.py`

**Interfaces:**
- Consumes: `h3_continuity.prompt_guidance.H3_WRITING_RULES`, `h3_continuity.routes.prompt_field_assist` (already maps `ValueError` → HTTP `400`).
- Produces:
  - `WRITING_STYLES: tuple[str, ...] = ("short", "detailed", "elaborate")`
  - `DEFAULT_WRITING_STYLE: str = "short"`
  - `FIELD_SCALES: tuple[str, ...] = ("token", "cue", "narrative")`
  - `FIELD_INSTRUCTIONS[field_key]["scale"]` (`"token" | "cue" | "narrative"`) on all 44 fields.
  - `build_prompts(field_key, mode, *, style="short", current_value="", feedback="", shot_number=None, item_index=None, item_label="", context=None) -> tuple[str, str]`
  - `assist_field(body, *, comfy=None) -> dict` accepting optional `body["style"]` (default `"short"`).

- [ ] **Step 1: Write failing backend tests in `tests/python/test_field_assist.py`**

Add tests covering catalog scale counts/membership, style-aware system/user prompts across `(short, detailed, elaborate)` × `(token, cue, narrative)` + `dialogue_words`, and route `style` defaulting/validation (`400` before lock):

```python
    def test_catalog_scales_cover_all_44_fields(self):
        self.assertEqual(field_assist.WRITING_STYLES, ("short", "detailed", "elaborate"))
        self.assertEqual(field_assist.DEFAULT_WRITING_STYLE, "short")
        self.assertEqual(field_assist.FIELD_SCALES, ("token", "cue", "narrative"))

        by_scale = {s: set() for s in field_assist.FIELD_SCALES}
        for key, entry in field_assist.FIELD_INSTRUCTIONS.items():
            scale = entry.get("scale")
            self.assertIn(scale, by_scale, key)
            by_scale[scale].add(key)

        expected_tokens = {
            "style", "composition", "camera_movement", "camera_speed",
            "camera_amplitude", "shot_size", "effect", "lighting", "dialogue_delivery",
        }
        expected_narratives = {"shot_description", "subject_description", "summary"}
        self.assertEqual(by_scale["token"], expected_tokens)
        self.assertEqual(by_scale["narrative"], expected_narratives)
        self.assertEqual(len(by_scale["cue"]), 32)
        self.assertEqual(sum(len(v) for v in by_scale.values()), 44)

    def test_build_prompts_writing_styles_and_field_scale_boundaries(self):
        # Short uses compact H3 rules (not the full 400-word H3_WRITING_RULES) and proportional bounds per tier
        sys_short_tok, user_short_tok = field_assist.build_prompts(
            "camera_movement", "generate", style="short", shot_number=1, context={"prompt": "[Shot 1] Hall."}
        )
        sys_short_cue, _ = field_assist.build_prompts(
            "overall_soundscape", "generate", style="short", context={"prompt": "[Shot 1] Hall."}
        )
        sys_short_nar, _ = field_assist.build_prompts(
            "shot_description", "generate", style="short", shot_number=1, context={"prompt": "[Shot 1] Hall."}
        )
        for sys_p in (sys_short_tok, sys_short_cue, sys_short_nar):
            self.assertNotIn("Intended effects have a trigger, source, form, motion/decay", sys_p)
            self.assertIn("Short", sys_p)
        self.assertIn("1–3 words", sys_short_tok)
        self.assertIn("8–20 words", sys_short_cue)
        self.assertIn("20–45 words", sys_short_nar)
        self.assertNotIn("20–45 words", sys_short_tok)

        # Detailed uses full H3_WRITING_RULES + faithful framing
        sys_det_nar, user_det_nar = field_assist.build_prompts(
            "shot_description", "enhance", style="detailed", current_value="Elena waits.",
            shot_number=1, context={"prompt": "[Shot 1] Elena waits."}
        )
        self.assertIn("Intended effects have a trigger, source, form, motion/decay", sys_det_nar)
        self.assertIn("45–90 words", sys_det_nar)
        self.assertIn("faithful", (sys_det_nar + user_det_nar).lower())
        self.assertIn("Enhance", user_det_nar)

        # Elaborate allows creative expansion + contradiction repair; token fields stay single-line & compact
        sys_elab_tok, user_elab_tok = field_assist.build_prompts(
            "camera_movement", "enhance", style="elaborate", current_value="Zoom In",
            shot_number=1, context={"prompt": "[Shot 1] Elena stands still."}
        )
        self.assertIn("12–18 words", sys_elab_tok)
        self.assertIn("single-line", sys_elab_tok.lower())
        self.assertNotIn("70–130 words", sys_elab_tok)
        self.assertIn("Enhance", user_elab_tok)

        sys_elab_nar, user_elab_nar = field_assist.build_prompts(
            "shot_description", "enhance", style="elaborate", current_value="She sits still while sprinting.",
            shot_number=1, context={"prompt": "[Shot 1] She sits still while sprinting."}
        )
        self.assertIn("70–130 words", sys_elab_nar)
        self.assertIn("contradict", (sys_elab_nar + user_elab_nar).lower())

        # dialogue_words always includes playable duration guard across styles
        for st in field_assist.WRITING_STYLES:
            sys_dlg, _ = field_assist.build_prompts(
                "dialogue_words", "generate", style=st, shot_number=1,
                context={"prompt": "[Shot 1] Mara turns.", "shot_timing": {"number": 1, "duration": 2.5}},
            )
            self.assertIn("playable duration", sys_dlg.lower(), st)

        # Unknown style raises ValueError
        with self.assertRaises(ValueError):
            field_assist.build_prompts("lighting", "generate", style="dense")
```

Also add a route test in `FieldAssistRouteTest`:

```python
    def test_route_style_defaulting_forwarding_and_validation(self):
        seen = []

        async def fake_gen(system, user, images=(), **kwargs):
            seen.append({"system": system, "user": user, "kwargs": kwargs})
            return "Slow push in toward hands"

        # Omitted style and style=None both default to "short"; explicit style="elaborate" forwards cleanly
        for override in ({}, {"style": None}, {"style": "elaborate"}):
            payload = _base_payload(field_key="shot_description", **override)
            with mock.patch.object(story_writer.WRITER_JOBS, "busy", return_value=None), \
                 mock.patch.object(story_writer, "_resolve_snapshot_from_body", return_value=None), \
                 mock.patch.object(story_backend, "load_ai_settings", return_value={"base_url": "https://api.example/v1", "model": "gpt"}), \
                 mock.patch.object(story_backend, "resolve_backend", return_value="http"), \
                 mock.patch.object(story_backend, "generate_text", side_effect=fake_gen):
                resp = asyncio.run(routes.prompt_field_assist(_FakeRequest(payload)))
            self.assertEqual(resp.status, 200, override)

        self.assertIn("20–45 words", seen[0]["system"])
        self.assertIn("20–45 words", seen[1]["system"])
        self.assertIn("70–130 words", seen[2]["system"])
        self.assertEqual(seen[0]["kwargs"]["min_max_length"], 1024)

        # Invalid style returns 400 even while FIELD_ASSIST_LOCK is held (validated before lock/busy check)
        async def run_invalid():
            async with field_assist.FIELD_ASSIST_LOCK:
                for bad_style in ("", "dense", "SHORT", 123, True, []):
                    r = await routes.prompt_field_assist(_FakeRequest(_base_payload(style=bad_style)))
                    self.assertEqual(r.status, 400, f"style={bad_style!r}")

        asyncio.run(run_invalid())
```

- [ ] **Step 2: Run Python field-assist tests to verify they fail**

Run (from worktree root, using ComfyUI Python or `$H3_PYTHON`):
`$env:COMFY_ROOT="$env:USERPROFILE\ComfyUI\ComfyUI_windows_portable\ComfyUI"; & "$env:USERPROFILE\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest discover -s tests/python -t . -p test_field_assist.py -v`
Expected: FAIL (`AttributeError: module 'h3_continuity.field_assist' has no attribute 'WRITING_STYLES'` and unexpected keyword argument `style`).

- [ ] **Step 3: Implement writing styles and 3-tier field scale boundaries in `h3_continuity/field_assist.py`**

Exact interfaces and values to implement:
- Add constants:
  - `WRITING_STYLES: tuple[str, ...] = ("short", "detailed", "elaborate")`
  - `DEFAULT_WRITING_STYLE: str = "short"`
  - `FIELD_SCALES: tuple[str, ...] = ("token", "cue", "narrative")`
  - `COMPACT_H3_RULES`: concise self-contained core H3 rule block (~4–5 tight lines: self-contained clip/shot phrasing with no cross-clip words like `continues`/`previous`/`again`, observable visible mechanics only, clean full-frame image with no unsolicited vignette/grain/lens flare/overlays).
  - `STYLE_SCALE_GUIDANCE: dict[str, dict[str, str]]` encoding the exact 3×3 matrix from the spec (`token`: `1–3 words` / `6–12 words` / `12–18 words` single-line; `cue`: `8–20 words` / `20–45 words` / `35–70 words`; `narrative`: `20–45 words` / `45–90 words` / `70–130 words`), with faithful framing for `detailed` and creative expansion + contradiction repair within the target field against surrounding shot/clip context for `elaborate`.
- Update `_spec(label, prefix, guidance, suggestions=(), *, scale=None)` so `scale` defaults to `"token"` when `suggestions` is non-empty, else `"cue"`, and explicitly pass `scale="narrative"` for `shot_description`, `subject_description`, and `summary`.
- Update `build_prompts(..., style: str = DEFAULT_WRITING_STYLE, ...)`:
  - Validate `isinstance(style, str) and style in WRITING_STYLES`, else raise `ValueError("style must be 'short', 'detailed', or 'elaborate'.")`.
  - Use `COMPACT_H3_RULES` when `style == "short"` and `prompt_guidance.H3_WRITING_RULES` when `style in ("detailed", "elaborate")`.
  - Append a `Writing style: <Title> (<scale> field)` block containing `STYLE_SCALE_GUIDANCE[style][scale]`.
  - When `field_key == "dialogue_words"`, append a duration guard requiring spoken words to fit comfortably within the shot's playable duration across all three styles.
  - Tailor the `## Task` sentence for `(mode, style)` while preserving `"Enhance"` in `enhance` mode for all styles and mentioning contradiction repair in `elaborate` mode.
- Update `assist_field(body, *, comfy=None)`:
  - Validate `raw_style = body.get("style", DEFAULT_WRITING_STYLE)` before the busy/lock check (`None` -> `DEFAULT_WRITING_STYLE`; must be `str` in `WRITING_STYLES`, else raise `ValueError`).
  - Pass `style=style` to `build_prompts(...)` and keep `min_max_length=1024`.

- [ ] **Step 4: Run Python field-assist tests to verify they pass**

Run:
`$env:COMFY_ROOT="$env:USERPROFILE\ComfyUI\ComfyUI_windows_portable\ComfyUI"; & "$env:USERPROFILE\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest discover -s tests/python -t . -p test_field_assist.py -v`
Expected: PASS (0 failures, 0 errors).

- [ ] **Step 5: Commit Task 1**

```bash
git add h3_continuity/field_assist.py tests/python/test_field_assist.py
git commit -m "feat(field-assist): add writing styles and 3-tier field scale boundaries"
```

---

### Task 2: Frontend style dropdown, session persistence, module stamps & full verification

**Files:**
- Modify: `web/h3c_field_assist.mjs`
- Modify (generated stamp): `web/h3c_prompt_form.mjs`
- Test: `tests/js/field_assist.test.mjs`

**Interfaces:**
- Consumes: `POST /h3c/prompt/field-assist` `style` parameter (`'short' | 'detailed' | 'elaborate'`, from Task 1).
- Produces:
  - Exports `WRITING_STYLES` and `DEFAULT_WRITING_STYLE = 'short'` from `web/h3c_field_assist.mjs`.
  - `FieldAssistController.selectedStyle` initialized to `'short'`, persisted across fields for the open Studio session.
  - `<select class="h3ct-select h3fa-style" aria-label="Writing style for <label>">` placed between the steering input and Generate/Enhance button in Compose, and beside the follow-up input in Preview.
  - Every `assistPromptField` payload includes `style: this.selectedStyle`.

- [ ] **Step 1: Write failing JS tests in `tests/js/field_assist.test.mjs`**

Add a test verifying:
1. Compose row child order is `[steer input, style <select>, submitBtn (Generate/Enhance), cancelBtn]`, `<select>` has class `h3ct-select` and `h3fa-style`, options are `short`/`detailed`/`elaborate` labeled `Short`/`Detailed`/`Elaborate`, and default value is `'short'`.
2. Initial Generate sends `payload.style === 'short'`.
3. Switching `<select>` in Preview to `'elaborate'` and clicking **Try again** sends `payload.style === 'elaborate'`, `mode: 'generate'`, `attempt: 1`; switching to `'detailed'` and clicking **Refine** sends `payload.style === 'detailed'`, `mode: 'enhance'`, `current_value: session.proposal`.
4. Same-video `h.panel.render()` while Compose or Preview is open preserves the selected style on the mounted `<select>`.
5. Cancelling a running request or discarding and opening a different field preserves `selectedStyle` across fields in the session.

```js
test('writing-style dropdown placement, Preview switching, re-render retention, and session persistence', async () => {
  const prompt = 'integrated_multimodal_description:\n[Shot 1] Mara waits by the door.';
  let pending = deferred();
  const h = makeHarness({prompt, assistImpl: () => pending.promise});
  h.advancedSwitch().click();
  h.openTab('Lighting');

  // Compose row order: [steer input, style select, submit button, cancel button]
  h.trigger('Shot 1 Lighting').click();
  let region = h.region();
  const composeRow = findAll(region, (n) => n.classList.contains('h3fa-row'))[0];
  assert.equal(composeRow.children.length, 4);
  assert.equal(composeRow.children[0].tagName, 'INPUT');
  const styleSelect = composeRow.children[1];
  assert.equal(styleSelect.tagName, 'SELECT');
  assert.ok(styleSelect.classList.contains('h3ct-select'));
  assert.ok(styleSelect.classList.contains('h3fa-style'));
  assert.equal(styleSelect.value, 'short');
  assert.deepEqual(
    styleSelect.options.map((o) => [o.value, o.textContent]),
    [['short', 'Short'], ['detailed', 'Detailed'], ['elaborate', 'Elaborate']],
  );
  assert.equal(composeRow.children[2].textContent, 'Generate');
  assert.equal(composeRow.children[3].textContent, 'Cancel');

  // Re-render during Compose preserves chosen style
  styleSelect.value = 'detailed';
  styleSelect.fire('change');
  h.panel.render();
  assert.equal(findAll(h.region(), (n) => n.tagName === 'SELECT')[0].value, 'detailed');

  // Reset to short and submit -> sends style: 'short'
  const composeSel2 = findAll(h.region(), (n) => n.tagName === 'SELECT')[0];
  composeSel2.value = 'short';
  composeSel2.fire('change');
  buttonNamed(h.region(), 'Generate').click();
  assert.equal(h.assistCalls.at(-1).payload.style, 'short');

  pending.resolve({ok: true, text: 'Warm tungsten', backend: 'http'});
  await new Promise((r) => setTimeout(r, 0));

  // Preview mounts mirrored style dropdown beside follow-up input
  region = h.region();
  const previewSelect = findAll(region, (n) => n.tagName === 'SELECT')[0];
  assert.ok(previewSelect);
  assert.equal(previewSelect.value, 'short');

  // Switch to elaborate in Preview -> Try again sends elaborate + attempt 1
  previewSelect.value = 'elaborate';
  previewSelect.fire('change');
  h.panel.render();
  assert.equal(findAll(h.region(), (n) => n.tagName === 'SELECT')[0].value, 'elaborate');

  pending = deferred();
  buttonNamed(h.region(), 'Try again').click();
  assert.equal(h.assistCalls.at(-1).payload.style, 'elaborate');
  assert.equal(h.assistCalls.at(-1).payload.mode, 'generate');
  assert.equal(h.assistCalls.at(-1).payload.attempt, 1);
  pending.resolve({ok: true, text: 'Warm tungsten practical from left doorway', backend: 'http'});
  await new Promise((r) => setTimeout(r, 0));

  // Switch to detailed in Preview -> Refine sends detailed + current proposal
  const previewSelect2 = findAll(h.region(), (n) => n.tagName === 'SELECT')[0];
  previewSelect2.value = 'detailed';
  previewSelect2.fire('change');
  const followUp = findAll(h.region(), (n) => n.tagName === 'INPUT')[0];
  followUp.value = 'cooler rim';
  followUp.fire('input');
  pending = deferred();
  buttonNamed(h.region(), 'Refine').click();
  assert.equal(h.assistCalls.at(-1).payload.style, 'detailed');
  assert.equal(h.assistCalls.at(-1).payload.mode, 'enhance');
  assert.equal(h.assistCalls.at(-1).payload.current_value, 'Warm tungsten practical from left doorway');

  // Cancel during running + Discard preserves selectedStyle ('detailed') when opening another field
  buttonNamed(h.region(), 'Cancel').click();
  buttonNamed(h.region(), 'Discard').click();
  h.trigger('Shot 1 Atmosphere').click();
  assert.equal(findAll(h.region(), (n) => n.tagName === 'SELECT')[0].value, 'detailed');
});
```

- [ ] **Step 2: Run JS field-assist test to verify it fails**

Run: `node --test tests/js/field_assist.test.mjs`
Expected: FAIL (`composeRow.children.length` is `3`, not `4`).

- [ ] **Step 3: Implement the writing-style dropdown in `web/h3c_field_assist.mjs`**

Exact changes in `web/h3c_field_assist.mjs`:
- Export `DEFAULT_WRITING_STYLE = 'short'` and `WRITING_STYLES = [{value: 'short', label: 'Short'}, {value: 'detailed', label: 'Detailed'}, {value: 'elaborate', label: 'Elaborate'}]`.
- Add `.h3fa-style{flex:0 0 auto;width:auto}` to the injected `#h3fa-style` CSS block.
- Initialize `this.selectedStyle = DEFAULT_WRITING_STYLE;` in `FieldAssistController.constructor`.
- Add helper `_styleSelect(entry)` creating `<select class="h3ct-select h3fa-style">` with `aria-label="Writing style for ${entry.meta.label}"`, populated from `WRITING_STYLES`, initialized to `this.selectedStyle`, and updating `this.selectedStyle = select.value` on `change` (guarded to valid `WRITING_STYLES` values).
- In `_mountBar`:
  - `compose`: `row.append(steer, this._styleSelect(entry), submitBtn, cancelBtn);`
  - `preview`: `followRow.append(followUp, this._styleSelect(entry));`
- In `_runRequest`: include `style: this.selectedStyle` in `payload`.

- [ ] **Step 4: Stamp module versions and run full JS + Python test suites**

Run:
```bash
node tools/module_versions.mjs --write
node --test tests/js/field_assist.test.mjs tests/js/module_versions.test.mjs
node tests/run.mjs
```
Expected: All JS and Python tests PASS with 0 failures.

- [ ] **Step 5: Commit Task 2**

```bash
git add web/h3c_field_assist.mjs web/h3c_prompt_form.mjs tests/js/field_assist.test.mjs
git commit -m "feat(field-assist): add Short/Detailed/Elaborate dropdown and session persistence"
```
