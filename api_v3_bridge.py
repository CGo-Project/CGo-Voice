"""CGo-Voice Map 3.0 Storyboard Sync Bridge & Bounded Voice Job Tracker.

Pure standard-library module implementing the Phase 3/4 storyboard cue alignment
and voice synthesis job lifecycle contract without modifying voices/ or outputs/.
"""

from __future__ import annotations

import copy
import hashlib
import json
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

STATUS_READY = "READY"
STATUS_MODEL_NOT_READY = "MODEL_NOT_READY"

JOB_STATUS_QUEUED = "QUEUED"
JOB_STATUS_RUNNING = "RUNNING"
JOB_STATUS_COMPLETED = "COMPLETED"
JOB_STATUS_CANCELLED = "CANCELLED"
JOB_STATUS_EXPIRED = "EXPIRED"
JOB_STATUS_FAILED = "FAILED"
JOB_STATUS_MODEL_NOT_READY = "MODEL_NOT_READY"

TERMINAL_JOB_STATUSES = frozenset({
    JOB_STATUS_COMPLETED,
    JOB_STATUS_CANCELLED,
    JOB_STATUS_EXPIRED,
    JOB_STATUS_FAILED,
})

VALID_JOB_TRANSITIONS: Dict[str, frozenset[str]] = {
    JOB_STATUS_QUEUED: frozenset({JOB_STATUS_RUNNING, JOB_STATUS_CANCELLED, JOB_STATUS_EXPIRED, JOB_STATUS_FAILED}),
    JOB_STATUS_RUNNING: frozenset({JOB_STATUS_COMPLETED, JOB_STATUS_CANCELLED, JOB_STATUS_EXPIRED, JOB_STATUS_FAILED}),
    JOB_STATUS_MODEL_NOT_READY: frozenset({JOB_STATUS_QUEUED, JOB_STATUS_CANCELLED, JOB_STATUS_EXPIRED}),
    JOB_STATUS_COMPLETED: frozenset({JOB_STATUS_EXPIRED}),
    JOB_STATUS_CANCELLED: frozenset({JOB_STATUS_EXPIRED}),
    JOB_STATUS_FAILED: frozenset({JOB_STATUS_EXPIRED}),
    JOB_STATUS_EXPIRED: frozenset(),
}


def _extract_timestamp_ms(keyframe: Mapping[str, Any], index: int) -> int:
    if "timestamp_ms" in keyframe and keyframe["timestamp_ms"] is not None:
        raw = keyframe["timestamp_ms"]
        if isinstance(raw, bool) or not isinstance(raw, (int, float)) or raw < 0:
            raise ValueError(f"Keyframe[{index}] has invalid timestamp_ms: {raw!r}")
        return int(round(raw))
    if "time_s" in keyframe and keyframe["time_s"] is not None:
        raw = keyframe["time_s"]
        if isinstance(raw, bool) or not isinstance(raw, (int, float)) or raw < 0:
            raise ValueError(f"Keyframe[{index}] has invalid time_s: {raw!r}")
        return int(round(raw * 1000.0))
    raise ValueError(f"Keyframe[{index}] is missing required 'timestamp_ms' or 'time_s'")


def _normalize_keyframe(
    keyframe: Mapping[str, Any],
    index: int,
    default_cue_duration_ms: int,
) -> Dict[str, Any]:
    if not isinstance(keyframe, Mapping):
        raise ValueError(f"Keyframe[{index}] must be a mapping")

    timestamp_ms = _extract_timestamp_ms(keyframe, index)
    station_urn = str(keyframe.get("station_urn") or "").strip() or None
    zh_text = str(keyframe.get("zh") or keyframe.get("text_zh") or keyframe.get("text") or "").strip()
    en_text = str(keyframe.get("en") or keyframe.get("text_en") or "").strip()

    if not zh_text and not en_text:
        if station_urn:
            station_slug = station_urn.rsplit(":", 1)[-1]
            zh_text = f"下一站，{station_slug}。"
            en_text = f"Next station, {station_slug}."
        else:
            raise ValueError(f"Keyframe[{index}] must provide 'zh', 'en', 'text', or 'station_urn'")

    raw_duration = keyframe.get("duration_ms", default_cue_duration_ms)
    if isinstance(raw_duration, bool) or not isinstance(raw_duration, (int, float)) or raw_duration <= 0:
        raise ValueError(f"Keyframe[{index}] has invalid duration_ms: {raw_duration!r}")

    return {
        "original_index": index,
        "timestamp_ms": timestamp_ms,
        "duration_ms": int(round(raw_duration)),
        "station_urn": station_urn,
        "zh": zh_text,
        "en": en_text,
        "cue_id": str(keyframe.get("cue_id") or f"cue-{index + 1:03d}"),
    }


def build_voice_storyboard_plan(
    keyframes: Sequence[Mapping[str, Any]],
    voice_id: str,
    models_ready: bool = True,
    *,
    language_mode: str = "bilingual",
    default_cue_duration_ms: int = 2800,
) -> Dict[str, Any]:
    """Validate storyboard keyframes, generate a deterministic idempotency_key,
    align audio cues to keyframe timestamps, and honestly degrade when local models
    are unavailable without losing the editable bilingual script & cue sheet.
    """
    if not isinstance(voice_id, str) or not voice_id.strip():
        raise ValueError("voice_id must be a non-empty string")
    if not isinstance(keyframes, Sequence) or isinstance(keyframes, (str, bytes)) or len(keyframes) == 0:
        raise ValueError("keyframes must be a non-empty sequence of keyframe mappings")
    if isinstance(default_cue_duration_ms, bool) or not isinstance(default_cue_duration_ms, int) or default_cue_duration_ms <= 0:
        raise ValueError("default_cue_duration_ms must be a positive integer")

    clean_voice_id = voice_id.strip()
    normalized = [
        _normalize_keyframe(kf, idx, default_cue_duration_ms)
        for idx, kf in enumerate(keyframes)
    ]
    normalized.sort(key=lambda item: (item["timestamp_ms"], item["original_index"]))

    fingerprint_payload = {
        "voice_id": clean_voice_id,
        "language_mode": language_mode,
        "keyframes": [
            {
                "timestamp_ms": item["timestamp_ms"],
                "duration_ms": item["duration_ms"],
                "station_urn": item["station_urn"],
                "zh": item["zh"],
                "en": item["en"],
            }
            for item in normalized
        ],
    }
    canonical = json.dumps(fingerprint_payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    idempotency_key = hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    cues: List[Dict[str, Any]] = []
    script_lines: List[Dict[str, Any]] = []

    for idx, item in enumerate(normalized):
        start_ms = item["timestamp_ms"]
        desired_end_ms = start_ms + item["duration_ms"]
        overlap_clamped = False

        if idx + 1 < len(normalized):
            next_start_ms = normalized[idx + 1]["timestamp_ms"]
            if desired_end_ms > next_start_ms:
                end_ms = max(start_ms, next_start_ms)
                overlap_clamped = True
            else:
                end_ms = desired_end_ms
        else:
            end_ms = desired_end_ms

        actual_duration_ms = end_ms - start_ms
        cue_id = item["cue_id"]

        cue = {
            "cue_index": idx,
            "cue_id": cue_id,
            "station_urn": item["station_urn"],
            "voice_id": clean_voice_id,
            "start_ms": start_ms,
            "end_ms": end_ms,
            "duration_ms": actual_duration_ms,
            "overlap_clamped": overlap_clamped,
            "zh_text": item["zh"],
            "en_text": item["en"],
            "bilingual_script": {
                "zh": item["zh"],
                "en": item["en"],
                "editable": True,
            },
        }
        cues.append(cue)
        script_lines.append({
            "cue_index": idx,
            "cue_id": cue_id,
            "station_urn": item["station_urn"],
            "start_ms": start_ms,
            "end_ms": end_ms,
            "zh": item["zh"],
            "en": item["en"],
            "editable": True,
        })

    timeline_duration_ms = cues[-1]["end_ms"] if cues else 0
    script_sheet = {
        "editable": True,
        "language_mode": language_mode,
        "voice_id": clean_voice_id,
        "lines": script_lines,
    }

    if not models_ready:
        return {
            "status": STATUS_MODEL_NOT_READY,
            "synthesis_ready": False,
            "voice_id": clean_voice_id,
            "language_mode": language_mode,
            "idempotency_key": idempotency_key,
            "timeline_duration_ms": timeline_duration_ms,
            "cues": cues,
            "script_sheet": script_sheet,
            "audio_artifacts": [],
            "warning": "Local voice synthesis models are not ready; editable bilingual script and cue sheet are preserved.",
        }

    return {
        "status": STATUS_READY,
        "synthesis_ready": True,
        "voice_id": clean_voice_id,
        "language_mode": language_mode,
        "idempotency_key": idempotency_key,
        "timeline_duration_ms": timeline_duration_ms,
        "cues": cues,
        "script_sheet": script_sheet,
        "audio_artifacts": [],
        "warning": None,
    }


class VoiceJobTracker:
    """Bounded in-memory voice job registry supporting idempotent creation,
    explicit cancellation state machine, and TTL artifact expiration.
    """

    def __init__(
        self,
        *,
        max_jobs: int = 256,
        default_ttl_seconds: float = 3600.0,
        clock: Optional[Callable[[], float]] = None,
    ) -> None:
        if isinstance(max_jobs, bool) or not isinstance(max_jobs, int) or max_jobs < 1:
            raise ValueError("max_jobs must be an integer >= 1")
        if isinstance(default_ttl_seconds, bool) or not isinstance(default_ttl_seconds, (int, float)) or default_ttl_seconds <= 0:
            raise ValueError("default_ttl_seconds must be > 0")

        self.max_jobs = max_jobs
        self.default_ttl_seconds = float(default_ttl_seconds)
        self._clock = clock or time.time
        self._jobs: Dict[str, Dict[str, Any]] = {}
        self._idempotency_index: Dict[str, str] = {}
        self._seq = 0

    def _evict_if_full(self) -> None:
        while len(self._jobs) >= self.max_jobs:
            # Prefer evicting oldest expired/terminal job first, else oldest job overall
            victim_id = next(
                (jid for jid, job in self._jobs.items() if job["status"] in TERMINAL_JOB_STATUSES),
                next(iter(self._jobs)),
            )
            victim = self._jobs.pop(victim_id)
            key = victim.get("idempotency_key")
            if key and self._idempotency_index.get(key) == victim_id:
                del self._idempotency_index[key]

    def create_job(
        self,
        plan: Mapping[str, Any],
        *,
        ttl_seconds: Optional[float] = None,
    ) -> Dict[str, Any]:
        if not isinstance(plan, Mapping):
            raise ValueError("plan must be a mapping produced by build_voice_storyboard_plan")
        idempotency_key = plan.get("idempotency_key")
        if not isinstance(idempotency_key, str) or not idempotency_key.strip():
            raise ValueError("plan is missing a valid 'idempotency_key'")

        now = float(self._clock())
        effective_ttl = self.default_ttl_seconds if ttl_seconds is None else float(ttl_seconds)
        if effective_ttl <= 0:
            raise ValueError("ttl_seconds must be > 0")

        # Idempotent reuse if an active (non-cancelled, non-expired) job already exists for this key
        existing_id = self._idempotency_index.get(idempotency_key)
        if existing_id and existing_id in self._jobs:
            existing = self._jobs[existing_id]
            if (
                existing["status"] not in (JOB_STATUS_CANCELLED, JOB_STATUS_EXPIRED)
                and now < existing["expires_at"]
            ):
                snapshot = copy.deepcopy(existing)
                snapshot["deduplicated"] = True
                return snapshot

        self._evict_if_full()
        self._seq += 1
        job_id = f"vjob-{self._seq:06d}-{idempotency_key[:8]}"
        initial_status = (
            JOB_STATUS_MODEL_NOT_READY
            if plan.get("status") == STATUS_MODEL_NOT_READY
            else JOB_STATUS_QUEUED
        )

        job = {
            "job_id": job_id,
            "idempotency_key": idempotency_key,
            "voice_id": plan.get("voice_id"),
            "status": initial_status,
            "synthesis_ready": bool(plan.get("synthesis_ready", initial_status != JOB_STATUS_MODEL_NOT_READY)),
            "created_at": now,
            "updated_at": now,
            "expires_at": now + effective_ttl,
            "cancelled_at": None,
            "cancel_reason": None,
            "expired_at": None,
            "error": None,
            "cues": copy.deepcopy(plan.get("cues", [])),
            "script_sheet": copy.deepcopy(plan.get("script_sheet", {})),
            "artifacts": [],
            "artifacts_purged": False,
            "deduplicated": False,
        }
        self._jobs[job_id] = job
        self._idempotency_index[idempotency_key] = job_id
        return copy.deepcopy(job)

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        job = self._jobs.get(job_id)
        return copy.deepcopy(job) if job is not None else None

    def list_jobs(self) -> List[Dict[str, Any]]:
        return [copy.deepcopy(job) for job in self._jobs.values()]

    def transition_job(
        self,
        job_id: str,
        next_status: str,
        *,
        artifacts: Optional[List[Dict[str, Any]]] = None,
        error: Optional[str] = None,
    ) -> Dict[str, Any]:
        if job_id not in self._jobs:
            raise KeyError(f"Unknown voice job: {job_id}")
        job = self._jobs[job_id]
        current_status = job["status"]
        allowed = VALID_JOB_TRANSITIONS.get(current_status, frozenset())
        if next_status not in allowed:
            raise ValueError(f"Invalid job transition: '{current_status}' -> '{next_status}'")

        now = float(self._clock())
        job["status"] = next_status
        job["updated_at"] = now
        if artifacts is not None:
            job["artifacts"] = copy.deepcopy(artifacts)
            job["artifacts_purged"] = False
        if error is not None:
            job["error"] = error
        return copy.deepcopy(job)

    def cancel_job(self, job_id: str, *, reason: str = "user_requested") -> Dict[str, Any]:
        if job_id not in self._jobs:
            raise KeyError(f"Unknown voice job: {job_id}")
        job = self._jobs[job_id]
        current_status = job["status"]

        if current_status == JOB_STATUS_CANCELLED:
            return copy.deepcopy(job)

        if JOB_STATUS_CANCELLED not in VALID_JOB_TRANSITIONS.get(current_status, frozenset()):
            raise ValueError(f"Cannot cancel job '{job_id}' in state '{current_status}'")

        now = float(self._clock())
        job["status"] = JOB_STATUS_CANCELLED
        job["cancelled_at"] = now
        job["updated_at"] = now
        job["cancel_reason"] = reason
        job["artifacts"] = []

        key = job.get("idempotency_key")
        if key and self._idempotency_index.get(key) == job_id:
            del self._idempotency_index[key]

        return copy.deepcopy(job)

    def expire_jobs(self, now: Optional[float] = None) -> List[str]:
        current_time = float(self._clock()) if now is None else float(now)
        expired_ids: List[str] = []

        for job_id, job in self._jobs.items():
            if job["status"] == JOB_STATUS_EXPIRED:
                continue
            if current_time >= job["expires_at"]:
                job["status"] = JOB_STATUS_EXPIRED
                job["expired_at"] = current_time
                job["updated_at"] = current_time
                job["artifacts"] = []
                job["artifacts_purged"] = True
                key = job.get("idempotency_key")
                if key and self._idempotency_index.get(key) == job_id:
                    del self._idempotency_index[key]
                expired_ids.append(job_id)

        return expired_ids
