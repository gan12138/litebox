"""Stage 113 回歸測試：巨幅工程圖 OCR 矩陣防 OOM、OOM 子行程友善回報、畸形 HTML CSS 數值／超大跨欄與深層 LaTeX 防崩潰。"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from docx import Document as DocxDocument

from app.converters.html_docx import _parse_css_pct, _parse_css_pt, append_html_to_docx
from app.converters.ocr_worker import (
    _MAX_OCR_EDGE_PX,
    _MAX_OCR_PIXELS,
    compute_safe_ocr_matrix_scale,
)
from app.converters.pdf_word import _run_ocr_subprocess

ROOT = Path(__file__).resolve().parent.parent


def test_stage113_ocr_matrix_scale_protects_giant_architectural_blueprints() -> None:
    """即使是 8500×5670 pt（3 公尺寬）超巨幅工程圖，實際光柵化尺寸仍嚴守 <= 2800px 且 <= 6MP。"""
    for w_pt, h_pt, dpi in [
        (595.0, 842.0, 210),
        (4000.0, 6000.0, 220),
        (8500.0, 5670.0, 210),
        (20000.0, 1000.0, 200),
    ]:
        zoom = compute_safe_ocr_matrix_scale(w_pt, h_pt, dpi)
        w_px = w_pt * zoom
        h_px = h_pt * zoom
        assert max(w_px, h_px) <= _MAX_OCR_EDGE_PX + 1.0
        assert w_px * h_px <= _MAX_OCR_PIXELS * 1.01


def test_stage113_ocr_worker_stays_strictly_lazy_on_import() -> None:
    """匯入 app.converters.ocr_worker 絕不可提早載入 pymupdf/PIL/numpy/onnxruntime/rapidocr。"""
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys, app.converters.ocr_worker; "
                "bad=[m for m in ('pymupdf','fitz','PIL','numpy','onnxruntime','rapidocr') if m in sys.modules]; "
                "assert not bad, bad; print('LAZY_OK')"
            ),
        ],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert proc.returncode == 0 and "LAZY_OK" in proc.stdout


def test_stage113_isolated_ocr_oom_signal_and_path_scrubbing(tmp_path: Path) -> None:
    """OCR 子行程遭 OOM Killer (-9/137) 殺掉時應給出繁中記憶體指引；一般失敗亦須遮蔽內部路徑並清除暫存 JSON。"""
    fake_pdf = tmp_path / "scan.pdf"
    fake_pdf.write_bytes(b"%PDF-1.4\n")
    out_json = tmp_path / "_ocr_result.json"

    class _FakeProc:
        def __init__(self, rc: int, stderr: str) -> None:
            self.returncode = rc
            self._stderr = stderr
            self.pid = 99999

        def communicate(self, timeout: float | None = None) -> tuple[str, str]:
            return "", self._stderr

        def poll(self) -> int:
            return self.returncode

    with patch("app.converters.pdf_word.subprocess.Popen", return_value=_FakeProc(-9, "")):
        with pytest.raises(RuntimeError, match="記憶體不足（OOM）"):
            _run_ocr_subprocess(fake_pdf, [0], tmp_path, dpi=200)
    assert not out_json.exists()

    with patch(
        "app.converters.pdf_word.subprocess.Popen",
        return_value=_FakeProc(1, "RuntimeError: failed reading /Users/secret/data/tmp/job123/in.pdf"),
    ):
        with pytest.raises(RuntimeError) as exc_info:
            _run_ocr_subprocess(fake_pdf, [0], tmp_path, dpi=200)
    assert "/Users/secret" not in str(exc_info.value)
    assert "[path]" in str(exc_info.value)


def test_stage113_html_docx_extreme_css_numbers_spans_and_deep_math_do_not_crash(tmp_path: Path) -> None:
    """驗證超大 CSS 數值（防 OverflowError）、超大 colspan/rowspan、控制字元與深層畸形 LaTeX 皆可安全產出合法 DOCX。"""
    assert _parse_css_pt("9999999999999999999999999999999999999999999999999999pt") is None
    assert _parse_css_pt("12pt") == 12.0
    assert _parse_css_pct("50%") == 50.0

    evil_html = (
        '<h1 style="font-size:99999999999999999pt; margin-top:9999999999999pt;">異常\x00樣式\x07標題</h1>'
        '<p style="margin-left:9999999pt; text-indent:-9999pt;">安全段落 <math>'
        + ("\\frac{" * 45)
        + "x"
        + ("}{1}" * 45)
        + "</math></p>"
        '<table border="1"><tr><td colspan="9999" rowspan="9999">超大合併格</td></tr></table>'
    )
    out_docx = tmp_path / "resilient.docx"
    doc_in = DocxDocument()
    append_html_to_docx(doc_in, evil_html)
    doc_in.save(str(out_docx))
    assert out_docx.is_file()

    doc = DocxDocument(str(out_docx))
    joined = "\n".join(p.text for p in doc.paragraphs)
    assert "異常樣式標題" in joined
    assert "安全段落" in joined
    assert doc.tables[0].cell(0, 0).text.strip() == "超大合併格"
