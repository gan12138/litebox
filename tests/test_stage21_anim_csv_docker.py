"""Stage 21 測試：
1. 動態 GIF ↔ 動態 WebP 完整保留全部影格、延遲時間與旋轉
2. 臺灣 Windows Excel Big5 (CP950) 寬表格 CSV → 橫向含重複表頭格線 PDF
3. Dockerfile / docker-compose.yml 1C1G 記憶體碎片調優與低權限設定守衛
"""
from __future__ import annotations

import io
import time
from pathlib import Path

import pymupdf as fitz
from fastapi.testclient import TestClient
from PIL import Image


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


def _make_animated_gif_bytes() -> bytes:
    frames = [
        Image.new("RGB", (80, 50), (220, 40, 40)),
        Image.new("RGB", (80, 50), (40, 200, 60)),
        Image.new("RGB", (80, 50), (40, 80, 230)),
        Image.new("RGB", (80, 50), (230, 190, 30)),
    ]
    buf = io.BytesIO()
    frames[0].save(buf, format="GIF", save_all=True, append_images=frames[1:], duration=120, loop=0)
    return buf.getvalue()


def test_stage21_animated_gif_webp_and_big5_csv_table_pdf():
    from app.main import app

    gif_bytes = _make_animated_gif_bytes()

    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"username": "owner_admin", "password": "OwnerSecret123!"}).status_code == 200

        # 1. 動態 GIF -> 動態 WebP（含順時針旋轉 90°）
        r_webp = client.post(
            "/api/jobs",
            files={"file": ("anim.gif", gif_bytes, "image/gif")},
            data={"action": "convert", "target_format": "webp", "preset": "balanced", "rotate_deg": "90"},
        )
        assert r_webp.status_code == 202, r_webp.text
        j_webp = _poll_job(client, r_webp.json()["job"]["id"])
        assert j_webp["status"] == "done", j_webp
        assert "4 幀動畫" in (j_webp["note"] or "")
        dl_webp = client.get(f"/api/jobs/{j_webp['id']}/download?burn=false")
        assert dl_webp.status_code == 200
        webp_bytes = dl_webp.content
        with Image.open(io.BytesIO(webp_bytes)) as im:
            assert im.format == "WEBP"
            assert im.is_animated is True
            assert im.n_frames == 4
            assert im.size == (50, 80)  # 原 80x50 旋轉 90°

        # 2. 動態 WebP -> 動態 GIF 回轉保留 4 幀
        r_gif = client.post(
            "/api/jobs",
            files={"file": ("anim.webp", webp_bytes, "image/webp")},
            data={"action": "convert", "target_format": "gif", "preset": "balanced"},
        )
        assert r_gif.status_code == 202
        j_gif = _poll_job(client, r_gif.json()["job"]["id"])
        assert j_gif["status"] == "done", j_gif
        dl_gif = client.get(f"/api/jobs/{j_gif['id']}/download?burn=false")
        with Image.open(io.BytesIO(dl_gif.content)) as gim:
            assert gim.format == "GIF"
            assert gim.is_animated is True
            assert gim.n_frames == 4

        # 3. 臺灣 Windows Excel Big5 (CP950) 7 欄 45 列寬表格 CSV -> 橫向重複表頭 PDF
        lines = ["編號,姓名,部門,城市,金額,狀態,備註"]
        for i in range(1, 46):
            lines.append(f"{i:03d},測試人員{i},研發部,臺北,{i * 100},完成,繁體中文項目")
        big5_csv = "\r\n".join(lines).encode("cp950")
        r_csv = client.post(
            "/api/jobs",
            files={"file": ("excel_big5.csv", big5_csv, "text/csv")},
            data={"action": "convert", "target_format": "pdf"},
        )
        assert r_csv.status_code == 202, r_csv.text
        j_csv = _poll_job(client, r_csv.json()["job"]["id"])
        assert j_csv["status"] == "done", j_csv
        dl_csv = client.get(f"/api/jobs/{j_csv['id']}/download?burn=false")
        with fitz.open(stream=dl_csv.content, filetype="pdf") as doc:
            assert len(doc) >= 2
            assert doc[0].rect.width > doc[0].rect.height  # 7 欄自動橫向 A4
            assert "編號" in doc[0].get_text("text")
            assert "編號" in doc[1].get_text("text")  # 第 2 頁自動重複表頭


def test_stage21_docker_1c1g_hardening_invariants():
    root = Path(__file__).resolve().parent.parent
    dockerfile = (root / "Dockerfile").read_text(encoding="utf-8")
    compose = (root / "docker-compose.yml").read_text(encoding="utf-8")
    assert "MALLOC_ARENA_MAX=2" in dockerfile
    assert "OMP_NUM_THREADS=1" in dockerfile
    assert '"--workers", "1"' in dockerfile
    assert "no-new-privileges:true" in compose
    assert "mem_limit:" in compose
