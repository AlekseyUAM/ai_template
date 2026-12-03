"""Shared gate-approval phrases and blocking-gate discovery for task hooks.

Used by `gate_approve.py` (exact user phrase -> task_status.py approve),
`route_to_checklists.py` (do not route an approval phrase as a task prompt)
and `stage_checklist.py` (recognise `task#...` folders, including identifiers
with letters such as `task##pwe2e-...`).

Stdlib only: hooks are deployed into the project's `.claude/hooks`.
"""
import json
import re
from pathlib import Path

# Longest first: the alternation in _APPROVAL_RE must not let "одобряю"
# swallow the longer "одобряю гейт".
APPROVAL_PHRASES: tuple[str, ...] = (
    "одобряю гейт",
    "подтверждаю гейт",
    "approve gate",
    "одобряю",
)

# task##pwe2e-261203-114342 (identifier "#pwe2e-...") and task#100001.
TASK_FOLDER_RE = re.compile(r"tasks[\\/](task#+[^\s\\/]+)", re.IGNORECASE)

_APPROVAL_RE = re.compile(
    r"^\s*(?:" + "|".join(re.escape(p) for p in APPROVAL_PHRASES) + r")\s*(.*)$",
    re.IGNORECASE)
_PATH_RE = re.compile(r"^(?:.*[\\/])?tasks[\\/](task#+[^\s\\/]+)$",
                      re.IGNORECASE)

# Trailing punctuation that may follow the phrase or the task path.
_PUNCT = ".,;:!?)]}\"'"

# Gate-blocking fields in task.json may come from the app (bool) or from
# hand-edited files (1/"true"/"да").
_TRUTHY = {"1", "true", "yes", "да", "истина", "on"}


def _truthy(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in _TRUTHY
    return False


def _clean_folder(raw: str) -> str:
    return raw.rstrip(_PUNCT)


def task_folders(text: str) -> list[str]:
    """All `tasks/<task#...>` folders in text, trailing punctuation removed."""
    if not isinstance(text, str):
        return []
    return [_clean_folder(m) for m in TASK_FOLDER_RE.findall(text)]


def parse_approval(prompt: object) -> tuple[bool, str | None]:
    """Strict approval: the whole message is a phrase, optionally + task path.

    Trailing `. , ; : !` is ignored; `?` is not (a question is not approval).
    Only the exact phrase counts: "Одобряю, но поправь..." is not an approval.
    """
    if not isinstance(prompt, str):
        return False, None
    match = _APPROVAL_RE.match(prompt)
    if match is None:
        return False, None
    rest = match.group(1).strip().rstrip(".,;:!").strip()
    if rest.endswith("?"):          # a question is never an approval
        return False, None
    if not rest:
        return True, None
    path = _PATH_RE.match(rest)
    if path is None:
        return False, None
    return True, _clean_folder(path.group(1))


def blocking_gate(task_dir: str | Path) -> str | None:
    """Name of the first gate blocking the next stage, or None.

    Mirrors overall_status/_gate_block: an enabled stage with gate=true,
    status=done, approved=false, followed by an enabled pending stage.
    """
    path = Path(task_dir) / "task.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    stages = [s for s in (data.get("stages") or [])
              if isinstance(s, dict) and _truthy(s.get("enabled"))]
    for i, stage in enumerate(stages):
        if (not _truthy(stage.get("gate"))
                or stage.get("status") != "done"
                or _truthy(stage.get("approved"))):
            continue
        if any(later.get("status") == "pending" for later in stages[i + 1:]):
            name = stage.get("name")
            return name if isinstance(name, str) and name else None
    return None


def find_blocking_tasks(root: str | Path) -> list[tuple[Path, str]]:
    """[(task_dir, gate_name)] for every task under root/tasks with a gate."""
    tasks_dir = Path(root) / "tasks"
    try:
        candidates = sorted(
            (p for p in tasks_dir.glob("task#*") if p.is_dir()),
            key=lambda p: str(p))
    except OSError:
        return []
    found = []
    for task_dir in candidates:
        gate = blocking_gate(task_dir)
        if gate:
            found.append((task_dir, gate))
    return found
