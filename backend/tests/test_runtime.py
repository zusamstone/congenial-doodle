from dataclasses import replace

import pytest

from engine.runtime import pick_assets, pick_build
from utils.hardware_detection import GPUInfo, HardwareInfo

# From the llama.cpp release b12939
NAMES = [
    "llama-b12939-bin-macos-arm64.tar.gz",
    "llama-b12939-bin-ubuntu-x64.tar.gz",
    "llama-b12939-bin-ubuntu-vulkan-x64.tar.gz",
    "llama-b12939-bin-ubuntu-cuda-12.8-x64.tar.gz",
    "cudart-llama-b12939-bin-ubuntu-cuda-12.8-x64.tar.gz",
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
        assert assets[1].startswith("cudart") and expected in assets[1]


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
