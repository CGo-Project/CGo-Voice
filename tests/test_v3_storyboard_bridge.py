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


class TestVoiceStoryboardHttpRoutes(unittest.TestCase):
    def setUp(self) -> None:
        from fastapi.testclient import TestClient
        import server as voice_server

        self.server = voice_server
        self.client = TestClient(voice_server.app)
        self._orig_check_models = voice_server.check_models_status
        self._orig_voice_auth_hook = voice_server.voice_auth_hook
        self._orig_token = voice_server.SERVER_RUNTIME.get("token", "")
        self._orig_tracker = voice_server.V3_STORYBOARD_TRACKER
        self._orig_env = {
            k: os.environ.get(k)
            for k in ("CGO_VOICE_REQUIRE_AUTH", "CGO_VOICE_ENFORCE_AUTH", "CGO_VOICE_AUTH_TOKEN", "CGO_VOICE_API_KEY")
        }
        for k in self._orig_env:
            os.environ.pop(k, None)

        voice_server.SERVER_RUNTIME["token"] = ""
        voice_server.voice_auth_hook = None
        voice_server.V3_STORYBOARD_TRACKER = VoiceJobTracker(max_jobs=16, default_ttl_seconds=3600.0)
        voice_server.check_models_status = lambda: {"all_ready": True}

        self.keyframes = [
            {
                "timestamp_ms": 0,
                "station_urn": "cgo:station:beijing:st-babaoshan",
                "zh": "下一站，八宝山。",
                "en": "Next station, Babaoshan.",
                "duration_ms": 2600,
            },
            {
                "timestamp_ms": 2000,
                "station_urn": "cgo:station:beijing:st-guanzhuang",
                "zh": "下一站，管庄。",
                "en": "Next station, Guanzhuang.",
                "duration_ms": 2400,
            },
        ]

    def tearDown(self) -> None:
        self.server.check_models_status = self._orig_check_models
        self.server.voice_auth_hook = self._orig_voice_auth_hook
        self.server.SERVER_RUNTIME["token"] = self._orig_token
        self.server.V3_STORYBOARD_TRACKER = self._orig_tracker
        for k, v in self._orig_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_storyboard_plan_ready_offline_and_validation(self) -> None:
        resp = self.client.post(
            "/api/v3/storyboard/plan",
            json={"keyframes": self.keyframes, "voice_id": "bj-female-01"},
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["status"], STATUS_READY)
        self.assertTrue(data["synthesis_ready"])
        self.assertEqual(data["cues"][0]["end_ms"], 2000)
        self.assertTrue(data["cues"][0]["overlap_clamped"])
        self.assertTrue(resp.headers.get("X-Request-Id"))

        self.server.check_models_status = lambda: {"all_ready": False}
        offline = self.client.post(
            "/api/v3/storyboard/plan",
            json={"keyframes": self.keyframes, "voice_id": "bj-female-01"},
        )
        self.assertEqual(offline.status_code, 200)
        offline_data = offline.json()
        self.assertEqual(offline_data["status"], STATUS_MODEL_NOT_READY)
        self.assertFalse(offline_data["synthesis_ready"])
        self.assertTrue(offline_data["script_sheet"]["editable"])
        self.assertEqual(len(offline_data["script_sheet"]["lines"]), 2)

        bad = self.client.post(
            "/api/v3/storyboard/plan",
            json={"keyframes": [], "voice_id": "bj-female-01"},
        )
        self.assertEqual(bad.status_code, 400)

    def test_storyboard_jobs_idempotency_get_cancel_and_409(self) -> None:
        create1 = self.client.post(
            "/api/v3/storyboard/jobs",
            json={"keyframes": self.keyframes, "voice_id": "bj-female-01"},
        )
        self.assertEqual(create1.status_code, 201)
        job1 = create1.json()
        self.assertEqual(job1["status"], JOB_STATUS_QUEUED)
        self.assertFalse(job1["deduplicated"])

        create2 = self.client.post(
            "/api/v3/storyboard/jobs",
            json={"keyframes": self.keyframes, "voice_id": "bj-female-01"},
        )
        self.assertEqual(create2.status_code, 200)
        self.assertEqual(create2.headers.get("X-Idempotency-Replay"), "true")
        self.assertEqual(create2.json()["job_id"], job1["job_id"])

        listed = self.client.get("/api/v3/storyboard/jobs")
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.json()["count"], 1)

        fetched = self.client.get(f"/api/v3/storyboard/jobs/{job1['job_id']}")
        self.assertEqual(fetched.status_code, 200)
        self.assertEqual(fetched.json()["job_id"], job1["job_id"])

        missing = self.client.get("/api/v3/storyboard/jobs/vjob-missing")
        self.assertEqual(missing.status_code, 404)

        cancelled = self.client.delete(f"/api/v3/storyboard/jobs/{job1['job_id']}?reason=edited")
        self.assertEqual(cancelled.status_code, 200)
        self.assertEqual(cancelled.json()["status"], JOB_STATUS_CANCELLED)
        self.assertEqual(cancelled.json()["cancel_reason"], "edited")

        # Completed job cannot be cancelled -> 409
        create3 = self.client.post(
            "/api/v3/storyboard/jobs",
            json={"keyframes": self.keyframes, "voice_id": "bj-female-01"},
        )
        self.assertEqual(create3.status_code, 201)
        jid3 = create3.json()["job_id"]
        self.server.V3_STORYBOARD_TRACKER.transition_job(jid3, JOB_STATUS_RUNNING)
        self.server.V3_STORYBOARD_TRACKER.transition_job(jid3, JOB_STATUS_COMPLETED)
        conflict = self.client.delete(f"/api/v3/storyboard/jobs/{jid3}")
        self.assertEqual(conflict.status_code, 409)

    def test_storyboard_auth_and_voice_authorization(self) -> None:
        self.server.SERVER_RUNTIME["token"] = "secret-token"
        unauth = self.client.post(
            "/api/v3/storyboard/plan",
            json={"keyframes": self.keyframes, "voice_id": "bj-female-01"},
        )
        self.assertEqual(unauth.status_code, 401)

        self.server.voice_auth_hook = lambda request, voice_id, voice: (
            voice_id is None or voice_id == "allowed-voice",
            "restricted",
        )
        forbidden = self.client.post(
            "/api/v3/storyboard/plan",
            headers={"Authorization": "Bearer secret-token"},
            json={"keyframes": self.keyframes, "voice_id": "blocked-voice"},
        )
        self.assertEqual(forbidden.status_code, 403)

        ok = self.client.post(
            "/api/v3/storyboard/plan",
            headers={"Authorization": "Bearer secret-token"},
            json={"keyframes": self.keyframes, "voice_id": "allowed-voice"},
        )
        self.assertEqual(ok.status_code, 200)
        self.assertTrue(ok.json().get("requestId"))

    def test_storyboard_restricted_voice_blocked_without_global_hook(self) -> None:
        orig_get_by_id = self.server.voice_mgr.get_by_id
        self.server.voice_mgr.get_by_id = lambda vid: (
            {"id": "priv-voice", "restricted": True} if vid == "priv-voice" else None
        )
        try:
            plan_res = self.client.post(
                "/api/v3/storyboard/plan",
                json={"keyframes": self.keyframes, "voice_id": "priv-voice"},
            )
            self.assertEqual(plan_res.status_code, 403)
            self.assertEqual(plan_res.json().get("code"), "VOICE_UNAUTHORIZED")

            job_res = self.client.post(
                "/api/v3/storyboard/jobs",
                json={"keyframes": self.keyframes, "voice_id": "priv-voice"},
            )
            self.assertEqual(job_res.status_code, 403)
            self.assertEqual(job_res.json().get("code"), "VOICE_UNAUTHORIZED")

            public_job = self.client.post(
                "/api/v3/storyboard/jobs",
                json={"keyframes": self.keyframes, "voice_id": "public-voice"},
            )
            self.assertEqual(public_job.status_code, 201)
            body = public_job.json()
            self.assertEqual(body.get("jobId"), body.get("job_id"))
            self.assertEqual(body.get("requestId"), body.get("request_id"))
        finally:
            self.server.voice_mgr.get_by_id = orig_get_by_id

    def test_storyboard_execute_and_cross_voice_replay_blocked(self) -> None:
        orig_get_by_id = self.server.voice_mgr.get_by_id
        orig_models_ready = self.server._are_models_ready
        self.server.voice_mgr.get_by_id = lambda vid: (
            {"id": "priv-voice", "restricted": True}
            if vid == "priv-voice"
            else {"id": vid, "restricted": False}
        )
        self.server._are_models_ready = lambda: True
        try:
            res = self.client.post(
                "/api/v3/storyboard/jobs",
                json={"keyframes": self.keyframes, "voice_id": "public-voice", "execute": True},
            )
            self.assertEqual(res.status_code, 201)
            job_id = res.json()["job_id"]
            # Wait briefly for daemon worker thread
            import time
            final_job = None
            for _ in range(50):
                get_res = self.client.get(f"/api/v3/storyboard/jobs/{job_id}")
                self.assertEqual(get_res.status_code, 200)
                final_job = get_res.json()
                if final_job.get("status") in ("COMPLETED", "FAILED"):
                    break
                time.sleep(0.02)
            self.assertEqual(final_job.get("status"), "COMPLETED")
            self.assertTrue(len(final_job.get("artifacts") or []) > 0)

            # Replaying same idempotency_key under another voice must be rejected (409)
            plan = {
                "idempotency_key": final_job["idempotency_key"],
                "voice_id": "other-public-voice",
                "cues": final_job.get("cues") or [],
            }
            replay = self.client.post("/api/v3/storyboard/jobs", json={"plan": plan})
            self.assertEqual(replay.status_code, 409)
        finally:
            self.server.voice_mgr.get_by_id = orig_get_by_id
            self.server._are_models_ready = orig_models_ready


if __name__ == "__main__":
    unittest.main()
