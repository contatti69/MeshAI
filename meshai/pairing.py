"""Pairing hub<->nodo: codice effimero, PSK, SAS, revoca (cap. 8.1).

Flusso:
1. l'hub genera un codice di 8 cifre (TTL 300 s) e un URI QR con fingerprint;
2. il nodo invia `hello` col codice alla control plane dell'hub;
3. l'hub verifica codice/tentativi/scadenza e risponde con una PSK di 32 byte,
   salvata cifrata nel DB e in chiaro sul nodo con permessi `0600`;
4. entrambi mostrano la **SAS** (6 cifre derivate dalla PSK) per conferma visiva;
5. il nodo resta `pending` finche' il proprietario non lo approva; poi puo'
   ricevere job. La revoca e' immediata.
"""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import secrets

from .config import Config
from .db import Database, utcnow_iso
from .errors import MeshError
from .models import NodeManifest, NodeRecord, PairingCodeView, PairingResult
from .secrets import SecretStore, new_psk

PAIR_CODE_TTL_S = 300
MAX_PAIR_ATTEMPTS = 5
CODE_DIGITS = 8


def generate_pair_code() -> str:
    """Codice numerico di 8 cifre, crittograficamente casuale."""
    return f"{secrets.randbelow(10 ** CODE_DIGITS):0{CODE_DIGITS}d}"


def derive_sas(psk_hex: str) -> str:
    """SAS: 6 cifre derivate dalla PSK (confronto visivo fra le due macchine)."""
    digest = hmac.new(psk_hex.encode("ascii"), b"meshai-sas-v1", hashlib.sha256).digest()
    value = int.from_bytes(digest[:6], "big") % 1_000_000
    return f"{value:06d}"


def pair_uri(host: str, port: int, code: str, fingerprint: str) -> str:
    return f"meshai://pair?host={host}&port={int(port)}&code={code}&fp={fingerprint}"


def render_qr_svg(uri: str) -> str | None:
    """QR in SVG (nessuna risorsa esterna). Se `qrcode` manca, degrada a `None`."""
    try:
        import qrcode
        import qrcode.image.svg
    except ImportError:  # pragma: no cover - dipendenza dichiarata in pyproject
        return None
    try:
        image = qrcode.make(
            uri,
            image_factory=qrcode.image.svg.SvgPathImage,
            box_size=6,
            border=2,
        )
        buffer = io.BytesIO()
        image.save(buffer)
        return buffer.getvalue().decode("utf-8")
    except Exception:  # pragma: no cover - difensivo
        return None


class PairingManager:
    def __init__(
        self,
        db: Database,
        secrets_store: SecretStore,
        config: Config,
        *,
        control_host: str = "127.0.0.1",
        control_port: int = 8789,
        hub_name: str = "",
    ) -> None:
        self.db = db
        self.secrets = secrets_store
        self.config = config
        self.control_host = control_host
        self.control_port = int(control_port)
        self.hub_name = hub_name or "MeshAI hub"

    # -- identita' dell'hub ---------------------------------------------------
    def fingerprint(self) -> str:
        value = self.db.get_meta("pairing_fingerprint")
        if not value:
            value = secrets.token_hex(4)
            self.db.set_meta("pairing_fingerprint", value)
        return value

    # -- codici ---------------------------------------------------------------
    @staticmethod
    def _hash_code(code: str) -> str:
        return hashlib.sha256(f"meshai-pair|{code.strip()}".encode("utf-8")).hexdigest()

    def generate_code(self, ttl_s: int = PAIR_CODE_TTL_S) -> PairingCodeView:
        self.db.execute(
            "DELETE FROM pair_codes WHERE expires_at < ? OR used=1",
            (utcnow_iso(),),
        )
        code = generate_pair_code()
        created = utcnow_iso()
        from datetime import datetime, timedelta, timezone

        expires = (
            datetime.now(timezone.utc) + timedelta(seconds=int(ttl_s))
        ).isoformat(timespec="seconds")
        self.db.execute(
            "INSERT INTO pair_codes(code_hash, created_at, expires_at, used, attempts) "
            "VALUES(?,?,?,0,0) ON CONFLICT(code_hash) DO UPDATE SET "
            "created_at=excluded.created_at, expires_at=excluded.expires_at, "
            "used=0, attempts=0",
            (self._hash_code(code), created, expires),
        )
        uri = pair_uri(self.control_host, self.control_port, code, self.fingerprint())
        self.db.add_event("pairing_code_created", {"expires_at": expires}, actor="hub")
        return PairingCodeView(
            code=code,
            expires_in_s=int(ttl_s),
            expires_at=expires,
            uri=uri,
            fingerprint=self.fingerprint(),
            qr_svg=render_qr_svg(uri),
            control_host=self.control_host,
            control_port=self.control_port,
        )

    def _latest_row(self):
        return self.db.query_one(
            "SELECT * FROM pair_codes ORDER BY created_at DESC LIMIT 1"
        )

    def _verify_code(self, code: str) -> None:
        cleaned = "".join(ch for ch in str(code) if ch.isdigit())
        if len(cleaned) != CODE_DIGITS:
            raise MeshError("E_PAIR_INVALID")
        row = self.db.query_one(
            "SELECT * FROM pair_codes WHERE code_hash=?", (self._hash_code(cleaned),)
        )
        if row is None:
            active = self._latest_row()
            if active is not None:
                if int(active["used"]) == 1:
                    if int(active["attempts"]) >= MAX_PAIR_ATTEMPTS:
                        raise MeshError("E_PAIR_ATTEMPTS")
                    raise MeshError("E_PAIR_INVALID")
                attempts = int(active["attempts"]) + 1
                self.db.execute(
                    "UPDATE pair_codes SET attempts=? WHERE code_hash=?",
                    (attempts, active["code_hash"]),
                )
                if attempts >= MAX_PAIR_ATTEMPTS:
                    self.db.execute(
                        "UPDATE pair_codes SET used=1 WHERE code_hash=?",
                        (active["code_hash"],),
                    )
                    raise MeshError("E_PAIR_ATTEMPTS")
            raise MeshError("E_PAIR_INVALID")
        if int(row["used"]) == 1:
            raise MeshError("E_PAIR_INVALID")
        if int(row["attempts"]) >= MAX_PAIR_ATTEMPTS:
            raise MeshError("E_PAIR_ATTEMPTS")
        if str(row["expires_at"]) < utcnow_iso():
            raise MeshError("E_PAIR_EXPIRED")
        self.db.execute(
            "UPDATE pair_codes SET used=1 WHERE code_hash=?", (row["code_hash"],)
        )

    # -- pairing --------------------------------------------------------------
    def pair_node(
        self,
        code: str,
        manifest: NodeManifest | None = None,
        *,
        node_id: str | None = None,
        name: str = "",
    ) -> PairingResult:
        """Verifica il codice e registra il nodo come `pending` con la sua PSK."""
        self._verify_code(code)
        resolved_id = (
            node_id
            or (manifest.node_id if manifest and manifest.node_id else None)
            or f"nodo-{secrets.token_hex(3)}"
        )
        psk = new_psk()
        fingerprint = self.secrets.fingerprint(psk)
        existing = self.db.query_one("SELECT * FROM nodes WHERE id=?", (resolved_id,))
        if existing is None:
            self.db.execute(
                "INSERT INTO nodes(id, name, os, arch, psk_fingerprint, status, "
                "sovereignty, limits_json, manifest_json, last_seen, created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    resolved_id,
                    name or (manifest.name if manifest else resolved_id),
                    manifest.os if manifest else "unknown",
                    manifest.arch if manifest else "unknown",
                    fingerprint,
                    "pending",
                    manifest.sovereignty if manifest else "open",
                    json.dumps(manifest.limits.model_dump()) if manifest else "{}",
                    manifest.model_dump_json() if manifest else None,
                    utcnow_iso(),
                    utcnow_iso(),
                ),
            )
        else:
            self.db.execute(
                "UPDATE nodes SET name=?, os=?, arch=?, psk_fingerprint=?, status='pending', "
                "manifest_json=?, last_seen=? WHERE id=?",
                (
                    name or (manifest.name if manifest else resolved_id),
                    manifest.os if manifest else existing["os"],
                    manifest.arch if manifest else existing["arch"],
                    fingerprint,
                    manifest.model_dump_json() if manifest else existing["manifest_json"],
                    utcnow_iso(),
                    resolved_id,
                ),
            )
        self.db.execute(
            "INSERT INTO node_secrets(node_id, psk_enc) VALUES(?,?) "
            "ON CONFLICT(node_id) DO UPDATE SET psk_enc=excluded.psk_enc",
            (resolved_id, self.secrets.encrypt(psk)),
        )
        self.db.add_event(
            "node_paired",
            {"node_id": resolved_id, "name": name or resolved_id},
            actor="hub",
        )
        return PairingResult(
            node_id=resolved_id,
            psk=psk,
            sas=derive_sas(psk),
            hub_name=self.hub_name,
            protocol=1,
            hub_url=f"http://{self.control_host}:{self.control_port}",
        )

    # -- accesso e stato ------------------------------------------------------
    def get_psk(self, node_id: str) -> str:
        row = self.db.query_one(
            "SELECT psk_enc FROM node_secrets WHERE node_id=?", (node_id,)
        )
        if row is None:
            raise MeshError("E_NODE_NOT_FOUND")
        return self.secrets.decrypt(row["psk_enc"])

    def authenticate(self, node_id: str, token: str) -> NodeRecord:
        """Autentica un nodo con la sua PSK (Bearer). Restituisce il record."""
        node = self.get_node(node_id)
        if not token:
            raise MeshError("E_AUTH")
        expected = self.get_psk(node_id)
        if not hmac.compare_digest(expected, token):
            raise MeshError("E_AUTH")
        return node

    def get_node(self, node_id: str) -> NodeRecord:
        row = self.db.query_one("SELECT * FROM nodes WHERE id=?", (node_id,))
        if row is None:
            raise MeshError("E_NODE_NOT_FOUND")
        return node_from_row(row)

    def node_sas(self, node_id: str) -> str:
        return derive_sas(self.get_psk(node_id))

    def approve(self, node_id: str) -> NodeRecord:
        node = self.get_node(node_id)
        if node.status == "revoked":
            raise MeshError("E_NODE_NOT_FOUND")
        self.db.execute(
            "UPDATE nodes SET status='online', approved_at=?, last_seen=? WHERE id=?",
            (utcnow_iso(), utcnow_iso(), node_id),
        )
        self.db.add_event("node_approved", {"node_id": node_id}, actor="owner")
        return self.get_node(node_id)

    def revoke(self, node_id: str) -> NodeRecord:
        self.get_node(node_id)
        self.db.execute(
            "UPDATE nodes SET status='revoked' WHERE id=?", (node_id,)
        )
        self.db.execute("DELETE FROM node_secrets WHERE node_id=?", (node_id,))
        self.db.add_event("node_revoked", {"node_id": node_id}, actor="owner")
        return self.get_node(node_id)


def node_from_row(row) -> NodeRecord:
    """Converte una riga DB in `NodeRecord` (tollerante a JSON mancante)."""
    manifest = None
    raw_manifest = row["manifest_json"]
    if raw_manifest:
        try:
            manifest = NodeManifest.model_validate_json(raw_manifest)
        except ValueError:
            manifest = None
    limits = {}
    try:
        limits = json.loads(row["limits_json"] or "{}")
    except ValueError:
        limits = {}
    record = NodeRecord(
        id=row["id"],
        name=row["name"],
        os=row["os"] or "unknown",
        arch=row["arch"] or "unknown",
        psk_fingerprint=row["psk_fingerprint"],
        status=row["status"],
        sovereignty=row["sovereignty"] or "open",
        manifest=manifest,
        last_seen=row["last_seen"],
        approved_at=row["approved_at"],
        created_at=row["created_at"],
    )
    if manifest is not None:
        record.limits = manifest.limits
    return record
