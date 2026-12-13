"""Review arbitrary business text with a root coordinator and temporary readers."""
from __future__ import annotations

import argparse
import json
from functools import partial
from pathlib import Path

from .model import ask
from .sources import records_from


def display(value):
    if value is None:
        return "未知"
    return str(value).replace("|", "｜").replace("\n", " ").replace("<", "＜").replace(">", "＞")


def business_report(state):
    labels = {"completed": "复核完成", "pending": "仍有待核项", "incomplete": "协作中断"}
    decision_labels = {"answered": "已回答", "unknown": "信息不足", "conflict": "存在分歧"}
    records, history = state["records"], state["history"]
    questions = state.get("questions", {})
    lines = ["# 业务材料多 Agent 复核", "", f"**{labels[state['status']]}**", "",
             f"{len(records)} 行材料，{len(questions)} 个问题，"
             f"{len(state['rounds'])} 轮分工，{len(history)} 项临时任务。"]
    if state.get("question_source") == "inferred":
        lines.append("问题由主 Agent 根据材料提炼。")
    if state.get("error"):
        lines.extend(["", f"复核中断原因 {display(state['error'])}"])
    if state.get("model_build_fallback"):
        lines.extend(["", display(state["model_build_fallback"])])

    business_map = state.get("business_map", {})
    if any(business_map.get(category) for category in ("terms", "facts", "rules", "relations")):
        lines.extend(["", "## 主 Agent 从材料整理的业务关系", "",
                      "以下术语、规则和关系均保留了原文位置。"])

        def add_map_evidence(item):
            for proof in item["evidence"]:
                source = records[proof["ref"]]
                lines.append(f"  - {source['file']} 第 {source['line']} 行引用"
                             f"“{display(proof['quote'])}”")

        for item in business_map.get("terms", []):
            aliases = f"，别名为{'、'.join(map(display, item['aliases']))}" if item["aliases"] else ""
            lines.append(f"- **{display(item['term'])}** 指 {display(item['meaning'])}{aliases}")
            add_map_evidence(item)
        for item in business_map.get("facts", []):
            context = "，" + "、".join(map(display, item["context"])) if item["context"] else ""
            lines.append(f"- 事实 {display(item['subject'])} · {display(item['predicate'])} · "
                         f"{display(item['value'])}{context}")
            add_map_evidence(item)
        for item in business_map.get("rules", []):
            details = []
            for key, label in (("applies_to", "适用对象"), ("conditions", "条件"),
                               ("exceptions", "例外"), ("effective_scope", "生效范围"),
                               ("version_or_date", "版本或日期"), ("supersedes", "明示替代")):
                if item[key]:
                    details.append(label + "为" + "、".join(map(display, item[key])))
            suffix = "，" + "，".join(details) if details else ""
            lines.append(f"- 规则 {display(item['statement'])}{suffix}")
            add_map_evidence(item)
        for item in business_map.get("relations", []):
            suffix = "，条件为" + "、".join(map(display, item["conditions"])) if item["conditions"] else ""
            lines.append(f"- {display(item['subject'])} {display(item['relation'])} "
                         f"{display(item['target'])}{suffix}")
            add_map_evidence(item)
    if state.get("business_map_rejected_items"):
        lines.append(f"关系图中有 {state['business_map_rejected_items']} 项引文未通过核对，已略过。")

    for question_id, question in questions.items():
        decision = state.get("decisions", {}).get(question_id, {})
        lines.extend(["", f"## {question_id} · {display(question)}", "",
                      f"**状态** {decision_labels.get(decision.get('status'), '待核')}  ",
                      f"**结论** {display(decision.get('answer', '尚无主 Agent 结论'))}"])
        if decision.get("reason"):
            lines.append(f"**裁决依据** {display(decision['reason'])}")
        for proof in decision.get("evidence", []):
            source = records[proof["ref"]]
            lines.append(f"- {proof['worker']} · {source['file']} 第 {source['line']} 行引用"
                         f"“{display(proof['quote'])}”")
        if decision.get("conditions"):
            lines.append("**适用条件** " + "、".join(map(display, decision["conditions"])))
        if decision.get("exceptions"):
            lines.append("**例外** " + "、".join(map(display, decision["exceptions"])))
        for gap in decision.get("gaps", []):
            lines.append(f"**待补信息** {display(gap)}")
    for step in state["rounds"]:
        lines.extend(["", f"## 第 {step['round']} 轮分工"])
        for worker in step["jobs"]:
            receipt = history[worker]
            task = receipt["task"]
            kind = f"追问 {task['reply_to']}" if task["reply_to"] else "独立阅读"
            scope = "、".join(task["questions"])
            lines.append(f"- **{worker}** · {kind} · {scope} · {display(task['focus'])}")
            for question_id, error in receipt["errors"].items():
                lines.append(f"  - {question_id} 的回执未采纳，{display(error)}")
        for question_id in step["without_candidate"]:
            lines.append(f"- {question_id} 暂无可用回执")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description="由主 Agent 协调临时读者复核业务文本。")
    parser.add_argument("files", type=Path, nargs="+", help="UTF-8 文本或 Markdown 文件")
    parser.add_argument("--out", type=Path, required=True, help="新建的结果目录")
    parser.add_argument("--question", action="append", default=[],
                        help="待复核问题，可重复传入，省略时由主 Agent 从材料提炼")
    parser.add_argument("--model", default="glm-5.3")
    parser.add_argument("--rounds", type=int, choices=(1, 2, 3), default=2, help="最多分派轮数")
    parser.add_argument("--timeout", type=int, default=180, help="每个模型请求的超时秒数")
    args = parser.parse_args()
    if args.timeout < 1:
        parser.error("超时秒数必须大于零。")
    try:
        records = records_from(args.files)
        args.out.mkdir(parents=True, exist_ok=False)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))

    def save(state):
        temp = args.out / "trace.tmp"
        temp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temp.replace(args.out / "trace.json")

    call = partial(ask, args.model, timeout=args.timeout)
    from .review import review

    state = review(records, args.question, call, args.rounds, save)
    save(state)
    output = args.out / "report.md"
    output.write_text(business_report(state), encoding="utf-8")
    print(output)
    return {"completed": 0, "pending": 2, "incomplete": 1}[state["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
