"""
Engines that the person runs themselves on this PC, such as Ollama, Strata or Basalt.

The app doesn't start or install them. It asks them for their models and sends chats to
them. Only an address on this PC is accepted, so that no chat leaves it.

Such an engine manages its models itself. `KINDS` says how much of the app's help each one
still allows, and the interface shows the person exactly that, so keep the two alike.
"""
import ipaddress
import json
from dataclasses import dataclass, field
from typing import Any, AsyncGenerator, Dict, FrozenSet, List, Optional
from urllib.parse import quote, urlsplit

import httpx
from loguru import logger

from engine.runtime import EngineError

PREFIX = "outside:/"  # In front of the id of every model that such an engine has

# What a person can set for a model or a chat and every engine obeys.
COMMON = frozenset({"temperature", "top_p", "max_tokens", "seed", "stop"})
# The rest of it. What loads a model (layers on the card, the cache) is never theirs to take.
SETTINGS = ("context", "temperature", "thinking", "max_tokens", "top_p", "top_k", "min_p",
            "repeat_penalty", "seed", "stop")
_CHECK_SECONDS = 4


@dataclass(frozen=True)
class Kind:
    """One engine that the app knows, and what it lets the app do."""

    name: str
    address: str  # Where it listens unless the person changed that
    takes: FrozenSet[str] = COMMON  # The settings it obeys with each reply
    native: bool = False  # Ollama's own way of chatting, which takes more settings
    frees: bool = False  # Whether the app can make it give the graphics card back
    measures: bool = False  # Whether it tells how much memory the model takes
    # What its own name is for a setting that it calls differently
    renames: Dict[str, str] = field(default_factory=dict)

    def describe(self) -> Dict[str, Any]:
        return {
            "name": self.name, "address": self.address, "frees": self.frees,
            "measures": self.measures,
            "takes": [name for name in SETTINGS if name in self.takes],
            "ignores": [name for name in SETTINGS if name not in self.takes],
        }


_ALL = frozenset(SETTINGS)
_BASALT = COMMON | {"thinking", "top_k", "min_p", "repeat_penalty"}
KINDS: Dict[str, Kind] = {
    "ollama": Kind(
        "Ollama", "http://127.0.0.1:11434", takes=_ALL, native=True, frees=True, measures=True
    ),
    "lm_studio": Kind(
        "LM Studio", "http://127.0.0.1:1234", takes=COMMON | {"top_k", "repeat_penalty"}
    ),
    "strata": Kind("Strata", "http://127.0.0.1:8080"),
    "basalt": Kind(
        "Basalt", "http://127.0.0.1:8080", takes=_BASALT,
        renames={"repeat_penalty": "repetition_penalty"},
    ),
    "basalt_ada": Kind(
        "Basalt-Ada", "http://127.0.0.1:8080", takes=_BASALT,
        renames={"repeat_penalty": "repetition_penalty"},
    ),
    "other": Kind("the other engine", "http://127.0.0.1:8080"),
}


@dataclass(frozen=True)
class Place:
    """An engine outside the app: which one, where it listens, and its key if it wants one."""

    kind: str
    address: str
    key: str = ""

    @property
    def known(self) -> Kind:
        return KINDS[self.kind]

    @property
    def name(self) -> str:
        return self.known.name


@dataclass
class Told:
    """What an engine said about one model. Whatever it didn't say stays as it is here."""

    context: Optional[int] = None  # The longest conversation the model takes there
    pictures: bool = False
    thinks: bool = True  # Whether asking it to think or not is safe
    counts: bool = False  # Whether it counts tokens the way llama.cpp's server does


def local_address(value: str) -> str:
    """
    The address in the one form that the app uses, such as http://127.0.0.1:11434.
    Raises ValueError for anything that isn't on this PC.
    """
    text = value.strip()
    wrong = "That isn't an address. It looks like http://127.0.0.1:11434."
    try:
        parts = urlsplit(text if "://" in text else f"http://{text}")
        port = parts.port
    except ValueError:
        raise ValueError(wrong) from None
    host = (parts.hostname or "").lower()
    if parts.scheme != "http" or parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError(wrong)
    if parts.path.rstrip("/") not in ("", "/v1"):
        raise ValueError("Leave out what follows the port. It looks like http://127.0.0.1:11434.")
    if host == "localhost":
        host = "127.0.0.1"  # A name can be made to point elsewhere, and a number can't
    try:
        on_this_pc = ipaddress.ip_address(host).is_loopback
    except ValueError:
        on_this_pc = False
    if not on_this_pc:
        raise ValueError(
            "Only an engine on this PC can be used, at 127.0.0.1 or localhost. "
            "Chats never go to another computer."
        )
    if not port:
        raise ValueError("Add the port that the engine listens on, such as :11434.")
    return f"http://{f'[{host}]' if ':' in host else host}:{port}"


def client(place: Place) -> httpx.AsyncClient:
    """Talks to the engine directly: no proxy, and no following it to another address."""
    return httpx.AsyncClient(
        trust_env=False,
        follow_redirects=False,
        timeout=httpx.Timeout(None, connect=5),
        base_url=place.address,
        headers={"Authorization": f"Bearer {place.key}"} if place.key else {},
    )


async def models(place: Place) -> List[str]:
    """The names of the models that the engine offers. EngineError says why it has none."""
    try:
        async with client(place) as http:
            response = await http.get("/v1/models", timeout=_CHECK_SECONDS)
    except httpx.HTTPError:
        raise EngineError(
            f"Nothing answers at {place.address}. Start {place.name} first, or check the address."
        ) from None
    if response.status_code in (401, 403):
        raise EngineError(f"{place.name} asks for a key. Enter the one it shows you.")
    try:
        response.raise_for_status()
        listed = response.json()["data"]
        return sorted({str(model["id"]) for model in listed if model.get("id")})
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        raise EngineError(
            f"What answers at {place.address} doesn't list models the way {place.name} does. "
            "Check the address."
        ) from None


async def _ask(http: httpx.AsyncClient, method: str, path: str, **more: Any) -> Dict[str, Any]:
    """An answer of the engine, or nothing when it has none. These questions are optional."""
    try:
        response = await http.request(method, path, timeout=_CHECK_SECONDS, **more)
        answer = response.json() if response.status_code == 200 else {}
        return answer if isinstance(answer, dict) else {}
    except (httpx.HTTPError, ValueError):
        return {}


async def learn(http: httpx.AsyncClient, place: Place, name: str) -> Told:
    """Ask the engine what it knows about a model: its context, and whether it sees pictures."""
    told = Told()
    if place.known.native:
        shown = await _ask(http, "POST", "/api/show", json={"model": name})
        can = shown.get("capabilities") or []
        told.pictures, told.thinks = "vision" in can, "thinking" in can
        lengths = [
            value for key, value in (shown.get("model_info") or {}).items()
            if key.endswith(".context_length") and isinstance(value, int)
        ]
        told.context = lengths[0] if lengths else None
        return told
    # llama.cpp's server answers this, and so do engines that copy its routes, such as Basalt.
    props = await _ask(http, "GET", "/props")
    length = (props.get("default_generation_settings") or {}).get("n_ctx")
    if isinstance(length, int) and length > 0:
        told.context, told.counts = length, True
        told.pictures = (props.get("modalities") or {}).get("vision") is True
    elif place.kind == "lm_studio":
        about = await _ask(http, "GET", f"/api/v0/models/{quote(name, safe='')}")
        length = about.get("loaded_context_length") or about.get("max_context_length")
        told.context = length if isinstance(length, int) and length > 0 else None
        told.pictures = about.get("type") == "vlm"
    return told


async def memory(http: httpx.AsyncClient, place: Place, name: str) -> Optional[Dict[str, int]]:
    """What the model takes right now, by where it is, with `context` as it really got."""
    if not place.known.measures:
        return None
    for model in (await _ask(http, "GET", "/api/ps")).get("models") or []:
        if model.get("name") == name or model.get("model") == name:
            total, on_card = int(model.get("size") or 0), int(model.get("size_vram") or 0)
            return {
                "gpu": on_card, "ram": max(total - on_card, 0), "gpu_layers": 0, "layers": 0,
                "context": int(model.get("context_length") or 0),
            }
    return None


async def free(http: httpx.AsyncClient, place: Place, name: str) -> None:
    """Ask the engine to unload the model, so that its memory is there for something else."""
    if place.known.frees:
        await _ask(http, "POST", "/api/generate", json={"model": name, "keep_alive": 0})
        logger.info("Asked {} to unload {}", place.name, name)


def _thinking(sampling: Dict[str, Any]) -> Optional[str]:
    """What the person chose about thinking, read from what llama.cpp would be asked."""
    if sampling.get("reasoning_effort") == "none":
        return "off"
    budget = sampling.get("thinking_budget_tokens")
    return None if budget is None else ("brief" if budget <= 1000 else "long")


def request(place: Place, model_id: str, body: Dict[str, Any], told: Told) -> Dict[str, Any]:
    """A chat in the form that OpenAI made common, with only what this engine obeys."""
    kind = place.known
    asked: Dict[str, Any] = {"model": model_id.removeprefix(PREFIX)}
    for name, value in body.items():
        if name in ("messages", "stream", "stream_options", "tools", "tool_choice"):
            asked[name] = value
        elif name in kind.takes and name in SETTINGS:
            asked[kind.renames.get(name, name)] = value
    thinking = _thinking(body)
    if thinking and "thinking" in kind.takes and told.thinks:
        asked["reasoning_effort"] = {"off": "none", "brief": "low", "long": "high"}[thinking]
    return asked


def _for_ollama(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The messages as Ollama wants them: pictures beside the text, and tools by their name."""
    names: Dict[str, str] = {}
    result: List[Dict[str, Any]] = []
    for message in messages:
        content = message.get("content") or ""
        one: Dict[str, Any] = {"role": message["role"], "content": content}
        if isinstance(content, list):
            texts = [part.get("text", "") for part in content if part.get("type") == "text"]
            urls = [
                (part.get("image_url") or {}).get("url", "")
                for part in content if part.get("type") == "image_url"
            ]
            one["content"] = "\n\n".join(texts)
            pictures = [url.split(",", 1)[1] for url in urls if url.startswith("data:")]
            if pictures:
                one["images"] = pictures
        if message.get("reasoning_content"):
            one["thinking"] = message["reasoning_content"]
        if message.get("tool_calls"):
            one["tool_calls"] = []
            for call in message["tool_calls"]:
                function = call.get("function") or call
                try:
                    given = json.loads(function.get("arguments") or "{}")
                except ValueError:
                    given = {}
                names[call.get("id", "")] = function.get("name", "")
                one["tool_calls"].append({"function": {
                    "name": function.get("name", ""),
                    "arguments": given if isinstance(given, dict) else {},
                }})
        if message["role"] == "tool":
            one["tool_name"] = names.get(message.get("tool_call_id", ""), "")
        result.append(one)
    return result


_OLLAMA_OPTIONS = {
    "temperature": "temperature", "top_p": "top_p", "top_k": "top_k", "min_p": "min_p",
    "repeat_penalty": "repeat_penalty", "seed": "seed", "stop": "stop",
    "max_tokens": "num_predict",
}


async def chat_with_ollama(
    http: httpx.AsyncClient, model_id: str, messages: List[Dict[str, Any]],
    sampling: Dict[str, Any], told: Told, context: Optional[int],
) -> AsyncGenerator[Dict[str, Any], None]:
    """
    Stream a reply from Ollama in its own form, which takes the conversation length and
    every sampling setting. The pieces are those of `Engine.chat`.
    """
    options = {
        theirs: sampling[ours] for ours, theirs in _OLLAMA_OPTIONS.items() if ours in sampling
    }
    if context:
        options["num_ctx"] = context
    body: Dict[str, Any] = {
        "model": model_id.removeprefix(PREFIX), "messages": _for_ollama(messages),
        "stream": True, "options": options,
    }
    if sampling.get("tools"):
        body["tools"] = sampling["tools"]
    thinking = _thinking(sampling)
    if thinking and told.thinks:
        # It refuses the question for a model that can't think, so only for one that can.
        body["think"] = thinking != "off"
    calls: List[Dict[str, str]] = []
    async with http.stream("POST", "/api/chat", json=body) as response:
        if response.status_code != 200:
            raise EngineError(_ollama_error(await response.aread()))
        async for line in response.aiter_lines():
            if not line.strip():
                continue
            chunk = json.loads(line)
            if chunk.get("error"):
                raise EngineError(_ollama_error(line.encode()))
            message = chunk.get("message") or {}
            if message.get("thinking"):
                yield {"thinking": message["thinking"]}
            if message.get("content"):
                yield {"text": message["content"]}
            for call in message.get("tool_calls") or []:
                function = call.get("function") or {}
                calls.append({
                    "id": str(call.get("id") or f"call{len(calls)}"),
                    "name": str(function.get("name") or ""),
                    "arguments": json.dumps(function.get("arguments") or {}),
                })
            if chunk.get("done"):
                written, took = chunk.get("eval_count"), chunk.get("eval_duration")
                read = chunk.get("prompt_eval_count")
                if chunk.get("done_reason") == "length":
                    yield {"stats": {"cut": True}}
                yield {"stats": {
                    "tokens": written,
                    "context_used": (read or 0) + (written or 0) or None,
                    # It counts the time in billionths of a second.
                    "tokens_per_second": (
                        round(written / took * 1e9, 1) if written and took else None
                    ),
                }}
    if calls:
        yield {"calls": calls}


def _ollama_error(body: bytes) -> str:
    try:
        message = str(json.loads(body).get("error") or "")
    except (ValueError, AttributeError):
        message = ""
    logger.error("Ollama error: {}", body[:2000])
    return f"Ollama couldn't reply: {message}" if message else "Ollama couldn't reply."
