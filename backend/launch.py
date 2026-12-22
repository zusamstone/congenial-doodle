"""Starts AI Studio and opens its window. This is what start.bat runs."""
import argparse
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

import httpx
import uvicorn

HOST = "127.0.0.1"
PREFERRED_PORT = 8000


def is_app_running(port: int) -> bool:
    """Whether AI Studio already answers on this port."""
    try:
        response = httpx.get(f"http://{HOST}:{port}/api/health", timeout=2, trust_env=False)
        return response.json().get("app") == "ai-studio"
    except (httpx.HTTPError, ValueError, AttributeError):
        return False


def choose_port() -> int:
    """Use the usual port, or any free one if another program has it."""
    for port in (PREFERRED_PORT, 0):
        with socket.socket() as probe:
            try:
                probe.bind((HOST, port))
                return probe.getsockname()[1]
            except OSError:
                continue
    raise SystemExit("No free network port was found.")


def find_edge() -> str | None:
    """Edge comes with Windows and can show the app in a window of its own."""
    if sys.platform != "win32":
        return None
    for variable in ("ProgramFiles(x86)", "ProgramFiles"):
        path = Path(os.environ.get(variable, "")) / "Microsoft/Edge/Application/msedge.exe"
        if path.is_file():
            return str(path)
    return shutil.which("msedge")


def open_window(url: str) -> None:
    edge = find_edge()
    if edge:
        try:
            subprocess.Popen([edge, f"--app={url}"])
            return
        except OSError:
            pass
    webbrowser.open(url)


def open_when_ready(port: int) -> None:
    for _ in range(120):
        if is_app_running(port):
            open_window(f"http://{HOST}:{port}")
            return
        time.sleep(0.25)


def main() -> None:
    parser = argparse.ArgumentParser(description="Start AI Studio")
    parser.add_argument("--no-window", action="store_true", help="don't open a window")
    options = parser.parse_args()

    if is_app_running(PREFERRED_PORT):
        print("AI Studio is already running.")
        if not options.no_window:
            open_window(f"http://{HOST}:{PREFERRED_PORT}")
        return

    port = choose_port()
    print(f"\n  AI Studio is at http://{HOST}:{port}")
    print("  Keep this window open while you use it. Close it to quit.\n", flush=True)
    if not options.no_window:
        threading.Thread(target=open_when_ready, args=(port,), daemon=True).start()
    uvicorn.run(
        "main:app", host=HOST, port=port, log_level="warning", timeout_graceful_shutdown=3
    )


if __name__ == "__main__":
    main()
