@echo off
chcp 65001 >nul
title CGo Voice · CGo 播音工厂

echo ==========================================================
echo           CGo Voice · CGo 播音工厂
echo  (基于 F5-TTS 连续流匹配大模型 · 智能全平台硬件加速)
echo ==========================================================

if not defined HF_ENDPOINT set HF_ENDPOINT=https://hf-mirror.com
if not defined PIP_INDEX_URL set PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
if not defined PIP_EXTRA_INDEX_URL set PIP_EXTRA_INDEX_URL=https://pypi.org/simple
if not defined UV_DEFAULT_INDEX set UV_DEFAULT_INDEX=%PIP_INDEX_URL%

if not exist ".venv\Scripts\python.exe" (
    echo [*] 未检测到虚拟环境，正在自动初始化环境...
    where nvidia-smi >nul 2>nul
    if not errorlevel 1 (
        echo [提示] 检测到 NVIDIA 显卡；如需启用 CUDA FP16 极速推理，后续可执行：
        echo        .venv\Scripts\pip install torch torchaudio --index-url https://download.pytorch.org/whl/cu121
    )
    where uv >nul 2>nul
    if not errorlevel 1 (
        echo [*] 检测到 uv，正在通过 uv 极速构建虚拟环境...
        uv venv --python 3.10 --prompt "CGo-Voice"
        if errorlevel 1 (
            echo [!] 虚拟环境创建失败，请检查 Python 3.10+ 环境。
            pause
            exit /b 1
        )
    ) else (
        echo [*] 正在通过 Python 构建虚拟环境...
        python -m venv .venv
        if errorlevel 1 (
            echo [!] 虚拟环境创建失败，请确认已安装 Python 3.10+ 并勾选 Add Python to PATH。
            pause
            exit /b 1
        )
    )
)

".venv\Scripts\python.exe" -c "import fastapi, f5_tts, funasr" >nul 2>nul
if errorlevel 1 (
    echo [*] 正在安装或补齐运行依赖 ^(首次耗时约 2~5 分钟^)...
    where uv >nul 2>nul
    if not errorlevel 1 (
        uv pip install -r requirements.txt --python .venv\Scripts\python.exe
        if errorlevel 1 (
            echo [!] 依赖安装失败，请检查网络连接或 PyPI 镜像配置。
            pause
            exit /b 1
        )
    ) else (
        ".venv\Scripts\python.exe" -m pip install --upgrade pip
        ".venv\Scripts\python.exe" -m pip install -r requirements.txt
        if errorlevel 1 (
            echo [!] 依赖安装失败，请检查网络连接或 PyPI 镜像配置。
            pause
            exit /b 1
        )
    )
)

rem 按需补齐内置 Chatterbox-VC (S3Gen) 轻量依赖与运行时 (兼容老用户升级)
".venv\Scripts\python.exe" -c "import conformer, diffusers, s3tokenizer, librosa" >nul 2>nul
if errorlevel 1 (
    echo [*] 正在补齐内置声线重配引擎轻量依赖 ^(conformer/diffusers/s3tokenizer/librosa^)...
    where uv >nul 2>nul
    if not errorlevel 1 (
        uv pip install --python .venv\Scripts\python.exe "librosa>=0.10.2" "conformer==0.3.2" "diffusers==0.29.0" "s3tokenizer>=0.2.0" || echo [!] 内置 VC 轻量依赖暂未完成安装，可稍后在 Web 底模管理中心一键补装
    ) else (
        ".venv\Scripts\python.exe" -m pip install "librosa>=0.10.2" "conformer==0.3.2" "diffusers==0.29.0" "s3tokenizer>=0.2.0" || echo [!] 内置 VC 轻量依赖暂未完成安装，可稍后在 Web 底模管理中心一键补装
    )
)

".venv\Scripts\python.exe" -c "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('chatterbox') else 1)" >nul 2>nul
if errorlevel 1 (
    echo [*] 正在安装内置声线重配引擎轻量运行时 ^(chatterbox-tts --no-deps^)...
    where uv >nul 2>nul
    if not errorlevel 1 (
        uv pip install --no-deps chatterbox-tts --python .venv\Scripts\python.exe || echo [!] 内置 VC 运行时暂未完成安装，可稍后在 Web 底模管理中心一键补装
    ) else (
        ".venv\Scripts\python.exe" -m pip install --no-deps chatterbox-tts || echo [!] 内置 VC 运行时暂未完成安装，可稍后在 Web 底模管理中心一键补装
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
