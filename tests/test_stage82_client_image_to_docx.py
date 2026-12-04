"""Stage 82 跨語言回歸測試：純 JS 瀏覽器單圖／多圖 → A4 Word (.DOCX) 內嵌引擎（由 python-docx 實地開啟驗收 inline_shapes、EMU 比例與媒體位元組）。"""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

import docx
import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT / "static"


def _find_jsc() -> str:
    for candidate in (
        "/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc",
        shutil.which("jsc") or "",
    ):
        if candidate and Path(candidate).exists():
            return candidate
    pytest.skip("JavaScriptCore (jsc) 不可用")
    raise RuntimeError("unreachable")


def _run_jsc_module(js_code: str) -> dict:
    jsc = _find_jsc()
    with tempfile.NamedTemporaryFile(
        mode="w",
        suffix=".mjs",
        dir=STATIC_DIR,
        encoding="utf-8",
        delete=True,
    ) as tmp:
        tmp.write(js_code)
        tmp.flush()
        proc = subprocess.run(
            [jsc, "-m", Path(tmp.name).name],
            capture_output=True,
            text=True,
            timeout=20,
            cwd=str(STATIC_DIR),
        )
        assert proc.returncode == 0, f"jsc 執行失敗:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        lines = [ln for ln in proc.stdout.strip().splitlines() if ln.strip()]
        assert lines, f"jsc 無輸出:\nSTDERR:\n{proc.stderr}"
        return json.loads(lines[-1])


def test_js_build_images_docx_opens_cleanly_in_python_docx_with_exact_a4_scaling() -> None:
    buf_jpg = io.BytesIO()
    Image.new("RGB", (64, 36), (29, 78, 216)).save(buf_jpg, format="JPEG", quality=85)
    jpg_bytes = buf_jpg.getvalue()

    buf_png = io.BytesIO()
    Image.new("RGB", (36, 64), (15, 118, 110)).save(buf_png, format="PNG")
    png_bytes = buf_png.getvalue()

    js = f"""
import {{ buildImagesDocxBytes }} from "./local-engines.js";
const jpg = new Uint8Array({json.dumps(list(jpg_bytes))});
const png = new Uint8Array({json.dumps(list(png_bytes))});

const out = buildImagesDocxBytes([
  {{ bytes: jpg, ext: "jpg", width: 1920, height: 1080 }},
  {{ bytes: png, ext: "png", width: 1080, height: 1920 }},
]);

let emptyErr = "";
try {{ buildImagesDocxBytes([]); }} catch (e) {{ emptyErr = String(e.message || e); }}

print(JSON.stringify({{ docxBytes: Array.from(out), emptyErr }}));
"""
    res = _run_jsc_module(js)
    assert "至少需要" in res["emptyErr"]
    raw_docx = bytes(res["docxBytes"])

    # 1. ZIP 完整性與媒體位元組逐位比對
    with zipfile.ZipFile(io.BytesIO(raw_docx), "r") as zf:
        assert zf.testzip() is None
        assert zf.read("word/media/image1.jpg") == jpg_bytes
        assert zf.read("word/media/image2.png") == png_bytes
        doc_xml = zf.read("word/document.xml").decode("utf-8")
        assert 'w:br w:type="page"' in doc_xml

    # 2. 用真實 python-docx 解析並驗證兩張內嵌圖片的 EMU 邊界與長寬比
    d = docx.Document(io.BytesIO(raw_docx))
    assert len(d.inline_shapes) == 2

    s0, s1 = d.inline_shapes[0], d.inline_shapes[1]
    assert s0.width <= 5_724_000 and s0.height <= 8_352_000
    assert s1.width <= 5_724_000 and s1.height <= 8_352_000
    assert abs((s0.width / s0.height) - (1920 / 1080)) < 0.01
    assert abs((s1.width / s1.height) - (1080 / 1920)) < 0.01
