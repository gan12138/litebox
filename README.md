# LiteBox (輕匣)

English | [繁體中文](./README.zh-TW.md)

**Lightweight self-hosted file converter & compressor built for 1 vCPU / 1 GB RAM VPS.**  
Convert and compress **Documents** (`PDF`, `DOC`, `DOCX`, `PPT`, `PPTX`), **Photos** (including Apple `HEIC`/`HEIF`, `AVIF`, `WebP`, `JPG`, `PNG`, `ICO`), and **Audio** (including Apple `CAF`, `M4A`, `AAC`, `MP3`, `WAV`, `Opus`, `FLAC`) — with browser-side offload, automatic file cleanup, PIN lock, and optional Vision LLM high-fidelity PDF/Photo → Word reconstruction.

> Personal self-hosted project (no open-source license attached).

---

## Quick Start (One-Command Deploy)

### Option 1: 1C1G VPS — One-Line Docker Run (Pre-built GHCR Image, Zero Build on VPS)
```bash
docker run -d --name litebox --restart unless-stopped \
  -p 8000:8000 \
  -e APP_PASSWORD="change-your-password" \
  --memory=850m --memory-swap=1700m --cpus=0.9 \
  --log-opt max-size=5m --log-opt max-file=2 \
  ghcr.io/gan12138/litebox:latest
```
> **Private repo note:** If `gan12138/litebox` is private, authenticate once on your VPS first:
> ```bash
> echo "<YOUR_GITHUB_PAT>" | docker login ghcr.io -u gan12138 --password-stdin
> ```
> Then open `http://<YOUR_VPS_IP>:8000`.

### Option 2: 1C1G VPS — Interactive Setup Script (Auto 1.5 GB Swap + `.env` + Build)
```bash
git clone https://github.com/gan12138/litebox.git && cd litebox && chmod +x deploy/vps-setup.sh && sudo ./deploy/vps-setup.sh
```

### Option 3: 1C1G VPS — Docker Compose with Pre-built GHCR Image
```bash
git clone https://github.com/gan12138/litebox.git && cd litebox && cp .env.example .env
# Edit .env: set APP_PASSWORD and LITEBOX_IMAGE=ghcr.io/gan12138/litebox:latest
docker compose -f docker-compose.ghcr.yml pull && docker compose -f docker-compose.ghcr.yml up -d
```

### Option 4: Local macOS / Linux (One Command via `uv`)
```bash
git clone https://github.com/gan12138/litebox.git && cd litebox && uv sync && uv run litebox
```
* Opens `http://127.0.0.1:8000` automatically.
* Run `uv run litebox check` to inspect local engines and limits.
* **macOS double-click app:** run `./scripts/build_mac_app.sh` to create `dist/輕匣 LiteBox.app` (drag to `/Applications`; stop with `./scripts/stop_litebox.sh`).

---

## Supported Formats & Real Capabilities

| Category | Formats | Key Features |
| --- | --- | --- |
| **Documents** | `PDF`, `DOC`, `DOCX`, `PPT`, `PPTX` | Mutual conversion across all 5 formats; PDF compression (Ghostscript / PyMuPDF); lossless-structure DOCX/PPTX embedded media compression; PDF → PPTX embeds page text in Speaker Notes |
| **PDF → Word** | `PDF` → `DOCX` / `DOC` | 4 selectable modes: **Smart Local** (PyMuPDF + auto per-page offline `PP-OCRv6` for scans/garbled fonts + LaTeX `CMEX` math recovery), **External Vision LLM** (tables, nested grids, shading, native Word OMML equations), **Layout (`pdf2docx`)**, and **Force Local OCR** |
| **Photos** | `HEIC`, `HEIF`, `JPG`, `PNG`, `WebP`, `AVIF`, `GIF`, `BMP`, `TIFF`, `ICO` → any image or `.DOCX` | Auto-fixes iPhone EXIF rotation, strips EXIF privacy data, resizes max edge; common `JPG/PNG/WebP` run **directly in browser Canvas (0 upload, 0 VPS CPU)**; photos can also OCR directly into editable `.DOCX` |
| **Audio / Voice** | `M4A`, `CAF`, `AAC`, `AIFF`, `MP3`, `WAV`, `OGG`, `Opus`, `FLAC`, `AMR`, `WMA`, `WebM`, `3GP` | Full cross-format conversion including Apple Voice Memos (`CAF` / `M4A`); built-in `64k` / `32k` mono speech compression presets (typically shrinks voice recordings by 80%+) |

---

## Built for 1C1G Low-End VPS (Real Numbers)

* **Idle RAM:** `~55 MB` (single Uvicorn worker, ONNX OCR never loaded in main process).
* **Serial Queue (`concurrency = 1`):** Batch uploads process one-by-one; FFmpeg pinned to `-threads 1`; LibreOffice (`writer-nogui` + `impress-nogui` only) spawns on-demand and exits immediately after each job; offline `PP-OCRv6` runs in an isolated subprocess (`~341 MB` peak, `0 MB` after exit).
* **4-Layer Anti-Disk-Full Protection:**
  1. Original uploaded file is deleted the moment conversion finishes (50% instant space savings).
  2. **Burn-after-download** toggle enabled by default + one-click **Purge Temp** button in top bar.
  3. Background sweeper purges expired jobs every `60s` (default TTL: `20 min`) + full temp wipe on startup.
  4. Pre-upload disk guard refuses writes when free disk < `500 MB`, temp usage > `512 MB`, or single file > `100 MB`.
* **Container Log Rotation:** Capped at `5 MB × 2` files in `docker-compose.yml`.

---

## Optional External Vision LLM Mode (Zero VPS Compute)

For complex bordered forms, nested grids (e.g. character boxes), shaded tables, math formulas (converted to real editable Microsoft Word `<m:oMath>` equations), or difficult scans:

1. Click **`AI 引擎`** in the top bar (or configure `LLM_*` in `.env` so no key is needed in the browser).
2. Choose protocol: **OpenAI-compatible** (OpenAI, OpenRouter, Qwen-VL, NewAPI, Ollama), **Google Gemini**, or **Anthropic Claude**.
3. Enter your Base URL, Vision Model ID, and API Key → click **Test Connection**.
4. Only invoked when you manually select **AI Vision High-Fidelity** on a PDF or photo → Word job. API keys are never written to VPS disk and are wiped from RAM right after each job.

---

## HTTPS Reverse Proxy Example (Caddy — Enables Mobile/Desktop PWA)

```caddyfile
convert.yourdomain.com {
    reverse_proxy 127.0.0.1:8000
}
```
> If using **Nginx**, add `client_max_body_size 110m;` inside your `server {}` block to match the 100 MB upload limit.

---

## Environment Variables (`.env`)

| Variable | Default | Description |
| --- | --- | --- |
| `APP_PASSWORD` | *(empty)* | Set a PIN/password for public VPS deployments (30-day HttpOnly cookie + rate limit) |
| `APP_SECRET_KEY` | *(random)* | Fixed random string to keep logins valid across restarts |
| `PORT` | `8000` | Listen port |
| `MAX_FILE_SIZE_MB` | `100` | Max single upload size (MB) |
| `MAX_TEMP_DIR_MB` | `512` | Max total temp folder size (MB) |
| `MIN_FREE_DISK_MB` | `500` | Minimum free disk safety floor (MB) |
| `FILE_TTL_MINUTES` | `20` | Auto-delete timeout for un-downloaded files (minutes) |
| `CLEANUP_INTERVAL_SECONDS` | `60` | Background sweeper interval (seconds) |
| `JOB_TIMEOUT_SECONDS` | `180` | Max seconds per job before aborting |
| `MAX_QUEUE_SIZE` | `12` | Max queued tasks |
| `LLM_PROVIDER` | `openai` | Optional default LLM protocol: `openai`, `gemini`, or `anthropic` |
| `LLM_BASE_URL` | *(official)* | Optional custom relay / Ollama endpoint |
| `LLM_API_KEY` | *(empty)* | Optional server-side API key (never exposed to browser) |
| `LLM_MODEL` | *(empty)* | Optional Vision model ID (e.g. `gpt-4.1-mini`, `gemini-2.5-flash`, `claude-opus-4-8`) |
| `LLM_MAX_PAGES` | `15` | Max PDF pages per Vision LLM job (protects token spend) |
| `LITEBOX_IMAGE` | — | Image URI for `docker-compose.ghcr.yml` (`ghcr.io/gan12138/litebox:latest`) |
