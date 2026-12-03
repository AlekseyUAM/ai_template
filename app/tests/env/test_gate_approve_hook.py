import importlib.util
import json
import sys
from pathlib import Path

HOOKS = (Path(__file__).resolve().parents[3] / "template" / ".claude" / "hooks")


def _load(name: str):
    sys.path.insert(0, str(HOOKS))
    spec = importlib.util.spec_from_file_location(name, HOOKS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _task(root, folder, stages):
    d = Path(root) / "tasks" / folder
    d.mkdir(parents=True)
    (d / "task.json").write_text(
        json.dumps({"stages": stages}, ensure_ascii=False), encoding="utf-8")
    return d


def test_parse_approval_exact_phrases():
    m = _load("gate_phrases")
    assert m.parse_approval("Одобряю") == (True, None)
    assert m.parse_approval("Одобряю гейт") == (True, None)
    assert m.parse_approval("  ПОДТВЕРЖДАЮ ГЕЙТ! ") == (True, None)
    assert m.parse_approval("Approve gate") == (True, None)


def test_parse_approval_with_task_path():
    m = _load("gate_phrases")
    assert m.parse_approval("Одобряю tasks/task##001") == (True, "task##001")
    assert m.parse_approval(
        "Одобряю tasks/task##pwe2e-261203-114342"
    ) == (True, "task##pwe2e-261203-114342")
    assert m.parse_approval(r"Одобряю D:\proj\tasks\task#7") == (True, "task#7")


def test_parse_approval_rejects_extra_text():
    m = _load("gate_phrases")
    assert m.parse_approval("Одобряю, но поправь раздел") == (False, None)
    assert m.parse_approval("Одобряю?") == (False, None)
    assert m.parse_approval("Одобряю tasks/task#1?") == (False, None)
    assert m.parse_approval("продолжай") == (False, None)
    assert m.parse_approval("я одобряю гейт") == (False, None)
    assert m.parse_approval("Одобряю tasks/task#1 и ещё") == (False, None)
    assert m.parse_approval(None) == (False, None)


def test_blocking_gate_rules(tmp_path):
    m = _load("gate_phrases")
    stages = [
        {"name": "analyze", "enabled": True, "gate": True,
         "status": "done", "approved": False},
        {"name": "develop", "enabled": True, "gate": False,
         "status": "pending", "approved": False},
    ]
    d = _task(tmp_path, "task#1", stages)
    assert m.blocking_gate(d) == "analyze"

    stages[0]["approved"] = True
    (d / "task.json").write_text(json.dumps({"stages": stages}), encoding="utf-8")
    assert m.blocking_gate(d) is None


def test_find_blocking_tasks_multiple(tmp_path):
    m = _load("gate_phrases")
    stages = [
        {"name": "analyze", "enabled": True, "gate": True,
         "status": "done", "approved": False},
        {"name": "develop", "enabled": True, "gate": False,
         "status": "pending", "approved": False},
    ]
    _task(tmp_path, "task#1", stages)
    _task(tmp_path, "task##pwe2e-261203-114342", stages)
    found = m.find_blocking_tasks(tmp_path)
    assert {d.name for d, _ in found} == {
        "task#1", "task##pwe2e-261203-114342"}
    assert all(g == "analyze" for _, g in found)


GATE_STAGES = [
    {"name": "analyze", "enabled": True, "gate": True,
     "status": "done", "approved": False},
    {"name": "develop", "enabled": True, "gate": False,
     "status": "pending", "approved": False},
]


def _context(out):
    return out["hookSpecificOutput"]["additionalContext"]


def test_hook_approves_single_gate(tmp_path):
    m = _load("gate_approve")
    d = _task(tmp_path, "task#1", GATE_STAGES)
    out = m.build_output({"prompt": "Одобряю", "cwd": str(tmp_path)})
    text = _context(out)
    assert "analyze" in text and "approved" in text
    data = json.loads((d / "task.json").read_text(encoding="utf-8"))
    assert data["stages"][0]["approved"] is True


def test_hook_ignores_extra_text(tmp_path):
    m = _load("gate_approve")
    d = _task(tmp_path, "task#1", GATE_STAGES)
    assert m.build_output(
        {"prompt": "Одобряю, но поправь раздел", "cwd": str(tmp_path)}) == {}
    data = json.loads((d / "task.json").read_text(encoding="utf-8"))
    assert data["stages"][0]["approved"] is False


def test_hook_approves_named_task(tmp_path):
    m = _load("gate_approve")
    d = _task(tmp_path, "task##pwe2e-261203-114342", GATE_STAGES)
    _task(tmp_path, "task#2", GATE_STAGES)
    out = m.build_output({
        "prompt": "Одобряю tasks/task##pwe2e-261203-114342",
        "cwd": str(tmp_path)})
    assert "approved" in _context(out)
    data = json.loads((d / "task.json").read_text(encoding="utf-8"))
    assert data["stages"][0]["approved"] is True


def test_hook_multiple_tasks_without_path_asks(tmp_path):
    m = _load("gate_approve")
    _task(tmp_path, "task#1", GATE_STAGES)
    _task(tmp_path, "task#2", GATE_STAGES)
    text = _context(m.build_output(
        {"prompt": "Одобряю", "cwd": str(tmp_path)}))
    assert "NOT approved" in text and "tasks/task#1" in text


def test_hook_no_gate_does_not_claim_approval(tmp_path):
    m = _load("gate_approve")
    text = _context(m.build_output(
        {"prompt": "Одобряю", "cwd": str(tmp_path)}))
    assert "NOT approved" in text


def test_hook_silent_when_stage_scoped(tmp_path, monkeypatch):
    m = _load("gate_approve")
    _task(tmp_path, "task#1", GATE_STAGES)
    monkeypatch.setenv("TASK_STAGE", "develop")
    assert m.build_output(
        {"prompt": "Одобряю", "cwd": str(tmp_path)}) == {}


def test_hook_reports_task_status_failure(tmp_path, monkeypatch):
    m = _load("gate_approve")
    _task(tmp_path, "task#1", GATE_STAGES)
    monkeypatch.setattr(m, "_run_task_status", lambda *_a: (False, "boom"))
    text = _context(m.build_output(
        {"prompt": "Одобряю", "cwd": str(tmp_path)}))
    assert "NOT approved" in text and "boom" in text


def test_hook_invalid_event_does_not_crash():
    m = _load("gate_approve")
    assert m.build_output(123) == {}
    assert m.build_output({}) == {}


def test_hook_bad_stdin_does_not_crash(monkeypatch):
    import io
    m = _load("gate_approve")
    monkeypatch.setattr(m.sys, "stdin", io.StringIO("not json"))
    monkeypatch.setattr(m.sys, "stdout", io.StringIO())
    m.main()
    assert m.sys.stdout.getvalue() == ""


def test_settings_registers_gate_hook():
    settings = json.loads(
        (Path(__file__).resolve().parents[3] / "template" / ".claude"
         / "settings.json").read_text(encoding="utf-8"))
    commands = [h["command"] for entry in settings["hooks"]["UserPromptSubmit"]
                for h in entry["hooks"]]
    assert any("gate_approve.py" in c for c in commands)
