from utils.hardware_detection import parse_cuda_version, parse_nvidia_smi

BANNER = "| NVIDIA-SMI 576.02   Driver Version: 576.02   CUDA Version: 12.9 |"


def test_reads_the_memory_the_driver_reports() -> None:
    [gpu] = parse_nvidia_smi("NVIDIA GeForce RTX 4090 Laptop GPU, 16376, 15900, 576.02, 8.9\n")
    assert gpu.name == "NVIDIA GeForce RTX 4090 Laptop GPU"
    assert gpu.vram_total == 16376 * 1024**2
    assert gpu.compute_capability == 8.9


def test_skips_cards_it_cannot_read() -> None:
    assert parse_nvidia_smi("") == []
    assert parse_nvidia_smi("Some GPU, [N/A], [N/A], 576.02, 8.9") == []
    assert parse_nvidia_smi("NVIDIA-SMI has failed") == []


def test_reads_the_cuda_version() -> None:
    assert parse_cuda_version(BANNER) == (12, 9)
    assert parse_cuda_version("CUDA UMD Version: 13.1") == (13, 1)
    assert parse_cuda_version("no driver") is None
