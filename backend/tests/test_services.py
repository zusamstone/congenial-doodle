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
