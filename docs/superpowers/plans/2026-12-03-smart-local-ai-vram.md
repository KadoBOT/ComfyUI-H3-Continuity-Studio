# Smart Local AI VRAM Retention & Auto-Fit Unload Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Keep local OpenAI-compatible HTTP LLMs resident across consecutive Studio AI calls and automatically release them right before ComfyUI GPU jobs only when live VRAM headroom requires it.

**Architecture:** `h3_continuity/vram_fit.py` measures true driver-level free VRAM, ComfyUI reclaimable VRAM (Aimdo VBARs + non-dynamic models), and prompt-graph peak weight stages against conservative safety margins. `h3_continuity/story_vram.py` tracks the active resident local LLM with `threading` primitives, probes server loaded status (Unsloth Studio, Strata, LM Studio, Ollama `/api/ps`), and schedules a lightweight `H3C_ReleaseLocalAI` pre-job gate ahead of GPU prompts via `on_prompt`, `Comfy.queue()`, and `NativeQueue.submit()` so Aimdo/CUDA headroom is evaluated at execution time on `prompt_worker`. `story_backend.py` and `image_descriptions.py` keep local HTTP models resident with atomic fast-path entry and serialized model-switch / off-queue VL release.

**Tech Stack:** Python 3.12 (ComfyUI embedded Python), `aiohttp`, `asyncio`, `threading`, `unittest`, ComfyUI V3 `comfy_api.latest.io.ComfyNode`, `PromptServer.add_on_prompt_handler`.

**Spec:** `docs/superpowers/specs/2026-12-03-smart-local-ai-vram-design.md`

## Global Constraints

- **No ComfyUI core monkey-patching:** Use only `PromptServer.instance.add_on_prompt_handler()`, standard `io.ComfyNode` registration in `h3_continuity/extension.py`, and `prompt_queue` APIs.
- **No new Studio Settings UI toggles and no JS/web edits:** Auto-fit operates transparently with zero user configuration (`node tools/module_versions.mjs --check` stays 0 drift).
- **Threading boundary:** aiohttp routes run on the main-thread event loop while `H3C_StoryTurn` and `H3C_ReleaseLocalAI` run on ComfyUI's `prompt_worker` thread. All shared state in `story_vram.py` MUST use `threading.RLock` / `threading.Event` — never a cross-loop `asyncio.Lock`.
- **Never touch Aimdo VBARs or `current_loaded_models` from aiohttp while `prompt_worker` is busy:** Only evaluate `effective_free_vram()` / `comfy_has_loaded_models()` on `prompt_worker` or when `prompt_queue` is idle (`not running and not waiting`).
- **Exact pinned constants:** `GIB = 1024 ** 3`, `IMAGE_SAFETY_MARGIN_BYTES = 4 * GIB`, `VIDEO_SAFETY_MARGIN_BYTES = 6 * GIB`, `LLM_KVCACHE_HEADROOM_BYTES = 2 * GIB`, `STATUS_SECONDS = 2.0`, `TARGET_APPEAR_GRACE_SECONDS = 3.0`, `TARGET_POLL_SECONDS = 0.05`, `RELEASE_WAIT_POLL_SECONDS = 0.05`, `RELEASE = "H3C_ReleaseLocalAI"`.
- **Zero cost when idle:** When `_RESIDENT is None` and `not has_active_local_ai()`, `on_prompt_handler` and `enqueue_release_gate_if_needed` return immediately without graph inspection, HTTP calls, or queue mutations.
- **Never block ComfyUI's worker or leak keys:** Release/unload network errors log a warning, clear `_RESIDENT`, and never raise (only `InterruptProcessingException` propagates). Never log `ResidentLLM.key`; always pass unload sentences through `llm.scrub(..., key)`.
- **Test runner (Windows portable ComfyUI Python):** Set `COMFY_ROOT=C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI` and invoke `C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe -m unittest discover -s tests/python -t . -p "<file>" -v` (or `node tests/run.mjs` for full suite).

## Review Focus

1. **Cyclic or malformed links & empty `prompt_enhancer="auto"` in `estimate_prompt_vram()`:** A self-referential link (`["1", 0]`), non-string node ID (`[1, 0]`), dangling link (`["missing", 0]`), or `H3C_MiniMaxH3ImageStill` with `prompt_enhancer="auto"` when `enhancers()` returns `[]` must never cause `RecursionError`, `TypeError`, or a false `unknown=True`. *(Pinned in Task 1: `test_estimate_handles_cyclic_and_malformed_links_and_empty_auto_enhancer`)*
2. **Caller with `already_has_turn=True` on localhost in `story_backend._generate_via_http()`:** A caller that already holds an `H3C_StoryTurn` must skip taking/ending a nested turn, yet MUST still unload a conflicting resident local model, enter/exit `active_local_ai()`, and call `mark_resident()` on `reached=True` so the loaded LLM is never left untracked. *(Pinned in Task 3: `test_http_backend_already_has_turn_still_marks_resident_without_nested_turn`)*
3. **`InterruptProcessingException` during `_perform_release()` / `release_for_gate()`:** If the user interrupts ComfyUI while a gate waits on `_AI_IDLE` or runs `_perform_release()`, the interrupt must propagate cleanly, `_RELEASE_DONE` must ALWAYS clear and set its event so concurrent waiters never deadlock, and gate history cleanup must still schedule in `finally:`. *(Pinned in Task 2: `test_perform_release_interrupt_unblocks_waiter_and_clears_lock`)*
4. **Malformed `json_data` / `prompt_id` / `number` and `server.number == 0` with `front=True` in `on_prompt_handler()`:** Non-dict `json_data`, non-string or uppercase `prompt_id`, invalid `"number": "bad"`, or `front=True` at `server.number == 0` (`gate_number = -0.5 < 0`) must never raise into ComfyUI's `POST /prompt`, never mutate `prompt`/`extra_data`, and leave malformed inputs for ComfyUI's HTTP 400 validator. *(Pinned in Task 2: `test_on_prompt_handler_malformed_inputs_and_zero_front_number`)*
5. **`describe_continuity()` local candidate switching and fallback to `_run_local_textgen_vl()`:** If local HTTP vision candidate #1 fails after `reached=True`, trying a different local candidate #2 calls `release_if_needed(force=True)` first, and falling back to `_run_local_textgen_vl()` calls `release_if_needed(...)` after `exit_active_local_ai()` so VRAM is freed without deadlocking on `_AI_IDLE`. *(Pinned in Task 3: `test_describe_continuity_switches_local_candidate_and_releases_before_local_vl_fallback`)*

---

## File Structure

| Path | Action | Task | Responsibility |
|---|---|---|---|
| `h3_continuity/vram_fit.py` | Create | Task 1 (`SV1`) | Driver-level `raw_free_vram`, ComfyUI `effective_free_vram`, `comfy_has_loaded_models`, `PromptVramEstimate`, `estimate_prompt_vram`, `should_unload_local_llm`. |
| `tests/python/test_vram_fit.py` | Create | Task 1 (`SV1`) | Unit tests for GPU telemetry, prompt graph estimation, and fit decisions. |
| `h3_continuity/story_vram.py` | Modify | Task 2 (`SV2`) | `ResidentLLM` tracker, concurrency primitives (`try_enter_fast_local_ai`, `enter/exit_active_local_ai`, `has_active_local_ai`), `is_server_loaded`, `_RELEASE_DONE` serialized `_perform_release`, `enqueue_release_gate_if_needed`, `on_prompt_handler`, `register_prompt_hook`, `Comfy.queue` gate enqueue, `release_for_gate`, `release_if_needed`. |
| `tests/python/test_smart_vram.py` | Create | Task 2 (`SV2`) | Unit tests for `story_vram` tracker, probes, hook ordering/modes, `Comfy.queue`, `release_for_gate`, `_perform_release`, `release_if_needed`. |
| `h3_continuity/story_node.py` | Modify | Task 3 (`SV3`) | Add `H3C_ReleaseLocalAI(io.ComfyNode)` (`is_output_node=True`, `is_dev_only=True`). |
| `h3_continuity/extension.py` | Modify | Task 3 (`SV3`) | Register `H3C_ReleaseLocalAI` in `H3ContinuityExtension.get_node_list()` (note: node registration lives in `extension.py`, not `nodes.py`). |
| `h3_continuity/routes.py` | Modify | Task 3 (`SV3`) | Call `story_vram.register_prompt_hook(instance)` in `register()` strictly AFTER `project_routes.runtime(instance)`. |
| `h3_continuity/timeline_api/native_queue.py` | Modify | Task 3 (`SV3`) | Call `story_vram.enqueue_release_gate_if_needed(...)` in `NativeQueue.submit()` immediately before `prompt_queue.put(...)`. |
| `h3_continuity/story_backend.py` | Modify | Task 3 (`SV3`) | Keep local HTTP LLM resident, consecutive-call fast path with driver-level VRAM check & atomic claim, model-switch force unload. |
| `h3_continuity/image_descriptions.py` | Modify | Task 3 (`SV3`) | Retain local HTTP vision models with `active_local_ai`/`mark_resident`, call `release_if_needed()` before `_run_local_textgen_vl()`, add `cleanup_ephemeral_models()` in `finally:`. |
| `tests/python/test_story_backend.py` | Modify | Task 3 (`SV3`) | Update localhost retention test, add `_FakeComfy.busy()`, add fast-path / `< 2 GiB` / TOCTOU / model-switch / `already_has_turn` / error-reach tests. |
| `tests/python/test_still_continuity.py` | Modify | Task 3 (`SV3`) | Update two `describe_continuity` tests from immediate-unload to retention semantics and verify `cleanup_ephemeral_models()` in `_run_local_textgen_vl`. |
| `tests/python/test_smart_vram_integration.py` | Create | Task 3 (`SV3`) | Integration tests for `H3C_ReleaseLocalAI`, `extension.py`, `routes.register()` hook ordering, `NativeQueue.validate()/submit()`, and `describe_continuity` candidate switching + local VL fallback. |

---

### Task 1 (`SV1`): GPU Headroom Telemetry & Prompt Graph VRAM Estimator

**Files:**
- Create: `h3_continuity/vram_fit.py`
- Test: `tests/python/test_vram_fit.py`

**Interfaces:**
- Consumes:
  - `comfy.model_management`: `get_torch_device()`, `get_total_memory(dev)`, `get_free_memory(dev)`, `minimum_inference_memory()`, `current_loaded_models`, `cpu_mode()`, `mps_mode()`, `is_ascend_npu()`, `is_mlu()`, `is_intel_xpu()`
  - Optional `comfy.memory_management.aimdo_enabled` and `comfy_aimdo.model_vbar.vbars_analyze(index)`
  - `torch.cuda.mem_get_info(dev)` (plus NPU/MLU/XPU equivalents)
  - `folder_paths.get_full_path(folder, filename)`, `nodes.NODE_CLASS_MAPPINGS`, `h3_continuity.minimax_image_nodes.enhancers()`
- Produces (consumed by Tasks 2 & 3):
  - `GIB: int = 1024 ** 3`
  - `IMAGE_SAFETY_MARGIN_BYTES: int = 4 * GIB`
  - `VIDEO_SAFETY_MARGIN_BYTES: int = 6 * GIB`
  - `@dataclass(frozen=True) class PromptVramEstimate(needs_gpu: bool, is_video: bool, peak_stage_bytes: int, unknown: bool, reason: str)`
  - `raw_free_vram(dev=None) -> int | None`
  - `effective_free_vram(dev=None) -> tuple[int, int] | None`
  - `comfy_has_loaded_models(dev=None) -> bool`
  - `estimate_prompt_vram(prompt, partial_execution_targets=None) -> PromptVramEstimate`
  - `should_unload_local_llm(prompt, *, partial_execution_targets=None, estimate: PromptVramEstimate | None = None, effective_free: int | None = None, min_inference: int | None = None) -> tuple[bool, str]`

- [ ] **Step 1: Write failing unit tests in `tests/python/test_vram_fit.py`**

Create `tests/python/test_vram_fit.py` (calling `enable_comfy_cpu()` from `tests.continuity_support` like other Python tests) with these exact test cases and assertions:

```python
# 1. effective_free_vram tests:
def test_effective_free_vram_sums_comfy_free_aimdo_and_non_dynamic_models():
    # Mock total=24*GIB, comfy_free=8*GIB, aimdo_enabled=True, vbars_analyze->6*GIB,
    # current_loaded_models=[dynamic(4*GIB, is_dynamic=True), static(3*GIB, is_dynamic=False)].
    # Assert effective_free_vram() == (17 * GIB, 24 * GIB) (dynamic model NOT double-counted).

def test_effective_free_vram_clamps_to_total_and_handles_missing_aimdo_and_cpu_mode():
    # Clamping: comfy_free=20*GIB + static=10*GIB on total=24*GIB -> (24*GIB, 24*GIB).
    # ImportError on comfy_aimdo -> falls back cleanly to comfy_free + non_dynamic.
    # cpu_mode()=True or mps_mode()=True -> returns None.

# 2. raw_free_vram & comfy_has_loaded_models tests:
def test_raw_free_vram_reads_driver_mem_get_info_not_pytorch_allocator():
    # Mock CUDA device where model_management.get_free_memory()=10*GIB (includes PyTorch cache)
    # while torch.cuda.mem_get_info(dev)=(1*GIB, 24*GIB).
    # Assert raw_free_vram() == 1 * GIB (NOT 10 * GIB).
    # Assert cpu_mode()=True -> returns None; RuntimeError -> returns None.

def test_comfy_has_loaded_models_detects_aimdo_vbars_or_loaded_models():
    # False when vbars=0 and current_loaded_models=[]; True when vbars>0; True when static loaded>0; False in cpu_mode().

# 3. estimate_prompt_vram tests:
def test_estimate_non_gpu_and_internal_control_prompts():
    # Empty / None -> PromptVramEstimate(False, False, 0, False, "empty prompt").
    # Only H3C_StoryTurn or H3C_ReleaseLocalAI -> needs_gpu=False, reason="internal vram control".
    # Pure CPU graph (PrimitiveString + PreviewAny + LoadImage) -> needs_gpu=False, reason="no GPU nodes".

def test_estimate_standard_image_workflow_and_dtype_factors():
    # UNETLoader(10*GIB) + CLIPLoader(4*GIB) + VAELoader(1*GIB) + LoraLoader(0.5*GIB, strengths=1.0) + KSampler:
    # Assert needs_gpu=True, is_video=False, unknown=False, peak_stage_bytes == int(10.5 * GIB).
    # CLIPLoader(device="cpu") contributes 0 bytes; LoraLoader with lora_name="None" or both strengths==0 contributes 0.
    # DualCLIPLoader sums clip_name1 + clip_name2; UNETLoader(weight_dtype="fp32") applies 2.0x;
    # filename containing "w4a8" applies 1.25x.

def test_estimate_h3c_still_generators_and_video_classification():
    # H3C_PH3ImageStill (diffusion_model, text_encoder, vae, prompt_upsampler="up.safetensors") -> max(clip, unet, vae).
    # H3C_PH3ImageStill with linked lora_stack=["9", 0] -> unknown=True.
    # H3C_MiniMaxH3ImageStill with prompt_enhancer="auto" resolves minimax_image_nodes.enhancers()[0].
    # H3C_MiniMaxH3ImageStill with linked lora_stack=["9", 0] -> unknown=True.
    # Video nodes (H3C_Timeline, MiniMaxH3ImageToVideo, EmptyLatentVideo, WanImageToVideo) -> is_video=True.

def test_estimate_conservative_unknown_and_partial_execution_targets():
    # UnetLoaderGGUF, NunchakuFluxDiTLoader, MyCustomLoader, linked filename ["2", 0], missing disk file,
    # and GPU node (KSampler) with no visible loader -> each returns needs_gpu=True, unknown=True.
    # Graph with reachable small image branch (target="out1") and unreachable UnetLoaderGGUF branch ("out2"):
    # estimate_prompt_vram(graph, partial_execution_targets=["out1"]) -> unknown=False, ignores unreachable branch.

def test_estimate_handles_cyclic_and_malformed_links_and_empty_auto_enhancer():
    # Review Focus #1: self-loop ["1", 0], cycle 1<->2, non-string node id [1, 0], dangling ["999", 0],
    # and H3C_MiniMaxH3ImageStill with prompt_enhancer="auto" when minimax_image_nodes.enhancers() == [].
    # Must terminate cleanly without RecursionError/TypeError; empty auto enhancer must NOT set unknown=True.

# 4. should_unload_local_llm tests:
def test_should_unload_local_llm_decision_matrix_and_boundaries():
    # 24 GiB free + 10 GiB image + 1.5 GiB min_inf + 4 GiB margin = 15.5 GiB -> (False, "fit ...")
    # 24 GiB free + 14 GiB video + 1.5 GiB min_inf + 6 GiB margin = 21.5 GiB -> (False, "fit ...")
    # 18 GiB free + 14 GiB video + 1.5 GiB min_inf + 6 GiB margin = 21.5 GiB -> (True, "unload ...")
    # Exact boundary: free == required -> False; free == required - 1 -> True.
    # Unknown estimate even with 96 GiB free -> (True, "unload (conservative: ...)").
    # needs_gpu=False -> (False, "skip (...)").
    # CPU/MPS mode (effective_free_vram()=None & cpu_mode()=True) -> (False, "skip (CPU/MPS mode)").
    # CUDA telemetry failure (effective_free_vram()=None & cpu_mode()=False) -> (True, "unload (VRAM telemetry unavailable)").
```

- [ ] **Step 2: Run test suite to verify it fails**

Run:
```powershell
$env:COMFY_ROOT = "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI"
C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe -m unittest discover -s tests/python -t . -p "test_vram_fit.py" -v
```
Expected: FAIL with `ImportError` / `ModuleNotFoundError: No module named 'h3_continuity.vram_fit'`.

- [ ] **Step 3: Implement `h3_continuity/vram_fit.py`**

Implement the module with exact signatures and spec §5.3 rules:
- Constants: `GIB = 1024 ** 3`, `IMAGE_SAFETY_MARGIN_BYTES = 4 * GIB`, `VIDEO_SAFETY_MARGIN_BYTES = 6 * GIB`, `INTERNAL_CONTROL_TYPES = frozenset({"H3C_StoryTurn", "H3C_ReleaseLocalAI"})`, `VIDEO_CLASS_TYPES`, `VIDEO_SUBSTRINGS = ("latentvideo", "tovideo", "video2video", "i2v", "t2v", "v2v")`, `CPU_DATA_LOADERS = frozenset({"LoadImage", "LoadImageMask", "LoadAudio", "LoadVideo", "VHS_LoadVideo", "H3C_StillImageSource", "H3C_ChunkMediaSource"})`, `CUSTOM_UNKNOWN_SUBSTRINGS = ("gguf", "nf4", "nunchaku", "bnb", "bitsandbytes", "tensorrt", "diffusers", "pulid", "instantid", "ipadapter")`.
- Dataclass: `@dataclass(frozen=True) class PromptVramEstimate(needs_gpu: bool, is_video: bool, peak_stage_bytes: int, unknown: bool, reason: str)`.
- `_is_link(value) -> bool`: strictly `isinstance(value, (list, tuple)) and len(value) == 2 and isinstance(value[0], str) and isinstance(value[1], int) and not isinstance(value[1], bool)`.
- `_comfy_reclaimable_bytes(dev) -> int`: sums `comfy_aimdo.model_vbar.vbars_analyze(dev.index if dev.type == "cuda" else None)` (when `comfy.memory_management.aimdo_enabled`, guarded by `try/except Exception`) plus `lm.model_loaded_memory()` for each live entry in `list(model_management.current_loaded_models)` on `dev` where `not (callable(getattr(patcher, "is_dynamic", None)) and patcher.is_dynamic())`.
- `effective_free_vram(dev=None) -> tuple[int, int] | None`: returns `None` on CPU/MPS or `total <= 0` or error; else `(min(total, max(0, comfy_free + reclaimable)), total)`.
- `raw_free_vram(dev=None) -> int | None`: returns `None` on CPU/MPS/non-GPU device or error; CUDA `int(torch.cuda.mem_get_info(dev)[0])`, Ascend NPU `torch.npu.mem_get_info(dev)[0]`, MLU `torch.mlu.mem_get_info(dev)[0]`, Intel XPU `max(0, total - reserved_bytes.all.current)`.
- `comfy_has_loaded_models(dev=None) -> bool`: `True` if `_comfy_reclaimable_bytes(dev) > 0` or any live model in `current_loaded_models` on `dev` has `model_loaded_memory() > 0`; `False` on CPU/MPS or error.
- `estimate_prompt_vram(prompt, partial_execution_targets=None) -> PromptVramEstimate`:
  - Reachable traversal using iterative stack + `visited` set (handles cycles and ignores malformed/dangling links).
  - Resolves all 13 known loader entries from Spec §5.3 table (including `UNETLoader` fp32 `2.0x` / quantized `1.25x` factor, `CLIPLoader`/`DualCLIPLoader` `device == "cpu"` skip, `LoraLoader`/`LoraLoaderModelOnly` empty/zero-strength skip, `H3C_PH3ImageStill` and `H3C_MiniMaxH3ImageStill` with optional upsampler/enhancer and linked `lora_stack` → `unknown=True`).
  - Applies all 4 `unknown=True` conservative triggers and `peak_stage_bytes = max(clip_stage, unet_stage + lora_stage + controlnet_stage, vae_stage, checkpoint_stage, other_stage)`.
- `should_unload_local_llm(prompt, *, partial_execution_targets=None, estimate=None, effective_free=None, min_inference=None) -> tuple[bool, str]`: follows exact 9-step order and message templates in Spec §5.3 (`fallback min_inf = int(1.5 * GIB)` on import failure).

- [ ] **Step 4: Run `tests/python/test_vram_fit.py` and verify all tests pass**

Run:
```powershell
$env:COMFY_ROOT = "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI"
C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe -m unittest discover -s tests/python -t . -p "test_vram_fit.py" -v
```
Expected: All tests in `test_vram_fit.py` PASS (`OK`).

- [ ] **Step 5: Commit Task 1 (`SV1`)**

```bash
git add h3_continuity/vram_fit.py tests/python/test_vram_fit.py
git commit -m "feat(vram): add GPU headroom telemetry and prompt graph VRAM estimator"
```

---

### Task 2 (`SV2`): Resident Tracker, Server Probes, Concurrency Barrier & Pre-Job Gate Engine

**Files:**
- Modify: `h3_continuity/story_vram.py:1-28,89-105,314-326` (add tracker, server probes, gate enqueue/hook, `Comfy.queue` gate wiring, `release_for_gate`, `release_if_needed`, `_perform_release`)
- Test: `tests/python/test_smart_vram.py`

**Interfaces:**
- Consumes:
  - From Task 1 (`h3_continuity/vram_fit.py`): `PromptVramEstimate`, `estimate_prompt_vram(prompt, partial_execution_targets=None)`, `should_unload_local_llm(prompt, *, partial_execution_targets=None, estimate=None, effective_free=None, min_inference=None)`
  - Existing `story_vram`: `TURN`, `TURNS`, `TURN_POLL_SECONDS`, `Comfy`, `_call`, `_unsloth_model`, `_instances`, `unload`
  - Optional `h3_continuity.timeline_api.native_queue._internal_validation` (ContextVar)
- Produces (consumed by Task 3):
  - Constants: `RELEASE = "H3C_ReleaseLocalAI"`, `STATUS_SECONDS = 2.0`, `LLM_KVCACHE_HEADROOM_BYTES = 2 * 1024 ** 3`, `TARGET_APPEAR_GRACE_SECONDS = 3.0`, `TARGET_POLL_SECONDS = 0.05`, `RELEASE_WAIT_POLL_SECONDS = 0.05`, `RELEASES: dict[str, ReleaseRequest]`
  - `@dataclass(frozen=True) class ResidentLLM(base_url: str, model: str, key: str | None, host: str, marked_at: float)`
  - `@dataclass(frozen=True) class ReleaseRequest(target_prompt_id: str, gate_prompt_id: str, estimate: vram_fit.PromptVramEstimate, created_at: float)`
  - `mark_resident(base_url: str, model: str, key: str | None = None) -> ResidentLLM`
  - `clear_resident(expected: ResidentLLM | None = None) -> None`
  - `get_resident() -> ResidentLLM | None`
  - `is_releasing() -> bool`
  - `has_active_local_ai() -> bool`
  - `try_enter_fast_local_ai(expected_resident: ResidentLLM, comfy_client) -> bool`
  - `enter_active_local_ai() -> None`
  - `exit_active_local_ai() -> None`
  - `async def is_server_loaded(resident: ResidentLLM, timeout: float = STATUS_SECONDS) -> bool | None`
  - `enqueue_release_gate_if_needed(server, target_prompt_id: str, prompt: dict, *, outputs_to_execute=None, gate_number: float | None = None, assigned_number: int | float | None = None) -> str | None`
  - `on_prompt_handler(json_data: dict) -> dict`
  - `register_prompt_hook(server) -> bool`
  - Updated `Comfy.queue(self, prompt, outputs=None, front=False) -> str`
  - `async def release_for_gate(release_id: str) -> None`
  - `async def release_if_needed(prompt_dict=None, *, partial_execution_targets=None, force: bool = False, reason: str | None = None, comfy=None) -> bool`
  - `async def _perform_release(reason: str, *, interruptible: bool) -> bool`

- [ ] **Step 1: Write failing unit tests in `tests/python/test_smart_vram.py`**

Create `tests/python/test_smart_vram.py` (resetting `story_vram` global state in `setUp`/`tearDown`) covering every Spec §5.1, §5.4, §7 requirement plus Review Focus #3 and #4:

```python
# 1. ResidentLLM & concurrency primitives:
def test_resident_tracker_mark_get_clear_expected_guard():
    # mark_resident normalizes host lowercase and strips base_url; clear_resident(wrong_expected) keeps current;
    # clear_resident(exact_expected) and clear_resident(None) clear it.

def test_try_enter_fast_local_ai_atomic_guards():
    # Succeeds when _RELEASE_DONE is None, _RESIDENT == expected, and not comfy.busy() -> clears _AI_IDLE, has_active_local_ai()=True.
    # Returns False when comfy.busy()=True, or _RESIDENT changed/None, or _RELEASE_DONE is active.
    # exit_active_local_ai() restores _AI_IDLE when count returns to 0; TURNS non-empty keeps has_active_local_ai()=True.

# 2. Server status probes (is_server_loaded):
def test_is_server_loaded_all_four_servers_and_unknown_failures():
    # Unsloth Studio (/api/health service=="Unsloth UI Backend" -> /v1/status active_model present vs None).
    # Strata (/api/health service=="strata" -> /v1/status loaded True vs False).
    # LM Studio (/api/v1/models loaded_instances matching key/id vs empty).
    # Ollama (/api/version -> /api/ps: exact match -> True, implicit ":latest" normalization -> True,
    #         size_vram==0 CPU-only -> False, absent -> False).
    # HTTP 401/403, unknown server, TimeoutError, aiohttp.ClientError -> returns None.

# 3. on_prompt_handler & enqueue_release_gate_if_needed:
def test_on_prompt_handler_idle_zero_cost_and_cold_start_active_ai():
    # When _RESIDENT is None and not has_active_local_ai(): returns json_data untouched, 0 queue items, prompt_id NOT minted.
    # When _RESIDENT is None but _ACTIVE_AI_CALLS > 0 (or TURNS non-empty): DOES mint UUID and enqueue H3C_ReleaseLocalAI.

def test_on_prompt_handler_heap_ordering_all_three_modes_and_uuid_handling():
    # Back-of-queue (server.number=5): gate_number == 4.5 < 5.
    # front=True (server.number=5): gate_number == -5.5 (-5.5 < -5 and > -6).
    # Explicit "number": 10: gate_number == 10 - 1e-4 < 10.
    # Absent prompt_id -> mints valid canonical lowercase UUID in json_data["prompt_id"].
    # Valid caller UUID -> preserved unchanged; json_data["prompt"] and extra_data never mutated.
    # Idle queue + no active AI + should_unload==False -> skips queueing gate.
    # Busy queue OR active AI -> queues gate WITHOUT calling vram_fit.should_unload_local_llm on aiohttp.
    # _internal_validation ContextVar True -> skips queueing gate.

def test_on_prompt_handler_malformed_inputs_and_zero_front_number():
    # Review Focus #4: non-dict json_data, malformed/uppercase/non-string prompt_id, invalid "number": "bad",
    # front=True with server.number == 0 -> gate_number == -0.5 < 0; never raises, never mutates prompt/extra_data.

def test_comfy_queue_enqueues_release_gate_for_gpu_prompt_and_skips_story_turn():
    # With resident set, Comfy().queue(textgen_prompt, front=True) queues H3C_ReleaseLocalAI at assigned_number - 0.5
    # before the target prompt. Comfy().queue(H3C_StoryTurn_prompt) queues only H3C_StoryTurn (no release gate).

# 4. release_for_gate, _perform_release & release_if_needed:
def test_release_for_gate_unloads_when_tight_and_skips_when_fit_or_already_unloaded():
    # Target in waiting + tight VRAM -> awaits unload(), clears _RESIDENT, schedules delete_history_item(gate_prompt_id).
    # Target in waiting + live fit -> skips unload(), preserves _RESIDENT, schedules history cleanup.
    # Server already unloaded (is_server_loaded -> False) -> clears _RESIDENT, skips unload().
    # Second gate after first unloaded -> instant no-op.

def test_release_for_gate_validation_timeout_cancel_cold_start_and_unload_error():
    # Target never appears within patched TARGET_APPEAR_GRACE_SECONDS -> skips unload(), keeps _RESIDENT.
    # Target already "done" or cancelled (now >= deadline) -> skips unload(), keeps _RESIDENT.
    # Cold-start race: _RESIDENT starts None while _ACTIVE_AI_CALLS=1; background task calls mark_resident() BEFORE
    # exit_active_local_ai() -> release_for_gate waits for _AI_IDLE, sees new _RESIDENT, and unloads it!
    # Unload exception/timeout -> logs warning, clears _RESIDENT, does NOT raise.

def test_perform_release_serializes_concurrent_callers_single_unload():
    # Launch two concurrent _perform_release() calls while unload() is paused on an asyncio.Event:
    # Second caller must NOT return before first finishes; unload() is called exactly ONCE.

def test_perform_release_interrupt_unblocks_waiter_and_clears_lock():
    # Review Focus #3: interruptible=True caller raises InterruptProcessingException inside _perform_release / release_for_gate:
    # InterruptProcessingException propagates, _RELEASE_DONE is cleared (is_releasing() is False),
    # second waiter unblocks without deadlock, and release_for_gate still schedules history cleanup in finally.

def test_release_if_needed_busy_guard_skips_aimdo_on_aiohttp():
    # When comfy.busy() is True and force=False: MUST NOT call vram_fit.should_unload_local_llm / effective_free_vram;
    # conservatively unloads resident model.
```

- [ ] **Step 2: Run `tests/python/test_smart_vram.py` to verify it fails**

Run:
```powershell
$env:COMFY_ROOT = "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI"
C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe -m unittest discover -s tests/python -t . -p "test_smart_vram.py" -v
```
Expected: FAIL with `AttributeError: module 'h3_continuity.story_vram' has no attribute 'mark_resident'` (and related missing symbols).

- [ ] **Step 3: Implement smart VRAM tracking, server probes, gate engine & `Comfy.queue` hook in `h3_continuity/story_vram.py`**

Modify `h3_continuity/story_vram.py`:
- Add imports (`logging`, `dataclass` from `dataclasses`, `vram_fit` from `.`), logger, constants (`RELEASE = "H3C_ReleaseLocalAI"`, `STATUS_SECONDS = 2.0`, `LLM_KVCACHE_HEADROOM_BYTES = 2 * 1024 ** 3`, `TARGET_APPEAR_GRACE_SECONDS = 3.0`, `TARGET_POLL_SECONDS = 0.05`, `RELEASE_WAIT_POLL_SECONDS = 0.05`, `_RELEASES_TTL_SECONDS = 3600.0`).
- Define `ResidentLLM`, `ReleaseRequest`, and `_STATE_LOCK = threading.RLock()` guarding `_RESIDENT`, `_ACTIVE_AI_CALLS`, `_AI_IDLE` (initially set), `_RELEASE_DONE`, `RELEASES`.
- Implement `mark_resident`, `clear_resident`, `get_resident`, `is_releasing`, `has_active_local_ai`, `try_enter_fast_local_ai`, `enter_active_local_ai`, `exit_active_local_ai`.
- Implement `_ollama_names_match(requested, running)` and `async def is_server_loaded(resident, timeout=STATUS_SECONDS) -> bool | None` using the exact 4-server probe order from Spec §5.1.
- Implement `enqueue_release_gate_if_needed(...)`, `on_prompt_handler(json_data)`, `register_prompt_hook(server)` (guarded by `getattr(server, "_h3c_local_vram_hook", False)`), and wire `enqueue_release_gate_if_needed(server, prompt_id, prompt, outputs_to_execute=valid[2], assigned_number=number)` inside `Comfy.queue()` (`story_vram.py:101-104`) immediately before `server.prompt_queue.put(...)`.
- Implement `async def release_for_gate(release_id)`, `async def release_if_needed(...)`, and `async def _perform_release(reason, *, interruptible)`:
  - `release_for_gate` pops `req` under `_STATE_LOCK`, always schedules `delete_history_item(req.gate_prompt_id)` after `1.0s` in `finally:`, polls target presence up to `req.created_at + TARGET_APPEAR_GRACE_SECONDS`, waits on `_AI_IDLE` *before* checking `get_resident() is None`, re-evaluates `vram_fit.should_unload_local_llm(None, estimate=req.estimate)`, and delegates to `_perform_release(reason=reason, interruptible=True)`.
  - `_perform_release` serializes concurrent callers via `_RELEASE_DONE: threading.Event | None` under `_STATE_LOCK`, always clears `_RELEASE_DONE` and sets `done` in `finally:`, catches non-interrupt unload exceptions with a warning while clearing `_RESIDENT`, and lets `InterruptProcessingException` propagate.

- [ ] **Step 4: Run `tests/python/test_smart_vram.py` and verify all tests pass**

Run:
```powershell
$env:COMFY_ROOT = "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI"
C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe -m unittest discover -s tests/python -t . -p "test_smart_vram.py" -v
```
Expected: All tests in `test_smart_vram.py` PASS (`OK`).

- [ ] **Step 5: Commit Task 2 (`SV2`)**

```bash
git add h3_continuity/story_vram.py tests/python/test_smart_vram.py
git commit -m "feat(vram): add resident LLM tracker, server probes, and pre-job release gate"
```

---

### Task 3 (`SV3`): Node, Route Hook, NativeQueue, Story Backend & Image Descriptions Integration

**Files:**
- Modify: `h3_continuity/story_node.py:434-451`
- Modify: `h3_continuity/extension.py:6,20-23`
- Modify: `h3_continuity/routes.py:14-33,1049-1055`
- Modify: `h3_continuity/timeline_api/native_queue.py:11-15,154-166`
- Modify: `h3_continuity/story_backend.py:18,980-1072`
- Modify: `h3_continuity/image_descriptions.py:610-665,777-835`
- Modify: `tests/python/test_story_backend.py:23-54,437-471`
- Modify: `tests/python/test_still_continuity.py:663-844`
- Create: `tests/python/test_smart_vram_integration.py`

**Interfaces:**
- Consumes:
  - From Task 1 (`h3_continuity/vram_fit.py`): `raw_free_vram()`, `comfy_has_loaded_models()`
  - From Task 2 (`h3_continuity/story_vram.py`): `RELEASE`, `LLM_KVCACHE_HEADROOM_BYTES`, `mark_resident`, `clear_resident`, `get_resident`, `is_releasing`, `is_server_loaded`, `try_enter_fast_local_ai`, `enter_active_local_ai`, `exit_active_local_ai`, `enqueue_release_gate_if_needed`, `register_prompt_hook`, `release_for_gate`, `release_if_needed`
- Produces:
  - `H3C_ReleaseLocalAI(io.ComfyNode)` in `story_node.py`, registered in `H3ContinuityExtension.get_node_list()` (`extension.py`)
  - `routes.register()` registers `story_vram.register_prompt_hook(instance)` strictly after `project_routes.runtime(instance)` (`admission`)
  - `NativeQueue.submit()` enqueues release gate immediately before `prompt_queue.put(...)`
  - Symmetric retention & fast-path execution in `story_backend._generate_via_http()`
  - Retention & local VL pre-release + `cleanup_ephemeral_models()` in `image_descriptions.py`

- [ ] **Step 1: Write failing integration & updated unit tests**

1. Create `tests/python/test_smart_vram_integration.py` with:
```python
def test_h3c_release_local_ai_node_schema_registration_and_execute():
    # Assert H3C_ReleaseLocalAI in asyncio.run(H3ContinuityExtension().get_node_list()).
    # Assert schema.node_id == story_vram.RELEASE, is_output_node is True, is_dev_only is True, input "release_id".
    # Assert await H3C_ReleaseLocalAI.execute("rel-1") delegates to story_vram.release_for_gate("rel-1").

def test_routes_register_installs_vram_hook_after_timeline_api_admission():
    # Fake PromptServer capturing add_on_prompt_handler registration order; call routes.register().
    # Assert story_vram.on_prompt_handler is registered AFTER timeline_api.native_queue.admission.
    # When admission rejects a prompt (returns {"prompt": {}}), subsequent on_prompt_handler queues 0 gates.

def test_native_queue_validate_skips_gate_and_submit_enqueues_gate_before_put():
    # With resident LLM set: NativeQueue.validate(...) queues 0 H3C_ReleaseLocalAI gates (graph digest untouched).
    # NativeQueue.submit(validated) enqueues H3C_ReleaseLocalAI at number - 0.5 immediately before prompt_queue.put(number, ...).
    # With no resident/active AI: submit() queues only the target prompt.

def test_describe_continuity_switches_local_candidate_and_releases_before_local_vl_fallback():
    # Review Focus #5:
    # Candidate #1 (localhost, model-a) raises ChatError(reached=True) -> marks model-a resident, exits active_local_ai.
    # Candidate #2 (localhost, model-b) calls release_if_needed(force=True) BEFORE calling llm.complete(), then fails (reached=True).
    # Fallback to _run_local_textgen_vl calls release_if_needed(synthetic_vl_prompt) AFTER active_local_ai exited (not deadlocked)
    # and BEFORE _run_local_textgen_vl executes.
```

2. Update `tests/python/test_story_backend.py`:
   - Add `busy(self)` (returning `self._busy`, default `False`) to `_FakeComfy` (`test_story_backend.py:23-54`).
   - Update `test_http_backend_uses_story_vram_only_for_localhost` (`test_story_backend.py:437-471`) to assert call #1 runs `["take_turn", "complete", "end_turn"]` (NO `unload`) and sets `story_vram.get_resident()`.
   - Add tests:
     - `test_http_backend_consecutive_local_call_fast_path_skips_take_turn` (same host+model, `is_server_loaded -> True`, `raw_free_vram -> 4*GIB` → runs `["complete"]` directly).
     - `test_http_backend_falls_back_to_take_turn_when_driver_free_below_2gib_even_without_comfy_models` (`comfy_has_loaded_models -> False`, `raw_free_vram -> 1*GIB < 2*GIB` → falls back to `take_turn()`).
     - `test_http_backend_falls_back_to_take_turn_on_toctou_fast_claim_rejection` (`try_enter_fast_local_ai -> False` → falls back to `take_turn()`).
     - `test_http_backend_switches_local_model_with_forced_release_first` (different local model calls `release_if_needed(force=True)` before `take_turn()`).
     - `test_http_backend_reach_semantics_and_cancelled_error_mark_resident` (error with `reached=False` leaves `_RESIDENT is None`; `ChatError(reached=True)` or `asyncio.CancelledError` after `reached=True` marks resident and exits `active_local_ai`).
     - `test_http_backend_already_has_turn_still_marks_resident_without_nested_turn` *(Review Focus #2: `job.turn` present on localhost skips `take_turn`/`end_turn`, still unloads conflicting resident, enters/exits `active_local_ai`, and calls `mark_resident`).*

3. Update `tests/python/test_still_continuity.py`:
   - Update `test_describe_continuity_caches_json_by_sha256_and_unloads_vram` (`test_still_continuity.py:663-715`) and `test_describe_continuity_unloads_and_returns_empty_on_error` (`test_still_continuity.py:762-793`) to assert `story_vram.unload` is NOT called immediately, `story_vram.get_resident().model == "qwen-vl"`, and `not story_vram.has_active_local_ai()` after return (clearing resident in `setUp`/`tearDown`).
   - Extend `test_run_local_textgen_vl_always_unloads_vram_in_finally` (`test_still_continuity.py:794-844`) to verify `cleanup_ephemeral_models()` is called when present on `comfy.model_management`.

- [ ] **Step 2: Run the new/updated tests to verify they fail**

Run:
```powershell
$env:COMFY_ROOT = "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI"
C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe -m unittest discover -s tests/python -t . -p "test_smart_vram_integration.py" -v
C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe -m unittest discover -s tests/python -t . -p "test_story_backend.py" -v
C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe -m unittest discover -s tests/python -t . -p "test_still_continuity.py" -v
```
Expected: FAIL on the new integration assertions and updated retention assertions.

- [ ] **Step 3: Implement integrations across the 6 product files**

1. `h3_continuity/story_node.py:434-451`: Add `H3C_ReleaseLocalAI(io.ComfyNode)` right after `H3C_StoryTurn` with exact `define_schema` (`node_id=story_vram.RELEASE`, `display_name="H3 Release local AI"`, `category=continuity.CATEGORY`, `inputs=[io.String.Input("release_id")]`, `is_output_node=True`, `is_dev_only=True`) and `async def execute(cls, release_id) -> io.NodeOutput` calling `await story_vram.release_for_gate(release_id)`.
2. `h3_continuity/extension.py:6,20-23`: Import `H3C_ReleaseLocalAI` from `.story_node` and include it in `H3ContinuityExtension.get_node_list()`.
3. `h3_continuity/routes.py:14-33,1049-1055`: Import `story_vram` and call `story_vram.register_prompt_hook(instance)` right after `project_routes.runtime(instance)` / `project_routes.register(instance, api)`.
4. `h3_continuity/timeline_api/native_queue.py:11-15,154-166`: Import `story_vram` from `..` and in `NativeQueue.submit()`, right after `self.instance.number += 1` and before `self.instance.prompt_queue.put(...)`, call `story_vram.enqueue_release_gate_if_needed(self.instance, validated["prompt_id"], validated["graph"], outputs_to_execute=validated.get("outputs_to_execute"), assigned_number=number)`.
5. `h3_continuity/story_backend.py:18,980-1072`: Import `vram_fit`. In `_generate_via_http()`, separate `is_local = await asyncio.to_thread(story_vram.on_this_pc, base_url)` from `already_has_turn = job is not None and getattr(job, "turn", None) is not None` and implement the exact Spec §5.2 flow:
   - Remote (`not is_local`): unchanged retry loop, zero VRAM calls.
   - Local (`is_local`):
     1. If resident exists with different `(host, model)`, call `await story_vram.release_if_needed(force=True, reason="switching local AI model")`.
     2. `needs_turn = not already_has_turn`, `entered_active = False`. When `needs_turn and same_resident and not comfy_client.busy() and not story_vram.is_releasing()`, probe `is_server_loaded(resident)`, check `vram_fit.raw_free_vram()` against `story_vram.LLM_KVCACHE_HEADROOM_BYTES` (even when `comfy_has_loaded_models()` is `False`), and atomically claim `try_enter_fast_local_ai(resident, comfy_client)`.
     3. If `needs_turn`: `await story_vram.take_turn(comfy_client, turn_id, report)`.
     4. If `not entered_active`: `story_vram.enter_active_local_ai()` synchronously after `take_turn`.
     5. In `finally:`: if `reached`, call `story_vram.mark_resident(base_url, model, key)` **before** `story_vram.exit_active_local_ai()`, then if `needs_turn` call `story_vram.end_turn(comfy_client, turn_id)`. Never call `story_vram.unload()` after completion.
6. `h3_continuity/image_descriptions.py:610-665,777-835`:
   - In `describe_continuity()` candidate loop: for each candidate where `local and story_vram.on_this_pc(url)`, if an existing resident has a different `(host, model)`, call `await story_vram.release_if_needed(force=True, reason="switching local vision model")` before entering `active_local_ai`; call `story_vram.enter_active_local_ai()` before `llm.complete(...)` and in `finally:` call `story_vram.mark_resident(url, model, key)` (when `reached`) **before** `story_vram.exit_active_local_ai()` (removing the immediate `await story_vram.unload(...)`).
   - Before `await asyncio.to_thread(_run_local_textgen_vl, local_models[0], ...)`, call `await story_vram.release_if_needed({"vl_clip": {"class_type": "CLIPLoader", "inputs": {"clip_name": local_models[0], "type": "minimax", "device": "default"}}, "vl_gen": {"class_type": "TextGenerateV2", "inputs": {"clip": ["vl_clip", 0]}}})`.
   - In `_run_local_textgen_vl()` `finally:`, keep `unload_all_models()` + `soft_empty_cache()` and also invoke `cleanup_ephemeral = getattr(comfy.model_management, "cleanup_ephemeral_models", None); if callable(cleanup_ephemeral): cleanup_ephemeral()`.

- [ ] **Step 4: Run all Task 3 test suites and verify they pass**

Run:
```powershell
$env:COMFY_ROOT = "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI"
C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe -m unittest discover -s tests/python -t . -p "test_smart_vram_integration.py" -v
C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe -m unittest discover -s tests/python -t . -p "test_story_backend.py" -v
C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe -m unittest discover -s tests/python -t . -p "test_still_continuity.py" -v
```
Expected: All three suites PASS (`OK`).

- [ ] **Step 5: Commit Task 3 (`SV3`)**

```bash
git add h3_continuity/story_node.py h3_continuity/extension.py h3_continuity/routes.py h3_continuity/timeline_api/native_queue.py h3_continuity/story_backend.py h3_continuity/image_descriptions.py tests/python/test_story_backend.py tests/python/test_still_continuity.py tests/python/test_smart_vram_integration.py
git commit -m "feat(vram): wire H3C_ReleaseLocalAI gate, retention fast-path, and vision fallback"
```

---

### Task 4 (`SV4`): Full Verification, Whole-Branch Review & Phase 27 Checkpoint

**Files:**
- Modify: `docs/roadmap-discipline/phases/2026-12-03-smart-local-ai-vram.md`
- Modify: `docs/roadmap-discipline/features.md`

**Interfaces:**
- Consumes: All completed work from Tasks 1–3 (`SV1`–`SV3`).
- Produces: Verified branch `feat/smart-local-vram`, updated Phase 27 ledger (`SV1`–`SV4` `passing` with fresh evidence), and clean `roadmap.mjs check`.

- [ ] **Step 1: Run targeted Python smart-VRAM & adjacent regression suites**

Run:
```powershell
$env:COMFY_ROOT = "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI"
$py = "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe"
foreach ($f in @("test_vram_fit.py","test_smart_vram.py","test_smart_vram_integration.py","test_story_backend.py","test_still_continuity.py","test_field_assist.py","test_story_writer.py","test_durable_renders.py")) {
    & $py -m unittest discover -s tests/python -t . -p $f -v
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
```
Expected: Every listed suite exits 0 with 0 failures and 0 errors.

- [ ] **Step 2: Run full project test suite, module version check, and diff hygiene check**

Run:
```powershell
node tools/module_versions.mjs --check
node tests/run.mjs
git diff --check
```
Expected:
- `node tools/module_versions.mjs --check` prints `Every ?v= tag is current.` (exit 0).
- `git diff --check` produces empty output (exit 0).
- `node tests/run.mjs` passes with 0 new failures (note any pre-existing base-branch failures verbatim if present).

- [ ] **Step 3: Perform whole-branch review against Spec §1–§7 and Review Focus #1–#5**

Verify via `git diff origin/feat/h3-story-rewrite-magnetic-cut...HEAD --stat` and focused review:
- Zero ComfyUI core monkey-patches, zero `web/` edits, zero Settings UI changes.
- Every Global Constraint and all 5 Review Focus scenarios are covered by passing tests.
- All `story_vram` locks use `threading.RLock`/`threading.Event` and Aimdo/CUDA is never queried from aiohttp while `prompt_worker` is busy.

- [ ] **Step 4: Update Phase 27 roadmap ledger, checkpoint Recovery State, and validate**

Update `docs/roadmap-discipline/phases/2026-12-03-smart-local-ai-vram.md` (mark `SV1`–`SV4` `[x]` `passing` with commit SHAs and fresh command output counts) and `docs/roadmap-discipline/features.md`, then run:
```powershell
node "C:\Users\ricar\.agents\skills\roadmap-discipline\scripts\roadmap.mjs" checkpoint --root . --expected-revision <rev> ...
node "C:\Users\ricar\.agents\skills\roadmap-discipline\scripts\roadmap.mjs" check --root .
```
Expected: `Roadmap check: 0 error(s), 0 warning(s).`

- [ ] **Step 5: Commit Phase 27 completion checkpoint**

```bash
git add docs/roadmap-discipline/phases/2026-12-03-smart-local-ai-vram.md docs/roadmap-discipline/features.md
git commit -m "docs(roadmap): mark Phase 27 Smart Local AI VRAM passing"
```
