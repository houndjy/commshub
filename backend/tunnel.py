from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Callable, Coroutine, Optional

logger = logging.getLogger("intercom.tunnel")

TRYCLOUDFLARE_RE = re.compile(r"(https://[a-zA-Z0-9-]+\.trycloudflare\.com)")


def find_cloudflared() -> Optional[str]:
    found = shutil.which("cloudflared")
    if found:
        return found
    candidates = [
        "/opt/homebrew/bin/cloudflared",
        "/usr/local/bin/cloudflared",
        "/usr/bin/cloudflared",
    ]
    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA", "")
        candidates = [
            r"C:\Program Files\cloudflared\cloudflared.exe",
            r"C:\Program Files (x86)\cloudflared\cloudflared.exe",
            str(Path(local_app) / "Microsoft" / "WinGet" / "Links" / "cloudflared.exe") if local_app else "",
        ] + candidates
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return candidate
    return None


class CloudflareTunnelManager:
    """Manages an on-demand Cloudflare Quick Tunnel (cloudflared) for zero-config HTTPS external access."""

    def __init__(self, on_change: Callable[[], Coroutine[Any, Any, None]]) -> None:
        self.on_change = on_change
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._proc: Optional[subprocess.Popen] = None
        self._lock = threading.Lock()
        self.state: str = "stopped"  # stopped | starting | running | error
        self.public_url: Optional[str] = None
        self.last_error: Optional[str] = None

    def attach_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def status(self) -> dict[str, Any]:
        bin_path = find_cloudflared()
        return {
            "installed": bin_path is not None,
            "state": self.state,
            "public_url": self.public_url,
            "error": self.last_error,
        }

    def start(self, port: int) -> dict[str, Any]:
        self.stop()
        bin_path = find_cloudflared()
        if not bin_path:
            self.state = "error"
            hint = "winget install Cloudflare.cloudflared" if sys.platform == "win32" else "brew install cloudflared"
            self.last_error = f"cloudflared가 설치되어 있지 않습니다. ({hint})"
            return self.status()

        try:
            self.state = "starting"
            self.public_url = None
            self.last_error = None
            proc = subprocess.Popen(
                [bin_path, "tunnel", "--url", f"http://127.0.0.1:{port}", "--no-autoupdate"],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
            with self._lock:
                self._proc = proc
            threading.Thread(target=self._reader_loop, args=(proc,), daemon=True, name="cloudflared-reader").start()
            logger.info("Starting Cloudflare Quick Tunnel -> http://127.0.0.1:%d", port)
        except Exception as exc:
            self.state = "error"
            self.last_error = str(exc)
            logger.error("Failed to start cloudflared: %s", exc)
        return self.status()

    def stop(self) -> dict[str, Any]:
        with self._lock:
            proc = self._proc
            self._proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        self.state = "stopped"
        self.public_url = None
        self.last_error = None
        return self.status()

    def _notify(self) -> None:
        if self._loop is not None:
            asyncio.run_coroutine_threadsafe(self.on_change(), self._loop)

    def _reader_loop(self, proc: subprocess.Popen) -> None:
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                m = TRYCLOUDFLARE_RE.search(line)
                if m and not self.public_url:
                    self.public_url = m.group(1)
                    self.state = "running"
                    self.last_error = None
                    logger.info("Cloudflare Tunnel ready: %s", self.public_url)
                    self._notify()
        except Exception as exc:
            logger.debug("cloudflared reader ended: %s", exc)
        finally:
            code = proc.poll()
            with self._lock:
                still_mine = self._proc is proc
                if still_mine:
                    self._proc = None
            if still_mine and self.state != "stopped":
                if not self.public_url:
                    self.state = "error"
                    self.last_error = f"cloudflared가 종료되었습니다 (exit {code})"
                else:
                    self.state = "stopped"
                    self.public_url = None
                self._notify()
