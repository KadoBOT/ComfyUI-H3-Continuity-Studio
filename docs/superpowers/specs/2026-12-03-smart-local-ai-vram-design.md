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
- **Keep local HTTP LLMs hot** across consecutive AI calls (skipping both post-call unload and redundant `H3C_StoryTurn` evictions when the same model is already loaded and driver-level VRAM headroom is clear).
- **Release the local HTTP LLM right before an upcoming GPU ComfyUI job** (video, still, reference asset, wired `Generate Text`, VL continuity fallback, or any manual ComfyUI Run) **only when needed** to protect against VRAM spill — keeping the LLM hot when verified GPU headroom clearly accommodates the upcoming workflow.

---

## 2. Goals, Non-Goals & Anti-Goals

### Goals
- **Retain local HTTP LLMs after AI calls**: `story_backend._generate_via_http()` (and legacy `image_descriptions.describe_continuity()` external vision calls) mark the local `(host, model)` resident and keep it loaded instead of calling `story_vram.unload()` after every call.
- **Skip redundant `H3C_StoryTurn` cycles safely**: consecutive calls to an already-resident local `(host, model)` verify server loaded status and driver-level free VRAM, atomically claiming the fast path only when ComfyUI is idle and no release is in flight.
- **Universal pre-job VRAM gate**: cover *every* ComfyUI GPU job — Studio Timeline/Still/Reference runs and manual user Runs via `POST /prompt` (`on_prompt_handler`), External Timeline API renders via `NativeQueue.submit()`, wired `comfy_node` `Generate Text` runs via `Comfy.queue()`, and off-queue `_run_local_textgen_vl()` calls via `release_if_needed()`.
- **Conservative auto-fit VRAM check**: compute `effective_free_vram` (including ComfyUI's own reclaimable Aimdo VBARs and non-dynamic loaded models) against `peak_stage_bytes + minimum_inference_memory() + safety_margin` (`+4 GiB` image / `+6 GiB` video), unloading conservatively whenever VRAM is tight or the workflow uses unknown/custom loaders.
- **Zero cost when idle**: when no local HTTP LLM is tracked resident and no local AI call/turn is active, `on_prompt` and release helpers return immediately in microseconds with zero queue items, zero HTTP calls, and zero graph inspection.
- **Validation & cancellation safety**: if a submitted prompt fails ComfyUI validation (HTTP 400), is rejected by `timeline_api` admission, or is deleted from the queue before execution, the release gate skips unloading and keeps the local LLM hot.
- **Zero ComfyUI core monkey-patching**: use only ComfyUI's documented `PromptServer.instance.add_on_prompt_handler()`, standard `io.ComfyNode` registration, and `prompt_queue` APIs.

### Non-Goals
- Monkey-patching ComfyUI internals (`comfy.model_management.load_models_gpu`, `PromptExecutor.execute`, or `main.prompt_worker`).
- Adding new Studio Settings UI toggles (auto-fit handles tight and large GPUs transparently with zero user configuration).
- Changing ComfyUI native `Generate Text` (`TextGenerateV2` / `TextGenerate`) caching behavior — ComfyUI's smart memory + Aimdo Dynamic VRAM already keeps `CLIPLoader` weights warm across calls and auto-evicts them when another ComfyUI node needs VRAM.
- Scanning arbitrary localhost ports to discover local LLMs started entirely outside Studio (Studio manages local LLMs that Studio itself invoked).
- Backporting to `main` (`v1.7.3`).

### Anti-Goals
- Blocking ComfyUI's aiohttp event loop with synchronous HTTP calls inside `on_prompt`.
- Reading Aimdo VBARs or `current_loaded_models` from the aiohttp thread concurrently with `prompt_worker` executing a job.
- Mispredicting VRAM fit on Windows (e.g., counting PyTorch's caching allocator as external-process free VRAM) and silently causing WDDM Shared GPU Memory spill into system RAM.
- Breaking `H3C_StoryTurn` mutual exclusion when an unloaded local LLM genuinely needs ComfyUI to evict cached models or flush PyTorch's allocator before loading.
- Leaving stale `resident` state after the user manually unloads a model in LM Studio, Ollama, Unsloth Studio, or Strata (or after Ollama's `keep_alive` expires).
- Killing an in-flight local AI generation mid-stream, or missing a cold-start / model-switch AI call that is streaming when a GPU job is queued.
- Letting an unload failure (offline/refused/unknown local server) crash ComfyUI's worker thread or block the user's queued render.

---

## 3. Approaches Considered

| Approach | Summary | Tradeoffs | Verdict |
|---|---|---|---|
| **1. Universal `on_prompt` + execution-time `H3C_ReleaseLocalAI` gate** | Sync `on_prompt` handler (plus `NativeQueue.submit()` and `Comfy.queue()`, and direct `release_if_needed()` for off-queue `_run_local_textgen_vl` / model switching) enqueues a lightweight `H3C_ReleaseLocalAI` gate node immediately ahead of GPU prompts whenever a local LLM is resident or in flight. The gate runs on ComfyUI's `prompt_worker` thread right before the target job, verifies the target is still queued, waits for any in-flight AI call, re-checks live VRAM headroom on `prompt_worker`, and awaits `story_vram.unload()` only if needed. | Covers **all** ComfyUI runs (Studio + manual workflows + Timeline API + wired `comfy_node`); never blocks the aiohttp event loop; evaluates **live** VRAM on `prompt_worker` at execution time (no cross-thread Aimdo access); skips unload if validation fails or target is cancelled; zero ComfyUI core monkey-patching. | **Selected** |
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
2. **Symmetric consecutive-call optimization & driver-level VRAM check**: when the same local `(host, model)` is already resident and confirmed loaded by its server, consecutive AI calls skip `H3C_StoryTurn` only when true **driver-level free VRAM** (`torch.cuda.mem_get_info(dev)[0]` — excluding PyTorch's caching allocator `reserved - active` blocks that external processes cannot allocate) is **`>= 2 GiB`** (checked even when `comfy_has_loaded_models()` is `False`, so un-emptied PyTorch cache blocks trigger `H3C_StoryTurn` → `soft_empty_cache()`), and an atomic `_STATE_LOCK` claim (`try_enter_fast_local_ai`) confirms no release or ComfyUI job started during the `is_server_loaded` HTTP await.
3. **Cold-start & in-flight AI gate protection**: `enqueue_release_gate_if_needed` queues a gate whenever `get_resident() is not None or has_active_local_ai()` (`_ACTIVE_AI_CALLS > 0 or bool(TURNS)`), and `release_for_gate()` waits for `_AI_IDLE` *before* checking `get_resident() is None`. Both `_generate_via_http()` and `describe_continuity()` call `mark_resident()` *before* exiting `active_local_ai()`, closing the cold-start and model-switch blind spot.
4. **Universal coverage & `prompt_worker`-only Aimdo inspection**: `on_prompt_handler` covers all `POST /prompt` runs, `NativeQueue.submit()` covers External Timeline API renders, and `Comfy.queue()` covers wired `comfy_node` (`TextGenerateV2`) prompts by queuing `H3C_ReleaseLocalAI` immediately ahead of non-internal prompts — ensuring `comfy_aimdo` / `current_loaded_models` are inspected at execution time on `prompt_worker` rather than concurrently from aiohttp. `release_if_needed()` (still used on aiohttp for `force=True` model switches and off-queue `_run_local_textgen_vl`) skips Aimdo/CUDA reads and conservatively force-unloads if `comfy_client.busy()` is `True`.
5. **Pre-validation grace window & `routes.register()` hook ordering**: `register_prompt_hook(instance)` is registered **after** `project_routes.runtime(instance)` (`admission`) so API-rejected graphs never queue a gate. `release_for_gate()` uses `TARGET_APPEAR_GRACE_SECONDS = 3.0` (polled every `0.05s`, so valid prompts proceed in ≤50ms while slow `VALIDATE_INPUTS`/`IS_CHANGED` up to 3s are covered without adding fragile aiohttp middleware). *Accepted tradeoff*: if an invalid prompt fails validation with HTTP 400 on an idle queue while a local LLM is resident, the orphan `H3C_ReleaseLocalAI` gate waits up to 3.0s (interruptible) before skipping the unload without touching the LLM.
6. **Concurrent release serialization**: `_perform_release()` serializes concurrent callers across `prompt_worker` and the aiohttp loop via `_RELEASE_DONE: threading.Event | None` under `_STATE_LOCK`, preventing duplicate unload HTTP calls and preventing a second caller from proceeding while VRAM is still freeing.
7. **Legacy `describe_continuity` consistency**: external local HTTP vision candidates in `image_descriptions.describe_continuity()` enter `active_local_ai()` and adopt `mark_resident` retention semantics; `_run_local_textgen_vl()` retains its `finally:` cleanup (plus `cleanup_ephemeral_models()`) because it loads an uncached off-queue `CLIPLoader` instance, and calls `release_if_needed()` beforehand.
8. **History cleanliness**: `H3C_ReleaseLocalAI` is registered with `is_dev_only=True`, queued without `client_id`, and deletes its own ComfyUI History entry ~1 second after completion via `PromptServer.instance.loop.call_later`.

---

## 5. Exact Architecture & Contracts

### File Map

| Path | Action | Responsibility |
|---|---|---|
| `h3_continuity/vram_fit.py` | **Create** | GPU headroom telemetry (`effective_free_vram`, driver-level `raw_free_vram`, `comfy_has_loaded_models`), prompt graph VRAM estimator (`PromptVramEstimate`, `estimate_prompt_vram`), and conservative fit decision (`should_unload_local_llm`). |
| `h3_continuity/story_vram.py` | **Modify** | Thread-safe `ResidentLLM` tracker (`mark_resident`, `clear_resident`, `get_resident`), server status probes (`is_server_loaded` for Strata, Unsloth Studio, LM Studio, Ollama `/api/ps`), atomic fast-path claim & active AI barrier (`try_enter_fast_local_ai`, `enter_active_local_ai`, `exit_active_local_ai`, `has_active_local_ai`), `_RELEASE_DONE` serialized `_perform_release()`, `RELEASE` / `RELEASES` gate registry, `on_prompt_handler`, `register_prompt_hook`, `enqueue_release_gate_if_needed`, `Comfy.queue()` gate enqueue, `release_for_gate`, and `release_if_needed`. |
| `h3_continuity/story_node.py` | **Modify** | Add `H3C_ReleaseLocalAI(io.ComfyNode)` (`is_output_node=True`, `is_dev_only=True`) calling `await story_vram.release_for_gate(release_id)`. |
| `h3_continuity/extension.py` | **Modify** | Register `H3C_ReleaseLocalAI` in `H3ContinuityExtension.get_node_list()`. |
| `h3_continuity/routes.py` | **Modify** | Call `story_vram.register_prompt_hook(instance)` inside `register()` **after** `project_routes.runtime(instance)` (`admission`). |
| `h3_continuity/timeline_api/native_queue.py` | **Modify** | Call `story_vram.enqueue_release_gate_if_needed(...)` inside `NativeQueue.submit()` right before `prompt_queue.put(...)` (while `on_prompt_handler` skips during `_internal_validation`). |
| `h3_continuity/story_backend.py` | **Modify** | Symmetric retention, driver-level VRAM check, and atomic `try_enter_fast_local_ai()` fast path in `_generate_via_http()` (`comfy_node` pre-release is handled automatically by `Comfy.queue()`). |
| `h3_continuity/image_descriptions.py` | **Modify** | Wrap external local HTTP vision calls in `describe_continuity()` with `enter_active_local_ai()` / `mark_resident()` / `exit_active_local_ai()`; call `await story_vram.release_if_needed(...)` before `_run_local_textgen_vl()`; call `cleanup_ephemeral_models()` in `_run_local_textgen_vl()` `finally:`. |
| `tests/python/test_smart_vram.py` | **Create** | Unit tests for `vram_fit.py`, `ResidentLLM` tracking, server probes (incl. Ollama `/api/ps`), `on_prompt` ordering/hook-order/cold-start/UUID coordination, `Comfy.queue()` gate enqueue, `H3C_ReleaseLocalAI` validation/cancel/race/concurrent-release/error guards, `NativeQueue.submit()`, and `image_descriptions` paths. |
| `tests/python/test_story_backend.py` | **Modify** | Update `test_http_backend_uses_story_vram_only_for_localhost` for retention semantics + add tests for consecutive fast-path calls, driver-free `< 2 GiB` fallback, TOCTOU fast-path rejection fallback, and model switching. |

---

### 5.1 Resident Local LLM Tracker, Concurrency Primitives & Server Probes (`h3_continuity/story_vram.py`)

#### Data Structures & Threading Boundary
ComfyUI executes HTTP routes (`story_backend._generate_via_http`, `routes.py`) on the **aiohttp main-thread event loop**, while `H3C_StoryTurn.execute()` and `H3C_ReleaseLocalAI.execute()` run on **ComfyUI's separate `prompt_worker` thread** (with its own event loop). All shared state MUST use `threading` primitives — never a cross-loop `asyncio.Lock`.

```python
STATUS_SECONDS = 2.0
LLM_KVCACHE_HEADROOM_BYTES = 2 * 1024**3  # 2 GiB true driver-free VRAM required to skip H3C_StoryTurn
TARGET_APPEAR_GRACE_SECONDS = 3.0
TARGET_POLL_SECONDS = 0.05
RELEASE_WAIT_POLL_SECONDS = 0.05

@dataclass(frozen=True)
class ResidentLLM:
    base_url: str          # stripped base_url
    model: str             # requested model id / alias
    key: str | None        # bearer key (never logged)
    host: str              # story_keys.host_of(base_url).lower()
    marked_at: float       # time.monotonic()
```

Module-level state (all guarded by `_STATE_LOCK = threading.RLock()`):
- `_RESIDENT: ResidentLLM | None = None`
- `_ACTIVE_AI_CALLS: int = 0` — count of in-flight local HTTP `llm.complete(...)` calls
- `_AI_IDLE: threading.Event` — initially set; cleared while `_ACTIVE_AI_CALLS > 0`, re-set when `_ACTIVE_AI_CALLS` drops to `0`
- `_RELEASE_DONE: threading.Event | None = None` — non-`None` while `_perform_release()` is in progress; set and cleared in `_perform_release()`'s `finally:` so concurrent callers wait cleanly without duplicate unloads

Public tracker & concurrency API:
- `mark_resident(base_url: str, model: str, key: str | None = None) -> ResidentLLM`: constructs and stores `ResidentLLM` under `_STATE_LOCK`.
- `clear_resident(expected: ResidentLLM | None = None) -> None`: clears `_RESIDENT` under `_STATE_LOCK` (if `expected` is provided, clears only if `_RESIDENT == expected` to avoid clobbering a newly marked LLM).
- `get_resident() -> ResidentLLM | None`: returns current `_RESIDENT` under `_STATE_LOCK`.
- `is_releasing() -> bool`: returns `_RELEASE_DONE is not None` under `_STATE_LOCK`.
- `has_active_local_ai() -> bool`: returns `(_ACTIVE_AI_CALLS > 0 or bool(TURNS))` under `_STATE_LOCK` — used by `enqueue_release_gate_if_needed` so GPU prompts queued during a cold-start or model-switch AI call (whether waiting in `take_turn()` or streaming inside `llm.complete()`) ALWAYS get a release gate.
- `try_enter_fast_local_ai(expected_resident: ResidentLLM, comfy_client) -> bool`: acquires `_STATE_LOCK` and ONLY if `_RELEASE_DONE is None and _RESIDENT == expected_resident and not comfy_client.busy()`, atomically increments `_ACTIVE_AI_CALLS += 1`, clears `_AI_IDLE`, and returns `True`; otherwise returns `False` (caller falls back to `take_turn()`). Eliminates the TOCTOU window between `await is_server_loaded()` and entering `llm.complete()`.
- `enter_active_local_ai() -> None`: acquires `_STATE_LOCK`, increments `_ACTIVE_AI_CALLS += 1`, clears `_AI_IDLE`. Called synchronously right after `await take_turn(...)` returns (never *before* `take_turn()`, which would deadlock an earlier `H3C_ReleaseLocalAI` ahead of `H3C_StoryTurn`).
- `exit_active_local_ai() -> None`: acquires `_STATE_LOCK`, decrements `_ACTIVE_AI_CALLS = max(0, _ACTIVE_AI_CALLS - 1)`, and if `0`, sets `_AI_IDLE`. **Visibility invariant**: callers MUST call `mark_resident(...)` *before* calling `exit_active_local_ai()` so any waiter waking on `_AI_IDLE` immediately sees the updated `_RESIDENT`.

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

# 2. Try the consecutive-call fast path (skip H3C_StoryTurn) with driver-level VRAM check & atomic claim.
needs_turn = not already_has_turn
entered_active = False
if needs_turn and same_resident and not comfy_client.busy() and not story_vram.is_releasing():
    loaded = await story_vram.is_server_loaded(resident)
    if loaded is False:
        story_vram.clear_resident(resident)
        same_resident = False
    elif not comfy_client.busy():
        driver_free = vram_fit.raw_free_vram()
        comfy_loaded = vram_fit.comfy_has_loaded_models()
        # Check true driver-level free VRAM even when comfy_loaded is False so unfreed PyTorch
        # caching-allocator blocks (< 2 GiB driver free) fall back to take_turn() -> soft_empty_cache().
        driver_ok = (driver_free >= story_vram.LLM_KVCACHE_HEADROOM_BYTES) if driver_free is not None else (not comfy_loaded)
        server_ok = (loaded is True) or (loaded is None and not comfy_loaded)
        if driver_ok and server_ok and story_vram.try_enter_fast_local_ai(resident, comfy_client):
            needs_turn = False
            entered_active = True

# 3. Take H3C_StoryTurn when fast path wasn't claimed (cold start, model switch, busy queue, tight driver VRAM,
#    unloaded server, or release started during is_server_loaded await).
if needs_turn:
    await story_vram.take_turn(comfy_client, turn_id, report)

# Enter active_local_ai synchronously (zero await after take_turn) if not already claimed by fast path.
if not entered_active:
    story_vram.enter_active_local_ai()

# 4. Run llm.complete(...); mark_resident MUST happen BEFORE exit_active_local_ai() and end_turn().
reached = False
try:
    ... # existing retry loop setting reached = True / prev_reached or bool(error.reached)
    return llm.scrub(reply, key)
finally:
    if reached:
        story_vram.mark_resident(base_url, model, key)
    story_vram.exit_active_local_ai()
    if needs_turn:
        story_vram.end_turn(comfy_client, turn_id)
```

Key invariants of this flow:
- **Never calls `story_vram.unload(...)` after `llm.complete(...)`**: the model stays hot for subsequent Field Assist / Story / Refine / Still-Prompt / Description calls.
- **No TOCTOU breach**: `try_enter_fast_local_ai(resident, comfy_client)` re-checks `_RELEASE_DONE is None`, `_RESIDENT == resident`, and `not comfy_client.busy()` atomically under `_STATE_LOCK` *after* `await is_server_loaded()` returns. If a `POST /prompt` arrived during the HTTP probe, `try_enter_fast_local_ai()` returns `False` and `_generate_via_http()` cleanly falls back to `take_turn()`.
- **No cold-start / model-switch blind spot**: during `take_turn()` (`bool(TURNS)` is `True`) and during `llm.complete()` (`_ACTIVE_AI_CALLS > 0`), `has_active_local_ai()` is `True`, so any concurrently queued GPU prompt gets an `H3C_ReleaseLocalAI` gate. Because `mark_resident()` runs *before* `exit_active_local_ai()` and `end_turn()`, the gate wakes up with `_RESIDENT` already published.
- **No deadlock**: `enter_active_local_ai()` is NEVER called before `await take_turn(...)`, so an earlier `H3C_ReleaseLocalAI` ahead of `H3C_StoryTurn` never waits on a queued `take_turn()`.
- **Error before `reached=True`** (connection refused, DNS error, bad URL): `mark_resident` is NOT called, so `_RESIDENT` stays `None`.
- **Error or `asyncio.CancelledError` after `reached=True`**: the local server received the request and may have loaded the model into VRAM, so `mark_resident` IS called — keeping future ComfyUI jobs protected while allowing an immediate user retry to stay fast.
- **`comfy_node` path**: `story_backend.generate_text()` (`backend == "comfy_node"`) requires **no** aiohttp-thread `release_if_needed()` call — `story_inputs.resolve()` queues through `Comfy.queue()`, which automatically enqueues `H3C_ReleaseLocalAI` ahead of the `TextGenerateV2` prompt so VRAM is inspected and freed on `prompt_worker` at execution time (Section 5.4).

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
   - Returns `(effective_free_bytes, total_bytes)` representing how much VRAM **ComfyUI itself** can use without evicting external processes, or `None` when ComfyUI is in CPU/MPS mode or GPU telemetry is unavailable.
   - **Threading rule**: only called on `prompt_worker` (inside `H3C_ReleaseLocalAI`) or when `Comfy.busy()` is `False` (worker idle), so `comfy_aimdo` and `current_loaded_models` are never accessed concurrently with model loading.
   - Exact computation (aligned with `comfy/model_management.py:1927-1967` & `comfy/model_patcher.py:422-430`):
     - `total = int(model_management.get_total_memory(dev))` (return `None` if `<= 0`).
     - `comfy_free = int(model_management.get_free_memory(dev))` (`mem_free_cuda + (torch_reserved - torch_active)` — PyTorch's caching allocator *is* reusable by ComfyUI in-process).
     - `reclaimable = _comfy_reclaimable_bytes(dev)`:
       1. Aimdo Dynamic VRAM VBARs (guarded with `try/except Exception`): if `comfy.memory_management.aimdo_enabled`, add `comfy_aimdo.model_vbar.vbars_analyze(dev.index if dev.type == "cuda" else None)`.
       2. Non-dynamic loaded ComfyUI models: iterate `list(model_management.current_loaded_models)`; for each live model on `dev` where `not (callable(getattr(patcher, "is_dynamic", None)) and patcher.is_dynamic())`, add `max(0, int(lm.model_loaded_memory()))`. (Skipping `is_dynamic()` models prevents double-counting weights already counted in Aimdo VBARs.)
     - Return `(min(total, max(0, comfy_free + reclaimable)), total)`.

2. **`raw_free_vram(dev=None) -> int | None`**:
   - Returns **true driver-level free VRAM** allocatable by an **external process** (Ollama / LM Studio / Strata / Unsloth Studio) — **NOT** `model_management.get_free_memory(dev)`, because PyTorch's caching allocator blocks (`mem_reserved - mem_active`) are invisible to external processes until `soft_empty_cache()` runs.
   - Exact computation:
     - If `model_management.cpu_mode()` or `model_management.mps_mode()`: return `None`.
     - `dev = dev or model_management.get_torch_device()`. If `getattr(dev, "type", None) in (None, "cpu", "mps")`: return `None`.
     - CUDA (`dev.type == "cuda"`): `int(torch.cuda.mem_get_info(dev)[0])`.
     - Ascend NPU (`model_management.is_ascend_npu()`): `int(torch.npu.mem_get_info(dev)[0])`.
     - MLU (`model_management.is_mlu()`): `int(torch.mlu.mem_get_info(dev)[0])`.
     - Intel XPU (`model_management.is_intel_xpu()`): `max(0, int(torch.xpu.get_device_properties(dev).total_memory - torch.xpu.memory_stats(dev)["reserved_bytes.all.current"]))`.
     - On any `ImportError` / `RuntimeError` / `AttributeError`: return `None`.

3. **`comfy_has_loaded_models(dev=None) -> bool`**:
   - Returns `True` if `_comfy_reclaimable_bytes(dev) > 0` or any live entry in `model_management.current_loaded_models` on `dev` has `model_loaded_memory() > 0`. Returns `False` on CPU/MPS or import failure. Only called when `prompt_worker` is idle or on `prompt_worker`.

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

### 5.4 Pre-Job Execution Gate (`H3C_ReleaseLocalAI`, `on_prompt`, `Comfy.queue`, `NativeQueue.submit`)

#### Exact ComfyUI `server.py` Coordination
Verified against ComfyUI `server.py:1164-1235` and `execution.py:1335-1495`:

1. `post_prompt` runs `json_data = self.trigger_on_prompt(json_data)` synchronously on the aiohttp loop, then **with zero `await` points in between** computes `number` and increments `self.number` (`server.py:1168-1178`), then reads/validates `json_data.get("prompt_id")` (minting `str(uuid.uuid4())` if `None`, `server.py:1182-1196`), then awaits `execution.validate_prompt(...)`, and finally calls `self.prompt_queue.put((number, prompt_id, prompt, extra_data, outputs_to_execute, sensitive))` (`server.py:1230`).
2. `PromptQueue` uses a min-heap (`heapq.heappush`) keyed primarily by `item[0]` (`number`, which ComfyUI itself accepts as `int | float` — see `server.py:1171`).

#### Shared Gate Enqueue Helper: `enqueue_release_gate_if_needed(...)` (`story_vram.py`)
```python
def enqueue_release_gate_if_needed(
    server,
    target_prompt_id: str,
    prompt: dict,
    *,
    outputs_to_execute=None,
    gate_number: float | None = None,
    assigned_number: int | float | None = None,
) -> str | None:
```
Exact steps:
1. **Zero-cost idle fast path**: if `get_resident() is None and not has_active_local_ai()`, return `None` immediately (zero graph inspection, zero queue touches).
2. **Guard inputs**:
   - If `not isinstance(prompt, dict)` or `not prompt`: return `None`.
   - Confirm `RELEASE in nodes.NODE_CLASS_MAPPINGS`; if not registered (e.g., headless test), return `None`.
3. **Graph pre-filter**:
   - Compute `estimate = vram_fit.estimate_prompt_vram(prompt, partial_execution_targets=outputs_to_execute)`.
   - If `not estimate.needs_gpu`: return `None` (skips `H3C_StoryTurn`, `H3C_ReleaseLocalAI`, and pure CPU utility graphs).
4. **Idle + verified-fit shortcut (only when `prompt_worker` is asleep AND no local AI call is active)**:
   - `running, waiting = server.prompt_queue.get_current_queue_volatile()`.
   - If `not running and not waiting and not has_active_local_ai()`:
     - Safe to evaluate `should_unload, _ = vram_fit.should_unload_local_llm(prompt, estimate=estimate)` because `prompt_worker` is idle and no local LLM load is in flight.
     - If `not should_unload`: return `None` (skip queuing `H3C_ReleaseLocalAI` completely!).
   - Otherwise (queue busy OR local AI call active): do **NOT** touch Aimdo/CUDA on the aiohttp thread; always enqueue the gate so `prompt_worker` evaluates live VRAM at execution time!
5. **Compute `gate_number`**:
   - If `gate_number is None`: `gate_number = float(assigned_number if assigned_number is not None else server.number) - 0.5`.
6. **Enqueue `H3C_ReleaseLocalAI` synchronously**:
   - Prune any stale `RELEASES` entries older than `3600s` under `_STATE_LOCK`.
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
   - Return `gate_prompt_id`.

#### Three Entry Points Using `enqueue_release_gate_if_needed`

1. **`on_prompt_handler(json_data)` (`story_vram.py`, registered in `routes.register()` AFTER `project_routes.runtime(instance)`)**:
   - **Registration ordering**: in `h3_continuity/routes.py:register()`, call `story_vram.register_prompt_hook(instance)` **after** `project_routes.runtime(instance)` (which registers `timeline_api.native_queue.admission`). If `admission()` rejects a raw `/prompt` by setting `rejected["prompt"] = {}`, `on_prompt_handler` sees an empty prompt and never queues a gate!
   - Guarded by `getattr(instance, "_h3c_local_vram_hook", False)`.
   - Fast-exit if `get_resident() is None and not has_active_local_ai()`.
   - Skip if `timeline_api.native_queue._internal_validation.get()` is `True` (handled at actual submission in `NativeQueue.submit()`).
   - Guard `prompt = json_data.get("prompt")` (must be non-empty `dict`).
   - Resolve `target_prompt_id`:
     - If `json_data.get("prompt_id") is None`: mint `target_prompt_id = str(uuid.uuid4())` and assign `json_data["prompt_id"] = target_prompt_id` (canonical lowercase hyphenated UUID — passes `server.py:validate_job_id` identically to `server.py:1185`).
     - Else verify `str(uuid.UUID(client_prompt_id)) == client_prompt_id`; if malformed, return `json_data` unchanged so ComfyUI returns HTTP 400 `invalid_prompt_id`.
   - **Never mutate `json_data["prompt"]` or `json_data["extra_data"]`.**
   - Exact `gate_number` (without mutating `server.number`!):
     - `"number" in json_data`: try `gate_number = float(json_data["number"]) - 1e-4`; on `(TypeError, ValueError)` return `json_data`.
     - `bool(json_data.get("front"))`: `gate_number = -float(server.number) - 0.5` (`-N - 0.5 < -N`, strictly after any later front prompt at `-(N+1)`).
     - Default (back of queue): `gate_number = float(server.number) - 0.5` (`N - 1 < N - 0.5 < N`).
   - Call `enqueue_release_gate_if_needed(server, target_prompt_id, prompt, outputs_to_execute=json_data.get("partial_execution_targets"), gate_number=gate_number)`.
   - Return `json_data`.

2. **`Comfy.queue(self, prompt, outputs=None, front=False)` (`story_vram.py`)**:
   - Covers `story_backend.py` `comfy_node` (`TextGenerateV2` / `TextGenerate`) and `story_inputs.resolve(...)` (which bypass `POST /prompt`).
   - Right after `valid = await execution.validate_prompt(...)` succeeds and `number` is assigned (`number = -server.number if front else server.number; server.number += 1`), synchronously call:
     ```python
     enqueue_release_gate_if_needed(
         server,
         prompt_id,
         prompt,
         outputs_to_execute=valid[2],
         assigned_number=number,
     )
     ```
     immediately before `server.prompt_queue.put((number, prompt_id, ...))`.
   - `H3C_StoryTurn` and `H3C_ReleaseLocalAI` have `estimate.needs_gpu == False`, so `take_turn()` never enqueues a release gate for itself.
   - Because `number = -server.number` when `front=True`, `gate_number = float(number) - 0.5` (`-N - 0.5 < -N`) runs strictly immediately before the `TextGenerateV2` prompt on `prompt_worker`!

3. **`NativeQueue.submit(self, validated)` (`h3_continuity/timeline_api/native_queue.py`)**:
   - Right after `number = self.instance.number; self.instance.number += 1`, synchronously call:
     ```python
     story_vram.enqueue_release_gate_if_needed(
         self.instance,
         validated["prompt_id"],
         validated["graph"],
         outputs_to_execute=validated.get("outputs_to_execute"),
         assigned_number=number,
     )
     ```
     immediately before `self.instance.prompt_queue.put(...)`.
   - Validation-only or failed `NativeQueue.validate()` calls never enqueue a gate, and `NativeQueue` graph-digest immutability checks remain completely untouched.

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
Runs on ComfyUI's `prompt_worker` thread immediately before the target prompt:
1. Pop `req = RELEASES.pop(release_id, None)` under `_STATE_LOCK`. If `None`, return.
2. Always schedule history cleanup in `finally:` for `req.gate_prompt_id` (via `PromptServer.instance.loop.call_soon_threadsafe(loop.call_later, 1.0, queue.delete_history_item, req.gate_prompt_id)` wrapped in `try/except Exception`) so internal gate runs do not clutter ComfyUI History.
3. **Target presence / validation / cancellation check (race-safe)**:
   - `deadline = req.created_at + TARGET_APPEAR_GRACE_SECONDS` (`3.0s` from `on_prompt` creation time, polled every `TARGET_POLL_SECONDS = 0.05s`).
   - Check `prompt_queue.get_current_queue_volatile()` for `req.target_prompt_id` in `waiting`/`running`, and `history` for `done`:
     - `"waiting"` or `"running"` → confirmed present, break and proceed!
     - `"done"` → already ran, return (skip unload).
     - `time.monotonic() >= deadline` → target failed validation (HTTP 400) or was cancelled from the queue! Log debug and return (skip unload — keep local LLM hot!).
     - Otherwise: call `model_management.throw_exception_if_processing_interrupted()`, `await asyncio.sleep(TARGET_POLL_SECONDS)`.
4. **Wait for any active local AI call to finish BEFORE checking `get_resident() is None`** (fixes cold-start & model-switch blind spot!):
   - While `not _AI_IDLE.is_set()`:
     - Call `model_management.throw_exception_if_processing_interrupted()`.
     - `await asyncio.sleep(TURN_POLL_SECONDS)`.
   - Note: because `H3C_ReleaseLocalAI` is currently running on `prompt_worker`, `Comfy.busy()` is `True`, so no new fast-path local AI call can enter via `try_enter_fast_local_ai()`. And because AI callers call `mark_resident()` *before* `exit_active_local_ai()`, `_RESIDENT` is guaranteed visible as soon as `_AI_IDLE.is_set()` is `True`.
5. **Check resident**: if `get_resident() is None`: return immediately (already unloaded by an earlier job/user, or cold-start call failed before `reached=True`).
6. **Live VRAM fit re-evaluation (on `prompt_worker`)**:
   - Call `should_unload, reason = vram_fit.should_unload_local_llm(None, estimate=req.estimate)` using **live** `effective_free_vram()`.
   - If `not should_unload`:
     - Log concise info (`[H3C VRAM] Keeping local AI loaded before %s: %s`) and return!
7. **Delegated serialized unload**:
   - Call `await _perform_release(reason=reason, interruptible=True)`.

#### Shared Serialized Unload Helper: `release_if_needed(...)` & `_perform_release(...)` (`story_vram.py`)
```python
async def release_if_needed(
    prompt_dict=None,
    *,
    partial_execution_targets=None,
    force: bool = False,
    reason: str | None = None,
    comfy=None,
) -> bool:
```
Used directly on the aiohttp thread ONLY for:
- `story_backend._generate_via_http()` switching to a different local model (`force=True`)
- `image_descriptions.describe_continuity()` switching local vision models (`force=True`) and before off-queue `_run_local_textgen_vl()` (`force=False`)

Steps of `release_if_needed`:
1. If `get_resident() is None` and not `is_releasing()`: return `False`.
2. If `not force`:
   - **Thread-safety guard (#48.6)**: check `comfy_busy` (`(comfy or Comfy()).busy()`, safe `try/except`).
   - If `comfy_busy` is `True`: do **NOT** call `vram_fit.effective_free_vram()` from the aiohttp thread concurrently with `prompt_worker` — conservatively set `should_unload = True`, `fit_reason = "unload (ComfyUI busy)"`.
   - Else: `should_unload, fit_reason = vram_fit.should_unload_local_llm(prompt_dict, partial_execution_targets=partial_execution_targets)`.
   - If `not should_unload`: return `False`.
   - `reason = reason or fit_reason`.
3. Return `await _perform_release(reason=reason or "forced release", interruptible=False)`.

Steps of `_perform_release(reason, interruptible)` (serialized via `_RELEASE_DONE: threading.Event | None`):
1. **Cross-thread serialization loop**:
   - Acquire `_STATE_LOCK`:
     - If `_RELEASE_DONE is None`:
       - If `_RESIDENT is None`: return `False`.
       - Create `done = threading.Event()`, assign `_RELEASE_DONE = done`, and break to execute the unload.
     - Else capture `in_flight = _RELEASE_DONE`.
   - Outside `_STATE_LOCK`, wait for `in_flight.is_set()` in a poll loop (`RELEASE_WAIT_POLL_SECONDS = 0.05s`, calling `model_management.throw_exception_if_processing_interrupted()` when `interruptible=True`), then re-loop (so if a new resident appeared after `in_flight` finished, we handle it; if `_RESIDENT` is now `None`, we return `False` without duplicate HTTP calls and without returning prematurely while VRAM is still freeing).
2. Inside `try:`:
   - Wait for `_AI_IDLE.is_set()` (polling every `TURN_POLL_SECONDS`, checking `throw_exception_if_processing_interrupted()` when `interruptible=True`).
   - Re-read `resident = get_resident()`. If `None`, return `False`.
   - Verify still loaded: `loaded = await is_server_loaded(resident)`.
     - If `loaded is False`: `clear_resident(resident)`, log `[H3C VRAM] Local AI (%s) already unloaded; skipping.`, return `False`.
   - Unload: `sentence = await unload(resident.base_url, resident.model, resident.key)`.
   - `clear_resident(resident)` (always clear after unload attempt — including on `SILENT`, `REFUSED`, or `UNKNOWN` — so an unreachable or unsupported server never stalls every subsequent ComfyUI Run for 10 seconds; it will be re-tracked on the next successful AI call).
   - Log concise info/warning (`[H3C VRAM] %s (%s)`, `sentence`, `reason`).
   - Return `True`.
3. Inside `finally:`:
   - Acquire `_STATE_LOCK`: if `_RELEASE_DONE is done`: `_RELEASE_DONE = None`; call `done.set()`.
   - Never raise network/unload exceptions out of `release_for_gate()` (catch and log warning so the user's queued ComfyUI job still runs; let `InterruptProcessingException` propagate so user interrupts cancel cleanly).

---

### 5.5 `image_descriptions.py` Scope

Two focused updates in `h3_continuity/image_descriptions.py`:
1. **External `H3C_Story` local HTTP vision candidates** (`describe_continuity`, lines ~777–818):
   - Wrap each local HTTP candidate call with `story_vram.enter_active_local_ai()` before `llm.complete(...)` and in `finally:` call `story_vram.mark_resident(url, model, key)` (when `local and reached and story_vram.on_this_pc(url)`) **before** `story_vram.exit_active_local_ai()` — replacing the immediate `await story_vram.unload(url, model, key)`.
   - Before trying a *different* local `(host, model)` candidate in the same loop (or when `_RESIDENT` already holds a different model), call `await story_vram.release_if_needed(force=True, reason="switching local vision model")`.
   - Result: consecutive vision descriptions reuse the warm model, cold-start vision calls are protected by `has_active_local_ai()`, and the subsequent `POST /prompt` still render releases it via `H3C_ReleaseLocalAI` if VRAM is needed.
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
- Helper utilities in `test_smart_vram.py` for mocking `PromptServer`, `PromptQueue`, `folder_paths`, `comfy.model_management`, `comfy_aimdo`, `torch.cuda.mem_get_info`, and `aiohttp.ClientSession`.

---

## 7. Testing & Verification Strategy

### New Python Test Suite: `tests/python/test_smart_vram.py`
1. **`vram_fit.py` unit tests**:
   - `effective_free_vram()`: verifies `comfy_free + aimdo_vbars + non_dynamic_loaded`, verifies dynamic (`is_dynamic() == True`) models are NOT double-counted with Aimdo VBARs, verifies clamping to `total_memory`, verifies CPU/MPS returns `None`, verifies graceful fallback when `comfy_aimdo` is absent (`ImportError`).
   - `raw_free_vram()`: verifies true driver-level free VRAM (`torch.cuda.mem_get_info(dev)[0]`) — explicitly verifying it does **NOT** include PyTorch caching-allocator `reserved - active` blocks; verifies CPU/MPS/unavailable returns `None`.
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
2. **`ResidentLLM`, concurrency primitives & server probe tests (`story_vram.py`)**:
   - `mark_resident` / `get_resident` / `clear_resident` (including `expected` guard).
   - `try_enter_fast_local_ai()`: succeeds atomically when `_RELEASE_DONE is None`, `_RESIDENT == expected`, and `not comfy.busy()`; returns `False` if `_RELEASE_DONE` is set, `_RESIDENT` changed/cleared, or `comfy.busy()` is `True`.
   - `is_server_loaded()` for Strata (`loaded: true/false`), Unsloth Studio (`active_model` present/null), LM Studio (`loaded_instances` match/empty), Ollama `/api/ps` (exact match, implicit `:latest` normalization, `size_vram == 0` CPU-only → `False`, absent → `False`), unknown server / timeout / 401 → `None`.
3. **`on_prompt_handler`, `Comfy.queue()`, `H3C_ReleaseLocalAI` gate & concurrency tests**:
   - Zero-cost fast path when `_RESIDENT is None` and `not has_active_local_ai()` (no queue item added, `prompt_id` untouched).
   - **Cold-start & model-switch blind spot**: when `_RESIDENT is None` but `_ACTIVE_AI_CALLS > 0` (or `TURNS` non-empty), `on_prompt_handler` DOES queue `H3C_ReleaseLocalAI`, and `release_for_gate()` waits for `_AI_IDLE` *before* checking `get_resident() is None`, then unloads the newly marked resident!
   - **Hook registration order in `routes.register()`**: `register_prompt_hook` runs *after* `timeline_api.native_queue.admission`, so an admission-rejected graph (`prompt == {}`) queues zero gates.
   - Mints canonical lowercase UUID `prompt_id` when absent; preserves caller-supplied valid UUID; skips malformed UUID; never mutates `json_data["prompt"]` or `extra_data`.
   - Exact heap ordering (`gate_number < user_number`) for all 3 modes: normal back-of-queue (`N - 0.5 < N`), `front=True` (`-N - 0.5 < -N` and strictly above next front `-N - 1`), and explicit `"number": X` (`X - 1e-4 < X`).
   - Idle queue + no active AI + fitting workflow skips queuing `H3C_ReleaseLocalAI`; busy queue OR active AI always queues gate without reading Aimdo/CUDA on aiohttp.
   - **`Comfy.queue()` gate enqueue**: queuing a `TextGenerateV2` prompt (with `front=True`) while a local LLM is resident enqueues `H3C_ReleaseLocalAI` at `assigned_number - 0.5`; queuing `H3C_StoryTurn` does NOT enqueue a gate.
   - **`release_for_gate()`**:
     - Target prompt present in queue + tight VRAM → awaits `unload()`, clears `_RESIDENT`, schedules history cleanup.
     - Target prompt present in queue + live VRAM fits → skips `unload()`, keeps `_RESIDENT`.
     - Target prompt failed validation (never enters queue within `TARGET_APPEAR_GRACE_SECONDS = 3.0s` — tested with patched grace constant) → skips `unload()`, keeps `_RESIDENT`.
     - Target prompt cancelled from queue before gate executes (`now >= deadline`) → instant skip, keeps `_RESIDENT`.
     - Server already unloaded (`is_server_loaded == False`) → clears `_RESIDENT`, skips `unload()`.
     - Active in-flight local AI call → gate waits until AI call exits before checking resident & unloading.
     - Unload error/timeout/unknown → logs warning, clears `_RESIDENT`, does NOT raise.
     - Second queued gate after first gate unloaded → instant no-op (`_RESIDENT is None`).
   - **Concurrent `_perform_release()` serialization**: two concurrent callers (simulating `prompt_worker` + aiohttp) execute only ONE `unload()` HTTP call, and the second caller does not return until the first finishes freeing VRAM (and never deadlocks if the first raises/interrupts).
   - **`release_if_needed()` busy guard**: when `comfy.busy()` is `True` and `force=False`, skips `vram_fit.effective_free_vram()` and conservatively unloads.
4. **`NativeQueue.submit()` & `image_descriptions.py` tests**:
   - `NativeQueue.validate()` does NOT queue `H3C_ReleaseLocalAI`; `NativeQueue.submit()` DOES queue it at `number - 0.5` when resident/active + GPU workflow, and does nothing when idle/unloaded.
   - `describe_continuity()` wraps local HTTP vision calls with `enter_active_local_ai()` / `mark_resident()` / `exit_active_local_ai()` instead of immediately unloading, and calls `release_if_needed()` before `_run_local_textgen_vl()`.

### Updated Existing Tests: `tests/python/test_story_backend.py`
- Update `test_http_backend_uses_story_vram_only_for_localhost`: verify call #1 runs `["take_turn", "complete", "end_turn"]` (NO `unload`), marks `_RESIDENT`; call #2 to same local `(host, model)` with `raw_free_vram >= 2 GiB` skips `take_turn` and runs `["complete"]` directly; call with `raw_free_vram < 2 GiB` (even when `comfy_has_loaded_models() == False`, simulating unfreed PyTorch cache) falls back to `take_turn()`; call where `try_enter_fast_local_ai()` returns `False` (TOCTOU race) falls back to `take_turn()`; call #3 to a *different* local model unloads the previous resident first; error before `reached=True` does NOT mark resident.

### Verification Commands (for Builder)
- Python test suite (including `test_smart_vram.py`, `test_story_backend.py`, `test_field_assist.py`, `test_story_writer.py`, `test_still_continuity.py`, `test_durable_renders.py`):
  `C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe -m unittest discover -s tests/python -p "test_*.py"`
- JS test suite (regression check):
  `node tests/run.mjs`
