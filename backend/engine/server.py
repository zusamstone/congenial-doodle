"""Starts llama.cpp's server with a model and streams chat replies from it."""
import asyncio
import json
import re
import secrets
import socket
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from typing import Any, AsyncGenerator, Dict, Iterator, List, Optional, Tuple

import httpx
import psutil
from loguru import logger

import library
from engine import outside, runtime
from engine.runtime import EngineError
from hub import gguf
from utils.hardware_detection import HardwareInfo
from utils.portable_paths import get_engine_dir, get_logs_dir

LOAD_TIMEOUT = 600
_MIB = 1024 * 1024
_BUFFER = re.compile(
    r"(\S*)\s+(\S+)\s+(model|KV|RS|compute|output) buffer size\s*=\s*([\d.]+) MiB"
)
_LOADS = "loading model tensors"
_LAYERS = re.compile(r"offloaded (\d+)/(\d+) layers to GPU")


class ContextFullError(EngineError):
    """The conversation no longer fits in the model's context."""


def _parts(content: Any) -> List[Dict[str, Any]]:
    return content if isinstance(content, list) else [{"type": "text", "text": content}]


def in_turns(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Join messages that follow one from the same side, such as a second question after a
    reply that was stopped before its first word. The chat formats of Gemma, Mistral and
    others refuse a conversation that doesn't take turns, and no model gains from one.
    The use of tools stays as it is, because each result belongs to one call.
    """
    turns: List[Dict[str, Any]] = []
    for message in messages:
        with_tools = message["role"] == "tool" or "tool_calls" in message
        if not turns or with_tools or turns[-1]["role"] != message["role"]:
            turns.append(dict(message))
            continue
        last, more = turns[-1], message["content"]
        if isinstance(last["content"], str) and isinstance(more, str):
            last["content"] = f"{last['content']}\n\n{more}"
        else:
            last["content"] = _parts(last["content"]) + _parts(more)
        last.update({name: value for name, value in message.items() if name != "content"})
    return turns


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def measured_memory(log: str, models: int = 1) -> Dict[str, int]:
    """
    Add up the memory that llama.cpp reports it took, by where it is. `models` is how many
    it loaded: a model, and maybe the helper that guesses ahead for it.
    """
    # It also tries out smaller loads first. Only the last ones are real.
    loads = log.split(_LOADS)[-models:]
    memory = {"gpu": 0, "ram": 0, "gpu_layers": 0, "layers": 0}
    for load in loads:
        working: Dict[Tuple[str, str], str] = {}
        found = []
        for source, device, kind, size in _BUFFER.findall(load):
            if kind == "compute":  # Told again when it changes
                working[source, device] = size
            else:
                found.append((device, size))
        found += [(device, size) for (_, device), size in working.items()]
        for device, size in found:
            place = "ram" if device.startswith("CPU") or device.endswith("_Host") else "gpu"
            memory[place] += int(float(size) * _MIB)
    # Builds without graphics support also claim to have moved every layer.
    if memory["gpu"] and (layers := _LAYERS.search(loads[0])):
        memory["gpu_layers"], memory["layers"] = int(layers.group(1)), int(layers.group(2))
    return memory


def _load_error(log: str) -> str:
    """Turn the server's log into a sentence about why a model didn't load."""
    lowered = log.lower()
    if "unknown model architecture" in lowered:
        return "This model is too new for the installed engine. Update the engine in Settings."
    if "cache type q8_0" in lowered or "quantization requires flash_attn" in lowered:
        return (
            "This model can't use half the memory for the conversation. Turn that off under "
            "Advanced in the model's settings."
        )
    if any(text in lowered for text in ("out of memory", "failed to allocate", "bad_alloc")):
        return "There isn't enough memory for this model. Try a smaller version or context."
    if "invalid magic" in lowered or "failed to read" in lowered:
        return "The model file is damaged. Delete it and download it again."
    return f"The model couldn't be loaded. Details are in {get_logs_dir() / 'llama-server.log'}."


class Engine:
    """Owns the one running llama.cpp server and the model loaded in it."""

    def __init__(self) -> None:
        self.status = "idle"  # idle, installing, loading, ready or error
        self.model: Optional[str] = None
        self.context: Optional[int] = None
        self.gpu_layers: Optional[int] = None  # None when llama.cpp decides
        self.small_cache = False
        self.expert_cache = False
        self._wanted_context: Optional[int] = None  # What an engine outside was asked for
        self.gpu_free: Optional[int] = None  # GB, or None for the usual room
        self.guess_ahead = False  # Whether it was asked for
        self.guesses = False  # Whether the loaded model really does it
        self.last_model: Optional[str] = None  # Still known after it was unloaded
        self.error: Optional[str] = None
        self.memory: Optional[Dict[str, int]] = None
        self.unused_gpu = False  # Whether the model runs beside a card it should be on
        self.sees_pictures = False
        # False when the file doesn't say how to format a chat, so that a common way is used
        self.chat_format: Optional[bool] = None
        self._helper: Optional[Path] = None  # The file that guesses ahead
        self._projector: Optional[Path] = None  # What the model was loaded with, or tried to be
        self.received = 0
        self.total = 0
        self._process: Optional["subprocess.Popen[bytes]"] = None
        # Set while the model runs in an engine that the person started themselves
        self._outside: Optional[outside.Place] = None
        self._told = outside.Told()  # What that engine said about the model
        self._port = 0
        self._key = ""
        self._lock = asyncio.Lock()
        self._slot = asyncio.Lock()
        self._client: Optional[httpx.AsyncClient] = None
        self._replies = 0  # How many are being written
        self._last_used = 0.0

    def state(self) -> Dict[str, Any]:
        if self.status == "ready" and not self._running():
            self._fail("The engine stopped unexpectedly. Load the model again.")
        installed = runtime.installed()
        return {
            "status": self.status,
            "model": self.model,
            "context": self.context,
            "gpu_layers": self.gpu_layers,
            "memory": self.memory,
            "error": self.error,
            "received": self.received,
            "total": self.total,
            "installed": bool(installed),
            "version": installed["version"] if installed else None,
            "backend": installed["backend"] if installed else None,
            "unused_gpu": self.unused_gpu,
            "guesses": self.status == "ready" and self.guesses,
            "sees_pictures": self.status == "ready" and self.sees_pictures,
            "chat_format": self.chat_format if self.status == "ready" else None,
            "wanted": installed.get("wanted", "auto") if installed else "auto",
            "problem": installed.get("problem") if installed else None,
            # The name of the engine outside the app that the model runs in, if it does
            "outside": self._outside.name if self._outside else None,
        }

    @contextmanager
    def _in_use(self) -> Iterator[None]:
        self._replies += 1
        try:
            yield
        finally:
            self._replies -= 1
            self._last_used = time.monotonic()

    def is_replying(self) -> bool:
        return self._replies > 0

    def idle_seconds(self) -> float:
        """How long the loaded model has had nothing to do. 0 when there is none."""
        if self.status != "ready" or self.is_replying():
            return 0
        if self._outside and not self._outside.known.frees:
            return 0  # Its memory isn't the app's to free
        return time.monotonic() - self._last_used

    def has_loaded(
        self, model_id: str, context: int, gpu_layers: Optional[int], small_cache: bool = False,
        expert_cache: bool = False, gpu_free: Optional[int] = None, guess_ahead: bool = False,
    ) -> bool:
        """Whether this model is ready with these settings, so loading it changes nothing."""
        wanted = (
            model_id, context, gpu_layers, small_cache, expert_cache, gpu_free, guess_ahead
        )
        current = (
            self.model, self.context, self.gpu_layers, self.small_cache, self.expert_cache,
            self.gpu_free, self.guess_ahead,
        )
        return self.status == "ready" and self._running() and current == wanted

    def ram_in_use(self) -> int:
        """System memory the loaded model holds, which unloading it frees."""
        try:
            return psutil.Process(self._process.pid).memory_info().rss if self._process else 0
        except psutil.Error:
            return 0

    def _running(self) -> bool:
        if self._outside:
            return True  # Only a reply shows whether it still is
        return self._process is not None and self._process.poll() is None

    def _fail(self, message: str) -> None:
        self.status, self.error, self.model, self.context = "error", message, None, None
        self.memory = self.gpu_layers = None
        self.unused_gpu = False

    def _on_progress(self, received: int, total: int) -> None:
        self.received, self.total = received, total

    def _http(self) -> httpx.AsyncClient:
        if self._client is None and self._outside:
            self._client = outside.client(self._outside)
        if self._client is None:
            self._client = httpx.AsyncClient(
                trust_env=False,
                timeout=httpx.Timeout(None, connect=10),
                base_url=f"http://127.0.0.1:{self._port}",
                headers={"Authorization": f"Bearer {self._key}"},
            )
        return self._client

    async def _wait_until_idle(self, timeout: float = 2.0) -> None:
        """Let a just-stopped reply finish closing, or refuse to interrupt an active one."""
        deadline = asyncio.get_running_loop().time() + timeout
        while self.is_replying():
            if asyncio.get_running_loop().time() >= deadline:
                raise EngineError("Stop the current reply before changing the loaded model.")
            await asyncio.sleep(0.05)

    async def install(
        self, hardware: HardwareInfo, wanted: Optional[runtime.Wanted] = None
    ) -> None:
        """Install or update llama.cpp, for what the person wants models to run on."""
        async with self._lock:
            await self._wait_until_idle()
            await self._stop()
            await self._install(hardware, wanted)
            self.status = "idle"

    def gpu_unusable(self) -> bool:
        """Whether the installed engine turned out not to work with the graphics card."""
        installed = runtime.installed()
        return installed is not None and installed.get("devices") == []

    async def prepare(self, hardware: HardwareInfo) -> None:
        """
        Make sure there is an engine, and that it can use the graphics card if there is
        one. Models then run where the app says they do.
        """
        async with self._lock:
            await self._prepare(hardware)

    async def _prepare(self, hardware: HardwareInfo) -> None:
        installed = runtime.installed()
        if installed is None:
            await self._stop()
            await self._install(hardware)
            self.status = "idle"
        elif hardware.gpus and "devices" not in installed:
            await self._stop()
            self.status = "loading"
            if not await asyncio.to_thread(runtime.check, hardware):
                logger.warning("The {} engine can't use the graphics card", installed["backend"])
                try:
                    # Again from the start, because the download itself may be at fault.
                    await self._install(hardware)
                except EngineError as error:
                    # The old one still works, on the processor.
                    logger.warning("Kept the old engine: {}", error)
            self.status, self.error = "idle", None

    async def _install(
        self, hardware: HardwareInfo, wanted: Optional[runtime.Wanted] = None
    ) -> None:
        self.status, self.error, self.received, self.total = "installing", None, 0, 0
        try:
            await runtime.install(hardware, self._on_progress, wanted)
        except EngineError as error:
            self._fail(str(error))
            raise
        except OSError as error:
            self._fail(f"Couldn't install the engine: {error}")
            raise EngineError(self.error or "") from error

    async def load(
        self,
        model_id: str,
        path: Path,
        hardware: HardwareInfo,
        context: int,
        gpu_layers: Optional[int] = None,
        small_cache: bool = False,
        pictures: bool = True,
        expert_cache: bool = False,
        gpu_free: Optional[int] = None,
        guess_ahead: bool = False,
    ) -> None:
        """Load a model, installing llama.cpp first if this is the first time."""
        async with self._lock:
            parts = PurePosixPath(library.split_id(model_id)[1]).parts
            root = (
                path.parents[len(parts) - 1]
                if parts and len(path.parents) >= len(parts) else None
            )
            projector = library.projector_of(path, root) if pictures else None
            helper = await asyncio.to_thread(library.guess_helper, path, root)
            helper = helper if guess_ahead else None
            # These files may have been added since the model was loaded.
            same = projector == self._projector and helper == self._helper
            if same and self.has_loaded(
                model_id, context, gpu_layers, small_cache, expert_cache, gpu_free, guess_ahead
            ):
                return
            await self._wait_until_idle()
            await self._stop()
            await self._prepare(hardware)
            self.status, self.error = "loading", None
            self.model, self.context, self.gpu_layers = model_id, context, gpu_layers
            self.small_cache, self.expert_cache = small_cache, expert_cache
            self.gpu_free, self.guess_ahead = gpu_free, guess_ahead
            try:
                self._projector, self._helper = projector, helper
                self.guesses = guess_ahead and await self._can_guess(path, helper)
                while True:
                    try:
                        await self._start(path, context, gpu_layers, small_cache, projector)
                        break
                    except EngineError:
                        # The model works without these. The first may need a newer engine
                        # or more memory, and either may belong to another model.
                        if self.guesses:
                            logger.warning("Trying again without guessing ahead")
                            self.guesses = False
                        elif projector:
                            logger.warning("Trying again without {}", projector.name)
                            projector = None
                        else:
                            raise
                        await self._stop_process()
                await self._learn(projector is not None)
                facts = await asyncio.to_thread(gguf.facts_of_file, path)
                self.chat_format = facts.has_chat_format
            except EngineError as error:
                await self._stop()
                self._fail(str(error))
                raise
            except BaseException:
                await self._stop()
                raise
            self.status, self.last_model = "ready", model_id
            self._last_used = time.monotonic()
            on_gpu = self.memory is not None and self.memory["gpu"] > 0
            by_choice = gpu_layers == 0 or runtime.wanted() == "CPU"
            self.unused_gpu = bool(hardware.gpus) and not by_choice and not on_gpu
            logger.info("Loaded {}", model_id)

    async def use_outside(self, model_id: str, place: outside.Place, context: int) -> None:
        """
        Send chats to a model in an engine that the person runs themselves. The app's own
        model is unloaded first, because both rarely fit on one graphics card. `context` is
        the conversation length that the person wants. An engine that takes it gets it with
        each reply, and for the others it is what long chats are measured against, unless
        the engine tells its own.
        """
        async with self._lock:
            same = (self.model, self._outside, self._wanted_context) == (model_id, place, context)
            if self.status == "ready" and same:
                return
            await self._wait_until_idle()
            await self._stop()
            name = model_id.removeprefix(outside.PREFIX)
            try:
                if name not in await outside.models(place):
                    raise EngineError(
                        f"{place.name} has no model called {name}. Add it there first."
                    )
            except EngineError as error:
                self._fail(str(error))
                raise
            self._outside, self._wanted_context = place, context
            self._told = told = await outside.learn(self._http(), place, name)
            self.sees_pictures = told.pictures
            if "context" in place.known.takes:
                context = min(context, told.context or context)  # Never past the model's own
            else:
                context = told.context or context
            self.status, self.model, self.context = "ready", model_id, context
            self._last_used = time.monotonic()
            logger.info("Using {} in {}", name, place.name)

    async def _measure_outside(self) -> None:
        """Read what the other engine's model takes, once a reply has made it load it."""
        place, model = self._outside, self.model
        if not place or not model:
            return
        found = await outside.memory(self._http(), place, model.removeprefix(outside.PREFIX))
        if found and self._outside == place and self.model == model:
            real = found.pop("context")
            self.memory = found
            self.context = real or self.context

    async def unload(self) -> None:
        async with self._lock:
            await self._wait_until_idle()
            await self._stop()

    async def _can_guess(self, path: Path, helper: Optional[Path]) -> bool:
        """Whether there is something to guess ahead with, and the engine knows how."""
        if helper is None:
            shape = await asyncio.to_thread(gguf.shape_of_file, path)
            if shape is None or not shape.guess_layers:
                return False
        return await asyncio.to_thread(runtime.has_option, "--spec-type")

    async def _start(
        self, path: Path, context: int, gpu_layers: Optional[int], small_cache: bool,
        projector: Optional[Path],
    ) -> None:
        installed = runtime.installed()
        if installed is None:
            raise EngineError("The engine isn't installed.")
        self._port = _free_port()
        # The number of GPU layers is left out unless the person chose it. llama.cpp then
        # measures free graphics memory and puts as many layers there as fit. It leaves 1 GiB
        # free, or what the person chose, so the driver never spills into slow shared memory.
        # It doesn't check system memory, which is why the load route does.
        command = [
            installed["server"], "--model", str(path), "--host", "127.0.0.1",
            "--port", str(self._port), "--ctx-size", str(context), "--parallel", "1",
            "--jinja", "--offline", "--no-webui",
            # Answers name the model. Without this they would hold the folder's full path.
            "--alias", path.stem,
            # Old conversations kept for quick switching. The default is 8 GB of memory.
            "--cache-ram", "1024",
            # Detailed enough to say how much memory the model took.
            "--verbosity", "4",
        ]
        if projector:
            command += ["--mmproj", str(projector)]
        if small_cache:
            command += ["--cache-type-k", "q8_0", "--cache-type-v", "q8_0"]
        if self.expert_cache and await asyncio.to_thread(runtime.has_option, "--moe-cache-fit"):
            # Keeps the experts that are asked for most on the card, in what it has left.
            command += ["--moe-cache-fit"]
        if self.guesses:
            command += ["--spec-type", "draft-mtp"]
            if self._helper:
                command += ["--model-draft", str(self._helper)]
        if (
            self.gpu_free is not None and gpu_layers is None
            and await asyncio.to_thread(runtime.has_option, "--fit-target")
        ):
            command += ["--fit-target", str(self.gpu_free * 1024)]
        if gpu_layers is not None:
            # llama.cpp counts the output as one more layer.
            shape = gguf.shape_of_file(path)
            everything = shape is not None and gpu_layers >= shape.layers
            command += ["--gpu-layers", "all" if everything else str(gpu_layers)]
        # Keeps websites, which can reach local ports too, from using the model.
        self._key = secrets.token_urlsafe(32)
        if self._client is not None:
            await self._client.aclose()
        self._client = httpx.AsyncClient(
            trust_env=False,
            timeout=httpx.Timeout(None, connect=10),
            base_url=f"http://127.0.0.1:{self._port}",
            headers={"Authorization": f"Bearer {self._key}"},
        )
        log_path = get_logs_dir() / "llama-server.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with log_path.open("wb") as log, runtime.outside_the_app() as environment:
                # Not asyncio's version: on Windows that needs a specific event loop.
                self._process = subprocess.Popen(  # noqa: ASYNC220
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    cwd=Path(installed["server"]).parent,
                    env={**environment, "LLAMA_API_KEY": self._key},
                    # Without this, a console window opens next to the app on Windows.
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
        except OSError as error:
            raise EngineError(f"Couldn't start the engine: {error}") from error
        (get_engine_dir() / "server.pid").write_text(str(self._process.pid))

        deadline = asyncio.get_running_loop().time() + LOAD_TIMEOUT
        client = self._http()
        while asyncio.get_running_loop().time() < deadline:
            if not self._running():
                log_text = log_path.read_text(encoding="utf-8", errors="replace")
                raise EngineError(_load_error(log_text[-20000:]))
            try:
                response = await client.get("/health", timeout=5)
                if response.status_code == 200:
                    log_text = log_path.read_text(encoding="utf-8", errors="replace")
                    self.memory = measured_memory(
                        log_text, 2 if self.guesses and self._helper else 1
                    )
                    return
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.25)
        raise EngineError("The model took too long to load.")

    async def _learn(self, has_projector: bool) -> None:
        """Ask the server what it made of the model, which the files only suggest."""
        self.sees_pictures = has_projector
        try:
            response = await self._http().get("/props", timeout=30)
            response.raise_for_status()
            told = response.json()
            sees = (told.get("modalities") or {}).get("vision")
            if isinstance(sees, bool):
                self.sees_pictures = sees
            # It never lets a chat grow past what the model was trained for.
            real = (told.get("default_generation_settings") or {}).get("n_ctx")
            if isinstance(real, int) and self.context and 0 < real < self.context:
                self.context = real
        except (httpx.HTTPError, ValueError, AttributeError) as error:
            logger.warning("The engine didn't describe the model: {}", error)

    async def _stop_process(self) -> None:
        self._outside, self._told = None, outside.Told()
        client, self._client = self._client, None
        if client is not None:
            await client.aclose()
        process, self._process = self._process, None
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                await asyncio.to_thread(process.wait, 10)
            except subprocess.TimeoutExpired:
                process.kill()
                await asyncio.to_thread(process.wait)
        (get_engine_dir() / "server.pid").unlink(missing_ok=True)

    async def _stop(self) -> None:
        if self._outside and self.model:
            # So that the card has room for what comes next, such as the app's own model.
            name = self.model.removeprefix(outside.PREFIX)
            await outside.free(self._http(), self._outside, name)
        # Before the process ends, or `state` takes its end for a crash.
        self.sees_pictures, self.chat_format, self.guesses = False, None, False
        self.status, self.model, self.context, self.error = "idle", None, None, None
        self.memory = self.gpu_layers = None
        self.unused_gpu = False
        await self._stop_process()

    async def count_tokens(self, messages: List[Dict[str, str]]) -> int:
        """How much of the context these messages take, with the model's own formatting."""
        if self._outside and not self._told.counts:
            # Such an engine can't be asked. This is on the safe side for most languages.
            return sum(len(str(message["content"])) for message in messages) // 3
        try:
            client = self._http()
            formatted = await client.post(
                "/apply-template", json={"messages": in_turns(messages)}, timeout=60
            )
            formatted.raise_for_status()
            found = await client.post(
                "/tokenize",
                json={"content": formatted.json()["prompt"], "parse_special": True},
                timeout=60,
            )
            found.raise_for_status()
            return len(found.json()["tokens"])
        except (httpx.HTTPError, KeyError, ValueError) as error:
            logger.warning("Couldn't count tokens: {}", error)
            return sum(len(message["content"]) for message in messages) // 3

    async def forward(self, body: bytes) -> Tuple[int, Optional[str], AsyncGenerator[bytes, None]]:
        """
        Pass another program's chat request to llama.cpp as it is, and return the answer's
        status, content type and content. Closing the content stops the model.
        """
        if self.status != "ready" or not self._running():
            raise EngineError("No model is loaded. Choose one in Congenial Doodle first.")
        if self._outside:
            raise EngineError(
                f"The model in use runs in {self._outside.name}, not in Congenial Doodle. Ask "
                f"{self._outside.name} itself, or name one of Congenial Doodle's own models."
            )
        await self._slot.acquire()
        self._replies += 1
        try:
            client = self._http()
            request = client.build_request(
                "POST", "/v1/chat/completions", content=body,
                headers={
                    "Content-Type": "application/json",
                    "Accept-Encoding": "identity",
                },
            )
            # Without streaming, this waits for the whole answer.
            response = await client.send(request, stream=True)
        except BaseException as error:
            self._replies -= 1
            self._last_used = time.monotonic()
            self._slot.release()
            if isinstance(error, httpx.HTTPError):
                raise EngineError("The engine stopped. Load the model again.") from error
            raise

        async def content() -> AsyncGenerator[bytes, None]:
            try:
                async for piece in response.aiter_raw():
                    yield piece
            finally:
                try:
                    await response.aclose()
                finally:
                    self._replies -= 1
                    self._last_used = time.monotonic()
                    self._slot.release()

        return response.status_code, response.headers.get("content-type"), content()

    async def chat(
        self, messages: List[Dict[str, Any]], sampling: Dict[str, Any]
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """
        Stream a reply as {thinking}, {text} and {stats} pieces. With `tools` in the
        sampling, {calls} at the end has those that the model wants to use.
        """
        if self.status != "ready" or not self._running():
            raise EngineError("No model is loaded.")
        body = {
            **sampling,
            "messages": in_turns(messages),
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        elsewhere = self._outside
        if elsewhere and elsewhere.known.native:
            try:
                async with self._slot:
                    with self._in_use():
                        pieces = outside.chat_with_ollama(
                            self._http(), self.model or "", body["messages"], sampling,
                            self._told, self.context,
                        )
                        async for piece in pieces:
                            yield piece
                        await self._measure_outside()
            except (httpx.HTTPError, ValueError) as error:
                raise EngineError(
                    f"{elsewhere.name} stopped answering. Check that it is still running."
                ) from error
            return
        if elsewhere:
            body = outside.request(elsewhere, self.model or "", body, self._told)
        first_word = 0.0  # When the reply began, for an engine that doesn't tell its speed
        calls: Dict[int, Dict[str, str]] = {}  # They arrive in small parts
        try:
            async with self._slot:
                with self._in_use():
                    client = self._http()
                    async with client.stream("POST", "/v1/chat/completions", json=body) as response:
                        if response.status_code != 200:
                            self._raise_chat_error(await response.aread())
                        async for line in response.aiter_lines():
                            if not line.startswith("data: ") or line == "data: [DONE]":
                                continue
                            chunk = json.loads(line[6:])
                            if "error" in chunk:
                                self._raise_chat_error(line[6:].encode())
                            for choice in chunk.get("choices") or []:
                                delta = choice.get("delta") or {}
                                if choice.get("finish_reason") == "length":
                                    yield {"stats": {"cut": True}}
                                # Some engines call it reasoning.
                                thought = delta.get("reasoning_content") or delta.get("reasoning")
                                if (thought or delta.get("content")) and not first_word:
                                    first_word = time.monotonic()
                                if thought and isinstance(thought, str):
                                    yield {"thinking": thought}
                                if delta.get("content"):
                                    yield {"text": delta["content"]}
                                for part in delta.get("tool_calls") or []:
                                    at = part.get("index") or 0
                                    call = calls.setdefault(
                                        at, {"id": f"call{at}", "name": "", "arguments": ""}
                                    )
                                    function = part.get("function") or {}
                                    call["id"] = part.get("id") or call["id"]
                                    call["name"] += function.get("name") or ""
                                    call["arguments"] += function.get("arguments") or ""
                            if chunk.get("usage") or chunk.get("timings"):
                                written = (chunk.get("usage") or {}).get("completion_tokens")
                                took = time.monotonic() - first_word
                                yield {
                                    "stats": {
                                        "tokens": (chunk.get("usage") or {}).get(
                                            "completion_tokens"
                                        ),
                                        "context_used": (chunk.get("usage") or {}).get(
                                            "total_tokens"
                                        ),
                                        "tokens_per_second": (chunk.get("timings") or {}).get(
                                            "predicted_per_second"
                                        ) or (
                                            round(written / took, 1)
                                            if elsewhere and written and first_word and took > 0
                                            else None
                                        ),
                                    }
                                }
            if calls:
                yield {"calls": [calls[at] for at in sorted(calls)]}
        except httpx.HTTPError as error:
            if elsewhere:
                raise EngineError(
                    f"{elsewhere.name} stopped answering. Check that it is still running."
                ) from error
            raise EngineError("The engine stopped while replying. Load the model again.") from error

    @staticmethod
    def _raise_chat_error(body: bytes) -> None:
        try:
            error = json.loads(body).get("error") or {}
        except ValueError:
            error = {}
        if error.get("type") == "exceed_context_size_error":
            raise ContextFullError(
                "This message is longer than the model can look back on. Send less text at once, "
                "or choose a longer conversation length in the model's settings."
            )
        logger.error("llama-server error: {}", body[:2000])
        message = str(error.get("message") or "")
        if "Jinja" in message or "template" in message:
            # The details are a page of the model's own chat format, which helps nobody.
            raise EngineError(
                "This model's chat format can't take this conversation. Start a new chat, or "
                "use another model for this one."
            )
        raise EngineError(message or "The model couldn't reply.")


def stop_leftover_server() -> None:
    """Stop a server that a crash left running, since it still holds graphics memory."""
    pid_file = get_engine_dir() / "server.pid"
    try:
        process = psutil.Process(int(pid_file.read_text()))
        if process.name().lower().startswith("llama-server"):
            logger.warning("Stopping a llama.cpp server left over from last time")
            process.kill()
    except (OSError, ValueError, psutil.Error):
        pass
    pid_file.unlink(missing_ok=True)
