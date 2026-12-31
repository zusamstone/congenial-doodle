"""
Which words an image model understands.

Newer models, such as FLUX.2, were trained on sentences. Stable Diffusion 1.5 reads little
more than a list of phrases, and models for anime know the tags of picture collections,
with fixed words for quality in front. The chat model gets an instruction for each kind, so
that a person can ask for a picture in their own words with any of them.

The fixed words are those that the makers of the models recommend.
"""
import re
from typing import Any, Dict, List, Literal, NamedTuple, Optional

from pydantic import BaseModel, Field

Kind = Literal["sentences", "sdxl", "phrases", "tags", "pony", "anima"]

_TASK = """\
You write descriptions for an image generator. It knows nothing about the conversation and \
only sees your description.
Describe the picture that the person asks for last. Keep everything the person asked for, and \
what still counts from earlier pictures. Write in English, and write only the description.
"""


MOST_PARTS = 20  # A small model sometimes goes on forever


class Wording(BaseModel):
    """What goes to one kind of image model. None is the app's own."""

    instruction: Optional[str] = Field(None, max_length=6000)  # For the chat model
    before: Optional[str] = Field(None, max_length=2000)  # In front of every description
    avoid: Optional[str] = Field(None, max_length=2000)  # What pictures shouldn't have


class PromptWording(NamedTuple):
    """The same with everything filled in."""

    instruction: str
    before: str = ""
    avoid: str = ""


_WITH_TAGS = """\
Start with one short sentence that says what is in the picture and what happens. After it, add \
short tags of one to three lowercase words, separated by commas: how everything looks, the \
place, the light and the style. Use at most 12 tags, each one only once."""

DEFAULTS: Dict[Kind, PromptWording] = {
    "sentences": PromptWording(_TASK + """\
Write two or three sentences: what is in it, how it looks, the setting, the light and the style. \
Don't write a list of keywords."""),
    "sdxl": PromptWording(_TASK + _WITH_TAGS),
    "phrases": PromptWording(
        _TASK + """\
Don't write sentences. Write a list of at most 15 short phrases, separated by commas. Each has \
one to four words. First what is in the picture, then what it does, the place, the light and the \
style.""",
        avoid="low quality, blurry, bad anatomy, text, watermark",
    ),
    "tags": PromptWording(
        _TASK + """\
Don't write sentences. Write 10 to 20 tags in the style of Danbooru, separated by commas. Each is \
one to three lowercase words and says one thing, and no two say the same. Start with who or what \
is in the picture. Then how it looks, each piece of clothing with its color, what happens, the \
things around it, the place and the light.""",
        "masterpiece, best quality, highres, safe",
        "nsfw, worst quality, low quality, lowres, bad anatomy, bad hands, extra digits, "
        "jpeg artifacts, signature, watermark, username",
    ),
    "pony": PromptWording(
        _TASK + _WITH_TAGS,
        "score_9, score_8_up, score_7_up, score_6_up, score_5_up, score_4_up, rating_safe",
    ),
    "anima": PromptWording(
        _TASK + _WITH_TAGS,
        "masterpiece, best quality, score_7, safe",
        "worst quality, low quality, score_1, score_2, score_3, artist name, blurry, "
        "jpeg artifacts",
    ),
}


# On top of the usual settings, for the kinds that get lists. Small models repeat themselves.
LIST_SAMPLING = {"presence_penalty": 0.6}


def wording(kind: Kind, own: Dict[Kind, Wording]) -> PromptWording:
    """What the person wrote for this kind, and the app's own for the rest."""
    chosen = own.get(kind, Wording()).model_dump(exclude_none=True)
    return DEFAULTS[kind]._replace(**chosen)


class Style(BaseModel):
    """A look with a name, which the person chooses for a picture."""

    id: str = Field(min_length=1, max_length=50)
    name: str = Field(min_length=1, max_length=60)
    words: str = Field("", max_length=2000)  # For models that read lists
    sentence: str = Field("", max_length=2000)  # For models that read sentences
    avoid: str = Field("", max_length=2000)

    def for_kind(self, kind: Kind) -> str:
        first, second = self.words, self.sentence
        if kind == "sentences":
            first, second = second, first
        return first.strip() or second.strip()


STARTER_STYLES = [
    Style(
        id="photo", name="Photo",
        words="photo, realistic, natural light, sharp focus, shallow depth of field",
        sentence="A realistic photo in natural light, with sharp focus and a softly blurred "
        "background.",
        avoid="painting, drawing, cartoon, 3d render",
    ),
    Style(
        id="watercolor", name="Watercolor",
        words="watercolor painting, soft washes, visible paper texture, light colors",
        sentence="A watercolor painting with soft washes of light color on textured paper.",
        avoid="photo, 3d render, hard outlines",
    ),
    Style(
        id="oil", name="Oil painting",
        words="oil painting, visible brush strokes, rich colors, canvas texture",
        sentence="An oil painting on canvas, with visible brush strokes and rich colors.",
        avoid="photo, 3d render, flat colors",
    ),
    Style(
        id="anime", name="Anime",
        words="anime, cel shading, clean lines, vibrant colors",
        sentence="An anime illustration with clean lines, cel shading and vibrant colors.",
        avoid="photo, realistic, 3d render",
    ),
    Style(
        id="pixel", name="Pixel art",
        words="pixel art, 16-bit, limited palette, crisp pixels",
        sentence="Pixel art like in a 16-bit game, with crisp pixels and few colors.",
        avoid="photo, realistic, blurry, smooth gradients",
    ),
    Style(
        id="lines", name="Line drawing",
        words="line art, black ink, white background, monochrome, simple",
        sentence="A simple drawing in black ink lines on a white background.",
        avoid="color, photo, shading, 3d render",
    ),
]


def join(*parts: str) -> str:
    """Put these after each other, as sentences or as one list."""
    whole = ""
    for part in filter(None, (part.strip().strip(",").strip() for part in parts)):
        whole += (" " if whole.endswith((".", "!", "?")) else ", " if whole else "") + part
    return whole


class Reads(BaseModel):
    """What an image model understands."""

    model: str  # Its name, or empty when that is unknown
    kind: Kind
    sure: bool  # Whether something says so. If not, it is the best guess


def _names(pattern: str) -> "re.Pattern[str]":
    return re.compile(pattern, re.IGNORECASE)


# Checked in this order, because "ponyXL" is more Pony than SDXL.
_BY_NAME: List[tuple["re.Pattern[str]", Kind]] = [
    (_names(r"(?<![a-z])anima(?![a-z])"), "anima"),
    (_names(r"pony[-_ ]?(diffusion)?[-_ ]?v?7"), "sentences"),
    (_names(r"pony|autismmix"), "pony"),
    (_names(r"illustrious|noob[-_ ]?ai|animagine|(?<![a-z])(il|ilxl|noob)(?![a-z])"), "tags"),
    (_names(
        r"flux|klein|schnell|z[-_ ]?image|qwen|chroma|hidream|krea|lumina|pixart|auraflow|kolors"
        r"|hunyuan|longcat|omnigen|cosmos|ideogram|(sd|stable[-_ ]diffusion)[-_ ]?3(?![0-9])"
    ), "sentences"),
    (_names(
        r"(?<![a-z0-9])(v?1[-._]?[45]|v?2[-._][01]|sd[-_ ]?1[-._]?5|sd[-_ ]?2|sd[-_ ]turbo)"
        r"(?![0-9])"
        r"|stable[-_ ]diffusion[-_ ]v?[12](?![0-9])"
    ), "phrases"),
    (_names(r"sd[-_ ]?xl[-_ ]?(base|turbo|lightning|1\.0)"), "sdxl"),
]


def guess(model: str, metadata: Dict[str, Any], architecture: str = "") -> Reads:
    """
    Judge by what the file says about itself and by its name. `architecture` is what else
    is known, such as the kind of text encoder in a workflow.
    """
    said = " ".join(
        str(metadata.get(name) or "")
        for name in ("modelspec.architecture", "ss_base_model_version")
    ).strip().lower() or architecture.lower()
    names = " ".join([model, *(
        str(metadata.get(f"modelspec.{name}") or "") for name in ("title", "merged_from")
    )])
    by_name = next((kind for pattern, kind in _BY_NAME if pattern.search(names)), None)
    if re.search(r"stable-diffusion-v[12]|sd_v[12]|sd[12]", said):
        return Reads(model=model, kind="phrases", sure=True)
    if said and "xl" not in said:
        return Reads(model=model, kind="anima" if by_name == "anima" else "sentences", sure=True)
    if by_name:
        return Reads(model=model, kind=by_name, sure=True)
    # Many models for anime are SDXL inside, and nothing in the file tells.
    return Reads(model=model, kind="sdxl", sure=False)


_ONE = _names(r"^(?:a |an |one |1 |the )?(?:young |little )?(girl|boy|woman|man)$")
_MORE = {"two": 2, "2": 2, "three": 3, "3": 3}


def _one_girl(tag: str) -> str:
    """
    These tags count people in a way of their own: 1girl, 2boys. An example in the
    instruction would do as well, but then small models draw a girl in every picture.
    """
    who = {"woman": "girl", "man": "boy", "women": "girls", "men": "boys"}
    if one := _ONE.match(tag):
        return f"1{who.get(one[1].lower(), one[1].lower())}"
    count, _, rest = tag.partition(" ")
    if count in _MORE and rest in ("girls", "boys", "women", "men"):
        return f"{_MORE[count]}{who.get(rest, rest)}"
    return tag


def tidy(text: str, kind: Kind, before: str) -> str:
    """
    What a chat model wrote, without the mistakes that small ones make: a title, quotation
    marks, a list with one tag per line, and the same tag many times.
    """
    text = re.sub(r"^\s*(description|prompt|tags)\s*:\s*", "", text, flags=re.IGNORECASE)
    if kind == "sentences":
        return " ".join(text.split()).strip('"')
    known = {tag.strip().lower() for tag in before.split(",")}
    kept: List[str] = []
    for part in re.split(r"[,\n]", text):
        tag = " ".join(re.sub(r"^\s*([-*•]|\d+\.|\d* ?tags:)\s+", "", part).split()).strip('". ')
        if kind == "tags":
            tag = _one_girl(tag.lower().replace("_", " "))
        if tag and tag.lower() not in known:
            known.add(tag.lower())
            kept.append(tag)
    return ", ".join(kept[:MOST_PARTS])
