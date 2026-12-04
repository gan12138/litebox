"""Stage 46: Deep fuzzing & edge-case hardening across Storage, PDF, Image, Doc, Video, and Queue."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.converters import doc_conv, image_conv, pdf_tools, video_conv
from app.converters.audio_conv import find_ffmpeg
from app.main import app
from app.queue_manager import JobRecord, job_queue
from app.storage import sanitize_filename


def _mk_job(tmp: Path, cat: str, action: str, inp: Path, tgt: str, opts: dict | None = None) -> JobRecord:
    return JobRecord(
        id="abcdef123456",
        category=cat,
        action=action,
        original_filename=inp.name,
        source_ext=inp.suffix.lstrip("."),
        target_ext=tgt,
        original_size=inp.stat().st_size if inp.exists() else 0,
        job_dir=tmp,
        input_path=inp,
        options=opts or {},
    )


def test_sanitize_filename_strips_bidi_rtl_override_and_controls():
    spoofed = "invoice_\u202efdp.exe\x7f.pdf"
    cleaned = sanitize_filename(spoofed)
    assert "\u202e" not in cleaned
    assert "\x7f" not in cleaned
    assert cleaned.endswith(".pdf")

    rtl_lrm = "\u2066report\u2069\u200f.docx"
    cleaned2 = sanitize_filename(rtl_lrm)
    for ch in ("\u2066", "\u2069", "\u200f"):
        assert ch not in cleaned2


def test_corrupted_pdf_never_leaks_temp_paths_via_converter_or_api(tmp_path: Path):
    bad_pdf = tmp_path / "broken_secret_dir_marker.pdf"
    bad_pdf.write_bytes(b"%PDF-1.7\nnot_a_valid_pdf_body_at_all\n")

    with pytest.raises(ValueError) as exc_inspect:
        pdf_tools.inspect_pdf_file(bad_pdf)
    assert str(tmp_path) not in str(exc_inspect.value)
    assert "損毀" in str(exc_inspect.value)

    for tool, opts in (
        ("split", {"page_range": "1"}),
        ("repair_clean", {}),
        ("edit_meta", {"meta_title": "Test"}),
        ("decrypt", {"pdf_password": "123"}),
    ):
        with pytest.raises(ValueError) as exc:
            pdf_tools.process_pdf_tool(_mk_job(tmp_path, "pdf", tool, bad_pdf, "pdf", {"tool": tool, **opts}))
        msg = str(exc.value)
        assert str(tmp_path) not in msg, f"Leaked server path in {tool}: {msg}"
        assert "損毀" in msg

    with TestClient(app) as client:
        resp = client.post(
            "/api/pdf-tools/inspect",
            files={"file": ("broken.pdf", bad_pdf.read_bytes(), "application/pdf")},
        )
        assert resp.status_code == 400
        detail = resp.json()["detail"]
        assert "/tmp/" not in detail and "/var/folders/" not in detail
        assert "損毀" in detail


def test_encrypted_pdf_rejected_and_password_merge_works(tmp_path: Path):
    raw_pdf = tmp_path / "plain.pdf"
    d = pymupdf.open()
    d.new_page().insert_text((72, 72), "Confidential 999")
    d.save(str(raw_pdf))
    d.close()

    res = pdf_tools.process_pdf_tool(
        _mk_job(tmp_path, "pdf", "encrypt", raw_pdf, "pdf", {"tool": "encrypt", "pdf_password": "secret"})
    )
    enc = Path(res["output_path"])

    for tool, tgt, opts in (
        ("split", "pdf", {"page_range": "1"}),
        ("booklet", "pdf", {}),
        ("redact_text", "pdf", {"redact_terms": "Confidential"}),
        ("edit_meta", "pdf", {"meta_title": "New"}),
        ("repair_clean", "pdf", {}),
        ("flatten_text", "txt", {}),
    ):
        with pytest.raises(ValueError, match="密碼"):
            pdf_tools.process_pdf_tool(_mk_job(tmp_path, "pdf", tool, enc, tgt, {"tool": tool, **opts}))

    # Merge encrypted PDFs without password fails cleanly, WITH password succeeds
    with pytest.raises(ValueError, match="密碼"):
        pdf_tools.process_pdf_tool(
            _mk_job(tmp_path, "pdf", "merge", enc, "pdf", {"tool": "merge", "extra_input_paths": [str(enc)]})
        )

    merged = pdf_tools.process_pdf_tool(
        _mk_job(
            tmp_path,
            "pdf",
            "merge",
            enc,
            "pdf",
            {"tool": "merge", "extra_input_paths": [str(enc)], "pdf_password": "secret"},
        )
    )
    out_doc = pymupdf.open(str(merged["output_path"]))
    try:
        assert len(out_doc) == 2
    finally:
        out_doc.close()


def test_sign_stamp_rejects_blank_transparent_canvas_and_corrupted_stamp(tmp_path: Path):
    raw_pdf = tmp_path / "contract.pdf"
    d = pymupdf.open()
    d.new_page().insert_text((72, 72), "Agreement")
    d.save(str(raw_pdf))
    d.close()

    blank_png = tmp_path / "blank_sig.png"
    Image.new("RGBA", (440, 136), (0, 0, 0, 0)).save(blank_png)
    with pytest.raises(ValueError, match="空白畫布"):
        pdf_tools.process_pdf_tool(
            _mk_job(
                tmp_path,
                "pdf",
                "sign_stamp",
                raw_pdf,
                "pdf",
                {"tool": "sign_stamp", "extra_input_paths": [str(blank_png)]},
            )
        )

    corrupt_png = tmp_path / "bad_sig.png"
    corrupt_png.write_bytes(b"\x89PNG\r\n\x1a\ncorrupt_bytes")
    with pytest.raises(ValueError, match="損毀"):
        pdf_tools.process_pdf_tool(
            _mk_job(
                tmp_path,
                "pdf",
                "sign_stamp",
                raw_pdf,
                "pdf",
                {"tool": "sign_stamp", "extra_input_paths": [str(corrupt_png)]},
            )
        )


def test_edit_meta_sanitizes_control_characters(tmp_path: Path):
    raw_pdf = tmp_path / "meta.pdf"
    d = pymupdf.open()
    d.new_page().insert_text((72, 72), "Meta")
    d.save(str(raw_pdf))
    d.close()

    res = pdf_tools.process_pdf_tool(
        _mk_job(
            tmp_path,
            "pdf",
            "edit_meta",
            raw_pdf,
            "pdf",
            {"tool": "edit_meta", "meta_title": "報表\x00\r\n2026"},
        )
    )
    out = pymupdf.open(str(res["output_path"]))
    try:
        title = out.metadata.get("title") or ""
        assert "\x00" not in title and "\r" not in title and "\n" not in title
        assert "報表" in title and "2026" in title
    finally:
        out.close()


def test_corrupted_image_and_docx_return_friendly_zh_errors_without_path_leak(tmp_path: Path):
    bad_png = tmp_path / "trunc.png"
    bad_png.write_bytes(b"\x89PNG\r\n\x1a\ncorrupted_payload")
    with pytest.raises(ValueError) as exc_img:
        image_conv.process_image(_mk_job(tmp_path, "image", "convert", bad_png, "jpg", {}))
    assert str(tmp_path) not in str(exc_img.value)
    assert "損毀" in str(exc_img.value)

    bad_docx = tmp_path / "broken.docx"
    bad_docx.write_bytes(b"PK\x03\x04corrupted_ooxml_payload")
    with pytest.raises(ValueError) as exc_doc:
        doc_conv.process_document(_mk_job(tmp_path, "document", "convert", bad_docx, "txt", {}))
    assert str(tmp_path) not in str(exc_doc.value)
    assert "損毀" in str(exc_doc.value)


def test_extreme_valid_image_modes_and_dimensions(tmp_path: Path):
    cases = [
        ("P", (24, 24), "pal_trns.png"),
        ("CMYK", (24, 24), "cmyk_photo.jpg"),
        ("RGB", (1, 1), "single_pixel.png"),
        ("RGB", (2000, 4), "wide_banner.png"),
    ]
    for mode, size, fname in cases:
        p = tmp_path / f"in_{fname}"
        im = Image.new(mode, size)
        if mode == "P":
            im.putpalette([i % 256 for i in range(768)])
            im.save(p, transparency=0)
        else:
            im.save(p)
        for tgt in ("jpg", "webp", "ico", "pdf"):
            job = _mk_job(
                tmp_path,
                "image",
                "convert",
                p,
                tgt,
                {"target_kb": 10 if tgt in ("jpg", "webp") else 0, "auto_trim": True},
            )
            job.original_filename = fname
            res = image_conv.process_image(job)
            assert Path(res["output_path"]).stat().st_size > 0


def test_silent_video_speed_aspect_flip_and_mp3_rejection(tmp_path: Path):
    ffmpeg = find_ffmpeg()
    assert ffmpeg, "ffmpeg required"
    src = tmp_path / "in_silent.mp4"
    subprocess.run(
        [ffmpeg, "-y", "-f", "lavfi", "-i", "color=c=blue:s=320x240:d=1.2", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(src)],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    job_mp4 = _mk_job(
        tmp_path,
        "video",
        "convert",
        src,
        "mp4",
        {"video_speed": 1.5, "video_aspect": "9:16", "video_flip": "hflip"},
    )
    job_mp4.original_filename = "silent.mp4"
    res = video_conv.process_video(job_mp4)
    assert Path(res["output_path"]).stat().st_size > 0

    job_mp3 = _mk_job(tmp_path, "video", "convert", src, "mp3", {"video_speed": 1.5})
    job_mp3.original_filename = "silent.mp4"
    with pytest.raises(ValueError, match="不含音軌"):
        video_conv.process_video(job_mp3)


def test_queue_error_sanitizer_strips_server_paths(tmp_path: Path):
    fake_job = _mk_job(tmp_path, "document", "convert", tmp_path / "a.pdf", "docx", {})
    cleaned = job_queue._sanitize_job_error(f"Failed reading {tmp_path}/in_secret.pdf from /tmp/litebox/xyz", fake_job)
    assert str(tmp_path) not in cleaned
    assert "/tmp/litebox/xyz" not in cleaned
    assert "<temp>" in cleaned
