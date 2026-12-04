"""Stage 51: Local AES-256-GCM File Vault (LBXV1 binary envelope) & Screen Recorder (32 toolbox tools)."""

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
def test_jsc_vault_payload_and_envelope_roundtrip_and_tamper_guards():
    script = """
import {
  VAULT_HEADER_LEN,
  VAULT_PBKDF2_ITERATIONS,
  packVaultPayload,
  unpackVaultPayload,
  packVaultEnvelope,
  unpackVaultEnvelope,
} from "./static/local-engines.js";

const raw = new Uint8Array(256);
for (let i = 0; i < 256; i++) raw[i] = i;

const packed = packVaultPayload("2026_報稅機密合約.pdf", "application/pdf", raw);
const unpacked = unpackVaultPayload(packed);
let bytesMatch = unpacked.bytes.length === raw.length;
for (let i = 0; i < raw.length && bytesMatch; i++) {
  if (unpacked.bytes[i] !== raw[i]) bytesMatch = false;
}

const salt = new Uint8Array(16).fill(0xaa);
const iv = new Uint8Array(12).fill(0x55);
const fakeCipher = new Uint8Array(40).fill(0x77);
const env = packVaultEnvelope(salt, iv, fakeCipher, 1);
const dec = unpackVaultEnvelope(env);

const errs = {};
for (const [k, fn] of [
  ["short", () => unpackVaultEnvelope(new Uint8Array(20))],
  ["badMagic", () => { const b = new Uint8Array(env); b[0] = 0x00; unpackVaultEnvelope(b); }],
  ["badFlags", () => { const b = new Uint8Array(env); b[5] = 9; unpackVaultEnvelope(b); }],
  ["badPayload", () => unpackVaultPayload(new Uint8Array([0xff, 0xff, 0, 0, 1, 2]))],
]) {
  try {
    fn();
    errs[k] = "NO_ERR";
  } catch (e) {
    errs[k] = e.message;
  }
}

print(JSON.stringify({
  headerLen: VAULT_HEADER_LEN,
  iters: VAULT_PBKDF2_ITERATIONS,
  filename: unpacked.filename,
  mimeType: unpacked.mimeType,
  bytesMatch,
  envLen: env.length,
  decHeaderLen: dec.header.length,
  decSalt0: dec.salt[0],
  decIv0: dec.iv[0],
  decCipherLen: dec.ciphertext.length,
  errs,
}));
"""
    proc = subprocess.run([str(JSC), "-m", "-e", script], cwd=str(ROOT), capture_output=True, text=True, check=True)
    data = json.loads(proc.stdout.strip())

    assert data["headerLen"] == 34
    assert data["iters"] >= 200_000
    assert data["filename"] == "2026_報稅機密合約.pdf"
    assert data["mimeType"] == "application/pdf"
    assert data["bytesMatch"] is True
    assert data["envLen"] == 34 + 40
    assert data["decHeaderLen"] == 34
    assert data["decSalt0"] == 0xAA
    assert data["decIv0"] == 0x55
    assert data["decCipherLen"] == 40
    for key, msg in data["errs"].items():
        assert msg != "NO_ERR", f"Expected tamper/format error for {key}"


def test_toolbox_reaches_32_zero_vps_tools_with_vault_and_screen_rec():
    tb = (STATIC / "toolbox.js").read_text(encoding="utf-8")
    tabs = set(re.findall(r'data-tb="([^"]+)"', tb))
    panes = set(re.findall(r'data-tb-pane="([^"]+)"', tb))
    assert len(tabs) == 32
    assert tabs == panes
    assert "file-vault" in tabs
    assert "screen-rec" in tabs
    assert "getDisplayMedia" in tb
    assert "encryptFileVaultLocally" in tb
    assert "decryptFileVaultLocally" in tb
