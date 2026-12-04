"""Stage 57: Zero-VPS Social Kit (#33) & .env/JSON/YAML/Query Config Converter (#34)."""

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
def test_jsc_social_kit_crop_and_config_format_conversions():
    script = r"""
import { SOCIAL_KIT_PRESETS, computeCoverCropRect } from "./static/local-engines.js";
import { parseEnvText, convertConfigFormat } from "./static/text-tools.js";

// 1. Cover crop math on 1920x1080 landscape -> 1080x1080 square & 1080x1920 vertical
const sq = computeCoverCropRect(1920, 1080, 1080, 1080);
const vert = computeCoverCropRect(1920, 1080, 1080, 1920);
const wide = computeCoverCropRect(1080, 1920, 1280, 720);

// 2. .env with comments, export prefix, base64 '=', quoted newline -> JSON -> YAML -> .env
const rawEnv = `
# LiteBox config
export PORT=8000
TOKEN=abc==def=123
GREETING="Hello\\n輕匣"
PLAIN=hello world # trailing comment
`;
const parsed = parseEnvText(rawEnv);
const toJson = convertConfigFormat(rawEnv, "env", "json", { sortKeys: true });
const toYaml = convertConfigFormat(toJson.output, "json", "yaml-env", { sortKeys: true });
const backEnv = convertConfigFormat(toYaml.output, "yaml-env", "env", { sortKeys: true });
const toQuery = convertConfigFormat(toJson.output, "json", "query", { sortKeys: true });
const fromQuery = convertConfigFormat(toQuery.output, "query", "json", { sortKeys: true });

print(JSON.stringify({
  presetCount: SOCIAL_KIT_PRESETS.length,
  sq,
  vert,
  wide,
  parsed,
  toJsonCount: toJson.count,
  toYamlOut: toYaml.output,
  backParsed: parseEnvText(backEnv.output),
  fromQueryParsed: JSON.parse(fromQuery.output),
}));
"""
    proc = subprocess.run([str(JSC), "-m", "-e", script], cwd=str(ROOT), capture_output=True, text=True, check=True)
    data = json.loads(proc.stdout.strip())

    assert data["presetCount"] == 6
    # 1920x1080 -> 1:1 square center crop: sx=420, sy=0, sw=1080, sh=1080
    assert data["sq"] == {"sx": 420, "sy": 0, "sw": 1080, "sh": 1080, "dw": 1080, "dh": 1080}
    # 1920x1080 -> 9:16 vertical crop: full height 1080, centered width ~608
    assert data["vert"]["sh"] == 1080 and 606 <= data["vert"]["sw"] <= 609
    # 1080x1920 -> 16:9 wide crop: full width 1080, centered height ~608
    assert data["wide"]["sw"] == 1080 and 606 <= data["wide"]["sh"] <= 609

    assert data["parsed"] == {
        "PORT": "8000",
        "TOKEN": "abc==def=123",
        "GREETING": "Hello\n輕匣",
        "PLAIN": "hello world",
    }
    assert data["toJsonCount"] == 4
    assert "environment:" in data["toYamlOut"]
    assert data["backParsed"] == data["parsed"]
    assert data["fromQueryParsed"] == data["parsed"]


def test_toolbox_reaches_34_zero_vps_tools():
    tb = (STATIC / "toolbox.js").read_text(encoding="utf-8")
    tabs = set(re.findall(r'data-tb="([^"]+)"', tb))
    panes = set(re.findall(r'data-tb-pane="([^"]+)"', tb))
    assert len(tabs) == 34
    assert tabs == panes
    assert "social-kit" in tabs
    assert "config-conv" in tabs
