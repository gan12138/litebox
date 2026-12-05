from __future__ import annotations

import csv
import html
from html.parser import HTMLParser
import io
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any

import pymupdf as fitz
from docx import Document as DocxDocument
from PIL import Image
from pptx import Presentation
from pptx.util import Inches

from app.converters import (
    DOC_OUTPUT_EXTS,
    find_ghostscript,
    find_libreoffice,
    find_textutil,
    normalize_ext,
)
from app.queue_manager import JobCancelledError, JobRecord
from app.runtime_config import runtime_config

MAX_OOXML_ENTRIES = 5000
MAX_OOXML_UNCOMPRESSED_BYTES = 256 * 1024 * 1024  # 256 MB 解壓上限，杜絕 ZIP 炸彈癱瘓 1C1G 記憶體
MAX_OOXML_IMAGE_PIXELS = 40_000_000  # 40 MP 內嵌媒體像素上限，防止小檔 PNG 炸彈於壓縮 DOCX/PPTX 時撐爆 RAM
MAX_PDF_TO_PPTX_PAGES = 120
MAX_PDF_TO_PPTX_LONG_EDGE_PX = 2048
MAX_TXT_TO_DOCX_LINES = 20_000
MAX_TXT_TO_PDF_LINES = 15_000
MAX_RENDER_PDF_PAGES = 200
_XML_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff\ufffe\uffff]")


def _read_zip_member_bounded(zin: zipfile.ZipFile, info: zipfile.ZipInfo, max_bytes: int) -> bytes:
    """分塊（64 KB）串流讀取 ZIP 項目，一旦實際展開位元組超過 max_bytes 即刻中止，防偽造標頭壓縮炸彈 OOM。"""
    limit = max(0, int(max_bytes))
    chunks: list[bytes] = []
    total = 0
    with zin.open(info, "r") as fp:
        while True:
            buf = fp.read(65536)
            if not buf:
                break
            total += len(buf)
            if total > limit:
                raise ValueError("檔案解壓後實際體積超過安全上限（疑似偽造標頭壓縮炸彈），為保護 1C1G 記憶體已即時中止。")
            chunks.append(buf)
    return b"".join(chunks)


def _effective_doc_timeout() -> int:
    total = int(getattr(runtime_config.get(), "job_timeout_seconds", 600) or 600)
    return max(60, total - 10)

PDF_COMPRESS_PRESETS = {
    "high": {"gs": "/printer", "dpi": 180, "jpeg_q": 82, "ooxml_dim": 1920, "ooxml_q": 84},
    "balanced": {"gs": "/ebook", "dpi": 130, "jpeg_q": 68, "ooxml_dim": 1440, "ooxml_q": 70},
    "small": {"gs": "/screen", "dpi": 96, "jpeg_q": 50, "ooxml_dim": 1024, "ooxml_q": 52},
}


def _lower_priority() -> None:
    try:
        os.nice(10)
    except OSError:
        pass


def _kill_proc_group(proc: subprocess.Popen[Any]) -> None:
    if proc.poll() is not None:
        return
    try:
        if os.name == "posix" and proc.pid:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                return
            except ProcessLookupError:
                return
            except Exception:
                pass
        proc.kill()
    except Exception:
        pass


def _run_cmd(
    cmd: list[str],
    env: dict[str, str] | None = None,
    timeout: int | None = None,
    job: JobRecord | None = None,
) -> subprocess.CompletedProcess[str]:
    if job and job.is_cancelled():
        raise JobCancelledError("任務已手動中止。")
    eff_timeout = _effective_doc_timeout() if timeout is None else max(30, int(timeout))
    popen_kwargs: dict[str, Any] = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "env": env,
    }
    if os.name == "posix":
        popen_kwargs["start_new_session"] = True
        popen_kwargs["preexec_fn"] = _lower_priority

    proc = subprocess.Popen(cmd, **popen_kwargs)
    if job is not None:
        job.register_process(proc)
    deadline = time.monotonic() + eff_timeout
    try:
        while True:
            if job and job.is_cancelled():
                _kill_proc_group(proc)
                try:
                    proc.wait(timeout=3)
                except Exception:
                    pass
                raise JobCancelledError("任務已手動中止。")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                _kill_proc_group(proc)
                try:
                    proc.communicate(timeout=3)
                except Exception:
                    pass
                raise TimeoutError(
                    f"文件轉檔超過 {eff_timeout} 秒逾時中止，可請管理員在後台調高「單筆任務逾時秒數」後重試。"
                )
            try:
                stdout_txt, stderr_txt = proc.communicate(timeout=min(0.5, remaining))
                if job and job.is_cancelled():
                    raise JobCancelledError("任務已手動中止。")
                return subprocess.CompletedProcess(cmd, proc.returncode, stdout_txt, stderr_txt)
            except subprocess.TimeoutExpired:
                continue
    except Exception:
        _kill_proc_group(proc)
        raise
    finally:
        for pipe in (getattr(proc, "stdout", None), getattr(proc, "stderr", None)):
            if pipe is not None:
                try:
                    pipe.close()
                except Exception:
                    pass
        if job is not None:
            job.unregister_process(proc)


def _run_libreoffice(src: Path, target_ext: str, out_dir: Path, *, job: JobRecord | None = None) -> Path:
    """以獨立暫存設定檔單次喚起 LibreOffice Headless，支援即時 killpg 中止，轉完立即退還所有記憶體。"""
    lo_bin = find_libreoffice()
    if not lo_bin:
        raise RuntimeError("系統未安裝 LibreOffice。")

    profile_dir = Path(tempfile.mkdtemp(prefix="lo_prof_", dir=str(out_dir)))
    try:
        env = os.environ.copy()
        env["HOME"] = str(profile_dir)
        cmd = [
            lo_bin,
            "--headless",
            "--nologo",
            "--nodefault",
            "--norestore",
            "--nofirststartwizard",
            f"-env:UserInstallation=file://{profile_dir}",
            "--convert-to",
            target_ext,
            "--outdir",
            str(out_dir),
            str(src),
        ]
        proc = _run_cmd(cmd, env=env, job=job)
        expected = out_dir / f"{src.stem}.{target_ext}"
        if proc.returncode != 0 or not expected.is_file():
            err_msg = (proc.stderr or proc.stdout or "").strip().splitlines()
            tail = err_msg[-1] if err_msg else "LibreOffice 轉檔失敗"
            raise RuntimeError(f"LibreOffice 轉換失敗：{tail}")
        return expected
    finally:
        shutil.rmtree(profile_dir, ignore_errors=True)


def _run_textutil(src: Path, target_ext: str, dst: Path, *, job: JobRecord | None = None) -> Path:
    """macOS 系統內建 textutil 備援，用於無 LibreOffice 環境下的 DOC ↔ DOCX 互轉。"""
    tu_bin = find_textutil()
    if not tu_bin:
        raise RuntimeError("系統未安裝 LibreOffice 或 textutil。")
    proc = _run_cmd([tu_bin, "-convert", target_ext, "-output", str(dst), str(src)], job=job)
    if proc.returncode != 0 or not dst.is_file():
        raise RuntimeError(f"textutil 轉換失敗：{proc.stderr.strip() or '未知錯誤'}")
    return dst


def _compress_pdf_ghostscript(src: Path, dst: Path, gs_setting: str, *, job: JobRecord | None = None) -> bool:
    gs_bin = find_ghostscript()
    if not gs_bin:
        return False
    cmd = [
        gs_bin,
        "-sDEVICE=pdfwrite",
        "-dCompatibilityLevel=1.4",
        f"-dPDFSETTINGS={gs_setting}",
        "-dNOPAUSE",
        "-dQUIET",
        "-dBATCH",
        "-dNumRenderingThreads=1",
        f"-sOutputFile={dst}",
        str(src),
    ]
    proc = _run_cmd(cmd, job=job)
    return proc.returncode == 0 and dst.is_file() and dst.stat().st_size > 0


def _open_unlocked_pdf(src: Path) -> fitz.Document:
    """安全開啟 PDF 並預檢加密與損毀狀態，避免浪費 Ghostscript／OCR 算力或回傳英文原生例外。"""
    try:
        doc = fitz.open(str(src))
    except (fitz.FileDataError, RuntimeError, ValueError, OSError):
        raise ValueError("無法開啟此 PDF，檔案可能已損毀或格式不完整。")
    if doc.needs_pass:
        doc.close()
        raise ValueError("此 PDF 已受密碼保護，請先至「PDF 工具箱 → 解除密碼」移除密碼後再轉換或壓縮。")
    return doc


def _compress_pdf_pymupdf(
    src: Path,
    dst: Path,
    max_dpi: int,
    jpeg_q: int,
    *,
    job: JobRecord | None = None,
) -> None:
    """純 PyMuPDF 低記憶體 PDF 壓縮：重取樣過大內嵌影像並進行流壓縮與垃圾回收（支援即時進度與中止）。"""
    doc = _open_unlocked_pdf(src)
    try:
        processed_xrefs: set[int] = set()
        max_px = max(600, int(11.7 * max_dpi))
        total_pages = max(1, len(doc))

        for p_idx, page in enumerate(doc):
            if job and job.is_cancelled():
                raise JobCancelledError("任務已手動中止。")
            for img_info in page.get_images(full=True):
                xref = img_info[0]
                smask = img_info[1]
                if xref in processed_xrefs or smask != 0:
                    continue
                processed_xrefs.add(xref)
                try:
                    extracted = doc.extract_image(xref)
                    if not extracted or not extracted.get("image"):
                        continue
                    raw_bytes = extracted["image"]
                    if len(raw_bytes) < 24 * 1024:
                        continue
                    with Image.open(io.BytesIO(raw_bytes)) as pil_img:
                        w, h = pil_img.size
                        if w * h > MAX_OOXML_IMAGE_PIXELS:
                            continue
                        if pil_img.mode in ("RGBA", "LA", "PA"):
                            continue
                        rgb = pil_img.convert("RGB") if pil_img.mode != "RGB" else pil_img
                        try:
                            if max(w, h) > max_px:
                                rgb.thumbnail((max_px, max_px), Image.Resampling.LANCZOS)
                            buf = io.BytesIO()
                            rgb.save(buf, format="JPEG", quality=jpeg_q, optimize=True)
                            new_bytes = buf.getvalue()
                            if len(new_bytes) < int(len(raw_bytes) * 0.92):
                                page.replace_image(xref, stream=new_bytes)
                        finally:
                            if rgb is not pil_img:
                                try:
                                    rgb.close()
                                except Exception:
                                    pass
                except Exception:
                    continue
            if job is not None:
                job.progress_pct = min(92, max(5, int(((p_idx + 1) / total_pages) * 92)))
                job.progress_detail = f"已掃描壓縮第 {p_idx + 1} / {total_pages} 頁"

        doc.save(
            str(dst),
            garbage=4,
            deflate=True,
            deflate_images=True,
            deflate_fonts=True,
            clean=True,
        )
    finally:
        doc.close()


def _compress_pdf(
    src: Path,
    dst: Path,
    preset_key: str,
    *,
    job: JobRecord | None = None,
) -> tuple[str, str | None]:
    # 先預檢加密／損毀，避免在無效檔案上白耗 Ghostscript 1C1G CPU
    probe_doc = _open_unlocked_pdf(src)
    probe_doc.close()
    cfg = PDF_COMPRESS_PRESETS.get(preset_key, PDF_COMPRESS_PRESETS["balanced"])
    orig_size = src.stat().st_size

    gs_candidate = dst.with_name("_gs_out.pdf")
    engine = "PyMuPDF 智慧壓縮"
    try:
        used_gs = _compress_pdf_ghostscript(src, gs_candidate, cfg["gs"], job=job)
        if used_gs:
            engine = f"Ghostscript ({cfg['gs']})"
            shutil.move(str(gs_candidate), str(dst))
        else:
            gs_candidate.unlink(missing_ok=True)
            _compress_pdf_pymupdf(src, dst, cfg["dpi"], cfg["jpeg_q"], job=job)
    finally:
        gs_candidate.unlink(missing_ok=True)

    # 若原檔已經是極精簡的純文字向量 PDF，壓完反而變大就自動保留較小版本
    if dst.stat().st_size >= orig_size:
        shutil.copy2(src, dst)
        return engine, "此 PDF 結構已相當精簡，自動保留最小原始版本"
    return engine, None


def _compress_ooxml(
    src: Path,
    dst: Path,
    preset_key: str,
    *,
    job: JobRecord | None = None,
) -> tuple[str, str | None]:
    """無損結構壓縮 DOCX/PPTX：內建 ZIP 炸彈與路徑穿越防禦，僅瘦身內嵌媒體並以智慧壓縮層級重封裝。"""
    cfg = PDF_COMPRESS_PRESETS.get(preset_key, PDF_COMPRESS_PRESETS["balanced"])
    max_dim = cfg["ooxml_dim"]
    jpeg_q = cfg["ooxml_q"]
    media_compressed = 0
    total_uncompressed = 0
    already_compressed_exts = {"jpg", "jpeg", "png", "webp", "gif", "mp3", "m4a", "mp4"}

    try:
        with zipfile.ZipFile(src, "r") as zin:
            infos = zin.infolist()
            if len(infos) > MAX_OOXML_ENTRIES:
                raise ValueError(f"檔案內部結構項目過多（超過 {MAX_OOXML_ENTRIES} 個），為保護伺服器安全已拒絕處理。")

            total_items = max(1, len(infos))
            with zipfile.ZipFile(dst, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zout:
                for idx, item in enumerate(infos):
                    if job and job.is_cancelled():
                        raise JobCancelledError("任務已手動中止。")
                    norm_member = item.filename.replace("\\", "/")
                    if norm_member.startswith("/") or ".." in norm_member.split("/"):
                        raise ValueError("檔案封裝內含非法路徑（路徑穿越），已攔截處理。")
                    if item.file_size > MAX_OOXML_UNCOMPRESSED_BYTES or (total_uncompressed + item.file_size) > MAX_OOXML_UNCOMPRESSED_BYTES:
                        raise ValueError("檔案解壓後體積過大（疑似壓縮炸彈），為保護 1C1G 記憶體已中止處理。")

                    remaining_budget = MAX_OOXML_UNCOMPRESSED_BYTES - total_uncompressed
                    data = _read_zip_member_bounded(zin, item, remaining_budget)
                    total_uncompressed += len(data)

                    lower_name = norm_member.lower()
                    is_media = lower_name.startswith(("word/media/", "ppt/media/"))
                    ext = Path(lower_name).suffix.lstrip(".")
                    if is_media and ext in ("jpg", "jpeg", "png", "webp", "bmp") and len(data) > 16 * 1024:
                        try:
                            with Image.open(io.BytesIO(data)) as img:
                                if img.width * img.height > MAX_OOXML_IMAGE_PIXELS:
                                    raise ValueError("skip_huge_embedded_image")
                                out_buf = io.BytesIO()
                                created_imgs: list[Image.Image] = []
                                try:
                                    work = img.copy()
                                    created_imgs.append(work)
                                    if max(work.size) > max_dim:
                                        work.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
                                    if ext in ("jpg", "jpeg"):
                                        has_alpha = work.mode in ("RGBA", "LA", "PA") or (
                                            work.mode == "P" and "transparency" in work.info
                                        )
                                        if has_alpha:
                                            rgba = work.convert("RGBA")
                                            created_imgs.append(rgba)
                                            bg = Image.new("RGB", rgba.size, (255, 255, 255))
                                            created_imgs.append(bg)
                                            bg.paste(rgba, mask=rgba.split()[3])
                                            work = bg
                                        elif work.mode != "RGB":
                                            work = work.convert("RGB")
                                            created_imgs.append(work)
                                        work.save(out_buf, format="JPEG", quality=jpeg_q, optimize=True)
                                    elif ext == "png":
                                        if work.mode in ("RGB", "RGBA") and preset_key != "high":
                                            colors = 128 if preset_key == "small" else 256
                                            method = (
                                                Image.Quantize.FASTOCTREE
                                                if work.mode == "RGBA"
                                                else Image.Quantize.MEDIANCUT
                                            )
                                            work = work.quantize(colors=colors, method=method)
                                            created_imgs.append(work)
                                        work.save(out_buf, format="PNG", optimize=True, compress_level=9)
                                    elif ext == "webp":
                                        work.save(out_buf, format="WEBP", quality=jpeg_q, method=4)
                                    elif ext == "bmp":
                                        work.save(out_buf, format="BMP")
                                finally:
                                    for cimg in created_imgs:
                                        try:
                                            cimg.close()
                                        except Exception:
                                            pass
                                candidate = out_buf.getvalue()
                                if 0 < len(candidate) < len(data):
                                    data = candidate
                                    media_compressed += 1
                        except Exception:
                            pass

                    # 已壓縮影像直接 ZIP_STORED 省去 1C1G 無效 CPU；XML／文字則走最高壓縮等級 9
                    zi = zipfile.ZipInfo(item.filename, date_time=item.date_time)
                    zi.compress_type = (
                        zipfile.ZIP_STORED
                        if (is_media and ext in already_compressed_exts)
                        else zipfile.ZIP_DEFLATED
                    )
                    zout.writestr(zi, data)
                    if job is not None and (idx % 5 == 0 or idx == total_items - 1):
                        job.progress_pct = min(95, max(5, int(((idx + 1) / total_items) * 95)))
                        job.progress_detail = f"已處理封裝元件 {idx + 1} / {total_items}"
    except zipfile.BadZipFile:
        dst.unlink(missing_ok=True)
        raise ValueError("檔案封裝已損毀，不是有效的 DOCX / PPTX 格式。")
    except RuntimeError:
        dst.unlink(missing_ok=True)
        raise ValueError("此 Office 檔案已加密或封裝異常，無法進行壓縮處理。")
    except Exception:
        dst.unlink(missing_ok=True)
        raise

    if dst.stat().st_size >= src.stat().st_size:
        shutil.copy2(src, dst)
        return "OOXML 媒體壓縮引擎", "檔案內圖片不多或已壓縮過，保留最小原始版本"
    note = f"已重新壓縮內嵌圖片 {media_compressed} 張並最高等級封裝" if media_compressed else "已完成 ZIP 結構最高等級封裝"
    return "OOXML 媒體壓縮引擎", note


def _pdf_to_docx(
    src: Path,
    dst: Path,
    work_dir: Path,
    pdf_mode: str = "auto",
    llm_override: dict[str, Any] | None = None,
    *,
    allow_ocr: bool = True,
    allow_server_llm: bool = True,
    job: JobRecord | None = None,
) -> tuple[str, str | None]:
    from app.converters.pdf_word import convert_pdf_to_docx

    return convert_pdf_to_docx(
        src,
        dst,
        work_dir,
        pdf_mode=pdf_mode,
        llm_override=llm_override,
        allow_ocr=allow_ocr,
        allow_server_llm=allow_server_llm,
        job=job,
    )


def _pdf_to_pptx(src: Path, dst: Path, *, job: JobRecord | None = None) -> tuple[str, str | None]:
    """將 PDF 每頁高清晰轉為對應比例投影片，並把頁面文字寫入簡報備忘稿供搜尋複製（支援進度與即時中止）。"""
    pdf = _open_unlocked_pdf(src)
    try:
        total_pages = len(pdf)
        if total_pages == 0:
            raise ValueError("PDF 沒有任何頁面。")
        if total_pages > MAX_PDF_TO_PPTX_PAGES:
            raise ValueError(
                f"PDF 共 {total_pages} 頁，超過單次轉簡報上限（{MAX_PDF_TO_PPTX_PAGES} 頁），"
                "為保護 1C1G 記憶體請先至「PDF 工具箱 → 每 N 頁拆檔」分批處理。"
            )

        first_rect = pdf[0].rect
        w_in = max(4.0, min(13.333, first_rect.width / 72.0))
        ratio = first_rect.height / first_rect.width if first_rect.width > 0 else 0.75
        h_in = max(3.0, min(13.333, w_in * ratio))

        prs = Presentation()
        prs.slide_width = Inches(w_in)
        prs.slide_height = Inches(h_in)
        blank_layout = prs.slide_layouts[6]

        # 頁數過多時自動微調 DPI 並夾緊超大工程海報長邊 ≤ 2048 px，保護 1C1G 記憶體
        base_dpi = 150 if total_pages <= 25 else 120

        for idx, page in enumerate(pdf):
            if job is not None and job.is_cancelled():
                raise JobCancelledError("任務已手動中止。")
            prect = page.rect
            long_pt = max(1.0, prect.width, prect.height)
            zoom = min(base_dpi / 72.0, MAX_PDF_TO_PPTX_LONG_EDGE_PX / long_pt)
            zoom = max(0.25, zoom)
            slide = prs.slides.add_slide(blank_layout)
            pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
            img_bytes = pix.tobytes("jpeg", jpg_quality=85)
            slide.shapes.add_picture(
                io.BytesIO(img_bytes),
                Inches(0),
                Inches(0),
                width=prs.slide_width,
                height=prs.slide_height,
            )
            extracted_text = _XML_CTRL_RE.sub("", (page.get_text("text") or "")).strip()
            if extracted_text:
                slide.notes_slide.notes_text_frame.text = extracted_text[:4000]
            pix = None
            if job is not None:
                job.progress_pct = min(95, max(5, int(((idx + 1) / total_pages) * 95)))
                job.progress_detail = f"已產生第 {idx + 1} / {total_pages} 張投影片"

        prs.save(str(dst))
        return "PyMuPDF + python-pptx", f"共轉換 {total_pages} 頁投影片（原始文字已附於備忘稿）"
    finally:
        pdf.close()


def _detect_cjk_font_file() -> str | None:
    """本機無 LibreOffice 備援渲染 PDF 時，優先尋找系統繁體中文字型避免亂碼方塊。"""
    candidates = [
        "/System/Library/Fonts/STHeiti Light.ttc",
        "/System/Library/Fonts/STHeiti Medium.ttc",
        "/System/Library/Fonts/PingFang.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    ]
    for path in candidates:
        if Path(path).is_file():
            return path
    return None


def _fallback_docx_to_pdf(src: Path, dst: Path) -> tuple[str, str]:
    """無 LibreOffice 環境（如本機開發）的輕量 DOCX → PDF 備援渲染器。"""
    docx = DocxDocument(str(src))
    parts: list[str] = []
    for para in docx.paragraphs:
        text = para.text.strip()
        if not text:
            continue
        style_name = (para.style.name or "").lower() if para.style else ""
        escaped = html.escape(text)
        if "heading 1" in style_name or "title" in style_name:
            parts.append(f"<h1>{escaped}</h1>")
        elif "heading 2" in style_name:
            parts.append(f"<h2>{escaped}</h2>")
        elif "heading 3" in style_name:
            parts.append(f"<h3>{escaped}</h3>")
        else:
            parts.append(f"<p>{escaped}</p>")

    for table in docx.tables:
        rows_html: list[str] = []
        for row in table.rows:
            cells = "".join(f"<td>{html.escape(cell.text.strip())}</td>" for cell in row.cells)
            rows_html.append(f"<tr>{cells}</tr>")
        if rows_html:
            parts.append(f"<table>{''.join(rows_html)}</table>")

    body = "\n".join(parts) or "<p>(空白文件)</p>"
    html_doc = f"""<!doctype html>
<html><head><meta charset="utf-8"><style>
body {{ font-family: sans-serif; font-size: 11pt; line-height: 1.65; color: #111827; }}
h1 {{ font-size: 18pt; margin: 14pt 0 8pt; }}
h2 {{ font-size: 14pt; margin: 12pt 0 6pt; }}
h3 {{ font-size: 12pt; margin: 10pt 0 4pt; }}
p {{ margin: 0 0 8pt; }}
table {{ width: 100%; border-collapse: collapse; margin: 10pt 0; }}
td {{ border: 0.5pt solid #94a3b8; padding: 5pt 6pt; }}
</style></head><body>{body}</body></html>"""

    out_pdf = fitz.open()
    try:
        # 使用 PyMuPDF 內建 china-ts/cjk 支援逐段排版，確保繁中完全正常顯示
        cjk_font = _detect_cjk_font_file()
        if cjk_font:
            story_css = ""
            # 以純文字排版器寫入確保 CJK 零方塊，若為純英文則用 Story 享有豐富 HTML 表格排版
            has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in body)
            if not has_cjk:
                story = fitz.Story(html=html_doc, user_css=story_css)
                mediabox = fitz.paper_rect("a4")
                where = mediabox + (50, 50, -50, -50)
                writer = fitz.DocumentWriter(str(dst))
                try:
                    more = 1
                    rendered_pages = 0
                    while more and rendered_pages < MAX_RENDER_PDF_PAGES:
                        dev = writer.begin_page(mediabox)
                        more, _ = story.place(where)
                        story.draw(dev)
                        writer.end_page()
                        rendered_pages += 1
                finally:
                    writer.close()
                return "PyMuPDF 輕量引擎（備援模式）", "本機未裝 LibreOffice，已改用輕量備援模式轉出（部署 Docker 後將自動切換 LibreOffice 完整排版）"

        # 含中文時直接嵌入系統 CJK 字型或內建 china-t 字型，確保零亂碼
        font_kwargs: dict[str, Any] = {"fontname": "china-t"}
        font_file_arg = cjk_font if cjk_font and not cjk_font.endswith(".ttc") else None
        if font_file_arg:
            font_kwargs = {"fontname": "cjkf", "fontfile": font_file_arg}

        lines: list[tuple[str, float]] = []
        for para in docx.paragraphs:
            txt = para.text.strip()
            if not txt:
                continue
            sname = (para.style.name or "").lower() if para.style else ""
            size = 16.0 if ("heading 1" in sname or "title" in sname) else (13.0 if "heading" in sname else 11.0)
            lines.append((txt, size))
        for table in docx.tables:
            for row in table.rows:
                row_txt = " | ".join(c.text.strip().replace("\n", " ") for c in row.cells)
                if row_txt.strip(" |"):
                    lines.append((row_txt, 10.0))

        if not lines:
            lines.append(("(空白文件)", 11.0))

        page = out_pdf.new_page(width=595, height=842)
        y = 54.0
        margin_x = 50.0
        max_w = 595.0 - margin_x * 2
        hit_page_cap = False
        for txt, fsize in lines:
            if hit_page_cap:
                break
            est_chars = max(16, int(max_w / (fsize * 0.95)))
            wrapped = [txt[i : i + est_chars] for i in range(0, len(txt), est_chars)] or [txt]
            line_h = fsize * 1.6
            for seg in wrapped:
                if y + line_h > 790:
                    if len(out_pdf) >= MAX_RENDER_PDF_PAGES:
                        hit_page_cap = True
                        break
                    page = out_pdf.new_page(width=595, height=842)
                    y = 54.0
                page.insert_text((margin_x, y), seg, fontsize=fsize, **font_kwargs)
                y += line_h
            y += fsize * 0.45

        out_pdf.save(str(dst), deflate=True)
    finally:
        out_pdf.close()

    return (
        "PyMuPDF 輕量引擎（備援模式）",
        "本機未裝 LibreOffice，已改用輕量備援模式轉出（部署 Docker 後將自動切換 LibreOffice 完整排版）",
    )


def _fallback_pptx_to_pdf(src: Path, dst: Path) -> tuple[str, str]:
    """無 LibreOffice 環境的輕量 PPTX → PDF 備援渲染器。"""
    prs = Presentation(str(src))
    slide_w = (prs.slide_width / 914400.0) * 72.0 if prs.slide_width else 960.0
    slide_h = (prs.slide_height / 914400.0) * 72.0 if prs.slide_height else 540.0

    out_pdf = fitz.open()
    try:
        if len(prs.slides) == 0:
            out_pdf.new_page(width=slide_w, height=slide_h)
        for slide in prs.slides:
            page = out_pdf.new_page(width=slide_w, height=slide_h)
            for shape in slide.shapes:
                x0 = (shape.left / 914400.0) * 72.0 if shape.left is not None else 36.0
                y0 = (shape.top / 914400.0) * 72.0 if shape.top is not None else 36.0
                w = (shape.width / 914400.0) * 72.0 if shape.width is not None else slide_w - 72.0
                h = (shape.height / 914400.0) * 72.0 if shape.height is not None else 60.0
                rect = fitz.Rect(x0, y0, max(x0 + 20, x0 + w), max(y0 + 20, y0 + h))

                if shape.shape_type == 13 and hasattr(shape, "image"):  # PICTURE
                    try:
                        page.insert_image(rect, stream=shape.image.blob)
                    except Exception:
                        pass
                elif shape.has_text_frame:
                    txt = shape.text_frame.text.strip()
                    if txt:
                        page.insert_textbox(
                            rect,
                            txt,
                            fontsize=16 if y0 < slide_h * 0.25 else 12,
                            fontname="china-t",
                            color=(0.1, 0.12, 0.16),
                        )
        out_pdf.save(str(dst), deflate=True)
    finally:
        out_pdf.close()

    return (
        "PyMuPDF + python-pptx（備援模式）",
        "本機未裝 LibreOffice，已改用輕量備援模式轉出（部署 Docker 後將自動切換 LibreOffice 完整排版）",
    )


def _office_to_pdf(
    src: Path,
    src_ext: str,
    work_dir: Path,
    *,
    job: JobRecord | None = None,
) -> tuple[Path, str, str | None]:
    if find_libreoffice():
        out = _run_libreoffice(src, "pdf", work_dir, job=job)
        return out, "LibreOffice Headless", None

    dst = work_dir / f"{src.stem}.pdf"
    if src_ext == "docx":
        engine, note = _fallback_docx_to_pdf(src, dst)
        return dst, engine, note
    if src_ext == "doc":
        if find_textutil():
            mid_docx = work_dir / f"{src.stem}_mid.docx"
            _run_textutil(src, "docx", mid_docx, job=job)
            engine, note = _fallback_docx_to_pdf(mid_docx, dst)
            mid_docx.unlink(missing_ok=True)
            return dst, f"textutil + {engine}", note
        raise RuntimeError("轉換舊版 .doc 需安裝 LibreOffice（使用隨附 Docker 部署即可原生支援）。")
    if src_ext == "pptx":
        engine, note = _fallback_pptx_to_pdf(src, dst)
        return dst, engine, note
    if src_ext == "ppt":
        raise RuntimeError("轉換舊版 .ppt 需安裝 LibreOffice（使用隨附 Docker 部署即可原生支援）。")
    raise ValueError(f"不支援的來源文件格式：.{src_ext}")


def _convert_docx_to_doc(
    src: Path,
    dst: Path,
    work_dir: Path,
    *,
    job: JobRecord | None = None,
) -> tuple[str, str | None]:
    if find_libreoffice():
        lo_out = _run_libreoffice(src, "doc", work_dir, job=job)
        if lo_out != dst:
            shutil.move(str(lo_out), str(dst))
        return "LibreOffice Headless", None
    if find_textutil():
        _run_textutil(src, "doc", dst, job=job)
        return "macOS textutil", None
    raise RuntimeError("匯出舊版 .doc 格式需要 LibreOffice（透過隨附 Docker 部署即可原生支援）。")


def _convert_doc_to_docx(
    src: Path,
    dst: Path,
    work_dir: Path,
    *,
    job: JobRecord | None = None,
) -> tuple[str, str | None]:
    if find_libreoffice():
        lo_out = _run_libreoffice(src, "docx", work_dir, job=job)
        if lo_out != dst:
            shutil.move(str(lo_out), str(dst))
        return "LibreOffice Headless", None
    if find_textutil():
        _run_textutil(src, "docx", dst, job=job)
        return "macOS textutil", None
    raise RuntimeError("解析舊版 .doc 格式需要 LibreOffice（透過隨附 Docker 部署即可原生支援）。")


_SCRIPT_STYLE_RE = re.compile(r"<(script|style|iframe|object|embed)\b[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)


def _read_text_smart(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "cp950", "big5", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


class _HtmlToTextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._skip = 0
        self._chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in ("script", "style"):
            self._skip += 1
        elif t in ("p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6"):
            self._chunks.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in ("script", "style") and self._skip > 0:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if self._skip == 0 and data:
            self._chunks.append(data)

    def get_text(self) -> str:
        joined = "".join(self._chunks)
        lines = [ln.strip() for ln in joined.splitlines()]
        return "\n".join(ln for ln in lines if ln)


class _HtmlBlockParser(HTMLParser):
    """將 HTML 解析為具語意結構的區塊清單（h1-h3 / p / li / blockquote / hr / table），供繁中 PDF 精準排版。"""

    def __init__(self) -> None:
        super().__init__()
        self._skip = 0
        self.blocks: list[dict[str, Any]] = []
        self._cur_kind: str | None = None
        self._buf: list[str] = []
        self._in_table = False
        self._cur_table: list[tuple[bool, list[str]]] = []
        self._cur_row: list[str] = []
        self._cur_row_is_hdr = False
        self._in_cell = False
        self._cell_buf: list[str] = []

    def _flush_text(self) -> None:
        txt = " ".join("".join(self._buf).split()).strip()
        if txt:
            self.blocks.append({"kind": self._cur_kind or "p", "text": txt})
        self._buf = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in ("script", "style", "head", "title"):
            self._skip += 1
            return
        if self._skip > 0:
            return
        if t == "table":
            self._flush_text()
            self._in_table = True
            self._cur_table = []
        elif self._in_table and t == "tr":
            self._cur_row = []
            self._cur_row_is_hdr = False
        elif self._in_table and t in ("th", "td"):
            self._in_cell = True
            self._cell_buf = []
            if t == "th":
                self._cur_row_is_hdr = True
        elif t == "hr":
            self._flush_text()
            self.blocks.append({"kind": "hr"})
        elif t in ("h1", "h2", "h3", "h4", "p", "li", "blockquote", "pre"):
            self._flush_text()
            self._cur_kind = "h3" if t == "h4" else t
        elif t == "br":
            if self._in_cell:
                self._cell_buf.append(" ")
            else:
                self._flush_text()

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("script", "style", "head", "title"):
            if self._skip > 0:
                self._skip -= 1
            return
        if self._skip > 0:
            return
        if self._in_table and t in ("th", "td") and self._in_cell:
            self._cur_row.append(" ".join("".join(self._cell_buf).split()).strip())
            self._in_cell = False
        elif self._in_table and t == "tr":
            if self._cur_row:
                self._cur_table.append((self._cur_row_is_hdr, self._cur_row))
            self._cur_row = []
        elif t == "table" and self._in_table:
            if self._cur_table:
                self.blocks.append({"kind": "table", "rows": self._cur_table})
            self._in_table = False
            self._cur_table = []
        elif t in ("h1", "h2", "h3", "h4", "p", "li", "blockquote", "pre"):
            self._flush_text()
            self._cur_kind = None

    def handle_data(self, data: str) -> None:
        if self._skip > 0 or not data:
            return
        if self._in_cell:
            self._cell_buf.append(data)
        else:
            self._buf.append(data)

    def finish(self) -> list[dict[str, Any]]:
        self._flush_text()
        return self.blocks


def _render_structured_html_to_pdf(
    sanitized_html: str,
    dst: Path,
    *,
    job: JobRecord | None = None,
) -> bool:
    """將繁中／多語系 HTML 依標題階層、清單、引用區塊、分隔線與原生表格格線排版為 A4 PDF（具頁數上限防 OOM）。"""
    parser = _HtmlBlockParser()
    parser.feed(sanitized_html)
    blocks = parser.finish()
    if not blocks:
        _render_lines_to_pdf([("(空白網頁文件)", 11.0)], dst, job=job)
        return False

    cjk_font = _detect_cjk_font_file()
    font_kwargs: dict[str, Any] = {"fontname": "china-t"}
    if cjk_font and not cjk_font.endswith(".ttc"):
        font_kwargs = {"fontname": "cjkf", "fontfile": cjk_font}

    page_w, page_h = 595.28, 841.89
    margin_x = 46.0
    max_w = page_w - margin_x * 2
    out_pdf = fitz.open()
    truncated = False
    try:
        page = out_pdf.new_page(width=page_w, height=page_h)
        y = 52.0

        def _ensure_space(need_h: float) -> bool:
            nonlocal page, y, truncated
            if y + need_h > page_h - 48.0:
                if len(out_pdf) >= MAX_RENDER_PDF_PAGES:
                    truncated = True
                    return False
                page = out_pdf.new_page(width=page_w, height=page_h)
                y = 52.0
            return True

        def _wrap_text(txt: str, fsize: float, avail_w: float) -> list[str]:
            est = max(12, int(avail_w / (fsize * 0.92)))
            return [txt[i : i + est] for i in range(0, len(txt), est)] or [txt]

        for b_idx, blk in enumerate(blocks):
            if truncated:
                break
            if job is not None and b_idx % 25 == 0 and job.is_cancelled():
                raise JobCancelledError("任務已手動中止。")
            kind = blk["kind"]
            if kind == "hr":
                if not _ensure_space(16.0):
                    break
                page.draw_line((margin_x, y), (page_w - margin_x, y), color=(0.78, 0.82, 0.88), width=0.8)
                y += 14.0
                continue

            if kind == "table":
                trows: list[tuple[bool, list[str]]] = blk["rows"][:200]
                ncols = max(1, min(10, max(len(r[1]) for r in trows)))
                col_w = max_w / ncols
                row_h = 20.0
                fsize = 9.0
                max_ch = max(5, int((col_w - 8) / (fsize * 0.78)))
                y += 4.0
                for r_i, (is_hdr, cells) in enumerate(trows):
                    if not _ensure_space(row_h + 2.0):
                        break
                    fill = (0.91, 0.94, 0.99) if (is_hdr or r_i == 0) else ((0.975, 0.985, 0.995) if r_i % 2 == 1 else (1.0, 1.0, 1.0))
                    page.draw_rect(fitz.Rect(margin_x, y, margin_x + max_w, y + row_h), color=(0.8, 0.84, 0.9), fill=fill, width=0.5)
                    for c in range(ncols):
                        x0 = margin_x + c * col_w
                        if c > 0:
                            page.draw_line((x0, y), (x0, y + row_h), color=(0.8, 0.84, 0.9), width=0.5)
                        val = cells[c] if c < len(cells) else ""
                        if len(val) > max_ch:
                            val = val[: max(1, max_ch - 1)] + "…"
                        if val:
                            page.insert_text((x0 + 4.0, y + row_h - 6.0), val, fontsize=fsize, color=(0.1, 0.14, 0.2), **font_kwargs)
                    y += row_h
                y += 10.0
                continue

            txt = blk["text"]
            if kind in ("h1", "h2", "h3"):
                fsize = 17.5 if kind == "h1" else (14.5 if kind == "h2" else 12.5)
                y += 6.0 if y > 56.0 else 0.0
                segs = _wrap_text(txt, fsize, max_w)
                line_h = fsize * 1.45
                if not _ensure_space(line_h * len(segs) + 10.0):
                    break
                for seg in segs:
                    page.insert_text((margin_x, y + fsize), seg, fontsize=fsize, color=(0.06, 0.12, 0.28), **font_kwargs)
                    y += line_h
                if kind == "h1":
                    page.draw_line((margin_x, y + 2.0), (page_w - margin_x, y + 2.0), color=(0.11, 0.31, 0.85), width=1.1)
                    y += 8.0
                else:
                    y += 4.0
            elif kind == "blockquote":
                fsize = 10.5
                segs = _wrap_text(txt, fsize, max_w - 22.0)
                line_h = fsize * 1.5
                box_h = len(segs) * line_h + 10.0
                if not _ensure_space(box_h + 6.0):
                    break
                page.draw_rect(fitz.Rect(margin_x, y, margin_x + max_w, y + box_h), fill=(0.95, 0.97, 0.995), width=0)
                page.draw_rect(fitz.Rect(margin_x, y, margin_x + 3.2, y + box_h), fill=(0.11, 0.31, 0.85), width=0)
                ty = y + 5.0
                for seg in segs:
                    page.insert_text((margin_x + 12.0, ty + fsize), seg, fontsize=fsize, color=(0.24, 0.3, 0.4), **font_kwargs)
                    ty += line_h
                y += box_h + 8.0
            elif kind == "li":
                fsize = 10.8
                segs = _wrap_text(f"•  {txt}", fsize, max_w - 14.0)
                line_h = fsize * 1.5
                for seg in segs:
                    if not _ensure_space(line_h):
                        break
                    page.insert_text((margin_x + 12.0, y + fsize), seg, fontsize=fsize, color=(0.12, 0.16, 0.22), **font_kwargs)
                    y += line_h
                y += 3.0
            else:
                fsize = 10.8
                segs = _wrap_text(txt, fsize, max_w)
                line_h = fsize * 1.52
                for seg in segs:
                    if not _ensure_space(line_h):
                        break
                    page.insert_text((margin_x, y + fsize), seg, fontsize=fsize, color=(0.12, 0.16, 0.22), **font_kwargs)
                    y += line_h
                y += 5.0

        out_pdf.save(str(dst), deflate=True)
        return truncated
    finally:
        out_pdf.close()


def _render_lines_to_pdf(
    lines: list[tuple[str, float]],
    dst: Path,
    *,
    job: JobRecord | None = None,
) -> bool:
    out_pdf = fitz.open()
    truncated = False
    try:
        cjk_font = _detect_cjk_font_file()
        font_kwargs: dict[str, Any] = {"fontname": "china-t"}
        if cjk_font and not cjk_font.endswith(".ttc"):
            font_kwargs = {"fontname": "cjkf", "fontfile": cjk_font}
        if not lines:
            lines = [("(空白文件)", 11.0)]
        page = out_pdf.new_page(width=595, height=842)
        y = 54.0
        margin_x = 48.0
        max_w = 595.0 - margin_x * 2
        for l_idx, (txt, fsize) in enumerate(lines):
            if truncated:
                break
            if job is not None and l_idx % 80 == 0 and job.is_cancelled():
                raise JobCancelledError("任務已手動中止。")
            est_chars = max(18, int(max_w / (fsize * 0.92)))
            wrapped = [txt[i : i + est_chars] for i in range(0, len(txt), est_chars)] or [txt]
            line_h = fsize * 1.55
            for seg in wrapped:
                if y + line_h > 792:
                    if len(out_pdf) >= MAX_RENDER_PDF_PAGES:
                        truncated = True
                        break
                    page = out_pdf.new_page(width=595, height=842)
                    y = 54.0
                page.insert_text((margin_x, y), seg, fontsize=fsize, **font_kwargs)
                y += line_h
            y += fsize * 0.35
        out_pdf.save(str(dst), deflate=True)
        return truncated
    finally:
        out_pdf.close()


def _render_csv_table_to_pdf(
    rows: list[list[str]],
    dst: Path,
    *,
    job: JobRecord | None = None,
) -> bool:
    """將 CSV 渲染為帶表頭底色、每頁重複表頭與斑馬紋的精準格線 A4 PDF（超過 5 欄自動切換橫向，具頁數上限）。"""
    if not rows:
        _render_lines_to_pdf([("(空白 CSV)", 11.0)], dst, job=job)
        return False

    num_cols = max(1, min(14, max(len(r) for r in rows)))
    landscape = num_cols > 5
    page_w, page_h = (841.89, 595.28) if landscape else (595.28, 841.89)
    margin_x = 32.0
    margin_top = 36.0
    margin_bottom = 36.0
    table_w = page_w - margin_x * 2
    col_w = table_w / num_cols
    fsize = 8.5 if num_cols >= 8 else 9.5
    row_h = 20.0

    cjk_font = _detect_cjk_font_file()
    font_kwargs: dict[str, Any] = {"fontname": "china-t"}
    if cjk_font and not cjk_font.endswith(".ttc"):
        font_kwargs = {"fontname": "cjkf", "fontfile": cjk_font}

    max_cell_chars = max(6, int((col_w - 8) / (fsize * 0.72)))
    header = rows[0]
    body = rows[1:]

    out_pdf = fitz.open()
    truncated = False
    try:
        def _draw_row(page: fitz.Page, y_top: float, cells: list[str], *, is_header: bool, stripe: bool) -> None:
            fill = (0.91, 0.94, 0.99) if is_header else ((0.97, 0.98, 0.995) if stripe else (1.0, 1.0, 1.0))
            row_rect = fitz.Rect(margin_x, y_top, margin_x + table_w, y_top + row_h)
            page.draw_rect(row_rect, color=(0.82, 0.86, 0.91), fill=fill, width=0.5)
            for c in range(num_cols):
                x0 = margin_x + c * col_w
                if c > 0:
                    page.draw_line((x0, y_top), (x0, y_top + row_h), color=(0.82, 0.86, 0.91), width=0.5)
                val = cells[c].strip() if c < len(cells) else ""
                if len(val) > max_cell_chars:
                    val = val[: max(1, max_cell_chars - 1)] + "…"
                if val:
                    page.insert_text(
                        (x0 + 4.0, y_top + row_h - 6.0),
                        val,
                        fontsize=fsize,
                        color=(0.06, 0.1, 0.18) if is_header else (0.15, 0.19, 0.26),
                        **font_kwargs,
                    )

        page = out_pdf.new_page(width=page_w, height=page_h)
        y = margin_top
        _draw_row(page, y, header, is_header=True, stripe=False)
        y += row_h

        for r_idx, row in enumerate(body):
            if job is not None and r_idx % 100 == 0 and job.is_cancelled():
                raise JobCancelledError("任務已手動中止。")
            if y + row_h > page_h - margin_bottom:
                if len(out_pdf) >= MAX_RENDER_PDF_PAGES:
                    truncated = True
                    break
                page = out_pdf.new_page(width=page_w, height=page_h)
                y = margin_top
                _draw_row(page, y, header, is_header=True, stripe=False)
                y += row_h
            _draw_row(page, y, row, is_header=False, stripe=(r_idx % 2 == 1))
            y += row_h

        out_pdf.save(str(dst), deflate=True)
        return truncated
    finally:
        out_pdf.close()


def _extract_to_txt(
    src: Path,
    src_ext: str,
    dst: Path,
    work_dir: Path,
    *,
    job: JobRecord | None = None,
) -> tuple[str, str]:
    if src_ext == "pdf":
        doc = _open_unlocked_pdf(src)
        try:
            parts = []
            for idx, page in enumerate(doc):
                if job is not None and idx % 10 == 0 and job.is_cancelled():
                    raise JobCancelledError("任務已手動中止。")
                t = (page.get_text("text") or "").strip()
                parts.append(f"=== 第 {idx + 1} 頁 ===\n{t}" if len(doc) > 1 else t)
            text_out = "\n\n".join(parts).strip()
            dst.write_text(text_out, encoding="utf-8")
            return "PyMuPDF 純文字擷取引擎", f"已擷取共 {len(doc)} 頁文字（UTF-8）"
        finally:
            doc.close()

    if src_ext == "doc":
        mid_docx = work_dir / "txt_bridge.docx"
        _convert_doc_to_docx(src, mid_docx, work_dir, job=job)
        src = mid_docx
        src_ext = "docx"

    if src_ext == "docx":
        d = DocxDocument(str(src))
        lines = [p.text for p in d.paragraphs if p.text.strip()]
        for tbl in d.tables:
            for row in tbl.rows:
                lines.append("\t".join(c.text.strip().replace("\n", " ") for c in row.cells))
        dst.write_text("\n".join(lines), encoding="utf-8")
        return "python-docx 文字擷取", f"已擷取 {len(lines)} 段文字與表格（UTF-8）"

    if src_ext == "pptx":
        prs = Presentation(str(src))
        blocks = []
        for idx, slide in enumerate(prs.slides, 1):
            s_lines = [f"=== 投影片 {idx} ==="]
            for shape in slide.shapes:
                if shape.has_text_frame and shape.text_frame.text.strip():
                    s_lines.append(shape.text_frame.text.strip())
            if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
                note_txt = slide.notes_slide.notes_text_frame.text.strip()
                if note_txt:
                    s_lines.append(f"[備忘稿] {note_txt}")
            blocks.append("\n".join(s_lines))
        dst.write_text("\n\n".join(blocks), encoding="utf-8")
        return "python-pptx 文字擷取", f"已擷取 {len(prs.slides)} 頁簡報文字（含備忘稿）"

    if src_ext == "html":
        raw_html = _SCRIPT_STYLE_RE.sub("", _read_text_smart(src))
        parser = _HtmlToTextParser()
        parser.feed(raw_html)
        dst.write_text(parser.get_text(), encoding="utf-8")
        return "標準 HTML 純文字擷取", "已清除標籤與腳本並輸出純文字"

    if src_ext == "csv":
        raw_csv = _read_text_smart(src)
        rows = list(csv.reader(io.StringIO(raw_csv)))
        text_out = "\n".join("\t".join(col.strip() for col in r) for r in rows)
        dst.write_text(text_out, encoding="utf-8")
        return "標準 CSV 轉純文字", f"已轉換 {len(rows)} 列資料為定位對齊純文字"

    # txt -> txt 精簡整理
    raw_txt = _read_text_smart(src)
    cleaned = "\n".join(ln.rstrip() for ln in raw_txt.splitlines()).strip() + "\n"
    dst.write_text(cleaned, encoding="utf-8")
    return "純文字整理引擎", "已轉為 UTF-8 並清除多餘行尾空白"


def _text_source_to_docx(src: Path, src_ext: str, dst: Path) -> tuple[str, str]:
    from app.converters.html_docx import append_html_to_docx
    from app.converters.pdf_word import _set_docx_cjk_defaults

    doc = DocxDocument()
    _set_docx_cjk_defaults(doc)

    if src_ext == "html":
        sanitized = _SCRIPT_STYLE_RE.sub("", _read_text_smart(src))
        append_html_to_docx(doc, sanitized)
        doc.save(str(dst))
        return "HTML → Word 排版引擎", "已安全濾除腳本並轉換為可編輯 Word 文件"

    if src_ext == "csv":
        raw_csv = _XML_CTRL_RE.sub("", _read_text_smart(src))
        rows = list(csv.reader(io.StringIO(raw_csv)))[:3000]
        if not rows:
            doc.add_paragraph("(空白 CSV)")
        else:
            max_cols = max(1, min(30, max(len(r) for r in rows)))
            tbl = doc.add_table(rows=len(rows), cols=max_cols)
            tbl.style = "Table Grid"
            for r_idx, (r, tbl_row) in enumerate(zip(rows, tbl.rows)):
                row_cells = tbl_row.cells
                for c_idx in range(max_cols):
                    val = r[c_idx].strip() if c_idx < len(r) else ""
                    cell = row_cells[c_idx]
                    cell.text = val
                    if r_idx == 0:
                        for run in cell.paragraphs[0].runs:
                            run.bold = True
        doc.save(str(dst))
        return "CSV → Word 表格引擎", f"已建立 {len(rows)} 列原生 Word 表格"

    # txt -> docx（設 20,000 行上限防惡意超大純文字撐爆 1C1G 記憶體）
    raw_txt = _XML_CTRL_RE.sub("", _read_text_smart(src))
    all_lines = raw_txt.splitlines()
    truncated = len(all_lines) > MAX_TXT_TO_DOCX_LINES
    for ln in all_lines[:MAX_TXT_TO_DOCX_LINES]:
        doc.add_paragraph(ln)
    if truncated:
        doc.add_paragraph(f"（已達單次安全上限 {MAX_TXT_TO_DOCX_LINES:,} 行，後續內容已省略）")
    doc.save(str(dst))
    note = (
        f"已轉換前 {MAX_TXT_TO_DOCX_LINES:,} 行為繁體中文相容 Word 文件"
        if truncated
        else "已轉換為繁體中文相容 Word 文件"
    )
    return "純文字 → Word 引擎", note


def _text_source_to_pdf(
    src: Path,
    src_ext: str,
    dst: Path,
    *,
    job: JobRecord | None = None,
) -> tuple[str, str]:
    if src_ext == "html":
        sanitized = _SCRIPT_STYLE_RE.sub("", _read_text_smart(src))
        has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in sanitized)
        if not has_cjk:
            story = fitz.Story(html=sanitized)
            mediabox = fitz.paper_rect("a4")
            where = mediabox + (48, 48, -48, -48)
            writer = fitz.DocumentWriter(str(dst))
            truncated = False
            try:
                more = 1
                rendered_pages = 0
                while more:
                    if job is not None and job.is_cancelled():
                        raise JobCancelledError("任務已手動中止。")
                    if rendered_pages >= MAX_RENDER_PDF_PAGES:
                        truncated = True
                        break
                    dev = writer.begin_page(mediabox)
                    more, _ = story.place(where)
                    story.draw(dev)
                    writer.end_page()
                    rendered_pages += 1
            finally:
                writer.close()
            note = (
                f"已安全濾除腳本並排版為 A4 PDF（已達單次安全上限 {MAX_RENDER_PDF_PAGES} 頁）"
                if truncated
                else "已安全濾除腳本並排版為 A4 PDF"
            )
            return "PyMuPDF HTML Story 引擎", note
        truncated = _render_structured_html_to_pdf(sanitized, dst, job=job)
        note = (
            f"已保留結構排版為 A4 PDF（已達單次安全上限 {MAX_RENDER_PDF_PAGES} 頁）"
            if truncated
            else "已保留標題、清單、引用與表格格線並排版為 A4 PDF"
        )
        return "PyMuPDF 繁中結構化 HTML → PDF 引擎", note

    if src_ext == "csv":
        raw_csv = _read_text_smart(src)
        rows = [r for r in csv.reader(io.StringIO(raw_csv)) if any(c.strip() for c in r)][:3000]
        truncated = _render_csv_table_to_pdf(rows, dst, job=job)
        extra = f"（已達單次安全上限 {MAX_RENDER_PDF_PAGES} 頁）" if truncated else ""
        return "PyMuPDF CSV 表格 → PDF 引擎", f"已將 {len(rows)} 列 CSV 排版為含表頭格線之 A4 PDF{extra}"

    raw_txt = _read_text_smart(src)
    non_empty = [ln for ln in raw_txt.splitlines() if ln.strip()]
    line_truncated = len(non_empty) > MAX_TXT_TO_PDF_LINES
    lines = [(ln, 11.0) for ln in non_empty[:MAX_TXT_TO_PDF_LINES]]
    page_truncated = _render_lines_to_pdf(lines, dst, job=job)
    note = (
        f"已將純文字排版為 A4 PDF（為保護記憶體已節錄至安全上限 {MAX_RENDER_PDF_PAGES} 頁）"
        if (line_truncated or page_truncated)
        else "已將純文字排版為繁體中文相容 A4 PDF"
    )
    return "PyMuPDF 純文字 → PDF 引擎", note


def process_document(job: JobRecord) -> dict[str, Any]:
    opts = job.options or {}
    preset = str(opts.get("preset") or "balanced").lower()
    pdf_mode = str(opts.get("pdf_mode") or "auto").lower()
    llm_override = opts.get("llm_config")
    allow_ocr = bool(opts.get("allow_ocr", True))
    allow_server_llm = bool(opts.get("allow_server_llm", False))
    src_ext = normalize_ext(job.source_ext)
    target_ext = normalize_ext(job.target_ext)
    is_compress = job.action == "compress"

    if target_ext not in DOC_OUTPUT_EXTS and not (
        is_compress and target_ext == src_ext and src_ext in ("txt", "csv", "html")
    ):
        raise ValueError(f"不支援的目標文件格式：.{target_ext}")

    stem = Path(job.original_filename).stem
    suffix_tag = "_compressed" if is_compress and target_ext == src_ext else ""
    output_filename = f"{stem}{suffix_tag}.{target_ext}"
    output_path = job.job_dir / output_filename
    work_dir = job.job_dir / "_work"
    work_dir.mkdir(parents=True, exist_ok=True)

    engine_used = ""
    note: str | None = None

    try:
        # 0) 任意支援文件輸出純文字 .txt（極低耗能毫秒級）
        if target_ext == "txt":
            engine_used, note = _extract_to_txt(job.input_path, src_ext, output_path, work_dir, job=job)

        # 0.5) TXT / CSV / HTML 來源互轉（PDF / DOCX / DOC / 壓縮整理）
        elif src_ext in ("txt", "csv", "html"):
            if target_ext == src_ext:
                raw_txt = _read_text_smart(job.input_path)
                cleaned = "\n".join(ln.rstrip() for ln in raw_txt.splitlines()).strip() + "\n"
                output_path.write_text(cleaned, encoding="utf-8")
                if output_path.stat().st_size >= job.input_path.stat().st_size:
                    shutil.copy2(job.input_path, output_path)
                    note = "原始文字檔已相當精簡，保留原版本"
                else:
                    note = "已清理多餘空白並轉為精簡 UTF-8"
                engine_used = "輕量文字精簡引擎"
            elif target_ext == "pdf":
                engine_used, note = _text_source_to_pdf(job.input_path, src_ext, output_path, job=job)
            elif target_ext == "docx":
                engine_used, note = _text_source_to_docx(job.input_path, src_ext, output_path)
            elif target_ext == "doc":
                mid_docx = work_dir / "txt_mid.docx"
                eng1, _ = _text_source_to_docx(job.input_path, src_ext, mid_docx)
                eng2, note = _convert_docx_to_doc(mid_docx, output_path, work_dir, job=job)
                engine_used = f"{eng1} → {eng2}"
            else:
                raise ValueError(f"暫不支援 .{src_ext} 轉換為 .{target_ext}（建議輸出 PDF、DOCX 或 TXT）。")

        # 1) 同格式壓縮
        elif src_ext == target_ext:
            if src_ext == "pdf":
                engine_used, note = _compress_pdf(job.input_path, output_path, preset, job=job)
            elif src_ext in ("docx", "pptx"):
                engine_used, note = _compress_ooxml(job.input_path, output_path, preset, job=job)
            elif src_ext == "doc":
                mid_docx = work_dir / "mid.docx"
                mid_comp = work_dir / "mid_comp.docx"
                _convert_doc_to_docx(job.input_path, mid_docx, work_dir, job=job)
                _compress_ooxml(mid_docx, mid_comp, preset, job=job)
                engine_used, note = _convert_docx_to_doc(mid_comp, output_path, work_dir, job=job)
                if output_path.stat().st_size >= job.input_path.stat().st_size:
                    shutil.copy2(job.input_path, output_path)
                    note = "舊版 .doc 結構較難再縮減，建議轉為 .docx 或 .pdf 以獲得更佳壓縮率"
            elif src_ext == "ppt":
                if not find_libreoffice():
                    raise RuntimeError("壓縮舊版 .ppt 需安裝 LibreOffice（使用隨附 Docker 部署即可支援）。")
                mid_pptx = _run_libreoffice(job.input_path, "pptx", work_dir, job=job)
                mid_comp = work_dir / "mid_comp.pptx"
                _compress_ooxml(mid_pptx, mid_comp, preset, job=job)
                lo_ppt = _run_libreoffice(mid_comp, "ppt", work_dir, job=job)
                shutil.move(str(lo_ppt), str(output_path))
                engine_used = "LibreOffice + OOXML 壓縮"
            else:
                raise ValueError(f"不支援壓縮格式：.{src_ext}")

        # 2) Office → PDF
        elif target_ext == "pdf":
            pdf_out, engine_used, note = _office_to_pdf(job.input_path, src_ext, work_dir, job=job)
            if is_compress or opts.get("compress_output"):
                comp_engine, comp_note = _compress_pdf(pdf_out, output_path, preset, job=job)
                engine_used = f"{engine_used} + {comp_engine}"
                note = " · ".join(x for x in (note, comp_note) if x)
            else:
                shutil.move(str(pdf_out), str(output_path))

        # 3) PDF → Word / PowerPoint
        elif src_ext == "pdf":
            if target_ext == "docx":
                engine_used, note = _pdf_to_docx(
                    job.input_path,
                    output_path,
                    work_dir,
                    pdf_mode=pdf_mode,
                    llm_override=llm_override,
                    allow_ocr=allow_ocr,
                    allow_server_llm=allow_server_llm,
                    job=job,
                )
            elif target_ext == "doc":
                mid_docx = work_dir / "pdf_mid.docx"
                pdf_eng, pdf_note = _pdf_to_docx(
                    job.input_path,
                    mid_docx,
                    work_dir,
                    pdf_mode=pdf_mode,
                    llm_override=llm_override,
                    allow_ocr=allow_ocr,
                    allow_server_llm=allow_server_llm,
                    job=job,
                )
                conv_eng, conv_note = _convert_docx_to_doc(mid_docx, output_path, work_dir, job=job)
                engine_used = f"{pdf_eng} + {conv_eng}"
                note = " · ".join(x for x in (pdf_note, conv_note) if x)
            elif target_ext == "pptx":
                engine_used, note = _pdf_to_pptx(job.input_path, output_path, job=job)
            elif target_ext == "ppt":
                mid_pptx = work_dir / "pdf_mid.pptx"
                _pdf_to_pptx(job.input_path, mid_pptx, job=job)
                if not find_libreoffice():
                    raise RuntimeError("匯出舊版 .ppt 需要 LibreOffice（建議直接輸出 .pptx，或透過 Docker 部署啟用完整支援）。")
                lo_ppt = _run_libreoffice(mid_pptx, "ppt", work_dir, job=job)
                shutil.move(str(lo_ppt), str(output_path))
                engine_used = "PyMuPDF + python-pptx + LibreOffice"

        # 4) DOC ↔ DOCX
        elif {src_ext, target_ext} == {"doc", "docx"}:
            if target_ext == "docx":
                engine_used, note = _convert_doc_to_docx(job.input_path, output_path, work_dir, job=job)
            else:
                engine_used, note = _convert_docx_to_doc(job.input_path, output_path, work_dir, job=job)

        # 5) PPT ↔ PPTX
        elif {src_ext, target_ext} == {"ppt", "pptx"}:
            if not find_libreoffice():
                raise RuntimeError("舊版 .ppt 與 .pptx 互轉需要 LibreOffice（透過隨附 Docker 部署即可原生支援）。")
            lo_out = _run_libreoffice(job.input_path, target_ext, work_dir, job=job)
            shutil.move(str(lo_out), str(output_path))
            engine_used = "LibreOffice Headless"

        # 6) Word ↔ PowerPoint 跨類型互轉（經由 PDF 橋接保留版面）
        elif src_ext in ("doc", "docx") and target_ext in ("ppt", "pptx"):
            mid_pdf, pdf_eng, pdf_note = _office_to_pdf(job.input_path, src_ext, work_dir, job=job)
            if target_ext == "pptx":
                ppt_eng, ppt_note = _pdf_to_pptx(mid_pdf, output_path, job=job)
                engine_used = f"{pdf_eng} → {ppt_eng}"
                note = " · ".join(x for x in (pdf_note, ppt_note) if x)
            else:
                if not find_libreoffice():
                    raise RuntimeError("匯出舊版 .ppt 需要 LibreOffice（建議改輸出 .pptx，或部署至 Docker）。")
                mid_pptx = work_dir / "bridge.pptx"
                _pdf_to_pptx(mid_pdf, mid_pptx, job=job)
                lo_ppt = _run_libreoffice(mid_pptx, "ppt", work_dir, job=job)
                shutil.move(str(lo_ppt), str(output_path))
                engine_used = f"{pdf_eng} → python-pptx → LibreOffice"

        elif src_ext in ("ppt", "pptx") and target_ext in ("doc", "docx"):
            mid_pdf, pdf_eng, pdf_note = _office_to_pdf(job.input_path, src_ext, work_dir, job=job)
            if target_ext == "docx":
                doc_eng, doc_note = _pdf_to_docx(
                    mid_pdf,
                    output_path,
                    work_dir,
                    pdf_mode=pdf_mode,
                    llm_override=llm_override,
                    allow_ocr=allow_ocr,
                    allow_server_llm=allow_server_llm,
                    job=job,
                )
                engine_used = f"{pdf_eng} → {doc_eng}"
                note = " · ".join(x for x in (pdf_note, doc_note) if x)
            else:
                mid_docx = work_dir / "bridge.docx"
                _pdf_to_docx(
                    mid_pdf,
                    mid_docx,
                    work_dir,
                    pdf_mode=pdf_mode,
                    llm_override=llm_override,
                    allow_ocr=allow_ocr,
                    allow_server_llm=allow_server_llm,
                    job=job,
                )
                conv_eng, conv_note = _convert_docx_to_doc(mid_docx, output_path, work_dir, job=job)
                engine_used = f"{pdf_eng} → {conv_eng}"
                note = " · ".join(x for x in (pdf_note, conv_note) if x)
        else:
            raise ValueError(f"暫不支援 .{src_ext} 轉換為 .{target_ext}")

    except (zipfile.BadZipFile, fitz.FileDataError):
        raise ValueError("檔案結構已損毀或格式不完整，無法解析處理。")
    except Exception as exc:
        if type(exc).__name__ == "PackageNotFoundError":
            raise ValueError("Office 檔案（DOCX／PPTX）結構已損毀或格式不完整，無法解析處理。")
        raise
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)

    return {
        "output_path": output_path,
        "output_filename": output_filename,
        "engine_used": engine_used,
        "note": note,
    }
