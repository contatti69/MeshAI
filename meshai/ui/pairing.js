/* MeshAI · pannello «Collega nodo».
 *
 * Due procedure distinte:
 *   1. LOCALI (stesso PC / stessa LAN): l'hub autentica il nodo da solo, senza
 *      codice. Il pannello mostra chi e' stato rilevato e permette di forzare
 *      subito il collegamento (`POST /api/nodes/auto-pair`).
 *   2. REMOTI (web/Internet/VPN): codice a 8 cifre con scadenza, impronta del
 *      control plane, invio opzionale del codice al nodo e approvazione con
 *      confronto della SAS (`GET /api/nodes` + `POST /api/nodes/{id}/approve`).
 */
import {
  $, api, closeModal, copyText, esc, modal, state, t, toast,
} from "./core.js";

const BUTTON_ID = "btn-pair";
let lastRemoteCode = "";
let remoteCodeData = null;
let pollTimer = null;
let lanCache = null;
let busy = false;

function spaced(code) {
  const value = String(code || "").replace(/\s+/g, "");
  return value.length === 8 ? `${value.slice(0, 4)} ${value.slice(4)}` : value;
}

function hostPortFromPeer(peer) {
  const network = peer.network || {};
  const host = String(peer.address || network.private_ip || "").trim();
  const ports = peer.http_ports || {};
  const port = Number(ports.node || 0) || Number(state.status?.network?.node_port || 8790);
  return { host, port };
}

async function loadNodes() {
  return api("/api/nodes");
}

async function loadAvailability() {
  try {
    return await api("/api/availability");
  } catch {
    return { mesh: { peers: [] }, nodes: [] };
  }
}

function statusLabel(node) {
  if (node.status === "online") return t("pair.already");
  if (node.status === "pending") return t("pair.pending");
  return t("common.status_offline");
}

function autoRow({ name, id, host, port, node, known }) {
  const connected = known && ["online", "pending"].includes(known.status);
  const status = connected
    ? `<span class="pill ${known.status === "online" ? "pill-ok" : "pill-warn"}">${esc(statusLabel(known))}</span>`
    : `<span class="pill pill-warn">${esc(t("pair.detected"))}</span>`;
  const action = connected
    ? ""
    : `<button class="btn btn-primary btn-sm" data-connect="${esc(host)}" data-port="${esc(port)}" data-node="${esc(id)}" type="button">${esc(t("pair.connect_auto"))}</button>`;
  return `<div class="pair-row">
    <span><b>${esc(name || id)}</b>
      <span class="muted mono">${esc(id || "")}</span>
      <span class="pair-dir">${esc(host || "")}${port ? `:${esc(port)}` : ""}</span>
    </span>
    ${status}<span class="pair-actions">${action}</span>
  </div>`;
}

async function renderAuto() {
  const box = $("#pair-auto");
  if (!box) return;
  const [nodesData, availability] = await Promise.all([loadNodes(), loadAvailability()]);
  const nodes = nodesData.nodes || [];
  const localId = String(nodesData.local_node_id || "local-hub");
  const known = new Map(nodes.map((node) => [String(node.id), node]));
  const rows = [];
  for (const node of nodes) {
    if (node.is_local || String(node.id) === localId) continue;
    rows.push(autoRow({ name: node.name, id: node.id, host: "", port: "", node, known: node }));
  }
  const peers = availability.mesh?.peers || availability.peers || [];
  for (const peer of peers) {
    if (String(peer.role || "") !== "node") continue;
    const id = String(peer.node_id || "");
    if (!id || known.has(id)) continue;
    const { host, port } = hostPortFromPeer(peer);
    rows.push(autoRow({ name: peer.name, id, host, port, node: null, known: null }));
  }
  const lanHosts = (lanCache?.hosts || []).filter(
    (host) => host.reachable && host.meshai && String(host.meshai?.role || (host.meshai?.roles || []).join("")).includes("node"),
  );
  for (const host of lanHosts) {
    const id = String(host.known_node?.id || host.meshai?.node_id || "");
    if (id && known.has(id)) continue;
    const port = Number((host.open_ports || []).find((value) => value === 8790) || 8790);
    rows.push(autoRow({
      name: host.hostname || host.known_node?.name || host.ip,
      id: id || `scan-${host.ip}`,
      host: host.ip,
      port,
      node: host.known_node || null,
      known: host.known_node || null,
    }));
  }
  box.innerHTML = rows.length
    ? rows.join("")
    : `<p class="muted">${esc(t("pair.need_scan"))}</p>`;
  box.querySelectorAll("[data-connect]").forEach((button) => {
    button.addEventListener("click", () => connectAuto(
      button.dataset.connect, Number(button.dataset.port || 0), button.dataset.node || "",
    ));
  });
}

async function connectAuto(host, port, nodeId) {
  if (!host || busy) return;
  busy = true;
  toast(t("pair.connecting"));
  try {
    const result = await api("/api/nodes/auto-pair", {
      method: "POST",
      body: { host, port: port || null, node_id: nodeId || "" },
      timeout: 20000,
    });
    if (result.ok) toast(t("pair.auto_ok"));
    else toast(`${t("pair.error")}: ${result.detail || result.status_code || "?"}`, "error");
  } catch (error) {
    toast(`${t("pair.error")}: ${error.message}`, "error", error.remediation || "");
  } finally {
    busy = false;
    await renderAll();
  }
}

async function renderPending() {
  const box = $("#pair-pending");
  if (!box) return;
  const data = await loadNodes();
  const pending = (data.nodes || []).filter((node) => node.status === "pending" && !node.is_local);
  if (!pending.length) {
    box.innerHTML = `<p class="muted">${esc(t("pair.no_pending"))}</p>`;
    return;
  }
  box.innerHTML = `<p class="muted">${esc(t("pair.sas_hint"))}</p>` + pending.map((node) => `
    <div class="pair-row">
      <span><b>${esc(node.name || node.id)}</b>
        <span class="muted mono">${esc(node.id)}</span>
        <span class="pair-dir">${esc(node.os || "")}/${esc(node.arch || "")}</span>
      </span>
      <span class="pair-sas">${esc(t("pair.sas"))} <b>${esc(node.sas || "—")}</b></span>
      <span class="pair-actions">
        <button class="btn btn-primary btn-sm" data-approve="${esc(node.id)}" type="button">${esc(t("pair.approve"))}</button>
        <button class="btn btn-ghost btn-sm" data-revoke="${esc(node.id)}" type="button">${esc(t("pair.revoke"))}</button>
      </span>
    </div>`).join("");
  box.querySelectorAll("[data-approve]").forEach((button) => {
    button.addEventListener("click", () => approveNode(button.dataset.approve));
  });
  box.querySelectorAll("[data-revoke]").forEach((button) => {
    button.addEventListener("click", () => revokeNode(button.dataset.revoke));
  });
}

async function approveNode(id) {
  try {
    await api(`/api/nodes/${encodeURIComponent(id)}/approve`, { method: "POST" });
    toast(t("pair.ok"));
    await renderAll();
  } catch (error) {
    toast(`${t("pair.error")}: ${error.message}`, "error", error.remediation || "");
  }
}

async function revokeNode(id) {
  try {
    await api(`/api/nodes/${encodeURIComponent(id)}/revoke`, { method: "POST" });
    toast(t("pair.ok"));
    await renderAll();
  } catch (error) {
    toast(`${t("pair.error")}: ${error.message}`, "error", error.remediation || "");
  }
}

async function renderCode() {
  const box = $("#pair-code-box");
  if (!box) return;
  const data = remoteCodeData;
  if (!data) {
    box.hidden = true;
    box.innerHTML = "";
    return;
  }
  const control = `${data.control_host || ""}:${data.control_port || ""}`;
  const proto = "http:" + "//";
  const command = `meshai node --hub ${proto}${data.control_host || ""}:${data.control_port || ""} --code ${data.code}` +
    (data.fingerprint ? ` --fingerprint ${data.fingerprint}` : "");
  box.hidden = false;
  box.innerHTML = `
    <div class="pair-code">${esc(spaced(data.code))}</div>
    <div class="muted">${esc(t("home.pairing_expires", { s: data.expires_in_s || 300 }))} ·
      ${esc(t("pair.fingerprint"))} <code>${esc(data.fingerprint || "")}</code> ·
      control plane <code>${esc(control)}</code></div>
    ${data.qr_svg ? `<div class="pair-qr">${data.qr_svg}</div>` : ""}
    <p class="muted">${esc(data.message || "")}</p>
    <div class="pair-inline">
      <button class="btn btn-sm" data-copy-code type="button">${esc(t("common.copy"))}</button>
      <button class="btn btn-sm" data-copy-cmd type="button">${esc(t("pair.copy_cmd"))}</button>
    </div>
    ${data.warning ? `<p class="pair-warn">${esc(data.warning)}</p>` : ""}`;
  box.querySelector("[data-copy-code]")?.addEventListener("click", () => copyText(data.code));
  box.querySelector("[data-copy-cmd]")?.addEventListener("click", () => copyText(command));
}

async function generateRemote() {
  try {
    remoteCodeData = await api("/api/pairing/code", { method: "POST" });
    lastRemoteCode = String(remoteCodeData.code || "");
    await renderCode();
    toast(t("pair.code_ready"));
  } catch (error) {
    toast(`${t("pair.error")}: ${error.message}`, "error", error.remediation || "");
  }
}

async function sendCodeToNode() {
  const input = $("#pair-node-url");
  const url = String(input?.value || "").trim();
  if (!lastRemoteCode || !url) {
    toast(t("pair.need_code_and_url"), "error");
    return;
  }
  try {
    await api("/api/pairing/send", {
      method: "POST",
      body: { code: lastRemoteCode, node_url: url, fingerprint: remoteCodeData?.fingerprint || "" },
      timeout: 20000,
    });
    toast(t("pair.sent"));
    await renderPending();
  } catch (error) {
    toast(`${t("pair.error")}: ${error.message}`, "error", error.remediation || "");
  }
}

async function scanLan() {
  const field = $("#pair-cidrs");
  const cidrs = String(field?.value || "").split(",").map((item) => item.trim()).filter(Boolean);
  toast(t("pair.scanning"));
  try {
    lanCache = await api("/api/network/scan", {
      method: "POST",
      body: { cidrs, timeout_ms: 400, resolve_names: true, max_hosts: 512 },
      timeout: 120000,
    });
    await renderAuto();
    toast(t("pair.scan_done"));
  } catch (error) {
    toast(`${t("pair.error")}: ${error.message}`, "error", error.remediation || "");
  }
}

async function renderAll() {
  await Promise.all([renderAuto(), renderPending(), renderCode()]);
}

export async function openPairing() {
  modal(t("pair.title"), `
    <p class="muted">${esc(t("pair.intro"))}</p>
    <h3>${esc(t("pair.auto_title"))}</h3>
    <p class="muted">${esc(t("pair.auto_note"))}</p>
    <div class="pair-inline">
      <input id="pair-cidrs" class="pair-input" type="text" autocomplete="off" spellcheck="false"
             placeholder="${esc(t("pair.scan_placeholder"))}" aria-label="${esc(t("pair.scan_placeholder"))}">
      <button id="pair-scan" class="btn btn-sm" type="button">${esc(t("pair.scan"))}</button>
      <button id="pair-refresh" class="btn btn-ghost btn-sm" type="button">${esc(t("common.refresh"))}</button>
    </div>
    <p class="muted">${esc(t("pair.scan_note"))}</p>
    <div id="pair-auto" class="pair-list"><p class="muted">${esc(t("common.loading"))}</p></div>

    <h3>${esc(t("pair.remote_title"))}</h3>
    <p class="muted">${esc(t("pair.remote_note"))}</p>
    <button id="pair-generate" class="btn btn-primary btn-sm" type="button">${esc(t("pair.generate"))}</button>
    <div id="pair-code-box" class="pair-box" hidden></div>
    <div class="pair-inline">
      <input id="pair-node-url" class="pair-input" type="text" autocomplete="off" spellcheck="false"
             placeholder="${esc(t("pair.node_url_placeholder"))}" aria-label="${esc(t("pair.node_url"))}">
      <button id="pair-send" class="btn btn-sm" type="button">${esc(t("pair.send"))}</button>
    </div>
    <h3>${esc(t("home.pending_nodes"))}</h3>
    <div id="pair-pending" class="pair-list"></div>
  `);
  $("#pair-generate").addEventListener("click", () => generateRemote().catch((error) => toast(error.message, "error")));
  $("#pair-send").addEventListener("click", sendCodeToNode);
  $("#pair-scan").addEventListener("click", scanLan);
  $("#pair-refresh").addEventListener("click", () => renderAll().catch((error) => toast(error.message, "error")));
  clearInterval(pollTimer);
  pollTimer = setInterval(() => {
    if ($("#modal").hidden) { clearInterval(pollTimer); return; }
    renderAll().catch(() => {});
  }, 2500);
  await renderAll();
}

function install() {
  const button = document.getElementById(BUTTON_ID);
  if (!button) return;
  button.addEventListener("click", () => {
    openPairing().catch((error) => toast(error.message, "error"));
  });
}

const css = document.createElement("style");
css.textContent = `
  .pair-box { margin: .6rem 0 1rem; padding: .8rem; border: 1px solid var(--border);
              border-radius: var(--radius); background: var(--bg-soft); }
  .pair-code { font-family: var(--mono); font-size: 1.7rem; letter-spacing: .25rem;
               font-weight: 700; color: var(--ok); }
  .pair-qr svg { width: 120px; height: 120px; display: block; margin: .5rem 0; }
  .pair-warn { color: var(--warn); font-size: .85rem; }
  .pair-dir { font-size: .72rem; color: var(--text-dim); border: 1px solid var(--border);
              border-radius: 999px; padding: .05rem .45rem; margin-left: .4rem; }
  .pair-inline { display: flex; gap: .5rem; align-items: center; flex-wrap: wrap; }
  .pair-input { flex: 1 1 240px; min-width: 170px; padding: .5rem .6rem; margin: .4rem 0 .6rem;
                border-radius: var(--radius-sm); border: 1px solid var(--border);
                background: var(--bg); color: inherit; font-size: .95rem;
                font-family: var(--mono); }
  .pair-row { display: flex; gap: .5rem; align-items: center; justify-content: space-between;
              padding: .4rem 0; border-bottom: 1px dashed var(--border); flex-wrap: wrap; }
  .pair-actions { display: flex; gap: .4rem; }
  .pair-sas b { font-family: var(--mono); color: var(--warn); letter-spacing: .15rem; }
  .pair-list { margin: .4rem 0 .8rem; }
`;
document.head.appendChild(css);

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", install, { once: true });
} else {
  install();
}
