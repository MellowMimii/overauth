#!/usr/bin/env python3
"""Compare independent, self-reviewed, and Root-delegated B-stage answers."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE.parent / "openproject-17.9.11"))
from reading_iteration import (  # noqa: E402
    ask, object_schema, array_schema, string_schema, InvalidReading,
    ReadingCallFailed, MODEL, EFFORT,
)

ARMS = ("single_pass", "single_review", "root_delegated")
PROJECTS = ("T", "E")
SYSTEM = (
    "你是企业运营核算助手。只根据提供的产品规则、初始台账和已签回单判断。"
    "回单只覆盖明确更正的字段。对每个问题重新计算，不能因为初始答案存在就默认它正确。"
    "缺少决定结论的事实时回答‘未知’。每题给出值、直接支持它的来源编号和简短算式。"
    "不要使用外部知识或工具。只返回符合 JSON schema 的对象。"
)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(",", ":")).encode("utf-8")).hexdigest()


def page(project, stage):
    return read(BASE / "paper" / project / f"{stage}.json")


def baseline_answers(project):
    return read(BASE / "runs" / "formal-te-20261213-01" / "answers" / "raw" /
                project / "A.json")


def q_schema(questions):
    schema = object_schema(**{q["id"]: object_schema(
        value=string_schema(100), reason=string_schema(500),
        refs=array_schema(string_schema(8), 0, 32)) for q in questions})
    expected = {q["id"] for q in questions}

    def validate(value):
        if not isinstance(value, dict) or set(value) != expected:
            raise InvalidReading("question_set")
        return value
    return schema, validate


def filtered_documents(documents, cases):
    return {group: [row for row in rows if row["case"] in cases]
            for group, rows in documents.items()
            if any(row["case"] in cases for row in rows)}


def packet(project, cases=None):
    a, b = page(project, "A"), page(project, "B")
    all_cases = set(a["cases"])
    cases = all_cases if cases is None else set(cases)
    answers = {qid: row for qid, row in baseline_answers(project).items()
               if qid[:3] in cases}
    questions = [q for q in b["questions"] if q["case"] in cases]
    material = {
        "project": project, "task": "复核并完成 B 阶段题目",
        "baseline_stage_instruction": a["guide"] + a["context"],
        "update_stage_instruction": b["guide"] + b["context"],
        "case_titles": {cid: title for cid, title in a["cases"].items() if cid in cases},
        "rule_cards": a["rules"],
        "initial_records": filtered_documents(a["documents"], cases),
        "signed_updates": filtered_documents(b["documents"], cases),
        "sealed_initial_answers": answers,
        "questions": questions,
    }
    return material


def save_call(dirpath, name, request, output, calls):
    write(dirpath / f"{name}.json", output)
    write(dirpath / f"{name}.calls.json", {
        "request_sha256": digest(request), "model": MODEL, "effort": EFFORT,
        "calls": calls})


def run_single(project, arm, outdir):
    folder = outdir / arm / project
    saved = folder / "final.json"
    if saved.exists():
        return read(saved)
    request = packet(project)
    questions = request["questions"]
    schema, validate = q_schema(questions)
    first, calls = ask(f"b_collab_{arm}_{project}_answer", SYSTEM, request,
        schema, validate, timeout=300)
    save_call(folder, "draft" if arm == "single_review" else "final_pass",
        request, first, calls)
    if arm == "single_pass":
        final = first
        write(saved, final)
        return final
    review_request = {"same_source_packet": request, "draft_to_review": first,
        "review_instruction": "逐题核验规则适用、回单是否更改事实、算式、结论和引用。"
            "优先指出并修正实质错误。可保留草稿，也可改为未知。返回全部题目最终答案。"}
    final, review_calls = ask(f"b_collab_{arm}_{project}_review", SYSTEM,
        review_request, schema, validate, timeout=300)
    save_call(folder, "review", review_request, final, review_calls)
    write(saved, final)
    return final


def root_plan(project, source, outdir):
    dest = outdir / "root_delegated" / project / "plan.json"
    if dest.exists():
        return read(dest)
    cases = source["case_titles"]
    question_by_case = {}
    refs_by_case = {}
    for q in source["questions"]:
        question_by_case.setdefault(q["case"], []).append(q["id"] + " " + q["question"])
    for group in (source["initial_records"], source["signed_updates"]):
        for rows in group.values():
            for row in rows:
                refs_by_case.setdefault(row["case"], []).append(row["ref"])
    case_ids = sorted(cases)
    worker_schema = object_schema(
        workers=array_schema(object_schema(
            name=string_schema(40), case_ids=array_schema(string_schema(5), 1, len(case_ids)),
            focus=string_schema(220)), 1, min(4, len(case_ids))))
    allowed = set(case_ids)

    def validate(result):
        workers = result.get("workers", [])
        assigned = [cid for worker in workers for cid in worker["case_ids"]]
        names = [worker["name"] for worker in workers]
        if (not workers or sorted(assigned) != case_ids or len(set(assigned)) != len(assigned)
                or len(set(names)) != len(names)
                or any(cid not in allowed for cid in assigned)):
            raise InvalidReading("worker_plan_partition")
        return result

    outline = {cid: {"title": cases[cid], "questions": question_by_case.get(cid, []),
        "source_refs": refs_by_case.get(cid, [])} for cid in case_ids}
    prompt = {"project": project, "case_work_outline": outline,
        "instructions": "你是 Root。根据案例关联事实和题目，自主决定临时工作者数量、案例分组及每组关注点。"
            "每个案例必须且只能分给一个临时工作者。工作者只在本次调用中存在，不使用固定 Agent 名单。"
            "这里只做分工，不计算答案。"}
    try:
        plan, calls = ask(f"b_collab_root_plan_{project}",
            "作为 Root 规划临时协作分工。输出完整、无重叠的案例分区。", prompt,
            worker_schema, validate, timeout=180)
        source_name = "root_agent"
    except ReadingCallFailed as error:
        # A bounded deterministic fallback preserves all cases if the planner fails.
        names = [f"temporary_reader_{index + 1}" for index in range(min(4, len(case_ids)))]
        workers = [{"name": name, "case_ids": case_ids[index::len(names)],
                    "focus": "独立核算分配案例的更新题"}
                   for index, name in enumerate(names)]
        workers = [worker for worker in workers if worker["case_ids"]]
        plan, calls, source_name = {"workers": workers}, error.attempts, "deterministic_fallback"
    plan["plan_source"] = source_name
    plan["call_records"] = calls
    plan["outline_sha256"] = digest(outline)
    write(dest, plan)
    return plan


def run_root(project, outdir):
    folder = outdir / "root_delegated" / project
    final_path = folder / "final.json"
    if final_path.exists():
        return read(final_path)
    full = packet(project)
    plan = root_plan(project, full, outdir)
    worker_rows, call_records = [], []
    for index, worker in enumerate(plan["workers"], 1):
        name = worker["name"]
        worker_file = folder / f"worker-{index}.json"
        if worker_file.exists():
            result = read(worker_file)
            calls = read(folder / f"worker-{index}.calls.json")["calls"]
        else:
            assigned_packet = packet(project, worker["case_ids"])
            schema, validate = q_schema(assigned_packet["questions"])
            prompt = {"temporary_assignment": worker, "source_packet": assigned_packet,
                "instruction": "计算分配案例的全部 B 阶段问题。逐条核对已封存 A 答案和签回记录。"
                    "独立推导后提交结果、支持编号和算式。不要尝试回答未分配案例。"}
            try:
                result, calls = ask(f"b_collab_temp_{project}_{name}", SYSTEM,
                    prompt, schema, validate, timeout=300)
            except ReadingCallFailed as error:
                result, calls = {}, error.attempts
                write(folder / f"worker-{index}.failure.json", {
                    "worker": name, "case_ids": worker["case_ids"], "calls": calls})
            save_call(folder, f"worker-{index}", prompt, result, calls)
        worker_rows.append({"worker": name, "case_ids": worker["case_ids"],
                            "submission": result})
        call_records.extend(calls)
    adjudication = {"source_packet": full, "plan": {k:v for k,v in plan.items()
                    if k not in {"call_records"}},
        "temporary_worker_returns": worker_rows,
        "instruction": "你是 Root，复核临时工作者的全部答案。回到原始规则卡、初始记录和已签回记录，"
            "独立重算有冲突或高风险的项目，并形成全部 24 题的最终答案。"
            "不得照抄多数意见。缺少决定性事实时写未知。"}
    schema, validate = q_schema(full["questions"])
    try:
        final, root_calls = ask(f"b_collab_root_adjudicate_{project}", SYSTEM,
            adjudication, schema, validate, timeout=360)
    except ReadingCallFailed as error:
        final, root_calls = {}, error.attempts
        write(folder / "root.failure.json", {"calls": root_calls})
    write(folder / "adjudication.json", {"request_sha256": digest(adjudication),
        "model": MODEL, "effort": EFFORT, "calls": root_calls})
    write(final_path, final)
    return final


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", default=datetime.now().strftime("b-collab-%Y%m%d-%H%M%S"))
    parser.add_argument("--run-root", type=Path, default=BASE / "runs")
    args = parser.parse_args()
    outdir = args.run_root / args.run_id
    outdir.mkdir(parents=True, exist_ok=True)
    meta = {"run_id": args.run_id, "started_utc": datetime.now(timezone.utc).isoformat(),
        "projects": list(PROJECTS), "questions": 48, "baseline": "formal-te-20261213-01 raw A answers",
        "model": MODEL, "effort": EFFORT, "tools": "disabled in all arms",
        "arms": list(ARMS), "answer_key_visible_to_model": False}
    write(outdir / "run.json", meta)
    submissions = {arm: {} for arm in ARMS}
    for project in PROJECTS:
        print(f"[{project}] single pass", flush=True)
        submissions["single_pass"][project] = run_single(project, "single_pass", outdir)
        print(f"[{project}] single model review", flush=True)
        submissions["single_review"][project] = run_single(project, "single_review", outdir)
        print(f"[{project}] Root dynamic delegation", flush=True)
        submissions["root_delegated"][project] = run_root(project, outdir)
    for arm, projects in submissions.items():
        merged = {qid: answer for output in projects.values() for qid, answer in output.items()}
        write(outdir / f"submission-{arm}.json", merged)
    meta["finished_utc"] = datetime.now(timezone.utc).isoformat()
    meta["root_plans"] = {p: read(outdir/"root_delegated"/p/"plan.json")["plan_source"]
                          for p in PROJECTS}
    meta["root_worker_counts"] = {p: len(read(outdir/"root_delegated"/p/"plan.json")["workers"])
                                  for p in PROJECTS}
    write(outdir / "run.json", meta)
    print(json.dumps({"run_dir": str(outdir), "root_plans": meta["root_plans"],
        "root_worker_counts": meta["root_worker_counts"]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
