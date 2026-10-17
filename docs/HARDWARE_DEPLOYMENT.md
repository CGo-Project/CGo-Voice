# ⚡ CGo Voice 全平台硬件算力部署与推理调优手册

> 本手册面向系统管理员、DevOps 工程师及高级用户，详解 CGo Voice 在 NVIDIA GPU、Apple Silicon 与纯 CPU 异构环境下的深度部署与性能极限调优。

---

## 1. 硬件架构与加速选型矩阵

| 算力平台 | 推荐硬件环境 | 驱动 / 运行时 | 计算精度 | 推理实时比 (RTF) | 建议并发策略 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **NVIDIA GPU 服务器** | RTX 3060/4060/4090、A10/A100/H100 | CUDA 11.8 / 12.1+ | FP16 半精度 | **0.03 ~ 0.08** | 支持高吞吐短语生成 |
| **Apple Mac 工作站** | M1/M2/M3/M4 系列芯片 (8GB+ 统一内存) | macOS 13.0+ / Metal MPS | FP32 / Fallback | **0.25 ~ 0.45** | 单实例本地交互工作台 |
| **通用 x86/ARM CPU** | Intel 12代+ / AMD Zen3+ / 鲲鹏 | OpenMP / AVX2 / AVX-512 | FP32 (16 步加速) | **1.20 ~ 1.80** | 轻量低配机器或备用节点 |

---

## 2. NVIDIA CUDA 极速部署 (Linux & Windows)

### 2.1 安装带 CUDA 支持的 PyTorch
标准 `pip install torch` 默认可能仅包含 CPU 轮子。为了发挥独立显卡满血算力，请根据你的 CUDA 驱动版本安装预编译轮子：

```bash
# 适用于 CUDA 12.1+ (推荐，支持 RTX 40/30 系显卡)
pip install torch torchaudio --index-url https://download.pytorch.org/whl/cu121

# 适用于 CUDA 11.8 (支持较旧的服务器驱动)
pip install torch torchaudio --index-url https://download.pytorch.org/whl/cu118
```

### 2.2 验证 CUDA 是否可用
在终端中执行以下 Python 单行命令：
```bash
python3 -c "import torch; print('CUDA可用:', torch.cuda.is_available(), '显卡:', torch.cuda.get_device_name(0) if torch.cuda.is_available() else '无')"
```

### 2.3 多卡服务器指定 GPU
若服务器搭载多张显卡，可通过环境变量指定特定的 GPU 卡号启动：
```bash
# 指定使用第二块显卡 (GPU 1)
CUDA_VISIBLE_DEVICES=1 ./start.sh
```

---

## 3. Apple Silicon Metal (MPS) 部署 (macOS)

Apple Silicon 的统一内存架构 (Unified Memory) 允许 CPU 与 GPU 共享极高带宽的物理内存，避免了显存与系统内存间的数据搬运。

### 3.1 环境变量配置
macOS 默认已在 `server.py` 与 `start.sh` 中配置了以下优化环境变量：
```bash
export PYTORCH_ENABLE_MPS_FALLBACK=1
```
> **说明**：部分复杂的声学张量算子在当前 Metal MPS 驱动中尚未实现硬件加速，配置 Fallback 能够让这些个别算子自动平滑回退至多核 CPU 计算，防止程序崩溃闪退。

### 3.2 显存与统一内存监控
在 Mac 终端中可使用 `powermetrics` 或第三方工具（如 `asitop`）实时监控 Neural Engine 与 GPU 占有率：
```bash
pip install asitop
asitop
```

---

## 4. 纯 CPU 算力优化秘籍

在未配置独显的普通工控机或轻量轻薄本上，通过以下配置可大幅提升响应速度：

1. **利用多核 OpenMP 线程并行**：
   在启动脚本前配置 OpenMP 物理核心数：
   ```bash
   export OMP_NUM_THREADS=8
   export MKL_NUM_THREADS=8
   ```
2. **ODE 流匹配求解步数降级**：
   系统内置的 `server.py` 在检测到纯 CPU 运行模式时，会自动将扩散求解从标准的 32 步平滑降级至 **16 步**，耗时直接减少约 50%，而听感音质仍保持极高广播级水准。

---

## 5. Linux Systemd 生产常驻服务配置

在生产服务器（如机房播音控制台）上，建议将 CGo Voice 注册为 Linux 系统守护服务：

1. 创建服务文件 `/etc/systemd/system/cgovoice.service`：
```ini
[Unit]
Description=CGo Voice Broadcast Engine Service
After=network.target

[Service]
Type=simple
User=root
WorkingDirectory=/opt/CGo-Voice
Environment="PATH=/opt/CGo-Voice/.venv/bin:/usr/local/bin:/usr/bin"
Environment="PYTORCH_ENABLE_MPS_FALLBACK=1"
ExecStart=/opt/CGo-Voice/.venv/bin/python3 server.py --host 0.0.0.0 --port 7860
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

2. 启用并启动服务：
```bash
systemctl daemon-reload
systemctl enable cgovoice
systemctl start cgovoice
systemctl status cgovoice
```

---

## 6. 离线无网机房 (Air-Gapped) 镜像部署方案

在无法访问互联网的涉密机房或局域网中：
1. 在可联网机器执行 `python3 download_models.py` 下载全部声学底模与 ASR 权重；
2. 将联网机器生成的以下两个缓存文件夹完整打包：
   - `~/.cache/huggingface/hub/`（包含 F5-TTS 与 Vocos 权重）
   - `~/.cache/modelscope/`（包含 FunASR 权重）
3. 拷贝至离线主机的对应用户主目录下；
4. 离线主机解压后直接运行 `./start.sh`，系统探测到本地缓存完整，将实现 **0 流量离线启动**。
