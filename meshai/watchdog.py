"""Watchdog: heartbeat, nodi persi, lease e cleanup (cap. 14, 17.1).

Ogni `interval` secondi:
* marca `offline` i nodi senza heartbeat oltre `node_timeout_s` (rilevamento <= 30 s);
* attiva il **degrado dichiarato** dei job che usavano quei nodi;
* libera le prenotazioni scadute;
* applica (di rado) la retention del DB.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from .config import Config
from .db import Database, utcnow_iso
from .errors import MeshError
from .jobs import JobManager
from .registry import NodeRegistry

logger = logging.getLogger("meshai.watchdog")


class Watchdog:
    def __init__(
        self,
        config: Config,
        db: Database,
        registry: NodeRegistry,
        jobs: JobManager,
        *,
        interval_s: float | None = None,
    ) -> None:
        self.config = config
        self.db = db
        self.registry = registry
        self.jobs = jobs
        self.interval_s = float(
            interval_s if interval_s is not None else max(1.0, config.network.node_timeout_s / 3)
        )
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self.last_tick: str | None = None
        self.last_lost: list[str] = []
        self.ticks = 0

    # -- ciclo di vita --------------------------------------------------------
    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stop.clear()
            self._task = asyncio.create_task(self._loop(), name="meshai-watchdog")

    async def stop(self) -> None:
        self._stop.set()
        if self._task is not None:
            try:
                await asyncio.wait_for(self._task, timeout=5)
            except (asyncio.TimeoutError, asyncio.CancelledError):  # pragma: no cover
                self._task.cancel()
            self._task = None

    async def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                await self.tick()
            except asyncio.CancelledError:  # pragma: no cover
                raise
            except Exception:  # pragma: no cover - il watchdog non deve morire
                logger.exception("errore nel watchdog")
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.interval_s)
            except asyncio.TimeoutError:
                continue

    # -- singolo giro ---------------------------------------------------------
    async def tick(self) -> dict[str, Any]:
        self.ticks += 1
        self.last_tick = utcnow_iso()
        lost = self.registry.sweep(timeout_s=self.config.network.node_timeout_s)
        affected: list[str] = []
        for node in lost:
            try:
                affected.extend(await self.jobs.handle_node_lost(node.id))
            except MeshError:  # pragma: no cover - best effort
                logger.exception("degrado fallito per nodo %s", node.id)
        self.last_lost = [node.id for node in lost]
        released = self._release_expired_reservations()
        if self.ticks % 600 == 0:  # ogni ~20 minuti con interval=2s
            self._retention()
        return {
            "lost": self.last_lost,
            "jobs_affected": affected,
            "reservations_released": released,
            "at": self.last_tick,
        }

    def _release_expired_reservations(self) -> int:
        rows = self.db.query(
            "SELECT id FROM reservations WHERE status='held' AND expires_at < ?",
            (utcnow_iso(),),
        )
        for row in rows:
            self.db.execute(
                "UPDATE reservations SET status='released' WHERE id=?", (row["id"],)
            )
        return len(rows)

    def _retention(self) -> None:
        try:
            self.db.cleanup_retention(
                keep_jobs_days=self.config.storage.keep_jobs_days,
                keep_logs_days=self.config.storage.keep_logs_days,
            )
        except Exception:  # pragma: no cover
            logger.exception("retention fallita")

    # -- stato ----------------------------------------------------------------
    def status(self) -> dict[str, Any]:
        return {
            "running": bool(self._task and not self._task.done()),
            "interval_s": self.interval_s,
            "ticks": self.ticks,
            "last_tick": self.last_tick,
            "last_lost": self.last_lost,
            "node_timeout_s": self.config.network.node_timeout_s,
        }
