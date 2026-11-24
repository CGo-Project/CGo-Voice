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

# 1. 检查并初始化虚拟环境 (.venv)
if [ ! -d ".venv" ]; then
    echo "[*] 未检测到虚拟环境，正在自动初始化..."
    UV_CMD="$(command -v uv 2>/dev/null || echo "$HOME/.local/bin/uv")"
    if [ -x "$UV_CMD" ]; then
        echo "[*] 使用 uv 极速包管理器构建虚拟环境..."
        "$UV_CMD" venv --python 3.10 --prompt "CGo-Voice"
        "$UV_CMD" pip install -r requirements.txt --python .venv/bin/python
    else
        echo "[*] 使用标准 Python3 venv 构建环境..."
        python3 -m venv .venv
        .venv/bin/pip install --upgrade pip
        .venv/bin/pip install -r requirements.txt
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

# 3. 检查并释放端口 7860 (防止历史孤儿进程残留)
if command -v lsof >/dev/null 2>&1; then
    OLD_7860=$(lsof -ti:7860 2>/dev/null)
    if [ -n "$OLD_7860" ]; then
        echo "[!] 发现端口 7860 已被残留进程 (PID: $OLD_7860) 占用，正在释放..."
        kill -9 $OLD_7860 2>/dev/null
        sleep 1
    fi
fi

# 4. 启动 Web 工作台主服务 (Port 7860)
echo "[*] 正在启动 CGo 播音工厂服务端 (Port 7860)..."
echo "----------------------------------------------------------"
echo "  本机浏览器访问: http://127.0.0.1:7860"
echo "  如需手机/平板局域网连接，请使用: ./start.sh --lan"
echo "----------------------------------------------------------"

exec "$PROJECT_DIR/.venv/bin/python" server.py "$@"
