"use strict";

const get = (id) => document.getElementById(id);
const workflow = "capturar.yml";
const runPrefix = "Arquivo Web · ";
const activeStates = new Set(["requested", "queued", "waiting", "pending", "in_progress"]);
const labels = {
  idle: "Aguardando", queued: "Na fila", running: "Em execução",
  complete: "Concluída", paused: "Parcial", error: "Falhou", expired: "Expirada",
};
const num = new Intl.NumberFormat("pt-BR");
let connection = null;
let currentRun = null;
let currentArtifact = null;
let currentDetail = null;
let stopPending = false;
let watchVersion = 0;
let watchTimer;
let historyVersion = 0;

function message(id, value = "") {
  const item = get(id);
  item.textContent = value;
  item.hidden = !value;
}

function repoCandidate() {
  const host = location.hostname;
  if (!host.endsWith(".github.io")) return "";
  const owner = host.slice(0, -".github.io".length);
  const name = location.pathname.split("/").filter(Boolean)[0] || host;
  return name === "index.html" ? `${owner}/${host}` : `${owner}/${name}`;
}

function normalizeRepo(value) {
  const result = value.trim().replace(/^https:\/\/github\.com\//i, "").replace(/\/$/, "");
  if (!/^[a-z0-9][a-z0-9-]{0,38}\/[a-z0-9_.-]{1,100}$/i.test(result)) {
    throw new Error("Informe o repositório no formato usuario/repositorio.");
  }
  return result;
}

async function api(path, options = {}, credentials = connection) {
  if (!credentials) throw new Error("Conecte o repositório do GitHub.");
  let response;
  try {
    response = await fetch(`https://api.github.com/repos/${credentials.repo}${path}`, {
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(18000),
      ...options,
      headers: {
        Authorization: `Bearer ${credentials.token}`,
        Accept: "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        ...(options.body ? { "Content-Type": "application/json" } : {}),
      },
    });
  } catch {
    throw new Error("Sem resposta da API do GitHub. Verifique a conexão e tente novamente.");
  }
  if (response.status === 401) throw new Error("O token é inválido ou expirou.");
  if (response.status === 403) {
    if (response.headers.get("x-ratelimit-remaining") === "0") throw new Error("Limite da API do GitHub atingido. Tente mais tarde.");
    if (options.method === "POST" && path.endsWith("/dispatches")) {
      const reason = await response.json().catch(() => ({}));
      const detail = typeof reason.message === "string" ? " GitHub: " + reason.message.slice(0, 200) : "";
      const error = new Error(`Pedido recusado (403). Verifique se o token inclui ${credentials.repo} e a permissão Actions: Read and write. Você também pode executar pela sua conta do GitHub.${detail}`);
      error.dispatchDenied = true;
      throw error;
    }
    throw new Error("O GitHub recusou a operação. Confira o acesso do token ao repositório e as permissões indicadas na conexão.");
  }
  if (response.status === 404) throw new Error("O GitHub não encontrou o repositório, o workflow ou a execução solicitada.");
  if (response.status === 422) throw new Error("O GitHub recusou as opções ou a branch do workflow.");
  if (!response.ok) throw new Error(`A API do GitHub retornou o erro ${response.status}.`);
  return response.status === 204 ? null : response.json();
}

function syncManualRepo() {
  const knownRepo = connection?.repo || repoCandidate();
  get("manual-repo-field").hidden = Boolean(knownRepo);
  get("start-label").textContent = connection ? "Iniciar captura" : "Continuar pelo GitHub";
  const link = get("manual-link");
  try {
    const repo = normalizeRepo(knownRepo || get("manual-repo").value);
    link.href = `https://github.com/${repo}/actions/workflows/${workflow}`;
    link.hidden = false;
  } catch {
    link.removeAttribute("href");
    link.hidden = true;
  }
}

function syncManualOptions() {
  if (!get("manual-guide").open) return;
  try {
    const { id, operation, ...settings } = captureRequest();
    get("manual-options").value = JSON.stringify(settings);
  } catch {
    get("manual-options").value = "";
  }
}

get("manual-guide").addEventListener("toggle", syncManualOptions);
get("manual-repo").addEventListener("input", syncManualRepo);
get("capture-form").addEventListener("input", syncManualOptions);
get("capture-form").addEventListener("change", syncManualOptions);
syncManualRepo();

function syncTokenLink() {
  const url = new URL("https://github.com/settings/personal-access-tokens/new");
  try {
    const owner = normalizeRepo(get("repository").value).split("/")[0];
    url.search = new URLSearchParams({ name: "Arquivo Web", target_name: owner,
      actions: "write", checks: "read", contents: "read" }).toString();
  } catch {
    // O repositório pode estar incompleto durante a edição.
  }
  get("new-token").href = url.href;
}
get("repository").addEventListener("input", syncTokenLink);

function openConnection() {
  if (connection) get("repository").value = connection.repo;
  if (!get("repository").value) get("repository").value = repoCandidate();
  syncTokenLink();
  message("connect-error");
  get("disconnect").hidden = !connection;
  get("connect-dialog").showModal();
}

get("connect").addEventListener("click", openConnection);
get("help").addEventListener("click", () => get("help-dialog").showModal());
for (const button of document.querySelectorAll("[data-close]")) {
  button.addEventListener("click", () => get(button.dataset.close).close());
}

get("connect-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  message("connect-error");
  const button = get("connect-submit");
  button.disabled = true;
  button.textContent = "Conectando…";
  try {
    const draft = { repo: normalizeRepo(get("repository").value), token: get("token").value.trim() };
    const [repo, definition] = await Promise.all([
      api("", {}, draft),
      api(`/actions/workflows/${workflow}`, {}, draft),
    ]);
    if (!repo.default_branch || definition.state !== "active") {
      throw new Error("Ative o workflow Capturar site na aba Actions do repositório.");
    }
    connection = { ...draft, branch: repo.default_branch };
    syncManualRepo();
    stopWatching();
    clearResume();
    render(null);
    get("connect").classList.add("connected");
    get("connection-label").textContent = "GitHub conectado";
    get("token").value = "";
    get("connect-dialog").close();
    if (location.hash === "#historico") loadHistory();
    else restoreRun();
  } catch (error) {
    message("connect-error", error.message);
  } finally {
    button.disabled = false;
    button.textContent = "Conectar";
  }
});

get("disconnect").addEventListener("click", () => {
  connection = null;
  syncManualRepo();
  stopWatching();
  clearResume();
  render(null);
  get("connect").classList.remove("connected");
  get("connection-label").textContent = "Conectar GitHub";
  get("token").value = "";
  get("connect-dialog").close();
  get("start").disabled = false;
  if (location.hash === "#historico") loadHistory();
});

function memoryKey() {
  return connection ? `arquivo-web-run:${connection.repo.toLowerCase()}` : "";
}

function storeRun(id) {
  if (!connection) return;
  try {
    sessionStorage.setItem(memoryKey(), id);
  } catch {
    // O acompanhamento continua na aba mesmo sem armazenamento.
  }
}

async function restoreRun() {
  if (!connection) return;
  let id;
  try {
    id = sessionStorage.getItem(memoryKey());
  } catch {
    return;
  }
  if (/^[1-9]\d*$/.test(id || "")) watchRun(id);
}

function syncForm() {
  const mode = get("capture-form").elements.mode.value;
  const unlimited = get("unlimited").checked;
  get("snapshot-field").hidden = mode !== "archive";
  get("fallback").disabled = mode === "archive";
  get("render").disabled = mode === "archive";
  get("settle-ms").disabled = get("render").disabled || !get("render").checked;
  get("pages").disabled = unlimited;
  get("depth").disabled = unlimited;
  syncManualOptions();
}

get("capture-form").addEventListener("change", syncForm);
syncForm();

function captureUrl(value, label = "Endereço do site") {
  const original = value.trim().replace(/\\/g, "/");
  if (!original || original.length > 1500 || /[\x00-\x20\x7f]/.test(original)) {
    throw new Error(`${label}: informe um endereço web válido de até 1.500 caracteres.`);
  }
  const address = /^[a-z][a-z0-9+.-]*:\/\//i.test(original) ? original : `https://${original.replace(/^\/+/, "")}`;
  let url;
  try {
    url = new URL(address);
  } catch {
    throw new Error(`${label}: informe um endereço web válido.`);
  }
  if (!["http:", "https:"].includes(url.protocol) || !url.hostname.includes(".") ||
      url.username || url.password || /^https?:\/\/[^/?#]*@/i.test(address) ||
      (url.port && !["80", "443"].includes(url.port))) {
    throw new Error(`${label}: informe um endereço HTTP ou HTTPS público, sem usuário ou senha.`);
  }
  return url.href;
}

function captureInteger(field, label, fallback, minimum, maximum) {
  const value = get(field).value === "" ? fallback : Number(get(field).value);
  if (!Number.isInteger(value) || value < minimum || value > maximum) {
    throw new Error(`${label}: informe um número inteiro entre ${num.format(minimum)} e ${num.format(maximum)}.`);
  }
  return value;
}

function captureRequest() {
  const url = captureUrl(get("url").value);
  const extraLines = get("extra-urls").value.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
  if (extraLines.length > 10) throw new Error("Informe no máximo 10 outros endereços do aplicativo, um por linha.");
  const extraUrls = [...new Set(extraLines.map((line, index) => captureUrl(line, `Outro endereço ${index + 1}`)))].filter((item) => item !== url);
  const mode = get("capture-form").elements.mode.value;
  const request = {
    id: crypto.randomUUID().split("-").slice(0, 2).join(""),
    operation: "capture",
    url,
    mode,
    snapshot: mode === "archive" ? get("snapshot").value.replaceAll("-", "") : "",
    pages: get("unlimited").checked ? 100 : captureInteger("pages", "Máximo de páginas", 100, 1, 1000000),
    depth: get("unlimited").checked ? 12 : captureInteger("depth", "Profundidade", 12, 0, 1000),
    settle_ms: captureInteger("settle-ms", "Espera após abrir cada página", 2500, 1000, 15000),
    extra_urls: extraUrls,
    resume: get("resume-source").value,
  };
  for (const field of ["wide", "deep", "bundles", "render", "fallback", "unlimited", "demo"]) {
    request[field] = !get(field).disabled && get(field).checked;
  }
  if (request.unlimited) {
    request.pages = 100;
    request.depth = 12;
  }
  return request;
}

async function dispatch(request, credentials) {
  return api(`/actions/workflows/${workflow}/dispatches`, {
    method: "POST",
    body: JSON.stringify({ ref: credentials.branch, inputs: { request: JSON.stringify(request) } }),
  }, credentials);
}

function stopWatching() {
  watchVersion += 1;
  clearTimeout(watchTimer);
  stopPending = false;
  return watchVersion;
}

get("capture-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  message("form-error");
  const credentials = connection;
  const button = get("start");
  try {
    const request = captureRequest();
    if (!credentials) {
      get("manual-guide").open = true;
      syncManualOptions();
      const field = get("manual-options");
      field.focus();
      field.select();
      return;
    }
    button.disabled = true;
    const response = await dispatch(request, credentials);
    if (credentials !== connection) return;
    message("activity-error");
    const version = stopWatching();
    render({ state: "queued", note: "Localizando a nova execução no GitHub" });
    clearResume();
    if (response?.workflow_run_id) watchRun(response.workflow_run_id);
    else findRun(request.id, version, 0);
  } catch (error) {
    message("form-error", error.message);
    if (error.dispatchDenied) {
      get("manual-guide").open = true;
      syncManualOptions();
    }
    button.disabled = false;
  }
});

async function findRun(tag, version, attempt) {
  if (version !== watchVersion) return;
  try {
    const { workflow_runs: runs } = await api(`/actions/workflows/${workflow}/runs?event=workflow_dispatch&per_page=30`);
    if (version !== watchVersion) return;
    const match = runs.find((run) => run.display_title === runPrefix + tag);
    if (match) {
      watchRun(match.id);
      return;
    }
    if (attempt >= 25) throw new Error("A solicitação foi enviada. Consulte o Histórico para encontrar a execução.");
    watchTimer = setTimeout(() => findRun(tag, version, attempt + 1), 4500);
  } catch (error) {
    if (version !== watchVersion) return;
    render({ state: "queued", note: "Aguardando confirmação do GitHub" });
    get("start").disabled = false;
    message("activity-error", error.message);
  }
}

function baseState(run) {
  if (run.status === "in_progress") return "running";
  if (activeStates.has(run.status)) return "queued";
  if (["cancelled", "timed_out"].includes(run.conclusion)) return "paused";
  return run.conclusion === "success" ? "complete" : "error";
}

async function readProgress(run, credentials) {
  const params = new URLSearchParams({ check_name: `Arquivo Web ${run.id} · ${run.run_attempt || 1}`, filter: "all", per_page: "20" });
  const info = await api(`/commits/${run.head_sha}/check-runs?${params}`, {}, credentials);
  for (const check of info.check_runs) {
    const text = check.output?.summary;
    if (!text) continue;
    try {
      return JSON.parse(text);
    } catch {
      continue;
    }
  }
  return null;
}

function stepNote(jobs) {
  const running = jobs.flatMap((job) => job.steps || []).find((step) => step.status === "in_progress");
  return running?.name || "O GitHub está preparando o runner";
}

async function watchRun(id) {
  const version = stopWatching();
  const credentials = connection;
  storeRun(id);
  render({ state: "queued", note: "Consultando execução no GitHub" });
  message("activity-error");
  await pollRun(id, version, credentials);
}

async function pollRun(id, version, credentials) {
  if (version !== watchVersion || !credentials) return;
  try {
    const run = await api(`/actions/runs/${id}`, {}, credentials);
    if (version !== watchVersion) return;
    const complete = run.status === "completed";
    const [progressResult, supplemental] = await Promise.allSettled([
      readProgress(run, credentials),
      complete
        ? api(`/actions/runs/${id}/artifacts?per_page=20`, {}, credentials)
        : api(`/actions/runs/${id}/jobs?per_page=10`, {}, credentials),
    ]);
    if (version !== watchVersion) return;
    const detail = progressResult.status === "fulfilled" ? progressResult.value : null;
    const more = supplemental.status === "fulfilled" ? supplemental.value : null;
    const match = more?.artifacts?.find((item) => item.name === "site.zip");
    const artifact = match && !match.expired ? match : null;
    let state = baseState(run);
    let note = state === "queued" ? "Aguardando um runner disponível" :
      state === "running" ? stepNote(more?.jobs || []) :
      state === "paused" ? "Execução interrompida" :
      state === "complete" ? "Cópia pronta" : "O GitHub encerrou a execução com erro";
    if (detail?.note && (state === "running" || complete)) note = detail.note;
    if (complete) {
      if (detail?.status === "failed" || run.conclusion === "failure") state = "error";
      else if (detail?.status === "paused") state = "paused";
      else if (state === "complete" && match?.expired) state = "expired";
      if (state === "expired") note = "O prazo de armazenamento do ZIP terminou";
      if (!artifact && state === "complete") {
        state = "error";
        note = "O ZIP desta execução está indisponível";
      }
    }
    if (stopPending && !complete) note = "Parada solicitada. Aguardando o runner...";
    render({ state, run, artifact, detail, note });
    if (progressResult.status === "rejected") message("activity-error", progressResult.reason.message);
    else if (supplemental.status === "rejected") message("activity-error", supplemental.reason.message);
    else message("activity-error");
    if (!complete) watchTimer = setTimeout(() => pollRun(id, version, credentials), 7000);
  } catch (error) {
    if (version !== watchVersion) return;
    message("activity-error", error.message);
    watchTimer = setTimeout(() => pollRun(id, version, credentials), 12000);
  }
}

function displaySize(bytes) {
  if (!Number.isFinite(bytes)) return "—";
  if (bytes < 1024 * 1024) return `${num.format(Math.ceil(bytes / 1024))} KB`;
  if (bytes < 1024 ** 3) return `${num.format(Math.round(bytes / (1024 * 1024) * 10) / 10)} MB`;
  return `${num.format(Math.round(bytes / 1024 ** 3 * 10) / 10)} GB`;
}

function render(info) {
  const { state = "idle", run = null, artifact = null, detail = null, note = "Aguardando início" } = info || {};
  currentRun = run;
  currentArtifact = artifact;
  currentDetail = detail;
  const percent = state === "complete" ? 100 : Math.max(0, Math.min(100, Number(detail?.percent) || 0));
  get("status-pill").dataset.state = state;
  get("status-label").textContent = labels[state];
  get("progress-note").textContent = note;
  get("percent").textContent = `${percent}%`;
  get("progress").value = percent;
  get("page-count").textContent = Number.isFinite(detail?.pages) ? num.format(detail.pages) : "—";
  get("file-count").textContent = Number.isFinite(detail?.files) ? num.format(detail.files) : "—";
  get("size-count").textContent = displaySize(detail?.bytes ?? artifact?.size_in_bytes);
  const log = get("console");
  const lines = Array.isArray(detail?.activity) ? detail.activity.filter((line) => typeof line === "string") : [];
  if (lines.length) {
    if (log.dataset.last !== lines.join("\n")) {
      const nearBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 30;
      log.replaceChildren(...lines.map((text) => {
        const line = document.createElement("div");
        line.className = "line";
        line.textContent = text;
        return line;
      }));
      log.dataset.last = lines.join("\n");
      if (nearBottom) log.scrollTop = log.scrollHeight;
    }
  } else {
    const empty = document.createElement("div");
    empty.className = "console-idle";
    empty.textContent = "$ Os eventos da captura aparecem aqui.";
    log.replaceChildren(empty);
    log.dataset.last = "";
  }
  get("job-actions").hidden = !run;
  get("view-run").hidden = !run;
  const runLink = run && `https://github.com/${connection.repo}/actions/runs/${run.id}`;
  if (runLink) get("view-run").href = runLink;
  get("download").hidden = !artifact;
  if (artifact && runLink) get("download").href = `${runLink}/artifacts/${artifact.id}`;
  get("artifact-note").hidden = !artifact;
  get("stop").hidden = !run || run.status === "completed";
  get("stop").disabled = stopPending;
  get("resume").hidden = !artifact || !detail?.request || state === "error";
  get("start").disabled = state === "running" || state === "queued";
}

get("stop").addEventListener("click", async () => {
  if (!currentRun || stopPending) return;
  const run = currentRun;
  const credentials = connection;
  get("stop").disabled = true;
  message("activity-error");
  try {
    await dispatch({ operation: "stop", target: String(run.id) }, credentials);
    if (run.id !== currentRun?.id || credentials !== connection) return;
    stopPending = true;
    get("progress-note").textContent = "Parada solicitada. Aguardando o runner...";
  } catch (error) {
    message("activity-error", error.message);
    get("stop").disabled = false;
  }
});

function clearResume() {
  get("resume-source").value = "";
  get("resume-notice").hidden = true;
  syncManualOptions();
}

get("clear-resume").addEventListener("click", clearResume);
get("resume").addEventListener("click", () => {
  if (!currentRun || !currentArtifact || !currentDetail?.request) return;
  const { request } = currentDetail;
  get("url").value = request.url;
  get("capture-form").elements.mode.value = request.mode;
  get("snapshot").value = request.snapshot?.replace(/^(\d{4})(\d{2})(\d{2})$/, "$1-$2-$3") || "";
  get("pages").value = request.pages;
  get("depth").value = request.depth;
  for (const field of ["wide", "deep", "render", "fallback", "unlimited", "demo"]) get(field).checked = request[field];
  get("bundles").checked = request.bundles !== false;
  get("settle-ms").value = Number.isInteger(request.settle_ms) ? request.settle_ms : 2500;
  get("extra-urls").value = Array.isArray(request.extra_urls) ? request.extra_urls.filter((value) => typeof value === "string").join("\n") : "";
  get("resume-source").value = currentRun.id;
  get("resume-label").textContent = `Retomando a execução #${currentRun.run_number}`;
  get("resume-notice").hidden = false;
  syncForm();
  get("url").focus();
});

function currentView() {
  const history = location.hash === "#historico";
  get("capture-view").hidden = history;
  get("history-view").hidden = !history;
  if (history) {
    get("capture-nav").removeAttribute("aria-current");
    get("history-nav").setAttribute("aria-current", "page");
    loadHistory();
  } else {
    get("history-nav").removeAttribute("aria-current");
    get("capture-nav").setAttribute("aria-current", "page");
  }
}

async function loadHistory() {
  const version = ++historyVersion;
  const credentials = connection;
  const list = get("history-list");
  list.replaceChildren();
  if (!credentials) {
    message("history-message", "Conecte um repositório para ver as capturas.");
    return;
  }
  message("history-message", "Consultando execuções do GitHub…");
  try {
    const { workflow_runs: runs } = await api(`/actions/workflows/${workflow}/runs?event=workflow_dispatch&per_page=50`);
    if (version !== historyVersion || credentials !== connection) return;
    const captures = runs.filter((run) => run.display_title.startsWith(runPrefix));
    message("history-message", captures.length ? "" : "Nenhuma captura encontrada neste repositório.");
    for (const run of captures) {
      const li = document.createElement("li");
      const caption = document.createElement("div");
      const title = document.createElement("b");
      const time = document.createElement("small");
      title.textContent = `Captura #${run.run_number}`;
      time.textContent = new Date(run.created_at).toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" });
      caption.append(title, time);
      const pill = document.createElement("span");
      pill.className = "status-pill";
      pill.dataset.state = baseState(run);
      pill.textContent = pill.dataset.state === "complete" ? "Finalizada" : labels[pill.dataset.state];
      const button = document.createElement("button");
      button.type = "button";
      button.className = "button button-outline";
      button.textContent = "Abrir";
      button.addEventListener("click", () => {
        location.hash = "captura";
        watchRun(run.id);
      });
      li.append(caption, pill, button);
      list.append(li);
    }
  } catch (error) {
    if (version === historyVersion && credentials === connection) message("history-message", error.message);
  }
}

get("refresh-history").addEventListener("click", loadHistory);
window.addEventListener("hashchange", currentView);
currentView();
