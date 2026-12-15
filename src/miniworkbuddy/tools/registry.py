"""Tool registry: 12 self-written tools (4 read/compute + 8 produce/organise).

The planner may only reference tools listed in :data:`TOOL_NAMES`; the
executor looks handlers up here.  Domain logic lives in the sibling modules.
"""

from __future__ import annotations

from typing import Any

from ..core.context import ToolContext
from ..core.errors import ToolError
from . import data, files, render, slides
from .base import ToolSpec

_ALL = "__all__"

TOOL_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="list_files",
        title="查看文件",
        description="列出会话 inputs/ 与 outputs/ 目录下的文件（名称、大小、类型）。",
        args={"type": "object", "properties": {}, "required": [], "additionalProperties": False},
        execute=files.list_files,
    ),
    ToolSpec(
        name="read_file",
        title="读取文本素材",
        description="读取会话内 md/txt/json/csv 等文本文件的内容（默认读 inputs/ 下的文件）。",
        args={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "相对路径，如 inputs/notes.md"},
                "max_chars": {"type": "integer", "minimum": 500, "maximum": 30000, "description": "最多读取字符数，默认 12000"},
            },
            "required": ["path"],
            "additionalProperties": False,
        },
        execute=files.read_file,
    ),
    ToolSpec(
        name="analyze_data",
        title="分析数据文件",
        description="用 pandas 读取 CSV/TSV/XLSX，计算统计洞察、表格与图表数据（数值列、分类列、占比等），结果供出稿使用。",
        args={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "相对路径，如 inputs/销量.csv 或 inputs/调研.xlsx"},
                "sheet": {"type": "string", "description": "XLSX 工作表名（可选，默认第一个工作表）"},
            },
            "required": ["path"],
            "additionalProperties": False,
        },
        execute=data.analyze_data,
    ),
    ToolSpec(
        name="generate_outline",
        title="生成页面大纲",
        description="根据需求、风格指导与已读取素材，生成逐页大纲（标题/目的/版式）。",
        args={
            "type": "object",
            "properties": {"slide_count": {"type": "integer", "minimum": 3, "maximum": 14, "description": "目标页数"}},
            "required": [],
            "additionalProperties": False,
        },
        execute=slides.generate_outline,
    ),
    ToolSpec(
        name="draft_slides",
        title="生成幻灯片内容",
        description="根据大纲与素材撰写完整幻灯片（10 种版式，含原生图表/表格/数据卡片）。",
        args={"type": "object", "properties": {}, "required": [], "additionalProperties": False},
        execute=slides.draft_slides,
    ),
    ToolSpec(
        name="revise_deck",
        title="修订幻灯片",
        description="基于当前幻灯片内容，按修改要求重写完整 deck；mode=repair 时用于修复校验/审校问题。",
        args={
            "type": "object",
            "properties": {
                "instruction": {"type": "string", "description": "修改要求或待修复问题"},
                "mode": {"type": "string", "enum": ["revise", "repair"], "description": "修订模式，默认 revise"},
            },
            "required": ["instruction"],
            "additionalProperties": False,
        },
        execute=slides.revise_deck,
    ),
    ToolSpec(
        name="review_deck",
        title="审校幻灯片",
        description="对当前幻灯片做内容审校（结构/文案/数据一致性），输出评分与问题清单；仅建议，不直接改稿。",
        args={"type": "object", "properties": {}, "required": [], "additionalProperties": False},
        execute=slides.review_deck,
    ),
    ToolSpec(
        name="render_pptx",
        title="渲染 PPTX",
        description="将当前 deck 渲染为 16:9 的 PowerPoint 文件（原生图表/表格），同时写出大纲、讲稿与结构 JSON。",
        args={
            "type": "object",
            "properties": {"filename": {"type": "string", "description": "输出文件名（可选，默认 deck_v{版本}.pptx）"}},
            "required": [],
            "additionalProperties": False,
        },
        execute=render.render_pptx,
    ),
    ToolSpec(
        name="render_preview",
        title="生成网页预览",
        description="生成自包含的 HTML 网页预览（内联 CSS/SVG，无脚本、无外部资源），用于在浏览器中直接查看成品。",
        args={
            "type": "object",
            "properties": {"filename": {"type": "string", "description": "输出文件名（可选，默认 preview_v{版本}.html）"}},
            "required": [],
            "additionalProperties": False,
        },
        execute=render.render_preview,
    ),
    ToolSpec(
        name="validate_deck",
        title="校验成品",
        description="对 deck 结构与内容做静态校验，并回读 PPTX / 预览文件，返回错误与警告清单。",
        args={"type": "object", "properties": {}, "required": [], "additionalProperties": False},
        execute=render.validate_deck,
    ),
    ToolSpec(
        name="write_file",
        title="写入文件",
        description="在 outputs/ 下写出额外文件（.md/.txt/.json/.csv/.html）。目标已存在时默认自动改名；overwrite=true 需用户确认。",
        args={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "输出路径，如 outputs/notes.md"},
                "content": {"type": "string", "description": "文件内容（UTF-8 文本）"},
                "overwrite": {"type": "boolean", "description": "目标已存在时是否覆盖（需用户确认），默认 false"},
            },
            "required": ["path", "content"],
            "additionalProperties": False,
        },
        execute=files.write_file,
    ),
    ToolSpec(
        name="delete_file",
        title="删除文件",
        description="删除会话内的文件（inputs/ 或 outputs/），执行前必须经用户确认。",
        args={
            "type": "object",
            "properties": {"path": {"type": "string", "description": "要删除的文件路径，如 outputs/notes.md"}},
            "required": ["path"],
            "additionalProperties": False,
        },
        execute=files.delete_file,
    ),
)

TOOLS: dict[str, ToolSpec] = {spec.name: spec for spec in TOOL_SPECS}
TOOL_NAMES: tuple[str, ...] = tuple(spec.name for spec in TOOL_SPECS)


def get_tool(name: str) -> ToolSpec:
    spec = TOOLS.get(name)
    if spec is None:
        raise ToolError(f"未知工具：{name}", code="unknown_tool")
    return spec


def tool_catalog() -> list[dict[str, Any]]:
    """Public metadata for all tools (for the API / tech report)."""
    return [spec.public() for spec in TOOL_SPECS]


async def execute_tool(name: str, args: dict[str, Any] | None, ctx: ToolContext) -> dict[str, Any]:
    """Look up and run one tool.  Raises ``ToolError`` for unknown tools / bad args."""
    spec = get_tool(name)
    if spec.execute is None:  # pragma: no cover - registry is static
        raise ToolError(f"工具未实现：{name}")
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise ToolError(f"工具参数必须是对象：{name}", code="bad_args")
    return await spec.execute(args, ctx)
