"""A model in a workspace: what it may touch, and that nothing changes before the person agrees."""
import json
import os
import sys
from pathlib import Path
from typing import Any, AsyncGenerator, Iterator

import pytest
from fastapi.testclient import TestClient

from engine.server import ContextFullError
from main import app
from services import Services, get_services
from tests.test_api import FakeEngine, messages, new_chat, reply
from workspace import changes, place, texts
from workspace.check import TASKS, check
from workspace.run import work
from workspace.tools import Workspace


class WorkingEngine(FakeEngine):
    """Uses the tools that a test wrote down, one step per answer, and then says it is done."""

    def __init__(self) -> None:
        super().__init__()
        self.script: list[tuple[str, dict[str, Any]]] = []
        self.full_at = 10**9  # Characters

    async def chat(
        self, messages: list[dict[str, Any]], sampling: dict[str, Any]
    ) -> AsyncGenerator[dict[str, Any], None]:
        self.requests.append([dict(message) for message in messages])
        self.sampling = sampling
        if sum(len(message["content"]) for message in messages) > self.full_at:
            raise ContextFullError("too long")
        if self.script:
            name, arguments = self.script.pop(0)
            yield {"calls": [{"id": "a", "name": name, "arguments": json.dumps(arguments)}]}
        else:
            yield {"text": "Done."}
        yield {"stats": {"tokens": 2, "tokens_per_second": 50.0}}

    def results(self) -> list[str]:
        return [m["content"] for m in self.requests[-1] if m["role"] == "tool"]


@pytest.fixture
def engine() -> WorkingEngine:
    return WorkingEngine()


@pytest.fixture
def client(engine: WorkingEngine) -> Iterator[TestClient]:
    services = Services()
    services.engine = engine  # type: ignore[assignment]
    app.dependency_overrides[get_services] = lambda: services
    with TestClient(app, base_url="http://127.0.0.1:8000") as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    root = tmp_path / "House"
    root.mkdir()
    (root / "plan.md").write_bytes(b"# Plan\r\n\r\nDeadline: March 3\r\n")
    (root / "accounts.txt").write_bytes(b"rent 700\nsavings 1200\n")
    (root / ".env").write_bytes(b"TOKEN=hush\n")
    return root


@pytest.fixture
def chat(client: TestClient, folder: Path) -> int:
    number = new_chat(client)
    response = client.put(f"/api/workspaces/{number}", json={"path": str(folder)})
    assert response.status_code == 200, response.text
    assert response.json()["path"] == str(folder.resolve())
    return number


def edit(old: str, new: str, path: str = "plan.md") -> tuple[str, dict[str, Any]]:
    return "edit_file", {"path": path, "old_text": old, "new_text": new}


def decide(client: TestClient, chat: int, change: int, action: str) -> Any:
    return client.post(f"/api/workspaces/{chat}/changes/{change}/{action}")


def test_a_change_waits_until_it_is_kept_and_can_be_undone(
    client: TestClient, engine: WorkingEngine, chat: int, folder: Path
) -> None:
    plan = folder / "plan.md"
    before = plan.read_bytes()
    engine.script = [("read_file", {"path": "plan.md"}), edit("March 3", "March 10")]
    events = reply(client, chat, content="Move the deadline to March 10")
    assert [e["step"]["tool"] for e in events if e["type"] == "step"] == ["read_file", "edit_file"]
    assert plan.read_bytes() == before
    assert engine.results()[0] == "# Plan\n\nDeadline: March 3\n"

    [change] = client.get(f"/api/workspaces/{chat}").json()["waiting"]
    assert (change["path"], change["added"], change["removed"]) == ("plan.md", 1, 1)
    assert {"kind": "added", "text": "Deadline: March 10"} in change["lines"]

    state = decide(client, chat, change["id"], "keep").json()
    assert state["waiting"] == [] and len(state["kept"]) == 1
    # The line ends of Windows are still there.
    assert plan.read_bytes() == b"# Plan\r\n\r\nDeadline: March 10\r\n"
    assert not list(folder.glob("*.tmp"))

    state = decide(client, chat, change["id"], "undo").json()
    assert plan.read_bytes() == before
    assert len(state["waiting"]) == 1
    assert decide(client, chat, change["id"], "discard").json()["waiting"] == []
    assert decide(client, chat, change["id"], "keep").status_code == 404


def test_a_new_file_is_removed_again_by_undo(
    client: TestClient, engine: WorkingEngine, chat: int, folder: Path
) -> None:
    engine.script = [("write_file", {"path": "notes/new.md", "content": "Hello"})]
    reply(client, chat, content="Write a note")
    [change] = client.get(f"/api/workspaces/{chat}").json()["waiting"]
    assert change["new"] and not (folder / "notes").exists()
    decide(client, chat, change["id"], "keep")
    assert (folder / "notes" / "new.md").read_text() == "Hello"
    decide(client, chat, change["id"], "undo")
    assert not (folder / "notes" / "new.md").exists()


def test_never_overwrites_what_the_person_did_meanwhile(
    client: TestClient, engine: WorkingEngine, chat: int, folder: Path
) -> None:
    engine.script = [edit("March 3", "March 10")]
    reply(client, chat, content="Move it")
    [change] = client.get(f"/api/workspaces/{chat}").json()["waiting"]
    (folder / "plan.md").write_bytes(b"Mine\n")
    refused = decide(client, chat, change["id"], "keep")
    assert refused.status_code == 409 and "changed in the meantime" in refused.json()["detail"]
    assert (folder / "plan.md").read_bytes() == b"Mine\n"
    # The comparison is with the person's text now, so keeping it is a choice.
    [change] = client.get(f"/api/workspaces/{chat}").json()["waiting"]
    assert {"kind": "removed", "text": "Mine"} in change["lines"]
    assert decide(client, chat, change["id"], "keep").status_code == 200

    (folder / "plan.md").write_bytes(b"Mine again\n")
    assert decide(client, chat, change["id"], "undo").status_code == 409
    assert (folder / "plan.md").read_bytes() == b"Mine again\n"


def test_the_model_sees_its_own_changes_and_earlier_steps(
    client: TestClient, engine: WorkingEngine, chat: int
) -> None:
    engine.script = [edit("March 3", "March 10")]
    reply(client, chat, content="Move it")
    engine.script = [("read_file", {"path": "plan.md"})]
    reply(client, chat, content="And now?")
    assert "March 10" in engine.results()[-1]
    earlier = [m for m in engine.requests[-1] if m.get("tool_calls")][0]
    assert earlier["tool_calls"][0]["function"]["name"] == "edit_file"
    assert "plan.md" in engine.requests[-1][0]["content"]  # Told that this change waits


def test_writing_a_reply_again_starts_from_the_files_before_it(
    client: TestClient, engine: WorkingEngine, chat: int
) -> None:
    engine.script = [edit("March 3", "March 10")]
    reply(client, chat, content="Move it")
    engine.script = [edit("March 10", "March 20")]
    reply(client, chat, content="Later")
    engine.script = [edit("March 10", "March 15")]
    reply(client, chat)
    [change] = client.get(f"/api/workspaces/{chat}").json()["waiting"]
    assert {"kind": "added", "text": "Deadline: March 15"} in change["lines"]
    first = client.get(f"/api/chat/{chat}/messages").json()[0]["id"]
    reply(client, chat, content="Never mind", replace_from=first)
    assert client.get(f"/api/workspaces/{chat}").json()["waiting"] == []


def test_changes_that_wait_hold_on_to_the_workspace(
    client: TestClient, engine: WorkingEngine, chat: int, folder: Path
) -> None:
    engine.script = [edit("March 3", "March 10")]
    reply(client, chat, content="Move it")
    assert client.put(f"/api/workspaces/{chat}", json={"path": None}).status_code == 409
    client.delete(f"/api/chat/{chat}")
    assert client.get(f"/api/workspaces/{chat}").status_code == 404
    assert b"March 3\r\n" in (folder / "plan.md").read_bytes()


def test_checks_a_folder_before_there_is_a_chat(client: TestClient, folder: Path) -> None:
    answer = client.post("/api/workspaces/allowed", json={"path": str(folder)})
    assert answer.json() == {"path": str(folder.resolve())}
    refused = client.post("/api/workspaces/allowed", json={"path": str(folder / "missing")})
    assert (refused.status_code, refused.json()["detail"]) == (422, "There is no such folder.")


def test_says_so_when_the_workspace_is_gone(
    client: TestClient, chat: int, folder: Path
) -> None:
    folder.rename(folder.with_name("Moved"))
    response = client.post(f"/api/chat/{chat}/reply", json={"content": "Hi"})
    assert response.status_code == 409
    assert messages(client, chat) == []


def test_a_chat_without_a_workspace_gets_no_tools(
    client: TestClient, engine: WorkingEngine
) -> None:
    reply(client, new_chat(client), content="Hi")
    assert "tools" not in engine.sampling


@pytest.mark.parametrize("path", [
    "../outside.txt", "/etc/passwd", "C:\\Windows\\win.ini", "\\\\server\\share\\x.txt",
    ".env", ".ENV", "sub/../.env", ".git/config", "keys/server.pem", "id_rsa", ".env. ", "nul.txt",
    "plan.md:hidden", ".", "",
])
def test_refuses_files_outside_and_files_with_secrets(folder: Path, path: str) -> None:
    space = Workspace(folder)
    for name, more in (("read_file", {}), ("write_file", {"content": "x"})):
        result, _, ok = space.run(name, json.dumps({"path": path, **more}))
        assert not ok and "hush" not in result
    assert space.changes == {}


def test_secrets_and_links_out_of_the_workspace_stay_hidden(folder: Path, tmp_path: Path) -> None:
    (tmp_path / "outside.txt").write_text("hush")
    try:
        os.symlink(tmp_path / "outside.txt", folder / "link.txt")
        os.symlink(tmp_path, folder / "up", target_is_directory=True)
        os.symlink(folder / ".env", folder / "harmless.txt")
    except OSError:
        pytest.skip("Windows allows links only with special rights")
    space = Workspace(folder)
    assert space.run("list_files", "{}")[0] == "accounts.txt\nplan.md"
    assert "Nothing" in space.run("search", '{"text": "hush"}')[0]
    for path in ("link.txt", "up/outside.txt", "harmless.txt"):
        assert not space.run("read_file", json.dumps({"path": path}))[2]


@pytest.mark.skipif(sys.platform != "win32", reason="Only Windows has junctions")
def test_does_not_follow_junctions(folder: Path, tmp_path: Path) -> None:
    import _winapi

    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "outside.txt").write_text("hush")
    _winapi.CreateJunction(str(tmp_path / "other"), str(folder / "way"))
    space = Workspace(folder)
    assert "outside" not in space.run("list_files", "{}")[0]
    assert not space.run("read_file", '{"path": "way/outside.txt"}')[2]


def test_a_file_is_read_before_it_is_replaced(folder: Path) -> None:
    space = Workspace(folder)
    call = json.dumps({"path": "accounts.txt", "content": "archived"})
    assert "Read it" in space.run("write_file", call)[0] and not space.changes
    space.run("read_file", '{"path": "accounts.txt"}')
    assert space.run("write_file", call)[2]
    change = space.changes["accounts.txt"]
    assert change.after == b"archived\n"
    assert changes.compare(change.before, change.after)["loses_most"]


def test_edits_must_be_clear_and_going_back_removes_the_change(folder: Path) -> None:
    space = Workspace(folder)
    assert "occurs 0 times" in space.run(*_call(edit("March 4", "x")))[0]
    assert "occurs 2 times" in space.run(*_call(edit("00\n", "x", "accounts.txt")))[0]
    assert "cut off" in space.run("edit_file", '{"path": "plan')[0]
    assert "no tool" in space.run("delete_file", "{}")[0]
    space.run(*_call(edit("March 3", "March 10")))
    space.run(*_call(edit("March 10", "March 3")))
    assert space.changes == {}


def _call(step: tuple[str, dict[str, Any]]) -> tuple[str, str]:
    return step[0], json.dumps(step[1])


def test_long_files_come_in_parts(folder: Path) -> None:
    (folder / "long.txt").write_text("\n".join(f"line {n}" for n in range(1, 101)))
    space = Workspace(folder, room=100)
    first = space.run("read_file", '{"path": "long.txt"}')[0]
    assert "Use from_line 14 to go on" in first
    assert "line 14\n" in space.run("read_file", '{"path": "long.txt", "from_line": 14}')[0]


@pytest.mark.parametrize("data", [
    b"a\r\nb\r\n", b"a\nb", b"\xef\xbb\xbfa\r\n", "é\n".encode("cp1252"), "é\n".encode("utf-16"),
    b"a\r\nb\n", b"",
])
def test_texts_are_stored_the_way_they_were(data: bytes) -> None:
    text, style = texts.decode(data)
    assert texts.encode(text, style) == data


def test_only_folders_with_the_persons_own_files_can_be_chosen(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert place.choose(f' "{folder}" ') == folder.resolve()
    system = os.environ.get("SystemRoot", "/etc")
    for path in ("", "House", Path.home(), Path.home().parent, Path(folder.anchor), system,
                 folder / "plan.md", folder / "missing", place.get_data_dir()):
        with pytest.raises(place.NotAllowed):
            place.choose(str(path))

    def touched(*_: object) -> Path:
        raise AssertionError("On Windows, this could sign in to a server")

    monkeypatch.setattr(Path, "resolve", touched)
    for path in ("\\\\server\\share", "//server/share", "\\\\?\\UNC\\server\\share"):
        with pytest.raises(place.NotAllowed):
            place.choose(path)


async def _work(engine: WorkingEngine, folder: Path, **options: Any) -> list[dict[str, Any]]:
    history = [{"role": "user", "content": "Go"}]
    pieces = work(engine, history, "", {}, Workspace(folder), **options)
    return [piece async for piece in pieces]


async def test_stops_a_model_that_goes_in_circles(folder: Path) -> None:
    engine = WorkingEngine()
    engine.script = [("list_files", {})] * 9
    assert (await _work(engine, folder))[-1] == {"stopped": "stuck"}
    engine.script = [("read_file", {"path": f"{n}.txt"}) for n in range(9)]
    assert (await _work(engine, folder, steps=4))[-1] == {"stopped": "steps"}


async def test_leaves_out_old_results_when_the_chat_is_full(folder: Path) -> None:
    engine = WorkingEngine()
    (folder / "a.txt").write_text("a" * 500)
    (folder / "b.txt").write_text("b" * 500)
    engine.full_at = 800
    engine.script = [("read_file", {"path": "a.txt"}), ("read_file", {"path": "b.txt"})]
    pieces = await _work(engine, folder)
    assert {"text": "Done."} in pieces
    assert "Left out" in engine.results()[0] and engine.results()[1] == "b" * 500


async def test_the_check_counts_only_what_was_done_right() -> None:
    engine = WorkingEngine()
    found = [result async for result in check(engine, {})]
    assert [result["name"] for result in found] == [task.name for task in TASKS]
    assert not any(result["passed"] for result in found)  # It only ever says "Done."


def test_the_result_of_a_check_is_kept(client: TestClient) -> None:
    lines = client.post("/api/workspaces/check").text.splitlines()
    assert json.loads(lines[-1])["type"] == "done"
    saved = client.get("/api/workspaces/check", params={"model": "acme/model.gguf"}).json()
    assert len(saved["tasks"]) == len(TASKS)
    assert client.get("/api/workspaces/check", params={"model": "other"}).json() is None
    assert client.get("/api/workspaces/choosing").json() == {"dialog": False}


def test_a_whole_reply_and_a_whole_check_each_hold_one_turn(
    client: TestClient, engine: WorkingEngine, chat: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    card = app.dependency_overrides[get_services]().card
    holders: list[Any] = []
    answer = engine.chat

    def watched(*given: Any) -> AsyncGenerator[dict[str, Any], None]:
        holders.append(card.holder)
        return answer(*given)

    monkeypatch.setattr(engine, "chat", watched)
    engine.script = [("read_file", {"path": "plan.md"})]
    reply(client, chat, content="What is the plan?")
    assert [holder.label for holder in holders] == ["Writing a reply"] * 2
    assert holders[0] is holders[1] and card.holder is None

    holders.clear()
    client.post("/api/workspaces/check", json={"model": "acme/model.gguf"})
    assert {holder.label for holder in holders} == {"Checking a model"}
    assert len(holders) == len(TASKS) and len(set(map(id, holders))) == 1
    assert card.holder is None

    engine.status = "idle"
    assert client.post("/api/workspaces/check").status_code == 409
    assert card.holder is None
