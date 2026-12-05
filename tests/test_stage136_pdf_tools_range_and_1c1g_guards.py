"""Stage 136: PDF 瑞士刀 4 項工具頁碼範圍 NameError 修復、巨幅海報防 OOM、數值防呆與全後端 AST 未定義名稱守護。"""

from __future__ import annotations

import ast
import builtins
import zipfile
from pathlib import Path

import pymupdf as fitz
import pytest
from PIL import Image

from app.converters import pdf_tools
from app.queue_manager import JobRecord

ROOT = Path(__file__).resolve().parent.parent
BUILTIN_NAMES = set(dir(builtins)) | {
    "__name__",
    "__file__",
    "__doc__",
    "__package__",
    "__spec__",
    "__annotations__",
}


def _make_job(tmp_path: Path, src: Path, tool: str, options: dict | None = None) -> JobRecord:
    opts = dict(options or {})
    opts["tool"] = tool
    return JobRecord(
        id="testjob01",
        owner_id="guest:test",
        category="pdf_tools",
        action="pdf_tool",
        original_filename=src.name,
        source_ext="pdf",
        target_ext="pdf",
        original_size=src.stat().st_size,
        job_dir=tmp_path,
        input_path=src,
        options=opts,
    )


def _create_4page_pdf(path: Path) -> Path:
    doc = fitz.open()
    for i in range(4):
        p = doc.new_page(width=595, height=842)
        p.insert_text((72, 80), f"LiteBox Page {i + 1} KeywordTarget Alpha")
        # 在每頁繪製一個簡單 2x2 格線表供表格抽取
        for r in range(3):
            y = 140 + r * 24
            p.draw_line((72, y), (312, y))
        for c in range(3):
            x = 72 + c * 120
            p.draw_line((x, 140), (x, 188))
        p.insert_text((80, 157), f"H1-P{i + 1}")
        p.insert_text((200, 157), "Value")
        p.insert_text((80, 181), f"Row{i + 1}")
        p.insert_text((200, 181), str((i + 1) * 100))
    doc.save(str(path))
    doc.close()
    return path


def test_all_backend_python_files_have_zero_undefined_names() -> None:
    """永久靜態 AST 守護：杜絕 parse_page_range 等拼錯未定義函式名溜進 app/ 任何模組。"""
    offenders: list[tuple[str, int, str]] = []
    for py_path in sorted((ROOT / "app").rglob("*.py")):
        tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
        defined = set(BUILTIN_NAMES)
        for n in ast.walk(tree):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                defined.add(n.name)
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for a in n.args.posonlyargs + n.args.args + n.args.kwonlyargs:
                        defined.add(a.arg)
                    if n.args.vararg:
                        defined.add(n.args.vararg.arg)
                    if n.args.kwarg:
                        defined.add(n.args.kwarg.arg)
            elif isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
                defined.add(n.id)
            elif isinstance(n, ast.Import):
                for al in n.names:
                    defined.add(al.asname or al.name.split(".")[0])
            elif isinstance(n, ast.ImportFrom):
                for al in n.names:
                    defined.add(al.asname or al.name)
            elif isinstance(n, ast.ExceptHandler) and n.name:
                defined.add(n.name)
            elif isinstance(n, ast.arg):
                defined.add(n.arg)
            elif isinstance(n, (ast.Global, ast.Nonlocal)):
                defined.update(n.names)

        annot_nodes: set[int] = set()
        for n in ast.walk(tree):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if n.returns:
                    annot_nodes.update(id(x) for x in ast.walk(n.returns))
                for a in n.args.posonlyargs + n.args.args + n.args.kwonlyargs + [n.args.vararg, n.args.kwarg]:
                    if a and a.annotation:
                        annot_nodes.update(id(x) for x in ast.walk(a.annotation))
            elif isinstance(n, ast.AnnAssign) and n.annotation:
                annot_nodes.update(id(x) for x in ast.walk(n.annotation))

        for n in ast.walk(tree):
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and id(n) not in annot_nodes:
                if n.id not in defined:
                    offenders.append((str(py_path.relative_to(ROOT)), n.lineno, n.id))

    assert not offenders, f"偵測到未定義名稱（恐引發 NameError）：{offenders}"


def test_four_pdf_tools_work_with_explicit_page_range(tmp_path: Path) -> None:
    pdf_src = _create_4page_pdf(tmp_path / "four.pdf")

    # 1) invert_dark_mode 指定 2-3 頁 -> 輸出恰為 2 頁
    out_dark = tmp_path / "dark.pdf"
    job = _make_job(tmp_path, pdf_src, "invert_dark_mode")
    pdf_tools._tool_invert_dark_mode(pdf_src, out_dark, "soft_slate", "2-3", "", job)
    with fitz.open(str(out_dark)) as d:
        assert len(d) == 2

    # 2) search_text 指定 2-3 頁 -> 僅回報第 2、3 頁命中
    out_search = tmp_path / "search.txt"
    pdf_tools._tool_search_text(pdf_src, out_search, "KeywordTarget", False, "2-3", "", job)
    txt = out_search.read_text(encoding="utf-8")
    assert "Page 2" in txt and "Page 3" in txt
    assert "Page 1" not in txt and "Page 4" not in txt

    # 3) contact_sheet 指定 2-3 頁 -> 產出縮圖總覽 PDF
    out_cs = tmp_path / "contact.pdf"
    _, cs_note = pdf_tools._tool_contact_sheet(pdf_src, out_cs, "2x2", "2-3", "", job)
    assert out_cs.is_file() and "2 頁" in cs_note

    # 4) extract_tables_csv 指定 2-3 頁 -> 僅包含第 2、3 頁表格
    out_csv = tmp_path / "tables.csv"
    pdf_tools._tool_extract_tables_csv(pdf_src, out_csv, "2-3", "", job)
    csv_txt = out_csv.read_text(encoding="utf-8")
    assert "H1-P2" in csv_txt and "H1-P3" in csv_txt
    assert "H1-P1" not in csv_txt and "H1-P4" not in csv_txt


def test_giant_poster_pdf_clamps_pixmap_size_in_render_tools(tmp_path: Path) -> None:
    """200 英吋（14,400 pt）巨幅海報 PDF 執行轉長圖／逐頁 ZIP／灰階化皆不得爆出數 GB Pixmap。"""
    poster = tmp_path / "giant_poster.pdf"
    doc = fitz.open()
    page = doc.new_page(width=14400, height=14400)
    page.insert_text((200, 400), "Giant Poster", fontsize=120)
    doc.save(str(poster))
    doc.close()

    job = _make_job(tmp_path, poster, "to_image")

    # 1) to_image 長邊 <= MAX_RENDER_LONG_EDGE_PX + 2
    out_img = tmp_path / "poster.jpg"
    pdf_tools._tool_to_image(poster, out_img, "jpg", "1", 200, "", job)
    with Image.open(out_img) as im:
        assert max(im.size) <= pdf_tools.MAX_RENDER_LONG_EDGE_PX + 2

    # 2) to_images_zip 長邊 <= MAX_RENDER_LONG_EDGE_PX + 2
    out_zip = tmp_path / "poster_pages.zip"
    pdf_tools._tool_to_images_zip(poster, out_zip, "jpg", "1", 200, "", job)
    with zipfile.ZipFile(out_zip, "r") as zf:
        raw = zf.read("page_001.jpg")
    import io
    with Image.open(io.BytesIO(raw)) as im:
        assert max(im.size) <= pdf_tools.MAX_RENDER_LONG_EDGE_PX + 2

    # 3) grayscale 渲染安全完成
    out_gray = tmp_path / "poster_gray.pdf"
    pdf_tools._tool_grayscale(poster, out_gray, "1", 180, "", job)
    with fitz.open(str(out_gray)) as gdoc:
        assert len(gdoc) == 1
        imgs = gdoc[0].get_images()
        assert len(imgs) == 1
        info = gdoc.extract_image(imgs[0][0])
        assert max(info["width"], info["height"]) <= pdf_tools.MAX_GRAYSCALE_LONG_EDGE_PX + 2


def test_safe_numeric_helpers_and_process_pdf_tool_resist_nan_inf(tmp_path: Path) -> None:
    assert pdf_tools._safe_int("inf", 144, 72, 220) == 144
    assert pdf_tools._safe_int("nan", 90) == 90
    assert pdf_tools._safe_int("not-a-num", 1, 1, 500) == 1
    assert pdf_tools._safe_float("nan", 0.22, 0.06, 0.75) == 0.22
    assert pdf_tools._safe_float("inf", 0.24, 0.08, 0.55) == 0.24
    assert pdf_tools._safe_float("-inf", 0.24, 0.08, 0.55) == 0.24

    pdf_src = _create_4page_pdf(tmp_path / "wm.pdf")
    job = _make_job(
        tmp_path,
        pdf_src,
        "watermark",
        {"watermark_text": "機密", "watermark_opacity": "nan", "page_range": "1"},
    )
    res = pdf_tools.process_pdf_tool(job)
    assert res["output_path"].is_file()


def test_sign_stamp_enforces_pixel_cap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pdf_src = _create_4page_pdf(tmp_path / "contract.pdf")
    stamp = tmp_path / "stamp.png"
    im = Image.new("RGBA", (120, 120), (200, 20, 20, 255))
    im.save(stamp, format="PNG")
    im.close()

    job = _make_job(tmp_path, pdf_src, "sign_stamp")
    monkeypatch.setattr(pdf_tools, "MAX_PDF_IMAGE_PIXELS", 10_000)  # 120*120 = 14,400 > 10,000
    with pytest.raises(ValueError, match="像素量過大"):
        pdf_tools._tool_sign_stamp(pdf_src, stamp, tmp_path / "signed.pdf", "1", "bottom-right", "nan", "", job)
