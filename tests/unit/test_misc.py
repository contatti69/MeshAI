"""Test trasversali: logging/redazione, i18n e UI statica, CLI, servizi, hardware, report."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

from meshai import __version__
from meshai.errors import MeshError
from meshai.hardware import build_manifest, hardware_score
from meshai.logging_setup import redact, setup_logging
from meshai.platform import is_windows, services as platform_services
from meshai.report import build_report, export_csv, report_markdown, write_report

ROOT = Path(__file__).resolve().parent.parent.parent
UI = ROOT / "meshai" / "ui"


# --------------------------------------------------------------- logging --
def test_redazione_segreti():
    text = "Authorization: Bearer abcdef1234567890 psk=deadbeefdeadbeefdeadbeefdeadbeef"
    cleaned = redact(text)
    assert "abcdef1234567890" not in cleaned
    assert "deadbeefdeadbeef" not in cleaned
    assert "***" in cleaned


def test_logging_json_e_redatto(paths):
    logger = setup_logging(paths, component="test", to_stderr=False)
    logger.info("token=supersegreto123456789", extra={"job_id": "j1", "node_id": "n1"})
    log_file = paths.logs_dir / "test.log"
    assert log_file.is_file()
    lines = [line for line in log_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    payload = json.loads(lines[-1])
    assert payload["level"] == "INFO"
    assert payload["job_id"] == "j1"
    assert "supersegreto" not in payload["message"]


# ------------------------------------------------------------------ i18n --
def _flatten(data, prefix=""):
    keys = set()
    for key, value in data.items():
        name = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            keys |= _flatten(value, name)
        else:
            keys.add(name)
    return keys


def test_i18n_stesse_chiavi():
    italian = json.loads((UI / "i18n" / "it.json").read_text(encoding="utf-8"))
    english = json.loads((UI / "i18n" / "en.json").read_text(encoding="utf-8"))
    keys_it = _flatten(italian)
    keys_en = _flatten(english)
    assert keys_it == keys_en, f"chiavi mancanti: {keys_it ^ keys_en}"
    assert len(keys_it) > 150
    values = list(italian["common"].values()) + list(italian["home"].values())
    assert all(isinstance(value, str) and value.strip() for value in values)


def test_ui_assets_offline():
    for name in ("index.html", "app.css", "app.js", "core.js", "views.js"):
        assert (UI / name).is_file(), name
    html = (UI / "index.html").read_text(encoding="utf-8")
    assert 'type="module"' in html and "app.js" in html
    # nessun CDN/risorsa esterna (l'URI SVG del namespace w3.org e' ammesso)
    for path in UI.rglob("*"):
        if path.suffix in {".html", ".css", ".js"}:
            text = path.read_text(encoding="utf-8")
            external = [
                match for match in re.findall(r"https?://[^\s\"'<>]+", text)
                if not match.startswith("http://www.w3.org/")
            ]
            assert not external, f"{path.name} contiene risorse esterne: {external[:3]}"


def test_ui_i18n_caricata_da_file():
    js = (UI / "core.js").read_text(encoding="utf-8")
    assert "i18n/" in js and ".json" in js


# ------------------------------------------------------------------- CLI --
def test_parser_comandi():
    from meshai.cli.main import build_parser

    parser = build_parser()
    args = parser.parse_args(["start", "--port", "9000", "--no-browser"])
    assert args.command == "start" and args.port == 9000 and args.no_browser is True
    node = parser.parse_args(["node", "--hub", "http://127.0.0.1:8789", "--code", "12345678", "--service"])
    assert node.code == "12345678" and node.service is True
    assert parser.parse_args(["version"]).func is not None
    assert parser.parse_args(["models", "verify", "x"]).subcommand == "verify"


def test_cli_version(capsys):
    from meshai.cli.main import main

    assert main(["version"]) == 0
    output = capsys.readouterr().out
    assert __version__ in output
    assert main(["version", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["version"] == __version__
    assert payload["protocol"] == 1


def test_cli_errore_tipizzato(capsys, monkeypatch):
    from meshai.cli import main as cli_module

    def boom(*args, **kwargs):
        raise MeshError("E_NODE_OFFLINE")

    monkeypatch.setattr(cli_module, "_request", boom)
    code = cli_module.main(["status"])
    assert code == 1
    stderr = capsys.readouterr().err
    assert "E_NODE_OFFLINE" in stderr
    assert "Rimedio" in stderr


def test_cli_mostra_il_dettaglio_errore_del_server(monkeypatch):
    """`error.detail` del server (contesto specifico) non deve andare perso."""
    from meshai.cli import main as cli_module

    class _Response:
        status_code = 422
        content = json.dumps(
            {
                "error": {
                    "code": "E_RELEASE_INVALID",
                    "message": "Release non valida.",
                    "detail": "la release 0.2.5 non e' piu' recente dell'ultima pubblicata (0.2.5)",
                }
            }
        ).encode()

        def json(self):
            return json.loads(self.content)

    class _Client:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def request(self, *args, **kwargs):
            return _Response()

    monkeypatch.setattr(cli_module, "_client", lambda timeout=60.0: _Client())
    with pytest.raises(MeshError) as info:
        cli_module._request("POST", "/api/releases/publish", json={})
    assert info.value.code == "E_RELEASE_INVALID"
    assert "non e' piu' recente" in (info.value.detail or "")


# --------------------------------------------------------------- servizi --
def test_systemd_unit():
    unit = platform_services.render_systemd_unit("node", ["/usr/bin/python", "-m", "meshai", "node"])
    assert "[Service]" in unit
    assert "ExecStart=/usr/bin/python -m meshai node" in unit
    assert "WantedBy=default.target" in unit


def test_launchd_plist():
    plist = platform_services.render_launchd_plist("node", ["/usr/bin/python", "-m", "meshai", "node"])
    assert "<key>Label</key>" in plist
    assert "net.meshai.node" in plist
    assert "<string>node</string>" in plist
    assert plist.startswith("<?xml")


def test_windows_task_commands():
    create = platform_services.windows_task_create_command("node", ["C:\\MeshAI\\node.exe"])
    assert create[:3] == ["schtasks", "/Create", "/TN"]
    assert "ONLOGON" in create and "/F" in create
    delete = platform_services.windows_task_delete_command("hub")
    assert delete[:2] == ["schtasks", "/Delete"]


def test_exec_command_da_sorgenti():
    command = platform_services.exec_command("node")
    if is_windows():
        # su Windows l'avvio automatico usa pythonw.exe per non aprire la console
        assert Path(command[0]).name in {"python.exe", "pythonw.exe"}
        assert Path(command[0]).parent == Path(sys.executable).parent
    else:
        assert Path(command[0]) == Path(sys.executable)
    assert command[1:] == ["-m", "meshai", "node"]
    hub_command = platform_services.exec_command("hub")
    assert hub_command[1:] == ["-m", "meshai", "start", "--no-browser"]


# -------------------------------------------------------------- hardware --
def test_hardware_score_cresce_con_vram():
    small = hardware_score(build_manifest("local-a", _config_for_hardware()))
    assert small > 0
    from tests.support import make_manifest

    big = hardware_score(make_manifest("g", vram_free_gb=24.0, vram_total_gb=24.0))
    small_gpu = hardware_score(make_manifest("g", vram_free_gb=4.0, vram_total_gb=4.0))
    assert big > small_gpu


def _config_for_hardware():
    from meshai.config import default_config

    return default_config()


def test_build_manifest(paths, config):
    manifest = build_manifest("local-hub", config, name="hub test")
    assert manifest.node_id == "local-hub"
    assert manifest.protocol == 1
    assert manifest.os in {"windows", "linux", "macos"}
    assert manifest.engine.id in {"mock", "llamacpp"}
    assert manifest.http_port is None
    assert manifest.score_hint and manifest.score_hint > 0


# ----------------------------------------------------------------- report --
def test_report_json_md_csv(db, paths):
    from meshai.models import JobView

    job = JobView(id="job-r1", model_id="demo-simulato", strategy="single", status="stopped", ctx=2048)
    report = build_report(db, job, metrics_summary={"tok_s": 12.0, "sources": {"tok_s": "measured"}})
    markdown = report_markdown(report)
    assert "job-r1" in markdown and "Misure" in markdown
    csv_text = export_csv(report)
    assert csv_text.splitlines()[0].startswith("metrica,valore")
    json_path, md_path = write_report(paths.reports_dir, report, job_id="job-r1")
    assert json_path.is_file() and md_path.is_file()
    assert "job-r1" in md_path.read_text(encoding="utf-8")
