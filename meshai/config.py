"""Configurazione dell'app: schema TOML validato, default, backup, migrazione (cap. 11.2).

Formato TOML leggibile. Ogni campo ha un default sensato e la validazione
avviene all'avvio con messaggi chiari (`E_VALIDATION`). Nessun segreto nel file:
le PSK stanno in `node_secrets` nel DB cifrato (vedi `secrets.py`).

La GUI e' **sempre** su loopback; il control plane puo' stare sull'interfaccia
privata della LAN (modalita' `lan`). Il bind generico `0.0.0.0` del solo control
plane e' consentito unicamente con `network.allow_generic_bind = true` (opt-in
esplicito per i nodi remoti, es. Tailscale); resta vietato di default (cap. 4.1).
"""

from __future__ import annotations

import ipaddress
import re
import time
from pathlib import Path
from typing import Any, Literal

from pydantic import (
    BaseModel,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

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
    #: opt-in ESPLICITO per il bind generico del solo control plane
    #: (`control_host = "0.0.0.0"`). Serve ai nodi remoti (es. Tailscale) e
    #: resta vietato di default (cap. 4.1). La GUI resta sempre su loopback.
    allow_generic_bind: bool = False
    #: rete di disponibilita' in LAN: ogni istanza annuncia con un beacon UDP le
    #: proprie risorse e ascolta quelle degli altri peer MeshAI. Contiene solo
    #: dati hardware/stato (mai prompt, modelli o PSK) e resta nella LAN.
    availability: bool = True
    availability_port: int = 8792
    availability_interval_s: int = 5
    availability_ttl_s: int = 20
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
        return host

    @model_validator(mode="after")
    def _generic_bind_needs_optin(self) -> "NetworkSection":
        """`0.0.0.0` solo per il control plane e solo con opt-in esplicito."""
        if self.control_host == "0.0.0.0" or self.node_host == "0.0.0.0":
            if self.node_host == "0.0.0.0":
                raise ValueError(
                    "0.0.0.0 e' vietato per il nodo: scegli l'interfaccia "
                    "privata o 'lan' (cap. 4.1)"
                )
            if not self.allow_generic_bind:
                raise ValueError(
                    "0.0.0.0 e' vietato di default (cap. 4.1): per esporre il "
                    "control plane ai nodi remoti imposta "
                    "network.allow_generic_bind = true"
                )
        return self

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

    @field_validator("availability_port")
    @classmethod
    def _availability_port_range(cls, value: int) -> int:
        if not 1024 <= int(value) <= 65535:
            raise ValueError("availability_port fuori range (1024-65535)")
        return int(value)

    @field_validator("availability_interval_s")
    @classmethod
    def _availability_interval(cls, value: int) -> int:
        if not 1 <= int(value) <= 120:
            raise ValueError("availability_interval_s deve stare tra 1 e 120")
        return int(value)

    @field_validator("availability_ttl_s")
    @classmethod
    def _availability_ttl(cls, value: int) -> int:
        if not 5 <= int(value) <= 600:
            raise ValueError("availability_ttl_s deve stare tra 5 e 600")
        return int(value)

    @model_validator(mode="after")
    def _availability_ttl_needs_margin(self) -> "NetworkSection":
        """Il TTL deve coprire almeno due intervalli, altrimenti i peer oscillano."""
        if self.availability and self.availability_ttl_s < self.availability_interval_s * 2:
            raise ValueError(
                "availability_ttl_s deve essere almeno il doppio di "
                "availability_interval_s (altrimenti i peer sembrano sparire)"
            )
        return self

    def rpc_ports(self) -> range:
        """Intervallo delle porte del data plane RPC (cap. 4.1)."""
        return range(self.rpc_base_port, self.rpc_base_port + self.rpc_port_count)


class PairingSection(BaseModel):
    """Accoppiamento: **automatico in locale**, a **codice solo per il remoto**.

    Un nodo raggiungibile dallo stesso PC (loopback) o dalla stessa LAN privata
    dell'hub viene autenticato subito, senza codice e senza approvazione manuale:
    la rete locale e' il perimetro fidato dichiarato dal progetto. I collegamenti
    che arrivano da fuori (Internet/Tailscale/VPN, GUI web remota) passano invece
    dal codice a 8 cifre con TTL, tentativi limitati, fingerprint e conferma SAS.
    """

    #: autenticazione automatica per i nodi locali (stesso PC o stessa LAN)
    auto_local: bool = True
    #: validita' del codice a 8 cifre usato SOLO per i collegamenti remoti
    code_ttl_s: int = 300
    #: tentativi massimi sul codice attivo prima di invalidarlo
    max_attempts: int = 5
    #: un nodo remoto deve essere approvato dal proprietario dopo la SAS
    require_approval_remote: bool = True
    #: reti fidate aggiuntive considerate locali (es. 192.168.0.0/16 o tailnet)
    extra_local_cidrs: list[str] = Field(default_factory=list)

    @field_validator("code_ttl_s")
    @classmethod
    def _code_ttl(cls, value: int) -> int:
        if not 30 <= int(value) <= 3600:
            raise ValueError("pairing.code_ttl_s deve stare tra 30 e 3600 secondi")
        return int(value)

    @field_validator("max_attempts")
    @classmethod
    def _max_attempts(cls, value: int) -> int:
        if not 1 <= int(value) <= 20:
            raise ValueError("pairing.max_attempts deve stare tra 1 e 20")
        return int(value)

    @field_validator("extra_local_cidrs")
    @classmethod
    def _cidrs(cls, value: list[str]) -> list[str]:
        normalized: list[str] = []
        for item in value:
            try:
                network = ipaddress.ip_network(str(item).strip(), strict=False)
            except ValueError as exc:
                raise ValueError(f"pairing.extra_local_cidrs non valido: {item!r}") from exc
            if network.version != 4:
                raise ValueError(f"pairing.extra_local_cidrs: solo IPv4 ({item!r})")
            normalized.append(str(network))
        return normalized


class EngineSection(BaseModel):
    #: `auto` = usa l'engine pack llama.cpp installato (e lo installa all'avvio
    #: se manca); `llamacpp` = richiesta esplicita dello stesso motore. Il vecchio
    #: valore `mock` (motore simulato) non esiste piu': viene migrato a `auto`.
    backend: Literal["auto", "llamacpp"] = "auto"
    margin_vram: float = 0.15
    ctx_default: int = 8192
    #: cartella degli engine pack; vuoto = <data>/engine
    engine_dir: str = ""
    overhead_ratio: float = 0.08
    load_timeout_s: int = 240
    infer_timeout_s: int = 600
    #: al primo avvio scarica e installa l'engine pack verificato del manifesto.
    #: Nessun binario non verificato viene eseguito: lo sha256 e' obbligatorio.
    auto_install: bool = True
    #: controlla a ogni avvio se esiste una versione piu' recente del motore
    #: (manifest pinnato +, in modalita' upstream, l'ultima release ufficiale)
    update_check: bool = True
    #: `pinned` = solo build verificate nel manifesto dell'app (default, sicuro);
    #: `upstream` = segnala anche l'ultima release di llama.cpp
    channel: Literal["pinned", "upstream"] = "pinned"
    #: variante del motore: `auto` sceglie per piattaforma (vulkan/metal/cpu)
    variant: Literal["auto", "cpu", "vulkan", "cuda", "metal"] = "auto"
    #: timeout complessivo (secondi) del download/estrazione dell'engine pack
    install_timeout_s: int = 900

    @field_validator("install_timeout_s")
    @classmethod
    def _install_timeout(cls, value: int) -> int:
        if not 30 <= int(value) <= 7200:
            raise ValueError("install_timeout_s deve stare tra 30 e 7200")
        return int(value)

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
    #: spazio massimo dichiarato per i modelli in GB (0 = nessun limite esplicito:
    #: resta il controllo dello spazio libero reale prima di ogni download)
    max_gb: float = 0.0
    #: l'utente ha confermato cartella e limite al primo avvio (wizard)
    confirmed: bool = False

    @field_validator("keep_jobs_days", "keep_logs_days")
    @classmethod
    def _retention(cls, value: int) -> int:
        if not 1 <= int(value) <= 3650:
            raise ValueError("retention fuori range (1-3650 giorni)")
        return int(value)

    @field_validator("max_gb")
    @classmethod
    def _max_gb(cls, value: float) -> float:
        if not 0.0 <= float(value) <= 100_000.0:
            raise ValueError("storage.max_gb deve stare tra 0 (nessun limite) e 100000")
        return float(value)


class RepositoriesSection(BaseModel):
    """Repository pubblici di modelli GGUF (Hugging Face) collegati all'app.

    La lista viene estratta a ogni avvio (o quando la cache e' scaduta) e su
    richiesta, e resta in cache nel DB: nessuna chiamata di rete blocca la GUI.
    Senza rete restano i dati dell'ultimo aggiornamento riuscito.
    """

    enabled: bool = True
    #: ore di validita' della cache dei repository (1-168)
    refresh_hours: int = 24
    #: estrae di nuovo l'elenco a ogni avvio dell'app (oltre alla scadenza della cache)
    refresh_on_start: bool = True
    #: quanti modelli per sorgente scaricare nell'elenco (1-30)
    limit_per_source: int = 12
    #: dimensione massima considerata (GB): evita file enormi nella lista
    max_model_gb: float = 30.0
    #: sorgenti attive (id in `meshai/catalog/repos.json`); vuoto = tutte
    sources: list[str] = Field(default_factory=list)
    #: timeout di rete per singola richiesta (secondi)
    timeout_s: int = 15

    @field_validator("refresh_hours")
    @classmethod
    def _refresh_hours(cls, value: int) -> int:
        if not 1 <= int(value) <= 168:
            raise ValueError("repositories.refresh_hours deve stare tra 1 e 168")
        return int(value)

    @field_validator("limit_per_source")
    @classmethod
    def _limit_per_source(cls, value: int) -> int:
        if not 1 <= int(value) <= 30:
            raise ValueError("repositories.limit_per_source deve stare tra 1 e 30")
        return int(value)

    @field_validator("max_model_gb")
    @classmethod
    def _max_model_gb(cls, value: float) -> float:
        if not 1.0 <= float(value) <= 500.0:
            raise ValueError("repositories.max_model_gb deve stare tra 1 e 500")
        return float(value)

    @field_validator("timeout_s")
    @classmethod
    def _timeout(cls, value: int) -> int:
        if not 3 <= int(value) <= 120:
            raise ValueError("repositories.timeout_s deve stare tra 3 e 120")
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


class FailoverSection(BaseModel):
    """Hub attivo + hub di riserva (failover fra hub della stessa LAN).

    Regola: vince la `priority` piu' alta (a parita', il `node_id` piu' piccolo).
    Lo standby subentra se il primary sparisce per `absent_s`; il primary cede
    il ruolo solo se un hub migliore resta vivo per `stable_s` (niente lampeggi).
    Un hub di versione precedente (senza blocco `failover`) vale
    `legacy_peer_priority`: resta l'hub attivo finche' e' vivo.
    """

    #: failover attivo (spegnendolo l'hub si dichiara sempre primary)
    enabled: bool = True
    #: priorita' di questo hub: piu' alta = piu' importante (PC = 200, riserva = 100)
    priority: int = Field(default=100, ge=0, le=1000)
    #: secondi di assenza del primary prima che lo standby subentri
    absent_s: float = Field(default=15.0, ge=3.0, le=600.0)
    #: secondi in cui un hub migliore deve restare vivo per far cedere il primary
    stable_s: float = Field(default=15.0, ge=3.0, le=600.0)
    #: prima attivazione (nessun altro hub in LAN): attesa ridotta
    startup_grace_s: float = Field(default=12.0, ge=1.0, le=600.0)
    #: heartbeat falliti per cosi' tanti secondi -> il nodo cerca un altro hub
    node_switch_s: float = Field(default=20.0, ge=5.0, le=600.0)
    #: il nodo torna all'hub migliore quando questo riappare
    switch_back: bool = True
    #: priorita' attribuita a un hub che non annuncia il blocco `failover`
    legacy_peer_priority: int = Field(default=200, ge=0, le=1000)
    #: hub di riserva noti al nodo (oltre alla scoperta automatica in LAN)
    hub_urls: list[str] = Field(default_factory=list)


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


class UpdatesSection(BaseModel):
    """Aggiornamenti automatici dei nodi quando l'hub pubblica una release."""

    #: `announce` solo avviso; `stage` scarica e verifica; `install` installa il
    #: wheel e richiede il riavvio del nodo (mai artefatti non verificati)
    mode: Literal["announce", "stage", "install"] = "stage"
    check_on_heartbeat: bool = True
    #: uno sha256 e' sempre obbligatorio per applicare un aggiornamento
    require_sha256: bool = True
    #: riavvia il nodo appena e' inattivo dopo un'installazione
    restart_when_idle: bool = False


class Config(BaseModel):
    version: int = CONFIG_VERSION
    app: AppSection = Field(default_factory=AppSection)
    network: NetworkSection = Field(default_factory=NetworkSection)
    engine: EngineSection = Field(default_factory=EngineSection)
    pairing: PairingSection = Field(default_factory=PairingSection)
    storage: StorageSection = Field(default_factory=StorageSection)
    repositories: RepositoriesSection = Field(default_factory=RepositoriesSection)
    sharing: SharingSection = Field(default_factory=SharingSection)
    updates: UpdatesSection = Field(default_factory=UpdatesSection)
    failover: FailoverSection = Field(default_factory=FailoverSection)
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
    engine = merged.get("engine")
    if isinstance(engine, dict) and str(engine.get("backend") or "").strip().lower() == "mock":
        # il motore simulato e' stato rimosso: si torna alla selezione automatica
        # dell'engine pack llama.cpp (installato all'avvio se manca)
        migrated = dict(engine)
        migrated["backend"] = "auto"
        merged["engine"] = migrated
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
