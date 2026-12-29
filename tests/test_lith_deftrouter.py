"""Offline checks for narrow and ultra-wide Nano Banana 3 artwork."""

import base64
import io
import json
from dataclasses import replace
from unittest.mock import patch

import pytest

from lith.call import ImageRequest, generate
from lith.call.creds import Credential
from lith.call.http import InvalidRequest, ProviderError
from lith.cli.press import request_preview

REQUEST = ImageRequest("  海报 🦊 لوحة  " * 150, "nano-banana-3", "8:1")
# A complete 8 by 1 PNG.
IMAGE = "iVBORw0KGgoAAAANSUhEUgAAAAgAAAABCAIAAABsYngUAAAADklEQVR4nGP44M+AFQEAhDUJ+Rwgf00AAAAASUVORK5CYII="


@pytest.mark.parametrize("resolution", ["1k", "2k", "4k", "8k"])
def test_preview_preserves_the_prompt_and_reports_unused_fields(resolution):
    request = replace(REQUEST, resolution=resolution, seed=0, quality="high",
                      negative_prompt="noise", background="opaque")
    preview = request_preview(request)
    assert preview["provider"] == "deftrouter"
    assert preview["url"] == "https://api.deftrouter.com/v1/images/generations"
    assert preview["body"] == {
        "model": "nano-banana-3",
        "prompt": REQUEST.prompt,
        "aspect_ratio": "8:1",
        "resolution": resolution.upper(),
    }
    assert set(preview["unsupported"]) == {"seed", "quality", "negative_prompt", "background"}


@pytest.mark.parametrize("change", [
    {"model": "gpt-image-2"}, {"n": True}, {"n": 2}, {"n": 1.0},
    {"prompt": "   "}, {"aspect": "auto"}, {"aspect": "9:20"}, {"resolution": "3k"},
])
def test_bad_request_fails_before_auth_or_network(change):
    from lith.call import deftrouter

    with patch.object(deftrouter, "resolve_credential") as auth, patch.object(deftrouter, "post_json") as post:
        with pytest.raises(InvalidRequest):
            deftrouter.generate(replace(REQUEST, **change))
    auth.assert_not_called()
    post.assert_not_called()


def test_dispatch_and_transport_retry_use_one_key_per_request(monkeypatch):
    monkeypatch.setenv("DEFTROUTER_API_KEY", "demo")
    payload = {"data": [{"b64_json": IMAGE, "revised_prompt": "revision"}],
               "model": "reported", "aspect_ratio": "8:1"}
    busy = io.BytesIO(b"{}")
    busy.status = 503
    replies = [busy, io.BytesIO(json.dumps(payload).encode()), io.BytesIO(json.dumps(payload).encode())]
    with patch("urllib.request.urlopen", side_effect=replies) as send, patch("time.sleep"):
        result = generate(REQUEST)
        generate(replace(REQUEST, aspect="1:8"))
    first, retry, new = [event.args[0] for event in send.call_args_list]
    assert first.data == retry.data
    assert json.loads(first.data) == request_preview(REQUEST)["body"]
    assert json.loads(first.data)["resolution"] == "2K"
    assert json.loads(new.data)["aspect_ratio"] == "1:8"
    assert first.get_header("Authorization") == "Bearer demo"
    key = first.get_header("Idempotency-key")
    assert key and key == retry.get_header("Idempotency-key") != new.get_header("Idempotency-key")
    assert result.raw == payload
    assert result.model_reported == "reported"
    assert result.aspect_reported == "8:1"
    assert result.revised_prompt == "revision"
    assert result.candidates[0].data == base64.b64decode(IMAGE)
    assert result.candidates[0].mime == "image/png"
    assert result.candidates[0].dimensions == (8, 1)


def test_other_credentials_cannot_be_sent():
    with patch("urllib.request.urlopen") as send, pytest.raises(ValueError, match="credential"):
        generate(REQUEST, credential=Credential("xai", "demo", 1, "fixture", "api_key"))
    send.assert_not_called()


@pytest.mark.parametrize("payload", [
    {"error": {"message": "generation failed"}}, {"data": []}, {"data": [{}]},
    {"data": [{"b64_json": "!"}]}, {"data": [{"b64_json": "YWJj"}]},
])
def test_bad_replies_preserve_the_payload_without_another_call(payload):
    with patch("lith.call.deftrouter.post_json", return_value=payload) as post:
        with pytest.raises(ProviderError) as raised:
            generate(REQUEST, credential=Credential("deftrouter", "demo", 1, "fixture", "api_key"))
    assert raised.value.payload is payload
    post.assert_called_once()
