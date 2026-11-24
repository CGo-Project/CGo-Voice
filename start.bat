@echo off
chcp 65001 >nul
title CGo Voice · CGo 播音工厂

echo ==========================================================
echo           CGo Voice · CGo 播音工厂
echo  (基于 F5-TTS 连续流匹配大模型 · 智能全平台硬件加速)
echo ==========================================================

if not defined HF_ENDPOINT set HF_ENDPOINT=https://hf-mirror.com

if not exist ".venv" (
    echo [*] 未检测到虚拟环境，正在自动初始化环境...
    where uv >nul 2>nul
    if %ERRORLEVEL% equ 0 (
        echo [*] 检测到 uv，正在通过 uv 极速构建虚拟环境...
        uv venv --python 3.10 --prompt "CGo-Voice"
        uv pip install -r requirements.txt --python .venv\Scripts\python.exe
    ) else (
        echo [*] 正在通过 Python 构建虚拟环境...
        python -m venv .venv
        call .venv\Scripts\activate.bat
        python -m pip install --upgrade pip
        pip install -r requirements.txt
    )
)

rem 确保虚拟环境中存在 ffmpeg.exe (供多媒体与语音对齐引擎直接调用)
if not exist ".venv\Scripts\ffmpeg.exe" (
    if exist ".venv\Scripts\python.exe" (
        for /f "delims=" %%i in ('".venv\Scripts\python.exe" -c "import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())" 2^>nul') do (
            if exist "%%i" copy /y "%%i" ".venv\Scripts\ffmpeg.exe" >nul 2>nul
        )
    )
)

echo [*] 正在启动 CGo 播音工厂服务端 (Port 7860)...
echo ----------------------------------------------------------
echo   本机浏览器访问: http://127.0.0.1:7860
echo   如需手机/平板局域网连接，请使用: start.bat --lan
echo ----------------------------------------------------------

if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" server.py %*
) else (
    python server.py %*
)

pause
