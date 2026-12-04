"""Download con ripresa (Range), verifica sha256 e progresso (cap. 7.2).

Usato sia dal catalogo modelli sia dagli engine pack. Nessun file parziale viene
tenuto come valido: alla fine si verifica lo sha256 e, se non coincide, il file
viene rimosso con `E_CHECKSUM_MISMATCH`.
"""

from __future__ import annotations

import hashlib
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

import httpx

from .errors import MeshError

CHUNK_SIZE = 1024 * 1024


@dataclass
class Progress:
    total_bytes: int | None = None
    done_bytes: int = 0
    started_at: float = field(default_factory=time.monotonic)
    cancelled: bool = False
    error: str | None = None

    @property
    def fraction(self) -> float | None:
        if not self.total_bytes:
            return None
        return round(min(self.done_bytes / self.total_bytes, 1.0), 4)

    @property
    def speed_bps(self) -> float | None:
        elapsed = time.monotonic() - self.started_at
        if elapsed <= 0:
            return None
        return round(self.done_bytes / elapsed, 1)

    @property
    def eta_s(self) -> float | None:
        if not self.total_bytes or not self.speed_bps:
            return None
        remaining = max(self.total_bytes - self.done_bytes, 0)
        return round(remaining / self.speed_bps, 1)

    def as_dict(self) -> dict:
        return {
            "done_bytes": self.done_bytes,
            "total_bytes": self.total_bytes,
            "fraction": self.fraction,
            "speed_bps": self.speed_bps,
            "eta_s": self.eta_s,
            "cancelled": self.cancelled,
            "error": self.error,
        }


def download_with_resume(
    url: str,
    destination: Path,
    *,
    expected_sha256: str | None = None,
    progress: Progress | None = None,
    cancel: threading.Event | None = None,
    progress_cb: Callable[[Progress], None] | None = None,
    timeout: float = 60.0,
) -> Progress:
    """Scarica `url` in `destination` riprendendo se il file parziale esiste.

    Il file parziale e' `destination.part`; al termine viene rinominato solo se
    lo sha256 corrisponde (o se non e' richiesta la verifica).
    """
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_suffix(destination.suffix + ".part")
    progress = progress or Progress()
    hasher = hashlib.sha256()
    # se riprendiamo, dobbiamo ricalcolare l'hash della parte gia' presente
    existing = partial.stat().st_size if partial.exists() else 0
    if existing:
        with partial.open("rb") as handle:
            for block in iter(lambda: handle.read(CHUNK_SIZE), b""):
                hasher.update(block)
        progress.done_bytes = existing
    headers = {"Range": f"bytes={existing}-"} if existing else {}

    try:
        with httpx.Client(
            follow_redirects=True,
            timeout=httpx.Timeout(connect=15.0, read=timeout, write=timeout, pool=timeout),
        ) as client:
            with client.stream("GET", url, headers=headers) as response:
                if response.status_code == 416 and existing:
                    # gia' completo: verifica e chiudi
                    response.read()
                elif response.status_code not in (200, 206):
                    raise MeshError(
                        "E_DOWNLOAD_FAILED",
                        detail=f"HTTP {response.status_code} per {url}",
                    )
                else:
                    total_header = response.headers.get("content-length")
                    if existing and response.status_code == 206:
                        progress.total_bytes = existing + int(total_header or 0)
                    elif total_header:
                        progress.total_bytes = int(total_header)
                    else:
                        progress.total_bytes = None
                    mode = "ab" if (existing and response.status_code == 206) else "wb"
                    with partial.open(mode) as handle:
                        for chunk in response.iter_bytes(CHUNK_SIZE):
                            if cancel is not None and cancel.is_set():
                                progress.cancelled = True
                                raise MeshError(
                                    "E_DOWNLOAD_FAILED", detail="download annullato dall'utente"
                                )
                            handle.write(chunk)
                            hasher.update(chunk)
                            progress.done_bytes += len(chunk)
                            if progress_cb is not None:
                                progress_cb(progress)
    except MeshError:
        raise
    except (httpx.HTTPError, OSError) as exc:
        raise MeshError(
            "E_DOWNLOAD_FAILED",
            detail=f"errore di rete durante il download: {exc}",
        ) from exc

    if expected_sha256:
        actual = hasher.hexdigest()
        if actual.lower() != expected_sha256.lower():
            try:
                partial.unlink(missing_ok=True)
            except OSError:  # pragma: no cover
                pass
            raise MeshError(
                "E_CHECKSUM_MISMATCH",
                detail=f"atteso {expected_sha256}, ottenuto {actual}",
            )
    partial.replace(destination)
    return progress


def remote_sha256(url: str, *, timeout: float = 15.0) -> str | None:
    """Prova a ottenere lo sha256 ufficiale remoto (Hugging Face LFS o ETag).

    Se non e' ricavabile, ritorna `None`: il chiamante deve rifiutare il download
    con `E_CHECKSUM_UNAVAILABLE` invece di fidarsi di un hash inventato.
    """
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if host.endswith("huggingface.co") or host.endswith("hf.co"):
        sha = _hf_sha256(parsed.path, timeout=timeout)
        if sha:
            return sha
    try:
        with httpx.Client(follow_redirects=True, timeout=timeout) as client:
            response = client.head(url)
        etag = response.headers.get("x-linked-etag") or response.headers.get("etag")
        if etag:
            candidate = etag.strip('"').split("-")[0]
            if len(candidate) == 64 and all(ch in "0123456789abcdef" for ch in candidate.lower()):
                return candidate.lower()
    except httpx.HTTPError:  # pragma: no cover
        return None
    return None


def _hf_sha256(path: str, *, timeout: float = 15.0) -> str | None:
    """/org/repo/resolve/main/file -> sha256 LFS via API Hugging Face."""
    parts = [part for part in path.split("/") if part]
    if len(parts) < 5 or parts[2] != "resolve":
        return None
    repo = f"{parts[0]}/{parts[1]}"
    revision = parts[3]
    file_path = "/".join(parts[4:])
    api = f"https://huggingface.co/api/models/{repo}/tree/{revision}?recursive=true"
    try:
        with httpx.Client(follow_redirects=True, timeout=timeout) as client:
            response = client.get(api)
        if response.status_code != 200:
            return None
        for entry in response.json():
            if entry.get("path") != file_path:
                continue
            lfs = entry.get("lfs") or {}
            oid = lfs.get("oid") or lfs.get("sha256")
            if oid and len(oid) == 64:
                return oid.lower()
    except (httpx.HTTPError, ValueError):  # pragma: no cover
        return None
    return None
