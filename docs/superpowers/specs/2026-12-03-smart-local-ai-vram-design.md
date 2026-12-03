# Smart Local AI VRAM Retention & Auto-Fit Unload Design

**Date:** 2026-12-03
**Branch:** `feat/smart-local-vram` (branched off `origin/feat/h3-story-rewrite-magnetic-cut`)
**Status:** Design specification (pre-implementation)

---

## 1. Intent & Why

Today, every single local OpenAI-compatible HTTP LLM call in H3 Continuity Studio (`story_backend._generate_via_http` — powering Field Assist, Story Outline/Expand/Ripple/Chunk-Edit/Bridge-Draft/Check, Still Prompt Preparation, and Image Descriptions) runs a full teardown cycle:

1. Queue `H3C_StoryTurn` → evict all ComfyUI models from VRAM (`unload_all_models()`).
2. Run one `llm.complete(...)` HTTP request to the local server (Strata, Unsloth Studio, LM Studio, or Ollama).
3. Immediately call `story_vram.unload(...)` in `finally:` → unload the local LLM from VRAM.
4. End the ComfyUI queue turn.

On multi-step authoring sessions (clicking Field Assist on several cues, refining proposals, checking multiple boxes, or preparing still prompts), this forces the local LLM to cold-load and unload on **every single request**, adding 5–30 seconds of model load latency per click.

Conversely, simply leaving a local HTTP LLM resident in VRAM without coordination causes silent **Windows WDDM Shared GPU Memory spill** (or ComfyUI partial CPU offloading) the moment the user runs an image or video workflow on a 12–24 GB GPU, slowing generation 5–20×. Meanwhile, on high-VRAM GPUs (48–96 GB) or lightweight image workflows, unloading the local LLM before every ComfyUI job is unnecessary churn when both models clearly fit side-by-side.

**Smart Local AI VRAM Retention & Auto-Fit Unload** fixes both sides:
- **Keep local HTTP LLMs hot** across consecutive AI calls (skipping both post-call unload and redundant `H3C_StoryTurn` evictions when the same model is already loaded).
- **Release the local HTTP LLM right before an upcoming GPU ComfyUI job** (video, still, reference asset, wired `Generate Text`, VL continuity fallback, or any manual ComfyUI Run) **only when needed** to protect against VRAM spill — keeping the LLM hot when verified GPU headroom clearly accommodates the upcoming workflow.

---

## 2. Goals, Non-Goals & Anti-Goals

### Goals
- **Retain local HTTP LLMs after AI calls**: `story_backend._generate_via_http()` (and legacy `image_descriptions.describe_continuity()` external vision calls) mark the local `(host, model)` resident and keep it loaded instead of calling `story_vram.unload()` after every call.
- **Skip redundant `H3C_StoryTurn` cycles**: consecutive calls to an already-resident local `(host, model)` verify server loaded status and bypass ComfyUI queue turn-taking when ComfyUI is idle and either holds no models or has sufficient raw free VRAM for KV-cache headroom.
- **Universal pre-job VRAM gate**: cover *every* ComfyUI GPU job — Studio Timeline/Still/Reference runs, manual user Runs of arbitrary ComfyUI graphs via `POST /prompt`, External Timeline API renders via `NativeQueue.submit()`, wired `comfy_node` `Generate Text` runs, and in-process `_run_local_textgen_vl()` calls.
- **Conservative auto-fit VRAM check**: compute `effective_free_vram` (including ComfyUI's own reclaimable Aimdo VBARs and non-dynamic loaded models) against `peak_stage_bytes + minimum_inference_memory() + safety_margin` (`+4 GiB` image / `+6 GiB` video), unloading conservatively whenever VRAM is tight or the workflow uses unknown/custom loaders.
- **Zero cost when idle**: when no local HTTP LLM is tracked resident, `on_prompt` and direct release helpers return immediately in microseconds with zero queue items, zero HTTP calls, and zero graph inspection.
- **Validation & cancellation safety**: if a submitted prompt fails ComfyUI validation (HTTP 400) or is deleted from the queue before execution, the release gate skips unloading and keeps the local LLM hot.
- **Zero ComfyUI core monkey-patching**: use only ComfyUI's documented `PromptServer.instance.add_on_prompt_handler()`, standard `io.ComfyNode` registration, and `prompt_queue` APIs.

### Non-Goals
- Monkey-patching ComfyUI internals (`comfy.model_management.load_models_gpu`, `PromptExecutor.execute`, or `main.prompt_worker`).
- Adding new Studio Settings UI toggles (auto-fit handles tight and large GPUs transparently with zero user configuration).
- Changing ComfyUI native `Generate Text` (`TextGenerateV2` / `TextGenerate`) caching behavior — ComfyUI's smart memory + Aimdo Dynamic VRAM already keeps `CLIPLoader` weights warm across calls and auto-evicts them when another ComfyUI node needs VRAM.
- Scanning arbitrary localhost ports to discover local LLMs started entirely outside Studio (Studio manages local LLMs that Studio itself invoked).
- Backporting to `main` (`v1.7.3`).

### Anti-Goals
- Blocking ComfyUI's aiohttp event loop with synchronous HTTP calls inside `on_prompt`.
- Mispredicting VRAM fit on Windows and silently causing WDDM Shared GPU Memory spill into system RAM.
- Breaking `H3C_StoryTurn` mutual exclusion when an unloaded local LLM genuinely needs ComfyUI to evict cached models before loading.
- Leaving stale `resident` state after the user manually unloads a model in LM Studio, Ollama, Unsloth Studio, or Strata (or after Ollama's `keep_alive` expires).
- Killing an in-flight local AI generation mid-stream when a ComfyUI job is queued concurrently.
- Letting an unload failure (offline/refused/unknown local server) crash ComfyUI's worker thread or block the user's queued render.

---

## 3. Approaches Considered

| Approach | Summary | Tradeoffs | Verdict |
|---|---|---|---|
| **1. Universal `on_prompt` + execution-time `H3C_ReleaseLocalAI` gate** | Sync `on_prompt` handler (plus `NativeQueue.submit()` and direct `release_if_needed()` for off-`/prompt` paths) enqueues a lightweight `H3C_ReleaseLocalAI` gate node immediately ahead of GPU prompts whenever a local LLM is resident. The gate runs on ComfyUI's worker thread right before the target job, verifies the target is still queued, re-checks live VRAM headroom, and awaits `story_vram.unload()` only if needed. | Covers **all** ComfyUI runs (Studio + manual workflows + Timeline API); never blocks the aiohttp event loop; evaluates **live** VRAM at execution time rather than stale submission time; skips unload if validation fails or target is cancelled; zero ComfyUI core monkey-patching. | **Selected** |
| **2. Studio-only node/route guards** | Call `story_vram.unload()` only inside Studio routes (`/h3c/stills/prepare`, `/h3c/timeline/prepare`) or `H3C_Timeline.execute()`. | Misses manual ComfyUI Runs of arbitrary workflows (Flux, SDXL, Wan, Qwen, etc.); fires too early at prepare-time even if user never queues or job waits behind another; cannot protect non-H3C graphs. | Rejected |
| **3. Sync blocking unload inside `on_prompt`** | Run a blocking HTTP unload synchronously inside ComfyUI's `add_on_prompt_handler`. | Freezes ComfyUI's single-threaded aiohttp event loop (websockets, UI, `/queue`, `/interrupt`) for up to 10s; fires at submission time before validation (unloading even on HTTP 400 or while an earlier job is still running); evaluates stale VRAM. | Rejected |

---

## 4. User-Decided Requirements vs. Coordinator Calls

### User-Decided Requirements
1. **Keep local AI loaded after calls**: local HTTP LLMs remain resident in VRAM after `generate_text()` calls instead of unloading after every request.
2. **Unload before image/video GPU consumers**: automatically release the local HTTP LLM before ComfyUI GPU jobs when needed.
3. **Conservative auto-fit check for big GPUs**: inspect GPU free headroom vs. upcoming workflow requirements and skip unloading when there is clear verified headroom, falling back conservatively to unload when uncertain or tight.
4. **Architecture**: Approach 1 (universal `on_prompt` + execution-time `H3C_ReleaseLocalAI` gate, no ComfyUI core monkey-patching, zero new Settings UI).

### Coordinator Calls (for User Audit)
1. **Safety margins**: **`+4 GiB`** for image workflows and **`+6 GiB`** for video workflows, added on top of `peak_stage_bytes + model_management.minimum_inference_memory()`.
2. **Symmetric consecutive-call optimization**: when the same local `(host, model)` is already resident and confirmed loaded by its server, consecutive AI calls skip `H3C_StoryTurn` completely (if ComfyUI is idle and either has no models loaded or has `>= 2 GiB` raw CUDA free VRAM for KV-cache headroom).
3. **Universal coverage**: the `on_prompt` gate covers *all* `POST /prompt` submissions (including manual ComfyUI Runs outside Studio), `NativeQueue.submit()` covers External Timeline API renders, and direct `await story_vram.release_if_needed(...)` covers internal GPU paths bypassing `POST /prompt` (`story_backend.py` `comfy_node` path and `image_descriptions.py:_run_local_textgen_vl`).
4. **Validation & cancellation guard**: `H3C_ReleaseLocalAI` tracks `target_prompt_id` with a `1.5s` grace window measured from enqueue creation time (`created_at`), skipping unload whenever the target prompt failed validation (HTTP 400) or was cancelled before execution.
5. **Legacy `describe_continuity` consistency**: external local HTTP vision candidates in `image_descriptions.describe_continuity()` adopt the same `mark_resident` retention semantics (releasing automatically via `H3C_ReleaseLocalAI` before the subsequent still render if needed); `_run_local_textgen_vl()` retains its `finally:` cleanup (plus `cleanup_ephemeral_models()`) because it loads an uncached off-queue `CLIPLoader` instance, and calls `release_if_needed()` beforehand.
6. **History cleanliness**: `H3C_ReleaseLocalAI` is registered with `is_dev_only=True`, queued without `client_id`, and deletes its own ComfyUI History entry ~1 second after completion via `PromptServer.instance.loop.call_later`.

---

## 5. Exact Architecture & Contracts

### File Map

| Path | Action | Responsibility |
|---|---|---|
| `h3_continuity/vram_fit.py` | **Create** | GPU headroom telemetry (`effective_free_vram`, `raw_free_vram`, `comfy_has_loaded_models`), prompt graph VRAM estimator (`PromptVramEstimate`, `estimate_prompt_vram`), and conservative fit decision (`should_unload_local_llm`). |
| `h3_continuity/story_vram.py` | **Modify** | Thread-safe `ResidentLLM` tracker (`mark_resident`, `clear_resident`, `get_resident`), server status probes (`is_server_loaded` for Strata, Unsloth Studio, LM Studio, Ollama `/api/ps`), active local AI call barrier, `RELEASE` / `RELEASES` gate registry, `on_prompt_handler`, `register_prompt_hook`, `enqueue_release_gate_if_needed`, `release_for_gate`, and `release_if_needed`. |
| `h3_continuity/story_node.py` | **Modify** | Add `H3C_ReleaseLocalAI(io.ComfyNode)` (`is_output_node=True`, `is_dev_only=True`) calling `await story_vram.release_for_gate(release_id)`. |
| `h3_continuity/extension.py` | **Modify** | Register `H3C_ReleaseLocalAI` in `H3ContinuityExtension.get_node_list()`. |
| `h3_continuity/routes.py` | **Modify** | Call `story_vram.register_prompt_hook(instance)` inside `register()`. |
| `h3_continuity/timeline_api/native_queue.py` | **Modify** | Call `story_vram.enqueue_release_gate_if_needed(...)` inside `NativeQueue.submit()` right before `prompt_queue.put(...)` (while `on_prompt_handler` skips during `_internal_validation`). |
| `h3_continuity/story_backend.py` | **Modify** | Symmetric retention & consecutive-call fast path in `_generate_via_http()`; direct `await story_vram.release_if_needed(built_prompt)` before `story_inputs.resolve()` in `generate_text()` (`comfy_node` branch). |
| `h3_continuity/image_descriptions.py` | **Modify** | Mark external local HTTP vision candidates resident in `describe_continuity()`; call `await story_vram.release_if_needed(...)` before `_run_local_textgen_vl()`; call `cleanup_ephemeral_models()` in `_run_local_textgen_vl()` `finally:`. |
| `tests/python/test_smart_vram.py` | **Create** | Comprehensive unit tests for `vram_fit.py`, `ResidentLLM` tracking, server probes (incl. Ollama `/api/ps`), `on_prompt` numbering/UUID coordination, `H3C_ReleaseLocalAI` validation/cancel/race/error guards, `NativeQueue.submit()`, and `image_descriptions` paths. |
| `tests/python/test_story_backend.py` | **Modify** | Update `test_http_backend_uses_story_vram_only_for_localhost` for retention semantics + add tests for consecutive fast-path calls, model switching, and `comfy_node` pre-release. |

---

### 5.1 Resident Local LLM Tracker & Server Probes (`h3_continuity/story_vram.py`)

#### Data Structures & Threading Boundary
ComfyUI executes HTTP routes (`story_backend._generate_via_http`, `routes.py`) on the **aiohttp main-thread event loop**, while `H3C_StoryTurn.execute()` and `H3C_ReleaseLocalAI.execute()` run on **ComfyUI's separate `prompt_worker` thread** (with its own event loop). Therefore, all shared state MUST use `threading` primitives — never a cross-loop `asyncio.Lock`.

```python
STATUS_SECONDS = 2.0
LLM_KVCACHE_HEADROOM_BYTES = 2 * 1024**3  # 2 GiB raw free required to coexist with loaded ComfyUI models

@dataclass(frozen=True)
class ResidentLLM:
    base_url: str          # stripped base_url
    model: str             # requested model id / alias
    key: str | None        # bearer key (never logged)
    host: str              # story_keys.host_of(base_url).lower()
    marked_at: float       # time.monotonic()
```

Module-level state (guarded by `_STATE_LOCK = threading.RLock()`):
- `_RESIDENT: ResidentLLM | None = None`
- `_ACTIVE_AI_CALLS: int = 0` — count of in-flight local HTTP `llm.complete(...)` calls
- `_AI_IDLE: threading.Event` — set when `_ACTIVE_AI_CALLS == 0`, cleared while any local HTTP AI call is streaming
- `_RELEASING: bool = False` — `True` while `release_for_gate()` or `release_if_needed()` is actively unloading the resident LLM

Public tracker API:
- `mark_resident(base_url: str, model: str, key: str | None = None) -> ResidentLLM`: constructs and stores `ResidentLLM` under `_STATE_LOCK`.
- `clear_resident(expected: ResidentLLM | None = None) -> None`: clears `_RESIDENT` under `_STATE_LOCK` (if `expected` is provided, clears only if `_RESIDENT == expected` to avoid clobbering a newly marked LLM).
- `get_resident() -> ResidentLLM | None`: returns current `_RESIDENT` under `_STATE_LOCK`.
- `is_releasing() -> bool`: returns `_RELEASING` under `_STATE_LOCK`.
- `active_local_ai()` (context manager): increments `_ACTIVE_AI_CALLS` and clears `_AI_IDLE` on entry; decrements `_ACTIVE_AI_CALLS` and sets `_AI_IDLE` when count reaches 0 on exit (all under `_STATE_LOCK`).

#### Server Loaded Status Probe: `is_server_loaded(resident, timeout=STATUS_SECONDS) -> bool | None`
Uses the same server detection order as `_unload()` with a short `timeout` (`2.0s`) and bearer header if `resident.key` is set:

| Server | Detection & Status Endpoint | `True` (loaded) | `False` (not loaded) |
|---|---|---|---|
| **Unsloth Studio** | `GET /api/health` (`service == "Unsloth UI Backend"`) → `GET /v1/status` | `_unsloth_model(data) is not None` | `_unsloth_model(data) is None` |
| **Strata** | `GET /api/health` (`service == "strata"`) → `GET /v1/status` | `data.get("loaded") is True` | `data.get("loaded") is False` |
| **LM Studio** | `GET /api/v1/models` (`isinstance(data.get("models"), list)`) | `bool(_instances(data["models"], resident.model))` | `_instances(...) == []` |
| **Ollama** | `GET /api/version` (`isinstance(data.get("version"), str)`) → **`GET /api/ps`** | Any entry in `data.get("models", [])` matches `resident.model` (normalizing implicit `:latest` tag on both sides) AND `entry.get("size_vram", 1) > 0` | No matching GPU-resident entry in `/api/ps` |
| **Unknown / Auth Error / Timeout / Network Error** | None of the above matched, HTTP 401/403, or `TimeoutError`/`ClientError` | — | Returns **`None`** (conservative unknown) |

Ollama model-name matching helper:
```python
def _ollama_names_match(requested: str, running: str) -> bool:
    def _norm(name: str) -> str:
        s = str(name or "").strip().lower()
        return s if ":" in s else f"{s}:latest"
    return bool(requested and running) and _norm(requested) == _norm(running)
```

---

### 5.2 Symmetric AI-Call Flow (`h3_continuity/story_backend.py`)

In `_generate_via_http(...)`:

```text
if not on_this_pc(base_url):
    # Remote API: unchanged, zero VRAM coordination
    return await _complete_with_retries(...)

# Local HTTP LLM on this PC:
host = story_keys.host_of(base_url).lower()
resident = story_vram.get_resident()
same_resident = resident is not None and resident.host == host and resident.model == model

# 1. If a DIFFERENT local LLM is tracked resident, unload it first so two local LLMs don't pile up in VRAM.
if resident is not None and not same_resident:
    await story_vram.release_if_needed(force=True, reason="switching local AI model")
    resident = None

# 2. Decide whether we can take the fast path (skip H3C_StoryTurn) or must take a ComfyUI queue turn.
needs_turn = not already_has_turn
if needs_turn and same_resident and not comfy_client.busy() and not story_vram.is_releasing():
    loaded = await story_vram.is_server_loaded(resident)
    if loaded is False:
        story_vram.clear_resident(resident)
        same_resident = False
    else:
        comfy_loaded = vram_fit.comfy_has_loaded_models()
        if not comfy_loaded:
            # ComfyUI holds nothing in VRAM; safe to skip turn even if loaded is None (unknown server).
            needs_turn = False
        elif loaded is True:
            raw_free = vram_fit.raw_free_vram()
            if raw_free is None or raw_free >= story_vram.LLM_KVCACHE_HEADROOM_BYTES:
                # Model weights are already in VRAM and raw free covers KV cache; keep BOTH hot!
                needs_turn = False
            # else: raw free < 2 GiB while ComfyUI holds cached models -> take turn to evict ComfyUI.
        # else (loaded is None and comfy_loaded): unknown server + ComfyUI models loaded -> conservative take_turn.

# 3. Take H3C_StoryTurn only when needed.
if needs_turn:
    await story_vram.take_turn(comfy_client, turn_id, report)

# 4. Run llm.complete(...) under active-call tracking so H3C_ReleaseLocalAI waits if queued mid-stream.
reached = False
try:
    with story_vram.active_local_ai():
        ... # existing retry loop setting reached = True / prev_reached or bool(error.reached)
        return llm.scrub(reply, key)
finally:
    if reached:
        story_vram.mark_resident(base_url, model, key)
    if needs_turn:
        story_vram.end_turn(comfy_client, turn_id)
```

Key invariants of this flow:
- **Never calls `story_vram.unload(...)` after `llm.complete(...)`**: the model stays hot for subsequent Field Assist / Story / Refine / Still-Prompt / Description calls.
- **Error before `reached=True`** (connection refused, DNS error, bad URL): `mark_resident` is NOT called, so `_RESIDENT` stays `None` (no phantom release gate on future ComfyUI jobs).
- **Error or `asyncio.CancelledError` after `reached=True`**: the local server received the request and may have loaded the model into VRAM, so `mark_resident` IS called — keeping future ComfyUI jobs protected while allowing an immediate user retry to stay fast.
- **Concurrent ComfyUI render**: if `comfy_client.busy()` is `True`, `needs_turn` remains `True` and `take_turn()` queues `H3C_StoryTurn` behind the running render, preserving mutual exclusion on the GPU.
- **Direct `comfy_node` pre-release**: in `story_backend.generate_text()`, inside the `if backend == "comfy_node":` branch immediately before `await story_inputs.resolve(...)`, call:
  ```python
  await story_vram.release_if_needed(built_prompt)
  ```
  If no local HTTP LLM is resident, this is an instant no-op; if one is resident, it checks VRAM fit against `built_prompt` (`CLIPLoader` + `TextGenerateV2`) and unloads the HTTP server if needed before ComfyUI loads the native CLIP/LLM weights.

---

### 5.3 VRAM Headroom & Workflow Weight Estimator (`h3_continuity/vram_fit.py`)

#### Constants
```python
GIB = 1024 ** 3
IMAGE_SAFETY_MARGIN_BYTES = 4 * GIB   # +4 GiB (activations, latents, 8 MP VAE decode, cast buffers, WDDM headroom)
VIDEO_SAFETY_MARGIN_BYTES = 6 * GIB   # +6 GiB (W×H×T attention, 3D video VAE, audio VAE, context windows)
```

#### GPU Telemetry Functions

1. **`effective_free_vram(dev=None) -> tuple[int, int] | None`**:
   - Returns `(effective_free_bytes, total_bytes)` on CUDA/XPU/NPU/MLU devices, or `None` when ComfyUI is in CPU/MPS mode or GPU telemetry is unavailable.
   - Exact computation (aligned with `comfy/model_management.py:1927-1967` & `comfy/model_patcher.py:422-430`):
     - `total = int(model_management.get_total_memory(dev))` (return `None` if `<= 0`).
     - `raw_free = int(model_management.get_free_memory(dev))` (`mem_free_cuda + (torch_reserved - torch_active)`).
     - `reclaimable = _comfy_reclaimable_bytes(dev)`:
       1. Aimdo Dynamic VRAM VBARs (guarded with `try/except Exception`): if `comfy.memory_management.aimdo_enabled`, add `comfy_aimdo.model_vbar.vbars_analyze(dev.index if dev.type == "cuda" else None)`.
       2. Non-dynamic loaded ComfyUI models: iterate `list(model_management.current_loaded_models)`; for each live model on `dev` where `not (callable(getattr(patcher, "is_dynamic", None)) and patcher.is_dynamic())`, add `max(0, int(lm.model_loaded_memory()))`. (Skipping `is_dynamic()` models prevents double-counting weights already counted in Aimdo VBARs.)
     - Return `(min(total, max(0, raw_free + reclaimable)), total)`.

2. **`raw_free_vram(dev=None) -> int | None`**:
   - Returns `int(model_management.get_free_memory(dev))` on non-CPU/MPS devices, or `None` when unavailable.

3. **`comfy_has_loaded_models(dev=None) -> bool`**:
   - Returns `True` if `_comfy_reclaimable_bytes(dev) > 0` or any live entry in `model_management.current_loaded_models` on `dev` has `model_loaded_memory() > 0`. Returns `False` on CPU/MPS or import failure.

#### Prompt Graph Estimator: `estimate_prompt_vram(prompt, partial_execution_targets=None) -> PromptVramEstimate`

```python
@dataclass(frozen=True)
class PromptVramEstimate:
    needs_gpu: bool
    is_video: bool
    peak_stage_bytes: int
    unknown: bool
    reason: str
```

Algorithm:
1. **Empty / internal control short-circuit**:
   - Non-dict or empty `prompt` → `PromptVramEstimate(False, False, 0, False, "empty prompt")`.
   - If all nodes have `class_type in {"H3C_StoryTurn", "H3C_ReleaseLocalAI"}` → `PromptVramEstimate(False, False, 0, False, "internal vram control")`.
2. **Reachable node walk**:
   - If `partial_execution_targets` is a non-empty iterable of node IDs, traverse backwards from those targets following `[str_node_id, int_slot]` input links.
   - Else if `nodes.NODE_CLASS_MAPPINGS` is importable, collect all nodes in `prompt` whose mapped class has `getattr(cls, "OUTPUT_NODE", False) is True` and traverse backwards from them.
   - Fallback (e.g., unit tests without full ComfyUI node registry): inspect all nodes in `prompt`.
3. **Video classification (`is_video`)**:
   - `True` if any reachable node's `class_type` is in `VIDEO_CLASS_TYPES` (`H3C_Timeline`, `H3C_Sequence`, `H3C_Continue`, `H3C_ContinuationModel`, `H3C_ContextWindows`, `H3C_SaveSegment`, `MiniMaxH3ImageToVideo`, `MiniMaxH3ReferenceToVideo`, `MiniMaxH3AddGuide`, `EmptyLatentVideo`, `EmptyHunyuanLatentVideo`, `EmptyLTXVLatentVideo`, `EmptyMochiLatentVideo`, `LTXVImgToVideo`, `WanImageToVideo`, `WanFirstLastFrameToVideo`, `SaveVideo`, `CreateVideo`, `VHS_VideoCombine`) OR matches video substrings (`latentvideo`, `tovideo`, `video2video`, `i2v`, `t2v`, `v2v`).
4. **Non-GPU classification (`needs_gpu`)**:
   - Check whether any reachable node is a known loader, an H3C GPU generator (`H3C_PH3ImageStill`, `H3C_MiniMaxH3ImageStill`, `H3C_Timeline`, `H3C_TimelineImage`, `H3C_StillConditioning`, `H3C_Sequence`, `H3C_Continue`, `H3C_ContinuationModel`), or a GPU execution/loader node (`KSampler`, `KSamplerAdvanced`, `SamplerCustom`, `SamplerCustomAdvanced`, `VAEDecode`, `VAEEncode`, `VAEDecodeTiled`, `VAEEncodeTiled`, `CLIPTextEncode`, `TextGenerate`, `TextGenerateV2`, `PH3ImageConditioning`, `MiniMaxH3ImageConditioning`, or `class_type.lower()` containing any of `loader`, `sampler`, `vae`, `clip`, `unet`, `checkpoint`, `lora`, `controlnet`, `upscale`, `ipadapter`, `textgenerate`, `conditioning`, `model` — excluding pure CPU data loaders `LoadImage`, `LoadImageMask`, `LoadAudio`, `LoadVideo`, `VHS_LoadVideo`, `H3C_StillImageSource`, `H3C_ChunkMediaSource`).
   - If NO reachable node requires GPU → return `PromptVramEstimate(needs_gpu=False, is_video=False, peak_stage_bytes=0, unknown=False, reason="no GPU nodes")`.
5. **Known loader table & file-size resolution**:
   Each known loader resolves its filename(s) via `folder_paths.get_full_path(folder, filename)` and `os.path.getsize(path)`:

   | `class_type` | Input key(s) | `folder_paths` folder(s) | Stage bucket | Special handling |
   |---|---|---|---|---|
   | `UNETLoader` | `unet_name` | `("diffusion_models", "unet")` | `unet` (max) | Apply dtype factor (`2.0` if `weight_dtype == "fp32"`, `1.25` for quantized filenames `int4`/`w4a8`/`gptq`/`awq`/`nvfp4`, else `1.0`). |
   | `CheckpointLoaderSimple`, `CheckpointLoader` | `ckpt_name` | `("checkpoints",)` | `checkpoint` (max) | Full checkpoint weight. |
   | `CLIPLoader` | `clip_name` | `("text_encoders", "clip")` | `clip` (max) | Skip (0 bytes) if `inputs.get("device") == "cpu"`. |
   | `DualCLIPLoader` | `clip_name1`, `clip_name2` | `("text_encoders", "clip")` | `clip` (sum within node, max across nodes) | Skip if `inputs.get("device") == "cpu"`. |
   | `TripleCLIPLoader` | `clip_name1..3` | `("text_encoders", "clip")` | `clip` (sum within node, max across nodes) | — |
   | `QuadrupleCLIPLoader` | `clip_name1..4` | `("text_encoders", "clip")` | `clip` (sum within node, max across nodes) | — |
   | `VAELoader` | `vae_name` | `("vae",)` | `vae` (max) | — |
   | `LoraLoader`, `LoraLoaderModelOnly` | `lora_name` | `("loras",)` | `lora` (sum, added to `unet`) | Skip if `lora_name in ("", "None")` or both strengths `== 0`. |
   | `ControlNetLoader` | `control_net_name` | `("controlnet",)` | `controlnet` (sum, added to `unet`) | Co-resident during sampling. |
   | `CLIPVisionLoader` | `clip_name` | `("clip_vision",)` | `clip` (max) | — |
   | `UpscaleModelLoader` | `model_name` | `("upscale_models",)` | `other` (max) | — |
   | `H3C_PH3ImageStill` | `diffusion_model`, `text_encoder`, `vae`, optional `prompt_upsampler` (`!= "off"`) | `diffusion_models`, `text_encoders`, `vae`, `text_encoders` | `unet`, `clip`, `vae`, `clip` | If `lora_stack` input is linked (`list`), mark `unknown=True`. |
   | `H3C_MiniMaxH3ImageStill` | `diffusion_model`, `text_encoder`, `vae`, optional `prompt_enhancer` (`!= "off"`) | `diffusion_models`, `text_encoders`, `vae`, `text_encoders` | `unet`, `clip`, `vae`, `clip` | If `prompt_enhancer == "auto"`, resolve first `minimax_image_nodes.enhancers()` entry if any; if `lora_stack` is linked, mark `unknown=True`. |

6. **Conservative `unknown=True` triggers** (any one immediately marks `unknown=True`):
   - Any reachable node is an unrecognized loader or custom quantized/model loader (`*Loader*` not in the known-loader or pure-CPU-data-loader sets, or `class_type` containing `gguf`, `nf4`, `nunchaku`, `bnb`, `bitsandbytes`, `tensorrt`, `diffusers`, `pulid`, `instantid`, `ipadapter`).
   - Any known loader has a dynamically linked filename (`isinstance(value, list)`) instead of a literal string.
   - Any resolved filename cannot be located via `folder_paths.get_full_path(...)` or `os.path.getsize(...)` fails.
   - `needs_gpu=True` yet `peak_stage_bytes == 0` (e.g., GPU node with no statically visible known loader).
7. **Peak stage aggregation**:
   ```python
   peak_stage_bytes = max(
       clip_stage,
       unet_stage + lora_stage + controlnet_stage,
       vae_stage,
       checkpoint_stage,
       other_stage,
   )
   ```

#### Decision Function: `should_unload_local_llm(...) -> tuple[bool, str]`

```python
def should_unload_local_llm(
    prompt,
    *,
    partial_execution_targets=None,
    estimate: PromptVramEstimate | None = None,
    effective_free: int | None = None,
    min_inference: int | None = None,
) -> tuple[bool, str]:
```

Evaluation order:
1. Compute `est = estimate if estimate is not None else estimate_prompt_vram(prompt, partial_execution_targets=partial_execution_targets)`.
2. If `not est.needs_gpu`: return `(False, f"skip ({est.reason})")`.
3. If `est.unknown`: return `(True, f"unload (conservative: {est.reason})")`.
4. Determine `free_bytes`:
   - If `effective_free is not None`: use it (test injection).
   - Else check `effective_free_vram()`:
     - If `None` and ComfyUI is in CPU/MPS mode: return `(False, "skip (CPU/MPS mode)")`.
     - If `None` otherwise (CUDA telemetry failure): return `(True, "unload (VRAM telemetry unavailable)")`.
     - Else `free_bytes = free_info[0]`.
5. Determine `min_inf`: `min_inference` if provided, else `int(model_management.minimum_inference_memory())` (fallback `1.5 * GIB` on import failure).
6. `margin = VIDEO_SAFETY_MARGIN_BYTES if est.is_video else IMAGE_SAFETY_MARGIN_BYTES`.
7. `required = est.peak_stage_bytes + min_inf + margin`.
8. If `free_bytes >= required`:
   - Return `(False, f"fit ({free_bytes/GIB:.1f} GiB free >= {required/GIB:.1f} GiB needed)")`.
9. Else:
   - Return `(True, f"unload ({free_bytes/GIB:.1f} GiB free < {required/GIB:.1f} GiB needed)")`.

---

### 5.4 Pre-Job Execution Gate (`H3C_ReleaseLocalAI` + `on_prompt` Handler)

#### Exact ComfyUI `server.py` Coordination
Verified against ComfyUI `server.py:1164-1235` and `execution.py:1335-1495`:

1. `post_prompt` runs `json_data = self.trigger_on_prompt(json_data)` synchronously on the aiohttp loop, then **with zero `await` points in between** computes `number` and increments `self.number` (`server.py:1168-1178`), then reads/validates `json_data.get("prompt_id")` (minting `str(uuid.uuid4())` if `None`, `server.py:1182-1196`), then awaits `execution.validate_prompt(...)`, and finally calls `self.prompt_queue.put((number, prompt_id, prompt, extra_data, outputs_to_execute, sensitive))` (`server.py:1230`).
2. `PromptQueue` uses a min-heap (`heapq.heappush`) keyed primarily by `item[0]` (`number`, which ComfyUI itself accepts as `int | float` — see `server.py:1171`).

#### `on_prompt_handler(json_data)` Contract (`story_vram.py`)
Registered once during `routes.register()` via `story_vram.register_prompt_hook(instance)` (guarded by `getattr(instance, "_h3c_local_vram_hook", False)`):

1. **Zero-cost fast path**: if `get_resident() is None`, return `json_data` immediately.
2. **Timeline API internal validation skip**: if `timeline_api.native_queue._internal_validation.get()` is `True`, return `json_data` immediately (handled at actual submission in `NativeQueue.submit()`).
3. **Guard inputs**:
   - `prompt = json_data.get("prompt")`; if not a non-empty `dict`, return `json_data`.
   - Confirm `RELEASE in nodes.NODE_CLASS_MAPPINGS`; if not registered (e.g., headless test), return `json_data`.
   - Validate `client_prompt_id = json_data.get("prompt_id")`:
     - If `client_prompt_id is None`: mint `target_prompt_id = str(uuid.uuid4())` and assign `json_data["prompt_id"] = target_prompt_id` (canonical lowercase hyphenated UUID — passes `server.py:validate_job_id` identically to `server.py:1185`).
     - Else verify it is a valid canonical UUID string (`str(uuid.UUID(client_prompt_id)) == client_prompt_id`); if malformed, return `json_data` unchanged so ComfyUI returns HTTP 400 `invalid_prompt_id`.
   - **Never mutate `json_data["prompt"]` or `json_data["extra_data"]`.**
4. **Submission-time pre-filter**:
   - Compute `estimate = vram_fit.estimate_prompt_vram(prompt, partial_execution_targets=json_data.get("partial_execution_targets"))`.
   - If `not estimate.needs_gpu`: return `json_data` (no gate queued for non-GPU prompts).
   - Check queue state: `running, waiting = server.prompt_queue.get_current_queue_volatile()`.
   - If queue is **idle** (`not running and not waiting`):
     - Run `should_unload, _ = vram_fit.should_unload_local_llm(prompt, estimate=estimate)`.
     - If `not should_unload`: return `json_data` (skip queuing `H3C_ReleaseLocalAI` completely when idle and already clearly fitting!).
5. **Exact `gate_number` calculation** (without mutating `server.number`!):
   - If `"number" in json_data`:
     - Try `gate_number = float(json_data["number"]) - 1e-4`; on `(TypeError, ValueError)` return `json_data`.
   - Else if `bool(json_data.get("front"))`:
     - `gate_number = -float(server.number) - 0.5`
     - Verify ordering: user prompt gets `-server.number`, so `-N - 0.5 < -N` (gate runs strictly before user prompt), and a subsequent front prompt gets `-(N+1)` with gate `-(N+1) - 0.5 < -(N+1) < -N - 0.5`.
   - Else (normal back-of-queue):
     - `gate_number = float(server.number) - 0.5`
     - Verify ordering: previous prompt had `N - 1`, user prompt gets `N`, so `N - 1 < N - 0.5 < N` (gate runs strictly after previous prompt and strictly before user prompt).
6. **Enqueue `H3C_ReleaseLocalAI` synchronously**:
   - Prune any stale `RELEASES` entries older than `3600s`.
   - Mint `release_id = str(uuid.uuid4())` and `gate_prompt_id = str(uuid.uuid4())`.
   - Store `RELEASES[release_id] = ReleaseRequest(target_prompt_id=target_prompt_id, gate_prompt_id=gate_prompt_id, estimate=estimate, created_at=time.monotonic())`.
   - Put exact 6-tuple onto `server.prompt_queue`:
     ```python
     gate_prompt = {"h3c_release": {"class_type": RELEASE, "inputs": {"release_id": release_id}}}
     server.prompt_queue.put((
         gate_number,
         gate_prompt_id,
         gate_prompt,
         {"create_time": int(time.time() * 1000)},
         ["h3c_release"],
         {},
     ))
     ```
   - Return `json_data`.

#### `NativeQueue.submit()` Integration (`h3_continuity/timeline_api/native_queue.py`)
Right before `number = self.instance.number` in `NativeQueue.submit(validated)`:
```python
story_vram.enqueue_release_gate_if_needed(
    self.instance,
    validated["prompt_id"],
    validated["graph"],
    outputs_to_execute=validated.get("outputs_to_execute"),
)
```
Uses the exact same helper (`get_resident() is None` → instant no-op; otherwise computes `estimate`, skips if non-GPU or idle+fit, and enqueues `H3C_ReleaseLocalAI` at `float(instance.number) - 0.5`). Validation-only or failed `NativeQueue.validate()` calls never enqueue a gate, and `NativeQueue` graph-digest immutability checks remain completely untouched.

#### `H3C_ReleaseLocalAI` Node (`h3_continuity/story_node.py` + `extension.py`)
```python
class H3C_ReleaseLocalAI(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id=story_vram.RELEASE,   # "H3C_ReleaseLocalAI"
            display_name="H3 Release local AI",
            category=continuity.CATEGORY,
            description="Frees VRAM held by a local AI server before an upcoming GPU job when headroom is tight.",
            inputs=[io.String.Input("release_id")],
            is_output_node=True,
            is_dev_only=True,
        )

    @classmethod
    async def execute(cls, release_id) -> io.NodeOutput:
        await story_vram.release_for_gate(release_id)
        return io.NodeOutput()
```
Registered alongside `H3C_StoryTurn` in `h3_continuity/extension.py:H3ContinuityExtension.get_node_list()`.

#### Execution-Time Gate Logic: `release_for_gate(release_id)` (`story_vram.py`)
Runs on ComfyUI's worker thread immediately before the target prompt:
1. Pop `req = RELEASES.pop(release_id, None)`. If `None`, return.
2. Always schedule history cleanup in `finally:` for `req.gate_prompt_id` (via `PromptServer.instance.loop.call_soon_threadsafe(loop.call_later, 1.0, queue.delete_history_item, req.gate_prompt_id)` wrapped in `try/except Exception`) so internal gate runs do not clutter ComfyUI History.
3. If `get_resident() is None`: return immediately (already unloaded by an earlier job or user).
4. **Target presence / validation / cancellation check (race-safe)**:
   - `TARGET_APPEAR_GRACE_SECONDS = 1.5`, `TARGET_POLL_SECONDS = 0.02`.
   - `deadline = req.created_at + TARGET_APPEAR_GRACE_SECONDS`.
   - Helper `_target_status(comfy, target_prompt_id)`: checks `prompt_queue.get_current_queue_volatile()` for `waiting`/`running`; if absent, checks `history` (`done`).
   - Loop:
     - If target is `"waiting"` or `"running"` → confirmed present, break and proceed!
     - If target is `"done"` → already ran, return (skip unload).
     - If `time.monotonic() >= deadline` → target failed validation (HTTP 400) or was cancelled from the queue! Log debug and return (skip unload — keep local LLM hot!).
     - Call `model_management.throw_exception_if_processing_interrupted()`, `await asyncio.sleep(TARGET_POLL_SECONDS)`.
5. **Live VRAM fit re-evaluation**:
   - Call `should_unload, reason = vram_fit.should_unload_local_llm(None, estimate=req.estimate)` using **live** `effective_free_vram()` at execution time (reflecting any models freed or loaded by earlier jobs).
   - If `not should_unload`:
     - Log concise info (`[H3C VRAM] Keeping local AI loaded before %s: %s`) and return!
6. **Delegated safe unload**:
   - Call `await _perform_release(reason=reason, interruptible=True)`.

#### Shared Unload Helper: `release_if_needed(...)` & `_perform_release(...)` (`story_vram.py`)
```python
async def release_if_needed(
    prompt_dict=None,
    *,
    partial_execution_targets=None,
    force: bool = False,
    reason: str | None = None,
) -> bool:
```
Used directly by `story_backend.py` (`comfy_node` branch & local model switch) and `image_descriptions.py` (before `_run_local_textgen_vl()`):
1. `resident = get_resident()`. If `None`, return `False`.
2. If `not force`:
   - `should_unload, fit_reason = vram_fit.should_unload_local_llm(prompt_dict, partial_execution_targets=partial_execution_targets)`
   - If `not should_unload`: return `False`.
   - `reason = reason or fit_reason`
3. Return `await _perform_release(reason=reason or "forced release", interruptible=False)`.

`_perform_release(reason, interruptible)`:
1. Under `_STATE_LOCK`, re-check `resident = _RESIDENT`. If `None`, return `False`. Set `_RELEASING = True`.
2. In `try:`:
   - **Wait for any in-flight local HTTP AI call to finish** before unloading so we never kill an active Field Assist / Story stream mid-response:
     - While `not _AI_IDLE.is_set()`:
       - If `interruptible`: `model_management.throw_exception_if_processing_interrupted()`.
       - `await asyncio.sleep(TURN_POLL_SECONDS)`.
   - Re-read `resident = get_resident()` (in case it changed while waiting). If `None`, return `False`.
   - **Verify still loaded**: `loaded = await is_server_loaded(resident)`.
     - If `loaded is False`: `clear_resident(resident)`, log `[H3C VRAM] Local AI (%s) already unloaded; skipping.` and return `False`.
   - **Unload**: `sentence = await unload(resident.base_url, resident.model, resident.key)`.
   - `clear_resident(resident)` (always clear after unload attempt — including on `SILENT`, `REFUSED`, or `UNKNOWN` — so an unreachable or unsupported server never stalls every subsequent ComfyUI Run for 10 seconds; it will be re-tracked on the next successful AI call).
   - Log concise info/warning (`[H3C VRAM] %s (%s)`, `sentence`, `reason`).
   - Return `True`.
3. In `finally:`:
   - Under `_STATE_LOCK`, set `_RELEASING = False`.
   - Never raise network/unload exceptions out of `release_for_gate()` (log warning and let the user's ComfyUI job run).

---

### 5.5 `image_descriptions.py` Scope

Two focused updates in `h3_continuity/image_descriptions.py`:
1. **External `H3C_Story` local HTTP vision candidates** (`describe_continuity`, lines ~777–818):
   - Replace immediate per-candidate `await story_vram.unload(url, model, key)` with `story_vram.mark_resident(url, model, key)` when `local and reached and story_vram.on_this_pc(url)`.
   - Before trying a *different* local `(host, model)` candidate in the same loop, call `await story_vram.release_if_needed(force=True, reason="switching local vision model")`.
   - Result: consecutive vision descriptions reuse the warm model, and the subsequent `POST /prompt` still render releases it via `H3C_ReleaseLocalAI` if VRAM is needed.
2. **Local ComfyUI VL fallback** (`describe_continuity` + `_run_local_textgen_vl`, lines ~610–664 & ~819–831):
   - Before `await asyncio.to_thread(_run_local_textgen_vl, local_models[0], ...)`, call:
     ```python
     await story_vram.release_if_needed({
         "vl_clip": {"class_type": "CLIPLoader", "inputs": {"clip_name": local_models[0], "type": "minimax", "device": "default"}},
         "vl_gen": {"class_type": "TextGenerateV2", "inputs": {"clip": ["vl_clip", 0]}},
     })
     ```
   - Inside `_run_local_textgen_vl()`'s `finally:`, keep existing `unload_all_models()` + `soft_empty_cache()` (since it loads an uncached off-queue `CLIPLoader` instance immediately prior to a heavy still render) and call `comfy.model_management.cleanup_ephemeral_models()` if present so `TextGenerateV2`'s KV-cache `ModelState` is released cleanly outside ComfyUI's executor.

---

## 6. What's Left to the Builder

- Exact helper decomposition and logging phrasing within `vram_fit.py` and `story_vram.py` (keep concise, Ponytail-minimal, zero unused abstractions).
- Exact complete list of pure-CPU data loaders vs. custom GPU loader substrings in `vram_fit.py`, matching the conservative rule (any unrecognized `*Loader*` → `unknown=True`).
- Helper utilities in `test_smart_vram.py` for mocking `PromptServer`, `PromptQueue`, `folder_paths`, `comfy.model_management`, `comfy_aimdo`, and `aiohttp.ClientSession`.

---

## 7. Testing & Verification Strategy

### New Python Test Suite: `tests/python/test_smart_vram.py`
1. **`vram_fit.py` unit tests**:
   - `effective_free_vram()`: verifies `raw_free + aimdo_vbars + non_dynamic_loaded`, verifies dynamic (`is_dynamic() == True`) models are NOT double-counted with Aimdo VBARs, verifies clamping to `total_memory`, verifies CPU/MPS returns `None`, verifies graceful fallback when `comfy_aimdo` is absent (`ImportError`).
   - `estimate_prompt_vram()`:
     - Non-GPU prompts (`H3C_StoryTurn`, `H3C_ReleaseLocalAI`, pure `PreviewAny` + `PrimitiveString`) → `needs_gpu=False`.
     - Standard image workflow (`UNETLoader` + `CLIPLoader` + `VAELoader` + `LoraLoader` + `KSampler`) → exact `peak_stage_bytes = max(clip, unet + loras, vae)`, `is_video=False`, `unknown=False`.
     - `CLIPLoader(device="cpu")` contributes 0 bytes.
     - `DualCLIPLoader` sums both text encoder files; `weight_dtype="fp32"` applies 2× factor; `w4a8` applies 1.25× factor.
     - `H3C_PH3ImageStill` and `H3C_MiniMaxH3ImageStill` (with and without `prompt_upsampler`/`prompt_enhancer`, and linked `lora_stack` → `unknown=True`).
     - Video workflow (`H3C_Timeline`, `MiniMaxH3ImageToVideo`, `EmptyLatentVideo`) → `is_video=True` (`+6 GiB` margin).
     - Unknown/custom loaders (`UnetLoaderGGUF`, `NunchakuFluxDiTLoader`, unknown `MyCustomLoader`, linked filename input, missing file on disk) → `unknown=True` → conservative unload.
     - `partial_execution_targets` ignores unreachable loaders in other branches of the graph.
   - `should_unload_local_llm()`:
     - 24 GB GPU + small image model → `(False, "fit ...")`.
     - 24 GB GPU + 14 GB video model → `(True, "unload ...")`.
     - 96 GB GPU + 14 GB video model → `(False, "fit ...")`.
     - Tight boundary (`free == required` → `False`; `free == required - 1` → `True`).
     - Unknown loader even on 96 GB GPU → `(True, "unload (conservative: ...)")`.
2. **`ResidentLLM` & server probe tests (`story_vram.py`)**:
   - `mark_resident` / `get_resident` / `clear_resident` (including `expected` guard).
   - `is_server_loaded()` for Strata (`loaded: true/false`), Unsloth Studio (`active_model` present/null), LM Studio (`loaded_instances` match/empty), Ollama `/api/ps` (exact match, implicit `:latest` normalization, `size_vram == 0` CPU-only → `False`, absent → `False`), unknown server / timeout / 401 → `None`.
3. **`on_prompt_handler` & `H3C_ReleaseLocalAI` gate tests**:
   - Zero-cost fast path when `_RESIDENT is None` (no queue item added, `prompt_id` untouched).
   - Mints canonical lowercase UUID `prompt_id` when absent; preserves caller-supplied valid UUID; skips malformed UUID; never mutates `json_data["prompt"]` or `extra_data`.
   - Exact heap ordering (`gate_number < user_number`) for all 3 modes: normal back-of-queue (`N - 0.5 < N`), `front=True` (`-N - 0.5 < -N` and strictly above next front `-N - 1`), and explicit `"number": X` (`X - 1e-4 < X`).
   - Idle queue + fitting workflow skips queuing `H3C_ReleaseLocalAI`; busy queue + fitting workflow still queues gate for execution-time re-check.
   - `release_for_gate()`:
     - Target prompt present in queue + tight VRAM → awaits `unload()`, clears `_RESIDENT`, schedules history cleanup.
     - Target prompt present in queue + live VRAM fits → skips `unload()`, keeps `_RESIDENT`.
     - Target prompt failed validation (never enters queue within grace window) → skips `unload()`, keeps `_RESIDENT`.
     - Target prompt cancelled from queue before gate executes (`now >= deadline`) → instant skip, keeps `_RESIDENT`.
     - Server already unloaded (`is_server_loaded == False`) → clears `_RESIDENT`, skips `unload()`.
     - Active in-flight local AI call (`active_local_ai()`) → gate waits until AI call exits before unloading.
     - Unload error/timeout/unknown → logs warning, clears `_RESIDENT`, does NOT raise.
     - Second queued gate after first gate unloaded → instant no-op (`_RESIDENT is None`).
4. **`NativeQueue.submit()` & `image_descriptions.py` tests**:
   - `NativeQueue.validate()` does NOT queue `H3C_ReleaseLocalAI`; `NativeQueue.submit()` DOES queue it when resident + GPU workflow, and does nothing when `_RESIDENT is None`.
   - `describe_continuity()` marks local HTTP vision candidate resident instead of immediately unloading, and calls `release_if_needed()` before `_run_local_textgen_vl()`.

### Updated Existing Tests: `tests/python/test_story_backend.py`
- Update `test_http_backend_uses_story_vram_only_for_localhost`: verify call #1 runs `["take_turn", "complete", "end_turn"]` (NO `unload`), marks `_RESIDENT`; call #2 to same local `(host, model)` skips `take_turn` and runs `["complete"]` directly; call #3 to a *different* local model unloads the previous resident first; error before `reached=True` does NOT mark resident.
- Add test for `generate_text(..., backend="comfy_node")` calling `story_vram.release_if_needed(built_prompt)` before `story_inputs.resolve(...)`.

### Verification Commands (for Builder)
- Python test suite (including `test_smart_vram.py`, `test_story_backend.py`, `test_field_assist.py`, `test_story_writer.py`, `test_still_continuity.py`, `test_durable_renders.py`):
  `C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe -m unittest discover -s tests/python -p "test_*.py"`
- JS test suite (regression check):
  `node tests/run.mjs`
