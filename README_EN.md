<p align="center">
  <img src="./static/cgovoice.png" alt="CGo Voice Logo" width="96" height="96">
</p>

<h1 align="center">CGo Voice · Central Go Voice Factory</h1>

<p align="center">
  <strong>Broadcast-Grade Zero-Shot Voice Cloning · Modern Topological Wiring Voice Workbench</strong>
</p>

<p align="center">
  <a href="./README.md">简体中文</a> • <strong>English</strong>
</p>

<p align="center">
  <a href="./LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="License"></a>
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/Python-3.10%2B-brightgreen.svg" alt="Python 3.10+"></a>
  <a href="https://fastapi.tiangolo.com/"><img src="https://img.shields.io/badge/FastAPI-0.115%2B-009688.svg" alt="FastAPI"></a>
  <a href="https://github.com/SWivid/F5-TTS"><img src="https://img.shields.io/badge/Model-F5--TTS-orange.svg" alt="F5-TTS"></a>
  <a href="https://github.com/alibaba-damo-academy/FunASR"><img src="https://img.shields.io/badge/ASR-FunASR-blueviolet.svg" alt="FunASR"></a>
  <a href="https://github.com/CGo-Project/CGo-Voice"><img src="https://img.shields.io/badge/GitHub-CGo--Voice-181717.svg?logo=github" alt="GitHub"></a>
  <img src="https://img.shields.io/badge/Platform-CUDA%20%7C%20MPS%20%7C%20CPU-success.svg" alt="Hardware Acceleration">
  <a href="./CONTRIBUTING.md"><img src="https://img.shields.io/badge/PRs-welcome-brightgreen.svg" alt="PRs Welcome"></a>
</p>

<p align="center">
  <a href="#overview">Overview</a> •
  <a href="#key-features">Key Features</a> •
  <a href="#hardware-acceleration-topology">Hardware Matrix</a> •
  <a href="#quick-start">Quick Start</a> •
  <a href="#beginner-manual">Beginner Manual</a> •
  <a href="#voice-cloning-best-practices">Voice Cloning Tips</a> •
  <a href="#wiring-canvas--batch-synthesis">Wiring Canvas</a> •
  <a href="#pretrained-models--offline-deployment">Model Hub</a> •
  <a href="#architecture">Architecture</a> •
  <a href="#restful-api-reference">API Reference</a> •
  <a href="#community">Community</a> •
  <a href="#license--ethical-ai-declaration">Licensing & Ethics</a>
</p>

---

## Overview

**CGo Voice (Central Go Voice Factory)** is a modern acoustic cloning and broadcast production workbench designed for broadcast-grade train and station voice announcements, multi-character narration, and industrial-grade speech synthesis.

At its core, CGo Voice is powered by **F5-TTS (Flow Matching Diffusion Transformer)**, eliminating typical drawbacks of autoregressive models such as slurred words, hallucinated sighs, premature terminations, or unnatural robotic glitches. Providing only **3 to 10 seconds of clear reference audio** extracts the speaker's vocal characteristics and faithfully recreates their unique timbre and pacing in seconds.

The platform introduces an innovative **Microsoft Office Ribbon UI** combined with an infinite **Wiring Canvas (Topological DAG Flow)**. Users can assemble phrase nodes, link parallel branches, and batch-synthesize entire subway line or transit announcement packages in one click.

> [!IMPORTANT]
> **🛡️ Ethical AI Voice Cloning & Local-First Privacy Commitment**:  
> Human voice is a biometric personality attribute strictly protected by international and domestic privacy laws. **CGo Voice strictly forbids any unauthorized voice impersonation, phone scamming, deepfake fraud, or non-consensual voice cloning.**  
> CGo Voice is designed **Local-First**: all model inference and audio processing run strictly on the user's local hardware without uploading voiceprints or transcripts to any remote server.

---

## Key Features

- **Broadcast-Grade Zero-Shot Voice Cloning**:
  - Leverages F5-TTS continuous flow-matching diffusion and the Vocos neural vocoder. High-fidelity 48kHz PCM output from a 3~10 second audio clip.
- **Cross-Platform Hardware Perception & Acceleration**:
  - Automatic detection of **NVIDIA GPU (CUDA FP16)**, **Apple Silicon (Metal MPS unified memory)**, or **Multi-core CPU (AVX/OpenMP with 16-step solver)**.
- **Infinite Wiring Canvas**:
  - Connect station announcement nodes via fluid Bézier cables. Solves directed acyclic graphs (DAG) to automatically expand shared prefixes, variable station names, and transfer warnings into batch-generated announcement branches.
- **Phrases Table & Master Studio**:
  - High-efficiency tabular view synchronized with canvas cards. In-line audition, segment management, and one-click stitching into WAV and ZIP master archives.
- **Integrated Voice Studio**:
  - In-browser microphone recording with real-time audio spectrum visualization or audio file upload. Integrated **FunASR** offline speech recognition for automatic prompt alignment.
- **Classic Long-Text Reader**:
  - Smart punctuation segmenter and streaming generation pipeline for narrating long essays, lecture transcripts, and official reports.
- **One-Click Pretrained Model Hub**:
  - Built-in model health probe with seamless switching between **HF-Mirror / ModelScope (fast China mirrors)** and HuggingFace, complete with progress tracking and air-gapped offline support.
- **Microsoft Office Ribbon UI System**:
  - Implements **CGoUI** native Web Components and `/all-emil` spring micro-interactions, complete with dark/light themes and anti-flicker protection.

---

## 💻 Hardware Acceleration Topology

The built-in hardware probe (`_detect_hardware_cached`) automatically detects and configures optimal precision and solver steps:

| Platform | Acceleration Driver | Precision | Real-Time Factor (RTF) | Recommended Memory | Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **NVIDIA GPU (x86 Linux / Windows)** | CUDA 11.8 / 12.x native | FP16 Half | **< 0.05** (Ultra-fast) | 4GB+ VRAM (RTX 30/40 series) | 🟢 Recommended |
| **Apple Silicon (Mac M1 ~ M4)** | Metal MPS + Unified Memory | FP16 / Fallback | **0.2 ~ 0.4** (Seconds) | 8GB+ Unified Memory | 🟢 Native Support |
| **General CPU (Intel / AMD / Legacy)** | Multi-core OpenMP / AVX | FP32 (16-step mode) | **1.2 ~ 2.0** (Steady) | 8GB+ System RAM | 🟡 Adaptive Mode |

---

## 🚀 Quick Start

### 1. Prerequisites
Python 3.10 or higher is recommended. Installing [uv](https://github.com/astral-sh/uv) significantly accelerates dependency resolution:

```bash
# macOS / Linux (install uv)
curl -LsSf https://astral.sh/uv/install.sh | sh

# Windows PowerShell (install uv)
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

### 2. One-Click Launch

#### 🍎 macOS / 🐧 Linux:
```bash
git clone https://github.com/CGo-Project/CGo-Voice.git
cd CGo-Voice
chmod +x start.sh
./start.sh
```

#### 🪟 Windows:
Double-click `start.bat` or run:
```bat
git clone https://github.com/CGo-Project/CGo-Voice.git
cd CGo-Voice
start.bat
```

Open your browser and navigate to:  
👉 **http://127.0.0.1:7860**

---

## 📖 Beginner Manual & Detailed Guides

- **[🚀 Beginner Quickstart Manual (QUICKSTART.md)](./QUICKSTART.md)**: Zero-to-hero tutorial on cloning voices, using the wiring canvas, and troubleshooting.
- **[🎙️ Voice Cloning & Acoustic Optimization Guide (docs/VOICE_CLONING_GUIDE.md)](./docs/VOICE_CLONING_GUIDE.md)**: Professional recording tips, noise suppression, prompt alignment, and emotional style transfer.
- **[⚡ Hardware Deployment & Production Tuning (docs/HARDWARE_DEPLOYMENT.md)](./docs/HARDWARE_DEPLOYMENT.md)**: CUDA FP16, Apple Silicon MPS, Docker containers, and air-gapped server configurations.
- **[🛡️ AI Safety, Ethics & Personality Rights Code (docs/AI_SAFETY_AND_ETHICS.md)](./docs/AI_SAFETY_AND_ETHICS.md)**: Legal boundaries, biometric consent, and anti-fraud protocols.

---

## 💡 Voice Cloning Best Practices

1. **Optimal Length**: Keep reference audio between **3 and 10 seconds** (too short lacks acoustic richness; too long introduces noise and breath artifacts).
2. **Noise Control**: Record in a quiet room. Avoid microphone clipping, echo/reverberation, keyboard clicks, or fan noise.
3. **Exact Prompt Alignment**: The reference text input must match the exact spoken words in the reference audio (use the **Auto-Transcribe** feature with FunASR).
4. **Pacing and Delivery**: The diffusion model inherits cadence, tone, and emotional intensity from the reference. Use an authoritative broadcasting tone for transit announcements and a natural speaking tone for audiobooks.

---

## 🔌 Wiring Canvas & Batch Synthesis

In traditional audio workflows, producing hundreds of route announcements requires repetitive manual recording or manual splicing. CGo Voice introduces directed acyclic graph (DAG) routing:

```text
[ Shared Prefix (A) ] ──┬──> [ Station 1: Central (C1) ] ──┬──> [ Transfer Suffix (B) ] ==> Route 1
                        ├──> [ Station 2: Town Hall (C2) ] ──┤                          ==> Route 2
                        └──> [ Station 3: Wynyard (C3) ]   ──┘                          ==> Route 3
```

- **Interactive Wiring**: Drag ports to generate smooth Bézier cables that snap to phrase ports.
- **Transit Templates**: Click **Load Subway Template** on the Ribbon to populate standard `A -> C1..C4 -> B` structures.
- **Batch Synthesis**: Click **Batch Synthesize Branches** to automatically derive all distinct paths and synthesize audio via the flow-matching pipeline.
- **Master Export**: Download individual branch audios or a single combined master archive (`.zip`).

---

## 📦 Pretrained Models & Offline Deployment

CGo Voice depends on two model suites:
1. **F5-TTS Flow Matching Model** (`SWivid/F5-TTS`, ~1.2GB) & Vocos vocoder (`charactr/vocos-mel-24khz`, ~50MB)
2. **FunASR Industrial Transcription Model** (`paraformer-zh`, ~800MB)

### Method 1: Web Model Hub (Recommended)
Click **Model Hub** in the bottom status bar, choose a download mirror, and click **Download All Models** with real-time visual progress.

### Method 2: Command Line Pre-check
```bash
# Check local status
python download_models.py --check-only

# Fast download from China mirrors (hf-mirror.com + ModelScope)
python download_models.py
```

### Method 3: Air-Gapped Offline Deployment
For offline servers without internet access, pre-download weights on a connected machine and copy the cache folders:
- F5-TTS / Vocos: place in `~/.cache/huggingface/hub/`
- FunASR: place in `~/.cache/modelscope/`

---

## 🛠️ Architecture

```text
CGo-Voice/
├── server.py              # FastAPI backend (hardware probe, flow matching inference, wiring engine)
├── download_models.py     # Model detector & mirror download engine (HF-Mirror / ModelScope / HuggingFace)
├── voices_manager.py      # Voice library metadata and reference audio persistence
├── text_normalizer.py     # Chinese TTS text normalizer (numbers, dates, transit lines, punctuation)
├── requirements.txt       # Cross-platform Python dependencies
├── start.sh               # macOS / Linux one-click launch script
├── start.bat              # Windows one-click batch script
├── LICENSE                # Multi-tier open source license & ethical AI declaration (MIT)
├── CONTRIBUTING.md        # Community contribution guide & developer conventions
├── QUICKSTART.md          # Beginner-friendly practical guide
├── AGENTS.md              # AI Coding Agent workflow & architectural guidelines
├── docs/                  # In-depth technical guides
│   ├── VOICE_CLONING_GUIDE.md      # Voice cloning & acoustic optimization guide
│   ├── HARDWARE_DEPLOYMENT.md      # Hardware acceleration & production deployment
│   ├── AI_SAFETY_AND_ETHICS.md     # AI safety, ethics & biometric personality rights
│   └── API_DOCUMENTATION.md        # RESTful API & graph topology protocol
├── static/                # Modern Web production workbench (Pure Native Web Standards)
│   ├── index.html         # Ribbon UI, wiring canvas, phrase table, mobile companion & dialogs
│   ├── app.js             # Global state, hardware/model probes, voice recording & playback
│   ├── graph.js           # Freeform infinite canvas, Bézier wires & DAG topology solver
│   ├── mobile.js          # Mobile companion shell, offline queue & LAN/remote pairing
│   ├── style.css          # Dark glassmorphism, Office ribbon theme, responsive & mobile styles
│   ├── readme.html        # Embedded interactive feature and open-source documentation
│   ├── privacy.html       # Local-first privacy and biometric protection policy
│   ├── cgovoice.png       # Application logo (300x300)
│   ├── cgovoice2.png      # Apple touch icon
│   ├── favicon.ico        # Browser favicon
│   └── cgoui/             # CGoUI Web Components design system
├── tests/                 # Automated regression test suite
│   └── test_core.py       # Text normalizer, DAG solver, voice manager & API security tests
├── voices/                # Stored voice profiles & reference audio samples
└── outputs/               # Generated branch audios, segment slices, and exported master ZIPs
```

---

## 📡 RESTful API Reference

| Endpoint | Method | Description | Parameters / Payload |
| :--- | :---: | :--- | :--- |
| `/api/status` | `GET` | Server status and hardware probe details | Returns `device`, `device_name`, `engine`, `acceleration`, `models_ready` |
| `/api/models/status` | `GET` | Status of F5-TTS, Vocos, and FunASR weights | Returns `all_ready` and `f5_tts` / `vocos` / `asr` details |
| `/api/models/download`| `POST`| Trigger background model download | Form field `mirror` (e.g. `"https://hf-mirror.com"` or `""` for official) |
| `/api/models/progress`| `GET` | Query background model download progress | Returns `status`, `message`, `progress` (0–100) |
| `/api/voices` | `GET` | List all available cloned voices | Returns array of voice objects |
| `/api/voices` | `POST`| Upload and register new cloned voice | `multipart/form-data`: `name`, `prompt_text`, `audio_file` |
| `/api/voices/{voice_id}`| `DELETE`| Delete a custom cloned voice | Path param `voice_id` |
| `/api/voices/clear` | `POST`| Remove all custom voices (keep presets) | Returns remaining preset voices |
| `/api/voices/reset` | `POST`| Restore default preset voice library | Removes custom WAVs and resets metadata |
| `/api/transcribe` | `POST`| Speech-to-text alignment via FunASR | `multipart/form-data`: `audio_file`, returns `text` |
| `/api/phrase/realtime`| `POST`| Low-latency realtime WAV synthesis | JSON: `text`, `voice_id`, `speed`, `quality` (`ultra`/`fast`/`standard`) |
| `/api/phrase/preview` | `POST`| Single-phrase preview synthesis | JSON: `text`, `voice_id`, `speed`, returns `audio_url` |
| `/api/synthesize` | `POST`| Submit async long-text synthesis task | JSON: `text`, `voice_id`, `speed`, returns `task_id` & `segments` |
| `/api/tasks/{task_id}`| `GET` | Query task execution status | Returns `progress`, `status`, `audio_url` / `branches` |
| `/api/graph/synthesize`| `POST`| Submit wiring DAG and batch generate | JSON: `nodes`, `edges`, `branches`, `global_voice_id`, `global_speed` |
| `/api/graph/export-zip/{task_id}`| `GET` | Export all synthesized branches as ZIP | Returns downloadable `.zip` archive |
| `/api/mobile/drafts` | `GET` | List mobile companion path/take drafts | Returns up to 30 recent `drafts` |
| `/api/mobile/drafts/path`| `POST`| Push mobile path draft to desktop inbox | JSON: `title`, `nodes`, `edges`, `summary` |
| `/api/mobile/drafts/take`| `POST`| Upload mobile take recording (48kHz WAV) | `multipart/form-data`: `title`, `transcript`, `phrase_label`, `audio_file` |
| `/api/mobile/drafts/{draft_id}`| `DELETE`| Delete a mobile draft and its WAV file | Path param `draft_id` |

> **LAN & Token Protection**: Launch with `--lan` to listen on `0.0.0.0` for mobile companion access, and optionally pass `--token <secret>` (or set `CGOVOICE_TOKEN`) to require `X-CGo-Token` / `Authorization: Bearer` authentication. See [API Documentation](./docs/API_DOCUMENTATION.md).

---

## 💬 Community & Technical Support

- **GitHub Repository**: [https://github.com/CGo-Project/CGo-Voice](https://github.com/CGo-Project/CGo-Voice)
- **GitHub Issues & Discussions**: [https://github.com/CGo-Project/CGo-Voice/issues](https://github.com/CGo-Project/CGo-Voice/issues) — We welcome bug reports, feature suggestions, and discussions!

---

## 🤝 Contributing

We warmly welcome community contributions! Please review **[CONTRIBUTING.md](./CONTRIBUTING.md)** for our coding standards, hardware testing practices, and PR submission checklist.

---

## Acknowledgements

- **[F5-TTS](https://github.com/SWivid/F5-TTS)**: Yushen Chen and the research team for the non-autoregressive Flow Matching diffusion architecture.
- **[Vocos](https://github.com/charactr-platform/vocos)**: Charactr team for the ultra-fast neural Mel vocoder.
- **[FunASR](https://github.com/alibaba-damo-academy/FunASR)**: Alibaba DAMO Academy Speech Lab for industrial-grade speech transcription.
- **[FastAPI](https://fastapi.tiangolo.com/)**: Tiangolo for the modern, high-performance async Python Web framework.
- **[CGoUI](https://github.com/CGo-Project/CGo-OpenMap)**: The Central Go design system and native Web Component ecosystem.
- **Central Go Community**: All contributors, testers, and transit broadcast enthusiasts across the GitHub open source community.

---

## 📄 License & Ethical AI Declaration

1. **Source Code & Web Workbench**: Licensed under the **[MIT License](./LICENSE)**.
2. **Upstream Models**: F5-TTS (MIT), Vocos (Apache 2.0), FunASR (Apache 2.0) are governed by their respective licenses.
3. **Ethical AI Guardrails**: Unauthorized impersonation, voice theft, telecommunication fraud, and illegal deepfakes are strictly prohibited. Local-first execution protects user voice biometric privacy.
4. **Trademarks**: CGo Voice and Central Go branding assets are trademarks of the Central Go Project.
