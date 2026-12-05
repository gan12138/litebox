from __future__ import annotations

import io
import math
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageEnhance, ImageFilter, ImageOps, ImageSequence, UnidentifiedImageError
import pillow_heif

from app.converters import IMAGE_OUTPUT_EXTS, normalize_ext
from app.queue_manager import JobCancelledError, JobRecord

# 註冊 Apple HEIC/HEIF 讀寫支援，並設定像素上限以保護 1C1G 記憶體免受解壓炸彈攻擊
pillow_heif.register_heif_opener()
Image.MAX_IMAGE_PIXELS = 80_000_000
MAX_ANIM_FRAMES = 180
# 動態圖多幀 RGBA 駐留記憶體預算（80 MB），防止 1080p×180 幀動畫在 1C1G VPS 觸發 OOM
MAX_ANIM_RGBA_BYTES = 80 * 1024 * 1024
OCR_MAX_IMAGE_DIM = 2800

QUALITY_PRESETS = {
    "high": 88,
    "balanced": 75,
    "small": 56,
}


def _normalize_high_bit_depth(img: Image.Image) -> Image.Image:
    """正確縮放 16-bit 灰階 PNG（I;16 / I）至 8-bit 灰階，防止 Pillow 直接 convert('RGB') 截斷成全白。"""
    if img.mode.startswith("I;16") or img.mode == "I":
        return img.point(lambda p: p * (1.0 / 256.0)).convert("L")
    if img.mode == "F":
        lo, hi = img.getextrema()
        lo_f, hi_f = float(lo), float(hi)
        if not (math.isfinite(lo_f) and math.isfinite(hi_f)):
            raw = list(img.getdata())
            finite = [v for v in raw if math.isfinite(v)]
            lo_f = min(finite) if finite else 0.0
            hi_f = max(finite) if finite else 255.0
            span = max(1e-6, hi_f - lo_f)
            scaled = bytes(
                0 if not math.isfinite(v) else max(0, min(255, int((v - lo_f) * (255.0 / span))))
                for v in raw
            )
            return Image.frombytes("L", img.size, scaled)
        span = max(1e-6, hi_f - lo_f)
        return img.point(lambda p: (p - lo_f) * (255.0 / span)).convert("L")
    return img


def _flatten_to_rgb(img: Image.Image) -> Image.Image:
    """將透明圖層合成至純白背景並轉為 RGB，避免輸出 JPG/BMP 出現黑底。"""
    norm = _normalize_high_bit_depth(img)
    try:
        if norm.mode in ("RGBA", "LA", "PA") or (norm.mode == "P" and "transparency" in norm.info):
            rgba = norm.convert("RGBA")
            try:
                bg = Image.new("RGB", rgba.size, (255, 255, 255))
                bg.paste(rgba, mask=rgba.split()[3])
                return bg
            finally:
                rgba.close()
        if norm.mode != "RGB":
            return norm.convert("RGB")
        return norm
    finally:
        if norm is not img and norm.mode != "RGB":
            norm.close()


def _preserve_alpha_mode(img: Image.Image) -> Image.Image:
    img = _normalize_high_bit_depth(img)
    if img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info):
        return img.convert("RGBA")
    if img.mode != "RGB":
        return img.convert("RGB")
    return img


def _save_png_smart(img: Image.Image, dest: Path, preset: str, quality: int, is_compress: bool) -> str:
    """PNG 智慧壓縮：一般模式保留全彩最佳化，壓縮或極致省空間時自動比對量化調色盤取最小檔。"""
    lossless_buf = io.BytesIO()
    img.save(lossless_buf, format="PNG", optimize=True, compress_level=9)
    best_bytes = lossless_buf.getvalue()
    note = ""

    should_quantize = is_compress or preset == "small" or quality <= 75
    if should_quantize and img.mode in ("RGB", "RGBA"):
        colors = 128 if (preset == "small" or quality <= 60) else 256
        try:
            if img.mode == "RGBA":
                quantized = img.quantize(colors=colors, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.FLOYDSTEINBERG)
            else:
                quantized = img.quantize(colors=colors, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.FLOYDSTEINBERG)
            q_buf = io.BytesIO()
            quantized.save(q_buf, format="PNG", optimize=True, compress_level=9)
            q_bytes = q_buf.getvalue()
            if len(q_bytes) < len(best_bytes):
                best_bytes = q_bytes
                note = f"已套用 {colors} 色智慧調色盤無感瘦身"
        except Exception:
            pass

    dest.write_bytes(best_bytes)
    return note


def _save_to_target_kb(
    img: Image.Image,
    output_path: Path,
    pil_format: str,
    target_kb: int,
    *,
    exif_bytes: bytes | None = None,
    job: JobRecord | None = None,
) -> tuple[int, int, tuple[int, int] | None]:
    """二分搜尋品質（必要時溫和縮圖）將 JPG/WebP/AVIF 精準壓縮至目標 KB 上限內，並支援即時取消與中繼影像回收。"""
    target_bytes = max(8, int(target_kb)) * 1024

    def _check_cancel() -> None:
        if job is not None and job.is_cancelled():
            raise JobCancelledError("任務已被使用者手動取消。")

    def _encode(cand: Image.Image, q: int) -> bytes:
        _check_cancel()
        buf = io.BytesIO()
        kw: dict[str, Any] = {"format": pil_format, "quality": q}
        if pil_format == "JPEG":
            kw["optimize"] = True
            kw["progressive"] = True
        elif pil_format == "WEBP":
            kw["method"] = 4
        elif pil_format == "AVIF":
            kw["speed"] = 6
        if exif_bytes:
            kw["exif"] = exif_bytes
        cand.save(buf, **kw)
        return buf.getvalue()

    work = img
    resized: tuple[int, int] | None = None
    best_data: bytes | None = None
    best_q = 75

    # 1. 先測高品質是否已符合目標
    hi_data = _encode(work, 90)
    if len(hi_data) <= target_bytes:
        output_path.write_bytes(hi_data)
        return len(hi_data), 90, None

    # 2. 二分搜尋品質 [22, 88]（最多 6 輪，低 CPU 快速收斂）
    lo, hi = 22, 88
    best_data = hi_data
    best_q = 90
    fit_data: bytes | None = None
    fit_q = lo
    for _ in range(6):
        mid = (lo + hi) // 2
        data = _encode(work, mid)
        if len(data) < len(best_data):
            best_data = data
            best_q = mid
        if len(data) <= target_bytes:
            fit_data = data
            fit_q = mid
            lo = mid + 1
        else:
            hi = mid - 1
        if lo > hi:
            break

    if fit_data is not None:
        output_path.write_bytes(fit_data)
        return len(fit_data), fit_q, None

    # 3. 若最低品質仍超標，進行最多 4 次 0.78x 溫和等比縮圖（每輪立即釋放舊縮圖以節省 1C1G RAM）
    cur = work
    try:
        for _ in range(4):
            _check_cancel()
            nw = max(240, int(cur.width * 0.78))
            nh = max(240, int(cur.height * 0.78))
            if nw >= cur.width and nh >= cur.height:
                break
            nxt = cur.resize((nw, nh), Image.Resampling.LANCZOS)
            if cur is not work:
                cur.close()
            cur = nxt
            resized = (nw, nh)
            for q_try in (64, 42, 24):
                data = _encode(cur, q_try)
                if len(data) < len(best_data):
                    best_data = data
                    best_q = q_try
                if len(data) <= target_bytes:
                    output_path.write_bytes(data)
                    return len(data), q_try, resized
    finally:
        if cur is not work:
            cur.close()

    output_path.write_bytes(best_data)
    return len(best_data), best_q, resized


def _save_ico(img: Image.Image, dest: Path) -> None:
    """自動置中縮放為標準多尺寸透明正方形 ICO 圖示。"""
    rgba = _preserve_alpha_mode(img)
    side = min(max(rgba.size), 256)
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    copy = rgba.copy()
    try:
        copy.thumbnail((side, side), Image.Resampling.LANCZOS)
        offset = ((side - copy.width) // 2, (side - copy.height) // 2)
        canvas.paste(copy, offset, copy if copy.mode == "RGBA" else None)
        sizes = [(s, s) for s in (256, 128, 64, 32, 16) if s <= side] or [(side, side)]
        canvas.save(dest, format="ICO", sizes=sizes)
    finally:
        copy.close()
        canvas.close()
        if rgba is not img:
            rgba.close()


def _auto_trim_borders(img: Image.Image, tolerance: int = 18) -> tuple[Image.Image, bool]:
    """自動裁切均勻白邊／純色邊框（掃描收據、截圖、去邊留白超實用），若有效面積過小則安全略過。"""
    if img.width < 16 or img.height < 16:
        return img, False
    rgb = _flatten_to_rgb(img)
    bg = None
    diff = None
    mask = None
    try:
        bg_color = rgb.getpixel((0, 0))
        bg = Image.new("RGB", rgb.size, bg_color)
        diff = ImageChops.difference(rgb, bg).convert("L")
        mask = diff.point(lambda p: 255 if p > tolerance else 0)
        bbox = mask.getbbox()
    finally:
        if mask is not None:
            mask.close()
        if diff is not None:
            diff.close()
        if bg is not None:
            bg.close()
        if rgb is not img:
            rgb.close()
    if not bbox:
        return img, False
    left, top, right, bottom = bbox
    # 留 2px 呼吸邊距避免切太緊
    left = max(0, left - 2)
    top = max(0, top - 2)
    right = min(img.width, right + 2)
    bottom = min(img.height, bottom + 2)
    new_w, new_h = right - left, bottom - top
    # 避免純色圖或單點雜訊誤裁，同時保留小型收據／置中圖示的正常去白邊能力
    if new_w < 16 or new_h < 16 or new_w * new_h < img.width * img.height * 0.02:
        return img, False
    if new_w >= img.width - 4 and new_h >= img.height - 4:
        return img, False
    return img.crop((left, top, right, bottom)), True


def _enhance_document_scan(img: Image.Image) -> Image.Image:
    """文件掃描增強：轉高對比灰階、自動色階去暗角並輕微銳化，使手機拍的文件／收據如掃描機般清晰並大幅瘦身。"""
    rgb = _flatten_to_rgb(img)
    try:
        g1 = ImageOps.grayscale(rgb)
        try:
            g2 = ImageOps.autocontrast(g1, cutoff=2)
            try:
                g3 = g2.filter(ImageFilter.SHARPEN)
                try:
                    g4 = ImageEnhance.Contrast(g3).enhance(1.25)
                    try:
                        return g4.convert("RGB")
                    finally:
                        g4.close()
                finally:
                    g3.close()
            finally:
                g2.close()
        finally:
            g1.close()
    finally:
        if rgb is not img:
            rgb.close()


def _compute_anim_safe_max_dim(
    width: int,
    height: int,
    kept_frames: int,
    requested_max_dim: int,
    target_ext: str,
    *,
    max_rgba_bytes: int = MAX_ANIM_RGBA_BYTES,
) -> tuple[int, bool]:
    """依保留幀數與 1C1G 記憶體預算計算安全單幀最大邊長，避免多幀高解析動畫撐爆 RAM。"""
    w = max(1, int(width))
    h = max(1, int(height))
    frames = max(1, int(kept_frames))
    eff_max = requested_max_dim if requested_max_dim > 0 else 0
    if target_ext == "webp":
        eff_max = min(eff_max, 16383) if eff_max > 0 else 16383

    # 先套用使用者指定或格式規範的最大邊長計算實際尺寸
    cur_w, cur_h = w, h
    if eff_max > 0 and max(cur_w, cur_h) > eff_max:
        ratio = eff_max / max(cur_w, cur_h)
        cur_w = max(1, int(cur_w * ratio))
        cur_h = max(1, int(cur_h * ratio))

    total_rgba_bytes = frames * cur_w * cur_h * 4
    budget_clamped = False
    if total_rgba_bytes > max_rgba_bytes:
        scale = math.sqrt(max_rgba_bytes / float(total_rgba_bytes))
        safe_longest = max(64, int(max(cur_w, cur_h) * scale))
        eff_max = min(eff_max, safe_longest) if eff_max > 0 else safe_longest
        budget_clamped = True

    return eff_max, budget_clamped


def _save_animated_sequence(
    src_img: Image.Image,
    output_path: Path,
    target_ext: str,
    *,
    quality: int,
    max_dim: int,
    rotate_deg: int,
    job: JobRecord | None = None,
    max_rgba_bytes: int = MAX_ANIM_RGBA_BYTES,
) -> tuple[int, tuple[int, int], bool]:
    """逐幀保留動態 GIF / 動態 WebP 的動畫、延遲與循環設定，並限制總幀數與總像素保護 1C1G 記憶體。"""
    total_frames = max(1, int(getattr(src_img, "n_frames", 1) or 1))
    step = max(1, (total_frames + MAX_ANIM_FRAMES - 1) // MAX_ANIM_FRAMES)
    kept_est = max(1, (total_frames + step - 1) // step)
    loop = int(src_img.info.get("loop", 0) or 0)

    src_w, src_h = src_img.size
    if rotate_deg in (90, 270):
        src_w, src_h = src_h, src_w
    eff_max_dim, budget_clamped = _compute_anim_safe_max_dim(
        src_w,
        src_h,
        kept_est,
        max_dim,
        target_ext,
        max_rgba_bytes=max_rgba_bytes,
    )

    frames: list[Image.Image] = []
    durations: list[int] = []
    try:
        for idx, raw_frame in enumerate(ImageSequence.Iterator(src_img)):
            if job is not None and job.is_cancelled():
                raise JobCancelledError("任務已被使用者手動取消。")
            if idx % step != 0:
                continue
            frame = raw_frame.convert("RGBA")
            if rotate_deg in (90, 180, 270):
                rotated = frame.rotate(-rotate_deg, expand=True)
                frame.close()
                frame = rotated
            if eff_max_dim > 0 and max(frame.size) > eff_max_dim:
                frame.thumbnail((eff_max_dim, eff_max_dim), Image.Resampling.LANCZOS)
            dur = int(raw_frame.info.get("duration", src_img.info.get("duration", 100)) or 100)
            durations.append(max(20, min(5000, dur * step)))
            frames.append(frame)

        if not frames:
            raise ValueError("無法解析動態圖片影格。")

        out_size = frames[0].size
        if target_ext == "webp":
            frames[0].save(
                output_path,
                format="WEBP",
                save_all=True,
                append_images=frames[1:],
                duration=durations,
                loop=loop,
                quality=quality,
                method=4,
            )
        else:
            pal_frames = [f.convert("P", palette=Image.Palette.ADAPTIVE, colors=256) for f in frames]
            try:
                pal_frames[0].save(
                    output_path,
                    format="GIF",
                    save_all=True,
                    append_images=pal_frames[1:],
                    duration=durations,
                    loop=loop,
                    optimize=True,
                    disposal=2,
                )
            finally:
                for pf in pal_frames:
                    pf.close()
    finally:
        for fr in frames:
            fr.close()

    return len(durations), out_size, budget_clamped


def process_image(job: JobRecord) -> dict[str, Any]:
    opts = job.options or {}
    preset = str(opts.get("preset") or "balanced").lower()
    def _safe_int(val: Any, default: int = 0) -> int:
        if isinstance(val, bool) or val is None or str(val).strip() == "":
            return default
        try:
            fval = float(val)
            if not math.isfinite(fval):
                return default
            return int(fval)
        except (TypeError, ValueError, OverflowError):
            return default

    raw_quality = opts.get("quality")
    if not isinstance(raw_quality, bool) and raw_quality is not None and str(raw_quality).strip() != "":
        quality = max(10, min(95, _safe_int(raw_quality, QUALITY_PRESETS.get(preset, 75))))
    else:
        quality = QUALITY_PRESETS.get(preset, 75)

    max_dim = max(0, min(16384, _safe_int(opts.get("max_dimension"), 0)))
    target_kb = max(0, min(20_480, _safe_int(opts.get("target_kb"), 0)))
    rotate_deg = _safe_int(opts.get("rotate_deg"), 0) % 360
    auto_trim = bool(opts.get("auto_trim", False))
    doc_enhance = bool(opts.get("doc_enhance", False))
    strip_exif = bool(opts.get("strip_exif", True))
    is_compress = job.action == "compress"

    target_ext = normalize_ext(job.target_ext)
    if target_ext not in IMAGE_OUTPUT_EXTS:
        raise ValueError(f"不支援的目標圖片格式：.{target_ext}")

    stem = Path(job.original_filename).stem
    suffix_tag = "_compressed" if is_compress and target_ext == normalize_ext(job.source_ext) else ""
    output_filename = f"{stem}{suffix_tag}.{target_ext}"
    output_path = job.job_dir / output_filename

    # 照片直接 OCR / AI 視覺還原轉為可編輯 Word (.docx)
    if target_ext == "docx":
        mode = str(opts.get("pdf_mode") or "auto").lower().strip()
        allow_ocr = bool(opts.get("allow_ocr", True))
        allow_server_llm = bool(opts.get("allow_server_llm", False))
        if mode == "llm":
            from app.converters.llm_vision import convert_image_to_docx_via_llm

            eng, note = convert_image_to_docx_via_llm(
                job.input_path,
                output_path,
                llm_override=opts.get("llm_config"),
                allow_server_fallback=allow_server_llm,
                job=job,
            )
            return {
                "output_path": output_path,
                "output_filename": output_filename,
                "engine_used": eng,
                "note": note,
            }
        if not allow_ocr:
            raise PermissionError("目前身分未開放照片離線 OCR 轉 Word，請登入或註冊帳號後再試。")
        # 本地離線 PP-OCRv6 照片轉 Word（借用獨立子行程，跑完自動回收記憶體）
        import shutil
        import pymupdf
        from app.converters.pdf_word import convert_pdf_to_docx

        work_dir = job.job_dir / "_img_ocr"
        work_dir.mkdir(parents=True, exist_ok=True)
        try:
            try:
                with Image.open(job.input_path) as src_img:
                    src_img.load()
                    transposed = _flatten_to_rgb(ImageOps.exif_transpose(src_img))
                    if max(transposed.size) > OCR_MAX_IMAGE_DIM:
                        transposed = transposed.copy()
                        transposed.thumbnail((OCR_MAX_IMAGE_DIM, OCR_MAX_IMAGE_DIM), Image.Resampling.LANCZOS)
                    buf = io.BytesIO()
                    transposed.save(buf, format="PNG")
                    w, h = transposed.size
            except Image.DecompressionBombError:
                raise ValueError("圖片總像素超過安全上限（8,000 萬像素），為保護伺服器記憶體已中止處理。")
            except (UnidentifiedImageError, OSError):
                raise ValueError("圖片檔案可能已損毀、截斷或格式不正確，無法解碼處理。")
            tmp_pdf = work_dir / "img_page.pdf"
            pdoc = pymupdf.open()
            try:
                page = pdoc.new_page(width=max(200.0, w * 72.0 / 150.0), height=max(200.0, h * 72.0 / 150.0))
                page.insert_image(page.rect, stream=buf.getvalue())
                pdoc.save(str(tmp_pdf))
            finally:
                pdoc.close()
            eng, note = convert_pdf_to_docx(tmp_pdf, output_path, work_dir, pdf_mode="ocr", job=job)
            return {
                "output_path": output_path,
                "output_filename": output_filename,
                "engine_used": eng,
                "note": note,
            }
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

    note_parts: list[str] = []

    try:
        src_ctx = Image.open(job.input_path)
    except Image.DecompressionBombError:
        raise ValueError("圖片總像素超過安全上限（8,000 萬像素），為保護伺服器記憶體已中止處理。")
    except (UnidentifiedImageError, OSError):
        raise ValueError("圖片檔案可能已損毀、截斷或格式不正確，無法解碼處理。")

    try:
        with src_ctx as src_img:
            # 強制先觸發解碼以立即捕獲截斷圖檔（避免轉換中途才丟出英文 OSError）
            src_img.load()
            # 若來源為動態 GIF / 動態 WebP 且目標同樣支援動畫（WebP / GIF），完整保留多幀動畫與延遲！
            is_animated = bool(getattr(src_img, "is_animated", False) and getattr(src_img, "n_frames", 1) > 1)
            if is_animated and target_ext in ("webp", "gif") and not auto_trim and not doc_enhance:
                frame_cnt, (aw, ah), budget_clamped = _save_animated_sequence(
                    src_img,
                    output_path,
                    target_ext,
                    quality=quality,
                    max_dim=max_dim,
                    rotate_deg=rotate_deg,
                    job=job,
                )
                note_parts.append(f"完整保留 {frame_cnt} 幀動畫（{aw}×{ah}）")
                if budget_clamped:
                    note_parts.append("已自動啟動 1C1G 記憶體保護微縮")
                if is_compress and target_ext == normalize_ext(job.source_ext) and max_dim == 0 and rotate_deg == 0:
                    if output_path.stat().st_size >= job.input_path.stat().st_size:
                        import shutil

                        shutil.copy2(job.input_path, output_path)
                        note_parts = ["此動態圖已高度精簡，自動保留最小原始版本"]
                return {
                    "output_path": output_path,
                    "output_filename": output_filename,
                    "engine_used": "Pillow 動態影格無損保留引擎",
                    "note": " · ".join(note_parts),
                }

            # 務必先處理 EXIF 旋轉方向（Apple iPhone HEIC/JPG 直拍照片關鍵！），避免重複複製雙倍大圖吃爆 1C1G RAM
            transposed = ImageOps.exif_transpose(src_img)
            exif_bytes = None if strip_exif else transposed.info.get("exif")
            img = transposed.copy() if transposed is src_img else transposed
    except Image.DecompressionBombError:
        raise ValueError("圖片總像素超過安全上限（8,000 萬像素），為保護伺服器記憶體已中止處理。")
    except (UnidentifiedImageError, OSError):
        raise ValueError("圖片檔案可能已損毀、截斷或格式不正確，無法解碼處理。")

    try:

        if rotate_deg in (90, 180, 270):
            # Pillow rotate 為逆時針，取負號對應順時針旋轉（與瀏覽器 Canvas 方向一致）
            rotated = img.rotate(-rotate_deg, expand=True)
            img.close()
            img = rotated
            note_parts.append(f"已旋轉 {rotate_deg}°")

        if auto_trim:
            prev_img = img
            img, trimmed = _auto_trim_borders(img)
            if img is not prev_img:
                prev_img.close()
            if trimmed:
                note_parts.append(f"已自動去白邊 ({img.width}×{img.height})")

        if doc_enhance:
            prev_img = img
            img = _enhance_document_scan(img)
            if img is not prev_img:
                prev_img.close()
            note_parts.append("已套用文件掃描高對比增強")

        orig_w, orig_h = img.size
        if max_dim > 0 and max(orig_w, orig_h) > max_dim:
            img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
            note_parts.append(f"尺寸已縮放為 {img.width}×{img.height}")

        if target_ext == "jpg":
            rgb = _flatten_to_rgb(img)
            try:
                if target_kb > 0:
                    sz, used_q, rsz = _save_to_target_kb(
                        rgb, output_path, "JPEG", target_kb, exif_bytes=exif_bytes, job=job
                    )
                    note_parts.append(f"目標上限 ≤ {target_kb} KB（實測 {sz / 1024:.1f} KB · Q{used_q}）")
                    if rsz:
                        note_parts.append(f"自動微縮至 {rsz[0]}×{rsz[1]}")
                else:
                    save_kwargs: dict[str, Any] = {
                        "format": "JPEG",
                        "quality": quality,
                        "optimize": True,
                        "progressive": True,
                    }
                    if exif_bytes:
                        save_kwargs["exif"] = exif_bytes
                    rgb.save(output_path, **save_kwargs)
            finally:
                if rgb is not img:
                    rgb.close()

        elif target_ext == "webp":
            ready = _preserve_alpha_mode(img)
            try:
                # WebP 規範硬上限為 16383×16383 px，超長拼接圖先安全等比縮放避免 libwebp 拋錯
                if max(ready.size) > 16383:
                    scaled = ready.copy()
                    scaled.thumbnail((16383, 16383), Image.Resampling.LANCZOS)
                    if ready is not img:
                        ready.close()
                    ready = scaled
                    note_parts.append(f"已配合 WebP 格式上限縮放為 {ready.width}×{ready.height}")
                if target_kb > 0:
                    sz, used_q, rsz = _save_to_target_kb(
                        ready, output_path, "WEBP", target_kb, exif_bytes=exif_bytes, job=job
                    )
                    note_parts.append(f"目標上限 ≤ {target_kb} KB（實測 {sz / 1024:.1f} KB · Q{used_q}）")
                    if rsz:
                        note_parts.append(f"自動微縮至 {rsz[0]}×{rsz[1]}")
                else:
                    save_kwargs = {
                        "format": "WEBP",
                        "quality": quality,
                        "method": 4,
                    }
                    if exif_bytes:
                        save_kwargs["exif"] = exif_bytes
                    ready.save(output_path, **save_kwargs)
            finally:
                if ready is not img:
                    ready.close()

        elif target_ext == "avif":
            ready = _preserve_alpha_mode(img)
            try:
                # 1C1G libaom 安全邊長上限 8192px，防止超高解析拼接圖撐爆編碼器記憶體
                if max(ready.size) > 8192:
                    scaled = ready.copy()
                    scaled.thumbnail((8192, 8192), Image.Resampling.LANCZOS)
                    if ready is not img:
                        ready.close()
                    ready = scaled
                    note_parts.append(f"已套用 AVIF 1C1G 安全尺寸上限 {ready.width}×{ready.height}")
                if target_kb > 0:
                    sz, used_q, rsz = _save_to_target_kb(
                        ready, output_path, "AVIF", target_kb, exif_bytes=exif_bytes, job=job
                    )
                    note_parts.append(f"目標上限 ≤ {target_kb} KB（實測 {sz / 1024:.1f} KB · Q{used_q}）")
                    if rsz:
                        note_parts.append(f"自動微縮至 {rsz[0]}×{rsz[1]}")
                else:
                    save_kwargs = {
                        "format": "AVIF",
                        "quality": quality,
                        "speed": 6,  # 1C1G 友善速度設定，兼具高壓縮率與低 CPU 耗時
                    }
                    if exif_bytes:
                        save_kwargs["exif"] = exif_bytes
                    ready.save(output_path, **save_kwargs)
            finally:
                if ready is not img:
                    ready.close()

        elif target_ext == "heic":
            ready = _preserve_alpha_mode(img)
            try:
                if max(ready.size) > 8192:
                    scaled = ready.copy()
                    scaled.thumbnail((8192, 8192), Image.Resampling.LANCZOS)
                    if ready is not img:
                        ready.close()
                    ready = scaled
                    note_parts.append(f"已套用 HEIC 1C1G 安全尺寸上限 {ready.width}×{ready.height}")
                save_kwargs = {
                    "format": "HEIF",
                    "quality": quality,
                }
                if exif_bytes:
                    save_kwargs["exif"] = exif_bytes
                ready.save(output_path, **save_kwargs)
            finally:
                if ready is not img:
                    ready.close()

        elif target_ext == "png":
            ready = _preserve_alpha_mode(img)
            try:
                png_note = _save_png_smart(ready, output_path, preset, quality, is_compress)
                if png_note:
                    note_parts.append(png_note)
            finally:
                if ready is not img:
                    ready.close()

        elif target_ext == "gif":
            # 靜態圖先合成至白底 RGB 再建構自適應 256 色調色盤，避免透明 PNG 轉 GIF 出現黑底光暈
            rgb = _flatten_to_rgb(img)
            try:
                pal = rgb.convert("P", palette=Image.Palette.ADAPTIVE, colors=256)
                try:
                    pal.save(output_path, format="GIF", optimize=True)
                finally:
                    pal.close()
            finally:
                if rgb is not img:
                    rgb.close()

        elif target_ext == "bmp":
            rgb = _flatten_to_rgb(img)
            try:
                rgb.save(output_path, format="BMP")
            finally:
                if rgb is not img:
                    rgb.close()

        elif target_ext == "tiff":
            ready = _preserve_alpha_mode(img)
            try:
                ready.save(output_path, format="TIFF", compression="tiff_adobe_deflate")
            finally:
                if ready is not img:
                    ready.close()

        elif target_ext == "ico":
            _save_ico(img, output_path)

        elif target_ext == "pdf":
            import pymupdf

            rgb = _flatten_to_rgb(img)
            try:
                jbuf = io.BytesIO()
                rgb.save(jbuf, format="JPEG", quality=quality, optimize=True)
                pdf_doc = pymupdf.open()
                try:
                    page_w = max(72.0, rgb.width * 72.0 / 96.0)
                    page_h = max(72.0, rgb.height * 72.0 / 96.0)
                    # 遵守 PDF 1.7 MediaBox 14400pt 安全規範上限，避免超長截圖於 Acrobat 無法顯示
                    if max(page_w, page_h) > 14400.0:
                        scale = 14400.0 / max(page_w, page_h)
                        page_w = max(72.0, page_w * scale)
                        page_h = max(72.0, page_h * scale)
                    page = pdf_doc.new_page(width=page_w, height=page_h)
                    page.insert_image(page.rect, stream=jbuf.getvalue())
                    pdf_doc.save(str(output_path), deflate=True)
                finally:
                    pdf_doc.close()
                note_parts.append(f"已封裝為 PDF（{rgb.width}×{rgb.height}）")
            finally:
                if rgb is not img:
                    rgb.close()
    finally:
        img.close()

    if strip_exif:
        note_parts.append("已清除 EXIF 隱私資訊")

    return {
        "output_path": output_path,
        "output_filename": output_filename,
        "engine_used": "Pillow + pillow-heif",
        "note": " · ".join(note_parts) if note_parts else None,
    }
