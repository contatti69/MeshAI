"""Segreti locali: chiave di cifratura a riposo e PSK dei nodi (cap. 13.2).

La chiave locale e' generata al primo avvio e salvata con permessi `0600`
(`<data>/secret.key`). Le PSK di accoppiamento sono cifrate nel DB con Fernet
(AES-128-CBC + HMAC) e non appaiono mai in chiaro in config, log o report.

Su Windows i permessi POSIX non si applicano, ma il file resta nella cartella
dell'utente (`%LOCALAPPDATA%\\MeshAI`); non viene mai scritto fuori da li'.
"""

from __future__ import annotations

import base64
import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from .errors import MeshError
from .paths import atomic_write_bytes, resolve_paths


class SecretStore:
    """Cifratura simmetrica locale per segreti a riposo."""

    def __init__(self, key_file: Path | None = None) -> None:
        self.key_file = key_file or resolve_paths().secret_file
        self._fernet: Fernet | None = None

    # -- chiave --------------------------------------------------------------
    def _load_or_create_key(self) -> bytes:
        if self.key_file.exists():
            raw = self.key_file.read_bytes().strip()
            if not raw:
                raise MeshError(
                    "E_INTERNAL",
                    detail=f"file chiave vuoto: {self.key_file}",
                )
            return raw
        key = Fernet.generate_key()
        atomic_write_bytes(self.key_file, key, private=True)
        return key

    @property
    def fernet(self) -> Fernet:
        if self._fernet is None:
            try:
                self._fernet = Fernet(self._load_or_create_key())
            except (ValueError, TypeError) as exc:
                raise MeshError(
                    "E_INTERNAL",
                    detail=(
                        f"chiave locale non valida in {self.key_file}: {exc}. "
                        "Rimuovi il file e riavvia MeshAI (i nodi andranno riaccoppiati)."
                    ),
                ) from exc
        return self._fernet

    # -- API -----------------------------------------------------------------
    def encrypt(self, plaintext: str) -> str:
        return self.fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")

    def decrypt(self, token: str) -> str:
        try:
            return self.fernet.decrypt(token.encode("ascii")).decode("utf-8")
        except (InvalidToken, ValueError) as exc:
            raise MeshError(
                "E_INTERNAL",
                detail="impossibile decifrare un segreto locale: chiave cambiata?",
            ) from exc

    def fingerprint(self, secret: str) -> str:
        """Impronta non reversibile (prime 16 cifre esadecimali di HMAC)."""
        import hashlib
        import hmac

        key = self._load_or_create_key()
        digest = hmac.new(base64.urlsafe_b64decode(key), secret.encode(), hashlib.sha256)
        return digest.hexdigest()[:16]


def new_psk() -> str:
    """Genera una PSK di 32 byte (64 caratteri esadecimali)."""
    return os.urandom(32).hex()
