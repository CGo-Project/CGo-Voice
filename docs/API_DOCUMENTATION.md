# 📡 CGo Voice RESTful API 接口与拓扑协议规范

> 本文档详细定义 CGo Voice 后端服务暴露的标准 HTTP RESTful API 接口、数据交换格式与拓扑搭线图求解协议，便于开发者在外部业务系统、车务仿真软件或自动化流水线中集成调用。

---

## 1. 基础服务协议与约定

- **服务默认地址**：`http://127.0.0.1:7860`
- **数据交换格式**：请求体除文件上传外均为 `application/json`；响应格式统一为 JSON 结构；
- **编码字符集**：`UTF-8`；
- **并发与锁机制**：所有涉及模型推理与音频转码的计算受后端全局 `tts_engine_lock` 互斥保护，长耗时批处理接口均采用异步任务轮询模式。

---

## 2. 核心 API 接口清单

### 2.1 系统与硬件探针接口

#### `GET /api/status`
查询服务端当前运行状态与缓存的硬件算力探针详情。

- **请求示例**：
  ```http
  GET /api/status HTTP/1.1
  Host: 127.0.0.1:7860
  ```
- **响应体示例**：
  ```json
  {
    "device": "mps",
    "device_name": "Apple M4 Max · Metal 加速",
    "short_name": "Apple M4 Max",
    "acceleration": "Apple Metal MPS 硬件加速",
    "precision": "fp16",
    "is_gpu": true,
    "engine": "F5-TTS (Flow Matching 连续流匹配扩散大模型)",
    "realtime_api": true,
    "models_ready": true,
    "model_details": { "all_ready": true },
    "network": {
      "bind_host": "0.0.0.0",
      "bind_port": 7860,
      "lan_accessible": true,
      "lan_urls": ["http://192.168.1.20:7860"],
      "auth_required": false
    },
    "status_msg": "全系统与声学底模已就绪"
  }
  ```

---

### 2.2 声学底模管理接口

#### `GET /api/models/status`
获取核心声学模型（F5-TTS、Vocos、FunASR）在本地磁盘的就绪状态。

- **响应体示例**：
  ```json
  {
    "all_ready": true,
    "f5_tts": { "name": "F5-TTS 连续流匹配扩散大模型 (F5TTS_v1_Base)", "ready": true, "approx_size": "1.2 GB", "path": "..." },
    "vocos": { "name": "Vocos 24kHz 声码器 (vocos-mel-24khz)", "ready": true, "approx_size": "50 MB", "path": "..." },
    "asr": { "name": "FunASR 中文语音识别模型 (paraformer-zh)", "ready": true, "approx_size": "800 MB", "path": "ModelScope Cache" }
  }
  ```

#### `POST /api/models/download`
在后台触发预训练大模型的下载与校验。

- **请求参数 (`multipart/form-data` / Form)**：
  - `mirror` (`string`, 可选): 镜像源地址，默认为 `"https://hf-mirror.com"`；传入空字符串 `""` 时使用 Hugging Face 官方源。
- **响应体示例**：
  ```json
  {
    "status": "started",
    "message": "模型下载任务已在后台启动"
  }
  ```

#### `GET /api/models/progress`
查询当前模型下载进度。

- **响应体示例**：
  ```json
  {
    "status": "downloading",
    "message": "正在准备获取 F5-TTS 连续流匹配扩散大模型 (约 1.2GB)...",
    "progress": 20
  }
  ```

---

### 2.3 音色库管理接口

#### `GET /api/voices`
获取本地已注册的所有音色列表。

- **响应体示例**：
  ```json
  [
    {
      "id": "preset_gentle_female",
      "name": "知性温婉·若澜 (示例)",
      "category": "female",
      "prompt_text": "这是一个测试音频，用于克隆出自然温和的中文声音。",
      "audio_filename": "sample_female.wav",
      "is_preset": true,
      "created_at": "2026-10-12"
    }
  ]
  ```

#### `POST /api/voices`
上传一段参考音频并注册为新音色。

- **Content-Type**: `multipart/form-data`
- **请求字段**：
  - `name` (`string`): 音色展示名称（如 `"北京地铁女声"`）；
  - `prompt_text` (`string`): 参考音频对应的台词文字；
  - `audio_file` (`binary`): 参考音频文件（支持 wav/mp3/m4a 等，后端将自动转码为标准 48kHz 单声道 PCM）。
- **响应体**：返回创建完成的新音色元数据对象。

#### `DELETE /api/voices/{voice_id}`
删除指定的自定义音色。

#### `POST /api/voices/clear`
清空所有自定义音色（保留官方示例预置音色），返回当前保留的音色列表。

#### `POST /api/voices/reset`
删除所有自定义音色文件并将 `voices.json` 重置为官方默认预置音色。

---

### 2.4 智能语音识别 (ASR) 接口

#### `POST /api/transcribe`
上传一段音频，由本地离线 FunASR 模型快速转录为台词文本。

- **Content-Type**: `multipart/form-data`
- **请求字段**：
  - `audio_file` (`binary`): 需转录的音频切片文件。
- **响应体示例**：
  ```json
  {
    "status": "success",
    "text": "各位旅客请注意列车即将进站"
  }
  ```

---

### 2.5 单句快速试听与合成

#### `POST /api/phrase/realtime`
低延迟实时语音合成接口（零落盘内存 WAV 直出，支持前端工具跨域及 Private Network Access 直连）。

- **请求体 (JSON)**：
  ```json
  {
    "text": "下一站，草桥。",
    "voice_id": "preset_gentle_female",
    "speed": 1.0,
    "quality": "fast",
    "pronunciation_overrides": [
      { "phrase": "朝阳", "pinyins": ["chao2", "yang2"] }
    ]
  }
  ```
  其中 `pronunciation_overrides` 为可选字段（上限 32 条），用于在 F5-TTS 请求级强制覆写多音字读音，避免 `rjieba` 分词或 `pypinyin` 默认读音偏差，退出请求即自动还原。
- **响应**：`200 OK`，`Content-Type: audio/wav` 二进制音频流，响应头包含 `X-Infer-Ms` 与 `X-Voice-Quality`。

#### `POST /api/phrase/preview`
单句短语快速试听，生成临时预览音频；支持单站 1v1 实录重配、按格位样板学习及多音字覆写。

- **请求体 (JSON)**：
  ```json
  {
    "text": "列车运行前方是王府井站。",
    "voice_id": "preset_gentle_female",
    "speed": 1.0,
    "calibration_audio_id": null,
    "prosody_guide_id": null,
    "prosody_guide_text": null,
    "vc_engine": "chatterbox",
    "use_calibration": null,
    "pronunciation_overrides": []
  }
  ```
  - 传入 `calibration_audio_id` 时走 `node_cal`（跳过 F5-TTS 直接 VC 换声）；
  - 传入 `prosody_guide_id` + `prosody_guide_text` 时走 `slot_guide_cal`（Stage 1 按样板生成韵律 -> Stage 2 VC 换目标音色）；
  - 若指定 `calibration_audio_id` 或 `prosody_guide_id` 在服务端已不存在，返回 `404` 且 `detail` 以 `GUIDE_NOT_FOUND:` 开头，供前端用原声母带自动补传重试；
  - `vc_engine` 仅允许 `chatterbox` 或 `seed_vc`（非法返回 `400`）。
- **响应体示例**：
  ```json
  {
    "status": "success",
    "audio_url": "/outputs/prev_a1b2c3d4.wav",
    "mode": "slot_guide_cal"
  }
  ```

#### `POST /api/phrase/bilingual-vc`
双语同声线 VC 融合接口：英文片段使用 `voice_id_en` 合成，中文片段先由 `voice_id_zh`（携带 `pronunciation_overrides`）生成标准普通话发音，再经 VC 转换为 `voice_id_en` 声线并执行 ±8dB 响度对齐与 45ms 微气口交叉淡化拼接。若不含中文片段则走纯英文快路径（0 次 VC）。

- **请求体 (JSON)**：
  ```json
  {
    "segments": [
      { "lang": "en", "text": "The next station is" },
      { "lang": "zh", "text": "上地" },
      { "lang": "en", "text": "Software Park." }
    ],
    "voice_id_en": "preset_gentle_female",
    "voice_id_zh": "preset_steady_male",
    "speed": 1.0,
    "vc_engine": "chatterbox",
    "pronunciation_overrides": [
      { "phrase": "上地", "pinyins": ["shang4", "di4"] }
    ]
  }
  ```
- **响应体示例**：
  ```json
  {
    "status": "success",
    "audio_url": "/outputs/bivc_1234abcd.wav",
    "mode": "bilingual_vc",
    "vc_segments": 1
  }
  ```

#### `POST /api/synthesize`
提交长文本分句异步合成任务。

- **请求体 (JSON)**：
  ```json
  {
    "text": "第一句。第二句。",
    "voice_id": "preset_gentle_female",
    "speed": 1.0
  }
  ```
- **响应体**：返回 `task_id` 与分段列表 `segments`，通过 `GET /api/tasks/{task_id}` 轮询状态。

---

### 2.6 拓扑连线图批量合成接口

#### `POST /api/graph/synthesize`
提交无边界搭线画布的有向无环图 (DAG)，自动推导所有支路路径并批量合成。

- **请求体 (JSON)**：
  ```json
  {
    "global_voice_id": "preset_gentle_female",
    "global_speed": 1.0,
    "pass_through_mode": true,
    "nodes": [
      { "id": "n1", "text": "列车运行前方是", "label": "前导语" },
      { "id": "n2", "text": "天安门东", "label": "车站1" },
      { "id": "n3", "text": "王府井", "label": "车站2" },
      { "id": "n4", "text": "，请乘客从左侧车门下车。", "label": "尾缀" }
    ],
    "edges": [
      { "from": "n1", "to": "n2" },
      { "from": "n1", "to": "n3" },
      { "from": "n2", "to": "n4" },
      { "from": "n3", "to": "n4" }
    ]
  }
  ```
- **响应体**：
  ```json
  {
    "task_id": "graph_e5f6g7h8",
    "branch_count": 2,
    "branches": [ ... ]
  }
  ```

#### `GET /api/tasks/{task_id}`
轮询任务执行进度。

- **响应体示例**：
  ```json
  {
    "task_id": "graph_e5f6g7h8",
    "type": "graph",
    "status": "completed",
    "progress": 1.0,
    "step_desc": "全部 2 条支路音频合成完成！",
    "branches": [
      {
        "id": 1,
        "title": "音频 1 (前导语 ➔ 车站1 ➔ 尾缀)",
        "path_labels": ["前导语", "车站1", "尾缀"],
        "path_node_ids": ["n1", "n2", "n4"],
        "full_text": "列车运行前方是天安门东，请乘客从左侧车门下车。",
        "audio_url": "/outputs/graph_e5f6g7h8_branch_1.wav",
        "status": "done"
      }
    ],
    "elapsed": "2.41"
  }
  ```

#### `GET /api/graph/export-zip/{task_id}`
将合成完成的所有支路音频以及母带清单一键打包下载为 `.zip` 压缩包。

---

### 2.7 移动端伴侣协同草稿接口

#### `GET /api/mobile/drafts`
获取移动端推送至桌面收件箱的路径草稿与补录干声列表（最多保留最近 30 条）。

#### `POST /api/mobile/drafts/path`
保存移动端拖拽拼装的简易路径草稿。

- **请求体 (JSON)**：`title`、`nodes`（非空数组）、`edges`、`summary`。

#### `POST /api/mobile/drafts/take`
上传移动端补录干声并自动转码为 48kHz 单声道 WAV（单文件最大 25 MB）。

- **请求参数 (`multipart/form-data`)**：`title`、`transcript`、`phrase_label`、`audio_file`。

#### `DELETE /api/mobile/drafts/{draft_id}`
删除指定草稿并清理关联的干声 `.wav` 文件。

---

### 2.8 双引擎声线重配 (Zero-Shot VC) 接口

#### `GET /api/vc/status`
查询内置 `Chatterbox-VC (S3Gen)` 与外挂 `Seed-VC` 的就绪状态及当前配置。

#### `POST /api/vc/config`
保存默认 VC 引擎与参数配置（`vc_engine`、`chatterbox_steps`、`chatterbox_chunk_sec`、`seed_vc_mode`、`seed_vc_steps` 等）。

#### `POST /api/vc/chatterbox/setup` / `GET /api/vc/chatterbox/setup-progress`
后台按需安装内置 `chatterbox-tts` 轻量运行时（`--no-deps`）并拉取 `s3gen.safetensors`。

#### `POST /api/vc/plugins/seed-vc/install` / `GET /api/vc/plugins/seed-vc/install-progress`
后台将 GPL-3.0 的 Seed-VC 克隆到 `plugins/seed-vc/` 并创建独立 `.venv` 隔离环境（仅允许官方及受信任镜像仓库地址）。

#### `POST /api/vc/plugins/seed-vc/configure`
校验并绑定用户已有本地 Seed-VC 目录与 Python 解释器路径。

#### `POST /api/vc/convert`
提交任意长度音频的声线重配异步任务（`multipart/form-data`，流式写盘上限 **500 MB**）。

- **源音频来源（二选一）**：`source_audio`（上传文件）或 `mobile_draft_id`（移动端补录干声 ID）；
- **目标音色来源（二选一）**：`target_voice_id`（音色库 ID）或 `target_audio`（临时参考音频，可选 `save_target_as_voice` + `target_voice_name` 入库）；
- **引擎参数**：`engine` (`chatterbox` | `seed-vc`) 及对应步数/分块/CFG/F0 参数；
- **返回**：`task_id`，复用 `GET /api/tasks/{task_id}` 轮询进度，完成后返回 `audio_url`、`source_audio_url`、`duration`、`chunks`。

---

### 2.9 全站 TTS 语气与停顿矫正接口

#### `GET /api/calibration/config`
查询全局语气停顿矫正配置与示范音频地址。

#### `POST /api/calibration/global`
上传/录制全局语气示范音频（自动转码并可选 FunASR 识词），开启后所有 TTS 均走「F5-TTS 生成示范韵律 → VC 换声为目标音色」两阶段管线。

#### `POST /api/calibration/global/toggle` / `DELETE /api/calibration/global`
启停全局矫正开关，或清除示范音频。

#### `POST /api/calibration/compare`
输入测试句，一键生成未矫正（纯 F5-TTS）与矫正后两段音频供 A/B 试听。

#### `POST /api/calibration/node` / `DELETE /api/calibration/node/{cal_id}`
为单个短语节点或站点格位样板绑定或移除 1 对 1 实录精确矫正音频；上传表单支持可选 `prompt_text`（精准台词）与 `auto_transcribe`（空台词时自动 FunASR 识词），返回 `{ calibration_audio_id, audio_filename, duration, prompt_text }`。在 `/api/phrase/preview` 或 `/api/graph/synthesize` 中传入 `calibration_audio_id` 时将跳过 F5-TTS，直接换声并保留用户精确停顿。

---

## 3. 安全与口令鉴权约定（`--token` / `CGOVOICE_TOKEN`）

- 服务端启动时传入 `--token <口令>` 或设置环境变量 `CGOVOICE_TOKEN` 后，除静态资源与 `GET /api/status` 外，所有 `/api/*`、`/voices/*`、`/outputs/*` 与 `/calibrations/*` 请求均需携带：
  - 请求头 `X-CGo-Token: <口令>` 或 `Authorization: Bearer <口令>`；
  - 或用于媒体播放/下载的查询参数 `?token=<口令>`。
- 常规音频上传接口（`/api/transcribe`、`/api/voices`、`/api/mobile/drafts/take`）限制单次上传体积不超过 **25 MB**；声线重配长音频接口（`/api/vc/convert`）流式写盘上限为 **500 MB**（超限返回 `413`）。
