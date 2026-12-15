"""Deterministically (re)generate the built-in sample data under ``data/samples``.

Usage::

    python scripts/gen_samples.py

The script only needs the standard library plus ``openpyxl``.  It is kept in
the repository so the demo datasets are reproducible, but the generated files
are committed — you never need to run it to use MiniWorkBuddy.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "data" / "samples"

# ---------------------------------------------------------------------------
# 1) 新能源汽车销量_2026Q3.csv  (6 brands x 3 months x 4 regions = 72 rows)
# ---------------------------------------------------------------------------
BRANDS = {
    # brand: (september total units, yoy %, avg price, [华东, 华南, 华北, 西南] shares)
    "比亚迪": (31500, 18.0, 18.6, [0.36, 0.25, 0.21, 0.18]),
    "特斯拉": (15600, -5.5, 26.8, [0.44, 0.26, 0.20, 0.10]),
    "理想": (12800, 42.0, 34.2, [0.36, 0.24, 0.24, 0.16]),
    "蔚来": (9400, 27.0, 38.5, [0.42, 0.26, 0.20, 0.12]),
    "小鹏": (11200, 58.0, 23.4, [0.38, 0.25, 0.21, 0.16]),
    "吉利银河": (8600, 35.0, 14.8, [0.34, 0.25, 0.22, 0.19]),
}
REGIONS = ["华东", "华南", "华北", "西南"]
MONTHS = ["2026-07", "2026-08", "2026-09"]
# Month factors relative to September (July is weakest, August rebounds)
MONTH_FACTOR = {"2026-07": 0.86, "2026-08": 0.94, "2026-09": 1.0}
# Small deterministic per-(brand, month) wobble so the trend is not perfectly linear
MONTH_WOBBLE = {
    ("比亚迪", "2026-07"): 0.98, ("比亚迪", "2026-08"): 1.01,
    ("特斯拉", "2026-07"): 1.02, ("特斯拉", "2026-08"): 0.99,
    ("理想", "2026-07"): 0.97, ("理想", "2026-08"): 1.02,
    ("蔚来", "2026-07"): 0.99, ("蔚来", "2026-08"): 1.01,
    ("小鹏", "2026-07"): 0.95, ("小鹏", "2026-08"): 1.03,
    ("吉利银河", "2026-07"): 0.96, ("吉利银河", "2026-08"): 1.02,
}
# Region-level demand skew (per-brand share x region multiplier)
REGION_MULT = {"华东": 1.0, "华南": 0.98, "华北": 0.97, "西南": 1.05}


def build_sales_rows() -> list[list]:
    rows: list[list] = []
    for month in MONTHS:
        for brand, (sep_units, yoy, price, shares) in BRANDS.items():
            total = sep_units * MONTH_FACTOR[month] * MONTH_WOBBLE.get((brand, month), 1.0)
            # July growth is a bit lower than September for every brand
            yoy_factor = 0.82 if month == "2026-07" else (0.92 if month == "2026-08" else 1.0)
            for region, share in zip(REGIONS, shares, strict=True):
                units = round(total * share * REGION_MULT[region])
                rows.append(
                    [
                        month,
                        brand,
                        region,
                        units,
                        round(yoy * yoy_factor, 1),
                        price,
                    ]
                )
    return rows


def write_sales_csv() -> None:
    path = SAMPLES / "新能源汽车销量_2026Q3.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["月份", "品牌", "地区", "销量(辆)", "同比增长(%)", "均价(万元)"])
        writer.writerows(build_sales_rows())


# ---------------------------------------------------------------------------
# 2) 大学生AI工具使用调研.xlsx  (5 worksheets)
# ---------------------------------------------------------------------------
def write_survey_xlsx() -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="1D4ED8")
    center = Alignment(horizontal="center", vertical="center")

    def add_sheet(ws, headers: list[str], rows: list[list], widths: list[int]) -> None:
        ws.append(headers)
        for col_idx, width in enumerate(widths, start=1):
            ws.column_dimensions[chr(64 + col_idx)].width = width
        for cell in ws[1]:
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = center
        for row in rows:
            ws.append(row)
        ws.freeze_panes = "A2"

    ws = wb.active
    ws.title = "样本概览"
    add_sheet(
        ws,
        ["指标", "数值", "说明"],
        [
            ["发放问卷(份)", 500, "2026 年 9 月，覆盖 3 个校区"],
            ["有效问卷(份)", 452, "有效率 90.4%"],
            ["平均年龄(岁)", 20.3, "大一至研二"],
            ["每周使用 AI 工具(小时)", 6.8, "自报均值"],
            ["满意度(5 分制)", 3.9, "1=很不满意，5=非常满意"],
            ["愿意继续使用比例", "86%", "选择「会继续使用」或「大概率使用」"],
        ],
        [26, 14, 40],
    )

    ws = wb.create_sheet("使用情况")
    add_sheet(
        ws,
        ["工具", "使用率(%)", "每周使用时长(小时)", "主要用途"],
        [
            ["ChatGPT", 68, 2.9, "写作润色、资料整理"],
            ["豆包", 61, 2.2, "日常问答、口语练习"],
            ["DeepSeek", 57, 2.6, "代码调试、数学推导"],
            ["Kimi", 44, 1.7, "长文档阅读"],
            ["文心一言", 29, 1.1, "作业辅导"],
            ["通义千问", 26, 0.9, "翻译、摘要"],
        ],
        [18, 14, 22, 34],
    )

    ws = wb.create_sheet("频次分布")
    add_sheet(
        ws,
        ["使用频率", "人数", "占比(%)"],
        [
            ["每天多次", 99, 22],
            ["每天一次", 140, 31],
            ["每周几次", 158, 35],
            ["偶尔使用", 55, 12],
        ],
        [16, 12, 12],
    )

    ws = wb.create_sheet("分专业差异")
    add_sheet(
        ws,
        ["专业类别", "人数", "周使用时长(小时)", "用于编程/解题比例(%)", "满意度(5 分制)"],
        [
            ["工科", 168, 8.4, 72, 4.1],
            ["理科", 124, 7.1, 64, 3.9],
            ["文科", 160, 4.9, 18, 3.6],
        ],
        [14, 10, 20, 26, 18],
    )

    ws = wb.create_sheet("问题与期待")
    add_sheet(
        ws,
        ["类别", "选项", "选择比例(%)"],
        [
            ["主要困扰", "信息不准确/幻觉", 63],
            ["主要困扰", "过度依赖、独立思考变少", 48],
            ["主要困扰", "隐私与数据安全", 37],
            ["主要困扰", "学校缺少使用指导", 41],
            ["最期待功能", "写作与润色辅助", 58],
            ["最期待功能", "代码调试与讲解", 46],
            ["最期待功能", "文献检索与总结", 42],
            ["最期待功能", "个性化学习规划", 39],
        ],
        [14, 30, 16],
    )

    wb.save(SAMPLES / "大学生AI工具使用调研.xlsx")


# ---------------------------------------------------------------------------
# 3) AI辅助学习_调研笔记.md
# ---------------------------------------------------------------------------
NOTES_MD = """# AI 辅助学习调研笔记

> 调研时间：2026 年 9 月 ｜ 方式：问卷（452 份有效）+ 12 场半结构化访谈 + 课堂观察
> 说明：本笔记为定性补充材料，数字口径以《大学生AI工具使用调研.xlsx》为准。

## 一、调研背景

生成式 AI 工具在校园里的使用已经从「尝鲜」变成「日常」。但用得多的同学，不等于学得好的同学。
本次调研想回答三个问题：

1. 大学生到底在什么场景下用 AI？
2. 哪些用法真正提高了学习效果，哪些只是「看起来很努力」？
3. 学校、老师和学生自己可以做什么？

## 二、主要发现

1. **高频但分层明显。** 88% 的同学每周至少用几次 AI，但周使用时长与专业强相关：工科 8.4 小时、理科 7.1 小时、文科 4.9 小时。
2. **「代写」与「陪练」是两种完全不同的用法。** 把 AI 当答案机器的人，作业完成快了，但一周后小测正确率平均低 14 个百分点；把 AI 当陪练（先自己写、再让 AI 挑错）的同学，迁移题正确率高出 21 个百分点。
3. **信任赤字普遍存在。** 63% 的同学遇到过明显错误；遇到分歧时，只有 27% 会去查教材或原始文献核对。
4. **最缺的不是工具，而是方法。** 只有 18% 的同学接受过任何形式的 AI 使用指导；41% 认为「学校缺少使用指导」是主要困扰。
5. **好的用法有共同结构：先想后问、追问验证、最后复述。** 访谈中学习效果最好的同学，普遍会要求 AI 解释思路而不是直接给答案。

## 三、典型访谈摘录

> 「我一般先自己写一版，再让它当挑错老师。它挑得对不对我再判断一遍，这个来回比直接抄答案有用多了。」—— 工科大三，李同学

> 「有一次它给我编了一篇不存在的参考文献，我照着查了半天才发现。从那以后凡是要交的东西我都自己核一遍。」—— 文科大二，王同学

> 「不是不想用好，是不知道怎么问。第一次用的时候，我问它『帮我写篇论文』，结果根本不能用。」—— 理科大一，陈同学

## 四、风险与隐忧

- **过度依赖：** 48% 的同学承认「离开 AI 后有点写不动」。
- **隐私：** 37% 的同学会在对话里粘贴含个人或他人信息的内容，风险意识不足。
- **信息茧房：** 部分同学只问「结论」不问「过程」，导致错误难以被发现。

## 五、建议

1. **课程层面：** 把「如何向 AI 提问」「如何验证 AI 输出」纳入新生入学教育或写作课，每学期 1-2 次工作坊。
2. **作业设计层面：** 增加过程性评价（草稿、提问记录、修改说明），减少纯结果导向的作业。
3. **学生层面：** 推广「三遍法」——第一遍自己想、第二遍让 AI 批、第三遍合上资料复述。
4. **工具层面：** 提供校园内的工具清单与使用边界说明，明确哪些场景允许使用、哪些禁止。

## 六、数据口径说明

- 问卷发放 500 份，回收有效 452 份（有效率 90.4%）。
- 使用率 = 选择「每周至少使用一次」的人数 / 有效样本数。
- 满意度为 5 分制自评均值，保留一位小数。
- 访谈对象以「专业 + 年级 + 姓氏」匿名标注。
"""


def write_notes_md() -> None:
    (SAMPLES / "AI辅助学习_调研笔记.md").write_text(NOTES_MD, encoding="utf-8")


# ---------------------------------------------------------------------------
# 4) manifest.json
# ---------------------------------------------------------------------------
MANIFEST = {
    "samples": [
        {
            "id": "ev_sales_q3",
            "name": "2026Q3 新能源汽车销量明细",
            "kind": "csv",
            "file": "新能源汽车销量_2026Q3.csv",
            "rows": 72,
            "description": "6 个品牌 × 华东/华南/华北/西南 4 个区域 × 2026 年 7-9 月，共 72 行；含销量(辆)、同比增长(%)、均价(万元)。",
            "suggested_skill": "business-blue",
            "suggested_prompt": "帮我做一份 2026 年第三季度新能源汽车市场分析汇报，10 页左右，用商务风。",
        },
        {
            "id": "ai_survey",
            "name": "大学生 AI 工具使用调研数据",
            "kind": "xlsx",
            "file": "大学生AI工具使用调研.xlsx",
            "rows": 0,
            "description": "452 份有效问卷，5 个工作表：样本概览、使用情况、频次分布、分专业差异、问题与期待。",
            "suggested_skill": "academic-ink",
            "suggested_prompt": "帮我做一份大学生 AI 工具使用调研的课程答辩 PPT，12 页，学术风格。",
        },
        {
            "id": "ai_notes",
            "name": "AI 辅助学习调研笔记",
            "kind": "md",
            "file": "AI辅助学习_调研笔记.md",
            "rows": 0,
            "description": "访谈与观察笔记：AI 辅助学习的典型用法、误区、访谈摘录与改进建议。",
            "suggested_skill": "minimal-ink",
            "suggested_prompt": "帮我做一份 8 页的「如何用 AI 高效学习」主题分享，极简风格，观点鲜明。",
        },
    ]
}


def write_manifest() -> None:
    (SAMPLES / "manifest.json").write_text(json.dumps(MANIFEST, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    SAMPLES.mkdir(parents=True, exist_ok=True)
    write_sales_csv()
    write_survey_xlsx()
    write_notes_md()
    write_manifest()
    print("samples generated in", SAMPLES)


if __name__ == "__main__":
    main()
