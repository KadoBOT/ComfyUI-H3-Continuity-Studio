# H3-Continuity Extensions & AI Harness System — Design Spec

- **Date:** 2026-11-29
- **Status:** Draft (ready for builder review)
- **Repos:**
  - `ComfyUI-H3-Continuity-Studio` (Studio core + thin UI/node/route glue)
  - `../H3-Continuity-Extensions` (Companion library repo, authoring skill, validator, PoC extension)
- **WIP Coordination:** Active swarm `44a9d9f8` is executing Phase 24 (`HS1`–`HS6`) and Phase 25 (`MU1`–`MU4`) on `feat/h3-story-rewrite-magnetic-cut`. Phase 1 of this design has **zero file overlap** with `44a9d9f8`.

---

## 1. Intent & Why

MiniMax-H3 is a general audio-video foundation model, not a single-purpose cinema generator. With different planning rules, prompt transforms, conditioning setups, assembly steps, and UI controls, the **same** MiniMax-H3 model behaves like completely different creative tools: a beat-locked motion-graphics music video director, a comic/manga panel animator, a product ad generator, or a documentary b-roll harness.

Hardcoding these workflows into `ComfyUI-H3-Continuity-Studio` bloats Studio and locks creative paradigms behind core releases. Instead, Studio should expose a thin **AI Harness Extension** layer:

1. **In Studio (`ComfyUI-H3-Continuity-Studio`)**: A small (~400 LOC) extension core (`h3_continuity/extensions/`) that discovers installed extensions, runs them in an ordered hook pipeline, dispatches reach-back tool calls, serves their zero-bundler ESM UI modules, and mounts them into the Magnetic Cut shell and a single generic `H3C_ExtensionStack` ComfyUI node.
2. **In a companion library repo (`../H3-Continuity-Extensions`)**: A public catalog of installable extensions (`registry.json`), a strict manifest/README contract + validator (`scripts/validate_extension.py`), and an AI-agent authoring skill (`skills/h3-extension-builder/SKILL.md`) so users can either one-click install community harnesses or ask an AI agent to author a new one that conforms on the first try.
3. **Proved by a real PoC (`beat-sync-motion-graphics`)**: A pure MiniMax-H3 beat-synced motion-graphics music video harness (no HTML/Remotion templates) that exercises every seam—audio analysis tool reach-back, beat-locked planning, prompt transformation, 1:1 `<Audio 1>` conditioning, UI drawer/mode mounting, and FFmpeg frame-accurate beat-cut + master-audio assembly.

---

## 2. Goals, Non-Goals & Anti-Goals (Ponytail)

### Goals
- Turn MiniMax-H3 into pluggable, composable **AI Harnesses** without modifying Studio core per workflow.
- Support both **ComfyUI graph stacking** (`H3C_ExtensionStack` → `H3C_Timeline.extensions`) and **project-level stacking** (`current.json`).
- Keep extension authoring dead simple for humans and AI agents: one folder, one `extension.json`, plain Python functions (`HOOKS` / `TOOLS`), optional vanilla `.mjs` UI.
- Ship zero-overlap Phase 1 core + companion library + `beat-sync-motion-graphics` PoC immediately while `44a9d9f8` finishes Phase 24/25.

### Non-Goals
- **No runtime sandboxing.** ComfyUI custom nodes already run trusted local Python; extensions follow the exact same local-trust model.
- **No automatic `pip install` on load.** Extensions declare optional Python/system requirements in `extension.json` and `README.md`; Studio checks and reports missing optional deps gracefully (with fallbacks where supported) rather than mutating the user's Python environment at import time.
- **No per-extension ComfyUI node classes.** Extensions never register new `io.ComfyNode` types. All graph activation flows through one generic `H3C_ExtensionStack` node.
- **No HTML/CSS/Remotion template rendering in the PoC.** In `beat-sync-motion-graphics`, MiniMax-H3 generates every visual effect, graphic field, impact, and kinetic typography natively; FFmpeg only cuts on exact beat frames and muxes the master audio.
- **No editing `44a9d9f8` active files before Phase 25 lands.** Phase 1 touches zero files owned by the active rewrite.

### Anti-Goals (Ponytail)
- No class-based plugin SDK, abstract base classes, decorators-for-everything, or dependency-injection containers.
- No typed pub/sub event bus or async middleware framework.
- No npm/webpack/vite build step for extension UIs (Studio's `web/` is zero-bundler vanilla ESM).
- No background auto-updaters or hidden network fetches on ComfyUI startup.

---

## 3. Approaches Considered & Picked

| Approach | Summary | Verdict | Why |
|---|---|---|---|
| **1. Thin Hook Pipeline + Manifest-Driven Tool Registry** | ~400 LOC in `h3_continuity/extensions/`. Each extension is a directory with `extension.json` + plain Python module exporting `HOOKS: dict[str, Callable]` and `TOOLS: dict[str, Callable]` + optional vanilla `.mjs` UI. | **Picked** | Minimal surface area, zero OOP boilerplate, trivial for AI agents to author and validate, composable in-order stacking, native fit with Studio's zero-bundler ESM + aiohttp + `H3C_Timeline` architecture. |
| **2. Class-Based Plugin SDK + Typed Event Bus** | `BaseH3Extension` subclasses, lifecycle methods, typed event payloads, registration decorators, DI container. | **Rejected** | 3–4× boilerplate, brittle version coupling between SDK and extensions, fights Ponytail and slows down AI-agent authoring without adding real capability. |
| **3. Sidecar / MCP-First Subprocess Extensions** | Each extension runs as an out-of-process MCP server or HTTP sidecar talking to Studio over localhost. | **Rejected** | Heavyweight UX in ComfyUI (process lifecycle, ports, venvs), breaks deterministic in-graph `H3C_ExtensionStack` execution during `H3C_Timeline.execute()`, and adds IPC latency to every render step. *(Note: external agents still use Studio's existing `mcp_adapter/`, which can invoke extension tools via Studio HTTP routes.)* |

---

## 4. Architecture & Settled Contracts

### 4.1 Disk Layout & Zero-Bundler ESM Serving

Extensions live on disk inside Studio's `extensions/` directory, with an environment override for shared or custom locations:

```text
ComfyUI-H3-Continuity-Studio/
  extensions/                      # gitignored: extensions/* except .gitkeep & README.md
    .gitkeep
    README.md                      # short pointer to H3-Continuity-Extensions library
    beat-sync-motion-graphics/     # installed extension folder (<ext-id>)
      extension.json               # manifest (required)
      README.md                    # docs with required sections (required)
      harness.py                   # Python entrypoint exporting HOOKS and/or TOOLS
      ui/                          # optional vanilla ESM UI files
        drawer.mjs                 # optional Left Rail drawer slot
        mode.mjs                   # optional Workspace Mode takeover slot
        inspector.mjs              # optional Right Inspector panel slot
        *.mjs / *.css              # any local helpers
```

- **Root resolution (`registry.py`)**:
  1. If `H3C_EXTENSIONS_DIR` env var is set and non-empty, use that path.
  2. Otherwise, `<repo_root>/extensions`.
- **Directory name == `extension.json["id"]`**: Lowercase kebab-case (`^[a-z0-9][a-z0-9-]{1,62}$`). Mismatched folder/id is rejected at discovery with a clear warning.
- **ESM Static Serving (Phase 2 route)**:
  - `GET /h3c/extensions/{ext_id}/ui/{rel_path:.*}` serves files strictly under `<ext_root>/<ext_id>/ui/` after `Path.resolve()` containment verification (403/404 on traversal or unknown `ext_id`).
  - Serves `.mjs`/`.js` as `application/javascript; charset=utf-8` and `.css` as `text/css; charset=utf-8`.
  - Studio's frontend dynamically imports extension UIs via `import(\`/h3c/extensions/${extId}/ui/${entry}?v=${encodeURIComponent(versionHash)}\`)` where `versionHash` is derived from `extension.json` version + file mtime (so edits reload without restarting ComfyUI, and without touching Studio's `tools/module_versions.mjs` map).

### 4.2 Studio Extension Core (`h3_continuity/extensions/`)

Four small, focused modules (~400 LOC total) with no circular imports into `routes.py`, `timeline_node.py`, or `web/`:

```text
h3_continuity/extensions/
  __init__.py      # public facade re-exports
  registry.py      # discovery, manifest validation, enabled/order resolution, dep probing
  loader.py        # dynamic importlib loading of harness.py, HOOKS/TOOLS extraction, cache/reload
  pipeline.py      # ExtensionContext, ordered 6-hook runner, call_tool() dispatcher
  installer.py     # fetch registry.json, install/update/remove extension from library or GitHub URL
```

#### `ExtensionContext` (dataclass in `pipeline.py`)
Lightweight runtime handle passed to every hook and tool call:

```python
@dataclass
class ExtensionContext:
    project_id: str | None
    project_dir: Path | None
    output_dir: Path | None
    timeline: dict[str, Any]                  # mutable current.json timeline state
    config: dict[str, Any]                    # per-extension settings from current.json / node
    generate_text: Callable[..., Any] | None  # bound story_backend.generate_text(system, user, images=...)
    queue_render: Callable[..., Any] | None   # optional callback to enqueue box renders
    logger: logging.Logger
    extra: dict[str, Any] = field(default_factory=dict)  # per-run scratchpad shared across hooks
```

- **Decoupling**: `generate_text` and `queue_render` are synchronous callables injected by the caller (routes or `H3C_Timeline.execute()`), so `h3_continuity/extensions/` has **zero import-time dependency** on `story_backend.py`, `routes.py`, or ComfyUI `PromptServer`—making Phase 1 100% unit-testable offline.
- **Import Isolation (`loader.py`) *(Settled)***: `loader.py` mounts each extension directory as a synthetic Python package `h3c_ext.<sanitized_id>` (replacing `-` with `_`, e.g., `h3c_ext.beat_sync_motion_graphics`). Multi-file extensions **must** use package-relative imports (e.g., `from .audio_analyzer import analyze_audio`) so sibling modules like `planner.py` or `utils.py` never collide in `sys.modules` across extensions.
- **Registry URL & Local Install (`installer.py`) *(Settled)***:
  - Default catalog URL: `https://raw.githubusercontent.com/rambrogi/H3-Continuity-Extensions/main/registry.json` (overridable via `H3C_EXTENSIONS_REGISTRY_URL` env var).
  - `installer.py` supports installing extensions from **both** remote GitHub repo/raw URLs and **local filesystem paths** (e.g., `../H3-Continuity-Extensions` or a direct local extension folder) for offline development and testing.

### 4.3 Ordered Hook Pipeline & Reach-Back Tools

An extension's `harness.py` exports plain dictionaries (either or both may be omitted if unused):

```python
HOOKS = {
    "before_plan": before_plan,
    "plan": plan,
    "transform_prompt": transform_prompt,
    "before_render": before_render,
    "after_render": after_render,
    "post_assemble": post_assemble,
}

TOOLS = {
    "analyze_audio": analyze_audio,
}
```

#### The 6 Ordered Hooks

Hooks run in the active stack order (`ext_1 → ext_2 → ... → ext_n`). Each hook receives `(payload: dict, ctx: ExtensionContext)` and returns either an updated `dict` (merged/chained into the next extension) or `None` (no-op, keep previous payload):

| # | Hook | When It Runs | Payload In / Out |
|---|---|---|---|
| 1 | `before_plan` | Before outline/box planning starts | `{"brief": str, "assets": dict, "options": dict}` — enrich brief, attach audio/beat analysis to `ctx.extra` or `payload["analysis"]`. |
| 2 | `plan` | Planning boxes on the timeline | `{"boxes": list[dict], "timeline": dict, "analysis": dict}` — generate or reshape boxes, durations, beat anchors, fresh/continuing flags, and `<Audio 1>` bindings. |
| 3 | `transform_prompt` | Right before a box prompt is compiled/sent to H3 | `{"box_index": int, "box": dict, "prompt": str, "negative": str}` — rewrite/inject motion blocks, enforce visible-text whitelist, apply harness rules. |
| 4 | `before_render` | Inside `H3C_Timeline.execute()` right before calling `comfy_extras.nodes_minimax_h3` | `{"box_index": int, "box": dict, "frame_count": int, "audio_ref": dict | None, "conditioning_opts": dict}` — enforce fresh-box mode, exact frame grid (`17k+5`), 1:1 `<Audio 1>` slice binding (`fully_copy`). |
| 5 | `after_render` | After `H3C_SaveSegment` persists `seg_NNNN.*` | `{"box_index": int, "box": dict, "segment_path": str, "manifest": dict}` — run QA/sync checks, attach receipts/metadata, flag retakes. |
| 6 | `post_assemble` | After all boxes are rendered, **before** Studio's default concatenation | `{"segments": list[dict], "output_path": str, "master_audio": str | None, "timeline": dict}` — **intercepting hook *(Settled)***: returning `{"handled": True, "output_path": ...}` replaces Studio's default concat (avoiding wasted untrimmed concat); if no extension returns `handled: True`, Studio runs default concat. |

- **Sync / Async Execution Contract *(Settled)***:
  - `HOOKS`, `TOOLS`, and `ExtensionContext` callbacks (`generate_text`, `queue_render`) are **synchronous by default** so they execute natively inside synchronous ComfyUI nodes (`H3C_Timeline.execute()`). Phase 2 `aiohttp` routes invoke them via `asyncio.to_thread()`.
  - `pipeline.py` also exposes `run_hook_async(...)` and `call_tool_async(...)`, which tolerate `async def` hooks/tools when invoked from an async context (awaiting coroutines directly, running sync callables via `asyncio.to_thread()`). Calling an `async def` hook/tool from a purely sync entrypoint raises a clear `ExtensionHookError` explaining the mismatch.
- **Error handling**: If a hook raises, `pipeline.py` wraps it in `ExtensionHookError(ext_id, hook_name, cause)` with clear attribution so users/agents immediately see which extension failed and why.
- **Per-Box Metadata Namespacing *(Settled)***: Extension-specific per-box metadata (beat anchors, `exact: true`, energy level, motion block family, text whitelist, etc.) **must** live under a namespaced key `box["ext"][ext_id]`—never as ad-hoc top-level keys on `current.json` boxes—for clean forward-compatibility with `44a9d9f8`'s timeline schema.

#### Reach-Back Tool Dispatch (`call_tool`)

Studio UI, Studio backend routes, or MCP agents can reach back into any enabled extension to invoke a named capability on demand:

```python
result = call_tool(ext_id: str, tool_name: str, payload: dict[str, Any], ctx: ExtensionContext) -> dict[str, Any]
```

- Tools must be declared in `extension.json["tools"]` (name, description, JSON-schema-lite `input` / `output` hints) **and** exported in `harness.py`'s `TOOLS` dict.
- Example: `call_tool("beat-sync-motion-graphics", "analyze_audio", {"audio_path": "..."}, ctx)` returns beat timestamps, downbeats, bar energy 1–5, onsets, drops/builds, and section map.
- Phase 2 exposes this over HTTP as `POST /h3c/extensions/{ext_id}/tools/{tool_name}` (with JSON body as `payload`), making every extension tool immediately callable from the Magnetic Cut UI and `mcp_adapter/`.

### 4.4 Stacking & Activation (ComfyUI Graph + Project Config)

Extensions are activated and ordered through two complementary, consistent mechanisms:

1. **ComfyUI Graph Node (`H3C_ExtensionStack`)** — *Phase 2*:
   - A single generic `io.ComfyNode` modeled after `easy loraStack`:
     - **Inputs:**
       - `extension`: dynamic dropdown populated from discovered `extensions/` (`["none", *installed_ids]`)
       - `enabled`: `bool` (default `True`)
       - `config_json`: optional multiline string (default `"{}"`) for per-extension overrides
       - `prev_stack`: optional custom type `H3C_EXT_STACK` (chains upstream `H3C_ExtensionStack` nodes)
     - **Output:** `ext_stack` (`H3C_EXT_STACK`, serialized list of `{"id": str, "enabled": bool, "config": dict}`) wired into a new optional `extensions` input on `H3C_Timeline`.
   - Chains evaluate upstream-first (`prev_stack` entries, then current node), skipping `enabled=False` or `extension="none"`, deduplicating by `id` (later node overrides config/position).

2. **Project-Level Stack (`current.json`)**:
   - Stored in `h3c_projects/<id>/current.json` under top-level `"extensions"`:
     ```json
     "extensions": [
       { "id": "beat-sync-motion-graphics", "enabled": true, "config": { "fps": 24, "palette": "ao" } }
     ]
     ```
   - Managed from the Magnetic Cut UI Extensions Manager drawer (enable/disable, reorder up/down, edit config).

3. **Resolution Precedence**:
   - When `H3C_Timeline.extensions` is wired and non-empty, the **graph stack** defines the active execution order for that ComfyUI run (merging per-extension `config` on top of any matching `current.json` config).
   - When `H3C_Timeline.extensions` is unwired/empty (or when running from UI/HTTP routes outside a graph run), `current.json["extensions"]` is the active stack.
   - This preserves full reproducibility in saved ComfyUI workflows while letting UI users toggle and reorder harnesses without touching the graph.

### 4.5 Magnetic Cut UI Mount Points (`web/h3c_extensions.mjs`)

Phase 2 adds one small module (`web/h3c_extensions.mjs`) wired into `h3c_studio.mjs` with **3 optional UI slots** plus a built-in **Extensions Manager** drawer:

1. **Built-in Extensions Manager Drawer** (icon in the 56px Left Icon Rail):
   - Lists installed extensions with status badges (active, disabled, missing optional deps), enable/disable toggle, drag/button reorder, and quick config editor.
   - "Browse Library / Install" tab: fetches `registry.json` from `H3C_EXTENSIONS_REGISTRY_URL` (defaulting to `https://raw.githubusercontent.com/rambrogi/H3-Continuity-Extensions/main/registry.json`) or accepts a direct GitHub repo URL / local filesystem path, and calls `POST /h3c/extensions/install`.
2. **Slot 1 — Left Rail Drawer (`ui.drawer`)**:
   - An enabled extension with `"ui": { "drawer": { "entry": "ui/drawer.mjs", "label": "...", "icon": "..." } }` gets an icon button on the 56px Left Icon Rail opening a standard 300px drawer.
3. **Slot 2 — Workspace Mode Takeover (`ui.mode`)**:
   - Optional header mode pill (e.g., `Timeline | Beat Sync`) letting a harness take over the center Stage/Timeline workspace when active, while keeping Studio's 44px header and save/render controls intact.
4. **Slot 3 — Inspector Panel (`ui.inspector`)**:
   - Optional tab/section in the 320px Right Inspector (e.g., per-box beat alignment, motion block family, and visible-text whitelist editor).

#### Minimal ESM Mount Contract
Every extension UI entry module exports a single default or named `mount` function:

```js
export function mount(container, api) {
  // container: HTMLElement owned by this slot
  // api: { extId, getTimeline, patchTimeline, getConfig, setConfig, callTool, getSelectedBox, onTimelineChange, notify }
  return () => { /* optional cleanup on unmount */ };
}
```

- Zero bundler, zero external imports required. If an extension module throws during `import()` or `mount()`, `h3c_extensions.mjs` catches it, renders an inline error banner inside that slot only, and never breaks Studio.

### 4.6 Companion Library Repo (`../H3-Continuity-Extensions`)

A standalone sibling git repo that serves as the community/official catalog, authoring kit, and PoC home:

```text
H3-Continuity-Extensions/
  README.md
  registry.json                           # machine-readable catalog for Studio's Extensions Manager
  .github/
    pull_request_template.md              # contributor checklist (manifest, README sections, validator)
  scripts/
    validate_extension.py                 # CI & local validator for manifest, README, HOOKS/TOOLS, UI paths
  skills/
    h3-extension-builder/
      SKILL.md                            # AI-agent skill for authoring & validating new H3 extensions
  extensions/
    beat-sync-motion-graphics/            # PoC extension (copy/install target)
      extension.json
      README.md
      harness.py
      audio_analyzer.py
      motion_vocab.py
      planner.py
      assembler.py
      ui/
        drawer.mjs
        inspector.mjs
```

#### Exact `extension.json` Schema

```json
{
  "schema_version": 1,
  "id": "beat-sync-motion-graphics",
  "name": "Beat-Sync Motion Graphics",
  "version": "0.1.0",
  "description": "Pure MiniMax-H3 beat-locked motion graphics music video harness.",
  "author": "H3-Continuity",
  "license": "MIT",
  "tags": ["music-video", "motion-graphics", "beat-sync"],
  "entry": "harness.py",
  "hooks": ["before_plan", "plan", "transform_prompt", "before_render", "post_assemble"],
  "tools": [
    {
      "name": "analyze_audio",
      "description": "Analyze track for BPM, beats, downbeats, onsets, bar energy (1-5), drops, and sections.",
      "input": { "audio_path": "string", "fps": "number (optional, default 24)" },
      "output": { "bpm": "number", "beats": "number[]", "downbeats": "number[]", "bars": "object[]", "events": "object[]" }
    }
  ],
  "ui": {
    "drawer": { "entry": "ui/drawer.mjs", "label": "Beat Sync", "icon": "music" },
    "inspector": { "entry": "ui/inspector.mjs", "label": "Beat & Motion" }
  },
  "requirements": {
    "python": ["numpy"],
    "optional_python": ["librosa", "beat-this", "soundfile"],
    "system": ["ffmpeg", "ffprobe"]
  },
  "default_config": {
    "fps": 24,
    "bars_per_box": 2,
    "graphic_ratio_min": 0.5,
    "graphic_ratio_energy5": 0.67
  }
}
```

#### Required `README.md` Sections (enforced by `validate_extension.py`)
Every extension's `README.md` MUST contain these 5 H2 headings:
1. `## What it does`
2. `## How it changes H3`
3. `## Requirements`
4. `## Install`
5. `## Usage`

#### `registry.json` Format
```json
{
  "schema_version": 1,
  "updated_at": "2026-11-29",
  "extensions": [
    {
      "id": "beat-sync-motion-graphics",
      "name": "Beat-Sync Motion Graphics",
      "version": "0.1.0",
      "description": "Pure MiniMax-H3 beat-locked motion graphics music video harness.",
      "path": "extensions/beat-sync-motion-graphics",
      "tags": ["music-video", "motion-graphics", "beat-sync"],
      "hooks": ["before_plan", "plan", "transform_prompt", "before_render", "post_assemble"]
    }
  ]
}
```

#### `scripts/validate_extension.py`
Validates one extension directory (or `--all` against `registry.json`):
- `extension.json` parses, `schema_version == 1`, `id` matches folder name and kebab-case regex, semver `version`, `entry` file exists.
- AST/import check: `entry` defines `HOOKS` and/or `TOOLS` containing every hook/tool declared in `extension.json` (and no undeclared hooks outside the 6 legal hook names), and sibling Python modules inside the extension are imported via package-relative imports (`from .foo import ...`) rather than bare top-level imports that could collide in `sys.modules`.
- Any `ui.{drawer,mode,inspector}.entry` file exists inside `ui/` (no path traversal).
- `README.md` exists and contains all 5 required H2 headings with non-empty bodies.
- When `--all` is passed, verifies `registry.json` stays in sync with `extensions/*`.

#### `skills/h3-extension-builder/SKILL.md`
Concise agent skill teaching any coding agent how to scaffold, implement, and validate a new H3-Continuity extension: explains the 6 hooks (including `post_assemble` `handled: True` interception), sync-by-default `HOOKS`/`TOOLS` + `ExtensionContext`, `h3c_ext.<sanitized_id>` synthetic package relative-import rules, `box["ext"][ext_id]` metadata namespacing, `call_tool`, zero-bundler ESM `mount(container, api)`, `extension.json` schema, required `README.md` sections, and runs `python scripts/validate_extension.py extensions/<id>` before finishing.

### 4.7 PoC Extension: `beat-sync-motion-graphics`

A pure MiniMax-H3 motion graphics music video harness grounded in real H3 motion-graphics production findings (zero HTML/Remotion templates; H3 generates every graphic effect natively):

1. **Audio Analyzer (`audio_analyzer.py`, exposed as tool `analyze_audio`)**:
   - **Zero-dep default tier (`ffmpeg` + `numpy`)**: Decodes mono 22.05 kHz `f32le` PCM via `ffmpeg`, runs 1024-sample / 256-hop FFT for spectral-flux + sub-150 Hz low-band onset envelopes, autocorrelation BPM estimation (70–180 BPM), DP beat tracking, 4-beat downbeat phase selection, per-bar RMS dBFS mapped to **energy levels 1–5** (with 50 ms pre-bar attack guard), section grouping (`A`/`B`/`C`), and confirmed `drop`/`build`/`break` detection (≥2 energy-level delta).
   - **Optional high-accuracy upgrade**: Automatically uses `librosa` + `beat-this` + `soundfile` if installed (never auto-installed), emitting the exact same normalized JSON schema (`bpm`, `beats`, `downbeats`, `onsets`, `bars`, `events`, `sections`, `lyrics_spans` if supplied) plus `backend: "numpy" | "librosa-beat-this"`.

2. **Beat-Locked Fresh-Box Planner (`planner.py`, hooks `before_plan` + `plan`)**:
   - **Deterministic scratch generation + optional LLM enrichment *(Settled)***: `plan` generates beat-locked boxes from scratch deterministically (pure beat-grid + motion-block grammar) even when `ctx.generate_text is None`, and optionally enriches subject/visual phrasing via `ctx.generate_text` when available. All extension-specific per-box fields (beat anchors, `exact: true`, energy level, motion family, text whitelist) are stored under `box["ext"]["beat-sync-motion-graphics"]`.
   - **Fresh boxes only**: Every H3 box starts fresh on a beat frame (`round(beat * fps)`), targets **~2 bars (≤6 s)**, holds **1–4 in-box `[Shot N]` beat cuts**, and marks `exact: true` so tail frames beyond the next box's beat frame are dropped cleanly during assembly (avoiding cross-box continuation drift/duplication).
   - **1:1 Audio Conditioning**: Slices the exact source audio window for each box and binds it as `<Audio 1>` (`fully_copy` in Ref2VA) during `before_render` so MiniMax-H3 locks impacts, type slams, and body snaps directly to transients in `<Audio 1>`.
   - **Deliberately unequal pacing**: Alternates rapid micro-bursts (1f pure-type cards, 2f background detail flashes, 3–6f detail inserts like eye/hand/shoe/emblem), medium action/build shots (18–30f), and **protected living holds** (42–63f / ~2–2.6 s with subtle hair/cloth/grain life—never frozen stills).
   - **Graphic-beat quota**: Enforces **≥50% graphic beats** across the video, rising to **≥67% at energy level 5** (flat graphic fields, kinetic type slams, silhouettes, panel splits, poster cards, impact frames).
   - **H3-friendly choreography rules**:
     - Cast cap: ≤1 moving character per shot (or 2 facing each other); crowds rendered as flat dark silhouettes.
     - Big hero actions split into 2–4 cut-on-movement fragments (wide → face → foot → hand → consequence, each ≥1 beat / ≥12f, distinct angle, starting mid-movement).
     - Couple hero body moves to graphic events (never "hero standing still while background flashes").
     - **4 transitions only**: zero-overlap hard cuts on beats, in-box color flood/drain/wipe, shape/type mask reveals, and graphic match cuts. **No dissolves.**

3. **Anti-Repetition Motion Vocabulary & Prompt Transform (`motion_vocab.py`, hook `transform_prompt`)**:
   - Parameterizes motion blocks into **7 families**: `field`, `type`, `impact`, `trail`, `panel`, `ambient`, `texture` with `{edge}`, `{tone}`, `{material}`, `{words}` slots.
   - Every effect prompt specifies **trigger → onset → direction → peak → recovery** within exact frame/beat bounds.
   - Enforces **no duplicate motion sentences** across the full timeline and **no consecutive reuse** of the same family or beat kind.
   - Enforces a **strict visible-text whitelist** per box (explicitly listing allowed words/phrases from lyric spans or title cards, forbidding random garment logos, UI clutter, or hallucinated lettering).

4. **Frame-Accurate Assembly (`assembler.py`, hook `post_assemble`)**:
   - Intercepts default Studio concatenation by returning `{"handled": True, "output_path": ...}`: trims each rendered box segment (`seg_NNNN.mp4`) to its exact planned beat-frame count (`exact: true`, dropping H3 `17k+5` tail padding), concatenates with zero overlap, and muxes the continuous master audio track underneath via `ffmpeg`/`ffprobe` with frame/sample clock verification.

5. **UI (`ui/drawer.mjs`, `ui/inspector.mjs`)**:
   - Drawer: pick audio track, run `analyze_audio`, display BPM / energy bar strip / detected drops, choose palette preset + energy/graphic ratio controls, and trigger beat-locked plan generation.
   - Inspector: view/edit the selected box's beat range, energy level, motion block family, and visible-text whitelist.

### 4.8 Phased Rollout & WIP Coordination (`44a9d9f8`)

Active swarm `44a9d9f8` is actively modifying:
`web/h3c_studio.mjs`, `web/h3c_timeline_editor.mjs`, `web/h3c_track_editor.mjs`, `web/h3c_prompt_form.mjs`, `h3_continuity/routes.py`, `h3_continuity/timeline.py`, `h3_continuity/story_*`, `h3_continuity/agent_api/projects.py`, and `mcp_adapter/src/h3c_mcp/{tools,jobs}.py`.

#### Phase 1 — Zero-Overlap Core + Companion Library + PoC (Buildable Immediately)
- **In `ComfyUI-H3-Continuity-Studio`** (brand-new files only):
  - `h3_continuity/extensions/{__init__,registry,loader,pipeline,installer}.py`
  - `extensions/.gitkeep`, `extensions/README.md`, and `.gitignore` entry for `extensions/*` (negating `.gitkeep` and `README.md`)
  - `tests/python/test_extensions_core.py` (unit tests for discovery, manifest validation, 6-hook ordering, `call_tool`, installer, and error wrapping)
- **In sibling repo `../H3-Continuity-Extensions`** (new standalone git repo):
  - `README.md`, `registry.json`, `.github/pull_request_template.md`
  - `scripts/validate_extension.py` + tests
  - `skills/h3-extension-builder/SKILL.md`
  - `extensions/beat-sync-motion-graphics/` (full PoC harness + `audio_analyzer.py` + `motion_vocab.py` + `planner.py` + `assembler.py` + `ui/{drawer,inspector}.mjs` + unit tests using synthetic PCM/audio fixtures)

#### Phase 2 — Thin Studio Glue (After `44a9d9f8` Lands Phase 25)
- `h3_continuity/routes.py`: register `/h3c/extensions` (list/reload), `/h3c/extensions/install`, `/h3c/extensions/{ext_id}/tools/{tool_name}`, and static `/h3c/extensions/{ext_id}/ui/{rel_path:.*}`.
- `h3_continuity/extension.py` & `h3_continuity/timeline_node.py`: register `H3C_ExtensionStack` node, add optional `extensions: H3C_EXT_STACK` input on `H3C_Timeline`, invoke `before_render` / `after_render` / `post_assemble` hooks, and wire `before_plan` / `plan` / `transform_prompt` in the planning/prompt pipeline.
- `web/h3c_extensions.mjs` + minimal mount calls in `web/h3c_studio.mjs`: add Extensions Manager icon to the 56px Left Icon Rail, mount enabled extension drawers/modes/inspector panels, and run `node tools/module_versions.mjs --write`.

---

## 5. What's Left to the Builder

### Settled Contracts (Do Not Change Without Re-Spec)
- Approach 1 (plain Python `HOOKS`/`TOOLS` + `extension.json`, no plugin SDK classes, no runtime sandbox, no auto `pip install`).
- Exact disk root (`extensions/<ext-id>/` + `H3C_EXTENSIONS_DIR` override) and aiohttp ESM serving path (`/h3c/extensions/<ext-id>/ui/*`).
- The 4 core modules in `h3_continuity/extensions/` (`registry.py`, `loader.py`, `pipeline.py`, `installer.py`), the 6 hook names, and `call_tool(ext_id, tool_name, payload, ctx)`.
- Sync-by-default `HOOKS`, `TOOLS`, and `ExtensionContext` callbacks (`generate_text`, `queue_render`) with `run_hook_async` / `call_tool_async` tolerating `async def` callables from async contexts (aiohttp routes use `asyncio.to_thread()`).
- Synthetic package import isolation (`h3c_ext.<sanitized_id>`) requiring relative imports in multi-file extensions (enforced in `validate_extension.py` and documented in `SKILL.md`).
- Namespaced per-box metadata under `box["ext"][ext_id]`, deterministic scratch `plan` generation in `beat-sync-motion-graphics` (optional `ctx.generate_text` enrichment), and intercepting `post_assemble` (`{"handled": True, "output_path": ...}`).
- Default registry URL `https://raw.githubusercontent.com/rambrogi/H3-Continuity-Extensions/main/registry.json` (`H3C_EXTENSIONS_REGISTRY_URL` override) + local filesystem path install support in `installer.py`.
- Single generic `H3C_ExtensionStack` node + `current.json["extensions"]` precedence rule.
- Companion repo `../H3-Continuity-Extensions` structure, `extension.json` schema, 5 required `README.md` headings, `validate_extension.py`, and `h3-extension-builder` skill.
- Pure MiniMax-H3 `beat-sync-motion-graphics` PoC requirements (no templates, zero-dep `ffmpeg`+`numpy` analyzer with optional `librosa`/`beat-this`, fresh ~2-bar boxes, 1:1 `<Audio 1>`, ≥50%/≥67% graphic ratio, 7 motion families with anti-repetition, strict text whitelist, FFmpeg exact beat-cut + master audio mux).
- Strict Phase 1 / Phase 2 boundary (zero edits to `44a9d9f8` files in Phase 1).

### Builder's Choice (Sensible Defaults Allowed)
- Exact internal helper decomposition and data structures inside `audio_analyzer.py`, `motion_vocab.py`, `planner.py`, and `assembler.py`.
- Exact HTTP response envelope fields for `/h3c/extensions/*` routes (match existing `h3_continuity/routes.py` JSON style).
- Installer transport details (e.g., GitHub zipball / sparse download via stdlib `urllib` + `zipfile` vs `git` fallback—prefer stdlib `urllib` + `zipfile` so Windows users without `git` in PATH still work).
- Exact visual styling and SVG icons in `web/h3c_extensions.mjs` and `ui/{drawer,inspector}.mjs` (match Magnetic Cut dark tokens).
- Specific starter palette presets in `beat-sync-motion-graphics` (e.g., `ao`, `urban`, `violet`, `ice-vector`, `aaa-intro`).
