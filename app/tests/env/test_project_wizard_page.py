"""Lightweight content tests for project-wizard.html and project-wizard.js.

Asserts that the SSH backend UI elements and license-server field are present
in the source files — no server needed.
"""
import pathlib

# test file lives at app/tests/env/; web files live at app/web/
_WEB = pathlib.Path(__file__).resolve().parents[2] / "web"


def _html() -> str:
    return (_WEB / "project-wizard.html").read_text(encoding="utf-8")


def _js() -> str:
    return (_WEB / "project-wizard.js").read_text(encoding="utf-8")


# ── HTML assertions ──────────────────────────────────────────────────────────

def test_html_has_backend_select():
    assert 'id="backend"' in _html(), "Missing id=\"backend\" in project-wizard.html"


def test_html_has_ssh_fields_container():
    assert 'id="sshFields"' in _html(), "Missing id=\"sshFields\" in project-wizard.html"


def test_html_has_ssh_host_input():
    assert 'id="sshHost"' in _html(), "Missing id=\"sshHost\" in project-wizard.html"


def test_html_has_license_server_input():
    assert 'id="licenseServer"' in _html(), "Missing id=\"licenseServer\" in project-wizard.html"


def test_html_has_docker_option():
    assert 'value="docker"' in _html(), "Missing docker option in project-wizard.html"


def test_html_has_docker_fields_container():
    assert 'id="dockerFields"' in _html(), "Missing id=\"dockerFields\" in project-wizard.html"


def test_html_has_docker_image_input():
    assert 'id="dockerImage"' in _html(), "Missing id=\"dockerImage\" in project-wizard.html"


# ── JS assertions ────────────────────────────────────────────────────────────

def test_js_has_backend_in_body():
    assert "backend:" in _js(), "Missing backend: key in project-wizard.js body"


def test_js_has_license_server_in_body():
    assert "license_server:" in _js(), "Missing license_server: key in project-wizard.js body"


def test_js_has_read_conn_helper():
    assert "readConn" in _js(), "Missing readConn helper in project-wizard.js"


def test_js_read_conn_used_in_check_db():
    """readConn() must be called in the check-db fetch body (DRY)."""
    js = _js()
    # conn: readConn() should appear at least twice (check-db + createProject)
    assert js.count("readConn()") >= 2, (
        "readConn() should be called at least twice (check-db and createProject)"
    )


def test_js_sync_backend_handles_docker():
    """syncBackend must reference dockerFields for three-way backend switching."""
    assert "dockerFields" in _js(), "Missing dockerFields reference in project-wizard.js"


def test_js_read_conn_docker_branch():
    """readConn must have a docker branch returning a conn object."""
    assert '"docker"' in _js() or "'docker'" in _js(), (
        "readConn in project-wizard.js missing docker branch"
    )


def test_js_docker_path_defaults():
    """/workspace and /opt/1cv8/current default paths must be set for docker backend."""
    js = _js()
    assert "/workspace" in js, "Missing /workspace default path for docker in project-wizard.js"
    assert "/opt/1cv8/current" in js, "Missing /opt/1cv8/current default platformDir for docker in project-wizard.js"


# ── Docker remote-daemon fields (Task 4) ─────────────────────────────────────

def test_html_has_docker_daemon_host_input():
    assert 'id="dockerDaemonHost"' in _html(), (
        "Missing id=\"dockerDaemonHost\" in project-wizard.html"
    )


def test_html_has_docker_daemon_user_input():
    assert 'id="dockerDaemonUser"' in _html(), (
        "Missing id=\"dockerDaemonUser\" in project-wizard.html"
    )


def test_html_has_docker_daemon_port_input():
    assert 'id="dockerDaemonPort"' in _html(), (
        "Missing id=\"dockerDaemonPort\" in project-wizard.html"
    )


def test_js_read_conn_docker_daemon_host():
    """readConn docker branch must read dockerDaemonHost and set conn.host."""
    js = _js()
    assert "dockerDaemonHost" in js, (
        "readConn in project-wizard.js missing dockerDaemonHost reference"
    )
    assert "conn.host" in js, (
        "readConn in project-wizard.js must set conn.host for remote daemon"
    )


# ── distr / check-image (docker) ─────────────────────────────────────────────

def test_html_has_distr_path_input():
    assert 'id="distrPath"' in _html(), "Нет поля distrPath в project-wizard.html"


def test_html_has_distr_fields_container():
    assert 'id="distrFields"' in _html(), "Нет контейнера distrFields"


def test_js_calls_check_image_endpoint():
    assert "/api/env/projects/check-image" in _js()


def test_js_sends_distr_path_on_create():
    assert "distr_path" in _js()


def test_html_has_image_exists_hint():
    """Когда образ уже собран, вместо поля дистрибутива — пояснение."""
    assert 'id="imageExistsHint"' in _html(), "Нет пояснения «образ уже собран»"


def test_js_shows_image_exists_hint():
    assert "imageExistsHint" in _js(), (
        "refreshDistrField должен показывать пояснение о готовом образе"
    )


# ── индикация занятости при создании ────────────────────────────────────────

def test_html_has_create_status_and_disabled_style():
    h = _html()
    assert 'id="createStatus"' in h, "Нет индикатора выполнения рядом с кнопкой"
    assert "button:disabled" in h, (
        "Заблокированная кнопка должна визуально отличаться"
    )


def test_js_toggles_busy_state():
    js = _js()
    assert "setBusy(true" in js, "createProject должен блокировать кнопку"
    assert "setBusy(false" in js, "и разблокировать её по завершении"


def test_html_has_docker_db_hint():
    """Для docker сервер 1С на хосте — host.docker.internal, а не localhost."""
    assert 'id="dbDockerHint"' in _html()
    assert "host.docker.internal" in _html()


# ── docker: версия платформы переносится в docker-блок ───────────────────────

def test_html_has_docker_version_slot():
    assert 'id="dockerVersionSlot"' in _html(), "Нет якоря dockerVersionSlot"


def test_html_version_label_and_grid_have_ids():
    h = _html()
    assert 'id="platformVersionLabel"' in h, "Нет id у label версии платформы"
    assert 'id="platformGrid"' in h, "Нет id у грида секции «Платформа»"


def test_js_relocates_version_into_docker_block():
    j = _js()
    assert "dockerVersionSlot" in j, "syncBackend не переносит версию в docker-блок"
    assert "platformVersionLabel" in j, "syncBackend не берёт label версии по id"


# ── docker: порядок секций и контейнерные подписи ────────────────────────────

def test_placement_section_before_project_section():
    h = _html()
    assert h.index("<!-- Размещение -->") < h.index("<!-- Проект -->"), \
        "Секция «Размещение» должна идти выше «Проект»"


def test_container_aware_label_spans_present():
    h = _html()
    assert 'id="projectPathLabelText"' in h, "Нет span подписи каталога проекта"
    assert 'id="platformDirLabelText"' in h, "Нет span подписи пути к платформе"


def test_hidden_attribute_wins_over_flex_classes():
    """hidden у .field-group/.checkbox-item иначе перекрывается display:flex."""
    h = _html()
    assert "[hidden]" in h
    assert "display: none !important" in h


def test_html_has_code_index_controls():
    h = _html()
    assert 'id="codeIndexEnabled"' in h
    assert 'id="codeIndexCatalogDir"' in h
    assert 'id="codeIndexDir"' in h
    assert 'id="licenseDir"' in h


def test_html_has_db_dir_field():
    h = _html()
    assert 'id="dbDir"' in h
    assert 'id="dbDirField"' in h
    assert "нужна лицензия" in h, (
        "подсказка поля БД должна напоминать о лицензии 1С в контейнере")


def test_js_sends_db_dir_and_hides_for_non_docker():
    js = _js()
    assert "db_dir" in js
    assert "File=/db" in js
    assert 'backend === "docker"' in js


def test_js_sends_code_index_and_license_dir():
    js = _js()
    assert "code_index:" in js and "license_dir" in js
    assert "updateCodeIndexDefaults" in js
    assert "src/cf" in js and "/code-index" in js
    assert "-code-index" in js


def test_js_hides_code_index_for_ssh_and_update():
    js = _js()
    assert 'backend === "ssh"' in js
    assert "updateProjectId !== null" in js
    assert "syncCodeIndexUi" in js


def test_js_reads_license_default_from_requirements():
    js = _js()
    assert "license_dir" in js
    assert "licenseDir" in js


def test_js_validates_absolute_paths():
    js = _js()
    assert "isAbsolutePath" in js


def test_js_sets_container_labels_for_docker():
    j = _js()
    assert "Каталог проекта в контейнере" in j
    assert "Путь к платформе 1С в контейнере" in j
