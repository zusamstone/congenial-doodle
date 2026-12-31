"""
Starts Congenial Doodle and shows its window. The Windows program runs this file.

On Windows the interface has a window of its own, drawn by the WebView2 component
that comes with Windows. Elsewhere, or without that component, a browser shows it.
"""
import os
import sys

if sys.stdout is None or sys.stderr is None:
    # A Windows program without a console has nowhere to print, which some libraries
    # don't expect.
    sys.stdout = sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115

import argparse
import logging
import shutil
import socket
import subprocess
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any, Optional

import httpx
import uvicorn
from loguru import logger

from utils import folder_dialog
from utils.portable_paths import get_data_dir, get_interface_dir, get_logs_dir

NAME = "Congenial Doodle"
HOST = "127.0.0.1"
PREFERRED_PORT = 8000
START_TIMEOUT = 60
# The installer looks for this, to ask the person to close the app first.
MUTEX = "CongenialDoodleIsRunning"

SPLASH = """<!doctype html><html><body style="margin:0;height:100vh;display:grid;
place-items:center;font:15px 'Segoe UI',system-ui,sans-serif;background:Canvas;color:GrayText;
color-scheme:light dark"><div style="max-width:32em;padding:2em;text-align:center">{}<p>{}</p>
</div></body></html>"""


def splash(text: str) -> str:
    """A page with the app's character, for when the interface can't be shown yet."""
    icon = get_interface_dir() / "icon.svg"
    picture = icon.read_text(encoding="utf-8") if icon.is_file() else ""
    return SPLASH.format(picture.replace("<svg ", '<svg width="96" height="96" ', 1), text)


def is_app_running(port: int) -> bool:
    """Whether the app already answers on this port."""
    try:
        response = httpx.get(f"http://{HOST}:{port}/api/health", timeout=2, trust_env=False)
        return response.json().get("app") == "congenial-doodle"
    except (httpx.HTTPError, ValueError, AttributeError):
        return False


def is_first_copy() -> bool:
    """Whether no other copy of the app runs. Windows remembers this until the app quits."""
    if sys.platform != "win32":
        return True
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW(None, False, MUTEX)
    return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS


def choose_port() -> int:
    """Use the usual port, or any free one if another program has it."""
    for port in (PREFERRED_PORT, 0):
        with socket.socket() as probe:
            if sys.platform != "win32":
                # Else a port counts as taken for a minute after the app was closed.
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind((HOST, port))
                return probe.getsockname()[1]
            except OSError:
                continue
    raise SystemExit("No free network port was found.")


def _port_file() -> Path:
    return get_data_dir() / "port"


def _write_port(port: int) -> None:
    try:
        get_data_dir().mkdir(parents=True, exist_ok=True)
        _port_file().write_text(str(port), encoding="utf-8")
    except OSError:
        pass


def _clear_port() -> None:
    try:
        _port_file().unlink(missing_ok=True)
    except OSError:
        pass


def running_port() -> int:
    """The port of the running copy, if recorded and healthy, else the preferred port."""
    try:
        saved = int(_port_file().read_text(encoding="utf-8").strip())
        if 1 <= saved <= 65535 and is_app_running(saved):
            return saved
    except (OSError, ValueError):
        pass
    return PREFERRED_PORT


class Backend:
    """The server, running beside the window."""

    def __init__(self, port: int) -> None:
        self.port = port
        self.url = f"http://{HOST}:{port}"
        self.server: Optional[uvicorn.Server] = None
        self.failed = False

    def run(self) -> None:
        try:
            from main import app

            _write_port(self.port)
            # Its own logging setup would close every log file that is already open.
            config = uvicorn.Config(
                app, host=HOST, port=self.port, log_config=None, log_level="warning",
                timeout_graceful_shutdown=3,
            )
            self.server = uvicorn.Server(config)
            self.server.run()
            self.failed = not self.server.started
        except KeyboardInterrupt:
            pass  # Ctrl+C is how to quit when there is no window
        except BaseException:
            self.failed = True
            get_logs_dir().mkdir(parents=True, exist_ok=True)
            with (get_logs_dir() / "start-error.log").open("w", encoding="utf-8") as log:
                logger.add(log)
                logger.exception("The app couldn't start")
            raise
        finally:
            _clear_port()

    def wait_until_ready(self) -> bool:
        deadline = time.monotonic() + START_TIMEOUT
        while time.monotonic() < deadline and not self.failed:
            if is_app_running(self.port):
                return True
            time.sleep(0.1)
        return False

    def stop(self) -> None:
        if self.server:
            self.server.should_exit = True


def _find_window(user32: Any) -> int:
    """Find the app's window, including Edge --app titles prefixed with a chat name."""
    import ctypes

    window = int(user32.FindWindowW(None, NAME) or 0)
    if window:
        return window
    found = 0
    suffix = f" - {NAME}"

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def visit(hwnd: int, _param: int) -> bool:
        nonlocal found
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        title = buffer.value
        if title == NAME or title.endswith(suffix):
            found = hwnd
            return False
        return True

    user32.EnumWindows(visit, 0)
    return found


def show_open_window() -> bool:
    """Bring the window of an app that is already running to the front."""
    if sys.platform != "win32":
        return False
    import ctypes

    user32 = ctypes.windll.user32
    window = _find_window(user32)
    if not window:
        return False
    if user32.IsIconic(window):
        user32.ShowWindow(window, 9)  # SW_RESTORE
    user32.SetForegroundWindow(window)
    return True


def load_webview() -> Any:
    """The library for a window of our own, or None if this PC can't show one."""
    if sys.platform != "win32":
        return None
    try:
        import webview
        from webview.platforms import winforms

        # Without WebView2 it would fall back to Internet Explorer, which can't show the app.
        return webview if winforms.renderer == "edgechromium" else None
    except Exception:
        # The app's own log isn't open yet at this point.
        get_logs_dir().mkdir(parents=True, exist_ok=True)
        with (get_logs_dir() / "window-error.log").open("w", encoding="utf-8") as log:
            sink = logger.add(log)
            logger.exception("The window component didn't load")
            logger.remove(sink)
        return None


def run_in_window(webview: Any, backend: Backend) -> None:
    """Show the app in its own window until that is closed."""
    get_logs_dir().mkdir(parents=True, exist_ok=True)
    log = logging.FileHandler(get_logs_dir() / "window.log", mode="w", encoding="utf-8")
    log.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    window_log = logging.getLogger("pywebview")
    window_log.addHandler(log)
    screen = webview.screens[0]
    window = webview.create_window(
        NAME, html=splash("Starting"), min_size=(480, 520), text_select=True,
        width=min(1280, screen.width - 60), height=min(840, screen.height - 100),
        zoomable=True, background_color="#FBFCFC",
    )
    # The automated test reads this line.
    window.events.loaded += lambda: window_log.warning("Showing %s", window.get_current_url())

    def ask_for_folder() -> Optional[str]:
        chosen = window.create_file_dialog(webview.FileDialog.FOLDER)
        return str(chosen[0]) if chosen else None

    folder_dialog.ask = ask_for_folder

    def open_app() -> None:
        if backend.wait_until_ready():
            window.load_url(backend.url)
        else:
            window.load_html(
                splash(f"{NAME} couldn't start. The reason is in {get_logs_dir()}.")
            )

    # Debug mode is what gives the window a right-click menu, for copy and paste.
    webview.settings["OPEN_DEVTOOLS_IN_DEBUG"] = False
    # Without this, saving a chat to a file does nothing.
    webview.settings["ALLOW_DOWNLOADS"] = True
    # Private mode would forget the theme and the last model every time.
    webview.start(
        open_app, debug=True, private_mode=False, storage_path=str(get_data_dir() / "window")
    )


def find_edge() -> Optional[str]:
    for variable in ("ProgramFiles(x86)", "ProgramFiles"):
        path = Path(os.environ.get(variable, "")) / "Microsoft/Edge/Application/msedge.exe"
        if path.is_file():
            return str(path)
    return shutil.which("msedge")


def run_in_edge(backend: Backend) -> bool:
    """Show the app in an Edge window without tabs, until that is closed."""
    edge = find_edge() if sys.platform == "win32" else None
    if not edge or not backend.wait_until_ready():
        return False
    # A profile of its own keeps this process alive for as long as its window is open.
    profile = get_data_dir() / "window-edge"
    try:
        subprocess.run([edge, f"--app={backend.url}", f"--user-data-dir={profile}",
                        "--no-first-run"], check=False)
        return True
    except OSError:
        return False


def main() -> None:
    parser = argparse.ArgumentParser(description=f"Start {NAME}")
    parser.add_argument("--no-window", action="store_true", help="don't open a window")
    options = parser.parse_args()

    port = choose_port()
    active_port = running_port()
    if not is_first_copy() or (port != PREFERRED_PORT and is_app_running(PREFERRED_PORT)):
        print(f"{NAME} is already running.")
        if not options.no_window and not show_open_window() and is_app_running(active_port):
            webbrowser.open(f"http://{HOST}:{active_port}")
        return

    backend = Backend(port)
    webview = None if options.no_window else load_webview()
    if webview or (sys.platform == "win32" and not options.no_window):
        server = threading.Thread(target=backend.run, daemon=True)
        server.start()
        if webview:
            run_in_window(webview, backend)
        elif not run_in_edge(backend):
            webbrowser.open(backend.url)
            server.join()
        # Closing the window quits the app, and stops the model with it.
        backend.stop()
        server.join(20)
        return

    print(f"\n  {NAME} is at {backend.url}\n  Press Ctrl+C to quit.\n", flush=True)
    if not options.no_window:
        threading.Thread(
            target=lambda: backend.wait_until_ready() and webbrowser.open(backend.url), daemon=True
        ).start()
    backend.run()


if __name__ == "__main__":
    main()
