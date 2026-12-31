"""
Starts the installed app and uses it for real: searches Hugging Face, sets up
llama.cpp, downloads a small model and chats with it. Needs an internet connection.
"""
import asyncio
import base64
import io
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import time
import zlib
from pathlib import Path

import httpx
import psutil

ROOT = Path(__file__).resolve().parent.parent
NAME = "Congenial Doodle"
URL = "http://127.0.0.1:8000"
MODEL = "bartowski/SmolLM2-135M-Instruct-GGUF"
SEEING_MODEL = "ggml-org/SmolVLM-256M-Instruct-GGUF"


def start() -> subprocess.Popen[bytes]:
    if sys.platform == "win32":
        program = Path(os.environ["LOCALAPPDATA"]) / "Programs" / NAME / f"{NAME}.exe"
        return subprocess.Popen([str(program)])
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
    # The interface must really load, not only a frame with a title.
    log = Path(os.environ["LOCALAPPDATA"]) / NAME / "data" / "logs" / "window.log"
    assert log.is_file(), "The app fell back to a browser's window"
    started = time.monotonic()
    while f"Showing {URL}" not in log.read_text(encoding="utf-8"):
        assert time.monotonic() - started < 90, "The window stayed blank"
        time.sleep(0.5)
    print(f"The window showed the app after {time.monotonic() - started:.0f} more seconds")
    ctypes.windll.user32.SetForegroundWindow(find_window())
    time.sleep(3)
    ImageGrab.grab().save(ROOT / "window.png")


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

    which = {"model": models[0]["id"]}
    chosen = {
        "context": 4096, "gpu_layers": 0, "temperature": 0.1, "small_cache": True,
        "thinking": "off", "top_k": 20, "repeat_penalty": 1.1, "max_tokens": 100,
    }
    saved = ok(client.put("/api/models/settings", params=which, json=chosen)).json()
    print("Settings:", saved)
    assert saved["max_context"] >= 4096 and saved["estimate"]["ram_memory"] > 0
    # Read from the file itself, past its vocabulary.
    assert saved["chat_format"] is True and saved["recommended"] == {}, saved
    state = ok(client.post("/api/models/load", json=which)).json()
    print("Engine:", state)
    assert state["status"] == "ready" and state["context"] == 4096
    assert state["chat_format"] is True, state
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

    # More context than the model was trained for is never asked of the engine.
    ok(client.put("/api/models/settings", params=which, json={**chosen, "context": 65536}))
    state = ok(client.post("/api/models/load", json={**which, "force": True})).json()
    assert state["context"] == saved["max_context"], state
    ok(client.put("/api/models/settings", params=which, json=chosen))
    ok(client.post("/api/models/load", json=which))

    # A question that got no answer must not block a chat, whatever the model's format.
    stopped = ok(client.post("/api/chat/", json={})).json()["id"]
    with client.stream(
        "POST", f"/api/chat/{stopped}/reply", json={"content": "My name is Anna."}
    ) as response:
        next(response.iter_lines())  # Closed before the first word
    time.sleep(1)
    events = ok(client.post(f"/api/chat/{stopped}/reply", json={"content": "Say hi."}))
    assert json.loads(events.text.splitlines()[-1])["type"] == "done", events.text

    # Another program names the model. Off until it is turned on.
    ask = {"model": Path(which["model"]).stem, "max_tokens": 8,
           "messages": [{"role": "user", "content": "Hi"}]}
    assert client.post("/v1/chat/completions", json=ask).status_code == 403
    ok(client.patch("/api/system/settings", json={"other_apps": True}))
    ok(client.post("/api/models/unload"))
    answer = ok(client.post("/v1/chat/completions", json=ask)).json()
    print("For another app:", answer["choices"][0]["message"]["content"])
    # The local server has a port of its own, which closes with it.
    server = "http://127.0.0.1:8001/v1/models"
    assert ok(httpx.get(server, trust_env=False)).json()["data"], "No models on the local server"
    ok(client.patch("/api/system/settings", json={"other_apps": False}))
    try:
        httpx.get(server, trust_env=False)
        raise AssertionError("The local server still answers")
    except httpx.ConnectError:
        pass

    # Shortening a chat, with a first message that is far longer than any summary.
    story = "The garden has beans, peas and twelve tomato plants. Anna waters it daily. " * 80
    for content in (story, "Thanks!"):
        ok(client.post(f"/api/chat/{chat['id']}/reply", json={"content": content}))
    # Going on with a reply that was cut must not repeat what is there already.
    edited = "The garden has beans, peas and"
    path = f"/api/chat/{chat['id']}"
    last = ok(client.get(f"{path}/messages")).json()[-1]["id"]
    ok(client.put(f"{path}/messages/{last}", json={"content": edited}))
    longer = ok(client.post(f"{path}/reply", json={"continue_reply": True})).text.splitlines()
    content = json.loads(longer[-1])["message"]["content"]
    print("Continued:", content)
    assert content.startswith(edited) and len(content) > len(edited)
    # Further on it may well repeat itself. The story does, and the model is tiny.
    assert not content[len(edited):].lstrip().startswith(edited), content
    shortened = ok(client.post(f"/api/chat/{chat['id']}/compact")).text.splitlines()
    print("Shortened:", shortened[-1])
    assert json.loads(shortened[-1])["type"] == "shortened"
    assert len(ok(client.get(f"/api/chat/{chat['id']}/summaries")).json()) == 1


def check_pictures(client: httpx.Client) -> None:
    """A model that sees pictures comes with the file for that, and can use it."""
    details = ok(client.get(f"/api/hub/models/{SEEING_MODEL}")).json()
    assert "pictures" in details["abilities"], details
    variant = next(v for v in details["variants"] if v["quant"] == "Q8_0")
    assert len(variant["files"]) == 2, variant
    wanted = {"repo_id": SEEING_MODEL, "variant": variant["name"]}
    ok(client.post("/api/hub/downloads", json=wanted))
    for _ in range(300):
        downloads = ok(client.get("/api/hub/downloads")).json()
        download = next(d for d in downloads if d["repo_id"] == SEEING_MODEL)
        assert download["status"] != "error", download
        if download["status"] == "done":
            break
        time.sleep(1)
    model = f"{SEEING_MODEL}/{variant['files'][0]['path']}"
    ok(client.put("/api/models/settings", params={"model": model},
                  json={"context": 4096, "temperature": 0, "max_tokens": 60}))
    state = ok(client.post("/api/models/load", json={"model": model})).json()
    assert state["sees_pictures"], state
    ok(client.put("/api/models/settings", params={"model": model}, json={"pictures": False}))
    state = ok(client.post("/api/models/load", json={"model": model})).json()
    assert not state["sees_pictures"], state
    ok(client.put("/api/models/settings", params={"model": model},
                  json={"context": 4096, "temperature": 0, "max_tokens": 60}))
    assert ok(client.post("/api/models/load", json={"model": model})).json()["sees_pictures"]
    chat = ok(client.post("/api/chat/", json={})).json()["id"]
    answers = {}
    for name, color in (("red", (230, 20, 20)), ("blue", (20, 40, 230))):
        body = {
            "content": "What color is this picture? Answer with one word.",
            "files": [{"name": "square.png", "picture": plain_picture(color)}],
        }
        events = ok(client.post(f"/api/chat/{chat}/reply", json=body)).text.splitlines()
        answers[name] = json.loads(events[-1])["message"]["content"]
    print("Pictures:", answers)
    assert all(name in answer.lower() for name, answer in answers.items()), answers


def check_image_generator(client: httpx.Client) -> None:
    """The built-in generator sets itself up, and makes a small picture on the processor."""
    models = ok(client.get("/api/images/built-in")).json()["models"]
    print("Image models:", [(m["name"], m["fit"], m["gpu_memory"], m["ram_memory"]) for m in models])
    chosen = next(m for m in models if m["id"] == "sd-1.5")
    ok(client.post("/api/hub/downloads",
                   json={"repo_id": "image-model", "variant": chosen["name"]}))
    for _ in range(300):
        downloads = ok(client.get("/api/hub/downloads")).json()
        download = next(d for d in downloads if d["repo_id"] == "image-model")
        assert download["status"] != "error", download
        if download["status"] == "done":
            break
        time.sleep(1)
    numbers = {chosen["name"]: {"width": 256, "height": 256, "steps": 3}}
    images = {"built_in_model": "sd-1.5", "numbers": numbers, "describe": False}
    ok(client.patch("/api/system/settings", json={"images": images}))
    chat = ok(client.post("/api/chat/", json={})).json()["id"]
    body = {"content": "a red apple on a table, gr\u00fcn"}
    lines = ok(client.post(f"/api/chat/{chat}/picture", json=body)).text.splitlines()
    events = [json.loads(line) for line in lines]
    log = Path(os.environ["LOCALAPPDATA"], NAME, "logs", "image-engine.log") if (
        sys.platform == "win32") else None
    assert events[-1]["type"] == "done", (
        events[-1], log.read_text(errors="replace")[-3000:] if log and log.is_file() else "")
    stages = [event.get("stage") for event in events]
    assert "making" in stages, stages
    engine = ok(client.get("/api/images/built-in")).json()["engine"]
    print("Image engine:", engine, "Picture:", events[-1]["message"]["extra"])
    assert engine["installed"]
    from PIL import Image

    address = f"/api/chat/{chat}/messages/{events[-1]['message']['id']}/pictures/0"
    picture = Image.open(io.BytesIO(ok(client.get(address)).content))
    # A model that fails often gives one that is black everywhere.
    assert picture.size == (256, 256), picture.size
    assert all(high - low > 50 for low, high in picture.convert("RGB").getextrema())


def plain_picture(color: tuple[int, int, int], size: int = 128) -> str:
    """A PNG of one color, as a data URL."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        checksum = struct.pack(">I", zlib.crc32(kind + data))
        return struct.pack(">I", len(data)) + kind + data + checksum

    rows = (b"\0" + bytes(color) * size) * size
    header = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows))
    return "data:image/png;base64," + base64.b64encode(png + chunk(b"IEND", b"")).decode()


def check_long_file(client: httpx.Client) -> None:
    """The model gets the right part of a file that is far longer than it can look back on."""
    filler = "The weather was mild and the walls were painted again. " * 900
    text = f"{filler}\n\nThe secret password of the castle is BLUEBIRD.\n\n{filler}"
    chat = ok(client.post("/api/chat/", json={})).json()["id"]
    body = {
        "content": "What is the secret password of the castle?",
        "files": [{"name": "castle.txt", "text": text}],
    }
    events = ok(client.post(f"/api/chat/{chat}/reply", json=body)).text.splitlines()
    message = json.loads(events[-1])["message"]
    print("From a long file:", message["content"])
    assert message["extra"]["partly_read"] == ["castle.txt"], message
    assert "bluebird" in message["content"].lower(), message


def check_cuda_engine() -> None:
    """
    Download the engine that a PC with an NVIDIA card gets from today's release, and check
    that Windows can load its CUDA libraries. This works without such a card.
    """
    sys.path.insert(0, str(ROOT / "backend"))
    os.environ["DATA_DIR"] = tempfile.mkdtemp()
    from engine import runtime
    from utils.hardware_detection import GPUInfo, HardwareInfo

    card = GPUInfo("RTX 4050", "NVIDIA", 6 * 2**30, compute_capability=8.9)
    pc = HardwareInfo("Windows", "x64", "", 8, 16, 16 * 2**30, 8 * 2**30, False, (13, 5), [card])
    info = asyncio.run(runtime._install_build(pc, lambda *_: None, ()))
    assert info["backend"] == "CUDA", info
    report = runtime._library_errors(Path(info["server"]).parent)
    print("CUDA engine:", info, report)
    libraries = re.findall(r"(cudart64|cublas64|cublasLt64)\w*\.dll: (.+)", report)
    assert {name for name, _ in libraries} == {"cudart64", "cublas64", "cublasLt64"}, report
    assert all(result == "loads" for _, result in libraries), report


def check_cuda_image_engine() -> None:
    """The same for the engine of the image generator."""
    from engine import image_runtime, runtime
    from utils.hardware_detection import GPUInfo, HardwareInfo

    card = GPUInfo("RTX 4050", "NVIDIA", 6 * 2**30, compute_capability=8.9)
    pc = HardwareInfo("Windows", "x64", "", 8, 16, 16 * 2**30, 8 * 2**30, False, (13, 5), [card])
    backend, program = asyncio.run(image_runtime._install_build(pc, lambda *_: None, ()))
    report = runtime._library_errors(program.parent)
    print("CUDA image engine:", backend, sorted(p.name for p in program.parent.iterdir()), report)
    assert backend == "CUDA"
    libraries = re.findall(r"(cudart64|cublas64|cublasLt64)\w*\.dll: (.+)", report)
    assert {name for name, _ in libraries} == {"cudart64", "cublas64", "cublasLt64"}, report
    assert all(result == "loads" for _, result in libraries), report


def main() -> None:
    app = start()
    try:
        with httpx.Client(base_url=URL, timeout=600, trust_env=False) as client:
            wait_for(client, app)
            if sys.platform == "win32":
                check_window(app)
            check(client)
            check_pictures(client)
            check_long_file(client)
            check_image_generator(client)
            report = ok(client.post("/api/system/report")).json()["text"]
            print(report)
            assert "tokens per second" in report and str(Path.home()) not in report
        if sys.platform == "win32":
            check_closing(app)
        print("The app works.")
    finally:
        try:
            for process in [*psutil.Process(app.pid).children(recursive=True), app]:
                process.kill()
        except psutil.NoSuchProcess:
            pass  # It already quit, as it should
    if sys.platform == "win32":
        check_cuda_engine()
        check_cuda_image_engine()


if __name__ == "__main__":
    main()
