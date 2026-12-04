#!/usr/bin/env python3
"""release_check.py - controlli di release per MeshAI (cap. 15.2 / 17.2).

Blocca la pubblicazione se il repository/pacchetto contiene:

* **segreti**: chiavi private PEM/OpenSSH, token (AWS, GitHub, Slack, Bearer),
  assegnazioni di PSK/secret/api-key in chiaro;
* **percorsi assoluti di macchina** (PII, build non riproducibili):
  ``C:\\Users\\<nome>``, ``/home/<nome>/``, ``/Users/<nome>/``;
* **file vietati**: ``.env``, ``*.pem``, ``*.key``, ``*.p12``/``*.pfx``,
  ``meshai.db``, ``secret.key``, chiavi SSH;
* **file troppo grandi** (default 2 MB: i pesi dei modelli non vanno nei
  pacchetti, cap. 15.1);
* **versione incoerente** tra ``pyproject.toml`` e ``meshai/__init__.py``.

Uso::

    python scripts/release_check.py [--root DIR] [--json] [--max-size-mb N]

Exit code:
    0 = nessun problema bloccante (gli avvisi non bloccano)
    1 = problemi trovati (elenco nel report)
    2 = errore d'uso (root inesistente, pyproject illeggibile)

Policy:
    * cartelle escluse: ``.git``, ``.venv``, ``build``, ``dist``,
      ``node_modules``, ``__pycache__`` (non finiscono nei pacchetti);
    * una riga si esenta con il commento ``release_check: allow`` (esempi di
      documentazione con percorsi finti);
    * i file binari sono controllati solo per nome e dimensione;
    * i pattern sono scritti in modo da non auto-rilevarsi in questo file.

Solo standard library: si esegue su qualunque runner CI con Python 3.11+.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Iterator

# --- policy -----------------------------------------------------------------
#: cartelle che non finiscono mai nei pacchetti
EXCLUDED_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "build",
        "dist",
        "node_modules",
        "__pycache__",
        ".tmp",  # scratch di test/screenshot locale
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "htmlcov",
    }
)

#: dimensione massima di un file nel pacchetto (cap. 15.1)
DEFAULT_MAX_SIZE_MB = 2.0
#: sopra questa soglia (ma sotto il massimo) si emette un avviso
WARN_SIZE_MB = 1.0

#: marker di esenzione per singola riga
ALLOW_MARKER = "release_check: allow"

FORBIDDEN_NAMES = frozenset(
    {".env", "meshai.db", "secret.key", "id_rsa", "id_ed25519", "known_hosts.user"}
)
FORBIDDEN_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".kdbx")

#: nomi utente generici ammessi nei percorsi di esempio
EXAMPLE_USERS = frozenset(
    {
        "user",
        "username",
        "utente",
        "nome",
        "example",
        "shared",
        "public",
        "you",
        # abbreviazioni usate nei placeholder della GUI ("tuo", "tu")
        "tu",
        "tuo",
        "your-user",
        "tuo-utente",
        "your_username",
        "tuo_nome",
    }
)

# --- pattern ----------------------------------------------------------------
PATH_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("percorso Windows", re.compile(r"(?i)\b[A-Za-z]:\\+Users\\+([A-Za-z0-9._-]+)")),
    ("percorso Linux", re.compile(r"/home/([A-Za-z0-9._-]+)/")),
    ("percorso macOS", re.compile(r"/Users/([A-Za-z0-9._-]+)/")),
)

SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    # Header PEM/OpenSSH: la forma completa compare solo in chiavi reali.
    ("chiave privata", re.compile(r"-----BEGIN [A-Z0-9 ]{0,24}PRIVATE KEY-----")),
    ("chiave AWS", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("token GitHub", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}")),
    ("token Slack", re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}")),
    ("Bearer token", re.compile(r"\bBearer\s+[A-Za-z0-9._-]{20,}")),
    (
        "segreto assegnato in chiaro",
        re.compile(
            r"(?i)\b(psk|secret|token|api[_-]?key|password|passwd)\b\s*[:=]\s*"
            r"[\"']([A-Za-z0-9+/=_.-]{16,})[\"']"
        ),
    ),
)

VERSION_RE = re.compile(r"__version__\s*=\s*[\"']([^\"']+)[\"']")


@dataclass
class Finding:
    """Un problema rilevato, con posizione e messaggio già leggibile."""

    severity: str  # "error" | "warn"
    kind: str
    path: str
    line: int
    message: str


@dataclass
class Report:
    """Esito complessivo del controllo."""

    root: str
    max_size_mb: float
    files_scanned: int = 0
    bytes_scanned: int = 0
    versions: dict[str, str | None] = field(default_factory=dict)
    findings: list[Finding] = field(default_factory=list)

    @property
    def errors(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == "error"]

    @property
    def warnings(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == "warn"]

    @property
    def ok(self) -> bool:
        return not self.errors


def iter_files(root: Path) -> Iterator[Path]:
    """File del repository, escludendo le cartelle di policy."""
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(name for name in dirnames if name not in EXCLUDED_DIRS)
        for name in sorted(filenames):
            yield Path(dirpath) / name


def _relative(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:  # pragma: no cover - path fuori dalla root
        return str(path)


def _decode(path: Path) -> str | None:
    """Testo del file, o None se è binario."""
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if b"\x00" in data[:4096]:
        return None
    return data.decode("utf-8", errors="replace")


def check_name(path: Path, root: Path) -> list[Finding]:
    """File vietati per nome o estensione."""
    findings: list[Finding] = []
    name = path.name
    lowered = name.lower()

    if lowered in FORBIDDEN_NAMES:
        findings.append(
            Finding(
                "error",
                "file-vietato",
                _relative(path, root),
                0,
                f"file vietato nel pacchetto: {name} (segreti o dati locali)",
            )
        )
    elif lowered.endswith(FORBIDDEN_SUFFIXES):
        findings.append(
            Finding(
                "error",
                "file-vietato",
                _relative(path, root),
                0,
                f"estensione vietata: {name} (chiave/certificato/keystore)",
            )
        )
    return findings


def check_size(path: Path, root: Path, size: int, max_bytes: int) -> list[Finding]:
    """Dimensione dei file: errore oltre la soglia, avviso sopra 1 MB."""
    rel = _relative(path, root)
    if size > max_bytes:
        return [
            Finding(
                "error",
                "file-grande",
                rel,
                0,
                f"{size / 1024 / 1024:.1f} MB > {max_bytes / 1024 / 1024:.1f} MB"
                " (i pesi dei modelli non vanno nel pacchetto)",
            )
        ]
    if size > WARN_SIZE_MB * 1024 * 1024:
        return [
            Finding(
                "warn",
                "file-grande",
                rel,
                0,
                f"{size / 1024 / 1024:.1f} MB: verifica che non sia un asset pesante",
            )
        ]
    return []


def check_lines(path: Path, root: Path, text: str) -> list[Finding]:
    """Segreti e percorsi assoluti, riga per riga."""
    findings: list[Finding] = []
    rel = _relative(path, root)

    for number, line in enumerate(text.splitlines(), start=1):
        if ALLOW_MARKER in line:
            continue
        for label, pattern in SECRET_PATTERNS:
            if pattern.search(line):
                findings.append(
                    Finding("error", "segreto", rel, number, f"{label} in chiaro")
                )
                break
        for label, pattern in PATH_PATTERNS:
            for match in pattern.finditer(line):
                user = (match.group(1) or "").lower()
                if user in EXAMPLE_USERS or user.startswith("<"):
                    continue
                findings.append(
                    Finding(
                        "error",
                        "percorso-assoluto",
                        rel,
                        number,
                        f"{label} di una macchina reale ('{match.group(0)}')",
                    )
                )
                break
    return findings


def read_project_version(root: Path) -> str | None:
    """Versione da pyproject.toml ([project].version)."""
    pyproject = root / "pyproject.toml"
    if not pyproject.is_file():
        return None
    raw = pyproject.read_text(encoding="utf-8", errors="replace")
    try:
        import tomllib  # Python 3.11+

        data = tomllib.loads(raw)
        version = data.get("project", {}).get("version")
        return str(version) if version is not None else None
    except ModuleNotFoundError:  # pragma: no cover - Python < 3.11
        match = re.search(r"(?m)^version\s*=\s*[\"']([^\"']+)[\"']", raw)
        return match.group(1) if match else None
    except Exception:
        return None


def read_package_version(root: Path) -> str | None:
    """Versione da meshai/__init__.py."""
    init = root / "meshai" / "__init__.py"
    if not init.is_file():
        return None
    match = VERSION_RE.search(init.read_text(encoding="utf-8", errors="replace"))
    return match.group(1) if match else None


def run_checks(root: Path, max_size_mb: float) -> Report:
    """Esegue tutti i controlli e restituisce il report."""
    report = Report(root=str(root), max_size_mb=max_size_mb)
    max_bytes = int(max_size_mb * 1024 * 1024)

    for path in iter_files(root):
        try:
            size = path.stat().st_size
        except OSError:
            continue
        report.files_scanned += 1
        report.bytes_scanned += size
        report.findings.extend(check_size(path, root, size, max_bytes))
        report.findings.extend(check_name(path, root))
        if size > max_bytes:
            continue  # troppo grande per la scansione del contenuto
        text = _decode(path)
        if text is None:
            continue
        report.findings.extend(check_lines(path, root, text))

    # Versione coerente tra package e pyproject.
    package_version = read_package_version(root)
    project_version = read_project_version(root)
    report.versions = {"meshai/__init__.py": package_version, "pyproject.toml": project_version}

    if not package_version:
        report.findings.append(
            Finding("error", "versione", "meshai/__init__.py", 0, "__version__ assente")
        )
    if not project_version:
        report.findings.append(
            Finding("error", "versione", "pyproject.toml", 0, "[project].version assente o illeggibile")
        )
    if package_version and project_version and package_version != project_version:
        report.findings.append(
            Finding(
                "error",
                "versione",
                "pyproject.toml",
                0,
                f"versione disallineata: pyproject {project_version} != package {package_version}",
            )
        )

    # Ordine stabile: errori prima, poi per file/riga.
    report.findings.sort(key=lambda f: (f.severity != "error", f.path, f.line, f.message))
    return report


def print_report(report: Report) -> None:
    """Report leggibile in italiano."""
    print(f"MeshAI release check - {report.root}")
    print(
        f"  file analizzati: {report.files_scanned}"
        f" ({report.bytes_scanned / 1024 / 1024:.1f} MB)"
        f" - soglia singolo file: {report.max_size_mb:.1f} MB"
    )
    pkg = report.versions.get("meshai/__init__.py")
    proj = report.versions.get("pyproject.toml")
    if pkg and proj and pkg == proj:
        print(f"  versione: {pkg} (pyproject.toml == meshai/__init__.py)")
    else:
        print(f"  versione: pyproject={proj!s} package={pkg!s}")

    for finding in report.findings:
        where = f"{finding.path}:{finding.line}" if finding.line else finding.path
        tag = "ERR" if finding.severity == "error" else "AVV"
        print(f"  [{tag}] {finding.kind:<18} {where} - {finding.message}")

    print()
    if report.ok:
        print(f"OK: nessun problema bloccante ({len(report.warnings)} avvisi)")
    else:
        print(
            f"FALLITO: {len(report.errors)} problemi, {len(report.warnings)} avvisi"
            " - correggi prima della release (cap. 15.2)"
        )


def print_json(report: Report) -> None:
    """Report macchina-leggibile per la CI."""
    payload = {
        "ok": report.ok,
        "root": report.root,
        "max_size_mb": report.max_size_mb,
        "files_scanned": report.files_scanned,
        "bytes_scanned": report.bytes_scanned,
        "versions": report.versions,
        "errors": len(report.errors),
        "warnings": len(report.warnings),
        "findings": [
            {
                "severity": f.severity,
                "kind": f.kind,
                "path": f.path,
                "line": f.line,
                "message": f.message,
            }
            for f in report.findings
        ],
    }
    print(json.dumps(payload, indent=2, ensure_ascii=False))


def parse_args(argv: Iterable[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Controlli di release per MeshAI (segreti, percorsi, file vietati, versione)."
    )
    parser.add_argument(
        "--root",
        default=str(Path(__file__).resolve().parent.parent),
        help="radice del repository da controllare (default: quella dello script)",
    )
    parser.add_argument("--json", action="store_true", help="report in JSON")
    parser.add_argument(
        "--max-size-mb",
        type=float,
        default=DEFAULT_MAX_SIZE_MB,
        help=f"dimensione massima per file in MB (default {DEFAULT_MAX_SIZE_MB})",
    )
    return parser.parse_args(list(argv))


def main(argv: Iterable[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)

    root = Path(args.root).expanduser().resolve()
    if not root.is_dir():
        print(f"errore: root inesistente: {root}", file=sys.stderr)
        return 2
    if args.max_size_mb <= 0:
        print("errore: --max-size-mb deve essere > 0", file=sys.stderr)
        return 2

    report = run_checks(root, args.max_size_mb)
    if args.json:
        print_json(report)
    else:
        print_report(report)
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
