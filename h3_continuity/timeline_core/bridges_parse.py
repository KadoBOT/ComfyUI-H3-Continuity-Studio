"""H3 Timeline submodule: bridges_parse."""

import re
import zlib
from .constants import (
    BRIDGE_AUDIO_MODES,
    BRIDGE_CAMERA_AMPLITUDES,
    BRIDGE_CAMERA_KEYS,
    BRIDGE_CAMERA_SPEEDS,
    BRIDGE_FRAMES,
    BRIDGE_MAX_FRAMES,
    BRIDGE_MIN_FRAMES,
    BRIDGE_MODES,
    BRIDGE_SEAM_MODES,
    BridgeError,
    MAX_SEED,
)
from .frame_grid import (
    is_fresh,
    previous_index,
)

def _bridge_camera(raw, index):
    if raw is None:
        return None
    n = index + 1
    if not isinstance(raw, dict):
        raise BridgeError(index, f"bridge {n} camera must be an object")
    extra = sorted(set(raw) - BRIDGE_CAMERA_KEYS)
    if extra:
        raise BridgeError(index, f"bridge {n} camera has unknown key(s): {', '.join(extra)}")
    out = {}
    for key in ("movement_id", "variant_id", "movement", "direction", "speed", "amplitude"):
        if key in raw and raw[key] is not None:
            if not isinstance(raw[key], str):
                raise BridgeError(index, f"bridge {n} camera.{key} must be text")
            out[key] = raw[key].strip()
    for key in ("secondary_movement_id", "secondary_variant_id", "secondary_movement", "secondary_direction"):
        if key in raw and raw[key] is not None:
            if not isinstance(raw[key], str):
                raise BridgeError(index, f"bridge {n} camera.{key} must be text")
            val = raw[key].strip()
            if val:
                out[key] = val
    if out.get("speed", "") not in BRIDGE_CAMERA_SPEEDS:
        raise BridgeError(index, f"bridge {n} camera.speed must be slow, normal or fast")
    if out.get("amplitude", "") not in BRIDGE_CAMERA_AMPLITUDES:
        raise BridgeError(index, f"bridge {n} camera.amplitude must be small, normal or large")
    movement_id = out.get("movement_id") or ""
    variant_id = out.get("variant_id") or ""
    if variant_id and not movement_id:
        raise BridgeError(index, f"bridge {n} camera.variant_id requires camera.movement_id")
    sec_move_id = out.get("secondary_movement_id") or ""
    sec_var_id = out.get("secondary_variant_id") or ""
    sec_move = out.get("secondary_movement") or ""
    sec_dir = out.get("secondary_direction") or ""
    has_secondary = bool(sec_move_id or sec_var_id or sec_move or sec_dir)
    if sec_var_id and not sec_move_id:
        raise BridgeError(index, f"bridge {n} camera.secondary_variant_id requires camera.secondary_movement_id")
    if sec_dir and not (sec_move or sec_move_id):
        raise BridgeError(
            index,
            f"bridge {n} camera.secondary_direction requires camera.secondary_movement or camera.secondary_movement_id",
        )
    if has_secondary and not (out.get("movement") or movement_id):
        raise BridgeError(index, f"bridge {n} camera secondary movement requires a primary movement")
    movements = None
    if movement_id or sec_move_id:
        from .. import camera_catalog
        movements = camera_catalog.load_camera_catalog().get("movements", [])
    if movement_id:
        move = next((m for m in movements if m.get("id") == movement_id), None)
        if move is None:
            raise BridgeError(index, f"bridge {n} camera.movement_id {movement_id!r} is not in the camera catalog")
        variants = move.get("variants") or []
        chosen_variant = None
        if variant_id:
            chosen_variant = next((v for v in variants if v.get("id") == variant_id), None)
            if chosen_variant is None:
                raise BridgeError(
                    index,
                    f"bridge {n} camera.variant_id {variant_id!r} does not belong to movement {movement_id!r}",
                )
        elif move.get("defaultVariant"):
            chosen_variant = next((v for v in variants if v.get("id") == move["defaultVariant"]), None)
        if chosen_variant is None and variants:
            chosen_variant = variants[0]
        cues = (chosen_variant or {}).get("cues") or {}
        if not out.get("movement"):
            out["movement"] = str(cues.get("camera_movement") or move.get("label") or "").strip()
        if not out.get("direction") and cues.get("camera_direction"):
            out["direction"] = str(cues["camera_direction"]).strip()
    if not out.get("movement"):
        raise BridgeError(index, f"bridge {n} camera needs a nonempty movement")
    if sec_move_id:
        sec_move_obj = next((m for m in movements if m.get("id") == sec_move_id), None)
        if sec_move_obj is None:
            raise BridgeError(
                index,
                f"bridge {n} camera.secondary_movement_id {sec_move_id!r} is not in the camera catalog",
            )
        sec_variants = sec_move_obj.get("variants") or []
        chosen_sec = None
        if sec_var_id:
            chosen_sec = next((v for v in sec_variants if v.get("id") == sec_var_id), None)
            if chosen_sec is None:
                raise BridgeError(
                    index,
                    f"bridge {n} camera.secondary_variant_id {sec_var_id!r} does not belong to movement {sec_move_id!r}",
                )
        elif sec_move_obj.get("defaultVariant"):
            chosen_sec = next((v for v in sec_variants if v.get("id") == sec_move_obj["defaultVariant"]), None)
        if chosen_sec is None and sec_variants:
            chosen_sec = sec_variants[0]
        sec_cues = (chosen_sec or {}).get("cues") or {}
        if not out.get("secondary_movement"):
            out["secondary_movement"] = str(sec_cues.get("camera_movement") or sec_move_obj.get("label") or "").strip()
        if not out.get("secondary_direction") and sec_cues.get("camera_direction"):
            out["secondary_direction"] = str(sec_cues["camera_direction"]).strip()
    if out.get("secondary_movement_id") or out.get("secondary_movement"):
        from .. import camera_catalog
        ok, reason = camera_catalog.can_combine_movements(
            {"movement_id": out.get("movement_id") or "", "movement": out.get("movement") or ""},
            {"movement_id": out.get("secondary_movement_id") or "", "movement": out.get("secondary_movement") or ""},
        )
        if not ok:
            raise BridgeError(index, f"bridge {n} camera secondary movement conflicts with primary: {reason}")
    return out


def _bridges(raw, parsed):
    if not isinstance(raw, list):
        raise BridgeError(0, "bridges must be a list")
    positions = {box.id: index for index, box in enumerate(parsed.boxes)}
    bridges, taken = [], {}
    for index, item in enumerate(raw):
        n = index + 1
        before = item.get("before") if isinstance(item, dict) else None
        if not isinstance(before, str) or not before:
            raise BridgeError(index, f"bridge {n} needs the id of the box it leads into, as before")
        if before not in positions:
            raise BridgeError(index, f"bridge {n} leads into box {before!r}, which this Timeline doesn't have")
        position = positions[before]
        previous = previous_index(parsed, position)
        if previous is None:
            raise BridgeError(index, f"bridge {n} leads into box 1, which has no box before it")
        if not is_fresh(parsed, position):
            raise BridgeError(index, f"bridge {n} leads into box {position + 1}, which continues box {position}: "
                                     "a bridge needs a box that starts with Cut or New scene")
        if before in taken:
            raise BridgeError(index, f"bridges {taken[before] + 1} and {n} both lead into box {position + 1}")
        mode = item.get("mode", "insert")
        if mode not in BRIDGE_MODES:
            raise BridgeError(index, f"bridge {n} mode must be insert, flf2va, edit or replace")
        bypass = item.get("bypass", False)
        if type(bypass) is not bool:
            raise BridgeError(index, f"bridge {n} bypass must be true or false")
        if mode == "replace":
            if bool(parsed.layers.get(parsed.boxes[position].id)):
                raise BridgeError(index, f"bridge {n} leads into box {position + 1}, which has several videos")
            if bool(parsed.layers.get(parsed.boxes[previous].id)):
                raise BridgeError(index, f"bridge {n} leads out of box {position}, which has several videos")
            if "frames" in item:
                raise BridgeError(index, f"bridge {n} replaces footage, so it has left and right coverage, not frames")
            left, right = item.get("left"), item.get("right")
            if type(left) is not int or type(right) is not int or left < 0 or right < 0:
                raise BridgeError(index, f"bridge {n} left and right must be whole numbers of frames")
            if left + right not in BRIDGE_FRAMES:
                raise BridgeError(index, f"bridge {n} replaces {left + right} frames; a replacement covers 12, 29 or 46")
            for key in ("review", "selected"):
                if key in item and not isinstance(item[key], str):
                    raise BridgeError(index, f"bridge {n} {key} must be text")
        elif mode == "edit":
            if "frames" in item:
                raise BridgeError(index, f"bridge {n} replaces footage in-place, so it has left and right coverage, not frames")
            left, right = item.get("left"), item.get("right")
            if type(left) is not int or type(right) is not int or left < 1 or right < 1:
                raise BridgeError(index, f"bridge {n} left and right must each be at least 1 frame")
            total = left + right
            if not BRIDGE_MIN_FRAMES <= total <= BRIDGE_MAX_FRAMES:
                raise BridgeError(
                    index,
                    f"bridge {n} replaces {total} frames; an edit bridge covers {BRIDGE_MIN_FRAMES} to {BRIDGE_MAX_FRAMES} frames",
                )
            seam_mode = item.get("seam_mode", "auto")
            if seam_mode not in BRIDGE_SEAM_MODES:
                raise BridgeError(index, f"bridge {n} seam_mode must be auto, motion_blur, rack_focus or foreground_pass")
            audio_mode = item.get("audio_mode", "keep_original")
            if audio_mode not in BRIDGE_AUDIO_MODES:
                raise BridgeError(index, f"bridge {n} audio_mode must be keep_original or regenerate")
            camera = _bridge_camera(item.get("camera"), index)
        elif mode == "flf2va":
            if "left" in item or "right" in item:
                raise BridgeError(index, f"bridge {n} inserts frames, so it has frames, not left or right")
            frames = item.get("frames")
            if type(frames) is not int or not BRIDGE_MIN_FRAMES <= frames <= BRIDGE_MAX_FRAMES:
                raise BridgeError(
                    index,
                    f"bridge {n} frames must be a whole number from {BRIDGE_MIN_FRAMES} to {BRIDGE_MAX_FRAMES}",
                )
            seam_mode = item.get("seam_mode", "auto")
            if seam_mode not in BRIDGE_SEAM_MODES:
                raise BridgeError(index, f"bridge {n} seam_mode must be auto, motion_blur, rack_focus or foreground_pass")
            if "audio_mode" in item and item["audio_mode"] is not None and item["audio_mode"] != "regenerate":
                raise BridgeError(index, f"bridge {n} flf2va audio_mode can only be regenerate")
            camera = _bridge_camera(item.get("camera"), index)
        else:  # mode == "insert"
            if "left" in item or "right" in item:
                raise BridgeError(index, f"bridge {n} inserts frames, so it has frames, not left or right")
            if "seam_mode" in item and item["seam_mode"] is not None:
                raise BridgeError(index, f"bridge {n} insert mode does not support seam_mode; use flf2va or edit")
            if "audio_mode" in item and item["audio_mode"] is not None and item["audio_mode"] != "regenerate":
                raise BridgeError(index, f"bridge {n} insert audio_mode can only be regenerate")
            frames = item.get("frames")
            if type(frames) is not int:
                raise BridgeError(index, f"bridge {n} frames must be 12, 29 or 46")
            if frames not in BRIDGE_FRAMES:
                raise BridgeError(index, f"bridge {n} has {frames} frames; a bridge has 12, 29 or 46")
            camera = _bridge_camera(item.get("camera"), index)
        seed = item.get("seed")
        if seed is None:
            seed = zlib.crc32(f"bridge:{before}".encode("utf-8"))
        elif isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed <= MAX_SEED:
            raise BridgeError(index, f"bridge {n} seed must be a whole number from 0 to {MAX_SEED}")
        prompt = item.get("prompt")
        if prompt is not None and not isinstance(prompt, str):
            raise BridgeError(index, f"bridge {n} prompt must be text")
        taken[before] = index
        if mode == "replace":
            bridges.append({"before": before, "mode": "replace", "left": left, "right": right, "seed": seed,
                            "prompt": prompt or "", **{key: item[key] for key in ("review", "selected") if key in item}})
        elif mode == "edit":
            entry = {
                "before": before, "mode": "edit", "left": left, "right": right, "seed": seed,
                "prompt": prompt or "", "seam_mode": seam_mode, "audio_mode": audio_mode,
            }
            if camera is not None:
                entry["camera"] = camera
            if "bypass" in item or bypass:
                entry["bypass"] = bypass
            bridges.append(entry)
        elif mode == "flf2va":
            entry = {
                "before": before, "mode": "flf2va", "frames": frames, "seed": seed,
                "prompt": prompt or "", "seam_mode": seam_mode,
            }
            if camera is not None:
                entry["camera"] = camera
            if "bypass" in item or bypass:
                entry["bypass"] = bypass
            bridges.append(entry)
        else:
            entry = {"before": before, "frames": frames, "seed": seed, "prompt": prompt or ""}
            if "mode" in item:
                entry["mode"] = "insert"
            if camera is not None:
                entry["camera"] = camera
            if "bypass" in item or bypass:
                entry["bypass"] = bypass
            bridges.append(entry)
    return bridges

