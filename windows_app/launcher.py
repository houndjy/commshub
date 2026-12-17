"""
CommsHub — Windows Native Desktop Server & Operator Shell
Launches the embedded FastAPI/Uvicorn server on localhost:8765, opens a native
Edge WebView2 window (pywebview), and keeps the server alive in the Windows
System Tray when the window is closed (so LAN / iPhone / Remote viewers stay connected).
"""
from __future__ import annotations

import logging
import os
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

# Ensure backend/ is importable both from source and inside a PyInstaller bundle
if getattr(sys, "frozen", False):
    BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    APP_DIR = Path(sys.executable).resolve().parent
    BACKEND_DIR = BUNDLE_DIR / "backend"
else:
    APP_DIR = Path(__file__).resolve().parent.parent
    BACKEND_DIR = APP_DIR / "backend"

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

PORT = int(os.environ.get("COMMSHUB_PORT", "8765"))
BASE_URL = f"http://127.0.0.1:{PORT}"


def _setup_logging() -> None:
    # PyInstaller --windowed sets sys.stdout / sys.stderr to None on Windows,
    # which breaks libraries checking .isatty() (e.g. uvicorn / tqdm / rich).
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")

    data_dir = APP_DIR / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    log_path = data_dir / "server.log"
    handlers: list[logging.Handler] = [logging.FileHandler(log_path, encoding="utf-8")]
    if getattr(sys.stdout, "name", None) != os.devnull:
        handlers.append(logging.StreamHandler(sys.stdout))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=handlers,
        force=True,
    )


def _wait_for_server(timeout_sec: float = 20.0) -> bool:
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"{BASE_URL}/api/health", timeout=1.0) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            time.sleep(0.25)
    return False


class EmbeddedServer:
    def __init__(self) -> None:
        self._server = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        import uvicorn
        from main import app  # type: ignore

        config = uvicorn.Config(app, host="0.0.0.0", port=PORT, log_level="info", log_config=None)
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self._server.run, daemon=True, name="commshub-uvicorn")
        self._thread.start()

    def stop(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=3.0)


def _create_tray_image():
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (64, 64), (15, 23, 42, 255))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((4, 4, 60, 60), radius=14, fill=(14, 165, 233, 255))
    draw.ellipse((20, 14, 44, 40), fill=(255, 255, 255, 255))
    draw.rectangle((29, 40, 35, 50), fill=(255, 255, 255, 255))
    draw.rectangle((20, 48, 44, 53), fill=(255, 255, 255, 255))
    return img


def main() -> None:
    _setup_logging()
    server = EmbeddedServer()
    server.start()
    _wait_for_server()

    try:
        import webview
    except Exception:
        # Fallback if pywebview is not installed: open default browser and keep server alive
        webbrowser.open(BASE_URL)
        try:
            while True:
                time.sleep(1.0)
        except KeyboardInterrupt:
            server.stop()
        return

    quitting = {"flag": False}
    overlay_win = {"ref": None}

    window = webview.create_window(
        "CommsHub — Live Intercom AI Hub",
        url=BASE_URL,
        width=1440,
        height=900,
        min_size=(1024, 680),
        background_color="#0b101d",
    )

    def on_closing():
        if quitting["flag"]:
            return True
        # Keep server running in background tray; hide main window instead of killing LAN clients
        window.hide()
        return False

    window.events.closing += on_closing

    def toggle_overlay() -> None:
        if overlay_win["ref"] is not None:
            try:
                overlay_win["ref"].destroy()
            except Exception:
                pass
            overlay_win["ref"] = None
            return
        overlay_win["ref"] = webview.create_window(
            "CommsHub Overlay",
            url=f"{BASE_URL}/overlay",
            width=760,
            height=240,
            on_top=True,
            frameless=True,
            transparent=True,
        )

    def start_tray() -> None:
        try:
            import pystray

            def _show(icon, item):
                window.show()

            def _browser(icon, item):
                webbrowser.open(BASE_URL)

            def _overlay(icon, item):
                toggle_overlay()

            def _quit(icon, item):
                quitting["flag"] = True
                icon.stop()
                try:
                    if overlay_win["ref"] is not None:
                        overlay_win["ref"].destroy()
                except Exception:
                    pass
                try:
                    window.destroy()
                except Exception:
                    pass
                server.stop()

            menu = pystray.Menu(
                pystray.MenuItem("Open CommsHub Window", _show, default=True),
                pystray.MenuItem("Toggle Floating Overlay", _overlay),
                pystray.MenuItem("Open in Browser", _browser),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Quit CommsHub Server", _quit),
            )
            icon = pystray.Icon("CommsHub", _create_tray_image(), "CommsHub Server (Port 8765)", menu)
            icon.run()
        except Exception as exc:
            logging.getLogger("commshub.win").warning("System tray unavailable: %s", exc)

    threading.Thread(target=start_tray, daemon=True, name="commshub-tray").start()
    try:
        webview.start(debug=False)
    finally:
        server.stop()


if __name__ == "__main__":
    main()
