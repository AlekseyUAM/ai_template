# Тесты проекта

В репозитории два независимых набора тестов на pytest:

| Набор | Каталог | Тестов* | Что проверяет |
|-------|---------|---------|---------------|
| AgentMon | `app/tests/` | 1977 + 3 e2e | бэкенд, REST API, веб-UI, подсистему окружения (проекты, задачи, стеки, MCP), хранилище и Telegram |
| Benchmark | `benchmark/tests/` | 142 | раннер бенчмарка, разбор потока Claude Code, метрики, анализ, подготовку окружения |

\* Число собранных тестов (`pytest --collect-only`) на 2026-12-01. При
параметризации количество может меняться.

Обычный прогон **герметичен**: не нужны 1С, Docker, PostgreSQL, сеть и
установленный `claude` — внешние процессы подменяются фейками, база создаётся
временная (SQLite в `tmp_path`). Нужны только Python и git (часть тестов
инициализирует локальные репозитории). Исключение — opt-in e2e-тесты: они
работают с живым AgentMon и создают настоящие проекты.

---

## Быстрый запуск

AgentMon:

```bash
cd app
pip install -e ".[dev]"     # pytest, pytest-asyncio, playwright
python -m pytest -q
```

Benchmark (из корня репозитория):

```bash
# Linux / macOS
.venv/bin/python -m pytest benchmark/tests -q

# Windows
.venv\Scripts\python.exe -m pytest benchmark\tests -q
```

Полезные варианты:

```bash
cd app
python -m pytest tests/env -q               # только подсистема окружения
python -m pytest tests/test_monitor.py -q   # один модуль
python -m pytest -m "not e2e" -q            # если включён AGENTMON_E2E
```

### Конфигурация

- `app/pytest.ini`: `pythonpath = src`, `testpaths = tests`,
  `asyncio_mode = auto`, зарегистрирован маркер `e2e`, подавлены сторонние
  `DeprecationWarning` (свои предупреждения остаются видимыми).
- `app/tests/conftest.py`: подменяет глобальный конфиг AgentMon для
  `TestClient` — `HOST = testserver`, `TOKEN = None`, `ALLOWED_HOSTS = []`.
- `benchmark/tests/conftest.py`: добавляет `benchmark/` в `sys.path`, чтобы
  тесты импортировали модули раннера напрямую.
- Конфигурации CI в репозитории нет — наборы запускаются локально.

### Принципы

- **Фейки вместо внешних систем.** Docker, SSH/SFTP, PTY, `claude`, платформа
  1С, `strata`, PostgreSQL и сеть в обычном прогоне не вызываются: тесты
  подменяют `subprocess.run` (`FakeRun`), каналы и процессы (`FakeBackends`,
  `FakeProvisioner`), пишут фейковые исполняемые файлы.
- **Изоляция файлов.** Все данные — в `tmp_path`; файлы репозитория тесты не
  изменяют.
- **Тесты читают `template/`** (содержимое окружения, хуки) по относительному
  пути от корня рабочей копии, поэтому запускать набор нужно из репозитория.
- **Docstring модуля** описывает, что и как проверяется, — это первое место для
  понимания конкретного файла.

---

## AgentMon (`app/tests/`)

### Обзор каталогов

| Каталог | Тестов | Содержание |
|---------|--------|------------|
| `tests/env/` | 1190 | подсистема окружения: мастера проектов и задач, MCP, code index, стеки, контент шаблона, инструменты |
| `tests/*.py` | 708 | ядро монитора и API, бэкенды local/ssh/docker, очередь, наблюдатель, хранилище, bootstrap |
| `tests/store/` | 50 | схема и репозитории БД, диалект SQLite/PostgreSQL |
| `tests/telegram/` | 29 | бот, клиент Bot API, обработчики, нотификатор, отчёты |
| `tests/web/` | 3 (e2e) | сквозные сценарии через браузер, включаются только с `AGENTMON_E2E=1` |

### Ядро, API и бэкенды (`tests/*.py`)

| Файлы | Что покрывают |
|-------|---------------|
| `test_api.py` (24) | REST API: CRUD проектов, валидации и ошибки, запуск/остановка очереди, websocket сессий, инвалидация бэкенда при смене пути/хоста, эндпоинт версии |
| `test_auth.py` (6) | токен `X-Agentmon-Token`, проверка `Host`/`Origin`, allowlist хостов, требование токена при широком bind |
| `test_app_smoke.py`, `test_version.py`, `test_models.py`, `test_paths.py`, `test_pricing.py`, `test_config_telegram.py` | сборка точки входа, fingerprint кода и признак устаревшего процесса, модели, пути, расчёт стоимости, конфиг Telegram |
| `test_backend_docker.py` (270), `test_backend_ssh.py` (32), `test_backend_local.py` (22), `test_backend_factory.py` (28) | реестр бэкендов и кэширование, PTY-агенты, SSH-каналы/SFTP, Docker: идентичность и жизненный цикл контейнера, повторные попытки, файлы |
| `test_provisioner_local.py` (16), `test_provisioner_ssh.py` (26) | файловые операции и выполнение команд провижионеров |
| `test_monitor.py` (33), `test_dispatcher.py` (19), `test_queue.py` (7), `test_observer.py` (23) | запись прогонов, примирение после рестарта, остановка, порядок очереди и ретраи, наблюдение за JSONL-сессиями |
| `test_registry.py` (24), `test_run_store.py`, `test_telegram_store.py` | реестр проектов: нормализация путей, дубликаты, обновление/удаление; хранилища прогонов |
| `test_monitor_remote.py`, `test_runner_detached.py`, `test_run_launcher.py`, `test_run_wrapper.py`, `test_detached_fixes.py`, `test_pid_reuse.py`, `test_restart_reconcile.py` | удалённый запуск через локальные ssh/docker CLI, detached-раннер, обработка переиспользованного PID, примирение прогона, завершившегося при выключенном мониторе |
| `test_jsonl_cursor.py`, `test_pty_process.py` | инкрементальное чтение JSONL, обёртка над псевдотерминалом |
| `test_bootstrap_env.py`, `test_pg_portable.py`, `test_nethasp.py` | bootstrap и переносимый PostgreSQL: argv, идемпотентность, provision, откат на SQLite; проверка сетевых лицензий 1С |

### Подсистема окружения (`tests/env/`)

Основные группы (каждая — несколько модулей `test_*.py`):

- **Содержимое окружения** (`test_content*`, `test_scaffold`, `test_installer`,
  `test_agent_*`, `test_template_docs`, `test_vendored_skills`,
  `test_artifact_names`, `test_autostart`, `test_tools_install`). Деплой
  `template/` в проект, `.mcp.json` и `docker-compose.mcp.yml`, выгрузки
  cf/cfe, установка зависимостей, валидность вендоренных скилов/правил и
  регресс-проверки документации шаблона (синтаксис «Граница», ASCII-дефисы в
  BSL).
- **Code index** (`test_code_index_*`). Guard-хуки Claude Code для Bash,
  PowerShell, Read/Grep/Glob и shell-команд; TOML-конфиг и пути; свежесть
  `index.db` относительно каталогов; локальный, docker- и проектный режимы;
  запуск/остановка bench-индекса, релизные артефакты.
- **MCP** (`test_mcp_*`). Каталог видов, типы и схемы, источники, API, docker-
  рецепты (образы, порты, env, тома), страница MCP и связи с подключениями.
- **Проекты** (`test_project_api`, `test_project_wizard_page`,
  `test_project_pages`, `test_project_checks`, `test_project_actions`,
  `test_devbase`, `test_docker_create`, `test_ssh_create`). Валидация имени и
  путей, мастер и справочник, создание с откатом, проверки требований (git,
  `claude`, платформа), привязка MCP, docker/ssh smoke-flow.
- **Задачи** (`test_task_*`, `test_stage_checklist`, `test_timefmt`). Модель
  семи этапов с гейтами, схема и валидация `task.json`, атомарная запись и
  межпроцессный lock, API create/stage/approve, статус-CLI и свёртка общего
  статуса, синхронизация таймингов и approval, мастер и страница задач, формат
  дат.
- **Стеки** (`test_stack_api`, `test_stack_dispatcher`). API стеков; раннер:
  одна задача за раз на проект, project-lock, автозапуск следующей, тестовые
  заглушки.
- **Веб-UI** (`test_start_page`, `test_exec_panel`, `test_header_consistency`,
  `test_theme`, `test_ui_no_chat`, `test_tree_api`, `test_route_hook`,
  `test_env_api`, `test_mcp_page`, `test_tasks_page`). Содержимое страниц и
  общий header, дерево файлов проекта, JSON API, тёмная тема, отсутствие чата,
  роутинг хука.
- **Инструменты и хуки** (`test_run_tests_cli`, `test_check_modules_cli`,
  `test_module_changes`, `test_platform_dump`, `test_load_config_optimized`,
  `test_bsl_check_server`, `test_bsl_nudge`, `test_meta_compile_cli`,
  `test_monitor_cmd`, `test_no_yaxunit`). `run-tests.py` и кэш успешной
  компиляции, частичная загрузка конфигурации, разбор отчёта BSL LS и подсказки
  по анализу, meta-compile, запуск монитора с явной командой.
- **Benchmark-окружение** (`test_bench_setup`, `test_code_index_bench`).
  Подготовка benchmark-окружения без 1С/Docker/PostgreSQL: конфиг, `strata`,
  native index, PID-файлы.
- **Инфраструктура** (`test_store_hardening`, `test_migration`,
  `test_stream_job`, `test_config_schema`, `test_main_store_wired`,
  `test_pg_dependency`, `test_feedback`). Потокобезопасность и атомарный захват
  в слое БД, миграции, фоновые задания с журналом в файле, схема конфига,
  обязательность `psycopg`.

### Хранилище (`tests/store/`)

- `test_db.py` — подключение SQLite и CRUD, URL-префиксы, трансляция
  плейсхолдеров `?` → `%s` для PostgreSQL (без живого сервера, на фейковом
  курсоре).
- `test_schema.py` — инициализация схемы.
- `test_dsn_config.py` — разбор DSN из переменных окружения.
- `test_projects.py`, `test_tasks.py`, `test_stacks.py`, `test_runs.py`,
  `test_mcp.py` — репозитории: CRUD, инварианты и выборки по проекту/статусу.

### Telegram (`tests/telegram/`)

- `test_client.py` — HTTP-клиент Bot API на фейковом транспорте.
- `test_bot.py` — цикл long-polling.
- `test_handlers.py` — команды и кнопки управления стеком.
- `test_notifier.py` — уведомления о статусах задач и стеков.
- `test_reports.py` — тексты отчётов и артефактов.
- `test_runtime.py` — интеграция не стартует без токена.

### E2E (`tests/web/`)

Все три модуля скипаются на уровне модуля, пока не задан `AGENTMON_E2E=1`, и
помечены маркером `e2e`. Создание настоящее, поэтому прогон занимает минуты и
требует живого AgentMon, Chromium (`python -m playwright install chromium`),
заполненных файлов данных в `tmp/` (см. «Файлы данных» ниже), а для первых
двух — ещё и рабочей платформы 1С.

| Модуль | Сценарий |
|--------|----------|
| `test_project_wizard_e2e.py` | `tmp/project.env` → мастер `/project-wizard` → реальное создание проекта (venv, выгрузки cf/cfe, инструменты). Проверяет парсинг файла в поля мастера, тело `POST /api/env/projects/create/stream`, финальную строку журнала «✓ Проект создан», проект и MCP в API/UI, окружение на диске (`.claude/VERSION`, `.mcp.json`, `.1c-devbase.json`, git, `src/cf`) |
| `test_project_docker_wizard_e2e.py` | `tmp/project_docker.env` → docker-проект: check-image, дистрибутив и лицензии, пути внутри контейнера (`/workspace`, `/opt/1cv8/current`), журнал создания и содержимое контейнера после успеха |
| `test_task_wizard_e2e.py` | `tmp/test.md` → создание задачи через `/task-wizard`; сверка полей и этапов в БД и `TASK.md`/`task.json`; кнопки гейта «Одобрить»/«Замечание» в стеке на `/`: замечание возвращает этап в `pending` и пишет `USER_FEEDBACK.md`, одобрение снимает гейт; вспомогательная задача и стек удаляются |

### Файлы данных

Тесты не хранят пути, логины и параметры баз в репозитории: данные проектов
и задач они читают из `tmp/`, который целиком в `.gitignore`. В
`app/tests/web/e2e-data/` лежат заполняемые примеры: для проектов —
`.env`-шаблоны по образцу `.ai1c.env.example`, для задачи — Markdown-описание.

| Тест | Пример | Куда скопировать |
|------|--------|------------------|
| `test_project_wizard_e2e.py` | `app/tests/web/e2e-data/project.env.example` | `tmp/project.env` |
| `test_project_docker_wizard_e2e.py` | `app/tests/web/e2e-data/project_docker.env.example` | `tmp/project_docker.env` |
| `test_task_wizard_e2e.py` | `app/tests/web/e2e-data/test.md.example` | `tmp/test.md` |

```bash
# из корня репозитория
cp app/tests/web/e2e-data/project.env.example tmp/project.env
cp app/tests/web/e2e-data/project_docker.env.example tmp/project_docker.env
cp app/tests/web/e2e-data/test.md.example tmp/test.md
# затем отредактируйте скопированные файлы
```

Скопированный файл должен остаться в UTF-8. Без него тест падает на разборе
входных данных (файл обязателен), а не скипается.

#### Файлы проектов (`project.env`, `project_docker.env`)

Формат — `.env`: `KEY=value`, по одной паре в строке (как в `.ai1c.env`);
строки с `#` и пустые строки игнорируются. Тест сам вводит значения в мастер и
сверяет тело `POST .../create/stream`, поэтому UI вручную заполнять не нужно.
Не указанные в файле необязательные ключи остаются по умолчанию.

| Ключ | Обязателен | Смысл |
|------|------------|-------|
| `PROJECT_BACKEND` | да | `local`, `ssh` или `docker`. `project.env` рассчитан на `local`, `project_docker.env` — на `docker`; иначе тест падает с явным сообщением |
| `PROJECT_NAME` | да | уникальное имя проекта в AgentMon |
| `PROJECT_DIR` | да | local/ssh: абсолютный путь на машине проекта, каталог должен быть пустым или отсутствовать; docker: поле обязательно, но тест его игнорирует и использует `/workspace` (путь в контейнере) |
| `PROJECT_IDENTIFIER`, `PROJECT_EMAIL` | да | автор изменений: git-конфиг и `.1c-devbase.json` |
| `PLATFORM_PATH` | да для local | абсолютный путь к исполняемому файлу платформы; для docker не нужен — внутри образа `/opt/1cv8/current` |
| `PLATFORM_DISTR_PATH` | да для docker | zip-дистрибутив платформы на хосте с Docker; используется, только если образа `ai1c-agent:<версия>` ещё нет |
| `PLATFORM_VERSION` | да | версия платформы; для docker ещё и тег образа |
| `DB_CONNECTION` | да | серверная база `Srvr=<сервер>;Ref=<база>` или файловая `File=<путь>`; для docker сервер на хосте доступен как `host.docker.internal`, файловая база подключается как `File=/db;` |
| `DB_USER` | да | пользователь 1С |
| `DB_PASSWORD` | нет | пустое значение допустимо |
| `DB_FOLDER` | нет, только docker | каталог файловой ИБ на **хосте**: монтируется в контейнер как `/db`; требует `DB_CONNECTION=File=/db;` и наличия `1Cv8.1CD` |
| `CODE_INDEX` | нет | `true` включает индекс кодовой базы и запускает индексирование (нужны инструменты code index); по умолчанию в примерах выключено |
| `MCP_NAMES` | нет | имена серверов через запятую — ровно как в справочнике «MCP-серверы» работающего AgentMon; несуществующее имя валит тест. Пусто — без MCP, но в справочнике должна быть хотя бы одна карточка, иначе мастер-тест не стартует |
| `DUMP_CF` | нет, но фактически да | тест проверяет, что `src/cf` не пуст, поэтому без выгрузки конфигурации прогон упадёт |
| `DUMP_CFE` | нет | выгрузка расширений; ставьте `false`, если расширений нет |

Особенности:

- local-проект с тем же именем или путём уже существует → тест скипается.
  Для повторяемого прогона задайте `AGENTMON_E2E_PROJECT_NAME` и
  `AGENTMON_E2E_PROJECT_PATH` (пустой каталог).
- docker-тест оставляет после успеха контейнер и тома проекта; при сбое
  AgentMon откатывает запись в БД, но контейнер/тома чистятся вручную
  (`docker rm`, `docker volume rm`).
- Платформа 1С, база и лицензии должны быть рабочими: тест реально выгружает
  конфигурацию и (для docker) собирает образ при отсутствии.

#### Файл задачи (`test.md`)

Markdown-описание, которое тест разбирает и вводит в `/task-wizard`:

- первая строка вида `# ...` — имя задачи (поэтому пояснения в примере
  оформлены как `<!-- ... -->`, иначе строка `# ...` стала бы именем);
- строка `Проект <имя>` — имя **существующего** проекта в AgentMon; можно
  переопределить переменной `AGENTMON_E2E_TASK_PROJECT`;
- разделы `## Цель`, `## План`, `## Ограничения`, `## Тесты` — текст задачи
  (могут быть пустыми);
- `## Параметры выполнения`:
  - `Обновлять базу данных и расширения: да|нет` (по умолчанию `нет`);
  - `Выделять изменения в коде идентификаторами: да|нет` (по умолчанию `нет`);
  - `Максимальная длительность выполнения: <число> мин` (по умолчанию 60).

Созданная по файлу задача остаётся в проекте — это цель теста; тест временно
создаёт и удаляет только вспомогательную задачу и стек для проверки гейта.

Переменные окружения e2e:

| Переменная | Назначение |
|------------|------------|
| `AGENTMON_E2E=1` | включает модули (без неё — skip) |
| `AGENTMON_URL` | адрес живого AgentMon (по умолчанию `http://127.0.0.1:8765`) |
| `AGENTMON_TOKEN` | токен API, если он настроен на сервере |
| `AGENTMON_E2E_HEADED=1` | показать окно браузера |
| `AGENTMON_E2E_CREATE_TIMEOUT` | таймаут ожидания журнала создания, секунды (по умолчанию 1800) |
| `AGENTMON_E2E_PROJECT_NAME`, `AGENTMON_E2E_PROJECT_PATH` | повторяемый прогон на пустом каталоге вместо уже созданного проекта; для docker `PATH` — абсолютный путь внутри контейнера |
| `AGENTMON_E2E_TASK_PROJECT` | проект для e2e задачи (по умолчанию из `tmp/test.md`) |
| `AGENTMON_E2E_IDENTIFIER` | фиксированный идентификатор задачи |

Запуск:

```bash
cd app
AGENTMON_E2E=1 .venv/bin/python -m pytest \
    tests/web/test_project_wizard_e2e.py -m e2e -q
```

> E2E не герметичны: после успешного docker-теста контейнер и тома проекта
> остаются, а при сбое создания AgentMon откатывает запись в БД, но каталог на
> диске — нет. Порядок очистки описан в docstring каждого модуля.

---

## Benchmark (`benchmark/tests/`)

Тесты раннера не требуют 1С, сети и настоящего `claude`: вместо него
запускается фейковый исполняемый файл, который эмитирует потоковые
JSON-события.

| Файл | Тестов | Что покрывает |
|------|--------|---------------|
| `test_bench_run.py` | 38 | разбор stream-json, поиск сессий, разрешение команды `claude` (пробелы, кавычки, `PATHEXT`), опции и лимиты этапов, изменённые файлы, построение промптов |
| `test_bench_metrics.py` | 55 | события инструментов и длительности (в т.ч. дубликаты id), классификация Bash, транскрипты и субагенты, атрибуция ошибок MCP, агрегация окружения, устойчивость к битым транскриптам |
| `test_bench_analysis.py` | 6 | подготовка входов и digest, ограничения промпта аналитика, извлечение текста, детерминированный отчёт, атомарная запись |
| `test_bench_e2e.py` | 7 | сквозной прогон с фейковым `claude` и локальным git: успех с анализом, остановка после сбоя, пропуск анализа, отказ на грязном проекте, отсутствие `claude`, одиночный агент |
| `test_setup_benchmark.py` | 14 | ретрай при блокировке ИБ, проверки Docker, настройки `strata`, UTF-8 вывода |
| `test_stage_run.py` | 14 | разбор переопределений этапов, бюджеты и лимиты времени |
| `test_deploy_wrappers.py` | 1 | `.bat`-обёртки в `deploy/claude` пробрасывают код возврата `claude` |

Запуск:

```bash
.venv/bin/python -m pytest benchmark/tests -q
```

---

## Как добавить тест

- **Подсистема окружения** — `app/tests/env/`; **слой БД** — `app/tests/store/`;
  **Telegram** — `app/tests/telegram/`; **ядро/API/бэкенды** — `app/tests/`.
- Внешние процессы и сервисы подменяйте фейками (`FakeRun`, `FakeBackends`,
  `FakeProvisioner`) и работайте в `tmp_path`; живая инфраструктура — только для
  e2e.
- Для API используйте `fastapi.testclient.TestClient` и фабрику приложения
  (`create_app`), как в `tests/env/test_project_api.py`.
- E2E добавляйте в `app/tests/web/` с `pytestmark = pytest.mark.e2e` и
  модульным skip по `AGENTMON_E2E`; в docstring опишите запуск, переменные и
  проверяемые пункты.
- Тесты benchmark — в `benchmark/tests/` с фейковым `claude`; реальные вызовы
  модели в набор не добавляются.

## Ограничения

- Платформа 1С, компиляция конфигурации, юнит-тесты внутри неё, сборка
  docker-образов, живой PostgreSQL и SSH в обычном прогоне **не выполняются** —
  проверяется логика вокруг них на фейках. Сквозной прогон — только e2e.
- E2E оставляют после себя реальные артефакты (проекты, контейнеры, тома) и
  требуют ручной очистки при сбое.
- Автоматического CI нет; перед коммитом наборы запускаются вручную.
