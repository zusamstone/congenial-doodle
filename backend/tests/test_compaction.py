from typing import Any, AsyncGenerator

import pytest
from fastapi.testclient import TestClient

import compaction
from compaction import CannotShorten, Turn
from engine.server import ContextFullError
from tests.test_api import FakeEngine, client, engine, messages, new_chat, reply  # noqa: F401


class Summarizer(FakeEngine):
    """Counts one token per 4 characters, and sums up anything as a short line."""

    context = 1000

    def __init__(self) -> None:
        super().__init__()
        self.asked: list[str] = []
        self.summary = "They talked about beans."

    async def count_tokens(self, sent: list[dict[str, str]]) -> int:
        return sum(len(message["content"]) for message in sent) // 4

    async def chat(
        self, sent: list[dict[str, str]], sampling: dict[str, Any]
    ) -> AsyncGenerator[dict[str, Any], None]:
        if await self.count_tokens(sent) > self.context:
            raise ContextFullError("too long")
        if "<conversation>" in sent[-1]["content"]:
            self.asked.append(sent[-1]["content"])
            yield {"text": self.summary}
            return
        async for piece in super().chat(sent, sampling):
            yield piece


@pytest.fixture
def engine() -> Summarizer:  # noqa: F811
    return Summarizer()


@pytest.fixture(autouse=True)
def usual_settings(client: TestClient) -> None:  # noqa: F811
    changes = {
        "compact": True, "compact_share": 0.8, "compact_tokens": None, "compact_prompt": "",
        "system_prompt": "",
    }
    assert client.patch("/api/system/settings", json=changes).is_success


def long_chat(client: TestClient, turns: int = 4) -> int:  # noqa: F811
    chat = new_chat(client)
    for number in range(turns):
        reply(client, chat, content=f"{number} " + "bean " * 150)
    return chat


def test_shortens_a_long_chat_and_keeps_its_messages(
    client: TestClient, engine: Summarizer  # noqa: F811
) -> None:
    chat = long_chat(client)
    assert client.get(f"/api/chat/{chat}/summaries").json() == []
    events = reply(client, chat, content="4 " + "bean " * 150)
    kinds = [event["type"] for event in events]
    assert kinds[:2] == ["user", "shortening"] and kinds[-1] == "done"
    assert kinds.count("shortened") == 1
    assert len(messages(client, chat)) == 10

    [summary] = client.get(f"/api/chat/{chat}/summaries").json()
    assert summary["text"] == engine.summary
    sent = engine.requests[-1]
    assert sent[0]["role"] == "system" and engine.summary in sent[0]["content"]
    assert sent[1]["role"] == "user" and sent[-1]["content"].startswith("4 ")
    assert len(sent) < 6 and events[-1]["message"]["extra"]["left_out"] == 0

    # The next reply uses the same summary, without writing another.
    asked = len(engine.asked)
    reply(client, chat, content="And now?")
    assert len(engine.asked) == asked and engine.summary in engine.requests[-1][0]["content"]


def test_editing_before_a_summary_removes_it(
    client: TestClient, engine: Summarizer  # noqa: F811
) -> None:
    chat = long_chat(client, 5)
    first = client.get(f"/api/chat/{chat}/messages").json()[0]["id"]
    assert client.get(f"/api/chat/{chat}/summaries").json()
    reply(client, chat, content="Start over", replace_from=first)
    assert client.get(f"/api/chat/{chat}/summaries").json() == []
    assert engine.requests[-1] == [{"role": "user", "content": "Start over"}]


def test_can_be_turned_off_and_set_by_tokens(
    client: TestClient, engine: Summarizer  # noqa: F811
) -> None:
    client.patch("/api/system/settings", json={"compact": False})
    long_chat(client, 6)
    assert not engine.asked
    changes = {"compact": True, "compact_tokens": 512, "compact_prompt": "Be a poet."}
    client.patch("/api/system/settings", json=changes)
    long_chat(client, 3)
    assert engine.asked[0].startswith("Be a poet.\n")


def test_shortens_on_request(client: TestClient, engine: Summarizer) -> None:  # noqa: F811
    chat = new_chat(client)
    reply(client, chat, content="One " + "bean " * 50)
    assert client.post(f"/api/chat/{chat}/compact").status_code == 400
    reply(client, chat, content="Two")
    assert '"shortened"' in client.post(f"/api/chat/{chat}/compact").text
    reply(client, chat, content="Three")
    assert [m["content"] for m in engine.requests[-1][1:]] == ["Two", "Hello there", "Three"]


def test_a_summary_can_be_edited_and_undone(
    client: TestClient, engine: Summarizer  # noqa: F811
) -> None:
    chat = new_chat(client)
    reply(client, chat, content="One " + "bean " * 50)
    reply(client, chat, content="Two")
    client.post(f"/api/chat/{chat}/compact")
    [summary] = client.get(f"/api/chat/{chat}/summaries").json()
    path = f"/api/chat/{chat}/summaries/{summary['id']}"
    assert client.put(path, json={"text": "Peas, not beans."}).json()["text"] == "Peas, not beans."
    reply(client, chat, content="Three")
    assert "Peas, not beans." in engine.requests[-1][0]["content"]
    other = path.replace(f"chat/{chat}/", f"chat/{new_chat(client)}/")
    assert client.delete(other).status_code == 404
    assert client.delete(path).status_code == 204
    reply(client, chat, content="Four")
    assert engine.requests[-1][0]["content"].startswith("One ")


def test_a_failed_summary_does_not_stop_the_reply(
    client: TestClient, engine: Summarizer  # noqa: F811
) -> None:
    engine.summary = ""
    chat = long_chat(client, 6)
    assert engine.asked
    assert messages(client, chat)[-1] == ("assistant", "Hello there")
    assert client.get(f"/api/chat/{chat}/summaries").json() == []
    # The person is told, on the replies that were affected.
    told = [
        bool(message["extra"].get("not_shortened"))
        for message in client.get(f"/api/chat/{chat}/messages").json()
        if message["role"] == "assistant"
    ]
    assert told[0] is False and told[-1] is True


async def test_works_in_pieces_and_refuses_to_make_it_longer() -> None:
    engine = Summarizer()  # noqa: F811
    turns = [Turn(1, "user", "word " * 4000)]
    results = [p async for p in compaction.shorten(engine, turns, None, "Sum up.", 6.0)]
    assert results[-1] == {"summary": engine.summary}
    assert len(engine.asked) > 5 and engine.summary not in engine.asked[1]
    with pytest.raises(CannotShorten):
        async for _ in compaction.shorten(engine, [Turn(1, "user", "Hi")], None, "Sum up.", 4):
            pass


async def test_a_later_summary_keeps_what_the_earlier_one_says() -> None:
    engine = Summarizer()  # noqa: F811
    engine.summary = "- Marta flies on May 12.\n- The budget is now 2900."
    turns = [Turn(1, "user", "word " * 100)]
    earlier = "- Marta flies on May 12.\n- The budget is 2400."
    results = [p async for p in compaction.shorten(engine, turns, earlier, "Sum up.", 4)]
    assert results[-1]["summary"] == f"{earlier}\n- The budget is now 2900."
    assert "the later one is right" in compaction.system_with("", results[-1]["summary"])


async def test_a_model_that_gets_stuck_leaves_clean_notes() -> None:
    class Stuck(Summarizer):
        async def chat(
            self, sent: list[dict[str, str]], sampling: dict[str, Any]
        ) -> AsyncGenerator[dict[str, Any], None]:
            yield {"text": "- No stairs.\n- Eat out.\n- No stairs.\n- Eat out.\n- No sta"}
            yield {"stats": {"cut": True}}

    turns = [Turn(1, "user", "word " * 100)]
    results = [p async for p in compaction.shorten(Stuck(), turns, None, "Sum up.", 4)]
    assert results[-1]["summary"] == "- No stairs.\n- Eat out."


class Condenser(Summarizer):
    """Answers a request to condense notes with `condensed`, one word at a time."""

    condensed = "- Everything in short."
    cut = False

    async def chat(
        self, sent: list[dict[str, str]], sampling: dict[str, Any]
    ) -> AsyncGenerator[dict[str, Any], None]:
        if "<notes>" not in sent[-1]["content"]:
            async for piece in super().chat(sent, sampling):
                yield piece
            return
        for word in self.condensed.split(" "):
            yield {"text": f"{word} "}
        if self.cut:
            yield {"stats": {"cut": True}}


THINGS = ["sea", "sun", "tiles", "trams", "trains", "hills", "bread", "music", "markets", "parks"]
LONG_NOTES = "\n".join(
    f"- They like the {one} more than {two}." for one in THINGS for two in THINGS
)


async def condense(engine: Condenser, earlier: str) -> str:
    turns = [Turn(1, "user", "word " * 200)]
    results = [p async for p in compaction.shorten(engine, turns, earlier, "Sum up.", 4)]
    return results[-1]["summary"]


async def test_condensing_keeps_the_newest_notes_word_for_word() -> None:
    engine = Condenser()
    engine.summary = "- The flight home is now on May 25.\n- Car or train is still open."
    assert await condense(engine, LONG_NOTES) == f"- Everything in short.\n{engine.summary}"


async def test_condensing_puts_back_lost_codes_and_names() -> None:
    engine = Condenser()
    engine.condensed = "- Everything in short, for 3600 euros."
    facts = "- Budget: 3600 euros.\n- Hotel code PZ-2048.\n- They ruled out the Algarve."
    summary = await condense(engine, f"{facts}\n{LONG_NOTES}")
    assert summary == (
        "- Hotel code PZ-2048.\n- They ruled out the Algarve.\n"
        f"{engine.condensed}\n{engine.summary}"
    )


@pytest.mark.parametrize("condensed, cut", [("", False), ("- Half of it and then", True)])
async def test_condensing_that_fails_loses_no_new_notes(condensed: str, cut: bool) -> None:
    engine = Condenser()
    engine.condensed, engine.cut = condensed, cut
    summary = await condense(engine, LONG_NOTES)
    lines = summary.splitlines()
    assert lines[-1] == engine.summary and "Half of it" not in summary
    assert lines[:-1] == LONG_NOTES.splitlines()[-len(lines) + 1:]
    # It can't grow forever either: the oldest notes go when there are far too many.
    assert len(await condense(engine, LONG_NOTES * 20)) < 1000 * 4 / 2


async def test_quotes_what_the_person_said_and_the_model_left_out() -> None:
    engine = Summarizer()  # noqa: F811
    engine.summary = "- Dana plans a trip. The budget is 4200 euros."
    turns = [
        Turn(1, "user", "Hi, I'm Dana. Our budget is 4200 euros. Is 17 days too long?"),
        Turn(2, "assistant", "It is fine for 99 reasons."),
        Turn(3, "user", "It got expensive. The budget is now 3600 euros, not 4200."),
        Turn(4, "user", "I read this: " + "In 1755 there was an earthquake. " * 20),
    ]
    results = [p async for p in compaction.shorten(engine, turns, None, "Sum up.", 4)]
    assert results[-1]["summary"] == (
        '- The person said: "The budget is now 3600 euros, not 4200."\n' + engine.summary
    )


async def test_a_model_that_always_thinks_gets_room_and_progress_is_shown() -> None:
    class Thinker(Summarizer):
        async def chat(
            self, sent: list[dict[str, str]], sampling: dict[str, Any]
        ) -> AsyncGenerator[dict[str, Any], None]:
            budget = sampling["thinking_budget_tokens"]
            assert 0 < budget < sampling["max_tokens"]
            for _ in range(budget):
                yield {"thinking": "Hm. "}
            # More than was asked for, to see that it is stopped.
            for number in range(sampling["max_tokens"]):
                yield {"text": f"- Fact {number}\n"}

    engine = Thinker()
    turns = [Turn(1, "user", "word " * 400)]
    results = [p async for p in compaction.shorten(engine, turns, None, "Sum up.", 4)]
    progress = [result["progress"] for result in results[:-1]]
    assert progress == sorted(progress) and 0.4 < progress[len(progress) // 2] < 0.6
    lines = results[-1]["summary"].splitlines()
    assert lines[0] == "- Fact 0" and len(lines) < 1000 // 6


def test_leaves_room_for_a_reply() -> None:
    assert compaction.trigger(8192, 0.8, None) == 6553
    assert compaction.trigger(8192, 0.8, 3000) == 3000
    assert compaction.trigger(2048, 0.95, None) == 1792
    assert compaction.trigger(4096, 0.8, 100_000) == 3584
