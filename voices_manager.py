import os
import json
import shutil
import threading
import uuid
from copy import deepcopy
from datetime import date
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
VOICES_DIR = BASE_DIR / "voices"
VOICES_JSON = VOICES_DIR / "voices.json"

DEFAULT_VOICES = [
    {
        "id": "preset_gentle_female",
        "name": "知性温婉·若澜 (示例)",
        "category": "female",
        "prompt_text": "这是一个测试音频，用于克隆出自然温和的中文声音。",
        "audio_filename": "sample_female.wav",
        "is_preset": True,
        "created_at": "2026-10-12"
    },
    {
        "id": "preset_calm_male",
        "name": "沉稳故事·泽宇 (示例)",
        "category": "male",
        "prompt_text": "夜色渐深，城市的霓虹依然闪烁着温暖的光芒。",
        "audio_filename": "sample_male.wav",
        "is_preset": True,
        "created_at": "2026-10-12"
    }
]


class VoiceManager:
    def __init__(self):
        self._lock = threading.Lock()
        VOICES_DIR.mkdir(parents=True, exist_ok=True)
        if not VOICES_JSON.exists():
            self._save_voices(deepcopy(DEFAULT_VOICES))

    def _load_voices(self):
        try:
            with open(VOICES_JSON, "r", encoding="utf-8") as f:
                data = json.load(f)
                if not isinstance(data, list):
                    return []
                valid = []
                for v in data:
                    if not isinstance(v, dict):
                        continue
                    if v.get("is_preset", False):
                        valid.append(v)
                    else:
                        fname = v.get("audio_filename", "")
                        if isinstance(fname, str) and fname and (VOICES_DIR / fname).is_file():
                            valid.append(v)
                return valid
        except Exception:
            return []

    def _save_voices(self, voices):
        VOICES_DIR.mkdir(parents=True, exist_ok=True)
        tmp_path = VOICES_DIR / f".voices_{uuid.uuid4().hex[:8]}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(voices, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, VOICES_JSON)

    def get_all(self):
        with self._lock:
            return self._load_voices()

    def get_by_id(self, voice_id: str):
        with self._lock:
            for v in self._load_voices():
                if v["id"] == voice_id:
                    return v
            return None

    def add_custom_voice(self, name: str, prompt_text: str, audio_file_path: Path):
        voice_id = f"custom_{uuid.uuid4().hex[:8]}"
        dest_filename = f"{voice_id}.wav"
        dest_path = VOICES_DIR / dest_filename

        shutil.copy2(audio_file_path, dest_path)

        voice_meta = {
            "id": voice_id,
            "name": name,
            "category": "custom",
            "prompt_text": prompt_text,
            "audio_filename": dest_filename,
            "is_preset": False,
            "created_at": date.today().isoformat()
        }

        with self._lock:
            voices = self._load_voices()
            voices.insert(0, voice_meta)
            self._save_voices(voices)
        return voice_meta

    def delete_voice(self, voice_id: str):
        with self._lock:
            voices = self._load_voices()
            for i, v in enumerate(voices):
                if v["id"] == voice_id:
                    if not v.get("is_preset", False):
                        audio_path = VOICES_DIR / v.get("audio_filename", "")
                        if audio_path.exists():
                            try:
                                audio_path.unlink()
                            except Exception:
                                pass
                    del voices[i]
                    self._save_voices(voices)
                    return True
            return False

    def clear_custom_voices(self):
        with self._lock:
            voices = self._load_voices()
            kept = []
            for v in voices:
                if v.get("is_preset", False):
                    kept.append(v)
                else:
                    audio_path = VOICES_DIR / v.get("audio_filename", "")
                    if audio_path.exists():
                        try:
                            audio_path.unlink()
                        except Exception:
                            pass
            self._save_voices(kept)
            return kept

    def reset_default_voices(self):
        with self._lock:
            voices = self._load_voices()
            for v in voices:
                if not v.get("is_preset", False):
                    audio_path = VOICES_DIR / v.get("audio_filename", "")
                    if audio_path.exists():
                        try:
                            audio_path.unlink()
                        except Exception:
                            pass
            defaults = deepcopy(DEFAULT_VOICES)
            self._save_voices(defaults)
            return defaults
