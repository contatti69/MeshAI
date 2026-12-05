"""Test configurazione: default, validazione, roundtrip TOML, backup."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from meshai.config import (
    Config,
    NetworkSection,
    default_config,
    effective_models_dir,
    load_config,
    reset_config,
    save_config,
    toml_dumps,
)
from meshai.errors import MeshError


def test_default_config_coerente():
    config = default_config()
    assert config.network.gui_host == "127.0.0.1"
    assert config.network.gui_port == 8788
    assert config.network.control_port == 8789
    assert config.network.node_port == 8790
    assert config.network.control_host == "lan"
    assert config.network.rpc_transport == "clear"
    assert config.engine.margin_vram == 0.15
    assert config.federation.enabled is False
    assert config.app.language == "it"


def test_gui_loopback_obbligatorio():
    with pytest.raises(ValidationError):
        NetworkSection(gui_host="0.0.0.0")
    with pytest.raises(ValidationError):
        NetworkSection(gui_host="192.168.1.10")


def test_zero_network_host_vietato():
    with pytest.raises(ValidationError):
        NetworkSection(control_host="0.0.0.0")
    with pytest.raises(ValidationError):
        NetworkSection(node_host="0.0.0.0")


def test_bind_generico_solo_con_optin():
    # opt-in esplicito: control plane su tutte le interfacce (nodi remoti)
    section = NetworkSection(control_host="0.0.0.0", allow_generic_bind=True)
    assert section.control_host == "0.0.0.0"
    # il nodo non puo' usare il bind generico nemmeno con opt-in
    with pytest.raises(ValidationError):
        NetworkSection(
            node_host="0.0.0.0",
            allow_generic_bind=True,
        )
    # la GUI resta sempre su loopback
    with pytest.raises(ValidationError):
        NetworkSection(
            gui_host="0.0.0.0",
            control_host="0.0.0.0",
            allow_generic_bind=True,
        )


def test_porte_validati():
    for port in (0, 70000, -1):
        with pytest.raises(ValidationError):
            NetworkSection(gui_port=port)
    network = NetworkSection(rpc_base_port=60000, rpc_port_count=10)
    assert list(network.rpc_ports()) == list(range(60000, 60010))


def test_margine_vram_range():
    from meshai.config import EngineSection

    with pytest.raises(ValidationError):
        EngineSection(margin_vram=0.9)
    assert EngineSection(margin_vram=0.2).margin_vram == 0.2


def test_load_crea_e_rilegge(paths):
    config = load_config(paths)
    assert paths.config_file.is_file()
    config.app.language = "en"
    config.network.gui_port = 9999
    save_config(config, paths)
    reloaded = load_config(paths)
    assert reloaded.app.language == "en"
    assert reloaded.network.gui_port == 9999


def test_save_crea_backup(paths, config):
    save_config(config, paths)
    config.app.theme = "light"
    save_config(config, paths)
    backups = list(paths.config_file.parent.glob("config.toml.bak-*"))
    assert backups, "atteso un backup config.bak-<ts>"


def test_toml_invalido_errore_tipizzato(paths):
    paths.config_file.parent.mkdir(parents=True, exist_ok=True)
    paths.config_file.write_text("questo non e' toml [[[", encoding="utf-8")
    with pytest.raises(MeshError) as info:
        load_config(paths)
    assert info.value.code == "E_VALIDATION"


def test_config_semanticamente_invalida(paths):
    paths.config_file.parent.mkdir(parents=True, exist_ok=True)
    paths.config_file.write_text(
        '[network]\ngui_host = "0.0.0.0"\n', encoding="utf-8"
    )
    with pytest.raises(MeshError) as info:
        load_config(paths)
    assert info.value.code == "E_VALIDATION"
    assert "gui_host" in (info.value.detail or "")


def test_reset_config(paths):
    config = load_config(paths)
    config.app.language = "en"
    save_config(config, paths)
    reset = reset_config(paths)
    assert reset.app.language == "it"
    assert load_config(paths).app.language == "it"


def test_models_dir_override(paths):
    config = default_config()
    assert effective_models_dir(config, paths) == paths.models_dir
    config.storage.models_dir = str(paths.data_dir / "custom-models")
    assert effective_models_dir(config, paths).name == "custom-models"


def test_toml_dumps_escapa_stringhe():
    text = toml_dumps({"app": {"language": "it", "theme": "dark"}, "x": 1, "flag": True})
    assert 'language = "it"' in text
    assert "flag = true" in text
    assert text.endswith("\n")


def test_env_config_override(tmp_path, monkeypatch):
    custom = tmp_path / "custom.toml"
    monkeypatch.setenv("MESHAI_CONFIG", str(custom))
    monkeypatch.delenv("MESHAI_HOME", raising=False)
    from meshai.paths import resolve_paths

    paths = resolve_paths()
    assert paths.config_file == custom
