# 工具契约（12 个）

所有工具由 `src/miniworkbuddy/tools/registry.py` 注册，执行签名为 `execute(args: dict, ctx: ToolContext) -> dict`。返回 `{"ok": bool, "summary": str, "data": Any(可选), "artifacts": [artifact](可选), "warnings": [str](可选)}`；失败抛 `ToolError(message)`（可重试）或 `ToolDenied`（用户拒绝危险操作，步骤记 skipped）。`ToolContext` 提供：会话目录、`inputs/`/`outputs/` 路径、当前风格 skill、可变 `state`（`deck` / `outline` / `analysis` / `review` / `validation` / `pptx_path` 等）、`version`、`emit(type, data)`、`confirm(title, message, detail) -> bool`。

约定：
- 文件类工具路径相对会话目录；不得逃出会话目录（拒绝绝对路径、`..`、盘符）。
- 用户可见 `summary` 为中文短句；`data` 给 JSON 可序列化的精简结果（进事件流/过程记录）。
- 产物由 `ctx` 统一登记：`{id: "art_" + 12hex, kind, label, filename, path, size, version, task_id, created_at}`。

| # | 工具 | 分类 | 参数（JSON） | 行为与返回 |
|---|---|---|---|---|
| 1 | `list_files` | read | `{}` | 列出 `inputs/` 与 `outputs/` 文件（名称、相对路径、大小、kind）。`data: {inputs: [...], outputs: [...]}`；`summary`: "发现 N 个输入文件、M 个输出文件" |
| 2 | `read_file` | read | `{"path": "inputs/x.md", "max_chars": 12000}`（`path` 可省 `inputs/` 前缀；`max_chars` 可选，默认 12000，上限 30000） | 读文本（`.md .txt .json .csv`；`.csv` 以文本读入并提示行数，不解析）。写入 `state["files"][path] = {"name","size","kind","preview","content"}`；`data: {path, size, preview, truncated}` |
| 3 | `analyze_data` | compute | `{"path": "inputs/x.csv", "sheet": "可选，xlsx 工作表名"}` | 用 pandas 读取 `.csv/.xlsx`，产出 `state["analysis"]`：`{file, rows, columns, numeric_columns, highlights: [str ≤6 条中文洞察], tables: {name: {headers, rows}}, charts: [{type, title, categories, series: [{name, values}], unit}]}`（最多 2 个 charts、3 个 tables）。`highlights` 含总数/均值/极值/同比/占比等确定性统计；若为多表 xlsx 自动选第一个工作表并在 `data.sheets` 列出全部工作表。`data: {file, rows, sheets, charts: 2, tables: 3, highlights}` |
| 4 | `generate_outline` | llm | `{"slide_count": 10}`（可省；缺省用 skill.default_slide_count 或计划里的 slide_count） | 调 LLM `[MiniWorkBuddy][outline]`，结合指令、风格、分析结果、会话历史生成 `state["outline"]`: `{title, subtitle, slides: [{title, purpose, layout}]}`；长度=slide_count；`data: {title, slide_count}` |
| 5 | `draft_slides` | llm | `{}` | 调 LLM `[MiniWorkBuddy][draft]`（必要时先补大纲）生成完整 deck（符合 `docs/contracts/deck.schema.json`），写入 `state["deck"]`；`data: {slide_count, layouts}` |
| 6 | `revise_deck` | llm | `{"instruction": "可选；缺省用当前任务指令", "mode": "revise"\|"repair"（默认 revise）}` | 基于 `state["deck"]`（缺省加载 `outputs/deck.json`）+ 指令/校验问题清单，调 `[MiniWorkBuddy][revise]` 生成新 deck 写回 `state["deck"]`；`mode=repair` 时指令为校验/审校问题摘要。`data: {slide_count, mode}` |
| 7 | `review_deck` | llm | `{}` | 可选审校：调 `[MiniWorkBuddy][review]` 评审 `state["deck"]`；`state["review"] = {verdict: "pass"\|"revise", score: 0-100, strengths: [], issues: [{slide_id, severity, problem, suggestion}], summary}`；`data` 即 review；step 永不因此失败（模型失败时返回 `verdict:"pass"` + warning） |
| 8 | `write_file` | produce | `{"path": "outputs/notes.md", "content": "...", "overwrite": false}` | 写文本产物（缺省 `outputs/` 前缀；仅允许 `.md .txt .json .csv .html`）。目标已存在且 `overwrite=false` → 自动改名 `name_v2.ext`；`overwrite=true` 且存在 → 必须 `ctx.confirm`（拒绝 → `ToolDenied`）。返回 artifact(kind="file")；`summary`: "已写入 outputs/notes.md（1.2 KB）" |
| 9 | `delete_file` | danger | `{"path": "outputs/old.md"}` | **必须** `ctx.confirm`（拒绝 → `ToolDenied`）。只允许删 `outputs/` 或 `inputs/` 内文件；`data: {path}`；`summary`: "已删除 …" |
| 10 | `render_pptx` | produce | `{"filename": "可选，默认 deck_v{n}.pptx"}` | 渲染 `state["deck"]` 为主题化 16:9 PPTX 到 `outputs/deck_v{n}.pptx`，并同时写 `outputs/deck_v{n}.json`、`outputs/outline_v{n}.md`、`outputs/notes_v{n}.md` 及镜像 `outputs/deck.json`。登记 4 个 artifact（pptx/preview 之外：deck/outline/notes）；`state["pptx_path"]`、`state["version"]=n`；`data: {slides, bytes, warnings, version}` |
| 11 | `render_preview` | produce | `{}` | 渲染自包含 `outputs/preview_v{n}.html`（内联 CSS/JS、SVG 图表、16:9 卡片、可键盘翻页、`prefers-reduced-motion`），登记 preview artifact；`data: {slides, bytes}` |
| 12 | `validate_deck` | validate | `{}` | 结构与溢出校验 `state["deck"]`（错误/警告清单），并回读已渲染 pptx 检查可打开、页数一致；`state["validation"] = {ok, issues: [{slide_id, code, severity, message}], checked_pptx}`；`data` 同 validation；`summary`: "校验通过（0 错误 0 警告）" 或 "校验发现 2 个问题（1 错误 1 警告）" |

## 规划约束
- 计划步骤数 ≤ 12；`tool` 必须属于上表；`args` 必须为对象。
- 创建类任务必须包含 `draft_slides`、`render_pptx`、`render_preview`、`validate_deck`（规划器自动补齐缺失项）；修订类任务必须包含 `revise_deck`、`render_pptx`、`render_preview`、`validate_deck`。
- 有数据文件时优先安排 `analyze_data`（csv/xlsx）或 `read_file`（md/txt）——通常放在 `generate_outline` 之前；可只分析其中 1–2 个最关键文件。
- `write_file` 可用于额外交付物（如 `outputs/演讲提纲.md`），非必需；`delete_file` 仅在用户明确要求清理时使用。
- 迭代/修复步由执行器内部生成，不来自用户计划。
