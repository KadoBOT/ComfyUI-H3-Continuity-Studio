"""Shared continuity node resolution for disk-cache hashing and run provenance.

Centralizes active model-branch selection, passthrough input filtering, bundled seam LoRA
resolution, and per-clip ``lora_overrides`` normalization so ``disk_cache.GraphHasher`` and
``run_record.generation`` stay in sync and future continuity widget additions cannot silently
drift across caching and provenance.

This module intentionally avoids top-level imports of ``torch``, ``safetensors``, or ComfyUI
packages so it can be imported in lightweight / host-only environments.
"""

from __future__ import annotations

import hashlib
import json
import math
import ntpath
import os
import re
import sys
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import timing, validation, weights_manifest

_INITIAL_WEIGHTS_DIR = weights_manifest.DEFAULT_WEIGHTS_DIR
WEIGHTS_DIR = _INITIAL_WEIGHTS_DIR
SEAM_LORA_FILENAME = weights_manifest.SEAM_LORA_FILENAME
SEAM_ADAPTER_FILENAME = weights_manifest.SEAM_ADAPTER_FILENAME
VAE_CALIBRATOR_FILENAME = weights_manifest.VAE_CALIBRATOR_FILENAME
SCENE_ANCHORS_DIR = "scene_anchors"

# Explicit per-node input classification for schema-drift guardrails.
# Every input declared in `define_schema` for these continuity nodes MUST be listed here.
CONTINUITY_NODE_INPUTS: dict[str, dict[str, str]] = {
    "H3C_ContinuationModel": {
        "model": "model_branch",
        "continuation_model": "model_branch",
        "segment": "segment_selector",
        "stg_scale": "stg",
        "stg_mode": "stg",
        "stg_blocks": "stg",
        "stg_start": "stg",
        "stg_end": "stg",
        "seam_lora_strength": "seam_lora",
        "seam_lora_scoped": "seam_lora",
    },
    "H3C_ClipLoraRouter": {
        "model": "model_branch",
        "continuation_model": "model_branch",
        "segment": "segment_selector",
        "clip": "preserved_input",
        "lora_stack": "preserved_input",
        "seam_lora_strength": "seam_lora",
        "seam_lora_scoped": "seam_lora",
        "stg_scale": "stg",
        "stg_mode": "stg",
        "stg_blocks": "stg",
        "stg_start": "stg",
        "stg_end": "stg",
    },
    "H3C_ContinuityProtection": {
        "model": "passthrough_active",
        "latent": "passthrough_active",
        "enabled": "passthrough_active",
        "segment": "segment_selector",
        "strength": "protection_only",
        "mode": "protection_only",
        "attention_balance": "protection_only",
        "attention_blocks": "protection_only",
        "feature_guard": "protection_only",
        "tail_noise_aug": "protection_only",
        "seam_adapter_strength": "protection_only",
        "on_context_windows": "protection_only",
    },
    "H3C_ContextWindows": {
        "model": "passthrough_active",
        "context_length": "window_setting",
        "context_overlap": "window_setting",
        "fuse_method": "window_setting",
        "freenoise": "window_setting",
        "riflex_extrapolation": "riflex_setting",
        "split_conds_to_windows": "window_setting",
        "segment": "segment_selector",
        "min_frames": "skip_threshold",
    },
    "H3C_SigmasTail": {
        "sigmas": "passthrough_active",
        "tail_steps": "tail_setting",
        "strength": "tail_setting",
        "segment": "segment_selector",
    },
}

DEFAULT_CONTEXT_WINDOW_FRAMES = 124
DEFAULT_CONTEXT_WINDOW_OVERLAP = 39
DEFAULT_RIFLEX_TRAIN_FRAMES = 362
DEFAULT_SIGMAS_TAIL_STEPS = 3
DEFAULT_SIGMAS_TAIL_STRENGTH = 0.5

PROTECTION_PASSTHROUGH_ALLOWLIST: frozenset[str] = frozenset(
    name for name, role in CONTINUITY_NODE_INPUTS["H3C_ContinuityProtection"].items()
    if role == "passthrough_active"
)
PROTECTION_ONLY_INPUTS: frozenset[str] = frozenset(
    name for name, role in CONTINUITY_NODE_INPUTS["H3C_ContinuityProtection"].items()
    if role == "protection_only"
)
PROTECTION_ACTIVE_LINK_INPUTS: frozenset[str] = frozenset({"model", "latent"})
CONTEXT_WINDOWS_ACTIVE_INPUTS: frozenset[str] = frozenset(
    name for name, role in CONTINUITY_NODE_INPUTS["H3C_ContextWindows"].items()
    if role in ("passthrough_active", "window_setting", "riflex_setting")
)
SIGMAS_TAIL_ACTIVE_INPUTS: frozenset[str] = frozenset(
    name for name, role in CONTINUITY_NODE_INPUTS["H3C_SigmasTail"].items()
    if role in ("passthrough_active", "tail_setting")
)
ROUTER_PRESERVED_INPUTS: frozenset[str] = frozenset(
    name for name, role in CONTINUITY_NODE_INPUTS["H3C_ClipLoraRouter"].items()
    if role == "preserved_input"
)
MODEL_BRANCH_NODES: frozenset[str] = frozenset({"H3C_ContinuationModel", "H3C_ClipLoraRouter"})


@dataclass(frozen=True)
class BundledWeightSpec:
    """Declarative descriptor for a bundled continuity weight file."""

    kind: str
    filename_attr: str
    default_filename: str
    strength_input: str
    nodes: tuple[str, ...]
    requires_continues: bool = False
    enabled_input: str | None = None
    scoped_input: str | None = None
    timeline_json_nodes: tuple[str, ...] = ()
    provenance_bucket: str = "bundled_weights"


BUNDLED_WEIGHT_SPECS: dict[str, BundledWeightSpec] = {
    "seam_lora": BundledWeightSpec(
        kind="seam_lora",
        filename_attr="SEAM_LORA_FILENAME",
        default_filename=SEAM_LORA_FILENAME,
        strength_input="seam_lora_strength",
        nodes=("H3C_ContinuationModel", "H3C_ClipLoraRouter"),
        requires_continues=True,
        scoped_input="seam_lora_scoped",
        provenance_bucket="loras",
    ),
    "seam_adapter": BundledWeightSpec(
        kind="seam_adapter",
        filename_attr="SEAM_ADAPTER_FILENAME",
        default_filename=SEAM_ADAPTER_FILENAME,
        strength_input="seam_adapter_strength",
        nodes=("H3C_ContinuityProtection",),
        requires_continues=True,
        enabled_input="enabled",
        provenance_bucket="bundled_weights",
    ),
    "vae_calibrator": BundledWeightSpec(
        kind="vae_calibrator",
        filename_attr="VAE_CALIBRATOR_FILENAME",
        default_filename=VAE_CALIBRATOR_FILENAME,
        strength_input="vae_calibrator_strength",
        nodes=("H3C_ContextAVDecode", "H3C_ExportContinuousLatent", "H3C_Timeline"),
        requires_continues=False,
        timeline_json_nodes=("H3C_Timeline",),
        provenance_bucket="bundled_weights",
    ),
}

BUNDLED_WEIGHT_NODES: dict[str, tuple[str, ...]] = {}
for _bw_kind, _bw_spec in BUNDLED_WEIGHT_SPECS.items():
    for _bw_node in _bw_spec.nodes:
        BUNDLED_WEIGHT_NODES[_bw_node] = BUNDLED_WEIGHT_NODES.get(_bw_node, ()) + (_bw_kind,)


@dataclass(frozen=True)
class NodeWeightSpec:
    """Declarative per-node descriptor for a bundled, selectable, or external learned weight."""

    kind: str
    node_id: str
    strength_input: str
    default_strength: float = 0.0
    enabled_input: str | None = None
    default_enabled: bool = True
    filename_input: str | None = None
    path_input: str | None = None
    scoped_input: str | None = None
    default_scoped: bool = False
    requires_continues: bool = False
    requires_linked_input: str | None = None
    timeline_json: bool = False
    provenance_bucket: str = "bundled_weights"
    vram_stage: str = "lora"
    supports_online_adaptation: bool = False


NODE_WEIGHT_SPECS: dict[str, tuple[NodeWeightSpec, ...]] = {
    "H3C_ContinuationModel": (
        NodeWeightSpec(
            kind="seam_lora",
            node_id="H3C_ContinuationModel",
            strength_input="seam_lora_strength",
            default_strength=0.0,
            scoped_input="seam_lora_scoped",
            default_scoped=False,
            requires_continues=True,
            provenance_bucket="loras",
            vram_stage="lora",
        ),
    ),
    "H3C_ClipLoraRouter": (
        NodeWeightSpec(
            kind="seam_lora",
            node_id="H3C_ClipLoraRouter",
            strength_input="seam_lora_strength",
            default_strength=0.0,
            scoped_input="seam_lora_scoped",
            default_scoped=False,
            requires_continues=True,
            provenance_bucket="loras",
            vram_stage="lora",
        ),
    ),
    "H3C_ContinuityProtection": (
        NodeWeightSpec(
            kind="seam_adapter",
            node_id="H3C_ContinuityProtection",
            strength_input="seam_adapter_strength",
            default_strength=0.0,
            enabled_input="enabled",
            default_enabled=True,
            requires_continues=True,
            provenance_bucket="bundled_weights",
            vram_stage="lora",
        ),
    ),
    "H3C_ContextAVDecode": (
        NodeWeightSpec(
            kind="vae_calibrator",
            node_id="H3C_ContextAVDecode",
            strength_input="vae_calibrator_strength",
            default_strength=0.0,
            provenance_bucket="bundled_weights",
            vram_stage="vae",
        ),
    ),
    "H3C_ExportContinuousLatent": (
        NodeWeightSpec(
            kind="vae_calibrator",
            node_id="H3C_ExportContinuousLatent",
            strength_input="vae_calibrator_strength",
            default_strength=0.0,
            provenance_bucket="bundled_weights",
            vram_stage="vae",
        ),
    ),
    "H3C_Timeline": (
        NodeWeightSpec(
            kind="vae_calibrator",
            node_id="H3C_Timeline",
            strength_input="vae_calibrator_strength",
            default_strength=0.0,
            timeline_json=True,
            provenance_bucket="bundled_weights",
            vram_stage="vae",
        ),
    ),
    "H3C_LearnedContinuity": (
        NodeWeightSpec(
            kind="vae_calibrator",
            node_id="H3C_LearnedContinuity",
            strength_input="calibrator_blend",
            default_strength=1.0,
            enabled_input="enable_vae_calibrator",
            default_enabled=True,
            filename_input="calibrator_weights",
            requires_linked_input="vae",
            provenance_bucket="bundled_weights",
            vram_stage="vae",
        ),
        NodeWeightSpec(
            kind="seam_lora",
            node_id="H3C_LearnedContinuity",
            strength_input="seam_lora_strength",
            default_strength=0.65,
            enabled_input="enable_seam_lora",
            default_enabled=True,
            filename_input="lora_weights",
            scoped_input="seam_scoped",
            default_scoped=True,
            provenance_bucket="loras",
            vram_stage="lora",
        ),
    ),
    "H3C_SeamLatentPolish": (
        NodeWeightSpec(
            kind="seam_adapter",
            node_id="H3C_SeamLatentPolish",
            strength_input="seam_adapter_strength",
            default_strength=0.60,
            enabled_input="enable_seam_adapter",
            default_enabled=True,
            filename_input="adapter_weights",
            provenance_bucket="bundled_weights",
            vram_stage="lora",
        ),
    ),
    "H3C_SceneMemoryLoRA": (
        NodeWeightSpec(
            kind="scene_lora",
            node_id="H3C_SceneMemoryLoRA",
            strength_input="strength",
            default_strength=0.85,
            enabled_input="enabled",
            default_enabled=True,
            path_input="lora_path",
            provenance_bucket="loras",
            vram_stage="lora",
            supports_online_adaptation=True,
        ),
    ),
}


@dataclass(frozen=True)
class ActiveBundledWeight:
    """Resolved active bundled, selectable, or external learned weight configuration."""

    kind: str
    name: str
    path: Path | None
    strength: float | None  # None when strength is a linked node output rather than a literal
    scoped: bool | None = None
    strength_is_link: bool = False
    scoped_is_link: bool = False
    enabled_is_link: bool = False
    path_is_link: bool = False
    invalid_input: str | None = None
    is_external: bool = False
    online_adaptation: bool = False
    provenance_bucket: str = "bundled_weights"
    vram_stage: str = "lora"

    def run_record_entry(self) -> dict[str, Any] | None:
        if (
            self.online_adaptation
            or self.invalid_input is not None
            or self.enabled_is_link
            or self.strength_is_link
            or self.path_is_link
            or self.strength is None
            or self.strength <= 0.0
            or not self.name
        ):
            return None
        if self.kind == "seam_lora":
            return {
                "name": self.name,
                "strength": self.strength,
                "scoped": bool(self.scoped),
            }
        if self.kind == "scene_lora":
            return {
                "name": self.name,
                "strength": self.strength,
            }
        return {
            "kind": self.kind,
            "name": self.name,
            "strength": self.strength,
        }


@dataclass(frozen=True)
class ActiveSeamLora:
    """Resolved bundled seam continuity LoRA configuration on an active continuing clip."""

    name: str
    path: Path
    strength: float | None  # None when strength is a linked node output rather than a literal
    scoped: bool | None  # None when scoped is a linked node output rather than a literal
    strength_is_link: bool = False
    scoped_is_link: bool = False

    def run_record_entry(self) -> dict[str, Any] | None:
        if self.strength_is_link or self.strength is None or self.strength <= 0.0:
            return None
        return {
            "name": self.name,
            "strength": self.strength,
            "scoped": bool(self.scoped),
        }


@dataclass(frozen=True)
class NormalizedLoraOverride:
    """Normalized active per-clip LoRA override entry."""

    name: str
    strength_model: float | None
    strength_clip: float

    def hash_tuple(self) -> tuple[str, float | None, float]:
        return (self.name, self.strength_model, self.strength_clip)

    def run_record_entry(
        self,
        *,
        include_model: bool = True,
        include_clip: bool = True,
    ) -> dict[str, Any] | None:
        has_model = include_model and self.strength_model is not None and self.strength_model != 0.0
        has_clip = include_clip and self.strength_clip != 0.0
        if not has_model and not has_clip:
            return None
        entry: dict[str, Any] = {"name": self.name}
        if has_model:
            entry["strength"] = self.strength_model
        if has_clip:
            entry["strength_clip"] = self.strength_clip
        return entry


@dataclass(frozen=True)
class ResolvedContinuityNode:
    """Normalized node inputs and sidecar LoRA/weight metadata for hashing."""

    inputs: dict[str, Any]
    active_model_input: str | None = None
    seam_lora: ActiveSeamLora | None = None
    lora_overrides: tuple[NormalizedLoraOverride, ...] = ()
    clip_linked: bool = False
    clip_lora_overrides: tuple[NormalizedLoraOverride, ...] = ()
    bundled_weights: tuple[ActiveBundledWeight, ...] = ()


def file_stat_key(path: str | os.PathLike[str]) -> tuple[str, int | None, int | None, int | None, int | None]:
    """Build a 5-tuple cache key from resolved path and stat metadata, falling back on OSError.

    Includes ``st_ctime_ns`` and ``st_ino`` alongside ``st_mtime_ns`` and ``st_size`` so
    atomic same-size replacements that preserve mtime still invalidate in-memory weight caches.
    """
    return weights_manifest.file_stat_key(path)


_WEIGHT_FINGERPRINT_BYTES = 65536
_WEIGHT_FINGERPRINT_MAX = 2048
_WEIGHT_FINGERPRINT_LOCK = threading.Lock()
_WEIGHT_FINGERPRINT_CACHE: OrderedDict[tuple[str, int, int, int, int], str] = OrderedDict()


def weight_fingerprint_for_path(path: str | os.PathLike[str] | None) -> str | None:
    """Short fingerprint of a weight file at ``path`` on disk (stat + header/tail SHA-256), or None if missing/unreadable."""
    if path is None:
        return None
    try:
        path_str = os.fspath(path)
    except TypeError:
        return None
    if not path_str or not os.path.isfile(path_str):
        return None
    try:
        st = os.stat(path_str)
    except OSError:
        return None
    key = (os.path.normcase(os.path.abspath(path_str)), st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino)
    with _WEIGHT_FINGERPRINT_LOCK:
        cached = _WEIGHT_FINGERPRINT_CACHE.get(key)
        if cached is not None:
            _WEIGHT_FINGERPRINT_CACHE.move_to_end(key)
            return cached
    h = hashlib.sha256(f"{st.st_size}:{st.st_mtime_ns}\0".encode())
    try:
        with open(path_str, "rb") as handle:
            h.update(handle.read(_WEIGHT_FINGERPRINT_BYTES))
            if st.st_size > _WEIGHT_FINGERPRINT_BYTES:
                tail_offset = max(_WEIGHT_FINGERPRINT_BYTES, st.st_size - _WEIGHT_FINGERPRINT_BYTES)
                handle.seek(tail_offset)
                h.update(handle.read(_WEIGHT_FINGERPRINT_BYTES))
    except OSError:
        return None
    digest = h.hexdigest()[:16]
    with _WEIGHT_FINGERPRINT_LOCK:
        _WEIGHT_FINGERPRINT_CACHE[key] = digest
        _WEIGHT_FINGERPRINT_CACHE.move_to_end(key)
        if len(_WEIGHT_FINGERPRINT_CACHE) > _WEIGHT_FINGERPRINT_MAX:
            _WEIGHT_FINGERPRINT_CACHE.popitem(last=False)
    return digest


def node_weights_fingerprint(class_type: str, inputs: dict[str, Any]):
    """Compute a deterministic cache fingerprint for a node registered in ``NODE_WEIGHT_SPECS``."""
    def _compute():
        specs = NODE_WEIGHT_SPECS.get(class_type, ())
        if not specs:
            return (class_type, "none")
        stamps = []
        for spec in specs:
            bw = resolve_node_weight(
                spec,
                inputs,
                continues=True,
                include_invalid=True,
                treat_none_as_link=True,
            )
            if bw is None:
                stamps.append((spec.kind, "off"))
                continue
            if bw.invalid_input is not None or bw.path_is_link:
                return float("nan")
            if bw.online_adaptation:
                stamps.append((spec.kind, "online"))
                continue
            fp = weight_fingerprint_for_path(bw.path)
            stamps.append((spec.kind, bw.name, fp))
        if len(stamps) == 1:
            return stamps[0]
        return tuple(stamps)

    return validation.safe_fingerprint(_compute)


def preflight_active_weight_kinds(
    class_type: str,
    inputs: dict[str, Any],
) -> frozenset[str]:
    """Return active ``NodeWeightSpec.kind`` values for preflight ``validate_inputs`` gating.

    Reads ``NODE_WEIGHT_SPECS`` using ``continues=True``, ``include_invalid=True``, and
    ``treat_none_as_link=True`` so disabled (``False``) or zero-strength (``<= 0.0``)
    branches skip weight resolution while active branches and linked ``None`` inputs
    remain active. Path/filename inputs are treated as linked here so preflight callers
    avoid redundant filesystem checks and keep their own ``require_exists=True`` /
    explicit-path confinement validators.
    """
    specs = NODE_WEIGHT_SPECS.get(class_type, ())
    if not specs:
        return frozenset()
    active: list[str] = []
    for spec in specs:
        spec_inputs = dict(inputs)
        if spec.path_input is not None:
            spec_inputs[spec.path_input] = None
        if spec.filename_input is not None:
            spec_inputs[spec.filename_input] = None
        bw = resolve_node_weight(
            spec,
            spec_inputs,
            continues=True,
            include_invalid=True,
            treat_none_as_link=True,
        )
        if bw is not None and bw.invalid_input is None:
            active.append(spec.kind)
    return frozenset(active)


def is_link(value: Any) -> bool:
    """Return True if `value` is a ComfyUI prompt link `[node_id, slot]`."""
    return (
        isinstance(value, (list, tuple))
        and len(value) == 2
        and isinstance(value[0], (str, int))
        and not isinstance(value[0], bool)
        and isinstance(value[1], int)
        and not isinstance(value[1], bool)
    )


def _finite_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        fval = float(value)
        return fval if math.isfinite(fval) else None
    if isinstance(value, str):
        try:
            fval = float(value.strip())
        except ValueError:
            return None
        return fval if math.isfinite(fval) else None
    return None


def _active_weights_dir() -> Path:
    """Return the active weights directory, respecting live module-level monkeypatches."""
    default_dir = weights_manifest.DEFAULT_WEIGHTS_DIR
    lc = sys.modules.get("h3_continuity.learned_continuity")
    if lc is not None and hasattr(lc, "WEIGHTS_DIR"):
        lc_dir = Path(lc.WEIGHTS_DIR)
        if lc_dir != _INITIAL_WEIGHTS_DIR:
            return lc_dir
    if Path(WEIGHTS_DIR) != _INITIAL_WEIGHTS_DIR:
        return Path(WEIGHTS_DIR)
    return Path(default_dir)


def _resolve_bundled_weight_location(kind: str) -> tuple[str, Path]:
    """Resolve ``(filename, path)`` for bundled weight ``kind`` via ``weights_manifest``, preserving live monkeypatches."""
    spec = BUNDLED_WEIGHT_SPECS[kind]
    default_filename = spec.default_filename

    lc = sys.modules.get("h3_continuity.learned_continuity")
    weights_dir = _active_weights_dir()

    patched_filename: str | None = None
    if lc is not None and hasattr(lc, spec.filename_attr):
        lc_name = str(getattr(lc, spec.filename_attr))
        if lc_name != default_filename:
            patched_filename = lc_name
    if patched_filename is None:
        self_mod = sys.modules.get(__name__)
        if self_mod is not None and hasattr(self_mod, spec.filename_attr):
            cr_name = str(getattr(self_mod, spec.filename_attr))
            if cr_name != default_filename:
                patched_filename = cr_name

    if patched_filename is not None:
        return patched_filename, weights_dir / patched_filename

    filename, path, _ = weights_manifest.resolve_bundled_weight(
        kind,
        weights_dir=weights_dir,
        fallback_filename=default_filename,
    )
    return filename, path


_BUILTIN_KINDS_BY_FILENAME: dict[str, str] = {
    VAE_CALIBRATOR_FILENAME: "vae_calibrator",
    SEAM_LORA_FILENAME: "dit_lora",
    SEAM_ADAPTER_FILENAME: "seam_adapter",
}
_COMFY_WEIGHT_FOLDER_NAMES: tuple[str, ...] = (
    "loras",
    "vae",
    "checkpoints",
    "diffusion_models",
    "unet",
    "vae_approx",
)


def _normalize_weight_kind(kind: str | None) -> str | None:
    if not isinstance(kind, str) or not kind.strip():
        return None
    cleaned = kind.strip()
    return weights_manifest._KIND_ALIASES.get(cleaned, cleaned)


def _manifest_artifact_kinds(*, weights_dir: Path | None = None) -> dict[str, str]:
    """Return ``{filename: normalized_kind}`` from ``manifest.json``, falling back to built-in defaults."""
    kinds = dict(_BUILTIN_KINDS_BY_FILENAME)
    active_dir = Path(weights_dir) if weights_dir is not None else _active_weights_dir()
    lc = sys.modules.get("h3_continuity.learned_continuity")
    try:
        if (
            lc is not None
            and callable(getattr(lc, "load_weights_manifest", None))
            and hasattr(lc, "WEIGHTS_DIR")
            and Path(lc.WEIGHTS_DIR) == active_dir
        ):
            manifest = lc.load_weights_manifest()
        else:
            manifest = weights_manifest.load_weights_manifest(
                path=active_dir / weights_manifest.MANIFEST_FILENAME
            )
    except (OSError, ValueError, TypeError):
        return kinds
    artifacts = manifest.get("artifacts") if isinstance(manifest, dict) else None
    if not isinstance(artifacts, dict):
        return kinds
    for key, entry in artifacts.items():
        if not isinstance(entry, dict):
            continue
        norm_kind = _normalize_weight_kind(entry.get("kind"))
        if not norm_kind:
            continue
        if isinstance(key, str) and key.strip():
            kinds[key.strip()] = norm_kind
        fname = entry.get("filename")
        if isinstance(fname, str) and fname.strip():
            kinds[fname.strip()] = norm_kind
    return kinds


def _allowed_weight_roots(*, weights_dir: Path | None = None) -> list[Path]:
    """Return allowed canonical root directories for node-selected continuity weights."""
    active_dir = Path(weights_dir) if weights_dir is not None else _active_weights_dir()
    raw_roots: list[Path] = [active_dir]
    try:
        import folder_paths  # type: ignore[import-not-found]
    except ImportError:
        folder_paths = None

    if folder_paths is not None:
        get_folder_paths = getattr(folder_paths, "get_folder_paths", None)
        folder_map = getattr(folder_paths, "folder_names_and_paths", None)
        if isinstance(folder_map, dict):
            for name in _COMFY_WEIGHT_FOLDER_NAMES:
                spec = folder_map.get(name)
                if isinstance(spec, (tuple, list)) and spec and isinstance(spec[0], (list, tuple)):
                    for dir_entry in spec[0]:
                        if isinstance(dir_entry, (str, os.PathLike)) and str(dir_entry).strip():
                            raw_roots.append(Path(dir_entry))
        if callable(get_folder_paths):
            for name in _COMFY_WEIGHT_FOLDER_NAMES:
                try:
                    dirs = get_folder_paths(name)
                except Exception:
                    continue
                if isinstance(dirs, (list, tuple)):
                    for dir_entry in dirs:
                        if isinstance(dir_entry, (str, os.PathLike)) and str(dir_entry).strip():
                            raw_roots.append(Path(dir_entry))
        models_dir = getattr(folder_paths, "models_dir", None)
        if isinstance(models_dir, (str, os.PathLike)) and str(models_dir).strip():
            raw_roots.append(Path(models_dir))

    deduped: list[Path] = []
    seen: set[str] = set()
    for root in raw_roots:
        try:
            canon = os.path.normcase(os.path.realpath(root))
        except OSError:
            continue
        if canon not in seen:
            seen.add(canon)
            deduped.append(root)
    return deduped


def confine_selectable_weight_path(
    selected: str | os.PathLike[str],
    *,
    expected_kind: str | None = None,
    require_exists: bool = False,
    weights_dir: Path | None = None,
) -> Path:
    """Resolve and confine a selectable continuity weight to a canonical ``.safetensors`` file inside allowed roots.

    Enforces null-byte, traversal, plain-filename, Windows drive/device/UNC, ``.safetensors`` extension,
    allowed-root containment, symlink/NTFS-junction, and manifest kind checks before any file open or stat.
    """
    raw_str = os.fspath(selected) if isinstance(selected, os.PathLike) else selected
    if not isinstance(raw_str, str):
        raise ValueError(f"H3 continuity weight selection must be a string, got {type(selected).__name__}.")
    if "\x00" in raw_str:
        raise ValueError("H3 continuity weight path must not contain null bytes.")
    raw = raw_str.strip()
    if not raw:
        raise ValueError("H3 continuity weight selection must not be empty.")
    if _has_win32_device_prefix(raw):
        raise ValueError(f"H3 continuity weight path must not use a Windows device path prefix: {raw!r}")

    cand = Path(raw)
    if ".." in cand.parts or ".." in re.split(r"[/\\]+", raw):
        raise ValueError(f"H3 continuity weight path must not contain '..' segments: {raw!r}")

    active_dir = Path(weights_dir) if weights_dir is not None else _active_weights_dir()
    allowed_roots = _allowed_weight_roots(weights_dir=active_dir)

    if cand.is_absolute():
        drive = ntpath.splitdrive(raw)[0]
        if _is_unc_share(raw) or _is_unc_share(drive):
            if not _is_unc_share(drive):
                raise ValueError(f"H3 continuity weight path escapes allowed weight directories: {raw!r}")
            cand_share = _normalize_unc_share(drive)
            allowed_shares = {
                _normalize_unc_share(root_drive)
                for root in allowed_roots
                for root_drive in (ntpath.splitdrive(os.fspath(root))[0],)
                if _is_unc_share(root_drive)
            }
            if cand_share not in allowed_shares:
                raise ValueError(f"H3 continuity weight path escapes allowed weight directories: {raw!r}")
        target = cand
    else:
        has_win_drive = bool(cand.drive) or (len(raw) >= 2 and raw[1] == ":" and raw[0].isalpha())
        if len(cand.parts) != 1 or "/" in raw or "\\" in raw or has_win_drive:
            raise ValueError(f"Relative H3 continuity weight selection must be a plain filename: {raw!r}")
        target = active_dir / cand.parts[0]

    if target.suffix.lower() != ".safetensors":
        raise ValueError(f"H3 continuity weight file must have a .safetensors extension: {raw!r}")

    canon_target = os.path.normcase(os.path.realpath(target))
    matched_root: Path | None = None
    for root in allowed_roots:
        canon_root = os.path.normcase(os.path.realpath(root))
        try:
            contained = os.path.commonpath([canon_root, canon_target]) == canon_root
        except ValueError:
            contained = False
        if contained and canon_target != canon_root:
            matched_root = root
            break
    if matched_root is None:
        raise ValueError(f"H3 continuity weight path escapes allowed weight directories: {target}")

    # Reject symlinks or NTFS junctions on intermediate components and leaf below the matched root.
    abs_target = Path(os.path.abspath(target))
    base_root: Path | None = None
    rel_parts: tuple[str, ...] = ()
    for candidate_root in (Path(os.path.abspath(matched_root)), Path(os.path.realpath(matched_root))):
        try:
            rel_parts = abs_target.relative_to(candidate_root).parts
            base_root = candidate_root
            break
        except ValueError:
            continue
    if base_root is None:
        raise ValueError(f"H3 continuity weight path escapes allowed weight directories: {target}")
    cur = base_root
    for part in rel_parts:
        cur = cur / part
        if weights_manifest._is_link_or_junction(cur):
            raise ValueError(f"H3 continuity weight file must not be a symlink or junction: {cur}")
    if weights_manifest._is_link_or_junction(target):
        raise ValueError(f"H3 continuity weight file must not be a symlink or junction: {target}")

    resolved = Path(os.path.realpath(target))
    if resolved.suffix.lower() != ".safetensors":
        raise ValueError(f"H3 continuity weight file must have a .safetensors extension: {resolved}")

    norm_expected = _normalize_weight_kind(expected_kind)
    if norm_expected is not None:
        declared_kind = _manifest_artifact_kinds(weights_dir=active_dir).get(resolved.name)
        if declared_kind is not None and declared_kind != norm_expected:
            raise ValueError(
                f"Weight file {resolved.name!r} has manifest kind {declared_kind!r}, expected {norm_expected!r}."
            )

    if require_exists and not resolved.is_file():
        raise FileNotFoundError(f"Trained H3 continuity weights not found: {resolved}")

    return resolved


def resolve_selectable_weight_location(kind: str, selected: str | os.PathLike[str] | None) -> tuple[str, Path | None]:
    """Resolve a selectable bundled/custom weight filename (e.g. ``calibrator_weights``, ``lora_weights``, ``adapter_weights``).

    Empty or ``None`` selections fall back to the default bundled weight for ``kind``.
    All selections (including the default bundled weight) are confined via :func:`confine_selectable_weight_path`
    (with ``require_exists=False``), raising ``ValueError`` on any confinement, extension, symlink/junction, or
    manifest-kind violation.
    """
    default_name = bundled_weight_filename(kind)
    if selected is None:
        resolved = confine_selectable_weight_path(
            default_name,
            expected_kind=kind,
            require_exists=False,
        )
        return resolved.name, resolved
    raw_str = os.fspath(selected) if isinstance(selected, os.PathLike) else selected
    if not isinstance(raw_str, str):
        raise ValueError(f"H3 continuity weight selection must be a string, got {type(selected).__name__}.")
    if "\x00" in raw_str:
        raise ValueError("H3 continuity weight path must not contain null bytes.")
    raw = raw_str.strip()
    spec = BUNDLED_WEIGHT_SPECS.get(kind)
    if not raw or raw == default_name or (spec is not None and raw == spec.default_filename):
        resolved = confine_selectable_weight_path(
            default_name,
            expected_kind=kind,
            require_exists=False,
        )
        return resolved.name, resolved
    resolved = confine_selectable_weight_path(
        raw,
        expected_kind=kind,
        require_exists=False,
    )
    return resolved.name, resolved


def _is_within_root(real_root: str, real_candidate: str) -> bool:
    """Return True iff canonical ``real_candidate`` is strictly inside canonical ``real_root``."""
    norm_root = os.path.normcase(real_root)
    norm_candidate = os.path.normcase(real_candidate)
    try:
        return (
            os.path.commonpath([norm_root, norm_candidate]) == norm_root
            and norm_candidate != norm_root
        )
    except ValueError:
        return False


def _is_within_scene_anchors(
    real_seq_root: str,
    real_candidate: str,
    *,
    anchors_dir: str = SCENE_ANCHORS_DIR,
) -> bool:
    """Return True iff canonical ``real_candidate`` sits inside ``<seq_root>/<seq>/scene_anchors/``."""
    if not _is_within_root(real_seq_root, real_candidate):
        return False
    try:
        rel = os.path.relpath(os.path.normcase(real_candidate), os.path.normcase(real_seq_root))
    except ValueError:
        return False
    parts = Path(rel).parts
    return len(parts) >= 3 and os.path.normcase(parts[1]) == os.path.normcase(anchors_dir)


_WIN32_DEVICE_PREFIX_RE = re.compile(r"^[/\\]{2}[.?](?:[/\\]|$)")


def _has_win32_device_prefix(path: str) -> bool:
    """Return True for Win32 device / extended-length path prefixes (``\\\\.\\``, ``\\\\?\\``, ``//./``, ``//?/``)."""
    return bool(_WIN32_DEVICE_PREFIX_RE.match(path))


def _is_unc_share(drive: str) -> bool:
    """Return True if ``ntpath.splitdrive(...)[0]`` represents a UNC share prefix."""
    return len(drive) >= 2 and drive[0] in ("\\", "/") and drive[1] in ("\\", "/")


def _normalize_unc_share(drive: str) -> str:
    return os.path.normcase(ntpath.normcase(drive))


def _is_filesystem_root(path: str) -> bool:
    return os.path.dirname(path) == path


def _allowed_lora_roots(folder_paths_mod) -> tuple[str, ...]:
    """Collect canonical ComfyUI ``loras`` root directories when ``folder_paths.get_folder_paths`` is available."""
    roots: list[str] = []
    seen: set[str] = set()
    get_folder_paths = getattr(folder_paths_mod, "get_folder_paths", None) if folder_paths_mod is not None else None
    if callable(get_folder_paths):
        try:
            raw_roots = get_folder_paths("loras") or ()
        except Exception:
            raw_roots = ()
        for raw_root in raw_roots:
            if isinstance(raw_root, str) and raw_root.strip() and "\x00" not in raw_root:
                real_root = os.path.realpath(raw_root)
                norm = os.path.normcase(real_root)
                if norm not in seen:
                    seen.add(norm)
                    roots.append(real_root)
    return tuple(roots)


def _allowed_sequence_roots(folder_paths_mod) -> tuple[str, ...]:
    """Collect canonical ComfyUI sequence storage roots (``h3_sequences``) for ``scene_anchors`` reuse.

    Inspects already-loaded ``h3_continuity.nodes`` / ``h3_continuity.store`` via ``sys.modules``
    to preserve ``continuity_resolution.py``'s host-only import invariant.
    """
    candidates: list[str] = []
    _nodes = sys.modules.get("h3_continuity.nodes")
    if _nodes is not None:
        seq_root_fn = getattr(_nodes, "sequences_root", None)
        if callable(seq_root_fn):
            try:
                val = seq_root_fn()
                if isinstance(val, str) and val.strip() and "\x00" not in val:
                    candidates.append(val)
            except Exception:
                pass
    _store = sys.modules.get("h3_continuity.store")
    if _store is not None:
        store_root_fn = getattr(_store, "root", None)
        if callable(store_root_fn):
            try:
                val = store_root_fn()
                if isinstance(val, str) and val.strip() and "\x00" not in val:
                    candidates.append(val)
            except Exception:
                pass
    get_out_dir = getattr(folder_paths_mod, "get_output_directory", None) if folder_paths_mod is not None else None
    if callable(get_out_dir):
        try:
            out_dir = get_out_dir()
            if isinstance(out_dir, str) and out_dir.strip() and "\x00" not in out_dir:
                candidates.append(os.path.join(out_dir, "h3_sequences"))
        except Exception:
            pass
    roots: list[str] = []
    seen: set[str] = set()
    for raw_root in candidates:
        real_root = os.path.realpath(raw_root)
        norm = os.path.normcase(real_root)
        if norm not in seen:
            seen.add(norm)
            roots.append(real_root)
    return tuple(roots)


def _is_safetensors_path(path: str) -> bool:
    return os.path.splitext(path)[1].lower() == ".safetensors"


def confine_explicit_lora_path(
    raw_path: str,
    *,
    who: str = "H3 Scene Memory LoRA",
    anchors_dir: str = SCENE_ANCHORS_DIR,
) -> str:
    """Resolve and confine an explicit ``lora_path`` to a canonical ``.safetensors`` file inside allowed ComfyUI dirs."""
    if not isinstance(raw_path, str):
        raise ValueError(f"{who}: lora_path must be a string.")
    if "\x00" in raw_path:
        raise ValueError(f"{who}: lora_path must not contain null bytes.")
    resolved = raw_path.strip()
    if not resolved:
        raise ValueError(f"{who}: lora_path must not be empty.")
    if _has_win32_device_prefix(resolved):
        raise ValueError(f"{who}: lora_path must not use a Windows device path prefix.")
    if not _is_safetensors_path(resolved):
        raise ValueError(f"{who}: lora_path must point to a .safetensors file.")

    folder_paths_mod = None
    try:
        import folder_paths as _folder_paths  # type: ignore[import-not-found]

        folder_paths_mod = _folder_paths
    except Exception:
        folder_paths_mod = None

    has_get_folder_paths = (
        callable(getattr(folder_paths_mod, "get_folder_paths", None))
        if folder_paths_mod is not None
        else False
    )
    lora_roots = _allowed_lora_roots(folder_paths_mod)
    seq_roots = _allowed_sequence_roots(folder_paths_mod)

    drive = ntpath.splitdrive(resolved)[0]
    is_absolute = (
        os.path.isabs(resolved)
        or ntpath.isabs(resolved)
        or bool(drive)
        or resolved.startswith(("/", "\\"))
    )

    if is_absolute:
        all_roots = (*lora_roots, *seq_roots)
        if not all_roots:
            raise ValueError(
                f"{who}: lora_path must be inside ComfyUI's loras folder or a sequence scene_anchors directory."
            )
        if _is_unc_share(resolved) or _is_unc_share(drive):
            if not _is_unc_share(drive):
                raise ValueError(
                    f"{who}: lora_path must be inside ComfyUI's loras folder or a sequence scene_anchors directory."
                )
            cand_share = _normalize_unc_share(drive)
            allowed_shares = {
                _normalize_unc_share(root_drive)
                for root in all_roots
                for root_drive in (ntpath.splitdrive(root)[0],)
                if _is_unc_share(root_drive)
            }
            if cand_share not in allowed_shares:
                raise ValueError(
                    f"{who}: lora_path must be inside ComfyUI's loras folder or a sequence scene_anchors directory."
                )
        real_candidate = os.path.realpath(resolved)
        if not _is_safetensors_path(real_candidate):
            raise ValueError(f"{who}: lora_path must resolve to a .safetensors file.")
        if any(_is_within_root(root, real_candidate) for root in lora_roots):
            return real_candidate
        if any(_is_within_scene_anchors(root, real_candidate, anchors_dir=anchors_dir) for root in seq_roots):
            return real_candidate
        raise ValueError(
            f"{who}: lora_path must be inside ComfyUI's loras folder or a sequence scene_anchors directory."
        )

    rel_parts = [part for part in re.split(r"[/\\]+", resolved) if part and part != "."]
    has_parent_traversal = any(part == ".." for part in rel_parts)
    if not rel_parts or has_parent_traversal:
        raise ValueError(
            f"{who}: lora_path must not contain parent directory traversal ('..')."
        )

    get_full_path = getattr(folder_paths_mod, "get_full_path", None) if folder_paths_mod is not None else None
    if callable(get_full_path):
        try:
            cand = get_full_path("loras", resolved)
        except Exception:
            cand = None
        if isinstance(cand, str) and cand and "\x00" not in cand:
            if _has_win32_device_prefix(cand):
                raise ValueError(f"{who}: lora_path must not resolve to a Windows device path.")
            cand_drive = ntpath.splitdrive(cand)[0]
            if has_get_folder_paths:
                if not lora_roots:
                    raise ValueError(
                        f"{who}: lora_path must stay within ComfyUI's loras folder (no loras directories configured)."
                    )
                if _is_unc_share(cand) or _is_unc_share(cand_drive):
                    if not _is_unc_share(cand_drive):
                        raise ValueError(
                            f"{who}: lora_path must stay within ComfyUI's loras folder (symlinks outside are not allowed)."
                        )
                    allowed_lora_shares = {
                        _normalize_unc_share(root_drive)
                        for root in lora_roots
                        for root_drive in (ntpath.splitdrive(root)[0],)
                        if _is_unc_share(root_drive)
                    }
                    if _normalize_unc_share(cand_drive) not in allowed_lora_shares:
                        raise ValueError(
                            f"{who}: lora_path must stay within ComfyUI's loras folder (symlinks outside are not allowed)."
                        )
                real_candidate = os.path.realpath(cand)
                if not _is_safetensors_path(real_candidate):
                    raise ValueError(f"{who}: lora_path must resolve to a .safetensors file.")
                if any(_is_within_root(root, real_candidate) for root in lora_roots):
                    return real_candidate
                raise ValueError(
                    f"{who}: lora_path must stay within ComfyUI's loras folder (symlinks outside are not allowed)."
                )
            # Minimal test stubs may expose get_full_path without get_folder_paths:
            # derive the implied base directory by verifying and stripping the clean relative suffix.
            implied_root = os.path.abspath(cand)
            for expected_part in reversed(rel_parts):
                parent, tail = os.path.split(implied_root)
                if parent == implied_root or os.path.normcase(tail) != os.path.normcase(expected_part):
                    raise ValueError(
                        f"{who}: lora_path resolved outside the expected loras directory."
                    )
                implied_root = parent
            if _is_filesystem_root(implied_root):
                raise ValueError(
                    f"{who}: lora_path must stay within ComfyUI's loras folder."
                )
            real_candidate = os.path.realpath(cand)
            if not _is_safetensors_path(real_candidate):
                raise ValueError(f"{who}: lora_path must resolve to a .safetensors file.")
            real_implied_root = os.path.realpath(implied_root)
            if _is_filesystem_root(real_implied_root):
                raise ValueError(
                    f"{who}: lora_path must stay within ComfyUI's loras folder."
                )
            if _is_within_root(real_implied_root, real_candidate):
                return real_candidate
            raise ValueError(
                f"{who}: lora_path must stay within ComfyUI's loras folder (symlinks outside are not allowed)."
            )

    contained_candidates: list[str] = []
    for root in lora_roots:
        real_candidate = os.path.realpath(os.path.join(root, *rel_parts))
        if _is_safetensors_path(real_candidate) and _is_within_root(root, real_candidate):
            if os.path.isfile(real_candidate):
                return real_candidate
            contained_candidates.append(real_candidate)
    for root in seq_roots:
        real_candidate = os.path.realpath(os.path.join(root, *rel_parts))
        if _is_safetensors_path(real_candidate) and _is_within_scene_anchors(
            root, real_candidate, anchors_dir=anchors_dir
        ):
            if os.path.isfile(real_candidate):
                return real_candidate
            contained_candidates.append(real_candidate)
    if contained_candidates:
        return contained_candidates[0]

    raise ValueError(
        f"{who}: lora_path must be inside ComfyUI's loras folder or a sequence scene_anchors directory."
    )


def _validate_relative_explicit_lora_syntax(
    raw_path: Any,
    *,
    who: str = "H3 Scene Memory LoRA",
) -> str:
    """Syntactically confine a relative explicit ``lora_path`` when no ComfyUI runtime roots exist."""
    if not isinstance(raw_path, str):
        raise ValueError(f"{who}: lora_path must be a string.")
    if "\x00" in raw_path:
        raise ValueError(f"{who}: lora_path must not contain null bytes.")
    resolved = raw_path.strip()
    if not resolved:
        raise ValueError(f"{who}: lora_path must not be empty.")
    if _has_win32_device_prefix(resolved):
        raise ValueError(f"{who}: lora_path must not use a Windows device path prefix.")
    if not _is_safetensors_path(resolved):
        raise ValueError(f"{who}: lora_path must point to a .safetensors file.")
    drive = ntpath.splitdrive(resolved)[0]
    is_absolute = (
        os.path.isabs(resolved)
        or ntpath.isabs(resolved)
        or bool(drive)
        or resolved.startswith(("/", "\\"))
    )
    if is_absolute:
        raise ValueError(
            f"{who}: lora_path must be inside ComfyUI's loras folder or a sequence scene_anchors directory."
        )
    rel_parts = [part for part in re.split(r"[/\\]+", resolved) if part and part != "."]
    if not rel_parts or any(part == ".." for part in rel_parts):
        raise ValueError(
            f"{who}: lora_path must not contain parent directory traversal ('..')."
        )
    return resolved


def resolve_explicit_lora_path(
    raw_path: str | os.PathLike[str] | None,
    *,
    allow_host_only_relative: bool = False,
) -> tuple[str, Path | None]:
    """Resolve and confine an external ``lora_path`` to allowed ComfyUI directories.

    Returns ``("", None)`` when ``raw_path`` is ``None`` or blank whitespace.
    Raises ``ValueError`` for invalid, non-``.safetensors``, traversal, UNC/device,
    or out-of-bounds paths before performing any filesystem or network access.
    When ``allow_host_only_relative=True`` and ComfyUI's ``folder_paths`` is unavailable
    with no configured ``loras`` roots, syntactically valid relative ``.safetensors``
    paths return ``(cleaned_path, None)`` while still failing closed on invalid inputs.
    """
    if raw_path is None:
        return "", None
    raw_str = os.fspath(raw_path) if isinstance(raw_path, os.PathLike) else raw_path
    if isinstance(raw_str, str) and "\x00" not in raw_str and not raw_str.strip():
        return "", None
    try:
        confined = confine_explicit_lora_path(raw_str)
    except ValueError:
        if not allow_host_only_relative:
            raise
        folder_paths_mod = None
        try:
            import folder_paths as _folder_paths  # type: ignore[import-not-found]

            folder_paths_mod = _folder_paths
        except Exception:
            folder_paths_mod = None
        if folder_paths_mod is not None or _allowed_lora_roots(folder_paths_mod):
            raise
        cleaned = _validate_relative_explicit_lora_syntax(raw_str)
        return cleaned, None
    cleaned = raw_str.strip()
    drive = ntpath.splitdrive(cleaned)[0]
    is_absolute = (
        os.path.isabs(cleaned)
        or ntpath.isabs(cleaned)
        or bool(drive)
        or cleaned.startswith(("/", "\\"))
    )
    p = Path(confined)
    name = (p.name or cleaned) if is_absolute else cleaned
    return name, p


def seam_lora_filename() -> str:
    return _resolve_bundled_weight_location("seam_lora")[0]


def seam_lora_path() -> Path:
    return _resolve_bundled_weight_location("seam_lora")[1]


def seam_adapter_filename() -> str:
    return _resolve_bundled_weight_location("seam_adapter")[0]


def seam_adapter_path() -> Path:
    return _resolve_bundled_weight_location("seam_adapter")[1]


def vae_calibrator_filename() -> str:
    return _resolve_bundled_weight_location("vae_calibrator")[0]


def vae_calibrator_path() -> Path:
    return _resolve_bundled_weight_location("vae_calibrator")[1]


def bundled_weight_filename(kind: str) -> str:
    """Resolve the active bundled weight filename for ``kind`` (respecting live module patches)."""
    if kind == "seam_lora":
        return seam_lora_filename()
    if kind == "seam_adapter":
        return seam_adapter_filename()
    if kind == "vae_calibrator":
        return vae_calibrator_filename()
    return _resolve_bundled_weight_location(kind)[0]


def bundled_weight_path(kind: str) -> Path:
    """Resolve the active bundled weight path for ``kind`` (respecting live module patches)."""
    if kind == "seam_lora":
        return seam_lora_path()
    if kind == "seam_adapter":
        return seam_adapter_path()
    if kind == "vae_calibrator":
        return vae_calibrator_path()
    return _resolve_bundled_weight_location(kind)[1]


def _timeline_json_float(inputs: dict[str, Any], field_name: str) -> Any:
    """Extract a numeric field from H3C_Timeline's literal ``timeline`` JSON input."""
    raw_tl = inputs.get("timeline")
    if not isinstance(raw_tl, str) or not raw_tl.strip():
        return None
    try:
        data = json.loads(raw_tl)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    return data.get(field_name)


def resolve_bundled_weight(
    kind: str,
    inputs: dict[str, Any],
    *,
    class_type: str | None = None,
    continues: bool = False,
    strength_override: Any = None,
) -> ActiveBundledWeight | None:
    """Resolve whether bundled weight ``kind`` is active for ``inputs``."""
    spec = BUNDLED_WEIGHT_SPECS[kind]
    if spec.requires_continues and not continues:
        return None
    enabled_is_link = False
    if spec.enabled_input is not None:
        raw_enabled = inputs.get(spec.enabled_input, True)
        if is_link(raw_enabled):
            enabled_is_link = True
        elif not bool(raw_enabled):
            return None

    if strength_override is not None:
        raw_strength = strength_override
    elif class_type in spec.timeline_json_nodes:
        raw_tl = inputs.get("timeline")
        raw_strength = raw_tl if is_link(raw_tl) else _timeline_json_float(inputs, spec.strength_input)
    else:
        raw_strength = inputs.get(spec.strength_input)

    raw_scoped = inputs.get(spec.scoped_input, False) if spec.scoped_input is not None else None
    scoped_is_link = is_link(raw_scoped) if spec.scoped_input is not None else False
    scoped = (None if scoped_is_link else bool(raw_scoped)) if spec.scoped_input is not None else None

    if is_link(raw_strength):
        return ActiveBundledWeight(
            kind=kind,
            name=bundled_weight_filename(kind),
            path=bundled_weight_path(kind),
            strength=None,
            scoped=scoped,
            strength_is_link=True,
            scoped_is_link=scoped_is_link,
            enabled_is_link=enabled_is_link,
        )
    strength = _finite_float(raw_strength)
    if strength is None or strength <= 0.0:
        return None
    return ActiveBundledWeight(
        kind=kind,
        name=bundled_weight_filename(kind),
        path=bundled_weight_path(kind),
        strength=strength,
        scoped=scoped,
        strength_is_link=False,
        scoped_is_link=scoped_is_link,
        enabled_is_link=enabled_is_link,
    )


def resolve_node_weight(
    spec: NodeWeightSpec,
    inputs: dict[str, Any],
    *,
    continues: bool = False,
    include_invalid: bool = False,
    treat_none_as_link: bool = False,
    allow_host_only_relative: bool = False,
) -> ActiveBundledWeight | None:
    """Resolve a single ``NodeWeightSpec`` binding against ``inputs``."""
    if spec.requires_continues and not continues:
        return None
    if spec.requires_linked_input is not None and not treat_none_as_link:
        if not is_link(inputs.get(spec.requires_linked_input)):
            return None

    enabled_is_link = False
    if spec.enabled_input is not None:
        if spec.enabled_input in inputs:
            raw_enabled = inputs[spec.enabled_input]
        else:
            raw_enabled = spec.default_enabled
        if is_link(raw_enabled) or (treat_none_as_link and raw_enabled is None):
            enabled_is_link = True
        elif raw_enabled is None:
            if not spec.default_enabled:
                return None
        elif not isinstance(raw_enabled, bool):
            if not include_invalid:
                return None
            return ActiveBundledWeight(
                kind=spec.kind,
                name="",
                path=None,
                strength=None,
                invalid_input=spec.enabled_input,
                is_external=spec.path_input is not None,
                provenance_bucket=spec.provenance_bucket,
                vram_stage=spec.vram_stage,
            )
        elif not raw_enabled:
            return None

    if spec.timeline_json:
        raw_tl = inputs.get("timeline")
        raw_strength = raw_tl if is_link(raw_tl) else _timeline_json_float(inputs, spec.strength_input)
        if raw_strength is None:
            raw_strength = spec.default_strength
    elif spec.strength_input in inputs:
        raw_strength = inputs[spec.strength_input]
    else:
        raw_strength = spec.default_strength

    raw_scoped = (
        inputs.get(spec.scoped_input, spec.default_scoped)
        if spec.scoped_input is not None
        else None
    )
    scoped_is_link = (
        (is_link(raw_scoped) or (treat_none_as_link and raw_scoped is None))
        if spec.scoped_input is not None
        else False
    )
    scoped = (
        (None if scoped_is_link else bool(raw_scoped))
        if spec.scoped_input is not None
        else None
    )

    strength_is_link = is_link(raw_strength) or (treat_none_as_link and raw_strength is None)
    strength: float | None = None
    if not strength_is_link:
        if raw_strength is None:
            if spec.default_strength <= 0.0:
                return None
            strength = spec.default_strength
        else:
            strength = _finite_float(raw_strength)
            if strength is None:
                if not include_invalid:
                    return None
                return ActiveBundledWeight(
                    kind=spec.kind,
                    name="",
                    path=None,
                    strength=None,
                    scoped=scoped,
                    scoped_is_link=scoped_is_link,
                    enabled_is_link=enabled_is_link,
                    invalid_input=spec.strength_input,
                    is_external=spec.path_input is not None,
                    provenance_bucket=spec.provenance_bucket,
                    vram_stage=spec.vram_stage,
                )
            if strength <= 0.0:
                return None

    # Resolve file location or online adaptation mode
    if spec.path_input is not None:
        raw_path = inputs.get(spec.path_input, "")
        if is_link(raw_path) or (treat_none_as_link and raw_path is None):
            return ActiveBundledWeight(
                kind=spec.kind,
                name="",
                path=None,
                strength=strength,
                scoped=scoped,
                strength_is_link=strength_is_link,
                scoped_is_link=scoped_is_link,
                enabled_is_link=enabled_is_link,
                path_is_link=True,
                is_external=True,
                provenance_bucket=spec.provenance_bucket,
                vram_stage=spec.vram_stage,
            )
        if raw_path is not None and not isinstance(raw_path, str):
            if not include_invalid:
                return None
            return ActiveBundledWeight(
                kind=spec.kind,
                name="",
                path=None,
                strength=strength,
                scoped=scoped,
                strength_is_link=strength_is_link,
                scoped_is_link=scoped_is_link,
                enabled_is_link=enabled_is_link,
                invalid_input=spec.path_input,
                is_external=True,
                provenance_bucket=spec.provenance_bucket,
                vram_stage=spec.vram_stage,
            )
        try:
            name, path = resolve_explicit_lora_path(
                raw_path, allow_host_only_relative=allow_host_only_relative
            )
        except ValueError:
            if not include_invalid:
                return None
            return ActiveBundledWeight(
                kind=spec.kind,
                name="",
                path=None,
                strength=strength,
                scoped=scoped,
                strength_is_link=strength_is_link,
                scoped_is_link=scoped_is_link,
                enabled_is_link=enabled_is_link,
                invalid_input=spec.path_input,
                is_external=True,
                provenance_bucket=spec.provenance_bucket,
                vram_stage=spec.vram_stage,
            )
        if not name:
            if spec.supports_online_adaptation:
                return ActiveBundledWeight(
                    kind=spec.kind,
                    name="",
                    path=None,
                    strength=strength,
                    scoped=scoped,
                    strength_is_link=strength_is_link,
                    scoped_is_link=scoped_is_link,
                    enabled_is_link=enabled_is_link,
                    is_external=False,
                    online_adaptation=True,
                    provenance_bucket=spec.provenance_bucket,
                    vram_stage=spec.vram_stage,
                )
            return None
        return ActiveBundledWeight(
            kind=spec.kind,
            name=name,
            path=path,
            strength=strength,
            scoped=scoped,
            strength_is_link=strength_is_link,
            scoped_is_link=scoped_is_link,
            enabled_is_link=enabled_is_link,
            is_external=True,
            provenance_bucket=spec.provenance_bucket,
            vram_stage=spec.vram_stage,
        )

    if spec.filename_input is not None:
        has_key = spec.filename_input in inputs
        raw_filename = inputs.get(spec.filename_input)
        if is_link(raw_filename) or (treat_none_as_link and has_key and raw_filename is None):
            return ActiveBundledWeight(
                kind=spec.kind,
                name="",
                path=None,
                strength=strength,
                scoped=scoped,
                strength_is_link=strength_is_link,
                scoped_is_link=scoped_is_link,
                enabled_is_link=enabled_is_link,
                path_is_link=True,
                provenance_bucket=spec.provenance_bucket,
                vram_stage=spec.vram_stage,
            )
        if raw_filename is not None and not isinstance(raw_filename, str):
            if not include_invalid:
                return None
            return ActiveBundledWeight(
                kind=spec.kind,
                name="",
                path=None,
                strength=strength,
                scoped=scoped,
                strength_is_link=strength_is_link,
                scoped_is_link=scoped_is_link,
                enabled_is_link=enabled_is_link,
                invalid_input=spec.filename_input,
                provenance_bucket=spec.provenance_bucket,
                vram_stage=spec.vram_stage,
            )
        try:
            name, path = resolve_selectable_weight_location(spec.kind, raw_filename)
        except ValueError:
            if not include_invalid:
                return None
            return ActiveBundledWeight(
                kind=spec.kind,
                name="",
                path=None,
                strength=strength,
                scoped=scoped,
                strength_is_link=strength_is_link,
                scoped_is_link=scoped_is_link,
                enabled_is_link=enabled_is_link,
                invalid_input=spec.filename_input,
                provenance_bucket=spec.provenance_bucket,
                vram_stage=spec.vram_stage,
            )
    else:
        name = bundled_weight_filename(spec.kind)
        path = bundled_weight_path(spec.kind)

    return ActiveBundledWeight(
        kind=spec.kind,
        name=name,
        path=path,
        strength=strength,
        scoped=scoped,
        strength_is_link=strength_is_link,
        scoped_is_link=scoped_is_link,
        enabled_is_link=enabled_is_link,
        provenance_bucket=spec.provenance_bucket,
        vram_stage=spec.vram_stage,
    )


def resolve_node_bundled_weights(
    class_type: str | None,
    inputs: dict[str, Any],
    *,
    continues: bool = False,
    include_invalid: bool = False,
    treat_none_as_link: bool = False,
    allow_host_only_relative: bool = False,
) -> tuple[ActiveBundledWeight, ...]:
    """Resolve all active bundled, selectable, or external weights for a ComfyUI prompt node."""
    node_specs = NODE_WEIGHT_SPECS.get(class_type or "")
    if node_specs:
        active: list[ActiveBundledWeight] = []
        for spec in node_specs:
            resolved = resolve_node_weight(
                spec,
                inputs,
                continues=continues,
                include_invalid=include_invalid,
                treat_none_as_link=treat_none_as_link,
                allow_host_only_relative=allow_host_only_relative,
            )
            if resolved is not None:
                active.append(resolved)
        return tuple(active)

    kinds = BUNDLED_WEIGHT_NODES.get(class_type or "", ())
    if not kinds:
        return ()
    active = []
    for kind in kinds:
        resolved = resolve_bundled_weight(kind, inputs, class_type=class_type, continues=continues)
        if resolved is not None:
            active.append(resolved)
    return tuple(active)


def active_model_input(inputs: dict[str, Any], continues: bool) -> str:
    """Select the active model input name for H3C_ContinuationModel / H3C_ClipLoraRouter."""
    if continues and is_link(inputs.get("continuation_model")):
        return "continuation_model"
    return "model"


def inactive_model_input(class_type: str | None, inputs: dict[str, Any], continues: bool) -> str | None:
    """Return the unused model input name to prune when traversing upstream links, or None."""
    if class_type not in MODEL_BRANCH_NODES:
        return None
    return "model" if active_model_input(inputs, continues) == "continuation_model" else "continuation_model"


def resolve_seam_lora(inputs: dict[str, Any], continues: bool) -> ActiveSeamLora | None:
    """Resolve active bundled seam LoRA settings on H3C_ContinuationModel / H3C_ClipLoraRouter.

    Returns None whenever `continues` is False or `seam_lora_strength` is absent / <= 0.
    """
    if not continues:
        return None
    raw_strength = inputs.get("seam_lora_strength")
    raw_scoped = inputs.get("seam_lora_scoped", False)
    if is_link(raw_strength):
        return ActiveSeamLora(
            name=seam_lora_filename(),
            path=seam_lora_path(),
            strength=None,
            scoped=None if is_link(raw_scoped) else bool(raw_scoped),
            strength_is_link=True,
            scoped_is_link=is_link(raw_scoped),
        )
    strength = _finite_float(raw_strength)
    if strength is None or strength <= 0.0:
        return None
    return ActiveSeamLora(
        name=seam_lora_filename(),
        path=seam_lora_path(),
        strength=strength,
        scoped=None if is_link(raw_scoped) else bool(raw_scoped),
        strength_is_link=False,
        scoped_is_link=is_link(raw_scoped),
    )


def normalize_lora_overrides(lora_overrides: Any) -> tuple[NormalizedLoraOverride, ...]:
    """Normalize per-clip `segment.lora_overrides`, dropping disabled, unnamed, or zero-strength entries."""
    result: list[NormalizedLoraOverride] = []
    for override in lora_overrides or ():
        if not isinstance(override, dict) or not override.get("enabled", True):
            continue
        raw_name = override.get("name")
        if not isinstance(raw_name, str):
            continue
        name = raw_name.strip()
        if not name or name == "None":
            continue
        sm_raw = override.get("strength_model", 1.0)
        sc_raw = override.get("strength_clip")
        sm = _finite_float(sm_raw)
        sc = 0.0 if sc_raw is None else _finite_float(sc_raw)
        sc_val = 0.0 if sc is None else sc
        sm_zero = sm is not None and sm == 0.0
        sc_zero = sc_val == 0.0
        if sm_zero and sc_zero:
            continue
        result.append(NormalizedLoraOverride(name=name, strength_model=sm, strength_clip=sc_val))
    return tuple(result)


def _has_invalid_seam_lora_strength(inputs: dict[str, Any], continues: bool) -> bool:
    """Return True when ``continues`` is True and ``seam_lora_strength`` is an invalid non-link literal."""
    if not continues:
        return False
    raw_strength = inputs.get("seam_lora_strength")
    return raw_strength is not None and not is_link(raw_strength) and _finite_float(raw_strength) is None


def resolve_continuation_model(inputs: dict[str, Any], continues: bool) -> ResolvedContinuityNode | None:
    """Resolve active inputs and optional bundled seam LoRA for H3C_ContinuationModel.

    Returns ``None`` when ``continues`` is True and ``seam_lora_strength`` is an invalid non-link
    literal (e.g. ``bool``, ``NaN``, ``inf``, or non-numeric), signaling ``GraphHasher`` to raise
    ``Uncacheable``.
    """
    if _has_invalid_seam_lora_strength(inputs, continues):
        return None
    active = active_model_input(inputs, continues)
    filtered = {key: value for key, value in inputs.items() if key == active}
    stg_raw = inputs.get("stg_scale")
    stg_val = _finite_float(stg_raw)
    if is_link(stg_raw) or (stg_val is not None and stg_val > 0.0):
        for stg_key in ("stg_scale", "stg_mode", "stg_blocks", "stg_start", "stg_end"):
            if stg_key in inputs:
                filtered[stg_key] = inputs[stg_key]
    seam_lora = resolve_seam_lora(inputs, continues)
    bundled: tuple[ActiveBundledWeight, ...] = ()
    if seam_lora is not None:
        filtered["seam_lora_strength"] = (
            inputs["seam_lora_strength"] if seam_lora.strength_is_link else seam_lora.strength
        )
        filtered["seam_lora_scoped"] = (
            inputs["seam_lora_scoped"] if seam_lora.scoped_is_link else bool(seam_lora.scoped)
        )
        bundled = (
            ActiveBundledWeight(
                kind="seam_lora",
                name=seam_lora.name,
                path=seam_lora.path,
                strength=seam_lora.strength,
                scoped=seam_lora.scoped,
                strength_is_link=seam_lora.strength_is_link,
                scoped_is_link=seam_lora.scoped_is_link,
            ),
        )
    return ResolvedContinuityNode(
        inputs=filtered,
        active_model_input=active,
        seam_lora=seam_lora,
        bundled_weights=bundled,
    )


def resolve_clip_lora_router(
    inputs: dict[str, Any],
    continues: bool,
    lora_overrides: Any = None,
) -> ResolvedContinuityNode | None:
    """Resolve active model branch, preserved links, optional bundled seam LoRA, and normalized per-clip LoRAs for H3C_ClipLoraRouter.

    Returns ``None`` when ``continues`` is True and ``seam_lora_strength`` is an invalid non-link
    literal (e.g. ``bool``, ``NaN``, ``inf``, or non-numeric), signaling ``GraphHasher`` to raise
    ``Uncacheable``.
    """
    if _has_invalid_seam_lora_strength(inputs, continues):
        return None
    active = active_model_input(inputs, continues)
    keep = ROUTER_PRESERVED_INPUTS | {active}
    filtered = {key: value for key, value in inputs.items() if key in keep}
    stg_raw = inputs.get("stg_scale")
    stg_val = _finite_float(stg_raw)
    if is_link(stg_raw) or (stg_val is not None and stg_val > 0.0):
        for stg_key in ("stg_scale", "stg_mode", "stg_blocks", "stg_start", "stg_end"):
            if stg_key in inputs:
                filtered[stg_key] = inputs[stg_key]
    clip_linked = is_link(inputs.get("clip"))
    seam_lora = resolve_seam_lora(inputs, continues)
    bundled: tuple[ActiveBundledWeight, ...] = ()
    if seam_lora is not None:
        filtered["seam_lora_strength"] = (
            inputs["seam_lora_strength"] if seam_lora.strength_is_link else seam_lora.strength
        )
        filtered["seam_lora_scoped"] = (
            inputs["seam_lora_scoped"] if seam_lora.scoped_is_link else bool(seam_lora.scoped)
        )
        bundled = (
            ActiveBundledWeight(
                kind="seam_lora",
                name=seam_lora.name,
                path=seam_lora.path,
                strength=seam_lora.strength,
                scoped=seam_lora.scoped,
                strength_is_link=seam_lora.strength_is_link,
                scoped_is_link=seam_lora.scoped_is_link,
            ),
        )
    normalized = normalize_lora_overrides(lora_overrides)
    if not clip_linked:
        normalized = tuple(
            item for item in normalized if item.strength_model is None or item.strength_model != 0.0
        )
    return ResolvedContinuityNode(
        inputs=filtered,
        active_model_input=active,
        seam_lora=seam_lora,
        lora_overrides=normalized,
        clip_linked=clip_linked,
        bundled_weights=bundled,
    )


def _timeline_json_lora_overrides(inputs: dict[str, Any]) -> list[dict[str, Any]]:
    """Fallback extraction of per-box lora_overrides from H3C_Timeline's literal timeline JSON input."""
    raw_tl = inputs.get("timeline")
    if not isinstance(raw_tl, str) or not raw_tl.strip():
        return []
    try:
        data = json.loads(raw_tl)
    except ValueError:
        return []
    if not isinstance(data, dict):
        return []
    boxes = data.get("boxes")
    if not isinstance(boxes, list) or not boxes:
        return []
    render_box = inputs.get("render_box")
    if is_link(render_box):
        render_box = None
    elif render_box is None or render_box == 0:
        render_box = data.get("render_box")
    if isinstance(render_box, int) and not isinstance(render_box, bool) and 1 <= render_box <= len(boxes):
        target_boxes = [boxes[render_box - 1]]
    else:
        target_boxes = boxes
    collected: list[dict[str, Any]] = []
    for box in target_boxes:
        if not isinstance(box, dict):
            continue
        overrides = box.get("lora_overrides")
        if isinstance(overrides, list):
            collected.extend(overrides)
    return collected


def resolve_timeline_clip_loras(
    inputs: dict[str, Any],
    lora_overrides: Any = None,
) -> ResolvedContinuityNode:
    """Resolve active per-clip CLIP LoRA overrides (non-zero strength_clip) for H3C_Timeline."""
    source = lora_overrides if lora_overrides is not None else _timeline_json_lora_overrides(inputs)
    clip_overrides = tuple(
        item for item in normalize_lora_overrides(source) if item.strength_clip != 0.0
    )
    return ResolvedContinuityNode(
        inputs=inputs,
        clip_linked=is_link(inputs.get("clip")),
        clip_lora_overrides=clip_overrides,
        bundled_weights=resolve_node_bundled_weights("H3C_Timeline", inputs, continues=False),
    )


def filter_protection_passthrough_inputs(inputs: dict[str, Any]) -> dict[str, Any]:
    """Keep only allowlisted active passthrough inputs on H3C_ContinuityProtection."""
    return {key: value for key, value in inputs.items() if key in PROTECTION_PASSTHROUGH_ALLOWLIST}


def filter_protection_active_inputs(inputs: dict[str, Any]) -> dict[str, Any]:
    """Keep upstream model/latent links on active H3C_ContinuityProtection once settings are hashed."""
    known = CONTINUITY_NODE_INPUTS["H3C_ContinuityProtection"]
    return {
        key: value
        for key, value in inputs.items()
        if key in PROTECTION_ACTIVE_LINK_INPUTS or key not in known
    }


def _resolve_context_window_number(
    inputs: dict[str, Any],
    key: str,
    default: int,
    resolved_values: dict[str, Any] | None,
) -> tuple[bool, Any]:
    if resolved_values is not None and key in resolved_values:
        return True, resolved_values[key]
    raw = inputs.get(key, default)
    if is_link(raw):
        return False, raw
    return True, raw


def _snapped_context_window_settings(
    inputs: dict[str, Any],
    resolved_values: dict[str, Any] | None,
) -> tuple[int, int] | None:
    len_resolved, len_val = _resolve_context_window_number(
        inputs, "context_length", DEFAULT_CONTEXT_WINDOW_FRAMES, resolved_values
    )
    ovl_resolved, ovl_val = _resolve_context_window_number(
        inputs, "context_overlap", DEFAULT_CONTEXT_WINDOW_OVERLAP, resolved_values
    )
    if not (len_resolved and ovl_resolved) or isinstance(len_val, bool) or isinstance(ovl_val, bool):
        return None
    try:
        return timing.window_settings(int(len_val), int(ovl_val))
    except (TypeError, ValueError):
        return None


def _normalize_riflex_mode(mode: Any) -> str | None:
    """Pure-Python counterpart to ``riflex.normalize_riflex_mode`` (returns None if invalid)."""
    if mode is None or mode is False:
        return "off"
    if mode is True:
        return "on"
    if isinstance(mode, str):
        cleaned = mode.strip().lower()
        if cleaned in ("off", "false", "0", "none", "no"):
            return "off"
        if cleaned in ("on", "true", "1", "yes"):
            return "on"
        if cleaned == "auto":
            return "auto"
    return None


def _resolve_context_window_riflex(
    inputs: dict[str, Any],
    resolved_values: dict[str, Any] | None,
) -> tuple[bool, Any]:
    if resolved_values is not None and "riflex_extrapolation" in resolved_values:
        return True, resolved_values["riflex_extrapolation"]
    raw = inputs.get("riflex_extrapolation", "off")
    if is_link(raw):
        return False, raw
    return True, raw


def _skipped_context_windows(
    inputs: dict[str, Any],
    segment_frames: int,
    resolved_values: dict[str, Any] | None,
) -> dict[str, Any]:
    skipped: dict[str, Any] = {"__context_windows_skipped__": True}
    if "model" in inputs:
        skipped["model"] = inputs["model"]
    if segment_frames > DEFAULT_RIFLEX_TRAIN_FRAMES:
        riflex_resolved, riflex_val = _resolve_context_window_riflex(inputs, resolved_values)
        if not riflex_resolved:
            skipped["riflex_extrapolation"] = riflex_val
        else:
            norm_mode = _normalize_riflex_mode(riflex_val)
            if norm_mode is None:
                skipped["riflex_extrapolation"] = riflex_val
            elif norm_mode != "off":
                skipped["riflex_extrapolation"] = norm_mode
    return skipped


def resolve_context_windows(
    inputs: dict[str, Any],
    segment_frames: Any,
    *,
    resolved_values: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve effective H3C_ContextWindows inputs whether ``segment`` is connected or omitted.

    Mirrors ``H3C_ContextWindows.execute()``:
    - Non-integer, boolean, missing, or non-positive ``segment_frames`` runs windowing, dropping
      ``segment`` and ``min_frames`` and snapping ``context_length`` / ``context_overlap`` to 17k+5.
    - When windowing skips (``frames <= min_frames`` or ``window_count <= 1``), returns
      ``model`` plus ``__context_windows_skipped__: True`` so edits to unused window settings
      keep cache hits, while preserving active normalized ``riflex_extrapolation`` whenever
      ``segment_frames > 362``.
    - When windowing runs, drops ``segment`` and ``min_frames`` and keeps the active windowing
      inputs with ``context_length`` and ``context_overlap`` snapped to H3's 17k+5 grid.
    - When a linked ``context_length``, ``context_overlap``, or ``min_frames`` value is not yet
      available and skipping cannot be proven, drops ``segment``, keeps remaining inputs, and
      includes ``segment_frames`` so caching remains sound without raising ``Uncacheable``.
    """
    active_inputs = {key: value for key, value in inputs.items() if key in CONTEXT_WINDOWS_ACTIVE_INPUTS}
    snapped = _snapped_context_window_settings(inputs, resolved_values)
    if snapped is not None:
        active_inputs["context_length"] = snapped[0]
        active_inputs["context_overlap"] = snapped[1]
    if resolved_values is not None and "riflex_extrapolation" in resolved_values:
        resolved_riflex = resolved_values["riflex_extrapolation"]
        norm_riflex = _normalize_riflex_mode(resolved_riflex)
        active_inputs["riflex_extrapolation"] = norm_riflex if norm_riflex is not None else resolved_riflex

    if not isinstance(segment_frames, int) or isinstance(segment_frames, bool) or segment_frames <= 0:
        return active_inputs

    min_resolved, min_val = _resolve_context_window_number(inputs, "min_frames", 0, resolved_values)
    if min_resolved:
        if isinstance(min_val, bool):
            min_resolved = False
        else:
            try:
                threshold = int(min_val or 0)
            except (TypeError, ValueError):
                min_resolved = False
            else:
                if threshold > 0 and segment_frames <= threshold:
                    return _skipped_context_windows(inputs, segment_frames, resolved_values)

    if snapped is not None:
        length, overlap = snapped
        count = timing.window_count(segment_frames, length, overlap)
        if count <= 1:
            return _skipped_context_windows(inputs, segment_frames, resolved_values)
        if min_resolved:
            return active_inputs

    fallback = {key: value for key, value in inputs.items() if key != "segment"}
    fallback["__segment_frames__"] = segment_frames
    return fallback


def active_context_windows_settings(
    inputs: dict[str, Any],
    segment_frames: Any,
    *,
    has_segment: bool = False,
    resolved_values: dict[str, Any] | None = None,
) -> tuple[int, int] | None:
    """Return snapped ``(context_length, context_overlap)`` when ``H3C_ContextWindows`` provably activates.

    Returns ``None`` when windowing skips for ``segment_frames`` or when any gating widget is an
    unresolved dynamic link.
    """
    snapped = _snapped_context_window_settings(inputs, resolved_values)
    if snapped is None:
        return None
    length, overlap = snapped
    if has_segment and isinstance(segment_frames, int) and not isinstance(segment_frames, bool) and segment_frames > 0:
        min_resolved, min_val = _resolve_context_window_number(inputs, "min_frames", 0, resolved_values)
        if not min_resolved or isinstance(min_val, bool):
            return None
        try:
            threshold = int(min_val or 0)
        except (TypeError, ValueError):
            return None
        if threshold > 0 and segment_frames <= threshold:
            return None
        if timing.window_count(segment_frames, length, overlap) <= 1:
            return None
    return length, overlap


def context_windows_fit(
    segment_frames: Any,
    context_length: Any = DEFAULT_CONTEXT_WINDOW_FRAMES,
    context_overlap: Any = DEFAULT_CONTEXT_WINDOW_OVERLAP,
) -> tuple[bool, int, int]:
    """Pure-Python counterpart to ``protection._context_windows_fit`` for H3C_ContextWindows settings.

    Returns ``(fits_one_window, window_count, snapped_window_length)``.
    """
    if not isinstance(segment_frames, int) or isinstance(segment_frames, bool) or segment_frames <= 0:
        return False, 2, DEFAULT_CONTEXT_WINDOW_FRAMES
    length = context_length
    overlap = context_overlap
    if not isinstance(length, int) or isinstance(length, bool) or length <= 0:
        length = DEFAULT_CONTEXT_WINDOW_FRAMES
    if not isinstance(overlap, int) or isinstance(overlap, bool) or overlap <= 0:
        overlap = DEFAULT_CONTEXT_WINDOW_OVERLAP
    snapped_len, snapped_ov = timing.window_settings(length, overlap)
    count = timing.window_count(segment_frames, snapped_len, snapped_ov)
    return count <= 1, count, snapped_len


def _positive_strength(strength: Any) -> bool:
    if strength is None or isinstance(strength, bool):
        return False
    try:
        val = float(strength)
    except (TypeError, ValueError):
        return False
    return math.isfinite(val) and val > 0.0


def segment_has_windowed_protection_work(segment: Any, *, strength: Any = None) -> bool:
    """Return True when ``segment`` carries regions or active ``strength > 0`` requiring
    windowed protection on multi-window clips (matching ``H3C_ContinuityProtection.execute``).
    """
    if segment is None:
        return True
    if _positive_strength(strength):
        return True
    info = getattr(segment, "protection_source", None)
    record = getattr(segment, "timeline", None)
    has_spatial_mask = bool(
        (isinstance(info, dict) and info.get("has_spatial_mask"))
        or (isinstance(record, dict) and record.get("has_spatial_mask"))
    )
    return (
        getattr(segment, "carried_video", None) is not None
        or getattr(segment, "carried_audio", None) is not None
        or getattr(segment, "ending_video", None) is not None
        or getattr(segment, "ending_audio", None) is not None
        or has_spatial_mask
    )


def protection_skips_for_context_windows(
    protection_inputs: dict[str, Any],
    segment_frames: Any,
    upstream_window_settings: tuple[int, int] | None,
    *,
    has_windowed_work: bool = True,
    resolved_values: dict[str, Any] | None = None,
) -> bool:
    """Return True when ``H3C_ContinuityProtection`` with ``on_context_windows='auto'`` passes
    through on a multi-window clip without carried/ending/spatial-mask regions and with
    ``strength == 0.0`` (matching ``H3C_ContinuityProtection.execute``).
    """
    if has_windowed_work or upstream_window_settings is None:
        return False
    if resolved_values is not None and "on_context_windows" in resolved_values:
        raw_policy = resolved_values["on_context_windows"]
    else:
        raw_policy = protection_inputs.get("on_context_windows", "auto")
    if is_link(raw_policy):
        return False
    policy = "auto" if raw_policy is None else raw_policy
    if policy != "auto":
        return False
    if resolved_values is not None and "strength" in resolved_values:
        raw_strength = resolved_values["strength"]
    else:
        raw_strength = protection_inputs.get("strength", 0.70)
    if is_link(raw_strength):
        return False
    if raw_strength is None:
        raw_strength = 0.70
    if isinstance(raw_strength, bool):
        return False
    try:
        strength_val = float(raw_strength)
    except (TypeError, ValueError):
        return False
    if not math.isfinite(strength_val) or strength_val != 0.0:
        return False
    length, overlap = upstream_window_settings
    fits_one, _, _ = context_windows_fit(segment_frames, length, overlap)
    return not fits_one


def _integral_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return int(value) if math.isfinite(value) and value.is_integer() else None
    return None


def resolve_sigmas_tail(
    inputs: dict[str, Any],
    continues: bool,
    *,
    resolved_values: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Resolve effective ``H3C_SigmasTail`` inputs, matching ``H3C_SigmasTail.execute()``.

    - Passes through (dropping ``segment``, ``tail_steps``, and ``strength``) when ``not continues``
      (``segment.carried_video is None``) or ``strength == 0.0``.
    - Returns ``None`` when ``continues`` is True and ``strength`` is an unavailable link or
      non-finite value, or ``tail_steps`` is an invalid non-integral/boolean value, signaling
      ``GraphHasher`` to raise ``Uncacheable``.
    - When active, drops ``segment`` and hashes ``sigmas``, normalized ``tail_steps``, and
      normalized ``strength``.
    """
    if not continues:
        skipped: dict[str, Any] = {"__sigmas_tail_skipped__": True}
        if "sigmas" in inputs:
            skipped["sigmas"] = inputs["sigmas"]
        return skipped

    if resolved_values is not None and "strength" in resolved_values:
        raw_strength = resolved_values["strength"]
    else:
        raw_strength = inputs.get("strength", DEFAULT_SIGMAS_TAIL_STRENGTH)
    if is_link(raw_strength):
        return None
    strength = _finite_float(raw_strength)
    if strength is None:
        return None
    if strength == 0.0:
        skipped = {"__sigmas_tail_skipped__": True}
        if "sigmas" in inputs:
            skipped["sigmas"] = inputs["sigmas"]
        return skipped

    active = {key: value for key, value in inputs.items() if key in SIGMAS_TAIL_ACTIVE_INPUTS}
    active["strength"] = strength
    if resolved_values is not None and "tail_steps" in resolved_values:
        tail_steps = _integral_int(resolved_values["tail_steps"])
        if tail_steps is None:
            return None
        active["tail_steps"] = tail_steps
    elif "tail_steps" not in active:
        active["tail_steps"] = DEFAULT_SIGMAS_TAIL_STEPS
    elif not is_link(active["tail_steps"]):
        tail_steps = _integral_int(active["tail_steps"])
        if tail_steps is None:
            return None
        active["tail_steps"] = tail_steps
    return active


_CLIP_STRENGTH_INPUTS = ("strength_clip", "clip_weight", "clip_str")


def _is_lora_stack_link_key(key: str) -> bool:
    if not isinstance(key, str):
        return False
    low = key.lower()
    return "stack" in low and ("lora" in low or low in ("stack", "prev_stack", "optional_stack"))


def _extract_static_lora_names_from_inputs(inputs: dict, class_type: str | None) -> tuple[bool, list[str]]:
    """Extract LoRA filenames from a statically inspected node's inputs.

    Returns ``(recognized, names)`` where ``recognized`` is True if the node declares at least one
    recognized LoRA input slot (even if currently set to None/Off).
    """
    from . import run_record

    names: list[str] = []
    seen: set[str] = set()

    def _add(raw_name):
        if isinstance(raw_name, str):
            cleaned = raw_name.strip()
            if cleaned and cleaned != "None" and cleaned not in seen:
                seen.add(cleaned)
                names.append(cleaned)

    for lora in run_record._loras(inputs, class_type):
        _add(lora.get("name"))

    recognized = False
    for key, value in inputs.items():
        if is_link(value):
            continue
        match = run_record._LORA_INPUT.fullmatch(key) if isinstance(key, str) else None
        is_lora_key = run_record._is_lora_input(key) and not _is_lora_stack_link_key(key)
        if match and isinstance(value, str):
            recognized = True
            if inputs.get("switch" + (match.group(1) or "")) != "Off":
                suffix = match.group(1) or ""
                clip_strength = next(
                    (inputs[ck + suffix] for ck in _CLIP_STRENGTH_INPUTS if ck + suffix in inputs),
                    None,
                )
                clip_num = run_record._number(clip_strength)
                if clip_num is not None and clip_num != 0.0:
                    _add(value)
        elif (match or is_lora_key) and isinstance(value, (dict, list, tuple)):
            recognized = True
            if isinstance(value, dict) and isinstance(value.get("__value__"), (list, tuple)):
                rows = value["__value__"]
            elif isinstance(value, (list, tuple)):
                rows = value
            else:
                rows = [value]
            for row in rows:
                if isinstance(row, dict):
                    if any(not row.get(flag, True) or row.get(flag) == "Off" for flag in run_record._LORA_SWITCH_KEYS):
                        continue
                    clip_strength = next((row[ck] for ck in _CLIP_STRENGTH_INPUTS if ck in row), None)
                    clip_num = run_record._number(clip_strength)
                    if clip_num is not None and clip_num != 0.0:
                        raw_name = next(
                            (row[nk] for nk in run_record._LORA_NAME_KEYS if isinstance(row.get(nk), str)),
                            None,
                        )
                        _add(raw_name)
                elif isinstance(row, (list, tuple)) and len(row) >= 3 and isinstance(row[0], str):
                    clip_num = run_record._number(row[2])
                    if clip_num is not None and clip_num != 0.0:
                        _add(row[0])
        elif match or (is_lora_key and isinstance(value, str)):
            recognized = True
    return recognized, names


def resolve_static_lora_stack_names(dynprompt, start_node_id: str) -> list[str] | None:
    """Statically resolve LoRA filenames from an upstream ``LORA_STACK`` chain in ``dynprompt``.

    Returns an ordered deduplicated list of LoRA filenames, or ``None`` if any upstream node in
    the stack chain cannot be statically resolved.
    """
    visited: set[str] = set()
    stack = [str(start_node_id)]
    names: list[str] = []
    seen_names: set[str] = set()

    while stack:
        nid = stack.pop()
        if nid in visited:
            return None
        visited.add(nid)
        if not dynprompt.has_node(nid):
            return None
        node = dynprompt.get_node(nid)
        if not isinstance(node, dict):
            return None
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            return None

        chained_links: list[str] = []
        for key, value in inputs.items():
            if is_link(value):
                if _is_lora_stack_link_key(key):
                    chained_links.append(str(value[0]))
                else:
                    return None

        recognized, node_names = _extract_static_lora_names_from_inputs(inputs, node.get("class_type"))
        if not recognized and not chained_links:
            return None
        for name in node_names:
            if name not in seen_names:
                seen_names.add(name)
                names.append(name)
        for linked_id in reversed(chained_links):
            stack.append(linked_id)

    return names

