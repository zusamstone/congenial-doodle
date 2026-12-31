import struct
from typing import Any

import httpx
import pytest

from hub import abilities, client
from utils.hardware_detection import HardwareInfo

ANSWER = "{%- if add_generation_prompt %}{{- '<|im_start|>assistant\\n"


@pytest.mark.parametrize(
    ("template", "expected"),
    [
        ("{% if enable_thinking is false %}<think>\\n\\n</think>{% endif %}", True),
        ("{%- set effort = reasoning_effort | default('high') -%}", True),
        (ANSWER + "<think>\\n' }}{%- endif %}", True),
        (ANSWER + "<think>\\n\\n</think>\\n\\n' }}{%- endif %}", False),
        # Qwen3-4B-Instruct-2507 only tidies up thoughts of other models.
        ("{{ content.split('<think>')|last }}" + ANSWER + "' }}{%- endif %}", False),
        # Qwen3-Coder
        ("You may provide optional reasoning for your function call" + ANSWER + "' }}", False),
        ("", False),
    ],
)
def test_knows_which_models_think(template: str, expected: bool) -> None:
    assert abilities.thinks(template) is expected


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("DeepSeek-R1-Distill-Qwen-7B-GGUF", True), ("QwQ-32B-GGUF", True),
        ("Phi-4-reasoning-plus-GGUF", True), ("Qwen3-4B-non-thinking-GGUF", False),
        ("Colour1-7B-GGUF", False), ("Rethinking-7B", False),
    ],
)
def test_knows_older_models_that_think_by_name(name: str, expected: bool) -> None:
    assert abilities.of_repository({"id": f"acme/{name}"}) == ["reasoning"] * expected


def test_only_promises_pictures_when_the_file_for_them_is_there() -> None:
    def of(*files: str, **more: Any) -> list[str]:
        return abilities.of_repository({"siblings": [{"rfilename": f} for f in files], **more})

    # Many repositories that have the file are tagged as text only, and the other way around.
    assert of("b-Q4_0.gguf", "mmproj-F16.gguf", pipeline_tag="text-generation") == ["pictures"]
    assert of("b-Q4_0.gguf", pipeline_tag="image-text-to-text") == []
    assert of("b-Q4_0.gguf", "mmproj-F16.gguf", pipeline_tag="audio-text-to-text") == []


def _projector(*kinds: str) -> bytes:
    def text(value: str) -> bytes:
        return struct.pack("<Q", len(value)) + value.encode()

    facts = b"".join(
        text(f"clip.has_{kind}_encoder") + struct.pack("<I?", 7, True) for kind in kinds
    )
    return b"GGUF" + struct.pack("<IQQ", 3, 0, len(kinds)) + facts


@pytest.mark.parametrize(
    ("start", "expected", "needs_file"),
    [
        (_projector("vision"), ["pictures", "tools"], True),
        (_projector("vision", "audio"), ["pictures", "sound", "tools"], True),
        (_projector("audio"), ["sound", "tools"], False),
        (None, ["pictures", "tools"], True),  # It couldn't be read
    ],
)
async def test_details_read_what_the_projector_is_for(
    monkeypatch: pytest.MonkeyPatch, laptop: HardwareInfo,
    start: bytes | None, expected: list[str], needs_file: bool,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("mmproj-F16.gguf"):
            return httpx.Response(206, content=start) if start else httpx.Response(500)
        if "/resolve/" in request.url.path:
            return httpx.Response(500)
        return httpx.Response(200, json={
            "id": "acme/seer", "pipeline_tag": "text-generation",
            "gguf": {"total": 8_000_000_000, "chat_template": "{{ tools }}"},
            "siblings": [
                {"rfilename": "seer-Q4_K_M.gguf", "size": 5_000_000_000},
                {"rfilename": "mmproj-F16.gguf", "size": 900_000_000},
            ],
        })

    for cache in ("_cache", "_shapes", "_senses"):
        monkeypatch.setattr(client, cache, {})
    monkeypatch.setattr(
        client, "http_client",
        lambda **kwargs: httpx.AsyncClient(transport=httpx.MockTransport(handler), **kwargs),
    )
    model = await client.details("acme/seer", laptop)
    assert model["abilities"] == expected
    files = [file["path"] for file in model["variants"][0]["files"]]
    assert ("mmproj-F16.gguf" in files) is needs_file

