"""Stage 143: SQLite 單交易審計日誌、熱備份失敗暫存回收與 OCR 子行程頁碼去重／畸形框防護測試。"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pymupdf as fitz
import pytest

from app.converters import ocr_worker
from app.db import Database


def test_db_audit_atomic_cap_and_backup_replace_failure_cleans_tmp(tmp_path: Path) -> None:
    db_file = tmp_path / "test.db"
    db = Database(db_file, "stage143-secret-key")

    for i in range(65):
        db.log_audit("admin", "settings_updated", f"change #{i}", "127.0.0.1", max_rows=50)

    logs = db.list_audit_logs(limit=200)
    assert len(logs) == 50
    assert logs[0]["detail"] == "change #64"
    assert db.quick_check() is True

    # backup_to_path 指向已存在資料夾時 os.replace 會拋 OSError，必須回收 .tmp.* 檔
    bad_dst = tmp_path / "already_a_dir"
    bad_dst.mkdir()
    with pytest.raises(OSError):
        db.backup_to_path(bad_dst)
    leftover_tmps = list(tmp_path.glob("*.tmp.*"))
    assert leftover_tmps == [], f"備份失敗殘留暫存檔：{leftover_tmps}"


def test_ocr_worker_dedupes_pages_skips_malformed_boxes_and_writes_atomic_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pdf_path = tmp_path / "scan.pdf"
    doc = fitz.open()
    page = doc.new_page(width=400, height=300)
    page.insert_text((40, 80), "Hello OCR")
    doc.save(str(pdf_path))
    doc.close()

    call_count = 0

    def _fake_engine(_arr):
        nonlocal call_count
        call_count += 1
        return SimpleNamespace(
            boxes=[
                [],  # 空框（應略過）
                [1, 2, 3],  # 1D 畸形框（應略過）
                [[10, 20], [110, 20], [110, 45], [10, 45]],  # 合法四點框
            ],
            txts=["bad1", "bad2", "正常文字"],
            scores=[0.9, 0.8, 0.99],
        )

    monkeypatch.setattr(ocr_worker, "_build_ocr_engine", lambda: _fake_engine)
    out_json = tmp_path / "out.json"
    rc = ocr_worker.run_cli(["ocr_worker", str(pdf_path), "0,0,0,99", str(out_json), "160"])
    assert rc == 0
    assert call_count == 1, f"重複頁碼未去重：引擎被呼叫 {call_count} 次"
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    items = payload["pages"]["0"]["items"]
    assert len(items) == 1
    assert items[0]["text"] == "正常文字"
    assert items[0]["bbox"] == [10.0, 20.0, 110.0, 45.0]
    assert list(tmp_path.glob("*.tmp.*")) == []
