"""Stage 39 PDF 敏感字詞永久塗黑銷毀（apply_redactions）與瀏覽器端文字／金鑰個資脫敏測試。"""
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


def test_stage39_pdf_permanent_redaction_destroys_underlying_text():
    """驗證 redact_text 真正從 PDF 底層串流移除敏感詞與自動個資，且處理完抹除記憶體中 redact_terms。"""
    from app.main import app, job_queue

    doc = fitz.open()
    p = doc.new_page(width=595, height=842)
    p.insert_text((60, 80), "PUBLIC_SAFE_HEADER", fontsize=14)
    p.insert_text((60, 120), "Secret Code: ProjectApollo", fontsize=12)
    p.insert_text((60, 150), "Phone: 0912-345-678  Email: alice@example.com", fontsize=12)
    p.insert_text((60, 180), "TWID: A123456789", fontsize=12)
    pdf_bytes = doc.tobytes()
    doc.close()

    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"username": "owner_admin", "password": "OwnerSecret123!"}).status_code == 200
        res = client.post(
            "/api/pdf-tools",
            files={"files": ("sensitive.pdf", pdf_bytes, "application/pdf")},
            data={
                "tool": "redact_text",
                "redact_terms": "ProjectApollo",
                "redact_auto_pii": "true",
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
        assert "永久銷毀" in (jd.get("note") or "")

        # 驗證記憶體中敏感關鍵字已立即抹除
        rec = job_queue.get_job(jid)
        assert rec is not None and "redact_terms" not in (rec.options or {})

        # 下載並驗證底層文字已徹底消失（無法複製還原），公開標題仍完整保留
        dl = client.get(f"/api/jobs/{jid}/download")
        assert dl.status_code == 200
        out_doc = fitz.open(stream=dl.content, filetype="pdf")
        try:
            remaining = out_doc[0].get_text("text")
            assert "PUBLIC_SAFE_HEADER" in remaining
            assert "ProjectApollo" not in remaining
            assert "0912-345-678" not in remaining
            assert "alice@example.com" not in remaining
            assert "A123456789" not in remaining
        finally:
            out_doc.close()


def test_stage39_client_pii_redactor_in_jsc():
    """於 JavaScriptCore 驗證純 JS 文字個資與 API Key 脫敏器（含 Bearer、sk-proj、Email、手機、身分證、卡號、IP 與自訂詞）。"""
    if not JSC_BIN.is_file():
        pytest.skip("macOS JavaScriptCore (jsc) unavailable")

    with tempfile.TemporaryDirectory(prefix="lb_stage39_") as td:
        tdir = Path(td)
        shutil.copy2(STATIC_DIR / "text-tools.js", tdir / "text-tools.js")
        driver = tdir / "driver.mjs"
        driver.write_text(
            """
import { redactSensitiveText } from "./text-tools.js";

const sample = [
  "Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.payload",
  "OpenAI key sk-proj-AbCdEf1234567890XYZ99",
  "User: 王小明, alice@corp.tw, 0988-123-456, A123456789",
  "Card: 4111-2222-3333-4444 from 192.168.1.50",
].join("\\n");

const r = redactSensitiveText(sample, {
  secrets: true,
  email: true,
  phone: true,
  twId: true,
  card: true,
  ip: true,
  customTerms: "王小明",
});

for (const leak of ["eyJhbGci", "sk-proj-", "alice@corp.tw", "0988-123-456", "A123456789", "4111-2222", "192.168.1.50", "王小明"]) {
  if (r.output.includes(leak)) throw new Error("Leaked sensitive token: " + leak + " in " + r.output);
}
if (!r.output.includes("Bearer [TOKEN_REDACTED]")) throw new Error("Bearer mask malformed: " + r.output);
if (r.totalRedacted < 8) throw new Error("Expected >= 8 redactions, got " + r.totalRedacted);

print(JSON.stringify({ ok: true, total: r.totalRedacted, counts: r.counts }));
""",
            encoding="utf-8",
        )
        proc = subprocess.run([str(JSC_BIN), "-m", str(driver)], capture_output=True, text=True, timeout=15)
        assert proc.returncode == 0, f"JSC 失敗：{proc.stdout}\n{proc.stderr}"
        data = json.loads(proc.stdout.strip().splitlines()[-1])
        assert data["ok"] is True
        assert data["total"] >= 8
