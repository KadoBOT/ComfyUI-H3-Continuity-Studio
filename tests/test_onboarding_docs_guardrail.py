"""Pure-stdlib guardrail ensuring onboarding and workflow docs stay in sync with
requirements.txt, examples/h3c_first_sequence_starter.json, and Studio workflows."""

import ast
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REQUIREMENTS_TXT = ROOT / "requirements.txt"
STARTER_WORKFLOW = ROOT / "examples" / "h3c_first_sequence_starter.json"
H3_CONTINUITY_DIR = ROOT / "h3_continuity"

INSTALL_DOC = ROOT / "guide" / "getting-started" / "install.md"
INDEX_DOC = ROOT / "guide" / "getting-started" / "index.md"
FIRST_SEQUENCE_DOC = ROOT / "guide" / "getting-started" / "first-sequence.md"
PH3_STILLS_DOC = ROOT / "guide" / "build" / "p-h3-image-stills.md"
QWEN_STORY_DOC = ROOT / "docs" / "QWEN-STORY-STUDIO.md"

GETTING_STARTED_DOCS = (
    INSTALL_DOC,
    INDEX_DOC,
    FIRST_SEQUENCE_DOC,
)

WORKFLOW_DOC_CHECKS = (
    (PH3_STILLS_DOC, ("examples/ph3_image_story_studio.json",)),
    (
        QWEN_STORY_DOC,
        (
            "examples/qwen_story_studio.json",
            "examples/qwen_story_studio_turbo.json",
            "examples/h3_story_studio.json",
        ),
    ),
)

# Patterns that indicate instructing users to wire or expect the deprecated H3 Story node.
DEPRECATED_STORY_WIRING_PATTERNS = (
    ("H3 Story", re.compile(r"\bH3\s+Story\b", re.IGNORECASE)),
    ("H3C_Story", re.compile(r"\bH3C_Story\b")),
    ("Story node", re.compile(r"\bStory\s+node\b", re.IGNORECASE)),
    ("Mermaid story edge", re.compile(r"--\s*story\s*-->", re.IGNORECASE)),
)

# Patterns that falsely claim a workflow without H3C_Story includes a separate Story node.
FALSE_STORY_NODE_PATTERNS = (
    ("H3 Story", re.compile(r"\bH3\s+Story\b", re.IGNORECASE)),
    ("H3C_Story", re.compile(r"\bH3C_Story\b")),
    ("Story node", re.compile(r"\bStory\s+node\b", re.IGNORECASE)),
    (
        "Story, Timeline node list",
        re.compile(r"\(\s*Story\s*,\s*Timeline\b", re.IGNORECASE),
    ),
    (
        "workflow Story and Timeline claim",
        re.compile(
            r"\b(?:has|includes|contains|wires)\b[^.\n]{0,40}\bStory\s+and\s+Timeline\b",
            re.IGNORECASE,
        ),
    ),
)

_REQ_NAME_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)")


def _parse_requirement_names(path: Path) -> list[str]:
    names: list[str] = []
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        # Strip environment markers, extras, and version specifiers.
        line = line.split(";", 1)[0].strip()
        match = _REQ_NAME_RE.match(line)
        if match:
            names.append(match.group(1))
    return names


def _resolve_ast_str(node: ast.AST, module_constants: dict[str, str]) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name) and node.id in module_constants:
        return module_constants[node.id]
    return None


def _extract_h3c_display_names() -> dict[str, str]:
    """Extract {node_id: display_name} for H3C_* nodes from h3_continuity/*.py via AST."""
    display_names: dict[str, str] = {}
    for py_file in sorted(H3_CONTINUITY_DIR.rglob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        module_constants: dict[str, str] = {}
        for stmt in tree.body:
            if isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str):
                for target in stmt.targets:
                    if isinstance(target, ast.Name):
                        module_constants[target.id] = stmt.value.value

        for node in ast.walk(tree):
            if not (isinstance(node, ast.ClassDef) and node.name.startswith("H3C_")):
                continue
            for item in node.body:
                if not (isinstance(item, ast.FunctionDef) and item.name == "define_schema"):
                    continue
                for sub in ast.walk(item):
                    if not isinstance(sub, ast.Call):
                        continue
                    node_id = None
                    display_name = None
                    for kw in sub.keywords:
                        if kw.arg == "node_id":
                            node_id = _resolve_ast_str(kw.value, module_constants)
                        elif kw.arg == "display_name":
                            display_name = _resolve_ast_str(kw.value, module_constants)
                    if node_id and display_name:
                        display_names[node_id] = display_name
    return display_names


def _workflow_h3c_types(path: Path) -> set[str]:
    wf = json.loads(path.read_text(encoding="utf-8"))
    return {
        node_type
        for n in wf.get("nodes", [])
        if isinstance((node_type := n.get("type")), str) and node_type.startswith("H3C_")
    }


def _rel(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


class OnboardingDocsGuardrailTest(unittest.TestCase):
    def test_install_doc_lists_every_requirements_txt_package(self):
        self.assertTrue(REQUIREMENTS_TXT.is_file(), "requirements.txt must exist")
        self.assertTrue(INSTALL_DOC.is_file(), f"{_rel(INSTALL_DOC)} must exist")

        packages = _parse_requirement_names(REQUIREMENTS_TXT)
        self.assertTrue(packages, "requirements.txt must declare at least one package")

        install_text = INSTALL_DOC.read_text(encoding="utf-8")
        missing = [
            pkg
            for pkg in packages
            if not re.search(rf"(?<![A-Za-z0-9_.-]){re.escape(pkg)}(?![A-Za-z0-9_.-])", install_text, re.IGNORECASE)
        ]
        self.assertEqual(
            missing,
            [],
            f"{_rel(INSTALL_DOC)} is missing package(s) declared in requirements.txt: {missing}. "
            f"Update the Requirements section of {_rel(INSTALL_DOC)} to list all packages from requirements.txt.",
        )

    def test_install_doc_lists_all_starter_h3c_node_display_names(self):
        self.assertTrue(STARTER_WORKFLOW.is_file(), f"{_rel(STARTER_WORKFLOW)} must exist")
        self.assertTrue(INSTALL_DOC.is_file(), f"{_rel(INSTALL_DOC)} must exist")

        starter_h3c_types = sorted(_workflow_h3c_types(STARTER_WORKFLOW))
        self.assertEqual(
            len(starter_h3c_types),
            4,
            f"Expected 4 H3C_* node types in {_rel(STARTER_WORKFLOW)}, found {starter_h3c_types}",
        )

        display_names = _extract_h3c_display_names()
        install_text = INSTALL_DOC.read_text(encoding="utf-8")

        missing_nodes: list[str] = []
        for node_type in starter_h3c_types:
            display_name = display_names.get(node_type)
            self.assertIsNotNone(
                display_name,
                f"Could not resolve display_name for starter node {node_type} in h3_continuity/",
            )
            if display_name not in install_text:
                missing_nodes.append(f"{display_name} ({node_type})")

        self.assertEqual(
            missing_nodes,
            [],
            f"{_rel(INSTALL_DOC)} is missing starter workflow H3C_* node display name(s): {missing_nodes}. "
            f"Update the load check in {_rel(INSTALL_DOC)} to match {_rel(STARTER_WORKFLOW)}.",
        )

    def test_getting_started_docs_do_not_instruct_wiring_deprecated_h3_story(self):
        violations: list[str] = []
        for doc_path in GETTING_STARTED_DOCS:
            self.assertTrue(doc_path.is_file(), f"{_rel(doc_path)} must exist")
            text = doc_path.read_text(encoding="utf-8")
            for label, pattern in DEPRECATED_STORY_WIRING_PATTERNS:
                match = pattern.search(text)
                if match:
                    line_no = text.count("\n", 0, match.start()) + 1
                    violations.append(
                        f"{_rel(doc_path)}:{line_no} contains deprecated {label!r} reference ({match.group(0)!r})"
                    )

        self.assertEqual(
            violations,
            [],
            "Getting-started docs must not instruct wiring deprecated H3 Story "
            "(use Studio's built-in Story workspace or native Generate Text on H3C_Timeline.text_generator):\n  - "
            + "\n  - ".join(violations),
        )

    def test_workflow_docs_do_not_claim_story_nodes_for_workflows_omitting_h3c_story(self):
        violations: list[str] = []
        for doc_path, workflow_relpaths in WORKFLOW_DOC_CHECKS:
            self.assertTrue(doc_path.is_file(), f"{_rel(doc_path)} must exist")
            workflows_without_story: list[str] = []
            for wf_rel in workflow_relpaths:
                wf_path = ROOT / wf_rel
                self.assertTrue(wf_path.is_file(), f"{wf_rel} must exist")
                if "H3C_Story" not in _workflow_h3c_types(wf_path):
                    workflows_without_story.append(wf_rel)

            if not workflows_without_story:
                continue

            text = doc_path.read_text(encoding="utf-8")
            for label, pattern in FALSE_STORY_NODE_PATTERNS:
                match = pattern.search(text)
                if match:
                    line_no = text.count("\n", 0, match.start()) + 1
                    violations.append(
                        f"{_rel(doc_path)}:{line_no} claims {label!r} ({match.group(0)!r}) "
                        f"for workflow(s) omitting H3C_Story: {workflows_without_story}"
                    )

        self.assertEqual(
            violations,
            [],
            "Workflow docs must not claim Story nodes for bundled workflows that omit H3C_Story:\n  - "
            + "\n  - ".join(violations),
        )


if __name__ == "__main__":
    unittest.main()
