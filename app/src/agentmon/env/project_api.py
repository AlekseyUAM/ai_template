"""API-роутер мастера создания проекта и справочника проектов."""
import os
import re
import subprocess
import sys
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from . import agent_setup, code_index_project
from .code_index_project import CodeIndexError, CodeIndexRequest
from .config_schema import SCHEMA_VERSION, EnvConfig, McpSelection, AgentModel
from .installer import install_environment
from .project_checks import (validate_name, requirements, check_db,
                             current_env_version, is_empty_dir, infer_db_kind)
from .stream_job import StreamJob
from .task_schema import task_folder_name
from .. import config
from ..backends.local import LocalProvisioner
from ..backends.docker import (DEFAULT_PLATFORM_DIR, container_name,
                               docker_host_from_conn)
from ..paths import same_path
from . import docker_image


_REQUIRED_FIELDS = ("name", "path", "identifier", "email",
                    "platform_dir", "platform_version")
# db_connection может быть пустой строкой (файловая БД), но поле должно присутствовать
_PRESENT_FIELDS = ("db_connection",)


def license_dir_default(*, os_name=None, environ=None) -> str:
    """Каталог лицензий 1С по умолчанию для хоста AgentMon."""
    name = os_name if os_name is not None else os.name
    env = environ if environ is not None else os.environ
    if name == "nt":
        base = (env.get("PROGRAMDATA") or r"C:\ProgramData").rstrip("\\/")
        return f"{base}\\1C\\licenses"
    return "/var/1C/licenses"


@dataclass
class CreatePlan:
    code_index: CodeIndexRequest | None = None
    license_dir: str | None = None
    code_index_port: int | None = None
    code_index_mid: int | None = None
    code_index_new_service: bool = False
    created_mcp_ids: list[int] = field(default_factory=list)


def build_project_router(store, registry, monitor=None,
                         popen=subprocess.Popen,
                         image_exists_fn=docker_image.image_exists,
                         build_image_fn=docker_image.build_agent_image,
                         create_logs_dir=None) -> APIRouter:
    """Строит APIRouter для /api/env/projects/* и /api/env/version.

    store — объект Db (P1.1) или None.
    Если store is None, все операции с БД возвращают 503.
    registry — ProjectRegistry (для регистрации при создании).
    popen — неблокирующий запуск подпроцесса (для открытия VS Code; замена в тестах).
    create_logs_dir — каталог журналов создания; по умолчанию config.RUNS_DIR/create.
    """
    router = APIRouter()
    logs_dir = Path(create_logs_dir) if create_logs_dir else config.RUNS_DIR / "create"
    # Фоновые задания создания: pid → StreamJob. Живут дольше HTTP-стрима —
    # обрыв соединения не должен останавливать сборку/установку.
    create_jobs: dict[int, StreamJob] = {}
    create_jobs_lock = threading.Lock()

    def require_store():
        if store is None:
            raise HTTPException(status_code=503, detail="хранилище не настроено")
        return store

    def get_repos():
        db = require_store()
        from agentmon.store.projects import ProjectRepo
        from agentmon.store.mcp import McpRepo
        return ProjectRepo(db), McpRepo(db)

    def _provisioner_for(backend, conn, path=""):
        if (backend and backend != "local"
                and monitor is not None
                and getattr(monitor, "backends", None) is not None):
            from ..models import Project
            probe = Project(id=0, name="probe", path=path, backend=backend,
                            conn=conn or {}, claude_cmd=None, created_at=0.0)
            return monitor.backends.get(probe).provisioner
        return LocalProvisioner()

    def _register(config: EnvConfig, backend="local", conn=None) -> None:
        """Идемпотентная регистрация в registry при создании проекта."""
        for p in registry.list():
            if same_path(p.path, config.project_dir):
                return
        try:
            registry.add(
                name=config.project_name,
                path=config.project_dir,
                backend=backend,
                conn=conn,
            )
        except ValueError:
            pass  # уже есть — идемпотентно

    # ── validate-name ────────────────────────────────────────────────────────

    @router.post("/api/env/projects/validate-name")
    def validate_name_route(body: dict):
        name = body.get("name", "")
        ok, error = validate_name(name)
        return {"ok": ok, "error": error}

    # ── requirements ─────────────────────────────────────────────────────────

    @router.get("/api/env/projects/requirements")
    def get_requirements():
        return {"requirements": requirements(LocalProvisioner()),
                "license_dir": license_dir_default()}

    # ── check-db ─────────────────────────────────────────────────────────────

    @router.post("/api/env/projects/check-db")
    def check_db_route(body: dict):
        result = check_db(
            _provisioner_for(body.get("backend", "local"), body.get("conn"),
                             body.get("path", "")),
            platform_dir=body.get("platform_dir", ""),
            db_kind=body.get("db_kind", ""),
            db_connection=body.get("db_connection", ""),
            user=body.get("user", ""),
            password=body.get("password", ""),
        )
        return result

    # ── check-image ──────────────────────────────────────────────────────────

    @router.post("/api/env/projects/check-image")
    def check_image_route(body: dict):
        """Есть ли уже образ ai1c-agent:<версия> на нужном docker-демоне."""
        tag = docker_image.image_tag(body.get("platform_version", ""))
        docker_host = docker_host_from_conn(body.get("conn"))
        try:
            exists = bool(image_exists_fn(tag, docker_host=docker_host))
        except Exception:                                   # noqa: BLE001
            exists = False
        return {"exists": exists, "tag": tag}

    # ── version ──────────────────────────────────────────────────────────────

    @router.get("/api/env/version")
    def get_env_version():
        return {"version": current_env_version()}

    def _prepare_install(body: dict):
        """Валидирует тело, сохраняет проект+MCP в БД, строит EnvConfig.

        Возвращает (pid, config, prov, backend, conn, docker_build, plan).
        Бросает HTTPException при ошибке ввода.

        docker_build — кортеж (distr_path, version, docker_host), если нужна
        сборка образа, либо None, если образ уже существует или backend не docker.
        """
        # Docker: образ тегируется версией платформы и переиспользуется.
        # platform_dir вшит в образ (single source of truth: docker.py).
        docker_build = None  # (distr_path, version, docker_host) если нужна сборка
        if body.get("backend") == "docker":
            if not body.get("platform_dir"):
                body = {**body, "platform_dir": DEFAULT_PLATFORM_DIR}
            tag = docker_image.image_tag(body.get("platform_version", ""))
            conn = dict(body.get("conn") or {})
            conn["image"] = tag
            body = {**body, "conn": conn}
            docker_host = docker_host_from_conn(conn)
            if not image_exists_fn(tag, docker_host=docker_host):
                if not body.get("distr_path"):
                    raise HTTPException(
                        status_code=400,
                        detail=("для docker нужно указать путь к дистрибутиву "
                                "платформы: образа %s ещё нет" % tag),
                    )
                docker_build = (body["distr_path"],
                                body.get("platform_version", ""), docker_host)

        missing = [f for f in _REQUIRED_FIELDS if not body.get(f)]
        absent = [f for f in _PRESENT_FIELDS if f not in body]
        if missing or absent:
            all_missing = missing + absent
            raise HTTPException(
                status_code=400,
                detail=f"не заданы обязательные поля: {', '.join(all_missing)}",
            )
        ok, error = validate_name(body["name"])
        if not ok:
            raise HTTPException(status_code=400, detail=error)

        backend = body.get("backend", "local")
        conn = body.get("conn")

        # Валидация code-index/license_dir/db_dir — до создания Provisioner:
        # для ssh или некорректных путей не нужно поднимать контейнер/соединение.
        license_server = (body.get("license_server") or "").strip()
        license_dir = (body.get("license_dir") or "").strip() or None
        if license_dir:
            if backend != "docker":
                raise HTTPException(
                    status_code=400,
                    detail="license_dir поддерживается только для docker")
            if license_server:
                license_dir = None
            elif (docker_host_from_conn(conn) is None
                  and not Path(license_dir).is_dir()):
                raise HTTPException(
                    status_code=400,
                    detail=f"каталог лицензий не найден: {license_dir}")
            else:
                conn = {**dict(conn or {}), "license_dir": license_dir}
                body = {**body, "conn": conn}

        # Каталог файловой ИБ на хосте: DockerBackend монтирует его в /db.
        # Для удалённого демона путь существует на удалённом хосте — локально
        # его не проверяем (как license_dir).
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

        ci_raw = body.get("code_index") or {}
        ci_request = None
        if ci_raw.get("enabled"):
            try:
                ci_request = code_index_project.validate_request(
                    backend, body["path"],
                    CodeIndexRequest(
                        catalog_dir=ci_raw.get("catalog_dir") or "",
                        code_index_dir=ci_raw.get("code_index_dir") or ""))
            except CodeIndexError as exc:
                raise HTTPException(status_code=400, detail=str(exc))

        prov = _provisioner_for(backend, conn, body.get("path", ""))

        # Для docker каталог проекта — это том внутри контейнера. Проверить его
        # пустоту до сборки образа нельзя: is_empty_dir поднимает контейнер
        # (_ensure → container.ensure), а образа ai1c-agent:<версия> ещё нет →
        # хук _build бросает RuntimeError (→ 500). Том нового docker-проекта пуст
        # по построению, образ соберётся следующим шагом — поэтому для docker
        # предварительный гейт пустоты пропускаем.
        if backend != "docker" and not is_empty_dir(prov, body["path"]):
            raise HTTPException(
                status_code=400,
                detail=f"каталог проекта должен быть пустым: {body['path']}",
            )

        project_repo, mcp_repo = get_repos()
        # Явная проверка дубля → понятный 400 вместо IntegrityError/500 (name и
        # path в схеме UNIQUE). Ловит и стаб, оставшийся от прошлой ошибки создания.
        for existing in project_repo.list():
            if existing["name"] == body["name"] or existing["path"] == body["path"]:
                raise HTTPException(
                    status_code=400,
                    detail=("проект с таким именем или каталогом уже существует: "
                            f"{existing['name']} ({existing['path']})"),
                )
        db_kind = body.get("db_kind") or infer_db_kind(body.get("db_connection", ""))
        pid = project_repo.add(
            name=body["name"], path=body["path"],
            identifier=body["identifier"], email=body["email"],
            platform_dir=body["platform_dir"],
            platform_version=body["platform_version"],
            db_kind=db_kind, db_connection=body["db_connection"],
            web_publication=body.get("web_publication", ""),
            env_version=current_env_version(),
        )

        mcp_selections, valid_mcp_ids = [], []
        for mcp_id in body.get("mcp_ids", []):
            row = mcp_repo.get(mcp_id)
            if row is None:
                continue
            valid_mcp_ids.append(row["id"])
            mcp_selections.append(McpSelection(
                id=row.get("standard_key") or row["name"],
                enabled=True, mode="managed",
                connection=row.get("connection_json"),
                catalog_dir=row.get("catalog_dir"),
                project_name=row.get("project_name"),
                code_index_dir=row.get("code_index_dir"),
            ))
        if valid_mcp_ids:
            mcp_repo.set_for_project(pid, valid_mcp_ids)

        config = EnvConfig(
            schema_version=SCHEMA_VERSION,
            project_name=body["name"], project_dir=body["path"],
            developer_id=body["identifier"], developer_email=body["email"],
            platform_dir=body["platform_dir"],
            platform_version=body["platform_version"],
            db_kind=db_kind, db_connection=body["db_connection"],
            web_publication=body.get("web_publication", ""),
            mcp=mcp_selections,
            agents=[AgentModel(**a) for a in body.get("agents", [])],
            license_server=body.get("license_server"),
        )
        plan = CreatePlan(code_index=ci_request, license_dir=license_dir)
        if ci_request is not None and backend == "local":
            try:
                _attach_code_index(pid, config, plan, backend=backend,
                                   prov=prov, conn=conn)
            except Exception as exc:                   # noqa: BLE001
                # Проект уже записан: без отката остался бы стаб.
                _rollback_project(pid, config.project_dir, plan=plan,
                                  backend=backend, prov=prov)
                raise HTTPException(
                    status_code=400, detail=f"code-index: {exc}") from None
        return pid, config, prov, backend, conn, docker_build, plan

    def _attach_code_index(pid, env_config, plan, *, backend, prov, conn):
        """Порт + карточка MCP code-index; карточка нужна до .mcp.json."""
        req = plan.code_index
        if req is None or plan.code_index_port is not None:
            return
        if backend == "docker":
            host_check = (os.name == "posix"
                          and sys.platform.startswith("linux")
                          and docker_host_from_conn(conn) is None)
            port = code_index_project.pick_port(
                lambda: code_index_project.container_service_port(
                    prov, req.code_index_dir),
                host_check=host_check)
        else:
            port = code_index_project.pick_port_for_local(req.code_index_dir)
        _, mcp_repo = get_repos()
        mid, selection, created = code_index_project.resolve_card(
            mcp_repo, project_id=pid, project_name=env_config.project_name,
            backend=backend, request=req, port=port)
        if created:
            plan.created_mcp_ids.append(mid)
        if not any(s.connection == selection.connection
                   for s in env_config.mcp):
            env_config.mcp.append(selection)
        links = [row["id"] for row in mcp_repo.for_project(pid)]
        if mid not in links:
            mcp_repo.set_for_project(pid, [*links, mid])
        plan.code_index_port = port
        plan.code_index_mid = mid
        plan.code_index_new_service = code_index_project.service_is_new(
            backend, prov=prov, code_index_dir=req.code_index_dir)

    def _install_iter(config, body, prov, backend, conn):
        return install_environment(
            config,
            update=bool(body.get("update")),
            register=lambda c: _register(c, backend, conn),
            dump_cf=bool(body.get("dump_cf")),
            dump_cfe=bool(body.get("dump_cfe")),
            install_tools=bool(body.get("install_tools")),
            git_init=bool(body.get("git_init", True)),
            db_user=body.get("user", ""),
            db_password=body.get("password", ""),
            prov=prov,
            check_empty=(backend != "docker"),
        )

    def _rollback_project(pid, path="", *, plan=None, backend="local", prov=None):
        """Удалить незавершённый проект (стаб) при ошибке создания.

        Иначе строка в БД (name/path UNIQUE) заблокирует повторную попытку —
        следующий create того же проекта упрётся в дубль. Идемпотентно и тихо.
        """
        try:
            project_repo, mcp_repo = get_repos()
            try:
                mcp_repo.set_for_project(pid, [])
            except Exception:
                pass
            if plan is not None:
                for mid in plan.created_mcp_ids:
                    try:
                        mcp_repo.delete(mid)
                    except Exception:
                        pass
            project_repo.delete(pid)
            if path:
                for p in registry.list():
                    if same_path(p.path, path):
                        registry.delete(p.id)
                        break
        except Exception:
            pass
        if (plan is not None and plan.code_index is not None
                and plan.code_index_new_service):
            try:
                code_index_project.stop_new_service(
                    backend, prov=prov,
                    code_index_dir=plan.code_index.code_index_dir)
            except Exception:
                pass

    # ── create project (блокирующе) ───────────────────────────────────────────

    @router.post("/api/env/projects/create")
    def create_project(body: dict):
        pid, env_config, prov, backend, conn, docker_build, plan = _prepare_install(body)
        try:
            if docker_build is not None:
                # собрать образ до установки окружения; лог не стримим
                for _ in build_image_fn(docker_build[0], docker_build[1],
                                        docker_host=docker_build[2]):
                    pass
            if plan.code_index is not None and backend == "docker":
                prov.mkdirs([env_config.project_dir])
                _attach_code_index(pid, env_config, plan, backend=backend,
                                   prov=prov, conn=conn)
            events = list(_install_iter(env_config, body, prov, backend, conn))
            failed = any(e.status == "error" for e in events)
            if not failed and backend == "docker":
                agent_setup.prepare(
                    prov, env_config.project_dir,
                    body.get("claude_cmd") or config.CLAUDE_CMD)
            if not failed and plan.code_index is not None:
                for _ in code_index_project.deploy(
                        backend, prov=prov,
                        code_index_dir=plan.code_index.code_index_dir,
                        catalog_dir=plan.code_index.catalog_dir,
                        project_name=env_config.project_name,
                        port=plan.code_index_port, mid=plan.code_index_mid):
                    pass
                code_index_project.wait_ready(
                    backend, prov=prov,
                    code_index_dir=plan.code_index.code_index_dir,
                    port=plan.code_index_port)
        except BaseException:
            # Включая KeyboardInterrupt: стаб не должен остаться в БД.
            _rollback_project(pid, env_config.project_dir, plan=plan,
                              backend=backend, prov=prov)
            raise
        project_repo, _ = get_repos()
        project = project_repo.get(pid)
        return {"project": project, "events": [asdict(e) for e in events]}

    # ── create project со стримингом лога ──────────────────────────────────────

    def _create_produce(pid, env_config, body, prov, backend, conn,
                        docker_build, plan):
        """Генератор журнала создания проекта.

        Выполняется в фоновом потоке StreamJob: обрыв HTTP-стрима больше не
        останавливает работу. Откат стаба — в finally, т.е. при любом исходе,
        кроме успешного создания.
        """
        def produce():
            created = False
            try:
                yield (f"▶ Создание проекта «{env_config.project_name}» "
                       f"({env_config.project_dir})\n")
                failed = False
                try:
                    if docker_build is not None:
                        yield (f"[образ] сборка ai1c-agent:{docker_build[1]} "
                               f"из дистрибутива\n")
                        for line in build_image_fn(docker_build[0], docker_build[1],
                                                   docker_host=docker_build[2]):
                            yield line
                    if plan.code_index is not None and backend == "docker":
                        # ensure контейнера: из тома читается service.json
                        prov.mkdirs([env_config.project_dir])
                        _attach_code_index(pid, env_config, plan,
                                           backend=backend, prov=prov, conn=conn)
                        yield "✓ code-index подключён к проекту\n"
                    for ev in _install_iter(env_config, body, prov, backend, conn):
                        detail = f" {ev.detail}" if ev.detail else ""
                        yield f"[{ev.step}] {ev.status}{detail}\n"
                        if ev.status == "error":
                            failed = True
                    if not failed and backend == "docker":
                        lines = []
                        agent_setup.prepare(
                            prov, env_config.project_dir,
                            body.get("claude_cmd") or config.CLAUDE_CMD,
                            log=lines.append)
                        for line in lines:
                            yield line + "\n"
                    if not failed and plan.code_index is not None:
                        yield "▶ code-index\n"
                        for line in code_index_project.deploy(
                                backend, prov=prov,
                                code_index_dir=plan.code_index.code_index_dir,
                                catalog_dir=plan.code_index.catalog_dir,
                                project_name=env_config.project_name,
                                port=plan.code_index_port,
                                mid=plan.code_index_mid):
                            yield line + "\n"
                        wait_lines = []
                        code_index_project.wait_ready(
                            backend, prov=prov,
                            code_index_dir=plan.code_index.code_index_dir,
                            port=plan.code_index_port,
                            log=wait_lines.append)
                        for line in wait_lines:
                            yield line + "\n"
                except Exception as exc:                   # noqa: BLE001
                    failed = True
                    yield f"✗ Ошибка: {exc}\n"
                if failed:
                    yield "\n✗ Установка завершилась с ошибкой\n"
                else:
                    created = True
                    yield "\n✓ Проект создан\n"
            finally:
                # Без отката стаб проекта заблокирует повторную попытку:
                # следующий create того же имени/пути упрётся в UNIQUE.
                if not created:
                    _rollback_project(pid, env_config.project_dir, plan=plan,
                                      backend=backend, prov=prov)
        return produce

    def _stream_job_response(job: StreamJob, pid: int) -> StreamingResponse:
        headers = {"X-Project-Id": str(pid)}
        log_path = str(job.log_path)
        if log_path.isascii():                  # заголовки — только latin-1
            headers["X-Log-Path"] = log_path
        return StreamingResponse(job.iter_log(), media_type="text/plain; charset=utf-8",
                                 headers=headers)

    @router.post("/api/env/projects/create/stream")
    def create_project_stream(body: dict):
        # Валидация и запись в БД — до стрима (чтобы 400 возвращался статусом)
        pid, env_config, prov, backend, conn, docker_build, plan = _prepare_install(body)
        safe_name = re.sub(r"[^\w.-]+", "_", env_config.project_name or "project")
        job = StreamJob(logs_dir / f"{pid}-{safe_name}.log")
        with create_jobs_lock:
            create_jobs[pid] = job
        job.start(_create_produce(pid, env_config, body, prov, backend, conn,
                                  docker_build, plan))
        return _stream_job_response(job, pid)

    @router.get("/api/env/projects/create/stream/{pid}")
    def attach_create_stream(pid: int):
        """Переподключение к журналу создания после обрыва стрима.

        Задание продолжает работать в фоне; здесь отдаётся журнал с начала,
        пока задание не завершится (после — тоже отдаётся полностью).
        """
        with create_jobs_lock:
            job = create_jobs.get(pid)
        if job is None:
            raise HTTPException(
                status_code=404,
                detail=f"нет журнала создания для проекта {pid}")
        return _stream_job_response(job, pid)

    # ── list projects ────────────────────────────────────────────────────────

    @router.get("/api/env/projects")
    def list_projects():
        project_repo, _ = get_repos()
        return {"projects": project_repo.list()}

    # ── get project ──────────────────────────────────────────────────────────

    @router.get("/api/env/projects/{pid}")
    def get_project(pid: int):
        project_repo, mcp_repo = get_repos()
        project = project_repo.get(pid)
        if project is None:
            raise HTTPException(status_code=404, detail=f"нет проекта с id={pid}")
        # добавить id выбранных MCP для предзаполнения мастера
        mcp_rows = mcp_repo.for_project(pid)
        project = dict(project)
        project["mcp_ids"] = [row["id"] for row in mcp_rows]
        # Бэкенд в env-БД не хранится — он в реестре (ключ проекта — путь).
        # Для docker карточка показывает имя контейнера.
        project["backend"] = None
        project["container"] = None
        for reg in registry.list():
            if same_path(reg.path, project["path"]):
                project["backend"] = reg.backend
                break
        if project["backend"] == "docker":
            project["container"] = container_name(project["path"])
        return {"project": project}

    # ── delete project ───────────────────────────────────────────────────────

    @router.delete("/api/env/projects/{pid}")
    def delete_project(pid: int):
        """Удаляет запись проекта и все его задачи из БД, останавливает прогоны.

        Каталог проекта на диске НЕ трогается.
        """
        from agentmon.store.tasks import TaskRepo
        from agentmon.store.stacks import StackRepo

        project_repo, mcp_repo = get_repos()
        row = project_repo.get(pid)
        if row is None:
            raise HTTPException(status_code=404, detail=f"нет проекта с id={pid}")

        task_repo = TaskRepo(store)
        stack_repo = StackRepo(store)
        tasks = task_repo.list(project_id=pid)

        # остановить живой прогон проекта (если есть выполняющиеся задачи)
        if monitor is not None and any(t.get("status") == "running" for t in tasks):
            from .project_fs import project_like
            proj = project_like(row, registry,
                                getattr(monitor, "backends", None))
            try:
                if monitor.is_alive(proj):
                    monitor.stop(proj)
            except Exception:
                pass

        task_ids = {t["id"] for t in tasks}
        # снять задачи проекта из всех стеков
        for stack in stack_repo.list():
            for item in stack_repo.items(stack["id"]):
                if item["task_id"] in task_ids:
                    stack_repo.remove_item(item["id"])
        # удалить задачи, связи проект→MCP и сам проект
        for t in tasks:
            task_repo.delete(t["id"])
        mcp_repo.set_for_project(pid, [])
        project_repo.delete(pid)

        # снять регистрацию в registry по совпадению пути (каталог не удаляем)
        try:
            for p in registry.list():
                if same_path(p.path, row["path"]):
                    registry.delete(p.id)
                    break
        except Exception:
            pass

        return {"ok": True}

    # ── update-env ───────────────────────────────────────────────────────────

    def _build_update_config(pid: int):
        """Собирает (project, EnvConfig) из сохранённого проекта и его MCP.

        Бросает HTTPException 404, если проекта нет. Общая логика для
        блокирующего и стримингового эндпоинтов обновления окружения.
        """
        project_repo, mcp_repo = get_repos()
        project = project_repo.get(pid)
        if project is None:
            raise HTTPException(status_code=404, detail=f"нет проекта с id={pid}")

        # Получить MCP проекта (если есть связи через project_mcp)
        try:
            mcp_rows = mcp_repo.for_project(pid)
        except Exception:
            mcp_rows = []

        mcp_selections = []
        for row in mcp_rows:
            mcp_id_str = row.get("standard_key") or row["name"]
            mcp_selections.append(McpSelection(
                id=mcp_id_str,
                enabled=True,
                mode="managed",
                connection=row.get("connection_json"),
                catalog_dir=row.get("catalog_dir"),
                project_name=row.get("project_name"),
                code_index_dir=row.get("code_index_dir"),
            ))

        config = EnvConfig(
            schema_version=SCHEMA_VERSION,
            project_name=project["name"],
            project_dir=project["path"],
            developer_id=project.get("identifier", ""),
            developer_email=project.get("email", ""),
            platform_dir=project.get("platform_dir", ""),
            platform_version=project.get("platform_version", ""),
            db_kind=project.get("db_kind", "file"),
            db_connection=project.get("db_connection", ""),
            web_publication=project.get("web_publication", ""),
            mcp=mcp_selections,
            agents=[],
        )
        return project, config

    @router.post("/api/env/projects/{pid}/update-env")
    def update_env(pid: int, body: dict | None = None):
        body = body or {}
        project, config = _build_update_config(pid)
        project_repo, _ = get_repos()

        backend, conn = "local", None
        for p in registry.list():
            if same_path(p.path, project["path"]):
                backend, conn = p.backend, p.conn
                break
        prov = _provisioner_for(backend, conn, project["path"])

        events = list(install_environment(
            config,
            update=True,
            register=lambda c: _register(c),
            dump_cf=bool(body.get("dump_cf")),
            dump_cfe=bool(body.get("dump_cfe")),
            install_tools=bool(body.get("install_tools")),
            prov=prov,
        ))

        project_repo.update(pid, env_version=current_env_version())
        project = project_repo.get(pid)
        return {"project": project, "events": [asdict(e) for e in events]}

    # ── update-env со стримингом лога ──────────────────────────────────────────

    @router.post("/api/env/projects/{pid}/update-env/stream")
    def update_env_stream(pid: int, body: dict | None = None):
        body = body or {}
        # Валидация проекта — до стрима (чтобы 404 возвращался статусом).
        project, config = _build_update_config(pid)

        backend, conn = "local", None
        for p in registry.list():
            if same_path(p.path, project["path"]):
                backend, conn = p.backend, p.conn
                break
        prov = _provisioner_for(backend, conn, project["path"])

        def gen():
            yield (f"▶ Обновление окружения «{config.project_name}» "
                   f"({config.project_dir})\n")
            failed = False
            try:
                for ev in install_environment(
                    config,
                    update=True,
                    register=lambda c: _register(c),
                    dump_cf=False,
                    dump_cfe=False,
                    install_tools=bool(body.get("install_tools")),
                    prov=prov,
                ):
                    detail = f" {ev.detail}" if ev.detail else ""
                    yield f"[{ev.step}] {ev.status}{detail}\n"
                    if ev.status == "error":
                        failed = True
            except Exception as exc:                       # noqa: BLE001
                failed = True
                yield f"✗ Ошибка: {exc}\n"
            if not failed:
                project_repo, _ = get_repos()
                project_repo.update(pid, env_version=current_env_version())
            yield ("\n✓ Окружение обновлено\n" if not failed
                   else "\n✗ Обновление завершилось с ошибкой\n")

        return StreamingResponse(gen(), media_type="text/plain; charset=utf-8")

    # ── refresh: синхронизировать статусы задач из их task.json ───────────────

    @router.post("/api/env/projects/{pid}/refresh")
    def refresh_project(pid: int):
        """Читает task.json каждой задачи проекта и переносит в БД актуальные
        status / stage / started_at / finished_at.

        Закрывает разрыв «файл → БД»: оркестратор правит task.json, но дерево
        монитора читает БД. Статусы `queued`/`stopped` — состояния стека, в файле
        их нет, поэтому `status` для них не перезаписываем (чтобы не выбить задачу
        из очереди); stage и отметки времени синхронизируем всегда.

        Та же логика синка task.json → БД работает в фоновом стек-раннере на
        завершении прогона (см. agentmon.env.task_sync) — чтобы гейты доезжали
        до БД без ручного refresh.
        """
        from agentmon.store.tasks import TaskRepo
        from .project_fs import project_provisioner
        from .task_sync import sync_task_from_file

        project_repo, _ = get_repos()
        project = project_repo.get(pid)
        if project is None:
            raise HTTPException(status_code=404, detail=f"нет проекта с id={pid}")

        prov = project_provisioner(registry, monitor, project["path"])
        task_repo = TaskRepo(store)
        updated = 0
        for task in task_repo.list(project_id=pid):
            if sync_task_from_file(store, project["path"], task, prov=prov):
                updated += 1

        return {"ok": True, "updated": updated}

    # ── open-vscode: открыть каталог проекта в VS Code ────────────────────────

    @router.post("/api/env/projects/{pid}/open-vscode")
    def open_vscode(pid: int):
        """Открывает каталог проекта в VS Code (`code <path>`) на хосте монитора."""
        project_repo, _ = get_repos()
        project = project_repo.get(pid)
        if project is None:
            raise HTTPException(status_code=404, detail=f"нет проекта с id={pid}")
        try:
            popen(["code", project["path"]])
        except FileNotFoundError:
            raise HTTPException(
                status_code=500,
                detail="команда 'code' не найдена в PATH — установите VS Code CLI")
        except Exception as exc:                           # noqa: BLE001
            raise HTTPException(
                status_code=500,
                detail=f"не удалось открыть VS Code: {exc}")
        return {"ok": True}

    # ── open-report: открыть артефакт этапа задачи в VS Code ─────────────────

    @router.post("/api/env/tasks/{tid}/open-report")
    def open_report(tid: int, body: dict):
        """Открывает артефакт указанного этапа задачи в VS Code."""
        import json
        from pathlib import Path
        from agentmon.store.tasks import TaskRepo
        task_repo = TaskRepo(store)
        task = task_repo.get(tid)
        if task is None:
            raise HTTPException(status_code=404, detail=f"нет задачи с id={tid}")
        stage_name = (body or {}).get("stage")
        try:
            stages = json.loads(task.get("stages_json") or "[]")
        except (ValueError, TypeError):
            stages = []
        stage = next((s for s in stages if s.get("name") == stage_name), None)
        if stage is None or not stage.get("artifact"):
            raise HTTPException(status_code=404,
                                detail=f"этап {stage_name!r} или его артефакт не найден")
        project_repo, _ = get_repos()
        project = project_repo.get(task["project_id"])
        if project is None:
            raise HTTPException(status_code=404, detail="проект задачи не найден")
        folder = task_folder_name(task["id"], task.get("identifier"))
        from .project_fs import project_provisioner
        prov = project_provisioner(registry, monitor, project["path"])
        if prov is not None:
            artifact = str(stage["artifact"])
            # artifact приходит из task.json (его может править
            # агент/пользователь): не даём выйти за каталог задач.
            if (not artifact or "/" in artifact or "\\" in artifact
                    or artifact in (".", "..")):
                raise HTTPException(
                    status_code=400,
                    detail=f"недопустимое имя артефакта: {artifact!r}")
            remote = (f"{str(project['path']).rstrip('/')}/tasks/{folder}/"
                      f"{artifact}")
            if not prov.exists(remote):
                raise HTTPException(
                    status_code=404,
                    detail=f"файл отчёта не найден: {artifact}")
            try:
                content = prov.read_text(remote)
            except Exception as exc:                   # noqa: BLE001
                raise HTTPException(
                    status_code=500,
                    detail=f"не удалось прочитать отчёт: {exc}") from None
            # VS Code на хосте не видит ФС контейнера — открываем локальную
            # копию отчёта.
            reports = Path(config.RUNS_DIR) / "reports"
            reports.mkdir(parents=True, exist_ok=True)
            safe = re.sub(r"[^\w.-]+", "_", f"{tid}-{stage_name}-{artifact}")
            target = reports / safe
            target.write_text(content, encoding="utf-8")
        else:
            tasks_root = (Path(project["path"]) / "tasks").resolve()
            artifact_path = (tasks_root / folder / stage["artifact"]).resolve()
            # artifact приходит из task.json (его может править
            # агент/пользователь): не даём открыть произвольный файл хоста
            # через ../../..
            try:
                artifact_path.relative_to(tasks_root)
            except ValueError:
                raise HTTPException(
                    status_code=400,
                    detail=f"артефакт вне каталога задач: {stage['artifact']!r}")
            if not artifact_path.exists():
                raise HTTPException(
                    status_code=404,
                    detail=f"файл отчёта не найден: {stage['artifact']}")
            target = artifact_path
        try:
            popen(["code", str(target)])
        except FileNotFoundError:
            raise HTTPException(status_code=500,
                                detail="команда 'code' не найдена в PATH — установите VS Code CLI")
        except Exception as exc:                           # noqa: BLE001
            raise HTTPException(status_code=500,
                                detail=f"не удалось открыть VS Code: {exc}")
        return {"ok": True}

    return router
