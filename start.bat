@echo off
chcp 65001 >nul
title CGo Voice · CGo 播音工厂

echo ==========================================================
echo           CGo Voice · CGo 播音工厂
echo  (基于 F5-TTS 连续流匹配大模型 · 智能全平台硬件加速)
echo ==========================================================

set HF_ENDPOINT=https://hf-mirror.com

if not exist ".venv" (
    echo [*] 未检测到虚拟环境，正在自动初始化环境...
    where uv >nul 2>nul
    if %ERRORLEVEL% equ 0 (
        echo [*] 检测到 uv，正在通过 uv 极速构建虚拟环境...
        uv venv --python 3.10 --prompt "CGo-Voice"
        uv pip install -r requirements.txt
    ) else (
        echo [*] 正在通过 Python 构建虚拟环境...
        python -m venv .venv
        call .venv\Scripts\activate.bat
        python -m pip install --upgrade pip
        pip install -r requirements.txt
    )
)

echo [*] 正在启动 CGo 播音工厂服务端 (Port 7860)...
echo ----------------------------------------------------------
echo   🚀 浏览器访问地址: http://127.0.0.1:7860
echo ----------------------------------------------------------

if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" server.py
) else (
    python server.py
)

pause
