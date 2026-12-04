"""Stage 58: Document pipeline hardening (encrypted/corrupt PDF guards, Big5 CSV, clean HTML stripping)."""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest
from docx import Document as DocxDocument

from app.converters import doc_conv, llm_vision, pdf_tools
from app.queue_manager import JobRecord


def _mk_doc_job(tmp: Path, inp: Path, orig_name: str, tgt: str, action: str = "convert", opts: dict | None = None) -> JobRecord:
    return JobRecord(
        id="cafe12345678",
        category="document",
        action=action,
        original_filename=orig_name,
        source_ext=inp.suffix.lstrip("."),
        target_ext=tgt,
        original_size=inp.stat().st_size,
        job_dir=tmp,
        input_path=inp,
        options=opts or {},
    )


def test_encrypted_pdf_gives_friendly_zh_guidance_across_all_doc_routes(tmp_path: Path):
    raw = tmp_path / "in_plain.pdf"
    d = pymupdf.open()
    d.new_page().insert_text((72, 72), "Confidential")
    d.save(str(raw))
    d.close()

    enc_res = pdf_tools.process_pdf_tool(
        JobRecord(
            id="enc58",
            category="pdf",
            action="encrypt",
            original_filename="plain.pdf",
            source_ext="pdf",
            target_ext="pdf",
            original_size=raw.stat().st_size,
            job_dir=tmp_path,
            input_path=raw,
            options={"tool": "encrypt", "pdf_password": "secret"},
        )
    )
    enc = Path(enc_res["output_path"])

    for action, tgt in (("compress", "pdf"), ("convert", "txt"), ("convert", "docx"), ("convert", "pptx")):
        with pytest.raises(ValueError, match="解除密碼"):
            doc_conv.process_document(_mk_doc_job(tmp_path, enc, "enc.pdf", tgt, action))

    # Vision LLM path also rejects encrypted PDF before making any HTTP call
    with pytest.raises(ValueError, match="解除密碼"):
        llm_vision.convert_pdf_to_docx_via_llm(
            enc,
            tmp_path / "llm_out.docx",
            llm_override={"provider": "openai", "api_key": "sk-dummy", "model": "gpt-4.1-mini"},
            allow_server_fallback=False,
        )


def test_corrupted_pdf_never_leaks_paths_in_doc_converter(tmp_path: Path):
    bad = tmp_path / "in_corrupt_secret_marker.pdf"
    bad.write_bytes(b"%PDF-1.7\nnot_valid_pdf_body_bytes\n")

    for action, tgt in (("compress", "pdf"), ("convert", "txt"), ("convert", "docx"), ("convert", "pptx")):
        with pytest.raises(ValueError) as exc:
            doc_conv.process_document(_mk_doc_job(tmp_path, bad, "corrupt.pdf", tgt, action))
        msg = str(exc.value)
        assert str(tmp_path) not in msg
        assert "損毀" in msg


def test_big5_taiwan_csv_and_html_script_stripping_across_txt_docx_pdf(tmp_path: Path):
    big5_csv = tmp_path / "in_tw_excel.csv"
    big5_csv.write_bytes("姓名,部門,薪資\r\n陳小明,研發部,65000\r\n".encode("big5"))

    r_txt = doc_conv.process_document(_mk_doc_job(tmp_path, big5_csv, "tw.csv", "txt"))
    assert "陳小明" in Path(r_txt["output_path"]).read_text(encoding="utf-8")

    r_docx = doc_conv.process_document(_mk_doc_job(tmp_path, big5_csv, "tw.csv", "docx"))
    dd = DocxDocument(str(r_docx["output_path"]))
    all_cells = [c.text for tb in dd.tables for row in tb.rows for c in row.cells]
    assert any("陳小明" in c for c in all_cells)

    r_pdf = doc_conv.process_document(_mk_doc_job(tmp_path, big5_csv, "tw.csv", "pdf"))
    pd = pymupdf.open(str(r_pdf["output_path"]))
    try:
        assert "陳小明" in pd[0].get_text()
    finally:
        pd.close()

    html_f = tmp_path / "in_page.html"
    html_f.write_text(
        "<html><head><style>body{color:red}</style><script>alert(1)</script></head>"
        "<body><h1>輕匣標題</h1><p>安全內文</p></body></html>",
        encoding="utf-8",
    )
    h_docx = doc_conv.process_document(_mk_doc_job(tmp_path, html_f, "page.html", "docx"))
    hdd = DocxDocument(str(h_docx["output_path"]))
    htxt = "\n".join(p.text for p in hdd.paragraphs)
    assert "輕匣標題" in htxt and "安全內文" in htxt
    assert "alert(1)" not in htxt and "color:red" not in htxt
