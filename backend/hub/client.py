"""Reads model listings from the Hugging Face Hub."""
import re
import time
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, quote, urlparse

import httpx

from hub import fit
from utils.config import settings
from utils.hardware_detection import HardwareInfo

HUB_URL = "https://huggingface.co"

SORTS = {
    "trending": "trendingScore",
    "downloads": "downloads",
    "likes": "likes",
    "updated": "lastModified",
    "created": "createdAt",
}
_FIELDS = [
    "author", "createdAt", "downloads", "gated", "gguf",
    "lastModified", "likes", "pipeline_tag", "tags", "trendingScore",
]
# GGUF models that are not chat models.
_NOT_CHAT = {
    "automatic-speech-recognition", "feature-extraction", "fill-mask", "image-to-image",
    "image-to-video", "sentence-similarity", "text-classification", "text-ranking",
    "text-to-audio", "text-to-image", "text-to-speech", "text-to-video", "translation",
}
_HELPER = re.compile(r"mmproj|imatrix|(^|/)mtp[-/]|-draft", re.IGNORECASE)
_REPO_ID = re.compile(r"[A-Za-z0-9][\w.\-]*/[A-Za-z0-9][\w.\-]*")
_SPLIT = re.compile(r"-(\d{5})-of-(\d{5})\.gguf$", re.IGNORECASE)


CACHE_SECONDS = 300
_cache: Dict[str, tuple[float, httpx.Response]] = {}


class HubError(Exception):
    """A problem with Hugging Face, worded for the person using the app."""


def valid_repo_id(repo_id: str) -> bool:
    return bool(_REPO_ID.fullmatch(repo_id)) and ".." not in repo_id


def auth_headers() -> Dict[str, str]:
    return {"Authorization": f"Bearer {settings.HF_TOKEN}"} if settings.HF_TOKEN else {}


def http_client(**kwargs: Any) -> httpx.AsyncClient:
    """Create the client for Hub requests. Tests replace this."""
    return httpx.AsyncClient(
        follow_redirects=True, timeout=httpx.Timeout(30, connect=15), **kwargs
    )


async def _get(url: str, params: Any = None) -> httpx.Response:
    """Fetch from the Hub, reusing recent answers because it limits requests."""
    key = str(httpx.URL(url, params=params))
    cached = _cache.get(key)
    if cached and time.monotonic() - cached[0] < CACHE_SECONDS:
        return cached[1]
    response = await _fetch(url, params)
    if len(_cache) >= 200:
        _cache.clear()
    _cache[key] = (time.monotonic(), response)
    return response


async def _fetch(url: str, params: Any) -> httpx.Response:
    try:
        async with http_client() as client:
            response = await client.get(url, params=params, headers=auth_headers())
    except httpx.HTTPError as error:
        raise HubError("Couldn't reach Hugging Face. Check your internet connection.") from error
    if response.status_code in (401, 403):
        raise HubError("This model needs a Hugging Face account that has accepted its terms.")
    if response.status_code == 404:
        raise HubError("This model doesn't exist on Hugging Face.")
    if response.status_code == 429:
        raise HubError("Hugging Face is limiting requests. Try again in a few minutes.")
    if response.status_code >= 400:
        raise HubError(f"Hugging Face returned an error ({response.status_code}).")
    return response


def _params(raw: Dict[str, Any]) -> Optional[int]:
    total = (raw.get("gguf") or {}).get("total")
    return int(total) if total else fit.params_from_name(raw["id"])


def _abilities(raw: Dict[str, Any]) -> List[str]:
    """Read what a model was trained for from its chat template and tags."""
    template = str((raw.get("gguf") or {}).get("chat_template") or "")
    tags = {str(tag).lower() for tag in raw.get("tags") or []}
    abilities = []
    if re.search(r"<think|reasoning|enable_thinking", template) or "reasoning" in tags:
        abilities.append("reasoning")
    if re.search(r"\btools\b|tool_call", template):
        abilities.append("tools")
    return abilities


def _summary(raw: Dict[str, Any], hardware: HardwareInfo) -> Dict[str, Any]:
    gguf = raw.get("gguf") or {}
    params = _params(raw)
    typical_size = int(params * fit.Q4_BYTES_PER_PARAM) if params else None
    author, _, name = raw["id"].partition("/")
    return {
        "id": raw["id"],
        "author": author,
        "name": name,
        "downloads": raw.get("downloads") or 0,
        "likes": raw.get("likes") or 0,
        "updated_at": raw.get("lastModified"),
        "created_at": raw.get("createdAt"),
        "gated": bool(raw.get("gated")),
        "abilities": _abilities(raw),
        "architecture": gguf.get("architecture"),
        "context_length": gguf.get("context_length"),
        "params": params,
        "typical_size": typical_size,
        "fit": fit.verdict(typical_size, hardware, params),
    }


def _can_chat(raw: Dict[str, Any]) -> bool:
    """GGUF is also used for image, speech and embedding models. Leave those out."""
    if raw.get("pipeline_tag") in _NOT_CHAT or not valid_repo_id(raw["id"]):
        return False
    gguf = raw.get("gguf")
    return not gguf or bool(gguf.get("chat_template"))


def _next_cursor(response: httpx.Response) -> Optional[str]:
    url = response.links.get("next", {}).get("url")
    return parse_qs(urlparse(url).query).get("cursor", [None])[0] if url else None


async def search(
    hardware: HardwareInfo,
    query: str = "",
    sort: str = "trending",
    cursor: Optional[str] = None,
    limit: int = 30,
) -> Dict[str, Any]:
    """Search models that the engine can run, in the order asked for."""
    params: List[tuple[str, Any]] = [
        ("filter", "gguf"),
        ("sort", SORTS[sort]),
        ("direction", "-1"),
        ("limit", limit),
        *[("expand[]", name) for name in _FIELDS],
    ]
    if query.strip():
        params.append(("search", query.strip()))
    if cursor:
        params.append(("cursor", cursor))
    response = await _get(f"{HUB_URL}/api/models", params)
    models = [
        _summary(raw, hardware)
        for raw in response.json()
        if _can_chat(raw)
    ]
    return {"models": models, "next_cursor": _next_cursor(response)}


def group_variants(siblings: List[Dict[str, Any]]) -> List[fit.Variant]:
    """Group a repository's files into versions, joining the parts of split models."""
    groups: Dict[str, List[Dict[str, Any]]] = {}
    expected: Dict[str, int] = {}
    for sibling in siblings:
        path = sibling["rfilename"]
        base = path.rsplit("/", 1)[-1].lower()
        # Skip vision projectors, calibration data and draft models. None run alone.
        if not base.endswith(".gguf") or _HELPER.search(path):
            continue
        split = _SPLIT.search(path)
        key = _SPLIT.sub(".gguf", path)
        expected[key] = int(split.group(2)) if split else 1
        groups.setdefault(key, []).append(
            {
                "path": path,
                "size": sibling.get("size") or 0,
                "sha256": (sibling.get("lfs") or {}).get("sha256"),
            }
        )
    variants = [
        fit.Variant(
            name=key,
            quant=fit.quant_of(key),
            size=sum(file["size"] for file in files),
            files=sorted(files, key=lambda file: file["path"]),
        )
        for key, files in groups.items()
        if len(files) == expected[key]
    ]
    return sorted(variants, key=lambda variant: variant.size)


async def details(repo_id: str, hardware: HardwareInfo) -> Dict[str, Any]:
    """Get one model with its downloadable versions and the one that suits this PC."""
    if not valid_repo_id(repo_id):
        raise HubError("That isn't a valid model name.")
    raw = (await _get(f"{HUB_URL}/api/models/{quote(repo_id)}", {"blobs": "true"})).json()
    params = _params(raw)
    variants = group_variants(raw.get("siblings") or [])
    for variant in variants:
        variant.fit = fit.verdict(variant.size, hardware, params)
    best = fit.recommend(variants, params)
    return {
        **_summary(raw, hardware),
        "license": next(
            (tag[8:] for tag in raw.get("tags") or [] if tag.startswith("license:")), None
        ),
        "url": f"{HUB_URL}/{repo_id}",
        "variants": [
            {
                "name": v.name, "quant": v.quant, "size": v.size, "fit": v.fit,
                "files": v.files, "recommended": v is best,
            }
            for v in variants
        ],
    }
