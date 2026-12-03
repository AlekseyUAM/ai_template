import json
from pathlib import Path

from agentmon.backends.local import LocalProvisioner
from agentmon.env.scaffold import scaffold_layout, write_json


def test_scaffold_layout_creates_all_dirs(tmp_path):
    prov = LocalProvisioner()
    scaffold_layout(prov, str(tmp_path))
    for rel in [".claude/checklists", ".claude/skills", ".claude/hooks",
                "src/cf", "src/cfe", "tasks"]:
        assert (tmp_path / rel).is_dir()


def test_write_json_pretty_utf8(tmp_path):
    prov = LocalProvisioner()
    p = tmp_path / "d.json"
    write_json(prov, str(p), {"ключ": "значение"})
    assert json.loads(p.read_text(encoding="utf-8")) == {"ключ": "значение"}
    assert "значение" in p.read_text(encoding="utf-8")  # ensure_ascii=False
