#!/usr/bin/env python3
"""
CGo Voice - 预训练声学大模型与 ASR 资源自动管理器
支持：
1. 快速检查 F5-TTS 与 FunASR 模型完整性
2. 命令行一键预下载（支持国内高速镜像 hf-mirror 与官方源）
3. 供 server.py API 调用的后台下载与状态检测模块
"""

import os
import sys
import shutil
import argparse
import importlib.util
import subprocess
from pathlib import Path
from typing import Optional

# 默认启用国内极速镜像
os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")

CHATTERBOX_LIGHT_DEPS = [
    "librosa>=0.10.2",
    "conformer==0.3.2",
    "diffusers==0.29.0",
    "s3tokenizer>=0.2.0",
]


def _is_package_installed(pkg: str) -> bool:
    mod = sys.modules.get(pkg)
    if mod is not None:
        if getattr(mod, "__spec__", None) is not None or getattr(mod, "__path__", None) or getattr(mod, "__file__", None):
            return True
    try:
        return importlib.util.find_spec(pkg) is not None
    except ValueError:
        return pkg in sys.modules


def is_chatterbox_runtime_installed():
    """检查内置 Chatterbox-VC (S3Gen) 所需 Python 包是否已安装（不触发模块执行）。"""
    required = ["chatterbox", "conformer", "diffusers", "s3tokenizer", "librosa"]
    missing = [pkg for pkg in required if not _is_package_installed(pkg)]
    return len(missing) == 0, missing


def _find_uv_cmd():
    uv = shutil.which("uv")
    if uv:
        return uv
    fallback = Path.home() / ".local" / "bin" / "uv"
    if fallback.exists() and os.access(fallback, os.X_OK):
        return str(fallback)
    return None


def ensure_chatterbox_runtime_installed(progress_callback=None):
    """按需安装内置 Chatterbox-VC 轻量运行时（chatterbox-tts 使用 --no-deps 保护主环境）。"""
    ok, missing = is_chatterbox_runtime_installed()
    if ok:
        return True

    env = os.environ.copy()
    uv_cmd = _find_uv_cmd()
    dep_pkgs = [p for p in CHATTERBOX_LIGHT_DEPS if p.split("=")[0].split(">")[0] in missing]

    pypi_candidates = []
    for raw_url in (
        env.get("UV_DEFAULT_INDEX", ""),
        env.get("PIP_INDEX_URL", ""),
        "https://mirrors.aliyun.com/pypi/simple",
        "https://mirrors.cloud.tencent.com/pypi/simple",
        "https://pypi.tuna.tsinghua.edu.cn/simple",
        "https://pypi.org/simple",
    ):
        clean_url = (raw_url or "").strip().rstrip("/")
        if clean_url and clean_url not in pypi_candidates:
            pypi_candidates.append(clean_url)

    def _install_with_fallback(pip_args):
        last_err = "依赖安装失败"
        for index_url in pypi_candidates:
            attempt_env = env.copy()
            attempt_env["PIP_INDEX_URL"] = index_url
            attempt_env["UV_DEFAULT_INDEX"] = index_url
            for stale_key in ("UV_INDEX_URL", "UV_INDEX", "PIP_EXTRA_INDEX_URL", "UV_EXTRA_INDEX_URL"):
                attempt_env.pop(stale_key, None)
            if uv_cmd:
                cmd = [uv_cmd, "pip", "install", "--python", sys.executable, "--default-index", index_url, *pip_args]
            else:
                cmd = [sys.executable, "-m", "pip", "install", "--index-url", index_url, *pip_args]
            res = subprocess.run(cmd, env=attempt_env, capture_output=True, text=True)
            if res.returncode == 0:
                return True, ""
            last_err = (res.stderr or res.stdout or "依赖安装失败").strip()[-300:]
        return False, last_err

    try:
        if dep_pkgs:
            if progress_callback:
                progress_callback(f"正在安装内置 VC 轻量依赖: {', '.join(dep_pkgs)}...", 20)
            ok_dep, msg = _install_with_fallback(dep_pkgs)
            if not ok_dep:
                if progress_callback:
                    progress_callback(f"轻量依赖安装失败: {msg}", -1)
                return False

        if "chatterbox" in missing:
            if progress_callback:
                progress_callback("正在安装 chatterbox-tts (--no-deps 保护主环境)...", 45)
            ok_cb, msg = _install_with_fallback(["--no-deps", "chatterbox-tts"])
            if not ok_cb:
                if progress_callback:
                    progress_callback(f"chatterbox-tts 安装失败: {msg}", -1)
                return False
    except Exception as e:
        if progress_callback:
            progress_callback(f"内置 VC 运行时安装异常: {e}", -1)
        return False

    ok_after, _ = is_chatterbox_runtime_installed()
    return ok_after

def get_cache_paths():
    hf_hub_cache = os.environ.get("HF_HUB_CACHE", "").strip()
    hf_home = os.environ.get("HF_HOME", "").strip()
    if hf_hub_cache:
        hf_cache = Path(hf_hub_cache)
    elif hf_home:
        hf_home_path = Path(hf_home)
        hf_cache = hf_home_path / "hub" if (hf_home_path / "hub").exists() else hf_home_path
    else:
        hf_cache = Path.home() / ".cache" / "huggingface" / "hub"

    ms_cache_env = os.environ.get("MODELSCOPE_CACHE", "").strip()
    ms_cache = Path(ms_cache_env) if ms_cache_env else (Path.home() / ".cache" / "modelscope")
    return hf_cache, ms_cache

def check_models_status():
    """
    检查 F5-TTS 底模、Vocos 声码器与 FunASR 离线语音识别模型就绪情况
    """
    hf_cache, ms_cache = get_cache_paths()
    hf_candidates = [hf_cache]
    hf_home = os.environ.get("HF_HOME", "").strip()
    if hf_home and not os.environ.get("HF_HUB_CACHE", "").strip():
        hf_home_path = Path(hf_home)
        for p in (hf_home_path / "hub", hf_home_path):
            if p not in hf_candidates:
                hf_candidates.append(p)

    # 1. 检查 F5-TTS 模型
    f5_files = []
    for cand in hf_candidates:
        if cand.exists():
            f5_files = list(cand.glob("models--SWivid--F5-TTS/**/model_*.safetensors"))
            if f5_files:
                break
    f5_ok = len(f5_files) > 0

    # 2. 检查 Vocos 声码器
    vocos_files = []
    for cand in hf_candidates:
        if cand.exists():
            vocos_files = list(cand.glob("models--charactr--vocos-mel-24khz/**/pytorch_model.bin"))
            if vocos_files:
                break
    vocos_ok = len(vocos_files) > 0
    
    # 3. 检查 FunASR (paraformer-zh)
    asr_ok = False
    if ms_cache.exists():
        asr_matches = list(ms_cache.glob("**/*paraformer*/**/model.pt")) + \
                      list(ms_cache.glob("**/*paraformer*/**/am.mvn")) + \
                      list(ms_cache.glob("**/*paraformer*/**/model.pb"))
        asr_ok = len(asr_matches) > 0

    # 4. 检查可选内置声线重配模型 Chatterbox-VC (S3Gen)
    cb_files = []
    for cand in hf_candidates:
        if cand.exists():
            cb_files = list(cand.glob("models--ResembleAI--chatterbox/**/s3gen.safetensors"))
            if cb_files:
                break
    cb_ok = len(cb_files) > 0
    cb_runtime_ok, cb_missing = is_chatterbox_runtime_installed()

    all_ready = f5_ok and vocos_ok and asr_ok

    return {
        "all_ready": all_ready,
        "vc_ready": cb_ok,
        "f5_tts": {
            "name": "F5-TTS 连续流匹配扩散大模型 (F5TTS_v1_Base)",
            "ready": f5_ok,
            "approx_size": "1.2 GB",
            "path": str(f5_files[0]) if f5_ok else None
        },
        "vocos": {
            "name": "Vocos 24kHz 声码器 (vocos-mel-24khz)",
            "ready": vocos_ok,
            "approx_size": "50 MB",
            "path": str(vocos_files[0]) if vocos_ok else None
        },
        "asr": {
            "name": "FunASR 中文语音识别模型 (paraformer-zh)",
            "ready": asr_ok,
            "approx_size": "800 MB",
            "path": "ModelScope Cache" if asr_ok else None
        },
        "chatterbox_vc": {
            "name": "Chatterbox-VC 声线重配内置底模 (S3Gen)",
            "ready": cb_ok,
            "runtime_ready": cb_runtime_ok,
            "missing_packages": cb_missing,
            "optional": True,
            "approx_size": "1.0 GB",
            "path": str(cb_files[0]) if cb_ok else None
        }
    }


def _sync_hf_endpoint(endpoint: str) -> str:
    clean = (endpoint or "").strip().rstrip("/") or "https://huggingface.co"
    template = f"{clean}/{{repo_id}}/resolve/{{revision}}/{{filename}}"
    os.environ["HF_ENDPOINT"] = clean
    try:
        import huggingface_hub.constants as hf_consts
        import huggingface_hub.file_download as hf_fd

        hf_consts.ENDPOINT = clean
        hf_consts.HUGGINGFACE_CO_URL_TEMPLATE = template
        hf_fd.HUGGINGFACE_CO_URL_TEMPLATE = template
        for mod_name, mod in list(sys.modules.items()):
            if not mod_name.startswith("huggingface_hub") or mod is None:
                continue
            if isinstance(getattr(mod, "ENDPOINT", None), str):
                setattr(mod, "ENDPOINT", clean)
            if isinstance(getattr(mod, "HUGGINGFACE_CO_URL_TEMPLATE", None), str):
                setattr(mod, "HUGGINGFACE_CO_URL_TEMPLATE", template)
    except Exception:
        pass
    return clean


def _build_hf_endpoint_candidates(mirror: Optional[str] = None):
    if mirror is not None:
        primary = mirror.strip().rstrip("/") or "https://huggingface.co"
    else:
        primary = os.environ.get("HF_ENDPOINT", "https://hf-mirror.com").strip().rstrip("/") or "https://huggingface.co"

    candidates = [primary]
    if primary == "https://hf-mirror.com":
        candidates.append("https://huggingface.co")
    elif primary == "https://huggingface.co":
        candidates.append("https://hf-mirror.com")
    else:
        for ep in ("https://huggingface.co", "https://hf-mirror.com"):
            if ep not in candidates:
                candidates.append(ep)
    return candidates


def download_hf_file_with_fallback(
    repo_id: str,
    filename: str,
    mirror: Optional[str] = None,
    progress_callback=None,
    prefer_local: bool = True,
) -> str:
    """本地缓存优先 + hf-mirror.com ↔ huggingface.co 自动回退下载。"""
    from huggingface_hub import hf_hub_download

    if prefer_local:
        try:
            return hf_hub_download(
                repo_id=repo_id,
                filename=filename,
                local_files_only=True,
            )
        except Exception:
            pass

    endpoints = _build_hf_endpoint_candidates(mirror)
    errors = []
    for idx, ep in enumerate(endpoints):
        if idx > 0:
            msg = f"镜像节点暂不可用，正在自动切换至 {ep} 下载..."
            print(f"  [!] {msg}")
            if progress_callback:
                progress_callback(msg, 65)
        _sync_hf_endpoint(ep)
        try:
            return hf_hub_download(
                repo_id=repo_id,
                filename=filename,
                endpoint=ep,
            )
        except Exception as e:
            errors.append(f"{ep}: {e}")
    raise RuntimeError("所有模型源均下载失败: " + " | ".join(errors))


def download_chatterbox_vc_model(mirror="https://hf-mirror.com", progress_callback=None, install_runtime=True):
    """按需下载可选的内置 Chatterbox-VC (S3Gen) 权重，并可选补装轻量运行时。"""
    if install_runtime:
        if progress_callback:
            progress_callback("正在检查内置 Chatterbox-VC 运行时依赖...", 10)
        if not ensure_chatterbox_runtime_installed(progress_callback=progress_callback):
            return False

    if progress_callback:
        progress_callback("正在从镜像拉取 Chatterbox-VC (s3gen.safetensors, 约 1.0GB)...", 60)
    print("\n[VC] 正在校验/下载 Chatterbox-VC S3Gen 底模...")
    try:
        local_path = download_hf_file_with_fallback(
            repo_id="ResembleAI/chatterbox",
            filename="s3gen.safetensors",
            mirror=mirror,
            progress_callback=progress_callback,
            prefer_local=True,
        )
        print(f"  ✓ Chatterbox-VC S3Gen 模型就绪: {local_path}")
        if progress_callback:
            progress_callback("内置 Chatterbox-VC 底模与运行时已全部就绪！", 100)
        return True
    except Exception as e:
        print(f"  ✕ Chatterbox-VC 模型下载异常: {e}")
        if progress_callback:
            progress_callback(f"Chatterbox-VC 下载异常: {e}", -1)
        return False

def download_models(mirror="https://hf-mirror.com", progress_callback=None):
    """
    下载所需的声学大模型与 ASR 模型
    """
    endpoints = _build_hf_endpoint_candidates(mirror)
    _sync_hf_endpoint(endpoints[0])
        
    print("=" * 60)
    print("  CGo Voice · 预训练声学大模型自动配置与下载器")
    print(f"  镜像节点: {os.environ.get('HF_ENDPOINT', '默认官方源')}")
    print("=" * 60)

    # 1. 预载 F5-TTS 与 Vocos
    if progress_callback:
        progress_callback("正在准备获取 F5-TTS 连续流匹配扩散大模型 (约 1.2GB)...", 20)
    print("\n[1/2] 正在校验/下载 F5-TTS 与 Vocos 声学底模...")
    f5_errors = []
    f5_ok = False
    for idx, ep in enumerate(endpoints):
        if idx > 0:
            msg = f"镜像节点暂不可用，正在自动切换至 {ep} 重试 F5-TTS..."
            print(f"  [!] {msg}")
            if progress_callback:
                progress_callback(msg, 35)
        _sync_hf_endpoint(ep)
        try:
            from f5_tts.api import F5TTS
            # 初始化时会通过 cached_path 自动从 HuggingFace/hf-mirror 下载到本地缓存
            # 强制指定设备为 cpu，仅触发模型拉取
            _ = F5TTS(device="cpu")
            print("  ✓ F5-TTS 与 Vocos 模型就绪！")
            f5_ok = True
            break
        except Exception as e:
            f5_errors.append(f"{ep}: {e}")
    if not f5_ok:
        err_msg = " | ".join(f5_errors)
        print(f"  ✕ F5-TTS 模型获取出现异常: {err_msg}")
        if progress_callback:
            progress_callback(f"F5-TTS 下载异常: {err_msg}", -1)
        return False

    # 2. 预载 FunASR
    if progress_callback:
        progress_callback("正在准备获取 FunASR paraformer-zh 语音识别模型 (约 800MB)...", 70)
    print("\n[2/2] 正在校验/下载 FunASR 工业级离线转录模型...")
    try:
        from funasr import AutoModel
        _ = AutoModel(model='paraformer-zh', device='cpu', disable_update=True)
        print("  ✓ FunASR 识别模型就绪！")
    except Exception as e:
        print(f"  ✕ FunASR 模型获取出现异常: {e}")
        if progress_callback:
            progress_callback(f"FunASR 下载异常: {e}", -1)
        return False

    if progress_callback:
        progress_callback("所有模型组件校验并准备就绪！", 100)
    print("\n[完成] 所有声学与识别模型配置就绪，可直接启动 CGo Voice 播音工厂！")
    return True

def main():
    parser = argparse.ArgumentParser(description="CGo Voice 模型下载与健康状态检查器")
    parser.add_argument("--check-only", action="store_true", help="仅检查本地模型状态，不执行下载")
    parser.add_argument("--official", action="store_true", help="使用 Hugging Face 官方源 (非国内镜像)")
    parser.add_argument("--include-vc", action="store_true", help="同时下载可选内置声线重配底模 Chatterbox-VC (S3Gen)")
    args = parser.parse_args()

    status = check_models_status()
    print("\n--- 本地模型就绪检测 ---")
    for key in ["f5_tts", "vocos", "asr", "chatterbox_vc"]:
        item = status[key]
        opt_tag = " [可选]" if item.get("optional") else ""
        mark = "✓ 已就绪" if item["ready"] else "✕ 缺失"
        print(f"  [{mark}] {item['name']}{opt_tag} ({item['approx_size']})")
        if item.get("path"):
            print(f"         位置: {item['path']}")

    if args.check_only:
        sys.exit(0 if status["all_ready"] else 1)

    mirror = None if args.official else "https://hf-mirror.com"
    if not status["all_ready"]:
        success = download_models(mirror=mirror)
        if not success:
            sys.exit(1)
    else:
        print("\n所有核心组件均已就绪，无需重复下载！")

    if args.include_vc and not status["chatterbox_vc"]["ready"]:
        vc_ok = download_chatterbox_vc_model(mirror=mirror)
        sys.exit(0 if vc_ok else 1)

if __name__ == "__main__":
    main()
