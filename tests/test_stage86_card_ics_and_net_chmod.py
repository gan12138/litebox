"""Stage 86 回歸測試：突破 80 項專精工具里程碑（#45 電子名片 VCF / 行事曆 ICS＋#46 IPv4 CIDR / chmod / BigInt 進制）。"""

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


def test_vcard3_and_rfc5545_ics_builders() -> None:
    js = r"""
import { buildVcard3Text, buildIcsEventText } from "./text-tools.js";

const vcf = buildVcard3Text({
  fullName: "林輕匣",
  org: "輕匣, 研發部; 臺灣",
  title: "系統架構師",
  phone: "+886-900-111-222",
  email: "dev@litebox.tw",
  url: "https://litebox.tw",
});

const ics = buildIcsEventText({
  summary: "季度回顧, Q4; 總結",
  startLocal: "2026-12-05T10:00",
  endLocal: "2026-12-05T11:30",
  location: "臺北 101, 會議室 A",
  description: "第一項\n第二項",
  uid: "stage86-test@litebox",
  nowMs: Date.UTC(2026, 11, 5, 1, 0, 0),
});

let orderErr = "";
try {
  buildIcsEventText({ summary: "Bad", startLocal: "2026-12-05T12:00", endLocal: "2026-12-05T10:00" });
} catch (e) { orderErr = String(e.message || e); }

print(JSON.stringify({ vcf, ics, orderErr }));
"""
    res = _run_jsc_module(js)
    assert "BEGIN:VCARD\r\nVERSION:3.0\r\n" in res["vcf"]
    assert "FN;CHARSET=UTF-8:林輕匣\r\n" in res["vcf"]
    assert r"ORG;CHARSET=UTF-8:輕匣\, 研發部\; 臺灣" in res["vcf"]
    assert res["vcf"].endswith("END:VCARD\r\n")

    assert "BEGIN:VCALENDAR\r\nVERSION:2.0\r\n" in res["ics"]
    assert "DTSTART:20261205T100000\r\n" in res["ics"]
    assert "DTEND:20261205T113000\r\n" in res["ics"]
    assert r"SUMMARY:季度回顧\, Q4\; 總結" in res["ics"]
    assert r"DESCRIPTION:第一項\n第二項" in res["ics"]
    assert "不可早於開始時間" in res["orderErr"]


def test_ipv4_cidr_chmod_and_bigint_base_converter() -> None:
    js = r"""
import { calculateIpv4Cidr, computeChmodFromOctal, convertIntegerBases } from "./text-tools.js";

const c24 = calculateIpv4Cidr("192.168.1.42/24");
const c31 = calculateIpv4Cidr("10.0.0.4/31");
const c32 = calculateIpv4Cidr("169.254.169.254/32");
const cPub = calculateIpv4Cidr("8.8.8.8/28");
const m600 = computeChmodFromOctal("0600");
const m755 = computeChmodFromOctal("755");
// 超過 Number.MAX_SAFE_INTEGER (2^53 - 1) 的 128-bit 大數無損進制轉換
const big = convertIntegerBases("0xFFFFFFFFFFFFFFFF1234", 16);

let badCidr = "";
try { calculateIpv4Cidr("999.1.1.1/24"); } catch (e) { badCidr = String(e.message || e); }

print(JSON.stringify({ c24, c31, c32, cPub, m600, m755, big, badCidr }));
"""
    res = _run_jsc_module(js)
    assert res["c24"]["network"] == "192.168.1.0"
    assert res["c24"]["broadcast"] == "192.168.1.255"
    assert res["c24"]["mask"] == "255.255.255.0"
    assert res["c24"]["usableHosts"] == 254
    assert "RFC 1918" in res["c24"]["scope"]

    assert res["c31"]["usableHosts"] == 2 and res["c31"]["firstHost"] == "10.0.0.4" and res["c31"]["lastHost"] == "10.0.0.5"
    assert res["c32"]["usableHosts"] == 1 and "Link-Local" in res["c32"]["scope"]
    assert res["cPub"]["network"] == "8.8.8.0" and res["cPub"]["usableHosts"] == 14 and "公網" in res["cPub"]["scope"]

    assert res["m600"]["symbolic"] == "rw-------" and res["m600"]["command"] == "chmod 600"
    assert res["m755"]["symbolic"] == "rwxr-xr-x" and res["m755"]["padded"] == "0755"

    assert res["big"]["hex"] == "FFFFFFFFFFFFFFFF1234"
    assert res["big"]["dec"] == str(int("FFFFFFFFFFFFFFFF1234", 16))
    assert res["big"]["bitLength"] == 80
    assert "0 至 255" in res["badCidr"]


def test_stage86_milestone_80_specialized_tools_total() -> None:
    tb_js = (STATIC_DIR / "toolbox.js").read_text(encoding="utf-8")
    tabs = set(re.findall(r'data-tb="([a-z0-9-]+)"', tb_js))
    panes = set(re.findall(r'data-tb-pane="([a-z0-9-]+)"', tb_js))
    assert len(tabs) >= 46
    assert tabs == panes
    assert "card-ics" in tabs and "net-chmod" in tabs
