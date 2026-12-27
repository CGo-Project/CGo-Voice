"""
CGo Voice - 声线重配 (VC) 与 TTS 语气停顿矫正配置与资产管理器
严格遵循本地优先原则，所有配置与校准录音仅保存在 calibrations/ 目录。
"""

import json
import os
import re
import shutil
import threading
import time
import uuid
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, Optional

BASE_DIR = Path(__file__).resolve().parent
CALIBRATIONS_DIR = BASE_DIR / "calibrations"
VC_CONFIG_FILE = CALIBRATIONS_DIR / "calibration_config.json"
PLUGINS_DIR = BASE_DIR / "plugins"

GLOBAL_GUIDE_ID = "global_guide"
GLOBAL_GUIDE_FILENAME = "global_guide.wav"

_CAL_ID_RE = re.compile(r"^(?:global_guide|node_cal_[A-Za-z0-9]+)$")
_NODE_CAL_ID_RE = re.compile(r"^node_cal_[A-Za-z0-9]+$")

DEFAULT_VC_CONFIG: Dict[str, Any] = {
    "global_enabled": False,
    "global_audio_filename": "",
    "global_prompt_text": "",
    "global_audio_duration": 0.0,
    "vc_engine": "chatterbox",        # "chatterbox" | "seed-vc"
    "chatterbox_steps": 10,           # 4~30
    "chatterbox_chunk_sec": 20.0,     # 10~28
    "seed_vc_mode": "v2",             # "v2" | "v1_f0"
    "seed_vc_steps": 25,              # 4~60
    "seed_vc_length_adjust": 1.0,     # 0.5~2.0
    "seed_vc_intelligibility_cfg": 0.7,
    "seed_vc_similarity_cfg": 0.7,
    "seed_vc_convert_style": False,
    "seed_vc_f0_condition": False,
    "seed_vc_auto_f0_adjust": False,
    "seed_vc_semi_tone_shift": 0,
    "seed_vc_plugin_dir": "",         # 为空时默认检测 BASE_DIR/plugins/seed-vc
    "seed_vc_python": "",             # 为空时默认检测 plugin_dir/.venv/{bin,Scripts}/python
}

_config_lock = threading.Lock()


def _ensure_dirs() -> None:
    CALIBRATIONS_DIR.mkdir(parents=True, exist_ok=True)


def _clamp_float(value: Any, low: float, high: float, default: float) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    if num != num:  # NaN
        return default
    return max(low, min(high, num))


def _clamp_int(value: Any, low: int, high: int, default: int) -> int:
    try:
        num = int(round(float(value)))
    except (TypeError, ValueError):
        return default
    return max(low, min(high, num))


def _as_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("1", "true", "yes", "on"):
            return True
        if low in ("0", "false", "no", "off"):
            return False
    return default


def _sanitize_config(raw: Dict[str, Any]) -> Dict[str, Any]:
    cfg = deepcopy(DEFAULT_VC_CONFIG)
    if not isinstance(raw, dict):
        return cfg

    if raw.get("vc_engine") in ("chatterbox", "seed-vc"):
        cfg["vc_engine"] = raw["vc_engine"]
    if raw.get("seed_vc_mode") in ("v2", "v1_f0"):
        cfg["seed_vc_mode"] = raw["seed_vc_mode"]

    cfg["global_enabled"] = _as_bool(raw.get("global_enabled"), False)
    fn = raw.get("global_audio_filename")
    if isinstance(fn, str) and fn == GLOBAL_GUIDE_FILENAME:
        cfg["global_audio_filename"] = fn
    else:
        cfg["global_audio_filename"] = ""

    prompt = raw.get("global_prompt_text")
    cfg["global_prompt_text"] = prompt.strip() if isinstance(prompt, str) else ""
    cfg["global_audio_duration"] = round(
        _clamp_float(raw.get("global_audio_duration"), 0.0, 36000.0, 0.0), 2
    )

    cfg["chatterbox_steps"] = _clamp_int(raw.get("chatterbox_steps"), 4, 30, 10)
    cfg["chatterbox_chunk_sec"] = round(
        _clamp_float(raw.get("chatterbox_chunk_sec"), 10.0, 28.0, 20.0), 1
    )
    cfg["seed_vc_steps"] = _clamp_int(raw.get("seed_vc_steps"), 4, 60, 25)
    cfg["seed_vc_length_adjust"] = round(
        _clamp_float(raw.get("seed_vc_length_adjust"), 0.5, 2.0, 1.0), 2
    )
    cfg["seed_vc_intelligibility_cfg"] = round(
        _clamp_float(raw.get("seed_vc_intelligibility_cfg"), 0.0, 2.0, 0.7), 2
    )
    cfg["seed_vc_similarity_cfg"] = round(
        _clamp_float(raw.get("seed_vc_similarity_cfg"), 0.0, 2.0, 0.7), 2
    )
    cfg["seed_vc_convert_style"] = _as_bool(raw.get("seed_vc_convert_style"), False)
    cfg["seed_vc_f0_condition"] = _as_bool(raw.get("seed_vc_f0_condition"), False)
    cfg["seed_vc_auto_f0_adjust"] = _as_bool(raw.get("seed_vc_auto_f0_adjust"), False)
    cfg["seed_vc_semi_tone_shift"] = _clamp_int(raw.get("seed_vc_semi_tone_shift"), -24, 24, 0)

    plugin_dir = raw.get("seed_vc_plugin_dir")
    cfg["seed_vc_plugin_dir"] = plugin_dir.strip() if isinstance(plugin_dir, str) else ""
    plugin_py = raw.get("seed_vc_python")
    cfg["seed_vc_python"] = plugin_py.strip() if isinstance(plugin_py, str) else ""

    # 若全局范本文件实际缺失，自动关闭开关避免推理报错
    if cfg["global_audio_filename"]:
        guide_path = CALIBRATIONS_DIR / cfg["global_audio_filename"]
        if not guide_path.is_file():
            cfg["global_audio_filename"] = ""
            cfg["global_enabled"] = False
            cfg["global_audio_duration"] = 0.0
    else:
        cfg["global_enabled"] = False

    return cfg


def _load_unlocked() -> Dict[str, Any]:
    _ensure_dirs()
    if not VC_CONFIG_FILE.exists():
        return deepcopy(DEFAULT_VC_CONFIG)
    try:
        data = json.loads(VC_CONFIG_FILE.read_text(encoding="utf-8"))
        return _sanitize_config(data)
    except Exception:
        return deepcopy(DEFAULT_VC_CONFIG)


def _save_unlocked(cfg: Dict[str, Any]) -> None:
    _ensure_dirs()
    tmp_path = VC_CONFIG_FILE.with_name(f".calibration_config_{uuid.uuid4().hex[:8]}.tmp")
    payload = json.dumps(cfg, ensure_ascii=False, indent=2)
    with open(tmp_path, "w", encoding="utf-8") as f:
        f.write(payload)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_path, VC_CONFIG_FILE)


def get_vc_config() -> Dict[str, Any]:
    """读取当前 VC 与 TTS 语气矫正配置（带安全校验与副本返回）。"""
    with _config_lock:
        cfg = _load_unlocked()
    return cfg


def update_vc_config(patch: Dict[str, Any], allow_plugin_paths: bool = False) -> Dict[str, Any]:
    """按白名单合并更新并持久化 VC 与 TTS 矫正配置（默认禁止修改插件可执行路径）。"""
    if not isinstance(patch, dict):
        return get_vc_config()
    blocked_keys = {"global_audio_filename", "global_audio_duration"}
    if not allow_plugin_paths:
        blocked_keys.update({"seed_vc_plugin_dir", "seed_vc_python"})
    allowed_keys = set(DEFAULT_VC_CONFIG.keys()) - blocked_keys
    with _config_lock:
        current = _load_unlocked()
        for k, v in patch.items():
            if k in allowed_keys:
                current[k] = v
        sanitized = _sanitize_config(current)
        _save_unlocked(sanitized)
        return sanitized


def save_global_calibration_audio(
    wav_path: Path,
    prompt_text: str,
    duration: float = 0.0,
    enabled: Optional[bool] = True,
) -> Dict[str, Any]:
    """保存全局语气与停顿矫正示范录音并原子更新配置。"""
    _ensure_dirs()
    if not wav_path.exists():
        raise FileNotFoundError(f"示范音频文件不存在: {wav_path}")

    dst = CALIBRATIONS_DIR / GLOBAL_GUIDE_FILENAME
    tmp_dst = CALIBRATIONS_DIR / f".global_guide_{uuid.uuid4().hex[:8]}.tmp"
    shutil.copy2(wav_path, tmp_dst)
    os.replace(tmp_dst, dst)

    with _config_lock:
        current = _load_unlocked()
        current["global_audio_filename"] = GLOBAL_GUIDE_FILENAME
        current["global_prompt_text"] = (prompt_text or "").strip()
        current["global_audio_duration"] = round(max(0.0, float(duration or 0.0)), 2)
        if enabled is not None:
            current["global_enabled"] = bool(enabled)
        sanitized = _sanitize_config(current)
        _save_unlocked(sanitized)
        return sanitized


def clear_global_calibration() -> Dict[str, Any]:
    """清除全局矫正范本音频并关闭全局矫正开关。"""
    _ensure_dirs()
    guide_path = CALIBRATIONS_DIR / GLOBAL_GUIDE_FILENAME
    if guide_path.exists():
        try:
            guide_path.unlink(missing_ok=True)
        except OSError:
            pass
    with _config_lock:
        current = _load_unlocked()
        current["global_enabled"] = False
        current["global_audio_filename"] = ""
        current["global_prompt_text"] = ""
        current["global_audio_duration"] = 0.0
        sanitized = _sanitize_config(current)
        _save_unlocked(sanitized)
        return sanitized


def save_node_calibration_audio(
    wav_path: Path,
    label: str = "",
    duration: float = 0.0,
) -> Dict[str, Any]:
    """保存节点/短语级实录精确矫正音频，返回唯一 ID 与访问路径。"""
    _ensure_dirs()
    if not wav_path.exists():
        raise FileNotFoundError(f"矫正音频文件不存在: {wav_path}")

    cal_id = f"node_cal_{uuid.uuid4().hex[:8]}"
    filename = f"{cal_id}.wav"
    dst = CALIBRATIONS_DIR / filename
    shutil.copy2(wav_path, dst)

    return {
        "calibration_audio_id": cal_id,
        "audio_filename": filename,
        "audio_url": f"/calibrations/{filename}",
        "duration": round(max(0.0, float(duration or 0.0)), 2),
        "label": (label or "").strip(),
        "created_at": int(time.time()),
    }


def resolve_calibration_wav(cal_id: Optional[str]) -> Optional[Path]:
    """严格校验校准音频 ID 并返回对应本地 WAV 路径，防路径穿越。"""
    if not cal_id or not isinstance(cal_id, str):
        return None
    clean_id = cal_id.strip()
    if not _CAL_ID_RE.fullmatch(clean_id):
        return None
    cal_root = CALIBRATIONS_DIR.resolve()
    target = (CALIBRATIONS_DIR / f"{clean_id}.wav").resolve()
    if target.parent != cal_root or not target.is_file():
        return None
    return target


def delete_node_calibration_audio(cal_id: str) -> bool:
    """删除指定的节点实录矫正音频（仅允许 node_cal_*）。"""
    if not cal_id or not isinstance(cal_id, str):
        return False
    clean_id = cal_id.strip()
    if not _NODE_CAL_ID_RE.fullmatch(clean_id):
        return False
    cal_root = CALIBRATIONS_DIR.resolve()
    target = (CALIBRATIONS_DIR / f"{clean_id}.wav").resolve()
    if target.parent != cal_root or not target.is_file():
        return False
    try:
        target.unlink()
        return True
    except OSError:
        return False
