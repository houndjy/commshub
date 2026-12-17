"""
CommsHub — Windows Native Desktop Server & System Tray Launcher
Starts the embedded FastAPI/Uvicorn server on 0.0.0.0:8765, opens a clean
standalone App window via Microsoft Edge / Chrome (--app mode, zero .NET /
pythonnet dependency), and stays alive in the Windows System Tray so LAN /
vMix / OBS / iPhone clients stay connected when the window is closed.
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import threading
import time
import traceback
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


def _show_error_box(title: str, message: str) -> None:
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(0, message, title, 0x10)
        except Exception:
            pass


def _setup_logging() -> Path:
    # PyInstaller --windowed sets sys.stdout / sys.stderr to None on Windows,
    # which breaks libraries checking .isatty() (e.g. uvicorn / tqdm).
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
    return log_path


def _is_server_healthy(timeout: float = 0.8) -> bool:
    try:
        with urllib.request.urlopen(f"{BASE_URL}/api/health", timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


def _wait_for_server(timeout_sec: float = 25.0) -> bool:
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        if _is_server_healthy(timeout=1.0):
            return True
        time.sleep(0.25)
    return False


def _find_app_browser() -> str | None:
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    local_app = os.environ.get("LOCALAPPDATA", "")
    if local_app:
        candidates.extend(
            [
                str(Path(local_app) / "Microsoft" / "Edge" / "Application" / "msedge.exe"),
                str(Path(local_app) / "Google" / "Chrome" / "Application" / "chrome.exe"),
            ]
        )
    for exe in candidates:
        if Path(exe).exists():
            return exe
    for name in ("msedge", "chrome"):
        found = shutil.which(name)
        if found:
            return found
    return None


def _open_app_window(url: str, width: int = 1440, height: int = 900) -> None:
    browser = _find_app_browser()
    if browser:
        try:
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.Popen(
                [browser, f"--app={url}", f"--window-size={width},{height}"],
                creationflags=creationflags,
            )
            return
        except Exception as exc:
            logging.getLogger("commshub.win").warning("Failed to launch app browser: %s", exc)
    webbrowser.open(url)


class EmbeddedServer:
    def __init__(self) -> None:
        self._server = None
        self._thread: threading.Thread | None = None
        self.error: Exception | None = None

    def start(self) -> None:
        import uvicorn
        from main import app  # type: ignore

        config = uvicorn.Config(app, host="0.0.0.0", port=PORT, log_level="info", log_config=None)
        self._server = uvicorn.Server(config)

        def _run() -> None:
            try:
                self._server.run()
            except Exception as exc:
                self.error = exc
                logging.getLogger("commshub.win").exception("Server thread crashed")

        self._thread = threading.Thread(target=_run, daemon=True, name="commshub-uvicorn")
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
    log_path = _setup_logging()
    logger = logging.getLogger("commshub.win")

    # If CommsHub is already running on this port, just open the app window and exit
    if _is_server_healthy(timeout=0.5):
        logger.info("CommsHub already running on %s; opening window.", BASE_URL)
        if os.environ.get("COMMSHUB_HEADLESS_TEST") != "1":
            _open_app_window(BASE_URL)
        return

    server = EmbeddedServer()
    try:
        server.start()
        if not _wait_for_server(timeout_sec=25.0):
            raise RuntimeError(f"CommsHub 서버가 포트 {PORT}에서 시작되지 않았습니다. ({server.error or 'timeout'})")
    except Exception as exc:
        logger.exception("CommsHub startup failed")
        if os.environ.get("COMMSHUB_HEADLESS_TEST") == "1":
            sys.exit(1)
        _show_error_box("CommsHub 실행 오류", f"{exc}\n\n로그 파일: {log_path}")
        return

    # CI smoke-test mode: verify server boots cleanly & responds to /api/health, then exit 0
    if os.environ.get("COMMSHUB_HEADLESS_TEST") == "1":
        logger.info("COMMSHUB_HEADLESS_TEST passed on %s", BASE_URL)
        server.stop()
        return

    _open_app_window(BASE_URL, width=1440, height=900)

    try:
        import pystray

        def _open_main(icon, item):
            _open_app_window(BASE_URL, width=1440, height=900)

        def _open_overlay(icon, item):
            _open_app_window(f"{BASE_URL}/overlay?lang=ko&mode=trans_first&lines=4&font=24", width=800, height=260)

        def _open_browser(icon, item):
            webbrowser.open(BASE_URL)

        def _quit(icon, item):
            icon.stop()
            server.stop()

        menu = pystray.Menu(
            pystray.MenuItem("Open CommsHub Window", _open_main, default=True),
            pystray.MenuItem("Open Overlay Window", _open_overlay),
            pystray.MenuItem("Open in Default Browser", _open_browser),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit CommsHub Server", _quit),
        )
        icon = pystray.Icon("CommsHub", _create_tray_image(), f"CommsHub Server (Port {PORT})", menu)
        icon.run()
    except Exception as exc:
        logger.warning("System tray unavailable (%s); keeping server alive.", exc)
        try:
            while True:
                time.sleep(1.0)
        except KeyboardInterrupt:
            pass
    finally:
        server.stop()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        err = traceback.format_exc()
        logging.getLogger("commshub.win").error(err)
        if os.environ.get("COMMSHUB_HEADLESS_TEST") == "1":
            sys.exit(1)
        _show_error_box("CommsHub 예기치 않은 오류", err)
