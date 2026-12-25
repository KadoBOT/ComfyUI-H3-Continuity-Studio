# H3-Continuity Extensions & AI Harness System Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the zero-overlap Phase 1 H3-Continuity Studio extension core (`h3_continuity/extensions/`), the companion `../H3-Continuity-Extensions` library repo (with validator + AI-agent authoring skill), and the pure MiniMax-H3 `beat-sync-motion-graphics` PoC extension, verified end-to-end—plus concise Phase 2 glue outlines deferred until `44a9d9f8` lands Phase 25.

**Architecture:** Thin (~400 LOC) manifest-driven hook pipeline + tool registry in `ComfyUI-H3-Continuity-Studio/h3_continuity/extensions/` (`registry.py`, `loader.py`, `pipeline.py`, `installer.py`) loading plain Python `HOOKS`/`TOOLS` modules under isolated synthetic packages (`h3c_ext.<sanitized_id>`). A sibling repo (`../H3-Continuity-Extensions`) hosts `registry.json`, `scripts/validate_extension.py`, `skills/h3-extension-builder/SKILL.md`, and the `beat-sync-motion-graphics` PoC harness.

**Tech Stack:** Python 3.10+, `pytest`, `numpy`, `ffmpeg`/`ffprobe` (optional `librosa` + `beat-this` + `soundfile`), zero-bundler Vanilla ES Modules (`.mjs`).

**Spec:** `docs/superpowers/specs/2026-11-29-h3-extensions-harness-design.md`

## Global Constraints

- **Zero overlap with `44a9d9f8` in Phase 1:** Do NOT touch `web/h3c_studio.mjs`, `web/h3c_timeline_editor.mjs`, `web/h3c_track_editor.mjs`, `web/h3c_prompt_form.mjs`, `h3_continuity/routes.py`, `h3_continuity/timeline.py`, `h3_continuity/story_*`, `h3_continuity/agent_api/projects.py`, or `mcp_adapter/src/h3c_mcp/{tools,jobs}.py`.
- **No runtime sandboxing, no auto `pip install` on load, no per-extension ComfyUI node classes, no HTML/Remotion template rendering.**
- **Extension IDs:** lowercase kebab-case `^[a-z0-9][a-z0-9-]{1,62}$`, matching folder name exactly.
- **Root resolution:** `H3C_EXTENSIONS_DIR` env var if non-empty, else `<repo_root>/extensions`.
- **Default registry URL:** `https://raw.githubusercontent.com/rambrogi/H3-Continuity-Extensions/main/registry.json` (overridable via `H3C_EXTENSIONS_REGISTRY_URL`).
- **Import isolation:** `loader.py` mounts every extension as synthetic package `h3c_ext.<sanitized_id>` (`-` → `_`); multi-file extensions MUST use package-relative imports (`from .foo import ...`).
- **Sync-by-default execution:** `HOOKS`, `TOOLS`, and `ExtensionContext` callbacks (`generate_text`, `queue_render`) are synchronous by default; `pipeline.py` also provides `run_hook_async` / `call_tool_async` that tolerate `async def`.
- **Per-box metadata namespacing:** Extension per-box metadata lives strictly under `box["ext"][ext_id]`, never top-level on `current.json` boxes.
- **Intercepting `post_assemble`:** Returning `{"handled": True, "output_path": ...}` replaces Studio's default concatenation; otherwise Studio runs default concat.
- **Required `README.md` headings:** `## What it does`, `## How it changes H3`, `## Requirements`, `## Install`, `## Usage`.

## Review Focus

1. **Path traversal / symlink escape in manifest `entry`/`ui.*` paths or zipball extraction** → rejected with `ValueError` / validation error, never reading or writing outside `<ext_root>/<ext_id>` (pinned in Task 1, Task 3, Task 4).
2. **Sibling module `sys.modules` collision when two installed extensions both define `planner.py`** → isolated under `h3c_ext.<id_a>.planner` vs `h3c_ext.<id_b>.planner` with zero clobbering (pinned in Task 1).
3. **Sync `run_hook` / `call_tool` called on an `async def` hook or tool** → raises `ExtensionHookError` naming `ext_id` and `hook_name` instead of silently returning an unawaited coroutine (pinned in Task 2).
4. **Silent or ultra-short (<1 bar) audio passed to `analyze_audio`** → returns a valid degraded analysis dict (fallback BPM, no `NaN` or `ZeroDivisionError`) (pinned in Task 5).
5. **Failed update over an already-installed extension (malformed zip/folder)** → stages to temp dir and validates before replacing, leaving the existing working install untouched on failure (pinned in Task 3).

---

## File Structure

```text
ComfyUI-H3-Continuity-Studio/
  .gitignore                                    # append extensions/* (!.gitkeep, !README.md)
  extensions/
    .gitkeep
    README.md
  h3_continuity/extensions/
    __init__.py                                 # public facade re-exports
    registry.py                                 # ExtensionContext, ExtensionManifest, discovery, order resolution, dep probing
    loader.py                                   # synthetic-package h3c_ext.<sanitized_id> loader, HOOKS/TOOLS extraction
    pipeline.py                                 # ExtensionHookError, run_hook[_async], call_tool[_async]
    installer.py                                # fetch_registry, install_extension (local + GitHub/zip), uninstall_extension
  tests/
    test_extensions_core.py                     # Task 1
    test_extensions_pipeline.py                 # Task 2
    test_extensions_installer.py                # Task 3
    test_extensions_e2e.py                      # Task 7

../H3-Continuity-Extensions/
  README.md                                     # Task 4
  registry.json                                 # Task 4 (updated with PoC entry)
  .github/pull_request_template.md              # Task 4
  docs/roadmap-discipline/
    features.md                                 # Task 4 (Recovery State ledger)
    readiness-checklist.md                      # Task 4
  skills/h3-extension-builder/SKILL.md          # Task 4
  scripts/validate_extension.py                 # Task 4
  tests/
    test_validate_extension.py                  # Task 4
    test_audio_analyzer.py                      # Task 5
    test_beat_sync_harness.py                   # Task 6
  extensions/beat-sync-motion-graphics/
    extension.json                              # Task 5
    README.md                                   # Task 5
    audio_analyzer.py                           # Task 5
    motion_blocks.py                            # Task 6
    planner.py                                  # Task 6
    assembler.py                                # Task 6
    harness.py                                  # Task 6
    ui/
      drawer.mjs                                # Task 6
      inspector.mjs                             # Task 6
```

---

## Phase 1: Zero-Overlap Build (Parallel-Safe)

### Task 1 (Studio): Extension Core — `ExtensionContext`, `registry.py`, `loader.py` & Disk Layout

**Files:**
- Create: `h3_continuity/extensions/__init__.py`
- Create: `h3_continuity/extensions/registry.py`
- Create: `h3_continuity/extensions/loader.py`
- Create: `extensions/.gitkeep`
- Create: `extensions/README.md`
- Modify: `.gitignore:1-9` (append `extensions/*`, `!extensions/.gitkeep`, `!extensions/README.md`)
- Test: `tests/test_extensions_core.py`

**Interfaces:**
- Consumes: stdlib only (`dataclasses`, `importlib.util`, `json`, `logging`, `os`, `pathlib`, `re`, `shutil`, `sys`, `types`).
- Produces:
  - `h3_continuity/extensions/registry.py`:
    - `EXTENSION_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")`
    - `VALID_HOOKS = ("before_plan", "plan", "transform_prompt", "before_render", "after_render", "post_assemble")`
    - `@dataclass class ExtensionContext`: fields `project_id: str | None`, `project_dir: Path | None`, `output_dir: Path | None`, `timeline: dict[str, Any]`, `config: dict[str, Any]`, `generate_text: Callable[..., Any] | None`, `queue_render: Callable[..., Any] | None`, `logger: logging.Logger`, `extra: dict[str, Any] = field(default_factory=dict)`
    - `@dataclass class ExtensionRecord`: fields `id: str`, `name: str`, `version: str`, `description: str`, `root: Path`, `entry: Path`, `hooks: tuple[str, ...]`, `tools: dict[str, dict[str, Any]]`, `ui: dict[str, dict[str, Any]]`, `requirements: dict[str, list[str]]`, `default_config: dict[str, Any]`, `missing_requirements: dict[str, list[str]]`, `manifest: dict[str, Any]`
    - `get_extensions_dir(repo_root: Path | None = None) -> Path`
    - `load_manifest(ext_dir: Path) -> ExtensionRecord` (validates schema_version==1, id==folder, path containment for `entry` and `ui.*`, probes python imports + `shutil.which` for system deps without installing)
    - `discover_extensions(ext_root: Path | None = None) -> dict[str, ExtensionRecord]`
    - `resolve_active_stack(discovered: dict[str, ExtensionRecord], project_stack: list[dict[str, Any]] | None, graph_stack: list[dict[str, Any]] | None = None) -> list[tuple[ExtensionRecord, dict[str, Any]]]` (graph_stack takes precedence when non-empty, merging config over matching project_stack entry and `default_config`)
  - `h3_continuity/extensions/loader.py`:
    - `@dataclass class LoadedExtension`: fields `record: ExtensionRecord`, `package_name: str`, `module: types.ModuleType`, `hooks: dict[str, Callable]`, `tools: dict[str, Callable]`
    - `sanitize_package_id(ext_id: str) -> str` (`ext_id.replace("-", "_")`)
    - `load_extension(record: ExtensionRecord, *, reload: bool = False) -> LoadedExtension` (registers synthetic package `h3c_ext.<sanitized_id>` with `__path__ = [str(record.root)]` and loads `entry` as `h3c_ext.<sanitized_id>.<entry_stem>`)

- [ ] **Step 1: Write failing tests in `tests/test_extensions_core.py`**

Include tests with exact assertions:
- `test_get_extensions_dir_env_override(tmp_path, monkeypatch)`: sets `H3C_EXTENSIONS_DIR`, asserts `get_extensions_dir() == tmp_path`.
- `test_discover_and_resolve_stack_precedence(tmp_path)`: creates two valid extensions `alpha-ext` and `beta-ext`; verifies `discover_extensions(tmp_path)` finds both, probes `missing_requirements`, and `resolve_active_stack` honors `graph_stack` order & config merge over `project_stack` and `default_config`, skipping `enabled=False`.
- `test_registry_rejects_path_traversal_and_id_mismatch(tmp_path)`: asserts `load_manifest` raises `ValueError` for folder/id mismatch, `"entry": "../escape.py"`, and `"ui": {"drawer": {"entry": "../../evil.mjs"}}`. *(Review Focus #1)*
- `test_loader_isolates_sibling_modules_across_extensions(tmp_path)`: creates `ext-one` and `ext-two`, both containing sibling `planner.py` returning different constants (`"ONE"` vs `"TWO"`) imported via `from .planner import TAG` in `harness.py`; asserts both load cleanly under `h3c_ext.ext_one` and `h3c_ext.ext_two` and `loaded_one.tools["tag"]({}, ctx) == {"tag": "ONE"}` while `loaded_two.tools["tag"]({}, ctx) == {"tag": "TWO"}`. *(Review Focus #2)*

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_extensions_core.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'h3_continuity.extensions'`.

- [ ] **Step 3: Implement `registry.py`, `loader.py`, `__init__.py`, `extensions/.gitkeep`, `extensions/README.md`, and `.gitignore` update**

- Implement `h3_continuity/extensions/registry.py` with `ExtensionContext`, `ExtensionRecord`, `get_extensions_dir`, `load_manifest`, `discover_extensions`, and `resolve_active_stack`. Enforce `Path.resolve().is_relative_to(ext_dir.resolve())` on `entry` and every `ui.*.entry`.
- Implement `h3_continuity/extensions/loader.py` with `LoadedExtension`, `sanitize_package_id`, and `load_extension`. Ensure parent namespace package `h3c_ext` is created in `sys.modules` as a `types.ModuleType` with `__path__ = []`, and each extension gets `h3c_ext.<sanitized_id>` with `__path__ = [str(record.root)]`. Validate that every hook/tool declared in `record` exists in `HOOKS`/`TOOLS` and is callable.
- Create `h3_continuity/extensions/__init__.py` re-exporting public symbols (guarding optional `pipeline`/`installer` imports if not yet created during parallel execution, or finalizing re-exports in Task 2/3).
- Create `extensions/.gitkeep`, `extensions/README.md` (short pointer to `H3-Continuity-Extensions`), and append `extensions/*`, `!extensions/.gitkeep`, `!extensions/README.md` to `.gitignore`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_extensions_core.py -v`
Expected: All 4 tests PASS.

- [ ] **Step 5: Commit**

```bash
git add .gitignore extensions/.gitkeep extensions/README.md h3_continuity/extensions/__init__.py h3_continuity/extensions/registry.py h3_continuity/extensions/loader.py tests/test_extensions_core.py
git commit -m "feat(extensions): add registry, synthetic-package loader, and disk layout"
```

---

### Task 2 (Studio): Extension Core — Ordered Hook Pipeline & Tool Dispatch (`pipeline.py`)

**Files:**
- Create: `h3_continuity/extensions/pipeline.py`
- Modify: `h3_continuity/extensions/__init__.py` (re-export pipeline symbols)
- Test: `tests/test_extensions_pipeline.py`

**Interfaces:**
- Consumes: `ExtensionContext`, `ExtensionRecord`, `VALID_HOOKS` from `h3_continuity.extensions.registry`; `LoadedExtension` from `h3_continuity.extensions.loader`.
- Produces (`h3_continuity/extensions/pipeline.py`):
  - `class ExtensionHookError(RuntimeError)`: attributes `ext_id: str`, `hook_name: str`, `cause: BaseException`
  - `run_hook(hook_name: str, payload: dict[str, Any], stack: Sequence[tuple[LoadedExtension, dict[str, Any]]], ctx: ExtensionContext) -> dict[str, Any]`
  - `async def run_hook_async(hook_name: str, payload: dict[str, Any], stack: Sequence[tuple[LoadedExtension, dict[str, Any]]], ctx: ExtensionContext) -> dict[str, Any]`
  - `call_tool(ext: LoadedExtension, tool_name: str, payload: dict[str, Any], ctx: ExtensionContext, *, config: dict[str, Any] | None = None) -> dict[str, Any]`
  - `async def call_tool_async(ext: LoadedExtension, tool_name: str, payload: dict[str, Any], ctx: ExtensionContext, *, config: dict[str, Any] | None = None) -> dict[str, Any]`

- [ ] **Step 1: Write failing tests in `tests/test_extensions_pipeline.py`**

Include tests with exact assertions:
- `test_run_hook_chains_in_stack_order_and_handles_none_noop()`: 3 extensions (`a`, `b` returning `None`, `c`) on `transform_prompt`; asserts `payload["trace"] == ["a", "c"]` and per-extension `ctx.config` is set for each call.
- `test_post_assemble_short_circuits_on_handled_true()`: `ext_1` returns `{"handled": True, "output_path": "/out/final.mp4"}`, `ext_2` must NOT run; asserts returned dict has `handled is True` and `output_path == "/out/final.mp4"`. Also tests fallback when no extension returns `handled: True` (`result.get("handled")` is falsy).
- `test_sync_runner_rejects_async_hook_with_clear_error()`: `async def` hook invoked via sync `run_hook` raises `ExtensionHookError` with `err.ext_id` and `err.hook_name` populated (not returning a coroutine). *(Review Focus #3)*
- `test_async_runner_supports_mixed_sync_and_async_hooks_and_tools()`: `run_hook_async` and `call_tool_async` execute both `def` (via `asyncio.to_thread`) and `async def` callables cleanly.
- `test_hook_exception_wrapped_with_attribution()`: raising `ValueError("boom")` inside `ext_b` raises `ExtensionHookError` with `ext_id == "ext-b"`, `hook_name == "plan"`, and `isinstance(err.cause, ValueError)`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_extensions_pipeline.py -v`
Expected: FAIL with `ModuleNotFoundError` / `ImportError`.

- [ ] **Step 3: Implement `h3_continuity/extensions/pipeline.py` and re-export in `__init__.py`**

- Validate `hook_name in VALID_HOOKS` (raise `ValueError` otherwise).
- For each `(loaded_ext, merged_config)` in `stack`: clone/swap `ctx.config = merged_config`, invoke `hook(current_payload, ctx)`, reject `inspect.isawaitable(res)` in sync `run_hook`/`call_tool` by closing the coroutine (to avoid RuntimeWarning) and raising `ExtensionHookError`, merge/replace `current_payload` when `res is not None`, and short-circuit on `hook_name == "post_assemble" and current_payload.get("handled") is True`.
- Wrap any unexpected exception from a hook/tool in `ExtensionHookError(ext_id, name, exc)`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_extensions_pipeline.py -v`
Expected: All 5 tests PASS.

- [ ] **Step 5: Commit**

```bash
git add h3_continuity/extensions/pipeline.py h3_continuity/extensions/__init__.py tests/test_extensions_pipeline.py
git commit -m "feat(extensions): add sync/async hook pipeline and tool dispatcher"
```

---

### Task 3 (Studio): Extension Core — Catalog & Local/GitHub Installer (`installer.py`)

**Files:**
- Create: `h3_continuity/extensions/installer.py`
- Modify: `h3_continuity/extensions/__init__.py` (re-export installer symbols)
- Test: `tests/test_extensions_installer.py`

**Interfaces:**
- Consumes: `ExtensionRecord`, `get_extensions_dir`, `load_manifest` from `h3_continuity.extensions.registry`.
- Produces (`h3_continuity/extensions/installer.py`):
  - `DEFAULT_REGISTRY_URL = "https://raw.githubusercontent.com/rambrogi/H3-Continuity-Extensions/main/registry.json"`
  - `get_registry_url() -> str` (reads `H3C_EXTENSIONS_REGISTRY_URL` env override)
  - `fetch_registry(registry_url: str | None = None, *, timeout: float = 15.0) -> dict[str, Any]` (supports both `http(s)://` URLs via stdlib `urllib.request` and local file paths)
  - `install_extension(source: str | Path, *, dest_root: Path | None = None, ext_id: str | None = None, overwrite: bool = True) -> ExtensionRecord` (supports local extension folder, local library repo path + `ext_id`, local `.zip`, and GitHub repo/zipball URL; stages to temp dir, validates via `load_manifest`, then atomically swaps into `dest_root / record.id`)
  - `uninstall_extension(ext_id: str, *, dest_root: Path | None = None) -> bool`

- [ ] **Step 1: Write failing tests in `tests/test_extensions_installer.py`**

Include tests with exact assertions:
- `test_install_from_local_extension_dir_and_library_repo(tmp_path)`: installs from a direct local extension folder and from a local library repo (`<repo>/extensions/<ext_id>`) into `dest_root`; asserts `ExtensionRecord.id` returned and files copied cleanly.
- `test_install_from_zip_and_rejects_zip_slip_traversal(tmp_path)`: builds a valid `.zip` (passes) and a malicious `.zip` containing `../../evil.txt` (raises `ValueError`, writes nothing outside temp/dest). *(Review Focus #1)*
- `test_installer_preserves_existing_on_invalid_update(tmp_path)`: installs valid `v0.1.0`, then attempts `install_extension(..., overwrite=True)` from a broken folder missing `extension.json`; asserts `ValueError` raised and `v0.1.0` remains intact on disk. *(Review Focus #5)*
- `test_fetch_registry_env_override_and_local_path(tmp_path, monkeypatch)`: verifies `H3C_EXTENSIONS_REGISTRY_URL` overrides `DEFAULT_REGISTRY_URL` and `fetch_registry` reads a local `registry.json` path.
- `test_uninstall_extension_removes_dir_and_rejects_traversal(tmp_path)`: removes installed extension cleanly, returns `False` for missing ID, raises `ValueError` for `"../escape"`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_extensions_installer.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `h3_continuity/extensions/installer.py` and re-export in `__init__.py`**

- Use stdlib `urllib.request`, `zipfile`, `tempfile`, `shutil` (zero external deps, works on Windows without `git` in PATH).
- Guard every zip member path against absolute paths or `..` traversal before extraction.
- Stage into a temp sibling directory under `dest_root`, validate with `load_manifest(staged_dir)`, then swap into `dest_root / record.id` (backing up existing dir until swap succeeds, restoring on error).

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_extensions_installer.py -v`
Expected: All 5 tests PASS.

- [ ] **Step 5: Commit**

```bash
git add h3_continuity/extensions/installer.py h3_continuity/extensions/__init__.py tests/test_extensions_installer.py
git commit -m "feat(extensions): add local/GitHub installer with atomic staging"
```

---

### Task 4 (Sibling Repo `../H3-Continuity-Extensions`): Repo Scaffold, Validator, Skill & Roadmap Ledger

**Files:**
- Create: `../H3-Continuity-Extensions/README.md`
- Create: `../H3-Continuity-Extensions/registry.json`
- Create: `../H3-Continuity-Extensions/.github/pull_request_template.md`
- Create: `../H3-Continuity-Extensions/skills/h3-extension-builder/SKILL.md`
- Create: `../H3-Continuity-Extensions/scripts/validate_extension.py`
- Create: `../H3-Continuity-Extensions/docs/roadmap-discipline/features.md`
- Create: `../H3-Continuity-Extensions/docs/roadmap-discipline/readiness-checklist.md`
- Test: `../H3-Continuity-Extensions/tests/test_validate_extension.py`

**Interfaces:**
- Consumes: Spec Section 4.6 (`extension.json` schema, 5 required `README.md` headings, `registry.json` schema, relative-import isolation rule).
- Produces (`scripts/validate_extension.py`):
  - `REQUIRED_README_HEADINGS = ("## What it does", "## How it changes H3", "## Requirements", "## Install", "## Usage")`
  - `validate_extension_dir(ext_dir: Path) -> list[str]` (returns list of human-readable error strings; empty list == valid)
  - `validate_registry(repo_root: Path) -> list[str]` (checks `registry.json` matches `extensions/*`)
  - CLI: `python scripts/validate_extension.py <ext_dir>` or `python scripts/validate_extension.py --all` (exit code 0 on pass, 1 on errors).

- [ ] **Step 1: Initialize `../H3-Continuity-Extensions` git repo and write failing test `tests/test_validate_extension.py`**

Include tests with exact assertions:
- `test_validate_valid_extension_passes(tmp_path)`: valid `extension.json`, 5 non-empty README headings, `harness.py` exporting declared `HOOKS`/`TOOLS` and using `from .helper import run` relative import, `ui/drawer.mjs` existing → returns `[]`.
- `test_validate_rejects_missing_readme_heading(tmp_path)`: missing `## How it changes H3` → error mentions heading.
- `test_validate_rejects_bare_sibling_import(tmp_path)`: sibling `helper.py` imported as `import helper` or `from helper import run` instead of `from .helper import run` → error flags non-relative sibling import.
- `test_validate_rejects_ui_path_traversal(tmp_path)`: `"ui": {"drawer": {"entry": "../outside.mjs"}}` → error flags path traversal. *(Review Focus #1)*
- `test_validate_rejects_undeclared_or_missing_hooks(tmp_path)`: `extension.json` declares `"plan"` but `HOOKS` omits `"plan"` → error flags missing hook.

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest ../H3-Continuity-Extensions/tests/test_validate_extension.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `scripts/validate_extension.py` and repo scaffold files**

- Implement `scripts/validate_extension.py` using `ast.parse` on `entry` and sibling `.py` files to verify `HOOKS`/`TOOLS` keys and flag bare imports matching sibling `.py` stems (without executing untrusted code).
- Write `README.md`, `registry.json` (initial schema v1), `.github/pull_request_template.md` (checklist covering manifest, 5 README sections, relative imports, `validate_extension.py --all`), `skills/h3-extension-builder/SKILL.md` (concise authoring guide matching spec Section 4.6), and `docs/roadmap-discipline/{features.md, readiness-checklist.md}` Recovery State ledger.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest ../H3-Continuity-Extensions/tests/test_validate_extension.py -v`
Expected: All 5 tests PASS.

- [ ] **Step 5: Commit in `../H3-Continuity-Extensions`**

```bash
git -C ../H3-Continuity-Extensions add .
git -C ../H3-Continuity-Extensions commit -m "chore: scaffold H3-Continuity-Extensions repo, validator, and authoring skill"
```

---

### Task 5 (Sibling Repo — PoC Audio Analyzer): `beat-sync-motion-graphics` Manifest, Docs & `audio_analyzer.py`

**Files:**
- Create: `../H3-Continuity-Extensions/extensions/beat-sync-motion-graphics/extension.json`
- Create: `../H3-Continuity-Extensions/extensions/beat-sync-motion-graphics/README.md`
- Create: `../H3-Continuity-Extensions/extensions/beat-sync-motion-graphics/audio_analyzer.py`
- Test: `../H3-Continuity-Extensions/tests/test_audio_analyzer.py`

**Interfaces:**
- Consumes: `ffmpeg` (subprocess decode to mono 22050 Hz `f32le` PCM) + `numpy`; optional runtime import of `librosa`, `beat_this`, `soundfile`.
- Produces (`audio_analyzer.py`):
  - `analyze_audio(audio_path: str | Path, *, fps: int = 24, prefer_backend: str = "auto") -> dict[str, Any]`
  - Returned dict schema:
    ```python
    {
        "backend": "numpy" | "librosa-beat-this",
        "duration_s": float,
        "fps": int,
        "bpm": float,
        "beats": list[float],          # seconds
        "downbeats": list[float],      # seconds (4-beat bars)
        "onsets": list[float],         # seconds
        "bars": list[dict[str, Any]],  # [{"index": int, "start_s": float, "end_s": float, "dbfs": float, "energy": 1..5, "section": "A"|"B"|"C"}]
        "events": list[dict[str, Any]],# [{"type": "drop"|"build"|"break", "bar": int, "time_s": float, "delta": int}]
        "sections": list[dict[str, Any]],
    }
    ```

- [ ] **Step 1: Write failing tests in `../H3-Continuity-Extensions/tests/test_audio_analyzer.py`**

Include tests with exact assertions (generating synthetic WAV files via stdlib `wave` + `numpy`, no external audio fixtures needed):
- `test_analyze_audio_synthetic_120bpm_click_track_with_drop(tmp_path)`: synthesizes a 16-second 120 BPM click track (bars 0–3 quiet level, bars 4–7 loud kick+hi-hat drop); calls `analyze_audio(wav_path, fps=24, prefer_backend="numpy")`; asserts `backend == "numpy"`, `116.0 <= bpm <= 124.0`, `len(beats) >= 24`, `len(bars) >= 6`, later bars have higher `energy` (1–5) than quiet bars, and at least one `"drop"` or `"build"` event is detected.
- `test_analyze_audio_handles_silence_and_short_clip_without_nan(tmp_path)`: synthesizes a 0.5-second silent WAV; asserts `analyze_audio` returns valid dict with finite `bpm > 0`, `duration_s > 0`, no `NaN` in `bars`/`dbfs`, and no exception. *(Review Focus #4)*
- `test_analyze_audio_missing_file_raises_file_not_found()`: asserts `FileNotFoundError` for nonexistent path.

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest ../H3-Continuity-Extensions/tests/test_audio_analyzer.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Write `extension.json`, `README.md`, and implement `audio_analyzer.py`**

- Write `extension.json` matching spec Section 4.6 verbatim (`id: "beat-sync-motion-graphics"`, 5 hooks, `analyze_audio` tool, `ui.drawer` + `ui.inspector`, requirements, `default_config`).
- Write `README.md` with all 5 required H2 headings (`## What it does`, `## How it changes H3`, `## Requirements`, `## Install`, `## Usage`).
- Implement `audio_analyzer.py`:
  - Decode PCM via `ffmpeg -v error -i <path> -ac 1 -ar 22050 -f f32le -` (with stdlib `wave` fallback if input is `.wav` and `ffmpeg` is absent in minimal CI).
  - Zero-dep `numpy` analyzer: 1024-sample / 256-hop Hann FFT → spectral-flux + sub-150 Hz low-band onset envelope → autocorrelation BPM (70–180 BPM) → DP beat tracker → 4-beat downbeat phase picker → per-bar RMS dBFS with 50 ms pre-bar attack guard mapped to energy `1..5` → section grouping (`A`/`B`/`C`) → confirmed `drop`/`build`/`break` events (`abs(delta) >= 2`).
  - Optional `librosa` + `beat-this` + `soundfile` path when `prefer_backend in ("auto", "librosa-beat-this")` and modules are importable; transparently falls back to `"numpy"` otherwise.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest ../H3-Continuity-Extensions/tests/test_audio_analyzer.py -v`
Expected: All 3 tests PASS.

- [ ] **Step 5: Commit in `../H3-Continuity-Extensions`**

```bash
git -C ../H3-Continuity-Extensions add extensions/beat-sync-motion-graphics/extension.json extensions/beat-sync-motion-graphics/README.md extensions/beat-sync-motion-graphics/audio_analyzer.py tests/test_audio_analyzer.py
git -C ../H3-Continuity-Extensions commit -m "feat(beat-sync): add manifest, docs, and zero-dep numpy audio analyzer"
```

---

### Task 6 (Sibling Repo — PoC Planner, Motion Blocks, Assembler, Harness & UI): `beat-sync-motion-graphics`

**Files:**
- Create: `../H3-Continuity-Extensions/extensions/beat-sync-motion-graphics/motion_blocks.py`
- Create: `../H3-Continuity-Extensions/extensions/beat-sync-motion-graphics/planner.py`
- Create: `../H3-Continuity-Extensions/extensions/beat-sync-motion-graphics/assembler.py`
- Create: `../H3-Continuity-Extensions/extensions/beat-sync-motion-graphics/harness.py`
- Create: `../H3-Continuity-Extensions/extensions/beat-sync-motion-graphics/ui/drawer.mjs`
- Create: `../H3-Continuity-Extensions/extensions/beat-sync-motion-graphics/ui/inspector.mjs`
- Modify: `../H3-Continuity-Extensions/registry.json` (register `beat-sync-motion-graphics` entry)
- Test: `../H3-Continuity-Extensions/tests/test_beat_sync_harness.py`

**Interfaces:**
- Consumes: `from .audio_analyzer import analyze_audio` (relative import).
- Produces:
  - `motion_blocks.py`:
    - `FAMILIES = ("field", "type", "impact", "trail", "panel", "ambient", "texture")`
    - `PALETTES: dict[str, dict[str, Any]]` (`ao`, `urban`, `violet`, `ice-vector`, `aaa-intro`)
    - `select_motion_block(energy: int, used_sentences: set[str], prev_family: str | None, *, palette: str = "ao", words: list[str] | None = None) -> dict[str, Any]` (returns `{"family": str, "beat_kind": "graphic"|"hero", "sentence": str}` with trigger→onset→direction→peak→recovery grammar; never duplicates `sentence` or repeats `prev_family`)
  - `planner.py`:
    - `plan_beat_boxes(analysis: dict[str, Any], *, brief: str = "", config: dict[str, Any] | None = None, generate_text: Callable[..., Any] | None = None) -> list[dict[str, Any]]` (builds fresh ~2-bar ≤6s boxes with 1–4 `[Shot N]` beat cuts, unequal pacing, ≥50% graphic beats / ≥67% at energy 5, cast cap ≤1 moving character, 4 transitions only / no dissolves, strict visible-text whitelist, all extension metadata under `box["ext"]["beat-sync-motion-graphics"]`, deterministic when `generate_text is None`)
    - `apply_prompt_constraints(box: dict[str, Any], prompt: str) -> str` (enforces visible-text whitelist & no-dissolve / motion-block trigger-onset-peak-recovery)
  - `assembler.py`:
    - `slice_audio_for_box(master_audio: str | Path, start_s: float, duration_s: float, out_path: Path) -> Path` (1:1 `<Audio 1>` slice via `ffmpeg`)
    - `assemble_beat_synced(segments: list[dict[str, Any]], output_path: str | Path, master_audio: str | Path | None, *, fps: int = 24) -> dict[str, Any]` (trims each segment to exact planned frame count via `ffmpeg`, concatenates with zero overlap, muxes `master_audio`, verifies output duration via `ffprobe`, returns `{"handled": True, "output_path": str(output_path), "total_frames": int}`)
  - `harness.py`:
    - `HOOKS = {"before_plan": ..., "plan": ..., "transform_prompt": ..., "before_render": ..., "post_assemble": ...}`
    - `TOOLS = {"analyze_audio": ...}`
  - `ui/drawer.mjs` & `ui/inspector.mjs`: export `mount(container, api)` returning cleanup function.

- [ ] **Step 1: Write failing tests in `../H3-Continuity-Extensions/tests/test_beat_sync_harness.py`**

Include tests with exact assertions:
- `test_planner_deterministic_offline_enforces_graphic_ratios_and_namespacing()`: feeds a synthetic 16-bar analysis (mix of energy 2, 3, and 5) with `generate_text=None`; asserts:
  - every box is fresh (`box["fresh"] is True`), duration ≤ 6.0 s, and stores metadata under `box["ext"]["beat-sync-motion-graphics"]` (`exact is True`, `beat_start_frame`, `exact_frames`, `energy`, `motion_family`, `text_whitelist`, `shots`).
  - overall graphic-beat ratio ≥ 0.50; energy-5 graphic-beat ratio ≥ 0.67.
  - no duplicate motion sentences across all boxes and no consecutive identical `motion_family`.
  - unequal pacing: shot frame lengths are not all identical.
- `test_planner_optional_generate_text_enrichment()`: passes a stub `generate_text` callback; asserts it is invoked and enriches box prompt phrasing without breaking whitelist or fresh-box invariants.
- `test_transform_prompt_enforces_visible_text_whitelist_and_no_dissolves()`: asserts `transform_prompt` injects explicit whitelist clause and forbids random garment/UI text and dissolves.
- `test_before_render_enforces_fresh_grid_and_audio_ref(tmp_path)`: asserts `before_render` sets `conditioning_opts["audio_mode"] = "fully_copy"` and binds 1:1 `<Audio 1>` slice path.
- `test_post_assemble_trims_and_muxes_with_ffmpeg(tmp_path)`: generates 2 tiny synthetic MP4 segments (with extra tail frames) + 1 WAV via `ffmpeg`; invokes `post_assemble`; asserts `result["handled"] is True`, output MP4 exists, and `ffprobe` frame count matches exact sum of planned `exact_frames` (tail dropped).
- `test_validate_extension_passes_on_poc()`: runs `validate_extension.py --all` against `../H3-Continuity-Extensions` and asserts exit code 0 / `[]` errors.

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest ../H3-Continuity-Extensions/tests/test_beat_sync_harness.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `motion_blocks.py`, `planner.py`, `assembler.py`, `harness.py`, `ui/{drawer,inspector}.mjs`, and update `registry.json`**

- Use strictly package-relative imports (`from .audio_analyzer import analyze_audio`, `from .motion_blocks import ...`, etc.) inside `beat-sync-motion-graphics/`.
- In `ui/drawer.mjs`: render audio path input + "Analyze Track" button calling `api.callTool("analyze_audio", ...)`, BPM/energy bar summary, palette selector, and "Generate Beat-Sync Plan" trigger.
- In `ui/inspector.mjs`: render selected box's `box.ext["beat-sync-motion-graphics"]` beat range, energy level, motion family, and editable visible-text whitelist calling `api.patchTimeline(...)`.
- Add `beat-sync-motion-graphics` entry to `../H3-Continuity-Extensions/registry.json`.

- [ ] **Step 4: Run tests and validator to verify they pass**

Run:
- `pytest ../H3-Continuity-Extensions/tests/ -v`
- `python ../H3-Continuity-Extensions/scripts/validate_extension.py --all`
Expected: All tests PASS and validator exits 0.

- [ ] **Step 5: Commit in `../H3-Continuity-Extensions`**

```bash
git -C ../H3-Continuity-Extensions add extensions/beat-sync-motion-graphics registry.json tests/test_beat_sync_harness.py
git -C ../H3-Continuity-Extensions commit -m "feat(beat-sync): implement motion graphics planner, assembler, harness, and UI"
```

---

### Task 7 (Studio): End-to-End Dogfood Integration Test

**Files:**
- Test: `tests/test_extensions_e2e.py`

**Interfaces:**
- Consumes: `h3_continuity.extensions.{registry, loader, pipeline, installer}` + sibling repo `../H3-Continuity-Extensions`.
- Produces: End-to-end verification proving Studio core + companion repo + PoC extension work together from validation → install → discovery → synthetic-package load → `call_tool("analyze_audio")` → `before_plan` → `plan` → `transform_prompt` → `before_render` → `post_assemble`.

- [ ] **Step 1: Write `tests/test_extensions_e2e.py`**

Single cohesive end-to-end test `test_dogfood_beat_sync_extension_end_to_end(tmp_path)`:
1. Locates sibling repo `Path(__file__).resolve().parents[2] / "H3-Continuity-Extensions"` (skips cleanly only if absent, fails if present and invalid).
2. Runs `scripts/validate_extension.py --all` via `subprocess.run(..., check=True)`.
3. Installs `beat-sync-motion-graphics` from the local sibling repo into `tmp_path / "extensions"` via `install_extension(...)`.
4. Discovers via `discover_extensions(tmp_path / "extensions")`, resolves stack, and loads via `load_extension(...)` (verifying `package_name == "h3c_ext.beat_sync_motion_graphics"`).
5. Synthesizes a 120 BPM WAV + 2 tiny MP4 clips via `ffmpeg`.
6. Calls `call_tool(loaded, "analyze_audio", {"audio_path": str(wav), "fps": 24}, ctx)` and asserts `bpm` in `116..124`.
7. Runs `before_plan` → `plan` → `transform_prompt` → `before_render` → `post_assemble` through `run_hook(...)`, asserting planned boxes use `box["ext"]["beat-sync-motion-graphics"]`, `post_assemble` returns `handled is True`, and the final assembled MP4 exists with exact trimmed frame count.

- [ ] **Step 2: Run full Studio + Extensions test suites**

Run:
- `pytest tests/test_extensions_core.py tests/test_extensions_pipeline.py tests/test_extensions_installer.py tests/test_extensions_e2e.py -v`
- `pytest ../H3-Continuity-Extensions/tests/ -v`
Expected: Every test PASSES with 0 warnings/skips.

- [ ] **Step 3: Commit**

```bash
git add tests/test_extensions_e2e.py
git commit -m "test(extensions): add end-to-end dogfood test with beat-sync-motion-graphics"
```

---

## Phase 2: Deferred Studio Glue (Execute After `44a9d9f8` Lands Phase 25)

> **Do NOT start Phase 2 until `feat/h3-story-rewrite-magnetic-cut` merges to `main`.**

### Task 8 (Deferred): aiohttp Extension Routes (`h3_continuity/routes.py`)
- Register `GET /h3c/extensions` (list discovered + missing deps + active project stack), `POST /h3c/extensions/install` (calls `asyncio.to_thread(install_extension, ...)`), `DELETE /h3c/extensions/{ext_id}`, `POST /h3c/extensions/{ext_id}/tools/{tool_name}` (calls `call_tool_async`), and static `GET /h3c/extensions/{ext_id}/ui/{rel_path:.*}` (with `Path.resolve().is_relative_to(...)` guard, `.mjs` MIME `application/javascript; charset=utf-8`, and `?v=` cache busting).
- Smoke-test routes with `aiohttp.test_utils` including path-traversal 403/404 test.

### Task 9 (Deferred): `H3C_ExtensionStack` Node & `H3C_Timeline` Hook Wiring (`extension.py`, `timeline_node.py`)
- Add single generic `H3C_ExtensionStack` `io.ComfyNode` (`extension` dropdown from `discover_extensions()`, `enabled: bool`, `config_json: str`, optional `prev_stack: H3C_EXT_STACK` → `ext_stack: H3C_EXT_STACK`).
- Add optional `extensions: H3C_EXT_STACK` input on `H3C_Timeline`, resolve active stack via `resolve_active_stack(...)`, and invoke `before_render`, `after_render`, and intercepting `post_assemble` (`handled: True`) synchronously during execution, plus `before_plan` / `plan` / `transform_prompt` in the planning/prompt pipeline.

### Task 10 (Deferred): Magnetic Cut UI Mounts (`web/h3c_extensions.mjs` + `web/h3c_studio.mjs`)
- Create `web/h3c_extensions.mjs`: built-in Extensions Manager drawer (installed list, enable/disable, reorder, browse `registry.json` / install by URL or path) + dynamic `import(/h3c/extensions/${extId}/ui/${entry}?v=${versionHash})` mounter for the 3 optional slots (`ui.drawer` on 56px Left Icon Rail, `ui.mode` Workspace Mode header pill, `ui.inspector` tab in 320px Right Inspector), isolating errors per slot.
- Add minimal mount hook in `web/h3c_studio.mjs` and run `node tools/module_versions.mjs --write` + `tests/js/module_versions.test.mjs`.
