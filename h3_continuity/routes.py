"""HTTP routes: H3 Timeline status/takes/stills, H3 Story Writer jobs & AI settings, and unified project store."""

import asyncio
import atexit
import functools
import hashlib
import inspect
import json
import logging
import os
import re
import sqlite3
import stat
import tempfile
import threading
import weakref
from concurrent.futures import ThreadPoolExecutor

import av
from aiohttp import web

from . import (
    audio_tracks,
    cast_library,
    dataset_export,
    delivery_queue,
    diagnostics,
    field_assist,
    generation_history,
    imported_videos,
    library_service,
    llm,
    nodes as continuity,
    project_archive,
    project_store,
    prompt_fields,
    prompt_presets,
    prompt_spec,
    reference_assets,
    refmods,
    sample_sequence,
    still_prompt_preparation,
    stills,
    store,
    story_backend,
    story_bible,
    story_keys,
    story_templates,
    story_vram,
    story_writer,
    studio_batches,
    studio_db,
    takes,
    timeline_prepare as preparation,
    visual_boxes,
    vram_fit,
    weights_manifest,
)
from .timeline_api.contracts import APIError

logger = logging.getLogger(__name__)


def _storage_error_response(error: Exception, *, route: str = "") -> web.Response:
    classified = (
        error
        if isinstance(error, studio_db.StudioStorageError)
        else studio_db.classify_sqlite_error(error)
    )
    if classified.retryable:
        logger.warning(
            "Studio storage busy on %s (%s): %s",
            route or "route",
            classified.code,
            classified.detail or repr(error),
        )
    else:
        logger.exception(
            "Studio storage error on %s (%s): %s",
            route or "route",
            classified.code,
            classified.detail or repr(error),
        )
    headers = {}
    if classified.retryable:
        retry_after = classified.retry_after if classified.retry_after is not None else 1
        headers["Retry-After"] = str(retry_after)
    return web.json_response(
        classified.to_payload(),
        status=classified.status,
        headers=headers or None,
    )

# Dedicated bounded executors isolate heavy sequence operations from fast routes and ComfyUI's default pool.
_SEQUENCE_EXECUTOR = ThreadPoolExecutor(max_workers=6, thread_name_prefix="h3c-seq")
_FAST_EXECUTOR = ThreadPoolExecutor(max_workers=8, thread_name_prefix="h3c-fast")
_PROXY_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="h3c-proxy")
_INFLIGHT_BY_LOOP = weakref.WeakKeyDictionary()


def _shutdown_executors(*, wait=False):
    for executor in (_SEQUENCE_EXECUTOR, _FAST_EXECUTOR, _PROXY_EXECUTOR):
        try:
            executor.shutdown(wait=wait)
        except Exception:
            pass


atexit.register(_shutdown_executors, wait=False)


def _accepts_kwarg(fn, name):
    target = fn.side_effect if callable(getattr(fn, "side_effect", None)) else fn
    try:
        params = inspect.signature(target).parameters
    except (TypeError, ValueError):
        return False
    return name in params or any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())


def _run(executor, fn, *args, **kwargs):
    loop = asyncio.get_running_loop()
    call = functools.partial(fn, *args, **kwargs) if (args or kwargs) else fn
    return loop.run_in_executor(executor, call)


async def _run_cancellable(executor, fn, *args, **kwargs):
    loop = asyncio.get_running_loop()
    cancelled = threading.Event()
    call = functools.partial(fn, *args, cancelled=cancelled, **kwargs)
    fut = loop.run_in_executor(executor, call)
    try:
        return await fut
    except asyncio.CancelledError:
        cancelled.set()
        fut.cancel()
        raise


class _InFlight:
    __slots__ = ("task", "cancelled", "waiters")

    def __init__(self, task, cancelled):
        self.task = task
        self.cancelled = cancelled
        self.waiters = 0


def _body_key(kind, body):
    try:
        raw = json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError):
        return None
    return (kind, hashlib.sha256(raw).hexdigest())


async def _single_flight(kind, body, executor, fn):
    """Coalesce concurrent identical in-flight requests on the same event loop without caching completed results."""
    key = _body_key(kind, body) if isinstance(body, dict) else None
    if key is None:
        return await _run_cancellable(executor, fn, body)
    loop = asyncio.get_running_loop()
    table = _INFLIGHT_BY_LOOP.get(loop)
    if table is None:
        table = {}
        _INFLIGHT_BY_LOOP[loop] = table
    entry = table.get(key)
    if entry is None or entry.task.done():
        cancelled = threading.Event()
        call = functools.partial(fn, body, cancelled=cancelled)

        async def _execute():
            fut = loop.run_in_executor(executor, call)
            try:
                return await fut
            except (asyncio.CancelledError, takes.RequestCancelled):
                cancelled.set()
                fut.cancel()
                raise asyncio.CancelledError()
            finally:
                if table.get(key) is entry:
                    table.pop(key, None)

        task = loop.create_task(_execute())
        task.add_done_callback(lambda t: None if t.cancelled() else t.exception())
        entry = _InFlight(task, cancelled)
        table[key] = entry
    entry.waiters += 1
    try:
        return await asyncio.shield(entry.task)
    except asyncio.CancelledError:
        entry.waiters -= 1
        if entry.waiters <= 0:
            entry.cancelled.set()
            entry.task.cancel()
            if table.get(key) is entry:
                table.pop(key, None)
        raise
    except BaseException:
        entry.waiters -= 1
        raise
    else:
        entry.waiters -= 1

STATUS_ROUTE = "/h3c/timeline/status"
TIMELINE_PROXY_ROUTE = "/h3c/timeline/proxy"
IMPORT_VIDEO_ROUTE = "/h3c/timeline/import-video"
SAMPLE_SEQUENCE_ROUTE = "/h3c/timeline/sample-sequence"
VIDEO_BUILD_ROUTE = "/h3c/timeline/video/build"
DELIVERY_QUEUE_JOBS_ROUTE = "/h3c/timeline/delivery-queue/jobs"
DELIVERY_QUEUE_START_ROUTE = "/h3c/timeline/delivery-queue/start"
DELIVERY_QUEUE_CANCEL_ROUTE = "/h3c/timeline/delivery-queue/jobs/{id}/cancel"
DELIVERY_QUEUE_RETRY_ROUTE = "/h3c/timeline/delivery-queue/jobs/{id}/retry"
EXPORT_STEMS_ROUTE = "/h3c/timeline/export/stems"
EXPORT_INTERCHANGE_ROUTE = "/h3c/timeline/export/interchange"
EXPORT_SUBTITLES_ROUTE = "/h3c/timeline/export/subtitles"
IMPORT_SUBTITLES_ROUTE = "/h3c/timeline/import/subtitles"
REGENERATION_ROUTE = "/h3c/timeline/regeneration"
BATCH_PLAN_ROUTE = "/h3c/timeline/batch-plan"
BATCHES_ROUTE = "/h3c/timeline/batches"
BATCH_ROUTE = "/h3c/timeline/batches/{id}"
BATCH_PAUSE_ROUTE = "/h3c/timeline/batches/{id}/pause"
BATCH_RESUME_ROUTE = "/h3c/timeline/batches/{id}/resume"
BATCH_CANCEL_ROUTE = "/h3c/timeline/batches/{id}/cancel"
FLATTEN_ROUTE = "/h3c/timeline/flatten"
EXPORT_NLE_ROUTE = "/h3c/timeline/export-nle"
IDENTITY_MATRIX_ROUTE = "/h3c/timeline/identity-matrix"
CONTINUOUS_EXPORT_PREFLIGHT_ROUTE = "/h3c/timeline/continuous-export/preflight"
VRAM_ESTIMATE_ROUTE = "/h3c/timeline/vram/estimate"
VRAM_RELEASE_LLM_ROUTE = "/h3c/timeline/vram/release-llm"
TAKES_ROUTE = "/h3c/timeline/takes"
USE_TAKE_ROUTE = "/h3c/timeline/takes/use"
CLEAR_TAKE_ROUTE = "/h3c/timeline/takes/clear"
RECONCILE_TAKES_ROUTE = "/h3c/timeline/takes/reconcile"
DELETE_TAKES_ROUTE = "/h3c/timeline/takes/delete"
RATE_TAKE_ROUTE = "/h3c/timeline/takes/rate"
GENERATIONS_HISTORY_ROUTE = "/h3c/timeline/generations/history"
PREPARE_ROUTE = "/h3c/timeline/prepare"
INSTRUCTIONS_ROUTE = "/h3c/timeline/instructions"
BIBLE_ROUTE = "/h3c/timeline/bible"
OUTLINE_ROUTE = "/h3c/story/outline"
EXPAND_ROUTE = "/h3c/story/expand"
RIPPLE_ROUTE = "/h3c/story/ripple"
WRITE_ROUTE = "/h3c/story/write"
CAST_ROUTE = "/h3c/story/cast"
CHUNK_EDIT_ROUTE = "/h3c/story/chunk-edit"
BRIDGE_DRAFT_ROUTE = "/h3c/story/bridge-draft"
CHECK_ROUTE = "/h3c/story/check"
JOB_ROUTE = "/h3c/story/job"
CANCEL_ROUTE = "/h3c/story/cancel"
KEY_ROUTE = "/h3c/story/key"
KEYS_ROUTE = "/h3c/story/keys"
STORY_SETTINGS_ROUTE = "/h3c/story/settings"
TEMPLATES_ROUTE = "/h3c/story/templates"
FIELD_ASSIST_ROUTE = "/h3c/prompt/field-assist"
BLOCK_ASSIST_ROUTE = "/h3c/prompt/block-assist"
CONVERT_PROMPT_ROUTE = "/h3c/prompts/convert"
PROMPT_PRESETS_ROUTE = "/h3c/prompt-presets"
PROMPT_PRESET_ITEM_ROUTE = "/h3c/prompt-presets/{id}"
PROMPT_PRESET_APPLY_ROUTE = "/h3c/prompt-presets/apply"
PROMPT_PRESET_MEDIA_ROUTE = "/h3c/prompt-presets/{id}/media/{filename}"
CAST_ASSETS_ROUTE = "/h3c/cast-assets"
CAST_ASSET_ITEM_ROUTE = "/h3c/cast-assets/{id}"
CAST_ASSET_IMPORT_ROUTE = "/h3c/cast-assets/import"
CAST_ASSET_MEDIA_ROUTE = "/h3c/cast-assets/{id}/media/{filename}"
MASK_FROM_BOXES_ROUTE = "/h3c/patches/mask-from-boxes"


async def prompt_field_view(request):
    try:
        return web.json_response(await _run(_FAST_EXECUTOR, prompt_fields.request, await _object(request) or {}))
    except (ValueError, TypeError) as error:
        return web.json_response({'error': str(error)}, status=400)


def _resolve_convert_source(body: dict) -> tuple[str, str, str]:
    """Resolve `(prompt_text, allowed_context, shared_prompt)` from a `/h3c/prompts/convert` request body."""
    raw_prompt = body.get("prompt")
    allowed_context = body.get("allowed_context") or ""
    if not isinstance(allowed_context, str):
        raise ValueError("allowed_context must be a string.")
    shared_prompt = body.get("shared_prompt") or ""
    if not isinstance(shared_prompt, str):
        raise ValueError("shared_prompt must be a string.")

    if raw_prompt is not None:
        if not isinstance(raw_prompt, str):
            raise ValueError("prompt must be a string.")
        return raw_prompt, allowed_context, shared_prompt

    raw_timeline = body.get("timeline")
    if isinstance(raw_timeline, str):
        try:
            line = json.loads(raw_timeline)
        except json.JSONDecodeError as err:
            raise ValueError("timeline must be valid JSON.") from err
    elif isinstance(raw_timeline, dict):
        line = raw_timeline
    else:
        raise ValueError("Give a prompt, or a timeline with a clip (and optional layer).")

    if not isinstance(line, dict):
        raise ValueError("timeline must be a JSON object.")
    if not shared_prompt and isinstance(line.get("prompt"), str):
        shared_prompt = line["prompt"]
    boxes = [b for b in (line.get("boxes") or []) if isinstance(b, dict)]
    target_box = body.get("box") if body.get("box") is not None else body.get("box_id")
    clip = next((b for b in boxes if b.get("id") == target_box), None)
    target_layer = body.get("layer") if body.get("layer") is not None else body.get("layer_id")
    if clip is not None and target_layer is not None:
        clip = next(
            (lyr for lyr in (clip.get("layers") or []) if isinstance(lyr, dict) and lyr.get("id") == target_layer),
            None,
        )
    if clip is None:
        raise ValueError("Choose a clip, and optionally one of its layers, from this Timeline.")
    return str(clip.get("prompt") or ""), allowed_context, shared_prompt


def _convert_prompt_deterministic(
    prompt_text: str,
    *,
    advanced: bool | None,
    tags: list[dict],
    carry_ms: int,
    allowed_context: str,
    shared_prompt: str,
) -> dict:
    res = prompt_spec.raw_to_prompt_spec(prompt_text, advanced=advanced, tags=tags, carry_ms=carry_ms)
    if allowed_context or shared_prompt:
        res["warnings"] = prompt_spec.lint_prompt_spec(
            res["prompt_spec"],
            allowed_context=allowed_context,
            shared_prompt=shared_prompt,
        )
    return {"ok": True, "mode": "deterministic", **res}


async def prompt_convert(request):
    body = await _object(request)
    if body is None:
        return web.json_response({"ok": False, "error": "The prompt convert request is not a JSON object."}, status=400)
    try:
        mode = body.get("mode", "deterministic")
        if mode is None:
            mode = "deterministic"
        if not isinstance(mode, str) or mode not in ("deterministic", "ai"):
            raise ValueError("mode must be 'deterministic' or 'ai'.")

        advanced = body.get("advanced", None)
        if advanced is not None and not isinstance(advanced, bool):
            raise ValueError("advanced must be a boolean or null.")

        tags = body.get("tags") or []
        if not isinstance(tags, list) or any(not isinstance(t, dict) for t in tags):
            raise ValueError("tags must be a list of objects.")

        raw_carry = body.get("carry_ms", 0)
        if raw_carry is None:
            carry_ms = 0
        elif isinstance(raw_carry, bool) or not isinstance(raw_carry, int) or raw_carry < 0:
            raise ValueError("carry_ms must be a non-negative integer.")
        else:
            carry_ms = raw_carry

        prompt_text, allowed_context, shared_prompt = _resolve_convert_source(body)
        if mode == "deterministic":
            result = await _run(
                _FAST_EXECUTOR,
                _convert_prompt_deterministic,
                prompt_text,
                advanced=advanced,
                tags=tags,
                carry_ms=carry_ms,
                allowed_context=allowed_context,
                shared_prompt=shared_prompt,
            )
            return web.json_response(result)

        snapshot = await _run(_FAST_EXECUTOR, story_writer._resolve_snapshot_from_body, body)
        backend_ctx = {
            "snapshot": snapshot,
            "timeline_id": body.get("timeline_id"),
            "settings": body.get("settings") if isinstance(body.get("settings"), dict) else None,
            "sequence": body.get("sequence"),
            "comfy": story_writer.WRITER_JOBS.comfy,
        }
        result = await story_writer.convert_prompt_with_ai(
            prompt_text,
            advanced=advanced,
            tags=tags,
            carry_ms=carry_ms,
            allowed_context=allowed_context,
            shared_prompt=shared_prompt,
            backend_ctx=backend_ctx,
        )
        return web.json_response(result)
    except (ValueError, TypeError, KeyError, OSError, llm.ChatError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def timeline_status(request):
    try:
        body = await request.json()
    except ValueError:
        return web.json_response({"ok": False, "error": "H3 Timeline: the status request is not JSON"})
    return web.json_response(await _single_flight("status", body, _SEQUENCE_EXECUTOR, takes.status))


_BOX_ID_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,128}$")


def _cleanup_import_upload_temp(tmp_path):
    if not tmp_path:
        return
    try:
        os.unlink(tmp_path)
    except OSError:
        pass


def _open_import_upload_temp(stage_dir):
    os.makedirs(stage_dir, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=stage_dir, prefix=".import_upload_", suffix=".tmp")
    try:
        out_f = os.fdopen(fd, "wb")
    except BaseException:
        try:
            os.close(fd)
        except OSError:
            pass
        _cleanup_import_upload_temp(tmp_path)
        raise
    return out_f, tmp_path


_IMPORT_VIDEO_TEXT_FIELD_MAX_BYTES = 4096


def _format_upload_limit(max_bytes: int) -> str:
    if max_bytes >= 1024 * 1024 and max_bytes % (1024 * 1024) == 0:
        return f"{max_bytes // (1024 * 1024)} MB"
    return f"{max_bytes} bytes"


async def timeline_import_video(request):
    """Stream a multipart video upload to disk and ingest it CPU-only as an imported Timeline clip."""
    tmp_path = None
    try:
        if request.content_type != "multipart/form-data":
            raise ValueError("H3 Timeline: the video import must be multipart/form-data")
        reader = await request.multipart()
        sequence = ""
        box_id = ""
        filename = ""
        seed = 0
        saw_video = False
        total_bytes = 0
        total_upload_bytes = 0
        max_bytes = int(imported_videos.IMPORT_MAX_BYTES)

        async def _read_text_field(part) -> str:
            nonlocal total_upload_bytes
            remaining = max_bytes - total_upload_bytes
            if remaining <= 0:
                probe = await part.read_chunk(1024)
                if probe:
                    total_upload_bytes += len(probe)
                    raise _MultipartFieldTooLargeError(
                        f"H3 Timeline: imported video exceeds maximum size of {_format_upload_limit(max_bytes)}."
                    )
                return ""
            field_limit = min(_IMPORT_VIDEO_TEXT_FIELD_MAX_BYTES, remaining)
            try:
                raw = await _read_multipart_field_bounded(
                    part,
                    field_limit,
                    chunk_size=min(1024, field_limit),
                    label=f"{part.name} field",
                )
            except _MultipartFieldTooLargeError:
                if remaining < _IMPORT_VIDEO_TEXT_FIELD_MAX_BYTES:
                    raise _MultipartFieldTooLargeError(
                        f"H3 Timeline: imported video exceeds maximum size of {_format_upload_limit(max_bytes)}."
                    ) from None
                raise
            total_upload_bytes += len(raw)
            try:
                return raw.decode("utf-8").strip()
            except UnicodeDecodeError as exc:
                raise ValueError(f"H3 Timeline: {part.name} field must be valid UTF-8 text") from exc

        while True:
            field = await reader.next()
            if field is None:
                break
            if field.name == "sequence":
                sequence = await _read_text_field(field)
            elif field.name == "box_id":
                box_id = await _read_text_field(field)
            elif field.name == "filename":
                filename = os.path.basename(await _read_text_field(field))
            elif field.name == "seed":
                raw_seed = await _read_text_field(field)
                if raw_seed:
                    try:
                        seed = int(raw_seed)
                    except ValueError as exc:
                        raise ValueError(f"H3 Timeline: invalid seed {raw_seed!r}") from exc
            elif field.name == "video":
                if saw_video:
                    raise ValueError("H3 Timeline: multiple video fields in import request")
                saw_video = True
                if not filename and getattr(field, "filename", None):
                    filename = os.path.basename(str(field.filename).strip())
                stage_dir = continuity.sequences_root()
                out_f, tmp_path = await _run(_SEQUENCE_EXECUTOR, _open_import_upload_temp, stage_dir)
                pending_write = None
                try:
                    while True:
                        chunk = await field.read_chunk(1024 * 1024)
                        if not chunk:
                            break
                        total_bytes += len(chunk)
                        total_upload_bytes += len(chunk)
                        if total_bytes > max_bytes or total_upload_bytes > max_bytes:
                            raise _MultipartFieldTooLargeError(
                                f"H3 Timeline: imported video exceeds maximum size of {_format_upload_limit(max_bytes)}."
                            )
                        pending_write = _run(_SEQUENCE_EXECUTOR, out_f.write, chunk)
                        await asyncio.shield(pending_write)
                        pending_write = None
                finally:
                    if pending_write is not None and not pending_write.done():
                        try:
                            await asyncio.shield(pending_write)
                        except BaseException:
                            pass
                    await _run(_SEQUENCE_EXECUTOR, out_f.close)
            else:
                # Drain any unknown fields cleanly without buffering unbounded data in RAM.
                while True:
                    read_size = min(65536, max(1, max_bytes - total_upload_bytes + 1))
                    chunk = await field.read_chunk(read_size)
                    if not chunk:
                        break
                    total_upload_bytes += len(chunk)
                    if total_upload_bytes > max_bytes:
                        raise _MultipartFieldTooLargeError(
                            f"H3 Timeline: imported video exceeds maximum size of {_format_upload_limit(max_bytes)}."
                        )

        if not sequence:
            raise ValueError("H3 Timeline: video import requires a sequence name")
        folder = store.sequence_dir(continuity.sequences_root(), sequence)
        seq_name = os.path.basename(folder)
        if not box_id or not _BOX_ID_RE.fullmatch(box_id):
            raise ValueError(f"H3 Timeline: invalid clip ID {box_id!r}")
        if not saw_video or tmp_path is None or total_bytes <= 0:
            raise ValueError("H3 Timeline: video import requires a non-empty video field")

        result = await _run(
            _SEQUENCE_EXECUTOR,
            imported_videos.ingest_video,
            folder,
            tmp_path,
            box_id,
            filename or "imported.mp4",
            seed=seed,
        )
        entry = result["entry"]
        thumb_file = f"{entry['stem']}_last.png"
        has_thumb = await _run(_FAST_EXECUTOR, os.path.isfile, os.path.join(folder, thumb_file))
        result["thumb"] = (
            {
                "filename": thumb_file,
                "subfolder": f"h3_sequences/{seq_name}",
                "type": "output",
                "v": entry.get("created", ""),
            }
            if has_thumb
            else None
        )
        return web.json_response(result)
    except _MultipartFieldTooLargeError as error:
        return web.json_response({"ok": False, "error": str(error)}, status=413)
    except (ValueError, TypeError, OSError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)
    finally:
        if tmp_path:
            await _run(_SEQUENCE_EXECUTOR, _cleanup_import_upload_temp, tmp_path)


async def timeline_sample_sequence(request):
    """Synthesize/reuse two procedural H3-aligned sample clips and register them as playable takes."""
    try:
        body = await request.json()
    except ValueError:
        return web.json_response({"ok": False, "error": "H3 Timeline: the sample sequence request is not JSON"}, status=400)
    if not isinstance(body, dict):
        return web.json_response({"ok": False, "error": "H3 Timeline: the sample sequence request must be a JSON object"}, status=400)
    raw_name = str(body.get("name") or body.get("sequence") or "").strip()
    if not raw_name:
        return web.json_response({"ok": False, "error": "H3 Timeline: sequence name is required"}, status=400)
    try:
        seq_name = store.validate_name(raw_name)
        seq_root = continuity.sequences_root()
        folder = store.sequence_dir(seq_root, seq_name)
        root_real = os.path.realpath(seq_root)
        folder_real = os.path.realpath(folder)
        if os.path.commonpath([root_real, folder_real]) != root_real or folder_real == root_real:
            raise ValueError("H3 Timeline: sequence folder escapes sequences root")
        raw_boxes = body.get("boxes")
        if raw_boxes is not None:
            if not isinstance(raw_boxes, list):
                raise ValueError("H3 Timeline: sample sequence boxes must be a list")
            seen_box_ids = set()
            for idx, item in enumerate(raw_boxes):
                if not isinstance(item, dict):
                    raise ValueError(f"H3 Timeline: sample sequence box entry at index {idx} must be an object")
                if "id" in item or "box_id" in item:
                    raw_val = item.get("id") if "id" in item else item.get("box_id")
                    box_id = "" if raw_val is None else str(raw_val).strip()
                    if not box_id or not _BOX_ID_RE.fullmatch(box_id):
                        raise ValueError(f"H3 Timeline: invalid clip ID {box_id!r}")
                    if box_id in seen_box_ids:
                        raise ValueError(f"H3 Timeline: duplicate clip ID {box_id!r}")
                    seen_box_ids.add(box_id)
            sample_sequence.validate_sample_boxes(raw_boxes)
    except ValueError as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=400)
    if takes.busy(folder):
        return web.json_response({"ok": False, "error": takes.BUSY}, status=409)
    boxes = body.get("boxes") if isinstance(body.get("boxes"), list) else None
    try:
        result = await _run(_SEQUENCE_EXECUTOR, sample_sequence.create_sample_sequence, folder, boxes=boxes)
    except (ValueError, OSError) as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=400)
    return web.json_response(result, status=200)


async def timeline_video_build(request):
    from . import timeline_node
    try:
        body = await request.json()
    except ValueError:
        return web.json_response({"ok": False, "error": "H3 Timeline: the video build request is not JSON"}, status=400)
    if _delivery_queue_runner().is_running():
        return web.json_response(
            {
                "ok": False,
                "code": "delivery_queue_active",
                "error": "A delivery render queue job is currently encoding. Wait for it to finish or cancel it before starting another video export.",
            },
            status=409,
        )
    result = await _single_flight("video_build", body, _SEQUENCE_EXECUTOR, timeline_node.request_video_build)
    return web.json_response(result, status=200 if result.get("ok") else 400)


_PROXY_VIDEO_EXTS = frozenset({".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"})
_PROXY_VALID_SCALES = frozenset({"half", "quarter"})
_PROXY_SAFE_STEM_RE = re.compile(r"[^A-Za-z0-9_.\-]+")
_PROXY_DIGEST_SUFFIX_RE = re.compile(r"^[0-9a-f]{16}\.mp4$")
_PROXY_CACHE_MAX_BYTES = 512 * 1024 * 1024  # 512 MiB per sequence folder
_ACTIVE_PROXY_LOCK = threading.Lock()
_ACTIVE_PROXY_FOLDERS: dict[str, int] = {}
_ACTIVE_PROXY_CACHE_PATHS: dict[str, int] = {}
_PROXY_PRUNE_LOCK = threading.Lock()


def _norm_proxy_path(path: str) -> str:
    try:
        return os.path.normcase(os.path.realpath(path))
    except OSError:
        return os.path.normcase(os.path.normpath(path))


def _same_proxy_folder(a: str, b: str) -> bool:
    if not isinstance(a, str) or not isinstance(b, str) or not a.strip() or not b.strip():
        return False
    if os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b)):
        return True
    try:
        return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))
    except OSError:
        return False


def _begin_proxy_transcode(folder: str, cache_path: str) -> tuple[str, str]:
    folder_key = _norm_proxy_path(folder)
    cache_key = _norm_proxy_path(cache_path)
    with _ACTIVE_PROXY_LOCK:
        _ACTIVE_PROXY_FOLDERS[folder_key] = _ACTIVE_PROXY_FOLDERS.get(folder_key, 0) + 1
        _ACTIVE_PROXY_CACHE_PATHS[cache_key] = _ACTIVE_PROXY_CACHE_PATHS.get(cache_key, 0) + 1
    return folder_key, cache_key


def _end_proxy_transcode(folder_key: str | None, cache_key: str | None) -> None:
    with _ACTIVE_PROXY_LOCK:
        if folder_key:
            count = _ACTIVE_PROXY_FOLDERS.get(folder_key, 0)
            if count <= 1:
                _ACTIVE_PROXY_FOLDERS.pop(folder_key, None)
            else:
                _ACTIVE_PROXY_FOLDERS[folder_key] = count - 1
        if cache_key:
            count = _ACTIVE_PROXY_CACHE_PATHS.get(cache_key, 0)
            if count <= 1:
                _ACTIVE_PROXY_CACHE_PATHS.pop(cache_key, None)
            else:
                _ACTIVE_PROXY_CACHE_PATHS[cache_key] = count - 1


def has_active_proxy_transcode(folder: str) -> bool:
    """Return True if any on-demand proxy transcode is currently active for sequence `folder`."""
    if not isinstance(folder, str) or not folder.strip():
        return False
    with _ACTIVE_PROXY_LOCK:
        for active_folder, count in _ACTIVE_PROXY_FOLDERS.items():
            if count > 0 and _same_proxy_folder(active_folder, folder):
                return True
    return False


def _active_proxy_paths() -> set[str]:
    with _ACTIVE_PROXY_LOCK:
        return {path for path, count in _ACTIVE_PROXY_CACHE_PATHS.items() if count > 0}


def _proxy_safe_stem(filename: str) -> str:
    return (_PROXY_SAFE_STEM_RE.sub("_", os.path.splitext(filename)[0]).strip("._") or "segment")[:64].rstrip("._") or "segment"


def _touch_proxy_cache(cache_path: str) -> None:
    try:
        os.utime(cache_path, None)
    except OSError:
        pass


def _is_link_or_junction(path: str) -> bool:
    if os.path.islink(path):
        return True
    isjunction = getattr(os.path, "isjunction", None)
    if callable(isjunction):
        try:
            return bool(isjunction(path))
        except OSError:
            return True
    return False


def _is_contained_real_dir(path: str, base_real: str) -> bool:
    if _is_link_or_junction(path) or not os.path.isdir(path):
        return False
    try:
        path_real = os.path.realpath(path)
        root_real = os.path.realpath(base_real)
        return os.path.commonpath([root_real, path_real]) == root_real and path_real != root_real
    except (ValueError, OSError):
        return False


def _assert_proxy_dir_contained(folder_real: str, scale: str) -> None:
    base_real = os.path.realpath(folder_real)
    proxies_root = os.path.join(base_real, ".proxies")
    scale_dir = os.path.join(proxies_root, scale)
    for candidate in (proxies_root, scale_dir):
        if _is_link_or_junction(candidate):
            raise ValueError(f"H3 Timeline proxy: proxy directory cannot be a symlink or junction: {candidate}")
        if os.path.exists(candidate):
            if not os.path.isdir(candidate):
                raise ValueError(f"H3 Timeline proxy: proxy path is not a directory: {candidate}")
            try:
                cand_real = os.path.realpath(candidate)
                if os.path.commonpath([base_real, cand_real]) != base_real or cand_real == base_real:
                    raise ValueError("H3 Timeline proxy: proxy directory escapes sequence folder")
            except ValueError as exc:
                raise ValueError("H3 Timeline proxy: proxy directory escapes sequence folder") from exc


def _check_and_touch_proxy_cache(lock_folder: str, folder_real: str, cache_path: str) -> bool:
    with continuity.sequence_read_lock(lock_folder):
        if _is_link_or_junction(cache_path) or not os.path.isfile(cache_path):
            return False
        try:
            base_real = os.path.realpath(folder_real)
            cache_real = os.path.realpath(cache_path)
            if os.path.commonpath([base_real, cache_real]) != base_real or cache_real == base_real:
                return False
        except (ValueError, OSError):
            return False
        _touch_proxy_cache(cache_path)
        return True


def _prune_proxy_cache(
    folder_real: str,
    scale: str,
    safe_stem: str,
    *,
    keep_path: str | None = None,
    max_bytes: int | None = None,
) -> None:
    """Remove superseded proxies for `(scale, safe_stem)` and enforce the per-sequence LRU byte cap."""
    base_real = os.path.realpath(folder_real)
    proxies_root = os.path.join(base_real, ".proxies")
    if not _is_contained_real_dir(proxies_root, base_real):
        return
    proxies_real = os.path.realpath(proxies_root)
    limit = _PROXY_CACHE_MAX_BYTES if max_bytes is None else max_bytes
    with _PROXY_PRUNE_LOCK:
        protected = _active_proxy_paths()
        if keep_path:
            protected.add(_norm_proxy_path(keep_path))

        # 1. Prune superseded versions for the updated clip stem in the same scale directory.
        scale_dir = os.path.join(proxies_root, scale)
        stem_prefix = f"{safe_stem}_"
        if _is_contained_real_dir(scale_dir, proxies_real):
            try:
                with os.scandir(scale_dir) as entries:
                    for entry in entries:
                        if not entry.name.startswith(stem_prefix):
                            continue
                        remainder = entry.name[len(stem_prefix):]
                        if not _PROXY_DIGEST_SUFFIX_RE.match(remainder):
                            continue
                        if _is_link_or_junction(entry.path):
                            continue
                        try:
                            if not entry.is_file(follow_symlinks=False):
                                continue
                        except OSError:
                            continue
                        if _norm_proxy_path(entry.path) in protected:
                            continue
                        try:
                            os.remove(entry.path)
                        except OSError:
                            pass
            except OSError:
                pass

        # 2. Enforce per-sequence LRU byte cap across `.proxies/`.
        if limit is None or limit <= 0:
            return
        candidates: list[tuple[int, str, int]] = []
        total_bytes = 0
        for dirpath, dirnames, filenames in os.walk(proxies_root, followlinks=False):
            dirnames[:] = [
                d for d in dirnames
                if _is_contained_real_dir(os.path.join(dirpath, d), proxies_real)
            ]
            for name in filenames:
                if name.startswith(".") or not name.endswith(".mp4"):
                    continue
                path = os.path.join(dirpath, name)
                if _is_link_or_junction(path):
                    continue
                try:
                    st = os.lstat(path)
                except OSError:
                    continue
                if not stat.S_ISREG(st.st_mode):
                    continue
                total_bytes += st.st_size
                candidates.append((st.st_mtime_ns, path, st.st_size))

        if total_bytes <= limit:
            return

        candidates.sort(key=lambda item: (item[0], item[1]))
        for _mtime_ns, path, size in candidates:
            if total_bytes <= limit:
                break
            if _norm_proxy_path(path) in protected:
                continue
            try:
                os.remove(path)
                total_bytes -= size
            except FileNotFoundError:
                total_bytes -= size
            except OSError:
                continue


def _resolve_proxy_request(query):
    """Validate proxy query params and return (lock_folder, folder_real, source_path, cache_path, scale, version)."""
    scale = str(query.get("scale", "")).strip().lower()
    if scale not in _PROXY_VALID_SCALES:
        raise ValueError(f"H3 Timeline proxy: invalid scale {scale!r}; expected 'half' or 'quarter'")

    subfolder = str(query.get("subfolder", "")).strip().replace("\\", "/").strip("/")
    sequence = str(query.get("sequence", "")).strip()
    if subfolder:
        parts = [p for p in subfolder.split("/") if p]
        if len(parts) != 2 or parts[0] != "h3_sequences" or ".." in parts:
            raise ValueError(f"H3 Timeline proxy: invalid sequence subfolder {subfolder!r}")
        seq_name = store.validate_name(parts[1])
    elif sequence:
        seq_name = store.validate_name(sequence)
    else:
        raise ValueError("H3 Timeline proxy: missing 'subfolder' or 'sequence' parameter")

    filename = str(query.get("filename", "")).strip()
    if (
        not filename
        or "/" in filename
        or "\\" in filename
        or "\x00" in filename
        or filename in (".", "..")
        or filename.startswith(".")
        or os.path.basename(filename) != filename
    ):
        raise ValueError(f"H3 Timeline proxy: invalid filename {filename!r}")
    ext = os.path.splitext(filename)[1].lower()
    if ext not in _PROXY_VIDEO_EXTS:
        raise ValueError(f"H3 Timeline proxy: unsupported video extension for {filename!r}")

    seq_root = continuity.sequences_root()
    lock_folder = store.sequence_dir(seq_root, seq_name)
    root_real = os.path.realpath(seq_root)
    folder = store.sequence_dir(root_real, seq_name)
    folder_real = os.path.realpath(folder)
    if os.path.commonpath([root_real, folder_real]) != root_real or folder_real == root_real:
        raise ValueError("H3 Timeline proxy: sequence path escapes sequences root")

    version = str(query.get("v", "")).strip()
    with continuity.sequence_read_lock(lock_folder):
        if not os.path.isdir(folder_real):
            raise FileNotFoundError(f"H3 Timeline proxy: sequence {seq_name!r} not found")
        source_path = os.path.realpath(os.path.join(folder_real, filename))
        if os.path.commonpath([folder_real, source_path]) != folder_real or source_path == folder_real:
            raise ValueError("H3 Timeline proxy: filename escapes sequence folder")
        if not os.path.isfile(source_path):
            raise FileNotFoundError(f"H3 Timeline proxy: segment {filename!r} not found")
        st = os.stat(source_path)

    key_material = f"{filename}|{scale}|{st.st_mtime_ns}|{st.st_size}".encode("utf-8")
    digest = hashlib.sha256(key_material).hexdigest()[:16]
    safe_stem = _proxy_safe_stem(filename)
    cache_path = os.path.join(folder_real, ".proxies", scale, f"{safe_stem}_{digest}.mp4")
    return lock_folder, folder_real, source_path, cache_path, scale, version


def _ensure_timeline_proxy(body, cancelled=None):
    from . import media

    folder_real = body["folder"]
    lock_folder = body.get("lock_folder") or folder_real
    source_path = body["source_path"]
    cache_path = body["cache_path"]
    scale = body["scale"]
    safe_stem = _proxy_safe_stem(os.path.basename(source_path))

    def _check_cancel():
        if cancelled is not None and cancelled.is_set():
            raise takes.RequestCancelled()

    _check_cancel()
    with continuity.sequence_read_lock(lock_folder):
        _check_cancel()
        if not os.path.isdir(folder_real):
            raise FileNotFoundError("H3 Timeline proxy: sequence folder not found")
        if not os.path.isfile(source_path):
            raise FileNotFoundError(f"H3 Timeline proxy: segment {os.path.basename(source_path)!r} not found")
        _assert_proxy_dir_contained(folder_real, scale)
        if not _is_link_or_junction(cache_path) and os.path.isfile(cache_path):
            _touch_proxy_cache(cache_path)
            return cache_path

        folder_key, cache_key = _begin_proxy_transcode(folder_real, cache_path)
        try:
            def _verify_before_commit():
                _check_cancel()
                if not os.path.isdir(folder_real):
                    raise FileNotFoundError("H3 Timeline proxy: sequence folder no longer exists")
                if not os.path.isfile(source_path):
                    raise FileNotFoundError(
                        f"H3 Timeline proxy: segment {os.path.basename(source_path)!r} no longer exists"
                    )
                _assert_proxy_dir_contained(folder_real, scale)

            media.transcode_proxy_video(
                source_path,
                cache_path,
                scale,
                check_cancel=_check_cancel,
                sequence_folder=folder_real,
                before_commit=_verify_before_commit,
            )
            _prune_proxy_cache(folder_real, scale, safe_stem, keep_path=cache_path)
        finally:
            _end_proxy_transcode(folder_key, cache_key)
    return cache_path


async def timeline_proxy(request):
    try:
        lock_folder, folder_real, source_path, cache_path, scale, version = await _run(
            _FAST_EXECUTOR,
            _resolve_proxy_request,
            request.query,
        )
    except FileNotFoundError as error:
        return web.json_response({"ok": False, "error": str(error)}, status=404)
    except (ValueError, TypeError, OSError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)

    try:
        exists = await _run(_FAST_EXECUTOR, _check_and_touch_proxy_cache, lock_folder, folder_real, cache_path)
        if not exists:
            body = {
                "lock_folder": lock_folder,
                "folder": folder_real,
                "source_path": source_path,
                "cache_path": cache_path,
                "scale": scale,
            }
            cache_path = await _single_flight("timeline_proxy", body, _PROXY_EXECUTOR, _ensure_timeline_proxy)
    except FileNotFoundError as error:
        return web.json_response({"ok": False, "error": str(error)}, status=404)
    except (ValueError, av.error.FFmpegError, OSError) as error:
        logger.warning("Timeline proxy transcode failed for %s (%s): %s", source_path, scale, error)
        return web.json_response({"ok": False, "error": str(error)}, status=500)

    cache_control = "public, max-age=31536000, immutable" if version else "private, max-age=3600"
    return web.FileResponse(
        cache_path,
        headers={
            "Content-Type": "video/mp4",
            "Cache-Control": cache_control,
            "X-Content-Type-Options": "nosniff",
        },
    )


def _delivery_queue_error_response(error):
    payload = {"ok": False, "error": str(error), "code": error.code}
    if isinstance(error.details, dict):
        payload.update(error.details)
    return web.json_response(payload, status=error.status)


def _delivery_queue_runner():
    return delivery_queue.get_runner()


async def timeline_delivery_queue_list(request):
    try:
        query = getattr(request, "query", None) or {}
        sequence = query.get("sequence") or None
        state = query.get("state") or None
        runner = _delivery_queue_runner()
        jobs = await runner.list_jobs(sequence=sequence, state=state)
        return web.json_response({"ok": True, "jobs": jobs, "running": runner.is_running()})
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="timeline_delivery_queue_list")
    except delivery_queue.DeliveryQueueError as error:
        return _delivery_queue_error_response(error)


async def timeline_delivery_queue_enqueue(request):
    body = await _object(request)
    if body is None:
        return web.json_response(
            {
                "ok": False,
                "error": "H3 Timeline: delivery queue request requires a JSON object",
                "code": "invalid_delivery_spec",
            },
            status=400,
        )
    try:
        runner = _delivery_queue_runner()
        jobs = await runner.enqueue_jobs(body)
        return web.json_response(
            {
                "ok": True,
                "jobs": jobs,
                "job": jobs[0] if jobs else None,
                "running": runner.is_running(),
            },
            status=201,
        )
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="timeline_delivery_queue_enqueue")
    except delivery_queue.DeliveryQueueError as error:
        return _delivery_queue_error_response(error)


async def timeline_delivery_queue_start(request):
    body = {}
    if getattr(request, "can_read_body", False):
        raw = await request.text()
        if raw.strip():
            try:
                parsed = json.loads(raw)
            except ValueError:
                return web.json_response(
                    {
                        "ok": False,
                        "error": "H3 Timeline: delivery queue start request is not valid JSON",
                        "code": "invalid_delivery_spec",
                    },
                    status=400,
                )
            if not isinstance(parsed, dict):
                return web.json_response(
                    {
                        "ok": False,
                        "error": "H3 Timeline: delivery queue start request requires a JSON object",
                        "code": "invalid_delivery_spec",
                    },
                    status=400,
                )
            body = parsed
    try:
        sequence = body.get("sequence") or body.get("name") or None
        runner = _delivery_queue_runner()
        started, jobs = await runner.start_queue(sequence=sequence)
        return web.json_response(
            {
                "ok": True,
                "started": started,
                "running": runner.is_running(),
                "jobs": jobs,
            }
        )
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="timeline_delivery_queue_start")
    except delivery_queue.DeliveryQueueError as error:
        return _delivery_queue_error_response(error)


async def timeline_delivery_queue_cancel(request):
    try:
        runner = _delivery_queue_runner()
        job = await runner.cancel_job(request.match_info["id"])
        return web.json_response({"ok": True, "job": job, "running": runner.is_running()})
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="timeline_delivery_queue_cancel")
    except delivery_queue.DeliveryQueueError as error:
        return _delivery_queue_error_response(error)


async def timeline_delivery_queue_retry(request):
    body = {}
    if getattr(request, "can_read_body", False):
        raw = await request.text()
        if raw.strip():
            try:
                parsed = json.loads(raw)
            except ValueError:
                return web.json_response(
                    {
                        "ok": False,
                        "error": "H3 Timeline: delivery queue retry request is not valid JSON",
                        "code": "invalid_delivery_spec",
                    },
                    status=400,
                )
            if not isinstance(parsed, dict):
                return web.json_response(
                    {
                        "ok": False,
                        "error": "H3 Timeline: delivery queue retry request requires a JSON object",
                        "code": "invalid_delivery_spec",
                    },
                    status=400,
                )
            body = parsed
    try:
        runner = _delivery_queue_runner()
        auto_start = bool(body.get("start") or body.get("auto_start"))
        job = await runner.retry_job(request.match_info["id"], auto_start=auto_start)
        return web.json_response({"ok": True, "job": job, "running": runner.is_running()})
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="timeline_delivery_queue_retry")
    except delivery_queue.DeliveryQueueError as error:
        return _delivery_queue_error_response(error)


async def timeline_export_stems(request):
    from . import timeline_node
    try:
        body = await request.json()
    except ValueError:
        return web.json_response({"ok": False, "error": "H3 Timeline: the stem export request is not JSON"}, status=400)
    result = await _run_cancellable(_SEQUENCE_EXECUTOR, timeline_node.request_export_stems, body)
    return web.json_response(result, status=200 if result.get("ok") else 400)


async def timeline_export_interchange(request):
    from . import timeline_node
    try:
        body = await request.json()
    except ValueError:
        return web.json_response({"ok": False, "error": "H3 Timeline: the interchange export request is not JSON"}, status=400)
    try:
        result = await _run_cancellable(_SEQUENCE_EXECUTOR, timeline_node.request_export_interchange, body)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="timeline_export_interchange")
    return web.json_response(result, status=200 if result.get("ok") else 400)


async def timeline_export_subtitles(request):
    from . import timeline_node
    try:
        body = await request.json()
    except ValueError:
        return web.json_response({"ok": False, "error": "H3 Timeline: the subtitle export request is not JSON"}, status=400)
    result = await _run_cancellable(_SEQUENCE_EXECUTOR, timeline_node.request_export_subtitles, body)
    return web.json_response(result, status=200 if result.get("ok") else 400)


async def timeline_import_subtitles(request):
    from . import timeline_node
    try:
        body = await request.json()
    except ValueError:
        return web.json_response({"ok": False, "error": "H3 Timeline: the subtitle import request is not JSON"}, status=400)
    result = await _run_cancellable(_FAST_EXECUTOR, timeline_node.request_import_subtitles, body)
    return web.json_response(result, status=200 if result.get("ok") else 400)


async def timeline_regeneration(request):
    from . import regeneration
    body = await _object(request)
    if body is None:
        return web.json_response({"ok": False, "error": "H3 Timeline: regeneration requires a JSON object"}, status=400)
    try:
        return web.json_response(await _run_cancellable(_SEQUENCE_EXECUTOR, regeneration.request, body))
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="timeline_regeneration")


async def timeline_batch_plan(request):
    from . import batch_plan
    body = await _object(request)
    if body is None:
        return web.json_response({"ok": False, "error": "H3 Timeline: batch plan requires a JSON object"}, status=400)
    return web.json_response(await _run_cancellable(_SEQUENCE_EXECUTOR, batch_plan.request, body))


def _batch_error_response(error):
    payload = {"ok": False, "error": str(error), "code": error.code}
    if isinstance(error.details, dict):
        payload.update(error.details)
    return web.json_response(payload, status=error.status)


def _batch_runner():
    return studio_batches.get_runner()


async def timeline_batches_list(request):
    try:
        query = getattr(request, "query", None) or {}
        sequence = query.get("sequence") or None
        include_finished = str(query.get("include_finished", "")).lower() in ("1", "true", "yes")
        result = await _batch_runner().list_batches(sequence=sequence, include_finished=include_finished)
        return web.json_response(result)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="timeline_batches_list")
    except studio_batches.BatchError as error:
        return _batch_error_response(error)


async def timeline_batches_create(request):
    body = await _object(request)
    if body is None:
        return web.json_response(
            {"ok": False, "error": "H3 Timeline: batch request requires a JSON object", "code": "invalid_batch"},
            status=400,
        )
    try:
        headers = getattr(request, "headers", None) or {}
        request_key = (
            studio_batches._normalize_request_key(body.get("request_key"))
            or studio_batches._normalize_request_key(headers.get("Idempotency-Key"))
        )
        summary, created = await _batch_runner().create_batch(body, request_key=request_key)
        return web.json_response({"ok": True, "batch": summary}, status=201 if created else 200)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="timeline_batches_create")
    except studio_batches.BatchError as error:
        return _batch_error_response(error)


async def timeline_batch_get(request):
    try:
        summary = await _batch_runner().get_batch(request.match_info["id"])
        return web.json_response({"ok": True, "batch": summary})
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="timeline_batch_get")
    except studio_batches.BatchError as error:
        return _batch_error_response(error)


async def timeline_batch_pause(request):
    body = {}
    if getattr(request, "can_read_body", False):
        raw = await request.text()
        if raw.strip():
            try:
                parsed = json.loads(raw)
            except ValueError:
                return web.json_response(
                    {"ok": False, "error": "H3 Timeline: pause request is not valid JSON", "code": "invalid_batch"},
                    status=400,
                )
            if not isinstance(parsed, dict):
                return web.json_response(
                    {"ok": False, "error": "H3 Timeline: pause request requires a JSON object", "code": "invalid_batch"},
                    status=400,
                )
            body = parsed
    try:
        summary = await _batch_runner().pause_batch(
            request.match_info["id"],
            immediate=bool(body.get("immediate", False)),
        )
        return web.json_response({"ok": True, "batch": summary})
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="timeline_batch_pause")
    except studio_batches.BatchError as error:
        return _batch_error_response(error)


async def timeline_batch_resume(request):
    body = {}
    if getattr(request, "can_read_body", False):
        raw = await request.text()
        if raw.strip():
            try:
                parsed = json.loads(raw)
            except ValueError:
                return web.json_response(
                    {"ok": False, "error": "H3 Timeline: resume request is not valid JSON", "code": "invalid_batch"},
                    status=400,
                )
            if not isinstance(parsed, dict):
                return web.json_response(
                    {"ok": False, "error": "H3 Timeline: resume request requires a JSON object", "code": "invalid_batch"},
                    status=400,
                )
            if "skip_failed" in parsed and not isinstance(parsed["skip_failed"], bool):
                return web.json_response(
                    {"ok": False, "error": "H3 Timeline: skip_failed must be a boolean", "code": "invalid_batch"},
                    status=400,
                )
            body = parsed
    try:
        summary = await _batch_runner().resume_batch(
            request.match_info["id"],
            skip_failed=bool(body.get("skip_failed", False)),
        )
        return web.json_response({"ok": True, "batch": summary})
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="timeline_batch_resume")
    except studio_batches.BatchError as error:
        return _batch_error_response(error)


async def timeline_batch_cancel(request):
    try:
        summary = await _batch_runner().cancel_batch(request.match_info["id"])
        return web.json_response({"ok": True, "batch": summary})
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="timeline_batch_cancel")
    except studio_batches.BatchError as error:
        return _batch_error_response(error)


async def timeline_flatten(request):
    from . import flatten
    body = await _object(request)
    if body is None:
        return web.json_response({"ok": False, "error": "H3 Timeline: flatten requires a JSON object"}, status=400)
    return web.json_response(await _run(_SEQUENCE_EXECUTOR, flatten.request, body))


async def timeline_export_nle(request):
    from . import nle_export
    body = await _object(request)
    if body is None:
        return web.json_response({"ok": False, "error": "H3 Timeline: NLE export requires a JSON object"}, status=400)
    query = getattr(request, "query", None) or {}
    want_download = bool(body.get("download", False)) or str(query.get("download", "")).strip().lower() in ("1", "true", "yes")

    tmp_path = None
    prepared = False
    resp = None
    pending_export = None
    pending_open = None
    try:
        pending_export = _run(_SEQUENCE_EXECUTOR, nle_export.handle_export_request, body, download=want_download)
        try:
            result = await asyncio.shield(pending_export)
            pending_export = None
        except asyncio.CancelledError:
            def _cleanup_orphaned_export(fut):
                if not fut.cancelled() and fut.exception() is None:
                    res = fut.result()
                    if isinstance(res, dict) and res.get("temp_file") and isinstance(res.get("file_path"), str):
                        if _SEQUENCE_EXECUTOR is not None:
                            _SEQUENCE_EXECUTOR.submit(_cleanup_import_upload_temp, res["file_path"])
                        else:
                            _cleanup_import_upload_temp(res["file_path"])
            pending_export.add_done_callback(_cleanup_orphaned_export)
            raise

        file_path = result.get("file_path")
        if result.get("temp_file") and isinstance(file_path, str):
            tmp_path = file_path

        if want_download and isinstance(file_path, str):
            file_size = result.get("size")
            if not isinstance(file_size, int):
                file_size = await _run(_FAST_EXECUTOR, os.path.getsize, file_path)
            headers = {
                "Content-Type": result["mime_type"],
                "Content-Disposition": f'attachment; filename="{result["filename"]}"',
                "Content-Length": str(file_size),
                "X-H3C-Export-Filename": result["filename"],
                "X-H3C-Export-SHA256": result["sha256"],
            }
            resp = web.StreamResponse(status=200, headers=headers)
            await resp.prepare(request)
            prepared = True
            pending_open = _run(_SEQUENCE_EXECUTOR, open, file_path, "rb")
            try:
                handle = await asyncio.shield(pending_open)
                pending_open = None
            except asyncio.CancelledError:
                def _close_orphaned_nle_handle(fut, cleanup_path=tmp_path):
                    if not fut.cancelled() and fut.exception() is None:
                        h = fut.result()
                        def _close_and_unlink():
                            try:
                                h.close()
                            finally:
                                if cleanup_path:
                                    _cleanup_import_upload_temp(cleanup_path)
                        if _SEQUENCE_EXECUTOR is not None:
                            _SEQUENCE_EXECUTOR.submit(_close_and_unlink)
                        else:
                            _close_and_unlink()
                pending_open.add_done_callback(_close_orphaned_nle_handle)
                raise
            pending_read = None
            try:
                while True:
                    pending_read = _run(_SEQUENCE_EXECUTOR, handle.read, 1024 * 1024)
                    chunk = await asyncio.shield(pending_read)
                    pending_read = None
                    if not chunk:
                        break
                    await resp.write(chunk)
            finally:
                if pending_read is not None and not pending_read.done():
                    try:
                        await asyncio.shield(pending_read)
                    except BaseException:
                        pass
                try:
                    await asyncio.shield(_run(_SEQUENCE_EXECUTOR, handle.close))
                except BaseException:
                    pass
            await resp.write_eof()
            return resp

        if want_download and isinstance(result.get("raw_bytes"), bytes):
            raw_bytes = result["raw_bytes"]
            headers = {
                "Content-Disposition": f'attachment; filename="{result["filename"]}"',
                "X-H3C-Export-Filename": result["filename"],
                "X-H3C-Export-SHA256": result["sha256"],
            }
            return web.Response(body=raw_bytes, content_type=result["mime_type"], headers=headers)

        result.pop("raw_bytes", None)
        result.pop("file_path", None)
        result.pop("temp_file", None)
        return web.json_response(result)
    except ConnectionResetError:
        if prepared:
            return resp
        return web.json_response({"ok": False, "error": "Client connection reset during NLE export."}, status=499)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        if prepared:
            raise
        return _storage_error_response(error, route="timeline_export_nle")
    except APIError as error:
        if prepared:
            raise
        return web.json_response(error.response(), status=error.status)
    except (ValueError, TypeError, KeyError, OSError) as error:
        if prepared:
            raise
        return web.json_response({"ok": False, "error": str(error)}, status=400)
    finally:
        if pending_open is not None:
            try:
                orphan_handle = await asyncio.shield(pending_open)
            except BaseException:
                orphan_handle = None
            if orphan_handle is not None:
                try:
                    await asyncio.shield(_run(_SEQUENCE_EXECUTOR, orphan_handle.close))
                except BaseException:
                    pass
        if pending_export is not None and not pending_export.done():
            try:
                res = await asyncio.shield(pending_export)
                if not tmp_path and isinstance(res, dict) and res.get("temp_file") and isinstance(res.get("file_path"), str):
                    tmp_path = res["file_path"]
            except BaseException:
                pass
        if tmp_path:
            try:
                await asyncio.shield(_run(_SEQUENCE_EXECUTOR, _cleanup_import_upload_temp, tmp_path))
            except BaseException:
                pass


async def timeline_identity_matrix(request):
    from . import identity_consistency

    body = await _object(request)
    if body is None:
        return web.json_response({"ok": False, "error": "H3 Timeline: identity-matrix requires a JSON object"}, status=400)
    try:
        seq_name = str(body.get("name") or "").strip()
        tl_obj = body.get("timeline")
        project_id = body.get("project_id")
        if project_id is not None:
            pid = str(project_id).strip()
            if not pid:
                return web.json_response({"ok": False, "error": "project_id must be a non-empty string."}, status=400)
            proj = await _run(_FAST_EXECUTOR, project_store.load_current, pid)
            if proj is None:
                return web.json_response({"ok": False, "error": f"Project {pid!r} not found."}, status=404)
            if tl_obj is None:
                tl_obj = proj.get("timeline")
            if not seq_name:
                seq_name = str(proj.get("sequence") or "").strip()
        if tl_obj is None:
            return web.json_response({"ok": False, "error": "Provide 'timeline' or 'project_id'."}, status=400)
        settings = body.get("settings") if isinstance(body.get("settings"), dict) else {}
        raw_ctx = body.get("context_frames", settings.get("context_frames", 39))
        if isinstance(raw_ctx, bool):
            raise ValueError("context_frames must be an integer.")
        context_frames = int(raw_ctx)
        cusum_allowance = float(body.get("cusum_allowance", identity_consistency.DEFAULT_CUSUM_ALLOWANCE))
        cusum_threshold = float(body.get("cusum_threshold", identity_consistency.DEFAULT_CUSUM_THRESHOLD))
        include_recommendations = bool(body.get("include_recommendations", True))
        apply_anchors = bool(body.get("apply_anchors", False))
        only_drifted = bool(body.get("only_drifted", True))
        folder = store.sequence_dir(continuity.sequences_root(), seq_name) if seq_name else None
        result = await _run(
            _SEQUENCE_EXECUTOR,
            identity_consistency.analyze_sequence_folder,
            tl_obj,
            folder=folder,
            context_frames=context_frames,
            cusum_allowance=cusum_allowance,
            cusum_threshold=cusum_threshold,
            include_recommendations=include_recommendations,
            apply_anchors=apply_anchors,
            only_drifted=only_drifted,
        )
        result["sequence"] = seq_name
        return web.json_response(result)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="timeline_identity_matrix")
    except (ValueError, TypeError, KeyError, OSError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


def _parse_preflight_segment(body: dict, key: str, default: int) -> int:
    value = body.get(key)
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        raise ValueError(f"H3 Export Continuous Latent: '{key}' must be an integer.")
    if isinstance(value, float):
        raise ValueError(f"H3 Export Continuous Latent: '{key}' must be an integer.")
    if not isinstance(value, (int, str)):
        raise TypeError(f"H3 Export Continuous Latent: '{key}' must be an integer.")
    try:
        return int(value)
    except (ValueError, TypeError) as err:
        raise ValueError(f"H3 Export Continuous Latent: '{key}' must be an integer.") from err


def _continuous_export_preflight_sync(body: dict) -> dict:
    from . import continuous_decode, nodes, store
    name = body.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("H3 Export Continuous Latent: sequence 'name' is required.")
    first_segment = _parse_preflight_segment(body, "first_segment", 1)
    last_segment = _parse_preflight_segment(body, "last_segment", 0)
    folder = store.sequence_dir(nodes.sequences_root(), name)
    seq_name = os.path.basename(folder)
    return continuous_decode.preflight_continuous_export(
        folder,
        seq_name,
        first_segment=first_segment,
        last_segment=last_segment,
        output_suffix=str(body.get("output_suffix") or "_continuous"),
        timeline=body.get("timeline"),
        profile=body.get("profile"),
        codec=body.get("codec") if body.get("codec") is not None else body.get("video_codec"),
        container=body.get("container"),
        crf=body.get("crf"),
        video_bitrate=body.get("video_bitrate"),
        audio_format=body.get("audio_format"),
        audio_bitrate=body.get("audio_bitrate"),
        audio_routing=body.get("audio_routing"),
        generated_gain_db=body.get("generated_gain_db"),
        soundtrack_gain_db=body.get("soundtrack_gain_db"),
        audio_clip_protection=body.get("audio_clip_protection"),
        room_tone_matching=body.get("room_tone_matching"),
        loudness_preset=body.get("loudness_preset"),
        loudness_target_lufs=body.get("loudness_target_lufs"),
        export_stems=body.get("export_stems"),
        stem_format=body.get("stem_format"),
        export_subtitles=body.get("export_subtitles"),
        subtitle_format=body.get("subtitle_format"),
        subtitle_source=body.get("subtitle_source"),
        subtitle_include_speakers=body.get("subtitle_include_speakers"),
        burn_in_captions=body.get("burn_in_captions"),
        in_frame=body.get("in_frame"),
        out_frame=body.get("out_frame"),
    )


async def timeline_continuous_export_preflight(request):
    body = await _object(request)
    if body is None:
        return web.json_response(
            {"ok": False, "error": "H3 Export Continuous Latent: preflight requires a JSON object"},
            status=400,
        )
    try:
        result = await _run(_SEQUENCE_EXECUTOR, _continuous_export_preflight_sync, body)
    except (ValueError, TypeError) as err:
        return web.json_response({"ok": False, "error": str(err)}, status=400)
    return web.json_response(result)


def _vram_estimate_sync(body: dict) -> dict:
    prompt = body.get("prompt")
    if prompt is None and isinstance(body.get("workflow"), dict):
        prompt = body.get("workflow")
    if prompt is not None and not isinstance(prompt, dict):
        raise ValueError("prompt must be a JSON object.")
    partial_targets = body.get("partial_execution_targets")
    if partial_targets is not None and not isinstance(partial_targets, (list, tuple)):
        raise ValueError("partial_execution_targets must be a list.")
    workload = body.get("workload")
    if workload is not None and not isinstance(workload, dict):
        raise ValueError("workload must be a JSON object.")
    timing = body.get("timing")
    if timing is not None and not isinstance(timing, dict):
        raise ValueError("timing must be a JSON object.")
    resident = None
    try:
        resident = story_vram.get_resident()
    except Exception:
        resident = None
    return vram_fit.estimate_render_vram(
        prompt,
        partial_execution_targets=partial_targets,
        workload=workload,
        timing=timing,
        resident_llm=resident,
    )


async def timeline_vram_estimate(request):
    body = await _object(request)
    if body is None:
        return web.json_response({"ok": False, "error": "Request body must be a JSON object."}, status=400)
    try:
        result = await _run(_FAST_EXECUTOR, _vram_estimate_sync, body)
    except (ValueError, TypeError) as err:
        return web.json_response({"ok": False, "error": str(err)}, status=400)
    except Exception as exc:
        logger.warning("timeline_vram_estimate degraded: %s", exc)
        return web.json_response({
            "ok": True,
            "telemetry_available": False,
            "free_vram_bytes": None,
            "raw_free_vram_bytes": None,
            "total_vram_bytes": None,
            "estimated_peak_vram_bytes": None,
            "minimum_inference_bytes": vram_fit.DEFAULT_MIN_INFERENCE_BYTES,
            "safety_margin_bytes": vram_fit.VIDEO_SAFETY_MARGIN_BYTES,
            "required_vram_bytes": None,
            "headroom_bytes": None,
            "is_video": True,
            "needs_gpu": True,
            "estimate_unknown": True,
            "estimate_reason": "VRAM estimate failed",
            "risk": "unknown",
            "risk_reason": "GPU VRAM telemetry unavailable",
            "local_llm_resident": False,
            "local_llm_model": None,
            "local_llm_host": None,
            "vae_chunking": False,
            "estimated_duration_ms": None,
            "estimated_duration_seconds": None,
            "mitigations": [],
        })
    return web.json_response(result)


async def timeline_vram_release_llm(request):
    try:
        released = bool(await story_vram.release_if_needed(force=True, reason="user pre-render VRAM mitigation"))
        resident = story_vram.get_resident()
        return web.json_response({
            "ok": True,
            "released": released,
            "local_llm_resident": resident is not None,
        })
    except Exception as exc:
        logger.warning("timeline_vram_release_llm failed: %s", exc)
        return web.json_response({
            "ok": False,
            "released": False,
            "error": diagnostics.redact_text(str(exc)),
            "local_llm_resident": story_vram.get_resident() is not None,
        }, status=500)


async def _takes_request(request, action):
    body = await _object(request)
    if body is None:
        return web.json_response({"ok": False, "error": takes.REQUEST})
    try:
        return web.json_response(await _run(_SEQUENCE_EXECUTOR, action, body))
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route=f"timeline_{getattr(action, '__name__', 'takes')}")


async def timeline_takes(request):
    body = await _object(request)
    if body is None:
        return web.json_response({"ok": False, "error": takes.REQUEST})
    try:
        return web.json_response(await _single_flight("takes", body, _SEQUENCE_EXECUTOR, takes.listing))
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="timeline_takes")


async def timeline_use_take(request):
    return await _takes_request(request, takes.use)


async def timeline_clear_take(request):
    return await _takes_request(request, takes.clear)


async def timeline_reconcile_takes(request):
    return await _takes_request(request, takes.reconcile)


async def timeline_delete_takes(request):
    return await _takes_request(request, takes.delete)


async def timeline_rate_take(request):
    return await _takes_request(request, takes.rate)


async def timeline_generations_history(request):
    try:
        query = dict(request.rel_url.query)
        result = await _run(
            _FAST_EXECUTOR,
            generation_history.query_history,
            query,
            sequences_root_dir=continuity.sequences_root(),
        )
        return web.json_response(result)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="timeline_generations_history")
    except (ValueError, TypeError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def audio_info(request):
    try:
        body = await _object(request) or {}
        info = await _run(_FAST_EXECUTOR, audio_tracks.metadata, body.get("file"))
        return web.json_response(info)
    except (ValueError, OSError) as error:
        return web.json_response({"error": str(error)}, status=400)


async def patch_extract_frame(request):
    body = await _object(request)
    if body is None:
        return web.json_response({"ok": False, "error": "H3 Timeline: frame extraction requires a JSON object"}, status=400)
    result = await _run(_SEQUENCE_EXECUTOR, stills.extract_clip_frame, body)
    return web.json_response(result, status=200 if result["ok"] else 400)


_IMAGE_UPLOAD_MAX_BYTES = 32 * 1024 * 1024  # 32 MiB multipart image/mask upload cap
_IMAGE_UPLOAD_CHUNK_BYTES = 65536


class _MultipartFieldTooLargeError(ValueError):
    """Raised when a streamed multipart field exceeds its configured byte cap."""


async def _read_multipart_field_bounded(
    field,
    max_bytes: int,
    *,
    chunk_size: int = _IMAGE_UPLOAD_CHUNK_BYTES,
    label: str = "uploaded image",
) -> bytes:
    """Read an aiohttp multipart field in fixed-size chunks, aborting once ``max_bytes`` is exceeded."""
    if max_bytes <= 0:
        raise ValueError("H3 Timeline: upload byte limit must be positive")
    if chunk_size <= 0:
        raise ValueError("H3 Timeline: upload chunk size must be positive")
    buf = bytearray()
    total = 0
    while True:
        chunk = await field.read_chunk(chunk_size)
        if not chunk:
            break
        chunk_len = len(chunk)
        if total + chunk_len > max_bytes:
            limit_desc = _format_upload_limit(max_bytes)
            raise _MultipartFieldTooLargeError(
                f"H3 Timeline: {label} exceeds maximum size of {limit_desc}."
            )
        buf.extend(chunk)
        total += chunk_len
    return bytes(buf)


async def patch_mask_upload(request):
    try:
        if request.content_type != "multipart/form-data":
            raise ValueError("H3 Timeline: the spatial mask upload must be multipart/form-data")
        reader = await request.multipart()
        field = await reader.next()
        if field is None or field.name not in ("mask", "image"):
            raise ValueError("H3 Timeline: the spatial mask upload needs a mask field")
        data = await _read_multipart_field_bounded(
            field,
            _IMAGE_UPLOAD_MAX_BYTES,
            label="spatial mask upload",
        )
        if not data:
            raise ValueError("H3 Timeline: the spatial mask upload is empty")
        file = await _run(_SEQUENCE_EXECUTOR, stills.import_mask, data)
        return web.json_response({"ok": True, "file": file})
    except _MultipartFieldTooLargeError as error:
        return web.json_response({"ok": False, "error": str(error)}, status=413)
    except (ValueError, OSError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def patch_mask_from_boxes(request):
    body = await _object(request)
    if body is None:
        return web.json_response(
            {"ok": False, "error": "H3 Timeline: mask compilation requires a JSON object"},
            status=400,
        )
    try:
        feather_px = 16.0 if body.get("feather_px") is None else body.get("feather_px")
        invert = False if body.get("invert") is None else body.get("invert")
        spatial_mask = await _run(
            _SEQUENCE_EXECUTOR,
            functools.partial(
                visual_boxes.compile_visual_boxes_to_spatial_mask,
                body.get("visual_boxes"),
                width=body.get("width"),
                height=body.get("height"),
                in_frame=body.get("in_frame"),
                out_frame=body.get("out_frame"),
                feather_px=feather_px,
                invert=invert,
                save_png_fn=stills.import_mask,
            ),
        )
        return web.json_response({"ok": True, "spatial_mask": spatial_mask})
    except (ValueError, TypeError, OSError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def still_import(request):
    try:
        if request.content_type != "multipart/form-data":
            raise ValueError("H3 Timeline: the image import must be multipart/form-data")
        reader = await request.multipart()
        field = await reader.next()
        if field is None or field.name != "image":
            raise ValueError("H3 Timeline: the import needs an image field")
        data = await _read_multipart_field_bounded(
            field,
            _IMAGE_UPLOAD_MAX_BYTES,
            label="imported image",
        )
        if not data:
            raise ValueError("H3 Timeline: the imported image is empty")
        file = await _run(_SEQUENCE_EXECUTOR, stills.import_image, data)
        return web.json_response({"ok": True, "file": file})
    except _MultipartFieldTooLargeError as error:
        return web.json_response({"ok": False, "error": str(error)}, status=413)
    except (ValueError, OSError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def still_pin(request):
    try:
        body = await _object(request) or {}
        return web.json_response({'ok': True, **(await _run(_FAST_EXECUTOR, stills.pin_image, body['file']))})
    except (ValueError, OSError, KeyError, TypeError) as error:
        return web.json_response({'ok': False, 'error': str(error)})


async def still_sources(request):
    result = await _run(_FAST_EXECUTOR, stills.sources, await _object(request))
    return web.json_response(result, status=200 if result['ok'] else 400)


async def still_result(request):
    result = await _run(_SEQUENCE_EXECUTOR, stills.result, await _object(request))
    return web.json_response(result, status=200 if result['ok'] else 400)


async def still_prepare(request):
    body = await _object(request)
    if isinstance(body, dict) and body.get('continuity') != 'off' and not body.get('vl_summary'):
        workflow = body.get('workflow') or body.get('prompt')
        from . import image_descriptions
        if await _run(_FAST_EXECUTOR, image_descriptions.has_continuity_vision, workflow):
            try:
                plan, folder, prev_prompt, target_prompt = await _run(
                    _SEQUENCE_EXECUTOR, stills.resolve_continuity_context, body
                )
                if plan and plan.get('active') and plan.get('sources'):
                    vl_result = await image_descriptions.describe_continuity(
                        plan['sources'],
                        folder,
                        workflow,
                        previous_prompt=prev_prompt,
                        target_prompt=target_prompt,
                        target_kind=plan.get('target_kind', 'first'),
                        duration_s=plan.get('duration_seconds'),
                    )
                    if isinstance(vl_result, dict):
                        facts = str(vl_result.get('facts') or '').strip()
                        conflicts = list(vl_result.get('conflicting_phrases') or [])
                    else:
                        facts = str(vl_result or '').strip()
                        conflicts = []
                    if facts or conflicts:
                        body = dict(body, vl_summary=facts, vl_conflicting_phrases=conflicts)
            except (ValueError, OSError, TypeError, KeyError, RuntimeError):
                pass
    result = await _run(_SEQUENCE_EXECUTOR, stills.prepare, body)
    return web.json_response(result, status=200 if result['ok'] else 400)


async def still_prepare_batch(request):
    body = await _object(request)
    validated = await _run(_SEQUENCE_EXECUTOR, stills.validate_batch_context, body)
    if not validated['ok']:
        return web.json_response(validated, status=400)
    state = validated['state']
    if body.get('items'):
        default_cont = body.get('continuity')
        needs_vl = any(
            (item.get('continuity') if item.get('continuity') is not None else default_cont) != 'off'
            and not item.get('vl_summary')
            for item in body['items']
        )
        if needs_vl:
            workflow = body.get('workflow') or body.get('prompt')
            from . import image_descriptions
            if await _run(_FAST_EXECUTOR, image_descriptions.has_continuity_vision, workflow):
                try:
                    contexts = await _run(
                        _SEQUENCE_EXECUTOR,
                        lambda: stills.resolve_continuity_contexts_batch(body, state=state),
                    )
                    if contexts:
                        updated_items = list(body['items'])
                        for idx, plan, folder, prev_prompt, target_prompt in contexts:
                            try:
                                vl_result = await image_descriptions.describe_continuity(
                                    plan['sources'],
                                    folder,
                                    workflow,
                                    previous_prompt=prev_prompt,
                                    target_prompt=target_prompt,
                                    target_kind=plan.get('target_kind', 'first'),
                                    duration_s=plan.get('duration_seconds'),
                                )
                                if isinstance(vl_result, dict):
                                    facts = str(vl_result.get('facts') or '').strip()
                                    conflicts = list(vl_result.get('conflicting_phrases') or [])
                                else:
                                    facts = str(vl_result or '').strip()
                                    conflicts = []
                                if facts or conflicts:
                                    updated_items[idx] = dict(
                                        updated_items[idx],
                                        vl_summary=facts,
                                        vl_conflicting_phrases=conflicts,
                                    )
                            except (ValueError, OSError, TypeError, KeyError, RuntimeError):
                                pass
                        body = dict(body, items=updated_items)
                except (ValueError, OSError, TypeError, KeyError, RuntimeError):
                    pass
    result = await _run(_SEQUENCE_EXECUTOR, lambda: stills.prepare_batch(body, state=state))
    return web.json_response(result, status=200 if result['ok'] else 400)


async def reference_catalog(request):
    try:
        body = await _object(request)
        document = json.loads(body['timeline'])
        assets = await _run(_SEQUENCE_EXECUTOR, reference_assets.catalog, document, body)
        return web.json_response({'ok': True, 'assets': assets})
    except (ValueError, KeyError, TypeError) as error:
        return web.json_response({'ok': False, 'error': str(error)}, status=400)


async def scene_map_preview(request):
    try:
        body = await _object(request)
        from . import scene_maps
        result = await _run(_SEQUENCE_EXECUTOR, scene_maps.preview, body['timeline'], body['box'])
        return web.json_response({'ok': True, **result})
    except (ValueError, KeyError, TypeError) as error:
        return web.json_response({'ok': False, 'error': str(error)}, status=400)


async def reference_approve(request):
    try:
        body = await _object(request)
        if 'approvals' in body:
            approvals = body['approvals']
            timeline = await _run(_SEQUENCE_EXECUTOR, reference_assets.approve_many, json.loads(body['timeline']),
                                  approvals, body)
            approved_keys = [item['asset_key'] for item in approvals]
            return web.json_response({'ok': True, 'timeline': timeline, 'approved_keys': approved_keys})
        timeline = await _run(_SEQUENCE_EXECUTOR, reference_assets.approve, json.loads(body['timeline']),
                              body['asset_key'], body['candidate_id'], body['expected_revision'], body)
        return web.json_response({'ok': True, 'timeline': timeline})
    except (ValueError, KeyError, TypeError, OSError) as error:
        return web.json_response({'ok': False, 'error': str(error)}, status=400)


async def reference_prepare(request):
    result = await _run(_SEQUENCE_EXECUTOR, reference_assets.prepare, await _object(request))
    return web.json_response(result, status=200 if result['ok'] else 400)


async def reference_result(request):
    result = await _run(_SEQUENCE_EXECUTOR, reference_assets.result, await _object(request))
    return web.json_response(result, status=200 if result['ok'] else 400)


async def image_description(request):
    from . import image_descriptions, story_vram
    try:
        body = await _object(request)
        if body is None:
            raise ValueError('The image description request must be a JSON object.')
        return web.json_response(await image_descriptions.handle(body))
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="image_description")
    except (ValueError, OSError, TypeError, KeyError, story_vram.TurnInterruptedError) as error:
        return web.json_response({'ok': False, 'error': str(error)}, status=400)


async def timeline_prepare(request):
    body = await _object(request)
    result = await _run(_SEQUENCE_EXECUTOR, preparation.prepare, body)
    return web.json_response(result, status=200 if result["ok"] else 400)


async def timeline_bible(request):
    body = await _object(request)
    result = await _run(_FAST_EXECUTOR, story_bible.handle, body)
    return web.json_response(result, status=200 if result["ok"] else 400)


async def timeline_instructions(request):
    return web.json_response(await _run(_FAST_EXECUTOR, preparation.instructions))


async def refmod_library(request):
    try:
        return web.json_response({"entries": await _run(_FAST_EXECUTOR, refmods.library)})
    except (ValueError, OSError) as error:
        return web.json_response({"entries": [], "error": str(error)}, status=400)


def _installed_loras():
    import folder_paths
    try:
        names = sorted(str(item) for item in (folder_paths.get_filename_list("loras") or []) if item)
    except Exception:
        names = []
    try:
        continuity_weights = weights_manifest.list_continuity_weights(
            installed_loras=names,
            lora_path_resolver=lambda filename: folder_paths.get_full_path("loras", filename),
        )
    except Exception:
        continuity_weights = []
    return {
        "loras": names,
        "entries": [{"name": name} for name in names],
        "continuity_weights": continuity_weights,
    }


async def lora_library(request):
    try:
        return web.json_response(await _run(_FAST_EXECUTOR, _installed_loras))
    except (ValueError, OSError) as error:
        return web.json_response(
            {"loras": [], "entries": [], "continuity_weights": [], "error": str(error)},
            status=400,
        )


async def refmod_thumbnail(request):
    def _find(name):
        pack, _ = refmods.backend()
        return refmods.thumbnail(refmods.find_mod_path(name, pack))

    try:
        path = await _run(_FAST_EXECUTOR, _find, request.query.get("name", ""))
        if path:
            return web.FileResponse(path)
    except (ValueError, OSError):
        pass
    raise web.HTTPNotFound()


async def _object(request):
    try:
        body = await request.json()
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


async def story_outline(request):
    body = await _object(request)
    if body is None:
        return web.json_response({"ok": False, "error": "The outline request is not a JSON object."}, status=400)
    if body.get("sync") is True:
        def _prepare_sync_outline():
            try:
                tl, sequence = story_writer._resolve_timeline_from_body(body)
                raw_total = body.get("total_seconds")
                total_seconds = None if raw_total is None else float(raw_total)
                if total_seconds is not None and (total_seconds < 0 or total_seconds > story_writer.MAX_TOTAL_SECONDS):
                    raise ValueError(f"total_seconds must be between 0 and {story_writer.MAX_TOTAL_SECONDS}.")
                raw_pacing = body.get("pacing")
                pacing = None if raw_pacing is None or raw_pacing == "" else str(raw_pacing).strip().lower()
                if pacing is not None and pacing not in story_writer.VALID_PACINGS:
                    raise ValueError(f"pacing must be one of {', '.join(story_writer.VALID_PACINGS)}.")
                raw_cc = body.get("clip_count")
                if raw_cc is None or raw_cc == "":
                    clip_count = None
                elif isinstance(raw_cc, bool):
                    raise ValueError(f"clip_count must be an integer between 0 and {story_writer.MAX_PLANNED_BOXES}.")
                else:
                    clip_count = int(raw_cc)
                    if not 0 <= clip_count <= story_writer.MAX_PLANNED_BOXES:
                        raise ValueError(f"clip_count must be an integer between 0 and {story_writer.MAX_PLANNED_BOXES}.")
                raw_replace = body.get("replace_existing")
                replace_existing = None if raw_replace is None else bool(raw_replace)
                update_cast = bool(True if body.get("update_cast") is None else body.get("update_cast"))
                context_frames = int(39 if body.get("context_frames") is None else body.get("context_frames"))
                if context_frames < 0:
                    raise ValueError("context_frames must be non-negative.")
                raw_rendered = body.get("rendered_ids")
                rendered_ids = set(str(r) for r in raw_rendered) if isinstance(raw_rendered, (list, tuple, set)) else set()
                rendered_ids |= story_writer._rendered_box_ids_from_sequence(sequence)
                snapshot = story_writer._resolve_snapshot_from_body(body)
            except (ValueError, TypeError) as err:
                return None, {"ok": False, "error": str(err)}
            return (tl, sequence, total_seconds, pacing, clip_count, replace_existing, update_cast, context_frames, rendered_ids, snapshot), None

        try:
            prepared, error_resp = await _run(_FAST_EXECUTOR, _prepare_sync_outline)
        except (studio_db.StudioStorageError, sqlite3.Error) as error:
            return _storage_error_response(error, route="story_outline")
        if error_resp is not None:
            return web.json_response(error_resp, status=400)
        tl, sequence, total_seconds, pacing, clip_count, replace_existing, update_cast, context_frames, rendered_ids, snapshot = prepared
        jobs = story_writer.WRITER_JOBS
        base_ctx = {
            "snapshot": snapshot,
            "timeline_id": body.get("timeline_id"),
            "settings": body.get("settings") if isinstance(body.get("settings"), dict) else None,
            "comfy": jobs.comfy,
            "sequence": sequence,
            "connected_images": body.get("connected_images"),
            "connected_audios": body.get("connected_audios"),
            "connected_videos": body.get("connected_videos"),
        }
        try:
            result = await story_writer.outline(
                tl,
                total_seconds=total_seconds,
                pacing=pacing,
                clip_count=clip_count,
                replace_existing=replace_existing,
                update_cast=update_cast,
                context_frames=context_frames,
                rendered_ids=rendered_ids,
                backend_ctx=base_ctx,
            )
            return web.json_response({"ok": True, **result})
        except (studio_db.StudioStorageError, sqlite3.Error) as error:
            return _storage_error_response(error, route="story_outline")
        except (ValueError, TypeError, llm.ChatError, RuntimeError) as err:
            return web.json_response({"ok": False, "error": str(err)}, status=400)
    try:
        return web.json_response(story_writer.WRITER_JOBS.start_outline(body))
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="story_outline")


async def story_expand(request):
    body = await _object(request)
    if body is None:
        return web.json_response({"ok": False, "error": "The expand request is not a JSON object."}, status=400)
    try:
        return web.json_response(story_writer.WRITER_JOBS.start_expand(body))
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="story_expand")


async def story_ripple(request):
    body = await _object(request)
    if body is None:
        return web.json_response({"ok": False, "error": "The ripple request is not a JSON object."}, status=400)
    jobs = story_writer.WRITER_JOBS
    jobs.forget()
    refused = jobs.busy()
    if refused is not None:
        return web.json_response(refused)

    def _prepare_ripple():
        try:
            tl, sequence = story_writer._resolve_timeline_from_body(body)
            all_unexpanded = bool(body.get("all_unexpanded", False))
            from_box_id = str(body.get("from_box_id") or "").strip() or None
            if not from_box_id and not all_unexpanded:
                raise ValueError("Starting clip ID is required.")
            include_protected = bool(body.get("include_protected", False))
            all_later = bool(body.get("all_later", False))
            raw_adv = body.get("advanced")
            advanced = None if raw_adv is None else bool(raw_adv)
            update_cast = bool(True if body.get("update_cast") is None else body.get("update_cast"))
            raw_rendered = body.get("rendered_ids")
            rendered_ids = set(str(r) for r in raw_rendered) if isinstance(raw_rendered, (list, tuple, set)) else set()
            rendered_ids |= story_writer._rendered_box_ids_from_sequence(sequence)
            snapshot = story_writer._resolve_snapshot_from_body(body)
        except (ValueError, TypeError) as err:
            return None, {"ok": False, "error": str(err)}
        return (tl, sequence, from_box_id, include_protected, all_later, advanced, update_cast, all_unexpanded, rendered_ids, snapshot), None

    try:
        prepared, error_resp = await _run(_FAST_EXECUTOR, _prepare_ripple)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="story_ripple")
    if error_resp is not None:
        return web.json_response(error_resp)
    jobs.forget()
    refused = jobs.busy()
    if refused is not None:
        return web.json_response(refused)
    tl, sequence, from_box_id, include_protected, all_later, advanced, update_cast, all_unexpanded, rendered_ids, snapshot = prepared
    project_id = str(body.get("project_id") or "").strip()
    base_ctx = {
        "snapshot": snapshot,
        "timeline_id": body.get("timeline_id"),
        "settings": body.get("settings") if isinstance(body.get("settings"), dict) else None,
        "comfy": jobs.comfy,
        "sequence": sequence,
        "connected_images": body.get("connected_images"),
        "connected_audios": body.get("connected_audios"),
        "connected_videos": body.get("connected_videos"),
    }
    return web.json_response(
        jobs._launch(
            "ripple",
            project_id,
            lambda job: story_writer.ripple_downstream(
                tl,
                from_box_id,
                rendered_ids=rendered_ids,
                include_protected=include_protected,
                all_later=all_later,
                advanced=advanced,
                update_cast=update_cast,
                all_unexpanded=all_unexpanded,
                backend_ctx={**base_ctx, "job": job},
            ),
            request_id=body.get("request_id"),
            client=str(body.get("client") or ""),
        )
    )


async def story_write(request):
    body = await _object(request)
    if body is None:
        return web.json_response({"ok": False, "error": "The write story request is not a JSON object."}, status=400)
    jobs = story_writer.WRITER_JOBS
    jobs.forget()
    refused = jobs.busy()
    if refused is not None:
        return web.json_response(refused)

    def _prepare_write():
        try:
            tl, sequence = story_writer._resolve_timeline_from_body(body)
            scope = str(body.get("scope") or "full").strip().lower()
            if scope not in story_writer.VALID_WRITE_SCOPES:
                raise ValueError(f"scope must be one of {', '.join(story_writer.VALID_WRITE_SCOPES)}.")
            raw_total = body.get("total_seconds")
            total_seconds = None if raw_total is None else float(raw_total)
            if total_seconds is not None and (total_seconds < 0 or total_seconds > story_writer.MAX_TOTAL_SECONDS):
                raise ValueError(f"total_seconds must be between 0 and {story_writer.MAX_TOTAL_SECONDS}.")
            raw_pacing = body.get("pacing")
            pacing = None if raw_pacing is None or raw_pacing == "" else str(raw_pacing).strip().lower()
            if pacing is not None and pacing not in story_writer.VALID_PACINGS:
                raise ValueError(f"pacing must be one of {', '.join(story_writer.VALID_PACINGS)}.")
            raw_cc = body.get("clip_count")
            if raw_cc is None or raw_cc == "":
                clip_count = None
            elif isinstance(raw_cc, bool):
                raise ValueError(f"clip_count must be an integer between 0 and {story_writer.MAX_PLANNED_BOXES}.")
            else:
                clip_count = int(raw_cc)
                if not 0 <= clip_count <= story_writer.MAX_PLANNED_BOXES:
                    raise ValueError(f"clip_count must be an integer between 0 and {story_writer.MAX_PLANNED_BOXES}.")
            raw_replace = body.get("replace_existing")
            replace_existing = None if raw_replace is None else bool(raw_replace)
            raw_adv = body.get("advanced")
            advanced = None if raw_adv is None else bool(raw_adv)
            update_cast = bool(True if body.get("update_cast") is None else body.get("update_cast"))
            context_frames = int(39 if body.get("context_frames") is None else body.get("context_frames"))
            if context_frames < 0:
                raise ValueError("context_frames must be non-negative.")
            raw_rendered = body.get("rendered_ids")
            rendered_ids = set(str(r) for r in raw_rendered) if isinstance(raw_rendered, (list, tuple, set)) else set()
            rendered_ids |= story_writer._rendered_box_ids_from_sequence(sequence)
            snapshot = story_writer._resolve_snapshot_from_body(body)
        except (ValueError, TypeError) as err:
            return None, {"ok": False, "error": str(err)}
        return (tl, sequence, scope, total_seconds, pacing, clip_count, replace_existing, advanced, update_cast, context_frames, rendered_ids, snapshot), None

    try:
        prepared, error_resp = await _run(_FAST_EXECUTOR, _prepare_write)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="story_write")
    if error_resp is not None:
        return web.json_response(error_resp)
    jobs.forget()
    refused = jobs.busy()
    if refused is not None:
        return web.json_response(refused)
    tl, sequence, scope, total_seconds, pacing, clip_count, replace_existing, advanced, update_cast, context_frames, rendered_ids, snapshot = prepared
    project_id = str(body.get("project_id") or "").strip()
    base_ctx = {
        "snapshot": snapshot,
        "timeline_id": body.get("timeline_id"),
        "settings": body.get("settings") if isinstance(body.get("settings"), dict) else None,
        "comfy": jobs.comfy,
        "sequence": sequence,
        "connected_images": body.get("connected_images"),
        "connected_audios": body.get("connected_audios"),
        "connected_videos": body.get("connected_videos"),
    }
    return web.json_response(
        jobs._launch(
            "write",
            project_id,
            lambda job: story_writer.write_story(
                tl,
                scope=scope,
                total_seconds=total_seconds,
                pacing=pacing,
                clip_count=clip_count,
                replace_existing=replace_existing,
                advanced=advanced,
                update_cast=update_cast,
                context_frames=context_frames,
                rendered_ids=rendered_ids,
                backend_ctx={**base_ctx, "job": job},
            ),
            request_id=body.get("request_id"),
            client=str(body.get("client") or ""),
        )
    )


async def story_cast(request):
    body = await _object(request)
    if body is None:
        return web.json_response({"ok": False, "error": "The cast request is not a JSON object."}, status=400)
    jobs = story_writer.WRITER_JOBS
    jobs.forget()
    refused = jobs.busy()
    if refused is not None:
        return web.json_response(refused)

    def _prepare_cast():
        try:
            tl, sequence = story_writer._resolve_timeline_from_body(body)
            instruction = str(body.get("instruction") or "").strip()
            mode = str(body.get("mode") or "sync").strip().lower()
            if mode not in story_writer.VALID_CAST_MODES:
                raise ValueError(f"mode must be one of {', '.join(story_writer.VALID_CAST_MODES)}.")
            bind_clips = bool(True if body.get("bind_clips") is None else body.get("bind_clips"))
            snapshot = story_writer._resolve_snapshot_from_body(body)
        except (ValueError, TypeError) as err:
            return None, {"ok": False, "error": str(err)}
        return (tl, sequence, instruction, mode, bind_clips, snapshot), None

    try:
        prepared, error_resp = await _run(_FAST_EXECUTOR, _prepare_cast)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="story_cast")
    if error_resp is not None:
        return web.json_response(error_resp)
    jobs.forget()
    refused = jobs.busy()
    if refused is not None:
        return web.json_response(refused)
    tl, sequence, instruction, mode, bind_clips, snapshot = prepared
    project_id = str(body.get("project_id") or "").strip()
    base_ctx = {
        "snapshot": snapshot,
        "timeline_id": body.get("timeline_id"),
        "settings": body.get("settings") if isinstance(body.get("settings"), dict) else None,
        "comfy": jobs.comfy,
        "sequence": sequence,
        "connected_images": body.get("connected_images"),
        "connected_audios": body.get("connected_audios"),
        "connected_videos": body.get("connected_videos"),
    }
    return web.json_response(
        jobs._launch(
            "cast",
            project_id,
            lambda job: story_writer.generate_cast(
                tl,
                instruction=instruction,
                mode=mode,
                bind_clips=bind_clips,
                backend_ctx={**base_ctx, "job": job},
            ),
            request_id=body.get("request_id"),
            client=str(body.get("client") or ""),
        )
    )


def _validate_optional_sequence(body: dict) -> None:
    raw_seq = body.get("sequence")
    if raw_seq is None:
        return
    if not isinstance(raw_seq, str):
        raise ValueError("sequence must be a string.")
    if raw_seq.strip():
        store.validate_name(raw_seq)


async def story_chunk_edit(request):
    body = await _object(request)
    if body is None:
        return web.json_response({"ok": False, "error": "The chunk edit request is not a JSON object."}, status=400)
    try:
        _validate_optional_sequence(body)
        tl, sequence = await _run(_FAST_EXECUTOR, story_writer._resolve_timeline_from_body, body)
        snapshot = await _run(_FAST_EXECUTOR, story_writer._resolve_snapshot_from_body, body)
        raw_ctx = body.get("context_frames")
        if raw_ctx is None:
            context_frames = 39
        elif isinstance(raw_ctx, bool) or not isinstance(raw_ctx, int) or raw_ctx < 0:
            raise ValueError("context_frames must be a non-negative integer.")
        else:
            context_frames = raw_ctx
        backend_ctx = {
            "snapshot": snapshot,
            "timeline_id": body.get("timeline_id"),
            "settings": body.get("settings") if isinstance(body.get("settings"), dict) else None,
            "comfy": story_writer.WRITER_JOBS.comfy,
            "sequence": sequence,
            "connected_images": body.get("connected_images"),
            "connected_audios": body.get("connected_audios"),
            "connected_videos": body.get("connected_videos"),
        }
        result = await story_writer.draft_chunk_edit(
            tl,
            body.get("box_id"),
            body.get("patch_id"),
            patch_kind=body.get("patch_kind"),
            instruction=str(body.get("instruction") or ""),
            history=body.get("history"),
            in_frame=body.get("in_frame"),
            out_frame=body.get("out_frame"),
            exit_mode=body.get("exit_mode"),
            audio_mode=body.get("audio_mode"),
            loosen_ref=body.get("loosen_ref"),
            current_prompt=body.get("current_prompt"),
            context_frames=context_frames,
            chunk_media_mode=body.get("chunk_media_mode"),
            visual_boxes=body.get("visual_boxes"),
            backend_ctx=backend_ctx,
        )
        return web.json_response(result)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="story_chunk_edit")
    except (ValueError, TypeError, KeyError, OSError, llm.ChatError, av.error.FFmpegError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def story_bridge_draft(request):
    body = await _object(request)
    if body is None:
        return web.json_response({"ok": False, "error": "The bridge draft request is not a JSON object."}, status=400)
    try:
        _validate_optional_sequence(body)
        tl, sequence = await _run(_FAST_EXECUTOR, story_writer._resolve_timeline_from_body, body)
        snapshot = await _run(_FAST_EXECUTOR, story_writer._resolve_snapshot_from_body, body)
        raw_frames = body.get("bridge_frames")
        if raw_frames is None:
            bridge_frames = None
        elif isinstance(raw_frames, bool) or not isinstance(raw_frames, int) or raw_frames <= 0:
            raise ValueError("bridge_frames must be a positive integer.")
        else:
            bridge_frames = raw_frames

        raw_mode = body.get("bridge_mode")
        if raw_mode is not None and (not isinstance(raw_mode, str) or raw_mode not in ("insert", "flf2va", "edit")):
            raise ValueError("bridge_mode must be 'insert', 'flf2va', or 'edit'.")

        def _opt_pos_int(field_name):
            val = body.get(field_name)
            if val is None:
                return None
            if isinstance(val, bool) or not isinstance(val, int) or val <= 0:
                raise ValueError(f"{field_name} must be a positive integer.")
            return val

        left_frames = _opt_pos_int("left_frames")
        right_frames = _opt_pos_int("right_frames")
        raw_camera = body.get("camera")
        if raw_camera is not None and not isinstance(raw_camera, dict):
            raise ValueError("camera must be a JSON object.")
        raw_seam = body.get("seam_mode")
        if raw_seam is not None and (not isinstance(raw_seam, str) or raw_seam not in ("auto", "motion_blur", "rack_focus", "foreground_pass")):
            raise ValueError("seam_mode must be 'auto', 'motion_blur', 'rack_focus', or 'foreground_pass'.")
        raw_audio_mode = body.get("audio_mode")
        if raw_audio_mode is not None and (not isinstance(raw_audio_mode, str) or raw_audio_mode not in ("keep_original", "regenerate")):
            raise ValueError("audio_mode must be 'keep_original' or 'regenerate'.")

        backend_ctx = {
            "snapshot": snapshot,
            "timeline_id": body.get("timeline_id"),
            "settings": body.get("settings") if isinstance(body.get("settings"), dict) else None,
            "comfy": story_writer.WRITER_JOBS.comfy,
            "sequence": sequence,
            "connected_images": body.get("connected_images"),
            "connected_audios": body.get("connected_audios"),
            "connected_videos": body.get("connected_videos"),
        }
        result = await story_writer.draft_bridge_prompt(
            tl,
            body.get("before_box_id"),
            body.get("after_box_id"),
            instruction=str(body.get("instruction") or ""),
            bridge_frames=bridge_frames,
            bridge_mode=raw_mode,
            left_frames=left_frames,
            right_frames=right_frames,
            camera=raw_camera,
            seam_mode=raw_seam,
            audio_mode=raw_audio_mode,
            backend_ctx=backend_ctx,
        )
        return web.json_response(result)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="story_bridge_draft")
    except (ValueError, TypeError, KeyError, OSError, llm.ChatError, av.error.FFmpegError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def prompt_field_assist(request):
    body = await _object(request)
    if body is None:
        return web.json_response({"ok": False, "error": "The field assist request is not a JSON object."}, status=400)
    try:
        result = await field_assist.assist_field(body, comfy=story_writer.WRITER_JOBS.comfy)
        return web.json_response(result)
    except field_assist.FieldAssistBusyError as error:
        return web.json_response({"ok": False, "error": str(error)}, status=409)
    except field_assist.FieldAssistError as error:
        return web.json_response({"ok": False, "error": str(error)}, status=500)
    except (ValueError, TypeError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def prompt_block_assist(request):
    body = await _object(request)
    if body is None:
        return web.json_response({"ok": False, "error": "The block assist request is not a JSON object."}, status=400)
    try:
        result = await field_assist.assist_block(body, comfy=story_writer.WRITER_JOBS.comfy)
        return web.json_response(result)
    except field_assist.FieldAssistBusyError as error:
        return web.json_response({"ok": False, "error": str(error)}, status=409)
    except field_assist.FieldAssistError as error:
        return web.json_response({"ok": False, "error": str(error)}, status=500)
    except (ValueError, TypeError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def story_check_start(request):
    body = await _object(request)
    if body is None:
        return web.json_response({"ok": False, "error": "The check request is not a JSON object."})
    jobs = story_writer.WRITER_JOBS
    jobs.forget()
    refused = jobs.busy()
    if refused is not None:
        return web.json_response(refused)

    def _prepare_check():
        from . import story_check
        if jobs.comfy.busy():
            return None, {"ok": False, "error": story_check.RENDERING}
        try:
            ctx = story_check.read(
                body.get("prompt"),
                body.get("story"),
                body.get("boxes"),
                timeline_id=body.get("timeline_id") or body.get("timeline"),
                settings=body.get("settings"),
                sequence=body.get("sequence"),
            )
        except ValueError as err:
            return None, {"ok": False, "error": str(err)}
        return ctx, None

    try:
        ctx, error_resp = await _run(_FAST_EXECUTOR, _prepare_check)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="story_check_start")
    if error_resp is not None:
        return web.json_response(error_resp)
    jobs.forget()
    refused = jobs.busy()
    if refused is not None:
        return web.json_response(refused)
    from . import story_check
    job = story_check.CheckJob(ctx, str(body.get("client") or ""), str(body.get("project_id") or body.get("graph") or ""))
    job.agent_request_id = str(body.get("request_id") or "").strip() or None
    job.updated = lambda item: jobs.updated(item)
    jobs.jobs[job.id] = job
    job.task = asyncio.get_running_loop().create_task(story_check.run(jobs, job))
    return web.json_response({"ok": True, "job": job.id, "timeline": ctx.timeline_id, "kind": "check"})


async def still_prompt_prepare(request):
    body = await _object(request)
    if body is None:
        return web.json_response({'ok': False, 'error': 'The still prompt request is not a JSON object.'})
    try:
        return web.json_response(story_writer.WRITER_JOBS.start_still_prompts(body))
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="still_prompt_prepare")


async def still_prompt_instructions(request):
    return web.json_response({'ok': True, 'instructions': still_prompt_preparation.DEFAULT_INSTRUCTIONS})


async def story_job_view(request):
    query = request.query
    job_id = query.get("id", "")
    request_id = query.get("request_id", "")
    view = story_writer.WRITER_JOBS.poll(job_id, request_id=request_id or None)
    if view is not None:
        return web.json_response(view)
    return web.json_response({"state": "unknown"})


async def story_cancel(request):
    body = await _object(request) or {}
    job_id = str(body.get("job") or body.get("id") or "")
    cancelled = story_writer.WRITER_JOBS.cancel(job_id)
    if cancelled is not None:
        return web.json_response(cancelled)
    return web.json_response({"ok": False})


async def story_key(request):
    body = await _object(request)
    if body is None:
        return web.json_response({"ok": False, "error": "The key request is not a JSON object."})
    try:
        hosts = await _run(_FAST_EXECUTOR, story_keys.save, str(body.get("base_url") or ""), str(body.get("key") or ""))
    except ValueError as error:
        return web.json_response({"ok": False, "error": str(error)})
    return web.json_response({"ok": True, "hosts": hosts})


async def story_hosts(request):
    return web.json_response({"ok": True, "hosts": await _run(_FAST_EXECUTOR, story_keys.hosts)})


_STORY_SETTINGS_KEYS = ("base_url", "model", "pictures", "thinking", "preferred_backend", "chunk_media_mode")


def _story_settings_payload(settings, snapshot=None, timeline_id=None):
    base_url = settings.get("base_url") or ""
    saved_hosts = story_keys.hosts()
    host = None
    has_key = False
    if base_url:
        try:
            host = story_keys.host_of(base_url)
            has_key = host in saved_hosts
        except ValueError:
            host = None
            has_key = False
    detected = story_backend.detect_text_generator(snapshot, timeline_id) if isinstance(snapshot, dict) else None
    active_backend = story_backend.resolve_backend(snapshot, timeline_id, settings)
    chunk_media_route = story_backend.resolve_chunk_media_mode(
        snapshot if active_backend == "comfy_node" else None,
        timeline_id if active_backend == "comfy_node" else None,
        requested_mode=settings.get("chunk_media_mode", "auto"),
    )
    return {
        "ok": True,
        "settings": settings,
        "host": host,
        "has_key": has_key,
        "hosts": saved_hosts,
        "text_generator": detected,
        "active_backend": active_backend,
        "chunk_media_route": chunk_media_route,
    }


async def story_settings_view(request):
    try:
        settings = await _run(_FAST_EXECUTOR, story_backend.load_ai_settings)
        snapshot = None
        project_id = request.query.get("project_id")
        if project_id:
            snap_record = await _run(_FAST_EXECUTOR, project_store.load_workflow_snapshot, project_id)
            if isinstance(snap_record, dict) and isinstance(snap_record.get("workflow_api"), dict):
                snapshot = snap_record["workflow_api"]
        timeline_id = request.query.get("timeline_id")
        payload = await _run(_FAST_EXECUTOR, _story_settings_payload, settings, snapshot=snapshot, timeline_id=timeline_id)
        return web.json_response(payload)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="story_settings_view")
    except (ValueError, OSError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def story_settings_save(request):
    try:
        body = await _object(request)
        if body is None:
            raise ValueError("The story settings request must be a JSON object.")
        if "settings" in body:
            nested = body.get("settings")
            if not isinstance(nested, dict):
                raise ValueError("AI settings must be a JSON object.")
            updates = nested
        else:
            updates = {key: body[key] for key in _STORY_SETTINGS_KEYS if key in body}
        if updates:
            settings = await _run(_FAST_EXECUTOR, story_backend.save_ai_settings, updates)
        else:
            settings = await _run(_FAST_EXECUTOR, story_backend.load_ai_settings)
        snapshot = body.get("snapshot") if isinstance(body.get("snapshot"), dict) else body.get("prompt")
        if not isinstance(snapshot, dict):
            snapshot = None
        if snapshot is None:
            project_id = body.get("project_id") or request.query.get("project_id")
            if project_id:
                snap_record = await _run(_FAST_EXECUTOR, project_store.load_workflow_snapshot, project_id)
                if isinstance(snap_record, dict) and isinstance(snap_record.get("workflow_api"), dict):
                    snapshot = snap_record["workflow_api"]
        timeline_id = body.get("timeline_id") or request.query.get("timeline_id")
        payload = await _run(_FAST_EXECUTOR, _story_settings_payload, settings, snapshot=snapshot, timeline_id=timeline_id)
        return web.json_response(payload)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="story_settings_save")
    except (ValueError, OSError, TypeError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def story_templates_view(request):
    return web.json_response(await _run(_FAST_EXECUTOR, story_templates.listing))


async def projects_list(request):
    try:
        query = getattr(request, "query", None) or {}
        seq = str(query.get("sequence", "") or "").strip()
        if seq:
            matched_id = await _run(_FAST_EXECUTOR, project_store.find_project_by_sequence, seq)
            matching = await _run(_FAST_EXECUTOR, project_store.list_projects_by_sequence, seq)
            return web.json_response({"projects": matching, "project_id": matched_id})
        return web.json_response({"projects": await _run(_FAST_EXECUTOR, project_store.list_projects)})
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="projects_list")
    except (ValueError, OSError) as error:
        return web.json_response({"error": str(error)}, status=400)


async def project_by_sequence(request):
    try:
        seq = request.match_info["sequence"]
        matched_id = await _run(_FAST_EXECUTOR, project_store.find_project_by_sequence, seq)
        return web.json_response({"ok": True, "sequence": seq, "project_id": matched_id})
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="project_by_sequence")
    except (ValueError, OSError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def project_load(request):
    try:
        pid = request.match_info["id"]
        query = getattr(request, "query", None) or {}
        if str(query.get("meta", "")).lower() in ("1", "true", "yes"):
            meta = await _run(_FAST_EXECUTOR, project_store.load_current_meta, pid)
            if meta is None:
                return web.json_response({"error": f"Project {pid!r} not found."}, status=404)
            return web.json_response(meta)
        project = await _run(_FAST_EXECUTOR, project_store.load_current, pid)
        if project is None:
            return web.json_response({"error": f"Project {pid!r} not found."}, status=404)
        checkpoint_payload = None
        if "checkpoint_id" in query:
            raw_cid = str(query.get("checkpoint_id") or "").strip()
            try:
                checkpoint_payload = await _run(_FAST_EXECUTOR, project_store.get_checkpoint, pid, raw_cid)
            except KeyError as missing:
                msg = missing.args[0] if missing.args else f"Checkpoint {raw_cid!r} not found."
                return web.json_response({"error": msg}, status=404)
        checkpoints = await _run(_FAST_EXECUTOR, project_store.list_checkpoints, pid)
        snapshot = await _run(_FAST_EXECUTOR, project_store.load_workflow_snapshot, pid)
        payload = {"project": project, "checkpoints": checkpoints}
        if snapshot is not None:
            payload["workflow_snapshot"] = snapshot
        if checkpoint_payload is not None:
            payload["checkpoint"] = checkpoint_payload
        return web.json_response(payload)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="project_load")
    except (ValueError, OSError, KeyError) as error:
        return web.json_response({"error": str(error)}, status=400)


async def project_save(request):
    try:
        pid = request.match_info["id"]
        body = await _object(request)
        if body is None:
            raise ValueError("Project save request must be a JSON object.")
        sequence = body.get("sequence")
        if sequence is None:
            existing = await _run(_FAST_EXECUTOR, project_store.load_current, pid)
            sequence = (existing.get("sequence") if existing else None) or "timeline"
        result = await _run(
            _FAST_EXECUTOR,
            project_store.save_current,
            pid,
            title=body.get("title"),
            sequence=sequence,
            timeline=body.get("timeline"),
            story_settings=body.get("story_settings"),
            expected_revision=body.get("expected_revision"),
            client_id=str(body.get("client_id") or ""),
            folder=body.get("folder"),
            enforce_track_locks=True,
        )
        return web.json_response(result, status=409 if result.get("conflict") else 200)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="project_save")
    except (ValueError, OSError, KeyError, TypeError) as error:
        return web.json_response({"error": str(error)}, status=400)


async def project_snapshot(request):
    try:
        pid = request.match_info["id"]
        body = await _object(request)
        if body is None:
            raise ValueError("Workflow snapshot request must be a JSON object.")
        result = await _run(
            _FAST_EXECUTOR,
            project_store.save_workflow_snapshot,
            pid,
            body.get("workflow_ui"),
            body.get("workflow_api"),
        )
        return web.json_response(result)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="project_snapshot")
    except (ValueError, OSError, KeyError, TypeError) as error:
        return web.json_response({"error": str(error)}, status=400)


async def project_backup_settings_get(request):
    try:
        settings = await _run(_FAST_EXECUTOR, project_store.load_backup_settings)
        return web.json_response({"ok": True, "settings": settings})
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="project_backup_settings_get")
    except (ValueError, OSError, KeyError, TypeError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def project_backup_settings_save(request):
    try:
        body = await _object(request)
        if body is None:
            raise ValueError("Backup settings request must be a JSON object.")
        if "settings" in body:
            nested = body.get("settings")
            if not isinstance(nested, dict):
                raise ValueError("Backup settings must be a JSON object.")
            updates = nested
        else:
            updates = {
                key: body[key]
                for key in project_store.DEFAULT_BACKUP_SETTINGS
                if key in body
            }
        settings = await _run(_FAST_EXECUTOR, project_store.save_backup_settings, updates)
        return web.json_response({"ok": True, "settings": settings})
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="project_backup_settings_save")
    except (ValueError, OSError, KeyError, TypeError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def project_checkpoint_save(request):
    try:
        pid = request.match_info["id"]
        body = await _object(request)
        if body is None:
            raise ValueError("Checkpoint request must be a JSON object.")
        timeline = body.get("timeline")
        sequence = body.get("sequence")
        if timeline is None or sequence is None:
            current = await _run(_FAST_EXECUTOR, project_store.load_current, pid)
            if current is not None:
                if timeline is None:
                    timeline = current.get("timeline")
                if sequence is None:
                    sequence = current.get("sequence")
        checkpoint = await _run(
            _FAST_EXECUTOR,
            project_store.save_checkpoint,
            pid,
            body.get("name"),
            timeline=timeline,
            sequence=sequence,
            kind=body.get("kind", "manual"),
        )
        return web.json_response({
            "checkpoint": checkpoint,
            "skipped": bool(checkpoint.get("skipped", False)),
        })
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="project_checkpoint_save")
    except (ValueError, OSError, KeyError, TypeError) as error:
        return web.json_response({"error": str(error)}, status=400)


async def project_checkpoint_restore(request):
    try:
        pid = request.match_info["id"]
        cid = request.match_info["cid"]
        body = await _object(request) or {}
        result = await _run(
            _FAST_EXECUTOR,
            project_store.restore_checkpoint,
            pid,
            cid,
            client_id=str(body.get("client_id") or ""),
        )
        return web.json_response(result)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="project_checkpoint_restore")
    except (ValueError, OSError, KeyError, TypeError) as error:
        return web.json_response({"error": str(error)}, status=400)


async def project_checkpoint_delete(request):
    try:
        pid = request.match_info["id"]
        cid = request.match_info["cid"]
        result = await _run(_FAST_EXECUTOR, project_store.delete_checkpoint, pid, cid)
        return web.json_response(result)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="project_checkpoint_delete")
    except (ValueError, OSError, KeyError, TypeError) as error:
        return web.json_response({"error": str(error)}, status=400)


async def project_checkpoint_diff(request):
    from . import checkpoint_diff

    try:
        pid = request.match_info["id"]
        cid = request.match_info["cid"]
        body = {}
        if getattr(request, "can_read_body", True):
            raw_body = await _object(request)
            if raw_body is not None:
                body = raw_body
        project = await _run(_FAST_EXECUTOR, project_store.load_current, pid)
        if project is None:
            return web.json_response({"ok": False, "error": f"Project {pid!r} not found."}, status=404)
        try:
            cp = await _run(_FAST_EXECUTOR, project_store.get_checkpoint, pid, cid)
        except KeyError as missing:
            msg = missing.args[0] if missing.args else f"Checkpoint {cid!r} not found."
            return web.json_response({"ok": False, "error": msg}, status=404)
        cur_tl = body.get("current_timeline") if body.get("current_timeline") is not None else (project.get("timeline") or {})
        snap_tl = cp.get("timeline") or {}
        cur_takes = body.get("current_active_takes")
        snap_takes = body.get("snapshot_active_takes") if body.get("snapshot_active_takes") is not None else cp.get("active_takes")
        diff_res = await _run(
            _FAST_EXECUTOR,
            checkpoint_diff.diff_timelines,
            cur_tl,
            snap_tl,
            current_active_takes=cur_takes,
            snapshot_active_takes=snap_takes,
        )
        return web.json_response({
            "ok": True,
            "project_id": pid,
            "checkpoint_id": cid,
            "checkpoint": {
                "id": cp["id"],
                "name": cp.get("name") or "Checkpoint",
                "created": cp.get("created") or "",
            },
            "diff": diff_res,
        })
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="project_checkpoint_diff")
    except (ValueError, OSError, KeyError, TypeError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def project_checkpoint_cherry_pick(request):
    from . import checkpoint_diff

    try:
        pid = request.match_info["id"]
        cid = request.match_info["cid"]
        body = await _object(request)
        if body is None:
            return web.json_response({"ok": False, "error": "Cherry-pick request must be a JSON object."}, status=400)
        selection = body.get("selection")
        if not isinstance(selection, dict):
            return web.json_response({"ok": False, "error": "Cherry-pick requires a 'selection' object."}, status=400)
        project = await _run(_FAST_EXECUTOR, project_store.load_current, pid)
        if project is None:
            return web.json_response({"ok": False, "error": f"Project {pid!r} not found."}, status=404)
        try:
            cp = await _run(_FAST_EXECUTOR, project_store.get_checkpoint, pid, cid)
        except KeyError as missing:
            msg = missing.args[0] if missing.args else f"Checkpoint {cid!r} not found."
            return web.json_response({"ok": False, "error": msg}, status=404)

        cur_tl = body.get("current_timeline") if body.get("current_timeline") is not None else (project.get("timeline") or {})
        snap_tl = cp.get("timeline") or {}
        raw_ctx = body.get("context_frames", checkpoint_diff.DEFAULT_CONTEXT_FRAMES)
        if isinstance(raw_ctx, bool):
            raise ValueError("context_frames must be an integer.")
        context_frames = int(raw_ctx)

        restored_tl = await _run(
            _FAST_EXECUTOR,
            checkpoint_diff.apply_selective_restore,
            cur_tl,
            snap_tl,
            selection,
            context_frames=context_frames,
        )
        want_save = bool(body.get("save", True))
        if not want_save:
            return web.json_response({
                "ok": True,
                "project_id": pid,
                "checkpoint_id": cid,
                "saved": False,
                "timeline": restored_tl,
            })

        save_res = await _run(
            _FAST_EXECUTOR,
            project_store.save_current,
            pid,
            title=project.get("title"),
            sequence=project.get("sequence") or "timeline",
            timeline=restored_tl,
            story_settings=project.get("story_settings"),
            expected_revision=body.get("expected_revision"),
            client_id=str(body.get("client_id") or ""),
            folder=project.get("folder"),
            enforce_track_locks=True,
        )
        if save_res.get("conflict"):
            return web.json_response(
                {
                    "ok": False,
                    "conflict": True,
                    "project_id": pid,
                    "checkpoint_id": cid,
                    "saved": False,
                    **save_res,
                },
                status=409,
            )
        saved_proj = await _run(_FAST_EXECUTOR, project_store.load_current, pid)
        return web.json_response({
            "ok": True,
            "project_id": pid,
            "checkpoint_id": cid,
            "saved": True,
            "timeline": restored_tl,
            "project": saved_proj,
            "revision": save_res.get("revision"),
            "updated": save_res.get("updated"),
        })
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="project_checkpoint_cherry_pick")
    except (ValueError, OSError, KeyError, TypeError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def project_duplicate(request):
    try:
        pid = request.match_info["id"]
        body = await _object(request) or {}
        project = await _run(_FAST_EXECUTOR, project_store.duplicate_project, pid, body.get("title"))
        return web.json_response({"project": project})
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="project_duplicate")
    except (ValueError, OSError, KeyError, TypeError) as error:
        return web.json_response({"error": str(error)}, status=400)


async def project_delete(request):
    try:
        pid = request.match_info["id"]
        query = getattr(request, "query", None) or {}
        body = await _object(request) or {}
        delete_media = (
            bool(body.get("delete_media", False))
            or str(query.get("delete_media", "")).lower() in ("1", "true", "yes")
        )
        executor = _SEQUENCE_EXECUTOR if delete_media else _FAST_EXECUTOR
        result = await _run(executor, project_store.delete_project, pid, delete_media=delete_media)
        return web.json_response(result)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="project_delete")
    except (ValueError, OSError, KeyError, TypeError, APIError) as error:
        return web.json_response({"error": str(error)}, status=400)


async def project_export(request):
    try:
        pid = request.match_info["id"]
        archive = await _run(_FAST_EXECUTOR, project_store.export_json, pid)
        return web.json_response(archive)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="project_export")
    except (ValueError, OSError, KeyError, TypeError) as error:
        return web.json_response({"error": str(error)}, status=400)


_ARCHIVE_FOLDER_FIELD_MAX_BYTES = 4096


def _archive_download_name(raw_seq, fallback_id):
    safe_seq = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(raw_seq or fallback_id)).strip("._") or "project"
    return f"{safe_seq}.h3c-archive.zip"


def _create_export_archive_temp(stage_dir):
    os.makedirs(stage_dir, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=stage_dir, prefix=".export_archive_", suffix=".zip")
    os.close(fd)
    return tmp_path


async def project_export_archive(request):
    tmp_path = None
    prepared = False
    resp = None
    pending_tmp = None
    pending_export = None
    pending_open = None
    cancel_event = threading.Event()
    try:
        pid = request.match_info["id"]
        preflight = str(request.query.get("preflight", "0")).strip().lower() in ("1", "true", "yes")
        if preflight:
            info = await _run(_FAST_EXECUTOR, project_store.check_export_archive, pid)
            download_name = _archive_download_name(info.get("sequence"), pid)
            return web.json_response({"ok": True, "project_id": pid, "filename": download_name})

        include_archived_takes = str(request.query.get("include_archived_takes", "0")).strip().lower() in (
            "1",
            "true",
            "yes",
        )
        stage_dir = continuity.sequences_root()
        pending_tmp = _run(_SEQUENCE_EXECUTOR, _create_export_archive_temp, stage_dir)
        try:
            tmp_path = await asyncio.shield(pending_tmp)
            pending_tmp = None
        except asyncio.CancelledError:
            def _cleanup_orphaned_tmp(fut):
                if not fut.cancelled() and fut.exception() is None:
                    orphan = fut.result()
                    if orphan:
                        _SEQUENCE_EXECUTOR.submit(_cleanup_import_upload_temp, orphan)
            pending_tmp.add_done_callback(_cleanup_orphaned_tmp)
            raise
        pending_export = _run(
            _SEQUENCE_EXECUTOR,
            project_store.export_archive,
            pid,
            tmp_path,
            include_archived_takes=include_archived_takes,
            cancel_event=cancel_event,
        )
        manifest = await asyncio.shield(pending_export)
        pending_export = None
        raw_seq = (manifest.get("metadata") or {}).get("sequence") or pid
        download_name = _archive_download_name(raw_seq, pid)
        file_size = await _run(_FAST_EXECUTOR, os.path.getsize, tmp_path)

        resp = web.StreamResponse(
            status=200,
            headers={
                "Content-Type": "application/zip",
                "Content-Disposition": f'attachment; filename="{download_name}"',
                "Content-Length": str(file_size),
            },
        )
        await resp.prepare(request)
        prepared = True
        pending_open = _run(_SEQUENCE_EXECUTOR, open, tmp_path, "rb")
        try:
            handle = await asyncio.shield(pending_open)
            pending_open = None
        except asyncio.CancelledError:
            def _close_orphaned_export_handle(fut, path=tmp_path):
                if not fut.cancelled() and fut.exception() is None:
                    h = fut.result()
                    def _close_and_unlink():
                        try:
                            h.close()
                        finally:
                            _cleanup_import_upload_temp(path)
                    _SEQUENCE_EXECUTOR.submit(_close_and_unlink)
            pending_open.add_done_callback(_close_orphaned_export_handle)
            raise
        pending_read = None
        try:
            while True:
                pending_read = _run(_SEQUENCE_EXECUTOR, handle.read, 1024 * 1024)
                chunk = await asyncio.shield(pending_read)
                pending_read = None
                if not chunk:
                    break
                await resp.write(chunk)
        finally:
            if pending_read is not None and not pending_read.done():
                try:
                    await asyncio.shield(pending_read)
                except BaseException:
                    pass
            try:
                await asyncio.shield(_run(_SEQUENCE_EXECUTOR, handle.close))
            except BaseException:
                pass
        await resp.write_eof()
        return resp
    except ConnectionResetError:
        if prepared:
            return resp
        return web.json_response({"error": "Client connection reset during archive export."}, status=499)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        if prepared:
            raise
        return _storage_error_response(error, route="project_export_archive")
    except (ValueError, OSError, KeyError, TypeError) as error:
        if prepared:
            raise
        return web.json_response({"error": str(error)}, status=400)
    finally:
        if pending_tmp is not None:
            try:
                created_path = await asyncio.shield(pending_tmp)
                if not tmp_path and created_path:
                    tmp_path = created_path
            except BaseException:
                pass
        if pending_open is not None:
            try:
                orphan_handle = await asyncio.shield(pending_open)
            except BaseException:
                orphan_handle = None
            if orphan_handle is not None:
                try:
                    await asyncio.shield(_run(_SEQUENCE_EXECUTOR, orphan_handle.close))
                except BaseException:
                    pass
        if pending_export is not None and not pending_export.done():
            cancel_event.set()
            try:
                await asyncio.shield(pending_export)
            except BaseException:
                pass
        if tmp_path:
            try:
                await asyncio.shield(_run(_SEQUENCE_EXECUTOR, _cleanup_import_upload_temp, tmp_path))
            except BaseException:
                pass


async def project_export_dataset(request):
    try:
        pid = request.match_info["id"]
        body = await _object(request)
        if body is None:
            body = {}
        result = await _run(
            _SEQUENCE_EXECUTOR,
            dataset_export.export_project_dataset,
            pid,
            output_dir=body.get("output_dir"),
            min_rating=body.get("min_rating", 0),
            required_tags=body.get("required_tags"),
            excluded_tags=body.get("excluded_tags"),
            active_only=body.get("active_only", False),
            continuation_only=body.get("continuation_only", False),
            include_lineage_parents=body.get("include_lineage_parents", True),
            include_kinds=body.get("include_kinds"),
            include_partial_patches=body.get("include_partial_patches", False),
            include_video=body.get("include_video", True),
            include_overlap=body.get("include_overlap", True),
            link_mode=body.get("link_mode", "hardlink"),
            overwrite=body.get("overwrite", False),
            dry_run=body.get("dry_run", False),
        )
        return web.json_response(result)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="project_export_dataset")
    except (ValueError, OSError, KeyError, TypeError, APIError) as error:
        return web.json_response({"error": str(error)}, status=400)


async def datasets_export(request):
    try:
        body = await _object(request)
        if body is None:
            body = {}
        result = await _run(
            _SEQUENCE_EXECUTOR,
            dataset_export.export_corpus_dataset,
            project_ids=body.get("project_ids"),
            folder=body.get("folder"),
            output_dir=body.get("output_dir"),
            min_rating=body.get("min_rating", 0),
            required_tags=body.get("required_tags"),
            excluded_tags=body.get("excluded_tags"),
            active_only=body.get("active_only", False),
            continuation_only=body.get("continuation_only", False),
            include_lineage_parents=body.get("include_lineage_parents", True),
            include_kinds=body.get("include_kinds"),
            include_partial_patches=body.get("include_partial_patches", False),
            include_video=body.get("include_video", True),
            include_overlap=body.get("include_overlap", True),
            link_mode=body.get("link_mode", "hardlink"),
            overwrite=body.get("overwrite", False),
            dry_run=body.get("dry_run", False),
            test_fraction=body.get("test_fraction", 0.25),
            split_seed=body.get("split_seed", 42),
        )
        return web.json_response(result)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="datasets_export")
    except (ValueError, OSError, KeyError, TypeError, APIError) as error:
        return web.json_response({"error": str(error)}, status=400)


async def project_import(request):
    try:
        body = await _object(request)
        if body is None:
            raise ValueError("Project import request must be a JSON object.")
        project = await _run(
            _FAST_EXECUTOR,
            project_store.import_json,
            body,
            folder=body.get("folder"),
        )
        return web.json_response({"project": project})
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="project_import")
    except (ValueError, OSError, KeyError, TypeError) as error:
        return web.json_response({"error": str(error)}, status=400)


async def project_import_archive(request):
    """Stream a multipart `.h3c-archive.zip` upload to disk and restore it into a new independent project."""
    tmp_path = None
    pending_open = None
    pending_import = None
    cancel_event = threading.Event()
    try:
        if request.content_type != "multipart/form-data":
            raise ValueError("Project archive import must be multipart/form-data.")
        reader = await request.multipart()
        folder = None
        saw_archive = False
        total_bytes = 0
        total_upload_bytes = 0
        max_bytes = int(project_archive.ARCHIVE_MAX_BYTES)

        while True:
            field = await reader.next()
            if field is None:
                break
            if field.name == "folder":
                folder_chunks = []
                folder_bytes = 0
                while True:
                    chunk = await field.read_chunk(1024)
                    if not chunk:
                        break
                    folder_bytes += len(chunk)
                    total_upload_bytes += len(chunk)
                    if folder_bytes > _ARCHIVE_FOLDER_FIELD_MAX_BYTES:
                        raise ValueError("Folder field exceeds maximum allowed length.")
                    if total_upload_bytes > max_bytes:
                        raise ValueError(
                            f"Project archive exceeds maximum upload size of {max_bytes // (1024 * 1024)} MB."
                        )
                    folder_chunks.append(chunk)
                try:
                    raw_folder = b"".join(folder_chunks).decode("utf-8").strip()
                except UnicodeDecodeError as exc:
                    raise ValueError("Folder field must be valid UTF-8 text.") from exc
                if raw_folder:
                    folder = raw_folder
            elif field.name in ("archive", "file"):
                if saw_archive:
                    raise ValueError("Multiple archive fields in project archive import request.")
                saw_archive = True
                stage_dir = continuity.sequences_root()
                pending_open = _run(_SEQUENCE_EXECUTOR, _open_import_upload_temp, stage_dir)
                try:
                    out_f, tmp_path = await asyncio.shield(pending_open)
                    pending_open = None
                except asyncio.CancelledError:
                    def _cleanup_orphaned_import_open(fut):
                        if not fut.cancelled() and fut.exception() is None:
                            orphan_f, orphan_path = fut.result()
                            def _close_and_unlink():
                                try:
                                    orphan_f.close()
                                finally:
                                    _cleanup_import_upload_temp(orphan_path)
                            _SEQUENCE_EXECUTOR.submit(_close_and_unlink)
                    pending_open.add_done_callback(_cleanup_orphaned_import_open)
                    raise
                pending_write = None
                try:
                    while True:
                        chunk = await field.read_chunk(1024 * 1024)
                        if not chunk:
                            break
                        total_bytes += len(chunk)
                        total_upload_bytes += len(chunk)
                        if total_bytes > max_bytes or total_upload_bytes > max_bytes:
                            raise ValueError(
                                f"Project archive exceeds maximum upload size of {max_bytes // (1024 * 1024)} MB."
                            )
                        pending_write = _run(_SEQUENCE_EXECUTOR, out_f.write, chunk)
                        await asyncio.shield(pending_write)
                        pending_write = None
                finally:
                    if pending_write is not None and not pending_write.done():
                        try:
                            await asyncio.shield(pending_write)
                        except BaseException:
                            pass
                    try:
                        await asyncio.shield(_run(_SEQUENCE_EXECUTOR, out_f.close))
                    except BaseException:
                        pass
            else:
                while True:
                    chunk = await field.read_chunk(65536)
                    if not chunk:
                        break
                    total_upload_bytes += len(chunk)
                    if total_upload_bytes > max_bytes:
                        raise ValueError(
                            f"Project archive exceeds maximum upload size of {max_bytes // (1024 * 1024)} MB."
                        )

        if not saw_archive or tmp_path is None or total_bytes <= 0:
            raise ValueError("Project archive import requires a non-empty archive file.")

        pending_import = _run(
            _SEQUENCE_EXECUTOR,
            project_store.import_archive,
            tmp_path,
            folder=folder,
            cancel_event=cancel_event,
        )
        result = await asyncio.shield(pending_import)
        pending_import = None
        return web.json_response(result)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="project_import_archive")
    except (ValueError, OSError, KeyError, TypeError) as error:
        return web.json_response({"error": str(error)}, status=400)
    finally:
        if pending_open is not None:
            try:
                orphan_f, orphan_path = await asyncio.shield(pending_open)
            except BaseException:
                orphan_f, orphan_path = None, None
            if orphan_f is not None:
                try:
                    await asyncio.shield(_run(_SEQUENCE_EXECUTOR, orphan_f.close))
                except BaseException:
                    pass
            if not tmp_path and orphan_path:
                tmp_path = orphan_path
        if pending_import is not None and not pending_import.done():
            cancel_event.set()
            try:
                await asyncio.shield(pending_import)
            except BaseException:
                pass
        if tmp_path:
            try:
                await asyncio.shield(_run(_SEQUENCE_EXECUTOR, _cleanup_import_upload_temp, tmp_path))
            except BaseException:
                pass


async def projects_migrate_legacy(request):
    try:
        imported = await _run(_FAST_EXECUTOR, project_store.import_legacy_h3c_state)
        return web.json_response({"imported": imported})
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="projects_migrate_legacy")
    except (ValueError, OSError, KeyError, TypeError) as error:
        return web.json_response({"error": str(error)}, status=400)


async def library_projects_list(request):
    try:
        query = request.query
        include_projects = str(query.get("include_projects", "1")).strip().lower() not in ("0", "false", "no")
        compute_total = str(query.get("compute_total", "0")).strip().lower() in ("1", "true", "yes")
        executor = _SEQUENCE_EXECUTOR if (include_projects or compute_total) else _FAST_EXECUTOR
        result = await _run(
            executor,
            library_service.list_projects,
            q=query.get("q", ""),
            view=query.get("view", "active"),
            folder=query.get("folder", ""),
            sort=query.get("sort", "updated"),
            direction=query.get("dir", "desc"),
            include_projects=include_projects,
            compute_total=compute_total,
        )
        return web.json_response(result)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="library_projects_list")
    except (ValueError, OSError, KeyError, TypeError, APIError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def library_project_meta(request):
    try:
        project_id = request.match_info["id"]
        body = await _object(request) or {}
        kwargs = {}
        for key in ("title", "folder", "pinned", "archived"):
            if key in body:
                kwargs[key] = body[key]
        client_id = str(body.get("client_id") or "")
        if _accepts_kwarg(library_service.update_meta, "client_id"):
            kwargs["client_id"] = client_id
        result = await _run(_FAST_EXECUTOR, library_service.update_meta, project_id, **kwargs)
        return web.json_response(result)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="library_project_meta")
    except (ValueError, OSError, KeyError, TypeError, APIError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def library_project_trash(request):
    try:
        project_id = request.match_info["id"]
        result = await _run(_FAST_EXECUTOR, library_service.trash_project, project_id)
        return web.json_response(result)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="library_project_trash")
    except (ValueError, OSError, KeyError, TypeError, APIError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def library_project_restore(request):
    try:
        project_id = request.match_info["id"]
        result = await _run(_FAST_EXECUTOR, library_service.restore_project, project_id)
        return web.json_response(result)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="library_project_restore")
    except (ValueError, OSError, KeyError, TypeError, APIError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def library_project_delete(request):
    try:
        project_id = request.match_info["id"]
        body = await _object(request) or {}
        delete_media = bool(body.get("delete_media", False))
        executor = _SEQUENCE_EXECUTOR if delete_media else _FAST_EXECUTOR
        result = await _run(
            executor,
            library_service.delete_project,
            project_id,
            delete_media=delete_media,
        )
        return web.json_response(result)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="library_project_delete")
    except (ValueError, OSError, KeyError, TypeError, APIError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def library_project_duplicate(request):
    try:
        project_id = request.match_info["id"]
        result = await _run(_FAST_EXECUTOR, library_service.duplicate_project, project_id)
        return web.json_response(result)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="library_project_duplicate")
    except (ValueError, OSError, KeyError, TypeError, APIError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def library_bulk_action(request):
    try:
        body = await _object(request) or {}
        action = body.get("action", "")
        delete_media = bool(body.get("delete_media", False))
        executor = _SEQUENCE_EXECUTOR if (action == "delete" and delete_media) else _FAST_EXECUTOR
        result = await _run(
            executor,
            library_service.bulk_action,
            body.get("ids", []),
            action,
            folder=body.get("folder", ""),
            delete_media=delete_media,
        )
        return web.json_response(result)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="library_bulk_action")
    except (ValueError, OSError, KeyError, TypeError, APIError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def library_folders_manage(request):
    try:
        body = await _object(request) or {}
        result = await _run(
            _FAST_EXECUTOR,
            library_service.manage_folder,
            body.get("action", ""),
            body.get("name", ""),
            body.get("new_name", ""),
            body.get("move_to", ""),
        )
        return web.json_response(result)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="library_folders_manage")
    except (ValueError, OSError, KeyError, TypeError, APIError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def project_media_pool_get(request):
    try:
        pid = request.match_info["id"]
        query = getattr(request, "query", None) or {}
        q = str(query.get("q", "") or "")
        kind = str(query.get("kind", "all") or "all")
        bin_id = str(query.get("bin_id", "") or "")
        unused_only = str(query.get("unused_only", "")).lower() in ("1", "true", "yes")
        sync_raw = str(query.get("sync", "1")).lower()
        sync = sync_raw not in ("0", "false", "no")
        result = await _run(
            _FAST_EXECUTOR,
            lambda: library_service.get_project_media_pool(
                pid,
                q=q,
                kind=kind,
                bin_id=bin_id,
                unused_only=unused_only,
                sync=sync,
            ),
        )
        return web.json_response(result)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="project_media_pool_get")
    except LookupError as error:
        return web.json_response({"ok": False, "error": str(error)}, status=404)
    except (ValueError, OSError, KeyError, TypeError, APIError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def project_media_pool_bins_manage(request):
    try:
        pid = request.match_info["id"]
        body = await _object(request)
        if body is None:
            return web.json_response({"ok": False, "error": "Request body must be a JSON object."}, status=400)
        result = await _run(
            _FAST_EXECUTOR,
            lambda: library_service.manage_project_media_bin(
                pid,
                body.get("action", ""),
                bin_id=body.get("bin_id", ""),
                name=body.get("name", ""),
                new_name=body.get("new_name", ""),
                parent_id=body.get("parent_id"),
            ),
        )
        return web.json_response(result)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="project_media_pool_bins_manage")
    except LookupError as error:
        return web.json_response({"ok": False, "error": str(error)}, status=404)
    except (ValueError, OSError, KeyError, TypeError, APIError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def project_media_pool_assets_index(request):
    try:
        pid = request.match_info["id"]
        body = await _object(request)
        if body is None:
            return web.json_response({"ok": False, "error": "Request body must be a JSON object."}, status=400)
        assets = body.get("assets")
        if assets is None and isinstance(body.get("asset"), dict):
            assets = [body["asset"]]
        bin_id = body.get("bin_id")
        sync = bool(body.get("sync", False))
        result = await _run(
            _FAST_EXECUTOR,
            lambda: library_service.index_project_media_assets(
                pid,
                assets=assets,
                bin_id=bin_id,
                sync=sync,
            ),
        )
        return web.json_response(result)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="project_media_pool_assets_index")
    except studio_db.MediaPoolConflictError as error:
        return web.json_response({"ok": False, "error": str(error)}, status=409)
    except LookupError as error:
        return web.json_response({"ok": False, "error": str(error)}, status=404)
    except (ValueError, OSError, KeyError, TypeError, APIError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def project_media_pool_assets_move(request):
    try:
        pid = request.match_info["id"]
        body = await _object(request)
        if body is None:
            return web.json_response({"ok": False, "error": "Request body must be a JSON object."}, status=400)
        result = await _run(
            _FAST_EXECUTOR,
            lambda: library_service.move_project_media_assets(
                pid,
                body.get("asset_ids") or [],
                body.get("bin_id", ""),
            ),
        )
        return web.json_response(result)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="project_media_pool_assets_move")
    except LookupError as error:
        return web.json_response({"ok": False, "error": str(error)}, status=404)
    except (ValueError, OSError, KeyError, TypeError, APIError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def project_media_pool_asset_delete(request):
    try:
        pid = request.match_info["id"]
        aid = request.match_info["asset_id"]
        result = await _run(
            _FAST_EXECUTOR,
            lambda: library_service.delete_project_media_asset(pid, aid),
        )
        return web.json_response(result)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="project_media_pool_asset_delete")
    except LookupError as error:
        return web.json_response({"ok": False, "error": str(error)}, status=404)
    except (ValueError, OSError, KeyError, TypeError, APIError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def prompt_presets_list(request):
    try:
        q = request.query.get("q", "")
        category = request.query.get("category", "")
        scope = request.query.get("scope", "all")
        result = await _run(
            _FAST_EXECUTOR,
            lambda: prompt_presets.list_presets(q=q, category=category, scope=scope),
        )
        return web.json_response(result)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="prompt_presets_list")
    except (ValueError, TypeError, OSError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def prompt_presets_create(request):
    try:
        body = await _object(request)
        if body is None:
            return web.json_response({"ok": False, "error": "Request body must be a JSON object."}, status=400)
        result = await _run(
            _FAST_EXECUTOR,
            lambda: prompt_presets.create_preset(
                title=body.get("title", ""),
                fields=body.get("fields"),
                style_images=body.get("style_images"),
                clip_loras=body.get("clip_loras"),
                category=body.get("category", "look"),
                description=body.get("description", ""),
                preset_id=body.get("id"),
            ),
        )
        return web.json_response(result, status=201)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="prompt_presets_create")
    except FileExistsError as error:
        return web.json_response({"ok": False, "error": str(error)}, status=409)
    except (ValueError, TypeError, KeyError, OSError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def prompt_presets_update(request):
    try:
        preset_id = request.match_info.get("id", "")
        body = await _object(request)
        if body is None:
            return web.json_response({"ok": False, "error": "Request body must be a JSON object."}, status=400)
        result = await _run(
            _FAST_EXECUTOR,
            lambda: prompt_presets.update_preset(
                preset_id,
                title=body.get("title") if "title" in body else None,
                fields=body.get("fields") if "fields" in body else None,
                style_images=body.get("style_images") if "style_images" in body else None,
                clip_loras=body.get("clip_loras") if "clip_loras" in body else None,
                category=body.get("category") if "category" in body else None,
                description=body.get("description") if "description" in body else None,
            ),
        )
        return web.json_response(result)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="prompt_presets_update")
    except LookupError as error:
        return web.json_response({"ok": False, "error": str(error)}, status=404)
    except (ValueError, TypeError, KeyError, OSError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def prompt_presets_delete(request):
    try:
        preset_id = request.match_info.get("id", "")
        result = await _run(_FAST_EXECUTOR, lambda: prompt_presets.delete_preset(preset_id))
        return web.json_response(result)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="prompt_presets_delete")
    except LookupError as error:
        return web.json_response({"ok": False, "error": str(error)}, status=404)
    except (ValueError, TypeError, OSError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def prompt_presets_apply(request):
    try:
        body = await _object(request)
        if body is None:
            return web.json_response({"ok": False, "error": "Request body must be a JSON object."}, status=400)
        result = await _run(
            _FAST_EXECUTOR,
            lambda: prompt_presets.apply_preset(
                preset_id=body.get("preset_id") or body.get("id") or "",
                timeline=body.get("timeline"),
                box_ids=body.get("box_ids"),
            ),
        )
        return web.json_response(result)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="prompt_presets_apply")
    except LookupError as error:
        return web.json_response({"ok": False, "error": str(error)}, status=404)
    except (ValueError, TypeError, KeyError, OSError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def prompt_presets_media(request):
    try:
        preset_id = request.match_info.get("id", "")
        filename = request.match_info.get("filename", "")
        content_type = prompt_presets.media_content_type(filename)
        if content_type is None:
            raise web.HTTPNotFound()
        found = await _run(_FAST_EXECUTOR, lambda: prompt_presets.resolve_preset_media_path(preset_id, filename))
        if found:
            safe_name = os.path.basename(found)
            return web.FileResponse(
                found,
                headers={
                    "Content-Type": content_type,
                    "X-Content-Type-Options": "nosniff",
                    "Content-Security-Policy": "default-src 'none'; sandbox",
                    "Content-Disposition": f'inline; filename="{safe_name}"',
                },
            )
    except (ValueError, OSError):
        pass
    raise web.HTTPNotFound()


async def diagnostics_bundle(request):
    """Return a redacted JSON diagnostics bundle as a downloadable attachment."""
    try:
        project_id = (request.query.get("project_id") or "").strip() or None
        bundle = await _run(_FAST_EXECUTOR, diagnostics.collect_diagnostics_bundle, project_id)
        filename = diagnostics.format_diagnostics_filename(bundle.get("generated_at"))
        payload = json.dumps(bundle, indent=2, ensure_ascii=False).encode("utf-8")
        return web.Response(
            body=payload,
            content_type="application/json",
            charset="utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Cache-Control": "no-store",
            },
        )
    except Exception as error:
        return web.json_response(
            {"ok": False, "error": diagnostics.redact_text(f"{type(error).__name__}: {error}")},
            status=500,
            headers={"Cache-Control": "no-store"},
        )


async def cast_assets_list(request):
    try:
        q = request.query.get("q", "")
        kind = request.query.get("kind", "")
        tag = request.query.get("tag", "")
        result = await _run(
            _FAST_EXECUTOR,
            lambda: cast_library.list_assets(q=q, kind=kind, tag=tag),
        )
        return web.json_response(result)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="cast_assets_list")
    except (ValueError, TypeError, OSError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def cast_assets_create(request):
    try:
        body = await _object(request)
        if body is None:
            return web.json_response({"ok": False, "error": "Request body must be a JSON object."}, status=400)
        result = await _run(
            _FAST_EXECUTOR,
            lambda: cast_library.create_asset(
                name=body.get("name"),
                kind=body.get("kind"),
                description=body.get("description"),
                voice=body.get("voice"),
                tags=body.get("tags"),
                pictures=body.get("pictures"),
                voice_clip=body.get("voice_clip"),
                timeline=body.get("timeline"),
                entity_id=body.get("entity_id"),
                source_project_id=body.get("source_project_id", ""),
                asset_id=body.get("id"),
            ),
        )
        return web.json_response(result, status=201)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="cast_assets_create")
    except FileExistsError as error:
        return web.json_response({"ok": False, "error": str(error)}, status=409)
    except LookupError as error:
        return web.json_response({"ok": False, "error": str(error)}, status=404)
    except (ValueError, TypeError, KeyError, OSError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def cast_assets_update(request):
    try:
        asset_id = request.match_info.get("id", "")
        body = await _object(request)
        if body is None:
            return web.json_response({"ok": False, "error": "Request body must be a JSON object."}, status=400)
        result = await _run(
            _FAST_EXECUTOR,
            lambda: cast_library.update_asset(
                asset_id,
                name=body.get("name") if "name" in body else None,
                kind=body.get("kind") if "kind" in body else None,
                description=body.get("description") if "description" in body else None,
                voice=body.get("voice") if "voice" in body else None,
                tags=body.get("tags") if "tags" in body else None,
            ),
        )
        return web.json_response(result)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="cast_assets_update")
    except LookupError as error:
        return web.json_response({"ok": False, "error": str(error)}, status=404)
    except (ValueError, TypeError, KeyError, OSError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def cast_assets_delete(request):
    try:
        asset_id = request.match_info.get("id", "")
        result = await _run(_FAST_EXECUTOR, lambda: cast_library.delete_asset(asset_id))
        return web.json_response(result)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="cast_assets_delete")
    except LookupError as error:
        return web.json_response({"ok": False, "error": str(error)}, status=404)
    except (ValueError, TypeError, OSError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def cast_assets_import(request):
    try:
        body = await _object(request)
        if body is None:
            return web.json_response({"ok": False, "error": "Request body must be a JSON object."}, status=400)
        asset_ids = body.get("asset_ids")
        if asset_ids is None and body.get("asset_id"):
            asset_ids = [body.get("asset_id")]
        result = await _run(
            _FAST_EXECUTOR,
            lambda: cast_library.import_assets(
                asset_ids=asset_ids,
                timeline=body.get("timeline"),
            ),
        )
        return web.json_response(result)
    except (studio_db.StudioStorageError, sqlite3.Error) as error:
        return _storage_error_response(error, route="cast_assets_import")
    except LookupError as error:
        return web.json_response({"ok": False, "error": str(error)}, status=404)
    except (ValueError, TypeError, KeyError, OSError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def cast_assets_media(request):
    try:
        asset_id = request.match_info.get("id", "")
        filename = request.match_info.get("filename", "")
        content_type = cast_library.media_content_type(filename)
        if content_type is None:
            raise web.HTTPNotFound()
        found = await _run(_FAST_EXECUTOR, lambda: cast_library.resolve_asset_media_path(asset_id, filename))
        if found:
            safe_name = os.path.basename(found)
            return web.FileResponse(
                found,
                headers={
                    "Content-Type": content_type,
                    "X-Content-Type-Options": "nosniff",
                    "Content-Security-Policy": "default-src 'none'; sandbox",
                    "Content-Disposition": f'inline; filename="{safe_name}"',
                },
            )
    except (ValueError, OSError):
        pass
    raise web.HTTPNotFound()


def register():
    """Adds the routes to the running ComfyUI server; returns False when there is none."""
    try:
        from server import PromptServer
    except ImportError:
        return False
    instance = getattr(PromptServer, "instance", None)
    if instance is None:
        return False
    routes = instance.routes
    diagnostics.install_log_handler()
    story_writer.WRITER_JOBS.updated = lambda job: instance.send_sync("h3c-story", {"job": job.id}, getattr(job, "client", None) or None)
    routes.get("/h3c/diagnostics/bundle")(diagnostics_bundle)
    routes.post(STATUS_ROUTE)(timeline_status)
    routes.post(IMPORT_VIDEO_ROUTE)(timeline_import_video)
    routes.post(SAMPLE_SEQUENCE_ROUTE)(timeline_sample_sequence)
    routes.post(VIDEO_BUILD_ROUTE)(timeline_video_build)
    routes.get(DELIVERY_QUEUE_JOBS_ROUTE)(timeline_delivery_queue_list)
    routes.post(DELIVERY_QUEUE_JOBS_ROUTE)(timeline_delivery_queue_enqueue)
    routes.post(DELIVERY_QUEUE_START_ROUTE)(timeline_delivery_queue_start)
    routes.post(DELIVERY_QUEUE_CANCEL_ROUTE)(timeline_delivery_queue_cancel)
    routes.post(DELIVERY_QUEUE_RETRY_ROUTE)(timeline_delivery_queue_retry)
    routes.post(EXPORT_STEMS_ROUTE)(timeline_export_stems)
    routes.post(EXPORT_INTERCHANGE_ROUTE)(timeline_export_interchange)
    routes.post(EXPORT_SUBTITLES_ROUTE)(timeline_export_subtitles)
    routes.post(IMPORT_SUBTITLES_ROUTE)(timeline_import_subtitles)
    routes.post(REGENERATION_ROUTE)(timeline_regeneration)
    routes.post(BATCH_PLAN_ROUTE)(timeline_batch_plan)
    routes.get(BATCHES_ROUTE)(timeline_batches_list)
    routes.post(BATCHES_ROUTE)(timeline_batches_create)
    routes.get(BATCH_ROUTE)(timeline_batch_get)
    routes.post(BATCH_PAUSE_ROUTE)(timeline_batch_pause)
    routes.post(BATCH_RESUME_ROUTE)(timeline_batch_resume)
    routes.post(BATCH_CANCEL_ROUTE)(timeline_batch_cancel)
    routes.post(FLATTEN_ROUTE)(timeline_flatten)
    routes.post(EXPORT_NLE_ROUTE)(timeline_export_nle)
    routes.post(IDENTITY_MATRIX_ROUTE)(timeline_identity_matrix)
    routes.post(CONTINUOUS_EXPORT_PREFLIGHT_ROUTE)(timeline_continuous_export_preflight)
    routes.post(VRAM_ESTIMATE_ROUTE)(timeline_vram_estimate)
    routes.post(VRAM_RELEASE_LLM_ROUTE)(timeline_vram_release_llm)
    routes.post(TAKES_ROUTE)(timeline_takes)
    routes.post(USE_TAKE_ROUTE)(timeline_use_take)
    routes.post(CLEAR_TAKE_ROUTE)(timeline_clear_take)
    routes.post(RECONCILE_TAKES_ROUTE)(timeline_reconcile_takes)
    routes.post(DELETE_TAKES_ROUTE)(timeline_delete_takes)
    routes.post(RATE_TAKE_ROUTE)(timeline_rate_take)
    routes.get(GENERATIONS_HISTORY_ROUTE)(timeline_generations_history)
    routes.post(PREPARE_ROUTE)(timeline_prepare)
    routes.get(INSTRUCTIONS_ROUTE)(timeline_instructions)
    routes.get(TIMELINE_PROXY_ROUTE)(timeline_proxy)
    routes.post(BIBLE_ROUTE)(timeline_bible)
    routes.post("/h3c/audio/info")(audio_info)
    routes.post("/h3c/images/description")(image_description)
    routes.post('/h3c/reference-assets/approve')(reference_approve)
    from . import scene_map
    scene_map.register(routes)
    routes.post('/h3c/scene-map/preview')(scene_map_preview)
    routes.post('/h3c/reference-assets/catalog')(reference_catalog)
    routes.post('/h3c/reference-assets/prepare')(reference_prepare)
    routes.post('/h3c/reference-assets/result')(reference_result)
    routes.post("/h3c/patches/extract-frame")(patch_extract_frame)
    routes.post("/h3c/patches/mask-upload")(patch_mask_upload)
    routes.post(MASK_FROM_BOXES_ROUTE)(patch_mask_from_boxes)
    routes.post("/h3c/stills/import")(still_import)
    routes.post("/h3c/stills/pin")(still_pin)
    routes.post("/h3c/stills/sources")(still_sources)
    routes.post("/h3c/stills/prepare")(still_prepare)
    routes.post("/h3c/stills/prepare-batch")(still_prepare_batch)
    routes.post("/h3c/stills/result")(still_result)
    routes.get("/h3c/refmods")(refmod_library)
    routes.get("/h3c/refmods/thumbnail")(refmod_thumbnail)
    routes.get("/h3c/loras")(lora_library)
    routes.post(OUTLINE_ROUTE)(story_outline)
    routes.post(EXPAND_ROUTE)(story_expand)
    routes.post(RIPPLE_ROUTE)(story_ripple)
    routes.post(WRITE_ROUTE)(story_write)
    routes.post(CAST_ROUTE)(story_cast)
    routes.post(CHUNK_EDIT_ROUTE)(story_chunk_edit)
    routes.post(BRIDGE_DRAFT_ROUTE)(story_bridge_draft)
    routes.post('/h3c/still-prompts/prepare')(still_prompt_prepare)
    routes.post('/h3c/still-prompts/instructions')(still_prompt_instructions)
    routes.post(CHECK_ROUTE)(story_check_start)
    routes.get(JOB_ROUTE)(story_job_view)
    routes.post(CANCEL_ROUTE)(story_cancel)
    routes.post(KEY_ROUTE)(story_key)
    routes.get(KEYS_ROUTE)(story_hosts)
    routes.get(STORY_SETTINGS_ROUTE)(story_settings_view)
    routes.post(STORY_SETTINGS_ROUTE)(story_settings_save)
    routes.get(TEMPLATES_ROUTE)(story_templates_view)
    routes.post('/h3c/prompts/fields')(prompt_field_view)
    routes.post(CONVERT_PROMPT_ROUTE)(prompt_convert)
    routes.post(FIELD_ASSIST_ROUTE)(prompt_field_assist)
    routes.post(BLOCK_ASSIST_ROUTE)(prompt_block_assist)
    routes.get(PROMPT_PRESETS_ROUTE)(prompt_presets_list)
    routes.post(PROMPT_PRESETS_ROUTE)(prompt_presets_create)
    routes.post(PROMPT_PRESET_APPLY_ROUTE)(prompt_presets_apply)
    routes.put(PROMPT_PRESET_ITEM_ROUTE)(prompt_presets_update)
    routes.delete(PROMPT_PRESET_ITEM_ROUTE)(prompt_presets_delete)
    routes.get(PROMPT_PRESET_MEDIA_ROUTE)(prompt_presets_media)
    routes.get(CAST_ASSETS_ROUTE)(cast_assets_list)
    routes.post(CAST_ASSETS_ROUTE)(cast_assets_create)
    routes.post(CAST_ASSET_IMPORT_ROUTE)(cast_assets_import)
    routes.put(CAST_ASSET_ITEM_ROUTE)(cast_assets_update)
    routes.delete(CAST_ASSET_ITEM_ROUTE)(cast_assets_delete)
    routes.get(CAST_ASSET_MEDIA_ROUTE)(cast_assets_media)
    routes.get("/h3c/projects")(projects_list)
    routes.get("/h3c/projects/backup-settings")(project_backup_settings_get)
    routes.post("/h3c/projects/backup-settings")(project_backup_settings_save)
    routes.get("/h3c/projects/by-sequence/{sequence}")(project_by_sequence)
    routes.post("/h3c/projects/import")(project_import)
    routes.post("/h3c/projects/import-archive")(project_import_archive)
    routes.post("/h3c/projects/migrate-legacy")(projects_migrate_legacy)
    routes.get("/h3c/projects/{id}")(project_load)
    routes.delete("/h3c/projects/{id}")(project_delete)
    routes.post("/h3c/projects/{id}/save")(project_save)
    routes.post("/h3c/projects/{id}/snapshot")(project_snapshot)
    routes.post("/h3c/projects/{id}/checkpoints")(project_checkpoint_save)
    routes.post("/h3c/projects/{id}/checkpoints/{cid}/restore")(project_checkpoint_restore)
    routes.post("/h3c/projects/{id}/checkpoints/{cid}/diff")(project_checkpoint_diff)
    routes.post("/h3c/projects/{id}/checkpoints/{cid}/cherry-pick")(project_checkpoint_cherry_pick)
    routes.delete("/h3c/projects/{id}/checkpoints/{cid}")(project_checkpoint_delete)
    routes.post("/h3c/projects/{id}/duplicate")(project_duplicate)
    routes.get("/h3c/projects/{id}/export")(project_export)
    routes.get("/h3c/projects/{id}/export-archive")(project_export_archive)
    routes.post("/h3c/projects/{id}/export-dataset")(project_export_dataset)
    routes.get("/h3c/projects/{id}/media-pool")(project_media_pool_get)
    routes.post("/h3c/projects/{id}/media-pool/bins")(project_media_pool_bins_manage)
    routes.post("/h3c/projects/{id}/media-pool/assets")(project_media_pool_assets_index)
    routes.post("/h3c/projects/{id}/media-pool/assets/move")(project_media_pool_assets_move)
    routes.delete("/h3c/projects/{id}/media-pool/assets/{asset_id}")(project_media_pool_asset_delete)
    routes.post("/h3c/datasets/export")(datasets_export)
    routes.get("/h3c/library/projects")(library_projects_list)
    routes.post("/h3c/library/projects/{id}/meta")(library_project_meta)
    routes.post("/h3c/library/projects/{id}/trash")(library_project_trash)
    routes.post("/h3c/library/projects/{id}/restore")(library_project_restore)
    routes.post("/h3c/library/projects/{id}/delete")(library_project_delete)
    routes.post("/h3c/library/projects/{id}/duplicate")(library_project_duplicate)
    routes.post("/h3c/library/bulk")(library_bulk_action)
    routes.post("/h3c/library/folders")(library_folders_manage)
    from .timeline_api import routes as project_routes
    api = project_routes.runtime(instance)
    project_routes.register(instance, api)
    instance.h3c_timeline_api = api
    story_vram.register_prompt_hook(instance)
    from .agent_api import routes as agent_routes
    agent_routes.register(instance)
    if hasattr(instance, "app") and hasattr(instance.app, "on_startup") and hasattr(instance.app, "on_cleanup"):
        runner = studio_batches.get_runner(instance)
        dq_runner = delivery_queue.get_runner(instance)

        async def _batches_start(app):
            await runner.start()
            await dq_runner.start()
            try:
                await _run(_SEQUENCE_EXECUTOR, project_store.cleanup_stale_deleting_media)
            except Exception:
                logger.debug("routes: startup cleanup of stale deleting media failed", exc_info=True)

        async def _batches_close(app):
            await dq_runner.close()
            await runner.close()

        async def _executors_close(app):
            _shutdown_executors(wait=False)

        if not getattr(instance, "_h3c_studio_batches_hooks", False):
            instance.app.on_startup.append(_batches_start)
            instance.app.on_cleanup.append(_batches_close)
            instance.app.on_cleanup.append(_executors_close)
            instance._h3c_studio_batches_hooks = True
    return True
