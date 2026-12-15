"""Tests for the self-contained HTML preview and the markdown outline/notes builders."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from miniworkbuddy.render import (
    RenderError,
    build_notes_md,
    build_outline_md,
    normalize_theme,
    render_pptx,
    render_preview,
)
from miniworkbuddy.render.theme import preview_css_vars
from miniworkbuddy.skills.loader import SkillRegistry

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().parent / "fixtures"
SKILL_IDS = ["business-blue", "academic-ink", "tech-night", "minimal-ink", "vibrant-orange"]
SKILL_NAMES = {
    "business-blue": "商务蓝",
    "academic-ink": "学术墨绿",
    "tech-night": "科技夜",
    "minimal-ink": "极简墨白",
    "vibrant-orange": "活力橙",
}
LAYOUTS = ["cover", "agenda", "section", "bullets", "two_col", "chart", "table", "stats", "quote", "closing"]


@pytest.fixture(scope="module")
def registry() -> SkillRegistry:
    return SkillRegistry(ROOT / "skills")


def load_deck(name: str = "deck_sample.json") -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def render(deck: dict, theme: dict, out: Path, **kwargs) -> tuple[dict, str]:
    result = render_preview(deck, theme, out, **kwargs)
    return result, out.read_text(encoding="utf-8")


def assert_self_contained(text: str) -> None:
    """The preview must not contain scripts or reference external resources."""
    lower = text.lower()
    assert "<script" not in lower
    assert "<link" not in lower
    assert "@import" not in lower
    assert "<img" not in lower
    assert not re.search(r"<[a-z][^>]*\s(?:src|href)\s*=", lower)
    probe = text.replace('xmlns="http://www.w3.org/2000/svg"', "")
    assert "http://" not in probe
    assert "https://" not in probe


@pytest.mark.parametrize("skill_id", SKILL_IDS)
def test_sample_preview_all_themes(registry: SkillRegistry, tmp_path: Path, skill_id: str) -> None:
    skill = registry.get(skill_id)
    assert skill is not None
    out = tmp_path / skill_id / "preview.html"
    result, text = render(load_deck(), skill.theme, out, skill=skill.public())

    assert out.exists()
    assert out.stat().st_size > 10 * 1024
    assert result == {"slides": 10, "bytes": out.stat().st_size, "warnings": []}

    # Document shell + accessibility.
    assert text.startswith("<!DOCTYPE html>")
    assert '<html lang="zh-CN">' in text
    assert '<meta charset="utf-8">' in text
    assert text.count('<section class="slide"') == 10
    for page in range(1, 11):
        assert f'data-slide="{page}"' in text
    assert 'aria-label="第 1 页：新能源汽车下乡调研报告"' in text
    assert 'aria-label="第 6 页：核心数据：购车意愿逐年上升"' in text
    assert 'aria-label="第 10 页：谢谢聆听"' in text
    assert '<main class="deck" id="deck" aria-label="幻灯片列表">' in text

    # All ten layouts are represented and carry their semantic markers.
    for layout in LAYOUTS:
        assert f'data-layout="{layout}"' in text
    for marker in (
        "cv-title",
        "cv-kicker",
        "ag-badge",
        "sec-num",
        "bl-list",
        "card-title",
        "chart-title",
        "stat-val",
        "q-text",
        "cl-title",
    ):
        assert marker in text, f"缺少版式标记 {marker}"

    # Theme tokens are injected from theme.preview_css_vars.
    assert preview_css_vars(skill.theme) in text
    assert "--primary" in text
    assert skill.theme["colors"]["primary"] in text
    assert "<style>" in text and "</style>" in text

    # Deck copy is present, including Chinese characters.
    assert "新能源汽车下乡调研报告" in text
    assert "新能源" in text
    assert "购车价格" in text
    assert "王师傅" in text
    assert "谢谢聆听" in text

    # Toolbar: title, skill name, page count, static scroll hint; footers with page numbers.
    assert SKILL_NAMES[skill_id] in text
    assert "共 10 页" in text
    assert "可滚动查看全部 10 页" in text
    assert "纯静态 HTML 预览，无脚本、无外部资源" in text
    assert "02 / 10" in text
    assert "09 / 10" in text
    # Cover / closing use the plain footer label instead of a page number.
    assert 's-foot--plain' in text

    # Responsive / print design.
    assert "@media print" in text
    assert "@page" in text
    assert "13.333in 7.5in" in text
    assert "page-break-after" in text
    assert "aspect-ratio: 16 / 9" in text
    assert "container-type" in text

    assert_self_contained(text)


def test_charts_are_inline_svg(registry: SkillRegistry, tmp_path: Path) -> None:
    skill = registry.get("business-blue")
    assert skill is not None
    out = tmp_path / "charts.html"
    result, text = render(load_deck("deck_charts.json"), skill.theme, out, skill=skill.public())
    assert result["slides"] == 3
    assert result["warnings"] == []

    assert text.count('data-layout="chart"') == 3
    assert text.count("<svg") >= 3
    assert "<rect" in text  # bar chart
    assert "<polyline" in text  # line chart
    assert "<path" in text  # pie slices
    assert "<circle" in text  # line markers / pie dots
    assert 'class="chart-title"' in text

    for needle in (
        "季度销量对比",
        "月度渗透率走势",
        "车型结构占比",
        "2025 年",
        "2026 年",
        "渗透率",
        "目标线",
        "纯电",
        "插混",
        "58%",
    ):
        assert needle in text, f"图表内容缺少 {needle}"
    assert "单位：辆" in text
    assert "行业公开数据整理" in text
    assert "乘联会月度数据" in text
    assert_self_contained(text)


def test_empty_deck_preview(registry: SkillRegistry, tmp_path: Path) -> None:
    skill = registry.get("business-blue")
    assert skill is not None
    out = tmp_path / "empty.html"
    result, text = render({}, skill.theme, out)
    assert out.exists()
    assert result["slides"] == 1
    assert result["bytes"] == out.stat().st_size
    assert any("占位页" in warning for warning in result["warnings"])
    assert any("标题为空" in warning for warning in result["warnings"])

    assert text.count('<section class="slide"') == 1
    assert 'data-layout="bullets"' in text
    assert "未命名演示文稿" in text
    assert "当前 deck 未包含任何页面内容" in text
    assert "共 1 页" in text
    assert "01 / 01" in text
    assert_self_contained(text)


def test_unknown_layout_falls_back(registry: SkillRegistry, tmp_path: Path) -> None:
    skill = registry.get("business-blue")
    assert skill is not None
    deck = {"title": "回退", "slides": [{"layout": "mystery", "title": "神秘页", "bullets": ["甲", "乙"]}]}
    result, text = render(deck, skill.theme, tmp_path / "unknown.html")
    assert result["slides"] == 1
    assert any("未知布局" in warning and "mystery" in warning for warning in result["warnings"])
    assert 'data-layout="bullets"' in text
    assert "神秘页" in text
    assert "甲" in text and "乙" in text


def test_dynamic_text_is_escaped(registry: SkillRegistry, tmp_path: Path) -> None:
    skill = registry.get("business-blue")
    assert skill is not None
    deck = {
        "title": "<script>alert(1)</script>",
        "slides": [
            {
                "layout": "bullets",
                "title": "标题 <script>alert(2)</script>",
                "bullets": ['"><img src=x onerror=alert(1)>'],
                "notes": "n",
            },
            {
                "layout": "chart",
                "title": "图表",
                "chart": {
                    "type": "bar",
                    "categories": ["<svg onload=alert(3)>"],
                    "series": [{"name": "<b>系列</b>", "values": [1.5]}],
                },
            },
        ],
    }
    out = tmp_path / "xss.html"
    result, text = render(deck, skill.theme, out, skill={"name": "<script>skill</script>"})
    assert result["slides"] == 2
    assert "<script" not in text.lower()
    assert "alert(1)</script>" not in text

    # Every dynamic string must appear escaped, never as raw markup.
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in text
    assert "&lt;script&gt;alert(2)&lt;/script&gt;" in text
    assert "&lt;script&gt;skill&lt;/script&gt;" in text
    assert '"><img' not in text
    assert "&lt;img src=x onerror=alert(1)&gt;" in text
    assert "<svg onload" not in text
    assert "&lt;svg onload=alert(3)&gt;" in text
    assert "<b>系列</b>" not in text
    assert "&lt;b&gt;系列&lt;/b&gt;" in text
    assert_self_contained(text)


def test_chart_non_numeric_and_degenerate_data(registry: SkillRegistry, tmp_path: Path) -> None:
    skill = registry.get("business-blue")
    assert skill is not None
    deck = {
        "title": "脏数据",
        "slides": [
            {
                "layout": "chart",
                "title": "脏数据",
                "chart": {
                    "type": "bar",
                    "categories": ["A", "B", "C"],
                    "series": [{"name": "s", "values": ["12", None, "abc", 3.5]}],
                },
            },
            {
                "layout": "chart",
                "title": "全零",
                "chart": {"type": "pie", "categories": ["甲", "乙"], "series": [{"name": "s", "values": [0, 0]}]},
            },
            {
                "layout": "chart",
                "title": "负值",
                "chart": {"type": "pie", "categories": ["甲", "乙"], "series": [{"name": "s", "values": [-3, 5]}]},
            },
            {
                "layout": "chart",
                "title": "空系列",
                "chart": {"type": "line", "categories": ["A"], "series": [{"name": "s", "values": []}]},
            },
        ],
    }
    out = tmp_path / "dirty.html"
    result, text = render(deck, skill.theme, out)
    assert result["slides"] == 4
    assert any("非数值" in warning for warning in result["warnings"])
    assert any("缺少数据点" in warning for warning in result["warnings"])
    assert text.count("<svg") >= 4
    assert "暂无数据" in text
    lower = text.lower()
    assert "nan" not in lower
    assert "infinity" not in lower
    assert_self_contained(text)


def test_long_text_truncated_with_warnings(registry: SkillRegistry, tmp_path: Path) -> None:
    skill = registry.get("tech-night")
    assert skill is not None
    deck = {
        "title": "长" * 20,
        "slides": [
            {
                "layout": "bullets",
                "title": "超长标题" * 10,
                "subtitle": "长" * 100,
                "bullets": [f"要点{index}" + "很长" * 40 for index in range(8)],
            }
        ],
    }
    out = tmp_path / "long.html"
    result, text = render(deck, skill.theme, out)
    assert result["slides"] == 1
    warnings = result["warnings"]
    assert any("标题过长" in warning for warning in warnings)
    assert any("要点超过 6 条" in warning for warning in warnings)
    assert any("已截断为 80 字以内" in warning for warning in warnings)
    assert "要点0" in text and "要点5" in text
    assert "要点6" not in text
    assert "cqw" in text  # font sizes are expressed in container-relative units
    assert_self_contained(text)


def test_raw_theme_str_path_and_skill_optional(registry: SkillRegistry, tmp_path: Path) -> None:
    raw_theme = json.loads((ROOT / "skills" / "academic-ink" / "skill.json").read_text(encoding="utf-8"))["theme"]
    assert "colors" in raw_theme
    deck = {"title": "原始主题", "slides": [{"layout": "bullets", "title": "原始主题", "bullets": ["一", "二"]}]}
    out = tmp_path / "nested" / "deeper" / "preview.html"
    result = render_preview(deck, raw_theme, str(out))
    assert result["slides"] == 1
    assert result["bytes"] == out.stat().st_size
    text = out.read_text(encoding="utf-8")
    assert "原始主题" in text
    assert 'data-layout="bullets"' in text
    assert preview_css_vars(normalize_theme(raw_theme)) in text


def test_render_error_for_invalid_output_path(registry: SkillRegistry, tmp_path: Path) -> None:
    skill = registry.get("business-blue")
    assert skill is not None
    deck = load_deck()
    with pytest.raises(RenderError):
        render_preview(deck, skill.theme, tmp_path)  # directory, not a file
    with pytest.raises(RenderError):
        render_preview(deck, skill.theme, str(tmp_path / "bad\x00name.html"))


# ---------------------------------------------------------------------------
# Markdown outline / speaker-notes builders
# ---------------------------------------------------------------------------
def test_build_outline_md_sample(registry: SkillRegistry) -> None:
    skill = registry.get("business-blue")
    assert skill is not None
    outline = build_outline_md(load_deck(), skill.theme)
    assert outline.startswith("# 新能源汽车下乡调研报告\n")
    assert "> 基于 1,286 份县域问卷与 32 场入户访谈的洞察" in outline
    assert "共 10 页。" in outline
    assert outline.count("## ") == 10
    assert "## 01 · 新能源汽车下乡调研报告" in outline
    assert "## 02 · 目录" in outline
    assert "## 06 · 核心数据：购车意愿逐年上升" in outline
    assert "## 10 · 谢谢聆听" in outline
    assert "- 引题：2026 年暑期社会实践" in outline
    assert "1. 调研背景与样本" in outline
    assert "- 图表：县域居民新能源车购买意愿（2023—2026）（柱状图，单位：占比（%））" in outline
    assert "- 系列「愿意购买」：34 / 41 / 52 / 61" in outline
    assert "**关键洞察**" in outline
    assert "| 顾虑因素 | 具体表现 | 提及率 | 较去年变化 |" in outline
    assert "| 购车价格 | 补贴退坡后落地价偏高 | 68% | +4 个百分点 |" in outline
    assert "- **1,286** 有效问卷（覆盖 6 个县、18—65 岁居民）" in outline
    assert "> —— 王师傅（受访村民 · 42 岁）" in outline
    assert "联系邮箱：practice@campus.edu.cn" in outline
    assert "来源：新能源调研小组《县域新能源汽车消费问卷》，N=1,286" in outline
    assert outline.endswith("\n")


def test_build_outline_md_charts(registry: SkillRegistry) -> None:
    skill = registry.get("business-blue")
    assert skill is not None
    outline = build_outline_md(load_deck("deck_charts.json"), skill.theme)
    assert "## 01 · 分季度销量对比" in outline
    assert "- 图表：季度销量对比（柱状图，单位：辆）" in outline
    assert "- 分类：Q1、Q2、Q3、Q4" in outline
    assert "- 系列「2025 年」：1,200 / 1,500 / 1,800 / 2,100" in outline
    assert "- 系列「2026 年」：1,400 / 1,900 / 2,300 / 2,700" in outline
    assert "- 图表：月度渗透率走势（%）（折线图，单位：%）" in outline
    assert "- 系列「渗透率」：36.5 / 38.2 / 41 / 43.6 / 46.1 / 48.7" in outline
    assert "- 系列「目标线」：40 / 40 / 40 / 40 / 40 / 40" in outline
    assert "- 图表：车型结构占比（饼图，单位：占比（%））" in outline
    assert "- 系列「占比」：58 / 22 / 11 / 9" in outline


def test_build_notes_md_sample(registry: SkillRegistry) -> None:
    skill = registry.get("business-blue")
    assert skill is not None
    notes = build_notes_md(load_deck(), skill.theme)
    assert notes.startswith("# 新能源汽车下乡调研报告 · 演讲备注\n")
    assert "共 10 页；以下备注与 PPTX 每页备注栏一致，可逐页对照讲解。" in notes
    assert notes.count("## 第 ") == 10
    assert notes.count("\n---\n") == 10
    assert "## 第 1 页 · 新能源汽车下乡调研报告" in notes
    assert "## 第 6 页 · 核心数据：购车意愿逐年上升" in notes
    assert "## 第 10 页 · 谢谢聆听" in notes
    assert "开场用一句话点题" in notes
    assert "总结三点" in notes
    assert notes.endswith("\n")


def test_markdown_escaping_and_empty_deck(registry: SkillRegistry) -> None:
    skill = registry.get("business-blue")
    assert skill is not None

    xss = {
        "title": "A <script> & B",
        "slides": [
            {
                "layout": "table",
                "title": "表 | 头",
                "table": {
                    "headers": ["列|一", "<b>h</b>"],
                    "rows": [["a|b", "<script>x</script>"]],
                },
            }
        ],
    }
    outline = build_outline_md(xss, skill.theme)
    assert outline.startswith("# A &lt;script&gt; &amp; B\n")
    assert "&lt;script&gt;x&lt;/script&gt;" in outline
    assert "&lt;b&gt;h&lt;/b&gt;" in outline
    assert "<script>" not in outline
    assert "| 列\\|一 |" in outline
    assert "| a\\|b |" in outline

    notes = build_notes_md(xss, skill.theme)
    assert notes.startswith("# A &lt;script&gt; &amp; B · 演讲备注\n")
    assert "<script>" not in notes

    # Empty deck: one placeholder slide, never a crash.
    empty_outline = build_outline_md({}, skill.theme)
    assert empty_outline.startswith("# 未命名演示文稿\n")
    assert "共 1 页。" in empty_outline
    assert "## 01 · 未命名演示文稿" in empty_outline
    empty_notes = build_notes_md({}, skill.theme)
    assert empty_notes.startswith("# 未命名演示文稿 · 演讲备注\n")
    assert "## 第 1 页 · 未命名演示文稿" in empty_notes
    assert "占位页" in empty_notes

    # Builders are pure functions: identical input -> identical output.
    assert build_outline_md(load_deck(), skill.theme) == build_outline_md(load_deck(), skill.theme)
    assert build_notes_md(load_deck(), skill.theme) == build_notes_md(load_deck(), skill.theme)


def test_render_package_exports() -> None:
    import miniworkbuddy.render as render_pkg

    expected = {
        "RenderError",
        "build_notes_md",
        "build_outline_md",
        "normalize_theme",
        "render_pptx",
        "render_preview",
    }
    assert expected <= set(render_pkg.__all__)
    for name in expected:
        assert hasattr(render_pkg, name), name
    assert callable(render_pkg.render_pptx)
    assert callable(render_pkg.render_preview)
    assert callable(render_pkg.build_outline_md)
    assert callable(render_pkg.build_notes_md)
    assert render_pkg.render_pptx is render_pptx
    assert render_pkg.render_preview is render_preview
    assert issubclass(RenderError, Exception)
