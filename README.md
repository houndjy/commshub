# CommsHub — Live Intercom AI & Show Control Hub

> **Built with AI** · Open-source multi-channel live intercom captioning, on-device translation, crew collaboration, and OSC/MIDI show control hub for **macOS (Apple Silicon)** and **Windows (x64)** — with zero-install web viewers for Windows, iOS, Android, and OBS/Multiviewers.

---

## Key Features

- **Scalable Multi-Channel Audio (`8×8` up to `32×32` = 64ch + Dedicated `OP-MIC`)**
  - Works with any CoreAudio-compatible multi-channel USB interface, **Dante Virtual Soundcard (DVS)**, AES67, MADI, or virtual loopback (e.g., bridging Clear-Com, Riedel, LAON, RTS, or house consoles).
  - Opens devices at native broadcast sample rates (**48kHz / 44.1kHz / 96kHz**) with vectorized polyphase downsampling to 16kHz (~1ms for 64 channels on Apple Silicon).
  - Per-channel DSP (`Intercom 4W`, `Speech+Music`, `Clean Mic`), adaptive VAD, overlapping speech detection, and 4-wire cross-channel echo suppression.
  - Independent **`OP-MIC`** stream for the Mac operator (plus **`1:1 ISOL MIC`** for private isolated voice DM without leaking to the main show timeline).
- **On-Device Local AI (Zero API Key Needed) + Cloud Hybrid**
  - **macOS Apple Silicon**: `mlx-whisper` (`whisper-large-v3-turbo`) + `mlx-lm` (`Qwen3.5-4B/9B`, `TranslateGemma 4B`, `Gemma 4 E4B/12B/26B-A4B` 4-bit) on a single priority MLX GPU queue (`STT Final (1) > Draft (2) > Translation (3)`).
  - **Windows / Linux (x64)**: `faster-whisper` (NVIDIA CUDA GPU or CPU) + local **Ollama** (`qwen3.5:4b/9b`, `translategemma:4b`, `gemma4:e4b/12b/26b`).
  - **Optional Cloud Hybrid**: Plug in Deepgram, OpenAI, Gemini, or DeepL API keys for `Online First → Auto Local Fallback` or `Local First → Cloud Fallback`.
- **Crew Collaboration, Overlays & Show Control**
  - **Zero-Install LAN & External Web Viewers**: Windows, iPad, and iPhone browsers connect with per-viewer language & channel filtering, Crew Chat, **CALL red-flash alerts + Ack tracking**, **Overseas ↔ Domestic** interpreter mode, and private **1:1 Crew DM**.
  - **One-Click External HTTPS**: Built-in `cloudflared` (Cloudflare Quick Tunnel) toggle with proxy-aware security isolation and **Room PIN** entry gate (`default: 0000`) + **Operator Password** (`default: 1234`).
  - **Privacy-First RAM Instant Replay**: Rolling 60s WAV ring buffer in RAM only (zero audio written to disk) so crew can replay missed lines instantly.
  - **Show Control**: Show-Term Glossary, `Standby → Ready → GO → HOLD` Cue HUD, **Bidirectional OSC over IP** (DiGiCo, QLab, grandMA, Bitfocus Companion), **CoreMIDI**, OBS/vMix transparent overlay (`/overlay`), SQLite WAL crash recovery, and `.txt` / `.srt` / `.csv` / `.json` export.

## Quick Start (macOS Apple Silicon)

```bash
# 1. Create Python 3.11 environment & install backend dependencies
uv venv .venv --python 3.11
uv pip install --python .venv/bin/python -r backend/requirements.txt

# 2. Build frontend bundle
cd frontend && npm install && npm run build && cd ..

# 3. Build native macOS desktop app (CommsHub.app)
bash macos_app/build_app.sh
```

Double-click **`CommsHub.app`** (or run `./start.command`).

> **Downloaded `CommsHub-macOS-arm64.zip` from GitHub Releases?**
> macOS Gatekeeper (App Translocation) quarantines downloaded `.app` bundles, which can prevent `CommsHub.app` from finding the sibling `.venv` / `backend` folder (`Server response timed out`). Run the following once inside the extracted folder before launching:
> ```bash
> uv venv .venv --python 3.11
> uv pip install --python .venv/bin/python -r backend/requirements.txt
> xattr -cr CommsHub.app start.command
> ```

## Quick Start (Windows 10/11 Server)

```powershell
# Option A: Run directly from source (auto-sets up .venv + launches native Edge WebView2 window & tray)
.\start_windows.bat

# Option B: Build standalone double-click CommsHub.exe
powershell -ExecutionPolicy Bypass -File .\windows_app\build_windows.ps1
```
- Local STT uses **`faster-whisper`** (auto-detects NVIDIA CUDA GPU, falls back to CPU `int8`).
- Optional local translation uses **[Ollama](https://ollama.com/)** (`ollama pull qwen3.5:4b`), or configure Cloud API keys (Gemini / OpenAI / DeepL) in Settings.
- You can also trigger the **`Build Windows Server (.exe)`** GitHub Actions workflow to download a ready-to-run `CommsHub-Windows-x64.zip`.

- **Host Operator**: `http://127.0.0.1:8765`
- **LAN Viewers (Windows / iOS / Android)**: `http://<Host-LAN-IP>:8765`
- **OBS / Multiviewer Transparent Overlay**: `http://<Host-LAN-IP>:8765/overlay?lang=ko&mode=trans_first&lines=4&font=26&pin=0000`
- **Security Note**: Change the default **Room PIN (`0000`)** and **Operator Password (`1234`)** in **Settings** before opening external Cloudflare access.

---

## 한국어 안내 (Korean)

> **AI 제작 프로젝트** · Apple Silicon Mac을 메인 서버로 사용하여 다채널 방송·공연 인터콤(Clear-Com, Riedel, LAON, RTS, Dante, USB 오디오 인터페이스 등)의 실시간 음성 전사·번역, 크루 협업, OSC/MIDI 쇼 컨트롤을 통합 제공하는 오픈소스 허브입니다.

### 주요 기능
- **확장형 다채널 오디오 (`8×8` ~ `32×32` 64ch + 전용 `OP-MIC`)**: 48kHz/44.1kHz/96kHz 네이티브 클럭 자동 오픈 및 16kHz 실시간 리샘플링, 4-Wire 크로스토크 중복 억제, 동시 발화 감지
- **M4/Apple Silicon 내장 AI + 하이브리드**: 외부 API 키 없이 `mlx-whisper` + `mlx-lm` 로컬 실행, 전사 최우선 → 번역 후행 2단계 우선순위 GPU 큐, 선택적 클라우드(Deepgram/OpenAI/Gemini/DeepL) 폴백
- **무설치 멀티플랫폼 웹 뷰어 & 외부 접속**: Windows·아이폰·아이패드 브라우저 실시간 수신, **1단계 Room PIN(기본 `0000`) → 2단계 크루 역할 선택**, 오퍼레이터 비밀번호 잠금(기본 `1234`), 원클릭 **Cloudflare Tunnel 외부 HTTPS 링크**, **1:1 프라이빗 DM + Mac 전용 `ISOL MIC`**
- **현장 도구 & 장비 연동**: RAM 60초 즉시 다시 듣기(디스크 무저장), CALL 적색 점멸 + Ack 추적, `Standby → GO` 큐 HUD, 양방향 OSC(DiGiCo/QLab/Companion) & CoreMIDI, OBS/멀티뷰어 투명 오버레이(`/overlay`), SQLite WAL 크래시 복구 및 `.txt`/`.srt`/`.csv`/`.json` 내보내기

### 실행 방법
- **macOS (Apple Silicon)**:
  - 소스 빌드: 위 Quick Start 명령으로 `.venv`, 프론트엔드, `CommsHub.app`을 빌드한 뒤 Finder에서 **`CommsHub.app`**을 더블클릭하면 터미널 창 없이 전용 앱과 상단 메뉴바(`🎙️ CommsHub`)가 실행됩니다.
  - **GitHub 릴리즈(`CommsHub-macOS-arm64.zip`) 다운로드 실행 시**: 브라우저로 받은 파일은 macOS 보안 격리(App Translocation) 때문에 `CommsHub.app`이 옆의 `.venv`·`backend` 폴더를 찾지 못해 **서버 응답 시간 초과**가 발생할 수 있습니다. 압축을 푼 폴더에서 최초 1회 아래 명령을 실행한 뒤 `CommsHub.app`을 실행해 주세요.
    ```bash
    uv venv .venv --python 3.11
    uv pip install --python .venv/bin/python -r backend/requirements.txt
    xattr -cr CommsHub.app start.command
    ```
- **Windows (10/11)**: **`start_windows.bat`**를 더블클릭해 바로 실행하거나, `windows_app\build_windows.ps1`(또는 GitHub Actions **`Build Windows Server (.exe)`**)로 독립 실행형 **`CommsHub.exe`**를 빌드할 수 있습니다. (로컬 STT: `faster-whisper` CUDA/CPU 자동 감지, 로컬 번역: `Ollama` 또는 클라우드 API)
- 외부 접속(`외부 링크` 버튼) 사용 전 **설정** 탭에서 기본 **Room PIN(`0000`)**과 **오퍼레이터 비밀번호(`1234`)**를 꼭 변경해 주세요.
