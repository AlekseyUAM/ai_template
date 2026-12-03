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
