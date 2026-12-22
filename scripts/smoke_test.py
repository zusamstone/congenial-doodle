"""
Starts the installed app and uses it for real: searches Hugging Face, sets up
llama.cpp, downloads a small model and chats with it. Needs an internet connection.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
import psutil

ROOT = Path(__file__).resolve().parent.parent
NAME = "Congenial Doodle"
URL = "http://127.0.0.1:8000"
DEBUG_PORT = 9333
MODEL = "bartowski/SmolLM2-135M-Instruct-GGUF"


def start() -> subprocess.Popen[bytes]:
    if sys.platform == "win32":
        program = Path(os.environ["LOCALAPPDATA"]) / "Programs" / NAME / f"{NAME}.exe"
        # Lets this test ask the window what it shows.
        arguments = f"--remote-debugging-port={DEBUG_PORT}"
        return subprocess.Popen(
            [str(program)],
            env={**os.environ, "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS": arguments},
        )
    return subprocess.Popen(
        [sys.executable, str(ROOT / "backend" / "launch.py"), "--no-window"]
    )


def find_window() -> int:
    import ctypes

    return ctypes.windll.user32.FindWindowW(None, NAME)


def check_window(app: subprocess.Popen[bytes]) -> None:
    """The program must have its own window, and a second start must not open another."""
    import ctypes

    from PIL import ImageGrab

    for _ in range(60):
        if find_window():
            break
        time.sleep(0.5)
    assert find_window(), "The app has no window"
    second = start()
    second.wait(30)
    assert app.poll() is None
    # The interface must really be on screen, not only a frame with a title.
    pages = []
    for _ in range(40):
        try:
            pages = httpx.get(f"http://127.0.0.1:{DEBUG_PORT}/json", trust_env=False).json()
        except httpx.HTTPError:
            pass
        if any(p["url"].startswith(URL) and p["title"] == NAME for p in pages):
            break
        time.sleep(1)
    print("Window shows:", [(p["url"][:80], p["title"]) for p in pages])
    ctypes.windll.user32.SetForegroundWindow(find_window())
    for i in range(3):
        time.sleep(4)
        picture = ImageGrab.grab()
        picture.save(ROOT / "window.png")
        import base64
        import io

        small = io.BytesIO()
        picture.convert("RGB").resize((800, 600)).save(small, "JPEG", quality=40)
        print("TEMP-SHOT", i, base64.b64encode(small.getvalue()).decode())
    assert any(p["url"].startswith(URL) for p in pages), "The window is blank"


def check_closing(app: subprocess.Popen[bytes]) -> None:
    """Closing the window must quit the app and stop the model."""
    import ctypes

    assert any(p.name() == "llama-server.exe" for p in psutil.process_iter())
    ctypes.windll.user32.PostMessageW(find_window(), 0x0010, 0, 0)  # WM_CLOSE
    app.wait(40)
    left = [p.name() for p in psutil.process_iter() if p.name() == "llama-server.exe"]
    assert not left, "The engine kept running"


def wait_for(client: httpx.Client, app: subprocess.Popen[bytes]) -> None:
    for _ in range(120):
        assert app.poll() is None, "The app stopped while starting"
        try:
            if client.get("/api/health").status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    raise AssertionError("The app didn't start")


def ok(response: httpx.Response) -> httpx.Response:
    assert response.is_success, f"{response.request.url}: {response.status_code} {response.text}"
    return response


def check(client: httpx.Client) -> None:
    assert '<div id="root">' in ok(client.get("/")).text
    print("Hardware:", json.dumps(ok(client.get("/api/system/hardware")).json()))

    keys = {"downloads": "downloads", "likes": "likes", "updated": "updated_at",
            "created": "created_at"}
    for sort, key in keys.items():
        page = ok(client.get("/api/hub/search", params={"sort": sort})).json()
        values = [model[key] for model in page["models"]]
        assert len(values) > 5 and values == sorted(values, reverse=True), f"{sort}: {values}"
    page = ok(client.get("/api/hub/search")).json()
    for model in page["models"][:12]:
        print("Trending:", model["id"], model["params"], model["fit"], model["abilities"])
    assert any(model["architecture"] for model in page["models"])
    assert page["next_cursor"], "The search has no second page"
    second = ok(client.get("/api/hub/search", params={"cursor": page["next_cursor"]})).json()
    assert {m["id"] for m in second["models"]} - {m["id"] for m in page["models"]}

    details = ok(client.get(f"/api/hub/models/{MODEL}")).json()
    assert sum(v["recommended"] for v in details["variants"]) == 1, details
    assert all(v["gpu_memory"] + v["ram_memory"] > v["size"] for v in details["variants"])
    variant = next(v for v in details["variants"] if v["quant"] == "Q4_K_M")
    assert variant["files"][0]["sha256"], "Checksums are missing"

    ok(client.post("/api/hub/downloads", json={"repo_id": MODEL, "variant": variant["name"]}))
    for _ in range(300):
        download = ok(client.get("/api/hub/downloads")).json()[0]
        assert download["status"] != "error", download
        if download["status"] == "done":
            break
        time.sleep(1)
    assert download["status"] == "done", download
    models = ok(client.get("/api/models/")).json()
    print("Downloaded:", models)

    state = ok(client.post("/api/models/load", json={"model": models[0]["id"]})).json()
    print("Engine:", state)
    assert state["status"] == "ready"
    assert state["memory"]["ram"] > 50e6, "The engine's memory report wasn't understood"

    chat = ok(client.post("/api/chat/", json={})).json()
    text = ""
    question = {"content": "What is the capital of France? Answer in one sentence."}
    with client.stream("POST", f"/api/chat/{chat['id']}/reply", json=question) as response:
        assert response.status_code == 200
        for line in response.iter_lines():
            event = json.loads(line)
            assert event["type"] != "error", event
            text += event.get("text", "")
    print("Reply:", text)
    assert text.strip()
    assert len(ok(client.get(f"/api/chat/{chat['id']}/messages")).json()) == 2


def main() -> None:
    app = start()
    try:
        with httpx.Client(base_url=URL, timeout=600, trust_env=False) as client:
            wait_for(client, app)
            if sys.platform == "win32":
                check_window(app)
            check(client)
        if sys.platform == "win32":
            check_closing(app)
        print("The app works.")
    finally:
        try:
            for process in [*psutil.Process(app.pid).children(recursive=True), app]:
                process.kill()
        except psutil.NoSuchProcess:
            pass  # It already quit, as it should


if __name__ == "__main__":
    main()
