"""
Hardware detection.

Finds what matters for running models: graphics memory, system memory and CPU.
Every probe is best effort. A probe that fails reports nothing and never raises,
so the app always starts.
"""
import platform
import re
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import psutil
from loguru import logger

MIB = 1024 * 1024


@dataclass
class GPUInfo:
    """One graphics card. Memory is in bytes."""

    name: str
    vendor: str
    vram_total: int
    vram_free: Optional[int] = None
    driver_version: Optional[str] = None
    compute_capability: Optional[float] = None


@dataclass
class HardwareInfo:
    """What the PC offers for running models. Memory is in bytes."""

    os: str
    arch: str
    cpu_name: str
    cpu_cores: int
    cpu_threads: int
    ram_total: int
    ram_available: int
    unified_memory: bool = False
    cuda_version: Optional[Tuple[int, int]] = None
    gpus: List[GPUInfo] = field(default_factory=list)

    @property
    def used_gpus(self) -> List[GPUInfo]:
        """The cards that models run on: every NVIDIA card, else the biggest other one."""
        nvidia = [gpu for gpu in self.gpus if gpu.vendor == "NVIDIA"]
        return nvidia or sorted(self.gpus, key=lambda gpu: gpu.vram_total)[-1:]

    @property
    def vram_total(self) -> int:
        """Graphics memory of the cards that would be used together."""
        return sum(gpu.vram_total for gpu in self.used_gpus)

    def to_dict(self) -> Dict[str, Any]:
        return {**asdict(self), "vram_total": self.vram_total}


def _run(command: List[str]) -> str:
    """Run a probe and return its output, or an empty string if it fails."""
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=10, creationflags=flags
        )
        return result.stdout if result.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
        return ""


def normalize_arch(machine: str) -> str:
    """Map platform names to the two that matter here: x64 and arm64."""
    return "arm64" if machine.lower() in ("arm64", "aarch64") else "x64"


def parse_nvidia_smi(csv_output: str) -> List[GPUInfo]:
    """Parse `nvidia-smi --query-gpu=... --format=csv,noheader,nounits`."""
    gpus = []
    for line in csv_output.strip().splitlines():
        parts = [part.strip() for part in line.split(",")]
        if len(parts) != 5:
            continue
        name, total, free, driver, capability = parts
        try:
            vram_total = int(float(total)) * MIB
        except ValueError:
            continue  # Cards that share system memory report "[N/A]"
        gpus.append(
            GPUInfo(
                name=name,
                vendor="NVIDIA",
                vram_total=vram_total,
                vram_free=int(float(free)) * MIB if re.fullmatch(r"[\d.]+", free) else None,
                driver_version=driver,
                compute_capability=(
                    float(capability) if re.fullmatch(r"\d+\.\d+", capability) else None
                ),
            )
        )
    return gpus


def parse_cuda_version(banner: str) -> Optional[Tuple[int, int]]:
    """Read the newest CUDA version the driver supports from nvidia-smi's banner."""
    match = re.search(r"CUDA[^:\n]*Version\s*:\s*(\d+)\.(\d+)", banner)
    return (int(match.group(1)), int(match.group(2))) if match else None


def _nvidia_gpus() -> List[GPUInfo]:
    return parse_nvidia_smi(
        _run(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.total,memory.free,driver_version,compute_cap",
                "--format=csv,noheader,nounits",
            ]
        )
    )


def free_graphics_memory() -> Optional[int]:
    """Graphics memory that is free right now, or None if only a guess is possible."""
    free = [gpu.vram_free for gpu in _nvidia_gpus()]
    return sum(size for size in free if size is not None) if any(free) else None


def _vendor(name: str) -> str:
    lowered = name.lower()
    if "nvidia" in lowered or "geforce" in lowered:
        return "NVIDIA"
    if "amd" in lowered or "radeon" in lowered:
        return "AMD"
    if "intel" in lowered:
        return "Intel"
    return "Other"


_VIRTUAL_ADAPTERS = (
    "microsoft basic", "hyper-v", "parsec", "virtual", "remote desktop",
)
_LINUX_VENDORS = {
    "0x1002": ("AMD Radeon", "AMD"),
    "0x8086": ("Intel Graphics", "Intel"),
    "0x10de": ("NVIDIA GPU", "NVIDIA"),
}


def _is_virtual_gpu(name: str) -> bool:
    lowered = name.lower()
    return any(marker in lowered for marker in _VIRTUAL_ADAPTERS)


def _active_windows_display_keys(winreg: Any) -> set[str]:
    """Subkey indices like '0000' linked by currently active video devices."""
    active: set[str] = set()
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DEVICEMAP\VIDEO") as video:
            count = winreg.QueryInfoKey(video)[1]
            for value_index in range(count):
                name, target, _ = winreg.EnumValue(video, value_index)
                if not name.startswith(r"\Device\Video") or not isinstance(target, str):
                    continue
                match = re.search(
                    r"\\\{4d36e968-e325-11ce-bfc1-08002be10318\}\\(\d{4})$", target, re.IGNORECASE
                )
                if match:
                    active.add(match.group(1))
    except OSError:
        pass
    return active


def _windows_gpus() -> List[GPUInfo]:
    """Read active physical graphics cards from the registry, which has the true 64-bit size."""
    try:
        import winreg
    except ImportError:
        return []
    base = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    active = _active_windows_display_keys(winreg)
    all_gpus: List[tuple[str, GPUInfo]] = []
    seen: set[tuple[str, int]] = set()
    for index in range(16):
        key_name = f"{index:04d}"
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"{base}\{key_name}") as key:
                name = str(winreg.QueryValueEx(key, "DriverDesc")[0])
                size = winreg.QueryValueEx(key, "HardwareInformation.qwMemorySize")[0]
        except OSError:
            continue
        if isinstance(size, int) and size > 0 and not _is_virtual_gpu(name):
            entry = (name, size)
            if entry in seen:
                continue
            seen.add(entry)
            all_gpus.append((key_name, GPUInfo(name=name, vendor=_vendor(name), vram_total=size)))
    matched = [gpu for key_name, gpu in all_gpus if key_name in active]
    return matched if matched else [gpu for _, gpu in all_gpus]


def _linux_gpu_from_sysfs(vram_file: Path) -> Optional[GPUInfo]:
    try:
        vram_total = int(vram_file.read_text().strip())
    except (OSError, ValueError):
        return None
    vendor_file = vram_file.parent / "vendor"
    vendor_id = ""
    try:
        vendor_id = vendor_file.read_text().strip().lower()
    except OSError:
        pass
    name, vendor = _LINUX_VENDORS.get(vendor_id, ("Graphics card", "Other"))
    return GPUInfo(name=name, vendor=vendor, vram_total=vram_total)


def _linux_gpus() -> List[GPUInfo]:
    gpus = []
    for path in Path("/sys/class/drm").glob("card[0-9]*/device/mem_info_vram_total"):
        gpu = _linux_gpu_from_sysfs(path)
        if gpu is not None:
            gpus.append(gpu)
    return gpus


def _cpu_name() -> str:
    system = platform.system()
    if system == "Windows":
        try:
            import winreg

            path = r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
                return str(winreg.QueryValueEx(key, "ProcessorNameString")[0]).strip()
        except (ImportError, OSError):
            pass
    elif system == "Darwin":
        name = _run(["sysctl", "-n", "machdep.cpu.brand_string"]).strip()
        if name:
            return name
    else:
        try:
            match = re.search(r"model name\s*:\s*(.+)", Path("/proc/cpuinfo").read_text())
            if match:
                return match.group(1).strip()
        except OSError:
            pass
    return platform.processor() or platform.machine() or "Unknown"


def get_hardware_info() -> HardwareInfo:
    """Detect the PC's hardware. Takes up to a few seconds, so call it off the event loop."""
    system = platform.system()
    arch = normalize_arch(platform.machine())
    memory = psutil.virtual_memory()
    info = HardwareInfo(
        os=system,
        arch=arch,
        cpu_name=_cpu_name(),
        cpu_cores=psutil.cpu_count(logical=False) or 1,
        cpu_threads=psutil.cpu_count(logical=True) or 1,
        ram_total=memory.total,
        ram_available=memory.available,
    )
    if system == "Darwin" and arch == "arm64":
        # The GPU shares system memory, and macOS lets it use about three quarters.
        info.unified_memory = True
        info.gpus = [
            GPUInfo(name=info.cpu_name, vendor="Apple", vram_total=int(memory.total * 0.75))
        ]
        return info

    info.gpus = _nvidia_gpus()
    if info.gpus:
        info.cuda_version = parse_cuda_version(_run(["nvidia-smi"]))
    elif system == "Windows":
        info.gpus = _windows_gpus()
    elif system == "Linux":
        info.gpus = _linux_gpus()
    logger.info(
        "Hardware: {} | {} GB RAM | GPUs: {}",
        info.cpu_name,
        round(info.ram_total / 1024**3),
        ", ".join(f"{g.name} ({g.vram_total / 1024**3:.0f} GB)" for g in info.gpus) or "none",
    )
    return info
