"""Test pairing (codice, PSK, SAS, revoca) e segreti a riposo."""

from __future__ import annotations

import pytest

from meshai.errors import MeshError
from meshai.pairing import (
    MAX_PAIR_ATTEMPTS,
    PairingManager,
    derive_sas,
    generate_pair_code,
    pair_uri,
    render_qr_svg,
)
from meshai.secrets import SecretStore, new_psk


def test_codice_8_cifre():
    code = generate_pair_code()
    assert len(code) == 8 and code.isdigit()
    assert generate_pair_code() != code


def test_pair_uri_contiene_tutto():
    uri = pair_uri("192.168.1.10", 8789, "12345678", "ab12cd34")
    assert uri.startswith("meshai://pair?")
    assert "host=192.168.1.10" in uri
    assert "port=8789" in uri
    assert "code=12345678" in uri
    assert "fp=ab12cd34" in uri


def test_qr_svg_generato():
    svg = render_qr_svg("meshai://pair?code=12345678")
    if svg is not None:
        assert "<svg" in svg


def test_sas_deterministica():
    psk = new_psk()
    sas = derive_sas(psk)
    assert len(sas) == 6 and sas.isdigit()
    assert derive_sas(psk) == sas
    assert derive_sas(new_psk()) != sas


def test_genera_codice_con_scadenza(pairing):
    view = pairing.generate_code()
    assert view.code.isdigit() and len(view.code) == 8
    assert view.expires_in_s == 300
    assert view.fingerprint
    assert view.uri.endswith(f"code={view.code}&fp={view.fingerprint}")


def test_pairing_completo(pairing, db, secrets_store):
    code = pairing.generate_code().code
    result = pairing.pair_node(code, node_id="nodo-abc")
    assert result.node_id == "nodo-abc"
    assert len(result.psk) == 64
    assert result.sas == derive_sas(result.psk)
    assert result.hub_name
    node = pairing.get_node("nodo-abc")
    assert node.status == "pending"
    # PSK cifrata a riposo
    row = db.query_one("SELECT psk_enc FROM node_secrets WHERE node_id=?", ("nodo-abc",))
    assert row is not None
    assert row["psk_enc"] != result.psk
    assert secrets_store.decrypt(row["psk_enc"]) == result.psk
    assert pairing.get_psk("nodo-abc") == result.psk


def test_codice_monouso(pairing):
    code = pairing.generate_code().code
    pairing.pair_node(code, node_id="nodo-1")
    with pytest.raises(MeshError) as info:
        pairing.pair_node(code, node_id="nodo-2")
    assert info.value.code == "E_PAIR_INVALID"


def test_codice_errato_tentativi_limitati(pairing):
    pairing.generate_code()
    for _ in range(MAX_PAIR_ATTEMPTS):
        with pytest.raises(MeshError):
            pairing.pair_node("00000000", node_id="nodo-x")
    with pytest.raises(MeshError) as info:
        pairing.pair_node("00000000", node_id="nodo-x")
    assert info.value.code == "E_PAIR_ATTEMPTS"


def test_codice_scaduto(pairing, db):
    code = pairing.generate_code().code
    db.execute("UPDATE pair_codes SET expires_at='2000-01-01T00:00:00+00:00'")
    with pytest.raises(MeshError) as info:
        pairing.pair_node(code, node_id="nodo-x")
    assert info.value.code == "E_PAIR_EXPIRED"


def test_autenticazione_nodo(pairing):
    code = pairing.generate_code().code
    result = pairing.pair_node(code, node_id="nodo-auth")
    node = pairing.authenticate("nodo-auth", result.psk)
    assert node.id == "nodo-auth"
    with pytest.raises(MeshError) as info:
        pairing.authenticate("nodo-auth", "0" * 64)
    assert info.value.code == "E_AUTH"
    with pytest.raises(MeshError) as info:
        pairing.authenticate("nodo-auth", "")
    assert info.value.code == "E_AUTH"
    with pytest.raises(MeshError) as info:
        pairing.authenticate("nodo-sconosciuto", result.psk)
    assert info.value.code == "E_NODE_NOT_FOUND"


def test_approvazione_e_revoca(pairing):
    code = pairing.generate_code().code
    pairing.pair_node(code, node_id="nodo-rev")
    approved = pairing.approve("nodo-rev")
    assert approved.status == "online"
    revoked = pairing.revoke("nodo-rev")
    assert revoked.status == "revoked"
    with pytest.raises(MeshError):
        pairing.get_psk("nodo-rev")


def test_secret_store_roundtrip(paths):
    store = SecretStore(paths.secret_file)
    token = store.encrypt("segreto-123")
    assert token != "segreto-123"
    assert store.decrypt(token) == "segreto-123"
    assert paths.secret_file.is_file()


def test_fingerprint_stabile(paths):
    store = SecretStore(paths.secret_file)
    first = store.fingerprint("abc")
    second = store.fingerprint("abc")
    assert first == second
    assert first != "abc"
    assert len(first) == 16


def test_ricevuta_revocato_non_autentica(pairing):
    code = pairing.generate_code().code
    result = pairing.pair_node(code, node_id="nodo-r2")
    pairing.revoke("nodo-r2")
    with pytest.raises(MeshError) as info:
        pairing.authenticate("nodo-r2", result.psk)
    assert info.value.code == "E_NODE_NOT_FOUND"
