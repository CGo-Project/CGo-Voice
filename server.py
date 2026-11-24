#!/usr/bin/env python3
"""
CGo Voice - CGo 播音工厂主服务
集成深度声学克隆引擎 + 现代化 Web 播音工作台
"""
import os
import sys
import re
import io
import wave
import time
import json
import uuid
import shutil
import zipfile
import asyncio
import threading
import subprocess
import functools
from pathlib import Path
from typing import Optional, List, Any, Dict
import numpy as np

tts_engine_lock = threading.Lock()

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

# 任务状态存储
TASKS_DB = {}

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

@asynccontextmanager
async def lifespan(app: FastAPI):
    print("[CGo Voice] 服务启动中...")
    hw = detect_hardware()
    print(f"[CGo Voice] 算力拓扑: {hw['device_name']} | 加速特性: {hw['acceleration']}")
    yield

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
    response = await call_next(request)
    if request.headers.get("access-control-request-private-network", "").lower() == "true":
        response.headers["Access-Control-Allow-Private-Network"] = "true"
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
async def get_status():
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
        "status_msg": "全系统与声学底模已就绪" if model_st["all_ready"] else "声学底模尚未全部就绪"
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
async def list_voices():
    return voice_mgr.get_all()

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

@app.post("/api/voices")
async def create_voice(
    name: str = Form(...),
    prompt_text: str = Form(...),
    audio_file: UploadFile = File(...)
):
    tmp_path = VOICES_DIR / f"temp_{uuid.uuid4().hex[:6]}_{audio_file.filename}"
    try:
        with open(tmp_path, "wb") as f:
            content = await audio_file.read()
            f.write(content)
            
        # 转码为标准 48kHz 单声道 wav
        converted_wav = VOICES_DIR / f"clean_{uuid.uuid4().hex[:6]}.wav"
        ffmpeg_bin = VENV_BIN / "ffmpeg"
        cmd = [
            str(ffmpeg_bin if ffmpeg_bin.exists() else "ffmpeg"),
            "-y", "-i", str(tmp_path),
            "-ar", "48000", "-ac", "1",
            str(converted_wav)
        ]
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if res.returncode != 0:
            # fallback: 直接重命名
            shutil.copy2(tmp_path, converted_wav)

        voice_meta = voice_mgr.add_custom_voice(
            name=name,
            prompt_text=prompt_text,
            audio_file_path=converted_wav
        )
        return voice_meta
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        if tmp_path.exists():
            tmp_path.unlink()
        if 'converted_wav' in locals() and converted_wav.exists():
            converted_wav.unlink()

@app.delete("/api/voices/{voice_id}")
async def delete_voice(voice_id: str):
    success = voice_mgr.delete_voice(voice_id)
    if not success:
        raise HTTPException(status_code=404, detail="音色不存在或不可删除")
    return {"status": "success"}

@app.post("/api/voices/clear")
async def clear_voices():
    kept = voice_mgr.clear_custom_voices()
    return {"status": "success", "voices": kept}

@app.post("/api/voices/reset")
async def reset_voices():
    defaults = voice_mgr.reset_default_voices()
    return {"status": "success", "voices": defaults}

class SynthesizeRequest(BaseModel):
    text: str
    voice_id: str
    speed: float = 1.0
    temperature: float = 1.0
    split_method: str = "cut5"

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
async def synthesize_text(req: SynthesizeRequest, background_tasks: BackgroundTasks):
    voice = voice_mgr.get_by_id(req.voice_id)
    if not voice:
        raise HTTPException(status_code=400, detail="未找到所选音色")

    task_id = f"task_{uuid.uuid4().hex[:8]}"
    sentences = split_text_to_sentences(req.text)
    if not sentences:
        sentences = [req.text]

    segment_items = [
        {
            "id": idx,
            "text": s,
            "status": "pending",
            "audio_url": None
        }
        for idx, s in enumerate(sentences)
    ]

    TASKS_DB[task_id] = {
        "task_id": task_id,
        "voice_id": req.voice_id,
        "voice_name": voice["name"],
        "status": "processing",
        "progress": 0.0,
        "segments": segment_items,
        "audio_url": None,
        "elapsed": 0.0,
        "start_time": time.time()
    }

    background_tasks.add_task(
        process_task_background,
        task_id=task_id,
        voice=voice,
        sentences=sentences,
        speed=req.speed
    )

    return {
        "task_id": task_id,
        "segments": segment_items
    }

async def process_task_background(task_id: str, voice: dict, sentences: List[str], speed: float):
    task = TASKS_DB[task_id]
    try:
        ref_audio = VOICES_DIR / voice["audio_filename"]
        prompt_text = voice["prompt_text"]

        seg_audio_files = []
        
        for idx, seg in enumerate(task["segments"]):
            seg["status"] = "processing"
            out_filename = f"{task_id}_seg_{idx}.wav"
            seg_out_path = OUTPUTS_DIR / out_filename
            
            await asyncio.to_thread(
                synthesize_sentence_f5,
                ref_audio=ref_audio,
                prompt_text=prompt_text,
                text=seg["text"],
                output_path=seg_out_path,
                speed=speed
            )
            optimize_phrase_segment_audio(seg_out_path, seg["text"])
            
            seg["status"] = "done"
            seg["audio_url"] = f"/outputs/{out_filename}"
            seg_audio_files.append(seg_out_path)
            
            task["progress"] = (idx + 1) / len(sentences)
            await asyncio.sleep(0.05)

        # 合并为完整音频 (无缝高质量拼接)
        master_filename = f"{task_id}_full.wav"
        master_path = OUTPUTS_DIR / master_filename
        
        combined = AudioSegment.empty()
        for p in seg_audio_files:
            combined += AudioSegment.from_file(str(p))
        combined.export(str(master_path), format="wav")

        task["status"] = "completed"
        task["audio_url"] = f"/outputs/{master_filename}"
        task["elapsed"] = f"{time.time() - task['start_time']:.2f}"
    except Exception as e:
        import traceback
        traceback.print_exc()
        task["status"] = "error"
        task["error"] = str(e)
        task["elapsed"] = f"{time.time() - task['start_time']:.2f}"

@app.get("/api/tasks/{task_id}")
async def get_task_status(task_id: str):
    if task_id not in TASKS_DB:
        raise HTTPException(status_code=404, detail="任务不存在")
    return TASKS_DB[task_id]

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
    from f5_tts.infer.utils_infer import infer_batch_process

    clean_text = preprocess_chinese_text_for_tts(text).strip()
    if not clean_text:
        return (_encode_wav_bytes(np.zeros(2400, dtype=np.float32), 24000), 0)

    hw = detect_hardware()
    safe_quality, nfe_step, cfg_strength = _resolve_realtime_params(quality, hw)
    t0 = time.perf_counter()

    try:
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


@app.post("/api/phrase/realtime")
async def realtime_phrase(req: RealtimePhraseRequest):
    voice_id = req.voice_id
    voice = voice_mgr.get_by_id(voice_id) if voice_id else None
    if not voice:
        all_voices = voice_mgr.get_all()
        voice = all_voices[0] if all_voices else None
    if not voice:
        raise HTTPException(status_code=400, detail="未找到可用音色")

    ref_audio = VOICES_DIR / voice["audio_filename"]
    prompt_text = voice["prompt_text"]

    wav_bytes, elapsed_ms, safe_quality = await asyncio.to_thread(
        synthesize_realtime_wav_bytes,
        ref_audio=ref_audio,
        prompt_text=prompt_text,
        text=req.text.strip(),
        speed=req.speed,
        quality=req.quality,
    )
    return Response(
        content=wav_bytes,
        media_type="audio/wav",
        headers={
            "X-Infer-Ms": str(elapsed_ms),
            "X-Voice-Quality": safe_quality,
            "Cache-Control": "no-store",
        },
    )


class PhrasePreviewRequest(BaseModel):
    text: str
    voice_id: Optional[str] = None
    speed: float = 1.0

@app.post("/api/phrase/preview")
async def preview_phrase(req: PhrasePreviewRequest):
    voice_id = req.voice_id
    voice = voice_mgr.get_by_id(voice_id) if voice_id else None
    if not voice:
        all_voices = voice_mgr.get_all()
        voice = all_voices[0] if all_voices else None
    if not voice:
        raise HTTPException(status_code=400, detail="未找到可用音色")
    
    ref_audio = VOICES_DIR / voice["audio_filename"]
    prompt_text = voice["prompt_text"]
    
    preview_id = f"prev_{uuid.uuid4().hex[:8]}"
    out_filename = f"{preview_id}.wav"
    out_path = OUTPUTS_DIR / out_filename
    
    await asyncio.to_thread(
        synthesize_sentence_f5,
        ref_audio=ref_audio,
        prompt_text=prompt_text,
        text=req.text.strip(),
        output_path=out_path,
        speed=req.speed
    )
    optimize_phrase_segment_audio(out_path, req.text.strip())
    return {"status": "success", "audio_url": f"/outputs/{out_filename}"}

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
async def synthesize_graph(req: GraphSynthesizeRequest, background_tasks: BackgroundTasks):
    global_voice = voice_mgr.get_by_id(req.global_voice_id)
    if not global_voice:
        all_v = voice_mgr.get_all()
        global_voice = all_v[0] if all_v else None
    if not global_voice:
        raise HTTPException(status_code=400, detail="未找到可用音色")
        
    # 如果客户端已传入明确的穿透支路，优先使用
    if req.branches and len(req.branches) > 0:
        paths = [b["path_node_ids"] for b in req.branches if b.get("path_node_ids")]
    else:
        paths = find_all_dag_paths(req.nodes, req.edges, pass_through_mode=req.pass_through_mode)

    if not paths:
        raise HTTPException(status_code=400, detail="未检测到任何有效的串联支路！请通过连线将短语从起点连接至终点。")
        
    task_id = f"graph_{uuid.uuid4().hex[:8]}"
    node_map = {n.id: n for n in req.nodes}
    
    branches = []
    for idx, p in enumerate(paths, 1):
        path_nodes = [node_map[nid] for nid in p if nid in node_map]
        path_labels = [pn.label or pn.id for pn in path_nodes]
        combined_text = "".join(pn.text.strip() for pn in path_nodes)
        branches.append({
            "id": idx,
            "title": f"音频 {idx} ({' ➔ '.join(path_labels)})",
            "path_labels": path_labels,
            "path_node_ids": p,
            "full_text": combined_text,
            "audio_url": None,
            "status": "pending"
        })
        
    TASKS_DB[task_id] = {
        "task_id": task_id,
        "type": "graph",
        "status": "processing",
        "progress": 0.0,
        "step_desc": "正在准备短语推理...",
        "branches": branches,
        "elapsed": 0.0,
        "start_time": time.time()
    }
    
    background_tasks.add_task(
        process_graph_task_background,
        task_id=task_id,
        nodes=req.nodes,
        edges=req.edges,
        paths=paths,
        global_voice=global_voice,
        global_speed=req.global_speed
    )
    
    return {
        "task_id": task_id,
        "branch_count": len(branches),
        "branches": branches
    }

async def process_graph_task_background(
    task_id: str,
    nodes: List[GraphNode],
    edges: List[GraphEdge],
    paths: List[List[str]],
    global_voice: dict,
    global_speed: float
):
    task = TASKS_DB[task_id]
    try:
        node_map = {n.id: n for n in nodes}
        ffmpeg_bin = VENV_BIN / "ffmpeg"
        ffmpeg_cmd = str(ffmpeg_bin if ffmpeg_bin.exists() else "ffmpeg")
        
        # 1. 提取所有在有效支路中出现的短语节点，进行去重缓存生成
        active_node_ids = set()
        for p in paths:
            for nid in p:
                active_node_ids.add(nid)
                
        # 计算需要生成的唯一短语 (text, voice_id, speed)
        phrase_cache = {} # (text, voice_id, speed) -> file_path
        unique_items = []
        
        for nid in active_node_ids:
            node = node_map.get(nid)
            if not node:
                continue
            v_id = node.actual_voice_id if node.actual_voice_id else global_voice["id"]
            v_obj = voice_mgr.get_by_id(v_id) or global_voice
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
                    "node_label": node.label or nid
                })
                phrase_cache[cache_key] = None
                
        total_unique = len(unique_items)
        print(f"[{task_id}] 共有 {len(paths)} 条支路，需生成 {total_unique} 个去重短语片段")
        
        # 2. 依次生成唯一短语音频
        for idx, item in enumerate(unique_items, 1):
            task["step_desc"] = f"正在生成短语「{item['node_label']}」: {item['text'][:15]}... ({idx}/{total_unique})"
            task["progress"] = (idx / (total_unique + 1)) * 0.85
            
            seg_hash = uuid.uuid4().hex[:8]
            seg_filename = f"{task_id}_seg_{item['node_id']}_{seg_hash}.wav"
            seg_out_path = OUTPUTS_DIR / seg_filename
            
            ref_audio = VOICES_DIR / item["voice"]["audio_filename"]
            prompt_text = item["voice"]["prompt_text"]
            
            await asyncio.to_thread(
                synthesize_sentence_f5,
                ref_audio=ref_audio,
                prompt_text=prompt_text,
                text=item["text"],
                output_path=seg_out_path,
                speed=item["speed"]
            )
            optimize_phrase_segment_audio(seg_out_path, item["text"])
            phrase_cache[item["key"]] = seg_out_path
            await asyncio.sleep(0.05)
            
        # 3. 按照各支路拓扑顺序拼接音频 (无缝拼接，无标点0空隙，末尾标点决定自然停顿)
        task["step_desc"] = f"短语生成完毕，正在无缝拼接 {len(paths)} 条支路音频..."
        
        for b_idx, path in enumerate(paths):
            branch_info = task["branches"][b_idx]
            branch_info["status"] = "processing"
            
            seg_files = []
            for nid in path:
                node = node_map[nid]
                v_id = node.actual_voice_id if node.actual_voice_id else global_voice["id"]
                v_obj = voice_mgr.get_by_id(v_id) or global_voice
                spd = node.speed if (node.speed and node.speed > 0) else global_speed
                key = (node.text.strip(), v_obj["id"], round(spd, 2))
                seg_path = phrase_cache.get(key)
                if seg_path and seg_path.exists():
                    seg_files.append(seg_path)
                    
            if not seg_files:
                branch_info["status"] = "error"
                continue
                
            branch_filename = f"{task_id}_branch_{b_idx + 1}.wav"
            branch_out_path = OUTPUTS_DIR / branch_filename
            
            try:
                combined = AudioSegment.empty()
                for sf in seg_files:
                    combined += AudioSegment.from_file(str(sf))
                combined.export(str(branch_out_path), format="wav")
                branch_info["status"] = "done"
                branch_info["audio_url"] = f"/outputs/{branch_filename}"
            except Exception as e:
                print(f"[支路音频拼接异常] {e}")
                branch_info["status"] = "error"
            await asyncio.sleep(0.02)
            
        has_success = any(b.get("audio_url") for b in task["branches"])
        if has_success:
            task["status"] = "completed"
            task["progress"] = 1.0
            task["step_desc"] = f"全部 {len(paths)} 条支路音频合成完成！"
        else:
            task["status"] = "error"
            task["step_desc"] = "音频拼接失败，未生成有效支路音频"
            task["error"] = "未能生成支路音频文件"
        task["elapsed"] = f"{time.time() - task['start_time']:.2f}"
    except Exception as e:
        import traceback
        traceback.print_exc()
        task["status"] = "error"
        task["step_desc"] = f"合成异常: {str(e)}"
        task["error"] = str(e)
        task["elapsed"] = f"{time.time() - task['start_time']:.2f}"

@app.get("/api/graph/export-zip/{task_id}")
async def export_graph_zip(task_id: str):
    if task_id not in TASKS_DB:
        raise HTTPException(status_code=404, detail="任务不存在")
    task = TASKS_DB[task_id]
    branches = task.get("branches", [])
    if not branches:
        raise HTTPException(status_code=400, detail="任务中没有可导出的音频支路")
        
    import zipfile
    zip_filename = f"branches_{task_id}.zip"
    zip_path = OUTPUTS_DIR / zip_filename
    
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zipf:
        for idx, b in enumerate(branches, 1):
            audio_url = b.get("audio_url")
            if audio_url:
                local_filename = audio_url.replace("/outputs/", "")
                file_path = OUTPUTS_DIR / local_filename
                if file_path.exists():
                    clean_labels = "-".join(b.get("path_labels", [f"支路{idx}"]))
                    clean_name = f"{idx:02d}_{clean_labels}.wav"
                    zipf.write(file_path, arcname=clean_name)
                    
    return FileResponse(
        path=zip_path,
        filename=f"cgovoice_branches_{task_id}.zip",
        media_type="application/zip"
    )

if __name__ == "__main__":
    port = 7860
    print(f"==================================================")
    print(f"  CGo Voice (CGo 播音工厂) 启动在: http://127.0.0.1:{port}")
    print(f"==================================================")
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")
