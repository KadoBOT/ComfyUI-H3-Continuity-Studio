"""Native PyTorch training, evaluation, and packaging suite for MiniMax H3 continuity weights."""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIGS_DIR = REPO_ROOT / "configs" / "training"
WEIGHTS_DIR = REPO_ROOT / "h3_continuity" / "weights"
MANIFEST_PATH = WEIGHTS_DIR / "manifest.json"

__all__ = ["REPO_ROOT", "CONFIGS_DIR", "WEIGHTS_DIR", "MANIFEST_PATH"]
