"""H3 Story sharing the GPU with a model server on this PC: Write takes a turn in ComfyUI's queue, which moves
ComfyUI's models out of VRAM and keeps later prompts waiting, and the server unloads the model before the turn
ends."""

import asyncio
import contextlib
import contextvars
from dataclasses import dataclass
import ipaddress
import json
import logging
import math
import socket
import sys
import threading
import time
import uuid
from urllib.parse import urlsplit

import aiohttp

from . import interrupt, llm, story_keys, vram_fit

_log = logging.getLogger(__name__)

TURN_POLL_SECONDS = 0.1
TURN_INTERRUPT_POLL_SECONDS = 0.05
UNLOAD_SECONDS = 10
STATUS_SECONDS = 2.0
LLM_KVCACHE_HEADROOM_BYTES = 2 * 1024 ** 3
TARGET_APPEAR_GRACE_SECONDS = 3.0
TARGET_POLL_SECONDS = 0.05
RELEASE_WAIT_POLL_SECONDS = 0.05
IN_PROCESS_INTERRUPT_GRACE_SECONDS = 30.0
_RELEASES_TTL_SECONDS = 3600.0
TURN = "H3C_StoryTurn"
RELEASE = "H3C_ReleaseLocalAI"
TURNS = {}
DROPPED = "ComfyUI's queue dropped Write's turn."
ENDED = "ComfyUI's queue ended Write's turn, so Write stopped."
REFUSED = "{host} refused the key, so the model may still be loaded."
SILENT = "{host} didn't answer, so the model may still be loaded."
UNKNOWN = "H3 Story can't unload models on {host}; free its VRAM before rendering."


@dataclass(frozen=True)
class ResidentLLM:
    base_url: str
    model: str
    key: str | None
    host: str
    marked_at: float


@dataclass(frozen=True)
class ReleaseRequest:
    target_prompt_id: str
    gate_prompt_id: str
    estimate: vram_fit.PromptVramEstimate
    created_at: float


@dataclass(frozen=True)
class UnloadResult:
    unloaded: bool
    message: str
    reason: str


class FastLocalAIHandle:
    """Lightweight cooperative abort handle for a fast-path local AI call."""

    def __init__(self) -> None:
        self.interrupted = threading.Event()


_STATE_LOCK = threading.RLock()
_RESIDENT: ResidentLLM | None = None
_RESIDENT_CLEAR_GEN: int = 0
_ACTIVE_AI_CALLS: int = 0
_FAST_AI_HANDLES: set[FastLocalAIHandle] = set()
_AI_IDLE = threading.Event()
_AI_IDLE.set()
_RELEASE_DONE: threading.Event | None = None
_suppress_prompt_hook = contextvars.ContextVar("h3c_suppress_release_hook", default=False)
RELEASES: dict[str, ReleaseRequest] = {}


class TurnInterruptedError(RuntimeError):
    """Raised when a local AI turn (`H3C_StoryTurn`) is interrupted by ComfyUI."""

    def __init__(self, message: str = ENDED):
        super().__init__(message)


@contextlib.contextmanager
def suppress_prompt_hook():
    """Suppress `on_prompt_handler` during validation-only `trigger_on_prompt` calls."""
    token = _suppress_prompt_hook.set(True)
    try:
        yield
    finally:
        _suppress_prompt_hook.reset(token)


def mark_resident(base_url: str, model: str, key: str | None = None) -> ResidentLLM:
    cleaned = str(base_url or "").strip()
    resident = ResidentLLM(
        base_url=cleaned,
        model=str(model or ""),
        key=key,
        host=story_keys.host_of(cleaned).lower(),
        marked_at=time.monotonic(),
    )
    with _STATE_LOCK:
        global _RESIDENT
        _RESIDENT = resident
    return resident


def clear_resident(expected: ResidentLLM | None = None) -> None:
    with _STATE_LOCK:
        global _RESIDENT, _RESIDENT_CLEAR_GEN
        if expected is None or _RESIDENT == expected:
            _RESIDENT = None
            _RESIDENT_CLEAR_GEN += 1


def resident_clear_generation() -> int:
    with _STATE_LOCK:
        return _RESIDENT_CLEAR_GEN


def mark_resident_if_unreleased(
    base_url: str,
    model: str,
    key: str | None = None,
    *,
    clear_gen: int,
) -> ResidentLLM | None:
    """Mark `model` resident only if no release is active or has cleared residency since `clear_gen`."""
    with _STATE_LOCK:
        if _RELEASE_DONE is not None or _RESIDENT_CLEAR_GEN != clear_gen:
            return None
        return mark_resident(base_url, model, key)


def get_resident() -> ResidentLLM | None:
    with _STATE_LOCK:
        return _RESIDENT


def is_releasing() -> bool:
    with _STATE_LOCK:
        return _RELEASE_DONE is not None


def has_active_local_ai() -> bool:
    with _STATE_LOCK:
        return _ACTIVE_AI_CALLS > 0 or bool(TURNS)


def try_enter_fast_local_ai(expected_resident: ResidentLLM, comfy_client) -> FastLocalAIHandle | None:
    with _STATE_LOCK:
        if _RELEASE_DONE is not None or _RESIDENT != expected_resident:
            return None
        if comfy_client is not None and comfy_client.busy():
            return None
        global _ACTIVE_AI_CALLS
        _ACTIVE_AI_CALLS += 1
        _AI_IDLE.clear()
        handle = FastLocalAIHandle()
        _FAST_AI_HANDLES.add(handle)
        return handle


def enter_active_local_ai() -> None:
    with _STATE_LOCK:
        global _ACTIVE_AI_CALLS
        _ACTIVE_AI_CALLS += 1
        _AI_IDLE.clear()


def exit_active_local_ai(handle: FastLocalAIHandle | None = None) -> None:
    with _STATE_LOCK:
        if handle is not None:
            _FAST_AI_HANDLES.discard(handle)
        global _ACTIVE_AI_CALLS
        _ACTIVE_AI_CALLS = max(0, _ACTIVE_AI_CALLS - 1)
        if _ACTIVE_AI_CALLS == 0:
            _FAST_AI_HANDLES.clear()
            _AI_IDLE.set()


def _abort_active_fast_local_ai() -> int:
    """Signal all active fast-path local AI handles to abort cooperatively."""
    with _STATE_LOCK:
        handles = tuple(_FAST_AI_HANDLES)
    for handle in handles:
        handle.interrupted.set()
    return len(handles)


def _own_addresses():
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None)
    except OSError:
        return set()
    found = set()
    for info in infos:
        try:
            found.add(ipaddress.ip_address(info[4][0].split("%")[0]))
        except ValueError:
            continue
    return found


def on_this_pc(base_url):
    """Whether the host of `base_url` is this PC: localhost, a loopback address, this PC's name or fully qualified
    name, or one of its own addresses. Only this PC's own name is ever looked up."""
    try:
        host = (urlsplit(str(base_url).strip()).hostname or "").lower()
    except ValueError:
        return False
    if not host:
        return False
    if host == "localhost":
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host == socket.gethostname().lower() or host == socket.getfqdn().lower()
    return address.is_loopback or address in _own_addresses()


def _ended_turn(prompt):
    """Whether API prompt `prompt` is the prompt of a turn that has ended."""
    node = prompt.get("h3c_turn") if isinstance(prompt, dict) else None
    return (isinstance(node, dict) and node.get("class_type") == TURN
            and (node.get("inputs") or {}).get("write") not in TURNS)


def _refusal(error, node_errors):
    """ComfyUI's reason for refusing a prompt: the first error of a node, else the prompt's own."""
    reasons = [reason for entry in node_errors.values() for reason in entry.get("errors") or []]
    reason = reasons[0] if reasons else error or {}
    message, details = str(reason.get("message") or "").strip(), str(reason.get("details") or "").strip()
    return f"{message}: {details}" if message and details else message or details


class Comfy:
    """ComfyUI's prompt queue, its history, the loaded models and the open pages."""

    @staticmethod
    def _queue():
        from server import PromptServer
        return PromptServer.instance.prompt_queue

    def connected(self, client_id):
        """Whether the page with client id `client_id` has its websocket to ComfyUI open."""
        from server import PromptServer
        return client_id in PromptServer.instance.sockets

    async def queue(self, prompt, outputs=None, front=False):
        """Checks the API prompt `prompt` as POST /prompt does, then queues it without a client, at the back or the
        `front`, so ComfyUI keeps its errors from the page. `outputs` lists the output nodes to run, as a partial run
        from the page does; None runs them all. Returns its prompt id; raises ValueError with ComfyUI's reason when
        the check fails."""
        import execution
        from server import PromptServer
        server = PromptServer.instance
        prompt_id = str(uuid.uuid4())
        valid = await execution.validate_prompt(prompt_id, prompt, outputs)
        if not valid[0]:
            raise ValueError(_refusal(valid[1], valid[3]))
        number = -server.number if front else server.number
        server.number += 1
        enqueue_release_gate_if_needed(
            server,
            prompt_id,
            prompt,
            outputs_to_execute=valid[2],
            assigned_number=number,
        )
        server.prompt_queue.put((number, prompt_id, prompt, {"create_time": int(time.time() * 1000)}, valid[2], {}))
        return prompt_id

    def busy(self):
        """Whether ComfyUI has a prompt running or waiting. A turn that has ended doesn't count: its prompt stays
        until it notices, up to TURN_POLL_SECONDS later."""
        running, waiting = self._queue().get_current_queue_volatile()
        return any(not _ended_turn(item[2]) for item in [*running, *waiting])

    def ahead(self, prompt_id):
        """How many prompts run before prompt `prompt_id`: 0 while it runs, None once it has left the queue."""
        running, waiting = self._queue().get_current_queue_volatile()
        if any(item[1] == prompt_id for item in running):
            return 0
        number = next((item[0] for item in waiting if item[1] == prompt_id), None)
        if number is None:
            return None
        return len(running) + sum(1 for item in waiting if item[0] < number)

    def where(self, prompt_id):
        """Where prompt `prompt_id` is: "waiting", "running", "done" (in the history) or "gone"."""
        queue = self._queue()
        running, waiting = queue.get_current_queue_volatile()
        if any(item[1] == prompt_id for item in running):
            return "running"
        if any(item[1] == prompt_id for item in waiting):
            return "waiting"
        return "done" if queue.get_history(prompt_id=prompt_id) else "gone"

    def history(self, prompt_id):
        """The history entry of prompt `prompt_id`, with its "outputs" and "status"."""
        return self._queue().get_history(prompt_id=prompt_id).get(prompt_id) or {}

    def forget(self, prompt_id):
        self._queue().delete_history_item(prompt_id)

    def cancel(self, prompt_id):
        """Takes prompt `prompt_id` off the queue, or interrupts it while it runs."""
        interrupt.cancel_prompt(self._queue(), prompt_id)


class Turn:
    """A Write's turn in ComfyUI's queue: its prompt, and whether it has made room on the GPU and when it's over.
    The prompt runs on ComfyUI's worker thread."""

    def __init__(self):
        self.prompt_id = None
        self.ready, self.over = threading.Event(), threading.Event()
        self.interrupted = threading.Event()
        self.in_process_gpu = threading.Event()
        self.owns_gpu = threading.Event()
        self._lock = threading.Lock()


def _clear_learned_continuity_device_caches() -> None:
    """Flush learned-continuity GPU device caches when the module is loaded without forcing heavy imports."""
    candidates = (f"{__package__}.learned_continuity", "h3_continuity.learned_continuity") if __package__ else ("h3_continuity.learned_continuity",)
    seen_ids: set[int] = set()
    for mod_name in candidates:
        mod = sys.modules.get(mod_name)
        if mod is None or id(mod) in seen_ids:
            continue
        seen_ids.add(id(mod))
        clear_fn = getattr(mod, "clear_device_caches", None)
        if callable(clear_fn):
            clear_fn()


async def hold(write_id):
    """Runs as ComfyUI's current prompt for Write `write_id`: moves ComfyUI's models out of VRAM, then keeps later
    prompts waiting until the Write's turn is over. Cancelling the prompt interrupts it."""
    from comfy import model_management
    turn = TURNS.get(write_id)
    if turn is None:
        return
    try:
        model_management.unload_all_models()
    finally:
        _clear_learned_continuity_device_caches()
    model_management.soft_empty_cache()
    with turn._lock:
        turn.owns_gpu.set()
        turn.ready.set()
    interrupt_exc = getattr(model_management, "InterruptProcessingException", ())
    try:
        while not turn.over.is_set():
            try:
                model_management.throw_exception_if_processing_interrupted()
            except interrupt_exc:
                with turn._lock:
                    turn.interrupted.set()
                    wait_for_worker = turn.in_process_gpu.is_set()
                    if not wait_for_worker:
                        turn.owns_gpu.clear()
                if wait_for_worker:
                    deadline = time.monotonic() + IN_PROCESS_INTERRUPT_GRACE_SECONDS
                    while not turn.over.is_set() and turn.in_process_gpu.is_set():
                        if time.monotonic() >= deadline:
                            _log.warning(
                                "[H3C VRAM] H3C_StoryTurn %s interrupt grace period (%.1fs) expired while "
                                "in-process GPU worker was still active.",
                                write_id,
                                IN_PROCESS_INTERRUPT_GRACE_SECONDS,
                            )
                            break
                        await asyncio.sleep(TURN_POLL_SECONDS)
                    with turn._lock:
                        turn.owns_gpu.clear()
                raise
            await asyncio.sleep(TURN_POLL_SECONDS)
    finally:
        with turn._lock:
            turn.owns_gpu.clear()


async def take_turn(comfy, write_id, report):
    """Queues a turn for Write `write_id` behind ComfyUI's queued prompts and waits until it runs with ComfyUI's
    models out of VRAM, telling report(text) what it waits for. Returns the Turn; raises ValueError when the queue
    drops it."""
    turn = TURNS[write_id] = Turn()
    try:
        turn.prompt_id = await comfy.queue({"h3c_turn": {"class_type": TURN, "inputs": {"write": write_id}}})
        while not turn.ready.is_set():
            ahead = comfy.ahead(turn.prompt_id)
            if ahead is None:
                raise ValueError(DROPPED)
            report(f"Waiting for ComfyUI's queue ({ahead} ahead)..." if ahead else "Moving ComfyUI's models out of VRAM...")
            await asyncio.sleep(TURN_POLL_SECONDS)
    except BaseException:
        end_turn(comfy, write_id)
        raise
    return turn


def end_turn(comfy, write_id):
    """Ends Write `write_id`'s turn, letting later prompts run; a turn still waiting leaves the queue."""
    turn = TURNS.pop(write_id, None)
    if turn is None:
        return
    turn.over.set()
    if turn.prompt_id and not turn.ready.is_set():
        comfy.cancel(turn.prompt_id)


def is_turn_interrupted(turn) -> bool:
    """Return True iff `turn` has a `threading.Event` `interrupted` flag that is currently set."""
    event = getattr(turn, "interrupted", None)
    return isinstance(event, threading.Event) and event.is_set()


async def run_with_turn(turn, coro, *, poll_seconds: float | None = None):
    """Await `coro` while watching `turn.interrupted`; cancel `coro` and raise `TurnInterruptedError` on interrupt."""
    event = getattr(turn, "interrupted", None)
    if not isinstance(event, threading.Event):
        return await coro
    if event.is_set():
        if hasattr(coro, "close"):
            coro.close()
        raise TurnInterruptedError()

    interval = TURN_INTERRUPT_POLL_SECONDS if poll_seconds is None else max(0.005, float(poll_seconds))

    async def _watch_interrupted():
        while not event.is_set():
            await asyncio.sleep(interval)

    task = asyncio.create_task(coro)
    watcher = asyncio.create_task(_watch_interrupted())
    try:
        done, _pending = await asyncio.wait(
            {task, watcher},
            return_when=asyncio.FIRST_COMPLETED,
        )
        if task in done:
            watcher.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await watcher
            return task.result()

        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        except Exception:
            pass
        raise TurnInterruptedError()
    except BaseException:
        if not watcher.done():
            watcher.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await watcher
        if not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        raise


def _reason(text, status):
    return llm.provider_text(text).strip().rstrip(".") or f"it answered {status}"


def _instances(models, model):
    """The loaded LM Studio instances of `model`: every instance of the model whose key it is, or the one instance
    whose id it is."""
    found = []
    for entry in models:
        if not isinstance(entry, dict):
            continue
        loaded = entry.get("loaded_instances")
        if not isinstance(loaded, list):
            loaded = []
        ids = [item["id"] for item in loaded if isinstance(item, dict) and isinstance(item.get("id"), str)]
        if entry.get("key") == model:
            found += ids
        elif model in ids:
            found.append(model)
    return list(dict.fromkeys(found))


class _RedirectError(aiohttp.ClientError):
    """Raised when an outbound VRAM server request returns a 3xx redirect."""


async def _call(session, method, url, body=None, headers=None):
    async with session.request(method, url, json=body, headers=headers, allow_redirects=False) as response:
        if 300 <= response.status < 400:
            raise _RedirectError(f"redirect {response.status}")
        text = await response.text(errors="replace")
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    return response.status, data, text


async def _lm_studio(session, root, models, model, headers=None) -> UnloadResult:
    instances = _instances(models, model)
    if not instances:
        return UnloadResult(True, "LM Studio had already unloaded the model.", "already_unloaded")
    for instance in instances:
        status, _, text = await _call(
            session, "POST", root + "/api/v1/models/unload", {"instance_id": instance}, headers=headers
        )
        if status != 200:
            reason = "auth_refused" if status in (401, 403) else "kept_loaded"
            return UnloadResult(False, f"LM Studio kept the model loaded: {_reason(text, status)}.", reason)
    return UnloadResult(True, "LM Studio unloaded the model.", "unloaded")


async def _ollama(session, root, model, headers=None) -> UnloadResult:
    status, _, text = await _call(
        session, "POST", root + "/api/chat",
        {"model": model, "messages": [], "keep_alive": 0},
        headers=headers,
    )
    if status == 200:
        return UnloadResult(True, "Ollama unloaded the model.", "unloaded")
    reason = "auth_refused" if status in (401, 403) else "kept_loaded"
    return UnloadResult(False, f"Ollama kept the model loaded: {_reason(text, status)}.", reason)


def _unsloth_model(data):
    """The name Unsloth Studio's status gives its loaded chat model for loading and unloading it: the loadable
    identifier, else the display name. None when nothing is loaded."""
    if not isinstance(data, dict) or not data.get("active_model"):
        return None
    return data.get("model_identifier") or data["active_model"]


async def _unsloth(session, root, host, headers=None) -> UnloadResult:
    """Unloads Unsloth Studio's one loaded chat model, the one that answered Write. The unload has to name it the
    way the status does: the node's model may be an alias such as "default", and an alias leaves it loaded."""
    status, data, text = await _call(session, "GET", root + "/v1/status", headers=headers)
    if status in (401, 403):
        return UnloadResult(False, REFUSED.format(host=host), "auth_refused")
    if status != 200:
        return UnloadResult(False, f"Unsloth Studio kept the model loaded: {_reason(text, status)}.", "kept_loaded")
    loaded = _unsloth_model(data)
    if loaded is None:
        return UnloadResult(True, "Unsloth Studio had already unloaded the model.", "already_unloaded")
    status, _, text = await _call(session, "POST", root + "/v1/unload", {"model_path": loaded}, headers=headers)
    if status != 200:
        reason = "auth_refused" if status in (401, 403) else "kept_loaded"
        return UnloadResult(False, f"Unsloth Studio kept the model loaded: {_reason(text, status)}.", reason)
    status, data, _ = await _call(session, "GET", root + "/v1/status", headers=headers)
    if status == 200 and _unsloth_model(data) == loaded:
        return UnloadResult(False, "Unsloth Studio answered the unload but still has the model loaded.", "kept_loaded")
    status, data, _ = await _call(session, "GET", root + "/api/settings/openai-auto-switch", headers=headers)
    if status == 200 and isinstance(data, dict) and data.get("enabled") is False:
        return UnloadResult(
            True,
            ("Unsloth Studio unloaded the model. Its Model auto-switch is off, so load the model again in Unsloth "
             "Studio before the next Write, or turn auto-switch on in Settings > API."),
            "unloaded",
        )
    return UnloadResult(True, "Unsloth Studio unloaded the model.", "unloaded")


async def _unload(session, root, host, model, headers=None) -> UnloadResult:
    status, data, _ = await _call(session, "GET", root + "/api/health", headers=headers)
    if status in (401, 403):
        return UnloadResult(False, REFUSED.format(host=host), "auth_refused")
    if status == 200 and isinstance(data, dict) and data.get("service") == "Unsloth UI Backend":
        return await _unsloth(session, root, host, headers=headers)
    if status == 200 and isinstance(data, dict) and data.get("service") == "strata":
        status, data, text = await _call(session, "GET", root + "/v1/status", headers=headers)
        if status != 200 or not isinstance(data, dict):
            reason = "auth_refused" if status in (401, 403) else "kept_loaded"
            return UnloadResult(False, f"Strata kept the model loaded: {_reason(text, status)}.", reason)
        if data.get("loaded") is False:
            return UnloadResult(True, "Strata had already unloaded the model.", "already_unloaded")
        status, _, text = await _call(session, "POST", root + "/v1/unload", {"model": data.get("model")}, headers=headers)
        if status != 200:
            reason = "auth_refused" if status in (401, 403) else "kept_loaded"
            return UnloadResult(False, f"Strata kept the model loaded: {_reason(text, status)}.", reason)
        status, data, _ = await _call(session, "GET", root + "/v1/status", headers=headers)
        if status == 200 and isinstance(data, dict) and data.get("loaded") is False:
            return UnloadResult(True, "Strata unloaded the model; the next request loads it again.", "unloaded")
        return UnloadResult(False, "Strata answered the unload but did not confirm the model was unloaded.", "unconfirmed")
    status, data, _ = await _call(session, "GET", root + "/api/v1/models", headers=headers)
    if status in (401, 403):
        return UnloadResult(False, REFUSED.format(host=host), "auth_refused")
    if status == 200 and isinstance(data, dict) and isinstance(data.get("models"), list):
        return await _lm_studio(session, root, data["models"], model, headers=headers)
    status, data, _ = await _call(session, "GET", root + "/api/version", headers=headers)
    if status in (401, 403):
        return UnloadResult(False, REFUSED.format(host=host), "auth_refused")
    if status == 200 and isinstance(data, dict) and isinstance(data.get("version"), str):
        return await _ollama(session, root, model, headers=headers)
    return UnloadResult(False, UNKNOWN.format(host=host), "unknown_server")


async def unload_with_status(base_url, model, key=None, timeout=UNLOAD_SECONDS) -> UnloadResult:
    """Asks Strata, Unsloth Studio, LM Studio or Ollama at the root of `base_url` to unload the model Write used.
    Returns a structured `UnloadResult` whose `message` is scrubbed of `key`."""
    host = story_keys.validate_outbound_url(base_url, resolve_dns=False)
    root = f"{urlsplit(base_url.strip()).scheme.lower()}://{host}"
    headers = {"Authorization": f"Bearer {key}"} if key else None
    try:
        async with story_keys.outbound_connector() as connector:
            async with aiohttp.ClientSession(
                connector=connector,
                connector_owner=False,
                timeout=aiohttp.ClientTimeout(total=timeout),
            ) as session:
                result = await _unload(session, root, host, model, headers=headers)
    except _RedirectError:
        result = UnloadResult(False, f"{host} redirected the request, so the model may still be loaded.", "redirect")
    except TimeoutError:
        result = UnloadResult(False, SILENT.format(host=host), "timeout")
    except (ValueError, aiohttp.ClientError):
        result = UnloadResult(False, SILENT.format(host=host), "transport_error")
    return UnloadResult(result.unloaded, llm.scrub(result.message, key), result.reason)


async def unload(base_url, model, key=None, timeout=UNLOAD_SECONDS) -> str:
    """Asks Strata, Unsloth Studio, LM Studio or Ollama at the root of `base_url` to unload the model Write used: `model`,
    or on Unsloth Studio the chat model it has loaded. Returns one sentence saying what happened, without the key.
    Failures are sentences too; each request may take `timeout` seconds."""
    result = await unload_with_status(base_url, model, key=key, timeout=timeout)
    return result.message


_DEFAULT_UNLOAD_WITH_STATUS = unload_with_status
_DEFAULT_UNLOAD = unload


def _ollama_names_match(requested: str, running: str) -> bool:
    def _norm(name: str) -> str:
        s = str(name or "").strip().lower()
        return s if ":" in s else f"{s}:latest"

    return bool(requested and running) and _norm(requested) == _norm(running)


async def is_server_loaded(resident: ResidentLLM, timeout: float = STATUS_SECONDS) -> bool | None:
    """Probe Unsloth Studio, Strata, LM Studio, or Ollama (/api/ps) for whether `resident` is loaded."""
    host = story_keys.validate_outbound_url(resident.base_url, resolve_dns=False)
    scheme = urlsplit(resident.base_url.strip()).scheme.lower()
    if not scheme or not host:
        return None
    root = f"{scheme}://{host}"
    headers = {"Authorization": f"Bearer {resident.key}"} if resident.key else None
    try:
        async with story_keys.outbound_connector() as connector:
            async with aiohttp.ClientSession(
                connector=connector,
                connector_owner=False,
                timeout=aiohttp.ClientTimeout(total=timeout),
            ) as session:
                status, data, _ = await _call(session, "GET", root + "/api/health", headers=headers)
                if status in (401, 403):
                    return None
                if status == 200 and isinstance(data, dict):
                    service = data.get("service")
                    if service == "Unsloth UI Backend":
                        st, sdata, _ = await _call(session, "GET", root + "/v1/status", headers=headers)
                        if st != 200 or not isinstance(sdata, dict):
                            return None
                        return _unsloth_model(sdata) is not None
                    if service == "strata":
                        st, sdata, _ = await _call(session, "GET", root + "/v1/status", headers=headers)
                        if st != 200 or not isinstance(sdata, dict):
                            return None
                        loaded = sdata.get("loaded")
                        return loaded if isinstance(loaded, bool) else None

                status, data, _ = await _call(session, "GET", root + "/api/v1/models", headers=headers)
                if status in (401, 403):
                    return None
                if status == 200 and isinstance(data, dict) and isinstance(data.get("models"), list):
                    return bool(_instances(data["models"], resident.model))

                status, data, _ = await _call(session, "GET", root + "/api/version", headers=headers)
                if status in (401, 403):
                    return None
                if status == 200 and isinstance(data, dict) and isinstance(data.get("version"), str):
                    st, ps, _ = await _call(session, "GET", root + "/api/ps", headers=headers)
                    if st != 200 or not isinstance(ps, dict) or not isinstance(ps.get("models"), list):
                        return None
                    for entry in ps["models"]:
                        if not isinstance(entry, dict):
                            continue
                        running_name = entry.get("name") or entry.get("model") or ""
                        size_vram = entry.get("size_vram")
                        vram_bytes = 1 if size_vram is None else size_vram
                        if _ollama_names_match(resident.model, running_name) and vram_bytes > 0:
                            return True
                    return False
    except (TimeoutError, ValueError, aiohttp.ClientError, OSError):
        return None
    return None


def enqueue_release_gate_if_needed(
    server,
    target_prompt_id: str,
    prompt: dict,
    *,
    outputs_to_execute=None,
    gate_number: float | None = None,
    assigned_number: int | float | None = None,
) -> str | None:
    """Synchronously enqueue an H3C_ReleaseLocalAI gate ahead of a GPU prompt when a local LLM is resident/active."""
    if get_resident() is None and not has_active_local_ai():
        return None
    if not isinstance(prompt, dict) or not prompt:
        return None
    try:
        import nodes

        if RELEASE not in (getattr(nodes, "NODE_CLASS_MAPPINGS", None) or {}):
            return None
    except (ImportError, AttributeError, TypeError, RuntimeError) as exc:
        _log.warning("[H3C VRAM] Unable to verify %s node registration; skipping release gate: %s", RELEASE, exc)
        return None

    estimate = vram_fit.estimate_prompt_vram(prompt, partial_execution_targets=outputs_to_execute)
    if not estimate.needs_gpu:
        return None

    running, waiting = server.prompt_queue.get_current_queue_volatile()
    if not running and not waiting and not has_active_local_ai():
        should_unload, _ = vram_fit.should_unload_local_llm(prompt, estimate=estimate)
        if not should_unload:
            return None

    if gate_number is None:
        base_number = assigned_number if assigned_number is not None else server.number
        gate_number = float(base_number) - 0.5

    now = time.monotonic()
    release_id = str(uuid.uuid4())
    gate_prompt_id = str(uuid.uuid4())
    with _STATE_LOCK:
        stale = [rid for rid, req in RELEASES.items() if now - req.created_at > _RELEASES_TTL_SECONDS]
        for rid in stale:
            RELEASES.pop(rid, None)
        RELEASES[release_id] = ReleaseRequest(
            target_prompt_id=target_prompt_id,
            gate_prompt_id=gate_prompt_id,
            estimate=estimate,
            created_at=now,
        )

    gate_prompt = {"h3c_release": {"class_type": RELEASE, "inputs": {"release_id": release_id}}}
    server.prompt_queue.put((
        gate_number,
        gate_prompt_id,
        gate_prompt,
        {"create_time": int(time.time() * 1000)},
        ["h3c_release"],
        {},
    ))
    return gate_prompt_id


def on_prompt_handler(json_data: dict) -> dict:
    """ComfyUI PromptServer on_prompt hook scheduling H3C_ReleaseLocalAI ahead of GPU prompts."""
    if not isinstance(json_data, dict):
        return json_data
    if _suppress_prompt_hook.get():
        return json_data
    if get_resident() is None and not has_active_local_ai():
        return json_data
    try:
        from .timeline_api import native_queue

        if native_queue._internal_validation.get():
            return json_data
    except (ImportError, AttributeError, RuntimeError) as exc:
        _log.warning("[H3C VRAM] Unable to check internal validation flag in on_prompt_handler: %s", exc)

    prompt = json_data.get("prompt")
    if not isinstance(prompt, dict) or not prompt:
        return json_data

    client_prompt_id = json_data.get("prompt_id")
    if client_prompt_id is None:
        target_prompt_id = str(uuid.uuid4())
        minted = True
    else:
        if not isinstance(client_prompt_id, str):
            return json_data
        try:
            if str(uuid.UUID(client_prompt_id)) != client_prompt_id:
                return json_data
        except ValueError:
            return json_data
        target_prompt_id = client_prompt_id
        minted = False

    try:
        from server import PromptServer

        server = PromptServer.instance
    except (ImportError, AttributeError, RuntimeError) as exc:
        _log.warning("[H3C VRAM] PromptServer.instance unavailable in on_prompt_handler; skipping release gate: %s", exc)
        return json_data
    if server is None:
        return json_data

    if "number" in json_data:
        raw_number = json_data["number"]
        if isinstance(raw_number, bool):
            return json_data
        try:
            gate_number = float(raw_number) - 1e-4
        except (TypeError, ValueError):
            return json_data
        if not math.isfinite(gate_number):
            return json_data
    elif bool(json_data.get("front")):
        gate_number = -float(server.number) - 0.5
    else:
        gate_number = float(server.number) - 0.5

    gate_id = enqueue_release_gate_if_needed(
        server,
        target_prompt_id,
        prompt,
        outputs_to_execute=json_data.get("partial_execution_targets"),
        gate_number=gate_number,
    )
    if minted and gate_id is not None:
        json_data["prompt_id"] = target_prompt_id
    return json_data


def register_prompt_hook(server) -> bool:
    """Idempotently register `on_prompt_handler` on `server`."""
    if server is None or not hasattr(server, "add_on_prompt_handler"):
        return False
    if getattr(server, "_h3c_local_vram_hook", False):
        return False
    server.add_on_prompt_handler(on_prompt_handler)
    server._h3c_local_vram_hook = True
    return True


def _schedule_history_cleanup(gate_prompt_id: str) -> None:
    try:
        from server import PromptServer

        server = PromptServer.instance
        if server is None:
            return
        loop = getattr(server, "loop", None)
        queue = getattr(server, "prompt_queue", None)
        if loop is None or queue is None:
            return
        loop.call_soon_threadsafe(loop.call_later, 1.0, queue.delete_history_item, gate_prompt_id)
    except (ImportError, AttributeError, RuntimeError, TypeError) as exc:
        _log.debug("[H3C VRAM] Failed to schedule release gate history cleanup for %s: %s", gate_prompt_id, exc)


def _throw_if_interrupted() -> None:
    from comfy import model_management

    model_management.throw_exception_if_processing_interrupted()


def _interrupt_exception_type():
    try:
        from comfy import model_management

        return model_management.InterruptProcessingException
    except (ImportError, AttributeError) as exc:
        _log.debug("[H3C VRAM] ComfyUI InterruptProcessingException unavailable: %s", exc)
        return ()


async def _perform_release(reason: str, *, interruptible: bool) -> bool:
    """Serialize local LLM unloads across prompt_worker and aiohttp without duplicate HTTP calls."""
    global _RELEASE_DONE
    interrupt_exc = _interrupt_exception_type()

    while True:
        with _STATE_LOCK:
            if _RELEASE_DONE is None:
                if _RESIDENT is None:
                    return False
                done = threading.Event()
                _RELEASE_DONE = done
                break
            in_flight = _RELEASE_DONE

        while not in_flight.is_set():
            if interruptible:
                _throw_if_interrupted()
            await asyncio.sleep(RELEASE_WAIT_POLL_SECONDS)

    try:
        while not _AI_IDLE.is_set():
            if interruptible:
                _throw_if_interrupted()
            await asyncio.sleep(TURN_POLL_SECONDS)

        resident = get_resident()
        if resident is None:
            return False

        try:
            loaded = await is_server_loaded(resident)
            if loaded is False:
                clear_resident(resident)
                _log.info("[H3C VRAM] Local AI (%s) already unloaded; skipping.", resident.model)
                return False

            if interruptible:
                _throw_if_interrupted()

            if unload_with_status is not _DEFAULT_UNLOAD_WITH_STATUS or unload is _DEFAULT_UNLOAD:
                result = await unload_with_status(resident.base_url, resident.model, resident.key)
            else:
                raw = await unload(resident.base_url, resident.model, resident.key)
                if isinstance(raw, UnloadResult):
                    result = raw
                else:
                    result = UnloadResult(True, llm.scrub(str(raw or ""), resident.key), "unloaded")

            scrubbed_message = llm.scrub(str(result.message or ""), resident.key)
            if result.unloaded:
                clear_resident(resident)
                _log.info("[H3C VRAM] %s (%s)", scrubbed_message, reason)
                return True

            _log.warning(
                "[H3C VRAM] Failed to unload local AI (%s on %s, reason=%s): %s (%s)",
                resident.model,
                resident.host,
                result.reason,
                scrubbed_message,
                reason,
            )
            return False
        except interrupt_exc:
            raise
        except Exception as exc:
            _log.warning(
                "[H3C VRAM] Failed to unload local AI (%s on %s): %s",
                resident.model,
                resident.host,
                llm.scrub(str(exc), resident.key),
            )
            return False
    finally:
        with _STATE_LOCK:
            if _RELEASE_DONE is done:
                _RELEASE_DONE = None
            done.set()


async def release_for_gate(release_id: str) -> None:
    """Execute on ComfyUI's prompt_worker immediately before a target GPU prompt."""
    with _STATE_LOCK:
        req = RELEASES.pop(release_id, None)
    if req is None:
        return

    queue = None
    target_seen = False
    waiting_for_ai_idle = False
    interrupt_exc = _interrupt_exception_type()
    try:
        from server import PromptServer

        queue = PromptServer.instance.prompt_queue
        deadline = req.created_at + TARGET_APPEAR_GRACE_SECONDS
        while True:
            running, waiting = queue.get_current_queue_volatile()
            if any(item[1] == req.target_prompt_id for item in running) or any(
                item[1] == req.target_prompt_id for item in waiting
            ):
                target_seen = True
                break
            if queue.get_history(prompt_id=req.target_prompt_id):
                return
            if time.monotonic() >= deadline:
                _log.debug("[H3C VRAM] Skipping release gate %s; target %s not queued.", release_id, req.target_prompt_id)
                return
            _throw_if_interrupted()
            await asyncio.sleep(TARGET_POLL_SECONDS)

        waiting_for_ai_idle = True
        while not _AI_IDLE.is_set():
            _throw_if_interrupted()
            await asyncio.sleep(TURN_POLL_SECONDS)
        waiting_for_ai_idle = False

        _throw_if_interrupted()

        if get_resident() is None:
            return

        should_unload, reason = vram_fit.should_unload_local_llm(None, estimate=req.estimate)
        if not should_unload:
            _log.info("[H3C VRAM] Keeping local AI loaded before %s: %s", req.target_prompt_id, reason)
            return

        await _perform_release(reason=reason, interruptible=True)
        _throw_if_interrupted()
    except interrupt_exc:
        if waiting_for_ai_idle or not _AI_IDLE.is_set():
            aborted = _abort_active_fast_local_ai()
            if aborted:
                _log.info(
                    "[H3C VRAM] Release gate %s interrupted while waiting for local AI; signalled %d fast-path handle(s).",
                    release_id,
                    aborted,
                )
        try:
            cancel_queue = queue
            if cancel_queue is None:
                from server import PromptServer

                server = PromptServer.instance
                cancel_queue = getattr(server, "prompt_queue", None) if server is not None else None
            result = interrupt.cancel_prompt(cancel_queue, req.target_prompt_id)
            if result.removed or result.interrupted:
                _log.info(
                    "[H3C VRAM] Release gate %s interrupted; cancelled target prompt %s (removed=%s, interrupted=%s).",
                    release_id,
                    req.target_prompt_id,
                    result.removed,
                    result.interrupted,
                )
            elif not target_seen:
                _log.warning(
                    "[H3C VRAM] Release gate %s interrupted before target prompt %s entered the queue; "
                    "cancel_prompt did not find it (may have failed validation, already been cancelled, or arrive late).",
                    release_id,
                    req.target_prompt_id,
                )
            else:
                _log.warning(
                    "[H3C VRAM] Release gate %s interrupted; target prompt %s was not found in queue for cancellation.",
                    release_id,
                    req.target_prompt_id,
                )
        except Exception as exc:
            _log.warning(
                "[H3C VRAM] Release gate %s interrupted; failed to cancel target prompt %s: %s",
                release_id,
                req.target_prompt_id,
                exc,
            )
        raise
    finally:
        _schedule_history_cleanup(req.gate_prompt_id)


async def release_if_needed(
    prompt_dict=None,
    *,
    partial_execution_targets=None,
    force: bool = False,
    reason: str | None = None,
    comfy=None,
) -> bool:
    """Release a resident local LLM from aiohttp (model switch or off-queue VL fallback)."""
    if get_resident() is None and not is_releasing():
        return False
    if not force:
        comfy_busy = False
        try:
            comfy_busy = bool((comfy or Comfy()).busy())
        except (ImportError, AttributeError, RuntimeError, TypeError, ValueError, OSError) as exc:
            _log.warning("[H3C VRAM] ComfyUI busy check failed; assuming busy: %s", exc)
            comfy_busy = True
        if comfy_busy:
            should_unload = True
            fit_reason = "unload (ComfyUI busy)"
        else:
            should_unload, fit_reason = vram_fit.should_unload_local_llm(
                prompt_dict, partial_execution_targets=partial_execution_targets
            )
        if not should_unload:
            return False
        reason = reason or fit_reason
    return await _perform_release(reason=reason or "forced release", interruptible=False)
