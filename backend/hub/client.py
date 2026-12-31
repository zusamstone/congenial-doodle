"""Reads model listings from the Hugging Face Hub."""
import asyncio
import re
import time
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, quote, urlparse

import httpx

from hub import abilities, fit, gguf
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
    "lastModified", "likes", "pipeline_tag", "siblings", "tags", "trendingScore",
]
# GGUF models that are not chat models.
_NOT_CHAT = {
    "automatic-speech-recognition", "feature-extraction", "fill-mask", "image-to-image",
    "image-to-video", "sentence-similarity", "text-classification", "text-ranking",
    "text-to-audio", "text-to-image", "text-to-speech", "text-to-video", "translation",
}
# Trained with compression in mind, so 4 bits cost less quality than usual
_QAT = re.compile(r"(^|[^a-z])qat([^a-z]|$)", re.IGNORECASE)
_HELPER = re.compile(r"mmproj|imatrix|(^|/)mtp[-/]|-draft", re.IGNORECASE)
_REPO_ID = re.compile(r"[A-Za-z0-9][\w.\-]*/[A-Za-z0-9][\w.\-]*")
_SPLIT = re.compile(r"-(\d{5})-of-(\d{5})\.gguf$", re.IGNORECASE)


CACHE_SECONDS = 300
_cache: Dict[str, tuple[float, httpx.Response]] = {}
_shapes: Dict[str, Optional[gguf.Shape]] = {}
_senses: Dict[str, Optional[List[str]]] = {}
_token: str = ""


class HubError(Exception):
    """A problem with Hugging Face, worded for the person using the app."""


def set_token(token: str) -> None:
    """Update the Hugging Face token used for Hub requests, clearing cached answers on change."""
    global _token
    if token != _token:
        _token = token
        _cache.clear()


def needs_login(response: httpx.Response) -> bool:
    """
    Whether a model is there, but only for people who accepted its terms. The Hub also
    answers 401 for a name that doesn't exist, and then doesn't say that it is gated.
    """
    if response.status_code == 401:
        return response.headers.get("x-error-code") == "GatedRepo"
    return response.status_code == 403


async def check_token(token: str) -> None:
    """
    Refuse a token that the Hub doesn't know. It ignores a wrong one for public models, so
    nobody would notice. Without a connection, the token gets the benefit of the doubt.
    """
    try:
        async with http_client() as client:
            response = await client.get(
                f"{HUB_URL}/api/whoami-v2", headers={"Authorization": f"Bearer {token}"}
            )
    except (httpx.HTTPError, ValueError):  # A ValueError is a token that can't be a header
        return
    if response.status_code == 401:
        raise HubError(
            "Hugging Face doesn't know this token, so it wasn't saved. Copy it again from "
            "huggingface.co/settings/tokens."
        )


def valid_repo_id(repo_id: str) -> bool:
    return bool(_REPO_ID.fullmatch(repo_id)) and ".." not in repo_id


def auth_headers() -> Dict[str, str]:
    token = _token or settings.HF_TOKEN
    return {"Authorization": f"Bearer {token}"} if token else {}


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
    if needs_login(response):
        raise HubError(
            "This model needs a Hugging Face token. Accept its terms on huggingface.co, "
            "then add a token in Settings."
        )
    if response.status_code in (401, 404):
        raise HubError("This model doesn't exist on Hugging Face, or it is private.")
    if response.status_code == 429:
        raise HubError("Hugging Face is limiting requests. Try again in a few minutes.")
    if response.status_code >= 400:
        raise HubError(f"Hugging Face returned an error ({response.status_code}).")
    return response


async def _fetch_start(repo_id: str, path: str, size: int) -> Optional[bytes]:
    """The first part of a file, or None if it can't be read."""
    url = f"{HUB_URL}/{quote(repo_id)}/resolve/main/{quote(path)}"
    headers = {**auth_headers(), "Range": f"bytes=0-{size - 1}"}
    data = b""
    try:
        async with http_client() as client, client.stream("GET", url, headers=headers) as response:
            if response.status_code not in (200, 206):
                return None
            # Stop there even if the server ignores the range and sends everything.
            async for chunk in response.aiter_bytes():
                data += chunk
                if len(data) >= size:
                    break
    except httpx.HTTPError:
        return None
    return data


async def _fetch_shape(repo_id: str, path: str) -> Optional[gguf.Shape]:
    """Read how a model is built from the first part of its file, without downloading it."""
    key = f"{repo_id}/{path}"
    if key not in _shapes:
        data = await _fetch_start(repo_id, path, gguf.HEADER_BYTES)
        if data is None:
            return None  # The estimate works without it
        _shapes[key] = gguf.read_shape(data)
    return _shapes[key]


async def _fetch_senses(repo_id: str, path: str) -> Optional[List[str]]:
    """Read whether a projector is for pictures, sound or both, without downloading it."""
    key = f"{repo_id}/{path}"
    if key not in _senses:
        data = await _fetch_start(repo_id, path, abilities.PROJECTOR_HEADER_BYTES)
        if data is None:
            return None
        _senses[key] = abilities.of_projector(gguf.read_metadata(data))
    return _senses[key]


def _params(raw: Dict[str, Any]) -> Optional[int]:
    total = (raw.get("gguf") or {}).get("total")
    named = fit.params_from_name(raw["id"])
    # The Hub's count can include vision parts and helper files kept in the same repository.
    if total and named and total > 1.25 * named:
        return named
    return int(total) if total else named


def _summary(raw: Dict[str, Any], hardware: HardwareInfo, context: int) -> Dict[str, Any]:
    header = raw.get("gguf") or {}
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
        "abilities": abilities.of_repository(raw),
        "qat": _QAT.search(name) is not None,
        "architecture": header.get("architecture"),
        "context_length": header.get("context_length"),
        "params": params,
        "typical_size": typical_size,
        **fit.estimate(
            typical_size, hardware, params, context, has_experts=fit.named_with_experts(name)
        ).to_dict(),
    }


def _can_chat(raw: Dict[str, Any]) -> bool:
    """GGUF is also used for image, speech and embedding models. Leave those out."""
    if raw.get("pipeline_tag") in _NOT_CHAT or not valid_repo_id(raw["id"]):
        return False
    header = raw.get("gguf")
    return not header or bool(header.get("chat_template"))


def _next_cursor(response: httpx.Response) -> Optional[str]:
    url = response.links.get("next", {}).get("url")
    return parse_qs(urlparse(url).query).get("cursor", [None])[0] if url else None


async def search(
    hardware: HardwareInfo,
    query: str = "",
    sort: str = "trending",
    cursor: Optional[str] = None,
    limit: int = 30,
    context: int = fit.DEFAULT_CONTEXT,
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
        _summary(raw, hardware, context)
        for raw in response.json()
        if _can_chat(raw)
    ]
    return {"models": models, "next_cursor": _next_cursor(response)}


def find_projector(siblings: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """
    The file that lets a model see pictures, if there is one. 16 bits is what most
    repositories have, and what llama.cpp suggests.
    """
    found = [s for s in siblings if abilities.PROJECTOR.search(s["rfilename"]) and s.get("size")]
    order = {"F16": 0, "BF16": 1, "Q8_0": 2}
    best = min(
        found, key=lambda s: (order.get(fit.quant_of(s["rfilename"]) or "", 3), s["size"]),
        default=None,
    )
    return best and _file(best)


def find_guessers(siblings: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    The files that guess ahead for the models of a repository, the best first. 8 bits is as
    good as 16 for guessing, and takes half the memory.
    """
    found = [
        s for s in siblings
        if s["rfilename"].rsplit("/", 1)[-1].lower().startswith("mtp-")
        and s["rfilename"].lower().endswith(".gguf") and s.get("size")
    ]
    order = {"Q8_0": 0, "": 1, "BF16": 3, "F16": 3, "F32": 4}
    found.sort(key=lambda s: (order.get(fit.quant_of(s["rfilename"]) or "", 2), s["size"]))
    return [_file(s) for s in found]


async def _repository(repo_id: str) -> Dict[str, Any]:
    if not valid_repo_id(repo_id):
        raise HubError("That isn't a valid model name.")
    found = await _get(f"{HUB_URL}/api/models/{quote(repo_id)}", {"blobs": "true"})
    return found.json()


def _at_commit(raw: Dict[str, Any], files: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    A download takes the exact version that was listed, so a repository that changes
    meanwhile can't give it files that no longer match their checksums.
    """
    if isinstance(raw.get("sha"), str) and re.fullmatch(r"[0-9a-f]{6,64}", raw["sha"]):
        return [{**file, "revision": raw["sha"]} for file in files]
    return files


async def guess_helpers(repo_id: str) -> List[Dict[str, Any]]:
    """The files in a repository that guess ahead for its models, the best first."""
    raw = await _repository(repo_id)
    return _at_commit(raw, find_guessers(raw.get("siblings") or []))


def _file(sibling: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "path": sibling["rfilename"],
        "size": sibling.get("size") or 0,
        "sha256": (sibling.get("lfs") or {}).get("sha256"),
    }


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
        groups.setdefault(key, []).append(_file(sibling))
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


async def _nothing() -> None:
    return None


async def details(
    repo_id: str, hardware: HardwareInfo, context: int = fit.DEFAULT_CONTEXT
) -> Dict[str, Any]:
    """Get one model with its downloadable versions and the one that suits this PC."""
    raw = await _repository(repo_id)
    params = _params(raw)
    variants = group_variants(raw.get("siblings") or [])
    # Every version of a model has the same shape, so the smallest file's will do.
    projector = find_projector(raw.get("siblings") or [])
    shape, senses = await asyncio.gather(
        _fetch_shape(raw["id"], variants[0].files[0]["path"]) if variants else _nothing(),
        _fetch_senses(raw["id"], projector["path"]) if projector else _nothing(),
    )
    if senses is not None and "pictures" not in senses:
        projector = None  # It is for sound, which the app can't send to a model
    for variant in variants:
        if projector:
            variant.files.append(projector)
            variant.size += projector["size"]
        variant.estimate = fit.estimate(variant.size, hardware, params, context, shape)
    best = fit.recommend(variants)
    for variant in variants:
        variant.files = _at_commit(raw, variant.files)
    # The model fits if there is a version worth suggesting. This is what the search
    # guessed from the model's size, now decided from its real files.
    overall = best.estimate if best else fit.Estimate(fit.TOO_BIG if variants else fit.UNKNOWN)
    return {
        **_summary(raw, hardware, context),
        "abilities": abilities.of_repository(raw, senses),
        **overall.to_dict(),
        "license": next(
            (tag[8:] for tag in raw.get("tags") or [] if tag.startswith("license:")), None
        ),
        "url": f"{HUB_URL}/{repo_id}",
        "variants": [
            {
                "name": v.name, "quant": v.quant, "size": v.size, **v.estimate.to_dict(),
                "files": v.files, "recommended": v is best,
            }
            for v in variants
        ],
    }
