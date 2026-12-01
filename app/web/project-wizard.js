// Данные MCP: [{id, name, purpose}]
let mcpData = [];
// Выбранные MCP ids (порядок сохраняется)
let mcpSelectedIds = [];

const agentRoles = ["analyst", "architect", "developer-tests", "developer", "reviewer", "technical-writer"];
const agentLabels = {
  analyst: "Аналитик",
  architect: "Архитектор",
  "developer-tests": "Разработчик тестов",
  developer: "Разработчик",
  reviewer: "Ревьюер",
  "technical-writer": "Технический писатель",
};

// Модели/усилие по умолчанию для каждого агента.
// Короткий алиас (haiku/sonnet/opus) → используется последняя модель уровня;
// можно указать и полный id (например, более старую версию: claude-sonnet-4-5).
const agentDefaults = {
  analyst: { model: "claude-opus-4-7", effort: "high" },
  architect: { model: "opus", effort: "high" },
  "developer-tests": { model: "claude-sonnet-4-5", effort: "high" },
  developer: { model: "sonnet", effort: "high" },
  reviewer: { model: "claude-opus-4-7", effort: "high" },
  "technical-writer": { model: "claude-sonnet-4-5", effort: "medium" },
};

// Режим обновления окружения (?id=PID): при сабмите вызываем update-env.
let updateProjectId = null;

// Автозаполнение полей code index; ручная правка отключает перезапись.
let codeIndexCatalogDirty = false;
let codeIndexDirDirty = false;

function pathSep(base) {
  return (base.includes("\\") || /^[A-Za-z]:/.test(base)) ? "\\" : "/";
}

function joinProjectPath(base, rel) {
  if (!base) return "";
  return base.replace(/[\\/]+$/, "") + pathSep(base) + rel;
}

function isAbsolutePath(value, backend) {
  const v = (value || "").trim();
  if (!v) return false;
  if (backend === "docker") return v.startsWith("/");
  return v.startsWith("/") || /^[A-Za-z]:[\\/]/.test(v);
}

function updateCodeIndexDefaults() {
  const backend = document.getElementById("backend").value;
  const path = (document.getElementById("path").value || "").trim();
  const catalog = document.getElementById("codeIndexCatalogDir");
  const ci = document.getElementById("codeIndexDir");
  if (!codeIndexCatalogDirty) {
    catalog.value = path ? joinProjectPath(path, "src/cf") : "";
  }
  if (!codeIndexDirDirty) {
    ci.value = backend === "docker"
      ? "/code-index"
      : (path ? path.replace(/[\\/]+$/, "") + "-code-index" : "");
  }
}

function syncCodeIndexUi() {
  const backend = document.getElementById("backend").value;
  const item = document.getElementById("codeIndexItem");
  const check = document.getElementById("codeIndexEnabled");
  const block = document.getElementById("codeIndexFields");
  const hidden = backend === "ssh" || updateProjectId !== null;
  item.hidden = hidden;
  check.disabled = hidden;
  if (hidden) {
    check.checked = false;
    block.hidden = true;
    return;
  }
  block.hidden = !check.checked;
  if (check.checked) updateCodeIndexDefaults();
}

function syncLicenseDir() {
  const backend = document.getElementById("backend").value;
  const field = document.getElementById("licenseDirField");
  const server = (document.getElementById("licenseServer").value || "").trim();
  field.hidden = !(backend === "docker" && !server && updateProjectId === null);
}

// ─── Инициализация (одностраничная форма, без шагов) ─────────────────────────

document.addEventListener("DOMContentLoaded", async () => {
  await loadMcp();
  renderAgents();
  setupPlatformAutoVersion();
  setupNameValidation();
  await checkUrlParams();
  loadRequirements();

  // Переключение полей по выбору бэкенда (local / ssh / docker)
  const backendSel = document.getElementById("backend");
  const sshFields = document.getElementById("sshFields");
  const dockerFields = document.getElementById("dockerFields");
  function syncBackend() {
    const v = backendSel.value;
    sshFields.hidden = v !== "ssh";
    dockerFields.hidden = v !== "docker";
    // Версия платформы для docker живёт в начале docker-блока (она определяет
    // тег образа ai1c-agent:<версия> и нужна для check-image); для local/ssh —
    // в секции «Платформа». Переносим один и тот же инпут, без дублей/рассинхрона.
    const versionLabel = document.getElementById("platformVersionLabel");
    if (versionLabel) {
      if (v === "docker") {
        document.getElementById("dockerVersionSlot").appendChild(versionLabel);
      } else {
        document.getElementById("platformGrid").appendChild(versionLabel);
      }
    }
    // Для docker каталог проекта и путь к платформе — это пути ВНУТРИ контейнера;
    // отражаем это в подписях (для local/ssh — пути на хосте, подпись исходная).
    const inContainer = v === "docker";
    const pathLbl = document.getElementById("projectPathLabelText");
    if (pathLbl) {
      pathLbl.textContent = inContainer ? "Каталог проекта в контейнере"
                                        : "Каталог проекта";
    }
    const platLbl = document.getElementById("platformDirLabelText");
    if (platLbl) {
      platLbl.textContent = inContainer ? "Путь к платформе 1С в контейнере"
                                        : "Путь к платформе 1С";
    }
    // Для docker строка подключения к серверу 1С на хосте — через
    // host.docker.internal; иначе localhost укажет внутрь контейнера.
    const dbDockerHint = document.getElementById("dbDockerHint");
    if (dbDockerHint) dbDockerHint.style.display = inContainer ? "block" : "none";
    // Файловая ИБ: каталог с хоста монтируется в контейнер как /db,
    // в строке подключения указывается контейнерный путь (File=/db;).
    const dbDirField = document.getElementById("dbDirField");
    if (dbDirField) dbDirField.hidden = !inContainer;
    // При переключении на docker предзаполняем пустые поля path и platformDir
    // разумными дефолтами для контейнера. Делаем это только здесь (при смене
    // бэкенда), не при каждом вводе, чтобы не затирать уже введённые значения.
    if (v === "docker") {
      const pathInput = document.getElementById("path");
      const platformDirInput = document.getElementById("platformDir");
      if (!pathInput.value) pathInput.value = "/workspace";
      if (!platformDirInput.value) platformDirInput.value = "/opt/1cv8/current";
    }
  }
  backendSel.addEventListener("change", syncBackend);
  backendSel.addEventListener("change", refreshDistrField);
  document.getElementById("platformVersion")
    ?.addEventListener("change", refreshDistrField);
  backendSel.addEventListener("change", syncCodeIndexUi);
  backendSel.addEventListener("change", syncLicenseDir);
  document.getElementById("codeIndexEnabled")
    .addEventListener("change", syncCodeIndexUi);
  document.getElementById("licenseServer")
    .addEventListener("input", syncLicenseDir);
  document.getElementById("path")
    .addEventListener("input", updateCodeIndexDefaults);
  document.getElementById("codeIndexCatalogDir")
    .addEventListener("input", () => { codeIndexCatalogDirty = true; });
  document.getElementById("codeIndexDir")
    .addEventListener("input", () => { codeIndexDirDirty = true; });
  syncBackend();
  syncCodeIndexUi();
  syncLicenseDir();
});

// ─── Скачивание расширения юнит-тестов ───────────────────────────────────────

// Отдаёт ЮнитТесты.cfe без ухода со страницы: временный <a download>.
// Файл лежит в статике (app/web/assets); имя с кириллицей кодируем для URL.
function downloadTestExtension() {
  const a = document.createElement("a");
  a.href = "/static/assets/" + encodeURIComponent("ЮнитТесты.cfe");
  a.download = "ЮнитТесты.cfe";
  document.body.appendChild(a);
  a.click();
  a.remove();
}

// ─── Живая проверка имени ────────────────────────────────────────────────────

function setupNameValidation() {
  const nameInput = document.getElementById("name");
  nameInput.addEventListener("blur", () => { validateNameField(); });
  nameInput.addEventListener("input", () => {
    document.getElementById("nameError").textContent = "";
  });
}

async function validateNameField() {
  const name = document.getElementById("name").value;
  const errElem = document.getElementById("nameError");
  if (!name) {
    setError("nameError", "Имя обязательно");
    return false;
  }
  try {
    const r = await fetch("/api/env/projects/validate-name", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    });
    const data = await r.json();
    if (!data.ok) {
      setError("nameError", data.error || "Некорректное имя");
      return false;
    }
    errElem.textContent = "";
    return true;
  } catch (e) {
    setError("nameError", `Ошибка проверки: ${e.message}`);
    return false;
  }
}

// ─── Требования ───────────────────────────────────────────────────────────────

async function loadRequirements() {
  const container = document.getElementById("requirements");
  if (!container || container.dataset.loaded === "1") return;
  container.dataset.loaded = "1";
  container.textContent = "Проверка требований...";
  try {
    const r = await fetch("/api/env/projects/requirements");
    const data = await r.json();
    const reqs = data.requirements || [];
    container.innerHTML = "<strong>Требования:</strong><br>" + reqs.map(req =>
      `${req.ok ? "✓" : "✗"} ${escapeHtml(req.name)} — ${escapeHtml(req.detail)}`
    ).join("<br>");
    const license = document.getElementById("licenseDir");
    if (license && !license.value) license.value = data.license_dir || "";
    syncLicenseDir();
  } catch (e) {
    container.textContent = `Не удалось проверить требования: ${e.message}`;
  }
}

// ─── Вспомогательная функция: conn-объект или null ───────────────────────────

function readConn() {
  const backend = document.getElementById("backend").value;
  if (backend === "ssh") {
    return {
      host: document.getElementById("sshHost").value.trim(),
      port: parseInt(document.getElementById("sshPort").value, 10) || 22,
      user: document.getElementById("sshUser").value.trim() || null,
      key_path: document.getElementById("sshKeyPath").value.trim() || null,
    };
  }
  if (backend === "docker") {
    const conn = {};
    const image = document.getElementById("dockerImage").value.trim();
    if (image) conn.image = image;
    const host = document.getElementById("dockerDaemonHost").value.trim();
    if (host) {
      conn.host = host;
      const user = document.getElementById("dockerDaemonUser").value.trim();
      if (user) conn.user = user;
      const port = parseInt(document.getElementById("dockerDaemonPort").value, 10);
      if (port) conn.port = port;
    }
    // {} допустим: image и host необязательны; бэкенд возьмёт дефолт из образа-тулкита
    return conn;
  }
  return null;
}

// ─── Проверка наличия docker-образа (check-image) ────────────────────────────

async function refreshDistrField() {
  const backend = document.getElementById("backend").value;
  const distrFields = document.getElementById("distrFields");
  const distrPath = document.getElementById("distrPath");
  const imageHint = document.getElementById("imageExistsHint");
  const showImageHint = (tag) => {
    if (!imageHint) return;
    imageHint.textContent =
      `✓ Образ ${tag} уже собран — дистрибутив не нужен, сборка не потребуется.`;
    imageHint.style.display = "block";
  };
  if (imageHint) imageHint.style.display = "none";
  // Не docker — поле не нужно; снимаем required, иначе скрытое required-поле
  // заблокирует сабмит формы.
  if (backend !== "docker") {
    distrFields.style.display = "none";
    distrPath.required = false;
    return;
  }
  const platformVersion =
    (document.getElementById("platformVersion")?.value || "").trim();
  // Версия ещё не задана — образ проверить нельзя (тег зависит от версии).
  // Показываем поле и требуем дистрибутив: это безопасный дефолт, пользователь
  // сразу видит, что для docker нужен дистрибутив. После ввода версии ниже
  // сработает check-image и спрячет поле, если образ уже собран.
  if (!platformVersion) {
    distrFields.style.display = "block";
    distrPath.required = true;
    return;
  }
  try {
    const resp = await fetch("/api/env/projects/check-image", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        platform_version: platformVersion,
        backend: backend,
        conn: readConn(),
      }),
    });
    const data = await resp.json();
    // образа нет → поле обязательно и видимо; есть → прячем и поясняем почему
    distrFields.style.display = data.exists ? "none" : "block";
    distrPath.required = !data.exists;
    if (data.exists) showImageHint(data.tag || `ai1c-agent:${platformVersion}`);
  } catch (e) {
    // при ошибке проверки показываем поле (безопаснее требовать дистрибутив)
    distrFields.style.display = "block";
    distrPath.required = true;
  }
}

// ─── Проверка доступа к базе ───────────────────────────────────────────────────

async function checkDb() {
  const logElem = document.getElementById("dbLog");
  logElem.className = "log-output";
  logElem.style.display = "block";
  logElem.style.color = "";

  const platformDir = document.getElementById("platformDir").value.trim();
  if (!platformDir) {
    logElem.textContent = "Сначала заполните поле «Путь к платформе».";
    logElem.style.color = "var(--danger)";
    return;
  }
  logElem.textContent = "Проверка доступа к базе...";
  try {
    const r = await fetch("/api/env/projects/check-db", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        platform_dir: document.getElementById("platformDir").value,
        db_connection: document.getElementById("dbConnection").value,
        user: document.getElementById("dbUser").value || "",
        password: document.getElementById("dbPassword").value || "",
        backend: document.getElementById("backend").value,
        conn: readConn(),
      }),
    });
    const data = await r.json();
    logElem.innerHTML = `${data.ok ? "✓ Доступ есть" : "✗ Нет доступа"}<br>` +
      escapeHtml(data.log || "").replace(/\n/g, "<br>");
    logElem.style.color = data.ok ? "var(--success)" : "var(--danger)";
  } catch (e) {
    logElem.textContent = `✗ Ошибка: ${e.message}`;
    logElem.style.color = "var(--danger)";
  }
}

// ─── Авто-версия платформы из пути ───────────────────────────────────────────

function setupPlatformAutoVersion() {
  const dirInput = document.getElementById("platformDir");
  const verInput = document.getElementById("platformVersion");
  function tryFillVersion() {
    const m = dirInput.value.match(/(\d+\.\d+\.\d+(?:\.\d+)?)/);
    if (m) {
      verInput.value = m[1];
      refreshDistrField();
    }
  }
  dirInput.addEventListener("input", tryFillVersion);
  dirInput.addEventListener("change", tryFillVersion);
}

// ─── MCP ─────────────────────────────────────────────────────────────────────

async function loadMcp() {
  try {
    const r = await fetch("/api/mcp");
    const data = await r.json();
    mcpData = (data.mcp || []).map(m => ({
      id: String(m.id != null ? m.id : m.name),
      name: m.name || m.id,
      purpose: m.purpose || "",
    }));
    renderMcpPicker();
  } catch (e) {
    // тихо: справочник недоступен — picker будет пустым, хинт покажется
    mcpData = [];
    renderMcpPicker();
  }
}

function renderMcpPicker() {
  const pick = document.getElementById("mcpPick");
  const hint = document.getElementById("mcpHint");
  const addBtn = document.getElementById("mcpAddBtn");
  pick.innerHTML = "";
  pick.style.display = "none";

  if (mcpData.length === 0) {
    // справочник пуст — добавлять нечего
    hint.style.display = "";
    addBtn.style.display = "none";
    renderMcpSelected();
    return;
  }

  hint.style.display = "none";
  addBtn.style.display = "";
  const ph = document.createElement("option");
  ph.value = ""; ph.textContent = "— выберите MCP —";
  pick.appendChild(ph);
  for (const m of mcpData) {
    if (mcpSelectedIds.includes(m.id)) continue;   // уже добавлен
    const opt = document.createElement("option");
    opt.value = m.id;
    opt.textContent = m.name + (m.purpose ? ` — ${m.purpose}` : "");
    pick.appendChild(opt);
  }
  renderMcpSelected();
}

// Клик «Добавить» → показать выпадающий список для выбора.
function showMcpPicker() {
  const pick = document.getElementById("mcpPick");
  if (pick.options.length <= 1) {
    alert("Все серверы из справочника уже добавлены");
    return;
  }
  pick.style.display = "";
  pick.value = "";
  pick.focus();
}

// Выбор в выпадающем списке → добавить в список выбранных.
function addMcpFromPicker() {
  const pick = document.getElementById("mcpPick");
  const id = pick.value;
  if (!id || mcpSelectedIds.includes(id)) {
    pick.style.display = "none";
    return;
  }
  mcpSelectedIds.push(id);
  renderMcpPicker();   // перерисовать (исключить добавленный) + список
}

function removeMcp(id) {
  mcpSelectedIds = mcpSelectedIds.filter(x => x !== id);
  renderMcpPicker();
}

function renderMcpSelected() {
  const container = document.getElementById("mcpSelected");
  container.innerHTML = "";
  if (mcpSelectedIds.length === 0) {
    container.innerHTML = `<div class="mcp-list-empty">Пока ничего не выбрано</div>`;
    return;
  }
  for (const id of mcpSelectedIds) {
    const m = mcpData.find(x => x.id === id);
    const label = m ? (m.name + (m.purpose ? ` — ${m.purpose}` : "")) : id;
    const row = document.createElement("div");
    row.className = "mcp-selected-item";
    const span = document.createElement("span");
    span.textContent = label;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.title = "Убрать";
    btn.textContent = "✕";
    btn.addEventListener("click", () => removeMcp(id));
    row.appendChild(span);
    row.appendChild(btn);
    container.appendChild(row);
  }
}

// ─── Агенты ──────────────────────────────────────────────────────────────────

function renderAgents() {
  const container = document.getElementById("agentsGrid");
  container.innerHTML = "";

  for (const role of agentRoles) {
    const def = agentDefaults[role] || { model: "sonnet", effort: "medium" };
    const effortOpts = [
      { value: "low", label: "Low" },
      { value: "medium", label: "Medium" },
      { value: "high", label: "High" },
    ].map(o =>
      `<option value="${o.value}"${o.value === def.effort ? " selected" : ""}>${o.label}</option>`
    ).join("");

    const card = document.createElement("div");
    card.className = "agent-card";
    card.innerHTML = `
      <h3>${agentLabels[role]}</h3>
      <label>
        <span class="label-text">Model</span>
        <input type="text" data-agent-model="${role}" value="${def.model}">
      </label>
      <label>
        <span class="label-text">Effort</span>
        <select data-agent-effort="${role}">${effortOpts}</select>
      </label>
    `;
    container.appendChild(card);
  }
}

// ─── Создать проект ───────────────────────────────────────────────────────────

const CREATE_RECONNECT_TRIES = 3;

function formatElapsed(ms) {
  const total = Math.max(0, Math.floor(ms / 1000));
  const m = Math.floor(total / 60);
  const s = total % 60;
  return m ? `${m} мин ${s} с` : `${s} с`;
}

let busyTimer = null;

// Визуально заблокировать кнопку и показать, сколько уже идёт работа.
// Долгие шаги (content, сборка образа) молчат в журнале — без таймера
// непонятно, жив ли процесс.
function setBusy(busy, label) {
  const btn = document.getElementById("createBtn");
  const status = document.getElementById("createStatus");
  if (busyTimer) {
    clearInterval(busyTimer);
    busyTimer = null;
  }
  if (!btn) return;
  if (busy) {
    if (!btn.dataset.idleLabel) btn.dataset.idleLabel = btn.textContent;
    btn.disabled = true;
    btn.textContent = label || "Выполняется…";
    const startedAt = Date.now();
    const tick = () => {
      if (status) status.textContent = `выполняется… ${formatElapsed(Date.now() - startedAt)}`;
    };
    tick();
    busyTimer = setInterval(tick, 1000);
  } else {
    btn.disabled = false;
    if (btn.dataset.idleLabel) btn.textContent = btn.dataset.idleLabel;
    if (status) status.textContent = "";
  }
}

// Прочитать журнал стрима до конца. Бросает при обрыве соединения.
async function readStreamText(r, logElem) {
  const reader = r.body.getReader();
  const decoder = new TextDecoder();
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    logElem.textContent += decoder.decode(value, { stream: true });
    logElem.scrollTop = logElem.scrollHeight;
  }
}

async function createProject() {
  // Режим обновления окружения проекта
  if (updateProjectId !== null) {
    return updateEnv();
  }
  const backend = document.getElementById("backend").value;
  const ciEnabled = document.getElementById("codeIndexEnabled").checked;
  const ciCatalog = document.getElementById("codeIndexCatalogDir").value.trim();
  const ciDir = document.getElementById("codeIndexDir").value.trim();
  if (ciEnabled) {
    if (!isAbsolutePath(ciCatalog, backend) || !isAbsolutePath(ciDir, backend)) {
      alert("Укажите абсолютные пути для каталога кодовой базы и code_index");
      return;
    }
  }
  const body = {
    name: document.getElementById("name").value,
    path: document.getElementById("path").value,
    identifier: document.getElementById("identifier").value,
    email: document.getElementById("email").value,
    platform_dir: document.getElementById("platformDir").value,
    platform_version: document.getElementById("platformVersion").value,
    db_connection: document.getElementById("dbConnection").value,
    user: document.getElementById("dbUser").value || "",
    password: document.getElementById("dbPassword").value || "",
    web_publication: document.getElementById("webPublication").value || "",
    backend: document.getElementById("backend").value,
    license_server: document.getElementById("licenseServer").value || null,
    mcp_ids: [...mcpSelectedIds],
    code_index: {
      enabled: ciEnabled,
      catalog_dir: ciCatalog,
      code_index_dir: ciDir,
    },
    agents: agentRoles.map(role => ({
      agent: role,
      model: document.querySelector(`input[data-agent-model="${role}"]`).value,
      effort: document.querySelector(`select[data-agent-effort="${role}"]`).value,
    })),
    dump_cf: document.getElementById("dumpCf").checked,
    dump_cfe: document.getElementById("dumpCfe").checked,
    install_tools: document.getElementById("installTools").checked,
    git_init: document.getElementById("gitInit").checked,
    update: false,
  };
  body.distr_path = (document.getElementById("distrPath")?.value || "").trim();
  const conn = readConn();
  if (conn) body.conn = conn;
  if (body.backend === "docker") {
    const license = document.getElementById("licenseDir").value.trim();
    body.license_dir = license || null;
    body.db_dir = document.getElementById("dbDir").value.trim() || null;
  } else {
    body.db_dir = null;
  }

  const logElem = document.getElementById("createLog");
  logElem.className = "log-output";
  logElem.style.display = "block";
  logElem.style.color = "";
  logElem.textContent = "";

  setBusy(true, "Создание…");
  // Создание идёт в фоне на сервере, а стрим — только журнал: обрыв
  // соединения не прерывает работу. На обрыве переподключаемся к журналу.
  let jobId = null;        // pid из X-Project-Id — нужен для переподключения
  let logPath = null;      // путь к журналу на сервере (X-Log-Path)
  let reconnects = 0;
  try {
    for (;;) {
      const r = jobId === null
        ? await fetch("/api/env/projects/create/stream", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
          })
        : await fetch(`/api/env/projects/create/stream/${jobId}`);
      if (!r.ok || !r.body) {
        let detail = r.statusText;
        try { detail = (await r.json()).detail || detail; } catch (e) {}
        if (jobId !== null) {
          throw new Error(detail);
        }
        logElem.textContent = `✗ Ошибка: ${detail}`;
        logElem.style.color = "var(--danger)";
        return;
      }
      const pidHeader = r.headers.get("X-Project-Id");
      if (pidHeader) jobId = pidHeader;
      logPath = r.headers.get("X-Log-Path") || logPath;
      if (reconnects > 0) {
        // Переподключение отдаёт журнал с начала — перерисовываем целиком.
        logElem.textContent = "";
      }
      try {
        await readStreamText(r, logElem);
        return;                                // стрим завершился штатно
      } catch (e) {
        reconnects += 1;
        if (jobId === null || reconnects > CREATE_RECONNECT_TRIES) throw e;
        logElem.textContent +=
          `\n…связь с сервером прервалась (${e.message}), переподключаюсь к журналу...\n`;
        logElem.scrollTop = logElem.scrollHeight;
        await new Promise(res => setTimeout(res, 1500));
      }
    }
  } catch (e) {
    let hint = "";
    if (jobId !== null) {
      hint = "\nСоздание продолжается на сервере — проект появится в списке «Проекты».";
      if (logPath) hint += `\nЖурнал: ${logPath}`;
    }
    logElem.textContent += `\n✗ Связь с сервером прервалась: ${e.message}${hint}`;
    logElem.style.color = "var(--danger)";
  } finally {
    setBusy(false);
  }
}

// ─── Обновление версии окружения (?id=) ─────────────────────────────────────

async function updateEnv() {
  const body = {
    dump_cf: document.getElementById("dumpCf").checked,
    dump_cfe: document.getElementById("dumpCfe").checked,
    install_tools: document.getElementById("installTools").checked,
  };

  const logElem = document.getElementById("createLog");
  logElem.className = "log-output";
  logElem.style.display = "block";
  logElem.style.color = "";
  logElem.textContent = "Обновление окружения...";

  setBusy(true, "Обновление…");
  try {
    const r = await fetch(`/api/env/projects/${updateProjectId}/update-env`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });

    if (r.status !== 200) {
      const err = await r.json().catch(() => ({}));
      logElem.textContent = `✗ Ошибка: ${err.detail || r.status}`;
      logElem.style.color = "var(--danger)";
      return;
    }

    const data = await r.json();
    let html = `<strong>✓ Окружение обновлено!</strong>\n\nВерсия окружения: ${escapeHtml(data.project.env_version)}\n\nСобытия:\n`;
    for (const evt of (data.events || [])) {
      html += `\n[${escapeHtml(evt.step)}] ${escapeHtml(evt.status)}${evt.detail ? " " + escapeHtml(evt.detail) : ""}`;
    }
    // .log-output имеет white-space: pre-wrap — переносы \n рендерятся сами.
    logElem.innerHTML = html;
    logElem.style.color = "var(--success)";
  } catch (e) {
    logElem.textContent = `✗ Ошибка: ${e.message}`;
    logElem.style.color = "var(--danger)";
  } finally {
    setBusy(false);
  }
}

// ─── Предзаполнение по ?id= ────────────────────────────────────────────────

async function checkUrlParams() {
  const params = new URLSearchParams(window.location.search);
  const id = params.get("id");
  if (!id) return;

  try {
    const r = await fetch(`/api/env/projects/${id}`);
    if (r.status !== 200) return;
    const data = await r.json();
    const p = data.project;
    updateProjectId = id;

    document.getElementById("name").value = p.name || "";
    document.getElementById("path").value = p.path || "";
    document.getElementById("identifier").value = p.identifier || "";
    document.getElementById("email").value = p.email || "";
    document.getElementById("platformDir").value = p.platform_dir || "";
    document.getElementById("platformVersion").value = p.platform_version || "";
    document.getElementById("dbConnection").value = p.db_connection || "";
    document.getElementById("webPublication").value = p.web_publication || "";
    document.getElementById("name").readOnly = true;
    document.getElementById("path").readOnly = true;

    // Best-effort prefill for backend/licenseServer (ssh update-env is a follow-up)
    if (p.backend) document.getElementById("backend").value = p.backend;
    if (p.license_server) document.getElementById("licenseServer").value = p.license_server;

    // Предзаполнить ранее выбранные MCP проекта
    mcpSelectedIds = (p.mcp_ids || []).map(x => String(x));
    renderMcpSelected();

    document.getElementById("createBtn").textContent = "Обновить";

    // При обновлении версии окружения выгрузки cf/cfe и git init не выполняются —
    // прячем эти опции, чтобы не вводить в заблуждение.
    for (const itemId of ["dumpCfItem", "dumpCfeItem", "gitInitItem"]) {
      const el = document.getElementById(itemId);
      if (el) el.style.display = "none";
    }
    syncCodeIndexUi();
    syncLicenseDir();
  } catch (e) {
    console.error("Ошибка загрузки проекта:", e);
  }
}

function setError(elementId, message) {
  const elem = document.getElementById(elementId);
  elem.textContent = message;
  elem.style.color = "var(--danger)";
  elem.style.fontSize = "0.875rem";
  elem.style.marginTop = "4px";
}

function setSuccess(elementId, message) {
  const elem = document.getElementById(elementId);
  elem.textContent = message;
  elem.style.color = "var(--success)";
  elem.style.fontSize = "0.875rem";
  elem.style.marginTop = "4px";
}
