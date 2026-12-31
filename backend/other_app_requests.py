"""
What another app may ask of a model. The engine knows many more fields than the OpenAI form
has, some of which had security holes, read files or fetch web addresses. So only fields that
are known to be harmless are passed on.
"""
import json
from typing import Any, Dict, List

from loguru import logger

MAX_BYTES = 50 * 1024 * 1024  # Enough for several photos
ALLOWED = {
    "messages", "stream", "stream_options", "temperature", "top_p", "top_k", "min_p",
    "max_tokens", "max_completion_tokens", "stop", "seed", "presence_penalty",
    "frequency_penalty", "repeat_penalty", "repeat_last_n", "logit_bias", "logprobs",
    "top_logprobs", "response_format", "tools", "tool_choice", "parallel_tool_calls", "n",
    "reasoning_effort", "chat_template_kwargs",
}
IGNORED = {"model", "user", "store", "metadata"}  # Common, and without a meaning here
LENGTHS = ("max_tokens", "max_completion_tokens")


class BadRequest(Exception):
    """The request can't be answered. The text is for the person using the other app."""


def read(body: bytes) -> Dict[str, Any]:
    """The request, without the fields that aren't passed on. `model` stays for choosing."""
    try:
        request = json.loads(body)
    except (ValueError, RecursionError) as error:
        raise BadRequest("The request isn't valid JSON.") from error
    if not isinstance(request, dict):
        raise BadRequest("The request isn't valid JSON.")
    messages = request.get("messages")
    if not isinstance(messages, list) or not messages:
        raise BadRequest("The request has no messages.")
    for message in messages:
        if not isinstance(message, dict):
            raise BadRequest("Every message must be an object with a role and content.")
        if isinstance(message.get("content"), list):
            _check_parts(message["content"])
    dropped = sorted(request.keys() - ALLOWED - IGNORED)
    if dropped:
        logger.info("Left out of another app's request: {}", ", ".join(dropped)[:300])
    kept = {key: value for key, value in request.items() if key in ALLOWED or key == "model"}
    options = kept.get("chat_template_kwargs")
    if options is not None:
        if not isinstance(options, dict):
            raise BadRequest("chat_template_kwargs must be an object.")
        kept["chat_template_kwargs"] = {
            key: value for key, value in options.items()
            if isinstance(value, (str, int, float, bool))
        }
    return kept


def _check_parts(parts: List[Any]) -> None:
    for part in parts:
        kind = part.get("type") if isinstance(part, dict) else None
        if kind == "text":
            continue
        if kind == "image_url":
            address = part.get("image_url")
            if isinstance(address, dict):
                address = address.get("url")
            if not isinstance(address, str) or not address.startswith("data:image/"):
                raise BadRequest(
                    "Send pictures as data (data:image/...). Congenial Doodle doesn't open "
                    "web addresses or files for other apps."
                )
        elif kind == "input_audio":
            sound = part.get("input_audio")
            data = sound.get("data") if isinstance(sound, dict) else None
            if not isinstance(data, str) or "://" in data[:20]:
                raise BadRequest("Send sound as base64 data.")
        else:
            raise BadRequest("A message has a part that isn't text, a picture or sound.")


def for_engine(request: Dict[str, Any], context: Any) -> bytes:
    """The request as the engine gets it, with a length that fits the loaded model."""
    request = {key: value for key, value in request.items() if key != "model"}
    for key in LENGTHS:
        length = request.get(key)
        if length is None:
            continue
        if not isinstance(length, int) or isinstance(length, bool) or length < 1:
            del request[key]  # Such as -1, which means no limit
        elif isinstance(context, int):
            request[key] = min(length, context)
    return json.dumps(request).encode()
