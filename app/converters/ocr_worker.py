"""孤立子行程輕量 ONNX OCR 工作器（專為 1C1G 低階 VPS 最佳化）。

以獨立子行程執行 `python -m app.converters.ocr_worker <pdf_path> <pages_csv> <out_json> <dpi>`，
辨識完成後子行程立即退出，由作業系統 100% 回收 ONNX Runtime 記憶體（峰值約 ~340 MB，待機 0 MB）。
"""
from __future__ import annotations

import gc
import json
import os
import sys
from pathlib import Path
from typing import Any

_MAX_OCR_EDGE_PX = 2800
_MAX_OCR_PIXELS = 6_000_000


def _low_mem_sess_opts(_cfg: dict[str, Any]) -> Any:
    import onnxruntime as ort

    opts = ort.SessionOptions()
    opts.log_severity_level = 4
    opts.enable_cpu_mem_arena = False
    opts.enable_mem_pattern = False
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_BASIC
    opts.intra_op_num_threads = 1
    opts.inter_op_num_threads = 1
    return opts


def _build_ocr_engine() -> Any:
    from rapidocr import RapidOCR
    from rapidocr.inference_engine.onnxruntime.main import OrtInferSession

    OrtInferSession._init_sess_opts = staticmethod(_low_mem_sess_opts)
    return RapidOCR(
        params={
            "Global.use_cls": False,
            "Det.limit_type": "max",
            "Det.limit_side_len": 1280,
            "Det.box_thresh": 0.45,
            "Det.unclip_ratio": 1.65,
            "Rec.rec_batch_num": 1,
        }
    )


def _preprocess_for_ocr(pil_img: Any) -> Any:
    """輕微強化對比與筆畫銳利度，提升繁體中文密集筆畫與細小數學符號的辨識準確率，並即時釋放中繼 PIL 緩衝區。"""
    import numpy as np
    from PIL import ImageEnhance, ImageFilter

    rgb = pil_img.convert("RGB") if pil_img.mode != "RGB" else pil_img
    sharp = None
    enhanced = None
    try:
        sharp = rgb.filter(ImageFilter.UnsharpMask(radius=0.8, percent=120, threshold=3))
        enhanced = ImageEnhance.Contrast(sharp).enhance(1.12)
        return np.array(enhanced, copy=True)
    finally:
        if enhanced is not None:
            try:
                enhanced.close()
            except Exception:
                pass
        if sharp is not None:
            try:
                sharp.close()
            except Exception:
                pass
        if rgb is not pil_img:
            try:
                rgb.close()
            except Exception:
                pass


def compute_safe_ocr_dpi(page_width_pt: float, page_height_pt: float, target_dpi: int) -> int:
    """針對超大尺寸工程圖／海報 PDF 自動降算安全 DPI，避免單頁光柵化耗盡 1C1G 記憶體。"""
    w_pt = max(1.0, float(page_width_pt or 595.0))
    h_pt = max(1.0, float(page_height_pt or 842.0))
    dpi = max(72, min(260, int(target_dpi)))
    w_px = (w_pt / 72.0) * dpi
    h_px = (h_pt / 72.0) * dpi
    scale = 1.0
    longest = max(w_px, h_px)
    if longest > _MAX_OCR_EDGE_PX:
        scale = min(scale, _MAX_OCR_EDGE_PX / longest)
    if (w_px * scale) * (h_px * scale) > _MAX_OCR_PIXELS:
        scale = min(scale, (_MAX_OCR_PIXELS / max(1.0, w_px * h_px)) ** 0.5)
    return max(72, int(dpi * scale))


def compute_safe_ocr_matrix_scale(page_width_pt: float, page_height_pt: float, target_dpi: int) -> float:
    """計算實際給 PyMuPDF Matrix 使用的安全縮放倍率，即使面對超巨幅工程圖（如 8500×5670 pt）也嚴守 ≤2800px 與 ≤6MP。"""
    w_pt = max(1.0, float(page_width_pt or 595.0))
    h_pt = max(1.0, float(page_height_pt or 842.0))
    dpi = max(72, min(260, int(target_dpi)))
    zoom = dpi / 72.0
    w_px = w_pt * zoom
    h_px = h_pt * zoom
    if max(w_px, h_px) > _MAX_OCR_EDGE_PX:
        zoom *= _MAX_OCR_EDGE_PX / max(w_px, h_px)
        w_px = w_pt * zoom
        h_px = h_pt * zoom
    if w_px * h_px > _MAX_OCR_PIXELS:
        zoom *= (_MAX_OCR_PIXELS / max(1.0, w_px * h_px)) ** 0.5
    return max(0.05, zoom)


def _ocr_page_items(engine: Any, page: Any, dpi: int) -> dict[str, Any]:
    import numpy as np
    import pymupdf
    from PIL import Image

    if page.rect.width <= 0 or page.rect.height <= 0:
        return {"width": 0, "height": 0, "items": []}

    zoom = compute_safe_ocr_matrix_scale(page.rect.width, page.rect.height, dpi)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    pil_img = None
    try:
        pil_img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        arr = _preprocess_for_ocr(pil_img)
        w, h = pix.width, pix.height
    finally:
        if pil_img is not None:
            try:
                pil_img.close()
            except Exception:
                pass
        pix = None

    res = engine(arr)
    items: list[dict[str, Any]] = []
    if res and getattr(res, "boxes", None) is not None and getattr(res, "txts", None):
        boxes = res.boxes
        txts = res.txts
        scores = res.scores if getattr(res, "scores", None) is not None else [1.0] * len(txts)
        for box, txt, score in zip(boxes, txts, scores):
            clean = str(txt or "").strip()
            if not clean:
                continue
            pts = np.asarray(box, dtype=float)
            if pts.ndim != 2 or pts.shape[0] == 0 or pts.shape[1] < 2:
                continue
            x0 = float(pts[:, 0].min())
            y0 = float(pts[:, 1].min())
            x1 = float(pts[:, 0].max())
            y1 = float(pts[:, 1].max())
            items.append(
                {
                    "text": clean,
                    "score": round(float(score), 4),
                    "bbox": [round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)],
                }
            )
    del arr
    gc.collect()
    return {"width": w, "height": h, "items": items}


def run_cli(argv: list[str]) -> int:
    if len(argv) < 4:
        sys.stderr.write("Usage: python -m app.converters.ocr_worker <pdf_path> <pages_csv> <out_json> [dpi]\n")
        return 2

    import pymupdf

    try:
        os.nice(10)
    except OSError:
        pass

    pdf_path = Path(argv[1])
    pages_csv = argv[2].strip()
    out_json = Path(argv[3])
    try:
        raw_dpi = int(argv[4]) if len(argv) >= 5 else 210
    except ValueError:
        raw_dpi = 210
    dpi = max(140, min(260, raw_dpi))

    page_indices = list(dict.fromkeys(int(p) for p in pages_csv.split(",") if p.strip().isdigit()))
    engine = _build_ocr_engine()

    results: dict[str, Any] = {}
    doc = pymupdf.open(str(pdf_path))
    try:
        for idx in page_indices:
            if 0 <= idx < len(doc):
                results[str(idx)] = _ocr_page_items(engine, doc[idx], dpi)
    finally:
        doc.close()

    tmp_json = out_json.with_name(f".{out_json.name}.tmp.{os.getpid()}")
    try:
        tmp_json.write_text(json.dumps({"pages": results}, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp_json, out_json)
    except Exception:
        tmp_json.unlink(missing_ok=True)
        raise
    return 0


if __name__ == "__main__":
    raise SystemExit(run_cli(sys.argv))
