<p align="center">
  <img src="./static/cgovoice.png" alt="CGo Voice Logo" width="96" height="96">
</p>

<h1 align="center">CGo Voice · CGo 播音工厂</h1>

<p align="center">
  <strong>广播级零样本声音克隆 · 现代化连线拓扑播音工作台</strong>
</p>

<p align="center">
  <strong>简体中文</strong> • <a href="./README_EN.md">English</a>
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
  <a href="#项目简介">项目简介</a> •
  <a href="#核心特性">核心特性</a> •
  <a href="#全平台硬件加速拓扑">硬件加速</a> •
  <a href="#快速开始">快速开始</a> •
  <a href="#新手入门与实操手册">新手手册</a> •
  <a href="#声音克隆最佳实践">克隆技巧</a> •
  <a href="#连线搭线网络与批量拓扑播音">连线网络</a> •
  <a href="#模型获取与离线部署">模型管理</a> •
  <a href="#项目架构">项目架构</a> •
  <a href="#restful-api-接口">API 接口</a> •
  <a href="#社区与技术交流">社区交流</a> •
  <a href="#开源许可协议与安全伦理声明">开源与伦理</a>
</p>

---

## 项目简介

**CGo Voice (CGo 播音工厂)** 是一款面向广播级播音、轨道交通智能语音导向、多角色配音以及工业级语音合成场景的现代化声音克隆与播音工作台。

系统底层核心搭载 **F5-TTS 连续流匹配 (Flow Matching) 扩散大模型**，彻底告别传统自回归 TTS 模型频发的“吞字、漏字、早退、破音、机械电音或生硬叹气”痛点。仅需提供 **3~10 秒参考音频**，即可秒级提取说话人的高保真声学特征并复刻其独特音色与语气。

工作台创新性地将**微软 Office Ribbon 现代化功能区**与**无边界连线搭线网络 (Wiring Canvas)** 相结合：用户可像搭积木一样自由创建短语节点、连接多条支路逻辑，一键批量推导并生成整条地铁线路或车站全套广播母带，大幅降低工程化播音部署与音频剪辑成本。

> [!IMPORTANT]
> **🛡️ AI 声音克隆安全伦理与本地隐私承诺**：  
> 声音属于受法律严格保护的自然人人格权。**本项目严禁用于任何电信诈骗、虚假身份冒充、非法造谣或未经原声说话人明确许可的声音克隆行为！**  
> CGo Voice 秉持**本地优先 (Local-First)** 隐私原则，所有声学推理与音频生成均在用户本地算力设备中闭环运行，绝不向任何云端服务器回传或存储用户的声音样本数据。

---

## 核心特性

- **广播级零样本声音克隆 (Zero-Shot Voice Cloning)**：
  - 基于 F5-TTS 连续流匹配扩散大模型与 Vocos 神经声码器，仅需 3~10 秒极短参考样本即可高精度克隆说话人音色，音质达到 48kHz PCM 广播级保真度。
- **全平台跨平台硬件感知加速 (Cross-Platform Acceleration)**：
  - 动态硬件探针感知：自动识别并启用 **NVIDIA GPU (CUDA FP16)**、**Apple Silicon (Metal MPS 统一内存)** 或 **多核 CPU (AVX/OpenMP 16 步加速求解)**，在各操作系统均能实现开箱即用。
- **无边界连线搭线网络 (Wiring Canvas)**：
  - 无限视口自由画布，支持短语节点拖拽排布、电线端口自由吸附搭接、支路自动拓扑求解与批量并发合成，特别契合城市轨道交通“前导句 ➔ 站名分支 ➔ 换乘提示 ➔ 后缀提示”的复杂播音链路。
- **短语表格清单与母带管理 (Phrases Table & Master Studio)**：
  - 工程化清单视图，支持短语卡片与表格双向实时联动，支持行内一键快速试听、分段管理，以及一键自动缝合母带并导出标准 WAV 与完整 ZIP 压缩包。
- **声音克隆录音棚 (Voice Studio)**：
  - 支持浏览器端麦克风 5 秒实时录音（配备动态频谱波形指示器）或本地音频文件上传，无缝集成 **FunASR 工业级离线转录组件**，实现参考台词的一键精准文字对齐。
- **经典长文本朗读 (Text Reader)**：
  - 面向小说讲座、文稿与长篇通报的智能分句器，提供标点符号自适应切分与流式生成流水线，大段文字轻松朗读。
- **双引擎声线重配 (Zero-Shot Voice Conversion)**：
  - **内置 Chatterbox-VC (`S3Gen`, MIT / Apache-2.0)**：智能静音谷底分块 + 等功率交叉淡化拼接，支持**任意长度音频**保留语气停顿、完整替换为音色库或新上传的目标音色；
  - **外挂 Seed-VC (`GPL-3.0` 进程隔离)**：仓库零 GPL 源码，支持一键隔离安装至 `plugins/seed-vc/.venv` 或绑定本地已有目录，支持 v2 旗舰与 v1 F0 音高/唱歌转换。
- **全站 TTS 语气与停顿矫正 (Dual-Level Prosody Calibration)**：
  - **全局范本矫正**：录制/上传 1 段自己的播音示范音频，所有 TTS 先按该韵律停顿生成，再用 VC 替换为目标音色（支持效果对比试听）；
  - **节点/短语级实录精确矫正**：为单个短语绑定实录音频，跳过 F5-TTS 直接换声并保留毫秒级停顿与重音。
- **一键式声学底模管理中心 (Model Hub)**：
  - 内置模型健康探测器，支持 **HF-Mirror 国内极速镜像 + ModelScope** 与 HuggingFace 官方源实时切换，支持可视化带进度条下载与离线内网手动导入。
- **微软 Office Ribbon 现代化视觉交互**：
  - 深度融合 **CGoUI** 标准设计系统与 `/all-emil` 物理弹性微交互，完美适配深浅色模式（Dark/Light）与防闪烁策略，提供高阶沉浸式桌面生产力体验。

---

## 💻 全平台硬件加速拓扑

系统内置智能硬件探针 (`_detect_hardware_cached`)，启动后全自动分析算力环境并自适应配置最优精度与求解步数：

| 硬件平台 | 适用驱动 / 架构 | 计算精度 | 推理延迟 (RTF) | 内存 / 显存建议 | 状态 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **NVIDIA 独立显卡 (x86 Linux / Windows)** | CUDA 11.8 / 12.x 原生加速 | FP16 半精度 | **< 0.05** (极速实时) | 4GB+ 独立显存 (RTX 30/40系等) | 🟢 官方推荐 |
| **Apple Silicon (Mac M1 ~ M4 系列)** | Metal MPS + 统一内存 | FP16 / Fallback | **0.2 ~ 0.4** (秒级吞吐) | 8GB+ 统一系统内存 | 🟢 原生支持 |
| **通用 CPU (Intel / AMD / 老旧服务器)** | 多核 OpenMP / AVX 指令集 | FP32 (16 步高效求解) | **1.2 ~ 2.0** (平稳可用) | 8GB+ 系统内存 | 🟡 自适应降级 |

---

## 🚀 快速开始

### 1. 环境准备
推荐使用 **Python 3.10 或更高版本**。强烈建议安装轻量极速包管理工具 [uv](https://github.com/astral-sh/uv)（安装依赖提速 10~50 倍）：

```bash
# macOS / Linux 安装 uv (推荐)
curl -LsSf https://astral.sh/uv/install.sh | sh

# Windows PowerShell 安装 uv (推荐)
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

### 2. 一键启动

#### 🍎 macOS / 🐧 Linux 用户：
```bash
# 1. 克隆代码仓库
git clone https://github.com/CGo-Project/CGo-Voice.git
cd CGo-Voice

# 2. 赋予脚本执行权限并启动
chmod +x start.sh
./start.sh
```

#### 🪟 Windows 用户：
直接双击运行根目录下的 `start.bat`，或者在终端中执行：
```bat
git clone https://github.com/CGo-Project/CGo-Voice.git
cd CGo-Voice
start.bat
```

启动成功后，脚本会自动在浏览器中打开 CGo Voice 播音工作台：  
👉 **http://127.0.0.1:7860**

---

## 📖 新手入门与实操手册

如果你是第一次使用声音克隆技术或连线搭线网络，请直接查阅我们为你准备的手把手教程：

- **[🚀 新手小白实战手册 (QUICKSTART.md)](./QUICKSTART.md)**：包含工具安装、零代码启动、麦克风 5 秒克隆声音、地铁报站搭线实战与常见避坑指南 (FAQ)。
- **[🎙️ 声音克隆与声学调优实战指南 (docs/VOICE_CLONING_GUIDE.md)](./docs/VOICE_CLONING_GUIDE.md)**：详述录音时长把控、环境底噪消除、台词文字对齐与情绪韵律迁移的专业秘诀。
- **[⚡ 全平台硬件算力部署与推理调优手册 (docs/HARDWARE_DEPLOYMENT.md)](./docs/HARDWARE_DEPLOYMENT.md)**：涵盖 NVIDIA CUDA FP16、Apple Silicon Metal、Docker 容器化与无网机房部署规范。
- **[🛡️ AI 声音克隆安全伦理、人格权与合规守则 (docs/AI_SAFETY_AND_ETHICS.md)](./docs/AI_SAFETY_AND_ETHICS.md)**：法律红线、知情同意协议与电信欺诈防范说明。

---

## 💡 声音克隆最佳实践

为确保流匹配大模型完美复刻你的目标音色，请牢记以下关键要点：

1. **录音黄金时长**：参考音频时长建议控制在 **3 秒 ~ 10 秒** 之间（太短声学特征提取不全，过长容易混入杂音和呼吸破音）。
2. **底噪与回音控制**：请在相对静音的房间中录制，避免空调风噪、机械键盘敲击声、嘈杂人声或空旷房间的空灵混响。
3. **参考台词 100% 精准对齐**：参考音频中说了什么字，参考台词文本框中就必须一字不差地输入进去（可使用内置的 **“自动识别台词”** 功能由 FunASR 自动转录校对）。
4. **语速与情绪表现力**：参考音频中的咬字语速、停顿节奏与情感语气会被大模型完整继承。制作列车播音建议使用字正腔圆的广播腔，日常朗读建议使用平和自然的交流语气。

---

## 🔌 连线搭线网络与批量拓扑播音

在传统的播音制作中，成百上千条报站短语需要人工逐条录音与拼接剪辑。CGo Voice 将工业级有向图 (DAG) 引入播音流水线：

```text
[ 前导广播语 (A) ] ──┬──> [ 车站 1: 天安门东 (C1) ] ──┬──> [ 尾缀换乘提示 (B) ]  ==> 支路 1
                    ├──> [ 车站 2: 王府井 (C2) ]   ──┤                          ==> 支路 2
                    └──> [ 车站 3: 东单 (C3) ]     ──┘                          ==> 支路 3
```

- **可视化拉线搭接**：拖动端口引出高弹性贝塞尔曲线，自动吸附目标短语端口。
- **一键载入标准模板**：在 Ribbon 栏中点击 **“大兴机场线模板”** 或 **“30站干线演示”**，即可秒级生成 `A -> C1..Cn -> B` 标准拓扑。
- **批量拓扑求解合成**：点击 **“批量合成支路”**，系统全自动进行深度优先路径推导，将公共前缀、车站变化段与尾部提示拼接并由声学大模型流水线高速生成完整音频文件。
- **母带一键打包**：直接导出全线音频母带包 (`.zip`)，包含各支路独立音频及完整拼接母带。

---

## 📦 模型获取与离线部署

系统运行依赖两组核心预训练大模型：
1. **F5-TTS 连续流匹配主模型** (`SWivid/F5-TTS`，约 1.2GB) 及 Vocos 声码器 (`charactr/vocos-mel-24khz`，约 50MB)
2. **FunASR 工业级台词转录模型** (`paraformer-zh`，约 800MB)

### 方式 1：Web 工作台一键极速下载（强烈推荐）
打开浏览器进入工作台，点击底部状态栏 **【底模管理中心】**，选择 **ModelScope / HF 国内极速镜像 (推荐)**，点击 **“一键高速下载全部底模”**，即可在界面中直观查看下载进度条（F5-TTS / Vocos 通过 `hf-mirror.com` 拉取，FunASR 通过 ModelScope 拉取）。

### 方式 2：命令行预检与预载
在启动服务前，亦可通过命令行直接预先拉取模型权重：
```bash
# 检查本地模型是否存在
python download_models.py --check-only

# 一键高速下载（默认使用 hf-mirror.com + ModelScope 国内极速节点）
python download_models.py
```

### 方式 3：离线机房 / 内网无网环境手动部署
若目标生产服务器处于无法连通外网的机房环境，可提前在联网电脑下载权重，直接将缓存文件夹拷贝至目标机器对应用户主目录：
- F5-TTS / Vocos：存放在 `~/.cache/huggingface/hub/`
- FunASR：存放在 `~/.cache/modelscope/`

---

## 🛠️ 项目架构

```text
CGo-Voice/
├── server.py              # FastAPI 核心主后端 (硬件探针、流匹配调度、音色 API、连线拓扑图引擎)
├── download_models.py     # 声学大模型探测器与多源镜像下载引擎 (HF-Mirror / ModelScope / HuggingFace)
├── voices_manager.py      # 音色库元数据与持久化管理 (元数据 JSON、参考音频校验)
├── text_normalizer.py     # 中文 TTS 文本规范化器 (数字/时间/线路/标点展开)
├── requirements.txt       # 统一跨平台 Python 运行依赖清单
├── start.sh               # macOS / Linux 一键环境自检与自适应启动脚本
├── start.bat              # Windows 一键环境自检与启动批处理脚本
├── LICENSE                # 多轨开源许可协议与 AI 声学伦理声明 (MIT)
├── CONTRIBUTING.md        # 社区贡献指南与开发者规范
├── QUICKSTART.md          # 新手小白零基础实战手册
├── AGENTS.md              # 面向 AI Coding Agent 的开发与维护指南
├── docs/                  # 深度实战与技术专题文档
│   ├── VOICE_CLONING_GUIDE.md      # 声音克隆与声学调优实战指南
│   ├── HARDWARE_DEPLOYMENT.md      # 全平台硬件算力部署与推理手册
│   ├── AI_SAFETY_AND_ETHICS.md     # AI 声音安全伦理与人格权守则
│   └── API_DOCUMENTATION.md        # RESTful API 与拓扑协议技术规范
├── static/                # 现代化 Web 前端生产力工作台 (纯原生 Web 标准构建)
│   ├── index.html         # Ribbon 功能区、连线画布网络、短语表格、移动端伴侣与弹窗
│   ├── app.js             # 全局状态、硬件/底模探针、音色录制克隆与播放器逻辑
│   ├── graph.js           # 苹果无边记无边界画布、贝塞尔电线与 DAG 拓扑求解引擎
│   ├── mobile.js          # 移动端伴侣壳层交互、离线暂存队列与局域网/远程算力配对
│   ├── style.css          # 暗黑玻璃拟态、微软 Office 标准主题、响应式与移动端样式系统
│   ├── readme.html        # 界面内置功能与开源技术说明独立主页
│   ├── privacy.html       # 本地隐私保护与人声数据安全说明
│   ├── cgovoice.png       # 项目官方标志 (300x300)
│   ├── cgovoice2.png      # 移动端 Apple Touch 图标
│   ├── favicon.ico        # 网页标志图标
│   └── cgoui/             # CGoUI 标准原生 Web Components 组件库体系
├── tests/                 # 核心自动化回归测试套件
│   └── test_core.py       # 文本规范化、DAG 求解、音色管理与接口安全单测
├── voices/                # 用户创建的音色库与参考音频存储目录
└── outputs/               # 生成的支路音频、切片及导出母带存储目录
```

---

## 📡 RESTful API 接口

系统后端提供完整标准化 RESTful API，方便第三方系统或调度脚本集成：

| 接口路由 | 方法 | 功能描述 | 核心参数 / 返回值 |
| :--- | :---: | :--- | :--- |
| `/api/status` | `GET` | 查询服务器运行状态与硬件探针概况 | 返回 `device`, `device_name`, `engine`, `acceleration`, `models_ready` 等 |
| `/api/models/status` | `GET` | 检查 F5-TTS、Vocos 与 FunASR 底模本地就绪状态 | 返回 `all_ready` 及 `f5_tts`/`vocos`/`asr` 就绪详情 |
| `/api/models/download`| `POST`| 触发后台模型镜像下载任务 | Form 字段 `mirror`（如 `"https://hf-mirror.com"` 或 `""` 官方源） |
| `/api/models/progress`| `GET` | 查询后台模型下载实时进度 | 返回 `status`, `message`, `progress` (0~100) |
| `/api/voices` | `GET` | 获取当前本地音色库清单 | 返回各音色 `id`, `name`, `prompt_text`, `audio_filename` 等 |
| `/api/voices` | `POST`| 创建并保存新的克隆音色 | `multipart/form-data`: `name`, `prompt_text`, `audio_file` |
| `/api/voices/{voice_id}`| `DELETE`| 删除指定自定义克隆音色 | 路径参数 `voice_id` |
| `/api/voices/clear` | `POST`| 清空所有自定义音色（保留官方示例） | 返回清理后保留的预置音色列表 |
| `/api/voices/reset` | `POST`| 重置音色库为官方默认预置音色 | 删除自定义音频并恢复初始配置 |
| `/api/transcribe` | `POST`| 上传音频并自动提取台词文本 (FunASR) | `multipart/form-data`: `audio_file`，返回 `text` 转录结果 |
| `/api/phrase/realtime`| `POST`| 实时低延迟语音合成（内存直出 WAV） | JSON: `text`, `voice_id`, `speed`, `quality` (`ultra`/`fast`/`standard`) |
| `/api/phrase/preview` | `POST`| 单句短语快速试听并落盘预览 | JSON: `text`, `voice_id`, `speed`，返回 `audio_url` |
| `/api/synthesize` | `POST`| 提交长文本分句异步朗读任务 | JSON: `text`, `voice_id`, `speed`，返回 `task_id` 与 `segments` |
| `/api/tasks/{task_id}`| `GET` | 查询异步长文本或图合成任务进度 | 返回 `progress`, `status`, `audio_url` / `branches` |
| `/api/graph/synthesize`| `POST`| 提交搭线拓扑图并批量生成各支路音频 | JSON: `nodes`, `edges`, `branches`, `global_voice_id`, `global_speed` |
| `/api/graph/export-zip/{task_id}`| `GET` | 打包下载整组支路生成音频母带 ZIP | 返回可下载的 `.zip` 压缩包 |
| `/api/mobile/drafts` | `GET` | 获取移动端推送的路径草稿与补录干声 | 返回 `drafts` 列表（最多保留 30 条） |
| `/api/mobile/drafts/path`| `POST`| 上传移动端简易路径草稿到桌面收件箱 | JSON: `title`, `nodes`, `edges`, `summary` |
| `/api/mobile/drafts/take`| `POST`| 上传移动端补录干声并转码为 48kHz WAV | `multipart/form-data`: `title`, `transcript`, `phrase_label`, `audio_file` |
| `/api/mobile/drafts/{draft_id}`| `DELETE`| 删除指定移动端草稿及关联干声文件 | 路径参数 `draft_id` |
| `/api/vc/status` | `GET` | 查询双引擎 VC 与底模/外挂就绪状态 | 返回 `chatterbox`, `seed_vc`, `config`, `hardware` |
| `/api/vc/config` | `POST` | 保存默认 VC 引擎与参数配置 | JSON 配置补丁 |
| `/api/vc/chatterbox/setup` | `POST` | 按需部署内置 Chatterbox-VC 轻量运行时与底模 | Form 字段 `mirror` |
| `/api/vc/plugins/seed-vc/install` | `POST` | 一键隔离安装外挂 Seed-VC 至 `plugins/seed-vc/` | Form 字段 `repo_url`, `mirror` |
| `/api/vc/plugins/seed-vc/configure` | `POST` | 绑定用户已有本地 Seed-VC 目录与 Python 解释器 | JSON: `plugin_dir`, `python_path` |
| `/api/vc/convert` | `POST` | 提交任意长度音频声线重配异步任务 | `multipart/form-data`: `source_audio`/`mobile_draft_id` + `target_voice_id`/`target_audio` + `engine` |
| `/api/calibration/config` | `GET` | 获取全局 TTS 语气停顿矫正配置 | 返回 `global_enabled`, `global_audio_url`, `global_prompt_text` |
| `/api/calibration/global` | `POST` | 上传/录制全局语气示范音频并自动识词 | `multipart/form-data`: `audio_file`/`mobile_draft_id`/`output_task_id` |
| `/api/calibration/global/toggle` | `POST` | 启停全局 TTS 语气停顿矫正开关 | JSON: `enabled` |
| `/api/calibration/compare` | `POST` | 生成矫正前/矫正后对比试听音频 | JSON: `text`, `voice_id`, `speed` |
| `/api/calibration/node` | `POST` | 上传/绑定单个短语节点的实录精确矫正音频 | `multipart/form-data`: `audio_file`/`mobile_draft_id`, `label` |

> **局域网与口令保护**：启动时可附加 `--lan` 开启局域网监听（供手机伴侣访问），并可通过 `--token <口令>`（或环境变量 `CGOVOICE_TOKEN`）启用 `X-CGo-Token` / `Authorization: Bearer` 鉴权。详情见 [API 文档](./docs/API_DOCUMENTATION.md)。

---

## 💬 社区与技术交流

欢迎参与 **Central Go / CGo 播音工厂** 官方开源项目！无论是讨论声音克隆技巧、广播配音工程、硬件算力优化，还是反馈 Bug 与提交新功能建议，都热烈期待你的参与：

- **GitHub 官方仓库**：[https://github.com/CGo-Project/CGo-Voice](https://github.com/CGo-Project/CGo-Voice)
- **GitHub Issues & Discussions**：[https://github.com/CGo-Project/CGo-Voice/issues](https://github.com/CGo-Project/CGo-Voice/issues) 欢迎在此提交 Issue 与 Discussion 进行深度技术交流。

---

## 🤝 贡献指南

我们极其欢迎广大开源开发者参与 CGo Voice 的功能演进与性能优化！详细的贡献流程、代码规范与 PR 自查清单请参阅 **[社区贡献指南 (CONTRIBUTING.md)](./CONTRIBUTING.md)**。

---

## 鸣谢与致谢名录

本项目基于并深受以下杰出开源项目的启发与驱动，特此向相关团队与社区致以最诚挚的敬意：

- **[F5-TTS](https://github.com/SWivid/F5-TTS)**：Yushen Chen 等研发团队提出的非自回归连续流匹配扩散大模型架构。
- **[Vocos](https://github.com/charactr-platform/vocos)**：Charactr 团队开发的高保真超高速神经网络 Mel 声码器。
- **[FunASR](https://github.com/alibaba-damo-academy/FunASR)**：阿里巴巴达摩院开源的工业级语音识别与强制对齐组件。
- **[FastAPI](https://fastapi.tiangolo.com/)**：Tiangolo 打造的高性能现代异步 Python Web 框架。
- **[CGoUI](https://github.com/CGo-Project/CGo-OpenMap)**：Central Go 团队统一设计系统与原生 Web Components 组件生态。
- **Central Go 核心社区**：所有在 GitHub 开源社区中参与体验测试、音色调优与反馈改进意见的贡献者与铁路交通播音爱好者们。

---

## 📄 开源许可协议与安全伦理声明

本项目采用核心软件引擎、声学深度学习模型与声音资产分离的授权架构（详见 [LICENSE](./LICENSE)）：

1. **核心引擎与界面代码**：在 **[MIT 许可证](./LICENSE)** 下开源发布。
2. **依赖算法大模型**：F5-TTS (MIT)、Vocos (Apache 2.0)、FunASR (Apache 2.0) 遵循各自独立的开源协议。
3. **AI 声音克隆安全伦理准则**：
   - 严禁未经授权克隆他人声音；
   - 严禁用于电信欺诈、深度伪造 (Deepfake) 冒名诈骗等违法违规用途；
   - 坚持本地优先隐私策略，保护自然人人格权与声纹安全。
4. **品牌与视觉资产**：CGo Voice 与 Central Go 之商标与视觉标志归属 Central Go 团队所有。
