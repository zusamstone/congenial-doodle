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


def test_filters_virtual_windows_adapters_and_maps_linux_vendors(tmp_path: object) -> None:
    from pathlib import Path

    from utils.hardware_detection import _is_virtual_gpu, _linux_gpu_from_sysfs

    assert _is_virtual_gpu("Microsoft Basic Display Adapter")
    assert _is_virtual_gpu("Parsec Virtual Display Adapter")
    assert not _is_virtual_gpu("NVIDIA GeForce RTX 4060")

    assert isinstance(tmp_path, Path)
    for vendor_id, expected in (
        ("0x1002\n", ("AMD Radeon", "AMD")),
        ("0x8086\n", ("Intel Graphics", "Intel")),
        ("0x10de\n", ("NVIDIA GPU", "NVIDIA")),
    ):
        card = tmp_path / vendor_id.strip()
        card.mkdir()
        (card / "mem_info_vram_total").write_text(str(8 * 1024**3))
        (card / "vendor").write_text(vendor_id)
        gpu = _linux_gpu_from_sysfs(card / "mem_info_vram_total")
        assert gpu is not None and (gpu.name, gpu.vendor) == expected
