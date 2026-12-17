#!/usr/bin/env bash
# CGo Voice (CGo 播音工厂) - 一键跨平台启动管理脚本 (macOS / Linux)

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR" || exit 1

echo "=========================================================="
echo "          CGo Voice · CGo 播音工厂"
echo " (基于 F5-TTS 连续流匹配大模型 · 智能全平台硬件加速)"
echo "=========================================================="

export PYTORCH_ENABLE_MPS_FALLBACK=1
export HF_ENDPOINT="${HF_ENDPOINT:-https://hf-mirror.com}"
export PIP_INDEX_URL="${PIP_INDEX_URL:-https://pypi.tuna.tsinghua.edu.cn/simple}"
export PIP_EXTRA_INDEX_URL="${PIP_EXTRA_INDEX_URL:-https://pypi.org/simple}"
export UV_DEFAULT_INDEX="${UV_DEFAULT_INDEX:-$PIP_INDEX_URL}"

# 1. 检查并初始化虚拟环境 (.venv) 与核心依赖（支持安装中断后自动续装）
UV_CMD="$(command -v uv 2>/dev/null || echo "$HOME/.local/bin/uv")"
if [ ! -x ".venv/bin/python" ]; then
    echo "[*] 未检测到虚拟环境，正在自动初始化..."
    if [ -x "$UV_CMD" ]; then
        echo "[*] 使用 uv 极速包管理器构建虚拟环境..."
        "$UV_CMD" venv --python 3.10 --prompt "CGo-Voice" || { echo "[!] 虚拟环境创建失败，请检查 Python 3.10+ 环境"; exit 1; }
    else
        if ! command -v python3 >/dev/null 2>&1; then
            echo "[!] 未检测到 python3，请先安装 Python 3.10 或更高版本"
            exit 1
        fi
        echo "[*] 使用标准 Python3 venv 构建环境..."
        python3 -m venv .venv || { echo "[!] 虚拟环境创建失败，请确认已安装 python3-venv"; exit 1; }
    fi
fi

if ! ".venv/bin/python" -c "import fastapi, f5_tts, funasr" >/dev/null 2>&1; then
    echo "[*] 正在安装或补齐运行依赖 (首次耗时约 2~5 分钟)..."
    if [ -x "$UV_CMD" ]; then
        "$UV_CMD" pip install -r requirements.txt --python .venv/bin/python || { echo "[!] 依赖安装失败，请检查网络连接或镜像配置"; exit 1; }
    else
        .venv/bin/pip install --upgrade pip || { echo "[!] pip 升级失败，请检查网络连接"; exit 1; }
        .venv/bin/pip install -r requirements.txt || { echo "[!] 依赖安装失败，请检查网络连接或镜像配置"; exit 1; }
    fi
fi

# 2. 确保虚拟环境中存在可直接调用的 ffmpeg
if [ ! -e "$PROJECT_DIR/.venv/bin/ffmpeg" ]; then
    FFMPEG_EXE=$("$PROJECT_DIR/.venv/bin/python" -c "import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())" 2>/dev/null)
    if [ -n "$FFMPEG_EXE" ] && [ -f "$FFMPEG_EXE" ]; then
        rm -f "$PROJECT_DIR/.venv/bin/ffmpeg"
        ln -sf "$FFMPEG_EXE" "$PROJECT_DIR/.venv/bin/ffmpeg"
    fi
fi

# 3. 解析目标端口并检查释放占用进程 (防止历史孤儿进程残留)
TARGET_PORT="7860"
PREV_ARG=""
for arg in "$@"; do
    if [ "$PREV_ARG" = "--port" ] && [[ "$arg" =~ ^[0-9]+$ ]]; then
        TARGET_PORT="$arg"
    elif [[ "$arg" =~ ^--port=([0-9]+)$ ]]; then
        TARGET_PORT="${BASH_REMATCH[1]}"
    fi
    PREV_ARG="$arg"
done

if command -v lsof >/dev/null 2>&1; then
    OLD_PORT_PIDS=$(lsof -ti:"$TARGET_PORT" 2>/dev/null)
    if [ -n "$OLD_PORT_PIDS" ]; then
        echo "[!] 发现端口 $TARGET_PORT 已被残留进程 (PID: $OLD_PORT_PIDS) 占用，正在释放..."
        kill -9 $OLD_PORT_PIDS 2>/dev/null
        sleep 1
    fi
fi

# 4. 启动 Web 工作台主服务
echo "[*] 正在启动 CGo 播音工厂服务端 (Port $TARGET_PORT)..."
echo "----------------------------------------------------------"
echo "  本机浏览器访问: http://127.0.0.1:$TARGET_PORT"
echo "  如需手机/平板局域网连接，请使用: ./start.sh --lan"
echo "----------------------------------------------------------"

exec "$PROJECT_DIR/.venv/bin/python" server.py "$@"
