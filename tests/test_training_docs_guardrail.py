"""Pure-stdlib guardrail ensuring training, smoke, and dataset export docs stay in
sync with CLI gate flags, per-kind gate profiles, implicit smoke weights, and
the Studio Export dataset dialog."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from h3_continuity.benchmark_gates import _CLI_GATE_FLAGS
from tools.training.gates import GATE_PROFILES

ROOT = Path(__file__).resolve().parent.parent

TRAINING_README = ROOT / "tools" / "training" / "README.md"
TRAINING_GUIDE = ROOT / "guide" / "continuity" / "training-and-weights.md"
PROJECTS_GUIDE = ROOT / "guide" / "output" / "full-video-and-projects.md"

EXTRA_UPPER_SLOPE_GATE_KEYS = (
    "max_lightness_slope",
    "max_saturation_slope",
    "max_texture_slope",
)

IMPLICIT_SMOKE_WEIGHT_TOKENS = (
    "implicit",
    "graph_patches",
    "$select:",
)

LINEAGE_PARENT_LABEL = "Include parent clips for continuation pairs (even if filtered out)"


def _rel(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def _contains_token(text: str, token: str) -> bool:
    return bool(
        re.search(
            rf"(?<![A-Za-z0-9_-]){re.escape(token)}(?![A-Za-z0-9_-])",
            text,
        )
    )


class TrainingDocsGuardrailTest(unittest.TestCase):
    def test_training_readme_documents_every_cli_gate_flag(self):
        self.assertTrue(TRAINING_README.is_file(), f"{_rel(TRAINING_README)} must exist")
        readme_text = TRAINING_README.read_text(encoding="utf-8")

        missing_flags = [
            flag
            for flag, _dest, _help in _CLI_GATE_FLAGS
            if not _contains_token(readme_text, flag)
        ]
        self.assertEqual(
            missing_flags,
            [],
            f"{_rel(TRAINING_README)} is missing CLI gate flag(s) registered in "
            f"h3_continuity/benchmark_gates.py: {missing_flags}.",
        )

    def test_training_readme_documents_slope_targets_and_extra_slope_keys(self):
        readme_text = TRAINING_README.read_text(encoding="utf-8")

        missing_keys = [
            key
            for key in EXTRA_UPPER_SLOPE_GATE_KEYS
            if not _contains_token(readme_text, key)
        ]
        self.assertEqual(
            missing_keys,
            [],
            f"{_rel(TRAINING_README)} is missing upper-bound slope gate key(s): {missing_keys}.",
        )
        self.assertIn(
            "slope:<name>",
            readme_text,
            f"{_rel(TRAINING_README)} must document slope:<name> target syntax.",
        )
        self.assertIn(
            "<name>_slope",
            readme_text,
            f"{_rel(TRAINING_README)} must document <name>_slope target syntax.",
        )

    def test_training_docs_cover_all_gate_profiles_and_non_overridable_invariants(self):
        self.assertTrue(TRAINING_README.is_file(), f"{_rel(TRAINING_README)} must exist")
        self.assertTrue(TRAINING_GUIDE.is_file(), f"{_rel(TRAINING_GUIDE)} must exist")
        readme_text = TRAINING_README.read_text(encoding="utf-8")
        guide_text = TRAINING_GUIDE.read_text(encoding="utf-8")

        missing_readme_profiles: list[str] = []
        missing_guide_profiles: list[str] = []
        missing_readme_pairs: list[str] = []
        missing_readme_invariants: list[str] = []
        missing_guide_invariants: list[str] = []

        for kind, profile in GATE_PROFILES.items():
            if not _contains_token(readme_text, kind):
                missing_readme_profiles.append(kind)
            if not _contains_token(guide_text, kind):
                missing_guide_profiles.append(kind)

            for pair_rule in profile.pair_rules:
                if not _contains_token(readme_text, pair_rule.key):
                    missing_readme_pairs.append(f"{kind}:{pair_rule.key}")

            for inv_rule in profile.invariant_rules:
                if inv_rule.non_overridable:
                    if not _contains_token(readme_text, inv_rule.key):
                        missing_readme_invariants.append(f"{kind}:{inv_rule.key}")
                    if not _contains_token(guide_text, inv_rule.key):
                        missing_guide_invariants.append(f"{kind}:{inv_rule.key}")

        self.assertEqual(
            missing_readme_profiles,
            [],
            f"{_rel(TRAINING_README)} is missing GATE_PROFILES kind(s): {missing_readme_profiles}.",
        )
        self.assertEqual(
            missing_guide_profiles,
            [],
            f"{_rel(TRAINING_GUIDE)} is missing GATE_PROFILES kind(s): {missing_guide_profiles}.",
        )
        self.assertEqual(
            missing_readme_pairs,
            [],
            f"{_rel(TRAINING_README)} is missing GATE_PROFILES pair rule key(s): {missing_readme_pairs}.",
        )
        self.assertEqual(
            missing_readme_invariants,
            [],
            f"{_rel(TRAINING_README)} is missing non-overridable invariant key(s): {missing_readme_invariants}.",
        )
        self.assertEqual(
            missing_guide_invariants,
            [],
            f"{_rel(TRAINING_GUIDE)} is missing non-overridable invariant key(s): {missing_guide_invariants}.",
        )

    def test_training_docs_cover_implicit_smoke_weight_resolution(self):
        for doc_path in (TRAINING_README, TRAINING_GUIDE):
            self.assertTrue(doc_path.is_file(), f"{_rel(doc_path)} must exist")
            text = doc_path.read_text(encoding="utf-8")
            text_lower = text.lower()
            missing = [
                token
                for token in IMPLICIT_SMOKE_WEIGHT_TOKENS
                if token.lower() not in text_lower
            ]
            self.assertEqual(
                missing,
                [],
                f"{_rel(doc_path)} must document implicit bundled continuity weight "
                f"resolution in tools/smoke.py --check-weights (missing: {missing}).",
            )

    def test_user_guides_cover_studio_dataset_export_and_lineage_parents(self):
        for doc_path in (PROJECTS_GUIDE, TRAINING_GUIDE):
            self.assertTrue(doc_path.is_file(), f"{_rel(doc_path)} must exist")
            text = doc_path.read_text(encoding="utf-8")
            self.assertIn(
                "include_lineage_parents",
                text,
                f"{_rel(doc_path)} must document include_lineage_parents for Studio Export dataset.",
            )
            self.assertIn(
                LINEAGE_PARENT_LABEL,
                text,
                f"{_rel(doc_path)} must document the '{LINEAGE_PARENT_LABEL}' checkbox.",
            )
            self.assertIn(
                "Continuation clips only",
                text,
                f"{_rel(doc_path)} must document the 'Continuation clips only' checkbox.",
            )


if __name__ == "__main__":
    unittest.main()
