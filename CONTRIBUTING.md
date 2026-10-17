# 🤝 CGo Voice 社区贡献与开发者指南

感谢你对 **CGo Voice (CGo 播音工厂)** 开源项目的关注与支持！

无论你是为系统贡献全新的声学模型调度算法、优化跨平台硬件推理效率（NVIDIA CUDA / Apple Silicon MPS / CPU AVX），还是打磨现代化 Ribbon 功能区与连线搭线网络、撰写使用文档，我们都极其热烈地欢迎你的参与。

---

## 🌟 核心贡献原则与技术底线

为了保证 CGo Voice 在各种不同操作系统、异构算力环境与生产服务器上稳定运行，所有贡献者提交代码前必须遵循以下技术底线：

1. **前后端架构清晰解耦与轻量性**：
   - **后端服务端**：采用统一标准 Python 3.10+ 与 FastAPI 异步框架，严禁引入未经充分兼容性验证的生僻原生 C++ 绑定或强平台锁死的第三方二进制包。
   - **前端工作台 (`static/`)**：遵循**纯原生 Web 标准构建**（原生 HTML5 + SVG 连线画布 + CSS 变量体系 + Vanilla JS + 原生 Web Components），**严禁在前端引入 Node.js 服务端、PM2 守护、React/Vue/Angular 重型框架或 Vite/Webpack 繁重打包流水线**。前端必须保持静态直开、即拷即用。
2. **硬件算力自适应与无硬编码**：
   - 严禁在代码中硬编码任何特定显卡型号、特定芯片名称（如硬写 "RTX 4090" 或 "M3 Max"）或绝对文件路径。
   - 算力探测必须经过全局缓存探针 (`_detect_hardware_cached`)，自适应在 CUDA FP16、Metal MPS 与多核 CPU 模式间切换。
3. **并发安全与模型推理互斥锁**：
   - 深度学习模型（特别是 PyTorch 与流匹配采样器）在多线程或异步协程高频并发调用时极易引发显存竞态崩溃。所有调用核心声学推理的 API 逻辑必须严格受 `tts_engine_lock` 线程锁保护。
4. **UI 图标规范：强制使用 CGoUI 矢量组件**：
   - 所有按钮、表单、提示横幅、功能区与弹窗中，**必须且只能使用** 原生 Web Components 图标组件 `<cgo-icon name="..." size="..."></cgo-icon>`。
   - **严禁在 UI 界面中滥用系统 Emoji 表情符号**（如 🎤、🔊、⚡、🚇 等），以确保在 Windows、macOS、Linux 各平台下呈现一致的专业视觉品味并自适应暗黑/浅色主题。
5. **AI 声音伦理与本地隐私红线**：
   - 贡献的代码严禁包含任何绕过说话人授权验证、隐蔽上传用户声音数据或用于电信欺诈的相关后门。所有核心推理必须保持**本地优先 (Local-First)**。

---

## 💬 官方交流与社区联系

在开始编码或提交重大架构变动前，建议加入官方交流群，与核心团队及社区开发者实时交流：

- **官方 QQ 交流群**：**619357751**
- **一键直达加群**：[👉 点击一键加入 CGo 官方交流群](https://qm.qq.com/q/nHfgBDS68o)
- **手机 QQ 扫码入群**：

<p align="center">
  <img src="https://raw.githubusercontent.com/CGo-Project/CGo-OpenMap/main/assets/images/qq.png" alt="CGo 官方 QQ 交流群二维码" width="180" style="border-radius: 10px; box-shadow: 0 4px 12px rgba(0,0,0,0.1);">
  <br>
  <em>扫码加入 CGo 官方交流群 (群号: 619357751)</em>
</p>

---

## 🚀 极简 3 步贡献流程

### 第一步：Fork 并配置开发环境
1. Fork 本仓库至你的 GitHub 账号，并克隆到本地计算机；
2. 创建独立的开发分支（建议命名为 `feature/your-feature-name` 或 `fix/your-fix-name`）；
3. 推荐使用 `uv` 极速搭建本地虚拟环境：
   ```bash
   uv venv .venv
   source .venv/bin/activate  # macOS / Linux
   # 或 .venv\Scripts\activate # Windows
   uv pip install -r requirements.txt
   ```

### 第二步：本地运行与多硬件兼容性测试
1. 运行本地服务：
   ```bash
   ./start.sh   # macOS / Linux
   # 或 start.bat # Windows
   ```
2. 打开浏览器访问 `http://127.0.0.1:7860`；
3. 进行全链路功能回归自查：
   - [ ] 首页 Ribbon 栏各选项卡切换平滑，无控制台报错；
   - [ ] 麦克风录音与音频上传功能正常，波形指示器绘制流畅；
   - [ ] FunASR 离线台词自动识别准确；
   - [ ] 拓扑连线画布拖拽连线顺畅，支路批量生成无语法死锁；
   - [ ] 短语表格清单与母带打包导出（WAV / ZIP）完整无缺；
   - [ ] 深色（Dark）与浅色（Light）模式下界面对比度舒适，图标保真；
   - [ ] 硬件状态弹窗与底模管理中心显示正常。

### 第三步：提交 Pull Request
确保代码格式规范，无未使用的临时测试代码或临时大体积音频文件（请勿将个人录音或生成的大体积测试音频推送到 Git 仓库），向官方仓库的 `main` 分支发起 **Pull Request**！

---

## 📋 PR 提交自查清单 (Checklist)

提交 PR 时，请直接将以下自查清单复制粘贴至 Pull Request 描述栏中并勾选确认：

```markdown
### 提交内容自查清单
- [ ] 架构规范：前端代码遵循原生纯静态 Web 标准，未引入任何 Node.js 服务端、PM2 守护、React/Vue 框架或打包编译器
- [ ] 硬件自适应：涉及算力加速的部分使用了 `_detect_hardware_cached` 动态探针，未对任何 GPU/CPU 型号硬编码
- [ ] 线程安全：新增或修改的声学大模型调度逻辑已置于 `tts_engine_lock` 锁保护下，避免并发显存竞态崩溃
- [ ] 图标规范：新增 UI 元素严格使用 `<cgo-icon>` 矢量组件，未滥用系统 Emoji 表情
- [ ] 视觉与交互：已测试深色与浅色模式，主题切换与防闪烁策略工作正常
- [ ] 隐私合规：无任何未经授权向外部云端回传用户音频切片或文本的行为，保持本地优先运行
- [ ] 本地验证：在本地环境运行 `./start.sh` 或 `start.bat` 测试通过，浏览器控制台与后端终端无报错
- [ ] 协议同意：同意本人提交的代码在 MIT 开源许可证下向开源社区公开发布与演进
```

---

## 📄 协议与授权声明

根据本项目的开源授权体系：
- 提交的 Python 服务端逻辑、前端工作台代码及工具脚本均在 **MIT License** 下获得授权；
- 提交 PR 即代表你确认拥有该代码的知识产权或合法分发权利，并同意授权 Central Go 官方团队依据开源许可协议合并、维护与发布你的贡献成果。
