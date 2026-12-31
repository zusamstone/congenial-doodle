"""
Writes down how models run on this PC, for someone who helps with a problem. It has
nothing from chats, and leaves out the person's folder names.
"""
import time
from contextlib import aclosing
from pathlib import Path, PurePosixPath
from typing import Dict, List, Optional, Tuple

from engine import image_runtime, runtime
from engine.runtime import EngineError
from hub import fit
from services import NO_THINKING, Services
from utils.config import settings
from utils.portable_paths import get_logs_dir

QUESTION = "Count from 1 to 100 in words."
_TELLING = ("buffer size", "offloaded", "using device", "projected", "error", "failed")


def _gb(size: int) -> str:
    return f"{size / fit.GIB:.1f} GB"


async def _speed(services: Services) -> List[str]:
    """Let the loaded model write something, which shows how fast it really is."""
    if services.engine.state()["status"] != "ready":
        return ["Speed: not measured, because no model is loaded"]
    if services.card.holder:
        return ["Speed: not measured, because the model is in use"]
    turn = await services.card.take("chat", "Measuring the speed")
    try:
        return await _measure(services)
    finally:
        turn.release()


async def measure(
    services: Services, question: str = QUESTION
) -> Tuple[Optional[float], Optional[float]]:
    """
    Let the loaded model answer. Returns how many tokens a second it writes, and how many
    seconds the first word took. Only for whoever has a turn from `services.card`.
    """
    sampling = {"max_tokens": 100, "temperature": 0, **NO_THINKING}
    started = time.monotonic()
    first = None
    stats: Dict[str, float] = {}
    pieces = services.engine.chat([{"role": "user", "content": question}], sampling)
    async with aclosing(pieces):
        async for piece in pieces:
            if first is None and ("text" in piece or "thinking" in piece):
                first = time.monotonic() - started
            stats.update(piece.get("stats", {}))
    return stats.get("tokens_per_second"), first


async def _measure(services: Services) -> List[str]:
    try:
        speed, first = await measure(services)
    except EngineError as error:
        return [f"Speed: failed, {error}"]
    return [
        f"Speed: {speed:.1f} tokens per second" if speed else "Speed: unknown",
        f"First word after: {first:.1f} s" if first is not None else "First word: none",
    ]


async def write(services: Services) -> str:
    speed = await _speed(services)
    hardware = await services.hardware(refresh=True)
    state = services.engine.state()
    lines = [
        f"Congenial Doodle {settings.VERSION}",
        f"System: {hardware.os} {hardware.arch}",
        f"Processor: {hardware.cpu_name}, {hardware.cpu_cores} cores",
        f"Memory: {_gb(hardware.ram_total)}, {_gb(hardware.ram_available)} free",
    ]
    for gpu in hardware.gpus:
        free = f", {_gb(gpu.vram_free)} free" if gpu.vram_free is not None else ""
        driver = f", driver {gpu.driver_version}" if gpu.driver_version else ""
        lines.append(f"Graphics: {gpu.name}, {_gb(gpu.vram_total)}{free}{driver}")
    if not hardware.gpus:
        lines.append("Graphics: none found")
    if hardware.cuda_version:
        lines.append("CUDA: " + ".".join(map(str, hardware.cuda_version)))

    engine = f"{state['version']}, {state['backend']}" if state["installed"] else "not installed"
    lines += ["", f"Engine: llama.cpp {engine}"]
    if state["problem"]:
        lines.append(f"Problem: {state['problem']}")
    if state["error"]:
        lines.append(f"Error: {state['error']}")
    if state["model"]:
        layers = "chosen by the app" if state["gpu_layers"] is None else state["gpu_layers"]
        lines += [
            f"Model: {PurePosixPath(state['model']).name}, {state['context']} tokens",
            f"Layers on the card: {layers}",
        ]
        if state["memory"]:
            memory = state["memory"]
            lines.append(
                f"The model's memory: {_gb(memory['gpu'])} on the card "
                f"({memory['gpu_layers']} of {memory['layers']} layers), "
                f"{_gb(memory['ram'])} in system memory"
            )
    lines += speed

    installed = runtime.installed()
    if installed:
        lines += ["", "What the engine finds:"]
        name = Path(installed["server"]).parent.name
        lines += _tail(get_logs_dir() / f"devices-{name}.log", 15)
    if images := image_runtime.installed():
        lines += [
            "", f"Image engine: stable-diffusion.cpp {images['version']}, {images['backend']}",
            *_tail(get_logs_dir() / "image-engine-devices.log", 10),
        ]
    lines += ["", "From the engine's log:"]
    for line in _tail(get_logs_dir() / "llama-server.log", 5000):
        if "listening" in line:
            break  # What follows is about replies
        if any(word in line for word in _TELLING):
            lines.append(line)
    return "\n".join(lines).replace(str(Path.home()), "~") + "\n"


def _tail(path: Path, count: int) -> List[str]:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-count:]
    except OSError:
        return ["(no log)"]
    return [line[:300] for line in lines]
