// 輕匣 LiteBox — 零依賴純 JS ISO/IEC 18004 QR Code 編碼器（UTF-8 Byte 模式，ECC M，Version 1–14）

const ALIGN_COORDS = {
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
};

// ECC Level M（15% 容錯）：[ecPerBlock, [[blockCount, dataBytes], ...]]
const VERSION_SPEC_M = {
  1: [10, [[1, 16]]],
  2: [16, [[1, 28]]],
  3: [26, [[1, 44]]],
  4: [18, [[2, 32]]],
  5: [24, [[2, 43]]],
  6: [16, [[4, 27]]],
  7: [18, [[4, 31]]],
  8: [22, [[2, 38], [2, 39]]],
  9: [22, [[3, 36], [2, 37]]],
  10: [26, [[4, 43], [1, 44]]],
  11: [30, [[1, 50], [4, 51]]],
  12: [22, [[6, 36], [2, 37]]],
  13: [22, [[8, 37], [1, 38]]],
  14: [24, [[4, 40], [5, 41]]],
};

// GF(256) 本原多項式 0x11d 查表
const GF_EXP = new Uint8Array(512);
const GF_LOG = new Uint8Array(256);
(() => {
  let x = 1;
  for (let i = 0; i < 255; i++) {
    GF_EXP[i] = x;
    GF_LOG[x] = i;
    x <<= 1;
    if (x & 0x100) x ^= 0x11d;
  }
  for (let i = 255; i < 512; i++) GF_EXP[i] = GF_EXP[i - 255];
})();

function gfMul(a, b) {
  if (a === 0 || b === 0) return 0;
  return GF_EXP[GF_LOG[a] + GF_LOG[b]];
}

function rsGeneratorPoly(degree) {
  let poly = [1];
  for (let i = 0; i < degree; i++) {
    const next = new Array(poly.length + 1).fill(0);
    const factor = GF_EXP[i];
    for (let j = 0; j < poly.length; j++) {
      next[j] ^= poly[j];
      next[j + 1] ^= gfMul(poly[j], factor);
    }
    poly = next;
  }
  return poly;
}

function rsComputeEc(data, ecLen) {
  const gen = rsGeneratorPoly(ecLen);
  const rem = new Uint8Array(ecLen);
  for (let i = 0; i < data.length; i++) {
    const factor = data[i] ^ rem[0];
    rem.copyWithin(0, 1);
    rem[ecLen - 1] = 0;
    if (factor !== 0) {
      for (let j = 0; j < ecLen; j++) {
        rem[j] ^= gfMul(gen[j + 1], factor);
      }
    }
  }
  return rem;
}

function bchFormatInfo(mask) {
  // ECC Level M 對應格式位元 00
  const data = (0b00 << 3) | (mask & 7);
  let rem = data << 10;
  for (let i = 14; i >= 10; i--) {
    if ((rem >> i) & 1) rem ^= 0x537 << (i - 10);
  }
  return ((data << 10) | rem) ^ 0x5412;
}

function bchVersionInfo(ver) {
  let rem = ver << 12;
  for (let i = 17; i >= 12; i--) {
    if ((rem >> i) & 1) rem ^= 0x1f25 << (i - 12);
  }
  return (ver << 12) | rem;
}

function chooseVersion(byteLen) {
  for (let v = 1; v <= 14; v++) {
    const [, groups] = VERSION_SPEC_M[v];
    const totalData = groups.reduce((s, [cnt, d]) => s + cnt * d, 0);
    const countBits = v <= 9 ? 8 : 16;
    const totalBits = totalData * 8;
    const neededBits = 4 + countBits + byteLen * 8;
    if (neededBits <= totalBits) return { version: v, totalData, countBits };
  }
  throw new Error("文字內容過長（離線 QR 上限約 362 位元組），請精簡文字或改用短網址。");
}

function encodeUtf8Bytes(str) {
  if (typeof TextEncoder !== "undefined") {
    return new TextEncoder().encode(str);
  }
  const out = [];
  for (let i = 0; i < str.length; i++) {
    let cp = str.codePointAt(i);
    if (cp > 0xffff) i++;
    if (cp < 0x80) {
      out.push(cp);
    } else if (cp < 0x800) {
      out.push(0xc0 | (cp >> 6), 0x80 | (cp & 0x3f));
    } else if (cp < 0x10000) {
      out.push(0xe0 | (cp >> 12), 0x80 | ((cp >> 6) & 0x3f), 0x80 | (cp & 0x3f));
    } else {
      out.push(
        0xf0 | (cp >> 18),
        0x80 | ((cp >> 12) & 0x3f),
        0x80 | ((cp >> 6) & 0x3f),
        0x80 | (cp & 0x3f)
      );
    }
  }
  return new Uint8Array(out);
}

function safeSvgColor(color, fallback) {
  const s = String(color || "").trim();
  return /^#[0-9a-fA-F]{3,8}$|^(?:rgb|hsl)a?\([0-9.,%\s/]+\)$|^[a-zA-Z]{3,20}$/.test(s) ? s : fallback;
}

function buildCodewords(utf8Bytes, version, totalData, countBits) {
  const bits = [];
  const pushBits = (val, len) => {
    for (let i = len - 1; i >= 0; i--) bits.push((val >> i) & 1);
  };

  pushBits(0b0100, 4); // Byte mode
  pushBits(utf8Bytes.length, countBits);
  for (const b of utf8Bytes) pushBits(b, 8);

  const capBits = totalData * 8;
  const term = Math.min(4, capBits - bits.length);
  for (let i = 0; i < term; i++) bits.push(0);
  while (bits.length % 8 !== 0) bits.push(0);

  const dataBytes = [];
  for (let i = 0; i < bits.length; i += 8) {
    let byte = 0;
    for (let j = 0; j < 8; j++) byte = (byte << 1) | bits[i + j];
    dataBytes.push(byte);
  }

  let padToggle = 0;
  while (dataBytes.length < totalData) {
    dataBytes.push(padToggle === 0 ? 0xec : 0x11);
    padToggle ^= 1;
  }

  const [ecLen, groups] = VERSION_SPEC_M[version];
  const dataBlocks = [];
  const ecBlocks = [];
  let offset = 0;
  for (const [cnt, dLen] of groups) {
    for (let k = 0; k < cnt; k++) {
      const blk = dataBytes.slice(offset, offset + dLen);
      offset += dLen;
      dataBlocks.push(blk);
      ecBlocks.push(rsComputeEc(blk, ecLen));
    }
  }

  const maxDataLen = Math.max(...dataBlocks.map((b) => b.length));
  const interleaved = [];
  for (let i = 0; i < maxDataLen; i++) {
    for (const blk of dataBlocks) {
      if (i < blk.length) interleaved.push(blk[i]);
    }
  }
  for (let i = 0; i < ecLen; i++) {
    for (const ec of ecBlocks) interleaved.push(ec[i]);
  }
  return interleaved;
}

function placeFunctionPatterns(size, version) {
  const modules = Array.from({ length: size }, () => new Int8Array(size)); // 0=light, 1=dark
  const isFunc = Array.from({ length: size }, () => new Uint8Array(size));

  const setFunc = (r, c, dark) => {
    if (r < 0 || r >= size || c < 0 || c >= size) return;
    modules[r][c] = dark ? 1 : 0;
    isFunc[r][c] = 1;
  };

  const drawFinder = (tr, tc) => {
    for (let dr = -1; dr <= 7; dr++) {
      for (let dc = -1; dc <= 7; dc++) {
        const r = tr + dr;
        const c = tc + dc;
        if (r < 0 || r >= size || c < 0 || c >= size) continue;
        const inOuter = dr >= 0 && dr <= 6 && dc >= 0 && dc <= 6;
        const dark =
          inOuter &&
          (dr === 0 || dr === 6 || dc === 0 || dc === 6 || (dr >= 2 && dr <= 4 && dc >= 2 && dc <= 4));
        setFunc(r, c, dark);
      }
    }
  };

  drawFinder(0, 0);
  drawFinder(0, size - 7);
  drawFinder(size - 7, 0);

  // Timing patterns
  for (let i = 8; i < size - 8; i++) {
    setFunc(6, i, i % 2 === 0);
    setFunc(i, 6, i % 2 === 0);
  }

  // Alignment patterns
  const coords = ALIGN_COORDS[version] || [];
  for (const r of coords) {
    for (const c of coords) {
      if ((r === 6 && c === 6) || (r === 6 && c === size - 7) || (r === size - 7 && c === 6)) continue;
      for (let dr = -2; dr <= 2; dr++) {
        for (let dc = -2; dc <= 2; dc++) {
          const dist = Math.max(Math.abs(dr), Math.abs(dc));
          setFunc(r + dr, c + dc, dist === 0 || dist === 2);
        }
      }
    }
  }

  // Dark module & reserve format info areas
  setFunc(size - 8, 8, true);
  for (let i = 0; i <= 8; i++) {
    if (i !== 6) {
      isFunc[8][i] = 1;
      isFunc[i][8] = 1;
    }
  }
  for (let i = 0; i < 8; i++) {
    isFunc[8][size - 1 - i] = 1;
    isFunc[size - 1 - i][8] = 1;
  }

  // Version info (v >= 7)
  if (version >= 7) {
    const vbits = bchVersionInfo(version);
    for (let i = 0; i < 18; i++) {
      const bit = Boolean((vbits >> i) & 1);
      const a = Math.floor(i / 3);
      const b = size - 11 + (i % 3);
      setFunc(a, b, bit);
      setFunc(b, a, bit);
    }
  }

  return { modules, isFunc };
}

function drawFormatBits(modules, size, mask) {
  const fmt = bchFormatInfo(mask);
  const bitAt = (i) => (fmt >> i) & 1;

  for (let i = 0; i <= 5; i++) modules[8][i] = bitAt(14 - i);
  modules[8][7] = bitAt(8);
  modules[8][8] = bitAt(7);
  modules[7][8] = bitAt(6);
  for (let i = 9; i < 15; i++) modules[14 - i][8] = bitAt(14 - i);

  for (let i = 0; i < 8; i++) modules[8][size - 1 - i] = bitAt(i);
  for (let i = 8; i < 15; i++) modules[size - 15 + i][8] = bitAt(i);
  modules[size - 8][8] = 1;
}

function placeDataBits(modules, isFunc, size, codewords) {
  let bitIdx = 0;
  const totalBits = codewords.length * 8;
  let upward = true;
  for (let right = size - 1; right >= 1; right -= 2) {
    if (right === 6) right = 5;
    for (let step = 0; step < size; step++) {
      const r = upward ? size - 1 - step : step;
      for (let dx = 0; dx < 2; dx++) {
        const c = right - dx;
        if (isFunc[r][c]) continue;
        let dark = 0;
        if (bitIdx < totalBits) {
          dark = (codewords[bitIdx >> 3] >> (7 - (bitIdx & 7))) & 1;
          bitIdx++;
        }
        modules[r][c] = dark;
      }
    }
    upward = !upward;
  }
}

function maskCond(mask, r, c) {
  switch (mask) {
    case 0: return (r + c) % 2 === 0;
    case 1: return r % 2 === 0;
    case 2: return c % 3 === 0;
    case 3: return (r + c) % 3 === 0;
    case 4: return (Math.floor(r / 2) + Math.floor(c / 3)) % 2 === 0;
    case 5: return ((r * c) % 2) + ((r * c) % 3) === 0;
    case 6: return (((r * c) % 2) + ((r * c) % 3)) % 2 === 0;
    default: return (((r + c) % 2) + ((r * c) % 3)) % 2 === 0;
  }
}

function penaltyScore(modules, size) {
  let score = 0;
  // Rule 1: adjacent runs >= 5
  for (let r = 0; r < size; r++) {
    let run = 1;
    for (let c = 1; c < size; c++) {
      if (modules[r][c] === modules[r][c - 1]) {
        run++;
        if (run === 5) score += 3;
        else if (run > 5) score += 1;
      } else {
        run = 1;
      }
    }
  }
  for (let c = 0; c < size; c++) {
    let run = 1;
    for (let r = 1; r < size; r++) {
      if (modules[r][c] === modules[r - 1][c]) {
        run++;
        if (run === 5) score += 3;
        else if (run > 5) score += 1;
      } else {
        run = 1;
      }
    }
  }
  // Rule 2: 2x2 blocks
  for (let r = 0; r < size - 1; r++) {
    for (let c = 0; c < size - 1; c++) {
      const v = modules[r][c];
      if (v === modules[r][c + 1] && v === modules[r + 1][c] && v === modules[r + 1][c + 1]) {
        score += 3;
      }
    }
  }
  // Rule 3: finder-like 1:1:3:1:1 patterns (10111010000 or 00001011101)
  for (let r = 0; r < size; r++) {
    for (let c = 0; c <= size - 11; c++) {
      const row = modules[r];
      if (
        (row[c] === 1 && row[c + 1] === 0 && row[c + 2] === 1 && row[c + 3] === 1 && row[c + 4] === 1 &&
          row[c + 5] === 0 && row[c + 6] === 1 && row[c + 7] === 0 && row[c + 8] === 0 && row[c + 9] === 0 && row[c + 10] === 0) ||
        (row[c] === 0 && row[c + 1] === 0 && row[c + 2] === 0 && row[c + 3] === 0 && row[c + 4] === 1 &&
          row[c + 5] === 0 && row[c + 6] === 1 && row[c + 7] === 1 && row[c + 8] === 1 && row[c + 9] === 0 && row[c + 10] === 1)
      ) {
        score += 40;
      }
    }
  }
  for (let c = 0; c < size; c++) {
    for (let r = 0; r <= size - 11; r++) {
      if (
        (modules[r][c] === 1 && modules[r + 1][c] === 0 && modules[r + 2][c] === 1 && modules[r + 3][c] === 1 && modules[r + 4][c] === 1 &&
          modules[r + 5][c] === 0 && modules[r + 6][c] === 1 && modules[r + 7][c] === 0 && modules[r + 8][c] === 0 && modules[r + 9][c] === 0 && modules[r + 10][c] === 0) ||
        (modules[r][c] === 0 && modules[r + 1][c] === 0 && modules[r + 2][c] === 0 && modules[r + 3][c] === 0 && modules[r + 4][c] === 1 &&
          modules[r + 5][c] === 0 && modules[r + 6][c] === 1 && modules[r + 7][c] === 1 && modules[r + 8][c] === 1 && modules[r + 9][c] === 0 && modules[r + 10][c] === 1)
      ) {
        score += 40;
      }
    }
  }
  // Rule 4: dark ratio balance
  let dark = 0;
  for (let r = 0; r < size; r++) for (let c = 0; c < size; c++) dark += modules[r][c];
  const pct = (dark * 100) / (size * size);
  score += Math.floor(Math.abs(pct - 50) / 5) * 10;
  return score;
}

/** 將文字編碼為 QR Code 二維矩陣（0/1），回傳 `{ size, version, mask, modules }`。 */
export function encodeQrMatrix(text) {
  const bytes = encodeUtf8Bytes(String(text || ""));
  if (bytes.length === 0) throw new Error("請輸入要產生 QR Code 的內容。");
  const { version, totalData, countBits } = chooseVersion(bytes.length);
  const size = 17 + 4 * version;
  const codewords = buildCodewords(bytes, version, totalData, countBits);
  const { modules: base, isFunc } = placeFunctionPatterns(size, version);
  placeDataBits(base, isFunc, size, codewords);

  let bestMask = 0;
  let bestScore = Infinity;
  let bestModules = null;

  for (let mask = 0; mask < 8; mask++) {
    const candidate = base.map((row) => Int8Array.from(row));
    for (let r = 0; r < size; r++) {
      for (let c = 0; c < size; c++) {
        if (!isFunc[r][c] && maskCond(mask, r, c)) candidate[r][c] ^= 1;
      }
    }
    drawFormatBits(candidate, size, mask);
    const sc = penaltyScore(candidate, size);
    if (sc < bestScore) {
      bestScore = sc;
      bestMask = mask;
      bestModules = candidate;
    }
  }

  return { size, version, mask: bestMask, modules: bestModules };
}

export function renderQrToSvg(qr, quietZone = 4, fg = "#0f172a", bg = "#ffffff") {
  const safeFg = safeSvgColor(fg, "#0f172a");
  const safeBg = safeSvgColor(bg, "#ffffff");
  const qz = Number.isFinite(Number(quietZone)) ? Math.max(0, Math.min(16, Math.round(Number(quietZone)))) : 4;
  const dim = qr.size + qz * 2;
  const rects = [];
  // 水平連程合併相鄰深色格為單一 <rect width="run">，精簡 ~50% SVG 體積並消除相鄰模組子像素白縫
  for (let r = 0; r < qr.size; r++) {
    const row = qr.modules[r];
    let c = 0;
    while (c < qr.size) {
      if (!row[c]) {
        c++;
        continue;
      }
      const start = c;
      while (c < qr.size && row[c]) c++;
      rects.push(`<rect x="${start + qz}" y="${r + qz}" width="${c - start}" height="1"/>`);
    }
  }
  return (
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${dim} ${dim}" shape-rendering="crispEdges">` +
    `<rect width="${dim}" height="${dim}" fill="${safeBg}"/>` +
    `<g fill="${safeFg}">${rects.join("")}</g></svg>`
  );
}

export function renderQrToCanvas(qr, pixelSize = 320, quietZone = 4, fg = "#0f172a", bg = "#ffffff") {
  const safeFg = safeSvgColor(fg, "#0f172a");
  const safeBg = safeSvgColor(bg, "#ffffff");
  const qz = Number.isFinite(Number(quietZone)) ? Math.max(0, Math.min(16, Math.round(Number(quietZone)))) : 4;
  const px = Number.isFinite(Number(pixelSize)) && Number(pixelSize) > 0 ? Math.min(2048, Number(pixelSize)) : 320;
  const dim = qr.size + qz * 2;
  const cell = Math.max(4, Math.floor(px / dim));
  const total = cell * dim;
  const canvas = document.createElement("canvas");
  canvas.width = total;
  canvas.height = total;
  const ctx = canvas.getContext("2d");
  ctx.fillStyle = safeBg;
  ctx.fillRect(0, 0, total, total);
  ctx.fillStyle = safeFg;
  for (let r = 0; r < qr.size; r++) {
    for (let c = 0; c < qr.size; c++) {
      if (qr.modules[r][c]) {
        ctx.fillRect((c + qz) * cell, (r + qz) * cell, cell, cell);
      }
    }
  }
  return canvas;
}
