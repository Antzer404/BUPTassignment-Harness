<img src="web/yeming.svg" width="72" alt="页鸣折页鸟">

# 页鸣 YEMING · 一句话成稿，开口就能讲

课程项目 MiniWorkBuddy 的本地演示文稿助手。页鸣取「页」与「鸣」，折页鸟将幻灯片和演讲联系起来。[矢量标志](web/yeming.svg) · [透明 PNG](web/yeming.png)

> 北京邮电大学课程大作业 —— 自研 Plan-Execute-Replan Agent 主循环（**不使用任何 Agent 编排框架**），输入一句自然语言需求或附带 CSV/Excel/Markdown 数据，产出结构完整、带原生图表与演讲备注的 `.pptx` 成稿，并提供可实时查看的网页预览与过程轨迹。

| 项目 | 内容 |
| --- | --- |
| 课程 | 北京邮电大学 · 大作业（题目：MiniWorkBuddy） |
| 仓库 | <https://github.com/Antzer404/BUPTassignment-Harness> |
| 当前版本 | `v1.1.0`（见 [Releases](https://github.com/Antzer404/BUPTassignment-Harness/releases)） |
| 技术栈 | Electron · Python 3.11+ · FastAPI · 原生 HTML/CSS/JS（无构建步骤）· python-pptx · pandas/openpyxl · SSE |
| 大模型 | DeepSeek（`deepseek-flash`），任何 OpenAI 兼容 Chat Completions 接口均可 |
| 成员 | 成员 A：`xz200802`（实现与文档）· 成员 B：`Antzer404`（仓库初始化、演讲排练、计时讲稿与回归验收） |

---

## 桌面版安装

前往 [GitHub Releases](https://github.com/Antzer404/BUPTassignment-Harness/releases) 下载平台安装包。源码压缩包只供开发使用。

| 设备 | 安装方式 |
| --- | --- |
| Mac（M 系列） | 打开 arm64.dmg，将 Yeming 拖入应用程序 |
| Mac（Intel） | 打开 x64.dmg，将 Yeming 拖入应用程序 |
| Windows 64 位（x64） | 双击 x64.exe，安装到当前用户后启动 |

桌面版内置 Electron、Python 和渲染依赖。课程版本未使用开发者证书签名或 Apple 公证，系统可能提示未知开发者或阻止启动。发布页提供 SHA256SUMS.txt。

首次启动为离线演示。点击顶部设置图标，选择「模型与高级设置」。也可用 macOS 的 **⌘ + 逗号** 或 Windows 的 **Ctrl + 逗号** 打开模型设置，填写模型提供商的 HTTPS 接口地址、模型名称和 API Key，保存后自动重启。切换前先保存草稿并等待任务完成。密钥由 Electron safeStorage 加密后写入用户配置目录，不随安装包分发。桌面版不读取项目 .env 文件。「打开作品目录」可查看各会话文件。

开发者可使用 Node 24、Python 3.12 在目标系统执行 `npm ci`、`python -m pip install -r requirements.txt pyinstaller`、`python desktop/build.py`、`python desktop/check.py`。安装包在 release/。下文 Python 命令用于源码模式。

## 工作台使用

- 点离线横幅查看四步教程。示例在教程中按需选用。试做记录留在侧栏，启动时不自动加载。
- 点会话旁的「•••」归档或移入回收站。回收站可恢复，永久删除会同时删除该会话的上传副本、任务记录和各版成品。
- 点「素材」导入 CSV、XLSX、Markdown、TXT 或 JSON，最多 8 个文件，每个不超过 20 MB。在线生成时部分内容会提交给模型，请先确认资料适合发送。
- 点「风格」自动匹配或指定技能。展开「创建我的技能」可修改名称、写作要求、配色、装饰及建议页数。选择后可导出 JSON 给同伴，导入时请先核对来源。技能文件只定义提示和样式，不能执行代码。
- 设置中可修改 Enter 发送、启动时恢复会话。桌面版连接模型时还可调整请求超时、重试、修复、重新规划和内容审校。改接口地址需重填密钥。
- 在结果卡下载「执行记录」，查看步骤、工具、耗时和校验结果。分享前请检查其中的任务与文件信息。

[工作台首页](docs/screenshots/v110-home.png) · [个人技能库](docs/screenshots/v110-skills.png)

## 编辑文稿

在最新成品卡中打开「编辑文稿」。左侧选择页面，右侧编辑标题、备注、目录或要点。新增页采用要点版式。拖拽中间页排序，手机或键盘可用上移、下移。固定首尾页，整份保留 3–14 页。目录文字可手动调整，页面增删后请同步检查。

「单页重新生成」仅改写本页标题、讲稿及可编辑列表。原有图表、表格、双栏等结构化正文保持不变。对照候选后点击「应用到本页」，需要时可撤销。离线模式使用模拟改写。

「保存并生成」提交新版本，保留之前的成品。未提交的编辑只在当前窗口内，刷新会丢失。多人打开同一文稿时，过期版本不能覆盖新稿。

[桌面工作台](docs/screenshots/editor.png) · [手机工作台](docs/screenshots/editor-mobile.png)

## 演讲排练

生成完成后，在对应任务结果卡点击「演讲排练」。选择 3、5、8、10、15 或 20 分钟，按左右方向键或点击按钮翻页。计时可暂停，切换时长会归零并回到首页。超过当前页计划结束时间时会显示超时秒数，翻页仍由演讲者控制。

「下载计时讲稿」保存带逐页时间段的 TXT。建议用时按备注长度估算，未计入实际语速和现场问答。排练读取本次生成的 JSON，后续在 PowerPoint 内修改的备注不会同步回来。无需额外模型调用。

## 演示截图

| 任务完成（步骤时间线 + 产物面板 + 网页预览） | 网页预览全屏弹窗（HTML 预览，免装 PowerPoint） |
| --- | --- |
| ![任务完成](docs/screenshots/04-completed.png) | ![预览弹窗](docs/screenshots/06-preview-modal.png) |

更多截图见 [`docs/screenshots/`](docs/screenshots/)：01 首页 → 02 填写需求/选择样例 → 03 执行中（实时步骤与工具入参）→ 04 完成 → 05 预览 → 06 预览弹窗 → 07 同会话修订（v2）→ 08 危险操作二次确认 → 09 确认后删除。

真实产物样例见 [`docs/demo/`](docs/demo/)（`demo_deck.pptx`、`demo_preview.html`、`demo_outline.md`、`demo_notes.md`、`demo_deck.json`）。

---

## 功能特性

**硬性要求对照**

| 要求 | 实现 |
| --- | --- |
| 一句话输入 → 完整交付物 | 输入需求（可选附数据/文字素材）→ 自动分析数据、生成大纲、撰写内容、模型自审、渲染 PPTX、生成网页预览、自动校验，最终落盘 `.pptx` + `.html` + `.md` + `.json` |
| 至少 4 个工具，覆盖读取/计算/产出 | **12 个工具**：`list_files`、`read_file`、`analyze_data`、`generate_outline`、`draft_slides`、`revise_deck`、`review_deck`、`render_pptx`、`render_preview`、`validate_deck`、`write_file`、`delete_file` |
| 过程可追踪 | SSE 事件流（`plan.created` / `step.started` / `step.retry` / `step.finished` / `artifact.created` / `confirm.*` / `task.*` 等 13 类事件）+ 步骤时间线、工具入参/结果摘要、重试与修复标记、LLM 调用 trace（`state.json` + `trace.jsonl`） |
| 模型 API 调用 | `src/miniworkbuddy/llm/client.py`：`/v1/chat/completions`，JSON 模式、超时/重试/错误归类、`reasoning_content` 容错 |
| 前端界面 | 原生 HTML/CSS/JS 单页应用（无 CDN、无外链、无构建），深色/浅色自适应，响应式侧栏 |
| 禁止使用现成 Agent 框架 | **零框架**：规划→执行→重规划主循环、工具注册表、事件总线、状态持久化全部自研，仅使用 HTTP/Web 框架与文档渲染库 |

**加分项（均已实现）**

- **多轮记忆**：同一会话连续对话修订，历史指令与当前幻灯片进入上下文，版本递增（`deck_v1 → deck_v2 …`），旧版本文件保留。
- **失败重试**：工具级自动重试（默认 2 次、1s/2s 退避）、步骤级计划重规划（Replan，最多 2 次，替换计划或中止）、审校/校验驱动的自动修复轮（最多 2 轮：`revise_deck → render_pptx → render_preview → validate_deck`）。
- **危险操作二次确认**：`write_file` 覆盖已有文件、`delete_file` 删除文件前弹出确认框（显示工具、影响文件、倒计时）；超时（默认 300s）按拒绝处理；拒绝后跳过该步骤继续任务；全程可取消任务。
- **技能插件化**：`skills/*/skill.json` 定义风格、主题配色、默认页数、内容指南；新增技能只需新增目录，规划阶段自动选择并写入大纲/渲染主题。内置 7 套，包括学术墨绿、商务蓝、极简墨白、科技夜、活力橙、课堂讲解、实验复盘。
- **目录沙箱**：所有文件工具被限制在会话的 `inputs/`、`outputs/` 内，拒绝绝对路径、`..`、隐藏文件与非法文件名；上传类型/大小校验；预览 HTML 全量转义、无脚本无外链。
- **离线演示模式**：`--fake` 使用确定性 `FakeLLM`，无需 API Key、不访问网络，可完整演示全部流程（创建/修订/确认/重试/重规划/修复/取消）。

**内容与版式能力**

- 10 种幻灯片版式：`cover` 封面、`agenda` 目录、`section` 章节页、`bullets` 要点、`two_col` 双栏、`chart` 图表、`table` 表格、`stats` 数据卡片、`quote` 引用、`closing` 结束页。
- 原生 PPTX：16:9、主题化配色/字体/装饰纹样、原生柱状/折线/饼图、原生表格、演讲者备注；文本自动拟合（字号降级 + 平衡换行），字段超限截断并写入 `warnings`。
- 自包含 HTML 预览：纯 HTML+CSS+内联 SVG（无 JavaScript、无外部字体/图片/CDN），`container-type` + `cqw` 等比缩放，与 PPTX 共用同一套几何拟合逻辑；支持打印分页（`@page 13.333in 7.5in`）。
- 确定性数据分析：pandas 清洗 + 确定性统计（合计/均值/最高/最低/趋势/占比），产出图表数据、表格、洞察；不把原始大表整段塞给模型。
- 内容校验：标题/要点/表格/图表/统计卡长度与数量上限、页数、封面/结束页/目录/备注完整性、PPTX 回读（页数、可打开）与预览回读检查；校验错误驱动修复轮。
- 模型自审：`review_deck` 让模型按评分维度给出 `verdict/score/issues`（high/medium 问题触发修复轮）。

---

## 快速开始

### 1. 环境要求

- Windows 10/11（macOS/Linux 亦可）、Python **3.11+**（开发环境 Python 3.15）
- 可访问 `https://api.deepseek.com`（在线模式）；离线演示模式无需联网
- 可选：Microsoft Edge / Chrome（用于 Playwright UI 验证脚本，非运行必需）

### 2. 安装

```powershell
# 在仓库根目录
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
# 可选（推荐）：安装为可编辑包，之后可用 `python -m miniworkbuddy` 或 `miniworkbuddy` 命令
.\.venv\Scripts\python.exe -m pip install -e . --no-deps
```

也可以不安装，直接使用仓库根目录的 `run.py` 启动（`run.py` 会自动把 `src/` 加入导入路径）。

### 3. 配置模型

```powershell
Copy-Item .env.example .env
# 编辑 .env：填入真实的 LLM_API_KEY；其余可保持默认
```

`.env` 已被 `.gitignore` 忽略，**请勿提交**。关键变量见[配置项](#配置项)；不配置 Key 时仍可用 `--fake` 离线演示。

### 4. 启动

```powershell
# 在线模式：启动后自动打开浏览器 http://127.0.0.1:8000
.\.venv\Scripts\python.exe run.py
# 等价写法（二选一）：
#   .\.venv\Scripts\python.exe -m miniworkbuddy
#   .\.venv\Scripts\miniworkbuddy.exe

# 离线演示模式：FakeLLM，无需 API Key、不访问网络
.\.venv\Scripts\python.exe run.py --fake

# 只做环境自检（Python/依赖/.env/技能/样例/Web/端口）
.\.venv\Scripts\python.exe run.py --check
```

常用参数：`--host 127.0.0.1`、`--port 9000`、`--no-browser`（不自动打开浏览器）、`--fake`、`--check`。

### 5. 验证安装（离线，约 10 秒）

```powershell
.\.venv\Scripts\python.exe -m pytest
# 期望：50 passed
```

真实 API 冒烟（需 `.env` 中的 Key，约 40–90 秒，自动拒绝确认请求，产物写入 `runs_live_smoke/`）：

```powershell
.\.venv\Scripts\python.exe scripts\live_smoke.py
```

---

## 使用指南

1. **新建会话 / 直接输入**：在输入框写一句需求（例如「帮我做一份 2026 年第三季度新能源汽车市场分析汇报，10 页左右，用商务风」），按 `Enter` 或点击发送。
2. **使用样例**：点击欢迎页或输入框下方的样例卡片（新能源汽车销量 CSV / 大学生 AI 工具使用调研 XLSX / AI 辅助学习调研笔记 Markdown），会自动填入推荐需求并附带对应数据文件。
3. **上传素材**：点击输入框左侧的回形针可上传 `.csv/.xlsx/.xls/.md/.txt/.json`（单文件 ≤ 20MB），文件进入会话 `inputs/` 后可被 `list_files`/`read_file`/`analyze_data` 使用。
4. **观察过程**：发送后右侧/主区域实时显示任务计划与每一步的执行状态（等待 → 执行中 → 完成/跳过/失败）；点击步骤可展开工具名、入参摘要与结果摘要；失败重试、重规划、自动修复都会以标签形式标注。
5. **查看产物**：完成后产物面板列出 PPT 成品、网页预览、内容大纲、演讲者讲稿、幻灯片数据 JSON；可点击预览（HTML 在弹窗 iframe 中展示，PPTX 支持下载后用本机 PowerPoint/WPS 打开）。
6. **继续修订**：在输入框继续说话（例如「把第 3 页标题改短一点，并补一页总结」），同一会话内生成 `v2` 版本，产物面板更新为最新版本，旧版本文件仍保留在会话 `outputs/` 目录。
7. **危险操作确认**：当模型计划覆盖已有文件或删除文件时，界面会弹出确认框，显示操作、目标文件与倒计时；批准后继续，拒绝后跳过该步骤；超时默认拒绝。任务执行中可点击停止按钮取消。
8. **会话管理**：左侧栏列出历史会话（标题/版本/产物数/最近状态），可新建、切换、删除；刷新页面后会话与任务状态可恢复（事件回放）。

> 提示：页面支持 `Ctrl+Enter` 发送、`Esc` 关闭弹窗/侧栏、`Enter` 发送等键盘操作；具体以界面提示为准。

---

## 系统架构

```mermaid
flowchart LR
    U["浏览器 Web 界面<br/>原生 HTML/CSS/JS"] -->|"REST + SSE"| A["FastAPI 服务层<br/>server/app.py"]
    A --> M["TaskManager<br/>会话/任务/确认/取消/恢复"]
    M --> E["TaskExecutor 主循环<br/>core/executor.py"]
    E --> P["Planner<br/>规划 · 重规划 · 自动修复"]
    E --> T["工具注册表（12 个工具）<br/>tools/*"]
    E --> G["TracedLLM<br/>llm/client.py"]
    G --> D[("DeepSeek / OpenAI 兼容 API")]
    E --> S["SessionStore + 事件日志<br/>session.json / state.json / trace.jsonl / events.jsonl"]
    T --> R["渲染引擎<br/>render/pptx.py · preview.py · markdown.py"]
    T --> X["数据分析<br/>pandas · openpyxl"]
    E --> B["EventBus（SSE 广播）"]
    B --> A
```

**一次任务的执行流程（主循环）**

```text
task.created
   └─ 规划 Planner：LLM 依据需求/技能/文件/是否已有幻灯片 → plan（intent, skill, 页数, 步骤）
        ├─ 步骤执行：逐步调用工具（每个步骤 = 工具 + 参数 + 目的）
        │     ├─ 失败可重试（ToolError.retryable）→ step.retry → 重试（≤2 次）
        │     ├─ 重试耗尽/不可重试 → 调 Replan（LLM 决定 replace 新步骤 / abort 中止，≤2 次）
        │     └─ 二次确认（覆盖/删除）→ confirm.required → 等待用户 → confirm.resolved（批准/拒绝/超时/取消）
        ├─ 计划尾部强制包含：render_pptx → render_preview → validate_deck
        ├─ 审校/校验修复轮（≤2 轮）：review high/medium 问题或 validate 错误 → revise_deck(mode=repair) + 渲染 + 校验
        ├─ 交付性检查：必须存在可读的 PPTX 成品
        └─ 生成任务摘要 → session.updated → task.completed / task.failed / task.cancelled
```

**事件协议**：所有事件以 `data: {json}\n\n` 形式通过 `GET /api/tasks/{task_id}/events?after=<seq>` 推送；`seq` 从 1 连续递增，支持断线重放（从 `after=0` 回放全部，追到终态后返回 204）。事件信封：`{seq, type, task_id, session_id, ts, data}`。完整定义见 [`docs/contracts/events.md`](docs/contracts/events.md)。

**数据与产物模型**

- 会话目录：`<RUNS_DIR>/<session_id>/`，包含 `session.json`（元数据/消息/产物索引/文件列表）、`inputs/`（上传与样例）、`outputs/`（成品与中间文件）与 `tasks/<task_id>/`（`state.json` 执行状态、`trace.jsonl` LLM/工具调用轨迹、`events.jsonl` 事件日志）。
- 产物类别（`kind`）：`pptx`（PPT 成品）、`deck`（幻灯片 JSON）、`outline`（内容大纲 Markdown）、`notes`（演讲者讲稿 Markdown）、`preview`（网页预览 HTML）、`file`（`write_file` 写出的附加文件）。
- 每类产物保留最新版本索引（版本号 = 该任务 revision + 1），旧版本文件仍在 `outputs/`；会话版本 `version` 在任务成功后递增，用于多轮修订与产物编号。

---

## 工具清单（12 个）

| # | 工具 | 类型 | 作用（一句话） |
| --- | --- | --- | --- |
| 1 | `list_files` | 读取 | 列出会话 `inputs/` 与 `outputs/` 中的文件 |
| 2 | `read_file` | 读取 | 读取文本类素材（`.md/.txt/.json/.csv`），带大小/截断保护，写入上下文供后续步骤复用 |
| 3 | `analyze_data` | 计算 | 用 pandas 分析 CSV/Excel：行列/列类型、确定性统计洞察、表格数据、图表数据（自动选柱状/折线/饼图） |
| 4 | `generate_outline` | 产出 | 结合需求、素材与数据分析结果生成页面大纲（标题/目的/版式，页数精确对齐） |
| 5 | `draft_slides` | 产出 | 依据大纲撰写完整幻灯片 JSON（10 种版式），落盘 `outputs/deck.json` |
| 6 | `revise_deck` | 产出 | 按用户修订要求或校验/审校问题重写整份幻灯片（`mode=revise` 或 `repair`） |
| 7 | `review_deck` | 终审 | 模型自审（结构/内容/事实一致性/版式适配），返回 verdict/score/issues；失败时降级为空审校不阻塞 |
| 8 | `render_pptx` | 产出 | 原生 PPTX 渲染（+ 大纲/讲稿 Markdown、deck JSON 版本落盘），注册 4 类产物 |
| 9 | `render_preview` | 产出 | 渲染自包含 HTML 预览（内联 SVG 图表，无脚本无外链） |
| 10 | `validate_deck` | 终审 | 校验内容规则 + 回读 PPTX（页数/可打开）+ 回读预览，产出校验报告驱动修复轮 |
| 11 | `write_file` | 产出 | 写附加文件（`.md/.txt/.json/.csv/.html`）到 `outputs/`；默认不覆盖（自动改名），`overwrite=true` 需二次确认 |
| 12 | `delete_file` | 危险 | 删除 `inputs/` 或 `outputs/` 内文件，**必须二次确认**；同时移除对应产物索引 |

工具契约（参数/返回/错误语义）见 [`docs/contracts/tools.md`](docs/contracts/tools.md)；幻灯片 JSON Schema 见 [`docs/contracts/deck.schema.json`](docs/contracts/deck.schema.json)。

---

## 技能与样例

| 技能 id | 名称 | 默认页数 | 风格 |
| --- | --- | --- | --- |
| `academic-ink` | 学术墨绿 | 12 | 学术/答辩/研究，墨绿配色 |
| `business-blue` | 商务蓝 | 10 | 商务/汇报/通用，蓝色配色（默认） |
| `minimal-ink` | 极简墨白 | 8 | 极简/观点/演讲，黑白 |
| `tech-night` | 科技夜 | 10 | 科技/发布/路演，深色 |
| `vibrant-orange` | 活力橙 | 9 | 活力/创意/活动，橙色 |

- 技能文件：`skills/<id>/skill.json`（`name`、`description`、`tags`、`example_prompt`、`default_slide_count`、`theme`、`content_guide`、`default_structure`）。运行时由 `SkillRegistry` 自动发现与校验，新增技能无需改代码。
- 内置样例（`data/samples/manifest.json`）：`ev_sales_q3`（新能源汽车销量 CSV，商务风）、`ai_survey`（大学生 AI 工具使用调研 XLSX，学术风）、`ai_notes`（AI 辅助学习调研笔记 Markdown，极简风）；数据由 `scripts/gen_samples.py` 确定性生成。

---

## 项目结构

```text
BUPTassignment-Harness/
├── run.py                        # 一键启动入口：python run.py [--fake|--check|--port ...]
├── pyproject.toml                # 元数据/依赖/pytest/ruff 配置
├── requirements.txt              # 运行依赖（requirements-dev.txt 为测试/规范工具）
├── .env.example                  # 环境变量模板（复制为 .env 后填 Key）
├── src/miniworkbuddy/
│   ├── __main__.py / cli.py / run.py   # python -m miniworkbuddy / 环境自检 / 启动
│   ├── config.py                 # Settings：.env + 环境变量 + 默认值
│   ├── schema.py                 # 幻灯片内容规则上限、工具名、常量
│   ├── llm/                      # client.py（OpenAI 兼容）、prompts.py（提示词）、fake.py（离线确定性 LLM）
│   ├── core/                     # executor（主循环）、manager（任务/会话/确认/取消/恢复）、
│   │                             # planner（规划/重规划）、store（持久化）、events（事件总线）、
│   │                             # trace（trace/TracedLLM）、policy（确认策略）、sandbox（路径沙箱）、
│   │                             # validation（内容/成品校验）、context/runtime/clock/errors
│   ├── tools/                    # base、registry、files、data、slides、render 共 12 个工具
│   ├── render/                   # theme、layouts、pptx、preview、markdown、errors（原生 PPTX/HTML 渲染）
│   ├── skills/                   # loader.py：技能发现/校验
│   └── server/                   # app.py：FastAPI 路由、SSE、静态文件、错误处理
├── skills/*/skill.json           # 7 套风格技能（插件化）
├── data/samples/                 # 3 个内置样例 + manifest.json
├── scripts/                      # gen_samples.py（样例生成）、live_smoke.py（真实 API 冒烟）
├── tests/                        # pytest：API/执行器/渲染 共 50 项 + fixtures
├── web/                          # 原生前端：index.html、styles.css、app.js
├── docs/                         # 任务书、契约、演示产物、截图、技术报告、协作记录
└── runs*/                        # 运行时产物（已忽略，不入库）
```

---

## 配置项

均在 `.env` 或环境变量中设置（优先级：环境变量 > `.env` > 默认值；`--fake` 时忽略 Key 相关项）。

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `LLM_API_KEY` | （空） | 模型 API Key（在线模式必填） |
| `LLM_BASE_URL` | `https://api.deepseek.com` | OpenAI 兼容接口地址（自动补全 `/v1/chat/completions`） |
| `LLM_MODEL` | `deepseek-flash` | 模型名 |
| `LLM_TEMPERATURE` | `0.4` | 采样温度 |
| `LLM_MAX_TOKENS` | `16384` | 单次输出上限（推理模型需留足思考 token） |
| `LLM_TIMEOUT_SECONDS` | `90` | 单次请求超时 |
| `LLM_MAX_RETRIES` | `3` | 网络/瞬时错误重试次数 |
| `HOST` / `PORT` | `127.0.0.1` / `8000` | 监听地址与端口 |
| `AUTO_OPEN_BROWSER` | `1` | 启动后自动打开浏览器（`--no-browser` 关闭） |
| `CONFIRM_TIMEOUT_SECONDS` | `300` | 危险操作确认超时（超时按拒绝） |
| `MAX_STEP_RETRIES` | `2` | 单步骤失败后的重试次数 |
| `STEP_RETRY_DELAY_SECONDS` | `1.0` | 重试退避基数（第 n 次重试等待 n × 该值） |
| `MAX_REPLANS` | `2` | 任务级重规划次数上限 |
| `MAX_REPAIR_ROUNDS` | `2` | 审校/校验自动修复轮上限 |
| `ENABLE_REVIEW` | `1` | 是否启用模型自审（关闭后计划中移除 `review_deck`） |
| `RUNS_DIR` | `runs` | 会话/产物根目录（相对仓库根或绝对路径） |
| `SKILLS_DIR` / `SAMPLES_DIR` / `WEB_DIR` | `skills` / `data/samples` / `web` | 技能、样例、前端目录 |

---

## 测试与验证

```powershell
.\.venv\Scripts\python.exe -m pytest          # 50 passed（约 9 秒；含 --basetemp=.pytest-tmp）
.\.venv\Scripts\python.exe scripts\live_smoke.py   # 真实 API 冒烟（需 Key）
```

| 测试文件 | 数量 | 覆盖内容 |
| --- | --- | --- |
| `tests/test_api.py` | 6 | 健康检查/技能/样例/静态资源、创建任务全流程（SSE 事件回放、产物下载）、同会话修订、上传+确认批准、确认拒绝与错误响应、任务取消 |
| `tests/test_executor_flows.py` | 9 | 默认创建/修订、覆盖与删除确认（批准/拒绝/超时）、步骤重试、Replan 替换/中止、审校驱动的修复轮、任务取消 |
| `tests/test_render_pptx.py` | 17 | 10 种版式 × 5 主题渲染、三类图表、空/异常输入降级、文本截断 warnings、表格/统计/图表超限、非法输出路径 |
| `tests/test_render_preview.py` | 18 | HTML 预览全文与 5 主题、内联 SVG、XSS 转义、退化图表数据、Markdown 大纲/讲稿导出、导出符号 |

**真实验证记录**（详见 [`docs/技术报告.md`](docs/技术报告.md) 测试章节）：

- **真实 API 全链路**（`deepseek-flash`，样例 `ev_sales_q3`，8 页商务风）：42.5 秒完成；7 个主步骤 + 1 轮自动修复（4 步）；模型审校给出 3 个 high/medium 问题（评分 80）→ 修复轮后校验 0 错误 0 警告；产出 `deck_v1.pptx`（63.3 KB）、`preview_v1.html`、`outline_v1.md`、`notes_v1.md`、`deck_v1.json`。演示产物存于 [`docs/demo/`](docs/demo/)。
- **离线端到端**：`--fake` 模式 7 步 / 5 产物 / 23 事件完整闭环；`tests/test_api.py` 通过真实 `TaskExecutor` + `FakeLLM` 走完整 HTTP + SSE。
- **浏览器端到端**（Edge 无头 + Playwright，真实 API 服务）：新建会话 → 样例 → 运行 → 预览 → 同会话修订（v2）→ 二次确认（删除 `outputs/notes_v1.md`）→ 完成；产物面板稳定为最新 5 项；控制台 `ERRORS: []`；截图见 [`docs/screenshots/`](docs/screenshots/)。
- **PPTX 真机检查**：使用本机 Microsoft PowerPoint 将渲染结果导出 PNG 逐页目检（10 种版式 + 柱状/折线/饼图），修复了坐标轴数字尾随点、饼图百分比、中文禁则/引号位置等问题。

现场演示流程与验收清单见 [`docs/演示流程.md`](docs/演示流程.md)。

---

## 设计取舍与已知限制

- **单进程内存事件总线 + 磁盘事件日志**：适合本地单人使用；服务重启后运行中任务会被标记为中断（`error_code=interrupted`），已完成会话可继续对话。水平扩展/多实例不在范围内。
- **修复轮不重复审校**：审校 high/medium 问题触发一轮修复后，不再让模型重新审校（避免无限循环与额外延迟）；后续修复轮只针对 `validate_deck` 残留错误。任务 `review` 字段保留修复前的审校结果，`validation.repairs` 记录修复前后问题数。
- **文本拟合为估算**：渲染层按字宽/行高做保守估算与平衡换行；极端中英数字混排或查看端字体替换时仍可能有细微差异，溢出兜底为截断 + warning（见渲染层说明）。PPTX 图表内中文分类/标题字体依赖查看端字体回退（正文/标题已显式设置中西文字体）。
- **预览为纯静态 HTML**：不含翻页脚本（满足 iframe `sandbox=""` 与无脚本安全要求），翻页由外层界面控件负责；SVG 悬停信息使用原生 `<title>`。
- **模型自审与校验是两道不同的关**：模型审校关注内容/事实/结构，确定性校验只校验格式与成品可读性；两者都不保证事实绝对正确——演示与使用中请人工复核数据引用。
- **单任务单会话串行**：同一会话同时只允许一个任务；不同会话可并行。
- **依赖最小化**：不引入任何 Agent 编排框架、不引入前端构建链；仅 FastAPI/uvicorn/httpx/python-pptx/pandas/openpyxl/python-dotenv/python-multipart 与 pytest/ruff（开发）。

---

## 协作与版本管理

本项目由两位成员分别借助 Coding Agent 协作完成，使用 Git + GitHub 进行版本管理、工程协作、开发记录保存与阶段性交付：

- **单分支**：只使用 `main`，不创建任何分支；
- **小步提交**：每次小修改即 `commit`，提交信息采用 Conventional Commits 风格（`feat:` / `fix:` / `test:` / `docs:` / `chore:`）；
- **里程碑发布**：每次中等程度更新打 `tag` 并创建 GitHub Release（当前 `v0.0.1` 基线 → `v0.3.0` 首个完整产品）；
- **错峰施工**：两人的 Agent 不同时施工，每次修改都推送到 `main`，避免冲突；
- **开发记录**：契约文档（[`docs/contracts/`](docs/contracts/)）、事件日志与 `trace.jsonl`、测试、截图、提交历史与 [`docs/协作记录.md`](docs/协作记录.md) 共同构成开发记录。

**分工与接力**：`v0.3.0` 由成员 A 的 Coding Agent 完成实现、测试与文档；成员 B 负责仓库初始化与基线（`v0.0.1`：任务书、`.gitignore`、`.env.example`），并将在此基础上继续进行功能修改、答辩准备与验收（后续迭代在 `v0.4+` 中体现）。详细分工与协作时间线见 [`docs/技术报告.md`](docs/技术报告.md) 与 [`docs/协作记录.md`](docs/协作记录.md)。

---

## 文档索引

| 文档 | 内容 |
| --- | --- |
| [`docs/大作业任务书-MiniWorkBuddy.md`](docs/大作业任务书-MiniWorkBuddy.md) | 原始课程任务书 |
| [`docs/技术报告.md`](docs/技术报告.md) | 技术报告：需求分析、架构与模块设计、关键实现、测试用例、分工、限制与展望 |
| [`docs/协作记录.md`](docs/协作记录.md) | Git 协作规范、里程碑/版本记录、提交历史、关键决策与接力说明 |
| [`docs/演示流程.md`](docs/演示流程.md) | 现场演示脚本（约 5–8 分钟）与验收清单 |
| [`docs/contracts/api.md`](docs/contracts/api.md) | HTTP API 契约（REST + SSE + 产物下载） |
| [`docs/contracts/events.md`](docs/contracts/events.md) | SSE 事件契约与重试/重规划/修复/确认时序 |
| [`docs/contracts/tools.md`](docs/contracts/tools.md) | 12 个工具的参数、行为与错误语义 |
| [`docs/contracts/deck.schema.json`](docs/contracts/deck.schema.json) | 幻灯片 JSON Schema（10 种版式） |
| [`docs/demo/`](docs/demo/) | 真实 API 运行产出的演示成品 |
| [`docs/screenshots/`](docs/screenshots/) | 界面与流程截图（9 张） |

---

## 许可与致谢

本项目为北京邮电大学课程大作业，仅用于教学与学习交流。感谢开源社区提供的 FastAPI、python-pptx、pandas 等优秀工具，以及 DeepSeek API 对模型调用的支持。
