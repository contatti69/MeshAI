"""Control plane HTTP/JSON: hub<->nodo con token PSK (cap. 8.3).

Il control plane **non trasporta mai l'inferenza**: solo registrazione, heartbeat,
allocazione, preparazione, stato e stop. Il data plane e' del motore (llama.cpp
RPC) e non passa da qui.

Errori remoti tipizzati: il corpo `{"error":{"code":"E_..."}}` viene riconvertito
in `MeshError` con lo stesso codice, senza perdere il rimedio.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any

import httpx

from .errors import MeshError


def _client(timeout: float) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=httpx.Timeout(connect=5.0, read=timeout, write=timeout, pool=timeout)
    )


def error_from_response(response: httpx.Response) -> MeshError:
    """Mappa una risposta HTTP di errore in `MeshError` con codice stabile."""
    code = "E_INTERNAL"
    detail = f"HTTP {response.status_code}"
    try:
        payload = response.json()
        error = payload.get("error") or {}
        if isinstance(error, dict) and error.get("code"):
            code = str(error["code"])
            detail = str(error.get("message") or detail)
    except (ValueError, AttributeError):
        text = response.text[:300]
        if text:
            detail = f"HTTP {response.status_code}: {text}"
    if code not in _KNOWN_CODES:
        code = "E_INTERNAL"
    return MeshError(code, detail=detail)


def _known_codes() -> set[str]:
    from .errors import ERRORS

    return set(ERRORS)


_KNOWN_CODES = _known_codes()


@dataclass
class NodeEndpoint:
    """Come l'hub raggiunge un nodo (HTTP 8790)."""

    node_id: str
    host: str
    port: int
    psk: str
    timeout: float = 20.0

    @property
    def base_url(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"http://{host}:{int(self.port)}"


class NodeClient:
    """Client del control plane hub->nodo."""

    def __init__(self, endpoint: NodeEndpoint) -> None:
        self.endpoint = endpoint

    async def _request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        url = f"{self.endpoint.base_url}{path}"
        headers = {"Authorization": f"Bearer {self.endpoint.psk}"}
        last_error: Exception | None = None
        attempts = 2
        for attempt in range(attempts):
            try:
                async with _client(timeout or self.endpoint.timeout) as client:
                    response = await client.request(
                        method, url, json=payload, headers=headers
                    )
                if response.status_code >= 400:
                    raise error_from_response(response)
                if not response.content:
                    return {}
                return response.json()
            except MeshError:
                raise
            except httpx.TimeoutException as exc:
                last_error = exc
                if attempt + 1 < attempts:
                    await asyncio.sleep(0.2)
                    continue
                raise MeshError(
                    "E_TIMEOUT",
                    detail=f"nodo {self.endpoint.node_id} non risponde entro il timeout",
                ) from exc
            except httpx.HTTPError as exc:
                last_error = exc
                if attempt + 1 < attempts:
                    await asyncio.sleep(0.2)
                    continue
                raise MeshError(
                    "E_NODE_OFFLINE",
                    detail=f"nodo {self.endpoint.node_id} non raggiungibile: {exc}",
                ) from exc
        raise MeshError("E_NODE_OFFLINE", detail=str(last_error or "errore sconosciuto"))

    # -- API del nodo ---------------------------------------------------------
    async def health(self) -> dict[str, Any]:
        async with _client(5.0) as client:
            try:
                response = await client.get(f"{self.endpoint.base_url}/node/health")
                if response.status_code != 200:
                    raise error_from_response(response)
                return response.json()
            except httpx.HTTPError as exc:
                raise MeshError("E_NODE_OFFLINE", detail=str(exc)) from exc

    async def manifest(self) -> dict[str, Any]:
        return await self._request("GET", "/node/manifest")

    async def prepare(self, payload: dict[str, Any], *, timeout: float = 120.0) -> dict[str, Any]:
        return await self._request("POST", "/node/prepare", payload, timeout=timeout)

    async def stop(self, job_id: str, *, force: bool = False) -> dict[str, Any]:
        return await self._request(
            "POST", "/node/stop", {"job_id": job_id, "force": force}, timeout=15.0
        )

    async def release(self, job_id: str) -> dict[str, Any]:
        return await self._request("POST", "/node/release", {"job_id": job_id}, timeout=10.0)

    async def renew_lease(self, job_id: str, lease_s: int = 60) -> dict[str, Any]:
        return await self._request(
            "POST", "/node/lease", {"job_id": job_id, "lease_s": lease_s}, timeout=10.0
        )

    async def metrics(self) -> dict[str, Any]:
        return await self._request("GET", "/node/metrics")

    async def measure_rtt(self, samples: int = 3) -> float | None:
        """RTT misurato verso il nodo (media di `samples` richieste `/node/health`)."""
        values: list[float] = []
        async with _client(5.0) as client:
            for _ in range(max(1, samples)):
                start = time.perf_counter()
                try:
                    response = await client.get(f"{self.endpoint.base_url}/node/health")
                    if response.status_code != 200:
                        return None
                except httpx.HTTPError:
                    return None
                values.append((time.perf_counter() - start) * 1000)
        return round(sum(values) / len(values), 2) if values else None

    async def measure_throughput_mbps(self, payload_bytes: int = 1024 * 1024) -> float | None:
        """Throughput misurato scaricando `payload_bytes` dal nodo (probe 1 MiB)."""
        url = f"{self.endpoint.base_url}/node/probe?bytes={int(payload_bytes)}"
        headers = {"Authorization": f"Bearer {self.endpoint.psk}"}
        start = time.perf_counter()
        received = 0
        try:
            async with _client(30.0) as client:
                async with client.stream("GET", url, headers=headers) as response:
                    if response.status_code != 200:
                        return None
                    async for chunk in response.aiter_bytes(64 * 1024):
                        received += len(chunk)
        except httpx.HTTPError:
            return None
        elapsed = max(time.perf_counter() - start, 1e-6)
        return round((received * 8) / elapsed / 1e6, 2) if received else None


class HubControlClient:
    """Client del control plane nodo->hub (pairing, heartbeat)."""

    def __init__(self, base_url: str, *, timeout: float = 15.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    async def pair(
        self,
        code: str,
        manifest: dict[str, Any] | None = None,
        *,
        node_id: str | None = None,
        name: str = "",
    ) -> dict[str, Any]:
        payload = {"code": code, "manifest": manifest, "node_id": node_id, "name": name}
        return await self._request("POST", "/cp/node/hello", payload, auth=None)

    async def auto_pair(
        self,
        manifest: dict[str, Any] | None = None,
        *,
        node_id: str | None = None,
        name: str = "",
    ) -> dict[str, Any]:
        """Accoppiamento automatico locale: nessun codice, l'hub decide dal client."""
        payload = {"auto": True, "manifest": manifest, "node_id": node_id, "name": name}
        return await self._request("POST", "/cp/node/hello", payload, auth=None)

    async def heartbeat(self, node_id: str, psk: str, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request(
            "POST", "/cp/node/heartbeat", {"node_id": node_id, **payload}, auth=psk
        )

    async def hello(self, node_id: str, psk: str) -> dict[str, Any]:
        return await self._request(
            "POST", "/cp/node/manifest", {"node_id": node_id}, auth=psk
        )

    async def _request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any],
        *,
        auth: str | None,
    ) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {auth}"} if auth else {}
        try:
            async with _client(self.timeout) as client:
                response = await client.request(
                    method, f"{self.base_url}{path}", json=payload, headers=headers
                )
        except httpx.TimeoutException as exc:
            raise MeshError("E_TIMEOUT", detail=f"hub non raggiungibile: {exc}") from exc
        except httpx.HTTPError as exc:
            raise MeshError("E_HUB_OFFLINE", detail=f"hub non raggiungibile: {exc}") from exc
        if response.status_code >= 400:
            raise error_from_response(response)
        return response.json() if response.content else {}
