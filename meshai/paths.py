"""Percorsi per sistema operativo (cap. 11.1).

Nessun percorso assoluto hardcoded: tutto si risolve qui. Sono supportati gli
override `MESHAI_HOME`, `MESHAI_CONFIG` e `MESHAI_MODELS`, usati anche dai test
per isolare ogni istanza in una directory temporanea.

Regole:
* la GUI/API resta sempre su loopback (`127.0.0.1`);
* i dati stanno nelle directory dell'utente (XDG/AppData/Library);
* le scritture sono atomiche (`tmp` + `replace`), con permessi `0600` sui segreti.
"""

from __future__ import annotations

import os
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

APP_DIR = "MeshAI"
APP_DIR_ID = "meshai"


def is_windows() -> bool:
    return sys.platform.startswith("win")


def is_macos() -> bool:
    return sys.platform == "darwin"


def _home_override() -> Path | None:
    value = os.environ.get("MESHAI_HOME")
    return Path(value).expanduser() if value else None


def _config_home() -> Path:
    home = _home_override()
    if home is not None:
        return home
    if is_windows():
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / APP_DIR
    if is_macos():
        return Path.home() / "Library" / "Application Support" / APP_DIR
    xdg = os.environ.get("XDG_CONFIG_HOME")
    return (Path(xdg) if xdg else Path.home() / ".config") / APP_DIR_ID


def _data_home() -> Path:
    home = _home_override()
    if home is not None:
        return home
    if is_windows():
        base = os.environ.get("LOCALAPPDATA") or str(
            Path.home() / "AppData" / "Local"
        )
        return Path(base) / APP_DIR
    if is_macos():
        return Path.home() / "Library" / "Application Support" / APP_DIR
    xdg = os.environ.get("XDG_DATA_HOME")
    return (Path(xdg) if xdg else Path.home() / ".local" / "share") / APP_DIR_ID


def _default_models_dir() -> Path:
    override = os.environ.get("MESHAI_MODELS")
    if override:
        return Path(override).expanduser()
    home = _home_override()
    if home is not None:
        return home / "models"
    if is_windows():
        return Path.home() / APP_DIR / "models"
    if is_macos():
        return Path.home() / APP_DIR / "models"
    return _data_home() / "models"


def _logs_dir() -> Path:
    home = _home_override()
    if home is not None:
        return home / "logs"
    if is_windows():
        return _data_home() / "logs"
    if is_macos():
        return Path.home() / "Library" / "Logs" / APP_DIR
    xdg = os.environ.get("XDG_STATE_HOME")
    base = (Path(xdg) if xdg else Path.home() / ".local" / "state") / APP_DIR_ID
    return base / "logs"


def _cache_dir() -> Path:
    home = _home_override()
    if home is not None:
        return home / "cache"
    if is_windows():
        base = os.environ.get("TEMP") or tempfile.gettempdir()
        return Path(base) / APP_DIR_ID
    if is_macos():
        return Path.home() / "Library" / "Caches" / APP_DIR
    xdg = os.environ.get("XDG_CACHE_HOME")
    return (Path(xdg) if xdg else Path.home() / ".cache") / APP_DIR_ID


@dataclass(frozen=True)
class Paths:
    """Insieme coerente di percorsi dell'applicazione."""

    config_file: Path
    data_dir: Path
    models_dir: Path
    logs_dir: Path
    cache_dir: Path
    reports_dir: Path
    engine_dir: Path
    db_file: Path
    secret_file: Path
    node_state_file: Path

    def ensure(self) -> "Paths":
        """Crea le directory necessarie (idempotente)."""
        for directory in (
            self.data_dir,
            self.models_dir,
            self.logs_dir,
            self.cache_dir,
            self.reports_dir,
            self.engine_dir,
            self.config_file.parent,
        ):
            directory.mkdir(parents=True, exist_ok=True)
        return self


def resolve_paths(
    *,
    config_file: str | os.PathLike[str] | None = None,
    models_dir: str | os.PathLike[str] | None = None,
    data_dir: str | os.PathLike[str] | None = None,
) -> Paths:
    """Risolve i percorsi, rispettando espliciti override e variabili d'ambiente."""
    env_config = os.environ.get("MESHAI_CONFIG")
    conf = Path(config_file or env_config).expanduser() if (config_file or env_config) else (
        _config_home() / "config.toml"
    )
    data = Path(data_dir).expanduser() if data_dir else _data_home()
    models = Path(models_dir).expanduser() if models_dir else _default_models_dir()
    return Paths(
        config_file=conf,
        data_dir=data,
        models_dir=models,
        logs_dir=_logs_dir(),
        cache_dir=_cache_dir(),
        reports_dir=data / "reports",
        engine_dir=data / "engine",
        db_file=data / "meshai.db",
        secret_file=data / "secret.key",
        node_state_file=data / "node_state.json",
    )


def atomic_write_text(path: Path, text: str, *, private: bool = False) -> None:
    """Scrive un file di testo in modo atomico (`tmp` + `os.replace`)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        if private:
            _chmod_private(tmp_name)
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def atomic_write_bytes(path: Path, payload: bytes, *, private: bool = False) -> None:
    """Scrive un file binario in modo atomico."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        if private:
            _chmod_private(tmp_name)
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _chmod_private(path: str | Path) -> None:
    try:
        os.chmod(path, 0o600)
    except OSError:
        # Windows: i permessi POSIX non sono applicabili; il file resta nella
        # cartella dell'utente. La cifratura dei segreti e' gestita da secrets.py.
        pass


def chmod_dir_private(path: Path) -> None:
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
