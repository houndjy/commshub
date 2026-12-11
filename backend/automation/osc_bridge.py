from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable, Coroutine, Optional

from pythonosc.dispatcher import Dispatcher
from pythonosc.osc_server import AsyncIOOSCUDPServer
from pythonosc.udp_client import SimpleUDPClient

from models import OSCTarget

logger = logging.getLogger("intercom.osc")


class OSCBridge:
    """Bidirectional OSC over IP for DiGiCo, QLab, grandMA, and Bitfocus Companion."""

    def __init__(self, on_inbound: Callable[[str, list[Any]], Coroutine[Any, Any, None]]):
        self.on_inbound = on_inbound
        self._transport: Any = None
        self._port: Optional[int] = None
        self._clients: dict[tuple[str, int], SimpleUDPClient] = {}
        self.last_error: Optional[str] = None

    async def start_server(self, port: int, enabled: bool = True) -> None:
        self.stop_server()
        if not enabled:
            return
        try:
            disp = Dispatcher()
            disp.set_default_handler(self._handle_osc)
            loop = asyncio.get_running_loop()
            server = AsyncIOOSCUDPServer(("0.0.0.0", port), disp, loop)
            self._transport, _ = await server.create_serve_endpoint()
            self._port = port
            self.last_error = None
            logger.info("OSC inbound UDP listener started on port %d", port)
        except Exception as exc:
            self.last_error = str(exc)
            logger.warning("OSC inbound server failed on port %d: %s", port, exc)

    def stop_server(self) -> None:
        if self._transport is not None:
            try:
                self._transport.close()
            except Exception:
                pass
            self._transport = None
            self._port = None

    def _handle_osc(self, address: str, *args: Any) -> None:
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self.on_inbound(address, list(args)))
        except RuntimeError:
            pass

    def send(self, target: OSCTarget) -> tuple[bool, str]:
        try:
            key = (target.host, target.port)
            client = self._clients.get(key)
            if client is None:
                client = SimpleUDPClient(target.host, target.port)
                self._clients[key] = client
            val: Any = target.args if len(target.args) != 1 else target.args[0]
            client.send_message(target.address, val if target.args else 1)
            msg = f"OSC -> {target.host}:{target.port} {target.address} {target.args}"
            logger.info(msg)
            return True, msg
        except Exception as exc:
            err = f"OSC error ({target.name}): {exc}"
            logger.error(err)
            return False, err

    def status(self) -> dict:
        return {
            "inbound_running": self._transport is not None,
            "inbound_port": self._port,
            "error": self.last_error,
        }
