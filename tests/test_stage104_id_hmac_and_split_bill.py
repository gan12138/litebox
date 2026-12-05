"""Stage 104 回歸測試：#57 純 JS SHA-256/HMAC-SHA256 與 UUID v7/v4/ULID/NanoID ＋ #58 多人旅遊最小轉帳路徑分帳結算（98 項專精工具）。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import subprocess
import tempfile
from pathlib import Path

import pytest

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
JSC_BIN = Path(
    "/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc"
)


def _run_jsc_module(js_code: str) -> dict:
    if not JSC_BIN.is_file():
        pytest.skip("macOS JavaScriptCore (jsc) unavailable")
    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".mjs", dir=STATIC_DIR, encoding="utf-8", delete=True
    ) as tmp:
        tmp.write(js_code)
        tmp.flush()
        proc = subprocess.run(
            [str(JSC_BIN), "-m", Path(tmp.name).name],
            cwd=str(STATIC_DIR),
            capture_output=True,
            text=True,
            timeout=15,
        )
    assert proc.returncode == 0, f"JSC failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    return json.loads(proc.stdout.strip())


def test_stage104_pure_sha256_and_hmac_match_python_stdlib_and_rfc4231() -> None:
    """純 JS FIPS 180-4 SHA-256 與 RFC 2104 HMAC-SHA256 須與 Python hashlib/hmac 100% 一致（含邊界長度、UTF-8 與 >64B 金鑰）。"""
    sha_cases = [
        "",
        "abc",
        "a" * 55,
        "a" * 56,
        "a" * 64,
        "輕匣 LiteBox 離線安全簽章測試 2026!",
    ]
    hmac_cases = [
        ("Jefe", "what do ya want for nothing?"),  # RFC 4231 Test Case 2
        ("litebox_secret_key", '{"event":"paid","amount":1200}'),
        ("k" * 131, "Test Using Larger Than Block-Size Key - Hash Key First"),  # > 64 bytes key
        ("中文密鑰🔑", "繁體中文訊息內容"),
        ("", ""),
    ]
    js = f"""
import {{ sha256BytesPure, computeHmacSha256Pure }} from "./text-tools.js";

const toHex = (u8) => [...u8].map((b) => b.toString(16).padStart(2, "0")).join("");
const shaInputs = {json.dumps(sha_cases, ensure_ascii=False)};
const hmacInputs = {json.dumps(hmac_cases, ensure_ascii=False)};

const shaResults = shaInputs.map((s) => toHex(sha256BytesPure(s)));
const hmacResults = hmacInputs.map(([k, m]) => {{
  const r = computeHmacSha256Pure(k, m);
  return {{ hex: r.hex, base64: r.base64 }};
}});
print(JSON.stringify({{ shaResults, hmacResults }}));
"""
    res = _run_jsc_module(js)

    for text, got_hex in zip(sha_cases, res["shaResults"]):
        expected = hashlib.sha256(text.encode("utf-8")).hexdigest()
        assert got_hex == expected, f"SHA-256 mismatch for {text!r}"

    for (key, msg), got in zip(hmac_cases, res["hmacResults"]):
        digest = hmac.new(key.encode("utf-8"), msg.encode("utf-8"), hashlib.sha256).digest()
        assert got["hex"] == digest.hex(), f"HMAC hex mismatch for key={key!r}"
        assert got["base64"] == base64.b64encode(digest).decode("ascii")


def test_stage104_uuid_v7_v4_ulid_and_nanoid_formats_and_monotonicity() -> None:
    """驗證 RFC 9562 UUID v7 時間可排序性與 version/variant 位元、UUID v4、ULID 與 NanoID 格式。"""
    js = r"""
import {
  generateUuidV7,
  generateUuidV4,
  generateUlid,
  generateNanoId,
} from "./text-tools.js";

const v7Early = generateUuidV7(1700000000000);
const v7Late = generateUuidV7(1700000005000);
const v4 = generateUuidV4();
const ulidEarly = generateUlid(1700000000000);
const ulidLate = generateUlid(1700000005000);
const nano21 = generateNanoId(21);
const nanoClampedMin = generateNanoId(2);
const nanoClampedMax = generateNanoId(999);

print(JSON.stringify({
  v7Early, v7Late, v4, ulidEarly, ulidLate, nano21, nanoClampedMin, nanoClampedMax,
}));
"""
    res = _run_jsc_module(js)

    uuid_re = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
    assert uuid_re.match(res["v7Early"])
    assert uuid_re.match(res["v7Late"])
    assert res["v7Early"][14] == "7" and res["v7Early"][19] in "89ab"
    assert res["v7Late"][14] == "7" and res["v7Late"][19] in "89ab"
    assert res["v7Early"] < res["v7Late"]

    assert uuid_re.match(res["v4"])
    assert res["v4"][14] == "4" and res["v4"][19] in "89ab"

    ulid_re = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")
    assert ulid_re.match(res["ulidEarly"])
    assert ulid_re.match(res["ulidLate"])
    assert res["ulidEarly"] < res["ulidLate"]

    nano_re = re.compile(r"^[0-9A-Za-z_-]+$")
    assert len(res["nano21"]) == 21 and nano_re.match(res["nano21"])
    assert len(res["nanoClampedMin"]) == 8
    assert len(res["nanoClampedMax"]) == 64


def test_stage104_split_bill_settlement_conservation_and_service_fee() -> None:
    """驗證多人分帳解析（含同人多筆合併、10% 服務費）、最小轉帳數 <= N-1 與結清帳目守恆。"""
    js = r"""
import { parseSplitBillLines, computeMinSettlementTransfers } from "./text-tools.js";

const raw = [
  "# 台中兩日遊",
  "小明 | NT$1,800 | 民宿",
  "小明, 600, 油錢",
  "小華\t1200\t晚餐",
  "小美 | 0 | 搭便車",
  "阿傑 | 400 | 飲料",
].join("\n");

const recs = parseSplitBillLines(raw);
const settled = computeMinSettlementTransfers(recs, { serviceFeePct: 10 });
const equalSettled = computeMinSettlementTransfers(
  [{ name: "A", amount: 500 }, { name: "B", amount: 500 }],
  { serviceFeePct: 0 }
);

print(JSON.stringify({ recsCount: recs.length, settled, equalSettled }));
"""
    res = _run_jsc_module(js)
    assert res["recsCount"] == 5

    s = res["settled"]
    assert s["peopleCount"] == 4
    # 原始合計 1800 + 600 + 1200 + 0 + 400 = 4000，含 10% 服務費 = 4400，每人 1100
    assert s["totalAmount"] == 4400
    assert s["perPerson"] == 1100
    assert len(s["transfers"]) <= s["peopleCount"] - 1

    # 套用所有轉帳後，每個人最終實際支出都應等於 perPerson（1100）
    paid_after = {b["name"]: b["paid"] for b in s["balances"]}
    for t in s["transfers"]:
        assert t["amount"] > 0
        paid_after[t["from"]] += t["amount"]
        paid_after[t["to"]] -= t["amount"]
    for name, final_paid in paid_after.items():
        assert abs(final_paid - s["perPerson"]) < 0.02, f"{name} unsettled: {final_paid}"

    assert res["equalSettled"]["transfers"] == []


def test_stage104_reaches_98_specialized_tools_parity() -> None:
    tb_js = (STATIC_DIR / "toolbox.js").read_text(encoding="utf-8")
    tabs = set(re.findall(r'data-tb="([a-z0-9-]+)"', tb_js))
    panes = set(re.findall(r'data-tb-pane="([a-z0-9-]+)"', tb_js))
    assert len(tabs) >= 58
    assert tabs == panes
    assert "id-hmac" in tabs and "split-bill" in tabs
