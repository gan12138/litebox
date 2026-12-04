"""Stage 54: Global Cmd+K / Ctrl+K Command Palette search engine & 32-tool catalog parity."""

from __future__ import annotations

import json
import pathlib
import re
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"
JSC = pathlib.Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc")


@pytest.mark.skipif(not JSC.is_file(), reason="macOS JavaScriptCore (jsc) not available")
def test_jsc_search_command_items_ranking_and_multitoken():
    script = """
import { searchCommandItems } from "./static/text-tools.js";

const catalog = [
  { id: "bg-remove", title: "智慧去背透明化", desc: "簽名白底去背 PNG", cat: "本地零算力", kw: "去背 透明 png 簽名" },
  { id: "sign_stamp", title: "PDF：電子簽名 / 蓋章", desc: "手寫透明簽名板", cat: "PDF 瑞士刀", kw: "pdf sign_stamp 簽名 蓋章" },
  { id: "file-vault", title: "AES 檔案加密保險箱", desc: "端對端 AES-256-GCM 加密", cat: "本地零算力", kw: "aes 加密 解密 lbxenc" },
  { id: "encrypt", title: "PDF：AES-256 加密", desc: "為 PDF 加上開啟密碼", cat: "PDF 瑞士刀", kw: "pdf encrypt aes 加密" },
];

const rPdfSign = searchCommandItems(catalog, "pdf 簽名");
const rAes = searchCommandItems(catalog, "AES");
const rEmpty = searchCommandItems(catalog, "   ", 2);
const rMiss = searchCommandItems(catalog, "不存在的工具xyz");

print(JSON.stringify({
  rPdfSign: rPdfSign.map((x) => x.id),
  rAes: rAes.map((x) => x.id),
  rEmpty: rEmpty.map((x) => x.id),
  rMiss,
}));
"""
    proc = subprocess.run([str(JSC), "-m", "-e", script], cwd=str(ROOT), capture_output=True, text=True, check=True)
    data = json.loads(proc.stdout.strip())
    assert data["rPdfSign"] == ["sign_stamp"]
    # Title prefix "AES ..." ranks above "PDF：AES-256..."
    assert data["rAes"][0] == "file-vault"
    assert set(data["rAes"]) == {"file-vault", "encrypt"}
    assert len(data["rEmpty"]) == 2
    assert data["rMiss"] == []


def test_command_palette_covers_all_32_toolbox_tools_and_dom_wired():
    app_js = (STATIC / "app.js").read_text(encoding="utf-8")
    tb_js = (STATIC / "toolbox.js").read_text(encoding="utf-8")
    idx_html = (STATIC / "index.html").read_text(encoding="utf-8")

    tb_ids = set(re.findall(r'data-tb="([^"]+)"', tb_js))
    m = re.search(r"const CMDK_LOCAL_TOOLS = \[(.*?)\];", app_js, re.S)
    assert m, "CMDK_LOCAL_TOOLS catalog missing in app.js"
    cmdk_tb_ids = set(re.findall(r'id:\s*"([^"]+)"', m.group(1)))

    assert cmdk_tb_ids == tb_ids, f"Cmd+K local toolbox mismatch: {cmdk_tb_ids ^ tb_ids}"
    assert 'id="cmdk-btn"' in idx_html
    assert 'id="cmdk-overlay"' in idx_html
    assert 'id="cmdk-input"' in idx_html
