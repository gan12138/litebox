"""Stage 75 回歸測試：客戶端 ZIP 串流解壓防炸彈／CRC-32／BiDi 淨化 + QR Code Version 1–14 完整 ISO/IEC 18004 雙向解碼驗算。"""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import tempfile
import zipfile
import zlib
from pathlib import Path

import pytest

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


# ---------------------------------------------------------------------------
# 獨立的純 Python ISO/IEC 18004 QR Code (ECC M, V1–V14) 解碼與 RS 症候群驗證器
# ---------------------------------------------------------------------------
_ALIGN_COORDS = {
    1: [],
    2: [6, 18],
    3: [6, 22],
    4: [6, 26],
    5: [6, 30],
    6: [6, 34],
    7: [6, 22, 38],
    8: [6, 24, 42],
    9: [6, 26, 46],
    10: [6, 28, 50],
    11: [6, 30, 54],
    12: [6, 32, 58],
    13: [6, 34, 62],
    14: [6, 26, 46, 66],
}

_VERSION_SPEC_M = {
    1: (10, [(1, 16)]),
    2: (16, [(1, 28)]),
    3: (26, [(1, 44)]),
    4: (18, [(2, 32)]),
    5: (24, [(2, 43)]),
    6: (16, [(4, 27)]),
    7: (18, [(4, 31)]),
    8: (22, [(2, 38), (2, 39)]),
    9: (22, [(3, 36), (2, 37)]),
    10: (26, [(4, 43), (1, 44)]),
    11: (30, [(1, 50), (4, 51)]),
    12: (22, [(6, 36), (2, 37)]),
    13: (22, [(8, 37), (1, 38)]),
    14: (24, [(4, 40), (5, 41)]),
}

_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_syndromes(codeword_block: list[int], ec_len: int) -> list[int]:
    """對碼字多項式在 alpha^0 .. alpha^(ec_len-1) 求值，合法 RS 碼必全為 0。"""
    syns = []
    for i in range(ec_len):
        alpha_i = _GF_EXP[i]
        val = 0
        for byte in codeword_block:
            val = _gf_mul(val, alpha_i) ^ byte
        syns.append(val)
    return syns


def _mask_cond(mask: int, r: int, c: int) -> bool:
    if mask == 0:
        return (r + c) % 2 == 0
    if mask == 1:
        return r % 2 == 0
    if mask == 2:
        return c % 3 == 0
    if mask == 3:
        return (r + c) % 3 == 0
    if mask == 4:
        return ((r // 2) + (c // 3)) % 2 == 0
    if mask == 5:
        return ((r * c) % 2) + ((r * c) % 3) == 0
    if mask == 6:
        return (((r * c) % 2) + ((r * c) % 3)) % 2 == 0
    return (((r + c) % 2) + ((r * c) % 3)) % 2 == 0


def _decode_and_verify_qr_matrix(modules: list[list[int]], version: int) -> bytes:
    """從 QR 二維矩陣完整反解格式位元、版本位元、資料碼字，驗證全部 RS 區塊症候群為 0 並還原 Byte-mode 原始位元組。"""
    size = len(modules)
    assert size == 17 + 4 * version

    # 1. 讀回左上格式資訊（15 bit）並與 0x5412 XOR 還原 ECC 等級與遮罩
    fmt_bits = 0
    coords_fmt = [
        (8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
        (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8),
    ]
    for r, c in coords_fmt:
        fmt_bits = (fmt_bits << 1) | modules[r][c]
    unmasked_fmt = fmt_bits ^ 0x5412
    data5 = unmasked_fmt >> 10
    ecc_bits = data5 >> 3
    mask = data5 & 7
    assert ecc_bits == 0b00, f"預期 ECC Level M (00)，實得 {ecc_bits:02b}"

    # 2. 若 version >= 7，驗證 18-bit 版本資訊完全相符
    if version >= 7:
        vbits_a = 0
        vbits_b = 0
        for i in range(18):
            a = i // 3
            b = size - 11 + (i % 3)
            vbits_a |= (modules[a][b] << i)
            vbits_b |= (modules[b][a] << i)
        assert vbits_a == vbits_b
        assert (vbits_a >> 12) == version

    # 3. 標記功能區以讀取資料位元
    func = [[False] * size for _ in range(size)]
    for tr, tc in [(0, 0), (0, size - 7), (size - 7, 0)]:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                if 0 <= tr + dr < size and 0 <= tc + dc < size:
                    func[tr + dr][tc + dc] = True
    for i in range(8, size - 8):
        func[6][i] = True
        func[i][6] = True
    for r in _ALIGN_COORDS[version]:
        for c in _ALIGN_COORDS[version]:
            if (r, c) in [(6, 6), (6, size - 7), (size - 7, 6)]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    func[r + dr][c + dc] = True
    func[size - 8][8] = True
    for i in range(9):
        if i != 6:
            func[8][i] = True
            func[i][8] = True
    for i in range(8):
        func[8][size - 1 - i] = True
        func[size - 1 - i][8] = True
    if version >= 7:
        for i in range(18):
            a = i // 3
            b = size - 11 + (i % 3)
            func[a][b] = True
            func[b][a] = True

    # 4. 依 ISO 18004 之字形反解位元並去遮罩
    bits = []
    upward = True
    right = size - 1
    while right >= 1:
        if right == 6:
            right = 5
        for step in range(size):
            r = size - 1 - step if upward else step
            for dx in range(2):
                c = right - dx
                if func[r][c]:
                    continue
                b = modules[r][c] ^ (1 if _mask_cond(mask, r, c) else 0)
                bits.append(b)
        upward = not upward
        right -= 2

    ec_len, groups = _VERSION_SPEC_M[version]
    block_data_lens = [d for cnt, d in groups for _ in range(cnt)]
    num_blocks = len(block_data_lens)
    total_data_cw = sum(block_data_lens)
    total_cw = total_data_cw + num_blocks * ec_len

    codewords = []
    for i in range(total_cw):
        val = 0
        for j in range(8):
            val = (val << 1) | bits[i * 8 + j]
        codewords.append(val)

    # 5. 反交錯還原每個資料區塊與對應 RS 容錯碼，逐塊檢查症候群全為 0
    data_blocks: list[list[int]] = [[] for _ in range(num_blocks)]
    idx = 0
    max_d = max(block_data_lens)
    for col in range(max_d):
        for b_idx in range(num_blocks):
            if col < block_data_lens[b_idx]:
                data_blocks[b_idx].append(codewords[idx])
                idx += 1
    ec_blocks: list[list[int]] = [[] for _ in range(num_blocks)]
    for _ in range(ec_len):
        for b_idx in range(num_blocks):
            ec_blocks[b_idx].append(codewords[idx])
            idx += 1
    assert idx == total_cw

    for b_idx in range(num_blocks):
        syns = _rs_syndromes(data_blocks[b_idx] + ec_blocks[b_idx], ec_len)
        assert all(s == 0 for s in syns), f"V{version} 區塊 {b_idx} RS 症候群非零: {syns}"

    # 6. 解出 Byte 模式（0100）原始位元組
    raw_data = [byte for blk in data_blocks for byte in blk]
    bitstream = "".join(f"{b:08b}" for b in raw_data)
    mode = int(bitstream[:4], 2)
    assert mode == 0b0100
    count_bits = 8 if version <= 9 else 16
    byte_len = int(bitstream[4 : 4 + count_bits], 2)
    payload_bits = bitstream[4 + count_bits : 4 + count_bits + byte_len * 8]
    return bytes(int(payload_bits[i : i + 8], 2) for i in range(0, len(payload_bits), 8))


# ===========================================================================
# Tests: zip-reader.js
# ===========================================================================

def test_zip_crc32_matches_python_zlib() -> None:
    samples = [
        b"",
        b"123456789",
        "輕匣 LiteBox 零伺服器算力百寶箱！".encode("utf-8"),
        bytes((i * 73 + 19) & 0xFF for i in range(4096)),
    ]
    arr_samples = [list(s) for s in samples]
    expected = [zlib.crc32(s) & 0xFFFFFFFF for s in samples]

    js = f"""
import {{ computeCrc32 }} from "./zip-reader.js";
const samples = {json.dumps(arr_samples)};
const got = samples.map((s) => computeCrc32(new Uint8Array(s)));
print(JSON.stringify({{ got }}));
"""
    res = _run_jsc_module(js)
    assert res["got"] == expected
    assert res["got"][1] == 0xCBF43926


def test_zip_safe_basename_strips_bidi_spoofing_and_illegal_chars() -> None:
    js = r"""
import { safeZipEntryBasename } from "./zip-reader.js";
const cases = {
  rtlo: safeZipEntryBasename("docs/invoice_\u202efdp.exe"),
  traversal: safeZipEntryBasename("../../etc/passwd"),
  winBad: safeZipEntryBasename('a\\b\\my:bad*file?"<>|.txt.  '),
  controls: safeZipEntryBasename("dir/\x00\x1fhello\x7f.pdf"),
  dotsOnly: safeZipEntryBasename("..."),
  longName: safeZipEntryBasename("a".repeat(220) + ".pdf"),
};
print(JSON.stringify(cases));
"""
    res = _run_jsc_module(js)
    assert "\u202e" not in res["rtlo"]
    assert res["rtlo"] == "invoice_fdp.exe"
    assert res["traversal"] == "passwd"
    assert all(ch not in res["winBad"] for ch in ':*?"<>|')
    assert res["winBad"].endswith(".txt")
    assert res["controls"] == "hello.pdf"
    assert res["dotsOnly"] == "file.bin"
    assert len(res["longName"]) <= 180 and res["longName"].endswith(".pdf")


def test_zip_extract_verifies_crc32_and_detects_corruption() -> None:
    buf = io.BytesIO()
    payload = "輕匣 ZIP CRC-32 完整性驗證測試內容 1234567890".encode("utf-8")
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("notes/hello.txt", payload)
    valid_zip = buf.getvalue()

    # 故意翻轉儲存區最後 1 個位元組，模擬資料損毀或竄改
    idx = valid_zip.index(payload)
    corrupted = bytearray(valid_zip)
    corrupted[idx + 5] ^= 0xFF

    js = f"""
import {{ inspectZipArchive, extractZipEntryBytes }} from "./zip-reader.js";
const okBuf = new Uint8Array({json.dumps(list(valid_zip))});
const badBuf = new Uint8Array({json.dumps(list(corrupted))});

const okInfo = inspectZipArchive(okBuf);
const extracted = await extractZipEntryBytes(okBuf, okInfo.entries[0]);

const badInfo = inspectZipArchive(badBuf);
let corruptErr = "";
try {{
  await extractZipEntryBytes(badBuf, badInfo.entries[0]);
}} catch (e) {{
  corruptErr = String(e.message || e);
}}
print(JSON.stringify({{
  okLen: extracted.byteLength,
  okMatch: extracted.byteLength === {len(payload)},
  corruptErr,
}}));
"""
    res = _run_jsc_module(js)
    assert res["okMatch"] is True
    assert "CRC-32" in res["corruptErr"]


def test_zip_streaming_decompression_aborts_bombs_immediately() -> None:
    js = r"""
import { decompressDeflateRawBounded } from "./zip-reader.js";

function makeMockStream(chunkCount, chunkSize) {
  let produced = 0;
  let cancelled = false;
  let aborted = false;
  return {
    stats: () => ({ produced, cancelled, aborted }),
    factory: () => ({
      writable: {
        getWriter() {
          return {
            async write() {},
            async close() {},
            async abort() { aborted = true; },
          };
        },
      },
      readable: {
        getReader() {
          return {
            async read() {
              if (cancelled || produced >= chunkCount) return { value: undefined, done: true };
              produced++;
              const u8 = new Uint8Array(chunkSize);
              u8.fill(produced & 0xff);
              return { value: u8, done: false };
            },
            async cancel() { cancelled = true; },
            releaseLock() {},
          };
        },
      },
    }),
  };
}

// 1. 正常串流組裝 4 x 1024 = 4096 bytes
const okMock = makeMockStream(4, 1024);
const okOut = await decompressDeflateRawBounded(new Uint8Array([1, 2, 3]), {
  maxBytes: 10000,
  streamFactory: okMock.factory,
});

// 2. 觸發絕對上限（10 x 4096 = 40960 bytes，但 maxBytes=10000 應在第 3 塊立即中止）
const bombMock = makeMockStream(10, 4096);
let bombErr = "";
try {
  await decompressDeflateRawBounded(new Uint8Array([1, 2, 3]), {
    maxBytes: 10000,
    streamFactory: bombMock.factory,
  });
} catch (e) {
  bombErr = String(e.message || e);
}

// 3. 觸發偽造標頭膨脹比（compressedBytes=50，ratioMinBytes=4096，maxRatio=50 -> 超過 4096 且 ratio > 50 立即中止）
const ratioMock = makeMockStream(20, 2048);
let ratioErr = "";
try {
  await decompressDeflateRawBounded(new Uint8Array(50), {
    maxBytes: 1000000,
    compressedBytes: 50,
    ratioMinBytes: 4096,
    maxRatio: 50,
    streamFactory: ratioMock.factory,
  });
} catch (e) {
  ratioErr = String(e.message || e);
}

print(JSON.stringify({
  okLen: okOut.byteLength,
  okFirstByte: okOut[0],
  okLastByte: okOut[okOut.byteLength - 1],
  bombErr,
  bombStats: bombMock.stats(),
  ratioErr,
  ratioStats: ratioMock.stats(),
}));
"""
    res = _run_jsc_module(js)
    assert res["okLen"] == 4096
    assert res["okFirstByte"] == 1 and res["okLastByte"] == 4
    assert "壓縮炸彈" in res["bombErr"]
    assert res["bombStats"]["produced"] == 3
    assert res["bombStats"]["cancelled"] is True
    assert res["bombStats"]["aborted"] is True
    assert "膨脹比" in res["ratioErr"]
    assert res["ratioStats"]["produced"] == 3
    assert res["ratioStats"]["cancelled"] is True


# ===========================================================================
# Tests: qr.js Version 1–14 Full ISO/IEC 18004 Decode + RS Syndrome Proof
# ===========================================================================

def test_qr_v1_to_v14_iso18004_full_decode_and_rs_syndrome_verification() -> None:
    payloads = [
        ("V1", "LiteBox-1"),                                                # 9 B -> V1
        ("V7", "https://litebox.example.com/share?" + "a" * 80),            # 114 B -> V7
        ("V10", "WIFI:T:WPA;S:LiteBox_Office;P:" + "x" * 170 + ";;"),       # 202 B -> V10
        ("V11", "https://litebox.tw/v11?" + "k" * 210),                     # 233 B -> V11 (新支援)
        ("V12", "輕匣離線版V12測試_" + "B" * 245),                           # ~270 B -> V12 (新支援)
        ("V13", "https://litebox.tw/v13?" + "m" * 290),                     # 313 B -> V13 (新支援)
        ("V14", "輕匣🚀離線QR容量升級至362位元組_" + "Z" * 305),             # 355 B -> V14 (新支援滿載)
    ]
    js = f"""
import {{ encodeQrMatrix, renderQrToSvg }} from "./qr.js";
const payloads = {json.dumps(payloads, ensure_ascii=False)};
const results = payloads.map(([label, text]) => {{
  const qr = encodeQrMatrix(text);
  return {{
    label,
    text,
    version: qr.version,
    size: qr.size,
    mask: qr.mask,
    modules: qr.modules.map((row) => Array.from(row)),
  }};
}});

// 驗證純 JS UTF-8 fallback（移除 TextEncoder 後仍可正確編碼中文與 4-byte Emoji）
const origTE = globalThis.TextEncoder;
globalThis.TextEncoder = undefined;
const fallbackQr = encodeQrMatrix("輕匣🚀UTF8後備");
globalThis.TextEncoder = origTE;

// 驗證超過 362 位元組正確報錯
let overErr = "";
try {{
  encodeQrMatrix("A".repeat(363));
}} catch (e) {{
  overErr = String(e.message || e);
}}

// 驗證 SVG 顏色屬性消毒防注入
const safeSvg = renderQrToSvg(results[0], 4, '" onload="alert(1)', "javascript:evil");

print(JSON.stringify({{
  results,
  fallback: {{
    version: fallbackQr.version,
    size: fallbackQr.size,
    modules: fallbackQr.modules.map((row) => Array.from(row)),
  }},
  overErr,
  safeSvg,
}}));
"""
    data = _run_jsc_module(js)
    expected_versions = {"V1": 1, "V7": 7, "V10": 10, "V11": 11, "V12": 12, "V13": 13, "V14": 14}
    for item in data["results"]:
        lbl = item["label"]
        assert item["version"] == expected_versions[lbl], f"{lbl}: got V{item['version']}"
        decoded = _decode_and_verify_qr_matrix(item["modules"], item["version"])
        assert decoded.decode("utf-8") == item["text"], f"{lbl} 解碼文字不符！"

    # 驗證無 TextEncoder fallback 亦通過完整 ISO 18004 RS 解碼
    fb_decoded = _decode_and_verify_qr_matrix(data["fallback"]["modules"], data["fallback"]["version"])
    assert fb_decoded.decode("utf-8") == "輕匣🚀UTF8後備"

    assert "362" in data["overErr"]
    assert "onload" not in data["safeSvg"]
    assert 'fill="#0f172a"' in data["safeSvg"]
    assert 'fill="#ffffff"' in data["safeSvg"]
