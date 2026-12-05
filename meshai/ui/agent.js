/* MeshAI - Chat agentica: vista, streaming SSE e azioni (stile DSH web). */
import { $, api, emit, esc, t, toast } from "./core.js";

/* ---------------------------------------------------------------- helpers -- */
function markdownLite(text) {
  const escaped = esc(text || "");
  const blocks = [];
  let html = escaped.replace(/```(?:\w+)?\n([\s\S]*?)```/g, (_match, code) => {
    blocks.push(`<pre class="agent-code"><code>${code}</code></pre>`);
    return `\u0000CODE${blocks.length - 1}\u0000`;
  });
  html = html
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/\n/g, "<br>");
  return html.replace(/\u0000CODE(\d+)\u0000/g, (_match, index) => blocks[Number(index)]);
}

function agentStepStatus(step) {
  if (step.status === "error") return `<span class="pill pill-err">${t("agent.error")}</span>`;
  if (step.status === "running") return `<span class="agent-shimmer">${t("agent.working")}</span>`;
  return `<span class="pill pill-ok">${t("agent.done")}</span>`;
}

function toolState(tool) {
  if (tool.status === "error" || tool.ok === false) return "error";
  if (tool.status === "running") return "running";
  return "done";
}

function renderTool(tool) {
  const stateName = toolState(tool);
  const args = tool.args && Object.keys(tool.args).length
    ? `<pre class="agent-code"><code>${esc(JSON.stringify(tool.args, null, 2))}</code></pre>`
    : "";
  const result = tool.result
    ? `<pre class="agent-code"><code>${esc(JSON.stringify(tool.result, null, 2))}</code></pre>`
    : "";
  const label = stateName === "running"
    ? `<span class="agent-shimmer">${t("agent.tool_running")}</span>`
    : stateName === "error"
      ? `<span class="pill pill-err">${t("agent.error")}</span>`
      : `<span class="pill pill-ok">${t("agent.done")}</span>`;
  return `<details class="agent-tool" data-state="${stateName}">
    <summary class="agent-tool-row">
      <span class="agent-tool-icon">${stateName === "error" ? "!" : stateName === "running" ? "…" : "✓"}</span>
      <span class="agent-tool-name">${esc(tool.name || t("agent.tool"))}</span>
      <span class="agent-tool-sep">·</span>
      <span class="agent-tool-summary">${esc(tool.summary || (stateName === "running" ? t("agent.tool_running") : ""))}</span>
      ${label}
    </summary>
    ${args}${result}
  </details>`;
}

function renderStep(step) {
  const tools = (step.tools || []).map(renderTool).join("");
  const showText = step.text && step.final !== true;
  const live = step.status === "running"
    ? `<div class="agent-live" id="agent-live">${esc(step.text || "")}</div>`
    : "";
  return `<div class="agent-step">
    <div class="agent-step-head">
      <span class="agent-step-dot ${step.status === "error" ? "err" : step.status === "running" ? "run" : ""}"></span>
      <span>${t("agent.step", { n: step.n })}</span>
      ${step.tok_s ? `<span class="agent-step-meta">~${step.tok_s} tok/s</span>` : ""}
      ${agentStepStatus(step)}
    </div>
    ${step.status === "running" ? live : ""}
    ${!showText || step.status === "running" ? "" : `<details class="agent-think"><summary>${t("agent.reasoning")}</summary><div class="agent-think-body"><pre class="agent-code"><code>${esc(step.text)}</code></pre></div></details>`}
    ${tools}
  </div>`;
}

function renderTurn(turn) {
  if (!turn) return "";
  const steps = (turn.steps || []).map(renderStep).join("");
  const finished = turn.status === "done" || turn.status === "error" || turn.status === "stopped";
  const title = turn.status === "running"
    ? `<span class="agent-shimmer">${t("agent.diving")}</span>`
    : turn.status === "error"
      ? `<strong>${t("agent.failed")}</strong>`
      : turn.status === "stopped"
        ? `<strong>${t("agent.stopped")}</strong>`
        : `${t("agent.completed", { n: (turn.steps || []).length })}`;
  return `<div class="agent-turn">
    <div class="agent-turn-head">${title}
      ${turn.duration_s ? `<span class="agent-step-meta">${turn.duration_s}s</span>` : ""}</div>
    <div class="agent-turn-body">${steps || (turn.status === "running" ? `<div class="agent-shimmer">${t("agent.thinking")}</div>` : "")}</div>
    ${turn.final ? `<div class="agent-answer">${markdownLite(turn.final)}</div>` : ""}
    ${turn.notes ? `<div class="muted">${esc(turn.notes)}</div>` : ""}
  </div>`;
}

function renderUserMessage(message) {
  return `<div class="agent-row user"><div class="agent-bubble">${esc(message.content)}</div>
    <div class="agent-meta">${t("agent.you")}</div></div>`;
}

function renderAssistantMessage(message) {
  if (message.turn) return renderTurn(message.turn);
  return `<div class="agent-row assistant"><div class="agent-assistant">
      ${markdownLite(message.content)}
      <div class="agent-msg-actions">
        <button class="btn btn-sm" data-action="agent-copy" data-text="${esc(message.content || "")}">${t("agent.copy")}</button>
        ${message.meta ? `<span class="muted">${esc(message.meta)}</span>` : ""}
      </div>
    </div></div>`;
}

/* ------------------------------------------------------------------- view -- */
export function renderAgent(state) {
  if (!state.status) {
    return `<div class="card"><h2>${t("common.offline_hub")}</h2>
      <p class="muted">${t("common.offline_hub_text")}</p><pre>meshai start</pre></div>`;
  }
  const agent = state.agent || {};
  const models = state.models?.installed?.length ? state.models.installed : (state.models?.catalog || []);
  const options = models.map((item) => `<option value="${esc(item.id)}" ${agent.model === item.id ? "selected" : ""}>${esc(item.name || item.id)}</option>`).join("");
  const messages = (agent.messages || []).map((message) => (
    message.role === "user" ? renderUserMessage(message) : renderAssistantMessage(message)
  )).join("");
  const empty = !messages && !agent.turn
    ? `<div class="agent-hero">
        <h2>${t("agent.hero_title")}</h2>
        <p class="muted">${t("agent.hero_text")}</p>
        <div class="agent-chips">
          ${(agent.toolsCatalog || []).slice(0, 7).map((tool) => `<span class="tag" title="${esc(tool.description)}">${esc(tool.name)}</span>`).join("")}
        </div>
      </div>`
    : "";
  return `<div class="agent-page">
    <div class="section-title"><h2>${t("agent.title")}</h2>
      <div class="actions">
        <label class="sr-only" for="agent-model">${t("chat.model")}</label>
        <select id="agent-model" class="agent-model" ${agent.running ? "disabled" : ""}>${options || `<option value="">${t("agent.no_model")}</option>`}</select>
        <label class="inline" style="gap:.35rem"><input id="agent-tools" type="checkbox" ${agent.tools !== false ? "checked" : ""} ${agent.running ? "disabled" : ""}>
          <span class="muted">${t("agent.tools_label")}</span></label>
        <button class="btn btn-sm" data-action="agent-clear" ${agent.running ? "disabled" : ""}>${t("agent.clear")}</button>
      </div></div>
    ${agent.simulated ? `<div class="notice">${t("agent.simulated_note")}</div>` : ""}
    <div class="agent-shell">
      <div class="agent-scroll" id="agent-scroll">
        <div class="agent-column">
          ${empty}${messages}${renderTurn(agent.turn)}
        </div>
      </div>
      <div class="agent-composer">
        <form class="agent-card" data-submit="agent-send">
          <textarea id="agent-input" rows="1" placeholder="${t("agent.placeholder")}" ${agent.running ? "disabled" : ""} aria-label="${t("agent.placeholder")}"></textarea>
          <div class="agent-toolbar">
            <span class="tag">${esc(t("agent.tools_on") )} ${agent.tools !== false ? (agent.toolsCatalog || []).length : 0}</span>
            <span class="grow"></span>
            ${agent.running
              ? `<button type="button" class="agent-fab agent-stop" id="agent-send" data-action="agent-stop" title="${t("agent.stop")}" aria-label="${t("agent.stop")}">■</button>`
              : `<button type="submit" class="agent-fab" id="agent-send" title="${t("agent.send")}" aria-label="${t("agent.send")}">↑</button>`}
          </div>
        </form>
        <p class="muted agent-hint">${t("agent.hint")}</p>
      </div>
    </div>
  </div>`;
}

/* ---------------------------------------------------------------- actions -- */
let agentController = null;

function newTurn() {
  return { status: "running", steps: [], final: "", notes: "", startedAt: Date.now(), duration_s: null };
}

function stepFor(turn, n) {
  let step = turn.steps.find((item) => item.n === n);
  if (!step) {
    step = { n, status: "running", text: "", tools: [], tok_s: null };
    turn.steps.push(step);
  }
  return step;
}

function applyAgentEvent(turn, event) {
  switch (event.type) {
    case "start":
      turn.engine = event.engine;
      turn.simulated = event.simulated;
      break;
    case "step":
      stepFor(turn, event.step).status = "running";
      break;
    case "delta": {
      const step = stepFor(turn, event.step);
      step.text += event.text;
      const live = document.getElementById("agent-live");
      if (live) {
        live.textContent = step.text;
        live.parentElement?.scrollIntoView?.({ block: "end" });
      }
      break;
    }
    case "meta": {
      const step = stepFor(turn, event.step);
      step.tok_s = event.tok_s;
      break;
    }
    case "tool_call": {
      const step = stepFor(turn, event.step);
      step.tools.push({ name: event.name, args: event.args, status: "running" });
      emit("render");
      break;
    }
    case "tool_result": {
      const step = stepFor(turn, event.step);
      const tool = step.tools[step.tools.length - 1];
      if (tool) {
        tool.result = event.result;
        tool.summary = event.summary;
        tool.ok = event.ok;
        tool.status = event.ok ? "done" : "error";
      }
      emit("render");
      break;
    }
    case "step_end": {
      const step = stepFor(turn, event.step);
      step.status = "done";
      emit("render");
      break;
    }
    case "final":
      turn.status = "done";
      turn.final = event.text || "";
      turn.notes = event.notes || "";
      turn.steps.forEach((step) => { if (step.status === "running") step.status = "done"; });
      break;
    case "error":
      turn.status = "error";
      turn.notes = [event.code, event.message, event.remediation].filter(Boolean).join(" — ");
      break;
    default:
      break;
  }
}

async function streamAgent({ model, toolsEnabled, messages, signal, onEvent }) {
  const response = await fetch("/api/agent/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ model, tools: toolsEnabled, messages }),
    signal,
  });
  if (!response.ok) {
    let payload = null;
    try { payload = await response.json(); } catch { /* corpo non JSON */ }
    const error = (payload && payload.error) || {};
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
        if (!payload) continue;
        let event;
        try { event = JSON.parse(payload); } catch { continue; }
        onEvent(event);
      }
    }
  }
}

function finishTurn(state, turn) {
  turn.duration_s = Math.max(1, Math.round((Date.now() - turn.startedAt) / 1000));
  if (turn.status === "running") turn.status = "done";
  const rates = turn.steps.map((step) => step.tok_s).filter(Boolean);
  state.agent.messages.push({
    role: "assistant",
    content: turn.final || "",
    turn,
    meta: rates.length ? `~${rates[rates.length - 1]} tok/s` : "",
  });
  state.agent.turn = null;
  state.agent.running = false;
  state.agent.follow = true;
}

async function sendAgent(state) {
  if (state.agent.running) return;
  const input = $("#agent-input");
  const text = input?.value?.trim();
  if (!text) return;
  const model = $("#agent-model")?.value || state.agent.model || "";
  const toolsEnabled = Boolean($("#agent-tools")?.checked);
  const history = state.agent.messages
    .filter((message) => message.content && message.role !== "system")
    .map((message) => ({ role: message.role, content: message.content }));
  history.push({ role: "user", content: text });
  input.value = "";
  state.agent.messages.push({ role: "user", content: text });
  state.agent.model = model;
  state.agent.tools = toolsEnabled;
  const turn = newTurn();
  state.agent.turn = turn;
  state.agent.running = true;
  state.agent.follow = true;
  agentController = new AbortController();
  emit("render");
  try {
    await streamAgent({
      model,
      toolsEnabled,
      messages: history,
      signal: agentController.signal,
      onEvent: (event) => {
        applyAgentEvent(turn, event);
        if (event.type === "final" || event.type === "error") {
          finishTurn(state, turn);
          emit("render");
        }
      },
    });
  } catch (error) {
    if (error.name !== "AbortError") {
      turn.status = "error";
      turn.notes = `${error.message}${error.remediation ? ` — ${error.remediation}` : ""}`;
      toast(error.message || String(error), "error", error.remediation || "");
    } else {
      turn.status = "stopped";
      turn.notes = t("agent.stopped");
    }
    finishTurn(state, turn);
    emit("render");
  } finally {
    state.agent.running = false;
    state.agent.turn = turn;
    agentController = null;
  }
}

export const agentActions = {
  "agent-send": async (_element, state) => {
    await sendAgent(state);
  },
  "submit:agent-send": async (_form, state) => {
    await sendAgent(state);
  },
  "agent-stop": async (_element, state) => {
    if (agentController) agentController.abort();
    state.agent.running = false;
  },
  "agent-clear": async () => {
    const { state } = await import("./core.js");
    state.agent.messages = [];
    state.agent.turn = null;
    emit("render");
  },
  "agent-copy": async (element) => {
    try {
      await navigator.clipboard.writeText(element.dataset.text || "");
      toast(t("common.copied"));
    } catch {
      toast(t("common.copy_failed"), "error");
    }
  },
};
