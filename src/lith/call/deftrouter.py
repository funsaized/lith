"""Nano Banana 3 raster generation via Deftrouter."""

from __future__ import annotations

import base64
import binascii
from uuid import uuid4

from lith.aspect import MODEL_ASPECTS
from lith.imagebytes import image_ext, image_size, looks_like_image

from . import CallResult, Candidate, ImageRequest
from .creds import Credential, resolve_credential
from .http import InvalidRequest, ProviderError, post_json


GENERATIONS_URL = "https://api.deftrouter.com/v1/images/generations"
MODEL = "nano-banana-3"
PREVIEW_HEADERS = {"Idempotency-Key": "<generated per invocation>"}
_MIME = {".jpg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}


def build_request(request: ImageRequest) -> dict[str, str]:
    """Validate before spending and show the resolution even on a dry run."""
    if request.model != MODEL:
        raise InvalidRequest(f"Expected {MODEL!r}, got {request.model!r}")
    if type(request.n) is not int or request.n != 1:
        raise InvalidRequest("Nano Banana 3 requires n=1")
    if not isinstance(request.prompt, str) or not request.prompt.strip():
        raise InvalidRequest("An image prompt is required")
    if request.aspect not in MODEL_ASPECTS[MODEL]:
        raise InvalidRequest(f"Expected a concrete Nano Banana 3 aspect, got {request.aspect!r}")
    resolution = "2k" if request.resolution is None else request.resolution
    if resolution not in ("1k", "2k", "4k", "8k"):
        raise InvalidRequest("Nano Banana 3 resolution must be 1k, 2k, 4k or 8k")
    return {
        "model": request.model,
        "prompt": request.prompt,
        "aspect_ratio": request.aspect,
        "resolution": resolution.upper(),
    }


def unsupported_fields(request: ImageRequest) -> dict[str, str]:
    return {
        field: f"Nano Banana 3 does not expose {field} on this route"
        for field in ("seed", "quality", "background", "negative_prompt")
        if getattr(request, field) is not None
    }


def generate(request: ImageRequest, *, credential: Credential | None = None) -> CallResult:
    body = build_request(request)
    resolved = credential or resolve_credential("deftrouter")
    if resolved.provider != "deftrouter":
        raise ValueError("Deftrouter adapter requires a deftrouter credential")

    # post_json can replay a 429 or 5xx. Both attempts must describe one paid job.
    payload = post_json(
        GENERATIONS_URL,
        body,
        headers={
            "Authorization": f"Bearer {resolved.secret}",
            "Idempotency-Key": str(uuid4()),
        },
        timeout=180.0,
    )
    if payload.get("error"):
        raise ProviderError("Deftrouter reported an image generation error", payload=payload)
    items = payload.get("data")
    if not isinstance(items, list) or len(items) != 1 or not isinstance(items[0], dict):
        raise ProviderError("Expected one Deftrouter image", payload=payload)
    item = items[0]
    encoded = item.get("b64_json")
    if not isinstance(encoded, str):
        raise ProviderError("Missing Deftrouter b64_json", payload=payload)
    try:
        data = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ProviderError("Invalid Deftrouter b64_json", payload=payload) from exc
    if not looks_like_image(data):
        raise ProviderError("Incomplete or unsupported Deftrouter image", payload=payload)

    return CallResult(
        candidates=[Candidate(0, data, _MIME[image_ext(data)], image_size(data))],
        model_reported=payload.get("model") or request.model,
        aspect_reported=item.get("aspect_ratio") or payload.get("aspect_ratio"),
        revised_prompt=item.get("revised_prompt"),
        unsupported=unsupported_fields(request),
        cost=None,
        raw=payload,
    )
