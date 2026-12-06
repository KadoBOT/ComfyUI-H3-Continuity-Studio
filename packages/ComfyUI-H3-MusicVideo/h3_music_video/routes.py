"""HTTP routes for ComfyUI-H3-MusicVideo strictly under `/h3mv/*`."""

from aiohttp import web

from . import __version__, bvh, face, face_author, master, pose, previz3d, tiers

HEALTH_ROUTE = "/h3mv/health"
CAPABILITIES_ROUTE = "/h3mv/capabilities"
POSE_LIST_ROUTE = "/h3mv/pose/list"
POSE_PREVIEW_ROUTE = "/h3mv/pose/preview"
PREVIZ_LIBRARY_ROUTE = "/h3mv/previz/library"
PREVIZ_RENDER_ROUTE = "/h3mv/previz/render"
PREVIZ_BVH_PARSE_ROUTE = "/h3mv/previz/bvh-parse"
FACE_LIST_ROUTE = "/h3mv/face/list"
FACE_PLAN_ROUTE = "/h3mv/face/plan"
FACE_AUTHOR_ROUTE = "/h3mv/face/author"
MASTER_CUT_PLAN_ROUTE = "/h3mv/master/cut-plan"
ROUTES = (
    HEALTH_ROUTE,
    CAPABILITIES_ROUTE,
    POSE_LIST_ROUTE,
    POSE_PREVIEW_ROUTE,
    PREVIZ_LIBRARY_ROUTE,
    PREVIZ_RENDER_ROUTE,
    PREVIZ_BVH_PARSE_ROUTE,
    FACE_LIST_ROUTE,
    FACE_PLAN_ROUTE,
    FACE_AUTHOR_ROUTE,
    MASTER_CUT_PLAN_ROUTE,
)

_registered = False


async def health_handler(request):
    return web.json_response({"ok": True, "package": "ComfyUI-H3-MusicVideo", "version": __version__})


async def capabilities_handler(request):
    return web.json_response({"ok": True, "version": __version__, **tiers.capabilities()})


async def pose_list_handler(request):
    sequence = request.query.get("sequence", "default")
    cache_dir = pose.pose_cache_dir(sequence)
    items = []
    if cache_dir is not None and cache_dir.is_dir():
        for entry in sorted(cache_dir.glob("pose_*.pt")):
            stat = entry.stat()
            items.append({"file": entry.name, "bytes": stat.st_size, "mtime": stat.st_mtime})
    return web.json_response({"ok": True, "sequence": sequence, "items": items})


async def pose_preview_handler(request):
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "Expected JSON body"}, status=400)
    if not isinstance(body, dict):
        return web.json_response({"ok": False, "error": "Expected JSON object"}, status=400)
    src_fps = float(body.get("src_fps", 24.0) or 24.0)
    raw_frames = max(1, int(body.get("frames", 73) or 73))
    keyframe_step = max(1, int(body.get("keyframe_step", pose.GRID) or pose.GRID))
    mode = str(body.get("mode", "add_guide"))
    has_native_root = bool(body.get("has_native_scene_root", True))
    frames_24 = max(1, int(round(raw_frames * pose.FPS / src_fps))) if abs(src_fps - pose.FPS) > 1e-3 else raw_frames
    keyframes = pose.select_keyframe_indices(frames_24, step=keyframe_step)
    warnings = []
    if abs(src_fps - pose.FPS) > 1e-3:
        warnings.append(f"Source {src_fps:.1f} fps will be normalized to 24 fps CFR ({raw_frames}f -> {frames_24}f) via H3MV_FPSNormalize24.")
    if mode == "imported_video" and not has_native_root:
        warnings.append("Imported dance clip is at scene root; prepend a native H3 establishing shot to keep H3C_ContinuityProtection active.")
    return web.json_response({
        "ok": True,
        "mode": mode,
        "src_fps": src_fps,
        "frames_24fps": frames_24,
        "keyframe_indices": keyframes,
        "warnings": warnings,
    })


async def face_list_handler(request):
    sequence = request.query.get("sequence", "default")
    cache_dir = face.face_cache_dir(sequence)
    items = []
    if cache_dir is not None and cache_dir.is_dir():
        for entry in sorted(cache_dir.glob("face_lm_*.pt")):
            stat = entry.stat()
            items.append({"file": entry.name, "bytes": stat.st_size, "mtime": stat.st_mtime})
    return web.json_response({"ok": True, "sequence": sequence, "items": items})


async def face_plan_handler(request):
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "Expected JSON body"}, status=400)
    if not isinstance(body, dict):
        return web.json_response({"ok": False, "error": "Expected JSON object"}, status=400)
    vocals_on_screen = bool(body.get("vocals_on_screen", False))
    has_driving_video = bool(body.get("has_driving_video", False))
    driving_fps = float(body.get("driving_fps", 24.0) or 24.0)
    stylized_25d = bool(body.get("stylized_25d", False))
    if not vocals_on_screen:
        action = "skip_non_vocal"
        backend = "none"
    elif has_driving_video:
        action = "video_driven"
        backend = "wan_animate_crop" if stylized_25d else "liveportrait"
    else:
        action = "audio_lipsync"
        backend = "latentsync"
    warnings = []
    if has_driving_video and abs(driving_fps - face.FPS) > 1e-3:
        warnings.append(f"Driving face video ({driving_fps:.1f} fps) will be normalized to 24 fps CFR before compositing.")
    if vocals_on_screen:
        warnings.append("Run Face Performance as a post-H3 take pass BEFORE MSAMVGrade / DLSS5 / VSR to preserve style & lighting.")
    return web.json_response({
        "ok": True,
        "action": action,
        "recommended_backend": backend,
        "vocals_on_screen": vocals_on_screen,
        "warnings": warnings,
    })


async def previz_library_handler(request):
    return web.json_response({
        "ok": True,
        **previz3d.library_catalog(),
        "face_presets": face_author.face_preset_catalog(),
    })


async def previz_render_handler(request):
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "Expected JSON body"}, status=400)
    if not isinstance(body, dict):
        return web.json_response({"ok": False, "error": "Expected JSON object"}, status=400)
    spec = body.get("spec") if isinstance(body.get("spec"), dict) else body
    sequence = str(body.get("sequence") or "default")
    clip_name = body.get("clip_name")
    try:
        saved = previz3d.render_and_save_previz(spec, sequence_name=sequence, clip_name=clip_name)
    except (ValueError, RuntimeError) as err:
        return web.json_response({"ok": False, "error": str(err)}, status=400)
    return web.json_response({"ok": True, **saved})


async def previz_bvh_parse_handler(request):
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "Expected JSON body"}, status=400)
    if not isinstance(body, dict) or not isinstance(body.get("bvh_text"), str):
        return web.json_response({"ok": False, "error": "Expected JSON object with 'bvh_text'"}, status=400)
    max_frames = body.get("max_frames")
    try:
        parsed = bvh.bvh_to_joint_frames(
            body["bvh_text"],
            max_frames=int(max_frames) if max_frames else None,
        )
    except ValueError as err:
        return web.json_response({"ok": False, "error": str(err)}, status=400)
    return web.json_response({
        "ok": True,
        "frames": parsed["frames"],
        "fps": parsed["fps"],
        "src_fps": parsed["src_fps"],
        "src_frames": parsed["src_frames"],
        "mapped_joints": parsed["mapped_joints"],
        "total_bvh_nodes": parsed["total_bvh_nodes"],
        "joints": bvh.CANONICAL_JOINTS,
        "joint_frames": parsed["joint_frames"].round(4).tolist(),
    })


async def face_author_handler(request):
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "Expected JSON body"}, status=400)
    if not isinstance(body, dict):
        return web.json_response({"ok": False, "error": "Expected JSON object"}, status=400)
    spec = body.get("spec") if isinstance(body.get("spec"), dict) else body
    sequence = str(body.get("sequence") or "default")
    clip_name = body.get("clip_name")
    try:
        saved = face_author.render_and_save_face_author(spec, sequence_name=sequence, clip_name=clip_name)
    except (ValueError, RuntimeError) as err:
        return web.json_response({"ok": False, "error": str(err)}, status=400)
    return web.json_response({"ok": True, **saved})


async def master_cut_plan_handler(request):
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "Expected JSON body"}, status=400)
    if not isinstance(body, dict):
        return web.json_response({"ok": False, "error": "Expected JSON object"}, status=400)
    try:
        plan = master.build_beat_synced_switch(
            body.get("video_ids") or [],
            int(body.get("played_frames", 73)),
            bpm=float(body.get("bpm", 120.0)),
            beats_per_cut=float(body.get("beats_per_cut", 2.0)),
            offset_seconds=float(body.get("offset_seconds", 0.0)),
            fade_frames=int(body.get("fade_frames", 0)),
            pattern=str(body.get("pattern", "round_robin")),
        )
    except ValueError as err:
        return web.json_response({"ok": False, "error": str(err)}, status=400)
    return web.json_response({"ok": True, "switch": plan})


def register(server=None) -> bool:
    """Idempotently register `/h3mv/*` routes without touching `/h3c/*`."""
    global _registered
    if server is None:
        try:
            from server import PromptServer
            server = PromptServer.instance
        except Exception:
            return False
    if server is None or not hasattr(server, "routes"):
        return False
    if getattr(server, "_h3mv_routes_registered", False):
        return False
    server.routes.get(HEALTH_ROUTE)(health_handler)
    server.routes.get(CAPABILITIES_ROUTE)(capabilities_handler)
    server.routes.get(POSE_LIST_ROUTE)(pose_list_handler)
    server.routes.post(POSE_PREVIEW_ROUTE)(pose_preview_handler)
    server.routes.get(PREVIZ_LIBRARY_ROUTE)(previz_library_handler)
    server.routes.post(PREVIZ_RENDER_ROUTE)(previz_render_handler)
    server.routes.post(PREVIZ_BVH_PARSE_ROUTE)(previz_bvh_parse_handler)
    server.routes.get(FACE_LIST_ROUTE)(face_list_handler)
    server.routes.post(FACE_PLAN_ROUTE)(face_plan_handler)
    server.routes.post(FACE_AUTHOR_ROUTE)(face_author_handler)
    server.routes.post(MASTER_CUT_PLAN_ROUTE)(master_cut_plan_handler)
    server._h3mv_routes_registered = True
    _registered = True
    return True
