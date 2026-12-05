"""專為 1C1G 低階 VPS 最佳化的影片轉換、壓縮、剪輯、GIF/WebP 動圖與音軌提取引擎。

核心省算力設計：
1. 無損極速換殼（Fast Remux `-c copy`）：當僅變更封裝（如 MOV → MP4、MKV → MP4、TS → MP4）
   且編碼相容時直接拷貝串流，幾乎 0% CPU、0.5 秒完成數十 MB 影片，相容性不足時自動無縫退回轉碼。
2. 影片抽音軌（`-vn`）：直接輸出 MP3 / M4A / Opus / WAV，耗時僅數秒。
3. 單執行緒低優先權轉碼（`-threads 1` + `os.nice(12)` + `veryfast`/`superfast`/`ultrafast`）：
   杜絕 1C1G VPS 被多執行緒 x264 拖死或 OOM，並嚴格輸出 `yuv420p` 與偶數解析度確保 iOS/Safari/Windows 100% 相容。
4. 即時進度回報與 0.5 秒內響應強制中止（非阻塞 `select` + `start_new_session` + `os.killpg`）。
"""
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
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.converters import VIDEO_OUTPUT_EXTS, find_ffmpeg, normalize_ext
from app.queue_manager import JobCancelledError, JobRecord
from app.runtime_config import runtime_config

VIDEO_AUDIO_EXTRACT_EXTS = ("mp3", "m4a", "opus", "wav")
VIDEO_ANIM_EXTS = ("gif", "webp")
VIDEO_POSTER_EXTS = ("jpg",)
VIDEO_CONTAINER_EXTS = ("mp4", "webm", "mov", "mkv")

VIDEO_PRESETS: dict[str, dict[str, Any]] = {
    "remux": {
        "label": "極速無損換殼（近零 CPU）",
        "crf": 24,
        "x264_preset": "veryfast",
        "max_height": 0,
        "audio_bitrate": "128k",
        "mono": False,
        "vp8_bitrate": "1200k",
        "gif_fps": 12,
        "gif_width": 480,
        "webp_q": 75,
    },
    "high": {
        "label": "高畫質 1080p（CRF 23）",
        "crf": 23,
        "x264_preset": "veryfast",
        "max_height": 1080,
        "audio_bitrate": "128k",
        "mono": False,
        "vp8_bitrate": "1600k",
        "gif_fps": 15,
        "gif_width": 640,
        "webp_q": 82,
    },
    "balanced": {
        "label": "均衡壓縮 720p（推薦）",
        "crf": 28,
        "x264_preset": "veryfast",
        "max_height": 720,
        "audio_bitrate": "96k",
        "mono": False,
        "vp8_bitrate": "900k",
        "gif_fps": 12,
        "gif_width": 480,
        "webp_q": 72,
    },
    "small": {
        "label": "輕量分享 480p（大幅瘦身）",
        "crf": 32,
        "x264_preset": "superfast",
        "max_height": 480,
        "audio_bitrate": "64k",
        "mono": True,
        "vp8_bitrate": "500k",
        "gif_fps": 10,
        "gif_width": 400,
        "webp_q": 60,
    },
    "tiny": {
        "label": "極致瘦身 360p（適合傳訊）",
        "crf": 35,
        "x264_preset": "ultrafast",
        "max_height": 360,
        "audio_bitrate": "48k",
        "mono": True,
        "vp8_bitrate": "320k",
        "gif_fps": 8,
        "gif_width": 320,
        "webp_q": 48,
    },
}

# 各目標封裝可直接無損 remux (`-c copy`) 的常見相容編碼白名單
_REMUX_COMPAT_VIDEO: dict[str, set[str]] = {
    "mp4": {"h264", "hevc", "mpeg4", "av1"},
    "mov": {"h264", "hevc", "mpeg4", "prores", "mjpeg"},
    "mkv": {"h264", "hevc", "vp8", "vp9", "av1", "mpeg4", "mpeg2video"},
    "webm": {"vp8", "vp9", "av1"},
}
_REMUX_COMPAT_AUDIO: dict[str, set[str]] = {
    "mp4": {"aac", "mp3", "alac", "opus"},
    "mov": {"aac", "mp3", "alac", "pcm_s16le", "pcm_s16be"},
    "mkv": {"aac", "mp3", "opus", "vorbis", "flac", "ac3", "pcm_s16le", "alac"},
    "webm": {"opus", "vorbis"},
}

_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_VIDEO_STREAM_RE = re.compile(r"Stream\s+#\d+:\d+.*Video:\s*([a-zA-Z0-9_]+)(?:.*?,\s*(\d{2,5})x(\d{2,5}))?")
_AUDIO_STREAM_RE = re.compile(r"Stream\s+#\d+:\d+.*Audio:\s*([a-zA-Z0-9_]+)")
_TIMECODE_RE = re.compile(r"^(?:(\d{1,2}):)?(?:(\d{1,2}):)?(\d+(?:\.\d+)?)$")

MAX_GIF_DURATION_SECONDS = 60.0


@dataclass
class VideoProbe:
    duration: float | None = None
    video_codec: str = ""
    audio_codec: str = ""
    width: int = 0
    height: int = 0
    has_video: bool = False
    has_audio: bool = False


def _lower_priority_video() -> None:
    try:
        os.nice(12)
    except OSError:
        pass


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


def _effective_video_timeout() -> int:
    total = int(getattr(runtime_config.get(), "job_timeout_seconds", 600) or 600)
    return max(60, total - 10)


def _format_hms(seconds: float) -> str:
    s = max(0, int(seconds))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    if h > 0:
        return f"{h}:{m:02d}:{sec:02d}"
    return f"{m:02d}:{sec:02d}"


def parse_timecode(raw: Any) -> float | None:
    """解析使用者輸入的剪輯時間戳（秒數或 MM:SS / HH:MM:SS），支援字串與數值，無效時拋出 ValueError。"""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        if not math.isfinite(float(raw)):
            raise ValueError("剪輯時間必須為有效數字。")
        text = str(raw).strip()
    else:
        text = str(raw).strip()
    if not text:
        return None
    m = _TIMECODE_RE.match(text)
    if not m:
        raise ValueError(f"剪輯時間格式無效「{text}」，請使用秒數（如 12.5）或 MM:SS（如 01:30）。")
    g1, g2, g3 = m.groups()
    if g1 is not None and g2 is not None:
        sec = int(g1) * 3600 + int(g2) * 60 + float(g3)
    elif g1 is not None:
        sec = int(g1) * 60 + float(g3)
    else:
        sec = float(g3)
    if not math.isfinite(sec) or sec < 0 or sec > 86400:
        raise ValueError("剪輯時間必須介於 0 秒與 24 小時之間。")
    return sec


def probe_video_info(ffmpeg_bin: str, src: Path) -> VideoProbe:
    """零額外依賴解析影片長度、解析度與音視訊編碼，優先用 ffmpeg -i 表頭（單次行程毫秒級）。"""
    info = VideoProbe()
    try:
        proc = subprocess.run(
            [ffmpeg_bin, "-hide_banner", "-i", str(src)],
            capture_output=True,
            text=True,
            timeout=12,
        )
        stderr = proc.stderr or ""
        m_dur = _DURATION_RE.search(stderr)
        if m_dur:
            dur = int(m_dur.group(1)) * 3600 + int(m_dur.group(2)) * 60 + float(m_dur.group(3))
            if dur > 0:
                info.duration = dur
        m_vid = _VIDEO_STREAM_RE.search(stderr)
        if m_vid:
            info.has_video = True
            info.video_codec = m_vid.group(1).lower()
            if m_vid.group(2) and m_vid.group(3):
                info.width = int(m_vid.group(2))
                info.height = int(m_vid.group(3))
        m_aud = _AUDIO_STREAM_RE.search(stderr)
        if m_aud:
            info.has_audio = True
            info.audio_codec = m_aud.group(1).lower()
    except Exception:
        pass
    return info


def can_fast_remux(
    probe: VideoProbe,
    target_ext: str,
    *,
    is_compress: bool,
    preset_key: str,
    max_height: int,
    video_fps: int,
    video_rotate: int = 0,
    video_speed: float = 1.0,
    target_size_mb: float = 0.0,
    video_aspect: str = "",
    video_flip: str = "",
) -> bool:
    """判斷是否可直接走無損串流拷貝（`-c copy`），在 1C1G VPS 上節省 98% 以上 CPU。"""
    if target_ext not in VIDEO_CONTAINER_EXTS:
        return False
    if is_compress or max_height > 0 or video_fps > 0:
        return False
    if video_rotate != 0 or abs(video_speed - 1.0) >= 0.01 or target_size_mb > 0 or bool(video_aspect) or bool(video_flip):
        return False
    if preset_key != "remux":
        return False
    if not probe.has_video:
        return False
    if probe.video_codec not in _REMUX_COMPAT_VIDEO.get(target_ext, set()):
        return False
    if probe.has_audio and probe.audio_codec and probe.audio_codec not in _REMUX_COMPAT_AUDIO.get(target_ext, set()):
        return False
    return True


VIDEO_ASPECT_RATIOS: dict[str, tuple[int, int]] = {
    "9:16": (9, 16),
    "1:1": (1, 1),
    "16:9": (16, 9),
    "4:3": (4, 3),
}


def _clamp_video_aspect(raw: Any) -> str:
    val = str(raw or "").strip()
    if not val:
        return ""
    if val not in VIDEO_ASPECT_RATIOS:
        raise ValueError("影片畫面比例裁切僅支援 9:16、1:1、16:9 或 4:3。")
    return val


def _aspect_crop_filter(video_aspect: str) -> str:
    if not video_aspect or video_aspect not in VIDEO_ASPECT_RATIOS:
        return ""
    aw, ah = VIDEO_ASPECT_RATIOS[video_aspect]
    return f"crop='trunc(min(iw,ih*{aw}/{ah})/2)*2':'trunc(min(ih,iw*{ah}/{aw})/2)*2'"


def _clamp_video_flip(raw: Any) -> str:
    val = str(raw or "").strip().lower()
    if not val:
        return ""
    if val not in ("hflip", "vflip"):
        raise ValueError("影片翻轉僅支援左右鏡像（hflip）或上下翻轉（vflip）。")
    return val


def _safe_nonneg_int(raw: Any, *, max_val: int) -> int:
    if raw is None or isinstance(raw, bool) or str(raw).strip() == "":
        return 0
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return 0
    if not math.isfinite(val):
        return 0
    return max(0, min(max_val, int(val)))


def _clamp_video_rotate(raw: Any) -> int:
    if raw is None or isinstance(raw, bool) or str(raw).strip() == "":
        return 0
    try:
        fval = float(raw)
        if not math.isfinite(fval):
            raise ValueError("影片旋轉角度僅支援 0°、90°、180° 或 270°。")
        val = int(fval)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("影片旋轉角度僅支援 0°、90°、180° 或 270°。")
    deg = val % 360
    if deg not in (0, 90, 180, 270):
        raise ValueError("影片旋轉角度僅支援 0°、90°、180° 或 270°。")
    return deg


def _clamp_video_speed(raw: Any) -> float:
    if isinstance(raw, bool):
        return 1.0
    try:
        val = float(raw if raw not in (None, "") else 1.0)
    except (TypeError, ValueError):
        return 1.0
    if not math.isfinite(val) or val < 0.5 or val > 2.0:
        raise ValueError("影片倍速僅支援 0.5x 至 2.0x 之間。")
    return round(val, 2)


def _clamp_target_size_mb(raw: Any) -> float:
    if isinstance(raw, bool):
        return 0.0
    try:
        val = float(raw if raw not in (None, "") else 0.0)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(val):
        raise ValueError("目標檔案大小僅支援 0.5 MB 至 500 MB。")
    if val <= 0:
        return 0.0
    if val < 0.5 or val > 500.0:
        raise ValueError("目標檔案大小僅支援 0.5 MB 至 500 MB。")
    return round(val, 2)


def _sanitize_video_ffmpeg_reason(stderr_text: str) -> str:
    """萃取 FFmpeg 最後錯誤行並遮蔽伺服器本機路徑，防止暫存目錄結構外洩。"""
    err_tail = (stderr_text or "").strip().splitlines()
    raw = err_tail[-1] if err_tail else "FFmpeg 影片處理失敗"
    cleaned = re.sub(r"(?:/[\w.\-\u4e00-\u9fff]+)+", "<file>", raw)
    return cleaned[:240]


def _compute_target_bitrate_kbps(
    target_size_mb: float,
    eff_duration: float,
    *,
    mute_video: bool,
    default_audio_kbps: int,
) -> tuple[int, int, bool]:
    """依目標 MB 與有效片長計算單通 VBV 視訊與音訊碼率，回傳 (video_kbps, audio_kbps, force_mono)。"""
    safe_dur = max(1.0, float(eff_duration))
    # 預留 7% 給封裝表頭與 VBV 波動，確保最終檔案幾乎不超過目標大小
    total_kbps = int((target_size_mb * 1024 * 1024 * 8 * 0.93) / (safe_dur * 1000))
    if mute_video:
        audio_kbps = 0
        force_mono = False
    elif total_kbps < 260:
        audio_kbps = 32
        force_mono = True
    elif total_kbps < 650:
        audio_kbps = 64
        force_mono = True
    else:
        audio_kbps = min(default_audio_kbps, 128)
        force_mono = False
    video_kbps = max(80, min(6000, total_kbps - audio_kbps))
    return video_kbps, audio_kbps, force_mono


def _run_ffmpeg_video(
    cmd: list[str],
    *,
    job: JobRecord | None = None,
    expected_duration: float | None = None,
    timeout: int | None = None,
) -> tuple[int, str]:
    if job and job.is_cancelled():
        raise JobCancelledError("任務已手動中止。")

    limit = _effective_video_timeout() if timeout is None else max(30, int(timeout))
    popen_kwargs: dict[str, Any] = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "bufsize": 1,
    }
    if os.name == "posix":
        popen_kwargs["start_new_session"] = True
        popen_kwargs["preexec_fn"] = _lower_priority_video

    proc = subprocess.Popen(cmd, **popen_kwargs)
    if job is not None:
        job.register_process(proc)

    # 獨立背景執行緒即時抽排 stderr 至 60 行有界環形緩衝區，徹底杜絕 64 KB POSIX 管線滿載死鎖與記憶體膨脹
    stderr_tail: deque[str] = deque(maxlen=60)

    def _drain_stderr() -> None:
        if proc.stderr is None:
            return
        try:
            for ln in proc.stderr:
                stderr_tail.append(ln.rstrip("\r\n")[:400])
        except Exception:
            pass

    stderr_thread = threading.Thread(target=_drain_stderr, name="ffmpeg-vid-stderr", daemon=True)
    stderr_thread.start()

    deadline = time.monotonic() + limit
    last_speed = ""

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
                    f"影片處理超過 {limit} 秒逾時中止，建議改選「輕量分享 480p / 極致瘦身 360p」或先設定剪輯片段。"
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
            if key == "speed" and val and val != "N/A":
                last_speed = val.strip()
            elif key in ("out_time_us", "out_time_ms"):
                try:
                    cur_sec = int(val) / 1_000_000.0
                    if cur_sec >= 0:
                        speed_txt = f"（{last_speed}）" if last_speed else ""
                        if expected_duration and expected_duration > 0:
                            pct = min(99, max(1, int((cur_sec / expected_duration) * 100)))
                            job.progress_pct = pct
                            job.progress_detail = f"已處理 {_format_hms(cur_sec)} / {_format_hms(expected_duration)}{speed_txt}"
                        else:
                            job.progress_detail = f"已處理 {_format_hms(cur_sec)}{speed_txt}"
                except ValueError:
                    pass
            elif key == "progress" and val == "end" and expected_duration:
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
            f"影片處理超過 {limit} 秒仍未完成，可請管理員調整逾時秒數或選用更輕量的壓縮等級。"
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


def _trim_args(trim_start: float | None, trim_end: float | None) -> tuple[list[str], list[str]]:
    """將起點與輸入段長皆置於 `-i` 前實現毫秒級定位與精準輸入裁切（搭配 0.5x/2x 倍速不腰斬輸出）。"""
    pre_input: list[str] = []
    if trim_start is not None and trim_start > 0:
        pre_input += ["-ss", f"{trim_start:.3f}"]
    if trim_end is not None:
        dur = trim_end - (trim_start or 0.0)
        if dur <= 0:
            raise ValueError("剪輯結束時間必須大於開始時間。")
        pre_input += ["-t", f"{dur:.3f}"]
    return pre_input, []


def build_video_ffmpeg_cmd(
    ffmpeg_bin: str,
    src: Path,
    dst: Path,
    target_ext: str,
    *,
    preset_key: str = "balanced",
    max_height: int = 0,
    video_fps: int = 0,
    mute_video: bool = False,
    trim_start: float | None = None,
    trim_end: float | None = None,
    remux: bool = False,
    video_rotate: int = 0,
    video_speed: float = 1.0,
    target_size_mb: float = 0.0,
    eff_duration: float | None = None,
    has_audio: bool = True,
    audio_codec: str = "",
    audio_stream_copy: bool = False,
    video_aspect: str = "",
    video_flip: str = "",
) -> tuple[list[str], str, str]:
    """建構 1C1G 低載最佳化 FFmpeg 命令列，回傳 `(cmd, engine_label, note)`。"""
    preset = VIDEO_PRESETS.get(preset_key, VIDEO_PRESETS["balanced"])
    pre_trim, post_trim = _trim_args(trim_start, trim_end)

    cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-threads",
        "1",
        "-nostats",
        "-progress",
        "pipe:1",
    ]
    cmd += pre_trim + ["-i", str(src)] + post_trim

    rot_filter = ""
    if video_rotate == 90:
        rot_filter = "transpose=1"
    elif video_rotate == 180:
        rot_filter = "hflip,vflip"
    elif video_rotate == 270:
        rot_filter = "transpose=2"
    flip_filter = video_flip if video_flip in ("hflip", "vflip") else ""
    crop_filter = _aspect_crop_filter(video_aspect)

    # 1. 影片抽音軌（同編碼支援無損 -c:a copy 近 0% CPU；其餘低載轉碼）
    if target_ext in VIDEO_AUDIO_EXTRACT_EXTS:
        cmd += ["-vn", "-map", "0:a:0"]
        if audio_stream_copy and abs(video_speed - 1.0) < 0.01 and not preset["mono"]:
            cmd += ["-c:a", "copy"]
            if target_ext == "m4a":
                cmd += ["-movflags", "+faststart"]
            cmd.append(str(dst))
            return (
                cmd,
                "FFmpeg 無損直抽音軌 (-c:a copy · 近 0% CPU)",
                f"已無損直接抽出 .{target_ext.upper()} 原生音軌（未重編碼，零音質損耗）",
            )
        if abs(video_speed - 1.0) >= 0.01:
            cmd += ["-af", f"atempo={video_speed:.2f}"]
        if preset["mono"]:
            cmd += ["-ac", "1"]
        if target_ext == "mp3":
            cmd += ["-c:a", "libmp3lame", "-b:a", preset["audio_bitrate"], "-compression_level", "7"]
        elif target_ext == "m4a":
            cmd += ["-c:a", "aac", "-b:a", preset["audio_bitrate"], "-movflags", "+faststart"]
        elif target_ext == "opus":
            cmd += ["-ar", "48000", "-c:a", "libopus", "-b:a", preset["audio_bitrate"], "-compression_level", "5"]
        elif target_ext == "wav":
            cmd += ["-c:a", "pcm_s16le"]
        cmd.append(str(dst))
        note = f"已自影片提取 .{target_ext.upper()} 音訊"
        if abs(video_speed - 1.0) >= 0.01:
            note += f" · {video_speed:g}x 倍速"
        return cmd, "FFmpeg 音軌極速提取（近零 CPU）", note

    # 1.5 影片分鏡九宮格縮圖海報（.JPG，單次掃描極省 CPU）
    if target_ext in VIDEO_POSTER_EXTS:
        dur = eff_duration if (eff_duration and eff_duration > 0) else 9.0
        vf_chain: list[str] = []
        if rot_filter:
            vf_chain.append(rot_filter)
        if flip_filter:
            vf_chain.append(flip_filter)
        if crop_filter:
            vf_chain.append(crop_filter)
        if dur >= 1.8:
            # 均勻抽取約 9 張畫面並拼成 3x3 分鏡海報（每格寬 400px，總寬 1200px）
            sample_fps = max(0.02, min(5.0, 9.0 / dur))
            vf_chain.append(f"fps={sample_fps:.4f}")
            vf_chain.append("scale=400:-2:flags=lanczos")
            vf_chain.append("tile=3x3:padding=6:margin=8:color=0x111827")
            poster_note = "3×3 影片分鏡縮圖海報（1200px 寬）"
        else:
            vf_chain.append("scale='min(1280,iw)':-2:flags=lanczos")
            poster_note = "影片高清封面截圖（片長過短自動取首幀）"
        cmd += ["-an", "-vf", ",".join(vf_chain), "-frames:v", "1", "-q:v", "3", str(dst)]
        return cmd, "FFmpeg 影片分鏡縮圖引擎（低載）", poster_note

    # 2. 無損極速換殼（Stream Copy）
    if remux and target_ext in VIDEO_CONTAINER_EXTS:
        cmd += ["-map", "0:v:0", "-c:v", "copy"]
        if mute_video:
            cmd += ["-an"]
        else:
            cmd += ["-map", "0:a?", "-c:a", "copy"]
        if target_ext in ("mp4", "mov"):
            cmd += ["-movflags", "+faststart"]
        cmd.append(str(dst))
        note = "無損串流換殼（未重新編碼，零畫質損失且近零 CPU）"
        if mute_video:
            note += " · 已移除音軌"
        return cmd, "FFmpeg 極速無損換殼 (-c copy)", note

    # 3. 動態 GIF（雙通道自適應調色盤，畫質遠勝預設轉換）
    if target_ext == "gif":
        fps = max(5, min(20, video_fps if video_fps > 0 else int(preset["gif_fps"])))
        width = max(160, min(800, max_height if max_height > 0 else int(preset["gif_width"])))
        pre_vf: list[str] = []
        if abs(video_speed - 1.0) >= 0.01:
            pre_vf.append(f"setpts=PTS/{video_speed:.3f}")
        if rot_filter:
            pre_vf.append(rot_filter)
        if flip_filter:
            pre_vf.append(flip_filter)
        if crop_filter:
            pre_vf.append(crop_filter)
        pre_vf.append(f"fps={fps}")
        # 雙向限縮寬高（防超窄長直片在 palettegen 撐爆 1C1G RAM），並保持偶數像素
        max_gif_h = min(960, int(width * 1.5))
        pre_vf.append(f"scale='min({width},iw)':'min({max_gif_h},ih)':force_original_aspect_ratio=decrease:flags=lanczos")
        vf = (
            ",".join(pre_vf)
            + ",split[s0][s1];[s0]palettegen=max_colors=128:stats_mode=diff[p];"
            "[s1][p]paletteuse=dither=bayer:bayer_scale=3"
        )
        cmd += ["-an", "-vf", vf, "-loop", "0", str(dst)]
        note = f"動態 GIF（{fps} fps · 寬度 ≤ {width}px）"
        if abs(video_speed - 1.0) >= 0.01:
            note += f" · {video_speed:g}x 倍速"
        return cmd, "FFmpeg 智慧調色盤 GIF 引擎", note

    # 4. 動態 WebP（體積通常較 GIF 減少 60–80%）
    if target_ext == "webp":
        fps = max(5, min(24, video_fps if video_fps > 0 else int(preset["gif_fps"])))
        width = max(160, min(960, max_height if max_height > 0 else int(preset["gif_width"])))
        pre_vf = []
        if abs(video_speed - 1.0) >= 0.01:
            pre_vf.append(f"setpts=PTS/{video_speed:.3f}")
        if rot_filter:
            pre_vf.append(rot_filter)
        if flip_filter:
            pre_vf.append(flip_filter)
        if crop_filter:
            pre_vf.append(crop_filter)
        pre_vf.append(f"fps={fps}")
        max_webp_h = min(1080, int(width * 1.5))
        pre_vf.append(
            f"scale='min({width},iw)':'min({max_webp_h},ih)':force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos"
        )
        vf = ",".join(pre_vf)
        cmd += [
            "-an",
            "-vf",
            vf,
            "-c:v",
            "libwebp_anim",
            "-loop",
            "0",
            "-compression_level",
            "4",
            "-q:v",
            str(preset["webp_q"]),
            str(dst),
        ]
        note = f"動態 WebP（{fps} fps · 寬度 ≤ {width}px）"
        if abs(video_speed - 1.0) >= 0.01:
            note += f" · {video_speed:g}x 倍速"
        return cmd, "FFmpeg 動態 WebP 引擎", note

    # 5. 標準影片轉碼／壓縮（MP4 / MOV / MKV / WebM）
    eff_max_h = max_height if max_height > 0 else int(preset["max_height"])
    target_v_kbps = 0
    default_aud_kbps = int(str(preset["audio_bitrate"]).rstrip("k") or 96)
    eff_aud_kbps = default_aud_kbps
    eff_mono = bool(preset["mono"])
    eff_mute = mute_video or (not has_audio)
    if target_size_mb > 0 and eff_duration and eff_duration > 0:
        target_v_kbps, eff_aud_kbps, force_mono = _compute_target_bitrate_kbps(
            target_size_mb, eff_duration, mute_video=eff_mute, default_audio_kbps=default_aud_kbps
        )
        eff_mono = eff_mono or force_mono
        # 碼率很低時自動適配解析度以維持清晰不馬賽克
        if max_height == 0:
            if target_v_kbps < 260:
                eff_max_h = min(eff_max_h or 360, 360)
            elif target_v_kbps < 520:
                eff_max_h = min(eff_max_h or 480, 480)

    vf_parts: list[str] = []
    if abs(video_speed - 1.0) >= 0.01:
        vf_parts.append(f"setpts=PTS/{video_speed:.3f}")
    if rot_filter:
        vf_parts.append(rot_filter)
    if flip_filter:
        vf_parts.append(flip_filter)
    if crop_filter:
        vf_parts.append(crop_filter)
    if eff_max_h > 0:
        # 雙向限縮（防止 4096×600 超寬全景片於 1C1G 撐爆 x264 記憶體）並強制偶數像素
        eff_max_w = max(1920, eff_max_h * 2) if eff_max_h >= 1080 else 1920
        vf_parts.append(
            f"scale='min({eff_max_w},iw)':'min({eff_max_h},ih)':force_original_aspect_ratio=decrease:force_divisible_by=2"
        )
    else:
        vf_parts.append("scale='min(1920,iw)':'min(1920,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2")

    eff_fps = video_fps if video_fps > 0 else (24 if preset_key == "tiny" else 0)
    if eff_fps > 0:
        vf_parts.append(f"fps={max(10, min(60, eff_fps))}")

    cmd += ["-map", "0:v:0"]
    if not mute_video:
        cmd += ["-map", "0:a:0?"]
    cmd += ["-vf", ",".join(vf_parts), "-max_muxing_queue_size", "512"]

    if not eff_mute and abs(video_speed - 1.0) >= 0.01:
        cmd += ["-af", f"atempo={video_speed:.2f}"]

    note_parts: list[str] = [f"目標 ≤ {target_size_mb:g} MB（VBV {target_v_kbps}k）" if target_v_kbps > 0 else preset["label"]]
    if target_ext in ("mp4", "mov", "mkv"):
        cmd += [
            "-c:v",
            "libx264",
            "-preset",
            preset["x264_preset"],
        ]
        if target_v_kbps > 0:
            cmd += [
                "-b:v",
                f"{target_v_kbps}k",
                "-maxrate",
                f"{int(target_v_kbps * 1.25)}k",
                "-bufsize",
                f"{int(target_v_kbps * 2)}k",
            ]
        else:
            cmd += ["-crf", str(preset["crf"])]
        cmd += ["-pix_fmt", "yuv420p"]
        if mute_video:
            cmd += ["-an"]
            note_parts.append("已靜音")
        else:
            cmd += ["-c:a", "aac", "-b:a", f"{eff_aud_kbps}k"]
            if eff_mono:
                cmd += ["-ac", "1"]
        if target_ext in ("mp4", "mov"):
            cmd += ["-movflags", "+faststart"]
    elif target_ext == "webm":
        # 1C1G 採用 VP8 realtime 模式（比 VP9 快近 10 倍，不拖垮單核 CPU）
        vp8_br = f"{target_v_kbps}k" if target_v_kbps > 0 else preset["vp8_bitrate"]
        cmd += [
            "-c:v",
            "libvpx",
            "-b:v",
            vp8_br,
            "-deadline",
            "realtime",
            "-cpu-used",
            "6",
            "-pix_fmt",
            "yuv420p",
        ]
        if target_v_kbps > 0:
            cmd += ["-maxrate", f"{int(target_v_kbps * 1.25)}k", "-bufsize", f"{int(target_v_kbps * 2)}k"]
        else:
            cmd += ["-crf", str(preset["crf"])]
        if mute_video:
            cmd += ["-an"]
            note_parts.append("已靜音")
        else:
            cmd += ["-ar", "48000", "-c:a", "libopus", "-b:a", f"{eff_aud_kbps}k", "-compression_level", "5"]
            if eff_mono:
                cmd += ["-ac", "1"]
    else:
        raise ValueError(f"不支援的目標影片格式：.{target_ext}")

    if eff_max_h > 0:
        note_parts.append(f"高度 ≤ {eff_max_h}p")
    if video_rotate != 0:
        note_parts.append(f"順時針旋轉 {video_rotate}°")
    if flip_filter:
        note_parts.append("左右鏡像翻轉" if flip_filter == "hflip" else "上下垂直翻轉")
    if video_aspect:
        note_parts.append(f"置中裁切 {video_aspect}")
    if abs(video_speed - 1.0) >= 0.01:
        note_parts.append(f"{video_speed:g}x 倍速")
    if trim_start is not None or trim_end is not None:
        note_parts.append("已套用片段剪輯")

    cmd.append(str(dst))
    return cmd, f"FFmpeg 單核低載編碼 ({preset['x264_preset']})", " · ".join(note_parts)


def process_video(job: JobRecord) -> dict[str, Any]:
    ffmpeg_bin = find_ffmpeg()
    if not ffmpeg_bin:
        raise RuntimeError("找不到 FFmpeg 執行檔，無法處理影片檔案。")

    opts = job.options or {}
    preset_key = str(opts.get("preset") or "balanced").lower()
    if preset_key not in VIDEO_PRESETS:
        preset_key = "balanced"

    is_compress = job.action == "compress"
    target_ext = normalize_ext(job.target_ext)
    auto_promoted_note = ""
    if target_ext not in VIDEO_OUTPUT_EXTS:
        if is_compress:
            auto_promoted_note = f"原 .{target_ext.upper()} 封裝已自動改採高相容 .MP4 壓縮輸出"
            target_ext = "mp4"
        else:
            raise ValueError(f"不支援的目標影片格式：.{target_ext}")

    if is_compress and preset_key == "remux":
        preset_key = "balanced"

    max_height = _safe_nonneg_int(opts.get("max_height"), max_val=2160)
    video_fps = _safe_nonneg_int(opts.get("video_fps"), max_val=60)
    mute_video = bool(opts.get("mute_video", False))
    video_rotate = _clamp_video_rotate(opts.get("video_rotate"))
    video_speed = _clamp_video_speed(opts.get("video_speed"))
    target_size_mb = _clamp_target_size_mb(opts.get("target_size_mb"))
    video_aspect = _clamp_video_aspect(opts.get("video_aspect"))
    video_flip = _clamp_video_flip(opts.get("video_flip"))
    trim_start = parse_timecode(opts.get("trim_start"))
    trim_end = parse_timecode(opts.get("trim_end"))

    src_path = job.input_path
    probe = probe_video_info(ffmpeg_bin, src_path)

    # 計算實際輸出片段預估時長，作為 1C1G 保護、目標碼率與進度條依據
    eff_duration = probe.duration
    if trim_start is not None or trim_end is not None:
        start_s = trim_start or 0.0
        if trim_end is not None and trim_end <= start_s:
            raise ValueError("剪輯結束時間必須大於開始時間。")
        if probe.duration is not None and probe.duration > 0:
            if start_s >= probe.duration - 0.05:
                raise ValueError(
                    f"剪輯開始時間（{start_s:.1f}s）已超出影片總長度（{probe.duration:.1f}s），請調整起始時間。"
                )
            if trim_end is not None and trim_end > probe.duration:
                trim_end = probe.duration
        end_s = trim_end if trim_end is not None else (probe.duration or 0.0)
        if end_s > start_s:
            eff_duration = end_s - start_s
    out_duration = (eff_duration / video_speed) if (eff_duration and abs(video_speed - 1.0) >= 0.01) else eff_duration

    # 若來源本身是純音訊容器（如瀏覽器錄製的純音訊 .webm），僅允許音訊輸出
    if not probe.has_video and target_ext not in VIDEO_AUDIO_EXTRACT_EXTS:
        if probe.has_audio:
            raise ValueError("此檔案僅包含音軌、沒有視訊畫面，請改選輸出 MP3 / M4A / Opus / WAV。")

    if target_ext in VIDEO_AUDIO_EXTRACT_EXTS and probe.has_video and not probe.has_audio:
        raise ValueError("此影片不含音軌（無聲影片），無法提取音訊檔案。")

    # 1C1G 時長安全守衛：重轉碼限制於 video_max_duration_seconds（無損換殼、抽音軌與分鏡縮圖放寬至 3600 秒）
    rt = runtime_config.get()
    max_transcode_dur = int(getattr(rt, "video_max_duration_seconds", 600) or 600)
    use_remux = can_fast_remux(
        probe,
        target_ext,
        is_compress=is_compress,
        preset_key=preset_key,
        max_height=max_height,
        video_fps=video_fps,
        video_rotate=video_rotate,
        video_speed=video_speed,
        target_size_mb=target_size_mb,
        video_aspect=video_aspect,
        video_flip=video_flip,
    )
    is_light_op = use_remux or (target_ext in VIDEO_AUDIO_EXTRACT_EXTS) or (target_ext in VIDEO_POSTER_EXTS)

    if eff_duration is not None:
        if target_ext in VIDEO_ANIM_EXTS and eff_duration > MAX_GIF_DURATION_SECONDS:
            raise ValueError(
                f"轉出動態 {target_ext.upper()} 片段長度上限為 {int(MAX_GIF_DURATION_SECONDS)} 秒"
                f"（目前為 {int(eff_duration)} 秒），請填入開始／結束剪輯時間後再轉換。"
            )
        dur_cap = 3600 if is_light_op else max_transcode_dur
        if eff_duration > dur_cap:
            raise ValueError(
                f"為保護 1C1G 伺服器效能，影片重編碼單次長度上限為 {dur_cap} 秒"
                f"（目前片段約 {int(eff_duration)} 秒）；可使用「剪輯片段」、改選「極速無損換殼」或請管理員調整上限。"
            )
        job.progress_pct = 1
        job.progress_detail = f"影片片長 {_format_hms(out_duration or eff_duration)} · 準備處理"

    stem = Path(job.original_filename).stem
    suffix_tag = (
        "_storyboard"
        if target_ext in VIDEO_POSTER_EXTS
        else ("_compressed" if is_compress and target_ext == normalize_ext(job.source_ext) else "")
    )
    output_filename = f"{stem}{suffix_tag}.{target_ext}"
    output_path = job.job_dir / output_filename
    if output_path.resolve() == src_path.resolve():
        output_filename = f"{stem}_out.{target_ext}"
        output_path = job.job_dir / output_filename

    _EXTRACT_COPY_CODEC = {"m4a": "aac", "mp3": "mp3", "opus": "opus"}
    use_audio_copy = (
        target_ext in _EXTRACT_COPY_CODEC
        and probe.has_audio
        and probe.audio_codec == _EXTRACT_COPY_CODEC[target_ext]
        and abs(video_speed - 1.0) < 0.01
        and not VIDEO_PRESETS.get(preset_key, VIDEO_PRESETS["balanced"])["mono"]
    )

    cmd, engine_used, note = build_video_ffmpeg_cmd(
        ffmpeg_bin,
        src_path,
        output_path,
        target_ext,
        preset_key=preset_key,
        max_height=max_height,
        video_fps=video_fps,
        mute_video=mute_video,
        trim_start=trim_start,
        trim_end=trim_end,
        remux=use_remux,
        video_rotate=video_rotate,
        video_speed=video_speed,
        target_size_mb=target_size_mb,
        eff_duration=out_duration or eff_duration,
        has_audio=probe.has_audio,
        audio_codec=probe.audio_codec,
        audio_stream_copy=use_audio_copy,
        video_aspect=video_aspect,
        video_flip=video_flip,
    )
    returncode, stderr_text = _run_ffmpeg_video(cmd, job=job, expected_duration=out_duration or eff_duration)

    # 若快速無損換殼或音軌直抽因罕見封裝參數失敗，自動無縫退回 1C1G 低載重新編碼
    if (returncode != 0 or not output_path.is_file() or output_path.stat().st_size == 0) and (use_remux or use_audio_copy):
        if job.is_cancelled():
            raise JobCancelledError("任務已手動中止。")
        output_path.unlink(missing_ok=True)
        cmd2, engine_used, note = build_video_ffmpeg_cmd(
            ffmpeg_bin,
            src_path,
            output_path,
            target_ext,
            preset_key="balanced" if use_remux else preset_key,
            max_height=max_height,
            video_fps=video_fps,
            mute_video=mute_video,
            trim_start=trim_start,
            trim_end=trim_end,
            remux=False,
            video_rotate=video_rotate,
            video_speed=video_speed,
            target_size_mb=target_size_mb,
            eff_duration=out_duration or eff_duration,
            has_audio=probe.has_audio,
            audio_codec=probe.audio_codec,
            audio_stream_copy=False,
            video_aspect=video_aspect,
            video_flip=video_flip,
        )
        note = f"封裝編碼不相容已自動轉碼 · {note}"
        returncode, stderr_text = _run_ffmpeg_video(cmd2, job=job, expected_duration=out_duration or eff_duration)

    if returncode != 0 or not output_path.is_file() or output_path.stat().st_size == 0:
        low = (stderr_text or "").lower()
        if "moov atom not found" in low or "invalid data found" in low:
            raise ValueError("影片檔案可能已損毀、未完成錄製或格式不完整，無法解碼處理。")
        if "does not contain any stream" in low or "matches no streams" in low:
            raise ValueError("此影片不含對應的視訊或音訊軌，無法完成轉換。")
        raise RuntimeError(f"影片處理失敗：{_sanitize_video_ffmpeg_reason(stderr_text)}")

    # 若為單純同格式壓縮（未剪輯、未靜音、未改解析度／旋轉／倍速）且壓縮後反大於原檔，自動保留原檔避免越壓越大
    no_structural_edit = (
        trim_start is None
        and trim_end is None
        and not mute_video
        and max_height == 0
        and video_fps == 0
        and video_rotate == 0
        and not video_aspect
        and not video_flip
        and abs(video_speed - 1.0) < 0.01
    )
    if (
        is_compress
        and no_structural_edit
        and target_ext == normalize_ext(job.source_ext)
        and output_path.stat().st_size >= src_path.stat().st_size
    ):
        shutil.copy2(src_path, output_path)
        note = "此影片已高度壓縮，自動保留最小原始版本"

    if auto_promoted_note:
        note = f"{auto_promoted_note} · {note}" if note else auto_promoted_note

    return {
        "output_path": output_path,
        "output_filename": output_filename,
        "engine_used": engine_used,
        "note": note,
    }
