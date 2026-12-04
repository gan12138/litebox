"""Stage 80 回歸測試：儲存層 UTF-8 BOM 腳本繞過封堵、Mach-O 封鎖、擴充影像／影音魔術位元組檢驗與 Windows 保留檔名防護。"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.storage import sanitize_filename, validate_file_magic


def test_validate_file_magic_blocks_utf8_bom_script_and_macho_binaries(tmp_path: Path) -> None:
    bom_php = tmp_path / "shell.txt"
    bom_php.write_bytes(b"\xef\xbb\xbf<?php system('id'); ?>")
    with pytest.raises(ValueError, match="網頁／腳本"):
        validate_file_magic(bom_php, "txt")

    bom_script = tmp_path / "xss.csv"
    bom_script.write_bytes(b"\xef\xbb\xbf  <SCRIPT>alert(1)</SCRIPT>")
    with pytest.raises(ValueError, match="網頁／腳本"):
        validate_file_magic(bom_script, "csv")

    bom_html_ok = tmp_path / "page.html"
    bom_html_ok.write_bytes(b"\xef\xbb\xbf<!doctype html><html><body>OK</body></html>")
    validate_file_magic(bom_html_ok, "html")

    for idx, magic in enumerate((b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\x7fELF", b"MZ")):
        bin_f = tmp_path / f"bin_{idx}.pdf"
        bin_f.write_bytes(magic + b"\x00" * 32)
        with pytest.raises(ValueError, match="可執行檔或腳本"):
            validate_file_magic(bin_f, "pdf")


def test_validate_file_magic_extended_formats_tiff_ico_svg_avi_opus_heif(tmp_path: Path) -> None:
    good_samples = {
        "tiff": b"II*\x00\x08\x00\x00\x00",
        "tif": b"MM\x00*\x00\x00\x00\x08",
        "ico": b"\x00\x00\x01\x00\x01\x00",
        "svg": b'\xef\xbb\xbf<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg"></svg>',
        "avi": b"RIFF\x24\x00\x00\x00AVI LIST",
        "opus": b"OggS\x00\x02" + b"\x00" * 16,
        "heif": b"\x00\x00\x00\x18ftypmif1\x00\x00\x00\x00",
    }
    for ext, payload in good_samples.items():
        p = tmp_path / f"good.{ext}"
        p.write_bytes(payload)
        validate_file_magic(p, ext)

        bad = tmp_path / f"bad.{ext}"
        bad.write_bytes(b"NOT_A_VALID_HEADER_1234567890")
        with pytest.raises(ValueError):
            validate_file_magic(bad, ext)


def test_sanitize_filename_prefixes_windows_reserved_device_names() -> None:
    assert sanitize_filename("CON.pdf") == "_CON.pdf"
    assert sanitize_filename("nul.txt") == "_nul.txt"
    assert sanitize_filename("COM1.jpg") == "_COM1.jpg"
    assert sanitize_filename("LPT9.mp4") == "_LPT9.mp4"
    assert sanitize_filename("invoice_\u202efdp.exe") == "invoice__fdp.exe"
    assert sanitize_filename("正常合約_2026.pdf") == "正常合約_2026.pdf"
