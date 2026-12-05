"""Registro dei nodi dell'hub: stato runtime, heartbeat, endpoint (cap. 8).

Il DB e' la fonte persistente; questo registro tiene lo stato vivo (ultimo
heartbeat, RTT misurato, risorse aggiornate) e fornisce gli `NodeEndpoint` per il
control plane. Un nodo `pending` non riceve job; `revoked` non e' piu' contattabile.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from .db import Database, utcnow_iso
from .errors import MeshError
from .models import (
    GpuInfo,
    NetworkInfo,
    NodeManifest,
    NodeRecord,
    NodeResources,
)
from .pairing import PairingManager, node_from_row
from .transport import NodeEndpoint


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:  # pragma: no cover
        return None


class NodeRegistry:
    def __init__(self, db: Database, pairing: PairingManager) -> None:
        self.db = db
        self.pairing = pairing
        self._rtt: dict[str, float | None] = {}
        self._mbps: dict[str, float | None] = {}

    # -- lettura -------------------------------------------------------------
    def list_nodes(self) -> list[NodeRecord]:
        rows = self.db.query("SELECT * FROM nodes ORDER BY created_at")
        return [self._decorate(node_from_row(row)) for row in rows]

    def get(self, node_id: str) -> NodeRecord:
        row = self.db.query_one("SELECT * FROM nodes WHERE id=?", (node_id,))
        if row is None:
            raise MeshError("E_NODE_NOT_FOUND")
        return self._decorate(node_from_row(row))

    def _decorate(self, node: NodeRecord) -> NodeRecord:
        if node.id.startswith("local"):
            node.is_local = True
        node.rtt_ms = self._rtt.get(node.id)
        if node.manifest is not None:
            node.manifest.network.rtt_ms = self._rtt.get(node.id)
            node.manifest.network.mbps = self._mbps.get(node.id)
        return node

    def ensure_local_node(self, manifest: NodeManifest) -> NodeRecord:
        """Registra/aggiorna il nodo locale dell'hub (hub = nodo per default)."""
        now = utcnow_iso()
        row = self.db.query_one("SELECT id FROM nodes WHERE id=?", (manifest.node_id,))
        if row is None:
            self.db.execute(
                "INSERT INTO nodes(id, name, os, arch, psk_fingerprint, status, "
                "sovereignty, limits_json, manifest_json, last_seen, approved_at, created_at) "
                "VALUES(?,?,?,?,NULL,'online',?,?,?,?,?,?)",
                (
                    manifest.node_id,
                    manifest.name,
                    manifest.os,
                    manifest.arch,
                    manifest.sovereignty,
                    json.dumps(manifest.limits.model_dump()),
                    manifest.model_dump_json(),
                    now,
                    now,
                    now,
                ),
            )
        else:
            self.db.execute(
                "UPDATE nodes SET name=?, os=?, arch=?, status='online', sovereignty=?, "
                "limits_json=?, manifest_json=?, last_seen=?, approved_at=COALESCE(approved_at, ?) "
                "WHERE id=?",
                (
                    manifest.name,
                    manifest.os,
                    manifest.arch,
                    manifest.sovereignty,
                    json.dumps(manifest.limits.model_dump()),
                    manifest.model_dump_json(),
                    now,
                    now,
                    manifest.node_id,
                ),
            )
        self.db.add_event(
            "local_node_ready",
            {"node_id": manifest.node_id, "engine": manifest.engine.id},
        )
        return self.get(manifest.node_id)

    def online_nodes(self) -> list[NodeRecord]:
        return [node for node in self.list_nodes() if node.status == "online"]

    def usable_nodes(self) -> list[NodeRecord]:
        return [node for node in self.list_nodes() if node.is_usable()]

    def count_by_status(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for node in self.list_nodes():
            counts[node.status] = counts.get(node.status, 0) + 1
        return counts

    # -- scrittura -----------------------------------------------------------
    def approve(self, node_id: str) -> NodeRecord:
        node = self.pairing.approve(node_id)
        return self._decorate(node)

    def revoke(self, node_id: str) -> NodeRecord:
        node = self.pairing.revoke(node_id)
        self._rtt.pop(node_id, None)
        self._mbps.pop(node_id, None)
        return self._decorate(node)

    def set_sovereignty(self, node_id: str, sovereignty: str) -> NodeRecord:
        if sovereignty not in ("open", "closed"):
            raise MeshError("E_VALIDATION", detail="sovereignty deve essere open|closed")
        self.get(node_id)
        self.db.execute("UPDATE nodes SET sovereignty=? WHERE id=?", (sovereignty, node_id))
        self.db.add_event("node_sovereignty", {"node_id": node_id, "value": sovereignty})
        return self.get(node_id)

    def touch(self, node_id: str, resources: NodeResources | None = None) -> NodeRecord:
        """Aggiorna last_seen e risorse di un nodo online (heartbeat)."""
        self.db.execute(
            "UPDATE nodes SET last_seen=?, status=CASE WHEN status='pending' THEN 'pending' "
            "WHEN status='revoked' THEN 'revoked' ELSE 'online' END WHERE id=?",
            (utcnow_iso(), node_id),
        )
        if resources is not None:
            self._merge_resources(node_id, resources)
        return self.get(node_id)

    def _merge_resources(self, node_id: str, resources: NodeResources) -> None:
        row = self.db.query_one("SELECT manifest_json FROM nodes WHERE id=?", (node_id,))
        if row is None:
            return
        try:
            manifest = NodeManifest.model_validate_json(row["manifest_json"] or "{}")
        except ValueError:
            return
        if resources.gpus:
            manifest.gpus = [
                GpuInfo.model_validate(gpu.model_dump()) for gpu in resources.gpus
            ]
        if resources.ram_free_gb is not None:
            manifest.cpu.ram_free_gb = resources.ram_free_gb
        if resources.disk_free_gb is not None:
            manifest.disk.models_free_gb = resources.disk_free_gb
        if resources.network is not None:
            network: NetworkInfo = resources.network
            manifest.network.rtt_ms = network.rtt_ms or manifest.network.rtt_ms
            manifest.network.mbps = network.mbps or manifest.network.mbps
        self.db.execute(
            "UPDATE nodes SET manifest_json=? WHERE id=?",
            (manifest.model_dump_json(), node_id),
        )

    def set_measured_network(
        self, node_id: str, *, rtt_ms: float | None, mbps: float | None = None
    ) -> None:
        self._rtt[node_id] = rtt_ms
        self._mbps[node_id] = mbps

    def set_name(self, node_id: str, name: str) -> NodeRecord:
        self.get(node_id)
        self.db.execute("UPDATE nodes SET name=? WHERE id=?", (name[:120], node_id))
        return self.get(node_id)

    def set_app_version(self, node_id: str, version: str) -> None:
        """Aggiorna la versione dichiarata dal nodo (heartbeat), senza toccare il resto."""
        value = str(version or "").strip()[:40]
        if not value:
            return
        row = self.db.query_one("SELECT manifest_json FROM nodes WHERE id=?", (node_id,))
        if row is None:
            return
        try:
            manifest = NodeManifest.model_validate_json(row["manifest_json"] or "{}")
        except ValueError:  # pragma: no cover - manifest corrotto
            return
        if manifest.app_version == value:
            return
        manifest.app_version = value
        self.db.execute(
            "UPDATE nodes SET manifest_json=? WHERE id=?",
            (manifest.model_dump_json(), node_id),
        )

    # -- timeout e riconciliazione -------------------------------------------
    def sweep(self, timeout_s: int = 15) -> list[NodeRecord]:
        """Marca offline i nodi online senza heartbeat entro `timeout_s`."""
        cutoff = _now() - timedelta(seconds=int(timeout_s))
        lost: list[NodeRecord] = []
        for node in self.list_nodes():
            if node.status != "online" or node.is_local:
                continue
            seen = _parse_iso(node.last_seen)
            if seen is None or seen < cutoff:
                self.db.execute("UPDATE nodes SET status='offline' WHERE id=?", (node.id,))
                self.db.add_event("node_lost", {"node_id": node.id}, actor="watchdog")
                lost.append(self.get(node.id))
        return lost

    def mark_all_offline_on_startup(self) -> int:
        """All'avvio nessun nodo remoto e' ancora vivo: si riparte da offline."""
        rows = self.db.query(
            "SELECT id FROM nodes WHERE status='online' AND id NOT IN "
            "(SELECT id FROM nodes WHERE id LIKE 'local%')"
        )
        count = 0
        for row in rows:
            self.db.execute(
                "UPDATE nodes SET status='offline' WHERE id=?", (row["id"],)
            )
            count += 1
        return count

    # -- endpoint ------------------------------------------------------------
    def endpoint_for(self, node: NodeRecord) -> NodeEndpoint:
        """Endpoint HTTP del nodo per il control plane."""
        if node.manifest is None:
            raise MeshError("E_NODE_OFFLINE", detail=f"manifest assente per {node.id}")
        host = node.manifest.network.private_ip
        port = node.manifest.http_port
        if not host or not port:
            raise MeshError(
                "E_NODE_OFFLINE",
                detail=f"nodo {node.id} non ha dichiarato host/porta HTTP",
            )
        return NodeEndpoint(
            node_id=node.id,
            host=host,
            port=int(port),
            psk=self.pairing.get_psk(node.id),
        )

    def snapshot(self) -> list[dict[str, Any]]:
        """Vista serializzabile dei nodi per API/GUI."""
        return [node_view(node) for node in self.list_nodes()]


def node_view(node: NodeRecord) -> dict[str, Any]:
    manifest = node.manifest
    view: dict[str, Any] = {
        "id": node.id,
        "name": node.name or node.id,
        "os": node.os,
        "arch": node.arch,
        "status": node.status,
        "sovereignty": node.sovereignty,
        "approved": node.status in ("online", "offline", "closed"),
        "is_local": node.is_local,
        "last_seen": node.last_seen,
        "rtt_ms": node.rtt_ms,
        "created_at": node.created_at,
        "limits": node.limits.model_dump(),
        "engine": None,
        "gpus": [],
        "cpu": None,
        "ram_free_gb": None,
        "network": None,
    }
    if manifest is not None:
        view.update(
            {
                "app_version": manifest.app_version,
                "engine": manifest.engine.model_dump(),
                "gpus": [gpu.model_dump() for gpu in manifest.gpus],
                "cpu": manifest.cpu.model_dump(),
                "ram_free_gb": manifest.cpu.ram_free_gb,
                "score_hint": manifest.score_hint,
                "network": manifest.network.model_dump(),
                "rpc_transport": manifest.rpc_transport,
            }
        )
        view["vram_free_gb"] = round(sum(g.vram_free_gb or 0 for g in manifest.gpus), 3)
        view["vram_total_gb"] = round(sum(g.vram_total_gb or 0 for g in manifest.gpus), 3)
    return view


def encode_limits(limits) -> str:
    return json.dumps(limits.model_dump() if hasattr(limits, "model_dump") else limits)
