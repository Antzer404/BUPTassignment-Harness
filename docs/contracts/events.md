# 事件流契约（SSE）

`GET /api/tasks/{tid}/events?after=N` 以 `text/event-stream` 推送。每条事件一行 `data: {JSON}`，格式统一为信封：

```json
{"seq": 7, "type": "step.started", "task_id": "task_…", "session_id": "ses_…", "ts": "2026-12-15T22:30:05.123+08:00", "data": { ... }}
```

- `seq`：任务内单调递增，从 1 开始；`after=N` 只回放 `seq > N`。
- `ts`：ISO 8601（带时区）。
- 心跳：每 15 秒一行 `: ping`（注释行，不产生事件、不占 seq）。
- 终态事件：`task.completed` / `task.failed` / `task.cancelled`，每个任务恰好一条，之后流关闭。
- 断线重连：`EventSource` 自动重连后服务端从 `after` 继续；前端应在收到终态事件后主动 `close()`。若连接时任务已终态且 `after >= last_seq`，服务端返回 `204`。

## 事件一览

| type | 触发时机 | data 字段 |
|---|---|---|
| `task.created` | 任务创建、开始执行前 | `instruction`, `skill_id`, `session_id`, `revision` |
| `plan.created` | 规划完成（首个计划） | `intent`, `title`, `topic`, `summary`, `skill_id`, `slide_count`, `steps`: `[{id, title, tool, args, purpose}]` |
| `plan.replanned` | 失败重规划 / 修复/审校轮开始 | `reason`, `failed_step_id`(可为 null), `round`(修复轮次，普通重规划为 null), `steps`: `[{id, title, tool, args, purpose}]`（将要执行的新增步骤） |
| `step.started` | 某一步开始执行（含重试与修复步） | `step_id`, `title`, `tool`, `purpose`, `args`（可能为空对象）, `repair`: bool, `attempt`: int(从 1 起) |
| `step.retry` | 某步失败后计划重试 | `step_id`, `tool`, `attempt`, `error`, `delay_ms` |
| `step.finished` | 某步结束（成功/失败/跳过） | `step_id`, `title`, `tool`, `status`: `done`\|`failed`\|`skipped`, `summary`, `duration_ms`, `attempts`, `repair`, `error`(失败时), `result`(可选，精简结果), `artifacts`: `[{id, kind, label, filename, path, size, version}]` |
| `confirm.required` | 危险操作等待用户确认 | `confirm_id`, `tool`, `title`, `message`, `detail`, `default`: `"deny"`, `timeout_seconds`, `expires_at` |
| `confirm.resolved` | 确认被处理 | `confirm_id`, `tool`, `approved`: bool, `reason`: `"user"`\|`"timeout"`\|`"cancelled"` |
| `artifact.created` | 新产物落盘 | `artifact`: `{id, kind, label, filename, path, size, version, task_id, created_at}` |
| `session.updated` | 会话摘要变化（任务结束或产物更新后） | `session_id`, `title`, `deck_title`, `version`, `artifact_count`, `latest_task_id` |
| `task.completed` | 任务成功结束 | `status`: `"completed"`, `summary`, `artifacts`（最终产物数组）, `validation`, `review`, `repairs`, `replans`, `slide_count`, `duration_ms` |
| `task.failed` | 任务失败结束 | `status`: `"failed"`, `error`（中文可读信息）, `error_code`, `artifacts`, `replans`, `duration_ms` |
| `task.cancelled` | 用户取消 | `status`: `"cancelled"`, `artifacts`, `replans`, `duration_ms` |

## 典型时间线（新建 10 页 PPT，带 1 页 CSV 数据）

```
task.created → plan.created
→ step.started(analyze_data) → step.finished(done)
→ step.started(generate_outline) → step.finished(done)
→ step.started(draft_slides) → step.finished(done)
→ step.started(render_pptx) → artifact.created ×N → step.finished(done, artifacts=[...])
→ step.started(render_preview) → artifact.created → step.finished(done)
→ step.started(validate_deck) → step.finished(done)
→ [可选] plan.replanned(round=1, reason="校验发现问题") → 修复步骤 step.* (repair=true) …
→ session.updated → task.completed
```

## 确认交互

1. 服务端发出 `confirm.required` 后，对应步骤保持 `running`，并阻塞等待（默认 300s）。
2. 前端弹出确认框；用户点「允许」→ `POST /tasks/{tid}/confirm {confirm_id, approve:true}`，点「拒绝」→ `approve:false`。
3. 服务端发出 `confirm.resolved`，随后：
   - 允许：工具继续执行，`step.finished(done)`。
   - 拒绝/超时：工具抛 `ToolDenied`，`step.finished(status=skipped, summary="用户拒绝：…")`，计划继续执行后续步骤。
   - 用户取消任务：`confirm.resolved(reason=cancelled, approved=false)` → `task.cancelled`。
4. 同一任务同时最多 1 个待确认项。

## 重试与重规划

- 单步失败（工具抛错/LLM 返回非法）默认最多重试 2 次（共 3 次尝试），间隔 1s、2s（可配）；每次重试发 `step.retry`，随后 `step.started(attempt=2/3)`。
- 重试耗尽 → `step.finished(status=failed, error)` → 触发重规划：`plan.replanned`（`round=null`）后按新步骤继续；重规划最多 2 次。
- 修复/审校轮：`plan.replanned(round=1..2)` + `step.started(repair=true)` 的 `revise_deck → render_pptx → render_preview → validate_deck`；不占用普通重规划次数。
