"""Stage 134: 影片長片剪輯本地 WebM 卸載判定、目標 10MB 選單同步與剪輯重繪回歸測試。"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
LOCAL_ENGINES_JS = ROOT / "static" / "local-engines.js"
APP_JS = ROOT / "static" / "app.js"
TEXT_TOOLS_JS = ROOT / "static" / "text-tools.js"
JSC_BIN = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc")


def _run_jsc_local_engines(snippet: str) -> dict:
    if not JSC_BIN.is_file():
        pytest.skip("macOS JavaScriptCore (jsc) unavailable")
    src = LOCAL_ENGINES_JS.read_text(encoding="utf-8")
    # 剝除 ESM import/export 供 standalone jsc 執行純函式
    cleaned = re.sub(r"^\s*import\s+[\s\S]*?;\s*$", "", src, flags=re.MULTILINE)
    cleaned = re.sub(r"\bexport\s+default\s+", "", cleaned)
    cleaned = re.sub(r"\bexport\s+(?=(?:async\s+)?function\b|const\b|let\b|var\b|class\b)", "", cleaned)
    script = f"""
{cleaned}
const __res = (function() {{
{snippet}
}})();
print(JSON.stringify(__res));
"""
    proc = subprocess.run(
        [str(JSC_BIN), "-e", script],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0, f"JSC 執行失敗:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    return json.loads(lines[-1])


def test_can_offer_local_webm_clip_matrix_and_plan_parity() -> None:
    res = _run_jsc_local_engines(
        """
        const cases = [
          {
            name: "untrimmed_180s_denied",
            item: { category: "video", action: "convert", target: "webm", normExt: "mp4", mediaMeta: { duration: 180 } },
            rec: true,
            expect: false,
          },
          {
            name: "trimmed_40s_from_180s_allowed",
            item: { category: "video", action: "convert", target: "webm", normExt: "mp4", trimStart: "00:10", trimEnd: "00:50", mediaMeta: { duration: 180 } },
            rec: true,
            expect: true,
          },
          {
            name: "tail_trim_50s_from_180s_allowed",
            item: { category: "video", action: "compress", target: "mp4", normExt: "webm", trimStart: "02:10", trimEnd: "", mediaMeta: { duration: 180 } },
            rec: true,
            expect: true,
          },
          {
            name: "speed_2x_90s_to_45s_allowed",
            item: { category: "video", action: "convert", target: "webm", normExt: "mp4", videoSpeed: 2.0, mediaMeta: { duration: 90 } },
            rec: true,
            expect: true,
          },
          {
            name: "slowmo_0_5x_45s_to_90s_denied",
            item: { category: "video", action: "convert", target: "webm", normExt: "mp4", videoSpeed: 0.5, mediaMeta: { duration: 45 } },
            rec: true,
            expect: false,
          },
          {
            name: "slowmo_0_5x_30s_to_60s_allowed",
            item: { category: "video", action: "convert", target: "webm", normExt: "mp4", videoSpeed: 0.5, mediaMeta: { duration: 30 } },
            rec: true,
            expect: true,
          },
          {
            name: "invalid_end_before_start_falls_back_to_full_180s_denied",
            item: { category: "video", action: "convert", target: "webm", normExt: "mp4", trimStart: "00:20", trimEnd: "00:05", mediaMeta: { duration: 180 } },
            rec: true,
            expect: false,
          },
          {
            name: "unprobed_no_trim_allowed",
            item: { category: "video", action: "convert", target: "webm", normExt: "mp4" },
            rec: true,
            expect: true,
          },
          {
            name: "unprobed_explicit_140s_trim_denied",
            item: { category: "video", action: "convert", target: "webm", normExt: "mp4", trimStart: "00:10", trimEnd: "02:30" },
            rec: true,
            expect: false,
          },
          {
            name: "unprobed_explicit_100s_at_2x_allowed",
            item: { category: "video", action: "convert", target: "webm", normExt: "mp4", trimStart: "00:00", trimEnd: "01:40", videoSpeed: 2.0 },
            rec: true,
            expect: true,
          },
          {
            name: "non_webm_target_denied",
            item: { category: "video", action: "convert", target: "mp4", normExt: "webm", mediaMeta: { duration: 20 } },
            rec: true,
            expect: false,
          },
          {
            name: "no_recorder_denied",
            item: { category: "video", action: "convert", target: "webm", normExt: "mp4", mediaMeta: { duration: 20 } },
            rec: false,
            expect: false,
          },
        ];

        const results = cases.map((c) => {
          const got = canOfferLocalWebmClip(c.item, c.rec);
          let planOk = null;
          if (c.rec && c.item.mediaMeta && c.item.mediaMeta.duration > 0 && (c.item.action === "compress" ? c.item.normExt : c.item.target) === "webm") {
            try {
              computeLocalVideoEncodePlan(1280, 720, c.item.mediaMeta.duration, {
                startSec: parseClientTimecodeSec(c.item.trimStart) || 0,
                endSec: parseClientTimecodeSec(c.item.trimEnd) || 0,
                speed: c.item.videoSpeed || 1,
              });
              planOk = true;
            } catch {
              planOk = false;
            }
          }
          return { name: c.name, expect: c.expect, got, planOk };
        });
        return { results };
        """
    )
    for row in res["results"]:
        assert row["got"] is row["expect"], f"{row['name']} mismatch: got={row['got']} expect={row['expect']}"
        if row["planOk"] is not None:
            assert row["got"] is row["planOk"], (
                f"{row['name']} 與 computeLocalVideoEncodePlan 口徑不一致: "
                f"canOffer={row['got']} vs planOk={row['planOk']}"
            )


def test_app_js_wires_local_webm_clip_and_trim_rerender() -> None:
    app_src = APP_JS.read_text(encoding="utf-8")
    assert "canOfferLocalWebmClip" in app_src
    # 必須同時在 canRunInBrowser 與 renderStaging 中呼叫
    assert app_src.count("canOfferLocalWebmClip(") >= 2

    # trimStart / trimEnd 的 change 事件不可提早 return 略過 renderStaging()
    m = re.search(
        r'else if \(field === "trimStart" \|\| field === "trimEnd"\) \{([\s\S]*?)\}',
        app_src,
    )
    assert m is not None, "找不到 trimStart/trimEnd 的 change 處理區塊"
    assert "return" not in m.group(1), "trimStart/trimEnd 變更時不可提早 return，必須重繪待處理列與分流統計"


def test_target_size_mb_presets_match_select_options() -> None:
    text_tools_src = TEXT_TOOLS_JS.read_text(encoding="utf-8")
    app_src = APP_JS.read_text(encoding="utf-8")

    preset_vals = {
        int(m.group(1))
        for m in re.finditer(r"item\.targetSizeMb\s*=\s*(\d+)\s*;", text_tools_src)
    }
    assert 10 in preset_vals and 8 in preset_vals

    sel_m = re.search(
        r'data-field="targetSizeMb"[\s\S]*?</select>',
        app_src,
    )
    assert sel_m is not None, "找不到 targetSizeMb 下拉選單"
    option_vals = {int(v) for v in re.findall(r'<option\s+value="(\d+)"', sel_m.group(0))}
    missing = preset_vals - option_vals
    assert not missing, f"Quick Scenario 使用的 targetSizeMb 缺少對應選單項目: {sorted(missing)}"
