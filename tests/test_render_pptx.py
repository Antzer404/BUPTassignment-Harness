"""Tests for the PPTX renderer: :func:`miniworkbuddy.render.render_pptx`."""

from __future__ import annotations

import json
import re
import time
import zipfile
from pathlib import Path

import pytest
from pptx import Presentation
from pptx.enum.chart import XL_CHART_TYPE
from pptx.util import Inches

from miniworkbuddy.render import RenderError, normalize_theme, render_pptx
from miniworkbuddy.skills.loader import SkillRegistry

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().parent / "fixtures"
SKILL_IDS = ["business-blue", "academic-ink", "tech-night", "minimal-ink", "vibrant-orange"]
EMU_TOLERANCE = 20000  # ~0.02 in: generous tolerance for rounding in shape geometry


@pytest.fixture(scope="module")
def registry() -> SkillRegistry:
    return SkillRegistry(ROOT / "skills")


def load_deck(name: str = "deck_sample.json") -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def shape_text(shape) -> str:
    """Collect visible text from a shape (text frame and/or table cells)."""
    chunks: list[str] = []
    if getattr(shape, "has_text_frame", False):
        chunks.append(shape.text_frame.text)
    if getattr(shape, "has_table", False):
        for row in shape.table.rows:
            for cell in row.cells:
                chunks.append(cell.text)
    return "\n".join(chunks)


def slide_text(slide) -> str:
    return "\n".join(shape_text(shape) for shape in slide.shapes)


def charts_of(prs: Presentation) -> list:
    return [
        shape.chart
        for slide in prs.slides
        for shape in slide.shapes
        if getattr(shape, "has_chart", False)
    ]


def tables_of(prs: Presentation) -> list:
    return [
        shape.table
        for slide in prs.slides
        for shape in slide.shapes
        if getattr(shape, "has_table", False)
    ]


def chart_xml_parts(path: Path) -> dict[str, str]:
    """Return ``{"ppt/charts/chartN.xml": xml}`` for every chart part in the package."""
    parts: dict[str, str] = {}
    with zipfile.ZipFile(path) as archive:
        for name in sorted(archive.namelist()):
            if re.fullmatch(r"ppt/charts/chart\d+\.xml", name):
                parts[name] = archive.read(name).decode("utf-8")
    return parts


def series_names(xml: str) -> list[str]:
    names: list[str] = []
    for block in re.findall(r"<c:ser>(.*?)</c:ser>", xml, flags=re.S):
        match = re.search(r"<c:tx>.*?<c:v>([^<]*)</c:v>", block, flags=re.S)
        names.append(match.group(1) if match else "")
    return names


def assert_shapes_inside(prs: Presentation) -> None:
    """Every shape must stay inside the 16:9 page (no negative or overflowing boxes)."""
    width, height = prs.slide_width, prs.slide_height
    for index, slide in enumerate(prs.slides, start=1):
        for shape in slide.shapes:
            if None in (shape.left, shape.top, shape.width, shape.height):
                continue
            right = shape.left + shape.width
            bottom = shape.top + shape.height
            assert shape.width >= 0 and shape.height >= 0, f"第 {index} 页 {shape.name}: 负尺寸"
            assert shape.left >= -EMU_TOLERANCE, f"第 {index} 页 {shape.name}: left={shape.left}"
            assert shape.top >= -EMU_TOLERANCE, f"第 {index} 页 {shape.name}: top={shape.top}"
            assert right <= width + EMU_TOLERANCE, f"第 {index} 页 {shape.name}: right={right} > {width}"
            assert bottom <= height + EMU_TOLERANCE, f"第 {index} 页 {shape.name}: bottom={bottom} > {height}"


@pytest.mark.parametrize("skill_id", SKILL_IDS)
def test_sample_deck_all_themes(registry: SkillRegistry, tmp_path: Path, skill_id: str) -> None:
    skill = registry.get(skill_id)
    assert skill is not None
    theme = skill.theme
    out = tmp_path / skill_id / "deck.pptx"

    started = time.perf_counter()
    result = render_pptx(load_deck(), theme, out)
    elapsed = time.perf_counter() - started

    # Return value and file basics.
    assert out.exists()
    assert out.stat().st_size > 5 * 1024
    assert result == {"slides": 10, "bytes": out.stat().st_size, "warnings": []}
    assert elapsed < 2.0, f"10 页渲染耗时 {elapsed:.2f}s，超过 2s 目标"
    # The renderer must not write anything besides the requested .pptx.
    assert [path.name for path in out.parent.iterdir()] == ["deck.pptx"]

    prs = Presentation(str(out))
    assert len(prs.slides) == 10
    assert prs.slide_width == Inches(13.333)
    assert prs.slide_height == Inches(7.5)

    texts = [slide_text(slide) for slide in prs.slides]
    assert all(text.strip() for text in texts), "每页都应有可见文本"
    assert "新能源汽车下乡调研报告" in texts[0]
    assert "新能源" in texts[0]
    assert "目录" in texts[1]
    assert "调研背景与样本" in texts[2]
    assert "有效问卷" in texts[7]
    assert "王师傅" in texts[8]
    assert "谢谢聆听" in texts[-1]

    # Notes are populated on every slide from deck data.
    for slide in prs.slides:
        assert slide.notes_slide.notes_text_frame.text.strip()
    assert "开场用一句话点题" in prs.slides[0].notes_slide.notes_text_frame.text
    assert "总结三点" in prs.slides[9].notes_slide.notes_text_frame.text

    # Cover typography comes from the skill theme and carries CJK (a:ea) font hints.
    title_fonts = {
        run.font.name
        for shape in prs.slides[0].shapes
        if getattr(shape, "has_text_frame", False)
        for paragraph in shape.text_frame.paragraphs
        for run in paragraph.runs
    }
    assert theme["fonts"]["title"] in title_fonts
    with zipfile.ZipFile(out) as archive:
        slide1_xml = archive.read("ppt/slides/slide1.xml").decode("utf-8")
    assert "<a:ea" in slide1_xml
    assert f'typeface="{theme["fonts"]["title"]}"' in slide1_xml

    # Native chart on slide 6 (index 5) and native table on slide 7 (index 6).
    charts = charts_of(prs)
    assert len(charts) == 1
    chart = charts[0]
    assert chart.chart_type == XL_CHART_TYPE.COLUMN_CLUSTERED
    series = chart.plots[0].series
    assert [item.name for item in series] == ["愿意购买", "持观望态度"]
    assert [tuple(round(value, 6) for value in item.values) for item in series] == [
        (34.0, 41.0, 52.0, 61.0),
        (46.0, 43.0, 35.0, 28.0),
    ]
    assert any(getattr(shape, "has_chart", False) for shape in prs.slides[5].shapes)

    tables = tables_of(prs)
    assert len(tables) == 1
    table = tables[0]
    assert len(table.columns) == 4
    assert len(table.rows) == 7
    assert [table.cell(0, col).text for col in range(4)] == ["顾虑因素", "具体表现", "提及率", "较去年变化"]
    assert table.cell(1, 0).text == "购车价格"
    assert table.cell(1, 1).text == "补贴退坡后落地价偏高"
    assert table.cell(6, 0).text == "信息信任"
    assert any(getattr(shape, "has_table", False) for shape in prs.slides[6].shapes)

    assert_shapes_inside(prs)


def test_chart_types_and_series(registry: SkillRegistry, tmp_path: Path) -> None:
    """bar/line/pie decks produce native charts with the exact series from the deck."""
    skill = registry.get("business-blue")
    assert skill is not None
    out = tmp_path / "charts.pptx"
    result = render_pptx(load_deck("deck_charts.json"), skill.theme, out)
    assert result["slides"] == 3
    assert result["warnings"] == []

    parts = chart_xml_parts(out)
    assert len(parts) == 3
    tag_by_part: dict[str, str] = {}
    for name, xml in parts.items():
        found = [tag for tag in ("barChart", "lineChart", "pieChart") if f"<c:{tag}" in xml]
        assert len(found) == 1, f"{name} 应只包含一种图表"
        tag_by_part[name] = found[0]
    assert sorted(tag_by_part.values()) == ["barChart", "lineChart", "pieChart"]
    xml_by_tag = {tag: parts[name] for name, tag in tag_by_part.items()}
    assert series_names(xml_by_tag["barChart"]) == ["2025 年", "2026 年"]
    assert series_names(xml_by_tag["lineChart"]) == ["渗透率", "目标线"]
    assert series_names(xml_by_tag["pieChart"]) == ["占比"]

    prs = Presentation(str(out))
    assert len(prs.slides) == 3
    charts = charts_of(prs)
    assert len(charts) == 3
    bar, line, pie = charts
    assert bar.chart_type == XL_CHART_TYPE.COLUMN_CLUSTERED
    assert line.chart_type == XL_CHART_TYPE.LINE_MARKERS
    assert pie.chart_type == XL_CHART_TYPE.PIE

    bar_values = {item.name: tuple(round(value, 6) for value in item.values) for item in bar.plots[0].series}
    assert bar_values == {
        "2025 年": (1200.0, 1500.0, 1800.0, 2100.0),
        "2026 年": (1400.0, 1900.0, 2300.0, 2700.0),
    }
    line_values = {item.name: tuple(round(value, 6) for value in item.values) for item in line.plots[0].series}
    assert line_values == {
        "渗透率": (36.5, 38.2, 41.0, 43.6, 46.1, 48.7),
        "目标线": (40.0,) * 6,
    }
    pie_values = {item.name: tuple(round(value, 6) for value in item.values) for item in pie.plots[0].series}
    assert pie_values == {"占比": (58.0, 22.0, 11.0, 9.0)}

    assert "分季度销量对比" in slide_text(prs.slides[0])
    assert "行业公开数据整理" in slide_text(prs.slides[0])
    assert "月度渗透率走势" in slide_text(prs.slides[1])
    assert "车型结构占比" in slide_text(prs.slides[2])
    assert "纯电车型占比接近六成" in slide_text(prs.slides[2])
    assert_shapes_inside(prs)


def test_empty_deck_renders_placeholder(registry: SkillRegistry, tmp_path: Path) -> None:
    skill = registry.get("business-blue")
    assert skill is not None
    out = tmp_path / "empty.pptx"
    result = render_pptx({}, skill.theme, out)
    assert result["slides"] == 1
    assert result["bytes"] == out.stat().st_size
    assert any("占位页" in warning for warning in result["warnings"])
    assert any("标题为空" in warning for warning in result["warnings"])
    prs = Presentation(str(out))
    assert len(prs.slides) == 1
    text = slide_text(prs.slides[0])
    assert "未命名演示文稿" in text
    assert "当前 deck 未包含任何页面内容" in text
    assert "01 / 01" in text
    assert_shapes_inside(prs)


def test_empty_slides_list(registry: SkillRegistry, tmp_path: Path) -> None:
    skill = registry.get("business-blue")
    assert skill is not None
    out = tmp_path / "empty_slides.pptx"
    result = render_pptx({"title": "空演示", "slides": []}, skill.theme, out)
    assert result["slides"] == 1
    assert any("占位页" in warning for warning in result["warnings"])
    text = slide_text(Presentation(str(out)).slides[0])
    assert "空演示" in text


def test_unknown_layout_falls_back_to_bullets(registry: SkillRegistry, tmp_path: Path) -> None:
    skill = registry.get("business-blue")
    assert skill is not None
    deck = {"title": "回退", "slides": [{"layout": "mystery", "title": "神秘页", "bullets": ["甲", "乙"]}]}
    out = tmp_path / "unknown.pptx"
    result = render_pptx(deck, skill.theme, out)
    assert result["slides"] == 1
    assert any("未知布局" in warning and "mystery" in warning for warning in result["warnings"])
    text = slide_text(Presentation(str(out)).slides[0])
    assert "神秘页" in text
    assert "甲" in text and "乙" in text


def test_long_text_is_truncated_with_warnings(registry: SkillRegistry, tmp_path: Path) -> None:
    skill = registry.get("business-blue")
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
    out = tmp_path / "long.pptx"
    result = render_pptx(deck, skill.theme, out)
    warnings = result["warnings"]
    assert any("标题过长" in warning for warning in warnings)
    assert any("副标题过长" in warning for warning in warnings)
    assert any("要点超过 6 条" in warning for warning in warnings)
    assert any("已截断为 80 字以内" in warning for warning in warnings)

    prs = Presentation(str(out))
    text = slide_text(prs.slides[0])
    assert "要点0" in text and "要点5" in text
    assert "要点6" not in text
    assert "…" in text  # title / bullet elision marker
    assert len(text) < 1500
    assert_shapes_inside(prs)


def test_chart_mismatch_and_pie_multiseries(registry: SkillRegistry, tmp_path: Path) -> None:
    skill = registry.get("tech-night")
    assert skill is not None
    deck = {
        "title": "图表容错",
        "slides": [
            {
                "layout": "chart",
                "title": "错位",
                "chart": {
                    "type": "bar",
                    "categories": ["A", "B", "C"],
                    "series": [
                        {"name": "短", "values": [1, 2]},
                        {"name": "长", "values": [3, 4, 5, 6, 7]},
                    ],
                },
            },
            {
                "layout": "chart",
                "title": "饼",
                "chart": {
                    "type": "pie",
                    "categories": ["甲", "乙"],
                    "series": [
                        {"name": "第一", "values": [1, 3]},
                        {"name": "第二", "values": [9, 9]},
                    ],
                },
            },
            {
                "layout": "chart",
                "title": "未知",
                "chart": {"type": "unknown", "categories": ["A"], "series": [{"name": "s", "values": [1]}]},
            },
        ],
    }
    out = tmp_path / "mismatch.pptx"
    result = render_pptx(deck, skill.theme, out)
    assert result["slides"] == 3
    warnings = result["warnings"]
    assert any("数据点不足" in warning for warning in warnings)
    assert any("数据点多余分类数" in warning for warning in warnings)
    assert any("饼图仅展示第一组系列" in warning for warning in warnings)
    assert any("不支持的图表类型" in warning for warning in warnings)

    prs = Presentation(str(out))
    charts = charts_of(prs)
    assert len(charts) == 3
    bar, pie, fallback = charts
    bar_values = {item.name: tuple(round(value, 6) for value in item.values) for item in bar.plots[0].series}
    assert bar_values == {"短": (1.0, 2.0, 0.0), "长": (3.0, 4.0, 5.0)}
    assert [item.name for item in pie.plots[0].series] == ["第一"]
    assert tuple(round(value, 6) for value in pie.plots[0].series[0].values) == (1.0, 3.0)
    assert fallback.chart_type == XL_CHART_TYPE.COLUMN_CLUSTERED
    assert_shapes_inside(prs)


def test_table_limits_are_truncated(registry: SkillRegistry, tmp_path: Path) -> None:
    skill = registry.get("minimal-ink")
    assert skill is not None
    deck = {
        "title": "大表",
        "slides": [
            {
                "layout": "table",
                "title": "大表",
                "table": {
                    "headers": [f"H{index}" for index in range(1, 9)],
                    "rows": [[f"c{row}_{col}" for col in range(8)] for row in range(12)],
                },
            }
        ],
    }
    out = tmp_path / "bigtable.pptx"
    result = render_pptx(deck, skill.theme, out)
    warnings = result["warnings"]
    assert any("超过 6 列" in warning for warning in warnings)
    assert any("超过 8 行" in warning for warning in warnings)

    prs = Presentation(str(out))
    table = tables_of(prs)[0]
    assert len(table.columns) == 6
    assert len(table.rows) == 9  # header row + 8 data rows
    assert table.cell(0, 5).text == "H6"
    assert table.cell(8, 0).text == "c7_0"
    assert_shapes_inside(prs)


def test_many_stats_are_truncated(registry: SkillRegistry, tmp_path: Path) -> None:
    skill = registry.get("vibrant-orange")
    assert skill is not None
    deck = {
        "title": "多数字",
        "slides": [
            {
                "layout": "stats",
                "title": "多数字",
                "stats": [{"value": str(index), "label": f"指标{index}", "note": "备注"} for index in range(1, 7)],
            }
        ],
    }
    out = tmp_path / "manystats.pptx"
    result = render_pptx(deck, skill.theme, out)
    assert any("统计卡片超过 4 个" in warning for warning in result["warnings"])
    text = slide_text(Presentation(str(out)).slides[0])
    assert "指标4" in text
    assert "指标5" not in text


def test_overlong_chart_is_truncated(registry: SkillRegistry, tmp_path: Path) -> None:
    skill = registry.get("academic-ink")
    assert skill is not None
    deck = {
        "title": "多类",
        "slides": [
            {
                "layout": "chart",
                "title": "多类",
                "chart": {
                    "type": "bar",
                    "categories": [f"分类{index}" for index in range(12)],
                    "series": [{"name": f"系列{j}", "values": [j + i for i in range(12)]} for j in range(6)],
                },
            }
        ],
    }
    out = tmp_path / "overlong.pptx"
    result = render_pptx(deck, skill.theme, out)
    warnings = result["warnings"]
    assert any("图表分类超过 8 个" in warning for warning in warnings)
    assert any("图表系列超过 4 组" in warning for warning in warnings)

    prs = Presentation(str(out))
    chart = charts_of(prs)[0]
    assert len(chart.plots[0].series) == 4
    assert len(tuple(chart.plots[0].series[0].values)) == 8
    assert_shapes_inside(prs)


def test_garbage_fields_do_not_crash(registry: SkillRegistry, tmp_path: Path) -> None:
    skill = registry.get("business-blue")
    assert skill is not None
    deck = {
        "title": 123,
        "slides": [
            "bad",
            None,
            {"layout": 42, "title": ["x"], "bullets": "not-a-list"},
            {"layout": "chart", "chart": "oops"},
            {"layout": "table", "table": {"headers": "x", "rows": "y"}},
            {"layout": "stats", "stats": "z"},
            {"layout": "two_col", "left": "x", "right": 5},
            {"layout": "quote"},
        ],
    }
    out = tmp_path / "garbage.pptx"
    result = render_pptx(deck, skill.theme, out)
    assert result["slides"] == 8
    assert len(result["warnings"]) >= 10
    warnings = result["warnings"]
    assert any("页面数据格式无效" in warning for warning in warnings)
    assert any("缺少图表数据" in warning for warning in warnings)
    assert any("缺少统计数据" in warning for warning in warnings)
    assert any("缺少引用内容" in warning for warning in warnings)

    prs = Presentation(str(out))
    assert len(prs.slides) == 8
    assert all(slide_text(slide).strip() for slide in prs.slides)
    assert_shapes_inside(prs)


def test_raw_theme_and_nested_output_directory(registry: SkillRegistry, tmp_path: Path) -> None:
    """A raw skill.json theme (not normalized) works and parent dirs are created."""
    raw_theme = json.loads((ROOT / "skills" / "vibrant-orange" / "skill.json").read_text(encoding="utf-8"))["theme"]
    assert "colors" in raw_theme
    assert raw_theme["motif"] == "blob"

    normalized = normalize_theme(raw_theme)
    assert normalized["colors"]["primary"] == raw_theme["colors"]["primary"]
    assert normalized["fonts"] == raw_theme["fonts"]
    assert normalized["motif"] == raw_theme["motif"]
    assert normalize_theme(normalized) == normalized  # idempotent

    deck = {"title": "原始主题", "slides": [{"layout": "bullets", "title": "原始主题", "bullets": ["一", "二"]}]}
    out = tmp_path / "nested" / "deeper" / "deck.pptx"
    result = render_pptx(deck, raw_theme, out)
    assert result["slides"] == 1
    assert result["warnings"] == []
    assert out.exists()
    assert out.stat().st_size > 5 * 1024
    assert "原始主题" in slide_text(Presentation(str(out)).slides[0])


def test_render_error_for_invalid_output_path(registry: SkillRegistry, tmp_path: Path) -> None:
    skill = registry.get("business-blue")
    assert skill is not None
    deck = load_deck()
    with pytest.raises(RenderError):
        render_pptx(deck, skill.theme, tmp_path)  # a directory cannot be written as a file
    with pytest.raises(RenderError):
        render_pptx(deck, skill.theme, str(tmp_path / "bad\x00name.pptx"))
