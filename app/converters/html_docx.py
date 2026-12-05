"""純 Python 語意 HTML + LaTeX `<math>` → 原生 Word (.docx) OOXML 重建引擎。

支援：
- 原生可編輯 Word 數學方程式（`<math>` / `<math display="block">` → `<m:oMath>` / `<m:oMathPara>`）
- 精準保留換行與縮排（`margin-left` / `padding-left` / `text-indent` / `<br>` 與 `\n&nbsp;` 自動轉獨立段落縮排）
- 表單外框、真實 `colspan` / `rowspan` 合併儲存格、巢狀格線表格（如 `C|C|I|T|4|0|2|1`）、欄寬百分比與底色陰影
- 表內多層清單、`<ol type="a" start="N">` 編號與防重複編號
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any

from docx import Document as DocxDocument
from docx.enum.table import WD_ALIGN_VERTICAL, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

from app.converters.omml_math import append_omml_to_paragraph

_HEX_COLOR_RE = re.compile(r"#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})\b")
_RGB_COLOR_RE = re.compile(r"rgb\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*\)", re.IGNORECASE)
_CSS_LEN_RE = re.compile(r"(-?\d+(?:\.\d+)?)\s*(pt|px|em|rem|in|cm|mm)\b", re.IGNORECASE)
_CSS_PCT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%")
_EXPLICIT_MARKER_RE = re.compile(
    r"^(?:[•◦▪▫●○\-–—]\s+|\d{1,3}[\.\)]\s+|\([a-zA-Z0-9ivxIVX]{1,4}\)\s+|[a-zA-Z]\)\s+|[A-Z]{2,5}\d+\.\s+)"
)
_INLINE_MATH_TAG_RE = re.compile(r"<math(?:\s+[^>]*)?>.*?</math>", re.DOTALL | re.IGNORECASE)
# 偵測模型未用 <br> 卻在同一個 <p> 內以「換行 + 兩個以上 &nbsp;」硬做縮排換行的情境
_NL_NBSP_RE = re.compile(r"\r?\n[ \t]*(?:\u00a0{2,})")
_LEADING_NBSP_RE = re.compile(r"^(\u00a0+)")

_NAMED_COLORS = {
    "gray": "CCCCCC",
    "grey": "CCCCCC",
    "lightgray": "E5E7EB",
    "lightgrey": "E5E7EB",
    "silver": "CCCCCC",
    "darkgray": "A9A9A9",
    "darkgrey": "A9A9A9",
    "whitesmoke": "F5F5F5",
    "gainsboro": "DCDCDC",
    "white": "FFFFFF",
    "black": "000000",
    "aliceblue": "F0F8FF",
    "lightyellow": "FFFFE0",
    "beige": "F5F5DC",
    "lightblue": "DBEAFE",
    "lightgreen": "DCFCE7",
}
_VOID_TAGS = {"br", "hr", "img", "meta", "link", "input", "col", "colgroup"}
_SKIP_CONTENT_TAGS = {"script", "style", "head", "title"}


@dataclass
class _Node:
    tag: str  # "#root", "#text", or lowercase html tag
    attrs: dict[str, str] = field(default_factory=dict)
    text: str = ""
    children: list[_Node] = field(default_factory=list)


_XML_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff\ufffe\uffff]")
_MAX_DOM_DEPTH = 48
_MAX_TABLE_COLS = 24
_MAX_TABLE_ROWS = 200


def _xml_safe_text(s: str) -> str:
    return _XML_CTRL_RE.sub("", s or "")


class _DOMBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node("#root")
        self._stack: list[_Node] = [self.root]
        self._skip_depth = 0
        self._in_math = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if self._in_math:
            # 防止 LaTeX 內出現 `<` 誤被當成標籤
            self._stack[-1].children.append(_Node("#text", text=f"<{tag}>"))
            return
        if t in _SKIP_CONTENT_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        # 超過深層巢狀上限時直接攤平，防止惡意／畸形 HTML 觸發 RecursionError
        if len(self._stack) >= _MAX_DOM_DEPTH:
            return
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        node = _Node(t, attrs=attr_map)
        self._stack[-1].children.append(node)
        if t == "math":
            self._in_math = True
            self._stack.append(node)
        elif t not in _VOID_TAGS:
            self._stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in _SKIP_CONTENT_TAGS or self._skip_depth > 0 or self._in_math:
            return
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        self._stack[-1].children.append(_Node(t, attrs=attr_map))

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if self._in_math:
            if t == "math":
                self._in_math = False
                for i in range(len(self._stack) - 1, 0, -1):
                    if self._stack[i].tag == "math":
                        del self._stack[i:]
                        break
            return
        if t in _SKIP_CONTENT_TAGS:
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if self._skip_depth > 0 or t in _VOID_TAGS:
            return
        for i in range(len(self._stack) - 1, 0, -1):
            if self._stack[i].tag == t:
                del self._stack[i:]
                break

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0 or not data:
            return
        self._stack[-1].children.append(_Node("#text", text=data))


def _parse_style(style_str: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in (style_str or "").split(";"):
        if ":" not in part:
            continue
        k, _, v = part.partition(":")
        k = k.strip().lower()
        v = v.strip()
        if k:
            out[k] = v
    return out


def _parse_css_pt(raw: str | None) -> float | None:
    if not raw:
        return None
    m = _CSS_LEN_RE.search(raw)
    if not m:
        return None
    try:
        val = float(m.group(1))
    except ValueError:
        return None
    if not math.isfinite(val) or abs(val) > 10_000.0:
        return None
    unit = m.group(2).lower()
    if unit == "pt":
        return val
    if unit == "px":
        return val * 0.75
    if unit in ("em", "rem"):
        return val * 11.0
    if unit == "in":
        return val * 72.0
    if unit == "cm":
        return val * 28.3465
    if unit == "mm":
        return val * 2.83465
    return None


def _parse_css_pct(raw: str | None) -> float | None:
    if not raw:
        return None
    m = _CSS_PCT_RE.search(raw)
    if not m:
        return None
    try:
        val = float(m.group(1))
    except ValueError:
        return None
    if not math.isfinite(val):
        return None
    return max(1.0, min(100.0, val))


def _parse_hex_color(raw: str | None) -> str | None:
    if not raw:
        return None
    s = raw.strip().lower()
    if s in ("transparent", "none", "inherit", "initial"):
        return None
    if s in _NAMED_COLORS:
        return _NAMED_COLORS[s]
    m = _HEX_COLOR_RE.search(s)
    if m:
        hx = m.group(1)
        if len(hx) == 3:
            hx = "".join(c * 2 for c in hx)
        return hx.upper()
    m_rgb = _RGB_COLOR_RE.search(s)
    if m_rgb:
        r, g, b = (min(255, int(m_rgb.group(i))) for i in (1, 2, 3))
        return f"{r:02X}{g:02X}{b:02X}"
    return None


def _extract_alignment(node: _Node, default: WD_ALIGN_PARAGRAPH | None = None) -> WD_ALIGN_PARAGRAPH | None:
    style = _parse_style(node.attrs.get("style", ""))
    align = (style.get("text-align") or node.attrs.get("align") or "").lower().strip()
    if align == "center":
        return WD_ALIGN_PARAGRAPH.CENTER
    if align == "right":
        return WD_ALIGN_PARAGRAPH.RIGHT
    if align == "justify":
        return WD_ALIGN_PARAGRAPH.JUSTIFY
    if align == "left":
        return WD_ALIGN_PARAGRAPH.LEFT
    return default


def _extract_indent_delta(node: _Node) -> float:
    style = _parse_style(node.attrs.get("style", ""))
    total = 0.0
    for key in ("margin-left", "padding-left"):
        val = _parse_css_pt(style.get(key))
        if val and val > 0:
            total += val
    return min(180.0, total)


def _has_box_border(node: _Node) -> bool:
    style = _parse_style(node.attrs.get("style", ""))
    cls = node.attrs.get("class", "").lower()
    if "box" in cls or "callout" in cls or "frame" in cls:
        return True
    border = style.get("border", "")
    if border and "none" not in border.lower() and not border.strip().startswith("0"):
        return True
    return False


def _node_plain_text(node: _Node) -> str:
    if node.tag == "#text":
        return node.text
    return "".join(_node_plain_text(ch) for ch in node.children)


def _set_east_asia_font(run: Any, font_name: str = "Microsoft JhengHei") -> None:
    rPr = run._r.get_or_add_rPr()
    rFonts = rPr.find(qn("w:rFonts"))
    if rFonts is None:
        rFonts = OxmlElement("w:rFonts")
        rPr.append(rFonts)
    rFonts.set(qn("w:eastAsia"), font_name)


def _set_cell_shading(cell: Any, hex_color: str) -> None:
    tcPr = cell._tc.get_or_add_tcPr()
    for existing in tcPr.findall(qn("w:shd")):
        tcPr.remove(existing)
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_color)
    tcPr.append(shd)


def _set_cell_width_pct(cell: Any, pct: float) -> None:
    tcPr = cell._tc.get_or_add_tcPr()
    for existing in tcPr.findall(qn("w:tcW")):
        tcPr.remove(existing)
    tcW = OxmlElement("w:tcW")
    tcW.set(qn("w:w"), str(int(round(pct * 50))))  # OOXML pct: 5000 = 100%
    tcW.set(qn("w:type"), "pct")
    tcPr.append(tcW)


def _set_cell_margins(cell: Any, top: int = 70, bottom: int = 70, left: int = 110, right: int = 110) -> None:
    tcPr = cell._tc.get_or_add_tcPr()
    for existing in tcPr.findall(qn("w:tcMar")):
        tcPr.remove(existing)
    tcMar = OxmlElement("w:tcMar")
    for side, val in (("top", top), ("bottom", bottom), ("left", left), ("right", right)):
        node = OxmlElement(f"w:{side}")
        node.set(qn("w:w"), str(val))
        node.set(qn("w:type"), "dxa")
        tcMar.append(node)
    tcPr.append(tcMar)


def _set_table_borders(table: Any, borderless: bool = False, color: str = "475569", sz: str = "4") -> None:
    tblPr = table._tbl.tblPr
    for existing in tblPr.findall(qn("w:tblBorders")):
        tblPr.remove(existing)
    borders = OxmlElement("w:tblBorders")
    val = "none" if borderless else "single"
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement(f"w:{edge}")
        el.set(qn("w:val"), val)
        if not borderless:
            el.set(qn("w:sz"), sz)
            el.set(qn("w:space"), "0")
            el.set(qn("w:color"), color)
        borders.append(el)
    tblPr.append(borders)


def _set_table_width_pct(table: Any, pct: int = 5000) -> None:
    tblPr = table._tbl.tblPr
    for existing in tblPr.findall(qn("w:tblW")):
        tblPr.remove(existing)
    tblW = OxmlElement("w:tblW")
    tblW.set(qn("w:w"), str(pct))
    tblW.set(qn("w:type"), "pct")
    tblPr.append(tblW)


def _normalize_inline_ws(text: str) -> str:
    # 保留 \u00a0 不被一般空白正規化誤吞（後續由拆段器轉換為真實左縮排）
    return re.sub(r"[ \t\r\n]+", " ", text)


def _split_inline_nodes_by_breaks(nodes: list[_Node]) -> list[tuple[list[_Node], float]]:
    """將行內節點串依 `<br>` 與「換行＋&nbsp;」拆分成獨立視覺行，並把行首連續 `&nbsp;` 轉為精準縮排點數。"""
    segments: list[list[_Node]] = [[]]

    def _walk(node_list: list[_Node]) -> None:
        for nd in node_list:
            if nd.tag == "br":
                segments.append([])
                continue
            if nd.tag == "#text" and _NL_NBSP_RE.search(nd.text):
                # 修復 LLM 在同一個 <p> 內寫 `\n&nbsp;&nbsp;&nbsp;&nbsp;10 ∈ A.` 導致文字擠在同一行的問題
                parts = re.split(r"\r?\n[ \t]*(?=\u00a0{2,})", nd.text)
                for idx, seg_txt in enumerate(parts):
                    if idx > 0:
                        segments.append([])
                    if seg_txt:
                        segments[-1].append(_Node("#text", text=seg_txt))
                continue
            segments[-1].append(nd)

    _walk(nodes)

    result: list[tuple[list[_Node], float]] = []
    for seg in segments:
        extra_indent_pt = 0.0
        # 若該行開頭有連續 2 個以上 \u00a0（&nbsp;），轉成乾淨的 Word 真實左縮排而非醜醜的空白字元
        cleaned_seg = list(seg)
        while cleaned_seg and cleaned_seg[0].tag == "#text":
            raw = cleaned_seg[0].text.lstrip(" \t\r\n")
            m = _LEADING_NBSP_RE.match(raw)
            if m and len(m.group(1)) >= 2:
                extra_indent_pt += min(96.0, len(m.group(1)) * 4.5)
                rest = raw[len(m.group(1)) :]
                if rest:
                    cleaned_seg[0] = _Node("#text", text=rest)
                    break
                cleaned_seg.pop(0)
            else:
                break
        if any((n.tag != "#text" or n.text.strip()) for n in cleaned_seg):
            result.append((cleaned_seg, extra_indent_pt))
    return result


def _append_inline(paragraph: Any, node: _Node, fmt: dict[str, Any]) -> None:
    if node.tag == "#text":
        txt = _xml_safe_text(_normalize_inline_ws(node.text).replace("\u00a0", " "))
        if not txt:
            return
        if not paragraph.runs and len(paragraph._p) <= 1 and txt.startswith(" "):
            txt = txt.lstrip(" ")
        if not txt:
            return
        run = paragraph.add_run(txt)
        if fmt.get("bold"):
            run.bold = True
        if fmt.get("italic"):
            run.italic = True
        if fmt.get("underline"):
            run.underline = True
        if fmt.get("sup"):
            run.font.superscript = True
        if fmt.get("sub"):
            run.font.subscript = True
        if fmt.get("size"):
            run.font.size = Pt(fmt["size"])
        if fmt.get("color"):
            hx = fmt["color"]
            run.font.color.rgb = RGBColor(int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16))
        if fmt.get("code"):
            run.font.name = "Consolas"
        _set_east_asia_font(run)
        return

    if node.tag == "math":
        latex = _node_plain_text(node).strip()
        if latex:
            display = node.attrs.get("display", "").lower() == "block"
            append_omml_to_paragraph(paragraph, latex, display=display)
        return

    if node.tag == "br":
        paragraph.add_run().add_break()
        return

    next_fmt = dict(fmt)
    style = _parse_style(node.attrs.get("style", ""))

    if node.tag in ("strong", "b"):
        next_fmt["bold"] = True
    elif node.tag in ("em", "i"):
        next_fmt["italic"] = True
    elif node.tag == "u":
        next_fmt["underline"] = True
    elif node.tag == "sup":
        next_fmt["sup"] = True
    elif node.tag == "sub":
        next_fmt["sub"] = True
    elif node.tag == "code":
        next_fmt["code"] = True

    if style.get("font-weight", "").lower() in ("bold", "600", "700", "800", "900"):
        next_fmt["bold"] = True
    if style.get("font-style", "").lower() == "italic":
        next_fmt["italic"] = True
    if "underline" in style.get("text-decoration", "").lower():
        next_fmt["underline"] = True
    fsize = _parse_css_pt(style.get("font-size"))
    if fsize and 6.0 <= fsize <= 36.0:
        next_fmt["size"] = fsize
    color_hex = _parse_hex_color(style.get("color"))
    if color_hex and color_hex != "FFFFFF":
        next_fmt["color"] = color_hex

    for child in node.children:
        _append_inline(paragraph, child, next_fmt)


def _emit_paragraph_segments(
    container: Any,
    nodes: list[_Node],
    base_fmt: dict[str, Any],
    reuse_ref: list[bool],
    align: WD_ALIGN_PARAGRAPH | None = None,
    left_indent_pt: float = 0.0,
    first_line_indent_pt: float | None = None,
    space_before_pt: float | None = None,
    space_after_pt: float = 4.0,
) -> None:
    """將一組行內節點輸出為一或多個乾淨 Word 段落（支援 <br> 與行首縮排拆行）。"""
    segments = _split_inline_nodes_by_breaks(nodes)
    if not segments:
        return
    last_idx = len(segments) - 1
    for i, (seg_nodes, extra_indent) in enumerate(segments):
        p = _get_or_add_paragraph(container, reuse_ref)
        if align is not None:
            p.alignment = align
        total_left = max(0.0, left_indent_pt + extra_indent)
        if total_left > 0.5:
            p.paragraph_format.left_indent = Pt(min(200.0, round(total_left, 1)))
        if i == 0 and first_line_indent_pt is not None and abs(first_line_indent_pt) > 0.5:
            clamped_fli = max(-72.0, min(120.0, first_line_indent_pt))
            p.paragraph_format.first_line_indent = Pt(round(clamped_fli, 1))
        if i == 0 and space_before_pt is not None and space_before_pt > 0:
            p.paragraph_format.space_before = Pt(min(36.0, round(space_before_pt, 1)))
        safe_after = max(0.0, min(36.0, space_after_pt))
        p.paragraph_format.space_after = Pt(safe_after if i == last_idx else 1.8)
        for nd in seg_nodes:
            _append_inline(p, nd, base_fmt)


def _collect_table_rows(table_node: _Node) -> list[_Node]:
    rows: list[_Node] = []

    def _walk(n: _Node) -> None:
        for ch in n.children:
            if ch.tag == "tr":
                rows.append(ch)
            elif ch.tag in ("thead", "tbody", "tfoot"):
                _walk(ch)

    _walk(table_node)
    return rows


def _is_borderless_table(table_node: _Node) -> bool:
    style = _parse_style(table_node.attrs.get("style", ""))
    border_attr = table_node.attrs.get("border", "").strip()
    if border_attr == "0":
        return True
    b_style = style.get("border", "").lower()
    if "none" in b_style or b_style.startswith("0"):
        return True
    cls = table_node.attrs.get("class", "").lower()
    if "borderless" in cls or "no-border" in cls:
        return True
    return False


def _render_table(container: Any, table_node: _Node, nested: bool = False) -> None:
    tr_nodes = _collect_table_rows(table_node)
    if not tr_nodes:
        return
    truncated_rows = len(tr_nodes) > _MAX_TABLE_ROWS
    if truncated_rows:
        tr_nodes = tr_nodes[:_MAX_TABLE_ROWS]

    occupied: list[list[bool]] = []
    placements: list[tuple[int, int, int, int, _Node, str | None]] = []
    max_cols = 0

    def _ensure_grid(r: int, c: int) -> None:
        while len(occupied) <= r:
            occupied.append([])
        for row in occupied:
            if len(row) <= c:
                row.extend([False] * (c + 1 - len(row)))

    for r_idx, tr in enumerate(tr_nodes):
        tr_style = _parse_style(tr.attrs.get("style", ""))
        tr_bg = _parse_hex_color(tr_style.get("background-color") or tr_style.get("background") or tr.attrs.get("bgcolor"))
        c_idx = 0
        cell_nodes = [ch for ch in tr.children if ch.tag in ("td", "th")]
        for cell_node in cell_nodes:
            if c_idx >= _MAX_TABLE_COLS:
                break
            _ensure_grid(r_idx, c_idx)
            while c_idx < len(occupied[r_idx]) and occupied[r_idx][c_idx]:
                c_idx += 1
                if c_idx >= _MAX_TABLE_COLS:
                    break
                _ensure_grid(r_idx, c_idx)
            if c_idx >= _MAX_TABLE_COLS:
                break

            try:
                colspan = max(1, min(20, int(cell_node.attrs.get("colspan") or 1)))
            except ValueError:
                colspan = 1
            colspan = min(colspan, _MAX_TABLE_COLS - c_idx)
            try:
                rowspan = max(1, min(30, int(cell_node.attrs.get("rowspan") or 1)))
            except ValueError:
                rowspan = 1
            rowspan = min(rowspan, max(1, _MAX_TABLE_ROWS - r_idx))

            for rr in range(r_idx, r_idx + rowspan):
                _ensure_grid(rr, c_idx + colspan - 1)
                for cc in range(c_idx, c_idx + colspan):
                    occupied[rr][cc] = True

            placements.append((r_idx, c_idx, rowspan, colspan, cell_node, tr_bg))
            max_cols = max(max_cols, c_idx + colspan)
            c_idx += colspan

    total_rows = len(occupied)
    if total_rows == 0 or max_cols == 0:
        return

    tbl = container.add_table(rows=total_rows, cols=max_cols)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER if not nested else WD_TABLE_ALIGNMENT.LEFT
    tbl.autofit = True

    borderless = _is_borderless_table(table_node)
    _set_table_borders(tbl, borderless=borderless, color="334155" if nested else "475569", sz="4")
    if not nested:
        _set_table_width_pct(tbl, 5000)

    # 預先一次性快取每一列的 _Cell 參照（O(rows*cols)），避免 python-docx 的 tbl.cell(r, c)
    # 在大表迴圈中每次重掃全表造成 O((rows*cols)^2) 級別 CPU 阻塞！
    cell_grid = [list(row.cells) for row in tbl.rows]

    for r, c, rs, cs, cell_node, tr_bg in placements:
        cell = cell_grid[r][c]
        if rs > 1 or cs > 1:
            end_cell = cell_grid[min(total_rows - 1, r + rs - 1)][min(max_cols - 1, c + cs - 1)]
            cell.merge(end_cell)

        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER if (nested or cell_node.tag == "th") else WD_ALIGN_VERTICAL.TOP
        _set_cell_margins(cell, top=55 if nested else 75, bottom=55 if nested else 75, left=75 if nested else 115, right=75 if nested else 115)

        c_style = _parse_style(cell_node.attrs.get("style", ""))
        w_pct = _parse_css_pct(c_style.get("width") or cell_node.attrs.get("width"))
        if w_pct is not None:
            _set_cell_width_pct(cell, w_pct)

        bg_hex = _parse_hex_color(
            c_style.get("background-color") or c_style.get("background") or cell_node.attrs.get("bgcolor")
        ) or tr_bg
        if bg_hex and bg_hex != "FFFFFF":
            _set_cell_shading(cell, bg_hex)
        elif cell_node.tag == "th":
            _set_cell_shading(cell, "E2E8F0")

        default_align = WD_ALIGN_PARAGRAPH.CENTER if (cell_node.tag == "th" or nested) else None
        cell_align = _extract_alignment(cell_node, default=default_align)
        base_fmt: dict[str, Any] = {"size": 10.5}
        if cell_node.tag == "th" or c_style.get("font-weight", "").lower() in ("bold", "600", "700", "800"):
            base_fmt["bold"] = True

        _render_container_children(
            cell,
            cell_node.children,
            base_fmt=base_fmt,
            default_align=cell_align,
            reuse_first_paragraph=True,
            in_table_cell=True,
            base_indent_pt=0.0,
        )

    if truncated_rows and not nested:
        note = container.add_paragraph()
        r = note.add_run(f"（表格列數過多，為確保記憶體安全已保留前 {_MAX_TABLE_ROWS} 列。）")
        r.italic = True
        r.font.size = Pt(9.5)
        _set_east_asia_font(r)


def _format_ol_marker(index: int, list_type: str) -> str:
    if list_type == "a":
        ch = chr(ord("a") + ((index - 1) % 26))
        return f"({ch}) "
    if list_type == "A":
        ch = chr(ord("A") + ((index - 1) % 26))
        return f"({ch}) "
    if list_type == "i":
        romans = ["i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x"]
        label = romans[index - 1] if 1 <= index <= len(romans) else str(index)
        return f"({label}) "
    return f"{index}. "


def _render_list(
    container: Any,
    list_node: _Node,
    ordered: bool,
    depth: int,
    base_fmt: dict[str, Any],
    reuse_first_para_ref: list[bool],
    base_indent_pt: float = 0.0,
) -> None:
    list_type = (list_node.attrs.get("type") or "1").strip()
    try:
        start_num = int(list_node.attrs.get("start") or 1)
    except ValueError:
        start_num = 1
    list_indent = base_indent_pt + _extract_indent_delta(list_node) + (18.0 * (depth + 1))

    idx = start_num - 1
    for ch in list_node.children:
        if ch.tag != "li":
            continue
        idx += 1
        bullet = _format_ol_marker(idx, list_type) if ordered else "• "

        inline_parts: list[_Node] = []
        nested_blocks: list[_Node] = []
        for sub in ch.children:
            if sub.tag in ("ul", "ol", "table", "p", "div") or (sub.tag == "math" and sub.attrs.get("display") == "block"):
                nested_blocks.append(sub)
            else:
                inline_parts.append(sub)

        if inline_parts and any((n.tag != "#text" or n.text.strip()) for n in inline_parts):
            first_plain = "".join(_node_plain_text(x) for x in inline_parts).lstrip(" \t\r\n\u00a0")
            has_own_marker = bool(_EXPLICIT_MARKER_RE.match(first_plain))
            segs = _split_inline_nodes_by_breaks(inline_parts)
            for s_idx, (seg_nodes, extra_in) in enumerate(segs):
                p = _get_or_add_paragraph(container, reuse_first_para_ref)
                p.paragraph_format.left_indent = Pt(min(200.0, round(list_indent + extra_in, 1)))
                p.paragraph_format.space_after = Pt(3.0 if s_idx == len(segs) - 1 else 1.8)
                if s_idx == 0 and not has_own_marker:
                    p.paragraph_format.first_line_indent = Pt(-14.0)
                    b_run = p.add_run(bullet)
                    if base_fmt.get("size"):
                        b_run.font.size = Pt(base_fmt["size"])
                    _set_east_asia_font(b_run)
                for part in seg_nodes:
                    _append_inline(p, part, base_fmt)

        for nb_idx, nb in enumerate(nested_blocks):
            if nb.tag == "ul":
                _render_list(container, nb, ordered=False, depth=depth + 1, base_fmt=base_fmt, reuse_first_para_ref=reuse_first_para_ref, base_indent_pt=base_indent_pt)
            elif nb.tag == "ol":
                _render_list(container, nb, ordered=True, depth=depth + 1, base_fmt=base_fmt, reuse_first_para_ref=reuse_first_para_ref, base_indent_pt=base_indent_pt)
            elif nb.tag == "table":
                _render_table(container, nb, nested=True)
            elif nb.tag == "math" and nb.attrs.get("display") == "block":
                p = _get_or_add_paragraph(container, reuse_first_para_ref)
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                p.paragraph_format.space_before = Pt(4)
                p.paragraph_format.space_after = Pt(4)
                append_omml_to_paragraph(p, _node_plain_text(nb), display=True)
            else:
                nb_indent = list_indent + _extract_indent_delta(nb)
                nb_plain = _node_plain_text(nb).lstrip(" \t\r\n\u00a0")
                need_bullet = (not inline_parts) and (nb_idx == 0) and not bool(_EXPLICIT_MARKER_RE.match(nb_plain))
                segs = _split_inline_nodes_by_breaks(nb.children)
                for s_idx, (seg_nodes, extra_in) in enumerate(segs):
                    p = _get_or_add_paragraph(container, reuse_first_para_ref)
                    p.paragraph_format.left_indent = Pt(min(200.0, round(nb_indent + extra_in, 1)))
                    p.paragraph_format.space_after = Pt(3.0 if s_idx == len(segs) - 1 else 1.8)
                    if need_bullet and s_idx == 0:
                        p.paragraph_format.first_line_indent = Pt(-14.0)
                        b_run = p.add_run(bullet)
                        if base_fmt.get("size"):
                            b_run.font.size = Pt(base_fmt["size"])
                        _set_east_asia_font(b_run)
                    for part in seg_nodes:
                        _append_inline(p, part, base_fmt)


def _get_or_add_paragraph(container: Any, reuse_first_para_ref: list[bool]) -> Any:
    if reuse_first_para_ref and reuse_first_para_ref[0] and getattr(container, "paragraphs", None):
        reuse_first_para_ref[0] = False
        p = container.paragraphs[0]
        p.text = ""
        return p
    return container.add_paragraph()


def _render_container_children(
    container: Any,
    children: list[_Node],
    base_fmt: dict[str, Any],
    default_align: WD_ALIGN_PARAGRAPH | None = None,
    reuse_first_paragraph: bool = False,
    in_table_cell: bool = False,
    base_indent_pt: float = 0.0,
) -> None:
    reuse_ref = [reuse_first_paragraph]
    inline_buf: list[_Node] = []

    def _flush_inline() -> None:
        nonlocal inline_buf
        if not inline_buf:
            return
        _emit_paragraph_segments(
            container,
            inline_buf,
            base_fmt=base_fmt,
            reuse_ref=reuse_ref,
            align=default_align,
            left_indent_pt=base_indent_pt,
            space_after_pt=2.5 if in_table_cell else 4.5,
        )
        inline_buf = []

    for node in children:
        t = node.tag
        is_block_math = t == "math" and node.attrs.get("display", "").lower() == "block"
        if (t in ("#text", "span", "strong", "b", "em", "i", "u", "sup", "sub", "code", "small", "mark", "a", "br") or (t == "math" and not is_block_math)):
            inline_buf.append(node)
            continue

        _flush_inline()

        if is_block_math:
            p = _get_or_add_paragraph(container, reuse_ref)
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.space_before = Pt(4)
            p.paragraph_format.space_after = Pt(5)
            append_omml_to_paragraph(p, _node_plain_text(node), display=True)

        elif t in ("html", "body", "main", "article", "section", "header", "footer"):
            _render_container_children(
                container,
                node.children,
                base_fmt=base_fmt,
                default_align=_extract_alignment(node, default=default_align),
                reuse_first_paragraph=reuse_ref[0],
                in_table_cell=in_table_cell,
                base_indent_pt=base_indent_pt + _extract_indent_delta(node),
            )
            reuse_ref[0] = False

        elif t == "div":
            if _has_box_border(node) and not in_table_cell:
                box_tbl = container.add_table(rows=1, cols=1)
                box_tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
                _set_table_borders(box_tbl, borderless=False, color="334155", sz="6")
                _set_table_width_pct(box_tbl, 5000)
                cell = box_tbl.cell(0, 0)
                _set_cell_margins(cell, top=90, bottom=90, left=140, right=140)
                d_style = _parse_style(node.attrs.get("style", ""))
                bg_hex = _parse_hex_color(d_style.get("background-color") or d_style.get("background"))
                if bg_hex and bg_hex != "FFFFFF":
                    _set_cell_shading(cell, bg_hex)
                _render_container_children(
                    cell,
                    node.children,
                    base_fmt=base_fmt,
                    default_align=_extract_alignment(node, default=default_align),
                    reuse_first_paragraph=True,
                    in_table_cell=True,
                    base_indent_pt=0.0,
                )
                container.add_paragraph("")
            else:
                _render_container_children(
                    container,
                    node.children,
                    base_fmt=base_fmt,
                    default_align=_extract_alignment(node, default=default_align),
                    reuse_first_paragraph=reuse_ref[0],
                    in_table_cell=in_table_cell,
                    base_indent_pt=base_indent_pt + _extract_indent_delta(node),
                )
                reuse_ref[0] = False

        elif t in ("h1", "h2", "h3", "h4"):
            size_map = {"h1": 15.0, "h2": 13.0, "h3": 11.5, "h4": 11.0}
            h_style = _parse_style(node.attrs.get("style", ""))
            h_fmt = dict(base_fmt)
            h_fmt["bold"] = True
            h_fsize = _parse_css_pt(h_style.get("font-size"))
            h_fmt["size"] = h_fsize if (h_fsize and 6.0 <= h_fsize <= 36.0) else size_map[t]
            _emit_paragraph_segments(
                container,
                node.children,
                base_fmt=h_fmt,
                reuse_ref=reuse_ref,
                align=_extract_alignment(node, default=default_align),
                left_indent_pt=base_indent_pt + _extract_indent_delta(node),
                space_before_pt=_parse_css_pt(h_style.get("margin-top")) or (4.0 if in_table_cell else 8.0),
                space_after_pt=_parse_css_pt(h_style.get("margin-bottom")) or (3.0 if in_table_cell else 5.0),
            )

        elif t == "p":
            p_style = _parse_style(node.attrs.get("style", ""))
            p_fmt = dict(base_fmt)
            if p_style.get("font-weight", "").lower() in ("bold", "600", "700", "800"):
                p_fmt["bold"] = True
            fsize = _parse_css_pt(p_style.get("font-size"))
            if fsize and 6.0 <= fsize <= 36.0:
                p_fmt["size"] = fsize
            _emit_paragraph_segments(
                container,
                node.children,
                base_fmt=p_fmt,
                reuse_ref=reuse_ref,
                align=_extract_alignment(node, default=default_align),
                left_indent_pt=base_indent_pt + _extract_indent_delta(node),
                first_line_indent_pt=_parse_css_pt(p_style.get("text-indent")),
                space_before_pt=_parse_css_pt(p_style.get("margin-top")),
                space_after_pt=_parse_css_pt(p_style.get("margin-bottom")) or (2.5 if in_table_cell else 4.5),
            )

        elif t == "ul":
            _render_list(container, node, ordered=False, depth=0, base_fmt=base_fmt, reuse_first_para_ref=reuse_ref, base_indent_pt=base_indent_pt)

        elif t == "ol":
            _render_list(container, node, ordered=True, depth=0, base_fmt=base_fmt, reuse_first_para_ref=reuse_ref, base_indent_pt=base_indent_pt)

        elif t == "table":
            _render_table(container, node, nested=in_table_cell)
            if not in_table_cell:
                sp = container.add_paragraph("")
                sp.paragraph_format.space_after = Pt(2)

        elif t == "hr":
            p = _get_or_add_paragraph(container, reuse_ref)
            pPr = p._p.get_or_add_pPr()
            pBdr = OxmlElement("w:pBdr")
            bot = OxmlElement("w:bottom")
            bot.set(qn("w:val"), "single")
            bot.set(qn("w:sz"), "6")
            bot.set(qn("w:space"), "1")
            bot.set(qn("w:color"), "94A3B8")
            pBdr.append(bot)
            pPr.append(pBdr)

        elif t == "blockquote":
            _emit_paragraph_segments(
                container,
                node.children,
                base_fmt=base_fmt,
                reuse_ref=reuse_ref,
                align=_extract_alignment(node, default=default_align),
                left_indent_pt=base_indent_pt + 24.0,
                space_after_pt=4.0,
            )

        else:
            _render_container_children(
                container,
                node.children,
                base_fmt=base_fmt,
                default_align=_extract_alignment(node, default=default_align),
                reuse_first_paragraph=reuse_ref[0],
                in_table_cell=in_table_cell,
                base_indent_pt=base_indent_pt + _extract_indent_delta(node),
            )
            reuse_ref[0] = False

    _flush_inline()


def strip_html_fences(raw_output: str) -> str:
    """移除模型偶爾附帶的 ```html ... ``` 圍欄或前後廢話，抽出純淨 HTML 片段。"""
    text = (raw_output or "").strip()
    m = re.search(r"```(?:html|xml)?\s*\n(.*?)```", text, re.DOTALL | re.IGNORECASE)
    if m:
        text = m.group(1).strip()
    first_tag = re.search(r"<(?:!doctype|html|body|div|table|h[1-6]|p|ul|ol|section|math)\b", text, re.IGNORECASE)
    if first_tag and first_tag.start() > 0:
        prefix = text[: first_tag.start()].strip()
        if len(prefix) < 220:
            text = text[first_tag.start() :].strip()
    return text


def _escape_lt_inside_math(html_str: str) -> str:
    """預先將 `<math>...</math>` 內部裸露的 `<`（如 `0 < x < 1`）轉為 `&lt;`，避免 HTMLParser 誤當標籤吃字。"""

    def _repl(match: re.Match[str]) -> str:
        open_tag, body = match.group(1), match.group(2)
        return f"{open_tag}{body.replace('<', '&lt;')}</math>"

    return re.sub(r"(<math(?:\s+[^>]*)?>)(.*?)</math>", _repl, html_str, flags=re.DOTALL | re.IGNORECASE)


def append_html_to_docx(doc: DocxDocument, html_fragment: str) -> None:
    """將一頁語意 HTML（含原生 `<math>` 方程式與複雜表格）完整重建至 python-docx 文件中。"""
    cleaned = _escape_lt_inside_math(strip_html_fences(html_fragment))
    if not cleaned:
        return
    parser = _DOMBuilder()
    parser.feed(cleaned)
    parser.close()
    _render_container_children(
        doc,
        parser.root.children,
        base_fmt={"size": 11.0},
        default_align=None,
        reuse_first_paragraph=False,
        in_table_cell=False,
        base_indent_pt=0.0,
    )
