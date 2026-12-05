"""Stage 133: 離線百寶箱深層連結 0ms 秒開、PDF Ctrl+Enter 快捷送出、100 工具搜尋對齊與 GIF 編碼 NaN 防呆。"""

from __future__ import annotations

import io
import json
import re
import subprocess
from pathlib import Path

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
GIF_JS = ROOT / "static" / "gif-encoder.js"
APP_JS = ROOT / "static" / "app.js"
TOOLBOX_JS = ROOT / "static" / "toolbox.js"
INDEX_HTML = ROOT / "static" / "index.html"
JSC = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc"


def test_gif_encoder_handles_nan_loop_and_delay_and_decodes_in_pillow():
    """encodeFramesToGifBytes 傳入 NaN / 非數字 loop 與 delayMs 時仍能產出 Pillow 完整可解碼的 2 幀 GIF89a。"""
    if not Path(JSC).exists():
        pytest.skip("JavaScriptCore jsc not available")
    js = f"""
    import {{ encodeFramesToGifBytes }} from "{GIF_JS}";
    const f1 = new Uint8ClampedArray(8 * 8 * 4).fill(255);
    const f2 = new Uint8ClampedArray(8 * 8 * 4);
    for (let i = 0; i < f2.length; i += 4) {{ f2[i] = 29; f2[i+1] = 78; f2[i+2] = 216; f2[i+3] = 255; }}
    const bytes = encodeFramesToGifBytes(
      [{{ rgba: f1, delayMs: NaN }}, {{ rgba: f2, delayMs: "invalid" }}],
      {{ width: 8, height: 8, delayMs: "oops", loop: NaN }}
    );
    print(JSON.stringify({{ bytes: Array.from(bytes) }}));
    """
    proc = subprocess.run([JSC, "-m", "-e", js], cwd=str(ROOT), capture_output=True, text=True, timeout=20)
    assert proc.returncode == 0, f"jsc failed:\n{proc.stderr}"
    raw = bytes(json.loads(proc.stdout.strip().splitlines()[-1])["bytes"])
    assert raw[:6] == b"GIF89a"
    with Image.open(io.BytesIO(raw)) as im:
        assert im.format == "GIF"
        assert im.size == (8, 8)
        assert getattr(im, "n_frames", 1) == 2


def test_100_tool_cmdk_parity_zero_stale_counts_and_shortcut_guards():
    """永久守門：60 項百寶箱 100% 收錄於 Cmd+K、40 項 PDF 瑞士刀對齊、無過時 60+ 文案、且具備離線秒開與彈窗防誤觸。"""
    tb_src = TOOLBOX_JS.read_text(encoding="utf-8")
    app_src = APP_JS.read_text(encoding="utf-8")
    html_src = INDEX_HTML.read_text(encoding="utf-8")

    tb_ids = set(re.findall(r'data-tb="([^"]+)"', tb_src))
    cmdk_block = app_src[app_src.index("const CMDK_LOCAL_TOOLS = [") : app_src.index("const RECENT_TOOLS_KEY")]
    cmdk_ids = set(re.findall(r'id:\s*"([^"]+)"', cmdk_block))
    pdf_ids = set(re.findall(r'data-pdf-tool="([^"]+)"', html_src))

    assert len(tb_ids) == 60
    assert len(pdf_ids) == 40
    assert tb_ids == cmdk_ids

    assert "60+ 工具" not in html_src
    assert html_src.count("100+ 項工具") >= 3

    assert 'initialDeepLink.tab === "toolbox"' in app_src
    assert 'state.mode === "pdf-tools" && state.pdfFiles.length > 0' in app_src
    assert "activeEl?.isContentEditable" in app_src
