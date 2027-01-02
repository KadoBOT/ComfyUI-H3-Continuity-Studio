"""Pure-stdlib offline guardrail verifying visual memory and Continuity Preflight
documentation stays in sync with live runtime definitions."""

import ast
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TIMELINE_PY = ROOT / "h3_continuity" / "timeline.py"
PREFLIGHT_PY = ROOT / "h3_continuity" / "continuity_preflight.py"
PREFLIGHT_MJS = ROOT / "web" / "h3c_continuity_preflight.mjs"
MKDOCS_YML = ROOT / "mkdocs.yml"

VISUAL_MEMORY_DOC = ROOT / "guide" / "continuity" / "visual-memory.md"
PREFLIGHT_DOC = ROOT / "guide" / "continuity" / "preflight.md"
CONTINUITY_INDEX_DOC = ROOT / "guide" / "continuity" / "index.md"
CONTINUITY_CHECK_DOC = ROOT / "guide" / "continuity" / "check.md"
TIMELINE_DOC = ROOT / "guide" / "build" / "timeline.md"

def _extract_js_preflight_controls(path: Path) -> list[str]:
    """Extract the four Batch Render preflight control labels from web/h3c_continuity_preflight.mjs."""
    text = path.read_text(encoding="utf-8")
    rel = path.relative_to(ROOT).as_posix()

    def _button_label(var_name: str) -> str:
        match = re.search(
            rf"const\s+{re.escape(var_name)}\s*=\s*el\(\s*['\"]button['\"]\s*,\s*['\"][^'\"]*['\"]\s*,\s*['\"]([^'\"]+)['\"]\s*\)",
            text,
        )
        if not match:
            raise AssertionError(f"Could not find button label for {var_name!r} in {rel}")
        return match.group(1)

    auto_fix_label = _button_label("autoFixBtn")
    upstream_initial_label = _button_label("upstreamToggleBtn")
    toggle_match = re.search(
        r"upstreamToggleBtn\.textContent\s*=\s*`([^$`]+)\$\{[^}]*\?\s*['\"]([^'\"]+)['\"]\s*:\s*['\"]([^'\"]+)['\"]\}`",
        text,
    )
    if not toggle_match:
        raise AssertionError(f"Could not find upstreamToggleBtn On/Off toggle template in {rel}")
    prefix, on_state, off_state = toggle_match.groups()
    if upstream_initial_label != f"{prefix}{on_state}":
        raise AssertionError(
            f"upstreamToggleBtn initial label {upstream_initial_label!r} does not match "
            f"toggle template {prefix + on_state!r} in {rel}"
        )
    upstream_doc_label = f"{prefix}{on_state}/{off_state}"
    undo_label = _button_label("undoBtn")
    queue_anyway_label = _button_label("queueAnywayBtn")

    return [auto_fix_label, upstream_doc_label, undo_label, queue_anyway_label]


def _extract_module_literal(path: Path, name: str):
    """Extract a top-level literal assignment via AST without importing runtime dependencies."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                if isinstance(target, ast.Name) and target.id == name:
                    return ast.literal_eval(stmt.value)
        elif isinstance(stmt, ast.AnnAssign):
            if isinstance(stmt.target, ast.Name) and stmt.target.id == name and stmt.value is not None:
                return ast.literal_eval(stmt.value)
    raise AssertionError(f"Could not find top-level literal {name!r} in {path.relative_to(ROOT).as_posix()}")


def _extract_js_badge_labels(path: Path) -> dict[str, str]:
    """Extract KIND_BADGE_LABELS object entries from web/h3c_continuity_preflight.mjs."""
    text = path.read_text(encoding="utf-8")
    match = re.search(r"const\s+KIND_BADGE_LABELS\s*=\s*\{(?P<body>[^}]+)\}", text, re.DOTALL)
    if not match:
        raise AssertionError(f"Could not find KIND_BADGE_LABELS in {path.relative_to(ROOT).as_posix()}")
    labels: dict[str, str] = {}
    for entry in re.finditer(r"([A-Za-z0-9_]+)\s*:\s*['\"]([^'\"]+)['\"]", match.group("body")):
        labels[entry.group(1)] = entry.group(2)
    return labels


def _find_missing_tokens(doc_text: str, tokens: list[str]) -> list[str]:
    """Return any token not mentioned as an identifier in `doc_text`."""
    missing: list[str] = []
    for token in tokens:
        pattern = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(token)}(?![A-Za-z0-9_])")
        if not pattern.search(doc_text):
            missing.append(token)
    return missing


def _rel(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


class ContinuityDocsParityTest(unittest.TestCase):
    def test_visual_memory_doc_covers_all_live_memory_modes(self):
        self.assertTrue(TIMELINE_PY.is_file(), f"{_rel(TIMELINE_PY)} must exist")
        self.assertTrue(VISUAL_MEMORY_DOC.is_file(), f"{_rel(VISUAL_MEMORY_DOC)} must exist")

        modes = list(_extract_module_literal(TIMELINE_PY, "MEMORY_MODES"))
        self.assertTrue(modes, "MEMORY_MODES in h3_continuity/timeline.py must be non-empty")

        doc_text = VISUAL_MEMORY_DOC.read_text(encoding="utf-8")
        missing = _find_missing_tokens(doc_text, modes)
        self.assertEqual(
            missing,
            [],
            f"{_rel(VISUAL_MEMORY_DOC)} is missing live visual memory mode(s) from MEMORY_MODES: {missing}.",
        )
        self.assertIn(
            "## The six modes",
            doc_text,
            f"{_rel(VISUAL_MEMORY_DOC)} should use the '## The six modes' heading.",
        )
        self.assertIn(
            "h3_timeline_edit",
            doc_text,
            f"{_rel(VISUAL_MEMORY_DOC)} should note MCP configuration for framepack via h3_timeline_edit.",
        )

    def test_preflight_doc_covers_all_rule_order_warning_kinds_and_ui_controls(self):
        self.assertTrue(PREFLIGHT_PY.is_file(), f"{_rel(PREFLIGHT_PY)} must exist")
        self.assertTrue(PREFLIGHT_MJS.is_file(), f"{_rel(PREFLIGHT_MJS)} must exist")
        self.assertTrue(PREFLIGHT_DOC.is_file(), f"{_rel(PREFLIGHT_DOC)} must exist")

        rule_order = _extract_module_literal(PREFLIGHT_PY, "_RULE_ORDER")
        self.assertIsInstance(rule_order, dict, "_RULE_ORDER must be a dict")
        rules = list(rule_order.keys())
        self.assertTrue(rules, "_RULE_ORDER in h3_continuity/continuity_preflight.py must be non-empty")

        doc_text = PREFLIGHT_DOC.read_text(encoding="utf-8")
        missing_rules = _find_missing_tokens(doc_text, rules)
        self.assertEqual(
            missing_rules,
            [],
            f"{_rel(PREFLIGHT_DOC)} is missing preflight warning kind(s) from _RULE_ORDER: {missing_rules}.",
        )

        badge_labels = _extract_js_badge_labels(PREFLIGHT_MJS)
        self.assertEqual(
            set(badge_labels.keys()),
            set(rules),
            "KIND_BADGE_LABELS in web/h3c_continuity_preflight.mjs must match _RULE_ORDER keys.",
        )
        missing_badges = [
            f"{kind} ({label})"
            for kind, label in badge_labels.items()
            if label not in doc_text
        ]
        self.assertEqual(
            missing_badges,
            [],
            f"{_rel(PREFLIGHT_DOC)} is missing UI badge label(s): {missing_badges}.",
        )

        js_controls = _extract_js_preflight_controls(PREFLIGHT_MJS)
        self.assertEqual(len(js_controls), 4, "Expected 4 Batch Render preflight controls in web/h3c_continuity_preflight.mjs")
        missing_controls = [ctrl for ctrl in js_controls if ctrl not in doc_text]
        self.assertEqual(
            missing_controls,
            [],
            f"{_rel(PREFLIGHT_DOC)} is missing Batch Render preflight control(s) from {_rel(PREFLIGHT_MJS)}: {missing_controls}.",
        )

    def test_preflight_doc_is_registered_in_mkdocs_and_cross_linked(self):
        mkdocs_text = MKDOCS_YML.read_text(encoding="utf-8")
        self.assertIn(
            "Continuity preflight: continuity/preflight.md",
            mkdocs_text,
            f"{_rel(MKDOCS_YML)} must register 'Continuity preflight: continuity/preflight.md'.",
        )
        self.assertIn(
            "(preflight.md)",
            CONTINUITY_INDEX_DOC.read_text(encoding="utf-8"),
            f"{_rel(CONTINUITY_INDEX_DOC)} must link to preflight.md.",
        )
        self.assertIn(
            "(preflight.md)",
            CONTINUITY_CHECK_DOC.read_text(encoding="utf-8"),
            f"{_rel(CONTINUITY_CHECK_DOC)} must link to preflight.md.",
        )
        self.assertIn(
            "(../continuity/preflight.md)",
            TIMELINE_DOC.read_text(encoding="utf-8"),
            f"{_rel(TIMELINE_DOC)} must link to ../continuity/preflight.md.",
        )

    def test_missing_token_detector_flags_undocumented_modes_and_rules(self):
        self.assertEqual(
            _find_missing_tokens("Supported modes: `off`, `scene`.", ["off", "scene", "framepack"]),
            ["framepack"],
        )
        self.assertEqual(
            _find_missing_tokens("Rules: `timing_grid_conflict`.", ["timing_grid_conflict", "new_undocumented_rule"]),
            ["new_undocumented_rule"],
        )


if __name__ == "__main__":
    unittest.main()
