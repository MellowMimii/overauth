#!/usr/bin/env python3
"""Summarize the V5 archive from separate, content-bound review records."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from evaluate_manuals import evaluate
from manuals import OP, RUNS, save
from review_binding import LABELS


def main():
    result, verdicts = evaluate("v5")
    save(OP / "production_iteration_v5_evaluation.json", result)
    save(OP / "production_iteration_v5_reviews.json", verdicts)
    labels = {"production_graph": "原图谱（含引文）",
              "production_graph_plus_sources": "原图谱加相邻原文"}
    report = [
        "# OpenProject V5 存档问答重评",
        "",
        "旧脚本给所有回答统一写入了完整标签。原满分结论已撤回，旧输出保存在 superseded 目录。",
        "下表仅统计独立会话的逐题评审记录。每次统计都检查问题、材料、答案、判分口径和引用来源是否匹配。",
        "GLM-5.3 在独立会话中盲评，模型原判保存在 blind_metrics。下表包含后续助手复核的改判，复核时可见组别。",
        "",
        "| 原输入条件 | 轮次 | 完整 | 部分 | 遗漏 | 相反 |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for condition, scores in result["answer_metrics"].items():
        for run in RUNS:
            cells = [labels[condition], run, *(str(scores[run][label]) for label in LABELS)]
            report.append("| " + " | ".join(cells) + " |")
    report.extend(["", "## 复核改判", ""])
    for key, correction in result["adjudications"].items():
        row = verdicts[key]
        report.append(f"- {key} 由{row['blind_review']['grade']}改为{row['grade']}。{correction['reason']}")
    report.extend([
        "", f"这 {len(verdicts)} 份回答重复使用 {result['sample_count']} 道固定题目。两组都带有原文引文。",
        "", "[逐题重评](production_iteration_v5_reviews.json) · [原始回答](production_iteration_v5_results.json) · "
        "[评审调用记录](../manual-comparison/v5_blind_reviews.json) · [新对照](../manual-comparison/README.md)",
    ])
    (OP / "production_iteration_v5_evaluation.md").write_text("\n".join(report)+"\n", encoding="utf-8")
    print(result["answer_metrics"])


if __name__ == "__main__":
    main()
