# Подтверждение гейтов в ручном прогоне — план реализации

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Исполнение — native (без субагентов), коммиты локально в `main`, без push.

**Goal:** В ручном прогоне задачи гейтированный этап останавливает агента, пользователь подтверждает его точной фразой в чате, хук записывает `approved: true` в `task.json`, агент продолжает в той же сессии. Монитор видит статусы ручных задач.

**Architecture:** Новый stdlib-хук `gate_approve.py` на UserPromptSubmit ловит точную фразу, находит блокирующий гейт по `task.json` и вызывает существующий `task_status.py approve`. Общая логика фраз/поиска гейта — в `gate_phrases.py`; его же используют `route_to_checklists.py` и `stage_checklist.py` для распознавания каталогов вида `task##pwe2e-...`. Правило и сообщение `_gate_block` описывают ручной путь; автономный (стек, монитор/Telegram) не меняется. Фронтенд монитора синкает `task.json → БД` для всех проектов.

**Tech Stack:** Python 3 stdlib (хуки и `task_status.py`), FastAPI + ванильный JS (монитор, без сборки), pytest.

**Spec:** `docs/superpowers/specs/2026-12-03-manual-gate-approval-design.md`

## Global Constraints

- Репозиторий: `D:\projects\ai_template`, ветка `main`. Коммиты только локальные, push не делать.
- Не использовать `git add -A`: в коммит попадают только файлы, перечисленные в задаче.
- Источник истины — `template/.claude/**` на мониторе. Развёрнутую копию в `D:\projects\test\.claude` вручную не править; выкатка — отдельным шагом `update-env`.
- Агент никогда не пишет `approved` и не вызывает `approve`. Пишет только хук по точной фразе пользователя либо приложение (монитор/Telegram).
- Точные фразы: основная «Одобряю»; варианты «Одобряю гейт», «Подтверждаю гейт», `Approve gate` (регистр не важен, хвостовая пунктуация кроме `?` допускается). Опциональный суффикс — путь `tasks/<folder>`. Любой другой текст подтверждением не считается.
- При `TASK_STAGE` хук `gate_approve.py` молчит: в stage-scoped режиме гейтами владеет раннер.
- Хук fail-open: битый stdin/ошибка `task_status.py` не блокируют промпт и не выдают подтверждение.
- Python-команды: `.venv/Scripts/python.exe -m pytest ...` из корня репозитория. Хуки и `task_status.py` — только stdlib.
- Автономный путь (стек, approve из монитора/Telegram, Telegram-уведомления) не менять.
- Каждый коммит заканчивается трейлером `Co-Authored-By: Claude Code <noreply@anthropic.com>` (второй `-m`).

## Review Focus

1. Фраза с продолжением («Одобряю, но поправь раздел») не одобряет гейт и не теряет замечание — тест в Task 2.
2. Две задачи с ожидающими гейтами: без пути — подтверждения нет и явная просьба уточнить; с путём — одобряется нужная — тест в Task 2.
3. Буквенные идентификаторы (`#pwe2e-...` → каталог `task##pwe2e-261203-114342`) распознаются `route_to_checklists`, `stage_checklist` и суффиксом фразы — тесты в Task 1 и Task 3.
4. `TASK_STAGE` (бенчмарк) — хук молчит, гейты остаются за раннером — тест в Task 2.
5. Сбой хука (битый stdin, rc≠0 от `task_status.py`) — промпт проходит, подтверждения нет, агенту сказано «гейт не подтверждён» — тесты в Task 2.

---

### Task 1: Библиотека фраз и поиска блокирующего гейта

**Files:**
- Create: `template/.claude/hooks/gate_phrases.py`
- Test: `app/tests/env/test_gate_approve_hook.py` (создать; тесты библиотеки)

**Interfaces:**
- Produces: `APPROVAL_PHRASES: tuple[str, ...]`
- Produces: `parse_approval(prompt: object) -> tuple[bool, str | None]` — `(is_approval, task_folder|None)`; строгий разбор.
- Produces: `blocking_gate(task_dir: str | Path) -> str | None` — имя первого блокирующего гейта.
- Produces: `find_blocking_tasks(root: str | Path) -> list[tuple[Path, str]]` — `[(task_dir, gate_name)]`, отсортировано по пути.
- Produces: `task_folders(text: str) -> list[str]` — все каталоги `tasks/<task#...>` в тексте, с очисткой хвостовой пунктуации; понимает `/` и `\`.

- [ ] **Step 1: Написать падающие тесты библиотеки**

В `app/tests/env/test_gate_approve_hook.py`:

```python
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
```

- [ ] **Step 2: Запустить тесты — убедиться, что падают**

Run: `.venv/Scripts/python.exe -m pytest app/tests/env/test_gate_approve_hook.py -q`
Expected: FAIL — `FileNotFoundError` на `gate_phrases.py`.

- [ ] **Step 3: Реализовать `template/.claude/hooks/gate_phrases.py`**

Сигнатуры:

```python
APPROVAL_PHRASES: tuple[str, ...] = ("одобряю гейт", "подтверждаю гейт", "approve gate", "одобряю")
TASK_FOLDER_RE = re.compile(r"tasks[\\/](task#+[^\s\\/]+)", re.IGNORECASE)

def task_folders(text: str) -> list[str]: ...
def parse_approval(prompt: object) -> tuple[bool, str | None]: ...
def blocking_gate(task_dir: str | Path) -> str | None: ...
def find_blocking_tasks(root: str | Path) -> list[tuple[Path, str]]: ...
```

Семантика:
- `parse_approval`: `re.match` по `^\s*(?:<фразы через |>)\s*(.*)$` с
  `re.IGNORECASE`; фразы в альтернативе идут от длинной к короткой (иначе
  «Одобряю» перехватит «Одобряю гейт»); остаток после `rstrip(".,;:!")` (без `?`)
  либо пуст, либо целиком соответствует пути, оканчивающемуся на
  `tasks[/\\]<folder>`; иначе `(False, None)`.
- `task_folders`: `TASK_FOLDER_RE.findall`, у каждого совпадения убрать
  хвостовые `.,;:!?)]}"'`.
- `blocking_gate`: толерантный `_truthy` для bool/число/строки; включённые этапы
  по порядку; блокирует этап с `gate` и `status=done` и не `approved`, если
  после него есть включённый `pending`.
- `find_blocking_tasks`: обойти `<root>/tasks/task#*`, вернуть только каталоги с
  `blocking_gate`, отсортировать по `str(path)`.

- [ ] **Step 4: Запустить тесты — убедиться, что проходят**

Run: `.venv/Scripts/python.exe -m pytest app/tests/env/test_gate_approve_hook.py -q`
Expected: PASS.

- [ ] **Step 5: Коммит**

```bash
git add template/.claude/hooks/gate_phrases.py app/tests/env/test_gate_approve_hook.py docs/superpowers/specs/2026-12-03-manual-gate-approval-design.md docs/superpowers/plans/2026-12-03-manual-gate-approval.md
git commit -m "feat(template): общая библиотека фраз гейта и поиска блокирующего этапа" \
  -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 2: Хук `gate_approve.py` и его регистрация

**Files:**
- Create: `template/.claude/hooks/gate_approve.py`
- Modify: `template/.claude/settings.json` (секция `UserPromptSubmit`)
- Test: `app/tests/env/test_gate_approve_hook.py` (дополнить)

**Interfaces:**
- Consumes: `parse_approval`, `find_blocking_tasks` из `gate_phrases.py` (Task 1).
- Produces: `build_output(event: dict, root: Path | None = None) -> dict` — payload
  `{"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": str}}`
  или `{}`.
- Produces: `main() -> None`.
- Внутреннее: `_run_task_status(task_dir: Path, stage: str) -> tuple[bool, str]` —
  запускает `<hooks>/../tools/task_status.py <task_dir> <stage> approve`.

- [ ] **Step 1: Дописать падающие тесты хука**

Добавить в `app/tests/env/test_gate_approve_hook.py`:

```python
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
```

Замечание: строки контекста хука — английские (`[ai1c] ...`), поэтому проверки
`"approved"`/`"NOT approved"` регистрозависимы и должны совпадать с текстом.

- [ ] **Step 2: Запустить тесты — убедиться, что падают**

Run: `.venv/Scripts/python.exe -m pytest app/tests/env/test_gate_approve_hook.py -q`
Expected: FAIL — нет `gate_approve.py`.

- [ ] **Step 3: Реализовать `gate_approve.py`**

Псевдокод:

```python
import json, os, subprocess, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gate_phrases import find_blocking_tasks, parse_approval

def _context(text: str) -> dict: ...
def _root(event: dict) -> Path: ...          # cwd → CLAUDE_PROJECT_DIR → Path.cwd()
def _run_task_status(task_dir: Path, stage: str) -> tuple[bool, str]: ...
def build_output(event: dict, root: Path | None = None) -> dict: ...
def main() -> None: ...
```

Правила `build_output`:
1. `if os.environ.get("TASK_STAGE"): return {}`.
2. `ok, folder = parse_approval(event.get("prompt") if isinstance(event, dict) else None)`;
   не `ok` → `{}`.
3. `found = find_blocking_tasks(root)`; если `folder`, отфильтровать по
   `d.name == folder`.
4. Нет найденных → контекст: фраза распознана, но гейта нет, «The gate was NOT
   approved. Tell the user.»
5. Больше одного → контекст: «several tasks ... NOT approved», перечислить
   каталоги и попросить повторить с `«Одобряю tasks/<folder>»`.
6. Ровно один → `_run_task_status(task_dir, stage)`; успех → контекст «Gate
   '<stage>' of tasks/<folder> was approved by the user in the chat
   (task.json: approved=true). Continue from the first enabled stage that is not
   done; start it via task_status.py. Never call approve yourself.»; ошибка →
   контекст «Failed to approve ... The gate was NOT approved. Tell the user.»
7. `_run_task_status`: `tool = Path(__file__).resolve().parents[1] / "tools" /
   "task_status.py"`; `subprocess.run([sys.executable, str(tool), str(task_dir),
   stage, "approve"], cwd=str(task_dir), capture_output=True, text=True,
   timeout=15)`; исключения и `rc != 0` → `(False, текст ошибки)`.
8. `main()` — `reconfigure(encoding="utf-8", errors="replace")` для stdin/stdout/stderr
   (как в `stage_checklist.py`), чтение stdin JSON, `json.dump(..., ensure_ascii=True)`,
   любые исключения → тихий выход (fail-open).

- [ ] **Step 4: Зарегистрировать хук в `template/.claude/settings.json`**

В `hooks.UserPromptSubmit` добавить вторую запись (рядом с
`route_to_checklists.py`):

```json
{"type": "command",
 "command": "python \"$CLAUDE_PROJECT_DIR/.claude/hooks/gate_approve.py\""}
```

Подстановка `python` → путь venv выполняется при `update-env`
(`_PY_INVOKE` в `app/src/agentmon/env/content.py`).

- [ ] **Step 5: Запустить тесты — убедиться, что проходят**

Run: `.venv/Scripts/python.exe -m pytest app/tests/env/test_gate_approve_hook.py -q`
Expected: PASS.

- [ ] **Step 6: Коммит**

```bash
git add template/.claude/hooks/gate_approve.py template/.claude/settings.json app/tests/env/test_gate_approve_hook.py
git commit -m "feat(template): хук подтверждения гейта точной фразой в чате" \
  -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 3: Протокол гейта и распознавание каталогов `task##...`

**Files:**
- Modify: `template/.claude/hooks/route_to_checklists.py`
- Modify: `template/.claude/hooks/stage_checklist.py`
- Modify: `template/.claude/rules/single-agent-workflow.md` (секция Gates)
- Modify: `template/.claude/rules/user-feedback.md`
- Modify: `template/.claude/tools/task_status.py` (`_gate_block`)
- Test: `app/tests/env/test_route_hook.py`, `app/tests/env/test_stage_checklist.py`,
  `app/tests/env/test_agent_capabilities.py`, `app/tests/env/test_task_status_cli.py`

**Interfaces:**
- Consumes: `parse_approval`, `task_folders` из `gate_phrases.py` (Task 1).
- Produces: поведение хуков и тексты правила/ошибки (ниже).

- [ ] **Step 1: Обновить тесты под новый контракт (падающие)**

`test_route_hook.py`:
- В `test_gate_reminder_only_when_task_has_gates` проверять:
  `"STOP the turn" in context`, `"Одобряю" in context`,
  `"never call approve" in context.lower()`.
- Добавить `test_approval_phrase_is_not_task_routing`: для проекта с задачей и
  гейтом `m.build_output({"prompt": "Одобряю", "cwd": str(root)}) == {}`.
- Добавить `test_alphanumeric_task_folder`: каталог
  `tasks/task##pwe2e-261203-114342`, у задачи `gate: true`
  (`_set_first_stage_gate`), промпт
  `"Выполни задачу tasks/task##pwe2e-261203-114342"` → контекст содержит
  `.claude/checklists/analyst.md` и `Gates:`.

`test_stage_checklist.py`:
- Добавить `test_alphanumeric_task_folder`: переименовать каталог в
  `task##pwe2e-261203-114342`, команда
  `task_status.py tasks/task##pwe2e-261203-114342 develop running` → в контексте
  `REGISTER-RULE`.

`test_agent_capabilities.py`:
- В `test_single_agent_rule_documents_gates` проверять `"## Gates"`,
  `"gate: true"`, `"awaiting_user"`, `"Stop the turn"`, `"Одобряю"`,
  `"Do not treat arbitrary user"`, `"Never call `approve`"`.
- Добавить `test_user_feedback_rule_covers_manual_gate_feedback`: в
  `rules/user-feedback.md` есть `"manually run session"`, `"USER_FEEDBACK.md"`
  и `"append-only"`.

`test_task_status_cli.py`:
- В `test_gate_error_tells_to_stop_not_self_approve` дополнительно проверить
  `"Одобряю" in msg`, `"монитор" in msg.lower()`,
  `"не вызывайте approve" in msg.lower()`, `"<task_dir>" not in msg`.

- [ ] **Step 2: Запустить тесты — убедиться, что падают**

Run: `.venv/Scripts/python.exe -m pytest app/tests/env/test_route_hook.py app/tests/env/test_stage_checklist.py app/tests/env/test_agent_capabilities.py app/tests/env/test_task_status_cli.py -q`
Expected: FAIL на новых проверках.

- [ ] **Step 3: Перевести хуки на общий `task_folders`**

`route_to_checklists.py`:
- В начало после импортов:
  `sys.path.insert(0, str(Path(__file__).resolve().parent))`;
  `from gate_phrases import parse_approval, task_folders`.
- Удалить локальный `_TASK_PROMPT_RE`.
- В `build_output` после проверки `prompt`:
  `if parse_approval(prompt)[0]: return {}`;
  `folders = task_folders(prompt)`; `if not folders: return {}`;
  `folder = folders[0]`.
- Текст гейт-напоминания заменить на:
  `"Gates: after a stage with gate: true is done, STOP the turn - in a manual "
  "session the user confirms in the chat with the exact phrase «Одобряю» "
  "(the gate hook writes approved and tells you to continue); in an autonomous "
  "run the user confirms in the monitor/Telegram. Never call approve or edit "
  "approved yourself."`

`stage_checklist.py`:
- Добавить `sys.path.insert(...)` и `from gate_phrases import task_folders`.
- Удалить `_TASK_FOLDER_RE`; заменить `folders = _TASK_FOLDER_RE.findall(command)`
  на `folders = task_folders(command)`.

- [ ] **Step 4: Обновить правило и сообщение гейта**

`single-agent-workflow.md`, секция Gates — заменить целиком на:

```markdown
## Gates
A stage may have `gate: true` - the user must confirm it before the next enabled stage starts.
`gate`/`approved` belong to the task wizard and the application; never change them yourself.

Whole-task mode (no `TASK_STAGE`):
1. Complete the gated stage as usual and mark it `done`.
2. **Stop the turn.** Do not move the next stage to `running`. Tell the user the gate is
   waiting and how to confirm:
   - manual session (the user is in the chat): reply with the exact phrase `Одобряю`
     (or `Подтверждаю гейт` / `Approve gate`); the gate hook writes `approved: true` and
     returns the continuation instruction;
   - autonomous run: confirm in the monitor or Telegram; the application writes
     `approved: true` and starts a new run.
3. Never call `approve` and never edit `approved` yourself. Do not treat arbitrary user
   text ("continue", "ok", a question) as approval: only the gate hook's confirmation or
   `approved: true` already in `task.json` counts.
4. If the gate hook confirmed the gate or `task.json` already has `approved: true`,
   continue from the first enabled stage that is not `done`; completed stages are not
   repeated.
5. If the user asks for changes, return the gated stage to `pending`
   (`task_status.py ... <stage> pending`), append the feedback to `USER_FEEDBACK.md` and
   redo the stage. Do not start the next stage.
6. If `task_status.py` refuses to start the next stage with a "гейт не пройден" error,
   that is the gate, not an obstacle to work around: stop and wait for the user.

Stage-scoped mode (`TASK_STAGE` is set): the runner starts one stage per process and
handles gates itself; complete your stage and stop as usual.
```

`user-feedback.md` — добавить в конец раздела:

```markdown
In a manually run session, gate feedback is typed in the chat. Before redoing the
gated stage, append the user's note to `USER_FEEDBACK.md` (append-only - never
rewrite or delete existing content) and return the stage to `pending`.
```

`task_status.py`, `_gate_block` — текст ошибки:

```python
return (
    f"гейт не пройден: этап '{s['name']}' требует подтверждения "
    f"пользователя перед запуском '{target_stage}'. Остановитесь и дождитесь "
    f"решения пользователя: в ручной сессии — ответ «Одобряю» в чате "
    f"(хук запишет approved), в автономной — монитор или Telegram. "
    f"Не вызывайте approve самостоятельно.")
```

- [ ] **Step 5: Запустить тесты — убедиться, что проходят**

Run: `.venv/Scripts/python.exe -m pytest app/tests/env/test_route_hook.py app/tests/env/test_stage_checklist.py app/tests/env/test_agent_capabilities.py app/tests/env/test_task_status_cli.py -q`
Expected: PASS.

- [ ] **Step 6: Коммит**

```bash
git add template/.claude/hooks/route_to_checklists.py template/.claude/hooks/stage_checklist.py template/.claude/rules/single-agent-workflow.md template/.claude/rules/user-feedback.md template/.claude/tools/task_status.py app/tests/env/test_route_hook.py app/tests/env/test_stage_checklist.py app/tests/env/test_agent_capabilities.py app/tests/env/test_task_status_cli.py
git commit -m "feat(template): протокол гейта для ручного прогона и каталоги task##..." \
  -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 4: Синк статусов ручных задач в мониторе

**Files:**
- Modify: `app/web/start.js` (`syncRunningProjects`, инициализация, интервал)
- Test: `app/tests/env/test_start_page.py`

**Interfaces:**
- Produces: `async function syncProjects()` — читает `/api/env/tree`, для каждого
  проекта вызывает `POST /api/env/projects/<id>/refresh`, затем перерисовывает
  дерево и стеки; вызывается при загрузке и раз в 5 минут.

- [ ] **Step 1: Написать/обновить падающий тест**

Добавить в `test_start_page.py`:

```python
def test_start_js_syncs_all_projects(tmp_path):
    client = _client(tmp_path)
    js = client.get("/static/start.js").text
    assert "async function syncProjects" in js
    assert "/api/env/tree" in js
    assert "data.projects" in js
    assert "setInterval(syncProjects, 5 * 60 * 1000)" in js
    assert "syncProjects();" in js          # вызов при загрузке страницы
```

- [ ] **Step 2: Запустить тест — убедиться, что падает**

Run: `.venv/Scripts/python.exe -m pytest app/tests/env/test_start_page.py::test_start_js_syncs_all_projects -q`
Expected: FAIL.

- [ ] **Step 3: Реализовать синк всех проектов в `app/web/start.js`**

- Заменить `syncRunningProjects` на `async function syncProjects()`:
  ```js
  // Раз в 5 минут и при загрузке подтягиваем task.json → БД по всем проектам:
  // ручной прогон идёт вне стека, иначе монитор показывал бы planned.
  async function syncProjects() {
    try {
      const r = await fetch("/api/env/tree");
      if (!r.ok) return;
      const data = await r.json();
      for (const proj of data.projects || []) {
        await fetch(`/api/env/projects/${proj.id}/refresh`, { method: "POST" });
      }
      await renderTree();
      await renderStacks();
    } catch (e) {
      console.error("sync projects error", e);
    }
  }
  ```
- В `DOMContentLoaded` добавить `syncProjects();` после
  `renderTree(); renderStacks();`.
- `setInterval(syncRunningProjects, 5 * 60 * 1000)` → `setInterval(syncProjects, 5 * 60 * 1000)`.

- [ ] **Step 4: Запустить тесты — убедиться, что проходят**

Run: `.venv/Scripts/python.exe -m pytest app/tests/env/test_start_page.py -q`
Expected: PASS.

- [ ] **Step 5: Коммит**

```bash
git add app/web/start.js app/tests/env/test_start_page.py
git commit -m "feat(web): синк task.json в БД для ручных задач при загрузке и раз в 5 минут" \
  -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 5: Документация, выкатка и проверка

**Files:**
- Modify: `README.md` (раздел «Ручной запуск»)
- Modify: `template/README.md` (список хуков)

- [ ] **Step 1: Обновить README**

В раздел «Ручной запуск» после абзаца про перехват промпта добавить:

```markdown
**Подтверждение гейта в ручном прогоне.** Агент останавливается после этапа с
`gate: true`. Проверьте артефакт этапа и ответьте в чате точной фразой
«Одобряю» (варианты: «Подтверждаю гейт», `Approve gate`) — хук
`gate_approve.py` запишет `approved: true` в `task.json`, и агент продолжит с
первого невыполненного этапа. Замечание пишите обычным текстом: агент вернёт
этап в работу и допишет замечание в `USER_FEEDBACK.md`. В автономном режиме
подтверждение по-прежнему в мониторе или Telegram. Статусы ручных задач монитор
подтягивает из `task.json` при загрузке и раз в 5 минут.
```

В `template/README.md` в список `hooks/` добавить:

```markdown
  - `gate_approve.py` + `gate_phrases.py` - UserPromptSubmit hook: confirms a
    gate in a manually run session by the exact phrase `Одобряю` (or
    `Подтверждаю гейт` / `Approve gate`) and writes `approved: true` via
    `task_status.py`; silent in stage-scoped mode (`TASK_STAGE`);
```

- [ ] **Step 2: Прогнать весь затронутый набор тестов**

Run:
`.venv/Scripts/python.exe -m pytest app/tests/env/test_gate_approve_hook.py app/tests/env/test_route_hook.py app/tests/env/test_stage_checklist.py app/tests/env/test_agent_capabilities.py app/tests/env/test_task_status_cli.py app/tests/env/test_start_page.py -q`
Expected: PASS (все).

- [ ] **Step 3: Проверить хук end-to-end на временном проекте (не на живом гейте)**

Из корня репозитория выполнить:

```bash
.venv/Scripts/python.exe - <<'PY'
import json, subprocess, sys, tempfile
from pathlib import Path

root = Path(tempfile.mkdtemp())
d = root / "tasks" / "task##tmp-1"
d.mkdir(parents=True)
(d / "task.json").write_text(json.dumps({"stages": [
    {"name": "analyze", "enabled": True, "gate": True,
     "status": "done", "approved": False},
    {"name": "develop", "enabled": True, "gate": False,
     "status": "pending", "approved": False},
]}, ensure_ascii=False), encoding="utf-8")
event = json.dumps({"prompt": "Одобряю", "cwd": str(root)},
                   ensure_ascii=False)
out = subprocess.run(
    [sys.executable, "template/.claude/hooks/gate_approve.py"],
    input=event, capture_output=True, text=True, encoding="utf-8")
print(out.stdout)
assert "approved" in json.loads(out.stdout)["hookSpecificOutput"]["additionalContext"]
assert json.loads((d / "task.json").read_text(encoding="utf-8"))["stages"][0]["approved"] is True
print("OK")
PY
```

Expected: JSON с `additionalContext`, содержащим `approved`, и строка `OK`.
Временный каталог создаётся в системном temp и не попадает в репозиторий.

- [ ] **Step 4: Выкатить окружение в `D:\projects\test`**

Монитор запущен на `127.0.0.1:8765` (проверено). Выполнить:

```bash
curl -s -X POST http://127.0.0.1:8765/api/env/projects/1/update-env \
  -H "Content-Type: application/json" -d "{}"
```

Expected: ответ без `"status": "error"` в `events`; затем проверить:
- `D:\projects\test\.claude\hooks\gate_approve.py` существует;
- в `D:\projects\test\.claude\settings.json` есть `gate_approve.py`;
- в `D:\projects\test\.claude\rules\single-agent-workflow.md` есть
  «Одобряю»;
- `D:\projects\test\tasks\task##pwe2e-261203-114342\task.json` не изменён:
  `analyze.approved` остаётся `false` (живой гейт подтверждает пользователь).

- [ ] **Step 5: Коммит документации**

```bash
git add README.md template/README.md
git commit -m "docs: подтверждение гейта в ручном прогоне из чата" \
  -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

## Итоговое состояние

- Ручной прогон: остановка на гейте, подтверждение фразой в чате, продолжение в
  той же сессии; замечания — текстом.
- Автономный прогон: без изменений (approve в мониторе/Telegram, новый прогон).
- Монитор видит статусы ручных задач без ручной кнопки «Обновить».
- Все изменения закоммичены локально в `main`; push не выполняется.
