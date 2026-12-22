"""
Estimates whether a model fits a PC, and which file of a model suits it best.

These are estimates. The engine makes the final decision when it loads a model:
it moves as many layers to the graphics card as fit, and the rest run on the CPU.
"""
import math
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence

from utils.hardware_detection import HardwareInfo

GIB = 1024**3
DEFAULT_CONTEXT = 8192

GPU = "gpu"  # Runs fully on the graphics card: fast
PARTIAL = "partial"  # Split between the graphics card and the CPU: slower
CPU = "cpu"  # No usable graphics card, but it fits in memory
TOO_BIG = "too_big"
UNKNOWN = "unknown"

# Bytes per parameter of a Q4_K_M file, the usual balance of size and quality.
Q4_BYTES_PER_PARAM = 0.61
# Memory the engine leaves free on the graphics card for the desktop.
GPU_RESERVE = 1 * GIB
# Memory left for the operating system and other apps.
RAM_RESERVE = 4 * GIB
RUNTIME_OVERHEAD = GIB // 2

_QUANT = re.compile(
    r"(?<![A-Za-z0-9])((?:UD-)?(?:IQ|TQ|Q)\d(?:_[A-Z0-9]+)*|MXFP4|BF16|F16|F32)(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_SIZE_IN_NAME = re.compile(
    r"(?<![A-Za-z0-9.])(?:(\d+)x)?(\d+(?:\.\d+)?)([BM])(?![A-Za-z0-9])", re.IGNORECASE
)


def quant_of(filename: str) -> Optional[str]:
    """Read the quantization, such as Q4_K_M, from a file name."""
    matches = _QUANT.findall(filename.rsplit("/", 1)[-1])
    return matches[-1].upper() if matches else None


def bits_of(quant: Optional[str]) -> Optional[int]:
    """Nominal bits per weight of a quantization."""
    if not quant:
        return None
    if quant in ("F16", "BF16"):
        return 16
    if quant == "F32":
        return 32
    match = re.search(r"\d", quant.replace("MXFP", ""))
    return int(match.group()) if match else None


def params_from_name(name: str) -> Optional[int]:
    """Read a parameter count such as 7B, 1.5B, 270M or 8x7B from a model's name."""
    match = _SIZE_IN_NAME.search(name.rsplit("/", 1)[-1])
    if not match:
        return None
    count = float(match.group(2)) * (1e9 if match.group(3).upper() == "B" else 1e6)
    return int(count * int(match.group(1) or 1))


def memory_needed(
    file_size: int, params: Optional[int] = None, context: int = DEFAULT_CONTEXT
) -> int:
    """Estimate the memory for a model's weights, its conversation cache and buffers."""
    effective_params = params or file_size / Q4_BYTES_PER_PARAM
    # About 1 GiB for an 8B model at 8K context, growing slower than the model does.
    cache = GIB * math.sqrt(effective_params / 8e9) * (context / DEFAULT_CONTEXT)
    return int(file_size + cache + RUNTIME_OVERHEAD)


def budgets(hardware: HardwareInfo) -> tuple[int, int]:
    """Return the memory a model may use: on the graphics card, and in total."""
    gpu = max(0, hardware.vram_total - GPU_RESERVE)
    if hardware.unified_memory:
        return gpu, gpu
    ram = max(0, hardware.ram_total - RAM_RESERVE)
    return gpu, gpu + ram


def verdict(
    file_size: Optional[int],
    hardware: HardwareInfo,
    params: Optional[int] = None,
    context: int = DEFAULT_CONTEXT,
) -> str:
    """Say how a model file of this size would run on this PC."""
    if not file_size:
        return UNKNOWN
    needed = memory_needed(file_size, params, context)
    gpu, total = budgets(hardware)
    if needed <= gpu:
        return GPU
    if needed <= total:
        return PARTIAL if gpu else CPU
    return TOO_BIG


@dataclass
class Variant:
    """One downloadable version of a model: a single file, or all parts of a split one."""

    name: str
    quant: Optional[str]
    size: int
    files: List[Dict[str, Any]]
    fit: str = UNKNOWN


def recommend(variants: Sequence[Variant], params: Optional[int]) -> Optional[Variant]:
    """
    Pick the version to suggest: the best quality that runs fully on the graphics
    card, else the most compact one that keeps good quality. Below 4 bits, answers
    get noticeably worse, so those are a last resort.
    """
    # Above 6 bits the gain is barely noticeable, except on very small models.
    top_bits = 8 if params and params < 4e9 else 6

    def pick(fits: Sequence[str], low: int, high: int, largest: bool) -> Optional[Variant]:
        matches = [
            v for v in variants if v.fit in fits and low <= (bits_of(v.quant) or 0) <= high
        ]
        if not matches:
            return None
        return (max if largest else min)(matches, key=lambda v: v.size)

    q4 = next((v for v in variants if v.quant == "Q4_K_M" and v.fit in (PARTIAL, CPU)), None)
    return (
        pick([GPU], 4, top_bits, largest=True)
        or q4
        or pick([PARTIAL, CPU], 4, 32, largest=False)
        or pick([GPU, PARTIAL, CPU], 0, 32, largest=True)
    )


def largest_params(budget: int, context: int = DEFAULT_CONTEXT) -> int:
    """The largest model, in parameters, whose Q4_K_M file fits a memory budget."""
    low, high = 0.0, 4e12
    for _ in range(60):
        middle = (low + high) / 2
        if memory_needed(int(middle * Q4_BYTES_PER_PARAM), int(middle), context) <= budget:
            low = middle
        else:
            high = middle
    return int(low)


def guidance(hardware: HardwareInfo) -> Dict[str, int]:
    """The model sizes to suggest for this PC, in parameters and in bytes to download."""
    gpu, total = budgets(hardware)
    gpu_params = largest_params(gpu) if gpu else 0
    max_params = largest_params(total)
    return {
        "gpu_params": gpu_params,
        "gpu_size": int(gpu_params * Q4_BYTES_PER_PARAM),
        "max_params": max_params,
        "max_size": int(max_params * Q4_BYTES_PER_PARAM),
    }
