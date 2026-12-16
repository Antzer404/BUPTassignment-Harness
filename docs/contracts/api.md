# HTTP API 契约

Base URL：`http://127.0.0.1:8000`（默认，可经 `HOST` / `PORT` 环境变量覆盖）。所有 JSON 响应为 `application/json; charset=utf-8`。错误统一格式：

```json
{"error": {"code": "not_found", "message": "任务不存在"}}
```

| HTTP | code | 场景 |
|---|---|---|
| 400 | `bad_request` | 参数缺失/非法（如空指令、未知技能、坏 JSON） |
| 404 | `not_found` | 任务/会话/产物/文件不存在 |
| 409 | `conflict` | 确认已过期、任务已结束等状态冲突 |
| 413 | `too_large` | 上传文件超过 20MB |
| 500 | `internal_error` | 未预期异常（同时写服务端日志） |
| 502 | `llm_error` | 大模型调用失败（任务内部也会转成 `task.failed`） |

## 1. 健康检查与元信息

### `GET /api/health`
```json
{
  "status": "ok",
  "version": "0.3.0",
  "model": "deepseek-flash",
  "llm_configured": true,
  "api_key_configured": true,
  "base_url": "https://api.deepseek.com",
  "skills_count": 5,
  "runs_dir": "runs",
  "preview_default": true,
  "uptime_seconds": 12.3,
  "time": "2026-12-15T22:30:00+08:00"
}
```
`llm_configured` / `api_key_configured` 为布尔，用于前端提示"未配置 API Key"。

### `GET /api/skills`
```json
{
  "default_skill_id": "business-blue",
  "skills": [
    {
      "id": "business-blue",
      "name": "商务蓝",
      "description": "……",
      "tags": ["商务", "汇报"],
      "example_prompt": "……",
      "default_slide_count": 10,
      "default_structure": ["cover", "agenda", "..."],
      "theme": {"colors": {"bg": "#FFFFFF", "...": "..."}, "fonts": {"title": "Microsoft YaHei", "body": "Microsoft YaHei"}, "motif": "corner_bars", "radius": "md"}
    }
  ]
}
```

### `GET /api/samples`
```json
{
  "samples": [
    {"id": "ev_sales_q3", "name": "2026Q3 新能源汽车销量明细", "kind": "csv", "file": "新能源汽车销量_2026Q3.csv", "description": "……", "suggested_skill": "business-blue", "suggested_prompt": "……"}
  ]
}
```

## 2. 会话

### `GET /api/sessions`
```json
{"sessions": [
  {"id": "ses_ab12cd34ef56", "title": "帮我做一份 2026Q3 新能源……", "created_at": "…", "updated_at": "…", "version": 1,
   "deck_title": "2026 年第三季度新能源汽车市场分析", "message_count": 2, "artifact_count": 4, "latest_task_id": "task_…"}
]}
```
按 `updated_at` 降序；无会话返回 `{"sessions": []}`。

### `POST /api/sessions`
请求 `{"title": "可选"}`（可空 body）→ 201
```json
{"session": {"id": "ses_…", "title": "新会话", "created_at": "…", "updated_at": "…", "version": 0,
  "deck_title": null, "messages": [], "files": [], "artifacts": [], "latest_task_id": null}}
```

### `GET /api/sessions/{sid}`
```json
{"session": {
  "id": "ses_…", "title": "…", "created_at": "…", "updated_at": "…", "version": 1,
  "deck_title": "…", "messages": [{"role": "user", "content": "…", "at": "…", "task_id": "task_…"}],
  "files": [{"name": "新能源汽车销量_2026Q3.csv", "path": "inputs/新能源汽车销量_2026Q3.csv", "size": 2950, "kind": "csv", "uploaded_at": "…"}],
  "artifacts": [artifacts 数组，见下],
  "latest_task_id": "task_…",
  "tasks": [{"id": "task_…", "instruction": "…", "status": "completed", "created_at": "…", "finished_at": "…"}]
}}
```
`artifacts` 元素：
```json
{"id": "art_9f3a1b2c3d4e", "kind": "pptx", "label": "PPT 成品", "filename": "deck_v1.pptx",
 "path": "outputs/deck_v1.pptx", "size": 48213, "version": 1, "task_id": "task_…", "created_at": "…"}
```
`kind` ∈ `pptx | preview | outline | notes | deck | file`。

### `POST /api/sessions/{sid}/files`
`multipart/form-data`，字段名 `file`（可重复，最多 8 个文件，每个 ≤ 20MB；仅允许 `.csv .xlsx .xls .json .md .txt`）。
→ 201 `{"files": [{"name": "…", "path": "inputs/…", "size": 1234, "kind": "csv", "uploaded_at": "…"}]}`

## 3. 任务

### `POST /api/tasks`
请求：
```json
{"instruction": "帮我做一份 2026Q3 新能源汽车市场分析汇报，10 页，商务风", "session_id": null, "skill_id": "business-blue", "sample_ids": ["ev_sales_q3"]}
```
- `instruction`：必填，1–2000 字。
- `session_id`：可选；不存在 → 404；缺省 → 新建会话。
- `skill_id`：可选；非法值 → 400。
- `sample_ids`：可选；把内置示例素材复制进会话 `inputs/`。
- 同一会话同时只允许 1 个运行中的任务 → 409 `{"error": {"code": "conflict", "message": "该会话已有任务在执行"}}`。
→ 202
```json
{"task": {"id": "task_…", "session_id": "ses_…", "instruction": "…", "status": "queued",
  "skill_id": "business-blue", "created_at": "…", "revision": 0}}
```

### `GET /api/tasks/{tid}`
```json
{"task": {
  "id": "task_…", "session_id": "ses_…", "instruction": "…", "status": "completed",
  "skill_id": "business-blue", "created_at": "…", "started_at": "…", "finished_at": "…",
  "plan": {"intent": "create", "title": "…", "topic": "…", "slide_count": 10, "skill_id": "business-blue",
           "summary": "…", "steps": [{"id": "st1", "title": "…", "tool": "analyze_data", "args": {"path": "inputs/x.csv"}, "purpose": "…"}]},
  "steps": [{"id": "st1", "title": "…", "tool": "analyze_data", "status": "done", "summary": "…", "duration_ms": 412, "attempts": 1, "repair": false, "error": null, "artifacts": []}],
  "artifacts": [artifacts 数组],
  "summary": "中文总结（已完成时）",
  "error": null,
  "validation": {"ok": true, "issues": [], "repairs": [{"round": 1, "issues_before": 2, "issues_after": 0}]},
  "review": {"verdict": "pass", "score": 88, "issues": []},
  "revision": 0, "replans": 0, "repair_rounds": 0,
  "confirm": null,
  "last_seq": 42
}}
```
`status` ∈ `queued | running | completed | failed | cancelled`。
运行中若等待确认，`confirm` 为：
```json
{"confirm_id": "cfm_…", "tool": "write_file", "title": "确认覆盖文件", "message": "目标文件已存在，是否覆盖？", "detail": "outputs/notes.md", "expires_at": "…"}
```

### `GET /api/tasks/{tid}/events?after=0`
Server-Sent Events（`text/event-stream`）。`after` 为已收到的最大 `seq`（默认 0，回放全部）。
- 每条事件：`data: <一行的 JSON>\n\n`（见 `events.md`）。
- 连接建立后先回放 `seq > after` 的 backlog，再推送实时事件；之后每 15 秒发 `: ping\n\n` 心跳。
- 任务终态且 `seq <= last_seq` 时服务端关闭流；若连接时任务已终态且 `after >= last_seq` → 返回 `204 No Content`（前端据此停止重连）。
- 未知任务 → 404 JSON。
- 断线重连：前端用 `EventSource` 自动重连时带上最近 `seq`（或在 `onerror` 后手动 `fetch` 轮询兜底）。

### `POST /api/tasks/{tid}/confirm`
请求 `{"confirm_id": "cfm_…", "approve": true}` → 200 `{"ok": true, "confirm_id": "cfm_…", "approved": true}`。
未知任务 → 404；`confirm_id` 不匹配/已过期/任务已结束 → 409；字段缺失 → 400。

### `POST /api/tasks/{tid}/cancel`
→ 202 `{"ok": true, "task_id": "task_…", "status": "cancelling"}`；任务已终态 → 409。

## 4. 产物

### `GET /api/artifacts/{aid}/raw`
内联返回文件内容：`pptx` → `application/vnd.openxmlformats-officedocument.presentationml.presentation`；`preview` → `text/html; charset=utf-8`；`outline`/`notes` → `text/markdown; charset=utf-8`；`deck` → `application/json`；`file` → 按扩展名（`.md/.txt` → `text/plain; charset=utf-8`，`.html` → `text/html`，`.json` → `application/json`，`.csv` → `text/csv; charset=utf-8`，其余 `application/octet-stream`）。
响应头附 `Content-Disposition: inline`。未知产物 → 404。防止路径穿越（产物路径必须位于对应会话目录内）。

### `GET /api/artifacts/{aid}/download`
同上内容，但 `Content-Disposition: attachment; filename*=UTF-8''<urlencoded>`。

## 5. 静态资源与错误语义
- `GET /` → `web/index.html`；`GET /static/*` → `web/` 下文件；`GET /favicon.ico` → 204。
- 请求体非法 JSON → 400 `bad_request`；`Content-Type` 非 JSON 的 POST /api/tasks → 400。
- 所有写操作串行化在会话锁内；并发提交同一会话任务返回 409。
- CORS 不启用（前后端同源）。

## v0.5.0 编辑

- POST /api/editor/rewrite 接收 instruction（1–500 字）与 slide（layout、title、notes、可选 bullets 或 items），返回 proposal 和 offline。候选不会修改会话。
- POST /api/tasks 可附加 edit 对象，base 为当前 deck 产物 ID，slides 为按目标顺序排列的页面数组。每项 source 为从 0 开始的原始页码，新增页为 null。提交 title、notes、要点页 bullets 或目录页 items。结构化内容取自服务器保存的原稿。重复来源、非法页数返回 400，过期基线或并发写入返回 409。202 后沿用 SSE 任务事件。

## v1.1.0 会话与技能

会话摘要增加 folder 和 last_mode。PATCH /api/sessions/{sid} 接收 folder，取值为 active、archived、trash。DELETE /api/sessions/{sid} 仅允许回收站项目，必须携带值为 sid 的 X-Confirm-Delete 头。进行中的任务拒绝会话变更和素材写入。

POST /api/skills 接收单个技能 JSON，分配本机标识。GET /api/skills/{id} 导出含内容指南的技能，DELETE 仅移除个人技能。GET /api/tasks/{tid}/record 提供筛选字段后的执行记录下载。离线 health 接口以 mode=fake 和两个 false 标志表示未使用真实凭据。
