#!/usr/bin/env python
"""UserPromptSubmit hook: approve a gate from a manually run session.

The user confirms a gate in the chat with an exact phrase (see
`gate_phrases.APPROVAL_PHRASES`; primary "Одобряю"). This hook writes
`approved: true` through `task_status.py` - the model never calls approve.
Silent in stage-scoped mode (`TASK_STAGE`): the runner owns gates there.

Fail-open: a broken event or a failed task_status run never blocks the prompt
and never reports an approval.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

for _stream in (sys.stdin, sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gate_phrases import find_blocking_tasks, parse_approval


def _context(text: str) -> dict:
    return {"hookSpecificOutput": {
        "hookEventName": "UserPromptSubmit",
        "additionalContext": text,
    }}


def _root(event: dict) -> Path:
    cwd = event.get("cwd")
    if isinstance(cwd, str) and cwd.strip():
        return Path(cwd)
    env = os.environ.get("CLAUDE_PROJECT_DIR")
    if env:
        return Path(env)
    return Path.cwd()


def _run_task_status(task_dir: Path, stage: str) -> tuple[bool, str]:
    """Approve `stage` via task_status.py; (ok, error text)."""
    tool = Path(__file__).resolve().parents[1] / "tools" / "task_status.py"
    try:
        proc = subprocess.run(
            [sys.executable, str(tool), str(task_dir), stage, "approve"],
            cwd=str(task_dir), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=15)
    except Exception as exc:                            # noqa: BLE001
        return False, str(exc)
    if proc.returncode != 0:
        message = (proc.stderr or proc.stdout
                   or f"exit code {proc.returncode}").strip()
        return False, message
    return True, ""


def build_output(event: dict, root: Path | None = None) -> dict:
    if os.environ.get("TASK_STAGE"):
        return {}
    if not isinstance(event, dict):
        return {}
    ok, folder = parse_approval(event.get("prompt"))
    if not ok:
        return {}

    base = Path(root) if root is not None else _root(event)
    found = find_blocking_tasks(base)
    if folder:
        found = [(d, g) for d, g in found if d.name == folder]

    if not found:
        return _context(
            "[ai1c] Approval phrase recognized, but no task with a pending gate "
            f"was found under {base}/tasks. The gate was NOT approved. "
            "Tell the user.")

    if len(found) > 1:
        listing = ", ".join(f"tasks/{d.name}" for d, _ in found)
        return _context(
            "[ai1c] Approval phrase recognized, but several tasks have pending "
            f"gates: {listing}. The gate was NOT approved. Ask the user to "
            "repeat with the task path: «Одобряю tasks/<folder>».")

    task_dir, stage = found[0]
    approved, error = _run_task_status(task_dir, stage)
    if not approved:
        return _context(
            f"[ai1c] Failed to approve gate '{stage}' of tasks/{task_dir.name}: "
            f"{error}. The gate was NOT approved. Tell the user.")

    return _context(
        f"[ai1c] Gate '{stage}' of tasks/{task_dir.name} was approved by the user "
        "in the chat (task.json: approved=true). Continue from the first enabled "
        "stage that is not done; start it via task_status.py. Never call approve "
        "yourself.")


def main() -> None:
    try:
        event = json.load(sys.stdin)
        out = build_output(event) if isinstance(event, dict) else {}
        if out:
            json.dump(out, sys.stdout, ensure_ascii=True)
    except Exception:                                   # noqa: BLE001
        return


if __name__ == "__main__":
    main()
