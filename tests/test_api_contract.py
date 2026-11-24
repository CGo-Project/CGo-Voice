import asyncio
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import uuid
import wave
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import List

from fastapi.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import server
import voices_manager


def _make_wav_bytes(duration_ms: int = 120, sample_rate: int = 24000) -> bytes:
    frames = max(1, int(sample_rate * duration_ms / 1000))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * frames)
    return buf.getvalue()


class CGoVoiceApiContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cgo-voice-contract-")
        self.tmp_root = Path(self._tmp.name)
        self.tmp_voices = self.tmp_root / "voices"
        self.tmp_outputs = self.tmp_root / "outputs"
        self.tmp_voices.mkdir(parents=True, exist_ok=True)
        self.tmp_outputs.mkdir(parents=True, exist_ok=True)

        # Save original module globals
        self._orig_vm_dir = voices_manager.VOICES_DIR
        self._orig_vm_json = voices_manager.VOICES_JSON
        self._orig_srv_voices = server.VOICES_DIR
        self._orig_srv_outputs = server.OUTPUTS_DIR
        self._orig_voice_mgr = server.voice_mgr
        self._orig_detect_hw = server.detect_hardware
        self._orig_check_models = server.check_models_status
        self._orig_synth_f5 = server.synthesize_sentence_f5
        self._orig_synth_rt = server.synthesize_realtime_wav_bytes
        self._orig_optimize_audio = server.optimize_phrase_segment_audio
        self._orig_voice_auth_hook = server.voice_auth_hook

        self._env_keys = (
            "CGO_VOICE_REQUIRE_AUTH",
            "CGO_VOICE_ENFORCE_AUTH",
            "CGO_VOICE_AUTH_TOKEN",
            "CGO_VOICE_API_KEY",
            "CGO_VOICE_TASK_TIMEOUT_SECONDS",
            "CGO_VOICE_REALTIME_TIMEOUT_SECONDS",
        )
        self._orig_env = {k: os.environ.get(k) for k in self._env_keys}
        for k in self._env_keys:
            os.environ.pop(k, None)

        # Redirect /outputs StaticFiles mount to temp directory
        self._outputs_mount = None
        self._orig_mount_dir = None
        self._orig_mount_all_dirs = None
        for route in server.app.routes:
            if getattr(route, "path", None) == "/outputs" and hasattr(route, "app"):
                self._outputs_mount = route.app
                self._orig_mount_dir = self._outputs_mount.directory
                self._outputs_mount.directory = str(self.tmp_outputs)
                if hasattr(self._outputs_mount, "all_directories"):
                    self._orig_mount_all_dirs = list(self._outputs_mount.all_directories)
                    self._outputs_mount.all_directories = [str(self.tmp_outputs)]

        # Seed isolated voices
        voices_manager.VOICES_DIR = self.tmp_voices
        voices_manager.VOICES_JSON = self.tmp_voices / "voices.json"
        server.VOICES_DIR = self.tmp_voices
        server.OUTPUTS_DIR = self.tmp_outputs

        seeded_voices = [
            {
                "id": "preset_zh",
                "name": "测试普通话音色",
                "category": "preset",
                "prompt_text": "下一站八宝山。",
                "audio_filename": "preset_zh.wav",
                "is_preset": True,
                "created_at": "2026-11-24",
            },
            {
                "id": "private_voice",
                "name": "私有受限音色",
                "category": "custom",
                "prompt_text": "欢迎乘坐北京地铁。",
                "audio_filename": "private_voice.wav",
                "is_preset": False,
                "restricted": True,
                "created_at": "2026-11-24",
            },
        ]
        with open(voices_manager.VOICES_JSON, "w", encoding="utf-8") as f:
            json.dump(seeded_voices, f, ensure_ascii=False, indent=2)

        wav_stub = _make_wav_bytes(120)
        (self.tmp_voices / "preset_zh.wav").write_bytes(wav_stub)
        (self.tmp_voices / "private_voice.wav").write_bytes(wav_stub)

        server.voice_mgr = voices_manager.VoiceManager()

        with server.tasks_lock:
            server.TASKS_DB.clear()
            server.IDEMPOTENCY_DB.clear()
        server.voice_auth_hook = None

        # Stub hardware, model readiness, and synthesis
        self.models_ready = True
        self.synth_calls: List[str] = []
        self.rt_calls: List[str] = []

        server.detect_hardware = lambda: {
            "device": "cpu",
            "device_name": "Contract Test CPU",
            "short_name": "CPU (test)",
            "acceleration": "Test Stub",
            "precision": "fp32",
            "is_gpu": False,
        }
        server.check_models_status = lambda: {
            "all_ready": self.models_ready,
            "f5_tts": {"name": "F5-TTS", "ready": self.models_ready, "approx_size": "1.2GB", "path": ""},
            "vocos": {"name": "Vocos", "ready": self.models_ready, "approx_size": "50MB", "path": ""},
            "asr": {"name": "FunASR", "ready": self.models_ready, "approx_size": "800MB", "path": ""},
        }

        def _stub_synth_f5(ref_audio, prompt_text, text, output_path, speed=1.0):
            self.synth_calls.append(text)
            Path(output_path).write_bytes(_make_wav_bytes(150))
            return True

        def _stub_synth_rt(ref_audio, prompt_text, text, speed=1.0, quality="fast"):
            self.rt_calls.append(text)
            return (_make_wav_bytes(100), 7, quality or "fast")

        server.synthesize_sentence_f5 = _stub_synth_f5
        server.synthesize_realtime_wav_bytes = _stub_synth_rt
        server.optimize_phrase_segment_audio = lambda audio_path, text: None

        self.client_ctx = TestClient(server.app, raise_server_exceptions=False)
        self.client = self.client_ctx.__enter__()

    def tearDown(self) -> None:
        self.client_ctx.__exit__(None, None, None)

        with server.tasks_lock:
            server.TASKS_DB.clear()
            server.IDEMPOTENCY_DB.clear()

        voices_manager.VOICES_DIR = self._orig_vm_dir
        voices_manager.VOICES_JSON = self._orig_vm_json
        server.VOICES_DIR = self._orig_srv_voices
        server.OUTPUTS_DIR = self._orig_srv_outputs
        server.voice_mgr = self._orig_voice_mgr
        server.detect_hardware = self._orig_detect_hw
        server.check_models_status = self._orig_check_models
        server.synthesize_sentence_f5 = self._orig_synth_f5
        server.synthesize_realtime_wav_bytes = self._orig_synth_rt
        server.optimize_phrase_segment_audio = self._orig_optimize_audio
        server.voice_auth_hook = self._orig_voice_auth_hook

        if self._outputs_mount is not None:
            if self._orig_mount_dir is not None:
                self._outputs_mount.directory = self._orig_mount_dir
            if self._orig_mount_all_dirs is not None:
                self._outputs_mount.all_directories = self._orig_mount_all_dirs

        for k, prev in self._orig_env.items():
            if prev is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = prev

        self._tmp.cleanup()

    def _assert_error_shape(self, res, expected_status: int, expected_code: str) -> dict:
        self.assertEqual(res.status_code, expected_status, f"Expected {expected_status}, got {res.status_code}: {res.text}")
        body = res.json()
        self.assertIsInstance(body.get("detail"), str, "detail must stay a string for static/app.js compatibility")
        self.assertTrue(len(body["detail"]) > 0)
        self.assertEqual(body.get("message"), body.get("detail"))
        self.assertEqual(body.get("code"), expected_code)
        self.assertEqual(body.get("error_code"), expected_code)
        self.assertEqual(body.get("errorCode"), expected_code)
        self.assertTrue(body.get("requestId"))
        self.assertEqual(body.get("request_id"), body.get("requestId"))
        self.assertEqual(res.headers.get("X-Request-Id"), body.get("requestId"))
        return body

    def _sample_graph_payload(self, global_voice_id: str = "preset_zh", node_voice_id=None, **extra) -> dict:
        node2 = {"id": "n2", "label": "终点", "text": "八宝山。"}
        if node_voice_id is not None:
            node2["voice_id"] = node_voice_id
        payload = {
            "global_voice_id": global_voice_id,
            "global_speed": 1.0,
            "nodes": [
                {"id": "n1", "label": "前缀", "text": "下一站"},
                node2,
            ],
            "edges": [{"from": "n1", "to": "n2"}],
        }
        payload.update(extra)
        return payload

    # 1. Baseline status & voices
    def test_status_and_voices_baseline(self) -> None:
        st_res = self.client.get("/api/status", headers={"X-Request-Id": "req-baseline-1"})
        self.assertEqual(st_res.status_code, 200)
        self.assertEqual(st_res.headers.get("X-Request-Id"), "req-baseline-1")
        st_json = st_res.json()
        self.assertTrue(st_json["models_ready"])
        self.assertTrue(st_json["realtime_api"])
        self.assertEqual(st_json["requestId"], "req-baseline-1")

        v_res = self.client.get("/api/voices")
        self.assertEqual(v_res.status_code, 200)
        self.assertTrue(v_res.headers.get("X-Request-Id"))
        voices = v_res.json()
        self.assertEqual([v["id"] for v in voices], ["preset_zh", "private_voice"])

    # 2. 503 MODEL_NOT_READY across endpoints
    def test_model_not_ready_503_across_endpoints(self) -> None:
        self.models_ready = False

        r1 = self.client.post("/api/synthesize", json={"text": "下一站八宝山。", "voice_id": "preset_zh"})
        self._assert_error_shape(r1, 503, "MODEL_NOT_READY")

        r2 = self.client.post("/api/phrase/preview", json={"text": "下一站", "voice_id": "preset_zh"})
        self._assert_error_shape(r2, 503, "MODEL_NOT_READY")

        r3 = self.client.post("/api/phrase/realtime", json={"text": "下一站", "voice_id": "preset_zh"})
        self._assert_error_shape(r3, 503, "MODEL_NOT_READY")

        r4 = self.client.post("/api/graph/synthesize", json=self._sample_graph_payload())
        self._assert_error_shape(r4, 503, "MODEL_NOT_READY")

        self.assertEqual(len(self.synth_calls), 0)
        self.assertEqual(len(self.rt_calls), 0)

    # 3. 404 VOICE_NOT_FOUND with no silent fallback
    def test_voice_not_found_no_silent_fallback(self) -> None:
        r1 = self.client.post("/api/synthesize", json={"text": "下一站八宝山。", "voice_id": "nonexistent_voice_999"})
        self._assert_error_shape(r1, 404, "VOICE_NOT_FOUND")

        r2 = self.client.post("/api/phrase/preview", json={"text": "下一站", "voice_id": "nonexistent_voice_999"})
        self._assert_error_shape(r2, 404, "VOICE_NOT_FOUND")

        r3 = self.client.post("/api/phrase/realtime", json={"text": "下一站", "voice_id": "nonexistent_voice_999"})
        self._assert_error_shape(r3, 404, "VOICE_NOT_FOUND")

        r4 = self.client.post("/api/graph/synthesize", json=self._sample_graph_payload(global_voice_id="nonexistent_global"))
        self._assert_error_shape(r4, 404, "VOICE_NOT_FOUND")

        r5 = self.client.post(
            "/api/graph/synthesize",
            json=self._sample_graph_payload(global_voice_id="preset_zh", node_voice_id="nonexistent_node_voice"),
        )
        self._assert_error_shape(r5, 404, "VOICE_NOT_FOUND")

        # Verify no synthesis happened on any explicit missing voice
        self.assertEqual(len(self.synth_calls), 0)
        self.assertEqual(len(self.rt_calls), 0)

        # Omitted/empty voice_id on /api/phrase/preview and /api/phrase/realtime still defaults to voices[0]
        p_ok = self.client.post("/api/phrase/preview", json={"text": "下一站"})
        self.assertEqual(p_ok.status_code, 200)
        self.assertEqual(p_ok.json()["status"], "success")

        rt_ok = self.client.post("/api/phrase/realtime", json={"text": "下一站", "voice_id": ""})
        self.assertEqual(rt_ok.status_code, 200)
        self.assertTrue(rt_ok.content.startswith(b"RIFF"))

    # 4. 403 VOICE_UNAUTHORIZED via hook and env bearer token
    def test_voice_unauthorized_via_hook_and_env(self) -> None:
        # Part A: injectable voice_auth_hook
        server.voice_auth_hook = lambda request, voice_id, voice: (False, "Hook denied voice access")

        r_syn = self.client.post("/api/synthesize", json={"text": "下一站", "voice_id": "preset_zh"})
        body_syn = self._assert_error_shape(r_syn, 403, "VOICE_UNAUTHORIZED")
        self.assertEqual(body_syn["detail"], "Hook denied voice access")

        # Precondition order: 403 before 404 when voice does not exist
        r_probe = self.client.post("/api/synthesize", json={"text": "下一站", "voice_id": "unknown_probe"})
        self._assert_error_shape(r_probe, 403, "VOICE_UNAUTHORIZED")

        # Precondition order: 503 before 403 when models are not ready
        self.models_ready = False
        r_503 = self.client.post("/api/synthesize", json={"text": "下一站", "voice_id": "preset_zh"})
        self._assert_error_shape(r_503, 503, "MODEL_NOT_READY")
        self.models_ready = True

        # Node-level voice auth denial in /api/graph/synthesize
        server.voice_auth_hook = lambda req, vid, v: (vid != "private_voice", "Node voice forbidden")
        r_graph_node = self.client.post(
            "/api/graph/synthesize",
            json=self._sample_graph_payload(global_voice_id="preset_zh", node_voice_id="private_voice"),
        )
        self._assert_error_shape(r_graph_node, 403, "VOICE_UNAUTHORIZED")

        # Part B: dynamic env bearer token
        server.voice_auth_hook = None
        os.environ["CGO_VOICE_REQUIRE_AUTH"] = "1"
        os.environ["CGO_VOICE_ENFORCE_AUTH"] = "1"
        os.environ["CGO_VOICE_AUTH_TOKEN"] = "secret-tok"
        os.environ["CGO_VOICE_API_KEY"] = "secret-tok"

        r_no_hdr = self.client.post("/api/synthesize", json={"text": "下一站", "voice_id": "private_voice"})
        self._assert_error_shape(r_no_hdr, 403, "VOICE_UNAUTHORIZED")

        r_bad_hdr = self.client.post(
            "/api/phrase/realtime",
            headers={"Authorization": "Bearer wrong-tok"},
            json={"text": "下一站", "voice_id": "private_voice"},
        )
        self._assert_error_shape(r_bad_hdr, 403, "VOICE_UNAUTHORIZED")

        r_good_hdr = self.client.post(
            "/api/synthesize",
            headers={"Authorization": "Bearer secret-tok"},
            json={"text": "下一站", "voice_id": "private_voice"},
        )
        self.assertEqual(r_good_hdr.status_code, 200)
        self.assertTrue(r_good_hdr.json().get("task_id"))

    # 5. Idempotency replay & 409 conflict
    def test_idempotency_key_replay_and_conflict(self) -> None:
        # Classic synthesize replay via body + header
        payload = {
            "text": "欢迎乘坐北京地铁一号线。",
            "voice_id": "preset_zh",
            "idempotency_key": "idem-classic-1",
            "routePatternRevision": "rev-m1-01",
            "scriptHash": "sha256:fixed1",
        }
        res1 = self.client.post("/api/synthesize", json=payload)
        self.assertEqual(res1.status_code, 200)
        calls_after_first = len(self.synth_calls)
        self.assertEqual(calls_after_first, 1)

        res2 = self.client.post(
            "/api/synthesize",
            headers={"Idempotency-Key": "idem-classic-1"},
            json={
                "text": "欢迎乘坐北京地铁一号线。",
                "voice_id": "preset_zh",
                "idempotencyKey": "idem-classic-1",
                "routePatternRevision": "rev-m1-01",
                "scriptHash": "sha256:fixed1",
            },
        )
        self.assertEqual(res2.status_code, 200)
        self.assertEqual(res2.json()["task_id"], res1.json()["task_id"])
        self.assertTrue(res2.json().get("deduplicated"))
        self.assertEqual(len(self.synth_calls), calls_after_first, "Idempotent replay must not re-synthesize")

        # Conflicting payload on same idempotency key -> 409 IDEMPOTENCY_CONFLICT
        res_conflict = self.client.post(
            "/api/synthesize",
            json={
                "text": "完全不同的广播词。",
                "voice_id": "preset_zh",
                "idempotency_key": "idem-classic-1",
                "routePatternRevision": "rev-m1-01",
                "scriptHash": "sha256:fixed2",
            },
        )
        self._assert_error_shape(res_conflict, 409, "IDEMPOTENCY_CONFLICT")

        # Mismatched header vs body idempotency key -> 400 INVALID_REQUEST
        res_mismatch = self.client.post(
            "/api/synthesize",
            headers={"Idempotency-Key": "hdr-key"},
            json={"text": "下一站。", "voice_id": "preset_zh", "idempotency_key": "body-key"},
        )
        self._assert_error_shape(res_mismatch, 400, "INVALID_REQUEST")

        # Graph synthesize replay
        g_payload = self._sample_graph_payload(idempotency_key="idem-graph-1")
        g1 = self.client.post("/api/graph/synthesize", json=g_payload)
        self.assertEqual(g1.status_code, 200)
        calls_after_g1 = len(self.synth_calls)
        g2 = self.client.post("/api/graph/synthesize", json=g_payload)
        self.assertEqual(g2.status_code, 200)
        self.assertEqual(g2.json()["task_id"], g1.json()["task_id"])
        self.assertTrue(g2.json().get("deduplicated"))
        self.assertEqual(len(self.synth_calls), calls_after_g1)

        # Phrase preview replay
        p1 = self.client.post(
            "/api/phrase/preview",
            json={"text": "八宝山", "voice_id": "preset_zh", "idempotency_key": "idem-prev-1"},
        )
        self.assertEqual(p1.status_code, 200)
        calls_after_p1 = len(self.synth_calls)
        p2 = self.client.post(
            "/api/phrase/preview",
            json={"text": "八宝山", "voice_id": "preset_zh", "idempotency_key": "idem-prev-1"},
        )
        self.assertEqual(p2.status_code, 200)
        self.assertEqual(p2.json()["audio_url"], p1.json()["audio_url"])
        self.assertTrue(p2.json().get("deduplicated"))
        self.assertEqual(len(self.synth_calls), calls_after_p1)

        # Phrase realtime replay
        rt1 = self.client.post(
            "/api/phrase/realtime",
            json={"text": "八宝山", "voice_id": "preset_zh", "idempotency_key": "idem-rt-1"},
        )
        self.assertEqual(rt1.status_code, 200)
        rt_calls_1 = len(self.rt_calls)
        rt2 = self.client.post(
            "/api/phrase/realtime",
            json={"text": "八宝山", "voice_id": "preset_zh", "idempotency_key": "idem-rt-1"},
        )
        self.assertEqual(rt2.status_code, 200)
        self.assertEqual(rt2.headers.get("X-Idempotency-Replay"), "true")
        self.assertEqual(len(self.rt_calls), rt_calls_1)

    # 6. Task metadata binding
    def test_task_metadata_binding(self) -> None:
        r_syn = self.client.post(
            "/api/synthesize",
            headers={"X-Request-Id": "req-meta-1"},
            json={
                "text": "本次列车终点站苹果园。",
                "voice_id": "preset_zh",
                "idempotencyKey": "idem-meta-1",
                "routePatternRevision": "rev-20261124",
                "scriptHash": "sha256:meta123",
            },
        )
        self.assertEqual(r_syn.status_code, 200)
        d_syn = r_syn.json()
        self.assertEqual(d_syn["routePatternRevision"], "rev-20261124")
        self.assertEqual(d_syn["scriptHash"], "sha256:meta123")
        self.assertEqual(d_syn["idempotencyKey"], "idem-meta-1")
        self.assertEqual(d_syn["requestId"], "req-meta-1")
        self.assertTrue(d_syn["expiresAt"].endswith("Z"))

        t_res = self.client.get(f"/api/tasks/{d_syn['task_id']}")
        self.assertEqual(t_res.status_code, 200)
        t_json = t_res.json()
        self.assertEqual(t_json["routePatternRevision"], "rev-20261124")
        self.assertEqual(t_json["scriptHash"], "sha256:meta123")
        self.assertEqual(t_json["idempotencyKey"], "idem-meta-1")
        self.assertEqual(t_json["requestId"], "req-meta-1")
        self.assertFalse(t_json["cancelled"])
        self.assertTrue(t_json["expiresAt"].endswith("Z"))
        self.assertFalse(any(k.startswith("_") for k in t_json.keys()), "Internal _-prefixed keys must not be exposed")

        # Graph task auto-computes scriptHash when omitted
        r_graph = self.client.post(
            "/api/graph/synthesize",
            json=self._sample_graph_payload(routePatternRevision="rev-graph-1"),
        )
        self.assertEqual(r_graph.status_code, 200)
        d_graph = r_graph.json()
        self.assertEqual(d_graph["routePatternRevision"], "rev-graph-1")
        self.assertTrue(d_graph["scriptHash"].startswith("sha256:"))

        gt_res = self.client.get(f"/api/tasks/{d_graph['task_id']}").json()
        self.assertEqual(gt_res["routePatternRevision"], "rev-graph-1")
        self.assertEqual(gt_res["scriptHash"], d_graph["scriptHash"])
        self.assertFalse(gt_res["cancelled"])
        self.assertFalse(any(k.startswith("_") for k in gt_res.keys()))

    # 7. DELETE /api/tasks/{task_id} cancellation + mid-flight background loop stop
    def test_delete_task_cancellation_and_loop_stop(self) -> None:
        # HTTP flow: create -> DELETE (200) -> GET (cancelled) -> 2nd DELETE (404)
        c_res = self.client.post(
            "/api/synthesize",
            json={"text": "下一站八宝山。", "voice_id": "preset_zh", "idempotency_key": "idem-del-http"},
        )
        self.assertEqual(c_res.status_code, 200)
        tid = c_res.json()["task_id"]

        d1 = self.client.delete(f"/api/tasks/{tid}")
        self.assertEqual(d1.status_code, 200)
        self.assertEqual(d1.json()["status"], "cancelled")
        self.assertTrue(d1.json()["cancelled"])

        g1 = self.client.get(f"/api/tasks/{tid}")
        self.assertEqual(g1.status_code, 200)
        self.assertEqual(g1.json()["status"], "cancelled")
        self.assertTrue(g1.json()["cancelled"])

        # Artifacts should be cleaned up on cancel
        self.assertEqual([p.name for p in self.tmp_outputs.glob(f"{tid}_*")], [])

        d2 = self.client.delete(f"/api/tasks/{tid}")
        self._assert_error_shape(d2, 404, "TASK_NOT_FOUND")

        # Freed idempotency key can now create a fresh task
        c2 = self.client.post(
            "/api/synthesize",
            json={"text": "下一站八宝山。", "voice_id": "preset_zh", "idempotency_key": "idem-del-http"},
        )
        self.assertEqual(c2.status_code, 200)
        self.assertNotEqual(c2.json()["task_id"], tid)

        # Async loop flow 1: classic process_task_background cancels after segment 1
        voice = server.voice_mgr.get_by_id("preset_zh")
        async_tid = f"task_{uuid.uuid4().hex[:8]}"
        sentences = ["第一段。", "第二段。", "第三段。"]
        server.TASKS_DB[async_tid] = {
            "task_id": async_tid,
            "voice_id": "preset_zh",
            "voice_name": voice["name"],
            "status": "processing",
            "progress": 0.0,
            "segments": [{"id": i, "text": s, "status": "pending", "audio_url": None} for i, s in enumerate(sentences)],
            "audio_url": None,
            "elapsed": 0.0,
            "start_time": time.time(),
            "cancelled": False,
            "_expires_at_ts": time.time() + 60,
            "_timeout_seconds": 30,
        }
        processed_classic: List[str] = []

        def _cancel_after_first_classic(ref_audio, prompt_text, text, output_path, speed=1.0):
            processed_classic.append(text)
            Path(output_path).write_bytes(_make_wav_bytes(100))
            with server.tasks_lock:
                server.TASKS_DB[async_tid]["cancelled"] = True
                server.TASKS_DB[async_tid]["status"] = "cancelled"
            return True

        server.synthesize_sentence_f5 = _cancel_after_first_classic
        asyncio.run(server.process_task_background(async_tid, voice, sentences, 1.0))

        self.assertEqual(processed_classic, ["第一段。"], "Segments 2 and 3 must NOT be synthesized after cancel")
        self.assertEqual(server.TASKS_DB[async_tid]["status"], "cancelled")
        self.assertEqual([p.name for p in self.tmp_outputs.glob(f"{async_tid}_*")], [])

        # Async loop flow 2: graph process_graph_task_background cancels after unique item 1
        graph_tid = f"graph_{uuid.uuid4().hex[:8]}"
        nodes = [
            server.GraphNode(id="n1", label="N1", text="片段一"),
            server.GraphNode(id="n2", label="N2", text="片段二"),
            server.GraphNode(id="n3", label="N3", text="片段三。"),
        ]
        edges = [server.GraphEdge(from_id="n1", to_id="n2"), server.GraphEdge(from_id="n2", to_id="n3")]
        paths = [["n1", "n2", "n3"]]
        server.TASKS_DB[graph_tid] = {
            "task_id": graph_tid,
            "type": "graph",
            "status": "processing",
            "progress": 0.0,
            "step_desc": "",
            "branches": [{"id": 1, "title": "B1", "path_labels": ["N1", "N2", "N3"], "path_node_ids": ["n1", "n2", "n3"], "full_text": "片段一片段二片段三。", "audio_url": None, "status": "pending"}],
            "elapsed": 0.0,
            "start_time": time.time(),
            "cancelled": False,
            "_expires_at_ts": time.time() + 60,
            "_timeout_seconds": 30,
        }
        processed_graph: List[str] = []

        def _cancel_after_first_graph(ref_audio, prompt_text, text, output_path, speed=1.0):
            processed_graph.append(text)
            Path(output_path).write_bytes(_make_wav_bytes(100))
            with server.tasks_lock:
                server.TASKS_DB[graph_tid]["cancelled"] = True
                server.TASKS_DB[graph_tid]["status"] = "cancelled"
            return True

        server.synthesize_sentence_f5 = _cancel_after_first_graph
        asyncio.run(server.process_graph_task_background(graph_tid, nodes, edges, paths, voice, 1.0))

        self.assertEqual(len(processed_graph), 1, "Graph items 2 and 3 must NOT be synthesized after cancel")
        self.assertEqual(server.TASKS_DB[graph_tid]["status"], "cancelled")
        self.assertEqual([p.name for p in self.tmp_outputs.glob(f"{graph_tid}_*")], [])

    # 8. TTL cleanup removes expired tasks, idempotency entries, and WAV artifacts
    def test_ttl_cleanup_expires_tasks_and_artifacts(self) -> None:
        r_ttl = self.client.post(
            "/api/synthesize",
            json={
                "text": "短暂缓存任务。",
                "voice_id": "preset_zh",
                "idempotency_key": "idem-ttl-expire",
                "ttl_seconds": 0.15,
            },
        )
        self.assertEqual(r_ttl.status_code, 200)
        tid = r_ttl.json()["task_id"]

        # Confirm artifacts exist before expiry
        self.assertTrue(len(list(self.tmp_outputs.glob(f"{tid}_*.wav"))) >= 1)
        self.assertIn(tid, server.TASKS_DB)
        self.assertIn("idem-ttl-expire", server.IDEMPOTENCY_DB)

        time.sleep(0.25)

        r_after = self.client.get(f"/api/tasks/{tid}")
        self._assert_error_shape(r_after, 404, "TASK_NOT_FOUND")
        self.assertNotIn(tid, server.TASKS_DB)
        self.assertNotIn("idem-ttl-expire", server.IDEMPOTENCY_DB)
        self.assertEqual(list(self.tmp_outputs.glob(f"{tid}_*")), [])

    # 9. TASK_TIMEOUT returns 504 on sync endpoints and timeout state on async background tasks
    def test_task_timeout_returns_504_and_async_timeout_state(self) -> None:
        def _timeout_rt(*args, **kwargs):
            raise TimeoutError("simulated realtime timeout")

        def _timeout_f5(*args, **kwargs):
            raise TimeoutError("simulated f5 timeout")

        server.synthesize_realtime_wav_bytes = _timeout_rt
        server.synthesize_sentence_f5 = _timeout_f5

        r_rt = self.client.post("/api/phrase/realtime", json={"text": "下一站", "voice_id": "preset_zh"})
        self._assert_error_shape(r_rt, 504, "TASK_TIMEOUT")

        r_prev = self.client.post("/api/phrase/preview", json={"text": "下一站", "voice_id": "preset_zh"})
        self._assert_error_shape(r_prev, 504, "TASK_TIMEOUT")

        # Also test actual asyncio.wait_for deadline expiration on slow synthesis
        os.environ["CGO_VOICE_REALTIME_TIMEOUT_SECONDS"] = "0.05"
        server.synthesize_realtime_wav_bytes = lambda *a, **kw: (time.sleep(0.25) or (_make_wav_bytes(), 250, "fast"))
        r_slow_rt = self.client.post("/api/phrase/realtime", json={"text": "慢速超时", "voice_id": "preset_zh"})
        self._assert_error_shape(r_slow_rt, 504, "TASK_TIMEOUT")
        os.environ.pop("CGO_VOICE_REALTIME_TIMEOUT_SECONDS", None)

        # Async background timeout state
        server.synthesize_sentence_f5 = _timeout_f5
        r_syn = self.client.post("/api/synthesize", json={"text": "后台超时测试。", "voice_id": "preset_zh"})
        self.assertEqual(r_syn.status_code, 200)
        tid = r_syn.json()["task_id"]
        t_state = self.client.get(f"/api/tasks/{tid}").json()
        self.assertEqual(t_state["status"], "timeout")
        self.assertEqual(t_state["error_code"], "TASK_TIMEOUT")

        r_graph = self.client.post("/api/graph/synthesize", json=self._sample_graph_payload())
        self.assertEqual(r_graph.status_code, 200)
        gtid = r_graph.json()["task_id"]
        gt_state = self.client.get(f"/api/tasks/{gtid}").json()
        self.assertEqual(gt_state["status"], "timeout")
        self.assertEqual(gt_state["error_code"], "TASK_TIMEOUT")

    # 10. synthesize_realtime_wav_bytes empty & punctuation-only text 3-tuple regression
    def test_realtime_empty_text_3tuple_regression(self) -> None:
        # Restore real synthesize_realtime_wav_bytes (no f5_tts import or weights needed on non-speakable text)
        server.synthesize_realtime_wav_bytes = self._orig_synth_rt
        ref_path = self.tmp_voices / "preset_zh.wav"

        imported_f5: List[str] = []

        class _BlockF5Finder:
            def find_spec(self, fullname, path=None, target=None):
                if fullname == "f5_tts" or fullname.startswith("f5_tts."):
                    imported_f5.append(fullname)
                    raise ImportError(f"Blocked {fullname} import in regression test")
                return None

        finder = _BlockF5Finder()
        saved_f5_modules = {
            name: mod
            for name, mod in list(sys.modules.items())
            if name == "f5_tts" or name.startswith("f5_tts.")
        }
        for name in saved_f5_modules:
            sys.modules.pop(name, None)
        sys.meta_path.insert(0, finder)
        try:
            samples = ("", "   \t\n ", '""“”', "。。。！？，", "...!?,;:")
            for sample in samples:
                result = server.synthesize_realtime_wav_bytes(
                    ref_audio=ref_path,
                    prompt_text="test",
                    text=sample,
                    speed=1.0,
                    quality="ultra",
                )
                self.assertIsInstance(result, tuple, f"Expected tuple for {sample!r}")
                self.assertEqual(len(result), 3, f"Expected 3-tuple for {sample!r}")
                wav_bytes, elapsed_ms, safe_quality = result
                self.assertTrue(wav_bytes.startswith(b"RIFF"), f"Expected RIFF header for {sample!r}")
                self.assertEqual(elapsed_ms, 0, f"Expected 0ms elapsed for {sample!r}")
                self.assertEqual(safe_quality, "ultra", f"Expected ultra quality for {sample!r}")
                self.assertEqual(imported_f5, [], f"f5_tts must NOT be imported for {sample!r}")
                self.assertEqual(self.synth_calls, [], f"Fallback synthesis must NOT run for {sample!r}")

                res = self.client.post(
                    "/api/phrase/realtime",
                    json={"text": sample, "voice_id": "preset_zh", "quality": "ultra"},
                )
                self.assertEqual(res.status_code, 200, f"Expected HTTP 200 for {sample!r}: {res.text}")
                self.assertTrue((res.headers.get("content-type") or "").startswith("audio/wav"))
                self.assertEqual(res.headers.get("X-Voice-Quality"), "ultra")
                self.assertEqual(res.headers.get("X-Infer-Ms"), "0")
                self.assertTrue(res.content.startswith(b"RIFF"))
                self.assertEqual(imported_f5, [], f"f5_tts must NOT be imported over HTTP for {sample!r}")
        finally:
            if finder in sys.meta_path:
                sys.meta_path.remove(finder)
            for name in list(sys.modules.keys()):
                if name == "f5_tts" or name.startswith("f5_tts."):
                    sys.modules.pop(name, None)
            sys.modules.update(saved_f5_modules)

    # 11. Restricted/private default voice & voice_auth_hook enforcement when voice_id is omitted
    def test_restricted_default_voice_and_hook_when_voice_id_omitted(self) -> None:
        # Part A: voice_auth_hook keyed on resolved default voice_id when voice_id is omitted/empty
        seen_hook_calls = []

        def _hook_deny_default(req, vid, voice):
            seen_hook_calls.append((vid, voice.get("id") if isinstance(voice, dict) else None))
            if vid == "preset_zh":
                return (False, "Hook denied default voice")
            return (True, "")

        server.voice_auth_hook = _hook_deny_default

        for payload in (
            {"text": "下一站"},
            {"text": "下一站", "voice_id": ""},
            {"text": "下一站", "voice_id": "   "},
        ):
            r_rt = self.client.post("/api/phrase/realtime", json=payload)
            b_rt = self._assert_error_shape(r_rt, 403, "VOICE_UNAUTHORIZED")
            self.assertEqual(b_rt["detail"], "Hook denied default voice")

            r_prev = self.client.post("/api/phrase/preview", json=payload)
            b_prev = self._assert_error_shape(r_prev, 403, "VOICE_UNAUTHORIZED")
            self.assertEqual(b_prev["detail"], "Hook denied default voice")

        self.assertEqual(len(seen_hook_calls), 6)
        self.assertTrue(all(vid == "preset_zh" and v_id == "preset_zh" for vid, v_id in seen_hook_calls))
        self.assertEqual(len(self.rt_calls), 0)
        self.assertEqual(len(self.synth_calls), 0)

        # Precondition order: 503 MODEL_NOT_READY takes precedence over 403 when voice_id omitted
        self.models_ready = False
        self._assert_error_shape(
            self.client.post("/api/phrase/realtime", json={"text": "下一站"}),
            503,
            "MODEL_NOT_READY",
        )
        self._assert_error_shape(
            self.client.post("/api/phrase/preview", json={"text": "下一站"}),
            503,
            "MODEL_NOT_READY",
        )
        self.models_ready = True

        # Part B: voices[0] marked restricted: True -> 403 VOICE_UNAUTHORIZED when voice_id omitted
        server.voice_auth_hook = None
        (self.tmp_voices / "restricted_default.wav").write_bytes(_make_wav_bytes(120))
        restricted_first = [
            {
                "id": "restricted_default",
                "name": "受限默认音色",
                "category": "custom",
                "prompt_text": "下一站八宝山。",
                "audio_filename": "restricted_default.wav",
                "is_preset": False,
                "restricted": True,
                "created_at": "2026-11-24",
            },
            {
                "id": "preset_zh",
                "name": "测试普通话音色",
                "category": "preset",
                "prompt_text": "下一站八宝山。",
                "audio_filename": "preset_zh.wav",
                "is_preset": True,
                "created_at": "2026-11-24",
            },
        ]
        with open(voices_manager.VOICES_JSON, "w", encoding="utf-8") as f:
            json.dump(restricted_first, f, ensure_ascii=False, indent=2)

        for payload in ({"text": "下一站"}, {"text": "下一站", "voice_id": ""}):
            self._assert_error_shape(
                self.client.post("/api/phrase/realtime", json=payload),
                403,
                "VOICE_UNAUTHORIZED",
            )
            self._assert_error_shape(
                self.client.post("/api/phrase/preview", json=payload),
                403,
                "VOICE_UNAUTHORIZED",
            )

        self.assertEqual(len(self.rt_calls), 0)
        self.assertEqual(len(self.synth_calls), 0)

        # Part C: voices[0] marked private: True -> 403 without token, 200 with valid Bearer token
        restricted_first[0].pop("restricted", None)
        restricted_first[0]["private"] = True
        with open(voices_manager.VOICES_JSON, "w", encoding="utf-8") as f:
            json.dump(restricted_first, f, ensure_ascii=False, indent=2)

        self._assert_error_shape(
            self.client.post("/api/phrase/realtime", json={"text": "下一站"}),
            403,
            "VOICE_UNAUTHORIZED",
        )
        self._assert_error_shape(
            self.client.post("/api/phrase/preview", json={"text": "下一站"}),
            403,
            "VOICE_UNAUTHORIZED",
        )

        os.environ["CGO_VOICE_AUTH_TOKEN"] = "secret-tok"
        rt_ok = self.client.post(
            "/api/phrase/realtime",
            headers={"Authorization": "Bearer secret-tok"},
            json={"text": "下一站"},
        )
        self.assertEqual(rt_ok.status_code, 200)
        self.assertTrue(rt_ok.content.startswith(b"RIFF"))

        prev_ok = self.client.post(
            "/api/phrase/preview",
            headers={"Authorization": "Bearer secret-tok"},
            json={"text": "下一站"},
        )
        self.assertEqual(prev_ok.status_code, 200)
        self.assertEqual(prev_ok.json()["status"], "success")

        # Part D: Empty voice registry with omitted voice_id -> 403 before 404 when auth required, 404 when allowed
        with open(voices_manager.VOICES_JSON, "w", encoding="utf-8") as f:
            json.dump([], f)

        self._assert_error_shape(
            self.client.post("/api/phrase/realtime", json={"text": "下一站"}),
            403,
            "VOICE_UNAUTHORIZED",
        )
        os.environ.pop("CGO_VOICE_AUTH_TOKEN", None)
        self._assert_error_shape(
            self.client.post("/api/phrase/realtime", json={"text": "下一站"}),
            404,
            "VOICE_NOT_FOUND",
        )
        self._assert_error_shape(
            self.client.post("/api/phrase/preview", json={"text": "下一站"}),
            404,
            "VOICE_NOT_FOUND",
        )

    def test_concurrent_sync_idempotency_race_and_orphan_prevention(self) -> None:
        # 1. /api/phrase/realtime: in-flight reservation coalesces concurrent callers and catches conflicts
        rt_entered = threading.Event()
        rt_release = threading.Event()
        rt_calls: List[str] = []

        def _slow_rt(ref_audio, prompt_text, text, speed=1.0, quality="fast"):
            rt_calls.append(text)
            rt_entered.set()
            rt_release.wait(timeout=5.0)
            return (_make_wav_bytes(110), 12, quality or "fast")

        server.synthesize_realtime_wav_bytes = _slow_rt
        idem_rt = f"rt-race-{uuid.uuid4().hex[:8]}"

        with ThreadPoolExecutor(max_workers=3) as pool:
            fut1 = pool.submit(
                self.client.post,
                "/api/phrase/realtime",
                headers={"Idempotency-Key": idem_rt},
                json={"text": "下一站西单", "voice_id": "preset_zh"},
            )
            self.assertTrue(rt_entered.wait(timeout=3.0))

            # Mismatched payload while in-flight must fail immediately with 409 IDEMPOTENCY_CONFLICT
            conflict_res = self.client.post(
                "/api/phrase/realtime",
                headers={"Idempotency-Key": idem_rt},
                json={"text": "下一站天安门西", "voice_id": "preset_zh"},
            )
            self._assert_error_shape(conflict_res, 409, "IDEMPOTENCY_CONFLICT")

            # Matching concurrent caller must wait for in-flight synthesis and replay it
            fut2 = pool.submit(
                self.client.post,
                "/api/phrase/realtime",
                headers={"Idempotency-Key": idem_rt},
                json={"text": "下一站西单", "voice_id": "preset_zh"},
            )
            time.sleep(0.05)
            rt_release.set()

            res1 = fut1.result(timeout=5.0)
            res2 = fut2.result(timeout=5.0)

        self.assertEqual(res1.status_code, 200)
        self.assertEqual(res2.status_code, 200)
        self.assertEqual(len(rt_calls), 1)
        self.assertEqual(res1.content, res2.content)
        self.assertEqual(res2.headers.get("X-Idempotency-Replay"), "true")

        # 2. /api/phrase/preview: concurrent duplicate request produces exactly 1 WAV file (no orphan)
        prev_entered = threading.Event()
        prev_release = threading.Event()
        prev_calls: List[str] = []

        def _slow_prev(ref_audio, prompt_text, text, output_path, speed=1.0):
            prev_calls.append(text)
            prev_entered.set()
            prev_release.wait(timeout=5.0)
            Path(output_path).write_bytes(_make_wav_bytes(140))
            return True

        server.synthesize_sentence_f5 = _slow_prev
        idem_prev = f"prev-race-{uuid.uuid4().hex[:8]}"

        with ThreadPoolExecutor(max_workers=2) as pool:
            pfut1 = pool.submit(
                self.client.post,
                "/api/phrase/preview",
                headers={"Idempotency-Key": idem_prev},
                json={"text": "列车运行前方是复兴门", "voice_id": "preset_zh"},
            )
            self.assertTrue(prev_entered.wait(timeout=3.0))
            pfut2 = pool.submit(
                self.client.post,
                "/api/phrase/preview",
                headers={"Idempotency-Key": idem_prev},
                json={"text": "列车运行前方是复兴门", "voice_id": "preset_zh"},
            )
            time.sleep(0.05)
            prev_release.set()

            pres1 = pfut1.result(timeout=5.0)
            pres2 = pfut2.result(timeout=5.0)

        self.assertEqual(pres1.status_code, 200)
        self.assertEqual(pres2.status_code, 200)
        self.assertEqual(len(prev_calls), 1)
        body1 = pres1.json()
        body2 = pres2.json()
        self.assertEqual(body1["audio_url"], body2["audio_url"])
        self.assertTrue(body2.get("deduplicated"))
        wav_files = list(self.tmp_outputs.glob("prev_*.wav"))
        self.assertEqual(len(wav_files), 1)

    def test_auth_across_management_tasks_export_and_hook_exception(self) -> None:
        # 1. CGO_VOICE_REQUIRE_AUTH=1 blocks unauthenticated management, task, and export endpoints
        os.environ["CGO_VOICE_REQUIRE_AUTH"] = "1"
        os.environ["CGO_VOICE_AUTH_TOKEN"] = "tok-mgmt-secret"

        self._assert_error_shape(self.client.get("/api/voices"), 403, "VOICE_UNAUTHORIZED")
        self._assert_error_shape(
            self.client.post(
                "/api/voices",
                data={"name": "v", "prompt_text": "hello"},
                files={"audio_file": ("test.wav", _make_wav_bytes(), "audio/wav")},
            ),
            403,
            "VOICE_UNAUTHORIZED",
        )
        self._assert_error_shape(self.client.delete("/api/voices/preset_zh"), 403, "VOICE_UNAUTHORIZED")
        self._assert_error_shape(self.client.post("/api/voices/clear"), 403, "VOICE_UNAUTHORIZED")
        self._assert_error_shape(self.client.post("/api/voices/reset"), 403, "VOICE_UNAUTHORIZED")
        self._assert_error_shape(self.client.get("/api/tasks/nonexistent"), 403, "VOICE_UNAUTHORIZED")
        self._assert_error_shape(self.client.delete("/api/tasks/nonexistent"), 403, "VOICE_UNAUTHORIZED")
        self._assert_error_shape(self.client.get("/api/graph/export-zip/nonexistent"), 403, "VOICE_UNAUTHORIZED")

        # 2. Per-voice hook filters GET /api/voices and gates task/export access by task voice_id
        os.environ.pop("CGO_VOICE_REQUIRE_AUTH", None)
        os.environ.pop("CGO_VOICE_AUTH_TOKEN", None)

        def _per_voice_hook(req, vid, voice_meta):
            if vid == "private_voice":
                return req.headers.get("X-Allow-Private") == "1"
            return True

        server.voice_auth_hook = _per_voice_hook
        listed = self.client.get("/api/voices")
        self.assertEqual(listed.status_code, 200)
        listed_ids = [v["id"] for v in listed.json()]
        self.assertIn("preset_zh", listed_ids)
        self.assertNotIn("private_voice", listed_ids)

        # Create private classic task + private graph task with X-Allow-Private: 1
        priv_task = self.client.post(
            "/api/synthesize",
            headers={"X-Allow-Private": "1"},
            json={"text": "私有播报", "voice_id": "private_voice"},
        )
        self.assertEqual(priv_task.status_code, 200)
        priv_tid = priv_task.json()["task_id"]

        graph_priv = self.client.post(
            "/api/graph/synthesize",
            headers={"X-Allow-Private": "1"},
            json={
                "global_voice_id": "preset_zh",
                "nodes": [
                    {"id": "n1", "text": "下一站", "voice_id": "private_voice"},
                    {"id": "n2", "text": "西单"},
                ],
                "edges": [{"from": "n1", "to": "n2"}],
            },
        )
        self.assertEqual(graph_priv.status_code, 200)
        graph_tid = graph_priv.json()["task_id"]

        # Without X-Allow-Private: 1, accessing or deleting/exporting those tasks returns 403
        self._assert_error_shape(self.client.get(f"/api/tasks/{priv_tid}"), 403, "VOICE_UNAUTHORIZED")
        self._assert_error_shape(self.client.delete(f"/api/tasks/{priv_tid}"), 403, "VOICE_UNAUTHORIZED")
        self._assert_error_shape(self.client.get(f"/api/tasks/{graph_tid}"), 403, "VOICE_UNAUTHORIZED")
        self._assert_error_shape(self.client.get(f"/api/graph/export-zip/{graph_tid}"), 403, "VOICE_UNAUTHORIZED")

        # 3. Throwing voice_auth_hook fails closed with 403 VOICE_UNAUTHORIZED (never 500)
        def _boom_hook(req, vid, voice_meta):
            raise RuntimeError("hook boom")

        server.voice_auth_hook = _boom_hook
        self._assert_error_shape(self.client.get("/api/voices"), 403, "VOICE_UNAUTHORIZED")
        self._assert_error_shape(
            self.client.post("/api/synthesize", json={"text": "测试", "voice_id": "preset_zh"}),
            403,
            "VOICE_UNAUTHORIZED",
        )
        self._assert_error_shape(self.client.get(f"/api/tasks/{priv_tid}"), 403, "VOICE_UNAUTHORIZED")
        self._assert_error_shape(self.client.get(f"/api/graph/export-zip/{graph_tid}"), 403, "VOICE_UNAUTHORIZED")

    def test_malformed_ttl_speed_and_path_traversal_containment(self) -> None:
        # 1. Malformed ttl_seconds (NaN, Infinity, > 365 days, negative)
        for bad_raw in (
            '{"text": "测试", "voice_id": "preset_zh", "ttlSeconds": NaN}',
            '{"text": "测试", "voice_id": "preset_zh", "ttlSeconds": Infinity}',
        ):
            res = self.client.post(
                "/api/synthesize",
                content=bad_raw,
                headers={"Content-Type": "application/json"},
            )
            self._assert_error_shape(res, 400, "INVALID_REQUEST")

        self._assert_error_shape(
            self.client.post("/api/synthesize", json={"text": "测试", "voice_id": "preset_zh", "ttlSeconds": 1e20}),
            400,
            "INVALID_REQUEST",
        )
        self._assert_error_shape(
            self.client.post("/api/phrase/realtime", json={"text": "测试", "voice_id": "preset_zh", "ttlSeconds": -1}),
            400,
            "INVALID_REQUEST",
        )

        # 2. Invalid speed across sync/async/graph endpoints
        for endpoint in ("/api/synthesize", "/api/phrase/realtime", "/api/phrase/preview"):
            for bad_speed in (0.0, -0.5, 10.0):
                self._assert_error_shape(
                    self.client.post(endpoint, json={"text": "测试", "voice_id": "preset_zh", "speed": bad_speed}),
                    400,
                    "INVALID_REQUEST",
                )
            nan_speed_res = self.client.post(
                endpoint,
                content='{"text": "测试", "voice_id": "preset_zh", "speed": NaN}',
                headers={"Content-Type": "application/json"},
            )
            self._assert_error_shape(nan_speed_res, 400, "INVALID_REQUEST")

        self._assert_error_shape(
            self.client.post(
                "/api/graph/synthesize",
                json={
                    "global_voice_id": "preset_zh",
                    "global_speed": 9.0,
                    "nodes": [{"id": "n1", "text": "下一站"}, {"id": "n2", "text": "西单"}],
                    "edges": [{"from": "n1", "to": "n2"}],
                },
            ),
            400,
            "INVALID_REQUEST",
        )
        self._assert_error_shape(
            self.client.post(
                "/api/graph/synthesize",
                json={
                    "global_voice_id": "preset_zh",
                    "nodes": [{"id": "n1", "text": "下一站", "speed": 0.0}, {"id": "n2", "text": "西单"}],
                    "edges": [{"from": "n1", "to": "n2"}],
                },
            ),
            400,
            "INVALID_REQUEST",
        )

        # 3. Invalid client-supplied graph branches rejected synchronously with 400
        self._assert_error_shape(
            self.client.post(
                "/api/graph/synthesize",
                json={
                    "global_voice_id": "preset_zh",
                    "nodes": [{"id": "n1", "text": "下一站"}],
                    "edges": [],
                    "branches": [{"path_node_ids": ["nonexistent_node"]}],
                },
            ),
            400,
            "INVALID_REQUEST",
        )
        self._assert_error_shape(
            self.client.post(
                "/api/graph/synthesize",
                json={
                    "global_voice_id": "preset_zh",
                    "nodes": [{"id": "n1", "text": "   "}],
                    "edges": [],
                    "branches": [{"path_node_ids": ["n1"]}],
                },
            ),
            400,
            "INVALID_REQUEST",
        )

        # 4. Header vs body Idempotency-Key mismatch -> 400 INVALID_REQUEST on realtime & preview
        for endpoint in ("/api/phrase/realtime", "/api/phrase/preview"):
            self._assert_error_shape(
                self.client.post(
                    endpoint,
                    headers={"Idempotency-Key": "hdr-key"},
                    json={"text": "测试", "voice_id": "preset_zh", "idempotencyKey": "body-key"},
                ),
                400,
                "INVALID_REQUEST",
            )

        # 5. Upload filename traversal containment in POST /api/voices
        tmp_parent_before = set(p.name for p in self.tmp_voices.parent.iterdir())
        for evil_name in ("../../evil_escape.wav", "..\\..\\win_escape.wav"):
            up_res = self.client.post(
                "/api/voices",
                data={"name": "上传音色", "prompt_text": "你好"},
                files={"audio_file": (evil_name, _make_wav_bytes(), "audio/wav")},
            )
            self.assertIn(up_res.status_code, (200, 400))
        tmp_parent_after = set(p.name for p in self.tmp_voices.parent.iterdir())
        self.assertEqual(tmp_parent_before, tmp_parent_after)
        self.assertFalse(any(".." in p.name for p in self.tmp_voices.iterdir()))

        # 6. ZIP export arcname sanitization (no / or .. in member names)
        wav_name = "zip_branch_1.wav"
        (self.tmp_outputs / wav_name).write_bytes(_make_wav_bytes())
        zip_tid = "graph_zip_safe_test"
        with server.tasks_lock:
            server.TASKS_DB[zip_tid] = {
                "task_id": zip_tid,
                "type": "graph",
                "voice_id": "preset_zh",
                "status": "done",
                "branches": [
                    {
                        "id": 1,
                        "path_labels": ["../../etc/passwd", "a\\b\\c"],
                        "audio_url": f"/outputs/{wav_name}",
                    }
                ],
                "cancelled": False,
                "_expires_at_ts": time.time() + 300,
            }
        zip_res = self.client.get(f"/api/graph/export-zip/{zip_tid}")
        self.assertEqual(zip_res.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(zip_res.content), "r") as zf:
            names = zf.namelist()
            self.assertEqual(len(names), 1)
            self.assertNotIn("/", names[0])
            self.assertNotIn("\\", names[0])
            self.assertNotIn("..", names[0])

    def test_ttl_idempotency_reuse_and_graph_precedence(self) -> None:
        # 1. Expired TTL cleans up task and frees Idempotency-Key for reuse with new payload
        idem_key = f"ttl-reuse-{uuid.uuid4().hex[:8]}"
        first = self.client.post(
            "/api/synthesize",
            headers={"Idempotency-Key": idem_key},
            json={"text": "第一版播报", "voice_id": "preset_zh", "ttlSeconds": 0.05},
        )
        self.assertEqual(first.status_code, 200)
        first_tid = first.json()["task_id"]

        time.sleep(0.1)
        self._assert_error_shape(self.client.get(f"/api/tasks/{first_tid}"), 404, "TASK_NOT_FOUND")

        reused = self.client.post(
            "/api/synthesize",
            headers={"Idempotency-Key": idem_key},
            json={"text": "第二版播报", "voice_id": "preset_zh", "ttlSeconds": 60},
        )
        self.assertEqual(reused.status_code, 200)
        self.assertNotEqual(reused.json()["task_id"], first_tid)

        # 2. /api/graph/synthesize error precedence: 503 -> 403 -> 404 -> 400
        graph_nodes = [
            {"id": "n1", "text": "下一站", "voice_id": "missing_node_voice"},
            {"id": "n2", "text": "西单"},
        ]
        graph_edges = [{"from": "n1", "to": "n2"}]

        self.models_ready = False
        self._assert_error_shape(
            self.client.post(
                "/api/graph/synthesize",
                json={"global_voice_id": "private_voice", "nodes": graph_nodes, "edges": graph_edges},
            ),
            503,
            "MODEL_NOT_READY",
        )

        self.models_ready = True
        self._assert_error_shape(
            self.client.post(
                "/api/graph/synthesize",
                json={"global_voice_id": "private_voice", "nodes": graph_nodes, "edges": graph_edges},
            ),
            403,
            "VOICE_UNAUTHORIZED",
        )
        self._assert_error_shape(
            self.client.post(
                "/api/graph/synthesize",
                json={"global_voice_id": "preset_zh", "nodes": graph_nodes, "edges": graph_edges},
            ),
            404,
            "VOICE_NOT_FOUND",
        )
        self._assert_error_shape(
            self.client.post(
                "/api/graph/synthesize",
                json={"global_voice_id": "preset_zh", "nodes": [{"id": "n1", "text": "孤立"}], "edges": []},
            ),
            400,
            "INVALID_REQUEST",
        )


if __name__ == "__main__":
    unittest.main()
