/* MeshAI · pannello «⬆️ Aggiorna la piattaforma».
 *
 * Cerca in rete (archivio dell'hub, beacon di disponibilita', hub configurati,
 * scansione delle sottoreti) la versione MeshAI piu' recente, la mostra con le
 * fonti consultate e la installa: download, verifica sha256, `pip install`,
 * riavvio del servizio. L'aggiornamento automatico e' una spunta (default on).
 */
import {
  $, api, closeModal, esc, modal, t, toast,
} from "./core.js";

const BUTTON_ID = "btn-platform";
let busy = false;
let last = null;
let autoTimer = null;

function statusBadge(data) {
  const best = data?.best;
  if (best && best.latest) return `⬆️ ${esc(best.latest)}`;
  return "⬆️ Piattaforma";
}

function paintBtn(badge) {
  const btn = document.getElementById(BUTTON_ID);
  if (btn) btn.textContent = badge;
}

function fmtSource(source) {
  const label = { locale: "archivio hub", beacon: "beacon LAN", configurato: "hub configurato", scansione: "scansione LAN" }[source.origin] || source.origin || "—";
  const version = source.latest || source.version || "—";
  const url = source.url || "—";
  const older = source.latest && source.version && source.latest !== source.version;
  return `<div class="pair-row">
    <span><b>${esc(label)}</b> <span class="muted mono">${esc(url)}</span></span>
    <span class="pill ${source.reachable ? "pill-ok" : "pill-muted"}">${esc(version)}${older ? ` · ${esc(source.version)}` : ""}</span>
  </div>`;
}

function panelHtml(data) {
  const auto = data.auto || {};
  const best = data.best || null;
  const state = data.state || data || {};
  const lastState = state.last || data.last || null;
  const current = data.current_version || state.current_version || "—";
  const restart = Boolean(state.restart_required || data.restart_required);
  const applied = Boolean(state.applied_after_restart || data.applied_after_restart);
  const sources = (data.sources || []).map(fmtSource).join("") || `<p class="muted">Nessuna fonte consultata.</p>`;
  const head = best
    ? `<div class="notice" id="plat-result"><strong>Versione ${esc(best.latest)} disponibile</strong>
         <p class="muted">da ${esc(best.url || best.origin || "")} · canale ${esc(best.channel || "—")}</p>
         ${best.notes ? `<p class="muted">${esc(best.notes)}</p>` : ""}
         <button class="btn btn-primary" type="button" data-plat="apply">⬆️ Aggiorna ora</button></div>`
    : `<div class="notice info" id="plat-result"><strong>Piattaforma aggiornata</strong>
         <p class="muted">Versione in esecuzione ${esc(current)}: nessuna release piu' recente in rete.</p></div>`;
  const lastLine = lastState
    ? `<p class="muted">Ultimo tentativo: ${esc(lastState.version || "—")} · ${esc(lastState.status || "—")}${lastState.source ? ` · ${esc(lastState.source)}` : ""}${applied ? " · applicato dopo il riavvio" : ""}${restart ? " · riavvio richiesto" : ""}</p>`
    : "";
  return `
  <div class="card">
    <p><span class="muted">Versione in esecuzione:</span> <b>${esc(current)}</b>
       <span class="muted">· aggiornamento automatico:</span> <b>${auto.auto_apply ? "sì" : "no"}</b>
       <span class="muted">· ogni</span> <b>${Math.round((auto.interval_s || 1800) / 60)} min</b></p>
    ${head}
    ${lastLine}
  </div>
  <div class="card" style="margin-top:.75rem">
    <h3>Fonti consultate (${(data.sources || []).length})</h3>
    ${sources}
  </div>
  <div class="card" style="margin-top:.75rem">
    <h3>Impostazioni</h3>
    <label class="field"><span><input id="plat-auto" type="checkbox" ${auto.auto_apply ? "checked" : ""}> Aggiornamento automatico (download + installazione)</span></label>
    <label class="field"><span>Ogni</span>
      <select id="plat-interval">
        ${[600, 1800, 3600, 7200].map((s) => `<option value="${s}" ${Number(auto.interval_s) === s ? "selected" : ""}>${s / 60} min</option>`).join("")}
      </select></label>
    <label class="field"><span>Hub MeshAI da interrogare (uno per riga, IP:porta)</span>
      <textarea id="plat-hubs" rows="3">${esc((auto.hubs || []).join("\n"))}</textarea></label>
    <label class="field"><span>Sottoreti da scansionare (CIDR, una per riga)</span>
      <textarea id="plat-subnets" rows="2">${esc((auto.subnets || []).join("\n"))}</textarea></label>
    <div class="actions"><button class="btn btn-primary" type="button" data-plat="save">Salva impostazioni</button>
      <button class="btn" type="button" data-plat="check">🔍 Controlla ora</button>
      ${restart ? `<button class="btn btn-warn" type="button" data-plat="restart">↻ Riavvia ora</button>` : ""}</div>
    <p class="muted">L'aggiornamento usa solo la rete locale MeshAI; ogni artefatto è verificato con sha256 e mai applicato se non coincide.</p>
  </div>`;
}

async function renderPanel() {
  const body = $("#modal-body");
  if (!body) return;
  busy = true;
  body.innerHTML = `<p class="loading">${t("common.loading")}</p>`;
  try {
    const [status, checked] = await Promise.all([
      api("/api/platform/update"),
      api("/api/platform/check", { method: "POST", timeout: 45000 }).catch((error) => ({ error })),
    ]);
    last = { ...status, ...(checked.error ? {} : checked) };
    if (checked.error) toast(checked.error.message, "warn");
    body.innerHTML = panelHtml(last);
    paintBtn(statusBadge(last));
  } catch (error) {
    body.innerHTML = `<div class="notice danger">${esc(error.message)}</div>`;
  } finally {
    busy = false;
  }
}

function setBusy(text) {
  const body = $("#modal-body");
  if (body) body.innerHTML = `<p class="loading">${esc(text)}</p>`;
}

async function onAction(action) {
  if (busy) return;
  if (action === "check") {
    await renderPanel();
    return;
  }
  if (action === "save") {
    const hubs = ($("#plat-hubs")?.value || "").split(/\s+/).map((v) => v.trim()).filter(Boolean);
    const subnets = ($("#plat-subnets")?.value || "").split(/\s+/).map((v) => v.trim()).filter(Boolean);
    busy = true;
    try {
      await api("/api/platform/config", {
        method: "POST",
        body: {
          auto_apply: Boolean($("#plat-auto")?.checked),
          interval_s: Number($("#plat-interval")?.value || 1800),
          hubs,
          subnets,
        },
      });
      toast("Impostazioni salvate", "ok");
    } catch (error) {
      toast(error.message, "error");
    } finally {
      busy = false;
    }
    await renderPanel();
    return;
  }
  if (action === "apply") {
    setBusy("Download e installazione in corso…");
    busy = true;
    try {
      const result = await api("/api/platform/apply", { method: "POST", timeout: 300000 });
      if (result.ok) {
        setBusy("Installata: riavvio del servizio…");
        toast(`Aggiornato a ${result.state?.version || ""}: riavvio in corso`, "ok");
        setTimeout(() => location.reload(), 8000);
      } else {
        toast("Installazione non riuscita", "error", result.state?.detail || "");
        busy = false;
        await renderPanel();
      }
    } catch (error) {
      toast(error.message, "error", error.remediation || "");
      busy = false;
      await renderPanel();
    }
    return;
  }
  if (action === "restart") {
    busy = true;
    try {
      await api("/api/platform/restart", { method: "POST" });
      setBusy("Riavvio del servizio…");
      setTimeout(() => location.reload(), 6000);
    } catch (error) {
      toast(error.message, "error", error.remediation || "");
      busy = false;
    }
  }
}

function bindPanel() {
  const body = $("#modal-body");
  if (!body) return;
  body.addEventListener("click", (event) => {
    const button = event.target.closest("[data-plat]");
    if (button) onAction(button.dataset.plat);
  });
}

function openPanel() {
  modal("Aggiorna la piattaforma", `<p class="loading">${t("common.loading")}</p>`);
  bindPanel();
  renderPanel();
}

function install() {
  const right = document.querySelector(".topbar-right");
  if (!right || document.getElementById(BUTTON_ID)) return;
  const button = document.createElement("button");
  button.id = BUTTON_ID;
  button.type = "button";
  button.className = "btn";
  button.title = "Aggiorna MeshAI all'ultima versione disponibile in rete";
  button.textContent = "⬆️ Piattaforma";
  button.style.whiteSpace = "nowrap";
  right.insertBefore(button, right.firstChild);
  button.addEventListener("click", openPanel);
  // aggiorna la pillola senza bloccare la UI (una volta al minuto)
  const poll = async () => {
    try {
      const status = await api("/api/platform/update");
      const badge = status.last && status.last.version && status.restart_required
        ? `⬆️ ${status.last.version}`
        : "⬆️ Piattaforma";
      paintBtn(badge);
    } catch {
      paintBtn("⬆️ Piattaforma");
    }
  };
  poll();
  autoTimer = setInterval(poll, 60000);
  window.addEventListener("beforeunload", () => autoTimer && clearInterval(autoTimer));
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", install);
} else {
  install();
}
