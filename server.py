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
import wave
import time
import json
import uuid
import shutil
import hashlib
import zipfile
import asyncio
import threading
import subprocess
import functools
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, List, Any, Dict, Callable, Tuple
import numpy as np

tts_engine_lock = threading.Lock()
tasks_lock = threading.RLock()

from fastapi import FastAPI, Request, UploadFile, File, Form, HTTPException, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field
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
                ffmpeg_bin.unlink(missing_ok=True)
                ffmpeg_bin.symlink_to(ffmpeg_exe)
            except Exception:
                shutil.copy2(ffmpeg_exe, ffmpeg_bin)
    except Exception:
        pass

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

from download_models import check_models_status, download_models
from text_normalizer import preprocess_text_for_tts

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
    import torch

    # 1. 优先检测 NVIDIA CUDA (Linux / Windows / x86 服务器)
    if torch.cuda.is_available():
        gpu_name = torch.cuda.get_device_name(0)
        vram_bytes = torch.cuda.get_device_properties(0).total_memory
        vram_gb = round(vram_bytes / (1024 ** 3), 1)
        cuda_ver = torch.version.cuda or "N/A"
        return {
            "device": "cuda",
            "device_name": f"{gpu_name} (NVIDIA CUDA 加速)",
            "short_name": gpu_name,
            "acceleration": f"CUDA {cuda_ver} · {vram_gb}GB 显存",
            "precision": "fp16",
            "is_gpu": True
        }

    # 2. 其次检测 Apple Silicon Metal (MPS 加速)
    if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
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
            "acceleration": "Apple Metal MPS 硬件加速",
            "precision": "fp16",
            "is_gpu": True
        }

    # 3. 兜底纯 CPU 模式 (Intel / AMD / 老款架构)
    cpu_arch = platform.machine()
    cpu_count = os.cpu_count() or 4
    return {
        "device": "cpu",
        "device_name": f"{cpu_arch} 处理器 ({cpu_count} 核心 · CPU 模式)",
        "short_name": f"CPU ({cpu_arch})",
        "acceleration": f"多核 CPU 线程加速 ({cpu_count} 线程)",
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
    mtime_ns = resolved.stat().st_mtime_ns if resolved.exists() else 0
    clean_prompt = prompt_text.strip() if prompt_text and prompt_text.strip() else " "
    cache_key = (str(resolved), mtime_ns, clean_prompt)
    if cache_key in _REF_AUDIO_CACHE:
        return _REF_AUDIO_CACHE[cache_key]

    proc_file, proc_text = preprocess_ref_audio_text(
        str(resolved), clean_prompt, show_info=lambda *a, **k: None
    )
    audio_tensor, sr = torchaudio.load(proc_file)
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
    return removed


def _public_task_view(task: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in task.items() if not str(k).startswith("_")}


@asynccontextmanager
async def lifespan(app: FastAPI):
    print("[CGo Voice] 服务启动中...")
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

# 允许同机或局域网前端设计工具（如 CGo TrainLCD）直连调用语音合成接口
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def allow_private_network_preflight(request: Request, call_next):
    rid = _extract_request_id(request)
    request.state.request_id = rid
    response = await call_next(request)
    if request.headers.get("access-control-request-private-network", "").lower() == "true":
        response.headers["Access-Control-Allow-Private-Network"] = "true"
    if "X-Request-Id" not in response.headers:
        response.headers["X-Request-Id"] = rid
    return response

# 挂载静态文件与 CGoUI 核心资源目录
app.mount("/cgoui", StaticFiles(directory=str(STATIC_DIR / "cgoui")), name="cgoui")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.mount("/voices", StaticFiles(directory=str(VOICES_DIR)), name="voices")
app.mount("/outputs", StaticFiles(directory=str(OUTPUTS_DIR)), name="outputs")

@app.get("/")
async def index():
    return FileResponse(STATIC_DIR / "index.html")

@app.get("/style.css")
async def get_style():
    return FileResponse(STATIC_DIR / "style.css", media_type="text/css")

@app.get("/favicon.ico")
async def get_favicon():
    return FileResponse(STATIC_DIR / "favicon.ico", media_type="image/x-icon")

@app.get("/app.js")
async def get_app_js():
    return FileResponse(STATIC_DIR / "app.js", media_type="application/javascript")

@app.get("/cgovoice.png")
async def get_cgovoice_png():
    return FileResponse(STATIC_DIR / "cgovoice.png", media_type="image/png")

@app.get("/cgovoice2.png")
async def get_cgovoice2_png():
    return FileResponse(STATIC_DIR / "cgovoice2.png", media_type="image/png")

@app.get("/readme.html")
async def get_readme():
    return FileResponse(STATIC_DIR / "readme.html")

@app.get("/privacy.html")
async def get_privacy():
    return FileResponse(STATIC_DIR / "privacy.html")

@app.get("/api/status")
async def get_status(request: Request):
    request_id = _extract_request_id(request)
    hw = detect_hardware()
    model_st = check_models_status()
    return {
        "device": hw["device"],
        "device_name": hw["device_name"],
        "short_name": hw["short_name"],
        "acceleration": hw["acceleration"],
        "precision": hw["precision"],
        "is_gpu": hw["is_gpu"],
        "engine": "F5-TTS (Flow Matching 连续流匹配扩散大模型)",
        "realtime_api": True,
        "models_ready": model_st["all_ready"],
        "model_details": model_st,
        "status_msg": "全系统与声学底模已就绪" if model_st["all_ready"] else "声学底模尚未全部就绪",
        "requestId": request_id,
    }

@app.get("/api/models/status")
async def get_models_status():
    return check_models_status()

MODEL_DOWNLOAD_STATE = {"status": "idle", "message": "就绪", "progress": 0}

@app.post("/api/models/download")
async def start_models_download(background_tasks: BackgroundTasks, mirror: Optional[str] = Form("https://hf-mirror.com")):
    global MODEL_DOWNLOAD_STATE
    if MODEL_DOWNLOAD_STATE["status"] == "downloading":
        return {"status": "already_downloading", "message": "模型下载任务已在后台运行中"}
    
    MODEL_DOWNLOAD_STATE = {"status": "downloading", "message": "正在连接模型镜像仓库...", "progress": 5}
    
    def run_download():
        global MODEL_DOWNLOAD_STATE
        def progress_cb(msg, pct):
            MODEL_DOWNLOAD_STATE["message"] = msg
            if pct >= 0:
                MODEL_DOWNLOAD_STATE["progress"] = pct
                
        try:
            ok = download_models(mirror=mirror, progress_callback=progress_cb)
            if ok:
                MODEL_DOWNLOAD_STATE["status"] = "success"
                MODEL_DOWNLOAD_STATE["message"] = "所有模型已下载并就绪！"
                MODEL_DOWNLOAD_STATE["progress"] = 100
            else:
                MODEL_DOWNLOAD_STATE["status"] = "failed"
                MODEL_DOWNLOAD_STATE["message"] = "模型下载中断或失败，请查看控制台日志"
        except Exception as e:
            MODEL_DOWNLOAD_STATE["status"] = "failed"
            MODEL_DOWNLOAD_STATE["message"] = f"下载异常: {e}"

    background_tasks.add_task(run_download)
    return {"status": "started", "message": "模型下载任务已在后台启动"}

@app.get("/api/models/progress")
async def get_download_progress():
    return MODEL_DOWNLOAD_STATE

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

@app.post("/api/transcribe")
async def transcribe_audio(audio_file: UploadFile = File(...)):
    tmp_path = VOICES_DIR / f"asr_tmp_{uuid.uuid4().hex[:6]}.wav"
    try:
        content = await audio_file.read()
        with open(tmp_path, "wb") as f:
            f.write(content)
        model = get_asr_model()
        res = model.generate(input=str(tmp_path))
        if res and len(res) > 0:
            text = res[0].get("text", "").replace(" ", "")
            return {"status": "success", "text": text}
        return {"status": "success", "text": ""}
    except Exception as e:
        return {"status": "error", "error": str(e), "text": ""}
    finally:
        if tmp_path.exists():
            tmp_path.unlink()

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

    safe_filename = _sanitize_voice_upload_filename(audio_file.filename)
    voices_root = VOICES_DIR.resolve()
    tmp_path = (VOICES_DIR / f"temp_{uuid.uuid4().hex[:6]}_{safe_filename}").resolve()
    if tmp_path.parent != voices_root:
        return _error_response(
            400,
            "INVALID_REQUEST",
            "非法的文件路径",
            request_id=request_id,
        )
    converted_wav = (VOICES_DIR / f"clean_{uuid.uuid4().hex[:6]}.wav").resolve()
    try:
        with open(tmp_path, "wb") as f:
            content = await audio_file.read()
            f.write(content)
            
        # 转码为标准 48kHz 单声道 wav
        ffmpeg_bin = VENV_BIN / "ffmpeg"
        cmd = [
            str(ffmpeg_bin if ffmpeg_bin.exists() else "ffmpeg"),
            "-y", "-i", str(tmp_path),
            "-ar", "48000", "-ac", "1",
            str(converted_wav)
        ]
        try:
            res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            if res.returncode != 0:
                # fallback: 直接重命名
                shutil.copy2(tmp_path, converted_wav)
        except OSError:
            shutil.copy2(tmp_path, converted_wav)

        voice_meta = voice_mgr.add_custom_voice(
            name=name,
            prompt_text=prompt_text,
            audio_file_path=converted_wav
        )
        return voice_meta
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        if tmp_path.exists():
            tmp_path.unlink()
        if converted_wav.exists():
            converted_wav.unlink()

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
    text: str
    voice_id: str
    speed: float = 1.0
    temperature: float = 1.0
    split_method: str = "cut5"
    idempotency_key: Optional[str] = Field(None, alias="idempotencyKey")
    route_pattern_revision: Optional[str] = Field(None, alias="routePatternRevision")
    script_hash: Optional[str] = Field(None, alias="scriptHash")
    ttl_seconds: Optional[float] = Field(None, alias="ttlSeconds")

    class Config:
        populate_by_name = True
        extra = "allow"

def split_text_to_sentences(text: str) -> List[str]:
    import re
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

def optimize_phrase_segment_audio(audio_path: Path, text: str) -> Optional[AudioSegment]:
    """
    短语卡片音频边缘剪裁与标点停顿重构：
    1. 彻底修剪开头无效死寂空白 (leading silence -> 0ms，保留 5ms ramp 消除爆音)
    2. 彻底修剪结尾多余死寂空白 (trailing silence -> 0ms)
    3. 针对音频内部可能过长的停顿 (如逗号停顿超过 240ms) 紧凑化压缩至自然的 180~200ms
    4. 严格按照卡片结尾标点定制结尾物理停顿：
       - 句号 / 问号 / 感叹号 ('。', '！', '？', '.', '!', '?') -> 留存标准句末呼吸停顿 360ms
       - 逗号 / 顿号 ('，', '、', ',') -> 留存短语分句微顿 190ms
       - 冒号 ('：', ':') -> 留存报站提示快停顿 140ms
       - 无标点结尾 (如 '去往', '下车', '下一站') -> 完全保持 0ms，两张卡片直接贴合无缝连接！
    """
    try:
        audio = AudioSegment.from_file(str(audio_path))
        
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
            
        audio.export(str(audio_path), format="wav")
        return audio
    except Exception as e:
        print(f"[optimize_phrase_segment_audio 异常] {e}")
        return None

def synthesize_sentence_f5(ref_audio: Path, prompt_text: str, text: str, output_path: Path, speed: float = 1.0) -> bool:
    """
    使用 F5-TTS (Flow Matching 连续流匹配扩散大模型) 执行广播级零样本声音克隆推理
    自适应硬件算力：GPU/MPS 采用 32 步广播级采样，纯 CPU 模式自适应切换 16 步高效推理
    """
    clean_text = preprocess_chinese_text_for_tts(text)
    clean_prompt = preprocess_chinese_text_for_tts(prompt_text) if prompt_text and prompt_text.strip() else " "
    if not clean_prompt.strip():
        clean_prompt = " "
    hw = detect_hardware()
    # 算力自适应：纯 CPU 推理耗时较高，智能调节采样步数至 16 步，提速 50%
    nfe_step = 16 if hw["device"] == "cpu" else 32

    try:
        with tts_engine_lock:
            f5 = get_f5_model()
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
            ffmpeg_bin = VENV_BIN / "ffmpeg"
            temp_aiff = output_path.with_suffix(".aiff")
            voice_name = "Tingting" if "女" in prompt_text or "若澜" in prompt_text else "Eddy"
            cmd_say = ["say", "-v", voice_name, clean_text, "-o", str(temp_aiff)]
            subprocess.run(cmd_say, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            cmd_conv = [
                str(ffmpeg_bin if ffmpeg_bin.exists() else "ffmpeg"),
                "-y", "-i", str(temp_aiff),
                "-filter:a", f"atempo={speed}",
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

@app.post("/api/synthesize")
async def synthesize_text(req: SynthesizeRequest, request: Request, background_tasks: BackgroundTasks):
    request_id = _extract_request_id(request)
    cleanup_expired_tasks()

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
            "route_pattern_revision": req.route_pattern_revision,
            "script_hash": script_hash,
        },
    )

    sentences = split_text_to_sentences(req.text)
    if not sentences:
        sentences = [req.text]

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

    background_tasks.add_task(
        process_task_background,
        task_id=task_id,
        voice=voice,
        sentences=sentences,
        speed=req.speed,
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


async def process_task_background(task_id: str, voice: dict, sentences: List[str], speed: float):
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

            await asyncio.wait_for(
                asyncio.to_thread(
                    synthesize_sentence_f5,
                    ref_audio=ref_audio,
                    prompt_text=prompt_text,
                    text=seg["text"],
                    output_path=seg_out_path,
                    speed=speed,
                ),
                timeout=remaining,
            )
            if _is_task_cancelled(task_id, task):
                _cleanup_task_artifacts(task_id, task)
                return

            optimize_phrase_segment_audio(seg_out_path, seg["text"])

            if _is_task_cancelled(task_id, task):
                _cleanup_task_artifacts(task_id, task)
                return

            with tasks_lock:
                seg["status"] = "done"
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

        combined = AudioSegment.empty()
        for p in seg_audio_files:
            combined += AudioSegment.from_file(str(p))
        combined.export(str(master_path), format="wav")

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
) -> tuple:
    """
    低延迟实时语音合成：FP16 + 缓存参考音频张量 + 自适应采样步数 + 内存 WAV 编码（零落盘）
    """
    hw = detect_hardware()
    safe_quality, nfe_step, cfg_strength = _resolve_realtime_params(quality, hw)
    clean_text = (preprocess_chinese_text_for_tts(text) or "").strip()
    if not clean_text or not re.search(r"[^\W_]", clean_text):
        return (_encode_wav_bytes(np.zeros(2400, dtype=np.float32), 24000), 0, safe_quality)

    t0 = time.perf_counter()

    try:
        from f5_tts.infer.utils_infer import infer_batch_process

        with tts_engine_lock:
            f5 = get_f5_model()
            audio_tensor, sr, proc_ref_text = _get_cached_ref_audio(ref_audio, prompt_text)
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
        trimmed = _trim_and_pad_numpy(wav, out_sr, clean_text)
        wav_bytes = _encode_wav_bytes(trimmed, out_sr)
        elapsed_ms = int(round((time.perf_counter() - t0) * 1000))
        return (wav_bytes, elapsed_ms, safe_quality)
    except Exception as e:
        print(f"[F5-TTS 实时推理异常] {e}")
        # 回退至标准文件管线
        tmp_path = OUTPUTS_DIR / f"rt_fb_{uuid.uuid4().hex[:8]}.wav"
        try:
            ok = synthesize_sentence_f5(ref_audio, prompt_text, clean_text, tmp_path, speed=speed)
            if ok and tmp_path.exists():
                wav_bytes = tmp_path.read_bytes()
                elapsed_ms = int(round((time.perf_counter() - t0) * 1000))
                return (wav_bytes, elapsed_ms, safe_quality)
        finally:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
        raise RuntimeError(f"实时语音合成失败: {e}")


class RealtimePhraseRequest(BaseModel):
    text: str
    voice_id: Optional[str] = None
    speed: float = 1.0
    quality: str = "fast"
    idempotency_key: Optional[str] = Field(None, alias="idempotencyKey")
    route_pattern_revision: Optional[str] = Field(None, alias="routePatternRevision")
    script_hash: Optional[str] = Field(None, alias="scriptHash")
    ttl_seconds: Optional[float] = Field(None, alias="ttlSeconds")

    class Config:
        populate_by_name = True
        extra = "allow"


@app.post("/api/phrase/realtime")
async def realtime_phrase(req: RealtimePhraseRequest, request: Request):
    request_id = _extract_request_id(request)
    cleanup_expired_tasks()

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

    clean_input = req.text.strip()
    script_hash = _compute_script_hash(req.script_hash, clean_input)
    fingerprint = _compute_payload_fingerprint(
        "/api/phrase/realtime",
        {
            "text": clean_input,
            "voice_id": voice["id"],
            "speed": speed_val,
            "quality": req.quality,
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
            wav_bytes, elapsed_ms, safe_quality = await asyncio.wait_for(
                asyncio.to_thread(
                    synthesize_realtime_wav_bytes,
                    ref_audio=ref_audio,
                    prompt_text=prompt_text,
                    text=clean_input,
                    speed=speed_val,
                    quality=req.quality,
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
    text: str
    voice_id: Optional[str] = None
    speed: float = 1.0
    idempotency_key: Optional[str] = Field(None, alias="idempotencyKey")
    route_pattern_revision: Optional[str] = Field(None, alias="routePatternRevision")
    script_hash: Optional[str] = Field(None, alias="scriptHash")
    ttl_seconds: Optional[float] = Field(None, alias="ttlSeconds")

    class Config:
        populate_by_name = True
        extra = "allow"


@app.post("/api/phrase/preview")
async def preview_phrase(req: PhrasePreviewRequest, request: Request):
    request_id = _extract_request_id(request)
    cleanup_expired_tasks()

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

    clean_input = req.text.strip()
    script_hash = _compute_script_hash(req.script_hash, clean_input)
    fingerprint = _compute_payload_fingerprint(
        "/api/phrase/preview",
        {
            "text": clean_input,
            "voice_id": voice["id"],
            "speed": speed_val,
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
            await asyncio.wait_for(
                asyncio.to_thread(
                    synthesize_sentence_f5,
                    ref_audio=ref_audio,
                    prompt_text=prompt_text,
                    text=clean_input,
                    output_path=out_path,
                    speed=speed_val,
                ),
                timeout=timeout_sec,
            )
            optimize_phrase_segment_audio(out_path, clean_input)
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
                    "response": {"status": "success", "audio_url": f"/outputs/{out_filename}"},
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

    return {
        "status": "success",
        "audio_url": f"/outputs/{out_filename}",
        "idempotencyKey": idem_key,
        "routePatternRevision": req.route_pattern_revision,
        "scriptHash": script_hash,
        "expiresAt": expires_at_iso,
        "requestId": request_id,
    }

class GraphNode(BaseModel):
    id: str
    label: Optional[str] = "Node"
    text: str
    voice_id: Optional[str] = None
    voiceId: Optional[str] = None
    speed: Optional[float] = 1.0
    x: Optional[float] = 0.0
    y: Optional[float] = 0.0

    class Config:
        populate_by_name = True
        extra = "allow"

    @property
    def actual_voice_id(self) -> Optional[str]:
        extra = getattr(self, "__pydantic_extra__", {}) or {}
        return self.voice_id or self.voiceId or extra.get("voiceId")

class GraphEdge(BaseModel):
    from_id: Optional[str] = None
    to_id: Optional[str] = None
    from_: Optional[str] = Field(None, alias="from")
    to: Optional[str] = None

    class Config:
        populate_by_name = True
        extra = "allow"

    @property
    def source(self) -> str:
        extra = getattr(self, "__pydantic_extra__", {}) or {}
        return self.from_id or self.from_ or extra.get("from") or ""

    @property
    def target(self) -> str:
        extra = getattr(self, "__pydantic_extra__", {}) or {}
        return self.to_id or self.to or extra.get("to") or ""

class GraphSynthesizeRequest(BaseModel):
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

    class Config:
        populate_by_name = True
        extra = "allow"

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
                target_nxt = None
                if len(nxt_list) == current_total_slots:
                    target_nxt = nxt_list[current_slot]
                elif current_slot < len(nxt_list):
                    target_nxt = nxt_list[current_slot % len(nxt_list)]
                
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
            "未检测到任何有效的串联支路！请通过连线将短语从起点连接至终点。",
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
            "title": f"音频 {idx} ({' ➔ '.join(path_labels)})",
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
            "step_desc": "正在准备短语推理...",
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

    background_tasks.add_task(
        process_graph_task_background,
        task_id=task_id,
        nodes=req.nodes,
        edges=req.edges,
        paths=paths,
        global_voice=global_voice,
        global_speed=global_speed_val,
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

        # 1. 提取所有在有效支路中出现的短语节点，进行去重缓存生成
        active_node_ids = set()
        for p in paths:
            for nid in p:
                active_node_ids.add(nid)

        # 计算需要生成的唯一短语 (text, voice_id, speed)
        phrase_cache: Dict[tuple, Optional[Path]] = {}
        unique_items = []

        for nid in active_node_ids:
            node = node_map.get(nid)
            if not node:
                continue
            explicit_vid = str(node.actual_voice_id).strip() if node.actual_voice_id else ""
            if explicit_vid:
                v_obj = voice_mgr.get_by_id(explicit_vid)
                if not v_obj:
                    raise RuntimeError(f"未找到节点音色: {explicit_vid}")
            else:
                v_obj = global_voice
            spd = node.speed if (node.speed and node.speed > 0) else global_speed
            text_clean = node.text.strip()

            cache_key = (text_clean, v_obj["id"], round(spd, 2))
            if cache_key not in phrase_cache:
                unique_items.append({
                    "key": cache_key,
                    "text": text_clean,
                    "voice": v_obj,
                    "speed": spd,
                    "node_id": nid,
                    "node_label": node.label or nid,
                })
                phrase_cache[cache_key] = None

        total_unique = len(unique_items)
        print(f"[{task_id}] 共有 {len(paths)} 条支路，需生成 {total_unique} 个去重短语片段")

        # 2. 依次生成唯一短语音频
        for idx, item in enumerate(unique_items, 1):
            if _is_task_cancelled(task_id, task):
                _cleanup_task_artifacts(task_id, task)
                return

            with tasks_lock:
                task["step_desc"] = f"正在生成短语「{item['node_label']}」: {item['text'][:15]}... ({idx}/{total_unique})"
                task["progress"] = (idx / (total_unique + 1)) * 0.85

            seg_hash = uuid.uuid4().hex[:8]
            seg_filename = f"{task_id}_seg_{item['node_id']}_{seg_hash}.wav"
            seg_out_path = OUTPUTS_DIR / seg_filename

            ref_audio = VOICES_DIR / item["voice"]["audio_filename"]
            prompt_text = item["voice"]["prompt_text"]

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("语音合成任务超时")

            await asyncio.wait_for(
                asyncio.to_thread(
                    synthesize_sentence_f5,
                    ref_audio=ref_audio,
                    prompt_text=prompt_text,
                    text=item["text"],
                    output_path=seg_out_path,
                    speed=item["speed"],
                ),
                timeout=remaining,
            )
            if _is_task_cancelled(task_id, task):
                _cleanup_task_artifacts(task_id, task)
                return

            optimize_phrase_segment_audio(seg_out_path, item["text"])

            if _is_task_cancelled(task_id, task):
                _cleanup_task_artifacts(task_id, task)
                return

            phrase_cache[item["key"]] = seg_out_path
            await asyncio.sleep(0.05)

        if _is_task_cancelled(task_id, task):
            _cleanup_task_artifacts(task_id, task)
            return

        # 3. 按照各支路拓扑顺序拼接音频 (无缝拼接，无标点0空隙，末尾标点决定自然停顿)
        with tasks_lock:
            task["step_desc"] = f"短语生成完毕，正在无缝拼接 {len(paths)} 条支路音频..."

        for b_idx, path in enumerate(paths):
            if _is_task_cancelled(task_id, task):
                _cleanup_task_artifacts(task_id, task)
                return

            with tasks_lock:
                branch_info = task["branches"][b_idx]
                branch_info["status"] = "processing"

            seg_files = []
            for nid in path:
                node = node_map[nid]
                explicit_vid = str(node.actual_voice_id).strip() if node.actual_voice_id else ""
                if explicit_vid:
                    v_obj = voice_mgr.get_by_id(explicit_vid)
                    if not v_obj:
                        raise RuntimeError(f"未找到节点音色: {explicit_vid}")
                else:
                    v_obj = global_voice
                spd = node.speed if (node.speed and node.speed > 0) else global_speed
                key = (node.text.strip(), v_obj["id"], round(spd, 2))
                seg_path = phrase_cache.get(key)
                if seg_path and seg_path.exists():
                    seg_files.append(seg_path)

            if not seg_files:
                with tasks_lock:
                    branch_info["status"] = "error"
                continue

            branch_filename = f"{task_id}_branch_{b_idx + 1}.wav"
            branch_out_path = OUTPUTS_DIR / branch_filename

            try:
                combined = AudioSegment.empty()
                for sf in seg_files:
                    combined += AudioSegment.from_file(str(sf))
                combined.export(str(branch_out_path), format="wav")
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
            has_success = any(b.get("audio_url") for b in task["branches"])
            if has_success:
                task["status"] = "completed"
                task["progress"] = 1.0
                task["step_desc"] = f"全部 {len(paths)} 条支路音频合成完成！"
            else:
                task["status"] = "error"
                task["error_code"] = "SYNTHESIS_FAILED"
                task["step_desc"] = "音频拼接失败，未生成有效支路音频"
                task["error"] = "未能生成支路音频文件"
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
                task["step_desc"] = f"合成异常: {str(e)}"
                task["error"] = str(e)
                task["elapsed"] = f"{time.time() - start_time:.2f}"
        _cleanup_task_artifacts(task_id, task)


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

    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zipf:
        for idx, b in enumerate(branches, 1):
            audio_url = b.get("audio_url")
            if audio_url and isinstance(audio_url, str):
                local_filename = audio_url[len("/outputs/"):] if audio_url.startswith("/outputs/") else audio_url
                file_path = (OUTPUTS_DIR / local_filename).resolve()
                if file_path.parent == outputs_root and file_path.is_file():
                    raw_labels = "-".join(str(lbl) for lbl in (b.get("path_labels") or [f"支路{idx}"]))
                    clean_labels = re.sub(r"[\\/]+|\.\.", "_", raw_labels).strip("._ ") or f"branch_{idx}"
                    clean_name = f"{idx:02d}_{clean_labels}.wav"
                    zipf.write(file_path, arcname=clean_name)

    return FileResponse(
        path=zip_path,
        filename=f"cgovoice_branches_{safe_task_id}.zip",
        media_type="application/zip",
    )

if __name__ == "__main__":
    port = 7860
    print(f"==================================================")
    print(f"  CGo Voice (CGo 播音工厂) 启动在: http://127.0.0.1:{port}")
    print(f"==================================================")
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")
