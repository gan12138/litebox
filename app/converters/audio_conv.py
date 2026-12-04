from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from app.converters import AUDIO_OUTPUT_EXTS, find_ffmpeg, normalize_ext
from app.queue_manager import JobRecord

AUDIO_PRESETS: dict[str, dict[str, Any]] = {
    "high": {"bitrate": "192k", "sample_rate": 44100, "mono": False, "label": "高音質 192k"},
    "balanced": {"bitrate": "128k", "sample_rate": 44100, "mono": False, "label": "均衡 128k"},
    "voice": {"bitrate": "64k", "sample_rate": 24000, "mono": True, "label": "語音壓縮 64k 單聲道"},
    "tiny": {"bitrate": "32k", "sample_rate": 16000, "mono": True, "label": "極致語音 32k 單聲道"},
}

OPUS_ALLOWED_RATES = (8000, 12000, 16000, 24000, 48000)


def _lower_priority() -> None:
    try:
        os.nice(10)
    except OSError:
        pass


def _clamp_opus_rate(rate: int) -> int:
    if rate in OPUS_ALLOWED_RATES:
        return rate
    if rate >= 32000:
        return 48000
    if rate >= 20000:
        return 24000
    return 16000


def _parse_kbps(bitrate: str) -> int:
    clean = bitrate.lower().strip().rstrip("k")
    try:
        return max(16, min(320, int(clean)))
    except ValueError:
        return 128


def _build_ffmpeg_args(
    ffmpeg_bin: str,
    src: Path,
    dst: Path,
    target_ext: str,
    bitrate: str,
    sample_rate: int,
    mono: bool,
) -> tuple[list[str], str]:
    cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-threads",
        "1",
        "-i",
        str(src),
        "-vn",  # 僅處理音軌，忽略異常封面軌導致封裝失敗
    ]

    note = ""
    kbps = _parse_kbps(bitrate)

    if mono:
        cmd += ["-ac", "1"]

    if target_ext == "mp3":
        cmd += ["-ar", str(sample_rate), "-c:a", "libmp3lame", "-b:a", f"{kbps}k"]
    elif target_ext == "m4a":
        cmd += ["-ar", str(sample_rate), "-c:a", "aac", "-b:a", f"{kbps}k", "-movflags", "+faststart"]
    elif target_ext == "aac":
        cmd += ["-ar", str(sample_rate), "-c:a", "aac", "-b:a", f"{kbps}k", "-f", "adts"]
    elif target_ext == "ogg":
        vorbis_kbps = max(48, kbps)
        cmd += ["-ar", str(sample_rate), "-c:a", "libvorbis", "-b:a", f"{vorbis_kbps}k"]
    elif target_ext == "opus":
        opus_rate = _clamp_opus_rate(sample_rate)
        opus_kbps = max(24, kbps)
        cmd += ["-ar", str(opus_rate), "-c:a", "libopus", "-b:a", f"{opus_kbps}k", "-vbr", "on"]
    elif target_ext == "wav":
        cmd += ["-ar", str(sample_rate), "-c:a", "pcm_s16le"]
        note = "WAV 為無損未壓縮格式（已套用取樣率設定）"
    elif target_ext == "flac":
        cmd += ["-ar", str(sample_rate), "-c:a", "flac", "-compression_level", "8"]
        note = "FLAC 無損壓縮（等級 8）"
    elif target_ext == "caf":
        # Apple Core Audio Format 使用 Apple Lossless (ALAC) 確保跨平台 FFmpeg 與 Apple 裝置 100% 相容
        cmd += ["-ar", str(sample_rate), "-c:a", "alac", "-f", "caf"]
        note = "Apple CAF（ALAC 編碼，原生相容 macOS / iOS）"
    elif target_ext == "aiff":
        cmd += ["-ar", str(sample_rate), "-c:a", "pcm_s16be", "-f", "aiff"]
        note = "Apple AIFF 無損音訊"
    else:
        raise ValueError(f"不支援的目標語音格式：.{target_ext}")

    cmd.append(str(dst))
    return cmd, note


def _run_ffmpeg(cmd: list[str], timeout: int = 100) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        preexec_fn=_lower_priority if os.name == "posix" else None,
    )


def process_audio(job: JobRecord) -> dict[str, Any]:
    ffmpeg_bin = find_ffmpeg()
    if not ffmpeg_bin:
        raise RuntimeError("找不到 FFmpeg 執行檔，無法處理語音檔案。")

    opts = job.options or {}
    preset_key = str(opts.get("preset") or "balanced").lower()
    preset = AUDIO_PRESETS.get(preset_key, AUDIO_PRESETS["balanced"])

    bitrate = str(opts.get("bitrate") or preset["bitrate"]).strip()
    sample_rate = int(opts.get("sample_rate") or preset["sample_rate"])
    mono = bool(opts.get("mono")) if opts.get("mono") is not None else bool(preset["mono"])
    is_compress = job.action == "compress"

    target_ext = normalize_ext(job.target_ext)
    if target_ext not in AUDIO_OUTPUT_EXTS:
        raise ValueError(f"不支援的目標語音格式：.{target_ext}")

    stem = Path(job.original_filename).stem
    suffix_tag = "_compressed" if is_compress and target_ext == normalize_ext(job.source_ext) else ""
    output_filename = f"{stem}{suffix_tag}.{target_ext}"
    output_path = job.job_dir / output_filename

    src_path = job.input_path
    cmd, format_note = _build_ffmpeg_args(
        ffmpeg_bin, src_path, output_path, target_ext, bitrate, sample_rate, mono
    )
    proc = _run_ffmpeg(cmd)

    # 若在 macOS 上遇到極少見的 Apple 專屬編碼 CAF/M4A 導致 FFmpeg 無法直接解碼，自動嘗試 afconvert 中繼轉 WAV
    if proc.returncode != 0 and shutil.which("afconvert"):
        intermediate_wav = job.job_dir / "_afconvert_bridge.wav"
        af_proc = subprocess.run(
            ["afconvert", "-f", "WAVE", "-d", "LEI16", str(src_path), str(intermediate_wav)],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if af_proc.returncode == 0 and intermediate_wav.is_file():
            cmd2, format_note = _build_ffmpeg_args(
                ffmpeg_bin, intermediate_wav, output_path, target_ext, bitrate, sample_rate, mono
            )
            proc = _run_ffmpeg(cmd2)
            intermediate_wav.unlink(missing_ok=True)

    if proc.returncode != 0 or not output_path.is_file():
        err_tail = (proc.stderr or "").strip().splitlines()
        reason = err_tail[-1] if err_tail else "FFmpeg 轉檔失敗"
        raise RuntimeError(f"語音處理失敗：{reason}")

    notes = [format_note] if format_note else [preset["label"]]
    if mono and "單聲道" not in " ".join(notes):
        notes.append("單聲道語音最佳化")

    return {
        "output_path": output_path,
        "output_filename": output_filename,
        "engine_used": "FFmpeg (單執行緒低載模式)",
        "note": " · ".join(n for n in notes if n),
    }
