from __future__ import annotations

import os
import re
import select
import shutil
import signal
import subprocess
import time
from pathlib import Path
from typing import Any

from app.converters import AUDIO_OUTPUT_EXTS, find_ffmpeg, normalize_ext
from app.queue_manager import JobCancelledError, JobRecord
from app.runtime_config import runtime_config

AUDIO_PRESETS: dict[str, dict[str, Any]] = {
    "high": {"bitrate": "192k", "sample_rate": 44100, "mono": False, "label": "高音質 192k"},
    "balanced": {"bitrate": "128k", "sample_rate": 44100, "mono": False, "label": "均衡 128k"},
    "voice": {"bitrate": "64k", "sample_rate": 24000, "mono": True, "label": "語音壓縮 64k 單聲道"},
    "tiny": {"bitrate": "32k", "sample_rate": 16000, "mono": True, "label": "極致語音 32k 單聲道"},
}

OPUS_ALLOWED_RATES = (8000, 12000, 16000, 24000, 48000)
_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")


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


def _format_hms(seconds: float) -> str:
    s = max(0, int(seconds))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    if h > 0:
        return f"{h}:{m:02d}:{sec:02d}"
    return f"{m:02d}:{sec:02d}"


def _effective_audio_timeout() -> int:
    """連動管理端即時可調的任務逾時秒數，留 10 秒緩衝讓子行程在外層中止前乾淨結束。"""
    total = int(getattr(runtime_config.get(), "job_timeout_seconds", 600) or 600)
    return max(45, total - 10)


def _probe_audio_duration(ffmpeg_bin: str, src: Path) -> float | None:
    """零額外記憶體快速探測音檔總長度（秒），供前端顯示轉碼百分比進度。"""
    ffprobe_bin = shutil.which("ffprobe")
    if ffprobe_bin:
        try:
            proc = subprocess.run(
                [
                    ffprobe_bin,
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration",
                    "-of",
                    "default=noprint_wrappers=1:nokey=1",
                    str(src),
                ],
                capture_output=True,
                text=True,
                timeout=12,
            )
            val = (proc.stdout or "").strip()
            if proc.returncode == 0 and val and val != "N/A":
                dur = float(val)
                if dur > 0:
                    return dur
        except Exception:
            pass

    # 若未安裝獨立 ffprobe，直接用 ffmpeg -i 解析表頭 Duration（毫秒級）
    try:
        proc = subprocess.run(
            [ffmpeg_bin, "-hide_banner", "-i", str(src)],
            capture_output=True,
            text=True,
            timeout=10,
        )
        m = _DURATION_RE.search(proc.stderr or "")
        if m:
            dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
            if dur > 0:
                return dur
    except Exception:
        pass
    return None


def _build_ffmpeg_args(
    ffmpeg_bin: str,
    src: Path,
    dst: Path,
    target_ext: str,
    bitrate: str,
    sample_rate: int,
    mono: bool,
    *,
    preset_key: str = "balanced",
    with_progress: bool = False,
) -> tuple[list[str], str]:
    cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-threads",
        "1",
    ]
    if with_progress:
        cmd += ["-nostats", "-progress", "pipe:1"]

    cmd += [
        "-i",
        str(src),
        "-vn",  # 僅處理音軌，忽略異常封面軌導致封裝失敗
    ]

    note = ""
    kbps = _parse_kbps(bitrate)

    if mono:
        cmd += ["-ac", "1"]

    if target_ext == "mp3":
        # 低配 1C1G CPU 最佳化：LAME compression_level 5~7 比預設值快 2~3 倍且聽感幾乎無差別
        lame_level = "7" if (preset_key in ("voice", "tiny") or mono) else "5"
        cmd += [
            "-ar",
            str(sample_rate),
            "-c:a",
            "libmp3lame",
            "-b:a",
            f"{kbps}k",
            "-compression_level",
            lame_level,
        ]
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
        cmd += [
            "-ar",
            str(opus_rate),
            "-c:a",
            "libopus",
            "-b:a",
            f"{opus_kbps}k",
            "-vbr",
            "on",
            "-compression_level",
            "5",
        ]
    elif target_ext == "wav":
        cmd += ["-ar", str(sample_rate), "-c:a", "pcm_s16le"]
        note = "WAV 為無損未壓縮格式（已套用取樣率設定）"
    elif target_ext == "flac":
        cmd += ["-ar", str(sample_rate), "-c:a", "flac", "-compression_level", "5"]
        note = "FLAC 無損壓縮（低載均衡等級 5）"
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


def _kill_proc_group(proc: subprocess.Popen[Any]) -> None:
    if proc.poll() is not None:
        return
    try:
        if os.name == "posix" and proc.pid:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                return
            except ProcessLookupError:
                return
            except Exception:
                pass
        proc.kill()
    except Exception:
        pass


def _run_ffmpeg_with_progress(
    cmd: list[str],
    *,
    job: JobRecord | None = None,
    total_duration: float | None = None,
    timeout: int | None = None,
) -> tuple[int, str]:
    """執行 FFmpeg 並以非阻塞 select 即時讀取 `-progress pipe:1`；逾時或取消立即終止整組子行程防孤兒進程。"""
    if job and job.is_cancelled():
        raise JobCancelledError("任務已手動中止。")

    limit = _effective_audio_timeout() if timeout is None else max(30, int(timeout))
    popen_kwargs: dict[str, Any] = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "bufsize": 1,
    }
    if os.name == "posix":
        popen_kwargs["start_new_session"] = True
        popen_kwargs["preexec_fn"] = _lower_priority

    proc = subprocess.Popen(cmd, **popen_kwargs)
    if job is not None:
        job.register_process(proc)

    deadline = time.monotonic() + limit
    stderr_text = ""

    try:
        assert proc.stdout is not None
        stdout_fd = proc.stdout.fileno()
        while True:
            if job and job.is_cancelled():
                _kill_proc_group(proc)
                try:
                    proc.wait(timeout=3)
                except Exception:
                    pass
                raise JobCancelledError("任務已手動中止。")

            now = time.monotonic()
            if now > deadline:
                _kill_proc_group(proc)
                try:
                    proc.wait(timeout=5)
                except Exception:
                    pass
                raise TimeoutError(
                    f"語音轉檔超過 {limit} 秒仍未完成（超長音檔在低配單核 CPU 耗時較長），"
                    "可請管理員在後台調高「單筆任務逾時秒數」，或選用「語音壓縮 64k 單聲道」加速轉檔。"
                )

            if os.name == "posix":
                ready, _, _ = select.select([stdout_fd], [], [], min(0.5, max(0.05, deadline - now)))
                if not ready:
                    if proc.poll() is not None:
                        break
                    continue

            raw_line = proc.stdout.readline()
            if not raw_line:
                if proc.poll() is not None:
                    break
                continue

            line = raw_line.strip()
            if not line or "=" not in line:
                continue
            key, _, val = line.partition("=")
            if job is None:
                continue
            if key in ("out_time_us", "out_time_ms"):
                try:
                    raw_num = int(val)
                    # FFmpeg out_time_us 與 out_time_ms 在多數版本單位皆為微秒 (1e-6s)
                    cur_sec = raw_num / 1_000_000.0
                    if cur_sec >= 0:
                        if total_duration and total_duration > 0:
                            pct = min(99, max(1, int((cur_sec / total_duration) * 100)))
                            job.progress_pct = pct
                            job.progress_detail = f"已轉碼 {_format_hms(cur_sec)} / {_format_hms(total_duration)}"
                        else:
                            job.progress_detail = f"已轉碼 {_format_hms(cur_sec)}"
                except ValueError:
                    pass
            elif key == "progress" and val == "end" and total_duration:
                job.progress_pct = 99

        if job and job.is_cancelled():
            _kill_proc_group(proc)
            raise JobCancelledError("任務已手動中止。")

        remaining = max(1.0, deadline - time.monotonic())
        _, stderr_text = proc.communicate(timeout=remaining)
        return proc.returncode, stderr_text or ""
    except subprocess.TimeoutExpired:
        _kill_proc_group(proc)
        try:
            proc.communicate(timeout=5)
        except Exception:
            pass
        raise TimeoutError(
            f"語音轉檔超過 {limit} 秒仍未完成，可請管理員在後台調高「單筆任務逾時秒數」（最高可設 1800 秒）。"
        )
    except Exception:
        _kill_proc_group(proc)
        try:
            proc.wait(timeout=3)
        except Exception:
            pass
        raise
    finally:
        if job is not None:
            job.unregister_process(proc)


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
    auto_promoted = ""
    if target_ext not in AUDIO_OUTPUT_EXTS:
        if is_compress:
            auto_promoted = f"原 .{target_ext.upper()} 格式已改採高相容 .M4A 壓縮輸出"
            target_ext = "m4a"
        else:
            raise ValueError(f"不支援的目標語音格式：.{target_ext}")

    stem = Path(job.original_filename).stem
    suffix_tag = "_compressed" if is_compress and target_ext == normalize_ext(job.source_ext) else ""
    output_filename = f"{stem}{suffix_tag}.{target_ext}"
    output_path = job.job_dir / output_filename

    src_path = job.input_path
    total_duration = _probe_audio_duration(ffmpeg_bin, src_path)
    if total_duration:
        job.progress_pct = 1
        job.progress_detail = f"音檔總長 {_format_hms(total_duration)} · 準備轉碼"

    cmd, format_note = _build_ffmpeg_args(
        ffmpeg_bin,
        src_path,
        output_path,
        target_ext,
        bitrate,
        sample_rate,
        mono,
        preset_key=preset_key,
        with_progress=True,
    )
    returncode, stderr_text = _run_ffmpeg_with_progress(
        cmd, job=job, total_duration=total_duration
    )

    # 若在 macOS 上遇到極少見的 Apple 專屬編碼 CAF/M4A 導致 FFmpeg 無法直接解碼，自動嘗試 afconvert 中繼轉 WAV
    if returncode != 0 and shutil.which("afconvert"):
        intermediate_wav = job.job_dir / "_afconvert_bridge.wav"
        af_timeout = _effective_audio_timeout()
        af_proc = subprocess.run(
            ["afconvert", "-f", "WAVE", "-d", "LEI16", str(src_path), str(intermediate_wav)],
            capture_output=True,
            text=True,
            timeout=af_timeout,
        )
        if af_proc.returncode == 0 and intermediate_wav.is_file():
            cmd2, format_note = _build_ffmpeg_args(
                ffmpeg_bin,
                intermediate_wav,
                output_path,
                target_ext,
                bitrate,
                sample_rate,
                mono,
                preset_key=preset_key,
                with_progress=True,
            )
            returncode, stderr_text = _run_ffmpeg_with_progress(
                cmd2, job=job, total_duration=total_duration
            )
            intermediate_wav.unlink(missing_ok=True)

    if returncode != 0 or not output_path.is_file():
        err_tail = (stderr_text or "").strip().splitlines()
        reason = err_tail[-1] if err_tail else "FFmpeg 轉檔失敗"
        raise RuntimeError(f"語音處理失敗：{reason}")

    notes = [format_note] if format_note else [preset["label"]]
    if auto_promoted:
        notes.insert(0, auto_promoted)
    if mono and "單聲道" not in " ".join(notes):
        notes.append("單聲道語音最佳化")

    return {
        "output_path": output_path,
        "output_filename": output_filename,
        "engine_used": "FFmpeg (單執行緒低載加速模式)",
        "note": " · ".join(n for n in notes if n),
    }
