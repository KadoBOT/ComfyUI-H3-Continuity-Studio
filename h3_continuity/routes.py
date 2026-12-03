"""HTTP routes: the H3 Timeline editor's status, and H3 Story's Write jobs and keys."""

import asyncio
import functools
import hashlib
import json
import threading
import weakref
from concurrent.futures import ThreadPoolExecutor

from aiohttp import web
from .timeline_api.contracts import APIError

from . import library_service, prompt_fields, reference_assets, saved_state, story_library, story_names, story_bible, story_job, story_keys, story_templates, refmods, audio_tracks, takes, stills, timeline_prepare as preparation

# Dedicated bounded executors isolate heavy sequence operations from fast routes and ComfyUI's default pool.
_SEQUENCE_EXECUTOR = ThreadPoolExecutor(max_workers=6, thread_name_prefix="h3c-seq")
_FAST_EXECUTOR = ThreadPoolExecutor(max_workers=8, thread_name_prefix="h3c-fast")
_INFLIGHT_BY_LOOP = weakref.WeakKeyDictionary()
_STORY_DELETING = False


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
VIDEO_BUILD_ROUTE = "/h3c/timeline/video/build"
REGENERATION_ROUTE = "/h3c/timeline/regeneration"
TAKES_ROUTE = "/h3c/timeline/takes"
USE_TAKE_ROUTE = "/h3c/timeline/takes/use"
DELETE_TAKES_ROUTE = "/h3c/timeline/takes/delete"
RATE_TAKE_ROUTE = "/h3c/timeline/takes/rate"
PREPARE_ROUTE = "/h3c/timeline/prepare"
INSTRUCTIONS_ROUTE = "/h3c/timeline/instructions"
BIBLE_ROUTE = "/h3c/timeline/bible"
WRITE_ROUTE = "/h3c/story/write"
CHECK_ROUTE = "/h3c/story/check"
JOB_ROUTE = "/h3c/story/job"
CANCEL_ROUTE = "/h3c/story/cancel"
KEY_ROUTE = "/h3c/story/key"
KEYS_ROUTE = "/h3c/story/keys"
CURRENT_ROUTE = "/h3c/story/current"
TAKEN_ROUTE = "/h3c/story/taken"
TEMPLATES_ROUTE = "/h3c/story/templates"
STATE_ROUTE = "/h3c/state"


async def story_library_view(request):
    try:
        identity = request.query.get('id')
        if request.query.get('graph'):
            return web.json_response({'deleted': await _run(_FAST_EXECUTOR, saved_state.deleted, request.query['graph'])})
        result = await _run(_FAST_EXECUTOR, story_library.load, identity) if identity else {
            'stories': await _run(_FAST_EXECUTOR, story_library.listing),
            'names': await _run(_FAST_EXECUTOR, story_names.read)}
        return web.json_response(result)
    except (ValueError, OSError) as error:
        return web.json_response({'error': str(error)}, status=400)


async def story_library_save(request):
    try:
        body = await _object(request) or {}
        sequence = body.get('sequence')
        if body.get('prompt'):
            _, timeline_id, timeline = story_job.story_context.find_nodes(body['prompt'], body['story'])
            sequence = story_job.story_context.resolve_text(body['prompt'], timeline['inputs']['name'], 'Timeline name')
        result = await _run(_FAST_EXECUTOR, story_library.save, body['graph'], body['story'], body['workflow'], sequence, body.get('revision'), body.get('library_revision'), body.get('prompt'))
        return web.json_response(result)
    except story_library.WorkflowWiringConflict as error:
        return web.json_response({'error': str(error), 'code': error.code,
                                  'library_revision': error.library_revision}, status=409)
    except (ValueError, OSError, KeyError, TypeError, APIError) as error:
        return web.json_response({'error': str(error)}, status=400)


async def story_checkpoint_save(request):
    try:
        body = await _object(request) or {}
        if story_job.JOBS.busy('') or story_job.JOBS.comfy.busy():
            raise ValueError('Wait for Story writing and rendering to finish before saving a checkpoint.')
        result = await _run(_FAST_EXECUTOR, story_library.save_checkpoint, body['graph'], body['story'],
                            body['workflow'], body['sequence'], body.get('name'))
        return web.json_response(result)
    except (ValueError, OSError, KeyError, TypeError, APIError) as error:
        return web.json_response({'error': str(error)}, status=400)


async def story_checkpoint_restore(request):
    try:
        body = await _object(request) or {}
        if story_job.JOBS.busy('') or story_job.JOBS.comfy.busy():
            raise ValueError('Wait for Story writing and rendering to finish before opening a checkpoint.')
        return web.json_response(await _run(_FAST_EXECUTOR, story_library.restore_checkpoint, body['id']))
    except (ValueError, OSError, KeyError, TypeError, APIError) as error:
        return web.json_response({'error': str(error)}, status=400)


async def story_duplicate(request):
    try:
        body = await _object(request) or {}
        if story_job.JOBS.busy('') or story_job.JOBS.comfy.busy():
            raise ValueError('Wait for Story writing and rendering to finish before duplicating a story.')
        return web.json_response(await _run(_FAST_EXECUTOR, story_library.duplicate, body['graph'], body['story'], body['workflow'],
                                            body['sequence'], body.get('title'), body.get('timeline_json')))
    except (ValueError, OSError, KeyError, TypeError, APIError) as error:
        return web.json_response({'error': str(error)}, status=400)


async def prompt_field_view(request):
    try:
        return web.json_response(await _run(_FAST_EXECUTOR, prompt_fields.request, await _object(request) or {}))
    except (ValueError, TypeError) as error:
        return web.json_response({'error': str(error)}, status=400)


async def story_library_rename(request):
    try:
        body = await _object(request) or {}
        return web.json_response({'names': await _run(_FAST_EXECUTOR, story_names.rename, body.get('key'), body.get('name', ''))})
    except (ValueError, OSError) as error:
        return web.json_response({'error': str(error)}, status=400)


async def story_library_delete(request):
    global _STORY_DELETING
    try:
        body = await _object(request) or {}
        if _STORY_DELETING or story_job.JOBS.busy('') or story_job.JOBS.comfy.busy():
            raise ValueError('Wait for Story writing and rendering to finish before deleting a story.')
        _STORY_DELETING = True
        try:
            result = await _run(_SEQUENCE_EXECUTOR, story_library.delete, body['id'])
        finally:
            _STORY_DELETING = False
        return web.json_response(result)
    except (ValueError, OSError, KeyError, TypeError, APIError) as error:
        return web.json_response({'error': str(error)}, status=400)


async def library_projects_list(request):
    try:
        query = request.query
        result = await asyncio.to_thread(
            library_service.list_projects,
            q=query.get('q', ''),
            view=query.get('view', 'active'),
            folder=query.get('folder', ''),
            sort=query.get('sort', 'updated'),
            direction=query.get('dir', 'desc'),
        )
        return web.json_response(result)
    except (ValueError, OSError, KeyError, TypeError, APIError) as error:
        return web.json_response({'ok': False, 'error': str(error)}, status=400)


async def library_project_meta(request):
    try:
        project_id = request.match_info['id']
        body = await _object(request) or {}
        kwargs = {}
        for key in ('title', 'folder', 'pinned', 'archived'):
            if key in body:
                kwargs[key] = body[key]
        result = await asyncio.to_thread(library_service.update_meta, project_id, **kwargs)
        return web.json_response(result)
    except (ValueError, OSError, KeyError, TypeError, APIError) as error:
        return web.json_response({'ok': False, 'error': str(error)}, status=400)


async def library_project_trash(request):
    try:
        project_id = request.match_info['id']
        result = await asyncio.to_thread(library_service.trash_project, project_id)
        return web.json_response(result)
    except (ValueError, OSError, KeyError, TypeError, APIError) as error:
        return web.json_response({'ok': False, 'error': str(error)}, status=400)


async def library_project_restore(request):
    try:
        project_id = request.match_info['id']
        result = await asyncio.to_thread(library_service.restore_project, project_id)
        return web.json_response(result)
    except (ValueError, OSError, KeyError, TypeError, APIError) as error:
        return web.json_response({'ok': False, 'error': str(error)}, status=400)


async def library_project_delete(request):
    try:
        project_id = request.match_info['id']
        body = await _object(request) or {}
        if story_job.JOBS.busy('') or story_job.JOBS.comfy.busy():
            raise ValueError('Wait for Story writing and rendering to finish before deleting a project.')
        result = library_service.delete_project(project_id, delete_media=bool(body.get('delete_media', False)))
        return web.json_response(result)
    except (ValueError, OSError, KeyError, TypeError, APIError) as error:
        return web.json_response({'ok': False, 'error': str(error)}, status=400)


async def library_project_duplicate(request):
    try:
        project_id = request.match_info['id']
        if story_job.JOBS.busy('') or story_job.JOBS.comfy.busy():
            raise ValueError('Wait for Story writing and rendering to finish before duplicating a project.')
        result = await asyncio.to_thread(library_service.duplicate_project, project_id)
        return web.json_response(result)
    except (ValueError, OSError, KeyError, TypeError, APIError) as error:
        return web.json_response({'ok': False, 'error': str(error)}, status=400)


async def library_bulk_action(request):
    try:
        body = await _object(request) or {}
        action = body.get('action', '')
        if action == 'delete' and (story_job.JOBS.busy('') or story_job.JOBS.comfy.busy()):
            raise ValueError('Wait for Story writing and rendering to finish before deleting projects.')
        if action == 'delete':
            result = library_service.bulk_action(
                body.get('ids', []),
                action,
                folder=body.get('folder', ''),
                delete_media=bool(body.get('delete_media', False)),
            )
        else:
            result = await asyncio.to_thread(
                library_service.bulk_action,
                body.get('ids', []),
                action,
                folder=body.get('folder', ''),
                delete_media=bool(body.get('delete_media', False)),
            )
        return web.json_response(result)
    except (ValueError, OSError, KeyError, TypeError, APIError) as error:
        return web.json_response({'ok': False, 'error': str(error)}, status=400)


async def library_folders_manage(request):
    try:
        body = await _object(request) or {}
        result = await asyncio.to_thread(
            library_service.manage_folder,
            body.get('action', ''),
            body.get('name', ''),
            body.get('new_name', ''),
        )
        return web.json_response(result)
    except (ValueError, OSError, KeyError, TypeError, APIError) as error:
        return web.json_response({'ok': False, 'error': str(error)}, status=400)


async def state_view(request):
    try:
        query = request.query
        if query.get("kind") != "workflow":
            raise ValueError("Unknown H3 state type.")
        record = await _run(_FAST_EXECUTOR, saved_state.read, query["kind"], query.get("graph", ""), query.get("node", ""))
        if query.get("revision") == str(record["revision"]):
            record = {"revision": record["revision"]}
        return web.json_response(record)
    except (ValueError, OSError) as error:
        return web.json_response({"error": f"Could not load saved H3 state: {error}"}, status=400)


async def state_save(request):
    try:
        body = await _object(request) or {}
        value, revision = body.get("value"), body.get("revision")
        if (body.get("kind") != "workflow" or type(revision) is not int or revision < 0
                or not isinstance(value, dict) or len(value) > 10000
                or any(not isinstance(v, (str, int, float, bool, type(None))) for v in value.values())):
            raise ValueError("Invalid H3 saved state.")
        record = await _run(_FAST_EXECUTOR, saved_state.write, body["kind"], body.get("graph", ""), body.get("node", ""), value, revision)
        return web.json_response(record, status=409 if record.get("conflict") else 200)
    except (ValueError, OSError) as error:
        return web.json_response({"error": f"Could not save H3 state: {error}"}, status=400)


async def timeline_status(request):
    try:
        body = await request.json()
    except ValueError:
        return web.json_response({"ok": False, "error": "H3 Timeline: the status request is not JSON"})
    return web.json_response(await _single_flight("status", body, _SEQUENCE_EXECUTOR, takes.status))


async def timeline_video_build(request):
    from . import timeline_node
    try:
        body = await request.json()
    except ValueError:
        return web.json_response({"ok": False, "error": "H3 Timeline: the video build request is not JSON"}, status=400)
    result = await _single_flight("video_build", body, _SEQUENCE_EXECUTOR, timeline_node.request_video_build)
    return web.json_response(result, status=200 if result.get("ok") else 400)


async def timeline_regeneration(request):
    from . import regeneration
    body = await _object(request)
    if body is None:
        return web.json_response({"ok": False, "error": "H3 Timeline: regeneration requires a JSON object"}, status=400)
    return web.json_response(await _run_cancellable(_SEQUENCE_EXECUTOR, regeneration.request, body))


async def _takes_request(request, action):
    body = await _object(request)
    if body is None:
        return web.json_response({"ok": False, "error": takes.REQUEST})
    return web.json_response(await _run(_SEQUENCE_EXECUTOR, action, body))


async def timeline_takes(request):
    body = await _object(request)
    if body is None:
        return web.json_response({"ok": False, "error": takes.REQUEST})
    return web.json_response(await _single_flight("takes", body, _SEQUENCE_EXECUTOR, takes.listing))


async def timeline_use_take(request):
    return await _takes_request(request, takes.use)


async def timeline_delete_takes(request):
    return await _takes_request(request, takes.delete)


async def timeline_rate_take(request):
    return await _takes_request(request, takes.rate)


async def audio_info(request):
    try:
        body = await _object(request) or {}
        info = await _run(_FAST_EXECUTOR, audio_tracks.metadata, body.get("file"))
        return web.json_response(info)
    except (ValueError, OSError) as error:
        return web.json_response({"error": str(error)}, status=400)


async def still_import(request):
    try:
        if request.content_type != "multipart/form-data":
            raise ValueError("H3 Timeline: the image import must be multipart/form-data")
        reader = await request.multipart()
        field = await reader.next()
        if field is None or field.name != "image":
            raise ValueError("H3 Timeline: the import needs an image field")
        data = bytes(await field.read())
        file = await _run(_SEQUENCE_EXECUTOR, stills.import_image, data)
        return web.json_response({"ok": True, "file": file})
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
    from . import image_descriptions
    try:
        body = await _object(request)
        if body is None:
            raise ValueError('The image description request must be a JSON object.')
        return web.json_response(await image_descriptions.handle(body))
    except (ValueError, OSError, TypeError, KeyError) as error:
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


async def refmod_thumbnail(request):
    def _find(name):
        pack, _ = refmods.backend()
        return refmods.thumbnail(pack._find_mod_path(name))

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


async def story_write(request):
    if _STORY_DELETING:
        return web.json_response({"ok": False, "error": "Wait for story deletion to finish before writing."})
    body = await _object(request)
    if body is None:
        return web.json_response({"ok": False, "error": "The Write request is not a JSON object."})
    return web.json_response(story_job.JOBS.start(body))


async def story_check_start(request):
    if _STORY_DELETING:
        return web.json_response({"ok": False, "error": "Wait for story deletion to finish before checking."})
    body = await _object(request)
    if body is None:
        return web.json_response({"ok": False, "error": "The check request is not a JSON object."})
    return web.json_response(story_job.JOBS.start_check(body))


async def still_prompt_prepare(request):
    if _STORY_DELETING:
        return web.json_response({'ok': False, 'error': 'Wait for story deletion to finish.'})
    body = await _object(request)
    if body is None:
        return web.json_response({'ok': False, 'error': 'The still prompt request is not a JSON object.'})
    return web.json_response(story_job.JOBS.start_still_prompts(body))


async def still_prompt_instructions(request):
    return web.json_response({'ok': True, 'instructions': story_job.still_prompt_preparation.DEFAULT_INSTRUCTIONS})


async def story_job_view(request):
    query = request.query
    job_id, graph, story = query.get("id", ""), query.get("graph", ""), query.get("story", "")
    story_job.JOBS.forget()
    if job_id in story_job.JOBS.jobs:
        return web.json_response(story_job.JOBS.poll(job_id, graph, story))
    saved = await _run(_FAST_EXECUTOR, story_job.JOBS.recovered, graph, story)
    if saved and saved["job"] == job_id:
        return web.json_response(saved["view"])
    return web.json_response({"state": "unknown"})


async def story_cancel(request):
    body = await _object(request) or {}
    return web.json_response(story_job.JOBS.cancel(str(body.get("job", ""))))


async def story_current(request):
    query = request.query
    client, graph, story, recover = query.get("client", ""), query.get("graph", ""), query.get("story", ""), query.get("recover") == "true"
    found = story_job.JOBS.current(client, graph, story, False)
    if found.get("job") is not None or not recover:
        return web.json_response(found)
    saved = await _run(_FAST_EXECUTOR, story_job.JOBS.recovered, graph, story)
    if saved:
        return web.json_response({"job": saved["job"], "timeline": saved["timeline"], 'request_id': saved['view'].get('request_id')})
    return web.json_response({"job": None})


async def story_taken(request):
    body = await _object(request) or {}
    return web.json_response(story_job.JOBS.take(str(body.get("job", ""))))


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


async def story_templates_view(request):
    return web.json_response(await _run(_FAST_EXECUTOR, story_templates.listing))


async def generation_export(request):
    from . import generations
    return await _generation_call(request,lambda body: {'ok':True,'archive':generations.export_generation(body)})

async def generation_preflight(request):
    from . import generations
    return await _generation_call(request,lambda body: generations.preflight_generation(body['archive']))

async def generation_import(request):
    from . import generations
    return await _generation_call(request,lambda body: generations.import_generation(body['archive'],body['request_id'],body.get('renderer')))

async def generation_start(request):
    from . import generations
    return await _generation_call(request, generations.start)


async def generation_history(request):
    from . import generations
    return await _generation_call(request, generations.history)


async def _generation_call(request,call):
    try:
        body=await _object(request)
        if body is None:raise ValueError('Generation request must be a JSON object')
        return web.json_response(await _run(_SEQUENCE_EXECUTOR, call, body))
    except (ValueError,OSError,KeyError,TypeError) as error:
        return web.json_response({'ok':False,'error':str(error)},status=400)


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
    story_job.JOBS.updated = lambda job: instance.send_sync("h3c-story", {"job": job.id}, job.client or None)
    routes.post(STATUS_ROUTE)(timeline_status)
    routes.post(VIDEO_BUILD_ROUTE)(timeline_video_build)
    routes.post('/h3c/generations/start')(generation_start)
    routes.post('/h3c/generations/history')(generation_history)
    routes.post(REGENERATION_ROUTE)(timeline_regeneration)
    routes.post(TAKES_ROUTE)(timeline_takes)
    routes.post(USE_TAKE_ROUTE)(timeline_use_take)
    routes.post(DELETE_TAKES_ROUTE)(timeline_delete_takes)
    routes.post(RATE_TAKE_ROUTE)(timeline_rate_take)
    routes.post(PREPARE_ROUTE)(timeline_prepare)
    routes.get(INSTRUCTIONS_ROUTE)(timeline_instructions)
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
    routes.post("/h3c/stills/import")(still_import)
    routes.post("/h3c/stills/pin")(still_pin)
    routes.post("/h3c/generations/export")(generation_export)
    routes.post("/h3c/generations/preflight")(generation_preflight)
    routes.post("/h3c/generations/import")(generation_import)
    routes.post("/h3c/stills/sources")(still_sources)
    routes.post("/h3c/stills/prepare")(still_prepare)
    routes.post("/h3c/stills/result")(still_result)
    routes.get("/h3c/refmods")(refmod_library)
    routes.get("/h3c/refmods/thumbnail")(refmod_thumbnail)
    routes.post(WRITE_ROUTE)(story_write)
    routes.post('/h3c/still-prompts/prepare')(still_prompt_prepare)
    routes.post('/h3c/still-prompts/instructions')(still_prompt_instructions)
    routes.post(CHECK_ROUTE)(story_check_start)
    routes.get(JOB_ROUTE)(story_job_view)
    routes.post(CANCEL_ROUTE)(story_cancel)
    routes.post(KEY_ROUTE)(story_key)
    routes.get(KEYS_ROUTE)(story_hosts)
    routes.get(CURRENT_ROUTE)(story_current)
    routes.post(TAKEN_ROUTE)(story_taken)
    routes.get(TEMPLATES_ROUTE)(story_templates_view)
    routes.get(STATE_ROUTE)(state_view)
    routes.post(STATE_ROUTE)(state_save)
    routes.get('/h3c/stories')(story_library_view)
    routes.post('/h3c/stories')(story_library_save)
    routes.post('/h3c/stories/checkpoint')(story_checkpoint_save)
    routes.post('/h3c/stories/restore')(story_checkpoint_restore)
    routes.post('/h3c/stories/duplicate')(story_duplicate)
    routes.post('/h3c/prompts/fields')(prompt_field_view)
    routes.post('/h3c/stories/delete')(story_library_delete)
    routes.post('/h3c/stories/rename')(story_library_rename)
    routes.get('/h3c/library/projects')(library_projects_list)
    routes.post('/h3c/library/projects/{id}/meta')(library_project_meta)
    routes.post('/h3c/library/projects/{id}/trash')(library_project_trash)
    routes.post('/h3c/library/projects/{id}/restore')(library_project_restore)
    routes.post('/h3c/library/projects/{id}/delete')(library_project_delete)
    routes.post('/h3c/library/projects/{id}/duplicate')(library_project_duplicate)
    routes.post('/h3c/library/bulk')(library_bulk_action)
    routes.post('/h3c/library/folders')(library_folders_manage)
    from .timeline_api import routes as project_routes
    api = project_routes.runtime(instance)
    project_routes.register(instance, api)
    instance.h3c_timeline_api = api
    from .agent_api import routes as agent_routes
    agent_routes.register(instance)
    return True
