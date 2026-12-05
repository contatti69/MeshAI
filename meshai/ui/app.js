/* MeshAI - applicazione UI: router, chrome, aggiornamenti periodici. */
import {
  $, applyStaticTranslations, applyTheme, esc, loadI18n, state, t, api, toast, closeModal,
} from "./core.js";
import { renderers, actions, renderStatsStrip } from "./views.js";

const PAGES = ["home", "nodes", "network", "models", "chat", "agent", "jobs", "metrics", "settings", "diag", "federation"];
const PAGE_TITLE_KEYS = {
  home: "nav.home", nodes: "nav.nodes", network: "nav.network", models: "nav.models",
  chat: "nav.chat", agent: "nav.agent", jobs: "nav.jobs", metrics: "nav.metrics", settings: "nav.settings",
  diag: "nav.diag", federation: "nav.federation",
};

let countdownTimer = null;
let downloadTimer = null;

async function boot() {
  applyTheme();
  await loadI18n();
  document.documentElement.lang = state.lang;
  $("#lang-select").value = state.lang;
  applyStaticTranslations();
  bind();
  await refreshAll();
  await route();
  setInterval(poll, 4000);
}

function bind() {
  window.addEventListener("hashchange", () => { route(); });
  document.addEventListener("meshai:render", () => render());
  document.addEventListener("meshai:refresh", async (event) => {
    const page = event.detail?.page || state.page;
    await refreshAll();
    await refreshPageData(page);
    render();
  });
  document.addEventListener("meshai:toast", (event) => {
    toast(event.detail.message, event.detail.kind, event.detail.remedy);
  });
  $("#lang-select").addEventListener("change", async (event) => {
    state.lang = event.target.value;
    localStorage.setItem("meshai.lang", state.lang);
    await loadI18n();
    document.documentElement.lang = state.lang;
    applyStaticTranslations();
    render();
  });
  $("#theme-toggle").addEventListener("click", () => {
    const order = ["auto", "light", "dark"];
    state.theme = order[(order.indexOf(state.theme) + 1) % order.length];
    localStorage.setItem("meshai.theme", state.theme);
    applyTheme();
    toast(`${t("settings.theme")}: ${t(`settings.theme_${state.theme}`)}`);
  });
  $("#refresh").addEventListener("click", async () => {
    await refreshAll();
    await refreshPageData(state.page);
    render();
  });
  $("#ack-onboarding").addEventListener("click", async () => {
    try {
      await api("/api/onboarding/ack", { method: "POST" });
      $("#banner-first-run").hidden = true;
      await refreshAll();
      render();
    } catch (error) {
      toast(error.message, "error", error.remediation);
    }
  });
  $("#modal-close").addEventListener("click", closeModal);
  $("#view").addEventListener("click", onClick);
  $("#view").addEventListener("submit", onSubmit);
  $("#view").addEventListener("keydown", onKeydown);
}

async function refreshAll() {
  try {
    const [status, nodes, jobs] = await Promise.all([
      api("/api/status"), api("/api/nodes"), api("/api/jobs?limit=20"),
    ]);
    state.status = status;
    state.nodes = nodes.nodes || [];
    state.jobs = jobs.jobs || [];
    updateChrome(false);
  } catch (error) {
    state.status = null;
    updateChrome(true, error);
  }
}

async function refreshPageData(page) {
  try {
    if (page === "models") {
      state.models = await api("/api/models");
      if (state.models.catalog.length && !state.chat.model) {
        const first = state.models.installed[0] || state.models.catalog[0];
        state.chat.model = first?.id || "";
      }
      const tab = state.modelTab || "catalog";
      // il riepilogo dei repository serve sempre (conteggio nella tab)
      state.repos = await api("/api/models/repos").catch(() => state.repos);
      if (tab === "repos" || tab === "recommend") {
        state.remote = await api(
          `/api/models/remote?class_id=${encodeURIComponent(state.remoteClass || "local")}` +
          `&q=${encodeURIComponent(state.remoteQuery || "")}&limit=160`,
        ).catch(() => state.remote);
        if (tab === "recommend") await refreshRecommendations();
      }
    } else if (page === "chat") {
      if (!state.models.installed?.length) state.models = await api("/api/models");
      if (!state.chat.model) {
        const first = state.models.installed[0] || state.models.catalog[0];
        state.chat.model = first?.id || "";
      }
    } else if (page === "agent") {
      if (!state.models.installed?.length) state.models = await api("/api/models");
      if (!state.agent.model) {
        const first = state.models.installed[0] || state.models.catalog[0];
        state.agent.model = first?.id || "";
      }
      try {
        const info = await api("/api/agent/tools");
        state.agent.toolsCatalog = info.tools || [];
        if (Array.isArray(info.models) && info.models.length && !state.agent.model) {
          state.agent.model = info.models[0];
        }
      } catch (error) {
        state.agent.toolsCatalog = [];
      }
    } else if (page === "network") {
      await refreshAvailability();
    } else if (page === "settings") {
      state.settings = await api("/api/settings");
      state.engine = state.settings.engine_install || state.engine;
    } else if (page === "diag") {
      state.diag = await api("/api/diag");
      state.logs = await api("/api/logs/tail?lines=80");
    } else if (page === "metrics") {
      state.metrics = await api("/api/metrics?hours=24");
    } else if (page === "jobs" && state.selectedJobId) {
      state.jobDetail = await api(`/api/jobs/${state.selectedJobId}`);
    }
  } catch (error) {
    toast(error.message, "error", error.remediation);
  }
}

async function refreshRecommendations() {
  const classes = (state.status?.platform?.classes) || [];
  const ids = ["local", ...classes.map((item) => item.id)];
  const results = await Promise.all(
    ids.map((id) => api(`/api/platform/recommend?class_id=${encodeURIComponent(id)}&limit=6`)
      .catch(() => null)),
  );
  const mapped = {};
  ids.forEach((id, index) => { if (results[index]) mapped[id] = results[index]; });
  state.recommendations = mapped;
  state.platformClasses = classes;
}

async function refreshAvailability() {
  try {
    state.availability = await api("/api/availability");
  } catch (error) {
    // la rete di disponibilita' e' opzionale: non blocca la pagina
    state.availability = state.availability || null;
  }
}

function updateChrome(offline, error) {
  const status = state.status;
  $("#brand-version").textContent = status ? `v${status.version}` : "v0.1.0";
  const hubState = $("#hub-state");
  if (!status) {
    hubState.className = "pill pill-err";
    hubState.textContent = t("common.offline_hub");
    hubState.title = error ? `${error.code || ""} ${error.message}` : "";
  } else {
    hubState.className = "pill pill-ok";
    hubState.textContent = t("common.hub_online");
    hubState.title = `${status.gui_url} · ${status.binds?.control || ""}`;
  }
  const statsStrip = $("#topbar-stats");
  if (statsStrip) statsStrip.innerHTML = renderStatsStrip(state);
  const modeBadge = $("#mode-badge");
  modeBadge.textContent = (status?.mode || "lan").toUpperCase();
  modeBadge.className = "badge badge-ok";
  // nome del nodo locale nella barra superiore (Home e tutte le pagine)
  const nodeName = $("#node-name");
  if (nodeName) {
    const localNode = (state.nodes || []).find((node) => node.is_local);
    const label = localNode?.name || localNode?.id || "";
    nodeName.textContent = label ? `${t("common.local_node")}: ${label}` : "";
    nodeName.title = label ? `${t("common.local_node")}: ${label}` : "";
    nodeName.hidden = !label;
  }
  // motore: installazione e attivazione di llama.cpp sempre visibili nella barra
  const engineBadge = $("#engine-badge");
  const engine = status?.engine || {};
  const installState = status?.engine_install?.state || {};
  const installName = installState.state || "idle";
  const installing = ["downloading", "verifying", "extracting", "installing"].includes(installName);
  engineBadge.hidden = false;
  if (!status) {
    engineBadge.textContent = t("common.engine_unknown");
    engineBadge.className = "badge badge-warn";
    engineBadge.title = "";
  } else if (installing) {
    const percent = Math.round((installState.progress || 0) * 100);
    engineBadge.textContent = `${t("common.engine_installing_badge")} ${percent}%`;
    engineBadge.className = "badge badge-warn";
    engineBadge.title = installState.message || t("home.engine_installing");
  } else if (engine.available) {
    engineBadge.textContent = `LLAMA.CPP · ${engine.build_id || engine.version || "?"}`;
    engineBadge.className = "badge badge-ok";
    engineBadge.title = t("common.engine_active_hint", {
      build: engine.build_id || "?",
      devices: (engine.devices || []).join(", "),
    });
  } else {
    engineBadge.textContent = t("common.engine_missing_badge");
    engineBadge.className = "badge badge-err";
    engineBadge.title = t("common.engine_missing_hint");
  }
  $("#banner-first-run").hidden = !(status && status.first_run);
  $("#footer-paths").textContent = status?.paths
    ? `${t("settings.data_dir")}: ${status.paths.data_dir}` : "";
}

async function route() {
  const raw = location.hash.replace(/^#\/?/, "").split("/")[0];
  const page = PAGES.includes(raw) ? raw : "home";
  if (page !== state.page) {
    clearInterval(countdownTimer);
    clearInterval(downloadTimer);
    state.page = page;
  }
  document.querySelectorAll("#nav a").forEach((link) => {
    link.classList.toggle("active", link.dataset.page === page);
    if (link.dataset.page === page) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  });
  $("#page-title").textContent = t(PAGE_TITLE_KEYS[page]);
  await refreshPageData(page);
  render();
  if (page === "network" && !state.scan && !state.scanning) {
    // primo ingresso nella pagina Rete: la scansione parte da sola
    Promise.resolve(actions["scan-network"]?.()).catch((error) => {
      toast(error.message || String(error), "error", error.remediation || "");
    });
  }
}

function render() {
  const root = $("#view");
  const renderer = renderers[state.page];
  if (!renderer) {
    root.innerHTML = `<div class="empty">${t("common.error")}</div>`;
    return;
  }
  root.innerHTML = renderer(state);
  document.title = `MeshAI — ${t(PAGE_TITLE_KEYS[state.page])}`;
  afterRender();
}

function afterRender() {
  clearInterval(countdownTimer);
  clearInterval(downloadTimer);
  if (state.page === "home" && state.pairCode) {
    countdownTimer = setInterval(() => {
      const node = $("#pair-expiry");
      if (!node) { clearInterval(countdownTimer); return; }
      const remaining = Math.max(0, Math.round((new Date(state.pairCode.expires_at) - Date.now()) / 1000));
      node.textContent = t("home.pairing_expires", { s: remaining });
      if (remaining <= 0) {
        clearInterval(countdownTimer);
        state.pairCode = null;
        render();
      }
    }, 1000);
  }
  if (state.page === "models" && Object.keys(state.downloads).length) {
    downloadTimer = setInterval(async () => {
      try {
        for (const modelId of Object.keys(state.downloads)) {
          const status = await api(`/api/models/${modelId}/download`);
          state.downloads[modelId] = status;
          if (["idle", "failed", "cancelled"].includes(status.state)) {
            delete state.downloads[modelId];
            if (status.state === "idle") toast(t("models.download_done", { id: modelId }));
            if (status.state === "failed") toast(status.error || t("models.download_failed"), "error", "");
            await refreshPageData("models");
          }
        }
        render();
      } catch (error) {
        clearInterval(downloadTimer);
      }
    }, 1200);
  }
  if (state.page === "chat") {
    const list = $("#chat-messages");
    if (list) list.scrollTop = list.scrollHeight;
  }
  if (state.page === "agent") {
    const list = $("#agent-scroll");
    if (list) {
      if (state.agent.follow !== false) list.scrollTop = list.scrollHeight;
      list.onscroll = () => {
        state.agent.follow = list.scrollTop + list.clientHeight >= list.scrollHeight - 48;
      };
    }
  }
}

function onClick(event) {
  const element = event.target.closest("[data-action]");
  if (!element) return;
  const name = element.dataset.action;
  const handler = actions[name];
  if (!handler) return;
  event.preventDefault();
  Promise.resolve(handler(element, state)).catch((error) => {
    toast(error.message || String(error), "error", error.remediation || "");
  });
}

function onSubmit(event) {
  const form = event.target.closest("[data-submit]");
  if (!form) return;
  event.preventDefault();
  const handler = actions[`submit:${form.dataset.submit}`];
  if (!handler) return;
  Promise.resolve(handler(form, state)).catch((error) => {
    toast(error.message || String(error), "error", error.remediation || "");
  });
}

function onKeydown(event) {
  if (event.key === "Enter" && !event.shiftKey && event.target.id === "chat-input") {
    event.preventDefault();
    const handler = actions["chat-send"];
    if (handler) handler(document.getElementById("chat-send"), state);
  }
  if (event.key === "Enter" && !event.shiftKey && event.target.id === "agent-input") {
    event.preventDefault();
    const handler = actions["agent-send"];
    if (handler) handler(document.getElementById("agent-send"), state);
  }
  if (event.key === "Escape" && state.page === "agent" && state.agent.running) {
    const handler = actions["agent-stop"];
    if (handler) handler(document.getElementById("agent-send"), state);
  }
}

async function poll() {
  if (document.hidden) return;
  await refreshAll();
  if (["home", "nodes", "jobs"].includes(state.page)) render();
  else if (state.page === "chat") {
    const info = $("#chat-jobinfo");
    if (info) info.innerHTML = chatInfoHtml();
  } else if (state.page === "network") {
    await refreshAvailability();
    render();
  }
}

function chatInfoHtml() {
  const info = state.chat.info;
  if (!info) return "";
  return `<span class="tag">job ${esc(info.job_id || "")}</span>
    <span class="tag">${esc(info.strategy || "")}</span>
    <span class="tag">${esc(t("common.nodes_count", { n: info.nodes || 0 }))}</span>
    <span class="tag">tok/s ${esc(info.tok_s ?? t("common.not_measured"))}</span>
    <span class="tag">TTFT ${esc(info.ttft_ms ?? t("common.not_measured"))} ms</span>
    <span class="tag">${esc(info.source || "")}</span>`;
}

boot().catch((error) => {
  document.getElementById("view").innerHTML =
    `<div class="empty">${esc(error.message || String(error))}</div>`;
});
