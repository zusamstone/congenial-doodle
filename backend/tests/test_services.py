import asyncio
import socket

import pytest

import launch
import services as module
from engine.server import Engine
from services import NO_THINKING, AppSettings, ModelSettings, Services


def test_leaves_out_what_was_not_chosen() -> None:
    usual = AppSettings()
    assert ModelSettings().for_reply(usual) == {"temperature": 0.7, "top_p": 0.95}
    own = ModelSettings(temperature=0, top_k=20, stop=["END"], context=4096)
    assert own.for_reply(usual) == {
        "temperature": 0, "top_p": 0.95, "top_k": 20, "stop": ["END"],
    }


def test_thinking() -> None:
    usual = AppSettings()
    off = ModelSettings(thinking="off").for_reply(usual)
    assert off.items() >= NO_THINKING.items()
    assert ModelSettings(thinking="brief").for_reply(usual)["thinking_budget_tokens"] == 500


async def test_unloads_a_model_that_is_not_used(monkeypatch: pytest.MonkeyPatch) -> None:
    services = Services()
    unloaded = asyncio.Event()

    async def unload() -> None:
        unloaded.set()

    async def settings(_db: object) -> AppSettings:
        return AppSettings(unload_after=1)

    monkeypatch.setattr(module, "IDLE_CHECK_SECONDS", 0.01)
    monkeypatch.setattr(module, "load_settings", settings)
    monkeypatch.setattr(services.engine, "unload", unload)
    idle = 59.0
    monkeypatch.setattr(services.engine, "idle_seconds", lambda: idle)
    watch = asyncio.create_task(services.unload_when_idle())
    await asyncio.sleep(0.1)
    assert not unloaded.is_set()
    idle = 61.0
    await asyncio.wait_for(unloaded.wait(), 2)
    watch.cancel()


def test_a_model_that_is_replying_is_not_idle() -> None:
    engine = Engine()
    assert engine.idle_seconds() == 0
    engine.status = "ready"
    assert engine.idle_seconds() > 0
    with engine._in_use():
        assert engine.is_replying() and engine.idle_seconds() == 0
    assert engine.idle_seconds() < 5


def test_uses_the_usual_port_again_right_after_closing(monkeypatch: pytest.MonkeyPatch) -> None:
    with socket.socket() as server:
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # As uvicorn does
        server.bind((launch.HOST, 0))
        server.listen()
        port = server.getsockname()[1]
        monkeypatch.setattr(launch, "PREFERRED_PORT", port)
        assert launch.choose_port() != port
        with socket.create_connection((launch.HOST, port)) as page:
            connection, _ = server.accept()
            connection.close()  # The side that closes first keeps the port waiting
            page.recv(1)
    assert launch.choose_port() == port


async def test_sqlite_wal_and_column_migration(tmp_path: object) -> None:
    from pathlib import Path

    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    from database.db import _configure_sqlite, _migrate_schema
    from database.models import Base

    assert isinstance(tmp_path, Path)
    db_file = tmp_path / "legacy.db"
    test_engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    from sqlalchemy import event

    event.listen(test_engine.sync_engine, "connect", _configure_sqlite)
    try:
        async with test_engine.begin() as conn:
            mode = (await conn.execute(text("PRAGMA journal_mode"))).scalar()
            assert str(mode).lower() == "wal"
            # Simulate an older schema missing newer columns.
            await conn.execute(
                text(
                    "CREATE TABLE chats (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                    "title VARCHAR(255) NOT NULL, "
                    "created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL)"
                )
            )
            await conn.execute(
                text(
                    "INSERT INTO chats (title, created_at, updated_at) "
                    "VALUES ('Old chat', '2026-01-01', '2026-01-01')"
                )
            )
            await conn.run_sync(Base.metadata.create_all)
            await conn.run_sync(_migrate_schema)
            info = await conn.execute(text("PRAGMA table_info('chats')"))
            cols = {row[1] for row in info.fetchall()}
            assert {"folder_id", "pinned", "archived", "model", "system_prompt"} <= cols
            row = (
                await conn.execute(text("SELECT title, pinned, archived FROM chats"))
            ).fetchone()
            assert row == ("Old chat", 0, 0)
    finally:
        await test_engine.dispose()


async def test_engine_refuses_unload_while_replying(monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.runtime import EngineError

    eng = Engine()
    eng.status = "ready"
    monkeypatch.setattr(eng, "_running", lambda: True)
    with eng._in_use():
        with pytest.raises(EngineError, match="Stop the current reply"):
            await eng._wait_until_idle(timeout=0.05)


async def test_unloading_does_not_look_like_a_crash(monkeypatch: pytest.MonkeyPatch) -> None:
    eng = Engine()
    eng.status, eng.model = "ready", "acme/model.gguf"
    seen: list[object] = []

    async def stop_process() -> None:
        seen.append(eng.state()["status"])

    monkeypatch.setattr(eng, "_stop_process", stop_process)
    await eng.unload()
    assert seen == ["idle"] and eng.state()["error"] is None


async def test_engine_forward_holds_slot_until_stream_closes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import httpx

    eng = Engine()
    eng.status = "ready"
    monkeypatch.setattr(eng, "_running", lambda: True)

    def handler(_request: httpx.Request) -> httpx.Response:
        async def body() -> object:
            yield b"data: ok\n\n"

        return httpx.Response(200, content=body())  # type: ignore[arg-type]

    eng._client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://127.0.0.1:9999"
    )
    try:
        status, _kind, content = await eng.forward(b'{"messages":[]}')
        assert status == 200
        assert eng.is_replying() and eng._slot.locked()
        chunks = [piece async for piece in content]
        assert chunks == [b"data: ok\n\n"]
        assert not eng.is_replying() and not eng._slot.locked()
    finally:
        await eng._client.aclose()
