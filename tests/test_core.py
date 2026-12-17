import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

import download_models
import server
import voices_manager
from text_normalizer import preprocess_text_for_tts


class TextNormalizerTests(unittest.TestCase):
    def test_time_zero_seconds_and_minutes(self):
        self.assertEqual(preprocess_text_for_tts("08:00:00"), "八点零分零秒")
        self.assertEqual(preprocess_text_for_tts("08:05:09"), "八点零五分零九秒")

    def test_negative_numbers_after_cjk(self):
        self.assertEqual(preprocess_text_for_tts("增长-3.2%"), "增长负百分之三点二")
        self.assertEqual(preprocess_text_for_tts("变化-5"), "变化负五")

    def test_transit_and_english_contexts(self):
        self.assertEqual(preprocess_text_for_tts("1-3号线"), "一至三号线")
        self.assertEqual(preprocess_text_for_tts("Line 10"), "Line ten")
        self.assertEqual(preprocess_text_for_tts('欢迎乘坐"大兴机场线"'), "欢迎乘坐大兴机场线")

    def test_station_dedup(self):
        self.assertEqual(server.preprocess_chinese_text_for_tts("草桥站站"), "草桥站")
        self.assertEqual(server.preprocess_chinese_text_for_tts("本站站台"), "本站站台")

    def test_landline_and_hotline_numbers(self):
        self.assertEqual(preprocess_text_for_tts("010-12345678"), "零一零 一二三四五六七八")
        self.assertEqual(preprocess_text_for_tts("010-96165"), "零一零 九六一六五")
        self.assertEqual(preprocess_text_for_tts("021-63189188"), "零二一 六三一八九一八八")
        self.assertEqual(preprocess_text_for_tts("400-123-4567"), "四零零 一二三 四五六七")
        self.assertEqual(preprocess_text_for_tts("1-3号线"), "一至三号线")


class DagPassThroughTests(unittest.TestCase):
    def test_four_stations_two_doors_produces_four_paths(self):
        nodes = [
            server.GraphNode(id="a", label="A", text="欢迎", x=0, y=200),
            server.GraphNode(id="s1", label="S1", text="一站", x=200, y=50),
            server.GraphNode(id="s2", label="S2", text="二站", x=200, y=150),
            server.GraphNode(id="s3", label="S3", text="三站", x=200, y=250),
            server.GraphNode(id="s4", label="S4", text="四站", x=200, y=350),
            server.GraphNode(id="m", label="M", text="准备", x=400, y=200),
            server.GraphNode(id="d1", label="D1", text="右门", x=600, y=100),
            server.GraphNode(id="d2", label="D2", text="左门", x=600, y=300),
        ]
        edges = [
            server.GraphEdge(from_id="a", to_id="s1"),
            server.GraphEdge(from_id="a", to_id="s2"),
            server.GraphEdge(from_id="a", to_id="s3"),
            server.GraphEdge(from_id="a", to_id="s4"),
            server.GraphEdge(from_id="s1", to_id="m"),
            server.GraphEdge(from_id="s2", to_id="m"),
            server.GraphEdge(from_id="s3", to_id="m"),
            server.GraphEdge(from_id="s4", to_id="m"),
            server.GraphEdge(from_id="m", to_id="d1"),
            server.GraphEdge(from_id="m", to_id="d2"),
        ]
        paths = server.find_all_dag_paths(nodes, edges, pass_through_mode=True)
        self.assertEqual(len(paths), 4)
        self.assertEqual(paths[0], ["a", "s1", "m", "d1"])
        self.assertEqual(paths[1], ["a", "s2", "m", "d2"])
        self.assertEqual(paths[2], ["a", "s3", "m", "d1"])
        self.assertEqual(paths[3], ["a", "s4", "m", "d1"])


class DownloadModelsTests(unittest.TestCase):
    def test_cache_paths_env_precedence(self):
        with mock.patch.dict(os.environ, {"HF_HOME": "/tmp/hf_test_home"}, clear=False):
            os.environ.pop("HF_HUB_CACHE", None)
            hf_c, _ = download_models.get_cache_paths()
            self.assertEqual(hf_c, Path("/tmp/hf_test_home"))

        with mock.patch.dict(
            os.environ,
            {"HF_HOME": "/tmp/hf_test_home", "HF_HUB_CACHE": "/tmp/hf_test_hub"},
            clear=False,
        ):
            hf_c, _ = download_models.get_cache_paths()
            self.assertEqual(hf_c, Path("/tmp/hf_test_hub"))


class VoiceManagerTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.orig_dir = voices_manager.VOICES_DIR
        self.orig_json = voices_manager.VOICES_JSON
        voices_manager.VOICES_DIR = self.tmp_dir
        voices_manager.VOICES_JSON = self.tmp_dir / "voices.json"
        self.mgr = voices_manager.VoiceManager()

    def tearDown(self):
        voices_manager.VOICES_DIR = self.orig_dir
        voices_manager.VOICES_JSON = self.orig_json
        self._tmp.cleanup()

    def test_add_delete_and_reset(self):
        src = self.tmp_dir / "src.wav"
        src.write_bytes(b"RIFFtest")
        added = self.mgr.add_custom_voice("测试", "你好", src)
        self.assertEqual(len(self.mgr.get_all()), 3)
        self.assertTrue((self.tmp_dir / added["audio_filename"]).exists())

        self.assertTrue(self.mgr.delete_voice(added["id"]))
        self.assertFalse((self.tmp_dir / added["audio_filename"]).exists())
        self.assertEqual(len(self.mgr.get_all()), 2)

        self.mgr.add_custom_voice("临时", "测试", src)
        defaults = self.mgr.reset_default_voices()
        self.assertEqual(len(defaults), 2)
        self.assertEqual(len(self.mgr.get_all()), 2)

    def test_skips_dangling_custom_voice_without_audio(self):
        import json

        dangling = [
            {
                "id": "custom_missing",
                "name": "缺失音色",
                "category": "custom",
                "prompt_text": "测试台词",
                "audio_filename": "custom_missing.wav",
                "is_preset": False,
                "created_at": "2026-12-17",
            },
            *voices_manager.DEFAULT_VOICES,
        ]
        voices_manager.VOICES_JSON.write_text(
            json.dumps(dangling, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        loaded = self.mgr.get_all()
        self.assertEqual([v["id"] for v in loaded], ["preset_gentle_female", "preset_calm_male"])

        src = self.tmp_dir / "real.wav"
        src.write_bytes(b"RIFFreal")
        self.mgr.add_custom_voice("有效音色", "你好", src)
        self.assertEqual(len(self.mgr.get_all()), 3)


class ServerApiAndSecurityTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(server.app)

    def test_static_and_status_routes(self):
        for path in [
            "/",
            "/index.html",
            "/readme.html",
            "/privacy.html",
            "/api/status",
            "/api/models/status",
            "/api/voices",
        ]:
            res = self.client.get(path)
            self.assertEqual(res.status_code, 200, f"{path} returned {res.status_code}")

    def test_voices_route_blocks_json_and_traversal(self):
        ok = self.client.get("/voices/sample_female.wav")
        self.assertEqual(ok.status_code, 200)
        self.assertTrue(ok.headers.get("content-type", "").startswith("audio/wav"))

        self.assertEqual(self.client.get("/voices/voices.json").status_code, 404)
        self.assertEqual(self.client.get("/voices/../server.py").status_code, 404)

    def test_cors_private_network_and_realtime_empty_text(self):
        opt = self.client.options(
            "/api/phrase/realtime",
            headers={
                "Origin": "https://example.com",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Private-Network": "true",
            },
        )
        self.assertEqual(opt.status_code, 200)
        self.assertEqual(opt.headers.get("access-control-allow-private-network"), "true")

        rt = self.client.post("/api/phrase/realtime", json={"text": '""'})
        self.assertEqual(rt.status_code, 200)
        self.assertTrue(rt.headers.get("content-type", "").startswith("audio/wav"))
        self.assertIn("x-infer-ms", {k.lower() for k in rt.headers.keys()})
        self.assertIn("x-voice-quality", {k.lower() for k in rt.headers.keys()})

    def test_empty_inputs_rejected(self):
        self.assertEqual(self.client.post("/api/phrase/preview", json={"text": "   "}).status_code, 400)
        self.assertEqual(
            self.client.post("/api/synthesize", json={"text": " ", "voice_id": "preset_gentle_female"}).status_code,
            400,
        )
        self.assertEqual(
            self.client.post(
                "/api/voices",
                data={"name": "  ", "prompt_text": "hi"},
                files={"audio_file": ("a.wav", b"1234", "audio/wav")},
            ).status_code,
            400,
        )

    def test_prune_tasks_db_keeps_processing(self):
        orig = dict(server.TASKS_DB)
        try:
            server.TASKS_DB.clear()
            server.TASKS_DB["old_done_1"] = {"status": "completed"}
            server.TASKS_DB["active_proc"] = {"status": "processing"}
            server.TASKS_DB["old_done_2"] = {"status": "completed"}
            server._prune_tasks_db(max_tasks=2)
            self.assertNotIn("old_done_1", server.TASKS_DB)
            self.assertIn("active_proc", server.TASKS_DB)
            self.assertEqual(len(server.TASKS_DB), 2)
        finally:
            server.TASKS_DB.clear()
            server.TASKS_DB.update(orig)

    def test_graph_background_ignores_traversal_node_id(self):
        task_id = "graph_testtrav"
        server.TASKS_DB[task_id] = {
            "task_id": task_id,
            "type": "graph",
            "status": "processing",
            "progress": 0.0,
            "step_desc": "",
            "branches": [{"id": 1, "title": "t", "path_labels": ["x"], "path_node_ids": ["../../evil"], "full_text": "你好", "audio_url": None, "status": "pending"}],
            "elapsed": 0.0,
            "start_time": 0.0,
        }
        seen_paths = []

        def fake_synth(ref_audio, prompt_text, text, output_path, speed=1.0):
            seen_paths.append(output_path)
            return False

        try:
            node = server.GraphNode(id="../../evil", label="X", text="你好")
            voice = {"id": "preset_gentle_female", "audio_filename": "sample_female.wav", "prompt_text": "测试"}
            with mock.patch.object(server, "synthesize_sentence_f5", side_effect=fake_synth):
                asyncio.run(
                    server.process_graph_task_background(
                        task_id=task_id,
                        nodes=[node],
                        edges=[],
                        paths=[["../../evil"]],
                        global_voice=voice,
                        global_speed=1.0,
                    )
                )
            self.assertEqual(len(seen_paths), 1)
            self.assertEqual(seen_paths[0].resolve().parent, server.OUTPUTS_DIR.resolve())
            self.assertNotIn("evil", seen_paths[0].name)
        finally:
            server.TASKS_DB.pop(task_id, None)

    def test_status_contains_network_info(self):
        res = self.client.get("/api/status")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertIn("network", data)
        net = data["network"]
        self.assertIn("bind_host", net)
        self.assertIn("bind_port", net)
        self.assertIn("lan_accessible", net)
        self.assertIsInstance(net.get("lan_urls"), list)

    def test_mobile_drafts_lifecycle_and_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            orig_outputs = server.OUTPUTS_DIR
            orig_drafts = server.MOBILE_DRAFTS_FILE
            server.OUTPUTS_DIR = tmp_dir
            server.MOBILE_DRAFTS_FILE = tmp_dir / ".mobile_drafts.json"
            try:
                # Reject empty path
                self.assertEqual(
                    self.client.post("/api/mobile/drafts/path", json={"title": "空", "nodes": []}).status_code,
                    400,
                )

                # Create path draft
                p_res = self.client.post(
                    "/api/mobile/drafts/path",
                    json={
                        "title": "机场线",
                        "nodes": [{"id": "n1", "label": "P1", "text": "欢迎乘坐。", "x": 60, "y": 180}],
                        "edges": [],
                    },
                )
                self.assertEqual(p_res.status_code, 200)
                path_draft = p_res.json()["draft"]
                self.assertTrue(path_draft["id"].startswith("draft_"))
                self.assertEqual(path_draft["type"], "path")

                # Reject empty audio upload
                self.assertEqual(
                    self.client.post(
                        "/api/mobile/drafts/take",
                        data={"title": "空录音"},
                        files={"audio_file": ("empty.wav", b"", "audio/wav")},
                    ).status_code,
                    400,
                )

                # Create take draft
                def fake_transcode(src: Path, dst: Path):
                    dst.write_bytes(b"RIFFfakewav")

                with mock.patch.object(server, "_transcode_to_wav_sync", side_effect=fake_transcode):
                    t_res = self.client.post(
                        "/api/mobile/drafts/take",
                        data={"title": "补录A", "transcript": "下一站草桥", "phrase_label": "P1"},
                        files={"audio_file": ("rec.webm", b"webmdata", "audio/webm")},
                    )
                self.assertEqual(t_res.status_code, 200)
                take_draft = t_res.json()["draft"]
                self.assertEqual(take_draft["type"], "take")
                wav_file = tmp_dir / take_draft["audio_filename"]
                self.assertTrue(wav_file.exists())

                # List drafts
                l_res = self.client.get("/api/mobile/drafts")
                self.assertEqual(l_res.status_code, 200)
                ids = [d["id"] for d in l_res.json()["drafts"]]
                self.assertIn(path_draft["id"], ids)
                self.assertIn(take_draft["id"], ids)

                # Reject invalid/traversal id
                self.assertEqual(self.client.delete("/api/mobile/drafts/bad_id!").status_code, 400)
                self.assertEqual(self.client.delete("/api/mobile/drafts/draft_notfound").status_code, 404)

                # Delete take draft cleans up wav
                d_res = self.client.delete(f"/api/mobile/drafts/{take_draft['id']}")
                self.assertEqual(d_res.status_code, 200)
                self.assertFalse(wav_file.exists())

                # Prune old outputs protects active take draft wav, removes expired normal wav
                with mock.patch.object(server, "_transcode_to_wav_sync", side_effect=fake_transcode):
                    keep_res = self.client.post(
                        "/api/mobile/drafts/take",
                        data={"title": "保留干声"},
                        files={"audio_file": ("keep.wav", b"RIFFkeep", "audio/wav")},
                    )
                self.assertEqual(keep_res.status_code, 200)
                keep_wav = tmp_dir / keep_res.json()["draft"]["audio_filename"]
                old_prev = tmp_dir / "prev_old.wav"
                old_prev.write_bytes(b"RIFFold")
                stale_ts = 1000.0
                os.utime(keep_wav, (stale_ts, stale_ts))
                os.utime(old_prev, (stale_ts, stale_ts))
                server._prune_old_outputs(max_age_sec=60)
                self.assertTrue(keep_wav.exists())
                self.assertFalse(old_prev.exists())

                # Evicting beyond 30 drafts removes evicted take wav files
                for i in range(31):
                    p_i = self.client.post(
                        "/api/mobile/drafts/path",
                        json={"title": f"路径{i}", "nodes": [{"id": "n1", "text": "站"}], "edges": []},
                    )
                    self.assertEqual(p_i.status_code, 200)
                self.assertFalse(keep_wav.exists())
            finally:
                server.OUTPUTS_DIR = orig_outputs
                server.MOBILE_DRAFTS_FILE = orig_drafts

    def test_upload_size_limit_transcode_strictness_mirror_and_token_auth(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            orig_outputs = server.OUTPUTS_DIR
            orig_drafts = server.MOBILE_DRAFTS_FILE
            orig_token = server.SERVER_RUNTIME.get("token", "")
            server.OUTPUTS_DIR = tmp_dir
            server.MOBILE_DRAFTS_FILE = tmp_dir / ".mobile_drafts.json"
            try:
                # Upload size limit -> 413
                with mock.patch.object(server, "MAX_AUDIO_UPLOAD_BYTES", 10):
                    big_res = self.client.post(
                        "/api/mobile/drafts/take",
                        data={"title": "超大"},
                        files={"audio_file": ("big.wav", b"0123456789ABCDEF", "audio/wav")},
                    )
                    self.assertEqual(big_res.status_code, 413)

                # Non-WAV upload with failing ffmpeg -> 422 (must not spoof .wav)
                with mock.patch.object(server.subprocess, "run", side_effect=FileNotFoundError("no ffmpeg")):
                    bad_res = self.client.post(
                        "/api/mobile/drafts/take",
                        data={"title": "坏音频"},
                        files={"audio_file": ("bad.webm", b"not_a_riff_wav", "audio/webm")},
                    )
                    self.assertEqual(bad_res.status_code, 422)

                # Mirror whitelist -> 400 for untrusted mirror
                m_res = self.client.post("/api/models/download", data={"mirror": "https://evil.example.com"})
                self.assertEqual(m_res.status_code, 400)

                # Token auth middleware -> 401 without token, 200 with X-CGo-Token, CORS preserved on 401
                server.SERVER_RUNTIME["token"] = "secret123"
                st = self.client.get("/api/status").json()
                self.assertTrue(st["network"]["auth_required"])

                unauth = self.client.post(
                    "/api/mobile/drafts/path",
                    json={"title": "无口令", "nodes": [{"id": "n1", "text": "A"}], "edges": []},
                    headers={"Origin": "https://example.com"},
                )
                self.assertEqual(unauth.status_code, 401)
                self.assertEqual(unauth.headers.get("access-control-allow-origin"), "*")

                authed = self.client.post(
                    "/api/mobile/drafts/path",
                    json={"title": "有口令", "nodes": [{"id": "n1", "text": "A"}], "edges": []},
                    headers={"X-CGo-Token": "secret123"},
                )
                self.assertEqual(authed.status_code, 200)
            finally:
                server.SERVER_RUNTIME["token"] = orig_token
                server.OUTPUTS_DIR = orig_outputs
                server.MOBILE_DRAFTS_FILE = orig_drafts

    def test_atempo_filter_and_graph_node_speed_default(self):
        self.assertEqual(server._build_atempo_filter(1.0), "atempo=1")
        self.assertEqual(server._build_atempo_filter(0.3), "atempo=0.5,atempo=0.6")
        self.assertEqual(server._build_atempo_filter(2.5), "atempo=2.0,atempo=1.25")
        node = server.GraphNode(id="n1", text="测试")
        self.assertIsNone(node.speed)

    def test_token_protects_private_get_routes_and_allows_status(self):
        orig_token = server.SERVER_RUNTIME.get("token", "")
        try:
            server.SERVER_RUNTIME["token"] = "secret123"
            self.assertEqual(self.client.get("/api/status").status_code, 200)
            self.assertEqual(self.client.get("/api/voices").status_code, 401)
            self.assertEqual(self.client.get("/voices/sample_female.wav").status_code, 401)
            self.assertEqual(self.client.get("/api/mobile/drafts").status_code, 401)

            self.assertEqual(
                self.client.get("/api/voices", headers={"X-CGo-Token": "secret123"}).status_code,
                200,
            )
            self.assertEqual(
                self.client.get("/voices/sample_female.wav?token=secret123").status_code,
                200,
            )
            self.assertEqual(
                self.client.get("/api/mobile/drafts", headers={"Authorization": "Bearer secret123"}).status_code,
                200,
            )
        finally:
            server.SERVER_RUNTIME["token"] = orig_token

    def test_graph_background_marks_branch_error_on_partial_phrase_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            orig_outputs = server.OUTPUTS_DIR
            server.OUTPUTS_DIR = tmp_dir
            task_id = "graph_partial_fail"
            server.TASKS_DB[task_id] = {
                "task_id": task_id,
                "type": "graph",
                "status": "processing",
                "progress": 0.0,
                "step_desc": "",
                "branches": [
                    {
                        "id": 1,
                        "title": "t",
                        "path_labels": ["A", "B"],
                        "path_node_ids": ["n1", "n2"],
                        "full_text": "第一句第二句",
                        "audio_url": None,
                        "status": "pending",
                    }
                ],
                "elapsed": 0.0,
                "start_time": 0.0,
            }

            def partial_synth(ref_audio, prompt_text, text, output_path, speed=1.0):
                if "第一句" in text:
                    output_path.write_bytes(b"RIFFfake")
                    return True
                return False

            try:
                nodes = [
                    server.GraphNode(id="n1", label="A", text="第一句"),
                    server.GraphNode(id="n2", label="B", text="第二句"),
                ]
                voice = {"id": "preset_gentle_female", "audio_filename": "sample_female.wav", "prompt_text": "测试"}
                with (
                    mock.patch.object(server, "synthesize_sentence_f5", side_effect=partial_synth),
                    mock.patch.object(server, "optimize_phrase_segment_audio", return_value=None),
                ):
                    asyncio.run(
                        server.process_graph_task_background(
                            task_id=task_id,
                            nodes=nodes,
                            edges=[],
                            paths=[["n1", "n2"]],
                            global_voice=voice,
                            global_speed=1.0,
                        )
                    )
                task = server.TASKS_DB[task_id]
                self.assertEqual(task["status"], "error")
                self.assertEqual(task["branches"][0]["status"], "error")
                self.assertIsNone(task["branches"][0]["audio_url"])
                self.assertFalse((tmp_dir / f"{task_id}_branch_1.wav").exists())
            finally:
                server.TASKS_DB.pop(task_id, None)
                server.OUTPUTS_DIR = orig_outputs


if __name__ == "__main__":
    unittest.main()
