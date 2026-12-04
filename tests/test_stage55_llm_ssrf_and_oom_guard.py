"""Stage 55: Vision LLM SSRF bypass defense (IPv4-mapped/6to4/CGNAT/creds) & 4 MB stream OOM guard."""

from __future__ import annotations

from contextlib import contextmanager

import httpx
import pytest

from app.converters import llm_vision


def test_ssrf_blocks_ipv4_mapped_aliyun_metadata_6to4_cgnat_and_creds():
    always_blocked = [
        "http://[::ffff:100.100.100.200]/latest/meta-data/",
        "http://[::ffff:169.254.169.254]/latest/meta-data/",
        "http://[2002:a9fe:a9fe::1]/latest/",
        "http://user:secret@api.openai.com/v1",
        "file:///etc/passwd",
    ]
    for url in always_blocked:
        for allow_priv in (False, True):
            with pytest.raises(ValueError):
                llm_vision.validate_llm_base_url(url, allow_private_hosts=allow_priv)

    # CGNAT 100.64.0.0/10 blocked for non-admin BYOK
    with pytest.raises(ValueError, match="SSRF"):
        llm_vision.validate_llm_base_url("http://100.64.12.34:8080/v1", allow_private_hosts=False)

    # Legitimate public HTTPS API passes cleanly
    llm_vision.validate_llm_base_url("https://api.openai.com/v1", allow_private_hosts=False)


class _FakeStreamResp:
    def __init__(self, status_code: int, chunks: list[bytes], headers: dict[str, str] | None = None):
        self.status_code = status_code
        self._chunks = chunks
        self.headers = headers or {}

    def iter_bytes(self):
        for c in self._chunks:
            yield c


def _patch_stream(monkeypatch, fake_resp: _FakeStreamResp):
    @contextmanager
    def _fake_stream(self, method, url, **kwargs):
        yield fake_resp

    monkeypatch.setattr(httpx.Client, "stream", _fake_stream)


def test_post_llm_json_rejects_redirect_html_and_oversized_stream(monkeypatch):
    # 1. HTTP 302 redirect rejected cleanly
    _patch_stream(monkeypatch, _FakeStreamResp(302, [b""], {"location": "http://169.254.169.254/"}))
    with pytest.raises(RuntimeError, match="重導向"):
        llm_vision._post_llm_json("OpenAI", "https://api.openai.com/v1/chat/completions", {}, {}, 10)

    # 2. HTTP 200 HTML error page produces clean zh-TW message instead of raw JSONDecodeError
    _patch_stream(monkeypatch, _FakeStreamResp(200, [b"<html><body>Bad Gateway</body></html>"]))
    with pytest.raises(RuntimeError, match="有效的 JSON"):
        llm_vision._post_llm_json("OpenAI", "https://api.openai.com/v1/chat/completions", {}, {}, 10)

    # 3. > 4 MB streaming response aborted mid-stream before OOM
    giant_chunks = [b"A" * (512 * 1024)] * 12  # 6 MB total
    _patch_stream(monkeypatch, _FakeStreamResp(200, giant_chunks))
    with pytest.raises(RuntimeError, match="安全上限"):
        llm_vision._post_llm_json("OpenAI", "https://api.openai.com/v1/chat/completions", {}, {}, 10)

    # 4. Valid JSON passes cleanly
    _patch_stream(monkeypatch, _FakeStreamResp(200, [b'{"choices":[{"message":{"content":"OK"}}]}']))
    data = llm_vision._post_llm_json("OpenAI", "https://api.openai.com/v1/chat/completions", {}, {}, 10)
    assert data["choices"][0]["message"]["content"] == "OK"
