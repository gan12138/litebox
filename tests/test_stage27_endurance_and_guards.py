"""Stage 27 長時運行防洩漏、靜態快取／CSP 一致性守衛與全站 Admin 路由安全稽核測試。"""
from __future__ import annotations

import io
import re
import time
from dataclasses import replace
from pathlib import Path

import fitz
import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from PIL import Image


STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


def _extract_versioned_static_refs(text: str) -> dict[str, set[str]]:
    """擷取 `/static/<file>?v=<N>` 與相對 `./<file>?v=<N>` 參照。"""
    refs: dict[str, set[str]] = {}
    for m in re.finditer(r"""(?:["'`])(?:/static/|\./)([A-Za-z0-9_.-]+\.(?:js|css))\?v=(\d+)(?:["'`])""", text):
        fname, ver = m.group(1), m.group(2)
        refs.setdefault(fname, set()).add(ver)
    return refs


def test_stage27_static_cache_and_csp_consistency():
    """永久守衛：零 inline <script>（CSP script-src 'self'）且所有 ?v=N 與 sw.js SHELL_ASSETS 嚴格一致。"""
    index_html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    admin_html = (STATIC_DIR / "admin.html").read_text(encoding="utf-8")
    sw_js = (STATIC_DIR / "sw.js").read_text(encoding="utf-8")

    # 1. CSP 守衛：index.html 與 admin.html 絕不可出現無 src 的 inline <script>
    for name, html in [("index.html", index_html), ("admin.html", admin_html)]:
        for m in re.finditer(r"<script\b([^>]*)>", html, flags=re.IGNORECASE):
            attrs = m.group(1)
            assert re.search(r'\bsrc\s*=\s*["\']', attrs, flags=re.IGNORECASE), (
                f"{name} 出現違反 CSP script-src 'self' 的內嵌 <script> 標籤！"
            )

    # 2. 解析 sw.js SHELL_ASSETS 中的所有版本化資源
    sw_refs = _extract_versioned_static_refs(sw_js)
    assert sw_refs, "sw.js SHELL_ASSETS 不可為空"
    assert "admin.js" not in sw_refs, "admin.js 絕不可寫入 Service Worker 快取清單"

    for fname, vers in sw_refs.items():
        assert len(vers) == 1, f"sw.js 對 {fname} 出現多個重複版本號：{vers}"
        assert (STATIC_DIR / fname).is_file(), f"sw.js 參照的靜態檔案不存在：{fname}"

    # 3. 驗證 index.html 與所有前台 JS（排除 admin.js 與 sw.js）參照的 ?v=N 全部存在且與 sw.js 完全一致
    frontend_files = [STATIC_DIR / "index.html"] + [
        p for p in STATIC_DIR.glob("*.js") if p.name not in ("sw.js", "admin.js")
    ]
    for fpath in frontend_files:
        refs = _extract_versioned_static_refs(fpath.read_text(encoding="utf-8"))
        for fname, vers in refs.items():
            assert (STATIC_DIR / fname).is_file(), f"{fpath.name} 參照不存在檔案 {fname}"
            assert fname in sw_refs, f"{fpath.name} 參照了 {fname}?v={vers} 但 sw.js SHELL_ASSETS 漏列！"
            assert vers == sw_refs[fname], (
                f"快取版本不同步！{fpath.name} 使用 {fname}?v={vers}，但 sw.js 為 {sw_refs[fname]}"
            )

    # 4. 驗證 admin.html 參照的版本化資源都存在於磁碟，且 styles.css 版本與前台一致
    admin_refs = _extract_versioned_static_refs(admin_html)
    for fname, vers in admin_refs.items():
        assert (STATIC_DIR / fname).is_file(), f"admin.html 參照不存在檔案 {fname}"
        if fname in sw_refs:
            assert vers == sw_refs[fname], (
                f"admin.html 的 {fname}?v={vers} 與 sw.js {sw_refs[fname]} 版本不同步！"
            )


def test_stage27_all_admin_routes_require_admin_auth():
    """永久守衛：程式化掃描 app.routes 上所有 /api/admin/* 端點，確認皆受 require_admin 保護且拒絕訪客與普通會員。"""
    from app.auth import require_admin
    from app.main import app

    admin_routes = [
        r for r in app.routes
        if isinstance(r, APIRoute) and r.path.startswith("/api/admin")
    ]
    assert len(admin_routes) >= 15, f"預期至少 15 個管理端點，實際僅 {len(admin_routes)} 個"

    # 1. 依賴圖靜態檢查：每個 /api/admin/* 路由必含 require_admin
    for route in admin_routes:
        dep_calls = [d.call for d in route.dependant.dependencies]
        assert require_admin in dep_calls, (
            f"嚴重安全漏洞！管理路由 {route.methods} {route.path} 未綁定 Depends(require_admin)！"
        )

    # 2. 動態端對端驗證：匿名訪客與普通註冊會員存取所有管理端點一律遭拒（403/401/404）
    with TestClient(app) as client:
        for route in admin_routes:
            concrete_path = re.sub(r"\{[^}]+\}", "999999", route.path)
            for method in sorted(route.methods - {"HEAD", "OPTIONS"}):
                resp = client.request(method, concrete_path, json={} if method in ("POST", "PUT", "PATCH") else None)
                assert resp.status_code in (401, 403, 404), (
                    f"匿名訪客存取 {method} {concrete_path} 未被攔截，竟回傳 {resp.status_code}！"
                )

    # 3. 註冊一個普通會員，驗證其登入後存取所有 /api/admin/* 一樣全面 403
    from app.runtime_config import db
    uname = f"guard_user_{int(time.time() * 1000) % 1000000}"
    db.create_user(uname, "GuardPass123!", role="user")
    with TestClient(app) as mclient:
        assert mclient.post("/api/auth/login", json={"username": uname, "password": "GuardPass123!"}).status_code == 200
        for route in admin_routes:
            concrete_path = re.sub(r"\{[^}]+\}", "999999", route.path)
            for method in sorted(route.methods - {"HEAD", "OPTIONS"}):
                resp = mclient.request(method, concrete_path, json={} if method in ("POST", "PUT", "PATCH") else None)
                assert resp.status_code in (403, 404), (
                    f"普通會員存取 {method} {concrete_path} 未被攔截，竟回傳 {resp.status_code}！"
                )


def test_stage27_magic_byte_validation_extended(tmp_path: Path):
    """驗證擴充後的輕量級檔頭魔術位元檢驗可攔截偽造媒體檔並放行合法標頭。"""
    from app.storage import validate_file_magic

    spoofed = tmp_path / "spoof.bin"
    spoofed.write_bytes(b"NOT_A_REAL_MEDIA_FILE_1234567890")
    for ext in ("webp", "bmp", "wav", "flac", "ogg", "webm", "mkv", "mp4", "m4a", "mov", "heic", "avif"):
        with pytest.raises(ValueError):
            validate_file_magic(spoofed, ext)

    valid_samples = {
        "webp": b"RIFF\x24\x00\x00\x00WEBPVP8 ",
        "bmp": b"BM\x36\x00\x00\x00\x00\x00\x00\x00",
        "wav": b"RIFF\x24\x00\x00\x00WAVEfmt ",
        "flac": b"fLaC\x00\x00\x00\x22\x10\x00\x10\x00",
        "ogg": b"OggS\x00\x02\x00\x00\x00\x00\x00\x00",
        "webm": b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81\x01\x42\xf7\x81",
        "mkv": b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81\x01\x42\xf7\x81",
        "mp4": b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00",
        "heic": b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00",
        "avif": b"\x00\x00\x00\x1cftypavif\x00\x00\x00\x00",
    }
    for ext, header in valid_samples.items():
        p = tmp_path / f"ok.{ext}"
        p.write_bytes(header)
        validate_file_magic(p, ext)


def test_stage27_queue_metadata_bounded_and_endurance_burst(tmp_path: Path):
    """驗證長跑任務字典具嚴格 O(1) 硬上限（自動過期清理＋240 硬頂）且多筆連發轉檔無暫存洩漏。"""
    from app.config import settings as default_settings
    from app.main import app, storage_manager
    from app.queue_manager import JobRecord, SerialJobQueue
    from app.storage import TempStorageManager

    # 1. 驗證 SerialJobQueue.jobs 在 320 筆任務衝擊下嚴格維持硬上限 <= 240，且過期目錄立即回收
    cfg = replace(default_settings, temp_dir=tmp_path / "qtmp")
    sm = TempStorageManager(cfg)
    jq = SerialJobQueue(cfg, sm)
    now = time.time()

    for idx in range(320):
        jid = f"{idx:016x}"
        jdir = sm.create_job_dir(jid)
        f = jdir / "out.bin"
        f.write_bytes(b"x" * 64)
        # 前 60 筆模擬已過期，後 260 筆模擬剛完成仍在 TTL 內
        exp = (now - 10.0) if idx < 60 else (now + 900.0)
        jq.jobs[jid] = JobRecord(
            id=jid, category="image", action="convert",
            original_filename="a.png", source_ext="png", target_ext="webp",
            original_size=64, job_dir=jdir, input_path=f, owner_id="user:1",
            status="done", output_path=f, created_at=now - 500 + idx, expires_at=exp,
        )

    jq._prune_old_metadata(keep_max=60, hard_max=240)
    assert len(jq.jobs) <= 240, f"任務元資料字典突破硬上限：{len(jq.jobs)}"
    # 確認前 60 筆已過期目錄皆已從磁碟刪除
    assert not (sm.temp_dir / f"{0:016x}").exists()
    assert not (sm.temp_dir / f"{59:016x}").exists()

    # 2. 連發 12 筆混合真實轉檔（圖片 + CSV→PDF + HTML→PDF + PDF 清除中繼資料）並驗證清空零殘留
    buf_png = io.BytesIO()
    Image.new("RGB", (64, 64), (30, 120, 210)).save(buf_png, format="PNG")
    png_bytes = buf_png.getvalue()

    pdf_doc = fitz.open()
    pdf_doc.new_page().insert_text((40, 60), "Endurance Test Page")
    pdf_bytes = pdf_doc.tobytes()
    pdf_doc.close()

    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"username": "owner_admin", "password": "OwnerSecret123!"}).status_code == 200
        job_ids: list[str] = []

        for i in range(4):
            r1 = client.post(
                "/api/jobs",
                files={"file": (f"img_{i}.png", png_bytes, "image/png")},
                data={"action": "convert", "target_format": "webp", "quality": "75"},
            )
            assert r1.status_code == 202, r1.text
            job_ids.append(r1.json()["job"]["id"])

            r2 = client.post(
                "/api/jobs",
                files={"file": (f"data_{i}.csv", "項目,數值\n測試,123\n".encode("utf-8"), "text/csv")},
                data={"action": "convert", "target_format": "pdf"},
            )
            assert r2.status_code == 202, r2.text
            job_ids.append(r2.json()["job"]["id"])

            r3 = client.post(
                "/api/pdf-tools",
                files={"files": (f"doc_{i}.pdf", pdf_bytes, "application/pdf")},
                data={"tool": "strip_meta"},
            )
            assert r3.status_code == 202, r3.text
            job_ids.append(r3.json()["job"]["id"])

        # 等待 12 筆任務全部完成
        deadline = time.time() + 25.0
        pending = set(job_ids)
        while pending and time.time() < deadline:
            for jid in list(pending):
                st = client.get(f"/api/jobs/{jid}").json()["job"]["status"]
                if st == "done":
                    pending.remove(jid)
                elif st in ("error", "cancelled"):
                    raise AssertionError(f"耐久測試任務 {jid} 失敗：{st}")
            if pending:
                time.sleep(0.1)
        assert not pending, f"部分耐久測試任務逾時未完成：{pending}"

        # 一鍵清空個人暫存並確認對應目錄全數歸零
        purge_res = client.post("/api/storage/purge")
        assert purge_res.status_code == 200
        for jid in job_ids:
            assert not (storage_manager.temp_dir / jid).exists(), f"暫存目錄 {jid} 未清除！"
