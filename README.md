# CGo Voice · CGo 播音工厂

<div align="center">

**广播级零样本声音克隆 · 现代化连线拓扑播音工作台**

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-brightgreen.svg)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115%2B-009688.svg)](https://fastapi.tiangolo.com/)
[![F5-TTS](https://img.shields.io/badge/Model-F5--TTS-orange.svg)](https://github.com/SWivid/F5-TTS)
[![FunASR](https://img.shields.io/badge/ASR-FunASR-blueviolet.svg)](https://github.com/alibaba-damo-academy/FunASR)

[功能特性](#-功能特性) • [全平台硬件加速](#-全平台硬件加速拓扑) • [快速开始](#-快速开始) • [底模管理](#-模型获取与离线部署) • [声音克隆技巧](#-声音克隆最佳实践)

</div>

---

## 🌟 功能特性

1. **广播级零样本声音克隆 (Zero-Shot Voice Cloning)**：
   - 核心搭载 **F5-TTS (Flow Matching 连续流匹配扩散大模型)**，彻底消除传统自回归模型的吞字、早退、破音、机械电音或生硬叹气现象。
   - 仅需提供 **3~10 秒参考音频**及对应台词，即可秒级提取说话人声学特征并复刻高保真音色。
2. **全平台跨平台硬件加速 (Cross-Platform AI Acceleration)**：
   - **NVIDIA GPU (CUDA)**：原生支持半精度 (FP16)，短语生成实测 **RTF < 0.05**（数十毫秒级吞吐响应）。
   - **Apple Silicon (Metal MPS)**：原生支持 M1 / M2 / M3 / M4 芯片统一内存与 Metal 硬件加速。
   - **多核 CPU 模式**：内置算力感知，纯 CPU 模式自适应切换至 16 步高速求解，低配普通 PC 亦可顺畅运行。
3. **Office Ribbon 现代化播音工坊界面**：
   - **连线搭线网络 (Wiring Canvas)**：无限边界自由画布，支持多车站、多支路并联连线并批量生成播音音频。
   - **短语表格清单 (Phrases Table)**：工程化清单视图，支持行内快速试听、分段管理与母带合并。
   - **声音克隆中心 (Voice Studio)**：支持麦克风 5 秒实时录音（带动态频谱波形）或本地音频上传，集成 FunASR 工业级离线台词自动对齐。
   - **经典长文本朗读 (Text Reader)**：支持长篇文本智能标点切句与流式生成流水线。
4. **一键式声学底模管理中心 (Model Hub)**：
   - 内置模型健康探测器，提供 **ModelScope (国内极速镜像)** 与 HuggingFace 官方源切换，支持一键带进度条下载与离线手动导入。

---

## 💻 全平台硬件加速拓扑

| 硬件平台 | 加速驱动 | 计算精度 | 推理延迟 (RTF) | 显存/内存推荐 | 状态 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **NVIDIA 显卡 (x86 Linux / Windows)** | CUDA 11.8 / 12.x | FP16 半精度 | **< 0.05** (极速) | 4GB+ VRAM (RTX 30/40系等) | 🟢 官方推荐 |
| **Apple Silicon (Mac M系列)** | Metal MPS | FP32 / Fallback | **0.2 ~ 0.4** (秒级) | 8GB+ 统一内存 (M1~M4) | 🟢 原生支持 |
| **通用 CPU (Intel / AMD / 老款)** | 多核 OpenMP / AVX | FP32 (16 步降级) | **1.2 ~ 2.0** (平稳) | 8GB+ 系统内存 | 🟡 自适应兼容 |

---

## 🚀 快速开始

### 1. 环境准备
推荐使用 Python 3.10 或更高版本，建议安装轻量极速包管理工具 [uv](https://github.com/astral-sh/uv)（可选但强烈推荐）：
```bash
# macOS / Linux 安装 uv (可选)
curl -LsSf https://astral.sh/uv/install.sh | sh

# Windows PowerShell 安装 uv (可选)
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

### 2. 一键启动

#### 🍎 macOS / 🐧 Linux 用户：
```bash
git clone https://github.com/<your-username>/CGo-Voice.git
cd CGo-Voice
chmod +x start.sh
./start.sh
```

#### 🪟 Windows 用户：
直接双击运行根目录下的 `start.bat`，或者在终端执行：
```bat
git clone https://github.com/<your-username>/CGo-Voice.git
cd CGo-Voice
start.bat
```

启动完成后，用浏览器访问播音工作台：
👉 **http://127.0.0.1:7860**

---

## 📦 模型获取与离线部署

系统运行依赖两组核心预训练大模型：
1. **F5-TTS 连续流匹配主模型** (`SWivid/F5-TTS`，约 1.2GB) 及 Vocos 声码器 (`charactr/vocos-mel-24khz`，约 50MB)
2. **FunASR 工业级台词转录模型** (`paraformer-zh`，约 800MB)

### 获取方式 A：Web 工作台一键下载（推荐）
打开浏览器进入工作台，点击底部状态栏 **【底模管理中心】**，选择国内镜像源，点击 **“一键高速下载全部底模”**，即可在界面中直观查看下载进度条。

### 获取方式 B：命令行预检与预载
在启动服务前，亦可通过脚本预先下载模型：
```bash
# 检查本地模型是否存在
python download_models.py --check-only

# 一键高速下载（默认使用国内镜像节点）
python download_models.py
```

### 获取方式 C：离线机房 / 内网环境手动部署
若目标服务器处于无法连通公网的环境，可提前在联网机器下载权重，直接将缓存文件夹拷贝至对应目录：
- F5-TTS / Vocos：存放在 `~/.cache/huggingface/hub/`
- FunASR：存放在 `~/.cache/modelscope/`

---

## 💡 声音克隆最佳实践

为获得最佳音质复刻效果，请注意以下关键细节：
1. **录音时长**：建议在 **3 秒 ~ 10 秒** 之间（太短声学特征不足，太长容易引入背景杂音）。
2. **环境静音**：尽量在安静环境下录制，避免回音、风噪和环境人声。
3. **参考台词精准对齐**：参考音频里说了什么字，参考文本就要一字不差地输入进去（可使用系统内置的 **“自动识别台词”** 功能快速转录）。
4. **语速与情感**：参考音频中的语调、情绪与断句节奏会被大模型学习迁移，建议录制与目标应用场景相符的自然语气。

---

## 🛠️ 项目结构

```text
CGo-Voice/
├── server.py              # FastAPI 主后端 (全平台硬件探针、流匹配调度、音色管理 API)
├── download_models.py     # 声学大模型探测器与镜像下载引擎
├── voices_manager.py      # 音色库元数据与持久化管理
├── requirements.txt       # 统一跨平台 Python 运行依赖清单
├── start.sh               # macOS / Linux 一键自适应启动脚本
├── start.bat              # Windows 一键自适应启动批处理脚本
├── static/                # 现代化 Web 前端工作台
│   ├── index.html         # Ribbon 功能区、画布连线网络与底模管理弹窗
│   ├── app.js             # 拓扑连线状态机、硬件探针与音频渲染逻辑
│   ├── style.css          # 暗黑玻璃拟态与微软 Office 标准主题样式
│   └── cgoui/             # CGoUI 标准组件库
└── voices/                # 用户音色与参考音频存储目录
```

---

## 📄 开源许可证

本项目基于 [MIT 许可证](LICENSE) 开源发布。所依赖的核心声学模型及组件遵循各自的开源协议（F5-TTS / FunASR）。
