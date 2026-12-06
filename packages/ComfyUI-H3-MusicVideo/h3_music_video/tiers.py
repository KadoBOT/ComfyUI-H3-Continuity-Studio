"""Lazy optional dependency capability checks for ComfyUI-H3-MusicVideo tiers.

Uses `importlib.util.find_spec` so ComfyUI startup never imports heavy ML packages.
"""

from importlib.util import find_spec


TIERS = {
    "tier0_core": {
        "label": "Core Music-Video Studio",
        "optional_modules": (),
    },
    "tier1_stems_bpm": {
        "label": "Audio Stems & BPM Grid",
        "optional_modules": ("demucs", "audio_separator", "librosa"),
    },
    "tier2_pose": {
        "label": "Body & Dance Pose Maps (DWPose)",
        "optional_modules": ("controlnet_aux", "onnxruntime"),
    },
    "tier3_face": {
        "label": "Facial Landmark & Expression Driving",
        "optional_modules": ("mediapipe", "cv2", "insightface"),
    },
}


def has_module(name: str) -> bool:
    try:
        return find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def capabilities() -> dict:
    """Return installed tier status without importing optional ML dependencies."""
    tiers = {}
    for key, spec in TIERS.items():
        mods = {mod: has_module(mod) for mod in spec["optional_modules"]}
        available = True if not mods else any(mods.values())
        tiers[key] = {
            "label": spec["label"],
            "available": available,
            "modules": mods,
        }
    return {
        "package": "ComfyUI-H3-MusicVideo",
        "tiers": tiers,
    }
