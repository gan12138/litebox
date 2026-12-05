"""Stage 30 PDF 騎馬釘小冊子拼版、純文字提取與離線開發者工具（JWT/URL/Cron/Regex）測試。"""
from __future__ import annotations

import base64
import json
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import pytest

import fitz
from fastapi.testclient import TestClient

JSC_BIN = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc")
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


def _make_numbered_pdf(pages: int = 5) -> bytes:
    doc = fitz.open()
    for i in range(1, pages + 1):
        p = doc.new_page(width=595, height=842)
        p.insert_text((72, 120), f"BOOKLET_PAGE_{i}", fontsize=24)
    raw = doc.tobytes()
    doc.close()
    return raw


def test_stage30_pdf_booklet_and_flatten_text():
    """驗證騎馬釘小冊子補白成 4 的倍數並依 (M,1)(2,M-1)... 精確拼版，以及純文字逐頁提取。"""
    from app.main import app

    pdf_bytes = _make_numbered_pdf(5)

    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"username": "owner_admin", "password": "OwnerSecret123!"}).status_code == 200

        # 1. 騎馬釘小冊子（5 頁 → 補白至 8 頁 → 4 面橫向 A4）
        r1 = client.post(
            "/api/pdf-tools",
            files={"files": ("handbook.pdf", pdf_bytes, "application/pdf")},
            data={"tool": "booklet"},
        )
        assert r1.status_code == 202, r1.text
        jid1 = r1.json()["job"]["id"]

        deadline = time.time() + 15.0
        jd1 = None
        while time.time() < deadline:
            jd1 = client.get(f"/api/jobs/{jid1}").json()["job"]
            if jd1["status"] in ("done", "error"):
                break
            time.sleep(0.1)
        assert jd1 and jd1["status"] == "done", jd1
        assert "4 面" in (jd1.get("note") or "")

        dl1 = client.get(f"/api/jobs/{jid1}/download")
        assert dl1.status_code == 200
        out_doc = fitz.open(stream=dl1.content, filetype="pdf")
        try:
            assert len(out_doc) == 4
            # 每面均為橫向 A4
            for pg in out_doc:
                assert pg.rect.width > pg.rect.height
            # 5 頁補白至 8 頁配對：(None, 1), (2, None), (None, 3), (4, 5)
            assert "BOOKLET_PAGE_1" in out_doc[0].get_text("text")
            assert "BOOKLET_PAGE_2" in out_doc[1].get_text("text")
            assert "BOOKLET_PAGE_3" in out_doc[2].get_text("text")
            s3_txt = out_doc[3].get_text("text")
            assert "BOOKLET_PAGE_4" in s3_txt and "BOOKLET_PAGE_5" in s3_txt
        finally:
            out_doc.close()

        # 2. PDF 純文字提取（只取 1-3 頁）
        r2 = client.post(
            "/api/pdf-tools",
            files={"files": ("handbook.pdf", pdf_bytes, "application/pdf")},
            data={"tool": "flatten_text", "page_range": "1-3"},
        )
        assert r2.status_code == 202, r2.text
        jid2 = r2.json()["job"]["id"]
        deadline = time.time() + 15.0
        jd2 = None
        while time.time() < deadline:
            jd2 = client.get(f"/api/jobs/{jid2}").json()["job"]
            if jd2["status"] in ("done", "error"):
                break
            time.sleep(0.1)
        assert jd2 and jd2["status"] == "done", jd2
        assert jd2["target_ext"] == "txt"

        dl2 = client.get(f"/api/jobs/{jid2}/download")
        assert dl2.status_code == 200
        txt = dl2.content.decode("utf-8")
        assert "BOOKLET_PAGE_1" in txt and "BOOKLET_PAGE_3" in txt
        assert "BOOKLET_PAGE_4" not in txt


def test_stage30_client_devkit_jwt_url_cron_regex_in_jsc():
    """於 JavaScriptCore 驗證純 JS JWT（含繁中 UTF-8）、URL、Cron 繁中解釋與安全 Regex 測試器。"""
    if not JSC_BIN.is_file():
        pytest.skip("macOS JavaScriptCore (jsc) unavailable")

    def _b64u(obj: dict) -> str:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    sample_jwt = f"{_b64u({'alg': 'HS256', 'typ': 'JWT'})}.{_b64u({'sub': '輕匣測試', 'exp': 2000000000, 'iat': 1700000000})}.sig123"
    expired_jwt = f"{_b64u({'alg': 'HS256'})}.{_b64u({'sub': 'old', 'exp': 1000000000})}.sig"

    with tempfile.TemporaryDirectory(prefix="lb_stage30_") as td:
        tdir = Path(td)
        shutil.copy2(STATIC_DIR / "text-tools.js", tdir / "text-tools.js")
        driver = tdir / "driver.mjs"
        driver.write_text(
            f"""
import {{
  decodeJwtLocal,
  parseUrlQuery,
  explainCronZh,
  safeTestRegex,
}} from "./text-tools.js";

// 1. JWT UTF-8 + 過期判斷
const j1 = decodeJwtLocal({json.dumps(sample_jwt)}, 1800000000 * 1000);
if (j1.payload.sub !== "輕匣測試") throw new Error("JWT UTF-8 decode failed: " + j1.payload.sub);
if (j1.expired !== false) throw new Error("j1 should not be expired");

const j2 = decodeJwtLocal({json.dumps(expired_jwt)}, 1800000000 * 1000);
if (j2.expired !== true) throw new Error("j2 should be expired");

// 2. URL 查詢參數解析（含 URL-encoded 中文）
const u1 = parseUrlQuery("https://litebox.local/api/search?q=%E8%BC%95%E5%8C%A3&page=2#top");
if (u1.host !== "litebox.local" || u1.params.length !== 2 || u1.params[0].value !== "輕匣") {{
  throw new Error("URL parse failed: " + JSON.stringify(u1));
}}

// 3. Cron 繁中解釋器
const c1 = explainCronZh("*/5 * * * *");
if (!c1.summary.includes("5")) throw new Error("cron */5 failed: " + c1.summary);
const c2 = explainCronZh("0 9 * * 1-5");
if (!c2.summary.includes("09:00") || !c2.summary.includes("週一")) throw new Error("cron weekday failed: " + c2.summary);
let badCronCaught = false;
try {{ explainCronZh("99 * * * *"); }} catch {{ badCronCaught = true; }}
if (!badCronCaught) throw new Error("invalid cron should throw");

// 4. Regex 測試器（含零寬比對防無窮迴圈）
const r1 = safeTestRegex("\\\\b(\\\\d{{4}})-(\\\\d{{2}})-(\\\\d{{2}})\\\\b", "g", "A 2026-12-05 B 2027-01-15");
if (r1.count !== 2 || r1.matches[0].groups[0] !== "2026") throw new Error("regex failed: " + JSON.stringify(r1));
const rZero = safeTestRegex("a*", "g", "bbb");
if (rZero.count < 1) throw new Error("zero-width regex should not hang");

print(JSON.stringify({{ ok: true, sub: j1.payload.sub, cron: c2.summary, regexCount: r1.count }}));
""",
            encoding="utf-8",
        )
        proc = subprocess.run([str(JSC_BIN), "-m", str(driver)], capture_output=True, text=True, timeout=15)
        assert proc.returncode == 0, f"JSC 失敗：{proc.stdout}\n{proc.stderr}"
        data = json.loads(proc.stdout.strip().splitlines()[-1])
        assert data["ok"] is True
        assert data["sub"] == "輕匣測試"
        assert data["regexCount"] == 2
