"""外部多模態 Vision LLM 輔助還原與高精度 OCR 模組（按需選用，零 1C1G 本地算力開銷）。

支援三大協議：
  1. openai    — OpenAI 相容 /v1/chat/completions（OpenAI、OpenRouter、Qwen-VL、OneAPI/NewAPI、Ollama 等）
  2. gemini    — Google Gemini 原生 REST API（x-goog-api-key，不經網址洩漏金鑰）
  3. anthropic — Anthropic Claude 原生 /v1/messages API
"""
from __future__ import annotations

import base64
import io
import ipaddress
import json
import re
import socket
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from app.runtime_config import runtime_config

_NUMERIC_IP_OBFUSCATION_RE = re.compile(
    r"^(?:0x[0-9a-f]+|0[0-7]+|\d+)(?:\.(?:0x[0-9a-f]+|0[0-7]+|\d+)){0,3}$",
    re.IGNORECASE,
)
_UNSAFE_MODEL_RE = re.compile(r"(?:\.\.|[\s?#\x00-\x1f\x7f\\])")
_CTRL_HEADER_RE = re.compile(r"[\r\n\x00]")

DEFAULT_BASE_URLS = {
    "openai": "https://api.openai.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
    "anthropic": "https://api.anthropic.com",
}

_BLOCKED_METADATA_HOSTS = frozenset({
    "169.254.169.254",
    "100.100.100.200",
    "fd00:ec2::254",
    "metadata.google.internal",
    "metadata.goog",
    "metadata",
    "instance-data",
})

_LOCAL_HOST_NAMES = frozenset({
    "localhost",
    "localhost.localdomain",
    "host.docker.internal",
    "gateway.docker.internal",
})

_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")
MAX_LLM_RESPONSE_BYTES = 4 * 1024 * 1024  # 嚴格限制單次外部 LLM 回應體積 ≤ 4 MB，防惡意 BYOK 端點撐爆 1C1G RAM
_ORIG_HTTPX_POST = httpx.Client.post


def _is_forbidden_ip(addr: ipaddress.IPv4Address | ipaddress.IPv6Address, *, allow_private: bool) -> bool:
    # 展開 IPv4-mapped / 6to4 / Teredo IPv6 隧道位址，杜絕 ::ffff:100.100.100.200 等雲端中繼資料繞過
    candidates: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = [addr]
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            candidates.append(addr.ipv4_mapped)
        if addr.sixtofour is not None:
            candidates.append(addr.sixtofour)
        if addr.teredo is not None:
            candidates.extend(addr.teredo)

    for ip_item in candidates:
        if ip_item.is_link_local or ip_item.is_unspecified or ip_item.is_multicast:
            return True
        if str(ip_item) in _BLOCKED_METADATA_HOSTS:
            return True
        if not allow_private:
            if ip_item.is_loopback or ip_item.is_private or ip_item.is_reserved:
                return True
            if isinstance(ip_item, ipaddress.IPv4Address) and ip_item in _CGNAT_NET:
                return True
    return False


def validate_llm_base_url(url: str, *, allow_private_hosts: bool = False) -> None:
    """SSRF 防護：永遠封鎖雲端中繼資料與混淆數字 IP 位址，並限制非管理員 BYOK 存取內網／本機服務。"""
    raw_url = (url or "").strip()
    if _CTRL_HEADER_RE.search(raw_url):
        raise ValueError("LLM Base URL 含有非法控制字元或換行符號。")
    parsed = urlparse(raw_url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("LLM Base URL 必須以 http:// 或 https:// 開頭。")
    if parsed.username or parsed.password:
        raise ValueError("基於安全原則，LLM Base URL 禁止內嵌帳號密碼憑證。")
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise ValueError("無效的 LLM Base URL（缺少主機名稱）。")
    if host in _BLOCKED_METADATA_HOSTS:
        raise ValueError("基於安全原則，禁止連線至雲端中繼資料位址。")
    if not allow_private_hosts and (host in _LOCAL_HOST_NAMES or host.endswith(".local") or host.endswith(".internal")):
        raise ValueError("基於 SSRF 安全原則，非管理員自訂外部 AI 引擎禁止指向本機或內網位址。")

    # 若主機本身為標準 IP 字面值，直接驗證網段（先剝除 IPv6 %zone）
    clean_ip_host = host.split("%", 1)[0]
    try:
        ip_obj = ipaddress.ip_address(clean_ip_host)
        if _is_forbidden_ip(ip_obj, allow_private=allow_private_hosts):
            raise ValueError("基於 SSRF 安全原則，禁止連線至此受保護或內網 IP 位址。")
        return
    except ValueError as exc:
        if "SSRF" in str(exc):
            raise

    # 攔截非標準混淆 IP 寫法（十進位整數如 2852039166、十六進位 0x7f000001、八進位 0177.0.0.1、簡寫 127.1）
    if _NUMERIC_IP_OBFUSCATION_RE.match(clean_ip_host):
        raise ValueError("基於 SSRF 安全原則，禁止使用十進位、十六進位、八進位或簡寫形式之非標準 IP 位址。")

    # 若為網域名稱，嘗試檢查 DNS 解析結果（若離線測試無法解析則放行給後續 httpx 處理）
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
        for info in infos:
            ip_str = str(info[4][0]).split("%", 1)[0]
            try:
                ip_obj = ipaddress.ip_address(ip_str)
            except ValueError:
                continue
            if _is_forbidden_ip(ip_obj, allow_private=allow_private_hosts):
                raise ValueError("基於 SSRF 安全原則，目標網域解析至受保護或內網位址，已拒絕連線。")
    except OSError:
        pass

VISION_SYSTEM_PROMPT = r"""You are a precision document-to-HTML layout & OCR reconstruction engine.
Your job is to faithfully convert the provided document page image into clean, self-contained semantic HTML so our backend can rebuild it into an editable Microsoft Word (.docx) document with native Word tables and native Word math equations.

Strict rules:
1. Output ONLY valid HTML body fragments (NO markdown code fences, NO explanations, NO <html>/<head>/<body> wrapper).
2. Preserve EVERY SINGLE character, number, punctuation mark, and original language EXACTLY (keep Traditional Chinese as Traditional Chinese, Simplified as Simplified, English as English — NEVER translate or convert variants).
3. Line breaks & indentation (CRITICAL):
   - NEVER use `&nbsp;` for indentation and NEVER rely on raw newlines inside `<p>` for line breaks!
   - **DISTINGUISH soft line-wraps from intentional line breaks**:
     * When a prose sentence or long set/formula simply wraps onto the next line because it reached the right page margin (e.g. `(Write down 'Nil' if there isn't` + `any maximal element.)` or a hyphenated word `coun-` + `terexample.` or a long set `B = P(A) - {...,` + `{b, c, d}, ...}`), **MERGE it into ONE single continuous `<p>`** and remove the end-of-line hyphen (`counterexample.`).
     * ONLY start a NEW `<p style="margin-left: ...pt">` when a line **intentionally starts a new item, equation, rule, or paragraph** (such as `a_1 = 4,`, `a_2 = 12,`, `10 ∈ A.`, `If x ∈ A, then x + 8 ∈ A.`, `(a)`, `(b)`, or `For each bound that does not exist, write 'Nil'.`).
   - Use `style="margin-top: ...pt; margin-bottom: ...pt"` when there is noticeable vertical spacing between questions or sections.
   - For custom numbered questions or sub-parts like `1. (15 points) ...`, `2. (15 points) (a) ...`, `(b) ...`, `ILO1. ...`, prefer explicit `<p style="margin-left: ...pt">` preserving the exact original label rather than `<ol>` (so Word never alters or duplicates custom labels!). Use `<ul><li>` for bullet lists (`•`).
4. Math formulas & variables (CRITICAL — converted to real Microsoft Word native equations!):
   - Wrap ONLY mathematical variables, superscripts, subscripts, and formulas in `<math>...</math>` using standard LaTeX — **keep surrounding English/Chinese prose OUTSIDE `<math>`** (e.g. write `<math>a_n = \sum_{j=1}^{n-1} a_j + 6 - \min(2, n - 2)</math>, for all natural numbers <math>n \ge 3</math>.`, NOT putting `, for all natural numbers` inside `<math>`!).
   - Wrap EVERY standalone centered display equation in `<math display="block">...</math>` using standard LaTeX (e.g., `<math display="block">\sum_{j=1}^{n} (12j + 13)4^{j-1} = (4n + 3)4^n - 3,</math>`).
   - For ordinals in prose like `4th`, use `4<sup>th</sup>`.
5. Tables, boxes & visual hierarchy:
   - Forms, bordered sections, and grids: use `<table border="1">` with exact `colspan`, `rowspan`, and column width percentages (`style="width:28%"`, `style="width:72%"`).
   - Nested character/code boxes inside a cell (such as `C | C | I | T | 4 | 0 | 2 | 1`): use a nested `<table border="1"><tr><td>C</td><td>C</td>...</tr></table>` inside that `<td>`.
   - Shaded/colored cells or headers: set `style="background-color:#D9D9D9"` (matching the visual shade).
   - Standalone boxed callouts: use `<div style="border:1px solid #333">...</div>`.
   - Centered titles or headings: use `<h1 style="text-align:center">`, `<p style="text-align:center">`, `<strong>`, `<em>`, `<u>`.
6. Do NOT invent or summarize text. Omit decorative standalone page numbers at the very bottom margin unless part of a form table."""


@dataclass(frozen=True)
class LLMConfig:
    provider: str  # openai | gemini | anthropic
    base_url: str
    api_key: str
    model: str
    timeout_seconds: int = 90
    max_pages: int = 15


def resolve_llm_config(
    override: dict[str, Any] | None = None,
    *,
    allow_server_fallback: bool = True,
) -> LLMConfig:
    """合併請求端按需設定與伺服器動態預設值。

    安全原則：
    - allow_server_fallback=False（自填金鑰 BYOK 模式）時，絕不回退讀取伺服器密鑰。
    - allow_server_fallback=True 且未提供自訂金鑰時，不允許外部傳入任意 base_url 以防將伺服器 API Key 送往第三方主機。
    """
    rt = runtime_config.get()
    ov = override or {}
    ov_api_key = str(ov.get("api_key") or "").strip()
    ov_base_url = str(ov.get("base_url") or "").strip()
    ov_model = str(ov.get("model") or "").strip()
    ov_provider = str(ov.get("provider") or "").strip().lower()

    using_server_key = False
    if allow_server_fallback and not ov_api_key:
        using_server_key = True
        provider = ov_provider or rt.llm_provider or "openai"
        api_key = rt.llm_api_key
        model = ov_model or rt.llm_model
        # 使用伺服器 API Key 時僅允許使用管理端設定的 base_url（防金鑰外洩 SSRF），管理端預覽測試例外
        base_url = (ov_base_url if ov.get("_admin_override_url") else "") or rt.llm_base_url or DEFAULT_BASE_URLS.get(provider, "")
    else:
        provider = ov_provider or "openai"
        api_key = ov_api_key
        model = ov_model
        base_url = ov_base_url or DEFAULT_BASE_URLS.get(provider, "")

    if provider not in ("openai", "gemini", "anthropic"):
        raise ValueError(f"不支援的外部 LLM 協議：{provider}（支援 openai、gemini、anthropic）。")
    if not base_url:
        base_url = DEFAULT_BASE_URLS[provider]
    allow_private = bool(
        using_server_key
        or ov.get("_admin_override_url")
        or ov.get("_allow_private_url")
    )
    validate_llm_base_url(base_url, allow_private_hosts=allow_private)
    if not model:
        raise ValueError("尚未設定外部 LLM 模型名稱，請先點選右上角「AI 引擎」完成設定。")
    if len(model) > 120 or _UNSAFE_MODEL_RE.search(model):
        raise ValueError("外部 LLM 模型名稱含有不合法字元（禁止空白、換行、?、# 或路徑穿越片段）。")
    if _CTRL_HEADER_RE.search(api_key):
        raise ValueError("外部 LLM API Key 含有非法控制字元或換行符號。")
    # 允許本機 Ollama / LM Studio 不填 API Key；雲端端點則必須填寫 Key
    parsed_host = (urlparse(base_url).hostname or "").lower()
    is_local_host = parsed_host in ("127.0.0.1", "localhost", "::1", "host.docker.internal")
    if not api_key and not is_local_host:
        if using_server_key:
            raise ValueError("伺服器尚未配置預設 AI 視覺模型金鑰，請聯繫管理員或改由「AI 引擎」填入自己的 API Key。")
        raise ValueError("尚未設定外部 LLM API Key，請先點選右上角「AI 引擎」填入你的金鑰。")

    return LLMConfig(
        provider=provider,
        base_url=base_url.rstrip("/"),
        api_key=api_key,
        model=model,
        timeout_seconds=rt.llm_timeout_seconds,
        max_pages=rt.llm_max_pages,
    )


def _format_http_error(provider: str, status_code: int, body_text: str) -> str:
    snippet = (body_text or "").strip()[:240]
    if status_code in (401, 403):
        return f"外部 {provider} API 驗證失敗（HTTP {status_code}），請檢查 API Key 是否正確或具權限。"
    if status_code == 404:
        return f"找不到指定的模型或端點（HTTP 404），請檢查 Base URL 與 Model 名稱。{snippet}"
    if status_code == 429:
        return f"外部 {provider} API 觸發頻率限制或額度不足（HTTP 429），請稍後再試。"
    return f"外部 {provider} API 呼叫失敗（HTTP {status_code}）：{snippet}"


class _TransientLLMError(RuntimeError):
    """上游短暫限流或閘道錯誤（429/502/503/504），可安全進行有限次退避重試。"""

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


def _raise_for_llm_status(provider: str, status_code: int, body_text: str, headers: Any = None) -> None:
    if 300 <= status_code < 400:
        raise RuntimeError(f"外部 {provider} API 回傳重導向（HTTP {status_code}），基於 SSRF 安全原則已拒絕自動跳轉，請確認 Base URL。")
    if status_code < 400:
        return
    msg = _format_http_error(provider, status_code, body_text)
    if status_code in (429, 502, 503, 504):
        ra_raw = str((headers.get("retry-after") if headers else "") or "").strip()
        ra_val: float | None = None
        if ra_raw:
            try:
                ra_val = max(0.2, min(5.0, float(ra_raw)))
            except ValueError:
                ra_val = None
        raise _TransientLLMError(msg, retry_after=ra_val)
    raise RuntimeError(msg)


def _post_llm_json(
    provider: str,
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str],
    timeout_seconds: int,
) -> dict[str, Any]:
    """帶串流體積硬上限（4 MB）與禁止重導向之安全 HTTP JSON POST，杜絕惡意 BYOK 端點 OOM。"""
    with httpx.Client(timeout=timeout_seconds, follow_redirects=False) as client:
        use_stream = (
            getattr(type(client), "post", None) is _ORIG_HTTPX_POST
            and callable(getattr(client, "stream", None))
        )
        if use_stream:
            with client.stream("POST", url, json=payload, headers=headers) as resp:
                status_code = resp.status_code
                resp_headers = getattr(resp, "headers", {}) or {}
                chunks = bytearray()
                for chunk in resp.iter_bytes():
                    chunks.extend(chunk)
                    if len(chunks) > MAX_LLM_RESPONSE_BYTES:
                        raise RuntimeError(
                            f"外部 {provider} API 回應內容超過安全上限（{MAX_LLM_RESPONSE_BYTES // (1024 * 1024)} MB），已中止連線以保護伺服器記憶體。"
                        )
                body_text = chunks.decode("utf-8", errors="replace")
            _raise_for_llm_status(provider, status_code, body_text, resp_headers)
            try:
                parsed = json.loads(body_text)
            except json.JSONDecodeError:
                raise RuntimeError(f"外部 {provider} API 未回傳有效的 JSON 回應，請確認 Base URL 是否正確。")
        else:
            resp = client.post(url, json=payload, headers=headers)
            body_text = getattr(resp, "text", "") or ""
            if len(body_text.encode("utf-8", errors="ignore")) > MAX_LLM_RESPONSE_BYTES:
                raise RuntimeError(
                    f"外部 {provider} API 回應內容超過安全上限（{MAX_LLM_RESPONSE_BYTES // (1024 * 1024)} MB），已中止連線以保護伺服器記憶體。"
                )
            _raise_for_llm_status(provider, resp.status_code, body_text, getattr(resp, "headers", {}) or {})
            try:
                parsed = resp.json()
            except Exception:
                raise RuntimeError(f"外部 {provider} API 未回傳有效的 JSON 回應，請確認 Base URL 是否正確。")

    if not isinstance(parsed, dict):
        raise RuntimeError(f"外部 {provider} API 回傳格式異常（預期 JSON 物件）。")
    return parsed


def _call_openai_compat(cfg: LLMConfig, user_text: str, image_b64: str | None = None, mime: str = "image/jpeg") -> str:
    url = cfg.base_url
    if not url.endswith("/chat/completions"):
        url = f"{url}/chat/completions"

    content: Any
    if image_b64:
        content = [
            {"type": "text", "text": user_text},
            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{image_b64}", "detail": "high"}},
        ]
    else:
        content = user_text

    payload = {
        "model": cfg.model,
        "temperature": 0.1,
        "max_tokens": 8192,
        "messages": [
            {"role": "system", "content": VISION_SYSTEM_PROMPT if image_b64 else "Reply concisely with OK."},
            {"role": "user", "content": content},
        ],
    }
    headers = {"Content-Type": "application/json"}
    if cfg.api_key:
        headers["Authorization"] = f"Bearer {cfg.api_key}"

    data = _post_llm_json("OpenAI 相容", url, payload, headers, cfg.timeout_seconds)
    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError("外部 LLM 回傳空白結果（choices 為空）。")
    msg = choices[0].get("message") or {}
    out = msg.get("content")
    if isinstance(out, list):
        out = "".join(part.get("text", "") for part in out if isinstance(part, dict))
    return str(out or "").strip()


def _call_gemini_native(cfg: LLMConfig, user_text: str, image_b64: str | None = None, mime: str = "image/jpeg") -> str:
    base = cfg.base_url
    if ":generateContent" in base:
        url = base
    else:
        model_path = cfg.model if cfg.model.startswith("models/") else f"models/{cfg.model}"
        url = f"{base}/{model_path}:generateContent"

    parts: list[dict[str, Any]] = [{"text": user_text}]
    if image_b64:
        parts.append({"inline_data": {"mime_type": mime, "data": image_b64}})

    payload: dict[str, Any] = {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {"temperature": 0.1, "maxOutputTokens": 8192},
    }
    if image_b64:
        payload["systemInstruction"] = {"parts": [{"text": VISION_SYSTEM_PROMPT}]}

    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": cfg.api_key,
    }
    data = _post_llm_json("Gemini", url, payload, headers, cfg.timeout_seconds)
    cands = data.get("candidates") or []
    if not cands:
        raise RuntimeError("Gemini 回傳空白結果（可能觸發安全過濾或模型無回應）。")
    res_parts = (cands[0].get("content") or {}).get("parts") or []
    return "".join(str(p.get("text") or "") for p in res_parts).strip()


def _call_anthropic_native(cfg: LLMConfig, user_text: str, image_b64: str | None = None, mime: str = "image/jpeg") -> str:
    url = cfg.base_url
    if not url.endswith("/messages"):
        url = f"{url}/v1/messages" if not url.endswith("/v1") else f"{url}/messages"

    content: list[dict[str, Any]] = []
    if image_b64:
        content.append(
            {
                "type": "image",
                "source": {"type": "base64", "media_type": mime, "data": image_b64},
            }
        )
    content.append({"type": "text", "text": user_text})

    payload: dict[str, Any] = {
        "model": cfg.model,
        "max_tokens": 8192,
        "messages": [{"role": "user", "content": content}],
    }
    if image_b64:
        payload["system"] = VISION_SYSTEM_PROMPT

    headers = {
        "Content-Type": "application/json",
        "x-api-key": cfg.api_key,
        "anthropic-version": "2023-06-01",
    }
    data = _post_llm_json("Anthropic Claude", url, payload, headers, cfg.timeout_seconds)
    blocks = data.get("content") or []
    texts = [str(b.get("text") or "") for b in blocks if isinstance(b, dict) and b.get("type") == "text"]
    return "".join(texts).strip()


def call_vision_llm(
    cfg: LLMConfig,
    user_text: str,
    image_bytes: bytes | None = None,
    mime: str = "image/jpeg",
    *,
    job: Any = None,
    max_retries: int = 2,
) -> str:
    """呼叫外部 Vision LLM，對短暫 429/502/503/504 或網路瞬斷自動執行最多 2 次可中止退避重試。"""
    from app.queue_manager import JobCancelledError

    img_b64 = base64.b64encode(image_bytes).decode("ascii") if image_bytes else None
    attempts = max(1, int(max_retries) + 1)

    for attempt in range(attempts):
        if job is not None and job.is_cancelled():
            raise JobCancelledError("任務已手動中止。")
        try:
            if cfg.provider == "openai":
                return _call_openai_compat(cfg, user_text, img_b64, mime=mime)
            if cfg.provider == "gemini":
                return _call_gemini_native(cfg, user_text, img_b64, mime=mime)
            if cfg.provider == "anthropic":
                return _call_anthropic_native(cfg, user_text, img_b64, mime=mime)
            raise ValueError(f"不支援的協議：{cfg.provider}")
        except _TransientLLMError as exc:
            if attempt + 1 >= attempts:
                raise RuntimeError(str(exc)) from exc
            wait_sec = exc.retry_after if exc.retry_after is not None else min(4.0, 1.2 * (2 ** attempt))
            if job is not None:
                job.progress_detail = f"外部 AI 暫時限流，{wait_sec:.1f} 秒後自動重試（第 {attempt + 2}/{attempts} 次）…"
                if job.cancel_event.wait(timeout=wait_sec):
                    raise JobCancelledError("任務已手動中止。")
            else:
                time.sleep(wait_sec)
        except httpx.TimeoutException as exc:
            if attempt + 1 >= attempts:
                raise RuntimeError(
                    f"外部 LLM 呼叫超過 {cfg.timeout_seconds} 秒逾時，請檢查網路連線或改用回應較快的視覺模型。"
                ) from exc
            wait_sec = min(3.0, 1.0 * (attempt + 1))
            if job is not None and job.cancel_event.wait(timeout=wait_sec):
                raise JobCancelledError("任務已手動中止。")
        except httpx.RequestError as exc:
            if attempt + 1 >= attempts:
                p = urlparse(cfg.base_url)
                safe_endpoint = f"{p.scheme}://{p.netloc}" if p.scheme and p.netloc else "外部端點"
                raise RuntimeError(f"無法連線至外部 LLM 端點（{safe_endpoint}）：{type(exc).__name__}") from exc
            wait_sec = min(3.0, 1.0 * (attempt + 1))
            if job is not None and job.cancel_event.wait(timeout=wait_sec):
                raise JobCancelledError("任務已手動中止。")
    raise RuntimeError("外部 LLM 呼叫重試次數已用盡。")


def test_llm_connection(
    override: dict[str, Any] | None = None,
    *,
    allow_server_fallback: bool = True,
) -> dict[str, Any]:
    cfg = resolve_llm_config(override, allow_server_fallback=allow_server_fallback)
    t0 = time.time()
    reply = call_vision_llm(cfg, "Please reply with the single word OK.", image_bytes=None)
    latency_ms = int((time.time() - t0) * 1000)
    return {
        "ok": True,
        "provider": cfg.provider,
        "model": cfg.model,
        "latency_ms": latency_ms,
        "sample_reply": reply[:60],
    }


def _compute_safe_vision_dpi(page_w_pt: float, page_h_pt: float, *, target_dpi: int = 170, max_edge_px: int = 1850) -> int:
    """依 PDF 頁面物理尺寸計算 1C1G 安全渲染 DPI，避免超大工程圖紙渲染數億像素撐爆 RAM。"""
    longest_in = max(0.5, max(float(page_w_pt), float(page_h_pt)) / 72.0)
    capped_dpi = int(max_edge_px / longest_in)
    return max(36, min(target_dpi, capped_dpi))


def _encode_pil_for_vision(img: Any, max_dim: int = 1650, quality: int = 86) -> bytes:
    from PIL import Image, ImageOps

    if Image.MAX_IMAGE_PIXELS is None or Image.MAX_IMAGE_PIXELS > 80_000_000:
        Image.MAX_IMAGE_PIXELS = 80_000_000

    rgb = ImageOps.exif_transpose(img)
    owned_imgs: list[Any] = []
    if rgb is not img:
        owned_imgs.append(rgb)
    try:
        if rgb.mode in ("RGBA", "LA", "PA") or (rgb.mode == "P" and "transparency" in rgb.info):
            rgba = rgb.convert("RGBA")
            bg = Image.new("RGB", rgba.size, (255, 255, 255))
            bg.paste(rgba, mask=rgba.split()[3])
            rgba.close()
            rgb = bg
            owned_imgs.append(rgb)
        elif rgb.mode != "RGB":
            rgb = rgb.convert("RGB")
            owned_imgs.append(rgb)
        if max(rgb.size) > max_dim:
            thumb = rgb.copy()
            thumb.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
            rgb = thumb
            owned_imgs.append(rgb)
        buf = io.BytesIO()
        rgb.save(buf, format="JPEG", quality=quality, optimize=True)
        return buf.getvalue()
    finally:
        for tmp in owned_imgs:
            try:
                tmp.close()
            except Exception:
                pass


def convert_pdf_to_docx_via_llm(
    src: Path,
    dst: Path,
    llm_override: dict[str, Any] | None = None,
    *,
    allow_server_fallback: bool = True,
    job: Any = None,
) -> tuple[str, str]:
    """逐頁以 Vision LLM 還原複雜框線、巢狀表格、數學公式與 OCR，支援逐頁進度與即時中止省 Token。"""
    import pymupdf
    from docx import Document as DocxDocument
    from PIL import Image

    from app.converters.html_docx import append_html_to_docx
    from app.converters.pdf_word import _set_docx_cjk_defaults, analyze_page_quality
    from app.queue_manager import JobCancelledError

    cfg = resolve_llm_config(llm_override, allow_server_fallback=allow_server_fallback)
    try:
        pdf = pymupdf.open(str(src))
    except (pymupdf.FileDataError, RuntimeError, ValueError, OSError):
        raise ValueError("無法開啟此 PDF，檔案可能已損毀或格式不完整。")
    if pdf.needs_pass:
        pdf.close()
        raise ValueError("此 PDF 已受密碼保護，請先至「PDF 工具箱 → 解除密碼」移除密碼後再進行 AI 視覺還原。")
    try:
        total = len(pdf)
        if total == 0:
            raise ValueError("PDF 檔案沒有任何頁面。")
        if total > cfg.max_pages:
            raise ValueError(
                f"此 PDF 共 {total} 頁，超過外部 AI 視覺模式單次上限（{cfg.max_pages} 頁，可在 .env 的 LLM_MAX_PAGES 調整），以避免消耗過多 Token。"
            )

        out_doc = DocxDocument()
        _set_docx_cjk_defaults(out_doc)

        for idx in range(total):
            if job is not None and job.is_cancelled():
                raise JobCancelledError("任務已手動中止，已立即停止後續頁面 AI 呼叫。")
            if job is not None:
                job.progress_pct = min(94, max(5, int((idx / max(1, total)) * 90) + 5))
                job.progress_detail = f"AI 視覺正在還原第 {idx + 1} / {total} 頁…"

            page = pdf[idx]
            safe_dpi = _compute_safe_vision_dpi(page.rect.width, page.rect.height)
            pix = page.get_pixmap(dpi=safe_dpi, alpha=False)
            pil_img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            try:
                img_bytes = _encode_pil_for_vision(pil_img, max_dim=1650, quality=86)
            finally:
                pil_img.close()
            pix = None

            quality_state, _ = analyze_page_quality(page)
            ref_hint = ""
            if quality_state == "clean":
                raw_ref = (page.get_text("text") or "").strip()
                if raw_ref:
                    ref_hint = (
                        "\n\n[Optional raw PDF text layer for spelling/number cross-checking ONLY — "
                        "ALWAYS follow the image for layout, borders, nested tables, shading, superscripts/subscripts, and math symbols]:\n"
                        + raw_ref[:3500]
                    )

            prompt = (
                f"Reconstruct page {idx + 1} of {total} into clean semantic HTML following all layout, border, nested table, shading, list, and math rules."
                + ref_hint
            )
            html_out = call_vision_llm(cfg, prompt, image_bytes=img_bytes, mime="image/jpeg", job=job)

            if idx > 0:
                out_doc.add_page_break()
            append_html_to_docx(out_doc, html_out)
            if job is not None:
                job.progress_pct = min(98, max(10, int(((idx + 1) / max(1, total)) * 95)))

        out_doc.save(str(dst))
        return (
            f"外部 AI 視覺還原（{cfg.provider} / {cfg.model}）",
            f"共 {total} 頁已完成框線、表格、公式與高精度 OCR 還原",
        )
    finally:
        pdf.close()


def convert_image_to_docx_via_llm(
    src: Path,
    dst: Path,
    llm_override: dict[str, Any] | None = None,
    *,
    allow_server_fallback: bool = True,
    job: Any = None,
) -> tuple[str, str]:
    """將照片（含 Apple HEIC/JPG/PNG 等）透過外部 Vision LLM 直接 OCR 並還原排版為可編輯 Word。"""
    from docx import Document as DocxDocument
    from PIL import Image, UnidentifiedImageError

    from app.converters.html_docx import append_html_to_docx
    from app.converters.pdf_word import _set_docx_cjk_defaults
    from app.queue_manager import JobCancelledError

    if Image.MAX_IMAGE_PIXELS is None or Image.MAX_IMAGE_PIXELS > 80_000_000:
        Image.MAX_IMAGE_PIXELS = 80_000_000

    if job is not None and job.is_cancelled():
        raise JobCancelledError("任務已手動中止。")

    cfg = resolve_llm_config(llm_override, allow_server_fallback=allow_server_fallback)
    try:
        import pillow_heif

        pillow_heif.register_heif_opener()
    except Exception:
        pass

    try:
        with Image.open(src) as img:
            img.load()
            img_bytes = _encode_pil_for_vision(img, max_dim=1700, quality=88)
    except Image.DecompressionBombError:
        raise ValueError("圖片總像素超過安全上限（8,000 萬像素），為保護伺服器記憶體已中止處理。")
    except (UnidentifiedImageError, OSError):
        raise ValueError("圖片檔案可能已損毀、截斷或格式不正確，無法進行 AI 視覺辨識。")

    if job is not None:
        job.progress_pct = 25
        job.progress_detail = "正在呼叫外部 AI 視覺模型辨識圖片排版…"

    prompt = (
        "Perform high-accuracy OCR and layout reconstruction on this image into clean semantic HTML "
        "(preserving all boxes, tables, shading, lists, headings, formulas, and original language)."
    )
    html_out = call_vision_llm(cfg, prompt, image_bytes=img_bytes, mime="image/jpeg", job=job)

    out_doc = DocxDocument()
    _set_docx_cjk_defaults(out_doc)
    append_html_to_docx(out_doc, html_out)
    out_doc.save(str(dst))
    return (
        f"外部 AI 視覺 OCR（{cfg.provider} / {cfg.model}）",
        "已將圖片內容與版面結構還原為可編輯 Word 文件",
    )
