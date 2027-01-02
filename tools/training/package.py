"""Weight packaging, ComfyUI LoRA key validation, and versioned manifest management."""

from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import sys
import warnings
from pathlib import Path
from typing import Any

from h3_continuity.weights_manifest import (
    SHA256_HEX_RE as SHA256_HEX_RE,
    VALID_EXTERNAL_STATUS,
    sha256_file,
    verify_bundled_weight_entry,
    verify_external_weight_entry,
)
from tools.training import MANIFEST_PATH, REPO_ROOT
from tools.training.config import MAX_BUNDLED_BYTES, TrainingRecipe, load_recipe
from tools.training.gates import evaluate_regression_gate, find_non_finite_metric_items

COMFY_LORA_KEY_RE = re.compile(
    r"^diffusion_model\.blocks\.(\d+)\.attn\.([A-Za-z0-9_]+)\.(lora_down\.weight|lora_up\.weight|alpha)$"
)

# Attention projection (in_features, out_features) matching StandaloneDiTAttention in h3_standalone_models.py.
MINIMAX_H3_ATTENTION_PROJECTION_DIMS: dict[str, tuple[int, int]] = {
    "qkv_proj": (5376, 21504),
    "out_proj": (7168, 5376),
}


def _expected_lora_projection_dims(recipe: TrainingRecipe) -> dict[str, tuple[int, int]] | None:
    """Return expected ``{projection: (in_features, out_features)}`` for known DiT architectures, else ``None``."""
    if str(recipe.model.get("architecture", "")) != "MiniMaxH3Model":
        return None
    target_projs = recipe.model.get("target_projections")
    if target_projs is None:
        return dict(MINIMAX_H3_ATTENTION_PROJECTION_DIMS)
    dims = {
        str(proj): MINIMAX_H3_ATTENTION_PROJECTION_DIMS[str(proj)]
        for proj in target_projs
        if str(proj) in MINIMAX_H3_ATTENTION_PROJECTION_DIMS
    }
    return dims or None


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
    expected_alpha: float | None = None,
    expected_projection_dims: dict[str, tuple[int, int]] | None = None,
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
            alpha = keys_or_state[f"{prefix}.alpha"]
            if down.ndim != 2 or up.ndim != 2:
                raise ValueError(f"{prefix}: expected 2D LoRA weights, got {tuple(down.shape)} and {tuple(up.shape)}")
            if int(down.shape[0]) != int(up.shape[1]):
                raise ValueError(f"{prefix}: rank mismatch down={tuple(down.shape)} vs up={tuple(up.shape)}")
            rank = int(down.shape[0])
            ranks.add(rank)
            if expected_rank is not None and rank != int(expected_rank):
                raise ValueError(f"{prefix}: expected rank {expected_rank}, got {rank}")
            if getattr(alpha, "ndim", None) != 0:
                actual_shape = tuple(alpha.shape) if hasattr(alpha, "shape") else type(alpha).__name__
                raise ValueError(f"{prefix}: expected scalar (0-D) alpha tensor, got shape {actual_shape}")
            alpha_val = float(alpha.item())
            if not math.isfinite(alpha_val):
                raise ValueError(f"{prefix}: non-finite alpha value {alpha_val!r}")
            if expected_alpha is not None:
                expected_alpha_f = float(expected_alpha)
                if not (
                    math.isfinite(expected_alpha_f)
                    and math.isclose(alpha_val, expected_alpha_f, rel_tol=1e-6, abs_tol=1e-9)
                ):
                    raise ValueError(f"{prefix}: expected alpha {expected_alpha_f}, got {alpha_val}")
            if expected_projection_dims is not None and proj in expected_projection_dims:
                expected_in, expected_out = expected_projection_dims[proj]
                actual_in = int(down.shape[1])
                actual_out = int(up.shape[0])
                if actual_in != int(expected_in) or actual_out != int(expected_out):
                    raise ValueError(
                        f"{prefix}: expected projection dims (in={int(expected_in)}, out={int(expected_out)}), "
                        f"got (in={actual_in}, out={actual_out})"
                    )

    found_blocks = sorted({b for b, _ in grouped})
    found_projs = sorted({p for _, p in grouped})
    if expected_blocks is not None and found_blocks != sorted(int(b) for b in expected_blocks):
        raise ValueError(f"LoRA block mismatch: expected {sorted(expected_blocks)}, found {found_blocks}")
    if expected_projections is not None and found_projs != sorted(str(p) for p in expected_projections):
        raise ValueError(f"LoRA projection mismatch: expected {sorted(expected_projections)}, found {found_projs}")
    if expected_blocks is not None and expected_projections is not None:
        expected_pairs = {(int(b), str(p)) for b in expected_blocks for p in expected_projections}
        found_pairs = set(grouped.keys())
        if found_pairs != expected_pairs:
            missing_pairs = sorted(expected_pairs - found_pairs)
            unexpected_pairs = sorted(found_pairs - expected_pairs)
            details: list[str] = []
            if missing_pairs:
                details.append(f"missing {missing_pairs}")
            if unexpected_pairs:
                details.append(f"unexpected {unexpected_pairs}")
            raise ValueError(f"LoRA (block, projection) pair mismatch: {'; '.join(details)}")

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
    path.write_text(json.dumps(manifest, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return path


def _validate_bundled_budget(raw_budget: Any) -> int:
    """Validate and clamp bundled weight budget against ``MAX_BUNDLED_BYTES`` (5 MiB)."""
    if not isinstance(raw_budget, int) or isinstance(raw_budget, bool):
        raise ValueError(
            f"Invalid bundled_budget_bytes: {raw_budget!r}; expected positive integer <= {MAX_BUNDLED_BYTES}"
        )
    if raw_budget <= 0 or raw_budget > MAX_BUNDLED_BYTES:
        raise ValueError(
            f"Invalid bundled_budget_bytes: {raw_budget} (must be in 1..{MAX_BUNDLED_BYTES})"
        )
    return min(raw_budget, MAX_BUNDLED_BYTES)


def _validate_safetensors_filename(filename: Any, *, context: str = "artifact filename") -> str:
    """Enforce a flat, relative ``.safetensors`` basename with no path separators or traversal."""
    if not isinstance(filename, str):
        raise ValueError(f"Invalid {context}: expected string, got {type(filename).__name__}")
    if (
        not filename
        or filename in (".", "..")
        or "/" in filename
        or "\\" in filename
        or filename != Path(filename).name
        or not filename.endswith(".safetensors")
        or filename == ".safetensors"
    ):
        raise ValueError(
            f"Invalid {context} {filename!r}: must be a flat '.safetensors' basename without path separators"
        )
    return filename


def _resolve_contained_recipe_path(root_path: Path, recipe_rel: Any, *, filename: str) -> Path:
    """Validate that a manifest entry's recipe path is relative and resolves inside ``root_path``."""
    if recipe_rel is None or (isinstance(recipe_rel, str) and not recipe_rel.strip()):
        raise FileNotFoundError(f"Manifest entry {filename!r} references missing recipe: {recipe_rel!r}")
    if not isinstance(recipe_rel, str):
        raise ValueError(
            f"Manifest entry {filename!r} recipe path must be a string, got {type(recipe_rel).__name__}"
        )
    if "\\" in recipe_rel:
        raise ValueError(f"Manifest entry {filename!r} recipe path must use forward slashes: {recipe_rel!r}")
    rel_path = Path(recipe_rel)
    if rel_path.is_absolute() or recipe_rel.startswith("/") or bool(rel_path.drive):
        raise ValueError(f"Manifest entry {filename!r} recipe path must be relative: {recipe_rel!r}")
    resolved_root = root_path.resolve()
    resolved_candidate = (root_path / rel_path).resolve()
    if not resolved_candidate.is_relative_to(resolved_root):
        raise ValueError(
            f"Manifest entry {filename!r} recipe path escapes repository root: {recipe_rel!r}"
        )
    if not resolved_candidate.is_file():
        raise FileNotFoundError(f"Manifest entry {filename!r} references missing recipe: {recipe_rel!r}")
    return resolved_candidate


def _validate_manifest_root(
    manifest: Any,
    *,
    require_non_empty_artifacts: bool = False,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]], int]:
    """Validate manifest root structure, strict ``manifest_version == 1``, budget, and ``artifacts``."""
    if not isinstance(manifest, dict):
        raise ValueError(f"Manifest root must be a JSON object, got {type(manifest).__name__}")
    ver = manifest.get("manifest_version")
    if not isinstance(ver, int) or isinstance(ver, bool) or ver != 1:
        raise ValueError(f"Unsupported manifest_version: {ver!r} (expected integer 1)")
    budget = _validate_bundled_budget(manifest.get("bundled_budget_bytes", MAX_BUNDLED_BYTES))
    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, dict):
        raise ValueError(f"Manifest 'artifacts' must be a JSON object, got {type(artifacts).__name__}")
    if require_non_empty_artifacts and not artifacts:
        raise ValueError("Manifest contains no artifacts")
    for fname, entry in artifacts.items():
        if not isinstance(entry, dict):
            raise ValueError(f"Manifest entry {fname!r} must be a JSON object, got {type(entry).__name__}")
    return manifest, artifacts, budget


def _expected_lora_spec(recipe: TrainingRecipe) -> dict[str, Any]:
    return {
        "rank": int(recipe.model["lora_rank"]),
        "alpha": float(recipe.model.get("lora_alpha", recipe.model["lora_rank"])),
        "target_blocks": list(recipe.model["target_blocks"]),
        "target_projections": list(recipe.model["target_projections"]),
    }


def _validate_regression_gate_field(gate: Any, *, source_label: str) -> bool:
    """Validate a ``regression_gate`` JSON object and return True iff it was validly overridden."""
    if not isinstance(gate, dict):
        raise ValueError(
            f"Refusing to package: {source_label} 'regression_gate' must be a JSON object "
            f"(got {type(gate).__name__})"
        )
    checked = gate.get("checked")
    if not isinstance(checked, bool):
        raise ValueError(
            f"Refusing to package: {source_label} 'regression_gate.checked' must be a boolean "
            f"(got {checked!r})"
        )
    passed = gate.get("passed")
    overridden = gate.get("overridden")
    gate_overridden = checked is True and overridden is True
    if passed is not True and not gate_overridden:
        reasons = gate.get("reasons")
        reason_detail = (
            f": {'; '.join(str(r) for r in reasons)}"
            if isinstance(reasons, list) and reasons
            else ""
        )
        raise ValueError(
            f"Refusing to package: {source_label} failed regression gate "
            f"(checked={checked!r}, passed={passed!r}, overridden={overridden!r}){reason_detail}"
        )
    return gate_overridden


def _enforce_metrics_non_finite_and_gate(
    metrics_dict: dict[str, Any],
    *,
    source_label: str,
    kind: str | None = None,
    allow_regression: bool = False,
    used_train_split_fallback: bool = False,
    allow_after_only_pairs: bool = False,
) -> None:
    """Fail closed if ``metrics_dict`` contains non-finite values or fails the shared regression gate."""
    non_finite_items = find_non_finite_metric_items(metrics_dict)
    if non_finite_items:
        details = "; ".join(f"{path}={val}" for path, val in non_finite_items)
        raise ValueError(
            f"Refusing to package: {source_label} contains non-finite values: {details}"
        )
    recomputed_gate = evaluate_regression_gate(
        metrics_dict,
        kind=kind,
        allow_regression=allow_regression,
        packaging_requested=True,
        used_train_split_fallback=used_train_split_fallback,
        allow_after_only_pairs=allow_after_only_pairs,
    )
    if recomputed_gate["checked"] and not (recomputed_gate["passed"] or recomputed_gate["overridden"]):
        reasons = recomputed_gate.get("reasons") or []
        reason_detail = f": {'; '.join(str(r) for r in reasons)}" if reasons else ""
        raise ValueError(
            f"Refusing to package: {source_label} failed dataset regression gate{reason_detail}"
        )


def extract_metrics_payload(
    payload: dict[str, Any] | None,
    *,
    expected_recipe: str | None = None,
    expected_sha256: str | None = None,
    expected_kind: str | None = None,
) -> dict[str, Any]:
    """Normalize and validate a flat metrics dict, an ``evaluate.py`` report (``manifest_metrics`` or dataset ``summary``), or a ``train.py`` results JSON."""
    if payload is None:
        return {}
    if not isinstance(payload, dict):
        raise ValueError(f"Expected a JSON object for metrics, got {type(payload).__name__}")

    is_eval_report = any(
        key in payload
        for key in ("manifest_metrics", "invariants_passed", "passed", "sequence_benchmark", "dataset_evaluation")
    )
    is_train_results = not is_eval_report and "metrics" in payload

    if is_eval_report or is_train_results:
        gate_overridden = False
        if is_eval_report:
            if payload.get("passed") is not True:
                raise ValueError(
                    f"Refusing to package: evaluation report did not pass (passed={payload.get('passed')!r})"
                )
            if payload.get("invariants_passed") is not True:
                raise ValueError(
                    "Refusing to package: evaluation report failed or omitted invariants "
                    f"(invariants_passed={payload.get('invariants_passed')!r})"
                )
            if "sequence_benchmark" in payload:
                seq_bench = payload["sequence_benchmark"]
                if not isinstance(seq_bench, dict):
                    raise ValueError(
                        "Refusing to package: evaluation report 'sequence_benchmark' must be a JSON object "
                        f"(got {type(seq_bench).__name__})"
                    )
                gates = seq_bench.get("gates")
                if not isinstance(gates, dict):
                    raise ValueError(
                        "Refusing to package: evaluation report 'sequence_benchmark.gates' must be a JSON object "
                        f"(got {type(gates).__name__})"
                    )
                if gates.get("passed") is not True:
                    raise ValueError(
                        "Refusing to package: evaluation report sequence benchmark gates failed "
                        f"(passed={gates.get('passed')!r})"
                    )
            if "regression_gate" in payload:
                gate_overridden = _validate_regression_gate_field(
                    payload["regression_gate"],
                    source_label="evaluation report",
                )
            if "dataset_evaluation" in payload:
                ds_eval = payload["dataset_evaluation"]
                if not isinstance(ds_eval, dict):
                    raise ValueError(
                        "Refusing to package: evaluation report 'dataset_evaluation' must be a JSON object "
                        f"(got {type(ds_eval).__name__})"
                    )
                if expected_kind is not None and "kind" in ds_eval:
                    raw_ds_kind = ds_eval["kind"]
                    if not isinstance(raw_ds_kind, str) or raw_ds_kind.strip() != expected_kind:
                        raise ValueError(
                            "Evaluation report dataset_evaluation kind mismatch: "
                            f"expected {expected_kind!r}, got {raw_ds_kind!r}"
                        )
                if expected_recipe is not None and "recipe" in ds_eval:
                    raw_ds_recipe = ds_eval["recipe"]
                    if not isinstance(raw_ds_recipe, str) or raw_ds_recipe.strip() != expected_recipe:
                        raise ValueError(
                            "Evaluation report dataset_evaluation recipe mismatch: "
                            f"expected {expected_recipe!r}, got {raw_ds_recipe!r}"
                        )
                if expected_sha256 is not None and "sha256" in ds_eval:
                    raw_ds_sha = ds_eval["sha256"]
                    if (
                        not isinstance(raw_ds_sha, str)
                        or raw_ds_sha.strip().lower() != expected_sha256.strip().lower()
                    ):
                        raise ValueError(
                            "Evaluation report dataset_evaluation sha256 mismatch: "
                            f"expected {expected_sha256}, got {raw_ds_sha!r}"
                        )
                ds_gate_overridden = False
                if "regression_gate" in ds_eval:
                    ds_gate_overridden = _validate_regression_gate_field(
                        ds_eval["regression_gate"],
                        source_label="evaluation report dataset_evaluation",
                    )
                raw_summary = ds_eval.get("summary")
                if raw_summary is not None and not isinstance(raw_summary, dict):
                    raise ValueError(
                        "Refusing to package: evaluation report 'dataset_evaluation.summary' must be a JSON object "
                        f"(got {type(raw_summary).__name__})"
                    )
                eval_cfg = ds_eval.get("evaluation_config")
                if eval_cfg is not None and not isinstance(eval_cfg, dict):
                    raise ValueError(
                        "Refusing to package: evaluation report 'dataset_evaluation.evaluation_config' must be a JSON object "
                        f"(got {type(eval_cfg).__name__})"
                    )
                summary_dict = raw_summary or {}
                used_fallback = bool((eval_cfg or {}).get("used_train_split_fallback", False))
                ds_kind = (
                    ds_eval["kind"].strip()
                    if isinstance(ds_eval.get("kind"), str) and ds_eval["kind"].strip()
                    else (
                        payload["kind"].strip()
                        if isinstance(payload.get("kind"), str) and payload["kind"].strip()
                        else expected_kind
                    )
                )
                _enforce_metrics_non_finite_and_gate(
                    summary_dict,
                    source_label="evaluation report dataset_evaluation.summary",
                    kind=ds_kind,
                    allow_regression=gate_overridden or ds_gate_overridden,
                    used_train_split_fallback=used_fallback,
                )
            if "metrics" in payload and "manifest_metrics" not in payload:
                raise ValueError(
                    "Refusing to package: ambiguous payload mixes evaluation report keys with 'metrics' "
                    "without 'manifest_metrics'"
                )
        else:
            if not isinstance(payload["metrics"], dict):
                raise ValueError(
                    f"Expected 'metrics' in training results to be a JSON object, got {type(payload['metrics']).__name__}"
                )
            if "regression_gate" in payload:
                gate_overridden = _validate_regression_gate_field(
                    payload["regression_gate"],
                    source_label="training results",
                )
            train_kind = (
                payload["kind"].strip()
                if isinstance(payload.get("kind"), str) and payload["kind"].strip()
                else expected_kind
            )
            _enforce_metrics_non_finite_and_gate(
                payload["metrics"],
                source_label="training results metrics",
                kind=train_kind,
                allow_regression=gate_overridden,
            )

        payload_label = "Evaluation report" if is_eval_report else "Training results"
        if expected_kind is not None and "kind" in payload:
            raw_kind = payload["kind"]
            if not isinstance(raw_kind, str) or raw_kind.strip() != expected_kind:
                raise ValueError(
                    f"{payload_label} kind mismatch: expected {expected_kind!r}, got {raw_kind!r}"
                )
        if expected_recipe is not None:
            if "recipe" not in payload:
                raise ValueError(
                    f"{payload_label} missing 'recipe' provenance field (expected {expected_recipe!r})"
                )
            raw_recipe = payload["recipe"]
            if not isinstance(raw_recipe, str) or raw_recipe.strip() != expected_recipe:
                raise ValueError(
                    f"{payload_label} recipe mismatch: expected {expected_recipe!r}, got {raw_recipe!r}"
                )

        if expected_sha256 is not None:
            if "sha256" not in payload:
                raise ValueError(
                    f"{payload_label} missing 'sha256' provenance field (expected {expected_sha256})"
                )
            raw_sha = payload["sha256"]
            if not isinstance(raw_sha, str) or raw_sha.strip().lower() != expected_sha256.strip().lower():
                raise ValueError(
                    f"{payload_label} sha256 mismatch: expected {expected_sha256}, got {raw_sha!r}"
                )

        if "manifest_metrics" in payload:
            if not isinstance(payload["manifest_metrics"], dict):
                raise ValueError("Expected 'manifest_metrics' in evaluation report to be a JSON object")
            manifest_metrics = dict(payload["manifest_metrics"])
            if "dataset_evaluation" in payload:
                non_finite_items = find_non_finite_metric_items(manifest_metrics)
                if non_finite_items:
                    details = "; ".join(f"{path}={val}" for path, val in non_finite_items)
                    raise ValueError(
                        f"Refusing to package: evaluation report manifest_metrics contains non-finite values: {details}"
                    )
            else:
                mm_kind = (
                    payload["kind"].strip()
                    if isinstance(payload.get("kind"), str) and payload["kind"].strip()
                    else expected_kind
                )
                _enforce_metrics_non_finite_and_gate(
                    manifest_metrics,
                    source_label="evaluation report manifest_metrics",
                    kind=mm_kind,
                    allow_regression=gate_overridden,
                )
            return manifest_metrics
        if is_train_results:
            return dict(payload["metrics"])
        return {}

    is_dataset_summary = any(
        key in payload for key in ("summary", "kind", "dataset", "evaluation_config")
    )
    if is_dataset_summary:
        if "summary" not in payload or not isinstance(payload["summary"], dict):
            raise ValueError(
                "Refusing to package: dataset evaluation payload must contain a JSON object 'summary' "
                f"(got {type(payload.get('summary')).__name__ if 'summary' in payload else 'missing'})"
            )
        if expected_kind is not None:
            if "kind" not in payload:
                raise ValueError(
                    f"Dataset evaluation summary missing 'kind' provenance field (expected {expected_kind!r})"
                )
            raw_kind = payload["kind"]
            if not isinstance(raw_kind, str) or raw_kind.strip() != expected_kind:
                raise ValueError(
                    f"Dataset evaluation summary kind mismatch: expected {expected_kind!r}, got {raw_kind!r}"
                )
        if expected_recipe is not None:
            if "recipe" not in payload:
                raise ValueError(
                    f"Dataset evaluation summary missing 'recipe' provenance field (expected {expected_recipe!r})"
                )
            raw_recipe = payload["recipe"]
            if not isinstance(raw_recipe, str) or raw_recipe.strip() != expected_recipe:
                raise ValueError(
                    f"Dataset evaluation summary recipe mismatch: expected {expected_recipe!r}, got {raw_recipe!r}"
                )
        if expected_sha256 is not None:
            if "sha256" not in payload:
                raise ValueError(
                    f"Dataset evaluation summary missing 'sha256' provenance field (expected {expected_sha256})"
                )
            raw_sha = payload["sha256"]
            if not isinstance(raw_sha, str) or raw_sha.strip().lower() != expected_sha256.strip().lower():
                raise ValueError(
                    f"Dataset evaluation summary sha256 mismatch: expected {expected_sha256}, got {raw_sha!r}"
                )
        gate_overridden = False
        if "regression_gate" in payload:
            gate_overridden = _validate_regression_gate_field(
                payload["regression_gate"],
                source_label="dataset evaluation",
            )
        eval_cfg = payload.get("evaluation_config")
        if eval_cfg is not None and not isinstance(eval_cfg, dict):
            raise ValueError(
                "Refusing to package: dataset evaluation 'evaluation_config' must be a JSON object "
                f"(got {type(eval_cfg).__name__})"
            )
        used_fallback = bool((eval_cfg or {}).get("used_train_split_fallback", False))
        ds_summary_kind = (
            payload["kind"].strip()
            if isinstance(payload.get("kind"), str) and payload["kind"].strip()
            else expected_kind
        )
        _enforce_metrics_non_finite_and_gate(
            payload["summary"],
            source_label="dataset evaluation summary",
            kind=ds_summary_kind,
            allow_regression=gate_overridden,
            used_train_split_fallback=used_fallback,
        )
        return {
            str(k): v
            for k, v in payload["summary"].items()
            if isinstance(v, (int, float, bool)) and not (isinstance(v, float) and not math.isfinite(v))
        }

    stray_envelope_keys = [
        k
        for k in (
            "recipe",
            "sha256",
            "kind",
            "dataset",
            "summary",
            "metrics",
            "regression_gate",
            "evaluation_config",
        )
        if k in payload
    ]
    if stray_envelope_keys:
        raise ValueError(
            f"Unexpected provenance/envelope key(s) {stray_envelope_keys} in flat metrics payload; "
            "pass a full evaluation report, training results JSON, or dataset evaluation summary, "
            "or omit envelope keys from flat metrics"
        )

    _enforce_metrics_non_finite_and_gate(
        payload,
        source_label="flat metrics payload",
        kind=expected_kind,
        allow_regression=False,
        allow_after_only_pairs=True,
    )

    return dict(payload)


def _validate_state_dict_shapes(
    actual_sd: dict[str, Any],
    expected_sd: dict[str, Any],
    label: str,
) -> None:
    actual_keys = set(actual_sd.keys())
    expected_keys = set(expected_sd.keys())
    missing = sorted(expected_keys - actual_keys)
    unexpected = sorted(actual_keys - expected_keys)
    if missing or unexpected:
        parts = []
        if missing:
            parts.append(f"missing keys {missing[:5]}")
        if unexpected:
            parts.append(f"unexpected keys {unexpected[:5]}")
        raise ValueError(f"{label} state dict key mismatch: {'; '.join(parts)}")
    for key in sorted(expected_keys):
        actual_shape = tuple(actual_sd[key].shape)
        expected_shape = tuple(expected_sd[key].shape)
        if actual_shape != expected_shape:
            raise ValueError(
                f"{label} tensor shape mismatch for {key!r}: expected {expected_shape}, got {actual_shape}"
            )


def _validate_artifact_before_packaging(recipe: TrainingRecipe, src: Path) -> None:
    """Validate artifact loading, shapes, finiteness, and CPU invariants before copying or updating manifest."""
    import torch
    from safetensors.torch import load_file

    try:
        sd = load_file(str(src), device="cpu")
    except Exception as exc:
        raise ValueError(f"Failed to load safetensors artifact {src}: {exc}") from exc

    if not sd:
        raise ValueError(f"Artifact {src} contains no tensors")

    non_finite = [k for k, t in sd.items() if not bool(torch.isfinite(t).all())]
    if non_finite:
        raise ValueError(f"Non-finite values in {recipe.kind} tensors: {non_finite[:5]}")

    if recipe.kind == "dit_lora":
        expected_alpha = (
            float(recipe.model.get("lora_alpha", recipe.model["lora_rank"]))
            if "lora_alpha" in recipe.model or "lora_rank" in recipe.model
            else None
        )
        validate_comfyui_lora_keys(
            sd,
            expected_blocks=recipe.model.get("target_blocks"),
            expected_projections=recipe.model.get("target_projections"),
            expected_rank=recipe.model.get("lora_rank"),
            expected_alpha=expected_alpha,
            expected_projection_dims=_expected_lora_projection_dims(recipe),
        )
        return

    if recipe.kind == "vae_calibrator":
        from h3_continuity.learned_continuity import H3LatentRoundtripCalibrator, PhasePhotometricProjector
        from tools.training.evaluate import evaluate_artifact_cpu_invariants

        expected_proj_dim = int(recipe.model.get("projector_hidden_dim", 48))
        expected_cal_ch = int(recipe.model.get("calibrator_hidden_channels", 64))
        expected_sd: dict[str, Any] = {}
        for k, v in PhasePhotometricProjector(hidden_dim=expected_proj_dim).state_dict().items():
            expected_sd[f"photometric.{k}"] = v
        for k, v in H3LatentRoundtripCalibrator(hidden_channels=expected_cal_ch).state_dict().items():
            expected_sd[f"calibrator.{k}"] = v
        _validate_state_dict_shapes(sd, expected_sd, "vae_calibrator")

        try:
            report = evaluate_artifact_cpu_invariants(recipe, src)
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(f"vae_calibrator CPU invariant check failed: {exc}") from exc
        if not report.get("all_finite"):
            raise ValueError("vae_calibrator artifact failed CPU finiteness invariant")
        if not report.get("prefix_preserved"):
            raise ValueError("vae_calibrator artifact failed prefix preservation invariant")
        return

    if recipe.kind == "seam_adapter":
        from h3_continuity.learned_continuity import H3SeamTransitionAdapter, SEAM_WINDOW_TOKENS
        from tools.training.evaluate import evaluate_artifact_cpu_invariants

        expected_window = int(recipe.model.get("window_tokens", SEAM_WINDOW_TOKENS))
        expected_rank = int(recipe.model.get("rank_channels", 32))
        expected_sd = {
            f"seam_adapter.{k}": v
            for k, v in H3SeamTransitionAdapter(
                window_tokens=expected_window,
                rank_channels=expected_rank,
            ).state_dict().items()
        }
        _validate_state_dict_shapes(sd, expected_sd, "seam_adapter")

        try:
            report = evaluate_artifact_cpu_invariants(recipe, src)
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(f"seam_adapter CPU invariant check failed: {exc}") from exc
        if not report.get("all_finite"):
            raise ValueError("seam_adapter artifact failed CPU finiteness invariant")
        if float(report.get("max_carry_err", 1.0)) != 0.0:
            raise ValueError(
                f"seam_adapter artifact failed zero carry error invariant: max_carry_err={report.get('max_carry_err')}"
            )
        if float(report.get("max_ending_err", 1.0)) != 0.0:
            raise ValueError(
                f"seam_adapter artifact failed zero ending error invariant: max_ending_err={report.get('max_ending_err')}"
            )
        return

    raise ValueError(f"Unsupported recipe kind: {recipe.kind!r}")


def package_artifact(
    recipe: TrainingRecipe,
    artifact_path: str | Path,
    *,
    manifest_path: str | Path = MANIFEST_PATH,
    weights_dir: str | Path | None = None,
    metrics: dict[str, Any] | None = None,
    copy_to_weights_dir: bool = False,
    root: str | Path = REPO_ROOT,
    require_metrics: bool = False,
    download_url: str | None = None,
    external_status: str | None = None,
) -> dict[str, Any]:
    """Validate a trained ``.safetensors`` artifact and record its SHA-256 + recipe metadata in ``manifest.json``."""
    artifact_filename = _validate_safetensors_filename(recipe.artifact_filename, context="recipe artifact filename")
    src = Path(artifact_path)
    if not src.is_file():
        raise FileNotFoundError(f"Artifact file not found: {src}")
    if src.suffix != ".safetensors":
        raise ValueError(f"Expected a .safetensors file, got {src}")

    size_bytes = src.stat().st_size
    digest = sha256_file(src)

    resolved_metrics = extract_metrics_payload(
        metrics,
        expected_recipe=recipe.name,
        expected_sha256=digest,
        expected_kind=recipe.kind,
    )
    if not resolved_metrics:
        msg = (
            f"Packaging artifact {recipe.artifact_filename!r} with an empty metrics object. "
            "Run `python -m tools.training evaluate` with --dataset and/or --sequence and pass --metrics-json."
        )
        if require_metrics:
            raise ValueError(msg)
        warnings.warn(msg, UserWarning, stacklevel=2)

    resolved_url: str | None = None
    resolved_status: str | None = None
    if recipe.storage == "external":
        resolved_url = download_url if download_url is not None else recipe.artifact.get("download_url")
        if resolved_url is not None:
            resolved_url = str(resolved_url).strip() or None
        resolved_status = external_status if external_status is not None else ("published" if resolved_url else "unpublished")
        if resolved_status not in VALID_EXTERNAL_STATUS:
            raise ValueError(
                f"Invalid external_status {resolved_status!r}; expected one of {sorted(VALID_EXTERNAL_STATUS)}"
            )
        if resolved_status == "published" and not resolved_url:
            raise ValueError(
                f"External artifact {recipe.artifact_filename!r} cannot be marked 'published' without a non-empty download_url"
            )

    _validate_artifact_before_packaging(recipe, src)

    manifest = load_manifest(manifest_path)
    manifest, artifacts, budget = _validate_manifest_root(manifest, require_non_empty_artifacts=False)
    manifest["bundled_budget_bytes"] = budget

    if recipe.storage == "bundled":
        other_bundled = 0
        for fname, existing_entry in artifacts.items():
            if fname != artifact_filename and existing_entry.get("storage") == "bundled":
                raw_size = existing_entry.get("size_bytes")
                if not isinstance(raw_size, int) or isinstance(raw_size, bool) or raw_size < 0:
                    raise ValueError(f"Manifest entry {fname!r} has invalid size_bytes: {raw_size!r}")
                other_bundled += raw_size
        if other_bundled + size_bytes > budget:
            raise ValueError(
                f"Bundled weights budget exceeded: {other_bundled + size_bytes} bytes > {budget} bytes. "
                "Set artifact.storage: external for large custom LoRAs."
            )

    if copy_to_weights_dir and recipe.storage == "bundled":
        w_dir_path = Path(weights_dir) if weights_dir is not None else Path(manifest_path).parent
        w_dir_path.mkdir(parents=True, exist_ok=True)
        dst = w_dir_path / artifact_filename
        if dst.is_symlink():
            raise ValueError(f"Refusing to overwrite symlink in weights_dir: {dst}")
        if not dst.resolve().is_relative_to(w_dir_path.resolve()):
            raise ValueError(f"Destination artifact escapes weights_dir: {dst}")
        if src.resolve() != dst.resolve():
            shutil.copy2(src, dst)

    recipe_rel = (
        str(recipe.source_path.resolve().relative_to(Path(root).resolve())).replace("\\", "/")
        if recipe.source_path is not None and recipe.source_path.resolve().is_relative_to(Path(root).resolve())
        else f"configs/training/{recipe.name}.yaml"
    )

    entry: dict[str, Any] = {
        "filename": artifact_filename,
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
    if recipe.storage == "external":
        entry["external_status"] = resolved_status
        entry["download_url"] = resolved_url
    if recipe.artifact.get("storage_note"):
        entry["storage_note"] = str(recipe.artifact["storage_note"])
    if recipe.kind == "dit_lora":
        entry["lora_spec"] = _expected_lora_spec(recipe)

    artifacts[artifact_filename] = entry
    save_manifest(manifest, manifest_path)
    return entry


def verify_manifest(
    manifest_path: str | Path = MANIFEST_PATH,
    *,
    root: str | Path = REPO_ROOT,
    weights_dir: str | Path | None = None,
    external_dir: str | Path | None = None,
    strict_external: bool = False,
) -> dict[str, Any]:
    """Verify manifest integrity: recipe files exist, bundled SHA-256 hashes match, external status is valid, and total size <= budget."""
    root_path = Path(root)
    m_path = Path(manifest_path)
    w_dir = Path(weights_dir) if weights_dir is not None else m_path.parent
    ext_dir = Path(external_dir) if external_dir is not None else None
    if ext_dir is not None and not ext_dir.is_dir():
        raise FileNotFoundError(f"External weights directory not found: {ext_dir}")
    if not m_path.is_file():
        raise FileNotFoundError(f"Weight manifest not found: {m_path}")

    raw_manifest = json.loads(m_path.read_text(encoding="utf-8"))
    _, artifacts, budget = _validate_manifest_root(raw_manifest, require_non_empty_artifacts=True)

    bundled_total = 0
    bundled_verified: list[str] = []
    external_verified: list[str] = []
    external_locally_verified: list[str] = []
    external_metadata_only: list[str] = []
    external_unpublished: list[str] = []
    resolved_w_dir = w_dir.resolve() if w_dir.exists() else None

    for filename, entry in artifacts.items():
        _validate_safetensors_filename(filename, context="manifest artifact key")
        if entry.get("filename") != filename:
            raise ValueError(f"Manifest key mismatch for {filename!r}: entry.filename={entry.get('filename')!r}")
        recipe_rel = entry.get("recipe")
        recipe_path = _resolve_contained_recipe_path(root_path, recipe_rel, filename=filename)
        if not isinstance(entry.get("base_checkpoints"), dict) or not entry["base_checkpoints"]:
            raise ValueError(f"Manifest entry {filename!r} missing base_checkpoints")

        recipe = load_recipe(recipe_path)
        _validate_safetensors_filename(recipe.artifact_filename, context="recipe artifact filename")
        expected_version = str(recipe.artifact.get("version", "v1"))
        expected_loader = str(recipe.artifact.get("comfyui_loader", "learned_continuity"))
        expected_nodes = list(recipe.artifact.get("compatible_nodes", []))
        expected_checkpoints = dict(recipe.base_checkpoints)
        parity_checks: list[tuple[str, Any, Any]] = [
            ("filename", entry.get("filename"), recipe.artifact_filename),
            ("version", entry.get("version"), expected_version),
            ("kind", entry.get("kind"), recipe.kind),
            ("storage", entry.get("storage"), recipe.storage),
            ("comfyui_loader", entry.get("comfyui_loader"), expected_loader),
            ("compatible_nodes", entry.get("compatible_nodes"), expected_nodes),
            ("base_checkpoints", entry.get("base_checkpoints"), expected_checkpoints),
        ]
        if recipe.kind == "dit_lora":
            parity_checks.append(("lora_spec", entry.get("lora_spec"), _expected_lora_spec(recipe)))
        for field_name, actual_val, expected_val in parity_checks:
            if actual_val != expected_val:
                raise ValueError(
                    f"Manifest entry {filename!r} drifted from recipe {recipe_rel!r} on '{field_name}': "
                    f"manifest={actual_val!r}, recipe={expected_val!r}"
                )

        storage = entry.get("storage")
        if storage == "bundled":
            bundled_result = verify_bundled_weight_entry(
                filename,
                entry,
                weights_dir=w_dir,
                resolved_weights_dir=resolved_w_dir,
            )
            bundled_total += int(bundled_result["size_bytes"])
            bundled_verified.append(filename)
        elif storage == "external":
            local_ext_fp = (ext_dir / filename) if ext_dir is not None else None
            ext_result = verify_external_weight_entry(
                filename,
                entry,
                local_path=local_ext_fp if (local_ext_fp is not None and local_ext_fp.is_file()) else None,
                external_dir=ext_dir,
                recipe_rel=recipe_rel,
                allow_unpublished=not strict_external,
                strict_external=strict_external,
                default_unpublished=False,
                require_manifest_hash_for_local=True,
                raise_on_missing_published=True,
            )
            if ext_result["local_verified"]:
                external_locally_verified.append(filename)
            if ext_result["external_status"] == "published":
                external_verified.append(filename)
                if not ext_result["local_verified"]:
                    external_metadata_only.append(filename)
            else:
                external_unpublished.append(filename)
        else:
            raise ValueError(f"Manifest entry {filename!r} has unsupported storage: {storage!r}")

    if w_dir.is_dir():
        declared_bundled = set(bundled_verified)
        symlinks_found: list[str] = []
        untracked: list[str] = []
        for p in w_dir.rglob("*"):
            rel = p.relative_to(w_dir).as_posix()
            if p.is_symlink():
                symlinks_found.append(rel)
            elif p.is_file() and p.suffix.lower() == ".safetensors" and rel not in declared_bundled:
                untracked.append(rel)
        if symlinks_found:
            raise ValueError(
                f"Symlink(s) not allowed in weights directory {w_dir}: {sorted(symlinks_found)}"
            )
        if untracked:
            raise ValueError(
                f"Untracked .safetensors file(s) in {w_dir}: {sorted(untracked)}. "
                "Every .safetensors file in the weights directory must be declared as a 'bundled' entry in manifest.json."
            )

    if bundled_total > budget:
        raise ValueError(f"Total bundled weights ({bundled_total} bytes) exceed budget ({budget} bytes)")

    return {
        "ok": True,
        "manifest": str(m_path),
        "bundled_verified": bundled_verified,
        "external_verified": external_verified,
        "external_locally_verified": external_locally_verified,
        "external_metadata_only": external_metadata_only,
        "external_unpublished": external_unpublished,
        "bundled_verified_count": len(bundled_verified),
        "external_verified_count": len(external_verified),
        "external_locally_verified_count": len(external_locally_verified),
        "external_unpublished_count": len(external_unpublished),
        "artifacts_verified": len(bundled_verified) + len(external_verified),
        "bundled_total_bytes": bundled_total,
        "bundled_budget_bytes": budget,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Package trained H3 weights and manage h3_continuity/weights/manifest.json.")
    parser.add_argument("--verify", action="store_true", help="Verify manifest hashes, recipes, and size budget")
    parser.add_argument("--external-dir", help="Optional local directory containing external weight files to verify")
    parser.add_argument(
        "--strict-external",
        action="store_true",
        help="Fail manifest verification if any external artifact is unpublished",
    )
    parser.add_argument("--config", help="YAML recipe path in configs/training/ for packaging an artifact")
    parser.add_argument("--artifact", help="Path to trained .safetensors file to package")
    parser.add_argument(
        "--metrics-json",
        help="Optional JSON file containing flat metrics or a full `evaluate` report with `manifest_metrics`",
    )
    parser.add_argument("--manifest", default=str(MANIFEST_PATH), help="Path to manifest.json")
    parser.add_argument(
        "--weights-dir",
        default=None,
        help="Optional directory for bundled weight files (defaults to the directory containing --manifest)",
    )
    parser.add_argument(
        "--copy-bundled",
        action="store_true",
        help="Copy bundled artifacts into the --manifest directory (or --weights-dir when specified)",
    )
    parser.add_argument(
        "--require-metrics",
        "--strict-metrics",
        dest="require_metrics",
        action="store_true",
        help="Fail with a non-zero exit code if the resolved metrics object is empty",
    )
    parser.add_argument("--download-url", help="Optional download URL for external artifacts")
    parser.add_argument(
        "--external-status",
        choices=sorted(VALID_EXTERNAL_STATUS),
        default=None,
        help="Publication status for external artifacts ('published' requires --download-url; 'unpublished' for local/unreleased)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.verify:
        try:
            result = verify_manifest(
                args.manifest,
                weights_dir=args.weights_dir,
                external_dir=args.external_dir,
                strict_external=bool(args.strict_external),
            )
        except (ValueError, FileNotFoundError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        print(json.dumps(result, indent=2))
        return 0

    if not args.config or not args.artifact:
        raise SystemExit("Specify --verify, or provide both --config and --artifact to package a weight file.")

    try:
        recipe = load_recipe(args.config)
        raw_metrics = json.loads(Path(args.metrics_json).read_text(encoding="utf-8")) if args.metrics_json else None
        entry = package_artifact(
            recipe,
            args.artifact,
            manifest_path=args.manifest,
            weights_dir=args.weights_dir,
            metrics=raw_metrics,
            copy_to_weights_dir=bool(args.copy_bundled),
            require_metrics=bool(args.require_metrics),
            download_url=args.download_url,
            external_status=args.external_status,
        )
    except (ValueError, FileNotFoundError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(entry, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
