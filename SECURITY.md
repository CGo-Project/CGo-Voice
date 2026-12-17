# Security Policy / 安全与隐私响应策略

## 1. 安全模型与本地优先设计 (Local-First Security Model)

**CGo Voice (CGo 播音工厂)** 是一款完全在用户本地算力设备运行的开源声音克隆与播音工作台：

- **默认本地回环绑定**：服务端默认仅监听 `127.0.0.1:7860`。仅当显式传入 `--lan`（或设置 `CGOVOICE_LAN=1` / `--host 0.0.0.0`）时才向局域网暴露。
- **可选口令鉴权 (`--token` / `CGOVOICE_TOKEN`)**：在开启局域网或远程隧道访问时，强烈建议启用访问口令；启用后所有受保护的 `/api/*`（除 `/api/status` 外）、`/voices/*` 与 `/outputs/*` 请求均需通过 `X-CGo-Token`、`Authorization: Bearer` 或 `?token=` 完成恒定时间校验。
- **上传与路径安全**：
  - 所有音频上传接口（`/api/voices`、`/api/transcribe`、`/api/mobile/drafts/take`）均强制限制单文件大小不超过 **25 MB**；
  - `/voices/{filename}` 仅允许读取合法命名的 `.wav` 文件，屏蔽元数据文件（`voices.json`）及路径穿越请求；
  - 模型下载接口 `/api/models/download` 对 `mirror` 参数执行白名单校验。

---

## 2. 漏洞反馈方式 (Reporting a Vulnerability)

如果您发现任何潜在安全漏洞（如路径穿越、鉴权绕过、XSS、命令注入或依赖组件高危漏洞），**请勿直接发布包含完整利用细节的公开 Issue**。

请通过以下方式私密反馈：
1. 在 GitHub 仓库的 **Security -> Advisories -> Report a vulnerability** 提交私密安全报告：[https://github.com/CGo-Project/CGo-Voice/security/advisories](https://github.com/CGo-Project/CGo-Voice/security/advisories)；
2. 若需进一步沟通，可先提交一条不含敏感细节的占位 Issue 说明需要私密联系维护者。

我们会在确认问题后尽快修复、发布补丁并致谢报告者。

---

## 3. AI 声音克隆滥用与伦理违规举报

如发现他人利用本项目从事未经授权的声音克隆、电信网络诈骗或深度伪造侵权行为，请保留相关证据并通过 [GitHub Issues](https://github.com/CGo-Project/CGo-Voice/issues) 或参照 [AI 安全伦理守则](./docs/AI_SAFETY_AND_ETHICS.md) 联系社区维护团队协助溯源与合规处置。
