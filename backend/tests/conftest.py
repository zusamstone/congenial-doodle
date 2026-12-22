"""Points the app at a temporary data folder before anything imports it."""
import os
import tempfile

os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="congenial-doodle-test-")

import pytest  # noqa: E402

from utils.hardware_detection import GPUInfo, HardwareInfo  # noqa: E402

GIB = 1024**3


@pytest.fixture
def laptop() -> HardwareInfo:
    """A Windows laptop with an 8 GB RTX 4060 and 16 GB of memory."""
    return HardwareInfo(
        os="Windows", arch="x64", cpu_name="Test CPU", cpu_cores=8, cpu_threads=16,
        ram_total=16 * GIB, ram_available=10 * GIB, cuda_version=(12, 8),
        gpus=[GPUInfo("RTX 4060 Laptop", "NVIDIA", 8 * GIB, compute_capability=8.9)],
    )
