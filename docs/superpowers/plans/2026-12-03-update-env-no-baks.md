# update-env без .bak — план реализации

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Исполнение — native (без субагентов), коммиты локально в `main`, без push.

**Goal:** `update-env` больше не создаёт `.bak`; существующие 360 `.bak` в `D:\projects\test` удаляются; восстановление ручных правок — через git проекта.

**Architecture:** Убираем `backup=True` из вызова `put_tree` в `deploy_content` и бэкап из `write_preserving` (функция заменяется на `prov.write_text` в четырёх местах). Provisioner-API `backup()` остаётся как возможность, но вызовов с `backup=True` больше нет. Тесты, ожидавшие `.bak`, переписываются на «перезаписано, `.bak` нет». Затем разовая очистка и живая проверка через перезапущенный монитор.

**Tech Stack:** Python 3 stdlib + pytest; FastAPI-монитор; Git Bash на Windows.

**Spec:** `docs/superpowers/specs/2026-12-03-update-env-no-baks-design.md`

## Global Constraints

- Репозиторий: `D:\projects\ai_template`, ветка `main`. Коммиты только локальные, push не делать.
- Не использовать `git add -A`: в коммит попадают только перечисленные файлы.
- Без субагентов.
- Удалять в `D:\projects\test` только файлы `*.bak`; ничего больше не трогать.
- Живой `task.json` задачи `task##pwe2e-261203-114342` не менять (`analyze.approved` остаётся `false`).
- Монитор после перезапуска обязан подняться: если не поднялся — запустить снова и сообщить; не оставлять порт 8765 мёртвым.
- Python-команды: `.venv/Scripts/python.exe -m pytest ...` из корня репозитория.
- Каждый коммит заканчивается трейлером `Co-Authored-By: Claude Code <noreply@anthropic.com>`.

## Review Focus

1. Пользовательская правка `CLAUDE.md` перезаписывается обновлением, `.bak` не остаётся — тест в Task 1.
2. Пользовательский `.vscode/settings.json` перезаписывается, `.bak` не остаётся — тест в Task 1.
3. Пользовательская правка skill в `.claude/skills/**` перезаписывается, `.bak` не остаётся — тест в Task 1.
4. `README.md` при update не трогается и `.bak` не создаёт — существующий тест `test_update_leaves_readme_untouched`.
5. После удаления `write_preserving` не остаётся импортов/вызовов — падение импорта поймает прогон затронутых тестов; живой update-env подтверждает 0 новых `.bak`.

---

### Task 1: Убрать создание .bak из update-env

**Files:**
- Modify: `app/src/agentmon/env/content.py`
- Modify: `app/src/agentmon/env/scaffold.py`
- Test: `app/tests/env/test_content_deploy.py`
- Test: `app/tests/env/test_scaffold.py`

**Interfaces:**
- Produces: `deploy_content(prov, config, *, update: bool) -> None` без бэкапов.
- Produces: `prov.write_text(path, content)` вместо `write_preserving`; `write_preserving` удалена.
- Produces: `scaffold_layout(prov, project_dir)`, `write_json(prov, path, data)` — без изменений.

- [ ] **Step 1: Переписать тесты под «.bak нет» (падающие)**

`app/tests/env/test_content_deploy.py`:
- Заменить `test_update_backs_up_claude_md` на:

```python
def test_update_overwrites_claude_md_without_bak(prov, tmp_path):
    content.deploy_content(prov, cfg(tmp_path, []), update=False)
    md = tmp_path / "CLAUDE.md"
    md.write_text("моя правка\n", encoding="utf-8")
    content.deploy_content(prov, cfg(tmp_path, []), update=True)
    assert not md.with_name("CLAUDE.md.bak").exists()
    assert "Single-agent" in md.read_text(encoding="utf-8")
```

- Заменить `test_vscode_settings_preserved_on_update` на:

```python
def test_vscode_settings_overwritten_without_bak(prov, tmp_path):
    content.deploy_content(prov, cfg(tmp_path, []), update=False)
    vs = tmp_path / ".vscode" / "settings.json"
    vs.write_text('{"python.defaultInterpreterPath": "/custom/python"}\n', encoding="utf-8")
    content.deploy_content(prov, cfg(tmp_path, []), update=True)
    assert not vs.with_name("settings.json.bak").exists()
    data = json.loads(vs.read_text(encoding="utf-8"))
    assert data["python.defaultInterpreterPath"] == content.venv_python(prov, str(tmp_path))
```

- Заменить `test_update_backs_up_overwritten_template_file` на:

```python
def test_update_overwrites_template_file_without_bak(tmp_path):
    """Ручная правка в .claude при update-env перезаписывается без .bak."""
    from agentmon.env.content import deploy_content
    from agentmon.env.config_schema import EnvConfig, SCHEMA_VERSION

    project = tmp_path / "proj"
    project.mkdir()
    cfg = EnvConfig(
        schema_version=SCHEMA_VERSION, project_name="proj",
        project_dir=str(project), developer_id="i", developer_email="i@e.ru",
        platform_dir="", platform_version="", db_kind="file",
        db_connection="", web_publication="", mcp=[], agents=[])
    deploy_content(LocalProvisioner(), cfg, update=False)
    skill = project / ".claude" / "skills" / "1c-batch" / "SKILL.md"
    assert skill.exists()
    skill.write_text("моя правка\n", encoding="utf-8")

    deploy_content(LocalProvisioner(), cfg, update=True)

    assert not skill.with_name("SKILL.md.bak").exists()
    assert skill.read_text(encoding="utf-8") != "моя правка\n"
```

`app/tests/env/test_scaffold.py`:
- Удалить `write_preserving` из импорта и удалить
  `test_write_preserving_backs_up_on_update`.

- [ ] **Step 2: Запустить тесты — убедиться, что падают**

Run: `.venv/Scripts/python.exe -m pytest app/tests/env/test_content_deploy.py app/tests/env/test_scaffold.py -q`
Expected: FAIL — три теста на отсутствие `.bak` (бэкапы ещё создаются).

- [ ] **Step 3: Убрать бэкапы из деплоя**

`app/src/agentmon/env/content.py`:
- Удалить `from .scaffold import write_preserving`.
- В `deploy_content`:
  `prov.put_tree(str(TEMPLATE_DIR), project_dir, skip=_is_special)` — без `backup=update`;
  комментарий про backup удалить.
- Заменить вызовы:
  - `_render_claude_md`: `prov.write_text(f"{project_dir}/CLAUDE.md", text)`;
  - `_deploy_vscode`: `prov.write_text(f"{project_dir}/.vscode/settings.json", content)`
    (параметр `update` у функции удалить, вызов `_deploy_vscode(prov, project_dir)`);
  - `_render_claude_md`: параметр `update` тоже удалить (он был нужен только
    `write_preserving`), вызов в `deploy_content` — без `update=update`;
  - `deploy_content` settings: `prov.write_text(f"{claude}/settings.json", settings)`;
  - README (внутри `if not update`): `prov.write_text(f"{project_dir}/README.md", _project_readme(config.project_name))`.
- Обновить комментарии в шапке (строки про `write_preserving`), чтобы не описывали
  удалённое поведение.

`app/src/agentmon/env/scaffold.py`:
- Удалить `write_preserving`.

- [ ] **Step 4: Запустить тесты — убедиться, что проходят**

Run: `.venv/Scripts/python.exe -m pytest app/tests/env/test_content_deploy.py app/tests/env/test_scaffold.py app/tests/env/test_installer.py -q`
Expected: PASS.

- [ ] **Step 5: Прогнать подсистему окружения**

Run: `.venv/Scripts/python.exe -m pytest app/tests/env -q`
Expected: без новых падений. Известные средовые падения Windows, не связанные с
изменением: `test_code_index_project::test_validate_local_absolute_and_outside`
и три `test_stream_job` (CRLF). Если появляются другие — разобрать до коммита.

- [ ] **Step 6: Коммит**

```bash
git add app/src/agentmon/env/content.py app/src/agentmon/env/scaffold.py app/tests/env/test_content_deploy.py app/tests/env/test_scaffold.py docs/superpowers/specs/2026-12-03-update-env-no-baks-design.md docs/superpowers/plans/2026-12-03-update-env-no-baks.md
git commit -m "feat(env): update-env больше не создаёт .bak" \
  -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

- [ ] **Step 7: Удалить существующие .bak в `D:\projects\test`**

```bash
find "D:/projects/test" -type f -name '*.bak' -delete
```

Проверить: `find "D:/projects/test" -type f -name '*.bak' | wc -l` → `0`.
`tasks/task##pwe2e-261203-114342/task.json` не изменён, `analyze.approved`
остаётся `false`.

- [ ] **Step 8: Перезапустить монитор (новый код `app/src`)**

- Найти PID, слушающий 8765: `netstat -ano | grep ':8765'`.
- Найти родительский `python run.py` и остановить дерево:
  `taskkill /PID <run.py-pid> /T /F`.
- Запустить заново отдельным процессом:
  `powershell -NoProfile -Command "Start-Process -FilePath 'D:\projects\ai_template\.venv\Scripts\python.exe' -ArgumentList 'run.py' -WorkingDirectory 'D:\projects\ai_template' -RedirectStandardOutput 'D:\projects\ai_template\tmp\monitor.out' -RedirectStandardError 'D:\projects\ai_template\tmp\monitor.err' -WindowStyle Hidden"`.
- Дождаться `HTTP 200` от `http://127.0.0.1:8765/` (опрос до 60 с).
- Если не поднялся — посмотреть `tmp/monitor.err`, запустить снова; не оставлять
  монитор выключенным.

- [ ] **Step 9: Живая проверка update-env**

```bash
curl -s --max-time 300 -X POST http://127.0.0.1:8765/api/env/projects/1/update-env \
  -H "Content-Type: application/json" -d "{}"
```

Expected: `events` без `"status": "error"`; после вызова
`find "D:/projects/test" -type f -name '*.bak' | wc -l` → `0`;
`task.json` не изменён (`analyze.approved` = `false`).

- [ ] **Step 10: Финальный прогон затронутых тестов**

Run: `.venv/Scripts/python.exe -m pytest app/tests/env/test_content_deploy.py app/tests/env/test_scaffold.py app/tests/env/test_installer.py -q`
Expected: PASS.

---

## Итоговое состояние

- `update-env` перезаписывает файлы окружения без `.bak`.
- В `D:\projects\test` нет `.bak`; ручные правки восстанавливаются из git.
- Монитор перезапущен на новом коде; живой update-env проверен.
- Изменения закоммичены локально в `main`; push не выполняется.
