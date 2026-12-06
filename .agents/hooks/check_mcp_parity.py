"""Antigravity Stop hook: runs fast MCP & docs parity guardrails when relevant files changed.

Fail-open by design:
- Skips immediately if terminationReason != "NO_TOOL_CALL" or continuationActive is True (no loops).
- Skips immediately if no tracked/untracked edits touch h3_continuity/, web/, mcp_adapter/, docs/MCP.md,
  guide/automation/mcp.md, or skills/.
- Fails open ({}) if git or test runners are unavailable.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

WATCHED_PREFIXES = (
    "h3_continuity/",
    "web/",
    "mcp_adapter/",
    "skills/",
)
WATCHED_FILES = {
    "docs/MCP.md",
    "guide/automation/mcp.md",
}


def _emit(payload: dict) -> int:
    sys.stdout.write(json.dumps(payload))
    sys.stdout.flush()
    return 0


def _changed_files(repo_root: Path) -> list[str]:
    if not shutil.which("git"):
        return []
    try:
        proc = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0:
        return []
    paths: list[str] = []
    for line in proc.stdout.splitlines():
        if len(line) < 4:
            continue
        raw = line[3:].strip()
        if " -> " in raw:
            raw = raw.split(" -> ", 1)[1].strip()
        raw = raw.strip('"').replace("\\", "/")
        if raw:
            paths.append(raw)
    return paths


def _is_relevant(paths: list[str]) -> bool:
    for path in paths:
        if path in WATCHED_FILES or any(path.startswith(prefix) for prefix in WATCHED_PREFIXES):
            return True
    return False


def _run_check(cmd: list[str], cwd: Path, env: dict[str, str], timeout: int = 12) -> tuple[bool, str]:
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return True, ""  # Fail open if runner is missing or timed out
    if proc.returncode == 0:
        return True, ""
    output = (proc.stderr or proc.stdout or "").strip()
    tail = "\n".join(output.splitlines()[-15:])
    return False, tail


def _adapter_python(repo_root: Path) -> list[str] | None:
    venv_win = repo_root / "mcp_adapter" / ".venv" / "Scripts" / "python.exe"
    if venv_win.is_file():
        return [str(venv_win)]
    venv_unix = repo_root / "mcp_adapter" / ".venv" / "bin" / "python"
    if venv_unix.is_file():
        return [str(venv_unix)]
    if shutil.which("uv"):
        return ["uv", "run", "--no-progress", "--quiet", "--project", "mcp_adapter", "python"]
    return None


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        return _emit({})

    if payload.get("terminationReason") != "NO_TOOL_CALL" or payload.get("continuationActive"):
        return _emit({})

    repo_root = Path(__file__).resolve().parents[2]
    changed = _changed_files(repo_root)
    if not _is_relevant(changed):
        return _emit({})

    env = {**os.environ, "H3_GUARDRAIL_AST_ONLY": "1"}
    failures: list[str] = []

    guardrail_test = repo_root / "tests" / "test_mcp_coverage_guardrail.py"
    if guardrail_test.is_file():
        ok, tail = _run_check(
            [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", ".", "-p", "test_mcp_coverage_guardrail.py"],
            cwd=repo_root,
            env=env,
            timeout=8,
        )
        if not ok:
            failures.append(f"[tests/test_mcp_coverage_guardrail.py]\n{tail}")

    doc_test = repo_root / "mcp_adapter" / "tests" / "test_documentation.py"
    adapter_cmd = _adapter_python(repo_root)
    if doc_test.is_file() and adapter_cmd:
        ok, tail = _run_check(
            [*adapter_cmd, "-m", "unittest", "discover", "-s", "mcp_adapter/tests", "-t", "mcp_adapter", "-p", "test_documentation.py"],
            cwd=repo_root,
            env=env,
            timeout=10,
        )
        if not ok:
            failures.append(f"[mcp_adapter/tests/test_documentation.py]\n{tail}")

    if failures:
        summary = "\n\n".join(failures)
        return _emit(
            {
                "decision": "continue",
                "reason": (
                    "MCP & docs parity guardrail failed after editing Studio/MCP files. "
                    "Follow .agents/skills/h3-mcp-parity/SKILL.md to update coverage.json, "
                    "mcp_adapter tools, or docs/MCP.md & guide/automation/mcp.md before finishing:\n\n"
                    f"{summary}"
                ),
            }
        )

    return _emit({})


if __name__ == "__main__":
    raise SystemExit(main())
