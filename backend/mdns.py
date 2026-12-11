from __future__ import annotations

import logging
import socket
import threading
from typing import Optional

logger = logging.getLogger("intercom.mdns")


def get_lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.3)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        try:
            return socket.gethostbyname(socket.gethostname())
        except Exception:
            return "127.0.0.1"


class MDNSAdvertiser:
    """Advertises the Mac server on LAN via Bonjour/mDNS asynchronously so startup never blocks."""

    def __init__(self) -> None:
        self._zc = None
        self._info = None
        self.hostname: str = ""
        self.active: bool = False

    def start(self, service_name: str, port: int) -> None:
        self.stop()
        clean = "".join(c if c.isalnum() or c == "-" else "-" for c in service_name.lower()).strip("-") or "intercom-hub"
        self.hostname = f"{clean}.local"
        threading.Thread(
            target=self._register_bg,
            args=(clean, port),
            daemon=True,
            name="mdns-advertiser",
        ).start()

    def _register_bg(self, clean: str, port: int) -> None:
        try:
            from zeroconf import ServiceInfo, Zeroconf

            ip = get_lan_ip()
            info = ServiceInfo(
                "_http._tcp.local.",
                f"{clean}._http._tcp.local.",
                addresses=[socket.inet_aton(ip)],
                port=port,
                properties={"app": "IntercomAIHub", "version": "1.0"},
                server=f"{self.hostname}.",
            )
            zc = Zeroconf()
            zc.register_service(info, allow_name_change=True)
            self._info = info
            self._zc = zc
            self.active = True
            logger.info("Bonjour/mDNS registered: http://%s:%d (LAN %s)", self.hostname, port, ip)
        except Exception as exc:
            self.active = False
            logger.warning("mDNS advertise skipped: %s", exc)

    def stop(self) -> None:
        if self._zc is not None and self._info is not None:
            try:
                self._zc.unregister_service(self._info)
                self._zc.close()
            except Exception:
                pass
        self._zc = None
        self._info = None
        self.active = False
