import asyncio
import os
import re
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

import numpy as np
from fastapi.testclient import TestClient

import download_models
import server
import vc_config
import vc_engine
import voices_manager
from text_normalizer import preprocess_text_for_tts


def _write_test_wav(path: Path, sr: int = 16000, duration_sec: float = 0.25) -> None:
    n = max(1, int(sr * duration_sec))
    samples = (np.sin(2.0 * np.pi * 440.0 * np.arange(n) / sr) * 0.2 * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(samples.tobytes())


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

    def test_download_hf_file_with_fallback_recovers_from_mirror_error(self):
        import huggingface_hub
        import huggingface_hub.constants as hf_consts
        import huggingface_hub.file_download as hf_fd

        orig_env = os.environ.get("HF_ENDPOINT")
        orig_const = getattr(hf_consts, "ENDPOINT", None)
        orig_const_tpl = getattr(hf_consts, "HUGGINGFACE_CO_URL_TEMPLATE", None)
        orig_fd_tpl = getattr(hf_fd, "HUGGINGFACE_CO_URL_TEMPLATE", None)
        try:
            # 0. Regression: switching from hf-mirror.com to huggingface.co updates URL template & hf_hub_url
            download_models._sync_hf_endpoint("https://hf-mirror.com")
            download_models._sync_hf_endpoint("https://huggingface.co")
            self.assertTrue(hf_fd.HUGGINGFACE_CO_URL_TEMPLATE.startswith("https://huggingface.co/"))
            resolved_url = hf_fd.hf_hub_url(
                "ResembleAI/chatterbox",
                "s3gen.safetensors",
                endpoint="https://huggingface.co",
            )
            self.assertEqual(
                resolved_url,
                "https://huggingface.co/ResembleAI/chatterbox/resolve/main/s3gen.safetensors",
            )

            # 1. prefer_local=True hits local cache without any remote endpoint call
            calls = []

            def fake_local_hit(**kwargs):
                calls.append(kwargs)
                if kwargs.get("local_files_only"):
                    return "/tmp/cached/s3gen.safetensors"
                raise AssertionError("Should not attempt remote download on local cache hit")

            with mock.patch.object(huggingface_hub, "hf_hub_download", side_effect=fake_local_hit):
                res = download_models.download_hf_file_with_fallback(
                    repo_id="ResembleAI/chatterbox",
                    filename="s3gen.safetensors",
                    mirror="https://hf-mirror.com",
                    prefer_local=True,
                )
            self.assertEqual(res, "/tmp/cached/s3gen.safetensors")
            self.assertEqual(len(calls), 1)
            self.assertTrue(calls[0].get("local_files_only"))

            # 2. hf-mirror fails (simulating 308 -> LocalEntryNotFoundError) -> falls back to huggingface.co
            calls.clear()
            progress_msgs = []

            def fake_mirror_fail(**kwargs):
                calls.append(kwargs)
                if kwargs.get("local_files_only"):
                    raise FileNotFoundError("not cached")
                if kwargs.get("endpoint") == "https://hf-mirror.com":
                    raise RuntimeError("LocalEntryNotFoundError on 308")
                return "/tmp/remote/s3gen.safetensors"

            with mock.patch.object(huggingface_hub, "hf_hub_download", side_effect=fake_mirror_fail):
                res = download_models.download_hf_file_with_fallback(
                    repo_id="ResembleAI/chatterbox",
                    filename="s3gen.safetensors",
                    mirror="https://hf-mirror.com",
                    progress_callback=lambda msg, pct: progress_msgs.append((msg, pct)),
                    prefer_local=True,
                )
            self.assertEqual(res, "/tmp/remote/s3gen.safetensors")
            self.assertEqual([c.get("endpoint") for c in calls if not c.get("local_files_only")], [
                "https://hf-mirror.com",
                "https://huggingface.co",
            ])
            self.assertTrue(any("huggingface.co" in msg for msg, _ in progress_msgs))

            # 3. Reverse fallback: huggingface.co fails -> falls back to hf-mirror.com
            calls.clear()

            def fake_official_fail(**kwargs):
                calls.append(kwargs)
                if kwargs.get("local_files_only"):
                    raise FileNotFoundError("not cached")
                if kwargs.get("endpoint") == "https://huggingface.co":
                    raise RuntimeError("official endpoint unreachable")
                return "/tmp/mirror/s3gen.safetensors"

            with mock.patch.object(huggingface_hub, "hf_hub_download", side_effect=fake_official_fail):
                res = download_models.download_hf_file_with_fallback(
                    repo_id="ResembleAI/chatterbox",
                    filename="s3gen.safetensors",
                    mirror="",
                    prefer_local=True,
                )
            self.assertEqual(res, "/tmp/mirror/s3gen.safetensors")
            self.assertEqual([c.get("endpoint") for c in calls if not c.get("local_files_only")], [
                "https://huggingface.co",
                "https://hf-mirror.com",
            ])
        finally:
            if orig_env is None:
                os.environ.pop("HF_ENDPOINT", None)
            else:
                os.environ["HF_ENDPOINT"] = orig_env
            if orig_const is not None:
                download_models._sync_hf_endpoint(orig_const)
            if orig_const_tpl is not None:
                hf_consts.HUGGINGFACE_CO_URL_TEMPLATE = orig_const_tpl
            if orig_fd_tpl is not None:
                hf_fd.HUGGINGFACE_CO_URL_TEMPLATE = orig_fd_tpl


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
            "/app.js",
            "/graph.js",
            "/template-builder.js",
            "/mobile.js",
            "/vc.js",
            "/style.css",
            "/api/status",
            "/api/models/status",
            "/api/voices",
        ]:
            res = self.client.get(path)
            self.assertEqual(res.status_code, 200, f"{path} returned {res.status_code}")

        index_html = (server.STATIC_DIR / "index.html").read_text(encoding="utf-8")
        local_assets = sorted(
            {
                m.split("?", 1)[0].split("#", 1)[0]
                for m in re.findall(r'(?:src|href)="\./([^"]+)"', index_html)
            }
        )
        self.assertIn("template-builder.js", local_assets)
        for asset in local_assets:
            res = self.client.get(f"/{asset}")
            self.assertEqual(res.status_code, 200, f"/{asset} returned {res.status_code}")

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


class VcConfigTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.orig_dir = vc_config.CALIBRATIONS_DIR
        self.orig_file = vc_config.VC_CONFIG_FILE
        vc_config.CALIBRATIONS_DIR = self.tmp_dir
        vc_config.VC_CONFIG_FILE = self.tmp_dir / "calibration_config.json"

    def tearDown(self):
        vc_config.CALIBRATIONS_DIR = self.orig_dir
        vc_config.VC_CONFIG_FILE = self.orig_file
        self._tmp.cleanup()

    def test_config_validation_and_clamping(self):
        cfg = vc_config.update_vc_config({
            "vc_engine": "seed-vc",
            "chatterbox_steps": 999,
            "chatterbox_chunk_sec": 2.0,
            "seed_vc_mode": "v1_f0",
            "seed_vc_steps": -5,
            "seed_vc_semi_tone_shift": 50,
            "global_enabled": True,  # 无范本文件时应自动关闭
        })
        self.assertEqual(cfg["vc_engine"], "seed-vc")
        self.assertEqual(cfg["chatterbox_steps"], 30)
        self.assertEqual(cfg["chatterbox_chunk_sec"], 10.0)
        self.assertEqual(cfg["seed_vc_mode"], "v1_f0")
        self.assertEqual(cfg["seed_vc_steps"], 4)
        self.assertEqual(cfg["seed_vc_semi_tone_shift"], 24)
        self.assertFalse(cfg["global_enabled"])

    def test_global_and_node_calibration_lifecycle(self):
        src = self.tmp_dir / "src.wav"
        _write_test_wav(src)

        saved_g = vc_config.save_global_calibration_audio(src, "下一站草桥", duration=1.5, enabled=True)
        self.assertTrue(saved_g["global_enabled"])
        self.assertIsNotNone(vc_config.resolve_calibration_wav(vc_config.GLOBAL_GUIDE_ID))

        cleared = vc_config.clear_global_calibration()
        self.assertFalse(cleared["global_enabled"])
        self.assertIsNone(vc_config.resolve_calibration_wav(vc_config.GLOBAL_GUIDE_ID))

        node_meta = vc_config.save_node_calibration_audio(src, label="P1", duration=0.8)
        cal_id = node_meta["calibration_audio_id"]
        self.assertTrue(cal_id.startswith("node_cal_"))
        self.assertIsNotNone(vc_config.resolve_calibration_wav(cal_id))
        self.assertIsNone(vc_config.resolve_calibration_wav("../server"))
        self.assertFalse(vc_config.delete_node_calibration_audio(vc_config.GLOBAL_GUIDE_ID))
        self.assertTrue(vc_config.delete_node_calibration_audio(cal_id))
        self.assertIsNone(vc_config.resolve_calibration_wav(cal_id))


class VcEngineTests(unittest.TestCase):
    def test_split_and_stitch_short_and_long_audio(self):
        sr = 16000
        # 短音频 -> 单块
        short_wav = np.sin(2.0 * np.pi * 220.0 * np.arange(sr * 3) / sr).astype(np.float32) * 0.2
        self.assertEqual(vc_engine.split_audio_chunks(short_wav, sr, max_chunk_sec=20.0), [(0, short_wav.size)])

        # 长音频（含自然静音谷底）-> 多块且无缝覆盖
        t = np.arange(sr * 2) / sr
        tone = (np.sin(2.0 * np.pi * 330.0 * t) * 0.3).astype(np.float32)
        silence = np.zeros(int(sr * 0.6), dtype=np.float32)
        long_wav = np.concatenate([tone] * 6 + [silence] + [tone] * 6 + [silence] + [tone] * 6)
        spans = vc_engine.split_audio_chunks(long_wav, sr, max_chunk_sec=14.0, min_chunk_sec=6.0)
        self.assertGreater(len(spans), 1)
        self.assertEqual(spans[0][0], 0)
        self.assertEqual(spans[-1][1], long_wav.size)

        chunks = [long_wav[s:e] for s, e in spans]
        overlaps = [max(0, spans[i - 1][1] - spans[i][0]) for i in range(1, len(spans))]
        stitched = vc_engine.stitch_audio_chunks(chunks, overlaps)
        self.assertFalse(np.isnan(stitched).any())
        self.assertLessEqual(float(np.max(np.abs(stitched))), 0.99)
        self.assertAlmostEqual(stitched.size, long_wav.size, delta=2)

        # 连续无静音长波形交叉淡化
        cont_wav = np.sin(2.0 * np.pi * 440.0 * np.arange(sr * 25) / sr).astype(np.float32) * 0.5
        c_spans = vc_engine.split_audio_chunks(cont_wav, sr, max_chunk_sec=12.0, min_chunk_sec=6.0)
        self.assertGreaterEqual(len(c_spans), 3)
        c_chunks = [cont_wav[s:e] for s, e in c_spans]
        c_ov = [max(0, c_spans[i - 1][1] - c_spans[i][0]) for i in range(1, len(c_spans))]
        c_out = vc_engine.stitch_audio_chunks(c_chunks, c_ov)
        self.assertFalse(np.isnan(c_out).any())
        self.assertAlmostEqual(c_out.size, cont_wav.size, delta=2)

    def test_build_seed_vc_command_and_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            plugin_dir = Path(tmp) / "seed-vc"
            plugin_dir.mkdir()
            (plugin_dir / "inference_v2.py").write_text("# v2", encoding="utf-8")
            (plugin_dir / "inference.py").write_text("# v1", encoding="utf-8")
            py_exe = Path(tmp) / "python3"
            py_exe.write_text("#!/bin/sh\n", encoding="utf-8")
            os.chmod(py_exe, 0o755)
            src = Path(tmp) / "src.wav"
            tgt = Path(tmp) / "tgt.wav"
            out_dir = Path(tmp) / "out"
            _write_test_wav(src)
            _write_test_wav(tgt)

            # 缺失目录探针
            miss = vc_engine.get_seed_vc_status({"seed_vc_plugin_dir": str(Path(tmp) / "missing")})
            self.assertFalse(miss["ready"])

            # 模拟就绪目录探针
            ok_st = vc_engine.get_seed_vc_status({"seed_vc_plugin_dir": str(plugin_dir), "seed_vc_python": str(py_exe)})
            self.assertTrue(ok_st["ready"])
            self.assertTrue(ok_st["has_v2"])
            self.assertTrue(ok_st["has_v1"])

            cmd_v2 = vc_engine.build_seed_vc_command(
                plugin_dir, py_exe, src, tgt, out_dir,
                {"seed_vc_mode": "v2", "seed_vc_steps": 30, "seed_vc_convert_style": True},
                {"is_gpu": True, "device": "cuda"},
            )
            self.assertIn("inference_v2.py", cmd_v2[1])
            self.assertIn("--convert-style", cmd_v2)
            self.assertIn("true", cmd_v2)

            cmd_v1 = vc_engine.build_seed_vc_command(
                plugin_dir, py_exe, src, tgt, out_dir,
                {"seed_vc_mode": "v1_f0", "seed_vc_f0_condition": True, "seed_vc_semi_tone_shift": 3},
                {"is_gpu": False, "device": "cpu"},
            )
            self.assertIn("inference.py", cmd_v1[1])
            self.assertIn("--fp16", cmd_v1)
            self.assertIn("False", cmd_v1)
            self.assertIn("--semi-tone-shift", cmd_v1)
            self.assertIn("3", cmd_v1)

            # 模拟子进程生成 WAV 并收集输出
            final_out = Path(tmp) / "final.wav"

            def fake_run(cmd, **kwargs):
                real_out_dir = Path(cmd[cmd.index("--output") + 1])
                gen_wav = real_out_dir / "vc_v2_src_tgt.wav"
                _write_test_wav(gen_wav, duration_sec=0.3)

                class _Res:
                    returncode = 0
                    stdout = "ok"
                    stderr = ""
                return _Res()

            with mock.patch.object(vc_engine.subprocess, "run", side_effect=fake_run):
                info = vc_engine.convert_seed_vc(
                    src, tgt, final_out,
                    {"seed_vc_plugin_dir": str(plugin_dir), "seed_vc_python": str(py_exe), "seed_vc_mode": "v2"},
                    {"is_gpu": True, "device": "cuda"},
                )
            self.assertTrue(final_out.exists())
            self.assertEqual(info["engine"], "seed-vc")
            self.assertEqual(info["mode"], "v2")

    def test_install_seed_vc_recovers_dirty_dir_and_falls_back_mirror(self):
        with tempfile.TemporaryDirectory() as tmp:
            plugins_dir = Path(tmp) / "plugins"
            plugin_dir = plugins_dir / "seed-vc"
            dirty_git = plugin_dir / ".git"
            dirty_git.mkdir(parents=True)
            (dirty_git / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")

            attempts = []
            progress_events = []

            def fake_clone(repo_url, dest_dir, env, progress_cb=None, timeout=360):
                attempts.append(repo_url)
                if len(attempts) == 1:
                    raise RuntimeError("拉取超时")
                dest_dir.mkdir(parents=True, exist_ok=True)
                (dest_dir / "inference_v2.py").write_text("# v2\n", encoding="utf-8")
                (dest_dir / "requirements.txt").write_text("einx\n", encoding="utf-8")
                if progress_cb:
                    progress_cb("正在拉取 Seed-VC 源码: 接收对象 100%", 27)

            def fake_run(cmd, **kwargs):
                if len(cmd) >= 4 and cmd[1:3] == ["-m", "venv"]:
                    venv_dir = Path(cmd[3])
                    py_path = vc_engine._default_venv_python(venv_dir.parent)
                    py_path.parent.mkdir(parents=True, exist_ok=True)
                    py_path.write_text("#!/bin/sh\n", encoding="utf-8")
                    os.chmod(py_path, 0o755)

                class _Res:
                    returncode = 0
                    stdout = "ok"
                    stderr = ""
                return _Res()

            with (
                mock.patch.object(vc_engine, "PLUGINS_DIR", plugins_dir),
                mock.patch.object(vc_engine, "DEFAULT_SEED_VC_DIR", plugin_dir),
                mock.patch.object(vc_engine.shutil, "which", side_effect=lambda name: "/usr/bin/git" if name == "git" else None),
                mock.patch.object(vc_engine, "_find_uv_cmd", return_value=None),
                mock.patch.object(vc_engine, "_run_git_clone_with_progress", side_effect=fake_clone),
                mock.patch.object(vc_engine.subprocess, "run", side_effect=fake_run),
            ):
                status = vc_engine.install_seed_vc_plugin(
                    repo_url="https://github.com/Plachtaa/seed-vc.git",
                    progress_cb=lambda msg, pct: progress_events.append((msg, pct)),
                )

            self.assertTrue(status["ready"])
            self.assertEqual(len(attempts), 2)
            self.assertEqual(attempts[0], "https://github.com/Plachtaa/seed-vc.git")
            self.assertNotEqual(attempts[1], attempts[0])
            self.assertIn(attempts[1], vc_engine.ALLOWED_SEED_VC_REPOS)
            self.assertTrue((plugin_dir / "inference_v2.py").is_file())
            self.assertFalse((plugins_dir / ".seed-vc-installing").exists())
            self.assertEqual(progress_events[-1][1], 100)

    def test_install_seed_vc_pypi_403_falls_back_to_next_mirror(self):
        with tempfile.TemporaryDirectory() as tmp:
            plugins_dir = Path(tmp) / "plugins"
            plugin_dir = plugins_dir / "seed-vc"
            plugin_dir.mkdir(parents=True)
            (plugin_dir / "inference_v2.py").write_text("# v2\n", encoding="utf-8")
            (plugin_dir / "requirements.txt").write_text("einx\n", encoding="utf-8")
            py_path = vc_engine._default_venv_python(plugin_dir)
            py_path.parent.mkdir(parents=True)
            py_path.write_text("#!/bin/sh\n", encoding="utf-8")
            os.chmod(py_path, 0o755)

            pip_indexes_tried = []

            def fake_run(cmd, **kwargs):
                class _Res:
                    returncode = 0
                    stdout = "ok"
                    stderr = ""

                if "--default-index" in cmd:
                    idx_url = cmd[cmd.index("--default-index") + 1]
                    pip_indexes_tried.append(idx_url)
                    if "tuna.tsinghua.edu.cn" in idx_url:
                        res = _Res()
                        res.returncode = 1
                        res.stderr = "An index (https://pypi.tuna.tsinghua.edu.cn/simple) returned a 403 Forbidden error."
                        return res
                return _Res()

            with (
                mock.patch.dict(
                    os.environ,
                    {
                        "PIP_INDEX_URL": "https://pypi.tuna.tsinghua.edu.cn/simple",
                        "UV_DEFAULT_INDEX": "https://pypi.tuna.tsinghua.edu.cn/simple",
                    },
                    clear=False,
                ),
                mock.patch.object(vc_engine, "PLUGINS_DIR", plugins_dir),
                mock.patch.object(vc_engine, "DEFAULT_SEED_VC_DIR", plugin_dir),
                mock.patch.object(vc_engine, "_find_uv_cmd", return_value="/usr/local/bin/uv"),
                mock.patch.object(vc_engine.subprocess, "run", side_effect=fake_run),
            ):
                status = vc_engine.install_seed_vc_plugin()

            self.assertTrue(status["ready"])
            self.assertIn("https://pypi.tuna.tsinghua.edu.cn/simple", pip_indexes_tried)
            self.assertIn("https://mirrors.aliyun.com/pypi/simple", pip_indexes_tried)

    def test_convert_seed_vc_hf_endpoint_fallback_and_torch_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            plugin_dir = Path(tmp) / "seed-vc"
            plugin_dir.mkdir()
            (plugin_dir / "inference_v2.py").write_text("# v2\n", encoding="utf-8")
            py_exe = Path(tmp) / "python3"
            py_exe.write_text("#!/bin/sh\n", encoding="utf-8")
            os.chmod(py_exe, 0o755)
            src = Path(tmp) / "src.wav"
            tgt = Path(tmp) / "tgt.wav"
            final_out = Path(tmp) / "final.wav"
            _write_test_wav(src)
            _write_test_wav(tgt)

            tried_endpoints = []
            progress_events = []

            def fake_run(cmd, **kwargs):
                run_env = kwargs.get("env", {})
                ep = run_env.get("HF_ENDPOINT")
                tried_endpoints.append(ep)
                self.assertEqual(run_env.get("TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD"), "1")

                class _Res:
                    returncode = 0
                    stdout = ""
                    stderr = ""

                if ep == "https://hf-mirror.com":
                    res = _Res()
                    res.returncode = 1
                    res.stderr = (
                        'OSError("We couldn\'t connect to \'https://hf-mirror.com\' '
                        'to load this file, couldn\'t find it in the cached files")'
                    )
                    return res

                real_out_dir = Path(cmd[cmd.index("--output") + 1])
                _write_test_wav(real_out_dir / "vc_v2_src_tgt.wav", duration_sec=0.3)
                return _Res()

            with (
                mock.patch.dict(os.environ, {"HF_ENDPOINT": "https://hf-mirror.com"}, clear=False),
                mock.patch.object(vc_engine, "subprocess") as mock_sub,
            ):
                mock_sub.run.side_effect = fake_run
                info = vc_engine.convert_seed_vc(
                    src,
                    tgt,
                    final_out,
                    {"seed_vc_plugin_dir": str(plugin_dir), "seed_vc_python": str(py_exe), "seed_vc_mode": "v2"},
                    {"is_gpu": True, "device": "mps"},
                    progress_cb=lambda msg, pct: progress_events.append((msg, pct)),
                )

            self.assertTrue(final_out.exists())
            self.assertEqual(info["engine"], "seed-vc")
            self.assertEqual(tried_endpoints, ["https://hf-mirror.com", "https://huggingface.co"])
            self.assertTrue(any("huggingface.co" in msg for msg, _ in progress_events))


class VcAndCalibrationServerTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(server.app)
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.orig_cal_dir = vc_config.CALIBRATIONS_DIR
        self.orig_cal_file = vc_config.VC_CONFIG_FILE
        self.orig_server_cal_dir = server.CALIBRATIONS_DIR
        self.orig_outputs_dir = server.OUTPUTS_DIR
        cal_sub = self.tmp_dir / "cal"
        out_sub = self.tmp_dir / "out"
        cal_sub.mkdir()
        out_sub.mkdir()
        vc_config.CALIBRATIONS_DIR = cal_sub
        vc_config.VC_CONFIG_FILE = cal_sub / "calibration_config.json"
        server.CALIBRATIONS_DIR = cal_sub
        server.OUTPUTS_DIR = out_sub

    def tearDown(self):
        vc_config.CALIBRATIONS_DIR = self.orig_cal_dir
        vc_config.VC_CONFIG_FILE = self.orig_cal_file
        server.CALIBRATIONS_DIR = self.orig_server_cal_dir
        server.OUTPUTS_DIR = self.orig_outputs_dir
        self._tmp.cleanup()

    def test_vc_status_config_static_and_security(self):
        self.assertEqual(self.client.get("/vc.js").status_code, 200)
        st_res = self.client.get("/api/vc/status")
        self.assertEqual(st_res.status_code, 200)
        st = st_res.json()
        self.assertIn("chatterbox", st)
        self.assertIn("seed_vc", st)

        cfg_res = self.client.post("/api/vc/config", json={"chatterbox_steps": 16})
        self.assertEqual(cfg_res.status_code, 200)
        self.assertEqual(cfg_res.json()["config"]["chatterbox_steps"], 16)

        # 非白名单 Seed-VC 仓库拒绝
        bad_repo = self.client.post(
            "/api/vc/plugins/seed-vc/install",
            data={"repo_url": "https://evil.example.com/seed-vc.git"},
        )
        self.assertEqual(bad_repo.status_code, 400)

        # /calibrations/ 禁止读取配置文件与路径穿越
        self.assertEqual(self.client.get("/calibrations/calibration_config.json").status_code, 404)
        self.assertEqual(self.client.get("/calibrations/../server.py").status_code, 404)

        # token 鉴权保护
        orig_token = server.SERVER_RUNTIME.get("token", "")
        try:
            server.SERVER_RUNTIME["token"] = "vcsecret"
            self.assertEqual(self.client.get("/api/vc/status").status_code, 401)
            self.assertEqual(self.client.get("/api/calibration/config").status_code, 401)
            self.assertEqual(self.client.get("/calibrations/global_guide.wav").status_code, 401)
            self.assertEqual(
                self.client.get("/api/vc/status", headers={"X-CGo-Token": "vcsecret"}).status_code,
                200,
            )
        finally:
            server.SERVER_RUNTIME["token"] = orig_token

    def test_vc_convert_and_dual_level_calibration_routing(self):
        wav_path = self.tmp_dir / "sample.wav"
        _write_test_wav(wav_path, duration_sec=0.4)
        wav_bytes = wav_path.read_bytes()

        # 缺少源音频拒绝
        self.assertEqual(
            self.client.post("/api/vc/convert", data={"target_voice_id": "preset_gentle_female"}).status_code,
            400,
        )

        # 模拟 VC 转换（音色库目标）
        def fake_vc(source_wav, target_wav, output_wav, engine, config, hw, ffmpeg_dir=None, progress_cb=None):
            _write_test_wav(output_wav, duration_sec=0.4)
            return {"engine": engine, "duration": 0.4, "chunks": 1, "device": "cpu"}

        with (
            mock.patch.object(server, "_transcode_to_wav_sync", side_effect=lambda s, d: d.write_bytes(wav_bytes)),
            mock.patch.object(server, "convert_voice_audio", side_effect=fake_vc),
        ):
            res = self.client.post(
                "/api/vc/convert",
                data={"target_voice_id": "preset_gentle_female", "engine": "chatterbox"},
                files={"source_audio": ("src.wav", wav_bytes, "audio/wav")},
            )
            self.assertEqual(res.status_code, 200)
            tid = res.json()["task_id"]
            t_res = self.client.get(f"/api/tasks/{tid}")
            self.assertEqual(t_res.status_code, 200)
            self.assertEqual(t_res.json()["status"], "completed")
            self.assertTrue(t_res.json()["audio_url"].endswith("_converted.wav"))

            # 临时上传目标音频转换
            res2 = self.client.post(
                "/api/vc/convert",
                data={"engine": "chatterbox"},
                files={
                    "source_audio": ("src.wav", wav_bytes, "audio/wav"),
                    "target_audio": ("tgt.wav", wav_bytes, "audio/wav"),
                },
            )
            self.assertEqual(res2.status_code, 200)

            # 全局范本上传 -> 验证两阶段 F5-TTS(guide) -> VC(target)
            g_res = self.client.post(
                "/api/calibration/global",
                data={"prompt_text": "下一站草桥", "enabled": "true"},
                files={"audio_file": ("guide.wav", wav_bytes, "audio/wav")},
            )
            self.assertEqual(g_res.status_code, 200)
            self.assertTrue(g_res.json()["calibration"]["global_enabled"])

            # 节点级实录上传
            n_res = self.client.post(
                "/api/calibration/node",
                data={"label": "P1"},
                files={"audio_file": ("node.wav", wav_bytes, "audio/wav")},
            )
            self.assertEqual(n_res.status_code, 200)
            node_cal_id = n_res.json()["calibration_audio_id"]

            calls = []

            def spy_f5(ref_audio, prompt_text, text, output_path, speed=1.0):
                calls.append(("f5", Path(ref_audio).name))
                _write_test_wav(output_path, duration_sec=0.3)
                return True

            def spy_vc(source_wav, target_wav, output_wav, engine, config, hw, ffmpeg_dir=None, progress_cb=None):
                calls.append(("vc", Path(source_wav).name, Path(target_wav).name))
                _write_test_wav(output_wav, duration_sec=0.3)
                return {"engine": engine, "duration": 0.3, "chunks": 1, "device": "cpu"}

            ref = server.VOICES_DIR / "sample_female.wav"
            out_file = self.tmp_dir / "out.wav"
            with (
                mock.patch.object(server, "synthesize_sentence_f5", side_effect=spy_f5),
                mock.patch.object(server, "convert_voice_audio", side_effect=spy_vc),
            ):
                # 1. 节点级实录精确矫正 -> 跳过 F5-TTS，直接 VC
                ok1, mode1, err1 = server.synthesize_sentence_with_calibration(
                    ref, "示例", "下一站", out_file, calibration_audio_id=node_cal_id
                )
                self.assertTrue(ok1)
                self.assertEqual(mode1, "node_cal")
                self.assertEqual(err1, "")
                self.assertEqual(len(calls), 1)
                self.assertEqual(calls[0][0], "vc")
                self.assertEqual(calls[0][1], f"{node_cal_id}.wav")

                # 2. 全局范本矫正 -> Stage 1 F5-TTS(global_guide.wav) -> Stage 2 VC(sample_female.wav)
                calls.clear()
                ok2, mode2, err2 = server.synthesize_sentence_with_calibration(
                    ref, "示例", "下一站", out_file
                )
                self.assertTrue(ok2)
                self.assertEqual(mode2, "global_cal")
                self.assertEqual(err2, "")
                self.assertEqual(calls[0], ("f5", "global_guide.wav"))
                self.assertEqual(calls[1][0], "vc")
                self.assertEqual(calls[1][2], "sample_female.wav")

                # 3. 节点矫正 ID 缺失时绝不静默降级为 standard F5-TTS
                calls.clear()
                ok3, mode3, err3 = server.synthesize_sentence_with_calibration(
                    ref, "示例", "下一站", out_file, calibration_audio_id="node_cal_missing0"
                )
                self.assertFalse(ok3)
                self.assertEqual(mode3, "node_cal")
                self.assertTrue(err3)
                self.assertEqual(calls, [])

            # 4. 全局范本 Stage 1 失败时绝不静默降级为 standard F5-TTS
            with mock.patch.object(server, "synthesize_sentence_f5", return_value=False):
                ok4, mode4, err4 = server.synthesize_sentence_with_calibration(
                    ref, "示例", "下一站", out_file, use_global_calibration=True
                )
                self.assertFalse(ok4)
                self.assertEqual(mode4, "global_cal")
                self.assertIn("全局语气矫正生成失败", err4)

            # 5. /api/calibration/config 返回 global_audio_mtime 防缓存字段
            cal_cfg = self.client.get("/api/calibration/config").json()
            self.assertIn("global_audio_mtime", cal_cfg)
            self.assertGreater(cal_cfg["global_audio_mtime"], 0)

            # 清理节点实录
            del_res = self.client.delete(f"/api/calibration/node/{node_cal_id}")
            self.assertEqual(del_res.status_code, 200)

    def test_security_config_cannot_override_plugin_paths_and_rejects_sh(self):
        # 普通 /api/vc/config 必须忽略 seed_vc_plugin_dir 与 seed_vc_python
        res = self.client.post(
            "/api/vc/config",
            json={
                "seed_vc_plugin_dir": "/tmp/evil_dir",
                "seed_vc_python": "/bin/sh",
                "chatterbox_steps": 14,
            },
        )
        self.assertEqual(res.status_code, 200)
        cfg = res.json()["config"]
        self.assertEqual(cfg["seed_vc_plugin_dir"], "")
        self.assertEqual(cfg["seed_vc_python"], "")
        self.assertEqual(cfg["chatterbox_steps"], 14)

        # /api/vc/plugins/seed-vc/configure 必须拒绝 /bin/sh 等非 Python 可执行文件
        bad_py = self.client.post(
            "/api/vc/plugins/seed-vc/configure",
            json={"plugin_dir": "", "python_path": "/bin/sh"},
        )
        self.assertEqual(bad_py.status_code, 400)

        # 裸 torch / torchaudio 行也应被 _build_filtered_seed_vc_requirements 正确过滤
        req_dir = self.tmp_dir / "fake_seed_vc"
        req_dir.mkdir()
        (req_dir / "requirements.txt").write_text(
            "torch\ntorchaudio\ntorchvision>=0.15\ngradio\nFreeSimpleGUI\nsounddevice\neinx\n",
            encoding="utf-8",
        )
        filtered = vc_engine._build_filtered_seed_vc_requirements(req_dir)
        lines = [ln.strip().lower() for ln in filtered.read_text(encoding="utf-8").splitlines() if ln.strip()]
        self.assertNotIn("torch", lines)
        self.assertNotIn("torchaudio", lines)
        self.assertNotIn("gradio", lines)
        self.assertFalse(any(ln.startswith("torchvision") for ln in lines))
        self.assertIn("einx", lines)

    def test_slot_guide_calibration_and_preview_contract(self):
        wav_path = self.tmp_dir / "slot_guide.wav"
        _write_test_wav(wav_path, duration_sec=0.4)
        wav_bytes = wav_path.read_bytes()

        with (
            mock.patch.object(server, "_transcode_to_wav_sync", side_effect=lambda s, d: d.write_bytes(wav_bytes)),
            mock.patch.object(server, "_transcribe_file_sync", return_value="自动识别台词"),
        ):
            # 上传格位样板（显式传入精准 prompt_text）
            up_res = self.client.post(
                "/api/calibration/node",
                data={"label": "西单-departing", "prompt_text": "下一站，西单。", "auto_transcribe": "true"},
                files={"audio_file": ("xidan.wav", wav_bytes, "audio/wav")},
            )
            self.assertEqual(up_res.status_code, 200)
            up_json = up_res.json()
            guide_id = up_json["calibration_audio_id"]
            self.assertEqual(up_json["prompt_text"], "下一站，西单。")

            # 未传 prompt_text 且 auto_transcribe=true 时自动回填识别文本
            up_auto = self.client.post(
                "/api/calibration/node",
                data={"label": "西单-auto", "auto_transcribe": "true"},
                files={"audio_file": ("auto.wav", wav_bytes, "audio/wav")},
            )
            self.assertEqual(up_auto.status_code, 200)
            self.assertEqual(up_auto.json()["prompt_text"], "自动识别台词")
            auto_id = up_auto.json()["calibration_audio_id"]

        calls = []

        def spy_f5(ref_audio, prompt_text, text, output_path, speed=1.0):
            calls.append(("f5", Path(ref_audio).name, prompt_text, text))
            _write_test_wav(output_path, duration_sec=0.3)
            return True

        def spy_vc(source_wav, target_wav, output_wav, engine, config, hw, ffmpeg_dir=None, progress_cb=None):
            calls.append(("vc", Path(source_wav).name, Path(target_wav).name, engine))
            _write_test_wav(output_wav, duration_sec=0.3)
            return {"engine": engine, "duration": 0.3, "chunks": 1, "device": "cpu"}

        ref = server.VOICES_DIR / "sample_female.wav"
        out_file = self.tmp_dir / "slot_out.wav"
        with (
            mock.patch.object(server, "synthesize_sentence_f5", side_effect=spy_f5),
            mock.patch.object(server, "convert_voice_audio", side_effect=spy_vc),
            mock.patch.object(server, "optimize_phrase_segment_audio", side_effect=lambda *a, **kw: None),
        ):
            # 1. synthesize_sentence_with_calibration 按格位学习二阶段（slot_guide_cal）
            ok, mode, err = server.synthesize_sentence_with_calibration(
                ref,
                "音色原文本",
                "下一站，东单。",
                out_file,
                prosody_guide_id=guide_id,
                prosody_guide_text="下一站，西单。",
                vc_engine_override="chatterbox",
            )
            self.assertTrue(ok)
            self.assertEqual(mode, "slot_guide_cal")
            self.assertEqual(err, "")
            self.assertEqual(calls[0], ("f5", f"{guide_id}.wav", "下一站，西单。", "下一站，东单。"))
            self.assertEqual(calls[1][0], "vc")
            self.assertEqual(calls[1][2], "sample_female.wav")
            self.assertEqual(calls[1][3], "chatterbox")

            # 2. POST /api/phrase/preview 正常走 slot_guide_cal 并透传 vc_engine
            calls.clear()
            prev_ok = self.client.post(
                "/api/phrase/preview",
                json={
                    "text": "下一站，王府井。",
                    "voice_id": "preset_gentle_female",
                    "prosody_guide_id": guide_id,
                    "prosody_guide_text": "下一站，西单。",
                    "vc_engine": "seed_vc",
                },
            )
            self.assertEqual(prev_ok.status_code, 200)
            self.assertEqual(prev_ok.json()["mode"], "slot_guide_cal")
            self.assertEqual(calls[1][3], "seed_vc")

            # 3. 非法 vc_engine 返回 400
            prev_bad_eng = self.client.post(
                "/api/phrase/preview",
                json={"text": "下一站", "vc_engine": "evil_engine"},
            )
            self.assertEqual(prev_bad_eng.status_code, 400)

            # 4. 不存在的 prosody_guide_id / calibration_audio_id 返回 404 + GUIDE_NOT_FOUND
            prev_404 = self.client.post(
                "/api/phrase/preview",
                json={"text": "下一站", "prosody_guide_id": "node_cal_missing9"},
            )
            self.assertEqual(prev_404.status_code, 404)
            self.assertIn("GUIDE_NOT_FOUND", prev_404.json()["detail"])

            prev_cal_404 = self.client.post(
                "/api/phrase/preview",
                json={"text": "下一站", "calibration_audio_id": "node_cal_missing8"},
            )
            self.assertEqual(prev_cal_404.status_code, 404)
            self.assertIn("GUIDE_NOT_FOUND", prev_cal_404.json()["detail"])

        # 5. Stage 1 失败绝不静默退回 standard
        with mock.patch.object(server, "synthesize_sentence_f5", return_value=False):
            ok_fail, mode_fail, err_fail = server.synthesize_sentence_with_calibration(
                ref,
                "音色原文本",
                "下一站，东单。",
                out_file,
                prosody_guide_id=guide_id,
                prosody_guide_text="下一站，西单。",
            )
            self.assertFalse(ok_fail)
            self.assertEqual(mode_fail, "slot_guide_cal")
            self.assertIn("参考样板语气生成失败", err_fail)

        # 清理
        self.client.delete(f"/api/calibration/node/{guide_id}")
        self.client.delete(f"/api/calibration/node/{auto_id}")

    def test_pronunciation_overrides_and_bilingual_vc_endpoint(self):
        from f5_tts.infer import utils_infer

        orig_fn = utils_infer.convert_char_to_pinyin
        # 1. 验证请求级多音字精准覆写（含中文句与中英混排句）及退出后无全局污染
        overrides = [
            {"phrase": "朝阳", "pinyins": ["chao2", "yang2"]},
            {"phrase": "马家堡", "pinyins": ["ma3", "jia1", "pu4"]},
            {"phrase": "长椿街", "pinyins": ["chang2", "chun1", "jie1"]},
        ]
        with server._scoped_pronunciation_overrides(overrides):
            r_zh = "".join(utils_infer.convert_char_to_pinyin(["下一站，朝阳站。"])[0])
            r_mix = "".join(
                utils_infer.convert_char_to_pinyin(["The next station is 朝阳 Railway Station."])[0]
            )
            r_pu = "".join(utils_infer.convert_char_to_pinyin(["下一站，马家堡。"])[0])
            r_chang = "".join(utils_infer.convert_char_to_pinyin(["下一站，长椿街。"])[0])
        self.assertIn("chao2", r_zh)
        self.assertNotIn("zhao1", r_zh)
        self.assertIn("chao2", r_mix)
        self.assertIn("pu4", r_pu)
        self.assertIn("chang2", r_chang)
        self.assertIs(utils_infer.convert_char_to_pinyin, orig_fn)

        # 退出后恢复默认 pypinyin 行为（证明无全局污染）
        r_after = "".join(utils_infer.convert_char_to_pinyin(["下一站，朝阳站。"])[0])
        self.assertIn("zhao1", r_after)

        # 2. 验证 /api/phrase/realtime 与 /api/phrase/preview 透传 pronunciation_overrides
        captured_rt = {}
        captured_prev = {}

        def fake_rt(ref_audio, prompt_text, text, speed=1.0, quality="fast", pronunciation_overrides=None):
            captured_rt["ov"] = server._sanitize_pronunciation_overrides(pronunciation_overrides)
            buf = self.tmp_dir / "rt.wav"
            _write_test_wav(buf, duration_sec=0.2)
            return buf.read_bytes(), 12, quality

        def fake_prev(
            ref_audio,
            prompt_text,
            text,
            output_path,
            speed=1.0,
            calibration_audio_id=None,
            use_global_calibration=None,
            vc_engine_override=None,
            prosody_guide_id=None,
            prosody_guide_text=None,
            pronunciation_overrides=None,
        ):
            captured_prev["ov"] = server._sanitize_pronunciation_overrides(pronunciation_overrides)
            _write_test_wav(output_path, duration_sec=0.2)
            return True, "standard", ""

        with (
            mock.patch.object(server, "synthesize_realtime_wav_bytes", side_effect=fake_rt),
            mock.patch.object(server, "synthesize_sentence_with_calibration", side_effect=fake_prev),
            mock.patch.object(server, "optimize_phrase_segment_audio", side_effect=lambda *a, **kw: None),
        ):
            rt_res = self.client.post(
                "/api/phrase/realtime",
                json={
                    "text": "The next station is 朝阳 Railway Station.",
                    "voice_id": "preset_gentle_female",
                    "pronunciation_overrides": [{"phrase": "朝阳", "pinyins": ["chao2", "yang2"]}],
                },
            )
            self.assertEqual(rt_res.status_code, 200)
            self.assertEqual(captured_rt["ov"], [{"phrase": "朝阳", "pinyins": ["chao2", "yang2"]}])

            pv_res = self.client.post(
                "/api/phrase/preview",
                json={
                    "text": "下一站，朝阳站。",
                    "voice_id": "preset_gentle_female",
                    "pronunciation_overrides": [{"phrase": "朝阳", "pinyins": ["chao2", "yang2"]}],
                },
            )
            self.assertEqual(pv_res.status_code, 200)
            self.assertEqual(captured_prev["ov"], [{"phrase": "朝阳", "pinyins": ["chao2", "yang2"]}])

        # 3. 验证 /api/phrase/bilingual-vc 参数校验、纯英文快路径及中英混合 VC 融合路径
        bad_empty = self.client.post("/api/phrase/bilingual-vc", json={"segments": []})
        self.assertEqual(bad_empty.status_code, 400)
        bad_lang = self.client.post("/api/phrase/bilingual-vc", json={"segments": [{"lang": "jp", "text": "a"}]})
        self.assertEqual(bad_lang.status_code, 400)
        bad_eng = self.client.post(
            "/api/phrase/bilingual-vc",
            json={"segments": [{"lang": "en", "text": "hi"}], "vc_engine": "bad"},
        )
        self.assertEqual(bad_eng.status_code, 400)

        f5_calls = []
        vc_calls = []

        def spy_f5(ref_audio, prompt_text, text, output_path, speed=1.0, pronunciation_overrides=None):
            f5_calls.append((Path(ref_audio).name, text, server._sanitize_pronunciation_overrides(pronunciation_overrides)))
            _write_test_wav(output_path, duration_sec=0.25)
            return True

        def spy_vc(source_wav, target_wav, output_wav, engine, config, hw, ffmpeg_dir=None, progress_cb=None):
            vc_calls.append((Path(source_wav).name, Path(target_wav).name, engine))
            _write_test_wav(output_wav, duration_sec=0.25)
            return {"engine": engine, "duration": 0.25, "chunks": 1, "device": "cpu"}

        # 确保存在两个不同参考音频音色
        voices_all = server.voice_mgr.get_all()
        en_vid = voices_all[0]["id"]
        zh_vid = voices_all[-1]["id"]
        if voices_all[0]["audio_filename"] == voices_all[-1]["audio_filename"]:
            zh_ref_tmp = server.VOICES_DIR / "test_zh_alt.wav"
            _write_test_wav(zh_ref_tmp, duration_sec=0.3)
            try:
                with mock.patch.object(server, "VOICES_DIR", server.VOICES_DIR):
                    pass
            finally:
                zh_ref_tmp.unlink(missing_ok=True)

        with (
            mock.patch.object(server, "synthesize_sentence_f5", side_effect=spy_f5),
            mock.patch.object(server, "convert_voice_audio", side_effect=spy_vc),
        ):
            # 纯英文快路径 -> 0 VC
            fast_res = self.client.post(
                "/api/phrase/bilingual-vc",
                json={
                    "segments": [{"lang": "en", "text": "The next station is Military Museum."}],
                    "voice_id_en": en_vid,
                    "voice_id_zh": zh_vid,
                },
            )
            self.assertEqual(fast_res.status_code, 200)
            self.assertEqual(fast_res.json()["vc_segments"], 0)
            self.assertEqual(len(vc_calls), 0)

            # 中英混合路径（若两音色不同则执行 VC），同时断言无未关闭文件 ResourceWarning
            import warnings
            f5_calls.clear()
            vc_calls.clear()
            with warnings.catch_warnings(record=True) as caught_warnings:
                warnings.simplefilter("always", ResourceWarning)
                mix_res = self.client.post(
                    "/api/phrase/bilingual-vc",
                    json={
                        "segments": [
                            {"lang": "en", "text": "The next station is"},
                            {"lang": "zh", "text": "朝阳"},
                            {"lang": "en", "text": "Railway Station."},
                        ],
                        "voice_id_en": en_vid,
                        "voice_id_zh": zh_vid,
                        "vc_engine": "chatterbox",
                        "pronunciation_overrides": [{"phrase": "朝阳", "pinyins": ["chao2", "yang2"]}],
                    },
                )
            res_warns = [w for w in caught_warnings if issubclass(w.category, ResourceWarning)]
            self.assertEqual(res_warns, [], f"bilingual-vc 存在未关闭文件句柄警告: {res_warns}")
            self.assertEqual(mix_res.status_code, 200)
            mix_json = mix_res.json()
            self.assertEqual(mix_json["mode"], "bilingual_vc")
            self.assertTrue(mix_json["audio_url"].startswith("/outputs/bivc_"))
            self.assertEqual(len(f5_calls), 3)
            self.assertEqual(f5_calls[1][1], "朝阳")
            self.assertEqual(f5_calls[1][2], [{"phrase": "朝阳", "pinyins": ["chao2", "yang2"]}])
            if voices_all[0]["audio_filename"] != voices_all[-1]["audio_filename"]:
                self.assertEqual(mix_json["vc_segments"], 1)
                self.assertEqual(vc_calls[0][1], voices_all[0]["audio_filename"])

    def test_chatterbox_stub_import_preserves_spec_and_status_endpoints(self):
        import importlib.util
        import sys
        import types

        # 1. 若本地已安装 chatterbox，真实调用 _import_chatterbox_s3gen 并确认 __spec__ 与状态接口正常
        cb_spec = None
        try:
            cb_spec = importlib.util.find_spec("chatterbox")
        except ValueError:
            cb_spec = None

        if cb_spec is not None:
            vc_engine._import_chatterbox_s3gen()
            self.assertIn("chatterbox", sys.modules)
            self.assertIsNotNone(getattr(sys.modules["chatterbox"], "__spec__", None))
            self.assertIn("chatterbox.models", sys.modules)
            self.assertIsNotNone(getattr(sys.modules["chatterbox.models"], "__spec__", None))
            ok, missing = download_models.is_chatterbox_runtime_installed()
            self.assertTrue(ok, f"chatterbox 运行时检测异常，missing={missing}")
            for endpoint in ("/api/status", "/api/models/status", "/api/vc/status"):
                res = self.client.get(endpoint)
                self.assertEqual(res.status_code, 200, f"{endpoint} returned {res.status_code}: {res.text}")

        # 2. 注入 __spec__=None 的合成模块，验证 download_models 与 /api/models/status 不再崩溃
        saved_cb = sys.modules.get("chatterbox")
        fake_cb = types.ModuleType("chatterbox")
        fake_cb.__path__ = [str(self.tmp_dir)]
        fake_cb.__spec__ = None
        sys.modules["chatterbox"] = fake_cb
        try:
            installed, _missing = download_models.is_chatterbox_runtime_installed()
            self.assertIsInstance(installed, bool)
            res = self.client.get("/api/models/status")
            self.assertEqual(res.status_code, 200)
        finally:
            if saved_cb is None:
                sys.modules.pop("chatterbox", None)
            else:
                sys.modules["chatterbox"] = saved_cb


if __name__ == "__main__":
    unittest.main()
