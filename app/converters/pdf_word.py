from __future__ import annotations

import io
import json
import os
import re
import signal
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pymupdf
from docx import Document as DocxDocument
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

_CID_RE = re.compile(r"\(cid:\d+\)")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff\ufffe\uffff]")
MAX_PDF_TO_DOCX_PAGES = 250
MAX_PDF_TO_DOCX_LAYOUT_PAGES = 120
MAX_NATIVE_EMBED_IMAGE_BYTES = 8 * 1024 * 1024
_MOJIBAKE_LATIN_SET = set("ÃÂ¤¦§¨¬¯¸ÐÑÒÓÔÕÖØÙÚÛÜÝÞßàáâãäåæçèéêëìíîïðñòóôõöøùúûüýþÿ")
_SENTENCE_END = set("。！？；：.!?;:")
_TEX_EX_FONT_RE = re.compile(r"(?:^|[+\-])(?:cmex|lmex|euex|fmx|txex|pxex)", re.IGNORECASE)
_LIST_START_RE = re.compile(
    r"^(?:[•◦▪▫●○\-–—\*]\s+|\d{1,2}[\.\)]\s+|\([a-zA-Z0-9ivxIVX]{1,4}\)\s+|[a-zA-Z]\)\s+)"
)
_NO_SPACE_BEFORE = set(",.;:?!)]}’”'\"°%℃。，、；：！？）】》")
_NO_SPACE_AFTER = set("([{‘“'\"（【《")
_BIG_OPS = set("∑∏∫∮⋃⋂⊎⋀⋁∐⨀⨁⨂")

# TeX OMX 數學延伸字型（CMEX10 / LMEX10 等）槽位對照表：將原始 ASCII 編碼還原為標準 Unicode 數學大算子
_TEX_EX_MAP: dict[str, str] = {
    "P": "∑",
    "X": "∑",
    "Q": "∏",
    "Y": "∏",
    "R": "∫",
    "Z": "∫",
    "H": "∮",
    "I": "∮",
    "S": "⋃",
    "[": "⋃",
    "T": "⋂",
    "\\": "⋂",
    "U": "⊎",
    "]": "⊎",
    "V": "⋀",
    "^": "⋀",
    "W": "⋁",
    "_": "⋁",
    "`": "∐",
    "a": "∐",
    "J": "⨀",
    "K": "⨀",
    "L": "⨁",
    "M": "⨁",
    "N": "⨂",
    "O": "⨂",
    "p": "√",
    "q": "√",
    "r": "√",
    "s": "√",
    "\x00": "(",
    "\x10": "(",
    "\x12": "(",
    " ": "(",
    "\x01": ")",
    "\x11": ")",
    "\x13": ")",
    "!": ")",
    "\x02": "[",
    "\x14": "[",
    '"': "[",
    "\x03": "]",
    "\x15": "]",
    "#": "]",
    "\x08": "{",
    "\x1a": "{",
    "(": "{",
    "\x09": "}",
    "\x1b": "}",
    ")": "}",
}


def _is_cjk_or_fullwidth(ch: str) -> bool:
    code = ord(ch)
    return (
        0x3000 <= code <= 0x303F  # CJK 標點
        or 0x3400 <= code <= 0x4DBF  # CJK 擴展 A
        or 0x4E00 <= code <= 0x9FFF  # CJK 基本漢字
        or 0xF900 <= code <= 0xFAFF  # CJK 相容漢字
        or 0xFF00 <= code <= 0xFFEF  # 全形標點與英數
    )


def _smart_join(prev_text: str, next_text: str) -> str:
    """智慧接行：中文與全形標點密接不插多餘空白，英文自動處理跨行連字號與詞間空白。"""
    a = prev_text.rstrip()
    b = next_text.lstrip()
    if not a:
        return b
    if not b:
        return a
    if _is_cjk_or_fullwidth(a[-1]) or _is_cjk_or_fullwidth(b[0]):
        return a + b
    if (a.endswith("-") or a.endswith("\xad")) and len(a) >= 2 and a[-2].isalpha() and b[0].islower():
        return a[:-1] + b
    return f"{a} {b}"


def _clean_text(s: str) -> str:
    return _CTRL_RE.sub("", s or "")


def _remap_tex_font_text(text: str, font_name: str) -> str:
    """若 span 來自 LaTeX CMEX / LMEX 延伸數學字型，將 P/X/Q/Y 等槽位精準還原為 ∑/∏/∫ 等標準 Unicode。"""
    if not text or not font_name:
        return text
    if not _TEX_EX_FONT_RE.search(font_name):
        return text
    return "".join(_TEX_EX_MAP.get(ch, ch) for ch in text)


def analyze_page_quality(page: pymupdf.Page) -> tuple[str, str]:
    """逐頁檢測 PDF 文字品質：回傳 ('clean' | 'scan' | 'garbled', reason)。"""
    raw = page.get_text("text") or ""
    non_ws = [c for c in raw if not c.isspace()]
    total = len(non_ws)

    page_area = max(1.0, page.rect.width * page.rect.height)
    max_img_cov = 0.0
    total_img_cov = 0.0
    try:
        for info in page.get_image_info(xrefs=False):
            bbox = info.get("bbox")
            if bbox:
                area = max(0.0, (bbox[2] - bbox[0]) * (bbox[3] - bbox[1]))
                cov = area / page_area
                max_img_cov = max(max_img_cov, cov)
                total_img_cov += cov
    except Exception:
        pass

    # 1. 掃描圖頁 / 外框文字頁偵測
    if total < 15:
        drawings_count = 0
        try:
            drawings_count = len(page.get_drawings())
        except Exception:
            pass
        if max_img_cov >= 0.20 or total_img_cov >= 0.25 or drawings_count >= 60:
            return "scan", "掃描圖片或外框文字頁"
        return "clean", "空白或極短文字頁"

    if total < 60 and max_img_cov >= 0.65:
        return "scan", "掃描圖片主體頁（含少許頁碼浮水印）"

    # 2. 損壞 ToUnicode CMap / 亂碼字元偵測
    cid_hits = len(_CID_RE.findall(raw))
    bad_chars = 0
    mojibake_hits = 0
    cjk_or_ascii_word = 0
    for ch in non_ws:
        code = ord(ch)
        if ch == "\ufffd":
            bad_chars += 1
        elif 0xE000 <= code <= 0xF8FF or 0xF0000 <= code <= 0xFFFFD:
            bad_chars += 1
        elif code < 32 or 0x7F <= code <= 0x9F:
            bad_chars += 1
        elif ch in _MOJIBAKE_LATIN_SET:
            mojibake_hits += 1
        elif _is_cjk_or_fullwidth(ch) or ch.isalnum():
            cjk_or_ascii_word += 1

    bad_ratio = bad_chars / total
    if cid_hits >= 2 or (bad_chars >= 3 and bad_ratio >= 0.04) or bad_ratio >= 0.08:
        return "garbled", "偵測到字型編碼缺損或私用區亂碼"

    if total >= 20 and (mojibake_hits / total) >= 0.28 and (cjk_or_ascii_word / total) < 0.35:
        return "garbled", "偵測到異常亂碼編碼"

    return "clean", "原生清晰文字頁"


def _set_docx_cjk_defaults(doc: DocxDocument) -> None:
    """設定支援繁體中文、英數與數學符號的預設字型與頁邊距。"""
    normal = doc.styles["Normal"]
    normal.font.name = "Cambria"
    normal.font.size = Pt(11)
    rPr = normal.element.get_or_add_rPr()
    rFonts = rPr.find(qn("w:rFonts"))
    if rFonts is None:
        rFonts = OxmlElement("w:rFonts")
        rPr.append(rFonts)
    rFonts.set(qn("w:eastAsia"), "Microsoft JhengHei")
    rFonts.set(qn("w:ascii"), "Cambria")
    rFonts.set(qn("w:hAnsi"), "Cambria")

    for section in doc.sections:
        section.top_margin = Inches(0.75)
        section.bottom_margin = Inches(0.75)
        section.left_margin = Inches(0.85)
        section.right_margin = Inches(0.85)


def _apply_east_asia_font(run: Any, font_name: str = "Microsoft JhengHei") -> None:
    rPr = run._r.get_or_add_rPr()
    rFonts = rPr.find(qn("w:rFonts"))
    if rFonts is None:
        rFonts = OxmlElement("w:rFonts")
        rPr.append(rFonts)
    rFonts.set(qn("w:eastAsia"), font_name)


def _set_table_borders(table: Any) -> None:
    tblPr = table._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement(f"w:{edge}")
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), "4")
        el.set(qn("w:space"), "0")
        el.set(qn("w:color"), "CBD5E1")
        borders.append(el)
    tblPr.append(borders)


def _lower_ocr_priority() -> None:
    try:
        os.nice(12)
    except OSError:
        pass


def _kill_ocr_proc_group(proc: subprocess.Popen[Any]) -> None:
    if proc.poll() is not None:
        return
    try:
        if os.name == "posix" and proc.pid:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                try:
                    proc.wait(timeout=1.0)
                except Exception:
                    pass
                return
            except ProcessLookupError:
                return
            except Exception:
                pass
        proc.kill()
        try:
            proc.wait(timeout=1.0)
        except Exception:
            pass
    except Exception:
        pass


def _run_ocr_subprocess(
    pdf_path: Path,
    page_indices: list[int],
    work_dir: Path,
    dpi: int = 210,
    *,
    job: Any = None,
) -> dict[int, dict[str, Any]]:
    """以低優先權孤立子行程呼叫 PP-OCRv6 辨識指定頁碼，支援即時 killpg 中止，跑完 100% 釋放記憶體。"""
    if not page_indices:
        return {}
    from app.queue_manager import JobCancelledError
    from app.runtime_config import runtime_config

    if job is not None and job.is_cancelled():
        raise JobCancelledError("任務已手動中止。")

    out_json = work_dir / "_ocr_result.json"
    pages_csv = ",".join(str(i) for i in page_indices)
    cmd = [
        sys.executable,
        "-m",
        "app.converters.ocr_worker",
        str(pdf_path),
        pages_csv,
        str(out_json),
        str(dpi),
    ]

    max_job_timeout = int(getattr(runtime_config.get(), "job_timeout_seconds", 600) or 600)
    timeout_sec = max(60, min(max(60, max_job_timeout - 10), 30 + len(page_indices) * 12))

    if job is not None:
        job.progress_pct = max(job.progress_pct or 0, 15)
        job.progress_detail = f"離線 PP-OCRv6 獨立子行程辨識中（共 {len(page_indices)} 頁）…"

    popen_kwargs: dict[str, Any] = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
    }
    if os.name == "posix":
        popen_kwargs["start_new_session"] = True
        popen_kwargs["preexec_fn"] = _lower_ocr_priority

    proc = subprocess.Popen(cmd, **popen_kwargs)
    if job is not None:
        job.register_process(proc)

    deadline = time.monotonic() + timeout_sec
    stdout_txt = ""
    stderr_txt = ""
    try:
        while True:
            if job is not None and job.is_cancelled():
                _kill_ocr_proc_group(proc)
                raise JobCancelledError("任務已手動中止。")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                _kill_ocr_proc_group(proc)
                raise TimeoutError(
                    f"離線 OCR 辨識超過 {timeout_sec} 秒逾時中止，建議縮小頁數或請管理員調高「單筆任務逾時秒數」。"
                )
            try:
                stdout_txt, stderr_txt = proc.communicate(timeout=min(0.4, remaining))
                if job is not None and job.is_cancelled():
                    raise JobCancelledError("任務已手動中止。")
                break
            except subprocess.TimeoutExpired:
                continue
    except Exception:
        _kill_ocr_proc_group(proc)
        out_json.unlink(missing_ok=True)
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

    try:
        if proc.returncode in (-9, 137):
            raise RuntimeError(
                "離線 OCR 子行程因伺服器記憶體不足（OOM）遭作業系統中止，建議先將 PDF 拆分為較少頁數再試，或改用 AI 視覺模型。"
            )
        if proc.returncode != 0 or not out_json.is_file():
            err_lines = (stderr_txt or stdout_txt or "").strip().splitlines()
            tail = err_lines[-1] if err_lines else "OCR 子行程執行失敗"
            tail = re.sub(r"/(?:app|Users|home|tmp|var|private)/[^\s'\":]+", "[path]", tail)[:180]
            raise RuntimeError(f"OCR 辨識失敗：{tail}")

        payload = json.loads(out_json.read_text(encoding="utf-8"))
        return {int(k): v for k, v in payload.get("pages", {}).items()}
    finally:
        out_json.unlink(missing_ok=True)


def _order_items_columns(items: list[dict[str, Any]], page_width: float) -> list[dict[str, Any]]:
    """自動判斷單欄或雙欄版面，避免雙欄論文／報表跨欄錯讀。"""
    if len(items) < 6 or page_width <= 0:
        return sorted(items, key=lambda it: (it["bbox"][1], it["bbox"][0]))

    mid = page_width * 0.5
    margin = page_width * 0.04
    left_only = []
    right_only = []
    full_width = []

    for it in items:
        x0, y0, x1, y1 = it["bbox"]
        w = x1 - x0
        if w > page_width * 0.52 or (x0 < mid - margin and x1 > mid + margin):
            full_width.append(it)
        elif x1 <= mid + margin:
            left_only.append(it)
        elif x0 >= mid - margin:
            right_only.append(it)
        else:
            full_width.append(it)

    if len(left_only) >= 3 and len(right_only) >= 3:
        ly0, ly1 = min(i["bbox"][1] for i in left_only), max(i["bbox"][3] for i in left_only)
        ry0, ry1 = min(i["bbox"][1] for i in right_only), max(i["bbox"][3] for i in right_only)
        overlap = min(ly1, ry1) - max(ly0, ry0)
        span = max(1.0, max(ly1, ry1) - min(ly0, ry0))
        if overlap / span >= 0.35:
            col_top = min(ly0, ry0)
            col_bot = max(ly1, ry1)
            headers = sorted([f for f in full_width if f["bbox"][3] <= col_top + 10], key=lambda i: (i["bbox"][1], i["bbox"][0]))
            footers = sorted([f for f in full_width if f["bbox"][1] >= col_bot - 10], key=lambda i: (i["bbox"][1], i["bbox"][0]))
            mid_full = sorted(
                [f for f in full_width if f not in headers and f not in footers],
                key=lambda i: (i["bbox"][1], i["bbox"][0]),
            )
            left_sorted = sorted(left_only, key=lambda i: (i["bbox"][1], i["bbox"][0]))
            right_sorted = sorted(right_only, key=lambda i: (i["bbox"][1], i["bbox"][0]))
            return headers + left_sorted + right_sorted + mid_full + footers

    return sorted(items, key=lambda it: (it["bbox"][1], it["bbox"][0]))


def _bbox_in_any(bbox: tuple[float, float, float, float], regions: list[tuple[float, float, float, float]]) -> bool:
    cx = (bbox[0] + bbox[2]) * 0.5
    cy = (bbox[1] + bbox[3]) * 0.5
    for rx0, ry0, rx1, ry1 in regions:
        if rx0 - 2 <= cx <= rx1 + 2 and ry0 - 2 <= cy <= ry1 + 2:
            return True
    return False


def _extract_page_spans(
    page: pymupdf.Page,
    table_bboxes: list[tuple[float, float, float, float]],
) -> list[dict[str, Any]]:
    """抽取單頁所有非表格文字 span，進行 LaTeX CMEX 符號還原與跨行假粗體去重。"""
    # 不開 TEXT_DEHYPHENATE 以便精準保留原始 bbox，於段落合併階段親自處理跨行連字號更準確
    text_dict = page.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT)
    raw_spans: list[dict[str, Any]] = []

    for blk in text_dict.get("blocks", []):
        if blk.get("type") != 0:
            continue
        for ln in blk.get("lines", []):
            for sp in ln.get("spans", []):
                font_name = str(sp.get("font") or "")
                raw_txt = _remap_tex_font_text(str(sp.get("text") or ""), font_name)
                txt = _clean_text(raw_txt)
                if not txt or not txt.strip():
                    continue
                bbox = tuple(float(v) for v in (sp.get("bbox") or (0, 0, 0, 0)))
                if _bbox_in_any(bbox, table_bboxes):
                    continue
                origin = sp.get("origin")
                if origin and len(origin) == 2:
                    ox, oy = float(origin[0]), float(origin[1])
                else:
                    ox, oy = bbox[0], bbox[3]

                flags = int(sp.get("flags", 0))
                fl = font_name.lower()
                is_bold = bool(flags & 16) or ("bold" in fl) or ("bx" in fl)
                is_italic = bool(flags & 2) or ("italic" in fl) or ("cmmi" in fl) or ("ti" in fl and "times" not in fl)
                size = float(sp.get("size") or 11.0)
                stripped = txt.strip()
                is_big_op = (
                    len(stripped) == 1
                    and stripped in _BIG_OPS
                    and (_TEX_EX_FONT_RE.search(font_name) is not None or size >= 11.0)
                )

                raw_spans.append(
                    {
                        "text": txt,
                        "bbox": bbox,
                        "origin": (ox, oy),
                        "size": size,
                        "font": font_name,
                        "bold": is_bold,
                        "italic": is_italic,
                        "is_big_op": is_big_op,
                        "script": None,  # None | 'sup' | 'sub'
                        "op_sub": [],
                        "op_sup": [],
                    }
                )

    # 跨行／跨區塊位移疊字假粗體去重
    deduped: list[dict[str, Any]] = []
    for sp in raw_spans:
        key_txt = sp["text"].strip()
        bx0, by0, _, _ = sp["bbox"]
        is_dup = False
        for prev in deduped:
            if (
                prev["text"].strip() == key_txt
                and abs(bx0 - prev["bbox"][0]) <= 2.5
                and abs(by0 - prev["bbox"][1]) <= 2.5
            ):
                prev["bold"] = True
                is_dup = True
                break
        if not is_dup:
            deduped.append(sp)

    return deduped


def _attach_big_operator_limits(spans: list[dict[str, Any]], body_font_size: float) -> list[dict[str, Any]]:
    """將位於 ∑ / ∏ / ∫ 正上方與正下方的小字上下限（如 j=1、n−1）直接綁定回大算子，避免公式被拆散成三行。"""
    big_ops = [s for s in spans if s["is_big_op"]]
    if not big_ops:
        return spans

    consumed: set[int] = set()
    limit_max_size = max(body_font_size * 0.92, 9.2)

    for op in big_ops:
        ox0, oy0, ox1, oy1 = op["bbox"]
        ocx = (ox0 + ox1) * 0.5
        ocy = (oy0 + oy1) * 0.5
        op_w = max(8.0, ox1 - ox0)
        op_h = max(10.0, oy1 - oy0)

        # 尋找緊接在大算子右側的第一個正文主字元（如 a_j 的 a 或 (12j+13) 的 (），作為右邊界圍籬防止誤吞後續變數下標
        right_fence_x = ox1 + 36.0
        for s in spans:
            if s is op or s["is_big_op"]:
                continue
            sx0, sy0, sx1, sy1 = s["bbox"]
            scy = (sy0 + sy1) * 0.5
            if s["size"] > limit_max_size and sx0 >= ox1 - 1.0 and abs(scy - ocy) <= op_h * 0.8:
                if sx0 < right_fence_x:
                    right_fence_x = sx0

        for idx, cand in enumerate(spans):
            if cand is op or idx in consumed or cand["is_big_op"]:
                continue
            if cand["size"] > limit_max_size or len(cand["text"].strip()) > 12:
                continue
            cx0, cy0, cx1, cy1 = cand["bbox"]
            ccx = (cx0 + cx1) * 0.5
            ccy = (cy0 + cy1) * 0.5

            # 不可越過右側正文主字元圍籬（例如不能誤吞 ∑_{j=1}^{n-1} a_j 中 a 的下標 j）
            if cx0 >= right_fence_x - 0.5:
                continue

            horiz_above_below = abs(ccx - ocx) <= max(op_w * 1.25, 20.0)
            horiz_right_corner = (ox1 - 3.0) <= cx0 < (right_fence_x - 0.5)
            if not (horiz_above_below or horiz_right_corner):
                continue

            # 上限（在算子中心之上且垂直距離合理）
            if (oy0 - 18.0) <= cy0 <= (ocy - op_h * 0.12) and cy1 <= oy1 - op_h * 0.30:
                if horiz_above_below or (horiz_right_corner and cy0 <= oy0 + op_h * 0.40):
                    op["op_sup"].append(cand)
                    consumed.add(idx)
                    continue

            # 下限（在算子中心之下且垂直距離合理）
            if (ocy + op_h * 0.10) <= ccy <= (oy1 + 18.0) and cy0 >= oy0 + op_h * 0.30:
                if horiz_above_below or (horiz_right_corner and cy1 >= oy1 - op_h * 0.25):
                    op["op_sub"].append(cand)
                    consumed.add(idx)
                    continue

        op["op_sup"].sort(key=lambda s: s["bbox"][0])
        op["op_sub"].sort(key=lambda s: s["bbox"][0])

    return [s for i, s in enumerate(spans) if i not in consumed]


def _cluster_spans_into_visual_lines(spans: list[dict[str, Any]], body_font_size: float) -> list[dict[str, Any]]:
    """兩階段分群：先由正常字級建立穩固的正文水平行，再把大算子與上下標精準併入對應主行並標記上下標。"""
    if not spans:
        return []

    normal_thresh = max(body_font_size * 0.85, 8.5)
    primary_spans = sorted(
        [s for s in spans if not s["is_big_op"] and s["size"] >= normal_thresh],
        key=lambda s: ((s["bbox"][1] + s["bbox"][3]) * 0.5, s["bbox"][0]),
    )
    secondary_spans = sorted(
        [s for s in spans if s["is_big_op"] or s["size"] < normal_thresh],
        key=lambda s: ((s["bbox"][1] + s["bbox"][3]) * 0.5, s["bbox"][0]),
    )

    rows: list[dict[str, Any]] = []

    def _insert_into_rows(sp: dict[str, Any], allow_script_attach: bool) -> None:
        x0, y0, x1, y1 = sp["bbox"]
        cy = (y0 + y1) * 0.5
        sp_h = max(4.0, y1 - y0)

        best_row = None
        best_dist = 1e9
        for row in rows:
            ry0, ry1 = row["y0"], row["y1"]
            rcy = (ry0 + ry1) * 0.5
            row_h = max(6.0, ry1 - ry0)
            overlap = min(y1, ry1) - max(y0, ry0)
            is_small = sp["size"] <= row["main_size"] * 0.88

            same_normal = overlap >= min(sp_h, row_h) * 0.40
            same_script = allow_script_attach and is_small and (ry0 - row_h * 0.55 <= cy <= ry1 + row_h * 0.55)
            same_big_op = allow_script_attach and sp["is_big_op"] and (
                overlap >= row_h * 0.35 or (ry0 - row_h * 0.6 <= cy <= ry1 + row_h * 0.6)
            )

            if same_normal or same_script or same_big_op:
                dist = abs(cy - rcy)
                if dist < best_dist:
                    best_dist = dist
                    best_row = row

        if best_row is not None:
            best_row["spans"].append(sp)
            if not sp["is_big_op"] and sp["size"] >= best_row["main_size"] * 0.88:
                best_row["y0"] = min(best_row["y0"], y0)
                best_row["y1"] = max(best_row["y1"], y1)
                best_row["main_size"] = max(best_row["main_size"], sp["size"])
        else:
            rows.append(
                {
                    "spans": [sp],
                    "y0": y0,
                    "y1": y1,
                    "main_size": sp["size"],
                }
            )

    for sp in primary_spans:
        _insert_into_rows(sp, allow_script_attach=False)
    for sp in secondary_spans:
        _insert_into_rows(sp, allow_script_attach=True)

    visual_lines: list[dict[str, Any]] = []
    for row in rows:
        row_spans = sorted(row["spans"], key=lambda s: (s["bbox"][0], s["origin"][1]))
        normal_spans = [s for s in row_spans if not s["is_big_op"] and s["size"] >= row["main_size"] * 0.86]
        if not normal_spans:
            normal_spans = row_spans

        # 計算該行主基準線與字級
        main_size = statistics.median([s["size"] for s in normal_spans])
        main_baseline = statistics.median([s["origin"][1] for s in normal_spans])

        # 偵測每個 span 是否為真實上標／下標
        for sp in row_spans:
            if sp["is_big_op"]:
                sp["script"] = None
                continue
            if sp["size"] <= main_size * 0.87:
                dy = sp["origin"][1] - main_baseline
                if dy <= -main_size * 0.16:
                    sp["script"] = "sup"
                elif dy >= main_size * 0.10:
                    sp["script"] = "sub"

        # 展開大算子綁定的上下限為緊隨其後的 sub / sup spans
        expanded: list[dict[str, Any]] = []
        for sp in row_spans:
            expanded.append(sp)
            if sp["op_sub"]:
                sub_text = _join_limit_spans(sp["op_sub"])
                expanded.append(
                    {
                        "text": sub_text,
                        "bbox": sp["op_sub"][-1]["bbox"],
                        "origin": sp["op_sub"][-1]["origin"],
                        "size": max(7.5, main_size * 0.78),
                        "font": sp["op_sub"][0]["font"],
                        "bold": False,
                        "italic": any(x["italic"] for x in sp["op_sub"]),
                        "is_big_op": False,
                        "script": "sub",
                        "op_sub": [],
                        "op_sup": [],
                    }
                )
            if sp["op_sup"]:
                sup_text = _join_limit_spans(sp["op_sup"])
                expanded.append(
                    {
                        "text": sup_text,
                        "bbox": sp["op_sup"][-1]["bbox"],
                        "origin": sp["op_sup"][-1]["origin"],
                        "size": max(7.5, main_size * 0.78),
                        "font": sp["op_sup"][0]["font"],
                        "bold": False,
                        "italic": any(x["italic"] for x in sp["op_sup"]),
                        "is_big_op": False,
                        "script": "sup",
                        "op_sub": [],
                        "op_sup": [],
                    }
                )

        x0 = min(s["bbox"][0] for s in row_spans)
        y0 = min(s["bbox"][1] for s in row_spans)
        x1 = max(s["bbox"][2] for s in row_spans)
        y1 = max(s["bbox"][3] for s in row_spans)
        plain = _assemble_line_plain_text(expanded, main_size)
        if not plain.strip():
            continue

        visual_lines.append(
            {
                "kind": "vline",
                "bbox": (x0, y0, x1, y1),
                "spans": expanded,
                "main_size": main_size,
                "main_baseline": main_baseline,
                "plain": plain,
                "has_big_op": any(s["is_big_op"] for s in row_spans),
            }
        )

    return sorted(visual_lines, key=lambda ln: (ln["bbox"][1], ln["bbox"][0]))


def _join_limit_spans(lim_spans: list[dict[str, Any]]) -> str:
    out = ""
    for sp in lim_spans:
        out += sp["text"].strip()
    return out


def _need_space_between_spans(prev: dict[str, Any], cur: dict[str, Any], main_size: float) -> bool:
    """依實體 X 座標間距決定是否於兩相鄰 span 間補空白（修復 LaTeX 數學符號旁漏空格問題）。"""
    pt = prev["text"]
    ct = cur["text"]
    if not pt or not ct:
        return False
    if pt[-1].isspace() or ct[0].isspace():
        return False
    # 緊貼基準字元或前一個下標的上／下標（如 a_n、2^n、4th、∑_{j=1}^{n-1}）絕不插空格
    if cur["script"] is not None:
        gap = cur["bbox"][0] - prev["bbox"][2]
        if gap < main_size * 0.32 or prev["is_big_op"] or prev["script"] is not None:
            return False
    # 標點規則
    if ct[0] in _NO_SPACE_BEFORE or pt[-1] in _NO_SPACE_AFTER:
        return False

    gap = cur["bbox"][0] - prev["bbox"][2]
    # 中文字間僅在明顯大空隙才補空白
    if _is_cjk_or_fullwidth(pt[-1]) and _is_cjk_or_fullwidth(ct[0]):
        return gap >= main_size * 0.45

    # 大算子後若有下一個運算元，一律補一格空白讓公式清晰（如 ∑_{j=1}^{n-1} a_j）
    if prev["is_big_op"] or (prev["script"] is not None and gap >= max(1.5, main_size * 0.14)):
        return True

    # LaTeX 數學二元運算子（∈, ≤, ≥, =, +, −, ·, ⊆）後實際 X 間距通常約 1.8~4pt
    return gap >= max(1.6, main_size * 0.14)


def _assemble_line_plain_text(spans: list[dict[str, Any]], main_size: float) -> str:
    parts: list[str] = []
    prev: dict[str, Any] | None = None
    for sp in spans:
        if prev is not None and _need_space_between_spans(prev, sp, main_size):
            parts.append(" ")
        parts.append(sp["text"])
        prev = sp
    return "".join(parts).strip()


def _emit_line_runs(paragraph: Any, line: dict[str, Any], join_from_prev: bool, prev_runs_tail: list[Any]) -> None:
    """將視覺行內的 span（含真實 Word 上下標與物理字距空白）寫入段落。"""
    spans = line["spans"]
    main_size = line["main_size"]

    # 軟換行接續前一行：處理跨行連字號（coun- + terexample.）與中英文空白規則
    prefix_space = False
    if join_from_prev and prev_runs_tail:
        last_run = prev_runs_tail[-1]
        last_txt = (last_run.text or "").rstrip()
        first_txt = spans[0]["text"].lstrip() if spans else ""
        if last_txt and first_txt:
            if (last_txt.endswith("-") or last_txt.endswith("\xad")) and len(last_txt) >= 2 and last_txt[-2].isalpha() and first_txt[0].islower():
                last_run.text = last_txt[:-1]
                prefix_space = False
            elif _is_cjk_or_fullwidth(last_txt[-1]) or _is_cjk_or_fullwidth(first_txt[0]):
                prefix_space = False
            else:
                prefix_space = True

    prev: dict[str, Any] | None = None
    for idx, sp in enumerate(spans):
        txt = sp["text"]
        if idx == 0 and join_from_prev:
            txt = txt.lstrip()
            if prefix_space:
                txt = " " + txt
        elif prev is not None and _need_space_between_spans(prev, sp, main_size):
            txt = " " + txt.lstrip()

        if not txt:
            continue
        run = paragraph.add_run(txt)
        run.bold = sp["bold"]
        run.italic = sp["italic"]
        if sp["script"] == "sup":
            run.font.superscript = True
            run.font.size = Pt(max(8.5, min(20.0, round(main_size, 1))))
        elif sp["script"] == "sub":
            run.font.subscript = True
            run.font.size = Pt(max(8.5, min(20.0, round(main_size, 1))))
        else:
            run.font.size = Pt(max(8.5, min(22.0, round(sp["size"], 1))))
        _apply_east_asia_font(run)
        prev_runs_tail.append(run)
        prev = sp


def _is_centered_line(line: dict[str, Any], page_w: float, content_w: float) -> bool:
    x0, _, x1, _ = line["bbox"]
    lw = x1 - x0
    if lw <= 0 or lw > content_w * 0.80:
        return False
    center = (x0 + x1) * 0.5
    return abs(center - page_w * 0.5) <= 20.0


def _append_native_page_to_docx(doc: DocxDocument, page: pymupdf.Page, body_font_size: float) -> None:
    """高精度 PyMuPDF 原生文字／數學公式／表格重建器：保留上下標、CMEX 大算子、字距、真換行與置中對齊。"""
    page_w = page.rect.width
    page_h = page.rect.height
    table_bboxes: list[tuple[float, float, float, float]] = []
    block_elements: list[dict[str, Any]] = []

    # 1. 偵測原生結構化表格
    try:
        finder = page.find_tables()
        for tab in finder.tables:
            grid = tab.extract()
            if not grid:
                continue
            rows = len(grid)
            cols = max((len(r) for r in grid), default=0)
            if rows < 2 and cols < 2:
                continue
            non_empty_cells = sum(1 for r in grid for c in r if (c or "").strip())
            if non_empty_cells < 2:
                continue
            tb = tuple(float(v) for v in tab.bbox)
            table_bboxes.append(tb)
            block_elements.append({"kind": "table", "bbox": tb, "grid": grid})
    except Exception:
        pass

    # 2. 抽取 span → 綁定大算子上下限 → 重組視覺水平行
    raw_spans = _extract_page_spans(page, table_bboxes)
    bound_spans = _attach_big_operator_limits(raw_spans, body_font_size)
    vlines = _cluster_spans_into_visual_lines(bound_spans, body_font_size)

    # 3. 抽取非背景獨立配圖
    page_area = max(1.0, page_w * page_h)
    seen_xrefs: set[int] = set()
    try:
        for img_info in page.get_image_info(xrefs=True):
            xref = img_info.get("xref", 0)
            if not xref or xref in seen_xrefs:
                continue
            ib = tuple(float(v) for v in img_info.get("bbox", (0, 0, 0, 0)))
            iw, ih = ib[2] - ib[0], ib[3] - ib[1]
            if iw < 55 or ih < 35 or (iw * ih) / page_area >= 0.82:
                continue
            if _bbox_in_any(ib, table_bboxes):
                continue
            seen_xrefs.add(xref)
            extracted = page.parent.extract_image(xref)
            raw_img = extracted.get("image") if extracted else None
            if raw_img and len(raw_img) <= MAX_NATIVE_EMBED_IMAGE_BYTES:
                block_elements.append({"kind": "image", "bbox": ib, "bytes": raw_img, "width_pt": iw})
    except Exception:
        pass

    # 估算本頁正文左右邊界（用於準確區分「自然軟換行」與「獨立短行／公式行」）
    wide_lines = [ln for ln in vlines if (ln["bbox"][2] - ln["bbox"][0]) >= page_w * 0.42]
    if wide_lines:
        left_margin = min(ln["bbox"][0] for ln in wide_lines)
        sorted_rights = sorted(ln["bbox"][2] for ln in wide_lines)
        content_right = sorted_rights[int(len(sorted_rights) * 0.85)]
    else:
        left_margin = min((ln["bbox"][0] for ln in vlines), default=72.0)
        content_right = page_w - 72.0
    content_w = max(120.0, content_right - left_margin)

    # 4. 依單／雙欄排序所有元素（視覺行、表格、配圖）
    ordered = _order_items_columns(vlines + block_elements, page_w)

    # 5. 將相鄰視覺行智慧群組為段落並輸出至 Word
    current_para: Any = None
    current_runs_tail: list[Any] = []
    prev_vline: dict[str, Any] | None = None

    for elem in ordered:
        kind = elem["kind"]
        if kind != "vline":
            current_para = None
            current_runs_tail = []
            prev_vline = None

            if kind == "table":
                grid = elem["grid"]
                n_rows = len(grid)
                n_cols = max(len(r) for r in grid)
                tbl = doc.add_table(rows=n_rows, cols=n_cols)
                _set_table_borders(tbl)
                for row, tbl_row in zip(grid, tbl.rows):
                    row_cells = tbl_row.cells
                    for c_idx in range(n_cols):
                        raw_cell = row[c_idx] if c_idx < len(row) else ""
                        lines = [_clean_text(x).strip() for x in (raw_cell or "").splitlines() if x.strip()]
                        joined = ""
                        for seg in lines:
                            joined = _smart_join(joined, seg)
                        cell = row_cells[c_idx]
                        cell.text = ""
                        p = cell.paragraphs[0]
                        run = p.add_run(joined)
                        run.font.size = Pt(10)
                        _apply_east_asia_font(run)
                doc.add_paragraph("")
            elif kind == "image":
                try:
                    p = doc.add_paragraph()
                    width_in = max(1.2, min(6.2, elem["width_pt"] / 72.0))
                    p.add_run().add_picture(io.BytesIO(elem["bytes"]), width=Inches(width_in))
                except Exception:
                    pass
            continue

        # 過濾頁尾純頁碼（位於頁面最下方 9% 且僅為 1~3 位純數字的置中行）
        plain = elem["plain"]
        lx0, ly0, lx1, ly1 = elem["bbox"]
        centered = _is_centered_line(elem, page_w, content_w)
        if centered and ly0 >= page_h * 0.89 and plain.isdigit() and len(plain) <= 4:
            continue

        # 判斷是否需要開啟新段落（精準區分軟換行與算式／條列／縮排硬換行）
        start_new = True
        if prev_vline is not None and current_para is not None:
            px0, py0, px1, py1 = prev_vline["bbox"]
            prev_centered = _is_centered_line(prev_vline, page_w, content_w)
            dy = ly0 - py1
            size_ref = max(prev_vline["main_size"], elem["main_size"])

            prev_reached_right = (content_right - px1) <= max(46.0, size_ref * 4.2)
            prev_hyphen_wrap = prev_vline["plain"].endswith("-") or prev_vline["plain"].endswith("\xad")
            cur_is_list = bool(_LIST_START_RE.match(plain))
            indent_jump = (lx0 - px0) > 10.0
            size_jump = abs(elem["main_size"] - prev_vline["main_size"]) >= 1.6
            big_gap = dy > size_ref * 0.55
            either_equation = prev_vline["has_big_op"] and prev_centered

            if (
                not centered
                and not prev_centered
                and not big_gap
                and not size_jump
                and not cur_is_list
                and not indent_jump
                and not either_equation
                and (prev_reached_right or prev_hyphen_wrap)
            ):
                start_new = False

        if start_new:
            is_heading = (
                len(plain) <= 85
                and not elem["has_big_op"]
                and elem["main_size"] >= body_font_size * 1.24
                and not _LIST_START_RE.match(plain)
            )
            if is_heading:
                lvl = 1 if elem["main_size"] >= body_font_size * 1.42 else 2
                current_para = doc.add_heading("", level=lvl)
                if centered:
                    current_para.alignment = WD_ALIGN_PARAGRAPH.CENTER
            else:
                current_para = doc.add_paragraph()
                current_para.paragraph_format.space_after = Pt(4)
                if centered:
                    current_para.alignment = WD_ALIGN_PARAGRAPH.CENTER
                else:
                    indent_pt = max(0.0, lx0 - left_margin)
                    if indent_pt >= 12.0:
                        current_para.paragraph_format.left_indent = Pt(min(120.0, round(indent_pt, 1)))
            current_runs_tail = []
            _emit_line_runs(current_para, elem, join_from_prev=False, prev_runs_tail=current_runs_tail)
        else:
            _emit_line_runs(current_para, elem, join_from_prev=True, prev_runs_tail=current_runs_tail)

        prev_vline = elem


def _append_ocr_page_to_docx(doc: DocxDocument, ocr_page: dict[str, Any]) -> None:
    """將 PP-OCRv6 辨識結果依雙欄／同行／段落結構重組為乾淨可編輯 Word 內容。"""
    items = ocr_page.get("items") or []
    if not items:
        return

    page_w = float(ocr_page.get("width") or 1200.0)
    ordered = _order_items_columns(items, page_w)

    heights = [max(8.0, it["bbox"][3] - it["bbox"][1]) for it in ordered]
    med_h = statistics.median(heights) if heights else 24.0

    # 步驟 1：將同一視覺水平線的 OCR 文字框合併為行
    merged_lines: list[dict[str, Any]] = []
    for it in ordered:
        x0, y0, x1, y1 = it["bbox"]
        h = max(8.0, y1 - y0)
        if merged_lines:
            prev = merged_lines[-1]
            px0, py0, px1, py1 = prev["bbox"]
            overlap_y = min(y1, py1) - max(y0, py0)
            min_h = min(h, max(8.0, py1 - py0))
            same_row = overlap_y >= min_h * 0.48 and x0 >= px0 - min_h
            if same_row:
                gap = x0 - px1
                if gap > med_h * 2.0:
                    prev["text"] = f"{prev['text']}    {it['text']}"
                else:
                    prev["text"] = _smart_join(prev["text"], it["text"])
                prev["bbox"] = [min(px0, x0), min(py0, y0), max(px1, x1), max(py1, y1)]
                prev["height"] = max(prev["height"], h)
                continue
        merged_lines.append({"text": it["text"], "bbox": [x0, y0, x1, y1], "height": h})

    # 步驟 2：依垂直行距、標題高度與句末標點組合成自然段落
    paragraphs: list[dict[str, Any]] = []
    for ln in merged_lines:
        is_heading = ln["height"] >= med_h * 1.38 and len(ln["text"]) <= 60
        if not paragraphs or is_heading or paragraphs[-1]["heading"]:
            paragraphs.append(
                {
                    "text": ln["text"],
                    "bbox": list(ln["bbox"]),
                    "heading": is_heading,
                    "height": ln["height"],
                }
            )
            continue

        prev = paragraphs[-1]
        dy = ln["bbox"][1] - prev["bbox"][3]
        prev_ended = bool(prev["text"]) and prev["text"][-1] in _SENTENCE_END
        prev_short = (prev["bbox"][2] - prev["bbox"][0]) < page_w * 0.58
        indented = (ln["bbox"][0] - prev["bbox"][0]) > med_h * 1.2
        is_new_para = dy > med_h * 0.85 or (prev_ended and prev_short) or indented or ("    " in ln["text"])

        if is_new_para:
            paragraphs.append(
                {
                    "text": ln["text"],
                    "bbox": list(ln["bbox"]),
                    "heading": False,
                    "height": ln["height"],
                }
            )
        else:
            prev["text"] = _smart_join(prev["text"], ln["text"])
            prev["bbox"][2] = max(prev["bbox"][2], ln["bbox"][2])
            prev["bbox"][3] = max(prev["bbox"][3], ln["bbox"][3])

    for para in paragraphs:
        txt = _clean_text(para["text"]).strip()
        if not txt:
            continue
        if para["heading"]:
            lvl = 1 if para["height"] >= med_h * 1.65 else 2
            p = doc.add_heading("", level=lvl)
            run = p.add_run(txt)
            _apply_east_asia_font(run)
        else:
            p = doc.add_paragraph()
            p.paragraph_format.space_after = Pt(5)
            run = p.add_run(txt)
            run.font.size = Pt(11)
            run.font.color.rgb = RGBColor(0x0F, 0x17, 0x2A)
            _apply_east_asia_font(run)


def _postprocess_docx_layout(docx_path: Path) -> None:
    """修復 pdf2docx 常見的文字裁切問題：解除所有表格列 exact 固定行高鎖定，並清理控制字元。"""
    doc = DocxDocument(str(docx_path))
    modified = False

    for table in doc.tables:
        for row in table.rows:
            trPr = row._tr.find(qn("w:trPr"))
            if trPr is not None:
                trHeight = trPr.find(qn("w:trHeight"))
                if trHeight is not None and trHeight.get(qn("w:hRule")) == "exact":
                    trHeight.set(qn("w:hRule"), "atLeast")
                    modified = True

    for para in doc.paragraphs:
        for run in para.runs:
            cleaned = _clean_text(run.text)
            if cleaned != run.text:
                run.text = cleaned
                modified = True

    if modified:
        doc.save(str(docx_path))


def _estimate_body_font_size(pdf_doc: pymupdf.Document, clean_pages: list[int]) -> float:
    sizes: list[float] = []
    for idx in clean_pages[:8]:
        try:
            d = pdf_doc[idx].get_text("dict")
            for blk in d.get("blocks", []):
                if blk.get("type") != 0:
                    continue
                for ln in blk.get("lines", []):
                    for sp in ln.get("spans", []):
                        txt = (sp.get("text") or "").strip()
                        if len(txt) >= 3:
                            sizes.append(round(float(sp.get("size") or 11.0), 1))
        except Exception:
            continue
    return statistics.median(sizes) if sizes else 11.0


def convert_pdf_to_docx(
    src: Path,
    dst: Path,
    work_dir: Path,
    pdf_mode: str = "auto",
    llm_override: dict[str, Any] | None = None,
    *,
    allow_ocr: bool = True,
    allow_server_llm: bool = True,
    job: Any = None,
) -> tuple[str, str]:
    """混合雙引擎 + 外部 Vision LLM（按需選用）PDF → DOCX 轉換器。"""
    mode = (pdf_mode or "auto").lower().strip()
    if mode == "llm":
        from app.converters.llm_vision import convert_pdf_to_docx_via_llm

        return convert_pdf_to_docx_via_llm(
            src, dst, llm_override=llm_override, allow_server_fallback=allow_server_llm, job=job
        )

    if mode not in ("auto", "layout", "ocr"):
        mode = "auto"

    try:
        pdf_doc = pymupdf.open(str(src))
    except (pymupdf.FileDataError, RuntimeError, ValueError, OSError):
        raise ValueError("無法開啟此 PDF，檔案可能已損毀或格式不完整。")
    if pdf_doc.needs_pass:
        pdf_doc.close()
        raise ValueError("此 PDF 已受密碼保護，請先至「PDF 工具箱 → 解除密碼」移除密碼後再轉換為 Word。")
    try:
        total_pages = len(pdf_doc)
        if total_pages == 0:
            raise ValueError("PDF 檔案沒有任何頁面。")
        if total_pages > MAX_PDF_TO_DOCX_PAGES:
            raise ValueError(
                f"PDF 共 {total_pages} 頁，超過單次轉 Word 安全上限（{MAX_PDF_TO_DOCX_PAGES} 頁），"
                "為保護 1C1G 記憶體請先至「PDF 工具箱 → 每 N 頁拆檔」分批處理。"
            )
        if mode == "layout" and total_pages > MAX_PDF_TO_DOCX_LAYOUT_PAGES:
            raise ValueError(
                f"版面保留模式單次上限為 {MAX_PDF_TO_DOCX_LAYOUT_PAGES} 頁（此檔共 {total_pages} 頁），"
                "請改用「自動（推薦）」模式或先將 PDF 拆檔後再轉換。"
            )

        from app.queue_manager import JobCancelledError

        page_statuses: list[tuple[int, str, str]] = []
        for i in range(total_pages):
            if job is not None and i % 10 == 0 and job.is_cancelled():
                raise JobCancelledError("任務已手動中止。")
            if mode == "ocr":
                page_statuses.append((i, "ocr_forced", "強制 OCR"))
            else:
                st, reason = analyze_page_quality(pdf_doc[i])
                page_statuses.append((i, st, reason))

        ocr_pages = [i for i, st, _ in page_statuses if st in ("scan", "garbled", "ocr_forced")]
        clean_pages = [i for i, st, _ in page_statuses if st == "clean"]
        garbled_count = sum(1 for _, st, _ in page_statuses if st == "garbled")
        scan_count = sum(1 for _, st, _ in page_statuses if st == "scan")

        if mode == "layout" and len(ocr_pages) == 0:
            pdf_doc.close()
            from pdf2docx import Converter

            cv = Converter(str(src))
            try:
                cv.convert(
                    str(dst),
                    line_overlap_threshold=0.98,
                    line_separate_threshold=8.0,
                    delete_end_line_hyphen=True,
                    parse_stream_table=False,
                    parse_lattice_table=True,
                    list_not_table=True,
                )
            finally:
                cv.close()
            _postprocess_docx_layout(dst)
            return (
                "pdf2docx（繁中排版強化版）",
                f"共 {total_pages} 頁 · 已套用防表格裁切與中文斷行最佳化",
            )

        if ocr_pages and not allow_ocr:
            raise PermissionError(
                "此 PDF 含有掃描頁或亂碼字型，需要啟用離線 OCR 辨識；目前身分未開放 OCR，請登入或註冊帳號後再試。"
            )

        max_ocr_pages = 60
        if len(ocr_pages) > max_ocr_pages:
            raise ValueError(
                f"單次離線 OCR 最多處理 {max_ocr_pages} 頁（此檔偵測需辨識 {len(ocr_pages)} 頁），建議先至「PDF 工具箱 → 每 N 頁批次拆檔」分批處理以維持伺服器穩定。"
            )

        ocr_dpi = 220 if mode == "ocr" else 205
        ocr_map = _run_ocr_subprocess(src, ocr_pages, work_dir, dpi=ocr_dpi, job=job) if ocr_pages else {}
        body_size = _estimate_body_font_size(pdf_doc, clean_pages)

        out_doc = DocxDocument()
        _set_docx_cjk_defaults(out_doc)

        from app.queue_manager import JobCancelledError

        for idx, st, _ in page_statuses:
            if job is not None and job.is_cancelled():
                raise JobCancelledError("任務已手動中止。")
            if idx > 0:
                out_doc.add_page_break()
            if idx in ocr_map:
                _append_ocr_page_to_docx(out_doc, ocr_map[idx])
            else:
                _append_native_page_to_docx(out_doc, pdf_doc[idx], body_size)
            if job is not None:
                job.progress_pct = min(96, max(50, int(50 + ((idx + 1) / max(1, total_pages)) * 46)))
                job.progress_detail = f"正在組裝第 {idx + 1} / {total_pages} 頁 Word 結構"

        out_doc.save(str(dst))

        if mode == "ocr":
            return (
                "PP-OCRv6 離線 OCR（孤立低載子行程）",
                f"全份 {total_pages} 頁皆以 220 DPI 高精度 OCR 辨識完成（已自動釋放記憶體）",
            )
        if ocr_pages and clean_pages:
            return (
                "混合雙引擎（PyMuPDF + PP-OCRv6 OCR）",
                f"共 {total_pages} 頁：{len(clean_pages)} 頁原生精準提取、{len(ocr_pages)} 頁自動啟動 OCR 補救（掃描 {scan_count} / 亂碼字型 {garbled_count}）",
            )
        if ocr_pages and not clean_pages:
            extra = "（版面模式偵測為掃描／亂碼頁，已自動改用 OCR 救援）" if mode == "layout" else ""
            return (
                "PP-OCRv6 離線 OCR（自動觸發）",
                f"偵測全份 {total_pages} 頁為掃描或異常字型（掃描 {scan_count} / 亂碼 {garbled_count}），已自動啟動高精度 OCR 辨識{extra}",
            )
        return (
            "PyMuPDF 精準文字與數學排版引擎",
            f"共 {total_pages} 頁 · 已啟用 LaTeX 數學符號還原、上下標保留、字距校正與智慧分段",
        )
    finally:
        try:
            pdf_doc.close()
        except Exception:
            pass
