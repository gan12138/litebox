"""極低資源消耗的 PDF 瑞士刀工具箱（純 PyMuPDF，毫秒級執行、~15 MB 記憶體）。

支援功能：
- merge        ：多份 PDF 依序合併為單一檔案
- split        ：依頁碼表達式（如 1-3, 5, odd, even, reverse, !2）擷取或刪除頁面
- rotate       ：旋轉全部或指定頁面（90° / 180° / 270°）
- watermark    ：支援繁體中文與英文的半透明斜向防盜浮水印
- encrypt      ：AES-256 密碼保護加密 PDF
- decrypt      ：輸入現有密碼解除 PDF 密碼限制
- to_image     ：將 PDF 頁面匯出為高清晰垂直拼接長圖（JPG / PNG / WebP）
- strip_meta   ：徹底清除作者、建立軟體、時間戳與 XMP 隱私中繼資料
- images_to_pdf：多張照片（含 Apple HEIC/TIFF 等）合併為單一 A4/自適應 PDF
"""
from __future__ import annotations

import csv
import datetime
import difflib
import io
import math
import re
import zipfile
from pathlib import Path
from typing import Any

import pymupdf as fitz
from PIL import Image, ImageOps
import pillow_heif

from app.queue_manager import JobCancelledError, JobRecord

pillow_heif.register_heif_opener()

VALID_PDF_TOOLS = (
    "merge",
    "split",
    "rotate",
    "watermark",
    "page_numbers",
    "nup",
    "booklet",
    "remove_blank",
    "crop_margins",
    "grayscale",
    "compare_diff",
    "flatten_text",
    "encrypt",
    "decrypt",
    "sign_stamp",
    "redact_text",
    "to_image",
    "to_images_zip",
    "extract_images",
    "extract_office_media",
    "strip_meta",
    "edit_meta",
    "repair_clean",
    "interleave",
    "normalize_a4",
    "split_chunks",
    "header_footer",
    "reverse_pages",
    "insert_blank",
    "split_spread",
    "add_margins",
    "bates_stamp",
    "extract_toc_links",
    "auto_bookmarks",
    "flatten_annotations",
    "extract_tables_csv",
    "invert_dark_mode",
    "search_text",
    "contact_sheet",
    "images_to_pdf",
)

MAX_STITCH_PAGES = 15
MAX_STITCH_HEIGHT_PX = 24000
MAX_ZIP_PAGES = 40
MAX_GRAYSCALE_PAGES = 60
MAX_EXTRACT_IMAGES = 120
MAX_EXTRACT_TOTAL_BYTES = 80 * 1024 * 1024
MAX_PAGE_SPEC_TOKENS = 200
MAX_PAGE_SPEC_OUTPUT = 1000
MAX_PDF_IMAGE_PIXELS = 80_000_000
MAX_RENDER_LONG_EDGE_PX = 3200
MAX_GRAYSCALE_LONG_EDGE_PX = 2600


def _safe_int(val: Any, default: int, lo: int | None = None, hi: int | None = None) -> int:
    try:
        if val is None or val == "":
            num = float(default)
        else:
            num = float(val)
        if not math.isfinite(num):
            out = default
        else:
            out = int(num)
    except (TypeError, ValueError, OverflowError):
        out = default
    if lo is not None:
        out = max(lo, out)
    if hi is not None:
        out = min(hi, out)
    return out


def _safe_float(val: Any, default: float, lo: float | None = None, hi: float | None = None) -> float:
    try:
        if val is None or val == "":
            num = float(default)
        else:
            num = float(val)
        out = num if math.isfinite(num) else default
    except (TypeError, ValueError, OverflowError):
        out = default
    if lo is not None:
        out = max(lo, out)
    if hi is not None:
        out = min(hi, out)
    return out


def _safe_page_matrix(page_rect: fitz.Rect, target_dpi: int, max_long_edge_px: int = MAX_RENDER_LONG_EDGE_PX) -> fitz.Matrix:
    """依頁面實際尺寸計算安全縮放矩陣，避免巨幅工程圖／海報 PDF 渲染出 GB 級 Pixmap 撐爆 1C1G 記憶體。"""
    longest_pt = max(1.0, float(page_rect.width or 0), float(page_rect.height or 0))
    zoom = min(target_dpi / 72.0, max_long_edge_px / longest_pt)
    zoom = max(0.15, zoom)
    return fitz.Matrix(zoom, zoom)


def _paper_label(w_pt: float, h_pt: float) -> str:
    w_mm = round(w_pt * 25.4 / 72.0)
    h_mm = round(h_pt * 25.4 / 72.0)
    orient = "橫向" if w_mm > h_mm else "直向"
    short_s, long_s = sorted((w_mm, h_mm))
    if abs(short_s - 210) <= 6 and abs(long_s - 297) <= 6:
        return f"A4 {orient}（{w_mm}×{h_mm} mm）"
    if abs(short_s - 148) <= 6 and abs(long_s - 210) <= 6:
        return f"A5 {orient}（{w_mm}×{h_mm} mm）"
    if abs(short_s - 297) <= 8 and abs(long_s - 420) <= 8:
        return f"A3 {orient}（{w_mm}×{h_mm} mm）"
    if abs(short_s - 216) <= 6 and abs(long_s - 279) <= 6:
        return f"Letter {orient}（{w_mm}×{h_mm} mm）"
    return f"{w_mm}×{h_mm} mm（{orient}）"


def _safe_open_pdf(path: Path) -> fitz.Document:
    """安全開啟 PDF，攔截損毀檔案並避免外洩伺服器暫存路徑與英文原生例外。"""
    try:
        return fitz.open(str(path))
    except (fitz.FileDataError, RuntimeError, ValueError, OSError):
        raise ValueError("無法開啟此 PDF，檔案可能已損毀或格式不完整。")


def inspect_pdf_file(path: Path) -> dict[str, Any]:
    """毫秒級、零配額只讀探測 PDF 頁數、紙張尺寸、是否加密、文字層、內嵌原圖數與中繼資料。"""
    doc = _safe_open_pdf(path)
    try:
        needs_pass = bool(doc.needs_pass)
        is_encrypted = bool(doc.is_encrypted)
        if needs_pass:
            return {
                "page_count": 0,
                "is_encrypted": True,
                "needs_pass": True,
                "paper_size": "受密碼保護",
                "has_text_layer": None,
                "embedded_images": 0,
                "metadata": {},
            }
        page_count = len(doc)
        paper = _paper_label(doc[0].rect.width, doc[0].rect.height) if page_count > 0 else "無頁面"

        # 僅抽查前 5 頁是否有文字層、前 50 頁統計不重複原圖數，確保百頁 PDF 也在 30ms 內完成
        has_text = False
        for i in range(min(5, page_count)):
            if len((doc[i].get_text("text") or "").strip()) >= 10:
                has_text = True
                break

        xrefs: set[int] = set()
        for i in range(min(50, page_count)):
            for img_info in doc[i].get_images(full=False):
                xrefs.add(int(img_info[0]))

        raw_meta = doc.metadata or {}
        meta_clean = {
            k: str(raw_meta.get(k) or "").strip()[:160]
            for k in ("title", "author", "subject", "creator", "producer", "creationDate")
            if str(raw_meta.get(k) or "").strip()
        }
        return {
            "page_count": page_count,
            "is_encrypted": is_encrypted,
            "needs_pass": False,
            "paper_size": paper,
            "has_text_layer": has_text,
            "embedded_images": len(xrefs),
            "metadata": meta_clean,
        }
    finally:
        doc.close()


def parse_page_spec(spec: str, total_pages: int) -> list[int]:
    """解析使用者輸入的頁碼範圍，回傳 0-based 頁碼清單。

    支援語法：
    - 空白 / "all"：全部頁面
    - "1-3, 5, 8-10"：指定範圍與單頁（可重複或調整順序，例如 "3-1" 為倒序）
    - "odd" / "even" / "reverse"：奇數頁 / 偶數頁 / 整份倒序
    - "!2, !4-5"（全部開頭帶 !）：從全頁中「刪除」指定頁面
    """
    if total_pages <= 0:
        raise ValueError("PDF 檔案沒有任何頁面。")
    raw = (spec or "").strip().lower()
    if not raw or raw == "all":
        return list(range(total_pages))
    if raw == "odd":
        return [i for i in range(total_pages) if (i + 1) % 2 == 1]
    if raw == "even":
        evens = [i for i in range(total_pages) if (i + 1) % 2 == 0]
        if not evens:
            raise ValueError("此 PDF 僅有 1 頁，沒有偶數頁可擷取。")
        return evens
    if raw == "reverse":
        return list(range(total_pages - 1, -1, -1))

    tokens = [t.strip() for t in raw.replace("，", ",").replace(" ", ",").split(",") if t.strip()]
    if not tokens:
        return list(range(total_pages))
    if len(tokens) > MAX_PAGE_SPEC_TOKENS:
        raise ValueError(f"頁碼表達式項目過多（上限 {MAX_PAGE_SPEC_TOKENS} 段），請簡化後重試。")

    exclude_mode = all(t.startswith("!") for t in tokens)
    if exclude_mode:
        excluded: set[int] = set()
        for tok in tokens:
            body = tok[1:].strip()
            for idx in _parse_single_range(body, total_pages):
                excluded.add(idx)
        kept = [i for i in range(total_pages) if i not in excluded]
        if not kept:
            raise ValueError("刪除後不剩任何頁面，請調整要排除的頁碼。")
        return kept

    if any(t.startswith("!") for t in tokens):
        raise ValueError("不可混用一般頁碼與「!」排除語法，請全數使用擷取頁碼或全數使用「!頁碼」刪除。")

    max_allowed = max(MAX_PAGE_SPEC_OUTPUT, total_pages)
    selected: list[int] = []
    for tok in tokens:
        chunk = _parse_single_range(tok, total_pages)
        if len(selected) + len(chunk) > max_allowed:
            raise ValueError(f"選取總頁數過多（上限 {max_allowed} 頁），為保護 1C1G 記憶體已中止。")
        selected.extend(chunk)
    if not selected:
        raise ValueError("未指定有效頁碼。")
    return selected


def _parse_single_range(tok: str, total_pages: int) -> list[int]:
    if "-" in tok:
        left, _, right = tok.partition("-")
        left = left.strip()
        right = right.strip()
        try:
            start = int(left) if left else 1
            end = int(right) if right else total_pages
        except ValueError:
            raise ValueError(f"無法辨識頁碼範圍「{tok}」，請使用如 1-3, 5 或 odd / even / reverse / !2。")
        if start < 1 or end < 1 or start > total_pages or end > total_pages:
            raise ValueError(f"頁碼範圍「{tok}」超出檔案總頁數（共 {total_pages} 頁）。")
        step = 1 if start <= end else -1
        return [p - 1 for p in range(start, end + step, step)]
    try:
        p = int(tok)
    except ValueError:
        raise ValueError(f"無法辨識頁碼「{tok}」，請使用如 1-3, 5 或 odd / even / reverse / !2。")
    if p < 1 or p > total_pages:
        raise ValueError(f"頁碼「{p}」超出檔案總頁數（共 {total_pages} 頁）。")
    return [p - 1]


def _open_pdf_unlocked(path: Path, password: str = "") -> fitz.Document:
    doc = _safe_open_pdf(path)
    if doc.needs_pass:
        if not password or not doc.authenticate(password):
            doc.close()
            raise ValueError("此 PDF 已受密碼保護，請填入正確的開啟密碼。")
    return doc


def _tool_merge(
    input_paths: list[Path],
    output_path: Path,
    job: JobRecord,
    *,
    input_names: list[str] | None = None,
    password: str = "",
) -> tuple[str, str]:
    if len(input_paths) < 2:
        raise ValueError("合併 PDF 至少需要上傳 2 個 PDF 檔案。")
    merged = fitz.open()
    total_pages = 0
    toc_entries: list[list[Any]] = []
    try:
        for idx, p in enumerate(input_paths):
            if job.is_cancelled():
                raise JobCancelledError("任務已手動中止。")
            src = _open_pdf_unlocked(p, password)
            try:
                start_page_1based = total_pages + 1
                raw_label = input_names[idx] if (input_names and idx < len(input_names)) else p.name
                bookmark_title = Path(raw_label).stem[:80] or f"文件 {idx + 1}"
                toc_entries.append([1, bookmark_title, start_page_1based])
                # 保留各分檔原有子書籤並自動縮排一階
                for lvl, title, page_num in src.get_toc(simple=True):
                    if 1 <= page_num <= len(src):
                        toc_entries.append([min(6, int(lvl) + 1), str(title)[:100], total_pages + int(page_num)])
                merged.insert_pdf(src)
                total_pages += len(src)
            finally:
                src.close()
            job.progress_pct = min(95, max(5, int(((idx + 1) / len(input_paths)) * 95)))
            job.progress_detail = f"已合併 {idx + 1} / {len(input_paths)} 份檔案（共 {total_pages} 頁）"
        if toc_entries and total_pages > 0:
            try:
                merged.set_toc(toc_entries)
            except Exception:
                pass
        merged.save(str(output_path), garbage=4, deflate=True)
    finally:
        merged.close()
    return "PyMuPDF 零損合併＋書籤目錄引擎", f"已合併 {len(input_paths)} 份 PDF（合計 {total_pages} 頁，並自動建立分檔書籤目錄）"


def _tool_split(src_path: Path, output_path: Path, page_range: str, password: str, job: JobRecord) -> tuple[str, str]:
    src = _open_pdf_unlocked(src_path, password)
    out = fitz.open()
    try:
        total = len(src)
        indices = parse_page_spec(page_range, total)
        for i, pno in enumerate(indices):
            if job.is_cancelled():
                raise JobCancelledError("任務已手動中止。")
            out.insert_pdf(src, from_page=pno, to_page=pno)
            if total > 0:
                job.progress_pct = min(95, max(5, int(((i + 1) / len(indices)) * 95)))
        out.save(str(output_path), garbage=4, deflate=True)
        return "PyMuPDF 頁面擷取引擎", f"原 {total} 頁 → 已擷取輸出 {len(indices)} 頁"
    finally:
        out.close()
        src.close()


def _tool_rotate(src_path: Path, output_path: Path, angle: int, page_range: str, password: str, job: JobRecord) -> tuple[str, str]:
    clean_angle = int(angle) % 360
    if clean_angle not in (90, 180, 270):
        raise ValueError("旋轉角度僅支援 90、180 或 270 度。")
    doc = _open_pdf_unlocked(src_path, password)
    try:
        total = len(doc)
        indices = set(parse_page_spec(page_range, total))
        for pno in sorted(indices):
            if job.is_cancelled():
                raise JobCancelledError("任務已手動中止。")
            page = doc[pno]
            page.set_rotation((page.rotation + clean_angle) % 360)
        doc.save(str(output_path), garbage=4, deflate=True)
        return "PyMuPDF 無損旋轉引擎", f"已將 {len(indices)} / {total} 頁順時針旋轉 {clean_angle}°"
    finally:
        doc.close()


def _tool_watermark(
    src_path: Path,
    output_path: Path,
    text: str,
    opacity: float,
    page_range: str,
    password: str,
    job: JobRecord,
) -> tuple[str, str]:
    clean_text = (text or "").strip()[:80]
    if not clean_text:
        raise ValueError("請輸入要加蓋的浮水印文字。")
    alpha = _safe_float(opacity, 0.22, 0.06, 0.75)

    doc = _open_pdf_unlocked(src_path, password)
    try:
        total = len(doc)
        indices = set(parse_page_spec(page_range, total))
        has_cjk = any(ord(ch) > 127 for ch in clean_text)
        fontname = "china-t" if has_cjk else "helv"

        for i, pno in enumerate(sorted(indices)):
            if job.is_cancelled():
                raise JobCancelledError("任務已手動中止。")
            page = doc[pno]
            rect = page.rect
            fsize = max(16.0, min(42.0, min(rect.width, rect.height) * 0.045))
            # 以平鋪 2×3 網格斜向浮水印涵蓋整頁，防裁切且保留文字清晰度
            cols = 2
            rows = 3
            for r in range(rows):
                for c in range(cols):
                    cx = rect.width * (c + 0.5) / cols
                    cy = rect.height * (r + 0.5) / rows
                    est_w = len(clean_text) * fsize * (0.9 if has_cjk else 0.55)
                    pt = fitz.Point(cx - est_w * 0.35, cy)
                    page.insert_text(
                        pt,
                        clean_text,
                        fontsize=fsize,
                        fontname=fontname,
                        color=(0.35, 0.38, 0.45),
                        fill_opacity=alpha,
                        morph=(fitz.Point(cx, cy), fitz.Matrix(-30)),
                        overlay=True,
                    )
            job.progress_pct = min(95, max(5, int(((i + 1) / max(1, len(indices))) * 95)))

        doc.save(str(output_path), garbage=4, deflate=True)
        return "PyMuPDF 向量浮水印引擎", f"已為 {len(indices)} 頁加上半透明斜向浮水印"
    finally:
        doc.close()


def _tool_encrypt(
    src_path: Path,
    output_path: Path,
    password: str,
    *,
    allow_print: bool = True,
    allow_copy: bool = True,
    job: JobRecord | None = None,
) -> tuple[str, str]:
    pw = (password or "").strip()
    if len(pw) < 3 or len(pw) > 64:
        raise ValueError("PDF 加密密碼長度須介於 3 至 64 個字元。")
    if job is not None and job.is_cancelled():
        raise JobCancelledError("任務已手動中止。")
    doc = _open_pdf_unlocked(src_path)
    try:
        perms = int(fitz.PDF_PERM_ACCESSIBILITY)
        perm_notes: list[str] = []
        if allow_print:
            perms |= int(fitz.PDF_PERM_PRINT)
        else:
            perm_notes.append("禁止列印")
        if allow_copy:
            perms |= int(fitz.PDF_PERM_COPY)
        else:
            perm_notes.append("禁止複製文字")
        # 若停用部分權限，額外使用獨立 owner_pw 讓檢視器嚴格遵守唯讀／禁印權限旗標
        owner_pw = pw if (allow_print and allow_copy) else f"{pw}#lb_owner"
        doc.save(
            str(output_path),
            encryption=fitz.PDF_ENCRYPT_AES_256,
            user_pw=pw,
            owner_pw=owner_pw,
            permissions=perms,
            garbage=4,
            deflate=True,
        )
        suffix = f"・{'、'.join(perm_notes)}" if perm_notes else ""
        return "PyMuPDF AES-256 加密引擎", f"已以 AES-256 加密保護（共 {len(doc)} 頁{suffix}）"
    finally:
        doc.close()


def _tool_compare_diff(
    input_paths: list[Path],
    output_path: Path,
    job: JobRecord,
    *,
    input_names: list[str] | None = None,
) -> tuple[str, str]:
    """零額外依賴比對兩份 PDF（舊版 vs 新版）逐頁文字差異，輸出潔淨繁中差異對照報告 (.txt)。"""
    if len(input_paths) != 2:
        raise ValueError("PDF 文字差異比對請剛好上傳 2 份 PDF 檔案（第 1 份為舊版，第 2 份為新版）。")
    doc_a = _open_pdf_unlocked(input_paths[0])
    doc_b = _open_pdf_unlocked(input_paths[1])
    try:
        name_a = input_names[0] if (input_names and len(input_names) >= 1) else "舊版.pdf"
        name_b = input_names[1] if (input_names and len(input_names) >= 2) else "新版.pdf"
        pages_a = len(doc_a)
        pages_b = len(doc_b)
        max_pages = max(pages_a, pages_b)
        if max_pages > 200:
            raise ValueError("為保護 1C1G 伺服器效能，單次比對頁數上限為 200 頁。")

        sections: list[str] = []
        changed_pages = 0
        total_added = 0
        total_removed = 0

        for idx in range(max_pages):
            if job.is_cancelled():
                raise JobCancelledError("任務已手動中止。")
            lines_a = (doc_a[idx].get_text("text") or "").splitlines() if idx < pages_a else []
            lines_b = (doc_b[idx].get_text("text") or "").splitlines() if idx < pages_b else []
            diff_lines = list(
                difflib.unified_diff(
                    lines_a,
                    lines_b,
                    fromfile=f"{name_a} (第 {idx + 1} 頁)",
                    tofile=f"{name_b} (第 {idx + 1} 頁)",
                    lineterm="",
                    n=2,
                )
            )
            if diff_lines:
                changed_pages += 1
                added = sum(1 for ln in diff_lines if ln.startswith("+") and not ln.startswith("+++"))
                removed = sum(1 for ln in diff_lines if ln.startswith("-") and not ln.startswith("---"))
                total_added += added
                total_removed += removed
                sections.append(
                    f"================ 第 {idx + 1} 頁（+{added} 新增 / -{removed} 刪除） ================\n"
                    + "\n".join(diff_lines)
                )
            job.progress_pct = min(95, max(5, int(((idx + 1) / max(1, max_pages)) * 95)))

        header = [
            "輕匣 LiteBox — 雙份 PDF 逐頁文字差異比對報告",
            f"舊版檔案：{name_a}（共 {pages_a} 頁）",
            f"新版檔案：{name_b}（共 {pages_b} 頁）",
            f"比對摘要：共 {changed_pages} / {max_pages} 頁存在文字變動（累計 +{total_added} 行新增、-{total_removed} 行刪除）",
            "",
        ]
        body = "\n\n".join(sections) if sections else "兩份 PDF 全部頁面之文字內容完全一致，未偵測到任何差異。"
        output_path.write_text("\n".join(header) + "\n" + body + "\n", encoding="utf-8")
        return (
            "PyMuPDF + difflib 文字比對引擎",
            f"已比對 {pages_a} 頁 vs {pages_b} 頁：{changed_pages} 頁有變動（+{total_added} / -{total_removed}）",
        )
    finally:
        doc_a.close()
        doc_b.close()


def _tool_decrypt(src_path: Path, output_path: Path, password: str, job: JobRecord | None = None) -> tuple[str, str]:
    if job is not None and job.is_cancelled():
        raise JobCancelledError("任務已手動中止。")
    doc = _safe_open_pdf(src_path)
    try:
        was_encrypted = doc.needs_pass or doc.is_encrypted
        if doc.needs_pass:
            if not password or not doc.authenticate(password):
                raise ValueError("密碼不正確，無法解除此 PDF 的加密保護。")
        doc.save(str(output_path), encryption=fitz.PDF_ENCRYPT_NONE, garbage=4, deflate=True)
        note = f"已移除密碼保護（共 {len(doc)} 頁）" if was_encrypted else "此 PDF 原本未加密，已重新整理無密碼版本"
        return "PyMuPDF 解密引擎", note
    finally:
        doc.close()


def _tool_strip_meta(src_path: Path, output_path: Path, password: str, job: JobRecord | None = None) -> tuple[str, str]:
    if job is not None and job.is_cancelled():
        raise JobCancelledError("任務已手動中止。")
    doc = _open_pdf_unlocked(src_path, password)
    try:
        doc.set_metadata({})
        try:
            doc.del_xml_metadata()
        except Exception:
            pass
        doc.save(str(output_path), garbage=4, deflate=True, clean=True)
        return "PyMuPDF 隱私清理引擎", f"已徹底清除作者、軟體與 XMP 中繼資料（共 {len(doc)} 頁）"
    finally:
        doc.close()


def _tool_to_image(
    src_path: Path,
    output_path: Path,
    image_format: str,
    page_range: str,
    dpi: int,
    password: str,
    job: JobRecord,
) -> tuple[str, str]:
    fmt = image_format.lower().strip()
    if fmt not in ("jpg", "png", "webp"):
        fmt = "jpg"
    eff_dpi = max(72, min(220, int(dpi or 144)))

    doc = _open_pdf_unlocked(src_path, password)
    try:
        total = len(doc)
        indices = parse_page_spec(page_range, total)
        if len(indices) > MAX_STITCH_PAGES:
            raise ValueError(
                f"為保護 1C1G 記憶體，PDF 轉長圖單次上限為 {MAX_STITCH_PAGES} 頁（目前選定 {len(indices)} 頁），請指定頁碼範圍如 1-10。"
            )
        # 依選定頁數動態微調 DPI，並逐頁夾緊長邊像素確保大尺寸海報不爆記憶體
        if len(indices) >= 8 and eff_dpi > 130:
            eff_dpi = 130

        rendered: list[Image.Image] = []
        total_h = 0
        max_w = 0
        gap = 12 if len(indices) > 1 else 0
        canvas: Image.Image | None = None

        try:
            for idx, pno in enumerate(indices):
                if job.is_cancelled():
                    raise JobCancelledError("任務已手動中止。")
                page = doc[pno]
                pix = page.get_pixmap(matrix=_safe_page_matrix(page.rect, eff_dpi, MAX_RENDER_LONG_EDGE_PX), alpha=False)
                img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                pix = None
                rendered.append(img)
                max_w = max(max_w, img.width)
                total_h += img.height + (gap if idx > 0 else 0)
                job.progress_pct = min(85, max(5, int(((idx + 1) / len(indices)) * 85)))

            if total_h > MAX_STITCH_HEIGHT_PX:
                scale = MAX_STITCH_HEIGHT_PX / total_h
                resized: list[Image.Image] = []
                max_w = 0
                total_h = 0
                for idx, im in enumerate(rendered):
                    nw = max(1, int(im.width * scale))
                    nh = max(1, int(im.height * scale))
                    nim = im.resize((nw, nh), Image.Resampling.LANCZOS)
                    im.close()
                    resized.append(nim)
                    max_w = max(max_w, nw)
                    total_h += nh + (gap if idx > 0 else 0)
                rendered = resized

            if len(rendered) == 1:
                canvas = rendered.pop()
            else:
                canvas = Image.new("RGB", (max_w, total_h), (236, 240, 245))
                y = 0
                while rendered:
                    im = rendered.pop(0)
                    try:
                        x = (max_w - im.width) // 2
                        canvas.paste(im, (x, y))
                        y += im.height + gap
                    finally:
                        im.close()

            out_w, out_h = canvas.size
            if fmt == "jpg":
                canvas.save(output_path, format="JPEG", quality=86, optimize=True, progressive=True)
            elif fmt == "webp":
                canvas.save(output_path, format="WEBP", quality=82, method=4)
            else:
                canvas.save(output_path, format="PNG", optimize=True, compress_level=9)
        finally:
            for im in rendered:
                try:
                    im.close()
                except Exception:
                    pass
            if canvas is not None:
                try:
                    canvas.close()
                except Exception:
                    pass

        note = (
            f"已將 {len(indices)} 頁垂直拼接為 {out_w}×{out_h} 長圖（{eff_dpi} DPI）"
            if len(indices) > 1
            else f"已匯出第 {indices[0] + 1} 頁高清晰影像（{eff_dpi} DPI）"
        )
        return "PyMuPDF + Pillow 長圖匯出引擎", note
    finally:
        doc.close()


def _tool_page_numbers(
    src_path: Path,
    output_path: Path,
    page_range: str,
    position: str,
    fmt: str,
    start_num: int,
    password: str,
    job: JobRecord,
) -> tuple[str, str]:
    pos = (position or "bottom-center").lower().strip()
    if pos not in ("bottom-center", "bottom-right", "bottom-left"):
        pos = "bottom-center"
    style = (fmt or "slash").lower().strip()
    if style not in ("slash", "simple", "zh"):
        style = "slash"
    start_val = max(1, min(9999, int(start_num or 1)))

    doc = _open_pdf_unlocked(src_path, password)
    try:
        total = len(doc)
        indices = sorted(set(parse_page_spec(page_range, total)))
        fontname = "china-t" if style == "zh" else "helv"
        fsize = 10.5
        display_total = start_val + len(indices) - 1

        for seq, pno in enumerate(indices):
            if job.is_cancelled():
                raise JobCancelledError("任務已手動中止。")
            page = doc[pno]
            rect = page.rect
            cur_num = start_val + seq
            if style == "simple":
                label = str(cur_num)
            elif style == "zh":
                label = f"第 {cur_num} 頁 / 共 {display_total} 頁"
            else:
                label = f"{cur_num} / {display_total}"

            margin_x = 32.0
            box = fitz.Rect(margin_x, rect.height - 32.0, rect.width - margin_x, rect.height - 12.0)
            align = (
                fitz.TEXT_ALIGN_CENTER
                if pos == "bottom-center"
                else (fitz.TEXT_ALIGN_RIGHT if pos == "bottom-right" else fitz.TEXT_ALIGN_LEFT)
            )
            page.insert_textbox(
                box,
                label,
                fontsize=fsize,
                fontname=fontname,
                color=(0.28, 0.32, 0.38),
                align=align,
                overlay=True,
            )
            job.progress_pct = min(95, max(5, int(((seq + 1) / max(1, len(indices))) * 95)))

        doc.save(str(output_path), garbage=4, deflate=True)
        return "PyMuPDF 向量頁碼引擎", f"已為 {len(indices)} 頁加上頁碼（起始編號 {start_val}）"
    finally:
        doc.close()


def _tool_to_images_zip(
    src_path: Path,
    output_path: Path,
    image_format: str,
    page_range: str,
    dpi: int,
    password: str,
    job: JobRecord,
) -> tuple[str, str]:
    """逐頁渲染並即刻釋放 Pixmap，以零 CPU ZIP_STORED 打包，40 頁也僅佔 ~20 MB 記憶體。"""
    fmt = (image_format or "jpg").lower().strip()
    if fmt not in ("jpg", "png", "webp"):
        fmt = "jpg"
    eff_dpi = max(72, min(200, int(dpi or 144)))

    doc = _open_pdf_unlocked(src_path, password)
    try:
        total = len(doc)
        indices = parse_page_spec(page_range, total)
        if len(indices) > MAX_ZIP_PAGES:
            raise ValueError(
                f"為保護 1C1G 伺服器效能，PDF 逐頁轉圖單次上限為 {MAX_ZIP_PAGES} 頁（目前選定 {len(indices)} 頁），請指定頁碼範圍。"
            )
        with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_STORED) as zf:
            for idx, pno in enumerate(indices):
                if job.is_cancelled():
                    raise JobCancelledError("任務已手動中止。")
                page = doc[pno]
                pix = page.get_pixmap(matrix=_safe_page_matrix(page.rect, eff_dpi, MAX_RENDER_LONG_EDGE_PX), alpha=False)
                img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                pix = None
                buf = io.BytesIO()
                try:
                    if fmt == "jpg":
                        img.save(buf, format="JPEG", quality=86, optimize=True)
                    elif fmt == "webp":
                        img.save(buf, format="WEBP", quality=82, method=4)
                    else:
                        img.save(buf, format="PNG", optimize=True, compress_level=6)
                finally:
                    img.close()
                zf.writestr(f"page_{pno + 1:03d}.{fmt}", buf.getvalue())
                job.progress_pct = min(96, max(5, int(((idx + 1) / len(indices)) * 96)))
                job.progress_detail = f"已匯出第 {idx + 1} / {len(indices)} 頁"

        return "PyMuPDF + ZIP_STORED 逐頁匯出", f"已將 {len(indices)} 頁分別轉為 .{fmt.upper()} 並零耗能打包（{eff_dpi} DPI）"
    finally:
        doc.close()


def _tool_extract_images(
    src_path: Path,
    output_path: Path,
    page_range: str,
    password: str,
    job: JobRecord,
) -> tuple[str, str]:
    """零重編碼直接抽離 PDF 內嵌原始圖片（自動依 xref 去重），保持 100% 原始畫質。"""
    doc = _open_pdf_unlocked(src_path, password)
    try:
        total = len(doc)
        indices = parse_page_spec(page_range, total)
        seen_xrefs: set[int] = set()
        extracted_count = 0
        total_bytes = 0

        with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_STORED) as zf:
            for idx, pno in enumerate(indices):
                if job.is_cancelled():
                    raise JobCancelledError("任務已手動中止。")
                for img_info in doc[pno].get_images(full=True):
                    xref = int(img_info[0])
                    if xref in seen_xrefs:
                        continue
                    seen_xrefs.add(xref)
                    if extracted_count >= MAX_EXTRACT_IMAGES:
                        break
                    base = doc.extract_image(xref)
                    if not base or not base.get("image"):
                        continue
                    raw_bytes = base["image"]
                    if total_bytes + len(raw_bytes) > MAX_EXTRACT_TOTAL_BYTES:
                        break
                    ext = str(base.get("ext") or "png").lower().strip()
                    if ext == "jpeg":
                        ext = "jpg"
                    extracted_count += 1
                    total_bytes += len(raw_bytes)
                    zf.writestr(f"p{pno + 1:03d}_img{extracted_count:03d}.{ext}", raw_bytes)
                job.progress_pct = min(95, max(5, int(((idx + 1) / max(1, len(indices))) * 95)))

        if extracted_count == 0:
            output_path.unlink(missing_ok=True)
            raise ValueError("此 PDF 的選定頁面中找不到任何內嵌點陣圖片（可能為純文字或向量圖形）。")
        return "PyMuPDF 無損原圖提取引擎", f"已無損提取 {extracted_count} 張原始內嵌圖片（未重新壓縮）"
    finally:
        doc.close()


def _tool_extract_office_media(src_path: Path, output_path: Path, job: JobRecord) -> tuple[str, str]:
    """零 CPU 直接從 DOCX / PPTX 封裝中安全抽離所有原始嵌入媒體（含防 ZIP 炸彈與路徑穿越檢查）。"""
    if not zipfile.is_zipfile(src_path):
        raise ValueError("檔案不是有效的 DOCX / PPTX 格式，無法提取內嵌原圖。")

    extracted = 0
    total_bytes = 0
    used_names: set[str] = set()
    try:
        with zipfile.ZipFile(src_path, "r") as zin:
            entries = zin.infolist()
            if len(entries) > 5000:
                raise ValueError("檔案結構異常（內部項目過多），已拒絕處理以保護系統安全。")
            media_entries = []
            for info in entries:
                norm = info.filename.replace("\\", "/")
                if ".." in norm.split("/") or norm.startswith("/"):
                    raise ValueError("偵測到異常路徑結構，已阻擋提取。")
                if norm.startswith(("word/media/", "ppt/media/")) and not info.is_dir():
                    media_entries.append((info, norm))

            if not media_entries:
                raise ValueError("此 Word / PowerPoint 檔案中沒有包含任何嵌入圖片或媒體。")

            with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_STORED) as zout:
                for idx, (info, norm) in enumerate(media_entries):
                    if job.is_cancelled():
                        raise JobCancelledError("任務已手動中止。")
                    if extracted >= MAX_EXTRACT_IMAGES:
                        break
                    per_entry_limit = min(25 * 1024 * 1024, MAX_EXTRACT_TOTAL_BYTES - total_bytes)
                    if info.file_size > per_entry_limit or per_entry_limit <= 0:
                        continue
                    # 64 KB 分塊串流讀取，即時阻斷偽造 file_size 標頭的 Office ZIP 炸彈 OOM
                    chunks: list[bytes] = []
                    got_len = 0
                    oversized = False
                    with zin.open(info, "r") as mfp:
                        while True:
                            buf = mfp.read(65536)
                            if not buf:
                                break
                            got_len += len(buf)
                            if got_len > per_entry_limit:
                                oversized = True
                                break
                            chunks.append(buf)
                    if oversized:
                        continue
                    data = b"".join(chunks)
                    base_name = Path(norm).name or f"media_{idx + 1}.bin"
                    name = base_name
                    dup = 2
                    while name in used_names:
                        stem, suf = Path(base_name).stem, Path(base_name).suffix
                        name = f"{stem}_{dup}{suf}"
                        dup += 1
                    used_names.add(name)
                    zout.writestr(name, data)
                    extracted += 1
                    total_bytes += len(data)
                    job.progress_pct = min(95, max(5, int(((idx + 1) / len(media_entries)) * 95)))
    except zipfile.BadZipFile:
        output_path.unlink(missing_ok=True)
        raise ValueError("檔案封裝已損毀，不是有效的 DOCX / PPTX 格式。")
    except RuntimeError:
        output_path.unlink(missing_ok=True)
        raise ValueError("此檔案內部封裝受密碼保護或格式異常，無法提取嵌入媒體。")
    except Exception:
        output_path.unlink(missing_ok=True)
        raise

    if extracted == 0:
        output_path.unlink(missing_ok=True)
        raise ValueError("未能提取有效媒體檔案（可能均超過單檔安全上限）。")
    return "OOXML 零耗能原圖提取引擎", f"已自文件無損提取 {extracted} 個原始嵌入媒體檔"


def _tool_nup(
    src_path: Path,
    output_path: Path,
    layout: str,
    page_range: str,
    password: str,
    job: JobRecord,
) -> tuple[str, str]:
    """純向量多頁合一縮印講義（2合1 / 4合1 / 6合1），使用 show_pdf_page 保持 100% 向量清晰度。"""
    layouts: dict[str, tuple[int, int, float, float, str]] = {
        "2up": (2, 1, 841.89, 595.28, "2 合 1（A4 橫向並排）"),
        "4up": (2, 2, 595.28, 841.89, "4 合 1（A4 直向 2×2）"),
        "6up": (3, 2, 841.89, 595.28, "6 合 1（A4 橫向 3×2）"),
    }
    key = (layout or "2up").lower().strip()
    cols, rows, sheet_w, sheet_h, label = layouts.get(key, layouts["2up"])
    per_sheet = cols * rows
    margin = 20.0
    gap = 10.0

    src = _open_pdf_unlocked(src_path, password)
    out = fitz.open()
    try:
        indices = parse_page_spec(page_range, len(src))
        cell_w = (sheet_w - margin * 2 - gap * (cols - 1)) / cols
        cell_h = (sheet_h - margin * 2 - gap * (rows - 1)) / rows
        total_sheets = max(1, math.ceil(len(indices) / per_sheet))

        for s_idx in range(total_sheets):
            if job.is_cancelled():
                raise JobCancelledError("任務已手動中止。")
            sheet = out.new_page(width=sheet_w, height=sheet_h)
            chunk = indices[s_idx * per_sheet : (s_idx + 1) * per_sheet]
            for pos, pno in enumerate(chunk):
                r = pos // cols
                c = pos % cols
                x0 = margin + c * (cell_w + gap)
                y0 = margin + r * (cell_h + gap)
                cell = fitz.Rect(x0, y0, x0 + cell_w, y0 + cell_h)
                sheet.show_pdf_page(cell, src, pno, keep_proportion=True)
                sheet.draw_rect(cell, color=(0.82, 0.85, 0.90), width=0.5)
            job.progress_pct = min(95, max(5, int(((s_idx + 1) / total_sheets) * 95)))

        out.save(str(output_path), garbage=4, deflate=True)
        return "PyMuPDF 向量講義縮印引擎", f"已將 {len(indices)} 頁縮印為 {total_sheets} 張 {label}"
    finally:
        out.close()
        src.close()


def _tool_sign_stamp(
    pdf_path: Path,
    stamp_path: Path,
    output_path: Path,
    page_range: str,
    stamp_position: str,
    stamp_scale: float,
    password: str,
    job: JobRecord,
) -> tuple[str, str]:
    """純 PyMuPDF 向量 PDF 電子簽名／透明圖章蓋印：自動裁切透明邊、保留 Alpha 透明通道與原 PDF 向量清晰度。"""
    try:
        with Image.open(stamp_path) as raw_im:
            if raw_im.width * raw_im.height > MAX_PDF_IMAGE_PIXELS:
                raise ValueError("簽名或圖章圖片像素量過大（超過 8,000 萬像素安全上限），已中止以保護 1C1G 記憶體。")
            created_imgs: list[Image.Image] = []
            try:
                transposed = ImageOps.exif_transpose(raw_im)
                if transposed is not raw_im:
                    created_imgs.append(transposed)
                rgba = transposed.convert("RGBA")
                created_imgs.append(rgba)
                # 自動裁切簽名／印章四周多餘透明留白，確保定位精準；若全透明（bbox=None）直接拒絕避免誤蓋空白圖
                bbox = rgba.getbbox()
                if not bbox:
                    raise ValueError("簽名或圖章圖片為完全透明的空白畫布，請先書寫簽名或上傳有效圖檔。")
                cropped = rgba.crop(bbox)
                created_imgs.append(cropped)
                if max(cropped.size) > 1000:
                    cropped.thumbnail((1000, 1000), Image.Resampling.LANCZOS)
                sw, sh = cropped.size
                if sw < 2 or sh < 2:
                    raise ValueError("簽名或圖章圖片為空，請先在簽名板書寫或上傳有效圖檔。")
                png_buf = io.BytesIO()
                cropped.save(png_buf, format="PNG", optimize=True)
                stamp_bytes = png_buf.getvalue()
            finally:
                for cimg in created_imgs:
                    try:
                        cimg.close()
                    except Exception:
                        pass
    except Image.DecompressionBombError:
        raise ValueError("簽名或圖章圖片像素尺寸過大（疑似解壓炸彈），已中止以保護伺服器記憶體。")
    except ValueError:
        raise
    except OSError:
        raise ValueError("簽名或圖章圖片已損毀或格式不受支援，請改用 PNG／JPG／WebP 圖檔。")

    pos = (stamp_position or "bottom-right").lower().strip()
    if pos not in ("bottom-right", "bottom-left", "bottom-center", "top-right", "top-left", "center"):
        pos = "bottom-right"
    scale_ratio = _safe_float(stamp_scale, 0.24, 0.08, 0.55)

    doc = _open_pdf_unlocked(pdf_path, password)
    try:
        total = len(doc)
        if total == 0:
            raise ValueError("PDF 沒有任何頁面可供蓋印。")
        raw_range = (page_range or "").strip()
        if not raw_range:
            # 簽約／表單預設蓋在最後一頁；輸入 all 或頁碼表達式可指定多頁
            indices = [total - 1]
        elif raw_range.lower() == "all":
            indices = list(range(total))
        else:
            indices = parse_page_spec(raw_range, total)

        aspect = sh / float(sw)
        for idx_i, pno in enumerate(indices):
            if job.is_cancelled():
                raise JobCancelledError("任務已手動中止。")
            page = doc[pno]
            rect = page.rect
            margin = min(36.0, rect.width * 0.06, rect.height * 0.06)
            box_w = rect.width * scale_ratio
            box_h = box_w * aspect
            max_h = rect.height * 0.35
            if box_h > max_h:
                box_h = max_h
                box_w = box_h / max(1e-4, aspect)

            if pos == "bottom-right":
                x0, y0 = rect.width - margin - box_w, rect.height - margin - box_h
            elif pos == "bottom-left":
                x0, y0 = margin, rect.height - margin - box_h
            elif pos == "bottom-center":
                x0, y0 = (rect.width - box_w) / 2.0, rect.height - margin - box_h
            elif pos == "top-right":
                x0, y0 = rect.width - margin - box_w, margin
            elif pos == "top-left":
                x0, y0 = margin, margin
            else:
                x0, y0 = (rect.width - box_w) / 2.0, (rect.height - box_h) / 2.0

            target_rect = fitz.Rect(x0, y0, x0 + box_w, y0 + box_h)
            page.insert_image(target_rect, stream=stamp_bytes, keep_proportion=True, overlay=True)
            job.progress_pct = min(95, max(10, int(((idx_i + 1) / max(1, len(indices))) * 95)))

        doc.save(str(output_path), garbage=4, deflate=True)
        pos_zh = {
            "bottom-right": "右下角",
            "bottom-left": "左下角",
            "bottom-center": "底端置中",
            "top-right": "右上角",
            "top-left": "左上角",
            "center": "頁面中央",
        }[pos]
        return (
            "PyMuPDF 向量簽名蓋印引擎",
            f"已於第 {', '.join(str(p + 1) for p in indices[:6])}{'…' if len(indices) > 6 else ''} 頁（共 {len(indices)} 頁）{pos_zh}無損蓋印",
        )
    finally:
        doc.close()


_PII_PATTERNS = (
    re.compile(r"\b09\d{2}[-\s]?\d{3}[-\s]?\d{3}\b"),
    re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    re.compile(r"\b[A-Z][1289]\d{8}\b"),
)


def _tool_redact_text(
    src_path: Path,
    output_path: Path,
    redact_terms: str,
    auto_pii: bool,
    page_range: str,
    password: str,
    job: JobRecord,
) -> tuple[str, str]:
    """真正從 PDF 底層文字串流永久銷毀敏感字詞與個資並覆蓋黑條（不可複製還原）。"""
    raw_tokens = re.split(r"[,，\n\r;；]+", redact_terms or "")
    keywords: list[str] = []
    seen_kw: set[str] = set()
    for tok in raw_tokens:
        cleaned = tok.strip()
        if len(cleaned) >= 2 and cleaned.lower() not in seen_kw:
            seen_kw.add(cleaned.lower())
            keywords.append(cleaned)
            if len(keywords) >= 30:
                break

    if not keywords and not auto_pii:
        raise ValueError("請至少輸入 1 組長度 ≥ 2 字元的塗黑關鍵字，或勾選「自動偵測手機／Email／身分證字號」。")

    doc = _open_pdf_unlocked(src_path, password)
    try:
        total = len(doc)
        if total == 0:
            raise ValueError("PDF 沒有任何頁面。")
        indices = parse_page_spec(page_range, total)
        hit_count = 0
        touched_pages = 0

        for idx_i, pno in enumerate(indices):
            if job.is_cancelled():
                raise JobCancelledError("任務已手動中止。")
            page = doc[pno]
            page_targets = list(keywords)
            if auto_pii:
                page_text = page.get_text("text") or ""
                for pat in _PII_PATTERNS:
                    for m in pat.findall(page_text):
                        if m and m not in page_targets:
                            page_targets.append(m)

            page_hits = 0
            for term in page_targets:
                rects = page.search_for(term)
                for r in rects:
                    page.add_redact_annot(r, fill=(0.06, 0.08, 0.12))
                    page_hits += 1

            if page_hits > 0:
                page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE)
                hit_count += page_hits
                touched_pages += 1
            job.progress_pct = min(95, max(5, int(((idx_i + 1) / max(1, len(indices))) * 95)))

        doc.save(str(output_path), garbage=4, deflate=True)
        if hit_count == 0:
            return (
                "PyMuPDF 永久個資塗黑引擎",
                f"已掃描 {len(indices)} 頁，未比對到符合的內嵌文字（掃描圖片型 PDF 建議先轉 Word 或用馬賽克工具）",
            )
        return (
            "PyMuPDF 永久個資塗黑引擎",
            f"已於 {touched_pages} 頁永久銷毀 {hit_count} 處敏感文字並覆蓋黑條（底層字元已移除，無法複製還原）",
        )
    finally:
        doc.close()


def _tool_edit_meta(
    src_path: Path,
    output_path: Path,
    meta_fields: dict[str, str],
    password: str,
    job: JobRecord | None = None,
) -> tuple[str, str]:
    """無損更新 PDF 書目中繼資料（標題／作者／主題／關鍵字），不重編碼頁面內容。"""
    if job is not None and job.is_cancelled():
        raise JobCancelledError("任務已手動中止。")
    doc = _open_pdf_unlocked(src_path, password)
    try:
        current = dict(doc.metadata or {})
        updated_keys: list[str] = []
        label_map = {
            "title": "標題",
            "author": "作者",
            "subject": "主題",
            "keywords": "關鍵字",
        }
        for key, zh in label_map.items():
            if key in meta_fields:
                raw_val = re.sub(r"[\x00-\x1f\x7f]+", " ", str(meta_fields[key] or ""))
                val = raw_val.strip()[:200]
                if val:
                    current[key] = val
                    updated_keys.append(zh)
        if not updated_keys:
            raise ValueError("請至少填寫一項要更新的 PDF 書目欄位（標題、作者、主題或關鍵字）。")
        doc.set_metadata(current)
        doc.save(str(output_path), garbage=4, deflate=True)
        return "PyMuPDF 書目資訊編輯引擎", f"已無損更新：{'、'.join(updated_keys)}"
    finally:
        doc.close()


def _tool_repair_clean(
    src_path: Path,
    output_path: Path,
    password: str,
    job: JobRecord | None = None,
) -> tuple[str, str]:
    """純 PyMuPDF 無損 PDF 結構修復與垃圾清理：重建 XRef 索引、去除重複字型與歷史孤兒物件，圖片零重壓縮。"""
    if job is not None and job.is_cancelled():
        raise JobCancelledError("任務已手動中止。")
    orig_size = src_path.stat().st_size if src_path.is_file() else 0
    doc = _open_pdf_unlocked(src_path, password)
    try:
        total = len(doc)
        doc.save(
            str(output_path),
            garbage=4,
            deflate=True,
            deflate_images=True,
            deflate_fonts=True,
            clean=True,
        )
    finally:
        doc.close()
    new_size = output_path.stat().st_size if output_path.is_file() else 0
    saved = max(0, orig_size - new_size)
    pct = (saved / orig_size * 100.0) if orig_size > 0 else 0.0
    if saved > 0:
        return (
            "PyMuPDF 無損修復清理引擎",
            f"已重建 {total} 頁索引與清理孤兒物件，無損瘦身 {saved / 1024:.1f} KB（-{pct:.1f}%，畫質零損失）",
        )
    return (
        "PyMuPDF 無損修復清理引擎",
        f"已重建 {total} 頁結構與交叉參照表（原檔已高度精簡，畫質零損失）",
    )


def _tool_interleave(
    input_paths: list[Path],
    output_path: Path,
    reverse_second: bool,
    password: str,
    job: JobRecord,
) -> tuple[str, str]:
    """雙面掃描奇偶頁自動交錯合併：解決單面送紙掃描器分別掃出正面與反序背面 PDF 的組頁痛點。"""
    if len(input_paths) != 2:
        raise ValueError("雙面掃描交錯合併請剛好上傳 2 份 PDF 檔案（第 1 份為奇數頁正面，第 2 份為偶數頁背面）。")
    doc_odd = _open_pdf_unlocked(input_paths[0], password)
    try:
        doc_even = _open_pdf_unlocked(input_paths[1], password)
        try:
            n_odd = len(doc_odd)
            n_even = len(doc_even)
            if n_odd == 0 and n_even == 0:
                raise ValueError("兩份 PDF 皆沒有任何頁面。")
            even_order = list(reversed(range(n_even))) if reverse_second else list(range(n_even))
            out = fitz.open()
            try:
                pairs = max(n_odd, n_even)
                for i in range(pairs):
                    if job.is_cancelled():
                        raise JobCancelledError("任務已手動中止。")
                    if i < n_odd:
                        out.insert_pdf(doc_odd, from_page=i, to_page=i)
                    if i < n_even:
                        ep = even_order[i]
                        out.insert_pdf(doc_even, from_page=ep, to_page=ep)
                    job.progress_pct = min(95, max(5, int(((i + 1) / max(1, pairs)) * 95)))
                out.save(str(output_path), garbage=4, deflate=True)
                total_out = len(out)
            finally:
                out.close()
        finally:
            doc_even.close()
    finally:
        doc_odd.close()
    mode_tag = "已自動反轉背面頁序" if reverse_second else "維持背面原頁序"
    return "PyMuPDF 雙面掃描交錯引擎", f"已交錯合併奇偶頁共 {total_out} 頁（正面 {n_odd} 頁＋背面 {n_even} 頁 · {mode_tag}）"


def _tool_normalize_a4(
    src_path: Path,
    output_path: Path,
    paper_size: str,
    page_range: str,
    password: str,
    job: JobRecord,
) -> tuple[str, str]:
    """純向量無損統一紙張尺寸（A4 / Letter）：保留原 PDF 文字層與向量銳利度，專治合併檔大小不一。"""
    presets = {
        "a4-auto": (595.28, 841.89, True, "A4（自動直橫向）"),
        "a4-portrait": (595.28, 841.89, False, "A4 統一縱向"),
        "letter-auto": (612.0, 792.0, True, "Letter（自動直橫向）"),
        "letter-portrait": (612.0, 792.0, False, "Letter 統一縱向"),
    }
    key = (paper_size or "a4-auto").lower().strip()
    base_w, base_h, auto_orient, label = presets.get(key, presets["a4-auto"])

    src = _open_pdf_unlocked(src_path, password)
    try:
        total = len(src)
        if total == 0:
            raise ValueError("PDF 沒有任何頁面可供縮放對齊。")
        indices = parse_page_spec(page_range, total) if page_range.strip() else list(range(total))
        out = fitz.open()
        try:
            margin = 10.0
            for idx_i, pno in enumerate(indices):
                if job.is_cancelled():
                    raise JobCancelledError("任務已手動中止。")
                sr = src[pno].rect
                is_landscape = sr.width > sr.height
                tw, th = (base_h, base_w) if (auto_orient and is_landscape) else (base_w, base_h)
                new_page = out.new_page(width=tw, height=th)
                avail_w = max(72.0, tw - margin * 2)
                avail_h = max(72.0, th - margin * 2)
                scale = min(avail_w / max(1.0, sr.width), avail_h / max(1.0, sr.height))
                dw = sr.width * scale
                dh = sr.height * scale
                x0 = (tw - dw) / 2.0
                y0 = (th - dh) / 2.0
                new_page.show_pdf_page(fitz.Rect(x0, y0, x0 + dw, y0 + dh), src, pno, keep_proportion=True)
                job.progress_pct = min(95, max(5, int(((idx_i + 1) / max(1, len(indices))) * 95)))
            out.save(str(output_path), garbage=4, deflate=True)
        finally:
            out.close()
    finally:
        src.close()
    return "PyMuPDF 向量標準紙張引擎", f"已將 {len(indices)} 頁無損置中統一為 {label}（保留向量文字清晰度）"


def _tool_split_chunks(
    src_path: Path,
    output_path: Path,
    chunk_size: int,
    stem: str,
    password: str,
    job: JobRecord,
) -> tuple[str, str]:
    """按固定頁數每 N 頁無損拆分為多份獨立 PDF 並以 ZIP_STORED 近零 CPU 打包。"""
    step = max(1, min(200, int(chunk_size or 1)))
    src = _open_pdf_unlocked(src_path, password)
    try:
        total = len(src)
        if total == 0:
            raise ValueError("PDF 沒有任何頁面可供拆分。")
        num_chunks = math.ceil(total / step)
        if num_chunks > 100:
            min_step = math.ceil(total / 100)
            raise ValueError(
                f"此 PDF 共 {total} 頁，每 {step} 頁一檔將產出 {num_chunks} 份檔案（上限 100 份）；"
                f"請將每檔頁數提高至至少 {min_step} 頁。"
            )
        clean_stem = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", stem or "doc").strip(" .")[:60] or "doc"
        with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_STORED) as zf:
            for idx_c in range(num_chunks):
                if job.is_cancelled():
                    raise JobCancelledError("任務已手動中止。")
                p0 = idx_c * step
                p1 = min(total - 1, p0 + step - 1)
                part = fitz.open()
                try:
                    part.insert_pdf(src, from_page=p0, to_page=p1)
                    data = part.tobytes(garbage=3, deflate=True)
                finally:
                    part.close()
                entry_name = (
                    f"{clean_stem}_p{p0 + 1:03d}.pdf"
                    if p0 == p1
                    else f"{clean_stem}_p{p0 + 1:03d}-{p1 + 1:03d}.pdf"
                )
                zf.writestr(entry_name, data)
                job.progress_pct = min(95, max(5, int(((idx_c + 1) / max(1, num_chunks)) * 95)))
        return "PyMuPDF 批次拆檔打包引擎", f"已將 {total} 頁按每 {step} 頁無損拆為 {num_chunks} 份 PDF 並打包 ZIP"
    finally:
        src.close()


def _tool_header_footer(
    src_path: Path,
    output_path: Path,
    header_text: str,
    footer_text: str,
    page_range: str,
    password: str,
    job: JobRecord,
) -> tuple[str, str]:
    """純 PyMuPDF 向量頁首／頁尾標註（支援繁中與 {page}、{total}、{date} 動態變數及細分隔線）。"""
    hdr_tpl = re.sub(r"[\x00-\x1f\x7f]+", " ", str(header_text or "")).strip()[:120]
    ftr_tpl = re.sub(r"[\x00-\x1f\x7f]+", " ", str(footer_text or "")).strip()[:120]
    if not hdr_tpl and not ftr_tpl:
        raise ValueError("請至少輸入頁首文字或頁尾文字（支援 {page}、{total}、{date} 變數）。")

    today_str = datetime.date.today().isoformat()
    has_non_ascii = any(ord(ch) > 127 for ch in (hdr_tpl + ftr_tpl))
    fontname = "china-t" if has_non_ascii else "helv"

    doc = _open_pdf_unlocked(src_path, password)
    try:
        total = len(doc)
        if total == 0:
            raise ValueError("PDF 沒有任何頁面可供加上頁首頁尾。")
        indices = sorted(set(parse_page_spec(page_range, total))) if page_range.strip() else list(range(total))
        display_total = len(indices)

        for seq, pno in enumerate(indices):
            if job.is_cancelled():
                raise JobCancelledError("任務已手動中止。")
            page = doc[pno]
            rect = page.rect
            margin_x = 32.0
            vars_map = {
                "{page}": str(seq + 1),
                "{total}": str(display_total),
                "{date}": today_str,
            }

            if hdr_tpl:
                h_txt = hdr_tpl
                for k, v in vars_map.items():
                    h_txt = h_txt.replace(k, v)
                hbox = fitz.Rect(margin_x, 12.0, rect.width - margin_x, 30.0)
                page.insert_textbox(
                    hbox,
                    h_txt,
                    fontsize=9.5,
                    fontname=fontname,
                    color=(0.30, 0.35, 0.42),
                    align=fitz.TEXT_ALIGN_CENTER,
                    overlay=True,
                )
                page.draw_line(
                    fitz.Point(margin_x, 31.0),
                    fitz.Point(rect.width - margin_x, 31.0),
                    color=(0.78, 0.82, 0.88),
                    width=0.5,
                    overlay=True,
                )

            if ftr_tpl:
                f_txt = ftr_tpl
                for k, v in vars_map.items():
                    f_txt = f_txt.replace(k, v)
                fbox = fitz.Rect(margin_x, rect.height - 30.0, rect.width - margin_x, rect.height - 10.0)
                page.draw_line(
                    fitz.Point(margin_x, rect.height - 32.0),
                    fitz.Point(rect.width - margin_x, rect.height - 32.0),
                    color=(0.78, 0.82, 0.88),
                    width=0.5,
                    overlay=True,
                )
                page.insert_textbox(
                    fbox,
                    f_txt,
                    fontsize=9.5,
                    fontname=fontname,
                    color=(0.30, 0.35, 0.42),
                    align=fitz.TEXT_ALIGN_CENTER,
                    overlay=True,
                )

            job.progress_pct = min(95, max(5, int(((seq + 1) / max(1, len(indices))) * 95)))

        doc.save(str(output_path), garbage=4, deflate=True)
        parts_lbl = "＋".join(x for x in ("頁首" if hdr_tpl else "", "頁尾" if ftr_tpl else "") if x)
        return "PyMuPDF 向量頁首頁尾引擎", f"已為 {len(indices)} 頁加上{parts_lbl}標註"
    finally:
        doc.close()


def _tool_reverse_pages(
    src_path: Path,
    output_path: Path,
    password: str,
    job: JobRecord,
) -> tuple[str, str]:
    """純 PyMuPDF 無損整份頁面倒序排列（拯救反向送紙掃描或簡報倒序）。"""
    src = _open_pdf_unlocked(src_path, password)
    out = fitz.open()
    try:
        total = len(src)
        if total == 0:
            raise ValueError("PDF 沒有任何頁面可供反轉。")
        for seq, pno in enumerate(range(total - 1, -1, -1)):
            if job.is_cancelled():
                raise JobCancelledError("任務已手動中止。")
            out.insert_pdf(src, from_page=pno, to_page=pno)
            if seq % 10 == 0 or seq == total - 1:
                job.progress_pct = min(95, max(5, int(((seq + 1) / max(1, total)) * 95)))
        out.save(str(output_path), garbage=4, deflate=True)
        return "PyMuPDF 無損頁序倒轉引擎", f"已將全份 {total} 頁無損反轉排序（原第 {total} 頁 → 新第 1 頁）"
    finally:
        out.close()
        src.close()


def _tool_insert_blank(
    src_path: Path,
    output_path: Path,
    blank_mode: str,
    page_range: str,
    password: str,
    job: JobRecord,
) -> tuple[str, str]:
    """純 PyMuPDF 智慧插入等尺寸空白筆記頁（支援每頁後插白紙、奇數頁雙面補偶、或於指定頁後插入）。"""
    mode = (blank_mode or "after_each").strip().lower()
    if mode not in ("after_each", "pad_even", "after_selected"):
        mode = "after_each"

    src = _open_pdf_unlocked(src_path, password)
    out = fitz.open()
    try:
        total = len(src)
        if total == 0:
            raise ValueError("PDF 沒有任何頁面。")
        if mode == "after_each":
            insert_after = set(parse_page_spec(page_range, total)) if page_range.strip() else set(range(total))
        elif mode == "pad_even":
            insert_after = {total - 1} if (total % 2 == 1) else set()
        else:
            insert_after = set(parse_page_spec(page_range, total)) if page_range.strip() else {total - 1}

        if total + len(insert_after) > 600:
            raise ValueError("插入空白頁後總頁數超過單次上限（600 頁），請縮小範圍或先拆分檔案。")

        added = 0
        for pno in range(total):
            if job.is_cancelled():
                raise JobCancelledError("任務已手動中止。")
            out.insert_pdf(src, from_page=pno, to_page=pno)
            if pno in insert_after:
                rect = src[pno].rect
                out.new_page(width=rect.width, height=rect.height)
                added += 1
            if pno % 10 == 0 or pno == total - 1:
                job.progress_pct = min(95, max(5, int(((pno + 1) / max(1, total)) * 95)))

        out.save(str(output_path), garbage=4, deflate=True)
        if mode == "pad_even" and added == 0:
            return "PyMuPDF 空白頁插入引擎", f"原檔已為偶數頁（{total} 頁），已原樣輸出無需補白"
        return "PyMuPDF 空白頁插入引擎", f"已無損插入 {added} 頁同尺寸筆記空白頁（總頁數 {total} → {total + added} 頁）"
    finally:
        out.close()
        src.close()


def _tool_split_spread(
    src_path: Path,
    output_path: Path,
    spread_direction: str,
    page_range: str,
    password: str,
    job: JobRecord,
) -> tuple[str, str]:
    """純 PyMuPDF 無損向量跨頁對半拆單頁：將橫向雙欄掃描（如 A3 跨頁書頁）拆為連續兩頁單頁，支援左→右與臺灣直排書右→左。"""
    direction = (spread_direction or "ltr").strip().lower()
    if direction not in ("ltr", "rtl"):
        direction = "ltr"

    src = _open_pdf_unlocked(src_path, password)
    out = fitz.open()
    try:
        total = len(src)
        if total == 0:
            raise ValueError("PDF 沒有任何頁面可供拆分。")
        indices = parse_page_spec(page_range, total) if page_range.strip() else list(range(total))
        if len(indices) * 2 > 600:
            raise ValueError("跨頁拆分後總頁數超過單次上限（600 頁），請縮小頁碼範圍分批處理。")

        split_count = 0
        kept_count = 0
        for seq, pno in enumerate(indices):
            if job.is_cancelled():
                raise JobCancelledError("任務已手動中止。")
            page = src[pno]
            rect = page.rect
            # 僅針對寬度明顯大於高度的橫向跨頁對半拆切（直向封面／版權頁自動原樣保留）
            if rect.width > rect.height * 1.05:
                mid_x = rect.x0 + rect.width / 2.0
                left_clip = fitz.Rect(rect.x0, rect.y0, mid_x, rect.y1)
                right_clip = fitz.Rect(mid_x, rect.y0, rect.x1, rect.y1)
                order = (right_clip, left_clip) if direction == "rtl" else (left_clip, right_clip)
                for clip in order:
                    dst_page = out.new_page(width=clip.width, height=clip.height)
                    dst_page.show_pdf_page(dst_page.rect, src, pno, clip=clip)
                split_count += 1
            else:
                out.insert_pdf(src, from_page=pno, to_page=pno)
                kept_count += 1
            if seq % 10 == 0 or seq == len(indices) - 1:
                job.progress_pct = min(95, max(5, int(((seq + 1) / max(1, len(indices))) * 95)))

        out.save(str(output_path), garbage=4, deflate=True)
        dir_lbl = "右→左（直排書）" if direction == "rtl" else "左→右（橫排書）"
        extra = f"、原樣保留 {kept_count} 頁直向頁" if kept_count else ""
        return (
            "PyMuPDF 向量跨頁對半拆頁引擎",
            f"已依{dir_lbl}無損拆切 {split_count} 頁跨頁（輸出共 {len(out)} 頁{extra}）",
        )
    finally:
        out.close()
        src.close()


def _tool_add_margins(
    src_path: Path,
    output_path: Path,
    margin_preset: str,
    page_range: str,
    password: str,
    job: JobRecord,
) -> tuple[str, str]:
    """純 PyMuPDF 無損向量擴邊留白：左側裝訂打孔邊、右側康乃爾筆記欄或四邊防列印切邊留白。"""
    preset = (margin_preset or "binding-left").strip().lower()
    mm = 72.0 / 25.4
    # (left_pt, top_pt, right_pt, bottom_pt, label)
    presets = {
        "binding-left": (22.0 * mm, 0.0, 0.0, 0.0, "左側裝訂留白 +22mm"),
        "notes-right": (0.0, 0.0, 68.0 * mm, 0.0, "右側筆記留白欄 +68mm"),
        "even-15mm": (15.0 * mm, 15.0 * mm, 15.0 * mm, 15.0 * mm, "四邊均勻留白 +15mm"),
        "even-25mm": (25.0 * mm, 25.0 * mm, 25.0 * mm, 25.0 * mm, "四邊寬裕留白 +25mm"),
    }
    if preset not in presets:
        preset = "binding-left"
    ml, mt, mr, mb, preset_lbl = presets[preset]

    src = _open_pdf_unlocked(src_path, password)
    out = fitz.open()
    try:
        total = len(src)
        if total == 0:
            raise ValueError("PDF 沒有任何頁面可供擴邊。")
        selected = set(parse_page_spec(page_range, total)) if page_range.strip() else set(range(total))
        for pno in range(total):
            if job.is_cancelled():
                raise JobCancelledError("任務已手動中止。")
            if pno in selected:
                r = src[pno].rect
                new_w = r.width + ml + mr
                new_h = r.height + mt + mb
                dst_page = out.new_page(width=new_w, height=new_h)
                target = fitz.Rect(ml, mt, ml + r.width, mt + r.height)
                dst_page.show_pdf_page(target, src, pno)
                # 右側筆記欄自動繪製淡灰分隔線方便書寫
                if preset == "notes-right":
                    sep_x = ml + r.width + 6.0
                    dst_page.draw_line(
                        fitz.Point(sep_x, 24.0),
                        fitz.Point(sep_x, new_h - 24.0),
                        color=(0.82, 0.86, 0.91),
                        width=0.6,
                        dashes="[4 4] 0",
                    )
            else:
                out.insert_pdf(src, from_page=pno, to_page=pno)
            if pno % 10 == 0 or pno == total - 1:
                job.progress_pct = min(95, max(5, int(((pno + 1) / max(1, total)) * 95)))

        out.save(str(output_path), garbage=4, deflate=True)
        return "PyMuPDF 向量擴邊留白引擎", f"已為 {len(selected)} 頁套用「{preset_lbl}」（無損向量保留可選文字）"
    finally:
        out.close()
        src.close()


def _tool_bates_stamp(
    src_path: Path,
    output_path: Path,
    bates_prefix: str,
    bates_start: int,
    bates_digits: int,
    bates_position: str,
    page_range: str,
    password: str,
    job: JobRecord,
) -> tuple[str, str]:
    """純 PyMuPDF 無損向量 Bates 流水號／證物編號印章（法務／合約／歸檔逐頁連續編號）。"""
    prefix = (bates_prefix or "").strip()[:32]
    start_num = max(1, min(999_999, int(bates_start or 1)))
    digits = max(2, min(8, int(bates_digits or 4)))
    pos = (bates_position or "bottom-right").strip().lower()
    if pos not in ("bottom-right", "top-right", "bottom-left", "top-left"):
        pos = "bottom-right"

    has_non_ascii = any(ord(ch) > 127 for ch in prefix)
    fontname = "china-t" if has_non_ascii else "cour"

    doc = _open_pdf_unlocked(src_path, password)
    try:
        total = len(doc)
        if total == 0:
            raise ValueError("PDF 沒有任何頁面可供加上流水號印章。")
        indices = sorted(set(parse_page_spec(page_range, total))) if page_range.strip() else list(range(total))
        if not indices:
            raise ValueError("頁碼範圍未選取任何頁面。")

        first_label = ""
        last_label = ""
        for seq, pno in enumerate(indices):
            if job.is_cancelled():
                raise JobCancelledError("任務已手動中止。")
            page = doc[pno]
            rect = page.rect
            num = start_num + seq
            label = f"{prefix}{num:0{digits}d}"
            if seq == 0:
                first_label = label
            last_label = label

            # 動態估算印章寬度（防中英長前綴溢出）
            char_units = sum(1.85 if ord(ch) > 127 else 1.05 for ch in label)
            box_w = min(rect.width - 36.0, max(84.0, char_units * 6.8 + 24.0))
            box_h = 22.0
            mx = 22.0
            my = 15.0

            if pos.endswith("right"):
                x1 = rect.width - mx
                x0 = max(mx, x1 - box_w)
            else:
                x0 = mx
                x1 = min(rect.width - mx, x0 + box_w)
            if pos.startswith("top"):
                y0 = my
                y1 = y0 + box_h
            else:
                y1 = rect.height - my
                y0 = max(my, y1 - box_h)

            box = fitz.Rect(x0, y0, x1, y1)
            page.draw_rect(
                box,
                color=(0.72, 0.78, 0.87),
                fill=(0.97, 0.98, 1.0),
                width=0.6,
                overlay=True,
            )
            text_rect = fitz.Rect(x0 + 3.0, y0 + 3.5, x1 - 3.0, y1 + 3.0)
            rc = page.insert_textbox(
                text_rect,
                label,
                fontsize=9.5,
                fontname=fontname,
                color=(0.10, 0.21, 0.42),
                align=fitz.TEXT_ALIGN_CENTER,
                overlay=True,
            )
            if rc < 0:
                page.insert_text(
                    fitz.Point(x0 + 6.0, y0 + 14.5),
                    label,
                    fontsize=8.5,
                    fontname=fontname,
                    color=(0.10, 0.21, 0.42),
                    overlay=True,
                )
            if seq % 10 == 0 or seq == len(indices) - 1:
                job.progress_pct = min(95, max(5, int(((seq + 1) / max(1, len(indices))) * 95)))

        doc.save(str(output_path), garbage=4, deflate=True)
        return (
            "PyMuPDF 向量流水號印章引擎",
            f"已無損標註 {len(indices)} 頁流水號（{first_label} ～ {last_label}）",
        )
    finally:
        doc.close()


def _tool_extract_toc_links(
    src_path: Path,
    output_path: Path,
    password: str,
    job: JobRecord,
) -> tuple[str, str]:
    """純 PyMuPDF 毫秒級抽取 PDF 階層式目錄書籤（TOC）與全份外部超連結總覽報告（.txt）。"""
    doc = _open_pdf_unlocked(src_path, password)
    try:
        total = len(doc)
        meta = doc.metadata or {}
        toc = doc.get_toc(simple=True) or []

        ext_links: list[tuple[int, str]] = []
        unique_urls: list[str] = []
        seen_urls: set[str] = set()
        internal_link_count = 0
        max_links = 2000

        for pno in range(total):
            if job.is_cancelled():
                raise JobCancelledError("任務已手動中止。")
            page_seen: set[str] = set()
            for lnk in doc[pno].get_links() or []:
                uri = str(lnk.get("uri") or "").strip()
                if uri:
                    if uri not in page_seen and len(ext_links) < max_links:
                        page_seen.add(uri)
                        ext_links.append((pno + 1, uri))
                    if uri not in seen_urls and len(unique_urls) < max_links:
                        seen_urls.add(uri)
                        unique_urls.append(uri)
                elif lnk.get("kind") in (fitz.LINK_GOTO, fitz.LINK_NAMED):
                    internal_link_count += 1
            if pno % 20 == 0 or pno == total - 1:
                job.progress_pct = min(95, max(5, int(((pno + 1) / max(1, total)) * 95)))

        lines: list[str] = [
            "# PDF 目錄書籤與超連結結構報告（輕匣 LiteBox）",
            "",
            f"- 檔案標題：{(meta.get('title') or '').strip() or '（未設定）'}",
            f"- 檔案作者：{(meta.get('author') or '').strip() or '（未設定）'}",
            f"- 總頁數：{total} 頁",
            f"- 目錄書籤數：{len(toc)} 項",
            f"- 外部超連結：{len(unique_urls)} 個不重複網址（共出現 {len(ext_links)} 頁次）",
            f"- 內部跳轉連結：{internal_link_count} 處",
            "",
            "## 一、階層式目錄書籤（Table of Contents）",
            "",
        ]
        if toc:
            for item in toc:
                lvl = max(1, int(item[0])) if len(item) > 0 else 1
                title = str(item[1] if len(item) > 1 else "").replace("\r", " ").replace("\n", " ").strip()
                pnum = item[2] if len(item) > 2 else ""
                indent = "  " * (lvl - 1)
                lines.append(f"{indent}- {title} …… 第 {pnum} 頁")
        else:
            lines.append("（此 PDF 未內嵌書籤目錄大綱）")

        lines.extend(["", "## 二、外部超連結清單（依頁碼）", ""])
        if ext_links:
            for pnum, uri in ext_links:
                lines.append(f"- [第 {pnum} 頁] {uri}")
            if len(ext_links) >= max_links:
                lines.append(f"（已達單次輸出上限 {max_links} 筆，後續連結已省略）")
        else:
            lines.append("（此 PDF 未包含外部超連結）")

        output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return (
            "PyMuPDF 目錄與超連結抽取引擎",
            f"已彙整 {len(toc)} 項目錄書籤與 {len(unique_urls)} 個不重複外部超連結（共 {total} 頁）",
        )
    finally:
        doc.close()


_CHAPTER_HEADING_RE = re.compile(
    r"^(?:"
    r"第[一二三四五六七八九十百千0-9]+[篇部章節回條]"
    r"|Chapter\s+\d+"
    r"|Section\s+\d+"
    r"|\d+(?:\.\d+){0,2}\s+\S"
    r")",
    re.IGNORECASE,
)


def _tool_auto_bookmarks(
    src_path: Path,
    output_path: Path,
    password: str,
    job: JobRecord,
) -> tuple[str, str]:
    """純 PyMuPDF 智慧自動生成 PDF 階層式目錄書籤（TOC）：分析內文中位字級與章節編號，無損寫入可點選大綱。"""
    doc = _open_pdf_unlocked(src_path, password)
    try:
        total = len(doc)
        if total == 0:
            raise ValueError("PDF 沒有任何頁面可供分析目錄。")
        if total > 500:
            raise ValueError("自動生成目錄書籤單次上限 500 頁，請先使用「每 N 頁拆檔」分冊處理。")

        size_hist: dict[float, int] = {}
        raw_lines: list[tuple[int, float, bool, str]] = []

        for pno in range(total):
            if job.is_cancelled():
                raise JobCancelledError("任務已手動中止。")
            page = doc[pno]
            rect = page.rect
            pdict = page.get_text("dict")
            for blk in pdict.get("blocks", []):
                if blk.get("type") != 0:
                    continue
                for line in blk.get("lines", []):
                    bbox = line.get("bbox") or (0, 0, 0, 0)
                    # 忽略極頂／極底的頁首頁尾頁碼帶
                    if rect.height > 120 and (bbox[3] < 24.0 or bbox[1] > rect.height - 24.0):
                        continue
                    spans = line.get("spans", [])
                    if not spans:
                        continue
                    text_parts: list[str] = []
                    max_sz = 0.0
                    is_bold = False
                    for sp in spans:
                        t = str(sp.get("text") or "")
                        if not t.strip():
                            continue
                        sz = round(float(sp.get("size") or 0.0), 1)
                        text_parts.append(t)
                        if sz > max_sz:
                            max_sz = sz
                        if (int(sp.get("flags") or 0) & 16) or ("bold" in str(sp.get("font") or "").lower()):
                            is_bold = True
                        if sz >= 5.0:
                            size_hist[sz] = size_hist.get(sz, 0) + len(t.strip())
                    joined = " ".join("".join(text_parts).split()).strip()
                    if 2 <= len(joined) <= 90 and max_sz >= 6.0:
                        raw_lines.append((pno + 1, max_sz, is_bold, joined))
            if pno % 15 == 0 or pno == total - 1:
                job.progress_pct = min(80, max(5, int(((pno + 1) / max(1, total)) * 80)))

        if not size_hist:
            raise ValueError("此 PDF 沒有可選取的文字層（可能為純圖片掃描檔），無法自動偵測章節標題。")

        # 以字數加權中位數決定正文基準字級
        total_chars = sum(size_hist.values())
        acc = 0
        body_size = 11.0
        for sz in sorted(size_hist.keys()):
            acc += size_hist[sz]
            if acc >= total_chars / 2:
                body_size = sz
                break

        candidates: list[tuple[int, float, str]] = []
        seen_per_page: set[tuple[int, str]] = set()
        for pnum, sz, is_bold, text in raw_lines:
            if re.fullmatch(r"[\d\s\-–—/.,:;()\[\]]+", text):
                continue
            if text.lower().startswith(("http://", "https://", "www.")):
                continue
            by_size = sz >= body_size * 1.18
            by_pattern = bool(_CHAPTER_HEADING_RE.match(text)) and len(text) <= 60 and (
                sz >= body_size * 0.98 or is_bold
            )
            if not (by_size or by_pattern):
                continue
            key = (pnum, text)
            if key in seen_per_page:
                continue
            seen_per_page.add(key)
            score_sz = sz + (0.6 if is_bold else 0.0)
            candidates.append((pnum, round(score_sz, 1), text))
            if len(candidates) >= 400:
                break

        if not candidates:
            raise ValueError("未偵測到明顯大於正文字級或具章節編號的標題，無法自動建立目錄書籤。")

        # 依相異字級由大至小分群為 1～3 層階層書籤，並嚴格確保合法父子階層遞增規則
        distinct_sizes = sorted({c[1] for c in candidates}, reverse=True)
        size_to_lvl: dict[float, int] = {}
        for idx, sz in enumerate(distinct_sizes):
            size_to_lvl[sz] = min(3, idx + 1)

        toc: list[list[Any]] = []
        prev_lvl = 0
        for pnum, sz, title in candidates:
            raw_lvl = size_to_lvl.get(sz, 1)
            lvl = 1 if prev_lvl == 0 else min(raw_lvl, prev_lvl + 1)
            toc.append([lvl, title, pnum])
            prev_lvl = lvl

        doc.set_toc(toc)
        doc.save(str(output_path), garbage=4, deflate=True)
        job.progress_pct = 98
        return (
            "PyMuPDF 智慧目錄書籤引擎",
            f"已依正文基準 {body_size:.1f}pt 自動建立 {len(toc)} 項可點選階層目錄書籤（無損保留原版面）",
        )
    finally:
        doc.close()


def _tool_flatten_annotations(
    src_path: Path,
    output_path: Path,
    password: str,
    job: JobRecord,
) -> tuple[str, str]:
    """純 PyMuPDF 無損扁平化：將互動表單欄位（Widgets）與螢光筆／手寫／便利貼註解永久烙印為靜態向量，防跨平台跑版與竄改。"""
    doc = _open_pdf_unlocked(src_path, password)
    try:
        total = len(doc)
        if total == 0:
            raise ValueError("PDF 沒有任何頁面可供扁平化。")
        annot_count = 0
        widget_count = 0
        for pno in range(total):
            if job.is_cancelled():
                raise JobCancelledError("任務已手動中止。")
            page = doc[pno]
            annot_count += sum(1 for _ in (page.annots() or []))
            widget_count += sum(1 for _ in (page.widgets() or []))
        job.progress_pct = 45
        doc.bake(annots=True, widgets=True)
        job.progress_pct = 85
        doc.save(str(output_path), garbage=4, deflate=True)
        if annot_count == 0 and widget_count == 0:
            return (
                "PyMuPDF 表單註解扁平化引擎",
                "此 PDF 原已無互動表單或註解，已完成結構清理輸出",
            )
        return (
            "PyMuPDF 表單註解扁平化引擎",
            f"已將 {widget_count} 個互動表單欄位與 {annot_count} 處註解／標記永久扁平化鎖定（防竄改且跨裝置顯示一致）",
        )
    finally:
        doc.close()


def _safe_csv_table_cell(raw: Any) -> str:
    """正規化 PDF 表格儲存格換行並防範 Excel 公式注入（保留合法正負數字）。"""
    text = re.sub(r"\s+", " ", str(raw or "")).strip()
    if not text:
        return ""
    head = text[0]
    if head in ("=", "@"):
        return f"'{text}"
    if head in ("+", "-"):
        # 允許一般財務負數／正數（如 -1200.5、+3.5%），僅防範公式指令
        if not re.match(r"^[+-]\d+(?:,\d{3})*(?:\.\d+)?%?$", text):
            return f"'{text}"
    return text


def _tool_extract_tables_csv(
    src_path: Path,
    output_path: Path,
    page_range: str,
    password: str,
    job: JobRecord,
) -> tuple[str, str]:
    """純 PyMuPDF 原生表格偵測引擎（find_tables）：毫秒級抽取 PDF 表格並輸出臺灣 Excel 無亂碼 UTF-8 BOM CSV。"""
    doc = _open_pdf_unlocked(src_path, password)
    try:
        total = len(doc)
        if total == 0:
            raise ValueError("PDF 沒有任何頁面可供抽取表格。")
        indices = parse_page_spec(page_range, total) if page_range.strip() else list(range(total))
        if len(indices) > 120:
            raise ValueError("單次抽取表格上限 120 頁，請使用頁碼範圍（例：1-50）分批處理以維持 1C1G 低延遲。")

        extracted_blocks: list[tuple[int, int, list[list[str]]]] = []
        total_rows = 0
        for seq, pno in enumerate(indices):
            if job.is_cancelled():
                raise JobCancelledError("任務已手動中止。")
            page = doc[pno]
            finder = page.find_tables()
            tables = list(getattr(finder, "tables", None) or [])
            for t_idx, tbl in enumerate(tables, start=1):
                raw_rows = tbl.extract() or []
                clean_rows: list[list[str]] = []
                for row in raw_rows:
                    cells = [_safe_csv_table_cell(c) for c in (row or [])]
                    if any(cells):
                        clean_rows.append(cells)
                if clean_rows:
                    extracted_blocks.append((pno + 1, t_idx, clean_rows))
                    total_rows += len(clean_rows)
            if seq % 5 == 0 or seq == len(indices) - 1:
                job.progress_pct = min(94, max(5, int(((seq + 1) / max(1, len(indices))) * 94)))

        if not extracted_blocks:
            raise ValueError(
                "此 PDF 未偵測到可抽取的結構化框線表格（若為掃描影像檔，請改用『PDF → Word (離線 OCR / AI 視覺)』還原）。"
            )

        multi = len(extracted_blocks) > 1
        with output_path.open("w", encoding="utf-8-sig", newline="") as fp:
            writer = csv.writer(fp)
            for b_idx, (pnum, t_idx, rows) in enumerate(extracted_blocks):
                if b_idx > 0:
                    writer.writerow([])
                if multi:
                    writer.writerow([f"# 第 {pnum} 頁 · 表格 {t_idx}"])
                for r in rows:
                    writer.writerow(r)

        job.progress_pct = 98
        return (
            "PyMuPDF 原生表格抽取引擎 (UTF-8 BOM CSV)",
            f"已從 {len(indices)} 頁中精準抽出 {len(extracted_blocks)} 張表格（共 {total_rows} 列，可直接以 Excel 開啟零亂碼）",
        )
    finally:
        doc.close()


_SOFT_DARK_LUT = [int(round(24 + (i * (234 - 24)) / 255.0)) for i in range(256)] * 3


def _tool_invert_dark_mode(
    src_path: Path,
    output_path: Path,
    dark_style: str,
    page_range: str,
    password: str,
    job: JobRecord,
) -> tuple[str, str]:
    """將白底黑字 PDF 轉為護眼深色夜間閱讀版（逐頁動態安全 DPI、C++ 原生反相，1C1G 低記憶體串流寫出）。"""
    style = (dark_style or "soft_slate").strip().lower()
    if style not in ("soft_slate", "pure_invert"):
        style = "soft_slate"

    src_doc = _open_pdf_unlocked(src_path, password)
    out_doc = fitz.open()
    try:
        total = len(src_doc)
        if total == 0:
            raise ValueError("PDF 沒有任何頁面可供轉換深色模式。")
        all_pages = not page_range.strip()
        indices = list(range(total)) if all_pages else parse_page_spec(page_range, total)
        if len(indices) > 100:
            raise ValueError("護眼深色模式單次上限 100 頁，請使用頁碼範圍（例：1-50）分批處理以保護 1C1G 記憶體。")

        for seq, pno in enumerate(indices):
            if job.is_cancelled():
                raise JobCancelledError("任務已手動中止。")
            page = src_doc[pno]
            rect = page.rect
            longest_in = max(0.5, max(rect.width, rect.height) / 72.0)
            safe_dpi = max(72, min(150, int(1900 / longest_in)))
            pix = page.get_pixmap(dpi=safe_dpi, alpha=False)
            try:
                pix.invert_irect(pix.irect)
                img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                try:
                    if style == "soft_slate":
                        mapped = img.point(_SOFT_DARK_LUT)
                        img.close()
                        img = mapped
                    buf = io.BytesIO()
                    img.save(buf, format="JPEG", quality=86, optimize=True)
                    jpg_bytes = buf.getvalue()
                finally:
                    img.close()
            finally:
                pix = None

            out_page = out_doc.new_page(width=rect.width, height=rect.height)
            out_page.insert_image(out_page.rect, stream=jpg_bytes)
            if seq % 3 == 0 or seq == len(indices) - 1:
                job.progress_pct = min(94, max(5, int(((seq + 1) / max(1, len(indices))) * 94)))

        if all_pages:
            orig_toc = src_doc.get_toc(simple=True)
            if orig_toc:
                try:
                    out_doc.set_toc(orig_toc)
                except Exception:
                    pass

        out_doc.save(str(output_path), garbage=4, deflate=True)
        job.progress_pct = 98
        style_label = "柔和深炭護眼模式" if style == "soft_slate" else "純黑高對比反相模式"
        return (
            "PyMuPDF 深色夜間閱讀渲染引擎",
            f"已將 {len(indices)} 頁轉換為{style_label}（適合夜間平板與低光螢幕閱讀）",
        )
    finally:
        out_doc.close()
        src_doc.close()


def _tool_search_text(
    src_path: Path,
    output_path: Path,
    search_terms_raw: str,
    case_sensitive: bool,
    page_range: str,
    password: str,
    job: JobRecord,
) -> tuple[str, str]:
    """純 PyMuPDF 全文關鍵字精準搜尋定位報告（.txt）：支援多組關鍵字、頁碼統計與前後文脈絡摘錄。"""
    raw_tokens = [t.strip() for t in re.split(r"[,，;\n\r]+", search_terms_raw or "") if t.strip()]
    terms: list[str] = []
    seen_t: set[str] = set()
    for tok in raw_tokens:
        key = tok if case_sensitive else tok.lower()
        if key not in seen_t:
            seen_t.add(key)
            terms.append(tok)
        if len(terms) >= 20:
            break
    if not terms:
        raise ValueError("請輸入至少 1 組欲搜尋的關鍵字（多組可用逗號或換行分隔）。")

    doc = _open_pdf_unlocked(src_path, password)
    try:
        total = len(doc)
        if total == 0:
            raise ValueError("PDF 沒有任何頁面可供搜尋。")
        indices = parse_page_spec(page_range, total) if page_range.strip() else list(range(total))
        if len(indices) > 500:
            raise ValueError("全文關鍵字搜尋單次上限 500 頁，請先縮小頁碼範圍。")

        flags = 0 if case_sensitive else re.IGNORECASE
        patterns = [(t, re.compile(re.escape(t), flags)) for t in terms]
        term_counts: dict[str, int] = {t: 0 for t in terms}
        term_pages: dict[str, list[int]] = {t: [] for t in terms}
        hit_entries: list[str] = []
        max_hits = 1500
        total_hits = 0

        for seq, pno in enumerate(indices):
            if job.is_cancelled():
                raise JobCancelledError("任務已手動中止。")
            raw_text = doc[pno].get_text("text") or ""
            flat_text = re.sub(r"\s+", " ", raw_text).strip()
            if flat_text:
                for term, pat in patterns:
                    matches = list(pat.finditer(flat_text))
                    if not matches:
                        continue
                    term_counts[term] += len(matches)
                    term_pages[term].append(pno + 1)
                    for m in matches:
                        total_hits += 1
                        if len(hit_entries) < max_hits:
                            s_idx = max(0, m.start() - 40)
                            e_idx = min(len(flat_text), m.end() + 45)
                            snippet = flat_text[s_idx:e_idx]
                            pre = "…" if s_idx > 0 else ""
                            suf = "…" if e_idx < len(flat_text) else ""
                            hit_entries.append(f"- [第 {pno + 1} 頁] 【{term}】 {pre}{snippet}{suf}")
            if seq % 20 == 0 or seq == len(indices) - 1:
                job.progress_pct = min(94, max(5, int(((seq + 1) / max(1, len(indices))) * 94)))

        lines: list[str] = [
            "# PDF 全文關鍵字搜尋定位報告（輕匣 LiteBox）",
            "",
            f"- 掃描頁數：{len(indices)} 頁（全份 {total} 頁）",
            f"- 搜尋關鍵字（共 {len(terms)} 組）：{'、'.join(terms)}",
            f"- 比對模式：{'區分大小寫' if case_sensitive else '不分大小寫'}",
            f"- 總計命中：{total_hits} 處",
            "",
            "## 一、關鍵字頁次統計總覽",
            "",
        ]
        for term in terms:
            pgs = term_pages[term]
            pg_str = ", ".join(str(p) for p in pgs[:60]) + ("…" if len(pgs) > 60 else "")
            lines.append(f"- 【{term}】：共 {term_counts[term]} 處" + (f"（出現於第 {pg_str} 頁）" if pgs else "（未出現）"))

        lines.extend(["", "## 二、逐頁上下文定位明細", ""])
        if hit_entries:
            lines.extend(hit_entries)
            if total_hits > max_hits:
                lines.append(f"（已達單次報告上限 {max_hits} 筆，後續命中已略過）")
        else:
            lines.append("（在指定頁面範圍內未找到任何相符文字；若為掃描影像檔，請先轉 Word / OCR。）")

        output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        job.progress_pct = 98
        return (
            "PyMuPDF 全文關鍵字定位搜尋引擎",
            f"已掃描 {len(indices)} 頁，共命中 {total_hits} 處關鍵字並輸出上下文頁碼報告",
        )
    finally:
        doc.close()


def _tool_contact_sheet(
    src_path: Path,
    output_path: Path,
    grid_preset: str,
    page_range: str,
    password: str,
    job: JobRecord,
) -> tuple[str, str]:
    """純 PyMuPDF 向量無損縮圖總覽表（Contact Sheet）：將多頁 PDF 依 3×4 或 4×5 網格拼成帶頁碼的 A4 索引總覽。"""
    preset = (grid_preset or "3x4").strip().lower()
    grid_map = {"3x4": (3, 4), "4x5": (4, 5)}
    cols, rows = grid_map.get(preset, (3, 4))
    per_sheet = cols * rows

    src_doc = _open_pdf_unlocked(src_path, password)
    out_doc = fitz.open()
    try:
        total = len(src_doc)
        if total == 0:
            raise ValueError("PDF 沒有任何頁面可供產生縮圖總覽。")
        indices = parse_page_spec(page_range, total) if page_range.strip() else list(range(total))
        if len(indices) > 400:
            raise ValueError("縮圖總覽單次上限 400 頁，請縮小頁碼範圍後分批處理。")

        a4_w, a4_h = 595.28, 841.89
        margin_x, margin_y = 26.0, 28.0
        gap_x, gap_y = 10.0, 12.0
        label_h = 13.0
        cell_w = (a4_w - margin_x * 2 - gap_x * (cols - 1)) / cols
        cell_h = (a4_h - margin_y * 2 - gap_y * (rows - 1)) / rows
        thumb_h = max(24.0, cell_h - label_h)

        sheet_count = 0
        for start in range(0, len(indices), per_sheet):
            if job.is_cancelled():
                raise JobCancelledError("任務已手動中止。")
            batch = indices[start : start + per_sheet]
            sheet = out_doc.new_page(width=a4_w, height=a4_h)
            sheet_count += 1
            for slot, pno in enumerate(batch):
                r_idx, c_idx = divmod(slot, cols)
                cx = margin_x + c_idx * (cell_w + gap_x)
                cy = margin_y + r_idx * (cell_h + gap_y)

                srect = src_doc[pno].rect
                sw = max(1.0, float(srect.width))
                sh = max(1.0, float(srect.height))
                scale = min((cell_w - 4.0) / sw, (thumb_h - 4.0) / sh)
                dw, dh = sw * scale, sh * scale
                dx = cx + (cell_w - dw) / 2.0
                dy = cy + (thumb_h - dh) / 2.0
                target_rect = fitz.Rect(dx, dy, dx + dw, dy + dh)

                # 繪製淡灰外框並無損向量貼入縮圖頁
                sheet.draw_rect(target_rect, color=(0.76, 0.80, 0.86), width=0.6)
                sheet.show_pdf_page(target_rect, src_doc, pno)

                # 頁碼標註
                lbl_rect = fitz.Rect(cx, cy + thumb_h + 1.0, cx + cell_w, cy + cell_h + 2.0)
                sheet.insert_textbox(
                    lbl_rect,
                    f"P.{pno + 1}",
                    fontsize=8.5,
                    fontname="helv",
                    align=1,
                    color=(0.24, 0.30, 0.38),
                )

            job.progress_pct = min(94, max(5, int(((start + len(batch)) / max(1, len(indices))) * 94)))

        out_doc.save(str(output_path), garbage=4, deflate=True)
        job.progress_pct = 98
        return (
            "PyMuPDF 純向量縮圖總覽引擎",
            f"已將 {len(indices)} 頁無損彙整為 {sheet_count} 頁 {cols}×{rows} 縮圖索引總覽（每頁附頁碼與細邊框）",
        )
    finally:
        out_doc.close()
        src_doc.close()


def _tool_booklet(
    src_path: Path,
    output_path: Path,
    page_range: str,
    password: str,
    job: JobRecord,
) -> tuple[str, str]:
    """純向量騎馬釘小冊子雙面列印拼版：補齊 4 的倍數頁，依 (M,1)、(2,M-1)… 順序排入橫向 A4，對折即成小冊子。"""
    src = _open_pdf_unlocked(src_path, password)
    out = fitz.open()
    try:
        indices = parse_page_spec(page_range, len(src))
        if len(indices) > 200:
            raise ValueError("騎馬釘小冊子拼版單次上限 200 頁，請用頁碼範圍分冊處理。")

        padded: list[int | None] = list(indices)
        while len(padded) % 4 != 0:
            padded.append(None)

        m = len(padded)
        sheet_w, sheet_h = 841.89, 595.28  # A4 橫向
        margin = 16.0
        half_w = sheet_w / 2.0
        left_rect = fitz.Rect(margin, margin, half_w - margin / 2.0, sheet_h - margin)
        right_rect = fitz.Rect(half_w + margin / 2.0, margin, sheet_w - margin, sheet_h - margin)

        # 依騎馬釘正反頁序配對：第 k 張正面 = (M-2k, 2k+1)，背面 = (2k+2, M-2k-1)
        pairs: list[tuple[int | None, int | None]] = []
        for k in range(m // 4):
            pairs.append((padded[m - 1 - 2 * k], padded[2 * k]))
            pairs.append((padded[2 * k + 1], padded[m - 2 - 2 * k]))

        total_sides = len(pairs)
        for idx, (l_pno, r_pno) in enumerate(pairs):
            if job.is_cancelled():
                raise JobCancelledError("任務已手動中止。")
            sheet = out.new_page(width=sheet_w, height=sheet_h)
            if l_pno is not None:
                sheet.show_pdf_page(left_rect, src, l_pno, keep_proportion=True)
            if r_pno is not None:
                sheet.show_pdf_page(right_rect, src, r_pno, keep_proportion=True)
            # 中央極細摺線輔助
            sheet.draw_line(
                fitz.Point(half_w, margin),
                fitz.Point(half_w, sheet_h - margin),
                color=(0.82, 0.85, 0.90),
                width=0.5,
                dashes="[3 3] 0",
            )
            job.progress_pct = min(95, max(5, int(((idx + 1) / max(1, total_sides)) * 95)))

        out.save(str(output_path), garbage=4, deflate=True)
        pad_note = f"（自動補白 {m - len(indices)} 頁至 {m} 頁）" if m > len(indices) else ""
        return (
            "PyMuPDF 向量騎馬釘拼版引擎",
            f"已將 {len(indices)} 頁排成 {total_sides} 面（{total_sides // 2} 張雙面短邊翻轉列印 A4）{pad_note}",
        )
    finally:
        out.close()
        src.close()


def _tool_flatten_text(
    src_path: Path,
    output_path: Path,
    page_range: str,
    password: str,
    job: JobRecord,
) -> tuple[str, str]:
    """超低耗能逐頁提取 PDF 純文字為乾淨 UTF-8 .TXT（適合貼給 AI 摘要、翻譯或全文檢索）。"""
    src = _open_pdf_unlocked(src_path, password)
    try:
        indices = parse_page_spec(page_range, len(src))
        chunks: list[str] = []
        non_empty = 0
        total_chars = 0
        for pos, pno in enumerate(indices):
            if job.is_cancelled():
                raise JobCancelledError("任務已手動中止。")
            txt = (src[pno].get_text("text") or "").strip()
            if txt:
                non_empty += 1
                total_chars += len(txt)
            chunks.append(f"=== 第 {pno + 1} 頁 ===\n{txt if txt else '（此頁無內嵌文字層，若為掃描檔請改用 PDF 轉 Word OCR）'}")
            job.progress_pct = min(95, max(5, int(((pos + 1) / max(1, len(indices))) * 95)))

        output_path.write_text("\n\n".join(chunks) + "\n", encoding="utf-8")
        return (
            "PyMuPDF 純文字極速提取引擎",
            f"已自 {len(indices)} 頁提取純文字（含字頁數 {non_empty} 頁 · 共 {total_chars:,} 字元）",
        )
    finally:
        src.close()


def _tool_remove_blank(
    src_path: Path,
    output_path: Path,
    password: str,
    job: JobRecord,
) -> tuple[str, str]:
    """超低耗能自動偵測並移除掃描件全白頁（先檢文字，再以 36 DPI 灰階抽樣判別非白像素比例）。"""
    src = _open_pdf_unlocked(src_path, password)
    out = fitz.open()
    try:
        total = len(src)
        kept: list[int] = []
        removed_pages: list[int] = []
        low_mat = fitz.Matrix(0.5, 0.5)  # 36 DPI，單頁灰階僅約 10 KB

        for pno in range(total):
            if job.is_cancelled():
                raise JobCancelledError("任務已手動中止。")
            page = src[pno]
            text = (page.get_text("text") or "").strip()
            if len(text) >= 4:
                kept.append(pno)
            else:
                pix = page.get_pixmap(matrix=low_mat, colorspace=fitz.csGRAY, alpha=False)
                samples = pix.samples
                n_pix = max(1, len(samples))
                # 計算明顯非白色（灰階值 < 245）的像素比例
                dark = sum(1 for b in samples if b < 245)
                pix = None
                if (dark / n_pix) >= 0.004:
                    kept.append(pno)
                else:
                    removed_pages.append(pno + 1)
            job.progress_pct = min(92, max(5, int(((pno + 1) / max(1, total)) * 92)))

        if not kept:
            raise ValueError("所有頁面皆判定為空白頁，已中止處理以避免產出空檔案。")

        for pno in kept:
            out.insert_pdf(src, from_page=pno, to_page=pno)
        out.save(str(output_path), garbage=4, deflate=True)
        if not removed_pages:
            return "PyMuPDF 空白頁偵測引擎", f"掃描全部 {total} 頁皆含有效內容，未移除任何頁面"
        sample_list = ", ".join(str(p) for p in removed_pages[:8])
        more = "…" if len(removed_pages) > 8 else ""
        return (
            "PyMuPDF 空白頁偵測引擎",
            f"原 {total} 頁 → 已自動移除 {len(removed_pages)} 張空白頁（第 {sample_list}{more} 頁），保留 {len(kept)} 頁",
        )
    finally:
        out.close()
        src.close()


def _tool_crop_margins(
    src_path: Path,
    output_path: Path,
    page_range: str,
    password: str,
    job: JobRecord,
) -> tuple[str, str]:
    """向量無損自動裁切 PDF 四周過寬白邊（調整 CropBox，不重編碼、畫質零損）。"""
    doc = _open_pdf_unlocked(src_path, password)
    try:
        total = len(doc)
        indices = sorted(set(parse_page_spec(page_range, total)))
        cropped_cnt = 0
        padding = 14.0

        for i, pno in enumerate(indices):
            if job.is_cancelled():
                raise JobCancelledError("任務已手動中止。")
            page = doc[pno]
            media = page.mediabox
            union: fitz.Rect | None = None

            def _expand(r: fitz.Rect) -> None:
                nonlocal union
                if r.is_empty or r.is_infinite:
                    return
                clipped = r & media
                if clipped.is_empty:
                    return
                union = clipped if union is None else (union | clipped)

            for blk in page.get_text("blocks"):
                if len(blk) >= 5 and str(blk[4]).strip():
                    _expand(fitz.Rect(blk[0], blk[1], blk[2], blk[3]))
            for img in page.get_images(full=True):
                try:
                    for bbox in page.get_image_rects(img[0]):
                        _expand(bbox)
                except Exception:
                    pass
            for drw in page.get_drawings():
                r = drw.get("rect")
                if r:
                    # 忽略滿版背景外框以免抵銷裁切
                    if r.width < media.width * 0.96 or r.height < media.height * 0.96:
                        _expand(r)

            if union is not None and union.width >= 36 and union.height >= 36:
                target = fitz.Rect(
                    max(media.x0, union.x0 - padding),
                    max(media.y0, union.y0 - padding),
                    min(media.x1, union.x1 + padding),
                    min(media.y1, union.y1 + padding),
                )
                if target.width >= 48 and target.height >= 48:
                    page.set_cropbox(target)
                    cropped_cnt += 1
            job.progress_pct = min(95, max(5, int(((i + 1) / max(1, len(indices))) * 95)))

        doc.save(str(output_path), garbage=4, deflate=True)
        return "PyMuPDF 向量無損切邊引擎", f"已自動裁切 {cropped_cnt} / {len(indices)} 頁的四周多餘白邊"
    finally:
        doc.close()


def _tool_grayscale(
    src_path: Path,
    output_path: Path,
    page_range: str,
    dpi: int,
    password: str,
    job: JobRecord,
) -> tuple[str, str]:
    """將彩色 PDF 轉為清晰純灰階省墨列印版（逐頁釋放 Pixmap，維持 1C1G 低記憶體）。"""
    eff_dpi = max(96, min(180, int(dpi or 144)))
    src = _open_pdf_unlocked(src_path, password)
    out = fitz.open()
    try:
        indices = parse_page_spec(page_range, len(src))
        if len(indices) > MAX_GRAYSCALE_PAGES:
            raise ValueError(
                f"為保護 1C1G 伺服器效能，PDF 灰階化單次上限為 {MAX_GRAYSCALE_PAGES} 頁（目前 {len(indices)} 頁），請指定頁碼範圍。"
            )
        for idx, pno in enumerate(indices):
            if job.is_cancelled():
                raise JobCancelledError("任務已手動中止。")
            src_page = src[pno]
            rect = src_page.rect
            pix = src_page.get_pixmap(
                matrix=_safe_page_matrix(rect, eff_dpi, MAX_GRAYSCALE_LONG_EDGE_PX),
                colorspace=fitz.csGRAY,
                alpha=False,
            )
            im = Image.frombytes("L", (pix.width, pix.height), pix.samples)
            pix = None
            buf = io.BytesIO()
            try:
                im.save(buf, format="JPEG", quality=82, optimize=True)
            finally:
                im.close()
            new_page = out.new_page(width=rect.width, height=rect.height)
            new_page.insert_image(new_page.rect, stream=buf.getvalue())
            job.progress_pct = min(95, max(5, int(((idx + 1) / len(indices)) * 95)))

        out.save(str(output_path), garbage=4, deflate=True)
        return "PyMuPDF 灰階省墨列印引擎", f"已將 {len(indices)} 頁轉為純灰階省墨 PDF（{eff_dpi} DPI）"
    finally:
        out.close()
        src.close()


def _tool_images_to_pdf(input_paths: list[Path], output_path: Path, job: JobRecord) -> tuple[str, str]:
    if not input_paths:
        raise ValueError("請至少上傳 1 張圖片。")
    out_doc = fitz.open()
    try:
        for idx, img_path in enumerate(input_paths):
            if job.is_cancelled():
                raise JobCancelledError("任務已手動中止。")
            try:
                with Image.open(img_path) as src_img:
                    if src_img.width <= 0 or src_img.height <= 0:
                        raise ValueError(f"第 {idx + 1} 張圖片尺寸無效。")
                    if src_img.width * src_img.height > MAX_PDF_IMAGE_PIXELS:
                        raise ValueError(
                            f"第 {idx + 1} 張圖片像素量過大（{src_img.width}×{src_img.height}，超過 8,000 萬像素安全上限），已中止以保護 1C1G 記憶體。"
                        )
                    created_imgs: list[Image.Image] = []
                    try:
                        im = ImageOps.exif_transpose(src_img)
                        if im is not src_img:
                            created_imgs.append(im)
                        has_alpha = im.mode in ("RGBA", "LA", "PA") or (
                            im.mode == "P" and "transparency" in im.info
                        )
                        if has_alpha:
                            rgba = im.convert("RGBA")
                            created_imgs.append(rgba)
                            bg = Image.new("RGB", rgba.size, (255, 255, 255))
                            created_imgs.append(bg)
                            bg.paste(rgba, mask=rgba.split()[3])
                            im = bg
                        elif im.mode != "RGB":
                            im = im.convert("RGB")
                            created_imgs.append(im)
                        if max(im.size) > 2200:
                            if im is src_img:
                                im = im.copy()
                                created_imgs.append(im)
                            im.thumbnail((2200, 2200), Image.Resampling.LANCZOS)
                        buf = io.BytesIO()
                        im.save(buf, format="JPEG", quality=86, optimize=True)
                        w, h = im.size
                    finally:
                        for cimg in created_imgs:
                            try:
                                cimg.close()
                            except Exception:
                                pass
            except Image.DecompressionBombError:
                raise ValueError(f"第 {idx + 1} 張圖片像素尺寸過大（疑似解壓炸彈），已中止以保護伺服器記憶體。")
            except ValueError:
                raise
            except Exception:
                raise ValueError(f"第 {idx + 1} 張圖片解碼失敗或檔案已損毀，請確認圖片格式是否完整。")

            landscape = w > h * 1.1
            page_w, page_h = (841.89, 595.28) if landscape else (595.28, 841.89)
            margin = 24.0
            scale = min((page_w - margin * 2) / w, (page_h - margin * 2) / h)
            dw, dh = w * scale, h * scale
            x0 = (page_w - dw) / 2.0
            y0 = (page_h - dh) / 2.0
            page = out_doc.new_page(width=page_w, height=page_h)
            page.insert_image(fitz.Rect(x0, y0, x0 + dw, y0 + dh), stream=buf.getvalue())
            job.progress_pct = min(95, max(5, int(((idx + 1) / len(input_paths)) * 95)))

        out_doc.save(str(output_path), garbage=4, deflate=True)
        return "PyMuPDF + pillow-heif 多圖轉 PDF", f"已將 {len(input_paths)} 張照片依序封裝為 A4 PDF"
    finally:
        out_doc.close()


def process_pdf_tool(job: JobRecord) -> dict[str, Any]:
    opts = job.options or {}
    tool = str(opts.get("tool") or "").lower().strip()
    if tool not in VALID_PDF_TOOLS:
        raise ValueError(f"不支援的 PDF 工具操作：{tool}")

    all_inputs = [job.input_path] + [Path(p) for p in (opts.get("extra_input_paths") or [])]
    stem = Path(job.original_filename).stem
    password = str(opts.get("pdf_password") or "")
    page_range = str(opts.get("page_range") or "")

    tag_map = {
        "merge": "_merged",
        "split": "_extracted",
        "rotate": "_rotated",
        "watermark": "_watermarked",
        "page_numbers": "_numbered",
        "nup": "_nup",
        "booklet": "_booklet",
        "remove_blank": "_noblank",
        "crop_margins": "_cropped",
        "grayscale": "_gray",
        "compare_diff": "_diff_report",
        "flatten_text": "_text",
        "encrypt": "_protected",
        "decrypt": "_unlocked",
        "sign_stamp": "_signed",
        "redact_text": "_redacted",
        "to_image": "_pages",
        "to_images_zip": "_pages_zip",
        "extract_images": "_images",
        "extract_office_media": "_media",
        "strip_meta": "_clean",
        "edit_meta": "_meta",
        "repair_clean": "_repaired",
        "interleave": "_interleaved",
        "normalize_a4": "_normalized",
        "split_chunks": "_chunks",
        "header_footer": "_hf",
        "reverse_pages": "_reversed",
        "insert_blank": "_with_blanks",
        "split_spread": "_single_pages",
        "add_margins": "_margins",
        "bates_stamp": "_bates",
        "extract_toc_links": "_toc_links",
        "auto_bookmarks": "_bookmarked",
        "flatten_annotations": "_flattened",
        "extract_tables_csv": "_tables",
        "invert_dark_mode": "_dark",
        "search_text": "_search_report",
        "contact_sheet": "_contact_sheet",
        "images_to_pdf": "_bundle",
    }

    if tool == "to_image":
        img_fmt = str(opts.get("image_format") or "jpg").lower().strip()
        if img_fmt not in ("jpg", "png", "webp"):
            img_fmt = "jpg"
        out_ext = img_fmt
    elif tool in ("to_images_zip", "extract_images", "extract_office_media", "split_chunks"):
        out_ext = "zip"
    elif tool in ("compare_diff", "flatten_text", "extract_toc_links", "search_text"):
        out_ext = "txt"
    elif tool == "extract_tables_csv":
        out_ext = "csv"
    else:
        out_ext = "pdf"

    output_filename = f"{stem}{tag_map[tool]}.{out_ext}"
    output_path = job.job_dir / output_filename

    input_names = opts.get("input_names") if isinstance(opts.get("input_names"), list) else None

    if tool == "merge":
        eng, note = _tool_merge(all_inputs, output_path, job, input_names=input_names, password=password)
    elif tool == "split":
        eng, note = _tool_split(job.input_path, output_path, page_range, password, job)
    elif tool == "rotate":
        eng, note = _tool_rotate(
            job.input_path, output_path, _safe_int(opts.get("rotate_angle"), 90), page_range, password, job
        )
    elif tool == "watermark":
        eng, note = _tool_watermark(
            job.input_path,
            output_path,
            str(opts.get("watermark_text") or ""),
            _safe_float(opts.get("watermark_opacity"), 0.22, 0.06, 0.75),
            page_range,
            password,
            job,
        )
    elif tool == "page_numbers":
        eng, note = _tool_page_numbers(
            job.input_path,
            output_path,
            page_range,
            str(opts.get("page_num_pos") or "bottom-center"),
            str(opts.get("page_num_format") or "slash"),
            _safe_int(opts.get("page_num_start"), 1, 1, 999999),
            password,
            job,
        )
    elif tool == "nup":
        eng, note = _tool_nup(
            job.input_path,
            output_path,
            str(opts.get("nup_layout") or "2up"),
            page_range,
            password,
            job,
        )
    elif tool == "booklet":
        eng, note = _tool_booklet(job.input_path, output_path, page_range, password, job)
    elif tool == "remove_blank":
        eng, note = _tool_remove_blank(job.input_path, output_path, password, job)
    elif tool == "crop_margins":
        eng, note = _tool_crop_margins(job.input_path, output_path, page_range, password, job)
    elif tool == "grayscale":
        eng, note = _tool_grayscale(
            job.input_path,
            output_path,
            page_range,
            _safe_int(opts.get("image_dpi"), 144, 72, 220),
            password,
            job,
        )
    elif tool == "compare_diff":
        eng, note = _tool_compare_diff(all_inputs, output_path, job, input_names=input_names)
    elif tool == "flatten_text":
        eng, note = _tool_flatten_text(job.input_path, output_path, page_range, password, job)
    elif tool == "encrypt":
        eng, note = _tool_encrypt(
            job.input_path,
            output_path,
            password,
            allow_print=bool(opts.get("allow_print", True)),
            allow_copy=bool(opts.get("allow_copy", True)),
            job=job,
        )
    elif tool == "decrypt":
        eng, note = _tool_decrypt(job.input_path, output_path, password, job=job)
    elif tool == "sign_stamp":
        if len(all_inputs) < 2:
            raise ValueError("PDF 電子簽名／蓋章需要上傳 1 份 PDF 與 1 張簽名／印章圖片。")
        eng, note = _tool_sign_stamp(
            all_inputs[0],
            all_inputs[1],
            output_path,
            page_range,
            str(opts.get("stamp_position") or "bottom-right"),
            _safe_float(opts.get("stamp_scale"), 0.24, 0.08, 0.55),
            password,
            job,
        )
    elif tool == "redact_text":
        eng, note = _tool_redact_text(
            job.input_path,
            output_path,
            str(opts.get("redact_terms") or ""),
            bool(opts.get("redact_auto_pii", False)),
            page_range,
            password,
            job,
        )
    elif tool == "strip_meta":
        eng, note = _tool_strip_meta(job.input_path, output_path, password, job=job)
    elif tool == "edit_meta":
        eng, note = _tool_edit_meta(
            job.input_path,
            output_path,
            {
                "title": str(opts.get("meta_title") or ""),
                "author": str(opts.get("meta_author") or ""),
                "subject": str(opts.get("meta_subject") or ""),
                "keywords": str(opts.get("meta_keywords") or ""),
            },
            password,
            job=job,
        )
    elif tool == "repair_clean":
        eng, note = _tool_repair_clean(job.input_path, output_path, password, job=job)
    elif tool == "interleave":
        eng, note = _tool_interleave(
            all_inputs,
            output_path,
            bool(opts.get("reverse_second", True)),
            password,
            job,
        )
    elif tool == "normalize_a4":
        eng, note = _tool_normalize_a4(
            job.input_path,
            output_path,
            str(opts.get("paper_size") or "a4-auto"),
            page_range,
            password,
            job,
        )
    elif tool == "split_chunks":
        eng, note = _tool_split_chunks(
            job.input_path,
            output_path,
            _safe_int(opts.get("chunk_size"), 1, 1, 500),
            stem,
            password,
            job,
        )
    elif tool == "header_footer":
        eng, note = _tool_header_footer(
            job.input_path,
            output_path,
            str(opts.get("header_text") or ""),
            str(opts.get("footer_text") or ""),
            page_range,
            password,
            job,
        )
    elif tool == "reverse_pages":
        eng, note = _tool_reverse_pages(job.input_path, output_path, password, job)
    elif tool == "insert_blank":
        eng, note = _tool_insert_blank(
            job.input_path,
            output_path,
            str(opts.get("blank_mode") or "after_each"),
            page_range,
            password,
            job,
        )
    elif tool == "split_spread":
        eng, note = _tool_split_spread(
            job.input_path,
            output_path,
            str(opts.get("spread_direction") or "ltr"),
            page_range,
            password,
            job,
        )
    elif tool == "add_margins":
        eng, note = _tool_add_margins(
            job.input_path,
            output_path,
            str(opts.get("margin_preset") or "binding-left"),
            page_range,
            password,
            job,
        )
    elif tool == "bates_stamp":
        eng, note = _tool_bates_stamp(
            job.input_path,
            output_path,
            str(opts.get("bates_prefix") or "EXH-"),
            _safe_int(opts.get("bates_start"), 1, 1, 9999999),
            _safe_int(opts.get("bates_digits"), 4, 2, 8),
            str(opts.get("bates_position") or "bottom-right"),
            page_range,
            password,
            job,
        )
    elif tool == "extract_toc_links":
        eng, note = _tool_extract_toc_links(job.input_path, output_path, password, job)
    elif tool == "auto_bookmarks":
        eng, note = _tool_auto_bookmarks(job.input_path, output_path, password, job)
    elif tool == "flatten_annotations":
        eng, note = _tool_flatten_annotations(job.input_path, output_path, password, job)
    elif tool == "extract_tables_csv":
        eng, note = _tool_extract_tables_csv(job.input_path, output_path, page_range, password, job)
    elif tool == "invert_dark_mode":
        eng, note = _tool_invert_dark_mode(
            job.input_path,
            output_path,
            str(opts.get("dark_style") or "soft_slate"),
            page_range,
            password,
            job,
        )
    elif tool == "search_text":
        eng, note = _tool_search_text(
            job.input_path,
            output_path,
            str(opts.get("search_terms") or ""),
            bool(opts.get("search_case_sensitive", False)),
            page_range,
            password,
            job,
        )
    elif tool == "contact_sheet":
        eng, note = _tool_contact_sheet(
            job.input_path,
            output_path,
            str(opts.get("contact_grid") or "3x4"),
            page_range,
            password,
            job,
        )
    elif tool == "to_image":
        eng, note = _tool_to_image(
            job.input_path,
            output_path,
            out_ext,
            page_range,
            _safe_int(opts.get("image_dpi"), 144, 72, 220),
            password,
            job,
        )
    elif tool == "to_images_zip":
        eng, note = _tool_to_images_zip(
            job.input_path,
            output_path,
            str(opts.get("image_format") or "jpg"),
            page_range,
            _safe_int(opts.get("image_dpi"), 144, 72, 220),
            password,
            job,
        )
    elif tool == "extract_images":
        eng, note = _tool_extract_images(job.input_path, output_path, page_range, password, job)
    elif tool == "extract_office_media":
        eng, note = _tool_extract_office_media(job.input_path, output_path, job)
    elif tool == "images_to_pdf":
        eng, note = _tool_images_to_pdf(all_inputs, output_path, job)
    else:
        raise ValueError(f"未實作的 PDF 工具：{tool}")

    return {
        "output_path": output_path,
        "output_filename": output_filename,
        "engine_used": eng,
        "note": note,
    }
