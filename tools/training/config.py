"""Declarative YAML recipe loading and local/Colab runtime planning for H3 training."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

VALID_KINDS = frozenset({"dit_lora", "vae_calibrator", "seam_adapter"})
VALID_TARGETS = frozenset({"auto", "local", "colab"})
VALID_PRECISIONS = frozenset({"auto", "bf16", "fp16", "fp32"})
VALID_STORAGE = frozenset({"bundled", "external"})
MAX_BUNDLED_BYTES = 5 * 1024 * 1024  # 5 MiB strict git budget
LOW_VRAM_THRESHOLD_GB = 16.5


@dataclass(frozen=True)
class GPUInfo:
    """Normalized hardware probe used to resolve local CUDA vs Colab execution plans."""

    cuda_available: bool = False
    is_colab: bool = False
    device_name: str = "cpu"
    vram_gb: float = 0.0
    compute_capability: tuple[int, int] = (0, 0)
    bf16_supported: bool = False


@dataclass(frozen=True)
class RuntimePlan:
    """Resolved execution settings derived from a YAML recipe and detected GPU."""

    environment: str  # "colab" | "local_cuda" | "cpu"
    device: str  # "cuda" | "cpu"
    precision: str  # "bf16" | "fp16" | "fp32"
    block_streaming: bool
    activation_checkpointing: bool
    gpu_resident_suffix_blocks: int
    spatial_tile_cap: tuple[int, int]
    hf_cache_dir: str
    output_dir: str
    seed: int
    vram_gb: float


def is_low_vram_plan(plan: RuntimePlan) -> bool:
    """Return True when ``plan`` targets a <=16 GB GPU (excluding CPU where ``vram_gb == 0.0``)."""
    return bool(0.0 < float(plan.vram_gb) <= LOW_VRAM_THRESHOLD_GB)


@dataclass(frozen=True)
class TrainingRecipe:
    """Validated training recipe parsed from ``configs/training/*.yaml``."""

    schema_version: int
    name: str
    description: str
    kind: str
    artifact: dict[str, Any]
    base_checkpoints: dict[str, str]
    dataset: dict[str, Any]
    runtime: dict[str, Any]
    model: dict[str, Any]
    training: dict[str, Any]
    evaluation: dict[str, Any] = field(default_factory=dict)
    source_path: Path | None = None

    @property
    def artifact_filename(self) -> str:
        return str(self.artifact["filename"])

    @property
    def storage(self) -> str:
        return str(self.artifact.get("storage", "external"))


def detect_gpu_info() -> GPUInfo:
    """Probe local/Colab CUDA availability without failing when PyTorch is absent."""
    is_colab = bool(
        os.environ.get("COLAB_RELEASE_TAG")
        or os.environ.get("COLAB_GPU")
        or Path("/content").is_dir()
    )
    try:
        import torch
    except ImportError:
        return GPUInfo(cuda_available=False, is_colab=is_colab)

    if not torch.cuda.is_available():
        return GPUInfo(cuda_available=False, is_colab=is_colab)

    props = torch.cuda.get_device_properties(0)
    cc = (int(props.major), int(props.minor))
    vram_gb = round(float(props.total_memory) / 1e9, 2)
    bf16_ok = bool(getattr(torch.cuda, "is_bf16_supported", lambda: cc >= (8, 0))())
    return GPUInfo(
        cuda_available=True,
        is_colab=is_colab,
        device_name=str(torch.cuda.get_device_name(0)),
        vram_gb=vram_gb,
        compute_capability=cc,
        bf16_supported=bf16_ok,
    )


def _require_mapping(data: dict[str, Any], key: str, source: str) -> dict[str, Any]:
    val = data.get(key)
    if not isinstance(val, dict):
        raise ValueError(f"{source}: missing or non-mapping section '{key}'")
    return val


def parse_recipe_dict(data: dict[str, Any], *, source_path: Path | None = None) -> TrainingRecipe:
    """Validate and construct a ``TrainingRecipe`` from a parsed YAML dictionary."""
    source = str(source_path) if source_path is not None else "<inline>"
    if not isinstance(data, dict):
        raise ValueError(f"{source}: recipe root must be a YAML mapping")

    schema_version = int(data.get("schema_version", 0))
    if schema_version != 1:
        raise ValueError(f"{source}: unsupported schema_version {schema_version!r} (expected 1)")

    name = str(data.get("name") or "").strip()
    if not name:
        raise ValueError(f"{source}: missing non-empty 'name'")

    kind = str(data.get("kind") or "").strip()
    if kind not in VALID_KINDS:
        raise ValueError(f"{source}: invalid kind {kind!r}; expected one of {sorted(VALID_KINDS)}")

    artifact = _require_mapping(data, "artifact", source)
    filename = str(artifact.get("filename") or "").strip()
    if not filename.endswith(".safetensors"):
        raise ValueError(f"{source}: artifact.filename must end with '.safetensors', got {filename!r}")
    storage = str(artifact.get("storage", "external")).strip()
    if storage not in VALID_STORAGE:
        raise ValueError(f"{source}: artifact.storage must be one of {sorted(VALID_STORAGE)}, got {storage!r}")

    base_checkpoints = _require_mapping(data, "base_checkpoints", source)
    if not base_checkpoints or not all(isinstance(k, str) and isinstance(v, str) and ":" in v for k, v in base_checkpoints.items()):
        raise ValueError(f"{source}: base_checkpoints must map names to 'repo_id:filename' strings")
    if kind == "dit_lora" and "dit" not in base_checkpoints:
        raise ValueError(f"{source}: dit_lora recipes require base_checkpoints.dit")
    if "vae" not in base_checkpoints:
        raise ValueError(f"{source}: recipes require base_checkpoints.vae")

    dataset = _require_mapping(data, "dataset", source)
    runtime = _require_mapping(data, "runtime", source)
    model = _require_mapping(data, "model", source)
    training = _require_mapping(data, "training", source)
    evaluation = data.get("evaluation") or {}
    if not isinstance(evaluation, dict):
        raise ValueError(f"{source}: evaluation section must be a mapping")

    target = str(runtime.get("target", "auto")).strip()
    if target not in VALID_TARGETS:
        raise ValueError(f"{source}: runtime.target must be one of {sorted(VALID_TARGETS)}, got {target!r}")
    precision = str(runtime.get("precision", "auto")).strip()
    if precision not in VALID_PRECISIONS:
        raise ValueError(f"{source}: runtime.precision must be one of {sorted(VALID_PRECISIONS)}, got {precision!r}")

    if kind == "dit_lora":
        rank = int(model.get("lora_rank", 0))
        blocks = model.get("target_blocks")
        projs = model.get("target_projections")
        if rank <= 0:
            raise ValueError(f"{source}: dit_lora requires positive model.lora_rank")
        if not isinstance(blocks, list) or not blocks or not all(isinstance(b, int) and 0 <= b < 50 for b in blocks):
            raise ValueError(f"{source}: dit_lora model.target_blocks must be non-empty list of block ints in [0, 49]")
        if not isinstance(projs, list) or not projs:
            raise ValueError(f"{source}: dit_lora model.target_projections must be a non-empty list")
    elif kind == "seam_adapter":
        window_tokens = int(model.get("window_tokens", 6))
        rank_channels = int(model.get("rank_channels", 32))
        if window_tokens < 1:
            raise ValueError(f"{source}: seam_adapter requires model.window_tokens >= 1, got {window_tokens}")
        if rank_channels < 1:
            raise ValueError(f"{source}: seam_adapter requires model.rank_channels >= 1, got {rank_channels}")

    return TrainingRecipe(
        schema_version=schema_version,
        name=name,
        description=str(data.get("description") or "").strip(),
        kind=kind,
        artifact=dict(artifact),
        base_checkpoints={str(k): str(v) for k, v in base_checkpoints.items()},
        dataset=dict(dataset),
        runtime=dict(runtime),
        model=dict(model),
        training=dict(training),
        evaluation=dict(evaluation),
        source_path=source_path,
    )


def load_recipe(path: str | Path) -> TrainingRecipe:
    """Load and validate a YAML training recipe from disk."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"Training recipe not found: {p}")
    raw = yaml.safe_load(p.read_text(encoding="utf-8"))
    return parse_recipe_dict(raw, source_path=p)


def split_checkpoint_spec(spec: str) -> tuple[str, str]:
    """Split ``'Comfy-Org/MiniMax-H3:vae/minimax_h3_video_vae_fp16.safetensors'`` into ``(repo_id, filename)``."""
    if ":" not in spec:
        raise ValueError(f"Checkpoint spec must be 'repo_id:filename', got {spec!r}")
    repo_id, filename = spec.split(":", 1)
    if not repo_id.strip() or not filename.strip():
        raise ValueError(f"Invalid checkpoint spec: {spec!r}")
    return repo_id.strip(), filename.strip()


def resolve_runtime_plan(
    recipe: TrainingRecipe,
    *,
    gpu_info: GPUInfo | None = None,
    overrides: dict[str, Any] | None = None,
) -> RuntimePlan:
    """Resolve precision, block streaming, checkpointing, and cache paths for local CUDA or Colab."""
    gpu = gpu_info if gpu_info is not None else detect_gpu_info()
    rt = dict(recipe.runtime)
    if overrides:
        rt.update({k: v for k, v in overrides.items() if v is not None})

    target = str(rt.get("target", "auto")).strip()
    if target == "colab" or (target == "auto" and gpu.is_colab):
        env_name = "colab"
    elif gpu.cuda_available:
        env_name = "local_cuda"
    else:
        env_name = "cpu"

    device = "cuda" if gpu.cuda_available else "cpu"

    raw_budget = rt.get("vram_budget_gb", "auto")
    vram_gb = float(raw_budget) if isinstance(raw_budget, (int, float)) else float(gpu.vram_gb)

    req_prec = str(rt.get("precision", "auto")).strip()
    if req_prec != "auto":
        precision = req_prec
    elif device == "cpu":
        precision = "fp32"
    elif recipe.kind == "dit_lora":
        # MiniMaxH3Model DiT overflows FP16 on pre-Ampere (T4 sm_75) and prefers BF16 on Ampere+.
        precision = "bf16"
    else:
        precision = "bf16" if gpu.bf16_supported and gpu.compute_capability >= (8, 0) else "fp16"

    raw_stream = rt.get("block_streaming", "auto")
    if isinstance(raw_stream, bool):
        block_streaming = raw_stream
    else:
        # Automatically enable FP8 CPU->GPU prefix block streaming for 50-block DiT on <= 16 GB GPUs (and < 55 GB GPUs)
        block_streaming = bool(recipe.kind == "dit_lora" and device == "cuda" and vram_gb < 55.0)

    raw_ckpt = rt.get("activation_checkpointing", "auto")
    if isinstance(raw_ckpt, bool):
        activation_checkpointing = raw_ckpt
    else:
        activation_checkpointing = bool(recipe.kind == "dit_lora" and device == "cuda" and (vram_gb <= 42.0 or block_streaming))

    if recipe.kind != "dit_lora" or not block_streaming:
        suffix_blocks = 50
    elif vram_gb <= LOW_VRAM_THRESHOLD_GB:
        suffix_blocks = 18
    elif vram_gb <= 26.0:
        suffix_blocks = 24
    else:
        suffix_blocks = 34

    spatial_tile_cap = (12, 16) if (device == "cuda" and vram_gb <= LOW_VRAM_THRESHOLD_GB) else (16, 20)

    default_cache = "/content/hf_cache" if env_name == "colab" else str(rt.get("hf_cache_dir", ".tmp/hf_cache"))
    hf_cache_dir = str(overrides.get("hf_cache_dir")) if (overrides and overrides.get("hf_cache_dir")) else default_cache
    output_dir = str(rt.get("output_dir", f".tmp/training_out/{recipe.name}"))
    seed = int(rt.get("seed", 42))

    return RuntimePlan(
        environment=env_name,
        device=device,
        precision=precision,
        block_streaming=block_streaming,
        activation_checkpointing=activation_checkpointing,
        gpu_resident_suffix_blocks=suffix_blocks,
        spatial_tile_cap=spatial_tile_cap,
        hf_cache_dir=hf_cache_dir,
        output_dir=output_dir,
        seed=seed,
        vram_gb=vram_gb,
    )
