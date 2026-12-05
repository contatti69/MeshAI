"""Logging strutturato JSON lines con rotazione e redazione dei segreti (cap. 12.2/13.2).

Ogni riga e' un oggetto JSON con `ts`, `level`, `component`, `message` e campi
contestuali (`job_id`, `node_id`, `event`). PSK, token e header Authorization
sono redatti prima della scrittura: nessun segreto nei log.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from .paths import Paths

SENSITIVE_PATTERNS = (
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{8,}"),
    re.compile(r"(?i)(psk[\"'=:\s]+)[0-9a-f]{32,}"),
    re.compile(r"(?i)(api[_-]?key[\"'=:\s]+)[A-Za-z0-9._\-]{8,}"),
    re.compile(r"(?i)(token[\"'=:\s]+)[A-Za-z0-9._\-]{16,}"),
)

_MAX_FIELD = 400


def redact(text: str) -> str:
    """Rimuove i segreti da un testo destinato ai log/report."""
    result = text
    for pattern in SENSITIVE_PATTERNS:
        result = pattern.sub(r"\1***", result)
    return result


class JsonLineFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "component": getattr(record, "component", record.name),
            "message": redact(record.getMessage()),
        }
        for key in ("job_id", "node_id", "event", "detail", "code"):
            value = getattr(record, key, None)
            if value is None:
                continue
            text = redact(str(value))
            payload[key] = text[:_MAX_FIELD] if isinstance(text, str) else text
        if record.exc_info:
            payload["exception"] = redact(self.formatException(record.exc_info))[:_MAX_FIELD]
        return json.dumps(payload, ensure_ascii=False)


def setup_logging(
    paths: Paths,
    *,
    component: str = "hub",
    level: str = "INFO",
    to_stderr: bool = True,
) -> logging.Logger:
    """Configura il logger radice su file ruotato + stderr (una sola volta).

    Il livello può essere alzato senza toccare il codice con
    ``MESHAI_LOG_LEVEL=DEBUG`` (utile per diagnosticare pairing/scoperta in LAN).
    """
    wanted = str(os.environ.get("MESHAI_LOG_LEVEL") or level).strip().upper()
    logger = logging.getLogger("meshai")
    logger.setLevel(getattr(logging, wanted, logging.INFO))
    if getattr(logger, "_meshai_configured", False):
        return logger
    paths.logs_dir.mkdir(parents=True, exist_ok=True)
    formatter = JsonLineFormatter()

    file_handler = RotatingFileHandler(
        paths.logs_dir / f"{component}.log",
        maxBytes=5 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    if to_stderr:
        stream_handler = logging.StreamHandler(stream=sys.stderr)
        stream_handler.setFormatter(formatter)
        logger.addHandler(stream_handler)

    logger._meshai_configured = True  # type: ignore[attr-defined]
    return logger


def get_logger(name: str = "meshai") -> logging.Logger:
    return logging.getLogger(name)
