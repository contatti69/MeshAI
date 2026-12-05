#!/usr/bin/env node
/**
 * Verifica in chiaro della GUI MeshAI via CDP (Chrome DevTools Protocol).
 *
 * Avvia Microsoft Edge/Chrome in headless con --remote-debugging-port, guida la
 * pagina come farebbe un utente (Home -> Nodi -> Rete), legge il DOM e verifica:
 *   1. hub raggiungibile e UI caricata;
 *   2. pagina Nodi con le risorse dei nodi accoppiati (PC e tvbox);
 *   3. pagina Rete: scansione automatica, tabella per velocita', peer MeshAI;
 *   4. rete di disponibilita': peer in ascolto e risorse dei peer/nodi;
 *   5. collegamento diretto PC -> tvbox sugli endpoint MeshAI del tvbox;
 *   6. nessun errore JavaScript in console;
 *   7. coerenza tra UI e API (/api/availability, /api/nodes).
 *
 * Requisiti: Node.js >= 22 (WebSocket/fetch globali) e Edge o Chrome installati.
 * Uso:
 *   node scripts/cdp_ui_check.mjs [--url http://127.0.0.1:8788] [--tvbox 192.168.1.74]
 *                                 [--browser <exe>] [--port 9333] [--no-screenshot]
 *
 * Exit code: 0 se tutti i controlli passano, 1 altrimenti.
 */

import { spawn } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const sleep = (ms) => new Promise((done) => setTimeout(done, ms));

function parseArgs(argv) {
  const options = {
    url: process.env.MESHAI_URL || "http://127.0.0.1:8788",
    tvbox: process.env.MESHAI_TVBOX || "192.168.1.74",
    browser: process.env.MESHAI_BROWSER || "",
    port: Number(process.env.MESHAI_CDP_PORT || 9333),
    screenshots: !argv.includes("--no-screenshot"),
    evidence: process.env.MESHAI_EVIDENCE || "docs/evidence",
  };
  for (let index = 0; index < argv.length; index += 1) {
    const value = argv[index];
    if (value === "--url") options.url = argv[++index];
    else if (value === "--tvbox") options.tvbox = argv[++index];
    else if (value === "--browser") options.browser = argv[++index];
    else if (value === "--port") options.port = Number(argv[++index]);
  }
  options.url = options.url.replace(/\/$/, "");
  return options;
}

function findBrowser() {
  const candidates = [
    "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
    "C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe",
    "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
    "C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  ];
  return candidates.find((candidate) => existsSync(candidate)) || "";
}

// ---------------------------------------------------------------------------
// client CDP minimale (WebSocket + JSON-RPC)
// ---------------------------------------------------------------------------
async function connect(port) {
  let version = null;
  for (let attempt = 0; attempt < 80; attempt += 1) {
    try {
      const response = await fetch(`http://127.0.0.1:${port}/json/version`);
      if (response.ok) {
        version = await response.json();
        break;
      }
    } catch {
      // browser non ancora pronto
    }
    await sleep(200);
  }
  if (!version) throw new Error(`CDP non raggiungibile sulla porta ${port}`);

  const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
  const target = targets.find((item) => item.type === "page");
  if (!target) throw new Error("nessun target 'page' disponibile");

  const socket = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((done, fail) => {
    socket.onopen = done;
    socket.onerror = () => fail(new Error("apertura WebSocket CDP fallita"));
  });

  let nextId = 0;
  const pending = new Map();
  const events = [];
  socket.onmessage = (event) => {
    const message = JSON.parse(event.data);
    if (message.id && pending.has(message.id)) {
      const { resolvePromise, rejectPromise } = pending.get(message.id);
      pending.delete(message.id);
      if (message.error) rejectPromise(new Error(message.error.message));
      else resolvePromise(message.result);
      return;
    }
    if (message.method) events.push(message);
  };

  const send = (method, params = {}) =>
    new Promise((resolvePromise, rejectPromise) => {
      const id = (nextId += 1);
      pending.set(id, { resolvePromise, rejectPromise });
      socket.send(JSON.stringify({ id, method, params }));
    });

  await send("Page.enable");
  await send("Runtime.enable");
  await send("Log.enable");
  return { version, send, socket, events };
}

function makePage(cdp) {
  const evaluate = async (expression) => {
    const result = await cdp.send("Runtime.evaluate", {
      expression,
      awaitPromise: true,
      returnByValue: true,
      userGesture: true,
    });
    if (result.exceptionDetails) {
      const detail = result.exceptionDetails.exception?.description ||
        result.exceptionDetails.text || "errore di valutazione";
      throw new Error(detail);
    }
    return result.result.value;
  };

  const waitFor = async (expression, { timeout = 90000, interval = 400, label = expression } = {}) => {
    const started = Date.now();
    let lastValue;
    while (Date.now() - started < timeout) {
      try {
        lastValue = await evaluate(expression);
        if (lastValue) return lastValue;
      } catch {
        // pagina in navigazione: riprova
      }
      await sleep(interval);
    }
    throw new Error(`timeout in attesa di: ${label} (ultimo valore: ${JSON.stringify(lastValue)})`);
  };

  const goto = async (url) => {
    await cdp.send("Page.navigate", { url });
    await waitFor("document.readyState === 'complete'", { timeout: 30000, label: `caricamento ${url}` });
    await sleep(600);
  };

  const screenshot = async (path) => {
    await cdp.send("Emulation.setDeviceMetricsOverride", {
      width: 1440,
      height: 2100,
      deviceScaleFactor: 1,
      mobile: false,
    });
    const shot = await cdp.send("Page.captureScreenshot", { format: "png" });
    writeFileSync(path, Buffer.from(shot.data, "base64"));
  };

  const tableRows = async () =>
    evaluate(`[...document.querySelectorAll('#view table tbody tr')]
      .map((row) => row.innerText.replace(/\\s+/g, ' ').trim())`);

  const viewText = async () =>
    evaluate(`document.querySelector('#view') ? document.querySelector('#view').innerText : ''`);

  return { evaluate, waitFor, goto, screenshot, tableRows, viewText };
}

// ---------------------------------------------------------------------------
// controlli
// ---------------------------------------------------------------------------
function rowWith(rows, needle) {
  return rows.find((row) => row.toLowerCase().includes(needle.toLowerCase())) || "";
}

function cardValue(text, label) {
  const lines = text.split("\n").map((line) => line.trim()).filter(Boolean);
  const index = lines.findIndex((line) => line === label);
  if (index === -1 || index + 1 >= lines.length) return null;
  return lines[index + 1];
}

async function run() {
  const options = parseArgs(process.argv.slice(2));
  const browser = options.browser || findBrowser();
  if (!browser) {
    console.error("[ERR ] browser Edge/Chrome non trovato: usa --browser <percorso>");
    return 1;
  }
  const profile = mkdtempSync(join(tmpdir(), "meshai-cdp-"));
  const args = [
    "--headless=new",
    "--disable-gpu",
    "--disable-extensions",
    "--no-first-run",
    "--no-default-browser-check",
    "--hide-scrollbars",
    "--window-size=1440,2100",
    `--user-data-dir=${profile}`,
    `--remote-debugging-port=${options.port}`,
    "about:blank",
  ];
  const child = spawn(browser, args, { stdio: "ignore" });
  const results = [];
  const add = (id, title, ok, detail) => {
    results.push({ id, title, ok, detail });
    const mark = ok ? "[PASS]" : "[FAIL]";
    console.log(`${mark} ${id} ${title}${detail ? ` -> ${detail}` : ""}`);
  };

  let cdp = null;
  try {
    cdp = await connect(options.port);
    console.log(`MeshaI CDP check · browser: ${browser}`);
    console.log(`CDP ${cdp.version["Browser"] || ""} · UI: ${options.url} · tvbox: ${options.tvbox}\n`);
    const page = makePage(cdp);

    // T1 --------------------------------------------------------------- Home
    await page.goto(`${options.url}/`);
    await page.waitFor(`!!document.querySelector('#hub-state')`);
    const hubState = await page.evaluate(`document.querySelector('#hub-state').textContent.trim()`);
    const version = await page.evaluate(`document.querySelector('#brand-version').textContent.trim()`);
    const pageTitle = await page.evaluate(`document.querySelector('#page-title').textContent.trim()`);
    add("T1", "Hub raggiungibile e GUI caricata", /attivo|online/i.test(hubState),
      `${pageTitle} · ${hubState} · ${version}`);

    // T1b ------------------------------ nome del nodo locale nella barra superiore
    await page.waitFor(`(() => {
      const el = document.querySelector('#node-name');
      return !!el && !el.hidden && el.textContent.trim().length > 0;
    })()`, { label: "nome del nodo nella barra superiore" });
    const nodeLabel = await page.evaluate(`document.querySelector('#node-name').textContent.trim()`);
    const localNodeName = await page.evaluate(
      `fetch('/api/nodes').then((r) => r.json()).then((d) => (d.nodes || []).find((n) => n.is_local)?.name || '')`,
    );
    add("T1b", "Nome del nodo nella barra superiore",
      Boolean(localNodeName) && nodeLabel.includes(localNodeName), nodeLabel);
    if (options.screenshots) {
      mkdirSync(options.evidence, { recursive: true });
      await page.screenshot(resolve(options.evidence, "cdp_home.png"));
    }

    // T2 ---------------------------------------------------------------- Nodi
    await page.goto(`${options.url}/#/nodes`);
    await page.waitFor(`document.querySelector('#view').innerText.includes('server-tvbox')`,
      { label: "elenco nodi con server-tvbox" });
    const nodeRows = await page.tableRows();
    const tvboxNodeRow = rowWith(nodeRows, "server-tvbox");
    const windowsNodeRow = rowWith(nodeRows, "nodo-windows");
    add("T2", "Pagina Nodi: risorse del tvbox e del PC",
      Boolean(tvboxNodeRow) && Boolean(windowsNodeRow),
      `tvbox: ${tvboxNodeRow ? tvboxNodeRow.slice(0, 160) : "assente"}`);
    add("T2b", "tvbox: stato e hardware aarch64/RAM visibili",
      /aarch64/i.test(tvboxNodeRow) && /core/i.test(tvboxNodeRow) && /RAM/i.test(tvboxNodeRow),
      tvboxNodeRow ? tvboxNodeRow.slice(0, 200) : "riga assente");
    add("T2c", "PC (nodo-windows): CPU/GPU visibili",
      /Intel64|Intel/i.test(windowsNodeRow) && /NVIDIA|GeForce/i.test(windowsNodeRow),
      windowsNodeRow ? windowsNodeRow.slice(0, 200) : "riga assente");
    if (options.screenshots) {
      mkdirSync(options.evidence, { recursive: true });
      await page.screenshot(resolve(options.evidence, "cdp_nodi.png"));
    }

    // T3 ---------------------------------------------------------------- Rete
    await page.goto(`${options.url}/#/network`);
    await page.waitFor(`document.querySelector('#view').innerText.includes('Dispositivi per velocità')`,
      { label: "pagina Rete caricata" });
    // la scansione parte da sola: attende che il tvbox compaia in tabella
    await page.waitFor(`document.querySelector('#view').innerText.includes('${options.tvbox}')`,
      { timeout: 120000, label: `scansione con ${options.tvbox}` });
    const networkText = await page.viewText();
    const networkRows = await page.tableRows();
    const tvboxScanRow = rowWith(networkRows, options.tvbox);
    const latency = (tvboxScanRow.match(/([0-9]+(?:\.[0-9]+)?)\s*ms/) || [])[1];
    add("T3", "Scansione LAN: tvbox trovato in tabella",
      Boolean(tvboxScanRow), tvboxScanRow ? tvboxScanRow.slice(0, 200) : "riga assente");
    add("T3b", "tvbox: MeshAI attivo (nodo + hub) rilevato",
      /MeshAI attivo/i.test(tvboxScanRow) && /nodo\s*\+\s*hub/i.test(tvboxScanRow),
      tvboxScanRow ? tvboxScanRow.slice(0, 200) : "riga assente");
    add("T3c", "tvbox: latenza misurata (collegamento PC->tvbox)",
      latency !== undefined && Number(latency) > 0 && Number(latency) < 5000,
      latency ? `${latency} ms` : "latenza non trovata");
    add("T3d", "tvbox: hardware riconosciuto dalla scansione",
      /aarch64/i.test(tvboxScanRow) && /core/i.test(tvboxScanRow),
      tvboxScanRow ? tvboxScanRow.slice(0, 200) : "riga assente");
    const hostsCount = cardValue(networkText, "Indirizzi scansionati");
    add("T3e", "Riepilogo scansione (indirizzi scansionati)", Number(hostsCount) > 0,
      `${hostsCount} indirizzi`);

    // T4 ---------------------------------------------- rete di disponibilità
    await page.waitFor(`document.querySelector('#view').innerText.includes('Rete di disponibilità')`,
      { label: "sezione rete di disponibilità" });
    await page.waitFor(`document.querySelector('#view').innerText.includes('in ascolto')`,
      { timeout: 30000, label: "stato beacon 'in ascolto'" });
    // il peer tvbox entra nella rete di disponibilità dopo la fine della
    // scansione (seed HTTP) o con il beacon: attende l'aggiornamento periodico
    await page.waitFor(
      `/scansione|nodo-694c18|scan-192/.test(document.querySelector('#view').innerText)`,
      { timeout: 90000, label: "peer tvbox nella rete di disponibilità" },
    );
    await sleep(5000); // un giro di polling in piu' per i contatori aggiornati
    const availabilityText = await page.viewText();
    const availabilityRows = await page.tableRows();
    const availabilityPeerRow = rowWith(availabilityRows, "nodo-694c18");
    const availabilityTvboxNodeRow = rowWith(availabilityRows, "server-tvbox");
    const availabilityScanPeerRow = rowWith(availabilityRows, "scan-192");
    add("T4", "Rete di disponibilità: beacon in ascolto",
      /in ascolto/i.test(availabilityText) && /UDP\s*8792/i.test(availabilityText),
      cardValue(availabilityText, "Canale") || "canale assente");
    add("T4b", "Disponibilità: peer tvbox presente (scansione/beacon)",
      Boolean(availabilityPeerRow) || Boolean(availabilityTvboxNodeRow),
      availabilityPeerRow ? availabilityPeerRow.slice(0, 200) : availabilityTvboxNodeRow.slice(0, 200));
    add("T4c", "Disponibilità: risorse del tvbox visualizzate",
      /aarch64/i.test(availabilityTvboxNodeRow) && /core/i.test(availabilityTvboxNodeRow),
      availabilityTvboxNodeRow ? availabilityTvboxNodeRow.slice(0, 200) : "riga nodo assente");
    add("T4d", "Disponibilità: contatori peer/nodi",
      Number(cardValue(availabilityText, "Peer sulla rete") || 0) >= 0 &&
      Number(cardValue(availabilityText, "Nodi accoppiati") || 0) >= 1,
      `peer=${cardValue(availabilityText, "Peer sulla rete") ?? "?"} nodi=${cardValue(availabilityText, "Nodi accoppiati") ?? "?"}`);
    add("T4e", "Disponibilità: peer tvbox in rete (beacon/probe)",
      Boolean(availabilityPeerRow) &&
      /0\.\d+\.\d+/.test(availabilityPeerRow) &&
      /(beacon|scansione|probe)/i.test(availabilityPeerRow),
      (availabilityPeerRow || "riga assente").slice(0, 220));
    if (options.screenshots) {
      await page.screenshot(resolve(options.evidence, "cdp_rete.png"));
    }

    // T5 ------------------------------------- collegamento diretto PC -> tvbox
    const probe = async (path) => {
      await page.goto(`http://${options.tvbox}${path}`);
      const body = await page.evaluate(`document.body.innerText.trim()`);
      return JSON.parse(body);
    };
    const tvboxHub = await probe(":8789/cp/health");
    const tvboxNode = await probe(":8790/node/health");
    add("T5", "Collegamento diretto PC->tvbox: control plane",
      tvboxHub.app === "MeshAI" && tvboxHub.role === "hub",
      `app=${tvboxHub.app} ruolo=${tvboxHub.role} v${tvboxHub.version}`);
    add("T5b", "Collegamento diretto PC->tvbox: nodo",
      tvboxNode.app === "MeshAI" && tvboxNode.role === "node",
      `nodo=${tvboxNode.node_id} paired=${tvboxNode.paired} motore=${tvboxNode.engine?.id}`);

    // T6 ----------------------------------------------- errori JS in console
    await page.goto(`${options.url}/`);
    await sleep(1500);
    const problems = cdp.events
      .filter((event) =>
        event.method === "Runtime.exceptionThrown" ||
        (event.method === "Runtime.consoleAPICalled" && event.params?.type === "error"))
      .map((event) => event.method);
    add("T6", "Nessun errore JavaScript in console", problems.length === 0,
      problems.length ? `${problems.length} eventi` : "pulita");

    // T7 ----------------------------------------- coerenza UI <-> API (/api)
    const apiAvailability = await page.evaluate(
      `fetch('/api/availability').then((response) => response.json())`,
    );
    const apiNodes = await page.evaluate(`fetch('/api/nodes').then((response) => response.json())`);
    add("T7", "API /api/availability coerente",
      apiAvailability.enabled === true && apiAvailability.mesh?.listening === true &&
      apiAvailability.mesh?.port === 8792,
      `listening=${apiAvailability.mesh?.listening} porta=${apiAvailability.mesh?.port} nodi=${apiAvailability.counts?.nodes}`);
    add("T7b", "API /api/nodes contiene i due nodi (PC + tvbox)",
      (apiNodes.nodes || []).some((node) => node.id === "local-hub") &&
      (apiNodes.nodes || []).some((node) => /server-tvbox/.test(node.name || "")),
      (apiNodes.nodes || []).map((node) => `${node.name}:${node.status}`).join(", "));

    // T8 ------------------------- release annunciata a tutti gli hub della LAN
    await page.goto(`${options.url}/`);
    await page.waitFor(`!!document.querySelector('#hub-state')`);
    const releaseInfo = await page.evaluate(
      `fetch('/api/releases').then((response) => response.json())`,
    );
    const noticeExists = await page.evaluate(`!!document.querySelector('#release-notice')`);
    const bannerCoerente = releaseInfo.update_available === true ? noticeExists : !noticeExists;
    add("T8", "Release in LAN annunciata e coerente con la versione locale",
      bannerCoerente && Boolean(releaseInfo.latest?.version),
      `ultima=${releaseInfo.latest?.version ?? "—"} corrente=${releaseInfo.current_version} banner=${noticeExists}`);
    if (options.screenshots && noticeExists) {
      await page.screenshot(resolve(options.evidence, "cdp_release.png"));
    }
    const apiAvailNodes = await page.evaluate(
      `fetch('/api/availability').then((response) => response.json())`,
    );
    const nodeWithRelease = (apiAvailNodes.nodes || []).find(
      (node) => node.release && (node.release.latest || node.release.version),
    );
    add("T8b", "Nodo accoppiato: annuncio di aggiornamento ricevuto",
      Boolean(nodeWithRelease),
      nodeWithRelease
        ? `${nodeWithRelease.node_id} v${nodeWithRelease.app_version ?? "?"} → release ${nodeWithRelease.release?.latest ?? nodeWithRelease.release?.version}`
        : "nessun nodo con release annunciata");
  } catch (error) {
    add("ERR", "Esecuzione CDP", false, error.message);
  } finally {
    if (cdp?.socket) cdp.socket.close();
    child.kill();
  }

  const failed = results.filter((item) => !item.ok);
  console.log(`\nRiepilogo: ${results.length - failed.length}/${results.length} controlli PASS`);
  if (failed.length) {
    console.log(`Falliti: ${failed.map((item) => item.id).join(", ")}`);
  }
  return failed.length ? 1 : 0;
}

run()
  .then((code) => process.exit(code))
  .catch((error) => {
    console.error(`[ERR ] ${error.message}`);
    process.exit(1);
  });

