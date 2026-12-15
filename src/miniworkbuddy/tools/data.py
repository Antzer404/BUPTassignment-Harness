"""Data analysis tool: deterministic tables / chart series / highlights.

The LLM never does arithmetic on raw data: ``analyze_data`` reads a CSV or
XLSX file with pandas, computes summary tables and chart-ready series (capped
to the deck schema limits), and stores the result in ``ctx.state["analysis"]``
for the outline/draft/revise prompts.
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

import pandas as pd

from ..core.context import ToolContext
from ..core.errors import ToolError
from ..core.sandbox import SandboxError, resolve_in
from ..schema import (
    MAX_CHART_CATEGORIES,
    MAX_CHART_SERIES,
    MAX_TABLE_HEADERS,
    MAX_TABLE_ROWS,
)
from .base import ok
from .files import path_kind

DATA_EXTS = {".csv", ".tsv", ".xlsx"}
CELL_MAX = 16
TITLE_MAX = 32
CATEGORY_MAX = 12
SERIES_NAME_MAX = 24
HIGHLIGHT_MAX = 6

PCT_WORDS = ("率", "占比", "百分比", "比例", "份额", "%")
UNIT_RULES: list[tuple[tuple[str, ...], str]] = [
    (PCT_WORDS, "%"),
    (("辆",), "辆"),
    (("元", "金额", "销售额", "收入", "营收", "利润", "费用", "成本"), "元"),
    (("人", "用户", "人数", "人口", "学员", "员工"), "人"),
    (("小时", "时长"), "小时"),
    (("页",), "页"),
    (("天", "日"), "天"),
    (("个", "件", "次", "单", "台", "套", "份"), "个"),
]


def _read_table(path: Path, sheet: str | None) -> tuple[pd.DataFrame, list[str], str | None]:
    """Read CSV/TSV/XLSX into a DataFrame. Returns (df, all_sheet_names, chosen_sheet)."""
    ext = path.suffix.lower()
    if ext == ".xlsx":
        try:
            workbook = pd.ExcelFile(path, engine="openpyxl")
        except Exception as exc:
            raise ToolError(f"无法打开 Excel 文件：{exc}") from exc
        try:
            sheets = [str(s) for s in workbook.sheet_names]
            chosen = str(sheet).strip() if sheet else None
            if chosen and chosen not in sheets:
                raise ToolError(f"工作表不存在：{chosen}（可选：{'、'.join(sheets)}）")
            chosen = chosen or (sheets[0] if sheets else None)
            if not chosen:
                raise ToolError("Excel 文件里没有工作表")
            df = workbook.parse(chosen)
            return df, sheets, chosen
        except ToolError:
            raise
        except Exception as exc:
            raise ToolError(f"读取工作表失败：{exc}") from exc
        finally:
            workbook.close()
    # CSV / TSV: try UTF-8 first, then GB18030 for Windows-exported files.
    last_error: Exception | None = None
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            if ext == ".tsv":
                df = pd.read_csv(path, sep="\t", encoding=encoding)
            else:
                df = pd.read_csv(path, sep=None, engine="python", encoding=encoding)
            return df, [], None
        except UnicodeDecodeError as exc:
            last_error = exc
            continue
        except Exception as exc:
            last_error = exc
            break
    raise ToolError(f"无法解析数据文件（请确认为标准 CSV/XLSX）：{last_error}")


def _clean_frame(df: pd.DataFrame) -> pd.DataFrame:
    """Trim headers/strings, drop empty rows/columns, coerce numeric columns."""
    df = df.dropna(how="all").dropna(axis=1, how="all").copy()
    df.columns = [str(c).strip() or f"列{i + 1}" for i, c in enumerate(df.columns)]
    for col in df.columns:
        if df[col].dtype == object:
            df[col] = df[col].map(lambda v: v.strip() if isinstance(v, str) else v)
            df[col] = df[col].replace({"": None})
    for col in list(df.columns):
        if pd.api.types.is_numeric_dtype(df[col]):
            continue
        series = df[col]
        non_null = series.dropna()
        if non_null.empty:
            continue
        values = non_null
        if any(w in str(col) for w in PCT_WORDS):
            stripped = non_null.map(lambda v: str(v).replace("%", "").replace("％", "").strip())
            values = stripped
        converted = pd.to_numeric(values, errors="coerce")
        valid = int(converted.notna().sum())
        if valid >= max(1, int(math.ceil(len(values) * 0.7))):
            df[col] = pd.to_numeric(series.map(lambda v: str(v).replace("%", "").replace("％", "").strip()) if any(w in str(col) for w in PCT_WORDS) else series, errors="coerce")
    return df.reset_index(drop=True)


def _num(v: Any, digits: int = 2) -> int | float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if math.isnan(f) or math.isinf(f):
        return None
    if abs(f - round(f)) < 1e-9 and abs(f) < 1e15:
        return int(round(f))
    return round(f, digits)


def _fmt_cell(v: Any) -> str | int | float:
    if v is None:
        return "—"
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
            return "—"
        n = _num(v)
        return n if n is not None else "—"
    text = re.sub(r"\s+", " ", str(v)).strip()
    if len(text) > CELL_MAX:
        text = text[: CELL_MAX - 1] + "…"
    return text or "—"


def _short(v: Any, limit: int) -> str:
    text = re.sub(r"\s+", " ", str(v)).strip()
    if len(text) > limit:
        text = text[: limit - 1] + "…"
    return text


def _guess_unit(col: str) -> str:
    name = str(col)
    if any(w in name for w in PCT_WORDS):
        # "率" / "占比" etc. -> percent; but avoid matching e.g. "效率" wrongly? still %.
        return "%"
    for words, unit in UNIT_RULES[1:]:
        if any(w in name for w in words):
            return unit
    return ""


def _is_pct_col(col: str) -> bool:
    return any(w in str(col) for w in PCT_WORDS)


def _table(name: str, headers: list[str], rows: list[list[Any]]) -> dict[str, Any]:
    return {"name": name, "headers": [str(h)[:CELL_MAX] for h in headers], "rows": rows}


def _build_tables(df: pd.DataFrame, columns: list[str], numeric_columns: list[str]) -> dict[str, dict[str, Any]]:
    tables: dict[str, dict[str, Any]] = {}
    headers = columns[:MAX_TABLE_HEADERS]
    rows: list[list[Any]] = []
    for _, row in df.head(MAX_TABLE_ROWS).iterrows():
        rows.append([_fmt_cell(row[c]) for c in headers])
    tables["明细"] = _table("明细", headers, rows)

    if numeric_columns:
        overview_headers = ["指标", "均值", "最大值", "最小值"]
        overview_rows: list[list[Any]] = []
        for col in numeric_columns[:3]:
            series = pd.to_numeric(df[col], errors="coerce").dropna()
            if series.empty:
                continue
            overview_rows.append(
                [
                    _short(col, CELL_MAX),
                    _num(series.mean()),
                    _num(series.max()),
                    _num(series.min()),
                ]
            )
        if overview_rows:
            tables["数值概览"] = _table("数值概览", overview_headers, overview_rows)
    return tables


def _category_column(columns: list[str], numeric_columns: list[str]) -> str | None:
    for col in columns:
        if col not in numeric_columns:
            return col
    return None


def _build_charts(df: pd.DataFrame, columns: list[str], numeric_columns: list[str]) -> list[dict[str, Any]]:
    if not numeric_columns or df.empty:
        return []
    cat_col = _category_column(columns, numeric_columns)
    first_num = numeric_columns[0]
    ordered = df
    if cat_col is None:
        ordered = df.copy()
        ordered["_row"] = [f"第{i + 1}行" for i in range(len(ordered))]
        cat_col = "_row"
    if len(ordered) > MAX_CHART_CATEGORIES:
        ordered = ordered.sort_values(by=first_num, ascending=False, kind="mergesort").head(MAX_CHART_CATEGORIES)
    categories = [_short(v, CATEGORY_MAX) for v in ordered[cat_col].tolist()]
    unit = _guess_unit(first_num)
    charts: list[dict[str, Any]] = []

    def series_for(cols: list[str]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for col in cols[:MAX_CHART_SERIES]:
            values: list[int | float] = []
            for v in ordered[col].tolist():
                n = _num(v)
                values.append(n if n is not None else 0)
            out.append({"name": _short(col, SERIES_NAME_MAX), "values": values})
        return out

    bar_series = series_for(numeric_columns)
    charts.append(
        {
            "type": "bar",
            "title": _short(f"{first_num}对比", TITLE_MAX),
            "unit": unit,
            "categories": categories,
            "series": bar_series,
        }
    )

    pct_col = next((c for c in numeric_columns if _is_pct_col(c)), None)
    if pct_col is not None:
        values = [v for v in bar_series[numeric_columns.index(pct_col)]["values"]] if pct_col in numeric_columns[:MAX_CHART_SERIES] else [
            _num(v) or 0 for v in ordered[pct_col].tolist()
        ]
        if values and all(float(v) >= 0 for v in values) and sum(float(v) for v in values) > 0:
            charts.append(
                {
                    "type": "pie",
                    "title": _short(f"{pct_col}分布", TITLE_MAX),
                    "unit": _guess_unit(pct_col),
                    "categories": categories,
                    "series": [{"name": _short(pct_col, SERIES_NAME_MAX), "values": values}],
                }
            )
    elif len(numeric_columns) >= 2:
        trend_cols = numeric_columns[1 : 1 + MAX_CHART_SERIES - 1]
        charts.append(
            {
                "type": "line",
                "title": _short(f"{trend_cols[0]}趋势", TITLE_MAX),
                "unit": _guess_unit(trend_cols[0]),
                "categories": categories,
                "series": series_for(trend_cols),
            }
        )
    return charts


def _build_highlights(
    df: pd.DataFrame,
    columns: list[str],
    numeric_columns: list[str],
    cat_col: str | None,
    unit: str,
) -> list[str]:
    highlights: list[str] = []
    rows = len(df)
    highlights.append(f"共 {rows} 行数据、{len(columns)} 个字段：{'、'.join(columns[:6])}")
    if not numeric_columns:
        return highlights[:HIGHLIGHT_MAX]
    num = numeric_columns[0]
    series = pd.to_numeric(df[num], errors="coerce").dropna()
    if not series.empty:
        highlights.append(
            f"{num}：均值 {_num(series.mean())}{unit}，最高 {_num(series.max())}{unit}，最低 {_num(series.min())}{unit}"
        )
        if cat_col is not None:
            idx = series.idxmax()
            try:
                cat = _short(df.loc[idx, cat_col], 14)
                highlights.append(f"{num}最高的是「{cat}」，为 {_num(series.max())}{unit}")
            except Exception:  # pragma: no cover - defensive
                pass
    pct_col = next((c for c in numeric_columns if _is_pct_col(c)), None)
    if pct_col is not None and cat_col is not None:
        pseries = pd.to_numeric(df[pct_col], errors="coerce").dropna()
        if not pseries.empty:
            idx = pseries.idxmax()
            try:
                highlights.append(f"{pct_col}最高的是「{_short(df.loc[idx, cat_col], 14)}」，为 {_num(pseries.max())}%")
            except Exception:  # pragma: no cover - defensive
                pass
    if len(numeric_columns) > 1:
        highlights.append(f"数值字段共 {len(numeric_columns)} 个：{'、'.join(numeric_columns[:6])}")
    return highlights[:HIGHLIGHT_MAX]


async def analyze_data(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    raw = str(args.get("path") or "").strip()
    if not raw:
        raise ToolError("analyze_data 需要 path 参数")
    try:
        rel, path = resolve_in(ctx.session_dir, raw, allow=("inputs", "outputs"), default_dir="inputs")
    except SandboxError as exc:
        raise ToolError(str(exc)) from exc
    if not path.is_file():
        raise ToolError(f"文件不存在：{rel}", retryable=True)
    if path.suffix.lower() not in DATA_EXTS:
        raise ToolError(f"analyze_data 只支持 CSV/TSV/XLSX 文件（当前：{path_kind(path.name)}）；文本请用 read_file")
    sheet = args.get("sheet")
    df, all_sheets, chosen_sheet = _read_table(path, sheet if isinstance(sheet, str) else None)
    df = _clean_frame(df)
    if df.empty or len(df.columns) == 0:
        raise ToolError(f"数据文件没有可用数据：{rel}")
    columns = [str(c) for c in df.columns]
    numeric_columns = [c for c in columns if pd.api.types.is_numeric_dtype(df[c])]
    cat_col = _category_column(columns, numeric_columns)
    tables = _build_tables(df, columns, numeric_columns)
    charts = _build_charts(df, columns, numeric_columns)
    first_unit = _guess_unit(numeric_columns[0]) if numeric_columns else ""
    highlights = _build_highlights(df, columns, numeric_columns, cat_col, first_unit)
    analysis: dict[str, Any] = {
        "file": rel,
        "kind": path_kind(path.name),
        "size": path.stat().st_size,
        "rows": int(len(df)),
        "columns": columns,
        "numeric_columns": numeric_columns,
        "highlights": highlights,
        "tables": tables,
        "charts": charts,
    }
    ctx.state["analysis"] = analysis
    data = {
        "file": rel,
        "rows": analysis["rows"],
        "columns": columns,
        "numeric_columns": numeric_columns,
        "sheets": all_sheets,
        "sheet": chosen_sheet,
        "tables": list(tables),
        "charts": [
            {"type": c["type"], "title": c["title"], "unit": c["unit"], "points": len(c["categories"]), "series": [s["name"] for s in c["series"]]}
            for c in charts
        ],
        "highlights": highlights,
    }
    summary = (
        f"已分析 {rel}：{analysis['rows']} 行 × {len(columns)} 列，识别 {len(numeric_columns)} 个数值字段，"
        f"生成 {len(tables)} 张表、{len(charts)} 组图表数据"
    )
    return ok(summary, data)
