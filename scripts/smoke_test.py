"""
Starts the installed app and uses it for real: searches Hugging Face, sets up
llama.cpp, downloads a small model and chats with it. Needs an internet connection.
"""
import json
import subprocess
import sys
import time
from pathlib import Path

import httpx
import psutil

ROOT = Path(__file__).resolve().parent.parent
URL = "http://127.0.0.1:8000"
MODEL = "bartowski/SmolLM2-135M-Instruct-GGUF"


def start() -> subprocess.Popen[bytes]:
    if sys.platform == "win32":
        command = ["cmd", "/c", str(ROOT / "start.bat"), "--no-window"]
    else:
        command = [sys.executable, str(ROOT / "backend" / "launch.py"), "--no-window"]
    return subprocess.Popen(command, stdin=subprocess.DEVNULL)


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
    ok(client.post("/api/models/unload"))


def main() -> None:
    app = start()
    try:
        with httpx.Client(base_url=URL, timeout=600, trust_env=False) as client:
            wait_for(client, app)
            check(client)
        print("The app works.")
    finally:
        for process in [*psutil.Process(app.pid).children(recursive=True), app]:
            try:
                process.kill()
            except psutil.NoSuchProcess:
                pass


if __name__ == "__main__":
    main()
