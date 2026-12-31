import asyncio
import hashlib
from pathlib import Path
from typing import Any, AsyncIterator, Callable

import httpx
import pytest

import library
from hub import client
from hub.downloads import DownloadError, DownloadManager, safe_target
from utils.hardware_detection import HardwareInfo

DATA = bytes(range(256)) * 40
Handler = Callable[[httpx.Request], httpx.Response]


def serve(monkeypatch: pytest.MonkeyPatch, handler: Handler) -> None:
    def make(**_: Any) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=True)

    monkeypatch.setattr(client, "http_client", make)
    monkeypatch.setattr(client, "_cache", {})


def ranged(request: httpx.Request) -> httpx.Response:
    start = request.headers.get("range")
    if start:
        return httpx.Response(206, content=DATA[int(start[6:-1]) :])
    return httpx.Response(200, content=DATA)


def files(sha256: str | None = None) -> list[dict[str, Any]]:
    sha256 = sha256 or hashlib.sha256(DATA).hexdigest()
    return [{"path": "model-Q4_K_M.gguf", "size": len(DATA), "sha256": sha256}]


async def run(root: Path, wanted: list[dict[str, Any]]) -> dict[str, Any]:
    manager = DownloadManager()
    download = manager.start("acme/model", "model-Q4_K_M.gguf", wanted, root)
    assert download.task is not None
    await asyncio.wait_for(download.task, 10)
    return download.to_dict()


async def test_downloads_into_the_library(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, laptop: HardwareInfo
) -> None:
    serve(monkeypatch, ranged)
    result = await run(tmp_path, files())
    assert (result["status"], result["received"]) == ("done", len(DATA))
    assert [m["id"] for m in library.list_models(tmp_path, laptop)] == [
        "acme/model/model-Q4_K_M.gguf"
    ]


async def test_resumes_a_partial_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    asked = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request.headers.get("range"))
        return ranged(request)

    serve(monkeypatch, handler)
    part = tmp_path / "acme/model/model-Q4_K_M.gguf.part"
    part.parent.mkdir(parents=True)
    part.write_bytes(DATA[:1000])
    assert (await run(tmp_path, files()))["status"] == "done"
    assert asked == ["bytes=1000-"]
    assert part.with_suffix("").read_bytes() == DATA


async def test_gives_up_on_answers_that_are_not_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal asked
        asked += 1
        return httpx.Response(200, text="Log in to use this network")

    async def no_wait(_: float) -> None:
        pass

    serve(monkeypatch, handler)
    monkeypatch.setattr("hub.downloads.asyncio.sleep", no_wait)
    result = await run(tmp_path, files())
    assert result["status"] == "error" and "connection" in result["error"]
    assert asked < 10


async def test_a_stopped_download_can_continue_after_a_restart_or_be_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    half = asyncio.Event()

    async def endless() -> AsyncIterator[bytes]:
        yield DATA[: 1024 * 4]
        half.set()
        await asyncio.sleep(60)

    serve(monkeypatch, lambda _: httpx.Response(200, content=endless()))
    monkeypatch.setattr("hub.downloads.CHUNK", 1024)
    root, notes = tmp_path / "models", tmp_path / "downloads.json"
    manager = DownloadManager(notes)
    manager.start("acme/model", "model-Q4_K_M.gguf", files(), root)
    await asyncio.wait_for(half.wait(), 5)
    await manager.shutdown()

    manager = DownloadManager(notes)
    [stopped] = manager.list()
    assert (stopped["status"], stopped["received"], stopped["total"]) == ("paused", 4096, len(DATA))
    serve(monkeypatch, ranged)
    again = manager.start("acme/model", "model-Q4_K_M.gguf", files(), root)
    assert again.task is not None
    await asyncio.wait_for(again.task, 5)
    assert [d["status"] for d in manager.list()] == ["done"]
    assert DownloadManager(notes).list() == []

    # Clearing a finished one keeps the model, and giving up on another deletes its files.
    assert await manager.remove(again.id)
    assert (root / "acme/model/model-Q4_K_M.gguf").read_bytes() == DATA
    serve(monkeypatch, lambda _: httpx.Response(404))
    folder = root / "acme/other"
    folder.mkdir()
    (folder / "mmproj.gguf").write_bytes(b"x")
    (folder / "b-00001-of-00002.gguf").write_bytes(b"x")
    (folder / "b-00002-of-00002.gguf.part").write_bytes(b"x")
    wanted = [{"path": f"b-0000{n}-of-00002.gguf", "size": 5, "sha256": None} for n in (1, 2)]
    failed = manager.start("acme/other", "b", wanted, root)
    assert failed.task is not None
    await asyncio.wait_for(failed.task, 5)
    assert DownloadManager(notes).list()[0]["status"] == "paused"
    assert await manager.remove(failed.id)
    assert not folder.exists() and DownloadManager(notes).list() == []


async def test_rejects_a_damaged_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, ranged)
    result = await run(tmp_path, files(sha256="0" * 64))
    assert result["status"] == "error" and "damaged" in result["error"]
    assert not list(tmp_path.rglob("*.gguf*"))


async def test_explains_gated_models(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    serve(
        monkeypatch, lambda _: httpx.Response(401, headers={"x-error-code": "GatedRepo"})
    )
    result = await run(tmp_path, files())
    assert result["status"] == "error" and "HF_TOKEN" in result["error"]


async def test_says_when_a_model_is_not_there(monkeypatch: pytest.MonkeyPatch) -> None:
    # The Hub answers 401 for a name that doesn't exist. Only gated models give a reason.
    serve(monkeypatch, lambda _: httpx.Response(401))
    with pytest.raises(client.HubError, match="doesn't exist"):
        await client._fetch(f"{client.HUB_URL}/api/models/acme/missing", {})
    serve(monkeypatch, lambda _: httpx.Response(401, headers={"x-error-code": "GatedRepo"}))
    with pytest.raises(client.HubError, match="needs a Hugging Face token"):
        await client._fetch(f"{client.HUB_URL}/api/models/acme/gated", {})


async def test_checks_a_token(monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, lambda _: httpx.Response(401))
    with pytest.raises(client.HubError, match="doesn't know this token"):
        await client.check_token("hf_wrong")

    def offline(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline", request=request)

    serve(monkeypatch, offline)
    await client.check_token("hf_maybe")


def test_refuses_paths_outside_the_models_folder(tmp_path: Path) -> None:
    with pytest.raises(DownloadError):
        safe_target(tmp_path, "acme/model", "../../../evil.gguf")
    assert library.resolve(tmp_path / "models", "../secret.gguf") is None


def test_deletes_a_model_and_its_empty_folders(tmp_path: Path) -> None:
    folder = tmp_path / "acme/model"
    folder.mkdir(parents=True)
    for number in (1, 2):
        (folder / f"m-0000{number}-of-00002.gguf").write_bytes(b"x")
    path = library.resolve(tmp_path, "acme/model/m-00001-of-00002.gguf")
    assert path is not None
    library.delete(tmp_path, path)
    assert tmp_path.exists() and not list(tmp_path.iterdir())


async def test_search_sends_the_sort_and_reads_the_next_page(
    monkeypatch: pytest.MonkeyPatch, laptop: HardwareInfo
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["sort"] == "downloads"
        assert request.url.params["filter"] == "gguf"
        link = '<https://huggingface.co/api/models?cursor=abc%3D&limit=30>; rel="next"'
        models = [
            {"id": "acme/Tiny-8B-GGUF", "downloads": 5, "gguf": {
                "total": 8_000_000_000, "chat_template": "{{ tools }}{{ enable_thinking }}"}},
            {"id": "acme/Huge-400B-GGUF", "downloads": 4},
            {"id": "acme/pictures", "pipeline_tag": "text-to-image"},
            {"id": "acme/embedder", "gguf": {"total": 5}},
        ]
        return httpx.Response(200, json=models, headers={"Link": link})

    serve(monkeypatch, handler)
    page = await client.search(laptop, "tiny", "downloads")
    assert [(m["name"], m["fit"]) for m in page["models"]] == [
        ("Tiny-8B-GGUF", "gpu"),
        ("Huge-400B-GGUF", "too_big"),
    ]
    assert page["models"][0]["abilities"] == ["reasoning", "tools"]
    assert page["next_cursor"] == "abc="


async def test_hf_token_setting_is_write_only_and_used_for_hub_requests(
    monkeypatch: pytest.MonkeyPatch, laptop: HardwareInfo
) -> None:
    from fastapi.testclient import TestClient

    from main import app

    seen: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("authorization"))
        return httpx.Response(200, json=[])

    serve(monkeypatch, handler)
    try:
        with TestClient(app, base_url="http://127.0.0.1:8000") as test_client:
            saved = test_client.patch(
                "/api/system/settings", json={"hf_token": "  Bearer hf_secret  "}
            ).json()
            assert "hf_token" not in saved and "hf_secret" not in str(saved)
            assert saved["has_hf_token"] is True and saved["hf_token_from_env"] is False
            fetched = test_client.get("/api/system/settings").json()
            assert "hf_token" not in fetched and fetched["has_hf_token"] is True

            await client.search(laptop, "tiny")
            assert seen[-1] == "Bearer hf_secret"

            cleared = test_client.patch("/api/system/settings", json={"hf_token": ""}).json()
            assert cleared["has_hf_token"] is False
            await client.search(laptop, "other")
            assert seen[-1] is None
    finally:
        client.set_token("")


async def test_downloads_the_version_whose_checksum_was_listed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A repository can get new files while a long download runs, or before it continues."""
    asked = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        return ranged(request)

    serve(monkeypatch, handler)
    wanted = [{**files()[0], "revision": "abc123"}]
    assert (await run(tmp_path, wanted))["status"] == "done"
    assert asked == ["/acme/model/resolve/abc123/model-Q4_K_M.gguf"]


async def test_starts_a_file_again_when_it_changed_on_hugging_face(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request.headers.get("range"))
        return ranged(request)

    serve(monkeypatch, handler)
    manager = DownloadManager()
    old = [{"path": "model-Q4_K_M.gguf", "size": len(DATA), "sha256": "0" * 64, "revision": "old"}]
    paused = manager.start("acme/model", "model-Q4_K_M.gguf", old, tmp_path)
    await manager.pause(paused.id)
    part = tmp_path / "acme" / "model" / "model-Q4_K_M.gguf.part"
    part.parent.mkdir(parents=True, exist_ok=True)
    part.write_bytes(b"from the old file")

    new = [{**files()[0], "revision": "new"}]
    download = manager.start("acme/model", "model-Q4_K_M.gguf", new, tmp_path)
    assert download.task is not None
    await asyncio.wait_for(download.task, 10)
    assert download.status == "done" and asked == [None]
    assert (tmp_path / "acme" / "model" / "model-Q4_K_M.gguf").read_bytes() == DATA


async def test_continues_a_file_that_did_not_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request.headers.get("range"))
        return ranged(request)

    serve(monkeypatch, handler)
    manager = DownloadManager()
    paused = manager.start("acme/model", "model-Q4_K_M.gguf", files(), tmp_path)
    await manager.pause(paused.id)
    part = tmp_path / "acme" / "model" / "model-Q4_K_M.gguf.part"
    part.parent.mkdir(parents=True, exist_ok=True)
    part.write_bytes(DATA[:1000])
    download = manager.start("acme/model", "model-Q4_K_M.gguf", files(), tmp_path)
    assert download.task is not None
    await asyncio.wait_for(download.task, 10)
    assert download.status == "done" and asked == ["bytes=1000-"]


async def test_details_name_the_version_that_the_checksums_are_of(
    monkeypatch: pytest.MonkeyPatch, laptop: HardwareInfo
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path != "/api/models/acme/Tiny-1B-GGUF":
            return httpx.Response(404)
        return httpx.Response(200, json={
            "id": "acme/Tiny-1B-GGUF", "sha": "0123abcd",
            "siblings": [
                {"rfilename": "tiny-Q4_K_M.gguf", "size": 100, "lfs": {"sha256": "aa"}},
                {"rfilename": "mmproj-F16.gguf", "size": 10, "lfs": {"sha256": "bb"}},
            ],
        })

    serve(monkeypatch, handler)
    found = await client.details("acme/Tiny-1B-GGUF", laptop)
    [variant] = found["variants"]
    assert [file["revision"] for file in variant["files"]] == ["0123abcd", "0123abcd"]
