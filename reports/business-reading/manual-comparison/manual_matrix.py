"""Render a per-case view of the saved manual comparison scores."""
import json
from pathlib import Path

BASE = Path(__file__).resolve().parent
PROJECTS = {
    "openproject": ("OpenProject 17.9", BASE.parent / "openproject-17.9.11"),
    "odoo": ("Odoo 18", BASE.parent / "odoo-18"),
}
CONDITIONS = (("manual", "直接读手册"), ("rules", "规则摘要"),
              ("quoted", "规则摘要加引文"))
RUNS = ("run_1", "run_2", "run_3")


def render():
    out = ["# 逐题结果", "", "每个场景在每个条件下独立作答三次。`完×2 部×1` 表示三轮中两轮完整、一轮部分。评分定义见同目录的 README。", ""]
    for name, (title, project) in PROJECTS.items():
        reference = json.loads((project / "reference.json").read_text(encoding="utf-8"))
        verdicts = json.loads((BASE / f"{name}_reviews.json").read_text(encoding="utf-8"))
        out.extend([f"## {title}", "", "| 题号 | 场景 | 直接读手册 | 规则摘要 | 规则摘要加引文 |",
                    "|---|---|---:|---:|---:|"])
        for case in reference["cases"]:
            cells = []
            for condition, _label in CONDITIONS:
                counts = {}
                for run in RUNS:
                    grade = verdicts[f"{condition}/{run}/{case['id']}"]["grade"]
                    counts[grade] = counts.get(grade, 0) + 1
                order = ("完整", "部分", "遗漏", "相反")
                cells.append(" ".join(f"{grade[:1]}×{counts[grade]}" for grade in order
                                      if counts.get(grade)))
            scenario = case["scenario"].replace("|", "\\|")
            out.append(f"| {case['id']} | {scenario} | {cells[0]} | {cells[1]} | {cells[2]} |")
        out.append("")
    (BASE / "逐题结果.md").write_text("\n".join(out), encoding="utf-8")


if __name__ == "__main__":
    render()
