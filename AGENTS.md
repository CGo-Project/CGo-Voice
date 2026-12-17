# AGENTS.md - CGo Voice AI Agent 快速上手与维护指南

> **适用对象**：各类 AI Coding Agent（包括 Antigravity、Claude Code、Cursor、DeepSeek Harness、Cline、Roo Code 等）。  
> **核心目标**：帮助 AI Agent 快速理解 CGo Voice (CGo 播音工厂) 的后端架构、声学流匹配模型调度逻辑、Office Ribbon 前端工作台及开发铁律，高效执行模型调优、接口扩展、UI 交互迭代与 Bug 修复任务。

---

## 1. 项目概述与核心技术栈

**CGo Voice** 是一款现代化广播级零样本声音克隆与连线拓扑播音工作台。

- **后端架构 (Backend)**：
  - **语言与服务**：Python 3.10+，基于 **FastAPI** + **Uvicorn** 的异步高并发 RESTful 服务；
  - **核心声学大模型**：**F5-TTS**（Flow Matching 连续流匹配扩散大模型架构）+ **Vocos** 神经 Mel 声码器；
  - **语音识别与台词对齐**：**FunASR** 工业级语音转文字与强制对齐组件（支持离线 Paraformer 模型）；
  - **音频处理底座**：**pydub**、**imageio-ffmpeg**、**soundfile**，系统级自适应定位 ffmpeg 软链接；
  - **异构算力加速**：PyTorch 动态调度，原生支持 NVIDIA CUDA (FP16)、Apple Silicon MPS (Metal) 与多核 CPU (AVX 16 步降级求解)。
- **前端工作台 (Frontend - `static/`)**：
  - **架构形态**：**纯原生静态 Web 标准**（HTML5 + SVG 矢量电线网络 + CSS3 变量系统 + Vanilla JS）；
  - **组件生态**：**CGoUI** 原生 Web Components（包含 `<cgo-icon>`、`<cgo-badge>`、`<cgo-theme-toggle>` 等）；
  - **设计范式**：微软 Office Ribbon 现代化功能区布局 + `/all-emil` 物理弹性微交互 + 暗黑/浅色双模式自适应；
  - **无打包依赖**：无需 Vite、Webpack、Babel 或 npm 打包编译，静态资源即拷即用。

---

## 2. 核心架构最高铁律与开发大前提（严禁违反）

### 🚨 铁律一：动态算力探针，绝对禁止硬件硬编码
- 系统必须具备跨平台通用性。所有的显存、驱动与加速模式检测必须通过 `_detect_hardware_cached` 进行。
- **严禁**在代码中硬编码任何特定显卡型号（如硬写 `"RTX 4090"`）、特定平台路径（如 `/Users/...` 或 `C:\...`）或强制把精度写死为 `fp16`（在纯 CPU 模式下会报不支持半精度错误）。
- 当向前端返回硬件状态时，必须动态提供 `device`, `short_name`, `precision`, `acceleration`, `engine` 字段。

### 🚨 铁律二：声学大模型并发安全与全局互斥锁 (`tts_engine_lock`)
- PyTorch 流匹配采样器与神经网络声码器不是线程安全的，并发重入推理将导致显存混乱（CUDA illegal memory access）或音频数据交错污染。
- **所有调用声学推理、模型加载或 ASR 转录的函数必须在 `with tts_engine_lock:` 线程锁保护下执行**。
- 长时间任务（如长文本切句批量合成、连线拓扑图批量计算）必须采用“后台任务队列 + 轮询状态 (`/api/tasks/{task_id}`)”机制，严禁阻塞 FastAPI 异步主事件循环。

### 🚨 铁律三：前端工作台必须保持纯原生 Web，严禁引入重型 npm 框架与构建流
- `static/` 目录下的所有文件必须是开箱即用的纯原生前端代码。
- **严禁引入 React、Vue、Angular、Svelte 等现代前端框架**；
- **严禁编写 `package.json` 并引入 Vite、Webpack、Rollup、Babel 构建打包流水线**；
- 脚本必须基于现代原生 JavaScript (ES6+ 模块与标准 DOM/Web Audio/Fetch APIs) 编写，确保直接通过静态 HTTP 访问即能完整运行。

### 🚨 铁律四：UI 图标必须严格使用 CGoUI 矢量组件，严禁在界面中滥用 Emoji
- **强制使用 `<cgo-icon>`**：所有按钮、状态底栏、功能区卡片、列表项与弹窗标题，**必须且只能**使用原生 Web Components 图标组件：
  ```html
  <cgo-icon name="view-grid" size="14"></cgo-icon>
  <cgo-icon name="sparkle" size="20"></cgo-icon>
  <cgo-icon name="download" size="14"></cgo-icon>
  ```
- **严禁滥用 Emoji 表情符号**（如 🎤、🔊、⚡、🚇、✅、❌、💡 等）：Emoji 在不同系统（Windows/Mac/Linux）中色调与渲染基准线不一致，且无法跟随暗黑/浅色主题适配色彩，破坏界面专业质感。

### 🚨 铁律五：AI 声音伦理与本地优先隐私防线
- **绝对本地化 (Local-First)**：所有克隆声音、录音音频及生成的播音文件必须仅保存在用户的本地存储（`voices/` 与 `outputs/`）中。
- **严禁在代码中植入任何未经用户明确授权的云端上报、声音特征收集或遥测回传代码**。
- 严禁移除开源声明中的“防范电信诈骗与声音人格权知情同意”提示。

---

## 3. 核心代码目录与职责清单

```text
CGo-Voice/
├── server.py              # 核心服务端：
                           #  1. 硬件探针与 LRU 缓存 (_detect_hardware_cached)
                           #  2. F5-TTS 流匹配模型单例与锁机制 (tts_engine_lock)
                           #  3. FunASR 离线台词对齐与转录
                           #  4. 拓扑搭线图求解器 (DAG 分支批量合成与母带缝合)
                           #  5. RESTful API 路由与静态服务挂载
├── download_models.py     # 声学大模型探测器与多源镜像下载引擎 (HF-Mirror / ModelScope / HuggingFace)
├── voices_manager.py      # 用户音色库管理类 (元数据 voices.json、参考音频保存与试听校验)
├── text_normalizer.py     # 中文 TTS 文本规范化器 (数字/时间/线路/标点展开)
├── requirements.txt       # Python 跨平台运行依赖
├── start.sh / start.bat   # macOS / Linux / Windows 一键自适应环境启动脚本
├── tests/
│   └── test_core.py       # 核心回归与安全单元测试 (文本规范化、DAG、音色库、API 鉴权)
└── static/                # 纯原生 Web 工作台：
    ├── index.html         # Office Ribbon 选项卡、连线画布网络、表格清单、移动端伴侣与弹窗
    ├── app.js             # 全局状态、硬件探针、音色录制克隆、Web Audio 录音播放
    ├── graph.js           # 苹果无边记无边界画布、贝塞尔曲线与 DAG 拓扑求解
    ├── mobile.js          # 移动端伴侣壳层交互、离线暂存队列与局域网/远程配对
    ├── style.css          # 暗黑玻璃拟态、Office Ribbon 样式系统、物理微交互动画
    ├── readme.html        # 界面内置功能与开源技术说明独立页面
    ├── privacy.html       # 本地隐私政策与人声生物数据保护说明
    └── cgoui/             # CGoUI 标准原生 Web Components (cgo-ui.js, cgo_clr.css 等)
```

---

## 4. 常见开发任务规范 (Agent 实践指引)

### 任务 1：扩展或新增一个后端 REST API 接口
1. 打开 `server.py`；
2. 定义 Pydantic 请求模型（如需要请求体验证）；
3. 编写异步路由处理函数，若涉及模型推理，必须在内部获取锁：
   ```python
   @app.post("/api/custom/action")
   async def custom_action(payload: CustomRequest):
       # 校验输入
       with tts_engine_lock:
           # 执行计算
           pass
       return {"status": "success", "result": ...}
   ```
4. 如果接口需要返回系统硬件，调用 `_detect_hardware_cached()` 统一获取。

### 任务 2：为前端 Ribbon 栏或弹窗增加新的操作按钮
1. 打开 `static/index.html`；
2. 找到对应的 Ribbon 分组（如 `ribbonGroupSet_wiring`）；
3. 使用标准 CGo 按钮与 `<cgo-icon>` 组件组织结构：
   ```html
   <button class="ribbon-action-btn-lg" onclick="handleCustomFeature()" title="功能描述">
     <div class="ribbon-icon"><cgo-icon name="settings" size="20"></cgo-icon></div>
     <span class="btn-text">功能名称</span>
   </button>
   ```
4. 在 `static/app.js` 中编写对应的处理函数 `handleCustomFeature()`。

### 任务 3：调试音色合成与流匹配步数
- 纯 CPU 模式推荐步数为 `16` 步；
- CUDA / MPS 加速模式下推荐步数为 `32` 或 `64` 步，兼顾高保真音质与秒级低延迟响应。

---

## 5. Agent 代码修改自检流水线

在向用户交付修改前，AI Agent 必须严格执行以下自检：
1. **Python 语法与单测校验**：在终端运行 `.venv/bin/python -m py_compile server.py download_models.py voices_manager.py text_normalizer.py` 与 `.venv/bin/python -m unittest discover -s tests -v`，确认无语法错误且全部用例通过；
2. **静态文件路径校验**：确认静态页面引用的 JS/CSS 均使用相对路径或挂载路径，未破坏 `cgoui` 资源引用；
3. **图标合规检查**：排查修改的代码中是否有硬编码的 Emoji，全部替换为 `<cgo-icon>`；
4. **服务连通性验证**：确认 `server.py` 能够在端口正常监听，并在修改重要逻辑后更新前端引用的缓存版本号（如 `?v=261017...`）。
