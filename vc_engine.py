"""
CGo Voice - 双引擎零样本声线重配 (Zero-Shot Voice Conversion) 引擎
1. 内置引擎: Chatterbox-VC (S3Gen, MIT / Apache-2.0) —— 智能静音断点分块，支持任意长度音频
2. 外挂引擎: Seed-VC (Plachtaa/seed-vc, GPL-3.0) —— 严格外部独立子进程隔离，仓库内零 GPL 源码
"""

import importlib.machinery
import importlib.util
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import types
import wave
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

from vc_config import PLUGINS_DIR

DEFAULT_SEED_VC_DIR = PLUGINS_DIR / "seed-vc"
SEED_VC_REPO_CANDIDATES: Tuple[str, ...] = (
    "https://github.com/Plachtaa/seed-vc.git",
    "https://gh-proxy.com/https://github.com/Plachtaa/seed-vc.git",
    "https://ghproxy.net/https://github.com/Plachtaa/seed-vc.git",
    "https://ghfast.top/https://github.com/Plachtaa/seed-vc.git",
)
ALLOWED_SEED_VC_REPOS = set(SEED_VC_REPO_CANDIDATES)
PYPI_INDEX_CANDIDATES: Tuple[str, ...] = (
    "https://mirrors.aliyun.com/pypi/simple",
    "https://mirrors.cloud.tencent.com/pypi/simple",
    "https://pypi.tuna.tsinghua.edu.cn/simple",
    "https://pypi.org/simple",
)

_PYTHON_EXE_NAME_RE = re.compile(r"^python(?:\d+(?:\.\d+)*)?(?:\.exe)?$", re.IGNORECASE)
_SEED_VC_FILTERED_PKGS = {
    "torch",
    "torchvision",
    "torchaudio",
    "freesimplegui",
    "sounddevice",
    "gradio",
}

ProgressCb = Optional[Callable[[str, int], None]]


# ==============================================================================
# 任意长度音频智能静音断点分块 & 等功率交叉淡化缝合（纯 NumPy，可独立单测）
# ==============================================================================

def split_audio_chunks(
    wav: np.ndarray,
    sr: int,
    max_chunk_sec: float = 20.0,
    min_chunk_sec: float = 6.0,
    overlap_sec: float = 0.35,
) -> List[Tuple[int, int]]:
    """
    将任意长度单声道波形切分为适合 Flow Matching VC 推理的区间列表 [(start, end), ...]。
    优先在 [cursor + min_chunk_sec, cursor + max_chunk_sec] 内寻找 150ms 滑动窗口 RMS 最低点（静音/气口），
    并在切点两侧附加适度重叠供等功率交叉淡化拼接。
    """
    arr = np.asarray(wav, dtype=np.float32).reshape(-1)
    total = int(arr.size)
    if total == 0:
        return []

    max_len = max(1, int(round(max_chunk_sec * sr)))
    if total <= max_len:
        return [(0, total)]

    min_len = max(1, min(max_len - 1, int(round(min_chunk_sec * sr))))
    base_overlap = max(0, int(round(overlap_sec * sr)))
    quiet_overlap = max(0, int(round(min(overlap_sec, 0.12) * sr)))
    win = max(1, int(round(0.15 * sr)))
    hop = max(1, int(round(0.02 * sr)))

    # 估计整体语音能量，用于区分自然静音谷底 vs 连续语音
    global_rms = float(np.sqrt(np.mean(arr * arr))) if total else 0.0
    quiet_thresh = max(0.01, min(0.025, global_rms * 0.25))

    chunks: List[Tuple[int, int]] = []
    cursor = 0
    while cursor < total:
        remaining = total - cursor
        if remaining <= max_len:
            chunks.append((cursor, total))
            break

        search_start = min(total, cursor + min_len)
        search_end = min(total, cursor + max_len)

        # 在 [search_start, search_end] 中寻找 150ms 窗口 RMS 最低点
        split_center = search_end
        min_rms = float("inf")
        if search_end - search_start > win:
            seg = arr[search_start:search_end]
            sq = seg.astype(np.float64) ** 2
            csum = np.empty(sq.size + 1, dtype=np.float64)
            csum[0] = 0.0
            np.cumsum(sq, out=csum[1:])
            starts = np.arange(0, sq.size - win + 1, hop, dtype=np.int64)
            if starts.size > 0:
                win_means = (csum[starts + win] - csum[starts]) / float(win)
                best_idx = int(np.argmin(win_means))
                min_rms = float(np.sqrt(max(0.0, win_means[best_idx])))
                split_center = search_start + int(starts[best_idx]) + win // 2
        else:
            split_center = search_start + (search_end - search_start) // 2
            min_rms = float(np.sqrt(np.mean(arr[search_start:search_end] ** 2)))

        ov = quiet_overlap if min_rms <= quiet_thresh else base_overlap
        half_ov = ov // 2
        end = min(total, max(cursor + 1, split_center + half_ov))
        chunks.append((cursor, end))

        next_cursor = max(cursor + 1, split_center - half_ov)
        if next_cursor >= total:
            break
        # 防止死循环（保证每次至少前进 min_len // 2 或 remaining 缩小）
        if end - next_cursor > max_len // 2:
            next_cursor = end - max(0, quiet_overlap)
        cursor = next_cursor

    return chunks


def stitch_audio_chunks(
    chunks: List[np.ndarray],
    overlap_samples_list: List[int],
) -> np.ndarray:
    """使用等功率正弦/余弦交叉淡化缝合多段转换后的单声道波形，并做柔和峰值保护。"""
    valid_chunks = [np.asarray(c, dtype=np.float32).reshape(-1) for c in chunks if c is not None and np.asarray(c).size > 0]
    if not valid_chunks:
        return np.zeros(0, dtype=np.float32)
    if len(valid_chunks) == 1:
        out = valid_chunks[0].copy()
    else:
        out = valid_chunks[0].copy()
        for idx in range(1, len(valid_chunks)):
            nxt = valid_chunks[idx]
            ov = overlap_samples_list[idx - 1] if (idx - 1) < len(overlap_samples_list) else 0
            ov = max(0, min(int(ov), out.size, nxt.size))
            if ov > 0:
                theta = np.linspace(0.0, np.pi * 0.5, ov, endpoint=True, dtype=np.float32)
                fade_out = np.cos(theta)
                fade_in = np.sin(theta)
                blended = out[-ov:] * fade_out + nxt[:ov] * fade_in
                out = np.concatenate([out[:-ov], blended, nxt[ov:]])
            else:
                out = np.concatenate([out, nxt])

    out = np.nan_to_num(out, nan=0.0, posinf=0.98, neginf=-0.98)
    peak = float(np.max(np.abs(out))) if out.size else 0.0
    if peak > 0.98:
        out = out * (0.98 / peak)
    return out.astype(np.float32)


def _write_wav_pcm16(path: Path, wav: np.ndarray, sr: int) -> None:
    arr = np.nan_to_num(np.asarray(wav, dtype=np.float32).reshape(-1), nan=0.0, posinf=1.0, neginf=-1.0)
    pcm = (np.clip(arr, -1.0, 1.0) * 32767.0).astype("<i2")
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sr))
        wf.writeframes(pcm.tobytes())


# ==============================================================================
# 内置引擎: Chatterbox-VC (S3Gen, MIT / Apache-2.0)
# ==============================================================================

def _import_chatterbox_s3gen():
    """
    轻量级无副作用导入 chatterbox.models.s3gen / s3tokenizer。
    跳过 chatterbox/__init__.py，避免触发 perth / spacy-pkuseg / pykakasi / transformers==5.2 冲突。
    """
    cb_mod = sys.modules.get("chatterbox")
    if cb_mod is not None and getattr(cb_mod, "__spec__", None) is None and getattr(cb_mod, "__path__", None):
        cb_spec = importlib.machinery.ModuleSpec("chatterbox", loader=None, is_package=True)
        cb_spec.submodule_search_locations = list(cb_mod.__path__)
        cb_mod.__spec__ = cb_spec
        cb_mod.__package__ = "chatterbox"

    if "chatterbox.models.s3gen" in sys.modules and "chatterbox.models.s3tokenizer" in sys.modules:
        from chatterbox.models.s3gen import S3GEN_SR, S3Gen
        from chatterbox.models.s3tokenizer import S3_SR
        return S3Gen, S3GEN_SR, S3_SR

    spec = importlib.util.find_spec("chatterbox")
    if spec is None or not spec.submodule_search_locations:
        raise ImportError("Chatterbox-VC 模型尚未安装，请先在「模型管理」中下载")

    cb_root = Path(list(spec.submodule_search_locations)[0])
    if "chatterbox" not in sys.modules:
        cb_pkg = types.ModuleType("chatterbox")
        cb_pkg.__path__ = [str(cb_root)]
        cb_pkg.__package__ = "chatterbox"
        cb_pkg.__spec__ = spec
        sys.modules["chatterbox"] = cb_pkg
    if "chatterbox.models" not in sys.modules:
        models_dir = str(cb_root / "models")
        cb_models = types.ModuleType("chatterbox.models")
        cb_models.__path__ = [models_dir]
        cb_models.__package__ = "chatterbox.models"
        models_spec = importlib.machinery.ModuleSpec("chatterbox.models", loader=None, is_package=True)
        models_spec.submodule_search_locations = [models_dir]
        cb_models.__spec__ = models_spec
        sys.modules["chatterbox.models"] = cb_models

    from chatterbox.models.s3gen import S3GEN_SR, S3Gen
    from chatterbox.models.s3tokenizer import S3_SR
    return S3Gen, S3GEN_SR, S3_SR


class ChatterboxVCEngine:
    """Chatterbox-VC S3Gen 懒加载单例，支持目标声纹 LRU 缓存与 MPS->CPU 自动回退。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._model = None
        self._device: Optional[str] = None
        self._s3gen_sr: int = 24000
        self._s3_sr: int = 16000
        self._ref_cache: Dict[Tuple[str, int, str], dict] = {}

    def _load_unlocked(self, device: str) -> None:
        import torch
        from safetensors.torch import load_file
        from download_models import download_hf_file_with_fallback

        S3Gen, s3gen_sr, s3_sr = _import_chatterbox_s3gen()
        self._s3gen_sr = int(s3gen_sr)
        self._s3_sr = int(s3_sr)

        target_dev = device if device in ("cuda", "mps", "cpu") else "cpu"
        if target_dev == "mps" and not (hasattr(torch.backends, "mps") and torch.backends.mps.is_available()):
            target_dev = "cpu"
        if target_dev == "cuda" and not torch.cuda.is_available():
            target_dev = "cpu"

        if self._model is not None and self._device == target_dev:
            return
        if self._model is not None:
            try:
                self._model.to(target_dev)
                self._device = target_dev
                self._ref_cache.clear()
                return
            except Exception:
                self._unload_unlocked()

        print(f"[CGo Voice · VC] 正在加载内置 Chatterbox-VC (S3Gen, device={target_dev})...")
        ckpt_path = download_hf_file_with_fallback(
            repo_id="ResembleAI/chatterbox",
            filename="s3gen.safetensors",
            mirror=os.environ.get("HF_ENDPOINT", "https://hf-mirror.com"),
            prefer_local=True,
        )
        s3gen = S3Gen()
        state = load_file(str(ckpt_path), device="cpu")
        s3gen.load_state_dict(state, strict=False)
        s3gen.to(target_dev).eval()
        self._model = s3gen
        self._device = target_dev
        self._ref_cache.clear()
        print(f"[CGo Voice · VC] Chatterbox-VC S3Gen 就绪 (device={target_dev})")

    def _unload_unlocked(self) -> None:
        self._model = None
        self._device = None
        self._ref_cache.clear()
        try:
            import gc
            import torch
            gc.collect()
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
            if hasattr(torch, "mps") and hasattr(torch.mps, "empty_cache"):
                torch.mps.empty_cache()
        except Exception:
            pass

    def unload(self) -> None:
        with self._lock:
            self._unload_unlocked()

    def _get_ref_dict_unlocked(self, target_wav: Path, device: str) -> dict:
        import librosa

        resolved = target_wav.resolve()
        if not resolved.exists():
            raise FileNotFoundError("找不到目标音色的参考音频")
        key = (str(resolved), resolved.stat().st_mtime_ns, device)
        if key in self._ref_cache:
            return self._ref_cache[key]

        ref_wav_24k, _ = librosa.load(str(resolved), sr=self._s3gen_sr, mono=True)
        max_ref = 10 * self._s3gen_sr
        if len(ref_wav_24k) > max_ref:
            ref_wav_24k = ref_wav_24k[:max_ref]
        ref_dict = self._model.embed_ref(ref_wav_24k, self._s3gen_sr, device=device)

        if len(self._ref_cache) >= 16:
            oldest = next(iter(self._ref_cache))
            self._ref_cache.pop(oldest, None)
        self._ref_cache[key] = ref_dict
        return ref_dict

    def _run_chunks_unlocked(
        self,
        source_wav_16k: np.ndarray,
        target_wav: Path,
        device: str,
        n_cfm_timesteps: int,
        max_chunk_sec: float,
        progress_cb: ProgressCb = None,
    ) -> Tuple[np.ndarray, int, int]:
        import torch

        self._load_unlocked(device)
        actual_dev = self._device or "cpu"
        ref_dict = self._get_ref_dict_unlocked(target_wav, actual_dev)

        spans = split_audio_chunks(source_wav_16k, self._s3_sr, max_chunk_sec=max_chunk_sec)
        if not spans:
            raise ValueError("源音频为空，无法转换")

        total = len(spans)
        out_chunks: List[np.ndarray] = []
        overlaps_out: List[int] = []
        ratio = float(self._s3gen_sr) / float(self._s3_sr)

        with torch.inference_mode():
            for idx, (start, end) in enumerate(spans):
                if progress_cb:
                    pct = int(10 + (idx / total) * 80)
                    msg = f"正在转换第 {idx + 1}/{total} 段..." if total > 1 else "正在转换声线..."
                    progress_cb(msg, pct)

                seg = np.ascontiguousarray(source_wav_16k[start:end], dtype=np.float32)
                audio_t = torch.from_numpy(seg).float().to(actual_dev).unsqueeze(0)
                s3_tokens, _ = self._model.tokenizer(audio_t)
                if s3_tokens is None or s3_tokens.numel() == 0:
                    expected_len = max(1, int(round(seg.size * ratio)))
                    wav_np = np.zeros(expected_len, dtype=np.float32)
                else:
                    wav_out, _ = self._model.inference(
                        speech_tokens=s3_tokens,
                        ref_dict=ref_dict,
                        n_cfm_timesteps=n_cfm_timesteps,
                    )
                    wav_np = wav_out.squeeze(0).detach().cpu().float().numpy()
                out_chunks.append(wav_np)
                if idx > 0:
                    prev_end = spans[idx - 1][1]
                    ov_in = max(0, prev_end - start)
                    overlaps_out.append(int(round(ov_in * ratio)))

        if progress_cb:
            progress_cb("正在拼接分段音频..." if total > 1 else "正在导出音频...", 93)
        stitched = stitch_audio_chunks(out_chunks, overlaps_out)
        return stitched, self._s3gen_sr, total

    def convert(
        self,
        source_wav: Path,
        target_wav: Path,
        output_wav: Path,
        device: str = "cpu",
        n_cfm_timesteps: int = 10,
        max_chunk_sec: float = 20.0,
        progress_cb: ProgressCb = None,
    ) -> Dict[str, Any]:
        import librosa

        if not source_wav.exists():
            raise FileNotFoundError("找不到源音频文件")
        if not target_wav.exists():
            raise FileNotFoundError("找不到目标音色音频文件")

        if progress_cb:
            progress_cb("正在准备音频...", 5)
        source_16k, _ = librosa.load(str(source_wav), sr=self._s3_sr, mono=True)
        if source_16k.size == 0:
            raise ValueError("源音频为空或格式不受支持")

        steps = max(4, min(30, int(n_cfm_timesteps)))
        chunk_sec = max(10.0, min(28.0, float(max_chunk_sec)))

        with self._lock:
            try:
                stitched, out_sr, num_chunks = self._run_chunks_unlocked(
                    source_16k, target_wav, device, steps, chunk_sec, progress_cb
                )
                used_device = self._device or device
            except (RuntimeError, NotImplementedError) as err:
                prev_dev = self._device or device
                if device == "mps" and prev_dev != "cpu":
                    print(f"[CGo Voice · VC] MPS 推理异常，自动回退至 CPU: {err}")
                    if progress_cb:
                        progress_cb("MPS 算子不兼容，正在自动回退至 CPU 重试...", 15)
                    stitched, out_sr, num_chunks = self._run_chunks_unlocked(
                        source_16k, target_wav, "cpu", steps, chunk_sec, progress_cb
                    )
                    used_device = "cpu"
                else:
                    raise

        _write_wav_pcm16(output_wav, stitched, out_sr)
        duration = round(float(stitched.size) / float(out_sr), 2) if out_sr else 0.0
        if progress_cb:
            progress_cb("声线重配完成", 100)
        return {
            "engine": "chatterbox",
            "device": used_device,
            "sample_rate": out_sr,
            "duration": duration,
            "chunks": num_chunks,
        }


chatterbox_vc_engine = ChatterboxVCEngine()


# ==============================================================================
# 外挂引擎: Seed-VC (Plachtaa/seed-vc, GPL-3.0 外部独立子进程隔离)
# ==============================================================================

def _default_venv_python(plugin_dir: Path) -> Path:
    if sys.platform == "win32":
        return plugin_dir / ".venv" / "Scripts" / "python.exe"
    return plugin_dir / ".venv" / "bin" / "python"


def _resolve_seed_vc_paths(config: Optional[Dict[str, Any]] = None) -> Tuple[Path, Path]:
    cfg = config or {}
    custom_dir = (cfg.get("seed_vc_plugin_dir") or "").strip()
    plugin_dir = Path(custom_dir).expanduser() if custom_dir else DEFAULT_SEED_VC_DIR

    custom_py = (cfg.get("seed_vc_python") or "").strip()
    py_exe = Path(custom_py).expanduser() if custom_py else _default_venv_python(plugin_dir)
    return plugin_dir, py_exe


def is_valid_python_executable(py_exe: Path, verify_version: bool = False) -> bool:
    """校验路径是否为合法可执行的 Python 解释器，防止绑定 /bin/sh 等任意程序。"""
    if not py_exe or not py_exe.is_file():
        return False
    if not _PYTHON_EXE_NAME_RE.fullmatch(py_exe.name):
        return False
    if sys.platform != "win32" and not os.access(py_exe, os.X_OK):
        return False
    if verify_version:
        try:
            res = subprocess.run(
                [str(py_exe), "--version"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=5,
                shell=False,
            )
            ver_out = ((res.stdout or "") + " " + (res.stderr or "")).strip()
            return res.returncode == 0 and ver_out.startswith("Python 3.")
        except Exception:
            return False
    return True


def get_seed_vc_status(config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """探测外挂 Seed-VC 插件目录与独立 Python 环境是否就绪。"""
    plugin_dir, py_exe = _resolve_seed_vc_paths(config)
    dir_exists = plugin_dir.is_dir()
    has_v2 = dir_exists and (plugin_dir / "inference_v2.py").is_file()
    has_v1 = dir_exists and (plugin_dir / "inference.py").is_file()
    installed = has_v2 or has_v1
    python_ready = is_valid_python_executable(py_exe, verify_version=False)
    return {
        "installed": installed,
        "has_v2": has_v2,
        "has_v1": has_v1,
        "python_ready": python_ready,
        "ready": installed and python_ready,
        "plugin_dir": str(plugin_dir),
        "python_path": str(py_exe),
        "license": "GPL-3.0 (独立插件)",
    }


def _find_uv_cmd() -> Optional[str]:
    uv = shutil.which("uv")
    if uv:
        return uv
    fallback = Path.home() / ".local" / "bin" / "uv"
    if fallback.exists() and os.access(fallback, os.X_OK):
        return str(fallback)
    return None


def _build_filtered_seed_vc_requirements(plugin_dir: Path) -> Path:
    src_name = "requirements-mac.txt" if sys.platform == "darwin" else "requirements.txt"
    src_file = plugin_dir / src_name
    if not src_file.is_file():
        src_file = plugin_dir / "requirements.txt"
    lines: List[str] = []
    if src_file.is_file():
        for raw in src_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = raw.strip()
            if not s or s.startswith("#") or s.startswith(("--index-url", "--extra-index-url", "-i ", "-f ")):
                continue
            pkg_name = re.split(r"[=<>!~;\s\[]", s, maxsplit=1)[0].strip().lower()
            if pkg_name in _SEED_VC_FILTERED_PKGS:
                continue
            lines.append(s)
    # 补充确保必要基础库存在
    essentials = ["accelerate", "einops", "munch", "scipy", "librosa", "soundfile", "pydub", "pyyaml", "hydra-core", "omegaconf", "huggingface-hub", "transformers", "resemblyzer", "descript-audio-codec", "python-dotenv"]
    existing_lower = {re.split(r"[=<>!~;\s\[]", ln, maxsplit=1)[0].strip().lower() for ln in lines}
    for e in essentials:
        if e.lower() not in existing_lower:
            lines.append(e)

    filtered_path = plugin_dir / ".cgo_seed_vc_requirements.txt"
    filtered_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return filtered_path


_RECV_OBJ_RE = re.compile(r"Receiving objects:\s*(\d+)%(?:\s*\([^)]+\))?(?:,\s*([^,\r\n]+))?")
_RESOLVE_DELTA_RE = re.compile(r"Resolving deltas:\s*(\d+)%")


def _run_git_clone_with_progress(
    repo_url: str,
    dest_dir: Path,
    env: Dict[str, str],
    progress_cb: ProgressCb = None,
    timeout: int = 360,
) -> None:
    """带实时进度解析、低速中断保护与进程组超时的 git clone。"""
    cmd = [
        "git",
        "-c", "http.lowSpeedLimit=1024",
        "-c", "http.lowSpeedTime=45",
        "clone",
        "--depth", "1",
        "--single-branch",
        "--progress",
        repo_url,
        str(dest_dir),
    ]
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        env=env,
        start_new_session=(os.name != "nt"),
    )
    timed_out = threading.Event()

    def _on_timeout() -> None:
        timed_out.set()
        try:
            if os.name != "nt":
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
        except OSError:
            pass

    timer = threading.Timer(timeout, _on_timeout)
    timer.daemon = True
    timer.start()

    buf = b""
    tail_lines: List[str] = []
    last_pct = -1
    last_emit = 0.0

    def _handle_line(raw_line: bytes) -> None:
        nonlocal last_pct, last_emit
        text = raw_line.decode("utf-8", errors="ignore").strip()
        if not text:
            return
        tail_lines.append(text)
        if len(tail_lines) > 20:
            del tail_lines[:-20]
        if not progress_cb:
            return
        m_recv = _RECV_OBJ_RE.search(text)
        if m_recv:
            raw_pct = max(0, min(100, int(m_recv.group(1))))
            mapped_pct = 12 + int(round(raw_pct * 0.15))
            now = time.monotonic()
            if mapped_pct != last_pct or (now - last_emit) >= 0.8:
                size_info = (m_recv.group(2) or "").strip()
                suffix = f" ({size_info})" if size_info else ""
                progress_cb(f"正在下载 Seed-VC 插件 ({raw_pct}%){suffix}", mapped_pct)
                last_pct = mapped_pct
                last_emit = now
            return
        m_res = _RESOLVE_DELTA_RE.search(text)
        if m_res:
            raw_pct = max(0, min(100, int(m_res.group(1))))
            mapped_pct = 27 + int(round(raw_pct * 0.03))
            now = time.monotonic()
            if mapped_pct != last_pct or (now - last_emit) >= 0.8:
                progress_cb(f"正在解压 Seed-VC 插件 ({raw_pct}%)", mapped_pct)
                last_pct = mapped_pct
                last_emit = now

    try:
        assert proc.stderr is not None
        while True:
            chunk = proc.stderr.read(256)
            if not chunk:
                break
            buf += chunk
            parts = re.split(rb"[\r\n]+", buf)
            buf = parts[-1]
            for part in parts[:-1]:
                _handle_line(part)
        if buf:
            _handle_line(buf)
        proc.wait()
    finally:
        timer.cancel()
        if proc.stderr is not None:
            proc.stderr.close()
        if proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
            proc.wait()

    if timed_out.is_set():
        raise RuntimeError(f"下载超时（已超过 {timeout} 秒），请检查网络或切换镜像源")
    if proc.returncode != 0:
        err_tail = " | ".join(tail_lines)[-300:].strip()
        raise RuntimeError(err_tail or "插件下载失败")


def _resolve_pypi_index_candidates(env: Dict[str, str]) -> List[str]:
    """构建去重后的 PyPI 镜像候选列表：优先用户自定义源，随后依次回退国内外稳定镜像。"""
    candidates: List[str] = []
    seen = set()

    def _add(url: str) -> None:
        clean = (url or "").strip().rstrip("/")
        if clean and clean not in seen:
            seen.add(clean)
            candidates.append(clean)

    for key in ("UV_DEFAULT_INDEX", "PIP_INDEX_URL"):
        val = (env.get(key) or "").strip()
        if val:
            _add(val)
    for url in PYPI_INDEX_CANDIDATES:
        _add(url)
    return candidates


def _run_pip_install_with_fallback(
    py_exe: Path,
    uv_cmd: Optional[str],
    pip_args: List[str],
    env: Dict[str, str],
    label: str,
    progress_cb: ProgressCb = None,
    progress_pct: int = -1,
    timeout: int = 900,
) -> None:
    """使用多镜像自动回退执行 pip / uv pip 安装，避免单个镜像 403/限流导致中断。"""
    index_candidates = _resolve_pypi_index_candidates(env)
    last_err = f"{label}失败"
    for idx, index_url in enumerate(index_candidates):
        attempt_env = env.copy()
        attempt_env["PIP_INDEX_URL"] = index_url
        attempt_env["UV_DEFAULT_INDEX"] = index_url
        for stale_key in ("UV_INDEX_URL", "UV_INDEX", "PIP_EXTRA_INDEX_URL", "UV_EXTRA_INDEX_URL"):
            attempt_env.pop(stale_key, None)

        if idx > 0 and progress_cb:
            host = re.sub(r"^https?://", "", index_url).split("/", 1)[0]
            progress_cb(f"当前下载源受限，正在切换备用源 ({host})...", progress_pct)

        if uv_cmd:
            cmd = [uv_cmd, "pip", "install", "--python", str(py_exe), "--default-index", index_url, *pip_args]
        else:
            cmd = [str(py_exe), "-m", "pip", "install", "--index-url", index_url, *pip_args]

        res = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=attempt_env,
        )
        if res.returncode == 0:
            return
        last_err = (res.stderr or res.stdout or f"{label}失败").strip()[-300:]

    raise RuntimeError(f"{label}失败：{last_err}")


def install_seed_vc_plugin(
    mirror: str = "https://hf-mirror.com",
    repo_url: str = "https://github.com/Plachtaa/seed-vc.git",
    progress_cb: ProgressCb = None,
) -> Dict[str, Any]:
    """
    一键将 GPL-3.0 的 Seed-VC 克隆到 gitignored 的 plugins/seed-vc/ 并创建独立隔离 .venv。
    严禁将 GPL 代码放入主仓库或主虚拟环境。
    """
    clean_repo = (repo_url or "").strip()
    if clean_repo not in ALLOWED_SEED_VC_REPOS:
        raise ValueError("不支持该下载地址，请选择内置的官方源或加速镜像")

    PLUGINS_DIR.mkdir(parents=True, exist_ok=True)
    plugin_dir = DEFAULT_SEED_VC_DIR
    py_exe = _default_venv_python(plugin_dir)
    uv_cmd = _find_uv_cmd()

    env = os.environ.copy()
    env.setdefault("PIP_INDEX_URL", PYPI_INDEX_CANDIDATES[0])
    env.setdefault("UV_DEFAULT_INDEX", env["PIP_INDEX_URL"])
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["HF_HUB_DISABLE_TELEMETRY"] = "1"
    if mirror and str(mirror).strip():
        env["HF_ENDPOINT"] = str(mirror).strip()

    # 1. git clone（使用临时目录并在失败后自动切换镜像重试，避免残留半截 .git 锁死后续安装）
    if not ((plugin_dir / "inference_v2.py").is_file() or (plugin_dir / "inference.py").is_file()):
        if not shutil.which("git"):
            raise RuntimeError("未检测到 Git，请先安装 Git 后再重试")
        candidates = [clean_repo] + [u for u in SEED_VC_REPO_CANDIDATES if u != clean_repo]
        staging_dir = PLUGINS_DIR / ".seed-vc-installing"
        last_err = "插件下载失败"
        cloned_ok = False
        try:
            for idx, cand_url in enumerate(candidates):
                shutil.rmtree(staging_dir, ignore_errors=True)
                if progress_cb:
                    if idx == 0:
                        progress_cb("正在下载 Seed-VC 插件...", 12)
                    else:
                        progress_cb("默认线路下载失败，正在切换加速镜像重试...", 12)
                try:
                    _run_git_clone_with_progress(
                        cand_url,
                        staging_dir,
                        env=env,
                        progress_cb=progress_cb,
                        timeout=360,
                    )
                    if not ((staging_dir / "inference_v2.py").is_file() or (staging_dir / "inference.py").is_file()):
                        raise RuntimeError("下载的插件文件不完整，请重试")
                    if plugin_dir.exists():
                        shutil.rmtree(plugin_dir, ignore_errors=True)
                    shutil.move(str(staging_dir), str(plugin_dir))
                    cloned_ok = True
                    break
                except Exception as exc:
                    last_err = str(exc).strip()[-300:] or "插件下载失败"
                    shutil.rmtree(staging_dir, ignore_errors=True)
        finally:
            if not cloned_ok:
                shutil.rmtree(staging_dir, ignore_errors=True)
        if not cloned_ok:
            raise RuntimeError(f"Seed-VC 下载失败：{last_err}")

    # 2. 创建独立虚拟环境
    if not py_exe.is_file():
        if progress_cb:
            progress_cb("正在创建独立运行环境...", 32)
        venv_dir = plugin_dir / ".venv"
        if uv_cmd:
            py_target = sys.executable if sys.version_info[:2] == (3, 10) else "3.10"
            cmd = [uv_cmd, "venv", "--python", py_target, str(venv_dir)]
        else:
            cmd = [sys.executable, "-m", "venv", str(venv_dir)]
        res = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=180, env=env)
        if res.returncode != 0:
            err = (res.stderr or res.stdout or "运行环境创建失败").strip()[-300:]
            raise RuntimeError(f"创建运行环境失败：{err}")

    # 3. 安装 PyTorch（不锁死版本，兼容 CUDA / MPS / CPU；支持镜像 403 自动回退）
    if progress_cb:
        progress_cb("正在安装核心计算组件 (PyTorch)...", 48)
    _run_pip_install_with_fallback(
        py_exe=py_exe,
        uv_cmd=uv_cmd,
        pip_args=["torch", "torchaudio"],
        env=env,
        label="Seed-VC PyTorch 安装",
        progress_cb=progress_cb,
        progress_pct=48,
        timeout=900,
    )

    # 4. 安装过滤后的插件依赖
    if progress_cb:
        progress_cb("正在安装插件所需组件...", 72)
    req_file = _build_filtered_seed_vc_requirements(plugin_dir)
    _run_pip_install_with_fallback(
        py_exe=py_exe,
        uv_cmd=uv_cmd,
        pip_args=["-r", str(req_file)],
        env=env,
        label="Seed-VC 依赖安装",
        progress_cb=progress_cb,
        progress_pct=72,
        timeout=900,
    )

    # 5. 验证核心依赖可导入
    if progress_cb:
        progress_cb("正在检查运行环境...", 92)
    chk = subprocess.run(
        [str(py_exe), "-c", "import torch, torchaudio, yaml, soundfile, hydra"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
    )
    if chk.returncode != 0:
        err = (chk.stderr or chk.stdout or "环境检查失败").strip()[-300:]
        raise RuntimeError(f"Seed-VC 环境检查未通过：{err}")

    status = get_seed_vc_status({"seed_vc_plugin_dir": str(plugin_dir), "seed_vc_python": str(py_exe)})
    if progress_cb:
        progress_cb("Seed-VC 插件安装完成，首次使用时将自动下载模型", 100)
    return status


def build_seed_vc_command(
    plugin_dir: Path,
    py_exe: Path,
    source_wav: Path,
    target_wav: Path,
    out_dir: Path,
    params: Dict[str, Any],
    hw: Dict[str, Any],
) -> List[str]:
    """构建严格参数化的 Seed-VC 子进程命令（无 shell 拼接，可直接单测）。"""
    mode = (params.get("seed_vc_mode") or "v2").strip().lower()
    has_v2 = (plugin_dir / "inference_v2.py").is_file()
    has_v1 = (plugin_dir / "inference.py").is_file()

    steps = max(4, min(60, int(params.get("seed_vc_steps", 25))))
    length_adjust = max(0.5, min(2.0, float(params.get("seed_vc_length_adjust", 1.0))))
    intel_cfg = max(0.0, min(2.0, float(params.get("seed_vc_intelligibility_cfg", 0.7))))
    sim_cfg = max(0.0, min(2.0, float(params.get("seed_vc_similarity_cfg", 0.7))))
    convert_style = bool(params.get("seed_vc_convert_style", False))
    f0_condition = bool(params.get("seed_vc_f0_condition", False))
    auto_f0_adjust = bool(params.get("seed_vc_auto_f0_adjust", False))
    semi_tone_shift = max(-24, min(24, int(params.get("seed_vc_semi_tone_shift", 0))))
    use_fp16 = bool(hw.get("is_gpu", False))

    use_v2 = (mode == "v2" and has_v2) or (not has_v1 and has_v2)
    if use_v2:
        return [
            str(py_exe),
            str(plugin_dir / "inference_v2.py"),
            "--source", str(source_wav.resolve()),
            "--target", str(target_wav.resolve()),
            "--output", str(out_dir.resolve()),
            "--diffusion-steps", str(steps),
            "--length-adjust", f"{length_adjust:.2f}",
            "--intelligibility-cfg-rate", f"{intel_cfg:.2f}",
            "--similarity-cfg-rate", f"{sim_cfg:.2f}",
            "--convert-style", "true" if convert_style else "false",
        ]

    if not has_v1:
        raise FileNotFoundError("Seed-VC 插件目录不完整，缺少主程序文件")

    return [
        str(py_exe),
        str(plugin_dir / "inference.py"),
        "--source", str(source_wav.resolve()),
        "--target", str(target_wav.resolve()),
        "--output", str(out_dir.resolve()),
        "--diffusion-steps", str(steps),
        "--length-adjust", f"{length_adjust:.2f}",
        "--inference-cfg-rate", f"{sim_cfg:.2f}",
        "--f0-condition", "true" if f0_condition else "false",
        "--auto-f0-adjust", "true" if auto_f0_adjust else "false",
        "--semi-tone-shift", str(semi_tone_shift),
        "--fp16", "True" if use_fp16 else "False",
    ]


_HF_ENDPOINT_ERROR_MARKERS = (
    "couldn't connect to",
    "localentrynotfounderror",
    "offline mode",
    "maxretryerror",
    "connectionerror",
    "connecttimeout",
    "readtimeout",
    "proxyerror",
    "sslerror",
    "308 permanent redirect",
    "huggingface_hub.errors",
    "failed to resolve",
)


def _is_hf_endpoint_error(text: str) -> bool:
    low = (text or "").lower()
    return any(marker in low for marker in _HF_ENDPOINT_ERROR_MARKERS)


def _resolve_hf_endpoint_candidates(primary_endpoint: str) -> List[str]:
    clean = (primary_endpoint or "").strip().rstrip("/")
    if not clean or clean == "https://huggingface.co":
        return ["https://huggingface.co", "https://hf-mirror.com"]
    return [clean, "https://huggingface.co"]


def convert_seed_vc(
    source_wav: Path,
    target_wav: Path,
    output_wav: Path,
    config: Dict[str, Any],
    hw: Dict[str, Any],
    ffmpeg_dir: Optional[str] = None,
    progress_cb: ProgressCb = None,
) -> Dict[str, Any]:
    """通过独立子进程调用外部 Seed-VC 插件执行声线重配。"""
    status = get_seed_vc_status(config)
    if not status["ready"]:
        raise RuntimeError("Seed-VC 插件尚未就绪，请先在插件设置中安装或指定本地路径")

    plugin_dir = Path(status["plugin_dir"])
    py_exe = Path(status["python_path"])

    env = os.environ.copy()
    env.setdefault("HF_ENDPOINT", os.environ.get("HF_ENDPOINT", "https://hf-mirror.com"))
    env["PYTORCH_ENABLE_MPS_FALLBACK"] = "1"
    env.setdefault("TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD", "1")
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["HF_HUB_DISABLE_TELEMETRY"] = "1"
    if ffmpeg_dir:
        env["PATH"] = str(ffmpeg_dir) + os.pathsep + env.get("PATH", "")

    hf_candidates = _resolve_hf_endpoint_candidates(env.get("HF_ENDPOINT", "https://hf-mirror.com"))
    active_env = dict(env, HF_ENDPOINT=hf_candidates[0])

    def _run_cmd(cmd: List[str], run_env: Dict[str, str]) -> subprocess.CompletedProcess:
        return subprocess.run(
            cmd,
            cwd=str(plugin_dir),
            env=run_env,
            stdin=subprocess.DEVNULL,
            shell=False,
            capture_output=True,
            text=True,
            timeout=1800,
        )

    with tempfile.TemporaryDirectory(prefix="cgo_seedvc_") as tmp_dir_str:
        out_dir = Path(tmp_dir_str)
        cmd = build_seed_vc_command(plugin_dir, py_exe, source_wav, target_wav, out_dir, config, hw)
        is_v2_cmd = "inference_v2.py" in cmd[1]
        if progress_cb:
            mode_label = "Seed-VC v2" if is_v2_cmd else "Seed-VC v1"
            progress_cb(f"正在使用 {mode_label} 转换声线...", 30)

        res = _run_cmd(cmd, active_env)
        if (
            res.returncode != 0
            and len(hf_candidates) > 1
            and _is_hf_endpoint_error(f"{res.stderr}\n{res.stdout}")
        ):
            prev_ep, next_ep = hf_candidates[0], hf_candidates[1]
            active_env = dict(env, HF_ENDPOINT=next_ep)
            print(f"[CGo Voice · Seed-VC] HF 端点 {prev_ep} 连接异常，自动切换至 {next_ep} 重试...")
            if progress_cb:
                progress_cb(f"HF 镜像节点暂不可用，正在自动切换至 {next_ep} 下载模型并重试...", 35)
            res = _run_cmd(cmd, active_env)

        # CPU 环境上 inference_v2.py 上游硬编码 float16，若失败且存在 inference.py 则自动回退 --fp16 False
        if (
            res.returncode != 0
            and is_v2_cmd
            and not hw.get("is_gpu", False)
            and status["has_v1"]
        ):
            combined_err = f"{res.stderr}\n{res.stdout}".lower()
            if any(k in combined_err for k in ("half", "float16", "fp16", "not implemented for 'half'")):
                print("[CGo Voice · Seed-VC] CPU 不支持 v2 float16，自动回退至 v1 --fp16 False")
                if progress_cb:
                    progress_cb("当前 CPU 不支持 v2 模式，已自动切换至兼容模式继续转换...", 45)
                fb_params = dict(config)
                fb_params["seed_vc_mode"] = "v1_f0"
                cmd = build_seed_vc_command(plugin_dir, py_exe, source_wav, target_wav, out_dir, fb_params, hw)
                res = _run_cmd(cmd, active_env)
                is_v2_cmd = False

        if res.returncode != 0:
            tail = ((res.stderr or "") + "\n" + (res.stdout or "")).strip()[-600:]
            raise RuntimeError(f"Seed-VC 转换失败：{tail}")

        wavs = sorted(out_dir.glob("*.wav"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not wavs:
            raise RuntimeError("Seed-VC 未生成音频文件，请检查插件配置后重试")

        output_wav.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(wavs[0], output_wav)

    duration = 0.0
    sr = 22050
    try:
        with wave.open(str(output_wav), "rb") as wf:
            sr = wf.getframerate()
            duration = round(wf.getnframes() / float(sr), 2) if sr else 0.0
    except Exception:
        pass

    if progress_cb:
        progress_cb("声线转换完成", 100)
    return {
        "engine": "seed-vc",
        "mode": "v2" if is_v2_cmd else "v1_f0",
        "device": hw.get("device", "cpu"),
        "sample_rate": sr,
        "duration": duration,
        "chunks": 1,
    }


def _release_idle_gpu_cache() -> None:
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        if hasattr(torch, "mps") and hasattr(torch.mps, "empty_cache"):
            torch.mps.empty_cache()
    except Exception:
        pass


def convert_voice_audio(
    source_wav: Path,
    target_wav: Path,
    output_wav: Path,
    engine: str,
    config: Dict[str, Any],
    hw: Dict[str, Any],
    ffmpeg_dir: Optional[str] = None,
    progress_cb: ProgressCb = None,
) -> Dict[str, Any]:
    """双引擎统一声线重配入口：'chatterbox' (内置 MIT) | 'seed-vc' (外挂 GPL-3.0)。"""
    selected = (engine or config.get("vc_engine") or "chatterbox").strip().lower()
    if selected == "seed-vc":
        # 切换外挂进程前卸载内置 VC 模型并释放本进程空闲显存，避免双进程显存争抢
        chatterbox_vc_engine.unload()
        _release_idle_gpu_cache()
        return convert_seed_vc(
            source_wav=source_wav,
            target_wav=target_wav,
            output_wav=output_wav,
            config=config,
            hw=hw,
            ffmpeg_dir=ffmpeg_dir,
            progress_cb=progress_cb,
        )

    return chatterbox_vc_engine.convert(
        source_wav=source_wav,
        target_wav=target_wav,
        output_wav=output_wav,
        device=hw.get("device", "cpu"),
        n_cfm_timesteps=int(config.get("chatterbox_steps", 10)),
        max_chunk_sec=float(config.get("chatterbox_chunk_sec", 20.0)),
        progress_cb=progress_cb,
    )
