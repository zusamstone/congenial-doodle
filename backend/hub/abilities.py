"""
What a model was trained to do, read from what its repository says about it.

This is about the model. What the app does with it is up to the interface, which says so
where the two differ.
"""
import re
from typing import Any, Dict, List, Optional

# Only at the top of a repository, where `library.projector_of` finds it for every version
PROJECTOR = re.compile(r"^[^/]*mmproj[^/]*\.gguf$", re.IGNORECASE)
# The start of a projector says what it is for. This is always enough.
PROJECTOR_HEADER_BYTES = 64 * 1024

# Settings that only the templates of models that think have
_THINKING_SETTING = re.compile(
    r"\b(enable_thinking|reasoning_effort|reasoning_strategy|reasoning_strength|thinking_budget)\b"
)
# The start of a thought. One that is closed again at once tells a model not to think.
_THOUGHT = re.compile(r"<(?!/)[^<>\s]*think[^<>\s]*>(?!(\s|\\n)*</)", re.IGNORECASE)
# Older models that think say so only in their name.
_THINKER = re.compile(
    r"(?<!non)(?<!no)(?<!non[-_])(?<!no[-_])"
    r"(?<![a-z])(r1|qwq|magistral|reasoner|reasoning|thinker|thinking)(?![a-z])",
    re.IGNORECASE,
)
_TOOLS = re.compile(r"\btools\b|tool_call")
# Their projector is for sound. A few see as well, which only the projector says.
_HEARS = {"audio-text-to-text", "audio-to-audio"}


def thinks(template: str) -> bool:
    """
    Whether a chat template is for a model that thinks before it answers. Many others
    mention thinking too, to clean up old messages or to describe tools.
    """
    if _THINKING_SETTING.search(template):
        return True
    # What the model's answer starts with
    _, found, start = template.rpartition("add_generation_prompt")
    return bool(found and _THOUGHT.search(start))


def named_thinker(name: str) -> bool:
    """Whether a model's name says that it thinks before it answers."""
    return _THINKER.search(name) is not None


def uses_tools(template: str) -> bool:
    return bool(_TOOLS.search(template))


def of_projector(metadata: Dict[str, Any]) -> Optional[List[str]]:
    """What a projector adds to its model, or None if it doesn't say."""
    if not any(key.startswith("clip.") for key in metadata):
        return None
    kinds = {"pictures": "clip.has_vision_encoder", "sound": "clip.has_audio_encoder"}
    return [ability for ability, key in kinds.items() if metadata.get(key)]


def of_repository(raw: Dict[str, Any], senses: Optional[List[str]] = None) -> List[str]:
    """
    The abilities of a model in the Hub's answer. `senses` is what its projector says,
    when that was read.
    """
    template = str((raw.get("gguf") or {}).get("chat_template") or "")
    tags = {str(tag).lower() for tag in raw.get("tags") or []}
    found = []
    if senses is not None:
        found += senses
    # Seeing needs a file that some repositories leave out, whatever their tags say.
    elif raw.get("pipeline_tag") not in _HEARS and any(
        PROJECTOR.search(file["rfilename"]) for file in raw.get("siblings") or []
    ):
        found.append("pictures")
    name = str(raw.get("id") or "").rpartition("/")[2]
    if "reasoning" in tags or thinks(template) or named_thinker(name):
        found.append("reasoning")
    if uses_tools(template):
        found.append("tools")
    return found
