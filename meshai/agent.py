"""Chat agentica locale: loop di tool read-only e streaming SSE (come DSH web).

L'agente usa il **motore della mesh** (llama.cpp o simulato) e un protocollo JSON
semplice, indipendente dal supporto tool-calling del modello:

* nel system prompt sono elencati i tool disponibili;
* per usare un tool il modello risponde con un blocco JSON
  ```json
  {"tool": "nome", "args": {...}}
  ```
* l'app esegue il tool (solo azioni di lettura: stato, nodi, modelli, piano,
  diagnosi), riporta il risultato al modello e continua fino alla risposta finale.

Tutti i passi e le chiamate sono trasmessi in streaming alla GUI, che li mostra
come nella chat agentica di DSH: step, card dei tool, risultato espandibile,
risposta finale. Le azioni sono **read-only**: l'agente non modifica configurazione
ne' filesystem e non esegue comandi arbitrari.
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any, AsyncIterator

from .errors import MeshError
from .logging_setup import get_logger
from .planner import PlannerOptions, plan as plan_topology

logger = get_logger("meshai.agent")

MAX_STEPS_DEFAULT = 6
MAX_HISTORY_MESSAGES = 24

SYSTEM_PROMPT = """Sei l'agente locale di MeshAI, un'unica AI distribuita sui computer
dell'utente. Rispondi in italiano, conciso e concreto. Hai accesso ai tool elencati:
per usarne uno rispondi con UN SOLO blocco JSON come questo, senza altro testo:

```json
{{"tool": "nome_del_tool", "args": {{}}}}
```

Quando hai le informazioni necessarie, rispondi all'utente in testo normale.
Non inventare dati: se un tool fallisce, dillo e proponi il rimedio mostrato.
Non eseguire azioni distruttive: i tool disponibili sono solo in lettura.

Tool disponibili:
{tools}
"""

TOOL_SPECS: list[dict[str, Any]] = [
    {
        "name": "system_status",
        "description": "Stato dell'app: versione, motore, piattaforma, nodi, modelli, cartella modelli.",
        "args": {},
    },
    {
        "name": "engine_status",
        "description": "Stato del motore di inferenza: installato, versione, aggiornamenti disponibili, download in corso.",
        "args": {},
    },
    {
        "name": "list_models",
        "description": "Modelli installati e catalogo locale.",
        "args": {},
    },
    {
        "name": "recommend_models",
        "description": "Suggerisce i modelli migliori per la piattaforma, con tok/s stimati.",
        "args": {"class_id": "categoria opzionale (cpu_only, gpu_entry, gpu_mid, ...)", "limit": "numero (default 4)"},
    },
    {
        "name": "list_nodes",
        "description": "Nodi della mesh: stato, sistema, GPU, VRAM libera, latenza.",
        "args": {},
    },
    {
        "name": "plan_model",
        "description": "Dry-run del piano per un modello: single o parallel-pipeline e motivi.",
        "args": {"model_id": "id del modello installato"},
    },
    {
        "name": "diagnose",
        "description": "Diagnosi dell'app: semafori e rimedi proposti.",
        "args": {},
    },
    {
        "name": "search_remote_models",
        "description": "Cerca modelli GGUF nei repository collegati (Hugging Face) con tok/s stimati.",
        "args": {"query": "testo da cercare", "limit": "numero (default 5)"},
    },
]

_TOOL_BY_NAME = {tool["name"]: tool for tool in TOOL_SPECS}


def tools_prompt_block() -> str:
    lines: list[str] = []
    for tool in TOOL_SPECS:
        args = tool.get("args") or {}
        args_text = ", ".join(f"{key}: {value}" for key, value in args.items()) or "nessuno"
        lines.append(f"- {tool['name']}({args_text}): {tool['description']}")
    return "\n".join(lines)


def build_system_prompt() -> str:
    return SYSTEM_PROMPT.format(tools=tools_prompt_block())


def parse_tool_call(text: str) -> tuple[str, dict[str, Any]] | None:
    """Estrae `{"tool": ..., "args": {...}}` dal testo dell'assistente."""
    if not text:
        return None
    candidates: list[str] = []
    for pattern in (r"```(?:json)?\s*(\{.*?\})\s*```", r"<tool_call>\s*(\{.*?\})\s*</tool_call>"):
        candidates.extend(re.findall(pattern, text, re.DOTALL))
    candidates.append(text.strip())
    for raw in reversed(candidates):
        try:
            data = json.loads(raw)
        except ValueError:
            continue
        if isinstance(data, dict) and isinstance(data.get("tool"), str):
            args = data.get("args") or {}
            if not isinstance(args, dict):
                args = {}
            if data["tool"] not in _TOOL_BY_NAME:
                return None
            return str(data["tool"]), args
    return None


class AgentService:
    """Esegue il loop agentico sull'hub e trasmette gli eventi alla UI."""

    def __init__(self, services: Any) -> None:
        self.services = services
        self.config = services.config

    # -- catalogo -----------------------------------------------------------
    def tool_catalog(self) -> list[dict[str, Any]]:
        return [dict(tool) for tool in TOOL_SPECS]

    def resolve_model(self, model_id: str | None):
        raw = (model_id or "").strip()
        if raw.startswith("meshai/"):
            raw = raw[len("meshai/") :]
        installed = self.services.models.installed()
        for record in installed:
            if record.id == raw:
                return record
        if self.services.engine_info.id == "mock":
            return self.services.models.ensure_demo_model()
        if not raw and installed:
            return installed[0]
        raise MeshError(
            "E_MODEL_NOT_FOUND",
            detail=f"modello richiesto non installato: {model_id!r}",
        )

    # -- loop ---------------------------------------------------------------
    async def stream(
        self,
        *,
        messages: list[dict[str, Any]],
        model_id: str | None = None,
        tools_enabled: bool = True,
        max_steps: int = MAX_STEPS_DEFAULT,
    ) -> AsyncIterator[dict[str, Any]]:
        record = self.resolve_model(model_id)
        simulated = self.services.engine_info.id == "mock"
        yield {
            "type": "start",
            "model": record.id,
            "engine": self.services.engine_info.id,
            "simulated": simulated,
            "tools_enabled": bool(tools_enabled),
            "max_steps": int(max_steps),
            "tool_catalog": self.tool_catalog() if tools_enabled else [],
        }
        job = await self.services.jobs.ensure_job(
            record.id,
            ctx=int(self.config.engine.ctx_default),
            params={"temperature": 0.3, "max_tokens": 768},
        )
        conversation: list[dict[str, Any]] = [{"role": "system", "content": build_system_prompt()}]
        for message in (messages or [])[-MAX_HISTORY_MESSAGES:]:
            role = str(message.get("role") or "user")
            if role not in {"user", "assistant"}:
                continue
            content = str(message.get("content") or "").strip()
            if content:
                conversation.append({"role": role, "content": content})
        if not any(item["role"] == "user" for item in conversation):
            raise MeshError("E_VALIDATION", detail="serve almeno un messaggio utente")
        final_text = ""
        steps = 0
        try:
            for step in range(1, max_steps + 1):
                steps = step
                yield {"type": "step", "step": step, "max_steps": max_steps,
                       "job_id": job.id, "strategy": job.strategy, "nodes": len(job.stages)}
                parts: list[str] = []
                timings: dict[str, Any] = {}
                async for chunk in self.services.jobs.chat(
                    job.id,
                    conversation,
                    {"temperature": 0.3, "max_tokens": 768},
                ):
                    if chunk.done:
                        timings = chunk.timings or {}
                        continue
                    if chunk.text:
                        parts.append(chunk.text)
                        yield {"type": "delta", "step": step, "text": chunk.text}
                text = "".join(parts).strip()
                if timings:
                    yield {
                        "type": "meta",
                        "step": step,
                        "tok_s": timings.get("tok_s"),
                        "ttft_ms": timings.get("ttft_ms"),
                        "source": timings.get("source"),
                    }
                call = parse_tool_call(text) if tools_enabled else None
                if call is None:
                    final_text = text or "(nessuna risposta dal modello)"
                    yield {
                        "type": "final",
                        "text": final_text,
                        "steps": step,
                        "simulated": simulated,
                        "job_id": job.id,
                        "notes": (
                            "motore simulato: la risposta non e' generata da un modello reale"
                            if simulated
                            else ""
                        ),
                    }
                    return
                name, args = call
                yield {"type": "tool_call", "step": step, "name": name, "args": args}
                result, ok = await self._execute_tool(name, args)
                summary = _summarize_tool_result(name, result, ok)
                yield {
                    "type": "tool_result",
                    "step": step,
                    "name": name,
                    "ok": ok,
                    "summary": summary,
                    "result": result,
                }
                conversation.append({"role": "assistant", "content": text})
                conversation.append(
                    {
                        "role": "user",
                        "content": (
                            f"Risultato del tool {name}: "
                            + json.dumps(result, ensure_ascii=False)[:6000]
                            + "\nUsa il risultato. Se non servono altri tool, rispondi "
                            "all'utente in modo naturale senza blocchi JSON."
                        ),
                    }
                )
                yield {"type": "step_end", "step": step}
            yield {
                "type": "final",
                "text": final_text or "Limite di passi dell'agente raggiunto: prova una domanda piu' specifica.",
                "steps": steps,
                "simulated": simulated,
                "job_id": job.id,
                "notes": "limite di passi raggiunto",
            }
        except MeshError as exc:
            yield {
                "type": "error",
                "code": exc.code,
                "message": exc.message(self.config.app.language),
                "remediation": exc.remediation(self.config.app.language),
            }
        except asyncio.CancelledError:  # pragma: no cover - client disconnesso
            raise
        except Exception as exc:  # noqa: BLE001
            logger.exception("agente: errore inatteso")
            yield {
                "type": "error",
                "code": "E_INTERNAL",
                "message": f"errore dell'agente: {exc}"[:300],
                "remediation": "Riprova; se persiste controlla la Diagnosi.",
            }

    # -- tool ---------------------------------------------------------------
    async def _execute_tool(
        self, name: str, args: dict[str, Any]
    ) -> tuple[dict[str, Any], bool]:
        try:
            handler = getattr(self, f"_tool_{name}", None)
            if handler is None:
                return {"error": f"tool sconosciuto: {name}"}, False
            result = await handler(args or {})
            return result, True
        except MeshError as exc:
            return {
                "error": exc.message(self.config.app.language),
                "code": exc.code,
                "remediation": exc.remediation(self.config.app.language),
            }, False
        except Exception as exc:  # noqa: BLE001
            logger.exception("tool %s fallito", name)
            return {"error": str(exc)[:300]}, False

    async def _tool_system_status(self, _args: dict[str, Any]) -> dict[str, Any]:
        services = self.services
        return {
            "version": __import__("meshai").__version__,
            "engine": services.engine_info.model_dump(),
            "platform": services.local_platform().public(self.config.app.language),
            "nodes": {
                "total": len(services.registry.list_nodes()),
                "online": len(services.registry.online_nodes()),
            },
            "models": {
                "installed": [record.id for record in services.models.installed()],
                "catalog": len(services.models.catalog()),
                "models_dir": str(services.models.models_dir),
            },
            "setup": services.setup_summary(),
        }

    async def _tool_engine_status(self, _args: dict[str, Any]) -> dict[str, Any]:
        view = self.services.engine_view()
        return {
            "installed_version": view.get("installed_version"),
            "latest_version": view.get("latest_version"),
            "update_available": view.get("update_available"),
            "channel": view.get("channel"),
            "state": view.get("state"),
            "notes": view.get("notes"),
            "engine": view.get("engine"),
        }

    async def _tool_list_models(self, _args: dict[str, Any]) -> dict[str, Any]:
        services = self.services
        installed = [
            {
                "id": record.id,
                "name": record.name,
                "quant": record.quant,
                "bytes": record.bytes,
                "license": record.license,
                "file_ok": services.models.file_ok(record),
            }
            for record in services.models.installed()
        ]
        catalog = [
            {"id": entry.id, "name": entry.name, "bytes": entry.bytes, "quant": entry.quant}
            for entry in services.models.catalog()
        ]
        return {"installed": installed, "catalog": catalog[:24]}

    async def _tool_recommend_models(self, args: dict[str, Any]) -> dict[str, Any]:
        class_id = str(args.get("class_id") or "local")
        limit = int(args.get("limit") or 4)
        view = self.services.recommended_models(class_id=class_id, limit=min(max(limit, 1), 10))
        return {
            "profile": view.get("profile"),
            "class_id": view.get("class_id"),
            "models": [
                {
                    "id": item.get("id") or f"{item.get('repo_id')}/{item.get('file')}",
                    "bytes": item.get("bytes"),
                    "quant": item.get("quant"),
                    "tok_s": item.get("tok_s"),
                    "tok_s_source": item.get("estimate_source") or item.get("source"),
                    "recommended": item.get("recommended"),
                    "reason": item.get("reason"),
                }
                for item in view.get("models") or []
            ],
        }

    async def _tool_list_nodes(self, _args: dict[str, Any]) -> dict[str, Any]:
        from .registry import node_view

        views = [node_view(node) for node in self.services.registry.list_nodes()]
        return {
            "nodes": [
                {
                    "id": view.get("id"),
                    "name": view.get("name"),
                    "status": view.get("status"),
                    "local": view.get("is_local"),
                    "os": view.get("os"),
                    "arch": view.get("arch"),
                    "cpu": (view.get("cpu") or {}).get("model"),
                    "ram_free_gb": (view.get("cpu") or {}).get("ram_free_gb"),
                    "gpus": view.get("gpus"),
                    "rtt_ms": view.get("rtt_ms"),
                }
                for view in views
            ]
        }

    async def _tool_plan_model(self, args: dict[str, Any]) -> dict[str, Any]:
        model_id = str(args.get("model_id") or "").strip()
        if not model_id:
            raise MeshError("E_VALIDATION", detail="model_id obbligatorio per plan_model")
        record = self.services.models.get(model_id)
        options = PlannerOptions(
            ctx=int(self.config.engine.ctx_default),
            margin=self.config.engine.margin_vram,
            overhead_ratio=self.config.engine.overhead_ratio,
            privacy="lan",
        )
        decision = plan_topology(record, self.services.registry.list_nodes(), options)
        return {
            "model_id": record.id,
            "strategy": decision.strategy,
            "ok": decision.ok,
            "stages": [stage.model_dump() for stage in decision.stages],
            "explanation": decision.explanation,
            "warnings": decision.warnings,
            "discarded": [item.model_dump() for item in decision.discarded],
        }

    async def _tool_diagnose(self, _args: dict[str, Any]) -> dict[str, Any]:
        diag = await self.services.diag()
        checks = diag.get("checks") or []
        return {
            "ok": diag.get("ok"),
            "checks": [
                {
                    "title": check.get("title"),
                    "status": check.get("status"),
                    "detail": check.get("detail"),
                    "remediation": check.get("remediation"),
                }
                for check in checks
            ],
        }

    async def _tool_search_remote_models(self, args: dict[str, Any]) -> dict[str, Any]:
        query = str(args.get("query") or "").strip()
        limit = int(args.get("limit") or 5)
        view = self.services.remote_models_view(query=query or None, limit=min(max(limit * 4, 8), 40))
        models = view.get("models") or []
        return {
            "profile": view.get("profile"),
            "count": len(models),
            "models": [
                {
                    "repo_id": item.get("repo_id"),
                    "file": item.get("file"),
                    "bytes": item.get("bytes"),
                    "quant": item.get("quant"),
                    "license": item.get("license"),
                    "tok_s": item.get("tok_s"),
                    "url": item.get("url"),
                }
                for item in models[: min(max(limit, 1), 10)]
            ],
        }


def _summarize_tool_result(name: str, result: dict[str, Any], ok: bool) -> str:
    if not ok:
        return f"{name}: errore — {result.get('error') or result.get('code') or 'sconosciuto'}"
    if name == "system_status":
        return (
            f"v{result.get('version')} · motore {result.get('engine', {}).get('id')} · "
            f"nodi {result.get('nodes', {}).get('online')}/{result.get('nodes', {}).get('total')} · "
            f"modelli installati {len(result.get('models', {}).get('installed') or [])}"
        )
    if name == "list_models":
        return f"{len(result.get('installed') or [])} installati, {len(result.get('catalog') or [])} in catalogo"
    if name == "recommend_models":
        models = result.get("models") or []
        return f"{len(models)} suggerimenti per {result.get('class_id')}"
    if name == "list_nodes":
        return f"{len(result.get('nodes') or [])} nodi"
    if name == "plan_model":
        return f"strategia {result.get('strategy')} · ok={result.get('ok')}"
    if name == "diagnose":
        checks = result.get("checks") or []
        warnings = len([item for item in checks if item.get("status") in {"warn", "error"}])
        return f"{len(checks)} controlli · {warnings} avvisi/errori"
    if name == "engine_status":
        return (
            f"motore {result.get('installed_version') or 'assente'} · "
            f"aggiornamento={'si' if result.get('update_available') else 'no'}"
        )
    if name == "search_remote_models":
        return f"{result.get('count')} file GGUF trovati in cache"
    return "ok"
