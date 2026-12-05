"""Stage 41 PDF 書目中繼資料編輯與純 JS 斷行修復／全半形／去重排序／Data-URI 測試。"""
from __future__ import annotations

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


def test_stage41_pdf_edit_metadata_unicode():
    from app.main import app

    doc = fitz.open()
    doc.new_page().insert_text((72, 90), "Quarterly Report Body")
    pdf_bytes = doc.tobytes()
    doc.close()

    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"username": "owner_admin", "password": "OwnerSecret123!"}).status_code == 200
        res = client.post(
            "/api/pdf-tools",
            files={"files": ("report.pdf", pdf_bytes, "application/pdf")},
            data={
                "tool": "edit_meta",
                "meta_title": "2026 年度財報",
                "meta_author": "輕匣團隊",
                "meta_subject": "營運總結",
                "meta_keywords": "財報, LiteBox, 1C1G",
            },
        )
        assert res.status_code == 202, res.text
        jid = res.json()["job"]["id"]
        deadline = time.time() + 15.0
        jd = None
        while time.time() < deadline:
            jd = client.get(f"/api/jobs/{jid}").json()["job"]
            if jd["status"] in ("done", "error"):
                break
            time.sleep(0.1)
        assert jd and jd["status"] == "done", jd

        dl = client.get(f"/api/jobs/{jid}/download")
        assert dl.status_code == 200
        out = fitz.open(stream=dl.content, filetype="pdf")
        try:
            meta = out.metadata or {}
            assert meta.get("title") == "2026 年度財報"
            assert meta.get("author") == "輕匣團隊"
            assert meta.get("subject") == "營運總結"
            assert "LiteBox" in (meta.get("keywords") or "")
            assert "Quarterly Report Body" in out[0].get_text("text")
        finally:
            out.close()


def test_stage41_client_text_clean_and_data_uri_in_jsc():
    if not JSC_BIN.is_file():
        pytest.skip("macOS JavaScriptCore (jsc) unavailable")

    with tempfile.TemporaryDirectory(prefix="lb_stage41_") as td:
        tdir = Path(td)
        shutil.copy2(STATIC_DIR / "text-tools.js", tdir / "text-tools.js")
        driver = tdir / "driver.mjs"
        driver.write_text(
            """
import {
  smartJoinPdfLineBreaks,
  convertFullHalfWidth,
  cleanAndSortLines,
  parseDataUriMeta,
} from "./text-tools.js";

// 1. PDF 斷行修復：中文無縫接合 + 英文連字號癒合 + 保留段落與清單
const pdfRaw = "這是一段從 PDF\\n複製出來被意外\\n斷行的中文。\\n\\nThis is a coun-\\nterexample line.\\n- 項目一\\n- 項目二";
const joined = smartJoinPdfLineBreaks(pdfRaw);
if (!joined.includes("這是一段從 PDF 複製出來被意外斷行的中文。")) {
  throw new Error("CJK join failed: " + joined);
}
if (!joined.includes("This is a counterexample line.")) {
  throw new Error("English hyphen join failed: " + joined);
}
if (!joined.includes("- 項目一\\n\\n- 項目二")) {
  throw new Error("List preservation failed: " + joined);
}

// 2. 全半形轉換
if (convertFullHalfWidth("ＡＢＣ　１２３！", "toHalf") !== "ABC 123!") {
  throw new Error("toHalf failed");
}
if (convertFullHalfWidth("ABC123", "toFull") !== "ＡＢＣ１２３") {
  throw new Error("toFull failed");
}

// 3. 去重排序
const cs = cleanAndSortLines("  banana \\napple\\nbanana\\n\\ncherry", { dedupe: true, sort: "asc" });
if (cs.output !== "apple\\nbanana\\ncherry" || cs.removedCount !== 1) {
  throw new Error("cleanAndSortLines failed: " + JSON.stringify(cs));
}

// 4. Data-URI 解析
const du = parseDataUriMeta("data:image/png;base64,iVBORw0KGgo=");
if (du.mime !== "image/png" || du.ext !== "png" || !du.isBase64 || du.byteEstimate !== 8) {
  throw new Error("parseDataUriMeta failed: " + JSON.stringify(du));
}

print(JSON.stringify({ ok: true, removed: cs.removedCount, duBytes: du.byteEstimate }));
""",
            encoding="utf-8",
        )
        proc = subprocess.run([str(JSC_BIN), "-m", str(driver)], capture_output=True, text=True, timeout=15)
        assert proc.returncode == 0, f"JSC 失敗：{proc.stdout}\n{proc.stderr}"
        data = json.loads(proc.stdout.strip().splitlines()[-1])
        assert data["ok"] is True
