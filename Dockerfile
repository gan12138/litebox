# 專為 1C1G 低階 VPS 最佳化的精簡映像檔
# 僅安裝無介面 Writer/Impress（不含 Calc/Base/Java/X11）、Ghostscript、FFmpeg 與精簡中文字型
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DEBIAN_FRONTEND=noninteractive \
    MALLOC_ARENA_MAX=2 \
    OMP_NUM_THREADS=1 \
    OPENBLAS_NUM_THREADS=1 \
    ORT_INTRA_OP_NUM_THREADS=1 \
    TEMP_DIR=/app/data/tmp \
    DB_PATH=/app/data/db/litebox.db

RUN apt-get update && apt-get install -y --no-install-recommends \
    libreoffice-writer-nogui \
    libreoffice-impress-nogui \
    ghostscript \
    ffmpeg \
    libglib2.0-0 \
    fonts-wqy-zenhei \
    fonts-wqy-microhei \
    fonts-liberation \
    fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/* /tmp/* /var/tmp/*

WORKDIR /app

# Docker 內已安裝原生 Debian FFmpeg，刻意不裝 imageio-ffmpeg 以再省下約 70 MB 空間
RUN pip install --no-cache-dir \
    "fastapi>=0.115.0,<1.0.0" \
    "uvicorn[standard]>=0.32.0,<1.0.0" \
    "python-multipart>=0.0.12,<1.0.0" \
    "pillow>=11.0.0,<12.0.0" \
    "pillow-heif>=0.20.0,<2.0.0" \
    "pymupdf>=1.24.0,<2.0.0" \
    "pdf2docx>=0.5.8,<1.0.0" \
    "python-docx>=1.1.2,<2.0.0" \
    "python-pptx>=1.0.2,<2.0.0" \
    "rapidocr>=2.0.0,<5.0.0" \
    "onnxruntime>=1.19.0,<2.0.0" \
    "httpx>=0.27.0,<1.0.0"

COPY app ./app
COPY static ./static

RUN printf '#!/usr/bin/env python3\nimport sys\nsys.path.insert(0, "/app")\nfrom app.cli import main\nraise SystemExit(main())\n' > /usr/local/bin/litebox \
    && chmod 0755 /usr/local/bin/litebox \
    && useradd -m -u 1000 litebox \
    && mkdir -p /app/data/tmp /app/data/db \
    && chown -R litebox:litebox /app

USER litebox
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:8000/api/health', method='HEAD'), timeout=3)"

# 嚴格單一 Worker，快速釋放閒置 Keep-Alive 連線並確保優雅關機，待機記憶體壓在 ~45 MB（零重型模組預載）
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--limit-concurrency", "20", "--timeout-keep-alive", "5", "--timeout-graceful-shutdown", "10"]
