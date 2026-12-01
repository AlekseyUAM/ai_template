# Docker-проект с файловой ИБ: монтирование каталога базы — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Пользователь выбрал **native execution без субагентов** (superpowers:executing-plans) и коммит в `master` локально.

**Goal:** Docker-проект AgentMon умеет работать с файловой ИБ 1С: каталог базы на хосте монтируется в контейнер как `/db`, мастер передаёт `db_dir`, e2e проходит и на файловой базе.

**Architecture:** Новое поле `db_dir` повторяет контракт `license_dir`: принимается в теле создания, валидируется на сервере, кладётся в `conn` проекта и превращается в bind-mount `-v {db_dir}:/db` в `DockerBackend`. Строка подключения задаётся в контейнерных путях (`File=/db;`). E2E выводит ожидаемый `db_kind` из строки подключения и проверяет mount в контейнере.

**Tech Stack:** Python 3.10+, FastAPI, pytest, Playwright (e2e), Docker CLI, ванильный JS фронтенда.

**Spec:** `docs/superpowers/specs/2026-12-01-docker-file-infobase-mount-design.md`

## Global Constraints

- Целевой путь монтирования в контейнере — ровно `/db`, read-write (без `:ro`).
- Имя поля в API/теле создания — `db_dir`; ключ в файле e2e — `КаталогБД`.
- `db_dir` допустим только для `backend="docker"`; для остальных — HTTP 400 с текстом, содержащим «только для docker».
- Для локального docker-демона (`docker_host_from_conn(conn) is None`) каталог обязан существовать (`Path(db_dir).is_dir()`), иначе HTTP 400 с текстом «каталог БД не найден».
- Для удалённого docker-демона локальная проверка каталога пропускается (путь на удалённом хосте).
- Пустая строка/пробелы в `db_dir` означают «не задано» (`None`), mount не добавляется.
- Серверная ИБ (`Srvr/Ref`), local и ssh не меняются.
- Изменение `db_dir` у уже созданного проекта не пересоздаёт контейнер — параметр фиксируется при создании.
- Клиент 1С в контейнере для файловой базы требует лицензию; это проверяется spike'ом, код от этого не зависит.

## Review Focus

1. **Windows-путь с пробелами/двоеточием** (`C:\Program Files\...`, `D:\bases\test`) — спецификация `-v` должна оставаться одним аргументом `{db_dir}:/db`; тест в Task 1.
2. **Удалённый docker-демон и несуществующий локально путь** — проверка `Path.is_dir()` должна пропускаться, иначе валидный проект отклоняется; тест в Task 2.
3. **`db_dir` для local/ssh** — должен быть 400, а не молчаливое игнорирование; тест в Task 2.
4. **Существующий, но пустой каталог** — валидация проверяет только существование, не содержимое (не пытаемся распознать базу); тест в Task 2.
5. **Левое значение `db_dir` при переключении бэкенда в мастере** — для не-docker тело не должно отправлять `db_dir`, иначе сервер вернёт 400; тест в Task 3.

---

## Preflight: Spike (образ и лицензия) — выполняется до кода

- [ ] **Шаг 1: Собрать образ из дистрибутива**

Запущено в фоне (уже):
```bash
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -u -c "
import sys; sys.path.insert(0, 'app/src')
from agentmon.env import docker_image
for line in docker_image.build_agent_image(
        r'C:\Users\print\Downloads\server64_with_all_clients_8_3_27_2170.zip',
        '8.3.27.2170'):
    print(line, end='', flush=True)
"
```
Ожидается: `Successfully tagged ai1c-agent:8.3.27.2170`; `docker images ai1c-agent:8.3.27.2170` непуст.

- [ ] **Шаг 2: Проверить файловую базу и лицензию в контейнере**

```bash
docker run -d --name spike-db \
  -v "D:\bases\test:/db" \
  -v "C:\ProgramData\1C\licenses:/var/1C/licenses" \
  ai1c-agent:8.3.27.2170 sleep infinity
docker exec spike-db sh -c 'pgrep -x Xvfb >/dev/null || setsid Xvfb :99 -screen 0 1024x768x24 >/tmp/xvfb.log 2>&1'
docker exec -e DISPLAY=:99 spike-db sh -c 'ls -la /db | head; timeout 300 1cv8 DESIGNER /F /db /DisableStartupDialogs /DumpConfigToFiles /tmp/dump-out; echo rc=$?'
docker exec spike-db sh -c 'find /tmp/dump-out -type f | head -n 5'
docker rm -f spike-db
```
Ожидается: `rc=0` и непустой `/tmp/dump-out`. Если в логе ошибка лицензии — зафиксировать в отчёте и решить лицензирование (`license_server` / файлы в каталоге лицензий) до прогона e2e. Код mount'а от этого не зависит.

---

## Task 1: Mount `db_dir` в DockerBackend и фабрике

**Files:**
- Modify: `app/src/agentmon/backends/docker.py` — константа `DB_MOUNT`, параметр `db_dir`, bind-mount.
- Modify: `app/src/agentmon/backends/factory.py:19-27` — передать `db_dir` из `project.conn`.
- Test: `app/tests/test_backend_docker.py`

**Interfaces:**
- Produces: `DockerBackend(..., db_dir: str | None = None)`; при заданном `db_dir` в `docker run` добавляется ровно один аргумент `-v` со значением `f"{db_dir}:{DB_MOUNT}"`, где `DB_MOUNT = "/db"`.
- Produces: `BackendRegistry` (фабрика по умолчанию) передаёт `db_dir=(project.conn or {}).get("db_dir")`.

- [ ] **Step 1: Написать падающий тест на bind-mount**

Добавить в `app/tests/test_backend_docker.py` рядом с `test_backend_container_spec_license_bind`:

```python
def test_backend_container_spec_db_bind(tmp_path):
    fake = FakeRun(routes=[
        ("docker images -q", 0, "abc\n", ""),
        ("docker inspect", 1, "", "No such object"),
    ])

    def fake_spawn(cmd, cwd, env=None):
        return _FakePty(cmd, cwd)

    db = tmp_path / "file base"
    db.mkdir()
    backend = DockerBackend("/workspace", claude_cmd="claude", run=fake,
                            spawn_fn=fake_spawn, db_dir=str(db))
    backend.check()
    cmd = fake.called_with("docker run")[0]
    assert f"{db}:/db" in cmd, cmd


def test_backend_no_db_without_db_dir():
    fake = FakeRun(routes=[
        ("docker images -q", 0, "abc\n", ""),
        ("docker inspect", 1, "", "No such object"),
    ])

    def fake_spawn(cmd, cwd, env=None):
        return _FakePty(cmd, cwd)

    backend = DockerBackend("/workspace", claude_cmd="claude", run=fake,
                            spawn_fn=fake_spawn)
    backend.check()
    joined = " ".join(fake.called_with("docker run")[0])
    assert ":/db" not in joined
```

- [ ] **Step 2: Убедиться, что тест падает**

Run: `.venv/Scripts/python.exe -m pytest app/tests/test_backend_docker.py -k db_bind -v`
Expected: FAIL — `TypeError: __init__() got an unexpected keyword argument 'db_dir'`.

- [ ] **Step 3: Реализовать**

В `app/src/agentmon/backends/docker.py`:
- Константа рядом с `DEFAULT_WORKDIR`:
  ```python
  DB_MOUNT = "/db"
  ```
- В `DockerBackend.__init__` добавить параметр `db_dir: str | None = None` после `license_dir`.
- После блока `license_dir`:
  ```python
  if db_dir:
      extra_volumes.append(f"{db_dir}:{DB_MOUNT}")
  ```

В `app/src/agentmon/backends/factory.py` в лямбде `docker_factory`:
```python
db_dir=(project.conn or {}).get("db_dir"),
```

- [ ] **Step 4: Убедиться, что тесты проходят**

Run: `.venv/Scripts/python.exe -m pytest app/tests/test_backend_docker.py -k db_bind -v`
Expected: PASS; тест без `db_dir` тоже PASS.

- [ ] **Step 5: Коммит**

```bash
git add app/src/agentmon/backends/docker.py app/src/agentmon/backends/factory.py app/tests/test_backend_docker.py
git commit -m "feat(docker): монтировать каталог файловой ИБ в /db"
```

---

## Task 2: API создания — валидация `db_dir` и сохранение в `conn`

**Files:**
- Modify: `app/src/agentmon/env/project_api.py:205-237` (после блока `license_dir`, до `_provisioner_for`).
- Test: `app/tests/env/test_docker_create.py` (docker-сценарии), `app/tests/env/test_project_api.py` (local-сценарий).

**Interfaces:**
- Consumes: тело создания с полем `db_dir` (строка или null).
- Produces: при успешном создании docker-проекта `ProjectRegistry` хранит `conn["db_dir"] == str(db_dir)`; `_provisioner_for` получает `conn` с `db_dir`.
- Produces: при `backend != "docker"` и непустом `db_dir` — HTTP 400, detail содержит «только для docker».
- Produces: при локальном демоне и отсутствующем каталоге — HTTP 400, detail содержит «каталог БД не найден».

- [ ] **Step 1: Написать падающие тесты**

В `app/tests/env/test_project_api.py` рядом с `test_license_dir_rejected_for_local`:

```python
def test_db_dir_rejected_for_local(tmp_path):
    c, _, _ = make_client(tmp_path)
    body = _local_body(tmp_path, db_dir=str(tmp_path))
    r = c.post("/api/env/projects/create", json=body)
    assert r.status_code == 400
    assert "только для docker" in r.json()["detail"]
```

В `app/tests/env/test_docker_create.py`:

```python
def _docker_body(tmp_path, name, **extra):
    return {
        "name": name,
        "path": "/workspace",
        "identifier": "dev001",
        "email": "dev@example.com",
        "platform_version": "8.3.25",
        "db_kind": "file",
        "db_connection": "File=/db",
        "web_publication": "",
        "mcp_ids": [],
        "agents": [],
        "backend": "docker",
        "conn": {"image": "ai1c-agent:latest"},
        **extra,
    }


def test_db_dir_missing_rejected_for_local_docker_host(tmp_path):
    rec = RecordingProvisioner()
    backends = BackendRegistry(
        "claude", docker_factory=lambda project: SimpleNamespace(provisioner=rec))
    client, _, _ = make_client(tmp_path, SimpleNamespace(backends=backends))
    missing = str(tmp_path / "no-such-base")
    r = client.post("/api/env/projects/create",
                    json=_docker_body(tmp_path, "dockerproject3", db_dir=missing))
    assert r.status_code == 400
    assert "каталог БД не найден" in r.json()["detail"]


def test_db_dir_saved_to_conn(tmp_path):
    rec = RecordingProvisioner()
    backends = BackendRegistry(
        "claude", docker_factory=lambda project: SimpleNamespace(provisioner=rec))
    client, registry, _ = make_client(tmp_path, SimpleNamespace(backends=backends))
    base = tmp_path / "base"
    base.mkdir()
    r = client.post("/api/env/projects/create",
                    json=_docker_body(tmp_path, "dockerproject4", db_dir=str(base)))
    assert r.status_code == 200, r.text
    p = registry.list()[0]
    assert p.conn["db_dir"] == str(base)


def test_db_dir_empty_dir_accepted(tmp_path):
    rec = RecordingProvisioner()
    backends = BackendRegistry(
        "claude", docker_factory=lambda project: SimpleNamespace(provisioner=rec))
    client, _, _ = make_client(tmp_path, SimpleNamespace(backends=backends))
    base = tmp_path / "empty-base"
    base.mkdir()
    r = client.post("/api/env/projects/create",
                    json=_docker_body(tmp_path, "dockerproject5", db_dir=str(base)))
    assert r.status_code == 200, r.text


def test_db_dir_remote_docker_host_skips_local_check(tmp_path):
    rec = RecordingProvisioner()
    backends = BackendRegistry(
        "claude", docker_factory=lambda project: SimpleNamespace(provisioner=rec))
    client, registry, _ = make_client(tmp_path, SimpleNamespace(backends=backends))
    r = client.post("/api/env/projects/create",
                    json=_docker_body(tmp_path, "dockerproject6",
                                      conn={"host": "server.example.com"},
                                      db_dir=r"D:\remote\base"))
    assert r.status_code == 200, r.text
    assert registry.list()[0].conn["db_dir"] == r"D:\remote\base"
```

- [ ] **Step 2: Убедиться, что тесты падают**

Run: `.venv/Scripts/python.exe -m pytest app/tests/env/test_project_api.py -k db_dir app/tests/env/test_docker_create.py -k db_dir -v`
Expected: FAIL — detail не содержит ожидаемого текста / `KeyError: 'db_dir'`.

- [ ] **Step 3: Реализовать в `_prepare_install`**

После блока `license_dir` (перед `ci_raw`):

```python
db_dir = (body.get("db_dir") or "").strip() or None
if db_dir:
    if backend != "docker":
        raise HTTPException(
            status_code=400,
            detail="db_dir поддерживается только для docker")
    if (docker_host_from_conn(conn) is None
            and not Path(db_dir).is_dir()):
        raise HTTPException(
            status_code=400,
            detail=f"каталог БД не найден: {db_dir}")
    conn = {**dict(conn or {}), "db_dir": db_dir}
    body = {**body, "conn": conn}
```

- [ ] **Step 4: Убедиться, что тесты проходят**

Run: `.venv/Scripts/python.exe -m pytest app/tests/env/test_project_api.py -k db_dir app/tests/env/test_docker_create.py -k db_dir -v`
Expected: PASS (5 tests). Затем весь файл: `.venv/Scripts/python.exe -m pytest app/tests/env/test_project_api.py app/tests/env/test_docker_create.py -q`
Expected: PASS.

- [ ] **Step 5: Коммит**

```bash
git add app/src/agentmon/env/project_api.py app/tests/env/test_project_api.py app/tests/env/test_docker_create.py
git commit -m "feat(api): принимать db_dir для docker-проектов"
```

---

## Task 3: Поле «Каталог БД на хосте» в мастере

**Files:**
- Modify: `app/web/project-wizard.html` — блок «База», поле `#dbDirField`/`#dbDir`.
- Modify: `app/web/project-wizard.js` — `syncBackend()` и тело создания.
- Test: `app/tests/env/test_project_wizard_page.py`

**Interfaces:**
- Produces: в HTML есть `id="dbDir"` и контейнер `id="dbDirField"` (скрыт по умолчанию).
- Produces: поле видимо только при `backend === "docker"` (управляется в `syncBackend`).
- Produces: тело создания содержит `db_dir` — `trim()` значения `#dbDir` или `null`; при не-docker бэкенде — всегда `null`.

- [ ] **Step 1: Написать падающие тесты страницы**

В `app/tests/env/test_project_wizard_page.py`:

```python
def test_html_has_db_dir_field():
    h = _html()
    assert 'id="dbDir"' in h
    assert 'id="dbDirField"' in h


def test_js_sends_db_dir_and_hides_for_non_docker():
    js = _js()
    assert "db_dir" in js
    assert "File=/db" in js
    assert 'backend === "docker"' in js
```

- [ ] **Step 2: Убедиться, что тесты падают**

Run: `.venv/Scripts/python.exe -m pytest app/tests/env/test_project_wizard_page.py -k db_dir -v`
Expected: FAIL — нет `id="dbDir"` / нет `db_dir` в JS.

- [ ] **Step 3: Реализовать HTML**

В секции «База» после `#dbDockerHint` (до блока пользователя/пароля):

```html
<div class="field-group" id="dbDirField" hidden style="margin-top:12px;">
  <label>
    <span class="label-text">Каталог БД на хосте (Docker)</span>
    <input id="dbDir" type="text" placeholder="D:\bases\test">
  </label>
  <p class="mcp-hint">
    Монтируется в контейнер как <code>/db</code>. В строке подключения
    укажите <code>File=/db;</code> (или <code>File=/db/&lt;подкаталог&gt;;</code>).
  </p>
</div>
```

- [ ] **Step 4: Реализовать JS**

В `syncBackend()` рядом с `dbDockerHint`:

```javascript
const dbDirField = document.getElementById("dbDirField");
if (dbDirField) dbDirField.hidden = !inContainer;
```

В теле создания (рядом с `license_dir`):

```javascript
body.db_dir = body.backend === "docker"
  ? (document.getElementById("dbDir").value.trim() || null)
  : null;
```

- [ ] **Step 5: Убедиться, что тесты проходят**

Run: `.venv/Scripts/python.exe -m pytest app/tests/env/test_project_wizard_page.py -q`
Expected: PASS.

- [ ] **Step 6: Коммит**

```bash
git add app/web/project-wizard.html app/web/project-wizard.js app/tests/env/test_project_wizard_page.py
git commit -m "feat(web): поле каталога файловой БД в мастере docker-проекта"
```

---

## Task 4: E2E — файловая база и проверка mount

**Files:**
- Modify: `app/tests/web/test_project_docker_wizard_e2e.py`
- Modify (локально, gitignored): `tmp/project_docker.md`
- Modify: `README.md` (раздел про Docker-проект) — одна фраза о файловой ИБ.

**Interfaces:**
- Consumes: `КаталогБД` — необязательный ключ файла e2e; `СтрокаПодключения` — контейнерный путь (`File=/db;`).
- Produces: `parse_project_md(...)["db_dir"]` — строка (пустая, если ключа нет).
- Produces: `_assert_project_api` ожидает `db_kind = infer_db_kind(spec["db_connection"])`.
- Produces: `_assert_create_body` проверяет `body["db_dir"] == (spec["db_dir"] or None)`.
- Produces: `_assert_container_files` при заданном `db_dir` проверяет `/db` в контейнере.

- [ ] **Step 1: Обновить парсер и фикстуры теста**

В `parse_project_md` добавить ключ:

```python
"db_dir": (fields.get("КаталогБД") or "").strip(),
```

В `_fill_wizard` после заполнения `#dbPassword`:

```python
if spec["db_dir"]:
    expect(page.locator("#dbDirField")).to_be_visible()
    page.fill("#dbDir", spec["db_dir"])
else:
    expect(page.locator("#dbDirField")).to_be_hidden()
```

В словарь `expected_inputs` добавить (только при `spec["db_dir"]`):

```python
if spec["db_dir"]:
    expected_inputs["#dbDir"] = spec["db_dir"]
```

- [ ] **Step 2: Обновить проверки тела и API**

В `_assert_create_body`:

```python
assert body.get("db_dir") == (spec["db_dir"] or None), body.get("db_dir")
```

В `_assert_project_api` заменить жёсткий серверный assert:

```python
from agentmon.env.project_checks import infer_db_kind
...
assert project.get("db_kind") == infer_db_kind(spec["db_connection"])
```

В `_assert_container_files` после `_await_container(container)`:

```python
if spec["db_dir"]:
    result = _exec(container, "test", "-d", "/db", check=False)
    assert result.returncode == 0, "нет /db в контейнере — mount не применён"
    found = _exec(
        container, "sh", "-c",
        "find /db -maxdepth 2 -name 1Cv8.1CD | head -n 1").stdout.strip()
    assert found, "в /db нет файловой ИБ 1Cv8.1CD"
```

- [ ] **Step 3: Обновить `tmp/project_docker.md` (локально)**

```
ПутьКДистрибутиву=C:\Users\print\Downloads\server64_with_all_clients_8_3_27_2170.zip
ВерсияПлатформы=8.3.27.2170
КаталогБД=D:\bases\test
СтрокаПодключения=File=/db;
Пользователь=Администратор
Пароль=
```
(`КаталогБД` — новая строка; путь к дистрибутиву — без артефакта `❯`.)

- [ ] **Step 4: Проверить, что модуль e2e собирается и скипается без флага**

Run: `.venv/Scripts/python.exe -m pytest app/tests/web/test_project_docker_wizard_e2e.py -q`
Expected: `skipped` (без `AGENTMON_E2E=1`) без ошибок импорта.

- [ ] **Step 5: Прогнать e2e на файловой базе**

Run:
```bash
AGENTMON_E2E=1 AGENTMON_E2E_CREATE_TIMEOUT=7200 .venv/Scripts/python.exe -m pytest app/tests/web/test_project_docker_wizard_e2e.py -m e2e -q
```
Expected: PASS (при доступной лицензии 1С в контейнере; если spike показал ошибку лицензии — зафиксировать и решить лицензирование до прогона).

- [ ] **Step 6: README**

В bullet про Docker-проект добавить: «Для файловой ИБ каталог базы на хосте монтируется в контейнер как `/db` (поле мастера «Каталог БД на хосте»), в строке подключения укажите `File=/db;`.»

- [ ] **Step 7: Коммит**

```bash
git add app/tests/web/test_project_docker_wizard_e2e.py README.md
git commit -m "test(e2e): docker-проект с файловой ИБ через mount /db"
```

---

## Self-Review

- Spec coverage: цели 1–5 покрыты Task 1–4; не-цели соблюдены (server/local/ssh не трогаем, автопреобразование строки не делаем).
- Типы/имена: `db_dir` (API/тело/conn), `КаталогБД` (spec-файл), `DB_MOUNT="/db"` — совпадают во всех задачах.
- Review Focus: п.1 → Task 1 Step 1; п.2–4 → Task 2 Step 1; п.5 → Task 3 Steps 1, 4.
- Spike не входит в коммиты; он проверяет лицензию и сам mount до прогона e2e.
