#!/usr/bin/env python3
"""
CGo Voice - CGo 播音工厂主服务
集成深度声学克隆引擎 + 现代化 Web 播音工作台
"""
import os
import sys
import re
import io
import copy
import hmac
import math
import socket
import wave
import time
import json
import uuid
import shutil
import hashlib
import zipfile
import asyncio
import inspect
import argparse
import threading
import subprocess
import functools
from datetime import datetime, timezone
from contextlib import contextmanager
from pathlib import Path
from typing import Optional, List, Any, Dict, Callable, Tuple
import numpy as np

tts_engine_lock = threading.Lock()
tasks_lock = threading.RLock()
model_download_lock = threading.Lock()

from fastapi import FastAPI, Request, UploadFile, File, Form, HTTPException, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, Response, JSONResponse
from pydantic import BaseModel, Field, ConfigDict
import uvicorn

# 基础目录
BASE_DIR = Path(__file__).resolve().parent
VOICES_DIR = BASE_DIR / "voices"
OUTPUTS_DIR = BASE_DIR / "outputs"
STATIC_DIR = BASE_DIR / "static"
IS_WIN = sys.platform == "win32"
VENV_BIN = BASE_DIR / ".venv" / ("Scripts" if IS_WIN else "bin")

# 优先确保并引入虚拟环境中的 ffmpeg，供 pydub 与多媒体引擎无警告调用
ffmpeg_name = "ffmpeg.exe" if IS_WIN else "ffmpeg"
ffmpeg_bin = VENV_BIN / ffmpeg_name
if not ffmpeg_bin.exists():
    try:
        import imageio_ffmpeg
        ffmpeg_exe = Path(imageio_ffmpeg.get_ffmpeg_exe())
        if ffmpeg_exe.exists():
            try:
                VENV_BIN.mkdir(parents=True, exist_ok=True)
                ffmpeg_bin.unlink(missing_ok=True)
                ffmpeg_bin.symlink_to(ffmpeg_exe)
            except Exception:
                shutil.copy2(ffmpeg_exe, ffmpeg_bin)
    except Exception:
        pass


def _get_ffmpeg_cmd() -> str:
    """统一跨平台获取可用的 ffmpeg 可执行文件路径"""
    if ffmpeg_bin.exists():
        return str(ffmpeg_bin)
    return shutil.which("ffmpeg") or "ffmpeg"


if ffmpeg_bin.exists():
    os.environ["PATH"] = str(VENV_BIN) + os.pathsep + os.environ.get("PATH", "")
    from pydub import AudioSegment, silence
    AudioSegment.converter = str(ffmpeg_bin)
else:
    from pydub import AudioSegment, silence

VOICES_DIR.mkdir(parents=True, exist_ok=True)
OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
STATIC_DIR.mkdir(parents=True, exist_ok=True)

from voices_manager import VoiceManager
voice_mgr = VoiceManager()

from api_v3_bridge import (
    JOB_STATUS_COMPLETED,
    JOB_STATUS_FAILED,
    JOB_STATUS_QUEUED,
    JOB_STATUS_RUNNING,
    VoiceJobTracker,
    build_voice_storyboard_plan,
)

from download_models import (
    check_models_status,
    download_models,
    download_chatterbox_vc_model,
    is_chatterbox_runtime_installed,
)
from text_normalizer import preprocess_text_for_tts
from vc_config import (
    CALIBRATIONS_DIR,
    GLOBAL_GUIDE_ID,
    get_vc_config,
    update_vc_config,
    save_global_calibration_audio,
    clear_global_calibration,
    save_node_calibration_audio,
    resolve_calibration_wav,
    delete_node_calibration_audio,
)
from vc_engine import (
    ALLOWED_SEED_VC_REPOS,
    convert_voice_audio,
    get_seed_vc_status,
    install_seed_vc_plugin,
    is_valid_python_executable,
)

from contextlib import asynccontextmanager

# 任务状态存储与幂等索引
TASKS_DB: Dict[str, Dict[str, Any]] = {}
IDEMPOTENCY_DB: Dict[str, Dict[str, Any]] = {}

DEFAULT_TASK_TTL_SECONDS = int(os.environ.get("CGO_VOICE_TASK_TTL_SECONDS", "3600"))
DEFAULT_TASK_TIMEOUT_SECONDS = float(os.environ.get("CGO_VOICE_TASK_TIMEOUT_SECONDS", "300"))
DEFAULT_REALTIME_TIMEOUT_SECONDS = float(os.environ.get("CGO_VOICE_REALTIME_TIMEOUT_SECONDS", "60"))
TTL_SWEEP_INTERVAL_SECONDS = float(os.environ.get("CGO_VOICE_TTL_SWEEP_INTERVAL_SECONDS", "30"))

# 可注入的音色鉴权钩子: fn(request, voice_id, voice) -> bool | (bool, reason)
voice_auth_hook: Optional[Callable[..., Any]] = None

mobile_drafts_lock = threading.Lock()
v3_storyboard_lock = threading.Lock()
chatterbox_setup_lock = threading.Lock()
seed_vc_install_lock = threading.Lock()
V3_STORYBOARD_TRACKER = VoiceJobTracker(
    max_jobs=256,
    default_ttl_seconds=float(DEFAULT_TASK_TTL_SECONDS),
)
CHATTERBOX_SETUP_STATE = {"status": "idle", "message": "就绪", "progress": 0}
SEED_VC_INSTALL_STATE = {"status": "idle", "message": "就绪", "progress": 0}
MOBILE_DRAFTS_FILE = OUTPUTS_DIR / ".mobile_drafts.json"
SERVER_RUNTIME = {
    "host": "127.0.0.1",
    "port": 7860,
    "token": os.environ.get("CGOVOICE_TOKEN", "").strip(),
}
MAX_AUDIO_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_VC_AUDIO_UPLOAD_BYTES = 500 * 1024 * 1024
ALLOWED_MODEL_MIRRORS = {"", "https://hf-mirror.com", "https://huggingface.co"}
_LAN_IP_CACHE: Dict[str, Any] = {"ts": 0.0, "ips": []}
_last_outputs_prune_ts = 0.0
_outputs_prune_lock = threading.Lock()


def _prune_tasks_db(max_tasks: int = 100) -> None:
    """保留最近 max_tasks 条任务记录，优先淘汰已完成的旧任务"""
    with tasks_lock:
        if len(TASKS_DB) <= max_tasks:
            return
        for tid in list(TASKS_DB.keys()):
            if len(TASKS_DB) <= max_tasks:
                break
            if TASKS_DB[tid].get("status") != "processing":
                TASKS_DB.pop(tid, None)


def _prune_old_outputs(max_age_sec: int = 86400) -> None:
    """清理超过 max_age_sec 的历史生成音频与打包缓存（保护收件箱草稿关联干声）"""
    if not OUTPUTS_DIR.exists():
        return
    protected_files = set()
    for d in _load_mobile_drafts():
        fn = d.get("audio_filename")
        if isinstance(fn, str) and fn:
            protected_files.add(fn)
    cutoff = time.time() - max_age_sec
    for p in OUTPUTS_DIR.iterdir():
        if p.name.startswith(".") or p.name in protected_files or not p.is_file():
            continue
        try:
            if p.stat().st_mtime < cutoff:
                p.unlink(missing_ok=True)
        except OSError:
            pass


def _maybe_prune_old_outputs(interval_sec: int = 3600) -> None:
    """节流触发 outputs/ 过期清理，避免常驻服务磁盘持续增长"""
    global _last_outputs_prune_ts
    now = time.time()
    with _outputs_prune_lock:
        if now - _last_outputs_prune_ts < interval_sec:
            return
        _last_outputs_prune_ts = now
    _prune_old_outputs()

os.environ["HF_ENDPOINT"] = os.environ.get("HF_ENDPOINT", "https://hf-mirror.com")
os.environ["PYTORCH_ENABLE_MPS_FALLBACK"] = "1"

# 跨平台硬件探针 (带 LRU 缓存，避免高频调用重复触发系统进程开销)
@functools.lru_cache(maxsize=1)
def _detect_hardware_cached() -> Dict[str, Any]:
    """
    智能探针：动态检测可用算力加速环境 (NVIDIA CUDA / Apple Silicon MPS / CPU)
    彻底告别芯片型号硬编码，原生跨平台支持
    """
    import platform
    try:
        import torch
    except ImportError:
        torch = None

    # 1. 优先检测 NVIDIA CUDA (Linux / Windows / x86 服务器)
    if torch is not None and torch.cuda.is_available():
        gpu_name = torch.cuda.get_device_name(0)
        vram_bytes = torch.cuda.get_device_properties(0).total_memory
        vram_gb = round(vram_bytes / (1024 ** 3), 1)
        cuda_ver = torch.version.cuda or "N/A"
        return {
            "device": "cuda",
            "device_name": f"{gpu_name} · CUDA 加速",
            "short_name": gpu_name,
            "acceleration": f"CUDA {cuda_ver} · {vram_gb}GB 显存",
            "precision": "fp16",
            "is_gpu": True
        }

    # 2. 其次检测 Apple Silicon Metal (MPS 加速)
    if torch is not None and hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
        chip_desc = "Apple Silicon"
        try:
            res = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True, timeout=1)
            if res.returncode == 0 and res.stdout.strip():
                chip_desc = res.stdout.strip()
        except Exception:
            pass
        return {
            "device": "mps",
            "device_name": f"{chip_desc} · Metal 加速",
            "short_name": chip_desc,
            "acceleration": "Apple Metal 加速",
            "precision": "fp16",
            "is_gpu": True
        }

    # 3. 兜底纯 CPU 模式 (Intel / AMD / 老款架构)
    cpu_arch = platform.machine()
    cpu_count = os.cpu_count() or 4
    return {
        "device": "cpu",
        "device_name": f"{cpu_arch} CPU ({cpu_count} 核)",
        "short_name": f"CPU ({cpu_arch})",
        "acceleration": f"CPU 多核运行 ({cpu_count} 核)",
        "precision": "fp32",
        "is_gpu": False
    }

def detect_hardware() -> Dict[str, Any]:
    return dict(_detect_hardware_cached())

# F5-TTS 连续流匹配模型单例与参考音频预处理缓存
f5_instance = None
_REF_AUDIO_CACHE: Dict[tuple, tuple] = {}


def get_f5_model():
    global f5_instance
    if f5_instance is None:
        hw = detect_hardware()
        print(f"[CGo Voice] 正在初始化 F5-TTS 连续流匹配扩散大模型 ({hw['device_name']})...")
        from f5_tts.api import F5TTS
        f5_instance = F5TTS(device=hw["device"])
        if hw["device"] in ("cuda", "mps") and getattr(f5_instance, "ema_model", None) is not None:
            try:
                f5_instance.ema_model.half()
                print(f"[CGo Voice] 已启用 {hw['device'].upper()} FP16 半精度推理加速")
            except Exception as half_err:
                print(f"[CGo Voice] FP16 切换回退至 FP32: {half_err}")
        print(f"[CGo Voice] F5-TTS 模型初始化完成，就绪设备: {hw['device']}")
    return f5_instance


def _get_cached_ref_audio(ref_audio: Path, prompt_text: str) -> tuple:
    """缓存预处理后的参考音频张量与提示文本，消除实时合成时的重复剪辑与重采样开销"""
    import torchaudio
    from f5_tts.infer.utils_infer import preprocess_ref_audio_text, target_sample_rate

    resolved = ref_audio.resolve()
    if not resolved.exists():
        raise FileNotFoundError(f"参考音频不存在: {resolved}")
    mtime_ns = resolved.stat().st_mtime_ns
    clean_prompt = prompt_text.strip() if prompt_text and prompt_text.strip() else " "
    cache_key = (str(resolved), mtime_ns, clean_prompt)
    if cache_key in _REF_AUDIO_CACHE:
        return _REF_AUDIO_CACHE[cache_key]

    proc_file = None
    try:
        proc_file, proc_text = preprocess_ref_audio_text(
            str(resolved), clean_prompt, show_info=lambda *a, **k: None
        )
        audio_tensor, sr = torchaudio.load(proc_file)
    finally:
        if proc_file:
            try:
                proc_path = Path(proc_file).resolve()
                if proc_path != resolved and proc_path.exists():
                    proc_path.unlink(missing_ok=True)
            except Exception:
                pass

    if not proc_text:
        proc_text = " "

    if audio_tensor.shape[0] > 1:
        audio_tensor = audio_tensor.mean(dim=0, keepdim=True)
    if sr != target_sample_rate:
        audio_tensor = torchaudio.transforms.Resample(sr, target_sample_rate)(audio_tensor)
        sr = target_sample_rate

    if len(_REF_AUDIO_CACHE) >= 16:
        oldest_key = next(iter(_REF_AUDIO_CACHE))
        _REF_AUDIO_CACHE.pop(oldest_key, None)
    _REF_AUDIO_CACHE[cache_key] = (audio_tensor, sr, proc_text)
    return _REF_AUDIO_CACHE[cache_key]


def _trim_and_pad_numpy(wav: np.ndarray, sr: int, text: str) -> np.ndarray:
    """纯内存 NumPy 首尾静音裁剪与标点短停顿追加（免写盘与 pydub 扫描）"""
    arr = np.asarray(wav, dtype=np.float32).reshape(-1)
    if arr.size == 0:
        return arr

    win = max(1, int(sr * 0.01))
    n_frames = arr.size // win
    if n_frames > 2:
        frames = arr[: n_frames * win].reshape(n_frames, win)
        rms = np.sqrt(np.mean(frames * frames, axis=1))
        active = np.where(rms >= 0.01)[0]
        if active.size > 0:
            pad_samples = int(sr * 0.005)
            start = max(0, int(active[0]) * win - pad_samples)
            end = min(arr.size, int(active[-1] + 1) * win + pad_samples)
            arr = arr[start:end]

    clean_text = text.strip()
    if clean_text.endswith(("。", "！", "？", ".", "!", "?")):
        tail_ms = 220
    elif clean_text.endswith(("，", "、", ",")):
        tail_ms = 120
    elif clean_text.endswith(("：", ":")):
        tail_ms = 90
    else:
        tail_ms = 40
    if tail_ms > 0:
        arr = np.concatenate([arr, np.zeros(int(sr * tail_ms / 1000), dtype=np.float32)])
    return np.clip(arr, -1.0, 1.0)


def _encode_wav_bytes(wav: np.ndarray, sr: int) -> bytes:
    """将 float32 单声道波形直接编码为 16-bit PCM WAV 字节流"""
    pcm = (np.clip(wav, -1.0, 1.0) * 32767.0).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sr))
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()

def _extract_request_id(request: Optional[Request] = None) -> str:
    if request is not None:
        state_rid = getattr(getattr(request, "state", None), "request_id", None)
        if state_rid:
            return str(state_rid)
        header_rid = request.headers.get("X-Request-Id") or request.headers.get("x-request-id")
        if header_rid and header_rid.strip():
            return header_rid.strip()
    return uuid.uuid4().hex


def _error_response(
    status_code: int,
    code: str,
    detail: str,
    request_id: Optional[str] = None,
    extra: Optional[Dict[str, Any]] = None,
) -> JSONResponse:
    rid = request_id or uuid.uuid4().hex
    payload: Dict[str, Any] = {
        "detail": str(detail),
        "message": str(detail),
        "code": code,
        "error_code": code,
        "errorCode": code,
        "requestId": rid,
        "request_id": rid,
    }
    if extra:
        for k, v in extra.items():
            if k not in payload:
                payload[k] = v
    return JSONResponse(
        status_code=status_code,
        content=payload,
        headers={"X-Request-Id": rid},
    )


def _iso_utc_from_ts(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def _iso_utc_now() -> str:
    return _iso_utc_from_ts(time.time())


def _is_env_truthy(val: Optional[str]) -> bool:
    return str(val or "").strip().lower() in ("1", "true", "yes", "on")


def _get_task_timeout_seconds() -> float:
    raw = os.environ.get("CGO_VOICE_TASK_TIMEOUT_SECONDS")
    if raw:
        try:
            val = float(raw)
            if val > 0:
                return val
        except (TypeError, ValueError):
            pass
    return float(DEFAULT_TASK_TIMEOUT_SECONDS)


def _get_realtime_timeout_seconds() -> float:
    raw = os.environ.get("CGO_VOICE_REALTIME_TIMEOUT_SECONDS")
    if raw:
        try:
            val = float(raw)
            if val > 0:
                return val
        except (TypeError, ValueError):
            pass
    return float(DEFAULT_REALTIME_TIMEOUT_SECONDS)


def _ensure_models_ready(request_id: str) -> Optional[JSONResponse]:
    try:
        status = check_models_status()
    except Exception as exc:
        return _error_response(
            503,
            "MODEL_NOT_READY",
            f"声学底模状态检测失败: {exc}",
            request_id=request_id,
        )
    if not isinstance(status, dict) or not bool(status.get("all_ready")):
        return _error_response(
            503,
            "MODEL_NOT_READY",
            "声学底模尚未就绪，请先完成模型下载或初始化",
            request_id=request_id,
            extra={"model_details": status if isinstance(status, dict) else None},
        )
    return None


def _extract_auth_token(request: Optional[Request]) -> Optional[str]:
    if request is None:
        return None
    auth_header = request.headers.get("Authorization") or request.headers.get("authorization") or ""
    if auth_header:
        parts = auth_header.strip().split(None, 1)
        if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
            return parts[1].strip()
    for hdr in ("X-API-Key", "x-api-key", "X-Voice-Token", "x-voice-token"):
        val = request.headers.get(hdr)
        if val and val.strip():
            return val.strip()
    return None


def _is_auth_required() -> bool:
    return (
        _is_env_truthy(os.environ.get("CGO_VOICE_REQUIRE_AUTH"))
        or _is_env_truthy(os.environ.get("CGO_VOICE_ENFORCE_AUTH"))
    )


def _get_expected_auth_tokens() -> List[str]:
    return [
        tok
        for tok in (
            os.environ.get("CGO_VOICE_AUTH_TOKEN", "").strip(),
            os.environ.get("CGO_VOICE_API_KEY", "").strip(),
        )
        if tok
    ]


def _is_auth_active() -> bool:
    return voice_auth_hook is not None or _is_auth_required() or bool(_get_expected_auth_tokens())


def check_voice_authorization(
    request: Optional[Request],
    voice_id: Optional[str],
    voice: Optional[dict] = None,
) -> Tuple[bool, str]:
    if voice_auth_hook is not None:
        try:
            hook_res = voice_auth_hook(request, voice_id, voice)
        except Exception:
            return (False, "音色访问未授权")
        if isinstance(hook_res, tuple) and len(hook_res) >= 2:
            allowed = bool(hook_res[0])
            reason = str(hook_res[1] or "音色访问未授权")
            return (allowed, "" if allowed else reason)
        allowed = bool(hook_res)
        return (allowed, "" if allowed else "音色访问未授权")

    require_auth = _is_auth_required()
    expected_tokens = _get_expected_auth_tokens()
    is_restricted = isinstance(voice, dict) and bool(voice.get("restricted") or voice.get("private"))

    if not require_auth and not expected_tokens and not is_restricted:
        return (True, "")

    provided = _extract_auth_token(request)
    if not provided or not expected_tokens:
        return (False, "音色访问未授权")
    for expected in expected_tokens:
        if hmac.compare_digest(provided, expected):
            return (True, "")
    return (False, "音色访问未授权")


def _resolve_voice(
    voice_id: Optional[str],
    allow_default: bool,
    request_id: str,
) -> Tuple[Optional[dict], Optional[JSONResponse]]:
    cleaned = str(voice_id).strip() if voice_id is not None else ""
    if cleaned:
        voice = voice_mgr.get_by_id(cleaned)
        if not voice:
            return None, _error_response(
                404,
                "VOICE_NOT_FOUND",
                f"未找到指定音色: {cleaned}",
                request_id=request_id,
            )
        return voice, None
    if allow_default:
        all_voices = voice_mgr.get_all()
        if all_voices:
            return all_voices[0], None
    return None, _error_response(
        404,
        "VOICE_NOT_FOUND",
        "未找到可用音色",
        request_id=request_id,
    )


def _resolve_idempotency_key(
    request: Request,
    body_key: Optional[str],
    request_id: str,
) -> Tuple[Optional[str], Optional[JSONResponse]]:
    header_raw = request.headers.get("Idempotency-Key") or request.headers.get("idempotency-key")
    header_key = header_raw.strip() if header_raw and header_raw.strip() else None
    body_clean = body_key.strip() if body_key and str(body_key).strip() else None
    if header_key and body_clean and header_key != body_clean:
        return None, _error_response(
            400,
            "INVALID_REQUEST",
            "请求头 Idempotency-Key 与请求体 idempotency_key 不一致",
            request_id=request_id,
        )
    return (header_key or body_clean), None


MAX_TTL_SECONDS = 86400.0 * 365.0
MIN_SPEED = 0.25
MAX_SPEED = 4.0


def _validate_ttl_seconds(ttl_seconds: Optional[float], request_id: str) -> Tuple[float, Optional[JSONResponse]]:
    if ttl_seconds is None:
        return float(DEFAULT_TASK_TTL_SECONDS), None
    if isinstance(ttl_seconds, bool):
        return 0.0, _error_response(400, "INVALID_REQUEST", "ttl_seconds 必须为有效数字", request_id=request_id)
    try:
        val = float(ttl_seconds)
    except (TypeError, ValueError):
        return 0.0, _error_response(400, "INVALID_REQUEST", "ttl_seconds 必须为有效数字", request_id=request_id)
    if not math.isfinite(val) or val <= 0 or val > MAX_TTL_SECONDS:
        return 0.0, _error_response(400, "INVALID_REQUEST", "ttl_seconds 必须为有效正数且不超过 365 天", request_id=request_id)
    return val, None


def _validate_speed(speed: Any, request_id: str, field_name: str = "speed") -> Tuple[float, Optional[JSONResponse]]:
    if isinstance(speed, bool):
        return 1.0, _error_response(400, "INVALID_REQUEST", f"{field_name} 必须为有效数字", request_id=request_id)
    try:
        val = float(speed)
    except (TypeError, ValueError):
        return 1.0, _error_response(400, "INVALID_REQUEST", f"{field_name} 必须为有效数字", request_id=request_id)
    if not math.isfinite(val) or val < MIN_SPEED or val > MAX_SPEED:
        return 1.0, _error_response(400, "INVALID_REQUEST", f"{field_name} 必须在 [{MIN_SPEED}, {MAX_SPEED}] 范围内", request_id=request_id)
    return val, None


def _compute_script_hash(explicit_hash: Optional[str], canonical_text: str) -> str:
    if explicit_hash and str(explicit_hash).strip():
        return str(explicit_hash).strip()
    digest = hashlib.sha256(canonical_text.encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


def _compute_payload_fingerprint(endpoint: str, payload: Dict[str, Any]) -> str:
    encoded = json.dumps(
        {"endpoint": endpoint, "payload": payload},
        sort_keys=True,
        ensure_ascii=False,
        default=str,
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _safe_unlink_output_file(file_path: Path) -> None:
    try:
        outputs_root = OUTPUTS_DIR.resolve()
        resolved = file_path.resolve()
        if resolved.parent == outputs_root and resolved.is_file():
            resolved.unlink(missing_ok=True)
    except Exception:
        pass


def _cleanup_task_artifacts(task_id: str, task: Optional[Dict[str, Any]] = None) -> None:
    if not OUTPUTS_DIR.exists():
        return
    prefixes = (f"{task_id}_", f"branches_{task_id}.")
    try:
        for entry in list(OUTPUTS_DIR.iterdir()):
            if entry.name.startswith(prefixes):
                _safe_unlink_output_file(entry)
    except Exception:
        pass
    if isinstance(task, dict):
        urls: List[str] = []
        if task.get("audio_url"):
            urls.append(str(task["audio_url"]))
        for seg in task.get("segments") or []:
            if isinstance(seg, dict) and seg.get("audio_url"):
                urls.append(str(seg["audio_url"]))
        for br in task.get("branches") or []:
            if isinstance(br, dict) and br.get("audio_url"):
                urls.append(str(br["audio_url"]))
        for url in urls:
            if url.startswith("/outputs/"):
                fname = url[len("/outputs/"):]
                if fname:
                    _safe_unlink_output_file(OUTPUTS_DIR / fname)


def cleanup_expired_tasks(now: Optional[float] = None) -> int:
    current = time.time() if now is None else float(now)
    removed = 0
    with tasks_lock:
        expired_task_ids = [
            tid for tid, t in TASKS_DB.items()
            if t.get("_expires_at_ts") is not None and current >= float(t["_expires_at_ts"])
        ]
        for tid in expired_task_ids:
            task = TASKS_DB.pop(tid, None)
            if task is not None:
                _cleanup_task_artifacts(tid, task)
                idem_key = task.get("idempotencyKey")
                if idem_key and idem_key in IDEMPOTENCY_DB:
                    entry = IDEMPOTENCY_DB.get(idem_key)
                    if entry and entry.get("task_id") == tid:
                        IDEMPOTENCY_DB.pop(idem_key, None)
                removed += 1

        expired_idem_keys = [
            k for k, entry in IDEMPOTENCY_DB.items()
            if not entry.get("in_flight")
            and entry.get("expires_at_ts") is not None
            and current >= float(entry["expires_at_ts"])
        ]
        for k in expired_idem_keys:
            entry = IDEMPOTENCY_DB.pop(k, None)
            if entry and entry.get("endpoint") == "/api/phrase/preview":
                resp = entry.get("response") or {}
                audio_url = resp.get("audio_url") or ""
                if isinstance(audio_url, str) and audio_url.startswith("/outputs/"):
                    _safe_unlink_output_file(OUTPUTS_DIR / audio_url[len("/outputs/"):])
            removed += 1
    with v3_storyboard_lock:
        removed += len(V3_STORYBOARD_TRACKER.expire_jobs(now=current))
    return removed


def _are_models_ready() -> bool:
    try:
        status = check_models_status()
        return isinstance(status, dict) and bool(status.get("all_ready"))
    except Exception:
        return False


def _public_task_view(task: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in task.items() if not str(k).startswith("_")}


@asynccontextmanager
async def lifespan(app: FastAPI):
    print("[CGo Voice] 服务启动中...")
    await asyncio.to_thread(_prune_old_outputs)
    hw = detect_hardware()
    print(f"[CGo Voice] 算力拓扑: {hw['device_name']} | 加速特性: {hw['acceleration']}")
    stop_event = asyncio.Event()

    async def _ttl_sweeper():
        interval = max(1.0, TTL_SWEEP_INTERVAL_SECONDS)
        while not stop_event.is_set():
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=interval)
            except asyncio.TimeoutError:
                try:
                    cleanup_expired_tasks()
                except Exception:
                    pass

    sweeper_task = asyncio.create_task(_ttl_sweeper())
    try:
        yield
    finally:
        stop_event.set()
        sweeper_task.cancel()
        try:
            await sweeper_task
        except asyncio.CancelledError:
            pass

app = FastAPI(title="CGo Voice - CGo 播音工厂", lifespan=lifespan)

@app.middleware("http")
async def security_and_private_network_middleware(request: Request, call_next):
    rid = _extract_request_id(request)
    request.state.request_id = rid
    expected_token = (SERVER_RUNTIME.get("token") or "").strip()
    path = request.url.path
    is_protected_path = (
        (path.startswith("/api/") and path != "/api/status")
        or path.startswith("/voices/")
        or path.startswith("/outputs/")
        or path.startswith("/calibrations/")
    )
    if expected_token and request.method != "OPTIONS" and is_protected_path:
        auth_header = request.headers.get("authorization", "")
        bearer_token = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
        provided = (
            request.headers.get("x-cgo-token")
            or bearer_token
            or request.query_params.get("token")
            or ""
        ).strip()
        if not hmac.compare_digest(provided, expected_token):
            headers = {"X-Request-Id": rid}
            if request.headers.get("access-control-request-private-network", "").lower() == "true":
                headers["Access-Control-Allow-Private-Network"] = "true"
            return JSONResponse(
                status_code=401,
                content={"detail": "需要有效的访问口令"},
                headers=headers,
            )

    response = await call_next(request)
    if request.headers.get("access-control-request-private-network", "").lower() == "true":
        response.headers["Access-Control-Allow-Private-Network"] = "true"
    if "X-Request-Id" not in response.headers:
        response.headers["X-Request-Id"] = rid
    return response


# 允许同机或局域网前端设计工具（如 CGo TrainLCD）直连调用语音合成接口
# 注册在安全中间件之后，确保 401 等提前返回也能带上 CORS 头
_cors_env = os.environ.get("CGOVOICE_CORS_ORIGINS", "").strip()
_cors_origins = [o.strip() for o in _cors_env.split(",") if o.strip()] if _cors_env else ["*"]
_cors_kwargs: Dict[str, Any] = {
    "allow_origins": _cors_origins,
    "allow_credentials": False,
    "allow_methods": ["*"],
    "allow_headers": ["*"],
    "expose_headers": ["X-Infer-Ms", "X-Voice-Quality", "X-Request-Id", "X-Idempotency-Replay"],
}
if "allow_private_network" in inspect.signature(CORSMiddleware.__init__).parameters:
    _cors_kwargs["allow_private_network"] = True
app.add_middleware(CORSMiddleware, **_cors_kwargs)

# 挂载静态文件与 CGoUI 核心资源目录
app.mount("/cgoui", StaticFiles(directory=str(STATIC_DIR / "cgoui")), name="cgoui")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.mount("/outputs", StaticFiles(directory=str(OUTPUTS_DIR)), name="outputs")


@app.get("/voices/{filename}")
async def get_voice_audio(filename: str):
    """仅允许读取 voices/ 目录下的 .wav 音频文件，避免暴露 voices.json 等元数据"""
    if ".." in filename or not re.fullmatch(r"[A-Za-z0-9_.-]+\.wav", filename):
        raise HTTPException(status_code=404, detail="音频不存在")
    voices_root = VOICES_DIR.resolve()
    target = (VOICES_DIR / filename).resolve()
    if target.parent != voices_root or not target.is_file():
        raise HTTPException(status_code=404, detail="音频不存在")
    return FileResponse(target, media_type="audio/wav")


@app.get("/calibrations/{filename}")
async def get_calibration_audio(filename: str):
    """仅允许读取 calibrations/ 目录下的 .wav 音频文件，避免暴露 calibration_config.json 等元数据"""
    if ".." in filename or not re.fullmatch(r"[A-Za-z0-9_.-]+\.wav", filename):
        raise HTTPException(status_code=404, detail="音频不存在")
    cal_root = CALIBRATIONS_DIR.resolve()
    target = (CALIBRATIONS_DIR / filename).resolve()
    if target.parent != cal_root or not target.is_file():
        raise HTTPException(status_code=404, detail="音频不存在")
    return FileResponse(target, media_type="audio/wav")

_STATIC_ENTRY_ROUTES = [
    ("/", "index.html", None),
    ("/index.html", "index.html", None),
    ("/style.css", "style.css", "text/css"),
    ("/favicon.ico", "favicon.ico", "image/x-icon"),
    ("/app.js", "app.js", "application/javascript"),
    ("/graph.js", "graph.js", "application/javascript"),
    ("/template-builder.js", "template-builder.js", "application/javascript"),
    ("/mobile.js", "mobile.js", "application/javascript"),
    ("/vc.js", "vc.js", "application/javascript"),
    ("/cgovoice.png", "cgovoice.png", "image/png"),
    ("/cgovoice2.png", "cgovoice2.png", "image/png"),
    ("/readme.html", "readme.html", None),
    ("/privacy.html", "privacy.html", None),
]


def _make_static_entry_handler(filename: str, media_type: Optional[str]):
    async def _serve_static_entry():
        return FileResponse(STATIC_DIR / filename, media_type=media_type)
    return _serve_static_entry


for _route_path, _file_name, _mime in _STATIC_ENTRY_ROUTES:
    app.add_api_route(_route_path, _make_static_entry_handler(_file_name, _mime), methods=["GET"])


def _detect_lan_ipv4s() -> List[str]:
    """动态探测本机可用的局域网 IPv4 地址，无硬编码（带 30 秒 TTL 缓存）。"""
    now = time.time()
    if now - _LAN_IP_CACHE["ts"] < 30.0:
        return list(_LAN_IP_CACHE["ips"])
    candidates: List[str] = []
    for probe_ip in ("8.8.8.8", "192.0.2.1"):
        sock = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.connect((probe_ip, 80))
            ip = sock.getsockname()[0]
            if ip and not ip.startswith(("127.", "169.254.")) and ip != "0.0.0.0" and ip not in candidates:
                candidates.append(ip)
        except OSError:
            pass
        finally:
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith(("127.", "169.254.")) and ip != "0.0.0.0" and ip not in candidates:
                candidates.append(ip)
    except OSError:
        pass
    _LAN_IP_CACHE["ts"] = now
    _LAN_IP_CACHE["ips"] = candidates
    return list(candidates)


@app.get("/api/status")
async def get_status(request: Request):
    request_id = _extract_request_id(request)
    hw = detect_hardware()
    model_st, lan_ips = await asyncio.gather(
        asyncio.to_thread(check_models_status),
        asyncio.to_thread(_detect_lan_ipv4s),
    )
    bind_host = SERVER_RUNTIME.get("host", "127.0.0.1")
    bind_port = int(SERVER_RUNTIME.get("port", 7860))
    vc_cfg = get_vc_config()
    return {
        "device": hw["device"],
        "device_name": hw["device_name"],
        "short_name": hw["short_name"],
        "acceleration": hw["acceleration"],
        "precision": hw["precision"],
        "is_gpu": hw["is_gpu"],
        "engine": "F5-TTS 语音合成引擎",
        "realtime_api": True,
        "models_ready": model_st["all_ready"],
        "vc_ready": bool(model_st.get("vc_ready", False)),
        "calibration_enabled": bool(vc_cfg.get("global_enabled", False) and vc_cfg.get("global_audio_filename")),
        "model_details": model_st,
        "network": {
            "bind_host": bind_host,
            "bind_port": bind_port,
            "lan_accessible": bind_host in ("0.0.0.0", "::"),
            "lan_urls": [f"http://{ip}:{bind_port}" for ip in lan_ips],
            "auth_required": bool((SERVER_RUNTIME.get("token") or "").strip()),
        },
        "status_msg": "语音模型已就绪" if model_st["all_ready"] else "语音模型尚未下载完成",
        "requestId": request_id,
    }

@app.get("/api/models/status")
async def get_models_status():
    return check_models_status()

MODEL_DOWNLOAD_STATE = {"status": "idle", "message": "就绪", "progress": 0}

@app.post("/api/models/download")
async def start_models_download(background_tasks: BackgroundTasks, mirror: Optional[str] = Form("https://hf-mirror.com")):
    global MODEL_DOWNLOAD_STATE
    clean_mirror = (mirror or "").strip().rstrip("/")
    if clean_mirror not in ALLOWED_MODEL_MIRRORS:
        raise HTTPException(status_code=400, detail="不支持该下载地址")
    with model_download_lock:
        if MODEL_DOWNLOAD_STATE["status"] == "downloading":
            return {"status": "already_downloading", "message": "模型正在下载中，请稍候"}
        MODEL_DOWNLOAD_STATE = {"status": "downloading", "message": "正在连接下载源...", "progress": 5}

    def run_download():
        global MODEL_DOWNLOAD_STATE
        def progress_cb(msg, pct):
            with model_download_lock:
                MODEL_DOWNLOAD_STATE["message"] = msg
                if pct >= 0:
                    MODEL_DOWNLOAD_STATE["progress"] = pct

        try:
            ok = download_models(mirror=clean_mirror or None, progress_callback=progress_cb)
            with model_download_lock:
                if ok:
                    MODEL_DOWNLOAD_STATE["status"] = "success"
                    MODEL_DOWNLOAD_STATE["message"] = "所有模型已下载完成"
                    MODEL_DOWNLOAD_STATE["progress"] = 100
                else:
                    MODEL_DOWNLOAD_STATE["status"] = "failed"
                    MODEL_DOWNLOAD_STATE["message"] = "模型下载失败，请检查网络或切换线路后重试"
        except Exception as e:
            with model_download_lock:
                MODEL_DOWNLOAD_STATE["status"] = "failed"
                MODEL_DOWNLOAD_STATE["message"] = f"下载失败：{e}"

    background_tasks.add_task(run_download)
    return {"status": "started", "message": "已开始下载模型"}

@app.get("/api/models/progress")
async def get_download_progress():
    with model_download_lock:
        return dict(MODEL_DOWNLOAD_STATE)

@app.get("/api/voices")
async def list_voices(request: Request):
    request_id = _extract_request_id(request)
    voices = voice_mgr.get_all()
    if not _is_auth_active():
        return voices
    authorized, reason = check_voice_authorization(request, None, None)
    if not authorized:
        return _error_response(
            403,
            "VOICE_UNAUTHORIZED",
            reason or "音色访问未授权",
            request_id=request_id,
        )
    filtered = []
    for voice in voices:
        vid = voice.get("id") if isinstance(voice, dict) else None
        v_allowed, _ = check_voice_authorization(request, vid, voice)
        if v_allowed:
            filtered.append(voice)
    return filtered

asr_model_instance = None

def get_asr_model():
    global asr_model_instance
    if asr_model_instance is None:
        hw = detect_hardware()
        from funasr import AutoModel
        asr_dev = "cuda" if hw["device"] == "cuda" else "cpu"
        asr_model_instance = AutoModel(model='paraformer-zh', device=asr_dev, disable_update=True)
    return asr_model_instance

def _sanitize_audio_ext(filename: Optional[str], default: str = ".wav") -> str:
    if filename:
        raw_ext = Path(filename).suffix
        if re.fullmatch(r"\.[A-Za-z0-9]{1,8}", raw_ext):
            return raw_ext.lower()
    return default

async def _read_upload_limited(upload: UploadFile, max_bytes: Optional[int] = None) -> bytes:
    limit = MAX_AUDIO_UPLOAD_BYTES if max_bytes is None else max_bytes
    chunks = []
    total = 0
    while True:
        chunk = await upload.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise HTTPException(status_code=413, detail=f"音频文件不能超过 {limit // (1024 * 1024)}MB")
        chunks.append(chunk)
    return b"".join(chunks)


def _is_valid_wav_header(path: Path) -> bool:
    try:
        with path.open("rb") as f:
            hdr = f.read(12)
        return len(hdr) == 12 and hdr[:4] == b"RIFF" and hdr[8:12] == b"WAVE"
    except OSError:
        return False


def _transcribe_file_sync(audio_path: Path) -> str:
    with tts_engine_lock:
        model = get_asr_model()
        res = model.generate(input=str(audio_path))
    if res and len(res) > 0:
        return res[0].get("text", "").replace(" ", "")
    return ""

@app.post("/api/transcribe")
async def transcribe_audio(audio_file: UploadFile = File(...)):
    ext = _sanitize_audio_ext(audio_file.filename, ".wav")
    tmp_path = VOICES_DIR / f"asr_tmp_{uuid.uuid4().hex[:8]}{ext}"
    try:
        content = await _read_upload_limited(audio_file)
        if not content:
            return {"status": "error", "error": "上传音频为空", "text": ""}
        tmp_path.write_bytes(content)
        text = await asyncio.to_thread(_transcribe_file_sync, tmp_path)
        return {"status": "success", "text": text}
    except HTTPException:
        raise
    except Exception as e:
        return {"status": "error", "error": str(e), "text": ""}
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)

def _transcode_to_wav_sync(src_path: Path, dst_path: Path) -> None:
    cmd = [
        _get_ffmpeg_cmd(),
        "-y", "-i", str(src_path),
        "-ar", "48000", "-ac", "1",
        str(dst_path)
    ]
    try:
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if res.returncode == 0 and dst_path.exists() and dst_path.stat().st_size > 0:
            return
    except FileNotFoundError:
        pass
    if _is_valid_wav_header(src_path):
        shutil.copy2(src_path, dst_path)
        return
    dst_path.unlink(missing_ok=True)
    raise RuntimeError("无法解析该音频文件，请确认格式正确后重试")

def _sanitize_voice_upload_filename(raw_filename: Optional[str]) -> str:
    tail = re.split(r"[\\/]+", str(raw_filename or ""))[-1]
    base = Path(tail).name
    sanitized = re.sub(r"[^A-Za-z0-9._-]", "_", base)
    sanitized = re.sub(r"\.\.+", "_", sanitized).strip(".")
    return sanitized or "upload.wav"


@app.post("/api/voices")
async def create_voice(
    request: Request,
    name: str = Form(...),
    prompt_text: str = Form(...),
    audio_file: UploadFile = File(...)
):
    request_id = _extract_request_id(request)
    authorized, reason = check_voice_authorization(request, None, None)
    if not authorized:
        return _error_response(
            403,
            "VOICE_UNAUTHORIZED",
            reason or "音色访问未授权",
            request_id=request_id,
        )

    clean_name = name.strip()
    clean_prompt = prompt_text.strip()
    if not clean_name:
        return _error_response(400, "INVALID_REQUEST", "音色名称不能为空", request_id=request_id)
    if not clean_prompt:
        return _error_response(400, "INVALID_REQUEST", "参考音频台词不能为空", request_id=request_id)

    content = await _read_upload_limited(audio_file)
    if not content:
        return _error_response(400, "INVALID_REQUEST", "参考音频文件不能为空", request_id=request_id)

    ext = _sanitize_audio_ext(audio_file.filename, ".wav")
    voices_root = VOICES_DIR.resolve()
    tmp_path = (VOICES_DIR / f"temp_{uuid.uuid4().hex[:8]}{ext}").resolve()
    if tmp_path.parent != voices_root:
        return _error_response(400, "INVALID_REQUEST", "非法的文件路径", request_id=request_id)
    converted_wav = (VOICES_DIR / f"clean_{uuid.uuid4().hex[:8]}.wav").resolve()
    try:
        tmp_path.write_bytes(content)
        await asyncio.to_thread(_transcode_to_wav_sync, tmp_path, converted_wav)

        voice_meta = voice_mgr.add_custom_voice(
            name=clean_name,
            prompt_text=clean_prompt,
            audio_file_path=converted_wav
        )
        return voice_meta
    except HTTPException:
        raise
    except RuntimeError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        if converted_wav.exists():
            converted_wav.unlink(missing_ok=True)

@app.delete("/api/voices/{voice_id}")
async def delete_voice(voice_id: str, request: Request):
    request_id = _extract_request_id(request)
    target_voice = voice_mgr.get_by_id(voice_id)
    authorized, reason = check_voice_authorization(request, voice_id, target_voice)
    if not authorized:
        return _error_response(
            403,
            "VOICE_UNAUTHORIZED",
            reason or "音色访问未授权",
            request_id=request_id,
        )
    success = voice_mgr.delete_voice(voice_id)
    if not success:
        return _error_response(
            404,
            "VOICE_NOT_FOUND",
            "音色不存在或不可删除",
            request_id=request_id,
        )
    return {"status": "success"}

@app.post("/api/voices/clear")
async def clear_voices(request: Request):
    request_id = _extract_request_id(request)
    authorized, reason = check_voice_authorization(request, None, None)
    if not authorized:
        return _error_response(
            403,
            "VOICE_UNAUTHORIZED",
            reason or "音色访问未授权",
            request_id=request_id,
        )
    kept = voice_mgr.clear_custom_voices()
    return {"status": "success", "voices": kept}

@app.post("/api/voices/reset")
async def reset_voices(request: Request):
    request_id = _extract_request_id(request)
    authorized, reason = check_voice_authorization(request, None, None)
    if not authorized:
        return _error_response(
            403,
            "VOICE_UNAUTHORIZED",
            reason or "音色访问未授权",
            request_id=request_id,
        )
    defaults = voice_mgr.reset_default_voices()
    return {"status": "success", "voices": defaults}

class SynthesizeRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="allow")

    text: str
    voice_id: str
    speed: float = 1.0
    temperature: float = 1.0  # 兼容旧客户端请求字段，当前 F5-TTS 推理不使用
    split_method: str = "cut5"  # 兼容旧客户端请求字段，当前 F5-TTS 推理不使用
    idempotency_key: Optional[str] = Field(None, alias="idempotencyKey")
    route_pattern_revision: Optional[str] = Field(None, alias="routePatternRevision")
    script_hash: Optional[str] = Field(None, alias="scriptHash")
    ttl_seconds: Optional[float] = Field(None, alias="ttlSeconds")
    use_calibration: Optional[bool] = None

def split_text_to_sentences(text: str) -> List[str]:
    # 按照中文常见断句标点切分
    sentences = re.split(r'([。！？；\n!?;]+)', text)
    result = []
    current = ""
    for piece in sentences:
        if not piece:
            continue
        if re.match(r'^[。！？；\n!?;]+$', piece):
            current += piece
            if current.strip():
                result.append(current.strip())
            current = ""
        else:
            if current:
                result.append(current.strip())
            current = piece
    if current.strip():
        result.append(current.strip())
    return [s for s in result if len(s.strip()) > 0]

def preprocess_chinese_text_for_tts(text: str) -> str:
    """
    针对中文 TTS 推理进行标点、数字与语境规范化：
    1. 去除包裹词语的引号（如 "大兴机场线"），避免大模型在专有名词两端产生生硬断句和多余停顿
    2. 展开阿拉伯数字（如 10号线 -> 十号线），避免 F5-TTS 对未展开数字产生乱码
    3. 全角冒号/分号/括号/波浪号规范化为词表等价符号
    4. 去除车站名叠加模板引起的「XXXX站站」重复「站」字（保留「本站站台」「站站停」等合法词组）
    """
    t = preprocess_text_for_tts(text)
    if t:
        t = re.sub(r'([\u4e00-\u9fff0-9A-Za-z])站{2,}(?![台厅口点停名牌长内外间务])', r'\1站', t)
    return t

def _load_wav_segment(path: Path) -> AudioSegment:
    with open(path, "rb") as f:
        return AudioSegment.from_file(f, format="wav")


def _export_wav_segment(audio: AudioSegment, path: Path) -> None:
    with open(path, "wb") as f:
        audio.export(f, format="wav")


def optimize_phrase_segment_audio(
    audio_path: Path,
    text: str,
    trim_internal_pauses: bool = True,
) -> Optional[AudioSegment]:
    """
    短语卡片音频边缘剪裁与标点停顿重构：
    1. 彻底修剪开头无效死寂空白 (leading silence -> 0ms，保留 5ms ramp 消除爆音)
    2. 彻底修剪结尾多余死寂空白 (trailing silence -> 0ms)
    3. 针对音频内部可能过长的停顿 (如逗号停顿超过 240ms) 紧凑化压缩至自然的 180~200ms
       （若为节点级人工实录矫正音频，trim_internal_pauses=False，保留用户实录的精确停顿节奏）
    4. 严格按照卡片结尾标点定制结尾物理停顿：
       - 句号 / 问号 / 感叹号 ('。', '！', '？', '.', '!', '?') -> 留存标准句末呼吸停顿 360ms
       - 逗号 / 顿号 ('，', '、', ',') -> 留存短语分句微顿 190ms
       - 冒号 ('：', ':') -> 留存报站提示快停顿 140ms
       - 无标点结尾 (如 '去往', '下车', '下一站') -> 完全保持 0ms，两张卡片直接贴合无缝连接！
    """
    try:
        audio = _load_wav_segment(audio_path)
        
        # 1. 彻底修剪开头静音
        lead = silence.detect_leading_silence(audio, silence_threshold=-40)
        lead_trim = max(0, lead - 5)
        audio = audio[lead_trim:]
        
        # 2. 彻底修剪结尾静音
        trail = silence.detect_leading_silence(audio.reverse(), silence_threshold=-40)
        trail_trim = max(0, trail - 5)
        if trail_trim > 0:
            audio = audio[:len(audio) - trail_trim]
            
        # 3. 针对卡片内部可能过长的逗号/冒号停顿 (如超过 240ms) 紧凑化压缩至约 190ms
        if trim_internal_pauses:
            chunks = silence.detect_silence(audio, min_silence_len=240, silence_thresh=-38)
            if chunks:
                for start, end in reversed(chunks):
                    dur = end - start
                    if dur > 240:
                        target_dur = 190
                        audio = audio[:start + target_dur] + audio[end:]
                    
        # 4. 根据卡片结尾标点定制结尾物理停顿
        clean_text = text.strip()
        if clean_text.endswith(("。", "！", "？", ".", "!", "?")):
            audio = audio + AudioSegment.silent(duration=360)
        elif clean_text.endswith(("，", "、", ",")):
            audio = audio + AudioSegment.silent(duration=190)
        elif clean_text.endswith(("：", ":")):
            audio = audio + AudioSegment.silent(duration=140)
        else:
            # 无标点：完全不留停顿 (0ms)，两张卡片直接无缝贴合连接
            pass
            
        _export_wav_segment(audio, audio_path)
        return audio
    except Exception as e:
        print(f"[optimize_phrase_segment_audio 异常] {e}")
        return None

def _build_atempo_filter(speed: float) -> str:
    """将任意合法语速 (0.3~2.5) 拆分为 ffmpeg atempo 支持的 [0.5, 2.0] 链式滤镜。"""
    s = max(0.3, min(2.5, float(speed)))
    factors: List[str] = []
    while s > 2.0:
        factors.append("atempo=2.0")
        s /= 2.0
    while s < 0.5:
        factors.append("atempo=0.5")
        s /= 0.5
    factors.append(f"atempo={s:.3f}".rstrip("0").rstrip("."))
    return ",".join(factors)


_PINYIN_TOKEN_RE = re.compile(r"^[a-z]{1,6}[1-5]?$")
_CJK_PHRASE_RE = re.compile(r"^[\u3400-\u9fff]+$")


class PronunciationOverride(BaseModel):
    phrase: str
    pinyins: List[str]


def _sanitize_pronunciation_overrides(raw: Optional[List[Any]]) -> List[Dict[str, Any]]:
    """清洗请求级多音字覆写列表（纯汉字 phrase + 合法 tone3/无调 pinyin，上限 32 条）。"""
    if not raw:
        return []
    cleaned: List[Dict[str, Any]] = []
    seen = set()
    for item in raw:
        if len(cleaned) >= 32:
            break
        if isinstance(item, PronunciationOverride):
            phrase = item.phrase
            pinyins = item.pinyins
        elif isinstance(item, dict):
            phrase = item.get("phrase")
            pinyins = item.get("pinyins")
        else:
            continue
        if not isinstance(phrase, str) or not isinstance(pinyins, list):
            continue
        ph = phrase.strip()
        if not ph or not _CJK_PHRASE_RE.match(ph) or ph in seen:
            continue
        if len(pinyins) != len(ph):
            continue
        norm_pys: List[str] = []
        valid = True
        for py in pinyins:
            if not isinstance(py, str):
                valid = False
                break
            p = py.strip().lower().replace("ü", "v")
            if not _PINYIN_TOKEN_RE.match(p):
                valid = False
                break
            norm_pys.append(p)
        if not valid:
            continue
        seen.add(ph)
        cleaned.append({"phrase": ph, "pinyins": norm_pys})
    cleaned.sort(key=lambda x: len(x["phrase"]), reverse=True)
    return cleaned


def _apply_pronunciation_overrides_to_pinyin_list(
    text_list: List[str],
    overrides: List[Dict[str, Any]],
    base_fn,
    polyphone: bool = True,
) -> List[List[str]]:
    """按最长词优先的无重叠切分覆写指定汉字词组拼音，抗 rjieba 断词与 pypinyin 误读。"""
    if not overrides:
        return base_fn(text_list, polyphone=polyphone)
    phrase_map = {ov["phrase"]: ov["pinyins"] for ov in overrides}
    pattern = re.compile("|".join(re.escape(ov["phrase"]) for ov in overrides))

    out_lists: List[List[str]] = []
    for text in text_list:
        if not text or not pattern.search(text):
            out_lists.extend(base_fn([text], polyphone=polyphone))
            continue
        char_list: List[str] = []
        pos = 0
        for m in pattern.finditer(text):
            start, end = m.span()
            if start > pos:
                seg = text[pos:start]
                seg_chars = base_fn([seg], polyphone=polyphone)[0]
                char_list.extend(seg_chars)
            pys = phrase_map[m.group(0)]
            for py in pys:
                char_list.append(" ")
                char_list.append(py)
            if end < len(text) and text[end].isascii() and text[end].isalnum():
                char_list.append(" ")
            pos = end
        if pos < len(text):
            tail = text[pos:]
            tail_chars = base_fn([tail], polyphone=polyphone)[0]
            char_list.extend(tail_chars)
        out_lists.append(char_list)
    return out_lists


@contextmanager
def _scoped_pronunciation_overrides(overrides: Optional[List[Any]]):
    """在 tts_engine_lock 持有期间临时包装 F5-TTS 的 convert_char_to_pinyin，退出必还原。"""
    clean_ov = _sanitize_pronunciation_overrides(overrides)
    if not clean_ov:
        yield
        return
    try:
        from f5_tts.infer import utils_infer
    except Exception:
        yield
        return
    orig_fn = getattr(utils_infer, "convert_char_to_pinyin", None)
    if not callable(orig_fn):
        yield
        return

    def _wrapped(text_list, polyphone=True):
        return _apply_pronunciation_overrides_to_pinyin_list(
            text_list, clean_ov, orig_fn, polyphone=polyphone
        )

    utils_infer.convert_char_to_pinyin = _wrapped
    try:
        yield
    finally:
        utils_infer.convert_char_to_pinyin = orig_fn


def synthesize_sentence_f5(
    ref_audio: Path,
    prompt_text: str,
    text: str,
    output_path: Path,
    speed: float = 1.0,
    pronunciation_overrides: Optional[List[Any]] = None,
) -> bool:
    """
    使用 F5-TTS (Flow Matching 连续流匹配扩散大模型) 执行广播级零样本声音克隆推理
    自适应硬件算力：GPU/MPS 采用 32 步广播级采样，纯 CPU 模式自适应切换 16 步高效推理
    """
    if not ref_audio.exists():
        print(f"[F5-TTS 推理异常] 参考音频不存在: {ref_audio}")
        return False

    clean_text = preprocess_chinese_text_for_tts(text)
    if not clean_text or not clean_text.strip():
        print("[F5-TTS 推理异常] 规范化后的待合成文本为空")
        return False

    clean_prompt = preprocess_chinese_text_for_tts(prompt_text) if prompt_text and prompt_text.strip() else " "
    if not clean_prompt.strip():
        clean_prompt = " "
    hw = detect_hardware()
    # 算力自适应：纯 CPU 推理耗时较高，智能调节采样步数至 16 步，提速 50%
    nfe_step = 16 if hw["device"] == "cpu" else 32

    try:
        with tts_engine_lock:
            f5 = get_f5_model()
            with _scoped_pronunciation_overrides(pronunciation_overrides):
                f5.infer(
                    ref_file=str(ref_audio.resolve()),
                    ref_text=clean_prompt,
                    gen_text=clean_text,
                    speed=speed,
                    seed=1234,
                    nfe_step=nfe_step,
                    file_wave=str(output_path.resolve()),
                    remove_silence=False  # 由 optimize_phrase_segment_audio 精细控制边缘静音与标点停顿
                )
        if output_path.exists() and output_path.stat().st_size > 1024:
            return True
    except Exception as e:
        print(f"[F5-TTS 推理异常] {e}")

    # 跨平台备用声学降级：仅在 macOS 环境且存在 say 命令行时作为最后防御
    if sys.platform == "darwin" and shutil.which("say"):
        try:
            temp_aiff = output_path.with_suffix(".aiff")
            voice_name = "Tingting" if "女" in prompt_text or "若澜" in prompt_text else "Eddy"
            cmd_say = ["say", "-v", voice_name, clean_text, "-o", str(temp_aiff)]
            subprocess.run(cmd_say, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            cmd_conv = [
                _get_ffmpeg_cmd(),
                "-y", "-i", str(temp_aiff),
                "-filter:a", _build_atempo_filter(speed),
                "-ar", "24000", "-ac", "1",
                str(output_path)
            ]
            subprocess.run(cmd_conv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if temp_aiff.exists():
                temp_aiff.unlink()
            if output_path.exists() and output_path.stat().st_size > 1024:
                return True
        except Exception as fallback_err:
            print(f"[本地回退异常] {fallback_err}")

    return False

def _concat_wav_files_sync(seg_paths: List[Path], out_path: Path) -> None:
    combined = AudioSegment.empty()
    for p in seg_paths:
        combined += AudioSegment.from_file(str(p))
    combined.export(str(out_path), format="wav")


def _get_audio_duration_sec(wav_path: Path) -> float:
    try:
        with wave.open(str(wav_path), "rb") as wf:
            sr = wf.getframerate()
            return round(wf.getnframes() / float(sr), 2) if sr else 0.0
    except Exception:
        try:
            audio = AudioSegment.from_file(str(wav_path))
            return round(len(audio) / 1000.0, 2)
        except Exception:
            return 0.0


async def _save_upload_streamed(
    upload: UploadFile,
    dst_path: Path,
    max_bytes: int = MAX_VC_AUDIO_UPLOAD_BYTES,
) -> int:
    """分块流式写入上传文件（支持任意长度音频，避免爆内存）。"""
    total = 0
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with dst_path.open("wb") as f:
            while True:
                chunk = await upload.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail=f"上传音频文件过大（最大支持 {max_bytes // (1024 * 1024)}MB）",
                    )
                f.write(chunk)
    except HTTPException:
        dst_path.unlink(missing_ok=True)
        raise
    except Exception:
        dst_path.unlink(missing_ok=True)
        raise
    return total


def _find_mobile_draft_wav(draft_id: str) -> Optional[Path]:
    if not draft_id or not re.fullmatch(r"draft_[A-Za-z0-9]+", draft_id.strip()):
        return None
    target_id = draft_id.strip()
    for d in _load_mobile_drafts():
        if d.get("id") == target_id and d.get("type") == "take":
            fn = d.get("audio_filename")
            if isinstance(fn, str) and re.fullmatch(r"take_draft_[A-Za-z0-9]+\.wav", fn):
                outputs_root = OUTPUTS_DIR.resolve()
                p = (OUTPUTS_DIR / fn).resolve()
                if p.parent == outputs_root and p.is_file():
                    return p
    return None


def _run_vc_locked(
    source_wav: Path,
    target_wav: Path,
    output_wav: Path,
    engine: Optional[str] = None,
    config_override: Optional[Dict[str, Any]] = None,
    progress_cb=None,
) -> Dict[str, Any]:
    cfg = get_vc_config()
    if config_override:
        cfg = {**cfg, **config_override}
    chosen_engine = (engine or cfg.get("vc_engine") or "chatterbox").strip().lower()
    hw = detect_hardware()
    ffmpeg_dir = str(VENV_BIN) if ffmpeg_bin.exists() else None
    with tts_engine_lock:
        return convert_voice_audio(
            source_wav=source_wav,
            target_wav=target_wav,
            output_wav=output_wav,
            engine=chosen_engine,
            config=cfg,
            hw=hw,
            ffmpeg_dir=ffmpeg_dir,
            progress_cb=progress_cb,
        )


def synthesize_sentence_with_calibration(
    ref_audio: Path,
    prompt_text: str,
    text: str,
    output_path: Path,
    speed: float = 1.0,
    calibration_audio_id: Optional[str] = None,
    use_global_calibration: Optional[bool] = None,
    vc_engine_override: Optional[str] = None,
    prosody_guide_id: Optional[str] = None,
    prosody_guide_text: Optional[str] = None,
    pronunciation_overrides: Optional[List[Any]] = None,
) -> tuple:
    """
    双级语气与停顿矫正统一合成入口。
    返回 (ok: bool, mode_used: str, error_msg: str)，mode_used ∈ {"node_cal", "slot_guide_cal", "global_cal", "standard"}。
    - node_cal:       节点/样板站级 1v1 实录精确矫正（跳过 F5-TTS，直接 VC 换声；失败不静默退回 standard）
    - slot_guide_cal: 按格位样板学习（Stage 1: F5-TTS 按同格位样板生成韵律 -> Stage 2: VC 换声；失败不静默退回 standard）
    - global_cal:     全局范本矫正（Stage 1: F5-TTS 按示范音频生成韵律 -> Stage 2: VC 换声；失败不静默退回 standard）
    - standard:       常规 F5-TTS 合成
    """
    # 分支 1: 节点级实录精确矫正（绝不静默退回 standard）
    if calibration_audio_id:
        node_wav = resolve_calibration_wav(calibration_audio_id)
        if node_wav is None or not node_wav.is_file():
            return False, "node_cal", "GUIDE_NOT_FOUND: 找不到该短语的矫正录音，请重新录制或取消矫正"
        try:
            _run_vc_locked(
                source_wav=node_wav,
                target_wav=ref_audio,
                output_wav=output_path,
                engine=vc_engine_override,
            )
            if output_path.exists() and output_path.stat().st_size > 1024:
                return True, "node_cal", ""
            return False, "node_cal", "短语录音矫正未生成有效音频，请检查换声模型是否已就绪"
        except Exception as e:
            print(f"[CGo Voice · 节点级实录矫正失败] {e}")
            return False, "node_cal", f"短语录音矫正失败：{e}"

    # 分支 1.5: 按格位样板学习矫正（绝不静默退回 standard）
    if prosody_guide_id:
        slot_guide_wav = resolve_calibration_wav(prosody_guide_id)
        if slot_guide_wav is None or not slot_guide_wav.is_file():
            return False, "slot_guide_cal", "GUIDE_NOT_FOUND: 找不到对应的参考样板音频"
        guide_prompt = (prosody_guide_text or "").strip() or " "
        tmp_stage1 = OUTPUTS_DIR / f".cal_slot_s1_{uuid.uuid4().hex[:8]}.wav"
        try:
            f5_kwargs = {"pronunciation_overrides": pronunciation_overrides} if pronunciation_overrides else {}
            ok_s1 = synthesize_sentence_f5(
                ref_audio=slot_guide_wav,
                prompt_text=guide_prompt,
                text=text,
                output_path=tmp_stage1,
                speed=speed,
                **f5_kwargs,
            )
            if not ok_s1 or not tmp_stage1.exists():
                return False, "slot_guide_cal", "参考样板语气生成失败，请重试"
            _run_vc_locked(
                source_wav=tmp_stage1,
                target_wav=ref_audio,
                output_wav=output_path,
                engine=vc_engine_override,
            )
            if output_path.exists() and output_path.stat().st_size > 1024:
                return True, "slot_guide_cal", ""
            return False, "slot_guide_cal", "参考样板换声未生成有效音频，请检查换声模型是否已就绪"
        except Exception as e:
            print(f"[CGo Voice · 格位样板学习二阶段失败] {e}")
            return False, "slot_guide_cal", f"参考样板学习失败：{e}"
        finally:
            tmp_stage1.unlink(missing_ok=True)

    # 分支 2: 全局语气停顿范本矫正（绝不静默退回 standard）
    cfg = get_vc_config()
    should_global = (
        bool(cfg.get("global_enabled", False))
        if use_global_calibration is None
        else bool(use_global_calibration)
    )
    guide_wav = resolve_calibration_wav(GLOBAL_GUIDE_ID) if should_global else None
    if should_global and guide_wav is not None and guide_wav.is_file():
        guide_prompt = cfg.get("global_prompt_text") or " "
        tmp_stage1 = OUTPUTS_DIR / f".cal_s1_{uuid.uuid4().hex[:8]}.wav"
        try:
            f5_kwargs = {"pronunciation_overrides": pronunciation_overrides} if pronunciation_overrides else {}
            ok_s1 = synthesize_sentence_f5(
                ref_audio=guide_wav,
                prompt_text=guide_prompt,
                text=text,
                output_path=tmp_stage1,
                speed=speed,
                **f5_kwargs,
            )
            if not ok_s1 or not tmp_stage1.exists():
                return False, "global_cal", "全局语气矫正生成失败，请重试"
            _run_vc_locked(
                source_wav=tmp_stage1,
                target_wav=ref_audio,
                output_wav=output_path,
                engine=vc_engine_override,
            )
            if output_path.exists() and output_path.stat().st_size > 1024:
                return True, "global_cal", ""
            return False, "global_cal", "全局语气矫正换声未生成有效音频，请检查换声模型是否已就绪"
        except Exception as e:
            print(f"[CGo Voice · 全局语气矫正二阶段失败] {e}")
            return False, "global_cal", f"全局语气矫正失败：{e}"
        finally:
            tmp_stage1.unlink(missing_ok=True)

    # 分支 3: 标准 F5-TTS
    f5_kwargs = {"pronunciation_overrides": pronunciation_overrides} if pronunciation_overrides else {}
    ok = synthesize_sentence_f5(
        ref_audio=ref_audio,
        prompt_text=prompt_text,
        text=text,
        output_path=output_path,
        speed=speed,
        **f5_kwargs,
    )
    return ok, "standard", ("" if ok else "语音合成失败")

@app.post("/api/synthesize")
async def synthesize_text(req: SynthesizeRequest, request: Request, background_tasks: BackgroundTasks):
    request_id = _extract_request_id(request)
    cleanup_expired_tasks()

    if not req.text or not req.text.strip():
        return _error_response(400, "INVALID_REQUEST", "待朗读文本不能为空", request_id=request_id)

    # 1. 503 MODEL_NOT_READY
    model_err = _ensure_models_ready(request_id)
    if model_err is not None:
        return model_err

    # 2. 403 VOICE_UNAUTHORIZED (check before 404 to prevent voice enumeration)
    req_voice_id = str(req.voice_id).strip() if req.voice_id is not None else ""
    candidate_voice = voice_mgr.get_by_id(req_voice_id) if req_voice_id else None
    allowed, reason = check_voice_authorization(request, req_voice_id, candidate_voice)
    if not allowed:
        return _error_response(403, "VOICE_UNAUTHORIZED", reason, request_id=request_id)

    # 3. 404 VOICE_NOT_FOUND (no silent fallback)
    voice, voice_err = _resolve_voice(req.voice_id, allow_default=False, request_id=request_id)
    if voice_err is not None:
        return voice_err

    # 4. 400 INVALID_REQUEST
    idem_key, idem_err = _resolve_idempotency_key(request, req.idempotency_key, request_id)
    if idem_err is not None:
        return idem_err
    ttl_sec, ttl_err = _validate_ttl_seconds(req.ttl_seconds, request_id)
    if ttl_err is not None:
        return ttl_err
    speed_val, speed_err = _validate_speed(req.speed, request_id)
    if speed_err is not None:
        return speed_err

    script_hash = _compute_script_hash(req.script_hash, req.text)
    fingerprint = _compute_payload_fingerprint(
        "/api/synthesize",
        {
            "text": req.text,
            "voice_id": voice["id"],
            "speed": speed_val,
            "temperature": req.temperature,
            "split_method": req.split_method,
            "use_calibration": req.use_calibration,
            "route_pattern_revision": req.route_pattern_revision,
            "script_hash": script_hash,
        },
    )

    sentences = split_text_to_sentences(req.text)
    if not sentences:
        sentences = [req.text.strip()]

    with tasks_lock:
        cleanup_expired_tasks()
        if idem_key and idem_key in IDEMPOTENCY_DB:
            entry = IDEMPOTENCY_DB[idem_key]
            if entry.get("fingerprint") != fingerprint:
                return _error_response(
                    409,
                    "IDEMPOTENCY_CONFLICT",
                    "幂等键冲突：请求参数与已有任务不一致",
                    request_id=request_id,
                )
            existing_task = TASKS_DB.get(entry.get("task_id", ""))
            if existing_task and not existing_task.get("cancelled"):
                return {
                    "task_id": existing_task["task_id"],
                    "segments": copy.deepcopy(existing_task["segments"]),
                    "idempotencyKey": existing_task.get("idempotencyKey"),
                    "routePatternRevision": existing_task.get("routePatternRevision"),
                    "scriptHash": existing_task.get("scriptHash"),
                    "expiresAt": existing_task.get("expiresAt"),
                    "requestId": request_id,
                    "deduplicated": True,
                }

        _prune_tasks_db()
        task_id = f"task_{uuid.uuid4().hex[:8]}"
        segment_items = [
            {
                "id": idx,
                "text": s,
                "status": "pending",
                "audio_url": None,
            }
            for idx, s in enumerate(sentences)
        ]

        now_ts = time.time()
        expires_at_ts = now_ts + ttl_sec
        expires_at_iso = _iso_utc_from_ts(expires_at_ts)
        timeout_sec = _get_task_timeout_seconds()

        TASKS_DB[task_id] = {
            "task_id": task_id,
            "type": "classic",
            "voice_id": voice["id"],
            "voice_name": voice["name"],
            "status": "processing",
            "progress": 0.0,
            "segments": segment_items,
            "audio_url": None,
            "elapsed": 0.0,
            "start_time": now_ts,
            "routePatternRevision": req.route_pattern_revision,
            "scriptHash": script_hash,
            "expiresAt": expires_at_iso,
            "idempotencyKey": idem_key,
            "cancelled": False,
            "requestId": request_id,
            "error_code": None,
            "_expires_at_ts": expires_at_ts,
            "_timeout_seconds": timeout_sec,
        }

        if idem_key:
            IDEMPOTENCY_DB[idem_key] = {
                "fingerprint": fingerprint,
                "endpoint": "/api/synthesize",
                "task_id": task_id,
                "expires_at_ts": expires_at_ts,
                "expiresAt": expires_at_iso,
            }

    background_tasks.add_task(_maybe_prune_old_outputs)
    background_tasks.add_task(
        process_task_background,
        task_id=task_id,
        voice=voice,
        sentences=sentences,
        speed=speed_val,
        use_calibration=req.use_calibration,
    )

    return {
        "task_id": task_id,
        "segments": segment_items,
        "idempotencyKey": idem_key,
        "routePatternRevision": req.route_pattern_revision,
        "scriptHash": script_hash,
        "expiresAt": expires_at_iso,
        "requestId": request_id,
    }

def _is_task_cancelled(task_id: str, task: Optional[Dict[str, Any]] = None) -> bool:
    with tasks_lock:
        current = TASKS_DB.get(task_id)
        if current is None:
            return True
        if current.get("cancelled") or current.get("status") == "cancelled":
            return True
        if task is not None and task is not current and task.get("cancelled"):
            return True
    return False


async def process_task_background(
    task_id: str,
    voice: dict,
    sentences: List[str],
    speed: float,
    use_calibration: Optional[bool] = None,
):
    with tasks_lock:
        task = TASKS_DB.get(task_id)
        if task is None or task.get("cancelled") or task.get("status") == "cancelled":
            _cleanup_task_artifacts(task_id, task)
            return
        timeout_sec = float(task.get("_timeout_seconds") or _get_task_timeout_seconds())
        segments = task["segments"]
        start_time = float(task.get("start_time") or time.time())

    deadline = time.monotonic() + timeout_sec
    try:
        ref_audio = VOICES_DIR / voice["audio_filename"]
        prompt_text = voice["prompt_text"]

        seg_audio_files = []

        for idx, seg in enumerate(segments):
            if _is_task_cancelled(task_id, task):
                _cleanup_task_artifacts(task_id, task)
                return

            with tasks_lock:
                seg["status"] = "processing"
            out_filename = f"{task_id}_seg_{idx}.wav"
            seg_out_path = OUTPUTS_DIR / out_filename
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("语音合成任务超时")

            ok, mode_used, err_msg = await asyncio.wait_for(
                asyncio.to_thread(
                    synthesize_sentence_with_calibration,
                    ref_audio=ref_audio,
                    prompt_text=prompt_text,
                    text=seg["text"],
                    output_path=seg_out_path,
                    speed=speed,
                    use_global_calibration=use_calibration,
                ),
                timeout=remaining,
            )
            if _is_task_cancelled(task_id, task):
                _cleanup_task_artifacts(task_id, task)
                return

            if not ok or not seg_out_path.exists():
                with tasks_lock:
                    seg["status"] = "error"
                raise RuntimeError(err_msg or f"第 {idx + 1} 句语音合成失败")

            if mode_used == "standard":
                await asyncio.to_thread(optimize_phrase_segment_audio, seg_out_path, seg["text"])
            else:
                await asyncio.to_thread(optimize_phrase_segment_audio, seg_out_path, seg["text"], False)

            if _is_task_cancelled(task_id, task):
                _cleanup_task_artifacts(task_id, task)
                return

            with tasks_lock:
                seg["status"] = "done"
                seg["mode"] = mode_used
                seg["audio_url"] = f"/outputs/{out_filename}"
                seg_audio_files.append(seg_out_path)
                task["progress"] = (idx + 1) / max(1, len(sentences))
            await asyncio.sleep(0.05)

        if _is_task_cancelled(task_id, task):
            _cleanup_task_artifacts(task_id, task)
            return

        # 合并为完整音频 (无缝高质量拼接)
        master_filename = f"{task_id}_full.wav"
        master_path = OUTPUTS_DIR / master_filename

        await asyncio.to_thread(_concat_wav_files_sync, seg_audio_files, master_path)

        with tasks_lock:
            if task.get("cancelled") or task.get("status") == "cancelled" or task_id not in TASKS_DB:
                _cleanup_task_artifacts(task_id, task)
                return
            task["status"] = "completed"
            task["audio_url"] = f"/outputs/{master_filename}"
            task["elapsed"] = f"{time.time() - start_time:.2f}"
    except (TimeoutError, asyncio.TimeoutError):
        with tasks_lock:
            if not task.get("cancelled") and task.get("status") != "cancelled":
                task["status"] = "timeout"
                task["error_code"] = "TASK_TIMEOUT"
                task["code"] = "TASK_TIMEOUT"
                task["error"] = "语音合成任务超时"
                task["elapsed"] = f"{time.time() - start_time:.2f}"
        _cleanup_task_artifacts(task_id, task)
    except Exception as e:
        import traceback
        traceback.print_exc()
        with tasks_lock:
            if not task.get("cancelled") and task.get("status") != "cancelled":
                task["status"] = "error"
                task["error_code"] = "SYNTHESIS_FAILED"
                task["error"] = str(e)
                task["elapsed"] = f"{time.time() - start_time:.2f}"
        _cleanup_task_artifacts(task_id, task)


def _check_task_voice_authorization(request: Request, task: Optional[Dict[str, Any]], request_id: str) -> Optional[JSONResponse]:
    allowed, reason = check_voice_authorization(request, None, None)
    if not allowed:
        return _error_response(403, "VOICE_UNAUTHORIZED", reason or "音色访问未授权", request_id=request_id)
    if not task:
        return None
    candidate_vids = []
    if task.get("voice_id"):
        candidate_vids.append(str(task.get("voice_id")))
    for v in task.get("voice_ids") or []:
        if v and str(v) not in candidate_vids:
            candidate_vids.append(str(v))
    for vid in candidate_vids:
        v_meta = voice_mgr.get_by_id(vid)
        v_allowed, v_reason = check_voice_authorization(request, vid, v_meta)
        if not v_allowed:
            return _error_response(403, "VOICE_UNAUTHORIZED", v_reason or "音色访问未授权", request_id=request_id)
    return None


@app.get("/api/tasks/{task_id}")
async def get_task_status(task_id: str, request: Request):
    request_id = _extract_request_id(request)
    auth_err = _check_task_voice_authorization(request, None, request_id)
    if auth_err is not None:
        return auth_err
    cleanup_expired_tasks()
    with tasks_lock:
        task = TASKS_DB.get(task_id)
        if not task:
            return _error_response(404, "TASK_NOT_FOUND", "任务不存在或已过期", request_id=request_id)
        task_snapshot = copy.deepcopy(task)
    auth_err = _check_task_voice_authorization(request, task_snapshot, request_id)
    if auth_err is not None:
        return auth_err
    return _public_task_view(task_snapshot)


@app.delete("/api/tasks/{task_id}")
async def cancel_task(task_id: str, request: Request):
    request_id = _extract_request_id(request)
    auth_err = _check_task_voice_authorization(request, None, request_id)
    if auth_err is not None:
        return auth_err
    cleanup_expired_tasks()
    with tasks_lock:
        task = TASKS_DB.get(task_id)
        if not task or task.get("cancelled") or task.get("status") == "cancelled":
            return _error_response(404, "TASK_NOT_FOUND", "任务不存在或已取消", request_id=request_id)
        task_snapshot = {"voice_id": task.get("voice_id"), "voice_ids": copy.deepcopy(task.get("voice_ids"))}
    auth_err = _check_task_voice_authorization(request, task_snapshot, request_id)
    if auth_err is not None:
        return auth_err
    with tasks_lock:
        task = TASKS_DB.get(task_id)
        if not task or task.get("cancelled") or task.get("status") == "cancelled":
            return _error_response(404, "TASK_NOT_FOUND", "任务不存在或已取消", request_id=request_id)
        task["cancelled"] = True
        task["status"] = "cancelled"
        task["cancelledAt"] = _iso_utc_now()
        task["step_desc"] = "任务已取消"
        start_ts = task.get("start_time")
        if start_ts is not None:
            task["elapsed"] = f"{time.time() - float(start_ts):.2f}"
        idem_key = task.get("idempotencyKey")
        if idem_key and idem_key in IDEMPOTENCY_DB:
            entry = IDEMPOTENCY_DB.get(idem_key)
            if entry and entry.get("task_id") == task_id:
                IDEMPOTENCY_DB.pop(idem_key, None)
        _cleanup_task_artifacts(task_id, task)
    return JSONResponse(
        status_code=200,
        content={
            "status": "cancelled",
            "task_id": task_id,
            "cancelled": True,
            "requestId": request_id,
        },
        headers={"X-Request-Id": request_id},
    )

def _resolve_realtime_params(quality: str, hw: Dict[str, Any]) -> tuple:
    q = (quality or "fast").strip().lower()
    if q == "ultra":
        return ("ultra", 8, 0.0)
    if q == "standard":
        return ("standard", 24 if hw.get("is_gpu") else 16, 2.0)
    return ("fast", 10, 2.0)


def synthesize_realtime_wav_bytes(
    ref_audio: Path,
    prompt_text: str,
    text: str,
    speed: float = 1.0,
    quality: str = "fast",
    pronunciation_overrides: Optional[List[Any]] = None,
) -> tuple:
    """
    低延迟实时语音合成：FP16 + 缓存参考音频张量 + 自适应采样步数 + 内存 WAV 编码（零落盘）
    """
    hw = detect_hardware()
    safe_quality, nfe_step, cfg_strength = _resolve_realtime_params(quality, hw)
    clean_text = (preprocess_chinese_text_for_tts(text) or "").strip()
    if not clean_text or not re.search(r"[^\W_]", clean_text):
        return (_encode_wav_bytes(np.zeros(2400, dtype=np.float32), 24000), 0, safe_quality)

    from f5_tts.infer.utils_infer import infer_batch_process

    t0 = time.perf_counter()

    try:
        from f5_tts.infer.utils_infer import infer_batch_process

        with tts_engine_lock:
            f5 = get_f5_model()
            audio_tensor, sr, proc_ref_text = _get_cached_ref_audio(ref_audio, prompt_text)
            with _scoped_pronunciation_overrides(pronunciation_overrides):
                wav, out_sr, _ = next(
                    infer_batch_process(
                        ref_audio=(audio_tensor, sr),
                        ref_text=proc_ref_text,
                        gen_text_batches=[clean_text],
                        model_obj=f5.ema_model,
                        vocoder=f5.vocoder,
                        mel_spec_type=f5.mel_spec_type,
                        nfe_step=nfe_step,
                        cfg_strength=cfg_strength,
                        sway_sampling_coef=-1,
                        speed=speed,
                        device=f5.device,
                        progress=None,
                    )
                )
        if wav is None:
            raise RuntimeError("语音合成未生成有效音频")
        trimmed = _trim_and_pad_numpy(wav, out_sr, clean_text)
        wav_bytes = _encode_wav_bytes(trimmed, out_sr)
        elapsed_ms = int(round((time.perf_counter() - t0) * 1000))
        return (wav_bytes, elapsed_ms, safe_quality)
    except Exception as e:
        print(f"[F5-TTS 实时推理异常] {e}")
        # 回退至标准文件管线
        tmp_path = OUTPUTS_DIR / f"rt_fb_{uuid.uuid4().hex[:8]}.wav"
        try:
            ok = synthesize_sentence_f5(
                ref_audio,
                prompt_text,
                clean_text,
                tmp_path,
                speed=speed,
                pronunciation_overrides=pronunciation_overrides,
            )
            if ok and tmp_path.exists():
                wav_bytes = tmp_path.read_bytes()
                elapsed_ms = int(round((time.perf_counter() - t0) * 1000))
                return (wav_bytes, elapsed_ms, safe_quality)
        finally:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
        raise RuntimeError(f"实时语音合成失败：{e}")


class RealtimePhraseRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="allow")

    text: str
    voice_id: Optional[str] = None
    speed: float = 1.0
    quality: str = "fast"
    idempotency_key: Optional[str] = Field(None, alias="idempotencyKey")
    route_pattern_revision: Optional[str] = Field(None, alias="routePatternRevision")
    script_hash: Optional[str] = Field(None, alias="scriptHash")
    ttl_seconds: Optional[float] = Field(None, alias="ttlSeconds")
    pronunciation_overrides: Optional[List[PronunciationOverride]] = None


@app.post("/api/phrase/realtime")
async def realtime_phrase(req: RealtimePhraseRequest, request: Request):
    request_id = _extract_request_id(request)
    cleanup_expired_tasks()

    speakable_text = (preprocess_chinese_text_for_tts(req.text) or "").strip()
    is_speakable = bool(speakable_text and re.search(r"[^\W_]", speakable_text))

    # 1. 503 MODEL_NOT_READY (silence-only payload does not require acoustic model)
    if is_speakable:
        model_err = _ensure_models_ready(request_id)
        if model_err is not None:
            return model_err

    # 2. 403 VOICE_UNAUTHORIZED
    req_voice_id = str(req.voice_id).strip() if req.voice_id is not None else ""
    if req_voice_id:
        candidate_voice_id: Optional[str] = req_voice_id
        candidate_voice = voice_mgr.get_by_id(req_voice_id)
    else:
        candidate_voice = (voice_mgr.get_all() or [None])[0]
        candidate_voice_id = candidate_voice.get("id") if isinstance(candidate_voice, dict) else None
    allowed, reason = check_voice_authorization(request, candidate_voice_id, candidate_voice)
    if not allowed:
        return _error_response(403, "VOICE_UNAUTHORIZED", reason, request_id=request_id)

    # 3. 404 VOICE_NOT_FOUND (only allow default when omitted/None/empty)
    voice, voice_err = _resolve_voice(req.voice_id, allow_default=True, request_id=request_id)
    if voice_err is not None:
        return voice_err

    # 4. 400 INVALID_REQUEST
    idem_key, idem_err = _resolve_idempotency_key(request, req.idempotency_key, request_id)
    if idem_err is not None:
        return idem_err
    ttl_sec, ttl_err = _validate_ttl_seconds(req.ttl_seconds, request_id)
    if ttl_err is not None:
        return ttl_err
    speed_val, speed_err = _validate_speed(req.speed, request_id)
    if speed_err is not None:
        return speed_err

    clean_input = req.text.strip()
    script_hash = _compute_script_hash(req.script_hash, clean_input)
    fingerprint = _compute_payload_fingerprint(
        "/api/phrase/realtime",
        {
            "text": clean_input,
            "voice_id": voice["id"],
            "speed": speed_val,
            "quality": req.quality,
            "pronunciation_overrides": _sanitize_pronunciation_overrides(req.pronunciation_overrides),
            "route_pattern_revision": req.route_pattern_revision,
            "script_hash": script_hash,
        },
    )

    timeout_sec = _get_realtime_timeout_seconds()
    reserved_entry: Optional[Dict[str, Any]] = None
    reserved_event: Optional[threading.Event] = None

    if idem_key:
        while True:
            wait_event: Optional[threading.Event] = None
            with tasks_lock:
                cleanup_expired_tasks()
                if idem_key in IDEMPOTENCY_DB:
                    entry = IDEMPOTENCY_DB[idem_key]
                    if entry.get("fingerprint") != fingerprint:
                        return _error_response(
                            409,
                            "IDEMPOTENCY_CONFLICT",
                            "幂等键冲突：请求参数与已有请求不一致",
                            request_id=request_id,
                        )
                    if entry.get("in_flight"):
                        wait_event = entry.get("event")
                    else:
                        cached_wav = entry.get("wav_bytes")
                        if cached_wav is not None:
                            return Response(
                                content=cached_wav,
                                media_type="audio/wav",
                                headers={
                                    "X-Infer-Ms": str(entry.get("elapsed_ms", 0)),
                                    "X-Voice-Quality": str(entry.get("safe_quality", "fast")),
                                    "Cache-Control": "no-store",
                                    "X-Request-Id": request_id,
                                    "X-Idempotency-Replay": "true",
                                },
                            )
                        IDEMPOTENCY_DB.pop(idem_key, None)
                if wait_event is None and idem_key not in IDEMPOTENCY_DB:
                    reserved_event = threading.Event()
                    reserved_entry = {
                        "fingerprint": fingerprint,
                        "endpoint": "/api/phrase/realtime",
                        "in_flight": True,
                        "event": reserved_event,
                        "expires_at_ts": time.time() + max(ttl_sec, timeout_sec + 30.0),
                    }
                    IDEMPOTENCY_DB[idem_key] = reserved_entry
                    break
            if wait_event is not None:
                completed = await asyncio.to_thread(wait_event.wait, timeout_sec + 5.0)
                if not completed:
                    return _error_response(504, "TASK_TIMEOUT", "实时语音合成超时", request_id=request_id)

    ref_audio = VOICES_DIR / voice["audio_filename"]
    prompt_text = voice["prompt_text"]
    completed_ok = False

    try:
        try:
            rt_kwargs = (
                {"pronunciation_overrides": req.pronunciation_overrides}
                if req.pronunciation_overrides
                else {}
            )
            wav_bytes, elapsed_ms, safe_quality = await asyncio.wait_for(
                asyncio.to_thread(
                    synthesize_realtime_wav_bytes,
                    ref_audio=ref_audio,
                    prompt_text=prompt_text,
                    text=clean_input,
                    speed=speed_val,
                    quality=req.quality,
                    **rt_kwargs,
                ),
                timeout=timeout_sec,
            )
        except (TimeoutError, asyncio.TimeoutError):
            return _error_response(504, "TASK_TIMEOUT", "实时语音合成超时", request_id=request_id)
        except Exception as exc:
            return _error_response(500, "SYNTHESIS_FAILED", f"实时语音合成失败: {exc}", request_id=request_id)

        if idem_key:
            expires_at_ts = time.time() + ttl_sec
            with tasks_lock:
                IDEMPOTENCY_DB[idem_key] = {
                    "fingerprint": fingerprint,
                    "endpoint": "/api/phrase/realtime",
                    "wav_bytes": wav_bytes,
                    "elapsed_ms": elapsed_ms,
                    "safe_quality": safe_quality,
                    "expires_at_ts": expires_at_ts,
                    "expiresAt": _iso_utc_from_ts(expires_at_ts),
                }
                completed_ok = True
    finally:
        if reserved_entry is not None:
            if not completed_ok and idem_key:
                with tasks_lock:
                    if IDEMPOTENCY_DB.get(idem_key) is reserved_entry:
                        IDEMPOTENCY_DB.pop(idem_key, None)
            if reserved_event is not None:
                reserved_event.set()

    return Response(
        content=wav_bytes,
        media_type="audio/wav",
        headers={
            "X-Infer-Ms": str(elapsed_ms),
            "X-Voice-Quality": safe_quality,
            "Cache-Control": "no-store",
            "X-Request-Id": request_id,
        },
    )


class PhrasePreviewRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="allow")

    text: str
    voice_id: Optional[str] = None
    speed: float = 1.0
    idempotency_key: Optional[str] = Field(None, alias="idempotencyKey")
    route_pattern_revision: Optional[str] = Field(None, alias="routePatternRevision")
    script_hash: Optional[str] = Field(None, alias="scriptHash")
    ttl_seconds: Optional[float] = Field(None, alias="ttlSeconds")
    calibration_audio_id: Optional[str] = None
    use_calibration: Optional[bool] = None
    prosody_guide_id: Optional[str] = None
    prosody_guide_text: Optional[str] = None
    vc_engine: Optional[str] = None
    pronunciation_overrides: Optional[List[PronunciationOverride]] = None

@app.post("/api/phrase/preview")
async def preview_phrase(req: PhrasePreviewRequest, request: Request):
    request_id = _extract_request_id(request)
    cleanup_expired_tasks()

    clean_input = req.text.strip()
    if not clean_input:
        return _error_response(400, "INVALID_REQUEST", "试听文本不能为空", request_id=request_id)

    # 1. 503 MODEL_NOT_READY
    model_err = _ensure_models_ready(request_id)
    if model_err is not None:
        return model_err

    # 2. 403 VOICE_UNAUTHORIZED
    req_voice_id = str(req.voice_id).strip() if req.voice_id is not None else ""
    if req_voice_id:
        candidate_voice_id: Optional[str] = req_voice_id
        candidate_voice = voice_mgr.get_by_id(req_voice_id)
    else:
        candidate_voice = (voice_mgr.get_all() or [None])[0]
        candidate_voice_id = candidate_voice.get("id") if isinstance(candidate_voice, dict) else None
    allowed, reason = check_voice_authorization(request, candidate_voice_id, candidate_voice)
    if not allowed:
        return _error_response(403, "VOICE_UNAUTHORIZED", reason, request_id=request_id)

    # 3. 404 VOICE_NOT_FOUND (only allow default when omitted/None/empty)
    voice, voice_err = _resolve_voice(req.voice_id, allow_default=True, request_id=request_id)
    if voice_err is not None:
        return voice_err

    # 4. 400 INVALID_REQUEST
    idem_key, idem_err = _resolve_idempotency_key(request, req.idempotency_key, request_id)
    if idem_err is not None:
        return idem_err
    ttl_sec, ttl_err = _validate_ttl_seconds(req.ttl_seconds, request_id)
    if ttl_err is not None:
        return ttl_err
    speed_val, speed_err = _validate_speed(req.speed, request_id)
    if speed_err is not None:
        return speed_err

    vc_eng = (req.vc_engine or "").strip() or None
    if vc_eng is not None and vc_eng not in ("chatterbox", "seed_vc", "seed-vc"):
        return _error_response(400, "INVALID_REQUEST", f"不支持该换声引擎：{vc_eng}", request_id=request_id)

    cal_id = (req.calibration_audio_id or "").strip() or None
    guide_id = (req.prosody_guide_id or "").strip() or None
    if cal_id:
        cal_wav = resolve_calibration_wav(cal_id)
        if cal_wav is None or not cal_wav.is_file():
            return _error_response(404, "GUIDE_NOT_FOUND", "GUIDE_NOT_FOUND: 样板音频已不存在，请重新同步", request_id=request_id)
    elif guide_id:
        guide_wav = resolve_calibration_wav(guide_id)
        if guide_wav is None or not guide_wav.is_file():
            return _error_response(404, "GUIDE_NOT_FOUND", "GUIDE_NOT_FOUND: 样板音频已不存在，请重新同步", request_id=request_id)

    script_hash = _compute_script_hash(req.script_hash, clean_input)
    fingerprint = _compute_payload_fingerprint(
        "/api/phrase/preview",
        {
            "text": clean_input,
            "voice_id": voice["id"],
            "speed": speed_val,
            "calibration_audio_id": cal_id,
            "use_calibration": req.use_calibration,
            "prosody_guide_id": guide_id,
            "prosody_guide_text": req.prosody_guide_text,
            "vc_engine": vc_eng,
            "pronunciation_overrides": _sanitize_pronunciation_overrides(req.pronunciation_overrides),
            "route_pattern_revision": req.route_pattern_revision,
            "script_hash": script_hash,
        },
    )

    timeout_sec = _get_realtime_timeout_seconds()
    reserved_entry: Optional[Dict[str, Any]] = None
    reserved_event: Optional[threading.Event] = None

    if idem_key:
        while True:
            wait_event: Optional[threading.Event] = None
            with tasks_lock:
                cleanup_expired_tasks()
                if idem_key in IDEMPOTENCY_DB:
                    entry = IDEMPOTENCY_DB[idem_key]
                    if entry.get("fingerprint") != fingerprint:
                        return _error_response(
                            409,
                            "IDEMPOTENCY_CONFLICT",
                            "幂等键冲突：请求参数与已有请求不一致",
                            request_id=request_id,
                        )
                    if entry.get("in_flight"):
                        wait_event = entry.get("event")
                    else:
                        cached_resp = entry.get("response") or {}
                        audio_url = cached_resp.get("audio_url") or ""
                        if isinstance(audio_url, str) and audio_url.startswith("/outputs/"):
                            cached_file = OUTPUTS_DIR / audio_url[len("/outputs/"):]
                            if cached_file.exists():
                                return {
                                    "status": "success",
                                    "audio_url": audio_url,
                                    "mode": cached_resp.get("mode", "standard"),
                                    "idempotencyKey": idem_key,
                                    "routePatternRevision": req.route_pattern_revision,
                                    "scriptHash": script_hash,
                                    "expiresAt": entry.get("expiresAt"),
                                    "requestId": request_id,
                                    "deduplicated": True,
                                }
                        IDEMPOTENCY_DB.pop(idem_key, None)
                if wait_event is None and idem_key not in IDEMPOTENCY_DB:
                    reserved_event = threading.Event()
                    reserved_entry = {
                        "fingerprint": fingerprint,
                        "endpoint": "/api/phrase/preview",
                        "in_flight": True,
                        "event": reserved_event,
                        "expires_at_ts": time.time() + max(ttl_sec, timeout_sec + 30.0),
                    }
                    IDEMPOTENCY_DB[idem_key] = reserved_entry
                    break
            if wait_event is not None:
                completed = await asyncio.to_thread(wait_event.wait, timeout_sec + 5.0)
                if not completed:
                    return _error_response(504, "TASK_TIMEOUT", "短语试听合成超时", request_id=request_id)

    ref_audio = VOICES_DIR / voice["audio_filename"]
    prompt_text = voice["prompt_text"]

    preview_id = f"prev_{uuid.uuid4().hex[:8]}"
    out_filename = f"{preview_id}.wav"
    out_path = OUTPUTS_DIR / out_filename
    completed_ok = False

    try:
        try:
            ok, mode_used, err_msg = await asyncio.wait_for(
                asyncio.to_thread(
                    synthesize_sentence_with_calibration,
                    ref_audio=ref_audio,
                    prompt_text=prompt_text,
                    text=clean_input,
                    output_path=out_path,
                    speed=speed_val,
                    calibration_audio_id=cal_id,
                    use_global_calibration=req.use_calibration,
                    vc_engine_override=vc_eng,
                    prosody_guide_id=guide_id,
                    prosody_guide_text=req.prosody_guide_text,
                    pronunciation_overrides=req.pronunciation_overrides,
                ),
                timeout=timeout_sec,
            )
            if not ok or not out_path.exists():
                _safe_unlink_output_file(out_path)
                return _error_response(500, "SYNTHESIS_FAILED", err_msg or "语音试听生成失败", request_id=request_id)
            if mode_used == "standard":
                await asyncio.to_thread(optimize_phrase_segment_audio, out_path, clean_input)
            else:
                await asyncio.to_thread(optimize_phrase_segment_audio, out_path, clean_input, False)
        except (TimeoutError, asyncio.TimeoutError):
            _safe_unlink_output_file(out_path)
            return _error_response(504, "TASK_TIMEOUT", "短语试听合成超时", request_id=request_id)
        except Exception as exc:
            _safe_unlink_output_file(out_path)
            return _error_response(500, "SYNTHESIS_FAILED", f"短语试听合成失败: {exc}", request_id=request_id)

        expires_at_ts = time.time() + ttl_sec
        expires_at_iso = _iso_utc_from_ts(expires_at_ts)
        if idem_key:
            with tasks_lock:
                IDEMPOTENCY_DB[idem_key] = {
                    "fingerprint": fingerprint,
                    "endpoint": "/api/phrase/preview",
                    "response": {"status": "success", "audio_url": f"/outputs/{out_filename}", "mode": mode_used},
                    "expires_at_ts": expires_at_ts,
                    "expiresAt": expires_at_iso,
                }
                completed_ok = True
    finally:
        if reserved_entry is not None:
            if not completed_ok and idem_key:
                with tasks_lock:
                    if IDEMPOTENCY_DB.get(idem_key) is reserved_entry:
                        IDEMPOTENCY_DB.pop(idem_key, None)
            if reserved_event is not None:
                reserved_event.set()

    await asyncio.to_thread(_maybe_prune_old_outputs)
    return {
        "status": "success",
        "audio_url": f"/outputs/{out_filename}",
        "mode": mode_used,
        "idempotencyKey": idem_key,
        "routePatternRevision": req.route_pattern_revision,
        "scriptHash": script_hash,
        "expiresAt": expires_at_iso,
        "requestId": request_id,
    }


class BilingualVcSegment(BaseModel):
    lang: str
    text: str


class BilingualVcRequest(BaseModel):
    segments: List[BilingualVcSegment]
    voice_id_en: Optional[str] = None
    voice_id_zh: Optional[str] = None
    speed: float = Field(default=1.0, ge=0.3, le=2.5)
    vc_engine: Optional[str] = None
    pronunciation_overrides: Optional[List[PronunciationOverride]] = None


def _trim_segment_silence_ms(audio: AudioSegment) -> AudioSegment:
    lead = silence.detect_leading_silence(audio, silence_threshold=-40)
    audio = audio[max(0, lead - 5):]
    trail = silence.detect_leading_silence(audio.reverse(), silence_threshold=-40)
    trail_trim = max(0, trail - 5)
    if trail_trim > 0 and trail_trim < len(audio):
        audio = audio[: len(audio) - trail_trim]
    return audio


def synthesize_bilingual_vc_wav(
    segments: List[Dict[str, str]],
    en_ref_audio: Path,
    en_prompt_text: str,
    zh_ref_audio: Path,
    zh_prompt_text: str,
    output_path: Path,
    speed: float = 1.0,
    vc_engine_override: Optional[str] = None,
    pronunciation_overrides: Optional[List[Any]] = None,
) -> tuple:
    """
    思路 2 · 中文发声 + VC 转英文声线融合：
    - 纯英文快路径：直接单次合成 en_voice，0 VC 开销
    - 混合路径：en 段用 en_voice；zh 段先用 zh_voice + 多音字覆写合成标准普通话，
      若 zh_ref != en_ref 则经 VC 转为 en_voice 声线，再做响度对齐与 45ms 微气口交叉淡化拼接。
    返回 (ok: bool, vc_segments: int, error_msg: str)。
    """
    if not en_ref_audio.is_file():
        return False, 0, "找不到英文音色的参考音频"
    has_zh = any(seg["lang"] == "zh" for seg in segments)
    if has_zh and not zh_ref_audio.is_file():
        return False, 0, "找不到中文音色的参考音频"
    if not has_zh:
        full_en = " ".join(seg["text"] for seg in segments).strip()
        ok = synthesize_sentence_f5(
            ref_audio=en_ref_audio,
            prompt_text=en_prompt_text,
            text=full_en,
            output_path=output_path,
            speed=speed,
            pronunciation_overrides=pronunciation_overrides,
        )
        return ok, 0, ("" if ok else "英文语音合成失败")

    temp_files: List[Path] = []
    rendered: List[Dict[str, Any]] = []
    vc_count = 0
    same_voice = en_ref_audio.resolve() == zh_ref_audio.resolve()
    try:
        for idx, seg in enumerate(segments):
            lang = seg["lang"]
            seg_text = seg["text"].strip()
            if not seg_text:
                continue
            tmp_raw = OUTPUTS_DIR / f".bivc_{uuid.uuid4().hex[:8]}_{idx}.wav"
            temp_files.append(tmp_raw)

            if lang == "zh":
                ok_zh = synthesize_sentence_f5(
                    ref_audio=zh_ref_audio,
                    prompt_text=zh_prompt_text,
                    text=seg_text,
                    output_path=tmp_raw,
                    speed=speed,
                    pronunciation_overrides=pronunciation_overrides,
                )
                if not ok_zh or not tmp_raw.exists():
                    return False, vc_count, f"中文片段合成失败：{seg_text}"
                if not same_voice:
                    tmp_vc = OUTPUTS_DIR / f".bivc_vc_{uuid.uuid4().hex[:8]}_{idx}.wav"
                    temp_files.append(tmp_vc)
                    try:
                        _run_vc_locked(
                            source_wav=tmp_raw,
                            target_wav=en_ref_audio,
                            output_wav=tmp_vc,
                            engine=vc_engine_override,
                        )
                    except Exception as e:
                        return False, vc_count, f"中英声线转换失败：{e}"
                    if not tmp_vc.exists() or tmp_vc.stat().st_size <= 1024:
                        return False, vc_count, "声线转换未生成有效音频，请检查换声模型是否已就绪"
                    vc_count += 1
                    seg_audio = _load_wav_segment(tmp_vc)
                else:
                    seg_audio = _load_wav_segment(tmp_raw)
            else:
                ok_en = synthesize_sentence_f5(
                    ref_audio=en_ref_audio,
                    prompt_text=en_prompt_text,
                    text=seg_text,
                    output_path=tmp_raw,
                    speed=speed,
                    pronunciation_overrides=pronunciation_overrides,
                )
                if not ok_en or not tmp_raw.exists():
                    return False, vc_count, f"英文片段合成失败：{seg_text}"
                seg_audio = _load_wav_segment(tmp_raw)

            seg_audio = seg_audio.set_frame_rate(24000).set_channels(1)
            seg_audio = _trim_segment_silence_ms(seg_audio)
            if len(seg_audio) <= 0:
                continue
            rendered.append({"lang": lang, "text": seg_text, "audio": seg_audio})

        if not rendered:
            return False, vc_count, "未生成任何有效音频片段"

        # 以英文段平均响度为基准，对齐 VC 转换后的中文段响度（限制 ±8 dB）
        en_dbfs = [
            it["audio"].dBFS
            for it in rendered
            if it["lang"] == "en" and it["audio"].dBFS != float("-inf")
        ]
        target_dbfs = (sum(en_dbfs) / len(en_dbfs)) if en_dbfs else None
        if target_dbfs is not None:
            for it in rendered:
                if it["lang"] == "zh" and it["audio"].dBFS != float("-inf"):
                    gain = max(-8.0, min(8.0, target_dbfs - it["audio"].dBFS))
                    it["audio"] = it["audio"].apply_gain(gain)

        combined = rendered[0]["audio"]
        for i in range(1, len(rendered)):
            prev_it = rendered[i - 1]
            cur_it = rendered[i]
            prev_txt = prev_it["text"].strip()
            if prev_txt.endswith((".", "!", "?", "。", "！", "？")):
                gap_ms = 220
            elif prev_txt.endswith((",", "，", "、", ";", "；")):
                gap_ms = 120
            elif prev_it["lang"] != cur_it["lang"]:
                gap_ms = 45
            else:
                gap_ms = 35
            spacer = AudioSegment.silent(duration=gap_ms, frame_rate=24000).set_channels(1)
            fade_ms = min(12, len(combined) // 4, len(spacer) // 2)
            combined = combined.append(spacer, crossfade=max(0, fade_ms))
            fade_in_ms = min(12, len(spacer) // 2, len(cur_it["audio"]) // 4)
            combined = combined.append(cur_it["audio"], crossfade=max(0, fade_in_ms))

        last_txt = rendered[-1]["text"].strip()
        if last_txt.endswith((".", "!", "?", "。", "！", "？")):
            combined = combined + AudioSegment.silent(duration=320, frame_rate=24000).set_channels(1)
        _export_wav_segment(combined, output_path)
        return output_path.exists() and output_path.stat().st_size > 1024, vc_count, ""
    finally:
        for tf in temp_files:
            tf.unlink(missing_ok=True)


@app.post("/api/phrase/bilingual-vc")
async def bilingual_vc_phrase(req: BilingualVcRequest):
    if not req.segments or len(req.segments) > 16:
        raise HTTPException(status_code=400, detail="双语片段数量需在 1 到 16 段之间")
    clean_segs: List[Dict[str, str]] = []
    for seg in req.segments:
        lang = (seg.lang or "").strip().lower()
        txt = (seg.text or "").strip()
        if lang not in ("en", "zh") or not txt:
            raise HTTPException(status_code=400, detail="每段内容都需指定中文或英文，且文本不能为空")
        clean_segs.append({"lang": lang, "text": txt})

    vc_eng = (req.vc_engine or "").strip() or None
    if vc_eng is not None and vc_eng not in ("chatterbox", "seed_vc", "seed-vc"):
        raise HTTPException(status_code=400, detail=f"不支持该换声引擎：{vc_eng}")

    all_voices = voice_mgr.get_all()
    fallback_voice = all_voices[0] if all_voices else None
    en_voice = voice_mgr.get_by_id(req.voice_id_en) if req.voice_id_en else fallback_voice
    if not en_voice:
        en_voice = fallback_voice
    if not en_voice:
        raise HTTPException(status_code=400, detail="未找到可用英文音色")
    zh_voice = (voice_mgr.get_by_id(req.voice_id_zh) if req.voice_id_zh else None) or en_voice

    en_ref = VOICES_DIR / en_voice["audio_filename"]
    zh_ref = VOICES_DIR / zh_voice["audio_filename"]
    out_filename = f"bivc_{uuid.uuid4().hex[:8]}.wav"
    out_path = OUTPUTS_DIR / out_filename

    ok, vc_count, err_msg = await asyncio.to_thread(
        synthesize_bilingual_vc_wav,
        segments=clean_segs,
        en_ref_audio=en_ref,
        en_prompt_text=en_voice.get("prompt_text", ""),
        zh_ref_audio=zh_ref,
        zh_prompt_text=zh_voice.get("prompt_text", ""),
        output_path=out_path,
        speed=req.speed,
        vc_engine_override=vc_eng,
        pronunciation_overrides=req.pronunciation_overrides,
    )
    if not ok or not out_path.exists():
        raise HTTPException(status_code=500, detail=err_msg or "双语语音合成失败")
    await asyncio.to_thread(_maybe_prune_old_outputs)
    return {
        "status": "success",
        "audio_url": f"/outputs/{out_filename}",
        "mode": "bilingual_vc",
        "vc_segments": vc_count,
    }

class GraphNode(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="allow")

    id: str
    label: Optional[str] = "Node"
    text: str
    voice_id: Optional[str] = None
    voiceId: Optional[str] = None
    calibration_audio_id: Optional[str] = None
    calibrationAudioId: Optional[str] = None
    speed: Optional[float] = None
    x: Optional[float] = 0.0
    y: Optional[float] = 0.0

    @property
    def actual_voice_id(self) -> Optional[str]:
        extra = getattr(self, "__pydantic_extra__", {}) or {}
        return self.voice_id or self.voiceId or extra.get("voiceId")

    @property
    def actual_calibration_audio_id(self) -> Optional[str]:
        extra = getattr(self, "__pydantic_extra__", {}) or {}
        return self.calibration_audio_id or self.calibrationAudioId or extra.get("calibrationAudioId")

class GraphEdge(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="allow")

    from_id: Optional[str] = None
    to_id: Optional[str] = None
    from_: Optional[str] = Field(None, alias="from")
    to: Optional[str] = None

    @property
    def source(self) -> str:
        extra = getattr(self, "__pydantic_extra__", {}) or {}
        return self.from_id or self.from_ or extra.get("from") or ""

    @property
    def target(self) -> str:
        extra = getattr(self, "__pydantic_extra__", {}) or {}
        return self.to_id or self.to or extra.get("to") or ""

class GraphSynthesizeRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="allow")

    nodes: List[GraphNode]
    edges: List[GraphEdge]
    branches: Optional[List[dict]] = None
    voicelines: Optional[Any] = None
    pass_through_mode: bool = True
    global_voice_id: str
    global_speed: float = 1.0
    idempotency_key: Optional[str] = Field(None, alias="idempotencyKey")
    route_pattern_revision: Optional[str] = Field(None, alias="routePatternRevision")
    script_hash: Optional[str] = Field(None, alias="scriptHash")
    ttl_seconds: Optional[float] = Field(None, alias="ttlSeconds")
    use_calibration: Optional[bool] = None

def find_all_dag_paths(nodes: List[GraphNode], edges: List[GraphEdge], pass_through_mode: bool = True) -> List[List[str]]:
    node_map = {n.id: n for n in nodes if n.text.strip()}
    adj = {nid: [] for nid in node_map}
    in_edges = {nid: [] for nid in node_map}
    in_degree = {nid: 0 for nid in node_map}
    out_degree = {nid: 0 for nid in node_map}
    
    for e in edges:
        f = e.source
        t = e.target
        if f in node_map and t in node_map and f != t:
            if t not in adj[f]:
                adj[f].append(t)
                in_edges[t].append(f)
                in_degree[t] += 1
                out_degree[f] += 1
                
    start_nodes = [nid for nid in node_map if in_degree[nid] == 0 and out_degree[nid] > 0]
    end_nodes = set([nid for nid in node_map if out_degree[nid] == 0 and in_degree[nid] > 0])
    
    paths = []
    def dfs(curr, current_path, visited, current_slot, current_total_slots):
        if curr in end_nodes:
            paths.append(list(current_path))
            return
        
        # 目标分支按 Y 坐标排序
        nxt_list = sorted(adj[curr], key=lambda x: (getattr(node_map[x], 'y', 0) or 0, getattr(node_map[x], 'x', 0) or 0))
        if not nxt_list:
            return

        # 若此前尚未划分分支通道，且当前节点发生分流：
        if current_slot is None:
            if len(nxt_list) > 1:
                for idx, nxt in enumerate(nxt_list):
                    if nxt not in visited:
                        visited.add(nxt)
                        current_path.append(nxt)
                        dfs(nxt, current_path, visited, idx, len(nxt_list))
                        current_path.pop()
                        visited.remove(nxt)
                return
        else:
            # 已携带通道槽位，若在下游公共节点后再次遇到分流：
            if pass_through_mode and len(nxt_list) > 1:
                if current_slot < len(nxt_list):
                    target_nxt = nxt_list[current_slot]
                else:
                    target_nxt = nxt_list[0]

                if target_nxt and target_nxt not in visited:
                    visited.add(target_nxt)
                    current_path.append(target_nxt)
                    dfs(target_nxt, current_path, visited, current_slot, current_total_slots)
                    current_path.pop()
                    visited.remove(target_nxt)
                    return

        for nxt in nxt_list:
            if nxt not in visited:
                visited.add(nxt)
                current_path.append(nxt)
                dfs(nxt, current_path, visited, current_slot, current_total_slots)
                current_path.pop()
                visited.remove(nxt)
                
    for s in start_nodes:
        dfs(s, [s], {s}, None, 1)
    return paths

@app.post("/api/graph/synthesize")
async def synthesize_graph(req: GraphSynthesizeRequest, request: Request, background_tasks: BackgroundTasks):
    request_id = _extract_request_id(request)
    cleanup_expired_tasks()

    # 1. 503 MODEL_NOT_READY
    model_err = _ensure_models_ready(request_id)
    if model_err is not None:
        return model_err

    # 2. 403 VOICE_UNAUTHORIZED (global + explicit node voices before 404 checks)
    req_global_vid = str(req.global_voice_id).strip() if req.global_voice_id is not None else ""
    candidate_global = voice_mgr.get_by_id(req_global_vid) if req_global_vid else None
    allowed, reason = check_voice_authorization(request, req_global_vid, candidate_global)
    if not allowed:
        return _error_response(403, "VOICE_UNAUTHORIZED", reason, request_id=request_id)

    for node in req.nodes:
        node_vid = str(node.actual_voice_id).strip() if node.actual_voice_id else ""
        if node_vid:
            cand_node_voice = voice_mgr.get_by_id(node_vid)
            node_allowed, node_reason = check_voice_authorization(request, node_vid, cand_node_voice)
            if not node_allowed:
                return _error_response(403, "VOICE_UNAUTHORIZED", node_reason, request_id=request_id)

    # 3. 404 VOICE_NOT_FOUND (no silent fallback)
    global_voice, gvoice_err = _resolve_voice(req.global_voice_id, allow_default=False, request_id=request_id)
    if gvoice_err is not None:
        return gvoice_err

    for node in req.nodes:
        node_vid = str(node.actual_voice_id).strip() if node.actual_voice_id else ""
        if node_vid:
            _, nvoice_err = _resolve_voice(node_vid, allow_default=False, request_id=request_id)
            if nvoice_err is not None:
                return nvoice_err

    # 4. 400 INVALID_REQUEST
    idem_key, idem_err = _resolve_idempotency_key(request, req.idempotency_key, request_id)
    if idem_err is not None:
        return idem_err
    ttl_sec, ttl_err = _validate_ttl_seconds(req.ttl_seconds, request_id)
    if ttl_err is not None:
        return ttl_err
    global_speed_val, global_speed_err = _validate_speed(req.global_speed, request_id)
    if global_speed_err is not None:
        return global_speed_err
    for node in req.nodes:
        if node.speed is not None:
            _, nspeed_err = _validate_speed(node.speed, request_id)
            if nspeed_err is not None:
                return nspeed_err

    node_map = {n.id: n for n in req.nodes}

    # 如果客户端已传入明确的穿透支路，优先使用并严格校验节点与文本
    if req.branches and len(req.branches) > 0:
        paths = []
        for b in req.branches:
            if not isinstance(b, dict):
                return _error_response(400, "INVALID_REQUEST", "支路格式无效", request_id=request_id)
            raw_path = b.get("path_node_ids")
            if not isinstance(raw_path, list) or not raw_path:
                return _error_response(400, "INVALID_REQUEST", "支路缺少有效节点序列", request_id=request_id)
            if not all(isinstance(nid, str) and nid in node_map for nid in raw_path):
                return _error_response(400, "INVALID_REQUEST", "支路引用了不存在的节点 ID", request_id=request_id)
            if not "".join(node_map[nid].text.strip() for nid in raw_path):
                return _error_response(400, "INVALID_REQUEST", "支路文本不能为空", request_id=request_id)
            paths.append(raw_path)
    else:
        paths = find_all_dag_paths(req.nodes, req.edges, pass_through_mode=req.pass_through_mode)

    if not paths:
        return _error_response(
            400,
            "INVALID_REQUEST",
            "未检测到有效线路，请先用连线把短语从起点连到终点",
            request_id=request_id,
        )
    branches = []
    for idx, p in enumerate(paths, 1):
        path_nodes = [node_map[nid] for nid in p if nid in node_map]
        path_labels = [pn.label or pn.id for pn in path_nodes]
        combined_text = "".join(pn.text.strip() for pn in path_nodes)
        if not combined_text:
            return _error_response(400, "INVALID_REQUEST", "支路文本不能为空", request_id=request_id)
        branches.append({
            "id": idx,
            "title": f"音频 {idx} ({' → '.join(path_labels)})",
            "path_labels": path_labels,
            "path_node_ids": p,
            "full_text": combined_text,
            "audio_url": None,
            "status": "pending",
        })
    canonical_text = "|".join(b["full_text"] for b in branches)
    script_hash = _compute_script_hash(req.script_hash, canonical_text)
    fingerprint = _compute_payload_fingerprint(
        "/api/graph/synthesize",
        {
            "global_voice_id": global_voice["id"],
            "global_speed": global_speed_val,
            "use_calibration": req.use_calibration,
            "pass_through_mode": req.pass_through_mode,
            "nodes": [n.model_dump() if hasattr(n, "model_dump") else n.dict() for n in req.nodes],
            "edges": [e.model_dump() if hasattr(e, "model_dump") else e.dict() for e in req.edges],
            "branches": req.branches,
            "route_pattern_revision": req.route_pattern_revision,
            "script_hash": script_hash,
        },
    )

    with tasks_lock:
        cleanup_expired_tasks()
        if idem_key and idem_key in IDEMPOTENCY_DB:
            entry = IDEMPOTENCY_DB[idem_key]
            if entry.get("fingerprint") != fingerprint:
                return _error_response(
                    409,
                    "IDEMPOTENCY_CONFLICT",
                    "幂等键冲突：请求参数与已有任务不一致",
                    request_id=request_id,
                )
            existing_task = TASKS_DB.get(entry.get("task_id", ""))
            if existing_task and not existing_task.get("cancelled"):
                existing_branches = copy.deepcopy(existing_task.get("branches", []))
                return {
                    "task_id": existing_task["task_id"],
                    "branch_count": len(existing_branches),
                    "branches": existing_branches,
                    "idempotencyKey": existing_task.get("idempotencyKey"),
                    "routePatternRevision": existing_task.get("routePatternRevision"),
                    "scriptHash": existing_task.get("scriptHash"),
                    "expiresAt": existing_task.get("expiresAt"),
                    "requestId": request_id,
                    "deduplicated": True,
                }

        _prune_tasks_db()
        task_id = f"graph_{uuid.uuid4().hex[:8]}"
        now_ts = time.time()
        expires_at_ts = now_ts + ttl_sec
        expires_at_iso = _iso_utc_from_ts(expires_at_ts)
        timeout_sec = _get_task_timeout_seconds()

        graph_voice_ids = [global_voice["id"]]
        for node in req.nodes:
            nvid = str(node.actual_voice_id).strip() if node.actual_voice_id else ""
            if nvid and nvid not in graph_voice_ids:
                graph_voice_ids.append(nvid)

        TASKS_DB[task_id] = {
            "task_id": task_id,
            "type": "graph",
            "voice_id": global_voice["id"],
            "voice_ids": graph_voice_ids,
            "status": "processing",
            "progress": 0.0,
            "step_desc": "正在准备合成短语...",
            "branches": branches,
            "elapsed": 0.0,
            "start_time": now_ts,
            "routePatternRevision": req.route_pattern_revision,
            "scriptHash": script_hash,
            "expiresAt": expires_at_iso,
            "idempotencyKey": idem_key,
            "cancelled": False,
            "requestId": request_id,
            "error_code": None,
            "_expires_at_ts": expires_at_ts,
            "_timeout_seconds": timeout_sec,
        }

        if idem_key:
            IDEMPOTENCY_DB[idem_key] = {
                "fingerprint": fingerprint,
                "endpoint": "/api/graph/synthesize",
                "task_id": task_id,
                "expires_at_ts": expires_at_ts,
                "expiresAt": expires_at_iso,
            }

    background_tasks.add_task(_maybe_prune_old_outputs)
    background_tasks.add_task(
        process_graph_task_background,
        task_id=task_id,
        nodes=req.nodes,
        edges=req.edges,
        paths=paths,
        global_voice=global_voice,
        global_speed=global_speed_val,
        use_calibration=req.use_calibration,
    )

    return {
        "task_id": task_id,
        "branch_count": len(branches),
        "branches": branches,
        "idempotencyKey": idem_key,
        "routePatternRevision": req.route_pattern_revision,
        "scriptHash": script_hash,
        "expiresAt": expires_at_iso,
        "requestId": request_id,
    }


async def process_graph_task_background(
    task_id: str,
    nodes: List[GraphNode],
    edges: List[GraphEdge],
    paths: List[List[str]],
    global_voice: dict,
    global_speed: float,
    use_calibration: Optional[bool] = None,
):
    with tasks_lock:
        task = TASKS_DB.get(task_id)
        if task is None or task.get("cancelled") or task.get("status") == "cancelled":
            _cleanup_task_artifacts(task_id, task)
            return
        timeout_sec = float(task.get("_timeout_seconds") or _get_task_timeout_seconds())
        start_time = float(task.get("start_time") or time.time())

    deadline = time.monotonic() + timeout_sec
    try:
        node_map = {n.id: n for n in nodes}
        vc_cfg = get_vc_config()
        effective_global_cal = (
            bool(vc_cfg.get("global_enabled", False))
            if use_calibration is None
            else bool(use_calibration)
        )

        # 1. 提取所有在有效支路中出现的短语节点，进行去重缓存生成
        active_node_ids = set()
        for p in paths:
            for nid in p:
                active_node_ids.add(nid)

        # 计算需要生成的唯一短语 (text, voice_id, speed, cal_id, global_cal)
        phrase_cache: Dict[tuple, Optional[Path]] = {}
        unique_items = []

        for nid in active_node_ids:
            node = node_map.get(nid)
            if not node:
                continue
            text_clean = node.text.strip()
            if not text_clean:
                continue
            explicit_vid = str(node.actual_voice_id).strip() if node.actual_voice_id else ""
            if explicit_vid:
                v_obj = voice_mgr.get_by_id(explicit_vid)
                if not v_obj:
                    raise RuntimeError(f"未找到节点音色: {explicit_vid}")
            else:
                v_obj = global_voice
            raw_spd = node.speed if (node.speed and node.speed > 0) else global_speed
            spd = max(0.3, min(2.5, float(raw_spd)))
            cal_id = (node.actual_calibration_audio_id or "").strip() or None

            cache_key = (text_clean, v_obj["id"], round(spd, 2), cal_id or "", effective_global_cal)
            if cache_key not in phrase_cache:
                unique_items.append({
                    "key": cache_key,
                    "text": text_clean,
                    "voice": v_obj,
                    "speed": spd,
                    "cal_id": cal_id,
                    "node_id": nid,
                    "node_label": node.label or nid,
                })
                phrase_cache[cache_key] = None

        total_unique = len(unique_items)
        print(f"[{task_id}] 共有 {len(paths)} 条支路，需生成 {total_unique} 个去重短语片段")

        # 2. 依次生成唯一短语音频
        phrase_errors = {}
        for idx, item in enumerate(unique_items, 1):
            if _is_task_cancelled(task_id, task):
                _cleanup_task_artifacts(task_id, task)
                return

            snippet = item["text"] if len(item["text"]) <= 15 else f"{item['text'][:15]}..."
            with tasks_lock:
                task["step_desc"] = f"正在生成「{item['node_label']}」：{snippet} ({idx}/{total_unique})"
                task["progress"] = (idx / (total_unique + 1)) * 0.85

            seg_hash = uuid.uuid4().hex[:8]
            seg_filename = f"{task_id}_seg_{idx}_{seg_hash}.wav"
            seg_out_path = OUTPUTS_DIR / seg_filename

            ref_audio = VOICES_DIR / item["voice"]["audio_filename"]
            prompt_text = item["voice"]["prompt_text"]

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("语音合成任务超时")

            ok, mode_used, err_msg = await asyncio.wait_for(
                asyncio.to_thread(
                    synthesize_sentence_with_calibration,
                    ref_audio=ref_audio,
                    prompt_text=prompt_text,
                    text=item["text"],
                    output_path=seg_out_path,
                    speed=item["speed"],
                    calibration_audio_id=item["cal_id"],
                    use_global_calibration=effective_global_cal,
                ),
                timeout=remaining,
            )
            if _is_task_cancelled(task_id, task):
                _cleanup_task_artifacts(task_id, task)
                return

            if ok and seg_out_path.exists():
                if mode_used == "standard":
                    await asyncio.to_thread(optimize_phrase_segment_audio, seg_out_path, item["text"])
                else:
                    await asyncio.to_thread(optimize_phrase_segment_audio, seg_out_path, item["text"], False)
                if _is_task_cancelled(task_id, task):
                    _cleanup_task_artifacts(task_id, task)
                    return
                phrase_cache[item["key"]] = seg_out_path
            elif err_msg:
                phrase_errors[item["key"]] = err_msg
            await asyncio.sleep(0.05)

        if _is_task_cancelled(task_id, task):
            _cleanup_task_artifacts(task_id, task)
            return

        # 3. 按照各支路拓扑顺序拼接音频 (无缝拼接，无标点0空隙，末尾标点决定自然停顿)
        with tasks_lock:
            task["step_desc"] = f"短语已生成，正在拼接 {len(paths)} 条线路音频..."

        for b_idx, path in enumerate(paths):
            if _is_task_cancelled(task_id, task):
                _cleanup_task_artifacts(task_id, task)
                return

            with tasks_lock:
                branch_info = task["branches"][b_idx]
                branch_info["status"] = "processing"

            seg_files = []
            expected_count = 0
            for nid in path:
                node = node_map.get(nid)
                if not node or not node.text.strip():
                    continue
                expected_count += 1
                explicit_vid = str(node.actual_voice_id).strip() if node.actual_voice_id else ""
                if explicit_vid:
                    v_obj = voice_mgr.get_by_id(explicit_vid)
                    if not v_obj:
                        raise RuntimeError(f"未找到节点音色: {explicit_vid}")
                else:
                    v_obj = global_voice
                raw_spd = node.speed if (node.speed and node.speed > 0) else global_speed
                spd = max(0.3, min(2.5, float(raw_spd)))
                cal_id = (node.actual_calibration_audio_id or "").strip() or None
                key = (node.text.strip(), v_obj["id"], round(spd, 2), cal_id or "", effective_global_cal)
                seg_path = phrase_cache.get(key)
                if seg_path and seg_path.exists():
                    seg_files.append(seg_path)

            if expected_count == 0 or len(seg_files) < expected_count:
                first_err = next((phrase_errors[k] for k in phrase_errors if phrase_cache.get(k) is None), "")
                with tasks_lock:
                    branch_info["status"] = "error"
                    branch_info["error"] = first_err or f"缺少 {max(0, expected_count - len(seg_files))} 个短语音频片段"
                continue

            branch_filename = f"{task_id}_branch_{b_idx + 1}.wav"
            branch_out_path = OUTPUTS_DIR / branch_filename

            try:
                await asyncio.to_thread(_concat_wav_files_sync, seg_files, branch_out_path)
                with tasks_lock:
                    branch_info["status"] = "done"
                    branch_info["audio_url"] = f"/outputs/{branch_filename}"
            except Exception as e:
                print(f"[支路音频拼接异常] {e}")
                with tasks_lock:
                    branch_info["status"] = "error"
            await asyncio.sleep(0.02)
        with tasks_lock:
            if task.get("cancelled") or task.get("status") == "cancelled" or task_id not in TASKS_DB:
                _cleanup_task_artifacts(task_id, task)
                return
            done_count = sum(1 for b in task["branches"] if b.get("audio_url"))
            if done_count == len(task["branches"]) and done_count > 0:
                task["status"] = "completed"
                task["progress"] = 1.0
                task["step_desc"] = f"全部 {done_count} 条线路合成完成"
            elif done_count > 0:
                task["status"] = "completed"
                task["progress"] = 1.0
                fail_count = len(task["branches"]) - done_count
                task["step_desc"] = f"已完成 {done_count} 条，另有 {fail_count} 条因部分短语失败已跳过"
            else:
                first_err = next(iter(phrase_errors.values()), "")
                task["status"] = "error"
                task["error_code"] = "SYNTHESIS_FAILED"
                task["step_desc"] = first_err or "音频合成失败，未生成有效支路音频"
                task["error"] = first_err or "未能生成支路音频文件"
            task["elapsed"] = f"{time.time() - start_time:.2f}"
    except (TimeoutError, asyncio.TimeoutError):
        with tasks_lock:
            if not task.get("cancelled") and task.get("status") != "cancelled":
                task["status"] = "timeout"
                task["error_code"] = "TASK_TIMEOUT"
                task["code"] = "TASK_TIMEOUT"
                task["step_desc"] = "合成超时"
                task["error"] = "语音合成任务超时"
                task["elapsed"] = f"{time.time() - start_time:.2f}"
        _cleanup_task_artifacts(task_id, task)
    except Exception as e:
        import traceback
        traceback.print_exc()
        with tasks_lock:
            if not task.get("cancelled") and task.get("status") != "cancelled":
                task["status"] = "error"
                task["error_code"] = "SYNTHESIS_FAILED"
                task["step_desc"] = f"合成失败：{str(e)}"
                task["error"] = str(e)
                task["elapsed"] = f"{time.time() - start_time:.2f}"
        _cleanup_task_artifacts(task_id, task)

def _build_branches_zip_sync(branches: List[dict], zip_path: Path) -> int:
    outputs_root = OUTPUTS_DIR.resolve()
    written_count = 0
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zipf:
        for idx, b in enumerate(branches, 1):
            audio_url = b.get("audio_url")
            if audio_url and isinstance(audio_url, str):
                local_filename = audio_url[len("/outputs/"):] if audio_url.startswith("/outputs/") else audio_url
                file_path = (OUTPUTS_DIR / local_filename).resolve()
                if file_path.parent == outputs_root and file_path.is_file():
                    raw_labels = "-".join(str(lbl) for lbl in (b.get("path_labels") or [f"支路{idx}"]))
                    clean_labels = re.sub(r'[\\/:*?"<>|\r\n]+|\.\.+', "_", raw_labels).strip(" ._") or f"branch_{idx}"
                    clean_name = f"{idx:02d}_{clean_labels}.wav"
                    zipf.write(file_path, arcname=clean_name)
                    written_count += 1
    return written_count

@app.get("/api/graph/export-zip/{task_id}")
async def export_graph_zip(task_id: str, request: Request):
    request_id = _extract_request_id(request)
    auth_err = _check_task_voice_authorization(request, None, request_id)
    if auth_err is not None:
        return auth_err
    cleanup_expired_tasks()
    with tasks_lock:
        task = TASKS_DB.get(task_id)
        if not task:
            return _error_response(404, "TASK_NOT_FOUND", "任务不存在或已过期", request_id=request_id)
        if task.get("cancelled") or task.get("status") == "cancelled":
            return _error_response(404, "TASK_NOT_FOUND", "任务已取消，无法导出", request_id=request_id)
        task_snapshot = {"voice_id": task.get("voice_id"), "voice_ids": copy.deepcopy(task.get("voice_ids"))}
        branches = copy.deepcopy(task.get("branches", []))
    auth_err = _check_task_voice_authorization(request, task_snapshot, request_id)
    if auth_err is not None:
        return auth_err
    if not branches:
        return _error_response(400, "INVALID_REQUEST", "任务中没有可导出的音频支路", request_id=request_id)

    outputs_root = OUTPUTS_DIR.resolve()
    safe_task_id = re.sub(r"[^A-Za-z0-9._-]", "_", task_id)
    safe_task_id = re.sub(r"\.\.+", "_", safe_task_id).strip(".") or "task"
    zip_filename = f"branches_{safe_task_id}.zip"
    zip_path = (OUTPUTS_DIR / zip_filename).resolve()
    if zip_path.parent != outputs_root:
        return _error_response(400, "INVALID_REQUEST", "无效的任务导出路径", request_id=request_id)

    written_count = await asyncio.to_thread(_build_branches_zip_sync, branches, zip_path)
    if written_count == 0:
        if zip_path.exists():
            zip_path.unlink(missing_ok=True)
        return _error_response(400, "INVALID_REQUEST", "没有已生成的支路音频文件可供导出", request_id=request_id)

    return FileResponse(
        path=zip_path,
        filename=f"cgovoice_branches_{safe_task_id}.zip",
        media_type="application/zip",
    )

def _unlink_take_wav_if_valid(audio_filename: Any) -> None:
    if isinstance(audio_filename, str) and re.fullmatch(r"take_draft_[A-Za-z0-9]+\.wav", audio_filename):
        outputs_root = OUTPUTS_DIR.resolve()
        audio_target = (OUTPUTS_DIR / audio_filename).resolve()
        if audio_target.parent == outputs_root and audio_target.exists():
            audio_target.unlink(missing_ok=True)


def _load_mobile_drafts_unlocked() -> List[Dict[str, Any]]:
    if not MOBILE_DRAFTS_FILE.exists():
        return []
    try:
        data = json.loads(MOBILE_DRAFTS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_mobile_drafts_unlocked(drafts: List[Dict[str, Any]]) -> None:
    kept = drafts[:30]
    evicted = drafts[30:]
    tmp_path = MOBILE_DRAFTS_FILE.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(kept, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp_path.replace(MOBILE_DRAFTS_FILE)
    for item in evicted:
        _unlink_take_wav_if_valid(item.get("audio_filename"))


def _load_mobile_drafts() -> List[Dict[str, Any]]:
    with mobile_drafts_lock:
        return _load_mobile_drafts_unlocked()


class MobilePathDraftRequest(BaseModel):
    title: str = "移动端简易路径"
    nodes: List[Dict[str, Any]]
    edges: List[Dict[str, Any]] = []
    summary: str = ""


@app.get("/api/mobile/drafts")
async def list_mobile_drafts():
    return {"drafts": _load_mobile_drafts()}


@app.post("/api/mobile/drafts/path")
async def create_mobile_path_draft(req: MobilePathDraftRequest):
    if not req.nodes:
        raise HTTPException(status_code=400, detail="路径节点不能为空")
    draft_id = f"draft_{uuid.uuid4().hex[:8]}"
    clean_title = (req.title or "").strip() or "手机端快捷路径"
    clean_summary = (req.summary or "").strip()
    if not clean_summary:
        clean_summary = "".join(str(n.get("text", "")).strip() for n in req.nodes)
    item: Dict[str, Any] = {
        "id": draft_id,
        "type": "path",
        "title": clean_title,
        "summary": clean_summary,
        "nodes": req.nodes,
        "edges": req.edges,
        "created_at": int(time.time()),
    }
    with mobile_drafts_lock:
        drafts = _load_mobile_drafts_unlocked()
        drafts.insert(0, item)
        _save_mobile_drafts_unlocked(drafts)
    return {"status": "success", "draft": item}


@app.post("/api/mobile/drafts/take")
async def create_mobile_take_draft(
    title: str = Form("手机端录音"),
    transcript: str = Form(""),
    phrase_label: str = Form(""),
    audio_file: UploadFile = File(...),
):
    content = await _read_upload_limited(audio_file)
    if not content:
        raise HTTPException(status_code=400, detail="上传的录音文件为空")

    draft_id = f"draft_{uuid.uuid4().hex[:8]}"
    ext = _sanitize_audio_ext(audio_file.filename, ".wav")
    tmp_path = OUTPUTS_DIR / f".take_raw_{draft_id}{ext}"
    wav_filename = f"take_{draft_id}.wav"
    wav_path = OUTPUTS_DIR / wav_filename
    try:
        tmp_path.write_bytes(content)
        await asyncio.to_thread(_transcode_to_wav_sync, tmp_path, wav_path)
        if not wav_path.exists() or wav_path.stat().st_size == 0:
            raise HTTPException(status_code=500, detail="录音转码失败")
    except RuntimeError as e:
        raise HTTPException(status_code=422, detail=str(e))
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)

    item: Dict[str, Any] = {
        "id": draft_id,
        "type": "take",
        "title": (title or "").strip() or "手机端录音",
        "phrase_label": (phrase_label or "").strip(),
        "transcript": (transcript or "").strip(),
        "audio_url": f"/outputs/{wav_filename}",
        "audio_filename": wav_filename,
        "created_at": int(time.time()),
    }
    with mobile_drafts_lock:
        drafts = _load_mobile_drafts_unlocked()
        drafts.insert(0, item)
        _save_mobile_drafts_unlocked(drafts)
    return {"status": "success", "draft": item}


@app.delete("/api/mobile/drafts/{draft_id}")
async def delete_mobile_draft(draft_id: str):
    if not re.fullmatch(r"draft_[A-Za-z0-9]+", draft_id):
        raise HTTPException(status_code=400, detail="无效的草稿 ID")
    with mobile_drafts_lock:
        drafts = _load_mobile_drafts_unlocked()
        remaining = []
        removed = None
        for item in drafts:
            if item.get("id") == draft_id and removed is None:
                removed = item
            else:
                remaining.append(item)
        if removed is None:
            raise HTTPException(status_code=404, detail="草稿不存在")
        _unlink_take_wav_if_valid(removed.get("audio_filename"))
        _save_mobile_drafts_unlocked(remaining)
    return {"status": "success"}


# ==============================================================================
# 双引擎声线重配 (Zero-Shot VC) 与全站 TTS 语气停顿矫正 API
# ==============================================================================

def _build_vc_status_payload() -> Dict[str, Any]:
    cfg = get_vc_config()
    model_st = check_models_status()
    cb_info = model_st.get("chatterbox_vc", {})
    cb_runtime_ok, cb_missing = is_chatterbox_runtime_installed()
    seed_st = get_seed_vc_status(cfg)
    hw = detect_hardware()
    return {
        "hardware": hw,
        "config": cfg,
        "chatterbox": {
            "name": "Chatterbox-VC",
            "license": "MIT / Apache-2.0",
            "runtime_ready": cb_runtime_ok,
            "missing_packages": cb_missing,
            "model_ready": bool(cb_info.get("ready", False)),
            "ready": bool(cb_runtime_ok and cb_info.get("ready", False)),
            "approx_size": cb_info.get("approx_size", "1.0 GB"),
            "path": cb_info.get("path"),
        },
        "seed_vc": seed_st,
        "allowed_seed_vc_repos": sorted(ALLOWED_SEED_VC_REPOS),
    }


def _build_calibration_payload() -> Dict[str, Any]:
    cfg = get_vc_config()
    fn = cfg.get("global_audio_filename") or ""
    guide_url = f"/calibrations/{fn}" if fn else None
    mtime_ns = 0
    if fn:
        gp = CALIBRATIONS_DIR / fn
        try:
            if gp.is_file():
                mtime_ns = gp.stat().st_mtime_ns
        except OSError:
            mtime_ns = 0
    return {
        "global_enabled": bool(cfg.get("global_enabled", False) and fn),
        "global_audio_filename": fn,
        "global_audio_url": guide_url,
        "global_audio_mtime": mtime_ns,
        "global_prompt_text": cfg.get("global_prompt_text", ""),
        "global_audio_duration": cfg.get("global_audio_duration", 0.0),
        "vc_engine": cfg.get("vc_engine", "chatterbox"),
    }


@app.get("/api/vc/status")
async def get_vc_status():
    return await asyncio.to_thread(_build_vc_status_payload)


@app.post("/api/vc/config")
async def update_vc_config_api(payload: Dict[str, Any]):
    # 严禁通过普通配置接口篡改外挂目录与可执行路径（仅允许 /api/vc/plugins/seed-vc/configure 修改）
    cfg = update_vc_config(payload, allow_plugin_paths=False)
    return {"status": "success", "config": cfg, "vc_status": await asyncio.to_thread(_build_vc_status_payload)}


@app.post("/api/vc/chatterbox/setup")
async def start_chatterbox_setup(
    background_tasks: BackgroundTasks,
    mirror: Optional[str] = Form("https://hf-mirror.com"),
):
    global CHATTERBOX_SETUP_STATE
    clean_mirror = (mirror or "").strip().rstrip("/")
    if clean_mirror not in ALLOWED_MODEL_MIRRORS:
        raise HTTPException(status_code=400, detail="不支持该下载地址")

    with chatterbox_setup_lock:
        if CHATTERBOX_SETUP_STATE["status"] == "running":
            return {"status": "already_running", "message": "Chatterbox-VC 模型正在下载中，请稍候"}
        CHATTERBOX_SETUP_STATE = {"status": "running", "message": "正在准备下载 Chatterbox-VC 模型...", "progress": 5}

    def run_setup():
        global CHATTERBOX_SETUP_STATE

        def cb(msg, pct):
            with chatterbox_setup_lock:
                CHATTERBOX_SETUP_STATE["message"] = msg
                if pct >= 0:
                    CHATTERBOX_SETUP_STATE["progress"] = pct

        try:
            ok = download_chatterbox_vc_model(mirror=clean_mirror or None, progress_callback=cb, install_runtime=True)
            with chatterbox_setup_lock:
                if ok:
                    CHATTERBOX_SETUP_STATE = {"status": "success", "message": "Chatterbox-VC 模型已就绪", "progress": 100}
                else:
                    CHATTERBOX_SETUP_STATE["status"] = "failed"
        except Exception as e:
            with chatterbox_setup_lock:
                CHATTERBOX_SETUP_STATE = {"status": "failed", "message": f"下载失败：{e}", "progress": 0}

    background_tasks.add_task(run_setup)
    return {"status": "started", "message": "已开始下载 Chatterbox-VC 模型"}


@app.get("/api/vc/chatterbox/setup-progress")
async def get_chatterbox_setup_progress():
    with chatterbox_setup_lock:
        return dict(CHATTERBOX_SETUP_STATE)


@app.post("/api/vc/plugins/seed-vc/install")
async def start_seed_vc_install(
    background_tasks: BackgroundTasks,
    mirror: Optional[str] = Form("https://hf-mirror.com"),
    repo_url: Optional[str] = Form("https://github.com/Plachtaa/seed-vc.git"),
):
    global SEED_VC_INSTALL_STATE
    clean_mirror = (mirror or "").strip().rstrip("/")
    if clean_mirror not in ALLOWED_MODEL_MIRRORS:
        raise HTTPException(status_code=400, detail="不支持该下载地址")
    clean_repo = (repo_url or "").strip()
    if clean_repo not in ALLOWED_SEED_VC_REPOS:
        raise HTTPException(status_code=400, detail="不支持该下载地址，请选择内置的官方源或加速镜像")

    with seed_vc_install_lock:
        if SEED_VC_INSTALL_STATE["status"] == "running":
            return {"status": "already_running", "message": "Seed-VC 插件正在安装中，请稍候"}
        SEED_VC_INSTALL_STATE = {"status": "running", "message": "正在准备安装 Seed-VC 插件...", "progress": 5}

    def run_install():
        global SEED_VC_INSTALL_STATE

        def cb(msg, pct):
            with seed_vc_install_lock:
                SEED_VC_INSTALL_STATE["message"] = msg
                if pct >= 0:
                    SEED_VC_INSTALL_STATE["progress"] = pct

        try:
            st = install_seed_vc_plugin(mirror=clean_mirror, repo_url=clean_repo, progress_cb=cb)
            update_vc_config({
                "seed_vc_plugin_dir": st["plugin_dir"],
                "seed_vc_python": st["python_path"],
            }, allow_plugin_paths=True)
            with seed_vc_install_lock:
                SEED_VC_INSTALL_STATE = {
                    "status": "success",
                    "message": "Seed-VC 插件安装完成",
                    "progress": 100,
                }
        except Exception as e:
            with seed_vc_install_lock:
                SEED_VC_INSTALL_STATE = {
                    "status": "failed",
                    "message": f"安装失败：{e}",
                    "progress": 0,
                }

    background_tasks.add_task(run_install)
    return {"status": "started", "message": "已开始安装 Seed-VC 插件"}


@app.get("/api/vc/plugins/seed-vc/install-progress")
async def get_seed_vc_install_progress():
    with seed_vc_install_lock:
        return dict(SEED_VC_INSTALL_STATE)


class SeedVCConfigureRequest(BaseModel):
    plugin_dir: str = ""
    python_path: str = ""


@app.post("/api/vc/plugins/seed-vc/configure")
async def configure_seed_vc_plugin(req: SeedVCConfigureRequest):
    clean_dir = req.plugin_dir.strip()
    clean_py = req.python_path.strip()
    probe = get_seed_vc_status({"seed_vc_plugin_dir": clean_dir, "seed_vc_python": clean_py})
    if clean_dir and not probe["installed"]:
        raise HTTPException(
            status_code=400,
            detail="该目录不是有效的 Seed-VC 插件目录（缺少主程序文件）",
        )
    if clean_py:
        py_path = Path(clean_py).expanduser()
        if not is_valid_python_executable(py_path, verify_version=True):
            raise HTTPException(
                status_code=400,
                detail="指定的 Python 路径无效，请选择可用的 Python 3 可执行文件",
            )
    cfg = update_vc_config({
        "seed_vc_plugin_dir": clean_dir,
        "seed_vc_python": clean_py,
    }, allow_plugin_paths=True)
    return {"status": "success", "config": cfg, "seed_vc": probe}


@app.post("/api/vc/convert")
async def convert_voice_endpoint(
    background_tasks: BackgroundTasks,
    source_audio: Optional[UploadFile] = File(None),
    mobile_draft_id: Optional[str] = Form(None),
    target_voice_id: Optional[str] = Form(None),
    target_audio: Optional[UploadFile] = File(None),
    save_target_as_voice: bool = Form(False),
    target_voice_name: Optional[str] = Form(""),
    engine: Optional[str] = Form(None),
    chatterbox_steps: Optional[int] = Form(None),
    chatterbox_chunk_sec: Optional[float] = Form(None),
    seed_vc_mode: Optional[str] = Form(None),
    seed_vc_steps: Optional[int] = Form(None),
    seed_vc_length_adjust: Optional[float] = Form(None),
    seed_vc_intelligibility_cfg: Optional[float] = Form(None),
    seed_vc_similarity_cfg: Optional[float] = Form(None),
    seed_vc_convert_style: Optional[bool] = Form(None),
    seed_vc_f0_condition: Optional[bool] = Form(None),
    seed_vc_auto_f0_adjust: Optional[bool] = Form(None),
    seed_vc_semi_tone_shift: Optional[int] = Form(None),
):
    if source_audio is None and not (mobile_draft_id and mobile_draft_id.strip()):
        raise HTTPException(status_code=400, detail="请先上传、录制或选择一段源音频")

    if target_audio is None and not (target_voice_id and target_voice_id.strip()):
        raise HTTPException(status_code=400, detail="请先选择目标音色，或上传一段参考音频")

    task_id = f"vc_{uuid.uuid4().hex[:8]}"
    src_raw_path: Optional[Path] = None
    src_wav_path = OUTPUTS_DIR / f"{task_id}_src.wav"
    tgt_raw_path: Optional[Path] = None
    tgt_wav_path: Optional[Path] = None
    cleanup_tgt_after = False
    target_label = "目标音色"

    try:
        # 1. 处理源音频（流式写盘，支持任意长度音频）
        if source_audio is not None:
            ext = _sanitize_audio_ext(source_audio.filename, ".wav")
            src_raw_path = OUTPUTS_DIR / f".{task_id}_src_raw{ext}"
            size = await _save_upload_streamed(source_audio, src_raw_path, MAX_VC_AUDIO_UPLOAD_BYTES)
            if size == 0:
                raise HTTPException(status_code=400, detail="源音频文件为空")
            await asyncio.to_thread(_transcode_to_wav_sync, src_raw_path, src_wav_path)
        else:
            draft_wav = _find_mobile_draft_wav(mobile_draft_id or "")
            if draft_wav is None:
                raise HTTPException(status_code=404, detail="找不到对应的手机端录音文件")
            shutil.copy2(draft_wav, src_wav_path)

        # 2. 处理目标音色
        saved_voice_meta = None
        if target_audio is not None:
            ext = _sanitize_audio_ext(target_audio.filename, ".wav")
            tgt_raw_path = OUTPUTS_DIR / f".{task_id}_tgt_raw{ext}"
            size = await _save_upload_streamed(target_audio, tgt_raw_path, MAX_AUDIO_UPLOAD_BYTES)
            if size == 0:
                raise HTTPException(status_code=400, detail="目标参考音频为空")
            tgt_wav_path = OUTPUTS_DIR / f".{task_id}_tgt.wav"
            await asyncio.to_thread(_transcode_to_wav_sync, tgt_raw_path, tgt_wav_path)
            cleanup_tgt_after = True
            target_label = (target_voice_name or "").strip() or (target_audio.filename or "临时参考音色")

            if save_target_as_voice:
                v_name = (target_voice_name or "").strip() or f"换声参考_{uuid.uuid4().hex[:4]}"
                try:
                    prompt_guess = await asyncio.to_thread(_transcribe_file_sync, tgt_wav_path)
                except Exception:
                    prompt_guess = ""
                saved_voice_meta = voice_mgr.add_custom_voice(
                    name=v_name,
                    prompt_text=prompt_guess or " ",
                    audio_file_path=tgt_wav_path,
                )
        else:
            voice = voice_mgr.get_by_id((target_voice_id or "").strip())
            if not voice:
                raise HTTPException(status_code=400, detail="未找到所选的目标音色")
            tgt_wav_path = VOICES_DIR / voice["audio_filename"]
            if not tgt_wav_path.is_file():
                raise HTTPException(status_code=400, detail="目标音色参考音频文件缺失")
            target_label = voice["name"]
    except HTTPException:
        src_wav_path.unlink(missing_ok=True)
        if tgt_wav_path and cleanup_tgt_after:
            tgt_wav_path.unlink(missing_ok=True)
        raise
    except RuntimeError as e:
        src_wav_path.unlink(missing_ok=True)
        if tgt_wav_path and cleanup_tgt_after:
            tgt_wav_path.unlink(missing_ok=True)
        raise HTTPException(status_code=422, detail=str(e))
    finally:
        if src_raw_path and src_raw_path.exists():
            src_raw_path.unlink(missing_ok=True)
        if tgt_raw_path and tgt_raw_path.exists():
            tgt_raw_path.unlink(missing_ok=True)

    # 3. 汇总引擎覆盖参数
    cfg_override: Dict[str, Any] = {}
    if engine in ("chatterbox", "seed-vc"):
        cfg_override["vc_engine"] = engine
    if chatterbox_steps is not None:
        cfg_override["chatterbox_steps"] = max(4, min(30, int(chatterbox_steps)))
    if chatterbox_chunk_sec is not None:
        cfg_override["chatterbox_chunk_sec"] = max(10.0, min(28.0, float(chatterbox_chunk_sec)))
    if seed_vc_mode in ("v2", "v1_f0"):
        cfg_override["seed_vc_mode"] = seed_vc_mode
    if seed_vc_steps is not None:
        cfg_override["seed_vc_steps"] = max(4, min(60, int(seed_vc_steps)))
    if seed_vc_length_adjust is not None:
        cfg_override["seed_vc_length_adjust"] = max(0.5, min(2.0, float(seed_vc_length_adjust)))
    if seed_vc_intelligibility_cfg is not None:
        cfg_override["seed_vc_intelligibility_cfg"] = max(0.0, min(2.0, float(seed_vc_intelligibility_cfg)))
    if seed_vc_similarity_cfg is not None:
        cfg_override["seed_vc_similarity_cfg"] = max(0.0, min(2.0, float(seed_vc_similarity_cfg)))
    if seed_vc_convert_style is not None:
        cfg_override["seed_vc_convert_style"] = bool(seed_vc_convert_style)
    if seed_vc_f0_condition is not None:
        cfg_override["seed_vc_f0_condition"] = bool(seed_vc_f0_condition)
    if seed_vc_auto_f0_adjust is not None:
        cfg_override["seed_vc_auto_f0_adjust"] = bool(seed_vc_auto_f0_adjust)
    if seed_vc_semi_tone_shift is not None:
        cfg_override["seed_vc_semi_tone_shift"] = max(-24, min(24, int(seed_vc_semi_tone_shift)))

    chosen_engine = cfg_override.get("vc_engine") or get_vc_config().get("vc_engine", "chatterbox")
    src_duration = await asyncio.to_thread(_get_audio_duration_sec, src_wav_path)

    _prune_tasks_db()
    background_tasks.add_task(_maybe_prune_old_outputs)
    TASKS_DB[task_id] = {
        "task_id": task_id,
        "type": "vc",
        "engine": chosen_engine,
        "target_name": target_label,
        "status": "processing",
        "progress": 0.05,
        "step_desc": "正在准备转换声线...",
        "source_audio_url": f"/outputs/{src_wav_path.name}",
        "audio_url": None,
        "duration": src_duration,
        "chunks": 1,
        "elapsed": 0.0,
        "start_time": time.time(),
        "saved_voice": saved_voice_meta,
    }

    background_tasks.add_task(
        _process_vc_task_background,
        task_id=task_id,
        src_wav=src_wav_path,
        tgt_wav=tgt_wav_path,
        chosen_engine=chosen_engine,
        cfg_override=cfg_override,
        cleanup_tgt=cleanup_tgt_after,
    )
    return {
        "task_id": task_id,
        "engine": chosen_engine,
        "source_audio_url": f"/outputs/{src_wav_path.name}",
        "source_duration": src_duration,
        "saved_voice": saved_voice_meta,
    }


async def _process_vc_task_background(
    task_id: str,
    src_wav: Path,
    tgt_wav: Path,
    chosen_engine: str,
    cfg_override: Dict[str, Any],
    cleanup_tgt: bool = False,
):
    task = TASKS_DB[task_id]
    out_filename = f"{task_id}_converted.wav"
    out_path = OUTPUTS_DIR / out_filename

    def progress_cb(msg: str, pct: int):
        task["step_desc"] = msg
        if pct >= 0:
            task["progress"] = max(0.0, min(1.0, pct / 100.0))

    try:
        result = await asyncio.to_thread(
            _run_vc_locked,
            source_wav=src_wav,
            target_wav=tgt_wav,
            output_wav=out_path,
            engine=chosen_engine,
            config_override=cfg_override,
            progress_cb=progress_cb,
        )
        task["status"] = "completed"
        task["progress"] = 1.0
        task["audio_url"] = f"/outputs/{out_filename}"
        task["duration"] = result.get("duration", task["duration"])
        task["chunks"] = result.get("chunks", 1)
        task["device"] = result.get("device", "")
        _chunks = result.get("chunks", 1)
        _dur = result.get("duration", 0)
        task["step_desc"] = f"转换完成（共 {_chunks} 段，时长 {_dur} 秒）" if _chunks > 1 else f"转换完成（时长 {_dur} 秒）"
        task["elapsed"] = f"{time.time() - task['start_time']:.2f}"
    except Exception as e:
        import traceback
        traceback.print_exc()
        task["status"] = "error"
        task["error"] = str(e)
        task["step_desc"] = f"转换失败：{e}"
        task["elapsed"] = f"{time.time() - task['start_time']:.2f}"
    finally:
        if cleanup_tgt and tgt_wav.exists():
            tgt_wav.unlink(missing_ok=True)


@app.get("/api/calibration/config")
async def get_calibration_config_api():
    return _build_calibration_payload()


@app.post("/api/calibration/global")
async def upload_global_calibration(
    audio_file: Optional[UploadFile] = File(None),
    mobile_draft_id: Optional[str] = Form(None),
    output_task_id: Optional[str] = Form(None),
    prompt_text: str = Form(""),
    enabled: bool = Form(True),
):
    tmp_raw: Optional[Path] = None
    tmp_wav = CALIBRATIONS_DIR / f".global_tmp_{uuid.uuid4().hex[:8]}.wav"
    CALIBRATIONS_DIR.mkdir(parents=True, exist_ok=True)
    try:
        if audio_file is not None:
            ext = _sanitize_audio_ext(audio_file.filename, ".wav")
            tmp_raw = CALIBRATIONS_DIR / f".global_raw_{uuid.uuid4().hex[:8]}{ext}"
            size = await _save_upload_streamed(audio_file, tmp_raw, MAX_AUDIO_UPLOAD_BYTES)
            if size == 0:
                raise HTTPException(status_code=400, detail="示范音频不能为空")
            await asyncio.to_thread(_transcode_to_wav_sync, tmp_raw, tmp_wav)
        elif mobile_draft_id and mobile_draft_id.strip():
            draft_wav = _find_mobile_draft_wav(mobile_draft_id)
            if draft_wav is None:
                raise HTTPException(status_code=404, detail="找不到对应的手机端录音")
            shutil.copy2(draft_wav, tmp_wav)
        elif output_task_id and output_task_id.strip():
            tid = output_task_id.strip()
            t = TASKS_DB.get(tid)
            src_url = (t or {}).get("source_audio_url") or ""
            if not src_url.startswith("/outputs/"):
                raise HTTPException(status_code=404, detail="找不到该任务的原始音频")
            fn = src_url.replace("/outputs/", "", 1)
            if ".." in fn or "/" in fn:
                raise HTTPException(status_code=400, detail="无效的源音频文件名")
            src_file = (OUTPUTS_DIR / fn).resolve()
            if src_file.parent != OUTPUTS_DIR.resolve() or not src_file.is_file():
                raise HTTPException(status_code=404, detail="源音频文件不存在")
            shutil.copy2(src_file, tmp_wav)
        else:
            raise HTTPException(status_code=400, detail="请录制或上传全局语气示范音频")

        clean_prompt = prompt_text.strip()
        if not clean_prompt:
            try:
                clean_prompt = await asyncio.to_thread(_transcribe_file_sync, tmp_wav)
            except Exception:
                clean_prompt = ""

        duration = await asyncio.to_thread(_get_audio_duration_sec, tmp_wav)
        save_global_calibration_audio(
            wav_path=tmp_wav,
            prompt_text=clean_prompt,
            duration=duration,
            enabled=enabled,
        )
        return {"status": "success", "calibration": _build_calibration_payload()}
    except HTTPException:
        raise
    except RuntimeError as e:
        raise HTTPException(status_code=422, detail=str(e))
    finally:
        if tmp_raw and tmp_raw.exists():
            tmp_raw.unlink(missing_ok=True)
        if tmp_wav.exists():
            tmp_wav.unlink(missing_ok=True)


class CalibrationToggleRequest(BaseModel):
    enabled: bool


@app.post("/api/calibration/global/toggle")
async def toggle_global_calibration(req: CalibrationToggleRequest):
    cfg = get_vc_config()
    if req.enabled and not cfg.get("global_audio_filename"):
        raise HTTPException(status_code=400, detail="请先录制或上传一段全局示范音频")
    update_vc_config({"global_enabled": bool(req.enabled)})
    return {"status": "success", "calibration": _build_calibration_payload()}


@app.delete("/api/calibration/global")
async def remove_global_calibration():
    clear_global_calibration()
    return {"status": "success", "calibration": _build_calibration_payload()}


class CalibrationCompareRequest(BaseModel):
    text: str
    voice_id: Optional[str] = None
    speed: float = Field(default=1.0, ge=0.3, le=2.5)


@app.post("/api/calibration/compare")
async def compare_calibration_effect(req: CalibrationCompareRequest):
    clean_text = req.text.strip()
    if not clean_text:
        raise HTTPException(status_code=400, detail="请输入用于对比试听的文本")
    guide_wav = resolve_calibration_wav(GLOBAL_GUIDE_ID)
    if guide_wav is None or not guide_wav.is_file():
        raise HTTPException(status_code=400, detail="请先上传全局示范音频，再进行对比试听")

    voice = voice_mgr.get_by_id(req.voice_id) if req.voice_id else None
    if not voice:
        all_v = voice_mgr.get_all()
        voice = all_v[0] if all_v else None
    if not voice:
        raise HTTPException(status_code=400, detail="未找到可用音色")

    ref_audio = VOICES_DIR / voice["audio_filename"]
    prompt_text = voice["prompt_text"]

    cmp_id = uuid.uuid4().hex[:8]
    raw_name = f"cmp_raw_{cmp_id}.wav"
    cal_name = f"cmp_cal_{cmp_id}.wav"
    raw_path = OUTPUTS_DIR / raw_name
    cal_path = OUTPUTS_DIR / cal_name

    ok_raw, _, err_raw = await asyncio.to_thread(
        synthesize_sentence_with_calibration,
        ref_audio=ref_audio,
        prompt_text=prompt_text,
        text=clean_text,
        output_path=raw_path,
        speed=req.speed,
        use_global_calibration=False,
    )
    ok_cal, _, err_cal = await asyncio.to_thread(
        synthesize_sentence_with_calibration,
        ref_audio=ref_audio,
        prompt_text=prompt_text,
        text=clean_text,
        output_path=cal_path,
        speed=req.speed,
        use_global_calibration=True,
    )
    if not ok_raw or not ok_cal:
        detail = err_cal or err_raw or "对比试听生成失败，请检查模型是否已下载就绪"
        raise HTTPException(status_code=500, detail=detail)

    await asyncio.to_thread(optimize_phrase_segment_audio, raw_path, clean_text, True)
    await asyncio.to_thread(optimize_phrase_segment_audio, cal_path, clean_text, False)
    return {
        "status": "success",
        "raw_audio_url": f"/outputs/{raw_name}",
        "calibrated_audio_url": f"/outputs/{cal_name}",
    }


@app.post("/api/calibration/node")
async def upload_node_calibration(
    audio_file: Optional[UploadFile] = File(None),
    mobile_draft_id: Optional[str] = Form(None),
    label: str = Form(""),
    prompt_text: str = Form(""),
    auto_transcribe: bool = Form(False),
):
    tmp_raw: Optional[Path] = None
    tmp_wav = CALIBRATIONS_DIR / f".node_tmp_{uuid.uuid4().hex[:8]}.wav"
    CALIBRATIONS_DIR.mkdir(parents=True, exist_ok=True)
    try:
        if audio_file is not None:
            ext = _sanitize_audio_ext(audio_file.filename, ".wav")
            tmp_raw = CALIBRATIONS_DIR / f".node_raw_{uuid.uuid4().hex[:8]}{ext}"
            size = await _save_upload_streamed(audio_file, tmp_raw, MAX_AUDIO_UPLOAD_BYTES)
            if size == 0:
                raise HTTPException(status_code=400, detail="矫正录音不能为空")
            await asyncio.to_thread(_transcode_to_wav_sync, tmp_raw, tmp_wav)
        elif mobile_draft_id and mobile_draft_id.strip():
            draft_wav = _find_mobile_draft_wav(mobile_draft_id)
            if draft_wav is None:
                raise HTTPException(status_code=404, detail="找不到对应的手机端录音")
            shutil.copy2(draft_wav, tmp_wav)
        else:
            raise HTTPException(status_code=400, detail="请先录制或上传矫正录音")

        final_prompt_text = (prompt_text or "").strip()
        if not final_prompt_text and auto_transcribe:
            try:
                final_prompt_text = (await asyncio.to_thread(_transcribe_file_sync, tmp_wav) or "").strip()
            except Exception as e:
                print(f"[CGo Voice · 节点实录自动转写失败] {e}")
                final_prompt_text = ""

        duration = await asyncio.to_thread(_get_audio_duration_sec, tmp_wav)
        meta = save_node_calibration_audio(tmp_wav, label=label, duration=duration)
        return {"status": "success", **meta, "prompt_text": final_prompt_text}
    except HTTPException:
        raise
    except RuntimeError as e:
        raise HTTPException(status_code=422, detail=str(e))
    finally:
        if tmp_raw and tmp_raw.exists():
            tmp_raw.unlink(missing_ok=True)
        if tmp_wav.exists():
            tmp_wav.unlink(missing_ok=True)


@app.delete("/api/calibration/node/{cal_id}")
async def remove_node_calibration(cal_id: str):
    if not re.fullmatch(r"node_cal_[A-Za-z0-9]+", cal_id):
        raise HTTPException(status_code=400, detail="矫正录音标识无效")
    delete_node_calibration_audio(cal_id)
    return {"status": "success"}


# ── Map 3.0 Storyboard Sync Bridge & Bounded Job Tracker HTTP API ───────────

class V3StoryboardPlanRequest(BaseModel):
    keyframes: List[Dict[str, Any]]
    voice_id: str
    language_mode: str = "bilingual"
    default_cue_duration_ms: int = 2800


class V3StoryboardJobCreateRequest(BaseModel):
    keyframes: Optional[List[Dict[str, Any]]] = None
    voice_id: Optional[str] = None
    plan: Optional[Dict[str, Any]] = None
    language_mode: str = "bilingual"
    default_cue_duration_ms: int = 2800
    ttl_seconds: Optional[float] = None
    execute: bool = False


def _resolve_storyboard_voice(voice_id: Optional[str]) -> Optional[dict]:
    cleaned = str(voice_id or "").strip()
    if not cleaned:
        return None
    try:
        return voice_mgr.get_by_id(cleaned)
    except Exception:
        return None


def _format_storyboard_job(job: Dict[str, Any], request_id: str) -> Dict[str, Any]:
    return {
        **job,
        "jobId": job.get("job_id"),
        "request_id": request_id,
        "requestId": request_id,
    }


def _run_v3_storyboard_job(job_id: str) -> None:
    try:
        with v3_storyboard_lock:
            job = V3_STORYBOARD_TRACKER.get_job(job_id)
            if job is None or job.get("status") != JOB_STATUS_QUEUED:
                return
            V3_STORYBOARD_TRACKER.transition_job(job_id, JOB_STATUS_RUNNING)
            plan = job.get("plan") if isinstance(job.get("plan"), dict) else {}
            raw_cues = job.get("cues") if isinstance(job.get("cues"), list) else plan.get("cues")
            cues = [c for c in raw_cues if isinstance(c, dict)] if isinstance(raw_cues, list) else []
            voice_id = str(job.get("voice_id") or plan.get("voice_id") or "").strip()

        voice = _resolve_storyboard_voice(voice_id)
        if not voice:
            with v3_storyboard_lock:
                cur = V3_STORYBOARD_TRACKER.get_job(job_id)
                if cur and cur.get("status") == JOB_STATUS_RUNNING:
                    V3_STORYBOARD_TRACKER.transition_job(
                        job_id,
                        JOB_STATUS_FAILED,
                        error=f"VOICE_NOT_FOUND: {voice_id}",
                    )
            return

        if not _are_models_ready():
            with v3_storyboard_lock:
                cur = V3_STORYBOARD_TRACKER.get_job(job_id)
                if cur and cur.get("status") == JOB_STATUS_RUNNING:
                    V3_STORYBOARD_TRACKER.transition_job(
                        job_id,
                        JOB_STATUS_FAILED,
                        error="MODEL_NOT_READY",
                    )
            return

        artifacts: List[Dict[str, Any]] = []
        for idx, cue in enumerate(cues):
            with v3_storyboard_lock:
                cur = V3_STORYBOARD_TRACKER.get_job(job_id)
                if cur is None or cur.get("status") != JOB_STATUS_RUNNING:
                    return
            text = str(
                cue.get("zh_text")
                or cue.get("en_text")
                or cue.get("zh")
                or cue.get("en")
                or ""
            ).strip()
            if not text:
                continue
            artifacts.append(
                {
                    "cue_index": idx,
                    "station_urn": cue.get("station_urn"),
                    "text": text,
                    "voice_id": voice_id,
                    "start_ms": cue.get("start_ms"),
                    "end_ms": cue.get("end_ms"),
                    "status": "scheduled",
                }
            )

        with v3_storyboard_lock:
            cur = V3_STORYBOARD_TRACKER.get_job(job_id)
            if cur and cur.get("status") == JOB_STATUS_RUNNING:
                V3_STORYBOARD_TRACKER.transition_job(job_id, JOB_STATUS_COMPLETED, artifacts=artifacts)
    except Exception as exc:
        with v3_storyboard_lock:
            cur = V3_STORYBOARD_TRACKER.get_job(job_id)
            if cur and cur.get("status") in (JOB_STATUS_QUEUED, JOB_STATUS_RUNNING):
                try:
                    V3_STORYBOARD_TRACKER.transition_job(job_id, JOB_STATUS_FAILED, error=str(exc))
                except ValueError:
                    pass


@app.post("/api/v3/storyboard/plan")
async def create_v3_storyboard_plan(req: V3StoryboardPlanRequest, request: Request):
    request_id = _extract_request_id(request)
    auth_err = _check_task_voice_authorization(request, None, request_id)
    if auth_err is not None:
        return auth_err
    voice_obj = _resolve_storyboard_voice(req.voice_id)
    v_allowed, v_reason = check_voice_authorization(request, req.voice_id, voice_obj)
    if not v_allowed:
        return _error_response(403, "VOICE_UNAUTHORIZED", v_reason or "音色访问未授权", request_id=request_id)
    try:
        plan = build_voice_storyboard_plan(
            req.keyframes,
            req.voice_id,
            models_ready=_are_models_ready(),
            language_mode=req.language_mode,
            default_cue_duration_ms=req.default_cue_duration_ms,
        )
    except ValueError as exc:
        return _error_response(400, "INVALID_REQUEST", str(exc), request_id=request_id)
    return JSONResponse(
        status_code=200,
        content={**plan, "request_id": request_id, "requestId": request_id},
        headers={"X-Request-Id": request_id},
    )


@app.post("/api/v3/storyboard/jobs")
async def create_v3_storyboard_job(req: V3StoryboardJobCreateRequest, request: Request):
    request_id = _extract_request_id(request)
    auth_err = _check_task_voice_authorization(request, None, request_id)
    if auth_err is not None:
        return auth_err
    effective_ttl, ttl_err = _validate_ttl_seconds(req.ttl_seconds, request_id)
    if ttl_err is not None:
        return ttl_err

    if req.plan is not None:
        if not isinstance(req.plan, dict) or not str(req.plan.get("idempotency_key") or "").strip():
            return _error_response(400, "INVALID_REQUEST", "plan 缺少有效的 idempotency_key", request_id=request_id)
        plan_voice_id = str(req.plan.get("voice_id") or req.voice_id or "").strip()
        if not plan_voice_id:
            return _error_response(400, "INVALID_REQUEST", "plan 缺少有效的 voice_id", request_id=request_id)
        plan_cues = req.plan.get("cues")
        if plan_cues is not None and (not isinstance(plan_cues, list) or any(not isinstance(c, dict) for c in plan_cues)):
            return _error_response(400, "INVALID_REQUEST", "plan.cues 必须是对象数组", request_id=request_id)
        models_ready = _are_models_ready()
        plan = {**req.plan, "voice_id": plan_voice_id}
        if not models_ready:
            plan["status"] = "OFFLINE_MODEL_NOT_READY"
            plan["synthesis_ready"] = False
    else:
        if not req.keyframes or not req.voice_id:
            return _error_response(400, "INVALID_REQUEST", "必须提供 plan，或同时提供 keyframes 和 voice_id", request_id=request_id)
        try:
            plan = build_voice_storyboard_plan(
                req.keyframes,
                req.voice_id,
                models_ready=_are_models_ready(),
                language_mode=req.language_mode,
                default_cue_duration_ms=req.default_cue_duration_ms,
            )
        except ValueError as exc:
            return _error_response(400, "INVALID_REQUEST", str(exc), request_id=request_id)

    plan_vid = plan.get("voice_id")
    voice_obj = _resolve_storyboard_voice(plan_vid)
    v_allowed, v_reason = check_voice_authorization(request, plan_vid, voice_obj)
    if not v_allowed:
        return _error_response(403, "VOICE_UNAUTHORIZED", v_reason or "音色访问未授权", request_id=request_id)

    try:
        with v3_storyboard_lock:
            V3_STORYBOARD_TRACKER.expire_jobs()
            job = V3_STORYBOARD_TRACKER.create_job(plan, ttl_seconds=effective_ttl)
    except ValueError as exc:
        return _error_response(400, "INVALID_REQUEST", str(exc), request_id=request_id)

    if job.get("deduplicated"):
        existing_vid = str(job.get("voice_id") or "").strip()
        if existing_vid and existing_vid != str(plan_vid or "").strip():
            return _error_response(409, "IDEMPOTENCY_CONFLICT", "idempotency_key 已被其他音色任务占用", request_id=request_id)
        existing_voice_obj = _resolve_storyboard_voice(existing_vid)
        ev_allowed, ev_reason = check_voice_authorization(request, existing_vid, existing_voice_obj)
        if not ev_allowed:
            return _error_response(403, "VOICE_UNAUTHORIZED", ev_reason or "音色访问未授权", request_id=request_id)

    if req.execute and job.get("status") == JOB_STATUS_QUEUED and not job.get("deduplicated"):
        threading.Thread(
            target=_run_v3_storyboard_job,
            args=(job["job_id"],),
            daemon=True,
        ).start()

    headers = {"X-Request-Id": request_id}
    status_code = 201
    if job.get("deduplicated"):
        status_code = 200
        headers["X-Idempotency-Replay"] = "true"
    return JSONResponse(
        status_code=status_code,
        content=_format_storyboard_job(job, request_id),
        headers=headers,
    )


@app.get("/api/v3/storyboard/jobs")
async def list_v3_storyboard_jobs(request: Request):
    request_id = _extract_request_id(request)
    auth_err = _check_task_voice_authorization(request, None, request_id)
    if auth_err is not None:
        return auth_err
    with v3_storyboard_lock:
        V3_STORYBOARD_TRACKER.expire_jobs()
        raw_jobs = V3_STORYBOARD_TRACKER.list_jobs()
    jobs = []
    voice_cache: Dict[str, Any] = {}
    for job in raw_jobs:
        vid = job.get("voice_id")
        if vid not in voice_cache:
            voice_cache[vid] = _resolve_storyboard_voice(vid)
        v_allowed, _ = check_voice_authorization(request, vid, voice_cache[vid])
        if v_allowed:
            jobs.append({**job, "jobId": job.get("job_id")})
    return JSONResponse(
        status_code=200,
        content={"jobs": jobs, "count": len(jobs), "request_id": request_id, "requestId": request_id},
        headers={"X-Request-Id": request_id},
    )


@app.get("/api/v3/storyboard/jobs/{job_id}")
async def get_v3_storyboard_job(job_id: str, request: Request):
    request_id = _extract_request_id(request)
    auth_err = _check_task_voice_authorization(request, None, request_id)
    if auth_err is not None:
        return auth_err
    with v3_storyboard_lock:
        V3_STORYBOARD_TRACKER.expire_jobs()
        job = V3_STORYBOARD_TRACKER.get_job(job_id)
    if job is None:
        return _error_response(404, "JOB_NOT_FOUND", "故事板任务不存在或已过期", request_id=request_id)
    vid = job.get("voice_id")
    v_allowed, v_reason = check_voice_authorization(request, vid, _resolve_storyboard_voice(vid))
    if not v_allowed:
        return _error_response(403, "VOICE_UNAUTHORIZED", v_reason or "音色访问未授权", request_id=request_id)
    return JSONResponse(
        status_code=200,
        content=_format_storyboard_job(job, request_id),
        headers={"X-Request-Id": request_id},
    )


@app.delete("/api/v3/storyboard/jobs/{job_id}")
async def cancel_v3_storyboard_job(job_id: str, request: Request, reason: str = "user_requested"):
    request_id = _extract_request_id(request)
    auth_err = _check_task_voice_authorization(request, None, request_id)
    if auth_err is not None:
        return auth_err
    with v3_storyboard_lock:
        V3_STORYBOARD_TRACKER.expire_jobs()
        job = V3_STORYBOARD_TRACKER.get_job(job_id)
        if job is None:
            return _error_response(404, "JOB_NOT_FOUND", "故事板任务不存在或已过期", request_id=request_id)
        vid = job.get("voice_id")
        v_allowed, v_reason = check_voice_authorization(request, vid, _resolve_storyboard_voice(vid))
        if not v_allowed:
            return _error_response(403, "VOICE_UNAUTHORIZED", v_reason or "音色访问未授权", request_id=request_id)
        try:
            cancelled = V3_STORYBOARD_TRACKER.cancel_job(job_id, reason=reason)
        except ValueError as exc:
            return _error_response(409, "INVALID_JOB_STATE", str(exc), request_id=request_id)
    return JSONResponse(
        status_code=200,
        content=_format_storyboard_job(cancelled, request_id),
        headers={"X-Request-Id": request_id},
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="CGo Voice - CGo 播音工厂服务")
    parser.add_argument("--host", default="127.0.0.1", help="监听主机地址 (默认 127.0.0.1)")
    parser.add_argument("--port", type=int, default=7860, help="监听端口 (默认 7860)")
    parser.add_argument("--lan", action="store_true", help="开启局域网监听 (等同于 --host 0.0.0.0，供手机平板访问)")
    parser.add_argument("--token", default="", help="可选的写/删接口访问口令 (也可通过环境变量 CGOVOICE_TOKEN 设置)")
    args = parser.parse_args()

    lan_env = os.environ.get("CGOVOICE_LAN", "").strip().lower() in ("1", "true", "yes")
    effective_host = "0.0.0.0" if (args.lan or lan_env) else args.host
    effective_token = (args.token or os.environ.get("CGOVOICE_TOKEN", "")).strip()
    SERVER_RUNTIME["host"] = effective_host
    SERVER_RUNTIME["port"] = args.port
    SERVER_RUNTIME["token"] = effective_token

    print("==================================================")
    print(f"  CGo Voice (CGo 播音工厂) 启动在: http://{effective_host}:{args.port}")
    if effective_token:
        print("  [安全保护] 已启用写/删接口访问口令 (X-CGo-Token)")
    if effective_host in ("0.0.0.0", "::"):
        for ip in _detect_lan_ipv4s():
            print(f"  [局域网/移动端访问] http://{ip}:{args.port}")
    print("==================================================")
    uvicorn.run(app, host=effective_host, port=args.port, log_level="info")
