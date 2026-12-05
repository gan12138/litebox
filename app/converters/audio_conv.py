from __future__ import annotations

import math
import os
import re
import select
import shutil
import signal
import subprocess
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

from app.converters import AUDIO_OUTPUT_EXTS, find_ffmpeg, normalize_ext
from app.queue_manager import JobCancelledError, JobRecord
from app.runtime_config import runtime_config

AUDIO_PRESETS: dict[str, dict[str, Any]] = {
    "copy": {"bitrate": "192k", "sample_rate": 44100, "mono": False, "label": "無損剪輯／不重編碼（近零 CPU）"},
    "high": {"bitrate": "192k", "sample_rate": 44100, "mono": False, "label": "高音質 192k"},
    "balanced": {"bitrate": "128k", "sample_rate": 44100, "mono": False, "label": "均衡 128k"},
    "voice": {"bitrate": "64k", "sample_rate": 24000, "mono": True, "label": "語音壓縮 64k 單聲道"},
    "tiny": {"bitrate": "32k", "sample_rate": 16000, "mono": True, "label": "極致語音 32k 單聲道"},
}

ALLOWED_AUDIO_SPEEDS = (0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0)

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


def _clamp_sample_rate(raw_rate: Any, default: int = 44100) -> int:
    """安全驗證並限制音訊取樣率於 8000–48000 Hz 內，防止異常參數（含 NaN/Inf）造成 FFmpeg 失敗。"""
    if isinstance(raw_rate, bool) or raw_rate is None or str(raw_rate).strip() == "":
        return default
    try:
        fval = float(raw_rate)
        if not math.isfinite(fval):
            return default
        val = int(fval)
    except (TypeError, ValueError, OverflowError):
        return default
    if val <= 0:
        return default
    return max(8000, min(48000, val))


def _clamp_audio_speed(raw_speed: Any) -> float:
    if isinstance(raw_speed, bool):
        return 1.0
    try:
        val = float(raw_speed if raw_speed not in (None, "") else 1.0)
    except (TypeError, ValueError):
        return 1.0
    if not math.isfinite(val) or val < 0.5 or val > 2.0:
        raise ValueError("語音倍速僅支援 0.5x 至 2.0x 之間。")
    return round(val, 2)


def _clamp_audio_fade(raw_fade: Any) -> float:
    if isinstance(raw_fade, bool):
        return 0.0
    try:
        val = float(raw_fade if raw_fade not in (None, "") else 0.0)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(val) or val < 0.0 or val > 10.0:
        raise ValueError("音訊淡入淡出秒數須介於 0 至 10 秒之間。")
    return round(val, 2)


def _clamp_audio_gain_db(raw_gain: Any) -> float:
    if isinstance(raw_gain, bool):
        return 0.0
    try:
        val = float(raw_gain if raw_gain not in (None, "") else 0.0)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(val) or val < -20.0 or val > 20.0:
        raise ValueError("音量增益須介於 -20 dB 至 +20 dB 之間。")
    return round(val, 1)


def _sanitize_ffmpeg_reason(stderr_text: str) -> str:
    """萃取 FFmpeg 最後錯誤行並清除伺服器本機檔案路徑，避免洩漏暫存目錄資訊。"""
    err_tail = (stderr_text or "").strip().splitlines()
    raw = err_tail[-1] if err_tail else "FFmpeg 轉檔失敗"
    cleaned = re.sub(r"(?:/[\w.\-\u4e00-\u9fff]+)+", "<file>", raw)
    return cleaned[:240]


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
    trim_start: float | None = None,
    trim_end: float | None = None,
    audio_normalize: bool = False,
    audio_speed: float = 1.0,
    audio_fade: float = 0.0,
    audio_gain_db: float = 0.0,
    eff_duration: float | None = None,
    stream_copy: bool = False,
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

    if trim_start is not None and trim_start > 0:
        cmd += ["-ss", f"{trim_start:.3f}"]

    if trim_end is not None:
        dur = trim_end - (trim_start or 0.0)
        if dur <= 0:
            raise ValueError("剪輯結束時間必須大於開始時間。")
        # 置於 -i 前精準裁切輸入片段，搭配 atempo 0.5x/2x 倍速時不會截斷輸出
        cmd += ["-t", f"{dur:.3f}"]

    cmd += [
        "-i",
        str(src),
        "-vn",  # 僅處理音軌，忽略異常封面軌導致封裝失敗
    ]

    if stream_copy:
        cmd += ["-c:a", "copy"]
        if target_ext == "m4a":
            cmd += ["-movflags", "+faststart"]
        cmd.append(str(dst))
        return cmd, "無損串流剪輯（未重編碼，零音質損失且近零 CPU）"

    note = ""
    kbps = _parse_kbps(bitrate)

    af_filters: list[str] = []
    if audio_normalize:
        # 單次掃描動態響度均衡（較雙次 loudnorm 省 60% CPU，適合 1C1G）
        af_filters.append("dynaudnorm=f=150:g=15")
    if abs(audio_gain_db) >= 0.1:
        af_filters.append(f"volume={audio_gain_db:+.1f}dB")
    if abs(audio_speed - 1.0) >= 0.01:
        af_filters.append(f"atempo={audio_speed:.2f}")
    if audio_fade >= 0.1:
        af_filters.append(f"afade=t=in:st=0:d={audio_fade:.2f}")
        if eff_duration and eff_duration > audio_fade * 2.0 + 0.1:
            fade_out_st = max(0.0, eff_duration - audio_fade)
            af_filters.append(f"afade=t=out:st={fade_out_st:.2f}:d={audio_fade:.2f}")
    if af_filters:
        cmd += ["-af", ",".join(af_filters)]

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

    # 背景執行緒即時抽排 stderr 至 60 行有界環形緩衝區，杜絕 64 KB POSIX 管線滿載死鎖
    stderr_tail: deque[str] = deque(maxlen=60)

    def _drain_stderr() -> None:
        if proc.stderr is None:
            return
        try:
            for ln in proc.stderr:
                stderr_tail.append(ln.rstrip("\r\n")[:400])
        except Exception:
            pass

    stderr_thread = threading.Thread(target=_drain_stderr, name="ffmpeg-aud-stderr", daemon=True)
    stderr_thread.start()

    deadline = time.monotonic() + limit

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
        proc.wait(timeout=remaining)
        stderr_thread.join(timeout=2.0)
        return proc.returncode, "\n".join(stderr_tail)
    except subprocess.TimeoutExpired:
        _kill_proc_group(proc)
        try:
            proc.wait(timeout=5)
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
        for pipe in (getattr(proc, "stdout", None), getattr(proc, "stderr", None)):
            if pipe is not None:
                try:
                    pipe.close()
                except Exception:
                    pass
        stderr_thread.join(timeout=1.0)
        if job is not None:
            job.unregister_process(proc)


def process_audio(job: JobRecord) -> dict[str, Any]:
    from app.converters.video_conv import parse_timecode

    ffmpeg_bin = find_ffmpeg()
    if not ffmpeg_bin:
        raise RuntimeError("找不到 FFmpeg 執行檔，無法處理語音檔案。")

    opts = job.options or {}
    preset_key = str(opts.get("preset") or "balanced").lower()
    preset = AUDIO_PRESETS.get(preset_key, AUDIO_PRESETS["balanced"])

    bitrate = str(opts.get("bitrate") or preset["bitrate"]).strip()
    sample_rate = _clamp_sample_rate(opts.get("sample_rate"), int(preset["sample_rate"]))
    mono = bool(opts.get("mono")) if opts.get("mono") is not None else bool(preset["mono"])
    is_compress = job.action == "compress"

    trim_start = parse_timecode(opts.get("trim_start"))
    trim_end = parse_timecode(opts.get("trim_end"))
    if trim_end is not None and trim_end <= (trim_start or 0.0):
        raise ValueError("剪輯結束時間必須大於開始時間。")
    audio_normalize = bool(opts.get("audio_normalize", False))
    audio_speed = _clamp_audio_speed(opts.get("audio_speed"))
    audio_fade = _clamp_audio_fade(opts.get("audio_fade"))
    audio_gain_db = _clamp_audio_gain_db(opts.get("audio_gain_db"))

    source_ext = normalize_ext(job.source_ext)
    target_ext = normalize_ext(job.target_ext)
    auto_promoted = ""
    if target_ext not in AUDIO_OUTPUT_EXTS:
        if is_compress:
            auto_promoted = f"原 .{target_ext.upper()} 格式已改採高相容 .M4A 壓縮輸出"
            target_ext = "m4a"
        else:
            raise ValueError(f"不支援的目標語音格式：.{target_ext}")

    can_stream_copy = (
        preset_key == "copy"
        and not is_compress
        and target_ext == source_ext
        and not mono
        and not audio_normalize
        and abs(audio_speed - 1.0) < 0.01
        and audio_fade < 0.1
        and abs(audio_gain_db) < 0.1
    )

    stem = Path(job.original_filename).stem
    suffix_tag = "_compressed" if is_compress and target_ext == source_ext else ""
    output_filename = f"{stem}{suffix_tag}.{target_ext}"
    output_path = job.job_dir / output_filename

    src_path = job.input_path
    if output_path.resolve() == src_path.resolve():
        output_filename = f"{stem}_out.{target_ext}"
        output_path = job.job_dir / output_filename
    total_duration = _probe_audio_duration(ffmpeg_bin, src_path)
    eff_duration = total_duration
    if trim_start is not None or trim_end is not None:
        s0 = trim_start or 0.0
        if total_duration is not None and total_duration > 0:
            if s0 >= total_duration - 0.05:
                raise ValueError(
                    f"剪輯開始時間（{s0:.1f}s）已超出音檔總長度（{total_duration:.1f}s），請調整起始時間。"
                )
            if trim_end is not None and trim_end > total_duration:
                trim_end = total_duration
        e0 = trim_end if trim_end is not None else (total_duration or 0.0)
        if e0 > s0:
            eff_duration = e0 - s0
    if eff_duration and abs(audio_speed - 1.0) >= 0.01:
        eff_duration = eff_duration / audio_speed

    if eff_duration:
        job.progress_pct = 1
        job.progress_detail = f"音檔片段 {_format_hms(eff_duration)} · 準備處理"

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
        trim_start=trim_start,
        trim_end=trim_end,
        audio_normalize=audio_normalize,
        audio_speed=audio_speed,
        audio_fade=audio_fade,
        audio_gain_db=audio_gain_db,
        eff_duration=eff_duration,
        stream_copy=can_stream_copy,
    )
    returncode, stderr_text = _run_ffmpeg_with_progress(
        cmd, job=job, total_duration=eff_duration
    )

    # 若無損串流剪輯因封裝邊界失敗，自動無縫退回標準低載重編碼
    used_stream_copy = can_stream_copy and returncode == 0 and output_path.is_file() and output_path.stat().st_size > 0
    if can_stream_copy and not used_stream_copy:
        output_path.unlink(missing_ok=True)
        cmd_fb, format_note = _build_ffmpeg_args(
            ffmpeg_bin,
            src_path,
            output_path,
            target_ext,
            bitrate,
            sample_rate,
            mono,
            preset_key="high",
            with_progress=True,
            trim_start=trim_start,
            trim_end=trim_end,
            audio_normalize=audio_normalize,
            audio_speed=audio_speed,
            audio_fade=audio_fade,
            audio_gain_db=audio_gain_db,
            eff_duration=eff_duration,
            stream_copy=False,
        )
        returncode, stderr_text = _run_ffmpeg_with_progress(
            cmd_fb, job=job, total_duration=eff_duration
        )

    # 若在 macOS 上遇到極少見的 Apple 專屬編碼 CAF/M4A 導致 FFmpeg 無法直接解碼，自動嘗試 afconvert 中繼轉 WAV
    if returncode != 0 and shutil.which("afconvert"):
        if job.is_cancelled():
            raise JobCancelledError("任務已被使用者手動取消。")
        intermediate_wav = job.job_dir / "_afconvert_bridge.wav"
        af_timeout = _effective_audio_timeout()
        af_proc = subprocess.run(
            ["afconvert", "-f", "WAVE", "-d", "LEI16", str(src_path), str(intermediate_wav)],
            capture_output=True,
            text=True,
            timeout=af_timeout,
        )
        if af_proc.returncode == 0 and intermediate_wav.is_file():
            try:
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
                    trim_start=trim_start,
                    trim_end=trim_end,
                    audio_normalize=audio_normalize,
                    audio_speed=audio_speed,
                    audio_fade=audio_fade,
                    audio_gain_db=audio_gain_db,
                    eff_duration=eff_duration,
                    stream_copy=False,
                )
                returncode, stderr_text = _run_ffmpeg_with_progress(
                    cmd2, job=job, total_duration=eff_duration
                )
            finally:
                intermediate_wav.unlink(missing_ok=True)
        else:
            intermediate_wav.unlink(missing_ok=True)

    if returncode != 0 or not output_path.is_file() or output_path.stat().st_size == 0:
        low = (stderr_text or "").lower()
        if "invalid data found" in low or "moov atom not found" in low:
            raise ValueError("音訊檔案可能已損毀或格式不完整，無法解碼處理。")
        if "does not contain any stream" in low or "matches no streams" in low or "no audio" in low:
            raise ValueError("此檔案不含有效的音訊軌，無法轉換。")
        raise RuntimeError(f"語音處理失敗：{_sanitize_ffmpeg_reason(stderr_text)}")

    # 若為單純同格式壓縮（無剪輯／變速／增益／淡入淡出／響度調整）且輸出反大於原檔，自動保留原檔避免越壓越大
    no_audio_edits = (
        trim_start is None
        and trim_end is None
        and not audio_normalize
        and abs(audio_speed - 1.0) < 0.01
        and audio_fade < 0.1
        and abs(audio_gain_db) < 0.1
    )
    if (
        is_compress
        and no_audio_edits
        and target_ext == source_ext
        and output_path.stat().st_size >= src_path.stat().st_size
    ):
        shutil.copy2(src_path, output_path)
        return {
            "output_path": output_path,
            "output_filename": output_filename,
            "engine_used": "FFmpeg 智慧保底壓縮",
            "note": "此音訊已高度壓縮，自動保留最小原始版本",
        }

    notes = [format_note] if format_note else [preset["label"]]
    if auto_promoted:
        notes.insert(0, auto_promoted)
    if trim_start is not None or trim_end is not None:
        notes.append("已套用片段剪輯")
    if audio_normalize:
        notes.append("已套用響度均衡")
    if abs(audio_gain_db) >= 0.1:
        notes.append(f"音量調整 {audio_gain_db:+.1f} dB")
    if audio_fade >= 0.1:
        notes.append(f"前後 {audio_fade:g} 秒淡入淡出")
    if abs(audio_speed - 1.0) >= 0.01:
        notes.append(f"{audio_speed:g}x 倍速")
    if mono and not used_stream_copy and "單聲道" not in " ".join(notes):
        notes.append("單聲道語音最佳化")

    engine_label = (
        "FFmpeg 無損串流剪輯 (-c:a copy)"
        if used_stream_copy
        else "FFmpeg (單執行緒低載加速模式)"
    )

    return {
        "output_path": output_path,
        "output_filename": output_filename,
        "engine_used": engine_label,
        "note": " · ".join(n for n in notes if n),
    }
