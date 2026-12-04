"""Configurazione dell'app: schema TOML validato, default, backup, migrazione (cap. 11.2).

Formato TOML leggibile. Ogni campo ha un default sensato e la validazione
avviene all'avvio con messaggi chiari (`E_VALIDATION`). Nessun segreto nel file:
le PSK stanno in `node_secrets` nel DB cifrato (vedi `secrets.py`).

La GUI e' **sempre** su loopback; il control plane puo' stare sull'interfaccia
privata della LAN (modalita' `lan`) ma mai su `0.0.0.0`.
"""

from __future__ import annotations

import ipaddress
import re
import time
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError, field_validator

from .errors import MeshError
from .paths import Paths, atomic_write_text, resolve_paths

CONFIG_VERSION = 1
_HOST_VALUES = {"loopback", "lan"}
_PORT_FIELDS = ("gui_port", "control_port", "node_port")
_LOOPBACK = {"127.0.0.1", "localhost", "::1"}


class AppSection(BaseModel):
    language: Literal["it", "en"] = "it"
    theme: Literal["auto", "light", "dark"] = "auto"
    autostart: bool = False
    tray: bool = True
    open_browser: bool = True
    #: avviso su data plane in chiaro / LAN gia' mostrato e accettato
    onboarding_done: bool = False


class NetworkSection(BaseModel):
    # La GUI/API resta sempre locale (cap. 4.1): bind obbligatorio su loopback.
    gui_host: str = "127.0.0.1"
    gui_port: int = 8788
    #: "loopback" (solo locale) oppure "lan" (interfaccia privata) o IP esplicito
    control_host: str = "lan"
    control_port: int = 8789
    node_host: str = "lan"
    node_port: int = 8790
    rpc_transport: Literal["clear", "tunnel"] = "clear"
    require_tunnel_off_lan: bool = True
    mdns: bool = False
    tls: bool = False
    rpc_base_port: int = 50052
    rpc_port_count: int = 48
    #: chiave locale opzionale per /v1 (vuoto = nessuna autenticazione)
    api_key: str = ""
    #: consente di forzare il bind loopback anche in modalita' lan (privacy)
    lan_enabled: bool = True
    #: heartbeat del nodo e soglia di rilevamento caduta (cap. 16: <= 30 s)
    heartbeat_interval_s: int = 5
    node_timeout_s: int = 15
    #: timeout della prepare hub->nodo (load pesi sul nodo)
    prepare_timeout_s: int = 180

    @field_validator("heartbeat_interval_s")
    @classmethod
    def _heartbeat(cls, value: int) -> int:
        if not 1 <= int(value) <= 60:
            raise ValueError("heartbeat_interval_s deve stare tra 1 e 60")
        return int(value)

    @field_validator("node_timeout_s")
    @classmethod
    def _node_timeout(cls, value: int) -> int:
        if not 5 <= int(value) <= 300:
            raise ValueError("node_timeout_s deve stare tra 5 e 300")
        return int(value)

    @field_validator("gui_host")
    @classmethod
    def _gui_loopback_only(cls, value: str) -> str:
        host = value.strip().lower()
        if host not in _LOOPBACK:
            raise ValueError(
                "la GUI/API non puo' essere esposta in LAN: usa 127.0.0.1 "
                "(cap. 4.1); per aprire l'app da un altro dispositivo usa il "
                "portale in modalita' federation (Parte II)"
            )
        return host

    @field_validator("control_host", "node_host")
    @classmethod
    def _host_selector(cls, value: str) -> str:
        host = value.strip().lower()
        if host in _HOST_VALUES:
            return host
        try:
            ipaddress.ip_address(host)
        except ValueError as exc:  # pragma: no cover - messaggio
            raise ValueError(
                f"host non valido: {value!r} (usa 'loopback', 'lan' o un IP)"
            ) from exc
        if str(ipaddress.ip_address(host)) == "0.0.0.0":
            raise ValueError(
                "0.0.0.0 e' vietato: scegli l'interfaccia privata o 'lan' "
                "(nessun bind generico, cap. 4.1)"
            )
        return host

    @field_validator(*_PORT_FIELDS)
    @classmethod
    def _port_range(cls, value: int) -> int:
        if not 1 <= int(value) <= 65535:
            raise ValueError(f"porta fuori range 1-65535: {value}")
        return int(value)

    @field_validator("rpc_base_port")
    @classmethod
    def _rpc_base(cls, value: int) -> int:
        if not 1024 <= int(value) <= 65500:
            raise ValueError(f"rpc_base_port fuori range: {value}")
        return int(value)

    @field_validator("rpc_port_count")
    @classmethod
    def _rpc_count(cls, value: int) -> int:
        if not 1 <= int(value) <= 200:
            raise ValueError("rpc_port_count deve stare tra 1 e 200")
        return int(value)

    def rpc_ports(self) -> range:
        """Intervallo delle porte del data plane RPC (cap. 4.1)."""
        return range(self.rpc_base_port, self.rpc_base_port + self.rpc_port_count)


class EngineSection(BaseModel):
    backend: Literal["auto", "llamacpp", "mock"] = "auto"
    margin_vram: float = 0.15
    ctx_default: int = 8192
    #: cartella degli engine pack; vuoto = <data>/engine
    engine_dir: str = ""
    overhead_ratio: float = 0.08
    load_timeout_s: int = 240
    infer_timeout_s: int = 600

    @field_validator("margin_vram")
    @classmethod
    def _margin(cls, value: float) -> float:
        if not 0.0 <= float(value) <= 0.6:
            raise ValueError("margin_vram deve stare tra 0.0 e 0.6")
        return float(value)

    @field_validator("overhead_ratio")
    @classmethod
    def _overhead(cls, value: float) -> float:
        if not 0.0 <= float(value) <= 0.5:
            raise ValueError("overhead_ratio deve stare tra 0.0 e 0.5")
        return float(value)

    @field_validator("ctx_default")
    @classmethod
    def _ctx(cls, value: int) -> int:
        if not 256 <= int(value) <= 1_000_000:
            raise ValueError("ctx_default fuori range")
        return int(value)


class StorageSection(BaseModel):
    models_dir: str = ""
    keep_jobs_days: int = 30
    keep_logs_days: int = 14
    max_download_mbps: int = 0

    @field_validator("keep_jobs_days", "keep_logs_days")
    @classmethod
    def _retention(cls, value: int) -> int:
        if not 1 <= int(value) <= 3650:
            raise ValueError("retention fuori range (1-3650 giorni)")
        return int(value)


class SharingSection(BaseModel):
    gpu_minutes_day: int = 240
    debt_max_minutes: int = 60
    windows: list[str] = Field(default_factory=list)
    sovereignty: Literal["open", "closed"] = "open"
    preempt: Literal["deny", "allow"] = "deny"

    @field_validator("windows")
    @classmethod
    def _window_syntax(cls, value: list[str]) -> list[str]:
        pattern = re.compile(r"^\d{2}:\d{2}-\d{2}:\d{2}$")
        for item in value:
            if not pattern.match(item):
                raise ValueError(
                    f"finestra di disponibilita' non valida: {item!r} "
                    "(formato HH:MM-HH:MM)"
                )
        return value


class FederationSection(BaseModel):
    """Configurazione della Parte II. Presente ma **spenta e non implementata**."""

    enabled: bool = False
    portal_enabled: bool = False
    portal_host: str = "loopback"
    portal_port: int = 8791
    mode: Literal["batch", "replica-pool", "eval", "collection"] = "batch"
    require_https: bool = True
    max_peers: int = 50
    per_ip_max: int = 2
    relay: str = "self"
    sybil_challenge: Literal["off", "low", "medium"] = "low"
    verification: Literal["hash", "redundant", "audit"] = "redundant"
    replicas: int = 2
    no_money: bool = True

    @field_validator("portal_port")
    @classmethod
    def _portal_port_range(cls, value: int) -> int:
        if not 1 <= int(value) <= 65535:
            raise ValueError(f"porta fuori range 1-65535: {value}")
        return int(value)

    @field_validator("portal_host")
    @classmethod
    def _portal_host(cls, value: str) -> str:
        host = value.strip().lower()
        if host in _HOST_VALUES:
            return host
        try:
            ipaddress.ip_address(host)
        except ValueError as exc:  # pragma: no cover
            raise ValueError(f"portal_host non valido: {value!r}") from exc
        return host


class Config(BaseModel):
    version: int = CONFIG_VERSION
    app: AppSection = Field(default_factory=AppSection)
    network: NetworkSection = Field(default_factory=NetworkSection)
    engine: EngineSection = Field(default_factory=EngineSection)
    storage: StorageSection = Field(default_factory=StorageSection)
    sharing: SharingSection = Field(default_factory=SharingSection)
    federation: FederationSection = Field(default_factory=FederationSection)


def default_config() -> Config:
    return Config()


def load_config(paths: Paths | None = None, *, auto_create: bool = True) -> Config:
    """Carica (o crea) la configurazione, validandola."""
    paths = paths or resolve_paths()
    if not paths.config_file.exists():
        config = default_config()
        if auto_create:
            save_config(config, paths, backup=False)
        return config
    try:
        raw = paths.config_file.read_text(encoding="utf-8")
    except OSError as exc:
        raise MeshError("E_VALIDATION", detail=f"impossibile leggere {paths.config_file}: {exc}") from exc
    import tomllib

    try:
        data = tomllib.loads(raw)
    except tomllib.TOMLDecodeError as exc:
        raise MeshError(
            "E_VALIDATION",
            detail=f"{paths.config_file}: TOML non valido ({exc})",
        ) from exc
    try:
        return Config.model_validate(_migrate_data(data))
    except ValidationError as exc:
        details = "; ".join(
            f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in exc.errors()
        )
        raise MeshError(
            "E_VALIDATION",
            detail=f"configurazione non valida in {paths.config_file}: {details}",
        ) from exc


def _migrate_data(data: dict[str, Any]) -> dict[str, Any]:
    """Migrazione dei campi da versioni precedenti (idempotente, mai distruttiva)."""
    merged = dict(data)
    merged.setdefault("version", CONFIG_VERSION)
    return merged


def save_config(config: Config, paths: Paths | None = None, *, backup: bool = True) -> Path:
    """Salva la config in modo atomico, con backup `config.bak-<ts>` (cap. 11.2)."""
    paths = paths or resolve_paths()
    paths.config_file.parent.mkdir(parents=True, exist_ok=True)
    if backup and paths.config_file.exists():
        stamp = time.strftime("%Y%m%d-%H%M%S")
        backup_path = paths.config_file.with_name(f"{paths.config_file.name}.bak-{stamp}")
        try:
            backup_path.write_text(
                paths.config_file.read_text(encoding="utf-8"), encoding="utf-8"
            )
        except OSError:  # pragma: no cover - best effort
            pass
    atomic_write_text(paths.config_file, toml_dumps(config.model_dump()))
    return paths.config_file


def reset_config(paths: Paths | None = None) -> Config:
    """Ripristina i default (con backup del file precedente)."""
    config = default_config()
    save_config(config, paths, backup=True)
    return config


def effective_models_dir(config: Config, paths: Paths) -> Path:
    """Cartella modelli effettiva: override in config oppure default di sistema."""
    raw = config.storage.models_dir.strip()
    return Path(raw).expanduser() if raw else paths.models_dir


def effective_engine_dir(config: Config, paths: Paths) -> Path:
    raw = config.engine.engine_dir.strip()
    return Path(raw).expanduser() if raw else paths.engine_dir


# ---------------------------------------------------------------------------
# Serializzazione TOML (writer minimale, suffiente allo schema: nessuna dep extra)
# ---------------------------------------------------------------------------
def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value) if isinstance(value, float) else str(value)
    if isinstance(value, str):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    raise TypeError(f"tipo non serializzabile in TOML: {type(value)!r}")


def toml_dumps(data: dict[str, Any], *, indent: str = "") -> str:
    """Scrive un dict (un livello di annidamento) come TOML stabile."""
    lines: list[str] = []
    scalars = {
        key: value
        for key, value in data.items()
        if not isinstance(value, dict)
    }
    for key, value in scalars.items():
        lines.append(f"{key} = {_toml_value(value)}")
    for key, value in data.items():
        if isinstance(value, dict):
            lines.append("")
            lines.append(f"[{key}]")
            for sub_key, sub_value in value.items():
                lines.append(f"{sub_key} = {_toml_value(sub_value)}")
    return "\n".join(lines).strip() + "\n"
