"""Scoperta LAN opzionale con mDNS (cap. 8.2).

Spenta di default (`network.mdns = false`): l'inserimento manuale di IP:porta e'
sempre disponibile e non richiede broadcast. Quando attiva, pubblica il servizio
`_meshai._tcp.local.` e cerca hub/nodi nella stessa LAN. La scoperta non avvia
nulla e non contatta Internet; `zeroconf` e' una dipendenza opzionale (`[discovery]`).
"""

from __future__ import annotations

import socket
from typing import Any

from .errors import MeshError

SERVICE_TYPE = "_meshai._tcp.local."


def _require_zeroconf():
    try:
        import zeroconf  # noqa: F401
    except ImportError as exc:  # pragma: no cover - dipendenza opzionale
        raise MeshError(
            "E_NOT_IMPLEMENTED",
            detail=(
                "mDNS non disponibile: installa l'extra 'discovery' "
                "(pip install -e .[discovery]) oppure inserisci IP:porta manualmente"
            ),
        ) from exc
    return zeroconf


class MdnsDiscovery:
    """Pubblicazione/ricerca del servizio MeshAI via mDNS (best effort)."""

    def __init__(self, *, name: str = "meshai", role: str = "hub", port: int = 8789) -> None:
        self.name = name
        self.role = role
        self.port = port
        self._zeroconf = None
        self._service_info = None

    def advertise(self) -> bool:
        """Pubblica il servizio; ritorna False se mDNS non e' disponibile."""
        zeroconf = _require_zeroconf()
        try:
            info = zeroconf.ServiceInfo(
                SERVICE_TYPE,
                f"{self.name}-{self.role}.{SERVICE_TYPE}",
                addresses=[socket.inet_aton(_private_ipv4())],
                port=self.port,
                properties={"role": self.role, "app": "meshai", "protocol": "1"},
            )
            self._zeroconf = zeroconf.Zeroconf()
            self._zeroconf.register_service(info)
            self._service_info = info
            return True
        except Exception:  # pragma: no cover - best effort
            self.stop()
            return False

    def browse(self, timeout: float = 3.0) -> list[dict[str, Any]]:
        """Cerca hub/nodi nella LAN; lista vuota se mDNS non e' disponibile."""
        zeroconf = _require_zeroconf()
        found: list[dict[str, Any]] = []

        class _Listener:
            def add_service(self, zc, service_type, name):  # noqa: ANN001
                info = zc.get_service_info(service_type, name, timeout=int(timeout * 1000))
                if info is None:
                    return
                addresses = [
                    socket.inet_ntoa(address)
                    for address in info.addresses
                    if len(address) == 4
                ]
                found.append(
                    {
                        "name": name,
                        "host": addresses[0] if addresses else None,
                        "port": info.port,
                        "properties": {
                            key.decode("utf-8", "replace"): (
                                value.decode("utf-8", "replace") if value else ""
                            )
                            for key, value in info.properties.items()
                        },
                    }
                )

            def update_service(self, *args, **kwargs):  # noqa: ANN002
                return None

            def remove_service(self, *args, **kwargs):  # noqa: ANN002
                return None

        zc = zeroconf.Zeroconf()
        try:
            zeroconf.ServiceBrowser(zc, SERVICE_TYPE, _Listener())
            import time

            time.sleep(timeout)
        finally:
            zc.close()
        return found

    def stop(self) -> None:
        if self._zeroconf is not None:
            try:
                if self._service_info is not None:
                    self._zeroconf.unregister_service(self._service_info)
                self._zeroconf.close()
            except Exception:  # pragma: no cover
                pass
        self._zeroconf = None
        self._service_info = None


def _private_ipv4() -> str:
    from .platform import private_ip

    return private_ip()
