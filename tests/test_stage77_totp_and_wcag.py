"""Stage 77 回歸測試：#41 離線 RFC 6238 TOTP 2FA 計算器（含官方測試向量）＋#42 WCAG 2.1 對比度／自動修色／CSS 漸層工坊。"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT / "static"


def _find_jsc() -> str:
    for candidate in (
        "/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc",
        shutil.which("jsc") or "",
    ):
        if candidate and Path(candidate).exists():
            return candidate
    pytest.skip("JavaScriptCore (jsc) 不可用")
    raise RuntimeError("unreachable")


def _run_jsc_module(js_code: str) -> dict:
    jsc = _find_jsc()
    with tempfile.NamedTemporaryFile(
        mode="w",
        suffix=".mjs",
        dir=STATIC_DIR,
        encoding="utf-8",
        delete=True,
    ) as tmp:
        tmp.write(js_code)
        tmp.flush()
        proc = subprocess.run(
            [jsc, "-m", Path(tmp.name).name],
            capture_output=True,
            text=True,
            timeout=20,
            cwd=str(STATIC_DIR),
        )
        assert proc.returncode == 0, f"jsc 執行失敗:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        lines = [ln for ln in proc.stdout.strip().splitlines() if ln.strip()]
        assert lines, f"jsc 無輸出:\nSTDERR:\n{proc.stderr}"
        return json.loads(lines[-1])


def test_totp_matches_rfc6238_appendix_b_official_sha1_vectors() -> None:
    """驗證純 JS HMAC-SHA1 TOTP 與 RFC 6238 Appendix B 全部 6 組官方 8 位數測試向量 100% 一致！"""
    # RFC 6238 SHA-1 secret = ASCII "12345678901234567890" -> Base32 "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
    vectors = [
        (59, "94287082"),
        (1111111109, "07081804"),
        (1111111111, "14050471"),
        (1234567890, "89005924"),
        (2000000000, "69279037"),
        (20000000000, "65353130"),
    ]
    js = f"""
import {{ computeTotp, decodeBase32, encodeBase32, parseOtpAuthUri }} from "./text-tools.js";

const secretB32 = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ";
const rawBytes = decodeBase32(secretB32);
const roundtrip = encodeBase32(rawBytes);

const vectors = {json.dumps(vectors)};
const results = vectors.map(([sec, expected]) => {{
  const r = computeTotp(secretB32, sec * 1000, {{ digits: 8, period: 30 }});
  return {{ sec, expected, got: r.code, remaining: r.remainingSec }};
}});

// 驗證 otpauth:// URI 解析（含空白與連字號密鑰、issuer、digits）
const uri = "otpauth://totp/GitHub:alice%40example.com?secret=GEZD-GNBV-GY3T-QOJQ-GEZD-GNBV-GY3T-QOJQ&issuer=GitHub&digits=8&period=30";
const uriRes = computeTotp(uri, 59 * 1000);

// 驗證非法字元與不支援類型錯誤提示
let badCharErr = "";
try {{ decodeBase32("INVALID0189"); }} catch (e) {{ badCharErr = String(e.message || e); }}
let hotpErr = "";
try {{ parseOtpAuthUri("otpauth://hotp/Test?secret=JBSWY3DPEHPK3PXP"); }} catch (e) {{ hotpErr = String(e.message || e); }}

print(JSON.stringify({{
  roundtrip,
  results,
  uriCode: uriRes.code,
  uriIssuer: uriRes.issuer,
  uriLabel: uriRes.label,
  badCharErr,
  hotpErr,
}}));
"""
    res = _run_jsc_module(js)
    assert res["roundtrip"] == "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
    for item in res["results"]:
        assert item["got"] == item["expected"], f"t={item['sec']}: expected {item['expected']}, got {item['got']}"
    assert res["uriCode"] == "94287082"
    assert res["uriIssuer"] == "GitHub"
    assert res["uriLabel"] == "GitHub:alice@example.com"
    assert "非法字元" in res["badCharErr"]
    assert "otpauth://totp" in res["hotpErr"]


def test_wcag_contrast_auto_fixer_and_css_gradient() -> None:
    js = r"""
import { computeWcagContrast, suggestAccessibleColor, buildCssGradient } from "./text-tools.js";

const bw = computeWcagContrast("#000000", "#ffffff");
const cobalt = computeWcagContrast("#1d4ed8", "#ffffff");
const weak = computeWcagContrast("#94a3b8", "#ffffff");
const fixedLightBg = suggestAccessibleColor("#94a3b8", "#ffffff", 4.5);
const fixedDarkBg = suggestAccessibleColor("#475569", "#0b1120", 4.5);
const alreadyOk = suggestAccessibleColor("#0f172a", "#ffffff", 4.5);
const linear = buildCssGradient("linear", 135, ["#1d4ed8", "#7c3aed"]);
const radial = buildCssGradient("radial", 90, ["#0f766e", "#0284c7", "#1d4ed8"]);

print(JSON.stringify({
  bw,
  cobalt,
  weak,
  fixedLightBg,
  fixedDarkBg,
  alreadyOk,
  linear,
  radial,
}));
"""
    res = _run_jsc_module(js)
    assert res["bw"]["ratio"] == 21.0
    assert res["bw"]["aaaNormal"] is True
    assert res["bw"]["grade"] == "AAA"
    assert res["cobalt"]["ratio"] >= 6.5 and res["cobalt"]["aaNormal"] is True
    assert res["weak"]["aaNormal"] is False and res["weak"]["grade"] == "未通過"
    assert res["fixedLightBg"]["changed"] is True and res["fixedLightBg"]["ratio"] >= 4.5
    assert res["fixedDarkBg"]["changed"] is True and res["fixedDarkBg"]["ratio"] >= 4.5
    assert res["alreadyOk"]["changed"] is False and res["alreadyOk"]["hex"] == "#0f172a"
    assert res["linear"]["css"] == "background: linear-gradient(135deg, #1d4ed8 0%, #7c3aed 100%);"
    assert res["radial"]["css"].startswith("background: radial-gradient(circle, #0f766e 0%, #0284c7 50%, #1d4ed8 100%);")


def test_stage77_reaches_74_specialized_tools_parity() -> None:
    tb_js = (STATIC_DIR / "toolbox.js").read_text(encoding="utf-8")
    tabs = set(re.findall(r'data-tb="([a-z0-9-]+)"', tb_js))
    panes = set(re.findall(r'data-tb-pane="([a-z0-9-]+)"', tb_js))
    assert len(tabs) == 42
    assert tabs == panes
    assert "totp-auth" in tabs and "color-wcag" in tabs
