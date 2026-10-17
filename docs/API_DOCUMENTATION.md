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
    "status": "online",
    "version": "1.0.0",
    "hardware": {
      "device": "mps",
      "device_name": "Apple M4 Max (Metal MPS 硬件加速)",
      "short_name": "Apple M4 Max",
      "acceleration": "Metal MPS · 36GB 统一内存",
      "precision": "fp32",
      "is_gpu": true,
      "engine": "F5-TTS (Flow Matching 连续流匹配扩散大模型)"
    }
  }
  ```

---

### 2.2 声学底模管理接口

#### `GET /api/models/status`
获取核心声学模型（F5-TTS、Vocos、FunASR）在本地磁盘的就绪状态。

- **响应体示例**：
  ```json
  {
    "models": {
      "f5_tts": true,
      "vocos": true,
      "funasr": true
    },
    "all_ready": true,
    "cache_dir": "/Users/username/.cache"
  }
  ```

#### `POST /api/models/download`
在后台触发预训练大模型的下载与校验。

- **请求参数 (JSON)**：
  - `source` (`string`): 镜像源选择，可选 `"modelscope"` (国内极速) 或 `"huggingface"` (官方源)。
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
    "is_downloading": true,
    "progress": 0.65,
    "step_name": "正在下载 F5-TTS 连续流匹配主权重 (65%)...",
    "error": null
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
      "id": "standard_female",
      "name": "标准广播女声",
      "audio_filename": "standard_female.wav",
      "prompt_text": "欢迎乘坐北京轨道交通列车，本次列车终点站是天安门东。",
      "audio_url": "/voices/standard_female.wav",
      "is_default": true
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

#### `POST /api/phrase/preview`
单句短语快速试听，生成临时预览音频。

- **请求体 (JSON)**：
  ```json
  {
    "text": "列车运行前方是王府井站。",
    "voice_id": "standard_female",
    "speed": 1.0
  }
  ```
- **响应体示例**：
  ```json
  {
    "status": "success",
    "audio_url": "/outputs/prev_a1b2c3d4.wav"
  }
  ```

---

### 2.6 拓扑连线图批量合成接口

#### `POST /api/graph/synthesize`
提交无边界搭线画布的有向无环图 (DAG)，自动推导所有支路路径并批量合成。

- **请求体 (JSON)**：
  ```json
  {
    "global_voice_id": "standard_female",
    "global_speed": 1.0,
    "nodes": [
      { "id": "n1", "text": "列车运行前方是", "label": "前导语" },
      { "id": "n2", "text": "天安门东", "label": "车站1" },
      { "id": "n3", "text": "王府井", "label": "车站2" },
      { "id": "n4", "text": "，请乘客从左侧车门下车。", "label": "尾缀" }
    ],
    "wires": [
      { "source_id": "n1", "target_id": "n2" },
      { "source_id": "n1", "target_id": "n3" },
      { "source_id": "n2", "target_id": "n4" },
      { "source_id": "n3", "target_id": "n4" }
    ]
  }
  ```
- **响应体**：
  ```json
  {
    "task_id": "graph_e5f6g7h8",
    "status": "processing",
    "total_branches": 2
  }
  ```

#### `GET /api/tasks/{task_id}`
轮询任务执行进度。

- **响应体示例**：
  ```json
  {
    "task_id": "graph_e5f6g7h8",
    "status": "completed",
    "progress": 1.0,
    "step_desc": "全部 2 条支路音频合成完成！",
    "branches": [
      {
        "branch_index": 1,
        "path_texts": ["列车运行前方是", "天安门东", "，请乘客从左侧车门下车。"],
        "full_text": "列车运行前方是天安门东，请乘客从左侧车门下车。",
        "audio_url": "/outputs/graph_e5f6g7h8_branch_1.wav",
        "status": "done"
      },
      {
        "branch_index": 2,
        "path_texts": ["列车运行前方是", "王府井", "，请乘客从左侧车门下车。"],
        "full_text": "列车运行前方是王府井，请乘客从左侧车门下车。",
        "audio_url": "/outputs/graph_e5f6g7h8_branch_2.wav",
        "status": "done"
      }
    ],
    "elapsed": "2.41"
  }
  ```

#### `GET /api/graph/export-zip/{task_id}`
将合成完成的所有支路音频以及母带清单一键打包下载为 `.zip` 压缩包。
