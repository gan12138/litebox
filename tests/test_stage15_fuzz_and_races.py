"""Stage 15 對抗性模糊測試、高併發競態條件壓測與邊界獵 Bug 套件。"""
from __future__ import annotations

import io
import json
import shutil
import subprocess
import tempfile
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi.testclient import TestClient

JSC_BIN = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc")
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


def _poll_job(client: TestClient, job_id: str, timeout: float = 20.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        r = client.get(f"/api/jobs/{job_id}")
        assert r.status_code == 200
        job = r.json()["job"]
        if job["status"] in ("done", "error", "cancelled"):
            return job
        time.sleep(0.1)
    raise TimeoutError(f"任務 {job_id} 逾時")


def test_stage15_concurrent_quota_and_invite_race_conditions():
    """20 執行緒同時撞擊配額上限與單次邀請碼，驗證 SQLite 原子鎖定絕不超發。"""
    from app.runtime_config import db

    # 1. 20 執行緒同時搶 3 次額度
    actor_key = f"fuzz_race_{int(time.time() * 1000)}"

    def _hit_quota(_: int) -> bool:
        ok, _ = db.try_consume_quota(
            actor_key,
            daily_jobs_limit=3,
            use_preset_llm=False,
            llm_pages=0,
            daily_llm_jobs_limit=0,
            daily_llm_pages_limit=0,
            global_daily_llm_pages_limit=0,
            bytes_uploaded=1024,
            is_guest=True,
        )
        return ok

    with ThreadPoolExecutor(max_workers=20) as ex:
        results = list(ex.map(_hit_quota, range(20)))
    assert results.count(True) == 3, f"配額競態失敗：應僅成功 3 次，實際 {results.count(True)}"
    assert results.count(False) == 17

    # 2. 10 執行緒同時搶同一張 max_uses=1 邀請碼
    inv = db.create_invite_code(code=None, max_uses=1, expires_days=1, note="race test")
    code = inv["code"]
    prefix = f"raceu_{int(time.time()) % 100000}"

    def _hit_register(idx: int) -> bool:
        try:
            db.create_user(
                username=f"{prefix}_{idx}",
                password="ValidPassword123!",
                invite_code=code,
            )
            return True
        except ValueError:
            return False

    with ThreadPoolExecutor(max_workers=10) as ex:
        reg_results = list(ex.map(_hit_register, range(10)))
    assert reg_results.count(True) == 1, f"邀請碼競態失敗：應僅成功 1 次，實際 {reg_results.count(True)}"
    assert reg_results.count(False) == 9


def test_stage15_adversarial_corrupted_files_filenames_sqli_and_tampered_cookies():
    """測試損毀檔案、0-byte 檔、路徑穿越／超長 Emoji 檔名、SQLi 與偽造 Cookie 絕不回 500 或外洩。"""
    from app.main import app

    with TestClient(app) as client:
        # 1. 偽造與竄改 Cookie 應優雅降級為訪客，絕不 500
        client.cookies.set("litebox_user", "tampered.invalid.token")
        client.cookies.set("litebox_guest", "g.aaaaaaaaaaaa.0000000000000000")
        r_info = client.get("/api/info")
        assert r_info.status_code == 200
        assert r_info.json()["account"]["authenticated"] is False

        # 2. SQL Injection 攻擊登入與註冊端點
        sqli_payloads = [
            "' OR '1'='1",
            "admin'--",
            "admin'; DROP TABLE users;--",
            "' UNION SELECT 1,2,3--",
        ]
        for bad in sqli_payloads:
            r_sqli = client.post("/api/auth/login", json={"username": bad, "password": "wrongpassword"})
            assert r_sqli.status_code in (400, 401, 429)
            r_reg = client.post("/api/auth/register", json={"username": bad, "password": "ValidPassword123!"})
            assert r_reg.status_code in (400, 403, 429)

        # 改用獨立 IP 以管理員登入驗證檔案與參數模糊攻擊
        admin_client = TestClient(app)
        assert admin_client.post(
            "/api/auth/login",
            json={"username": "owner_admin", "password": "OwnerSecret123!"},
            headers={"x-forwarded-for": "198.51.100.77"},
        ).status_code == 200

        # 3. 0-byte 檔案與截斷損毀魔數檔案（絕不 500）
        corrupted_cases = [
            ("empty.png", b"", "image/png", "jpg"),
            ("empty.pdf", b"", "application/pdf", "txt"),
            ("empty.txt", b"", "text/plain", "pdf"),
            ("bad_pdf.pdf", b"%PDF-1.4\n\x00\xffcorrupted_body", "application/pdf", "txt"),
            ("bad_png.png", b"\x89PNG\r\n\x1a\nnot_a_real_ihdr_chunk", "image/png", "jpg"),
            ("bad_jpg.jpg", b"\xff\xd8\xff\xe0truncated_jpeg_payload", "image/jpeg", "webp"),
            ("bad_mp4.mp4", b"\x00\x00\x00\x18ftypmp42corrupted_atoms", "video/mp4", "gif"),
        ]
        # 加上偽裝成 DOCX 但內部空的 ZIP
        empty_zip = io.BytesIO()
        with zipfile.ZipFile(empty_zip, "w") as zf:
            zf.writestr("hello.txt", "not_ooxml")
        corrupted_cases.append(
            ("fake.docx", empty_zip.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "txt")
        )

        for fname, payload, mime, target in corrupted_cases:
            r = admin_client.post(
                "/api/jobs",
                files={"file": (fname, payload, mime)},
                data={"action": "convert", "target_format": target},
            )
            assert r.status_code in (202, 400), f"{fname} 回傳非預期狀態碼 {r.status_code}: {r.text}"
            if r.status_code == 202:
                job = _poll_job(admin_client, r.json()["job"]["id"])
                assert job["status"] in ("done", "error"), job

        # 4. 路徑穿越檔名、Null Byte 與 260 字元超長 Emoji 檔名
        hostile_names = [
            "../../etc/passwd.txt",
            "..\\..\\windows\\win.txt",
            "evil\x00name.txt",
            ("🚀輕匣超長檔名測試" * 30) + ".txt",
        ]
        for hname in hostile_names:
            r = admin_client.post(
                "/api/jobs",
                files={"file": (hname, "安全測試文字內容\n第二行".encode("utf-8"), "text/plain")},
                data={"action": "convert", "target_format": "pdf"},
            )
            assert r.status_code == 202, f"檔名 {hname!r} 失敗: {r.status_code} {r.text}"
            j = _poll_job(admin_client, r.json()["job"]["id"])
            assert j["status"] == "done", f"檔名 {hname!r} 處理失敗: {j}"
            assert ".." not in j["output_filename"]
            assert "/" not in j["output_filename"] and "\\" not in j["output_filename"]

        # 5. 惡意參數注入測試（無效剪輯字串、超標倍速、異常頁碼）
        r_bad_trim = admin_client.post(
            "/api/jobs",
            files={"file": ("t.mp4", b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42", "video/mp4")},
            data={
                "action": "convert",
                "target_format": "mp4",
                "trim_start": "0; rm -rf /",
                "video_speed": "99",
                "target_size_mb": "99999",
            },
        )
        assert r_bad_trim.status_code in (202, 400)
        if r_bad_trim.status_code == 202:
            jb = _poll_job(admin_client, r_bad_trim.json()["job"]["id"])
            assert jb["status"] == "error"

        r_bad_pdf_range = admin_client.post(
            "/api/pdf-tools",
            files=[("files", ("a.pdf", b"%PDF-1.4\n%%EOF", "application/pdf"))],
            data={"tool": "split", "page_range": "1-99999; whoami"},
        )
        assert r_bad_pdf_range.status_code in (202, 400)
        if r_bad_pdf_range.status_code == 202:
            jp = _poll_job(admin_client, r_bad_pdf_range.json()["job"]["id"])
            assert jp["status"] == "error"


def test_stage15_js_engines_edge_case_fuzzing():
    """以 JavaScriptCore 針對邊界輸入（空字串、4-byte Emoji、1×1 全透明畫布、XSS SVG）壓測純 JS 引擎。"""
    if not JSC_BIN.is_file():
        return
    work_dir = Path(tempfile.mkdtemp(prefix="litebox_jsc_fuzz_"))
    try:
        for js_file in STATIC_DIR.glob("*.js"):
            shutil.copy2(js_file, work_dir / js_file.name)

        runner = work_dir / "_fuzz.mjs"
        runner.write_text(
            """
if (typeof TextEncoder === "undefined") {
  globalThis.TextEncoder = class {
    encode(str) {
      const out = [];
      for (let i = 0; i < str.length; i++) {
        let c = str.charCodeAt(i);
        if (c < 0x80) out.push(c);
        else if (c < 0x800) out.push(0xc0 | (c >> 6), 0x80 | (c & 0x3f));
        else if (c >= 0xd800 && c <= 0xdbff && i + 1 < str.length) {
          const c2 = str.charCodeAt(++i);
          const cp = 0x10000 + (((c & 0x3ff) << 10) | (c2 & 0x3ff));
          out.push(0xf0 | (cp >> 18), 0x80 | ((cp >> 12) & 0x3f), 0x80 | ((cp >> 6) & 0x3f), 0x80 | (cp & 0x3f));
        } else {
          out.push(0xe0 | (c >> 12), 0x80 | ((c >> 6) & 0x3f), 0x80 | (c & 0x3f));
        }
      }
      return new Uint8Array(out);
    }
  };
}
globalThis.Blob = class {
  constructor(parts, opts = {}) {
    this.type = opts.type || "";
    const chunks = parts.map((p) => (p instanceof Uint8Array ? p : p instanceof ArrayBuffer ? new Uint8Array(p) : new TextEncoder().encode(String(p))));
    const total = chunks.reduce((s, c) => s + c.length, 0);
    const merged = new Uint8Array(total);
    let off = 0;
    for (const c of chunks) { merged.set(c, off); off += c.length; }
    this._bytes = merged;
    this.size = total;
  }
  async arrayBuffer() { return this._bytes.buffer; }
};
globalThis.CompressionStream = class {
  constructor() {
    this._chunks = [];
    this.writable = { getWriter: () => ({ write: (u8) => this._chunks.push(u8), close: () => {} }) };
    this.readable = this;
  }
};
globalThis.Response = class {
  constructor(cs) { this._cs = cs; }
  async arrayBuffer() { return (this._cs._chunks[0] || new Uint8Array(0)).buffer; }
};

const eng = await import("./local-engines.js");
const qr = await import("./qr.js");
const txt = await import("./text-tools.js");

// 1. 1x1 全透明畫布測試 BMP 與 PNG8（絕不可因空桶或 0 色彩崩潰！）
const tinyCanvas = { width: 1, height: 1, getContext: () => ({ getImageData: () => ({ data: new Uint8ClampedArray([0, 0, 0, 0]) }) }) };
const tinyBmp = eng.encodeCanvasToBmp(tinyCanvas);
const tinyPng8 = await eng.encodeCanvasToPng8(tinyCanvas, 32);

// 2. 4-byte Emoji 於 QR、ZIP、Diff、CSV 與字數統計
const qrEmoji = qr.encodeQrMatrix("🚀輕匣🎉");
const zipEmoji = await eng.buildZipStoredBlob([{ name: "🎉報告.txt", bytes: new TextEncoder().encode("🔥OK") }]);
const emptyDiff = txt.diffLinesLcs("", "");
const emojiDiff = txt.diffLinesLcs("🔥\\nA", "🚀\\nA");
const emptyStats = txt.computeTextStats("");
const emojiStats = txt.computeTextStats("🚀輕匣");
const emptyCsv = txt.parseCsv("");
const svgXss = eng.optimizeSvgText('<svg><a href="javascript:alert(1)"><image xlink:href="javascript:evil()" onerror="x()"/></a></svg>');

print(JSON.stringify({
  tinyBmpSize: tinyBmp.size,
  tinyPng8Size: tinyPng8 ? tinyPng8.size : 0,
  qrEmojiVer: qrEmoji.version,
  zipEmojiSize: zipEmoji.size,
  emptyDiffOps: emptyDiff.ops.length,
  emojiDiffAdded: emojiDiff.added,
  emptyStatsChars: emptyStats.chars,
  emojiStatsChars: emojiStats.chars,
  emptyCsvLen: emptyCsv.length,
  svgHasJsProto: svgXss.toLowerCase().includes("javascript:"),
  svgHasOnerror: svgXss.toLowerCase().includes("onerror"),
}));
""",
            encoding="utf-8",
        )
        proc = subprocess.run([str(JSC_BIN), "-m", str(runner)], cwd=str(work_dir), capture_output=True, text=True, timeout=15)
        assert proc.returncode == 0, f"JSC fuzz 失敗:\n{proc.stdout}\n{proc.stderr}"
        res = json.loads(proc.stdout.strip().splitlines()[-1])
        assert res["tinyBmpSize"] > 54
        assert res["tinyPng8Size"] > 30
        assert res["qrEmojiVer"] >= 1
        assert res["zipEmojiSize"] > 40
        assert res["emptyDiffOps"] == 0
        assert res["emojiDiffAdded"] == 1
        assert res["emptyStatsChars"] == 0
        assert res["emojiStatsChars"] == 3  # 🚀 + 輕 + 匣
        assert res["emptyCsvLen"] == 0
        assert res["svgHasJsProto"] is False
        assert res["svgHasOnerror"] is False
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
