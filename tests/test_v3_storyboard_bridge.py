"""Unit tests for CGo-Voice Map 3.0 storyboard sync bridge & job tracker."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api_v3_bridge import (  # noqa: E402
    JOB_STATUS_CANCELLED,
    JOB_STATUS_COMPLETED,
    JOB_STATUS_EXPIRED,
    JOB_STATUS_MODEL_NOT_READY,
    JOB_STATUS_QUEUED,
    JOB_STATUS_RUNNING,
    STATUS_MODEL_NOT_READY,
    STATUS_READY,
    VoiceJobTracker,
    build_voice_storyboard_plan,
)


class FakeClock:
    def __init__(self, start: float = 1_700_000_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class TestVoiceStoryboardBridge(unittest.TestCase):
    def setUp(self) -> None:
        self.keyframes = [
            {
                "timestamp_ms": 0,
                "station_urn": "urn:cgo:station:bj-xidan",
                "zh": "下一站，西单。",
                "en": "Next station, Xidan.",
                "duration_ms": 3000,
            },
            {
                "timestamp_ms": 2200,
                "station_urn": "urn:cgo:station:bj-tiananmen-west",
                "zh": "下一站，天安门西。",
                "en": "Next station, Tiananmen West.",
                "duration_ms": 2500,
            },
            {
                "timestamp_ms": 6000,
                "station_urn": "urn:cgo:station:bj-wangfujing",
                "zh": "下一站，王府井。",
                "en": "Next station, Wangfujing.",
                "duration_ms": 2600,
            },
        ]

    def test_plan_deterministic_idempotency_key_and_cue_alignment(self) -> None:
        plan_a = build_voice_storyboard_plan(self.keyframes, "bj-subway-female-01", models_ready=True)
        plan_b = build_voice_storyboard_plan(list(reversed(self.keyframes)), "bj-subway-female-01", models_ready=True)

        self.assertEqual(plan_a["status"], STATUS_READY)
        self.assertTrue(plan_a["synthesis_ready"])
        self.assertEqual(plan_a["idempotency_key"], plan_b["idempotency_key"])
        self.assertEqual(len(plan_a["cues"]), 3)

        # First cue (0..3000) is clamped to next keyframe start (2200) to avoid overlap
        cue0, cue1, cue2 = plan_a["cues"]
        self.assertEqual(cue0["start_ms"], 0)
        self.assertEqual(cue0["end_ms"], 2200)
        self.assertTrue(cue0["overlap_clamped"])
        self.assertEqual(cue1["start_ms"], 2200)
        self.assertEqual(cue1["end_ms"], 4700)
        self.assertFalse(cue1["overlap_clamped"])
        self.assertEqual(cue2["end_ms"], 8600)
        self.assertEqual(plan_a["timeline_duration_ms"], 8600)

    def test_offline_models_not_ready_preserves_editable_bilingual_script(self) -> None:
        plan = build_voice_storyboard_plan(self.keyframes, "bj-subway-female-01", models_ready=False)

        self.assertEqual(plan["status"], STATUS_MODEL_NOT_READY)
        self.assertFalse(plan["synthesis_ready"])
        self.assertEqual(plan["audio_artifacts"], [])
        self.assertIsNotNone(plan["warning"])
        self.assertTrue(plan["script_sheet"]["editable"])
        self.assertEqual(len(plan["script_sheet"]["lines"]), 3)
        self.assertEqual(plan["script_sheet"]["lines"][0]["zh"], "下一站，西单。")
        self.assertEqual(plan["script_sheet"]["lines"][0]["en"], "Next station, Xidan.")
        self.assertEqual(len(plan["cues"]), 3)

        tracker = VoiceJobTracker()
        job = tracker.create_job(plan)
        self.assertEqual(job["status"], JOB_STATUS_MODEL_NOT_READY)
        self.assertEqual(len(job["script_sheet"]["lines"]), 3)

    def test_job_tracker_idempotency_by_key(self) -> None:
        clock = FakeClock()
        tracker = VoiceJobTracker(clock=clock)
        plan = build_voice_storyboard_plan(self.keyframes, "bj-subway-female-01", models_ready=True)

        job1 = tracker.create_job(plan)
        job2 = tracker.create_job(plan)

        self.assertEqual(job1["status"], JOB_STATUS_QUEUED)
        self.assertFalse(job1["deduplicated"])
        self.assertEqual(job2["job_id"], job1["job_id"])
        self.assertTrue(job2["deduplicated"])
        self.assertEqual(len(tracker.list_jobs()), 1)

    def test_job_cancellation_state_machine(self) -> None:
        clock = FakeClock()
        tracker = VoiceJobTracker(clock=clock)
        plan = build_voice_storyboard_plan(self.keyframes, "bj-subway-female-01", models_ready=True)

        # Cancel while RUNNING
        job = tracker.create_job(plan)
        running = tracker.transition_job(job["job_id"], JOB_STATUS_RUNNING)
        self.assertEqual(running["status"], JOB_STATUS_RUNNING)

        cancelled = tracker.cancel_job(job["job_id"], reason="storyboard_edited")
        self.assertEqual(cancelled["status"], JOB_STATUS_CANCELLED)
        self.assertEqual(cancelled["cancel_reason"], "storyboard_edited")
        self.assertIsNotNone(cancelled["cancelled_at"])

        # Idempotent re-cancel returns cancelled snapshot without raising
        cancelled_again = tracker.cancel_job(job["job_id"])
        self.assertEqual(cancelled_again["status"], JOB_STATUS_CANCELLED)

        # After cancellation, creating a new job with the same plan creates a fresh job_id
        retried = tracker.create_job(plan)
        self.assertNotEqual(retried["job_id"], job["job_id"])
        self.assertFalse(retried["deduplicated"])

        # Completed job cannot be cancelled
        tracker.transition_job(retried["job_id"], JOB_STATUS_RUNNING)
        completed = tracker.transition_job(
            retried["job_id"],
            JOB_STATUS_COMPLETED,
            artifacts=[{"cue_id": "cue-001", "format": "wav", "bytes": 48000}],
        )
        self.assertEqual(completed["status"], JOB_STATUS_COMPLETED)
        with self.assertRaises(ValueError):
            tracker.cancel_job(retried["job_id"])

    def test_ttl_artifact_expiration_and_bounded_capacity(self) -> None:
        clock = FakeClock(start=1000.0)
        tracker = VoiceJobTracker(max_jobs=2, default_ttl_seconds=60.0, clock=clock)

        plan1 = build_voice_storyboard_plan([self.keyframes[0]], "voice-a", models_ready=True)
        plan2 = build_voice_storyboard_plan([self.keyframes[1]], "voice-b", models_ready=True)
        plan3 = build_voice_storyboard_plan([self.keyframes[2]], "voice-c", models_ready=True)

        j1 = tracker.create_job(plan1, ttl_seconds=30.0)
        tracker.transition_job(j1["job_id"], JOB_STATUS_RUNNING)
        tracker.transition_job(
            j1["job_id"],
            JOB_STATUS_COMPLETED,
            artifacts=[{"cue_id": "cue-001", "uri": "mem://cue-001.wav"}],
        )

        j2 = tracker.create_job(plan2, ttl_seconds=120.0)

        # Advance 35s: j1 expires and artifacts are purged; j2 remains active
        clock.advance(35.0)
        expired_ids = tracker.expire_jobs()
        self.assertEqual(expired_ids, [j1["job_id"]])

        j1_after = tracker.get_job(j1["job_id"])
        self.assertIsNotNone(j1_after)
        self.assertEqual(j1_after["status"], JOB_STATUS_EXPIRED)
        self.assertEqual(j1_after["artifacts"], [])
        self.assertTrue(j1_after["artifacts_purged"])

        # Creating a 3rd job when max_jobs=2 evicts the expired j1 cleanly
        j3 = tracker.create_job(plan3)
        self.assertEqual(len(tracker.list_jobs()), 2)
        self.assertIsNone(tracker.get_job(j1["job_id"]))
        self.assertIsNotNone(tracker.get_job(j2["job_id"]))
        self.assertIsNotNone(tracker.get_job(j3["job_id"]))


if __name__ == "__main__":
    unittest.main()
