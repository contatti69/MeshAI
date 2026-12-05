"""Test end-to-end: stack reale hub+nodo su questa macchina e validità UI."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
UI = ROOT / "meshai" / "ui"


@pytest.mark.slow
def test_smoke_e2e_hub_nodo():
    """Due processi MeshAI reali: pairing automatico, nodo online, nessun motore simulato.

    La modalita' `--live` (inferenza reale con engine pack e pesi) si esegue a
    parte: `python scripts/smoke_local.py --live --model <file.gguf>`.
    """
    script = ROOT / "scripts" / "smoke_local.py"
    result = subprocess.run(
        [sys.executable, str(script)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=300,
    )
    output = (result.stdout or "") + (result.stderr or "")
    assert result.returncode == 0, output[-4000:]
    assert "SMOKE OK" in output
    assert "[FAIL]" not in output


def test_ui_json_i18n_valido():
    for lang in ("it", "en"):
        payload = json.loads((UI / "i18n" / f"{lang}.json").read_text(encoding="utf-8"))
        assert "nav" in payload and "common" in payload and "home" in payload


def test_ui_javascript_sintassi():
    node = shutil.which("node")
    if not node:
        pytest.skip("node non disponibile: controllo sintassi JS saltato")
    for name in ("app.js", "core.js", "views.js"):
        result = subprocess.run(
            [node, "--check", str(UI / name)], capture_output=True, text=True, timeout=60
        )
        assert result.returncode == 0, f"{name}: {result.stderr}"
    cdp_script = ROOT / "scripts" / "cdp_ui_check.mjs"
    if cdp_script.is_file():
        result = subprocess.run(
            [node, "--check", str(cdp_script)],
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert result.returncode == 0, f"cdp_ui_check.mjs: {result.stderr}"


def test_ui_accessibilita_minima():
    html = (UI / "index.html").read_text(encoding="utf-8")
    assert 'lang="it"' in html
    assert "skip-link" in html
    assert 'aria-live="polite"' in html
    assert 'id="view" tabindex="-1"' in html
    assert 'id="node-name"' in html
    css = (UI / "app.css").read_text(encoding="utf-8")
    assert ":focus-visible" in css
    assert "prefers-reduced-motion" in css
    assert 'data-theme="light"' in css or 'html[data-theme="light"]' in css
