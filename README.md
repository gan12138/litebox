# LiteBox (輕匣)

English | [繁體中文](./README.zh-TW.md)

**Lightweight all-in-one self-hosted file converter, compressor & zero-CPU browser toolbox built for 1 vCPU / 1 GB RAM VPS.**  
Convert and compress **Documents** (`PDF`, `DOC/X`, `PPT/X`, `TXT`, `CSV`, `HTML`), **Photos** (Apple `HEIC`/`HEIF`, `AVIF`, `WebP`, `JPG`, `PNG`, `BMP`, `ICO`, → `PDF`/`DOCX`), **Audio** (Apple `CAF`, `M4A`, `MP3`, `WAV`, `Opus`, `FLAC`), and **Video** (`MP4`, `MOV`, `MKV`, `WebM`, `AVI`, `TS`, `3GP`, fast lossless remux `-c copy`, animated `GIF`/`WebP`, audio extraction & trimming) — plus a **PyMuPDF PDF Swiss-Army Toolkit**, **100% client-side zero-VPS-CPU Toolbox**, 3-tier accounts, owner admin console with 1C1G health telemetry & audit logs, and optional Vision LLM PDF/Photo → Word reconstruction.

> Personal self-hosted project (no open-source license attached).

---

## Quick Start (One-Command Deploy)

### Option 1: 1C1G VPS — One-Line Docker Run (Pre-built GHCR Image, Zero Build on VPS)
```bash
docker run -d --name litebox --restart unless-stopped \
  -p 8000:8000 \
  -v litebox_db:/app/data/db \
  -e ADMIN_ENABLED=true \
  -e ADMIN_USERNAME="admin" \
  -e ADMIN_PASSWORD="change-your-password" \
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
| **Documents & Text** | `PDF`, `DOC`, `DOCX`, `PPT`, `PPTX`, `TXT`, `CSV`, `HTML` | Mutual conversion + ultra-fast `.TXT` extraction; PDF compression (Ghostscript / PyMuPDF); ZIP-bomb-hardened OOXML media compression; CSV → Word tables; HTML script stripping; PDF → PPTX with Speaker Notes |
| **PDF Swiss-Army Toolkit** | `PDF` & Images | 9 ultra-low-CPU PyMuPDF tools (<1s): **Merge** (2–20 PDFs), **Split / Delete Pages** (`1-3, odd, even, reverse, !2`), **Rotate**, **CJK/EN Diagonal Watermark**, **AES-256 Encrypt / Decrypt**, **Stitched Long Image**, **Strip Metadata**, and **Images → PDF** |
| **PDF → Word** | `PDF` → `DOCX` / `DOC` | 4 selectable modes: **Smart Local** (PyMuPDF + auto per-page offline `PP-OCRv6` for scans/garbled fonts + LaTeX `CMEX` math recovery), **External Vision LLM** (tables, nested grids, shading, native Word OMML equations), **Layout (`pdf2docx`)**, and **Force Local OCR** |
| **Photos** | `HEIC`, `HEIF`, `JPG`, `PNG`, `WebP`, `AVIF`, `GIF`, `BMP`, `TIFF`, `ICO` → image / `.PDF` / `.DOCX` | EXIF orientation & privacy strip, rotation, **auto-trim white borders**, **document scan contrast enhance**, `Ctrl/Cmd+V` clipboard paste; **JPG/PNG/WebP/AVIF/BMP/ICO/PDF run directly in browser (0 upload, 0 VPS CPU)** |
| **Audio / Voice** | `M4A`, `CAF`, `AAC`, `AIFF`, `MP3`, `WAV`, `OGG`, `Opus`, `FLAC`, `AMR`, `WMA` | Apple Voice Memos (`CAF`/`M4A`), `64k`/`32k` mono speech presets (80%+ smaller); **audio → WAV runs 100% locally via Web Audio API** |
| **Video (1C1G Tuned)** | `MP4`, `MOV`, `MKV`, `WebM`, `AVI`, `M4V`, `FLV`, `WMV`, `TS`, `3GP` → `MP4`/`WebM`/`MOV`/`MKV`/`GIF`/`WebP`/`MP3`/`M4A`/`Opus`/`WAV` | **Fast Lossless Remux (`-c copy`, ~0% CPU)**, instant audio extraction, 1-thread low-priority H.264/VP8 presets (`1080p`–`360p`), palette-optimized GIF/WebP, trim & mute, active-job force-cancel with zero orphan processes |
| **Zero-CPU Local Toolbox** | 100% Client-Side (0% VPS CPU) | Lazy-loaded offline PWA suite: Multi-Image → PDF / Long-Image Stitch, ID Card Anti-Theft Watermark live preview, Web Audio Waveform Trimmer, Video Frame Cover Capture, SHA-256/SHA-1 + JPEG EXIF/GPS Privacy Scanner, Pure-JS Offline QR Code (URL/Wi-Fi) + JSON/Base64 |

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

## Accounts, Tiered Quotas & Owner-Only Admin Console

* **3-Tier Role System (SQLite WAL, ~2 MB cache, zero extra containers):**
  * **Guest (unauthenticated):** Configurable low file size cap (default `10 MB`), daily server job quota (default `3/day`), selectable allowed categories (default Photos + Documents), and OCR/LLM disabled by default; browser-local photo conversions remain zero-load.
  * **Registered Member:** Higher file size cap (default `100 MB`), higher daily quota, full categories + offline OCR, and access to the server's **preset Vision LLM** (with per-user & global daily page caps) without exposing the API key. Supports open, invite-code, or closed registration (with optional Email field ready for future verification).
  * **Owner Admin Console (`/admin` or custom `ADMIN_PATH`):** Strictly controlled by server-side `ADMIN_ENABLED=true` + `ADMIN_USERNAME`/`ADMIN_PASSWORD` in `.env` (returns `404` when disabled; `403` for non-admins). Live-edit all guest/member limits, preset LLM credentials (encrypted at rest in SQLite), per-user overrides/toggles, invite codes, and 1C1G storage protection without restarting Docker.
* **Strict Multi-User Isolation & Shared Queue Mode:** Every job is bound to `owner_id` (logged-in user or signed guest cookie); users can only view, download, or delete their own files. All visitors share a single 1C1G worker queue with live-switchable **Priority** (`Admin > Member > Guest`) or **FIFO** scheduling, per-user concurrent pending caps, anonymous live wait-time display, and automatic quota refund when cancelling queued jobs.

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
| `ADMIN_ENABLED` | `false` *(auto `true` if `ADMIN_PASSWORD` set)* | Master switch for the owner-only Admin Console (`false` returns `404`) |
| `ADMIN_USERNAME` | `admin` | Owner admin username |
| `ADMIN_PASSWORD` | *(empty)* | Initial owner admin password (min 6 chars) |
| `ADMIN_PATH` | `/admin` | Optional custom path for the Admin Console (e.g. `/console-9527`) |
| `APP_SECRET_KEY` | *(auto-persisted)* | Fixed secret for signing cookies & encrypting stored LLM API keys |
| `DB_PATH` | `./data/db/litebox.db` | SQLite database path (mount `litebox_db:/app/data/db` in Docker) |
| `PORT` | `8000` | Listen port |
| `MAX_FILE_SIZE_MB` | `100` | Default member max single upload size (MB, live-editable in Admin) |
| `MAX_TEMP_DIR_MB` | `512` | Max total temp folder size (MB, live-editable in Admin) |
| `MIN_FREE_DISK_MB` | `500` | Minimum free disk safety floor (MB, live-editable in Admin) |
| `FILE_TTL_MINUTES` | `20` | Auto-delete timeout for un-downloaded files (minutes, live-editable in Admin) |
| `CLEANUP_INTERVAL_SECONDS` | `60` | Background sweeper interval (seconds) |
| `JOB_TIMEOUT_SECONDS` | `600` | Max seconds per job before aborting (live-editable up to 1800s in Admin) |
| `MAX_QUEUE_SIZE` | `12` | Max queued tasks (live-editable in Admin) |
| `LLM_PROVIDER` | `openai` | Optional default LLM protocol: `openai`, `gemini`, or `anthropic` |
| `LLM_BASE_URL` | *(official)* | Optional custom relay / Ollama endpoint |
| `LLM_API_KEY` | *(empty)* | Optional server-side API key (also configurable & encrypted in Admin) |
| `LLM_MODEL` | *(empty)* | Optional Vision model ID (e.g. `gpt-4.1-mini`, `gemini-2.5-flash`, `claude-opus-4-8`) |
| `LLM_MAX_PAGES` | `15` | Max PDF pages per Vision LLM job (protects token spend) |
| `LITEBOX_IMAGE` | — | Image URI for `docker-compose.ghcr.yml` (`ghcr.io/gan12138/litebox:latest`) |
