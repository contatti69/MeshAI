"""Pairing hub<->nodo: **automatico in locale**, a **codice per il remoto** (cap. 8.1).

Due procedure distinte, scelte dalla provenienza del collegamento:

1. **Locale (stesso PC o stessa LAN privata)** — autenticazione immediata, senza
   codice: l'hub riconosce l'indirizzo del client (loopback o stessa /24) e
   consegna subito una PSK al nodo; il nodo risulta ``online`` e approvato. E' il
   caso normale quando si avvia MeshAI sui propri computer: l'app "vede" il nodo
   e lo autentica da sola.
2. **Remota (Internet, Tailscale/VPN, GUI web da fuori)** — codice effimero di 8
   cifre (TTL configurabile, tentativi limitati, monouso), verifica
   dell'**impronta** dell'hub contro quella del QR/URI, **SAS** di 6 cifre per il
   confronto visivo/canale separato e **approvazione** esplicita del proprietario.

Il codice non e' piu' il modo predefinito per collegare i nodi locali: serve solo
ai collegamenti remoti. In entrambi i casi la PSK e' di 32 byte, salvata cifrata
nel DB dell'hub e in chiaro ``0600`` sul nodo; la revoca e' immediata.
"""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import secrets
from urllib.parse import parse_qs, urlparse

from .config import Config
from .db import Database, utcnow_iso
from .errors import MeshError
from .localnet import is_local_address
from .models import NodeManifest, NodeRecord, PairingCodeView, PairingResult
from .secrets import SecretStore, new_psk

PAIR_CODE_TTL_S = 300
MAX_PAIR_ATTEMPTS = 5
CODE_DIGITS = 8
#: modalita' dichiarate nel risultato di accoppiamento
MODE_AUTO_LOCAL = "auto-local"
MODE_CODE = "code"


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


def parse_pair_uri(uri: str) -> dict[str, str]:
    """Estrae host/porta/codice/impronta da un URI `meshai://pair?...` o da un URL.

    Accetta anche ``meshai://pair?host=...&code=...&fp=...`` copiato dal QR della
    GUI e i vecchi URL ``http(s)://host:porta`` (senza codice). Solleva
    ``E_PAIR_INVALID`` se il codice non ha 8 cifre.
    """
    text = str(uri or "").strip()
    if not text:
        raise MeshError("E_PAIR_INVALID", detail="URI di accoppiamento vuoto")
    parsed = urlparse(text if "://" in text else f"meshai://pair?{text.lstrip('?')}")
    values = {key: items[0] for key, items in parse_qs(parsed.query).items() if items}
    code = "".join(ch for ch in str(values.get("code") or "") if ch.isdigit())
    if code and len(code) != CODE_DIGITS:
        raise MeshError("E_PAIR_INVALID", detail="il codice deve avere 8 cifre")
    host = str(values.get("host") or parsed.hostname or "").strip()
    port = str(values.get("port") or parsed.port or "")
    if not host and parsed.scheme in {"http", "https"}:
        host = parsed.hostname or ""
        port = port or str(parsed.port or "")
    return {
        "host": host,
        "port": port,
        "code": code,
        "fp": str(values.get("fp") or ""),
        "scheme": parsed.scheme if parsed.scheme in {"http", "https"} else "http",
        "uri": text,
    }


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


def verify_hub_fingerprint(expected: str, actual: str) -> None:
    """Verifica l'impronta dell'hub: se il chiamante la conosce, deve combaciare."""
    wanted = str(expected or "").strip().lower()
    if not wanted:
        return
    got = str(actual or "").strip().lower()
    if not got or not hmac.compare_digest(wanted, got):
        raise MeshError("E_PAIR_FINGERPRINT")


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
        local_addresses: list[str] | None = None,
        extra_local_cidrs: list[str] | None = None,
    ) -> None:
        self.db = db
        self.secrets = secrets_store
        self.config = config
        self.control_host = control_host
        self.control_port = int(control_port)
        self.hub_name = hub_name or "MeshAI hub"
        #: indirizzi che identificano la LAN dell'hub (per distinguere locale/remoto)
        self.local_addresses = list(local_addresses or [])
        self.extra_local_cidrs = list(extra_local_cidrs or [])

    # -- configurazione -------------------------------------------------------
    @property
    def auto_local(self) -> bool:
        return bool(getattr(self.config.pairing, "auto_local", True))

    @property
    def code_ttl_s(self) -> int:
        return int(getattr(self.config.pairing, "code_ttl_s", PAIR_CODE_TTL_S))

    @property
    def max_attempts(self) -> int:
        return int(getattr(self.config.pairing, "max_attempts", MAX_PAIR_ATTEMPTS))

    @property
    def require_approval_remote(self) -> bool:
        return bool(getattr(self.config.pairing, "require_approval_remote", True))

    def is_local_client(self, host: str | None) -> bool:
        """`True` se il collegamento arriva dallo stesso PC o dalla LAN dell'hub."""
        return is_local_address(
            host,
            local_addresses=self.local_addresses,
            extra_cidrs=self.extra_local_cidrs,
        )

    # -- identita' dell'hub ---------------------------------------------------
    def fingerprint(self) -> str:
        value = self.db.get_meta("pairing_fingerprint")
        if not value:
            value = secrets.token_hex(4)
            self.db.set_meta("pairing_fingerprint", value)
        return value

    def verify_fingerprint(self, expected: str) -> None:
        verify_hub_fingerprint(expected, self.fingerprint())

    # -- codici (solo collegamenti remoti) ------------------------------------
    @staticmethod
    def _hash_code(code: str) -> str:
        return hashlib.sha256(f"meshai-pair|{code.strip()}".encode("utf-8")).hexdigest()

    def generate_code(self, ttl_s: int | None = None) -> PairingCodeView:
        ttl = int(ttl_s if ttl_s is not None else self.code_ttl_s)
        self.db.execute(
            "DELETE FROM pair_codes WHERE expires_at < ? OR used=1",
            (utcnow_iso(),),
        )
        code = generate_pair_code()
        created = utcnow_iso()
        from datetime import datetime, timedelta, timezone

        expires = (
            datetime.now(timezone.utc) + timedelta(seconds=int(ttl))
        ).isoformat(timespec="seconds")
        self.db.execute(
            "INSERT INTO pair_codes(code_hash, created_at, expires_at, used, attempts) "
            "VALUES(?,?,?,0,0) ON CONFLICT(code_hash) DO UPDATE SET "
            "created_at=excluded.created_at, expires_at=excluded.expires_at, "
            "used=0, attempts=0",
            (self._hash_code(code), created, expires),
        )
        uri = pair_uri(self.control_host, self.control_port, code, self.fingerprint())
        self.db.add_event(
            "pairing_code_created",
            {"expires_at": expires, "scope": "remote", "ttl_s": ttl},
            actor="hub",
        )
        return PairingCodeView(
            code=code,
            expires_in_s=ttl,
            expires_at=expires,
            uri=uri,
            fingerprint=self.fingerprint(),
            qr_svg=render_qr_svg(uri),
            control_host=self.control_host,
            control_port=self.control_port,
            scope="remote",
            auto_local=self.auto_local,
            message=(
                "Codice per collegamenti REMOTI (web/Internet/VPN). I nodi MeshAI "
                "locali si autenticano da soli, senza codice."
            ),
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
                    if int(active["attempts"]) >= self.max_attempts:
                        raise MeshError("E_PAIR_ATTEMPTS")
                    raise MeshError("E_PAIR_INVALID")
                attempts = int(active["attempts"]) + 1
                self.db.execute(
                    "UPDATE pair_codes SET attempts=? WHERE code_hash=?",
                    (attempts, active["code_hash"]),
                )
                if attempts >= self.max_attempts:
                    self.db.execute(
                        "UPDATE pair_codes SET used=1 WHERE code_hash=?",
                        (active["code_hash"],),
                    )
                    self.db.add_event(
                        "pairing_code_exhausted",
                        {"attempts": attempts},
                        actor="hub",
                    )
                    raise MeshError("E_PAIR_ATTEMPTS")
            raise MeshError("E_PAIR_INVALID")
        if int(row["used"]) == 1:
            raise MeshError("E_PAIR_INVALID")
        if int(row["attempts"]) >= self.max_attempts:
            raise MeshError("E_PAIR_ATTEMPTS")
        if str(row["expires_at"]) < utcnow_iso():
            raise MeshError("E_PAIR_EXPIRED")
        self.db.execute(
            "UPDATE pair_codes SET used=1 WHERE code_hash=?", (row["code_hash"],)
        )

    # -- registrazione del nodo (comune alle due procedure) -------------------
    def _store_node(
        self,
        *,
        resolved_id: str,
        manifest: NodeManifest | None,
        name: str,
        fingerprint: str,
        psk: str,
        approved: bool,
    ) -> None:
        now = utcnow_iso()
        status = "online" if approved else "pending"
        approved_at = now if approved else None
        existing = self.db.query_one("SELECT * FROM nodes WHERE id=?", (resolved_id,))
        display_name = name or (manifest.name if manifest else resolved_id)
        os_name = manifest.os if manifest else "unknown"
        arch = manifest.arch if manifest else "unknown"
        sovereignty = manifest.sovereignty if manifest else "open"
        limits_json = json.dumps(manifest.limits.model_dump()) if manifest else "{}"
        manifest_json = manifest.model_dump_json() if manifest else None
        if existing is None:
            self.db.execute(
                "INSERT INTO nodes(id, name, os, arch, psk_fingerprint, status, "
                "sovereignty, limits_json, manifest_json, last_seen, approved_at, created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    resolved_id,
                    display_name,
                    os_name,
                    arch,
                    fingerprint,
                    status,
                    sovereignty,
                    limits_json,
                    manifest_json,
                    now,
                    approved_at,
                    now,
                ),
            )
        else:
            self.db.execute(
                "UPDATE nodes SET name=?, os=?, arch=?, psk_fingerprint=?, status=?, "
                "sovereignty=?, limits_json=?, manifest_json=?, last_seen=?, "
                "approved_at=? WHERE id=?",
                (
                    display_name,
                    os_name,
                    arch,
                    fingerprint,
                    status,
                    sovereignty,
                    limits_json,
                    manifest_json if manifest else existing["manifest_json"],
                    now,
                    approved_at,
                    resolved_id,
                ),
            )
        self.db.execute(
            "INSERT INTO node_secrets(node_id, psk_enc) VALUES(?,?) "
            "ON CONFLICT(node_id) DO UPDATE SET psk_enc=excluded.psk_enc",
            (resolved_id, self.secrets.encrypt(psk)),
        )

    def _resolve_node_id(
        self,
        node_id: str | None,
        manifest: NodeManifest | None,
    ) -> str:
        return (
            node_id
            or (manifest.node_id if manifest and manifest.node_id else None)
            or f"nodo-{secrets.token_hex(3)}"
        )

    # -- procedura A: locale, automatica (nessun codice) ----------------------
    def pair_node_local(
        self,
        manifest: NodeManifest | None = None,
        *,
        node_id: str | None = None,
        name: str = "",
        address: str = "",
    ) -> PairingResult:
        """Autentica subito un nodo locale: nessun codice, nodo gia' approvato."""
        if not self.auto_local:
            raise MeshError(
                "E_PAIR_CODE_REQUIRED",
                detail="pairing.auto_local e' disattivato: serve il codice",
            )
        resolved_id = self._resolve_node_id(node_id, manifest)
        existing = self.db.query_one(
            "SELECT status FROM nodes WHERE id=?", (resolved_id,)
        )
        if existing is not None and str(existing["status"]) == "revoked":
            # La revoca e' una decisione esplicita del proprietario: l'autenticazione
            # automatica non deve "resuscitare" il nodo. Serve un nuovo codice.
            self.db.add_event(
                "node_auto_pair_denied",
                {
                    "node_id": resolved_id,
                    "address": str(address or ""),
                    "reason": "revoked",
                },
                actor="hub",
            )
            raise MeshError(
                "E_PAIR_REVOKED",
                detail="nodo revocato: serve un nuovo codice generato dal proprietario",
            )
        psk = new_psk()
        fingerprint = self.secrets.fingerprint(psk)
        self._store_node(
            resolved_id=resolved_id,
            manifest=manifest,
            name=name,
            fingerprint=fingerprint,
            psk=psk,
            approved=True,
        )
        self.db.add_event(
            "node_auto_paired",
            {
                "node_id": resolved_id,
                "name": name or resolved_id,
                "address": str(address or ""),
                "mode": MODE_AUTO_LOCAL,
            },
            actor="hub",
        )
        return PairingResult(
            node_id=resolved_id,
            psk=psk,
            sas=derive_sas(psk),
            hub_name=self.hub_name,
            protocol=1,
            hub_url=f"http://{self.control_host}:{self.control_port}",
            fingerprint=self.fingerprint(),
            mode=MODE_AUTO_LOCAL,
            status="online",
            auto=True,
            approved=True,
            message=(
                "nodo locale autenticato automaticamente: nessun codice richiesto"
            ),
        )

    # -- procedura B: remota, codice effimero + approvazione ------------------
    def pair_node(
        self,
        code: str,
        manifest: NodeManifest | None = None,
        *,
        node_id: str | None = None,
        name: str = "",
        address: str = "",
    ) -> PairingResult:
        """Verifica il codice remoto e registra il nodo come `pending` con la PSK.

        Il codice e' l'unica via per un collegamento **remoto**. Se il nodo era
        stato revocato in precedenza, il nuovo codice non lo riattiva da solo: il
        nodo torna `pending` e serve una nuova approvazione esplicita del
        proprietario (con confronto della SAS).
        """
        self._verify_code(code)
        resolved_id = self._resolve_node_id(node_id, manifest)
        existing = self.db.query_one(
            "SELECT status FROM nodes WHERE id=?", (resolved_id,)
        )
        revoked_before = bool(existing is not None and str(existing["status"]) == "revoked")
        approved = not self.require_approval_remote and not revoked_before
        psk = new_psk()
        fingerprint = self.secrets.fingerprint(psk)
        self._store_node(
            resolved_id=resolved_id,
            manifest=manifest,
            name=name,
            fingerprint=fingerprint,
            psk=psk,
            approved=approved,
        )
        self.db.add_event(
            "node_paired",
            {
                "node_id": resolved_id,
                "name": name or resolved_id,
                "address": str(address or ""),
                "mode": MODE_CODE,
                "scope": "remote",
                "approved": approved,
                "reapproval_required": revoked_before,
            },
            actor="hub",
        )
        return PairingResult(
            node_id=resolved_id,
            psk=psk,
            sas=derive_sas(psk),
            hub_name=self.hub_name,
            protocol=1,
            hub_url=f"http://{self.control_host}:{self.control_port}",
            fingerprint=self.fingerprint(),
            mode=MODE_CODE,
            status="online" if approved else "pending",
            auto=False,
            approved=approved,
            message=(
                "nodo revocato in precedenza: in attesa di una NUOVA approvazione "
                "del proprietario (confronta la SAS)"
                if revoked_before
                else (
                    "nodo remoto collegato: in attesa di approvazione del proprietario"
                    if not approved
                    else "nodo remoto collegato e approvato"
                )
            ),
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
