"""Pure-stdlib offline guardrail ensuring security/path/upload limits stay in sync with docs.

Runs anywhere using only Python stdlib (`ast`, `re`, `pathlib`, `unittest`) without importing
ComfyUI, `torch`, `folder_paths`, or `av`.
"""

from __future__ import annotations

import ast
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ROUTES_PATH = ROOT / "h3_continuity" / "routes.py"
CONTINUITY_RESOLUTION_PATH = ROOT / "h3_continuity" / "continuity_resolution.py"
MKDOCS_PATH = ROOT / "mkdocs.yml"

SECURITY_DOC = ROOT / "guide" / "reference" / "security-and-limits.md"
NODES_DOC = ROOT / "guide" / "reference" / "nodes.md"
LONG_CHAINS_DOC = ROOT / "guide" / "continuity" / "long-chains.md"
VIDEO_EDITING_DOC = ROOT / "guide" / "build" / "video-editing.md"
TROUBLESHOOTING_DOC = ROOT / "guide" / "reference" / "troubleshooting.md"
API_DOC = ROOT / "guide" / "automation" / "api.md"
MCP_DOC = ROOT / "docs" / "MCP.md"
TRAINING_README = ROOT / "tools" / "training" / "README.md"

CROSS_LINKED_GUIDES = (
    NODES_DOC,
    LONG_CHAINS_DOC,
    VIDEO_EDITING_DOC,
    TROUBLESHOOTING_DOC,
    API_DOC,
    TRAINING_README,
)

UPLOAD_LIMIT_DOCS = (
    API_DOC,
    VIDEO_EDITING_DOC,
    TROUBLESHOOTING_DOC,
)


def _eval_int_expr(node: ast.AST) -> int | None:
    """Safely evaluate a constant integer arithmetic AST expression."""
    if isinstance(node, ast.Constant) and isinstance(node.value, int) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        operand = _eval_int_expr(node.operand)
        if operand is None:
            return None
        return +operand if isinstance(node.op, ast.UAdd) else -operand
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.FloorDiv, ast.LShift)):
        left = _eval_int_expr(node.left)
        right = _eval_int_expr(node.right)
        if left is None or right is None:
            return None
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.FloorDiv) and right != 0:
            return left // right
        if isinstance(node.op, ast.LShift) and right >= 0:
            return left << right
    return None


def _extract_image_upload_max_bytes(routes_path: Path) -> int:
    tree = ast.parse(routes_path.read_text(encoding="utf-8"), filename=str(routes_path))
    for stmt in tree.body:
        target_name: str | None = None
        value_node: ast.AST | None = None
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
            target_name = stmt.targets[0].id
            value_node = stmt.value
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.value is not None:
            target_name = stmt.target.id
            value_node = stmt.value
        if target_name == "_IMAGE_UPLOAD_MAX_BYTES" and value_node is not None:
            val = _eval_int_expr(value_node)
            if val is not None:
                return val
    raise AssertionError(f"Could not parse _IMAGE_UPLOAD_MAX_BYTES from {routes_path}")


def _extract_comfy_weight_folder_names(learned_path: Path) -> tuple[str, ...]:
    tree = ast.parse(learned_path.read_text(encoding="utf-8"), filename=str(learned_path))
    for stmt in tree.body:
        target_name: str | None = None
        value_node: ast.AST | None = None
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
            target_name = stmt.targets[0].id
            value_node = stmt.value
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.value is not None:
            target_name = stmt.target.id
            value_node = stmt.value
        if target_name == "_COMFY_WEIGHT_FOLDER_NAMES" and isinstance(value_node, (ast.Tuple, ast.List)):
            names: list[str] = []
            for elt in value_node.elts:
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                    names.append(elt.value)
            if names:
                return tuple(names)
    raise AssertionError(f"Could not parse _COMFY_WEIGHT_FOLDER_NAMES from {learned_path}")


def _extract_reference_nav_block(mkdocs_text: str) -> str:
    match = re.search(r"^(\s*)-\s+Reference:\s*$", mkdocs_text, re.MULTILINE)
    if not match:
        raise AssertionError("Could not find 'Reference:' section in mkdocs.yml")
    base_indent = len(match.group(1))
    lines = mkdocs_text[match.end() :].splitlines()
    block_lines: list[str] = []
    for line in lines:
        if not line.strip():
            block_lines.append(line)
            continue
        indent = len(line) - len(line.lstrip(" "))
        if indent <= base_indent:
            break
        block_lines.append(line)
    return "\n".join(block_lines)


def _extract_mcp_tool_section(mcp_text: str, tool_name: str) -> str:
    pattern = re.compile(rf"^(#{{2,4}})\s+`?{re.escape(tool_name)}`?(?:\s|$)", re.MULTILINE)
    match = pattern.search(mcp_text)
    if not match:
        raise AssertionError(f"Could not find section for {tool_name} in docs/MCP.md")
    level = len(match.group(1))
    next_heading = re.search(rf"^#{{1,{level}}}\s+", mcp_text[match.end() :], re.MULTILINE)
    end = match.end() + next_heading.start() if next_heading else len(mcp_text)
    return mcp_text[match.start() : end]


class SecurityDocsGuardrailTest(unittest.TestCase):
    def test_security_doc_exists_and_registered_under_reference_in_mkdocs(self):
        self.assertTrue(SECURITY_DOC.is_file(), "guide/reference/security-and-limits.md must exist")
        mkdocs_text = MKDOCS_PATH.read_text(encoding="utf-8")
        ref_block = _extract_reference_nav_block(mkdocs_text)
        self.assertIn(
            "reference/security-and-limits.md",
            ref_block,
            "mkdocs.yml must register reference/security-and-limits.md under Reference:",
        )

    def test_security_doc_contains_all_four_sections(self):
        text = SECURITY_DOC.read_text(encoding="utf-8")
        required_headings = (
            "## Scene Memory LoRA paths",
            "## Learned continuity weight paths",
            "## Still and spatial mask upload limits",
            "## Dataset bundle manifest containment",
        )
        missing = [h for h in required_headings if h not in text]
        self.assertEqual(missing, [], f"guide/reference/security-and-limits.md missing section(s): {missing}")

    def test_security_doc_matches_active_image_upload_cap(self):
        max_bytes = _extract_image_upload_max_bytes(ROUTES_PATH)
        self.assertGreater(max_bytes, 0)
        self.assertEqual(max_bytes % (1024 * 1024), 0, "_IMAGE_UPLOAD_MAX_BYTES expected to be whole MiB")
        cap_mib = max_bytes // (1024 * 1024)

        text = SECURITY_DOC.read_text(encoding="utf-8")
        self.assertIn(
            f"{cap_mib} MiB",
            text,
            f"guide/reference/security-and-limits.md must document the active {cap_mib} MiB upload cap",
        )
        self.assertIn(
            f"{cap_mib} * 1024 * 1024",
            text,
            f"guide/reference/security-and-limits.md must document {cap_mib} * 1024 * 1024 bytes",
        )
        for token in (
            "POST /h3c/patches/mask-upload",
            "POST /h3c/stills/import",
            "413",
            f"H3 Timeline: spatial mask upload exceeds maximum size of {cap_mib} MB.",
            f"H3 Timeline: imported image exceeds maximum size of {cap_mib} MB.",
        ):
            self.assertIn(token, text, f"guide/reference/security-and-limits.md missing upload limit detail: {token!r}")

    def test_security_doc_matches_allowed_weight_roots_and_lora_roots(self):
        folder_names = _extract_comfy_weight_folder_names(CONTINUITY_RESOLUTION_PATH)
        self.assertTrue(folder_names, "_COMFY_WEIGHT_FOLDER_NAMES must not be empty")

        text = SECURITY_DOC.read_text(encoding="utf-8")
        missing_folders = [
            name
            for name in folder_names
            if not re.search(rf"`{re.escape(name)}`", text)
        ]
        self.assertEqual(
            missing_folders,
            [],
            f"guide/reference/security-and-limits.md is missing allowed weight folder(s) from "
            f"h3_continuity/continuity_resolution.py: {missing_folders}",
        )
        for token in (
            "h3_continuity/weights/",
            "folder_paths.models_dir",
            "scene_anchors/",
            ".safetensors",
            "manifest_file",
            "h3c-dataset-v1",
        ):
            self.assertIn(token, text, f"guide/reference/security-and-limits.md missing required token: {token!r}")

    def test_related_guides_and_reference_docs_stay_linked_and_synced(self):
        for doc_path in CROSS_LINKED_GUIDES:
            self.assertTrue(doc_path.is_file(), f"{doc_path.relative_to(ROOT)} must exist")
            text = doc_path.read_text(encoding="utf-8")
            self.assertIn(
                "security-and-limits.md",
                text,
                f"{doc_path.relative_to(ROOT).as_posix()} must link to security-and-limits.md",
            )

        max_bytes = _extract_image_upload_max_bytes(ROUTES_PATH)
        cap_mib = max_bytes // (1024 * 1024)
        for doc_path in UPLOAD_LIMIT_DOCS:
            doc_text = doc_path.read_text(encoding="utf-8")
            rel = doc_path.relative_to(ROOT).as_posix()
            self.assertIn(f"{cap_mib} MiB", doc_text, f"{rel} must document the active {cap_mib} MiB upload cap")
            self.assertIn("413", doc_text, f"{rel} must document HTTP 413")

        mcp_section = _extract_mcp_tool_section(MCP_DOC.read_text(encoding="utf-8"), "h3_upload_media")
        self.assertIn(f"{cap_mib} MiB", mcp_section, "docs/MCP.md h3_upload_media must document the active MiB cap")
        self.assertIn("413", mcp_section, "docs/MCP.md h3_upload_media must document HTTP 413")

        training_text = TRAINING_README.read_text(encoding="utf-8")
        self.assertIn("manifest_file", training_text, "tools/training/README.md must document manifest_file containment")
        self.assertIn("h3c-dataset-v1", training_text, "tools/training/README.md must document h3c-dataset-v1")


if __name__ == "__main__":
    unittest.main()
