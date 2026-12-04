/* MeshAI - viste delle pagine e azioni della UI. */
import {
  $, api, copyText, emit, esc, fmtGb, fmtMs, fmtNum, fmtRate, fmtTime, go, has,
  modal, nodeName, statusClass, streamChat, t, toast,
} from "./core.js";

/* ---------------------------------------------------------------- helpers -- */
function pill(status) {
  return `<span class="pill ${statusClass(status)}">${esc(t(`common.status_${status}`))}</span>`;
}
function offlineCard() {
  return `<div class="card"><h2>${t("common.offline_hub")}</h2>
    <p class="muted">${t("common.offline_hub_text")}</p>
    <pre>meshai start</pre></div>`;
}
function kv(rows) {
  return `<dl class="kv">${rows.filter(Boolean).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${v}</dd>`).join("")}</dl>`;
}
function nodeLabel(node) {
  return `${esc(node.name || node.id)} ${node.is_local ? `<span class="tag">${t("nodes.local")}</span>` : ""}`;
}
function gpuText(node) {
  const gpus = node.gpus || [];
  if (!gpus.length) return `<span class="muted">CPU</span>`;
  return gpus.map((gpu) => `${esc(gpu.name || gpu.vendor)} · ${fmtGb(gpu.vram_free_gb)} / ${fmtGb(gpu.vram_total_gb)}`).join("<br>");
}

/* ------------------------------------------------------------------- home -- */
export function renderHome(state) {
  const status = state.status;
  if (!status) return offlineCard();
  const pending = state.nodes.filter((node) => node.status === "pending");
  const online = state.nodes.filter((node) => node.status === "online");
  const modelCount = status.models?.installed ?? 0;
  const lastJob = (state.jobs || [])[0];
  const code = state.pairCode;
  const lanWarn = status.warnings?.find((item) => item.includes("control plane"));
  const qrHtml = code && code.qr_svg ? `<div class="qr" id="qr-box">${code.qr_svg}</div>` : "";
  const steps = [
    {
      done: online.length > 1 || (online.length === 1 && pending.length === 0 && code === null && state.nodes.length > 1),
      title: t("home.step1_title"),
      desc: t("home.step1_desc"),
      actions: `${code
        ? `<div class="code-box"><span class="pair-code">${esc(code.code)}</span>
             <button class="btn btn-sm" data-action="copy-code">${t("common.copy")}</button>
             <button class="btn btn-sm" data-action="gen-code">${t("home.new_code")}</button></div>
           <div class="muted" id="pair-expiry" data-expires="${esc(code.expires_at)}">${t("home.pairing_expires", { s: code.expires_in_s })}</div>${qrHtml}
           <p class="muted">${t("home.pairing_hint")}</p>`
        : `<button class="btn btn-primary" data-action="gen-code">${t("home.enable_pairing")}</button>`}
         ${pending.length ? `<div class="card-soft" style="margin-top:.6rem"><strong>${t("home.pending_nodes")}</strong>
            ${pending.map((node) => `<div class="inline" style="justify-content:space-between;margin-top:.4rem"><span>${nodeLabel(node)} · ${esc(node.os)}</span>
              <span class="actions"><button class="btn btn-sm btn-primary" data-action="approve-node" data-id="${esc(node.id)}">${t("nodes.approve")}</button>
              <button class="btn btn-sm btn-danger" data-action="revoke-node" data-id="${esc(node.id)}">${t("nodes.revoke")}</button></span></div>`).join("")}
            <p class="muted">${t("home.approve_hint")}</p></div>` : ""}`,
    },
    {
      done: modelCount > 0,
      title: t("home.step2_title"),
      desc: modelCount > 0 ? t("home.model_ready", { n: modelCount }) : t("home.step2_desc"),
      actions: `<a class="btn" href="#/models">${t("home.open_models")}</a>`,
    },
    {
      done: false,
      title: t("home.step3_title"),
      desc: t("home.step3_desc"),
      actions: `<a class="btn ${modelCount > 0 ? "btn-primary" : ""}" href="#/chat">${t("home.open_chat")}</a>`,
    },
    {
      done: false,
      title: t("home.step4_title"),
      desc: t("home.step4_desc"),
      actions: `<a class="btn" href="#/diag">${t("home.run_diag")}</a>`,
    },
  ];
  return `
  <div class="hero">
    <h2>${t("home.title")}</h2>
    <p class="muted">${t("home.subtitle")}</p>
  </div>
  ${lanWarn ? `<div class="notice info">${t("home.lan_bind_note", { host: esc(status.binds.control) })}</div>` : ""}
  ${status.engine.id === "mock" ? `<div class="notice">${t("common.demo_warning")}</div>` : ""}
  <div class="steps">${steps.map((step, index) => `
    <div class="step ${step.done ? "done" : ""}">
      <div class="step-num">${step.done ? "✓" : index + 1}</div>
      <div><h3>${step.title}</h3><p>${step.desc}</p>${step.actions}</div>
      <div class="step-actions"></div>
    </div>`).join("")}</div>

  <div class="section-title"><h2>${t("home.last_job")}</h2><a class="btn btn-sm" href="#/jobs">${t("nav.jobs")}</a></div>
  ${lastJob ? `<div class="card">${jobSummary(lastJob)}
      <div class="inline" style="margin-top:.6rem"><a class="btn btn-sm" href="#/jobs">${t("jobs.details")}</a>
      <button class="btn btn-sm" data-action="job-select" data-id="${esc(lastJob.id)}">${t("jobs.details")}</button></div>` : `<div class="empty">${t("home.no_job")}</div>`}`;
}

function jobSummary(job) {
  return `<div class="inline"><strong>${esc(job.model_id)}</strong>${pill(job.status)}
    <span class="tag">${esc(job.strategy)}</span>${job.degraded ? `<span class="tag">${t("jobs.degraded")}</span>` : ""}
    <span class="muted">${fmtTime(job.created_at)}</span></div>`;
}

/* ------------------------------------------------------------------ nodes -- */
export function renderNodes(state) {
  if (!state.status) return offlineCard();
  const nodes = state.nodes;
  if (!nodes.length) {
    return `<div class="card"><h2>${t("nodes.title")}</h2>
      <div class="empty">${t("nodes.empty")}<p class="muted">${t("nodes.empty_hint")}</p>
      <a class="btn btn-primary" href="#/home">${t("home.enable_pairing")}</a></div></div>`;
  }
  const rows = nodes.map((node) => `
    <tr>
      <td><strong>${esc(node.name || node.id)}</strong>${node.is_local ? ` <span class="tag">${t("nodes.local")}</span>` : ""}<div class="muted mono">${esc(node.id)}</div></td>
      <td>${pill(node.status)}<div class="muted">${esc(node.os)}/${esc(node.arch)}</div></td>
      <td>${gpuText(node)}</td>
      <td>${node.cpu ? `${esc(node.cpu.model || "")}<div class="muted">${node.cpu.cores || "?"} core · ${t("nodes.ram")} ${fmtGb(node.ram_free_gb ?? node.cpu.ram_free_gb)}</div>` : "—"}</td>
      <td>${node.rtt_ms !== null && node.rtt_ms !== undefined ? `${fmtNum(node.rtt_ms)} ms` : `<span class="muted">${t("nodes.not_measured")}</span>`}</td>
      <td>${node.engine ? `${esc(node.engine.id)}<div class="muted mono">${esc(node.engine.build_id || "—")}</div>` : "—"}</td>
      <td><div class="actions">
        ${node.status === "pending" ? `<button class="btn btn-sm btn-primary" data-action="approve-node" data-id="${esc(node.id)}">${t("nodes.approve")}</button>` : ""}
        ${node.status !== "revoked" && !node.is_local ? `<button class="btn btn-sm" data-action="rename-node" data-id="${esc(node.id)}">${t("nodes.rename")}</button>` : ""}
        ${node.status !== "revoked" && !node.is_local ? `<button class="btn btn-sm" data-action="sovereignty-node" data-id="${esc(node.id)}">${node.sovereignty === "open" ? t("nodes.close") : t("nodes.reopen")}</button>` : ""}
        ${node.status !== "revoked" && !node.is_local ? `<button class="btn btn-sm btn-danger" data-action="revoke-node" data-id="${esc(node.id)}">${t("nodes.revoke")}</button>` : ""}
      </div></td>
    </tr>`).join("");
  return `
  <div class="section-title"><h2>${t("nodes.title")}</h2>
    <div class="actions"><button class="btn" data-action="probe-nodes">${t("nodes.probe")}</button>
    <a class="btn" href="#/home">${t("home.enable_pairing")}</a></div></div>
  <div class="card table-wrap"><table>
    <thead><tr><th>${t("nodes.name")}</th><th>${t("common.status")}</th><th>${t("nodes.gpu_vram")}</th>
    <th>${t("nodes.cpu_ram")}</th><th>RTT</th><th>${t("nodes.engine")}</th><th>${t("common.actions")}</th></tr></thead>
    <tbody>${rows}</tbody></table></div>
  <p class="muted">${t("nodes.footer_note")}</p>`;
}

/* ----------------------------------------------------------------- models -- */
export function renderModels(state) {
  if (!state.status) return offlineCard();
  const models = state.models || { catalog: [], installed: [] };
  const tab = state.modelTab || "catalog";
  const catalogRows = models.catalog.map((entry) => {
    const installed = models.installed.some((item) => item.id === entry.id);
    const license = entry.license_accepted || installed;
    return `<tr>
      <td><strong>${esc(entry.name)}</strong><div class="muted mono">${esc(entry.id)}</div></td>
      <td>${esc(entry.quant || "—")}</td>
      <td>${fmtGb(entry.bytes ? entry.bytes / 1e9 : null)}</td>
      <td>${esc(entry.license || "—")}<div class="muted">${entry.min_vram_gb ? `min ${fmtGb(entry.min_vram_gb)} VRAM` : ""}</div></td>
      <td>${installed ? `<span class="pill pill-ok">${t("models.installed_mark")}</span>` : license ? `<span class="pill pill-ok">${t("models.license_accepted")}</span>` : `<span class="pill pill-warn">${t("models.license_required")}</span>`}</td>
      <td><div class="actions">
        ${!license ? `<button class="btn btn-sm" data-action="accept-license" data-id="${esc(entry.id)}">${t("models.accept_license")}</button>` : ""}
        ${!installed && license ? `<button class="btn btn-sm btn-primary" data-action="download-model" data-id="${esc(entry.id)}">${t("models.download")}</button>` : ""}
        ${installed ? `<button class="btn btn-sm" data-action="verify-model" data-id="${esc(entry.id)}">${t("models.verify")}</button>` : ""}
        <button class="btn btn-sm" data-action="fit-model" data-id="${esc(entry.id)}">${t("models.fit")}</button>
      </div>
      <div id="dl-${esc(entry.id)}">${downloadHtml(state, entry.id)}</div></td></tr>`;
  }).join("");
  const installedRows = models.installed.map((item) => `
    <tr><td><strong>${esc(item.name)}</strong><div class="muted mono">${esc(item.id)}</div></td>
      <td>${esc(item.quant || "—")}</td><td>${fmtGb(item.size_gb)}</td>
      <td>${esc(item.license || "—")}</td><td>${item.file_ok ? `<span class="pill pill-ok">${t("models.file_ok")}</span>` : `<span class="pill pill-err">${t("models.file_missing")}</span>`}</td>
      <td><div class="actions">
        <button class="btn btn-sm" data-action="verify-model" data-id="${esc(item.id)}">${t("models.verify")}</button>
        <a class="btn btn-sm" href="#/chat">${t("nav.chat")}</a>
      </div><div id="verify-${esc(item.id)}">${verifyHtml(state, item.id)}</div>
      ${state.fit && state.fit[item.id] ? fitTable(state.fit[item.id].fit) : ""}</td></tr>`).join("");
  return `
  <div class="section-title"><h2>${t("models.title")}</h2>
    <div class="actions"><button class="btn" data-action="refresh-models">${t("common.refresh")}</button>
    <button class="btn" data-action="import-model">${t("models.import")}</button></div></div>
  <div class="card card-soft" style="margin-bottom:1rem">
    <div class="inline"><label class="field" style="flex:2;margin:0"><span>${t("models.import_path")}</span>
      <input id="import-path" type="text" placeholder="/percorso/del/modello.gguf" /></label>
      <label class="field" style="flex:1;margin:0"><span>${t("models.license")}</span>
      <input id="import-license" type="text" value="${esc(t("models.license_unknown"))}" /></label>
      <span class="muted">${t("models.import_desc")}</span></div>
  </div>
  <div class="tabs"><button class="${tab === "catalog" ? "active" : ""}" data-action="model-tab" data-tab="catalog">${t("models.catalog")}</button>
    <button class="${tab === "installed" ? "active" : ""}" data-action="model-tab" data-tab="installed">${t("models.installed")} (${models.installed.length})</button></div>
  ${tab === "catalog"
    ? (models.catalog.length ? `<div class="card table-wrap"><table><thead><tr><th>${t("models.name")}</th><th>${t("models.quant")}</th><th>${t("models.size")}</th><th>${t("models.license")}</th><th>${t("common.status")}</th><th>${t("common.actions")}</th></tr></thead><tbody>${catalogRows}</tbody></table></div>`
      : `<div class="empty">${t("models.empty_catalog")}</div>`)
    : (models.installed.length ? `<div class="card table-wrap"><table><thead><tr><th>${t("models.name")}</th><th>${t("models.quant")}</th><th>${t("models.size")}</th><th>${t("models.license")}</th><th>${t("models.file")}</th><th>${t("common.actions")}</th></tr></thead><tbody>${installedRows}</tbody></table></div>`
      : `<div class="empty">${t("models.empty")}<p class="muted">${t("models.empty_hint")}</p></div>`)}
  ${state.status.engine.id === "mock" ? `<div class="notice" style="margin-top:1rem">${t("models.demo_note")}</div>` : ""}`;
}

function downloadHtml(state, modelId) {
  const status = state.downloads[modelId];
  if (!status) return "";
  const fraction = status.fraction ?? 0;
  return `<div class="progress" style="margin-top:.4rem"><span style="width:${Math.round(fraction * 100)}%"></span></div>
    <div class="muted">${Math.round(fraction * 100)}% · ${fmtRate(status.speed_bps)} · ${t("models.eta")} ${status.eta_s !== null && status.eta_s !== undefined ? `${Math.round(status.eta_s)}s` : "—"}
    <button class="btn btn-sm" data-action="cancel-download" data-id="${esc(modelId)}">${t("common.cancel")}</button></div>`;
}
function verifyHtml(state, modelId) {
  const result = state.verify && state.verify[modelId];
  if (!result) return "";
  return result.ok
    ? `<span class="pill pill-ok">sha256 ${t("models.verified")}</span>`
    : `<span class="pill pill-err">${esc(result.reason || "sha256")}</span>`;
}
function fitTable(fit) {
  if (!Array.isArray(fit) || !fit.length) return "";
  return `<div class="table-wrap" style="margin-top:.4rem"><table><thead><tr><th>${t("jobs.node")}</th><th>${t("models.fit_verdict")}</th><th>${t("models.fit_need")}</th><th>${t("models.fit_capacity")}</th></tr></thead><tbody>
    ${fit.map((item) => `<tr><td>${esc(item.node_name || item.node_id)}</td>
      <td>${item.verdict === "fits" ? `<span class="pill pill-ok">${t("models.fits")}</span>` : item.verdict === "does_not_fit" ? `<span class="pill pill-err">${t("models.does_not_fit")}</span>` : `<span class="pill pill-warn">${t("models.unknown_fit")}</span>`}
      <div class="muted">${esc(item.reason || "")}</div></td>
      <td>${fmtGb(item.need_gb)}</td><td>${fmtGb(item.capacity_gb)}</td></tr>`).join("")}
    </tbody></table></div>`;
}

/* ------------------------------------------------------------------- chat -- */
export function renderChat(state) {
  if (!state.status) return offlineCard();
  const models = state.models?.installed?.length ? state.models.installed : state.models?.catalog || [];
  const options = models.map((item) => `<option value="${esc(item.id)}" ${state.chat.model === item.id ? "selected" : ""}>${esc(item.name || item.id)}</option>`).join("");
  const messages = state.chat.messages.map((message, index) => `
    <div class="msg ${esc(message.role)}" ${index === state.chat.messages.length - 1 ? "data-msg-last" : ""}>
      <span class="msg-text">${esc(message.content)}</span>
      ${message.meta ? `<div class="msg-meta">${esc(message.meta)}</div>` : ""}
    </div>`).join("");
  return `
  <div class="section-title"><h2>${t("chat.title")}</h2>
    <div class="inline"><span id="chat-jobinfo" class="inline">${chatJobInfo(state)}</span>
      <button class="btn btn-sm" data-action="chat-clear">${t("chat.clear")}</button></div></div>
  ${state.status.engine.id === "mock" ? `<div class="notice">${t("chat.simulated_notice")}</div>` : ""}
  <div class="grid" style="grid-template-columns:1fr 300px;align-items:start">
    <div class="card">
      <div id="chat-messages" class="msg-list">${messages || `<div class="empty">${t("chat.empty")}</div>`}</div>
      <div class="inline" style="margin-top:.75rem">
        <textarea id="chat-input" placeholder="${t("chat.placeholder")}" aria-label="${t("chat.placeholder")}" style="flex:1;min-height:3rem"></textarea>
        <div style="display:flex;flex-direction:column;gap:.35rem">
          <button class="btn btn-primary" id="chat-send" data-action="chat-send" ${state.chat.streaming ? "disabled" : ""}>${t("chat.send")}</button>
          ${state.chat.streaming ? `<button class="btn btn-danger" data-action="chat-stop">${t("chat.stop")}</button>` : ""}
        </div>
      </div>
      <p class="muted">${t("chat.hint")}</p>
    </div>
    <div class="card">
      <h3>${t("chat.params")}</h3>
      <label class="field"><span>${t("chat.model")}</span>
        <select id="chat-model"><option value="">${t("chat.auto_model")}</option>${options}</select></label>
      <label class="field"><span>${t("chat.system_prompt")}</span>
        <textarea id="chat-system" rows="3" placeholder="${t("chat.system_placeholder")}"></textarea></label>
      <label class="field"><span>${t("chat.temperature")}</span>
        <input id="chat-temperature" type="number" min="0" max="2" step="0.1" value="0.7"></label>
      <label class="field"><span>${t("chat.max_tokens")}</span>
        <input id="chat-max-tokens" type="number" min="1" max="4096" value="256"></label>
      <label class="field"><span>${t("chat.ctx")}</span>
        <input id="chat-ctx" type="number" min="256" max="131072" step="256" value="${state.status?.ctx_default || 8192}"></label>
    </div>
  </div>`;
}
function chatJobInfo(state) {
  const info = state.chat.info;
  if (!info) return "";
  return `<span class="tag">job ${esc(info.job_id || "")}</span>
    <span class="tag">${esc(info.strategy || "")}</span>
    <span class="tag">${esc(t("common.nodes_count", { n: info.nodes || 0 }))}</span>
    <span class="tag">tok/s ${esc(info.tok_s ?? t("common.not_measured"))}</span>
    <span class="tag">TTFT ${esc(info.ttft_ms ?? t("common.not_measured"))} ms</span>
    <span class="tag">${esc(info.source || "")}</span>`;
}

/* ------------------------------------------------------------------- jobs -- */
export function renderJobs(state) {
  if (!state.status) return offlineCard();
  const jobs = state.jobs || [];
  const list = jobs.length ? `<div class="card table-wrap"><table><thead><tr><th>${t("jobs.id")}</th><th>${t("jobs.model")}</th><th>${t("jobs.strategy")}</th><th>${t("common.status")}</th><th>${t("jobs.created")}</th><th></th></tr></thead><tbody>
    ${jobs.map((job) => `<tr><td class="mono">${esc(job.id)}</td><td>${esc(job.model_id)}</td><td>${esc(job.strategy)}</td>
      <td>${pill(job.status)}${job.degraded ? `<div class="muted">${t("jobs.degraded")}</div>` : ""}</td>
      <td>${fmtTime(job.created_at)}</td>
      <td><div class="actions"><button class="btn btn-sm" data-action="job-select" data-id="${esc(job.id)}">${t("jobs.details")}</button>
      ${["running", "ready", "preparing"].includes(job.status) ? `<button class="btn btn-sm btn-danger" data-action="job-stop" data-id="${esc(job.id)}">${t("jobs.stop")}</button>` : ""}</div></td></tr>`).join("")}
    </tbody></table></div>` : `<div class="empty">${t("jobs.empty")}</div>`;
  return `<div class="section-title"><h2>${t("jobs.title")}</h2><div class="actions">
      <button class="btn" data-action="jobs-refresh">${t("common.refresh")}</button></div></div>${list}
    ${state.jobDetail ? jobDetail(state.jobDetail) : ""}`;
}

function jobDetail(detail) {
  const job = detail.job || {};
  const metrics = detail.metrics || {};
  const events = detail.events || [];
  const stages = (job.stages || []).map((stage) => `<tr>
    <td>${stage.stage}</td><td>${esc(stage.node_name || stage.node_id)}</td><td>${esc(stage.device)}</td>
    <td>${stage.layers_from}-${stage.layers_to - 1}</td><td>${stage.port ?? "—"}</td>
    <td>${fmtGb(stage.expected_vram_gb)}</td><td>${stage.ready_ms ?? "—"} ms</td><td>${esc(stage.status)}</td></tr>`).join("");
  const plan = job.plan || {};
  return `<div class="section-title"><h2>${t("jobs.detail_title")} <span class="mono">${esc(job.id)}</span></h2>
    <div class="actions">
      ${["running", "ready", "preparing"].includes(job.status) ? `<button class="btn btn-danger" data-action="job-stop" data-id="${esc(job.id)}">${t("jobs.stop")}</button>
        <button class="btn btn-danger" data-action="job-kill" data-id="${esc(job.id)}">${t("jobs.kill")}</button>` : ""}
      <button class="btn" data-action="job-bench" data-id="${esc(job.id)}" data-model="${esc(job.model_id)}">${t("jobs.bench")}</button>
      <a class="btn btn-sm" href="/api/jobs/${esc(job.id)}/report?format=md" target="_blank" rel="noopener">${t("jobs.report_md")}</a>
      <a class="btn btn-sm" href="/api/jobs/${esc(job.id)}/report?format=json" target="_blank" rel="noopener">JSON</a>
      <a class="btn btn-sm" href="/api/jobs/${esc(job.id)}/report?format=csv" target="_blank" rel="noopener">CSV</a>
    </div></div>
  <div class="card">
    ${job.degraded ? `<div class="notice">${t("jobs.degraded_reason", { reason: esc(job.degradation_reason || "") })}</div>` : ""}
    ${job.error_code ? `<div class="notice danger"><strong>${esc(job.error_code)}</strong> ${esc(job.error_msg || "")}</div>` : ""}
    ${kv([
      [t("jobs.model"), esc(job.model_id)], [t("jobs.strategy"), esc(job.strategy)],
      [t("common.status"), pill(job.status)], ["ctx", String(job.ctx)],
      [t("jobs.privacy"), esc(job.privacy)], [t("jobs.created"), fmtTime(job.created_at)],
      [t("jobs.started"), fmtTime(job.started_at)], [t("jobs.ended"), fmtTime(job.ended_at)],
    ])}
    <h3 style="margin-top:1rem">${t("jobs.stages")}</h3>
    <div class="table-wrap"><table><thead><tr><th>#</th><th>${t("jobs.node")}</th><th>${t("jobs.device")}</th>
      <th>${t("jobs.layers")}</th><th>${t("jobs.port")}</th><th>${t("jobs.vram_est")}</th><th>${t("jobs.ready")}</th><th>${t("common.status")}</th></tr></thead><tbody>${stages || `<tr><td colspan="8">—</td></tr>`}</tbody></table></div>
    <h3 style="margin-top:1rem">${t("jobs.metrics")}</h3>
    ${kv([
      ["tok/s", esc(metrics.tok_s ?? t("common.not_measured"))],
      ["TTFT", fmtMs(metrics.ttft_ms)], ["TPOT", fmtMs(metrics.tpot_ms)],
      [t("jobs.load_ms"), fmtMs(metrics.load_ms)],
      [t("jobs.source"), esc(JSON.stringify(metrics.sources || {}))],
    ])}
    ${(metrics.notes || []).map((note) => `<div class="muted">${esc(note)}</div>`).join("")}
    ${plan.explanation?.length ? `<h3 style="margin-top:1rem">${t("jobs.why")}</h3><ul>${plan.explanation.map((item) => `<li>${esc(item)}</li>`).join("")}</ul>` : ""}
    ${plan.warnings?.length ? `<div class="notice" style="margin-top:.5rem">${plan.warnings.map((item) => `<div>${esc(item)}</div>`).join("")}</div>` : ""}
    <h3 style="margin-top:1rem">${t("jobs.events")}</h3>
    <div class="events">${events.slice(-12).map((event) => `<div class="muted mono">${esc(event.at)} · ${esc(event.kind)}</div>`).join("") || "—"}</div>
  </div>`;
}

/* ---------------------------------------------------------------- metrics -- */
export function renderMetrics(state) {
  if (!state.status) return offlineCard();
  const metrics = state.metrics || { aggregates: { jobs: [] }, bench: [] };
  const bench = metrics.bench || [];
  const rows = bench.map((item) => `<tr><td>${esc(item.model_id)}</td><td>${esc(item.strategy)}</td>
    <td>${item.tok_s ?? t("common.not_measured")}</td><td>${item.ttft_ms ?? t("common.not_measured")}</td>
    <td>${item.speedup ?? t("common.not_measured")}</td><td>${fmtTime(item.at)}</td></tr>`).join("");
  const maxTok = Math.max(1, ...bench.map((item) => item.tok_s || 0));
  const bars = bench.slice(0, 12).reverse().map((item, index) => {
    const height = Math.round(((item.tok_s || 0) / maxTok) * 120);
    return `<rect x="${index * 34 + 10}" y="${140 - height}" width="22" height="${height}" rx="4" fill="var(--accent)" />
      <text x="${index * 34 + 21}" y="156" font-size="10" text-anchor="middle" fill="var(--text-dim)">${(item.tok_s || 0).toFixed(0)}</text>`;
  }).join("");
  return `<div class="section-title"><h2>${t("metrics.title")}</h2>
    <div class="actions">
      <select id="bench-model" style="width:auto">${(state.models?.installed || []).map((item) => `<option value="${esc(item.id)}">${esc(item.name || item.id)}</option>`).join("") || `<option value="">${t("metrics.no_model")}</option>`}</select>
      <button class="btn" data-action="run-bench">${t("metrics.run_bench")}</button>
      <button class="btn" data-action="metrics-refresh">${t("common.refresh")}</button></div></div>
  ${bench.length ? `<div class="card"><h3>${t("metrics.chart_title")}</h3>
    <svg class="chart" viewBox="0 0 440 165" role="img" aria-label="${t("metrics.chart_title")}">${bars}</svg></div>` : `<div class="empty">${t("metrics.empty")}</div>`}
  <div class="card table-wrap" style="margin-top:1rem"><h3>${t("metrics.bench_history")}</h3>
    <table><thead><tr><th>${t("jobs.model")}</th><th>${t("jobs.strategy")}</th><th>tok/s</th><th>TTFT</th><th>speedup</th><th>${t("jobs.created")}</th></tr></thead>
    <tbody>${rows || `<tr><td colspan="6" class="muted">${t("metrics.empty")}</td></tr>`}</tbody></table></div>
  <div class="notice info" style="margin-top:1rem">${t("metrics.speedup_note")}</div>`;
}

/* --------------------------------------------------------------- settings -- */
export function renderSettings(state) {
  if (!state.settings) return `<div class="loading">${t("common.loading")}</div>`;
  const config = state.settings.config;
  const effective = state.settings.effective;
  const beta = state.settings.binds || {};
  return `<div class="section-title"><h2>${t("settings.title")}</h2></div>
  <form data-submit="settings" class="grid-2">
    <div class="card"><h3>${t("settings.appearance")}</h3>
      <label class="field"><span>${t("settings.language")}</span>
        <select id="set-language"><option value="it" ${config.app.language === "it" ? "selected" : ""}>Italiano</option>
        <option value="en" ${config.app.language === "en" ? "selected" : ""}>English</option></select></label>
      <label class="field"><span>${t("settings.theme")}</span>
        <select id="set-theme"><option value="auto" ${config.app.theme === "auto" ? "selected" : ""}>${t("settings.theme_auto")}</option>
        <option value="light" ${config.app.theme === "light" ? "selected" : ""}>${t("settings.theme_light")}</option>
        <option value="dark" ${config.app.theme === "dark" ? "selected" : ""}>${t("settings.theme_dark")}</option></select></label>
      <label class="field"><span>${t("settings.gui_port")}</span><input id="set-gui-port" type="number" min="1" max="65535" value="${config.network.gui_port}"></label>
    </div>
    <div class="card"><h3>${t("settings.network")}</h3>
      <label class="field"><span>control_host</span><input id="set-control-host" type="text" value="${esc(config.network.control_host)}"></label>
      <label class="field"><span>${t("settings.control_port")}</span><input id="set-control-port" type="number" value="${config.network.control_port}"></label>
      <label class="field"><span>${t("settings.node_port")}</span><input id="set-node-port" type="number" value="${config.network.node_port}"></label>
      <label class="field"><span>${t("settings.rpc_transport")}</span>
        <select id="set-rpc-transport"><option value="clear" ${config.network.rpc_transport === "clear" ? "selected" : ""}>${t("settings.clear")}</option>
        <option value="tunnel" ${config.network.rpc_transport === "tunnel" ? "selected" : ""}>${t("settings.tunnel")}</option></select></label>
      <div class="notice info">${t("settings.bind_note")}</div>
    </div>
    <div class="card"><h3>${t("settings.engine")}</h3>
      <label class="field"><span>${t("settings.margin")}</span><input id="set-margin" type="number" min="0" max="0.6" step="0.05" value="${config.engine.margin_vram}"></label>
      <label class="field"><span>${t("settings.ctx")}</span><input id="set-ctx" type="number" min="256" step="256" value="${config.engine.ctx_default}"></label>
      <label class="field"><span>${t("settings.heartbeat")}</span><input id="set-heartbeat" type="number" min="1" max="60" value="${config.network.heartbeat_interval_s}"></label>
      <label class="field"><span>${t("settings.node_timeout")}</span><input id="set-node-timeout" type="number" min="5" max="300" value="${config.network.node_timeout_s}"></label>
    </div>
    <div class="card"><h3>${t("settings.storage")}</h3>
      <label class="field"><span>${t("settings.models_dir")}</span><input id="set-models-dir" type="text" value="${esc(config.storage.models_dir)}" placeholder="${esc(effective.models_dir)}"></label>
      <label class="field"><span>${t("settings.keep_jobs")}</span><input id="set-keep-jobs" type="number" min="1" value="${config.storage.keep_jobs_days}"></label>
      <label class="field"><span>${t("settings.api_key")}</span><input id="set-api-key" type="password" value="${esc(config.network.api_key)}"></label>
      <p class="muted">${t("settings.api_key_hint")}</p>
    </div>
    <div class="card"><h3>${t("settings.paths")}</h3>
      ${kv([[t("settings.config_file"), `<span class="mono">${esc(effective.config_file)}</span>`],
        ["DB", `<span class="mono">${esc(effective.db_file)}</span>`],
        [t("settings.models_dir"), `<span class="mono">${esc(effective.models_dir)}</span>`],
        [t("settings.engine_dir"), `<span class="mono">${esc(effective.engine_dir)}</span>`],
        ["control", `<span class="mono">${esc(beta.control_host || "")}:${config.network.control_port}</span>`]])}
      <div class="actions" style="margin-top:.75rem">
        <button class="btn btn-primary" type="submit">${t("common.save")}</button>
        <button class="btn" type="button" data-action="reset-settings">${t("settings.reset")}</button>
      </div>
      <p class="muted">${t("settings.restart_note")}</p>
    </div>
  </form>`;
}

/* ------------------------------------------------------------------- diag -- */
export function renderDiag(state) {
  const diag = state.diag;
  const checks = diag?.checks || [];
  const icons = { ok: "s-ok", warn: "s-warn", error: "s-error", info: "s-info" };
  const labels = { ok: t("diag.ok"), warn: t("diag.warn"), error: t("diag.error"), info: t("diag.info") };
  return `<div class="section-title"><h2>${t("diag.title")}</h2>
    <div class="actions"><button class="btn btn-primary" data-action="run-diag">${t("diag.run")}</button>
    <button class="btn" data-action="refresh-logs">${t("diag.logs")}</button>
    <button class="btn" data-action="copy-diag">${t("diag.copy_report")}</button></div></div>
  ${diag ? (diag.ok
    ? (checks.some((check) => check.status === "warn")
      ? `<div class="notice">${t("diag.warnings_only")}</div>`
      : `<div class="notice info">${t("diag.all_ok")}</div>`)
    : `<div class="notice danger">${t("diag.issues")}</div>`) : `<div class="empty">${t("diag.empty")}</div>`}
  <div class="card">${checks.map((check) => `
    <div class="check">
      <div class="check-status ${icons[check.status] || "s-info"}">${labels[check.status] || check.status}</div>
      <div><strong>${esc(check.title)}</strong>
        ${check.detail ? `<div class="check-detail">${esc(check.detail)}</div>` : ""}
        ${check.remediation ? `<div class="remediation"><span class="check-detail">${t("diag.remediation")}: ${esc(check.remediation)}</span>
          <button class="btn btn-sm" data-action="copy-text" data-text="${esc(check.remediation)}">${t("diag.copy")}</button></div>` : ""}
      </div>
    </div>`).join("") || `<div class="empty">${t("diag.empty")}</div>`}</div>
  ${state.logs ? `<div class="card" style="margin-top:1rem"><h3>${t("diag.log_tail")}</h3>
    <pre style="max-height:240px">${esc((state.logs.lines || []).join("\n")) || "—"}</pre></div>` : ""}`;
}

/* ------------------------------------------------------------- federation -- */
export function renderFederation() {
  return `<div class="section-title"><h2>${t("federation.title")}</h2></div>
  <div class="card">
    <h2>${t("federation.disabled_title")}</h2>
    <p>${t("federation.disabled_text")}</p>
    <h3>${t("federation.why_title")}</h3>
    <ul>${["why1", "why2", "why3", "why4"].map((key) => `<li>${t(`federation.${key}`)}</li>`).join("")}</ul>
    <div class="notice info">${t("federation.part2")}</div>
  </div>`;
}

/* ----------------------------------------------------------------- actions -- */
function pageRefresh(page) { emit("refresh", { page }); }

export const renderers = {
  home: renderHome,
  nodes: renderNodes,
  models: renderModels,
  chat: renderChat,
  jobs: renderJobs,
  metrics: renderMetrics,
  settings: renderSettings,
  diag: renderDiag,
  federation: renderFederation,
};

export const actions = {
  "gen-code": async () => {
    const code = await api("/api/pairing/code", { method: "POST" });
    const { state } = await import("./core.js");
    state.pairCode = code;
    emit("render");
  },
  "copy-code": async () => {
    const { state } = await import("./core.js");
    if (state.pairCode) copyText(state.pairCode.code);
  },
  "approve-node": async (element) => {
    await api(`/api/nodes/${element.dataset.id}/approve`, { method: "POST" });
    toast(t("nodes.approved"));
    pageRefresh("home");
  },
  "revoke-node": async (element) => {
    const nodeId = element.dataset.id;
    if (!window.confirm(t("nodes.confirm_revoke", { id: nodeId }))) return;
    const result = await api(`/api/nodes/${nodeId}/revoke`, { method: "POST" });
    toast(t("nodes.revoked"));
    if (result.jobs_affected?.length) toast(t("nodes.jobs_affected", { n: result.jobs_affected.length }));
    pageRefresh("nodes");
  },
  "rename-node": async (element) => {
    const name = window.prompt(t("nodes.rename_prompt"));
    if (!name) return;
    await api(`/api/nodes/${element.dataset.id}/name`, { method: "POST", body: { name } });
    pageRefresh("nodes");
  },
  "sovereignty-node": async (element) => {
    const { state } = await import("./core.js");
    const node = state.nodes.find((item) => item.id === element.dataset.id);
    const next = node?.sovereignty === "open" ? "closed" : "open";
    await api(`/api/nodes/${element.dataset.id}/sovereignty`, { method: "POST", body: { sovereignty: next } });
    pageRefresh("nodes");
  },
  "probe-nodes": async () => {
    const result = await api("/api/nodes/probe", { method: "POST" });
    toast(t("nodes.probe_done", { n: result.probed.length }));
    pageRefresh("nodes");
  },
  "model-tab": async (element) => {
    const { state } = await import("./core.js");
    state.modelTab = element.dataset.tab;
    emit("render");
  },
  "accept-license": async (element) => {
    const id = element.dataset.id;
    if (!window.confirm(t("models.confirm_license", { id }))) return;
    await api(`/api/models/${id}/accept-license`, { method: "POST" });
    toast(t("models.license_accepted"));
    pageRefresh("models");
  },
  "download-model": async (element) => {
    const id = element.dataset.id;
    const { state } = await import("./core.js");
    state.downloads[id] = { state: "downloading", fraction: 0 };
    await api(`/api/models/${id}/download`, { method: "POST" });
    toast(t("models.download_started", { id }));
    emit("render");
  },
  "cancel-download": async (element) => {
    await api(`/api/models/${element.dataset.id}/cancel`, { method: "POST" });
    toast(t("models.download_cancelled"));
  },
  "verify-model": async (element) => {
    const id = element.dataset.id;
    const result = await api(`/api/models/${id}/verify`, { method: "POST" });
    const { state } = await import("./core.js");
    state.verify = state.verify || {};
    state.verify[id] = result;
    toast(result.ok ? t("models.verified") : (result.reason || t("models.verification_failed")), result.ok ? "info" : "error");
    emit("render");
  },
  "fit-model": async (element) => {
    const id = element.dataset.id;
    const result = await api(`/api/models/${id}/fit`);
    const { state } = await import("./core.js");
    state.fit = state.fit || {};
    state.fit[id] = result;
    modal(t("models.fit_title", { id }), fitTable(result.fit) || `<p>${t("models.no_nodes")}</p>`);
  },
  "refresh-models": async () => pageRefresh("models"),
  "import-model": async () => {
    const path = $("#import-path")?.value?.trim();
    const license = $("#import-license")?.value?.trim() || t("models.license_unknown");
    if (!path) { toast(t("models.import_path_missing"), "error"); return; }
    toast(t("models.importing"));
    const result = await api("/api/models/import", { method: "POST", body: { path, license, copy_local: true }, timeout: 600000 });
    toast(t("models.imported", { id: result.model.id }));
    pageRefresh("models");
  },
  "chat-send": async () => {
    const { state } = await import("./core.js");
    if (state.chat.streaming) return;
    const input = $("#chat-input");
    const text = input?.value?.trim();
    if (!text) return;
    const system = $("#chat-system")?.value?.trim();
    const messages = [];
    if (system) messages.push({ role: "system", content: system });
    for (const message of state.chat.messages) {
      if (message.role !== "system" && message.content) messages.push({ role: message.role, content: message.content });
    }
    messages.push({ role: "user", content: text });
    const model = $("#chat-model")?.value || state.chat.model || "";
    const params = {
      temperature: Number($("#chat-temperature")?.value || 0.7),
      max_tokens: Number($("#chat-max-tokens")?.value || 256),
      ctx: Number($("#chat-ctx")?.value || 8192),
    };
    input.value = "";
    state.chat.messages.push({ role: "user", content: text });
    state.chat.messages.push({ role: "assistant", content: "" });
    state.chat.streaming = true;
    state.chat.controller = new AbortController();
    emit("render");
    const assistant = state.chat.messages[state.chat.messages.length - 1];
    try {
      await streamChat({
        model,
        messages,
        params,
        signal: state.chat.controller.signal,
        onDelta: (delta) => {
          assistant.content += delta;
          const last = document.querySelector("[data-msg-last] .msg-text");
          if (last) last.textContent = assistant.content;
        },
        onMeta: (meta) => {
          state.chat.info = meta;
          const info = document.getElementById("chat-jobinfo");
          if (info) info.innerHTML = chatJobInfo(state);
        },
      });
      assistant.meta = state.chat.info
        ? `${state.chat.info.strategy || ""} · tok/s ${state.chat.info.tok_s ?? "?"} · ${state.chat.info.source || ""}`
        : "";
    } catch (error) {
      if (error.name === "AbortError") assistant.content += `\n${t("chat.stopped")}`;
      else throw error;
    } finally {
      state.chat.streaming = false;
      state.chat.controller = null;
      emit("render");
    }
  },
  "chat-stop": async () => {
    const { state } = await import("./core.js");
    state.chat.controller?.abort();
    state.chat.streaming = false;
    emit("render");
  },
  "chat-clear": async () => {
    const { state } = await import("./core.js");
    state.chat.messages = [];
    state.chat.info = null;
    emit("render");
  },
  "job-select": async (element) => {
    const { state } = await import("./core.js");
    state.selectedJobId = element.dataset.id;
    state.jobDetail = await api(`/api/jobs/${element.dataset.id}`);
    location.hash = "#/jobs";
    emit("render");
  },
  "job-stop": async (element) => {
    await api(`/api/jobs/${element.dataset.id}/stop`, { method: "POST" });
    toast(t("jobs.stopped"));
    pageRefresh("jobs");
  },
  "job-kill": async (element) => {
    await api(`/api/jobs/${element.dataset.id}/kill`, { method: "POST" });
    toast(t("jobs.killed"));
    pageRefresh("jobs");
  },
  "jobs-refresh": async () => pageRefresh("jobs"),
  "job-bench": async (element) => {
    toast(t("jobs.bench_running"));
    const result = await api("/api/bench", { method: "POST", body: { model_id: element.dataset.model, repeat: 1 }, timeout: 900000 });
    toast(`${t("jobs.bench_done")}: tok/s ${result.bench.tok_s ?? "?"}`);
    pageRefresh("metrics");
  },
  "metrics-refresh": async () => pageRefresh("metrics"),
  "run-bench": async () => {
    const model = $("#bench-model")?.value;
    if (!model) { toast(t("metrics.no_model"), "error"); return; }
    toast(t("jobs.bench_running"));
    const result = await api("/api/bench", { method: "POST", body: { model_id: model, repeat: 1 }, timeout: 900000 });
    toast(`${t("jobs.bench_done")}: tok/s ${result.bench.tok_s ?? "?"}`);
    pageRefresh("metrics");
  },
  "run-diag": async () => {
    const { state } = await import("./core.js");
    state.diag = await api("/api/diag");
    emit("render");
  },
  "refresh-logs": async () => {
    const { state } = await import("./core.js");
    state.logs = await api("/api/logs/tail?lines=120");
    emit("render");
  },
  "copy-text": async (element) => copyText(element.dataset.text || ""),
  "copy-diag": async () => {
    const { state } = await import("./core.js");
    copyText(JSON.stringify(state.diag || {}, null, 2));
  },
  "reset-settings": async () => {
    if (!window.confirm(t("settings.confirm_reset"))) return;
    await api("/api/settings/reset", { method: "POST" });
    toast(t("settings.reset_done"));
    pageRefresh("settings");
  },
};

actions["submit:settings"] = async (form) => {
  const body = {
    app: {
      language: $("#set-language")?.value || "it",
      theme: $("#set-theme")?.value || "auto",
    },
    network: {
      gui_port: Number($("#set-gui-port")?.value),
      control_host: $("#set-control-host")?.value || "lan",
      control_port: Number($("#set-control-port")?.value),
      node_port: Number($("#set-node-port")?.value),
      rpc_transport: $("#set-rpc-transport")?.value || "clear",
      heartbeat_interval_s: Number($("#set-heartbeat")?.value),
      node_timeout_s: Number($("#set-node-timeout")?.value),
      api_key: $("#set-api-key")?.value || "",
    },
    engine: {
      margin_vram: Number($("#set-margin")?.value),
      ctx_default: Number($("#set-ctx")?.value),
    },
    storage: {
      models_dir: $("#set-models-dir")?.value || "",
      keep_jobs_days: Number($("#set-keep-jobs")?.value),
    },
  };
  const result = await api("/api/settings", { method: "POST", body });
  const { state } = await import("./core.js");
  state.settings = result.settings;
  if (body.app.language !== state.lang) {
    state.lang = body.app.language;
    localStorage.setItem("meshai.lang", state.lang);
    const core = await import("./core.js");
    await core.loadI18n();
    document.documentElement.lang = state.lang;
    core.applyStaticTranslations();
  }
  if (body.app.theme) {
    state.theme = body.app.theme;
    localStorage.setItem("meshai.theme", state.theme);
    const core = await import("./core.js");
    core.applyTheme();
  }
  toast(result.restart_required ? t("settings.saved_restart") : t("settings.saved"));
  emit("render");
};
