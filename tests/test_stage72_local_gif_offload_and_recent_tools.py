"""Stage 72 瀏覽器短片轉動態 GIF 零算力分流排程與全站最近使用工具 LRU 優先測試。"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"
JSC = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc"


def _run_jsc_file(filename: str, snippet: str) -> dict:
    src = (STATIC / filename).read_text(encoding="utf-8")
    stripped = re.sub(r"^\s*export\s+", "", src, flags=re.MULTILINE)
    if not Path(JSC).is_file():
        pytest.skip("macOS JavaScriptCore (jsc) unavailable")
    proc = subprocess.run([JSC, "-e", stripped + "\n" + snippet], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"JSC error:\n{proc.stderr}\n{proc.stdout}"
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_video_gif_schedule_and_timecode_parser_in_jsc():
    data = _run_jsc_file(
        "local-engines.js",
        r"""
        const tc = {
          s: parseClientTimecodeSec("12.5"),
          mmss: parseClientTimecodeSec("01:30"),
          hhmmss: parseClientTimecodeSec("1:02:03.5"),
          bad: parseClientTimecodeSec("abc"),
          empty: parseClientTimecodeSec(""),
        };
        const schedFull = computeVideoGifSchedule(6.0, { fps: 10, maxFrames: 90 });
        const schedTrim2x = computeVideoGifSchedule(20.0, { startSec: 2, endSec: 8, speed: 2, fps: 10, maxFrames: 90 });
        const schedCapped = computeVideoGifSchedule(12.0, { fps: 15, maxFrames: 50 });
        print(JSON.stringify({ tc, schedFull, schedTrim2x, schedCapped }));
        """,
    )
    assert data["tc"] == {"s": 12.5, "mmss": 90, "hhmmss": 3723.5, "bad": None, "empty": None}
    assert data["schedFull"]["timestamps"][0] == 0
    assert len(data["schedFull"]["timestamps"]) == 60
    assert data["schedFull"]["delayMs"] == 100

    # 剪輯 2s~8s（6s 輸入）搭配 2x 倍速 -> 輸出 3s、10fps = 30 幀，時間戳均位於 [2, 8)
    s2 = data["schedTrim2x"]
    assert s2["span"] == 6
    assert s2["outSpan"] == 3
    assert len(s2["timestamps"]) == 30
    assert s2["timestamps"][0] >= 2.0 and s2["timestamps"][-1] < 8.0
    assert s2["timestamps"] == sorted(s2["timestamps"])

    # 影格總數必須被 maxFrames=50 安全夾緊
    assert len(data["schedCapped"]["timestamps"]) == 50


def test_recent_tools_lru_and_cmdk_prioritization_in_jsc():
    data = _run_jsc_file(
        "text-tools.js",
        r"""
        let list = [];
        list = recordRecentToolEntry(list, { kind: "toolbox", target: "zh-typeset", title: "繁中盤古排版" }, 3);
        list = recordRecentToolEntry(list, { kind: "pdf", target: "reverse_pages", title: "頁序倒轉" }, 3);
        list = recordRecentToolEntry(list, { kind: "toolbox", target: "barcode-gen", title: "標準條碼" }, 3);
        list = recordRecentToolEntry(list, { kind: "toolbox", target: "zh-typeset", title: "繁中盤古排版" }, 3);
        list = recordRecentToolEntry(list, { kind: "toolbox", target: "file-vault", title: "AES 加密" }, 3);

        const catalog = [
          { kind: "mode", target: "all", title: "全能轉檔", desc: "", cat: "主工作台", kw: "all" },
          { kind: "toolbox", target: "barcode-gen", title: "標準條碼", desc: "", cat: "本地零算力", kw: "條碼" },
          { kind: "toolbox", target: "zh-typeset", title: "繁中盤古排版", desc: "", cat: "本地零算力", kw: "排版" },
          { kind: "toolbox", target: "file-vault", title: "AES 加密", desc: "", cat: "本地零算力", kw: "aes" },
        ];
        const emptyQ = prioritizeRecentCommands(catalog, list, "", 10);
        const searchQ = prioritizeRecentCommands(catalog, list, "條碼", 10);
        print(JSON.stringify({ list, emptyQ, searchQ }));
        """,
    )
    # 最多保留 3 筆，且最近點過的 file-vault 排第 1、重複點擊的 zh-typeset 排第 2、最舊的 reverse_pages 被淘汰
    assert [x["target"] for x in data["list"]] == ["file-vault", "zh-typeset", "barcode-gen"]
    # 空搜尋時最近使用置頂且標記「最近使用」
    assert [x["target"] for x in data["emptyQ"][:3]] == ["file-vault", "zh-typeset", "barcode-gen"]
    assert data["emptyQ"][0]["cat"] == "最近使用"
    # 輸入關鍵字時仍走標準關鍵字搜尋
    assert data["searchQ"][0]["target"] == "barcode-gen"
