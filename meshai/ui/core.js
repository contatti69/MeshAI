/* MeshAI - nucleo condiviso della UI: stato, i18n, API, helper, tema. */
export const state = {
  status: null,
  nodes: [],
  jobs: [],
  models: { catalog: [], installed: [] },
  settings: null,
  diag: null,
  metrics: null,
  jobDetail: null,
  selectedJobId: null,
  logs: null,
  pairCode: null,
  downloads: {},
  scan: null,
  scanning: false,
  availability: null,
  showUnreachable: false,
  chat: { messages: [], streaming: false, controller: null, info: null, model: "" },
  engine: null,
  setup: null,
  repos: null,
  remote: null,
  remoteClass: "local",
  remoteQuery: "",
  recommendations: {},
  platformClasses: [],
  agent: {
    messages: [],
    turn: null,
    running: false,
    controller: null,
    model: "",
    tools: true,
    info: null,
    toolsCatalog: [],
    simulated: false,
  },
  lang: localStorage.getItem("meshai.lang") || "it",
  theme: localStorage.getItem("meshai.theme") || "auto",
  i18n: {},
  page: "home",
  modelTab: "catalog",
  busy: false,
};

const FALLBACKS = {
  it: "it",
  en: "en",
};

export function t(key, vars = {}) {
  let value = state.i18n;
  for (const part of key.split(".")) {
    value = value && typeof value === "object" ? value[part] : undefined;
    if (value === undefined) break;
  }
  if (value === undefined) value = key;
  return String(value).replace(/\{(\w+)\}/g, (_, name) => (vars[name] ?? ""));
}

export async function loadI18n() {
  const lang = FALLBACKS[state.lang] ? state.lang : "it";
  const response = await fetch(`i18n/${lang}.json`, { cache: "no-store" });
  if (!response.ok) throw new Error(`i18n ${lang} non disponibile`);
  state.i18n = await response.json();
}

export const $ = (selector, root = document) => root.querySelector(selector);
export const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

export function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[char]));
}

export function fmtGb(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return t("common.not_measured");
  return `${Number(value).toFixed(1)} GB`;
}
export function fmtNum(value, digits = 1) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return t("common.not_measured");
  return Number(value).toFixed(digits);
}
export function fmtMs(value) {
  if (value === null || value === undefined) return t("common.not_measured");
  return `${Math.round(Number(value))} ms`;
}
export function fmtRate(value) {
  if (value === null || value === undefined) return t("common.not_measured");
  const num = Number(value);
  if (num > 1e6) return `${(num / 1e6).toFixed(1)} MB/s`;
  if (num > 1e3) return `${(num / 1e3).toFixed(1)} kB/s`;
  return `${num.toFixed(0)} B/s`;
}
export function fmtTime(iso) {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString(state.lang === "en" ? "en-GB" : "it-IT");
}
export function has(value) {
  return value !== null && value !== undefined && value !== "";
}
export function nodeName(id) {
  const node = state.nodes.find((item) => item.id === id);
  return node ? node.name || node.id : id;
}

export function statusClass(status) {
  return {
    online: "pill-ok", offline: "pill-warn", pending: "pill-warn",
    revoked: "pill-err", failed: "pill-err", running: "pill-ok",
    preparing: "pill-warn", ready: "pill-ok", planned: "pill-muted",
    stopping: "pill-warn", stopped: "pill-muted", completed: "pill-ok",
    degraded: "pill-warn",
  }[status] || "pill-muted";
}

export async function api(path, { method = "GET", body = null, timeout = 60000 } = {}) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeout);
  try {
    const response = await fetch(path, {
      method,
      headers: body === null ? {} : { "Content-Type": "application/json" },
      body: body === null ? undefined : JSON.stringify(body),
      signal: controller.signal,
    });
    const text = await response.text();
    let data = {};
    if (text) {
      try { data = JSON.parse(text); } catch { data = { raw: text }; }
    }
    if (!response.ok) {
      const error = data.error || {};
      const failure = new Error(error.message || `${path}: HTTP ${response.status}`);
      failure.code = error.code || "E_INTERNAL";
      failure.remediation = error.remediation || "";
      throw failure;
    }
    return data;
  } catch (error) {
    if (error.name === "AbortError") {
      const failure = new Error(t("common.timeout"));
      failure.code = "E_TIMEOUT";
      failure.remediation = t("common.timeout_remedy");
      throw failure;
    }
    throw error;
  } finally {
    clearTimeout(timer);
  }
}

/** Streaming SSE dell'API OpenAI-compatibile locale. */
export async function streamChat({ model, messages, params, onDelta, onMeta, signal }) {
  const response = await fetch("/v1/chat/completions", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ model, messages, stream: true, ...params }),
    signal,
  });
  if (!response.ok) {
    let data = null;
    try { data = await response.json(); } catch { /* body non JSON */ }
    const error = (data && data.error) || {};
    const failure = new Error(error.message || `HTTP ${response.status}`);
    failure.code = error.code || "E_INTERNAL";
    failure.remediation = error.remediation || "";
    throw failure;
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let index;
    while ((index = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, index);
      buffer = buffer.slice(index + 2);
      for (const line of block.split("\n")) {
        if (!line.startsWith("data:")) continue;
        const payload = line.slice(5).trim();
        if (!payload || payload === "[DONE]") continue;
        let chunk;
        try { chunk = JSON.parse(payload); } catch { continue; }
        if (chunk.error) {
          const failure = new Error(chunk.error.message || t("common.error"));
          failure.code = chunk.error.code || "E_INTERNAL";
          failure.remediation = chunk.error.remediation || "";
          throw failure;
        }
        const delta = chunk.choices?.[0]?.delta?.content;
        if (delta) onDelta(delta);
        if (chunk.meshai) onMeta(chunk.meshai);
      }
    }
  }
}

let toastTimer = null;
export function toast(message, kind = "info", remedy = "") {
  const node = $("#toast");
  if (!node) return;
  node.className = `toast ${kind === "error" ? "error" : ""}`;
  node.innerHTML = `<div>${esc(message)}</div>${remedy ? `<div class="remedy">${esc(remedy)}</div>` : ""}`;
  node.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { node.hidden = true; }, kind === "error" ? 9000 : 4000);
}

export function modal(title, bodyHtml) {
  $("#modal-title").textContent = title;
  $("#modal-body").innerHTML = bodyHtml;
  $("#modal").hidden = false;
  $("#modal-close").focus();
}
export function closeModal() { $("#modal").hidden = true; }

export function copyText(text) {
  if (navigator.clipboard) {
    navigator.clipboard.writeText(text).then(
      () => toast(t("common.copied")),
      () => toast(t("common.copy_failed"), "error"),
    );
    return;
  }
  const area = document.createElement("textarea");
  area.value = text;
  document.body.appendChild(area);
  area.select();
  document.execCommand("copy");
  area.remove();
  toast(t("common.copied"));
}

export function applyTheme() {
  const mode = state.theme === "auto"
    ? (window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark")
    : state.theme;
  document.documentElement.dataset.theme = mode;
}

export function applyStaticTranslations() {
  $$("[data-i18n]").forEach((element) => { element.textContent = t(element.dataset.i18n); });
  $$("[data-i18n-title]").forEach((element) => { element.title = t(element.dataset.i18nTitle); });
  document.title = `MeshAI — ${t("nav." + (state.page || "home"))}`;
}

export function emit(event, detail = {}) {
  document.dispatchEvent(new CustomEvent(`meshai:${event}`, { detail }));
}
export function go(page) { location.hash = `#/${page}`; }
