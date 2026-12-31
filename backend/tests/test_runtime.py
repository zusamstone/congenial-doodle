import asyncio
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from engine import runtime
from engine.runtime import EngineError, pick_assets, pick_build
from engine.server import Engine
from utils.hardware_detection import GPUInfo, HardwareInfo

# From the llama.cpp release b12939
NAMES = [
    "llama-b12939-bin-macos-arm64.tar.gz",
    "llama-b12939-bin-ubuntu-x64.tar.gz",
    "llama-b12939-bin-ubuntu-vulkan-x64.tar.gz",
    "llama-b12939-bin-ubuntu-cuda-12.8-x64.tar.gz",
    "cudart-llama-b12939-bin-ubuntu-cuda-12.8-x64.tar.gz",
    "llama-b12939-bin-ubuntu-cuda-13.5-x64.tar.gz",
    "cudart-llama-b12939-bin-ubuntu-cuda-13.5-x64.tar.gz",
    "llama-b12939-bin-win-cpu-x64.zip",
    "llama-b12939-bin-win-cpu-arm64.zip",
    "llama-b12939-bin-win-cuda-12.4-x64.zip",
    "cudart-llama-bin-win-cuda-12.4-x64.zip",
    "llama-b12939-bin-win-cuda-13.5-x64.zip",
    "cudart-llama-bin-win-cuda-13.5-x64.zip",
    "llama-b12939-bin-win-cuda-13.5-arm64.zip",
    "llama-b12939-bin-win-vulkan-x64.zip",
    "llama-b12939-bin-win-sycl-x64.zip",
]


@pytest.mark.parametrize(
    ("driver", "capability", "expected"),
    [
        ((12, 8), 8.9, "win-cuda-12.4"),  # RTX 40, older driver
        ((13, 0), 8.9, "win-cuda-13.5"),  # RTX 40, current driver
        ((13, 0), 6.1, "win-cuda-12.4"),  # GTX 10, which CUDA 13 dropped
        ((13, 0), 12.0, "win-cuda-13.5"),  # RTX 50
        ((12, 9), 12.0, "win-vulkan"),  # RTX 50 with a driver too old for CUDA 13
        ((11, 8), 8.6, "win-vulkan"),
    ],
)
def test_picks_the_cuda_build_for_the_card(
    laptop: HardwareInfo, driver: tuple[int, int], capability: float, expected: str
) -> None:
    gpu = replace(laptop.gpus[0], compute_capability=capability)
    choice = pick_assets(NAMES, replace(laptop, gpus=[gpu], cuda_version=driver))
    assert choice is not None
    backend, assets = choice
    assert expected in assets[0]
    if backend == "CUDA":
        # Linux has a runtime for the same CUDA version, which Windows can't load.
        assert assets[1].startswith("cudart") and expected in assets[1]


def test_picks_the_linux_runtime_on_linux(laptop: HardwareInfo) -> None:
    choice = pick_assets(NAMES, replace(laptop, os="Linux", cuda_version=(13, 0)))
    assert choice and all("ubuntu-cuda-13.5" in name for name in choice[1])


def test_picks_builds_for_other_pcs(laptop: HardwareInfo) -> None:
    amd = replace(laptop, gpus=[GPUInfo("Radeon", "AMD", 8)], cuda_version=None)
    assert pick_assets(NAMES, amd) == ("Vulkan", ["llama-b12939-bin-win-vulkan-x64.zip"])
    none = replace(laptop, gpus=[], cuda_version=None)
    assert pick_assets(NAMES, none) == ("CPU", ["llama-b12939-bin-win-cpu-x64.zip"])
    mac = replace(none, os="Darwin", arch="arm64")
    assert pick_assets(NAMES, mac) == ("Metal", ["llama-b12939-bin-macos-arm64.tar.gz"])
    linux = replace(none, os="Linux")
    assert pick_assets(NAMES, linux) == ("CPU", ["llama-b12939-bin-ubuntu-x64.tar.gz"])


def test_skips_a_release_that_is_still_uploading(laptop: HardwareInfo) -> None:
    releases = [
        {"tag_name": "new", "assets": []},
        {"tag_name": "old", "assets": [{"name": name, "size": 1} for name in NAMES]},
    ]
    build = pick_build(releases, laptop)
    assert build is not None and build.tag == "old"


CUDA_REFUSED = """ggml_cuda_init: failed to initialize CUDA: forward compatibility was attempted
Available devices:
  (none)
"""
VULKAN_WORKS = """Available devices:
  Vulkan0: NVIDIA GeForce RTX 4050 Laptop GPU (5921 MiB, 5180 MiB free)
"""


def test_skips_builds_that_do_not_work(laptop: HardwareInfo) -> None:
    vulkan = pick_assets(NAMES, laptop, {"CUDA"})
    assert vulkan and vulkan[0] == "Vulkan"
    cpu = pick_assets(NAMES, laptop, {"CUDA", "Vulkan"})
    assert cpu and cpu[0] == "CPU"


@pytest.fixture
def answers(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """What each build says when it is asked for its devices. Nothing is downloaded."""
    says = {"CUDA": CUDA_REFUSED, "Vulkan": VULKAN_WORKS, "CPU": "Available devices:\n  (none)"}

    async def unpack(hardware: HardwareInfo, _progress: Any, skip: Any) -> dict[str, Any]:
        choice = pick_assets(NAMES, hardware, skip)
        assert choice
        return _engine(choice[0])

    def ask(server: Path) -> tuple[list[str], str]:
        output = says[server.parent.name]
        return runtime._DEVICE.findall(output), output

    monkeypatch.setattr(runtime, "_install_build", unpack)
    monkeypatch.setattr(runtime, "find_devices", ask)
    return says


def _engine(backend: str) -> dict[str, Any]:
    server = runtime.get_engine_dir() / backend / runtime.SERVER_NAME
    server.parent.mkdir(parents=True, exist_ok=True)
    server.touch()
    return {"version": "b1", "backend": backend, "server": str(server)}


def test_replaces_an_engine_that_cannot_use_the_card(
    laptop: HardwareInfo, answers: dict[str, str]
) -> None:
    runtime._remember(_engine("CUDA"))
    engine = Engine()
    asyncio.run(engine.prepare(laptop))
    info = runtime.installed()
    assert info and (info["backend"], info["devices"]) == ("Vulkan", ["Vulkan0"])
    assert engine.status == "idle" and not engine.gpu_unusable()
    assert not (runtime.get_engine_dir() / "CUDA").exists()


def test_says_when_no_engine_can_use_the_card(
    laptop: HardwareInfo, answers: dict[str, str]
) -> None:
    answers["Vulkan"] = answers["CPU"]
    info = asyncio.run(runtime.install(laptop, lambda *_: None))
    assert info["backend"] == "CPU" and "Updating the driver" in info["problem"]
    assert Engine().gpu_unusable()


def test_keeps_to_the_engine_that_the_person_chose(
    laptop: HardwareInfo, answers: dict[str, str]
) -> None:
    answers["CUDA"] = VULKAN_WORKS.replace("Vulkan0", "CUDA0")

    def install(choice: Any = None) -> tuple[Any, ...]:
        info = asyncio.run(runtime.install(laptop, lambda *_: None, choice))
        return info["backend"], info["wanted"], info["problem"], Engine().gpu_unusable()

    assert install("Vulkan") == ("Vulkan", "Vulkan", None, False)
    assert install() == ("Vulkan", "Vulkan", None, False)  # An update changes nothing
    assert install("CPU") == ("CPU", "CPU", None, True)
    assert install("auto") == ("CUDA", "auto", None, False)


def test_repairs_a_cuda_engine_that_was_installed_wrongly(
    laptop: HardwareInfo, answers: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    replies = iter([answers["CPU"], VULKAN_WORKS.replace("Vulkan0", "CUDA0")])

    def ask(_server: Path) -> tuple[list[str], str]:
        output = next(replies)
        return runtime._DEVICE.findall(output), output

    monkeypatch.setattr(runtime, "find_devices", ask)
    runtime._remember(_engine("CUDA"))
    asyncio.run(Engine().prepare(laptop))
    info = runtime.installed()
    assert info and (info["backend"], info["devices"]) == ("CUDA", ["CUDA0"])


def test_keeps_a_working_engine(laptop: HardwareInfo, answers: dict[str, str]) -> None:
    answers["CUDA"] = VULKAN_WORKS.replace("Vulkan0", "CUDA0")
    runtime._remember(_engine("CUDA"))
    asyncio.run(Engine().prepare(laptop))
    info = runtime.installed()
    assert info and (info["backend"], info["problem"]) == ("CUDA", None)


def test_offline_the_old_engine_stays(
    laptop: HardwareInfo, answers: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def offline(*_: Any) -> None:
        raise EngineError("No internet")

    monkeypatch.setattr(runtime, "_install_build", offline)
    runtime._remember(_engine("CUDA"))
    engine = Engine()
    asyncio.run(engine.prepare(laptop))
    info = runtime.installed()
    assert info and info["backend"] == "CUDA" and engine.gpu_unusable()
    assert (engine.status, engine.error) == ("idle", None)


@pytest.mark.skipif(sys.platform == "win32", reason="the stand-in engine is a shell script")
def test_asks_an_engine_for_its_devices(tmp_path: Path) -> None:
    server = tmp_path / "llama-server"
    server.write_text(f"#!/bin/sh\ncat <<'END'\n{VULKAN_WORKS}END\n")
    server.chmod(0o755)
    assert runtime.find_devices(server)[0] == ["Vulkan0"]
    assert runtime.find_devices(tmp_path / "missing")[0] == []


HELP = """----- common params -----

-h,    --help, --usage                  print usage and exit
-ncmoe, --n-cpu-moe N                   keep the Mixture of Experts weights of the first N layers
--moe-cache-fit                         pick the MoE cache arguments that are not given
-fit,  --fit [on|off]                   whether to adjust unset arguments (see --fit-target)
"""


def test_asks_the_engine_once_which_options_it_knows(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = []

    def run(command: list[str], **_how: Any) -> Any:
        asked.append(command[1:])
        return subprocess.CompletedProcess(command, 0, HELP.encode())

    monkeypatch.setattr(runtime.subprocess, "run", run)
    (runtime.get_engine_dir() / "current.json").unlink(missing_ok=True)
    assert not runtime.has_option("--moe-cache-fit")  # No engine yet
    runtime._remember(_engine("CUDA"))
    assert runtime.has_option("--moe-cache-fit") and runtime.has_option("--fit")
    assert not runtime.has_option("--moe-cache") and not runtime.has_option("--spec-type")
    assert asked == [["--help"]]


def test_an_engine_that_cannot_be_asked_knows_no_new_options(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def run(command: list[str], **_how: Any) -> Any:
        raise OSError("gone")

    monkeypatch.setattr(runtime.subprocess, "run", run)
    runtime._remember(_engine("CPU"))
    assert not runtime.has_option("--moe-cache-fit")
