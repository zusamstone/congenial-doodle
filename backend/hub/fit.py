"""
Estimates whether a model fits a PC, and which file of a model suits it best.

These are estimates. The engine makes the final decision when it loads a model:
it moves as many layers to the graphics card as fit, and the rest run on the CPU.
"""
import math
import re
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional, Sequence

from hub.gguf import Shape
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
# The size of a cache of 8-bit numbers (34 bytes for every 32), compared with 16 bits.
SMALL_CACHE = 34 / 64
# Memory the engine leaves free on the graphics card for the desktop, unless the person chose.
GPU_RESERVE = 1 * GIB
# Working memory that llama.cpp needs besides the model and the conversation.
COMPUTE_BUFFER = int(0.6 * GIB)
# Working memory for guessing ahead, besides the helper's own file. It was 70 MB for Gemma 4
# E2B, and the bigger models are wider.
GUESS_BUFFER = GIB // 4
# System memory for the engine itself when part of the model runs there.
PROCESS_MEMORY = GIB // 2
# What common image models need to run without being moved in and out of the card, such as
# FLUX.2 klein 4B, Z-Image Turbo in 8 bits and SDXL. Image apps don't tell it in advance.
PICTURE_MEMORY = 12 * GIB
# Working memory of the built-in image generator besides the files, measured with the engine's
# `--dry-run` for five models: while it reads the description, draws a picture of 1024 by
# 1024, and turns the result into a picture. That last step takes 2.6 GiB on cards with a
# short cut for it and 6.7 GiB without, so where that is too much it goes in tiles.
READING_BUFFER = int(0.2 * GIB)
DRAWING_BUFFER = int(1.1 * GIB)
PAINTING_BUFFER = 7 * GIB
TILE_SIDE = 512
# Experts are stored with slightly fewer bits than the rest of a model. In Q4_K_M files of
# five models their share of the bytes was 0.94 to 1.0 of their share of the parameters.
EXPERT_BYTES = 0.94
# The most of a file that counts as experts, so that the rest is never estimated at nothing.
MOST_EXPERTS = 0.95
# A lookup table takes at least this much for each row's number. The engine leaves a table
# on the disk when it is bigger than 4 GiB, and reads the few rows that a word needs.
TABLE_BYTES_PER_PARAM = 4.5 / 8
TABLE_ON_DISK_FROM = 4 * GIB
# The share of a file that is experts when only the model's name says that it has them.
# The five measured models had 0.85 to 0.95.
NAMED_EXPERTS = 0.85

_QUANT = re.compile(
    r"(?<![A-Za-z0-9])((?:UD-)?(?:IQ|TQ|Q)\d(?:_[A-Z0-9]+)*|MXFP4|BF16|F16|F32)(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_SIZE_IN_NAME = re.compile(
    r"(?<![A-Za-z0-9.])(?:(\d+)x)?(\d+(?:\.\d+)?)([BM])(?![A-Za-z0-9])", re.IGNORECASE
)
# Names such as Qwen4-35B-A3B: 35 billion parameters, of which a word uses 3 billion.
_ACTIVE_IN_NAME = re.compile(r"\d[BM]-A\d+(?:\.\d+)?B(?![A-Za-z0-9])", re.IGNORECASE)


def named_with_experts(name: str) -> bool:
    """Whether a model's name says that it is a mixture of experts. A search knows no more."""
    return _ACTIVE_IN_NAME.search(name.rsplit("/", 1)[-1]) is not None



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


def helps(file: str, model: str) -> bool:
    """
    Whether a file is the helper that guesses ahead for a model, by their names. Such as
    MTP/mtp-gemma-4-12b-it-Q8_0.gguf for gemma-4-12b-it-Q4_K_M.gguf.
    """
    name = file.rsplit("/", 1)[-1].lower()
    if not name.startswith("mtp-") or not name.endswith(".gguf"):
        return False
    whose = _QUANT.sub("", name.removeprefix("mtp-").removesuffix(".gguf")).strip("-_.")
    rest = model.rsplit("/", 1)[-1].lower()
    return rest.startswith(whose) and not (whose and rest[len(whose) :][:1].isalnum())


def params_from_name(name: str) -> Optional[int]:
    """Read a parameter count such as 7B, 1.5B, 270M or 8x7B from a model's name."""
    match = _SIZE_IN_NAME.search(name.rsplit("/", 1)[-1])
    if not match:
        return None
    count = float(match.group(2)) * (1e9 if match.group(3).upper() == "B" else 1e6)
    return int(count * int(match.group(1) or 1))


def table_on_disk(file_size: int, shape: Optional[Shape]) -> int:
    """The part of a file that stays on the disk: a lookup table, when it is a big one."""
    if not shape or not shape.table_params:
        return 0
    table = min(int(shape.table_params * TABLE_BYTES_PER_PARAM), file_size // 2)
    return table if table > TABLE_ON_DISK_FROM else 0


def expert_memory(file_size: int, params: Optional[int], shape: Optional[Shape]) -> int:
    """The part of a file's weights that is experts. 0 for a model without them."""
    if not shape or not shape.expert_params:
        return 0
    weights = file_size - table_on_disk(file_size, shape)
    share = shape.expert_params / (params or weights / Q4_BYTES_PER_PARAM)
    return int(weights * min(MOST_EXPERTS, share * EXPERT_BYTES))


def usable_context(context: int, shape: Optional[Shape]) -> int:
    """
    The context a model gets when this one is asked for. llama.cpp never lets a chat grow
    past what the model was trained for, but it does take the memory for all that was asked.
    """
    return min(context, shape.trained_context) if shape and shape.trained_context else context


def model_memory(
    file_size: int,
    params: Optional[int] = None,
    context: int = DEFAULT_CONTEXT,
    shape: Optional[Shape] = None,
    small_cache: bool = False,
) -> int:
    """
    The memory for a model's weights and its conversation cache. The cache is exact
    when the model's shape is known, and a guess before that.
    """
    file_size -= table_on_disk(file_size, shape)
    if shape:
        cache = shape.cache_size(usable_context(context, shape))
    else:
        effective_params = params or file_size / Q4_BYTES_PER_PARAM
        # About 1 GiB for an 8B model at 8K context, growing slower than the model does.
        cache = int(GIB * math.sqrt(effective_params / 8e9) * context / DEFAULT_CONTEXT)
    return file_size + int(cache * (SMALL_CACHE if small_cache else 1))


def ram_budget(ram_total: int) -> int:
    """System memory a model may use. The rest is for Windows and other apps."""
    return int(0.75 * min(ram_total, 16 * GIB) + 0.85 * max(0, ram_total - 16 * GIB))


def gpu_budget(hardware: HardwareInfo, reserve: int = GPU_RESERVE) -> int:
    """
    Graphics memory a model may use: what other apps leave free, minus a margin.

    Only the card's own memory counts. Windows also offers "shared" graphics memory,
    but that is system memory reached the slow way.
    """
    return sum(
        max(0, (card.vram_total if card.vram_free is None else card.vram_free) - reserve)
        for card in hardware.used_gpus
    )


def room_beside(
    picture: "Estimate", chat_model_on_gpu: int, free: Optional[int], ram_free: int
) -> bool:
    """
    The same for the built-in image generator, whose needs are known. Both can also run in
    system memory.
    """
    if picture.ram_memory > ram_free:
        return False
    if not picture.gpu_memory or not chat_model_on_gpu:
        return True
    return free is not None and free >= picture.gpu_memory + GPU_RESERVE


def room_for_pictures(chat_model_on_gpu: int, free: Optional[int]) -> bool:
    """
    Whether an image model can work next to the chat model that is loaded. `free` is the
    graphics memory left beside it, or None when nobody can tell.
    """
    return chat_model_on_gpu == 0 or (free is not None and free >= PICTURE_MEMORY)


@dataclass(frozen=True)
class Estimate:
    """How a model would run on this PC, and the memory it would take, in bytes."""

    fit: str
    gpu_memory: int = 0
    ram_memory: int = 0
    gpu_share: float = 0  # The part of the model on the graphics card, from 0 to 1
    over_gpu: bool = False  # Whether a split chosen by hand asks too much of the card
    # Whether the card has everything that each word needs, and only experts wait in
    # system memory. That is much faster than a split through the layers.
    experts_in_ram: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def estimate(
    file_size: Optional[int],
    hardware: HardwareInfo,
    params: Optional[int] = None,
    context: int = DEFAULT_CONTEXT,
    shape: Optional[Shape] = None,
    gpu_layers: Optional[int] = None,
    small_cache: bool = False,
    has_experts: bool = False,
    reserve: int = GPU_RESERVE,
    helper: Optional[int] = None,
) -> Estimate:
    """
    Say how a model file of this size would run on this PC.

    A model that is too big for the graphics card is split: as many whole layers as fit
    go on the card, and system memory must have room for the rest. `gpu_layers` is a
    split that the person chose instead. `has_experts` is for a model whose shape isn't
    known yet, but whose name says that it has experts. `reserve` is what stays free on
    each graphics card. `helper` is the size of the file that guesses ahead: None when
    nothing guesses, and 0 when the model does it by itself.

    A mixture-of-experts model is split another way, as llama.cpp does it: everything
    but the experts goes on the card first, then the experts of as many layers as fit.
    """
    if not file_size:
        return Estimate(UNKNOWN)
    model = model_memory(file_size, params, context, shape, small_cache)
    gpu = gpu_budget(hardware, reserve)
    # What goes on the card first, however the model is split
    buffer = COMPUTE_BUFFER + (0 if helper is None else helper + GUESS_BUFFER)
    experts = expert_memory(file_size, params, shape)
    if has_experts and not shape:
        experts = int(file_size * NAMED_EXPERTS)
    always = model - experts + buffer  # What every word needs
    if (
        experts and gpu_layers is None and not hardware.unified_memory
        and hardware.used_gpus and always <= gpu < model + buffer
    ):
        a_layer = experts / shape.layers if shape else 1
        on_gpu = int(a_layer * math.floor((gpu - always) / a_layer))
        ram = experts - on_gpu + PROCESS_MEMORY
        return Estimate(
            TOO_BIG if ram > ram_budget(hardware.ram_total) else PARTIAL,
            always + on_gpu, ram, round((model - experts + on_gpu) / model, 3),
            experts_in_ram=True,
        )
    if gpu_layers is not None and shape and hardware.used_gpus:
        share = min(gpu_layers, shape.layers) / shape.layers
    elif model + buffer <= gpu:
        share = 1.0
    else:
        share = max(0, gpu - buffer) / model
        if shape:
            share = math.floor(share * shape.layers) / shape.layers
    on_gpu = int(model * share)
    needs_gpu = on_gpu + buffer if share else 0
    if share == 1 and needs_gpu <= gpu:
        return Estimate(GPU, needs_gpu, 0, 1)
    over_gpu = needs_gpu > gpu
    ram = 0 if share == 1 else model - on_gpu + PROCESS_MEMORY + (0 if share else buffer)
    # With unified memory, both parts come out of the graphics budget.
    room = gpu - needs_gpu if hardware.unified_memory else ram_budget(hardware.ram_total)
    fit = TOO_BIG if over_gpu or ram > room else PARTIAL if share else CPU
    return Estimate(fit, needs_gpu, ram, round(share, 3), over_gpu)


@dataclass(frozen=True)
class PictureNeeds:
    """The files of an image model, in bytes, and the side of the pictures it makes."""

    reading: int  # The part that understands the description
    drawing: int
    side: int


def paints_in_tiles(width: int, height: int, free: int) -> bool:
    """Whether the last step for a picture of this size has to go in tiles to fit."""
    area = width * height
    return area > TILE_SIDE ** 2 and PAINTING_BUFFER * area / 1024 ** 2 > free


def estimate_picture(needs: PictureNeeds, hardware: HardwareInfo) -> Estimate:
    """
    Say how the built-in image generator would run a model. It does one thing after the
    other, reading, drawing and painting, and only has the files for that in memory. What
    doesn't fit on the card waits in system memory, which is slower.
    """
    area = (needs.side / 1024) ** 2
    most = max(
        needs.reading + READING_BUFFER,
        needs.drawing + int(DRAWING_BUFFER * area),
        int(PAINTING_BUFFER * min(area, (TILE_SIDE / 1024) ** 2)),
    )
    gpu = gpu_budget(hardware)
    if gpu >= most:
        return Estimate(GPU, most, 0, 1)
    ram = max(needs.reading, needs.drawing) + PROCESS_MEMORY
    # Less than this doesn't even hold what is being calculated.
    if gpu < int(DRAWING_BUFFER * area) + GIB // 2:
        ram, gpu = most + PROCESS_MEMORY, 0
    fit = TOO_BIG if ram > ram_budget(hardware.ram_total) else PARTIAL if gpu else CPU
    return Estimate(fit, gpu, ram, round(gpu / most, 3))


@dataclass
class Variant:
    """One downloadable version of a model: a single file, or all parts of a split one."""

    name: str
    quant: Optional[str]
    size: int
    files: List[Dict[str, Any]]
    estimate: Estimate = Estimate(UNKNOWN)

    @property
    def fit(self) -> str:
        return self.estimate.fit


def recommend(variants: Sequence[Variant]) -> Optional[Variant]:
    """
    Pick the version to suggest: the best quality that runs fully on the graphics
    card. If none does, the smallest good one, because that keeps the most of the model
    on the card, and the part in system memory is what slows replies down.

    Below 4 bits, answers get noticeably worse, so those are never suggested: a smaller
    model is the better choice. Uncompressed files are left out too, because they take
    twice the memory of 8 bits for no visible gain.
    """
    good = [v for v in variants if 4 <= (bits_of(v.quant) or 0) <= 8]
    # Q4_K_M is the starting point. Other 4-bit files only count when it's missing.
    standard = [v.size for v in good if (v.quant or "").removeprefix("UD-") == "Q4_K_M"]
    if standard:
        good = [v for v in good if v.size >= min(standard)]
    on_card = [v for v in good if v.fit == GPU]
    if on_card:
        return max(on_card, key=lambda v: v.size)
    return min(
        (v for v in good if v.fit in (PARTIAL, CPU)), key=lambda v: v.size, default=None
    )


def largest_params(
    hardware: HardwareInfo, fits: Sequence[str], context: int = DEFAULT_CONTEXT
) -> int:
    """The largest model, in parameters, whose Q4_K_M file gets one of these verdicts."""
    low, high = 0.0, 4e12
    for _ in range(60):
        middle = (low + high) / 2
        size = int(middle * Q4_BYTES_PER_PARAM)
        if size and estimate(size, hardware, int(middle), context).fit in fits:
            low = middle
        else:
            high = middle
    return int(low)


def guidance(hardware: HardwareInfo, context: int = DEFAULT_CONTEXT) -> Dict[str, int]:
    """The model sizes to suggest for this PC, in parameters and in bytes to download."""
    gpu_params = largest_params(hardware, (GPU,), context)
    max_params = largest_params(hardware, (GPU, PARTIAL, CPU), context)
    return {
        "gpu_params": gpu_params,
        "gpu_size": int(gpu_params * Q4_BYTES_PER_PARAM),
        "max_params": max_params,
        "max_size": int(max_params * Q4_BYTES_PER_PARAM),
    }
