#!/usr/bin/env python3
"""Validate and summarize the revised Root/Worker business-model benchmark."""
from __future__ import annotations

import importlib.util
import json
import sys
from collections import Counter
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(WORKSPACE / "src"))

from review_binding import blanks, checked
import revised_pipeline_runner as runner

OUT = Path(__file__).parent
RESULTS = json.loads((OUT / "revised_pipeline_results.json").read_text(encoding="utf-8"))
REFERENCE = json.loads((OUT / "reference.json").read_text(encoding="utf-8"))
HISTORICAL = json.loads((OUT / "ablation_evaluation.json").read_text(encoding="utf-8"))
REVIEW_PATH = OUT / "revised_pipeline_reviews.json"
EVALUATION_PATH = OUT / "revised_pipeline_evaluation.json"
REPORT_PATH = OUT / "revised_pipeline_evaluation.md"

# These are blinded manual ratings against reference.json. The evaluator sees
# answers only after model calls have completed; no answers are fed to the model.
GRADES = {
    "P01": ("完整", "回答了父项与子项的 Work 层级合计，并覆盖父子均参与。"),
    "P02": ("相反", "进度跟踪手册第 168 行明确说，被排除状态的工单在父级 Work、Remaining work 和 % Complete 三项总计中均被排除；回答称材料未说明该效果，与原文明确规则冲突。"),
    "P03": ("相反", "手册第 152–155 行明确规定按 Work 加权，并说明没有 Work 的工单会被忽略；回答称该处理未说明，与原文明确规则冲突。"),
    "P04": ("部分", "回答识别了按状态模式下 Remaining work 自动计算且不可手改，但遗漏 Work 与状态完成度共同决定 Remaining work 的公式。"),
    "P05": ("完整", "回答明确说明仅填写 % Complete 不会推导其他字段，Work 与 Remaining work 仍为空。"),
    "P06": ("完整", "回答明确说明简单平均时，% Complete 为空的直接子项按 0% 计入。"),
    "D01": ("完整", "明确说明没有前置工单和子工单时不能切换到自动排期。"),
    "D02": ("完整", "明确说明手动排期日期不受前置工单移动影响。"),
    "D03": ("完整", "明确给出父项开始日取最早子项、结束日取最晚子项。"),
    "D04": ("完整", "明确说明范围模式下给定日期和工期会自动推导另一端日期；结合场景覆盖反向推导。"),
    "D05": ("完整", "明确说明仅工作日模式会跳过周末和非工作日计算工期。"),
    "D06": ("完整", "明确说明可不设起止日期而只保留工期。"),
    "M01": ("完整", "明确说明草稿模式下不发送邮件通知或邀请。"),
    "M02": ("完整", "明确说明退出草稿后不能返回草稿状态。"),
    "M03": ("完整", "明确说明复制已关闭会议后新会议自动为 Open。"),
    "M04": ("完整", "明确说明模板修改不会影响已经打开的场次。"),
    "M05": ("完整", "明确说明复制议题时会议结论不会被复制。"),
    "M06": ("完整", "明确说明移动议题时会议结论会随之进入下一场会议。"),
}
EXCERPT_OVERRIDES = {
    "P04": ("相反", "手册第 133 行明确规定 Remaining work = Work × (100% − % Complete)。回答说 Work 的处理方式未说明，与原文明确公式冲突。")
}


def load_historical_runner():
    path = OUT / "ablation_runner.py"
    spec = importlib.util.spec_from_file_location("historical_ablation_runner", path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


def main() -> None:
    if RESULTS["reference_sha256"] != HISTORICAL["reference_sha256"]:
        raise ValueError("Frozen reference differs from historical benchmark")
    if (RESULTS["model"], RESULTS["effort"]) != (HISTORICAL["model"], HISTORICAL["effort"]):
        raise ValueError("Model or effort differs from historical benchmark")

    sources = runner.selected_document_sources()
    raw_material = runner.raw_document_material()
    raw_hash = runner.sha(raw_material)
    old_raw = json.loads((OUT / "ablation_results.json").read_text(encoding="utf-8"))
    raw_matches = all(
        response["input_sha256"] == raw_hash
        for response in old_raw["conditions"]["A_raw_documents"].values()
    )
    old_runner = load_historical_runner()
    systems_identical = runner.SYSTEM == old_runner.SYSTEM
    schemas_identical = runner.SCHEMA == old_runner.SCHEMA
    raw_prompt_hash = runner.sha(json.dumps(runner.user_payload(raw_material),
                                            ensure_ascii=False, sort_keys=True))
    old_raw_prompt_hashes = {
        row["prompt_sha256"]
        for row in old_raw["conditions"]["A_raw_documents"].values()
    }
    raw_prompt_matches = old_raw_prompt_hashes == {raw_prompt_hash}

    pending = {}
    materials = {}
    for condition, with_excerpts in (
        ("D_new_multiagent_graph", False),
        ("E_new_multiagent_graph_plus_sources", True),
    ):
        run_ids = set(RESULTS["conditions"].get(condition, {}))
        if run_ids != {"run_1"}:
            raise ValueError(f"Expected exactly the recorded successful run for {condition}: {run_ids}")
        graph = RESULTS["business_model_runs"]["run_1"]["business_model"]
        material = runner.graph_material(graph, sources, with_excerpts)
        materials[condition] = material
        response = RESULTS["conditions"][condition]["run_1"]
        pending.update(blanks(REFERENCE, condition, "run_1", response,
                              material=material, model=RESULTS["model"],
                              effort=RESULTS["effort"]))

    reviews = {}
    for key, blank in pending.items():
        condition, _, case_id = key.split("/")
        grade, reason = GRADES[case_id]
        if condition == "E_new_multiagent_graph_plus_sources":
            grade, reason = EXCERPT_OVERRIDES.get(case_id, (grade, reason))
        reviews[key] = {"digest": blank["digest"], "grade": grade, "reason": reason}
    checked(pending, reviews)
    REVIEW_PATH.write_text(json.dumps(reviews, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")

    counts = {}
    case_rows = []
    for condition in ("D_new_multiagent_graph", "E_new_multiagent_graph_plus_sources"):
        rows = [reviews[f"{condition}/run_1/{case['id']}"] for case in REFERENCE["cases"]]
        counter = Counter(row["grade"] for row in rows)
        counts[condition] = {label: counter[label] for label in ("完整", "部分", "遗漏", "相反")}
    for case in REFERENCE["cases"]:
        cid = case["id"]
        case_row = {"id": cid, "scenario": case["scenario"], "expected": case["expected"]}
        for condition in ("D_new_multiagent_graph", "E_new_multiagent_graph_plus_sources"):
            response = RESULTS["conditions"][condition]["run_1"]
            answer = next(row for row in response["answers"] if row["id"] == cid)
            review = reviews[f"{condition}/run_1/{cid}"]
            case_row[condition] = {"answer": answer["answer"], "evidence_refs": answer["evidence_refs"],
                                   "grade": review["grade"], "reason": review["reason"]}
        case_rows.append(case_row)

    business_runs = RESULTS["business_model_runs"]
    root_run = business_runs["run_1"]["business_model"]
    extraction = {
        run_id: {
            "status": record["status"],
            "duration_seconds": record["duration_seconds"],
            "grounded_rule_count": record["business_model"].get("grounded_rule_count", 0),
            "claim_count": record["business_model"].get("root_review_summary", {}).get("claim_count", 0),
            "reviewed_claim_count": record["business_model"].get("root_review_summary", {}).get("reviewed_claim_count", 0),
            "needs_review_claim_count": record["business_model"].get("root_review_summary", {}).get("needs_review_claim_count", 0),
            "unreviewed_claim_count": record["business_model"].get("root_review_summary", {}).get("unreviewed_claim_count", 0),
            "worker_errors": [receipt.get("error") for receipt in record["business_model"].get("worker_receipts", [])
                              if receipt.get("error")],
        }
        for run_id, record in business_runs.items()
    }
    recorded_cost = sum(
        call.get("cost_usd", 0) or 0
        for record in business_runs.values()
        for call in record.get("model_calls", [])
    ) + sum(
        row.get("cost_usd", 0) or 0
        for condition in RESULTS["conditions"].values()
        for row in condition.values()
    )

    evaluation = {
        "title": "OpenProject revised multi-agent business-model evaluation",
        "model": RESULTS["model"],
        "effort": RESULTS["effort"],
        "reference_sha256": RESULTS["reference_sha256"],
        "validation": {
            "raw_material_matches_historical_baseline": raw_matches,
            "raw_prompt_matches_historical_baseline": raw_prompt_matches,
            "system_prompt_matches_historical_baseline": systems_identical,
            "schema_matches_historical_baseline": schemas_identical,
            "scored_answers_content_bound_to_input_and_prompt": True,
            "score_count": len(reviews),
        },
        "pipeline": {
            "extraction_successes": sum(1 for run in extraction.values()
                                         if run["grounded_rule_count"] > 0),
            "extraction_attempts": len(extraction),
            "extraction_runs": extraction,
            "successful_graph": {
                "status": root_run["status"],
                "concept_count": len(root_run.get("concepts", [])),
                "rule_count": len(root_run.get("rules", [])),
                "grounded_rule_count": root_run.get("grounded_rule_count", 0),
                "ungrounded_rule_count": root_run.get("ungrounded_rule_count", 0),
                "root_review_summary": root_run.get("root_review_summary", {}),
            },
            "recorded_successful_call_cost_usd": round(recorded_cost, 6),
            "cost_excludes_failed_attempts": True,
        },
        "answer_metrics": counts,
        "historical_comparison": {
            "old_root_planned_graph_per_run": HISTORICAL["metrics"]["C_root_planned_business_model"]["run_1"],
            "old_root_planned_graph_aggregate": HISTORICAL["metrics"]["C_root_planned_business_model"]["合计"],
            "raw_documents_per_run": HISTORICAL["metrics"]["A_raw_documents"]["run_1"],
            "valid_new_run_complete_delta_vs_old_root_graph": counts["D_new_multiagent_graph"]["完整"] - HISTORICAL["metrics"]["C_root_planned_business_model"]["run_1"]["完整"],
        },
        "conditions": {
            condition: {
                "duration_seconds": RESULTS["conditions"][condition]["run_1"]["duration_seconds"],
                "recorded_cost_usd": RESULTS["conditions"][condition]["run_1"].get("cost_usd"),
                "input_sha256": RESULTS["conditions"][condition]["run_1"]["input_sha256"],
                "prompt_sha256": RESULTS["conditions"][condition]["run_1"]["prompt_sha256"],
                "grade_counts": counts[condition],
            }
            for condition in counts
        },
        "cases": case_rows,
        "limitations": [
            "这是离线手册业务规则理解评测，不是连接 OpenProject 实例的动态越权测试。",
            "问题只在下游答题阶段提供；白盒业务模型提取阶段没有看到这 18 道题及参考答案。",
            "三次图谱提取只有一次得到可用图谱。两种答题输入共用同一张成功图谱，不能当作两次独立重复。",
            "Worker 失败只保存为 RuntimeError，缺少底层错误详情；失败尝试的费用未计入记录成本。",
            "固定 18 题是抽样评测，不能代表所有手册规则或通用越权测试能力。",
            "评分由本轮助手按冻结 rubric 完成，未由独立业务专家双标。",
        ],
    }
    EVALUATION_PATH.write_text(json.dumps(evaluation, ensure_ascii=False, indent=2) + "\n",
                               encoding="utf-8")

    labels = ("完整", "部分", "遗漏", "相反")
    lines = [
        "# 修订版多 Agent 业务模型评测",
        "",
        "## 结论",
        "",
        "本轮唯一成功图谱的“只用图谱”答题有 15/18 项完整、1 项部分、2 项与手册明确规则相反；“图谱 + 原文摘录”同样 15 项完整，但 3 项相反。旧版 Root 规划图谱每轮完整 8/18；原始手册直接问答为 18/18。新图谱在成功轮次比旧图谱多完整回答 7 项，但整套提取仅 1/3 轮成功，暂不能称为稳定提升。",
        "",
        "加入原文摘录没有提高完整命中数；反而在 P04 把“公式未说明”说成确定结论，尽管手册第 133 行明载公式。这两种答题条件使用同一张图谱，不是两次独立提取。",
        "",
        "## 评测完整性",
        "",
        f"- 模型：{RESULTS['model']}，effort={RESULTS['effort']}。冻结题目 SHA 与历史评测一致：`{RESULTS['reference_sha256']}`。",
        f"- 原始手册输入与历史基线一致：{raw_matches}；系统提示、输出 schema、原始材料提示哈希均一致：{systems_identical} / {schemas_identical} / {raw_prompt_matches}。",
        "- 18 道题未提供给图谱提取阶段；答题阶段收到问题，但未收到参考答案。评分与回答内容摘要绑定，避免对改动后的回答沿用旧分数。",
        "- 评分由本轮助手按预先冻结的 rubric 完成，未经过独立业务专家双标。",
        "",
        "## 结果",
        "",
        "| 条件 | 完整 | 部分 | 遗漏 | 相反 | 答题用时 | 记录费用 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for condition, label in (("D_new_multiagent_graph", "新图谱"),
                              ("E_new_multiagent_graph_plus_sources", "新图谱 + 原文摘录")):
        c = counts[condition]
        result = RESULTS["conditions"][condition]["run_1"]
        lines.append(f"| {label} | {c['完整']} | {c['部分']} | {c['遗漏']} | {c['相反']} | {result['duration_seconds']} 秒 | ${result.get('cost_usd')} |")
    old = HISTORICAL["metrics"]["C_root_planned_business_model"]["run_1"]
    raw = HISTORICAL["metrics"]["A_raw_documents"]["run_1"]
    lines.extend([
        f"| 旧 Root 规划图谱（每轮） | {old['完整']} | {old['部分']} | {old['遗漏']} | {old['相反']} | — | — |",
        f"| 直接阅读原始手册（每轮） | {raw['完整']} | {raw['部分']} | {raw['遗漏']} | {raw['相反']} | — | — |",
        "",
        "P02、P03 是关键反例：图谱把原文明确记载的总计排除效果（第 168 行）和无 Work 时从加权平均忽略（第 155 行）遗漏了；Root 复核又把它们归为文档未说明。下游模型因此也给出相反结论。加入原文摘录后的 P04 还暴露出图谱遗漏会诱发“材料未说明”的错误结论：手册第 133 行明确给出公式。这暴露出图谱构建与复核的召回率问题，而非下游摘录不足。",
        "",
        "## 提取阶段与稳定性",
        "",
        "| 轮次 | 状态 | 总用时 | 有依据规则 | 已获复核状态 / 待确认 / 未复核 | Worker 错误 |",
        "|---|---|---:|---:|---:|---|",
    ])
    for run_id, run in extraction.items():
        worker_errors = ", ".join(run["worker_errors"]) or "无"
        lines.append(f"| {run_id} | {run['status']} | {run['duration_seconds']:.2f} 秒 | {run['grounded_rule_count']} | {run['reviewed_claim_count']}/{run['needs_review_claim_count']}/{run['unreviewed_claim_count']}（总声明 {run['claim_count']}） | {worker_errors} |")
    lines.extend([
        "",
        f"成功图谱含 {len(root_run['concepts'])} 个概念、{len(root_run['rules'])} 条规则，其中 {root_run['grounded_rule_count']} 条规则有已验证引用。Worker 共给出 {root_run['root_review_summary']['claim_count']} 项声明；其中 {root_run['root_review_summary']['reviewed_claim_count']} 项已获得复核状态（含 {root_run['root_review_summary']['needs_review_claim_count']} 项待确认），{root_run['root_review_summary']['unreviewed_claim_count']} 项仍未复核。三轮提取记录的成功调用费用合计 ${recorded_cost:.6f}；失败尝试费用未记录，不能视为总费用。",
        "",
        "## 评测边界和文件",
        "",
        "这是基于五份 OpenProject 手册的离线业务理解评测，没有连接应用、创建用户或执行动态权限验证。答案阶段收到固定 18 道问题，因此它检验的是：盲提取图谱后，能否用图谱回答一组未向提取器公开的问题。它尚未检验 Agent 是否能自主发现全部业务对象和越权场景。",
        "",
        "- [逐题回答、人工评分与理由](revised_pipeline_evaluation.json)",
        "- [内容绑定的评分记录](revised_pipeline_reviews.json)",
        "- [模型原始结果与调用记录](revised_pipeline_results.json)",
        "- [评测运行脚本](revised_pipeline_runner.py)",
        "- [评分和报告生成脚本](revised_pipeline_evaluate.py)",
        "",
        "下一步应先让模型调用失败保留底层错误和响应元数据，再修复 Worker 的失败原因；同时给 Root 复核增加按来源段落检查遗漏规则的召回步骤，重点覆盖短提示、例外、否定和聚合边界。修完后重复同一组 3 轮，只有提取稳定且不再把 P02/P03 说成未说明，才算证明本轮改进可靠。",
        "",
    ])
    REPORT_PATH.write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps({
        "reviews": len(reviews),
        "scores": counts,
        "raw_material_matches": raw_matches,
        "raw_prompt_matches": raw_prompt_matches,
        "system_prompt_matches": systems_identical,
        "schema_matches": schemas_identical,
        "extraction_successes": evaluation["pipeline"]["extraction_successes"],
        "recorded_cost_usd": round(recorded_cost, 6),
        "report": str(REPORT_PATH),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
