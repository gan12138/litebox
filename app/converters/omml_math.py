"""純 Python LaTeX → Microsoft Word 原生數學方程式（OOXML OMML `<m:oMath>`）轉換器。

支援：
- 大算子上下限（\\sum, \\prod, \\int, \\oint, \\bigcup, \\bigcap 等）→ 原生 `<m:nary>`（自動包住被加／被積項、設定 Cambria Math `ctrlPr`，區分獨立公式 undOvr 與行內 subSup）
- 上標、下標、同時上下標（^, _）→ 原生 `<m:sSup>`, `<m:sSub>`, `<m:sSubSup>`
- 分數（\\frac, \\dfrac, \\tfrac）→ 原生 `<m:f>`
- 根號（\\sqrt, \\sqrt[n]）→ 原生 `<m:rad>`
- 自動伸縮括號（\\left(...\\right)）→ 原生 `<m:d>`
- 完整保留 `\\text{...}` 內空白、正體函數名（`\\min`, `\\max`, `\\log`）與運算子／逗號排版間距
"""
from __future__ import annotations

from dataclasses import dataclass
import re

from lxml import etree

_OMML_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff\ufffe\uffff]")
_MAX_MATH_TOKENS = 8000
_MAX_MATH_DEPTH = 32

M_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
M = f"{{{M_NS}}}"
W = f"{{{W_NS}}}"

_NARY_OPS = {
    "sum": "∑",
    "prod": "∏",
    "coprod": "∐",
    "int": "∫",
    "iint": "∬",
    "iiint": "∭",
    "oint": "∮",
    "bigcup": "⋃",
    "bigcap": "⋂",
    "bigvee": "⋁",
    "bigwedge": "⋀",
    "bigoplus": "⨁",
    "bigotimes": "⨂",
}

_TEXT_CMDS = {"text", "textrm", "mathrm", "operatorname", "mbox", "mathbf", "textbf"}

_UPRIGHT_FUNCS = {
    "min", "max", "sup", "inf", "lim", "limsup", "liminf",
    "sin", "cos", "tan", "cot", "sec", "csc", "arcsin", "arccos", "arctan",
    "sinh", "cosh", "tanh", "log", "ln", "exp", "det", "dim", "gcd", "lcm",
    "mod", "bmod", "pmod", "deg", "Pr", "arg", "ker",
}

_SYMBOLS: dict[str, str] = {
    "in": "∈", "notin": "∉", "ni": "∋",
    "subset": "⊂", "subseteq": "⊆", "supset": "⊃", "supseteq": "⊇",
    "nsubseteq": "⊈", "subsetneq": "⊊",
    "cup": "∪", "cap": "∩", "setminus": "∖", "emptyset": "∅", "varnothing": "∅",
    "le": "≤", "leq": "≤", "leqslant": "≤",
    "ge": "≥", "geq": "≥", "geqslant": "≥",
    "ne": "≠", "neq": "≠", "approx": "≈", "equiv": "≡", "sim": "∼", "simeq": "≃", "cong": "≅",
    "propto": "∝", "ll": "≪", "gg": "≫",
    "forall": "∀", "exists": "∃", "nexists": "∄",
    "neg": "¬", "lnot": "¬", "land": "∧", "wedge": "∧", "lor": "∨", "vee": "∨",
    "oplus": "⊕", "otimes": "⊗", "odot": "⊙",
    "to": "→", "rightarrow": "→", "leftarrow": "←", "leftrightarrow": "↔",
    "Rightarrow": "⇒", "Leftarrow": "⇐", "Leftrightarrow": "⇔", "iff": "⇔", "implies": "⇒",
    "mapsto": "↦", "uparrow": "↑", "downarrow": "↓",
    "vdash": "⊢", "models": "⊨", "top": "⊤", "bot": "⊥",
    "pm": "±", "mp": "∓", "times": "×", "div": "÷", "cdot": "·", "ast": "∗", "star": "⋆", "circ": "∘", "bullet": "•",
    "infty": "∞", "partial": "∂", "nabla": "∇", "angle": "∠", "perp": "⊥", "parallel": "∥",
    "therefore": "∴", "because": "∵", "dots": "…", "ldots": "…", "cdots": "⋯", "vdots": "⋮", "ddots": "⋱",
    "prime": "′", "degree": "°", "wp": "℘", "ell": "ℓ", "hbar": "ℏ", "Re": "ℜ", "Im": "ℑ", "aleph": "ℵ",
    "lfloor": "⌊", "rfloor": "⌋", "lceil": "⌈", "rceil": "⌉", "langle": "⟨", "rangle": "⟩",
    "mid": "∣", "nmid": "∤",
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε", "varepsilon": "ε",
    "zeta": "ζ", "eta": "η", "theta": "θ", "vartheta": "ϑ", "iota": "ι", "kappa": "κ",
    "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ", "pi": "π", "varpi": "ϖ",
    "rho": "ρ", "varrho": "ϱ", "sigma": "σ", "varsigma": "ς", "tau": "τ", "upsilon": "υ",
    "phi": "φ", "varphi": "φ", "chi": "χ", "psi": "ψ", "omega": "ω",
    "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ",
    "Pi": "Π", "Sigma": "Σ", "Upsilon": "Υ", "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
    "{": "{", "}": "}", "%": "%", "&": "&", "#": "#", "_": "_", "$": "$",
    ",": "\u2009", ";": "\u2005", ":": "\u2005", " ": " ", "quad": "\u2001", "qquad": "\u2001\u2001", "!": "",
}

_BINARY_SPACED_SYMS = {
    "=", "<", ">", "+", "−", "∈", "∉", "∋", "⊂", "⊆", "⊃", "⊇", "≤", "≥", "≠",
    "≈", "≡", "±", "∓", "×", "÷", "·", "∪", "∩", "∖", "∧", "∨", "⊕", "⊗", "→", "←", "↔", "⇒", "⇐", "⇔", "↦",
}

_TERM_STOP_CHARS = {"+", "-", "=", "<", ">", ",", ";"}
_TERM_STOP_CMDS = {"le", "leq", "leqslant", "ge", "geq", "geqslant", "ne", "neq", "approx", "equiv", "to", "rightarrow", "Rightarrow", "iff", "in", "notin", "subseteq", "subset"}

_BLACKBOARD_MAP = {
    "N": "ℕ", "Z": "ℤ", "Q": "ℚ", "R": "ℝ", "C": "ℂ", "P": "ℙ", "E": "𝔼", "F": "𝔽", "H": "ℍ",
}
_CAL_MAP = {
    "P": "𝒫", "A": "𝒜", "B": "ℬ", "C": "𝒞", "D": "𝒟", "E": "ℰ", "F": "ℱ",
    "G": "𝒢", "H": "ℋ", "L": "ℒ", "M": "ℳ", "N": "𝒩", "O": "𝒪", "R": "ℛ", "S": "𝒮", "U": "𝒰",
}


@dataclass
class _Tok:
    kind: str  # CMD | TEXT_ARG | LBRACE | RBRACE | LBRACK | RBRACK | SUP | SUB | CHAR
    val: str


def _read_braced_literal(latex: str, idx: int) -> tuple[str, int]:
    """原樣讀取 `{...}` 內含空白的文字（用於 \\text{for all natural numbers }）。"""
    n = len(latex)
    while idx < n and latex[idx].isspace():
        idx += 1
    if idx >= n:
        return "", idx
    if latex[idx] != "{":
        return latex[idx], idx + 1
    idx += 1
    depth = 1
    out: list[str] = []
    while idx < n and depth > 0:
        ch = latex[idx]
        if ch == "\\" and idx + 1 < n:
            nxt = latex[idx + 1]
            if nxt in ("{", "}", "%", "&", "#", "_", "$", " "):
                out.append(nxt)
                idx += 2
                continue
        if ch == "{":
            depth += 1
            out.append(ch)
        elif ch == "}":
            depth -= 1
            if depth > 0:
                out.append(ch)
        else:
            out.append(ch)
        idx += 1
    return "".join(out), idx


def _tokenize(latex: str) -> list[_Tok]:
    tokens: list[_Tok] = []
    i = 0
    n = len(latex)
    while i < n:
        ch = latex[i]
        if ch.isspace():
            i += 1
            continue
        if ch == "\\":
            i += 1
            if i >= n:
                break
            if latex[i].isalpha():
                start = i
                while i < n and latex[i].isalpha():
                    i += 1
                cmd = latex[start:i]
                tokens.append(_Tok("CMD", cmd))
                # \text{...} / \mathrm{...} 必須原樣保留其中的空白！
                if cmd in _TEXT_CMDS:
                    lit, i = _read_braced_literal(latex, i)
                    tokens.append(_Tok("TEXT_ARG", lit))
            else:
                tokens.append(_Tok("CMD", latex[i]))
                i += 1
            continue
        if ch == "{":
            tokens.append(_Tok("LBRACE", ch))
        elif ch == "}":
            tokens.append(_Tok("RBRACE", ch))
        elif ch == "[":
            tokens.append(_Tok("LBRACK", ch))
        elif ch == "]":
            tokens.append(_Tok("RBRACK", ch))
        elif ch == "^":
            tokens.append(_Tok("SUP", ch))
        elif ch == "_":
            tokens.append(_Tok("SUB", ch))
        else:
            tokens.append(_Tok("CHAR", ch))
        i += 1
    return tokens


def _make_w_rPr(bold: bool = False) -> etree._Element:
    w_rPr = etree.Element(f"{W}rPr")
    rFonts = etree.SubElement(w_rPr, f"{W}rFonts")
    rFonts.set(f"{W}ascii", "Cambria Math")
    rFonts.set(f"{W}hAnsi", "Cambria Math")
    rFonts.set(f"{W}eastAsia", "Microsoft JhengHei")
    if bold:
        etree.SubElement(w_rPr, f"{W}b")
    return w_rPr


def _make_m_run(text: str, upright: bool = False, bold: bool = False) -> etree._Element:
    r = etree.Element(f"{M}r")
    if upright or bold:
        m_rPr = etree.SubElement(r, f"{M}rPr")
        if upright:
            etree.SubElement(m_rPr, f"{M}nor")
        if bold:
            sty = etree.SubElement(m_rPr, f"{M}sty")
            sty.set(f"{M}val", "b" if upright else "bi")
    r.append(_make_w_rPr(bold=bold))
    t = etree.SubElement(r, f"{M}t")
    safe_text = _OMML_CTRL_RE.sub("", text or "")
    if safe_text != safe_text.strip():
        t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    t.text = safe_text
    return r


def _wrap_nodes(parent: etree._Element, nodes: list[etree._Element]) -> None:
    if not nodes:
        parent.append(_make_m_run(""))
        return
    for nd in nodes:
        parent.append(nd)


class _OMMLParser:
    def __init__(self, tokens: list[_Tok], display: bool = False) -> None:
        self.tokens = tokens[:_MAX_MATH_TOKENS]
        self.pos = 0
        self.display = display
        self._in_script_depth = 0  # 在上下標內部保持精簡（j=1、n−1 不加多餘寬空格）
        self._depth = 0

    def _peek(self) -> _Tok | None:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def _next(self) -> _Tok | None:
        if self.pos >= len(self.tokens):
            return None
        tok = self.tokens[self.pos]
        self.pos += 1
        return tok

    def _format_op_run(self, sym: str) -> etree._Element:
        if self._in_script_depth == 0:
            if sym in _BINARY_SPACED_SYMS:
                return _make_m_run(f" {sym} ", upright=True)
            if sym == ",":
                return _make_m_run(", ", upright=True)
        return _make_m_run(sym, upright=True)

    def parse_seq(self, stop_at: set[str] | None = None) -> list[etree._Element]:
        if self._depth >= _MAX_MATH_DEPTH:
            # 防止惡意或畸形極深巢狀公式觸發 RecursionError：略過超深層並回退安全純文字
            if self.pos < len(self.tokens):
                self._next()
            return []
        self._depth += 1
        try:
            out: list[etree._Element] = []
            stop = stop_at or set()
            while self.pos < len(self.tokens):
                tok = self._peek()
                if tok is None or tok.kind in stop:
                    break
                if tok.kind == "CMD" and tok.val == "right" and "RIGHT" in stop:
                    break
                prev_pos = self.pos
                elem = self._parse_atom_with_scripts()
                if elem is not None:
                    if isinstance(elem, list):
                        out.extend(elem)
                    else:
                        out.append(elem)
                elif self.pos == prev_pos:
                    self._next()
            return out
        finally:
            self._depth -= 1

    def _parse_summand_term(self) -> list[etree._Element]:
        """為 \\sum / \\prod / \\int 抓取緊隨其後的完整乘積項（直到頂層 +, -, =, , 等分隔符），符合 Word 原生 `<m:nary><m:e>` 結構。"""
        if self._depth >= _MAX_MATH_DEPTH:
            return []
        self._depth += 1
        try:
            out: list[etree._Element] = []
            paren_depth = 0
            while self.pos < len(self.tokens):
                tok = self._peek()
                if tok is None:
                    break
                if tok.kind in ("RBRACE", "RBRACK"):
                    break
                if tok.kind == "CMD" and tok.val == "right":
                    break
                if paren_depth == 0 and out:
                    if tok.kind == "CHAR" and tok.val in _TERM_STOP_CHARS:
                        break
                    if tok.kind == "CMD" and tok.val in _TERM_STOP_CMDS:
                        break
                if tok.kind == "CHAR" and tok.val == "(":
                    paren_depth += 1
                elif tok.kind == "CHAR" and tok.val == ")":
                    if paren_depth == 0:
                        break
                    paren_depth -= 1
                prev_pos = self.pos
                elem = self._parse_atom_with_scripts()
                if elem is not None:
                    if isinstance(elem, list):
                        out.extend(elem)
                    else:
                        out.append(elem)
                elif self.pos == prev_pos:
                    self._next()
            return out
        finally:
            self._depth -= 1

    def _parse_group_nodes(self, as_script: bool = False) -> list[etree._Element]:
        if self._depth >= _MAX_MATH_DEPTH:
            if self.pos < len(self.tokens):
                self._next()
            return []
        self._depth += 1
        if as_script:
            self._in_script_depth += 1
        try:
            tok = self._peek()
            if tok is None:
                return []
            if tok.kind == "LBRACE":
                self._next()
                nodes = self.parse_seq(stop_at={"RBRACE"})
                if self._peek() and self._peek().kind == "RBRACE":
                    self._next()
                return nodes
            atom = self._parse_atom_only()
            if atom is None:
                return []
            return atom if isinstance(atom, list) else [atom]
        finally:
            if as_script:
                self._in_script_depth -= 1
            self._depth -= 1

    def _parse_raw_text_group(self) -> str:
        tok = self._peek()
        if tok is None:
            return ""
        if tok.kind == "TEXT_ARG":
            return self._next().val
        if tok.kind != "LBRACE":
            t = self._next()
            return t.val if t else ""
        self._next()
        parts: list[str] = []
        depth = 1
        while self.pos < len(self.tokens) and depth > 0:
            t = self._next()
            if t.kind == "LBRACE":
                depth += 1
            elif t.kind == "RBRACE":
                depth -= 1
            elif t.kind == "CMD":
                parts.append(_SYMBOLS.get(t.val, t.val))
            else:
                parts.append(t.val)
        return "".join(parts)

    def _parse_atom_with_scripts(self) -> etree._Element | list[etree._Element] | None:
        tok = self._peek()
        if tok is None:
            return None

        # 大算子 \sum / \prod / \int：完整符合 Word OOXML `<m:nary>`（含 ctrlPr 與被加項 `<m:e>`）
        if tok.kind == "CMD" and tok.val in _NARY_OPS:
            op_cmd = self._next().val
            op_char = _NARY_OPS[op_cmd]
            sub_nodes: list[etree._Element] = []
            sup_nodes: list[etree._Element] = []
            while self._peek() and self._peek().kind in ("SUB", "SUP"):
                sk = self._next().kind
                if sk == "SUB":
                    sub_nodes = self._parse_group_nodes(as_script=True)
                else:
                    sup_nodes = self._parse_group_nodes(as_script=True)
            while self._peek() and self._peek().kind == "CMD" and self._peek().val in ("limits", "nolimits"):
                self._next()

            summand = self._parse_summand_term()

            nary = etree.Element(f"{M}nary")
            naryPr = etree.SubElement(nary, f"{M}naryPr")
            chr_el = etree.SubElement(naryPr, f"{M}chr")
            chr_el.set(f"{M}val", op_char)
            limLoc = etree.SubElement(naryPr, f"{M}limLoc")
            limLoc.set(f"{M}val", "undOvr" if (self.display and op_char != "∫") else "subSup")
            grow = etree.SubElement(naryPr, f"{M}grow")
            grow.set(f"{M}val", "0")
            if not sub_nodes:
                subHide = etree.SubElement(naryPr, f"{M}subHide")
                subHide.set(f"{M}val", "1")
            if not sup_nodes:
                supHide = etree.SubElement(naryPr, f"{M}supHide")
                supHide.set(f"{M}val", "1")
            ctrlPr = etree.SubElement(naryPr, f"{M}ctrlPr")
            ctrlPr.append(_make_w_rPr())

            sub_el = etree.SubElement(nary, f"{M}sub")
            _wrap_nodes(sub_el, sub_nodes)
            sup_el = etree.SubElement(nary, f"{M}sup")
            _wrap_nodes(sup_el, sup_nodes)
            e_el = etree.SubElement(nary, f"{M}e")
            _wrap_nodes(e_el, summand if summand else [_make_m_run("\u2009", upright=True)])
            return nary

        base = self._parse_atom_only()
        if base is None:
            return None

        sub_nodes_a: list[etree._Element] | None = None
        sup_nodes_a: list[etree._Element] | None = None
        while self._peek() and self._peek().kind in ("SUB", "SUP"):
            sk = self._next().kind
            if sk == "SUB":
                sub_nodes_a = self._parse_group_nodes(as_script=True)
            else:
                sup_nodes_a = self._parse_group_nodes(as_script=True)

        base_list = base if isinstance(base, list) else [base]
        if sub_nodes_a is None and sup_nodes_a is None:
            return base

        if sub_nodes_a is not None and sup_nodes_a is not None:
            el = etree.Element(f"{M}sSubSup")
            e = etree.SubElement(el, f"{M}e")
            _wrap_nodes(e, base_list)
            s_sub = etree.SubElement(el, f"{M}sub")
            _wrap_nodes(s_sub, sub_nodes_a)
            s_sup = etree.SubElement(el, f"{M}sup")
            _wrap_nodes(s_sup, sup_nodes_a)
            return el

        if sup_nodes_a is not None:
            el = etree.Element(f"{M}sSup")
            e = etree.SubElement(el, f"{M}e")
            _wrap_nodes(e, base_list)
            s_sup = etree.SubElement(el, f"{M}sup")
            _wrap_nodes(s_sup, sup_nodes_a)
            return el

        el = etree.Element(f"{M}sSub")
        e = etree.SubElement(el, f"{M}e")
        _wrap_nodes(e, base_list)
        s_sub = etree.SubElement(el, f"{M}sub")
        _wrap_nodes(s_sub, sub_nodes_a or [])
        return el

    def _parse_atom_only(self) -> etree._Element | list[etree._Element] | None:
        tok = self._next()
        if tok is None:
            return None

        if tok.kind == "LBRACE":
            nodes = self.parse_seq(stop_at={"RBRACE"})
            if self._peek() and self._peek().kind == "RBRACE":
                self._next()
            return nodes

        if tok.kind == "RBRACE":
            return None

        if tok.kind in ("CHAR", "LBRACK", "RBRACK"):
            ch = "−" if tok.val == "-" else tok.val
            if ch in _BINARY_SPACED_SYMS or ch == ",":
                return self._format_op_run(ch)
            upright = not ch.isalpha()
            return _make_m_run(ch, upright=upright)

        if tok.kind == "CMD":
            cmd = tok.val
            if cmd in ("frac", "dfrac", "tfrac", "cfrac"):
                num = self._parse_group_nodes()
                den = self._parse_group_nodes()
                f = etree.Element(f"{M}f")
                n_el = etree.SubElement(f, f"{M}num")
                _wrap_nodes(n_el, num)
                d_el = etree.SubElement(f, f"{M}den")
                _wrap_nodes(d_el, den)
                return f

            if cmd == "sqrt":
                deg_nodes: list[etree._Element] | None = None
                if self._peek() and self._peek().kind == "LBRACK":
                    self._next()
                    deg_nodes = self.parse_seq(stop_at={"RBRACK"})
                    if self._peek() and self._peek().kind == "RBRACK":
                        self._next()
                body = self._parse_group_nodes()
                rad = etree.Element(f"{M}rad")
                radPr = etree.SubElement(rad, f"{M}radPr")
                if not deg_nodes:
                    degHide = etree.SubElement(radPr, f"{M}degHide")
                    degHide.set(f"{M}val", "1")
                deg_el = etree.SubElement(rad, f"{M}deg")
                if deg_nodes:
                    _wrap_nodes(deg_el, deg_nodes)
                e_el = etree.SubElement(rad, f"{M}e")
                _wrap_nodes(e_el, body)
                return rad

            if cmd == "left":
                open_tok = self._next()
                open_ch = ""
                if open_tok:
                    if open_tok.kind == "CMD":
                        open_ch = _SYMBOLS.get(open_tok.val, open_tok.val)
                    elif open_tok.val != ".":
                        open_ch = open_tok.val
                inner = self.parse_seq(stop_at={"RIGHT"})
                close_ch = ""
                if self._peek() and self._peek().kind == "CMD" and self._peek().val == "right":
                    self._next()
                    close_tok = self._next()
                    if close_tok:
                        if close_tok.kind == "CMD":
                            close_ch = _SYMBOLS.get(close_tok.val, close_tok.val)
                        elif close_tok.val != ".":
                            close_ch = close_tok.val
                d = etree.Element(f"{M}d")
                dPr = etree.SubElement(d, f"{M}dPr")
                beg = etree.SubElement(dPr, f"{M}begChr")
                beg.set(f"{M}val", _OMML_CTRL_RE.sub("", open_ch))
                end = etree.SubElement(dPr, f"{M}endChr")
                end.set(f"{M}val", _OMML_CTRL_RE.sub("", close_ch))
                e_el = etree.SubElement(d, f"{M}e")
                _wrap_nodes(e_el, inner)
                return d

            if cmd in _TEXT_CMDS:
                raw = self._parse_raw_text_group()
                return _make_m_run(raw, upright=True, bold=(cmd in ("mathbf", "textbf")))

            if cmd in ("boldsymbol", "bm"):
                raw = self._parse_raw_text_group()
                return _make_m_run(raw, upright=False, bold=True)

            if cmd == "mathbb":
                raw = self._parse_raw_text_group()
                mapped = "".join(_BLACKBOARD_MAP.get(c, c) for c in raw)
                return _make_m_run(mapped, upright=True)

            if cmd in ("mathcal", "mathscr"):
                raw = self._parse_raw_text_group()
                mapped = "".join(_CAL_MAP.get(c, c) for c in raw)
                return _make_m_run(mapped, upright=False)

            if cmd in ("overline", "bar", "hat", "tilde", "vec"):
                bar_map = {"overline": "‾", "bar": "̄", "hat": "̂", "tilde": "̃", "vec": "⃗"}
                inner = self._parse_group_nodes()
                acc = etree.Element(f"{M}acc")
                accPr = etree.SubElement(acc, f"{M}accPr")
                ch_el = etree.SubElement(accPr, f"{M}chr")
                ch_el.set(f"{M}val", bar_map[cmd])
                e_el = etree.SubElement(acc, f"{M}e")
                _wrap_nodes(e_el, inner)
                return acc

            if cmd in ("displaystyle", "textstyle", "scriptstyle", "limits", "nolimits", "big", "Big", "bigg", "Bigg"):
                return None

            if cmd in _UPRIGHT_FUNCS:
                return _make_m_run(cmd, upright=True)

            if cmd in _SYMBOLS:
                sym = _SYMBOLS[cmd]
                if not sym:
                    return None
                return self._format_op_run(sym)

            return _make_m_run(cmd, upright=True)

        return None


def build_omml_element(latex: str, display: bool = False) -> etree._Element:
    """將 LaTeX 數學式轉為原生 Word `<m:oMath>` 或 `<m:oMathPara>` XML 節點。"""
    clean = (latex or "").strip()
    if clean.startswith("$$") and clean.endswith("$$") and len(clean) >= 4:
        clean = clean[2:-2].strip()
        display = True
    elif clean.startswith("$") and clean.endswith("$") and len(clean) >= 2:
        clean = clean[1:-1].strip()
    elif clean.startswith("\\[") and clean.endswith("\\]"):
        clean = clean[2:-2].strip()
        display = True
    elif clean.startswith("\\(") and clean.endswith("\\)"):
        clean = clean[2:-2].strip()

    tokens = _tokenize(clean)
    parser = _OMMLParser(tokens, display=display)
    nodes = parser.parse_seq()

    omath = etree.Element(f"{M}oMath")
    _wrap_nodes(omath, nodes)

    if display:
        para = etree.Element(f"{M}oMathPara")
        pr = etree.SubElement(para, f"{M}oMathParaPr")
        jc = etree.SubElement(pr, f"{M}jc")
        jc.set(f"{M}val", "center")
        para.append(omath)
        return para
    return omath


def append_omml_to_paragraph(paragraph: Any, latex: str, display: bool = False) -> None:
    """將原生可編輯 Word 數學方程式直接嵌入 python-docx 段落。"""
    omml = build_omml_element(latex, display=display)
    paragraph._p.append(omml)
