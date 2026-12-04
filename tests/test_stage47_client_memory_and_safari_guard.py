"""Stage 47: Client-side 16MP Safari canvas crash guard, GPU memory release, and JS syntax check."""

from __future__ import annotations

import json
import pathlib
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"
JSC = pathlib.Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc")


@pytest.mark.skipif(not JSC.is_file(), reason="macOS JavaScriptCore (jsc) not available")
def test_jsc_clamp_canvas_dimensions_and_release_canvas():
    script = """
import {
  MAX_SAFE_CANVAS_PIXELS,
  MAX_SAFE_CANVAS_EDGE,
  clampCanvasDimensions,
  releaseCanvas,
} from "./static/local-engines.js";

const r48mp = clampCanvasDimensions(8064, 6048, 0);
const rStitch = clampCanvasDimensions(2000, 40000, 0);
const rNormal = clampCanvasDimensions(1920, 1080, 0);
const rMaxDim = clampCanvasDimensions(8064, 6048, 1280);
const rTiny = clampCanvasDimensions(0, -5, 0);

const mock = { width: 4000, height: 3000 };
releaseCanvas(mock);
releaseCanvas(null);

print(JSON.stringify({
  maxPx: MAX_SAFE_CANVAS_PIXELS,
  maxEdge: MAX_SAFE_CANVAS_EDGE,
  r48mp,
  rStitch,
  rNormal,
  rMaxDim,
  rTiny,
  released: mock,
}));
"""
    proc = subprocess.run([str(JSC), "-m", "-e", script], cwd=str(ROOT), capture_output=True, text=True, check=True)
    data = json.loads(proc.stdout.strip())

    # 48MP iPhone photo capped under 16MP while preserving 4:3 ratio
    r48 = data["r48mp"]
    assert r48["cappedBySafeLimit"] is True
    assert r48["width"] * r48["height"] <= data["maxPx"]
    assert abs((r48["width"] / r48["height"]) - (4 / 3)) < 0.01

    # Giant 2000x40000 vertical stitch capped under both edge & area limits
    rs = data["rStitch"]
    assert rs["cappedBySafeLimit"] is True
    assert max(rs["width"], rs["height"]) <= data["maxEdge"]
    assert rs["width"] * rs["height"] <= data["maxPx"]

    # Normal 1080p image untouched
    assert data["rNormal"]["width"] == 1920
    assert data["rNormal"]["height"] == 1080
    assert data["rNormal"]["cappedBySafeLimit"] is False

    # Explicit user maxDim applies first without hitting safe cap
    assert data["rMaxDim"]["width"] == 1280
    assert data["rMaxDim"]["height"] == 960
    assert data["rMaxDim"]["cappedBySafeLimit"] is False

    # Degenerate zero/negative dimensions clamped safely to 1x1
    assert data["rTiny"]["width"] == 1 and data["rTiny"]["height"] == 1

    # releaseCanvas zeroes backing dimensions
    assert data["released"] == {"width": 0, "height": 0}


@pytest.mark.skipif(not JSC.is_file(), reason="macOS JavaScriptCore (jsc) not available")
def test_all_static_js_files_parse_cleanly_in_jsc():
    js_check = """
const mods = [
  "static/app.js",
  "static/admin.js",
  "static/toolbox.js",
  "static/local-engines.js",
  "static/text-tools.js",
  "static/gif-encoder.js",
  "static/zip-reader.js",
  "static/qr.js",
];
for (const f of mods) checkModuleSyntax(read(f));
for (const f of ["static/theme.js", "static/sw.js"]) checkSyntax(f);
print("OK");
"""
    proc = subprocess.run([str(JSC), "-e", js_check], cwd=str(ROOT), capture_output=True, text=True)
    assert proc.returncode == 0, f"JS syntax error:\n{proc.stdout}\n{proc.stderr}"
    assert "OK" in proc.stdout


def test_canvas_release_and_safari_guard_wired_in_frontend():
    le = (STATIC / "local-engines.js").read_text(encoding="utf-8")
    tb = (STATIC / "toolbox.js").read_text(encoding="utf-8")
    assert le.count("releaseCanvas(") >= 6
    assert le.count("clampCanvasDimensions(") >= 3
    assert tb.count("releaseCanvas(") >= 3
    assert "clampCanvasDimensions(" in tb
