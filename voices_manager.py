import os
import json
import shutil
import uuid
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
VOICES_DIR = BASE_DIR / "voices"
VOICES_JSON = VOICES_DIR / "voices.json"

class VoiceManager:
    def __init__(self):
        VOICES_DIR.mkdir(parents=True, exist_ok=True)
        if not VOICES_JSON.exists():
            # 初始化默认音色列表
            default_voices = [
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
            self._save_voices(default_voices)

    def _load_voices(self):
        try:
            with open(VOICES_JSON, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []

    def _save_voices(self, voices):
        with open(VOICES_JSON, "w", encoding="utf-8") as f:
            json.dump(voices, f, ensure_ascii=False, indent=2)

    def get_all(self):
        return self._load_voices()

    def get_by_id(self, voice_id: str):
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
            "created_at": "刚刚"
        }
        
        voices = self._load_voices()
        voices.insert(0, voice_meta)
        self._save_voices(voices)
        return voice_meta

    def delete_voice(self, voice_id: str):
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
        self.clear_custom_voices()
        default_voices = [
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
        self._save_voices(default_voices)
        return default_voices

