"""Weight packaging, ComfyUI LoRA key validation, and versioned manifest management."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
import warnings
from pathlib import Path
from typing import Any

from tools.training import MANIFEST_PATH, REPO_ROOT, WEIGHTS_DIR
from tools.training.config import MAX_BUNDLED_BYTES, TrainingRecipe, load_recipe

COMFY_LORA_KEY_RE = re.compile(
    r"^diffusion_model\.blocks\.(\d+)\.attn\.([A-Za-z0-9_]+)\.(lora_down\.weight|lora_up\.weight|alpha)$"
)


def sha256_file(path: str | Path) -> str:
    """Compute hex SHA-256 digest of a file using 1 MiB streaming chunks."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def format_comfyui_lora_state_dict(
    module_map: dict[tuple[int, str], tuple[Any, Any, float]],
    *,
    dtype: str = "float16",
) -> dict[str, Any]:
    """Build a standard ComfyUI ``LoraLoaderModelOnly`` state dict from ``{(block_idx, proj): (down, up, alpha)}``."""
    import torch

    out_dtype = {"float16": torch.float16, "bfloat16": torch.bfloat16, "float32": torch.float32}[dtype]
    state: dict[str, torch.Tensor] = {}
    for (block_idx, proj_name), (down_w, up_w, alpha_val) in sorted(module_map.items()):
        prefix = f"diffusion_model.blocks.{int(block_idx)}.attn.{proj_name}"
        d_t = down_w.detach().to(dtype=out_dtype).cpu().contiguous()
        u_t = up_w.detach().to(dtype=out_dtype).cpu().contiguous()
        if d_t.ndim != 2 or u_t.ndim != 2 or d_t.shape[0] != u_t.shape[1]:
            raise ValueError(
                f"Incompatible LoRA shapes for {prefix}: down={tuple(d_t.shape)}, up={tuple(u_t.shape)}"
            )
        state[f"{prefix}.lora_down.weight"] = d_t
        state[f"{prefix}.lora_up.weight"] = u_t
        state[f"{prefix}.alpha"] = torch.tensor(float(alpha_val), dtype=torch.float32)
    return state


def validate_comfyui_lora_keys(
    keys_or_state: dict[str, Any] | list[str],
    *,
    expected_blocks: list[int] | tuple[int, ...] | None = None,
    expected_projections: list[str] | tuple[str, ...] | None = None,
    expected_rank: int | None = None,
) -> dict[str, Any]:
    """Validate that a LoRA state dict uses exact ComfyUI ``LoraLoaderModelOnly`` keys and shapes."""
    is_mapping = isinstance(keys_or_state, dict)
    keys = list(keys_or_state.keys()) if is_mapping else list(keys_or_state)
    if not keys:
        raise ValueError("LoRA state dict is empty")

    grouped: dict[tuple[int, str], set[str]] = {}
    for key in keys:
        match = COMFY_LORA_KEY_RE.match(key)
        if not match:
            raise ValueError(f"Non-ComfyUI LoRA key: {key!r}")
        b_idx, proj, suffix = int(match.group(1)), match.group(2), match.group(3)
        grouped.setdefault((b_idx, proj), set()).add(suffix)

    required_suffixes = {"lora_down.weight", "lora_up.weight", "alpha"}
    ranks: set[int] = set()
    for (b_idx, proj), suffixes in sorted(grouped.items()):
        missing = required_suffixes - suffixes
        if missing:
            raise ValueError(f"Incomplete LoRA triplet for block {b_idx} {proj}: missing {sorted(missing)}")
        if is_mapping:
            prefix = f"diffusion_model.blocks.{b_idx}.attn.{proj}"
            down = keys_or_state[f"{prefix}.lora_down.weight"]
            up = keys_or_state[f"{prefix}.lora_up.weight"]
            if down.ndim != 2 or up.ndim != 2:
                raise ValueError(f"{prefix}: expected 2D LoRA weights, got {tuple(down.shape)} and {tuple(up.shape)}")
            if int(down.shape[0]) != int(up.shape[1]):
                raise ValueError(f"{prefix}: rank mismatch down={tuple(down.shape)} vs up={tuple(up.shape)}")
            rank = int(down.shape[0])
            ranks.add(rank)
            if expected_rank is not None and rank != int(expected_rank):
                raise ValueError(f"{prefix}: expected rank {expected_rank}, got {rank}")

    found_blocks = sorted({b for b, _ in grouped})
    found_projs = sorted({p for _, p in grouped})
    if expected_blocks is not None and found_blocks != sorted(int(b) for b in expected_blocks):
        raise ValueError(f"LoRA block mismatch: expected {sorted(expected_blocks)}, found {found_blocks}")
    if expected_projections is not None and found_projs != sorted(str(p) for p in expected_projections):
        raise ValueError(f"LoRA projection mismatch: expected {sorted(expected_projections)}, found {found_projs}")

    return {
        "num_adapters": len(grouped),
        "blocks": found_blocks,
        "projections": found_projs,
        "ranks": sorted(ranks),
    }


def load_manifest(manifest_path: str | Path = MANIFEST_PATH) -> dict[str, Any]:
    path = Path(manifest_path)
    if not path.is_file():
        return {"manifest_version": 1, "bundled_budget_bytes": MAX_BUNDLED_BYTES, "artifacts": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def save_manifest(manifest: dict[str, Any], manifest_path: str | Path = MANIFEST_PATH) -> Path:
    path = Path(manifest_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return path


def extract_metrics_payload(payload: dict[str, Any] | None) -> dict[str, Any]:
    """Normalize a flat metrics dict, an ``evaluate.py`` report (``manifest_metrics``), or a ``train.py`` results JSON."""
    if payload is None:
        return {}
    if not isinstance(payload, dict):
        raise ValueError(f"Expected a JSON object for metrics, got {type(payload).__name__}")
    if "manifest_metrics" in payload and isinstance(payload["manifest_metrics"], dict):
        return dict(payload["manifest_metrics"])
    if "metrics" in payload and isinstance(payload["metrics"], dict) and "recipe" in payload:
        return dict(payload["metrics"])
    return dict(payload)


def package_artifact(
    recipe: TrainingRecipe,
    artifact_path: str | Path,
    *,
    manifest_path: str | Path = MANIFEST_PATH,
    weights_dir: str | Path = WEIGHTS_DIR,
    metrics: dict[str, Any] | None = None,
    copy_to_weights_dir: bool = False,
    root: str | Path = REPO_ROOT,
    require_metrics: bool = False,
) -> dict[str, Any]:
    """Validate a trained ``.safetensors`` artifact and record its SHA-256 + recipe metadata in ``manifest.json``."""
    src = Path(artifact_path)
    if not src.is_file():
        raise FileNotFoundError(f"Artifact file not found: {src}")
    if src.suffix != ".safetensors":
        raise ValueError(f"Expected a .safetensors file, got {src}")

    resolved_metrics = extract_metrics_payload(metrics)
    if not resolved_metrics:
        msg = (
            f"Packaging artifact {recipe.artifact_filename!r} with an empty metrics object. "
            "Run `python -m tools.training evaluate` with --dataset and/or --sequence and pass --metrics-json."
        )
        if require_metrics:
            raise ValueError(msg)
        warnings.warn(msg, UserWarning, stacklevel=2)

    # Validate tensors if safetensors + torch are available
    if recipe.kind == "dit_lora":
        from safetensors.torch import load_file

        sd = load_file(str(src), device="cpu")
        validate_comfyui_lora_keys(
            sd,
            expected_blocks=recipe.model.get("target_blocks"),
            expected_projections=recipe.model.get("target_projections"),
            expected_rank=recipe.model.get("lora_rank"),
        )

    dst = src
    if copy_to_weights_dir and recipe.storage == "bundled":
        dst = Path(weights_dir) / recipe.artifact_filename
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.resolve() != dst.resolve():
            shutil.copy2(src, dst)

    size_bytes = dst.stat().st_size
    digest = sha256_file(dst)

    manifest = load_manifest(manifest_path)
    artifacts = manifest.setdefault("artifacts", {})
    budget = int(manifest.get("bundled_budget_bytes", MAX_BUNDLED_BYTES))

    if recipe.storage == "bundled":
        other_bundled = sum(
            int(entry.get("size_bytes") or 0)
            for fname, entry in artifacts.items()
            if fname != recipe.artifact_filename and entry.get("storage") == "bundled"
        )
        if other_bundled + size_bytes > budget:
            raise ValueError(
                f"Bundled weights budget exceeded: {other_bundled + size_bytes} bytes > {budget} bytes. "
                "Set artifact.storage: external for large custom LoRAs."
            )

    recipe_rel = (
        str(recipe.source_path.resolve().relative_to(Path(root).resolve())).replace("\\", "/")
        if recipe.source_path is not None and recipe.source_path.resolve().is_relative_to(Path(root).resolve())
        else f"configs/training/{recipe.name}.yaml"
    )

    entry: dict[str, Any] = {
        "filename": recipe.artifact_filename,
        "kind": recipe.kind,
        "version": str(recipe.artifact.get("version", "v1")),
        "storage": recipe.storage,
        "recipe": recipe_rel,
        "base_checkpoints": dict(recipe.base_checkpoints),
        "size_bytes": size_bytes,
        "sha256": digest,
        "comfyui_loader": str(recipe.artifact.get("comfyui_loader", "learned_continuity")),
        "compatible_nodes": list(recipe.artifact.get("compatible_nodes", [])),
        "metrics": resolved_metrics,
    }
    if recipe.artifact.get("storage_note"):
        entry["storage_note"] = str(recipe.artifact["storage_note"])
    if recipe.kind == "dit_lora":
        entry["lora_spec"] = {
            "rank": int(recipe.model["lora_rank"]),
            "alpha": float(recipe.model.get("lora_alpha", recipe.model["lora_rank"])),
            "target_blocks": list(recipe.model["target_blocks"]),
            "target_projections": list(recipe.model["target_projections"]),
        }

    artifacts[recipe.artifact_filename] = entry
    save_manifest(manifest, manifest_path)
    return entry


def verify_manifest(
    manifest_path: str | Path = MANIFEST_PATH,
    *,
    root: str | Path = REPO_ROOT,
    weights_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Verify manifest integrity: recipe files exist, bundled SHA-256 hashes match, and total size <= budget."""
    root_path = Path(root)
    m_path = Path(manifest_path)
    w_dir = Path(weights_dir) if weights_dir is not None else m_path.parent
    if not m_path.is_file():
        raise FileNotFoundError(f"Weight manifest not found: {m_path}")

    manifest = json.loads(m_path.read_text(encoding="utf-8"))
    if int(manifest.get("manifest_version", 0)) != 1:
        raise ValueError(f"Unsupported manifest_version: {manifest.get('manifest_version')!r}")

    budget = int(manifest.get("bundled_budget_bytes", MAX_BUNDLED_BYTES))
    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, dict) or not artifacts:
        raise ValueError("Manifest contains no artifacts")

    bundled_total = 0
    verified: list[str] = []
    for filename, entry in artifacts.items():
        if entry.get("filename") != filename:
            raise ValueError(f"Manifest key mismatch for {filename!r}: entry.filename={entry.get('filename')!r}")
        recipe_rel = entry.get("recipe")
        if not recipe_rel or not (root_path / recipe_rel).is_file():
            raise FileNotFoundError(f"Manifest entry {filename!r} references missing recipe: {recipe_rel!r}")
        if not isinstance(entry.get("base_checkpoints"), dict) or not entry["base_checkpoints"]:
            raise ValueError(f"Manifest entry {filename!r} missing base_checkpoints")

        if entry.get("storage") == "bundled":
            fp = w_dir / filename
            if not fp.is_file():
                raise FileNotFoundError(f"Bundled artifact missing on disk: {fp}")
            actual_size = fp.stat().st_size
            expected_size = int(entry.get("size_bytes") or 0)
            if actual_size != expected_size:
                raise ValueError(f"Size mismatch for {filename}: expected {expected_size}, got {actual_size}")
            actual_sha = sha256_file(fp)
            expected_sha = str(entry.get("sha256") or "")
            if actual_sha != expected_sha:
                raise ValueError(f"SHA-256 mismatch for {filename}: expected {expected_sha}, got {actual_sha}")
            bundled_total += actual_size
        verified.append(filename)

    if bundled_total > budget:
        raise ValueError(f"Total bundled weights ({bundled_total} bytes) exceed budget ({budget} bytes)")

    return {
        "ok": True,
        "manifest": str(m_path),
        "artifacts_verified": len(verified),
        "bundled_total_bytes": bundled_total,
        "bundled_budget_bytes": budget,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Package trained H3 weights and manage h3_continuity/weights/manifest.json.")
    parser.add_argument("--verify", action="store_true", help="Verify manifest hashes, recipes, and size budget")
    parser.add_argument("--config", help="YAML recipe path in configs/training/ for packaging an artifact")
    parser.add_argument("--artifact", help="Path to trained .safetensors file to package")
    parser.add_argument(
        "--metrics-json",
        help="Optional JSON file containing flat metrics or a full `evaluate` report with `manifest_metrics`",
    )
    parser.add_argument("--manifest", default=str(MANIFEST_PATH), help="Path to manifest.json")
    parser.add_argument("--copy-bundled", action="store_true", help="Copy bundled artifacts into h3_continuity/weights/")
    parser.add_argument(
        "--require-metrics",
        "--strict-metrics",
        dest="require_metrics",
        action="store_true",
        help="Fail with a non-zero exit code if the resolved metrics object is empty",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.verify:
        result = verify_manifest(args.manifest)
        print(json.dumps(result, indent=2))
        return 0

    if not args.config or not args.artifact:
        raise SystemExit("Specify --verify, or provide both --config and --artifact to package a weight file.")

    recipe = load_recipe(args.config)
    raw_metrics = json.loads(Path(args.metrics_json).read_text(encoding="utf-8")) if args.metrics_json else None
    metrics = extract_metrics_payload(raw_metrics)
    if not metrics and args.require_metrics:
        print(
            f"Error: refusing to package {recipe.artifact_filename!r} with empty metrics (--require-metrics).",
            file=sys.stderr,
        )
        return 1
    entry = package_artifact(
        recipe,
        args.artifact,
        manifest_path=args.manifest,
        metrics=metrics,
        copy_to_weights_dir=bool(args.copy_bundled),
        require_metrics=bool(args.require_metrics),
    )
    print(json.dumps(entry, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
