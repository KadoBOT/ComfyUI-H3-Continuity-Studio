"""HTTP routes: the H3 Timeline editor's status, and H3 Story's Write jobs and keys."""

import asyncio
import json

from aiohttp import web
from .timeline_api.contracts import APIError

from . import project_store, prompt_fields, reference_assets, saved_state, story_backend, story_library, story_names, story_bible, story_job, story_keys, story_templates, story_writer, refmods, audio_tracks, takes, stills, timeline_prepare as preparation

STATUS_ROUTE = "/h3c/timeline/status"
REGENERATION_ROUTE = "/h3c/timeline/regeneration"
TAKES_ROUTE = "/h3c/timeline/takes"
USE_TAKE_ROUTE = "/h3c/timeline/takes/use"
DELETE_TAKES_ROUTE = "/h3c/timeline/takes/delete"
RATE_TAKE_ROUTE = "/h3c/timeline/takes/rate"
PREPARE_ROUTE = "/h3c/timeline/prepare"
INSTRUCTIONS_ROUTE = "/h3c/timeline/instructions"
BIBLE_ROUTE = "/h3c/timeline/bible"
WRITE_ROUTE = "/h3c/story/write"
OUTLINE_ROUTE = "/h3c/story/outline"
EXPAND_ROUTE = "/h3c/story/expand"
RIPPLE_ROUTE = "/h3c/story/ripple"
CHECK_ROUTE = "/h3c/story/check"
JOB_ROUTE = "/h3c/story/job"
CANCEL_ROUTE = "/h3c/story/cancel"
KEY_ROUTE = "/h3c/story/key"
KEYS_ROUTE = "/h3c/story/keys"
STORY_SETTINGS_ROUTE = "/h3c/story/settings"
CURRENT_ROUTE = "/h3c/story/current"
TAKEN_ROUTE = "/h3c/story/taken"
TEMPLATES_ROUTE = "/h3c/story/templates"
STATE_ROUTE = "/h3c/state"


async def story_library_view(request):
    try:
        identity = request.query.get('id')
        if request.query.get('graph'):
            return web.json_response({'deleted': saved_state.deleted(request.query['graph'])})
        result = await asyncio.to_thread(story_library.load, identity) if identity else {
            'stories': await asyncio.to_thread(story_library.listing), 'names': await asyncio.to_thread(story_names.read)}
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
        result = await asyncio.to_thread(story_library.save, body['graph'], body['story'], body['workflow'], sequence, body.get('revision'), body.get('library_revision'), body.get('prompt'))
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
        result = await asyncio.to_thread(story_library.save_checkpoint, body['graph'], body['story'],
                                         body['workflow'], body['sequence'], body.get('name'))
        return web.json_response(result)
    except (ValueError, OSError, KeyError, TypeError, APIError) as error:
        return web.json_response({'error': str(error)}, status=400)


async def story_checkpoint_restore(request):
    try:
        body = await _object(request) or {}
        if story_job.JOBS.busy('') or story_job.JOBS.comfy.busy():
            raise ValueError('Wait for Story writing and rendering to finish before opening a checkpoint.')
        return web.json_response(await asyncio.to_thread(story_library.restore_checkpoint, body['id']))
    except (ValueError, OSError, KeyError, TypeError, APIError) as error:
        return web.json_response({'error': str(error)}, status=400)


async def story_duplicate(request):
    try:
        body = await _object(request) or {}
        if story_job.JOBS.busy('') or story_job.JOBS.comfy.busy():
            raise ValueError('Wait for Story writing and rendering to finish before duplicating a story.')
        return web.json_response(await asyncio.to_thread(story_library.duplicate, body['graph'], body['story'], body['workflow'],
                                                         body['sequence'], body.get('title'), body.get('timeline_json')))
    except (ValueError, OSError, KeyError, TypeError, APIError) as error:
        return web.json_response({'error': str(error)}, status=400)


async def prompt_field_view(request):
    try:
        return web.json_response(prompt_fields.request(await _object(request) or {}))
    except (ValueError, TypeError) as error:
        return web.json_response({'error': str(error)}, status=400)


async def story_library_rename(request):
    try:
        body = await _object(request) or {}
        return web.json_response({'names': await asyncio.to_thread(story_names.rename, body.get('key'), body.get('name', ''))})
    except (ValueError, OSError) as error:
        return web.json_response({'error': str(error)}, status=400)


async def story_library_delete(request):
    try:
        body = await _object(request) or {}
        if story_job.JOBS.busy('') or story_job.JOBS.comfy.busy():
            raise ValueError('Wait for Story writing and rendering to finish before deleting a story.')
        # Keep the queue-idle check and deletion in one event-loop turn; a new HTTP write/render cannot slip between them.
        result = story_library.delete(body['id'])
        return web.json_response(result)
    except (ValueError, OSError, KeyError, TypeError, APIError) as error:
        return web.json_response({'error': str(error)}, status=400)


async def state_view(request):
    try:
        query = request.query
        if query.get("kind") != "workflow":
            raise ValueError("Unknown H3 state type.")
        record = saved_state.read(query["kind"], query.get("graph", ""), query.get("node", ""))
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
        record = saved_state.write(body["kind"], body.get("graph", ""), body.get("node", ""), value, revision)
        return web.json_response(record, status=409 if record.get("conflict") else 200)
    except (ValueError, OSError) as error:
        return web.json_response({"error": f"Could not save H3 state: {error}"}, status=400)


async def timeline_status(request):
    try:
        body = await request.json()
    except ValueError:
        return web.json_response({"ok": False, "error": "H3 Timeline: the status request is not JSON"})
    return web.json_response(await asyncio.to_thread(takes.status, body))


async def timeline_regeneration(request):
    from . import regeneration
    body = await _object(request)
    if body is None:
        return web.json_response({"ok": False, "error": "H3 Timeline: regeneration requires a JSON object"}, status=400)
    return web.json_response(await asyncio.to_thread(regeneration.request, body))


async def _takes_request(request, action):
    body = await _object(request)
    if body is None:
        return web.json_response({"ok": False, "error": takes.REQUEST})
    return web.json_response(await asyncio.to_thread(action, body))


async def timeline_takes(request):
    return await _takes_request(request, takes.listing)


async def timeline_use_take(request):
    return await _takes_request(request, takes.use)


async def timeline_delete_takes(request):
    return await _takes_request(request, takes.delete)


async def timeline_rate_take(request):
    return await _takes_request(request, takes.rate)


async def audio_info(request):
    try:
        body = await _object(request) or {}
        info = await asyncio.to_thread(audio_tracks.metadata, body.get("file"))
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
        file = await asyncio.to_thread(stills.import_image, data)
        return web.json_response({"ok": True, "file": file})
    except (ValueError, OSError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def still_pin(request):
    try:
        body = await _object(request) or {}
        return web.json_response({'ok': True, **stills.pin_image(body['file'])})
    except (ValueError, OSError, KeyError, TypeError) as error:
        return web.json_response({'ok': False, 'error': str(error)})


async def still_sources(request):
    result = await asyncio.to_thread(stills.sources, await _object(request))
    return web.json_response(result, status=200 if result['ok'] else 400)


async def still_result(request):
    result = await asyncio.to_thread(stills.result, await _object(request))
    return web.json_response(result, status=200 if result['ok'] else 400)


async def still_prepare(request):
    result = await asyncio.to_thread(stills.prepare, await _object(request))
    return web.json_response(result, status=200 if result['ok'] else 400)


async def reference_catalog(request):
    try:
        body = await _object(request)
        document = json.loads(body['timeline'])
        assets = await asyncio.to_thread(reference_assets.catalog, document, body)
        return web.json_response({'ok': True, 'assets': assets})
    except (ValueError, KeyError, TypeError) as error:
        return web.json_response({'ok': False, 'error': str(error)}, status=400)


async def scene_map_preview(request):
    try:
        body = await _object(request)
        from . import scene_maps
        result = await asyncio.to_thread(scene_maps.preview, body['timeline'], body['box'])
        return web.json_response({'ok': True, **result})
    except (ValueError, KeyError, TypeError) as error:
        return web.json_response({'ok': False, 'error': str(error)}, status=400)


async def reference_approve(request):
    try:
        body = await _object(request)
        timeline = await asyncio.to_thread(reference_assets.approve, json.loads(body['timeline']),
                                          body['asset_key'], body['candidate_id'], body['expected_revision'],body)
        return web.json_response({'ok': True, 'timeline': timeline})
    except (ValueError, KeyError, TypeError, OSError) as error:
        return web.json_response({'ok': False, 'error': str(error)}, status=400)


async def reference_prepare(request):
    result = await asyncio.to_thread(reference_assets.prepare, await _object(request))
    return web.json_response(result, status=200 if result['ok'] else 400)


async def reference_result(request):
    result = await asyncio.to_thread(reference_assets.result, await _object(request))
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
    result = await asyncio.to_thread(preparation.prepare, body)
    return web.json_response(result, status=200 if result["ok"] else 400)


async def timeline_bible(request):
    body = await _object(request)
    result = await asyncio.to_thread(story_bible.handle, body)
    return web.json_response(result, status=200 if result["ok"] else 400)


async def timeline_instructions(request):
    return web.json_response(await asyncio.to_thread(preparation.instructions))


async def refmod_library(request):
    try:
        return web.json_response({"entries": refmods.library()})
    except (ValueError, OSError) as error:
        return web.json_response({"entries": [], "error": str(error)}, status=400)


async def refmod_thumbnail(request):
    try:
        pack, _ = refmods.backend()
        path = refmods.thumbnail(pack._find_mod_path(request.query.get("name", "")))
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
    body = await _object(request)
    if body is None:
        return web.json_response({"ok": False, "error": "The Write request is not a JSON object."})
    return web.json_response(story_job.JOBS.start(body))


async def story_outline(request):
    body = await _object(request)
    if body is None:
        return web.json_response({"ok": False, "error": "The outline request is not a JSON object."}, status=400)
    return web.json_response(story_writer.WRITER_JOBS.start_outline(body))


async def story_expand(request):
    body = await _object(request)
    if body is None:
        return web.json_response({"ok": False, "error": "The expand request is not a JSON object."}, status=400)
    return web.json_response(story_writer.WRITER_JOBS.start_expand(body))


async def story_ripple(request):
    body = await _object(request)
    if body is None:
        return web.json_response({"ok": False, "error": "The ripple request is not a JSON object."}, status=400)
    return web.json_response(story_writer.WRITER_JOBS.start_ripple(body))


async def story_check_start(request):
    body = await _object(request)
    if body is None:
        return web.json_response({"ok": False, "error": "The check request is not a JSON object."})
    return web.json_response(story_job.JOBS.start_check(body))


async def still_prompt_prepare(request):
    body = await _object(request)
    if body is None:
        return web.json_response({'ok': False, 'error': 'The still prompt request is not a JSON object.'})
    return web.json_response(story_job.JOBS.start_still_prompts(body))


async def still_prompt_instructions(request):
    return web.json_response({'ok': True, 'instructions': story_job.still_prompt_preparation.DEFAULT_INSTRUCTIONS})


async def story_job_view(request):
    query = request.query
    job_id = query.get("id", "")
    writer_view = story_writer.WRITER_JOBS.poll(job_id)
    if writer_view is not None:
        return web.json_response(writer_view)
    return web.json_response(story_job.JOBS.poll(job_id, query.get("graph", ""), query.get("story", "")))


async def story_cancel(request):
    body = await _object(request) or {}
    job_id = str(body.get("job") or body.get("id") or "")
    writer_cancelled = story_writer.WRITER_JOBS.cancel(job_id)
    if writer_cancelled is not None:
        return web.json_response(writer_cancelled)
    return web.json_response(story_job.JOBS.cancel(job_id))


async def story_current(request):
    query = request.query
    return web.json_response(story_job.JOBS.current(query.get("client", ""), query.get("graph", ""),
                                                    query.get("story", ""), query.get("recover") == "true"))


async def story_taken(request):
    body = await _object(request) or {}
    return web.json_response(story_job.JOBS.take(str(body.get("job", ""))))


async def story_key(request):
    body = await _object(request)
    if body is None:
        return web.json_response({"ok": False, "error": "The key request is not a JSON object."})
    try:
        hosts = story_keys.save(str(body.get("base_url") or ""), str(body.get("key") or ""))
    except ValueError as error:
        return web.json_response({"ok": False, "error": str(error)})
    return web.json_response({"ok": True, "hosts": hosts})


async def story_hosts(request):
    return web.json_response({"ok": True, "hosts": story_keys.hosts()})


_STORY_SETTINGS_KEYS = ("base_url", "model", "pictures", "thinking", "preferred_backend")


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
    return {
        "ok": True,
        "settings": settings,
        "host": host,
        "has_key": has_key,
        "hosts": saved_hosts,
        "text_generator": detected,
        "active_backend": active_backend,
    }


async def story_settings_view(request):
    try:
        settings = await asyncio.to_thread(story_backend.load_ai_settings)
        snapshot = None
        project_id = request.query.get("project_id")
        if project_id:
            snap_record = await asyncio.to_thread(project_store.load_workflow_snapshot, project_id)
            if isinstance(snap_record, dict) and isinstance(snap_record.get("workflow_api"), dict):
                snapshot = snap_record["workflow_api"]
        timeline_id = request.query.get("timeline_id")
        return web.json_response(_story_settings_payload(settings, snapshot=snapshot, timeline_id=timeline_id))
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
            settings = await asyncio.to_thread(story_backend.save_ai_settings, updates)
        else:
            settings = await asyncio.to_thread(story_backend.load_ai_settings)
        snapshot = body.get("snapshot") if isinstance(body.get("snapshot"), dict) else body.get("prompt")
        if not isinstance(snapshot, dict):
            snapshot = None
        timeline_id = body.get("timeline_id")
        return web.json_response(_story_settings_payload(settings, snapshot=snapshot, timeline_id=timeline_id))
    except (ValueError, OSError, TypeError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def story_templates_view(request):
    return web.json_response(await asyncio.to_thread(story_templates.listing))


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
        return web.json_response(await asyncio.to_thread(call,body))
    except (ValueError,OSError,KeyError,TypeError) as error:
        return web.json_response({'ok':False,'error':str(error)},status=400)


async def projects_list(request):
    try:
        return web.json_response({"projects": await asyncio.to_thread(project_store.list_projects)})
    except (ValueError, OSError) as error:
        return web.json_response({"error": str(error)}, status=400)


async def project_load(request):
    try:
        pid = request.match_info["id"]
        project = await asyncio.to_thread(project_store.load_current, pid)
        if project is None:
            return web.json_response({"error": f"Project {pid!r} not found."}, status=404)
        checkpoints = await asyncio.to_thread(project_store.list_checkpoints, pid)
        snapshot = await asyncio.to_thread(project_store.load_workflow_snapshot, pid)
        payload = {"project": project, "checkpoints": checkpoints}
        if snapshot is not None:
            payload["workflow_snapshot"] = snapshot
        return web.json_response(payload)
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
            existing = await asyncio.to_thread(project_store.load_current, pid)
            sequence = (existing.get("sequence") if existing else None) or "timeline"
        result = await asyncio.to_thread(
            project_store.save_current,
            pid,
            title=body.get("title"),
            sequence=sequence,
            timeline=body.get("timeline"),
            story_settings=body.get("story_settings"),
            expected_revision=body.get("expected_revision"),
        )
        return web.json_response(result, status=409 if result.get("conflict") else 200)
    except (ValueError, OSError, KeyError, TypeError) as error:
        return web.json_response({"error": str(error)}, status=400)


async def project_snapshot(request):
    try:
        pid = request.match_info["id"]
        body = await _object(request)
        if body is None:
            raise ValueError("Workflow snapshot request must be a JSON object.")
        result = await asyncio.to_thread(
            project_store.save_workflow_snapshot,
            pid,
            body.get("workflow_ui"),
            body.get("workflow_api"),
        )
        return web.json_response(result)
    except (ValueError, OSError, KeyError, TypeError) as error:
        return web.json_response({"error": str(error)}, status=400)


async def project_checkpoint_save(request):
    try:
        pid = request.match_info["id"]
        body = await _object(request)
        if body is None:
            raise ValueError("Checkpoint request must be a JSON object.")
        timeline = body.get("timeline")
        sequence = body.get("sequence")
        if timeline is None or sequence is None:
            current = await asyncio.to_thread(project_store.load_current, pid)
            if current is not None:
                if timeline is None:
                    timeline = current.get("timeline")
                if sequence is None:
                    sequence = current.get("sequence")
        checkpoint = await asyncio.to_thread(
            project_store.save_checkpoint,
            pid,
            body.get("name"),
            timeline=timeline,
            sequence=sequence,
        )
        return web.json_response({"checkpoint": checkpoint})
    except (ValueError, OSError, KeyError, TypeError) as error:
        return web.json_response({"error": str(error)}, status=400)


async def project_checkpoint_restore(request):
    try:
        pid = request.match_info["id"]
        cid = request.match_info["cid"]
        result = await asyncio.to_thread(project_store.restore_checkpoint, pid, cid)
        return web.json_response(result)
    except (ValueError, OSError, KeyError, TypeError) as error:
        return web.json_response({"error": str(error)}, status=400)


async def project_checkpoint_delete(request):
    try:
        pid = request.match_info["id"]
        cid = request.match_info["cid"]
        result = await asyncio.to_thread(project_store.delete_checkpoint, pid, cid)
        return web.json_response(result)
    except (ValueError, OSError, KeyError, TypeError) as error:
        return web.json_response({"error": str(error)}, status=400)


async def project_duplicate(request):
    try:
        pid = request.match_info["id"]
        body = await _object(request) or {}
        project = await asyncio.to_thread(project_store.duplicate_project, pid, body.get("title"))
        return web.json_response({"project": project})
    except (ValueError, OSError, KeyError, TypeError) as error:
        return web.json_response({"error": str(error)}, status=400)


async def project_delete(request):
    try:
        pid = request.match_info["id"]
        result = await asyncio.to_thread(project_store.delete_project, pid)
        return web.json_response(result)
    except (ValueError, OSError, KeyError, TypeError) as error:
        return web.json_response({"error": str(error)}, status=400)


async def project_export(request):
    try:
        pid = request.match_info["id"]
        archive = await asyncio.to_thread(project_store.export_json, pid)
        return web.json_response(archive)
    except (ValueError, OSError, KeyError, TypeError) as error:
        return web.json_response({"error": str(error)}, status=400)


async def project_import(request):
    try:
        body = await _object(request)
        if body is None:
            raise ValueError("Project import request must be a JSON object.")
        project = await asyncio.to_thread(project_store.import_json, body)
        return web.json_response({"project": project})
    except (ValueError, OSError, KeyError, TypeError) as error:
        return web.json_response({"error": str(error)}, status=400)


async def projects_migrate_legacy(request):
    try:
        imported = await asyncio.to_thread(project_store.import_legacy_h3c_state)
        return web.json_response({"imported": imported})
    except (ValueError, OSError, KeyError, TypeError) as error:
        return web.json_response({"error": str(error)}, status=400)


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
    routes.post(OUTLINE_ROUTE)(story_outline)
    routes.post(EXPAND_ROUTE)(story_expand)
    routes.post(RIPPLE_ROUTE)(story_ripple)
    routes.post('/h3c/still-prompts/prepare')(still_prompt_prepare)
    routes.post('/h3c/still-prompts/instructions')(still_prompt_instructions)
    routes.post(CHECK_ROUTE)(story_check_start)
    routes.get(JOB_ROUTE)(story_job_view)
    routes.post(CANCEL_ROUTE)(story_cancel)
    routes.post(KEY_ROUTE)(story_key)
    routes.get(KEYS_ROUTE)(story_hosts)
    routes.get(STORY_SETTINGS_ROUTE)(story_settings_view)
    routes.post(STORY_SETTINGS_ROUTE)(story_settings_save)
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
    routes.get("/h3c/projects")(projects_list)
    routes.post("/h3c/projects/import")(project_import)
    routes.post("/h3c/projects/migrate-legacy")(projects_migrate_legacy)
    routes.get("/h3c/projects/{id}")(project_load)
    routes.delete("/h3c/projects/{id}")(project_delete)
    routes.post("/h3c/projects/{id}/save")(project_save)
    routes.post("/h3c/projects/{id}/snapshot")(project_snapshot)
    routes.post("/h3c/projects/{id}/checkpoints")(project_checkpoint_save)
    routes.post("/h3c/projects/{id}/checkpoints/{cid}/restore")(project_checkpoint_restore)
    routes.delete("/h3c/projects/{id}/checkpoints/{cid}")(project_checkpoint_delete)
    routes.post("/h3c/projects/{id}/duplicate")(project_duplicate)
    routes.get("/h3c/projects/{id}/export")(project_export)
    from .timeline_api import routes as project_routes
    api = project_routes.runtime(instance)
    project_routes.register(instance, api)
    instance.h3c_timeline_api = api
    from .agent_api import routes as agent_routes
    agent_routes.register(instance)
    return True
