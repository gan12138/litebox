from __future__ import annotations

import io
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps
import pillow_heif

from app.converters import IMAGE_OUTPUT_EXTS, normalize_ext
from app.queue_manager import JobRecord

# 註冊 Apple HEIC/HEIF 讀寫支援，並設定像素上限以保護 1C1G 記憶體免受解壓炸彈攻擊
pillow_heif.register_heif_opener()
Image.MAX_IMAGE_PIXELS = 80_000_000

QUALITY_PRESETS = {
    "high": 88,
    "balanced": 75,
    "small": 56,
}


def _flatten_to_rgb(img: Image.Image) -> Image.Image:
    """將透明圖層合成至純白背景並轉為 RGB，避免輸出 JPG/BMP 出現黑底。"""
    if img.mode in ("RGBA", "LA", "PA"):
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[3])
        return bg
    if img.mode == "P" and "transparency" in img.info:
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[3])
        return bg
    if img.mode != "RGB":
        return img.convert("RGB")
    return img


def _preserve_alpha_mode(img: Image.Image) -> Image.Image:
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


def _save_ico(img: Image.Image, dest: Path) -> None:
    """自動置中縮放為標準多尺寸透明正方形 ICO 圖示。"""
    rgba = _preserve_alpha_mode(img)
    side = min(max(rgba.size), 256)
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    copy = rgba.copy()
    copy.thumbnail((side, side), Image.Resampling.LANCZOS)
    offset = ((side - copy.width) // 2, (side - copy.height) // 2)
    canvas.paste(copy, offset, copy if copy.mode == "RGBA" else None)
    sizes = [(s, s) for s in (256, 128, 64, 32, 16) if s <= side] or [(side, side)]
    canvas.save(dest, format="ICO", sizes=sizes)


def process_image(job: JobRecord) -> dict[str, Any]:
    opts = job.options or {}
    preset = str(opts.get("preset") or "balanced").lower()
    raw_quality = opts.get("quality")
    if raw_quality is not None and str(raw_quality).strip() != "":
        quality = max(10, min(95, int(raw_quality)))
    else:
        quality = QUALITY_PRESETS.get(preset, 75)

    max_dim = max(0, int(opts.get("max_dimension") or 0))
    rotate_deg = int(opts.get("rotate_deg") or 0) % 360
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
            with Image.open(job.input_path) as src_img:
                transposed = _flatten_to_rgb(ImageOps.exif_transpose(src_img))
                buf = io.BytesIO()
                transposed.save(buf, format="PNG")
                w, h = transposed.size
            tmp_pdf = work_dir / "img_page.pdf"
            pdoc = pymupdf.open()
            page = pdoc.new_page(width=max(200.0, w * 72.0 / 150.0), height=max(200.0, h * 72.0 / 150.0))
            page.insert_image(page.rect, stream=buf.getvalue())
            pdoc.save(str(tmp_pdf))
            pdoc.close()
            eng, note = convert_pdf_to_docx(tmp_pdf, output_path, work_dir, pdf_mode="ocr")
            return {
                "output_path": output_path,
                "output_filename": output_filename,
                "engine_used": eng,
                "note": note,
            }
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

    note_parts: list[str] = []

    with Image.open(job.input_path) as src_img:
        # 務必先處理 EXIF 旋轉方向（Apple iPhone HEIC/JPG 直拍照片關鍵！）
        img = ImageOps.exif_transpose(src_img)
        exif_bytes = None if strip_exif else img.info.get("exif")

        if rotate_deg in (90, 180, 270):
            # Pillow rotate 為逆時針，取負號對應順時針旋轉（與瀏覽器 Canvas 方向一致）
            img = img.rotate(-rotate_deg, expand=True)
            note_parts.append(f"已旋轉 {rotate_deg}°")

        orig_w, orig_h = img.size
        if max_dim > 0 and max(orig_w, orig_h) > max_dim:
            img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
            note_parts.append(f"尺寸已縮放為 {img.width}×{img.height}")

        if target_ext == "jpg":
            rgb = _flatten_to_rgb(img)
            save_kwargs: dict[str, Any] = {
                "format": "JPEG",
                "quality": quality,
                "optimize": True,
                "progressive": True,
            }
            if exif_bytes:
                save_kwargs["exif"] = exif_bytes
            rgb.save(output_path, **save_kwargs)

        elif target_ext == "webp":
            ready = _preserve_alpha_mode(img)
            save_kwargs = {
                "format": "WEBP",
                "quality": quality,
                "method": 4,
            }
            if exif_bytes:
                save_kwargs["exif"] = exif_bytes
            ready.save(output_path, **save_kwargs)

        elif target_ext == "avif":
            ready = _preserve_alpha_mode(img)
            save_kwargs = {
                "format": "AVIF",
                "quality": quality,
                "speed": 6,  # 1C1G 友善速度設定，兼具高壓縮率與低 CPU 耗時
            }
            if exif_bytes:
                save_kwargs["exif"] = exif_bytes
            ready.save(output_path, **save_kwargs)

        elif target_ext == "heic":
            ready = _preserve_alpha_mode(img)
            save_kwargs = {
                "format": "HEIF",
                "quality": quality,
            }
            if exif_bytes:
                save_kwargs["exif"] = exif_bytes
            ready.save(output_path, **save_kwargs)

        elif target_ext == "png":
            ready = _preserve_alpha_mode(img)
            png_note = _save_png_smart(ready, output_path, preset, quality, is_compress)
            if png_note:
                note_parts.append(png_note)

        elif target_ext == "gif":
            pal = _preserve_alpha_mode(img).convert("P", palette=Image.Palette.ADAPTIVE, colors=256)
            pal.save(output_path, format="GIF", optimize=True)

        elif target_ext == "bmp":
            _flatten_to_rgb(img).save(output_path, format="BMP")

        elif target_ext == "tiff":
            ready = _preserve_alpha_mode(img)
            ready.save(output_path, format="TIFF", compression="tiff_adobe_deflate")

        elif target_ext == "ico":
            _save_ico(img, output_path)

        elif target_ext == "pdf":
            import pymupdf

            rgb = _flatten_to_rgb(img)
            jbuf = io.BytesIO()
            rgb.save(jbuf, format="JPEG", quality=quality, optimize=True)
            pdf_doc = pymupdf.open()
            try:
                page_w = max(72.0, rgb.width * 72.0 / 96.0)
                page_h = max(72.0, rgb.height * 72.0 / 96.0)
                page = pdf_doc.new_page(width=page_w, height=page_h)
                page.insert_image(page.rect, stream=jbuf.getvalue())
                pdf_doc.save(str(output_path), deflate=True)
            finally:
                pdf_doc.close()
            note_parts.append(f"已封裝為 PDF（{rgb.width}×{rgb.height}）")

    if strip_exif:
        note_parts.append("已清除 EXIF 隱私資訊")

    return {
        "output_path": output_path,
        "output_filename": output_filename,
        "engine_used": "Pillow + pillow-heif",
        "note": " · ".join(note_parts) if note_parts else None,
    }
